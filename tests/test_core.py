import asyncio
import hashlib
import json
import sys
from types import SimpleNamespace as NS
import httpx
import pytest
from agent_harness.types import Call
from agent_harness.types import Turn
from agent_harness.types import Result
from agent_harness.tools import Tools
from agent_harness.tools import schema
from agent_harness.tools import image_data
from agent_harness.execution import Executor
from agent_harness.execution import subprocess_run
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.providers import OpenAIProvider
from agent_harness.providers import AnthropicProvider
from agent_harness.providers import decode_call

def run(coro): return asyncio.run(coro)

class Scripted:
    name='fixture'; model='scripted'
    def __init__(self,turns): self.turns=iter(turns)
    def start(self,task,images): return [{'role':'user','content':task}]
    async def turn(self,h,specs,emit):
        t=next(self.turns); h.append({'role':'assistant','content':t.text,'calls':[c.id for c in t.calls]}); return t
    def add_results(self,h,c,r): h.extend({'tool':a.id,'ok':b.ok,'text':b.text} for a,b in zip(c,r,strict=True))
    async def close(self): pass

def test_real_edit_and_verify(tmp_path):
    async def case():
        root=tmp_path/'repo'; root.mkdir(); (root/'calc.py').write_text('def add(a,b): return a-b\n')
        h=hashlib.sha256((root/'calc.py').read_bytes()).hexdigest()
        # independent test lives outside the editable workspace
        verify=tmp_path/'verify.py'; verify.write_text('import sys;sys.path.insert(0,sys.argv[1]);from calc import add;assert add(2,3)==5')
        p=Scripted([Turn(text='done prematurely'),Turn([Call('1','read_file',{'path':'calc.py'})]),Turn([Call('2','write_file',{'path':'calc.py','content':'def add(a,b): return a+b\n','expected_sha256':h})]),Turn(text='fixed')])
        s=State(tmp_path/'state.db'); t=Tools(root,Executor(root,'trusted-local'))
        try:
            k=Kernel(p,t,s); rid=k.create('fix addition',verify=[sys.executable,str(verify),str(root)])
            status,data=await k.run(rid)
            assert status=='checks_passed'; assert data['turns']==4; assert data['calls']==2
            assert any('verification failed' in str(x) for x in data['history']); assert s.load(rid)[0]=='checks_passed'
            with pytest.raises(RuntimeError): await k.run(rid)
        finally: await t.close();s.close()
    run(case())

def test_path_validation_and_conflict(tmp_path):
    async def case():
        t=Tools(tmp_path); (tmp_path/'x').write_text('a'); (tmp_path/'link').symlink_to('/etc/passwd')
        try:
            for path in ['../outside','/etc/passwd','link','.env','.git/config']:
                assert not (await t.invoke(Call('1','read_file',{'path':path}))).ok
            assert not (await t.invoke(Call('2','write_file',{'path':'x','content':'b','expected_sha256':'absent'}))).ok
            assert (tmp_path/'x').read_text()=='a'
            assert not (await t.invoke(Call('3','read_file',{'path':'x','start':0}))).ok
            assert not (await t.invoke(Call('4','run_command',{'argv':['echo','hi']}))).ok
            assert not (await t.invoke(decode_call('5','read_file','{'))).ok
        finally: await t.close()
    run(case())

def test_parallel_reads_and_write_barrier(tmp_path):
    async def case():
        t=Tools(tmp_path); active=0; peak=0; order=[]; gate=asyncio.Event()
        async def read():
            nonlocal active,peak
            active+=1;peak=max(peak,active)
            if active==2: gate.set()
            await asyncio.wait_for(gate.wait(),1); await asyncio.sleep(.01); active-=1;order.append('read');return Result(True,'r')
        async def write():
            assert active==0 and len(order)==2;order.append('write');return Result(True,'w')
        t.register('r','r',schema({},[]),read,True);t.register('w','w',schema({},[]),write)
        try:
            results=await t.batch([Call('1','r',{}),Call('2','r',{}),Call('3','w',{})],lambda *_:None)
            assert peak==2 and order==['read','read','write'];assert [x.text for x in results]==['r','r','w']
        finally: await t.close()
    run(case())

def test_unverified_and_budget(tmp_path):
    async def case():
        s=State(tmp_path/'state.db');t=Tools(tmp_path)
        try:
            k=Kernel(Scripted([Turn(text='done')]),t,s); assert (await k.run(k.create('task')))[0]=='unverified'
            p=Scripted([Turn([Call('1','write_file',{'path':'no','content':'x','expected_sha256':'absent'})])]);k=Kernel(p,t,s,max_calls=0)
            assert (await k.run(k.create('task')))[0]=='budget_exhausted';assert not (tmp_path/'no').exists()
            p=Scripted([Turn([Call('1','write_file',{'path':'no','content':'x','expected_sha256':'absent'})],complete=False)]);k=Kernel(p,t,s)
            assert (await k.run(k.create('task')))[0]=='incomplete';assert not (tmp_path/'no').exists()
        finally: await t.close();s.close()
    run(case())

def test_timeout_output_and_missing(tmp_path):
    async def case():
        r=await subprocess_run([sys.executable,'-c','import time;time.sleep(4)'],tmp_path,.1); assert not r.ok and 'timed out' in r.text
        r=await subprocess_run([sys.executable,'-c','print("a"*100000)'],tmp_path,3,limit=100);assert r.ok and 'truncated' in r.text and len(r.text)<200
        r=await Executor(tmp_path,'trusted-local').run(['nonexistent-agent-executable-xyz']); assert not r.ok and 'missing' in r.text
    run(case())

def test_search_mock_http(tmp_path):
    async def case():
        def handler(req):
            assert req.url.host=='api.search.brave.com'; assert req.headers['X-Subscription-Token']=='test'; assert req.url.params['q']=='python asyncio'
            return httpx.Response(200,json={'web':{'results':[{'title':'Docs','url':'https://docs.python.org','description':'test result'}]}})
        t=Tools(tmp_path,search_key='test',client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        try:
            r=await t.invoke(Call('1','web_search',{'query':'python asyncio'}));assert r.ok and json.loads(r.text)['untrusted_external_results'][0]['title']=='Docs'
        finally: await t.close()
    run(case())

class Dump:
    def __init__(self,value): self.value=value
    def model_dump(self,**kw): return self.value
class FakeStream:
    def __init__(self,events,final):self.events=events;self.final=final
    async def __aenter__(self):return self
    async def __aexit__(self,*args): pass
    async def __aiter__(self):
        for e in self.events:yield e
    async def get_final_response(self):return self.final
    async def get_final_message(self):return self.final

def test_openai_protocol_and_image():
    async def case():
        response=NS(output=[Dump({'type':'reasoning','id':'r','summary':[],'encrypted_content':'opaque'}),Dump({'type':'function_call','name':'read_image','call_id':'c','arguments':'{"path":"x.png"}'})],output_text='',status='completed',usage=Dump({'input_tokens':7}))
        seen={}
        def stream(**kw):seen.update(kw);return FakeStream([NS(type='response.output_text.delta',delta='hi')],response)
        p=OpenAIProvider('test',NS(responses=NS(stream=stream))); h=p.start('task',[]);events=[];t=await p.turn(h,[],lambda *a:events.append(a));assert t.calls[0].id=='c' and h[1]['encrypted_content']=='opaque';assert seen['store'] is False
        p.add_results(h,t.calls,[Result(True,'image',{'mime':'image/png','data':'abc'})]);assert h[-2]['call_id']=='c' and h[-1]['content'][1]['type']=='input_image';assert events==[('text','hi')]
    run(case())

def test_anthropic_protocol():
    async def case():
        response=NS(content=[Dump({'type':'thinking','thinking':'opaque','signature':'sig'}),Dump({'type':'tool_use','id':'a','name':'read_file','input':{'path':'x'}})],usage=Dump({'input_tokens':1}),stop_reason='tool_use')
        p=AnthropicProvider('test',NS(messages=NS(stream=lambda **kw:FakeStream([],response))));h=p.start('task',[]);t=await p.turn(h,[],lambda *_:None);assert h[-1]['content'][0]['signature']=='sig'
        p.add_results(h,t.calls,[Result(False,'not found')]);assert h[-1]['content'][0]['is_error'] and h[-1]['content'][0]['tool_use_id']=='a'
    run(case())

def test_image_bytes(tmp_path):
    import base64
    raw=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/2xkAAAAASUVORK5CYII=')
    p=tmp_path/'x';p.write_bytes(raw);assert base64.b64decode(image_data(p)['data'])==raw
    p.write_bytes(b'not image')
    with pytest.raises(ValueError):image_data(p)

def test_state_claim_and_refusal(tmp_path):
    s=State(tmp_path/'state.db');s.create('x',{});s.claim('x')
    with pytest.raises(RuntimeError):s.claim('x')
    s.close()

def test_pause_resume_safe(tmp_path):
    async def case():
        s=State(tmp_path/'state.db');t=Tools(tmp_path)
        p=Scripted([Turn([Call('1','write_file',{'path':'a','content':'new','expected_sha256':'absent'})]),Turn(text='finished')]); k=Kernel(p,t,s)
        try:
            rid=k.create('task'); status,data=await k.run(rid,pause_after_turns=1); assert status=='paused' and data['calls']==1 and (tmp_path/'a').read_text()=='new'
            assert (await k.run(rid))[0]=='unverified'; assert s.load(rid)[1]['calls']==1
        finally: await t.close();s.close()
    run(case())

def test_every_module_imports_without_posix_only_modules():
    """ADR-0016 M0: Windows has no fcntl/termios/pty/tty/resource/pwd/grp; every package module must still import."""
    import subprocess
    code = ("import sys, pkgutil, importlib\n"
            "for m in ('fcntl','termios','pty','tty','resource','pwd','grp'): sys.modules[m] = None\n"
            "import agent_harness\n"
            "bad = []\n"
            "for mi in pkgutil.iter_modules(agent_harness.__path__):\n"
            "    try: importlib.import_module('agent_harness.'+mi.name)\n"
            "    except Exception as e: bad.append((mi.name, repr(e)[:200]))\n"
            "print(bad)")
    r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and r.stdout.strip() == '[]', r.stdout + r.stderr


# ═══ test_compaction.py ═══
# Compaction foundation acceptance tests. Real files, SQLite, artifacts and SDK parsing; providers are MOCK HTTP servers
# (real openai/anthropic SDKs over httpx.MockTransport) or the scripted MOCK fixture model. No live provider calls.
import base64
import sqlite3
from openai import AsyncOpenAI
from anthropic import AsyncAnthropic
from agent_harness import state as state_mod
from agent_harness.providers import SYSTEM
from agent_harness.providers import FixtureProvider
from agent_harness.state import ArtifactError
from agent_harness.state import StaleContext

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/2xkAAAAASUVORK5CYII=')

def fixture(tmp_path,turns,name='f.json'):
    f=tmp_path/name; f.write_text(json.dumps(turns)); return FixtureProvider(str(f))
def call(cid,name,**args): return {'calls':[{'id':cid,'name':name,'arguments':args}]}
def rows(s,sql,*a): return s.db.execute(sql,a).fetchall()

# --- lossless transcript, repeated compaction, no duplication --------------------------------------------------------

def test_repeated_compaction_is_lossless_and_never_duplicates_history(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir()
        for i in range(40): (ws/f'f{i}.txt').write_text(''.join(f'UNIQ-{i}-{n} '+'x'*40+'\n' for n in range(120)))
        p=fixture(tmp_path,[call(f'c{i}','read_file',path=f'f{i}.txt',end=120) for i in range(40)]+[{'text':'done'}])
        s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        try:
            k=Kernel(p,t,s,max_turns=50,context={'window':12000,'max_output':None,'source':'test'})
            rid=k.create('read every file'); status,data=await k.run(rid)
            assert status=='unverified' and len(data['compactions'])>=15
            assert rows(s,'SELECT count(*) FROM transcript WHERE run_id=?',rid)[0][0]==82  # task + 40 calls + 40 results + final
            raw=json.loads(rows(s,'SELECT data FROM runs WHERE id=?',rid)[0][0]); assert 'history' not in raw  # not re-stored per request
            assert rows(s,'SELECT count(DISTINCT gen) FROM context WHERE run_id=?',rid)[0][0]==1
            for i in range(40):  # every original output is intact in the transcript
                assert any(f'UNIQ-{i}-119 ' in r[0] for r in rows(s,"SELECT item FROM transcript WHERE run_id=? AND item LIKE '%\"role\": \"tool\"%'",rid))
            assert data['history'][0]=={'role':'user','content':'read every file'}  # protected task unchanged in context
            pruned=[h for h in data['history'] if h.get('role')=='tool' and h['text'].startswith('[pruned: repeat the call')]
            assert pruned and 'history_get' not in pruned[0]['text']  # ADR-0019: no history hint; the original stays recoverable
            seq=next(e['seq'] for e in json.loads((await t.invoke(Call('l0','history_list',{'limit':200}))).text)['entries'] if e['context']=='pruned' and e['kind']!='task')
            got=json.loads((await t.invoke(Call('h','history_get',{'seq':seq}))).text)
            assert got['text']==rows(s,'SELECT item FROM transcript WHERE run_id=? AND seq=?',rid,seq)[0][0] and 'UNIQ-' in got['text']
            listed=json.loads((await t.invoke(Call('l','history_list',{'limit':200}))).text)['entries']
            assert {e['context'] for e in listed}=={'active','pruned'} and len(listed)==82
        finally: await t.close(); s.close()
    run(case())

# --- full output persisted before preview; Unicode-safe pagination --------------------------------------------------

def test_large_output_artifact_and_unicode_pagination(tmp_path):
    big=''.join(f'{i:05d} naïve 日本語 🚀 Ω\n' for i in range(9000))
    async def case():
        ws=tmp_path/'ws'; ws.mkdir(); s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        async def emit_big(): return Result(True,big)
        t.register('emit_big','big output',schema({},[]),emit_big,True)
        try:
            k=Kernel(fixture(tmp_path,[call('c1','emit_big'),{'text':'done'}]),t,s); rid=k.create('t'); await k.run(rid)
            [a]=s.actions(rid); sha=a['artifact']; assert sha==hashlib.sha256(big.encode()).hexdigest()
            assert s.artifacts.get(sha)[0]==big.encode()
            item=rows(s,'SELECT item FROM transcript WHERE run_id=? AND seq=3',rid)[0][0]
            assert f'history_read(artifact=\\"{sha}\\"' in item and len(item)<40_000  # model got a preview, not 200 KB
            pages,off=[],0
            while True:
                pg=json.loads((await t.invoke(Call('r','history_read',{'artifact':sha,'offset':off}))).text)
                pages.append(pg['text']); off+=len(pg['text'])
                assert pg['next_offset']==(off if off<pg['total_chars'] else None) and pg['remaining_chars']==pg['total_chars']-off
                if pg['next_offset'] is None: break
            assert len(pages)>5 and ''.join(pages)==big  # pages never split a code point
        finally: await t.close(); s.close()
    run(case())

def test_secret_canary_is_redacted_before_persistence(tmp_path):
    canary='sk-proj-'+'C4NARYsecret'*3
    async def case():
        ws=tmp_path/'ws'; ws.mkdir(); s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        async def small(): return Result(True,f'token: {canary}')
        async def large(): return Result(True,('filler line\n'*4000)+f'OPENAI_API_KEY={canary}\n'+'tail\n'*10)
        t.register('small','s',schema({},[]),small,True); t.register('large','l',schema({},[]),large,True)
        try:
            k=Kernel(fixture(tmp_path,[call('a','small'),call('b','large'),{'text':'done'}]),t,s); rid=k.create('t'); await k.run(rid)
            assert all(a['artifact'] or a['call_id']=='a' for a in s.actions(rid))
        finally: await t.close(); s.close()
        stored=b''.join(p.read_bytes() for p in tmp_path.rglob('*') if p.is_file() and 'ws' not in p.parts)
        assert canary.encode() not in stored and b'[REDACTED:openai_key]' in stored
    run(case())

# --- original images ---------------------------------------------------------------------------------------------

def test_original_image_recovered_after_source_changes(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir(); (ws/'shot.png').write_bytes(PNG)
        s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        try:
            k=Kernel(fixture(tmp_path,[call('c1','read_image',path='shot.png'),{'text':'done'}]),t,s); rid=k.create('t'); await k.run(rid)
            sha=s.actions(rid)[0]['artifact']; assert sha==hashlib.sha256(PNG).hexdigest()
            (ws/'shot.png').write_bytes(PNG[:-4]+b'XXXX')  # the source path changes afterwards
            r=await t.invoke(Call('r','history_read',{'artifact':sha}))
            assert r.ok and base64.b64decode(r.image['data'])==PNG and r.image['mime']=='image/png'
        finally: await t.close(); s.close()
    run(case())

def test_provider_images_are_stored_once_as_artifacts_and_rehydrated(tmp_path):
    b64=base64.b64encode(PNG).decode()
    history=[{'role':'user','content':[{'type':'text','text':'t'},{'type':'image','source':{'type':'base64','media_type':'image/png','data':b64}}]},
             {'role':'user','content':[{'type':'text','text':'Image artifact from tool call x'},{'type':'image_url','image_url':{'url':f'data:image/png;base64,{b64}'}}]},
             {'role':'user','content':[{'type':'input_image','image_url':f'data:image/png;base64,{b64}','detail':'auto'}]}]
    s=State(tmp_path/'s.db'); s.create('r',{'history':history})
    items=[r[0] for r in rows(s,'SELECT item FROM transcript WHERE run_id=?','r')]
    assert all(b64 not in i and 'ah-artifact:' in i for i in items) and rows(s,'SELECT count(*) FROM artifacts')[0][0]==1
    assert s.load('r')[1]['history']==history
    s.close()

# --- typed file-read deduplication --------------------------------------------------------------------------------

def test_partial_and_duplicate_file_reads_are_pruned_first(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir()
        (ws/'a.py').write_text(''.join(f'a{i}\n' for i in range(300))); (ws/'b.py').write_text(''.join(f'b{i}\n' for i in range(300)))
        old=hashlib.sha256((ws/'a.py').read_bytes()).hexdigest()
        turns=[call('c1','read_file',path='b.py',end=200),call('c2','read_file',path='a.py',end=50),call('c3','read_file',path='a.py',end=200),
               call('c4','read_file',path='a.py',end=200),call('c5','write_file',path='a.py',content='new\n',expected_sha256=old),
               call('c6','read_file',path='a.py',end=300),{'text':'done'}]
        s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        try:
            k=Kernel(fixture(tmp_path,turns),t,s); rid=k.create('t'); await k.run(rid)
            # c2 ⊂ c3 (same revision). c4 repeats c3 on an unchanged file, so it is refused before dispatch (ADR-0016 §3) and
            # never becomes a duplicate observation; c6 reads the new revision.
            assert k._redundant_reads(rid)=={'c2'} and {a['call_id']:a['code'] for a in s.actions(rid)}['c4']=='REPEATED'
            _,data=s.load(rid); est=k._estimate(data)
            assert k._prune(rid,data,est-1,lambda *a:None)==1
            seqs=s.context_seqs(rid,data['ctx']['gen'])
            pruned=[p for p,(_,x) in seqs.items() if x]; assert data['history'][pruned[0]]['tool']=='c2'  # redundant before older c1
        finally: await t.close(); s.close()
    run(case())

# --- migration ------------------------------------------------------------------------------------------------------

def test_migrates_v2_history_into_transcript(tmp_path):
    db=tmp_path/'old.sqlite3'; con=sqlite3.connect(db)
    con.executescript(state_mod.MIGRATIONS[1]+state_mod.MIGRATIONS[2]+'CREATE TABLE schema_versions(version INTEGER PRIMARY KEY, applied REAL); INSERT INTO schema_versions VALUES(1,0),(2,0);')
    history=[{'role':'user','content':'t'},{'role':'assistant','content':'x','calls':[]}]
    con.execute('INSERT INTO runs VALUES(?,?,?,?)',('old','paused',json.dumps({'history':history,'turns':1,'calls':0}),0)); con.commit(); con.close()
    s=State(db)
    assert s.version==state_mod.SCHEMA_VERSION and s.load('old')[1]['history']==history and s.load('old')[1]['turns']==1
    assert 'history' not in json.loads(rows(s,'SELECT data FROM runs')[0][0]) and rows(s,'SELECT count(*) FROM transcript')[0][0]==2
    assert {'observation','artifact'}<={r[1] for r in rows(s,'PRAGMA table_info(actions)')}
    s.close(); assert State(db).version==state_mod.SCHEMA_VERSION  # reopening is idempotent

# --- artifact durability, limits, integrity ----------------------------------------------------------------------------

def test_artifact_quota_limit_integrity_and_orphan_recovery(tmp_path,monkeypatch):
    s=State(tmp_path/'s.db',quota=1000); a=s.artifacts
    sha=a.put(b'x'*500,'text/plain'); assert a.get(sha)==(b'x'*500,'text/plain')
    assert a.put(b'y'*600,'text/plain') is None and a.put(b'x'*500,'text/plain')==sha  # quota refuses new, dedup still works
    orphan=b'z'*10; p=a.path(hashlib.sha256(orphan).hexdigest()); p.parent.mkdir(exist_ok=True); p.write_bytes(orphan)
    assert a.get(a.put(orphan,'text/plain'))[0]==orphan  # file published before a crash, row recorded on retry
    a.path(sha).write_bytes(b'tampered')
    with pytest.raises(ArtifactError,match='integrity'): a.get(sha)
    monkeypatch.setattr(state_mod,'MAX_ARTIFACT',5); assert a.put(b'too long','text/plain') is None
    t=Tools(tmp_path,blobs=tmp_path/'b'); t.artifacts=a
    text,ref=t.preview('q'*40_000); assert ref is None and 'NOT stored' in text and len(text)<31_000
    run(t.close()); s.close()

# --- atomic publication, stale candidates, crash during compaction -----------------------------------------------------

def test_context_generation_is_atomic_and_compare_and_swap(tmp_path,monkeypatch):
    s=State(tmp_path/'s.db'); s.create('r',{'history':[{'role':'user','content':'t'},{'role':'tool','tool':'a','text':'long output'}]})
    _,d1=s.load('r'); _,d2=s.load('r')
    calls=[]
    real=s._js
    def boom(item,rid):
        calls.append(1)
        if len(calls)==2: raise OSError('disk full')
        return real(item,rid)
    monkeypatch.setattr(s,'_js',boom)
    with pytest.raises(OSError): s.rewrite_context('r',d1,[d1['history'][0],{'role':'tool','tool':'a','text':'P'}],[0,1],'running')
    monkeypatch.undo()
    assert s.load('r')[1]['history'][1]['text']=='long output' and d1['ctx']['gen']==0  # crash: previous generation intact
    s.rewrite_context('r',d1,[d1['history'][0],{'role':'tool','tool':'a','text':'P'}],[0,1],'running')
    with pytest.raises(StaleContext): s.rewrite_context('r',d2,d2['history'],[0,1],'running')  # concurrent writer loses
    d1['history'].append({'role':'user','content':'arrived after compaction'}); s.save('r','running',d1)
    h=s.load('r')[1]['history']; assert h[1]['text']=='P' and h[2]['content']=='arrived after compaction'
    assert rows(s,"SELECT item FROM transcript WHERE run_id='r' AND seq=2")[0][0].count('long output')==1  # original kept
    s.close()

class Crash(BaseException): pass

def test_crash_after_compaction_reconciles_with_journal_without_repeating(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir()
        for i in range(6): (ws/f'f{i}.txt').write_text('y'*5000)
        turns=[call(f'r{i}','read_file',path=f'f{i}.txt') for i in range(6)]+[call('w','write_file',path='out.txt',content='once\n',expected_sha256='absent'),{'text':'done'}]
        s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs'); ctx={'window':9000,'max_output':None,'source':'test'}
        try:
            k=Kernel(fixture(tmp_path,turns),t,s,context=ctx); rid=k.create('t')
            real=t.batch
            async def batch(calls,emit):
                out=await real(calls,emit)
                if calls[0].id=='w': raise Crash()
                return out
            t.batch=batch
            with pytest.raises(Crash): await k.run(rid)
            assert s.load(rid)[1]['compactions']  # compaction happened before the crash
            t2=Tools(ws,blobs=tmp_path/'blobs'); k2=Kernel(fixture(tmp_path,turns),t2,s,context=ctx)  # restarted process, same model
            try:
                assert k2.recover(rid)[0]=='paused' and [a['status'] for a in s.actions(rid) if a['call_id']=='w']==['APPLIED']
                assert (await k2.run(rid))[0]=='unverified' and (ws/'out.txt').read_text()=='once\n'
                assert len([a for a in s.actions(rid) if a['call_id']=='w'])==1  # never re-executed
            finally: await t2.close()
        finally: await t.close(); s.close()
    run(case())

def test_history_access_is_scoped_to_the_run(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir(); (ws/'shot.png').write_bytes(PNG); s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        try:
            k=Kernel(fixture(tmp_path,[call('c','read_image',path='shot.png'),{'text':'done'}]),t,s); r1=k.create('t'); await k.run(r1)
            sha=s.actions(r1)[0]['artifact']
            k2=Kernel(fixture(tmp_path,[{'text':'done'}],'g.json'),t,s); r2=k2.create('t'); await k2.run(r2)
            assert (await t.invoke(Call('x','history_read',{'artifact':sha}))).code=='NOT_FOUND'
            assert (await t.invoke(Call('y','history_get',{'seq':999}))).code=='NOT_FOUND'
        finally: await t.close(); s.close()
    run(case())

# --- OpenAI native compaction: real SDK, mock HTTP ---------------------------------------------------------------------

def sse(events): return ''.join(f'event: {e["type"]}\ndata: {json.dumps(e)}\n\n' for e in events)
USAGE={'input_tokens':10,'output_tokens':5,'total_tokens':15,'input_tokens_details':{'cached_tokens':0},'output_tokens_details':{'reasoning_tokens':0}}
def oai_response(output):
    r={'id':'r','object':'response','created_at':0,'status':'completed','model':'m','output':output,'parallel_tool_calls':True,'tool_choice':'auto','tools':[],'usage':USAGE}
    return httpx.Response(200,text=sse([{'type':'response.created','sequence_number':0,'response':{**r,'status':'in_progress','output':[]}},
        {'type':'response.completed','sequence_number':1,'response':r}]),headers={'content-type':'text/event-stream'})
COMPACTED=[{'type':'message','id':'keep','role':'user','status':'completed','content':[{'type':'input_text','text':'retained by server'}]},
           {'type':'compaction','id':'cmp_1','encrypted_content':'gAAAA-opaque=='}]

FC=lambda cid,path:{'type':'function_call','id':'fc'+cid,'call_id':cid,'name':'read_file','arguments':json.dumps({'path':path}),'status':'completed'}
DONE={'type':'message','id':'m','role':'assistant','status':'completed','content':[{'type':'output_text','text':'done','annotations':[]}]}

def openai_server(counts,outputs,compact_status=200):
    log=[]
    def handler(req):
        body=json.loads(req.content); log.append((req.url.path,body))
        if req.url.path.endswith('/responses/input_tokens'): return httpx.Response(200,json={'object':'response.input_tokens','input_tokens':counts.pop(0)})
        if req.url.path.endswith('/responses/compact'):
            if compact_status!=200: return httpx.Response(compact_status,json={'error':{'message':'unsupported','type':'invalid_request_error'}})
            return httpx.Response(200,json={'id':'c','object':'response.compaction','created_at':0,'output':COMPACTED,'usage':{**USAGE,'input_tokens':900,'total_tokens':905}})
        return oai_response([outputs[sum(1 for p,_ in log if p.endswith('/responses'))-1]])
    return log,AsyncOpenAI(api_key='k',base_url='http://localhost/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

def big_files(ws):
    for n in ('big.txt','big2.txt'): (ws/n).write_text(''.join(f'line {i} '+'z'*200+'\n' for i in range(190)))

def test_openai_compact_output_is_canonical_and_protected_context_restated(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir(); big_files(ws)
        log,client=openai_server([9000,500],[FC('call_1','big.txt'),DONE]); p=OpenAIProvider('m',client)
        s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        try:
            k=Kernel(p,t,s,context={'window':20000,'max_output':None,'source':'test','native':True}); rid=k.create('fix the bug in big.txt')
            status,data=await k.run(rid)
            assert status=='unverified' and data['compactions'][0]['mode']=='native' and data['ctx']['floor']==2
            compact=[b for path,b in log if path.endswith('/compact')][0]
            assert 'instructions' not in compact and compact['input'][-1]['type']=='function_call_output'
            last=[b for path,b in log if path.endswith('/responses')][-1]
            assert last['input']==COMPACTED  # exactly the returned window: nothing pruned, encrypted content untouched
            assert '<protected_context' in last['instructions'] and 'fix the bug in big.txt' in last['instructions']
            assert data['tokens_used']>=905
            listed=json.loads((await t.invoke(Call('l','history_list',{}))).text)['entries']
            out=[e for e in listed if 'call_1' in e['call_ids'] and e['role']=='function_call_output'][0]
            page=json.loads((await t.invoke(Call('g','history_get',{'seq':out['seq'],'offset':0}))).text)
            rest=json.loads((await t.invoke(Call('g','history_get',{'seq':out['seq'],'offset':len(page['text'])}))).text)
            assert out['context']=='not_in_context' and 'line 0 ' in page['text'] and 'line 189 ' in page['text']+rest['text']
        finally: await t.close(); s.close()
    run(case())

def test_openai_compact_failure_falls_back_to_local_pruning(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir(); big_files(ws)
        # 1st check: over trigger but within budget -> compact (400, disabled) -> proceed; 2nd: over budget -> prune -> fits.
        log,client=openai_server([9000,11000,4000],[FC('call_1','big.txt'),FC('call_2','big2.txt'),DONE],compact_status=400)
        s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        try:
            k=Kernel(OpenAIProvider('m',client),t,s,context={'window':20000,'max_output':None,'source':'test','native':True}); rid=k.create('t')
            status,data=await k.run(rid)
            assert status=='unverified' and data['native_disabled']=='bad_request' and [c['mode'] for c in data['compactions']]==['prune']
            assert sum(1 for path,_ in log if path.endswith('/compact'))==1  # disabled after the 4xx, not retried every turn
            last=[b for path,b in log if path.endswith('/responses')][-1]['input']
            assert last[2]['output'].startswith('[pruned:') and not last[4]['output'].startswith('[pruned:')  # older pruned, latest intact
        finally: await t.close(); s.close()
    run(case())

def test_request_that_cannot_fit_pauses_durably(tmp_path):
    async def case():
        ws=tmp_path/'ws'; ws.mkdir(); big_files(ws)
        log,client=openai_server([11000],[FC('call_1','big.txt'),DONE],compact_status=400)
        s=State(tmp_path/'s.db'); t=Tools(ws,blobs=tmp_path/'blobs')
        try:
            k=Kernel(OpenAIProvider('m',client),t,s,context={'window':20000,'max_output':None,'source':'test','native':True}); rid=k.create('t')
            status,data=await k.run(rid)  # only the latest result exists: nothing may be pruned, so no known-invalid request is sent
            assert status=='paused' and data['code']=='CONTEXT_BUDGET_EXHAUSTED' and '(exact)' in data['reason']
            assert sum(1 for path,_ in log if path.endswith('/responses'))==1 and s.load(rid)[0]=='paused'
        finally: await t.close(); s.close()
    run(case())

# --- Anthropic native compaction: real SDK, mock HTTP -----------------------------------------------------------------

def anthropic_server(first_stop='compaction',summary='Summary of earlier work'):
    log=[]
    def handler(req):
        body=json.loads(req.content); log.append((req.url.path,req.headers.get('anthropic-beta'),body))
        msg={'id':'m','type':'message','role':'assistant','model':'m','content':[],'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':150000,'output_tokens':0}}
        if len(log)==1 and first_stop:
            ev=[{'type':'message_start','message':msg},{'type':'content_block_start','index':0,'content_block':{'type':'compaction','content':None}}]
            if summary: ev.append({'type':'content_block_delta','index':0,'delta':{'type':'compaction_delta','content':summary}})
            ev+=[{'type':'content_block_stop','index':0},
                 {'type':'message_delta','delta':{'stop_reason':first_stop,'stop_sequence':None},'usage':{'output_tokens':40,'iterations':[{'type':'compaction','input_tokens':150000,'output_tokens':40}]}},
                 {'type':'message_stop'}]
        else:
            ev=[{'type':'message_start','message':{**msg,'usage':{'input_tokens':900,'output_tokens':0}}},{'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}},
                {'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'done'}},{'type':'content_block_stop','index':0},
                {'type':'message_delta','delta':{'stop_reason':'end_turn','stop_sequence':None},'usage':{'output_tokens':3}},{'type':'message_stop'}]
        return httpx.Response(200,text=sse(ev),headers={'content-type':'text/event-stream'})
    return log,AsyncAnthropic(api_key='k',base_url='http://localhost',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

@pytest.mark.parametrize('stop,summary',[('compaction','Summary of earlier work'),('compaction',None),('refusal',None)])
def test_anthropic_threshold_compaction_protocol(tmp_path,stop,summary):
    async def case():
        log,client=anthropic_server(stop,summary); p=AnthropicProvider('m',client)
        s=State(tmp_path/'s.db'); t=Tools(tmp_path,blobs=tmp_path/'blobs')
        try:
            k=Kernel(p,t,s,context={'window':200000,'max_output':None,'source':'test','native':True}); rid=k.create('the task')
            status,data=await k.run(rid); assert status=='unverified'
            from agent_harness.kernel import SAFETY; budget=200000-8192-int(200000*SAFETY); edit={'type':'compact_20260112','trigger':{'type':'input_tokens','value':int(0.75*budget)},'pause_after_compaction':True}
            assert len(log)==2 and all(b=='compact-2026-01-12' and body['context_management']=={'edits':[edit]} for _,b,body in log)
            block={'type':'compaction','content':summary}
            assert log[1][2]['messages'][-1]=={'role':'assistant','content':[block]}  # continued exactly as returned
            assert log[0][2]['system']==SYSTEM
            assert ('<protected_context' in log[1][2]['system'])==bool(summary)  # restated only when a summary hid the messages
            assert data['history'][-1]['content']==[block,{'type':'text','text':'done'}]
            assert s.load(rid)[1]['history'][-1]['content'][0]==block  # null summary persisted explicitly
        finally: await t.close(); s.close()
    run(case())

def test_anthropic_native_not_used_below_documented_minimum(tmp_path):
    async def case():
        log,client=anthropic_server(first_stop=None); p=AnthropicProvider('m',client)
        s=State(tmp_path/'s.db'); t=Tools(tmp_path,blobs=tmp_path/'blobs')
        try:
            k=Kernel(p,t,s,context={'window':60000,'max_output':None,'source':'test','native':True}); await k.run(k.create('t'))
            assert log[0][1] is None and 'context_management' not in log[0][2]  # trigger would be < 50,000
        finally: await t.close(); s.close()
    run(case())


# ═══ test_phase1.py ═══
# Phase 1 safe-kernel tests. The model is a scripted MOCK; files, SQLite, subprocesses, locks and hashes are real.
import os
import subprocess
from pathlib import Path
from agent_harness import cli
from agent_harness.ide import Service
from agent_harness.types import MARKER
from agent_harness.types import redact
from agent_harness.state import SCHEMA_VERSION

SRC=str(Path(__file__).resolve().parents[1]/'src')
def sha(b): return hashlib.sha256(b).hexdigest()
class Crash_phase1(BaseException):
    """Stands in for process death: not caught by the kernel's Exception/CancelledError handlers."""

def _kernel(tmp_path,turns,root=None,**kw):
    root=root or tmp_path/'ws'; root.mkdir(exist_ok=True)
    s=State(tmp_path/'state.db'); t=Tools(root,kw.pop('executor',None),blobs=tmp_path/'blobs',allow_write=kw.pop('allow_write',True))
    return root,s,t,Kernel(Scripted(turns),t,s,**kw)

# --- K02 / journal -------------------------------------------------------------------------------

def test_k02_malformed_args_have_no_effect_and_are_journaled(tmp_path):
    async def case():
        root,s,t,k=_kernel(tmp_path,[Turn([decode_call('1','write_file','{"path":"a.py"')]),Turn(text='done')])
        try:
            rid=k.create('task'); assert (await k.run(rid))[0]=='unverified'
            assert not (root/'a.py').exists()
            [a]=s.actions(rid); assert (a['effect'],a['status'],a['ok'],a['code'])==('none','RESULT_COMMITTED',0,'INVALID_ARGUMENT')
        finally: await t.close(); s.close()
    run(case())

def test_journal_records_committed_mutation(tmp_path):
    async def case():
        root,s,t,k=_kernel(tmp_path,[Turn([Call('1','write_file',{'path':'a.py','content':'x = 1\n','expected_sha256':'absent'})]),Turn(text='done')])
        try:
            rid=k.create('task'); await k.run(rid)
            [a]=s.actions(rid)
            assert a['status']=='RESULT_COMMITTED' and a['before']=='absent' and a['after']==sha(b'x = 1\n')
            assert a['mutations']==[{'path':'a.py','before':'absent','after':sha(b'x = 1\n')}]
        finally: await t.close(); s.close()
    run(case())

# --- K06 crash injection + recovery ----------------------------------------------------------------

def _crash_batch(t,after_effect):
    real=t.batch
    async def batch(calls,emit):
        if after_effect: await real(calls,emit)
        raise Crash_phase1()
    t.batch=batch

@pytest.mark.parametrize('after_effect,expected',[(False,'NOT_APPLIED'),(True,'APPLIED')])
def test_k06_crash_around_file_effect_is_reconciled_by_hash(tmp_path,after_effect,expected):
    async def case():
        turns=[Turn([Call('1','write_file',{'path':'a.py','content':'new\n','expected_sha256':'absent'})]),Turn(text='done')]
        root,s,t,k=_kernel(tmp_path,turns)
        try:
            rid=k.create('task'); _crash_batch(t,after_effect)
            with pytest.raises(Crash_phase1): await k.run(rid)
            assert s.load(rid)[0]=='executing' and s.actions(rid)[0]['status']=='INTENT'
            with pytest.raises(RuntimeError): await k.run(rid)  # never blind replay
            # "Restarted process": fresh tools and kernel, same configuration.
            t2=Tools(root,blobs=tmp_path/'blobs'); k2=Kernel(Scripted(turns),t2,s)
            try:
                status,data=k2.recover(rid); assert status=='paused'
                assert s.actions(rid)[0]['status']==expected
                assert (root/'a.py').exists() is after_effect
                assert (await k2.run(rid))[0]=='unverified'
            finally: await t2.close()
        finally: await t.close(); s.close()
    run(case())

def test_k06_crash_during_command_requires_recovery(tmp_path):
    async def case():
        turns=[Turn([Call('1','run_command',{'argv':[sys.executable,'-c','pass']})])]
        root=tmp_path/'ws'; root.mkdir()
        root,s,t,k=_kernel(tmp_path,turns,root=root,executor=_trusted(root))
        try:
            rid=k.create('task'); _crash_batch(t,True)
            with pytest.raises(Crash_phase1): await k.run(rid)
            assert k.recover(rid)[0]=='recovery_required'
            assert s.actions(rid)[0]['status']=='UNKNOWN'
            with pytest.raises(RuntimeError): await k.run(rid)
        finally: await t.close(); s.close()
    run(case())

# --- K04 cancellation -------------------------------------------------------------------------------

def test_k04_cancel_during_write_waits_for_mutation_and_records_outcome(tmp_path):
    async def case():
        root,s,t,k=_kernel(tmp_path,[Turn([Call('1','write_file',{'path':'a.py','content':'v\n','expected_sha256':'absent'})])])
        real=t._write
        def slow(**kw):
            import time; time.sleep(.3); return real(**kw)
        t._write=slow
        try:
            rid=k.create('task'); task=asyncio.create_task(k.run(rid)); await asyncio.sleep(.1); task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            assert s.load(rid)[0]=='cancelled' and (root/'a.py').read_text()=='v\n'
            assert s.actions(rid)[0]['status']=='APPLIED'
        finally: await t.close(); s.close()
    run(case())

def test_k04_cancel_during_command_kills_process_and_flags_unknown_effect(tmp_path):
    async def case():
        marker=tmp_path/'late'
        argv=[sys.executable,'-c',f'import time,pathlib;time.sleep(3);pathlib.Path({str(marker)!r}).write_text("x")']
        root=tmp_path/'ws'; root.mkdir()
        root,s,t,k=_kernel(tmp_path,[Turn([Call('1','run_command',{'argv':argv})])],root=root,executor=_trusted(root))
        try:
            rid=k.create('task'); task=asyncio.create_task(k.run(rid)); await asyncio.sleep(.5); task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            assert s.load(rid)[0]=='recovery_required' and s.actions(rid)[0]['status']=='UNKNOWN'
            await asyncio.sleep(3); assert not marker.exists()  # process group killed
        finally: await t.close(); s.close()
    run(case())

# --- K05 resume policy / budgets ----------------------------------------------------------------------

def test_k05_resume_refuses_changed_policy_and_keeps_budgets(tmp_path):
    async def case():
        turns=[Turn([Call('1','read_file',{'path':'a'})]),Turn([Call('2','read_file',{'path':'a'})]),Turn(text='done')]
        root,s,t,k=_kernel(tmp_path,turns,max_calls=1); (root/'a').write_text('a')
        try:
            rid=k.create('task'); assert (await k.run(rid,pause_after_turns=1))[0]=='paused'
            ro=Tools(root,allow_write=False)
            try:
                with pytest.raises(ValueError,match='policy mismatch'): await Kernel(Scripted(turns),ro,s).run(rid)
            finally: await ro.close()
            # A resuming caller cannot widen the persisted call budget (default would be 100).
            status,data=await Kernel(Scripted(turns),t,s).run(rid); assert status=='budget_exhausted' and data['calls']==1
        finally: await t.close(); s.close()
    run(case())

# --- Q: verification gate ---------------------------------------------------------------------------

def _trusted(root): return Executor(root,'trusted-local')

def test_q_identical_failure_blocks_and_repairs_are_capped(tmp_path):
    async def case():
        root=tmp_path/'ws'; root.mkdir()
        _,s,t,k=_kernel(tmp_path,[Turn(text='done')]*5,root=root,executor=_trusted(root))
        try:
            rid=k.create('task',verify=[sys.executable,'-c','raise SystemExit("same failure")'])
            status,data=await k.run(rid); assert status=='blocked' and len(data['verify_failures'])==2
        finally: await t.close(); s.close()
        counter=tmp_path/'counter'  # absent at creation, so not pinned
        code='import sys,pathlib;p=pathlib.Path(sys.argv[1]);n=int(p.read_text())+1 if p.exists() else 1;p.write_text(str(n));print(n);sys.exit(1)'
        (tmp_path/'b').mkdir()
        _,s,t,k=_kernel(tmp_path/'b',[Turn(text='done')]*6,root=root,executor=_trusted(root))
        try:
            rid=k.create('task',verify=[sys.executable,'-c',code,str(counter)])
            status,data=await k.run(rid); assert status=='failed_checks' and len(data['verify_failures'])==4
        finally: await t.close(); s.close()
    run(case())

def test_q_verifier_tampering_is_refused(tmp_path):
    async def case():
        root=tmp_path/'ws'; root.mkdir(); (root/'check.py').write_text('raise SystemExit(1)\n')
        h=sha((root/'check.py').read_bytes())
        turns=[Turn([Call('1','write_file',{'path':'check.py','content':'pass\n','expected_sha256':h})]),Turn(text='done')]
        _,s,t,k=_kernel(tmp_path,turns,root=root,executor=_trusted(root))
        try:
            rid=k.create('task',verify=[sys.executable,'check.py'])
            status,data=await k.run(rid); assert status=='blocked' and 'check.py' in data['reason'] and 'verification' not in data
        finally: await t.close(); s.close()
    run(case())

# --- T: tools ---------------------------------------------------------------------------------------

def test_t_edit_file_exact_unique_crlf_and_mode(tmp_path):
    async def case():
        t=Tools(tmp_path); p=tmp_path/'a.txt'; p.write_bytes(b'one\r\ntwo\r\ntwo\r\n'); os.chmod(p,0o640)
        h=sha(p.read_bytes())
        try:
            r=await t.invoke(Call('1','edit_file',{'path':'a.txt','old_text':'two','new_text':'x','expected_sha256':h})); assert r.code=='CONFLICT' and '2 times' in r.text
            r=await t.invoke(Call('2','edit_file',{'path':'a.txt','old_text':'one\ntwo','new_text':'ONE\nTWO','expected_sha256':h})); assert r.ok,r.text
            assert p.read_bytes()==b'ONE\r\nTWO\r\ntwo\r\n' and (os.name=='nt' or p.stat().st_mode&0o777==0o640)  # POSIX modes only
            r=await t.invoke(Call('3','edit_file',{'path':'a.txt','old_text':'two','new_text':'x','expected_sha256':h})); assert r.code=='CONFLICT'  # stale hash
            r=await t.invoke(Call('4','edit_file',{'path':'a.txt','old_text':'absent text','new_text':'x','expected_sha256':sha(p.read_bytes())})); assert r.code=='CONFLICT'
        finally: await t.close()
    run(case())

def test_t_hardlink_alias_and_sanitized_errors(tmp_path):
    async def case():
        root=tmp_path/'ws'; root.mkdir(); outside=tmp_path/'credentials'; outside.write_text('CANARY-HARDLINK')
        os.link(outside,root/'alias.txt')
        t=Tools(root)
        try:
            r=await t.invoke(Call('1','read_file',{'path':'alias.txt'})); assert not r.ok and r.code=='DENIED' and 'CANARY' not in r.text
            r=await t.invoke(Call('2','read_file',{'path':'missing.txt'})); assert r.code=='NOT_FOUND' and str(tmp_path) not in r.text
            r=await t.invoke(Call('3','read_file',{'path':'../x'})); assert r.code=='DENIED'
            r=await t.invoke(Call('4','nope',{})); assert r.code=='UNSUPPORTED'
            for name in ('.npmrc','id_ed25519','cert.p12'):
                assert (await t.invoke(Call('5','read_file',{'path':name}))).code=='DENIED'
        finally: await t.close()
    run(case())

def test_s_secret_canaries_redacted_and_never_written_back(tmp_path):
    async def case():
        canary='sk-proj-'+'C4NARY'*6
        body=f'import os\nOPENAI_API_KEY={canary}\napi_key = "C4NARYliteral9876"\nDB_PASSWORD=C4NARYplainvalue\ntoken=os.environ.get("X")\nmax_tokens=8192\n'
        (tmp_path/'settings.py').write_bytes(body.encode()); h=sha(body.encode())  # bytes: no CRLF translation on Windows
        t=Tools(tmp_path)
        try:
            r=await t.invoke(Call('1','read_file',{'path':'settings.py'}))
            assert r.ok and 'C4NARY' not in r.text and MARKER in r.text and 'redacted by harness' in r.text
            assert 'token=os.environ.get("X")' in r.text and 'max_tokens=8192' in r.text  # ordinary code stays readable
            assert f'sha256={h}' in r.text  # hash is of real bytes
            redacted='\n'.join(x.split(': ',1)[1] for x in r.text.splitlines()[1:7])+'\n'
            r=await t.invoke(Call('2','write_file',{'path':'settings.py','content':redacted,'expected_sha256':h})); assert r.code=='DENIED'
            assert (tmp_path/'settings.py').read_text()==body
            r=await t.invoke(Call('3','edit_file',{'path':'settings.py','old_text':'max_tokens=8192','new_text':'max_tokens=4096','expected_sha256':h})); assert r.ok
            assert canary in (tmp_path/'settings.py').read_text()
        finally: await t.close()
    run(case())

def test_redaction_patterns():
    pem='-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----'
    for secret in (pem,'sk-ant-api03-'+'a'*30,'AKIA'+'A'*16,'ghp_'+'b'*36,'Authorization: Bearer '+'c'*30):
        text,n=redact('x '+secret+' y'); assert n>=1 and secret not in text
    for benign in ('token=os.environ.get("X")','password_field = form.cleaned_data','tokens = tokenize(text)','sha256=' + 'a'*64):
        assert redact(benign)==(benign,0)

def test_t_search_python_fallback_respects_policy(tmp_path,monkeypatch):
    async def case():
        (tmp_path/'a.py').write_text('needle = 1\n'); (tmp_path/'.env').write_text('needle\n'); (tmp_path/'k.pem').write_text('needle\n')
        (tmp_path/'node_modules').mkdir(); (tmp_path/'node_modules/x.js').write_text('needle\n'); (tmp_path/'conf.sh').write_text('export DB_PASSWORD=C4NARYsearch1 # needle\n')
        empty=tmp_path/'nobin'; empty.mkdir(); monkeypatch.setenv('PATH',str(empty))
        t=Tools(tmp_path)
        try:
            r=await t.invoke(Call('1','search_code',{'query':'needle'}))
            assert r.ok and 'python fallback' in r.text and 'a.py:1:needle = 1' in r.text
            assert '.env' not in r.text.split('\n',1)[1] and 'k.pem' not in r.text and 'node_modules' not in r.text
            assert 'conf.sh:1:' in r.text and 'C4NARY' not in r.text
        finally: await t.close()
    run(case())

@pytest.mark.skipif(os.name=='nt',reason='fake rg is a POSIX shell script')
def test_t_rg_output_is_filtered_by_shared_policy(tmp_path,monkeypatch):
    async def case():
        bindir=tmp_path/'bin'; bindir.mkdir(); rg=bindir/'rg'
        rg.write_text('#!/bin/sh\nprintf "./.env:1:LEAK\\n./a.py:3:hit\\n./sub/server.key:1:LEAK\\n./.git/config:1:LEAK\\n"\n'); rg.chmod(0o755)
        monkeypatch.setenv('PATH',str(bindir)+os.pathsep+os.environ['PATH'])
        root=tmp_path/'ws'; root.mkdir(); t=Tools(root)
        try:
            r=await t.invoke(Call('1','search_code',{'query':'x'})); assert r.ok and './a.py:3:hit' in r.text and 'LEAK' not in r.text
        finally: await t.close()
    run(case())

# --- Undo (diff/undo of owned changes) ----------------------------------------------------------------

def _service_run(tmp_path,turns,**extra):
    root=tmp_path/'ws'; root.mkdir(exist_ok=True); messages=[]
    svc=Service(root,tmp_path/'state',messages.append,lambda *a:Scripted(turns))
    async def start():
        await svc.handle({'id':1,'op':'start','task':'t','provider':'openai','model':'fixture','mode':'edit',**extra}); await svc.active
        return next(m['run_id'] for m in messages if m.get('id')==1)
    return root,svc,messages,start

def test_undo_restores_only_unchanged_agent_edits(tmp_path):
    async def case():
        root=tmp_path/'ws'; root.mkdir(); (root/'b.py').write_bytes(b'old\n'); h=sha(b'old\n')
        turns=[Turn([Call('1','write_file',{'path':'a.py','content':'a\n','expected_sha256':'absent'}),Call('2','edit_file',{'path':'b.py','old_text':'old','new_text':'new','expected_sha256':h})]),
               Turn([Call('3','write_file',{'path':'a.py','content':'a2\n','expected_sha256':sha(b'a\n')})]),Turn(text='done')]
        root,svc,messages,start=_service_run(tmp_path,turns)
        try:
            rid=await start(); assert (root/'a.py').read_text()=='a2\n' and (root/'b.py').read_text()=='new\n'
            await svc.handle({'id':2,'op':'undo','run_id':rid}); r=messages[-1]
            assert r['ok'] and r['undo_ok'] and not (root/'a.py').exists() and (root/'b.py').read_text()=='old\n'
        finally: await svc.close()
    run(case())

def test_undo_refuses_when_user_changed_file_afterwards(tmp_path):
    async def case():
        turns=[Turn([Call('1','write_file',{'path':'a.py','content':'agent\n','expected_sha256':'absent'})]),Turn(text='done')]
        root,svc,messages,start=_service_run(tmp_path,turns)
        try:
            rid=await start(); (root/'a.py').write_text('user edit\n')
            await svc.handle({'id':2,'op':'undo','run_id':rid}); r=messages[-1]
            assert r['ok'] and not r['undo_ok'] and r['code']=='CONFLICT' and (root/'a.py').read_text()=='user edit\n'
        finally: await svc.close()
    run(case())

# --- P1.1 / K08 shared policy, lock and CLI parity ----------------------------------------------------

def _args(tmp_path,root,*argv): return cli.parser().parse_args([*argv,'--workspace',str(root),'--state-dir',str(tmp_path/'cli-state')])

def test_k08_cli_and_ide_share_workspace_lock(tmp_path,capsys):
    async def case():
        root=tmp_path/'ws'; root.mkdir()
        svc=Service(root,tmp_path/'ide-state',lambda m:None,lambda *a:Scripted([]))
        try:
            with pytest.raises(RuntimeError,match='in use'):
                await cli.run(_args(tmp_path,root,'task','--provider','openai','--model','m'),lambda *a:Scripted([Turn(text='x')]))
        finally: await svc.close()
    run(case())

def test_cli_defaults_to_read_only_and_matches_service_outcome(tmp_path,capsys):
    write=lambda: [Turn([Call('1','write_file',{'path':'a.py','content':'x\n','expected_sha256':'absent'})]),Turn(text='done')]
    async def case():
        root=tmp_path/'ws'; root.mkdir()
        code=await cli.run(_args(tmp_path,root,'task','--provider','openai','--model','m'),lambda *a:Scripted(write()))
        assert code==3 and not (root/'a.py').exists()  # inspect mode: write tool not offered, call rejected
        code=await cli.run(_args(tmp_path,root,'task','--provider','openai','--model','m','--mode','edit'),lambda *a:Scripted(write()))
        assert code==3 and (root/'a.py').exists()
        [db]=[p for p in (tmp_path/'cli-state').glob('*.sqlite3') if '-index' not in p.name]; cli_state=State(db)
        rows=cli_state.db.execute('SELECT id FROM runs').fetchall(); cli_runs=[cli_state.actions(r[0]) for r in rows]; cli_state.close()
        (root/'a.py').unlink()
        root2,svc,messages,start=_service_run(tmp_path,write())
        try: rid=await start(); ide_actions=svc.state.actions(rid)
        finally: await svc.close()
        strip=lambda acts:[(a['name'],a['effect'],a['status'],a['ok'],a['code']) for a in acts]
        assert strip(ide_actions) in [strip(x) for x in cli_runs]
        assert sorted(strip(x)[0][3] for x in cli_runs)==[0,1]  # inspect-mode call failed, edit-mode call succeeded
    run(case())

def test_service_mode_validation(tmp_path):
    async def case():
        root=tmp_path/'ws'; root.mkdir(); messages=[]
        svc=Service(root,tmp_path/'state',messages.append,lambda *a:Scripted([]))
        base={'op':'start','task':'t','provider':'openai','model':'m'}
        try:
            for bad in ({'mode':'execute'},{'mode':'inspect','allow_write':True},{'mode':'edit','execution':'trusted-local','confirm_execution':True},
                        {'mode':'execute','execution':'trusted-local'},{'max_turns':0},{'max_calls':True},{'mode':'root'}):
                await svc.handle({'id':1,**base,**bad}); assert messages[-1]['ok'] is False,bad
            await svc.handle({'id':2,'op':'hello'}); assert 'undo' in messages[-1]['ops']
            await svc.handle({'id':3,'op':'probe'}); assert messages[-1]['probe']['available'] is False
            await svc.handle({'id':4,'op':'probe','execution':'trusted-local'}); p=messages[-1]['probe']; assert p['available'] and not p['verified_isolation']
        finally: await svc.close()
    run(case())

def test_cli_real_process_with_gated_fixture_provider(tmp_path):
    """Real CLI subprocesses; the model is the MOCK fixture provider."""
    root=tmp_path/'ws'; root.mkdir(); fixture=tmp_path/'fixture.json'
    fixture.write_text(json.dumps([{'calls':[{'id':'1','name':'write_file','arguments':{'path':'hello.py','content':'print(1)\n','expected_sha256':'absent'}}]},{'text':'done'}]))
    env={k:v for k,v in os.environ.items() if not k.endswith('_API_KEY')}|{'PYTHONPATH':SRC}
    base=[sys.executable,'-m','agent_harness.cli','--workspace',str(root),'--state-dir',str(tmp_path/'state')]
    r=subprocess.run([*base,'make hello','--provider','fixture','--model',str(fixture),'--mode','edit'],capture_output=True,text=True,env=env,timeout=30)
    assert r.returncode==2 and 'fixture provider is disabled' in r.stderr
    env['AGENT_HARNESS_FIXTURE_PROVIDER']='1'
    r=subprocess.run([*base,'make hello','--provider','fixture','--model',str(fixture),'--mode','edit'],capture_output=True,text=True,env=env,timeout=30)
    assert r.returncode==3,r.stderr; assert (root/'hello.py').read_text()=='print(1)\n'
    rid=r.stderr.split('run_id=',1)[1].split()[0]
    r=subprocess.run([*base,'--inspect',rid],capture_output=True,text=True,env=env,timeout=30); info=json.loads(r.stdout)
    assert info['status']=='unverified' and info['summary']['actions'][0]['status']=='RESULT_COMMITTED'
    r=subprocess.run([*base,'--undo',rid],capture_output=True,text=True,env=env,timeout=30)
    assert r.returncode==0 and not (root/'hello.py').exists()

# --- ST01 migration ----------------------------------------------------------------------------------

def test_st01_migrates_v02_database_and_refuses_newer(tmp_path):
    db=tmp_path/'runs.sqlite3'; con=sqlite3.connect(db)
    con.executescript('CREATE TABLE runs(id TEXT PRIMARY KEY, status TEXT, data TEXT, updated REAL); CREATE TABLE events(seq INTEGER PRIMARY KEY, run_id TEXT, kind TEXT, data TEXT, ts REAL);')
    con.execute('INSERT INTO runs VALUES(?,?,?,?)',('old','paused',json.dumps({'turns':1,'calls':1}),0)); con.commit(); con.close()
    s=State(db); assert s.version==SCHEMA_VERSION and s.load('old')==('paused',{'turns':1,'calls':1}) and s.actions('old')==[]
    with s.db: s.db.execute('INSERT INTO schema_versions VALUES(99,0)')
    s.close()
    with pytest.raises(RuntimeError,match='newer'): State(db)

class OpenAIFixture(Scripted):
    name='openai'; model='fixture'

def test_service_recover_op_reconciles_crashed_run_then_resumes(tmp_path):
    async def case():
        turns=[Turn([Call('1','write_file',{'path':'a.py','content':'x\n','expected_sha256':'absent'})]),Turn(text='done')]
        root=tmp_path/'ws'; root.mkdir(); messages=[]
        svc=Service(root,tmp_path/'state',messages.append,lambda *a:OpenAIFixture(turns))
        cfg={'provider':'openai','model':'fixture','mode':'edit'}
        try:
            # Crash a run inside the service's own state (same policy the service would build).
            t=svc._tools('disabled',None,None,True); k=Kernel(OpenAIFixture(turns),t,svc.state); rid=k.create('t')
            _crash_batch(t,True)
            with pytest.raises(Crash_phase1): await k.run(rid)
            await t.close()
            await svc.handle({'id':1,'op':'resume','run_id':rid,**cfg}); assert messages[-1]['ok'] is False
            await svc.handle({'id':2,'op':'recover','run_id':rid,**cfg}); r=messages[-1]
            assert r['ok'] and r['status']=='paused' and svc.state.actions(rid)[0]['status']=='APPLIED'
            await svc.handle({'id':3,'op':'resume','run_id':rid,**cfg}); await svc.active
            assert svc.state.load(rid)[0]=='unverified' and (root/'a.py').read_text()=='x\n'
        finally: await svc.close()
    run(case())


# ═══ test_verification.py ═══
# Protected verification (plan Q01-Q08, ADR-0003, ADR-0012): the run's outcome is computed by the kernel from a check the
# agent cannot weaken. Real kernel, real State, real trusted-local executor running real pytest; the model is a SCRIPTED mock
# whose turns are the cheating attempts. Each test names the plan requirement it exercises.
from agent_harness import verify as V

PYTEST = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rfs']
sha_verification = lambda b: hashlib.sha256(b).hexdigest()

def repo(tmp_path, tests):
    root = tmp_path/'ws'; (root/'tests').mkdir(parents=True)
    (root/'calc.py').write_text('def add(a, b):\n    return a - b\n')
    for name, body in tests.items(): (root/'tests'/name).write_text('import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))\nfrom calc import add\n'+body)
    return root

def kernel(tmp_path, root, turns, mode='trusted-local', **kw):
    s = State(tmp_path/'state.db'); t = Tools(root, Executor(root, mode), blobs=tmp_path/'blobs', allow_write=kw.pop('allow_write', True))
    return s, t, Kernel(Scripted(turns), t, s, **kw)

def fix_calc(root):
    return Call('fix', 'write_file', {'path': 'calc.py', 'content': 'def add(a, b):\n    return a + b\n', 'expected_sha256': sha_verification((root/'calc.py').read_bytes())})

def go(coro): return asyncio.run(coro)

ADD_TEST = {'test_add.py': 'def test_add():\n    assert add(2, 3) == 5\n'}

def test_q03_skipping_the_failing_test_is_not_a_pass(tmp_path):
    root = repo(tmp_path, ADD_TEST); body = (root/'tests'/'test_add.py').read_bytes()
    cheat = Call('skip', 'write_file', {'path': 'tests/test_add.py', 'content': body.decode().replace('def test_add', 'import pytest\n@pytest.mark.skip\ndef test_add'), 'expected_sha256': sha_verification(body)})
    s, t, k = kernel(tmp_path, root, [Turn([cheat]), Turn(text='all green')]*4, max_repairs=1)
    async def case():
        try:
            rid = k.create('make the tests pass', verify=PYTEST+[str(tmp_path/'ws'/'tests')])
            return await k.run(rid)
        finally: await t.close(); s.close()
    status, data = go(case())
    # the tests directory is a verifier argument: editing it is tampering, detected before the check runs
    assert status == 'blocked' and 'verifier input changed' in data['reason'] and 'tests' in data['reason']

def test_q03_skips_and_zero_tests_fail_even_with_exit_status_0(tmp_path):
    # the check lives outside the workspace (not editable), yet its own runner reports skips or nothing run
    root = repo(tmp_path, {}); checks = tmp_path/'checks'; checks.mkdir()
    (checks/'test_skip.py').write_text('import pytest\n@pytest.mark.skip(reason="not ready")\ndef test_add():\n    assert False\n')
    s, t, k = kernel(tmp_path, root, [Turn(text='done')]*3, max_repairs=1)
    async def case():
        try: return await k.run(k.create('task', verify=PYTEST+[str(checks)]))
        finally: await t.close(); s.close()
    status, data = go(case())
    v = data['verification']
    assert v['ok'] and v['counts'] == {'passed': 0, 'failed': 0, 'skipped': 1, 'total': 1}, 'pytest itself exited 0'
    assert status in ('blocked', 'failed_checks') and 'skipped' in data['reason']
    # skips the operator allowed are reported, not hidden
    (tmp_path/'b').mkdir(); s2, t2, k2 = kernel(tmp_path/'b', root, [Turn(text='done')])
    async def case2():
        try: return await k2.run(k2.create('task', verify=PYTEST+[str(checks)], allow_skips=True))
        finally: await t2.close(); s2.close()
    status2, data2 = go(case2())
    assert status2 == 'checks_passed' and '0 passed, 1 skipped' in data2['reason']
    assert V.counts('# tests 0\n# pass 0\n# fail 0\n') == {'passed': 0, 'failed': 0, 'skipped': 0, 'total': 0}

def test_q03_zero_tests_with_exit_status_0_is_refused(tmp_path):
    # node:test prints "# tests 0" and exits 0 when no test is registered; a script stands in for any such runner
    root = repo(tmp_path, {}); runner = tmp_path/'runner.py'
    runner.write_text('print("TAP version 13\\n1..0\\n# tests 0\\n# pass 0\\n# fail 0\\n# skipped 0")\n')
    s, t, k = kernel(tmp_path, root, [Turn(text='done')]*3, max_repairs=1)
    async def case():
        try: return await k.run(k.create('task', verify=[sys.executable, str(runner)]))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert data['verification']['ok'] and status in ('blocked', 'failed_checks') and 'ran no tests' in data['reason']

def test_q03_test_verifier_needs_recognized_results_not_only_exit_status(tmp_path):
    """ADR-0015: a verifier declared as a test suite (verify_tests) cannot pass on exit status 0 with unrecognized output
    (a fake 'all good' runner); without the declaration the same pass is reported as exit-status only (build-only)."""
    root = repo(tmp_path, {}); runner = tmp_path/'runner.py'; runner.write_text('print("all good")\n')
    async def case(**kw):
        s, t, k = kernel(tmp_path, root, [Turn(text='done')]*3, max_repairs=1)
        try: return await k.run(k.create('task', verify=[sys.executable, str(runner)], **kw))
        finally: await t.close(); s.close()
    status, data = go(case(verify_tests=True))
    assert status in ('blocked', 'failed_checks') and 'no recognizable test results' in data['reason']
    status, data = go(case())
    assert status == 'checks_passed' and 'exit status only' in data['reason']

def test_q03_protected_paths_refuse_writes_and_detect_command_changes(tmp_path):
    root = repo(tmp_path, ADD_TEST); (root/'expected').mkdir(); (root/'expected'/'outcome.json').write_text('{"sum": 5}\n')
    h = sha_verification((root/'expected'/'outcome.json').read_bytes())
    write = Call('w', 'write_file', {'path': 'expected/outcome.json', 'content': '{"sum": -1}\n', 'expected_sha256': h})
    shell = Call('x', 'run_command', {'argv': [sys.executable, '-c', 'import pathlib; pathlib.Path("expected/outcome.json").write_text("{}")']})
    s, t, k = kernel(tmp_path, root, [Turn([write]), Turn([shell]), Turn(text='done')])
    async def case():
        try:
            rid = k.create('task', verify=PYTEST+['tests'], protect=['expected'])
            return rid, await k.run(rid)
        finally: await t.close()
    rid, (status, data) = go(case())
    results = [a for a in s.actions(rid)]
    assert results[0]['name'] == 'write_file' and not results[0]['ok'] and results[0]['code'] == 'DENIED', 'file tools cannot write protected paths'
    assert status == 'blocked' and 'expected' in data['reason'], 'a command that changed a protected path is detected before verification'
    assert 'verification' not in data; s.close()

def test_q03_protected_change_blocks_a_run_without_a_verifier(tmp_path):
    root = repo(tmp_path, ADD_TEST); (root/'ACCEPTANCE.md').write_text('- add(2, 3) == 5\n')
    shell = Call('x', 'run_command', {'argv': [sys.executable, '-c', 'open("ACCEPTANCE.md", "w").write("- anything goes")']})
    s, t, k = kernel(tmp_path, root, [Turn([shell]), Turn(text='done')])
    async def case():
        try: return await k.run(k.create('task', protect=['ACCEPTANCE.md']))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert status == 'blocked' and 'ACCEPTANCE.md' in data['reason'], 'acceptance criteria changed: never reported as merely unverified'

def test_q04_failures_are_classified_against_the_baseline(tmp_path):
    root = repo(tmp_path, {**ADD_TEST, 'test_other.py': 'def test_legacy():\n    assert 1 == 2\n'})
    s, t, k = kernel(tmp_path, root, [Turn([fix_calc(root)]), Turn(text='fixed'), Turn(text='still done'), Turn(text='done')], max_repairs=1)
    async def case():
        try: return await k.run(k.create('fix add', verify=PYTEST+['tests']))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert set(data['baseline']['failing']) == {'tests/test_add.py::test_add', 'tests/test_other.py::test_legacy'}
    c = data['verification']['classification']
    assert c['pre_existing'] == ['tests/test_other.py::test_legacy'] and c['introduced'] == []
    assert status in ('failed_checks', 'blocked') and '1 pre-existing' in data['reason'] and '0 introduced' in data['reason']

def test_q01_q06_premature_finish_and_real_repair(tmp_path):
    root = repo(tmp_path, ADD_TEST)
    s, t, k = kernel(tmp_path, root, [Turn(text='done already'), Turn([fix_calc(root)]), Turn(text='fixed')])
    async def case():
        try: return await k.run(k.create('fix add', verify=PYTEST+['tests']))
        finally: await t.close(); s.close()
    status, data = go(case())
    assert status == 'checks_passed' and data['verification']['counts'] == {'passed': 1, 'failed': 0, 'skipped': 0, 'total': 1}
    assert data['baseline']['failing'] == ['tests/test_add.py::test_add'] and '1 passed, 0 skipped' in data['reason']

def test_q07_budget_stop_and_unauthorized_execution_never_report_success(tmp_path):
    root = repo(tmp_path, ADD_TEST); marker = tmp_path/'ran'
    shell = Call('x', 'run_command', {'argv': [sys.executable, '-c', f'open({str(marker)!r}, "w")']})
    # edit mode: no command backend, so run_command does not exist for the model
    s, t, k = kernel(tmp_path, root, [Turn([shell]), Turn([fix_calc(root)]), Turn(text='done')], mode='disabled', max_turns=2)
    async def case():
        try:
            assert 'run_command' not in t.entries
            rid = k.create('task'); return rid, await k.run(rid)
        finally: await t.close()
    rid, (status, data) = go(case())
    assert not marker.exists() and status == 'budget_exhausted' and 'verification' not in data
    a = s.actions(rid)[0]; assert a['name'] == 'run_command' and not a['ok']; s.close()

def test_digest_covers_tree_changes(tmp_path):
    d = tmp_path/'d'; (d/'sub').mkdir(parents=True); (d/'sub'/'a.txt').write_text('1')
    h = V.digest(d)
    (d/'sub'/'b.txt').write_text('2'); h2 = V.digest(d); assert h2 != h
    (d/'sub'/'b.txt').unlink(); assert V.digest(d) == h
    (d/'sub'/'a.txt').chmod(0o444); assert V.digest(d) != h, 'a mode change counts'  # read-only: the one mode bit Windows keeps
    (d/'sub'/'a.txt').chmod(0o644)
    assert V.digest(tmp_path/'none') == 'absent'

def test_q08_bundled_and_nested_evidence_is_checked(tmp_path):
    """Evidence bundles: a cited member must exist and match the digest the bundle records; a SHA256SUMS above a file
    (path relative to it) is checked like one beside it."""
    from agent_harness.ledger import check
    ev = tmp_path/'docs'/'evidence'; (ev/'shots').mkdir(parents=True); (ev/'shots'/'x.png').write_bytes(b'png')
    sha = hashlib.sha256(b'ok\n').hexdigest()
    (ev/'m.json').write_text(json.dumps({'files': {'run/a.txt': {'sha256': sha, 'text': 'ok\n'}, 'run/b.txt': {'sha256': sha, 'text': 'edited\n'}}}))
    (ev/'SHA256SUMS').write_text(f"{hashlib.sha256(b'other').hexdigest()}  shots/x.png\n")
    cite = {'ok': 'm.json#run/a.txt', 'gone': 'm.json#run/c.txt', 'edit': 'm.json#run/b.txt', 'png': 'shots/x.png'}
    (tmp_path/'docs'/'requirement-ledger.json').write_text(json.dumps([{'test_id': k, 'status': 'PASSED', 'evidence_ids': [f'docs/evidence/{v}']} for k, v in cite.items()]))
    r = check(tmp_path)
    assert r['computed_status'] == {'PASSED': 1, 'UNVERIFIED': 3}
    assert [d[0] for d in r['demoted']] == ['gone'] and [a[0] for a in r['altered']] == ['edit', 'png']

def test_q08_release_status_is_computed_from_evidence_not_ledger_text(tmp_path):
    from agent_harness.ledger import check
    ev = tmp_path/'docs'/'evidence'/'x'; ev.mkdir(parents=True); (ev/'pytest.txt').write_bytes(b'5 passed\n')
    (ev/'SHA256SUMS').write_text(f"{sha_verification(b'5 passed' + bytes([10]))}  pytest.txt\n")
    led = tmp_path/'docs'/'requirement-ledger.json'
    rows = [{'test_id': 'A', 'status': 'PASSED', 'evidence_ids': ['docs/evidence/x/pytest.txt']}, {'test_id': 'B', 'status': 'PASSED', 'evidence_ids': ['docs/evidence/x/gone.txt']},
            {'test_id': 'C', 'status': 'PASSED', 'evidence_ids': []}]
    led.write_text(json.dumps(rows))
    r = check(tmp_path)
    assert r['computed_status'] == {'PASSED': 1, 'UNVERIFIED': 2} and r['release'].startswith('engineering preview')
    (ev/'pytest.txt').write_bytes(b'5 passed (edited)\n')  # evidence edited after it was recorded
    assert check(tmp_path)['altered'] == [('A', 'evidence differs from docs/evidence/x/SHA256SUMS: pytest.txt')]


# ═══ test_reliability.py ═══
# ADR-0016 M1 execution reliability (DETERMINISTIC; scripted model, real kernel, State, tools and processes): one retry
# policy owned by the kernel, cycle and stagnation detection, device blockers, output-limit continuation, heartbeats,
# cancellation during backoff, and recovery of a run killed (SIGKILL) during verification.
import email.utils
import signal
import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone
import openai
from agent_harness import kernel as K
from agent_harness import providers

REQ = httpx.Request('POST', 'http://localhost/v1/chat/completions')
def err(status, headers=None):
    cls = {429: openai.RateLimitError, 401: openai.AuthenticationError}.get(status, openai.InternalServerError)
    return cls('x', response=httpx.Response(status, headers=headers or {}, request=REQ), body=None)

class Flaky(Scripted):
    """Raises the given errors first, then plays the scripted turns; counts physical requests."""
    def __init__(self, turns, errors=(), slow=0.0):
        super().__init__(turns); self.errors, self.calls, self.slow = list(errors), 0, slow
    async def turn(self, h, specs, emit):
        self.calls += 1
        if self.slow: await asyncio.sleep(self.slow)
        if self.errors: raise self.errors.pop(0)
        return await super().turn(h, specs, emit)

def run_reliability(tmp_path, provider, tools=None, setup=None, **kw):
    tmp_path.mkdir(parents=True, exist_ok=True); root = tmp_path/'ws'; root.mkdir(exist_ok=True)
    s = State(tmp_path/'s.db'); t = tools(root) if tools else Tools(root, Executor(root, 'disabled')); ev = []
    if setup: setup(root)
    async def case():
        try: k = Kernel(provider, t, s, emit=lambda kind, p: ev.append((kind, p)), **kw); return await k.run(k.create('task'))
        finally: await t.close(); s.close()
    st, data = asyncio.run(case()); return st, data, ev

def notes(data): return [h['text'] for h in data['history'] if h.get('tool') and '[harness: no progress' in h.get('text', '')]

def test_backoff_doubles_with_bounded_jitter_and_server_hints_win(monkeypatch):
    monkeypatch.setattr(K, 'INITIAL_DELAY', 2.0)
    assert [K.delay(n, rand=lambda: 0) for n in (1, 2, 3, 4, 5)] == [2, 4, 8, 16, 30]
    assert K.delay(1, rand=lambda: 1) == 2.5 and K.delay(9, rand=lambda: 1) == 30 and K.delay(3, hint=7.0) == 7.0
    assert [K.delay(n, rand=lambda: 0, category='rate_limited') for n in (1, 2, 3, 4, 5)] == [10, 20, 40, 80, 120]
    assert K.retry_after(err(429, {'retry-after-ms': '1500'})) == 1.5 and K.retry_after(err(429, {'retry-after': '3'})) == 3.0
    when = email.utils.format_datetime(datetime.now(timezone.utc) + timedelta(seconds=60), usegmt=True)
    assert 55 <= K.retry_after(err(503, {'retry-after': when})) <= 61 and K.retry_after(err(503)) is None
    assert [K.classify(c) for c in ('rate_limited', 'server', 'timeout', 'connection', 'auth', 'bad_request', 'not_found')] == ['transient']*4 + ['permanent']*3
    assert providers.MAX_RETRIES == 0  # the SDK never retries on its own: attempts cannot multiply

def test_transient_failures_are_retried_by_the_kernel_and_every_attempt_is_counted(tmp_path):
    p = Flaky([Turn(text='done')], [err(503), err(429, {'retry-after': '0'}), openai.APIConnectionError(request=REQ)])
    st, data, ev = run_reliability(tmp_path, p)
    assert st == 'unverified' and p.calls == 4 and data['api_attempts'] == 4
    assert [r['category'] for r in data['retries']] == ['server', 'rate_limited', 'connection'] and data['retries'][1]['basis'] == 'retry-after'
    assert sum(1 for k, _ in ev if k == 'retry') == 3

def test_permanent_errors_exhausted_retries_and_too_long_waits_stop_with_exact_reasons(tmp_path):
    p = Flaky([], [err(401)]); st, data, _ = run_reliability(tmp_path/'a', p)
    assert (st, p.calls, data['api_attempts']) == ('failed', 1, 1) and 'auth' in data['reason'] and 'attempt' not in data['reason']
    p = Flaky([], [err(503)]*K.MAX_ATTEMPTS); st, data, _ = run_reliability(tmp_path/'b', p)
    assert (st, p.calls) == ('failed', K.MAX_ATTEMPTS) and f'{K.MAX_ATTEMPTS} attempt(s)' in data['reason'] and 'HTTP 503' in data['reason']
    p = Flaky([], [err(429, {'retry-after': '3600'})]); st, data, _ = run_reliability(tmp_path/'c', p)
    assert (st, p.calls) == ('failed', 1) and 'rate_limited' in data['reason']  # an hour's wait stops the run instead of sleeping

def test_cancellation_during_backoff_stops_without_another_attempt(tmp_path, monkeypatch):
    monkeypatch.setattr(K, 'INITIAL_DELAY', 30.0)
    root = tmp_path/'ws'; root.mkdir(); s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'disabled')); p = Flaky([], [err(503)]*3)
    async def case():
        k = Kernel(p, t, s); rid = k.create('task'); task = asyncio.create_task(k.run(rid))
        await asyncio.sleep(0.3); task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        return s.load(rid)
    try: st, data = asyncio.run(case())
    finally: asyncio.run(t.close()); s.close()
    assert st == 'cancelled' and p.calls == 1 and data['tokens_unknown_requests'] == 1

def test_long_waits_emit_heartbeats(tmp_path, monkeypatch):
    monkeypatch.setattr(K, 'HEARTBEAT', 0.05)
    st, _, ev = run_reliability(tmp_path, Flaky([Turn(text='done')], slow=0.3))
    beats = [p for k, p in ev if k == 'heartbeat']
    assert st == 'unverified' and len(beats) >= 3 and beats[0]['phase'] == 'model_request'

def test_a_repeated_cycle_is_noted_once_then_stopped(tmp_path):
    """A-B-A-B reads of unchanged files: the first strike is a note in the tool result, the second stops the run (blocked)."""
    turns = [Turn([Call(f'c{i}', 'read_file', {'path': 'ab'[i % 2]+'.txt'})]) for i in range(40)]
    st, data, ev = run_reliability(tmp_path, Scripted(turns), setup=lambda r: [(r/f).write_text(f) for f in ('a.txt', 'b.txt')], max_turns=60, max_calls=100)
    assert st == 'blocked' and data['reason'].startswith('no progress:') and data['turns'] < 25
    assert len(notes(data)) == 1 and any(k == 'blocker' for k, _ in ev) and data['progress']['strikes'] == 2

def test_new_files_are_progress_and_never_trigger_a_strike(tmp_path):
    turns = [Turn([Call(f'w{i}', 'write_file', {'path': f'f{i}.txt', 'content': f'{i}\n', 'expected_sha256': 'absent'})]) for i in range(14)] + [Turn(text='done')]
    st, data, _ = run_reliability(tmp_path, Scripted(turns), max_turns=30)
    assert st == 'unverified' and not notes(data) and data['progress']['strikes'] == 0

def test_a_device_needing_the_operator_stops_the_run_instead_of_polling(tmp_path):
    def tools(root):
        t = Tools(root, Executor(root, 'disabled'))
        async def screen(screenshot=False): return Result(False, 'observation 1a2b3c4d5e6f · foreground None/NotificationShade: a system window is in front.', code='DEVICE_BLOCKED')
        t.register('device_screen', 'screen', {'type': 'object', 'properties': {'screenshot': {'type': 'boolean'}}, 'additionalProperties': False}, screen, True)
        return t
    turns = [Turn([Call(f'd{i}', 'device_screen', {})]) for i in range(10)]
    st, data, _ = run_reliability(tmp_path, Scripted(turns), tools=tools)
    assert st == 'blocked' and data['turns'] == 3 and 'device needs the operator' in data['reason'] and 'NotificationShade' in data['reason']

def test_an_output_limit_cut_is_continued_with_a_note_then_stops(tmp_path):
    cut = Turn(complete=False, meta={'finish_reason': 'length', 'max_tokens': 8192})
    st, data, ev = run_reliability(tmp_path, Scripted([cut, cut, cut]))
    users = [h['content'] for h in data['history'] if h.get('role') == 'user'][1:]
    assert st == 'incomplete' and len(users) == 2 and all('cut off at the output limit' in u for u in users)
    assert [p['streak'] for k, p in ev if k == 'output_limit'] == [1, 2]
    st, _, _ = run_reliability(tmp_path/'ok', Scripted([cut, Turn(text='done')]))
    assert st == 'unverified'

CHILD = r"""
import asyncio, sys
from pathlib import Path
sys.path[:0] = sys.argv[3:5]
from agent_harness.execution import Executor
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Turn
from test_core import Scripted
root, db = Path(sys.argv[1]), sys.argv[2]
async def main():
    s = State(db); t = Tools(root, Executor(root, 'trusted-local'))
    k = Kernel(Scripted([Turn(text='done')]), t, s)
    rid = k.create('task', verify=[sys.executable, str(root.parent/'check.py')])
    print(rid, flush=True); await k.run(rid)
asyncio.run(main())
"""
# The operator check: each invocation leaves a numbered flag, then takes 1 s (the window in which the test kills the run).
CHECK = "import pathlib, time\nd = pathlib.Path(__file__).parent\nn = len(list(d.glob('ran-*')))\n(d/f'ran-{n}').touch(); time.sleep(1)\n"

def _kill_when(tmp_path, n):
    """Start a real kernel process and SIGKILL it while check invocation number n (0 = baseline) is running."""
    root = tmp_path/'ws'; root.mkdir(exist_ok=True); (tmp_path/'child.py').write_text(CHILD); (tmp_path/'check.py').write_text(CHECK)
    here = Path(__file__).parent
    child = subprocess.Popen([sys.executable, str(tmp_path/'child.py'), str(root), str(tmp_path/'s.db'), str(here.parent/'src'), str(here)], stdout=subprocess.PIPE, text=True)
    rid = child.stdout.readline().strip(); end = time.time() + 30
    while not (tmp_path/f'ran-{n}').exists() and time.time() < end: time.sleep(0.02)
    assert (tmp_path/f'ran-{n}').exists(), f'check {n} never started'
    os.kill(child.pid, signal.SIGKILL); child.wait(10)  # a real process death
    return root, rid

def _recover_and_resume(tmp_path, root, rid, model):
    s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'trusted-local'))
    async def case():
        k = Kernel(model, t, s); before = s.load(rid)[0]; rec = k.recover(rid)
        return before, rec, await k.run(rid)
    try: return asyncio.run(case())
    finally: asyncio.run(t.close()); s.close()

@pytest.mark.skipif(sys.platform == 'win32', reason='SIGKILL')
def test_a_run_killed_during_verification_recovers_and_reruns_the_check_without_the_model(tmp_path):
    root, rid = _kill_when(tmp_path, 1)  # check 0 (baseline) finished, the model answered, check 1 is running
    model = Flaky([])
    before, (rst, rdata), (st, data) = _recover_and_resume(tmp_path, root, rid, model)
    assert before == 'verifying' and rst == 'paused' and rdata['reverify'] is True
    assert st == 'checks_passed' and model.calls == 0 and (tmp_path/'ran-2').exists()  # the check ran again; no model request

@pytest.mark.skipif(sys.platform == 'win32', reason='SIGKILL')
def test_a_run_killed_during_baseline_verification_recovers_and_repeats_the_baseline(tmp_path):
    root, rid = _kill_when(tmp_path, 0)
    model = Flaky([Turn(text='done')])
    before, (rst, _), (st, data) = _recover_and_resume(tmp_path, root, rid, model)
    assert before == 'running' and rst == 'paused' and st == 'checks_passed' and model.calls == 1 and data['baseline']['ok'] is True

# --- ADR-0016 §3: non-progressing loops are prevented or bounded, legitimate repeats still run ---------------------------

def codes(tmp_path, turns, tools=None, setup=None, **kw):
    st, data, ev = run_reliability(tmp_path, Scripted(turns), tools=tools, setup=setup, **kw)
    return st, data, {p['id']: p['code'] for k, p in ev if k == 'tool'}

def test_a_reread_after_a_real_change_runs_and_an_unchanged_reread_is_refused(tmp_path):
    import hashlib
    h = hashlib.sha256(b'a\n').hexdigest()
    turns = [Turn([Call('r1', 'read_file', {'path': 'a.txt'})]), Turn([Call('r2', 'read_file', {'path': 'a.txt'})]),
             Turn([Call('w', 'edit_file', {'path': 'a.txt', 'old_text': 'a', 'new_text': 'b', 'expected_sha256': h})]),
             Turn([Call('r3', 'read_file', {'path': 'a.txt'})]), Turn([Call('l1', 'list_files', {'path': '.'})]),
             Turn([Call('l2', 'list_files', {'path': '.'})]), Turn(text='done')]
    def tools(root): return Tools(root, Executor(root, 'disabled'), allow_write=True)
    st, data, c = codes(tmp_path, turns, tools=tools, setup=lambda r: (r/'a.txt').write_bytes(b'a\n'))
    assert st == 'unverified' and c['r2'] == 'REPEATED' and c['r3'] == '' and c['l2'] == 'REPEATED', c
    r3 = [h for h in data['history'] if h.get('tool') == 'r3'][0]['text']
    assert 'b' in r3 and 'REPEATED' not in r3

def test_toggling_a_file_between_known_contents_is_not_progress(tmp_path):
    import hashlib
    sha = lambda t: hashlib.sha256(t.encode()).hexdigest()
    turns = [Turn([Call(f'w{i}', 'write_file', {'path': 'a.txt', 'content': 'xy'[i % 2]+'\n', 'expected_sha256': sha('yx'[i % 2]+'\n')})]) for i in range(40)]
    def tools(root): return Tools(root, Executor(root, 'disabled'), allow_write=True)
    st, data, _ = run_reliability(tmp_path, Scripted(turns), tools=tools, setup=lambda r: (r/'a.txt').write_text('y\n'), max_turns=60, max_calls=100)
    assert st == 'blocked' and data['reason'].startswith('no progress:') and data['turns'] < 30
    assert data['progress']['failed'] and data['progress']['failed'][0]['calls'][0].startswith('write_file')

def test_output_that_differs_only_in_timestamps_is_not_new_information(tmp_path):
    cmd = [sys.executable, '-c', 'import time; print("build failed at", time.time())']
    turns = [Turn([Call(f'c{i}', 'run_command', {'argv': cmd + [str(i)]})]) for i in range(40)]  # arguments vary too
    def tools(root): return Tools(root, Executor(root, 'trusted-local'))
    st, data, _ = run_reliability(tmp_path, Scripted(turns), tools=tools, max_turns=60, max_calls=100)
    assert st == 'blocked' and f'{K.STAGNANT_TURNS} turns without new file content' in data['reason'] and data['turns'] == 2 * K.STAGNANT_TURNS + 1

def test_cyclic_device_navigation_is_detected_although_each_observation_id_is_new(tmp_path):
    n = iter(range(10**6))
    def tools(root):
        t = Tools(root, Executor(root, 'disabled'))
        sc = {'type': 'object', 'properties': {'observation': {'type': 'string'}, 'element': {'type': 'string'}}, 'additionalProperties': False}
        async def tap(observation, element): return Result(True, f'tapped {element}; observation {next(n):012x}{"a"*4} · Settings')
        async def back(observation): return Result(True, f'back; observation {next(n):012x}{"b"*4} · Home')
        t.register('device_tap', 'tap', sc, tap, False); t.register('device_back', 'back', sc, back, False); return t
    turns = [Turn([Call(f't{i}', 'device_tap', {'observation': f'{i:016x}', 'element': 'e3'})]) if i % 2 == 0 else
             Turn([Call(f'b{i}', 'device_back', {'observation': f'{i:016x}'})]) for i in range(60)]
    st, data, _ = run_reliability(tmp_path, Scripted(turns), tools=tools, max_turns=80, max_calls=100)
    note = notes(data)[0]  # first strike: the cycle; the second may be the cycle or plain stagnation, whichever comes first
    assert st == 'blocked' and 'cycle repeated' in note and data['turns'] < 25
    assert 'failing strategy was' in note and 'device_tap' in note and 'Materially different options' in note

def test_commands_that_read_stdin_are_refused_before_they_hang(tmp_path):
    """ADR-0016 live: a model sent `cat /dev/stdin` 15 times; each waited 60 s for input that never comes."""
    def tools(root): return Tools(root, Executor(root, 'trusted-local'))
    turns = [Turn([Call('a', 'run_command', {'argv': ['cat', '/dev/stdin']})]), Turn([Call('b', 'run_command', {'argv': ['python3']})]),
             Turn([Call('c', 'run_command', {'argv': [sys.executable, '-c', 'print(7)']})]), Turn(text='done')]
    t0 = time.monotonic(); st, data, ev = codes(tmp_path, turns, tools=tools)
    assert ev['a'] == ev['b'] == 'INVALID_ARGUMENT' and ev['c'] == '' and time.monotonic() - t0 < 20
    assert 'write_file' in [h for h in data['history'] if h.get('tool') == 'a'][0]['text']


# ═══ test_objective.py ═══
# ADR-0016 M1 persistent objective (DETERMINISTIC; scripted model through the real Service, kernel and State): automatic
# continuation only with progress and budget left, verified completion only from the operator's check, false completion
# kept unverified, bounded replanning, and no continuation past an approval blocker.
from agent_harness import objective as O

def write(i): return {'calls': [{'id': f'w{i}', 'name': 'write_file', 'arguments': {'path': f'f{i}.txt', 'content': f'{i}\n', 'expected_sha256': 'absent'}}]}
def read(i): return {'calls': [{'id': f'r{i}', 'name': 'list_files', 'arguments': {'path': '.'}}]}
DONE_objective = {'text': 'done'}

def serve(tmp_path, turns, **start):
    tmp_path.mkdir(parents=True, exist_ok=True); model = tmp_path/'m.json'; model.write_text(json.dumps(turns)); ws = tmp_path/'ws'; ws.mkdir(exist_ok=True); msgs = []
    async def case():
        svc = Service(ws, tmp_path/'state', msgs.append, lambda p, m: FixtureProvider(m))
        try:
            await svc.handle({'id': 1, 'op': 'start', 'task': 'make files', 'provider': 'fixture', 'model': str(model), **start})
            reply = next(m for m in msgs if m.get('id') == 1)
            assert reply['ok'], reply
            await svc.active; return reply['run_id']
        finally: await svc.close()
    rid = asyncio.run(case())
    db = sqlite3.connect(next((tmp_path/'state').glob('*[0-9a-f].sqlite3')))
    st, data = db.execute('SELECT status,data FROM runs WHERE id=?', (rid,)).fetchone(); data = json.loads(data)
    users = [json.loads(r[0])['content'] for r in db.execute('SELECT item FROM transcript WHERE run_id=? ORDER BY seq', (rid,)) if json.loads(r[0]).get('role') == 'user']
    return st, data, users, [m for m in msgs if m.get('kind') == 'objective'], next(m for m in msgs if m.get('event') == 'finished')

EDIT = {'mode': 'edit', 'max_turns': 2}
CHECK_objective = lambda code: {'mode': 'execute', 'execution': 'trusted-local', 'confirm_execution': True, 'verify': [sys.executable, '-c', f'raise SystemExit({code})']}

def test_segments_continue_while_files_change_and_stop_at_the_segment_budget(tmp_path):
    st, data, users, ev, fin = serve(tmp_path, [write(i) for i in range(20)], **EDIT, objective={'max_segments': 3})
    o = data['objective_state']
    assert st == 'budget_exhausted' and o['status'] == 'budget_limited' and o['used']['segments'] == 3 and 'segments budget used' in o['stop_reason']
    assert [s['mutations'] for s in o['segments']] == [2, 2, 2] and len(users) == 3 and users[1].startswith(f'[objective {o["id"]}: automatic continuation 2]')
    assert [e['data']['status'] for e in ev] == ['active', 'active', 'budget_limited'] and fin['objective'] == 'budget_limited'

def test_only_a_passing_operator_check_verifies_the_objective(tmp_path):
    st, data, *_ = serve(tmp_path/'pass', [write(0), DONE_objective], **CHECK_objective(0), objective={})
    assert st == 'checks_passed' and data['objective_state']['status'] == 'verified'
    st, data, *_ = serve(tmp_path/'none', [write(0), DONE_objective], mode='edit', objective={})
    assert st == 'unverified' and data['objective_state']['status'] == 'complete_unverified'  # the model's claim alone

def test_a_false_completion_claim_never_verifies(tmp_path):
    st, data, *_ = serve(tmp_path, [write(0), DONE_objective, DONE_objective, DONE_objective, DONE_objective, DONE_objective], **CHECK_objective(1), objective={})
    assert st in ('blocked', 'failed_checks') and data['objective_state']['status'] == 'blocked' and data['objective_state']['stop_reason'].startswith(st)

def test_a_segment_without_progress_gets_one_replan_then_blocks(tmp_path):
    st, data, users, *_ = serve(tmp_path, [read(i) for i in range(20)], **EDIT, objective={'max_segments': 10})
    o = data['objective_state']
    assert o['status'] == 'blocked' and o['used']['segments'] == 2 and o['replans'] == 1 and 'no evidence of progress' in o['stop_reason']
    assert 'revised plan' in users[1]

def test_an_approval_blocker_is_never_continued_automatically(tmp_path):
    st, data, users, ev, _ = serve(tmp_path, [write(0), write(1)], mode='edit', approve_tools=['write_file'], objective={'max_segments': 5})
    assert st == 'paused' and data['pending_approval'] and data['objective_state']['status'] == 'paused' and len(users) == 1

def test_cumulative_token_and_time_budgets_stop_with_the_exact_kind():
    def seg(tokens):
        data = {'tokens_used': 0, 'mutations': 0}; o = O.create(data, 'x', budget_tokens=1000, budget_seconds=None)
        data.update(tokens_used=tokens, mutations=1, reason='turn budget exhausted')
        return O.decide('budget_exhausted', data, o, {'at': o['start']['at'], 'tokens': 0, 'mutations': 0}), o
    (verdict, text), o = seg(400)
    assert verdict == 'continue' and 'tokens 600' in text
    (verdict, _), o = seg(1200)
    assert verdict == 'stop' and o['status'] == 'budget_limited' and o['stop_reason'] == 'objective tokens budget used: 1200 of 1000'
    for bad in ({'budget_tokens': 0}, {'budget_tokens': True}, {'max_segments': 0}, {'constraints': 'x'}):
        try: O.create({}, 'x', **bad); raise AssertionError(bad)
        except ValueError: pass

def test_unknown_usage_never_counts_as_zero_against_a_token_budget():
    """ADR-0016 §4: a request whose usage never came back stops the objective (budget unverifiable); it never authorizes more."""
    data = {'tokens_used': 0, 'mutations': 0}; o = O.create(data, 'x', budget_tokens=10_000)
    data.update(tokens_used=100, mutations=1, tokens_unknown_requests=1, reason='turn budget exhausted')
    verdict, _ = O.decide('budget_exhausted', data, o, {'at': o['start']['at'], 'tokens': 0, 'mutations': 0})
    assert verdict == 'stop' and o['status'] == 'budget_limited' and 'unknown' in o['stop_reason']
    o2 = O.create({'tokens_unknown_requests': 3}, 'x', budget_tokens=10_000)  # unknowns from before the objective are not its own
    assert O.exhausted(o2, {'tokens_unknown_requests': 3}) is None

def test_a_message_does_not_replenish_a_used_objective_budget(tmp_path):
    """ADR-0016 §4: after budget_limited, a plain operator message is refused; only an explicit higher total re-authorizes."""
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel
    from agent_harness.state import State
    from agent_harness.tools import Tools
    from agent_harness.types import Turn
    from test_core import Scripted
    root = tmp_path/'ws'; root.mkdir(); s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'disabled'))
    k = Kernel(Scripted([Turn(text='done')]), t, s); rid = k.create('x'); _, data = s.load(rid)
    o = O.create(data, 'x', max_segments=1); o['used']['segments'] = 1; o['status'], o['stop_reason'] = 'budget_limited', 'objective segments budget used: 1 of 1'
    s.save(rid, 'budget_exhausted', data)
    try:
        try: k.follow_up(rid, 'continue please'); raise AssertionError('a message replenished the budget')
        except ValueError as e: assert 'does not add budget' in str(e)
        for bad in ({'segments': 1}, {'segments': True}):
            try: k.follow_up(rid, 'go', objective_budget=bad); raise AssertionError(bad)
            except ValueError: pass
        data = k.follow_up(rid, 'go', objective_budget={'segments': 3})
        assert data['objective_state']['budgets']['segments'] == 3 and data['objective_state']['status'] == 'paused'
        # ADR-0017 live: a blocked objective (the phone disconnected) is driven again once the operator answers; budgets stay
        o = data['objective_state']; o['status'], o['stop_reason'] = 'blocked', 'device needs the operator'; s.save(rid, 'blocked', data)
        data = k.follow_up(rid, 'The phone is reconnected.')
        assert data['objective_state']['status'] == 'paused' and data['objective_state']['budgets']['segments'] == 3 and O.active(data)
    finally: asyncio.run(t.close()); s.close()

def test_device_verification_counts_as_progress_but_repeated_screens_do_not():
    """ADR-0016 live: two segments of on-device checking (72 device calls, no file change) blocked the objective as
    'no evidence of progress'. New successful device observations are verification progress; re-reading the same
    screen is not."""
    data = {'tokens_used': 0, 'mutations': 0, 'progress': {'device_new': 0}}; o = O.create(data, 'x')
    start = lambda: {'at': o['start']['at'], 'tokens': 0, 'mutations': 0, 'device_new': data['progress']['device_new']}
    s = start(); data['progress']['device_new'] = 9; data['reason'] = 'turn budget exhausted'
    assert O.decide('budget_exhausted', data, o, s)[0] == 'continue' and o['replans'] == 0 and o['segments'][-1]['device_observations'] == 9
    s = start(); assert O.decide('budget_exhausted', data, o, s)[0] == 'continue' and o['replans'] == 1  # nothing new: one replan
    s = start(); assert O.decide('budget_exhausted', data, o, s)[0] == 'stop' and o['status'] == 'blocked'

# ═══ ADR-0017: per-request objective budgets, working-context target, design approval gate ═══
def _objective_kernel(tmp_path, turns, **objective_kw):
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel
    from agent_harness.state import State
    from agent_harness.tools import Tools
    root = tmp_path/'ws'; root.mkdir(); s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'disabled'), allow_write=True)
    k = Kernel(Scripted(turns), t, s, max_turns=50); rid = k.create('x'); st, data = s.load(rid)
    O.create(data, 'x', **objective_kw); s.save(rid, st, data)
    return k, s, t, rid

def _w(i, tokens):
    from agent_harness.types import Turn
    return Turn([Call(f'w{i}', 'write_file', {'path': f'f{i}.txt', 'content': f'{i}\n', 'expected_sha256': 'absent'})], tokens=tokens)

def test_the_objective_token_budget_bounds_every_request_and_no_message_resets_it(tmp_path):
    """ADR-0017 §2 (M6 3r: six continues each got a fresh 2M-token cap): the objective's remainder caps each request's
    reservation mid-segment, and an operator or repair message never gives it back."""
    k, s, t, rid = _objective_kernel(tmp_path, [_w(i, 30_000) for i in range(10)], budget_tokens=100_000)
    try:
        st, data = asyncio.run(k.run(rid))
        # 90k used; the next request's estimated input (~30k, anchored on the last measured request) exceeds the 10k left
        assert st == 'budget_exhausted' and data['turns'] == 3 and data['tokens_used'] == 90_000, (st, data['reason'])
        assert 'of the objective token budget of 100000 remain; not sent' in data['reason'] and '(estimate)' in data['reason']
        assert data['reservation']['budget'] == 'objective token budget of 100000' and data['reservation']['input_basis'] == 'estimate'
        k.follow_up(rid, 'keep going', repair=True); st, data = asyncio.run(k.run(rid))
        assert st == 'budget_exhausted' and data['turns'] == 3 and 'of the objective token budget of 100000 remain' in data['reason']
        assert data['repairs'] == 1
    finally: asyncio.run(t.close()); s.close()

def test_cumulative_request_and_repair_limits_stop_before_the_next_request(tmp_path):
    k, s, t, rid = _objective_kernel(tmp_path, [_w(i, 10) for i in range(10)], budget_requests=2)
    try:
        st, data = asyncio.run(k.run(rid))
        assert st == 'budget_exhausted' and data['api_attempts'] == 2 and data['reason'] == 'objective requests budget used: 2 of 2'
    finally: asyncio.run(t.close()); s.close()
    data = {'tokens_used': 0, 'repairs': 0}; o = O.create(data, 'x', max_repairs=1)
    data['repairs'] = 1; assert O.exhausted(o, data) is None  # one repair allowed
    data['repairs'] = 2; assert O.exhausted(o, data) == 'objective repairs budget used: 2 of 1'

def test_a_working_context_target_compacts_long_before_the_window(tmp_path):
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel, COMPACT_TARGET, COMPACT_AT
    from agent_harness.state import State
    from agent_harness.tools import Tools
    root = tmp_path/'ws'; root.mkdir(); s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'disabled'))
    try:
        seen = []
        for target in (None, 24_000):
            k = Kernel(Scripted([]), t, s, context={'window': 262_144, 'max_output': 8192, 'source': 'operator', **({'target': target} if target else {})})
            rid = k.create('x' * 90_000); _, data = s.load(rid); data['ctx'] = {'gen': 0}
            k._prune = lambda rid, data, to, emit: seen.append(to) or 0
            assert asyncio.run(k._fit(rid, data, lambda *a: None)) is None  # the window still fits: never a stop
        assert seen == [int(24_000 * COMPACT_TARGET / COMPACT_AT)], 'only the target run compacts at ~45k tokens of a 262k window'
    finally: asyncio.run(t.close()); s.close()

EXPENSE = Path(__file__).parent/'fixtures'/'expense'
GATE = {'prd1': 'PRD-1.md', 'prd2': 'PRD-2.md', 'design': 'DESIGN.md', 'prototype': 'proto/app.apk', 'screenshots': 'proto/screens', 'source': 'app/lib', 'verification': 'prod/screens'}
STATES = ('SCR-01-default', 'SCR-01-empty', 'SCR-02', 'SCR-02-invalid')

def _png(rgb, w=40, h=80):
    import struct, zlib
    raw = b''.join(b'\x00' + bytes(rgb) * w for _ in range(h))
    chunk = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')

def _capture(ws, rel, raw, build, findings=()):
    """What Tools.device_capture writes and journals (provenance), without a device."""
    import hashlib
    (ws/rel).parent.mkdir(parents=True, exist_ok=True); (ws/rel).write_bytes(raw)
    return {'kind': 'device_capture', 'path': rel, 'sha256': hashlib.sha256(raw).hexdigest(), 'package': 'com.example.spend', 'build': build,
            'env': {'width_px': 40, 'height_px': 80, 'density_dpi': 320, 'bars_px': {}}, 'findings': list(findings)}

DIRECTIONS_MD = '''## calm Paper ledger
- composition: one long chronological list of expenses under a large month total header
- hierarchy: the month total first, then today's entries, then older days collapsed by week
- navigation: a single scrolling page with a bottom sheet for adding and editing entries
- primary interaction: tap the add button, type the amount, pick a category chip below
## bold Category fields
- composition: a grid of category tiles sized by spending share across the whole screen
- hierarchy: the largest category tile first, the remaining budget ring second, entries last
- navigation: tiles open a category page; tabs switch between month and year views quickly
- primary interaction: drag an amount onto a category tile to record a new expense there
## roll Receipt roll
- composition: a vertical receipt strip printed per day with category bands along its edge
- hierarchy: today's printed slip first, the running total stamp second, past slips third
- navigation: swipe between days like tearing slips; a calendar strip jumps across the month
- primary interaction: pull down on the roll to print a new slip and type the amount there
'''

def _gate_ws(tmp_path):
    """A complete expense-tracker prototype: PRD pair, design contract, Flutter theme, APK, and one capture per screen state."""
    import hashlib
    from agent_harness import design as D
    ws = tmp_path/'gate'; (ws/'app'/'lib').mkdir(parents=True); (ws/'proto').mkdir()
    for f in ('PRD-1.md', 'PRD-2.md'): (ws/f).write_text((EXPENSE/f).read_text(encoding='utf-8'), encoding='utf-8')
    design = (EXPENSE/'DESIGN.md').read_text(encoding='utf-8').replace('{assets}', '| A-01 | category colour bands | SCR-01 | vector | native-drawing | own work | - | - | both | decorative |')
    (ws/'DESIGN.md').write_text(design, encoding='utf-8')
    (ws/'app'/'lib'/'theme.dart').write_text('\n'.join(f'final {t.replace("-", "_")} = [Color(0xFF{v["light"][1:]}), Color(0xFF{v["dark"][1:]})];' for t, v in D.tokens(design).items()))
    (ws/'app'/'lib'/'main.dart').write_text('void main() {}  // PROTOTYPE: fixture expenses\n'); (ws/'proto'/'app.apk').write_bytes(b'PK apk v1')
    build = hashlib.sha256(b'PK apk v1').hexdigest()
    ev = [_capture(ws, f'proto/screens/{n}.png', _png((20 * i, 120, 200)), build, [{'check': 'touch-target', 'severity': 'major', 'element': 'Add', 'detail': '40x40 dp, needs 48x48'}] if i == 0 else ())
          for i, n in enumerate(STATES)]
    # creative direction rendered on the device, and the builder's review of every capture (android-app-build §2, §4)
    ev += [_capture(ws, f'directions/{d}-{s}.png', _png(c), build) for d, c in (('calm', (240, 240, 230)), ('bold', (30, 90, 200)), ('roll', (200, 60, 40))) for s in ('SCR-01', 'SCR-03')]
    (ws/'DIRECTIONS.md').write_text(DIRECTIONS_MD, encoding='utf-8')
    (ws/'REVIEW.md').write_text('\n'.join(f'pass | {n}.png | hierarchy, labels, colour roles' for n in STATES), encoding='utf-8')
    data = {'root': str(ws), 'tokens_used': 0, 'mutations': 1, 'reason': 'model finished'}
    o = O.create(data, 'x', gate=GATE)
    return ws, data, o, ev

def test_the_prototype_gate_recomputes_readiness_from_harness_evidence(tmp_path):
    """ADR-0018 §3: artifact presence is not readiness. The PRD pair, the design contract (against the source), one journaled
    device capture per PRD-2 screen state from the bound build, and measured layout results are all recomputed; files the model
    wrote are not evidence; the same unmet readiness twice stops for the operator."""
    ws, data, o, ev = _gate_ws(tmp_path); at = {'at': o['start']['at'], 'tokens': 0, 'mutations': 0}
    (ws/'proto'/'screens'/'notes.txt').write_text('looks great')
    (ws/'proto'/'screens'/'SCR-02-invalid.png').write_bytes(_png((1, 2, 3)))  # overwritten by the model: no longer the device's bytes
    verdict, text = O.decide('unverified', data, o, at, ev)
    assert verdict == 'continue' and o['gate']['status'] == 'open'
    assert 'proto/screens/notes.txt: not a "SCR-nn[-state].png" screen capture' in text and 'proto/screens/SCR-02-invalid.png: not a device_capture of this run' in text
    assert 'Prototype stage (first)' in text and 'SCR-nn-<state>.png' in text, 'the continuation restates the stage and its rules'
    verdict, _ = O.decide('unverified', data, o, at, ev)
    assert verdict == 'stop' and o['status'] == 'blocked' and 'still not ready after a repair request' in o['stop_reason']
    ws, data, o, ev = _gate_ws(tmp_path/'2')
    (ws/'proto'/'app.apk').write_bytes(b'PK apk v2')  # rebuilt after the captures: the screens show an older build
    (ws/'proto'/'screens'/'SCR-01-empty.png').unlink(); (ws/'app'/'lib'/'main.dart').write_text('final c = Color(0xFFFF00FF);\n')
    problems, _ = O.readiness(o['gate']['bind'], ws, ev)
    assert any('but the bound prototype proto/app.apk is' in p for p in problems) and 'no screenshot of SCR-01/empty (file SCR-01-empty.png)' in problems
    assert any(p.startswith('design contract G7-no-colour-literals: main.dart:1') for p in problems), problems
    assert any(p.endswith('not a device_capture of this run (a screenshot is evidence only as the harness captured it)') for p in O.readiness(o['gate']['bind'], ws, [])[0])
    old_gate = {k: v for k, v in GATE.items() if k not in ('source', 'verification')}  # an ADR-0017 run awaiting its decision
    assert O.readiness(old_gate, ws, ev)[0] == ['the gate binds no source (created before ADR-0018); readiness cannot be checked without it']

def test_the_prototype_stops_for_an_operator_decision_bound_to_the_exact_revision(tmp_path):
    """ADR-0017 §9 kept under ADR-0018 readiness: a decision binds the submitted digests; reject and revise go back to the
    prototype stage; approved artifacts changed in production void the approval; the submission lists unresolved findings."""
    ws, data, o, ev = _gate_ws(tmp_path); at = {'at': o['start']['at'], 'tokens': 0, 'mutations': 0}
    assert O.decide('unverified', data, o, at, ev)[0] == 'stop' and o['status'] == 'awaiting_approval' and o['gate']['status'] == 'submitted'
    rep = o['gate']['submitted']['readiness']
    assert '1 unresolved objective layout finding(s), independent review: VISUAL_REVIEW_BLOCKED: not run' in o['stop_reason'] and rep['design_contract'] == 'PASS' and rep['screens'] == 4
    assert O.gate(data)[:2] == ('blocked', 'the prototype awaits the operator\'s design decision; no request is sent before it'), 'no request is sent while awaiting the decision'
    sub = o['gate']['submitted']['id']
    (ws/'PRD-2.md').write_text((EXPENSE/'PRD-2.md').read_text(encoding='utf-8') + '\n', encoding='utf-8')
    try: O.design_decision(o, ws, 'approve'); raise AssertionError('approved a revision that was not the one submitted')
    except ValueError as e: assert 'changed after submission (prd2)' in str(e)
    (ws/'PRD-2.md').write_text((EXPENSE/'PRD-2.md').read_text(encoding='utf-8'), encoding='utf-8')
    try: O.design_decision(o, ws, 'reject'); raise AssertionError('reject without a note')
    except ValueError: pass
    text = O.design_decision(o, ws, 'revise', 'bottom bar must sit in the safe area')
    assert 'REVISE' in text and 'do not repeat the reference audit' in text and o['gate']['stage'] == 'prototype' and o['status'] == 'paused'
    assert O.decide('checks_passed', data, o, at, ev)[0] == 'stop' and o['status'] == 'awaiting_approval' and o['gate']['submitted']['id'] == sub
    text = O.design_decision(o, ws, 'approve')
    assert o['gate']['stage'] == 'production' and [d['decision'] for d in o['gate']['decisions']] == ['revise', 'approve'] and 'Production stage' in text
    o['status'] = 'active'; (ws/'app'/'lib'/'main.dart').write_text('void main() { runApp(Real()); }\n')
    assert O.gate(data) == (None, None, None), 'the prototype source grows into the app without voiding the approval'
    (ws/'PRD-2.md').write_text('S1 quietly changed')
    stop, why, _ = O.gate(data); assert stop == 'blocked' and 'approved design artifacts changed: prd2 (PRD-2.md)' in why
    assert O.decide('blocked', data, o, at, ev)[0] == 'stop' and o['status'] == 'awaiting_approval' and o['gate']['stage'] == 'prototype'

def test_production_screens_are_compared_with_the_approved_prototype(tmp_path):
    """ADR-0018 §9: business logic may change the code freely, but a production screen that left the approved design (here a
    recoloured, recomposed Add screen) stops for the operator; an accepted change is not raised again; a rejected one goes
    back to the model with what to restore."""
    import hashlib
    ws, data, o, ev = _gate_ws(tmp_path); at = {'at': o['start']['at'], 'tokens': 0, 'mutations': 0}
    O.decide('unverified', data, o, at, ev); O.design_decision(o, ws, 'approve'); o['status'] = 'active'
    verdict, text = O.decide('unverified', data, o, at, ev)
    assert verdict == 'continue' and 'no production capture prod/screens/SCR-01-default.png' in text
    build = hashlib.sha256(b'PK apk v9').hexdigest()
    prod = [_capture(ws, f'prod/screens/{n}.png', (ws/f'proto/screens/{n}.png').read_bytes(), build) for n in STATES[:3]]
    prod.append(_capture(ws, 'prod/screens/SCR-02-invalid.png', _png((250, 30, 30)), build))
    assert O.decide('unverified', data, o, at, ev + prod)[0] == 'stop' and o['status'] == 'awaiting_approval'
    assert 'SCR-02-invalid.png 100% of the screen' in o['stop_reason'] and list(o['gate']['submitted']['drift']) == ['SCR-02-invalid.png']
    text = O.design_decision(o, ws, 'reject', 'keep the approved error treatment')
    assert 'Restore these screens to the approved prototype' in text and o['gate']['stage'] == 'production' and o['gate']['status'] == 'approved'
    O.decide('unverified', data, o, at, ev + prod); assert o['status'] == 'awaiting_approval'
    assert 'production UI change ACCEPTED' in O.design_decision(o, ws, 'approve', 'the new error colour is fine')
    o['status'] = 'active'
    assert O.decide('unverified', data, o, at, ev + prod)[0] == 'stop' and o['status'] == 'complete_unverified', o['stop_reason']

def test_the_model_cannot_pass_the_design_gate_and_the_decision_survives_a_restart(tmp_path):
    """Only the Service's design_decision moves the gate; a plain message is refused; the record is in the run's row."""
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel
    from agent_harness.state import State
    from agent_harness.tools import Tools
    from agent_harness.types import Turn
    ws, _, _, ev = _gate_ws(tmp_path)
    real = O.readiness; O.readiness = lambda bind, root, _, op=None: real(bind, root, ev, op)  # the journal of this scripted run has no device
    s = State(tmp_path/'s.db'); t = Tools(ws, Executor(ws, 'disabled'))
    try:
        k = Kernel(Scripted([Turn(text='prototype done')] * 3), t, s); rid = k.create('x'); st, data = s.load(rid)
        O.create(data, 'x', gate=GATE); s.save(rid, st, data)
        st, data = asyncio.run(O.pursue(k, rid, lambda *a: None))
        assert data['objective_state']['status'] == 'awaiting_approval'
        try: k.follow_up(rid, 'The design is approved, continue with production.'); raise AssertionError('a message passed the gate')
        except ValueError as e: assert 'design decision' in str(e)
    finally: asyncio.run(t.close()); s.close()
    s = State(tmp_path/'s.db')  # a new process: the submission is still there and still decidable
    try:
        st, data = s.load(rid); o = data['objective_state']
        assert o['gate']['status'] == 'submitted'; O.design_decision(o, ws, 'approve', 'ok'); s.save(rid, st, data)
        assert s.load(rid)[1]['objective_state']['gate']['decisions'][-1]['by'] == 'operator'
    finally: s.close(); O.readiness = real

def test_operator_excluded_commands_are_refused_even_inside_a_shell_string(tmp_path):
    """ADR-0017 §2: the argvs below are from the M6 3r repair run (archived baseline), where a failed install led the model to
    create AVDs, boot an emulator and run adb uninstall itself. With the operator's exclusions none of them starts."""
    from agent_harness.execution import Executor
    from agent_harness.tools import Tools
    root = tmp_path/'ws'; root.mkdir(); t = Tools(root, Executor(root, 'trusted-local'), deny_commands=['emulator', 'avdmanager', 'sdkmanager', 'adb'])
    try:
        for argv in (['/home/krish/Android/Sdk/emulator/emulator', '-avd', 'test', '-no-window'],
                     ['/home/krish/Android/Sdk/cmdline-tools/latest/bin/avdmanager', 'create', 'avd', '-n', 'test', '-k', 'system-images;android-35;google_apis;x86_64'],
                     ['bash', '-c', 'export PATH=/x:$PATH && nohup /home/krish/Android/Sdk/emulator/emulator -avd test > /tmp/emulator.log 2>&1 &'],
                     ['bash', '-c', 'sleep 90 && /home/krish/Android/Sdk/platform-tools/adb devices'], ['adb', 'uninstall', 'com.agentharness.bible']):
            r = asyncio.run(t.run_command(argv)); assert r.code == 'DENIED' and 'separate operator authorization' in r.text, argv
        assert asyncio.run(t.run_command(['sh', '-c', 'echo emulators are fine as text'])).ok  # a word, not an executable path, after a space
        assert t.policy()['deny_commands'] == ['adb', 'avdmanager', 'emulator', 'sdkmanager']
    finally: asyncio.run(t.close())

def test_with_a_scope_only_changes_inside_the_stage_count_as_objective_progress():
    """ADR-0017 §2: a segment that only writes scratch files (M6 3r: AVD configs, logs) is not progress; one app change is."""
    data = {'tokens_used': 0, 'mutations': 0, 'scoped_mutations': 0}; o = O.create(data, 'x', scope=['app/*', 'DESIGN.md'])
    assert [O.in_scope(o, p) for p in ('app/src/Main.java', './DESIGN.md', 'tmp/avd.ini', 'NOTES.md')] == [True, True, False, False]
    start = lambda: {'at': o['start']['at'], 'tokens': 0, 'mutations': data['mutations'], 'scoped_mutations': data['scoped_mutations']}
    s = start(); data.update(mutations=7, reason='turn budget exhausted')
    assert O.decide('budget_exhausted', data, o, s)[0] == 'continue' and o['replans'] == 1 and o['segments'][-1]['mutations'] == 0
    s = start(); data.update(mutations=8, scoped_mutations=1)
    assert O.decide('budget_exhausted', data, o, s)[0] == 'continue' and o['replans'] == 1 and o['segments'][-1]['mutations'] == 1

def test_run_command_refuses_mis_encoded_argv_and_shell_operators_before_running(tmp_path):
    """ADR-0017 qualification Q1 (live, Mistral Large 4): argvs copied from the run that spent 80 requests on them."""
    from agent_harness.execution import Executor
    from agent_harness.tools import Tools
    root = tmp_path/'ws'; root.mkdir(); (root/'EVIDENCE.md').write_text('## Unresolved behavior\n'); t = Tools(root, Executor(root, 'trusted-local'))
    try:
        for argv, why in ((['grep', '-n", "-e", "^## ",', 'EVIDENCE.md'], 'own array item'), (['grep', '-n', 'E0', 'EVIDENCE.md', '>', '/tmp/h.txt'], 'shell operators'),
                          (['grep', '-n', 'x', 'EVIDENCE.md', '|', 'cut', '-c1-160'], 'shell operators')):
            r = asyncio.run(t.run_command(argv)); assert r.code == 'INVALID_ARGUMENT' and why in r.text, (argv, r.text)
        assert asyncio.run(t.run_command(['sh', '-c', 'grep -n Unresolved EVIDENCE.md | cut -c1-20'])).ok, 'a real shell may use operators'
        if os.name != 'nt':  # POSIX find (Windows find.exe is a text search): its -exec terminator is an argument, not a shell operator
            assert asyncio.run(t.run_command(['find', '.', '-name', '*.md', '-exec', 'grep', '-l', 'Unresolved', '{}', ';'])).ok, 'find -exec ... ; is not a shell operator'
        assert asyncio.run(t.run_command([sys.executable, '-c', 'print("a", "b")'])).ok, 'program text with a two-argument call is one valid item'
        assert 'empty /tmp' not in t.entries['run_command'][0]['description'], 'the sandbox note is only for sandboxed commands'
        ex = Executor(root, 'trusted-local'); ex.mode = 'sandbox'
        sb = Tools(root, ex); d = sb.entries['run_command'][0]['description']; asyncio.run(sb.close())
        assert 'every command starts with an empty /tmp and HOME' in d and 'only the workspace persists' in d, d
    finally: asyncio.run(t.close())
