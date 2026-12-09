"""Real public-registry provisioning (operator evidence run, network required): takes entries produced by
`lock-pypi` / `lock-npm` (signatures verified), marks them approved, and provisions + runs each through the
CapabilityResolver with the sandbox backend (downloads on the host from the approved origins; installs offline in
bubblewrap with scripts disabled). Usage: PYTHONPATH=src python benchmarks/registry_provision.py <evidence dir>"""
import asyncio, json, os, sys, tempfile, time
from pathlib import Path
from agent_harness.capabilities import CapabilityResolver
from agent_harness.execution import Executor

CASES = {'pypi': ('lock-pypi-sampleproject.json', 'demo.sample', ['x'], 'Call your main application code here'),
         'npm': ('lock-npm-semver.json', 'semver.check', ['1.2.3'], '1.2.3')}

async def main(evidence):
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp); ws = tmp/'ws'; ws.mkdir(); cache = tmp/'cache'
        tools, caps, origins = {}, {}, set()
        for eco, (lock, cap, argv, expect) in CASES.items():
            entry = json.loads((Path(evidence)/lock).read_text())
            entry |= {'approved': True, 'smoke': {'argv': argv, 'exit': 0, 'output': expect}}   # operator review done
            origins |= {entry.pop('origin')} | ({'https://files.pythonhosted.org'} if eco == 'pypi' else set())
            tools[eco] = entry; caps[cap] = [eco]
        catalog = tmp/'capabilities.json'
        catalog.write_text(json.dumps({'version': 2, 'policy': {'online': True, 'origins': sorted(origins)}, 'capabilities': caps, 'tools': tools})); os.chmod(catalog, 0o600)
        executor = Executor(ws, 'sandbox'); probe = await executor.probe()
        if not probe.get('verified_isolation'): sys.exit(f'sandbox not verified: {probe}')
        for eco, (_, cap, argv, expect) in CASES.items():
            for attempt in ('first (download + install)', 'second (verified cache)'):
                t0 = time.perf_counter(); r = await CapabilityResolver(catalog, cache, ws, executor).run(cap, argv)
                out.setdefault(eco, []).append({'attempt': attempt, 'ok': r.ok and expect in r.text, 'ms': round((time.perf_counter()-t0)*1000), 'output': r.text[:400]})
    print(json.dumps(out, indent=1)); (Path(evidence)/'provision-sandbox.json').write_text(json.dumps(out, indent=1)+'\n')
    return all(x['ok'] for v in out.values() for x in v)

if __name__ == '__main__': sys.exit(0 if asyncio.run(main(sys.argv[1])) else 1)
