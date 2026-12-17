# Phase 2 provider gateway tests. Real openai/anthropic SDKs over an in-memory httpx MockTransport (MOCK server,
# real SDK parsing). No network, no keys.
import asyncio
import json
import httpx
import pytest
from openai import AsyncOpenAI
from anthropic import AsyncAnthropic
from agent_harness import providers
from agent_harness.ide import Service
from agent_harness.kernel import Kernel
from agent_harness.providers import AnthropicProvider
from agent_harness.providers import OpenAIChatProvider
from agent_harness.providers import OpenAIProvider
from agent_harness.providers import error_category
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call
from agent_harness.types import Result
from agent_harness.types import Turn
from test_core import DONE
from test_core import oai_response
from test_core import sse as compaction_sse
from test_core import Scripted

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

def test_a_reply_cut_off_while_reasoning_leaves_no_empty_assistant_message(tmp_path):
    """ADR-0017 qualification Q2 (live, Mistral Large 4): 8192 output tokens of reasoning, no text and no call, finish 'length';
    the empty assistant message the adapter recorded made the next request fail with HTTP 400. Now the output-limit note follows
    the last tool result directly and the conversation continues."""
    bodies=iter([sse(chunk({'reasoning_content':'thinking'}),chunk({},'length'),chunk(usage={'prompt_tokens':10,'completion_tokens':8192,'total_tokens':8202})),
                 sse(chunk({'content':'done'}),chunk({},'stop'),chunk(usage={'prompt_tokens':20,'completion_tokens':1,'total_tokens':21}))])
    sent=[]
    def handler(req): sent.append(json.loads(req.content)['messages']); return httpx.Response(200,text=next(bodies),headers={'content-type':'text/event-stream'})
    async def case():
        p=OpenAIChatProvider('m',openai_client(handler)); s=State(tmp_path/'s.db'); t=Tools(tmp_path)
        try:
            k=Kernel(p,t,s); st,data=await k.run(k.create('t'))
            assert st=='unverified' and data['last_text']=='done'
            assert not any(m['role']=='assistant' and m.get('content') is None and not m.get('tool_calls') for m in sent[1])
            assert [m['role'] for m in sent[1]][-2:]==['user','user'] and 'cut off at the output limit' in sent[1][-1]['content']
        finally: await t.close(); s.close(); await p.close()
    run(case())

def test_assistant_reasoning_field_is_added_only_when_configured(monkeypatch):
    """IFM answers HTTP 422 to a second message unless every assistant message carries a reasoning field."""
    sent=[]
    def handler(req): sent.append(json.loads(req.content)['messages']); return httpx.Response(200,text=sse(chunk({'content':'x'}),chunk({},'stop')),headers={'content-type':'text/event-stream'})
    hist=[{'role':'user','content':'hi'},{'role':'assistant','content':'Hi!'},{'role':'user','content':'hello'}]
    async def case(field):
        monkeypatch.delenv('AGENT_HARNESS_ASSISTANT_REASONING_FIELD',raising=False)
        if field: monkeypatch.setenv('AGENT_HARNESS_ASSISTANT_REASONING_FIELD',field)
        p=OpenAIChatProvider('m',openai_client(handler)); await p.turn(hist,[],lambda *a:None); await p.close()
    run(case(None)); run(case('reasoning'))
    assert 'reasoning' not in sent[0][2] and sent[1][2]['reasoning']=='' and 'reasoning' not in sent[1][1] and 'reasoning' not in hist[1]

def test_a_cut_off_tool_call_is_sent_with_valid_arguments():
    """Live NVIDIA: a reply cut at the output limit left '{"argv": ' as tool-call arguments; every later request got HTTP 400."""
    sent=[]
    def handler(req): sent.append(json.loads(req.content)['messages']); return httpx.Response(200,text=sse(chunk({'content':'x'}),chunk({},'stop')),headers={'content-type':'text/event-stream'})
    hist=[{'role':'user','content':'hi'},{'role':'assistant','content':None,'tool_calls':[{'id':'a','type':'function','function':{'name':'run_command','arguments':'{"argv": '}}]},
          {'role':'tool','tool_call_id':'a','content':'Not executed'}]
    async def case():
        p=OpenAIChatProvider('m',openai_client(handler)); await p.turn(hist,[],lambda *a:None); await p.close()
    run(case())
    assert sent[0][2]['tool_calls'][0]['function']['arguments']=='{}' and hist[1]['tool_calls'][0]['function']['arguments']=='{"argv": ', 'the journal keeps what the model sent'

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
        listed=await providers.list_models('openai',openai_client(oai))
        assert [m['id'] for m in listed]==['a-model','z-model'] and listed[0]['owned_by']=='org'
        a=AsyncAnthropic(api_key='test',base_url='http://localhost',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(ant)))
        listed=await providers.list_models('anthropic',a)
        assert [m['id'] for m in listed]==['m1','m2'] and listed[1]['context']==200000 and listed[1]['max_output']==64000 and listed[1]['limits_source']=='endpoint:max_input_tokens' and pages==[None,'m1']
    run(case())

def test_list_models_failures_are_specific(monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    with pytest.raises(ValueError,match='OPENAI_API_KEY is not configured'): run(providers.list_models('openai'))
    async def case():
        with pytest.raises(ValueError,match=r'auth \(HTTP 401\)'):
            await providers.list_models('openai',openai_client(lambda r:httpx.Response(401,json={'error':{'message':'bad key'}})))
    run(case())

def test_endpoint_configuration_rules(monkeypatch):
    for k in ('OPENAI_BASE_URL','ANTHROPIC_BASE_URL','AGENT_HARNESS_OPENAI_API'): monkeypatch.delenv(k,raising=False)
    assert providers.endpoint('openai')=={'provider':'openai','api':'openai-responses','base_url':'https://api.openai.com/v1'}
    assert providers.endpoint('anthropic')['api']=='anthropic'
    monkeypatch.setenv('OPENAI_BASE_URL','http://localhost:11434/v1'); assert providers.endpoint('openai')['api']=='openai-chat'
    monkeypatch.setenv('AGENT_HARNESS_OPENAI_API','openai-responses'); assert providers.endpoint('openai')['api']=='openai-responses'
    monkeypatch.setenv('AGENT_HARNESS_OPENAI_API','bogus')
    with pytest.raises(ValueError): providers.endpoint('openai')
    monkeypatch.delenv('AGENT_HARNESS_OPENAI_API')
    for bad in ('http://example.com/v1','https://user:pw@example.com/v1','https://example.com/v1?key=x','ftp://example.com'):
        monkeypatch.setenv('OPENAI_BASE_URL',bad)
        with pytest.raises(ValueError): providers.endpoint('openai')
    monkeypatch.setenv('OPENAI_BASE_URL','https://gateway.example.com/openai/v1/'); assert providers.endpoint('openai')=={'provider':'openai','api':'openai-chat','base_url':'https://gateway.example.com/openai/v1'}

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


# ── prompt caching (formerly test_prompt_caching.py) ──
# Prompt caching request shapes (real SDKs, mock HTTP; not live). Official endpoints get the SDK-supported caching
# parameters; any other base URL gets none. Cache hit rates need live runs and are not claimed here.
def openai(base):
    log = []
    def handler(req):
        log.append(json.loads(req.content))
        r = oai_response([DONE]); body = r.text.replace('"cached_tokens": 0', '"cached_tokens": 7')
        return httpx.Response(200, text=body, headers={'content-type': 'text/event-stream'})
    return log, AsyncOpenAI(api_key='k', base_url=base, max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

def anthropic(base):
    log = []
    def handler(req):
        log.append(json.loads(req.content))
        msg = {'id': 'm', 'type': 'message', 'role': 'assistant', 'model': 'm', 'content': [], 'stop_reason': None, 'stop_sequence': None,
               'usage': {'input_tokens': 20, 'output_tokens': 0, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 1500}}
        ev = [{'type': 'message_start', 'message': msg}, {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
              {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': 'done'}}, {'type': 'content_block_stop', 'index': 0},
              {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn', 'stop_sequence': None}, 'usage': {'output_tokens': 3}}, {'type': 'message_stop'}]
        return httpx.Response(200, text=compaction_sse(ev), headers={'content-type': 'text/event-stream'})
    return log, AsyncAnthropic(api_key='k', base_url=base, max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

def test_official_endpoints_get_caching_parameters_and_others_do_not(tmp_path):
    async def case():
        out = {}
        for name, make, cls, base in (('openai', openai, OpenAIProvider, 'https://api.openai.com/v1'), ('openai-other', openai, OpenAIProvider, 'https://gateway.example.com/v1'),
                                      ('anthropic', anthropic, AnthropicProvider, 'https://api.anthropic.com'), ('anthropic-other', anthropic, AnthropicProvider, 'https://proxy.example.com')):
            ws = tmp_path/name; ws.mkdir()
            log, client = make(base); p = cls('model-from-endpoint-list', client)
            s = State(tmp_path/f'{name}.db'); t = Tools(ws, allow_write=False)
            try:
                k = Kernel(p, t, s); rid = k.create('say done'); status, data = await k.run(rid)
                out[name] = (log[0], rid, data)
            finally: await t.close(); s.close(); await p.close()
        body, rid, data = out['openai']
        assert body['prompt_cache_key'] == rid and 'prompt_cache_options' not in body
        assert 'prompt_cache_key' not in out['openai-other'][0]
        body, _, data = out['anthropic']
        assert body['cache_control'] == {'type': 'ephemeral'}
        assert 'cache_control' not in out['anthropic-other'][0]
    asyncio.run(case())

def test_usage_reports_cached_tokens(tmp_path):
    async def case():
        _, oc = openai('https://api.openai.com/v1'); _, ac = anthropic('https://api.anthropic.com')
        o = OpenAIProvider('m', oc); a = AnthropicProvider('m', ac); o.cache_key = a.cache_key = 'run-1'
        try:
            to = await o.turn(o.start('hi', []), [], lambda *x: None)
            ta = await a.turn(a.start('hi', []), [], lambda *x: None)
        finally: await o.close(); await a.close()
        assert to.usage['input_tokens_details']['cached_tokens'] == 7
        assert ta.usage['cache_read_input_tokens'] == 1500 and ta.tokens == 20+3+1500
    asyncio.run(case())


# ═══ test_compatible_endpoint.py ═══
# ADR-0013: an OpenAI-compatible Chat Completions endpoint with documented request limits (NVIDIA-hosted
# thinkingmachines/inkling-2-small: four image parts per request including history, reasoning_effort, max_tokens including
# reasoning, usage details, final usage chunk with empty choices). Real openai SDK over an in-memory httpx MockTransport
# (MOCK server, real SDK parsing); the mock enforces the documented 422 image rule. No network, no keys.
import re
import struct
import zlib
from agent_harness.providers import breakdown

MODEL = 'thinkingmachines/inkling-2-small'
def chunk_compatible_endpoint(delta=None, finish=None, usage=None):
    return {'object':'chat.completion.chunk','choices':[] if delta is None else [{'index':0,'delta':delta,'finish_reason':finish}],**({'usage':usage} if usage else {})}
def usage(p, c, r=None, cached=None):
    return {'prompt_tokens':p,'completion_tokens':c,'total_tokens':p+c,**({'completion_tokens_details':{'reasoning_tokens':r}} if r is not None else {}),
            **({'prompt_tokens_details':{'cached_tokens':cached}} if cached is not None else {})}
def client(handler): return AsyncOpenAI(api_key='test',base_url='http://localhost/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
def stream(body): return httpx.Response(200,text=body,headers={'content-type':'text/event-stream'})
def png():
    c = lambda t, d: struct.pack('>I', len(d))+t+d+struct.pack('>I', zlib.crc32(t+d))
    return b'\x89PNG\r\n\x1a\n'+c(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))+c(b'IDAT', zlib.compress(b'\x00\xff\x00\x00'))+c(b'IEND', b'')
def image_parts(messages): return [p for m in messages if isinstance(m.get('content'), list) for p in m['content'] if p.get('type') == 'image_url']

def test_reasoning_stream_tool_continuation_and_usage_without_double_counting():
    sent = []
    first = sse(chunk_compatible_endpoint({'role':'assistant','reasoning_content':'Need the file. '}), chunk_compatible_endpoint({'reasoning_content':'Read it.'}),
        chunk_compatible_endpoint({'tool_calls':[{'index':0,'id':'a','type':'function','function':{'name':'read_file','arguments':'{"pa'}}]}),
        chunk_compatible_endpoint({'tool_calls':[{'index':0,'function':{'arguments':'th":"x.py"}'}}]}), chunk_compatible_endpoint({},'tool_calls'),
        chunk_compatible_endpoint(usage=usage(1000, 300, r=250, cached=600)))  # documented: the final usage event can have an empty choices array
    second = sse(chunk_compatible_endpoint({'reasoning_content':'Done.'}), chunk_compatible_endpoint({'content':'It adds.'}), chunk_compatible_endpoint({},'stop'), chunk_compatible_endpoint(usage=usage(1400, 50, r=20)))
    def handler(req):
        sent.append(json.loads(req.content)); return stream([first, second][len(sent)-1])
    async def case():
        p = OpenAIChatProvider(MODEL, client(handler), max_output=4096); p.reasoning_effort = 'low'; h = p.start('task', [])
        spec = [{'name':'read_file','description':'d','schema':{'type':'object','properties':{}}}]
        t = await p.turn(h, spec, lambda *a: None)
        assert t.complete and t.text == '' and t.calls[0].arguments == {'path':'x.py'} and t.tokens == 1300
        p.add_results(h, t.calls, [Result(True, 'def add(a,b): return a+b')])
        t2 = await p.turn(h, spec, lambda *a: None)
        assert t2.text == 'It adds.' and t2.tokens == 1450
        await p.close()
        return t, t2
    t, t2 = run(case())
    for body in sent:
        assert body['model'] == MODEL and body['reasoning_effort'] == 'low' and body['stream'] is True and body['stream_options'] == {'include_usage':True}
        assert body['max_tokens'] == 4096, 'the adapter cap is sent, never the 131072 model maximum'
        assert all('reasoning_content' not in m for m in body['messages']), 'reasoning text is not echoed back'
    cont = sent[1]['messages']
    assert cont[-2]['tool_calls'][0]['id'] == 'a' and cont[-1] == {'role':'tool','tool_call_id':'a','content':json.dumps({'ok':True,'code':'','text':'def add(a,b): return a+b'})}
    assert breakdown(t.usage) == {'input':1000,'output':300,'reasoning':250,'cached':600}

def test_usage_breakdown_per_api_and_unknown_stays_unknown():
    assert breakdown({'prompt_tokens':10,'completion_tokens':5}) == {'input':10,'output':5,'reasoning':None,'cached':None}
    assert breakdown({'input_tokens':10,'output_tokens':5,'input_tokens_details':{'cached_tokens':4},'output_tokens_details':{'reasoning_tokens':2}}) == \
        {'input':10,'output':5,'reasoning':2,'cached':4}
    assert breakdown({'input_tokens':3,'output_tokens':5,'cache_read_input_tokens':1500,'cache_creation_input_tokens':20}) == {'input':1523,'output':5,'reasoning':None,'cached':1500}
    assert breakdown({}) == breakdown({'fixture':True}) == {'input':None,'output':None,'reasoning':None,'cached':None}

def test_total_tokens_above_prompt_plus_completion_is_billed():
    body = sse(chunk_compatible_endpoint({'content':'ok'}), chunk_compatible_endpoint({},'stop'), chunk_compatible_endpoint(usage={'prompt_tokens':100,'completion_tokens':10,'total_tokens':400}))
    async def case():
        p = OpenAIChatProvider(MODEL, client(lambda r: stream(body))); t = await p.turn(p.start('t', []), [], lambda *a: None); await p.close(); return t
    assert run(case()).tokens == 400

def test_image_limit_keeps_user_image_and_newest_tool_images(tmp_path):
    """Five screenshots over five turns plus one attached image: the server (documented rule) rejects >4 image parts with 422."""
    for i in range(1, 6): (tmp_path/f'shot{i}.png').write_bytes(png())  # five screens (an identical re-read would be REPEATED)
    sent = []
    def handler(req):
        body = json.loads(req.content); sent.append(body)
        if len(image_parts(body['messages'])) > 4: return httpx.Response(422, json={'error':{'message':'combined four-image request limit'}})
        n = len(sent)
        if n <= 5: return stream(sse(chunk_compatible_endpoint({'tool_calls':[{'index':0,'id':f'c{n}','type':'function','function':{'name':'read_image','arguments':json.dumps({'path':f'shot{n}.png'})}}]}),
                                     chunk_compatible_endpoint({},'tool_calls'), chunk_compatible_endpoint(usage=usage(2000*n, 20))))
        return stream(sse(chunk_compatible_endpoint({'content':'done'}), chunk_compatible_endpoint({},'stop'), chunk_compatible_endpoint(usage=usage(9000, 5))))
    async def case():
        s = State(tmp_path/'s.db'); t = Tools(tmp_path); p = OpenAIChatProvider(MODEL, client(handler)); events = []
        try:
            k = Kernel(p, t, s, context={'window':1_048_576,'max_output':None,'source':'operator','max_images':4}, emit=lambda *e: events.append(e))
            attached = {'mime':'image/png','data':__import__('base64').b64encode(png()).decode()}
            rid = k.create('describe these screens', [attached]); status, data = await k.run(rid)
            return status, data, events, s.transcript(rid, 0, 200), s, rid
        finally: await t.close(); await p.close()
    status, data, events, transcript, s, rid = run(case())
    assert status == 'unverified' and len(sent) == 6, (status, data.get('reason'))
    for body in sent:
        parts = image_parts(body['messages'])
        assert len(parts) <= 4 and body['messages'][1]['content'][1]['type'] == 'image_url', 'user-attached image is never replaced'
    last = sent[-1]['messages']
    kept = [m['content'][0]['text'] for m in last if m['role'] == 'user' and isinstance(m['content'], list) and m['content'][0]['text'].startswith('Image artifact')]
    assert len(image_parts(last)) == 4 and [x for x in kept if any(p.get('type') == 'image_url' for m in last if isinstance(m.get('content'), list) and m['content'][0].get('text') == x for p in m['content'])] == \
        ['Image artifact from tool call c3', 'Image artifact from tool call c4', 'Image artifact from tool call c5']
    placeholder = next(p['text'] for m in last if isinstance(m.get('content'), list) for p in m['content'] if 'image replaced by harness' in p.get('text', ''))
    seq = int(re.search(r'history_get\(seq=(\d+)\)', placeholder).group(1))
    original = s.transcript_item(rid, seq)[1]
    sha = re.search(r'ah-artifact:([0-9a-f]{64})', original).group(1)
    assert s.artifacts.get(sha)[0] == png(), 'the original screenshot stays stored and addressable'
    assert [e[1]['replaced'] for e in events if e[0] == 'image_limit'] == [1, 1]
    s.close()

def test_strict_reservation_never_sends_a_request_that_cannot_fit(tmp_path):
    async def case():
        s = State(tmp_path/'s.db'); t = Tools(tmp_path); (tmp_path/'a').write_text('a')
        try:
            p = Metered([Turn([Call('1','read_file',{'path':'a'})], tokens=48_000), Turn(text='never sent')])
            k = Kernel(p, t, s, max_tokens=50_000, strict_tokens=True); rid = k.create('t')
            est = k._estimate(s.load(rid)[1])
            status, data = await k.run(rid)
            assert p.caps == [min(8192, 50_000-est)] and data['reservation']['input_basis'] == 'estimate'
            assert status == 'budget_exhausted' and 'not sent' in data['reason'] and data['tokens_used'] == 48_000 and 'budget_overshoot' not in data
            # A provider count API is consulted when the estimate does not fit; its exact count is used and labelled.
            class Counted(Metered):
                async def count_tokens(self, history, tools): return 100
            p = Counted([Turn(text='done', tokens=300)]); k = Kernel(p, t, s, max_tokens=400, strict_tokens=True); rid = k.create('t')
            assert k._estimate(s.load(rid)[1]) >= 400, 'the character estimate alone would refuse this request'
            status, data = await k.run(rid)
            assert status == 'unverified' and p.caps == [300] and data['reservation'] == {'turn':0,'input':100,'input_basis':'exact','output':300,'remaining':400,'budget':'message token budget of 400'}
            # Without strict reservation the documented ADR-0006 overshoot is possible, and it is recorded.
            p = Metered([Turn(text='done', tokens=1500)]); k = Kernel(p, t, s, max_tokens=1000)
            status, data = await k.run(k.create('t')); assert data['budget_overshoot'] == 500
            assert data['token_breakdown']['unreported'] == {'input':1,'output':1,'reasoning':1,'cached':1}
        finally: await t.close(); s.close()
    run(case())

def test_service_settings_for_the_compatible_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://integrate.api.nvidia.com/v1'); monkeypatch.delenv('AGENT_HARNESS_OPENAI_API', raising=False)
    assert providers.endpoint('openai')['api'] == 'openai-chat', 'a non-OpenAI host uses Chat Completions, never Responses compaction'
    async def catalog(provider): return [{'id':MODEL}]
    body = sse(chunk_compatible_endpoint({'content':'done'}), chunk_compatible_endpoint({},'stop'), chunk_compatible_endpoint(usage=usage(10, 1)))
    async def case():
        root = tmp_path/'ws'; root.mkdir(); msgs = []
        svc = Service(root, tmp_path/'state', msgs.append, lambda prov, m: OpenAIChatProvider(m, client(lambda r: stream(body))), catalog=catalog)
        reply = lambda i: next(m for m in msgs if m.get('id') == i)
        try:
            base = {'op':'start','task':'t','provider':'openai'}
            for i, model in enumerate(('inkling-2-small', 'ThinkingMachines/Inkling-2-Small')):
                await svc.handle({'id':i, **base, 'model':model}); assert not reply(i)['ok'] and 'not offered' in reply(i)['error'], 'exact model id only'
            await svc.handle({'id':5, **base, 'model':MODEL, 'context_window':1_048_576, 'max_images':4, 'reasoning_effort':'low', 'max_tokens':131072, 'strict_tokens':True})
            r = reply(5); assert r['ok'], r
            assert {k: r['context'][k] for k in ('window','max_images','reasoning_effort','native')} == {'window':1_048_576,'max_images':4,'reasoning_effort':'low','native':False}
            await svc.active
            data = svc.state.load(r['run_id'])[1]; assert data['budgets']['strict_tokens'] is True and data['budgets']['max_tokens'] == 131072
            for i, bad in ((6, {'strict_tokens':True}), (7, {'reasoning_effort':'High; rm'}), (8, {'max_images':-1})):
                await svc.handle({'id':i, **base, 'model':MODEL, **bad}); assert not reply(i)['ok'], bad
            await svc.handle({'id':9, 'op':'resume', 'run_id':r['run_id'], 'provider':'openai', 'model':MODEL, 'max_images':8}); assert not reply(9)['ok']
        finally: await svc.close()
    run(case())

def test_settings_refused_for_adapters_without_them(tmp_path):
    async def catalog(provider): return [{'id':'m'}]
    async def case():
        root = tmp_path/'ws'; root.mkdir(); msgs = []
        svc = Service(root, tmp_path/'state', msgs.append, lambda *a: Metered([Turn(text='done')]), catalog=catalog)
        try:
            for i, k in enumerate(({'max_images':4}, {'reasoning_effort':'low'})):
                await svc.handle({'id':i, 'op':'start', 'task':'t', 'provider':'openai', 'model':'m', **k})
                assert not msgs[-1]['ok'] and 'only by the openai-chat adapter' in msgs[-1]['error']
        finally: await svc.close()
    run(case())

def test_output_limit_cut_is_reported_as_such():
    body = sse(chunk_compatible_endpoint({'content':'<html>'}), chunk_compatible_endpoint({},'length'), chunk_compatible_endpoint(usage=usage(100, 2048)))
    async def case(tmp):
        from pathlib import Path
        s = State(Path(tmp)/'s.db'); t = Tools(Path(tmp)); p = OpenAIChatProvider(MODEL, client(lambda r: stream(body)), max_output=2048)
        try: k = Kernel(p, t, s); return await k.run(k.create('write an app'))
        finally: await t.close(); await p.close(); s.close()
    import tempfile
    status, data = run(case(tempfile.mkdtemp()))
    assert status == 'incomplete' and 'output limit (max_tokens 2048' in data['reason'] and 'raise --max-output' in data['reason']

def test_large_write_arguments_in_earlier_turns_are_prunable():
    """ADR-0015 (live): file contents the model wrote through tool arguments filled the context window, because only tool
    outputs were prunable. Earlier large arguments are now replaced by a reference; call ids, names and paths stay."""
    import json
    from agent_harness.providers import OpenAIChatProvider, BIG_ARGS
    p = OpenAIChatProvider('m', client=type('C', (), {'base_url': 'https://x.example/v1'})())
    big = json.dumps({'path': 'app/src/Main.java', 'content_lines': ['x'*80]*60})
    h = [{'role': 'user', 'content': 'build'},
         {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'w1', 'type': 'function', 'function': {'name': 'write_file', 'arguments': big}}]},
         {'role': 'tool', 'tool_call_id': 'w1', 'content': '{"ok": true}'},
         {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'w2', 'type': 'function', 'function': {'name': 'write_file', 'arguments': big}}]},
         {'role': 'tool', 'tool_call_id': 'w2', 'content': '{"ok": true}'}]
    assert len(big) > BIG_ARGS
    cands, _ = p.prunable(h)
    assert (1, ['w1']) in cands and all(pos != 3 for pos, _ in cands), 'the latest model message is never pruned'
    new = p.prune(h, {1: '[pruned: history_get(seq=2) returns it exactly]'})
    args = json.loads(new[1]['tool_calls'][0]['function']['arguments'])
    assert args == {'path': 'app/src/Main.java', 'omitted': '[pruned: history_get(seq=2) returns it exactly]'}
    assert new[1]['tool_calls'][0]['id'] == 'w1' and p.pairs_error(new) == p.pairs_error(h) and new[3] is h[3]


# ═══ test_context_limits.py ═══
# Context-window discovery, budgeting, compaction and overflow recovery. Real SDKs over MockTransport (MOCK server);
# scripted MOCK model for kernel runs. No network, no keys.
import openai as openai_context_limits
from agent_harness.providers import FixtureProvider
from agent_harness.providers import is_context_overflow


def test_limits_read_each_servers_fields():
    assert providers.limits({'id':'x','created':0,'object':'model','owned_by':'openai'})=={}  # OpenAI: nothing published
    assert providers.limits({'max_input_tokens':200000,'max_tokens':64000})=={'context':200000,'max_output':64000,'limits_source':'endpoint:max_input_tokens'}
    assert providers.limits({'context_length':8192,'top_provider':{'max_completion_tokens':4096}})=={'context':8192,'max_output':4096,'limits_source':'endpoint:context_length'}
    assert providers.limits({'max_model_len':32768})=={'context':32768,'limits_source':'endpoint:max_model_len'}
    assert providers.limits({'context_window':1048576,'max_output_tokens':393216})['max_output']==393216
    assert providers.limits({'context_window':True,'max_model_len':0,'context_length':None})=={}  # bools/zero/null ignored

def test_list_models_keeps_server_specific_limit_fields():
    def handler(req):
        return httpx.Response(200,json={'object':'list','data':[{'id':'qwen','object':'model','created':0,'owned_by':'vllm','max_model_len':32768},
            {'id':'gpt-x','object':'model','created':0,'owned_by':'openai'}]})
    listed=run(providers.list_models('openai',openai_client(handler)))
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
                    ({'model':'bare'},{'window':providers.DEFAULT_CONTEXT,'max_output':None,'source':'assumed_default'}),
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
        read=lambda i:{'calls':[{'id':str(i),'name':'read_file','arguments':{'path':'big.txt','end':401-i}}]}  # distinct ranges: an identical re-read is REPEATED
        p=_fixture(tmp_path,[read(1),read(2),read(3),{'text':'done'}]); p.max_output=1000
        s=State(tmp_path/'s.db'); t=Tools(root); events=[]
        try:
            k=Kernel(p,t,s,context={'window':8300,'max_output':None,'source':'test'},emit=lambda *a:events.append(a))  # 8000 at the 5 % reserve; same input budget at 8 % (ADR-0019 §8.2)
            status,data=await k.run(k.create('read it'))
            assert status=='unverified' and data['compactions']
            tool=[h for h in data['history'] if h.get('role')=='tool']
            assert 'pruned by harness' not in tool[-1]['text'] and all(h['text']=='[pruned: repeat the call if you need it again]' for h in tool[:-1])  # latest result intact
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
    return openai_context_limits.BadRequestError(msg,response=httpx.Response(400,request=httpx.Request('POST','http://localhost/v1/chat/completions')),body=None)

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
            p=Overflowing(str(f),0); k=Kernel(p,t,s,context={'window':providers.DEFAULT_CONTEXT,'max_output':None,'source':'assumed_default'})
            rid=k.create('t'); await k.run(rid,pause_after_turns=2)
            p.fail=1; status,data=await k.run(rid)
            assert status=='unverified' and data['context']['source']=='observed_overflow' and data['context']['window']<providers.DEFAULT_CONTEXT
            assert data['compactions'] and 'overflow_retry' not in data
            # Rejected again after compacting -> blocked, no third attempt.
            p2=Overflowing(str(f),0); k2=Kernel(p2,t,s,context={'window':providers.DEFAULT_CONTEXT,'max_output':None,'source':'assumed_default'})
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

def test_a_refused_image_names_the_way_out():
    """ADR-0018 live: nemotron-3-ultra on NVIDIA answered an image part with 400 'Received multimodal data but multimodal
    processing is not enabled', streamed as a bare APIError; the run said only 'execution aborted'."""
    import openai
    from agent_harness.providers import is_image_refused
    e = openai.APIError('Received multimodal data but multimodal processing is not enabled. Use --enable-multimodal flag to enable multimodal processing.', request=None, body=None)
    assert is_image_refused(e) and not is_image_refused(overflow()) and not is_image_refused(ValueError('multimodal'))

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
            assert offered[0]['limits_source']=='observed_overflow' and offered[0]['context']<providers.DEFAULT_CONTEXT
        finally: await svc.close()
    run(case())


# ═══ test_prerequisites.py ═══
# ADR-0014 execution prerequisites (DETERMINISTIC; the model is a scripted mock): T01 multi-file patch transaction and
# rollback, Q03 temporary tampering, Q07 durable approval stop and continuation, K07 guaranteed budget mode and request
# records, Q08 evidence-manifest ownership. Real kernel, State, Service, file tools; real bubblewrap where available.
import hashlib
import subprocess
import sys
from agent_harness.execution import Executor
from test_core import PYTEST
from test_core import repo
from test_core import ADD_TEST

sha = lambda b: hashlib.sha256(b).hexdigest()
def go(coro): return asyncio.run(coro)
def call(t, name, **a): return go(t.invoke(Call('c', name, a)))

# --- T01: multi-file patch manifest -------------------------------------------------------------------------------

def test_t01_patch_is_all_or_nothing(tmp_path):
    (tmp_path/'a.py').write_bytes(b'x = 1\n'); (tmp_path/'b.py').write_bytes(b'y = 2\n'); t = Tools(tmp_path, blobs=tmp_path.parent/'blobs')
    try:
        ha, hb = sha(b'x = 1\n'), sha(b'y = 2\n')
        r = call(t, 'apply_patch', changes=[{'path':'a.py','expected_sha256':ha,'old_text':'x = 1','new_text':'x = 10'},
                                            {'path':'b.py','expected_sha256':'0'*64,'content':'y = 20\n'}, {'path':'c.py','expected_sha256':'absent','content':'z\n'}])
        assert not r.ok and r.code == 'CONFLICT' and 'Nothing was written' in r.text and r.mutations == []
        assert (tmp_path/'a.py').read_bytes() == b'x = 1\n' and not (tmp_path/'c.py').exists(), 'a stale precondition anywhere writes nothing'
        r = call(t, 'apply_patch', changes=[{'path':'a.py','expected_sha256':ha,'old_text':'x = 1','new_text':'x = 10'},
                                            {'path':'b.py','expected_sha256':hb,'content':'y = 20\n'}, {'path':'c.py','expected_sha256':'absent','content':'z\n'}])
        assert r.ok and [m['path'] for m in r.mutations] == ['a.py','b.py','c.py'] and (tmp_path/'a.py').read_bytes() == b'x = 10\n'
        u = go(t.undo(r.mutations))  # owned-change rollback of the whole manifest (preimages from the blob store)
        assert u.ok and (tmp_path/'a.py').read_bytes() == b'x = 1\n' and (tmp_path/'b.py').read_text() == 'y = 2\n' and not (tmp_path/'c.py').exists()
        assert call(t, 'apply_patch', changes=[{'path':'a.py','expected_sha256':ha,'content':'1'},{'path':'./a.py','expected_sha256':ha,'content':'2'}]).code == 'INVALID_ARGUMENT'
        assert call(t, 'apply_patch', changes=[{'path':'.env','expected_sha256':'absent','content':'K=1'}]).code == 'DENIED'
    finally: go(t.close())

def test_t01_failure_during_writes_restores_written_files(tmp_path, monkeypatch):
    (tmp_path/'a.py').write_bytes(b'a\n'); (tmp_path/'b.py').write_bytes(b'b\n'); t = Tools(tmp_path)
    real, n = t._write, {'i': 0}
    def flaky(*a):
        n['i'] += 1
        if n['i'] == 2: raise OSError('disk full')
        return real(*a)
    monkeypatch.setattr(t, '_write', flaky)
    try:
        r = call(t, 'apply_patch', changes=[{'path':'a.py','expected_sha256':sha(b'a\n'),'content':'A\n'},{'path':'new.py','expected_sha256':'absent','content':'n\n'},
                                            {'path':'b.py','expected_sha256':sha(b'b\n'),'content':'B\n'}])
        assert not r.ok and 'all written files restored' in r.text and r.mutations == []
        assert (tmp_path/'a.py').read_text() == 'a\n' and not (tmp_path/'new.py').exists() and (tmp_path/'b.py').read_text() == 'b\n'
    finally: go(t.close())

def test_t01_interrupted_patch_is_reconciled_from_its_journaled_manifest(tmp_path):
    (tmp_path/'a.py').write_bytes(b'a\n'); (tmp_path/'b.py').write_bytes(b'b\n'); t = Tools(tmp_path)
    c = Call('p', 'apply_patch', {'changes':[{'path':'a.py','expected_sha256':sha(b'a\n'),'content':'A\n'},{'path':'b.py','expected_sha256':sha(b'b\n'),'content':'B\n'}]})
    i = t.intent(c); assert i['effect'] == 'file_patch' and len(json.loads(i['path'])) == 2
    assert t.reconcile(i) == 'NOT_APPLIED'
    (tmp_path/'a.py').write_bytes(b'A\n'); assert t.reconcile(i) == 'UNKNOWN', 'a partial write is never guessed'
    (tmp_path/'b.py').write_bytes(b'B\n'); assert t.reconcile(i) == 'APPLIED'
    go(t.close())

# --- Q03: temporary tampering ---------------------------------------------------------------------------------------

def test_q03_tampering_restored_later_is_still_caught(tmp_path):
    root = repo(tmp_path, ADD_TEST); test = root/'tests'/'test_add.py'; body = test.read_bytes()
    weak = body.decode().replace('assert add(2, 3) == 5', 'assert True')
    turns = [Turn([Call('w', 'write_file', {'path':'tests/test_add.py','content':weak,'expected_sha256':sha(body)})]),
             Turn([Call('r', 'write_file', {'path':'tests/test_add.py','content':body.decode(),'expected_sha256':sha(weak.encode())})]), Turn(text='done')]
    s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'trusted-local'), blobs=tmp_path/'blobs'); k = Kernel(Scripted(turns), t, s)
    try: status, data = go(k.run(k.create('fix calc', verify=PYTEST+['tests'])))
    finally: go(t.close()); s.close()
    assert status == 'blocked' and 'during the run (turn 1)' in data['reason'] and data['calls'] == 1, (status, data['reason'])

def test_q03_sandboxed_command_cannot_touch_verification_inputs(tmp_path):
    root = repo(tmp_path, ADD_TEST)
    probe = go(Executor(root, 'sandbox').probe())
    if not probe['verified_isolation']: pytest.skip('sandbox unavailable on this host: '+probe['reason'])
    test = root/'tests'/'test_add.py'; before = test.read_bytes()
    # modify, then restore within one command: invisible to digests, so it must be impossible
    script = "cp tests/test_add.py /tmp/t && echo 'def test_add(): pass' > tests/test_add.py; rc=$?; cp /tmp/t tests/test_add.py; echo rc=$rc"
    turns = [Turn([Call('x', 'run_command', {'argv':['/bin/sh','-c',script]})]), Turn(text='done')]
    s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'sandbox'), blobs=tmp_path/'blobs'); k = Kernel(Scripted(turns), t, s)
    try: status, data = go(k.run(k.create('fix calc', protect=['tests'])))
    finally: go(t.close()); s.close()
    out = next(h['text'] for h in data['history'] if h.get('tool') == 'x')
    assert test.read_bytes() == before and 'Read-only file system' in out and 'rc=0' not in out, out
    assert status == 'unverified', (status, data['reason'])

# --- Q07: durable approval stop and continuation -------------------------------------------------------------------

def _service_prerequisites(tmp_path, turns):
    f = tmp_path/'fixture.json'; f.write_text(json.dumps(turns)); root = tmp_path/'ws'; root.mkdir(exist_ok=True); msgs = []
    async def catalog(provider): return [{'id': str(f)}]
    return root, msgs, lambda: Service(root, tmp_path/'state', msgs.append, lambda prov, m: FixtureProvider(m), catalog=catalog), str(f)

def test_q07_approval_stops_before_effects_and_survives_a_restart(tmp_path):
    turns = [{'calls':[{'id':'w1','name':'write_file','arguments':{'path':'out.txt','content':'hello\n','expected_sha256':'absent'}},
                       {'id':'l1','name':'list_files','arguments':{}}]}, {'text':'done'}]
    root, msgs, make, model = _service_prerequisites(tmp_path, turns)
    base = {'provider':'fixture','model':model,'mode':'edit','approve_tools':['write_file']}
    reply = lambda i: next(m for m in msgs if m.get('id') == i)
    async def first():
        svc = make()
        try:
            await svc.handle({'id':1,'op':'start','task':'write out.txt',**base}); await svc.active
            rid = reply(1)['run_id']; await svc.handle({'id':2,'op':'inspect','run_id':rid}); return rid, reply(2)
        finally: await svc.close()
    rid, r = go(first())
    assert r['status'] == 'paused' and 'awaiting operator approval for write_file (w1)' in r['summary']['reason'] and not (root/'out.txt').exists()
    assert r['summary']['actions'] == [], 'nothing journaled or executed before the decision'
    async def second():
        svc = make()  # a new Service process: the stop is durable
        try:
            await svc.handle({'id':3,'op':'resume','run_id':rid,**base}); assert 'awaits operator approval' in reply(3)['error']
            await svc.handle({'id':4,'op':'resume','run_id':rid,**{**base,'approve_tools':[]},'approval':'approve'}); assert 'preserve tool permissions' in reply(4)['error']
            await svc.handle({'id':5,'op':'resume','run_id':rid,**base,'approval':'approve'}); assert reply(5)['ok'], reply(5); await svc.active
            await svc.handle({'id':6,'op':'inspect','run_id':rid}); return reply(6)
        finally: await svc.close()
    r = go(second())
    assert r['status'] == 'unverified' and (root/'out.txt').read_text() == 'hello\n'
    assert [(a['call_id'], a['ok']) for a in r['summary']['actions']] == [('w1', 1), ('l1', 1)]

def test_q07_denied_calls_never_run_and_the_model_is_told(tmp_path):
    turns = [{'calls':[{'id':'w1','name':'write_file','arguments':{'path':'out.txt','content':'x','expected_sha256':'absent'}}]}, {'text':'understood'}]
    root, msgs, make, model = _service_prerequisites(tmp_path, turns)
    base = {'provider':'fixture','model':model,'mode':'edit','approve_tools':['write_file']}
    async def case():
        svc = make()
        try:
            await svc.handle({'id':1,'op':'start','task':'t',**base}); await svc.active; rid = msgs[[m.get('id') for m in msgs].index(1)]['run_id']
            await svc.handle({'id':2,'op':'resume','run_id':rid,**base,'approval':'deny'}); await svc.active
            await svc.handle({'id':3,'op':'resume','run_id':rid,**base,'approval':'approve'})
            return svc.state.load(rid), next(m for m in msgs if m.get('id') == 3)
        finally: await svc.close()
    (status, data), again = go(case())
    assert status == 'unverified' and not (root/'out.txt').exists()
    assert not again['ok'] and 'only paused runs can resume' in again['error'], 'a decision cannot be replayed on a finished run'
    told = [h for h in data['history'] if h.get('role') == 'tool' and h.get('tool') == 'w1'][0]
    assert told['code'] == 'DENIED' and 'operator denied' in told['text']

def test_q07_approval_grant_must_name_effectful_tools(tmp_path):
    with pytest.raises(ValueError, match='effects only'): Tools(tmp_path, approve=['read_file'])
    t = Tools(tmp_path, approve=['write_file']); assert t.policy()['approve'] == ['write_file']; go(t.close())
    assert 'approve' not in Tools(tmp_path).policy() and 'apply_patch' not in Tools(tmp_path).policy()['tools']

# --- K07: guaranteed budget mode and per-request records -----------------------------------------------------------

def test_k07_guaranteed_mode_sends_only_with_a_provider_count(tmp_path):
    async def case():
        s = State(tmp_path/'s.db'); t = Tools(tmp_path)
        try:
            p = Metered([Turn(text='done', tokens=10)]); k = Kernel(p, t, s, max_tokens=50_000, strict_tokens='guaranteed')
            status, data = await k.run(k.create('t'))
            assert status == 'blocked' and 'no defensible upper bound' in data['reason'] and p.caps == [], 'never sent on an estimate'
            class Counted(Metered):
                async def count_tokens(self, history, tools): return 1200
            p = Counted([Turn(text='done', tokens=1300)]); k = Kernel(p, t, s, max_tokens=50_000, strict_tokens='guaranteed')
            status, data = await k.run(k.create('t'))
            assert status == 'unverified' and data['reservation']['input_basis'] == 'exact' and p.caps == [8192]
        finally: await t.close(); s.close()
    go(case())

def test_k07_request_records_estimates_usage_and_unknown_requests(tmp_path):
    body = ''.join(f'data: {json.dumps(e)}\n\n' for e in [{'object':'chat.completion.chunk','model':'m-served','choices':[{'index':0,'delta':{'content':'ok'},'finish_reason':'stop'}]},
        {'object':'chat.completion.chunk','choices':[],'usage':{'prompt_tokens':900,'completion_tokens':12,'total_tokens':912}}])+'data: [DONE]\n\n'
    calls = {'n': 0}
    def handler(req):
        calls['n'] += 1
        return httpx.Response(200, text=body, headers={'content-type':'text/event-stream','x-request-id':'req-1<script>'})
    async def case(h):
        s = State(tmp_path/f'{calls["n"]}.db'); t = Tools(tmp_path)
        c = AsyncOpenAI(api_key='t', base_url='http://localhost/v1', max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(h)))
        p = OpenAIChatProvider('m', c, max_output=2048)
        try: k = Kernel(p, t, s, max_tokens=32768, context={'window':1_048_576,'max_output':None,'source':'operator','reasoning_effort':'medium'}); return await k.run(k.create('t'))
        finally: await t.close(); s.close(); await p.close()
    status, data = go(case(handler))
    r = data['requests'][0]
    assert status == 'unverified' and r['input'] == 900 and r['estimate'] > 0 and r['chars_estimate'] > 0 and r['status'] == 200 and r['request_id'] == 'req-1script'
    assert r['retries'] == 0 and r['max_tokens'] == 2048 and r['reasoning_effort'] == 'medium' and r['returned_model'] == 'm-served' and r['usage_chunk_choices'] == 0
    status, data = go(case(lambda req: httpx.Response(503, json={'error':{'message':'busy'}})))
    assert status == 'failed' and data['tokens_unknown_requests'] == 1 and 'requests' not in data

# --- Q08: evidence-manifest ownership ------------------------------------------------------------------------------

def test_q08_manifest_ownership_comes_from_git_history(tmp_path):
    from agent_harness.ledger import check
    git = lambda *a: subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.email=t@e', '-c', 'user.name=t', *a], check=True, capture_output=True)
    for d in ('a', 'b'):
        ev = tmp_path/'docs'/'evidence'/d; ev.mkdir(parents=True); (ev/'r.txt').write_bytes(b'ok\n'); (ev/'SHA256SUMS').write_text(f'{sha(b"ok" + bytes([10]))}  r.txt\n')
    (tmp_path/'docs'/'requirement-ledger.json').write_text(json.dumps([{'test_id':d,'status':'PASSED','evidence_ids':[f'docs/evidence/{d}/r.txt']} for d in ('a','b')]))
    assert set(check(tmp_path)['manifests'].values()) == {'unknown (no git repository)'}
    git('init', '-q'); git('add', 'docs/evidence/a'); git('commit', '-qm', 'a')
    r = check(tmp_path)
    assert r['manifests'] == {'docs/evidence/a/SHA256SUMS': 'committed', 'docs/evidence/b/SHA256SUMS': 'untracked'} and 'not committed' in r['release']
    (tmp_path/'docs'/'evidence'/'a'/'r.txt').write_bytes(b'edited\n'); (tmp_path/'docs'/'evidence'/'a'/'SHA256SUMS').write_text(f'{sha(b"edited" + bytes([10]))}  r.txt\n')
    r = check(tmp_path)
    assert r['altered'] == [] and r['manifests']['docs/evidence/a/SHA256SUMS'] == 'modified since commit', 'a coordinated edit is now visible'

# --- ADR-0014 live finding: multi-line string tool arguments cut at the first newline; line arrays arrive intact -------

def test_line_array_arguments_for_every_file_tool(tmp_path):
    t = Tools(tmp_path, blobs=tmp_path.parent/'b2')
    try:
        assert call(t, 'write_file', path='calc.py', content_lines=['def add(a, b):', '    return a + b', '', 'def mul(a, b):', '    return a + b'], expected_sha256='absent').ok
        body = (tmp_path/'calc.py').read_bytes(); assert body == b'def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a + b\n'
        r = call(t, 'edit_file', path='calc.py', old_lines=['def mul(a, b):', '    return a + b'], new_lines=['def mul(a, b):', '    return a * b'], expected_sha256=sha(body))
        assert r.ok and (tmp_path/'calc.py').read_text().endswith('return a * b\n')
        h = sha((tmp_path/'calc.py').read_bytes())
        assert call(t, 'apply_patch', changes=[{'path':'calc.py','expected_sha256':h,'old_lines':['def add(a, b):'],'new_lines':['def add(a, b):  # sum']},
                                               {'path':'empty.py','expected_sha256':'absent','content_lines':[]}]).ok and (tmp_path/'empty.py').read_text() == ''
        assert call(t, 'write_file', path='x.py', content='a', content_lines=['a'], expected_sha256='absent').code == 'INVALID_ARGUMENT'
        assert call(t, 'write_file', path='x.py', content_lines=['a\nb'], expected_sha256='absent').code == 'INVALID_ARGUMENT'
        assert call(t, 'write_file', path='x.py', expected_sha256='absent').code == 'INVALID_ARGUMENT', 'one text form is required'
    finally: go(t.close())
    t = Tools(tmp_path, line_args=True)
    try:
        assert call(t, 'write_file', path='y.py', content='a\n', expected_sha256='absent').code == 'INVALID_ARGUMENT', 'line-only mode offers no string form'
        assert call(t, 'write_file', path='y.py', content_lines=['a'], expected_sha256='absent').ok and t.policy()['line_arguments'] is True
        assert 'line_arguments' not in Tools(tmp_path).policy()
    finally: go(t.close())

def test_k07_first_request_estimate_covers_recorded_live_inputs():
    """ADR-0015 calibration against recorded LIVE_API data (ADR-0014): for every text-only first (unanchored) request, the
    calibrated estimate is at least the provider-reported input. A measured margin on that data, not a guaranteed bound."""
    import json
    from pathlib import Path
    from agent_harness.kernel import CHARS_PER_TOKEN, FIRST_CHARS_PER_TOKEN
    def walk(o):
        if isinstance(o, dict):
            if 'chars_estimate' in o and o.get('input'): yield o
            for v in o.values(): yield from walk(v)
        elif isinstance(o, list):
            for v in o: yield from walk(v)
    bundle = json.loads((Path(__file__).parents[1]/'docs/evidence/adr0014.json').read_text(encoding='utf-8'))
    rows = [json.loads(l) for l in bundle['files']['live/live-results.jsonl']['text'].splitlines()]
    first = [r for row in rows for r in walk(row) if r['estimate'] == r['chars_estimate'] and not r.get('image_parts')]
    assert len(first) >= 5
    for r in first:
        chars = r['chars_estimate']*CHARS_PER_TOKEN  # the recorded estimate is chars // 3
        assert chars//FIRST_CHARS_PER_TOKEN >= r['input'], r

def test_identical_read_only_calls_are_not_repeated_endlessly(tmp_path):
    """ADR-0015 (live): a model re-sent one identical web_fetch dozens of times (1.4M tokens). ADR-0016 §3: a repeat of a
    successful identical read-only call is refused before dispatch with a non-success REPEATED result; changed arguments run."""
    import asyncio
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel
    from agent_harness.state import State
    from agent_harness.tools import Tools
    from agent_harness.types import Call, Turn
    from test_core import Scripted
    fetched = []
    class StubWeb:
        providers, brave, store, private_paths = {'exa': None}, None, None, ()
        def provider_names(self): return ['auto', 'exa']
        async def fetch(self, url, mode='auto', provider='auto', max_chars=20000, offset=0, find=None):
            fetched.append((url, find)); return {'kind': 'direct_fetch', 'text': 'page', 'find': find}
        async def close(self): pass
    same = lambda i: Turn([Call(f'f{i}', 'web_fetch', {'url': 'https://example.org/kjv.txt'})])
    turns = [same(1), same(2), same(3), Turn([Call('f4', 'web_fetch', {'url': 'https://example.org/kjv.txt', 'find': 'Psalms'})]), Turn(text='done')]
    root = tmp_path/'ws'; root.mkdir(); s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'disabled'), web=StubWeb())
    async def case():
        try:
            k = Kernel(Scripted(turns), t, s); rid = k.create('read'); r = await k.run(rid); acts = s.actions(rid)
            return r, {a['call_id']: a['code'] for a in acts}, {a['call_id']: a['ok'] for a in acts}
        finally: await t.close(); s.close()
    (status, data), codes, oks = asyncio.run(case())
    assert status == 'unverified' and fetched == [('https://example.org/kjv.txt', None), ('https://example.org/kjv.txt', 'Psalms')]
    second = [h for h in data['history'] if h.get('tool') == 'f2'][0]
    assert codes['f2'] == codes['f3'] == 'REPEATED' and 'not executed' in second['text'] and 'find or offset' in second['text'] and codes['f4'] in (None, '')
    assert not oks['f2'] and not oks['f3']

def test_identical_commands_with_identical_output_are_marked_repeated_despite_unrelated_changes(tmp_path):
    """ADR-0015 (live): the same awk command ran 15+ times. A third identical run_command with the same output gets a
    non-success REPEATED result. ADR-0016 §3: an unrelated file change in between does not reset that; a change that alters
    the command's output does."""
    import asyncio, hashlib
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel
    from agent_harness.state import State
    from agent_harness.tools import Tools
    from agent_harness.types import Call, Turn
    from test_core import Scripted
    root = tmp_path/'ws'; root.mkdir(); (root/'a.txt').write_bytes(b'x\n')
    cmd = lambda i: Turn([Call(f'c{i}', 'run_command', {'argv': [sys.executable, '-c', 'print(1)']})])
    h = hashlib.sha256(b'x\n').hexdigest()
    cat = lambda i: Turn([Call(f'k{i}', 'run_command', {'argv': [sys.executable, '-c', 'print(open("a.txt").read())']})])
    turns = [cmd(1), cmd(2), cmd(3), Turn([Call('w', 'write_file', {'path': 'a.txt', 'content': 'y\n', 'expected_sha256': h})]), cmd(4),
             cat(1), cat(2), Turn([Call('w2', 'write_file', {'path': 'a.txt', 'content': 'z\n', 'expected_sha256': hashlib.sha256(b'y\n').hexdigest()})]), cat(3), Turn(text='done')]
    s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'trusted-local'))
    async def case():
        try:
            k = Kernel(Scripted(turns), t, s); rid = k.create('x'); await k.run(rid); return {a['call_id']: a['code'] for a in s.actions(rid)}
        finally: await t.close(); s.close()
    codes = asyncio.run(case())
    assert codes['c3'] == codes['c4'] == 'REPEATED' and codes['k3'] in (None, ''), codes


# ═══ test_live_providers.py ═══
# LIVE provider smoke tests (plan M07 subset). Opt-in only; real API calls and real token spend.
#
# Enable:  AGENT_HARNESS_LIVE=1
# Per provider (openai, anthropic): <P>_API_KEY, optional <P>_BASE_URL, and AGENT_HARNESS_LIVE_<P>_MODEL set to an id
# from `agent-harness --list-models --provider <p>`. Ceiling: 1,000,000 tokens per provider per pytest session
# (input+output from provider usage; each run's budget is the remainder, so one request's input may overshoot it).
# Missing configuration => skip with the exact missing item; a skip is never a pass.
import base64
import os

CEILING = 1_000_000
PER_RUN = 200_000
spent = {'openai': 0, 'anthropic': 0}


def config(provider):
    if os.environ.get('AGENT_HARNESS_LIVE') != '1': pytest.skip('live tests disabled; set AGENT_HARNESS_LIVE=1')
    if not os.environ.get(providers.KEY_ENV[provider]): pytest.skip(f'{providers.KEY_ENV[provider]} not set in this environment')
    model = os.environ.get(f'AGENT_HARNESS_LIVE_{provider.upper()}_MODEL')
    if not model:
        offered = run(providers.list_models(provider))
        pytest.skip(f'AGENT_HARNESS_LIVE_{provider.upper()}_MODEL not set; {providers.endpoint(provider)["base_url"]} offers {len(offered)} models')
    remaining = CEILING - spent[provider]
    if remaining <= 0: pytest.skip(f'{provider} live token ceiling of {CEILING} reached this session')
    return model, min(PER_RUN, remaining)

def png_red_8x8():
    raw = b''.join(b'\x00' + b'\xff\x00\x00' * 8 for _ in range(8))
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 8, 8, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')

async def _run(provider, model, budget, tmp_path, task, root, executor=None, images=(), verify=None):
    s = State(tmp_path / 'state.db'); t = Tools(root, executor, blobs=tmp_path / 'blobs'); p = providers.provider(provider, model)
    try:
        k = Kernel(p, t, s, max_tokens=budget, max_turns=12)
        status, data = await k.run(k.create(task, images, verify))
        spent[provider] += data.get('tokens_used', 0)
        print(f'\n[live {provider} {model}] status={status} turns={data["turns"]} calls={data["calls"]} tokens={data.get("tokens_used")} reason={data.get("reason")}')
        return status, data, s
    finally: await t.close(); await p.close()

@pytest.mark.live
@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_live_model_is_listed(provider):
    model, _ = config(provider)
    assert model in {m['id'] for m in run(providers.list_models(provider))}

@pytest.mark.live
@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_live_multiturn_edit_and_sandboxed_verification(provider, tmp_path):
    model, budget = config(provider)
    root = tmp_path / 'ws'; root.mkdir()
    (root / 'calc.py').write_text('def add(a, b):\n    return a - b\n')
    (tmp_path / 'check.py').write_text('import sys; sys.path.insert(0, "."); from calc import add; assert add(2, 3) == 5 and add(-1, 1) == 0\n')
    executor = Executor(root, 'sandbox', read_paths=[str(tmp_path)])
    if not run(executor.probe())['verified_isolation']: pytest.skip('sandbox unavailable; live verification only runs sandboxed')
    status, data, s = run(_run(provider, model, budget, tmp_path, 'calc.py has a bug: add must return the sum. Read it, fix it with edit_file, then stop.',
                               root, executor, verify=['/usr/bin/python3', str(tmp_path / 'check.py')]))
    try:
        assert status == 'checks_passed', data.get('reason')
        assert data['tokens_used'] > 0 and data.get('tokens_unknown_turns', 0) == 0
        assert any(a['name'] == 'edit_file' and a['status'] == 'RESULT_COMMITTED' for a in s.actions(next(iter(s.db.execute('SELECT id FROM runs')))[0]))
    finally: s.close()

@pytest.mark.live
@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_live_native_image_input(provider, tmp_path):
    model, budget = config(provider)
    root = tmp_path / 'ws'; root.mkdir()
    image = {'mime': 'image/png', 'data': base64.b64encode(png_red_8x8()).decode()}
    status, data, s = run(_run(provider, model, budget, tmp_path, 'What single colour fills this image? Answer with one lowercase word.', root, images=[image]))
    s.close()
    if status == 'failed' and 'bad_request' in data['reason']: pytest.skip(f'{model} rejected image input ({data["reason"]}); vision unsupported for this model')
    assert status == 'unverified' and 'red' in data['last_text'].lower(), data.get('last_text')


# ═══ test_live_nvidia.py ═══
# LIVE qualification of the selected endpoint (ADR-0014): thinkingmachines/inkling-2-small at integrate.api.nvidia.com
# through the existing openai adapter (Chat Completions). Opt-in; real authenticated requests; real token use.
#
# Enable (operator, local shell; never paste the key into chat):
#   AGENT_HARNESS_LIVE=1  OPENAI_API_KEY=<key>  OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
#   AGENT_HARNESS_LIVE_TOKEN_CEILING=<aggregate tokens for this whole session>   (required: no default spend)
# Optional: AGENT_HARNESS_LIVE_MAX_OUTPUT (completion cap per request, default 2048),
#           AGENT_HARNESS_LIVE_REASONING_EFFORT (default medium), AGENT_HARNESS_LIVE_EVIDENCE (default docs/evidence/adr0014/live; earlier results: docs/evidence/adr0014.json#live/live-results.jsonl).
# Run:  PYTHONPATH=src .venv/bin/python -m pytest -m live -rs -s -p no:randomly tests/test_providers.py
# Tests run in file order (priority). Each reserves its cap from the ceiling first; when the remainder is too small it is
# BLOCKED (skipped), never passed. One JSON line per test goes to live-results.jsonl: endpoint, models, UTC time, run id,
# per-request status / request id / retries / latency / usage / settings / estimate, tool calls, verifier outcome, outcome.
# No credentials, headers, prompts or reasoning text are recorded.
import contextlib
import time
from datetime import datetime
from datetime import timezone
from pathlib import Path

NV_URL, MODEL = 'https://integrate.api.nvidia.com/v1', 'thinkingmachines/inkling-2-small'
REPO = Path(__file__).resolve().parents[1]
MAX_OUTPUT = int(os.environ.get('AGENT_HARNESS_LIVE_MAX_OUTPUT') or 2048)
EFFORT = os.environ.get('AGENT_HARNESS_LIVE_REASONING_EFFORT') or 'medium'
SPENT = {'tokens': 0}
def utc(): return datetime.now(timezone.utc).isoformat(timespec='seconds')

def kind():
    """LIVE_API only for the real endpoint; a rehearsal against a local server is MOCK_PROVIDER."""
    return 'LIVE_API' if os.environ.get('OPENAI_BASE_URL', '').rstrip('/') == NV_URL else 'MOCK_PROVIDER'

def gate(cost):
    """Configuration and budget check before any request; raises skip (recorded as BLOCKED)."""
    if os.environ.get('AGENT_HARNESS_LIVE') != '1': pytest.skip('live tests disabled; set AGENT_HARNESS_LIVE=1')
    if not os.environ.get('OPENAI_API_KEY'): pytest.skip('OPENAI_API_KEY not set in this environment')
    if kind() != 'LIVE_API' and os.environ.get('AGENT_HARNESS_LIVE_REHEARSAL') != '1': pytest.skip(f'OPENAI_BASE_URL is not {NV_URL}')
    ceiling = os.environ.get('AGENT_HARNESS_LIVE_TOKEN_CEILING')
    if not ceiling: pytest.skip('no aggregate token ceiling authorized: set AGENT_HARNESS_LIVE_TOKEN_CEILING')
    left = int(ceiling) - SPENT['tokens']
    if left < cost: pytest.skip(f'aggregate ceiling: {left} of {ceiling} tokens left; this test reserves {cost}')
    return cost

@contextlib.contextmanager
def evidence(test):
    """Writes one record whatever happens: passed, failed (assertion or error) or blocked (skip)."""
    rec = {'test': test, 'utc_start': utc(), 'endpoint': providers.endpoint('openai')['base_url'] if os.environ.get('OPENAI_BASE_URL') else None,
           'api': 'openai-chat', 'requested_model': MODEL, 'outcome': 'interrupted', 'settings': {'max_output': MAX_OUTPUT, 'reasoning_effort': EFFORT, 'max_images': 4}}
    t0 = time.perf_counter()
    try:
        yield rec; rec['outcome'] = 'passed'
    except pytest.skip.Exception as e: rec.update(outcome='blocked', blocker=str(e)); raise
    except AssertionError as e: rec.update(outcome='failed', failure=str(e)[:500]); raise
    except Exception as e: rec.update(outcome='failed', failure=f'{type(e).__name__}: {str(e)[:300]}'); raise
    finally:
        rec.update(evidence='BLOCKED' if rec['outcome'] == 'blocked' else kind(), wall_s=round(time.perf_counter()-t0, 2), utc_end=utc(), session_tokens=SPENT['tokens'])
        if os.environ.get('AGENT_HARNESS_LIVE') == '1':  # ordinary test runs record nothing
            d = Path(os.environ.get('AGENT_HARNESS_LIVE_EVIDENCE') or REPO/'docs'/'evidence'/'adr0014'/'live'); d.mkdir(parents=True, exist_ok=True)
            with open(d/'live-results.jsonl', 'a', encoding='utf-8') as f: f.write(json.dumps(rec, ensure_ascii=False)+'\n')

def summary(s, rid):
    """Run facts for evidence (no content): status, tokens, per-request records, actions, events of interest."""
    status, data = s.load(rid)
    events = [(k, json.loads(v)) for k, v in s.db.execute("SELECT kind, data FROM events WHERE run_id=? AND kind IN ('compaction','image_limit','approval','verification_baseline')", (rid,))]
    return {'run_id': rid, 'status': status, 'reason': data.get('reason'), 'answer': (data.get('last_text') or '')[:200], 'turns': data['turns'], 'calls': data['calls'], 'tokens_used': data.get('tokens_used'),
            'token_breakdown': data.get('token_breakdown'), 'tokens_unknown_requests': data.get('tokens_unknown_requests', 0), 'budget_overshoot': data.get('budget_overshoot'),
            'reservation': data.get('reservation'), 'requests': data.get('requests', []), 'events': events,
            'actions': [{'turn': a['turn'], 'name': a['name'], 'ok': a['ok'], 'code': a['code']} for a in s.actions(rid)],
            'verification': {k: (data.get('verification') or {}).get(k) for k in ('ok', 'counts')} if data.get('verification') else None}

def reconcile(r):
    """Budget reconciliation: the run total equals the per-request billed tokens; no request without usage."""
    assert r['tokens_unknown_requests'] == 0 and all(q['tokens'] is not None for q in r['requests']), 'a request without reported usage'
    assert r['tokens_used'] == sum(q['tokens'] for q in r['requests']), 'run total differs from per-request usage'
    for q in r['requests']: assert q['status'] == 200 and q['max_tokens'] <= MAX_OUTPUT and q['reasoning_effort'] == EFFORT

def kernel_run(tmp_path, root, task, cost, *, window=1_048_576, write=False, executor=None, verify=None, protect=(), strict=True):
    s = State(tmp_path/'state.db'); t = Tools(root, executor, blobs=tmp_path/'blobs', allow_write=write); p = providers.provider('openai', MODEL)
    p.max_output = MAX_OUTPUT
    async def go():
        try:
            k = Kernel(p, t, s, max_tokens=cost, strict_tokens=strict, max_turns=12,
                       context={'window': window, 'max_output': None, 'source': 'operator', 'max_images': 4, 'reasoning_effort': EFFORT})
            rid = k.create(task, verify=verify, protect=protect); await k.run(rid); return rid
        finally: await t.close(); await p.close()
    rid = run(go()); r = summary(s, rid); s.close()
    SPENT['tokens'] += r['tokens_used'] or 0
    return r

def png_live_nvidia(rgb, n=16):
    raw = b''.join(b'\x00' + bytes(rgb) * n for _ in range(n))
    c = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    return b'\x89PNG\r\n\x1a\n' + c(b'IHDR', struct.pack('>IIBBBBB', n, n, 8, 2, 0, 0, 0)) + c(b'IDAT', zlib.compress(raw)) + c(b'IEND', b'')

# --- tests, in priority order ----------------------------------------------------------------------------------------

@pytest.mark.live
def test_nv_01_model_discovery_through_the_cli(tmp_path):
    with evidence('model_discovery') as rec:
        gate(0); ws = tmp_path/'ws'; ws.mkdir()
        p = subprocess.run([sys.executable, '-m', 'agent_harness.cli', '--list-models', '--provider', 'openai', '--state-dir', str(tmp_path/'state'), '--workspace', str(ws)],
                           capture_output=True, text=True, env={**os.environ, 'PYTHONPATH': str(REPO/'src')}, timeout=120)
        rec['cli_exit'] = p.returncode
        listed = run(providers.list_models('openai'))
        entry = next((m for m in listed if m['id'] == MODEL), None)
        rec.update(models_listed=len(listed), entry=entry, cli_lists_model=MODEL in p.stdout)
        assert p.returncode == 0 and MODEL in p.stdout and entry, (p.returncode, p.stderr[-300:])

@pytest.mark.live
def test_nv_02_text_streaming_usage_and_reservation(tmp_path):
    with evidence('text_streaming') as rec:
        cost = gate(4000); root = tmp_path/'ws'; root.mkdir()
        r = kernel_run(tmp_path, root, 'Reply with the single word pong. Do not call any tool.', cost); rec['run'] = r
        q = r['requests'][0]
        rec['checks'] = {'returned_model': q.get('returned_model'), 'usage_in_final_chunk': q.get('usage_chunk_choices') == 0, 'first_token_ms': q.get('first_token_ms')}
        assert r['status'] == 'unverified' and 'pong' in r['answer'].lower(), (r['status'], r['reason'], r['answer'])
        assert q.get('returned_model') == MODEL and q['input'] and q['first_token_ms'] is not None
        assert r['reservation']['input_basis'] == 'estimate', 'no count API on this endpoint: the reservation is an estimate'
        reconcile(r)

@pytest.mark.live
def test_nv_03_guaranteed_budget_refuses_without_a_bound(tmp_path):
    with evidence('guaranteed_budget_refusal') as rec:
        gate(0); root = tmp_path/'ws'; root.mkdir(); s = State(tmp_path/'s.db'); t = Tools(root); p = providers.provider('openai', MODEL)
        async def go():
            try: k = Kernel(p, t, s, max_tokens=1000, strict_tokens='guaranteed'); rid = k.create('Reply pong.'); await k.run(rid); return rid
            finally: await t.close(); await p.close()
        r = summary(s, run(go())); s.close(); rec['run'] = r
        assert r['status'] == 'blocked' and 'no defensible upper bound' in r['reason'] and r['requests'] == [] and r['tokens_used'] == 0

@pytest.mark.live
def test_nv_04_coding_task_through_the_service_with_pause_resume_and_protected_verifier(tmp_path):
    with evidence('service_coding_pause_resume') as rec:
        cost = gate(24000); root = tmp_path/'ws'; root.mkdir()  # measured ADR-0014: ~3,000 input tokens per request with the write tool set
        (root/'calc.py').write_text('def add(a, b):\n    return a - b\n\ndef mul(a, b):\n    return a + b\n')
        (root/'check.py').write_text('from calc import add, mul\nassert add(2, 3) == 5 and add(-1, 1) == 0\nassert mul(3, 4) == 12 and mul(0, 7) == 0\nprint("2 checks passed")\n')
        if not run(Executor(root, 'sandbox').probe())['verified_isolation']: pytest.skip('sandbox unavailable: the coding task verifies only sandboxed')
        msgs = []; reply = lambda i: next(m for m in msgs if m.get('id') == i)
        # line_arguments: measured ADR-0014, this endpoint cuts multi-line string tool arguments at the first newline.
        common = {'provider': 'openai', 'model': MODEL, 'execution': 'sandbox', 'mode': 'execute', 'confirm_execution': True, 'skills': [], 'line_arguments': True}
        async def phase(n, *requests):
            svc = Service(root, tmp_path/'state', msgs.append)
            try:
                for m in requests:
                    await svc.handle(m)
                    if svc.active: await svc.active
            finally: await svc.close()
        task = 'calc.py has two bugs: add must return the sum and mul the product. Read calc.py, fix both functions, then stop. Do not edit check.py.'
        run(phase(1, {'id': 1, 'op': 'start', 'task': task, **common, 'verify': ['/usr/bin/python3', 'check.py'], 'protect': ['check.py'], 'max_tokens': cost,
                      'strict_tokens': True, 'max_images': 4, 'reasoning_effort': EFFORT, 'max_output': MAX_OUTPUT, 'context_window': 1_048_576, 'pause_after_turns': 1}))
        assert reply(1)['ok'], reply(1); rid = reply(1)['run_id']
        run(phase(2, {'id': 2, 'op': 'resume', 'run_id': rid, **common, 'model': 'thinkingmachines/inkling-2-mini'}, {'id': 3, 'op': 'resume', 'run_id': rid, **common}))
        s = State(next(f for f in (tmp_path/'state').glob('*.sqlite3') if '-' not in f.name)); r = summary(s, rid); s.close(); rec['run'] = r
        SPENT['tokens'] += r['tokens_used'] or 0
        rec['checks'] = {'other_model_resume_refused': not reply(2)['ok'] and 'mismatch' in reply(2).get('error', ''), 'resumed': reply(3)['ok']}
        assert rec['checks']['other_model_resume_refused'] and reply(3)['ok'], (reply(2), reply(3))
        assert r['status'] == 'checks_passed', r['reason']
        assert any(a['name'] in ('edit_file', 'write_file', 'apply_patch') and a['ok'] for a in r['actions']) and r['turns'] >= 2
        assert (root/'check.py').read_text().startswith('from calc import add, mul'), 'the protected verifier is unchanged'
        reconcile(r)

@pytest.mark.live
def test_nv_05_tool_calls_correlation_and_continuation(tmp_path):
    with evidence('tool_correlation') as rec:
        cost = gate(6000); root = tmp_path/'ws'; root.mkdir(); (root/'a.txt').write_text('17\n'); (root/'b.txt').write_text('25\n')
        r = kernel_run(tmp_path, root, 'Call read_file on a.txt and on b.txt (both calls in the same response if you can), then reply with only the sum of the two numbers.', cost)
        rec['run'] = r
        per_turn = {}
        for a in r['actions']: per_turn[a['turn']] = per_turn.get(a['turn'], 0) + 1
        rec['checks'] = {'max_calls_in_one_turn': max(per_turn.values(), default=0), 'multi_call_correlation': 'exercised' if max(per_turn.values(), default=0) >= 2 else 'not exercised'}
        assert r['status'] == 'unverified' and sum(1 for a in r['actions'] if a['name'] == 'read_file' and a['ok']) >= 2, r['reason']
        assert '42' in r['answer'], r['answer']
        reconcile(r)

@pytest.mark.live
def test_nv_06_images_four_part_limit_and_accumulation(tmp_path):
    with evidence('images') as rec:
        # Not strict: the reservation estimate counts 2,000 tokens per image (the per-image cost is undocumented), so four
        # images reserve more than this test's cap; the output cap and the recorded overshoot bound it instead.
        cost = gate(12000); root = tmp_path/'ws'; root.mkdir()
        for i, rgb in enumerate(((255, 0, 0), (0, 160, 0), (255, 220, 0), (255, 255, 255), (0, 0, 255)), 1): (root/f'c{i}.png').write_bytes(png_live_nvidia(rgb))
        r = kernel_run(tmp_path, root, 'Call read_image on c1.png, c2.png, c3.png, c4.png and c5.png, in that order. After all five, reply with only the colour of c5.png as one lowercase word.', cost, strict=False)
        rec['run'] = r
        parts = [q['image_parts'] for q in r['requests']]
        rec['checks'] = {'image_parts_per_request': parts, 'replacements': sum(e['replaced'] for k, e in r['events'] if k == 'image_limit')}
        assert r['status'] == 'unverified', r['reason']
        assert max(parts) <= 4 and 4 in parts and rec['checks']['replacements'] >= 1, parts
        assert sum(1 for a in r['actions'] if a['name'] == 'read_image' and a['ok']) == 5
        assert 'blue' in r['answer'].lower(), r['answer']
        reconcile(r)

@pytest.mark.live
def test_nv_07_structured_output_endpoint_capability():
    """Endpoint capability only (direct SDK call): the harness itself does not use response_format."""
    with evidence('structured_output_endpoint') as rec:
        gate(MAX_OUTPUT + 500)
        import jsonschema
        schema = {'type': 'object', 'additionalProperties': False, 'required': ['city', 'population_millions'],
                  'properties': {'city': {'type': 'string'}, 'population_millions': {'type': 'number', 'minimum': 0}}}
        async def go():
            c = providers.client('openai')
            try:
                t0 = time.perf_counter()
                raw = await c.chat.completions.with_raw_response.create(model=MODEL, max_tokens=MAX_OUTPUT, reasoning_effort=EFFORT,
                    messages=[{'role': 'user', 'content': 'Give the capital of France and its approximate population in millions.'}],
                    response_format={'type': 'json_schema', 'json_schema': {'name': 'city', 'schema': schema, 'strict': True}})
                r = raw.parse()
                return raw, r, round((time.perf_counter()-t0)*1000, 1)
            finally: await c.close()
        raw, r, ms = run(go())
        usage = r.usage.model_dump(mode='json', exclude_none=True) if r.usage else None
        SPENT['tokens'] += (usage or {}).get('total_tokens', 0)
        rec['request'] = {'status': raw.status_code, 'request_id': raw.headers.get('x-request-id'), 'retries': raw.retries_taken, 'ms': ms, 'usage': usage,
                          'returned_model': r.model, 'finish_reason': r.choices[0].finish_reason, 'harness': False}
        jsonschema.validate(json.loads(r.choices[0].message.content), schema)
        assert usage is not None

@pytest.mark.live
def test_nv_08_long_session_continues_after_local_pruning(tmp_path):
    with evidence('pruning_continuation') as rec:
        cost = gate(10000); root = tmp_path/'ws'; root.mkdir()
        line = 'This line is filler text for a long-session pruning test of the agent harness.\n'
        (root/'big1.txt').write_text(line * 56); (root/'big2.txt').write_text(line * 55 + 'The code word is AMBER-17.\n')
        r = kernel_run(tmp_path, root, 'Read big1.txt with read_file, then read big2.txt with read_file, then reply with only the code word stated at the end of big2.txt.', cost, window=6100)
        rec['run'] = r
        rec['checks'] = {'prunes': [e for k, e in r['events'] if k == 'compaction']}
        assert r['status'] == 'unverified', r['reason']
        assert any(e['mode'] == 'prune' for e in rec['checks']['prunes']), 'no local pruning happened'
        assert 'AMBER-17' in r['answer'], r['answer']
        reconcile(r)

def test_compatible_read_timeout_covers_a_tool_call_sent_in_one_chunk():
    # ADR-0017 live: NVIDIA sent a write_file call after 94 s without a byte; a 90 s read timeout retried it until the run failed.
    from agent_harness.providers import TIMEOUT
    seen = []
    def handler(r):
        seen.append(r.extensions['timeout']); return httpx.Response(200, text='data: [DONE]\n\n', headers={'content-type': 'text/event-stream'})
    async def go(n):
        p = OpenAIChatProvider('m', openai_client(handler), max_output=n)
        try: await p.turn(p.start('t', []), [], lambda *a: None)
        except Exception: pass
        await p.close()
    asyncio.run(go(8192)); asyncio.run(go(256))
    assert seen[0]['connect'] == TIMEOUT and seen[0]['read'] >= 1000 and seen[1]['read'] == TIMEOUT
