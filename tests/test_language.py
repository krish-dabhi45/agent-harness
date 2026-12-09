"""P2.5 language intelligence: real headless LSP server (Dart SDK's analysis server, when installed), AST/lexical
fallback, the IDE request path (the test plays the extension host: protocol-level, not a real VS Code), stale-version
and unsaved-buffer protection. Tests needing the Dart SDK or the sandbox are skipped (not passed) without them."""
import asyncio, hashlib, json, os, signal
from pathlib import Path
import pytest
from agent_harness.execution import Executor
from agent_harness.ide import Service
from agent_harness.index import CodeIndex
from agent_harness.language import Documents, LspClient, from_units, to_units
from agent_harness.tools import Tools, workspace_path
from agent_harness.types import Call

DART = Path.home()/'flutter/bin/cache/dart-sdk/bin/dart'
SDK = DART.parent.parent.parent.parent.parent  # the Flutter checkout (read-only bind for the sandbox)
needs_dart = pytest.mark.skipif(not DART.is_file(), reason='Dart SDK (language server) not installed')
SERVER = {'command': [str(DART), 'language-server', '--protocol=lsp', '--client-id=agent-harness'], 'extensions': ['.dart'], 'language_id': 'dart'}
MAIN = 'class Greeter {\n  /// Says hello.\n  String greet(String name) => "héllo 😀 $name";\n}\n\nvoid main() {\n  final g = Greeter();\n  print(g.greet("x"));\n  int y = "oops";\n}\n'
def run(c): return asyncio.run(c)
_probe = {}

def workspace(tmp_path, files):
    root = (tmp_path/'ws'); root.mkdir()
    for k, v in files.items(): (root/k).parent.mkdir(parents=True, exist_ok=True); (root/k).write_bytes(v.encode())  # UTF-8, LF on every OS
    return root.resolve()

def tools(root, tmp_path, mode='trusted-local', **kw):
    ex = Executor(root, mode, read_paths=(str(SDK),) if mode == 'sandbox' else ())
    if mode == 'sandbox': ex._probe = _probe['r']  # probed by sandbox_ready() before the event loop started
    return Tools(root, ex, index=CodeIndex(root, tmp_path/'idx.db', lambda r: workspace_path(root, r)), **kw)

def sandbox_ready(root):
    if 'r' not in _probe: _probe['r'] = run(Executor(root, 'sandbox').probe())
    if not _probe['r']['verified_isolation']: pytest.skip('sandbox unavailable: '+_probe['r']['reason'])

async def ask(t, **args):
    r = await t.invoke(Call('c', 'code_intel', args)); return r, json.loads(r.text)

def test_position_encoding_conversion_round_trips_astral_characters():
    line = 'x = "héllo 😀 name"'; cp = line.index('name')
    assert to_units(line, cp, 'utf-16') == cp+1 and to_units(line, cp, 'utf-8') == len(line[:cp].encode())
    for enc in ('utf-8', 'utf-16', 'utf-32'): assert from_units(line, to_units(line, cp, enc), enc) == cp

@needs_dart
@pytest.mark.parametrize('mode', ['trusted-local', 'sandbox'])
def test_headless_language_server_definition_references_symbols_hover_diagnostics(tmp_path, mode):
    root = workspace(tmp_path, {'main.dart': MAIN})
    if mode == 'sandbox': sandbox_ready(root)
    col = MAIN.split('\n')[2].index('$name')+2  # 'name' after the emoji: UTF-16 conversion matters here
    async def case():
        t = tools(root, tmp_path, mode, language_server=SERVER)
        try:
            _, d = await ask(t, action='definition', path='main.dart', line=8, character=11)
            assert d['source'] == 'lsp:dart' and d['results'] == [{'path': 'main.dart', 'line': 3, 'character': 10}]
            _, d = await ask(t, action='definition', path='main.dart', line=3, character=col)
            assert d['results'] == [{'path': 'main.dart', 'line': 3, 'character': MAIN.split('\n')[2].index('name)')+1}]
            _, d = await ask(t, action='references', path='main.dart', line=3, character=10)
            assert sorted((r['line'], r['character']) for r in d['results']) == [(3, 10), (8, 11)]
            _, d = await ask(t, action='symbols', path='main.dart')
            assert [(s['name'], s['container']) for s in d['results']] == [('Greeter', None), ('greet', 'Greeter'), ('main', None)]
            _, d = await ask(t, action='hover', path='main.dart', line=8, character=11)
            assert 'Says hello.' in d['results']['text']
            _, d = await ask(t, action='diagnostics', path='main.dart')
            assert any(x['severity'] == 'error' and x['line'] == 9 and x['code'] == 'invalid_assignment' for x in d['results'])
            # The server is kept in sync with the file content (didChange with a new version).
            (root/'main.dart').write_text(MAIN.replace('int y = "oops";', 'int y = 1;\n  print(y);'))
            _, d = await ask(t, action='diagnostics', path='main.dart')
            assert not [x for x in d['results'] if x['severity'] == 'error'] and d['document']['version'].startswith('sha256:')
            # Crash: the next query restarts the server (bounded restarts).
            proc = t.language.server.proc; os.killpg(proc.pid, signal.SIGKILL); await proc.wait()
            _, d = await ask(t, action='symbols', path='main.dart')
            assert d['source'] == 'lsp:dart' and t.language.server.restarts == 1
            server = t.language.server
        finally: await t.close()
        assert server.proc is None  # shutdown/exit performed and process reaped
    run(case())

def test_ast_and_lexical_fallback_without_ide_or_server(tmp_path):
    root = workspace(tmp_path, {'pkg/util.py': 'def helper(x):\n    """Return x doubled."""\n    return x * 2\n',
                                'app.py': 'from pkg.util import helper\n\nprint(helper(2))  # 😀 helper\n', 'bad.py': 'def broken(:\n', 'web/a.ts': 'export function render() {}\n'})
    async def case():
        t = tools(root, tmp_path, 'disabled', language_server=SERVER)  # no execution backend: the server is never started
        try:
            assert t.language.server is None
            _, d = await ask(t, action='definition', path='app.py', line=3, character=8)
            assert d['source'] == 'ast' and d['results'] == [{'path': 'pkg/util.py', 'line': 1, 'character': 5}] and 'no type inference' in d['note']
            _, d = await ask(t, action='references', path='pkg/util.py', line=1, character=6)
            assert d['source'] == 'lexical' and {(r['path'], r['line']) for r in d['results']} == {('pkg/util.py', 1), ('app.py', 1), ('app.py', 3)}
            assert [r['character'] for r in d['results'] if r['path'] == 'app.py' and r['line'] == 3] == [7, 23]  # code points, after the emoji
            _, d = await ask(t, action='hover', path='app.py', line=3, character=8)
            assert 'Return x doubled.' in d['results']['text']
            _, d = await ask(t, action='symbols', path='web/a.ts'); assert d['source'] == 'ast' and d['results'][0]['name'] == 'render'
            _, d = await ask(t, action='diagnostics', path='bad.py'); assert d['results'][0]['severity'] == 'error' and d['results'][0]['line'] == 1
            _, d = await ask(t, action='diagnostics', path='web/a.ts'); assert d['source'] == 'unsupported' and d['results'] == []
            r = await t.invoke(Call('p', 'code_intel', {'action': 'definition', 'path': 'app.py'}))
            assert r.code == 'INVALID_ARGUMENT' and 'needs line and character' in r.text
        finally: await t.close()
    run(case())

def test_stale_versions_and_unsaved_editor_buffers_are_refused(tmp_path):
    root = workspace(tmp_path, {'a.py': 'def alpha(): pass\n'})
    async def case():
        docs = Documents(); t = tools(root, tmp_path, 'disabled', documents=docs)
        try:
            _, d = await ask(t, action='symbols', path='a.py'); v = d['document']['version']
            (root/'a.py').write_text('def beta(): pass\n')
            r, d = await ask(t, action='definition', path='a.py', line=1, character=5, version=v)
            assert r.code == 'CONFLICT' and 'stale' in d['message']
            docs.update([{'path': 'a.py', 'version': 7, 'dirty': True}])
            _, d = await ask(t, action='symbols', path='a.py')
            assert d['document'] == {'path': 'a.py', 'version': 'ide:7', 'unsaved_editor_changes': True}
            sha = hashlib.sha256((root/'a.py').read_bytes()).hexdigest()
            for call in (Call('e', 'edit_file', {'path': 'a.py', 'old_text': 'beta', 'new_text': 'gamma', 'expected_sha256': sha}),
                         Call('w', 'write_file', {'path': 'a.py', 'content': 'x', 'expected_sha256': sha})):
                r = await t.invoke(call); assert r.code == 'CONFLICT' and 'unsaved' in r.text
            assert (root/'a.py').read_text() == 'def beta(): pass\n'
            docs.update([{'path': 'a.py', 'version': 8, 'dirty': False}])
            assert (await t.invoke(Call('e2', 'edit_file', {'path': 'a.py', 'old_text': 'beta', 'new_text': 'gamma', 'expected_sha256': sha}))).ok
        finally: await t.close()
    run(case())

def test_service_routes_language_queries_to_the_ide_host_and_falls_back(tmp_path):
    """Protocol test: this test answers ide_request messages as the extension host would (not a real VS Code)."""
    root = workspace(tmp_path, {'a.py': 'def alpha(): pass\n\nalpha()\n'})
    sent = []
    async def case():
        svc = Service(root, tmp_path/'state', sent.append)
        try:
            await svc.handle({'id': 1, 'op': 'hello', 'capabilities': ['language', 'documents', 'fs_events']})
            assert svc.ide_capable
            await svc.handle({'op': 'documents', 'docs': [{'path': str(root/'a.py'), 'version': 3, 'dirty': True}, {'path': '/elsewhere/x.py', 'version': 1, 'dirty': True}]})
            assert svc.documents.docs == {'a.py': {'version': 3, 'dirty': True}}
            t = svc._tools('disabled', None, None, True)
            async def host():
                while True:
                    req = next((m for m in sent if m.get('event') == 'ide_request' and not m.get('_seen')), None)
                    if req:
                        req['_seen'] = True
                        await svc.handle({'op': 'ide_response', 'request': req['id'], 'ok': True,
                                          'result': {'version': 4, 'results': [{'path': 'a.py', 'line': 1, 'character': 5}]}})
                    await asyncio.sleep(0.005)
            h = asyncio.create_task(host())
            _, d = await ask(t, action='definition', path='a.py', line=3, character=2)
            h.cancel()
            assert d['source'] == 'vscode' and d['document']['version'] == 'ide:4' and d['results'][0]['line'] == 1
            req = next(m for m in sent if m.get('event') == 'ide_request')
            assert (req['op'], req['action'], req['path'], req['line'], req['character']) == ('language', 'definition', 'a.py', 3, 2)
            real = svc.ide_request
            async def slow(op, payload): return await real(op, payload, timeout=0.2)
            t.language.ide = slow  # host never answers: falls back and says why
            _, d = await ask(t, action='definition', path='a.py', line=3, character=2)
            assert d['source'] == 'ast' and 'did not answer' in d['tried'][0]
            # IDE file events reach the shared index.
            (root/'b.py').write_text('def from_ide_event(): pass\n')
            await svc.handle({'op': 'fs_changed', 'paths': [str(root/'b.py'), '/outside/c.py']})
            svc.index.sync(); assert svc.index.symbols('from_ide_event')
            await t.close()
        finally: await svc.close()
        assert not [m for m in sent if m.get('event') == 'reply' and m.get('id') is None]  # host notifications get no reply
    run(case())
