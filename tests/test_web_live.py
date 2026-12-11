"""MCP-W20: live anonymous smoke tests against the real Exa and Parallel hosted MCP endpoints and a real direct fetch.
Opt-in: AGENT_HARNESS_LIVE_WEB=1 (sends benign public queries; no keys). Skipped (not passed) otherwise."""
import asyncio, os, time
import pytest
pytest.importorskip('mcp', reason='web extra not installed')
from agent_harness.web import Web

pytestmark = [pytest.mark.live, pytest.mark.skipif(os.environ.get('AGENT_HARNESS_LIVE_WEB') != '1', reason='live web tests disabled; set AGENT_HARNESS_LIVE_WEB=1')]
QUERY = 'Python asyncio TaskGroup documentation'
URL = 'https://docs.python.org/3/library/asyncio-task.html'

@pytest.mark.parametrize('provider', ['exa', 'parallel'])
def test_live_search_and_provider_fetch(provider):
    async def case():
        w = Web()
        try:
            t0 = time.monotonic(); s = await w.search(QUERY, 'documentation', provider, 5); ms = (time.monotonic()-t0)*1000
            f = await w.fetch(URL, mode='provider', provider=provider, max_chars=5000)
            print(f'\n{provider}: search {ms:.0f} ms, {len(s["untrusted_external_results"])} results, protocol {w.providers[provider].protocol}; fetch {f["attempts"]}')
            return s, f
        finally: await w.close()
    s, f = asyncio.run(case())
    assert s['provider'] == provider and s['untrusted_external_results'] and all(r['url'].startswith('http') for r in s['untrusted_external_results'])
    assert any('docs.python.org' in r['url'] for r in s['untrusted_external_results'])
    assert f['kind'] == 'provider_extract' and f['provider'] == provider and 'TaskGroup' in f['text']

def test_live_auto_search_and_direct_fetch():
    async def case():
        w = Web()
        try: return await w.search(QUERY), await w.fetch(URL, mode='direct')
        finally: await w.close()
    s, d = asyncio.run(case())
    assert s['provider'] in ('exa', 'parallel') and s['attempts'][-1]['outcome'] == 'OK'
    assert d['kind'] == 'http_response' and d['status'] == 200 and 'TaskGroup' in d['text'] and d['raw_sha256']
