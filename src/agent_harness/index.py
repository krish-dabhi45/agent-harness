"""Persistent incremental code index: FTS5 text, Python AST + JS/TS Tree-sitter symbols, import dependency records.

Queries never walk the tree. Changed paths arrive from filesystem notifications (inotify on Linux), IDE file events and
direct notification after agent edits; they are coalesced and applied in one transaction before the next query (and by
the watcher after a short debounce). Full reconciliation runs at start (service restart), after watcher overflow or
failure, when ignore rules change, and periodically in poll mode; size + mtime are only a hint, racy files are re-hashed.
"""
import ast
from contextlib import contextmanager
import ctypes
import ctypes.util
import hashlib
import os
import posixpath
import re
import select
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
import tree_sitter, tree_sitter_javascript, tree_sitter_typescript

EXTENSIONS = {'.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.dart', '.go', '.rs', '.java', '.c', '.h', '.cpp', '.hpp', '.json', '.md', '.toml', '.yaml', '.yml', '.sql', '.html', '.css'}
SKIP = {'node_modules', 'vendor', 'dist', 'build', '__pycache__', 'coverage', 'target'}
JS = {'.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs'}
PARSER_VERSION = 4          # schema/parsing/edge format; a change rebuilds the index
RACY_NS = 2_000_000_000     # files modified within 2 s of being indexed are re-hashed on reconcile (stat is a hint)
DEBOUNCE = 0.1              # seconds of quiet before the watcher applies queued paths
MAX_FILE = 1_000_000
TS_LANG = {'.ts': tree_sitter.Language(tree_sitter_typescript.language_typescript()), '.tsx': tree_sitter.Language(tree_sitter_typescript.language_tsx())}
JS_LANG = tree_sitter.Language(tree_sitter_javascript.language())   # also JSX
JS_DECL = {'function_declaration': 'function', 'generator_function_declaration': 'function', 'function_signature': 'function', 'class_declaration': 'class',
           'abstract_class_declaration': 'class', 'interface_declaration': 'interface', 'type_alias_declaration': 'type', 'enum_declaration': 'enum', 'method_definition': 'method'}
JS_EXT = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')

# --- .gitignore -----------------------------------------------------------------------------------------------
def _translate(p):
    out, i, n = [], 0, len(p)
    while i < n:
        c = p[i]
        if c == '\\' and i+1 < n: out.append(re.escape(p[i+1])); i += 2
        elif p.startswith('**/', i) and (i == 0 or p[i-1] == '/'): out.append('(?:.*/)?'); i += 3
        elif p.startswith('/**', i) and i+3 == n: out.append('/.*'); i += 3
        elif p.startswith('**', i): out.append('[^/]*'); i += 2   # '**' not next to a slash is an ordinary '*'
        elif c == '*': out.append('[^/]*'); i += 1
        elif c == '?': out.append('[^/]'); i += 1
        elif c == '[':
            j = i+1+(p[i+1:i+2] in ('!', '^')); j = p.find(']', j+(p[j:j+1] == ']'))
            if j < 0: out.append(re.escape(c)); i += 1; continue
            body = p[i+1:j]; neg = body[:1] in ('!', '^')
            out.append('['+('^' if neg else '')+(body[1:] if neg else body).replace('\\', '\\\\')+']'); i = j+1
        else: out.append(re.escape(c)); i += 1
    return ''.join(out)

def _rule(line):
    """One .gitignore line -> (regex, negated, dir_only) or None."""
    line = line.rstrip('\r\n')
    while line.endswith(' ') and not line.endswith('\\ '): line = line[:-1]
    if not line or line.startswith('#'): return None
    neg = line.startswith('!')
    if neg: line = line[1:]
    dir_only = line.endswith('/')
    line = line.rstrip('/')
    if not line: return None
    anchored = '/' in line
    body = _translate(line.lstrip('/'))
    return re.compile(body if anchored else '(?:.*/)?'+body), neg, dir_only

class Ignore:
    """Git ignore semantics for the root and nested .gitignore files, .git/info/exclude and the user's global excludes
    file (last match wins, deeper files override, negation, anchoring, dir-only, **), plus operator exclusions that
    nothing can re-include. Global and info rules are read at start (a change needs a restart or explicit refresh)."""
    def __init__(self, root, exclude=()):
        self.root = Path(root); self.exclude_source = '\n'.join(exclude)
        self.operator = [r for r in map(_rule, exclude) if r]
        self.base = [f for f in (self._read('', _global_excludes(self.root)), self._read('', self.root/'.git'/'info'/'exclude')) if f]  # lowest precedence first
        self.files = {}  # directory -> (base, text, rules) for each .gitignore
        self.ordered = list(self.base)
    @staticmethod
    def _read(base, path):
        try: text = path.read_text(encoding='utf-8', errors='replace') if path.is_file() and not path.is_symlink() else None
        except OSError: text = None
        return (base, text, [r for r in map(_rule, text.splitlines()) if r]) if text is not None else None
    def _load(self, base, path):
        f = self._read(base, path)
        if f: self.files[base] = f
        else: self.files.pop(base, None)
        # Deeper .gitignore files override shallower ones: evaluate them later (last match wins).
        self.ordered = self.base+sorted(self.files.values(), key=lambda x: (x[0] != '', x[0].count('/'), x[0]))
    def load_dir(self, rel_dir): self._load(rel_dir, (self.root/rel_dir if rel_dir else self.root)/'.gitignore')
    def match(self, rel, is_dir):
        """Rules for this exact path (callers check ancestors, e.g. by pruning ignored directories)."""
        for rx, _, dir_only in self.operator:
            if (is_dir or not dir_only) and rx.fullmatch(rel): return True
        hit = False
        for base, _, rules in self.ordered:
            if base and not rel.startswith(base+'/'): continue
            sub = rel[len(base)+1:] if base else rel
            for rx, neg, dir_only in rules:
                if (is_dir or not dir_only) and rx.fullmatch(sub): hit = not neg
        return hit
    def ignored(self, rel, is_dir):
        parts = rel.split('/')
        return any(self.match('/'.join(parts[:k]), True) for k in range(1, len(parts))) or self.match(rel, is_dir)
    def fingerprint(self):
        return hashlib.sha256(repr((self.exclude_source, [t for _, t, _ in self.base], sorted((b, t) for b, t, _ in self.files.values()))).encode()).hexdigest()

def _global_excludes(root):
    """git's core.excludesFile as git resolves it for this repository, else its default $XDG_CONFIG_HOME/git/ignore."""
    try: path = subprocess.run(['git', 'config', '--get', '--path', 'core.excludesFile'], cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError): path = ''
    if path: return Path(root, path)  # a relative value is relative to the working tree, as in git
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'git'/'ignore'

# --- Linux inotify (ctypes; no third-party watcher) -------------------------------------------------------------
class Inotify:
    MODIFY, ATTRIB, CLOSE_WRITE, MOVED_FROM, MOVED_TO, CREATE, DELETE, DELETE_SELF, MOVE_SELF = 0x2, 0x4, 0x8, 0x40, 0x80, 0x100, 0x200, 0x400, 0x800
    Q_OVERFLOW, IGNORED, ISDIR, ONLYDIR, DONT_FOLLOW, EXCL_UNLINK = 0x4000, 0x8000, 0x40000000, 0x01000000, 0x02000000, 0x04000000
    MASK = MODIFY|ATTRIB|CLOSE_WRITE|MOVED_FROM|MOVED_TO|CREATE|DELETE|DELETE_SELF|MOVE_SELF|ONLYDIR|DONT_FOLLOW|EXCL_UNLINK
    def __init__(self, on_paths, on_overflow):
        if not sys.platform.startswith('linux'): raise OSError('inotify is Linux-only')
        self.libc = ctypes.CDLL(ctypes.util.find_library('c') or None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0: raise OSError(ctypes.get_errno(), 'inotify_init1 failed')
        self.on_paths, self.on_overflow = on_paths, on_overflow
        self.wd, self.rel, self.lock = {}, {}, threading.Lock()
        self.stop_r, self.stop_w = os.pipe()
        self.thread = threading.Thread(target=self._run, name='index-inotify', daemon=True); self.thread.start()
    def add(self, path, rel):
        """Watch one directory; OSError(ENOSPC) when the user watch limit is reached."""
        wd = self.libc.inotify_add_watch(self.fd, os.fsencode(path), self.MASK)
        if wd < 0: raise OSError(ctypes.get_errno(), f'inotify_add_watch failed for {rel or "."}')
        with self.lock: self.wd[wd] = rel; self.rel[rel] = wd
    def _drop(self, rel):
        with self.lock:
            for r in [r for r in self.rel if r == rel or r.startswith(rel+'/')]:
                wd = self.rel.pop(r); self.wd.pop(wd, None); self.libc.inotify_rm_watch(self.fd, wd)
    def _run(self):
        while True:
            ready, _, _ = select.select([self.fd, self.stop_r], [], [])
            if self.stop_r in ready: return
            try: buf = os.read(self.fd, 1 << 16)
            except BlockingIOError: continue
            paths, overflow, i = set(), False, 0
            while i < len(buf):
                wd, mask, _, n = struct.unpack_from('iIII', buf, i); name = buf[i+16:i+16+n].rstrip(b'\0').decode(errors='surrogateescape'); i += 16+n
                if mask & self.Q_OVERFLOW: overflow = True; continue
                with self.lock: base = self.wd.get(wd)
                if mask & self.IGNORED:
                    with self.lock:
                        r = self.wd.pop(wd, None)
                        if r is not None and self.rel.get(r) == wd: self.rel.pop(r)
                    continue
                if base is None or not name: continue
                rel = f'{base}/{name}' if base else name
                if mask & self.ISDIR and mask & self.MOVED_FROM: self._drop(rel)  # its watches now point at the new location
                paths.add(rel)
            if paths: self.on_paths(paths)
            if overflow: self.on_overflow()
    def close(self):
        os.write(self.stop_w, b'x'); self.thread.join(5)
        for fd in (self.fd, self.stop_r, self.stop_w): os.close(fd)

# --- index ----------------------------------------------------------------------------------------------------
class CodeIndex:
    def __init__(self, root, database, path_guard, exclude=(), poll_interval=5.0):
        self.root = Path(root).resolve()
        self.database = Path(database)
        self.guard = path_guard
        self.ignore = Ignore(self.root, exclude)
        self.poll_interval = poll_interval
        self.database.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.database, os.O_CREAT | os.O_RDWR, 0o600); os.close(fd)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            cols = {r[1] for r in db.execute("PRAGMA table_info(files)")}
            meta = dict(db.execute('SELECT key,value FROM meta')) if db.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() else {}
            if cols and ('doc' not in cols or meta.get('parser_version') != str(PARSER_VERSION)):
                # v0.2 layout or another parser version: the index is a cache, rebuild it.
                db.executescript('DROP TABLE IF EXISTS files; DROP TABLE IF EXISTS code; DROP TABLE IF EXISTS symbols; DROP TABLE IF EXISTS edges; DROP TABLE IF EXISTS meta;')
            db.executescript('''CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, hash TEXT, size INTEGER, mtime_ns INTEGER, indexed_ns INTEGER, doc INTEGER);
            CREATE VIRTUAL TABLE IF NOT EXISTS code USING fts5(path UNINDEXED, body);
            CREATE TABLE IF NOT EXISTS symbols(path TEXT, name TEXT, kind TEXT, line INTEGER);
            CREATE INDEX IF NOT EXISTS symbol_name ON symbols(name);
            CREATE INDEX IF NOT EXISTS symbol_path ON symbols(path);
            CREATE TABLE IF NOT EXISTS edges(path TEXT, target TEXT, lang TEXT, line INTEGER, resolved TEXT);
            CREATE INDEX IF NOT EXISTS edge_path ON edges(path);
            CREATE INDEX IF NOT EXISTS edge_resolved ON edges(resolved);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);''')
            db.execute("INSERT OR REPLACE INTO meta VALUES('parser_version',?)", (str(PARSER_VERSION),))
        self.lock = threading.Lock()           # serializes writers (query thread, watcher, poller)
        self.pending, self.pending_lock = set(), threading.Lock()
        self.full, self.reason = True, 'service start'
        self.mode, self.watcher, self.poller, self.stopping = 'manual', None, None, threading.Event()
        self.last_reconcile = None; self.last_event = None

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        try:
            with db: yield db
        finally: db.close()

    # --- change intake ----------------------------------------------------------------------------------------
    def start(self, watch=True):
        """Start change notification: inotify where available, otherwise periodic reconciliation (poll mode)."""
        if self.watcher or self.poller: return self.mode
        if watch:
            try:
                self.watcher = Inotify(self._on_paths, lambda: self.invalidate('watcher queue overflow'))
                self.mode = 'watch'; self.full, self.reason = True, 'watcher started'
                return self.mode
            except OSError as e: self.reason = f'no filesystem watcher ({e.strerror or e}); polling'
        self._start_poller(); return self.mode
    def _start_poller(self):
        self.mode = 'poll'
        def loop():
            while not self.stopping.wait(self.poll_interval):
                self.invalidate('periodic reconciliation (poll mode)')
                try: self.sync()
                except (OSError, ValueError, sqlite3.Error): pass
        self.poller = threading.Thread(target=loop, name='index-poll', daemon=True); self.poller.start()
    def _on_paths(self, paths):
        git = {p for p in paths if p == '.git' or p.startswith('.git/')}
        if '.git/HEAD' in git: self.invalidate('git checkout (HEAD changed)')
        self.notify(paths-git)
        # Debounced background apply so the index stays fresh even without queries.
        def later(stamp=self.last_event):
            time.sleep(DEBOUNCE)
            if stamp == self.last_event and not self.stopping.is_set():
                try: self.sync()
                except (OSError, ValueError, sqlite3.Error): pass
        threading.Thread(target=later, daemon=True).start()
    def notify(self, paths):
        """Queue workspace-relative (or absolute, inside the root) paths that changed: watcher, IDE events, agent edits."""
        rels = set()
        for p in paths:
            p = Path(p)
            if p.drive or p.root:   # also Windows rooted/drive-relative paths, which are not is_absolute()
                if not p.is_absolute(): continue
                try: p = p.relative_to(self.root)
                except ValueError: continue
            rel = p.as_posix()
            if rel not in ('', '.') and not rel.startswith('../'): rels.add(rel)
        with self.pending_lock: self.pending |= rels; self.last_event = time.monotonic()
    def invalidate(self, reason):
        self.full, self.reason = True, reason
    def close(self):
        self.stopping.set()
        if self.watcher: self.watcher.close(); self.watcher = None
        if self.poller: self.poller.join(5); self.poller = None

    # --- eligibility and walking ------------------------------------------------------------------------------
    def _allowed(self, rel):
        try: self.guard(rel); return True
        except ValueError: return False
    def _dir_ok(self, name, rel):
        return not name.startswith('.') and name not in SKIP and not self.ignore.match(rel, True) and self._allowed(rel)
    def _file_ok(self, name, rel):
        return not name.startswith('.') and os.path.splitext(name)[1].lower() in EXTENSIONS and not self.ignore.match(rel, False) and self._allowed(rel)
    def eligible(self, rel, is_dir):
        parts = rel.split('/')
        if any(p.startswith('.') or p in SKIP for p in parts[:-1]) or self.ignore.ignored(rel, is_dir) or not self._allowed(rel): return False
        return (not parts[-1].startswith('.') and parts[-1] not in SKIP) if is_dir else self._file_ok(parts[-1], rel)
    def _walk(self, top, max_files):
        """Eligible files under top as {rel: stat}; watches each directory before listing it (no lost-event window)."""
        out, stack = {}, [top]
        while stack:
            rel_dir = stack.pop(); d = self.root/rel_dir if rel_dir else self.root
            if self.watcher:
                try:
                    self.watcher.add(d, rel_dir)
                    if not rel_dir and (d/'.git').is_dir() and not (d/'.git').is_symlink():
                        try: self.watcher.add(d/'.git', '.git')  # .git/HEAD rewritten = checkout -> full reconciliation
                        except (PermissionError, FileNotFoundError): pass
                except (PermissionError, FileNotFoundError): continue  # unreadable or gone: not indexed; re-walked on chmod/create
                except OSError as err:
                    self.watcher.close(); self.watcher = None; self.reason = f'watch limit or error ({err.strerror or err}); switched to polling'; self._start_poller()
            self.ignore.load_dir(rel_dir)
            try: entries = list(os.scandir(d))
            except (FileNotFoundError, NotADirectoryError, PermissionError): continue
            for e in entries:
                rel = f'{rel_dir}/{e.name}' if rel_dir else e.name
                if e.is_symlink(): continue
                if e.is_dir(follow_symlinks=False):
                    if self._dir_ok(e.name, rel): stack.append(rel)
                elif e.is_file(follow_symlinks=False) and self._file_ok(e.name, rel):
                    out[rel] = e.stat(follow_symlinks=False)
                    if len(out) > max_files: raise ValueError('index file limit exceeded; previous snapshot retained')
        return out

    # --- applying changes ---------------------------------------------------------------------------------------
    def sync(self, max_files=50_000, max_bytes=512_000_000):
        """Bring the index up to date with queued changes (or a required full reconciliation); returns freshness."""
        with self.lock:
            applied = None
            if self.full: applied = self._reconcile(max_files, max_bytes)
            else:
                with self.pending_lock: paths, self.pending = self.pending, set()
                if paths:
                    try: applied = self._apply(paths, max_files)
                    except BaseException:
                        with self.pending_lock: self.pending |= paths  # retried by the next sync; nothing was committed
                        raise
            return self.freshness() | ({'applied': applied} if applied else {})

    def refresh(self, max_files=10000, max_bytes=64_000_000):
        """Explicit full reconciliation (v0.2 API). Returns scanned/changed/reused/deleted/skipped."""
        with self.lock: return self._reconcile(max_files, max_bytes)

    def _reconcile(self, max_files, max_bytes):
        with self.pending_lock: self.pending.clear()   # the walk below observes everything queued so far
        found = self._walk('', max_files)
        if sum(st.st_size for st in found.values() if st.st_size <= MAX_FILE) > max_bytes: raise ValueError('index byte limit exceeded; previous snapshot retained')
        stats = dict(scanned=0, changed=0, reused=0, deleted=0, skipped=0); now = time.time_ns()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = {p: (h, s, m, t) for p, h, s, m, t in db.execute('SELECT path,hash,size,mtime_ns,indexed_ns FROM files')}
            created, changed, gone = [], [], [p for p in old if p not in found]
            for rel in gone: self._delete(db, rel); stats['deleted'] += 1
            for rel, st in sorted(found.items()):
                row = old.get(rel)
                if row and row[1] == st.st_size and row[2] == st.st_mtime_ns and row[3]-st.st_mtime_ns > RACY_NS: stats['scanned'] += 1; stats['reused'] += 1; continue
                r = self._index(db, rel, row[0] if row else None, now)
                stats[r] += 1; stats['scanned'] += r != 'skipped'
                if r == 'changed': changed.append(rel); created += [rel] if not row else []
            self._link(db, changed, created, gone); self._bump(db, 'reconcile')
        self.full = False; self.last_reconcile = time.time()
        return stats

    def _apply(self, paths, max_files):
        stats = dict(changed=0, reused=0, deleted=0, skipped=0); now = time.time_ns()
        if any(p == '.gitignore' or p.endswith('/.gitignore') for p in paths):
            self.invalidate('ignore rules changed'); return self._reconcile(max_files, 512_000_000)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            created, changed, gone = [], [], []
            for rel in sorted(paths):
                p = self.root/rel
                is_dir = p.is_dir() and not p.is_symlink()
                if is_dir and self.eligible(rel, True):
                    targets = self._walk(rel, max_files)      # new or moved-in directory: index its subtree, watch it
                    known = {r for (r,) in db.execute("SELECT path FROM files WHERE path LIKE ? ESCAPE '\\'", (_like(rel)+'/%',))}
                    for r in known-set(targets): self._delete(db, r); gone.append(r); stats['deleted'] += 1
                else:
                    targets = {rel: None} if p.is_file() and not p.is_symlink() and self.eligible(rel, False) else {}
                if not targets:
                    # Deleted, renamed away, now ignored/denied, or a directory that is no longer eligible.
                    for (r,) in db.execute("SELECT path FROM files WHERE path=? OR path LIKE ? ESCAPE '\\'", (rel, _like(rel)+'/%')).fetchall():
                        self._delete(db, r); gone.append(r); stats['deleted'] += 1
                    continue
                for r in targets:
                    row = db.execute('SELECT hash FROM files WHERE path=?', (r,)).fetchone()
                    res = self._index(db, r, row[0] if row else None, now); stats[res] += 1
                    if res == 'changed': changed.append(r); created += [r] if not row else []
            self._link(db, changed, created, gone); self._bump(db, 'events')
        return stats

    def _bump(self, db, kind):
        db.execute("INSERT INTO meta VALUES('generation','1') ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1")
        db.execute("INSERT OR REPLACE INTO meta VALUES('ignore_fingerprint',?)", (self.ignore.fingerprint(),))

    def _delete(self, db, rel):
        # FTS rows are addressed by rowid (files.doc): the path column is UNINDEXED, so a path filter would scan the table.
        db.execute('DELETE FROM code WHERE rowid IN (SELECT doc FROM files WHERE path=?)', (rel,))
        for table in ('files', 'symbols', 'edges'): db.execute(f'DELETE FROM {table} WHERE path=?', (rel,))

    def _index(self, db, rel, old_hash, now):
        """Index one file. Returns 'changed', 'reused' (same content, stat refreshed) or 'skipped' (too large/not UTF-8)."""
        p = self.root/rel
        try:
            st = p.stat()
            with p.open('rb') as f: raw = f.read(MAX_FILE+1)
        except OSError: self._delete(db, rel); return 'skipped'
        digest = hashlib.sha256(raw).hexdigest()
        try:
            if len(raw) > MAX_FILE: raise UnicodeError
            text = raw.decode('utf-8')
        except UnicodeError: self._delete(db, rel); return 'skipped'
        if digest == old_hash:
            db.execute('UPDATE files SET size=?,mtime_ns=?,indexed_ns=? WHERE path=?', (st.st_size, st.st_mtime_ns, now, rel)); return 'reused'
        self._delete(db, rel)
        doc = db.execute('INSERT INTO code VALUES (?,?)', (rel, text)).lastrowid
        db.execute('INSERT INTO files VALUES(?,?,?,?,?,?)', (rel, digest, st.st_size, st.st_mtime_ns, now, doc))
        symbols, edges = _parse(rel, text)
        db.executemany('INSERT INTO symbols VALUES (?,?,?,?)', symbols)
        db.executemany('INSERT INTO edges VALUES (?,?,?,?,NULL)', [(rel, t, lang, line) for t, lang, line in edges])  # resolved per batch
        return 'changed'

    def _resolve(self, db, rel, target, lang):
        """Workspace file a dependency record points to, judged against the index itself (None = external/unknown)."""
        for c in _candidates(rel, target, lang):
            if db.execute('SELECT 1 FROM files WHERE path=?', (c,)).fetchone(): return c
        return None

    def _link(self, db, changed, created, gone):
        """Resolve dependency records once per batch (all files of the batch are visible), and re-resolve records of other
        files that pointed at deleted files or may now point at created ones."""
        for r in gone: db.execute('UPDATE edges SET resolved=NULL WHERE resolved=?', (r,))
        mine = set(changed)
        for rel in changed:
            for rowid, target, lang in db.execute('SELECT rowid,target,lang FROM edges WHERE path=?', (rel,)).fetchall():
                db.execute('UPDATE edges SET resolved=? WHERE rowid=?', (self._resolve(db, rel, target, lang), rowid))
        if not created: return
        if len(created) <= 50:
            stems = {s for r in created for s in (Path(r).stem, Path(r).parent.name) if s}
            rows = {x for stem in stems for x in db.execute("SELECT rowid,path,target,lang FROM edges WHERE resolved IS NULL AND target LIKE ? ESCAPE '\\'", ('%'+_like(stem)+'%',))}
        else: rows = db.execute('SELECT rowid,path,target,lang FROM edges WHERE resolved IS NULL').fetchall()
        new = set(created)
        for rowid, path, target, lang in rows:
            if path in mine: continue
            # Unresolved before this batch: no earlier candidate existed, so the first created candidate is the resolution.
            hit = next((c for c in _candidates(path, target, lang) if c in new), None)
            if hit: db.execute('UPDATE edges SET resolved=? WHERE rowid=?', (hit, rowid))

    # --- queries ------------------------------------------------------------------------------------------------
    def freshness(self):
        with self.connect() as db: gen = db.execute("SELECT value FROM meta WHERE key='generation'").fetchone()
        with self.pending_lock: pending = len(self.pending)
        return {'generation': int(gen[0]) if gen else 0, 'mode': self.mode, 'pending_paths': pending, 'reconcile_required': self.full,
                'last_reconcile_age_s': round(time.time()-self.last_reconcile, 1) if self.last_reconcile else None, 'note': self.reason}

    def search(self, query, limit=20):
        # Treat input as words, not raw FTS query syntax.
        tokens = re.findall(r'\w+', query)[:16]
        if not tokens: return []
        expression = ' OR '.join('"'+t+'"' for t in tokens)
        with self.connect() as db:
            rows = db.execute("SELECT path,snippet(code,1,'[',']','…',24) FROM code WHERE code MATCH ? ORDER BY bm25(code),path LIMIT ?", (expression, limit)).fetchall()
        return [{'path': p, 'snippet': s} for p, s in rows]

    def symbols(self, name, limit=30):
        with self.connect() as db:
            return [dict(path=p, name=n, kind=k, line=l) for p, n, k, l in db.execute('SELECT path,name,kind,line FROM symbols WHERE name=? ORDER BY path,line LIMIT ?', (name, limit))]

    def file_symbols(self, rel):
        with self.connect() as db:
            return [dict(name=n, kind=k, line=l) for n, k, l in db.execute('SELECT name,kind,line FROM symbols WHERE path=? ORDER BY line', (rel,))]

    def dependencies(self, rel):
        with self.connect() as db:
            imports = [dict(target=t, line=l, resolved=r) for t, l, r in db.execute('SELECT target,line,resolved FROM edges WHERE path=? ORDER BY line', (rel,))]
            importers = [dict(path=p, line=l) for p, l in db.execute('SELECT path,line FROM edges WHERE resolved=? ORDER BY path,line', (rel,))]
        return {'path': rel, 'imports': imports, 'imported_by': importers}

def _like(s): return s.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')

def _parse(rel, text):
    """-> (symbol rows, [(target, lang, line)]). Python: AST (nothing on a syntax error); JS/TS: Tree-sitter, which
    recovers from syntax errors, so the parts outside an error are still indexed."""
    ext = os.path.splitext(rel)[1].lower(); symbols, edges = [], []
    if ext == '.py':
        try: tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError): return [], []
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): symbols.append((rel, n.name, type(n).__name__, n.lineno))
            elif isinstance(n, ast.Import): edges += [(a.name, 'py', n.lineno) for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                mod = '.'*n.level+(n.module or '')
                edges.append((mod, 'py', n.lineno))
                if not n.module: edges += [('.'*n.level+a.name, 'py', n.lineno) for a in n.names if a.name != '*']
    elif ext in JS:
        symbols, edges = _parse_js(rel, ext, text)
    return symbols, edges

def _parse_js(rel, ext, text):
    root = tree_sitter.Parser(TS_LANG.get(ext, JS_LANG)).parse(text.encode()).root_node
    symbols, edges, stack = [], [], [root]
    def string_arg(node):
        s = node.named_children[0] if node and node.named_children else None
        return s.text.decode()[1:-1] if s is not None and s.type == 'string' else None
    while stack:
        n = stack.pop(); stack.extend(reversed(n.named_children)); kind = JS_DECL.get(n.type)
        if kind:
            name = n.child_by_field_name('name')
            if name is not None: symbols.append((rel, name.text.decode(), 'js:'+kind, name.start_point.row+1))
        elif n.type == 'variable_declarator' and n.parent.type in ('lexical_declaration', 'variable_declaration') and n.parent.parent is not None and n.parent.parent.type in ('program', 'export_statement'):
            name = n.child_by_field_name('name')  # module-level const/let/var only; destructuring patterns are skipped
            if name is not None and name.type == 'identifier': symbols.append((rel, name.text.decode(), 'js:'+n.parent.children[0].type, name.start_point.row+1))
        elif n.type in ('import_statement', 'export_statement'):
            src = n.child_by_field_name('source')
            if src is not None: edges.append((src.text.decode()[1:-1], 'js', src.start_point.row+1))
        elif n.type == 'call_expression':
            fn = n.child_by_field_name('function')
            target = string_arg(n.child_by_field_name('arguments')) if fn is not None and fn.text in (b'import', b'require') else None
            if target: edges.append((target, 'js', n.start_point.row+1))
    return symbols, edges

def _candidates(rel, target, lang):
    here = Path(rel).parent
    if lang == 'py':
        # shortcut: absolute imports resolve from the workspace root only (no src/ layouts or sys.path configuration).
        level = len(target)-len(target.lstrip('.')); parts = [x for x in target[level:].split('.') if x]
        base = here if level else Path('')
        for _ in range(max(level-1, 0)): base = base.parent
        p = base.joinpath(*parts)
        if parts: yield p.as_posix()+'.py'
        yield (p/'__init__.py').as_posix()
    elif target.startswith(('./', '../')):
        p = posixpath.normpath((here/target).as_posix())  # index paths are POSIX on every OS
        if p.startswith('..'): return
        yield p
        yield from (p+e for e in JS_EXT)
        yield from (f'{p}/index{e}' for e in JS_EXT)
