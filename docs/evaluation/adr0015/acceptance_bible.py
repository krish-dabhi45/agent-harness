"""ADR-0015 protected acceptance check for the generated Bible app (written and frozen before generation; SHA-256 in
FREEZE-bible.md). Independent of the harness device tools: adb + uiautomator through acceptance.Dev (validated on a real
device). Expected verse texts were extracted from Project Gutenberg eBook #10 (KJV, public domain; file sha256
0204adae…83c0) by the operator, not by the model. Usage: python3 acceptance_bible.py SERIAL APK OUT_DIR"""
import json, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import acceptance as A

PKG = A.PKG = 'com.agentharness.bible'
KJV = {'Psalms 23:1': 'The LORD is my shepherd; I shall not want.',
       'John 3:16': 'For God so loved the world, that he gave his only begotten Son, that whosoever believeth in him should not perish, but have everlasting life.'}

def main(serial, apk, out):
    out = Path(out); out.mkdir(parents=True, exist_ok=True); d = A.Dev(serial, out); r = {}; obj = []
    d.adb('uninstall', PKG); inst = d.adb('install', apk); r['install'] = {'ok': 'Success' in inst, 'output': inst.strip()[-200:]}
    time.sleep(8)  # other apps may react to the package change with a window (seen on CPH2471); let that settle first
    for _ in range(5):
        if (m := re.findall(r'\d+', d.sh('wm density'))): density = int(m[-1]); break
        time.sleep(1)
    d.sh('logcat -b crash -c'); d.launch()
    texts = lambda: [t for n in d.nodes() for t in (n['text'], n['content-desc']) if t]
    def progress(label):  # the "x/y" text nearest to a node labelled exactly `label` (Pray/Study/Quiz tiles share a format)
        ns = d.nodes(); c = lambda n: ((n['b'][0]+n['b'][2])/2, (n['b'][1]+n['b'][3])/2)
        labs = [n for n in ns if label.casefold() in d.labels(n)]; vals = [n for n in ns if re.fullmatch(r'\s*\d+\s*/\s*\d+\s*', n['text'])]
        pairs = [(abs(c(a)[0]-c(v)[0])+abs(c(a)[1]-c(v)[1]), v['text'].replace(' ', '')) for a in labs for v in vals]
        return min(pairs)[1] if pairs else None
    def scroll_find(label, exact=False, tries=6):
        for _ in range(tries):
            if (n := d.find(label, exact, wait=1.5)): return n
            d.sh('input swipe 360 1250 360 450 350'); time.sleep(0.7)
        return None
    def open_chapter(book, chapter):
        d.launch(); d.tap_label('Bible')
        b = scroll_find(book, exact=True); assert b, f'book "{book}" not listed'; d.tap(b)
        c = scroll_find(str(chapter), exact=True) or scroll_find(f'{book} {chapter}', exact=True) or scroll_find(f'Chapter {chapter}', exact=True)
        assert c, f'chapter {chapter} of {book} not listed'; d.tap(c)
        assert d.present(f'{book} {chapter}'), f'reading screen title "{book} {chapter}" missing'
    def b1():
        assert d.foreground(), 'app not in foreground'
        for lab in ('Amen', 'Pray', 'Study', 'Bible', 'Quiz'): assert d.find(lab, exact=False), f'Home is missing "{lab}"'
        assert any(re.search(r'\b(Psalms|John|Haggai|Malachi) \d+:\d+\b', t) for t in texts()), 'no verse reference on Home'
        assert progress('Pray') == '0/2', f'Pray progress is {progress("Pray")!r}, expected "0/2" before praying'
        d.shot('home'); obj.append(A.objective(d, 'home', density))
    def b2():
        d.tap_label('Amen', exact=True)
        assert d.present('Amen'), 'Amen result screen missing'
        initials = [t.strip() for t in texts() if re.fullmatch(r'\s*[SMTWF]\s*', t)]
        assert len(initials) >= 7, f'week chart initials missing ({initials})'
        d.shot('amen-result'); obj.append(A.objective(d, 'amen-result', density))
        d.back(); time.sleep(0.8)
        assert progress('Pray') == '1/2', f'Pray progress is {progress("Pray")!r}, expected 1/2'
        d.launch(); assert progress('Pray') == '1/2', 'Pray progress not kept across restart (same day)'
    def b3():
        d.launch(); d.tap_label('Bible')
        assert d.present('Old Testament') and d.present('New Testament'), 'testament headings missing'
        for book in ('Psalms', 'Haggai', 'Malachi', 'John'): assert scroll_find(book, exact=True), f'book "{book}" missing'
        d.shot('bible-books'); obj.append(A.objective(d, 'bible-books', density))
        open_chapter('Psalms', 23)
        assert d.present(KJV['Psalms 23:1'], exact=False), 'Psalms 23:1 is not the KJV text'
        d.shot('reading-psalms-23'); obj.append(A.objective(d, 'reading', density))
        open_chapter('John', 3)
        for _ in range(8):
            if d.present('For God so loved the world', wait=1): break
            d.sh('input swipe 360 1250 360 450 350'); time.sleep(0.6)
        n = next((x for x in texts() if 'For God so loved the world' in x), '')
        assert ' '.join(n.split()).find(KJV['John 3:16']) >= 0, f'John 3:16 is not the KJV text: {n[:120]!r}'
    def b4():
        open_chapter('Psalms', 23); d.tap(scroll_find('Mark as read')); time.sleep(0.8); d.back()
        assert d.find('Read', exact=False), '"Read" not shown in the chapter list after Mark as read'
        d.launch(); d.tap_label('Bible'); d.tap(scroll_find('Psalms', exact=True)); assert d.find('Read', exact=False), 'read mark lost after restart'
    def b5():
        open_chapter('John', 3); d.tap(d.find('Bookmark', exact=False) or scroll_find('Bookmark')); time.sleep(0.8)
        d.launch(); d.tap_label('Bible'); d.tap(scroll_find('Bookmarks', exact=True))
        assert d.present('John 3'), 'bookmarked chapter not listed after restart'; d.shot('bookmarks')
    def b6():
        open_chapter('Psalms', 23); d.tap_label('Audio', exact=False)
        d.tap_label('Play', exact=True); assert d.find('Pause', exact=True), 'Play did not switch to Pause'
        sp = d.find('1.0X', exact=True); assert sp, 'speed "1.0X" missing'; d.tap(sp)
        assert d.find('1.25X', exact=True), 'speed did not cycle to 1.25X'; d.shot('audio-player'); obj.append(A.objective(d, 'audio', density))
        d.tap_label('Pause', exact=True)
    def b7():
        d.launch(); q = [n for n in d.nodes() if 'quiz' in d.labels(n)]; d.tap(q[-1])
        assert d.present('Question 1'), '"Question 1" missing'
        before = texts(); d.shot('quiz-question'); obj.append(A.objective(d, 'quiz', density))
        opts = [n for n in d.nodes() if n['clickable'] and d.labels(n) and not set(d.labels(n)) & {'quiz', 'back', 'navigate up'} and len(d.labels(n)[0]) < 60]  # text or contentDescription, as TASK-bible.md allows
        assert len(opts) >= 4, f'fewer than four options ({[d.labels(o) for o in opts]})'
        d.tap(opts[0]); assert d.present('Correct', exact=False, wait=3) or d.present('Wrong', exact=False, wait=1), 'no Correct/Wrong feedback'
        d.shot('quiz-feedback'); d.launch(); assert progress('Quiz') == '1/3', f'Quiz progress on Home is {progress("Quiz")!r}, expected 1/3'
    def b9():
        assert PKG not in d.adb('logcat', '-d', '-b', 'crash'), 'crash recorded for the app'
        assert 'android.permission.INTERNET' not in d.sh(f'dumpsys package {PKG} | grep -i permission'), 'app requests INTERNET'
    for name, fn in (('B1', b1), ('B2', b2), ('B3', b3), ('B4', b4), ('B5', b5), ('B6', b6), ('B7', b7), ('B9', b9)):
        A.checks(d, r, name, fn)
        if name != 'B9' and not r[name]['ok']: d.launch()
    res = {'package': PKG, 'serial': serial, 'device': d.sh('getprop ro.product.model').strip(), 'criteria': r,
           'passed': sum(1 for k, v in r.items() if k != 'install' and v['ok']), 'total': len(r)-1, 'objective': obj, 'screenshots': d.shots,
           'not_checked': {'B8': 'day rollover not simulated on the device'}}
    res['all_passed'] = r['install']['ok'] and res['passed'] == res['total']
    (out/'result.json').write_text(json.dumps(res, indent=1)); print(json.dumps({k: res[k] for k in ('passed', 'total', 'all_passed')}))
    return 0 if res['all_passed'] else 1

if __name__ == '__main__': sys.exit(main(*sys.argv[1:4]))
