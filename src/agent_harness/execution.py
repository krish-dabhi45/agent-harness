import asyncio, os, shutil, signal, uuid
from pathlib import Path
from .types import Result

async def subprocess_run(argv, cwd, timeout=60, env=None, limit=32000):
    p=await asyncio.create_subprocess_exec(*argv,cwd=cwd,env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT,start_new_session=True)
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
        return Result(p.returncode==0,f'exit={p.returncode}; bytes={total}\n'+('[output truncated; tail follows]\n' if total>limit else '')+text)
    except (TimeoutError, asyncio.CancelledError) as exc:
        try: os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError: pass
        await p.wait(); task.cancel(); await asyncio.gather(task,return_exceptions=True)
        if isinstance(exc,asyncio.CancelledError): raise
        return Result(False,f'command timed out after {timeout}s')

class Executor:
    def __init__(self, root:Path, mode='disabled', image=None):
        if mode not in ('disabled','trusted-local','docker'): raise ValueError('invalid execution backend')
        self.root,self.mode,self.image=root,mode,image
    async def run(self,argv,timeout=60):
        if self.mode=='disabled': return Result(False,'Command execution disabled by operator. Enable an isolated Docker backend or explicitly trust a local workspace.')
        if self.mode=='trusted-local':
            # Not a sandbox. Filter environment to avoid accidental key inheritance, not adversarial access.
            env={k:v for k,v in os.environ.items() if k in {'PATH','HOME','LANG','LC_ALL','TERM','VIRTUAL_ENV','TMPDIR'}}
            try: return await subprocess_run(argv,self.root,timeout,env)
            except FileNotFoundError: return Result(False,f'Executable missing: {argv[0]}. Select an approved dependency or ask operator to provision it.')
        if not shutil.which('docker'): return Result(False,'Docker executable unavailable; no insecure fallback.')
        if not self.image: return Result(False,'Docker image must be configured by operator.')
        name='agent-harness-'+uuid.uuid4().hex
        args=['docker','run','--rm','--name',name,'--pull=never','--network=none','--read-only','--cap-drop=ALL',
              '--security-opt=no-new-privileges','--pids-limit=128','--memory=1g','--cpus=2','--tmpfs','/tmp:rw,nosuid,nodev,size=128m',
              '--user',f'{os.getuid()}:{os.getgid()}','--mount',f'type=bind,src={self.root},dst=/workspace','-w','/workspace','-e','HOME=/tmp',self.image,*argv]
        try: return await subprocess_run(args,self.root,timeout)
        finally:
            # Killing the CLI does not necessarily kill the container.
            await subprocess_run(['docker','rm','-f',name],self.root,10)
