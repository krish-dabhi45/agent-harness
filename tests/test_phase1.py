"""Phase 1 safe-kernel tests. The model is a scripted MOCK; files, SQLite, subprocesses, locks and hashes are real."""
import asyncio, hashlib, json, os, sqlite3, subprocess, sys
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from agent_harness import cli
from agent_harness.execution import Executor
from agent_harness.ide import Service
from agent_harness.kernel import Kernel
from agent_harness.providers import decode_call
from agent_harness.security import MARKER, redact
from agent_harness.state import State, SCHEMA_VERSION
from agent_harness.tools import Tools
from agent_harness.types import Call, Turn
from test_harness import Scripted

SRC=str(Path(__file__).resolve().parents[1]/'src')
def run(coro): return asyncio.run(coro)
def sha(b): return hashlib.sha256(b).hexdigest()
class Crash(BaseException):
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
        raise Crash()
    t.batch=batch

@pytest.mark.parametrize('after_effect,expected',[(False,'NOT_APPLIED'),(True,'APPLIED')])
def test_k06_crash_around_file_effect_is_reconciled_by_hash(tmp_path,after_effect,expected):
    async def case():
        turns=[Turn([Call('1','write_file',{'path':'a.py','content':'new\n','expected_sha256':'absent'})]),Turn(text='done')]
        root,s,t,k=_kernel(tmp_path,turns)
        try:
            rid=k.create('task'); _crash_batch(t,after_effect)
            with pytest.raises(Crash): await k.run(rid)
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
            with pytest.raises(Crash): await k.run(rid)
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
            with pytest.raises(Crash): await k.run(rid)
            await t.close()
            await svc.handle({'id':1,'op':'resume','run_id':rid,**cfg}); assert messages[-1]['ok'] is False
            await svc.handle({'id':2,'op':'recover','run_id':rid,**cfg}); r=messages[-1]
            assert r['ok'] and r['status']=='paused' and svc.state.actions(rid)[0]['status']=='APPLIED'
            await svc.handle({'id':3,'op':'resume','run_id':rid,**cfg}); await svc.active
            assert svc.state.load(rid)[0]=='unverified' and (root/'a.py').read_text()=='x\n'
        finally: await svc.close()
    run(case())
