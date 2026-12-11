"""P4.3 browser worker (ADR-0015) against a controlled local page in real headless Chrome. The page's own server is the
only loopback address the test resolver allows; every other request goes through the production egress rule."""
import asyncio, http.server, shutil, threading
import pytest
from agent_harness.web import WebError, check_url
from agent_harness.browser import Browser, CHROME

PAGE = b'''<html><head><title>Fixture</title></head><body><div id=app>loading</div>
<button id=b onclick="document.getElementById('app').innerText='clicked '+document.getElementById('q').value">Go</button><input id=q>
<img src="http://10.1.2.3/leak.png"><script>document.getElementById('app').innerText='rendered by script';</script></body></html>'''

pytestmark = pytest.mark.skipif(not any(map(shutil.which, CHROME)), reason='no Chrome/Chromium installed')

@pytest.fixture
def site():
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(s, *a): pass
        def do_GET(s):
            b, t = (b'User-agent: *\nDisallow: /private\n', 'text/plain') if s.path == '/robots.txt' else (PAGE, 'text/html')
            s.send_response(200); s.send_header('content-type', t); s.send_header('content-length', str(len(b))); s.end_headers(); s.wfile.write(b)
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_address[1]}'
    srv.shutdown()

def test_real_browser_renders_interacts_and_enforces_egress_and_robots(site):
    async def resolver(url):
        return (url, '127.0.0.1', ['127.0.0.1']) if url.startswith(site + '/') else await check_url(url)
    async def case():
        b = Browser(resolver=resolver)
        try:
            p = await b.open(site + '/page')
            assert p['title'] == 'Fixture' and 'rendered by script' in p['text'], 'JavaScript ran (a plain fetch would see "loading")'
            assert [x['url'] for x in p['blocked_requests']] == ['http://10.1.2.3/leak.png'], 'private subresource failed inside the browser'
            await b.type('#q', 'hello'); p = await b.click('Go')
            assert 'clicked hello' in p['text']
            assert (await b.screenshot())[:8] == b'\x89PNG\r\n\x1a\n'
            with pytest.raises(WebError) as e: await b.open(site + '/private/x')
            assert e.value.code == 'ROBOTS_DISALLOWED'
            with pytest.raises(WebError) as e: await b.open('http://169.254.169.254/latest/meta-data')
            assert e.value.code == 'NETWORK_BLOCKED'
            proc = b.proc
        finally: await b.close()
        assert proc.poll() is not None, 'browser process ended on close'
    asyncio.run(case())
