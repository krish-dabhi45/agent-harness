# P2.4 repository synchronization (I01-I03 subset): incremental index driven by real inotify events, agent-edit
# notification, reconciliation (restart, overflow, ignore changes), .gitignore semantics checked against git itself,
# dependency records and transactional consistency. Linux-only tests are skipped (not passed) elsewhere.
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
import pytest
from agent_harness.ide import Service
from agent_harness.index import CodeIndex
from agent_harness.index import Ignore
from agent_harness.tools import Tools
from agent_harness.tools import workspace_path
from agent_harness.types import Call
from agent_harness.types import Turn
from test_core import Scripted

LINUX = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='inotify watcher is Linux-only')

def make(tmp_path, files=None, **kw):
    root = tmp_path/'ws'; root.mkdir(exist_ok=True)
    for k, v in (files or {}).items():
        (root/k).parent.mkdir(parents=True, exist_ok=True); (root/k).write_text(v)
    root = root.resolve()
    return root, CodeIndex(root, tmp_path/'index.db', lambda r: workspace_path(root, r), **kw)

def rows(idx, sql, *a):
    with idx.connect() as db: return db.execute(sql, a).fetchall()
def paths(idx): return sorted(p for (p,) in rows(idx, 'SELECT path FROM files'))

def until(cond, timeout=5.0):
    end = time.monotonic()+timeout
    while time.monotonic() < end:
        if cond(): return True
        time.sleep(0.01)
    return cond()

class WalkSpy:
    """Counts full-tree walks (top == '') to prove the query path does not enumerate the tree."""
    def __init__(self, monkeypatch):
        self.full = 0; real = CodeIndex._walk; spy = self
        def walk(self_, top, max_files):
            spy.full += top == ''
            return real(self_, top, max_files)
        monkeypatch.setattr(CodeIndex, '_walk', walk)

def test_gitignore_semantics_match_git_check_ignore(tmp_path):
    if not shutil.which('git'): pytest.skip('git not installed')
    root = tmp_path/'repo'; root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    (root/'.gitignore').write_text('# comment\n*.log\n!keep.log\n/build/\ndocs/**/*.tmp\n**/cache\nsecret[0-9].txt\nfoo/*\n!foo/keep.py\n\\#hash.py\ntrailing.py   \nempty/\n')
    (root/'sub').mkdir(); (root/'sub'/'.gitignore').write_text('*.py\n!ok.py\n/anchored.txt\n')
    (root/'.git'/'info'/'exclude').write_text('excluded_by_info.md\n')
    cases = [('a.log', False), ('keep.log', False), ('x/keep.log', False), ('build', True), ('x/build', True), ('build/a.py', False),
             ('docs/a/b/c.tmp', False), ('docs/c.tmp', False), ('cache', True), ('a/b/cache', True), ('secret1.txt', False), ('secretx.txt', False),
             ('foo/a.py', False), ('foo/keep.py', False), ('foo/sub/x.py', False), ('#hash.py', False), ('trailing.py', False), ('empty', True), ('empty', False),
             ('sub/x.py', False), ('sub/ok.py', False), ('sub/deep/x.py', False), ('sub/anchored.txt', False), ('sub/deep/anchored.txt', False),
             ('excluded_by_info.md', False), ('plain.py', False), ('x/y/secret2.txt', False)]
    ig = Ignore(root); ig.load_dir(''); ig.load_dir('sub')
    for rel, is_dir in cases:
        p = root/rel
        if is_dir: p.mkdir(parents=True, exist_ok=True)
        else: p.parent.mkdir(parents=True, exist_ok=True); p.write_text('x') if not p.exists() else None
    for rel, is_dir in cases:
        if (root/rel).is_dir() != is_dir: continue  # 'empty' exists only as a directory
        git = subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', '--no-index', rel+('/' if is_dir else '')]).returncode == 0
        assert ig.ignored(rel, is_dir) == git, (rel, is_dir, git)

@LINUX
def test_watcher_applies_create_modify_delete_rename_without_full_walks(tmp_path, monkeypatch):
    root, idx = make(tmp_path, {'pkg/a.py': 'def alpha(): pass\n', 'b.py': 'import pkg.a\n'})
    idx.start(); spy = WalkSpy(monkeypatch)
    try:
        f = idx.sync(); assert f['mode'] == 'watch' and paths(idx) == ['b.py', 'pkg/a.py'] and spy.full == 1  # start-up reconciliation
        (root/'pkg'/'new.py').write_text('class Fresh: pass\n')
        assert until(lambda: idx.sync() and idx.symbols('Fresh'))
        (root/'pkg'/'a.py').write_text('def omega(): pass\n')
        assert until(lambda: idx.sync() and idx.symbols('omega') and not idx.symbols('alpha'))
        (root/'pkg'/'new.py').rename(root/'pkg'/'renamed.py')
        assert until(lambda: idx.sync() and [s['path'] for s in idx.symbols('Fresh')] == ['pkg/renamed.py'])
        (root/'pkg').rename(root/'lib')  # directory rename: old rows removed, subtree indexed and watched
        assert until(lambda: idx.sync() and paths(idx) == ['b.py', 'lib/a.py', 'lib/renamed.py'])
        (root/'lib'/'later.py').write_text('def later(): pass\n')  # inside the renamed directory: needs the new watch
        assert until(lambda: idx.sync() and idx.symbols('later'))
        (root/'lib'/'a.py').unlink()
        assert until(lambda: idx.sync() and not idx.symbols('omega') and not idx.search('omega'))
        assert spy.full == 1  # every change above was applied without enumerating the tree
        fresh = idx.sync(); assert fresh['pending_paths'] == 0 and not fresh['reconcile_required'] and fresh['generation'] > 1
    finally: idx.close()

def test_agent_edits_notify_index_directly_and_query_path_never_walks(tmp_path, monkeypatch):
    root, idx = make(tmp_path, {'a.py': 'def alpha(): pass\n'})
    async def case():
        t = Tools(root, index=idx)  # index never started: no watcher, only direct notification
        spy = WalkSpy(monkeypatch)
        try:
            first = json.loads((await t.invoke(Call('s', 'find_symbol', {'name': 'alpha'}))).text)
            assert first['matches'][0]['path'] == 'a.py' and spy.full == 1
            sha = hashlib.sha256((root/'a.py').read_bytes()).hexdigest()
            r = await t.invoke(Call('e', 'edit_file', {'path': 'a.py', 'old_text': 'alpha', 'new_text': 'beta', 'expected_sha256': sha}))
            assert r.ok
            out = json.loads((await t.invoke(Call('s2', 'find_symbol', {'name': 'beta'}))).text)
            assert out['matches'][0]['path'] == 'a.py' and out['index']['applied']['changed'] == 1 and spy.full == 1
            for i in range(20): await t.invoke(Call(f'q{i}', 'index_search', {'query': 'beta'}))
            assert spy.full == 1
        finally: await t.close()
    asyncio.run(case())

def test_restart_and_missed_events_are_reconciled_including_racy_same_size_edits(tmp_path):
    root, idx = make(tmp_path, {'a.py': 'def alpha(): return 1\n', 'b.py': 'x = 1\n'})
    idx.sync(); idx.close()
    # While no service runs: same-size edit (stat-equal sizes), deletion, creation.
    (root/'a.py').write_text('def gamma(): return 2\n'); (root/'b.py').unlink(); (root/'c.py').write_text('def c(): pass\n')
    _, idx2 = make(tmp_path)
    s = idx2.sync()['applied']
    assert s['changed'] == 2 and s['deleted'] == 1 and idx2.symbols('gamma') and not idx2.symbols('alpha') and paths(idx2) == ['a.py', 'c.py']

@LINUX
def test_overflow_and_ignore_policy_changes_trigger_reconciliation(tmp_path):
    root, idx = make(tmp_path, {'a.py': 'def alpha(): pass\n', 'gen/out.py': 'def generated(): pass\n'})
    idx.start()
    try:
        idx.sync(); assert idx.symbols('generated')
        (root/'.gitignore').write_text('gen/\n')
        assert until(lambda: idx.sync() and not idx.symbols('generated'))  # newly ignored rows purged
        (root/'.gitignore').write_text('')
        assert until(lambda: idx.sync() and idx.symbols('generated'))
        time.sleep(0.3); idx.sync(); assert idx.freshness()['pending_paths'] == 0  # drain late duplicate events first
        idx.watcher._drop('')  # lose the root watch, then simulate the kernel's queue overflow signal
        (root/'missed.py').write_text('def missed(): pass\n')
        time.sleep(0.2); idx.sync(); assert not idx.symbols('missed')
        idx.watcher.on_overflow(); f = idx.freshness(); assert f['reconcile_required'] and 'overflow' in f['note']
        assert idx.sync() and idx.symbols('missed')
    finally: idx.close()
    # Operator exclusion changed between service runs: purged at start-up, and it cannot be re-included.
    (root/'.gitignore').write_text('!gen/\n')
    _, idx2 = make(tmp_path, exclude=['gen/'])
    idx2.sync(); assert not idx2.symbols('generated') and idx2.symbols('alpha')

def test_policy_denied_hidden_and_ignored_paths_are_never_indexed_even_when_notified(tmp_path):
    root, idx = make(tmp_path, {'ok.py': 'TOKEN_OK = 1\n', '.gitignore': 'ignored.py\n'})
    for rel in ('.env', 'node_modules/x.js', 'id_rsa', 'key.pem', 'ignored.py', '.hidden/x.py', 'sub/.env.local'):
        (root/rel).parent.mkdir(parents=True, exist_ok=True); (root/rel).write_text('SECRET_VALUE = 1\n')
    (root/'link.py').symlink_to(root/'ok.py')
    idx.sync()
    idx.notify(['.env', 'node_modules/x.js', 'id_rsa', 'key.pem', 'ignored.py', '.hidden/x.py', 'sub/.env.local', 'link.py', str(root/'..'/'outside.py'), '../escape.py'])
    idx.sync()
    assert paths(idx) == ['ok.py'] and not idx.search('SECRET_VALUE')

def test_dependency_records_resolve_and_are_invalidated_incrementally(tmp_path):
    root, idx = make(tmp_path, {'app/main.py': 'import os\nfrom app import util\nfrom .models import User\n', 'app/__init__.py': '',
                                'app/util.py': 'def helper(): pass\n', 'web/index.ts': "import {x} from './lib'\nconst r = require('../app/data.js')\nimport React from 'react'\nexport function render() {}\n",
                                'web/lib/index.ts': 'export const x = 1\nexport interface Shape {}\n'})
    idx.sync()
    deps = idx.dependencies('app/main.py')
    assert {(d['target'], d['resolved']) for d in deps['imports']} >= {('os', None), ('app', 'app/__init__.py'), ('.models', None)}
    assert [d['path'] for d in idx.dependencies('web/lib/index.ts')['imported_by']] == ['web/index.ts']
    assert {d['target']: d['resolved'] for d in idx.dependencies('web/index.ts')['imports']} == {'./lib': 'web/lib/index.ts', '../app/data.js': None, 'react': None}
    assert {s['name'] for s in idx.symbols('Shape')+idx.symbols('render')} == {'Shape', 'render'}
    # Creating the imported files later resolves the existing records; deleting them invalidates again.
    (root/'app'/'models.py').write_text('class User: pass\n'); (root/'app'/'data.js').write_text('module.exports = 1\n')
    idx.notify(['app/models.py', 'app/data.js']); idx.sync()
    assert [d['path'] for d in idx.dependencies('app/models.py')['imported_by']] == ['app/main.py']
    assert [d['path'] for d in idx.dependencies('app/data.js')['imported_by']] == ['web/index.ts']
    (root/'app'/'models.py').unlink(); idx.notify(['app/models.py']); idx.sync()
    assert ('.models', None) in {(d['target'], d['resolved']) for d in idx.dependencies('app/main.py')['imports']}

def test_failed_batch_commits_nothing_and_is_retried(tmp_path, monkeypatch):
    root, idx = make(tmp_path, {'a.py': 'def alpha(): pass\n'})
    idx.sync(); before = idx.freshness()['generation']
    (root/'a.py').write_text('def beta(): pass\n'); (root/'b.py').write_text('def bee(): pass\n'); idx.notify(['a.py', 'b.py'])
    real = CodeIndex._index; calls = []
    def boom(self, db, rel, old, now):
        calls.append(rel)
        if len(calls) == 2: raise OSError('injected failure mid-batch')
        return real(self, db, rel, old, now)
    monkeypatch.setattr(CodeIndex, '_index', boom)
    with pytest.raises(OSError): idx.sync()
    assert idx.symbols('alpha') and not idx.symbols('beta') and not idx.symbols('bee') and idx.freshness()['generation'] == before
    monkeypatch.setattr(CodeIndex, '_index', real)
    idx.sync(); assert idx.symbols('beta') and idx.symbols('bee') and not idx.symbols('alpha')

@LINUX
def test_burst_of_changes_converges_to_the_same_state_as_a_full_rebuild(tmp_path):
    root, idx = make(tmp_path, {f'm{i}.py': f'def f{i}(): pass\n' for i in range(300)})
    idx.start()
    try:
        idx.sync()
        for i in range(300):
            if i % 3 == 0: (root/f'm{i}.py').write_text(f'def g{i}(): pass\n')
            elif i % 3 == 1: (root/f'm{i}.py').unlink()
            else: (root/f'm{i}.py').rename(root/f'r{i}.py')
        for i in range(100): (root/'new'/f'n{i}').mkdir(parents=True); (root/'new'/f'n{i}'/'x.py').write_text(f'def n{i}(): pass\n')
        fresh = CodeIndex(root, tmp_path/'fresh.db', lambda r: workspace_path(root, r)); fresh.sync()
        q = 'SELECT path,hash FROM files ORDER BY path'
        assert until(lambda: idx.sync() and rows(idx, q) == rows(fresh, q), timeout=15)
        q2 = 'SELECT path,name,kind,line FROM symbols ORDER BY path,name'
        assert rows(idx, q2) == rows(fresh, q2)
    finally: idx.close()

def test_poll_mode_reconciles_in_the_background(tmp_path):
    root, idx = make(tmp_path, {'a.py': 'def alpha(): pass\n'}, poll_interval=0.2)
    assert idx.start(watch=False) == 'poll'
    try:
        idx.sync(); (root/'b.py').write_text('def polled(): pass\n')
        assert until(lambda: bool(rows(idx, "SELECT 1 FROM symbols WHERE name='polled'")), timeout=5)  # no query needed
    finally: idx.close()

@pytest.mark.parametrize('source', ['core.excludesFile', 'xdg default'])
def test_global_git_excludes_file_matches_git_check_ignore(tmp_path, monkeypatch, source):
    if not shutil.which('git'): pytest.skip('git not installed')
    cfg, glob = tmp_path/'gitconfig', tmp_path/'global-ignore'
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(cfg)); monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1'); monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path/'xdg'))
    if source == 'xdg default': glob = tmp_path/'xdg'/'git'/'ignore'; glob.parent.mkdir(parents=True); cfg.write_text('')
    else: cfg.write_text(f'[core]\n\texcludesFile = {glob.as_posix()}\n')  # backslashes are escapes in git config
    glob.write_text('*.secret.py\nscratch/\n!keep.secret.py\n')
    root, idx = make(tmp_path, {'a.secret.py': 'G = 1\n', 'keep.secret.py': 'K = 1\n', 'scratch/x.py': 'S = 1\n', 'ok.py': 'O = 1\n', '.gitignore': '!scratch/\n'})
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    _, idx = make(tmp_path)  # read the global file after the environment is set
    idx.sync()
    for rel in ('a.secret.py', 'keep.secret.py', 'scratch/x.py', 'ok.py'):
        git = subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', rel]).returncode == 0
        assert (rel not in paths(idx)) == git, (rel, git)
    assert paths(idx) == ['keep.secret.py', 'ok.py', 'scratch/x.py']  # a repository .gitignore overrides the global file

def test_js_ts_symbols_come_from_a_parser_not_line_patterns(tmp_path):
    src = ("import {x} from './lib'\n/*\nfunction commented() {}\n*/\nconst s = `\nclass InString {}\n`\n"
           "export default class Widget { draw() { const local = 1 } }\nexport * from './re'\nconst lazy = () => import('./dyn')\n"
           "interface Shape { x: number }\nfunction broken( {\n")
    root, idx = make(tmp_path, {'web/a.ts': src, 'web/b.tsx': 'export const View = () => <div>{1}</div>\n', 'web/c.js': 'function plain() { return <p/> }\n'})
    idx.sync()
    got = {(n, k) for _, n, k, _ in rows(idx, 'SELECT path,name,kind,line FROM symbols')}
    assert got == {('s', 'js:const'), ('Widget', 'js:class'), ('draw', 'js:method'), ('lazy', 'js:const'), ('Shape', 'js:interface'), ('View', 'js:const'), ('plain', 'js:function')}
    # Comments and strings are not code; locals are not module symbols; the syntax error at the end does not lose the rest.
    assert {t for t, in rows(idx, "SELECT target FROM edges WHERE path='web/a.ts'")} == {'./lib', './re', './dyn'}
    assert rows(idx, "SELECT line FROM symbols WHERE name='Widget'") == [(8,)]

@LINUX
def test_edits_landing_during_the_initial_scan_are_applied_after_it(tmp_path, monkeypatch):
    root, idx = make(tmp_path, {'a.py': 'def before(): pass\n', 'b.py': 'def bee(): pass\n', 'sub/c.py': 'def sea(): pass\n'})
    real = CodeIndex._index; done = []
    def racing(self, db, rel, old, now):
        res = real(self, db, rel, old, now)
        if rel == 'b.py' and not done:  # mid-scan: a.py already hashed, sub/ already listed and watched
            done.append(1); (root/'a.py').write_text('def after(): pass\n'); (root/'sub'/'late.py').write_text('def late(): pass\n')
        return res
    monkeypatch.setattr(CodeIndex, '_index', racing)
    idx.start()
    try:
        idx.sync(); assert done and idx.symbols('before')  # the scan itself saw the old content
        assert until(lambda: idx.sync() and idx.symbols('after') and idx.symbols('late') and not idx.symbols('before'))
    finally: idx.close()

@LINUX
def test_git_checkout_triggers_reconciliation_and_matches_a_rebuild(tmp_path):
    if not shutil.which('git'): pytest.skip('git not installed')
    root, idx = make(tmp_path, {'a.py': 'def main_a(): pass\n', 'gone.py': 'def only_main(): pass\n', 'pkg/m.py': 'def main_m(): pass\n'})
    git = lambda *a: subprocess.run(['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True)
    git('init', '-q', '-b', 'main'); git('add', '-A'); git('commit', '-qm', 'main')
    git('checkout', '-qb', 'feature'); (root/'gone.py').unlink(); (root/'a.py').write_text('def feature_a(): pass\n')
    (root/'pkg'/'new.py').write_text('def feature_new(): pass\n'); git('add', '-A'); git('commit', '-qm', 'feature'); git('checkout', '-q', 'main')
    idx.start()
    try:
        idx.sync(); assert idx.symbols('only_main') and not idx.symbols('feature_a')
        q = 'SELECT path,hash FROM files ORDER BY path'
        for branch in ('feature', 'main'):
            git('checkout', '-q', branch)
            fresh = CodeIndex(root, tmp_path/f'fresh-{branch}.db', lambda r: workspace_path(root, r)); fresh.sync()
            assert until(lambda: idx.sync() and rows(idx, q) == rows(fresh, q)), branch
            assert idx.last_reconcile and 'git checkout' in idx.freshness()['note']
        assert idx.symbols('only_main') and not idx.symbols('feature_new')
    finally: idx.close()

@LINUX
@pytest.mark.skipif(hasattr(os, 'geteuid') and os.geteuid() == 0, reason='root ignores file permissions')
def test_permission_change_removes_unreadable_paths_and_restoring_it_reindexes(tmp_path):
    root, idx = make(tmp_path, {'a.py': 'def readable(): pass\n', 'priv/b.py': 'def hidden_away(): pass\n', 'priv/deep/c.py': 'def deeper(): pass\n'})
    idx.start()
    try:
        idx.sync(); assert idx.symbols('readable') and idx.symbols('deeper')
        (root/'a.py').chmod(0); (root/'priv').chmod(0)
        assert until(lambda: idx.sync() and not idx.symbols('readable') and not idx.symbols('hidden_away') and not idx.search('deeper'))
        assert idx.freshness()['mode'] == 'watch'  # an unreadable directory is not a watch-limit failure
        _, again = make(tmp_path)  # a full reconcile with the directory still unreadable succeeds too
        assert again.refresh()['scanned'] >= 0 and paths(again) == []
        (root/'a.py').chmod(0o644); (root/'priv').chmod(0o755)
        assert until(lambda: idx.sync() and idx.symbols('readable') and idx.symbols('hidden_away') and idx.symbols('deeper'))
        (root/'priv'/'deep'/'later.py').write_text('def later(): pass\n')  # the restored subtree is watched again
        assert until(lambda: idx.sync() and idx.symbols('later'))
    finally:
        (root/'priv').chmod(0o755); (root/'a.py').chmod(0o644); idx.close()

# ── IDE index (formerly test_ide_index.py) ──

class Fixture(Scripted):
    name='openai'; model='fixture'

def test_index_incremental_and_deletion(tmp_path):
    root=tmp_path/'workspace';root.mkdir(); (root/'a.py').write_text('def alpha(): return 1\n');(root/'b.py').write_text('class Beta: pass\n')
    (root/'.env').write_text('secret');(root/'x.py').symlink_to('/etc/passwd')
    idx=CodeIndex(root,tmp_path/'index.db',lambda x:root/x)
    assert idx.refresh()['changed']==2
    assert idx.refresh()['reused']==2
    assert idx.symbols('alpha')[0]['path']=='a.py'
    assert idx.search('Beta')[0]['path']=='b.py'
    (root/'a.py').write_text('def gamma(): return 2\n');(root/'b.py').unlink()
    s=idx.refresh();assert s['changed']==1 and s['deleted']==1
    assert not idx.symbols('alpha') and not idx.search('Beta') and idx.symbols('gamma')
    with pytest.raises(ValueError): idx.refresh(max_bytes=1)
    assert idx.symbols('gamma')
    assert not idx.search('secret')

def test_service_run_resume_and_permission(tmp_path):
    async def case():
        root=tmp_path/'workspace';root.mkdir(); messages=[]
        fixture=Fixture([Turn([Call('1','write_file',{'path':'a.py','content':'def alpha(): pass','expected_sha256':'absent'})]),Turn(text='done')])
        svc=Service(root,tmp_path/'state',messages.append,lambda *args:fixture)
        cfg={'provider':'openai','model':'fixture','allow_write':True}
        try:
            await svc.handle({'id':1,'op':'start','task':'make a file',**cfg,'pause_after_turns':1});await svc.active
            rid=next(m['run_id'] for m in messages if m.get('id')==1)
            assert (root/'a.py').exists();assert svc.state.load(rid)[0]=='paused'
            await svc.handle({'id':2,'op':'resume','run_id':rid,**cfg,'allow_write':False}); assert messages[-1]['ok'] is False
            await svc.handle({'id':3,'op':'resume','run_id':rid,**cfg});await svc.active
            assert svc.state.load(rid)[0]=='unverified';assert any(m.get('event')=='finished' and m['status']=='unverified' for m in messages)
            await svc.handle({'id':4,'op':'inspect','run_id':rid});assert messages[-1]['summary']['calls']==1
        finally:await svc.close()
    asyncio.run(case())

def test_service_readonly_and_cancel(tmp_path):
    class Slow(Fixture):
        async def turn(self,*args):await asyncio.sleep(60)
    async def case():
        root=tmp_path/'workspace';root.mkdir(); messages=[]
        svc=Service(root,tmp_path/'state',messages.append,lambda *args:Slow([]))
        cfg={'provider':'openai','model':'fixture','task':'inspect'}
        try:
            await svc.handle({'id':1,'op':'start',**cfg,'execution':'trusted-local'});assert not messages[-1]['ok']
            await svc.handle({'id':2,'op':'start',**cfg});rid=messages[-1]['run_id'];await asyncio.sleep(.02)
            await svc.handle({'id':3,'op':'start',**cfg});assert not messages[-1]['ok']
            await svc.handle({'id':4,'op':'cancel'});await asyncio.gather(svc.active,return_exceptions=True)
            assert svc.state.load(rid)[0]=='cancelled'
            assert any(m.get('status')=='cancelled' for m in messages)
            t=Tools(root,allow_write=False)
            try:assert 'write_file' not in t.entries and 'run_command' not in t.entries
            finally:await t.close()
        finally:await svc.close()
    asyncio.run(case())

def test_ide_stdio_real_process(tmp_path):
    import subprocess
    root=tmp_path/'repo';root.mkdir()
    env=os.environ.copy();env['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src');env.pop('OPENAI_API_KEY',None)
    msgs=[{'id':1,'op':'hello'},{'id':2,'op':'start','task':'test','provider':'openai','model':'explicit'}]
    r=subprocess.run([sys.executable,'-m','agent_harness.ide','--workspace',str(root),'--state-dir',str(tmp_path/'state')],input=''.join(json.dumps(m)+'\n' for m in msgs),text=True,capture_output=True,env=env,timeout=10)
    assert r.returncode==0,r.stderr
    out=[json.loads(l) for l in r.stdout.splitlines()];assert out[0]['protocol']==1 and 'OPENAI_API_KEY' in out[1]['error']

def test_capability_real_wheel_install_and_reuse(tmp_path):
    import zipfile
    from agent_harness.capabilities import CapabilityResolver
    root=tmp_path/'repo';root.mkdir()
    wheel=tmp_path/'fixturetool-1.0-py3-none-any.whl';dist='fixturetool-1.0.dist-info'
    contents={'fixturetool.py':'import sys\ndef main():\n print("fixturetool", " ".join(sys.argv[1:]))\n',f'{dist}/METADATA':'Metadata-Version: 2.1\nName: fixturetool\nVersion: 1.0\n',f'{dist}/WHEEL':'Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n',f'{dist}/entry_points.txt':'[console_scripts]\nfixturetool = fixturetool:main\n'}
    contents[f'{dist}/RECORD']=''.join(k+',,\n' for k in contents)+f'{dist}/RECORD,,\n'
    with zipfile.ZipFile(wheel,'w') as z:
        for k,v in contents.items():z.writestr(k,v)
    catalog=tmp_path/'catalog.json';entry={'entrypoint':'fixturetool','wheels':[{'path':str(wheel),'sha256':hashlib.sha256(wheel.read_bytes()).hexdigest()}]};catalog.write_text(json.dumps({'fixture':entry}))
    async def case():
        r=CapabilityResolver(catalog,tmp_path/'cache',root)
        a=await r.run('fixture',['hello']);assert a.ok,a.text;assert 'provisioned and verified' in a.text and 'fixturetool hello' in a.text
        b=await r.run('fixture',['again']);assert b.ok and 'cached capability' in b.text
        assert not (await r.run('unknown',[])).ok
        entry['wheels'][0]['sha256']='0'*64;catalog.write_text(json.dumps({'fixture':entry}));r=CapabilityResolver(catalog,tmp_path/'cache',root);c=await r.run('fixture',[]);assert not c.ok and 'hash mismatch' in c.text
    asyncio.run(case())


# ═══ test_language.py ═══
# P2.5 language intelligence: real headless LSP server (Dart SDK's analysis server, when installed), AST/lexical
# fallback, the IDE request path (the test plays the extension host: protocol-level, not a real VS Code), stale-version
# and unsaved-buffer protection. Tests needing the Dart SDK or the sandbox are skipped (not passed) without them.
import signal
from agent_harness.execution import Executor
from agent_harness.language import Documents
from agent_harness.language import from_units
from agent_harness.language import to_units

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


# ═══ real VS Code extension host (formerly ide/vscode/host/run_host.py) ═══
# Launches the installed `code` (under xvfb-run unless HOST_XVFB=0 and a display exists) with the extension in development
# mode and ide/vscode/host-suite.js as the test entry, in a fresh user-data directory, then checks the code_intel result
# the real Python service stored for the agent run. Opt-in: it needs VS Code and takes about a minute.
import shutil as _shutil
VSCODE = Path(__file__).resolve().parents[1]/'ide'/'vscode'
HOST_FILES = {'lib.ts': 'export function greet(name: string): string { return "hi " + name }\n',
         'app.ts': "import { greet } from './lib'\nconst s = '😀😀'; greet(s)\n",   # greet at code point 17, UTF-16 unit 19
         'bad.ts': 'const n: number = "not a number"\n', 'tsconfig.json': '{"compilerOptions": {"strict": true}}\n'}
HOST_SCRIPT = [{'calls': [{'id': 'c1', 'name': 'code_intel', 'arguments': {'action': 'definition', 'path': 'app.ts', 'line': 2, 'character': 17}}]},
          {'text': 'done (scripted MOCK model)'}]

@pytest.mark.skipif(os.environ.get('AGENT_HARNESS_VSCODE_HOST') != '1' or not _shutil.which('code'), reason='real VS Code host run is opt-in: set AGENT_HARNESS_VSCODE_HOST=1 (needs the code CLI and xvfb-run)')
def test_real_vscode_extension_host_uses_vscode_language_providers(tmp_path):
    import subprocess
    from agent_harness.state import State
    shutil = _shutil
    code = shutil.which('code')
    if True:
        tmp = tmp_path; ws = tmp/'ws'; ws.mkdir()
        for k, v in HOST_FILES.items(): (ws/k).write_text(v)
        (tmp/'fixture.json').write_text(json.dumps(HOST_SCRIPT))
        user = tmp/'user'/'User'; user.mkdir(parents=True)
        (user/'settings.json').write_text(json.dumps({'security.workspace.trust.enabled': False, 'update.mode': 'none', 'telemetry.telemetryLevel': 'off', 'extensions.autoUpdate': False}))
        # A terminal inside VS Code inherits variables that would hand the CLI to the running window or run it as Node.
        env = {k: v for k, v in os.environ.items() if not k.startswith(('VSCODE_', 'ELECTRON_'))}
        env |= {'HOST_RESULT': str(tmp/'result.json'), 'HOST_TMP': str(tmp), 'FIXTURE': str(tmp/'fixture.json'), 'PYTHON': sys.executable,
                'PYTHONPATH': str(VSCODE.parents[1]/'src'), 'AGENT_HARNESS_LOCK_DIR': str(tmp/'locks')}
        argv = [code, '--user-data-dir', str(tmp/'user'), '--extensions-dir', str(tmp/'ext'), '--disable-extensions', '--disable-workspace-trust',
                '--skip-welcome', '--skip-release-notes', f'--extensionDevelopmentPath={VSCODE}', f'--extensionTestsPath={VSCODE/"host-suite.js"}', '--wait', str(ws)]
        if not env.get('DISPLAY') or os.environ.get('HOST_XVFB', '1') == '1': argv = ['xvfb-run', '-a', *argv]   # never pop a window on the user's desktop
        p = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=300)
        result = json.loads((tmp/'result.json').read_text()) if (tmp/'result.json').exists() else {'ok': False, 'error': 'no result', 'stderr': p.stderr[-3000:]}
        result['exit_code'] = p.returncode
        run = result.get('checks', {}).get('agent_run')
        if run:
            sqlite = next(p for p in Path(run['state_dir']).glob('*.sqlite3') if not p.name.endswith('-index.sqlite3'))
            history = State(sqlite).load(run['run_id'])[1]['history']
            tool = next((json.loads(h['text']) for h in history if h.get('role') == 'tool'), {})
            run['code_intel_result'] = tool
            if tool.get('source') != 'vscode' or tool['results'] != [{'path': 'lib.ts', 'line': 1, 'character': 17}]: result['ok'] = False; result['error'] = 'code_intel did not use the VS Code providers'
            del run['state_dir']
    assert result.get('ok') and p.returncode == 0, json.dumps(result, indent=1, ensure_ascii=False)[:4000]
