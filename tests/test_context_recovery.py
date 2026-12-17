"""ADR-0019 §35 context integrity (offline unit/integration tests; the model is a scripted MOCK): what the run must satisfy and what
the operator decided survive compaction, completed-stage guidance leaves the context, nothing is compacted across unresolved
actions, and the knowledge block is counted once in the size estimate."""
import asyncio
from agent_harness import objective as O
from agent_harness.index import Documents
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call
from test_core import fixture, call, EXPENSE, GATE

def run(coro): return asyncio.run(coro)

def _objective_run(tmp_path, turns, window=12000):
    ws = tmp_path/'ws'; ws.mkdir()
    (ws/'PRD-1.md').write_text((EXPENSE/'PRD-1.md').read_text(encoding='utf-8'), encoding='utf-8')  # Windows: not the code page
    for i in range(12): (ws/f'f{i}.txt').write_text(''.join(f'F{i}-{n} ' + 'x' * 40 + '\n' for n in range(120)))
    p = fixture(tmp_path, turns); s = State(tmp_path/'s.db'); t = Tools(ws, blobs=tmp_path/'b')
    k = Kernel(p, t, s, max_turns=60, context={'window': window, 'max_output': None, 'source': 'test'})
    rid = k.create('build the expense app'); st, data = s.load(rid)
    O.create(data, 'build the expense app', gate=GATE)
    data['objective_state']['gate']['decisions'].append({'decision': 'revise', 'note': 'make the month total the hero', 'by': 'operator', 'submission': 'abc'})
    s.save(rid, st, data)
    return p, s, t, k, rid

def test_requirements_and_operator_decisions_survive_compaction(tmp_path):
    turns = [call(f'c{i}', 'read_file', path=f'f{i}.txt', end=120) for i in range(12)] + [{'text': 'done'}]
    p, s, t, k, rid = _objective_run(tmp_path, turns)
    try:
        status, data = run(k.run(rid))
        assert status == 'unverified' and data['compactions'] and data['pruned_ids']
        assert data['history'][0]['content'].startswith('build the expense app'), 'the task is never pruned'
        note = [n for n in p.notes_sent if n][-1]
        mandatory = [ln.split(' · ')[0].strip('- ') for ln in (EXPENSE/'PRD-1.md').read_text(encoding='utf-8').splitlines() if ' · mandatory · ' in ln]
        assert mandatory and all(r in note for r in mandatory), 'every mandatory requirement is restated after pruning'
        assert note.rstrip().endswith(note.splitlines()[-1]) and 'Mandatory requirements (PRD-1.md sha256=' in note
        assert 'revise (submission abc): make the month total the hero' in note, 'the operator decision is restated'
    finally: run(t.close()); s.close()

def test_completed_stage_skill_bodies_leave_the_context(tmp_path):
    p, s, t, k, rid = _objective_run(tmp_path, [{'text': 'done'}])
    try:
        s.record_intents(rid, 0, [{'call_id': x, 'name': 'skill_load', 'effect': 'read', 'args_digest': 'd'} for x in ('a1', 'b1')], s.load(rid)[1])
        s.record_results(rid, 0, [('a1', 'RESULT_COMMITTED', True, '', [], {'kind': 'skill_load', 'name': 'app-audit'}, None),
                                  ('b1', 'RESULT_COMMITTED', True, '', [], {'kind': 'skill_load', 'name': 'android-app-build'}, None)], 'paused', s.load(rid)[1])
        data = s.load(rid)[1]
        assert k._past_skills(rid, data) == set(), 'PRD-1 alone: the PRD step is not behind yet'
        for f in ('PRD-2.md', 'DESIGN.md'): (t.root/f).write_text('x')
        assert k._past_skills(rid, data) == {'a1'}, 'once DESIGN.md exists the audit guidance is prunable; the build guidance is not'
    finally: run(t.close()); s.close()

def test_no_compaction_across_unresolved_actions(tmp_path):
    p, s, t, k, rid = _objective_run(tmp_path, [{'text': 'done'}], window=2000)
    try:
        data = s.load(rid)[1]
        s.record_intents(rid, 0, [{'call_id': 'w', 'name': 'write_file', 'effect': 'file_write', 'args_digest': 'd', 'path': 'a', 'before': 'absent'}], data)
        data['history'].append({'role': 'user', 'content': 'y' * 20000})
        why = run(k._fit(rid, data, lambda *a: None))
        assert why and 'unresolved tool actions' in why
    finally: run(t.close()); s.close()

def test_the_knowledge_block_is_counted_once(tmp_path):
    p, s, t, k, rid = _objective_run(tmp_path, [{'text': 'done'}])
    try:
        data = s.load(rid)[1]; k._anchor(data, 1000)
        p.notes = 'n' * 3000; assert k._estimate(data) == 1000 + 1000, 'a new block adds its size'
        k._anchor(data, 2000); assert k._estimate(data) == 2000, 'the measured request already contained it'
    finally: run(t.close()); s.close()

def test_unsaved_editor_changes_block_a_write_without_a_hash(tmp_path):
    (tmp_path/'a.py').write_text('x = 1\n'); docs = Documents(); docs.update([{'path': 'a.py', 'version': 2, 'dirty': True}])
    t = Tools(tmp_path, documents=docs)
    try:
        run(t.invoke(Call('r', 'read_file', {'path': 'a.py'})))
        r = run(t.invoke(Call('e', 'edit_file', {'path': 'a.py', 'old_text': 'x = 1', 'new_text': 'x = 2'})))
        assert r.code == 'CONFLICT' and 'unsaved' in r.text and (tmp_path/'a.py').read_text() == 'x = 1\n'
    finally: run(t.close())

def test_the_model_profile_is_measured_from_the_journal(tmp_path):
    from agent_harness.profile import profile
    s = State(tmp_path/'s.db')
    s.create('r', {'provider': 'openai', 'model': 'm', 'endpoint': 'e', 'tokens_unknown_requests': 1,
                   'history': [{'role': 'user', 'content': 't'}, {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'a'}, {'id': 'b'}]},
                               {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c'}]}],
                   'requests': [{'turn': 0, 'estimate': 110, 'input': 100, 'finish_reason': 'tool_calls', 'image_parts': 2, 'first_token_ms': 5},
                                {'turn': 1, 'estimate': 95, 'input': 100, 'finish_reason': 'length', 'image_parts': 0, 'first_token_ms': 9}],
                   'token_breakdown': {'input': 200, 'cached': 50, 'output': 3}})
    s.close()
    p = profile(tmp_path/'s.db')['openai/m@e']
    assert p['requests'] == 2 and p['tool_calls_per_request'] == {'1': 1, '2': 1} and p['parallel_share'] == 0.5 and p['cut_off_rate'] == 0.5
    assert p['estimator']['under_estimate_share'] == 0.5 and p['estimator']['worst_under_estimate'] == -0.05 and p['cached_input_share'] == 0.25
    assert p['requests_unknown_usage'] == 1 and 'image_interpretation' in p['not_qualified'], 'what a journal cannot show is not claimed'

def test_a_prune_keeps_the_measured_anchor_less_what_it_removed(tmp_path):
    """ADR-0019 §8.2 live: the first request after each of 210 compactions was estimated 70 % above its measured input."""
    from agent_harness.kernel import REMOVED_CHARS_PER_TOKEN
    p, s, t, k, rid = _objective_run(tmp_path, [{'text': 'done'}])
    try:
        st, data = s.load(rid)
        data['history'] += [{'role': 'assistant', 'content': '', 'calls': ['x']}, {'role': 'tool', 'tool': 'x', 'ok': True, 'code': '', 'text': 'y' * 40000}]
        s.save(rid, 'paused', data); k._anchor(data, 20000)
        assert k._publish(rid, data, {2: '[pruned: repeat the call if you need it again]'}, lambda *a: None, 'prune') == 1
        removed = 40000 - len('[pruned: repeat the call if you need it again]')
        assert data['ctx_anchor']['tokens'] == 20000 - removed // REMOVED_CHARS_PER_TOKEN and k._estimate(data) == data['ctx_anchor']['tokens']
    finally: run(t.close()); s.close()
