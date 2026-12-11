import asyncio, os, shutil, signal, uuid
from pathlib import Path
from .types import Result
from . import sandbox

WINDOWS=os.name=='nt'
# Capture limit for tool commands: the last CAPTURE bytes are kept in memory; anything earlier is discarded and reported.
CAPTURE=4_000_000
# Windows programs need these to start; none are credentials.
WINDOWS_ENV=('SYSTEMROOT','WINDIR','PATHEXT','COMSPEC','TEMP','TMP','USERPROFILE')

def base_env(*keys):
    """Allowlisted copy of the host environment (plus Windows essentials on Windows)."""
    return {k:os.environ[k] for k in (*keys,*(WINDOWS_ENV if WINDOWS else ())) if k in os.environ}

def lock_exclusive(fd):
    """Non-blocking exclusive lock held until fd closes; BlockingIOError if another process holds it."""
    if WINDOWS:
        import msvcrt
        try: msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
        except OSError: raise BlockingIOError from None
    else:
        import fcntl
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)

async def _kill_tree(p):
    if WINDOWS:
        # Own process group (CREATE_NEW_PROCESS_GROUP); taskkill /T walks the child tree.
        k=await asyncio.create_subprocess_exec('taskkill','/F','/T','/PID',str(p.pid),stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
        await k.wait()
        if p.returncode is None: p.kill()
    else:
        try: os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError: pass

async def subprocess_run(argv, cwd, timeout=60, env=None, limit=32000, pass_fds=()):
    group={'creationflags':__import__('subprocess').CREATE_NEW_PROCESS_GROUP} if WINDOWS else {'start_new_session':True,'pass_fds':pass_fds}
    p=await asyncio.create_subprocess_exec(*argv,cwd=cwd,env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT,**group)
    async def drain():
        tail=bytearray(); total=0
        while block:=await p.stdout.read(65536):
            total+=len(block); tail.extend(block)
            if len(tail)>limit: del tail[:-limit]
        return total,tail.decode(errors='replace')
    task=asyncio.create_task(drain())
    try:
        async with asyncio.timeout(timeout):
            await p.wait(); total,text=await asyncio.shield(task)
        return Result(p.returncode==0,f'exit={p.returncode}; bytes={total}\n'+(f'[output truncated: {limit}-byte capture limit, first {total-limit} bytes discarded]\n' if total>limit else '')+text)
    except (TimeoutError, asyncio.CancelledError) as exc:
        await _kill_tree(p)
        await p.wait(); task.cancel(); await asyncio.gather(task,return_exceptions=True)
        if isinstance(exc,asyncio.CancelledError): raise
        return Result(False,f'command timed out after {timeout}s',code='TIMEOUT')

class Executor:
    def __init__(self, root:Path, mode='disabled', image=None, read_paths=()):
        if mode not in ('disabled','trusted-local','docker','sandbox'): raise ValueError('invalid execution backend')
        self.root,self.mode,self.image=root,mode,image
        # Operator-approved extra read-only paths for the sandbox (toolchains under the hidden home directory).
        self.read_paths=tuple(read_paths)
        # Workspace paths the run pins for verification (set by the kernel): read-only inside sandboxed commands (Q03).
        self.protected=()
        self._probe=None
    async def _sandboxed(self,argv,timeout,limit=CAPTURE):
        fd=os.memfd_create('agent-harness-seccomp')
        os.write(fd,sandbox.seccomp_filter()); os.lseek(fd,0,os.SEEK_SET)
        unit=sandbox.unit_name()
        try: return await subprocess_run(sandbox.command(self.root,argv,fd,unit,self.read_paths,self.protected),self.root,timeout,sandbox.host_env(),limit,pass_fds=(fd,))
        finally:
            os.close(fd)
            # Cgroup-level kill of anything still in the scope (no-op when the scope already ended).
            await subprocess_run([sandbox.tool('systemctl'),'--user','stop',unit+'.scope'],self.root,10,sandbox.host_env())
    async def verified(self):
        """Sandbox probe result, computed once per executor family."""
        if self._probe is None: self._probe=await self.probe()
        return self._probe
    def derive(self,root,read_paths=()):
        """Same backend and verified probe, different writable root and extra read-only paths (dependency provisioning)."""
        e=Executor(Path(root),self.mode,self.image,(*self.read_paths,*read_paths)); e._probe=self._probe; return e
    async def run(self,argv,timeout=60):
        if self.mode=='disabled': return Result(False,'Command execution disabled by operator. Enable the sandbox backend or explicitly trust a local workspace.',code='DENIED')
        if self.mode=='sandbox':
            # No fallback: an unverified sandbox never runs commands.
            if not (await self.verified())['verified_isolation']: return Result(False,'Sandbox unavailable: '+self._probe['reason'],code='UNSUPPORTED')
            r=await self._sandboxed(argv,timeout)
            # bwrap's own exec failure (exit 1, first output line): the program never started, so nothing ran.
            if r.text.startswith('exit=1;') and r.text.split('\n',1)[-1].startswith(f'bwrap: execvp {argv[0]}: No such file or directory'):
                return Result(False,f'Executable missing in sandbox: {argv[0]}. Use an approved dependency or an operator read path.',code='DEPENDENCY_MISSING')
            return r
        if self.mode=='trusted-local':
            # Not a sandbox. Filter environment to avoid accidental key inheritance, not adversarial access.
            env=base_env('PATH','HOME','LANG','LC_ALL','TERM','VIRTUAL_ENV','TMPDIR')
            # No .pyc in the workspace: same-second, same-size edits otherwise reuse stale bytecode and falsify verification.
            env['PYTHONDONTWRITEBYTECODE']='1'
            try: return await subprocess_run(argv,self.root,timeout,env,CAPTURE)
            except FileNotFoundError: return Result(False,f'Executable missing: {argv[0]}. Select an approved dependency or ask operator to provision it.',code='DEPENDENCY_MISSING')
        if not shutil.which('docker'): return Result(False,'Docker executable unavailable; no insecure fallback.',code='UNSUPPORTED')
        if not self.image: return Result(False,'Docker image must be configured by operator.',code='UNSUPPORTED')
        name='agent-harness-'+uuid.uuid4().hex
        args=['docker','run','--rm','--name',name,'--pull=never','--network=none','--read-only','--cap-drop=ALL',
              '--security-opt=no-new-privileges','--pids-limit=128','--memory=1g','--cpus=2','--tmpfs','/tmp:rw,nosuid,nodev,size=128m',
              '--user',f'{os.getuid()}:{os.getgid()}','--mount',f'type=bind,src={self.root},dst=/workspace','-w','/workspace','-e','HOME=/tmp','-e','PYTHONDONTWRITEBYTECODE=1',self.image,*argv]
        try: return await subprocess_run(args,self.root,timeout,limit=CAPTURE)
        finally:
            # Killing the CLI does not necessarily kill the container.
            await subprocess_run(['docker','rm','-f',name],self.root,10)

    async def spawn(self,argv):
        """Long-running process with stdin/stdout pipes (language servers) under this backend's isolation.
        Returns (process, scope unit or None); release with stop(). The disabled and docker backends cannot start one."""
        pipes=dict(stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        group={'creationflags':__import__('subprocess').CREATE_NEW_PROCESS_GROUP} if WINDOWS else {'start_new_session':True}
        if self.mode=='trusted-local':
            env=base_env('PATH','HOME','LANG','LC_ALL','TMPDIR','XDG_CACHE_HOME')|{'PYTHONDONTWRITEBYTECODE':'1'}
            return await asyncio.create_subprocess_exec(*argv,cwd=self.root,env=env,**pipes,**group),None
        if self.mode=='sandbox':
            if not (await self.verified())['verified_isolation']: raise RuntimeError('Sandbox unavailable: '+self._probe['reason'])
            fd=os.memfd_create('agent-harness-seccomp'); os.write(fd,sandbox.seccomp_filter()); os.lseek(fd,0,os.SEEK_SET)
            unit=sandbox.unit_name()
            try: return await asyncio.create_subprocess_exec(*sandbox.command(self.root,argv,fd,unit,self.read_paths,self.protected),cwd=self.root,env=sandbox.host_env(),pass_fds=(fd,),**pipes,**group),unit
            finally: os.close(fd)  # the child holds its own copy until bwrap has loaded the filter
        raise RuntimeError(f'execution backend {self.mode!r} cannot run a language server')
    async def stop(self,proc,unit=None):
        if proc.returncode is None: await _kill_tree(proc)
        await proc.wait()
        if unit: await subprocess_run([sandbox.tool('systemctl'),'--user','stop',unit+'.scope'],self.root,10,sandbox.host_env())

    async def probe(self):
        """Read-only capability report; never starts a container. available=True is not an isolation certification."""
        out={'mode':self.mode,'image':self.image,'verified_isolation':False}
        if self.mode=='disabled': return out|{'available':False,'reason':'execution disabled by operator'}
        if self.mode=='trusted-local': return out|{'available':True,'reason':'host user permissions; NOT a sandbox'}
        if self.mode=='sandbox': return out|await self._probe_sandbox()
        if not shutil.which('docker'): return out|{'available':False,'reason':'docker executable not found'}
        r=await subprocess_run(['docker','info','--format','{{json .SecurityOptions}}'],self.root,15,{'PATH':os.environ.get('PATH','/usr/bin:/bin'),'HOME':os.environ.get('HOME','/tmp')})
        if not r.ok: return out|{'available':False,'reason':'docker daemon not reachable'}
        options=r.text.split('\n',1)[1].strip()
        out['security_options']=options
        out['rootless']='rootless' in options
        if not self.image: return out|{'available':False,'reason':'no operator-approved image configured'}
        r=await subprocess_run(['docker','image','inspect','--format','{{.Id}}',self.image],self.root,15,{'PATH':os.environ.get('PATH','/usr/bin:/bin'),'HOME':os.environ.get('HOME','/tmp')})
        if not r.ok: return out|{'available':False,'reason':'image not present locally (--pull=never)'}
        return out|{'available':True,'image_id':r.text.split('\n',1)[1].strip(),'reason':'adversarial isolation tests not run (decision D02 pending)'}

    async def _probe_sandbox(self):
        """Run the in-sandbox self-test and read the scope's cgroup limits from the host while it runs."""
        reason=sandbox.missing()
        if reason: return {'available':False,'verified_isolation':False,'reason':reason}
        fd=os.memfd_create('agent-harness-seccomp'); os.write(fd,sandbox.seccomp_filter()); os.lseek(fd,0,os.SEEK_SET)
        unit=sandbox.unit_name(); env=sandbox.host_env()
        argv=['/bin/sh','-c',sandbox.SELF_TEST,'sh',str(Path.home()),str(Path(self.root).resolve()),*self.read_paths]
        try:
            task=asyncio.create_task(subprocess_run(sandbox.command(self.root,argv,fd,unit,self.read_paths),self.root,20,env,pass_fds=(fd,)))
            await asyncio.sleep(.5)
            show=await subprocess_run([sandbox.tool('systemctl'),'--user','show',unit+'.scope',*(f'-p{k}' for k in sandbox.LIMITS)],self.root,10,env)
            r=await task
        finally: os.close(fd)
        checks={k:k in r.text.split() for k in sandbox.SELF_TEST_EXPECT}
        props=dict(x.split('=',1) for x in show.text.split('\n')[1:] if '=' in x)
        checks['cgroup_limits']=props.get('TasksMax')==sandbox.LIMITS['TasksMax'] and props.get('MemorySwapMax')=='0' and props.get('MemoryMax','infinity') not in ('infinity','')
        failed=[k for k,v in checks.items() if not v]
        return {'available':not failed,'verified_isolation':not failed,'checks':checks,'limits':props,'bwrap':'.'.join(map(str,sandbox.bwrap_version(sandbox.tool('bwrap')))),
                'network':'none (loopback only)','reason':'all sandbox self-test checks passed' if not failed else 'self-test failed: '+', '.join(failed)}
