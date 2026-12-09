"""Dependency provisioning benchmark (local artifacts, no internet).

Measures cold provisioning per mechanism and backend (stage times from the provisioning journal), warm capability
resolution (cache hit incl. manifest re-verification), cache reuse vs cold, storage per cache entry, and the scripted
image-crop task (MOCK model) with an independent Pillow check run by the system python3 outside the agent runtime.
Usage: PYTHONPATH=src python benchmarks/dependencies.py [EVIDENCE_DIR]"""
import asyncio, json, os, platform, shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
import dep_fixtures as F
from agent_harness.capabilities import CapabilityResolver
from agent_harness.execution import Executor
from agent_harness.kernel import Kernel
from agent_harness.providers import FixtureProvider
from agent_harness.state import State
from agent_harness.tools import Tools

WARM_N, REUSE_N = 50, 10
VALIDATOR = '/usr/bin/python3'
VALIDATE = ('import sys,json; from PIL import Image; im=Image.open(sys.argv[1]); w,h=im.size; rgb=im.convert("RGB"); '
            'print(json.dumps({"validator":"Pillow "+__import__("PIL").__version__,"size":[w,h],"format":im.format,"px":[list(rgb.getpixel((x,y))) for y in range(h) for x in range(w)]}))')
def pct(v, q): v = sorted(v); return round(v[int(q*(len(v)-1))], 3)
def ms(t0): return round((time.perf_counter()-t0)*1000, 1)
def du(p): return sum(f.stat().st_size for f in Path(p).rglob('*') if f.is_file() and not f.is_symlink())
def pixel(x, y): return (x*7 % 256, y*11 % 256, (x+y) % 256)

def catalog(d):
    art = d/'artifacts'; art.mkdir()
    whl = F.pngcrop_wheel(art)
    b = F.build_npm(art, 'fixture-b', '1.0.0', {'index.js': 'module.exports = s => s.toUpperCase()\n'})
    a = F.build_npm(art, 'fixture-a', '1.0.0', {'cli.js': '#!/usr/bin/env node\nconsole.log("fixture-a", require("fixture-b")(process.argv.slice(2).join(" ")))\n'},
                    bin={'fixture-a': 'cli.js'}, deps={'fixture-b': '^1.0.0'})
    tar = F.build_archive(art, 'hello-1.0.tar.gz', {'hello-1.0/bin/hello': ('#!/bin/sh\necho "hello native $*"\n', 0o755)})
    tools = {'pngcrop': F.wheel_tool('pngcrop', [whl], output='self-test ok'),
             'upper': {'install': 'npm', 'executable': 'fixture-a', 'package': {'ecosystem': 'npm', 'name': 'fixture-a', 'version': '1.0.0'},
                       'artifacts': [{'source': str(p), 'sha512': F.sha512(p)} for p in (b, a)], 'smoke': {'argv': ['smoke'], 'output': 'SMOKE'}},
             'hello': {'install': 'archive', 'executable': 'hello', 'package': {'ecosystem': 'archive', 'name': 'hello', 'version': '1.0'},
                       'artifacts': [{'source': str(tar), 'sha256': F.sha256(tar)}], 'path': 'hello-1.0/bin/hello', 'smoke': {'argv': ['x'], 'output': 'hello native x'}}}
    sizes = {'pngcrop': whl.stat().st_size, 'upper': a.stat().st_size+b.stat().st_size, 'hello': tar.stat().st_size}
    return F.write_catalog(d/'catalog.json', tools, {'image.crop': ['pngcrop'], 'text.upper': ['upper'], 'demo.hello': ['hello']}), sizes

async def mechanism(d, cat, sizes, mode, cap, tool, argv):
    ws = d/'ws'; cache = d/f'cache-{mode}-{tool}'
    ex = Executor(ws, mode)
    if mode == 'sandbox' and not (await ex.verified())['verified_isolation']: return {'skipped': ex._probe['reason']}
    r = CapabilityResolver(cat, cache, ws, ex); marks = []
    t0 = time.perf_counter(); res = await r.run(cap, argv, journal=lambda s, **k: marks.append((s, time.perf_counter())))
    cold = ms(t0)
    if not res.ok: return {'error': res.text[:500]}
    stages = {s: round((marks[i+1][1]-t)*1000, 1) for i, (s, t) in enumerate(marks[:-1]) if s in ('DOWNLOAD', 'INSTALL', 'SMOKE')}
    warm = []
    for _ in range(WARM_N):
        t = time.perf_counter(); await r.resolve(cap); warm.append((time.perf_counter()-t)*1000)
    reuse = []
    for _ in range(REUSE_N):
        t = time.perf_counter(); assert (await r.run(cap, argv)).ok; reuse.append((time.perf_counter()-t)*1000)
    [entry] = [p for p in cache.iterdir() if p.is_dir()]
    m = json.loads((entry/'ready.json').read_text())
    return {'cold_provision_and_run_ms': cold, 'stage_ms': stages,
            'warm_resolve_ms': {'p50': pct(warm, .5), 'p95': pct(warm, .95), 'n': WARM_N},
            'cached_run_ms': {'p50': pct(reuse, .5), 'p95': pct(reuse, .95), 'n': REUSE_N},
            'storage': {'artifact_bytes': sizes[tool], 'cache_entry_bytes': du(entry), 'files': len(m['files'])}}

async def crop_task(d, cat, mode, with_resolver):
    ws = d/f'crop-{mode}-{with_resolver}'; ws.mkdir(); F.png_rgb(ws/'photo.png', 40, 30, pixel)
    turns = [{'calls': [{'id': 'c1', 'name': 'run_command', 'arguments': {'argv': ['pngcrop', 'photo.png', 'crop.png', '8', '4', '16', '12']}}]},
             {'calls': [{'id': 'c2', 'name': 'read_image', 'arguments': {'path': 'crop.png'}}]}, {'text': 'done'}]
    fx = ws.parent/f'script-{mode}-{with_resolver}.json'; fx.write_text(json.dumps(turns))
    s = State(ws.parent/f's-{mode}-{with_resolver}.db')
    t = Tools(ws, Executor(ws, mode), capability_resolver=CapabilityResolver(cat, d/f'crop-cache-{mode}', ws) if with_resolver else None, blobs=ws.parent/'blobs')
    try:
        k = Kernel(FixtureProvider(str(fx)), t, s); rid = k.create('Crop photo.png to 16x12 at (8,4) as crop.png')
        t0 = time.perf_counter(); status, data = await k.run(rid); wall = ms(t0)
        acts = s.actions(rid)
        return ws, {'status': status, 'wall_ms': wall, 'model_turns': data['turns'], 'tool_results': [(a['name'], bool(a['ok']), a['code']) for a in acts],
                    'dependency_failures_shown_to_model': sum(a['code'] == 'DEPENDENCY_MISSING' for a in acts),
                    'provisioning_states': [p['state'] for p in s.provisioning(rid)]}
    finally: await t.close(); s.close()

async def main(evidence):
    out = {'python': platform.python_version(), 'platform': platform.platform(), 'node': shutil.which('node') and subprocess.run(['node', '--version'], capture_output=True, text=True).stdout.strip(),
           'scope': 'local artifacts and MOCK scripted model; no internet, no live model'}
    with tempfile.TemporaryDirectory() as d:
        d = Path(d); (d/'ws').mkdir(); cat, sizes = catalog(d)
        out['mechanisms'] = {}
        for mode in ('trusted-local', 'sandbox'):
            for cap, tool, argv in (('image.crop', 'pngcrop', ['--self-test']), ('text.upper', 'upper', ['x']), ('demo.hello', 'hello', ['x'])):
                out['mechanisms'][f'{tool}/{mode}'] = await mechanism(d, cat, sizes, mode, cap, tool, argv)
        sandbox_ok = 'skipped' not in out['mechanisms']['pngcrop/sandbox']
        mode = 'sandbox' if sandbox_ok else 'trusted-local'
        ws, out['crop_task'] = await crop_task(d, cat, mode, True)
        _, base = await crop_task(d, cat, mode, False)
        out['crop_task_without_resolver'] = base
        out['model_calls'] = {'dependency_failures_shown_to_model': [out['crop_task']['dependency_failures_shown_to_model'], base['dependency_failures_shown_to_model']],
                              'note': 'with vs without automatic recovery in run_command; each failure shown to a model costs at least one more model call to recover (not measured with a live model)'}
        if os.path.exists(VALIDATOR) and subprocess.run([VALIDATOR, '-c', 'import PIL'], capture_output=True).returncode == 0:
            v = json.loads(subprocess.run([VALIDATOR, '-c', VALIDATE, str(ws/'crop.png')], capture_output=True, text=True, timeout=60).stdout)
            out['crop_validation'] = {'validator': v['validator']+' via '+VALIDATOR, 'size': v['size'], 'format': v['format'],
                                      'pixels_match_source_region': v['px'] == [list(pixel(8+x, 4+y)) for y in range(12) for x in range(16)]}
        else: out['crop_validation'] = 'not run: system python3 with Pillow unavailable'
        if evidence:
            Path(evidence).mkdir(parents=True, exist_ok=True)
            for n in ('photo.png', 'crop.png'): shutil.copy(ws/n, Path(evidence)/f'crop-task-{n}')
    print(json.dumps(out, indent=2))

if __name__ == '__main__': asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None))
