"""Verifier evidence helpers (plan Q03/Q04/Q08, ADR-0012): test counts and failing test ids from common runner output, and
tamper-evident digests of protected files and directories. The kernel decides; these only read.

Recognized runner summaries: pytest, unittest, node:test / TAP, Jest, Dart/Flutter. Unrecognized output returns None:
the kernel then reports "exit status only", never a guessed count."""
import hashlib, os, re
from pathlib import Path

MAX_TREE_FILES, MAX_TREE_BYTES = 20_000, 256_000_000

def counts(text):
    """{'passed','failed','skipped','total'} from the runner's final summary, or None when no known summary is present."""
    t = text or ''
    if re.search(r'\bno tests ran\b|^NO TESTS RAN|^No tests ran', t, re.I | re.M): return {'passed': 0, 'failed': 0, 'skipped': 0, 'total': 0}
    # pytest: "== 3 passed, 1 skipped in 0.12s ==" (also -q without the rule)
    lines = [l for l in t.splitlines() if re.search(r'\d+ (passed|failed|skipped|errors?|xfailed|xpassed)\b', l) and re.search(r'\bin [\d.]+s\b', l)]
    if lines:
        n = {k: int(v) for v, k in re.findall(r'(\d+) (passed|failed|skipped|errors?|xfailed|xpassed)\b', lines[-1])}
        failed = n.get('failed', 0)+n.get('error', 0)+n.get('errors', 0)+n.get('xpassed', 0)
        skipped = n.get('skipped', 0)+n.get('xfailed', 0)
        return {'passed': n.get('passed', 0), 'failed': failed, 'skipped': skipped, 'total': n.get('passed', 0)+failed+skipped}
    # unittest: "Ran 4 tests in 0.001s" + "OK (skipped=1)" / "FAILED (failures=1, errors=1)"
    m = re.findall(r'^Ran (\d+) tests? in', t, re.M)
    if m:
        total = int(m[-1]); tail = t[t.rfind('Ran '):]
        f = sum(int(x) for x in re.findall(r'(?:failures|errors|unexpected successes)=(\d+)', tail)); s = sum(int(x) for x in re.findall(r'(?:skipped|expected failures)=(\d+)', tail))
        return {'passed': total-f-s, 'failed': f, 'skipped': s, 'total': total}
    # node:test / TAP footer
    tap = dict((k, int(v)) for k, v in re.findall(r'^# (tests|pass|fail|skipped|todo|cancelled) (\d+)\s*$', t, re.M))
    if 'tests' in tap:
        return {'passed': tap.get('pass', 0), 'failed': tap.get('fail', 0)+tap.get('cancelled', 0), 'skipped': tap.get('skipped', 0)+tap.get('todo', 0), 'total': tap['tests']}
    # Jest: "Tests:       1 failed, 1 skipped, 3 passed, 5 total"
    m = re.findall(r'^Tests:\s+(.*\d+ total)', t, re.M)
    if m:
        n = {k: int(v) for v, k in re.findall(r'(\d+) (passed|failed|skipped|todo|total)', m[-1])}
        return {'passed': n.get('passed', 0), 'failed': n.get('failed', 0), 'skipped': n.get('skipped', 0)+n.get('todo', 0), 'total': n.get('total', 0)}
    # Dart / Flutter: "+5 ~1: All tests passed!" or "+3 -1: Some tests failed."
    m = re.findall(r'\+(\d+)(?: ~(\d+))?(?: -(\d+))?: (?:All tests passed|Some tests failed)', t)
    if m:
        p, s, f = (int(x or 0) for x in m[-1])
        return {'passed': p, 'failed': f, 'skipped': s, 'total': p+f+s}
    return None

def failing(text):
    """Ids of failed tests the runner names (pytest -rf/-ra summary, unittest, TAP, Dart); empty when it names none."""
    t = text or ''
    ids = set(re.findall(r'^(?:FAILED|ERROR) (\S+?)(?: - .*)?$', t, re.M))              # pytest short summary
    ids |= {f'{c}.{n}' for n, c in re.findall(r'^(?:FAIL|ERROR): (\S+) \((\S+)\)', t, re.M)}  # unittest
    ids |= {x.strip() for x in re.findall(r'^not ok \d+ - (.+)$', t, re.M)}                # TAP / node:test
    ids |= {x.strip() for x in re.findall(r'^\d+:\d+ \+\d+(?: ~\d+)? -\d+: (.+?) \[E\]$', t, re.M)}  # Dart
    return sorted(ids)

def digest(path):
    """sha256 of a file, or of a directory tree (relative paths, file modes and contents; symlinks by target text),
    'absent' when the path does not exist. Raises ValueError when a tree is too large to pin."""
    p = Path(path)
    if p.is_symlink(): return 'link:'+hashlib.sha256(os.readlink(p).encode()).hexdigest()
    if not p.exists(): return 'absent'
    if p.is_file(): return _file(p)
    h, files, size = hashlib.sha256(), 0, 0
    for dirpath, dirs, names in os.walk(p):
        dirs.sort()
        for n in sorted(names):
            f = Path(dirpath)/n; rel = f.relative_to(p).as_posix(); files += 1
            if files > MAX_TREE_FILES: raise ValueError(f'{path}: more than {MAX_TREE_FILES} files; protect a narrower path')
            if f.is_symlink(): h.update(f'{rel}\0link\0{os.readlink(f)}\0'.encode()); continue
            size += f.stat().st_size
            if size > MAX_TREE_BYTES: raise ValueError(f'{path}: more than {MAX_TREE_BYTES} bytes; protect a narrower path')
            h.update(f'{rel}\0{oct(f.stat().st_mode & 0o777)}\0{_file(f)}\0'.encode())
        for d in dirs: h.update(f'{Path(dirpath, d).relative_to(p).as_posix()}/\0'.encode())  # empty directories count too
    return 'tree:'+h.hexdigest()

def _file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        while b := f.read(1 << 20): h.update(b)
    return h.hexdigest()
