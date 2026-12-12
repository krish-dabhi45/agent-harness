"""ADR-0016 M1: an optional persistent objective around the kernel (Codex ext/goal pattern, docs/evidence/adr0016.json#m0/upstream-reviews.md#codex).
The objective lives in the run's persisted data, outside the conversation history, and is restated after compaction
(Kernel._pinned). Three completions stay separate:
- model response: the model stops calling tools;
- execution segment: one Kernel.run, ended by a status;
- verified objective: the operator's check passed (checks_passed).

A model that finishes without a check is `complete_unverified`, never verified. Automatic continuation needs four things:
- cumulative budget left;
- no blocker (approval, unknown effect, verifier tampering, context exhaustion, operator steering);
- a resumable segment status;
- evidence of progress in the last segment: file changes, new successful device observations (verification work), or an
  improving check.

One segment without progress gets a single bounded replanning prompt. A second one stops the objective (blocked)."""
import time, uuid

STATUSES = ('active', 'paused', 'blocked', 'budget_limited', 'complete_unverified', 'verified')
# Segment statuses after which more work can usefully continue automatically.
CONTINUABLE = ('budget_exhausted', 'incomplete')
MAX_SEGMENTS = 10

def create(data, text, *, budget_tokens=None, budget_seconds=None, max_segments=MAX_SEGMENTS, constraints=()):
    """Attach an objective to a new run's data. Budgets are cumulative over all segments; None = no limit of that kind."""
    for name, v in (('budget_tokens', budget_tokens), ('budget_seconds', budget_seconds)):
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v <= 0): raise ValueError(f'objective {name} must be a positive integer or null')
    if not isinstance(max_segments, int) or isinstance(max_segments, bool) or not 1 <= max_segments <= 1000: raise ValueError('objective max_segments must be 1-1000')
    if not isinstance(constraints, (list, tuple)) or len(constraints) > 32 or any(not isinstance(c, str) or len(c) > 2000 for c in constraints): raise ValueError('objective constraints must be up to 32 strings')
    if not isinstance(text, str) or not text.strip(): raise ValueError('objective text required')
    data['objective'] = text
    data['objective_state'] = {'id': uuid.uuid4().hex[:16], 'status': 'active', 'constraints': list(constraints),
        'completion': 'operator check passes' if data.get('verify') else 'no operator check: model completion is recorded as unverified',
        'budgets': {'tokens': budget_tokens, 'seconds': budget_seconds, 'segments': max_segments},
        'start': {'tokens': data.get('tokens_used', 0), 'api_attempts': data.get('api_attempts', 0), 'at': time.time(), 'unknown': _unknown(data)},
        'used': {'tokens': 0, 'seconds': 0.0, 'segments': 0, 'api_attempts': 0}, 'segments': [], 'replans': 0, 'stop_reason': None}
    return data['objective_state']

def _unknown(data): return data.get('tokens_unknown_requests', 0) + data.get('tokens_unknown_turns', 0)

def raise_budget(o, *, tokens=None, seconds=None, segments=None):
    """The operator's explicit authorization of more work: new cumulative totals, never below what is already used."""
    for kind, v in (('tokens', tokens), ('seconds', seconds), ('segments', segments)):
        if v is None: continue
        if not isinstance(v, int) or isinstance(v, bool) or v <= o['used'][kind]: raise ValueError(f'objective {kind} budget must be an integer above the {o["used"][kind]} already used')
        o['budgets'][kind] = v
    if o['status'] == 'budget_limited': o['status'], o['stop_reason'] = 'paused', None

def exhausted(o, data):
    """Why no further inference is authorized for the objective, or None. Unknown usage is never counted as zero."""
    b, u = o['budgets'], o['used']
    if b['tokens'] is not None and (n := _unknown(data) - o['start'].get('unknown', 0)) > 0:
        return f'token usage of {n} model request(s) is unknown, so the {b["tokens"]}-token budget cannot be verified'
    for kind, unit in (('tokens', ''), ('seconds', ' s'), ('segments', '')):
        if b[kind] is not None and u[kind] >= b[kind]: return f'objective {kind} budget used: {u[kind]}{unit} of {b[kind]}{unit}'
    return None

def active(data): return (data.get('objective_state') or {}).get('status') in ('active', 'paused')

def decide(status, data, o, seg_start):
    """Record the segment that just ended and return ('continue', prompt) or ('stop', None); sets o['status'] and stop_reason."""
    used = o['used']; used['segments'] += 1
    used['tokens'] = data.get('tokens_used', 0) - o['start']['tokens']; used['api_attempts'] = data.get('api_attempts', 0) - o['start']['api_attempts']
    used['seconds'] = round(used['seconds'] + time.time() - seg_start['at'], 1)
    mutations = data.get('mutations', 0) - seg_start['mutations']
    observed = (data.get('progress') or {}).get('device_new', 0) - seg_start.get('device_new', 0)  # new device evidence: verification work
    v = (data.get('verification') or {}).get('counts') or {}
    o['segments'].append({'n': used['segments'], 'status': status, 'reason': (data.get('reason') or '')[:300], 'tokens': data.get('tokens_used', 0) - seg_start['tokens'],
                          'mutations': mutations, 'device_observations': observed, 'verification': {k: v.get(k) for k in ('passed', 'failed', 'total')} if v else None})
    def stop(st, why): o['status'], o['stop_reason'] = st, why; return 'stop', None
    if status == 'checks_passed': return stop('verified', data.get('reason'))
    if status == 'unverified': return stop('complete_unverified', 'the model finished; no operator check exists to verify the objective')
    if status in ('cancelled', 'paused') and data.get('code') != 'CONTEXT_BUDGET_EXHAUSTED':
        return stop('paused', f'{status}: {data.get("reason")}')  # operator steering, approval or cancellation decides what happens next
    if status not in CONTINUABLE: return stop('blocked', f'{status}: {data.get("reason")}')
    if (why := exhausted(o, data)): return stop('budget_limited', why)
    progressed = mutations > 0 or observed > 0 or _improved(o)
    if not progressed:
        if o['replans'] >= 1: return stop('blocked', f'no evidence of progress (file changes, new device observations or an improving check) in two segments; last: {status}: {data.get("reason")}')
        o['replans'] += 1
    return 'continue', prompt(o, status, data, replan=not progressed)

def _improved(o):
    v = [s['verification'] for s in o['segments'] if s['verification']]
    return len(v) >= 2 and (v[-1]['passed'] or 0) > (v[-2]['passed'] or 0)

def prompt(o, status, data, replan=False):
    b, u = o['budgets'], o['used']
    left = ', '.join(f'{k} {b[k]-u[k]:g}' for k in ('tokens', 'seconds', 'segments') if b[k] is not None) or 'no cumulative limit'
    text = [f'[objective {o["id"]}: automatic continuation {u["segments"]+1}]',
            f'The last segment ended with {status}: {(data.get("reason") or "")[:200]}', f'Budget left: {left}.',
            'Audit the objective requirement by requirement against evidence in the workspace (files, command output, check results). '
            'Do only what is still missing; do not redo completed work. Completion counts only when it is proven by a check or evidence, not by finding no obvious gap.']
    if o['constraints']: text.insert(1, 'Constraints: ' + '; '.join(o['constraints']))
    failed = (data.get('progress') or {}).get('failed') or []
    if failed: text.append('Strategies that already failed (do not retry them or a variant): ' + ' | '.join(f"{f['what']}: {'; '.join(f['calls'])[:300]}" for f in failed[-5:]))
    if replan: text.append('The last segment changed no files and improved no check. First write a short revised plan (what failed, what you will do differently), then act on it. '
                           'If the objective cannot be reached, stop and state the exact blocker.')
    return '\n'.join(text)

async def pursue(k, rid, emit, pause=None):
    """Run segments of `rid` until the objective stops; returns the last (status, data) of the kernel."""
    while True:
        st, data = k.state.load(rid); o = data['objective_state']
        if (why := exhausted(o, data)):  # e.g. an operator message on a used budget: no inference without new authorization
            o['status'], o['stop_reason'] = 'budget_limited', why; k.state.save(rid, st, data); emit('objective', {'id': o['id'], 'status': o['status'], 'used': o['used'], 'stop_reason': why}); return st, data
        seg_start = {'at': time.time(), 'tokens': data.get('tokens_used', 0), 'mutations': data.get('mutations', 0), 'device_new': (data.get('progress') or {}).get('device_new', 0)}
        status, data = await k.run(rid, pause_after_turns=pause)
        o = data['objective_state']; verdict, text = decide(status, data, o, seg_start)
        if verdict == 'continue': o['status'] = 'active'
        k.state.save(rid, status, data)
        ev = {'id': o['id'], 'status': o['status'], 'segment': o['segments'][-1], 'used': o['used'], 'stop_reason': o['stop_reason']}
        k.state.event(rid, 'objective', ev); emit('objective', ev)
        if verdict == 'stop': return status, data
        k.follow_up(rid, text)
