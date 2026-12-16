"""Web intelligence (Phase 4 P4.1/P4.2, ADR-0010): unified web_search over Exa and Parallel hosted MCP servers (official
Python MCP SDK, anonymous by default) and web_fetch by direct, SSRF-safe HTTP with optional provider extraction.

Everything returned is untrusted external data. Remote tool descriptions and server instructions are never shown to the
model; only the allowlisted tools are called, with arguments validated against the schemas the servers publish."""
import asyncio
import base64
import hashlib
import html.parser
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from urllib import robotparser
from urllib.parse import urljoin, urlsplit, urlunsplit
import httpx
from jsonschema import Draft7Validator
from .types import redact

PURPOSES = {
    'technical': 'Software engineering research. Prefer official documentation, source repositories, changelogs and issue trackers for the exact versions named.',
    'documentation': 'Find the official documentation or API reference for the exact library, framework or tool and version named. Prefer the vendor documentation site and source repository over blogs and mirrors.',
    'design_research': 'UI/UX design research. Prefer design-system documentation, platform human interface guidelines and published case studies from primary sources.',
    'application_research': "Research an existing application's publicly documented features and behaviour. Prefer its official site, documentation, changelog and store listing.",
}
# Fixed endpoints and allowlisted tools (maintainer decision, ADR-0010). Nothing a server lists beyond these is used.
PROVIDERS = {
    'exa': {'url': 'https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa', 'search': 'web_search_exa', 'fetch': 'web_fetch_exa',
            'key_env': 'EXA_API_KEY', 'auth': lambda k: {'x-api-key': k}},
    'parallel': {'url': 'https://mcp.parallel.ai/mcp?tools=web_search,web_fetch', 'search': 'web_search', 'fetch': 'web_fetch',
                 'key_env': 'PARALLEL_API_KEY', 'auth': lambda k: {'Authorization': f'Bearer {k}'}},
}
AUTO_ORDER = ('exa', 'parallel')  # Exa: provisional default for technical research; Parallel: complementary fallback
USER_AGENT = 'agent-harness/0.4.0'
MAX_QUERY = 400
MAX_MCP_RESPONSE = 1_000_000       # bytes per MCP HTTP response (JSON or SSE body)
SEARCH_DEADLINE = 25.0             # seconds for one web_search incl. fallback
FETCH_DEADLINE = 30.0
MIN_FALLBACK_TIME = 3.0            # do not start a fallback attempt with less time left
MAX_FETCH_BYTES = 5 * 1024 * 1024  # decoded body
MAX_TEXT = 100_000                 # characters returned from one fetch
MAX_REDIRECTS = 5
CACHE_TTL = 600.0                  # public search results (plan section 12.1)
COOLDOWN_MAX = 120.0
FALLBACK = ('RATE_LIMITED', 'UNAVAILABLE', 'TIMEOUT', 'MALFORMED', 'EMPTY')

class WebError(Exception):
    def __init__(self, code, message, retry_after=None):
        super().__init__(message); self.code, self.retry_after = code, retry_after

def now_iso(): return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
def sha256(b): return hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()

# --- outbound data hygiene --------------------------------------------------------------------------------------
def check_query(query, private_paths=()):
    """Refuse (never silently rewrite) queries that would send secrets, local paths or transcript-sized text."""
    q = ' '.join(query.split())
    if not q: raise WebError('INVALID_ARGUMENT', 'empty query')
    if len(q) > MAX_QUERY: raise WebError('INVALID_ARGUMENT', f'query longer than {MAX_QUERY} characters; send a focused query, not context')
    if redact(q)[1]: raise WebError('DENIED', 'query contains a likely secret; it was not sent')
    if any(p and p in q for p in private_paths): raise WebError('DENIED', 'query contains a local filesystem path; it was not sent')
    return q

# --- destination policy (direct fetch and provider extraction) -------------------------------------------------
DENY_SUFFIXES = ('.local', '.localhost', '.internal', '.home.arpa', '.lan', '.intranet', '.corp')

def _public_ip(ip):
    ip = ipaddress.ip_address(ip)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped: ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast

async def check_url(url, resolve=True, lookup=None):
    """Validated (url, host, [public IPs]) or WebError(DENIED). Applies before direct fetch and before forwarding a URL
    to a remote extraction provider, so a provider is never used to reach a denied destination."""
    if not isinstance(url, str) or len(url) > 4096: raise WebError('INVALID_ARGUMENT', 'invalid URL')
    u = urlsplit(url)
    if u.scheme not in ('http', 'https'): raise WebError('NETWORK_BLOCKED', 'only http and https URLs are allowed')
    if u.username or u.password or '@' in u.netloc: raise WebError('NETWORK_BLOCKED', 'URLs with credentials are not allowed')
    host = (u.hostname or '').rstrip('.').lower()
    if not host: raise WebError('INVALID_ARGUMENT', 'URL has no host')
    if redact(url)[1]: raise WebError('NETWORK_BLOCKED', 'URL contains a likely secret')
    try: port = u.port
    except ValueError: raise WebError('INVALID_ARGUMENT', 'invalid port') from None
    if port not in (None, 80, 443): raise WebError('NETWORK_BLOCKED', 'non-standard ports are not allowed')
    try: literal = ipaddress.ip_address(host)
    except ValueError: literal = None
    if literal is not None:
        if not _public_ip(literal): raise WebError('NETWORK_BLOCKED', f'destination {host} is not a public address')
        return url, host, [str(literal)]
    if '.' not in host or host == 'localhost' or host.endswith(DENY_SUFFIXES): raise WebError('NETWORK_BLOCKED', f'host {host} is not a public DNS name')
    if not resolve: return url, host, []
    try:
        if lookup: ips = sorted(set(await lookup(host)))  # injectable DNS answer (offline tests); policy below is the same
        else: ips = sorted({i[4][0] for i in await asyncio.get_running_loop().getaddrinfo(host, port or (443 if u.scheme == 'https' else 80), type=socket.SOCK_STREAM)})
    except socket.gaierror: raise WebError('UNAVAILABLE', f'cannot resolve {host}') from None
    bad = [ip for ip in ips if not _public_ip(ip)]
    if bad or not ips: raise WebError('NETWORK_BLOCKED', f'{host} resolves to a non-public address ({bad[0] if bad else "none"})')
    return url, host, ips

# --- HTML to text (stdlib parser; no scripts executed) -----------------------------------------------------------
class _Text(html.parser.HTMLParser):
    SKIP = {'script', 'style', 'noscript', 'template', 'svg', 'canvas', 'iframe', 'object', 'embed', 'head'}
    BLOCK = {'p', 'div', 'section', 'article', 'main', 'header', 'footer', 'li', 'ul', 'ol', 'table', 'tr', 'pre', 'blockquote', 'br', 'hr',
             'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'dt', 'dd', 'nav', 'aside', 'figure', 'figcaption'}
    def __init__(self):
        super().__init__(convert_charrefs=True); self.out, self.skip, self.title, self.in_title = [], 0, '', False
    def handle_starttag(self, tag, attrs):
        if tag == 'title': self.in_title = True
        if tag in self.SKIP: self.skip += 1
        elif tag in self.BLOCK: self.out.append('\n')
        if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6') and not self.skip: self.out.append('#'*int(tag[1])+' ')
        if tag == 'li' and not self.skip: self.out.append('- ')
    def handle_endtag(self, tag):
        if tag == 'title': self.in_title = False
        if tag in self.SKIP and self.skip: self.skip -= 1
        elif tag in self.BLOCK: self.out.append('\n')
    def handle_data(self, data):
        if self.in_title: self.title += data
        elif not self.skip: self.out.append(data)

def html_text(markup):
    p = _Text(); p.feed(markup); p.close()
    text = re.sub(r'[ \t\r\f\v]+', ' ', ''.join(p.out))
    return ' '.join(p.title.split()), re.sub(r'\n\s*\n\s*', '\n\n', text).strip()

TEXT_TYPES = ('text/', 'application/json', 'application/xml', 'application/xhtml+xml', 'application/rss+xml', 'application/atom+xml', 'application/javascript')

async def direct_fetch(url, deadline=FETCH_DEADLINE, max_bytes=MAX_FETCH_BYTES, transport=None, resolver=check_url):
    """GET a public URL with the validated address pinned for the connection (defeats DNS rebinding), redirects
    re-validated hop by hop, decoded-size and time limits. Returns (record, raw bytes)."""
    chain, current = [], url
    async with asyncio.timeout(deadline), httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False,
                                                            timeout=httpx.Timeout(10, read=15)) as client:
        for _ in range(MAX_REDIRECTS+1):
            current, host, ips = await resolver(current)
            u = urlsplit(current); ip = ips[0]
            netloc = (f'[{ip}]' if ':' in ip else ip)+(f':{u.port}' if u.port else '')
            pinned = urlunsplit((u.scheme, netloc, u.path or '/', u.query, ''))
            headers = {'Host': u.netloc.rsplit('@', 1)[-1], 'User-Agent': USER_AGENT, 'Accept': 'text/html,text/plain,text/markdown,application/json;q=0.9,*/*;q=0.1'}
            ext = {'sni_hostname': host} if u.scheme == 'https' else {}
            async with client.stream('GET', pinned, headers=headers, extensions=ext) as r:
                if r.is_redirect:
                    loc = r.headers.get('location', '')
                    chain.append({'url': current, 'status': r.status_code})
                    current = urljoin(current, loc); continue
                ctype = r.headers.get('content-type', '').split(';')[0].strip().lower()
                raw, truncated = bytearray(), False
                if r.status_code == 200 and ctype.startswith(TEXT_TYPES):
                    async for block in r.aiter_bytes():   # decoded (decompressed) bytes: bounds compression bombs
                        raw += block
                        if len(raw) > max_bytes: truncated = True; del raw[max_bytes:]; break
                record = {'kind': 'http_response', 'requested_url': url, 'final_url': current, 'status': r.status_code, 'content_type': ctype,
                          'redirects': chain, 'etag': r.headers.get('etag'), 'last_modified': r.headers.get('last-modified'),
                          'retrieved_at': now_iso(), 'truncated': truncated, 'bytes': len(raw)}
                return record, bytes(raw)
        raise WebError('NETWORK_BLOCKED', f'more than {MAX_REDIRECTS} redirects')

HOP_HEADERS = frozenset({'host', 'connection', 'keep-alive', 'proxy-connection', 'transfer-encoding', 'upgrade', 'accept-encoding', 'content-length', 'content-encoding'})

async def pinned_request(url, method='GET', headers=None, max_bytes=8 * MAX_FETCH_BYTES, resolver=check_url, transport=None):
    """One request (no redirect following) to the address validated for its host, so the address that was checked is
    the one connected to (ADR-0016 §15: closes the browser's DNS check-versus-use gap). Returns (status, [(name, value)],
    decoded body); raises WebError when the body exceeds max_bytes."""
    url, host, ips = await resolver(url)
    u = urlsplit(url); ip = ips[0]
    netloc = (f'[{ip}]' if ':' in ip else ip) + (f':{u.port}' if u.port else '')
    hdrs = {k: v for k, v in (headers or {}).items() if k.lower() not in HOP_HEADERS} | {'Host': u.netloc.rsplit('@', 1)[-1]}
    async with asyncio.timeout(FETCH_DEADLINE), httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False, timeout=httpx.Timeout(10, read=15)) as client:
        async with client.stream(method, urlunsplit((u.scheme, netloc, u.path or '/', u.query, '')), headers=hdrs, extensions={'sni_hostname': host} if u.scheme == 'https' else {}) as r:
            body = bytearray()
            async for block in r.aiter_bytes():
                body += block
                if len(body) > max_bytes: raise WebError('OUTPUT_LIMIT', f'response larger than {max_bytes} bytes')
            return r.status_code, [(k, v) for k, v in r.headers.multi_items() if k.lower() not in HOP_HEADERS], bytes(body)

# --- MCP providers --------------------------------------------------------------------------------------------------
def bounded_transport(inner, limit=MAX_MCP_RESPONSE):
    """httpx2 transport wrapper: caps response bodies and remembers error statuses (the SDK does not expose them).
    httpx2 ships with the optional `web` extra (mcp SDK), so the class is built on first use."""
    import httpx2
    class Bounded(httpx2.AsyncBaseTransport):
        def __init__(self): self.errors = []
        async def handle_async_request(self, request):
            r = await inner.handle_async_request(request)
            if r.status_code >= 400: self.errors.append((time.monotonic(), r.status_code, r.headers.get('retry-after')))
            stream = r.stream
            class Capped(httpx2.AsyncByteStream):
                async def __aiter__(self):
                    n = 0
                    async for chunk in stream:
                        n += len(chunk)
                        if n > limit: raise WebError('MALFORMED', f'MCP response exceeded {limit} bytes')
                        yield chunk
                async def aclose(self): await stream.aclose()
            return httpx2.Response(r.status_code, headers=r.headers, stream=Capped(), extensions=r.extensions, request=request)
        async def aclose(self): await inner.aclose()
    return Bounded()

class McpProvider:
    """One reusable MCP session per provider (held by a background task), allowlisted tools, schema-validated calls."""
    def __init__(self, name, transport=None, auth=False):
        spec = PROVIDERS[name]
        u = urlsplit(spec['url'])
        assert u.scheme == 'https' and u.hostname and not u.username, 'fixed MCP endpoints must be https'
        self.name, self.spec, self.url = name, spec, spec['url']
        key = os.environ.get(spec['key_env']) if auth else None
        self.headers = {'User-Agent': USER_AGENT} | (spec['auth'](key) if key else {})
        self.authenticated = bool(key)
        self._transport, self.session, self.tools, self.schemas, self.protocol = transport, None, {}, {}, None
        self._task = self._ready = self._stop = None; self._lock = asyncio.Lock()
        self.cooldown_until, self.connects = 0.0, 0

    async def _hold(self, ready, stop):
        import httpx2
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        self.bounded = bounded_transport(self._transport or httpx2.AsyncHTTPTransport())
        try:
            async with httpx2.AsyncClient(transport=self.bounded, headers=self.headers, follow_redirects=False, trust_env=False,
                                          timeout=httpx2.Timeout(10, read=SEARCH_DEADLINE)) as client, \
                       streamable_http_client(self.url, http_client=client, max_sse_event_size=MAX_MCP_RESPONSE) as streams, \
                       ClientSession(*streams[:2]) as session:
                init = await session.initialize()
                listed = await session.list_tools()
                self.protocol = init.protocol_version
                # Only allowlisted names are kept; descriptions and server instructions are never used.
                self.tools = {t.name: Draft7Validator(t.input_schema) for t in listed.tools if t.name in (self.spec['search'], self.spec['fetch'])}
                self.schemas = {t.name: t.input_schema for t in listed.tools if t.name in self.tools}
                self.session = session; ready.set_result(None)
                await stop.wait()
        except BaseException as e:
            if not ready.done(): ready.set_exception(e if isinstance(e, Exception) else ConnectionError(type(e).__name__))
            if not isinstance(e, Exception): raise
        finally: self.session = None

    async def _connect(self):
        async with self._lock:
            if self.session is not None and self._task and not self._task.done(): return
            ready, self._stop = asyncio.get_running_loop().create_future(), asyncio.Event()
            self._task = asyncio.create_task(self._hold(ready, self._stop)); self.connects += 1
            await ready

    def _classify(self, exc, started):
        errs = [e for e in getattr(getattr(self, 'bounded', None), 'errors', []) if e[0] >= started]
        if any(s == 429 for _, s, _ in errs):
            ra = next((r for _, s, r in errs if s == 429 and r), None)
            return WebError('RATE_LIMITED', f'{self.name} rate limit (HTTP 429)', float(ra) if ra and ra.isdigit() else None)
        if any(s >= 500 or s in (401, 403) for _, s, _ in errs): return WebError('UNAVAILABLE', f'{self.name} returned HTTP {errs[-1][1]}')
        if isinstance(exc, WebError): return exc
        # The SDK validates results against a published outputSchema (Parallel declares one).
        if 'Invalid structured content' in str(exc) or type(exc).__name__ == 'ValidationError':
            return WebError('MALFORMED', f'{self.name}: result does not match its published schema: {str(exc)[:200]}')
        return WebError('UNAVAILABLE', f'{self.name}: {type(exc).__name__}: {str(exc)[:200]}')

    async def call(self, kind, args, timeout, optional=None):
        """-> (tool name, result dict). optional: arguments sent only if the discovered schema declares them.
        Raises WebError with a fallback-relevant code."""
        if time.monotonic() < self.cooldown_until: raise WebError('RATE_LIMITED', f'{self.name} cooling down after a rate limit')
        started = time.monotonic()
        try:
            async with asyncio.timeout(timeout):
                await self._connect()
                tool = self.spec[kind]
                if tool not in self.tools: raise WebError('UNAVAILABLE', f'{self.name} does not offer {tool}')
                declared = self.schemas[tool].get('properties', {})
                args = args | {k: v for k, v in (optional or {}).items() if k in declared}
                err = next(self.tools[tool].iter_errors(args), None)
                if err: raise WebError('INVALID_ARGUMENT', f'{tool} arguments rejected by its published schema: {err.message[:200]}')
                result = await self.session.call_tool(tool, args)
        except TimeoutError: raise WebError('TIMEOUT', f'{self.name} did not answer within {timeout:.0f}s') from None
        except WebError as e:
            if e.code != 'INVALID_ARGUMENT': e = self._classify(e, started)
            if e.code == 'RATE_LIMITED': self.cooldown_until = time.monotonic()+min(e.retry_after or 30.0, COOLDOWN_MAX)
            raise e from None
        except Exception as e:
            w = self._classify(e, started)
            if w.code == 'RATE_LIMITED': self.cooldown_until = time.monotonic()+min(w.retry_after or 30.0, COOLDOWN_MAX)
            if self._stop: self._stop.set()  # broken session: reconnect on the next call
            raise w from None
        text = ''.join(getattr(c, 'text', '') for c in result.content)
        if result.is_error:
            code = 'RATE_LIMITED' if re.search(r'\b429\b|rate.?limit', text, re.I) else 'UNAVAILABLE'
            if code == 'RATE_LIMITED': self.cooldown_until = time.monotonic()+30.0
            raise WebError(code, f'{self.name} {tool} error: {text[:200]}')
        return tool, {'text': text, 'structured': result.structured_content}

    async def close(self):
        if self._stop: self._stop.set()
        if self._task: await asyncio.gather(self._task, return_exceptions=True)

# --- normalization (only fields the provider actually returned) ----------------------------------------------------
def _clean(v): return None if v in (None, '', 'N/A', 'n/a') else v

def parse_exa_search(text):
    out = []
    for block in re.split(r'\n(?=Title: )', '\n'+text.strip())[1:]:
        fields, rest = {}, block
        for key in ('Title', 'URL', 'Published', 'Author'):
            m = re.search(rf'^{key}: (.*)$', rest, re.M)
            fields[key] = _clean(m.group(1).strip()) if m else None
        hl = block.split('Highlights:', 1)[1].strip() if 'Highlights:' in block else ''
        if fields['URL']: out.append({'url': fields['URL'], 'title': fields['Title'], 'published': fields['Published'], 'author': fields['Author'], 'excerpt': hl})
    return out

def parse_parallel(structured):
    if not isinstance(structured, dict) or not isinstance(structured.get('results'), list): raise WebError('MALFORMED', 'parallel result has no results list')
    return [{'url': r['url'], 'title': _clean(r.get('title')), 'published': _clean(r.get('publish_date')), 'excerpt': '\n…\n'.join(r.get('excerpts') or [])}
            for r in structured['results'] if isinstance(r, dict) and isinstance(r.get('url'), str)]

def canonical(url):
    u = urlsplit(url); return urlunsplit((u.scheme.lower(), u.netloc.lower(), u.path or '/', u.query, ''))

# --- gateway --------------------------------------------------------------------------------------------------------
@dataclass
class WebConfig:
    """Operator settings: per-run query budget and which providers may use their API key (EXA_API_KEY /
    PARALLEL_API_KEY). Without an explicit opt-in, providers are used anonymously even when a key is set."""
    budget: int = 30
    auth: tuple = ()
    @classmethod
    def from_env(cls):
        auth = tuple(p for p in os.environ.get('AGENT_HARNESS_WEB_AUTH', '').replace(' ', '').split(',') if p in PROVIDERS)
        budget = int(os.environ.get('AGENT_HARNESS_WEB_BUDGET', '30'))
        return cls(budget=max(1, min(budget, 500)), auth=auth)

class Web:
    def __init__(self, config=None, transports=None, store=None, private_paths=(), brave=None, enabled=tuple(PROVIDERS)):
        """transports: {provider: httpx2 transport} for offline protocol tests; store(bytes, mime) -> artifact sha or None;
        brave: async (query, count) -> results, the retained optional Brave adapter (explicit selection only)."""
        self.config = config or WebConfig()
        transports = transports or {}
        self.providers = {n: McpProvider(n, transports.get(n), n in self.config.auth) for n in PROVIDERS if n in enabled}
        self.brave, self.store, self.private_paths = brave, store, tuple(private_paths)
        # Injectable for offline tests: destination resolver/validator and the direct-fetch HTTP transport.
        self.used, self.cache, self.fetch_transport, self.resolver = 0, {}, None, check_url
        # direct responses by URL, so paging a large document (offset/find) does not download it again
        # shortcut: unbounded per service lifetime; bound it by bytes when long sessions fetch many large documents
        self.pages = {}
        self.stats = {'attempts': 0, 'fallbacks': 0, 'rate_limited': 0}

    def provider_names(self): return ['auto', *self.providers, *(['brave'] if self.brave else [])]

    def _spend(self):
        if self.used >= self.config.budget: raise WebError('DENIED', f'web query budget for this run ({self.config.budget}) is used up')
        self.used += 1

    def _order(self, provider):
        if provider != 'auto': return [provider]
        # Brave (retained optional adapter) is automatic only when no MCP provider is enabled (v0.2 configuration).
        return [n for n in AUTO_ORDER if n in self.providers] or (['brave'] if self.brave else [])

    async def search(self, query, purpose='technical', provider='auto', count=5):
        q = check_query(query, self.private_paths)
        if purpose not in PURPOSES: raise WebError('INVALID_ARGUMENT', f'purpose must be one of {sorted(PURPOSES)}')
        if provider not in self.provider_names(): raise WebError('INVALID_ARGUMENT', f'provider must be one of {self.provider_names()}')
        key = (provider, purpose, q, count)
        hit = self.cache.get(key)
        if hit and time.monotonic()-hit[0] < CACHE_TTL: return hit[1] | {'cache': {'hit': True, 'age_s': round(time.monotonic()-hit[0], 1)}}
        objective = f'{PURPOSES[purpose]} Query: {q}'
        end = time.monotonic()+SEARCH_DEADLINE; attempts = []
        for i, name in enumerate(self._order(provider)):
            left = end-time.monotonic()
            if i and left < MIN_FALLBACK_TIME: attempts.append({'provider': name, 'outcome': 'SKIPPED', 'reason': 'deadline'}); break
            try: self._spend()
            except WebError as e:
                if not attempts: raise
                attempts.append({'provider': name, 'outcome': 'SKIPPED', 'reason': str(e)}); break
            t0 = time.monotonic(); self.stats['attempts'] += 1
            try:
                if name == 'brave': tool, results, raw = 'brave_web_search', await self.brave(q, count), None
                else:
                    p = self.providers[name]
                    args = {'query': q, 'objective': objective[:4096]} if name == 'exa' else {'objective': objective, 'search_queries': [q]}
                    tool, raw = await p.call('search', args, left, optional={'numResults': count})
                    results = parse_exa_search(raw['text']) if name == 'exa' else parse_parallel(raw['structured'])
                if not results: raise WebError('EMPTY', f'{name} returned no results')
            except WebError as e:
                attempts.append({'provider': name, 'outcome': e.code, 'ms': round((time.monotonic()-t0)*1000), 'detail': str(e)[:200]})
                self.stats['rate_limited'] += e.code == 'RATE_LIMITED'
                if e.code in FALLBACK and provider == 'auto' and i+1 < len(self._order(provider)):
                    self.stats['fallbacks'] += 1; continue
                raise WebError(e.code, f'web search failed: {json.dumps(attempts)}') from None
            attempts.append({'provider': name, 'outcome': 'OK', 'ms': round((time.monotonic()-t0)*1000)})
            seen, out = set(), []
            for r in results:
                c = canonical(r['url'])
                if c in seen: continue
                seen.add(c); out.append({'rank': len(out)+1, **{k: v for k, v in r.items() if v not in (None, '')}, 'excerpt': (r.get('excerpt') or '')[:2000]})
                if len(out) >= count: break
            body = json.dumps(raw if raw else results, ensure_ascii=False)
            record = {'provider': name, 'tool': tool, 'purpose': purpose, 'query': q, 'retrieved_at': now_iso(), 'attempts': attempts,
                      'untrusted_external_results': out, 'raw_artifact': self.store(body.encode(), 'application/json') if self.store else None,
                      'content_sha256': sha256(body), 'note': 'Search excerpts are discovery leads, not verified source evidence; fetch the page before relying on it.'}
            self.cache[key] = (time.monotonic(), record)
            return record
        raise WebError('UNAVAILABLE', f'web search failed: {json.dumps(attempts)}')

    @staticmethod
    def _window(body, max_chars, offset=0, find=None):
        """A page of a long text: from offset, or from the first occurrence of find at/after offset (ADR-0015: a model could
        not reach Psalms in a 4.4 MB text that was only ever returned from its start)."""
        start = offset
        if find:
            i = body.find(find, offset)
            if i < 0: return {'text': '', 'offset': offset, 'found': False, 'text_truncated': False, 'note': f'{find!r} not found at or after offset {offset}'}
            start = i
        page = body[start:start+max_chars]; more = start+len(page) < len(body)
        return {'text': page, 'offset': start, **({'found': True} if find else {}), 'text_truncated': more, **({'next_offset': start+len(page)} if more else {})}

    async def fetch(self, url, mode='auto', provider='auto', max_chars=20_000, offset=0, find=None):
        url, host, _ = await self.resolver(url)
        if mode not in ('auto', 'direct', 'provider'): raise WebError('INVALID_ARGUMENT', 'mode must be auto, direct or provider')
        notes, direct_error = [], None
        if mode in ('auto', 'direct'):
            try:
                record, raw = self.pages.get(url) or await direct_fetch(url, transport=self.fetch_transport, resolver=self.resolver)
                if record['status'] == 200 and raw: self.pages[url] = (dict(record), raw)
                if record['status'] == 200 and raw:
                    text = raw.decode('utf-8', 'replace')
                    title, body = html_text(text) if 'html' in record['content_type'] else (None, text)
                    if mode == 'direct' or len(body) >= 200 or 'html' not in record['content_type']:
                        record |= {'title': title or None, 'raw_sha256': sha256(raw), 'text_sha256': sha256(body), 'text_chars': len(body),
                                   'raw_artifact': self.store(raw, record['content_type'] or 'application/octet-stream') if self.store else None,
                                   **self._window(body, max_chars, offset, find)}
                        return record
                    notes.append(f'direct response had only {len(body)} characters of text (likely rendered by JavaScript)')
                elif mode == 'direct': return record | {'text': '', 'note': 'non-200 or non-text response; body not returned'}
                else: notes.append(f'direct fetch returned HTTP {record["status"]} {record["content_type"] or ""}'.strip())
            except WebError as e:
                if e.code in ('DENIED', 'NETWORK_BLOCKED') or mode == 'direct': raise
                direct_error = e; notes.append(f'direct fetch failed: {e}')
            except (httpx.HTTPError, OSError) as e:
                if mode == 'direct': raise WebError('UNAVAILABLE', f'direct fetch failed: {type(e).__name__}') from None
                notes.append(f'direct fetch failed: {type(e).__name__}')
        end = time.monotonic()+FETCH_DEADLINE; attempts = []
        for name in self._order(provider):
            if name == 'brave': continue
            left = end-time.monotonic()
            if attempts and left < MIN_FALLBACK_TIME: break
            self._spend(); t0 = time.monotonic()
            p = self.providers[name]
            try:
                tool, raw = await p.call('fetch', {'urls': [url]}, left, optional={'maxCharacters': max_chars})
                if name == 'exa': text = raw['text']
                else:
                    items = parse_parallel(raw['structured'])
                    text = '\n\n'.join(f"# {r.get('title') or ''}\n{r['excerpt']}" for r in items)
                if not text.strip(): raise WebError('EMPTY', f'{name} extracted no text')
            except WebError as e:
                attempts.append({'provider': name, 'outcome': e.code, 'ms': round((time.monotonic()-t0)*1000)})
                if e.code in FALLBACK and provider == 'auto': continue
                break
            attempts.append({'provider': name, 'outcome': 'OK', 'ms': round((time.monotonic()-t0)*1000)})
            body = json.dumps(raw, ensure_ascii=False)
            return {'kind': 'provider_extract', 'provider': name, 'tool': tool, 'requested_url': url, 'retrieved_at': now_iso(), 'attempts': attempts,
                    'notes': notes+['text extracted by the provider; it is not the original HTTP response and may be excerpted or reformatted'],
                    'raw_artifact': self.store(body.encode(), 'application/json') if self.store else None, 'content_sha256': sha256(body),
                    **self._window(text, max_chars, offset, find)}
        raise WebError((direct_error.code if direct_error else 'UNAVAILABLE'), f'web fetch failed: {"; ".join(notes)}; provider attempts: {json.dumps(attempts)}')

    async def close(self):
        for p in self.providers.values(): await p.close()

# ── formerly browser.py ────────────────────────────────────────
# Real browser worker (plan P4.3, ADR-0015): headless Google Chrome/Chromium driven over the DevTools protocol on a
# pipe (--remote-debugging-pipe), standard library only: no WebSocket client, automation framework or bundled browser.
# Every request the page makes (document, redirects, scripts, images, XHR) is paused by the Fetch domain and checked
# with the same egress rule as web_fetch (http/https to public addresses on standard ports, no credentials); anything else
# is failed and listed. Top-level navigations also honour robots.txt for the agent's user agent. One fresh temporary
# profile per worker; no extensions, sync, downloads or background networking. Page content is untrusted data.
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
        try: self.loop.call_soon_threadsafe(self._closed)
        except RuntimeError: pass  # the loop already closed: nobody is left waiting for a reply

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
