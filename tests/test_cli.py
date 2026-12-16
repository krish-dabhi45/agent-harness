# ADR-0015: the interactive CLI driven through a real pseudo-terminal (pty.fork: the child owns a controlling terminal,
# so Ctrl-C/Ctrl-D go through the line discipline as they do for a person). MOCK_PROVIDER: the model is the scripted
# fixture provider, so this verifies the terminal client, Service and kernel behaviour, not model quality. The live
# equivalent was benchmarks/cli_live_session.py@ecc712f.
import json
import os
import re
import select
import shutil
import sqlite3
import subprocess
import sys
import time
try: import pty  # POSIX only (needs termios); the pty tests skip elsewhere
except ImportError: pty = None
from pathlib import Path
import pytest

SRC = Path(__file__).resolve().parents[1]/'src'
ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]|\r')

class Term:
    """Minimal expect over a pty (no third-party dependency)."""
    def __init__(self, argv, env, cwd, log):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd); os.execve(argv[0], argv, env)
        self.buf, self.pos, self.log = '', 0, log
    def _read(self, timeout):
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r: return False
        try: data = os.read(self.fd, 65536).decode('utf-8', 'replace')
        except OSError: return None
        self.buf += ANSI.sub('', data); self.log.write(data); self.log.flush()
        if os.environ.get('AGENT_HARNESS_MIRROR') == '1': sys.stdout.write(data); sys.stdout.flush()  # show the live session on this terminal
        return True
    def expect(self, pattern, timeout=30):
        end = time.time() + timeout; rx = re.compile(pattern)
        while True:
            m = rx.search(self.buf, self.pos)
            if m: self.pos = m.end(); return m
            left = end - time.time()
            if left <= 0 or self._read(min(left, 0.5)) is None:
                raise AssertionError(f'timeout waiting for {pattern!r}; tail:\n{self.buf[-2500:]}')
    def send(self, text): os.write(self.fd, text.encode())
    def line(self, text): self.send(text + '\r')
    def wait(self, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            self._read(0.2)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid: return os.waitstatus_to_exitcode(status)
        os.kill(self.pid, 9); raise AssertionError('process did not exit')

def _script(tmp):
    t = [{'text': 'Noted: your name is Ada.'},                                                     # 0  message 1
         {'text': 'Your name is Ada.'},                                                            # 1  follow-up
         {'calls': [{'id': 'w1', 'name': 'write_file', 'arguments': {'path': 'hello.txt', 'content': 'hello\n', 'expected_sha256': 'absent'}}]},  # 2
         {'text': 'Created hello.txt.'},                                                           # 3
         {'calls': [{'id': 'w2', 'name': 'write_file', 'arguments': {'path': 'secret.txt', 'content': 'x\n', 'expected_sha256': 'absent'}}]},  # 4
         {'text': 'Understood, secret.txt was not created.'},                                      # 5
         {'calls': [{'id': 'c1', 'name': 'run_command', 'arguments': {'argv': ['sleep', '37'], 'timeout': 60}}]},  # 6 cancelled
         {'calls': [{'id': 'c2', 'name': 'run_command', 'arguments': {'argv': ['sleep', '3'], 'timeout': 60}}]},   # 7 steered
         {'text': 'Hi! (your queued correction arrived)'},                                         # 8
         {'text': 'Yes, same conversation.'},                                                      # 9  after relaunch
         {'text': 'The PRD asks for a pantry list.'}]                                              # 10 attachment
    p = tmp/'script.json'; p.write_text(json.dumps(t)); return p

@pytest.mark.skipif(sys.platform != 'linux' or not shutil.which('bwrap'), reason='pty + bubblewrap sandbox (Linux)')
def test_interactive_cli_session_through_a_real_pty(tmp_path):
    ws, state = tmp_path/'ws', tmp_path/'state'; ws.mkdir()
    (ws/'PRD.md').write_text('# Pantry\nUsers keep a list of pantry items.\n')
    model = _script(tmp_path)
    # AGENT_HARNESS_TEST_INSTALLED=1: drive the installed console script (clean-environment check), not the source tree.
    installed = os.environ.get('AGENT_HARNESS_TEST_INSTALLED') == '1'
    env = {**{k: v for k, v in os.environ.items() if not k.startswith(('OPENAI', 'ANTHROPIC', 'PYTHONPATH'))}, 'TERM': 'xterm',
           'AGENT_HARNESS_FIXTURE_PROVIDER': '1', 'AGENT_HARNESS_LOCK_DIR': str(tmp_path/'locks'), 'COLUMNS': '200', **({} if installed else {'PYTHONPATH': str(SRC)})}
    argv = [*([str(Path(sys.executable).parent/'agent-harness')] if installed else [sys.executable, '-m', 'agent_harness.cli']), '--workspace', str(ws), '--state-dir', str(state), '--provider', 'fixture', '--model', str(model),
            '--execution', 'sandbox', '--approve-tool', 'write_file']
    log = open(os.environ.get('AGENT_HARNESS_PTY_TRANSCRIPT') or tmp_path/'pty.log', 'w', encoding='utf-8')
    db = lambda: sqlite3.connect(next(state.glob('*[0-9a-f].sqlite3')))
    def run_data(rid):
        st, data = db().execute('SELECT status,data FROM runs WHERE id=?', (rid,)).fetchone(); return st, json.loads(data)
    def user_messages(rid):
        return [json.loads(r[0])['content'] for r in db().execute("SELECT item FROM transcript WHERE run_id=? ORDER BY seq", (rid,)) if json.loads(r[0]).get('role') == 'user']

    t = Term(argv, env, ws, log)
    t.expect(r'agent-harness interactive'); t.expect(r'approval required for: write_file'); t.expect(r'you› ')
    # 1. natural-language request
    t.line('My name is Ada. Remember it.'); m = t.expect(r'\[conversation ([0-9a-f]{32})\]'); rid = m.group(1)
    t.expect(r'Noted: your name is Ada\.'); t.expect(r'\[model finished, unverified'); t.expect(r'you› ')
    # 2. follow-up in the same conversation: the request carries the earlier exchange
    t.line('What is my name?'); t.expect(r'Your name is Ada\.'); t.expect(r'you› ')
    assert user_messages(rid)[:2] == ['My name is Ada. Remember it.', 'What is my name?']
    # 3-5. consequential action pauses for approval; approve -> effect; deny -> no effect
    t.line('Create hello.txt'); t.expect(r'Approval needed \(id ([0-9a-f]{16})\)'); t.expect(r'write_file \{"path": "hello.txt"')
    assert not (ws/'hello.txt').exists(), 'nothing runs before the decision'
    t.expect(r'allow write_file\? '); t.line('y'); t.expect(r'✓ write_file hello.txt'); t.expect(r'Created hello\.txt\.'); t.expect(r'you› ')
    assert (ws/'hello.txt').read_text() == 'hello\n'
    t.line('Create secret.txt'); t.expect(r'allow write_file\? '); t.line('n'); t.expect(r'w2 denied'); t.expect(r'not created'); t.expect(r'you› ')
    assert not (ws/'secret.txt').exists()
    # 6. cancel an active task with Ctrl-C: the sandboxed process is gone afterwards
    t.line('Run the long job'); t.expect(r'\[working'); time.sleep(2.5)
    assert subprocess.run(['pgrep', '-f', 'sleep 37'], capture_output=True).returncode == 0, 'the command is running'
    t.send('\x03'); t.expect(r'\[cancelling'); t.expect(r'\[recovery_required: cancelled[^\]]*1 action\(s\) with unknown effect'); t.expect(r'nothing is re-run'); t.expect(r'you› ')
    time.sleep(0.5)
    assert subprocess.run(['pgrep', '-f', 'sleep 37'], capture_output=True).returncode == 1, 'no process left after cancel'
    st, data = run_data(rid)
    last = json.loads(db().execute('SELECT item FROM transcript WHERE run_id=? ORDER BY seq DESC LIMIT 1', (rid,)).fetchone()[0])
    assert st == 'recovery_required' and last['code'] == 'RECOVERY_REQUIRED', 'the model is told the effect is unknown'
    # 7. steering: a line typed while the agent works is queued and sent at the next safe checkpoint
    t.line('Run the short job'); t.expect(r'\[working'); time.sleep(0.8)
    t.line('Also say hi'); t.expect(r'\[queued: the run pauses at the next safe checkpoint')
    t.expect(r'operator message received; paused at a safe checkpoint'); t.expect(r'\[sending your queued message\]')
    t.expect(r'Hi! \(your queued correction arrived\)'); t.expect(r'you› ')
    assert user_messages(rid)[-1] == 'Also say hi'
    # 8. usage, diff, artifacts
    t.line('/usage'); t.expect(r'tokens: conversation'); t.expect(r'per-message limits'); t.expect(r'you› ')
    t.line('/diff'); t.expect(r'\+\+\+ b/hello\.txt'); t.expect(r'\+hello'); t.expect(r'you› ')
    t.line('/artifacts'); t.expect(r'state directory: '); t.expect(r'you› ')
    t.line('/exit'); assert t.wait() == 0
    # 9. relaunch and resume the same conversation
    t = Term(argv, env, ws, log)
    t.expect(r'you› '); t.line('/history'); t.expect(rid); t.expect(r'you› ')
    t.line('/resume'); t.expect(rf'\[resumed conversation {rid}'); t.expect(r'you› ')
    t.line('Are we in the same conversation?'); t.expect(r'Yes, same conversation\.'); t.expect(r'you› ')
    # 10. attachment: an operator file goes into the next message
    t.line('/attach PRD.md'); t.expect(r'text file attached'); t.expect(r'you› ')
    t.line('Summarize the PRD'); t.expect(r'pantry list'); t.expect(r'you› ')
    assert 'Users keep a list of pantry items.' in user_messages(rid)[-1]
    t.line('/status'); t.expect(r'conversation [0-9a-f]{32}: unverified'); t.expect(r'you› ')
    t.send('\x04'); assert t.wait() == 0
    st, data = run_data(rid)
    assert (data['segment']['messages'], data['turns']) == (9, 11)
    log.close()

def test_follow_up_refuses_runs_awaiting_approval_or_with_unknown_effects(tmp_path):
    """Service level (MOCK_PROVIDER): continue is refused while a decision is pending, and a stale approval id is rejected."""
    import asyncio
    from agent_harness.ide import Service
    from agent_harness.providers import FixtureProvider
    ws = tmp_path/'ws'; ws.mkdir(); model = _script(tmp_path); os.environ['AGENT_HARNESS_LOCK_DIR'] = str(tmp_path/'locks')
    script = json.loads(model.read_text())
    model.write_text(json.dumps([script[2], script[3], script[2] | {'calls': [{**script[2]['calls'][0], 'id': 'w9', 'arguments': {'path': 'two.txt', 'content': '2\n', 'expected_sha256': 'absent'}}]}, {'text': 'ok'}]))
    msgs = []
    base = {'provider': 'fixture', 'model': str(model), 'mode': 'edit', 'approve_tools': ['write_file']}
    async def case():
        svc = Service(ws, tmp_path/'state', msgs.append, lambda p, m: FixtureProvider(m))
        reply = lambda i: next(m for m in msgs if m.get('id') == i)
        try:
            await svc.handle({'id': 1, 'op': 'start', 'task': 'write', **base}); await svc.active; rid = reply(1)['run_id']
            await svc.handle({'id': 2, 'op': 'continue', 'run_id': rid, 'text': 'more', **base}); assert 'awaits an operator approval' in reply(2)['error']
            await svc.handle({'id': 3, 'op': 'inspect', 'run_id': rid}); pa = reply(3)['summary']['pending_approval']
            await svc.handle({'id': 4, 'op': 'resume', 'run_id': rid, **base, 'approval': {'w1': 'approve', 'zz': 'deny'}, 'approval_id': pa['id']}); assert 'each gated call' in reply(4)['error']
            await svc.handle({'id': 5, 'op': 'resume', 'run_id': rid, **base, 'approval': {'w1': 'approve'}, 'approval_id': pa['id']}); await svc.active
            await svc.handle({'id': 6, 'op': 'continue', 'run_id': rid, 'text': 'and another', **base}); await svc.active
            # A replayed decision carrying the first batch's id cannot approve the new, different batch.
            await svc.handle({'id': 7, 'op': 'resume', 'run_id': rid, **base, 'approval': 'approve', 'approval_id': pa['id']}); assert 'stale' in reply(7)['error']
            assert not (ws/'two.txt').exists() and (ws/'hello.txt').exists()
            await svc.handle({'id': 8, 'op': 'inspect', 'run_id': rid}); assert reply(8)['summary']['pending_approval']['id'] != pa['id']
        finally: await svc.close()
    asyncio.run(case())

def test_follow_up_after_an_output_limit_cut_tells_the_model(tmp_path):
    """MOCK_PROVIDER: a reply cut off at the output limit is discarded; the next message must say so, or the model regenerates it."""
    import asyncio
    from agent_harness.ide import Service
    from agent_harness.providers import FixtureProvider
    ws = tmp_path/'ws'; ws.mkdir(); model = tmp_path/'m.json'; os.environ['AGENT_HARNESS_LOCK_DIR'] = str(tmp_path/'locks')
    cut = {'text': '', 'complete': False, 'meta': {'finish_reason': 'length', 'max_tokens': 8192}}
    model.write_text(json.dumps([cut, cut, cut, {'text': 'ok'}]))
    msgs = []; base = {'provider': 'fixture', 'model': str(model), 'mode': 'edit'}
    async def case():
        svc = Service(ws, tmp_path/'state', msgs.append, lambda p, m: FixtureProvider(m))
        try:
            await svc.handle({'id': 1, 'op': 'start', 'task': 'write a big file', **base}); await svc.active
            rid = next(m for m in msgs if m.get('id') == 1)['run_id']
            assert next(m for m in msgs if m.get('event') == 'finished')['status'] == 'incomplete'  # two in-run continuations, then the third cut stops
            await svc.handle({'id': 2, 'op': 'continue', 'run_id': rid, 'text': 'continue', **base}); await svc.active
        finally: await svc.close()
        return rid
    rid = asyncio.run(case())
    db = sqlite3.connect(next((tmp_path/'state').glob('*[0-9a-f].sqlite3')))
    st, data = db.execute('SELECT status,data FROM runs WHERE id=?', (rid,)).fetchone(); data = json.loads(data)
    users = [json.loads(r[0])['content'] for r in db.execute("SELECT item FROM transcript WHERE run_id=? ORDER BY seq", (rid,)) if json.loads(r[0]).get('role') == 'user']
    assert users[0] == 'write a big file' and len(users) == 4 and st == 'unverified'
    assert all(u.startswith('[harness: your previous response was cut off at the output limit') for u in users[1:]) and users[3].endswith('continue')

@pytest.mark.skipif(sys.platform != 'linux' or not shutil.which('bwrap'), reason='pty + bubblewrap sandbox (Linux)')
def test_ctrl_d_during_a_task_cancels_it_and_exits(tmp_path):
    ws = tmp_path/'ws'; ws.mkdir(); model = tmp_path/'s.json'
    model.write_text(json.dumps([{'calls': [{'id': 'c1', 'name': 'run_command', 'arguments': {'argv': ['sleep', '41'], 'timeout': 60}}]}]))
    env = {**{k: v for k, v in os.environ.items() if not k.startswith(('OPENAI', 'ANTHROPIC'))}, 'PYTHONPATH': str(SRC), 'TERM': 'xterm',
           'AGENT_HARNESS_FIXTURE_PROVIDER': '1', 'AGENT_HARNESS_LOCK_DIR': str(tmp_path/'locks')}
    t = Term([sys.executable, '-m', 'agent_harness.cli', '--workspace', str(ws), '--state-dir', str(tmp_path/'state'), '--provider', 'fixture',
              '--model', str(model), '--execution', 'sandbox'], env, ws, open(tmp_path/'pty.log', 'w'))
    t.expect(r'you› '); t.line('go'); t.expect(r'\[working'); time.sleep(2)
    t.send('\x04'); assert t.wait(30) == 0
    assert subprocess.run(['pgrep', '-f', 'sleep 41'], capture_output=True).returncode == 1

def test_next_message_waits_for_the_previous_runs_cleanup(tmp_path):
    """Found live (ADR-0015): 'finished' is emitted before the run's tools close (a device session takes seconds), so a quick
    next message hit 'workspace already has an active run'. The client now waits for the cleanup. MOCK_PROVIDER."""
    import asyncio
    from agent_harness.cli import Chat
    from agent_harness.cli import parser
    from agent_harness.ide import Service
    from agent_harness.providers import FixtureProvider
    ws = tmp_path/'ws'; ws.mkdir(); model = tmp_path/'s.json'; model.write_text(json.dumps([{'text': 'one'}, {'text': 'two'}]))
    os.environ['AGENT_HARNESS_LOCK_DIR'] = str(tmp_path/'locks')
    class Slow(FixtureProvider):
        async def close(self): await asyncio.sleep(1.5)
    factory = lambda p, m: Slow(m)
    a = parser().parse_args(['--workspace', str(ws), '--state-dir', str(tmp_path/'state'), '--provider', 'fixture', '--model', str(model)])
    async def case():
        c = Chat(a, factory, out=open(os.devnull, 'w')); c.events, c.lines = asyncio.Queue(), asyncio.Queue()
        c.svc = Service(ws, a.state_dir, c._send, factory)
        try:
            await c.message('first'); await c.message('second')  # raised ValueError('workspace already has an active run') before
            return c.svc.state.load(c.run_id)
        finally: await c.svc.close()
    status, data = asyncio.run(case())
    assert status == 'unverified' and data['last_text'] == 'two'

def test_design_gate_through_the_cli_refuses_unproven_prototypes_and_operator_bypass(tmp_path):
    """ADR-0018 §3 end to end (real CLI subprocesses, Service, kernel, State; scripted model): a prototype whose
    "screenshots" are files the model wrote is never submitted; the model gets the recomputed problems once, the same
    problems again stop the run for the operator, and no --design decision exists to bypass it. (The approve/revise path
    with journaled device captures is tested on the Service: tests/test_core.py.)"""
    ws, state = tmp_path/'ws', tmp_path/'state'; ws.mkdir(); fx = Path(__file__).parent/'fixtures'/'expense'
    w = lambda i, path, text: {'calls': [{'id': f'c{i}', 'name': 'write_file', 'arguments': {'path': path, 'content': text, 'expected_sha256': 'absent'}}]}
    (tmp_path/'m.json').write_text(json.dumps([w(1, 'PRD-1.md', (fx/'PRD-1.md').read_text(encoding='utf-8')), w(2, 'PRD-2.md', (fx/'PRD-2.md').read_text(encoding='utf-8')),
        w(3, 'DESIGN.md', (fx/'DESIGN.md').read_text(encoding='utf-8')), w(4, 'app/lib/main.dart', 'void main() {}\n'), w(5, 'proto/app.apk', 'PK'),
        w(6, 'proto/screens/SCR-01.png', 'not a capture'), {'text': 'prototype done, all screens captured'}, {'text': 'done, it is ready'}, w(7, 'x.txt', 'never\n')]))
    env = {**{k: v for k, v in os.environ.items() if not k.startswith(('OPENAI', 'ANTHROPIC', 'PYTHONPATH'))}, 'PYTHONPATH': str(SRC),
           'AGENT_HARNESS_FIXTURE_PROVIDER': '1', 'AGENT_HARNESS_LOCK_DIR': str(tmp_path/'locks')}
    cli = lambda *a: subprocess.run([sys.executable, '-m', 'agent_harness.cli', '--workspace', str(ws), '--state-dir', str(state), '--provider', 'fixture',
                                     '--model', str(tmp_path/'m.json'), '--mode', 'edit', '--quiet', '--max-turns', '10', *a], capture_output=True, text=True, env=env, timeout=120)
    def row():
        rid, st, data = sqlite3.connect(next(state.glob('*[0-9a-f].sqlite3'))).execute('SELECT id,status,data FROM runs').fetchone(); return rid, st, json.loads(data)['objective_state']
    gate = [x for r in ('prd1=PRD-1.md', 'prd2=PRD-2.md', 'design=DESIGN.md', 'prototype=proto/app.apk', 'screenshots=proto/screens', 'source=app/lib') for x in ('--objective-gate', r)]
    assert cli('build the prototype', '--objective', *gate).returncode == 1
    rid, st, o = row()
    assert o['status'] == 'blocked' and o['gate']['status'] == 'open' and o['gate']['submitted'] is None and len(o['segments']) == 2
    assert 'proto/screens/SCR-01.png: not a device_capture of this run' in o['stop_reason'] and 'still not ready after a repair request' in o['stop_reason']
    r = cli('--resume', rid, '--design', 'approve', '--note', 'ok'); assert r.returncode != 0 and 'no prototype is awaiting a design decision' in r.stderr + r.stdout
    assert not (ws/'x.txt').exists() and row()[2]['gate']['decisions'] == []
    # Live: --context-target, --max-output and --reasoning-effort given on resume were dropped without a word. A fixed value
    # that differs is refused with the run's value; the working-context target may change (pruning only).
    r = cli('--resume', rid, '--message', 'go on', '--max-turns', '11'); assert r.returncode != 0 and '--max-turns (run has 10)' in r.stderr, r.stderr
    cli('--resume', rid, '--message', 'go on', '--context-target', '4096')
    assert json.loads(sqlite3.connect(next(state.glob('*[0-9a-f].sqlite3'))).execute('SELECT data FROM runs').fetchone()[0])['context']['target'] == 4096

def test_message_continues_a_finished_or_blocked_run_from_the_cli():
    """ADR-0017 live: a run blocked on a disconnected phone could not be continued from the CLI (`--resume` serves only
    paused runs; continue needs an operator message)."""
    from agent_harness.cli import message, parser
    m = message(parser().parse_args(['--resume', 'r1', '--message', 'The phone is reconnected.']))
    assert (m['op'], m['run_id'], m['text']) == ('continue', 'r1', 'The phone is reconnected.')
    with pytest.raises(ValueError): message(parser().parse_args(['t', '--message', 'x']))
