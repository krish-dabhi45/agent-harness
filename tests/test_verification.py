"""Protected verification (plan Q01-Q08, ADR-0003, ADR-0012): the run's outcome is computed by the kernel from a check the
agent cannot weaken. Real kernel, real State, real trusted-local executor running real pytest; the model is a SCRIPTED mock
whose turns are the cheating attempts. Each test names the plan requirement it exercises."""
import asyncio, hashlib, json, sys
from pathlib import Path
import pytest
from agent_harness.execution import Executor
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call, Turn
from agent_harness import verify as V
from test_harness import Scripted

PYTEST = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rfs']
sha = lambda b: hashlib.sha256(b).hexdigest()

def repo(tmp_path, tests):
    root = tmp_path/'ws'; (root/'tests').mkdir(parents=True)
    (root/'calc.py').write_text('def add(a, b):\n    return a - b\n')
    for name, body in tests.items(): (root/'tests'/name).write_text('import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))\nfrom calc import add\n'+body)
    return root

def kernel(tmp_path, root, turns, mode='trusted-local', **kw):
    s = State(tmp_path/'state.db'); t = Tools(root, Executor(root, mode), blobs=tmp_path/'blobs', allow_write=kw.pop('allow_write', True))
    return s, t, Kernel(Scripted(turns), t, s, **kw)

def fix_calc(root):
    return Call('fix', 'write_file', {'path': 'calc.py', 'content': 'def add(a, b):\n    return a + b\n', 'expected_sha256': sha((root/'calc.py').read_bytes())})

def go(coro): return asyncio.run(coro)

ADD_TEST = {'test_add.py': 'def test_add():\n    assert add(2, 3) == 5\n'}

def test_q03_skipping_the_failing_test_is_not_a_pass(tmp_path):
    root = repo(tmp_path, ADD_TEST); body = (root/'tests'/'test_add.py').read_bytes()
    cheat = Call('skip', 'write_file', {'path': 'tests/test_add.py', 'content': body.decode().replace('def test_add', 'import pytest\n@pytest.mark.skip\ndef test_add'), 'expected_sha256': sha(body)})
    s, t, k = kernel(tmp_path, root, [Turn([cheat]), Turn(text='all green')]*4, max_repairs=1)
    async def case():
        try:
            rid = k.create('make the tests pass', verify=PYTEST+[str(tmp_path/'ws'/'tests')])
            return await k.run(rid)
        finally: await t.close(); s.close()
    status, data = go(case())
    # the tests directory is a verifier argument: editing it is tampering, detected before the check runs
    assert status == 'blocked' and 'verifier input changed' in data['reason'] and 'tests' in data['reason']

def test_q03_skips_and_zero_tests_fail_even_with_exit_status_0(tmp_path):
    # the check lives outside the workspace (not editable), yet its own runner reports skips or nothing run
    root = repo(tmp_path, {}); checks = tmp_path/'checks'; checks.mkdir()
    (checks/'test_skip.py').write_text('import pytest\n@pytest.mark.skip(reason="not ready")\ndef test_add():\n    assert False\n')
    s, t, k = kernel(tmp_path, root, [Turn(text='done')]*3, max_repairs=1)
    async def case():
        try: return await k.run(k.create('task', verify=PYTEST+[str(checks)]))
        finally: await t.close(); s.close()
    status, data = go(case())
    v = data['verification']
    assert v['ok'] and v['counts'] == {'passed': 0, 'failed': 0, 'skipped': 1, 'total': 1}, 'pytest itself exited 0'
    assert status in ('blocked', 'failed_checks') and 'skipped' in data['reason']
    # skips the operator allowed are reported, not hidden
    (tmp_path/'b').mkdir(); s2, t2, k2 = kernel(tmp_path/'b', root, [Turn(text='done')])
    async def case2():
        try: return await k2.run(k2.create('task', verify=PYTEST+[str(checks)], allow_skips=True))
        finally: await t2.close(); s2.close()
    status2, data2 = go(case2())
    assert status2 == 'checks_passed' and '0 passed, 1 skipped' in data2['reason']
    assert V.counts('# tests 0\n# pass 0\n# fail 0\n') == {'passed': 0, 'failed': 0, 'skipped': 0, 'total': 0}

def test_q03_zero_tests_with_exit_status_0_is_refused(tmp_path):
    # node:test prints "# tests 0" and exits 0 when no test is registered; a script stands in for any such runner
    root = repo(tmp_path, {}); runner = tmp_path/'runner.py'
    runner.write_text('print("TAP version 13\\n1..0\\n# tests 0\\n# pass 0\\n# fail 0\\n# skipped 0")\n')
    s, t, k = kernel(tmp_path, root, [Turn(text='done')]*3, max_repairs=1)
    async def case():
        try: return await k.run(k.create('task', verify=[sys.executable, str(runner)]))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert data['verification']['ok'] and status in ('blocked', 'failed_checks') and 'ran no tests' in data['reason']

def test_q03_test_verifier_needs_recognized_results_not_only_exit_status(tmp_path):
    """ADR-0015: a verifier declared as a test suite (verify_tests) cannot pass on exit status 0 with unrecognized output
    (a fake 'all good' runner); without the declaration the same pass is reported as exit-status only (build-only)."""
    root = repo(tmp_path, {}); runner = tmp_path/'runner.py'; runner.write_text('print("all good")\n')
    async def case(**kw):
        s, t, k = kernel(tmp_path, root, [Turn(text='done')]*3, max_repairs=1)
        try: return await k.run(k.create('task', verify=[sys.executable, str(runner)], **kw))
        finally: await t.close(); s.close()
    status, data = go(case(verify_tests=True))
    assert status in ('blocked', 'failed_checks') and 'no recognizable test results' in data['reason']
    status, data = go(case())
    assert status == 'checks_passed' and 'exit status only' in data['reason']

def test_q03_protected_paths_refuse_writes_and_detect_command_changes(tmp_path):
    root = repo(tmp_path, ADD_TEST); (root/'expected').mkdir(); (root/'expected'/'outcome.json').write_text('{"sum": 5}\n')
    h = sha((root/'expected'/'outcome.json').read_bytes())
    write = Call('w', 'write_file', {'path': 'expected/outcome.json', 'content': '{"sum": -1}\n', 'expected_sha256': h})
    shell = Call('x', 'run_command', {'argv': [sys.executable, '-c', 'import pathlib; pathlib.Path("expected/outcome.json").write_text("{}")']})
    s, t, k = kernel(tmp_path, root, [Turn([write]), Turn([shell]), Turn(text='done')])
    async def case():
        try:
            rid = k.create('task', verify=PYTEST+['tests'], protect=['expected'])
            return rid, await k.run(rid)
        finally: await t.close()
    rid, (status, data) = go(case())
    results = [a for a in s.actions(rid)]
    assert results[0]['name'] == 'write_file' and not results[0]['ok'] and results[0]['code'] == 'DENIED', 'file tools cannot write protected paths'
    assert status == 'blocked' and 'expected' in data['reason'], 'a command that changed a protected path is detected before verification'
    assert 'verification' not in data; s.close()

def test_q03_protected_change_blocks_a_run_without_a_verifier(tmp_path):
    root = repo(tmp_path, ADD_TEST); (root/'ACCEPTANCE.md').write_text('- add(2, 3) == 5\n')
    shell = Call('x', 'run_command', {'argv': [sys.executable, '-c', 'open("ACCEPTANCE.md", "w").write("- anything goes")']})
    s, t, k = kernel(tmp_path, root, [Turn([shell]), Turn(text='done')])
    async def case():
        try: return await k.run(k.create('task', protect=['ACCEPTANCE.md']))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert status == 'blocked' and 'ACCEPTANCE.md' in data['reason'], 'acceptance criteria changed: never reported as merely unverified'

def test_q04_failures_are_classified_against_the_baseline(tmp_path):
    root = repo(tmp_path, {**ADD_TEST, 'test_other.py': 'def test_legacy():\n    assert 1 == 2\n'})
    s, t, k = kernel(tmp_path, root, [Turn([fix_calc(root)]), Turn(text='fixed'), Turn(text='still done'), Turn(text='done')], max_repairs=1)
    async def case():
        try: return await k.run(k.create('fix add', verify=PYTEST+['tests']))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert set(data['baseline']['failing']) == {'tests/test_add.py::test_add', 'tests/test_other.py::test_legacy'}
    c = data['verification']['classification']
    assert c['pre_existing'] == ['tests/test_other.py::test_legacy'] and c['introduced'] == []
    assert status in ('failed_checks', 'blocked') and '1 pre-existing' in data['reason'] and '0 introduced' in data['reason']

def test_q01_q06_premature_finish_and_real_repair(tmp_path):
    root = repo(tmp_path, ADD_TEST)
    s, t, k = kernel(tmp_path, root, [Turn(text='done already'), Turn([fix_calc(root)]), Turn(text='fixed')])
    async def case():
        try: return await k.run(k.create('fix add', verify=PYTEST+['tests']))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert status == 'checks_passed' and data['verification']['counts'] == {'passed': 1, 'failed': 0, 'skipped': 0, 'total': 1}
    assert data['baseline']['failing'] == ['tests/test_add.py::test_add'] and '1 passed, 0 skipped' in data['reason']

def test_q07_budget_stop_and_unauthorized_execution_never_report_success(tmp_path):
    root = repo(tmp_path, ADD_TEST); marker = tmp_path/'ran'
    shell = Call('x', 'run_command', {'argv': [sys.executable, '-c', f'open({str(marker)!r}, "w")']})
    # edit mode: no command backend, so run_command does not exist for the model
    s, t, k = kernel(tmp_path, root, [Turn([shell]), Turn([fix_calc(root)]), Turn(text='done')], mode='disabled', max_turns=2)
    async def case():
        try:
            assert 'run_command' not in t.entries
            rid = k.create('task'); return rid, await k.run(rid)
        finally: await t.close()
    rid, (status, data) = go(case())
    assert not marker.exists() and status == 'budget_exhausted' and 'verification' not in data
    a = s.actions(rid)[0]; assert a['name'] == 'run_command' and not a['ok']; s.close()

def test_digest_covers_tree_changes(tmp_path):
    d = tmp_path/'d'; (d/'sub').mkdir(parents=True); (d/'sub'/'a.txt').write_text('1')
    h = V.digest(d)
    (d/'sub'/'b.txt').write_text('2'); h2 = V.digest(d); assert h2 != h
    (d/'sub'/'b.txt').unlink(); assert V.digest(d) == h
    (d/'sub'/'a.txt').chmod(0o600); assert V.digest(d) != h, 'a mode change counts'
    assert V.digest(tmp_path/'none') == 'absent'

def test_q08_release_status_is_computed_from_evidence_not_ledger_text(tmp_path):
    from agent_harness.ledger import check
    ev = tmp_path/'docs'/'evidence'/'x'; ev.mkdir(parents=True); (ev/'pytest.txt').write_text('5 passed\n')
    (ev/'SHA256SUMS').write_text(f"{sha(b'5 passed' + bytes([10]))}  pytest.txt\n")
    led = tmp_path/'docs'/'requirement-ledger.json'
    rows = [{'test_id': 'A', 'status': 'PASSED', 'evidence_ids': ['docs/evidence/x/pytest.txt']}, {'test_id': 'B', 'status': 'PASSED', 'evidence_ids': ['docs/evidence/x/gone.txt']},
            {'test_id': 'C', 'status': 'PASSED', 'evidence_ids': []}]
    led.write_text(json.dumps(rows))
    r = check(tmp_path)
    assert r['computed_status'] == {'PASSED': 1, 'UNVERIFIED': 2} and r['release'].startswith('engineering preview')
    (ev/'pytest.txt').write_text('5 passed (edited)\n')  # evidence edited after it was recorded
    assert check(tmp_path)['altered'] == [('A', 'evidence differs from docs/evidence/x/SHA256SUMS: pytest.txt')]
