"""Drive the interactive CLI with a fixed script of operator inputs (pty), mirroring the session to this terminal
(AGENT_HARNESS_MIRROR=1). The harness and its model do the work; this only types the operator's lines, answers approval
prompts per the script's policy, and records the transcript, run summaries and PRD artifacts afterwards.
Script JSON: {"approve": [tool, ...], "steps": ["/command ...", {"say": "message"}, ...]}
Usage: PYTHONPATH=src .venv/bin/python benchmarks/cli_script.py OUT_DIR SCRIPT.json -- <agent-harness arguments>"""
import json, os, re, shutil, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_interactive_cli import Term, ANSI

def main(out, script, cli):
    out = Path(out).resolve(); out.mkdir(parents=True, exist_ok=True); sc = json.loads(Path(script).read_text())
    shutil.copy(script, out/'script.json')
    a = {k: cli[i+1] for i, k in enumerate(cli) if k in ('--workspace', '--state-dir')}
    log = open(out/'transcript.raw.txt', 'w', encoding='utf-8'); decisions, results = [], []
    t = Term([sys.executable, '-m', 'agent_harness.cli', *cli], {**os.environ, 'TERM': 'xterm', 'COLUMNS': '200'}, a['--workspace'], log)
    t.expect(r'you› ', 120); t0 = time.time()
    for step in sc['steps']:
        if isinstance(step, str):  # a slash command: wait for the prompt again
            t.line(step); t.expect(r'you› ', 120); continue
        t.line(step['say']); said, sent, used, fails = step['say'], 0, 0, 0
        while True:  # one message and its follow-ups
            m = t.expect(r'(allow (\w+)\? \[y\]es[^\n]*: )|(\n\[([^\]\n]+)\]  tokens: this message ([\d,]+) · conversation ([\d,]+))|(\nerror: [^\n]*)', timeout=step.get('timeout', 7200))
            if m.group(1):
                ans = 'y' if m.group(2) in sc.get('approve', []) else 'n'; decisions.append({'tool': m.group(2), 'answer': ans}); t.line(ans); continue
            line = (m.group(4) or m.group(7) or '').strip()
            results.append({'say': said[:120], 'line': line[:300], 'message_tokens': int((m.group(5) or '0').replace(',', ''))}); used += results[-1]['message_tokens']
            t.expect(r'you› ', 300)
            # optional operator follow-up after a per-message budget/turn stop or a transient provider failure (never after done)
            if step.get('continue') and re.match(r'(budget_exhausted|incomplete|paused|timeout|failed: provider error: (server|rate|timeout|connection))', line) \
               and sent < step.get('max_continues', 0) and used < step.get('token_cap', 0):
                if re.match(r'failed: provider error', line):  # provider throttling/outage: back off instead of re-asking at once
                    fails = fails + 1; time.sleep(min(600, 60 * 2 ** (fails - 1)))
                else: fails = 0
                said = step['continue']; sent += 1; t.line(said); continue
            break
        (out/'results.json').write_text(json.dumps({'results': results, 'decisions': decisions}, indent=1))
    t.line('/exit'); t.wait(300); log.close()
    (out/'transcript.txt').write_text(ANSI.sub('', (out/'transcript.raw.txt').read_text(encoding='utf-8')), encoding='utf-8')
    db_path = next(Path(a['--state-dir']).expanduser().glob('*[0-9a-f].sqlite3')); db = sqlite3.connect(db_path); arts = db_path.with_name(db_path.stem+'-artifacts')
    runs = {}
    for rid, st, data in db.execute('SELECT id,status,data FROM runs ORDER BY updated'):
        d = json.loads(data); reqs = d.get('requests', [])
        prds = [r[0] for r in db.execute("SELECT r.sha256 FROM run_artifacts r JOIN artifacts a USING(sha256) WHERE r.run_id=? AND a.mime='text/markdown' ORDER BY a.ts", (rid,))]
        for i, sha in enumerate(prds): shutil.copy(arts/sha[:2]/sha, out/f'PRD-{rid[:8]}-{i}.md')
        runs[rid] = {'status': st, 'reason': d.get('reason'), 'task': d['task'][:200], 'turns': d['turns'], 'calls': d['calls'], 'tokens_used': d.get('tokens_used'),
                     'token_breakdown': d.get('token_breakdown'), 'requests': len(reqs), 'http_status': sorted({q.get('status') for q in reqs}),
                     'tools': dict(db.execute('SELECT name, count(*) FROM actions WHERE run_id=? GROUP BY name', (rid,)).fetchall()), 'prd_artifacts': prds}
    summary = {'source_type': 'LIVE_API', 'wall_seconds': round(time.time()-t0), 'results': results, 'decisions': decisions, 'runs': runs,
               'tokens_all_runs': sum(r['tokens_used'] or 0 for r in runs.values())}
    (out/'summary.json').write_text(json.dumps(summary, indent=1)); print(json.dumps({k: summary[k] for k in ('results', 'tokens_all_runs')}, indent=1))

if __name__ == '__main__':
    i = sys.argv.index('--'); main(sys.argv[1], sys.argv[2], sys.argv[i+1:])
