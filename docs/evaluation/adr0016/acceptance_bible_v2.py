"""ADR-0016 strengthened acceptance check v2 for the Bible app task (TASK-bible-v2.md), written and frozen before
generation (SHA-256 in FREEZE-bible-v2.md). It keeps v1's criteria (docs/evaluation/adr0015/acceptance_bible.py,
amendment 3) and adds:
- B10: bottom navigation with a selected state;
- B3: book progress and previous/next controls;
- B5: opening a bookmark;
- B6: the full speed cycle;
- B11: the empty state;
- B6: actual TextToSpeech playback (a player of the app or the TTS engine starts, from the system audio event log), not only
  a label change;
- B7: the question's blank, its reference, and that exactly one option completes the bundled KJV verse, which is then
  answered and must show "Correct";
- B8: day rollover through the TASK's test-clock extra `today`, so the device's own date is never changed;
- U1: objective UI defects (touch targets under 48 dp, unlabelled controls, off-screen text) on every captured screen,
  which fail acceptance, and every required screen must have been reached.

Independent of the harness: adb and uiautomator only, through acceptance.Dev. Usage:
python3 acceptance_bible_v2.py SERIAL APK OUT_DIR"""
import datetime, json, re, sys, time
import xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]/'adr0015'))
import acceptance as A

PKG = A.PKG = 'com.agentharness.bible'
KJV_DIR = Path(__file__).parents[2]/'evidence/adr0015/bible-app/inputs/kjv-chapters'  # the files the TASK bundles
VERSES = {f'{f.stem.rsplit("-", 1)[0]} {f.stem.rsplit("-", 1)[1]}:{l.split(" ", 1)[0]}': ' '.join(l.split(' ', 1)[1].split())
          for f in sorted(KJV_DIR.glob('*-*.txt')) for l in f.read_text(encoding='utf-8').splitlines() if l.strip()}
norm = lambda t: re.sub(r'[^\w\s]', '', t.replace('\u2019', "'")).casefold().split()

def completes(question, word):
    """The bundled verse that `question` (verse text with `_____` for the blank) becomes with `word` filled in, or None."""
    m = re.search(r'([^\n]*?)_{5,}([^\n]*)', re.sub(r'\b(Psalms|John|Haggai|Malachi) \d+:\d+\b', ' ', question))  # a reference on the same line
    if not m: return None
    filled = norm(m.group(1) + ' ' + word + ' ' + m.group(2))
    return next((ref for ref, v in VERSES.items() if ' '.join(filled) in ' '.join(norm(v)) and len(filled) >= 4), None)
KJV = {'Psalms 23:1': 'The LORD is my shepherd; I shall not want.',
       'John 3:16': 'For God so loved the world, that he gave his only begotten Son, that whosoever believeth in him should not perish, but have everlasting life.'}

def launch_with_today(d, day):
    """The TASK's test clock: start the launcher activity with string extra today=yyyy-MM-dd."""
    d.sh(f'am force-stop {PKG}'); comp = d.sh(f'cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {PKG}').strip().splitlines()[-1]
    d.sh(f'am start -W -n {comp} --es today {day}'); time.sleep(1.5); assert d.foreground(), f'app not in foreground after launch with today={day}'

def package_uid(d, pkg):
    m = re.search(r'uid:(\d+)', d.sh(f'cmd package list packages -U {pkg}')); return m.group(1) if m else None

def audio_started(d):
    """(time, piid) of every "state:started" in the system audio event log, and the uid that created each piid."""
    log = d.sh('dumpsys audio'); owner = dict(re.findall(r'new player piid:(\d+) uid/pid:(\d+)/', log))
    return {(t, pid) for t, pid in re.findall(r'(\d\d-\d\d \d\d:\d\d:\d\d:\d+) player piid:(\d+) state:started', log)}, owner

def main(serial, apk, out):
    out = Path(out); out.mkdir(parents=True, exist_ok=True); d = A.Dev(serial, out); r = {}; obj = []
    d.adb('uninstall', PKG); inst = d.adb('install', apk); r['install'] = {'ok': 'Success' in inst, 'output': inst.strip()[-200:]}
    if not r['install']['ok']:  # nothing to check: no APK, or it does not install (amendment 1)
        res = {'version': 2, 'package': PKG, 'serial': serial, 'criteria': r, 'passed': 0, 'total': 0, 'all_passed': False, 'not_checked': {'all': 'not installed'},
               'classification': 'not_installed', 'design_release': 'unverified'}
        (out/'result.json').write_text(json.dumps(res, indent=1)); print(json.dumps({k: res[k] for k in ('passed', 'total', 'classification')})); return 1
    time.sleep(8)  # other apps may react to the package change with a window (seen on CPH2471)
    density = int(re.findall(r'\d+', d.sh('wm density'))[-1]); W, H = map(int, re.findall(r'(\d+)x(\d+)', d.sh('wm size'))[-1])
    d.sh('logcat -b crash -c'); d.launch()
    texts = lambda: [t for n in d.nodes() for t in (n['text'], n['content-desc']) if t]
    def selected():  # labels of selected nodes (acceptance.Dev does not parse "selected")
        x = d.adb('exec-out', 'uiautomator dump /dev/tty'); m = re.search(r'<\?xml.*</hierarchy>', x, re.S)
        return [(n.get('text') or n.get('content-desc') or '').casefold() for n in ET.fromstring(m.group(0)).iter('node') if n.get('selected') == 'true'] if m else []
    def scroll_find(label, exact=False, tries=6):
        for _ in range(tries):
            if (n := d.find(label, exact, wait=1.5)): return n
            d.sh(f'input swipe {W//2} {int(H*0.75)} {W//2} {int(H*0.3)} 350'); time.sleep(0.7)
        return None
    def progress(label):  # the "x/y" text nearest to a node labelled exactly `label`
        ns = d.nodes(); c = lambda n: ((n['b'][0]+n['b'][2])/2, (n['b'][1]+n['b'][3])/2)
        labs = [n for n in ns if label.casefold() in d.labels(n)]; vals = [n for n in ns if re.fullmatch(r'\s*\d+\s*/\s*\d+\s*', n['text'])]
        pairs = [(abs(c(a)[0]-c(v)[0])+abs(c(a)[1]-c(v)[1]), v['text'].replace(' ', '')) for a in labs for v in vals]
        return min(pairs)[1] if pairs else None
    def nav(label):  # a bottom-bar item: labelled, in the bottom 15 %, clickable or inside a clickable
        ns = d.nodes()
        return next((n for n in ns if label.casefold() in d.labels(n) and n['b'][1] > H*0.85), None)
    def go(label):  # open a bottom-navigation destination, or fail with the reason
        n = nav(label); assert n, f'bottom navigation item "{label}" missing'; d.tap(n); time.sleep(0.6)
    def open_chapter(book, chapter):
        d.launch(); go('Bible')
        b = scroll_find(book, exact=True); assert b, f'book "{book}" not listed'; d.tap(b)
        c = scroll_find(str(chapter), exact=True) or scroll_find(f'{book} {chapter}', exact=True) or scroll_find(f'Chapter {chapter}', exact=True)
        assert c, f'chapter {chapter} of {book} not listed'; d.tap(c)
        assert d.present(f'{book} {chapter}'), f'reading screen title "{book} {chapter}" missing'
    def awake():  # None, or why the device needs the operator. Wakes the screen and asks to dismiss a non-secure keyguard; changes no setting
        d.sh('input keyevent KEYCODE_WAKEUP'); d.sh('wm dismiss-keyguard'); time.sleep(1)
        w = d.sh('dumpsys window'); pw = d.sh('dumpsys power')
        if 'isKeyguardShowing=true' in w or 'mWakefulness=Asleep' in pw or 'mWakefulness=Dozing' in pw: return 'the device is asleep or locked (keyguard showing); the operator must unlock it'
        return None
    launch_on = lambda day: launch_with_today(d, day)
    uid = lambda pkg: package_uid(d, pkg)
    started_players = lambda: audio_started(d)
    def capture(name):
        d.shot(name); o = A.objective(d, name, density); obj.append(o); return o
    def b11():  # fresh install: Bookmarks is empty
        go('Bookmarks')
        words = [t for t in texts() if len(t.split()) >= 4]; assert words, 'Bookmarks empty state has no sentence'
        assert any('bible' in l for n in d.nodes() if n['clickable'] for l in d.labels(n)) or d.find('Bible', exact=False), 'empty state offers no way to the Bible'
        capture('bookmarks-empty')
    def b1():
        d.launch(); assert d.foreground(), 'app not in foreground'
        for lab in ('Amen', 'Pray', 'Study', 'Quiz'): assert d.find(lab, exact=False), f'Home is missing "{lab}"'
        refs = [m.group(0) for t in texts() if (m := re.search(r'\b(Psalms|John|Haggai|Malachi) \d+:\d+\b', t))]
        assert refs, 'no verse reference on Home'
        shown = ' '.join(norm(' '.join(texts())))  # amendment 3: the verse shown is the bundled text of the reference shown
        assert any(r in VERSES and ' '.join(norm(VERSES[r])) in shown for r in refs), f'the verse text on Home is not the bundled KJV text of {refs[0]}'
        assert progress('Pray') == '0/2', f'Pray progress is {progress("Pray")!r}, expected "0/2"'
        capture('home')
    def b10():
        d.launch()
        for lab in ('Home', 'Bible', 'Quiz', 'Bookmarks'):
            n = nav(lab); assert n, f'bottom navigation item "{lab}" missing on Home'
            assert (n['b'][3]-n['b'][1])*160/density >= 47, f'navigation item "{lab}" is under 48 dp tall'
        assert any('home' in s for s in selected()), f'Home is not marked selected in the bottom navigation ({selected()})'
        go('Bible')
        assert any('bible' in s for s in selected()), 'Bible is not marked selected after opening it'
    def b2():
        d.launch(); d.tap_label('Amen', exact=True); assert d.present('Amen'), 'Amen result screen missing'
        initials = [t.strip() for t in texts() if re.fullmatch(r'\s*[SMTWF]\s*', t)]; assert len(initials) >= 7, f'week chart initials missing ({initials})'
        capture('amen-result'); d.back(); time.sleep(0.8)
        assert progress('Pray') == '1/2', f'Pray progress is {progress("Pray")!r}, expected 1/2'
        d.launch(); assert progress('Pray') == '1/2', 'Pray progress not kept across restart (same day)'
    def b3():
        d.launch(); go('Bible')
        assert d.present('Old Testament') and d.present('New Testament'), 'testament headings missing'
        for book in ('Psalms', 'Haggai', 'Malachi', 'John'): assert scroll_find(book, exact=True), f'book "{book}" missing'
        assert progress('Psalms') is not None, 'no read progress (x/y) shown with the books'
        capture('bible-books'); open_chapter('Psalms', 23)
        assert d.present(KJV['Psalms 23:1'], exact=False), 'Psalms 23:1 is not the KJV text'
        assert d.find('Previous chapter', exact=False) and d.find('Next chapter', exact=False), 'previous/next chapter controls missing'
        capture('reading-psalms-23')
        open_chapter('John', 3)
        for _ in range(8):
            if d.present('For God so loved the world', wait=1): break
            d.sh(f'input swipe {W//2} {int(H*0.75)} {W//2} {int(H*0.3)} 350'); time.sleep(0.6)
        n = next((x for x in texts() if 'For God so loved the world' in x), '')
        assert ' '.join(n.split()).find(KJV['John 3:16']) >= 0, f'John 3:16 is not the KJV text: {n[:120]!r}'
    def b4():
        open_chapter('Psalms', 23); d.tap(scroll_find('Mark as read')); time.sleep(0.8); d.back()
        assert d.find('Read', exact=False), '"Read" not shown in the chapter list after Mark as read'
        d.launch(); go('Bible'); d.tap(scroll_find('Psalms', exact=True)); assert d.find('Read', exact=False), 'read mark lost after restart'
    def b5():
        open_chapter('John', 3); d.tap(d.find('Bookmark', exact=False) or scroll_find('Bookmark')); time.sleep(0.8)
        d.launch(); go('Bookmarks')
        e = d.find('John 3', exact=False); assert e, 'bookmarked chapter not listed after restart'; capture('bookmarks')
        d.tap(e); time.sleep(0.8)
        assert d.present('John 3') and d.present('For God so loved', exact=False, wait=1) or scroll_find('For God so loved'), 'the bookmark does not open John 3'
    def b6():
        open_chapter('Psalms', 23); d.tap_label('Audio', exact=False)
        engines = set(re.findall(r'packageName=(\S+)', d.sh('cmd package query-services -a android.intent.action.TTS_SERVICE'))) 
        uids = {u for u in [uid(PKG)] + [uid(e) for e in engines] if u}; before, _ = started_players()
        d.tap_label('Play', exact=True); assert d.find('Pause', exact=True), 'Play did not switch to Pause'
        for _ in range(10):  # speech starts after engine initialisation; up to ~10 s
            after, owner = started_players(); new = {pid for _, pid in after - before if owner.get(pid) in uids}
            if new: break
            time.sleep(1)
        assert new, f'no audio playback started by the app or the TTS engine ({sorted(engines)}) after Play: only the label changed'
        for a, b in (('1.0X', '1.25X'), ('1.25X', '1.5X'), ('1.5X', '1.0X')):
            sp = d.find(a, exact=True); assert sp, f'speed "{a}" missing'; d.tap(sp); assert d.find(b, exact=True), f'speed did not cycle from {a} to {b}'
        capture('audio-player'); d.tap_label('Pause', exact=True)
    def b7():
        d.launch(); go('Quiz')
        assert d.present('Question 1'), '"Question 1" missing'; capture('quiz')
        q = next((t for t in texts() if '_____' in t), None); assert q, 'no question text with the blank "_____"'
        assert any(re.search(r'\b(Psalms|John|Haggai|Malachi) \d+:\d+\b', t) for t in texts()), 'no verse reference on the question'
        opts = [n for n in d.nodes() if n['clickable'] and d.labels(n) and not set(d.labels(n)) & {'quiz', 'back', 'navigate up', 'home', 'bible', 'bookmarks'} and len(d.labels(n)[0]) < 60 and n['b'][1] < H*0.85]
        assert len(opts) == 4, f'not exactly four options ({[d.labels(o) for o in opts]})'
        right = [o for o in opts if completes(q, d.labels(o)[0])]
        assert len(right) == 1, f'{len(right)} options complete a bundled verse (expected exactly 1): {[d.labels(o)[0] for o in opts]} for {q[:120]!r}'
        d.tap(right[0]); assert d.present('Correct', exact=False, wait=3), 'the right option did not show "Correct"'
        d.shot('quiz-feedback'); d.launch(); assert progress('Quiz') == '1/3', f'Quiz progress on Home is {progress("Quiz")!r}, expected 1/3'
    def b8():  # after B2/B4/B5/B7: tomorrow (test clock) resets daily progress, keeps bookmarks and read marks
        today = datetime.date.fromisoformat(d.sh('date +%Y-%m-%d').strip()); launch_on((today + datetime.timedelta(days=1)).isoformat())
        got = {k: progress(k) for k in ('Pray', 'Study', 'Quiz')}
        assert got == {'Pray': '0/2', 'Study': '0/2', 'Quiz': '0/3'}, f'daily progress after the day changed: {got}'
        go('Bookmarks'); assert d.find('John 3', exact=False), 'bookmark lost when the day changed'
        go('Bible'); d.tap(scroll_find('Psalms', exact=True)); assert d.find('Read', exact=False), 'read mark lost when the day changed'
        launch_on(today.isoformat())
    def b9():
        assert PKG not in d.adb('logcat', '-d', '-b', 'crash'), 'crash recorded for the app'
        assert 'android.permission.INTERNET' not in d.sh(f'dumpsys package {PKG} | grep -i permission'), 'app requests INTERNET'
    def u1():  # objective UI defects on every captured screen fail acceptance
        bad = {o['screen']: {k: o[k] for k in ('unlabelled', 'small_targets', 'offscreen_text') if o[k]} for o in obj}
        bad = {k: v for k, v in bad.items() if v}; assert not bad, f'objective UI defects: {bad}'
        missing = {'bookmarks-empty', 'home', 'amen-result', 'bible-books', 'reading-psalms-23', 'bookmarks', 'audio-player', 'quiz'} - {o['screen'] for o in obj}
        assert not missing, f'screens never reached, so never measured: {sorted(missing)}'
    blocked = None
    for name, fn in (('B11', b11), ('B1', b1), ('B10', b10), ('B2', b2), ('B3', b3), ('B4', b4), ('B5', b5), ('B6', b6), ('B7', b7), ('B8', b8), ('B9', b9), ('U1', u1)):
        if (blocked := awake()): break  # an environment problem is never filed as an app failure
        A.checks(d, r, name, fn)
        if name not in ('B9', 'U1') and not r[name]['ok'] and not (blocked := awake()): d.launch()
        if blocked: r.pop(name); break
    res = {'version': 2, 'package': PKG, 'serial': serial, 'device': d.sh('getprop ro.product.model').strip(), 'criteria': r,
           'passed': sum(1 for k, v in r.items() if k != 'install' and v['ok']), 'total': len(r)-1, 'objective': obj, 'screenshots': d.shots}
    res['all_passed'] = r['install']['ok'] and res['passed'] == res['total']
    res['not_checked'] = {k: blocked for k in ('B11', 'B1', 'B10', 'B2', 'B3', 'B4', 'B5', 'B6', 'B7', 'B8', 'B9', 'U1') if k not in r} if blocked else {}
    res['environment_blocked'] = blocked
    res['classification'] = 'environment_blocked' if blocked else 'all_mandatory_verified' if res['all_passed'] and not res['not_checked'] else 'executed_checks_passed' if res['all_passed'] else 'build_only' if r['install']['ok'] and not res['passed'] else 'failed'
    res['design_release'] = 'unverified: needs an independent (human or calibrated blind) review, rubric mean >= 4 and every dimension >= 3'
    (out/'result.json').write_text(json.dumps(res, indent=1)); print(json.dumps({k: res[k] for k in ('passed', 'total', 'all_passed', 'classification')}))
    return 0 if res['classification'] == 'all_mandatory_verified' else 1

if __name__ == '__main__': sys.exit(main(*sys.argv[1:4]))
