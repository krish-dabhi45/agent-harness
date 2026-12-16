import asyncio, base64, contextvars, errno, hashlib, json, os, posixpath, re, stat, tempfile, time
from pathlib import Path
import httpx
from jsonschema import Draft202012Validator
from .types import Result, ERROR_CODES, MARKER, redact
from .execution import CAPTURE, Executor, subprocess_run, base_env


MAX_FILE=1_000_000
MAX_PATCH_FILES=50
# O_BINARY: without it Windows opens fds in text mode and CRLF translation would corrupt content hashes.
READ_FLAGS=os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)|getattr(os,'O_BINARY',0)
MAX_IMAGE=5_000_000
MAX_RESULT=32_000
# Pipeline steps and the approved skills they need (only those the operator offered in this run): tools._needs
STEP_SKILLS={'audit':('device_audit',('app-audit',)),
             'prd':('writing the PRD pair',('app-audit','android-app-build')),
             'design':('DIRECTIONS.md, directions/ captures and DESIGN.md',('android-app-build','frontend-design','ui-ux-pro-max','impeccable-native-references')),
             'code':('writing the prototype source',('android-app-build',)),
             'review':('capturing the prototype screens',('app-design-review',))}
LAUNCH_POLLS=5  # screen reads after a launch before a system window in front is reported
SETTLE,LAUNCH_SETTLE=0.6,1.5  # seconds before reading the screen an action led to (the UI finishes its transition)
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

LINE_FIELDS=(('content_lines','content',True),('old_lines','old_text',False),('new_lines','new_text',False))
def _joined(args):
    """Line-array text arguments as the string fields the file tools use: content_lines end with a newline (empty list:
    empty file); old_lines/new_lines are joined without one. Giving both forms of one field is refused."""
    out=dict(args)
    for lines,name,final in LINE_FIELDS:
        if lines not in out: continue
        if name in out: return Result(False,f'give {name} or {lines}, not both',code='INVALID_ARGUMENT')
        items=out.pop(lines)
        if any('\n' in x or '\r' in x for x in items): return Result(False,f'{lines} items must not contain line breaks',code='INVALID_ARGUMENT')
        out[name]='\n'.join(items)+('\n' if final and items else '')
    return out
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
    def __init__(self,root,executor=None,search_key=None,client=None,parallel=8,*,allow_write=True,index_path=None,capability_resolver=None,blobs=None,index=None,ide=None,language_server=None,documents=None,web=None,device=None,device_leases=None,audit_dir=None,skills=None,approve=(),line_args=False,deny_commands=()):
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
        self.artifacts=None; self.history_source=None; self.protected=(); self._sheet=None
        self.register('list_files','List workspace entries, excluding common generated and secret paths.',schema({'path':P},[]),self.list_files,True)
        self.register('read_file','Read numbered lines from a UTF-8 file and its SHA-256 for guarded edits.',schema({'path':P,'start':{'type':'integer','minimum':1},'end':{'type':'integer','minimum':1}},['path']),self.read_file,True)
        self.register('search_code','Search workspace text with ripgrep fixed-string matching.',schema({'query':S},['query']),self.search_code,True)
        if allow_write:
            # Text arguments: a string, or an array of lines (ADR-0014: a compatible endpoint cut multi-line string tool
            # arguments at the first newline while line arrays arrived intact). line_args offers only the array form.
            T=lambda **kw: {'type':'string','maxLength':MAX_FILE,**kw}
            L={'type':'array','maxItems':50_000,'items':{'type':'string','maxLength':MAX_FILE}}
            def text(name,lines,required=True,min_len=0):
                if line_args: return {lines:L},([[lines]] if required else [])
                return {name:T(**({'minLength':min_len} if min_len else {})),lines:L},([[name],[lines]] if required else [])
            def build(fields,base):
                props,alts={},[]
                for f in fields: pr,al=text(*f); props.update(pr); alts.append(al)
                sc={'type':'object','properties':{**base,**props},'required':list(base),'additionalProperties':False}
                choice=[a for a in alts if a]
                if choice: sc['allOf']=[{'anyOf':[{'required':r} for r in a]} for a in choice]
                return sc
            how=('Give text as an array of lines (content_lines/old_lines/new_lines; items must not contain newlines).' if line_args else
                 'Give text as a string (content/old_text/new_text) or as an array of lines (content_lines/old_lines/new_lines).')
            self.register('write_file','Create or replace UTF-8 file. For replacement supply SHA-256 returned by read_file; use absent for new files. Prefer edit_file for changes to existing files. '+how+' content_lines are joined with newlines and end with one.',
                build([('content','content_lines')],{'path':P,'expected_sha256':H}),self.write_file,False)
            self.register('edit_file','Replace one exact occurrence of old_text with new_text in an existing UTF-8 file. old_text must match exactly once (include surrounding lines). Requires SHA-256 from read_file. '+how,
                build([('old_text','old_lines',True,1),('new_text','new_lines')],{'path':P,'expected_sha256':{'type':'string','pattern':'^[a-f0-9]{64}$'}}),self.edit_file,False)
            change={'type':'object','additionalProperties':False,'required':['path','expected_sha256'],'properties':{'path':P,'expected_sha256':H,
                **text('content','content_lines',False)[0],**text('old_text','old_lines',False,1)[0],**text('new_text','new_lines',False)[0]}}
            self.register('apply_patch',f'Change several files as one transaction (at most {MAX_PATCH_FILES}). Every change is checked before anything is written (path policy, SHA-256 from read_file or absent, exact single match for edits); if any write then fails, the files already written are restored. Each change: {{path, expected_sha256, content}} to create or replace, or {{path, expected_sha256, old_text, new_text}} to edit. '+how,
                schema({'changes':{'type':'array','minItems':1,'maxItems':MAX_PATCH_FILES,'items':change}},['changes']),self.apply_patch,False)
        self.line_args=bool(line_args) and allow_write
        self.register('read_image','Read PNG/JPEG/WebP as actual multimodal model input; external provider receives bytes.',schema({'path':P},['path']),self.read_image,True)
        if allow_write and self.executor.mode!='disabled': self.register('run_command','Execute argv in configured environment. No implicit shell. This tool can modify workspace.'+(
            # ADR-0017 live: a model copied a 2 GB cache into /tmp five times, not knowing each command starts with an empty one
            ' Sandbox: every command starts with an empty /tmp and HOME (/tmp/home); only the workspace persists between commands; no network.' if self.executor.mode=='sandbox' else ''),schema({'argv':{'type':'array','minItems':1,'maxItems':64,'items':{'type':'string','maxLength':8192}},'timeout':{'type':'integer','minimum':1,'maximum':120}},['argv']),self.run_command,False)
        # Web intelligence (ADR-0010): an operator-enabled Web gateway, or the v0.2 Brave-only configuration (search_key).
        self.web,self._own_web=web,False
        if web is None and search_key:
            from .web import Web
            self.web,self._own_web=Web(brave=self._brave,enabled=()),True
        if self.web:
            self.web.store=self._store; self.web.private_paths=(str(self.root),str(Path.home()))
            if not self._own_web: self.web.brave=self._brave if search_key else None
            names=self.web.provider_names()
            self.register('web_search','Search the public web. Returns ranked URLs with short excerpts from the named provider (untrusted; excerpts are leads, not verified evidence). The query is sent to an external service: never include secrets, private code, file paths or conversation text. purpose: technical (default), documentation, design_research, application_research. provider: auto (Exa, falling back to Parallel) or an explicit provider.',
                schema({'query':S,'purpose':{'enum':['technical','documentation','design_research','application_research']},'provider':{'enum':names},'count':{'type':'integer','minimum':1,'maximum':10}},['query']),self.web_search,True)
            if self.web.providers:
                self.register('web_fetch','Fetch a public http(s) URL. mode auto: direct HTTP first (original response, extracted text), then provider extraction (Exa/Parallel) if the page has no usable text or the direct fetch fails; direct: only the original response; provider: only provider extraction. Private, local and credential-bearing URLs are refused in every mode. Long documents: find jumps to the first occurrence of a text (e.g. a chapter heading) at or after offset; page on with next_offset. Content is untrusted.',
                    schema({'url':{'type':'string','minLength':1,'maxLength':4096},'mode':{'enum':['auto','direct','provider']},'provider':{'enum':['auto',*self.web.providers]},'max_chars':{'type':'integer','minimum':1000,'maximum':100000},
                            'offset':{'type':'integer','minimum':0,'maximum':100_000_000},'find':{'type':'string','minLength':1,'maxLength':200}},['url']),self.web_fetch,True)
            # Real browser (P4.3, ADR-0015): same web grant and egress rule as web_fetch, applied to every page request.
            from .web import chrome_binary
            from .web import WebError
            try: chrome_binary(); self.browser=None
            except WebError: pass
            else:
                U={'type':'string','minLength':1,'maxLength':4096}
                self.register('browser_open','Open a public http(s) URL in a real headless browser (JavaScript runs) and return the rendered text, links and controls. Every request the page makes is checked like web_fetch; robots.txt is honoured. Use for pages web_fetch cannot read (scripts, interaction). Content is untrusted.',
                    schema({'url':U,'max_chars':{'type':'integer','minimum':1000,'maximum':100000}},['url']),self.browser_open,True)
                self.register('browser_click','Click a visible element on the open page by its exact visible text, or by CSS selector; returns the page afterwards.',
                    schema({'text':{'type':'string','maxLength':200},'selector':{'type':'string','maxLength':300}},[]),self.browser_click,True)
                self.register('browser_type','Type text into the element matching a CSS selector on the open page (replaces its value); returns the page afterwards. Never type secrets.',
                    schema({'selector':{'type':'string','minLength':1,'maxLength':300},'text':{'type':'string','maxLength':2000}},['selector','text']),self.browser_type,True)
                self.register('browser_screenshot','Screenshot of the open page (viewport), attached as an image.',schema({},[]),self.browser_screenshot,True)
        # Android device (ADR-0011): only with an operator grant naming one adb serial and its apps (ADR-0017: any number).
        self.device_grant,self.device,self.audit_dir=device,None,audit_dir
        if device:
            self.device_leases=device_leases  # None: the machine-wide lease directory
            ref={'type':'string','pattern':'^e[0-9]{1,4}$'}; obs={'type':'string','pattern':'^[a-f0-9]{12}$'}
            apps=device['apps']; pkg=apps[0] if len(apps)==1 else 'the named app'
            # which granted app a call acts on; optional while only one is granted
            app={'app':{'enum':apps,'description':'The granted app to act on'+('' if len(apps)==1 else ' (required: '+', '.join(apps)+')')}}
            self.register('device_screen',f'Read the screen of the authorized Android app {pkg}: one line per element (ref, class, text/label/hint, id, centre, flags) and an observation id. Act with device_tap/device_type/device_back naming that observation id (they act on that app). screenshot: also attach the native screenshot as model input.',
                schema({**app,'screenshot':{'type':'boolean'}},[]),self.device_screen,True)
            self.register('device_tap','Tap an element of the current observation; returns the screen the tap led to (no device_screen call needed). Refused if the observation is stale (the current screen is returned to act on), the element moved off or was disabled (STALE_ELEMENT), or another app is in front.',schema({'observation':obs,'element':ref},['observation','element']),self.device_tap,False)
            self.register('device_type','Focus a text field of the current observation, clear it and type text (A-Z a-z 0-9 space . _ @ -; at most 64 characters); returns the screen after typing.',schema({'observation':obs,'element':ref,'text':{'type':'string','pattern':'^[A-Za-z0-9 ._@-]{1,64}$'}},['observation','element','text']),self.device_type,False)
            self.register('device_back','Press Back; returns the screen it led to.',schema({'observation':obs},['observation']),self.device_back,False)
            if device.get('install'):
                self.register('device_install',f'Install an APK built in the workspace onto the device. Only a build of {pkg} is accepted (package name checked); no runtime permissions are granted.',
                    schema({**app,'path':P},['path']),self.device_install,False)
            if device.get('clean_install'):  # operator grant; every call also waits for the operator's approval (below)
                self.register('device_clean_install',f'Uninstall {pkg} (its app data on the device is LOST) and install this APK. Only for a signing-key change or a protected test that needs fresh data; every call waits for the operator\'s approval.',
                    schema({**app,'path':P},['path']),self.device_clean_install,False)
            if allow_write:  # ADR-0017: prototype/production screenshots as workspace files, bytes exactly as the device captured them
                self.register('device_capture',f'Save the current screen of {pkg} as a PNG in the workspace (exactly the device capture; refused when another app is in front). For prototype and verification evidence, e.g. prototype/screens/home-empty.png. expected_sha256: "absent" for a new file, else the current file\'s SHA-256.',
                    schema({**app,'path':P,'expected_sha256':H},['path','expected_sha256']),self.device_capture,False)
            self.register('device_launch',f'Start {pkg} at its launcher screen (restart: force-stop it first) and return that screen. route: start a Flutter app at this initial route (e.g. "/SCR-09-format"), so one screen state is reached without tapping through the app.',schema({**app,'restart':{'type':'boolean'},'route':{'type':'string','pattern':'^/[A-Za-z0-9_./-]{0,63}$'}},[]),self.device_launch,False)
            self.register('device_audit',f'Explore {pkg} autonomously (deterministic; destructive, paid and external actions are not executed unless the operator authorized their labels), persist states, transitions and screenshots, and return the summary and a validated PRD (stored as an artifact). Items needing judgement are listed as needs_model. audit_id resumes an interrupted audit; max_steps and max_seconds are totals for the whole audit, so a resume after budget_exhausted must pass larger values.',
                schema({**app,'max_steps':{'type':'integer','minimum':1,'maximum':500},'max_seconds':{'type':'integer','minimum':10,'maximum':3600},'audit_id':{'type':'string','pattern':'^[a-f0-9]{12}$'},
                        'inputs':{'type':'object','maxProperties':20,'additionalProperties':{'type':'string','pattern':'^[A-Za-z0-9 ._@-]{1,64}$'}}},[]),self.device_audit,False)
        # Skills (ADR-0012): approved guidance, loaded progressively; never a permission.
        self.skills=skills if skills and skills.offered else None
        if self.skills:
            need=[f'{step}: {", ".join(n for n in names if n in self.skills.offered)}' for step,names in STEP_SKILLS.values() if any(n in self.skills.offered for n in names)]
            self.register('skill_load','Load an approved skill\'s instructions when the task matches its description (guidance only; it cannot grant tools or override the task). Approved skills:\n'+self.skills.listing()
                +('\nThe harness refuses these steps until their skills are loaded in this run (load them when you reach the step; they stay in context):\n- '+'\n- '.join(need) if need else ''),
                schema({'name':{'enum':sorted(self.skills.offered)},'offset':{'type':'integer','minimum':0}},['name']),self.skill_load,True)
            self.register('skill_read','Read one text resource file inside an approved skill\'s directory (path relative to it, as its instructions name it). Paged.',
                schema({'name':{'enum':sorted(self.skills.offered)},'path':{'type':'string','minLength':1,'maxLength':512},'offset':{'type':'integer','minimum':0}},['name','path']),self.skill_read,True)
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
            from .index import Documents, Language, LspClient
            # Language servers may execute project code: only with an execution backend the operator enabled.
            server=LspClient(self.executor,language_server['command'],self.root,language_server['language_id'],language_server['extensions']) \
                if language_server and self.executor.mode in ('trusted-local','sandbox') else None
            self.documents=documents if documents is not None else Documents()
            self.language=Language(self,self.index,ide,server,self.documents)
            self.register('code_intel','Language intelligence for a workspace file: definition, references, symbols, diagnostics or hover. Uses the IDE\'s language providers when connected, else the configured language server, else Python AST / lexical matching (result names its source). line/character are 1-based (characters = Unicode code points, as read_file). Pass back document.version to reject stale positions.',
                schema({'action':{'enum':['definition','references','symbols','diagnostics','hover']},'path':P,'line':{'type':'integer','minimum':1},'character':{'type':'integer','minimum':1},'version':{'type':'string','maxLength':80}},['action','path']),self.code_intel,True)
            self.register('index_dependencies','Import records for a workspace file: what it imports (resolved to workspace files where possible) and which indexed files import it.',schema({'path':P},['path']),self.index_dependencies,True)
        # Q07 operator grant: tools whose every call waits for an operator decision before any effect (kernel pause/resume).
        bad=[n for n in approve if n not in self.entries or self.entries[n][2]]
        if bad: raise ValueError(f'approval applies to available tools with effects only: {", ".join(bad)}')
        self.approve=frozenset(approve)|({'device_clean_install'} if 'device_clean_install' in self.entries else set())
        # ADR-0017: executables the operator excluded for this run (e.g. emulator, avdmanager, sdkmanager, adb): environment
        # changes need a separate authorization, not a model's workaround for a failed build or device step.
        if any(not isinstance(x,str) or not re.fullmatch(r'[A-Za-z0-9._+-]{1,64}',x) for x in deny_commands): raise ValueError('deny_commands must be executable names')
        self.deny_commands=frozenset(deny_commands)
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
        # apply_patch grants nothing beyond write_file/edit_file (same paths, same checks): excluded for the same reason.
        return {'tools':sorted(n for n in self.entries if not n.startswith('history_') and n!='apply_patch'),'executor':self.executor.mode,'image':self.executor.image,'read_paths':list(self.executor.read_paths)} \
            | ({'device':self.device_grant} if self.device_grant else {}) | ({'skills':self.skills.fingerprint()} if getattr(self,'skills',None) else {}) \
            | ({'approve':sorted(self.approve)} if self.approve else {}) | ({'line_arguments':True} if self.line_args else {}) \
            | ({'deny_commands':sorted(self.deny_commands)} if self.deny_commands else {}) \
            | ({'overlay_paths':list(self.executor.overlay_paths)} if getattr(self.executor,'overlay_paths',()) else {})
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
    async def read_file(self,**kw):
        r=await asyncio.to_thread(self._read_text,**kw)
        # The PRD's screen wireframes arrive with their pictures (first page only, so paging does not resend the image)
        sheet=self.path(kw['path']).parent/'screens'/'SHEET-1.png'
        if r.ok and Path(kw['path']).name=='REFERENCE-PRD-2.md' and kw.get('start',1)==1 and sheet.is_file():
            r.image=image_data(sheet); r.text+=f'\n[attached: {Path(kw["path"]).parent.as_posix()}/screens/SHEET-1.png, the numbered screen designs (D-nn) of this reference]'
        return r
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
    def _write(self,path,content,expected_sha256,raw=None):
        p=self.path(path); raw=content.encode('utf-8') if raw is None else raw
        # Evaluator files, expected outcomes and reference evidence the operator protected for this run (ADR-0012).
        if any(p==x or p.is_relative_to(x) for x in self.protected): raise PolicyError('protected path: the operator reserved it for verification or evidence')
        if len(raw)>MAX_FILE: raise ValueError('file exceeds 1 MB limit')
        old=self._read(p) if os.path.lexists(p) else None
        actual=hashlib.sha256(old).hexdigest() if old is not None else 'absent'
        if actual!=expected_sha256: return Result(False,f'edit conflict; expected {expected_sha256}, current {actual}. Read again before editing.',code='CONFLICT')
        # Redacted tool output must never be written back over the real secret.
        if content and content.count(MARKER)>(old or b'').decode('utf-8','replace').count(MARKER):
            raise PolicyError('content contains a redaction placeholder from tool output; writing it would destroy the original value. Use edit_file on non-secret lines.')
        if old is not None and self.blobs:
            blob=self.blobs/actual
            if not blob.exists(): self._replace(blob,old)
        self._replace(p,raw)
        after=hashlib.sha256(raw).hexdigest()
        return Result(True,f'wrote {len(raw)} bytes; sha256={after}',mutations=[{'path':path,'before':actual,'after':after}])
    @staticmethod
    def _edited(raw,old_text,new_text):
        """New text with one exact occurrence replaced, or a CONFLICT Result."""
        text=raw.decode('utf-8')
        # read_file shows lines without CR; keep the file's CRLF convention.
        if '\r\n' in text and '\r' not in old_text: old_text,new_text=old_text.replace('\n','\r\n'),new_text.replace('\n','\r\n')
        n=text.count(old_text)
        if n!=1: return Result(False,f'old_text matched {n} times; it must match exactly once. Include more surrounding lines.',code='CONFLICT')
        return text.replace(old_text,new_text,1)
    def _edit(self,path,old_text,new_text,expected_sha256):
        raw=self._read(self.path(path)); actual=hashlib.sha256(raw).hexdigest()
        if actual!=expected_sha256: return Result(False,f'edit conflict; expected {expected_sha256}, current {actual}. Read again before editing.',code='CONFLICT')
        new=self._edited(raw,old_text,new_text)
        return new if isinstance(new,Result) else self._write(path,new,expected_sha256)
    def _patch(self,changes):
        """T01: all-or-nothing multi-file change. Preconditions for every file are checked before the first write; a later
        write failure restores the files already written (from preimages held in memory), then reports what remains."""
        paths=[c['path'] for c in changes]
        if len({str(self.path(x)) for x in paths})!=len(paths): return Result(False,'each file may appear only once in a patch',code='INVALID_ARGUMENT')
        plan=[]
        for c in changes:
            if ('content' in c)==('old_text' in c) or ('old_text' in c)!=('new_text' in c): return Result(False,f'{c["path"]}: give content, or old_text with new_text',code='INVALID_ARGUMENT')
            p=self.path(c['path'])
            if any(p==x or p.is_relative_to(x) for x in self.protected): raise PolicyError(f'{c["path"]}: protected path: the operator reserved it for verification or evidence')
            old=self._read(p) if os.path.lexists(p) else None
            actual=hashlib.sha256(old).hexdigest() if old is not None else 'absent'
            if actual!=c['expected_sha256']: return Result(False,f'{c["path"]}: edit conflict; expected {c["expected_sha256"]}, current {actual}. Nothing was written.',code='CONFLICT')
            if 'old_text' in c:
                if old is None: return Result(False,f'{c["path"]}: cannot edit a file that does not exist',code='NOT_FOUND')
                new=self._edited(old,c['old_text'],c['new_text'])
                if isinstance(new,Result): return Result(False,f'{c["path"]}: {new.text} Nothing was written.',code=new.code)
            else: new=c['content']
            if len(new.encode('utf-8'))>MAX_FILE: return Result(False,f'{c["path"]}: file exceeds 1 MB limit. Nothing was written.',code='INVALID_ARGUMENT')
            plan.append((c['path'],new,actual,old))
        done=[]
        try:
            for path,new,before,old in plan:
                r=self._write(path,new,before)
                if not r.ok: raise RuntimeError(r.text)
                done.append((r.mutations[0],old))
        except Exception as exc:
            left=[]
            for m,old in reversed(done):
                try:
                    if self._hash(m['path'])!=m['after']: raise OSError('changed during rollback')
                    if old is None: os.unlink(self.path(m['path']))
                    else: self._replace(self.path(m['path']),old)
                except (OSError,ValueError): left.append(m)
            msg=f'patch failed at {path}: {type(exc).__name__}: {str(exc)[:300]}; '+('all written files restored' if not left else f'{len(left)} file(s) could not be restored')
            return Result(False,msg,code='CONFLICT' if isinstance(exc,RuntimeError) else 'INTERNAL',mutations=left[::-1])
        return Result(True,'applied '+', '.join(f'{m["path"]} sha256={m["after"]}' for m,_ in done),mutations=[m for m,_ in done])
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
    async def write_file(self,**kw):
        kw=_joined(kw); return kw if isinstance(kw,Result) else self._unsaved(kw['path']) or await self._mutate(self._write,**kw)
    async def edit_file(self,**kw):
        kw=_joined(kw); return kw if isinstance(kw,Result) else self._unsaved(kw['path']) or await self._mutate(self._edit,**kw)
    async def apply_patch(self,changes):
        changes=[_joined(c) for c in changes]
        if (bad:=next((c for c in changes if isinstance(c,Result)),None)): return bad
        for c in changes:
            if (r:=self._unsaved(c['path'])): return r
        return await self._mutate(self._patch,changes=changes)
    def intent(self,call):
        """Journal record for a validated call, computed before any effect."""
        entry=self.entries.get(call.name)
        effect='none' if call.error or not entry else 'read' if entry[2] else 'file_write' if call.name in ('write_file','edit_file','device_capture') else 'file_patch' if call.name=='apply_patch' else 'exec'
        i={'call_id':call.id,'name':call.name,'effect':effect,'args_digest':hashlib.sha256(json.dumps(call.arguments,sort_keys=True).encode()).hexdigest()}
        if effect=='file_write':
            i['path']=call.arguments.get('path'); i['before']=call.arguments.get('expected_sha256')
            if call.name=='write_file' and isinstance(call.arguments.get('content'),str): i['after']=hashlib.sha256(call.arguments['content'].encode()).hexdigest()
        elif effect=='file_patch':
            # The manifest (one entry per file) is journaled in the path column as JSON; after is known for content changes only.
            i['path']=json.dumps([{'path':c.get('path'),'before':c.get('expected_sha256'),
                'after':hashlib.sha256(c['content'].encode()).hexdigest() if isinstance(c.get('content'),str) else None} for c in call.arguments.get('changes') or ()])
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
        if action['effect']=='file_patch':
            # All files at their preconditions: not applied. All at known results: applied. Anything else (a partial write,
            # an edit whose result is unknown): UNKNOWN, so the operator inspects before anything continues.
            try: states=[(self._hash(f['path']),f) for f in json.loads(action['path'])]
            except (OSError,ValueError,TypeError): return 'UNKNOWN'
            if all(h==f['before'] for h,f in states): return 'NOT_APPLIED'
            if all(f['after'] and h==f['after'] for h,f in states): return 'APPLIED'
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
        end=min(len(text),offset+limit)  # next_offset: ADR-0016 live, a model re-read offset 0 eleven times without it
        return Result(True,json.dumps({'artifact':artifact,'total_chars':len(text),'offset':offset,'next_offset':end if end<len(text) else None,
                                       'remaining_chars':len(text)-end,'text':text[offset:end]},ensure_ascii=False))
    def _journal(self):
        src,cid=self.history_source,CALL_ID.get()
        if not src or not cid: return None
        return lambda state,**detail: src[0].provision(src[1],cid,state,detail)
    async def run_capability(self,capability,argv,timeout=60): return await self.resolver.run(capability,argv,timeout,self._journal())
    async def run_command(self,argv,timeout=60):
        # Commands get no stdin, so a command that reads it can only wait out its timeout (ADR-0016 live: `cat /dev/stdin`
        # sent 15 times, 60 s each). Refused before it starts, with the way to do what it was presumably for.
        if any(a in ('/dev/stdin','/proc/self/fd/0','-') for a in argv[1:]) or (len(argv)==1 and os.path.basename(argv[0]) in ('cat','tee','python3','python','sh','bash')):
            return Result(False,'Not run: commands get no standard input here, so this would only wait until its timeout. To create or change a file, use write_file or edit_file (content_lines); to run a script, write it to a file first and pass its path.',code='INVALID_ARGUMENT')
        # ADR-0017 live (Mistral Large 4, Q1): 37 of 123 calls packed several arguments into one string (`-n", "-e", "x`) or used shell
        # operators in an argv that runs no shell; each ran, failed confusingly and was retried. Refused before running, with the fix.
        if (m:=next((x for x in argv[1:] if re.match(r'[^"]*",\s*"',x)),None)):
            return Result(False,f'Not run: the argument {m[:80]!r} contains `", "`, so several arguments were encoded into one string. Give each argument as its own array item, e.g. ["grep", "-n", "Unresolved", "FILE"].',code='INVALID_ARGUMENT')
        if os.path.basename(argv[0]) not in ('sh','bash','dash') and (ops:=sorted({x for x in argv[1:] if x in ('|','>','>>','<','&&','||','2>&1')})):
            return Result(False,f'Not run: {" ".join(ops)} are shell operators, but argv is executed directly without a shell. Use ["sh", "-c", "<the whole command line>"] for pipes and redirection.',code='INVALID_ARGUMENT')
        # Device tools wait for the screen they lead to; a sleep only costs a model request (live: 73 of 731 requests).
        if 'device_screen' in self.entries and os.path.basename(argv[0])=='sleep':
            return Result(False,'Not run: device_tap, device_back, device_type and device_launch already wait and return the screen they led to; read it there instead of sleeping.',code='INVALID_ARGUMENT')
        # Every word of the argv is checked, so `bash -c "... /sdk/emulator/emulator -avd x"` is caught as well (ADR-0016 3r live).
        hit=sorted(self.deny_commands.intersection(os.path.basename(w) for w in re.split(r'[\s;&|()`<>"\'=]+',' '.join(argv)) if w)) if self.deny_commands else []
        if hit: return Result(False,f'Not run: {", ".join(hit)} is excluded from this run by the operator. Changing the execution environment (emulators, SDK or toolchain installs, direct device commands) needs a separate operator authorization. '
                              'Device work goes through the device_* tools. If the approved build or device step cannot work, stop and report the exact blocker with its output.',code='DENIED')
        r=await self.executor.run(argv,timeout)
        capability=self.resolver.by_executable(argv[0]) if r.code=='DEPENDENCY_MISSING' and self.resolver else None
        if not capability: return r
        # The exec itself failed, so the command never started: provisioning its executable and running it once more is
        # safe. Exactly one retry, restricted to catalog tools with this executable name (no alternative with other argv).
        return await self.resolver.run(capability,argv[1:],timeout,self._journal(),executable=argv[0])
    async def _brave(self,query,count):
        # Retained optional Brave adapter (operator key only; never the default when MCP providers are enabled).
        response=await self.client.get('https://api.search.brave.com/res/v1/web/search',params={'q':query,'count':count},headers={'X-Subscription-Token':self.search_key,'Accept':'application/json'})
        response.raise_for_status()
        return [{'url':x['url'],'title':x.get('title'),'excerpt':x.get('description') or ''} for x in response.json().get('web',{}).get('results',[]) if isinstance(x.get('url'),str)]
    async def _web(self,coro):
        from .web import WebError
        codes={'UNAVAILABLE':'NETWORK_ERROR','MALFORMED':'NETWORK_ERROR','EMPTY':'NOT_FOUND','ROBOTS_DISALLOWED':'DENIED','BROWSER_ERROR':'INTERNAL'}
        try: return Result(True,json.dumps(await coro,ensure_ascii=False))
        except WebError as e: return Result(False,str(e),code=codes.get(e.code,e.code))
    async def web_search(self,query,purpose='technical',provider='auto',count=5): return await self._web(self.web.search(query,purpose,provider,count))
    async def web_fetch(self,url,mode='auto',provider='auto',max_chars=20000,offset=0,find=None): return await self._web(self.web.fetch(url,mode,provider,max_chars,offset,find))
    def _browser(self):
        if self.browser is None:
            from .web import Browser
            self.browser=Browser()
        return self.browser
    async def browser_open(self,url,max_chars=20000): return await self._web(self._browser().open(url,max_chars))
    async def browser_click(self,text=None,selector=None):
        if not text and not selector: return Result(False,'give text or selector',code='INVALID_ARGUMENT')
        return await self._web(self._browser().click(text,selector))
    async def browser_type(self,selector,text): return await self._web(self._browser().type(selector,text))
    async def browser_screenshot(self):
        from .web import WebError
        try: png=await self._browser().screenshot()
        except WebError as e: return Result(False,str(e),code='NETWORK_ERROR')
        sha=self._store(png,'image/png')
        return Result(True,json.dumps({'kind':'browser_screenshot','bytes':len(png),'artifact':sha}),image={'mime':'image/png','data':base64.b64encode(png).decode()},artifact=sha)
    async def skill_load(self,name,offset=0):
        from .skills import SkillError
        # ADR-0018 §6: which approved revision was read is journaled, so skill use can be tied to rendered outcomes later
        try: return Result(True,self.skills.load(name,set(self.entries),offset),observation={'kind':'skill_load','name':name,'digest':self.skills.offered[name]['digest'],'offset':offset})
        except SkillError as e: return Result(False,str(e),code='DENIED')
    async def skill_read(self,name,path,offset=0):
        from .skills import SkillError
        try: return Result(True,self.skills.read(name,path,offset),observation={'kind':'skill_read','name':name,'path':path,'digest':self.skills.offered[name]['digest'],'offset':offset})
        except SkillError as e: return Result(False,str(e),code='DENIED')
    async def _dev(self):
        from .device import AndroidDevice
        if self.device is None:
            rid=self.history_source[1] if self.history_source else None
            self.device=await AndroidDevice(self.device_grant['serial'],self.device_grant['apps'][0],self.device_leases,{'run_id':rid}).open()
        return self.device
    async def _device(self,coro_fn,app=None,current=False):
        """current: act on the app of the current observation (tap, type, back); otherwise on `app`, which must be named while several are granted."""
        from .device import DeviceError
        codes={'STALE_SCREEN':'CONFLICT','STALE_ELEMENT':'CONFLICT','STALE_TARGET':'CONFLICT','DEVICE_BUSY':'CONFLICT','SIGNATURE_MISMATCH':'CONFLICT','UNAVAILABLE':'NETWORK_ERROR'}
        apps=self.device_grant['apps']
        if app is None and len(apps)>1 and not current: return Result(False,f'name the app: one of {", ".join(apps)}',code='INVALID_ARGUMENT')
        if app is not None and app not in apps: return Result(False,f'{app} is not granted (granted: {", ".join(apps)})',code='DENIED')
        try:
            d=await self._dev()
            if not current: await d.use(app or apps[0])
            return await coro_fn(d)
        except DeviceError as e: return Result(False,f'{e.code}: {e}',code=codes.get(e.code,e.code if e.code in ERROR_CODES else 'INTERNAL'))
    async def device_screen(self,screenshot=False,app=None):
        return await self._device(lambda d: self._screen(d,screenshot),app)
    async def _after(self,d,done,settle=None):
        """An action's result followed by the screen it led to: one model request per action instead of two (live: 144 taps
        each followed by a device_screen request, plus 73 sleep requests waiting for the UI)."""
        await asyncio.sleep(SETTLE if settle is None else settle)
        r=await self._screen(d)
        r.text=f'{done() if callable(done) else done}; the screen now:\n{r.text}'
        return r
    async def _stale(self,d,e):
        """A refused action on an old observation, answered with the current screen so the next call can act on it."""
        r=await self._screen(d)
        return Result(False,f'{e.code}: {e}. Current screen (act on this observation):\n{r.text}',code='CONFLICT' if e.code.startswith('STALE') else 'NOT_FOUND',observation=r.observation)
    async def _act(self,d,action,done,settle=None):
        from .device import DeviceError
        try: await action()
        except DeviceError as e:
            if e.code in ('STALE_SCREEN','STALE_ELEMENT','NOT_FOUND'): return await self._stale(d,e)
            raise
        return await self._after(d,done,settle)
    async def _screen(self,d,screenshot=False):
        from .device import compact
        o=await d.observe(screenshot)
        head=f'observation {o["id"]} · foreground {o["package"]}/{o["activity"]}'+('' if d.in_app(o) else f' (NOT the authorized app {d.package}: actions are refused; use device_back or device_launch)')
        c=await d.crash() if not d.in_app(o) and hasattr(d,'crash') else None
        if c: head+=f'\nThe authorized app {d.package} CRASHED (system crash log, {c["at"]}): {c["exception"]}'+(f' {c["frame"]}' if c['frame'] else '')+'. Fix the cause in the source, rebuild and reinstall; relaunching will crash again.'
        img={'mime':'image/png','data':base64.b64encode(o['png']).decode()} if screenshot else None
        sha=self._store(o['png'],'image/png') if screenshot and d.in_app(o) else None
        # another app's content never reaches the model, not even its id-less views
        # Q05 provenance, journaled with the action: which device, observation, app window and screenshot bytes
        prov={'kind':'device_screen','serial':d.serial,'device_build':getattr(d,'device_build',None),'observation':o['id'],'package':o['package'],'activity':o['activity'],'screenshot':sha,'ts':o.get('ts')}
        if o['package'] is None:  # lock screen, notification shade or a system dialog: polling will not clear it
            return Result(False,head+': a system window is in front. Try device_back or device_launch once; if it stays, the operator must unlock or clear the device (do not wait and retry).',
                          code='DEVICE_BLOCKED',observation=prov)
        return Result(True,head+('\n'+compact(o['elements']) if d.in_app(o) else ''),img if d.in_app(o) else None,observation=prov,artifact=sha if d.in_app(o) else None)
    async def device_tap(self,observation,element):
        async def go(d):
            hit={}
            async def tap(): hit.update(await d.tap(observation,element))
            return await self._act(d,tap,lambda: f'tapped {element} at {hit["at"][0]},{hit["at"][1]}')
        return await self._device(go,current=True)
    async def device_type(self,observation,element,text):
        async def go(d): return await self._act(d,lambda: d.type_text(observation,element,text),lambda: f'typed into {element}')
        return await self._device(go,current=True)
    async def device_back(self,observation):
        async def go(d): return await self._act(d,lambda: d.key(observation,'back'),lambda: 'pressed Back')
        return await self._device(go,current=True)
    async def device_capture(self,path,expected_sha256,app=None):
        if not path.endswith('.png'): return Result(False,'path must end in .png',code='INVALID_ARGUMENT')
        async def go(d):
            o=await d.observe(True)
            if not d.in_app(o): return Result(False,f'{o["package"] or "a system window"} is in front, not {d.package}: nothing captured',code='DEVICE_BLOCKED' if o['package'] is None else 'CONFLICT')
            r=await self._mutate(self._write,path=path,content='',expected_sha256=expected_sha256,raw=o['png'])
            if r.ok:
                from .design import screen_checks
                env=await d.environment() if hasattr(d,'environment') else getattr(d,'display',None)
                found=screen_checks(o['elements'],env)
                from .design import look, MONOCHROME, label
                tone=look(o['png'])
                if found is not None and tone and tone['coloured']<MONOCHROME: found.append({'check':'monochrome','severity':'minor','element':'screen','detail':f'{tone["coloured"]:.1%} of the content area is coloured ({tone["hues"]} hue group(s)): colour carries no role here'})
                if found is not None and self.history_source:
                    ref=self._reference_texts()
                    found+=[{'check':'copied-text','severity':'major','element':label(e)[:60],'detail':'the same words as a reference app screen; write our own'} for e in o['elements'] if ' '.join(label(e).split()).casefold() in ref]
                # After a harness restart no install ran in this process: read the installed build from the device (live: 25
                # captures recorded with no build were rejected by the gate and all of them were taken again)
                if getattr(d,'installed_sha',None) is None and hasattr(d,'installed_build'): d.installed_sha=await d.installed_build()
                build=getattr(d,'installed_sha',None)
                # ADR-0018 §3 provenance: these bytes are this device observation of this installed build, with its measured
                # environment and objective layout results; the design gate trusts a screenshot only through this record
                r.observation={'kind':'device_capture','path':path,'sha256':hashlib.sha256(o['png']).hexdigest(),'serial':d.serial,'device_build':getattr(d,'device_build',None),
                               'observation':o['id'],'package':o['package'],'activity':o['activity'],'build':build,'env':env,'findings':found,'look':tone,'ts':o.get('ts')}
                r.image={'mime':'image/png','data':base64.b64encode(o['png']).decode()}  # look at every capture: 0 of 69 were viewed live
                r.text=f'captured observation {o["id"]} ({o["activity"]}) to {path} (image attached: judge it)'+(f' from build {build[:12]}' if build else ' (installed build unknown: install it with device_install before capturing evidence)')+'; '+r.text+(f'; {len(found)} objective layout finding(s): '+'; '.join(f'{f["check"]} {f["element"]!r} {f["detail"]}' for f in found[:6]) if found else '')
                if (old:=self._other_builds(path,build)): r.text+=f'\nThese captures in the same folder come from another build and will be refused as evidence; retake only them: {", ".join(old)}'
            return r
        return await self._device(go,app)
    def _other_builds(self,path,build):
        """Files beside `path` whose journaled capture came from a different build than `build` (live: four builds were mixed
        in one folder and the model learnt it only at submission, after 25 captures)."""
        if not self.history_source or not build: return []
        state,rid=self.history_source[0],self.history_source[1]
        by_sha={a['observation']['sha256']:a['observation'].get('build') for a in state.actions(rid) if a['name']=='device_capture' and a['ok'] and a['observation'] and a['observation'].get('sha256')}
        here=self.path(path); folder=here.parent
        out=[]
        for f in sorted(folder.glob('*.png')) if folder.is_dir() else ():
            if f==here: continue  # this capture is journaled only after the call returns
            b=by_sha.get(hashlib.sha256(f.read_bytes()).hexdigest(),'')
            if b!=build: out.append(f.name)
        return out
    async def device_clean_install(self,path,app=None): return await self.device_install(path,clean=True,app=app)
    async def device_install(self,path,clean=False,app=None):
        p=self.path(path)
        if not p.is_file() or p.suffix!='.apk' or p.stat().st_size>300_000_000: return Result(False,'path must be an .apk file in the workspace (at most 300 MB)',code='INVALID_ARGUMENT')
        async def go(d):
            v=await d.install(p,clean); n=getattr(d,'signing_note',''); d.installed_sha=hashlib.sha256(p.read_bytes()).hexdigest()
            return Result(True,f'installed {path} ({", ".join(v)})'+(f'; {n}' if n else '')+'; launch it with device_launch',
                          observation={'kind':'device_install','path':path,'apk_sha256':d.installed_sha,'package':d.package,'serial':d.serial,'version':v})
        return await self._device(go,app)
    async def device_launch(self,restart=False,route=None,app=None):
        async def go(d):
            await (d.launch(restart,route) if route else d.launch(restart))
            # live CPH2471: a cold debug start takes ~10 s and focus is briefly empty after it; poll before reporting a blocked device
            for _ in range(LAUNCH_POLLS):
                r=await self._after(d,f'launched {d.package}'+(f' at route {route}' if route else ''),LAUNCH_SETTLE)
                if r.code!='DEVICE_BLOCKED': break
            return r
        return await self._device(go,app)
    async def device_audit(self,max_steps=None,max_seconds=None,audit_id=None,inputs=None,app=None):
        from .audit import Explorer
        from .prd import generate
        if not self.history_source: return Result(False,'device_audit runs inside a run (its state database holds the audit)',code='UNSUPPORTED')
        async def go(d):
            state=self.history_source[0]
            # Omitted budgets: 150 steps / 900 s for a new audit, and that much more than already used on a resume (ADR-0016 live:
            # a model resumed ten times without max_steps). Explicit values are totals for the whole audit.
            row=state.db.execute('SELECT stats FROM audits WHERE id=?',(audit_id,)).fetchone() if audit_id else None
            used=json.loads(row[0] or '{}') if row else {}
            cfg={'max_steps':max_steps if max_steps is not None else used.get('steps',0)+150,'max_seconds':max_seconds if max_seconds is not None else int(used.get('elapsed',0))+900}
            cfg['max_actions']=cfg['max_steps']  # one interaction per step at most: the step total is the limit
            ex=Explorer(d,state,audit_id,{**cfg,'inputs':inputs or {},'allow':self.device_grant['allow']})
            from .device import DeviceError
            async def put(p,content='',raw=None):
                q=self.path(p)
                if raw is not None and q.is_file() and q.read_bytes()==raw: return 'unchanged'  # a screenshot already exported
                w=await self._mutate(self._write,path=p,content=content,raw=raw,expected_sha256=hashlib.sha256(q.read_bytes()).hexdigest() if q.is_file() else 'absent')
                return 'written' if w.ok else w.text
            async def export(aid):
                # ADR-0017: the audit's own record reaches the workspace as files (journaled writes), so PRD synthesis cites it, never
                # retypes it. Also after a driver failure (live: 53 recorded states of an app stayed in SQLite, so the PRD called its
                # reading plans UNKNOWN). Screenshots too, named by the SHA-256 prefix EVIDENCE.md cites, for read_image.
                r=generate(state.db,aid); files={}
                for name,text in (('REFERENCE-PRD-1.md',r['prd1']),('REFERENCE-PRD-2.md',r['prd2']),('EVIDENCE.md',r['evidence'])):
                    files[f'audit/{d.package}/{name}']=await put(f'audit/{d.package}/{name}',text)
                shots=[x for (x,) in state.db.execute('SELECT screenshot FROM audit_states WHERE audit_id=? AND screenshot IS NOT NULL',(aid,))]
                art=next((Path(f).with_name(Path(f).stem+'-artifacts') for _,n,f in state.db.execute('PRAGMA database_list') if n=='main' and f),None)
                saved=0
                for sh in shots:
                    f=art/sh[:2]/sh if art else None
                    if f and f.is_file() and (await put(f'audit/{d.package}/screens/{sh[:12]}.png',raw=f.read_bytes())) in ('written','unchanged'): saved+=1
                from .design import sheet
                from .prd import SHEET_SIZE
                ev=r['structured']['evidence']; designs=sorted((int(i[1:]),x['screenshot']) for i,x in ev.items() if i[0]=='D' and x.get('screenshot'))
                sheets=[]
                for k in range(0,len(designs),SHEET_SIZE):
                    items=[(n,f.read_bytes()) for n,sh in designs[k:k+SHEET_SIZE] if art and (f:=art/sh[:2]/sh).is_file()]
                    if not items: continue
                    png=await asyncio.to_thread(sheet,items); name=f'audit/{d.package}/screens/SHEET-{k//SHEET_SIZE+1}.png'
                    if (await put(name,raw=png)) in ('written','unchanged'): sheets.append((name,png))
                self._sheet=sheets[0][1] if sheets else None
                return r,files,(f'audit/{d.package}/screens/: {saved} of {len(shots)} state screenshots (file name = SHA-256 prefix cited in EVIDENCE.md)'
                                +(f'; every screen design (D-nn) numbered on {", ".join(n for n,_ in sheets)} (the first is attached: look at the reference before designing; read_image the others and the full screenshots REFERENCE-PRD-2.md names)' if sheets else ''))
            failed_before=bool(used.get('error'))
            try: summary=await ex.run()
            except DeviceError as e:  # progress made before a driver failure is part of the result (not "no change")
                n=state.db.execute('SELECT count(*) FROM audit_states WHERE audit_id=?',(ex.id,)).fetchone()[0]
                try: _,files,shots=await export(ex.id); kept='; its record so far is in '+', '.join(files)+'; '+shots
                except Exception as x: kept=f'; exporting its partial record failed: {type(x).__name__}: {str(x)[:200]}'
                # live: a model resumed one audit 5+ times after the same driver death; each resume added only a few steps
                nxt=('do not resume it again: the driver failed on this audit before. Write the PRD from the exported record and mark what it lacks as UNKNOWN'
                     if failed_before else 'resume once with the same audit_id; if it fails again, use the exported record')
                raise DeviceError(e.code,f'{e} (audit {ex.id} so far: {ex.stats["steps"]} steps, {n} states{kept}; {nxt})') from None
            r,files,shots=await export(ex.id)
            sha=self._store(r['prd1'].encode(),'text/markdown'); sha2=self._store(r['prd2'].encode(),'text/markdown')
            needs=[json.loads(x)['needs_model'] for (x,) in state.db.execute("SELECT detail FROM audit_events WHERE audit_id=? AND detail LIKE '%needs_model%'",(ex.id,))]
            img={'mime':'image/png','data':base64.b64encode(self._sheet).decode()} if self._sheet else None
            return Result(True,json.dumps({**summary,'prd_artifact':sha,'prd2_artifact':sha2,'prd_problems':r['problems'],'needs_model':needs,'files':files,'screenshots':shots},ensure_ascii=False),img,artifact=sha)
        return await self._device(go,app)
    def _done(self):
        state,rid=self.history_source[0],self.history_source[1]
        return [a for a in state.actions(rid) if a['ok'] and a['observation']]
    def _needs(self,name,args):
        """What a pipeline step needs before it runs, checked when the step is taken. Live two-Bible run: the design skills were
        offered and never loaded (0 of 4), no direction was rendered, and the UI fell back to framework defaults."""
        if not self.history_source: return None
        from . import objective as O
        bind=((self.history_source[2].get('objective_state') or {}).get('gate') or {}).get('bind') or {}
        paths=[posixpath.normpath(x) for x in ([args.get('path')] if args.get('path') else [c.get('path') for c in args.get('changes') or ()]) if x]
        if name not in ('write_file','edit_file','apply_patch','device_capture','device_audit') or (not paths and name!='device_audit'): return None
        under=lambda role: role in bind and any(x==posixpath.normpath(bind[role]) or x.startswith(posixpath.normpath(bind[role])+'/') for x in paths)
        base=posixpath.dirname(posixpath.normpath(bind['design'])) if 'design' in bind else None
        design=under('design') or base is not None and any(posixpath.relpath(x,base or '.')=='DIRECTIONS.md' or posixpath.relpath(x,base or '.').startswith('directions/') for x in paths)
        steps=[k for k,hit in (('audit',name=='device_audit'),('prd',under('prd1') or under('prd2')),('design',design),('code',under('source')),('review',name=='device_capture' and under('screenshots'))) if hit]
        journal=self._done()
        if self.skills:
            loaded={a['observation'].get('name') for a in journal if a['name']=='skill_load'}
            missing=sorted({n for k in steps for n in STEP_SKILLS[k][1] if n in self.skills.offered and n not in loaded})
            if missing: return Result(False,f'Not run: this step ({", ".join(STEP_SKILLS[k][0] for k in steps)}) needs the approved guidance first: '+', '.join(f'skill_load("{n}")' for n in missing)+'. Load each once (it stays in context), follow it, then repeat this call.',code='DEPENDENCY_MISSING')
        # Stage A before the design contract: alternatives rendered on the device and compared (android-app-build §2)
        if under('design') and self.skills and 'android-app-build' in self.skills.offered and not self.path(bind['design']).exists() and (problems:=O.stage_a(self.root,bind,[a['observation'] for a in journal])):
            return Result(False,'Not written: '+bind['design']+' comes after creative direction. '+'; '.join(problems)+'.',code='DEPENDENCY_MISSING')
        return None
    def _reference_texts(self):
        """Short visible strings (3-6 words) of every audited reference screen: titles and labels a redesign must not copy."""
        out=set()
        for (els,) in self.history_source[0].db.execute('SELECT elements FROM audit_states'):
            for e in json.loads(els or '[]'):
                t=' '.join(str(e.get('text') or e.get('label') or '').split())
                if 3<=len(t.split())<=6 and re.search('[A-Za-z]{3}',t): out.add(t.casefold())
        return out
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
        if (r:=self._needs(call.name,call.arguments)): return r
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
            a=call.arguments if isinstance(call.arguments,dict) else {}
            # What the call acted on (path, command, query), for progress display; redacted and capped.
            target=next((a[k] for k in ('path','argv','command','query','url','name','paths') if a.get(k)),None)
            emit('tool',{'id':call.id,'name':call.name,'ok':result.ok,'code':result.code,'ms':round((time.perf_counter()-start)*1000,3),
                         **({'target':redact(target if isinstance(target,str) else json.dumps(target,ensure_ascii=False))[0][:160]} if target else {})})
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
        if getattr(self,'device',None): await self.device.close()
        if getattr(self,'browser',None): await self.browser.close()
        if getattr(self,'language',None) and self.language.server: await self.language.server.close()
        if self._own_index: self.index.close()
        if self._own_web: await self.web.close()
        await self.client.aclose()
