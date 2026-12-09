"""Phase 3 dependency acquisition (plan section 11): DPT01-DPT08 plus alternatives, safe retries, structured detection,
npm, native archives, catalog protection, crash recovery, discovery/locking and the image-crop end-to-end task.
Wheels, npm tarballs and archives are generated locally; registries/origins are local HTTP servers (no internet).
Sandbox variants are skipped (not passed) when the bubblewrap backend cannot be verified on the host."""
import asyncio, base64, importlib.util, json, os, shutil, signal, subprocess, sys, time
from pathlib import Path
import pytest
from agent_harness.capabilities import CapabilityResolver, ProvisionError, lock_npm, lock_pypi, verify_npm_signatures, verify_pypi_attestations
from agent_harness.execution import Executor
from agent_harness.kernel import Kernel
from agent_harness.providers import FixtureProvider
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call
import dep_fixtures as F

SRC = Path(__file__).resolve().parents[1]/'src'
NODE = bool(shutil.which('node') and shutil.which('npm'))
POSIX = pytest.mark.skipif(os.name == 'nt', reason='POSIX shell fixtures')
MODES = ['trusted-local', 'sandbox']
def run(c): return asyncio.run(c)
_probe = {}

def executor(mode, root):
    if mode != 'sandbox': return Executor(root, mode)
    if 'r' not in _probe: _probe['r'] = run(Executor(root, 'sandbox').probe())
    if not _probe['r']['verified_isolation']: pytest.skip('sandbox unavailable on this host: '+_probe['r']['reason'])
    e = Executor(root, 'sandbox'); e._probe = _probe['r']; return e

class Journal(list):
    def __call__(self, state, **d): self.append((state, d))
    @property
    def states(self): return [s for s, _ in self]

def entries(cache): return [p for p in cache.iterdir() if p.is_dir()] if cache.exists() else []

@pytest.fixture
def env(tmp_path):
    ws = tmp_path/'ws'; ws.mkdir(); art = tmp_path/'artifacts'; art.mkdir()
    return ws, art, tmp_path/'cache', tmp_path/'catalog.json'

def crop_catalog(art, cat, **extra):
    whl = F.pngcrop_wheel(art)
    F.write_catalog(cat, {'pngcrop': F.wheel_tool('pngcrop', [whl], output='self-test ok', **extra)}, {'image.crop': ['pngcrop']})
    return whl

# --- DPT01-DPT08 ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize('mode', MODES)
def test_dpt01_wheel_provisioned_into_isolated_env_through_backend(env, mode, monkeypatch):
    ws, art, cache, cat = env; crop_catalog(art, cat)
    # Target-project dependency environment that must not leak into the agent-tool environment.
    (ws/'pngcrop.py').write_text('raise SystemExit("WORKSPACE MODULE USED")\n'); (ws/'requirements.txt').write_text('pngcrop==9.9\n')
    monkeypatch.setenv('PYTHONPATH', str(ws)); monkeypatch.setenv('VIRTUAL_ENV', str(ws/'.venv'))
    F.png_rgb(ws/'in.png', 4, 3, lambda x, y: (x, y, 7))
    before = sorted(p.name for p in ws.iterdir())
    r = CapabilityResolver(cat, cache, ws, executor(mode, ws)); j = Journal()
    res = run(r.run('image.crop', ['in.png', 'out.png', '1', '1', '2', '2'], journal=j))
    assert res.ok, res.text
    assert 'provisioned and verified (pngcrop)' in res.text and 'cropped in.png -> out.png' in res.text and 'WORKSPACE' not in res.text
    assert j.states == ['DISCOVER', 'PROBE', 'SELECT', 'APPROVE', 'DOWNLOAD', 'VERIFY', 'INSTALL', 'SMOKE', 'READY', 'EXECUTE']
    assert sorted(p.name for p in ws.iterdir()) == sorted(before+['out.png'])  # only the requested effect
    [entry] = entries(cache); m = json.loads((entry/'ready.json').read_text())
    assert m['argv'][0].startswith(str(entry)) and not (entry/'artifacts').exists() and m['key'] == entry.name
    j2 = Journal(); res = run(r.run('image.crop', ['in.png', 'o2.png', '0', '0', '1', '1'], journal=j2))
    assert res.ok and 'cached capability (pngcrop)' in res.text and j2.states == ['DISCOVER', 'PROBE', 'SELECT', 'EXECUTE']

@pytest.mark.parametrize('mode', MODES)
def test_credentials_never_reach_installation_or_tool(env, mode, monkeypatch):
    ws, art, cache, cat = env
    w = F.build_wheel(art, 'envdump', '1.0', {'envdump.py': 'import os\ndef main(): print("ENV", sorted(os.environ))\n'}, {'envdump': 'envdump:main'})
    F.write_catalog(cat, {'envdump': F.wheel_tool('envdump', [w], smoke=(), output='ENV')}, {'debug.env': ['envdump']})
    for k in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'AWS_SECRET_ACCESS_KEY', 'NPM_TOKEN', 'PIP_INDEX_URL'): monkeypatch.setenv(k, 'canary-value')
    res = run(CapabilityResolver(cat, cache, ws, executor(mode, ws)).run('debug.env', []))
    assert res.ok and 'ENV [' in res.text and not any(x in res.text for x in ('API_KEY', 'SECRET', 'TOKEN', 'PIP_INDEX', 'canary'))

def test_dpt02_wrong_digest_rejected_and_nothing_published(env):
    ws, art, cache, cat = env; whl = F.pngcrop_wheel(art)
    F.write_catalog(cat, {'pngcrop': F.wheel_tool('pngcrop', [{'source': str(whl), 'sha256': '0'*64}])}, {'image.crop': ['pngcrop']})
    j = Journal(); res = run(CapabilityResolver(cat, cache, ws).run('image.crop', [], journal=j))
    body = json.loads(res.text)
    assert res.code == 'VERIFICATION_FAILED' and 'hash mismatch' in body['message'] and body['tool'] == 'pngcrop'
    assert j.states[-1] == 'FAILED' and 'INSTALL' not in j.states and entries(cache) == []

def test_dpt03_cache_reuse_and_cross_process_install_lock(env):
    ws, art, cache, cat = env; crop_catalog(art, cat)
    code = (f'import asyncio,sys; sys.path.insert(0,{str(SRC)!r}); from agent_harness.capabilities import CapabilityResolver as R; '
            f'r=asyncio.run(R({str(cat)!r},{str(cache)!r},{str(ws)!r}).run("image.crop",["--self-test"])); print(r.text.splitlines()[0]); sys.exit(0 if r.ok else 1)')
    procs = [subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True) for _ in range(3)]
    outs = [p.communicate(timeout=180)[0].strip() for p in procs]
    assert all(p.returncode == 0 for p in procs), outs
    assert sorted(outs) == ['cached capability (pngcrop)']*2+['provisioned and verified (pngcrop)']
    assert len(entries(cache)) == 1

def test_dpt04_corrupted_or_partial_cache_is_detected_and_replaced(env):
    ws, art, cache, cat = env; crop_catalog(art, cat); r = CapabilityResolver(cat, cache, ws)
    assert run(r.run('image.crop', ['--self-test'])).ok
    [entry] = entries(cache); [src] = list(entry.rglob('pngcrop.py'))
    src.write_text(src.read_text().replace('self-test ok', 'tampered'))
    j = Journal(); res = run(r.run('image.crop', ['--self-test'], journal=j))
    assert res.ok and 'provisioned and verified' in res.text and 'pngcrop self-test ok' in res.text
    assert any(s == 'PROBE' and d.get('cache') == 'corrupt' for s, d in j)
    [entry] = entries(cache); (entry/'ready.json').unlink()  # crash before publication: unpublished entries are never used
    res = run(r.run('image.crop', ['--self-test'])); assert res.ok and 'provisioned and verified' in res.text
    # Cleanup: unknown and unpublished entries are removed, the live published entry stays.
    (cache/'0').mkdir(); stale = cache/('f'*32); stale.mkdir(); (stale/'junk').write_text('x')
    assert sorted(run(r.gc())) == ['0', 'f'*32] and len(entries(cache)) == 1 and run(r.run('image.crop', ['--self-test'])).text.startswith('cached')

def test_dpt05_missing_transitive_dependency_fails_closure_check(env):
    ws, art, cache, cat = env
    helper = F.build_wheel(art, 'helperlib', '1.0', {'helperlib.py': 'def shout(s): return s.upper()\n'})
    tool = F.build_wheel(art, 'shout', '1.0', {'shout.py': 'import sys, helperlib\ndef main(): print(helperlib.shout(" ".join(sys.argv[1:])))\n'},
                         {'shout': 'shout:main'}, requires=['helperlib==1.0'])
    F.write_catalog(cat, {'partial': F.wheel_tool('shout', [tool], smoke=('ok',), output='OK'), 'full': F.wheel_tool('shout', [tool, helper], smoke=('ok',), output='OK')},
                    {'text.partial': ['partial'], 'text.full': ['full']})
    r = CapabilityResolver(cat, cache, ws)
    res = run(r.run('text.partial', ['x']))
    assert res.code == 'VERIFICATION_FAILED' and 'Dependency closure check failed' in res.text and 'helperlib' in res.text and entries(cache) == []
    res = run(r.run('text.full', ['hi'])); assert res.ok and 'HI' in res.text

def test_dpt06_smoke_failure_is_never_published(env):
    ws, art, cache, cat = env; whl = F.pngcrop_wheel(art)
    F.write_catalog(cat, {'pngcrop': F.wheel_tool('pngcrop', [whl], output='output the tool never prints')}, {'image.crop': ['pngcrop']})
    j = Journal(); res = run(CapabilityResolver(cat, cache, ws).run('image.crop', [], journal=j))
    assert res.code == 'VERIFICATION_FAILED' and 'smoke test failed' in res.text
    assert j.states[-2:] == ['SMOKE', 'FAILED'] and 'READY' not in j.states and entries(cache) == []

def test_dpt07_unapproved_source_or_origin_is_denied_without_any_request(env):
    ws, art, cache, cat = env; whl = F.pngcrop_wheel(art)
    with F.serve({'/files/'+whl.name: whl.read_bytes()}) as (base, log):
        remote = [{'source': f'{base}/files/{whl.name}', 'sha256': F.sha256(whl)}]
        def attempt(policy, approved):
            F.write_catalog(cat, {'pngcrop': F.wheel_tool('pngcrop', remote, output='self-test ok', approved=approved)}, {'image.crop': ['pngcrop']}, policy)
            j = Journal(); return run(CapabilityResolver(cat, cache, ws).run('image.crop', ['--self-test'], journal=j)), j
        res, j = attempt({}, True)  # policy offline
        body = json.loads(res.text)
        assert res.code == 'INSTALL_REQUIRED' and body['state'] == 'BLOCKED' and j.states[-2:] == ['PROPOSE', 'BLOCKED']
        assert body['proposal']['artifacts'] == [{'file': whl.name, **remote[0]}] and body['proposal']['license'] == 'MIT'
        assert attempt({'online': True, 'origins': [base]}, False)[0].code == 'INSTALL_REQUIRED'  # tool not approved
        res, j = attempt({'online': True, 'origins': ['https://files.pythonhosted.org']}, True)
        assert res.code == 'NETWORK_BLOCKED' and j.states[-1] == 'DENIED'
        assert log == [] and entries(cache) == []  # no request was made
        res, j = attempt({'online': True, 'origins': [base]}, True)
        assert res.ok and 'pngcrop self-test ok' in res.text and log == ['/files/'+whl.name]
    F.write_catalog(cat, {'p': F.wheel_tool('pngcrop', [{'source': 'http://pypi.example/pngcrop-1.0-py3-none-any.whl', 'sha256': F.sha256(whl)}])}, {'c': ['p']})
    with pytest.raises(ValueError, match='https'): CapabilityResolver(cat, cache, ws)

def test_redirects_followed_only_within_approved_origins_and_catalog_origins_restricted(env):
    ws, art, cache, cat = env; whl = F.pngcrop_wheel(art)
    with F.serve({}) as (other, other_log):
        routes = {}
        with F.serve(routes) as (base, log):
            routes |= {'/real/'+whl.name: whl.read_bytes(), '/moved/'+whl.name: ('redirect', '/real/'+whl.name),
                       '/away/'+whl.name: ('redirect', f'{other}/x/'+whl.name), '/loop/'+whl.name: ('redirect', '/loop/'+whl.name)}
            def attempt(path):
                F.write_catalog(cat, {'p': F.wheel_tool('pngcrop', [{'source': f'{base}/{path}/{whl.name}', 'sha256': F.sha256(whl)}], approved=True)},
                                {'image.crop': ['p']}, {'online': True, 'origins': [base]})
                return run(CapabilityResolver(cat, cache, ws).run('image.crop', ['--self-test']))
            assert attempt('moved').ok
            res = attempt('away'); assert res.code == 'NETWORK_BLOCKED' and other_log == []
            res = attempt('loop'); assert res.code == 'NETWORK_ERROR' and 'redirects' in res.text
            assert entries(cache) and all((e/'ready.json').is_file() for e in entries(cache))  # only the successful entry remains
    F.write_catalog(cat, {'p': F.wheel_tool('pngcrop', [whl])}, {'c': ['p']}, {'online': True, 'origins': ['https://mirror.example.com']})
    with pytest.raises(ValueError, match='not approved package origins'): CapabilityResolver(cat, cache, ws)
    F.write_catalog(cat, {'p': F.wheel_tool('pngcrop', [whl])}, {'c': ['p']}, {'online': True, 'origins': ['https://pypi.org', 'https://files.pythonhosted.org', 'https://registry.npmjs.org']})
    assert CapabilityResolver(cat, cache, ws).policy['online']

def test_dpt08_network_failure_timeout_and_cancellation_clean_up(env):
    ws, art, cache, cat = env; name = 'pngcrop-1.0-py3-none-any.whl'
    with F.serve({}, stall={'/slow/'+name}) as (base, log):
        tools = {'gone': F.wheel_tool('pngcrop', [{'source': f'{base}/gone/{name}', 'sha256': 'a'*64}], approved=True),
                 'slow': F.wheel_tool('pngcrop', [{'source': f'{base}/slow/{name}', 'sha256': 'a'*64}], approved=True)}
        F.write_catalog(cat, tools, {'a': ['gone'], 'b': ['slow']}, {'online': True, 'origins': [base]})
        r = CapabilityResolver(cat, cache, ws); r.download_timeout = 1
        assert run(r.run('a', [])).code == 'PACKAGE_UNAVAILABLE'
        t0 = time.monotonic(); res = run(r.run('b', []))
        assert res.code == 'NETWORK_ERROR' and 'did not finish' in res.text and time.monotonic()-t0 < 10 and entries(cache) == []
    crop_catalog(art, cat)
    async def cancel_during_install():
        r = CapabilityResolver(cat, cache, ws); j = Journal()
        task = asyncio.create_task(r.run('image.crop', ['--self-test'], journal=j))
        while 'INSTALL' not in j.states: await asyncio.sleep(0.01)
        await asyncio.sleep(0.3); task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert j.states[-1] == 'CANCELLED' and entries(cache) == []
        res = await r.run('image.crop', ['--self-test'])  # lock released, clean state
        assert res.ok and 'provisioned and verified' in res.text
    run(cancel_during_install())

# --- resolution order, alternatives, safe retry, structured detection ----------------------------------------
@POSIX
def test_resolution_order_installed_cache_alternative_then_provision(env, tmp_path):
    ws, art, cache, cat = env; whl = F.pngcrop_wheel(art)
    tools = {'pngcrop': F.wheel_tool('pngcrop', [whl], output='self-test ok'),
             'system-sh': {'install': 'installed', 'executable': 'sh', 'smoke': {'argv': ['-c', 'echo trusted-ok'], 'output': 'trusted-ok'}},
             'remote-only': F.wheel_tool('pngcrop', [{'source': 'https://files.example/'+whl.name, 'sha256': F.sha256(whl)}]),
             'other-os': F.wheel_tool('pngcrop', [whl], platforms=['plan9-mips'])}
    F.write_catalog(cat, tools, {'image.crop': ['pngcrop'], 'pref': ['pngcrop', 'system-sh'], 'alt': ['other-os', 'remote-only', 'pngcrop'], 'none': ['other-os', 'remote-only']})
    r = CapabilityResolver(cat, cache, ws)
    tool, _, _, how = run(r.resolve('pref'))
    assert (tool.id, how) == ('system-sh', 'installed')  # installed trusted alternative beats provisioning
    assert run(r.run('image.crop', ['--self-test'])).ok
    tool, _, _, how = run(r.resolve('pref'))
    assert (tool.id, how) == ('pngcrop', 'cache')  # verified cache of the primary beats an installed alternative
    j = Journal(); r2 = CapabilityResolver(cat, tmp_path/'cache2', ws)
    tool, _, _, how = run(r2.resolve('alt', j))
    assert (tool.id, how) == ('pngcrop', 'provisioned') and 'BLOCKED' in j.states  # unapproved primary -> approved alternative
    res = run(r2.run('none', []))
    body = json.loads(res.text)
    assert res.code == 'INCOMPATIBLE_PLATFORM' and [a['code'] for a in body['alternatives']] == ['INSTALL_REQUIRED']

@pytest.mark.parametrize('mode', MODES)
def test_run_command_provisions_missing_executable_and_retries_once(env, mode, tmp_path):
    ws, art, cache, cat = env; crop_catalog(art, cat); F.png_rgb(ws/'in.png', 4, 4, lambda x, y: (x, y, 0))
    async def case():
        s = State(tmp_path/'s.db')
        t = Tools(ws, executor(mode, ws), capability_resolver=CapabilityResolver(cat, cache, ws)); t.history_source = (s, 'rid', {})
        try:
            assert 'run_capability' in t.entries
            r = await t.invoke(Call('c1', 'run_command', {'argv': ['pngcrop', 'in.png', 'out.png', '0', '0', '2', '2']}))
            assert r.ok and 'provisioned and verified (pngcrop)' in r.text and (ws/'out.png').is_file()
            assert [p['state'] for p in s.provisioning('rid', 'c1')][-1] == 'EXECUTE'
            r = await t.invoke(Call('c2', 'run_command', {'argv': ['pngcrop', 'in.png', 'o2.png', '0', '0', '1', '1']}))
            assert r.ok and 'cached capability' in r.text
            r = await t.invoke(Call('c3', 'run_command', {'argv': ['nosuch-tool-xyz']}))
            assert r.code == 'DEPENDENCY_MISSING' and s.provisioning('rid', 'c3') == []  # not in the catalog: no guessing
        finally: await t.close(); s.close()
    run(case())

def test_failed_provisioning_is_attempted_once_no_install_loop(env, tmp_path):
    ws, art, cache, cat = env; whl = F.pngcrop_wheel(art)
    F.write_catalog(cat, {'pngcrop': F.wheel_tool('pngcrop', [{'source': str(whl), 'sha256': 'b'*64}])}, {'image.crop': ['pngcrop']})
    async def case():
        s = State(tmp_path/'s.db'); t = Tools(ws, Executor(ws, 'trusted-local'), capability_resolver=CapabilityResolver(cat, cache, ws)); t.history_source = (s, 'rid', {})
        try:
            r = await t.invoke(Call('c1', 'run_command', {'argv': ['pngcrop', 'x']}))
            assert r.code == 'VERIFICATION_FAILED' and [p['state'] for p in s.provisioning('rid', 'c1')].count('DISCOVER') == 1
        finally: await t.close(); s.close()
    run(case())

@POSIX
def test_ordinary_failures_are_not_treated_as_missing_dependencies(env, tmp_path):
    ws, art, cache, cat = env; crop_catalog(art, cat)
    (ws/'script.sh').write_text('#!/bin/sh\necho hi\n'); os.chmod(ws/'script.sh', 0o644)
    py = sys.executable
    cases = {'compile error': [py, '-c', 'def'], 'failing test': [py, '-c', 'assert False'],
             'import error naming the tool': [py, '-c', 'import pngcrop'],
             'stderr claiming the tool is missing': [py, '-c', 'import sys; print("pngcrop: command not found", file=sys.stderr); sys.exit(127)'],
             'shell 127': ['/bin/sh', '-c', 'pngcrop'], 'permission denied': ['./script.sh']}
    async def case():
        s = State(tmp_path/'s.db'); t = Tools(ws, Executor(ws, 'trusted-local'), capability_resolver=CapabilityResolver(cat, cache, ws)); t.history_source = (s, 'rid', {})
        try:
            for i, (what, argv) in enumerate(cases.items()):
                r = await t.invoke(Call(f'c{i}', 'run_command', {'argv': argv}))
                assert not r.ok and r.code != 'DEPENDENCY_MISSING', what
            assert s.provisioning('rid') == [] and entries(cache) == []
            assert (await t.invoke(Call('p', 'run_command', {'argv': ['./script.sh']}))).code == 'DENIED'
        finally: await t.close(); s.close()
    run(case())

# --- other ecosystems ---------------------------------------------------------------------------------------
def npm_tool(arts, **extra):
    return {'install': 'npm', 'executable': 'fixture-a', 'package': {'ecosystem': 'npm', 'name': 'fixture-a', 'version': '1.0.0'},
            'artifacts': [a if isinstance(a, dict) else {'source': str(a), 'sha512': F.sha512(a)} for a in arts], 'smoke': {'argv': ['smoke'], 'output': 'SMOKE'}} | extra

def npm_fixtures(art, marker):
    b = F.build_npm(art, 'fixture-b', '1.0.0', {'index.js': 'module.exports = s => s.toUpperCase()\n'},
                    scripts={'postinstall': f'node -e "require(\'fs\').writeFileSync({json.dumps(str(marker))}, \'ran\')"'})
    a = F.build_npm(art, 'fixture-a', '1.0.0', {'cli.js': '#!/usr/bin/env node\nconsole.log("fixture-a", require("fixture-b")(process.argv.slice(2).join(" ")))\n'},
                    bin={'fixture-a': 'cli.js'}, deps={'fixture-b': '^1.0.0'})
    return a, b

@pytest.mark.skipif(not NODE, reason='node and npm are not installed')
@pytest.mark.parametrize('mode', MODES)
def test_npm_tool_with_locked_closure_and_install_scripts_disabled(env, mode, tmp_path):
    ws, art, cache, cat = env; marker = tmp_path/'postinstall-ran'; a, b = npm_fixtures(art, marker)
    F.write_catalog(cat, {'full': npm_tool([b, a]), 'partial': npm_tool([a])}, {'text.upper': ['full'], 'text.partial': ['partial']})
    r = CapabilityResolver(cat, cache, ws, executor(mode, ws))
    res = run(r.run('text.upper', ['hello'])); assert res.ok and 'fixture-a HELLO' in res.text, res.text
    assert not marker.exists()  # dependency install scripts never run
    res = run(r.run('text.partial', ['x'])); assert res.code == 'VERIFICATION_FAILED' and 'closure incomplete' in res.text
    assert run(r.run('text.upper', ['again'])).text.startswith('cached capability')

@POSIX
@pytest.mark.parametrize('mode', MODES)
def test_native_archive_tool_and_unsafe_archives_rejected(env, mode):
    ws, art, cache, cat = env
    good = F.build_archive(art, 'hello-1.0-linux.tar.gz', {'hello-1.0/bin/hello': ('#!/bin/sh\necho "hello native $*"\n', 0o755), 'hello-1.0/README': ('x', 0o644)})
    evil = F.build_archive(art, 'evil-1.0.tar.gz', {'../escape.sh': ('#!/bin/sh\n', 0o755)})
    def tool(p, path): return {'install': 'archive', 'executable': 'hello', 'package': {'ecosystem': 'archive', 'name': 'hello', 'version': '1.0'},
                               'artifacts': [{'source': str(p), 'sha256': F.sha256(p)}], 'path': path, 'smoke': {'argv': ['smoke'], 'output': 'hello native smoke'}}
    F.write_catalog(cat, {'hello': tool(good, 'hello-1.0/bin/hello'), 'evil': tool(evil, 'escape.sh')}, {'demo.hello': ['hello'], 'demo.evil': ['evil']})
    r = CapabilityResolver(cat, cache, ws, executor(mode, ws))
    res = run(r.run('demo.hello', ['world'])); assert res.ok and 'hello native world' in res.text, res.text
    res = run(r.run('demo.evil', [])); assert res.code == 'VERIFICATION_FAILED' and 'unsafe or invalid archive' in res.text
    assert not list(cache.parent.rglob('escape.sh'))

# --- catalog protection, isolation of the catalog, crash recovery -------------------------------------------
def test_catalog_is_operator_controlled(env):
    ws, art, cache, cat = env; whl = F.pngcrop_wheel(art); tools = {'pngcrop': F.wheel_tool('pngcrop', [whl])}; caps = {'image.crop': ['pngcrop']}
    with pytest.raises(ValueError, match='outside workspace'): CapabilityResolver(F.write_catalog(ws/'cat.json', tools, caps), cache, ws)
    with pytest.raises(ValueError, match='outside workspace'): CapabilityResolver(F.write_catalog(cat, tools, caps), ws/'cache', ws)
    with pytest.raises(ValueError, match='outside the workspace'): CapabilityResolver(F.write_catalog(cat, {'pngcrop': F.wheel_tool('pngcrop', [F.pngcrop_wheel(ws)])}, caps), cache, ws)
    with pytest.raises(ValueError, match='must list'): CapabilityResolver(F.write_catalog(cat, tools, {'image.crop': ['undefined-tool']}), cache, ws)
    F.write_catalog(cat, tools, caps)
    if os.name != 'nt':
        os.chmod(cat, 0o666)
        with pytest.raises(ValueError, match='world-writable'): CapabilityResolver(cat, cache, ws)
        os.chmod(cat, 0o600)
    before = cat.read_bytes()
    async def case():
        t = Tools(ws, Executor(ws, 'trusted-local'), capability_resolver=CapabilityResolver(cat, cache, ws))
        try:
            r = await t.invoke(Call('w', 'write_file', {'path': str(cat), 'content': '{}', 'expected_sha256': F.sha256(cat)}))
            assert not r.ok and r.code in ('DENIED', 'INVALID_ARGUMENT')
            assert 'run_capability' in t.entries and t.entries['run_capability'][0]['schema']['properties']['capability']['enum'] == ['image.crop']
        finally: await t.close()
    run(case()); assert cat.read_bytes() == before

def test_sandboxed_commands_cannot_read_or_change_the_catalog_or_cache(env):
    ws, art, cache, cat = env; crop_catalog(art, cat)
    async def case():
        t = Tools(ws, executor('sandbox', ws), capability_resolver=CapabilityResolver(cat, cache, ws))
        try:
            assert (await t.invoke(Call('p', 'run_capability', {'capability': 'image.crop', 'argv': ['--self-test']}))).ok
            [entry] = entries(cache)
            r = await t.invoke(Call('c', 'run_command', {'argv': ['/bin/sh', '-c', f'cat {cat}; echo x > {cat}; touch {entry}/tool/x; echo done']}))
            assert 'pngcrop' not in r.text.split('\n', 1)[1] and r.text.rstrip().endswith('done')
            assert not (entry/'tool'/'x').exists() and json.loads(cat.read_text())['version'] == 2
        finally: await t.close()
    run(case())

class Crash(BaseException): pass

@pytest.mark.parametrize('crash_after,status,outcome', [('READY', 'paused', 'NOT_APPLIED'), ('EXECUTE', 'recovery_required', 'UNKNOWN')])
def test_crash_recovery_uses_the_provisioning_journal(env, tmp_path, crash_after, status, outcome):
    ws, art, cache, cat = env; crop_catalog(art, cat); F.png_rgb(ws/'in.png', 4, 4, lambda x, y: (x, y, 0))
    fx = tmp_path/'f.json'
    fx.write_text(json.dumps([{'calls': [{'id': 'c1', 'name': 'run_command', 'arguments': {'argv': ['pngcrop', 'in.png', 'out.png', '0', '0', '2', '2']}}]}, {'text': 'done'}]))
    def tools(): return Tools(ws, Executor(ws, 'trusted-local'), capability_resolver=CapabilityResolver(cat, cache, ws), blobs=tmp_path/'blobs')
    async def case():
        s = State(tmp_path/'s.db'); real = s.provision
        def provision(rid, cid, state, detail):
            real(rid, cid, state, detail)
            if state == crash_after: raise Crash()  # process death right after this durable record
        s.provision = provision; t = tools()
        try:
            k = Kernel(FixtureProvider(str(fx)), t, s); rid = k.create('crop')
            with pytest.raises(Crash): await k.run(rid)
        finally: await t.close()
        s.provision = real; t2 = tools()
        try:
            k2 = Kernel(FixtureProvider(str(fx)), t2, s)
            assert k2.recover(rid)[0] == status and [a['status'] for a in s.actions(rid)] == [outcome]
            if status == 'paused':
                await k2.run(rid)  # resumes with the model; nothing is replayed automatically
                assert len(s.actions(rid)) == 1
            assert not (ws/'out.png').exists()
        finally: await t2.close(); s.close()
    run(case())

@pytest.mark.skipif(not shutil.which('pgrep') or os.name == 'nt', reason='needs pgrep (POSIX)')
def test_process_killed_mid_install_is_recovered_by_next_run(env):
    ws, art, cache, cat = env; crop_catalog(art, cat)
    code = (f'import asyncio,sys; sys.path.insert(0,{str(SRC)!r}); from agent_harness.capabilities import CapabilityResolver as R; '
            f'asyncio.run(R({str(cat)!r},{str(cache)!r},{str(ws)!r}).run("image.crop",["--self-test"]))')
    p = subprocess.Popen([sys.executable, '-c', code]); deadline = time.monotonic()+60
    while not list(cache.glob('*/tool')) and time.monotonic() < deadline: time.sleep(0.01)
    os.kill(p.pid, signal.SIGKILL); p.wait()
    [entry] = entries(cache); assert not (entry/'ready.json').exists()
    # trusted-local installers run in their own session and outlive a killed parent (sandbox: bwrap --die-with-parent).
    while subprocess.run(['pgrep', '-f', str(cache)], capture_output=True).returncode == 0 and time.monotonic() < deadline+60: time.sleep(0.1)
    res = run(CapabilityResolver(cat, cache, ws).run('image.crop', ['--self-test']))
    assert res.ok and 'provisioned and verified' in res.text

# --- discovery and exact locking against local registries -------------------------------------------------
def test_lock_pypi_resolves_exact_hashed_closure_then_provisions_online(env):
    ws, art, cache, cat = env
    old = F.build_wheel(art, 'helperlib', '0.9', {'helperlib.py': 'def shout(s): return "old"\n'})
    helper = F.build_wheel(art, 'helperlib', '1.0', {'helperlib.py': 'def shout(s): return s.upper()\n'})
    tool = F.build_wheel(art, 'shout', '1.0', {'shout.py': 'import sys, helperlib\ndef main(): print(helperlib.shout(" ".join(sys.argv[1:])))\n'},
                         {'shout': 'shout:main'}, requires=['helperlib>=1.0'])
    def page(*ws_): return ('<!DOCTYPE html><html><body>'+''.join(f'<a href="/files/{w.name}#sha256={F.sha256(w)}">{w.name}</a>' for w in ws_)+'</body></html>').encode()
    routes = {'/simple/shout/': page(tool), '/simple/helperlib/': page(old, helper)} | {f'/files/{w.name}': w.read_bytes() for w in (old, helper, tool)}
    with F.serve(routes) as (base, log):
        entry = run(lock_pypi(['shout==1.0'], base+'/simple'))
        assert entry['package'] == {'ecosystem': 'pypi', 'name': 'shout', 'version': '1.0'}
        assert sorted((a['name'], a['version'], a['sha256']) for a in entry['artifacts']) == sorted([('helperlib', '1.0', F.sha256(helper)), ('shout', '1.0', F.sha256(tool))])
        entry |= {'executable': 'shout', 'smoke': {'argv': ['ok'], 'output': 'OK'}, 'approved': True}
        F.write_catalog(cat, {'shout': entry}, {'text.shout': ['shout']}, {'online': True, 'origins': [base]})
        res = run(CapabilityResolver(cat, cache, ws).run('text.shout', ['locked']))
        assert res.ok and 'LOCKED' in res.text
        with pytest.raises(Exception, match='PACKAGE_UNAVAILABLE|No matching'): run(lock_pypi(['doesnotexist==1'], base+'/simple'))

@pytest.mark.skipif(not NODE, reason='node and npm are not installed')
def test_lock_npm_resolves_exact_integrity_closure_then_provisions_online(env, tmp_path):
    ws, art, cache, cat = env; a, b = npm_fixtures(art, tmp_path/'m')
    routes = {}
    with F.serve(routes) as (base, log):  # routes are read per request, so they can name the live port
        def packument(p, name, extra):
            sri = 'sha512-'+base64.b64encode(bytes.fromhex(F.sha512(p))).decode()
            return json.dumps({'name': name, 'dist-tags': {'latest': '1.0.0'}, 'versions': {'1.0.0': {'name': name, 'version': '1.0.0', **extra,
                               'dist': {'tarball': f'{base}/tarballs/{p.name}', 'integrity': sri}}}}).encode()
        routes |= {'/fixture-a': packument(a, 'fixture-a', {'bin': {'fixture-a': 'cli.js'}, 'dependencies': {'fixture-b': '^1.0.0'}}),
                   '/fixture-b': packument(b, 'fixture-b', {}), f'/tarballs/{a.name}': a.read_bytes(), f'/tarballs/{b.name}': b.read_bytes()}
        entry = run(lock_npm('fixture-a@1.0.0', base))
        assert entry['package'] == {'ecosystem': 'npm', 'name': 'fixture-a', 'version': '1.0.0'}
        assert sorted((x['name'], x['sha512']) for x in entry['artifacts']) == sorted([('fixture-a', F.sha512(a)), ('fixture-b', F.sha512(b))])
        F.write_catalog(cat, {'up': npm_tool(entry['artifacts'], approved=True)}, {'text.upper': ['up']}, {'online': True, 'origins': [base]})
        res = run(CapabilityResolver(cat, cache, ws).run('text.upper', ['online']))
        assert res.ok and 'fixture-a ONLINE' in res.text, res.text

# --- vision without CV libraries and the end-to-end crop task ----------------------------------------------
def test_image_understanding_needs_no_cv_library(tmp_path):
    ws = tmp_path/'ws'; ws.mkdir(); F.png_rgb(ws/'shot.png', 8, 8, lambda x, y: (x*30, y*30, 0))
    code = ('import asyncio,sys,json; sys.modules["PIL"]=None; sys.modules["cv2"]=None; sys.modules["numpy"]=None\n'
            f'sys.path.insert(0,{str(SRC)!r})\nfrom agent_harness.tools import Tools\nfrom agent_harness.types import Call\nimport agent_harness.kernel, agent_harness.providers\n'
            f'async def m():\n t=Tools({str(ws)!r}); r=await t.invoke(Call("i","read_image",{{"path":"shot.png"}})); await t.close(); return r\n'
            'r=asyncio.run(m()); print(json.dumps({"ok":r.ok,"mime":r.image["mime"],"n":len(r.image["data"])}))')
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout); assert got['ok'] and got['mime'] == 'image/png' and got['n'] > 0
    deps = (SRC.parent/'pyproject.toml').read_text().lower()
    assert not any(x in deps for x in ('pillow', 'opencv', 'numpy'))

VALIDATOR = '/usr/bin/python3'
VALIDATE = ('import sys,json; from PIL import Image; im=Image.open(sys.argv[1]).convert("RGB"); w,h=im.size; '
            'print(json.dumps({"size":[w,h],"format":Image.open(sys.argv[1]).format,"px":[list(im.getpixel((x,y))) for y in range(h) for x in range(w)]}))')
def pixel(x, y): return (x*7 % 256, y*11 % 256, (x+y) % 256)

def independent_validator():
    if not os.path.exists(VALIDATOR) or subprocess.run([VALIDATOR, '-c', 'import PIL'], capture_output=True).returncode:
        pytest.skip('independent validator (system python3 with Pillow) unavailable')

@pytest.mark.parametrize('mode', MODES)
def test_image_crop_task_provisions_missing_utility_and_output_is_independently_valid(env, mode, tmp_path):
    ws, art, cache, cat = env; independent_validator(); crop_catalog(art, cat)
    assert importlib.util.find_spec('PIL') is None and importlib.util.find_spec('cv2') is None  # not in the agent runtime
    assert shutil.which('pngcrop') is None  # the utility is initially unavailable
    F.png_rgb(ws/'photo.png', 40, 30, pixel)
    turns = [{'calls': [{'id': 'c1', 'name': 'run_command', 'arguments': {'argv': ['pngcrop', 'photo.png', 'crop.png', '8', '4', '16', '12']}}]},
             {'calls': [{'id': 'c2', 'name': 'read_image', 'arguments': {'path': 'crop.png'}}]}, {'text': 'Cropped to 16x12 at (8,4).'}]
    fx = tmp_path/'f.json'; fx.write_text(json.dumps(turns))
    async def case():
        s = State(tmp_path/'s.db'); t = Tools(ws, executor(mode, ws), capability_resolver=CapabilityResolver(cat, cache, ws), blobs=tmp_path/'blobs')
        try:
            k = Kernel(FixtureProvider(str(fx)), t, s); rid = k.create('Crop photo.png to the 16x12 region at (8,4) and save crop.png')
            status, data = await k.run(rid)
            return status, s.actions(rid), [p['state'] for p in s.provisioning(rid)]
        finally: await t.close(); s.close()
    status, actions, states = run(case())
    assert status == 'unverified' and [(a['name'], a['ok']) for a in actions] == [('run_command', 1), ('read_image', 1)]
    assert states == ['DISCOVER', 'PROBE', 'SELECT', 'APPROVE', 'DOWNLOAD', 'VERIFY', 'INSTALL', 'SMOKE', 'READY', 'EXECUTE']
    out = subprocess.run([VALIDATOR, '-c', VALIDATE, str(ws/'crop.png')], capture_output=True, text=True, timeout=60)
    got = json.loads(out.stdout)
    assert got['size'] == [16, 12] and got['format'] == 'PNG'
    assert got['px'] == [list(pixel(8+x, 4+y)) for y in range(12) for x in range(16)]

# --- signatures and attestations at lock time ----------------------------------------------------------------
SIGLIBS = pytest.mark.skipif(not (importlib.util.find_spec('cryptography') and importlib.util.find_spec('pypi_attestations')), reason='optional extra "signatures" not installed')

@SIGLIBS
def test_npm_registry_signatures_are_verified_and_tampering_or_expired_keys_rejected(tmp_path):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1()); other = ec.generate_private_key(ec.SECP256R1())
    der = lambda k: base64.b64encode(k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    tgz = tmp_path/'a.tgz'; tgz.write_bytes(b'tarball bytes'); sha = F.sha512(tgz); sri = 'sha512-'+base64.b64encode(bytes.fromhex(sha)).decode()
    sign = lambda k, msg: base64.b64encode(k.sign(msg.encode(), ec.ECDSA(hashes.SHA256()))).decode()
    def packument(sig_key, keyid='SHA256:test', published='2025-01-01T00:00:00.000Z'):
        return json.dumps({'name': '@scope/a', 'time': {'1.0.0': published}, 'versions': {'1.0.0': {'dist': {'integrity': sri,
                           'signatures': [{'keyid': keyid, 'sig': sign(sig_key, f'@scope/a@1.0.0:{sri}')}]}}}}).encode()
    keys = json.dumps({'keys': [{'keyid': 'SHA256:test', 'keytype': 'ecdsa-sha2-nistp256', 'expires': '2026-01-01T00:00:00.000Z', 'key': der(key)}]}).encode()
    art = lambda: [{'name': '@scope/a', 'version': '1.0.0', 'sha512': sha}]
    for body, ok in ((packument(key), True), (packument(other), False), (packument(key, published='2026-06-01T00:00:00.000Z'), False), (packument(key, keyid='SHA256:unknown'), False)):
        with F.serve({'/-/npm/v1/keys': keys, '/@scope%2Fa': body}) as (base, _):
            if ok: assert run(verify_npm_signatures(base, art()))[0]['signature'] == {'type': 'npm-registry', 'keyid': 'SHA256:test', 'verified': True}
            else:
                with pytest.raises(ProvisionError, match='no valid registry signature'): run(verify_npm_signatures(base, art()))
    with F.serve({'/-/npm/v1/keys': keys, '/@scope%2Fa': packument(key)}) as (base, _):  # lock and registry disagree on the bytes
        with pytest.raises(ProvisionError, match='integrity does not match'): run(verify_npm_signatures(base, [{'name': '@scope/a', 'version': '1.0.0', 'sha512': '00'*64}]))

@SIGLIBS
def test_pep740_checks_cross_check_the_index_and_fail_closed_on_bad_provenance(tmp_path):
    good = {'filename': 'tool-1.0-py3-none-any.whl', 'hashes': {'sha256': 'ab'*32}}
    a = lambda: [{'name': 'Tool_Name', 'file': 'tool-1.0-py3-none-any.whl', 'sha256': 'ab'*32}]
    def files(**extra): return json.dumps({'files': [good | extra]}).encode()
    with F.serve({'/simple/tool-name/': files(provenance=None)}) as (base, _):
        assert run(verify_pypi_attestations(base+'/simple', a()))[0]['attestation'] == {'type': 'pep740', 'status': 'none published'}
    with F.serve({'/simple/tool-name/': json.dumps({'files': [good | {'hashes': {'sha256': 'cd'*32}}]}).encode()}) as (base, _):
        with pytest.raises(ProvisionError, match='locked sha256'): run(verify_pypi_attestations(base+'/simple', a()))
    routes = {}
    with F.serve(routes) as (base, _):
        routes |= {'/simple/tool-name/': files(provenance=base+'/prov'), '/prov': b'{"version": 1, "attestation_bundles": []}'}
        with pytest.raises(ProvisionError, match='no attestations'): run(verify_pypi_attestations(base+'/simple', a()))
        routes['/prov'] = b'{"not": "provenance"}'
        with pytest.raises(ProvisionError, match='did not verify'): run(verify_pypi_attestations(base+'/simple', a()))
        routes['/simple/tool-name/'] = files(provenance='https://elsewhere.example/prov')
        with pytest.raises(ProvisionError, match='another origin'): run(verify_pypi_attestations(base+'/simple', a()))

@pytest.mark.skipif(not shutil.which('sh'), reason='needs sh')
def test_tools_get_a_throwaway_home_outside_the_cache(env):
    ws, art, cache, cat = env
    smoke = {'argv': ['-c', 'mkdir -p "$HOME/.rustup" && echo ok'], 'output': 'ok'}  # e.g. rustup proxies on CI images
    F.write_catalog(cat, {'shell': {'install': 'installed', 'executable': 'sh', 'smoke': smoke}}, {'shell.run': ['shell']})
    res = run(CapabilityResolver(cat, cache, ws).run('shell.run', ['-c', 'mkdir -p "$HOME/.cache" && echo "home=$HOME"']))
    assert res.ok and 'home=' in res.text
    home = res.text.split('home=')[1].strip()
    assert not home.startswith(str(cache)) and not Path(home).exists() and not [p for p in cache.rglob('.*')] if cache.exists() else True
