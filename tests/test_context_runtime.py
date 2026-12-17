"""ADR-0019 regression requirements from the live two-Bible run (journal-measured, docs/evidence/adr0019/): stale-hash refusals,
sed/cat reads that bypassed read tracking, REPEATED refusals and history calls after pruning, Gradle errors cut out of previews,
and a rollback that restored only the generation counter."""
import asyncio, hashlib, json, os
import pytest
from agent_harness.types import Call
from agent_harness.tools import Tools
from agent_harness.kernel import Kernel
from agent_harness.state import State, StaleContext
from test_core import fixture, call, EXPENSE

def run(coro): return asyncio.run(coro)
def sha(b): return hashlib.sha256(b).hexdigest()

def test_writes_need_no_hash_from_the_model_but_never_overwrite_what_it_did_not_see(tmp_path):
    (tmp_path/'a.dart').write_text(''.join(f'line {i}\n' for i in range(1, 301)))
    t = Tools(tmp_path)
    go = lambda name, **a: run(t.invoke(Call('c', name, a)))
    try:
        r = go('edit_file', path='a.dart', old_text='line 7\n', new_text='line seven\n')
        assert r.code == 'CONFLICT' and 'you have not read a.dart' in r.text and '7: line 7' in r.text, 'the refusal is the read'
        assert go('edit_file', path='a.dart', old_text='line 7\n', new_text='line seven\n').ok, 'what the refusal showed counts as seen'
        r = go('write_file', path='a.dart', content='x\n')
        assert r.code == 'CONFLICT' and 'needs all of it read' in r.text, 'a full replacement needs the whole file known'
        assert go('read_file', path='a.dart', start=201, end=301).ok and go('write_file', path='a.dart', content='x\n').code == 'CONFLICT', 'part of it is not all of it'
        assert go('read_file', path='a.dart', start=1, end=400).ok and go('write_file', path='a.dart', content='x\ny\n').ok
        assert go('edit_file', path='a.dart', old_text='y\n', new_text='z\n').ok, 'its own write needs no read back'
        (tmp_path/'a.dart').write_text('x\nchanged outside\nz\n')  # the operator, the editor or a command
        r = go('edit_file', path='a.dart', old_text='z\n', new_text='w\n')
        assert r.code == 'CONFLICT' and '+changed outside' in r.text, 'a conflict answers with the change since the model\'s version'
        assert go('edit_file', path='a.dart', old_text='z\n', new_text='w\n').ok and (tmp_path/'a.dart').read_text() == 'x\nchanged outside\nw\n'
        assert go('write_file', path='new.dart', content='n\n').ok, 'a new file needs nothing'
        assert go('write_file', path='a.dart', content='q\n', expected_sha256='0' * 64).code == 'CONFLICT', 'an explicit hash is still checked'
        assert go('apply_patch', changes=[{'path': 'new.dart', 'old_text': 'n\n', 'new_text': 'm\n'}, {'path': 'b.dart', 'content': 'b\n'}]).ok
        i = t.intent(Call('c', 'write_file', {'path': 'a.dart', 'content': 'k'}))
        assert i['before'] == sha((tmp_path/'a.dart').read_bytes()), 'recovery compares against the revision found at intent time'
    finally: run(t.close())

def test_a_command_that_changes_a_seen_file_is_reported_and_tracked(tmp_path):
    (tmp_path/'a.txt').write_bytes(b'one\ntwo\n'); t = Tools(tmp_path)  # bytes: Windows text mode writes \r\n
    try:
        run(t.invoke(Call('c', 'read_file', {'path': 'a.txt'})))
        (tmp_path/'a.txt').write_bytes(b'one\nTWO\n'); os.utime(tmp_path/'a.txt', ns=(1, 1))
        assert t._recheck() == [f'a.txt sha256={sha(b"one\nTWO\n")[:12]}']
        assert run(t.invoke(Call('c', 'edit_file', {'path': 'a.txt', 'old_text': 'TWO', 'new_text': '2'}))).ok, 'an exact edit works on the new revision'
        assert run(t.invoke(Call('c', 'write_file', {'path': 'a.txt', 'content': 'z'}))).code == 'CONFLICT', 'the command\'s text was not shown: no blind overwrite'
    finally: run(t.close())

@pytest.mark.parametrize('argv,want', [
    (['cat', 'lib/a.dart'], {'path': 'lib/a.dart', 'start': 1, 'end': None}),
    (['sed', '-n', '20,40p', 'lib/a.dart'], {'path': 'lib/a.dart', 'start': 20, 'end': 40}),
    (['sed', '-n', '5p', 'lib/a.dart'], {'path': 'lib/a.dart', 'start': 5, 'end': 5}),
    (['head', '-n', '30', 'lib/a.dart'], {'path': 'lib/a.dart', 'start': 1, 'end': 30}),
    (['head', '-30', 'lib/a.dart'], {'path': 'lib/a.dart', 'start': 1, 'end': 30}),
    (['tail', '-n', '5', 'lib/a.dart'], {'path': 'lib/a.dart', 'tail': 5}),
    (['sh', '-c', "sed -n '20,40p' 'lib/a.dart'"], {'path': 'lib/a.dart', 'start': 20, 'end': 40}),
    (['sh', '-c', 'sed -n 1,5p lib/a.dart | grep x'], None),   # pipeline
    (['sh', '-c', 'cat $(echo lib/a.dart)'], None),             # substitution
    (['sh', '-c', 'sed -n 1,5p lib/a.dart > out'], None),       # redirection
    (['cat', 'lib/a.dart', 'lib/b.dart'], None),                # several files
    (['sed', '-i', 's/a/b/', 'lib/a.dart'], None),              # a write
    (['sed', '-n', '9,2p', 'lib/a.dart'], None),
    (['head', '-c', '9', 'lib/a.dart'], None),                  # other flags
    (['cat', '.env'], None), (['cat', '../outside.txt'], None), (['cat', '/etc/passwd'], None),
    (['cat', 'link.dart'], None), (['cat', 'missing.dart'], None), (['cat', '-n', 'lib/a.dart'], None)])
def test_shell_reads_of_one_file_are_reads(tmp_path, argv, want):
    (tmp_path/'lib').mkdir(); (tmp_path/'lib'/'a.dart').write_text('x\n'); (tmp_path/'lib'/'b.dart').write_text('y\n'); (tmp_path/'.env').write_text('K=1')
    try: (tmp_path/'link.dart').symlink_to(tmp_path/'lib'/'a.dart')
    except OSError:  # Windows without Developer Mode refuses to create symlinks
        if 'link.dart' in argv: pytest.skip('creating a symlink needs a privilege this host does not grant')
    t = Tools(tmp_path)
    try: assert t.as_read(argv) == want
    finally: run(t.close())

def test_a_shell_read_returns_the_same_lines_and_counts_as_seen(tmp_path):
    (tmp_path/'a.dart').write_text(''.join(f'l{i}\n' for i in range(1, 51))); t = Tools(tmp_path)
    try:
        r = t._shell_read(t.as_read(['tail', '-n', '3', 'a.dart']))
        assert r.text.splitlines()[2:] == ['48: l48', '49: l49', '50: l50'] and r.observation['start'] == 48
        assert run(t.invoke(Call('c', 'edit_file', {'path': 'a.dart', 'old_text': 'l49\n', 'new_text': 'L\n'}))).ok
    finally: run(t.close())

def test_a_read_after_an_edit_in_the_same_batch_sees_the_edit_and_a_pruned_read_runs_again(tmp_path):
    ws = tmp_path/'ws'; ws.mkdir()
    for i in range(12): (ws/f'f{i}.txt').write_text(''.join(f'F{i}-{n} ' + 'x' * 40 + '\n' for n in range(120)))
    turns = [call('r0', 'read_file', path='f0.txt', end=3),
             {'calls': [{'id': 'e', 'name': 'edit_file', 'arguments': {'path': 'f0.txt', 'old_text': 'F0-0 ', 'new_text': 'NEW '}},
                        {'id': 'r1', 'name': 'read_file', 'arguments': {'path': 'f0.txt', 'end': 3}}]},
             call('r2', 'read_file', path='f0.txt', end=3)]  # unchanged and still in context: case A
    turns += [call(f'c{i}', 'read_file', path=f'f{i}.txt', end=120) for i in range(1, 12)]
    turns += [call('r3', 'read_file', path='f0.txt', end=3), {'text': 'done'}]  # pruned by now: case B, it runs again
    p = fixture(tmp_path, turns); s = State(tmp_path/'s.db'); t = Tools(ws, blobs=tmp_path/'b')
    try:
        k = Kernel(p, t, s, max_turns=40, context={'window': 12000, 'max_output': None, 'source': 'test'})
        status, data = run(k.run(k.create('read')))
        res = {a['call_id']: a for a in s.actions(next(iter(r[0] for r in s.db.execute('SELECT id FROM runs'))))}
        assert status == 'unverified' and res['e']['ok'] and res['r1']['ok'], 'the read after the edit ran'
        assert res['r2']['code'] == 'REPEATED' and res['r3']['ok'], (res['r2']['code'], res['r3']['code'])
        text = next(json.loads(i)['text'] for (i,) in s.db.execute('SELECT item FROM transcript') if json.loads(i).get('tool') == 'r2')  # the original, not its placeholder
        assert 'history_get' not in text and 'still in your context' in text
        notes = [n for n in p.notes_sent if n]
        assert p.notes_sent[0] is None and notes and 'f0.txt sha256=' in notes[-1] and 'working knowledge' in notes[-1], 'restated once results were pruned'
    finally: run(t.close()); s.close()

def test_a_failed_build_keeps_its_error_lines_from_the_middle(tmp_path):
    s = State(tmp_path/'s.db'); t = Tools(tmp_path); t.artifacts = s.artifacts
    try:
        log = '\n'.join([f'Running task {i} ' + '.' * 60 for i in range(400)] + ["lib/home.dart:42:7: Error: The getter 'tone' isn't defined for the class 'Verse'."]
                        + [f'more output {i} ' + '.' * 60 for i in range(400)])
        text, art = t.failure_view(log)
        assert "lib/home.dart:42:7: Error: The getter 'tone'" in text and len(text) < 8_000 and art and t.artifacts.get(art)[0].decode() == log
    finally: run(t.close()); s.close()

def test_a_failed_context_rewrite_restores_the_whole_previous_state(tmp_path):
    s = State(tmp_path/'s.db'); data = {'history': [{'role': 'user', 'content': 't'}], 'turns': 0}
    s.create('r', data); data['ctx'] = json.loads(s.db.execute("SELECT data FROM runs WHERE id='r'").fetchone()[0])['ctx']
    before = (json.dumps(data['ctx']), list(data['history']))
    s.db.execute("UPDATE runs SET data=json_set(data,'$.ctx.gen',99) WHERE id='r'"); s.db.commit()  # another writer moved on
    with pytest.raises(StaleContext): s.rewrite_context('r', data, [*data['history'], {'role': 'user', 'content': 'new'}], [0, None], 'running')
    assert (json.dumps(data['ctx']), data['history']) == before, 'seq, n and the history, not only the generation'
    s.close()

def test_the_gate_checks_are_tools_so_no_run_needs_the_harness_source(tmp_path):
    for f in ('PRD-1.md', 'PRD-2.md', 'DESIGN.md'): (tmp_path/f).write_text((EXPENSE/f).read_text(encoding='utf-8'), encoding='utf-8')
    t = Tools(tmp_path)
    try:
        r = run(t.invoke(Call('c', 'validate_prd', {'prd1': 'PRD-1.md', 'prd2': 'PRD-2.md'})))
        assert json.loads(r.text)['valid'] is r.ok
        r = run(t.invoke(Call('c', 'validate_design', {'design': 'DESIGN.md', 'prd1': 'PRD-1.md', 'prd2': 'PRD-2.md'})))
        assert 'G11-creative-brief' in json.loads(r.text)['criteria']
        assert not any(n.startswith('validate_') for n in t.policy()['tools']), 'runs created before these tools still resume'
    finally: run(t.close())

def test_a_resumed_run_rebuilds_what_the_model_saw_from_its_journal(tmp_path):
    from types import SimpleNamespace
    (tmp_path/'a.txt').write_bytes(b'one\ntwo\n'); rev = sha(b'one\ntwo\n')
    rows = [{'ok': True, 'mutations': [], 'observation': {'kind': 'file_read', 'path': 'a.txt', 'revision': rev, 'start': 1, 'end': 2, 'lines': 2}}]
    t = Tools(tmp_path); t.history_source = (SimpleNamespace(actions=lambda rid: rows), 'r', {})
    try:
        assert run(t.invoke(Call('c', 'write_file', {'path': 'a.txt', 'content': 'three\n'}))).ok, 'a full read in the journal is a full read'
        t.history_source = (SimpleNamespace(actions=lambda rid: []), 'other', {})
        assert run(t.invoke(Call('c', 'edit_file', {'path': 'a.txt', 'old_text': 'three', 'new_text': '3'}))).code == 'CONFLICT', 'another run saw nothing'
    finally: run(t.close())

def test_one_call_captures_every_route_with_provenance_and_one_contact_sheet(tmp_path):
    """ADR-0019 §13 (live: 78 device_launch(route) + device_capture pairs): one call, each route launched and captured in order."""
    from agent_harness.audit import device_grant
    from agent_harness.objective import capture_records, _captures
    from test_core import _png
    from test_device import SimDevice, PKG, DISP
    class Routes(SimDevice):
        installed_sha = 'b' * 64
        async def launch(s, restart=False, route=None): s.route = route; s.stack = [{'name': 'Home'}]
        async def observe(s, screenshot=False):
            o = await super().observe(screenshot); o['png'] = _png((15 * len(s.route), 90, 160)); return o
        async def environment(s): return DISP
        async def close(s): pass
    ws = tmp_path/'ws'; ws.mkdir(); g = device_grant({'serial': 'sim-1', 'package': PKG})
    t = Tools(ws, device=g, device_leases=tmp_path/'l'); t.device = Routes()
    caps = [{'route': '/SCR-01', 'path': 'proto/screens/SCR-01.png'}, {'route': '/SCR-02-empty', 'path': 'proto/screens/SCR-02-empty.png'}]
    try:
        r = run(t.invoke(Call('c', 'device_capture_routes', {'captures': caps})))
        assert r.ok and r.image and len(r.mutations) == 2 and '2 of 2 captured' in r.text, r.text
        items = list(capture_records([r.observation]))
        assert [c['path'] for c in items] == [c['path'] for c in caps] and all(c['build'] == 'b' * 64 for c in items)
        assert set(_captures([r.observation])) == {sha((ws/c['path']).read_bytes()) for c in caps}, 'the gate trusts these captures like single ones'
        assert run(t.invoke(Call('c', 'device_capture_routes', {'captures': caps}))).ok, 'its own captures are replaced without hashes'
        (ws/'proto/screens/other.png').write_bytes(b'x')
        r = run(t.invoke(Call('c', 'device_capture_routes', {'captures': [{'route': '/SCR-03', 'path': 'proto/screens/other.png'}]})))
        assert r.code == 'CONFLICT' and 'Nothing was captured' in r.text, 'a file the run never saw is not overwritten'
        assert run(t.invoke(Call('c', 'device_capture_routes', {'captures': caps[:1] * 2}))).code == 'INVALID_ARGUMENT'
        assert t.intent(Call('c', 'device_capture_routes', {'captures': caps}))['effect'] == 'file_patch', 'journaled for recovery like a patch'
    finally: run(t.close())

def test_an_answer_from_earlier_evidence_is_not_progress():
    from agent_harness.kernel import Progress
    from agent_harness.types import Result
    d = {}; p = Progress(d)
    for _ in range(8): p.turn([Call('c', 'read_file', {'path': 'a'})], [Result(False, f'REPEATED (not executed) call {_}', code='REPEATED')])
    assert d['progress']['strikes'] == 1, 'eight turns of refused repeats are stagnant, however their text differs'
