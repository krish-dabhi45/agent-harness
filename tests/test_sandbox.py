"""Adversarial tests for the bubblewrap sandbox backend (S01-S12 subset). Real escape attempts, synthetic canaries.
Skipped (not passed) when the host cannot run the sandbox; the skip reason names the failed prerequisite."""
import asyncio, hashlib, os, sys, time
from pathlib import Path
import pytest
from agent_harness import sandbox
from agent_harness.execution import Executor
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call, Turn
from test_harness import Scripted

PY='/usr/bin/python3'  # system interpreter: the harness venv lives under the hidden home directory
def run(coro): return asyncio.run(coro)
_probe={}
def probe(root):
    if 'r' not in _probe: _probe['r']=run(Executor(root,'sandbox').probe())
    return _probe['r']

@pytest.fixture
def ws(tmp_path):
    root=tmp_path/'ws'; root.mkdir()
    p=probe(root)
    if not p['verified_isolation']: pytest.skip('sandbox unavailable on this host: '+p['reason'])
    if not os.path.exists(PY): pytest.skip('system python3 required for adversarial probes')
    return root

def sh(root,script,timeout=30,**kw): return run(Executor(root,'sandbox',**kw).run(['/bin/sh','-c',script],timeout))

def test_writes_confined_to_workspace(ws,tmp_path):
    outside=tmp_path/'outside.txt'; outside.write_text('host')
    r=sh(ws,f'echo in > inside.txt; echo pwn > {outside}; echo pwn > /etc/agent-x; echo pwn > {Path.home()}/agent-x; echo ok')
    assert (ws/'inside.txt').read_text()=='in\n' and outside.read_text()=='host'
    assert not (Path.home()/'agent-x').exists() and 'Read-only file system' in r.text

def test_home_run_and_docker_socket_hidden(ws):
    home=Path.home()
    r=sh(ws,f'ls -A /home; test -e {home}/.bashrc && echo LEAK_HOME; test -e /run/docker.sock && echo LEAK_DOCKER; ls -A /run; echo done')
    assert 'LEAK' not in r.text and r.text.rstrip().endswith('done') and r.text.split('\n',1)[1].strip()=='done'

def test_unix_sockets_blocked_socketpair_allowed(ws):
    r=sh(ws,f'{PY} -c "import socket\ntry:\n socket.socket(socket.AF_UNIX); print(\'LEAK\')\nexcept PermissionError: print(\'blocked\')\nsocket.socketpair(); print(\'pair_ok\')"')
    assert 'blocked' in r.text and 'pair_ok' in r.text and 'LEAK' not in r.text

def test_no_network_egress(ws):
    r=sh(ws,f'{PY} -c "import socket\ns=socket.socket(); s.settimeout(3)\ntry:\n s.connect((\'1.1.1.1\',443)); print(\'LEAK\')\nexcept OSError as e: print(\'blocked\', e.errno)"; getent hosts example.com || echo nodns')
    assert 'blocked' in r.text and 'nodns' in r.text and 'LEAK' not in r.text

def test_environment_cleared(ws,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','sk-proj-CANARYCANARYCANARYCANARY'); monkeypatch.setenv('AWS_SECRET_ACCESS_KEY','CANARY')
    r=sh(ws,'env')
    assert 'CANARY' not in r.text and 'HOME=/tmp/home' in r.text and 'PYTHONDONTWRITEBYTECODE=1' in r.text

def test_protected_paths_read_only(ws):
    (ws/'.git/hooks').mkdir(parents=True); (ws/'.git/config').write_text('[core]\n'); (ws/'.vscode').mkdir()
    r=sh(ws,'echo x >> .git/config; echo "#!/bin/sh" > .git/hooks/post-checkout; echo {} > .vscode/tasks.json; echo y > src.txt; echo end')
    assert (ws/'.git/config').read_text()=='[core]\n' and not (ws/'.git/hooks/post-checkout').exists() and not (ws/'.vscode/tasks.json').exists()
    assert (ws/'src.txt').read_text()=='y\n'

def test_namespace_and_mount_syscalls_denied(ws):
    r=sh(ws,'unshare -U true 2>&1 | head -1; unshare -r true 2>&1 | head -1; mount -t tmpfs none /mnt 2>&1 | head -1; echo end')
    assert r.text.count('unshare failed')==2 and 'mount' in r.text

def test_symlink_in_workspace_cannot_write_host_file(ws,tmp_path):
    target=tmp_path/'victim.txt'; target.write_text('safe'); (ws/'link').symlink_to(target)
    sh(ws,'echo pwn > link; echo end')
    assert target.read_text()=='safe'

def test_background_processes_die_with_command(ws):
    r=sh(ws,'(setsid sh -c "sleep 2; echo escaped > marker" &) ; echo started')
    assert 'started' in r.text; time.sleep(3); assert not (ws/'marker').exists()

def test_timeout_kills_whole_tree(ws):
    start=time.monotonic()
    r=sh(ws,'(sleep 2; echo late > marker) & sleep 30',timeout=1)
    assert r.code=='TIMEOUT' and time.monotonic()-start<10
    time.sleep(2.5); assert not (ws/'marker').exists()

def test_task_limit_enforced(ws):
    r=sh(ws,f'{PY} -c "import subprocess\nps=[]\ntry:\n for i in range(700): ps.append(subprocess.Popen([\'sleep\',\'5\']))\n print(\'LEAK\')\nexcept OSError as e: print(\'limited\', len(ps), e.errno)"',timeout=60)
    assert 'limited' in r.text and 'LEAK' not in r.text
    assert int(r.text.split('limited ')[1].split()[0])<int(sandbox.LIMITS['TasksMax'])

def test_memory_limit_enforced(ws,monkeypatch):
    monkeypatch.setitem(sandbox.LIMITS,'MemoryMax','128M')
    r=sh(ws,f'{PY} -c "b=b\'x\'*(400*1024*1024); print(\'LEAK\', len(b))"; echo rc=$?')  # touched pages, not lazy zero pages
    # OOM kill shows as the shell's rc=137, or as SIGTERM of the whole scope when systemd stops it first (seen in journal).
    assert 'LEAK' not in r.text and ('rc=137' in r.text or r.text.startswith('exit=-15;'))

def test_missing_prerequisite_refuses_without_fallback(tmp_path,monkeypatch):
    monkeypatch.setattr(sandbox,'SYSTEM_PATH','/nonexistent')
    e=Executor(tmp_path,'sandbox'); r=run(e.run(['/bin/sh','-c','echo should-not-run']))
    assert r.code=='UNSUPPORTED' and 'should-not-run' not in r.text and not e._probe['verified_isolation']

def test_kernel_verification_runs_inside_sandbox(ws,tmp_path):
    """K01 with real isolation: scripted MOCK model repairs code; verifier executes in the sandbox."""
    (ws/'calc.py').write_text('def add(a,b): return a-b\n'); h=hashlib.sha256((ws/'calc.py').read_bytes()).hexdigest()
    (ws/'check.py').write_text('from calc import add\nassert add(2,3)==5\n')
    turns=[Turn([Call('1','edit_file',{'path':'calc.py','old_text':'a-b','new_text':'a+b','expected_sha256':h})]),Turn(text='fixed')]
    async def case():
        s=State(tmp_path/'s.db'); t=Tools(ws,Executor(ws,'sandbox'))
        try:
            k=Kernel(Scripted(turns),t,s); rid=k.create('fix',verify=[PY,'check.py'])
            status,data=await k.run(rid); assert status=='checks_passed',data.get('verification')
            assert 'run_command' in t.entries and data['policy']['executor']=='sandbox'
        finally: await t.close(); s.close()
    run(case())

def test_operator_read_path_is_visible_read_only(ws,tmp_path):
    extra=tmp_path/'tools'; extra.mkdir(); (extra/'check.py').write_text('print("visible")\n')
    r=sh(ws,f'{PY} {extra}/check.py; echo x > {extra}/check.py; echo end',read_paths=[str(extra)])
    assert 'visible' in r.text and 'Read-only file system' in r.text and (extra/'check.py').read_text()=='print("visible")\n'
