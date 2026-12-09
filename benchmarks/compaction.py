"""Local compaction benchmark: synthetic 60-turn file-reading session with the MOCK fixture model.
Measures token reduction (harness estimate, labelled), compaction latency, disk usage and history retrieval latency.
Cache utilization and end-to-end task success need live provider runs and are reported as not measured."""
import asyncio, json, platform, statistics, sys, tempfile, time
from pathlib import Path
from agent_harness.kernel import Kernel
from agent_harness.providers import FixtureProvider
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call

TURNS, WINDOW = 60, 24_000

def pct(v, q): v = sorted(v); return round(v[int(q * (len(v) - 1))], 3)

async def main():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d); ws = d / 'ws'; ws.mkdir()
        for i in range(TURNS): (ws / f'f{i}.py').write_text(''.join(f'def fn_{i}_{n}(): return {n}  # padding text\n' for n in range(150)))
        turns = [{'calls': [{'id': f'c{i}', 'name': 'read_file', 'arguments': {'path': f'f{i}.py', 'end': 150}}]} for i in range(TURNS)] + [{'text': 'done'}]
        (d / 'f.json').write_text(json.dumps(turns))
        s = State(d / 's.db'); t = Tools(ws, blobs=d / 'blobs')
        k = Kernel(FixtureProvider(str(d / 'f.json')), t, s, max_turns=TURNS + 5, max_calls=TURNS + 5, context={'window': WINDOW, 'max_output': None, 'source': 'benchmark'})
        rid = k.create('read all files'); t0 = time.perf_counter()
        status, data = await k.run(rid); wall = (time.perf_counter() - t0) * 1000
        comps = data['compactions']
        original = sum(len(r[0]) for r in s.db.execute('SELECT item FROM transcript WHERE run_id=?', (rid,)))
        active = sum(len(json.dumps(h)) for h in data['history'])
        get_ms, read_ms = [], []
        seqs = [r[0] for r in s.db.execute('SELECT seq FROM transcript WHERE run_id=?', (rid,))]
        for i in range(200):
            a = time.perf_counter(); await t.invoke(Call('g', 'history_get', {'seq': seqs[i % len(seqs)]})); get_ms.append((time.perf_counter() - a) * 1000)
        for i in range(200):
            a = time.perf_counter(); await t.invoke(Call('l', 'history_list', {'after_seq': i % 50, 'limit': 50})); read_ms.append((time.perf_counter() - a) * 1000)
        s.close(); await t.close()
        db_bytes = sum(p.stat().st_size for p in d.glob('s.db*'))
        art_bytes = sum(p.stat().st_size for p in (d / 's-artifacts').rglob('*') if p.is_file())
        print(json.dumps({
            'python': platform.python_version(), 'platform': platform.platform(), 'status': status, 'turns': data['turns'], 'window_tokens': WINDOW,
            'compactions': len(comps), 'mode': sorted({c['mode'] for c in comps}),
            'tokens_before_after_estimate': {'p50_before': pct([c['tokens_before'] for c in comps], .5), 'p50_after': pct([c['tokens_after'] for c in comps], .5),
                                             'count_kind': sorted({c['count'] for c in comps})},
            'active_context_chars_vs_transcript_chars': [active, original], 'reduction_pct': round(100 * (1 - active / original), 1),
            'compaction_ms': {'p50': pct([c['ms'] for c in comps], .5), 'p95': pct([c['ms'] for c in comps], .95), 'n': len(comps)},
            'run_wall_ms': round(wall, 1),
            'disk_bytes': {'sqlite_incl_wal': db_bytes, 'artifacts': art_bytes, 'transcript_json_chars': original},
            'history_get_ms': {'p50': pct(get_ms, .5), 'p95': pct(get_ms, .95), 'n': len(get_ms)},
            'history_list_ms': {'p50': pct(read_ms, .5), 'p95': pct(read_ms, .95), 'n': len(read_ms)},
            'not_measured': {'cache_utilization': 'needs live provider usage (cache read/write tokens)',
                             'end_to_end_task_success': 'needs live models on a pinned task set'},
            'scope': 'MOCK fixture model; token counts are harness character estimates (labelled), not provider counts'}, indent=2))

if __name__ == '__main__': asyncio.run(main())
