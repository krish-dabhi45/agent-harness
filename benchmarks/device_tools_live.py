"""Live check of the device tools through the harness tool layer (Tools.invoke: validation, redaction, results), no model.
Notes fixture on a real device/emulator: screen -> tap "New note" -> type a title -> Save enabled; a stale observation is
refused; a second lease holder gets DEVICE_BUSY; taps are refused while another app is in front.
Usage: PYTHONPATH=src .venv/bin/python benchmarks/device_tools_live.py <serial> > out.json"""
import asyncio, json, re, sys, tempfile, time
from pathlib import Path
from agent_harness.tools import Tools
from agent_harness.types import Call
from agent_harness.device import AndroidDevice, DeviceError

SERIAL, PKG = sys.argv[1], 'dev.harness.notes'
async def main():
    out, n = [], 0
    t = Tools(Path(tempfile.mkdtemp()), allow_write=False, device={'serial': SERIAL, 'package': PKG, 'allow': []})
    async def call(name, **args):
        nonlocal n; n += 1; t0 = time.monotonic()
        r = await t.invoke(Call(f'c{n}', name, args))
        out.append({'tool': name, 'args': args, 'ok': r.ok, 'code': r.code, 'ms': round((time.monotonic()-t0)*1000), 'text': r.text[:400]})
        return r
    obs = lambda r: re.search(r'observation ([a-f0-9]{12})', r.text).group(1)
    async def screen_with(label, pattern=None, **kw):  # the app may still be animating: observe again, as a model would
        for _ in range(10):
            r = await call('device_screen', **kw)
            if re.search(pattern or rf'(?:text|hint)="{label}"', r.text): return r
            await asyncio.sleep(0.3)
        raise RuntimeError(f'{label} never appeared')
    ref = lambda r, label: re.search(rf'^(e\d+) \S+ (?:text|hint)="{label}"', r.text, re.M).group(1)
    try:
        await call('device_launch', restart=True)
        s1 = await call('device_screen')
        await call('device_tap', observation=obs(s1), element=ref(s1, 'New note'))
        stale = await call('device_tap', observation=obs(s1), element='e1')  # s1 is no longer the current observation
        s2 = await screen_with('Title', screenshot=True)
        await call('device_type', observation=obs(s2), element=ref(s2, 'Title'), text='Tool check')
        s3 = await screen_with('Tool check')
        save_enabled = bool(re.search(r'text="Save"(?!.*\[disabled\])', s3.text))
        bad = await call('device_type', observation=obs(s3), element='e1', text='x; reboot')
        try:  # a second claimant on the same device while this run holds the lease
            await AndroidDevice(SERIAL, PKG, None, {'run_id': 'second'}).open(); second = 'opened (unexpected)'
        except DeviceError as e: second = e.code
        await call('device_back', observation=obs(s3))
        await t.device._sh('am start -W -a android.settings.SETTINGS')  # another app in front
        s4 = await screen_with('foreign', pattern=r'NOT the authorized app')  # its elements are not shown to the model either
        foreign = await call('device_back', observation=obs(s4))
        await call('device_launch', restart=True)
    finally: await t.close()
    print(json.dumps({'serial': SERIAL, 'date': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'calls': out,
                      'checks': {'stale_observation_refused': not stale.ok and stale.code == 'CONFLICT', 'save_enabled_after_title': save_enabled,
                                 'shell_metacharacters_refused': not bad.ok and bad.code == 'INVALID_ARGUMENT', 'second_lease_holder': second,
                                 'foreign_app_action_refused': not foreign.ok and foreign.code == 'DENIED',
                                 'foreign_app_elements_hidden': s4.text.count('\n') == 0,
                                 'screenshot_attached': bool(s2.image and s2.image['mime'] == 'image/png')}}, indent=1))
asyncio.run(main())
