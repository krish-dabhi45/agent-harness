"""Measured comparison of Android screen-reading backends on one device and the notes fixture (P4.5 backend selection).

Backends: Maestro 2.11.0 `maestro mcp` (stdio, pinned Python MCP SDK), mobile-mcp 1.0.10 (stdio, already in the npx cache;
measured only, never added to the runtime) and `adb exec-out uiautomator dump` (no extra dependency).
Per backend: cold (process start + first read, the backend's on-device helper stopped first), warm reads, interaction
(adb tap on Settings -> reads until the Settings screen is seen) and recovery (helper stopped -> next good read).
The benchmark starts and stops only the processes it owns; run it on a device nothing else is driving.
Usage: PYTHONPATH=src .venv/bin/python benchmarks/device_backends.py <serial> <mobile-mcp lib/index.js> [mobile-mcp device id] > out.json"""
import asyncio, json, os, re, statistics, subprocess, sys, time
from contextlib import AsyncExitStack
from mcp import ClientSession
from mcp.client.stdio import stdio_client, StdioServerParameters
from agent_harness.device import ADB, SDK, maestro_env, MAESTRO_BIN

SERIAL, MOBILE_MCP = sys.argv[1], sys.argv[2]
MOBILE_ID = sys.argv[3] if len(sys.argv) > 3 else SERIAL  # mobile-mcp names an emulator by its AVD name
APP = 'dev.harness.notes'
def adb(*a, timeout=30): return subprocess.run([ADB, '-s', SERIAL, *a], capture_output=True, text=True, timeout=timeout).stdout
def ms(t0): return round((time.monotonic()-t0)*1000, 1)
def home():
    adb('shell', 'am', 'force-stop', APP); adb('shell', 'am', 'start', '-W', '-n', f'{APP}/.HomeActivity')
def settings_xy():
    """The Settings button's centre, read once (the same screen for every backend), so no backend's output format matters."""
    home(); x = adb('exec-out', 'uiautomator', 'dump', '/dev/tty')
    m = re.search(r'text="Settings"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', x); v = list(map(int, m.groups()))
    return (v[0]+v[2])//2, (v[1]+v[3])//2

class Mcp:
    def __init__(s, command, args, env, tool, arg, dev=None): s.p, s.tool, s.arg, s.dev = StdioServerParameters(command=command, args=args, env=env), tool, arg, dev or SERIAL
    async def start(s):
        s.stack = AsyncExitStack(); r, w = await s.stack.enter_async_context(stdio_client(s.p, errlog=open(os.devnull, 'w')))
        s.session = await s.stack.enter_async_context(ClientSession(r, w)); await s.session.initialize()
    async def read(s):
        r = await s.session.call_tool(s.tool, {s.arg: s.dev})
        return not r.is_error, ''.join(getattr(c, 'text', '') for c in r.content)
    async def stop(s): await s.stack.aclose()

class Dump:
    async def start(s): pass
    async def read(s):
        out = await asyncio.to_thread(adb, 'exec-out', 'uiautomator', 'dump', '/dev/tty')
        return '<hierarchy' in out, out
    async def stop(s): pass

BACKENDS = {
    'maestro_mcp': (lambda: Mcp(MAESTRO_BIN, ['mcp', '--no-viewer'], maestro_env(), 'inspect_screen', 'device_id'), ['am', 'force-stop', 'dev.mobile.maestro']),
    'mobile_mcp_1.0.10': (lambda: Mcp('node', [MOBILE_MCP], {**os.environ, 'MOBILEMCP_DISABLE_TELEMETRY': '1', 'ANDROID_HOME': str(SDK), 'PATH': f'{SDK}/platform-tools:{os.environ["PATH"]}'}, 'mobile_list_elements_on_screen', 'device', MOBILE_ID), ['pkill', '-f', 'com.mobilenext.mobilecli.DeviceServer']),
    'uiautomator_dump': (lambda: Dump(), None),
}

async def bench(name, xy, n=20):
    make, stop_helper = BACKENDS[name]
    if stop_helper: adb('shell', *stop_helper)
    home(); b = make(); out = {'backend': name}
    t0 = time.monotonic(); await b.start(); out['process_start_ms'] = ms(t0)
    ok, text = await b.read(); out['cold_ms'] = ms(t0); out['cold_ok'] = ok; out['chars'] = len(text)
    warm = []
    for _ in range(n):
        t = time.monotonic(); ok, text = await b.read(); warm.append(ms(t))
        if not ok: out['warm_error'] = text[:200]; break
    out['warm_ms'] = {'p50': statistics.median(warm), 'max': max(warm), 'n': len(warm)}
    inter = []
    for _ in range(5):
        home(); ok, text = await b.read()
        t = time.monotonic(); adb('shell', 'input', 'tap', *map(str, xy)); reads = 0
        while True:
            ok, text = await b.read(); reads += 1
            if 'Require PIN' in text or reads >= 30: break
        inter.append({'ms': ms(t), 'reads': reads, 'seen': 'Require PIN' in text})
    out['interaction'] = {'p50_ms': statistics.median([x['ms'] for x in inter]) if inter else None, 'runs': inter}
    if stop_helper:
        adb('shell', *stop_helper); t = time.monotonic(); tries = 0; ok = False
        while not ok and tries < 3:
            tries += 1
            try: ok, text = await asyncio.wait_for(b.read(), 90)
            except Exception as e: ok, text = False, repr(e)
            if not ok:  # what a supervisor does: restart its own child
                await b.stop(); b = make(); await b.start()
        out['recovery'] = {'ms': ms(t), 'reads': tries, 'ok': ok, 'first_error': None if tries == 1 else text[:200]}
    await b.stop()
    if stop_helper: adb('shell', *stop_helper)
    return out

async def main():
    res = {'serial': SERIAL, 'device': adb('shell', 'getprop', 'ro.product.model').strip(), 'android': adb('shell', 'getprop', 'ro.build.version.release').strip(),
           'date': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'results': []}
    xy = settings_xy(); res['tap'] = xy
    for name in BACKENDS:
        try: res['results'].append(await bench(name, xy))
        except Exception as e: res['results'].append({'backend': name, 'error': repr(e)[:400]})
    print(json.dumps(res, indent=1))
asyncio.run(main())
