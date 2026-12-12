"""Real browser worker (plan P4.3, ADR-0015): headless Google Chrome/Chromium driven over the DevTools protocol on a
pipe (--remote-debugging-pipe), standard library only: no WebSocket client, automation framework or bundled browser.
Every request the page makes (document, redirects, scripts, images, XHR) is paused by the Fetch domain and checked
with the same egress rule as web_fetch (http/https to public addresses on standard ports, no credentials); anything else
is failed and listed. Top-level navigations also honour robots.txt for the agent's user agent. One fresh temporary
profile per worker; no extensions, sync, downloads or background networking. Page content is untrusted data."""
import asyncio, base64, json, os, shutil, subprocess, tempfile, threading, time
from urllib.parse import urlsplit
from urllib import robotparser
import httpx
from .web import WebError, check_url, direct_fetch, pinned_request

UA = 'agent-harness'
CHROME = ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser')

def chrome_binary():
    path = os.environ.get('AGENT_HARNESS_CHROME') or next((p for p in map(shutil.which, CHROME) if p), None)
    if not path: raise WebError('UNAVAILABLE', 'no Chrome/Chromium executable found (set AGENT_HARNESS_CHROME)')
    return path

class Browser:
    def __init__(self, resolver=check_url, robots=True, timeout=20.0):
        self.resolver, self.robots, self.timeout = resolver, robots, timeout
        self.proc = None; self.seq = 0; self.pending = {}; self.handlers = []; self.blocked = []; self.session = None; self._robots = {}

    async def start(self):
        if self.proc: return
        self.loop = asyncio.get_running_loop(); self.profile = tempfile.mkdtemp(prefix='ah-browser-')
        to_chrome_r, self.w = os.pipe(); self.r, from_chrome_w = os.pipe()
        def fds():  # Chrome reads commands on fd 3 and writes replies/events on fd 4
            os.dup2(to_chrome_r, 3); os.dup2(from_chrome_w, 4)
        self.proc = subprocess.Popen([chrome_binary(), '--headless=new', '--remote-debugging-pipe', f'--user-data-dir={self.profile}', '--no-first-run',
            '--no-default-browser-check', '--disable-extensions', '--disable-background-networking', '--disable-sync', '--disable-default-apps',
            '--disable-component-update', '--mute-audio', '--hide-scrollbars', '--window-size=1280,900', f'--user-agent={UA}', 'about:blank'],
            preexec_fn=fds, pass_fds=(3, 4), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        os.close(to_chrome_r); os.close(from_chrome_w)
        threading.Thread(target=self._read, daemon=True).start()
        target = (await self.send('Target.createTarget', {'url': 'about:blank'}))['targetId']
        self.session = (await self.send('Target.attachToTarget', {'targetId': target, 'flatten': True}))['sessionId']
        for m in ('Page.enable', 'Runtime.enable'): await self.send(m, session=True)
        await self.send('Fetch.enable', {'patterns': [{'urlPattern': '*'}]}, session=True)
        await self.send('Page.setDownloadBehavior', {'behavior': 'deny'}, session=True)

    def _read(self):
        buf = b''
        while True:
            try: chunk = os.read(self.r, 1 << 16)
            except OSError: chunk = b''
            if not chunk: break
            buf += chunk
            while b'\0' in buf:
                msg, buf = buf.split(b'\0', 1)
                self.loop.call_soon_threadsafe(self._dispatch, json.loads(msg))
        self.loop.call_soon_threadsafe(self._closed)

    def _closed(self):
        for f in self.pending.values():
            if not f.done(): f.set_exception(WebError('UNAVAILABLE', 'browser process ended'))
        self.pending.clear()

    def _dispatch(self, m):
        if 'id' in m:
            f = self.pending.pop(m['id'], None)
            if f and not f.done(): f.set_exception(WebError('BROWSER_ERROR', m['error'].get('message', 'error')[:200])) if 'error' in m else f.set_result(m.get('result', {}))
            return
        if m.get('method') == 'Fetch.requestPaused': asyncio.ensure_future(self._gate(m['params']))
        for h in list(self.handlers): h(m)

    async def _gate(self, p):
        """Egress for every request the page makes. The worker performs it itself, connected to the address it validated,
        and hands Chrome the response (Fetch.fulfillRequest), so Chrome never resolves a host: no DNS rebinding between
        check and use (ADR-0016 §15). Redirects go back to Chrome, whose next request is gated again. Only GET and HEAD
        are executed; a denied request fails inside Chrome and is listed."""
        req = p['request']
        try:
            if req.get('method') not in ('GET', 'HEAD'): raise WebError('NETWORK_BLOCKED', f'{req.get("method")} requests are not executed by the browser worker')
            status, headers, body = await pinned_request(req['url'], req['method'], req.get('headers'), resolver=self.resolver)
            await self.send('Fetch.fulfillRequest', {'requestId': p['requestId'], 'responseCode': status, 'responseHeaders': [{'name': k, 'value': v} for k, v in headers],
                                                     'body': base64.b64encode(body).decode()}, session=True)
        except (WebError, httpx.HTTPError, OSError, TimeoutError) as e:
            self.blocked.append({'url': req['url'][:300], 'type': p.get('resourceType'), 'reason': str(e)[:200] or type(e).__name__})
            try: await self.send('Fetch.failRequest', {'requestId': p['requestId'], 'errorReason': 'BlockedByClient'}, session=True)
            except WebError: pass

    async def send(self, method, params=None, session=False):
        self.seq += 1; i = self.seq; fut = self.loop.create_future(); self.pending[i] = fut
        msg = {'id': i, 'method': method, 'params': params or {}} | ({'sessionId': self.session} if session else {})
        os.write(self.w, json.dumps(msg).encode() + b'\0')
        try: return await asyncio.wait_for(fut, self.timeout)
        except TimeoutError: self.pending.pop(i, None); raise WebError('TIMEOUT', f'browser did not answer {method}') from None

    async def _allowed_by_robots(self, url):
        u = urlsplit(url); origin = f'{u.scheme}://{u.netloc}'
        if origin not in self._robots:
            rp = robotparser.RobotFileParser()
            try:
                rec, raw = await direct_fetch(origin + '/robots.txt', resolver=self.resolver)
                rp.parse(raw.decode('utf-8', 'replace').splitlines() if rec['status'] == 200 and raw else [])
            except (WebError, OSError, Exception): rp.parse([])  # unreachable robots.txt: no restriction recorded
            self._robots[origin] = rp
        return self._robots[origin].can_fetch(UA, url)

    async def eval(self, js):
        r = await self.send('Runtime.evaluate', {'expression': js, 'returnByValue': True, 'awaitPromise': True}, session=True)
        if r.get('exceptionDetails'): raise WebError('BROWSER_ERROR', 'script error: ' + str(r['exceptionDetails'].get('text'))[:200])
        return r['result'].get('value')

    async def _settle(self, before_nav=None, wait=None):
        """Wait for a load event (when one is expected), then for the DOM to stop changing (max 3 s)."""
        if before_nav: await asyncio.wait_for(before_nav, wait or self.timeout)
        last, stable, end = None, 0, time.monotonic() + 3
        while time.monotonic() < end and stable < 2:
            await asyncio.sleep(0.25)
            n = await self.eval('document.documentElement ? document.documentElement.outerHTML.length : 0')
            stable = stable + 1 if n == last else 0; last = n

    async def open(self, url, max_chars=20_000):
        await self.start()
        url, host, _ = await self.resolver(url)
        if self.robots and not await self._allowed_by_robots(url): raise WebError('ROBOTS_DISALLOWED', f'robots.txt of {host} disallows {UA} for this URL')
        self.blocked = []; loaded = self.loop.create_future()
        h = lambda m: m.get('method') == 'Page.loadEventFired' and not loaded.done() and loaded.set_result(True)
        self.handlers.append(h)
        try:
            nav = await self.send('Page.navigate', {'url': url}, session=True)
            if nav.get('errorText'): raise WebError('UNAVAILABLE', f'navigation failed: {nav["errorText"]}' + (f' ({self.blocked[0]["reason"]})' if self.blocked else ''))
            await self._settle(loaded)
        finally: self.handlers.remove(h)
        return await self.snapshot(max_chars)

    async def snapshot(self, max_chars=20_000):
        page = await self.eval('''(() => ({url: location.href, title: document.title, text: document.body ? document.body.innerText : "",
            links: [...document.querySelectorAll("a[href]")].slice(0, 100).map(a => [a.innerText.trim().slice(0, 80), a.href]),
            controls: [...document.querySelectorAll("button, input, select, textarea, [role=button], a[href]")].slice(0, 100).map((e, i) =>
              [e.tagName.toLowerCase(), (e.innerText || e.value || e.placeholder || e.getAttribute("aria-label") || e.name || "").trim().slice(0, 60), e.id || ""])}))()''')
        text = page['text'] or ''
        return {'kind': 'browser_page', 'url': page['url'], 'title': page['title'], 'text': text[:max_chars], 'text_chars': len(text),
                'text_truncated': len(text) > max_chars, 'links': page['links'], 'controls': page['controls'], 'blocked_requests': self.blocked[:50]}

    async def click(self, text=None, selector=None):
        """Click the first visible element matching a CSS selector, or whose visible text/label equals text."""
        await self.start()
        js = ('(() => { const want = %s, sel = %s; const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };'
              ' const all = sel ? [...document.querySelectorAll(sel)] : [...document.querySelectorAll("a, button, input, [role=button], label, summary, [onclick]")]'
              '.filter(e => ((e.innerText || e.value || e.getAttribute("aria-label") || "").trim().toLowerCase() === want.toLowerCase()));'
              ' const e = all.find(vis); if (!e) return false; e.scrollIntoView({block: "center"}); e.click(); return true; })()') % (json.dumps(text or ''), json.dumps(selector))
        self.blocked = []
        if not await self.eval(js): raise WebError('NOT_FOUND', f'no visible element matches {selector or text!r}')
        await self._settle()
        return await self.snapshot()

    async def type(self, selector, text):
        await self.start()
        ok = await self.eval('(() => { const e = document.querySelector(%s); if (!e) return false; e.focus(); e.value = ""; return true; })()' % json.dumps(selector))
        if not ok: raise WebError('NOT_FOUND', f'no element matches {selector!r}')
        await self.send('Input.insertText', {'text': text}, session=True); await self._settle()
        return await self.snapshot()

    async def screenshot(self):
        await self.start()
        return base64.b64decode((await self.send('Page.captureScreenshot', {'format': 'png'}, session=True))['data'])

    async def close(self):
        if not self.proc: return
        try: await asyncio.wait_for(self.send('Browser.close'), 3)
        except (WebError, TimeoutError, OSError): pass
        try: self.proc.wait(5)
        except subprocess.TimeoutExpired: self.proc.kill(); self.proc.wait(5)
        for fd in (self.w, self.r):
            try: os.close(fd)
            except OSError: pass
        shutil.rmtree(self.profile, ignore_errors=True); self.proc = None
