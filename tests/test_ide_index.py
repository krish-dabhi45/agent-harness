import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
import pytest
from agent_harness.ide import Service
from agent_harness.index import CodeIndex
from agent_harness.types import Call, Turn
from agent_harness.tools import Tools
from test_harness import Scripted

class Fixture(Scripted):
    name='openai'; model='fixture'

def test_index_incremental_and_deletion(tmp_path):
    root=tmp_path/'workspace';root.mkdir(); (root/'a.py').write_text('def alpha(): return 1\n');(root/'b.py').write_text('class Beta: pass\n')
    (root/'.env').write_text('secret');(root/'x.py').symlink_to('/etc/passwd')
    idx=CodeIndex(root,tmp_path/'index.db',lambda x:root/x)
    assert idx.refresh()['changed']==2
    assert idx.refresh()['reused']==2
    assert idx.symbols('alpha')[0]['path']=='a.py'
    assert idx.search('Beta')[0]['path']=='b.py'
    (root/'a.py').write_text('def gamma(): return 2\n');(root/'b.py').unlink()
    s=idx.refresh();assert s['changed']==1 and s['deleted']==1
    assert not idx.symbols('alpha') and not idx.search('Beta') and idx.symbols('gamma')
    with pytest.raises(ValueError): idx.refresh(max_bytes=1)
    assert idx.symbols('gamma')
    assert not idx.search('secret')

def test_service_run_resume_and_permission(tmp_path):
    async def case():
        root=tmp_path/'workspace';root.mkdir(); messages=[]
        fixture=Fixture([Turn([Call('1','write_file',{'path':'a.py','content':'def alpha(): pass','expected_sha256':'absent'})]),Turn(text='done')])
        svc=Service(root,tmp_path/'state',messages.append,lambda *args:fixture)
        cfg={'provider':'openai','model':'fixture','allow_write':True}
        try:
            await svc.handle({'id':1,'op':'start','task':'make a file',**cfg,'pause_after_turns':1});await svc.active
            rid=next(m['run_id'] for m in messages if m.get('id')==1)
            assert (root/'a.py').exists();assert svc.state.load(rid)[0]=='paused'
            await svc.handle({'id':2,'op':'resume','run_id':rid,**cfg,'allow_write':False}); assert messages[-1]['ok'] is False
            await svc.handle({'id':3,'op':'resume','run_id':rid,**cfg});await svc.active
            assert svc.state.load(rid)[0]=='unverified';assert any(m.get('event')=='finished' and m['status']=='unverified' for m in messages)
            await svc.handle({'id':4,'op':'inspect','run_id':rid});assert messages[-1]['summary']['calls']==1
        finally:await svc.close()
    asyncio.run(case())

def test_service_readonly_and_cancel(tmp_path):
    class Slow(Fixture):
        async def turn(self,*args):await asyncio.sleep(60)
    async def case():
        root=tmp_path/'workspace';root.mkdir(); messages=[]
        svc=Service(root,tmp_path/'state',messages.append,lambda *args:Slow([]))
        cfg={'provider':'openai','model':'fixture','task':'inspect'}
        try:
            await svc.handle({'id':1,'op':'start',**cfg,'execution':'trusted-local'});assert not messages[-1]['ok']
            await svc.handle({'id':2,'op':'start',**cfg});rid=messages[-1]['run_id'];await asyncio.sleep(.02)
            await svc.handle({'id':3,'op':'start',**cfg});assert not messages[-1]['ok']
            await svc.handle({'id':4,'op':'cancel'});await asyncio.gather(svc.active,return_exceptions=True)
            assert svc.state.load(rid)[0]=='cancelled'
            assert any(m.get('status')=='cancelled' for m in messages)
            t=Tools(root,allow_write=False)
            try:assert 'write_file' not in t.entries and 'run_command' not in t.entries
            finally:await t.close()
        finally:await svc.close()
    asyncio.run(case())

def test_ide_stdio_real_process(tmp_path):
    import subprocess
    root=tmp_path/'repo';root.mkdir()
    env=os.environ.copy();env['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src');env.pop('OPENAI_API_KEY',None)
    msgs=[{'id':1,'op':'hello'},{'id':2,'op':'start','task':'test','provider':'openai','model':'explicit'}]
    r=subprocess.run([sys.executable,'-m','agent_harness.ide','--workspace',str(root),'--state-dir',str(tmp_path/'state')],input=''.join(json.dumps(m)+'\n' for m in msgs),text=True,capture_output=True,env=env,timeout=10)
    assert r.returncode==0,r.stderr
    out=[json.loads(l) for l in r.stdout.splitlines()];assert out[0]['protocol']==1 and 'OPENAI_API_KEY' in out[1]['error']

def test_capability_real_wheel_install_and_reuse(tmp_path):
    import zipfile
    from agent_harness.capabilities import CapabilityResolver
    root=tmp_path/'repo';root.mkdir()
    wheel=tmp_path/'fixturetool-1.0-py3-none-any.whl';dist='fixturetool-1.0.dist-info'
    contents={'fixturetool.py':'import sys\ndef main():\n print("fixturetool", " ".join(sys.argv[1:]))\n',f'{dist}/METADATA':'Metadata-Version: 2.1\nName: fixturetool\nVersion: 1.0\n',f'{dist}/WHEEL':'Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n',f'{dist}/entry_points.txt':'[console_scripts]\nfixturetool = fixturetool:main\n'}
    contents[f'{dist}/RECORD']=''.join(k+',,\n' for k in contents)+f'{dist}/RECORD,,\n'
    with zipfile.ZipFile(wheel,'w') as z:
        for k,v in contents.items():z.writestr(k,v)
    catalog=tmp_path/'catalog.json';entry={'entrypoint':'fixturetool','wheels':[{'path':str(wheel),'sha256':hashlib.sha256(wheel.read_bytes()).hexdigest()}]};catalog.write_text(json.dumps({'fixture':entry}))
    async def case():
        r=CapabilityResolver(catalog,tmp_path/'cache',root)
        a=await r.run('fixture',['hello']);assert a.ok,a.text;assert 'provisioned and verified' in a.text and 'fixturetool hello' in a.text
        b=await r.run('fixture',['again']);assert b.ok and 'cached capability' in b.text
        assert not (await r.run('unknown',[])).ok
        entry['wheels'][0]['sha256']='0'*64;catalog.write_text(json.dumps({'fixture':entry}));r=CapabilityResolver(catalog,tmp_path/'cache',root);c=await r.run('fixture',[]);assert not c.ok and 'hash mismatch' in c.text
    asyncio.run(case())
