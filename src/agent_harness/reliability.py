"""ADR-0016 M1: the one physical-request retry policy, repeated-call cycle detection and evidence-based stagnation.
Sources (docs/evidence/adr0016.json#m0/upstream-reviews.md): retry classes, Retry-After precedence and jitter from Kilo Code retry.ts L26-121; SDK
retries disabled so attempts never multiply (Kilo llm.ts L510); retry-after ceiling from OpenCode model-retry.ts L11-20;
cycles of length 1-5 over sorted-key call hashes from Gemini CLI loopDetectionService.ts L313-349; two strikes from
Gemini client.ts L791-899; no-progress counters from Codex ext/goal accounting.rs L155-246."""
import email.utils, hashlib, json, random, re, time

MAX_ATTEMPTS = 6            # physical requests per model turn: the first plus five retries (Kilo RETRY_MAX_RETRIES = 5)
INITIAL_DELAY = 2.0         # seconds; doubles per retry
MAX_DELAY_NO_HEADER = 30.0  # without a server hint (Kilo RETRY_MAX_DELAY_NO_HEADERS)
MAX_RETRY_AFTER = 900.0     # a server hint is honoured up to 15 min (OpenCode); longer waits stop the run instead
JITTER = 0.25               # additive, 0..+25 %
# 429 without a server hint: rate windows clear in minutes, not seconds (ADR-0016 live: NVIDIA 429 outlasted 2-30 s backoff)
RATE_INITIAL_DELAY, RATE_MAX_DELAY = 10.0, 120.0
TRANSIENT = frozenset({'rate_limited', 'server', 'overloaded', 'timeout', 'connection'})
INCOMPLETE_RETRIES = 2      # a response that ended without a finish reason and without usable output (Kilo)

def classify(category):
    """'transient' (retry with backoff) or 'permanent' (stop now) for a providers.error_category() category."""
    return 'transient' if category in TRANSIENT else 'permanent'

def retry_after(exc):
    """Seconds the server asked to wait (retry-after-ms, then retry-after as seconds or an HTTP date), or None."""
    headers = getattr(getattr(exc, 'response', None), 'headers', None) or {}
    try:
        if (ms := headers.get('retry-after-ms')) is not None: return max(0.0, float(ms) / 1000)
        if (v := headers.get('retry-after')) is not None:
            try: return max(0.0, float(v))
            except ValueError:
                when = email.utils.parsedate_to_datetime(v)
                return max(0.0, when.timestamp() - time.time()) if when else None
    except (TypeError, ValueError, AttributeError): return None
    return None

def delay(attempt, hint=None, rand=random.random, category=None):
    """Wait before retry number `attempt` (1-based). A server hint wins; otherwise capped exponential with additive jitter,
    slower for rate limits."""
    if hint is not None: return hint
    first, cap = (RATE_INITIAL_DELAY, RATE_MAX_DELAY) if category == 'rate_limited' and INITIAL_DELAY else (INITIAL_DELAY, MAX_DELAY_NO_HEADER)
    base = first * 2 ** (attempt - 1)
    return min(cap, base + base * JITTER * rand())

def call_key(name, arguments):
    if name.startswith('device_') and isinstance(arguments, dict):  # a new observation id per screen read hides navigation cycles
        arguments = {k: v for k, v in arguments.items() if k != 'observation'}
    return hashlib.sha256(json.dumps([name, arguments], sort_keys=True, default=str).encode()).hexdigest()[:16]

CYCLE_REPEATS = 5   # a cycle must repeat this many times in a row (Gemini TOOL_CALL_LOOP_THRESHOLD)
MAX_CYCLE = 5       # longest cycle checked (A, AB, ABC, ... up to 5 distinct steps)

def cycle(keys):
    """Length of the shortest cycle (1..MAX_CYCLE) that the tail of `keys` repeats CYCLE_REPEATS times, else 0."""
    for k in range(1, MAX_CYCLE + 1):
        n = k * CYCLE_REPEATS
        if len(keys) >= n and all(keys[-n + i] == keys[-k + i % k] for i in range(n)): return k
    return 0

STAGNANT_TURNS = 8  # consecutive model turns with no evidence of progress before a strike

class Progress:
    """Evidence of progress per turn, persisted in run data: file content the run has not produced before, or an output the
    run has not seen before (new information). Rewriting a file to content it already had (or toggling between two versions)
    is not progress. A turn with neither is stagnant. Two strikes: the first returns a note to the model, the second stops the
    run (blocked); the strike count only resets on an operator message. Each strike records the failed strategy."""
    def __init__(self, data):
        self.d = data.setdefault('progress', {'seen': [], 'stagnant': 0, 'strikes': 0, 'calls': []})
    def turn(self, calls, results):
        """Record one executed batch; returns None, 'note' (first strike) or 'stop' (second strike)."""
        d = self.d; seen = set(d['seen']); new = False
        for c, r in zip(calls, results):
            d['calls'] = (d['calls'] + [call_key(c.name, c.arguments)])[-MAX_CYCLE * CYCLE_REPEATS:]
            d['recent'] = (d.get('recent', []) + [_brief(c)])[-MAX_CYCLE * CYCLE_REPEATS:]
            h = hashlib.sha256(f'{c.name}{r.ok}{r.code}{_stable(r)}'.encode()).hexdigest()[:16]
            states = {hashlib.sha256(f"{m.get('path')}{m.get('after')}".encode()).hexdigest()[:16] for m in r.mutations or ()}
            if h not in seen or states - seen: new = True
            if c.name.startswith('device_') and r.ok and h not in seen: d['device_new'] = d.get('device_new', 0) + 1  # verification evidence (objective)
            seen |= states | {h}
        d['seen'] = list(seen)[-4096:]
        looping = cycle(d['calls'])
        d['stagnant'] = 0 if new and not looping else d['stagnant'] + 1
        if looping or d['stagnant'] >= STAGNANT_TURNS:
            d['strikes'] += 1; d['stagnant'] = 0
            d['last'] = f'the same {looping}-step tool-call cycle repeated {CYCLE_REPEATS} times' if looping else f'{STAGNANT_TURNS} turns without new file content or new tool output'
            d['failed'] = (d.get('failed', []) + [{'what': d['last'], 'calls': list(dict.fromkeys(d['recent'][-2 * (looping or MAX_CYCLE):])), 'last_result': _stable(results[-1])[:300] if results else ''}])[-10:]
            d['calls'] = []
            return 'stop' if d['strikes'] >= 2 else 'note'
        return None
    def reset(self): self.d.update(stagnant=0, strikes=0, calls=[])

def _brief(c):
    a = c.arguments if isinstance(c.arguments, dict) else {}
    return f'{c.name} ' + json.dumps({k: v for k, v in a.items() if k not in ('content', 'content_lines', 'new_text', 'old_text', 'observation')}, default=str)[:160]

def _stable(r):
    """Tool output without per-call identifiers (observation ids, timestamps) that make identical screens look new."""
    return re.sub(r'\b[0-9a-f]{12,64}\b|\b\d{10}(\.\d+)?\b|\bbytes=\d+', '#', r.text or '')  # bytes=: run_command's header length follows them
