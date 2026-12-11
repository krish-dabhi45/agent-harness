"""Linux command sandbox: bubblewrap namespaces + seccomp-bpf + systemd user-scope cgroup limits.

Same model as Claude Code's sandbox-runtime and Codex CLI on Linux (bubblewrap + seccomp). Exact policy:
docs/decisions/ADR-0005-command-sandbox.md. No fallback: if any layer is unavailable the command is refused.
"""
import os, platform, shutil, struct, uuid
from pathlib import Path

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

def command(root, argv, seccomp_fd, unit, read_paths=(), protect=()):
    """Full host argv: systemd-run scope -> prlimit -> bwrap -> argv."""
    root = str(Path(root).resolve())
    home = str(Path.home())
    mounts = ['--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/dev/shm']
    # $HOME gets its own tmpfs only when not already under a hidden root (avoids a named mountpoint in /home).
    for p in (*HIDDEN, *(() if any(home == h or home.startswith(h + '/') for h in HIDDEN) else (home,))):
        if os.path.isdir(p) and not os.path.islink(p): mounts += ['--tmpfs', p]
    for p in read_paths: mounts += ['--ro-bind', p, p]   # operator-approved toolchains (e.g. ~/.cargo), after hiding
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
