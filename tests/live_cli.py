"""Drive the interactive CLI with a fixed script of operator inputs (pty), mirroring the session to this terminal
(AGENT_HARNESS_MIRROR=1). The harness and its model do the work; this only types the operator's lines, answers approval
prompts per the script's policy, and records the transcript, run summaries and PRD artifacts afterwards.
Script JSON: {"approve": [tool, ...], "steps": ["/command ...", {"say": "message"}, ...]}
A "say" step may carry "accept": {"argv": [...], "result": "path/result.json", "max_repairs": N}. ADR-0016 §11: when the
model stops, that protected check runs here on the host ({n} in argv/result is the round number). If it does not classify
the task as all_mandatory_verified, the failing criterion ids and their messages (never the check's source or expected
data beyond what the task states) go back into the same conversation as a repair request, at most N times.
Usage: PYTHONPATH=src .venv/bin/python tests/live_cli.py OUT_DIR SCRIPT.json -- <agent-harness arguments>"""
import json, os, re, shutil, sqlite3, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_cli import Term, ANSI

def main(out, script, cli):
    out = Path(out).resolve(); out.mkdir(parents=True, exist_ok=True); sc = json.loads(Path(script).read_text())
    shutil.copy(script, out/'script.json')
    a = {k: cli[i+1] for i, k in enumerate(cli) if k in ('--workspace', '--state-dir')}
    log = open(out/'transcript.raw.txt', 'w', encoding='utf-8'); decisions, results, accepted = [], [], []
    t = Term([sys.executable, '-m', 'agent_harness.cli', *cli], {**os.environ, 'TERM': 'xterm', 'COLUMNS': '200'}, a['--workspace'], log)
    t.expect(r'you› ', 120); t0 = time.time()
    for step in sc['steps']:
        if isinstance(step, str):  # a slash command: wait for the prompt again
            t.line(step); t.expect(r'you› ', 120); continue
        t.line(step['say']); said, sent, used = step['say'], 0, 0
        while True:  # one message and its follow-ups
            m = t.expect(r'(allow (\w+)\? \[y\]es[^\n]*: )|(\n\[([^\]\n]+)\]  tokens: this message ([\d,]+) · conversation ([\d,]+))|(\nerror: [^\n]*)', timeout=step.get('timeout', 7200))
            if m.group(1):
                ans = 'y' if m.group(2) in sc.get('approve', []) else 'n'; decisions.append({'tool': m.group(2), 'answer': ans}); t.line(ans); continue
            line = (m.group(4) or m.group(7) or '').strip()
            results.append({'say': said[:120], 'line': line[:300], 'message_tokens': int((m.group(5) or '0').replace(',', ''))}); used += results[-1]['message_tokens']
            t.expect(r'you› ', 300)
            # optional operator follow-up after a per-message budget/turn stop (never after done). Provider failures are not
            # re-asked: the kernel's retry policy already spent its attempts (ADR-0016), and a second loop would multiply them.
            if step.get('continue') and re.match(r'(budget_exhausted|incomplete|paused(?!: CONTEXT_BUDGET)|timeout)', line) \
               and sent < step.get('max_continues', 0) and used < step.get('token_cap', 0):
                said = step['continue']; sent += 1; t.line(said); continue
            acc = step.get('accept')
            if acc and line.startswith(('model finished', 'done')):  # only after the model itself finished; provider or budget stops are not repaired by the model
                n = len(accepted) + 1; argv = [x.replace('{n}', str(n)) for x in acc['argv']]
                r = subprocess.run(argv, capture_output=True, text=True, timeout=acc.get('timeout', 3600))
                (out/f'acceptance-{n}.log').write_text(r.stdout + r.stderr)
                res = json.loads(Path(acc['result'].replace('{n}', str(n))).read_text()) if Path(acc['result'].replace('{n}', str(n))).is_file() else None
                cls = (res or {}).get('classification') or ('all_mandatory_verified' if (res or {}).get('all_passed') and not (res or {}).get('not_checked') else 'failed')
                failing = {k: v.get('error', '') for k, v in ((res or {}).get('criteria') or {}).items() if not v.get('ok')}
                accepted.append({'round': n, 'classification': cls if res else 'no result', 'failing': failing, 'exit': r.returncode})
                (out/'acceptance.json').write_text(json.dumps(accepted, indent=1))
                if res and cls not in ('all_mandatory_verified', 'environment_blocked') and len(accepted) <= acc.get('max_repairs', 0):  # a locked device is the operator's, not the model's
                    # Sanitized: criterion id and the assertion message only (they restate task requirements); internal errors are named, not shown.
                    msg = '; '.join(f"{k}: {e.split(': ', 1)[1] if e.startswith('AssertionError: ') else 'the check could not complete on this screen (' + e.split(':', 1)[0] + ')'}" for k, e in failing.items())
                    said = (f'Independent acceptance on the device (round {n}) failed: {msg[:3000]}. Fix each one in the source, rebuild, reinstall, '
                            'check the affected screens on the device, update VERIFY.md, then report.'); t.line(said); continue
            break
    t.line('/exit'); t.wait(300); log.close()
    (out/'transcript.txt').write_text(ANSI.sub('', (out/'transcript.raw.txt').read_text(encoding='utf-8')), encoding='utf-8'); (out/'transcript.raw.txt').unlink()
    db_path = next(Path(a['--state-dir']).expanduser().glob('*[0-9a-f].sqlite3')); db = sqlite3.connect(db_path); arts = db_path.with_name(db_path.stem+'-artifacts')
    runs = {}
    for rid, st, data in db.execute('SELECT id,status,data FROM runs ORDER BY updated'):
        d = json.loads(data); reqs = d.get('requests', [])
        prds = [r[0] for r in db.execute("SELECT r.sha256 FROM run_artifacts r JOIN artifacts a USING(sha256) WHERE r.run_id=? AND a.mime='text/markdown' ORDER BY a.ts", (rid,))]
        for i, sha in enumerate(prds): shutil.copy(arts/sha[:2]/sha, out/f'PRD-{rid[:8]}-{i}.md')
        runs[rid] = {'status': st, 'reason': d.get('reason'), 'task': d['task'][:200], 'turns': d['turns'], 'calls': d['calls'], 'tokens_used': d.get('tokens_used'),
                     'token_breakdown': d.get('token_breakdown'), 'tokens_unknown': (d.get('tokens_unknown_requests') or 0) + (d.get('tokens_unknown_turns') or 0), 'requests': len(reqs), 'http_status': sorted({q.get('status') for q in reqs}),
                     'tools': dict(db.execute('SELECT name, count(*) FROM actions WHERE run_id=? GROUP BY name', (rid,)).fetchall()), 'prd_artifacts': prds}
    summary = {'source_type': 'LIVE_API', 'wall_seconds': round(time.time()-t0), 'results': results, 'decisions': decisions, 'runs': runs,
               # ADR-0016 §4: unknown usage stays unknown (None), never 0
               'tokens_all_runs': None if any(r['tokens_used'] is None or r['tokens_unknown'] for r in runs.values()) else sum(r['tokens_used'] for r in runs.values()),
               'tokens_known': sum(r['tokens_used'] or 0 for r in runs.values()), 'acceptance': accepted}
    (out/'summary.json').write_text(json.dumps(summary, indent=1)); print(json.dumps({k: summary[k] for k in ('results', 'tokens_all_runs', 'acceptance')}, indent=1))

if __name__ == '__main__':
    i = sys.argv.index('--'); main(sys.argv[1], sys.argv[2], sys.argv[i+1:])
