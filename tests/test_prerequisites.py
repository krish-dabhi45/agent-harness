"""ADR-0014 execution prerequisites (DETERMINISTIC; the model is a scripted mock): T01 multi-file patch transaction and
rollback, Q03 temporary tampering, Q07 durable approval stop and continuation, K07 guaranteed budget mode and request
records, Q08 evidence-manifest ownership. Real kernel, State, Service, file tools; real bubblewrap where available."""
import asyncio, hashlib, json, os, subprocess, sys
import httpx, pytest
from openai import AsyncOpenAI
from agent_harness.execution import Executor
from agent_harness.ide import Service
from agent_harness.kernel import Kernel
from agent_harness.providers import FixtureProvider, OpenAIChatProvider
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call, Turn
from test_harness import Scripted
from test_phase2_providers import Metered
from test_verification import PYTEST, repo, ADD_TEST

sha = lambda b: hashlib.sha256(b).hexdigest()
def go(coro): return asyncio.run(coro)
def call(t, name, **a): return go(t.invoke(Call('c', name, a)))

# --- T01: multi-file patch manifest -------------------------------------------------------------------------------

def test_t01_patch_is_all_or_nothing(tmp_path):
    (tmp_path/'a.py').write_text('x = 1\n'); (tmp_path/'b.py').write_text('y = 2\n'); t = Tools(tmp_path, blobs=tmp_path.parent/'blobs')
    try:
        ha, hb = sha(b'x = 1\n'), sha(b'y = 2\n')
        r = call(t, 'apply_patch', changes=[{'path':'a.py','expected_sha256':ha,'old_text':'x = 1','new_text':'x = 10'},
                                            {'path':'b.py','expected_sha256':'0'*64,'content':'y = 20\n'}, {'path':'c.py','expected_sha256':'absent','content':'z\n'}])
        assert not r.ok and r.code == 'CONFLICT' and 'Nothing was written' in r.text and r.mutations == []
        assert (tmp_path/'a.py').read_text() == 'x = 1\n' and not (tmp_path/'c.py').exists(), 'a stale precondition anywhere writes nothing'
        r = call(t, 'apply_patch', changes=[{'path':'a.py','expected_sha256':ha,'old_text':'x = 1','new_text':'x = 10'},
                                            {'path':'b.py','expected_sha256':hb,'content':'y = 20\n'}, {'path':'c.py','expected_sha256':'absent','content':'z\n'}])
        assert r.ok and [m['path'] for m in r.mutations] == ['a.py','b.py','c.py'] and (tmp_path/'a.py').read_text() == 'x = 10\n'
        u = go(t.undo(r.mutations))  # owned-change rollback of the whole manifest (preimages from the blob store)
        assert u.ok and (tmp_path/'a.py').read_text() == 'x = 1\n' and (tmp_path/'b.py').read_text() == 'y = 2\n' and not (tmp_path/'c.py').exists()
        assert call(t, 'apply_patch', changes=[{'path':'a.py','expected_sha256':ha,'content':'1'},{'path':'./a.py','expected_sha256':ha,'content':'2'}]).code == 'INVALID_ARGUMENT'
        assert call(t, 'apply_patch', changes=[{'path':'.env','expected_sha256':'absent','content':'K=1'}]).code == 'DENIED'
    finally: go(t.close())

def test_t01_failure_during_writes_restores_written_files(tmp_path, monkeypatch):
    (tmp_path/'a.py').write_text('a\n'); (tmp_path/'b.py').write_text('b\n'); t = Tools(tmp_path)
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
    (tmp_path/'a.py').write_text('a\n'); (tmp_path/'b.py').write_text('b\n'); t = Tools(tmp_path)
    c = Call('p', 'apply_patch', {'changes':[{'path':'a.py','expected_sha256':sha(b'a\n'),'content':'A\n'},{'path':'b.py','expected_sha256':sha(b'b\n'),'content':'B\n'}]})
    i = t.intent(c); assert i['effect'] == 'file_patch' and len(json.loads(i['path'])) == 2
    assert t.reconcile(i) == 'NOT_APPLIED'
    (tmp_path/'a.py').write_text('A\n'); assert t.reconcile(i) == 'UNKNOWN', 'a partial write is never guessed'
    (tmp_path/'b.py').write_text('B\n'); assert t.reconcile(i) == 'APPLIED'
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

def _service(tmp_path, turns):
    f = tmp_path/'fixture.json'; f.write_text(json.dumps(turns)); root = tmp_path/'ws'; root.mkdir(exist_ok=True); msgs = []
    async def catalog(provider): return [{'id': str(f)}]
    return root, msgs, lambda: Service(root, tmp_path/'state', msgs.append, lambda prov, m: FixtureProvider(m), catalog=catalog), str(f)

def test_q07_approval_stops_before_effects_and_survives_a_restart(tmp_path):
    turns = [{'calls':[{'id':'w1','name':'write_file','arguments':{'path':'out.txt','content':'hello\n','expected_sha256':'absent'}},
                       {'id':'l1','name':'list_files','arguments':{}}]}, {'text':'done'}]
    root, msgs, make, model = _service(tmp_path, turns)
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
    root, msgs, make, model = _service(tmp_path, turns)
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
        ev = tmp_path/'docs'/'evidence'/d; ev.mkdir(parents=True); (ev/'r.txt').write_text('ok\n'); (ev/'SHA256SUMS').write_text(f'{sha(b"ok" + bytes([10]))}  r.txt\n')
    (tmp_path/'docs'/'requirement-ledger.json').write_text(json.dumps([{'test_id':d,'status':'PASSED','evidence_ids':[f'docs/evidence/{d}/r.txt']} for d in ('a','b')]))
    assert set(check(tmp_path)['manifests'].values()) == {'unknown (no git repository)'}
    git('init', '-q'); git('add', 'docs/evidence/a'); git('commit', '-qm', 'a')
    r = check(tmp_path)
    assert r['manifests'] == {'docs/evidence/a/SHA256SUMS': 'committed', 'docs/evidence/b/SHA256SUMS': 'untracked'} and 'not committed' in r['release']
    (tmp_path/'docs'/'evidence'/'a'/'r.txt').write_text('edited\n'); (tmp_path/'docs'/'evidence'/'a'/'SHA256SUMS').write_text(f'{sha(b"edited" + bytes([10]))}  r.txt\n')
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
    rows = [json.loads(l) for l in (Path(__file__).parents[1]/'docs/evidence/adr0014/live/live-results.jsonl').read_text().splitlines()]
    first = [r for row in rows for r in walk(row) if r['estimate'] == r['chars_estimate'] and not r.get('image_parts')]
    assert len(first) >= 5
    for r in first:
        chars = r['chars_estimate']*CHARS_PER_TOKEN  # the recorded estimate is chars // 3
        assert chars//FIRST_CHARS_PER_TOKEN >= r['input'], r

def test_identical_read_only_calls_are_not_repeated_endlessly(tmp_path):
    """ADR-0015 (live): a model re-sent one identical web_fetch dozens of times (1.4M tokens). The third identical call in a
    message returning the same output is replaced by a short note; changed arguments still run."""
    import asyncio, json
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel
    from agent_harness.state import State
    from agent_harness.tools import Tools
    from agent_harness.types import Call, Turn
    from test_harness import Scripted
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
            k = Kernel(Scripted(turns), t, s); rid = k.create('read'); r = await k.run(rid); return r, {a['call_id']: a['code'] for a in s.actions(rid)}
        finally: await t.close(); s.close()
    (status, data), codes = asyncio.run(case())
    assert status == 'unverified' and fetched == [('https://example.org/kjv.txt', None)]*3 + [('https://example.org/kjv.txt', 'Psalms')]
    third = [h for h in data['history'] if h.get('tool') == 'f3'][0]
    assert codes['f3'] == 'CONFLICT' and 'find or offset' in third['text'] and codes['f4'] in (None, '')

def test_identical_commands_repeat_only_after_a_file_change(tmp_path):
    """ADR-0015 (live): the same awk command ran 15+ times. A third identical run_command with the same output is replaced by a note, unless a file changed."""
    import asyncio, hashlib
    from agent_harness.execution import Executor
    from agent_harness.kernel import Kernel
    from agent_harness.state import State
    from agent_harness.tools import Tools
    from agent_harness.types import Call, Turn
    from test_harness import Scripted
    import sys
    root = tmp_path/'ws'; root.mkdir(); (root/'a.txt').write_text('x\n')
    cmd = lambda i: Turn([Call(f'c{i}', 'run_command', {'argv': [sys.executable, '-c', 'print(1)']})])
    h = hashlib.sha256(b'x\n').hexdigest()
    turns = [cmd(1), cmd(2), cmd(3), Turn([Call('w', 'write_file', {'path': 'a.txt', 'content': 'y\n', 'expected_sha256': h})]), cmd(4), Turn(text='done')]
    s = State(tmp_path/'s.db'); t = Tools(root, Executor(root, 'trusted-local'))
    async def case():
        try:
            k = Kernel(Scripted(turns), t, s); rid = k.create('x'); await k.run(rid); return {a['call_id']: a['code'] for a in s.actions(rid)}
        finally: await t.close(); s.close()
    codes = asyncio.run(case())
    assert codes['c3'] == 'CONFLICT' and codes['c4'] in (None, ''), codes
