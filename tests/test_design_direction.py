"""Fixes from the design audit of the live Qwen two-Bible prototype (2026-12-16): the design skills were offered and never loaded,
no image was ever looked at (0 read_image in 732 requests), no direction was rendered, and the screens copied the reference's
words while dropping its colour and imagery (0-8 % coloured, one hue)."""
import asyncio, re
import pytest
from types import SimpleNamespace
from agent_harness import design as D, objective as O
from agent_harness.tools import Tools
from agent_harness.types import Call
from test_core import _gate_ws, _png, _capture, EXPENSE, DIRECTIONS_MD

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
        assert 'skill_load("android-app-build")' in r.text and 'frontend-design' not in r.text, 'ADR-0019 §21: a web style skill no longer gates mobile design'
        assert t._needs('write_file', {'path': 'app/lib/x.dart'}).text.count('skill_load') == 1 and t._needs('read_file', {'path': 'DESIGN.md'}) is None
        rows += [{'name': 'skill_load', 'ok': True, 'observation': {'name': n}} for n in ('android-app-build', 'frontend-design')]
        r = t._needs('write_file', {'path': 'DESIGN.md', 'content': 'x'})
        assert 'comes after creative direction' in r.text and 'DIRECTIONS.md' in r.text and '"- primary interaction:"' in r.text
        (tmp_path/'directions').mkdir()
        for d, c in (('calm', (240, 240, 230)), ('bold', (30, 90, 200)), ('roll', (200, 60, 40))):
            for s in ('SCR-01', 'SCR-03'): rows.append({'name': 'device_capture', 'ok': True, 'observation': _capture(tmp_path, f'directions/{d}-{s}.png', _png(c), 'b')})
        # a palette swap: three sections whose structure is the same decision in other colours
        swap = re.sub(r'(## \w+ [^\n]*\n)(?:- [^\n]*\n)+', lambda m: m.group(1) + DIRECTIONS_MD.split('## bold')[0].split('\n', 1)[1], DIRECTIONS_MD)
        (tmp_path/'DIRECTIONS.md').write_text(swap)
        assert 'differ in fewer than two of composition' in t._needs('write_file', {'path': 'DESIGN.md', 'content': 'x'}).text
        (tmp_path/'DIRECTIONS.md').write_text(DIRECTIONS_MD)
        assert t._needs('write_file', {'path': 'DESIGN.md', 'content': 'x'}) is None
        r = t._needs('device_capture', {'path': 'proto/screens/SCR-01.png'}); assert 'skill_load("app-design-review")' in r.text
        assert 'The harness refuses these steps' not in (t.entries.get('skill_load') or ('',))[0], 'no skills at construction: no listing'
    finally: asyncio.run(t.close())

def test_the_reference_screens_arrive_as_one_numbered_image(tmp_path):
    w, h, px = D.png_rgb(D.sheet([(7, _png((200, 30, 30))), (12, _png((30, 30, 200)))], cols=2, step=2), step=1)
    assert (w, h) == (2 * 20 + 30, 40 + 20) and (0, 0, 0) in px, 'two thumbnails side by side, numbers drawn in black'
    assert D.look(_png((30, 90, 200)))['coloured'] == 1.0 and D.look(_png((245, 245, 240)))['coloured'] == 0.0
    (tmp_path/'a'/'screens').mkdir(parents=True); (tmp_path/'a'/'screens'/'SHEET-1.png').write_bytes(_png((1, 2, 3)))
    (tmp_path/'a'/'REFERENCE-PRD-2.md').write_text('# PRD-2\n### S01 · Home — D01\n', encoding='utf-8')  # Windows' default code page is not UTF-8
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
    # ADR-0019 §32 withdrew the colour floor (ADR-0018 slice): a restrained screen is judged by the review, never blocked by a pixel share
    assert not any('monochrome' in x for x in p) and any(x.startswith('REVIEW.md: no review line for SCR-01-empty.png') for x in p)
    (ws/'DIRECTIONS.md').unlink(); assert any(x.startswith('creative direction: write DIRECTIONS.md') for x in O.readiness(o['gate']['bind'], ws, ev)[0])

def test_the_contract_asks_for_a_reference_critique_per_screen_and_an_operator_call_for_no_imagery():
    prd1, prd2 = ((EXPENSE/f).read_text(encoding='utf-8') for f in ('PRD-1.md', 'PRD-2.md'))
    design = (EXPENSE/'DESIGN.md').read_text(encoding='utf-8').replace('{assets}', '- none: the product is text-first and calm')
    c = D.contract(design.replace('reference: ref:D01; improve:', 'improve: short;'), prd1, prd2)['criteria']
    assert 'SCR-01: no "reference:' in c['G10-reference-critique']['error'] and 'SCR-01: no "improve:' in c['G10-reference-critique']['error']
    assert 'recorded decision' in c['G9-assets']['error']
    said = design.replace('- none: the product is text-first and calm', '- none: operator decided no imagery')
    assert not D.contract(said, prd1, prd2)['criteria']['G9-assets']['ok'], 'ADR-0019 §26: text in DESIGN.md is not the operator\'s decision'
    assert D.contract(said, prd1, prd2, imagery_none='a text-first reader')['criteria']['G9-assets']['ok']
    assert not D.contract(design.replace('## Creative brief', '## Brief'), prd1, prd2)['criteria']['G11-creative-brief']['ok']
    generic = re.sub(r'(- central visual idea:)[^\n]*', r'\1 a modern clean premium minimal and intuitive look', design)
    assert 'central visual idea' in D.contract(generic, prd1, prd2)['criteria']['G11-creative-brief']['error'], 'adjectives are not a brief'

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

def test_blank_bands_are_measured_not_judged():
    from agent_harness.design import png_encode
    w, h = 40, 100
    # content rows vary across x (text, icons); the band rows are one flat colour
    px = bytearray(b''.join(bytes((250, 250, 250)) * w if 20 <= y < 70 else b''.join(bytes((x * 6 % 255, 40, 90)) for x in range(w)) for y in range(h)))
    band = D.look(png_encode(w, h, px))['blank_band']
    assert 0.55 <= band <= 0.65, band  # 50 empty rows of the 84-row content area (rows 6-90 %)
    assert D.look(_png((30, 90, 200)))['blank_band'] == 1.0 and D.BLANK_BAND == 0.35

def test_the_ux_matrix_cites_audited_defects_and_is_required_once_a_reference_was_audited(tmp_path):
    """ADR-0019 §27: feature parity is the minimum; each improvement cites what the audit saw, the requirement it serves and how it is measured."""
    from agent_harness.prd import check_pair, ux_improvements
    reqs = {'R-01': ('mandatory', 'RETAIN')}
    row = '| UX-01 | a:S01 | R-01 | the newest note sits below every older note | newest first | reached at once | count scrolls to reach the newest note | the newest note is visible with no scroll |'
    assert ux_improvements([row], reqs, {'a:S01'}) == []
    assert ux_improvements([row.replace('a:S01', 'a:S77')], reqs, {'a:S01'}) == ['UX-01: cites a:S77, which no audit evidence defines'], 'no invented defect'
    assert ux_improvements([row.replace('| R-01 |', '| R-09 |')], reqs, {'a:S01'}) == ['UX-01: names R-09, which PRD-1 does not define']
    assert 'measurement "faster" is under 5 words' in ux_improvements([row.replace('count scrolls to reach the newest note', 'faster')], reqs, {'a:S01'})[0]
    assert 'has no "| UX-nn' in ux_improvements([], reqs, {'a:S01'})[0]
    ws, data, o, ev = _gate_ws(tmp_path)
    assert not any('UX improvements' in p for p in O.readiness(o['gate']['bind'], ws, ev)[0]), 'no reference audited: not required'
    (ws/'audit'/'ref').mkdir(parents=True); (ws/'audit'/'ref'/'EVIDENCE.md').write_text('- S01 · Home\n', encoding='utf-8')
    assert any('"## UX improvements" has no' in p for p in O.readiness(o['gate']['bind'], ws, ev)[0]), 'an audited reference makes it required'
    assert check_pair('## Requirements\n', '## Screen inventory\n')['valid'] is False and not any('UX' in p for p in check_pair('', '')['problems'])

def test_motion_is_specified_with_purpose_duration_and_reduced_motion():
    prd1, prd2 = ((EXPENSE/f).read_text(encoding='utf-8') for f in ('PRD-1.md', 'PRD-2.md'))
    design = (EXPENSE/'DESIGN.md').read_text(encoding='utf-8').replace('{assets}', '- none: x')
    assert D.contract(design, prd1, prd2)['criteria']['G12-motion']['ok']
    slow = design.replace('| 200 |', '| 900 |'); bare = design.replace('| sheet appears without movement |', '| - |')
    assert 'M-01: duration "900"' in D.contract(slow, prd1, prd2)['criteria']['G12-motion']['error']
    assert 'M-01: needs trigger' in D.contract(bare, prd1, prd2)['criteria']['G12-motion']['error']
    assert 'no "## Motion" row' in D.contract(design.replace('## Motion', '## Movement'), prd1, prd2)['criteria']['G12-motion']['error']

def test_one_screen_context_is_compiled_from_the_bound_documents_and_the_journal(tmp_path):
    """ADR-0019 §25: the packet for one screen, so the model does not re-read whole PRDs and DESIGN.md per screen."""
    ws, data, o, ev = _gate_ws(tmp_path)
    o['gate']['review'] = {'findings': [{'finding_id': 'F1', 'screen_id': 'SCR-01', 'severity': 'major', 'dimension': 'composition', 'observed_defect': 'total is small', 'recommended_change': 'make it the hero'}]}
    rows = [{'name': 'device_capture', 'ok': True, 'observation': c} for c in ev]
    t = Tools(ws); t.history_source = (SimpleNamespace(actions=lambda rid: rows), 'r', data)
    try:
        r = asyncio.run(t.invoke(Call('c', 'screen_context', {'screen': 'SCR-01'})))
        assert r.ok and r.text.startswith('SCR-01 context') and '## Design entry (DESIGN.md)' in r.text and '## Requirements it serves (PRD-1)' in r.text
        assert 'proto/screens/SCR-01-empty.png' in r.text and 'proto/screens/SCR-02.png' not in r.text, 'only this screen\'s captures'
        assert 'F1 major composition: total is small -> make it the hero' in r.text and '| M-01 |' in r.text and 'product identity' in r.text
        assert asyncio.run(t.invoke(Call('c', 'screen_context', {'screen': 'SCR-99'}))).code == 'NOT_FOUND'
        assert 'screen_context' not in t.policy()['tools'], 'runs created before it still resume'
    finally: asyncio.run(t.close())

def test_sixteen_bit_screenshots_decode_like_eight_bit():
    """CI 2026-12-17: the iOS simulator writes 16-bit RGBA PNGs; the harness read none of them (Android writes 8-bit)."""
    import struct, zlib
    w, h = 3, 2
    def png(depth, rows):
        chunk = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d) & 0xffffffff)
        return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, depth, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(b''.join(rows))) + chunk(b'IEND', b'')
    px = [[(200, 30, 10), (0, 120, 250), (90, 90, 90)], [(1, 2, 3), (250, 250, 250), (60, 180, 60)]]
    c16 = lambda c: b''.join(struct.pack('>H', v * 257) for v in (*c, 255))  # 16-bit channel = 8-bit value * 257
    raw16 = [b'\x00' + b''.join(c16(c) for c in px[0])]
    row = b''.join(c16(c) for c in px[1]); bpp = 8  # second row with the Sub filter, so 16-bit pixel strides are exercised
    raw16.append(b'\x01' + bytes((row[i] - (row[i - bpp] if i >= bpp else 0)) & 255 for i in range(len(row))))
    assert D.png_rgb(png(16, raw16), step=1) == (w, h, [c for r in px for c in r])
    with pytest.raises(ValueError, match='unsupported'): D.png_rgb(png(4, raw16), step=1)
