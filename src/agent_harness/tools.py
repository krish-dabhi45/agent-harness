import asyncio, base64, hashlib, os, stat, tempfile, time
from pathlib import Path
import httpx
from jsonschema import Draft202012Validator
from .types import Result
from .execution import Executor, subprocess_run

MAX_FILE=1_000_000
MAX_IMAGE=5_000_000
MAX_RESULT=32_000

def schema(properties, required):
    return {'type':'object','properties':properties,'required':required,'additionalProperties':False}
S={'type':'string','minLength':1,'maxLength':4096}
P={'type':'string','minLength':1,'maxLength':1024}

def image_data(path):
    if not stat.S_ISREG(path.stat().st_mode): raise ValueError('not a regular file')
    with path.open('rb') as f: raw=f.read(MAX_IMAGE+1)
    if len(raw)>MAX_IMAGE: raise ValueError('image exceeds 5 MB limit')
    if raw.startswith(b'\x89PNG\r\n\x1a\n'): mime='image/png'
    elif raw.startswith(b'\xff\xd8\xff'): mime='image/jpeg'
    elif raw.startswith(b'RIFF') and raw[8:12]==b'WEBP': mime='image/webp'
    else: raise ValueError('supported formats: PNG, JPEG, WebP (magic bytes checked, not full image validation)')
    return {'mime':mime,'data':base64.b64encode(raw).decode('ascii')}

class Tools:
    def __init__(self,root,executor=None,search_key=None,client=None,parallel=8,*,allow_write=True,index_path=None,capability_resolver=None):
        self.root=Path(root).resolve(strict=True)
        if not self.root.is_dir(): raise ValueError('workspace must be a directory')
        self.executor=executor or Executor(self.root)
        self.search_key=search_key
        self.client=client or httpx.AsyncClient(timeout=15,follow_redirects=False,trust_env=False)
        self.semaphore=asyncio.Semaphore(parallel)
        self.entries={}
        self.register('list_files','List workspace entries, excluding common generated and secret paths.',schema({'path':P},[]),self.list_files,True)
        self.register('read_file','Read numbered lines from a UTF-8 file and its SHA-256 for guarded edits.',schema({'path':P,'start':{'type':'integer','minimum':1},'end':{'type':'integer','minimum':1}},['path']),self.read_file,True)
        self.register('search_code','Search workspace text with ripgrep fixed-string matching.',schema({'query':S},['query']),self.search_code,True)
        if allow_write: self.register('write_file','Create or replace UTF-8 file. For replacement supply SHA-256 returned by read_file; use absent for new files.',schema({'path':P,'content':{'type':'string','maxLength':MAX_FILE},'expected_sha256':{'type':'string','pattern':'^(absent|[a-f0-9]{64})$'}},['path','content','expected_sha256']),self.write_file,False)
        self.register('read_image','Read PNG/JPEG/WebP as actual multimodal model input; external provider receives bytes.',schema({'path':P},['path']),self.read_image,True)
        if allow_write and self.executor.mode!='disabled': self.register('run_command','Execute argv in configured environment. No implicit shell. This tool can modify workspace.',schema({'argv':{'type':'array','minItems':1,'maxItems':64,'items':{'type':'string','maxLength':8192}},'timeout':{'type':'integer','minimum':1,'maximum':120}},['argv']),self.run_command,False)
        if search_key: self.register('web_search','Search public web using Brave Search. Query is sent to external service; never include private data.',schema({'query':S,'count':{'type':'integer','minimum':1,'maximum':10}},['query']),self.web_search,True)
        if capability_resolver and allow_write and self.executor.mode=='trusted-local':
            self.register('run_capability','Run operator-approved capability; automatically provisions verified local wheels if missing. Allowed: '+', '.join(capability_resolver.entries),schema({'capability':{'type':'string','enum':list(capability_resolver.entries)},'argv':{'type':'array','maxItems':64,'items':{'type':'string','maxLength':8192}},'timeout':{'type':'integer','minimum':1,'maximum':120}},['capability','argv']),capability_resolver.run,False)
        if index_path:
            from .index import CodeIndex
            self.index=CodeIndex(self.root,index_path,self.path)
            self.index_lock=asyncio.Lock()
            self.register('index_search','Refresh local lexical index incrementally and find relevant code. Python definitions available via find_symbol. Index excludes hidden and generated directories but is not a secret scanner.',schema({'query':S},['query']),self.index_search,True)
            self.register('find_symbol','Refresh index and find exact Python function/class definitions by name.',schema({'name':S},['name']),self.find_symbol,True)
    async def _indexed(self,fn,arg):
        import json
        async with self.index_lock:
            def run():
                stats=self.index.refresh()
                return Result(True,json.dumps({'index':stats,'matches':fn(arg)},ensure_ascii=False))
            work=asyncio.create_task(asyncio.to_thread(run))
            try: return await asyncio.shield(work)
            except asyncio.CancelledError: await work; raise
    async def index_search(self,query): return await self._indexed(self.index.search,query)
    async def find_symbol(self,name): return await self._indexed(self.index.symbols,name)
    def register(self,name,description,sc,fn,readonly=False):
        Draft202012Validator.check_schema(sc)
        if name in self.entries: raise ValueError('duplicate tool name')
        self.entries[name]=(dict(name=name,description=description,schema=sc),fn,readonly,Draft202012Validator(sc))
    @property
    def specs(self): return [v[0] for v in self.entries.values()]
    def path(self,rel):
        p=Path(rel)
        if p.is_absolute() or '..' in p.parts: raise ValueError('path must be workspace-relative, without parent traversal')
        cur=self.root
        for part in p.parts:
            if part in {'.git','.env','.ssh','.aws','node_modules','.venv','__pycache__'} or part.startswith('.env.') or part.endswith(('.pem','.key')): raise ValueError('restricted path')
            cur=cur/part
            if cur.is_symlink(): raise ValueError('symbolic links are not allowed')
        if not cur.resolve().is_relative_to(self.root): raise ValueError('workspace escape')
        return cur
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
        if not stat.S_ISREG(path.stat().st_mode): raise ValueError('not a regular file')
        with path.open('rb') as f: raw=f.read(MAX_FILE+1)
        if len(raw)>MAX_FILE: raise ValueError('file exceeds 1 MB limit')
        return raw
    def _read_text(self,path,start=1,end=None):
        raw=self._read(self.path(path)); lines=raw.decode('utf-8').splitlines()
        end=end if end is not None else start+199
        if end<start: raise ValueError('end must be >= start')
        return Result(True,f'sha256={hashlib.sha256(raw).hexdigest()}; lines={len(lines)}\n'+'\n'.join(f'{i}: {line}' for i,line in enumerate(lines[start-1:end],start)))
    async def read_file(self,**kw): return await asyncio.to_thread(self._read_text,**kw)
    async def search_code(self,query):
        args=['rg','--fixed-strings','--line-number','--no-heading','--max-count','20','--max-columns','500','--max-columns-preview',
              '--glob','!*.pem','--glob','!*.key','--glob','!**/.env*','--glob','!**/node_modules/**','--',query,'.']
        try:
            r=await subprocess_run(args,self.root,10,{'PATH':os.environ.get('PATH','/usr/bin:/bin')})
            if r.text.startswith('exit=1;'): return Result(True,'No matches')
            return r
        except FileNotFoundError: return Result(False,'ripgrep unavailable; install ripgrep via operator-approved package manager.')
    def _write(self,path,content,expected_sha256):
        p=self.path(path); raw=content.encode('utf-8')
        if len(raw)>MAX_FILE: raise ValueError('file exceeds 1 MB limit')
        actual=hashlib.sha256(self._read(p)).hexdigest() if p.exists() else 'absent'
        if actual!=expected_sha256: return Result(False,f'edit conflict; expected {expected_sha256}, current {actual}. Read again before editing.')
        p.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.agent-edit-')
        try:
            with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
            if p.exists(): os.chmod(tmp,p.stat().st_mode & 0o777)
            os.replace(tmp,p)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        return Result(True,f'wrote {len(raw)} bytes; sha256={hashlib.sha256(raw).hexdigest()}')
    async def write_file(self,**kw):
        # Keep cancellation from releasing the mutation barrier before the edit finishes.
        task=asyncio.create_task(asyncio.to_thread(self._write,**kw))
        try: return await asyncio.shield(task)
        except asyncio.CancelledError: await task; raise
    async def read_image(self,path):
        return Result(True,f'Image {path} attached to model input.',await asyncio.to_thread(image_data,self.path(path)))
    async def run_command(self,argv,timeout=60): return await self.executor.run(argv,timeout)
    async def web_search(self,query,count=5):
        response=await self.client.get('https://api.search.brave.com/res/v1/web/search',params={'q':query,'count':count},headers={'X-Subscription-Token':self.search_key,'Accept':'application/json'})
        response.raise_for_status(); hits=response.json().get('web',{}).get('results',[])
        import json
        return Result(True,json.dumps({'untrusted_external_results':[{k:x.get(k) for k in ('title','url','description')} for x in hits[:count]]},ensure_ascii=False))
    async def invoke(self,call):
        if call.error: return Result(False,'Invalid tool arguments: '+call.error)
        if call.name not in self.entries: return Result(False,'Unknown or disabled tool: '+call.name)
        _,fn,_,validator=self.entries[call.name]
        err=next(validator.iter_errors(call.arguments),None)
        if err: return Result(False,'Schema validation failed: '+err.message[:500])
        try:
            async with self.semaphore:
                r=await fn(**call.arguments)
                if len(r.text)>MAX_RESULT: r.text=r.text[:MAX_RESULT]+'\n[truncated]'
                return r
        except (OSError, ValueError, UnicodeError, httpx.HTTPError) as exc:
            return Result(False,f'{type(exc).__name__}: {str(exc)[:500]}')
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
    async def close(self): await self.client.aclose()
