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
import fnmatch, hashlib, json, posixpath, re, time, uuid
from pathlib import Path

STATUSES = ('active', 'paused', 'blocked', 'budget_limited', 'complete_unverified', 'verified', 'awaiting_approval')
# ADR-0017 design approval gate: artifacts an approval binds to. 'prototype' (its source) is recorded but not re-checked in
# production, where it is meant to grow into the application; every other bound artifact must stay as approved.
# ADR-0018: 'source' (the prototype's code, e.g. app/lib) and 'verification' (production captures named like the approved
# screenshots) are checked but never frozen; design is now required, because readiness validates it against the PRD pair.
GATE_ROLES = ('prd1', 'prd2', 'design', 'prototype', 'screenshots', 'limitations', 'source', 'verification')
GATE_REQUIRED = ('prd1', 'prd2', 'design', 'prototype', 'screenshots', 'source')
GATE_FROZEN = tuple(r for r in GATE_ROLES if r not in ('prototype', 'source', 'verification'))
SHOT = re.compile(r'^(SCR-\d{2,})(?:-(.+))?\.png$')  # screenshot file name: SCR-nn.png (default state) or SCR-nn-<state>.png
DRIFT_LIMIT = 0.25  # share of moved grid cells above which a production screen no longer matches its approved prototype
DECISIONS = ('approve', 'reject', 'revise')
# Segment statuses after which more work can usefully continue automatically.
CONTINUABLE = ('budget_exhausted', 'incomplete')
MAX_SEGMENTS = 10

def create(data, text, *, budget_tokens=None, budget_seconds=None, max_segments=MAX_SEGMENTS, constraints=(), budget_requests=None, max_repairs=None, gate=None, scope=None):
    """Attach an objective to a new run's data. Budgets are cumulative over all segments, continuations and repair messages;
    None = no limit of that kind. requests counts physical provider attempts (retries included); repairs counts repair
    messages (failed operator checks returned to the model, kernel or driver)."""
    for name, v in (('budget_tokens', budget_tokens), ('budget_seconds', budget_seconds), ('budget_requests', budget_requests)):
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v <= 0): raise ValueError(f'objective {name} must be a positive integer or null')
    if not isinstance(max_segments, int) or isinstance(max_segments, bool) or not 1 <= max_segments <= 1000: raise ValueError('objective max_segments must be 1-1000')
    if max_repairs is not None and (not isinstance(max_repairs, int) or isinstance(max_repairs, bool) or max_repairs < 0): raise ValueError('objective max_repairs must be a non-negative integer or null')
    if not isinstance(constraints, (list, tuple)) or len(constraints) > 32 or any(not isinstance(c, str) or len(c) > 2000 for c in constraints): raise ValueError('objective constraints must be up to 32 strings')
    if not isinstance(text, str) or not text.strip(): raise ValueError('objective text required')
    if scope is not None and (not isinstance(scope, (list, tuple)) or not 0 < len(scope) <= 64 or any(not isinstance(x, str) or not 0 < len(x) <= 256 for x in scope)):
        raise ValueError('objective scope must be 1-64 workspace path patterns')
    if gate is not None:
        if not isinstance(gate, dict) or set(gate) - set(GATE_ROLES) or set(GATE_REQUIRED) - set(gate) or any(not isinstance(v, str) or not v or v.startswith('/') or '..' in Path(v).parts for v in gate.values()):
            raise ValueError(f'objective gate must map {", ".join(GATE_REQUIRED)} (and optionally limitations, verification) to workspace-relative paths')
    data['objective'] = text
    data['objective_state'] = {'id': uuid.uuid4().hex[:16], 'status': 'active', 'constraints': list(constraints),
        'completion': 'operator check passes' if data.get('verify') else 'no operator check: model completion is recorded as unverified',
        'budgets': {'tokens': budget_tokens, 'seconds': budget_seconds, 'segments': max_segments, 'requests': budget_requests, 'repairs': max_repairs},
        'start': {'tokens': data.get('tokens_used', 0), 'api_attempts': data.get('api_attempts', 0), 'at': time.time(), 'unknown': _unknown(data), 'repairs': data.get('repairs', 0)},
        'used': {'tokens': 0, 'seconds': 0.0, 'segments': 0, 'api_attempts': 0, 'requests': 0, 'repairs': 0}, 'segments': [], 'replans': 0, 'stop_reason': None}
    if scope is not None: data['objective_state']['scope'] = list(scope)
    if gate is not None:
        data['objective_state']['gate'] = {'stage': 'prototype', 'status': 'open', 'bind': dict(gate), 'submitted': None, 'decisions': []}
    return data['objective_state']

def brief(bind):
    """ADR-0017: the gate's stages and bound files as the model reads them (first message and every prototype-stage
    continuation). Without it the model only learns of the gate when it finishes, after it has built the whole app."""
    return ('Design approval gate (enforced by the harness):\n'
            '1. Prototype stage (first). Before any production logic, build an interactive prototype to test the UI/UX of PRD-2 against PRD-1: '
            'the real screens, components and navigation in the target framework, every screen reachable by tapping, realistic fixture data '
            'instead of real persistence or logic, each prototype-only behaviour marked "PROTOTYPE:" in code. Build it, install it with device_install, then capture '
            'every PRD-2 screen state with device_capture as <screenshots>/SCR-nn-<state>.png (SCR-nn.png for default). Required files: ' + ', '.join(f'{r}: {p}' for r, p in bind.items()) + '. '
            'Before DESIGN.md: DIRECTIONS.md and directions/<direction>-SCR-nn.png device captures of at least two visibly different directions. Every capture comes back as an image: look at it. '
            'Review every capture in REVIEW.md (beside DESIGN.md). Steps that need an approved skill are refused until it is loaded (see skill_load). '
            'Then finish your reply. The harness recomputes readiness before the operator sees anything: a valid PRD pair, a passing design contract '
            '(agent_harness.design on DESIGN.md and the source), one device capture per screen state from the installed build (files you wrote yourself do not count), '
            'and its own layout checks. It then freezes these files and waits for the operator to approve, reject or revise. You cannot approve it.\n'
            '2. Production stage, only after a message saying APPROVED: implement the functional requirements on the approved prototype, '
            'without changing the approved files' + (f'; before finishing, install the production build and capture every approved screen state again into {bind["verification"]}/ '
            'with the same file names: the harness compares them with the approved screens' if 'verification' in bind else '') + '.')

def in_scope(o, path):
    """ADR-0017 §2: whether a file change counts as this objective's progress. Without a scope every change counts (ADR-0016);
    with one, only paths matching its fnmatch patterns ('*' also crosses '/'), so scratch files and detours are not progress."""
    s = o.get('scope')
    return not s or any(fnmatch.fnmatchcase(posixpath.normpath(path), pat) for pat in s)

def _digests(root, bind, roles=GATE_ROLES):
    from .verify import digest
    return {r: digest(Path(root) / p) for r, p in bind.items() if r in roles}

def design_changed(o, root):
    """In the production stage: the approved artifacts (all but the prototype source) that changed since approval, else []."""
    g = o.get('gate')
    if not g or g['stage'] != 'production': return []
    now = _digests(root, g['bind'], GATE_FROZEN)
    return [f'{r} ({g["bind"][r]})' for r, d in now.items() if d != g['submitted']['digests'].get(r)]

def _captures(evidence, package=None):
    """{sha256: capture provenance} of successful device_capture actions journaled by the harness (never the model's files)."""
    return {c['sha256']: c for c in evidence or () if c.get('kind') == 'device_capture' and c.get('sha256') and (package is None or c.get('package') == package)}

STAGE_A_DRIFT = 0.15  # shortcut: share of moved grid cells that makes two renders of one screen visibly different; drift sees palette as well as composition

def stage_a(root, bind, evidence):
    """Creative direction before the design contract (android-app-build §2): DIRECTIONS.md beside DESIGN.md and, in directions/,
    at least one screen rendered on the device in two directions that look different. Problems, or [] when it holds."""
    from . import design as D
    from .verify import digest
    base = (Path(root)/bind['design']).parent; caps = _captures(evidence); problems = []
    rel = lambda p: (p.relative_to(root)).as_posix()
    if not (base/'DIRECTIONS.md').is_file(): problems.append(f'write {rel(base/"DIRECTIONS.md")} (2-3 directions that differ in composition, hierarchy or primary interaction)')
    shots = [f for f in sorted((base/'directions').glob('*.png')) if digest(f) in caps] if (base/'directions').is_dir() else []
    by = {}
    for f in shots:
        if (m := re.search(r'SCR-\d{2,}', f.name)): by.setdefault(m.group(0), []).append(f.read_bytes())
    if not any(D.drift(a, b) >= STAGE_A_DRIFT for v in by.values() for i, a in enumerate(v) for b in v[i+1:]):
        problems.append(f'render Home (and the most content-heavy screen) in each direction, install, and device_capture them as {rel(base/"directions")}/<direction>-SCR-nn.png: '
                        f'no screen has two captured directions that differ visibly ({len(shots)} device capture(s) there now)')
    return problems

def readiness(bind, root, evidence):
    """ADR-0018 §3: whether a prototype is ready for the operator, recomputed from the files and the harness journal.
    Returns (problems, report). evidence: journaled device_capture/device_install provenance of this run."""
    from . import design as D
    from .prd import check_pair, SCREEN, _sections
    from .verify import digest
    root = Path(root); rd = lambda r: (root/bind[r]).read_text(encoding='utf-8', errors='replace') if (root/bind[r]).is_file() else ''
    # a gate created before ADR-0018 may bind no design or source: reported, never a crash (the operator rebinds in a new run)
    problems = [f'the gate binds no {r} (created before ADR-0018); readiness cannot be checked without it' for r in GATE_REQUIRED if r not in bind]
    problems += [f'{r} ({bind[r]}) is missing' for r in GATE_REQUIRED if r in bind and digest(root/bind[r]) == 'absent']
    if problems: return problems, {}
    pair = check_pair(rd('prd1'), rd('prd2'))
    problems += [f'PRD pair: {p}' for p in pair['problems']]
    src = root/bind['source']
    con = D.contract(rd('design'), rd('prd1'), rd('prd2'), src_dir=src, root=src.parent, res_dir=next((d for d in (src.parent/'res', src.parent/'src'/'main'/'res') if (d/'values').is_dir()), None))
    problems += [f'design contract {k}: {v["error"].removeprefix("AssertionError: ")}' for k, v in con['criteria'].items() if not v['ok']]
    problems += [f'design contract: {x}' for x in con.get('blocked', [])] + [f'design contract not checked ({k}): {v}' for k, v in con['not_checked'].items()]
    # screen/state coverage: one device capture per PRD-2 screen state, nothing else in the folder
    shots, caps = root/bind['screenshots'], _captures(evidence)
    files = sorted(f for f in shots.rglob('*') if f.is_file()) if shots.is_dir() else []
    states = {m.group(1): [x.strip() for x in (m.group(3) or 'default').split(',') if x.strip()] for line in _sections(rd('prd2')).get('Screen inventory', ()) if (m := SCREEN.match(line))}
    named = {(m.group(1), m.group(2) or 'default'): f for f in files if (m := SHOT.match(f.name))}
    problems += [f'no screenshot of {s}/{st} (file {s}-{st}.png{f" or {s}.png" if st == "default" else ""})' for s, sts in states.items() for st in sts if (s, st) not in named]
    problems += [f'{f.relative_to(root).as_posix()}: not a "SCR-nn[-state].png" screen capture' for f in files if not SHOT.match(f.name)]
    problems += [f'{f.relative_to(root).as_posix()}: names {m.group(1)}/{m.group(2) or "default"}, which PRD-2 does not define' for f in files if (m := SHOT.match(f.name)) and (m.group(1), m.group(2) or 'default') not in {(s, x) for s, xs in states.items() for x in xs}]
    used = []
    for f in files:
        c = caps.get(digest(f))
        if not c: problems.append(f'{f.relative_to(root).as_posix()}: not a device_capture of this run (a screenshot is evidence only as the harness captured it)'); continue
        used.append((f, c))
        if c.get('findings') is None: problems.append(f'{f.relative_to(root).as_posix()}: captured without measured density, so no objective layout results')
    # build identity: every screen comes from the build installed in this run, and that build is the bound prototype
    # Each problem names its files: live, a message without them made the model delete and retake all 25 captures, 14 of them valid
    builds = {c.get('build') for _, c in used}
    unlinked = [f.name for f, c in used if c.get('build') is None]
    if unlinked: problems.append(f'captured with no installed build recorded (retake only these after device_install): {", ".join(unlinked)}')
    proto = root/bind['prototype']
    if proto.is_file() and proto.suffix == '.apk' and builds - {None} and builds - {None} != {digest(proto)}:
        other = [f.name for f, c in used if c.get('build') not in (None, digest(proto))]
        problems.append(f'screens come from build(s) {", ".join(sorted(b[:12] for b in builds - {None}))}, but the bound prototype {bind["prototype"]} is {digest(proto)[:12]}: '
                        f'install it and retake only these: {", ".join(other)}')
    problems += [f'creative direction: {p}' for p in stage_a(root, bind, evidence)]
    # design quality the harness can measure (live: every screen one ink on one ground; a title copied from the reference)
    copied = sorted({f'{f.name} "{x["element"]}"' for f, c in used for x in c.get('findings') or () if x['check'] == 'copied-text'})
    if copied: problems.append('wording copied from a reference app (write our own words, recapture only these): ' + ', '.join(copied))
    mono = [f.name for f, c in used if (c.get('look') or {}).get('coloured', 1) < D.MONOCHROME]
    if used and len(mono) * 3 >= len(used) * 2:
        problems.append(f'{len(mono)} of {len(used)} screens are monochrome (under {D.MONOCHROME:.0%} coloured): give colour roles a visible place (category, state, hero), then recapture: {", ".join(mono)}')
    # the builder's own review of the captures it saw (app-design-review §5): one line per capture file
    review = (root/bind['design']).parent/'REVIEW.md'; rtext = review.read_text(encoding='utf-8', errors='replace') if review.is_file() else ''
    unreviewed = [f.name for f, _ in used if f.name not in rtext]
    if unreviewed: problems.append(f'{review.relative_to(root).as_posix()}: no review line for {", ".join(unreviewed)} (app-design-review §5: one finding line per capture, or "pass" with what you checked)')
    findings = [{'screen': f.name, **x} for f, c in used for x in c.get('findings') or ()]
    env = next((c['env'] for _, c in used if c.get('env')), None)
    report = {'prd': {k: pair[k] for k in ('requirements', 'mandatory', 'screens', 'states')}, 'design_contract': con['classification'],
              'screens': len(used), 'states_required': sum(map(len, states.values())), 'environment': env,
              'findings': findings, 'independent_review': 'none recorded: the implementing model cannot certify its own design'}
    return problems, report

def _submit(o, root, evidence=None):
    """Freeze the prototype stage's artifacts for the operator's review when readiness holds; returns the readiness problems."""
    g = o['gate']
    problems, report = readiness(g['bind'], root, evidence)
    if not problems:
        d = _digests(root, g['bind'])
        g.update(status='submitted', submitted={'at': time.time(), 'digests': d, 'id': hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16], 'readiness': report})
    return problems

def production_drift(g, root, evidence):
    """ADR-0018 §9: production captures (bind 'verification', named like the approved screenshots) compared with the approved
    prototype screens. Returns (problems, drifted {name: {'drift', 'sha256'}}); drift already accepted by the operator is skipped."""
    from . import design as D
    from .verify import digest
    root = Path(root); approved, prod = root/g['bind']['screenshots'], root/g['bind']['verification']
    caps, problems, drifted = _captures(evidence), [], {}
    for a in sorted(approved.glob('SCR-*.png')):
        p = prod/a.name
        if not p.is_file(): problems.append(f'no production capture {g["bind"]["verification"]}/{a.name} of the approved {a.name}'); continue
        sha = digest(p); c = caps.get(sha)
        if not c: problems.append(f'{g["bind"]["verification"]}/{a.name}: not a device_capture of this run'); continue
        if (g.get('accepted_drift') or {}).get(a.name) == sha: continue
        env = c.get('env') or {}; bars = env.get('bars_px') or {}  # compare the app's content, not the system bars
        top = bars['status'][3] if bars.get('status') else 0
        bottom = env['height_px'] - bars['navigation'][1] if bars.get('navigation') and env.get('height_px') else 0
        score = D.drift(a.read_bytes(), p.read_bytes(), top=top, bottom=max(0, bottom))
        if score > DRIFT_LIMIT: drifted[a.name] = {'drift': score, 'sha256': sha}
    return problems, drifted

def design_decision(o, root, decision, note=''):
    """The operator's decision on the submitted prototype (Service only: no model tool reaches this). Returns the message
    that continues the conversation. The decision binds to the exact submitted digests; anything changed since is refused."""
    g = o.get('gate')
    if decision not in DECISIONS: raise ValueError(f'design decision must be one of {", ".join(DECISIONS)}')
    if not isinstance(note, str) or len(note) > 4000: raise ValueError('design decision note must be a string of at most 4000 characters')
    if not g or g['status'] != 'submitted' or o['status'] != 'awaiting_approval': raise ValueError('no prototype is awaiting a design decision in this run')
    if decision != 'approve' and not note.strip(): raise ValueError('a reject or revise decision needs a note saying what to change')
    now = _digests(root, g['bind'])
    if (changed := [r for r, d in now.items() if d != g['submitted']['digests'].get(r)]):
        raise ValueError(f'the submitted artifacts changed after submission ({", ".join(changed)}); a decision can only bind the exact revision reviewed')
    rec = {'decision': decision, 'note': note, 'at': time.time(), 'by': 'operator', 'submission': g['submitted']['id'], 'digests': g['submitted']['digests'], 'bind': dict(g['bind'])}
    g['decisions'].append(rec); o['status'], o['stop_reason'] = 'paused', None
    if (drift := g['submitted'].get('drift')):  # ADR-0018 §9: a production screen that left the approved design
        rec['drift'] = drift; g.update(status='approved', submitted=g.get('approved'))
        if decision == 'approve':
            g.setdefault('accepted_drift', {}).update({n: v['sha256'] for n, v in drift.items()})
            return f'[operator design decision: production UI change ACCEPTED for {", ".join(drift)}]' + (f' Note: {note}' if note else '') + '\nContinue the production stage.'
        return (f'[operator design decision: production UI change {decision.upper()}ED for {", ".join(drift)}] {note}\n'
                'Restore these screens to the approved prototype (composition, assets, typography, navigation, component treatment), '
                'keep the business logic, rebuild, install and recapture them, then finish again.')
    if decision == 'approve':
        g.update(stage='production', status='approved', approved=g['submitted'])
        return (f'[operator design decision: APPROVED, submission {rec["submission"]}]' + (f' Note: {note}' if note else '') + '\n'
                'Production stage. Implement the functional requirements of ' + g['bind']['prd1'] + ' on the approved prototype: keep its screens, '
                'components and navigation; replace fixture data and prototype-only behaviour with real state, persistence and logic. '
                f'Do not change the approved artifacts ({", ".join(g["bind"][r] for r in GATE_FROZEN if r in g["bind"])}): any change voids this approval and stops the work for a new review.')
    g.update(status='open', submitted=None)
    return (f'[operator design decision: {decision.upper()}, submission {rec["submission"]}] {note}\n'
            'Return to the design/prototype stage (do not repeat the reference audit). Change what the note asks, re-capture the affected screens, '
            'and finish again; the prototype is then submitted for another decision.')

def _unknown(data): return data.get('tokens_unknown_requests', 0) + data.get('tokens_unknown_turns', 0)

def raise_budget(o, *, tokens=None, seconds=None, segments=None, requests=None, repairs=None):
    """The operator's explicit authorization of more work: new cumulative totals, never below what is already used."""
    for kind, v in (('tokens', tokens), ('seconds', seconds), ('segments', segments), ('requests', requests), ('repairs', repairs)):
        if v is None: continue
        o['budgets'].setdefault(kind, None); o['used'].setdefault(kind, 0)
        if not isinstance(v, int) or isinstance(v, bool) or v <= o['used'][kind]: raise ValueError(f'objective {kind} budget must be an integer above the {o["used"][kind]} already used')
        o['budgets'][kind] = v
    if o['status'] == 'budget_limited': o['status'], o['stop_reason'] = 'paused', None

def _live(o, data):
    """Cumulative usage now (mid-segment too): tokens, requests and repairs from the run's counters, seconds including the
    segment in progress."""
    u, s = o['used'], o['start']
    u['tokens'] = data.get('tokens_used', 0) - s['tokens']
    u['requests'] = u['api_attempts'] = data.get('api_attempts', 0) - s['api_attempts']
    u['repairs'] = data.get('repairs', 0) - s.get('repairs', 0)
    return u, u['seconds'] + (time.time() - o['segment_at'] if o.get('segment_at') else 0)

def exhausted(o, data):
    """Why no further inference is authorized for the objective, or None. Unknown usage is never counted as zero."""
    b = o['budgets']; u, seconds = _live(o, data)
    if b['tokens'] is not None and (n := _unknown(data) - o['start'].get('unknown', 0)) > 0:
        return f'token usage of {n} model request(s) is unknown, so the {b["tokens"]}-token budget cannot be verified'
    for kind, unit, have in (('tokens', '', u['tokens']), ('seconds', ' s', round(seconds, 1)), ('segments', '', u['segments']), ('requests', '', u['requests']), ('repairs', '', u['repairs'])):
        lim = b.get(kind)
        # repairs: the limit is the number allowed, so only exceeding it stops; the others stop once fully used
        if lim is not None and (have > lim if kind == 'repairs' else have >= lim): return f'objective {kind} budget used: {have}{unit} of {lim}{unit}'
    return None

def gate(data):
    """Checked by the kernel before every provider request of a run with an active objective: (run status to stop with, or
    None; why; tokens left in the objective's budget, or None when it has no token budget). A used budget stops as
    budget_exhausted; a design awaiting or needing the operator's decision stops as blocked. The kernel caps the request's reservation
    (estimated input plus output allowance) to that remainder, so one segment can no longer overshoot the objective."""
    o = data.get('objective_state')
    if o and o.get('status') == 'awaiting_approval': return 'blocked', 'the prototype awaits the operator\'s design decision; no request is sent before it', None
    if not o or o.get('status') not in ('active', 'paused'): return None, None, None
    if (why := exhausted(o, data)): return 'budget_exhausted', why, None
    if (changed := design_changed(o, data['root'])): return 'blocked', 'approved design artifacts changed: ' + ', '.join(changed) + '; stopped before the next request for the operator\'s review', None
    return None, None, (o['budgets']['tokens'] - o['used']['tokens'] if o['budgets']['tokens'] is not None else None)

def active(data): return (data.get('objective_state') or {}).get('status') in ('active', 'paused')

def decide(status, data, o, seg_start, evidence=None):
    """Record the segment that just ended and return ('continue', prompt) or ('stop', None); sets o['status'] and stop_reason."""
    used = o['used']; used['segments'] += 1; _live(o, data)
    used['seconds'] = round(used['seconds'] + time.time() - seg_start['at'], 1); o.pop('segment_at', None)
    mutations = data.get('mutations', 0) - seg_start['mutations']
    if o.get('scope'): mutations = data.get('scoped_mutations', 0) - seg_start.get('scoped_mutations', 0)
    observed = (data.get('progress') or {}).get('device_new', 0) - seg_start.get('device_new', 0)  # new device evidence: verification work
    v = (data.get('verification') or {}).get('counts') or {}
    o['segments'].append({'n': used['segments'], 'status': status, 'reason': (data.get('reason') or '')[:300], 'tokens': data.get('tokens_used', 0) - seg_start['tokens'],
                          'mutations': mutations, 'device_observations': observed, 'verification': {k: v.get(k) for k in ('passed', 'failed', 'total')} if v else None})
    def stop(st, why): o['status'], o['stop_reason'] = st, why; return 'stop', None
    g = o.get('gate')
    if g and (changed := design_changed(o, data['root'])):
        d = _digests(data['root'], g['bind'])  # the changed revision is what the operator now decides on
        g.update(stage='prototype', status='submitted', submitted={'at': time.time(), 'digests': d, 'id': hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16], 'readiness': None})
        return stop('awaiting_approval', 'approved design artifacts changed in production (' + ', '.join(changed) + '): the approval no longer covers them; the operator must decide on the changed revision')
    if g and g['stage'] == 'prototype' and status in ('checks_passed', 'unverified'):
        if not (problems := _submit(o, data['root'], evidence)):
            rep = g['submitted']['readiness']
            return stop('awaiting_approval', f'prototype stage finished; submission {g["submitted"]["id"]} awaits the operator\'s design decision (approve, reject or revise): '
                        f'{rep["screens"]} device captures, design contract {rep["design_contract"]}, {len(rep["findings"])} unresolved objective layout finding(s), independent review: none recorded')
        if (why := exhausted(o, data)): return stop('budget_limited', why)
        # the same unmet readiness twice: the model cannot fix it alone (a missing tool, a device problem); the operator decides
        key = hashlib.sha256(json.dumps(sorted(problems)).encode()).hexdigest()
        if g.get('not_ready') == key: return stop('blocked', 'the prototype is still not ready after a repair request: ' + '; '.join(problems[:8]))
        g['not_ready'] = key
        return 'continue', prompt(o, status, data) + '\nThe prototype is not ready for review (recomputed by the harness):\n- ' + '\n- '.join(problems[:30]) + '\nFix these, then finish.'
    if g and g['stage'] == 'production' and status in ('checks_passed', 'unverified') and 'verification' in g['bind']:
        problems, drifted = production_drift(g, data['root'], evidence)
        if drifted:
            d = _digests(data['root'], g['bind'])
            g.update(status='submitted', submitted={'at': time.time(), 'digests': d, 'id': hashlib.sha256(json.dumps([d, drifted], sort_keys=True).encode()).hexdigest()[:16], 'drift': drifted})
            return stop('awaiting_approval', 'production screens differ materially from the approved prototype (' + ', '.join(f'{n} {v["drift"]:.0%} of the screen' for n, v in drifted.items()) + '): the operator must accept or reject the change')
        if problems:
            if (why := exhausted(o, data)): return stop('budget_limited', why)
            key = hashlib.sha256(json.dumps(sorted(problems)).encode()).hexdigest()
            if g.get('not_ready') == key: return stop('blocked', 'production screens still cannot be compared with the approved prototype: ' + '; '.join(problems[:8]))
            g['not_ready'] = key
            return 'continue', prompt(o, status, data) + '\nProduction is not verified against the approved prototype:\n- ' + '\n- '.join(problems[:30]) + '\nInstall the production build and capture every approved screen state to the verification folder, then finish.'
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
    left = ', '.join(f'{k} {b[k]-u.get(k, 0):g}' for k in ('tokens', 'seconds', 'segments', 'requests', 'repairs') if b.get(k) is not None) or 'no cumulative limit'
    text = [f'[objective {o["id"]}: automatic continuation {u["segments"]+1}]',
            f'The last segment ended with {status}: {(data.get("reason") or "")[:200]}', f'Budget left: {left}.',
            'Audit the objective requirement by requirement against evidence in the workspace (files, command output, check results). '
            'Do only what is still missing; do not redo completed work. Completion counts only when it is proven by a check or evidence, not by finding no obvious gap.']
    if o['constraints']: text.insert(1, 'Constraints: ' + '; '.join(o['constraints']))
    if (g := o.get('gate')) and g['stage'] == 'prototype': text.append(brief(g['bind']))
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
        o['segment_at'] = time.time(); k.state.save(rid, st, data)  # lets the kernel's per-request gate count this segment's time
        seg_start = {'at': o['segment_at'], 'tokens': data.get('tokens_used', 0), 'mutations': data.get('mutations', 0), 'scoped_mutations': data.get('scoped_mutations', 0), 'device_new': (data.get('progress') or {}).get('device_new', 0)}
        status, data = await k.run(rid, pause_after_turns=pause)
        evidence = [a['observation'] for a in k.state.actions(rid) if a['name'] in ('device_capture', 'device_install') and a['ok'] and a['observation']]
        o = data['objective_state']; verdict, text = decide(status, data, o, seg_start, evidence)
        if verdict == 'continue': o['status'] = 'active'
        k.state.save(rid, status, data)
        ev = {'id': o['id'], 'status': o['status'], 'segment': o['segments'][-1], 'used': o['used'], 'stop_reason': o['stop_reason']}
        k.state.event(rid, 'objective', ev); emit('objective', ev)
        if verdict == 'stop': return status, data
        k.follow_up(rid, text)
