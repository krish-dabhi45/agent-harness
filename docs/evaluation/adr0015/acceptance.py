"""ADR-0015 protected acceptance check for the generated notes app (written and frozen before generation; its SHA-256 is
in docs/evaluation/adr0015/FREEZE.md). Runs outside the agent's workspace, on the real device, through adb and
uiautomator only (independent of the harness device tools). Controls are found by their required visible labels (text,
content description or hint, case-insensitive, or a label directly above a field), never by the implementation's ids.
Usage: python3 acceptance.py SERIAL APK OUT_DIR   (installs the APK, clears its data, runs A1-A11, writes result.json
and real screenshots of every reached screen/state to OUT_DIR). Exit 0 only when every criterion passes."""
import json, re, subprocess, sys, time, xml.etree.ElementTree as ET
from pathlib import Path

PKG = 'com.agentharness.notes'

class Dev:
    def __init__(s, serial, out): s.serial, s.out, s.shots = serial, Path(out), []
    def adb(s, *a, binary=False, timeout=60):
        r = subprocess.run(['adb', '-s', s.serial, *a], capture_output=True, timeout=timeout)
        return r.stdout if binary else r.stdout.decode('utf-8', 'replace')
    def sh(s, cmd): return s.adb('shell', cmd)
    def nodes(s):
        for _ in range(4):
            x = s.adb('exec-out', 'uiautomator dump /dev/tty')
            m = re.search(r'<\?xml.*</hierarchy>', x, re.S)
            if m: break
            time.sleep(0.5)
        else: return []
        out = []
        for n in ET.fromstring(m.group(0)).iter('node'):
            b = [int(v) for v in re.findall(r'\d+', n.get('bounds', '[0,0][0,0]'))]
            out.append({**{k: n.get(k, '') for k in ('text', 'content-desc', 'hint', 'class', 'resource-id', 'package')},
                        'enabled': n.get('enabled') == 'true', 'checked': n.get('checked') == 'true', 'clickable': n.get('clickable') == 'true',
                        'checkable': n.get('checkable') == 'true', 'b': b})
        return [n for n in out if n['package'] in (PKG, 'android', '')]
    @staticmethod
    def labels(n): return [x.strip().casefold() for x in (n['text'], n['content-desc'], n['hint']) if x and x.strip()]
    def find(s, label, exact=True, wait=6.0, field=False):
        end, want = time.time()+wait, label.casefold()
        while True:
            ns = s.nodes()
            for n in ns:
                if field and 'EditText' not in n['class']: continue
                if any((l == want) if exact else (want in l) for l in s.labels(n)): return n
            if field:  # a label TextView directly above an EditText names it
                for lab in (n for n in ns if 'EditText' not in n['class'] and want in s.labels(n)):
                    below = [e for e in ns if 'EditText' in e['class'] and 0 <= e['b'][1]-lab['b'][3] <= 250 and e['b'][0] < lab['b'][2]]
                    if below: return min(below, key=lambda e: e['b'][1])
            if time.time() > end: return None
            time.sleep(0.5)
    def present(s, label, exact=False, wait=4.0): return s.find(label, exact, wait) is not None
    def tap(s, n): s.sh(f'input tap {(n["b"][0]+n["b"][2])//2} {(n["b"][1]+n["b"][3])//2}'); time.sleep(0.8)
    def tap_label(s, label, exact=True):
        n = s.find(label, exact)
        if not n: raise AssertionError(f'control "{label}" not found')
        s.tap(n); return n
    def keyboard_off(s):
        if 'mInputShown=true' in s.sh('dumpsys input_method'): s.sh('input keyevent KEYCODE_BACK'); time.sleep(0.6)
    def type_into(s, label, text):
        n = s.find(label, field=True)
        if not n: raise AssertionError(f'field "{label}" not found')
        s.tap(n); s.sh('input keyevent KEYCODE_MOVE_END'); s.sh('input keyevent ' + ' '.join(['KEYCODE_DEL']*40))
        if text: s.sh("input text '" + text.replace(' ', '%s') + "'")
        time.sleep(0.5); s.keyboard_off()
    def launch(s, fresh=False):
        if fresh and 'Success' not in s.sh(f'pm clear {PKG}'):  # some OEM builds (CPH2471) refuse pm clear over adb
            raise AssertionError(f'pm clear {PKG} was refused: app data is not fresh (uninstall before installing)')
        s.sh(f'am force-stop {PKG}')
        comp = s.sh(f'cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {PKG}').strip().splitlines()[-1:]
        if not comp or not comp[0].startswith(PKG + '/'): raise AssertionError(f'{PKG} has no launcher activity')
        for _ in range(3):  # -W: returns when the activity has launched; re-front it if another app's window covered it
            s.sh(f'am start -W -n {comp[0]}'); time.sleep(1.5)
            if s.foreground(): break
    def back(s): s.sh('input keyevent KEYCODE_BACK'); time.sleep(0.8)
    def shot(s, name):
        p = s.out/'screens'/f'{len(s.shots)+1:02d}-{name}.png'; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(s.adb('exec-out', 'screencap -p', binary=True)); s.shots.append(p.name)
    def luminance(s):
        raw = s.adb('exec-out', 'screencap', binary=True)
        w, h, fmt = (int.from_bytes(raw[i:i+4], 'little') for i in (0, 4, 8))
        px = raw[len(raw)-w*h*4:]  # RGBA_8888 rows after the 12- or 16-byte header
        vals = [0.2126*px[i]+0.7152*px[i+1]+0.0722*px[i+2] for i in range(0, len(px), 4*97)]
        return sum(vals)/len(vals)
    def foreground(s): return PKG in s.sh('dumpsys window | grep mCurrentFocus')

def checks(d, results, name, fn):
    try: fn(); results[name] = {'ok': True}
    except Exception as e: results[name] = {'ok': False, 'error': f'{type(e).__name__}: {e}'[:400]}
    print(name, 'PASS' if results[name]['ok'] else 'FAIL ' + results[name]['error'], flush=True)

def objective(d, screen, density):
    """Objective design checks on the current screen: labelled controls, touch targets >= 48dp, nothing off-screen."""
    ns = d.nodes(); size = [int(x) for x in re.findall(r'\d+', d.sh('wm size').split(':')[-1])[:2]]
    min_px = 48*density/160
    clickable = [n for n in ns if (n['clickable'] or n['checkable']) and n['package'] == PKG]
    return {'screen': screen, 'clickable': len(clickable),
            'unlabelled': [n['class'].split('.')[-1] for n in clickable if not d.labels(n) and not any(d.labels(c) for c in ns if c is not n and c['b'][0] >= n['b'][0] and c['b'][2] <= n['b'][2] and c['b'][1] >= n['b'][1] and c['b'][3] <= n['b'][3])],
            'small_targets': [(d.labels(n) or [n['class'].split('.')[-1]])[0] for n in clickable if (n['b'][2]-n['b'][0]) < min_px-1 or (n['b'][3]-n['b'][1]) < min_px-1],
            'offscreen_text': [n['text'][:30] for n in ns if n['text'] and n['package'] == PKG and (n['b'][2] > size[0]+1 or n['b'][0] < -1)]}

def main(serial, apk, out):
    out = Path(out); out.mkdir(parents=True, exist_ok=True); d = Dev(serial, out); r = {}; obj = []
    d.adb('uninstall', PKG); inst = d.adb('install', apk); r['install'] = {'ok': 'Success' in inst, 'output': inst.strip()[-200:]}
    time.sleep(8)  # other apps may react to the package change with a window (seen on CPH2471); let that settle first
    for _ in range(5):  # the shell can answer empty for a moment right after an install
        if (m := re.findall(r'\d+', d.sh('wm density'))): density = int(m[-1]); break
        time.sleep(1)
    else: raise SystemExit('cannot read the display density')
    d.sh('logcat -c'); d.launch()
    def a1():
        assert d.foreground(), 'app not in foreground after launch'
        assert d.present('No notes yet'), 'empty state "No notes yet" missing'
        assert d.find('New note') and d.find('Settings'), 'Home needs "New note" and "Settings"'
        d.shot('home-empty'); obj.append(objective(d, 'home-empty', density))
    def a2():
        d.tap_label('New note'); assert d.find('Title', field=True) and d.find('Body', field=True), 'Title/Body fields missing'
        save = d.find('Save'); assert save and not save['enabled'], 'Save must be disabled while Title is blank'
        d.shot('editor-empty'); obj.append(objective(d, 'editor-empty', density))
        d.type_into('Title', '   '); assert not d.find('Save')['enabled'], 'whitespace-only Title must keep Save disabled'
        d.type_into('Title', 'Temp note'); assert d.find('Save')['enabled'], 'Save must be enabled with a Title'
        d.back(); assert d.present('No notes yet'), 'Back must return Home without saving'
        d.tap_label('New note'); d.type_into('Title', 'Temp note'); d.tap_label('Cancel'); assert d.present('No notes yet'), 'Cancel must not save'
    def a3():
        d.tap_label('New note'); d.type_into('Title', 'Milk run'); d.type_into('Body', 'oat milk and bread'); d.shot('editor-filled')
        d.tap_label('Save'); assert d.present('Milk run'), 'saved title not listed on Home'; d.shot('home-list'); obj.append(objective(d, 'home-list', density))
        d.tap_label('Milk run', exact=False); assert d.present('oat milk and bread'), 'detail must show the body'; d.shot('detail'); obj.append(objective(d, 'detail', density))
    def a4():
        d.tap_label('Delete'); assert d.present('Delete this note?'), 'confirmation missing'; d.shot('delete-dialog')
        d.tap_label('Cancel'); assert d.present('oat milk and bread'), 'Cancel must keep the note'
        d.tap_label('Delete'); time.sleep(0.5)
        dlg = [n for n in d.nodes() if 'delete' in d.labels(n)]; d.tap(max(dlg, key=lambda n: n['b'][1]))  # the dialog button (lowest "Delete")
        assert d.present('No notes yet'), 'note not removed after Delete'
    def a5():
        d.tap_label('New note'); d.type_into('Title', 'Eggs dozen'); d.tap_label('Save'); assert d.present('Eggs dozen')
        d.launch(); assert d.present('Eggs dozen'), 'note lost after force-stop and relaunch'
    def a6():
        d.tap_label('Settings'); dm = d.find('Dark mode'); assert dm, '"Dark mode" switch missing'; d.shot('settings'); obj.append(objective(d, 'settings', density))
        light = d.luminance(); was = dm['checked']
        if was: d.tap(dm); time.sleep(1); light = d.luminance()
        d.tap(d.find('Dark mode')); time.sleep(1.5); dark = d.luminance(); d.shot('settings-dark')
        assert dark < light - 40, f'dark theme not applied (mean luminance {light:.0f} -> {dark:.0f})'
        d.back(); d.shot('home-dark'); d.tap_label('Settings'); assert d.find('Dark mode')['checked'], 'Dark mode not kept when Settings reopened'
        d.launch(); d.tap_label('Settings'); assert d.find('Dark mode')['checked'], 'Dark mode not kept across restart'
        d.tap(d.find('Dark mode')); time.sleep(1); d.back()
    def a7_a8():
        d.tap_label('Settings'); rp = d.find('Require PIN'); assert rp and not rp['checked'], '"Require PIN" must exist and default off'
        assert not d.find('Set PIN', wait=1), 'Set PIN must be hidden while Require PIN is off'
        d.tap(rp); assert d.find('Set PIN') and d.find('PIN', field=True), 'PIN field/Set PIN must show when on'; d.shot('settings-pin'); obj.append(objective(d, 'settings-pin', density))
        d.type_into('PIN', '12'); d.tap_label('Set PIN'); assert d.present('PIN must be 4 digits'), 'short PIN not rejected'; d.shot('pin-error')
        d.type_into('PIN', '1234'); d.tap_label('Set PIN'); assert d.present('PIN saved'), '4-digit PIN not accepted'; d.shot('pin-saved')
        d.tap(d.find('Require PIN')); assert not d.find('Set PIN', wait=1.5), 'Set PIN must hide when off'
        d.tap(d.find('Require PIN')); d.back(); d.tap_label('Settings'); assert not d.find('Require PIN')['checked'], 'Require PIN must be off when Settings is reopened'
    def a9():
        d.launch(); d.tap_label('Settings'); d.tap_label('About'); assert d.present('Version'), 'About must show "Version"'; d.shot('about'); obj.append(objective(d, 'about', density)); d.back()
        assert d.find('Require PIN'), 'Back from About must return to Settings'
    def a10():
        d.launch(); d.tap_label('Settings'); d.tap_label('Help')
        for _ in range(4):
            if d.find('Send', wait=1): break
            d.sh('input swipe 360 1300 360 400 300'); time.sleep(0.6)
        d.shot('help'); obj.append(objective(d, 'help', density))
        d.type_into('Email', 'not-an-email'); d.tap_label('Send'); assert d.present('Enter a valid email address'), 'invalid email not rejected'; d.shot('help-error')
        d.type_into('Email', 'me@example.com'); d.tap_label('Send'); assert d.present('Saved to outbox'), 'valid request not saved to outbox'; d.shot('help-sent')
    def a11():
        crash = d.adb('logcat', '-d', '-b', 'crash'); assert PKG not in crash, 'crash recorded for the app'
        perms = d.sh(f'dumpsys package {PKG} | grep -i "android.permission.INTERNET"'); assert 'INTERNET' not in perms, 'app requests network permission'
    for name, fn in (('A1', a1), ('A2', a2), ('A3', a3), ('A4', a4), ('A5', a5), ('A6', a6), ('A7-A8', a7_a8), ('A9', a9), ('A10', a10), ('A11', a11)):
        checks(d, r, name, fn)
        if name != 'A11' and (not r[name]['ok'] or not d.foreground()): d.launch()  # a failure must not cascade into the next criterion
    res = {'package': PKG, 'serial': serial, 'device': d.sh('getprop ro.product.model').strip(), 'android': d.sh('getprop ro.build.version.release').strip(),
           'criteria': r, 'passed': sum(1 for k, v in r.items() if k != 'install' and v['ok']), 'total': len(r)-1, 'objective': obj, 'screenshots': d.shots}
    res['all_passed'] = r['install']['ok'] and res['passed'] == res['total']
    (out/'result.json').write_text(json.dumps(res, indent=1)); print(json.dumps({k: res[k] for k in ('passed', 'total', 'all_passed')}))
    return 0 if res['all_passed'] else 1

if __name__ == '__main__': sys.exit(main(*sys.argv[1:4]))
