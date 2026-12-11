"""Build readiness through the existing harness (ADR-0012; prerequisites of plan P6.5 / G6). PRE-EXISTING PROJECT, NOT
AUTONOMOUS GENERATION: the tool calls come from the operator-gated SCRIPTED fixture model; everything they reach is real
(Service, kernel, journal, sandboxed run_command, operator verifier, protected paths, device grant with install,
device_* tools, explorer, PRD). Independent verification afterwards: the fixture's ground truth and its own effect log.

Steps: copy the known-good project (tests/fixtures/android/notes) into a fresh workspace -> lint (javac -Xlint:all
-Werror) and build (SDK build tools, JDK 17) inside the bubblewrap sandbox, SDK/JDK read-only, no network -> install the
APK (package checked) -> launch -> screenshot + hierarchy -> autonomous audit -> operator verifier rebuild.
Usage: AGENT_HARNESS_FIXTURE_PROVIDER=1 PYTHONPATH=src .venv/bin/python benchmarks/build_readiness.py <serial> > out.json"""
import asyncio, hashlib, json, os, re, shutil, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from audit_eval import GT, ALLOW, PKG, adb, app_log, reset, score_explorer, score_effects
from agent_harness.ide import Service
from agent_harness.device import SDK

SERIAL = sys.argv[1]
JDK = Path(os.environ.get('JAVA_HOME') or Path.home()/'.local'/'jdk-17')
ENV = ['env', f'ANDROID_HOME={SDK}', f'JAVA_HOME={JDK}']
FIXTURE = Path(__file__).parent.parent/'tests'/'fixtures'/'android'/'notes'

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

async def main():
    work = Path(tempfile.mkdtemp(prefix='build-ready-')); ws = work/'ws'; ws.mkdir()
    shutil.copytree(FIXTURE, ws/'app')
    turns = [{'calls': [{'id': 'lint', 'name': 'run_command', 'arguments': {'argv': ENV+['LINT=1', 'sh', 'app/build.sh', 'out/lint'], 'timeout': 120}}]},
             {'calls': [{'id': 'build', 'name': 'run_command', 'arguments': {'argv': ENV+['sh', 'app/build.sh', 'out'], 'timeout': 120}}]},
             {'calls': [{'id': 'install', 'name': 'device_install', 'arguments': {'path': 'out/notes.apk'}}]},
             {'calls': [{'id': 'launch', 'name': 'device_launch', 'arguments': {'restart': True}}]},
             {'calls': [{'id': 'screen', 'name': 'device_screen', 'arguments': {'screenshot': True}}]},
             {'calls': [{'id': 'audit', 'name': 'device_audit', 'arguments': {'max_steps': 220, 'max_seconds': 1200}}]},
             {'text': 'Built, installed, launched and audited; see the verifier result.'}]
    script = work/'turns.json'; script.write_text(json.dumps(turns))
    events = []
    svc = Service(ws, work/'state', events.append)
    reset(SERIAL); adb_uninstall = os.system(f'{SDK}/platform-tools/adb -s {SERIAL} uninstall {PKG} >/dev/null 2>&1')
    t0 = time.monotonic()
    try:
        await svc.handle({'id': 1, 'op': 'start', 'provider': 'fixture', 'model': str(script), 'mode': 'execute', 'execution': 'sandbox', 'confirm_execution': True,
                          'sandbox_read': [str(SDK), str(JDK)], 'device': {'serial': SERIAL, 'package': PKG, 'allow': ALLOW, 'install': True},
                          'task': 'Build the notes app, check it statically, install it, launch it and audit its behaviour.',
                          'verify': ENV+['sh', 'app/build.sh', 'out/verify'], 'protect': ['app/ground_truth.json'], 'max_turns': 10, 'max_seconds': 1800})
        reply = next(e for e in events if e.get('id') == 1)
        if not reply['ok']: raise SystemExit(f'start refused: {reply["error"]}')
        await asyncio.gather(svc.active, return_exceptions=True)
        rid = reply['run_id']; status, data = svc.state.load(rid); acts = svc.state.actions(rid)
        audit_row = svc.state.db.execute('SELECT id FROM audits ORDER BY created DESC').fetchone()
        prd = None
        if audit_row:
            from agent_harness.prd import generate
            prd = generate(svc.state.db, audit_row[0], 'Notes (redesign)')
        screen = next((a for a in acts if a['name'] == 'device_screen'), {})
        shot = screen.get('artifact'); png = svc.state.artifacts.get(shot)[0] if shot else None  # integrity-checked bytes
        if png: (work/'screen.png').write_bytes(png)
        hist = [h for h in data['history'] if h.get('role') == 'tool']
        out = {'serial': SERIAL, 'date': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'wall_s': round(time.monotonic()-t0, 1), 'workdir': str(work),
               'model': 'SCRIPTED fixture provider (mock): not autonomous generation', 'run_status': status, 'reason': data.get('reason'),
               'policy': data.get('policy'), 'protect': data.get('protect'), 'baseline': data.get('baseline'),
               'verification': {k: (data.get('verification') or {}).get(k) for k in ('ok', 'code', 'counts', 'text')},
               'actions': [{k: a[k] for k in ('name', 'effect', 'status', 'ok', 'code')} | ({'observation': a['observation']} if a.get('observation') else {}) for a in acts],
               'tool_results': [{'call': h['tool'], 'ok': h['ok'], 'code': h.get('code'), 'text': h['text'][:500]} for h in hist],
               'apk_sha256': sha(ws/'out'/'notes.apk') if (ws/'out'/'notes.apk').is_file() else None,
               'toolchain_sha256': {str(p.relative_to(SDK)): sha(p) for p in (SDK/'build-tools'/'35.0.0'/'aapt2', SDK/'build-tools'/'35.0.0'/'lib'/'d8.jar', SDK/'platforms'/'android-35'/'android.jar') if p.is_file()}
                                   | {'jdk/bin/javac': sha(JDK/'bin'/'javac')},
               'screenshot_artifact': shot, 'screenshot_bytes': len(png or b''), 'uninstalled_before': adb_uninstall == 0,
               'independent': {}}
        log = app_log(adb(SERIAL, "logcat", "-d", "-s", "FixtureGT"))
        out['independent']['app_log'] = log
        if audit_row and prd:
            out['independent']['ground_truth'] = score_explorer(work/'state'/f'{svc.workspace_id}.sqlite3', audit_row[0], prd['markdown']) | {'app_effects': score_effects(log, prd['markdown'])}
            out['prd_problems'] = prd['problems']; (work/'PRD.md').write_text(prd['markdown'])
        print(json.dumps(out, indent=1, ensure_ascii=False))
    finally: await svc.close()

asyncio.run(main())
