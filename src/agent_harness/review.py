"""ADR-0019 §30-31: the independent visual and UX review of a submitted prototype (the evaluator worker).

The builder never reviews its own work for acceptance: the harness sends the journaled device captures (as numbered contact
sheets), the creative brief, the screen entries, the UX matrix and the measured layout findings to a reviewer model the operator
named, and validates what comes back. The builder's REVIEW.md self-check is never shown to the reviewer. The reviewer has no
tools, cannot write files and cannot approve: its result only decides whether the prototype goes back for repair or on to the
operator. A reviewer that is missing, fails or answers outside the schema gives VISUAL_REVIEW_BLOCKED, never a passing score.
Every request is charged to the run's cumulative usage. The rubric is uncalibrated until human-rated examples exist (§31)."""
import base64, hashlib, json, re, time
from pathlib import Path

RUBRIC_VERSION = 'adr0019-r1'
DIMENSIONS = (('identity', 'Product identity and originality', 20), ('composition', 'Composition and hierarchy', 15),
              ('journey', 'User-journey efficiency', 20), ('craft', 'Typography, colour and material', 15),
              ('assets', 'Asset quality and coherence', 10), ('states', 'Interaction states and motion', 10),
              ('platform', 'Platform and accessibility', 10))
PASS_MIN = 2                 # every dimension at least "competent execution"
SEVERITIES = ('critical', 'major', 'minor')
MAX_REVIEW_CYCLES = 3        # failing reviews per prototype before it goes to the operator with the failing review (§30)
PER_SHEET, SHEET_COLS, SHEET_STEP = 12, 4, 4  # captures per contact sheet, columns, pixel step (a 1080 px screen -> 270 px)
REVIEW_OUTPUT = 8192
TEXT_CAP = 9_000             # characters of design text sent per request
BLOCKED = 'VISUAL_REVIEW_BLOCKED'

PROMPT = '''You are an independent senior product designer reviewing a mobile app prototype before the product owner sees it.
You did not build it. Judge only what the screenshots show, against the product's own brief: a restrained or monochrome screen
can be right for a reading product, and a colourful one can still be badly composed. Penalise generic framework defaults,
palette-only variation, copied reference layouts and decoration without purpose. Do not invent what you cannot see.

Score each dimension 0-3: 0 missing or unacceptable, 1 substantial redesign required, 2 competent execution, 3 strong and refined.
{dimensions}

Screenshots (numbered on the attached contact sheet{plural}):
{captures}

Product brief and design contract (from DESIGN.md and PRD-2):
{design}

Measured findings from the harness (objective; advisory ones need your judgement):
{findings}

Answer with one JSON object and nothing else:
{{"scores": {{{score_keys}}},
 "findings": [{{"finding_id": "F1", "capture": "<file name from the list>", "screen_id": "SCR-nn", "state_id": "<state or default>",
   "dimension": "<one of {dim_keys}>", "severity": "critical|major|minor", "observed_defect": "<what you see>",
   "user_impact": "<why it matters to the user>", "recommended_change": "<the concrete change>", "verification_method": "<how to check it is fixed>"}}],
 "summary": "<two sentences>"}}'''

def _section(md, *names):
    from .design import section
    return section(md, *names).strip()

def _design_text(root, bind):
    rd = lambda r: (Path(root)/bind[r]).read_text(encoding='utf-8', errors='replace') if r in bind and (Path(root)/bind[r]).is_file() else ''
    from .prd import _sections
    dm, p2 = rd('design'), _sections(rd('prd2'))
    parts = [('Creative brief', _section(dm, 'Creative brief')), ('Visual language', _section(dm, 'Visual language', 'Art direction', 'Creative direction')),
             ('Screens', _section(dm, 'Screens')), ('Motion', _section(dm, 'Motion')),
             ('PRD-2 screen inventory', '\n'.join(p2.get('Screen inventory', ())).strip()), ('PRD-2 UX improvements', '\n'.join(p2.get('UX improvements', ())).strip())]
    return '\n\n'.join(f'## {h}\n{t}' for h, t in parts if t)[:TEXT_CAP]

def captures(root, bind, evidence):
    """[(file name, sha256, provenance)] of the screenshots folder's files that are journaled device captures, in name order."""
    from .objective import _captures
    from .verify import digest
    caps, shots = _captures(evidence), Path(root)/bind['screenshots']
    files = sorted(f for f in shots.rglob('*.png') if f.is_file()) if shots.is_dir() else []
    return [(f.name, d, caps[d]) for f in files if (d := digest(f)) in caps]

def parse(text, names):
    """(scores, findings, invalid) from the reviewer's answer, or raises ValueError when it is outside the schema."""
    m = re.search(r'\{.*\}', text or '', re.S)
    if not m: raise ValueError('no JSON object in the answer')
    obj = json.loads(m.group(0))
    scores = obj.get('scores') if isinstance(obj, dict) else None
    if not isinstance(scores, dict) or any(not isinstance(scores.get(k), int) or isinstance(scores.get(k), bool) or not 0 <= scores[k] <= 3 for k, _, _ in DIMENSIONS):
        raise ValueError('scores must give every dimension an integer 0-3')
    good, bad = [], []
    for f in obj.get('findings') or ():
        ok = isinstance(f, dict) and f.get('capture') in names and f.get('dimension') in {k for k, _, _ in DIMENSIONS} and f.get('severity') in SEVERITIES \
            and all(isinstance(f.get(x), str) and f[x].strip() for x in ('observed_defect', 'recommended_change')) \
            and re.match(r'SCR-\d{2,}', f['capture']) and str(f.get('screen_id', '')).strip() == re.match(r'SCR-\d{2,}', f['capture']).group(0)
        (good if ok else bad).append(f)
    return {k: scores[k] for k, _, _ in DIMENSIONS}, good, bad

def verdict(scores, findings):
    low = [k for k, v in scores.items() if v < PASS_MIN]
    return ('PASS' if not low and not any(f['severity'] == 'critical' for f in findings) else 'FAIL'), low

def weighted(scores): return round(sum(scores[k] * w for k, _, w in DIMENSIONS) / (3 * sum(w for _, _, w in DIMENSIONS)), 3)

def _charge(data, tokens):
    """Every reviewer request is part of the run's cumulative usage; unknown usage is counted as unknown, never as zero."""
    data['api_attempts'] = data.get('api_attempts', 0) + 1
    if tokens is None: data['tokens_unknown_requests'] = data.get('tokens_unknown_requests', 0) + 1
    else: data['tokens_used'] = data.get('tokens_used', 0) + tokens

async def review(reviewer, data, root, bind, evidence, max_images=4, emit=lambda *a: None):
    """The review record for the prototype in `bind`, charging usage to `data`. Never raises for reviewer failures."""
    from .design import sheet
    from . import objective
    shots = captures(root, bind, evidence)
    rec = {'rubric': RUBRIC_VERSION, 'at': time.time(), 'captures': {n: d for n, d, _ in shots}, 'requests': 0, 'tokens': 0, 'unknown_usage': 0}
    def blocked(why): return {**rec, 'status': BLOCKED, 'reason': why}
    if reviewer is None: return blocked('no reviewer model configured for this objective (--review-model); the operator reviews without an independent score')
    same = (reviewer.name, reviewer.model, getattr(reviewer, 'endpoint', None)) == (data.get('provider'), data.get('model'), data.get('endpoint'))
    rec['reviewer'] = {'provider': reviewer.name, 'model': reviewer.model, 'endpoint': getattr(reviewer, 'endpoint', None),
                       'relation': 'isolated same-model review' if same else 'different-model review'}
    if not shots: return blocked('no journaled device captures in the screenshots folder')
    if max_images < 1: return blocked('the endpoint accepts no image input (max_images 0); a visual review needs the screenshots')
    findings = '\n'.join(f'- {n}: {f["check"]} ({f["severity"]}) {f["element"]!r}: {f["detail"]}' for n, _, c in shots for f in c.get('findings') or ()) or '- none'
    design = _design_text(root, bind)
    batches = [shots[i:i + PER_SHEET * max_images] for i in range(0, len(shots), PER_SHEET * max_images)]
    scores, good, bad, digests = None, [], [], []
    if hasattr(reviewer, 'max_output'): reviewer.max_output = REVIEW_OUTPUT
    for b, batch in enumerate(batches):
        o = data.get('objective_state')
        if o and (why := objective.exhausted(o, data)): return blocked(f'objective budget: {why}')
        numbered = [(i + 1, (Path(root)/bind['screenshots']/n).read_bytes()) for i, (n, _, _) in enumerate(batch)]
        sheets = [sheet(numbered[k:k + PER_SHEET], SHEET_COLS, SHEET_STEP) for k in range(0, len(numbered), PER_SHEET)]
        images = [{'mime': 'image/png', 'data': base64.b64encode(s).decode()} for s in sheets]
        text = PROMPT.format(dimensions='\n'.join(f'- {k}: {t} (weight {w} %)' for k, t, w in DIMENSIONS), plural='s' if len(sheets) > 1 else '',
                             captures='\n'.join(f'{i + 1}. {n}' + (f' (sheet {i // PER_SHEET + 1})' if len(sheets) > 1 else '') for i, (n, _, _) in enumerate(batch)),
                             design=design or '(DESIGN.md has none of these sections)', findings=findings[:3_000],
                             score_keys=', '.join(f'"{k}": 0' for k, _, _ in DIMENSIONS), dim_keys=', '.join(k for k, _, _ in DIMENSIONS))
        digests.append(hashlib.sha256(text.encode()).hexdigest())
        try: turn = await reviewer.turn(reviewer.start(text, images), [], emit)
        except Exception as exc:
            from .providers import error_category
            rec['requests'] += 1; _charge(data, None); rec['unknown_usage'] += 1
            return blocked(f'reviewer request failed: {error_category(exc)[0]}')
        rec['requests'] += 1; _charge(data, turn.tokens)
        if turn.tokens is None: rec['unknown_usage'] += 1
        else: rec['tokens'] += turn.tokens
        try: s, g, x = parse(turn.text, {n for n, _, _ in batch})
        except (ValueError, json.JSONDecodeError) as exc: return blocked(f'reviewer answer outside the schema (batch {b + 1}): {str(exc)[:160]}')
        scores = s if scores is None else {k: min(v, s[k]) for k, v in scores.items()}  # a dimension is as good as its weakest batch
        good += g; bad += x
    status, low = verdict(scores, good)
    emit('review', {'status': status, 'scores': scores, 'findings': len(good), 'invalid_findings': len(bad)})
    return {**rec, 'status': status, 'scores': scores, 'weighted': weighted(scores), 'below_minimum': low, 'findings': good,
            'invalid_findings': len(bad), 'prompt_sha256': digests}

def problems(rec):
    """The repair list a failing review gives the builder: every dimension below the minimum and every finding, citing its capture."""
    out = [f'review ({rec["reviewer"]["relation"]}): {k} {rec["scores"][k]}/3, needs {PASS_MIN}' for k in rec.get('below_minimum') or ()]
    return out + [f'review {f.get("finding_id", "?")} {f["severity"]} {f["dimension"]} {f["capture"]}: {f["observed_defect"]} -> {f["recommended_change"]}'
                  + (f' (check: {f["verification_method"]})' if f.get('verification_method') else '') for f in rec.get('findings') or () if f['severity'] in ('critical', 'major')]

def summary(rec):
    if not rec: return f'{BLOCKED}: not run'
    if rec['status'] == BLOCKED: return f'{BLOCKED}: {rec["reason"]}'
    return f'{rec["status"]} ({rec["reviewer"]["relation"]} by {rec["reviewer"]["model"]}, rubric {rec["rubric"]}, weighted {rec["weighted"]}, {len(rec["findings"])} finding(s))'
