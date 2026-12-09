"""Compaction foundation acceptance tests. Real files, SQLite, artifacts and SDK parsing; providers are MOCK HTTP servers
(real openai/anthropic SDKs over httpx.MockTransport) or the scripted MOCK fixture model. No live provider calls."""
import asyncio, base64, hashlib, json, sqlite3
from pathlib import Path
import httpx
import pytest
from openai import AsyncOpenAI
from anthropic import AsyncAnthropic
from agent_harness import state as state_mod
from agent_harness.kernel import Kernel
from agent_harness.providers import SYSTEM, AnthropicProvider, FixtureProvider, OpenAIProvider
from agent_harness.state import ArtifactError, State, StaleContext
from agent_harness.tools import Tools, schema
from agent_harness.types import Call, Result

def run(coro): return asyncio.run(coro)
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
            pruned=[h for h in data['history'] if h.get('role')=='tool' and 'history_get(seq=' in h['text']]
            seq=int(pruned[0]['text'].split('history_get(seq=')[1].split(')')[0])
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
                if off>=pg['total_chars']: break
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
            # c2 ⊂ c3 (same revision); c3 == c4 (same range and output); c4 precedes the revision change, so it stays.
            assert k._redundant_reads(rid)=={'c2','c3'}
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
            assert 'history_get(seq=' in last[2]['output'] and 'history_get(seq=' not in last[4]['output']  # older pruned, latest intact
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
            budget=200000-8192-10000; edit={'type':'compact_20260112','trigger':{'type':'input_tokens','value':int(0.75*budget)},'pause_after_compaction':True}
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
