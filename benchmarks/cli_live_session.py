"""ADR-0015 LIVE_API evidence: the interactive CLI driven through a real pseudo-terminal against the configured model.
Ten scenarios: request, follow-up continuity, model-driven coding fix, approval (approve), approval (deny), cancel with
cleanup, exit/relaunch/resume, usage/diff/artifacts, image attachment, PRD attachment. Every effect is checked here,
outside the model (file contents, an independent test run, process table, state database).
Credentials come from the environment (OPENAI_API_KEY, OPENAI_BASE_URL); nothing secret is written.
Usage: PYTHONPATH=src .venv/bin/python benchmarks/cli_live_session.py OUT_DIR @PROFILE"""
import json, os, re, sqlite3, struct, subprocess, sys, tempfile, time, zlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_interactive_cli import Term, ANSI

ROOT = Path(__file__).resolve().parents[1]

def png(path, rgb, size=64):
    """Solid-colour PNG, standard library only."""
    raw = b''.join(b'\x00' + bytes(rgb) * size for _ in range(size))
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))

def main(out, profile):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='cli-live-')); ws, state = tmp/'ws', tmp/'state'; ws.mkdir()
    (ws/'calc.py').write_text('def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n')
    (ws/'test_calc.py').write_text('import unittest\nfrom calc import add, mul\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n    def test_mul(self):\n        self.assertEqual(mul(2, 3), 6)\n\n\nif __name__ == "__main__":\n    unittest.main()\n')
    (ws/'PRD.md').write_text('# Shelf\n\nShelf is a pantry tracker. Requirement R1: each item has a name, a quantity and an expiry date. '
                             'Requirement R2: items are listed by expiry date, soonest first.\n')
    png(ws/'swatch.png', (220, 30, 30))
    env = {**os.environ, 'PYTHONPATH': str(ROOT/'src'), 'TERM': 'xterm', 'AGENT_HARNESS_LOCK_DIR': str(tmp/'locks')}
    argv = [sys.executable, '-m', 'agent_harness.cli', profile, '--workspace', str(ws), '--state-dir', str(state), '--execution', 'sandbox',
            '--approve-tool', 'write_file', '--approve-tool', 'edit_file', '--approve-tool', 'apply_patch', '--approve-tool', 'run_command']
    log = open(out/'transcript.raw.txt', 'w', encoding='utf-8'); checks = {}; decisions = []
    def converse(t, text, decide, timeout=600):
        """Send a message; answer approval prompts with decide(tool, prompt_text) until the prompt returns."""
        t.line(text); end = time.time() + timeout
        while True:
            m = t.expect(r'(allow (\w+)\? \[y\]es[^\n]*: )|(you› )', timeout=max(1, end - time.time()))
            if m.group(3): return
            ans = decide(m.group(2)); decisions.append({'message': text[:60], 'tool': m.group(2), 'answer': ans}); t.line(ans)
    approve_all = lambda tool: 'y'
    t = Term(argv, env, ws, log); t0 = time.time()
    t.expect(r'you› ', 60)
    rid = None
    # 1 + 2: request and follow-up that depends on it
    converse(t, 'Remember two facts: my favourite colour is teal, and my project codename is BLUEFIN-7. Reply with one short sentence.', approve_all)
    rid = re.search(r'\[conversation ([0-9a-f]{32})\]', t.buf).group(1)
    mark = len(t.buf); converse(t, 'What is my project codename? Reply with only the codename.', approve_all)
    checks['follow_up_recalls_codename'] = 'BLUEFIN-7' in t.buf[mark:]
    # 3 + 4: model-driven coding task with approval of each consequential call
    converse(t, 'calc.py has a bug that makes test_calc.py fail. Find and fix it with the file tools, then run '
                '["python3", "-m", "unittest", "-q", "test_calc"] with run_command to confirm. Keep the change minimal.', approve_all, 900)
    r = subprocess.run([sys.executable, '-m', 'unittest', '-q', 'test_calc'], cwd=ws, capture_output=True, text=True)
    checks['coding_fix_independent_tests_pass'] = r.returncode == 0
    checks['coding_fix_content'] = 'return a + b' in (ws/'calc.py').read_text()
    checks['approvals_requested_for_coding'] = sum(1 for d in decisions if d['answer'] == 'y')
    # 5: deny -> no effect
    converse(t, 'Create a file named notes.txt containing the single line hello. Use write_file.', lambda tool: 'n')
    checks['denied_write_has_no_effect'] = not (ws/'notes.txt').exists()
    checks['deny_prompted'] = any(d['answer'] == 'n' for d in decisions)
    # 6: cancel an active task; the sandboxed process must be gone
    t.line('Use run_command to run ["sleep", "45"] and tell me when it finishes.')
    end = time.time() + 300; running = False
    while time.time() < end and not running:
        t._read(0.25); tail = t.buf[t.pos:]
        if (m := re.search(r'allow (\w+)\? [^\n]*: $', tail)):
            t.pos = len(t.buf); decisions.append({'message': 'sleep', 'tool': m.group(1), 'answer': 'y'}); t.line('y')
        elif 'you› ' in tail: break  # finished without starting the command
        running = subprocess.run(['pgrep', '-f', 'sleep 45'], capture_output=True).returncode == 0
    checks['cancel_target_was_running'] = running
    if running:
        t.send('\x03'); t.expect(r'\[(cancelled|recovery_required)[^\]]*\]', 120); t.expect(r'you› ', 60); time.sleep(1)
        checks['cancel_no_process_left'] = subprocess.run(['pgrep', '-f', 'sleep 45'], capture_output=True).returncode == 1
    # 9: usage, diff, artifacts
    for cmd, pat in (('/usage', r'per-message limits'), ('/diff', r'b/calc\.py'), ('/artifacts', r'state directory'), ('/context', r'compactions')):
        t.line(cmd); t.expect(pat, 30); t.expect(r'you› ', 30)
    checks['diff_shows_calc_fix'] = '+    return a + b' in t.buf
    t.line('/exit'); checks['exit_code'] = t.wait(60)
    # 8: relaunch and resume
    t = Term(argv, env, ws, log); t.expect(r'you› ', 60)
    t.line('/resume'); t.expect(rf'\[resumed conversation {rid}', 30); t.expect(r'you› ', 30)
    mark = len(t.buf); converse(t, 'After the restart: what is my favourite colour? Reply with one word.', approve_all)
    checks['resume_recalls_colour'] = 'teal' in t.buf[mark:].lower()
    # 10: image and PRD attachments used in a live task
    t.line('/attach swatch.png'); t.expect(r'image attached', 30); t.expect(r'you› ', 30)
    mark = len(t.buf); converse(t, 'What colour is the attached image? Reply with one word.', approve_all)
    checks['image_attachment_colour'] = 'red' in t.buf[mark:].lower()
    t.line('/attach PRD.md'); t.expect(r'text file attached', 30); t.expect(r'you› ', 30)
    mark = len(t.buf); converse(t, 'From the attached PRD only: how must items be ordered? One sentence.', approve_all)
    checks['prd_attachment_used'] = bool(re.search(r'expir', t.buf[mark:], re.I))
    t.send('\x04'); checks['exit_code_2'] = t.wait(60); log.close()
    # Usage from the state database (provider-reported numbers only).
    db = sqlite3.connect(next(state.glob('*[0-9a-f].sqlite3')))
    status, data = db.execute('SELECT status,data FROM runs WHERE id=?', (rid,)).fetchone(); data = json.loads(data)
    reqs = data.get('requests', [])
    summary = {'source_type': 'LIVE_API', 'endpoint': data.get('endpoint'), 'model': data.get('model'), 'run_id': rid, 'final_status': status,
               'messages': data.get('segment', {}).get('messages'), 'model_turns': data['turns'], 'tool_calls': data['calls'],
               'tokens_used': data.get('tokens_used'), 'token_breakdown': data.get('token_breakdown'), 'tokens_unknown_requests': data.get('tokens_unknown_requests', 0),
               'requests': len(reqs), 'http_status': sorted({q.get('status') for q in reqs}), 'retries': sum(q.get('retries') or 0 for q in reqs),
               'estimate_ratio_first': [round(q['input']/q['chars_estimate'], 3) for q in reqs[:1] if q.get('input') and q.get('chars_estimate')],
               'wall_seconds': round(time.time() - t0, 1), 'decisions': decisions, 'checks': checks,
               'all_checks_passed': all(v is True or (isinstance(v, int) and not isinstance(v, bool) and k.startswith('approvals') and v > 0) or (k.startswith('exit_code') and v == 0) for k, v in checks.items())}
    (out/'transcript.txt').write_text(ANSI.sub('', (out/'transcript.raw.txt').read_text(encoding='utf-8')), encoding='utf-8'); (out/'transcript.raw.txt').unlink()
    (out/'summary.json').write_text(json.dumps(summary, indent=1) + '\n')
    print(json.dumps(summary, indent=1)); return 0 if summary['all_checks_passed'] else 1

if __name__ == '__main__': sys.exit(main(*sys.argv[1:3]))
