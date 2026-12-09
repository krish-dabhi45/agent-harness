"""Real VS Code extension-host run (LSP-VSCODE). Launches the installed `code` (headless under xvfb-run when there is no
display) with this extension in development mode and host/suite.js as the test entry, in a fresh user-data directory,
then checks the code_intel result the real Python service stored for the agent run.
Usage: PYTHONPATH=src python ide/vscode/host/run_host.py [out.json]"""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from agent_harness.state import State

HERE = Path(__file__).resolve().parent
FILES = {'lib.ts': 'export function greet(name: string): string { return "hi " + name }\n',
         'app.ts': "import { greet } from './lib'\nconst s = '😀😀'; greet(s)\n",   # greet at code point 17, UTF-16 unit 19
         'bad.ts': 'const n: number = "not a number"\n', 'tsconfig.json': '{"compilerOptions": {"strict": true}}\n'}
SCRIPT = [{'calls': [{'id': 'c1', 'name': 'code_intel', 'arguments': {'action': 'definition', 'path': 'app.ts', 'line': 2, 'character': 17}}]},
          {'text': 'done (scripted MOCK model)'}]

def main():
    code = shutil.which('code') or sys.exit('VS Code `code` CLI not found')
    with tempfile.TemporaryDirectory(prefix='vscode-host-') as tmp:
        tmp = Path(tmp); ws = tmp/'ws'; ws.mkdir()
        for k, v in FILES.items(): (ws/k).write_text(v)
        (tmp/'fixture.json').write_text(json.dumps(SCRIPT))
        user = tmp/'user'/'User'; user.mkdir(parents=True)
        (user/'settings.json').write_text(json.dumps({'security.workspace.trust.enabled': False, 'update.mode': 'none', 'telemetry.telemetryLevel': 'off', 'extensions.autoUpdate': False}))
        # A terminal inside VS Code inherits variables that would hand the CLI to the running window or run it as Node.
        env = {k: v for k, v in os.environ.items() if not k.startswith(('VSCODE_', 'ELECTRON_'))}
        env |= {'HOST_RESULT': str(tmp/'result.json'), 'HOST_TMP': str(tmp), 'FIXTURE': str(tmp/'fixture.json'), 'PYTHON': sys.executable,
                'PYTHONPATH': str(HERE.parents[2]/'src'), 'AGENT_HARNESS_LOCK_DIR': str(tmp/'locks')}
        argv = [code, '--user-data-dir', str(tmp/'user'), '--extensions-dir', str(tmp/'ext'), '--disable-extensions', '--disable-workspace-trust',
                '--skip-welcome', '--skip-release-notes', f'--extensionDevelopmentPath={HERE.parent}', f'--extensionTestsPath={HERE/"suite.js"}', '--wait', str(ws)]
        if not env.get('DISPLAY') or os.environ.get('HOST_XVFB', '1') == '1': argv = ['xvfb-run', '-a', *argv]   # never pop a window on the user's desktop
        p = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=300)
        result = json.loads((tmp/'result.json').read_text()) if (tmp/'result.json').exists() else {'ok': False, 'error': 'no result', 'stderr': p.stderr[-3000:]}
        result['exit_code'] = p.returncode
        run = result.get('checks', {}).get('agent_run')
        if run:
            sqlite = next(p for p in Path(run['state_dir']).glob('*.sqlite3') if not p.name.endswith('-index.sqlite3'))
            history = State(sqlite).load(run['run_id'])[1]['history']
            tool = next((json.loads(h['text']) for h in history if h.get('role') == 'tool'), {})
            run['code_intel_result'] = tool
            if tool.get('source') != 'vscode' or tool['results'] != [{'path': 'lib.ts', 'line': 1, 'character': 17}]: result['ok'] = False; result['error'] = 'code_intel did not use the VS Code providers'
            del run['state_dir']
    out = json.dumps(result, indent=1, ensure_ascii=False); print(out)
    if len(sys.argv) > 1: Path(sys.argv[1]).write_text(out+'\n')
    sys.exit(0 if result.get('ok') and p.returncode == 0 else 1)

if __name__ == '__main__': main()
