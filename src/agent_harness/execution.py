import asyncio, os, platform, shutil, signal, struct, uuid
from pathlib import Path
from .types import Result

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
        # a byte far past any content: locking byte 0 made the holder record unreadable to the process it refused
        os.lseek(fd,1<<30,0)
        try: msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
        except OSError: raise BlockingIOError from None
        finally: os.lseek(fd,0,0)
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
    def __init__(self, root:Path, mode='disabled', image=None, read_paths=(), overlay_paths=()):
        if mode not in ('disabled','trusted-local','docker','sandbox'): raise ValueError('invalid execution backend')
        self.root,self.mode,self.image=root,mode,image
        # Operator-approved extra read-only paths for the sandbox (toolchains under the hidden home directory).
        self.read_paths=tuple(read_paths)
        self.overlay_paths=tuple(overlay_paths)  # operator-approved, writable inside the sandbox, discarded at exit (ADR-0017)
        # Workspace paths the run pins for verification (set by the kernel): read-only inside sandboxed commands (Q03).
        self.protected=()
        self._probe=None
    async def _sandboxed(self,argv,timeout,limit=CAPTURE):
        fd=os.memfd_create('agent-harness-seccomp')
        os.write(fd,seccomp_filter()); os.lseek(fd,0,os.SEEK_SET)
        unit=unit_name()
        try: return await subprocess_run(command(self.root,argv,fd,unit,self.read_paths,self.protected,self.overlay_paths),self.root,timeout,host_env(),limit,pass_fds=(fd,))
        finally:
            os.close(fd)
            # Cgroup-level kill of anything still in the scope (no-op when the scope already ended).
            await subprocess_run([tool('systemctl'),'--user','stop',unit+'.scope'],self.root,10,host_env())
    async def verified(self):
        """Sandbox probe result, computed once per executor family."""
        if self._probe is None: self._probe=await self.probe()
        return self._probe
    def derive(self,root,read_paths=()):
        """Same backend and verified probe, different writable root and extra read-only paths (dependency provisioning)."""
        e=Executor(Path(root),self.mode,self.image,(*self.read_paths,*read_paths),self.overlay_paths); e._probe=self._probe; return e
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
            fd=os.memfd_create('agent-harness-seccomp'); os.write(fd,seccomp_filter()); os.lseek(fd,0,os.SEEK_SET)
            unit=unit_name()
            try: return await asyncio.create_subprocess_exec(*command(self.root,argv,fd,unit,self.read_paths,self.protected,self.overlay_paths),cwd=self.root,env=host_env(),pass_fds=(fd,),**pipes,**group),unit
            finally: os.close(fd)  # the child holds its own copy until bwrap has loaded the filter
        raise RuntimeError(f'execution backend {self.mode!r} cannot run a language server')
    async def stop(self,proc,unit=None):
        if proc.returncode is None: await _kill_tree(proc)
        await proc.wait()
        if unit: await subprocess_run([tool('systemctl'),'--user','stop',unit+'.scope'],self.root,10,host_env())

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
        reason=missing()
        if reason: return {'available':False,'verified_isolation':False,'reason':reason}
        fd=os.memfd_create('agent-harness-seccomp'); os.write(fd,seccomp_filter()); os.lseek(fd,0,os.SEEK_SET)
        unit=unit_name(); env=host_env()
        argv=['/bin/sh','-c',SELF_TEST,'sh',str(Path.home()),str(Path(self.root).resolve()),*self.read_paths]
        try:
            task=asyncio.create_task(subprocess_run(command(self.root,argv,fd,unit,self.read_paths),self.root,20,env,pass_fds=(fd,)))
            await asyncio.sleep(.5)
            show=await subprocess_run([tool('systemctl'),'--user','show',unit+'.scope',*(f'-p{k}' for k in LIMITS)],self.root,10,env)
            r=await task
        finally: os.close(fd)
        checks={k:k in r.text.split() for k in SELF_TEST_EXPECT}
        props=dict(x.split('=',1) for x in show.text.split('\n')[1:] if '=' in x)
        checks['cgroup_limits']=props.get('TasksMax')==LIMITS['TasksMax'] and props.get('MemorySwapMax')=='0' and props.get('MemoryMax','infinity') not in ('infinity','')
        failed=[k for k,v in checks.items() if not v]
        return {'available':not failed,'verified_isolation':not failed,'checks':checks,'limits':props,'bwrap':'.'.join(map(str,bwrap_version(tool('bwrap')))),
                'network':'none (loopback only)','reason':'all sandbox self-test checks passed' if not failed else 'self-test failed: '+', '.join(failed)}

# ── formerly py ────────────────────────────────────────
# Linux command sandbox: bubblewrap namespaces + seccomp-bpf + systemd user-scope cgroup limits.
#
# Same model as Claude Code's sandbox-runtime and Codex CLI on Linux (bubblewrap + seccomp). Exact policy:
# docs/design.md#adr-0005. No fallback: if any layer is unavailable the command is refused.
SYSTEM_PATH = '/usr/local/bin:/usr/bin:/bin'
MIN_BWRAP = (0, 8, 0)  # --disable-userns
# Top-level workspace entries re-mounted read-only: VCS internals, editor/agent config, shell startup files.
# shortcut: only entries that exist at command start are protected (bind mounts need a source), and only at the
# workspace root; nested .git (submodules) are writable. Same limitation as Claude Code on Linux.
PROTECTED = ('.git', '.vscode', '.idea', '.claude', '.agents', '.codex', '.mcp.json', '.envrc', '.gitconfig',
             '.bashrc', '.bash_profile', '.bash_login', '.profile', '.zshrc', '.zprofile', '.zshenv')
# Host locations hidden behind empty tmpfs (credentials, other users, sockets incl. docker.sock, removable media).
HIDDEN = ('/home', '/root', '/tmp', '/var/tmp', '/run', '/mnt', '/media', '/srv')
# MemorySwapMax=0: otherwise the cgroup swaps instead of hitting the memory limit.
LIMITS = {'MemoryMax': '2G', 'MemorySwapMax': '0', 'TasksMax': '512'}
RLIMITS = ('--core=0', '--fsize=1073741824', '--nofile=4096')

# --- seccomp-bpf (x86_64 only) -------------------------------------------------------------------------
AUDIT_ARCH_X86_64 = 0xc000003e
RET_ALLOW, RET_KILL = 0x7fff0000, 0x80000000
def _errno(e): return 0x00050000 | e
EPERM, ENOSYS = 1, 38
# x86_64 syscall numbers -> EPERM.
DENY = {'unshare': 272, 'setns': 308, 'mount': 165, 'umount2': 166, 'pivot_root': 155, 'open_tree': 428, 'move_mount': 429,
        'fsopen': 430, 'fsconfig': 431, 'fsmount': 432, 'fspick': 433, 'mount_setattr': 442, 'add_key': 248, 'request_key': 249,
        'keyctl': 250, 'bpf': 321, 'perf_event_open': 298, 'userfaultfd': 323}
SYS_SOCKET, SYS_CLONE, SYS_CLONE3, AF_UNIX = 41, 56, 435, 1
CLONE_NS_FLAGS = 0x00020000 | 0x02000000 | 0x04000000 | 0x08000000 | 0x10000000 | 0x20000000 | 0x40000000 | 0x00000080

def seccomp_filter():
    """Classic BPF program over struct seccomp_data {int nr; u32 arch; u64 ip; u64 args[6]} (little endian)."""
    ld = lambda off: (0x20, 0, 0, off)                     # BPF_LD|BPF_W|BPF_ABS
    jeq = lambda k, t, f: (0x15, t, f, k)                  # BPF_JMP|BPF_JEQ|BPF_K
    jge = lambda k, t, f: (0x35, t, f, k)
    jset = lambda k, t, f: (0x45, t, f, k)
    ret = lambda k: (0x06, 0, 0, k)
    prog = [ld(4), jeq(AUDIT_ARCH_X86_64, 1, 0), ret(RET_KILL),   # foreign ABI (e.g. i386 int 0x80) killed
            ld(0), jge(0x40000000, 0, 1), ret(_errno(ENOSYS))]    # x32 ABI aliases
    for nr in DENY.values(): prog += [jeq(nr, 0, 1), ret(_errno(EPERM))]
    # clone3 args live behind a pointer seccomp cannot inspect: ENOSYS makes libc fall back to clone.
    prog += [jeq(SYS_CLONE3, 0, 1), ret(_errno(ENOSYS))]
    # socket(AF_UNIX, ...): no path to host Unix sockets; socketpair stays allowed (no external endpoint).
    prog += [jeq(SYS_SOCKET, 0, 3), ld(16), jeq(AF_UNIX, 0, 1), ret(_errno(EPERM)), ld(0)]
    # clone(flags) with any namespace flag.
    prog += [jeq(SYS_CLONE, 0, 3), ld(16), jset(CLONE_NS_FLAGS, 0, 1), ret(_errno(EPERM)), ret(RET_ALLOW)]
    return b''.join(struct.pack('<HBBI', *i) for i in prog)

# --- argv construction --------------------------------------------------------------------------------
def tool(name):
    # Host-side helpers are resolved from system directories only (no PATH hijack via workspace/venv).
    return shutil.which(name, path=SYSTEM_PATH)

def bwrap_version(bwrap):
    import subprocess
    out = subprocess.run([bwrap, '--version'], capture_output=True, text=True, timeout=5).stdout.split()
    return tuple(int(x) for x in out[-1].split('.')[:3]) if out else (0,)

def command(root, argv, seccomp_fd, unit, read_paths=(), protect=(), overlay_paths=()):
    """Full host argv: systemd-run scope -> prlimit -> bwrap -> argv."""
    root = str(Path(root).resolve())
    home = str(Path.home())
    mounts = ['--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/dev/shm']
    # $HOME gets its own tmpfs only when not already under a hidden root (avoids a named mountpoint in /home).
    for p in (*HIDDEN, *(() if any(home == h or home.startswith(h + '/') for h in HIDDEN) else (home,))):
        if os.path.isdir(p) and not os.path.islink(p): mounts += ['--tmpfs', p]
    for p in read_paths: mounts += ['--ro-bind', p, p]   # operator-approved toolchains (e.g. ~/.cargo), after hiding
    # ADR-0017: toolchains that write into their own install (the Flutter tool's bin/cache stamps): visible and writable
    # inside, every write kept in an invisible tmpfs and discarded at exit; the host directory is never changed.
    for p in overlay_paths: mounts += ['--overlay-src', p, '--tmp-overlay', p]
    mounts += ['--bind', root, root]
    for name in PROTECTED:
        p = os.path.join(root, name)
        if os.path.lexists(p) and not os.path.islink(p): mounts += ['--ro-bind', p, p]
    # Verification inputs of the run (operator-protected and pinned verifier paths): a command cannot change them, even
    # temporarily. shortcut: absent paths cannot be bind-mounted; creating one is caught by the kernel's digest check.
    for p in map(str, protect):
        if os.path.lexists(p) and not os.path.islink(p) and Path(p).resolve().is_relative_to(root): mounts += ['--ro-bind', p, p]
    env = ['--clearenv', '--setenv', 'PATH', SYSTEM_PATH, '--setenv', 'HOME', '/tmp/home', '--setenv', 'TMPDIR', '/tmp',
           '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'TERM', 'dumb', '--setenv', 'PYTHONDONTWRITEBYTECODE', '1']
    scope = [tool('systemd-run'), '--user', '--scope', '--quiet', '--collect', f'--unit={unit}', *(f'-p{k}={v}' for k, v in LIMITS.items()), '--']
    return [*scope, tool('prlimit'), *RLIMITS, '--', tool('bwrap'),
            '--unshare-all', '--unshare-user', '--disable-userns', '--die-with-parent', '--new-session',
            '--hostname', 'sandbox', *mounts, '--dir', '/tmp/home', *env, '--chdir', root,
            '--seccomp', str(seccomp_fd), '--', *argv]

def host_env():
    # Only what systemd-run needs to reach the user manager; the sandbox itself starts from --clearenv.
    return {k: v for k, v in os.environ.items() if k in ('XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')} | {'PATH': SYSTEM_PATH}

def unit_name(): return 'agent-harness-' + uuid.uuid4().hex[:16]

def missing():
    """Static prerequisites; returns a reason string or None."""
    if platform.system() != 'Linux' or platform.machine() != 'x86_64': return 'sandbox supports Linux x86_64 only (seccomp filter is x86_64)'
    for name in ('bwrap', 'systemd-run', 'systemctl', 'prlimit'):
        if not tool(name): return f'{name} not found in {SYSTEM_PATH}'
    if bwrap_version(tool('bwrap')) < MIN_BWRAP: return 'bubblewrap >= 0.8.0 required (--disable-userns)'
    if not os.environ.get('XDG_RUNTIME_DIR'): return 'no systemd user session (XDG_RUNTIME_DIR unset); cgroup limits unavailable'
    return None

# Self-test executed inside the sandbox by probe(); each line must print the expected token.
SELF_TEST = r'''
grep -q "^Seccomp:[[:space:]]*2" /proc/self/status && echo seccomp_filter
grep -q "^NoNewPrivs:[[:space:]]*1" /proc/self/status && echo no_new_privs
grep -q "^CapEff:[[:space:]]*0000000000000000" /proc/self/status && echo no_capabilities
touch /etc/.agent-harness-probe 2>/dev/null || echo root_read_only
[ ! -e /run/docker.sock ] && [ -z "$(ls -A /run)" ] && echo run_hidden
h="$1"; shift; leak=0; for e in $(ls -A "$h"); do ok=0; for a in "$@"; do case "$a/" in "$h/$e/"*) ok=1;; esac; done; [ $ok = 1 ] || leak=1; done; [ $leak = 0 ] && echo home_hidden
[ "$(tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' ')" = "lo" ] && echo network_isolated
sleep 1
'''.strip()
# /sys is the host's (bind mount): interfaces are checked via the fresh /proc, cgroup limits host-side via systemctl.
SELF_TEST_EXPECT = ('seccomp_filter', 'no_new_privs', 'no_capabilities', 'root_read_only', 'run_hidden', 'home_hidden', 'network_isolated')
