"""ADR-0019 §30-31 independent review (offline): the reviewer below is a scripted MOCK, so these tests qualify the harness's handling
(what is sent, what is accepted, what is charged, what the gate does), never the reviewer's judgement, which needs a live,
human-calibrated qualification."""
import asyncio, json
from agent_harness import objective as O, review as R
from test_core import _gate_ws

class Reviewer:  # MOCK reviewer: returns scripted answers and records what it was sent
    name, model, endpoint = 'openai', 'reviewer-x', 'https://example.invalid/v1'
    def __init__(self, *answers, tokens=500): self.answers, self.tokens, self.sent, self.max_output = list(answers), tokens, [], None
    def start(self, text, images): return [{'role': 'user', 'text': text, 'images': images}]
    async def turn(self, history, tools, emit):
        from types import SimpleNamespace
        self.sent.append(history[0]); a = self.answers.pop(0)
        if isinstance(a, Exception): raise a
        return SimpleNamespace(text=a if isinstance(a, str) else json.dumps(a), tokens=self.tokens)

def answer(score=2, findings=()):
    return {'scores': {k: score for k, _, _ in R.DIMENSIONS}, 'findings': list(findings), 'summary': 's'}

def finding(sev='major', cap='SCR-01-empty.png', **kw):
    return {'finding_id': 'F1', 'capture': cap, 'screen_id': cap[:6], 'state_id': 'empty', 'dimension': 'composition', 'severity': sev,
            'observed_defect': 'the month total is the same size as each row', 'user_impact': 'the answer to "how much is left" is not found at a glance',
            'recommended_change': 'make the total the hero at display size', 'verification_method': 'recapture SCR-01-empty', **kw}

def go(rv, data, ws, o, ev, max_images=4): return asyncio.run(R.review(rv, data, ws, o['gate']['bind'], ev, max_images))

def test_the_reviewer_sees_screens_and_brief_never_the_builders_self_score(tmp_path):
    ws, data, o, ev = _gate_ws(tmp_path); data.update(provider='openai', model='builder', endpoint='https://example.invalid/v1', api_attempts=3, tokens_used=100)
    rv = Reviewer(answer(3, [finding('minor')]))
    rec = go(rv, data, ws, o, ev)
    sent = rv.sent[0]
    assert rec['status'] == 'PASS' and rec['weighted'] == 1.0 and len(rec['findings']) == 1 and rec['rubric'] == R.RUBRIC_VERSION
    assert len(sent['images']) == 1 and all(n in sent['text'] for n in ('SCR-01-empty.png', 'SCR-02-invalid.png', 'product identity'))
    assert 'hierarchy, labels, colour roles' not in sent['text'] and 'REVIEW.md' not in sent['text'], "the builder's REVIEW.md is never shown"
    assert rec['reviewer'] == {'provider': 'openai', 'model': 'reviewer-x', 'endpoint': 'https://example.invalid/v1', 'relation': 'different-model review'}
    assert set(rec['captures']) == {f'{n}.png' for n in ('SCR-01-default', 'SCR-01-empty', 'SCR-02', 'SCR-02-invalid')} and len(rec['prompt_sha256']) == 1
    assert (data['api_attempts'], data['tokens_used']) == (4, 600), 'the review is charged to the cumulative usage'
    data['model'] = 'reviewer-x'
    assert go(Reviewer(answer()), data, ws, o, ev)['reviewer']['relation'] == 'isolated same-model review'

def test_a_low_dimension_or_a_critical_finding_fails_and_invalid_citations_are_dropped(tmp_path):
    ws, data, o, ev = _gate_ws(tmp_path)
    low = answer(2); low['scores']['identity'] = 1
    rec = go(Reviewer(low), data, ws, o, ev)
    assert rec['status'] == 'FAIL' and rec['below_minimum'] == ['identity'] and R.problems(rec)[0].endswith('identity 1/3, needs 2')
    rec = go(Reviewer(answer(3, [finding('critical'), finding(cap='SCR-07.png'), finding(screen_id='SCR-02')])), data, ws, o, ev)
    assert rec['status'] == 'FAIL' and len(rec['findings']) == 1 and rec['invalid_findings'] == 2, 'a finding must cite a capture it was shown'
    assert 'review F1 critical composition SCR-01-empty.png: the month total' in R.problems(rec)[0]

def test_a_missing_failing_or_off_schema_reviewer_never_passes(tmp_path):
    ws, data, o, ev = _gate_ws(tmp_path)
    for rv, why in ((None, 'no reviewer model configured'), (Reviewer('looks great!'), 'outside the schema'), (Reviewer({'scores': {'identity': 9}}), 'outside the schema'),
                    (Reviewer(RuntimeError('boom')), 'reviewer request failed')):
        rec = go(rv, data, ws, o, ev); assert rec['status'] == R.BLOCKED and why in rec['reason'], rec
    assert data['tokens_unknown_requests'] == 1, 'a failed request is unknown usage, not zero'
    assert 'max_images 0' in go(Reviewer(answer()), data, ws, o, ev, max_images=0)['reason']
    o['budgets']['tokens'] = 1; data['tokens_used'] = 10
    assert 'objective budget' in go(Reviewer(answer()), data, ws, o, ev)['reason'], 'no review request beyond the authorized budget'

def test_the_gate_returns_a_failing_review_for_repair_then_hands_it_to_the_operator(tmp_path):
    ws, data, o, ev = _gate_ws(tmp_path); g = o['gate']
    fail = {**go(Reviewer(answer(3, [finding()])), data, ws, o, ev), 'status': 'FAIL'}
    for n in range(R.MAX_REVIEW_CYCLES - 1):
        g['review'] = fail; g.setdefault('reviews', []).append(fail)
        p = O._submit(o, ws, ev); assert p and p[0].startswith('review F1 major composition') and g['status'] == 'open' and g['review'] is None
    g['review'] = fail; g['reviews'].append(fail)
    assert O._submit(o, ws, ev) == [] and g['status'] == 'submitted', f'after {R.MAX_REVIEW_CYCLES} failing reviews the operator decides'
    assert g['submitted']['readiness']['independent_review'].startswith('FAIL (different-model review') and len(g['submitted']['readiness']['review_history']) == 3

def test_without_a_review_the_submission_says_so(tmp_path):
    ws, data, o, ev = _gate_ws(tmp_path)
    assert O._submit(o, ws, ev) == [] and o['gate']['submitted']['readiness']['independent_review'] == 'VISUAL_REVIEW_BLOCKED: not run'
    ws, data, o, ev = _gate_ws(tmp_path/'2'); o['gate']['review'] = go(Reviewer(answer(2)), data, ws, o, ev)
    assert O._submit(o, ws, ev) == [] and o['gate']['submitted']['readiness']['independent_review'].startswith('PASS (')

def test_the_reviewer_is_an_explicit_operator_setting():
    data = {'root': '/x', 'tokens_used': 0}
    O.create(data, 't', gate={'prd1': 'a', 'prd2': 'b', 'design': 'c', 'prototype': 'd.apk', 'screenshots': 's', 'source': 'l'}, reviewer={'provider': 'openai', 'model': 'm2'})
    assert data['objective_state']['gate']['reviewer'] == {'provider': 'openai', 'model': 'm2'}
    try: O.create({'root': '/x'}, 't', gate={'prd1': 'a', 'prd2': 'b', 'design': 'c', 'prototype': 'd.apk', 'screenshots': 's', 'source': 'l'}, reviewer={'model': 'm2'}); assert False
    except ValueError as e: assert 'reviewer must be' in str(e)

def test_a_capture_after_the_source_changed_is_refused_as_a_stale_build(tmp_path):
    """ADR-0019 §33 (live: 52 captures retaken after code changes): the install records what the build is made from; evidence
    captures from a build whose inputs changed since are refused, captures elsewhere are not."""
    from agent_harness.audit import device_grant
    from agent_harness.state import State
    from agent_harness.tools import Tools
    from agent_harness.types import Call
    from test_core import _png
    from test_device import SimDevice, PKG, DISP
    class Dev(SimDevice):
        async def install(s, p, clean=False): return ['versionCode=1']
        async def observe(s, screenshot=False):
            o = await super().observe(screenshot); o['png'] = _png((20, 90, 160)); return o
        async def environment(s): return DISP
        async def close(s): pass
    ws = tmp_path/'ws'; (ws/'app'/'lib').mkdir(parents=True); (ws/'app'/'lib'/'main.dart').write_text('void main() {}\n'); (ws/'app.apk').write_bytes(b'PK1')
    s = State(tmp_path/'s.db'); data = {'objective_state': {'gate': {'bind': {'source': 'app/lib', 'screenshots': 'proto/screens', 'design': 'DESIGN.md'}}}}
    t = Tools(ws, device=device_grant({'serial': 'sim-1', 'package': PKG, 'install': True}), device_leases=tmp_path/'l'); t.history_source = (s, 'r', data)
    d = Dev(); d.stack = [{'name': 'Home'}]; t.device = d
    cap = lambda p: asyncio.run(t.invoke(Call('c', 'device_capture', {'path': p})))
    try:
        r = asyncio.run(t.invoke(Call('i', 'device_install', {'path': 'app.apk'})))
        m = r.observation['manifest']
        assert r.ok and m['apk_digest'] == d.installed_sha and m['source_digest'] != 'absent' and m['build_command'].startswith('unknown')
        assert cap('proto/screens/SCR-01.png').ok and cap('directions/calm-SCR-01.png').ok
        (ws/'app'/'lib'/'main.dart').write_text('void main() { run(); }\n')
        r = cap('proto/screens/SCR-02.png')
        assert r.code == 'CONFLICT' and r.text.startswith('STALE_BUILD: source_digest changed') and not (ws/'proto/screens/SCR-02.png').exists()
        assert cap('directions/calm-SCR-03.png').code == 'CONFLICT' and cap('notes/scratch.png').ok, 'only evidence folders need the current build'
    finally: asyncio.run(t.close()); s.close()

def test_pursue_reviews_a_ready_prototype_before_the_operator_sees_it(tmp_path):
    from types import SimpleNamespace
    from agent_harness.state import State
    ws, data, o, ev = _gate_ws(tmp_path); s = State(tmp_path/'s.db')
    data.update(history=[{'role': 'user', 'content': 't'}], api_attempts=0, tokens_used=0, provider='openai', model='builder', endpoint='e')
    s.create('r', data); st, d = s.load('r')
    s.record_intents('r', 0, [{'call_id': f'c{i}', 'name': 'device_capture', 'effect': 'file_write', 'args_digest': 'x', 'path': c['path'], 'before': 'absent'} for i, c in enumerate(ev)], d)
    s.record_results('r', 0, [(f'c{i}', 'RESULT_COMMITTED', True, '', [], c, None) for i, c in enumerate(ev)], 'paused', d)
    async def finished(rid, pause_after_turns=None):
        st, d = s.load(rid); d['reason'] = 'model finished'; s.save(rid, 'unverified', d); return 'unverified', d
    rv = Reviewer(answer(3)); k = SimpleNamespace(state=s, run=finished, reviewer=rv, follow_up=lambda *a, **kw: None)
    try:
        status, d = asyncio.run(O.pursue(k, 'r', lambda *a: None))
        g = d['objective_state']['gate']
        assert len(rv.sent) == 1 and g['status'] == 'submitted' and d['objective_state']['status'] == 'awaiting_approval'
        assert g['reviews'][0]['status'] == 'PASS' and 'independent review: PASS (different-model review' in d['objective_state']['stop_reason']
        assert d['api_attempts'] == 1 and d['tokens_used'] == 500 and any(e == 'review' for e, in s.db.execute("SELECT kind FROM events WHERE run_id='r'"))
    finally: s.close()
