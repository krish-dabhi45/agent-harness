"""Prompt caching request shapes (real SDKs, mock HTTP; not live). Official endpoints get the SDK-supported caching
parameters; any other base URL gets none. Cache hit rates need live runs and are not claimed here."""
import asyncio, json
import httpx
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI
from agent_harness.kernel import Kernel
from agent_harness.providers import AnthropicProvider, OpenAIProvider
from agent_harness.state import State
from agent_harness.tools import Tools
from test_compaction import DONE, USAGE, oai_response, sse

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
        return httpx.Response(200, text=sse(ev), headers={'content-type': 'text/event-stream'})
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
