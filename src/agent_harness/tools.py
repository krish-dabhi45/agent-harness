import asyncio, base64, contextvars, errno, hashlib, json, os, re, stat, tempfile, time
from pathlib import Path
import httpx
from jsonschema import Draft202012Validator
from .types import Result
from .execution import CAPTURE, Executor, subprocess_run, base_env
from .security import MARKER, redact

MAX_FILE=1_000_000
# O_BINARY: without it Windows opens fds in text mode and CRLF translation would corrupt content hashes.
READ_FLAGS=os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)|getattr(os,'O_BINARY',0)
MAX_IMAGE=5_000_000
MAX_RESULT=32_000
# Model-visible preview of an output larger than MAX_RESULT; the full redacted text goes to the artifact store first.
PREVIEW_HEAD,PREVIEW_TAIL=24_000,6_000
HISTORY_PAGE=24_000  # chars per history_get/history_read page (stays under MAX_RESULT with its JSON wrapper)
# Id of the tool call being executed (dependency provisioning journals its transitions under it).
CALL_ID=contextvars.ContextVar('call_id',default=None)

def schema(properties, required):
    return {'type':'object','properties':properties,'required':required,'additionalProperties':False}
S={'type':'string','minLength':1,'maxLength':4096}
H={'type':'string','pattern':'^(absent|[a-f0-9]{64})$'}
# Hard deny: never readable/writable through file tools regardless of task or grants.
DENY_NAMES={'.git','.env','.ssh','.aws','.gnupg','.docker','.kube','.netrc','.pypirc','.npmrc','node_modules','.venv','__pycache__','id_rsa','id_dsa','id_ecdsa','id_ed25519'}
DENY_SUFFIXES=('.pem','.key','.p12','.pfx','.jks','.keystore')

class PolicyError(ValueError): pass
P={'type':'string','minLength':1,'maxLength':1024}

def image_data(path):
    with os.fdopen(os.open(path,READ_FLAGS),'rb') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode): raise ValueError('not a regular file')
        if st.st_nlink>1: raise ValueError('hard-linked files are not readable through file tools')
        raw=f.read(MAX_IMAGE+1)
    if len(raw)>MAX_IMAGE: raise ValueError('image exceeds 5 MB limit')
    if raw.startswith(b'\x89PNG\r\n\x1a\n'): mime='image/png'
    elif raw.startswith(b'\xff\xd8\xff'): mime='image/jpeg'
    elif raw.startswith(b'RIFF') and raw[8:12]==b'WEBP': mime='image/webp'
    else: raise ValueError('supported formats: PNG, JPEG, WebP (magic bytes checked, not full image validation)')
    return {'mime':mime,'data':base64.b64encode(raw).decode('ascii')}

def workspace_path(root,rel):
    """Shared file policy (tools, index): workspace-relative, no traversal, no denied names, no links. root must be resolved."""
    p=Path(rel)
    # anchor catches Windows drive-relative ('C:x') and root-relative ('\\x') paths that are not is_absolute().
    if p.is_absolute() or p.anchor or '..' in p.parts: raise PolicyError('path must be workspace-relative, without parent traversal')
    cur=root
    for part in p.parts:
        if part in DENY_NAMES or part.startswith('.env.') or part.endswith(DENY_SUFFIXES): raise PolicyError('restricted path')
        cur=cur/part
        if cur.is_symlink() or cur.is_junction(): raise PolicyError('symbolic links and junctions are not allowed')
    if not cur.resolve().is_relative_to(root): raise PolicyError('workspace escape')
    return cur

class Tools:
    def __init__(self,root,executor=None,search_key=None,client=None,parallel=8,*,allow_write=True,index_path=None,capability_resolver=None,blobs=None,index=None,ide=None,language_server=None,documents=None):
        self.root=Path(root).resolve(strict=True)
        if not self.root.is_dir(): raise ValueError('workspace must be a directory')
        self._root_prefix=os.path.join(str(self.root),'')
        self.executor=executor or Executor(self.root)
        self.search_key=search_key
        self.client=client or httpx.AsyncClient(timeout=15,follow_redirects=False,trust_env=False)
        self.semaphore=asyncio.Semaphore(parallel)
        # Private pre-image store (outside workspace) enabling undo of agent-owned edits; None disables undo.
        self.blobs=Path(blobs) if blobs else None
        if self.blobs: self.blobs.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.entries={}
        # Set by the kernel for the active run: artifact store and (state, run_id) for history tools.
        self.artifacts=None; self.history_source=None
        self.register('list_files','List workspace entries, excluding common generated and secret paths.',schema({'path':P},[]),self.list_files,True)
        self.register('read_file','Read numbered lines from a UTF-8 file and its SHA-256 for guarded edits.',schema({'path':P,'start':{'type':'integer','minimum':1},'end':{'type':'integer','minimum':1}},['path']),self.read_file,True)
        self.register('search_code','Search workspace text with ripgrep fixed-string matching.',schema({'query':S},['query']),self.search_code,True)
        if allow_write:
            self.register('write_file','Create or replace UTF-8 file. For replacement supply SHA-256 returned by read_file; use absent for new files. Prefer edit_file for changes to existing files.',schema({'path':P,'content':{'type':'string','maxLength':MAX_FILE},'expected_sha256':H},['path','content','expected_sha256']),self.write_file,False)
            self.register('edit_file','Replace one exact occurrence of old_text with new_text in an existing UTF-8 file. old_text must match exactly once (include surrounding lines). Requires SHA-256 from read_file.',schema({'path':P,'old_text':{'type':'string','minLength':1,'maxLength':MAX_FILE},'new_text':{'type':'string','maxLength':MAX_FILE},'expected_sha256':{'type':'string','pattern':'^[a-f0-9]{64}$'}},['path','old_text','new_text','expected_sha256']),self.edit_file,False)
        self.register('read_image','Read PNG/JPEG/WebP as actual multimodal model input; external provider receives bytes.',schema({'path':P},['path']),self.read_image,True)
        if allow_write and self.executor.mode!='disabled': self.register('run_command','Execute argv in configured environment. No implicit shell. This tool can modify workspace.',schema({'argv':{'type':'array','minItems':1,'maxItems':64,'items':{'type':'string','maxLength':8192}},'timeout':{'type':'integer','minimum':1,'maximum':120}},['argv']),self.run_command,False)
        if search_key: self.register('web_search','Search public web using Brave Search. Query is sent to external service; never include private data.',schema({'query':S,'count':{'type':'integer','minimum':1,'maximum':10}},['query']),self.web_search,True)
        self.resolver=None
        if capability_resolver and allow_write and self.executor.mode in ('trusted-local','sandbox'):
            # Provisioning and tool runs use this run's executor: same backend, isolation and permission mode.
            self.resolver=capability_resolver; capability_resolver.executor=self.executor
            self.register('run_capability','Run an operator-approved capability (tool), provisioning its verified, pinned dependency into an isolated cache if missing. run_command also recovers automatically when its executable is one of these tools. Allowed: '+', '.join(capability_resolver.entries),schema({'capability':{'type':'string','enum':list(capability_resolver.entries)},'argv':{'type':'array','maxItems':64,'items':{'type':'string','maxLength':8192}},'timeout':{'type':'integer','minimum':1,'maximum':120}},['capability','argv']),self.run_capability,False)
        if blobs:
            self.register('history_list','List this run\'s original transcript entries (seq, role/type, call ids, size, artifacts, whether still in the model context). Use after compaction to find earlier messages and tool results.',
                schema({'after_seq':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':200},'query':{'type':'string','minLength':1,'maxLength':200}},[]),self.history_list,True)
            self.register('history_get','Return the exact original transcript entry with this seq (paged by characters). Images appear as artifact references; read them with history_read.',
                schema({'seq':{'type':'integer','minimum':1},'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':HISTORY_PAGE}},['seq']),self.history_get,True)
            self.register('history_read','Read a stored artifact of this run: full tool output text (paged by characters) or an original image.',
                schema({'artifact':{'type':'string','pattern':'^[a-f0-9]{64}$'},'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':HISTORY_PAGE}},['artifact']),self.history_read,True)
        # A service-owned index (kept fresh by its watcher across runs) or one owned by this Tools instance.
        self.index,self._own_index=index,False
        if index is None and index_path:
            from .index import CodeIndex
            self.index,self._own_index=CodeIndex(self.root,index_path,self.path),True
            self.index.start()
        if self.index:
            self.index_lock=asyncio.Lock()
            self.register('index_search','Search the workspace code index (BM25 over file text). Kept current from file-change notifications; the result reports index freshness. Excludes hidden, generated, .gitignore-d and policy-denied paths; not a secret scanner.',schema({'query':S},['query']),self.index_search,True)
            self.register('find_symbol','Find definitions by exact name: Python functions/classes (AST) and JS/TS functions, classes, methods, types and module-level variables (Tree-sitter).',schema({'name':S},['name']),self.find_symbol,True)
            from .language import Documents, Language, LspClient
            # Language servers may execute project code: only with an execution backend the operator enabled.
            server=LspClient(self.executor,language_server['command'],self.root,language_server['language_id'],language_server['extensions']) \
                if language_server and self.executor.mode in ('trusted-local','sandbox') else None
            self.documents=documents if documents is not None else Documents()
            self.language=Language(self,self.index,ide,server,self.documents)
            self.register('code_intel','Language intelligence for a workspace file: definition, references, symbols, diagnostics or hover. Uses the IDE\'s language providers when connected, else the configured language server, else Python AST / lexical matching (result names its source). line/character are 1-based (characters = Unicode code points, as read_file). Pass back document.version to reject stale positions.',
                schema({'action':{'enum':['definition','references','symbols','diagnostics','hover']},'path':P,'line':{'type':'integer','minimum':1},'character':{'type':'integer','minimum':1},'version':{'type':'string','maxLength':80}},['action','path']),self.code_intel,True)
            self.register('index_dependencies','Import records for a workspace file: what it imports (resolved to workspace files where possible) and which indexed files import it.',schema({'path':P},['path']),self.index_dependencies,True)
    async def _indexed(self,fn,arg):
        import json
        async with self.index_lock:
            def run():
                fresh=self.index.sync()
                return Result(True,json.dumps({'index':fresh,'matches':fn(arg)},ensure_ascii=False))
            work=asyncio.create_task(asyncio.to_thread(run))
            try: return await asyncio.shield(work)
            except asyncio.CancelledError: await work; raise
    async def index_search(self,query): return await self._indexed(self.index.search,query)
    async def find_symbol(self,name): return await self._indexed(self.index.symbols,name)
    async def code_intel(self,action,path,line=None,character=None,version=None):
        out=await self.language.query(action,path,line,character,version)
        return Result('error' not in out,json.dumps(out,ensure_ascii=False),code='CONFLICT' if 'error' in out else '')
    async def index_dependencies(self,path):
        rel=str(self.path(path))[len(self._root_prefix):].replace(os.sep,'/')
        return await self._indexed(self.index.dependencies,rel)
    def register(self,name,description,sc,fn,readonly=False):
        Draft202012Validator.check_schema(sc)
        if name in self.entries: raise ValueError('duplicate tool name')
        self.entries[name]=(dict(name=name,description=description,schema=sc),fn,readonly,Draft202012Validator(sc))
    @property
    def specs(self): return [v[0] for v in self.entries.values()]
    def path(self,rel): return workspace_path(self.root,rel)
    def allowed(self,rel):
        try: self.path(str(rel)); return True
        except ValueError: return False
    def policy(self):
        """Effective permission surface; a resumed run must present the identical policy."""
        # history_* only read this run's own transcript: not a permission, so runs created before they existed still resume.
        return {'tools':sorted(n for n in self.entries if not n.startswith('history_')),'executor':self.executor.mode,'image':self.executor.image,'read_paths':list(self.executor.read_paths)}
    def _list(self,path='.'):
        p=self.path(path); entries=[]
        for x in p.iterdir():
            try: self.path(str(x.relative_to(self.root)))
            except ValueError: continue
            entries.append(x.name+('/' if x.is_dir() else ''))
            if len(entries)>=500: return Result(True,'\n'.join(sorted(entries))+'\n[entry limit reached]')
        return Result(True,'\n'.join(sorted(entries)))
    async def list_files(self,**kwargs): return await asyncio.to_thread(self._list,**kwargs)
    @staticmethod
    def _read(path):
        # shortcut: O_NOFOLLOW guards only the final component (none on Windows: path() checks); parent swaps after path() remain a race.
        fd=os.open(path,READ_FLAGS)
        with os.fdopen(fd,'rb') as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode): raise ValueError('not a regular file')
            # A hard link can alias a file outside the workspace (e.g. a credential); path checks cannot see that.
            if st.st_nlink>1: raise PolicyError('hard-linked files are not readable through file tools')
            raw=f.read(MAX_FILE+1)
        if len(raw)>MAX_FILE: raise ValueError('file exceeds 1 MB limit')
        return raw
    def _hash(self,rel):
        p=self.path(rel)
        return hashlib.sha256(self._read(p)).hexdigest() if os.path.lexists(p) else 'absent'
    def _read_text(self,path,start=1,end=None):
        p=self.path(path); raw=self._read(p); lines=raw.decode('utf-8').splitlines()
        end=end if end is not None else start+199
        if end<start: raise ValueError('end must be >= start')
        rev=hashlib.sha256(raw).hexdigest()
        # Typed identity of what the model was shown; output_sha is filled in after redaction (invoke).
        # path() returned a resolved path under root; slicing avoids pathlib.relative_to (~18 us, measured; D10 budget).
        obs={'kind':'file_read','path':str(p)[len(self._root_prefix):].replace(os.sep,'/'),'revision':rev,'start':start,'end':min(end,len(lines))}
        return Result(True,f'sha256={rev}; lines={len(lines)}\n'+'\n'.join(f'{i}: {line}' for i,line in enumerate(lines[start-1:end],start)),observation=obs)
    async def read_file(self,**kw): return await asyncio.to_thread(self._read_text,**kw)
    async def search_code(self,query):
        args=['rg','--fixed-strings','--line-number','--no-heading','--max-count','20','--max-columns','500','--max-columns-preview',
              '--glob','!*.pem','--glob','!*.key','--glob','!**/.env*','--glob','!**/node_modules/**','--',query,'.']
        try: r=await subprocess_run(args,self.root,10,base_env('PATH') or {'PATH':'/usr/bin:/bin'},CAPTURE)
        except FileNotFoundError:
            lines,capped=await asyncio.to_thread(self._search_py,query)
            if not lines: return Result(True,'No matches (python fallback; ripgrep unavailable)')
            return Result(True,'[python fallback; ripgrep unavailable; .gitignore not applied]\n'+'\n'.join(lines)+('\n[match limit reached]' if capped else ''))
        if r.text.startswith('exit=1;'): return Result(True,'No matches')
        if not r.ok: return r
        # Enforce the same file policy as read/list/index on rg output, not only rg's own globs.
        header,_,body=r.text.partition('\n')
        kept=[x for x in body.split('\n') if x and self.allowed(x.split(':',1)[0].removeprefix('./'))]
        return Result(True,header+'\n'+'\n'.join(kept) if kept else 'No matches')
    def _search_py(self,query,limit=200):
        out=[]
        for base,dirs,names in os.walk(self.root):
            rel_base=Path(base).relative_to(self.root)
            dirs[:]=sorted(d for d in dirs if not d.startswith('.') and self.allowed(rel_base/d))
            for name in sorted(names):
                rel=rel_base/name
                if name.startswith('.') or not self.allowed(rel): continue
                try: lines=self._read(self.root/rel).decode('utf-8').splitlines()
                except (OSError,ValueError): continue
                hits=0
                for i,line in enumerate(lines,1):
                    if query in line:
                        out.append(f'{rel.as_posix()}:{i}:{line[:500]}'); hits+=1
                        if len(out)>=limit: return out,True
                        if hits>=20: break
        return out,False
    @staticmethod
    def _replace(p,raw):
        p.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.agent-edit-')
        try:
            with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
            if p.exists(): os.chmod(tmp,p.stat().st_mode & 0o777)
            os.replace(tmp,p)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    def _write(self,path,content,expected_sha256):
        p=self.path(path); raw=content.encode('utf-8')
        if len(raw)>MAX_FILE: raise ValueError('file exceeds 1 MB limit')
        old=self._read(p) if os.path.lexists(p) else None
        actual=hashlib.sha256(old).hexdigest() if old is not None else 'absent'
        if actual!=expected_sha256: return Result(False,f'edit conflict; expected {expected_sha256}, current {actual}. Read again before editing.',code='CONFLICT')
        # Redacted tool output must never be written back over the real secret.
        if content.count(MARKER)>(old or b'').decode('utf-8','replace').count(MARKER):
            raise PolicyError('content contains a redaction placeholder from tool output; writing it would destroy the original value. Use edit_file on non-secret lines.')
        if old is not None and self.blobs:
            blob=self.blobs/actual
            if not blob.exists(): self._replace(blob,old)
        self._replace(p,raw)
        after=hashlib.sha256(raw).hexdigest()
        return Result(True,f'wrote {len(raw)} bytes; sha256={after}',mutations=[{'path':path,'before':actual,'after':after}])
    def _edit(self,path,old_text,new_text,expected_sha256):
        raw=self._read(self.path(path)); actual=hashlib.sha256(raw).hexdigest()
        if actual!=expected_sha256: return Result(False,f'edit conflict; expected {expected_sha256}, current {actual}. Read again before editing.',code='CONFLICT')
        text=raw.decode('utf-8')
        # read_file shows lines without CR; keep the file's CRLF convention.
        if '\r\n' in text and '\r' not in old_text: old_text,new_text=old_text.replace('\n','\r\n'),new_text.replace('\n','\r\n')
        n=text.count(old_text)
        if n!=1: return Result(False,f'old_text matched {n} times; it must match exactly once. Include more surrounding lines.',code='CONFLICT')
        return self._write(path,text.replace(old_text,new_text,1),expected_sha256)
    async def _mutate(self,fn,**kw):
        # Keep cancellation from releasing the mutation barrier before the edit finishes.
        task=asyncio.create_task(asyncio.to_thread(fn,**kw))
        try: r=await asyncio.shield(task)
        except asyncio.CancelledError: await task; raise
        # Agent edits reach the index directly, so the next query sees them without waiting for the watcher.
        if self.index and r.mutations: self.index.notify(m['path'] for m in r.mutations)
        return r
    def _unsaved(self,path):
        docs=getattr(self,'documents',None)
        if docs and docs.dirty(str(self.path(path))[len(self._root_prefix):].replace(os.sep,'/')):
            return Result(False,'The editor has unsaved changes to this file; edits based on the saved file would conflict. Ask the user to save or revert, then re-read.',code='CONFLICT')
    async def write_file(self,**kw): return self._unsaved(kw['path']) or await self._mutate(self._write,**kw)
    async def edit_file(self,**kw): return self._unsaved(kw['path']) or await self._mutate(self._edit,**kw)
    def intent(self,call):
        """Journal record for a validated call, computed before any effect."""
        entry=self.entries.get(call.name)
        effect='none' if call.error or not entry else 'read' if entry[2] else 'file_write' if call.name in ('write_file','edit_file') else 'exec'
        i={'call_id':call.id,'name':call.name,'effect':effect,'args_digest':hashlib.sha256(json.dumps(call.arguments,sort_keys=True).encode()).hexdigest()}
        if effect=='file_write':
            i['path']=call.arguments.get('path'); i['before']=call.arguments.get('expected_sha256')
            if call.name=='write_file' and isinstance(call.arguments.get('content'),str): i['after']=hashlib.sha256(call.arguments['content'].encode()).hexdigest()
        return i
    def reconcile(self,action):
        """Classify an interrupted action from observable state: NO_EFFECT, APPLIED, NOT_APPLIED or UNKNOWN."""
        if action['effect'] in ('read','none'): return 'NO_EFFECT'
        if action['effect']=='exec' and action['name'] in ('run_command','run_capability') and self.history_source:
            # Provisioning journal for this call: rows without EXECUTE prove the original operation never started
            # (provisioning itself only touches the private tool cache, whose unpublished entries are discarded).
            state,rid,_=self.history_source
            rows=state.provisioning(rid,action['call_id'])
            if rows and not any(r['state']=='EXECUTE' for r in rows): return 'NOT_APPLIED'
            return 'UNKNOWN'
        if action['effect']=='file_write':
            try: current=self._hash(action['path'])
            except (OSError,ValueError): return 'UNKNOWN'
            if current==action['before']: return 'NOT_APPLIED'
            if action['after'] and current==action['after']: return 'APPLIED'
        return 'UNKNOWN'
    def _undo(self,mutations):
        done=[]
        for m in reversed(mutations):
            if self._hash(m['path'])!=m['after']:
                return Result(False,json.dumps({'undone':done,'conflict':m['path'],'reason':'file changed after the agent edit; not overwriting','remaining':len(mutations)-len(done)}),code='CONFLICT')
            if m['before']=='absent': os.unlink(self.path(m['path']))
            else:
                blob=self.blobs/m['before'] if self.blobs else None
                raw=blob.read_bytes() if blob and blob.is_file() else None
                if raw is None or hashlib.sha256(raw).hexdigest()!=m['before']:
                    return Result(False,json.dumps({'undone':done,'missing_preimage':m['path'],'remaining':len(mutations)-len(done)}),code='NOT_FOUND')
                self._replace(self.path(m['path']),raw)
            done.append(m['path'])
        return Result(True,json.dumps({'undone':done}))
    async def undo(self,mutations): return await self._mutate(self._undo,mutations=mutations)
    async def read_image(self,path):
        img=await asyncio.to_thread(image_data,self.path(path))
        # The original bytes are kept: re-reading a mutable path later is not the same evidence.
        sha=self._store(base64.b64decode(img['data']),img['mime'])
        return Result(True,f'Image {path} attached to model input'+(f'; original stored as artifact {sha}.' if sha else '.'),img,artifact=sha)
    def _store(self,raw,mime):
        if not self.artifacts: return None
        return self.artifacts.put(raw,mime,self.history_source[1] if self.history_source else None)
    def _history(self):
        if not self.history_source: raise ValueError('history is only available inside a run')
        return self.history_source
    async def history_list(self,after_seq=0,limit=50,query=None):
        from .state import ARTIFACT_REF
        state,rid,data=self._history()
        ctx={s:('pruned' if pruned else 'active') for s,pruned in state.context_seqs(rid,data['ctx']['gen']).values()}
        artifact_rx=re.escape(ARTIFACT_REF)+r'([a-f0-9]{64})|artifact="([a-f0-9]{64})"'
        out=[]
        for seq,kind,item in state.transcript(rid,after_seq,limit,query):
            obj=json.loads(item)
            blocks=obj.get('content') if isinstance(obj.get('content'),list) else []
            ids=set(re.findall(r'"(?:call_id|tool_call_id|tool_use_id)": "([^"]+)"',item))|{b.get('id') for b in blocks if isinstance(b,dict) and b.get('type')=='tool_use'}
            ids|={t.get('id') for t in obj.get('tool_calls') or ()}
            out.append({'seq':seq,'kind':kind,'role':obj.get('role') or obj.get('type'),'call_ids':sorted(i for i in ids if i),'chars':len(item),
                'artifacts':sorted({a or b for a,b in re.findall(artifact_rx,item)}),
                'context':ctx.get(seq,'not_in_context')})
        return Result(True,json.dumps({'entries':out,'more':len(out)==limit},ensure_ascii=False))
    async def history_get(self,seq,offset=0,limit=HISTORY_PAGE):
        state,rid,_=self._history()
        row=state.transcript_item(rid,seq)
        if not row: return Result(False,f'no transcript entry {seq} in this run',code='NOT_FOUND')
        return Result(True,json.dumps({'seq':seq,'kind':row[0],'total_chars':len(row[1]),'offset':offset,'text':row[1][offset:offset+limit]},ensure_ascii=False))
    async def history_read(self,artifact,offset=0,limit=HISTORY_PAGE):
        from .state import ArtifactError
        state,rid,_=self._history()
        if not state.run_has_artifact(rid,artifact): return Result(False,f'artifact {artifact} is not part of this run',code='NOT_FOUND')
        try: raw,mime=state.artifacts.get(artifact)
        except ArtifactError as exc: return Result(False,str(exc),code='NOT_FOUND')
        if mime.startswith('image/'):
            return Result(True,f'Original image artifact {artifact} ({mime}, {len(raw)} bytes) attached.',{'mime':mime,'data':base64.b64encode(raw).decode('ascii')},artifact=artifact)
        text=raw.decode('utf-8','replace')  # offsets count Unicode code points, so pages never split a character
        return Result(True,json.dumps({'artifact':artifact,'total_chars':len(text),'offset':offset,'text':text[offset:offset+limit]},ensure_ascii=False))
    def _journal(self):
        src,cid=self.history_source,CALL_ID.get()
        if not src or not cid: return None
        return lambda state,**detail: src[0].provision(src[1],cid,state,detail)
    async def run_capability(self,capability,argv,timeout=60): return await self.resolver.run(capability,argv,timeout,self._journal())
    async def run_command(self,argv,timeout=60):
        r=await self.executor.run(argv,timeout)
        capability=self.resolver.by_executable(argv[0]) if r.code=='DEPENDENCY_MISSING' and self.resolver else None
        if not capability: return r
        # The exec itself failed, so the command never started: provisioning its executable and running it once more is
        # safe. Exactly one retry, restricted to catalog tools with this executable name (no alternative with other argv).
        return await self.resolver.run(capability,argv[1:],timeout,self._journal(),executable=argv[0])
    async def web_search(self,query,count=5):
        response=await self.client.get('https://api.search.brave.com/res/v1/web/search',params={'q':query,'count':count},headers={'X-Subscription-Token':self.search_key,'Accept':'application/json'})
        response.raise_for_status(); hits=response.json().get('web',{}).get('results',[])
        import json
        return Result(True,json.dumps({'untrusted_external_results':[{k:x.get(k) for k in ('title','url','description')} for x in hits[:count]]},ensure_ascii=False))
    async def invoke(self,call):
        r=await self._invoke(call)
        # Redact before truncation so a secret is never split across the cut; applies to errors too.
        r.text,n=redact(r.text)
        if n: r.text+=f'\n[{n} likely secret value(s) redacted by harness]'
        if r.observation: r.observation['output_sha']=hashlib.sha256(r.text.encode()).hexdigest()
        r.text,sha=self.preview(r.text)
        if sha and not r.artifact: r.artifact=sha
        return r
    def preview(self,text):
        """(model-visible text, artifact sha). Full redacted text is persisted before it is shortened."""
        if len(text)<=MAX_RESULT: return text,None
        sha=self._store(text.encode('utf-8'),'text/plain; charset=utf-8')
        where=(f'full output stored: history_read(artifact="{sha}", offset={PREVIEW_HEAD})' if sha else
               'full output NOT stored (no artifact store in this context, or artifact capture limit/quota reached)')
        return (text[:PREVIEW_HEAD]+f'\n[... {len(text)-PREVIEW_HEAD-PREVIEW_TAIL} of {len(text)} chars omitted; {where} ...]\n'+text[-PREVIEW_TAIL:]),sha
    async def _invoke(self,call):
        if call.error: return Result(False,'Invalid tool arguments: '+call.error,code='INVALID_ARGUMENT')
        if call.name not in self.entries: return Result(False,'Unknown or disabled tool: '+call.name,code='UNSUPPORTED')
        _,fn,_,validator=self.entries[call.name]
        err=next(validator.iter_errors(call.arguments),None)
        if err: return Result(False,'Schema validation failed: '+err.message[:500],code='INVALID_ARGUMENT')
        # Messages never include str(OSError): it embeds absolute host paths.
        CALL_ID.set(call.id)
        try:
            async with self.semaphore: return await fn(**call.arguments)
        except PolicyError as exc: return Result(False,f'Denied by file policy: {exc}',code='DENIED')
        except FileNotFoundError: return Result(False,'No such file or directory',code='NOT_FOUND')
        except PermissionError: return Result(False,'Permission denied by operating system',code='DENIED')
        except (IsADirectoryError,NotADirectoryError): return Result(False,'Path is not a regular file',code='INVALID_ARGUMENT')
        except OSError as exc:
            if exc.errno==errno.ELOOP: return Result(False,'Denied by file policy: symbolic links are not allowed',code='DENIED')
            return Result(False,f'{type(exc).__name__}: {exc.strerror or "operating system error"}',code='INTERNAL')
        except UnicodeError: return Result(False,'File is not valid UTF-8 text',code='INVALID_ARGUMENT')
        except ValueError as exc: return Result(False,f'{str(exc)[:500]}',code='INVALID_ARGUMENT')
        except httpx.TimeoutException: return Result(False,'External request timed out',code='TIMEOUT')
        except httpx.HTTPStatusError as exc:
            code=exc.response.status_code
            return Result(False,f'External service returned HTTP {code}',code='RATE_LIMITED' if code==429 else 'INTERNAL')
        except httpx.HTTPError as exc: return Result(False,f'External request failed: {type(exc).__name__}',code='INTERNAL')
    async def batch(self,calls,emit):
        # Only contiguous known read-only calls overlap. Mutations are exclusive barriers.
        out=[]; pending=[]
        async def one(call):
            start=time.perf_counter(); result=await self.invoke(call)
            emit('tool',{'id':call.id,'name':call.name,'ok':result.ok,'ms':round((time.perf_counter()-start)*1000,3)})
            return result
        async def flush():
            if pending:
                async with asyncio.TaskGroup() as tg: tasks=[tg.create_task(one(c)) for c in pending]
                out.extend(t.result() for t in tasks); pending.clear()
        for c in calls:
            if c.name in self.entries and self.entries[c.name][2]: pending.append(c)
            else: await flush(); out.append(await one(c))
        await flush(); return out
    async def close(self):
        if getattr(self,'language',None) and self.language.server: await self.language.server.close()
        if self._own_index: self.index.close()
        await self.client.aclose()
