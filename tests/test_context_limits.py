"""Context-window discovery, budgeting, compaction and overflow recovery. Real SDKs over MockTransport (MOCK server);
scripted MOCK model for kernel runs. No network, no keys."""
import asyncio, json
import httpx
import openai
from agent_harness import models
from agent_harness.ide import Service
from agent_harness.kernel import Kernel
from agent_harness.providers import AnthropicProvider, OpenAIChatProvider, OpenAIProvider, FixtureProvider, is_context_overflow
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call, Result, Turn
from test_phase2_providers import openai_client

def run(coro): return asyncio.run(coro)

def test_limits_read_each_servers_fields():
    assert models.limits({'id':'x','created':0,'object':'model','owned_by':'openai'})=={}  # OpenAI: nothing published
    assert models.limits({'max_input_tokens':200000,'max_tokens':64000})=={'context':200000,'max_output':64000,'limits_source':'endpoint:max_input_tokens'}
    assert models.limits({'context_length':8192,'top_provider':{'max_completion_tokens':4096}})=={'context':8192,'max_output':4096,'limits_source':'endpoint:context_length'}
    assert models.limits({'max_model_len':32768})=={'context':32768,'limits_source':'endpoint:max_model_len'}
    assert models.limits({'context_window':1048576,'max_output_tokens':393216})['max_output']==393216
    assert models.limits({'context_window':True,'max_model_len':0,'context_length':None})=={}  # bools/zero/null ignored

def test_list_models_keeps_server_specific_limit_fields():
    def handler(req):
        return httpx.Response(200,json={'object':'list','data':[{'id':'qwen','object':'model','created':0,'owned_by':'vllm','max_model_len':32768},
            {'id':'gpt-x','object':'model','created':0,'owned_by':'openai'}]})
    listed=run(models.list_models('openai',openai_client(handler)))
    assert listed==[{'id':'gpt-x','owned_by':'openai'},{'id':'qwen','owned_by':'vllm','context':32768,'limits_source':'endpoint:max_model_len'}]

def _service(tmp_path,offered,provider_factory):
    root=tmp_path/'ws'; root.mkdir(exist_ok=True); messages=[]
    async def catalog(name,refresh=False): return offered
    return Service(root,tmp_path/'state',messages.append,provider_factory,catalog=catalog),messages

class Named(FixtureProvider):
    name='openai'
    def __init__(self,model,turns): self.model=model; self.turns=turns; self.max_output=8192

def test_service_resolves_endpoint_operator_and_assumed_limits(tmp_path):
    offered=[{'id':'big','context':200000,'max_output':64000,'limits_source':'endpoint:max_input_tokens'},{'id':'bare'}]
    async def case():
        svc,messages=_service(tmp_path,offered,lambda p,m:Named(m,[Turn(text='done')]))
        try:
            start={'op':'start','task':'t','provider':'openai'}
            for i,(extra,expected) in enumerate([({'model':'big'},{'window':200000,'max_output':64000,'source':'endpoint:max_input_tokens'}),
                    ({'model':'bare'},{'window':models.DEFAULT_CONTEXT,'max_output':None,'source':'assumed_default'}),
                    ({'model':'bare','context_window':32768,'max_output':4096},{'window':32768,'max_output':4096,'source':'operator'})]):
                await svc.handle({'id':i,**start,**extra}); r=next(m for m in messages if m.get('id')==i)
                assert r['ok'] and {k:r['context'][k] for k in expected}==expected,r; await svc.active
            await svc.handle({'id':9,**start,'model':'bare','context_window':10}); assert messages[-1]['ok'] is False
        finally: await svc.close()
    run(case())

def _fixture(tmp_path,turns):
    f=tmp_path/'fixture.json'; f.write_text(json.dumps(turns)); return FixtureProvider(str(f))

def test_compaction_elides_old_tool_output_and_keeps_latest(tmp_path):
    async def case():
        root=tmp_path/'ws'; root.mkdir(); (root/'big.txt').write_text('line of text\n'*400)
        read=lambda i:{'calls':[{'id':str(i),'name':'read_file','arguments':{'path':'big.txt','end':400}}]}
        p=_fixture(tmp_path,[read(1),read(2),read(3),{'text':'done'}]); p.max_output=1000
        s=State(tmp_path/'s.db'); t=Tools(root); events=[]
        try:
            k=Kernel(p,t,s,context={'window':8000,'max_output':None,'source':'test'},emit=lambda *a:events.append(a))
            status,data=await k.run(k.create('read it'))
            assert status=='unverified' and data['compactions']
            tool=[h for h in data['history'] if h.get('role')=='tool']
            assert 'pruned by harness' not in tool[-1]['text'] and all('history_get(seq=' in h['text'] for h in tool[:-1])  # latest result intact
            assert data['history'][0]=={'role':'user','content':'read it'}  # task never elided
            assert any(e[0]=='compaction' for e in events)
        finally: await t.close(); s.close()
    run(case())

def test_blocked_when_nothing_can_be_compacted(tmp_path):
    async def case():
        p=_fixture(tmp_path,[{'text':'never called'}]); p.max_output=1000
        s=State(tmp_path/'s.db'); t=Tools(tmp_path)
        try:
            k=Kernel(p,t,s,context={'window':4000,'max_output':None,'source':'endpoint:max_model_len'})
            status,data=await k.run(k.create('x'*20000))
            assert status=='paused' and data['code']=='CONTEXT_BUDGET_EXHAUSTED' and 'endpoint:max_model_len' in data['reason'] and data['turns']==0
        finally: await t.close(); s.close()
    run(case())

def overflow(msg='This model\'s maximum context length is 8192 tokens. However, your messages resulted in 9000 tokens.'):
    return openai.BadRequestError(msg,response=httpx.Response(400,request=httpx.Request('POST','http://localhost/v1/chat/completions')),body=None)

class Overflowing(FixtureProvider):
    def __init__(self,path,fail): super().__init__(path); self.fail=fail; self.max_output=100
    async def turn(self,history,tools,emit):
        if self.fail: self.fail-=1; raise overflow()
        return await super().turn(history,tools,emit)

def test_overflow_rejection_compacts_once_retries_and_learns_window(tmp_path):
    async def case():
        root=tmp_path/'ws'; root.mkdir(); (root/'big.txt').write_text('x'*3000)
        f=tmp_path/'f.json'; f.write_text(json.dumps([{'calls':[{'id':'1','name':'read_file','arguments':{'path':'big.txt'}}]},
            {'calls':[{'id':'2','name':'read_file','arguments':{'path':'big.txt'}}]},{'text':'done'}]))
        s=State(tmp_path/'s.db'); t=Tools(root)
        try:
            p=Overflowing(str(f),0); k=Kernel(p,t,s,context={'window':models.DEFAULT_CONTEXT,'max_output':None,'source':'assumed_default'})
            rid=k.create('t'); await k.run(rid,pause_after_turns=2)
            p.fail=1; status,data=await k.run(rid)
            assert status=='unverified' and data['context']['source']=='observed_overflow' and data['context']['window']<models.DEFAULT_CONTEXT
            assert data['compactions'] and 'overflow_retry' not in data
            # Rejected again after compacting -> blocked, no third attempt.
            p2=Overflowing(str(f),0); k2=Kernel(p2,t,s,context={'window':models.DEFAULT_CONTEXT,'max_output':None,'source':'assumed_default'})
            rid=k2.create('t'); await k2.run(rid,pause_after_turns=2)
            p2.fail=2; status,data=await k2.run(rid)
            assert status=='paused' and data['code']=='CONTEXT_BUDGET_EXHAUSTED' and 'too long again' in data['reason'] and p2.fail==0
            # Rejected on the first request with nothing to compact -> blocked with the context reason, no blind retry.
            p3=Overflowing(str(f),1); k3=Kernel(p3,t,s,context=None)
            status,data=await k3.run(k3.create('t'))
            assert status=='paused' and data['code']=='CONTEXT_BUDGET_EXHAUSTED' and data['context']['window']>len('t')
        finally: await t.close(); s.close()
    run(case())

def test_overflow_detection_is_specific():
    assert is_context_overflow(overflow())
    assert is_context_overflow(overflow('prompt is too long: 210000 tokens > 200000 maximum'))
    assert not is_context_overflow(overflow('Invalid schema for function read_file'))
    assert not is_context_overflow(ValueError('maximum context length'))  # only SDK errors

def test_prune_policies_by_provider_format():
    r=OpenAIProvider('m',client=object()); h=r.start('task',[])
    h+= [{'type':'reasoning','encrypted_content':'opaque'},{'type':'function_call','call_id':'a','name':'n','arguments':'{}'}]
    r.add_results(h,[Call('a','n',{})],[Result(True,'old',{'mime':'image/png','data':'AAAA'})])
    h+= [{'type':'function_call','call_id':'b','name':'n','arguments':'{}'}]; r.add_results(h,[Call('b','n',{})],[Result(True,'new')])
    cands,why=r.prunable(h); assert why is None and [c[0] for c in cands]==[3,4]  # latest result (pos 6) and task never candidates
    new=r.prune(h,{3:'P',4:'P'}); assert new[3]['output']=='P' and new[4]['content'][1]=={'type':'input_text','text':'P'}
    assert new[1] is h[1] and h[3]['output']!='P' and r.pairs_error(new) is None  # non-mutating, reasoning untouched
    r.native_floor=4; assert [c[0] for c in r.prunable(h)[0]]==[4]  # compacted window head is never pruned
    a=AnthropicProvider('m',client=object()); h=a.start('task',[])
    for cid in ('a','b'):
        h.append({'role':'assistant','content':[{'type':'tool_use','id':cid,'name':'n','input':{}}]}); a.add_results(h,[Call(cid,'n',{})],[Result(True,cid)])
    assert [c for c in a.prunable(h)[0]]==[(2,['a'])]
    new=a.prune(h,{2:'P'}); assert new[2]['content'][0]['content']==[{'type':'text','text':'P'}] and new[2]['content'][0]['tool_use_id']=='a'
    assert a.pairs_error(new) is None and a.pairs_error(new[:2]+new[3:]) is not None
    h[1]['content'].insert(0,{'type':'thinking','thinking':'t','signature':'s'})
    assert a.prunable(h)==([],'thinking blocks present; client-side edits are not safe')
    c=OpenAIChatProvider('m',client=object()); h=c.start('task',[])
    for cid in ('a','b'):
        h.append({'role':'assistant','content':None,'tool_calls':[{'id':cid}]}); c.add_results(h,[Call(cid,'n',{})],[Result(True,cid)])
    assert c.prunable(h)[0]==[(2,['a'])] and c.prune(h,{2:'P'})[2]['content']=='P' and c.pairs_error(h) is None

def test_service_remembers_window_learned_from_overflow(tmp_path):
    f=tmp_path/'f.json'; f.write_text(json.dumps([{'text':'done'}]))
    class Named2(Overflowing):
        name='openai'
        def __init__(self,model): super().__init__(str(f),1); self.model=model
    async def case():
        offered=[{'id':'bare'}]
        svc,messages=_service(tmp_path,offered,lambda p,m:Named2(m))
        try:
            svc.model_cache['openai']=offered
            await svc.handle({'id':1,'op':'start','task':'t','provider':'openai','model':'bare'}); await svc.active
            assert offered[0]['limits_source']=='observed_overflow' and offered[0]['context']<models.DEFAULT_CONTEXT
        finally: await svc.close()
    run(case())
