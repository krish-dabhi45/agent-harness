"""Fixes from the design audit of the live Qwen two-Bible prototype (2026-12-16): the design skills were offered and never loaded,
no image was ever looked at (0 read_image in 732 requests), no direction was rendered, and the screens copied the reference's
words while dropping its colour and imagery (0-8 % coloured, one hue)."""
import asyncio, re
from types import SimpleNamespace
from agent_harness import design as D, objective as O
from agent_harness.tools import Tools
from agent_harness.types import Call
from test_core import _gate_ws, _png, _capture, EXPENSE

def _tools(tmp_path, rows, offered=('app-audit', 'android-app-build', 'frontend-design', 'app-design-review')):
    t = Tools(tmp_path); t.skills = SimpleNamespace(offered=dict.fromkeys(offered))
    data = {'objective_state': {'gate': {'bind': {'prd1': 'PRD-1.md', 'prd2': 'PRD-2.md', 'design': 'DESIGN.md', 'screenshots': 'proto/screens', 'source': 'app/lib'}}}}
    t.history_source = (SimpleNamespace(actions=lambda rid: rows), 'r', data); return t

def test_a_step_is_refused_until_its_skills_are_loaded_and_design_waits_for_rendered_directions(tmp_path):
    rows = []; t = _tools(tmp_path, rows)
    try:
        r = t._needs('device_audit', {})
        assert r.code == 'DEPENDENCY_MISSING' and 'skill_load("app-audit")' in r.text
        r = t._needs('write_file', {'path': 'DESIGN.md', 'content': 'x'})
        assert 'skill_load("android-app-build"), skill_load("frontend-design")' in r.text, 'only offered skills are asked for'
        assert t._needs('write_file', {'path': 'app/lib/x.dart'}).text.count('skill_load') == 1 and t._needs('read_file', {'path': 'DESIGN.md'}) is None
        rows += [{'name': 'skill_load', 'ok': True, 'observation': {'name': n}} for n in ('android-app-build', 'frontend-design')]
        r = t._needs('write_file', {'path': 'DESIGN.md', 'content': 'x'})
        assert 'comes after creative direction' in r.text and 'DIRECTIONS.md' in r.text and 'differ visibly' in r.text
        (tmp_path/'DIRECTIONS.md').write_text('a; b'); (tmp_path/'directions').mkdir()
        for d, c in (('calm', (240, 240, 230)), ('bold', (30, 90, 200))):
            rows.append({'name': 'device_capture', 'ok': True, 'observation': _capture(tmp_path, f'directions/{d}-SCR-01.png', _png(c), 'b')})
        assert t._needs('write_file', {'path': 'DESIGN.md', 'content': 'x'}) is None
        r = t._needs('device_capture', {'path': 'proto/screens/SCR-01.png'}); assert 'skill_load("app-design-review")' in r.text
        assert 'The harness refuses these steps' not in (t.entries.get('skill_load') or ('',))[0], 'no skills at construction: no listing'
    finally: asyncio.run(t.close())

def test_the_reference_screens_arrive_as_one_numbered_image(tmp_path):
    w, h, px = D.png_rgb(D.sheet([(7, _png((200, 30, 30))), (12, _png((30, 30, 200)))], cols=2, step=2), step=1)
    assert (w, h) == (2 * 20 + 30, 40 + 20) and (0, 0, 0) in px, 'two thumbnails side by side, numbers drawn in black'
    assert D.look(_png((30, 90, 200)))['coloured'] == 1.0 and D.look(_png((245, 245, 240)))['coloured'] == 0.0
    (tmp_path/'a'/'screens').mkdir(parents=True); (tmp_path/'a'/'screens'/'SHEET-1.png').write_bytes(_png((1, 2, 3)))
    (tmp_path/'a'/'REFERENCE-PRD-2.md').write_text('# PRD-2\n### S01 · Home — D01\n')
    t = Tools(tmp_path)
    try:
        r = asyncio.run(t.invoke(Call('c', 'read_file', {'path': 'a/REFERENCE-PRD-2.md'})))
        assert r.image and 'SHEET-1.png' in r.text, 'the wireframes come with their pictures'
        assert not asyncio.run(t.invoke(Call('c', 'read_file', {'path': 'a/REFERENCE-PRD-2.md', 'start': 2}))).image, 'paging does not resend it'
    finally: asyncio.run(t.close())

def test_readiness_refuses_copied_words_grey_screens_and_unreviewed_captures(tmp_path):
    ws, data, o, ev = _gate_ws(tmp_path)
    assert O.readiness(o['gate']['bind'], ws, ev)[0] == []
    for c in ev[:3]: c['look'] = {'coloured': 0.002, 'hues': 1}
    ev[0]['findings'] = [{'check': 'copied-text', 'severity': 'major', 'element': 'Daily Faith Journey', 'detail': 'x'}]
    (ws/'REVIEW.md').write_text('pass | SCR-01-default.png | ok')
    p = O.readiness(o['gate']['bind'], ws, ev)[0]
    assert any(x.startswith('wording copied from a reference app') and 'SCR-01-default.png "Daily Faith Journey"' in x for x in p), p
    assert any(x.startswith('3 of 4 screens are monochrome') for x in p) and any(x.startswith('REVIEW.md: no review line for SCR-01-empty.png') for x in p)
    (ws/'DIRECTIONS.md').unlink(); assert any(x.startswith('creative direction: write DIRECTIONS.md') for x in O.readiness(o['gate']['bind'], ws, ev)[0])

def test_the_contract_asks_for_a_reference_critique_per_screen_and_an_operator_call_for_no_imagery():
    prd1, prd2 = ((EXPENSE/f).read_text(encoding='utf-8') for f in ('PRD-1.md', 'PRD-2.md'))
    design = (EXPENSE/'DESIGN.md').read_text(encoding='utf-8').replace('{assets}', '- none: the product is text-first and calm')
    c = D.contract(design.replace('reference: ref:D01; improve:', 'improve: short;'), prd1, prd2)['criteria']
    assert 'SCR-01: no "reference:' in c['G10-reference-critique']['error'] and 'SCR-01: no "improve:' in c['G10-reference-critique']['error']
    assert '"none" is the operator\'s decision' in c['G9-assets']['error']

def test_a_wrapped_improve_line_and_a_named_contrast_pair_are_read_as_written():
    """Live DESIGN.md: the improve clause wrapped onto a second line, and the bg row said "ink on bg 15.35:1"."""
    prd1, prd2 = ((EXPENSE/f).read_text(encoding='utf-8') for f in ('PRD-1.md', 'PRD-2.md'))
    design = (EXPENSE/'DESIGN.md').read_text(encoding='utf-8').replace('{assets}', '- none: operator decided no imagery')
    wrapped = design.replace('improve: the month total is a small label among equal rows -> a large total',
                             'improve: the month total is a small label among\n  equal rows -> a large total')
    assert D.contract(wrapped, prd1, prd2)['criteria']['G10-reference-critique']['ok']
    tok = D.tokens(design); ratio = D.contrast(tok['ink']['light'], tok['bg']['light'])
    named = re.sub(r'(\| bg \|[^\n]*\|)([^|\n]*)\|\n', lambda m: m.group(1) + f' ink on bg {ratio:.2f}:1 |\n', design, count=1)
    assert f'ink on bg {ratio:.2f}:1' in named and D.contract(named, prd1, prd2)['criteria']['G2-stated-contrast']['ok']
