"""ADR-0019 §18 / §8.2: a model's execution profile measured from real run journals, never from marketing specifications.

Reads a state database read-only and reports, per provider/model/endpoint: request count, tool calls per request (parallel use),
cut-off and malformed-argument rates, image parts sent, the context estimator's error against provider-measured input, cached
input share and first-token latency. Capabilities a journal cannot show (image interpretation, requirement retention, visual
review reliability) are reported as NOT_QUALIFIED, never guessed."""
import json, sqlite3, statistics
from collections import Counter

PROFILE_VERSION = 1
NOT_QUALIFIED = ('image_interpretation', 'requirement_retention_after_compaction', 'visual_defect_identification', 'creative_direction_generation')

def _pct(xs, q):
    if not xs: return None
    xs = sorted(xs); return xs[min(len(xs) - 1, int(q * len(xs)))]

def profile(db_path, run_ids=None):
    db = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    try:
        runs = [(rid, json.loads(d)) for rid, d in db.execute('SELECT id, data FROM runs') if run_ids is None or rid in run_ids]
        out = {}
        for rid, d in runs:
            key = f"{d.get('provider')}/{d.get('model')}@{d.get('endpoint')}"
            p = out.setdefault(key, {'runs': [], 'requests': [], 'calls': Counter(), 'codes': Counter(), 'breakdown': Counter(), 'unknown': 0})
            p['runs'].append(rid); p['requests'] += d.get('requests') or []
            p['unknown'] += (d.get('tokens_unknown_requests') or 0) + (d.get('tokens_unknown_turns') or 0)
            for k, v in (d.get('token_breakdown') or {}).items():
                if isinstance(v, int): p['breakdown'][k] += v
            for (item,) in db.execute("SELECT item FROM transcript WHERE run_id=? AND item LIKE '%\"role\": \"assistant\"%'", (rid,)):
                h = json.loads(item)
                if h.get('role') == 'assistant': p['calls'][len(h.get('tool_calls') or h.get('calls') or ())] += 1
            for (code,) in db.execute('SELECT code FROM actions WHERE run_id=?', (rid,)): p['codes'][code or 'ok'] += 1
        return {key: _summary(p) for key, p in out.items()}
    finally: db.close()

def _summary(p):
    req = p['requests']; measured = [r for r in req if isinstance(r.get('input'), int) and r['input'] > 0 and isinstance(r.get('estimate'), int)]
    err = [(r['estimate'] - r['input']) / r['input'] for r in measured]
    with_calls = sum(n for k, n in p['calls'].items() if k > 0)
    finish = Counter(r.get('finish_reason') for r in req)
    first = [r['first_token_ms'] for r in req if isinstance(r.get('first_token_ms'), (int, float))]
    b = p['breakdown']; calls = sum(p['codes'].values())
    return {
        'profile_version': PROFILE_VERSION, 'runs': p['runs'], 'requests': len(req), 'requests_unknown_usage': p['unknown'],
        'tool_calls_per_request': {str(k): n for k, n in sorted(p['calls'].items())},
        'parallel_share': round(sum(n for k, n in p['calls'].items() if k > 1) / with_calls, 4) if with_calls else None,
        'finish_reasons': dict(finish), 'cut_off_rate': round(finish.get('length', 0) / len(req), 4) if req else None,
        'invalid_argument_rate': round(p['codes'].get('INVALID_ARGUMENT', 0) / calls, 4) if calls else None,
        'max_image_parts_sent': max((r.get('image_parts') or 0 for r in req), default=0),
        'estimator': {'measured_requests': len(measured), 'median_abs_rel_error': round(statistics.median(abs(e) for e in err), 4) if err else None,
                      'p95_abs_rel_error': round(_pct([abs(e) for e in err], 0.95), 4) if err else None,
                      'under_estimate_share': round(sum(e < 0 for e in err) / len(err), 4) if err else None,
                      'worst_under_estimate': round(min(err), 4) if err else None,
                      'target': 'p95 <= 0.15, or conservative (no under-estimates) (ADR-0019 §8.2)'},
        'cached_input_share': round(b['cached'] / b['input'], 4) if b.get('input') else None,
        'first_token_ms': {'p50': _pct(first, 0.5), 'p95': _pct(first, 0.95)} if first else None,
        'not_qualified': list(NOT_QUALIFIED),
    }

if __name__ == '__main__':
    import argparse
    a = argparse.ArgumentParser(description='Model execution profile measured from a state database (read-only)')
    a.add_argument('db'); a.add_argument('--run', action='append'); a.add_argument('--out')
    x = a.parse_args(); res = profile(x.db, set(x.run) if x.run else None)
    text = json.dumps(res, indent=1)
    if x.out:
        with open(x.out, 'w', encoding='utf-8') as f: f.write(text + '\n')
    print(text)
