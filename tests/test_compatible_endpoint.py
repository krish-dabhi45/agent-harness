"""ADR-0013: an OpenAI-compatible Chat Completions endpoint with documented request limits (NVIDIA-hosted
thinkingmachines/inkling-2-small: four image parts per request including history, reasoning_effort, max_tokens including
reasoning, usage details, final usage chunk with empty choices). Real openai SDK over an in-memory httpx MockTransport
(MOCK server, real SDK parsing); the mock enforces the documented 422 image rule. No network, no keys."""
import asyncio, json, re, struct, zlib
import httpx
from openai import AsyncOpenAI
from agent_harness import models
from agent_harness.ide import Service
from agent_harness.kernel import Kernel
from agent_harness.providers import OpenAIChatProvider, breakdown
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call, Result, Turn
from test_phase2_providers import Metered

MODEL = 'thinkingmachines/inkling-2-small'
def run(coro): return asyncio.run(coro)
def sse(*events): return ''.join(f'data: {json.dumps(e)}\n\n' for e in events)+'data: [DONE]\n\n'
def chunk(delta=None, finish=None, usage=None):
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
    first = sse(chunk({'role':'assistant','reasoning_content':'Need the file. '}), chunk({'reasoning_content':'Read it.'}),
        chunk({'tool_calls':[{'index':0,'id':'a','type':'function','function':{'name':'read_file','arguments':'{"pa'}}]}),
        chunk({'tool_calls':[{'index':0,'function':{'arguments':'th":"x.py"}'}}]}), chunk({},'tool_calls'),
        chunk(usage=usage(1000, 300, r=250, cached=600)))  # documented: the final usage event can have an empty choices array
    second = sse(chunk({'reasoning_content':'Done.'}), chunk({'content':'It adds.'}), chunk({},'stop'), chunk(usage=usage(1400, 50, r=20)))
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
    body = sse(chunk({'content':'ok'}), chunk({},'stop'), chunk(usage={'prompt_tokens':100,'completion_tokens':10,'total_tokens':400}))
    async def case():
        p = OpenAIChatProvider(MODEL, client(lambda r: stream(body))); t = await p.turn(p.start('t', []), [], lambda *a: None); await p.close(); return t
    assert run(case()).tokens == 400

def test_image_limit_keeps_user_image_and_newest_tool_images(tmp_path):
    """Five screenshots over five turns plus one attached image: the server (documented rule) rejects >4 image parts with 422."""
    (tmp_path/'shot.png').write_bytes(png()); sent = []
    def handler(req):
        body = json.loads(req.content); sent.append(body)
        if len(image_parts(body['messages'])) > 4: return httpx.Response(422, json={'error':{'message':'combined four-image request limit'}})
        n = len(sent)
        if n <= 5: return stream(sse(chunk({'tool_calls':[{'index':0,'id':f'c{n}','type':'function','function':{'name':'read_image','arguments':'{"path":"shot.png"}'}}]}),
                                     chunk({},'tool_calls'), chunk(usage=usage(2000*n, 20))))
        return stream(sse(chunk({'content':'done'}), chunk({},'stop'), chunk(usage=usage(9000, 5))))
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
            assert status == 'unverified' and p.caps == [300] and data['reservation'] == {'turn':0,'input':100,'input_basis':'exact','output':300,'remaining':400}
            # Without strict reservation the documented ADR-0006 overshoot is possible, and it is recorded.
            p = Metered([Turn(text='done', tokens=1500)]); k = Kernel(p, t, s, max_tokens=1000)
            status, data = await k.run(k.create('t')); assert data['budget_overshoot'] == 500
            assert data['token_breakdown']['unreported'] == {'input':1,'output':1,'reasoning':1,'cached':1}
        finally: await t.close(); s.close()
    run(case())

def test_service_settings_for_the_compatible_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://integrate.api.nvidia.com/v1'); monkeypatch.delenv('AGENT_HARNESS_OPENAI_API', raising=False)
    assert models.endpoint('openai')['api'] == 'openai-chat', 'a non-OpenAI host uses Chat Completions, never Responses compaction'
    async def catalog(provider): return [{'id':MODEL}]
    body = sse(chunk({'content':'done'}), chunk({},'stop'), chunk(usage=usage(10, 1)))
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
    body = sse(chunk({'content':'<html>'}), chunk({},'length'), chunk(usage=usage(100, 2048)))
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
