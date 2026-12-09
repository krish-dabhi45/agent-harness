import asyncio, hashlib, json, os, sys, time
from pathlib import Path
from types import SimpleNamespace as NS
import httpx
import pytest
from agent_harness.types import Call, Turn, Result
from agent_harness.tools import Tools, schema, image_data
from agent_harness.execution import Executor, subprocess_run
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.providers import OpenAIProvider, AnthropicProvider, decode_call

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
    p.write_bytes(b'not image');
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
