import sqlite3, json, time, os
from pathlib import Path

class State:
    def __init__(self, path):
        path=Path(path).expanduser(); path.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(path,os.O_CREAT|os.O_RDWR,0o600); os.close(fd)
        self.db=sqlite3.connect(path)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA busy_timeout=5000')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, status TEXT, data TEXT, updated REAL);
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, run_id TEXT, kind TEXT, data TEXT, ts REAL);''')
    def create(self,rid,data):
        with self.db: self.db.execute('INSERT INTO runs VALUES(?,?,?,?)',(rid,'ready',json.dumps(data),time.time()))
    def save(self,rid,status,data):
        with self.db: self.db.execute('UPDATE runs SET status=?,data=?,updated=? WHERE id=?',(status,json.dumps(data),time.time(),rid))
    def claim(self,rid):
        with self.db:
            cur=self.db.execute("UPDATE runs SET status='running',updated=? WHERE id=? AND status IN ('ready','paused')",(time.time(),rid))
            if cur.rowcount!=1: raise RuntimeError('Run is not at a resumable checkpoint; no automatic replay.')
    def load(self,rid):
        row=self.db.execute('SELECT status,data FROM runs WHERE id=?',(rid,)).fetchone()
        if row is None: raise ValueError('unknown run ID')
        return row[0],json.loads(row[1])
    def event(self,rid,kind,data):
        with self.db: self.db.execute('INSERT INTO events(run_id,kind,data,ts) VALUES(?,?,?,?)',(rid,kind,json.dumps(data),time.time()))
    def close(self): self.db.close()
