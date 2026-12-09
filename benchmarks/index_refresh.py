"""Synthetic 1,000-file repo; measure full refresh (including scanning/hashing)."""
import json, platform, tempfile, time, statistics
from pathlib import Path
from agent_harness.index import CodeIndex

def timed(f):
    s=time.perf_counter();v=f();return round((time.perf_counter()-s)*1000,3),v
with tempfile.TemporaryDirectory() as d:
    root=Path(d)/'repo';root.mkdir()
    for i in range(1000): (root/f'f{i}.py').write_text(f'def symbol_{i}():\n    return {i}\n'+'# fixture\n'*40)
    index=CodeIndex(root,Path(d)/'index.db',lambda p:root/p)
    cold,initial=timed(index.refresh)
    warm=[timed(index.refresh)[0] for _ in range(20)]
    (root/'f0.py').write_text('def replacement(): pass\n')
    change,delta=timed(index.refresh)
    queries=[timed(lambda:index.symbols('replacement'))[0] for _ in range(100)]
    def stats(v):return {'p50_ms':round(statistics.median(v),3),'p95_ms':sorted(v)[int(.95*(len(v)-1))],'n':len(v)}
    print(json.dumps({'python':platform.python_version(),'files':1000,'cold_ms':cold,'initial':initial,'unchanged_refresh':stats(warm),'one_file_changed_ms':change,'delta':delta,'exact_symbol_query':stats(queries),'scope':'Synthetic local files, no model, network or IDE IPC'},indent=2))
