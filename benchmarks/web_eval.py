"""Bounded search-quality evaluation of the harness's web_search gateway (live, anonymous Exa and Parallel MCP).

Each query states its expected primary-source domains and, where meaningful, a version string and a key term.
Scores are automatic proxies computed from returned URLs/titles/excerpts, not human relevance judgements:
  primary_hit@3   a top-3 result is on an expected domain (relevance / source-quality proxy)
  primary_share@5 fraction of top-5 results on expected domains (source quality)
  version_ok      the expected version string appears in a top-3 result on an expected domain
  term_ok         the key term appears in a top-3 excerpt or title
  sources@5       distinct expected domains in top 5 (multi-source items need >= 2)
Token figures are characters/4 estimates of what the model would receive (no model is called).
Also probes Context7 (documentation subset) as an evaluation only; it is not wired into the runtime.
Usage: PYTHONPATH=src python benchmarks/web_eval.py > docs/evidence/phase4-web/eval.json"""
import asyncio, hashlib, json, platform, statistics, sys, time
from urllib.parse import urlsplit
from agent_harness.web import PROVIDERS, Web

CORPUS = [
    # (id, category, purpose, query, expected domains, version, term)
    ('T1', 'technical_docs', 'documentation', 'httpx AsyncClient timeout configuration', ['python-httpx.org'], None, 'timeout'),
    ('T2', 'technical_docs', 'documentation', 'Django 5.1 release notes', ['docs.djangoproject.com', 'djangoproject.com'], '5.1', 'release'),
    ('T3', 'technical_docs', 'documentation', 'React 19 useActionState hook reference', ['react.dev'], None, 'useActionState'),
    ('T4', 'technical_docs', 'documentation', 'Pydantic v2 model_validator decorator', ['docs.pydantic.dev', 'pydantic.dev'], None, 'model_validator'),
    ('T5', 'technical_docs', 'documentation', 'Rust 1.80 LazyLock stabilized', ['blog.rust-lang.org', 'doc.rust-lang.org', 'releases.rs'], '1.80', 'LazyLock'),
    ('D1', 'debugging', 'technical', 'Python TypeError Object of type datetime is not JSON serializable', ['stackoverflow.com', 'docs.python.org'], None, 'default'),
    ('D2', 'debugging', 'technical', 'npm ERR ERESOLVE unable to resolve dependency tree fix', ['stackoverflow.com', 'docs.npmjs.com', 'github.com'], None, 'legacy-peer-deps'),
    ('D3', 'debugging', 'technical', 'Python sqlite3 database is locked error WAL timeout', ['stackoverflow.com', 'docs.python.org', 'sqlite.org'], None, 'lock'),
    ('D4', 'debugging', 'technical', 'asyncio RuntimeError Task got Future attached to a different loop', ['stackoverflow.com', 'github.com', 'docs.python.org'], None, 'loop'),
    ('U1', 'design_research', 'design_research', 'Material Design 3 navigation bar guidelines', ['m3.material.io'], None, 'navigation bar'),
    ('U2', 'design_research', 'design_research', 'Apple Human Interface Guidelines tab bars', ['developer.apple.com'], None, 'tab bar'),
    ('U3', 'design_research', 'design_research', 'WCAG 2.2 target size minimum success criterion', ['w3.org'], '2.2', 'target size'),
    ('U4', 'design_research', 'design_research', 'GOV.UK design system date input component', ['design-system.service.gov.uk'], None, 'date input'),
    ('A1', 'application_research', 'application_research', 'Visual Studio Code 1.95 release notes', ['code.visualstudio.com'], '1.95', 'release'),
    ('A2', 'application_research', 'application_research', 'Obsidian Sync features', ['obsidian.md', 'help.obsidian.md'], None, 'sync'),
    ('A3', 'application_research', 'application_research', 'Figma Dev Mode features', ['figma.com', 'help.figma.com'], None, 'dev mode'),
    ('A4', 'application_research', 'application_research', 'Linear cycles feature documentation', ['linear.app'], None, 'cycle'),
    ('M1', 'multi_source', 'technical', 'uv lockfile compared with pip-tools requirements lock', ['docs.astral.sh', 'github.com', 'pip-tools.readthedocs.io'], None, 'lock'),
    ('M2', 'multi_source', 'technical', 'PostgreSQL 17 logical replication changes', ['postgresql.org', 'www.postgresql.org'], '17', 'replication'),
    ('M3', 'multi_source', 'technical', 'OpenTelemetry Python FastAPI auto instrumentation setup', ['opentelemetry.io', 'opentelemetry-python-contrib.readthedocs.io', 'github.com'], None, 'fastapi'),
]
CONTEXT7 = 'https://mcp.context7.com/mcp'
C7_ITEMS = [('T1', 'httpx', 'AsyncClient timeout configuration'), ('T3', 'react', 'useActionState hook'), ('T4', 'pydantic', 'model_validator decorator'),
            ('T2', 'django', 'Django 5.1 release notes'), ('T5', 'rust', 'LazyLock')]

def domain(url): return (urlsplit(url).hostname or '').lower()
def on(url, expected): return any(domain(url) == d or domain(url).endswith('.'+d) for d in expected)
def pct(v, q): v = sorted(v); return round(v[int(q*(len(v)-1))], 1) if v else None

def score(item, record):
    _, _, _, _, expected, version, term = item
    res = record['untrusted_external_results']; top3, top5 = res[:3], res[:5]
    blob = lambda r: f"{r['url']} {r.get('title') or ''} {r.get('excerpt') or ''}".lower()
    return {'primary_hit@3': any(on(r['url'], expected) for r in top3),
            'primary_share@5': round(sum(on(r['url'], expected) for r in top5)/max(len(top5), 1), 2),
            'version_ok': None if not version else any(on(r['url'], expected) and version in blob(r) for r in top3),
            'term_ok': any(term.lower() in blob(r) for r in top3),
            'sources@5': len({d for r in top5 for d in expected if on(r['url'], [d])}),
            'result_chars': sum(len(r.get('excerpt') or '')+len(r.get('title') or '')+len(r['url']) for r in res),
            'top_urls': [r['url'] for r in top5]}

async def run_provider(mode):
    w = Web(); rows = []
    try:
        for item in CORPUS:
            t0 = time.monotonic()
            try:
                rec = await w.search(item[3], item[2], mode, 5)
                rows.append({'id': item[0], 'category': item[1], 'ms': round((time.monotonic()-t0)*1000), 'provider': rec['provider'],
                             'attempts': [a['outcome'] for a in rec['attempts']], **score(item, rec)})
            except Exception as e:
                rows.append({'id': item[0], 'category': item[1], 'ms': round((time.monotonic()-t0)*1000), 'error': f'{getattr(e, "code", type(e).__name__)}: {str(e)[:300]}'})
            await asyncio.sleep(0.5)
        schemas = {n: hashlib.sha256(json.dumps(p.schemas, sort_keys=True).encode()).hexdigest()[:16] for n, p in w.providers.items() if p.schemas}
        return rows, {'schemas_sha256_16': schemas, 'protocol': {n: p.protocol for n, p in w.providers.items() if p.protocol}, 'connects': {n: p.connects for n, p in w.providers.items()}}
    finally: await w.close()

def summarize(rows):
    ok = [r for r in rows if 'error' not in r]
    def mean(k, rs=ok):
        v = [r[k] for r in rs if r.get(k) is not None]; return round(sum(v)/len(v), 3) if v else None
    out = {'queries': len(rows), 'answered': len(ok), 'errors': [r for r in rows if 'error' in r],
           'primary_hit@3': mean('primary_hit@3'), 'primary_share@5': mean('primary_share@5'), 'version_ok': mean('version_ok'), 'term_ok': mean('term_ok'),
           'multi_source_ok': round(sum(r['sources@5'] >= 2 for r in ok if r['category'] == 'multi_source')/max(sum(r['category'] == 'multi_source' for r in ok), 1), 3),
           'latency_ms': {'p50': pct([r['ms'] for r in ok], .5), 'p95': pct([r['ms'] for r in ok], .95), 'first_call_incl_session_setup': ok[0]['ms'] if ok else None},
           'tokens_estimate_per_query_p50': pct([r['result_chars']/4 for r in ok], .5),
           'by_category': {c: {'primary_hit@3': mean('primary_hit@3', [r for r in ok if r['category'] == c])} for c in sorted({r['category'] for r in rows})},
           'rate_limited': sum('RATE_LIMITED' in (r.get('error') or '') or 'RATE_LIMITED' in r.get('attempts', []) for r in rows),
           'fallbacks': sum(len(r.get('attempts', [])) > 1 for r in ok)}
    return out

async def context7():
    """Evaluation only: anonymous Context7 MCP, documentation subset."""
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    out = {'endpoint': CONTEXT7, 'items': []}
    try:
        async with httpx2.AsyncClient(timeout=httpx2.Timeout(30), follow_redirects=False) as c, streamable_http_client(CONTEXT7, http_client=c) as st, ClientSession(*st[:2]) as s:
            t0 = time.monotonic(); init = await s.initialize(); tools = await s.list_tools()
            out |= {'protocol': init.protocol_version, 'server': f'{init.server_info.name} {init.server_info.version}', 'setup_ms': round((time.monotonic()-t0)*1000),
                    'tools': {t.name: t.input_schema for t in tools.tools}}
            names = {t.name for t in tools.tools}
            if not {'resolve-library-id', 'query-docs'} <= names: out['error'] = f'expected tools missing; got {sorted(names)}'; return out
            rs = out['tools']['resolve-library-id'].get('properties', {}); qs = out['tools']['query-docs'].get('properties', {})
            for iid, lib, topic in C7_ITEMS:
                item = next(i for i in CORPUS if i[0] == iid); row = {'id': iid}
                try:
                    t0 = time.monotonic()
                    r = await s.call_tool('resolve-library-id', {k: v for k, v in {'libraryName': lib, 'query': topic}.items() if k in rs})
                    txt = ''.join(getattr(x, 'text', '') for x in r.content)
                    lid = next((tok.strip('`*').rstrip(',.') for tok in txt.split() if tok.strip('`*').startswith('/') and tok.count('/') >= 2), None)
                    row |= {'resolve_ms': round((time.monotonic()-t0)*1000), 'library_id': lid}
                    if lid:
                        t0 = time.monotonic()
                        args = {k: v for k, v in {'libraryId': lid, 'query': topic, 'context7CompatibleLibraryID': lid, 'topic': topic}.items() if k in qs}
                        d = await s.call_tool('query-docs', args)
                        doc = ''.join(getattr(x, 'text', '') for x in d.content)
                        row |= {'docs_ms': round((time.monotonic()-t0)*1000), 'chars': len(doc), 'is_error': d.is_error,
                                'term_ok': item[6].lower() in doc.lower(), 'version_ok': None if not item[5] else item[5] in doc}
                except Exception as e: row['error'] = f'{type(e).__name__}: {str(e)[:200]}'
                out['items'].append(row); await asyncio.sleep(0.5)
    except Exception as e: out['error'] = f'{type(e).__name__}: {str(e)[:300]}'
    out['tools'] = {k: sorted(v.get('properties', {})) for k, v in out.get('tools', {}).items()}
    return out

async def main():
    result = {'python': platform.python_version(), 'platform': platform.platform(), 'date': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()),
              'endpoints': {n: p['url'] for n, p in PROVIDERS.items()}, 'access': 'anonymous (no API keys)',
              'request_config': {'count': 5, 'search_deadline_s': 25, 'pause_between_queries_s': 0.5},
              'note': 'Automatic proxy scores on a 20-query corpus; not human relevance grading and not a measurement of agent task success.', 'runs': {}}
    for mode in ('exa', 'parallel', 'auto'):
        rows, meta = await run_provider(mode)
        result['runs'][mode] = {'summary': summarize(rows), 'meta': meta, 'rows': rows}
    result['context7_evaluation'] = await context7()
    print(json.dumps(result, indent=1))

if __name__ == '__main__': asyncio.run(main())
