"""P2.4 repository synchronization (I01-I03 subset): incremental index driven by real inotify events, agent-edit
notification, reconciliation (restart, overflow, ignore changes), .gitignore semantics checked against git itself,
dependency records and transactional consistency. Linux-only tests are skipped (not passed) elsewhere."""
import asyncio, hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path
import pytest
from agent_harness.index import CodeIndex, Ignore
from agent_harness.tools import Tools, workspace_path
from agent_harness.types import Call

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

def test_ranking_eval_metrics(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent.parent/'benchmarks'))
    from ranking_eval import evaluate
    ranked = {'q1': ['a.py', 'b.py'], 'q2': ['c.py', 'd.py', 'e.py'], 'q3': ['x.py']}
    queries = [{'query': 'q1', 'kind': 'task', 'relevant': ['a.py']}, {'query': 'q2', 'kind': 'task', 'relevant': ['e.py', 'z.py']},
               {'query': 'q3', 'kind': 'identifier', 'relevant': ['y.py']}]
    r = evaluate(queries, lambda q: (ranked[q], 7))['all']
    assert r['recall@1'] == round(1/3, 3) and r['recall@5'] == round(1.5/3, 3) and r['MRR'] == round((1+1/3)/3, 3) and r['payload_tokens_top10_mean'] == 7
