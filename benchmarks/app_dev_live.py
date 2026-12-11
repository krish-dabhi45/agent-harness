"""ADR-0015 LIVE_API end-to-end run through the interactive CLI (pty): natural-language audit of the reference app on an
authorized device (device_audit -> validated PRD), then, in a new conversation with a different one-app grant, original
app development from the frozen task (docs/evaluation/adr0015/TASK.md) and that PRD: build, approval-gated install,
launch, device interaction, screenshots, repair. Afterwards the frozen acceptance check runs independently on the device.
The operator role here is mechanical and recorded: it approves device_install prompts only, sends "continue" only
after a per-message budget/turn stop, and stops at the token cap. Credentials come from the environment.
Usage: PYTHONPATH=src .venv/bin/python benchmarks/app_dev_live.py OUT_DIR @PROFILE SERIAL TOKEN_CAP"""
import json, os, re, shutil, sqlite3, subprocess, sys, tarfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_interactive_cli import Term, ANSI

ROOT = Path(__file__).resolve().parents[1]; EVAL = ROOT/'docs'/'evaluation'/'adr0015'
SDK, JDK = Path.home()/'Android'/'Sdk', Path.home()/'.local'/'jdk-17'
REF, APP = 'dev.harness.notes', 'com.agentharness.notes'
MAX_MESSAGES = 12
CONTINUE = 'Continue the task from where you stopped: finish the remaining requirements, build, install, check on the device, and fix defects.'

def main(out, profile, serial, cap):
    out = Path(out).resolve(); out.mkdir(parents=True, exist_ok=True); cap = int(cap)
    runs = Path.home()/'agent-harness-runs'; ws = runs/f'notes-app-{time.strftime("%Y%m%d-%H%M%S")}'; ws.mkdir(parents=True)
    state = runs/f'state-{ws.name}'; scratch = out/'inputs'; scratch.mkdir(parents=True, exist_ok=True)
    from agent_harness.ide import DEFAULT_STATE_DIR
    state.mkdir(mode=0o700, parents=True); shutil.copy(Path(DEFAULT_STATE_DIR)/'skills.json', state/'skills.json')  # the operator catalog (digests re-checked on use)
    task = (EVAL/'TASK.md').read_text().replace('SDK_DIR', str(SDK)).replace('JDK_DIR', str(JDK)); (scratch/'TASK.md').write_text(task)
    env = {**os.environ, 'PYTHONPATH': str(ROOT/'src'), 'TERM': 'xterm', 'COLUMNS': '200'}
    argv = [sys.executable, '-m', 'agent_harness.cli', profile, '--workspace', str(ws), '--state-dir', str(state), '--mode', 'execute', '--execution', 'sandbox',
            '--sandbox-read', str(SDK), '--sandbox-read', str(JDK), '--max-turns', '60', '--max-calls', '400', '--max-seconds', '3600',
            '--skill', 'ui-ux-pro-max', '--skill', 'impeccable-native-references',
            '--device', serial, '--device-app', REF, '--device-allow', '^Delete$', '--device-allow', '^Send$']
    log = open(out/'transcript.raw.txt', 'w', encoding='utf-8'); decisions, segments = [], []
    db = lambda: sqlite3.connect(f'file:{next(state.glob("*[0-9a-f].sqlite3"))}?mode=ro', uri=True)
    def tokens_all():
        try: return sum(json.loads(d).get('tokens_used') or 0 for (d,) in db().execute('SELECT data FROM runs'))
        except (StopIteration, sqlite3.Error): return 0
    def converse(t, text, timeout=4 * 3600):
        """Send one message; answer approvals (device_install: yes; anything else: no); return the final status line."""
        t.line(text); end = time.time() + timeout
        while True:
            m = t.expect(r'(allow (\w+)\? \[y\]es[^\n]*: )|(\n\[([^\]\n]+)\]  tokens: this message ([\d,]+) · conversation ([\d,]+))', timeout=max(1, end - time.time()))
            if m.group(1):
                ans = 'y' if m.group(2) == 'device_install' else 'n'; decisions.append({'tool': m.group(2), 'answer': ans, 't': round(time.time() - t0)}); t.line(ans); continue
            head = m.group(4); status = 'done' if head.startswith('done') else head.split(':', 1)[0]; t.expect(r'you› ', 120)
            return {'status': status, 'line': head[:300], 'message_tokens': int(m.group(5).replace(',', '')), 'conversation_tokens': int(m.group(6).replace(',', ''))}
    t0 = time.time(); t = Term(argv, env, ws, log); t.expect(r'you› ', 120)
    # Conversation 1: audit through natural language.
    seg = converse(t, f'Audit the Android app {REF} on the connected device: run device_audit (max_steps 150, max_seconds 900), '
                      'then summarize its screens, main features, rules and error states in at most 15 lines, and say whether the PRD validated. Do not change files.')
    segments.append({'conversation': 'audit', **seg})
    rid1 = re.findall(r'\[conversation ([0-9a-f]{32})\]', t.buf)[-1]
    arts = next(state.glob('*-artifacts'))  # device_audit stores the validated PRD as this run's text/markdown artifact
    prd_sha = next((r[0] for r in db().execute("SELECT r.sha256 FROM run_artifacts r JOIN artifacts a USING(sha256) WHERE r.run_id=? AND a.mime='text/markdown' ORDER BY a.ts DESC", (rid1,))), None)
    if not prd_sha: raise SystemExit('device_audit produced no PRD artifact; see transcript')
    shutil.copy(arts/prd_sha[:2]/prd_sha, scratch/'PRD.md')
    # Conversation 2: development with the new app's grant.
    for cmd, pat in ((f'/devices grant {serial} {APP} install', r'grant: '), ('/permissions approve device_install', r'permissions: '),
                     ('/new', r'new conversation'), (f'/attach {scratch/"TASK.md"}', r'text file attached'), (f'/attach {scratch/"PRD.md"}', r'text file attached')):
        t.line(cmd); t.expect(pat, 60); t.expect(r'you› ', 60)
    msg = 'Build the app described in the attached TASK.md. The attached PRD.md (an audit of the reference app) is the functional reference.'
    for i in range(MAX_MESSAGES):
        seg = converse(t, msg); segments.append({'conversation': 'app', **seg, 'all_tokens': tokens_all()})
        (out/'segments.json').write_text(json.dumps(segments, indent=1))
        if seg['status'] == 'done' or tokens_all() >= cap: break
        if not re.match(r'(budget_exhausted|incomplete|paused|timeout)', seg['status']): break
        msg = CONTINUE
    rid2 = re.findall(r'\[conversation ([0-9a-f]{32})\]', t.buf)[-1]
    for cmd in ('/usage', '/context', '/status', '/artifacts'): t.line(cmd); t.expect(r'you› ', 60)
    t.line('/exit'); t.wait(120); log.close()
    (out/'transcript.txt').write_text(ANSI.sub('', (out/'transcript.raw.txt').read_text(encoding='utf-8')), encoding='utf-8'); (out/'transcript.raw.txt').unlink()
    # Evidence: run records, source, APK, independent acceptance on the device.
    c = db(); runs_out = {}
    for rid in (rid1, rid2):
        st, data = c.execute('SELECT status,data FROM runs WHERE id=?', (rid,)).fetchone(); data = json.loads(data); reqs = data.get('requests', [])
        runs_out[rid] = {'status': st, 'reason': data.get('reason'), 'messages': (data.get('segment') or {}).get('messages', 1), 'turns': data['turns'], 'calls': data['calls'],
                         'tokens_used': data.get('tokens_used'), 'token_breakdown': data.get('token_breakdown'), 'tokens_unknown_requests': data.get('tokens_unknown_requests', 0),
                         'requests': len(reqs), 'http_status': sorted({q.get('status') for q in reqs}), 'retries': sum(q.get('retries') or 0 for q in reqs),
                         'model_ms_total': round(sum(q.get('ms') or 0 for q in reqs)), 'budget_overshoot': data.get('budget_overshoot'),
                         'tools': {n: k for n, k in c.execute('SELECT name, count(*) FROM actions WHERE run_id=? GROUP BY name', (rid,))},
                         'skill_loads': [e.get('target') for (a,) in c.execute("SELECT data FROM events WHERE run_id=? AND kind='tool'", (rid,)) if (e := json.loads(a))['name'] == 'skill_load']}
    apk = ws/'out'/'app.apk'
    with tarfile.open(out/'source.tar.gz', 'w:gz') as tf:
        for p in sorted(ws.rglob('*')):
            if p.is_file() and 'out' not in p.relative_to(ws).parts[:1]: tf.add(p, p.relative_to(ws).as_posix())
    if apk.is_file(): shutil.copy(apk, out/'app.apk')
    acc = None
    if apk.is_file():
        r = subprocess.run([sys.executable, str(EVAL/'acceptance.py'), serial, str(apk), str(out/'acceptance')], capture_output=True, text=True, timeout=1800)
        (out/'acceptance.log').write_text(r.stdout + r.stderr); acc = json.loads((out/'acceptance'/'result.json').read_text()) if (out/'acceptance'/'result.json').is_file() else None
    summary = {'source_type': 'LIVE_API', 'workspace': str(ws), 'device': serial, 'wall_seconds': round(time.time() - t0), 'token_cap': cap, 'tokens_all_runs': tokens_all(),
               'segments': segments, 'decisions': decisions, 'runs': runs_out, 'apk_sha256': __import__('hashlib').sha256(apk.read_bytes()).hexdigest() if apk.is_file() else None,
               'acceptance': {k: acc[k] for k in ('passed', 'total', 'all_passed', 'criteria')} if acc else 'not run: no out/app.apk was produced',
               'frozen': {p.name: __import__('hashlib').sha256(p.read_bytes()).hexdigest() for p in (EVAL/'TASK.md', EVAL/'acceptance.py')}}
    (out/'summary.json').write_text(json.dumps(summary, indent=1)); print(json.dumps({k: summary[k] for k in ('tokens_all_runs', 'apk_sha256', 'acceptance')}, indent=1)[:3000])

if __name__ == '__main__': main(*sys.argv[1:5])
