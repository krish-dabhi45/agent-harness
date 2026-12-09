"""Phase 2 provider gateway tests. Real openai/anthropic SDKs over an in-memory httpx MockTransport (MOCK server,
real SDK parsing). No network, no keys."""
import asyncio, json
import httpx
import pytest
from openai import AsyncOpenAI
from anthropic import AsyncAnthropic
from agent_harness import models
from agent_harness.ide import Service
from agent_harness.kernel import Kernel
from agent_harness.providers import OpenAIChatProvider, error_category
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call, Result, Turn
from test_harness import Scripted

def run(coro): return asyncio.run(coro)
def sse(*events): return ''.join(f'data: {json.dumps(e)}\n\n' for e in events)+'data: [DONE]\n\n'
def chunk(delta=None,finish=None,usage=None):
    return {'id':'c','object':'chat.completion.chunk','created':0,'model':'m','choices':[] if delta is None else [{'index':0,'delta':delta,'finish_reason':finish}],**({'usage':usage} if usage else {})}
def openai_client(handler): return AsyncOpenAI(api_key='test',base_url='http://localhost/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

# --- Chat Completions adapter (OpenAI-compatible servers) --------------------------------------------------------

def test_chat_stream_text_split_tool_json_usage_and_request_shape():
    seen={}
    body=sse(chunk({'role':'assistant','content':'Look'}),chunk({'content':'ing'}),
        chunk({'tool_calls':[{'index':0,'id':'a','type':'function','function':{'name':'read_file','arguments':'{"pa'}}]}),
        chunk({'tool_calls':[{'index':1,'id':'b','type':'function','function':{'name':'list_files','arguments':'{}'}}]}),
        chunk({'tool_calls':[{'index':0,'function':{'arguments':'th":"x.py"}'}}]}),
        chunk({},'tool_calls'),chunk(usage={'prompt_tokens':120,'completion_tokens':30,'total_tokens':150}))
    def handler(req):
        seen.update(json.loads(req.content)); return httpx.Response(200,text=body,headers={'content-type':'text/event-stream'})
    async def case():
        p=OpenAIChatProvider('m',openai_client(handler)); h=p.start('task',[]); events=[]
        t=await p.turn(h,[{'name':'read_file','description':'d','schema':{'type':'object','properties':{}}}],lambda *a:events.append(a))
        assert t.complete and t.text=='Looking' and t.tokens==150 and [c.id for c in t.calls]==['a','b']
        assert t.calls[0].arguments=={'path':'x.py'} and not t.calls[0].error
        assert seen['messages'][0]['role']=='system' and seen['messages'][1]=={'role':'user','content':'task'}
        assert seen['stream'] is True and seen['stream_options']=={'include_usage':True} and seen['tools'][0]['function']['name']=='read_file'
        assert h[-1]['tool_calls'][0]['function']['arguments']=='{"path":"x.py"}' and p.endpoint=='http://localhost/v1'
        p.add_results(h,t.calls,[Result(True,'ok'),Result(False,'no',image={'mime':'image/png','data':'QQ=='},code='NOT_FOUND')])
        assert [m['role'] for m in h[-3:]]==['tool','tool','user'] and h[-3]['tool_call_id']=='a' and json.loads(h[-2]['content'])['code']=='NOT_FOUND'
        assert h[-1]['content'][1]['image_url']['url']=='data:image/png;base64,QQ=='
        assert ('text','Look') in events
        await p.close()
    run(case())

def test_chat_truncated_stream_missing_ids_and_no_usage():
    body=sse(chunk({'tool_calls':[{'index':0,'type':'function','function':{'name':'write_file','arguments':'{"path":"a'}}]}),chunk({},'length'))
    async def case():
        p=OpenAIChatProvider('m',openai_client(lambda r:httpx.Response(200,text=body,headers={'content-type':'text/event-stream'})))
        t=await p.turn(p.start('t',[]),[],lambda *a:None)
        assert not t.complete and t.tokens is None  # truncated: kernel executes nothing; unknown usage stays None
        assert t.calls[0].id.startswith('call_') and t.calls[0].error  # generated id, partial JSON flagged
        await p.close()
    run(case())

def test_kernel_does_not_execute_truncated_chat_tool_call(tmp_path):
    body=sse(chunk({'tool_calls':[{'index':0,'id':'a','type':'function','function':{'name':'write_file','arguments':'{"path":"a.txt","content":"x","expected_sha256":"absent"}'}}]}),chunk({},'length'))
    async def case():
        p=OpenAIChatProvider('m',openai_client(lambda r:httpx.Response(200,text=body,headers={'content-type':'text/event-stream'})))
        s=State(tmp_path/'s.db'); t=Tools(tmp_path)
        try:
            k=Kernel(p,t,s); assert (await k.run(k.create('t')))[0]=='incomplete' and not (tmp_path/'a.txt').exists()
        finally: await t.close(); s.close(); await p.close()
    run(case())

def test_provider_errors_are_categorized_in_run_status(tmp_path):
    async def case():
        p=OpenAIChatProvider('m',openai_client(lambda r:httpx.Response(429,json={'error':{'message':'slow down sk-SECRETSECRETSECRETSECRET'}})))
        s=State(tmp_path/'s.db'); t=Tools(tmp_path)
        try:
            k=Kernel(p,t,s); status,data=await k.run(k.create('t'))
            assert status=='failed' and data['reason'].startswith('provider error: rate_limited (HTTP 429)') and 'SECRET' not in data['reason']
        finally: await t.close(); s.close(); await p.close()
    run(case())
    assert error_category(TimeoutError())==('internal',None)

# --- Model discovery ----------------------------------------------------------------------------------------------

def test_list_models_openai_compatible_and_anthropic_paginated():
    def oai(req):
        assert req.url.path=='/v1/models'
        return httpx.Response(200,json={'object':'list','data':[{'id':'z-model','object':'model','created':0,'owned_by':'org'},{'id':'a-model','object':'model','created':0,'owned_by':'org'}]})
    pages=[]
    def ant(req):
        assert req.url.path=='/v1/models'; after=req.url.params.get('after_id'); pages.append(after)
        page=[{'type':'model','id':'m2','display_name':'M2','created_at':'2026-01-01T00:00:00Z','max_input_tokens':200000,'max_tokens':64000}] if after else \
             [{'type':'model','id':'m1','display_name':'M1','created_at':'2026-01-01T00:00:00Z'}]
        return httpx.Response(200,json={'data':page,'has_more':not after,'first_id':page[0]['id'],'last_id':page[-1]['id']})
    async def case():
        listed=await models.list_models('openai',openai_client(oai))
        assert [m['id'] for m in listed]==['a-model','z-model'] and listed[0]['owned_by']=='org'
        a=AsyncAnthropic(api_key='test',base_url='http://localhost',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(ant)))
        listed=await models.list_models('anthropic',a)
        assert [m['id'] for m in listed]==['m1','m2'] and listed[1]['context']==200000 and listed[1]['max_output']==64000 and listed[1]['limits_source']=='endpoint:max_input_tokens' and pages==[None,'m1']
    run(case())

def test_list_models_failures_are_specific(monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    with pytest.raises(ValueError,match='OPENAI_API_KEY is not configured'): run(models.list_models('openai'))
    async def case():
        with pytest.raises(ValueError,match=r'auth \(HTTP 401\)'):
            await models.list_models('openai',openai_client(lambda r:httpx.Response(401,json={'error':{'message':'bad key'}})))
    run(case())

def test_endpoint_configuration_rules(monkeypatch):
    for k in ('OPENAI_BASE_URL','ANTHROPIC_BASE_URL','AGENT_HARNESS_OPENAI_API'): monkeypatch.delenv(k,raising=False)
    assert models.endpoint('openai')=={'provider':'openai','api':'openai-responses','base_url':'https://api.openai.com/v1'}
    assert models.endpoint('anthropic')['api']=='anthropic'
    monkeypatch.setenv('OPENAI_BASE_URL','http://localhost:11434/v1'); assert models.endpoint('openai')['api']=='openai-chat'
    monkeypatch.setenv('AGENT_HARNESS_OPENAI_API','openai-responses'); assert models.endpoint('openai')['api']=='openai-responses'
    monkeypatch.setenv('AGENT_HARNESS_OPENAI_API','bogus')
    with pytest.raises(ValueError): models.endpoint('openai')
    monkeypatch.delenv('AGENT_HARNESS_OPENAI_API')
    for bad in ('http://example.com/v1','https://user:pw@example.com/v1','https://example.com/v1?key=x','ftp://example.com'):
        monkeypatch.setenv('OPENAI_BASE_URL',bad)
        with pytest.raises(ValueError): models.endpoint('openai')
    monkeypatch.setenv('OPENAI_BASE_URL','https://gateway.example.com/openai/v1/'); assert models.endpoint('openai')=={'provider':'openai','api':'openai-chat','base_url':'https://gateway.example.com/openai/v1'}

def test_service_requires_model_from_endpoint_list(tmp_path):
    async def catalog(provider): return [{'id':'listed-model'}]
    async def case():
        root=tmp_path/'ws'; root.mkdir(); messages=[]
        svc=Service(root,tmp_path/'state',messages.append,lambda *a:Scripted([Turn(text='done')]),catalog=catalog)
        try:
            await svc.handle({'id':1,'op':'models','provider':'openai'}); assert messages[-1]['models']==[{'id':'listed-model'}]
            await svc.handle({'id':2,'op':'start','task':'t','provider':'openai','model':'invented-model'})
            assert not messages[-1]['ok'] and 'not offered' in messages[-1]['error']
            await svc.handle({'id':3,'op':'start','task':'t','provider':'openai','model':'listed-model'}); assert next(m for m in messages if m.get('id')==3)['ok']
            await svc.active
        finally: await svc.close()
    run(case())

# --- Token budget and endpoint pinning ----------------------------------------------------------------------------

class Metered(Scripted):
    max_output=8192; endpoint='https://a.example/v1'
    def __init__(self,turns): super().__init__(turns); self.caps=[]
    async def turn(self,h,specs,emit): self.caps.append(self.max_output); return await super().turn(h,specs,emit)

def test_token_budget_stops_caps_output_and_refuses_unknown_usage(tmp_path):
    async def case():
        s=State(tmp_path/'s.db'); t=Tools(tmp_path); (tmp_path/'a').write_text('a')
        try:
            read=lambda i:Turn([Call(str(i),'read_file',{'path':'a'})],tokens=600)
            p=Metered([read(1),read(2),read(3)]); k=Kernel(p,t,s,max_tokens=1000)
            status,data=await k.run(k.create('t'))
            assert status=='budget_exhausted' and data['tokens_used']==1200 and p.caps==[1000,400]
            p=Metered([Turn([Call('1','read_file',{'path':'a'})])]); k=Kernel(p,t,s,max_tokens=1000)
            status,data=await k.run(k.create('t')); assert status=='blocked' and 'no token usage' in data['reason'] and data['calls']==0
            k=Kernel(Metered([Turn(text='done')]),t,s); status,data=await k.run(k.create('t'))
            assert status=='unverified' and data['tokens_unknown_turns']==1 and data['tokens_used']==0
        finally: await t.close(); s.close()
    run(case())

def test_resume_refuses_changed_endpoint(tmp_path):
    async def case():
        s=State(tmp_path/'s.db'); t=Tools(tmp_path); (tmp_path/'a').write_text('a')
        turns=[Turn([Call('1','read_file',{'path':'a'})],tokens=1),Turn(text='done',tokens=1)]
        try:
            k=Kernel(Metered(turns),t,s); rid=k.create('t'); assert (await k.run(rid,pause_after_turns=1))[0]=='paused'
            other=Metered(turns); other.endpoint='https://b.example/v1'
            with pytest.raises(ValueError,match='endpoint changed'): await Kernel(other,t,s).run(rid)
        finally: await t.close(); s.close()
    run(case())
