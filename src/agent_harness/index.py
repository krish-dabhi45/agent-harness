"""Persistent, content-hash incremental lexical and Python symbol index."""
import ast
from contextlib import contextmanager
import hashlib
import os
import re
import sqlite3
from pathlib import Path

EXTENSIONS = {'.py', '.js', '.jsx', '.ts', '.tsx', '.dart', '.go', '.rs', '.java', '.c', '.h', '.cpp', '.hpp', '.json', '.md', '.toml', '.yaml', '.yml', '.sql', '.html', '.css'}
SKIP = {'node_modules', 'vendor', 'dist', 'build', '__pycache__', 'coverage', 'target'}

class CodeIndex:
    def __init__(self, root, database, path_guard):
        self.root = Path(root).resolve()
        self.database = Path(database)
        self.guard = path_guard
        self.database.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.database, os.O_CREAT | os.O_RDWR, 0o600); os.close(fd)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, hash TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS code USING fts5(path UNINDEXED, body);
            CREATE TABLE IF NOT EXISTS symbols(path TEXT, name TEXT, kind TEXT, line INTEGER);
            CREATE INDEX IF NOT EXISTS symbol_name ON symbols(name);''')

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.database, timeout=10)
        try:
            with db: yield db
        finally: db.close()

    def refresh(self, max_files=10000, max_bytes=64_000_000):
        candidates = []
        def fail(error): raise error
        for base, dirs, names in os.walk(self.root, followlinks=False, onerror=fail):
            dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in SKIP and not (Path(base)/d).is_symlink())
            for name in sorted(names):
                p = Path(base)/name
                if name.startswith('.') or p.suffix.lower() not in EXTENSIONS or p.is_symlink(): continue
                rel = p.relative_to(self.root).as_posix()
                try: self.guard(rel)
                except ValueError: continue
                if not p.is_file(): continue
                candidates.append((rel,p))
                if len(candidates)>max_files: raise ValueError('index file limit exceeded; previous snapshot retained')
        stats = dict(scanned=0, changed=0, reused=0, deleted=0, skipped=0)
        seen = set(); total = 0
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = dict(db.execute('SELECT path,hash FROM files'))
            for rel,p in candidates:
                with p.open('rb') as f: raw = f.read(1_000_001)
                total += len(raw)
                if total > max_bytes: raise ValueError('index byte limit exceeded; previous snapshot retained')
                if len(raw)>1_000_000: stats['skipped']+=1; continue
                try: text=raw.decode('utf-8')
                except UnicodeError: stats['skipped']+=1; continue
                seen.add(rel); stats['scanned']+=1
                digest=hashlib.sha256(raw).hexdigest()
                if old.get(rel)==digest: stats['reused']+=1; continue
                db.execute('DELETE FROM code WHERE path=?',(rel,)); db.execute('DELETE FROM symbols WHERE path=?',(rel,))
                db.execute('INSERT INTO code VALUES (?,?)',(rel,text))
                db.execute('INSERT OR REPLACE INTO files VALUES (?,?)',(rel,digest))
                if p.suffix=='.py':
                    try: tree=ast.parse(text)
                    except (SyntaxError, ValueError, RecursionError): tree=None
                    if tree:
                        rows=[]
                        for n in ast.walk(tree):
                            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                                rows.append((rel,n.name,type(n).__name__,n.lineno))
                        db.executemany('INSERT INTO symbols VALUES (?,?,?,?)',rows)
                stats['changed']+=1
            for rel in old.keys()-seen:
                for table in ('files','code','symbols'): db.execute(f'DELETE FROM {table} WHERE path=?',(rel,))
                stats['deleted']+=1
        return stats

    def search(self, query, limit=20):
        # Treat input as words, not raw FTS query syntax.
        tokens=re.findall(r'\w+',query)[:16]
        if not tokens: return []
        expression=' OR '.join('"'+t+'"' for t in tokens)
        with self.connect() as db:
            rows=db.execute("SELECT path,snippet(code,1,'[',']','…',24) FROM code WHERE code MATCH ? ORDER BY bm25(code),path LIMIT ?",(expression,limit)).fetchall()
        return [{'path':p,'snippet':s} for p,s in rows]

    def symbols(self, name, limit=30):
        with self.connect() as db:
            return [dict(path=p,name=n,kind=k,line=l) for p,n,k,l in db.execute('SELECT path,name,kind,line FROM symbols WHERE name=? ORDER BY path,line LIMIT ?',(name,limit))]
