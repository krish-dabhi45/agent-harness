"""LIVE qualification of the selected endpoint (ADR-0014): thinkingmachines/inkling-2-small at integrate.api.nvidia.com
through the existing openai adapter (Chat Completions). Opt-in; real authenticated requests; real token use.

Enable (operator, local shell; never paste the key into chat):
  AGENT_HARNESS_LIVE=1  OPENAI_API_KEY=<key>  OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
  AGENT_HARNESS_LIVE_TOKEN_CEILING=<aggregate tokens for this whole session>   (required: no default spend)
Optional: AGENT_HARNESS_LIVE_MAX_OUTPUT (completion cap per request, default 2048),
          AGENT_HARNESS_LIVE_REASONING_EFFORT (default medium), AGENT_HARNESS_LIVE_EVIDENCE (default docs/evidence/adr0014/live).
Run:  PYTHONPATH=src .venv/bin/python -m pytest -m live -rs -s -p no:randomly tests/test_live_nvidia.py
Tests run in file order (priority). Each reserves its cap from the ceiling first; when the remainder is too small it is
BLOCKED (skipped), never passed. One JSON line per test goes to live-results.jsonl: endpoint, models, UTC time, run id,
per-request status / request id / retries / latency / usage / settings / estimate, tool calls, verifier outcome, outcome.
No credentials, headers, prompts or reasoning text are recorded."""
import asyncio, base64, contextlib, json, os, struct, subprocess, sys, time, zlib
from datetime import datetime, timezone
from pathlib import Path
import pytest
from agent_harness import models
from agent_harness.execution import Executor
from agent_harness.ide import Service
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.tools import Tools

pytestmark = pytest.mark.live
NV_URL, MODEL = 'https://integrate.api.nvidia.com/v1', 'thinkingmachines/inkling-2-small'
REPO = Path(__file__).resolve().parents[1]
MAX_OUTPUT = int(os.environ.get('AGENT_HARNESS_LIVE_MAX_OUTPUT') or 2048)
EFFORT = os.environ.get('AGENT_HARNESS_LIVE_REASONING_EFFORT') or 'medium'
SPENT = {'tokens': 0}
def run(coro): return asyncio.run(coro)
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
    rec = {'test': test, 'utc_start': utc(), 'endpoint': models.endpoint('openai')['base_url'] if os.environ.get('OPENAI_BASE_URL') else None,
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
    s = State(tmp_path/'state.db'); t = Tools(root, executor, blobs=tmp_path/'blobs', allow_write=write); p = models.provider('openai', MODEL)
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

def png(rgb, n=16):
    raw = b''.join(b'\x00' + bytes(rgb) * n for _ in range(n))
    c = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    return b'\x89PNG\r\n\x1a\n' + c(b'IHDR', struct.pack('>IIBBBBB', n, n, 8, 2, 0, 0, 0)) + c(b'IDAT', zlib.compress(raw)) + c(b'IEND', b'')

# --- tests, in priority order ----------------------------------------------------------------------------------------

def test_nv_01_model_discovery_through_the_cli(tmp_path):
    with evidence('model_discovery') as rec:
        gate(0); ws = tmp_path/'ws'; ws.mkdir()
        p = subprocess.run([sys.executable, '-m', 'agent_harness.cli', '--list-models', '--provider', 'openai', '--state-dir', str(tmp_path/'state'), '--workspace', str(ws)],
                           capture_output=True, text=True, env={**os.environ, 'PYTHONPATH': str(REPO/'src')}, timeout=120)
        rec['cli_exit'] = p.returncode
        listed = run(models.list_models('openai'))
        entry = next((m for m in listed if m['id'] == MODEL), None)
        rec.update(models_listed=len(listed), entry=entry, cli_lists_model=MODEL in p.stdout)
        assert p.returncode == 0 and MODEL in p.stdout and entry, (p.returncode, p.stderr[-300:])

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

def test_nv_03_guaranteed_budget_refuses_without_a_bound(tmp_path):
    with evidence('guaranteed_budget_refusal') as rec:
        gate(0); root = tmp_path/'ws'; root.mkdir(); s = State(tmp_path/'s.db'); t = Tools(root); p = models.provider('openai', MODEL)
        async def go():
            try: k = Kernel(p, t, s, max_tokens=1000, strict_tokens='guaranteed'); rid = k.create('Reply pong.'); await k.run(rid); return rid
            finally: await t.close(); await p.close()
        r = summary(s, run(go())); s.close(); rec['run'] = r
        assert r['status'] == 'blocked' and 'no defensible upper bound' in r['reason'] and r['requests'] == [] and r['tokens_used'] == 0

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

def test_nv_06_images_four_part_limit_and_accumulation(tmp_path):
    with evidence('images') as rec:
        # Not strict: the reservation estimate counts 2,000 tokens per image (the per-image cost is undocumented), so four
        # images reserve more than this test's cap; the output cap and the recorded overshoot bound it instead.
        cost = gate(12000); root = tmp_path/'ws'; root.mkdir()
        for i, rgb in enumerate(((255, 0, 0), (0, 160, 0), (255, 220, 0), (255, 255, 255), (0, 0, 255)), 1): (root/f'c{i}.png').write_bytes(png(rgb))
        r = kernel_run(tmp_path, root, 'Call read_image on c1.png, c2.png, c3.png, c4.png and c5.png, in that order. After all five, reply with only the colour of c5.png as one lowercase word.', cost, strict=False)
        rec['run'] = r
        parts = [q['image_parts'] for q in r['requests']]
        rec['checks'] = {'image_parts_per_request': parts, 'replacements': sum(e['replaced'] for k, e in r['events'] if k == 'image_limit')}
        assert r['status'] == 'unverified', r['reason']
        assert max(parts) <= 4 and 4 in parts and rec['checks']['replacements'] >= 1, parts
        assert sum(1 for a in r['actions'] if a['name'] == 'read_image' and a['ok']) == 5
        assert 'blue' in r['answer'].lower(), r['answer']
        reconcile(r)

def test_nv_07_structured_output_endpoint_capability():
    """Endpoint capability only (direct SDK call): the harness itself does not use response_format."""
    with evidence('structured_output_endpoint') as rec:
        gate(MAX_OUTPUT + 500)
        import jsonschema
        schema = {'type': 'object', 'additionalProperties': False, 'required': ['city', 'population_millions'],
                  'properties': {'city': {'type': 'string'}, 'population_millions': {'type': 'number', 'minimum': 0}}}
        async def go():
            c = models.client('openai')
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
