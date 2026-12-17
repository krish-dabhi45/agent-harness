import base64, hashlib, json, os, re, sqlite3, tempfile, time
from pathlib import Path

SCHEMA_VERSION=5
ARTIFACT_REF='ah-artifact:'
# Keys whose string values hold provider image payloads (Anthropic source.data, Responses image_url, Chat image_url.url).
IMAGE_KEYS=('data','image_url','url')
MAX_ARTIFACT=16*1024*1024   # capture limit per stored artifact
ARTIFACT_QUOTA=1<<30        # per state database (workspace); new artifacts are refused beyond it, never silently evicted

class ArtifactError(RuntimeError): pass
class StaleContext(RuntimeError): pass

# Ordered, append-only. v1 is the v0.2 layout; databases created by v0.2 have no schema_versions row and are treated as v1.
MIGRATIONS={
    1:'''CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, status TEXT, data TEXT, updated REAL);
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, run_id TEXT, kind TEXT, data TEXT, ts REAL);''',
    # Per-action journal: intent is committed with the 'executing' checkpoint, outcome with the next checkpoint.
    # status: INTENT, RESULT_COMMITTED, APPLIED, NOT_APPLIED, UNKNOWN. args are not stored (may be large/sensitive); digest only.
    2:'''CREATE TABLE IF NOT EXISTS actions(run_id TEXT, turn INTEGER, call_id TEXT, name TEXT, effect TEXT, args_digest TEXT,
            path TEXT, before TEXT, after TEXT, status TEXT, ok INTEGER, code TEXT, mutations TEXT, ts REAL, PRIMARY KEY(run_id,turn,call_id));''',
    # transcript: every provider-native item exactly once, append-only (code never updates or deletes it).
    # context: the active provider context per generation; rows reference transcript items, item is set only for a pruned variant.
    # artifacts: content-addressed files (full tool output, original images); run_artifacts scopes access to a run.
    3:'''CREATE TABLE IF NOT EXISTS transcript(run_id TEXT, seq INTEGER, kind TEXT, item TEXT, ts REAL, PRIMARY KEY(run_id,seq));
        CREATE TABLE IF NOT EXISTS context(run_id TEXT, gen INTEGER, pos INTEGER, seq INTEGER, item TEXT, PRIMARY KEY(run_id,gen,pos));
        CREATE TABLE IF NOT EXISTS artifacts(sha256 TEXT PRIMARY KEY, size INTEGER, mime TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS run_artifacts(run_id TEXT, sha256 TEXT, PRIMARY KEY(run_id,sha256));''',
    # Dependency provisioning state transitions per tool call (append-only; ADR-0008).
    4:'''CREATE TABLE IF NOT EXISTS provisioning(id INTEGER PRIMARY KEY, run_id TEXT, call_id TEXT, state TEXT, detail TEXT, ts REAL);
        CREATE INDEX IF NOT EXISTS provisioning_call ON provisioning(run_id,call_id);''',
    # Reference-app audits (ADR-0011): the explored transition graph. Hierarchies and screenshots live in the artifact store.
    # event status: untested, done, blocked (policy), failed, needs_model. steps are append-only.
    5:'''CREATE TABLE IF NOT EXISTS audits(id TEXT PRIMARY KEY, serial TEXT, package TEXT, config TEXT, status TEXT, stats TEXT, created REAL, updated REAL);
        CREATE TABLE IF NOT EXISTS audit_states(audit_id TEXT, state TEXT, screen TEXT, first_step INTEGER, elements TEXT, hierarchy TEXT, screenshot TEXT, PRIMARY KEY(audit_id,state));
        CREATE TABLE IF NOT EXISTS audit_events(audit_id TEXT, state TEXT, event TEXT, status TEXT, detail TEXT, PRIMARY KEY(audit_id,state,event));
        CREATE TABLE IF NOT EXISTS audit_steps(audit_id TEXT, step INTEGER, from_state TEXT, event TEXT, to_state TEXT, mode TEXT, ms REAL, effect TEXT, ts REAL, PRIMARY KEY(audit_id,step));''',
}

class ArtifactStore:
    """Durable content-addressed files: temp file -> fsync -> rename -> fsync dir, then DB row in the caller's transaction."""
    def __init__(self,db,root,quota=ARTIFACT_QUOTA):
        self.db,self.root,self.quota=db,Path(root),quota
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
    def path(self,sha): return self.root/sha[:2]/sha
    def put(self,raw,mime,run_id=None):
        """sha256, or None when the per-artifact capture limit or the quota refuses it (callers must say so)."""
        sha=hashlib.sha256(raw).hexdigest()
        known=self.db.execute('SELECT 1 FROM artifacts WHERE sha256=?',(sha,)).fetchone()
        if not known:
            if len(raw)>MAX_ARTIFACT: return None
            used=self.db.execute('SELECT coalesce(sum(size),0) FROM artifacts').fetchone()[0]
            if used+len(raw)>self.quota: return None
        p=self.path(sha)
        if not (p.is_file() and self._digest(p)==sha):
            p.parent.mkdir(mode=0o700,exist_ok=True)
            fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.tmp-')
            try:
                with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
                os.replace(tmp,p)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
            if os.name!='nt':  # directory fsync makes the rename durable; not available on Windows
                d=os.open(p.parent,os.O_RDONLY)
                try: os.fsync(d)
                finally: os.close(d)
        was=self.db.in_transaction
        self.db.execute('INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?)',(sha,len(raw),mime,time.time()))
        if run_id: self.db.execute('INSERT OR IGNORE INTO run_artifacts VALUES(?,?)',(run_id,sha))
        if not was: self.db.commit()
        return sha
    @staticmethod
    def _digest(p):
        h=hashlib.sha256()
        with open(p,'rb') as f:
            while b:=f.read(1<<20): h.update(b)
        return h.hexdigest()
    def get(self,sha):
        row=self.db.execute('SELECT mime FROM artifacts WHERE sha256=?',(sha,)).fetchone()
        if not row: raise ArtifactError(f'artifact {sha} is not recorded')
        try: raw=self.path(sha).read_bytes()
        except OSError: raise ArtifactError(f'artifact {sha} file is missing') from None
        if hashlib.sha256(raw).hexdigest()!=sha: raise ArtifactError(f'artifact {sha} failed its integrity check')
        return raw,row[0]
    def usage(self): return self.db.execute('SELECT count(*),coalesce(sum(size),0) FROM artifacts').fetchone()

class State:
    def __init__(self, path, artifacts=None, quota=ARTIFACT_QUOTA):
        path=Path(path).expanduser(); path.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(path,os.O_CREAT|os.O_RDWR,0o600); os.close(fd)
        self.db=sqlite3.connect(path)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA busy_timeout=5000')
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS schema_versions(version INTEGER PRIMARY KEY, applied REAL)')
            current=self.db.execute('SELECT max(version) FROM schema_versions').fetchone()[0]
            if current is None and self.db.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone(): current=1
            if (current or 0)>SCHEMA_VERSION: raise RuntimeError(f'state schema {current} is newer than supported {SCHEMA_VERSION}; refusing to downgrade')
        self.artifacts=ArtifactStore(self.db,artifacts or path.with_name(path.stem+'-artifacts'),quota)
        # Migration steps are idempotent, so a crash between a step and its version row is safe to rerun.
        for v in range(1,SCHEMA_VERSION+1):
            if v>(current or 0):
                self.db.executescript(MIGRATIONS[v])
                if v==3: self._migrate3()
                with self.db: self.db.execute('INSERT OR IGNORE INTO schema_versions VALUES(?,?)',(v,time.time()))
    def _migrate3(self):
        cols={r[1] for r in self.db.execute('PRAGMA table_info(actions)')}
        with self.db:
            for c in ('observation','artifact'):
                if c not in cols: self.db.execute(f'ALTER TABLE actions ADD COLUMN {c} TEXT')
            # v0.2/v2 runs kept the whole history inside runs.data: move it into transcript + context generation 0.
            for rid,raw in self.db.execute('SELECT id,data FROM runs').fetchall():
                data=json.loads(raw)
                if 'history' in data and 'ctx' not in data:
                    history=data.pop('history'); data['ctx']={'gen':0,'n':0,'seq':0}
                    self._sync(rid,data,history); self._put_data(rid,data)
    @property
    def version(self): return self.db.execute('SELECT max(version) FROM schema_versions').fetchone()[0]

    # --- provider-native items <-> stored JSON (images become artifact references) ---------------------
    def _dehydrate(self,obj,rid):
        if isinstance(obj,list): return [self._dehydrate(x,rid) for x in obj]
        if not isinstance(obj,dict): return obj
        out={}
        for k,v in obj.items():
            if k=='data' and obj.get('type')=='base64' and isinstance(v,str) and not v.startswith(ARTIFACT_REF):
                sha=self.artifacts.put(base64.b64decode(v),obj.get('media_type','application/octet-stream'),rid)
                out[k]=ARTIFACT_REF+sha if sha else v  # refused by quota: kept inline, never dropped
            elif k in ('image_url','url') and isinstance(v,str) and v.startswith('data:image/'):
                m=re.match(r'data:([\w/+.-]+);base64,(.*)',v,re.S)
                sha=self.artifacts.put(base64.b64decode(m.group(2)),m.group(1),rid) if m else None
                out[k]=f'{ARTIFACT_REF}{sha}:data-uri' if sha else v
            else: out[k]=self._dehydrate(v,rid)
        return out
    def _hydrate(self,obj):
        if isinstance(obj,list): return [self._hydrate(x) for x in obj]
        if not isinstance(obj,dict): return obj
        out={}
        for k,v in obj.items():
            if k in IMAGE_KEYS and isinstance(v,str) and v.startswith(ARTIFACT_REF):
                sha,_,form=v[len(ARTIFACT_REF):].partition(':')
                raw,mime=self.artifacts.get(sha)  # ArtifactError: the context cannot be rebuilt faithfully
                b64=base64.b64encode(raw).decode('ascii')
                out[k]=f'data:{mime};base64,{b64}' if form=='data-uri' else b64
            else: out[k]=self._hydrate(v)
        return out
    def _js(self,item,rid): return json.dumps(self._dehydrate(item,rid),ensure_ascii=False)

    # --- runs ---------------------------------------------------------------------------------------
    def _put_data(self,rid,data,status=None):
        stored={k:v for k,v in data.items() if k!='history'}
        if status is None: self.db.execute('UPDATE runs SET data=?,updated=? WHERE id=?',(json.dumps(stored),time.time(),rid))
        else: self.db.execute('UPDATE runs SET status=?,data=?,updated=? WHERE id=?',(status,json.dumps(stored),time.time(),rid))
    def _sync(self,rid,data,history):
        """Append history positions not yet persisted: one transcript row each + a reference in the active generation."""
        ctx=data['ctx']
        for pos in range(ctx['n'],len(history)):
            ctx['seq']+=1
            self.db.execute('INSERT INTO transcript VALUES(?,?,?,?,?)',(rid,ctx['seq'],'message',self._js(history[pos],rid),time.time()))
            self.db.execute('INSERT INTO context VALUES(?,?,?,?,NULL)',(rid,ctx['gen'],pos,ctx['seq']))
        ctx['n']=len(history)
    def create(self,rid,data):
        data=dict(data); history=data.pop('history',None)
        with self.db:
            self.db.execute('INSERT INTO runs VALUES(?,?,?,?)',(rid,'ready','{}',time.time()))
            if history is not None: data['ctx']={'gen':0,'n':0,'seq':0}; self._sync(rid,data,history)
            self._put_data(rid,data)
    def _save(self,rid,status,data):
        if 'history' in data:
            data.setdefault('ctx',{'gen':0,'n':0,'seq':0}); self._sync(rid,data,data['history'])
        self._put_data(rid,data,status)
    def save(self,rid,status,data):
        with self.db: self._save(rid,status,data)
    def claim(self,rid):
        with self.db:
            cur=self.db.execute("UPDATE runs SET status='running',updated=? WHERE id=? AND status IN ('ready','paused')",(time.time(),rid))
            if cur.rowcount!=1: raise RuntimeError('Run is not at a resumable checkpoint; no automatic replay.')
    def load(self,rid):
        row=self.db.execute('SELECT status,data FROM runs WHERE id=?',(rid,)).fetchone()
        if row is None: raise ValueError('unknown run ID')
        data=json.loads(row[1])
        if 'ctx' in data:
            rows=self.db.execute('''SELECT coalesce(c.item,t.item) FROM context c JOIN transcript t ON t.run_id=c.run_id AND t.seq=c.seq
                WHERE c.run_id=? AND c.gen=? ORDER BY c.pos''',(rid,data['ctx']['gen'])).fetchall()
            data['history']=[self._hydrate(json.loads(r[0])) for r in rows]
        return row[0],data
    def rewrite_context(self,rid,data,history,origins,status,kind='compaction_output'):
        """Atomically publish a new active-context generation (compare-and-swap on the generation).
        origins[i] = position in the current generation that item i derives from, or None for a new provider item."""
        base=data['ctx']['gen']; ctx0,history0=dict(data['ctx']),data['history']
        self.db.execute('BEGIN IMMEDIATE')
        try:
            stored=json.loads(self.db.execute('SELECT data FROM runs WHERE id=?',(rid,)).fetchone()[0])['ctx']['gen']
            if stored!=base: raise StaleContext(f'context generation changed ({base} -> {stored}); candidate discarded')
            cur={p:(s,it) for p,s,it in self.db.execute('SELECT pos,seq,item FROM context WHERE run_id=? AND gen=?',(rid,base))}
            orig=lambda seq:self.db.execute('SELECT item FROM transcript WHERE run_id=? AND seq=?',(rid,seq)).fetchone()[0]
            reuse={orig(s):s for s,it in cur.values() if it is None}
            gen=base+1; ctx=data['ctx']
            for pos,(item,o) in enumerate(zip(history,origins,strict=True)):
                js=self._js(item,rid)
                if o is not None:
                    seq=cur[o][0]; row=(seq,None if js==orig(seq) else js)
                elif js in reuse: row=(reuse[js],None)
                else:
                    ctx['seq']+=1; self.db.execute('INSERT INTO transcript VALUES(?,?,?,?,?)',(rid,ctx['seq'],kind,js,time.time())); row=(ctx['seq'],None)
                self.db.execute('INSERT INTO context VALUES(?,?,?,?,?)',(rid,gen,pos,*row))
            self.db.execute('DELETE FROM context WHERE run_id=? AND gen=?',(rid,base))
            ctx.update(gen=gen,n=len(history)); data['history']=history
            self._put_data(rid,data,status)
            self.db.commit()
        except BaseException:
            # ADR-0019 §7.1: the whole previous state, not only the generation (seq, n and the history were advanced before commit)
            self.db.rollback(); data['ctx'].clear(); data['ctx'].update(ctx0); data['history']=history0; raise
    def event(self,rid,kind,data):
        with self.db: self.db.execute('INSERT INTO events(run_id,kind,data,ts) VALUES(?,?,?,?)',(rid,kind,json.dumps(data),time.time()))

    # --- history access (read-only) --------------------------------------------------------------------
    def context_seqs(self,rid,gen):
        """position -> (transcript seq, pruned?) for the active generation."""
        return {p:(s,it is not None) for p,s,it in self.db.execute('SELECT pos,seq,item FROM context WHERE run_id=? AND gen=?',(rid,gen))}
    def transcript(self,rid,after=0,limit=50,query=None):
        q='SELECT seq,kind,item FROM transcript WHERE run_id=? AND seq>?'+(' AND instr(item,?)>0' if query else '')+' ORDER BY seq LIMIT ?'
        return self.db.execute(q,(rid,after,query,limit) if query else (rid,after,limit)).fetchall()
    def transcript_item(self,rid,seq):
        row=self.db.execute('SELECT kind,item FROM transcript WHERE run_id=? AND seq=?',(rid,seq)).fetchone()
        return row
    def run_has_artifact(self,rid,sha):
        return self.db.execute('SELECT 1 FROM run_artifacts WHERE run_id=? AND sha256=?',(rid,sha)).fetchone() is not None

    # --- action journal --------------------------------------------------------------------------------
    def record_intents(self,rid,turn,intents,data):
        """Atomically persist action intents and the 'executing' checkpoint before any effect."""
        with self.db:
            self.db.executemany('INSERT INTO actions(run_id,turn,call_id,name,effect,args_digest,path,before,after,status,ts) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                [(rid,turn,i['call_id'],i['name'],i['effect'],i['args_digest'],i.get('path'),i.get('before'),i.get('after'),'INTENT',time.time()) for i in intents])
            self._save(rid,'executing',data)
    def record_results(self,rid,turn,outcomes,status,data):
        """Atomically persist action outcomes and the following checkpoint.
        outcomes: (call_id, status, ok, code, mutations[, observation, artifact])."""
        with self.db:
            self.db.executemany('UPDATE actions SET status=?,ok=?,code=?,mutations=?,observation=?,artifact=?,ts=? WHERE run_id=? AND turn=? AND call_id=?',
                [(st,int(ok),code,json.dumps(m),json.dumps(rest[0]) if rest and rest[0] else None,rest[1] if len(rest)>1 else None,time.time(),rid,turn,cid)
                 for cid,st,ok,code,m,*rest in outcomes])
            self._save(rid,status,data)
    def actions(self,rid,status=None):
        cols=('turn','call_id','name','effect','args_digest','path','before','after','status','ok','code','mutations','observation','artifact')
        q='SELECT '+','.join(cols)+' FROM actions WHERE run_id=?'+(' AND status=?' if status else '')+' ORDER BY turn,rowid'
        rows=[dict(zip(cols,r)) for r in self.db.execute(q,(rid,status) if status else (rid,))]
        for r in rows:
            r['mutations']=json.loads(r['mutations']) if r['mutations'] else []
            r['observation']=json.loads(r['observation']) if r['observation'] else None
        return rows
    def provision(self,rid,cid,state,detail):
        """Durably record one provisioning transition before the step it announces runs."""
        with self.db: self.db.execute('INSERT INTO provisioning(run_id,call_id,state,detail,ts) VALUES(?,?,?,?,?)',(rid,cid,state,json.dumps(detail),time.time()))
    def provisioning(self,rid,cid=None):
        q='SELECT call_id,state,detail FROM provisioning WHERE run_id=?'+(' AND call_id=?' if cid else '')+' ORDER BY id'
        return [{'call_id':c,'state':s,**json.loads(d)} for c,s,d in self.db.execute(q,(rid,cid) if cid else (rid,))]
    def close(self): self.db.close()
