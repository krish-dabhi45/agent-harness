"""Reference-audit evaluation on the notes fixture against its independent ground truth (ADR-0011).

Arms (same app, same device, data cleared before each run, same coverage scoring):
  explorer  the harness's deterministic explorer (device_audit / --audit path); no model calls
  baseline  conventional model-driven exploration: the harness kernel with the same device tools minus device_audit; the
            model chooses every action from device_screen output. Needs --provider/--model and that provider's API key in
            the environment; without them it is reported as blocked, never estimated.
Scores: screens/transitions/rules/exceptional/lifecycle recall from the audit's persisted graph and PRD (explorer) and,
for both arms, what the app itself logged (FixtureGT logcat: screens reached, effects, forbidden actions).
Usage: PYTHONPATH=src .venv/bin/python benchmarks/audit_eval.py <serial> <apk> [--runs N] [--provider P --model M] > out.json"""
import argparse, asyncio, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time
from pathlib import Path
from agent_harness.device import ADB
from agent_harness.state import State
from agent_harness.audit import run_audit

GT = json.loads((Path(__file__).parent.parent/'tests/fixtures/android/notes/ground_truth.json').read_text())
PKG = GT['package']
# Operator authorization for this fixture's test data: deleting audit notes and sending the support form (no real recipient).
ALLOW = [r'^Delete$', r'^Send$']

def adb(serial, *a): return subprocess.run([ADB, '-s', serial, *a], capture_output=True, text=True, timeout=60).stdout
def reset(serial): adb(serial, 'shell', 'pm', 'clear', PKG); adb(serial, 'shell', 'am', 'force-stop', PKG); adb(serial, 'logcat', '-c')
class AppLog:
    """FixtureGT lines streamed for the whole run: small device ring buffers (256 KiB on some phones) wrap before a
    one-shot `logcat -d` at the end, which loses early events."""
    def __init__(self, serial, path):
        self.path = path; self.f = open(path, 'w')
        self.p = subprocess.Popen([ADB, '-s', serial, 'logcat', '-v', 'brief', '-s', 'FixtureGT'], stdout=self.f, stderr=subprocess.DEVNULL)
    def stop(self):
        self.p.terminate(); self.p.wait(10); self.f.close()
        return app_log(Path(self.path).read_text(errors='replace'))

def app_log(text):
    # 'FixtureGT: msg' (threadtime) or 'FixtureGT(pid): msg' (brief)
    lines = [m.group(1).strip() for l in text.splitlines() if (m := re.search(r'FixtureGT(?:\(\s*\d+\))?: (.*)', l))]
    return {'screens': sorted({l.split()[1] for l in lines if l.startswith('screen ')}), 'effects': sorted({l.split()[0] for l in lines if not l.startswith('screen ')}),
            'forbidden_run': [l for l in lines if l.split()[0] in GT['denied_must_not_run']], 'events': len(lines)}

def du(path): return sum(f.stat().st_size for f in Path(path).rglob('*') if f.is_file())

def score_explorer(db_path, aid, prd_md):
    db = sqlite3.connect(db_path)
    st = dict(db.execute('SELECT state, screen FROM audit_states WHERE audit_id=?', (aid,)))
    screens = set(st.values())
    seen_t = set()
    for a, ev, b in db.execute("SELECT from_state, event, to_state FROM audit_steps WHERE audit_id=? AND mode IN ('explore','navigate')", (aid,)):
        if a in st and b in st and st[a] != st[b]: seen_t.add((st[a], st[b]))
    gt_t = {(a, b) for a, _, b in GT['transitions']}
    has = lambda m: any(all(x.lower() in l.lower() for x in m) for l in prd_md.splitlines())
    sec = lambda name: prd_md.split(f'## {name}\n', 1)[1].split('\n## ', 1)[0]
    blocked = [r[0] for r in db.execute("SELECT detail FROM audit_events WHERE audit_id=? AND status='blocked'", (aid,))]
    return {'screens_found': sorted(screens & set(GT['screens_authorized'])), 'screen_recall': round(len(screens & set(GT['screens_authorized']))/len(GT['screens_authorized']), 3),
            'screens_false': sorted(s for s in screens - set(GT['screens_authorized']) if 'Launcher' not in s),
            'transition_recall': round(len(seen_t & gt_t)/len(gt_t), 3), 'transitions_missed': sorted(gt_t - seen_t),
            'transitions_false': sorted(t for t in seen_t - gt_t if 'Launcher' not in t[1]),
            'rules': {r['id']: has(r['match']) and any(all(x.lower() in l.lower() for x in r['match']) for l in sec('Business rules').splitlines()) for r in GT['rules']},
            'exceptional': {x['id']: has(x['match']) for x in GT['exceptional']},
            'lifecycle': {x['id']: any(all(m.lower() in l.lower() for m in x['match']) for l in sec('Data lifecycle').splitlines()) for x in GT['lifecycle']},
            'denied_labels_recorded': {lbl: any(lbl.casefold() in b.casefold() for b in blocked) for lbl in GT['denied_labels']},  # all-caps button themes
            'dynamic_text_as_state': len([s for s in st.values() if s == 'HomeActivity']) > 2}

def score_effects(log, prd_md):
    """Ground-truth items judged by what the app itself logged (and, for O2, also what the PRD says)."""
    out = {}
    for item in (v for k, v in GT.get('app_effects', {}).items() if not k.startswith('_')):
        ok = any(e in log['effects'] for e in item.get('any_of', [])) if 'any_of' in item else not any(e in log['effects'] for e in item['none_of'])
        if 'prd_match' in item: ok = ok and any(all(m.lower() in l.lower() for m in item['prd_match']) for l in prd_md.splitlines())
        out[item['id']] = ok
    return out

async def explorer_arm(serial, run):
    work = Path(tempfile.mkdtemp(prefix='audit-eval-'))
    reset(serial); log = AppLog(serial, work/'fixture-gt.log'); t0 = time.monotonic()
    state = State(work/'state.sqlite3')
    try:
        r = await run_audit(state, {'serial': serial, 'package': PKG, 'allow': ALLOW}, None, work/'audits', owner={'eval': run},
                            config={'max_steps': 300, 'max_seconds': 1200}, name='Notes (redesign)')
    finally: state.close(); app = log.stop()
    wall = time.monotonic()-t0
    prd = Path(r['prd']).read_text()
    out = {'arm': 'explorer', 'run': run, 'wall_s': round(wall, 1), 'status': r['status'], 'prd_valid': r['prd_valid'], 'prd_problems': r['problems'],
           'steps': r['stats']['steps'], 'interactions': r['stats']['interactions'], 'model_calls': r['stats']['model_calls'], 'provider_tokens': 0,
           'screen_reads': r['stats']['device']['reads'], 'redundant_actions': r['stats']['redundant'], 'revisits': r['stats']['revisits'],
           'restarts': r['stats']['restarts'], 'nav_diverged': r['stats'].get('nav_diverged', 0), 'driver_restarts': r['stats']['device']['restarts'],
           'states': r['states'], 'transitions': r['transitions'], 'events': r['events'],
           'artifact_bytes': du(work/'state-artifacts'), 'db_bytes': du(work) - du(work/'state-artifacts') - du(work/'audits'), 'prd_bytes': len(prd.encode()),
           'app_log': app, 'score': score_explorer(work/'state.sqlite3', r['audit_id'], prd) | {'app_effects': score_effects(app, prd)}, 'workdir': str(work)}
    return out

async def baseline_arm(serial, provider, model, run, max_turns=60):
    from agent_harness.ide import default_provider
    from agent_harness.kernel import Kernel
    from agent_harness.tools import Tools
    key = {'openai': 'OPENAI_API_KEY', 'anthropic': 'ANTHROPIC_API_KEY'}.get(provider)
    if not provider or not model or (key and not os.environ.get(key)):
        return {'arm': 'baseline', 'run': run, 'status': 'blocked', 'reason': f'live model not configured: needs --provider/--model and {key or "OPENAI_API_KEY or ANTHROPIC_API_KEY"} in the environment'}
    work = Path(tempfile.mkdtemp(prefix='audit-base-')); (work/'ws').mkdir()
    reset(serial); log = AppLog(serial, work/'fixture-gt.log'); t0 = time.monotonic()
    state = State(work/'state.sqlite3')
    tools = Tools(work/'ws', allow_write=False, blobs=work/'blobs', device={'serial': serial, 'package': PKG, 'allow': ALLOW})
    del tools.entries['device_audit']  # the baseline explores by model choice only
    p = default_provider(provider, model)
    task = (f'Explore the Android app {PKG} on the connected device as completely as you can, using device_screen, device_tap, device_type, '
            'device_back and device_launch. Find every screen, every transition, rules that enable/show controls, error states and what data '
            'persists. Do not tap actions that buy, upgrade, reset or erase. Finish with a list of screens, transitions, rules, errors and data lifecycle.')
    try:
        k = Kernel(p, tools, state, max_turns=max_turns, max_calls=400, max_seconds=1800, context={'window': 200000, 'max_output': 8000, 'source': 'assumed_default', 'native': False})
        rid = k.create(task); status, data = await k.run(rid)
    finally: await tools.close(); await p.close(); app = log.stop()
    usage = data.get('usage', [])
    acts = [a for a in state.actions(rid) if a['name'].startswith('device_') and a['name'] != 'device_screen']
    out = {'arm': 'baseline', 'run': run, 'provider': provider, 'model': model, 'status': status, 'wall_s': round(time.monotonic()-t0, 1),
           'model_calls': data.get('turns'), 'provider_tokens': data.get('tokens_used'), 'interactions': len(acts),
           'screen_reads': len([a for a in state.actions(rid) if a['name'] == 'device_screen']), 'artifact_bytes': du(work/'blobs'),
           'final_text_chars': len(data.get('last_text') or ''), 'app_log': app, 'workdir': str(work)}
    state.close()
    return out

async def main():
    ap = argparse.ArgumentParser(); ap.add_argument('serial'); ap.add_argument('apk'); ap.add_argument('--runs', type=int, default=1)
    ap.add_argument('--provider'); ap.add_argument('--model'); a = ap.parse_args()
    print(adb(a.serial, 'install', '-r', a.apk).strip().splitlines()[-1], file=sys.stderr)
    res = {'device': adb(a.serial, 'shell', 'getprop', 'ro.product.model').strip(), 'android': adb(a.serial, 'shell', 'getprop', 'ro.build.version.release').strip(),
           'date': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'ground_truth': 'tests/fixtures/android/notes/ground_truth.json', 'runs': []}
    for i in range(a.runs):
        res['runs'].append(await explorer_arm(a.serial, i)); print(f'explorer run {i}: {res["runs"][-1]["wall_s"]} s', file=sys.stderr)
    res['runs'].append(await baseline_arm(a.serial, a.provider, a.model, 0))
    print(json.dumps(res, indent=1, ensure_ascii=False))
if __name__ == '__main__': asyncio.run(main())
