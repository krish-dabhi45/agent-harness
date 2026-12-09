"""Language intelligence (plan section 10, P2.5): definition, references, document symbols, diagnostics and hover.

Sources, in order: (1) VS Code's installed language providers through the IDE bridge (works on unsaved editor
content); (2) one operator-configured headless LSP server, started through the execution backend; (3) AST (Python) /
lexical fallback from the code index. Every result names its source and the document version it refers to.
Positions are 1-based lines and 1-based characters counted in Unicode code points, like read_file."""
import ast
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit
from .index import JS
SYNTAX_EXT = JS | {'.py'}

ACTIONS = ('definition', 'references', 'symbols', 'diagnostics', 'hover')
POSITIONAL = ('definition', 'references', 'hover')
MAX_RESULTS = 200
WORD = re.compile(r'[A-Za-z_$][\w$]*')

class Unavailable(Exception):
    """A source cannot answer (no IDE connected, server not configured/failed); the next source is tried."""

class Documents:
    """Editor document state reported by the IDE host: {rel: {'version': int, 'dirty': bool}}."""
    def __init__(self): self.docs = {}
    def update(self, docs, closed=()):
        for d in docs: self.docs[d['path']] = {'version': int(d['version']), 'dirty': bool(d['dirty'])}
        for p in closed: self.docs.pop(p, None)
    def get(self, rel): return self.docs.get(rel)
    def dirty(self, rel): return bool(self.docs.get(rel, {}).get('dirty'))

# --- position encodings -----------------------------------------------------------------------------------------
def to_units(text, cp, encoding):
    s = text[:cp]
    return len(s.encode('utf-16-le'))//2 if encoding == 'utf-16' else len(s.encode('utf-8')) if encoding == 'utf-8' else len(s)
def from_units(text, units, encoding):
    if encoding == 'utf-32': return min(units, len(text))
    n = 0
    for i, ch in enumerate(text):
        if n >= units: return i
        n += (2 if ord(ch) > 0xFFFF else 1) if encoding == 'utf-16' else len(ch.encode('utf-8'))
    return len(text)

# --- headless LSP client ------------------------------------------------------------------------------------------
class LspClient:
    """Minimal LSP client over stdio: initialize/shutdown, position-encoding negotiation, full-text document sync with
    versions, request timeout with $/cancelRequest, diagnostics notifications, bounded restart after a crash."""
    def __init__(self, executor, command, root, language_id, extensions, timeout=20.0):
        self.executor, self.command, self.root = executor, list(command), Path(root)
        self.language_id, self.extensions, self.timeout = language_id, tuple(extensions), timeout
        self.proc = self.unit = self.reader = None
        self.next_id, self.pending, self.open = 0, {}, {}
        self.diagnostics, self.diag_event = {}, asyncio.Event()
        self.encoding, self.capabilities, self.restarts, self.lock = 'utf-16', {}, 0, asyncio.Lock()
        self.name = Path(self.command[0]).name
    def handles(self, rel): return rel.endswith(self.extensions)
    def uri(self, rel): return (self.root/rel).as_uri()

    async def _ensure(self):
        async with self.lock:
            if self.proc and self.proc.returncode is None: return
            if self.proc:
                self.restarts += 1
                if self.restarts > 3: raise Unavailable(f'{self.name} exited {self.restarts} times; not restarted again')
                await self.executor.stop(self.proc, self.unit); self.open.clear()
            try: self.proc, self.unit = await self.executor.spawn(self.command)
            except (OSError, RuntimeError) as e: raise Unavailable(f'cannot start {self.name}: {e}') from None
            self.reader = asyncio.create_task(self._read())
            init = await self._request('initialize', {
                'processId': os.getpid(), 'rootUri': self.root.as_uri(), 'workspaceFolders': [{'uri': self.root.as_uri(), 'name': self.root.name}],
                'clientInfo': {'name': 'agent-harness'},
                'capabilities': {'general': {'positionEncodings': ['utf-8', 'utf-16']}, 'workspace': {'configuration': True, 'workspaceFolders': True},
                                 'textDocument': {'synchronization': {'didSave': False}, 'definition': {'linkSupport': False}, 'references': {},
                                                  'documentSymbol': {'hierarchicalDocumentSymbolSupport': True}, 'hover': {'contentFormat': ['plaintext', 'markdown']},
                                                  'publishDiagnostics': {'versionSupport': True}}}})
            self.capabilities = init.get('capabilities', {}); self.encoding = self.capabilities.get('positionEncoding', 'utf-16')
            await self._send({'jsonrpc': '2.0', 'method': 'initialized', 'params': {}})

    async def _send(self, msg):
        body = json.dumps(msg).encode()
        self.proc.stdin.write(b'Content-Length: %d\r\n\r\n' % len(body) + body); await self.proc.stdin.drain()

    async def _request(self, method, params):
        self.next_id += 1; rid = self.next_id; fut = asyncio.get_running_loop().create_future(); self.pending[rid] = fut
        try:
            await self._send({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params})
            return await asyncio.wait_for(fut, self.timeout)
        except TimeoutError:
            await self._send({'jsonrpc': '2.0', 'method': '$/cancelRequest', 'params': {'id': rid}})
            raise Unavailable(f'{self.name} did not answer {method} within {self.timeout:.0f}s') from None
        except (ConnectionError, BrokenPipeError) as e: raise Unavailable(f'{self.name} connection lost: {e}') from None
        finally: self.pending.pop(rid, None)

    async def _read(self):
        try:
            while True:
                length = None
                while (line := await self.proc.stdout.readline()) not in (b'\r\n', b'\n'):
                    if not line: raise ConnectionError('server closed its output')
                    k, _, v = line.decode('ascii', 'replace').partition(':')
                    if k.strip().lower() == 'content-length': length = int(v)
                if length is None or length > 64_000_000: raise ConnectionError('invalid LSP frame')
                msg = json.loads(await self.proc.stdout.readexactly(length))
                if 'id' in msg and 'method' not in msg:
                    fut = self.pending.get(msg['id'])
                    if fut and not fut.done():
                        if 'error' in msg: fut.set_exception(Unavailable(f"{self.name}: {msg['error'].get('message', 'error')}"))
                        else: fut.set_result(msg.get('result'))
                elif 'id' in msg:  # request from the server
                    m = msg['method']
                    result = [None]*len(msg.get('params', {}).get('items', [])) if m == 'workspace/configuration' else None
                    reply = {'jsonrpc': '2.0', 'id': msg['id'], 'result': result} if m in ('workspace/configuration', 'client/registerCapability', 'window/workDoneProgress/create', 'client/unregisterCapability') \
                        else {'jsonrpc': '2.0', 'id': msg['id'], 'error': {'code': -32601, 'message': 'method not supported by client'}}
                    await self._send(reply)
                elif msg.get('method') == 'textDocument/publishDiagnostics':
                    p = msg['params']; self.diagnostics[p['uri']] = (p.get('version'), p.get('diagnostics', [])); self.diag_event.set()
        except (ConnectionError, asyncio.IncompleteReadError, ValueError) as e:
            for fut in self.pending.values():
                if not fut.done(): fut.set_exception(ConnectionError(str(e)))

    async def sync(self, rel, text):
        """didOpen, or didChange with the full text and the next version when the content changed."""
        await self._ensure()
        uri = self.uri(rel); cur = self.open.get(rel)
        if cur and cur[1] == text: return cur[0]
        version = cur[0]+1 if cur else 1
        if cur: await self._send({'jsonrpc': '2.0', 'method': 'textDocument/didChange', 'params': {'textDocument': {'uri': uri, 'version': version}, 'contentChanges': [{'text': text}]}})
        else: await self._send({'jsonrpc': '2.0', 'method': 'textDocument/didOpen', 'params': {'textDocument': {'uri': uri, 'languageId': self.language_id, 'version': version, 'text': text}}})
        self.open[rel] = (version, text); self.diagnostics.pop(uri, None)
        return version

    async def query(self, action, rel, text, line, character):
        version = await self.sync(rel, text)
        doc = {'textDocument': {'uri': self.uri(rel)}}
        if action in POSITIONAL:
            lines = text.split('\n')
            if line > len(lines): raise ValueError(f'line {line} is beyond the end of the file ({len(lines)} lines)')
            doc['position'] = {'line': line-1, 'character': to_units(lines[line-1], character-1, self.encoding)}
        if action == 'definition': raw = await self._request('textDocument/definition', doc)
        elif action == 'references': raw = await self._request('textDocument/references', doc | {'context': {'includeDeclaration': True}})
        elif action == 'symbols': raw = await self._request('textDocument/documentSymbol', doc)
        elif action == 'hover': raw = await self._request('textDocument/hover', doc)
        else: raw = await self._diagnostics(rel, version)
        return self._convert(action, raw, rel, text)

    async def _diagnostics(self, rel, version):
        uri = self.uri(rel); end = asyncio.get_running_loop().time()+self.timeout
        while True:
            got = self.diagnostics.get(uri)
            if got and (got[0] is None or got[0] >= version): return got[1]
            left = end-asyncio.get_running_loop().time()
            if left <= 0: raise Unavailable(f'{self.name} published no diagnostics for this document version within {self.timeout:.0f}s')
            self.diag_event.clear()
            try: await asyncio.wait_for(self.diag_event.wait(), left)
            except TimeoutError: pass

    def _convert(self, action, raw, rel, text):
        lines_of = {rel: text.split('\n')}
        def pos(path, p):
            if path not in lines_of:
                try: lines_of[path] = (self.root/path).read_text(encoding='utf-8', errors='replace').split('\n')
                except OSError: lines_of[path] = []
            ln = lines_of[path]; t = ln[p['line']] if p['line'] < len(ln) else ''
            return p['line']+1, from_units(t, p['character'], self.encoding)+1
        def loc(l):
            uri = l.get('uri') or l.get('targetUri'); rng = l.get('range') or l.get('targetSelectionRange')
            path = unquote(urlsplit(uri).path)
            try: rel_path = Path(path).resolve().relative_to(self.root).as_posix()
            except ValueError: return {'external': Path(path).name, 'line': rng['start']['line']+1}
            line, ch = pos(rel_path, rng['start']); return {'path': rel_path, 'line': line, 'character': ch}
        if action in ('definition', 'references'):
            items = raw if isinstance(raw, list) else [raw] if raw else []
            return [loc(l) for l in items[:MAX_RESULTS]]
        if action == 'symbols':
            out = []
            def walk(items, container):
                for s in items or ():
                    rng = s.get('selectionRange') or s.get('range') or s.get('location', {}).get('range')
                    line, ch = pos(rel, rng['start']); out.append({'name': s['name'], 'kind': s.get('kind'), 'line': line, 'character': ch, 'container': container or s.get('containerName')})
                    walk(s.get('children'), s['name'])
            walk(raw, None); return out[:MAX_RESULTS]
        if action == 'hover':
            c = (raw or {}).get('contents')
            parts = c if isinstance(c, list) else [c] if c else []
            return {'text': '\n'.join(p if isinstance(p, str) else p.get('value', '') for p in parts)[:8000]}
        return [{'line': pos(rel, d['range']['start'])[0], 'character': pos(rel, d['range']['start'])[1], 'severity': {1: 'error', 2: 'warning', 3: 'information', 4: 'hint'}.get(d.get('severity'), 'unknown'),
                 'message': d.get('message', '')[:2000], 'source': d.get('source'), 'code': d.get('code')} for d in raw[:MAX_RESULTS]]

    async def close(self):
        if not self.proc: return
        if self.proc.returncode is None:
            try:
                await asyncio.wait_for(self._request('shutdown', None), 5)
                await self._send({'jsonrpc': '2.0', 'method': 'exit'}); await asyncio.wait_for(self.proc.wait(), 5)
            except (Unavailable, TimeoutError, ConnectionError, BrokenPipeError): pass
        await self.executor.stop(self.proc, self.unit)
        if self.reader: self.reader.cancel(); await asyncio.gather(self.reader, return_exceptions=True)
        self.proc = None

# --- AST / lexical fallback ---------------------------------------------------------------------------------------
def _word(line_text, character):
    for m in WORD.finditer(line_text):
        if m.start() <= character-1 < m.end() or m.end() == character-1: return m.group()
    return None

def fallback(index, root, action, rel, text, line, character):
    """-> (source, results). Symbols/definitions are syntax-level for Python (ast) and JS/TS (Tree-sitter), via the index;
    references and other languages use word matches (approximate)."""
    lines, syntax = text.split('\n'), 'ast' if os.path.splitext(rel)[1].lower() in SYNTAX_EXT else 'lexical'
    if action == 'symbols':
        return syntax, [{'name': s['name'], 'kind': s['kind'], 'line': s['line'], 'character': _col(lines, s['line'], s['name'])} for s in index.file_symbols(rel)]
    if action == 'diagnostics':
        if not rel.endswith('.py'): return 'unsupported', []
        try: compile(text, rel, 'exec', dont_inherit=True)
        except SyntaxError as e: return 'ast', [{'line': e.lineno or 1, 'character': e.offset or 1, 'severity': 'error', 'message': e.msg, 'source': 'python-compile'}]
        return 'ast', []
    if line > len(lines): raise ValueError(f'line {line} is beyond the end of the file ({len(lines)} lines)')
    word = _word(lines[line-1], character)
    if not word: return 'lexical', [] if action != 'hover' else {'text': ''}
    defs = [{'path': s['path'], 'line': s['line'], 'character': _col(_lines(root, s['path']), s['line'], word)} for s in index.symbols(word, MAX_RESULTS)]
    if action == 'definition': return syntax, defs
    if action == 'hover':
        for d in defs:
            if d['path'].endswith('.py'):
                doc = _py_hover(_lines(root, d['path']), d['line'])
                if doc: return 'ast', {'text': doc}
        return 'lexical', {'text': ''}
    pattern = re.compile(r'(?<![\w$])'+re.escape(word)+r'(?![\w$])'); out = []
    for p in sorted({m['path'] for m in index.search(word, 100)} | {rel}):
        for i, t in enumerate(_lines(root, p) if p != rel else lines, 1):
            out += [{'path': p, 'line': i, 'character': m.start()+1} for m in pattern.finditer(t)]
            if len(out) >= MAX_RESULTS: return 'lexical', out[:MAX_RESULTS]
    return 'lexical', out

def _lines(root, rel):
    try: return (Path(root)/rel).read_text(encoding='utf-8', errors='replace').split('\n')
    except OSError: return []
def _col(lines, line, name):
    t = lines[line-1] if 0 < line <= len(lines) else ''
    m = re.search(r'(?<![\w$])'+re.escape(name)+r'(?![\w$])', t)
    return m.start()+1 if m else 1
def _py_hover(lines, line):
    try: tree = ast.parse('\n'.join(lines))
    except (SyntaxError, ValueError): return None
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.lineno == line:
            head = lines[line-1].strip(); doc = ast.get_docstring(n)
            return head+('\n\n'+doc if doc else '')
    return None

# --- dispatcher -----------------------------------------------------------------------------------------------------
class Language:
    def __init__(self, tools, index, ide=None, server=None, documents=None):
        """tools: Tools (file policy, reads); ide: async (op, payload) -> result or raises Unavailable;
        server: LspClient or None; documents: Documents reported by the IDE."""
        self.tools, self.index, self.ide, self.server = tools, index, ide, server
        self.documents = documents or Documents()

    async def query(self, action, path, line=None, character=None, version=None):
        if action in POSITIONAL and (line is None or character is None): raise ValueError(f'{action} needs line and character')
        p = self.tools.path(path); rel = str(p)[len(self.tools._root_prefix):].replace(os.sep, '/')
        raw = await asyncio.to_thread(self.tools._read, p)
        text = raw.decode('utf-8'); sha = hashlib.sha256(raw).hexdigest()
        state = self.documents.get(rel)
        current = f"ide:{state['version']}" if state else f'sha256:{sha[:16]}'
        if version and version != current:
            return {'error': 'CONFLICT', 'message': f'document changed since version {version} (now {current}); positions are stale, query again'}
        doc = {'path': rel, 'version': current, 'unsaved_editor_changes': bool(state and state['dirty'])}
        tried = []
        if self.ide:
            try:
                got = await self.ide('language', {'action': action, 'path': rel, 'line': line, 'character': character})
                if got.get('version') is not None: doc['version'] = f"ide:{got['version']}"
                return {'source': 'vscode', 'document': doc, 'results': got['results']} | ({'note': str(got['note'])[:300]} if got.get('note') else {})
            except Unavailable as e: tried.append(f'vscode: {e}')
        if self.server and self.server.handles(rel):
            try:
                results = await self.server.query(action, rel, text, line, character)
                return {'source': 'lsp:'+self.server.name, 'document': doc | ({'note': 'server saw the saved file, not unsaved editor changes'} if doc['unsaved_editor_changes'] else {}), 'results': results}
            except Unavailable as e: tried.append(f'lsp: {e}')
        await asyncio.to_thread(self.index.sync)
        source, results = await asyncio.to_thread(fallback, self.index, self.tools.root, action, rel, text, line, character)
        note = {'ast': 'syntax-level (Python AST / Tree-sitter); no type inference', 'lexical': 'name matching, not semantic resolution', 'unsupported': 'no analyzer for this language'}[source]
        return {'source': source, 'document': doc, 'results': results, 'note': note} | ({'tried': tried} if tried else {})
