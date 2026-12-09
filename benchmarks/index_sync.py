"""Incremental index benchmark (P2.4): cold build, restart reconciliation, warm query latency (vs the v0.2 index that
re-walks and re-hashes on every query), change-to-visible latency through inotify and through direct agent-edit
notification, rename/delete, a 1,000-file burst, and database size.
Corpora: synthetic 10,000 files; this repository; the CPython standard library of the local interpreter (copied).
Usage: PYTHONPATH=src[:<dir with agent_harness_base>] python benchmarks/index_sync.py
(the v0.2 comparison runs only when agent_harness_base, a copy of the v0.2 package, is importable)."""
import json, os, platform, shutil, statistics, sys, sysconfig, tempfile, time
from pathlib import Path
from agent_harness.index import CodeIndex
from agent_harness.tools import workspace_path

def pct(v, q): v = sorted(v); return round(v[int(q*(len(v)-1))], 3)
def stats(v): return {'p50_ms': pct(v, .5), 'p95_ms': pct(v, .95), 'n': len(v)}
def ms(t0): return (time.perf_counter()-t0)*1000

def synthetic(root, n=10_000):
    for i in range(n):
        d = root/f'pkg{i//500}'/f'mod{(i//50)%10}'; d.mkdir(parents=True, exist_ok=True)
        if i % 4 == 3:
            (d/f'c{i}.ts').write_text(f"import {{ helper{i-1} }} from './c{i-1}'\nexport function comp{i}(x: number) {{ return x + {i} }}\n"+'// filler line for realistic size\n'*30)
        else:
            (d/f'm{i}.py').write_text(f'import os\nfrom . import m{max(i-1,0)}\n\ndef func_{i}(x):\n    """Doc {i}."""\n    return x + {i}\n\nclass Cls{i}:\n    pass\n'+'# filler line for realistic size\n'*30)

def until(cond, timeout=10):
    t0 = time.perf_counter()
    while not cond():
        if time.perf_counter()-t0 > timeout: return None
        time.sleep(0.0005)
    return ms(t0)

def corpus(name, root, work):
    db = work/f'{name}.db'; guard = lambda r: workspace_path(root, r)
    out = {}
    idx = CodeIndex(root, db, guard); idx.start()
    t0 = time.perf_counter(); first = idx.sync(); out['cold_build_ms'] = round(ms(t0), 1)
    with idx.connect() as c: out['files_indexed'] = c.execute('SELECT count(*) FROM files').fetchone()[0]
    out['mode'] = first['mode']
    q = []
    for i in range(200):
        t0 = time.perf_counter(); idx.sync(); idx.symbols('func_5'); idx.search('helper'); q.append(ms(t0))
    out['warm_query_ms'] = stats(q)
    probe = sorted(root.rglob('*.py'))[len(list(root.rglob('*.py')))//2]
    rel = probe.relative_to(root).as_posix(); original = probe.read_text()
    ext, agent = [], []
    for i in range(20):
        probe.write_text(original+f'\ndef zz_external_{i}(): pass\n')
        t = until(lambda: idx.sync() and idx.symbols(f'zz_external_{i}'))
        if t is not None: ext.append(t)
    for i in range(50):
        t0 = time.perf_counter(); probe.write_text(original+f'\ndef zz_agent_{i}(): pass\n'); idx.notify([rel]); idx.sync(); assert idx.symbols(f'zz_agent_{i}'); agent.append(ms(t0))
    probe.write_text(original)
    out['external_change_to_visible_ms'] = stats(ext) | {'mechanism': out['mode']}
    out['agent_edit_notify_to_visible_ms'] = stats(agent)
    ren = []
    for i in range(10):
        new = probe.with_name(f'renamed_{i}.py'); old_rel = probe.relative_to(root).as_posix(); new_rel = new.relative_to(root).as_posix()
        probe.rename(new)
        t = until(lambda: idx.sync() and _has(idx, new_rel) and not _has(idx, old_rel))
        if t is not None: ren.append(t)
        probe = new
    out['rename_visible_ms'] = stats(ren)
    burst = sorted(root.rglob('*.py'))[:1000]; marker = 'zz_burst_marker'
    t0 = time.perf_counter()
    for p in burst: p.write_text(p.read_text()+f'\ndef {marker}(): pass\n')
    write_ms = ms(t0)
    t = until(lambda: idx.sync() and len(idx.symbols(marker, 5000)) == len(burst), timeout=60)
    out['burst_1000_files'] = {'write_ms': round(write_ms, 1), 'converged_after_last_write_ms': round(t, 1) if t is not None else 'did not converge in 60 s'}
    idx.close()
    t0 = time.perf_counter(); idx2 = CodeIndex(root, db, guard); s = idx2.sync()['applied']; out['restart_reconcile_ms'] = round(ms(t0), 1); out['restart_reconcile'] = s; idx2.close()
    out['db_bytes'] = sum(f.stat().st_size for f in work.glob(f'{name}.db*'))
    try:
        from agent_harness_base.index import CodeIndex as V02
        old = V02(root, work/f'{name}-v02.db', guard); old.refresh(max_files=100_000, max_bytes=1_000_000_000)
        v = []
        for i in range(5):
            t0 = time.perf_counter(); old.refresh(max_files=100_000, max_bytes=1_000_000_000); old.symbols('func_5'); old.search('helper'); v.append(ms(t0))
        out['v02_warm_query_ms'] = stats(v)
    except ImportError: out['v02_warm_query_ms'] = 'not run (agent_harness_base not importable)'
    return out

def _has(idx, rel):
    with idx.connect() as db: return db.execute('SELECT 1 FROM files WHERE path=?', (rel,)).fetchone() is not None

def main():
    out = {'python': platform.python_version(), 'platform': platform.platform(), 'cpus': os.cpu_count(),
           'scope': 'local disk (tmpfs-backed /tmp if so configured), no model/IDE; latencies include SQLite commits'}
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        syn = work/'synthetic'; syn.mkdir(); synthetic(syn)
        repo = work/'this-repo'
        shutil.copytree(Path(__file__).resolve().parents[1], repo, ignore=shutil.ignore_patterns('.venv', '.git', '__pycache__', 'docs'))
        stdlib = work/'cpython-stdlib'; shutil.copytree(sysconfig.get_paths()['stdlib'], stdlib, ignore=shutil.ignore_patterns('site-packages', '__pycache__'))
        out['corpora'] = {}
        for name, root in (('synthetic-10000', syn), ('this-repository', repo), ('cpython-3.12-stdlib', stdlib)):
            out['corpora'][name] = corpus(name, root.resolve(), work)
    print(json.dumps(out, indent=2))

if __name__ == '__main__': main()
