"""Capability registry and dependency provisioning (plan section 11; ADR-0008).

Identities are separate: a capability (what the agent needs, e.g. ``image.crop``) maps to an ordered list of approved
tools. Each tool has an executable identity (command name), a package identity (ecosystem, name, version) and exactly one
installation mechanism: installed | wheel | npm | archive. The catalog is operator-controlled, lives outside the
workspace and is not writable through task tools.

Resolution order: installed trusted tool -> verified cache -> approved alternative -> approved external dependency.
Provisioning: PROPOSE -> APPROVE -> DOWNLOAD -> VERIFY -> INSTALL -> SMOKE -> READY (then EXECUTE), or
DENIED/BLOCKED/FAILED/CANCELLED; every transition is journaled before the step runs. Artifacts are digest-verified on
the host and installed offline through the shared execution backend (sandbox: no network, cache entry the only
writable path). Nothing is installed globally, no sudo, no package install scripts, no provider credentials.
"""
import asyncio
import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit
import httpx
from .execution import subprocess_run, base_env, lock_exclusive
from .types import Result

SAFE_ID=re.compile(r'^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}$')
SAFE_FILE=re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,199}$')
# Bumped when provisioning semantics change; part of every cache key.
POLICY_VERSION=1
MECHANISMS={'installed':None,'wheel':'pypi','npm':'npm','archive':'archive'}
SUFFIXES={'wheel':('.whl',),'npm':('.tgz',),'archive':('.tar.gz','.tgz','.tar.xz','.tar.bz2','.tar')}
MAX_ARTIFACT=256_000_000
MAX_MEMBERS=20_000
LOOPBACK=('127.0.0.1','localhost','::1')
# Public origins the maintainer approved as candidates (2026-12-09). A catalog may list only these (or loopback test
# origins); each tool still needs an exact, hash-pinned closure and its own approval.
APPROVED_ORIGINS=frozenset({'https://pypi.org','https://files.pythonhosted.org','https://registry.npmjs.org'})
MAX_REDIRECTS=5
EXE='.exe' if os.name=='nt' else ''
BIN='Scripts' if os.name=='nt' else 'bin'
# Where "installed trusted tools" are looked up: system directories only, never the workspace or a venv.
# shortcut: fixed list (Homebrew /opt/homebrew/bin is not trusted by default); add a catalog override if operators need one.
TRUSTED_PATH=os.environ.get('PATH','') if os.name=='nt' else '/usr/local/bin:/usr/bin:/bin'
LABEL={'provisioned':'provisioned and verified','cache':'cached capability','installed':'installed capability'}

def platform_tag(): return f'{sys.platform}-{platform.machine().lower()}'

def origin(url):
    u=urlsplit(url); return f'{u.scheme}://{u.netloc}'

def wheel_compatible(filename):
    """Coarse wheel-tag check for the running interpreter; pip's own tag check at install is authoritative."""
    parts=filename[:-4].split('-')
    if len(parts) not in (5,6): return False
    pys,abis,plats=(x.split('.') for x in parts[-3:])
    v=sys.version_info; cp=f'cp{v.major}{v.minor}'; m=platform.machine().lower()
    word={'linux':'linux','darwin':'macosx','win32':'win'}.get(sys.platform,sys.platform)
    py_ok=any(t in ('py3',f'py{v.major}{v.minor}',cp) or ('abi3' in abis and re.fullmatch(r'cp3\d+',t) and int(t[3:])<=v.minor) for t in pys)
    abi_ok=any(a in ('none','abi3',cp) for a in abis)
    plat_ok=any(p=='any' or (word in p and (p.endswith('_'+m) or p.endswith('_universal2'))) for p in plats)
    return py_ok and abi_ok and plat_ok

class ProvisionError(Exception):
    def __init__(self,code,message,state='FAILED',**detail):
        super().__init__(message); self.code,self.state,self.detail=code,state,detail

@dataclass(frozen=True)
class Artifact:
    file: str
    source: str
    algo: str
    digest: str
    @property
    def remote(self): return self.source.startswith(('https://','http://'))

@dataclass(frozen=True)
class Tool:
    id: str
    executable: str
    install: str
    package: dict | None
    artifacts: tuple
    platforms: tuple
    smoke: tuple
    smoke_exit: int
    smoke_output: str | None
    path: str | None
    approved: bool
    license: str | None
    spec: str

def _tool(tid,e,root):
    if not SAFE_ID.fullmatch(tid) or not isinstance(e,dict): raise ValueError(f'invalid tool id {tid!r}')
    install=e.get('install')
    if install not in MECHANISMS: raise ValueError(f'{tid}: install must be one of {sorted(MECHANISMS)}')
    if not SAFE_ID.fullmatch(e.get('executable') or ''): raise ValueError(f'{tid}: invalid executable name')
    pkg=e.get('package')
    if install!='installed' and not (isinstance(pkg,dict) and pkg.get('ecosystem')==MECHANISMS[install] and all(isinstance(pkg.get(k),str) and pkg[k] for k in ('name','version'))):
        raise ValueError(f'{tid}: package {{ecosystem: {MECHANISMS[install]}, name, version}} required')
    arts=e.get('artifacts',[])
    if install=='installed' and arts: raise ValueError(f'{tid}: installed tools have no artifacts')
    if install!='installed' and not (isinstance(arts,list) and 1<=len(arts)<=200): raise ValueError(f'{tid}: explicit artifact list (complete dependency closure) required')
    parsed=[]
    for a in arts:
        if not isinstance(a,dict): raise ValueError(f'{tid}: invalid artifact')
        algo=next((k for k in ('sha256','sha512') if k in a),None)
        if not algo or not re.fullmatch('[a-f0-9]{%d}'%(64 if algo=='sha256' else 128),str(a[algo])): raise ValueError(f'{tid}: every artifact needs a sha256 or sha512 hex digest')
        src=str(a.get('source','')); u=urlsplit(src)
        if u.scheme in ('http','https'):
            if u.scheme=='http' and u.hostname not in LOOPBACK: raise ValueError(f'{tid}: remote artifacts must use https')
        elif not Path(src).is_absolute() or Path(src).resolve().is_relative_to(root): raise ValueError(f'{tid}: local artifacts must be absolute paths outside the workspace')
        file=a.get('file') or Path(u.path if u.scheme else src).name
        if not SAFE_FILE.fullmatch(file) or not file.endswith(SUFFIXES[install]): raise ValueError(f'{tid}: artifact {file!r} must be a {"/".join(SUFFIXES[install])} file')
        if any(p.file==file for p in parsed): raise ValueError(f'{tid}: duplicate artifact file {file}')
        parsed.append(Artifact(file,src,algo,a[algo]))
    smoke=e.get('smoke',{})
    argv=smoke.get('argv',['--version']) if isinstance(smoke,dict) else None
    if not isinstance(argv,list) or any(not isinstance(x,str) for x in argv) or type(smoke.get('exit',0)) is not int: raise ValueError(f'{tid}: invalid smoke test')
    plats=e.get('platforms',['any'])
    if not isinstance(plats,list) or any(not isinstance(p,str) for p in plats): raise ValueError(f'{tid}: invalid platforms')
    path=e.get('path')
    if install=='archive' and not (isinstance(path,str) and path and not Path(path).is_absolute() and '..' not in Path(path).parts): raise ValueError(f'{tid}: archive tools need a relative executable path')
    return Tool(tid,e['executable'],install,pkg,tuple(parsed),tuple(plats),tuple(argv),smoke.get('exit',0),smoke.get('output'),path,
                e.get('approved') is True,e.get('license'),json.dumps(e,sort_keys=True))

def _legacy(name,e):
    # v0.2 catalog {capability: {entrypoint, wheels: [{path, sha256}], smoke_args}}: one local-wheel tool per capability.
    if not isinstance(e,dict) or not isinstance(e.get('wheels'),list) or not 1<=len(e['wheels'])<=30: raise ValueError('explicit wheel list required')
    if any(not isinstance(w,dict) or not re.fullmatch(r'[a-f0-9]{64}',w.get('sha256','')) for w in e['wheels']): raise ValueError('wheel sha256 required')
    return {'install':'wheel','executable':e.get('entrypoint',''),'package':{'ecosystem':'pypi','name':name,'version':'local'},
            'artifacts':[{'source':w.get('path',''),'sha256':w['sha256']} for w in e['wheels']],'smoke':{'argv':e.get('smoke_args',['--version'])}}

def load_catalog(path,root):
    """-> (capabilities {id: [tool ids]}, tools {id: Tool}, policy). Rejects catalogs a task could have written."""
    path=Path(path).resolve(strict=True)
    if path.is_relative_to(root): raise ValueError('capability catalog and cache must be outside workspace')
    st=path.stat()
    if st.st_size>256_000: raise ValueError('catalog too large')
    if os.name!='nt' and (st.st_mode&0o002 or st.st_uid!=os.getuid()): raise ValueError('capability catalog must be owned by the operator and not world-writable')
    raw=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw,dict): raise ValueError('invalid capability catalog')
    if raw.get('version')==2: caps,tools,policy=raw.get('capabilities'),raw.get('tools'),raw.get('policy',{})
    else: caps,tools,policy={k:[k] for k in raw},{k:_legacy(k,v) for k,v in raw.items()},{}
    if not isinstance(caps,dict) or not isinstance(tools,dict) or len(caps)>50 or len(tools)>100: raise ValueError('invalid capability catalog')
    tools={k:_tool(k,v,root) for k,v in tools.items()}
    for c,ids in caps.items():
        if not SAFE_ID.fullmatch(c) or not isinstance(ids,list) or not 1<=len(ids)<=10 or any(i not in tools for i in ids): raise ValueError(f'capability {c!r} must list 1-10 catalog tools')
    origins=policy.get('origins',[]) if isinstance(policy,dict) else None
    if not isinstance(origins,list) or any(not isinstance(o,str) or origin(o)!=o for o in origins): raise ValueError('policy.origins must be scheme://host[:port] strings')
    unapproved=[o for o in origins if o not in APPROVED_ORIGINS and urlsplit(o).hostname not in LOOPBACK]
    if unapproved: raise ValueError(f'policy.origins {unapproved} are not approved package origins ({sorted(APPROVED_ORIGINS)})')
    return caps,tools,{'online':policy.get('online') is True,'origins':frozenset(origins)}

def python_runtime():
    """Base interpreter (resolved: venv and uv symlinks would be dangling inside the sandbox) and its bundled pip wheel."""
    import ensurepip
    py=Path(getattr(sys,'_base_executable',None) or sys.executable).resolve()
    pip=sorted(Path(ensurepip.__file__).parent.glob('_bundled/pip-*.whl'))
    if not pip: raise ProvisionError('UNSUPPORTED','this Python runtime has no bundled pip wheel (ensurepip); wheels cannot be installed','PROBE')
    return {'python':str(py),'pip':str(pip[-1]),'paths':(str(Path(sys.base_prefix).resolve()),),'id':[str(py),sys.version,pip[-1].name]}

def node_runtime():
    node,npm=shutil.which('node'),shutil.which('npm')
    if not node or not npm: raise ProvisionError('UNSUPPORTED','node and npm must be on the operator PATH for npm tools','PROBE')
    node=Path(node).resolve(); npm=Path(npm).resolve()
    cli=next((p for p in (npm,node.parent/'node_modules/npm/bin/npm-cli.js',node.parent.parent/'lib/node_modules/npm/bin/npm-cli.js') if p.suffix=='.js' and p.is_file()),None)
    if not cli: raise ProvisionError('UNSUPPORTED','npm-cli.js not found next to node','PROBE')
    return {'node':str(node),'npm':str(cli),'paths':(str(node.parent if os.name=='nt' else node.parent.parent),)}

def _hash_file(p,algo='sha256'):
    h=hashlib.new(algo)
    with open(p,'rb') as f:
        while block:=f.read(1<<20): h.update(block)
    return h.hexdigest()

def _scan(d):
    """{relative path: sha256 | 'link:<target>'} for everything under d/tool, without following links."""
    out={}
    for base,dirs,files in os.walk(d/'tool',followlinks=False):
        for n in dirs+files:
            p=Path(base)/n; rel=p.relative_to(d).as_posix()
            if p.is_symlink(): out[rel]='link:'+os.readlink(p)
            elif n in files: out[rel]=_hash_file(p)
    return out

def _exit(r):
    m=re.match(r'exit=(-?\d+);',r.text); return int(m.group(1)) if m else None

class CapabilityResolver:
    def __init__(self,catalog,cache,workspace,executor=None):
        self.root=Path(workspace).resolve(); self.cache=Path(cache).resolve()
        if self.cache.is_relative_to(self.root): raise ValueError('capability catalog and cache must be outside workspace')
        self.capabilities,self.tools,self.policy=load_catalog(catalog,self.root)
        self.entries=self.capabilities  # v0.2 name, used for the run_capability enum
        # Shared execution backend (set by Tools). None: host subprocesses, the v0.2 trusted-local behaviour.
        self.executor=executor
        self.cache.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.download_timeout=300; self.install_timeout=300
        self._rt={}; self._installed={}

    def by_executable(self,name):
        """Capability whose catalog tool has this executable identity (exact name match only, never inferred)."""
        return next((c for c,ids in self.capabilities.items() if any(self.tools[i].executable==name for i in ids)),None)

    def env(self):
        return base_env('PATH','LANG','LC_ALL','TMPDIR')|{'PYTHONNOUSERSITE':'1','PIP_CONFIG_FILE':os.devnull,'PYTHONDONTWRITEBYTECODE':'1'}

    def runtime(self,install):
        if install not in self._rt:
            if install=='wheel': rt=python_runtime()
            elif install=='npm':
                rt=node_runtime()
                import subprocess
                rt['id']=[rt['node'],subprocess.run([rt['node'],'--version'],capture_output=True,text=True,timeout=10).stdout.strip(),rt['npm']]
            else: rt={'paths':(),'id':[]}
            self._rt[install]=rt
        return self._rt[install]

    def key(self,tool):
        """Content-addressed cache key: manifest (incl. digests), runtime ABI, platform, policy version."""
        return hashlib.sha256(json.dumps([tool.spec,self.runtime(tool.install)['id'],platform_tag(),POLICY_VERSION]).encode()).hexdigest()[:32]

    def _platform_ok(self,t):
        if 'any' not in t.platforms and platform_tag() not in t.platforms: return False
        return t.install!='wheel' or all(wheel_compatible(a.file) for a in t.artifacts)

    async def _exec(self,argv,cwd,paths,timeout):
        if self.executor is None or self.executor.mode=='trusted-local':
            # Throwaway HOME: tools on PATH (seen: rustup proxies on CI images) write dotfiles there, never into the cache.
            with tempfile.TemporaryDirectory(prefix='harness-home-') as home:
                try: return await subprocess_run(argv,cwd,timeout,self.env()|{'HOME':home})
                except FileNotFoundError: return Result(False,f'Executable missing: {argv[0]}',code='DEPENDENCY_MISSING')
        await self.executor.verified()
        return await self.executor.derive(cwd,paths).run(argv,timeout)

    # --- resolution -------------------------------------------------------------------------------------
    async def resolve(self,capability,journal=None,executable=None):
        """-> (tool, argv prefix, read-only paths, source). Raises ProvisionError with a structured code."""
        log=journal if journal is not None else (lambda state,**d: None)
        log('DISCOVER',capability=capability,executable=executable)
        if capability not in self.capabilities: raise ProvisionError('NOT_FOUND','Capability is not in operator-approved catalog','DENIED')
        if self.executor is not None and self.executor.mode not in ('trusted-local','sandbox'):
            raise ProvisionError('DENIED',f'execution backend {self.executor.mode!r} cannot provision or run capabilities; the operator must enable sandbox or trusted-local','DENIED')
        tools=[self.tools[i] for i in self.capabilities[capability] if executable is None or self.tools[i].executable==executable]
        failures=[]
        for i,t in enumerate(tools):
            if not self._platform_ok(t): failures.append({'tool':t.id,'code':'INCOMPATIBLE_PLATFORM','message':f'supports {list(t.platforms)}; this host is {platform_tag()}'}); continue
            log('PROBE',tool=t.id)
            try: hit=await self._available(t,log)
            except ProvisionError as e: failures.append({'tool':t.id,'code':e.code,'message':str(e)}); continue
            if hit:
                log('SELECT',tool=t.id,source=hit[2],alternative=i>0)
                return (t,*hit)
        for i,t in enumerate(tools):
            if t.install=='installed' or not self._platform_ok(t) or any(f['tool']==t.id for f in failures): continue
            log('SELECT',tool=t.id,source='provision',alternative=i>0)
            try: return (t,*await self._provision(t,log))
            except ProvisionError as e:
                if e.code=='CANCELLED': raise
                failures.append({'tool':t.id,'code':e.code,'message':str(e),'state':e.state,**e.detail})
        if not failures: raise ProvisionError('NOT_FOUND',f'no catalog tool provides {capability!r} with executable {executable!r}','DENIED')
        first=failures[0]
        raise ProvisionError(first['code'],first['message'],first.get('state','FAILED'),tool=first['tool'],alternatives=failures[1:],**{k:v for k,v in first.items() if k not in ('tool','code','message','state')})

    async def _available(self,t,log):
        """Installed trusted executable or verified cache entry -> (argv prefix, read paths, source), else None."""
        if t.install=='installed':
            exe=shutil.which(t.executable,path=TRUSTED_PATH)
            if not exe: return None
            if exe not in self._installed:
                await self._smoke(t,[exe],self.root,())
                self._installed[exe]=True
            return [exe],(),'installed'
        d=self.cache/self.key(t)
        if not (d/'ready.json').is_file(): return None
        ok,why=await asyncio.to_thread(self._verify,d)
        if ok: return (*self._ready(d),'cache')
        log('PROBE',tool=t.id,cache='corrupt',detail=why)  # entry is replaced under the install lock
        return None

    def _verify(self,d):
        try: m=json.loads((d/'ready.json').read_text(encoding='utf-8'))
        except (OSError,ValueError): return False,'unreadable ready manifest'
        if m.get('key')!=d.name: return False,'manifest key mismatch'
        seen=_scan(d)
        bad=sorted(set(seen)^set(m['files'])|{k for k in seen.keys()&m['files'].keys() if seen[k]!=m['files'][k]})
        return (False,f'{len(bad)} file(s) differ from the published manifest, e.g. {bad[0]}') if bad else (True,'')

    def _ready(self,d):
        m=json.loads((d/'ready.json').read_text(encoding='utf-8')); return m['argv'],tuple(m['paths'])

    @contextlib.asynccontextmanager
    async def _lock(self,key,timeout=600):
        """Cross-process exclusive install lock per cache key (flock / msvcrt); waits without blocking the event loop."""
        fd=os.open(self.cache/(key+'.lock'),os.O_CREAT|os.O_RDWR,0o600)
        try:
            deadline=time.monotonic()+timeout
            while True:
                try: lock_exclusive(fd); break
                except BlockingIOError:
                    if time.monotonic()>deadline: raise ProvisionError('TIMEOUT','another process is still installing this tool','FAILED') from None
                    await asyncio.sleep(0.05)
            yield
        finally: os.close(fd)

    # --- provisioning -----------------------------------------------------------------------------------
    async def _provision(self,t,log):
        rt=self.runtime(t.install); key=self.key(t); d=self.cache/key; mine=False
        try:
            remote=[a for a in t.artifacts if a.remote]
            if remote:
                proposal={'tool':t.id,'package':t.package,'license':t.license,'artifacts':[{'file':a.file,'source':a.source,a.algo:a.digest} for a in t.artifacts]}
                log('PROPOSE',**proposal)
                if not (self.policy['online'] and t.approved):
                    raise ProvisionError('INSTALL_REQUIRED','Downloading from an external source needs operator approval: review the proposal, then set policy.online and tools.'+t.id+'.approved in the catalog','BLOCKED',proposal=proposal)
                blocked=sorted({origin(a.source) for a in remote}-self.policy['origins'])
                if blocked: raise ProvisionError('NETWORK_BLOCKED',f'origin {blocked[0]} is not in the approved origin list; nothing was downloaded','DENIED')
            log('APPROVE',tool=t.id,basis='policy.online + tool approval' if remote else 'operator catalog (local artifacts)')
            async with self._lock(key):
                # Another process may have published while this one waited.
                if (d/'ready.json').is_file() and (await asyncio.to_thread(self._verify,d))[0]: return (*self._ready(d),'cache')
                mine=True
                if d.exists(): await asyncio.to_thread(shutil.rmtree,d)  # partial or corrupt entries are never reused
                d.mkdir(mode=0o700); (d/'artifacts').mkdir()
                log('DOWNLOAD',tool=t.id,artifacts=len(t.artifacts),remote=len(remote))
                async with asyncio.timeout(self.download_timeout):
                    for a in t.artifacts: await self._fetch(a,d/'artifacts'/a.file)
                log('VERIFY',tool=t.id,digests='all artifacts match approved digests')
                log('INSTALL',tool=t.id,mechanism=t.install)
                argv,paths=await self._install(t,rt,d)
                log('SMOKE',tool=t.id,argv=list(t.smoke))
                await self._smoke(t,argv,d,paths)
                manifest=await asyncio.to_thread(self._publish,d,t,argv,paths)
                log('READY',tool=t.id,key=key,files=len(manifest['files']),bytes=manifest['bytes'])
                return argv,paths,'provisioned'
        except asyncio.CancelledError:
            log('CANCELLED',tool=t.id)
            if mine: shutil.rmtree(d,ignore_errors=True)
            raise
        except TimeoutError:
            log('FAILED',tool=t.id,code='NETWORK_ERROR')
            if mine: shutil.rmtree(d,ignore_errors=True)
            raise ProvisionError('NETWORK_ERROR',f'download did not finish within {self.download_timeout}s; staging removed') from None
        except ProvisionError as e:
            log(e.state,tool=t.id,code=e.code,message=str(e)[:500])
            if mine: shutil.rmtree(d,ignore_errors=True)
            raise
        except Exception as e:
            log('FAILED',tool=t.id,code='INTERNAL',message=type(e).__name__)
            if mine: shutil.rmtree(d,ignore_errors=True)
            raise ProvisionError('INTERNAL',f'provisioning failed: {type(e).__name__}') from e

    async def _fetch(self,a,dest):
        h=hashlib.new(a.algo); size=0
        def take(block):
            nonlocal size
            size+=len(block)
            if size>MAX_ARTIFACT: raise ProvisionError('VERIFICATION_FAILED',f'{a.file} exceeds the {MAX_ARTIFACT}-byte artifact limit')
            h.update(block); out.write(block)
        with dest.open('wb') as out:
            if not a.remote:
                try: src=Path(a.source).resolve(strict=True)
                except OSError: raise ProvisionError('PACKAGE_UNAVAILABLE',f'approved artifact {a.file} is missing at its catalog path') from None
                if src.is_relative_to(self.root) or not src.is_file(): raise ProvisionError('DENIED','Artifact path outside approved location or not regular','DENIED')
                with src.open('rb') as f:
                    while block:=f.read(1<<20): take(block)
            else:
                try:
                    async with httpx.AsyncClient(timeout=30,follow_redirects=False,trust_env=False) as c:
                        url=a.source
                        # Redirects are followed manually, only to approved https (or loopback test) origins.
                        for _ in range(MAX_REDIRECTS+1):
                            async with c.stream('GET',url) as r:
                                if r.is_redirect:
                                    url=str(r.url.join(r.headers.get('location','')))
                                    u=urlsplit(url)
                                    if origin(url) not in self.policy['origins'] or (u.scheme!='https' and u.hostname not in LOOPBACK):
                                        raise ProvisionError('NETWORK_BLOCKED',f'redirect to {origin(url)} is outside the approved origins; download stopped','DENIED')
                                    continue
                                if r.status_code in (404,410): raise ProvisionError('PACKAGE_UNAVAILABLE',f'{url} returned HTTP {r.status_code}')
                                if r.status_code!=200: raise ProvisionError('NETWORK_ERROR',f'{url} returned HTTP {r.status_code}')
                                async for block in r.aiter_bytes(): take(block)
                                break
                        else: raise ProvisionError('NETWORK_ERROR',f'more than {MAX_REDIRECTS} redirects for {a.file}')
                except httpx.TimeoutException: raise ProvisionError('NETWORK_ERROR',f'timed out downloading {a.file}') from None
                except httpx.HTTPError as e: raise ProvisionError('NETWORK_ERROR',f'download of {a.file} failed: {type(e).__name__}') from None
        if h.hexdigest()!=a.digest: raise ProvisionError('VERIFICATION_FAILED','Approved artifact hash mismatch: '+a.file)

    async def _step(self,argv,d,paths,what):
        r=await self._exec(argv,d,paths,self.install_timeout)
        if not r.ok:
            if r.code=='TIMEOUT': raise ProvisionError('TIMEOUT',f'{what} exceeded {self.install_timeout}s')
            if 'is not a supported wheel on this platform' in r.text: raise ProvisionError('INCOMPATIBLE_PLATFORM',what+' failed: '+r.text[-1500:])
            raise ProvisionError('VERIFICATION_FAILED',what+' failed: '+r.text[-1500:])
        return r

    async def _install(self,t,rt,d):
        """Offline install of verified artifacts into d/tool through the execution backend -> (argv prefix, read paths)."""
        arts=d/'artifacts'; tool=d/'tool'; paths=(*rt['paths'],str(d))
        if t.install=='wheel':
            py=str(tool/BIN/('python'+EXE)); pip=[rt['python'],'-I',rt['pip']+'/pip','--python',py]
            (d/'requirements.txt').write_text(''.join(f'{(arts/a.file).as_uri()} --hash={a.algo}:{a.digest}\n' for a in t.artifacts))
            await self._step([rt['python'],'-m','venv','--without-pip',str(tool)],d,rt['paths'],'Tool environment creation')
            await self._step([*pip,'install','--isolated','--no-index','--no-deps','--only-binary=:all:','--no-cache-dir','--disable-pip-version-check',
                              '--require-hashes','-r',str(d/'requirements.txt')],d,rt['paths'],'Approved wheel installation')
            await self._step([*pip,'check','--isolated','--disable-pip-version-check'],d,rt['paths'],'Dependency closure check')
            exe=tool/BIN/(t.executable+EXE)
            if not exe.is_file(): raise ProvisionError('VERIFICATION_FAILED','Approved entrypoint was not installed')
            argv=[str(exe)]
        elif t.install=='npm':
            # Empty user config (npm refuses the same file for user and global config): no registry, token or script settings.
            tool.mkdir(); (tool/'package.json').write_text('{"private": true}\n'); (d/'npmrc').write_text('')
            r=await self._exec([rt['node'],rt['npm'],'install','--offline','--ignore-scripts','--no-audit','--no-fund','--no-save','--no-update-notifier',
                                '--prefix',str(tool),'--cache',str(d/'npm-cache'),'--userconfig',str(d/'npmrc'),'--globalconfig',os.devnull,
                                *(str(arts/a.file) for a in t.artifacts)],d,rt['paths'],self.install_timeout)
            if not r.ok:
                if 'ENOTCACHED' in r.text: raise ProvisionError('VERIFICATION_FAILED','Dependency closure incomplete: npm needed a package the approved lock does not list')
                raise ProvisionError('VERIFICATION_FAILED','npm installation failed: '+r.text[-1500:])
            pkg=tool/'node_modules'/t.package['name']
            meta=json.loads((pkg/'package.json').read_text(encoding='utf-8'))
            if (meta.get('name'),meta.get('version'))!=(t.package['name'],t.package['version']): raise ProvisionError('VERIFICATION_FAILED','installed package identity does not match the catalog')
            bins={meta['name'].split('/')[-1]:meta['bin']} if isinstance(meta.get('bin'),str) else meta.get('bin') or {}
            js=(pkg/bins[t.executable]).resolve() if t.executable in bins else None
            if not js or not js.is_relative_to(tool.resolve()) or not js.is_file(): raise ProvisionError('VERIFICATION_FAILED','Approved entrypoint was not installed')
            argv=[rt['node'],str(js)]
        else:
            tool.mkdir()
            for a in t.artifacts:
                try:
                    with tarfile.open(arts/a.file) as tf:
                        members=tf.getmembers()
                        if len(members)>MAX_MEMBERS or sum(m.size for m in members)>4*MAX_ARTIFACT: raise ProvisionError('VERIFICATION_FAILED','archive exceeds extraction limits')
                        # 'data' filter: rejects absolute paths, '..' traversal, links leaving the tree, devices; clears setuid.
                        tf.extractall(tool,filter='data')
                except tarfile.TarError as e: raise ProvisionError('VERIFICATION_FAILED',f'unsafe or invalid archive {a.file}: {e}') from None
            exe=(tool/t.path).resolve()
            if not exe.is_relative_to(tool.resolve()) or not exe.is_file() or not os.access(exe,os.X_OK): raise ProvisionError('VERIFICATION_FAILED','approved executable not found in archive')
            argv=[str(exe)]
        shutil.rmtree(arts,ignore_errors=True); shutil.rmtree(d/'npm-cache',ignore_errors=True)
        return argv,paths

    async def _smoke(self,t,argv,cwd,paths):
        r=await self._exec([*argv,*t.smoke],cwd,paths,60)
        if _exit(r)!=t.smoke_exit or (t.smoke_output and t.smoke_output not in r.text):
            raise ProvisionError('VERIFICATION_FAILED','Capability smoke test failed: '+r.text[-1500:])

    def _publish(self,d,t,argv,paths):
        """Atomic readiness: the manifest of every installed file is written last (temp + fsync + rename)."""
        files=_scan(d)
        m={'tool':t.id,'key':d.name,'argv':argv,'paths':list(paths),'files':files,'created':time.time(),
           'bytes':sum((d/k).stat().st_size for k,v in files.items() if not v.startswith('link:'))}
        tmp=d/'ready.json.tmp'
        with tmp.open('w') as f: json.dump(m,f); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,d/'ready.json')
        if os.name!='nt':
            fd=os.open(d,os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
        return m

    # --- operations -------------------------------------------------------------------------------------
    async def run(self,capability,argv,timeout=60,journal=None,executable=None):
        log=journal if journal is not None else (lambda state,**d: None)
        try: t,prefix,paths,how=await self.resolve(capability,log,executable)
        except ProvisionError as e:
            return Result(False,json.dumps({'error':e.code,'state':e.state,'capability':capability,'message':str(e),**e.detail}),code=e.code)
        # Durable before the effect: a crash before this row proves the original operation never started.
        log('EXECUTE',tool=t.id,argv_sha256=hashlib.sha256(json.dumps(argv).encode()).hexdigest())
        r=await self._exec([*prefix,*argv],self.root,paths,timeout)
        return Result(r.ok,f'{LABEL[how]} ({t.id})\n'+r.text,code=r.code)

    async def gc(self):
        """Remove cache entries no current catalog tool maps to, and unpublished leftovers; skips entries in use."""
        live=set()
        for t in self.tools.values():
            if t.install=='installed': continue
            with contextlib.suppress(ProvisionError): live.add(self.key(t))
        removed=[]
        for p in sorted(self.cache.iterdir()):
            if not p.is_dir() or (p.name in live and (p/'ready.json').is_file()): continue
            fd=os.open(self.cache/(p.name+'.lock'),os.O_CREAT|os.O_RDWR,0o600)
            try:
                lock_exclusive(fd); shutil.rmtree(p); removed.append(p.name)
            except BlockingIOError: pass
            finally: os.close(fd)
        return removed

# --- discovery and locking (operator commands; network to the approved index only) -------------------------
# --- signatures and attestations (operator lock time; the exact digests then pin what was verified) ----------
async def _get(url,accept='application/json'):
    async with httpx.AsyncClient(timeout=60,follow_redirects=False,trust_env=False) as c:
        r=await c.get(url,headers={'Accept':accept})
    if r.status_code!=200: raise ProvisionError('VERIFICATION_FAILED',f'GET {url} -> HTTP {r.status_code}','VERIFY')
    return r

def _signature_libs():
    try:
        import cryptography, pypi_attestations  # noqa: F401
    except ImportError: raise ProvisionError('VERIFICATION_FAILED','signature checks need the optional extra: pip install "agent-harness[signatures]" (or pass --no-verify-signatures)','VERIFY') from None

async def verify_npm_signatures(registry,artifacts):
    """npm registry signatures: ECDSA P-256 over '<name>@<version>:<integrity>' with a registry key valid at publish time.
    The keys come from the same registry (as `npm audit signatures` does). npm provenance attestations are not checked."""
    _signature_libs()
    import base64
    from datetime import datetime
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    base=registry.rstrip('/')
    keys={k['keyid']:k for k in (await _get(base+'/-/npm/v1/keys')).json().get('keys',[])}
    when=lambda t: datetime.fromisoformat(t.replace('Z','+00:00')) if t else None
    for a in artifacts:
        doc=(await _get(f"{base}/{quote(a['name'],safe='@')}")).json()
        v=doc.get('versions',{}).get(a['version']) or {}
        integrity='sha512-'+base64.b64encode(bytes.fromhex(a['sha512'])).decode()
        if v.get('dist',{}).get('integrity')!=integrity: raise ProvisionError('VERIFICATION_FAILED',f"{a['name']}@{a['version']}: registry integrity does not match the lock",'VERIFY')
        published=when((doc.get('time') or {}).get(a['version']))
        message=f"{a['name']}@{a['version']}:{integrity}".encode(); ok=None
        for sig in v['dist'].get('signatures') or []:
            k=keys.get(sig.get('keyid'))
            if not k or (k.get('expires') and (published is None or published>when(k['expires']))): continue
            try: serialization.load_der_public_key(base64.b64decode(k['key'])).verify(base64.b64decode(sig['sig']),message,ec.ECDSA(hashes.SHA256())); ok=k['keyid']; break
            except (InvalidSignature,ValueError): continue
        if not ok: raise ProvisionError('VERIFICATION_FAILED',f"{a['name']}@{a['version']}: no valid registry signature",'VERIFY')
        a['signature']={'type':'npm-registry','keyid':ok,'verified':True}
    return artifacts

async def verify_pypi_attestations(index_url,artifacts):
    """PEP 740: for each wheel the index lists a provenance URL for, verify every attestation (Sigstore) against the
    publisher identity in it and the locked sha256. Wheels without provenance are marked so for the operator to judge."""
    _signature_libs()
    from pypi_attestations import AttestationError, Distribution, Provenance, VerificationError
    base=index_url.rstrip('/')
    for a in artifacts:
        project=re.sub(r'[-_.]+','-',a['name']).lower()
        files=(await _get(f'{base}/{project}/','application/vnd.pypi.simple.v1+json')).json().get('files',[])
        f=next((x for x in files if x.get('filename')==a['file']),None)
        if not f or (f.get('hashes') or {}).get('sha256')!=a['sha256']: raise ProvisionError('VERIFICATION_FAILED',f"{a['file']}: not listed by the index with the locked sha256",'VERIFY')
        url=f.get('provenance')
        if not url: a['attestation']={'type':'pep740','status':'none published'}; continue
        if origin(url)!=origin(index_url): raise ProvisionError('VERIFICATION_FAILED',f'{a["file"]}: provenance served from another origin ({origin(url)})','VERIFY')
        body=(await _get(url,'application/vnd.pypi.integrity.v1+json')).text
        dist=Distribution(name=a['file'],digest=a['sha256']); publishers=[]
        try:
            prov=Provenance.model_validate_json(body)  # pydantic's ValidationError is a ValueError
            for b in prov.attestation_bundles:
                for att in b.attestations: await asyncio.to_thread(att.verify,b.publisher,dist)
                publishers.append(b.publisher.model_dump(mode='json',exclude_none=True))
        except (AttestationError,VerificationError,ValueError) as e: raise ProvisionError('VERIFICATION_FAILED',f'{a["file"]}: attestation did not verify: {e}','VERIFY') from None
        if not publishers: raise ProvisionError('VERIFICATION_FAILED',f'{a["file"]}: provenance has no attestations','VERIFY')
        a['attestation']={'type':'pep740','status':'verified','publishers':publishers}
    return artifacts

async def lock_pypi(requirements,index_url,timeout=600):
    """Exact versions, URLs and index sha256 for the complete wheel closure, resolved without installing or running
    package code (pip --dry-run --only-binary)."""
    rt=python_runtime()
    with tempfile.TemporaryDirectory() as tmp:
        report=Path(tmp)/'report.json'
        r=await subprocess_run([rt['python'],'-I',rt['pip']+'/pip','install','--isolated','--dry-run','--ignore-installed','--only-binary=:all:','--no-cache-dir',
                                '--disable-pip-version-check','--quiet','--index-url',index_url,'--report',str(report),*requirements],tmp,timeout,
                               base_env('PATH','LANG','LC_ALL')|{'HOME':tmp,'PIP_CONFIG_FILE':os.devnull})
        if not r.ok: raise ProvisionError('PACKAGE_UNAVAILABLE' if 'No matching distribution' in r.text else 'NETWORK_ERROR',r.text[-1500:],'DISCOVER')
        data=json.loads(report.read_text(encoding='utf-8'))
    artifacts=[]; requested=None
    for it in data['install']:
        info=it['download_info']; md=it['metadata']; h=info.get('archive_info',{}).get('hashes',{}).get('sha256')
        if not h: raise ProvisionError('VERIFICATION_FAILED',f'the index published no sha256 for {info["url"]}','DISCOVER')
        artifacts.append({'file':Path(urlsplit(info['url']).path).name,'source':info['url'],'sha256':h,'name':md['name'],'version':md['version'],
                          'license':md.get('license_expression') or md.get('license'),'requires':md.get('requires_dist',[])})
        if it.get('requested'): requested=md
    return {'install':'wheel','package':{'ecosystem':'pypi','name':requested['name'],'version':requested['version']},'artifacts':artifacts}

async def lock_npm(spec,registry,timeout=600):
    """Exact versions, tarball URLs and sha512 integrity for the complete closure (npm --package-lock-only, scripts off)."""
    rt=node_runtime()
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp,'package.json').write_text('{"private": true}\n'); Path(tmp,'npmrc').write_text('')
        r=await subprocess_run([rt['node'],rt['npm'],'install','--package-lock-only','--ignore-scripts','--no-audit','--no-fund','--no-update-notifier','--registry',registry,
                                '--cache',str(Path(tmp)/'cache'),'--userconfig',str(Path(tmp)/'npmrc'),'--globalconfig',os.devnull,spec],tmp,timeout,base_env('PATH','LANG','LC_ALL')|{'HOME':tmp})
        if not r.ok: raise ProvisionError('PACKAGE_UNAVAILABLE' if 'E404' in r.text or 'ETARGET' in r.text else 'NETWORK_ERROR',r.text[-1500:],'DISCOVER')
        lock=json.loads(Path(tmp,'package-lock.json').read_text(encoding='utf-8'))
    root=next(iter(lock['packages']['']['dependencies']))
    import base64
    artifacts=[]
    for path,p in lock['packages'].items():
        if not path: continue
        algo,_,b64=p.get('integrity','').partition('-')
        if algo!='sha512': raise ProvisionError('VERIFICATION_FAILED',f'registry published no sha512 integrity for {path}','DISCOVER')
        artifacts.append({'file':Path(urlsplit(p['resolved']).path).name,'source':p['resolved'],'sha512':base64.b64decode(b64).hex(),
                          'name':path.rsplit('node_modules/',1)[1],'version':p['version'],'license':p.get('license')})
    return {'install':'npm','package':{'ecosystem':'npm','name':root,'version':lock['packages']['node_modules/'+root]['version']},'artifacts':artifacts}

def main(argv=None):
    import argparse
    p=argparse.ArgumentParser(prog='python -m agent_harness.capabilities',description='Operator commands for the capability catalog (never exposed to the model).')
    sub=p.add_subparsers(dest='cmd',required=True)
    for name in ('lock-pypi','lock-npm'):
        s=sub.add_parser(name,help='Resolve an exact, hash-pinned tool entry from an approved registry and print it for review')
        s.add_argument('--registry',required=True); s.add_argument('--executable',required=True); s.add_argument('spec',nargs='+')
        s.add_argument('--no-verify-signatures',action='store_true',help='skip registry signature / PEP 740 attestation checks (recorded in the entry)')
    g=sub.add_parser('gc',help='Remove unused or partial cache entries'); g.add_argument('--catalog',required=True); g.add_argument('--cache',required=True); g.add_argument('--workspace',required=True)
    a=p.parse_args(argv)
    try:
        if a.cmd=='gc': print(json.dumps({'removed':asyncio.run(CapabilityResolver(a.catalog,a.cache,a.workspace).gc())})); return 0
        entry=asyncio.run(lock_pypi(a.spec,a.registry) if a.cmd=='lock-pypi' else lock_npm(a.spec[0],a.registry))
        if a.no_verify_signatures: entry['signatures']='not checked (operator passed --no-verify-signatures)'
        else: asyncio.run((verify_pypi_attestations if a.cmd=='lock-pypi' else verify_npm_signatures)(a.registry,entry['artifacts']))
    except ProvisionError as e:
        print(json.dumps({'error':e.code,'message':str(e)}),file=sys.stderr); return 2
    # Approval stays a separate, explicit operator edit: approved=false until the entry is reviewed.
    print(json.dumps(entry|{'executable':a.executable,'smoke':{'argv':['--version'],'exit':0},'approved':False,'origin':origin(a.registry)},indent=2)); return 0

if __name__=='__main__': sys.exit(main())
