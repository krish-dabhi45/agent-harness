"""I06 ranking evaluation: the index's text search (FTS5 BM25, `index_search`) against an rg-only baseline on a fixed,
hand-annotated query set over a pinned corpus. Reports recall@k, MRR, result payload tokens and query latency.
No embedding retrieval exists or is enabled by default, so none is evaluated.
Usage: PYTHONPATH=src python benchmarks/ranking_eval.py [out.json]   (RG=<path to rg> if rg is not on PATH)"""
import json, os, re, shutil, subprocess, sys, sysconfig, tempfile, time
from pathlib import Path
from agent_harness.index import CodeIndex
from agent_harness.tools import workspace_path

KS, DEPTH = (1, 5, 10), 20
def tokens(text): return (len(text)+3)//4   # estimate: chars/4 (no tokenizer installed)

def index_method(root, exclude, work):
    idx = CodeIndex(root, Path(work)/'rank.db', lambda r: workspace_path(root, r), exclude=exclude); idx.sync()
    def run(query):
        hits = idx.search(query, DEPTH)
        return [h['path'] for h in hits], sum(tokens(h['path']+' '+h['snippet']) for h in hits[:10])
    return run

def rg_method(root, exclude, rg):
    """What an agent gets from rg alone: case-insensitive word matches of the query's words, files ranked by match count."""
    globs = [a for e in exclude for a in ('-g', '!'+e.rstrip('/'))]
    def run(query):
        words = [w for w in re.findall(r'\w+', query)][:16]
        out = subprocess.run([rg, '--count-matches', '-i', '-w', '-t', 'py', *globs, *[a for w in words for a in ('-e', w)], '.'], cwd=root, capture_output=True, text=True).stdout
        counts = sorted(((int(c), p.removeprefix('./')) for p, c in (l.rsplit(':', 1) for l in out.splitlines())), key=lambda x: (-x[0], x[1]))
        ranked = [p for _, p in counts[:DEPTH]]
        lines = subprocess.run([rg, '-n', '-i', '-w', '-m', '5', *[a for w in words for a in ('-e', w)], *ranked[:10]], cwd=root, capture_output=True, text=True).stdout if ranked else ''
        return ranked, tokens(lines)   # top-10 files, at most 5 matching lines each (rg -m 5)
    return run

def evaluate(queries, method):
    rows = []
    for q in queries:
        t0 = time.perf_counter(); ranked, payload = method(q['query']); ms = (time.perf_counter()-t0)*1000
        rel = set(q['relevant']); first = next((i+1 for i, p in enumerate(ranked) if p in rel), None)
        rows.append({'query': q['query'], 'kind': q['kind'], 'first_relevant_rank': first, 'payload_tokens': payload, 'ms': round(ms, 2),
                     **{f'recall@{k}': len(rel & set(ranked[:k]))/len(rel) for k in KS}})
    def summary(rs):
        n = len(rs); lat = sorted(r['ms'] for r in rs)
        return {'n': n, **{f'recall@{k}': round(sum(r[f'recall@{k}'] for r in rs)/n, 3) for k in KS},
                'MRR': round(sum(1/r['first_relevant_rank'] for r in rs if r['first_relevant_rank'])/n, 3),
                'payload_tokens_top10_mean': round(sum(r['payload_tokens'] for r in rs)/n), 'latency_p50_ms': lat[n//2]}
    return {'all': summary(rows), **{k: summary([r for r in rows if r['kind'] == k]) for k in sorted({r['kind'] for r in rows})}, 'per_query': rows}

def main():
    spec = json.loads((Path(__file__).parent/'ranking_queries.json').read_text())
    root = Path(sysconfig.get_paths()['stdlib']).resolve()
    rg = os.environ.get('RG') or shutil.which('rg')
    with tempfile.TemporaryDirectory() as work:
        methods = {'index_bm25': index_method(root, spec['exclude'], work)}
        if rg: methods['rg_only'] = rg_method(root, spec['exclude'], rg)
        result = {'corpus': spec['corpus'], 'python': sys.version.split()[0], 'queries': len(spec['queries']), 'depth': DEPTH,
                  'rg': subprocess.run([rg, '--version'], capture_output=True, text=True).stdout.split('\n')[0] if rg else 'not found: baseline skipped',
                  'token_note': 'payload = what the method returns for its top 10 results; tokens estimated as chars/4',
                  'methods': {name: evaluate(spec['queries'], m) for name, m in methods.items()}}
    out = json.dumps(result, indent=1)
    if len(sys.argv) > 1: Path(sys.argv[1]).write_text(out)
    for name, r in result['methods'].items():
        print(name, {k: {m: v for m, v in r[k].items()} for k in r if k != 'per_query'})

if __name__ == '__main__': main()
