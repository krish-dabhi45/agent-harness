"""Fixes from the token audit of the live Qwen two-Bible run (2026-12-16): 731 requests and 107.7M input tokens, most of
them screen re-reads, sleeps, stale taps and screenshot passes thrown away; and the evidence the PRD needed never reached it."""
import asyncio, hashlib, re
from types import SimpleNamespace
from agent_harness.device import AndroidDevice, DeviceError
from agent_harness.kernel import Kernel, _call_names
from agent_harness.prd import check_pair
from agent_harness.providers import error_category
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call, Turn
from agent_harness.audit import device_grant
from test_device import SimDevice, PKG
from test_core import _gate_ws, _png, run
from agent_harness import objective as O

def _tools(tmp_path, **kw):
    t = Tools(tmp_path, device=device_grant({'serial': 'sim-1', 'package': PKG}), device_leases=tmp_path/'l', **kw)
    t.device = SimDevice(); return t

def test_an_action_returns_the_screen_it_led_to_and_a_stale_one_returns_the_current_screen(tmp_path):
    """Live: 144 taps each followed by a device_screen request, 40 taps refused as stale with nothing to act on."""
    t = _tools(tmp_path, allow_write=False); call = lambda name, **a: asyncio.run(t.invoke(Call('c', name, a)))
    try:
        r = call('device_launch'); assert r.ok and 'the screen now:' in r.text and 'New note' in r.text, r.text
        obs = re.search(r'observation ([0-9a-f]{12})', r.text).group(1)
        r = call('device_tap', observation=obs, element='e3')  # New note
        assert r.ok and 'tapped e3' in r.text and 'Title' in r.text, 'the editor it opened is in the same result'
        new = re.search(r'observation ([0-9a-f]{12})', r.text).group(1)
        r = call('device_back', observation=obs)  # the old observation
        assert r.code == 'CONFLICT' and 'Current screen (act on this observation)' in r.text and 'Title' in r.text, r.text
        assert call('device_back', observation=re.search(r'observation ([0-9a-f]{12})', r.text).group(1)).ok and new
    finally: t.device = None; asyncio.run(t.close())

def test_sleep_is_refused_where_device_tools_wait_for_the_screen(tmp_path):
    t = _tools(tmp_path)
    try:
        r = asyncio.run(t.run_command(['sleep', '5']))
        assert r.code == 'INVALID_ARGUMENT' and 'return the screen they led to' in r.text
    finally: t.device = None; asyncio.run(t.close())

def test_launch_route_and_the_installed_build_read_back_from_the_device(tmp_path):
    """F4: a prototype state is opened by its initial route (2 calls per capture instead of ~10). F5: after a harness restart
    the installed build is read from the device, so captures are not recorded without a build."""
    d = AndroidDevice('emulator-5554', PKG, tmp_path/'l', {}); sent = []
    apk = 'a' * 64
    async def sh(cmd, **kw):
        sent.append(cmd)
        if cmd.startswith('cmd package resolve-activity'): return f'{PKG}/.Main\n'
        if cmd.startswith('pm path'): return f'package:/data/app/~~x==/{PKG}-y==/base.apk\n'
        if cmd.startswith('sha256sum'): return f'{apk}  /data/app/~~x==/{PKG}-y==/base.apk\n'
        return ''
    d._sh = sh
    asyncio.run(d.launch(route='/SCR-09-format'))
    assert any(c.startswith('am force-stop') for c in sent) and sent[-1].endswith('--es route /SCR-09-format'), sent
    try: asyncio.run(d.launch(route='/x; rm -rf /')); raise AssertionError('a route reaches the device shell: refused')
    except DeviceError as e: assert e.code == 'INVALID_ARGUMENT'
    assert asyncio.run(d.installed_build()) == apk
    async def split(cmd, **kw): return 'package:/a/base.apk\npackage:/a/split_x.apk\n'
    d._sh = split; assert asyncio.run(d.installed_build()) is None, 'a split install has no single file hash'

def test_a_capture_names_the_files_from_another_build(tmp_path):
    """F6 live: four builds were mixed in one folder and the model learnt it at submission, after 25 captures."""
    (tmp_path/'shots').mkdir(); old = _png((1, 2, 3)); (tmp_path/'shots'/'SCR-01.png').write_bytes(old); (tmp_path/'shots'/'SCR-02.png').write_bytes(_png((4, 5, 6)))
    rows = [{'name': 'device_capture', 'ok': True, 'observation': {'sha256': hashlib.sha256(old).hexdigest(), 'build': 'b1'}}]
    t = Tools(tmp_path); t.history_source = (SimpleNamespace(actions=lambda rid: rows), 'r', {})
    try:
        assert t._other_builds('shots/SCR-03.png', 'b2') == ['SCR-01.png', 'SCR-02.png'], 'an older build, and a file no capture made'
        assert t._other_builds('shots/SCR-01.png', 'b1') == ['SCR-02.png'], 'the file being written is not its own conflict'
    finally: asyncio.run(t.close())

def test_the_gate_names_exactly_the_captures_to_retake(tmp_path):
    """Live: "some screens were captured before any device_install" named no file; the model deleted all 25, 14 of them valid."""
    ws, data, o, ev = _gate_ws(tmp_path)
    ev[1] = {**ev[1], 'build': None}
    problems, _ = O.readiness(o['gate']['bind'], ws, ev)
    unlinked = [p for p in problems if p.startswith('captured with no installed build')]
    assert unlinked and unlinked[0].endswith(': SCR-01-empty.png'), problems

def test_every_recorded_screen_is_cited_or_explicitly_left_out():
    """Live: an app's reading plans (12 recorded states) were dropped from the PRD and nothing noticed."""
    prd1 = ('## Requirements\n- R-01 · Home · mandatory · RETAIN [evidence: a:S01]\n## Acceptance criteria\n- R-01: Home shows notes.\n')
    prd2 = ('## Screen inventory\n- SCR-01 · Home · states: default\n## Navigation graph\n- SCR-01 -> SCR-01 · refresh\n'
            '## Requirement mapping\n| R-01 | SCR-01 |\n'
            '## UX improvements\n| UX-01 | a:S01 | R-01 | the newest note sits below every older note | newest first under date headers | the latest note is reached at once | count scrolls to reach the newest note | the newest note is visible with no scroll |\n')
    r = check_pair(prd1, prd2, {'a:S01', 'a:S02', 'a:E01'})
    assert r['problems'] == ['a:S02: a screen the audit recorded is cited by no requirement (cite it, or leave it out with an EXCLUDE requirement that cites it and gives the rationale)']
    prd1x = prd1.replace('## Acceptance', '- R-02 · Plans · optional · EXCLUDE [evidence: a:S02] [rationale: operator scope]\n## Acceptance')
    assert check_pair(prd1x, prd2, {'a:S01', 'a:S02', 'a:E01'})['valid'], 'an explicit exclusion that cites it is a decision'

def test_the_output_limit_of_the_run_replaces_the_adapter_default(tmp_path):
    """Live: --max-output 32768 never applied (min with the adapter's 8192), so replies with reasoning were cut off."""
    seen = []
    class P:
        name, model, max_output = 'fixture', 'm', 8192
        def start(s, task, images): return [{'role': 'user', 'content': task}]
        async def turn(s, h, specs, emit): seen.append(s.max_output); h.append({'role': 'assistant', 'content': 'done'}); return Turn(text='done')
        def add_results(s, h, c, r): pass
        async def close(s): pass
    st = State(tmp_path/'s.db'); t = Tools(tmp_path)
    try:
        k = Kernel(P(), t, st, context={'window': 1_048_576, 'max_output': 32768, 'source': 'operator'})
        run(k.run(k.create('t'))); assert seen == [32768]
    finally: asyncio.run(t.close()); st.close()

def test_skill_guidance_is_never_pruned_and_old_screens_go_first():
    history = [{'role': 'user', 'content': 't'},
               {'role': 'assistant', 'tool_calls': [{'id': 's1', 'function': {'name': 'skill_load', 'arguments': '{}'}}]},
               {'type': 'function_call', 'call_id': 'd1', 'name': 'device_screen'},
               {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 'r1', 'name': 'read_file'}]}]
    assert _call_names(history) == {'s1': 'skill_load', 'd1': 'device_screen', 'r1': 'read_file'}

def test_a_stream_ended_by_an_error_is_retried_but_an_image_refusal_is_not():
    import openai, httpx
    req = httpx.Request('POST', 'http://x')
    assert error_category(openai.APIError('upstream connect error', req, body=None)) == ('server', None)
    assert error_category(openai.APIError('this model does not support images', req, body=None)) == ('internal', None)

def test_a_target_below_what_can_be_pruned_keeps_the_latest_turns_results(tmp_path):
    """Live: real context 104k, target 96k, nothing older left to prune: every result was pruned one turn after it arrived and the
    model re-ran the same command 9 times. Over the target (not the window) the last turns' results stay."""
    from test_core import openai_server, big_files, FC, DONE
    from agent_harness.providers import OpenAIProvider
    async def case():
        ws = tmp_path/'ws'; ws.mkdir(); big_files(ws)
        log, client = openai_server([9000, 9000, 9000], [FC('call_1', 'big.txt'), FC('call_2', 'big2.txt'), DONE])
        s = State(tmp_path/'s.db'); t = Tools(ws, blobs=tmp_path/'blobs')
        try:
            k = Kernel(OpenAIProvider('m', client), t, s, context={'window': 100000, 'max_output': None, 'source': 'test', 'target': 2000}); rid = k.create('t')
            status, data = await k.run(rid)
            last = [b for path, b in log if path.endswith('/responses')][-1]['input']
            assert status == 'unverified' and not any('history_get(seq=' in str(x.get('output')) for x in last), 'both results are from the last 3 turns'
        finally: await t.close(); s.close()
    asyncio.run(case())

def test_a_launch_waits_out_the_empty_focus_of_a_cold_start(tmp_path):
    """Live: three route launches in a row returned 'a system window is in front' during a 10 s cold start; the run blocked."""
    t = _tools(tmp_path, allow_write=False); real = t.device.observe; n = {'reads': 0}
    async def observe(screenshot=False):
        n['reads'] += 1; o = await real(screenshot)
        return {**o, 'package': None, 'activity': None} if n['reads'] <= 2 else o
    t.device.observe = observe
    try:
        r = asyncio.run(t.invoke(Call('c', 'device_launch', {})))
        assert r.ok and n['reads'] == 3 and 'New note' in r.text, r.text
    finally: t.device = None; asyncio.run(t.close())
