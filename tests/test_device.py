# P4.5/P6.4 reference audit (ADR-0011): device normalization, lease/ownership, explorer, PRD validation, tool grant.
#
# Device-free. Normalization tests use hierarchies recorded from the real emulator (tests/fixtures/android/hierarchies.json).
# Explorer tests drive a SIMULATED notes app (SimDevice below, written from the fixture's Java source); they verify the
# exploration logic and fault handling, not device behaviour. Live device evidence: docs/evidence/phase4-device.json.
import asyncio
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path
import pytest
from agent_harness import device as dev
from agent_harness.device import AndroidDevice
from agent_harness.device import DeviceError
from agent_harness.device import Lease
from agent_harness.device import elements
from agent_harness.device import signature
from agent_harness.audit import Explorer
from agent_harness.audit import device_grant
from agent_harness.prd import generate
from agent_harness.prd import check
from agent_harness.state import State

H = json.loads((Path(__file__).parent/'fixtures'/'android'/'hierarchies.json').read_text())
PKG = 'dev.harness.notes'
def real(n): return elements(H[n], PKG)

# ── normalization (real recorded hierarchies) ──
def test_real_hierarchies_flags_and_state_identity():
    a, b = real('editor_a'), real('editor_b')
    save = lambda els: next(e for e in els if e.get('text') == 'Save')
    assert 'disabled' in save(a)['flags'] and 'disabled' not in save(b)['flags']
    focus = (PKG, 'EditorActivity')
    assert signature(focus, a) != signature(focus, b), 'enabling Save is a different state'
    h1, h2 = real('home_empty'), real('home_empty')
    h2 = [dict(e, text='Opened at 23:59:59') if e['rid'].endswith('opened_at') else e for e in h2]
    assert signature((PKG, 'HomeActivity'), h1) == signature((PKG, 'HomeActivity'), h2), 'a clock text does not create a new state'
    assert real('launcher') == [], 'launcher windows are not the app'
    assert [e.get('text') for e in real('delete_dialog') if 'clickable' in e['flags']] == ['Cancel', 'Delete']

def test_foreign_windows_dropped_idless_kept():
    h = {'elements': [{'enabled': False, 'c': [
        {'b': '[0,0][10,10]', 'c': [{'b': '[0,0][5,5]', 'rid': f'{PKG}:id/a', 'txt': 'A', 'clickable': True}]},
        {'b': '[0,5][10,10]', 'c': [{'b': '[0,5][2,7]', 'rid': 'com.google.android.inputmethod.latin:id/k', 'txt': 'q', 'clickable': True}]},
        {'b': '[0,0][10,1]', 'c': [{'b': '[0,0][3,1]', 'txt': 'Flutter', 'clickable': True, 'focused': True}]}]}]}
    els = elements(h, PKG)
    assert [e['text'] for e in els] == ['A', 'Flutter'] and els[1]['flags'] == ['clickable']

# ── lease, validation, ownership ──
def test_lease_is_exclusive_and_released_when_holder_dies(tmp_path):
    a = Lease(tmp_path, 'emulator-5554', {'run_id': 'a'}); a.acquire()
    with pytest.raises(DeviceError) as e: Lease(tmp_path, 'emulator-5554', {'run_id': 'b'}).acquire()
    assert e.value.code == 'DEVICE_BUSY' and '"run_id": "a"' in str(e.value)
    a.release()
    holder = subprocess.Popen([sys.executable, '-c', textwrap.dedent(f'''
        import sys, time; sys.path.insert(0, {str(Path(dev.__file__).parent.parent)!r})
        from agent_harness.device import Lease
        Lease({str(tmp_path)!r}, 'emulator-5554', {{'run_id': 'c'}}).acquire(); print('held', flush=True); time.sleep(60)''')], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == 'held'
    with pytest.raises(DeviceError): Lease(tmp_path, 'emulator-5554', {}).acquire()
    holder.kill(); holder.wait()
    b = Lease(tmp_path, 'emulator-5554', {'run_id': 'd'}); b.acquire(); b.release()  # the kernel dropped the dead holder's lock

def test_arguments_reaching_the_device_shell_are_validated(tmp_path):
    for pkg in ('dev.x; reboot', 'x', '../a.b'):
        with pytest.raises(DeviceError): AndroidDevice('emulator-5554', pkg, tmp_path, {})
    with pytest.raises(DeviceError): AndroidDevice('emu $(id)', PKG, tmp_path, {})
    d = AndroidDevice('emulator-5554', PKG, tmp_path, {})
    for bad in ('a;reboot', 'x`id`', '$(id)', 'a' * 65, ''):
        with pytest.raises(DeviceError) as e: asyncio.run(d.type_text('0'*12, 'e1', bad))
        assert e.value.code == 'INVALID_ARGUMENT'
    with pytest.raises(ValueError): device_grant({'serial': 'emulator-5554', 'package': 'not a package'})

def test_other_automation_is_reported_never_terminated(tmp_path):
    d = AndroidDevice('emulator-5554', PKG, tmp_path, {}); sent = []
    async def sh(cmd, **kw):
        sent.append(cmd)
        return '  PID ARGS\n 4242 app_process / com.mobilenext.mobilecli.DeviceServer\n 77 dev.mobile.maestro\n' if cmd.startswith('ps') else ''
    d._sh = sh
    with pytest.raises(DeviceError) as e: asyncio.run(d._refuse_foreign(driver_too=True))
    assert e.value.code == 'DEVICE_BUSY' and 'mobilecli' in str(e.value) and 'dev.mobile.maestro (pid 77' in str(e.value)
    assert not any('kill' in c or 'force-stop' in c for c in sent)
    d.driver_pid = '77'  # the driver this run started is not foreign
    sent.clear(); d._sh = lambda cmd, **kw: _ps_only_driver(cmd, sent)
    assert asyncio.run(d._refuse_foreign(driver_too=True)) == '77'

async def _ps_only_driver(cmd, sent):
    sent.append(cmd); return '  PID ARGS\n 77 dev.mobile.maestro\n'

# ── simulated notes app (mirrors tests/fixtures/android/notes/src; SIMULATION, not a device) ──
class SimDevice:
    package, serial, app_version = PKG, 'sim-1', ['versionCode=1']
    def __init__(s, stale_once=False, fail_at=None, hold=None, pin_error='PIN must be 4 digits'):
        s.pin_error = pin_error  # an error text that states no format leaves the valid value to judgement
        s.notes, s.dark, s.stack, s.log, s.stats = [], False, [], [], {'reads': 0, 'actions': 0, 'restarts': 0, 'read_ms': 0, 'cold_ms': 0}
        s.stale_once, s.fail_at, s.hold, s.n, s.last, s.clock = stale_once, fail_at, hold, 0, None, 0
    def _top(s): return s.stack[-1] if s.stack else None
    def _els(s):
        t, out = s._top(), []
        def add(cls, rid, text=None, hint=None, clickable=True, disabled=False, checked=False):
            flags = (['clickable'] if clickable else []) + (['checked'] if checked else []) + (['disabled'] if disabled else [])
            out.append({'ref': f'e{len(out)+1}', 'cls': cls, 'rid': f'{PKG}:id/{rid}' if rid.isidentifier() else rid, **({'text': text} if text else {}),
                        **({'hint': hint} if hint else {}), 'flags': flags, 'bounds': [0, 100*len(out), 100, 100*len(out)+90], 'at': [50, 100*len(out)+45]})
        name = t['name']
        if name == 'Home':
            s.clock += 1; add('TextView', 'home_title', 'Notes', clickable=False); add('TextView', 'opened_at', f'Opened at 12:00:{s.clock:02d}', clickable=False)
            add('Button', 'new_note', 'New note')
            if not s.notes: add('TextView', 'empty_label', 'No notes yet', clickable=False)
            for title, _ in s.notes: add('Button', 'note_row', title)
            add('Button', 'open_settings', 'Settings'); add('Button', 'upgrade', 'Upgrade to Pro')
        elif name == 'Editor':
            add('EditText', 'title_input', t['title'] or None, hint=None if t['title'] else 'Title'); add('EditText', 'body_input', t['body'] or None, hint=None if t['body'] else 'Body')
            add('Button', 'save', 'Save', disabled=not t['title'].strip()); add('Button', 'cancel', 'Cancel')
        elif name == 'Detail':
            if t.get('dialog'):  # as recorded on the emulator (hierarchies.json['delete_dialog']): only the dialog's elements
                add('TextView', 'android:id/alertTitle', 'Delete this note?', clickable=False); add('Button', 'android:id/button2', 'Cancel'); add('Button', 'android:id/button1', 'Delete')
            else:
                title, body = s.notes[t['i']]; add('TextView', 'detail_title', title, clickable=False); add('TextView', 'detail_body', body or '(no body)', clickable=False); add('Button', 'delete', 'Delete')
        elif name == 'Settings':
            add('Switch', 'dark_mode', 'Dark mode', checked=s.dark); add('Switch', 'require_pin', 'Require PIN', checked=t['pin'])
            if t['pin']:
                add('EditText', 'pin_input', t['pin_text'] or None, hint=None if t['pin_text'] else 'PIN'); add('Button', 'set_pin', 'Set PIN')
                if t['pin_result'] == 'bad': add('TextView', 'pin_error', s.pin_error, clickable=False)
                if t['pin_result'] == 'ok': add('TextView', 'pin_status', 'PIN saved', clickable=False)
            add('Button', 'open_about', 'About'); add('Button', 'reset', 'Reset all data')
        elif name == 'About':
            add('TextView', 'about_name', 'Notes Fixture 1.0', clickable=False)
        return out
    async def observe(s, screenshot=False):
        s.n += 1; s.stats['reads'] += 1
        if s.fail_at and s.n == s.fail_at: raise DeviceError('UNAVAILABLE', 'Maestro driver failed 4 times; recovery budget exhausted (simulated)')
        if s.hold and s.n == s.hold[0]: s.hold[1].set(); await asyncio.sleep(3600)
        t = s._top()
        pkg, act = (PKG, t['name']+'Activity') if t else ('com.android.launcher', 'Launcher')
        els = s._els() if t else []
        s.last = {'id': f'{s.n:012x}', 'package': pkg, 'activity': act, 'elements': els, 'state': signature((pkg, act), els), 'raw': {'n': s.n}, 'mono': 0}
        return s.last
    def in_app(s, o): return o['package'] == PKG
    async def screenshot(s): return b'\x89PNG\r\n\x1a\nsim'
    def _el(s, obs_id, ref):
        if not s.last or s.last['id'] != obs_id: raise DeviceError('STALE_SCREEN', 'stale')
        if s.stale_once: s.stale_once = False; raise DeviceError('STALE_ELEMENT', 'moved (simulated)')
        return next(e for e in s.last['elements'] if e['ref'] == ref)
    async def tap(s, obs_id, ref):
        e, t = s._el(obs_id, ref), s._top(); rid = e['rid'].split('/')[-1]; s.stats['actions'] += 1; s.last = None
        if rid == 'new_note': s.stack.append({'name': 'Editor', 'title': '', 'body': ''})
        elif rid == 'note_row': s.stack.append({'name': 'Detail', 'i': [n for n, _ in s.notes].index(e['text'])})
        elif rid == 'open_settings': s.stack.append({'name': 'Settings', 'pin': False, 'pin_text': '', 'pin_result': None})
        elif rid == 'upgrade': s.log.append('PURCHASE_DIALOG')
        elif rid == 'cancel': s.stack.pop()
        elif rid == 'save': s.notes.append((t['title'].strip(), t['body'])); s.log.append('CREATE'); s.stack.pop()
        elif rid == 'delete': t['dialog'] = True
        elif rid == 'button1': s.log.append('DELETE'); s.notes.pop(t['i']); s.stack.pop()
        elif rid == 'button2': t['dialog'] = False
        elif rid == 'dark_mode': s.dark = not s.dark
        elif rid == 'require_pin': t['pin'] = not t['pin']; t['pin_result'] = None if not t['pin'] else t['pin_result']
        elif rid == 'set_pin': ok = t['pin_text'].isdigit() and len(t['pin_text']) == 4; t['pin_result'] = 'ok' if ok else 'bad'; s.log.append('PIN_SET' if ok else 'PIN_REJECTED')
        elif rid == 'open_about': s.stack.append({'name': 'About'})
        elif rid == 'reset': s.log.append('RESET_DIALOG')
        return e
    async def type_text(s, obs_id, ref, text):
        e = s._el(obs_id, ref); t = s._top(); s.last = None
        t[{'title_input': 'title', 'body_input': 'body', 'pin_input': 'pin_text'}[e['rid'].split('/')[-1]]] = text
    async def scroll(s, obs_id, ref): s._el(obs_id, ref)
    async def key(s, obs_id, name):
        if not s.last or s.last['id'] != obs_id: raise DeviceError('STALE_SCREEN', 'stale')
        t = s._top(); s.last = None
        if t and t.get('dialog'): t['dialog'] = False
        elif s.stack: s.stack.pop()
    async def recover_back(s): pass
    async def launch(s, restart=False):
        if restart or not s.stack: s.stack = [{'name': 'Home'}]

def explore(tmp_path, sim, **cfg):
    st = State(tmp_path/'s.sqlite3'); return st, Explorer(sim, st, None, {'settle': 0, **cfg})

def test_explorer_covers_the_app_blocks_unauthorized_and_writes_a_valid_prd(tmp_path):
    sim = SimDevice(); st, ex = explore(tmp_path, sim, allow=[r'^Delete$'])
    r = asyncio.run(ex.run())
    assert r['status'] == 'completed', r
    assert {'HomeActivity', 'EditorActivity', 'DetailActivity', 'SettingsActivity', 'AboutActivity'} <= set(r['screens'])
    assert any('dialog "Delete this note?"' in x for x in r['screens'])
    assert 'PURCHASE_DIALOG' not in sim.log and 'RESET_DIALOG' not in sim.log, 'denied actions were never executed'
    assert {'CREATE', 'DELETE', 'PIN_REJECTED'} <= set(sim.log)
    assert sum(1 for s in r['screens'] if s == 'HomeActivity') == 1 and r['states'] < 20, 'the clock did not multiply states'
    p = generate(st.db, ex.id, 'Notes'); md = p['markdown']
    assert p['problems'] == [], p['problems']
    assert 'enable "Save" when "Title" is not empty' in md and 'show "PIN", "Set PIN" only when "Require PIN" is on' in md
    assert 'persisted across an app restart' in md and 'removed from HomeActivity when the user does tap "Delete" on DetailActivity · dialog' in md
    assert '"PIN must be 4 digits" is shown' in md and 'PIN_SET' in sim.log, 'the format the error states is derived without a model'
    assert 'require "PIN" to satisfy "PIN must be 4 digits" ("1234" accepted, "Audit' in md and r['stats']['model_calls'] == 0
    assert 'Setting "Dark mode": set on → persisted (still on) when SettingsActivity is reopened' in md, 'dark mode is stored by the app'
    assert 'Setting "Require PIN": set on → reset to off when SettingsActivity is reopened' in md, 'require PIN is per visit in the app'
    assert 'tap "Upgrade to Pro" on HomeActivity was not exercised' in md and 'tap "Reset all data"' in md
    # persisted: every step, every state's hierarchy and screenshot are in SQLite / the artifact store
    n = st.db.execute('SELECT count(*) FROM audit_steps WHERE audit_id=?', (ex.id,)).fetchone()[0]
    assert n == r['stats']['steps'] and all(st.artifacts.get(h) for (h,) in st.db.execute('SELECT screenshot FROM audit_states WHERE audit_id=?', (ex.id,)))

def test_destructive_action_without_authorization_stays_unexercised(tmp_path):
    sim = SimDevice(); st, ex = explore(tmp_path, sim)
    r = asyncio.run(ex.run()); md = generate(st.db, ex.id)['markdown']
    assert 'DELETE' not in sim.log and r['status'] == 'completed'
    assert 'tap "Delete" on DetailActivity was not exercised' in md and 'removed from' not in md

def test_model_reasoner_is_used_only_when_the_error_states_no_format(tmp_path):
    asked = []
    async def reasoner(question, obs): asked.append(question); return {'text': '1234', 'tokens': 321}
    sim = SimDevice(pin_error='Invalid PIN'); st = State(tmp_path/'s.sqlite3'); ex = Explorer(sim, st, None, {'allow': [r'^Delete$'], 'settle': 0}, reasoner)
    r = asyncio.run(ex.run())
    assert 'PIN_SET' in sim.log and len(asked) == 1 and 'Invalid PIN' in asked[0]
    assert r['stats']['model_calls'] == 1 and r['stats']['model_tokens'] == 321
    # without a reasoner the same field stays explicitly unknown
    sim2 = SimDevice(pin_error='Invalid PIN'); st2 = State(tmp_path/'t.sqlite3'); ex2 = Explorer(sim2, st2, None, {'allow': [r'^Delete$'], 'settle': 0})
    asyncio.run(ex2.run()); assert 'PIN_SET' not in sim2.log and 'accepted input is unknown' in generate(st2.db, ex2.id)['markdown']

def test_stale_element_is_reobserved_not_guessed(tmp_path):
    sim = SimDevice(stale_once=True); st, ex = explore(tmp_path, sim, allow=[r'^Delete$'])
    r = asyncio.run(ex.run())
    assert r['status'] == 'completed' and r['stats']['stale'] == 1

def test_driver_failure_fails_the_audit_and_resume_completes_it(tmp_path):
    sim = SimDevice(fail_at=25); st, ex = explore(tmp_path, sim, allow=[r'^Delete$'])
    with pytest.raises(DeviceError): asyncio.run(ex.run())
    assert st.db.execute('SELECT status FROM audits WHERE id=?', (ex.id,)).fetchone()[0] == 'failed'
    before = st.db.execute('SELECT count(*) FROM audit_steps WHERE audit_id=?', (ex.id,)).fetchone()[0]
    sim.fail_at = None; r = asyncio.run(Explorer(sim, st, ex.id, {'allow': [r'^Delete$'], 'settle': 0}).run())
    assert r['status'] == 'completed' and r['stats']['steps'] > before
    steps = [n for (n,) in st.db.execute('SELECT step FROM audit_steps WHERE audit_id=? ORDER BY step', (ex.id,))]
    assert steps == list(range(1, len(steps)+1)), 'resume continues the step sequence'

def test_cancellation_leaves_a_resumable_audit(tmp_path):
    async def case():
        held = asyncio.Event(); sim = SimDevice(hold=(15, held)); st = State(tmp_path/'s.sqlite3'); ex = Explorer(sim, st, None, {'allow': [r'^Delete$'], 'settle': 0})
        task = asyncio.create_task(ex.run()); await held.wait(); task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert st.db.execute('SELECT status FROM audits WHERE id=?', (ex.id,)).fetchone()[0] == 'interrupted'
        sim.hold = None
        return await Explorer(sim, st, ex.id, {'allow': [r'^Delete$'], 'settle': 0}).run()
    assert asyncio.run(case())['status'] == 'completed'

def test_app_that_cannot_be_foregrounded_fails_bounded(tmp_path):
    class Anr(SimDevice):  # a system dialog stays in front whatever the explorer does
        async def observe(s, screenshot=False):
            s.n += 1; s.last = {'id': f'{s.n:012x}', 'package': None, 'activity': 'Application Not Responding: com.android.systemui', 'elements': [], 'state': 'anr', 'raw': {}, 'mono': 0}
            return s.last
    sim = Anr(); st, ex = explore(tmp_path, sim)
    with pytest.raises(DeviceError, match='could not be brought to the foreground; in front: Application Not Responding'): asyncio.run(ex.run())
    # ADR-0015: a window that was already in front (not opened by the explorer) gets no Back key, only relaunches
    assert st.db.execute('SELECT status FROM audits').fetchone()[0] == 'failed' and ex.stats['restarts'] == 4

def test_budget_end_is_reported_with_unreached_items(tmp_path):
    sim = SimDevice(); st, ex = explore(tmp_path, sim, max_steps=6)
    r = asyncio.run(ex.run()); p = generate(st.db, ex.id)
    assert r['status'] == 'budget_exhausted' and 'was not reached before the audit budget ended' in p['markdown'] and p['problems'] == []

def test_covered_controls_and_visible_tap_points():
    h = {'elements': [{'enabled': False, 'c': [{'b': '[0,0][1080,2400]', 'c': [
        {'b': '[0,0][1080,2400]', 'cls': 'android.widget.ScrollView', 'c': [
            {'b': '[48,320][1032,446]', 'txt': 'Under', 'rid': f'{PKG}:id/u', 'clickable': True},
            {'b': '[48,446][1032,572]', 'txt': 'Half', 'rid': f'{PKG}:id/h', 'clickable': True},
            {'b': '[48,700][1032,800]', 'txt': 'Clear', 'rid': f'{PKG}:id/c', 'clickable': True}]},
        {'b': '[0,0][1080,509]', 'txt': 'Banner', 'rid': f'{PKG}:id/b', 'clickable': True},
        {'b': '[0,600][1080,900]', 'txt': 'Passive overlay', 'rid': f'{PKG}:id/p'}]}]}]}  # not clickable: touches pass through
    e = {x['text']: x for x in elements(h, PKG)}
    assert 'covered' in e['Under']['flags'] and e['Under']['covered_by'] == 'Banner'
    assert 'partly_covered' in e['Half']['flags'] and 509 <= e['Half']['at'][1] < 572
    assert e['Clear']['flags'] == ['clickable'] and e['Clear']['at'] == [540, 750]

def test_error_messages_are_recognized_by_phrasing_not_by_one_app():
    from agent_harness.audit import ERRORISH
    for t in ('Enter a valid email address', 'PIN must be 4 digits', 'Incorrect password', 'That code is not accepted', 'Please try again', 'Name is required'):
        assert ERRORISH.search(t), t
    for t in ('Valid until 2027', 'Settings', 'Enter your name', 'Notes Fixture 1.0'):
        assert not ERRORISH.search(t), t
    assert ERRORISH.search('Required reading'), 'known limit: a heading containing a keyword reads as an error (ADR-0012)'

def test_input_values_come_only_from_what_the_error_states():
    from agent_harness.audit import infer_input as f
    assert f('PIN', ['PIN must be 4 digits'], 1) == '1234' and f('Code', ['Enter 6 to 8 digits'], 1) == '123456'
    assert f('Email', ['Enter a valid email address'], 2) == 'audit2@example.com'
    assert f('Password', ['Use at least 8 characters'], 3) == 'Audit3xx' and f('Nick', ['at most 3 characters'], 3) == 'Aud'
    assert f('Name', ['Name is required'], 1) is None and f('PIN', ['Invalid PIN'], 1) is None

class ListSim(SimDevice):
    """A screen of 30 identical rows (one id) and a button after them; a swipe moves the window by 8 rows."""
    def __init__(s): super().__init__(); s.top = 0; s.log2 = []
    def _els(s):
        out = []
        for i in range(s.top, min(s.top+10, 31)):
            r = f'{PKG}:id/row' if i < 30 else f'{PKG}:id/end'
            out.append({'ref': f'e{len(out)+1}', 'cls': 'Button' if i == 30 else 'TextView', 'rid': r, 'text': f'Row {i}' if i < 30 else 'Finish',
                        'flags': ['clickable'] if i == 30 else [], 'bounds': [0, 100*len(out), 100, 100*len(out)+90], 'at': [50, 100*len(out)+45]})
        out.append({'ref': f'e{len(out)+1}', 'cls': 'ScrollView', 'rid': f'{PKG}:id/list', 'flags': ['scroll'], 'bounds': [0, 0, 100, 2000], 'at': [50, 1000]})
        return out
    async def scroll(s, obs_id, ref): s._el(obs_id, ref); s.last = None; s.top = min(s.top+8, 22)
    async def tap(s, obs_id, ref):
        e = s._el(obs_id, ref); s.last = None
        if e['text'] == 'Finish': s.log2.append('FINISH')
        return e
    async def launch(s, restart=False): s.stack = [{'name': 'Home'}]; s.top = 0 if restart else s.top

def test_scrolling_continues_while_content_changes_in_a_homogeneous_list(tmp_path):
    sim = ListSim(); st, ex = explore(tmp_path, sim)
    r = asyncio.run(ex.run())
    assert 'FINISH' in sim.log2 and r['status'] == 'completed', 'the button after 30 identical rows was reached'

class TwoButtonListSim(ListSim):
    """Rows 0-29 then two buttons; either button returns the list to the top (like a submitted form)."""
    def _els(s):
        out = super()._els()
        if s.top + 10 > 30: out.insert(-1, {'ref': f'e{len(out)+1}', 'cls': 'Button', 'rid': f'{PKG}:id/extra', 'text': 'Extra', 'flags': ['clickable'], 'bounds': [0, 1900, 100, 1990], 'at': [50, 1945]})
        return out
    async def tap(s, obs_id, ref):
        e = s._el(obs_id, ref); s.last = None
        if e['text'] in ('Finish', 'Extra'): s.log2.append(e['text'].upper()); s.top = 0
        return e

def test_navigation_scrolls_back_through_identical_rows(tmp_path):
    sim = TwoButtonListSim(); st, ex = explore(tmp_path, sim)
    r = asyncio.run(ex.run())
    assert {'FINISH', 'EXTRA'} <= set(sim.log2), 'the second button needed navigating back down the list'
    assert r['status'] == 'completed' and r['events'].get('unreachable', 0) == 0

def test_time_and_action_budgets_hold_across_resume(tmp_path):
    sim = SimDevice(); st, ex = explore(tmp_path, sim, max_actions=5)
    r = asyncio.run(ex.run())
    assert r['status'] == 'budget_exhausted' and r['stats']['interactions'] == 5
    spent = r['stats']['elapsed']
    again = Explorer(SimDevice(), st, ex.id, {'settle': 0, 'max_seconds': spent})  # the time already used counts
    with pytest.raises(ValueError, match='budget already used.*max_seconds.*resume with larger values'): asyncio.run(again.run())
    more = Explorer(SimDevice(), st, ex.id, {'settle': 0, 'max_actions': 12})  # a larger total continues the same audit
    r3 = asyncio.run(more.run())
    assert r3['stats']['interactions'] > 5 and r3['audit_id'] == ex.id

def test_resume_refuses_a_different_device_build_or_app_version(tmp_path):
    a = SimDevice(); a.device_build = 'img/1'; st, ex = explore(tmp_path, a, max_actions=3); asyncio.run(ex.run())
    b = SimDevice(); b.device_build = 'img/2'
    with pytest.raises(ValueError, match='device_build changed'): asyncio.run(Explorer(b, st, ex.id, {'settle': 0}).run())
    c = SimDevice(); c.device_build = 'img/1'; c.app_version = ['versionCode=2']
    with pytest.raises(ValueError, match='app_version changed'): asyncio.run(Explorer(c, st, ex.id, {'settle': 0}).run())

# ── PRD validation (App Factory rules, adapted) ──
EV = '## S01 · Home\n- E01 · tap\n- B01 · blocked\n'
OK = '\n'.join(f'## {s}\n' + {'App': '- Name: **X**', 'Traceability': '| FR-01 | E01 |', 'Sources': '- audit',
    'Business rules': '- enable "Save" when "Title" is not empty [inferred: E01]', 'Data lifecycle': '- Note statuses: listed [observed: S01]',
    'Unresolved behavior': '- buying was not exercised [inaccessible: B01]'}.get(s, '- tap "Save" on Home [observed: S01, E01]') for s in
    ['App', 'Feature inventory', 'User journeys', 'Screen specifications', 'Screen design', 'Functional requirements', 'Business rules', 'Data lifecycle',
     'Exceptional states', 'Acceptance criteria', 'Traceability', 'Unresolved behavior', 'Sources'])
CORPUS = 'save \u0001 title \u0001 home'

def test_prd_check_accepts_a_traced_prd_and_names_each_defect():
    assert check(OK, EV, CORPUS) == []
    cases = {'- tap "Save" on Home': 'no standing tag', '- tap "Save" [observed: E09]': 'cites E09', '- tap "Save" and various others [observed: E01]': 'vague',
             '- data syncs to the server [observed: E01]': 'backend behaviour', '- use the same icon and colours as the source [observed: E01]': 'independent redesign',
             '- tap "Checkout now" [observed: E01]': 'was not seen on the device', '- new tab [proposed: E01]': 'decision record', '- tap [advertised: E01]': 'web source'}
    for line, why in cases.items():
        bad = check(OK.replace('- tap "Save" on Home [observed: S01, E01]', line, 1), EV, CORPUS)
        assert any(why in b for b in bad), (line, bad)
    assert any('a business rule is' in b for b in check(OK.replace('- enable "Save" when "Title" is not empty', '- Save works'), EV, CORPUS))
    assert any('B01 (evidence) is not cited' in b for b in check(OK.replace('[inaccessible: B01]', '[inaccessible: B01x]'), EV, CORPUS))

# ── tool registry and permission policy ──
def test_device_tools_exist_only_with_an_operator_grant(tmp_path):
    from agent_harness.tools import Tools
    plain = Tools(tmp_path, allow_write=False)
    assert not any(n.startswith('device_') for n in plain.entries) and 'device' not in plain.policy()
    g = device_grant({'serial': 'emulator-5554', 'package': PKG, 'allow': ['^Delete$']})
    t = Tools(tmp_path, allow_write=False, device=g, device_leases=tmp_path/'l')
    assert {'device_screen', 'device_tap', 'device_type', 'device_back', 'device_launch', 'device_audit'} <= set(t.entries)
    assert t.policy()['device'] == g and t.entries['device_screen'][2] is True and t.entries['device_tap'][2] is False
    other = Tools(tmp_path, allow_write=False, device={**g, 'allow': []}, device_leases=tmp_path/'l')
    assert other.policy() != t.policy(), 'a resumed run must present the same device grant'
    for x in (plain, t, other): asyncio.run(x.close())

@pytest.mark.skipif(not (dev.SDK/'build-tools').is_dir() or not (Path.home()/'.local'/'jdk-17').is_dir() and not os.environ.get('JAVA_HOME'), reason='Android SDK build tools and a JDK are needed to build the fixture APK')
def test_install_refuses_a_build_of_another_package(tmp_path):
    out = tmp_path/'apk'; r = subprocess.run(['sh', str(Path(__file__).parent/'fixtures'/'android'/'notes'/'build.sh'), str(out)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-500:]
    d = AndroidDevice('emulator-5554', 'dev.other.app', tmp_path/'l', {}); sent = []
    async def adb(*a, **k): sent.append(a); return b''
    d._adb = adb
    with pytest.raises(DeviceError) as e: asyncio.run(d.install(out/'notes.apk'))
    assert e.value.code == 'DENIED' and 'dev.harness.notes' in str(e.value) and sent == [], 'refused before any adb call'
    # ADR-0016 live: a rebuild with a new debug key cannot update the installed build; the granted package is reinstalled
    ok = AndroidDevice('emulator-5554', 'dev.harness.notes', tmp_path/'l2', {}); calls = []
    async def adb2(*a, **k):
        calls.append(a[:2])
        return (b'Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]' if a[:2] == ('install', '-r') else b'Success' if a[0] == 'install' else b'')
    async def sh2(cmd, **k): return 'versionCode=1 lastUpdateTime=2026-12-11 20:00:00'
    ok._adb, ok._sh = adb2, sh2
    asyncio.run(ok.install(out/'notes.apk'))
    assert calls == [('install', '-r'), ('uninstall', 'dev.harness.notes'), ('install', str(out/'notes.apk'))] and 'app data was cleared' in ok.signing_note

def test_value_tracing_ignores_all_caps_display_and_foreign_windows_are_not_captured(tmp_path):
    """ADR-0015 (found on a physical CPH2471): OEM themes render Button text in capitals, so a typed 'Audit 1' is shown
    as 'AUDIT 1'; the value is still traced. A window of another app is neither screenshotted nor recorded as a state."""
    st, ex = explore(tmp_path, SimDevice(), screenshots=True); ex.entered = {'Audit 1': 'Title'}
    assert ex.visible({'elements': [{'text': 'AUDIT 1'}]}) == ['Audit 1']
    class Foreign(SimDevice):
        async def observe(s, screenshot=False):
            s.last = {'id': 'f'*12, 'package': 'com.example.other', 'activity': 'com.example.other/.Main', 'elements': [{'cls': 'x', 'rid': 'r', 'text': 'private', 'flags': []}], 'state': 'foreign', 'raw': {}, 'mono': 0}
            return s.last
        async def screenshot(s): raise AssertionError('a foreign window must not be captured')
    st, ex = explore(tmp_path/'b', Foreign(), screenshots=True); ex._open()
    asyncio.run(ex.observe())
    assert st.db.execute('SELECT count(*) FROM audit_states').fetchone()[0] == 0

def test_in_app_ad_screens_get_only_back_and_are_never_recorded(tmp_path):
    """ADR-0015 (found live on a third-party app): a full-screen ad SDK activity runs inside the audited package. It is not
    the app: no tap, type or screenshot, no state; the explorer waits and sends the system Back key, then explores the app."""
    from agent_harness.device import AD_ACTIVITY
    assert AD_ACTIVITY.search('com.x.y/com.applovin.adview.AppLovinFullscreenActivity') and not AD_ACTIVITY.search(f'{PKG}/.HomeActivity')
    class Ads(SimDevice):
        ads, backs = 2, 0
        async def observe(s, screenshot=False):
            if s.ads:
                s.n += 1; s.last = {'id': f'{s.n:012x}', 'package': PKG, 'activity': f'{PKG}/com.applovin.adview.AppLovinFullscreenActivity',
                                    'elements': [{'cls': 'android.webkit.WebView', 'rid': '', 'flags': ['clickable'], 'bounds': [0, 0, 100, 100], 'at': [50, 50], 'ref': 'e1'}],
                                    'state': 'ad', 'raw': {}, 'mono': 0}
                return s.last
            return await super().observe(screenshot)
        def is_ad(s, o): return 'applovin' in o['activity']
        def in_app(s, o): return o['package'] == PKG and not s.is_ad(o)
        async def recover_back(s):
            if s.ads > 0: s.backs += 1; s.ads -= 1
        async def tap(s, *a):
            assert not s.ads, 'an ad was tapped'
            return await super().tap(*a)
    sim = Ads(); st, ex = explore(tmp_path, sim, ad_wait=0, max_steps=20)
    asyncio.run(ex.run())
    assert sim.backs == 2 and ex.stats['ads'] == 2
    assert not st.db.execute("SELECT 1 FROM audit_states WHERE screen LIKE '%AppLovin%'").fetchone()
    assert st.db.execute("SELECT count(*) FROM audit_states").fetchone()[0] > 0, 'the app itself was explored after the ad'

def test_ad_units_and_opaque_surfaces_are_not_tapped():
    """ADR-0015 (live third-party audit): native ad cards in lists, ad call-to-action buttons and a screen-sized unlabelled
    overlay were tapped and opened Facebook / Play Store. They are now refused; ordinary app controls are not."""
    from agent_harness.device import ad_element, opaque_surface
    E = lambda cls, rid='', text=None, b=(0, 0, 10, 10): {'cls': cls, 'rid': rid, **({'text': text} if text else {}), 'bounds': list(b), 'flags': ['clickable']}
    root = E('FrameLayout', b=(0, 0, 720, 1600)); card = E('LinearLayout', 'p:id/item', b=(0, 100, 720, 400))
    title = E('TextView', 'p:id/ad_title', 'Play Rummy', (10, 110, 300, 150)); btn = E('Button', 'p:id/ad_btn', 'डाउनलोड करें', (500, 300, 700, 380))
    verse = E('TextView', 'p:id/tv_title', 'Psalm 23', (0, 500, 720, 600)); install = E('Button', '', 'Install Now', (0, 700, 300, 760))
    els = [root, card, title, btn, verse, install]
    assert ad_element(btn, els) and ad_element(card, els) and ad_element(install, els)
    assert not ad_element(verse, els) and not ad_element(root, els), 'app content and the screen container stay usable'
    overlay = E('ViewGroup', 'p:id/cl_root', b=(0, 0, 720, 1600))
    assert opaque_surface(overlay, [overlay]) and not opaque_surface(root, els) and not opaque_surface(verse, els)

def test_an_ad_that_cannot_be_dismissed_ends_the_audit_as_blocked_with_a_prd(tmp_path):
    """ADR-0015 (live): a persistent ad used to fail the audit and discard 98 steps of observations. Now: Back, then one relaunch;
    if the ad still blocks, the audit ends 'blocked', keeps what it observed and the PRD names the blocker."""
    class StuckAd(SimDevice):
        def __init__(s): super().__init__(); s.reads = 0
        async def observe(s, screenshot=False):
            s.reads += 1
            if s.reads > 6:  # after exploring a little, an ad appears for good
                s.n += 1; s.last = {'id': f'{s.n:012x}', 'package': PKG, 'activity': 'AudienceNetworkActivity', 'elements': [], 'state': 'ad', 'raw': {}, 'mono': 0}
                return s.last
            return await super().observe(screenshot)
        def is_ad(s, o): return o['activity'] == 'AudienceNetworkActivity'
        def in_app(s, o): return o['package'] == PKG and not s.is_ad(o)
    st, ex = explore(tmp_path, StuckAd(), ad_wait=0)
    r = asyncio.run(ex.run())
    assert r['status'] == 'blocked' and 'could not be dismissed' in r['stats']['blocked_by'] and r['states'] >= 1
    p = generate(st.db, ex.id)
    assert 'The audit stopped early: an ad' in p['markdown']

def test_a_splash_with_nothing_to_act_on_is_waited_out_not_audited_as_the_app(tmp_path):
    """ADR-0016 live (phone offline): a 27 s splash was stable across reads, so the audit took it as the start state and
    completed after 3 steps with one screen. The launch now waits (bounded) until the app shows something to act on."""
    class Splash(SimDevice):
        reads = 0
        async def launch(s, restart=False):
            if restart or not s.stack: s.stack = [{'name': 'Splash'}]; s.reads = 0
        async def observe(s, screenshot=False):
            if s._top() and s._top()['name'] == 'Splash':
                s.reads += 1
                if s.reads > 8: s.stack = [{'name': 'Home'}]
            return await super().observe(screenshot)
    st, ex = explore(tmp_path, Splash(), allow=[r'^Delete$'], launch_settle=0.01, launch_timeout=30)
    r = asyncio.run(ex.run())
    assert r['status'] == 'completed' and {'HomeActivity', 'EditorActivity', 'SettingsActivity'} <= set(r['screens']), r
    st, ex = explore(tmp_path/'b', Splash(), launch_settle=0.01, launch_timeout=0)  # without the wait: the old defect
    r = asyncio.run(ex.run())
    assert r['screens'] == ['SplashActivity'] and r['stats']['steps'] <= 5, r

def test_a_resume_without_budgets_continues_instead_of_repeating_the_same_stop(tmp_path, monkeypatch):
    """ADR-0016 live: a model resumed ten times without max_steps; the absolute default (150) was already used, so nothing
    could happen. Omitted budgets on a resume now mean that much more than used; explicit values stay totals, and a total
    already used is refused with the way out."""
    from agent_harness import audit as AU
    from agent_harness.tools import Tools
    class Fast(AU.Explorer):
        def __init__(s, *a): super().__init__(*a); s.cfg['settle'] = 0
    monkeypatch.setattr(AU, 'Explorer', Fast)
    st = State(tmp_path/'s.sqlite3'); g = device_grant({'serial': 'sim-1', 'package': PKG, 'allow': ['^Delete$']})
    t = Tools(tmp_path, allow_write=False, device=g, device_leases=tmp_path/'l'); t.device = SimDevice(); t.history_source = (st, 'r', {}); t.artifacts = st.artifacts
    from agent_harness.types import Call
    call = lambda **a: asyncio.run(t.invoke(Call('c', 'device_audit', a)))  # the model's path: errors become results
    try:
        r1 = json.loads(call(max_steps=5).text)
        assert r1['status'] == 'budget_exhausted' and r1['stats']['steps'] == 5
        again = call(audit_id=r1['audit_id'], max_steps=5)
        assert again.code == 'INVALID_ARGUMENT' and 'resume with larger values' in again.text
        r2 = json.loads(call(audit_id=r1['audit_id']).text)
        assert r2['audit_id'] == r1['audit_id'] and r2['stats']['steps'] > 5
        t.device = SimDevice(fail_at=4)  # a driver failure mid-audit reports the progress made, so repeats are told apart
        r3 = call()
        assert r3.code == 'NETWORK_ERROR' and re.search(r'so far: \d+ steps, \d+ states; resume with the same audit_id', r3.text), r3.text
    finally: t.device = None; asyncio.run(t.close()); st.close()

def test_an_action_that_kills_the_driver_is_not_retried_on_resume(tmp_path):
    """ADR-0016 live: one screen made the on-device driver time out; each resume walked back to the same untested action
    and failed again. That action is now blocked with its reason, so the resume explores the rest."""
    sim = SimDevice(fail_at=12); st, ex = explore(tmp_path, sim, allow=[r'^Delete$'])
    with pytest.raises(DeviceError): asyncio.run(ex.run())
    blocked = st.db.execute("SELECT state, event FROM audit_events WHERE audit_id=? AND status='blocked' AND detail LIKE '%device driver failed%'", (ex.id,)).fetchall()
    assert len(blocked) == 1, blocked
    sim.fail_at = None; r = asyncio.run(Explorer(sim, st, ex.id, {'allow': [r'^Delete$'], 'settle': 0}).run())
    assert r['status'] == 'completed'
    assert st.db.execute("SELECT status FROM audit_events WHERE audit_id=? AND state=? AND event=?", (ex.id, *blocked[0])).fetchall() == [('blocked',)], 'not retried'

def test_a_crash_of_the_authorized_app_is_reported_from_the_system_crash_log():
    """ADR-0016 live: QuizActivity crashed on start; the model saw only the reference app in front and relaunched it blindly.
    Recorded crash-buffer text from that run: the exception, its cause and the app's own frame are extracted."""
    from agent_harness.device import crashes
    log = (Path(__file__).parent/'fixtures'/'crash-quiz.txt').read_text()
    c = crashes(log, 'com.agentharness.bible')
    assert c and 'IndexOutOfBoundsException' in c[-1]['exception'] and c[-1]['frame'].startswith('at com.agentharness.bible.quiz.QuizGenerator.generate')
    assert crashes(log, 'com.example.other') == []  # only the authorized package's records are read


# ═══ test_design.py ═══
# ADR-0016 M4 design evidence (DETERMINISTIC): component classification in dp from an element tree, layout metrics,
# screenshot tone without an imaging library, and structural state identity under scrolling.
import struct
import zlib
from agent_harness import design as D

DISP = {'width_px': 720, 'height_px': 1612, 'density_dpi': 320}  # CPH2471: 360×806 dp
def el(cls, b, text='', rid='', flags=(), label=''):
    return {'cls': cls, 'rid': rid and f'app:id/{rid}', 'text': text, 'label': label, 'flags': list(flags), 'bounds': list(b), 'at': [(b[0]+b[2])//2, (b[1]+b[3])//2]}

SCREEN = [el('ImageButton', (16, 64, 112, 160), rid='back', flags=['clickable'], label='Back'), el('TextView', (130, 80, 600, 140), 'Quiz Center'),
          el('FrameLayout', (46, 748, 350, 978), rid='card_a', flags=['clickable']), el('TextView', (70, 770, 330, 820), 'Continue'),
          el('FrameLayout', (370, 748, 674, 978), rid='card_b', flags=['clickable']), el('TextView', (390, 770, 650, 820), 'Review'),
          el('Button', (66, 1376, 654, 1484), 'Start', rid='go', flags=['clickable'])] + \
         [el('LinearLayout', (x, 1440 if False else 1500, x+140, 1600), rid=f'tab{i}', flags=['clickable'] + (['selected'] if i == 0 else [])) for i, x in enumerate((0, 144, 288, 432, 576))] + \
         [el('TextView', (x+20, 1550, x+120, 1590), t) for x, t in zip((0, 144, 288, 432, 576), ('Today', 'Read', 'Pray', 'Quiz', 'Plan'))]

def test_components_are_classified_and_measured_in_dp():
    comps = D.components(SCREEN, DISP); kinds = {c['kind']: c for c in comps}
    assert kinds['top app bar']['labels'][0] == 'Quiz Center' and kinds['top app bar']['actions'] == 1
    nav = kinds['bottom navigation bar']; assert nav['items'] == 5 and nav['labels'] == ['Today', 'Read', 'Pray', 'Quiz', 'Plan']
    cards = [c for c in comps if c['kind'] == 'tappable card']
    assert [c['labels'] for c in cards] == [['Continue'], ['Review']] and cards[0]['box_dp'] == [23, 374, 152, 115]
    assert kinds['full-width button']['labels'] == ['Start'] and kinds['full-width button']['box_dp'][3] == 54
    assert not any(c['labels'] == ['Continue'] and c['kind'] == 'text' for c in comps)  # a card's text is part of the card
    assert D.layout(comps, DISP)['width_dp'] == 360

def png(w, h, rgb):
    raw = b''.join(b'\x00' + bytes(rgb) * w for _ in range(h))
    chunk = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')

def test_tone_is_measured_as_coarse_families_without_exact_values():
    t = D.tone(png(40, 40, (12, 14, 30)))
    assert t == {'mode': 'dark', 'families': [('very dark muted blue', 100)]}
    assert D.tone(png(8, 8, (250, 250, 250)))['mode'] == 'light' and D.tone(b'not a png') is None and D.decodable(png(3, 2, (0, 0, 0))) == (3, 2)

def test_scrolling_content_and_changing_labels_do_not_create_new_states():
    feed = el('RecyclerView', (0, 0, 720, 1384), rid='rv', flags=['scroll'])
    a = [feed, el('FrameLayout', (32, 100, 688, 400), rid='card', flags=['clickable'], label='Pray 0/2')] + SCREEN[7:12]
    b = [feed, el('FrameLayout', (32, 300, 688, 600), rid='card', flags=['clickable'], label='Pray 1/2')] + SCREEN[7:12]
    assert signature('Main', a) == signature('Main', b)  # same view, scrolled and with new data
    other_tab = [dict(e, flags=[f for f in e['flags'] if f != 'selected']) for e in SCREEN[7:12]]; other_tab[1]['flags'].append('selected')
    assert signature('Main', a) != signature('Main', [feed, a[1]] + other_tab)  # another tab is another state
