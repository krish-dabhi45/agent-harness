"""Autonomous reference-app exploration (P4.5/P6.4, ADR-0011).

Adapts DroidBot's UTG greedy search (honeynet/droidbot cc4cc93, input_policy.py UtgGreedySearchPolicy and utg.py, MIT):
try an unexplored event of the current state first; otherwise take the shortest known path toward the nearest state that
still has unexplored events; otherwise restart the app once; stop when nothing reachable is unexplored or a budget ends.
Differences: content-free state identity (device.signature), events gated by an authorization policy (destructive and
paid actions are recorded as blocked, never executed), every step persisted in the run's SQLite state (resumable), and
hierarchies/screenshots kept in the artifact store. Ambiguous input (a field whose valid value is unknown after an
observed rejection) goes to an optional model reasoner; without one it stays recorded as needs_model."""
import asyncio, json, re, time, uuid
from collections import deque
from .device import DeviceError, ad_element, element_key, opaque_surface

DENY = re.compile(r'\b(delete|remove|erase|reset|clear (all|data)|wipe|buy|purchase|pay|payment|subscribe|upgrade|checkout|order|sign ?out|log ?out|'
                  r'uninstall|send|share|post|publish|report|call|unsubscribe|deactivate|close account|'
                  r'sign ?in|sign ?up|log ?in|create account|register|rate us|rate (?:this )?app)\b', re.I)
ERRORISH = re.compile(r"\b(?:must|invalid|required|error|failed|cannot|can't|incorrect|wrong|try again|too (?:short|long)|"
                      r"not (?:valid|allowed|match|recognized|accepted)|(?:enter|use|choose|provide|type) an? (?:valid|correct|different))\b", re.I)

# The control that moves a first-launch intro forward. Skip is the last resort: it proves once-ness but shows fewer pages.
FORWARD = re.compile(r"^\W*(?:continue|next|get started|start|start now|let'?s (?:go|start|begin)|begin|done|got it|ok|okay|i agree|agree|accept)\W*$", re.I)
SKIP = re.compile(r'^\W*skip\W*$', re.I)

def forward(els):
    """Event id of the intro's forward control on this screen (labelled Continue, Next, Done, ...; Skip only when none), or None."""
    for rx in (FORWARD, SKIP):
        for ev, kind, e in events_of(els):
            if kind == 'tap' and any(rx.match(x or '') for x in (e.get('text'), e.get('label'))): return ev
    return None

def infer_input(field, errors, n):
    """A value the rejection message itself asks for, or None. Derived only from the app's error text and the field's
    name; the explorer never guesses business formats it was not told."""
    t, f = ' '.join(errors).lower(), (field or '').lower()
    if m := re.search(r'(\d+)\s*(?:(?:-|to)\s*\d+\s*)?digits?\b', t): return ('1234567890'*7)[:min(int(m.group(1)), 64)] or None
    if 'email' in t or 'e-mail' in t or (('email' in f or 'e-mail' in f) and errors): return f'audit{n}@example.com'
    if m := re.search(r'at least (\d+) (?:characters|chars|letters)', t): return f'Audit{n}'.ljust(min(int(m.group(1)), 64), 'x')
    if m := re.search(r'(?:at most|no more than|up to) (\d+) (?:characters|chars|letters)', t): return f'Audit{n}'[:max(1, int(m.group(1)))]
    if re.search(r'\b(?:a number|numeric|numbers only|digits only)\b', t): return '42'
    return None

def q_or(t): return f'"{t}"' if t else 'an unlabelled view'

def name_of(e):
    rid = e['rid'].split(':id/')[-1] if e['rid'] else ''
    if e['cls'].endswith('EditText'): return e.get('hint') or e.get('label') or rid or e.get('text') or e['cls']  # a field is not named by what was typed into it
    return e.get('text') or e.get('label') or e.get('hint') or rid or e['cls']

def events_of(els):
    """Candidate events of a screen: (event id, kind, element). One event per element identity (repeated rows collapse)."""
    out, seen = [], set()
    for e in els:
        if e['rid'].startswith('com.android.systemui') or 'disabled' in e['flags']: continue
        kind = 'type' if e['cls'].endswith('EditText') else 'tap' if 'clickable' in e['flags'] else 'scroll' if 'scroll' in e['flags'] else None
        if kind and (ev := f'{kind}:{element_key(e)}') not in seen: seen.add(ev); out.append((ev, kind, e))
    return out + [('key:back', 'key', None)]

def screen_of(obs):
    title = next((e.get('text') for e in obs['elements'] if e['rid'] == 'android:id/alertTitle'), None)
    return (obs['activity'] or obs['package'] or 'unknown') + (f' · dialog "{title}"' if title else '')

def texts(obs): return {v for e in obs['elements'] for v in (e.get('text'), e.get('value')) if v}

def diff(a, b):
    """Same-window effect of one event: element identities that appeared/disappeared and enabled/checked changes."""
    ka = {element_key(e): e for e in a['elements']}; kb = {element_key(e): e for e in b['elements']}
    flag = lambda e, f: f in e['flags']
    return {'appeared': [name_of(kb[k]) for k in kb.keys()-ka.keys()], 'disappeared': [name_of(ka[k]) for k in ka.keys()-kb.keys()],
            'enabled': [name_of(kb[k]) for k in ka.keys() & kb.keys() if flag(ka[k], 'disabled') and not flag(kb[k], 'disabled')],
            'disabled': [name_of(kb[k]) for k in ka.keys() & kb.keys() if not flag(ka[k], 'disabled') and flag(kb[k], 'disabled')],
            'checked': [name_of(kb[k]) for k in ka.keys() & kb.keys() if not flag(ka[k], 'checked') and flag(kb[k], 'checked')],
            'unchecked': [name_of(kb[k]) for k in ka.keys() & kb.keys() if flag(ka[k], 'checked') and not flag(kb[k], 'checked')],
            'errors': [t for k in kb.keys()-ka.keys() if (t := kb[k].get('text')) and ERRORISH.search(t)]}

class Explorer:
    """config: max_steps, max_seconds, allow (regexes of labels authorized despite DENY), inputs ({field name: text}),
    screenshots (bool). reasoner: optional async (question, obs) -> {'text', 'usage'} for ambiguous input."""
    def __init__(self, device, state, audit_id=None, config=None, reasoner=None, log=None):
        self.d, self.state, self.db, self.artifacts = device, state, state.db, state.artifacts
        self.id = audit_id or uuid.uuid4().hex[:12]
        self.cfg = {'max_steps': 150, 'max_seconds': 900, 'max_actions': 300, 'max_model_calls': 10, 'max_swipes': 12, 'allow': [], 'inputs': {}, 'screenshots': True, 'settle': 0.25, **(config or {})}
        self.allow = [re.compile(x, re.I) for x in self.cfg['allow']]
        self.reasoner, self.log = reasoner, log or (lambda *a: None)
        self.entered = {}  # text value -> field name, for lifecycle observation
        self.target = None
        self.bad = __import__('collections').Counter()  # (state, event, expected state) -> times it did not repeat; dropped at 2 (one may be timing)
        self._nav_swipes = 0
        self.stats = {'steps': 0, 'interactions': 0, 'model_calls': 0, 'model_tokens': 0, 'restarts': 0, 'redundant': 0, 'stale': 0, 'left_app': 0, 'revisits': 0, 'elapsed': 0.0, 'inferred_inputs': 0}

    # ── persistence ──
    def _open(self):
        row = self.db.execute('SELECT status,config,stats FROM audits WHERE id=?', (self.id,)).fetchone()
        if row:
            if row[0] == 'completed': raise ValueError(f'audit {self.id} already completed')
            stored = json.loads(row[1])
            if (stored['package'], stored['serial']) != (self.d.package, self.d.serial): raise ValueError('resume must target the same app and device')
            for k in ('device_build', 'app_version'):  # a different emulator image or a reinstalled app on the same serial is a different target
                if stored.get(k) and stored[k] != getattr(self.d, k, None): raise ValueError(f'resume refused: {k} changed since the audit began ({stored[k]} → {getattr(self.d, k, None)})')
            self.stats |= json.loads(row[2] or '{}')
            # Budgets are totals over the whole audit. A resume that cannot take one more step is refused with the way out,
            # instead of returning the same budget_exhausted summary (ADR-0016 live: two such resumes added nothing).
            used = [f"{k} {self.stats[u]:g} of {self.cfg[k]:g}" for k, u in (('max_steps', 'steps'), ('max_actions', 'interactions'), ('max_seconds', 'elapsed')) if self.stats[u] >= self.cfg[k]]
            if used: raise ValueError(f'audit {self.id}: budget already used ({", ".join(used)}). Budgets are totals for the whole audit: resume with larger values (for example max_steps {self.stats["steps"] + 250}, max_seconds {int(self.stats["elapsed"]) + 1500})')
            for v, f in json.loads(row[2] or '{}').get('entered', {}).items(): self.entered[v] = f
            return True
        with self.db: self.db.execute('INSERT INTO audits VALUES(?,?,?,?,?,?,?,?)', (self.id, self.d.serial, self.d.package,
            json.dumps({**self.cfg, 'package': self.d.package, 'serial': self.d.serial, 'app_version': getattr(self.d, 'app_version', None), 'device_build': getattr(self.d, 'device_build', None), 'display': getattr(self.d, 'display', None)}), 'running', '{}', time.time(), time.time()))
        return False

    def _elapsed(self):
        base, t0 = getattr(self, '_clock', (self.stats['elapsed'], time.monotonic()))
        return base+time.monotonic()-t0

    def _save(self, status='running'):
        self.stats['elapsed'] = round(self._elapsed(), 1)
        with self.db: self.db.execute('UPDATE audits SET status=?, stats=?, updated=? WHERE id=?', (status, json.dumps({**self.stats, 'entered': self.entered, 'device': self.d.stats}), time.time(), self.id))

    def _record_state(self, obs):
        if self.db.execute('SELECT 1 FROM audit_states WHERE audit_id=? AND state=?', (self.id, obs['state'])).fetchone(): return False
        h = self.artifacts.put(json.dumps(obs['raw']).encode(), 'application/json', None)
        png = self.artifacts.put(obs['png'], 'image/png', None) if obs.get('png') else None
        els = [{k: v for k, v in e.items() if k != 'ref'} for e in obs['elements']]
        with self.db:
            self.db.execute('INSERT INTO audit_states VALUES(?,?,?,?,?,?,?)', (self.id, obs['state'], screen_of(obs), self.stats['steps'], json.dumps(els), h, png))
            for ev, kind, e in (events_of(obs['elements']) if self.d.in_app(obs) else []):
                status, detail = 'untested', {'kind': kind, 'target': name_of(e) if e else 'back'}
                names = [x for x in ((e.get('text'), e.get('label'), e['rid'].split(':id/')[-1]) if e else ()) if x]
                hit = next((m for x in names if (m := DENY.search(x))), None)
                if kind in ('tap', 'type') and ad_element(e, obs['elements']):
                    status, detail['reason'] = 'blocked', 'advertising content (ad unit or its card): never tapped'; detail['ad'] = True
                elif kind == 'tap' and opaque_surface(e, obs['elements']):
                    status, detail['reason'] = 'blocked', 'unlabelled screen-sized surface with no visible content: effect unknown, not tapped blind'; detail['needs'] = 'visual interpretation: opaque surface'
                elif kind == 'tap' and hit and not any(a.search(x) for a in self.allow for x in names):
                    status, detail['reason'] = 'blocked', f'not authorized: "{hit.group(0)}" actions are destructive, paid or external'
                elif kind in ('tap', 'type') and 'covered' in e['flags']:
                    status, detail['reason'] = 'blocked', f'covered by {q_or(e.get("covered_by"))}, which takes the touches; not operable at its position'; detail['occluded'] = True
                elif kind != 'scroll' and status == 'untested' and (twin := self._twin(obs, ev)): status, detail['covered_by'] = 'covered', twin
                if kind == 'tap' and not (e.get('text') or e.get('label') or e['rid']):
                    detail['needs'] = 'visual interpretation: unlabeled control'
                self.db.execute('INSERT OR IGNORE INTO audit_events VALUES(?,?,?,?,?)', (self.id, obs['state'], ev, status, json.dumps(detail)))
        return True

    def _variants(self, screen, state, els, ev, status):
        """Other states of the same screen sharing >= 80 % element identities whose event ev has this status. Exercising ev in
        one such variant covers the rest; the overlap test keeps single-activity apps' distinct pages apart."""
        keys = {element_key(e) for e in els}
        for st, other in self.db.execute("SELECT s.state, s.elements FROM audit_states s JOIN audit_events e USING(audit_id,state) WHERE audit_id=? AND s.screen=? "
                                         "AND s.state!=? AND e.event=? AND e.status=?", (self.id, screen, state, ev, status)):
            o = {element_key(e) for e in json.loads(other)}
            if len(keys & o) >= 0.8*len(keys | o): yield st

    def _twin(self, obs, ev): return next(self._variants(screen_of(obs), obs['state'], obs['elements'], ev, 'done'), None)

    def _cover(self, st, ev):
        screen, els = self.db.execute('SELECT screen, elements FROM audit_states WHERE audit_id=? AND state=?', (self.id, st)).fetchone()
        if ev.startswith('scroll:'): return  # a scrolled position shows different content: never covered by another variant
        for other in list(self._variants(screen, st, json.loads(els), ev, 'untested')):
            d = json.loads(self.db.execute('SELECT detail FROM audit_events WHERE audit_id=? AND state=? AND event=?', (self.id, other, ev)).fetchone()[0])
            if 'try' not in d and 'retry_after' not in d: self._mark(other, ev, 'covered', covered_by=st)  # a reasoned retry is never covered

    def _mark(self, st, ev, status, **detail):
        row = self.db.execute('SELECT detail FROM audit_events WHERE audit_id=? AND state=? AND event=?', (self.id, st, ev)).fetchone()
        with self.db: self.db.execute('INSERT OR REPLACE INTO audit_events VALUES(?,?,?,?,?)', (self.id, st, ev, status, json.dumps({**json.loads(row[0] if row else '{}'), **detail})))

    def _step(self, a, ev, b, mode, ms, effect):
        self.stats['steps'] += 1
        with self.db: self.db.execute('INSERT INTO audit_steps VALUES(?,?,?,?,?,?,?,?,?)', (self.id, self.stats['steps'], a, ev, b, mode, round(ms, 1), json.dumps(effect), time.time()))
        self._save()

    def untested(self, st):
        return [r[0] for r in self.db.execute("SELECT event FROM audit_events WHERE audit_id=? AND state=? AND status='untested' ORDER BY rowid", (self.id, st))]

    def next_event(self, st):
        """The next event to explore here: a reasoned input first, a retried submit only after its input, BACK last."""
        rows = [(ev, json.loads(d)) for ev, d in self.db.execute("SELECT event, detail FROM audit_events WHERE audit_id=? AND state=? AND status='untested' ORDER BY rowid", (self.id, st))]
        waiting = {ev for ev, _ in rows}
        ready = [(ev, d) for ev, d in rows if d.get('retry_after') not in waiting]
        return next((ev for ev, d in ready if 'try' in d), None) or next((ev for ev, _ in ready if ev != 'key:back'), None) or (ready[0][0] if ready else None)

    def graph(self):
        """Known transitions: the latest observed outcome of each (state, event), minus edges that failed when navigated
        (data-dependent: e.g. "back" reaches a list only while it has items)."""
        last, scrolls = {}, set()
        for a, ev, b in self.db.execute("SELECT from_state,event,to_state FROM audit_steps WHERE audit_id=? AND mode IN ('explore','navigate') ORDER BY step", (self.id,)):
            last[a, ev] = b
            # a scroll's outcome depends on the hidden scroll position: every outcome it ever had is a real edge
            if ev.startswith('scroll:') and a != b: scrolls.add((a, ev, b))
        g = {}
        for a, ev, b in [(a, ev, b) for (a, ev), b in last.items()] + sorted(scrolls):
            if a != b and self.bad[a, ev, b] < 2: g.setdefault(a, {}).setdefault(b, ev)
        return g

    async def launched(self):
        """Cold launch, then observe until two reads agree: a splash or loading screen that advances on a timer is not the
        start state (ADR-0016 live: routes recorded from a splash did not replay and the audit stopped at 66 of 400 steps)."""
        await self.d.launch(restart=True); obs = await self.observe(); wait = self.cfg.get('launch_settle', 1.5 if self.cfg.get('settle', 0.25) else 0)
        for _ in range(4 if wait else 0):
            await asyncio.sleep(wait); new = await self.observe()
            if new['state'] == obs['state']: break
            obs = new
        # A stable screen of the app with nothing to act on but Back is a splash or loading screen, not the start state
        # (ADR-0016 live, offline phone: a 27 s splash was audited as the whole app, "completed" after 3 steps).
        end = time.monotonic() + self.cfg.get('launch_timeout', 60)
        while wait and self.d.in_app(obs) and len(events_of(obs['elements'])) == 1 and time.monotonic() < end:
            await asyncio.sleep(2 * wait); obs = await self.observe()
        return obs

    async def first_launch(self):
        """Operator-granted only (it clears the app's data): what a first launch shows and whether it shows once. Clear the
        data, cold-launch, tap the intro's forward control until none is left (at most intro_steps), then force-stop and
        relaunch with the data kept, then press Back there. Only observations are stored; the PRD states them as such."""
        await self.d.clear_data()
        # pages of one intro often share a layout (one content-free state); a page is new when its texts differ too
        obs = await self.launched(); fresh, walk = obs['state'], []; seen = {(obs['state'], frozenset(texts(obs)))}
        for _ in range(self.cfg.get('intro_steps', 12)):
            ev = forward(obs['elements']) if self.d.in_app(obs) else None
            if not ev: break
            # each page's texts and the control's own label are kept here: pages sharing one state keep only page 1's elements
            shown = [e['text'] for e in obs['elements'] if e.get('text')][:4]
            control = next(e.get('text') or e.get('label') for x, _, e in events_of(obs['elements']) if x == ev)
            new = await self.do(obs, ev, 'first_launch')
            if new is None: break
            walk.append([obs['state'], ev, new['state'], shown, control]); obs = new
            if (page := (new['state'], frozenset(texts(new)))) in seen: break  # a forward tap that changes nothing (or loops) ends the walk
            seen.add(page)
        rel = await self.launched()
        self._step(obs['state'], 'launch:relaunch', rel['state'], 'first_launch', 0, {'left_app': not self.d.in_app(rel)})
        reached = [w[2] for w in walk]
        if rel['state'] == fresh: result = 'no_intro' if not walk else 'repeats'
        elif rel['state'] in reached: result = 'once'
        else: result = 'unresolved'  # the relaunch opened a screen the walk never reached
        intro = [w[0] for w in walk[:reached.index(rel['state'])+1]] if result == 'once' else []
        for w in walk if result == 'once' else []: self._mark(w[0], w[1], 'done', to=w[2])  # a single-time intro is never reachable again
        back = await self.do(rel, 'key:back', 'first_launch') if self.d.in_app(rel) else None
        self.stats['first_launch'] = {'fresh': fresh, 'walk': walk, 'relaunch': rel['state'], 'result': result, 'intro': intro,
                                      'back_to': back['state'] if back and self.d.in_app(back) else None}
        self._save(); self.log('first launch', result, f'{len(walk)} forward taps')

    def route(self, start):
        """Path to the current navigation target while it is reachable and unexplored; otherwise pick the nearest new one.
        Holding the target (DroidBot's __nav_target) stops oscillating between two equally near targets."""
        if self.target and self.untested(self.target):
            p = self.path(start, self.target)
            if p: return p
        p = self.path(start); self.target = p[-1][2] if p else None
        return p

    def path(self, start, goal=None):
        """Shortest known event path (BFS; DroidBot uses networkx shortest paths) to goal, or to the nearest state with
        untested events. Edges that failed when navigated are already out of the graph."""
        g, prev, q = self.graph(), {start: None}, deque([start])
        while q:
            s = q.popleft()
            if s != start and (s == goal if goal else self.untested(s)):
                steps = []
                while prev[s]: steps.append(prev[s]); s = prev[s][0]
                return steps[::-1]  # [(from, event, to)]
            for t, ev in g.get(s, {}).items():
                if t not in prev: prev[t] = (s, ev, t); q.append(t)
        return None

    # ── device interaction ──
    async def observe(self):
        """Read until the screen is stable (two equal states) or 4 reads; record a new state with its evidence."""
        obs = await self.d.observe()
        for _ in range(3):
            await asyncio.sleep(self.cfg['settle'])
            nxt = await self.d.observe()
            if nxt['state'] == obs['state']: obs = nxt; break
            obs = nxt
        # Another app's or a system window is never captured or recorded as a state of the audited app (ADR-0015).
        if not self.d.in_app(obs): return obs
        if self.cfg['screenshots'] and not self.db.execute('SELECT 1 FROM audit_states WHERE audit_id=? AND state=?', (self.id, obs['state'])).fetchone():
            obs['png'] = await self.d.screenshot()
        new = self._record_state(obs)
        if not new: self.stats['revisits'] += 1
        return obs

    def visible(self, obs):
        # case-insensitive: text-all-caps button styles (common on OEM themes) change only how a value is displayed
        return sorted(v for v in self.entered if any(v.casefold() in t.casefold() for t in texts(obs)))

    def _value_for(self, e, st):
        row = self.db.execute("SELECT detail FROM audit_events WHERE audit_id=? AND state=? AND event=?", (self.id, st, f'type:{element_key(e)}')).fetchone()
        proposed = json.loads(row[0]).get('try') if row else None
        name = name_of(e)
        # one distinct value per field, so where a value shows up later traces which field's data it is
        return proposed or next((v for k, v in self.cfg['inputs'].items() if k.lower() in (name.lower(), e['rid'].lower())), None) \
            or next((v for v, f in self.entered.items() if f == name), f'Audit {len(self.entered)+1}')

    async def do(self, obs, ev, mode):
        self.current = (obs['state'], ev)  # what was in progress if the device driver dies
        kind, key = ev.split(':', 1)
        e = next((x for x in obs['elements'] if kind != 'key' and element_key(x) == key and 'disabled' not in x['flags']), None)
        if kind != 'key' and not e:
            self._mark(obs['state'], ev, 'failed', reason='target not on screen'); return None
        t0 = time.monotonic(); value = None
        try:
            if kind == 'tap': await self.d.tap(obs['id'], e['ref'])
            elif kind == 'type':
                value = self._value_for(e, obs['state']); await self.d.type_text(obs['id'], e['ref'], value)
                # traced across screens only when distinctive: a short or all-digit value would match unrelated text
                if len(value) >= 6 and not value.isdigit(): self.entered[value] = name_of(e)
            elif kind == 'scroll': await self.d.scroll(obs['id'], e['ref'])
            else: await self.d.key(obs['id'], 'back')
        except DeviceError as x:
            if x.code in ('STALE_ELEMENT', 'STALE_SCREEN'): self.stats['stale'] += 1; self._mark(obs['state'], ev, 'untested', last_error=x.code); return await self.observe()
            raise
        self.stats['interactions'] += 1
        new = await self.observe()
        effect = {'left_app': not self.d.in_app(new)} | ({'value': value} if value else {})
        if new['activity'] == obs['activity'] and self.d.in_app(new): effect |= {k: v for k, v in diff(obs, new).items() if v}
        if kind == 'type':  # did the field take the text? (occluded fields, input filters and length limits do not)
            field = next((x for x in new['elements'] if element_key(x) == key), None)
            if not field or (field.get('text') or '') != value: effect['input_rejected'] = (field or {}).get('text') or ''
        effect['values_seen'] = self.visible(new)  # always recorded: lifecycle reads an absence as removal
        if mode == 'explore' and new['state'] == obs['state'] and not any(effect.get(k) for k in ('appeared', 'disappeared', 'enabled', 'disabled', 'checked', 'unchecked', 'errors')):
            self.stats['redundant'] += 1  # an event with no observable effect
        self._step(obs['state'], ev, new['state'], mode, (time.monotonic()-t0)*1000, effect)
        if mode == 'explore' and kind == 'scroll' and new['state'] == obs['state'] and texts(new) != texts(obs):
            # same kinds of rows, new content (a long homogeneous list): not at the end yet
            n = json.loads(self.db.execute('SELECT detail FROM audit_events WHERE audit_id=? AND state=? AND event=?', (self.id, obs['state'], ev)).fetchone()[0]).get('swipes', 0)+1
            if n < self.cfg['max_swipes']: self._mark(obs['state'], ev, 'untested', swipes=n); return new
            self._mark(obs['state'], ev, 'done', swipes=n, end='swipe budget reached before the content stopped changing'); return new
        if mode == 'explore':
            self._mark(obs['state'], ev, 'done', to=new['state']); self._cover(obs['state'], ev)
            if kind == 'tap' and effect.get('errors'): await self._ambiguous(obs, new, ev, effect)
        return new

    async def _ambiguous(self, before, after, submit, effect):
        """A submit was rejected. First derive a value from the error text and the field's name (no model): "4 digits",
        "valid email", "at least 8 characters"; retry the field and the submit once with it. Only when that derives nothing,
        or the derived value was rejected too, ask the reasoner (within max_model_calls); otherwise record needs_model."""
        fields = [e for e in before['elements'] if e['cls'].endswith('EditText')]
        named = [f for f in fields if any(name_of(f).lower() in t.lower() for t in effect['errors'])]
        for f in named or fields:
            ev = f'type:{element_key(f)}'
            row = self.db.execute('SELECT detail FROM audit_events WHERE audit_id=? AND state=? AND event=?', (self.id, before['state'], ev)).fetchone()
            d = json.loads(row[0]) if row else {}
            tried = self._value_for(f, before['state'])
            v = None if 'inferred' in d else infer_input(name_of(f), effect['errors'], len(self.entered)+1)
            if v and v != tried:
                self.stats['inferred_inputs'] += 1
                self._mark(before['state'], ev, 'untested', **{'try': v, 'inferred': '; '.join(effect['errors'])}); self._mark(before['state'], submit, 'untested', retry_after=ev)
                continue
            q = (f'The field "{name_of(f)}" was filled with "{tried}" and the app showed: {"; ".join(effect["errors"])}. '
                 'Reply with one valid value for this field (characters A-Z a-z 0-9 space . _ @ -) and nothing else, or NONE.')
            if not self.reasoner or 'reasoned' in d or self.stats['model_calls'] >= self.cfg['max_model_calls']:
                self._mark(before['state'], ev, 'done', needs_model=q); continue
            r = await self.reasoner(q, after); self.stats['model_calls'] += 1; self.stats['model_tokens'] += r.get('tokens') or 0
            v = (r.get('text') or '').strip().strip('"')
            if v != 'NONE' and re.fullmatch(r'[A-Za-z0-9 ._@-]{1,64}', v):
                self._mark(before['state'], ev, 'untested', **{'try': v, 'reasoned': q}); self._mark(before['state'], submit, 'untested', retry_after=ev)
            else: self._mark(before['state'], ev, 'done', needs_model=q, reasoned=q, model_answer=v[:200])

    async def run(self):
        """Explore until exhausted or a budget ends. Returns the audit summary. Cancellation leaves a resumable audit."""
        resumed = self._open(); t0 = time.monotonic(); restarted = False
        self._clock = (self.stats['elapsed'], t0)  # time budget is cumulative across resumes
        self.log('audit', self.id, 'resumed' if resumed else 'started')
        try:
            if self.cfg.get('first_launch') and 'first_launch' not in self.stats: await self.first_launch()
            obs = await self.launched(); outside = 0; caused = False; ads = 0; status = None
            while self.stats['steps'] < self.cfg['max_steps'] and self.stats['interactions'] < self.cfg['max_actions'] and self._elapsed() < self.cfg['max_seconds']:
                if getattr(self.d, 'is_ad', lambda o: False)(obs):
                    # an ad in front: wait for its countdown, then the system Back key; never tap it, never relaunch (that shows another)
                    ads += 1; self.stats['ads'] = self.stats.get('ads', 0)+1
                    if ads > 10:  # not an error of the app or the device: the audit ends with what it observed, and says why
                        self.stats['blocked_by'] = f'an ad ({obs["activity"]}) could not be dismissed with Back or a relaunch; ads are never tapped'
                        status = 'blocked'; break
                    # ADR-0017 live: Back closed the launch ad once its countdown ended, but 4 Backs 3 s apart did not; waits grow (3+6+9+12 s)
                    await asyncio.sleep(self.cfg.get('ad_wait', 3) * min(ads, 4))
                    # Back first; a relaunch brings the app's own task in front of an ad hosted by another package (e.g. a remote ad process)
                    # ADR-0017 live: this relaunch observed the splash at once, recorded it as a state with no route, and the audit
                    # ended after 32 of 400 steps; relaunches wait the splash out like the first launch
                    if ads == 5: new = await self.launched(); self.stats['restarts'] += 1; ev = 'relaunch'
                    else: await self.d.recover_back(); ev = 'key:back'; new = await self.observe()
                    self._step(obs['state'], ev, new['state'], 'recover', 0, {'from': 'ad: '+obs['activity'], 'values_seen': self.visible(new)}); obs = new
                    continue
                ads = 0
                if not self.d.in_app(obs):  # another app or a system window (ANR, permission prompt)
                    outside += 1; self.stats['left_app'] += 1
                    front = obs['package'] or obs['activity']
                    if outside > 4: raise DeviceError('UNAVAILABLE', f'{self.d.package} could not be brought to the foreground; in front: {front}')
                    # Back only to leave a window the explorer's own last action opened; never input into an app that was
                    # already in front (e.g. the user's app at start): relaunch the authorized app instead.
                    if outside == 1 and caused: await self.d.recover_back(); ev = 'key:back'
                    else: new = await self.launched(); self.stats['restarts'] += 1; ev = 'relaunch'
                    if ev == 'key:back': new = await self.observe()
                    self._step(obs['state'], ev, new['state'], 'recover', 0, {'from': front, 'values_seen': self.visible(new)}); obs = new
                    continue
                outside = 0; caused = True  # the next foreign window, if any, is one this action opened
                ev = self.next_event(obs['state'])
                if ev:
                    obs = await self.do(obs, ev, 'explore') or obs; restarted = False; continue
                route = self.route(obs['state'])
                if route:
                    _, ev, expect = route[0]
                    new = await self.do(obs, ev, 'navigate')
                    if new and ev.startswith('scroll:') and new['state'] == obs['state'] and texts(new) != texts(obs) and self._nav_swipes < self.cfg['max_swipes']:
                        self._nav_swipes += 1  # still moving through rows of the same kinds: keep scrolling toward the target
                    elif not new or new['state'] != expect:  # the app did not repeat the recorded transition: do not rely on it again
                        self.bad[obs['state'], ev, expect] += 1; self.stats['nav_diverged'] = self.stats.get('nav_diverged', 0)+1
                    if new and new['state'] != obs['state']: self._nav_swipes = 0
                    obs = new or obs; continue
                if restarted:  # nothing untested is reachable from the launch state any more (earlier actions changed app data)
                    with self.db: self.db.execute("UPDATE audit_events SET status='unreachable' WHERE audit_id=? AND status='untested'", (self.id,))
                    break
                obs = await self.launched(); self.stats['restarts'] += 1; restarted = True; caused = False
                self._step(None, 'restart', obs['state'], 'restart', 0, {'values_seen': self.visible(obs)})
            if status is None: status = 'completed' if not self._remaining() else 'budget_exhausted'
        except asyncio.CancelledError: self._save('interrupted'); raise
        except DeviceError as e:
            self.stats['error'] = f'{e.code}: {e}'
            if e.code == 'UNAVAILABLE' and getattr(self, 'current', None):
                # ADR-0016 live: one screen made the driver time out; every resume walked back to it and died again. The
                # action in progress is not retried; a second driver failure from the same state blocks the rest of it.
                st, ev = self.current; fails = self.stats.setdefault('driver_failures', {}); fails[st] = fails.get(st, 0) + 1
                why = f'the device driver failed during or right after this action ({str(e)[:120]}); not retried'
                if (self.db.execute('SELECT status FROM audit_events WHERE audit_id=? AND state=? AND event=?', (self.id, st, ev)).fetchone() or [''])[0] == 'untested':
                    self._mark(st, ev, 'blocked', reason=why)
                if fails[st] >= 2:
                    with self.db: self.db.execute("UPDATE audit_events SET status='blocked', detail=json_set(detail,'$.reason',?) WHERE audit_id=? AND state=? AND status='untested'", (why, self.id, st))
            self._save('failed'); raise
        self.stats['seconds'] = round(self._elapsed(), 1); self._save(status)
        return self.summary()

    def _remaining(self):
        return self.db.execute("SELECT count(*) FROM audit_events e JOIN audit_states s USING(audit_id,state) WHERE audit_id=? AND status='untested'", (self.id,)).fetchone()[0]

    def summary(self):
        q = lambda sql: self.db.execute(sql, (self.id,)).fetchall()
        status, stats = self.db.execute('SELECT status,stats FROM audits WHERE id=?', (self.id,)).fetchone()
        return {'audit_id': self.id, 'status': status, 'states': q('SELECT count(*) FROM audit_states WHERE audit_id=?')[0][0],
                'screens': [r[0] for r in q('SELECT DISTINCT screen FROM audit_states WHERE audit_id=? ORDER BY first_step')],
                'events': dict(q('SELECT status,count(*) FROM audit_events WHERE audit_id=? GROUP BY status')),
                'transitions': q("SELECT count(DISTINCT from_state||event||to_state) FROM audit_steps WHERE audit_id=? AND from_state!=to_state")[0][0],
                'stats': json.loads(stats)}

def device_grant(g):
    """Validate an operator's device grant: {'serial', 'apps': [Android packages, any number], 'allow': [regex of labels
    authorized despite DENY]}. One app may also be given as 'package'. ADR-0017: a new app may be derived from many references."""
    from .device import PACKAGE
    if not isinstance(g, dict) or not isinstance(g.get('serial'), str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,64}', g['serial']): raise ValueError('device.serial must be an adb serial')
    apps = g.get('apps', [g['package']] if 'package' in g else None)
    if not isinstance(apps, list) or not apps or any(not isinstance(x, str) or not PACKAGE.fullmatch(x) for x in apps) or len(set(apps)) != len(apps):
        raise ValueError('device.apps must be a non-empty list of distinct Android package names')
    allow = g.get('allow', [])
    if not isinstance(allow, list) or len(allow) > 20 or any(not isinstance(x, str) or not 0 < len(x) <= 100 for x in allow): raise ValueError('device.allow must be up to 20 label patterns')
    for x in allow: re.compile(x)
    for k in ('install', 'clean_install'):
        if not isinstance(g.get(k, False), bool): raise ValueError(f'device.{k} must be boolean')
    if g.get('clean_install') and not g.get('install'): raise ValueError('device.clean_install needs device.install')
    return {'serial': g['serial'], 'apps': apps, 'allow': allow} | {k: True for k in ('install', 'clean_install') if g.get(k)}

def provider_reasoner(provider):
    """One model turn per ambiguous input: the question, the screen elements and the native screenshot. No tools."""
    import base64
    from .device import compact
    async def ask(question, obs):
        images = [{'mime': 'image/png', 'data': base64.b64encode(obs['png']).decode()}] if obs.get('png') else []
        turn = await provider.turn(provider.start(f'{question}\n\nScreen elements:\n{compact(obs["elements"])}', images), [], lambda *a, **k: None)
        return {'text': turn.text, 'tokens': turn.tokens}
    return ask

async def run_audit(state, grant, package, lease_dir, out_dir, *, owner, config=None, reasoner=None, research=(), name=None, resume=None, log=None):
    """Explore one granted app on the granted device, then write PRD-1.md (functional), PRD-2.md (design, navigation, onboarding), evidence.md and prd.json."""
    from pathlib import Path
    from .device import AndroidDevice
    from .prd import generate
    if package not in grant['apps']: raise ValueError(f'{package} is not in the device grant')
    d = AndroidDevice(grant['serial'], package, lease_dir, owner)
    await d.open()
    try:
        ex = Explorer(d, state, resume, {**(config or {}), 'allow': grant['allow']}, reasoner, log)
        summary = await ex.run()
    finally: await d.close()
    r = generate(state.db, ex.id, name, research)
    out = Path(out_dir)/ex.id; out.mkdir(parents=True, exist_ok=True)
    (out/'PRD-1.md').write_text(r['prd1'], encoding='utf-8'); (out/'PRD-2.md').write_text(r['prd2'], encoding='utf-8')
    (out/'evidence.md').write_text(r['evidence'], encoding='utf-8')
    (out/'prd.json').write_text(json.dumps({**r['structured'], 'problems': r['problems'], 'audit': summary}, indent=1, ensure_ascii=False), encoding='utf-8')
    return {**summary, 'prd': [str(out/'PRD-1.md'), str(out/'PRD-2.md')], 'prd_valid': not r['problems'], 'problems': r['problems']}
