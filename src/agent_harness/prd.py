"""Structured PRD from a persisted reference-app audit (P6.4, ADR-0011), and its validation.

Evidence ids and the checks follow App Factory's source-app.mjs (krish-dabhi45/app-factory f309cf0, MIT): every evidence
item has an id on its own line ("## S01 · <screen>", "- E03 · <event>"), every requirement line carries a source tag, every
cited id exists, every evidence id is cited, quoted texts must appear in the evidence, vague wording is rejected, business
rules are "<action> <target> when <condition>" lines and lifecycles are "statuses:" / "A → B when <trigger>" lines.
Changes for independent redesign: the source app's theme and assets are not preserved (theme.json, palette and the
"Reused from the source app" section are dropped, and a requirement to copy the source's colours, icons or assets is an
error), and tags name the claim's standing: observed (seen on the device), inferred (derived from several observations),
advertised (public web text, untrusted), proposed (a design decision with a recorded rationale) and inaccessible (not
exercised; why is recorded). Nothing about the backend is stated unless advertised."""
import json, re
from pathlib import Path
from .device import AD_TEXT, ad_element, element_key
from . import design
from .audit import DENY

SECTIONS = ['App', 'Feature inventory', 'Onboarding', 'User journeys', 'Navigation flow', 'Screen specifications', 'Screen design', 'Functional requirements',
            'Business rules', 'Data lifecycle', 'Exceptional states', 'Acceptance criteria', 'Traceability', 'Unresolved behavior', 'Sources']
# PRD-1: what the app does. PRD-2: what each screen holds, how screens connect, and the first-launch intro. App and Sources head both.
PRD1 = ['App', 'Feature inventory', 'Functional requirements', 'Business rules', 'Data lifecycle', 'Exceptional states', 'Acceptance criteria', 'Traceability',
        'Unresolved behavior', 'Sources']
PRD2 = ['App', 'Onboarding', 'User journeys', 'Navigation flow', 'Screen specifications', 'Screen design', 'Sources']
NO_TAG = {'App', 'Traceability', 'Sources'}
TAG = re.compile(r'\[(observed|inferred|advertised|proposed|inaccessible): ([^\]]+)\]')
ID = re.compile(r'\b([SEBFPD]\d{2,})\b')
ID_LINE = re.compile(r'^(?:##|-)\s+([SEBFPD]\d{2,})\s+·', re.M)
STATUS_LINE = re.compile(r'^\s*[-*]\s+\S.*\bstatuses:\s*\S')
MOVE_LINE = re.compile(r'^\s*[-*]\s+\S.*→.*\bwhen\b\s*\S')
NONE_LINE = re.compile(r'^\s*[-*]\s+none:\s*\S', re.I)
RULE_LINE = re.compile(r'^\s*[-*]\s+(show|hide|require|make optional|lock|unlock|enable|disable|set)\b.*\bwhen\b\s*\S', re.I)
VAGUE = re.compile(r'\betc\b|\band (so on|more)\b|\bvarious\b|\bmisc(ellaneous)?\b|\bTBD\b|\bTODO\b|\bsomething like\b|\bsimilar to\b|\bas needed\b|'
                   r'\bappropriate(ly)?\b|\bmaybe\b|\bprobably\b|\bsomehow\b|\bstuff\b|…|\.\.\.', re.I)
BACKEND = re.compile(r'\b(server|backend|api|endpoint|database|cloud|sync(ed|s)?|webhook|microservice)\b', re.I)
SOURCE_LOOK = re.compile(r'#[0-9A-Fa-f]{6}\b|\b(reuse|copy|same|identical|original)\b[^.]{0,40}\b(icon|logo|colou?rs?|palette|font|image|asset|theme|artwork)', re.I)
norm = lambda t: re.sub(r'\s+', ' ', t.replace('\\n', ' '))

AD_LOADING = re.compile(r'\b(?:preparing|loading) (?:an? )?ads?\b', re.I)  # an in-app interstitial's placeholder
def label_of(e): return e.get('text') or e.get('label') or ''

def q(t): return '"' + ' '.join(str(t).split()).replace('"', "'") + '"'  # device text may span lines; one PRD line each

class Prd:
    """Builds evidence and requirement lines from the audit tables. Only what the audit recorded is stated."""
    def __init__(self, db, audit_id, name=None, research=(), artifacts=None):
        self.db, self.id = db, audit_id
        # screenshots live in the state's artifact store (<db stem>-artifacts/<sha[:2]>/<sha>) unless given
        self.artifacts = Path(artifacts) if artifacts else next((Path(f).with_name(Path(f).stem + '-artifacts') for _, n, f in db.execute('PRAGMA database_list') if n == 'main' and f), None)
        row = db.execute('SELECT package, serial, config, status, stats FROM audits WHERE id=?', (audit_id,)).fetchone()
        if not row: raise ValueError(f'no audit {audit_id}')
        self.package, self.serial, self.cfg, self.status, self.stats = row[0], row[1], json.loads(row[2]), row[3], json.loads(row[4] or '{}')
        self.name = name or self.package
        self.states = {s: {'screen': sc, 'step': st, 'elements': json.loads(els), 'hierarchy': h, 'screenshot': png}
                       for s, sc, st, els, h, png in db.execute('SELECT state, screen, first_step, elements, hierarchy, screenshot FROM audit_states WHERE audit_id=? ORDER BY first_step', (audit_id,))}
        self.events = [(s, ev, st, json.loads(d)) for s, ev, st, d in db.execute('SELECT state, event, status, detail FROM audit_events WHERE audit_id=? ORDER BY rowid', (audit_id,))]
        self.steps = [(n, a, ev, b, mode, json.loads(eff)) for n, a, ev, b, mode, eff in db.execute('SELECT step, from_state, event, to_state, mode, effect FROM audit_steps WHERE audit_id=? ORDER BY step', (audit_id,))]
        self.research = list(research)
        self.evidence, self.index, self.lines, self.reached = {}, {}, {s: [] for s in SECTIONS}, set()

    # ── evidence ──
    def _add(self, prefix, key, record):
        """The id of this evidence item, numbered per prefix in first-seen order."""
        if (prefix, key) not in self.index:
            i = self.index[prefix, key] = f'{prefix}{sum(1 for x in self.evidence if x[0] == prefix)+1:02d}'
            self.evidence[i] = {'_key': (prefix, key), **record}
        return self.index[prefix, key]

    def screen_id(self, screen): return self._add('S', screen, {'screen': screen})

    def in_app(self, s): return s in self.states and self.states[s]['elements'] is not None and not self.states[s]['screen'].startswith(('NexusLauncher', 'Launcher'))

    def label(self, ev):
        kind, _, key = ev.partition(':')
        if kind == 'key': return 'press Back'
        cls, _, name = key.partition('|')
        what = self.names.get(key, name.split(':id/')[-1])
        verb = "type into" if kind == "type" else "scroll" if kind == "scroll" else "tap"
        if key in self.real: return f'{verb} {q(what)}'
        inner = self.inner.get(key)
        return f'{verb} the {cls} containing {", ".join(q(t) for t in inner[:3])}' if inner else f'{verb} the {cls} (id {what or "none"})'

    def effect(self, eff):
        words = {'appeared': 'shows', 'disappeared': 'hides', 'enabled': 'enables', 'disabled': 'disables', 'checked': 'turns on', 'unchecked': 'turns off'}
        def items(xs):  # only text the device showed is quoted; ids and class names of unlabelled elements are counted, never quoted
            real = [q(x) for x in xs if x in self.shown]; n = len(xs)-len(real)
            return ', '.join(real + ([f'{n} unlabelled element{"s" if n > 1 else ""}'] if n else []))
        return '; '.join(f'{w} ' + items(eff[k]) for k, w in words.items() if eff.get(k)) or 'shows no visible change'

    def build(self):
        own = {s for s in self.states if self._own(s)}
        # a text field is named by its hint or label, never by the text the audit typed into it
        self.names, self.real = {}, set()  # real: names the device showed (quoted); others are resource ids (never quoted)
        self.shown = {v for st in self.states.values() for e in st['elements'] for v in (e.get('text'), e.get('label'), e.get('hint')) if v}
        for e in (e for st in self.states.values() for e in st['elements']):
            name = (e.get('hint') or e.get('label')) if e['cls'].endswith('EditText') else e.get('text') or e.get('label')
            if name: self.names[element_key(e)] = name; self.real.add(element_key(e))  # a hint seen in any variant beats the id (hints vanish once text is typed)
            else: self.names.setdefault(element_key(e), e['rid'].split(':id/')[-1])
        self.entered = self.stats.get('entered', {})
        # an unlabelled target is named by the texts drawn inside its bounds (first state that shows it)
        self.inner = {}
        for st in self.states.values():
            for e in st['elements']:
                k = element_key(e)
                if k in self.real or k in self.inner: continue
                l, t, r, b = e['bounds']
                txt = [c.get('text') or c.get('label') for c in st['elements'] if c is not e and (c.get('text') or c.get('label')) and l <= c['bounds'][0] and t <= c['bounds'][1] and c['bounds'][2] <= r and c['bounds'][3] <= b]
                if txt: self.inner[k] = txt
        screens = []
        for s, st in self.states.items():
            if s in own and st['screen'] not in screens: screens.append(st['screen'])
        sid = {sc: self.screen_id(sc) for sc in screens}
        scr = lambda s: self.states[s]['screen'] if s in self.states else None
        A = self.lines
        A['App'] += [f'- Name: **{self.name}** (independent redesign: the reference app\'s theme, icons and assets are not reused)',
                     f'- Reference: Android package `{self.package}` on {self.serial}, audit {self.id} ({self.status}; {self.stats.get("steps", 0)} steps, '
                     f'{self.stats.get("interactions", 0)} device interactions, {self.stats.get("model_calls", 0)} model calls)']
        # Screens
        for sc in screens:
            variants = [s for s in own if scr(s) == sc]
            els = {}
            for s in variants:
                for e in self.states[s]['elements']: els.setdefault((e['cls'], e['rid'], e.get('text') if not e['rid'] else '', e.get('hint')), e)
            shots = [self.states[s]['screenshot'] for s in variants if self.states[s]['screenshot']]
            self.evidence[sid[sc]] |= {'states': variants, 'screenshots': shots, 'hierarchies': [self.states[s]['hierarchy'] for s in variants]}
            A['Screen specifications'].append(f'### {sid[sc]} · {sc}')
            texts_by_id = {}
            for s in variants:
                for e in self.states[s]['elements']:
                    if e['rid'] and e.get('text'): texts_by_id.setdefault(e['rid'], set()).add(e['text'])
            listed = set()
            rows = {}  # resource id -> most rows of it seen at once: repeated rows are one list, not N requirements
            for s in variants:
                for rid, n in __import__('collections').Counter(e['rid'] for e in self.states[s]['elements'] if e['rid']).items(): rows[rid] = max(rows.get(rid, 0), n)
            for e in els.values():
                if e['rid'].startswith('com.android.systemui'): continue
                what = e.get('text') or e.get('label') or e.get('hint')
                if not what:
                    if e['rid'] and e['rid'] not in listed and ('clickable' in e['flags'] or 'scroll' in e['flags']):
                        listed.add(e['rid']); A['Screen specifications'].append(f'- {"scrollable area" if "scroll" in e["flags"] else "unlabeled control"} (id {e["rid"].split(":id/")[-1]}) [observed: {sid[sc]}]')
                    continue
                if rows.get(e['rid'], 0) > 1 and not e['cls'].endswith('EditText') and what not in self.entered:
                    if e['rid'] in listed: continue
                    listed.add(e['rid']); A['Screen specifications'].append(f'- list of repeated {"rows" if "clickable" not in e["flags"] else "buttons"} (id {e["rid"].split(":id/")[-1]}; up to {rows[e["rid"]]} visible at once), e.g. {q(what)} [observed: {sid[sc]}]'); continue
                if e['cls'].endswith('EditText'):
                    if element_key(e) in listed: continue  # one line per field, whatever was typed into it
                    listed.add(element_key(e)); what = self.names[element_key(e)]
                elif what in self.entered:  # a row or label showing data the audit typed
                    if e['rid'] in listed: continue
                    listed.add(e['rid']); A['Screen specifications'].append(f'- {"button" if "clickable" in e["flags"] else "text"} showing the value typed into {q(self.entered[what])} [observed: {sid[sc]}]'); continue
                elif len(texts_by_id.get(e['rid'], ())) > 1:
                    if e['rid'] in listed: continue
                    listed.add(e['rid']); A['Screen specifications'].append(f'- text whose content changed between visits (id {e["rid"].split(":id/")[-1]}; seen as {q(sorted(texts_by_id[e["rid"]])[0])}) [observed: {sid[sc]}]'); continue
                kind = 'text field' if e['cls'].endswith('EditText') else 'switch' if e['cls'] in ('Switch', 'SwitchCompat', 'CheckBox', 'ToggleButton') else \
                       'button' if 'clickable' in e['flags'] else 'text'
                hint = f' with hint {q(e["hint"])}' if e.get('hint') and e.get('hint') != what else ''
                A['Screen specifications'].append(f'- {kind} {q(what)}{hint} [observed: {sid[sc]}]')
            if len(variants) > 1: A['Screen specifications'].append(f'- {len(variants)} observed variants of this screen (controls shown, enabled or checked differ) [observed: {sid[sc]}]')
        self._design(screens, own, sid)
        # Transitions, features, requirements
        start = next((a for _, a, _, _, mode, _ in self.steps if mode in ('explore', 'navigate') and self._own(a)), None) or next((s for s in self.states if self._own(s)), None)
        fr = 0; seen = set()
        for n, a, ev, b, mode, eff in self.steps:
            if mode not in ('explore', 'navigate') or not self._own(a) or (scr(a), ev, scr(b)) in seen: continue
            seen.add((scr(a), ev, scr(b)))
            eid = self._add('E', (scr(a), ev, scr(b)), {'step': n, 'from': scr(a), 'event': ev, 'to': scr(b), 'effect': eff})
            if eff.get('left_app'): out = f'leaves the app (foreground: {scr(b)})'
            elif scr(b) != scr(a):
                out = f'opens {scr(b)} [{sid.get(scr(b), "")}]'.replace(' []', '')
                if scr(b) in sid: A['Navigation flow'].append(f'- {scr(a)} [{sid[scr(a)]}] → {scr(b)} [{sid[scr(b)]}]: {self.label(ev)} [observed: {eid}]')
            else: out = self.effect(eff)
            fr += 1
            line = f'{self.label(ev)} on {scr(a)} → {out}'
            A['Feature inventory'].append(f'- {line} [observed: {sid[scr(a)]}, {eid}]')
            if out == 'shows no visible change': continue  # recorded in the inventory; not a requirement to build
            A['Functional requirements'].append(f'- FR-{fr:02d} · {line} [observed: {eid}]')
            A['Acceptance criteria'].append(f'- AC-{fr:02d} · Given {scr(a)} is shown, when the user does {self.label(ev)}, then the app {re.sub(r" \[S\d+\]", "", out)} [observed: {eid}]')
            A['Traceability'].append(f'| FR-{fr:02d} | {eid} | {sid[scr(a)]} | {", ".join(self.evidence[sid[scr(a)]]["screenshots"][:1]) or "-"} |')
            if eff.get('errors'):
                A['Exceptional states'].append(f'- {q(eff["errors"][0])} is shown on {scr(b)} after {self.label(ev)} with the typed test input [observed: {eid}]')
            if 'input_rejected' in eff:
                A['Exceptional states'].append(f'- {scr(a)}: {self.label(ev)} with {q(eff.get("value"))} did not keep the text (field shows {q(eff["input_rejected"])}) [observed: {eid}]')
        if not A['Exceptional states']:
            A['Exceptional states'].append(f'- No error message appeared in the explored states [observed: {", ".join(list(sid.values())[:3])}]')
        if not A['Navigation flow']:
            A['Navigation flow'].append(f'- No event opened another screen of the app in the explored states [observed: {", ".join(list(sid.values())[:3])}]')
        self._onboarding(sid)
        self._journeys(start, sid)
        if not A['User journeys'] and start in self.states:
            A['User journeys'].append(f'- No journey from {scr(start)} to another screen was observed by exploration [observed: {sid[scr(start)]}]')
        self._rules(sid)
        self._lifecycle(sid)
        self._unresolved(sid)
        for i, r in enumerate(self.research, 1):
            fid = self._add('F', r['url'], {'url': r['url'], 'title': r.get('title'), 'excerpt': (r.get('excerpt') or '')[:300], 'untrusted': True})
            A['Feature inventory'].append(f'- advertised: {q((r.get("title") or r["url"])[:120])} — not verified on the device [advertised: {fid} {r["url"]}]')
        A['Traceability'][:0] = ['| Requirement | Evidence | Screen | Screenshot artifact |', '|---|---|---|---|']
        A['Sources'] += [f'- Device audit {self.id}: SQLite tables audits, audit_states, audit_events, audit_steps; hierarchies and screenshots in the run artifact store (SHA-256 named)']
        A['Sources'] += [f'- {fid} · {self.evidence[fid]["url"]}' for fid in self.evidence if fid[0] == 'F']
        return self

    def _design(self, screens, own, sid):
        """Screen design: per distinct state, the classified components in dp, layout metrics and the measured visual tone."""
        A = self.lines['Screen design']; disp = self.cfg.get('display'); unit = 'dp'
        A.append('Components are classified from the element tree (kind inferred from class, flags and geometry); sizes and positions are '
                 'measured. Corner radius, elevation, typeface and icon artwork cannot be read from the tree and are not stated. Colour '
                 'families describe the reference\'s tone only; the redesign defines its own palette.')
        for sc in screens:
            variants = []
            for s in (s for s in own if self.states[s]['screen'] == sc):
                if any(ad_element(e, self.states[s]['elements']) or AD_TEXT.match(label_of(e)) or AD_LOADING.search(label_of(e)) for e in self.states[s]['elements']): continue  # an ad overlay is not the app's design
                png = self._png(self.states[s]['screenshot'])
                d = disp
                if not d and png and (size := design.decodable(png)):  # older audits did not record density: measure in pixels
                    d, unit = {'width_px': size[0], 'height_px': size[1], 'density_dpi': 160}, 'px'
                if d: variants.append((s, design.components(self.states[s]['elements'], d), png, d))
            for s, comps in design.distinct([(v[0], v[1]) for v in variants]):
                _, _, png, d = next(v for v in variants if v[0] == s)
                tone = design.tone(png) if png else None; lay = design.layout(comps, d)  # tone None: screenshot unreadable
                did = self._add('D', s, {'screen': sc, 'state': s, 'screenshot': self.states[s]['screenshot'], 'display': d, 'unit': unit, 'tone': tone, 'layout': lay, 'components': comps})
                A.append(f'### {sid[sc]} · {sc} — {did} (state {s})')
                if (sh := self.states[s]['screenshot']):  # the wireframe's own picture, beside this file (tools.device_audit exports both)
                    n = int(did[1:]); A.append(f'- screenshot: screens/{sh[:12]}.png; number {n} on screens/SHEET-{(n - 1) // SHEET_SIZE + 1}.png [observed: {did}]')
                if tone: A.append(f'- canvas {lay["width_dp"]}×{lay["height_dp"]} {unit}; {tone["mode"]} theme; colour families by share of pixels: ' + ', '.join(f'{f} {p} %' for f, p in tone['families']) + f' [observed: {did}]')
                if lay['side_margin_dp'] is not None: A.append(f'- side margin {lay["side_margin_dp"]} {unit}' + (f'; vertical gaps between blocks {", ".join(map(str, lay["gaps_dp"]))} {unit}' if lay['gaps_dp'] else '') + f' [observed: {did}]')
                i = 0
                while i < len(comps):  # same kind and size in a run: one grid/row line
                    c = comps[i]; j = i + 1
                    while j < len(comps) and comps[j]['kind'] == c['kind'] and all(abs(a - b) <= 2 for a, b in zip(comps[j]['box_dp'][2:], c['box_dp'][2:])): j += 1  # rounding
                    x, y, w, h = c['box_dp']
                    labels = [lab for g in comps[i:j] for lab in g['labels'][:1 if j - i > 1 else 6] if lab]
                    said = ', '.join(t if t in ('(icon)', '(icon only)') else q(t[:80]) for t in labels[:8])  # placeholders are the generator's words, not device text + (f' and {len(labels) - 8} more labels' if len(labels) > 8 else '')
                    if j - i > 1:
                        cols = len({g['box_dp'][0] for g in comps[i:j]})
                        A.append(f'- {"grid" if cols > 1 and cols < j - i else "row" if cols > 1 else "column"} of {j - i} {c["kind"]}s, {w}×{h} {unit} each, {cols} per row, from y {y} {unit}' + (f': {said}' if said else '') + f' [inferred: {did}]')
                    else:
                        extra = f', {c["items"]} items' if c.get('items') else f', {c["actions"]} action(s)' if c.get('actions') else ''
                        A.append(f'- {c["kind"]} {w}×{h} {unit} at x {x}, y {y} {unit}{extra}' + (f' (id {c["id"]})' if c['id'] else '') + (f': {said}' if said else '') + f' [inferred: {did}]')
                    i = j

    def _png(self, sha):
        if not sha or not self.artifacts: return None
        f = self.artifacts/sha[:2]/sha
        return f.read_bytes() if f.is_file() else None

    def _own(self, s): return s in self.states and self.states[s]['screen'] and self.in_app(s) and any(e['rid'].startswith(self.package) or not e['rid'] for e in self.states[s]['elements'])

    def _journeys(self, start, sid):
        """For each screen: the actual step sequence that first reached it, from the last time the app was in its launch
        state, with cycles cut. Every step is an observed transition, so data preconditions (a created item) stay in it."""
        root = self.states[start]['screen'] if start else None
        for i, (n, a, ev, b, mode, eff) in enumerate(self.steps):
            sc = self.states.get(b, {}).get('screen')
            if not self._own(b) or sc == root or any(sc == x for x in self.reached): continue
            self.reached.add(sc)
            j = max((k for k in range(i+1) if self.steps[k][1] == start), default=None)
            if j is None: continue
            chain = [(x[1], x[2], x[3]) for x in self.steps[j:i+1] if x[4] in ('explore', 'navigate')]
            cut = []
            for st in chain:  # drop a loop back to a state already on the path, unless it typed data (it changes what later screens show)
                k = next((m for m, c in enumerate(cut) if c[0] == st[0]), None)
                if k is not None and not any(c[1].startswith('type:') for c in cut[k:]): cut = cut[:k]
                cut.append(st)
            # a path through a window outside the app (an ad, another app) is not an observed in-app journey: not listed
            if not cut or any(x not in self.states or y not in self.states for x, _, y in cut): continue  # reached only by a relaunch or the first-launch probe
            ids = [self._add('E', (self.states[x]['screen'], e2, self.states[y]['screen']), {'from': self.states[x]['screen'], 'event': e2, 'to': self.states[y]['screen']}) for x, e2, y in cut]
            path = ' → '.join(f'{self.label(e2)} ({self.states[y]["screen"]})' for _, e2, y in cut)
            self.lines['User journeys'].append(f'- Reach {sc} from {root}: {path} [observed: {", ".join(dict.fromkeys(ids))}]')

    def _onboarding(self, sid):
        """First-launch intro from the operator's first-launch probe (audit.Explorer.first_launch); without it, unknown."""
        O, fl = self.lines['Onboarding'], self.stats.get('first_launch')
        if not fl:
            bid = self._add('B', 'first_launch', {'reason': 'the audit kept the app data (no --audit-first-launch), so a first-launch intro was not shown'})
            O.append(f'- First launch was not audited: the app kept its data, so an intro shown only on first launch was not observed [inaccessible: {bid}]'); return
        scr = lambda s: self.states[s]['screen'] if s in self.states else 'another app'
        eid = lambda a, ev, b: self._add('E', (scr(a), ev, scr(b)), {'from': scr(a), 'event': ev, 'to': scr(b)})
        fs = scr(fl['fresh'])
        O.append(f'- With the app data cleared, a cold launch opened {fs} [{sid[fs]}] [observed: {sid[fs]}]' if fs in sid else
                 f'- With the app data cleared, a cold launch opened {fs} [observed: {eid("app restart", "launch:fresh", fl["fresh"])}]')
        for i, (a, ev, b, shown, control) in enumerate(fl['walk'], 1):  # texts as the probe saw each page (pages may share one state)
            what = f' showing {", ".join(q(x) for x in shown if x != control)}' if any(x != control for x in shown) else ''
            O.append(f'- Intro step {i}: {scr(a)}{what}; tap {q(control)} → {scr(b)} [observed: {eid(a, ev, b)}]')
        rel = eid(fl['walk'][-1][2] if fl['walk'] else fl['fresh'], 'launch:relaunch', fl['relaunch'])
        n = len(fl['walk'])
        O.append({'once': f'- Shown once: after the intro reached {scr(fl["relaunch"])}, a force-stop and relaunch with the data kept opened {scr(fl["relaunch"])} directly, not the intro [observed: {rel}]',
                  'no_intro': f'- No first-launch screen: with the data cleared and after a relaunch with the data kept, the app opened {scr(fl["relaunch"])} both times [observed: {rel}]',
                  'repeats': f'- After {n} forward tap{"s" * (n != 1)}, a force-stop and relaunch with the data kept opened {scr(fl["fresh"])} again, the first-launch screen [observed: {rel}]',
                  'unresolved': f'- After {n} forward tap{"s" * (n != 1)}, a relaunch with the data kept opened {scr(fl["relaunch"])}, which the intro walk did not reach [observed: {rel}]'}[fl['result']])
        if fl['result'] in ('repeats', 'unresolved'):
            bid = self._add('B', 'intro_end', {'reason': f'no forward control was found after {n} steps or the walk ended elsewhere; whether the intro shows once is unknown'})
            self.lines['Unresolved behavior'].append(f'- Whether the first-launch intro is shown only once is not established by the audit [inaccessible: {bid}]')
        back = eid(fl['relaunch'], 'key:back', fl['back_to'] or 'another app')
        to = 'leaves the app' if not fl['back_to'] else f'opens {scr(fl["back_to"])}' + (', an intro page' if fl['back_to'] in fl['intro'] else '')
        O.append(f'- press Back on {scr(fl["relaunch"])} after the relaunch → {to} [observed: {back}]')

    def _rules(self, sid):
        """State-dependent controls seen in same-screen effects: enabling after typing, showing/hiding on a toggle."""
        rules = {}
        for n, a, ev, b, mode, eff in self.steps:
            if not self._own(a) or self.states.get(a, {}).get('screen') != self.states.get(b, {}).get('screen'): continue
            eid = self._add('E', (self.states[a]['screen'], ev, self.states[b]['screen']), {'from': self.states[a]['screen'], 'event': ev, 'to': self.states[b]['screen']})
            src = self.label(ev).split(' ', 2)[-1] if ' ' in self.label(ev) else ev
            if ev.startswith('type:') and eff.get('enabled') and not eff.get('input_rejected'):
                rules.setdefault(('enable', tuple(eff['enabled']), src, 'is not empty'), set()).add(eid)
            for on, flip in (('checked', 'on'), ('unchecked', 'off')):
                for t in eff.get(on, ()):  # error texts are exceptional states, not controls a rule shows
                    shown, hidden = (tuple(sorted(x for x in eff.get(k, ()) if not TAGLESS_ERR.search(x))) for k in ('appeared', 'disappeared'))
                    if shown: rules.setdefault(('show', shown, q(t), f'is {flip}'), set()).add(eid)
                    if hidden: rules.setdefault(('hide', hidden, q(t), f'is {flip}'), set()).add(eid)
        merged, both = {}, set()
        for (act, tgt, src, cond), ids in rules.items():
            flip = {'is off': 'is on', 'is on': 'is off'}.get(cond)
            if act == 'hide' and ('show', tgt, src, flip) in rules:  # seen in both directions: the control depends on the toggle
                merged.setdefault(('show', tgt, src, flip), set()).update(ids); both.add(('show', tgt, src, flip)); continue
            merged.setdefault((act, tgt, src, cond), set()).update(ids)
        for key, ids in merged.items():
            act, tgt, src, cond = key
            # a rule seen in both directions is observed; one direction (or one typed value) generalizes, so it is inferred
            standing, only = ('observed', 'only ') if key in both else ('inferred', '')
            self.lines['Business rules'].append(f'- {act} {", ".join(map(q, tgt))} {only}when {src} {cond} [{standing}: {", ".join(sorted(ids))}]')
        self._validation()
        if not self.lines['Business rules']: self.lines['Business rules'].append('- none: no control was shown, hidden, enabled or disabled by data or a toggle in the explored states [observed: ' + ', '.join(list(sid.values())[:3]) + ']')

    def _lifecycle(self, sid):
        """Typed test values traced across screens: shown on another screen (created), still shown after an app restart
        (persisted), and gone from a screen that showed them after an executed destructive action (removed)."""
        for v, field in self.entered.items():
            typed_on = next((self.states[a]['screen'] for n, a, ev, b, m, eff in self.steps if eff.get('value') == v and a in self.states), None)
            if typed_on not in sid: continue
            shown, moves, destroy = {}, {}, None
            for n, a, ev, b, mode, eff in self.steps:
                if b not in self.states: continue
                if 'values_seen' not in eff: continue  # an observation that did not record visible values proves nothing
                sc, here, origin = self.states[b]['screen'], v in eff['values_seen'], self.states[a]['screen'] if a in self.states else None
                if mode == 'explore' and DENY.search(self.label(ev)): destroy = (origin, ev, n)
                eid = lambda: self._add('E', (origin or 'app restart', ev, sc), {'from': origin or 'app restart', 'event': ev, 'to': sc})
                if here and mode == 'restart':
                    key = 'persisted across an app restart'
                    if key not in moves: moves[key] = f'- Value typed into {q(field)}: shown on {sc} → {key} when the app is force-stopped and relaunched [observed: {eid()}]'
                elif here and sc != typed_on and sc not in shown:
                    shown[sc] = n; key = f'shown on {sc}'
                    if key not in moves: moves[key] = f'- Value typed into {q(field)}: typed on {typed_on} → shown on {sc} when the user does {self.label(ev)} on {origin} [observed: {eid()}]'
                elif not here and sc in shown and destroy and destroy[2] > shown[sc] and mode != 'restart':
                    shown.pop(sc); key = f'removed from {sc}'
                    if key not in moves: moves[key] = f'- Value typed into {q(field)}: shown on {sc} → removed from {sc} when the user does {self.label(destroy[1])} on {destroy[0]} [observed: {self._add("E", (destroy[0], destroy[1], sc), {"from": destroy[0], "event": destroy[1], "to": sc})}]'
            if moves:
                self.lines['Data lifecycle'].append(f'- Value typed into {q(field)} statuses: typed on {typed_on}, {", ".join(moves)} [observed: {sid[typed_on]}]')
                self.lines['Data lifecycle'] += moves.values()
        self._settings(sid)
        if not self.lines['Data lifecycle']:
            self.lines['Data lifecycle'].append(f'- Typed values statuses: none observed outside the screen they were typed on [observed: {", ".join(list(sid.values())[:2])}]')

    def _eid(self, a, ev, b):
        sa, sb = self.states[a]['screen'], self.states[b]['screen']
        return self._add('E', (sa, ev, sb), {'from': sa, 'event': ev, 'to': sb})

    def _settings(self, sid):
        """Toggles the audit set, then saw again after leaving their screen: kept (persisted) or back to the other value
        (reset). Whether it was seen again after an app restart is stated. A toggle never seen again gets no claim."""
        def flag(s, k): return next(('checked' in e['flags'] for e in self.states[s]['elements'] if element_key(e) == k), None)
        toggles = {element_key(e): self.names.get(element_key(e)) for st in self.states.values() for e in st['elements']
                   if e['cls'] in TOGGLES or 'checked' in e['flags']}
        # A screen reached by going back is the same open instance (its state never left); only a fresh opening counts.
        # Stack of screens: arriving at the screen below the top is a return (pop); anything else opens a screen (push).
        last, closed, restart, seen, initial, stack = {}, set(), set(), {}, {}, []
        for n, a, ev, b, mode, eff in self.steps:
            if mode in ('restart', 'recover'): restart |= set(last); closed |= set(last); stack = [self.states[b]['screen']] if b in self.states else []; continue
            if a not in self.states or b not in self.states or not self._own(a) or not self._own(b): continue
            sa, sb = self.states[a]['screen'], self.states[b]['screen']
            if not stack: stack = [sa]
            back = sa != sb and len(stack) >= 2 and stack[-2] == sb
            if sa != sb: stack.pop() if back else stack.append(sb)
            for k in toggles:
                fa, fb = flag(a, k), flag(b, k)
                if fa is not None: initial.setdefault(k, fa)
                if sa == sb and fa is not None and fb is not None and fa != fb: last[k] = fb; closed.discard(k); restart.discard(k)
                elif back and fa is not None and k in last: closed.add(k)      # its screen was closed
                elif sa != sb and not back and fb is not None and k in closed:  # and opened again
                    # kept only proves persistence when the kept value is not the one the screen started with
                    if fb != last[k] or last[k] != initial.get(k): seen.setdefault(k, []).append((fb == last[k], k in restart, last[k], self._eid(a, ev, b), sb))
                    closed.discard(k); restart.discard(k)
        word = lambda v: 'on' if v else 'off'
        for k, obs in seen.items():
            name, sc = toggles[k], obs[0][4]
            if not name: continue
            kept, reset = [o for o in obs if o[0]], [o for o in obs if not o[0]]
            self.lines['Data lifecycle'].append(f'- Setting {q(name)} statuses: off, on [observed: {sid[sc]}]')
            for group, verb in ((kept, 'persisted'), (reset, 'reset')):
                if not group: continue
                after = ' after the app was force-stopped and relaunched' if any(o[1] for o in group) else ' after leaving it'
                v = group[0][2]
                out = f'persisted (still {word(v)})' if verb == 'persisted' else f'reset to {word(not v)}'
                self.lines['Data lifecycle'].append(f'- Setting {q(name)}: set {word(v)} → {out} when {sc} is reopened{after} [observed: {", ".join(sorted({o[3] for o in group}))}]')
            if kept and reset:
                bid = self._add('B', (sc, k, 'setting'), {'screen': sc, 'setting': name, 'reason': 'kept on some reopenings and reset on others'})
                self.lines['Unresolved behavior'].append(f'- Setting {q(name)} was kept on some reopenings of {sc} and reset on others; the rule is unknown [inaccessible: {bid}]')

    def _validation(self):
        """A submit rejected with an error, then accepted after a field changed: the field must satisfy what the error asks."""
        typed, rejected = {}, {}
        for n, a, ev, b, mode, eff in self.steps:
            if a not in self.states or b not in self.states or not self._own(a): continue
            sc = self.states[a]['screen']
            if ev.startswith('type:') and 'value' in eff: typed[sc, ev] = eff['value']; continue
            if not ev.startswith('tap:') or self.states[b]['screen'] != sc: continue
            now = {f: v for (s, f), v in typed.items() if s == sc}
            if eff.get('errors'): rejected[sc, ev] = (eff['errors'][0], dict(now), self._eid(a, ev, b))
            elif (sc, ev) in rejected:  # the same submit on the same screen, now without an error
                err, before, rej = rejected.pop((sc, ev))
                for f, v in now.items():
                    if before.get(f) not in (None, v):
                        fk = f.partition(':')[2]
                        self.lines['Business rules'].append(f'- require {q(self.names.get(fk, fk))} to satisfy {q(err)} ({q(v)} accepted, {q(before[f])} rejected) when the user does '
                                                            f'{self.label(ev)} [observed: {", ".join(dict.fromkeys((rej, self._eid(a, ev, b))))}]')

    def _unresolved(self, sid):
        U, done = self.lines['Unresolved behavior'], set()
        add = lambda bid, line: (bid not in done) and (done.add(bid) or U.append(line))
        for s, ev, status, d in self.events:
            if not self._own(s): continue
            sc = self.states[s]['screen']
            if status == 'blocked':
                bid = self._add('B', (sc, ev), {'screen': sc, 'event': ev, 'reason': d.get('reason')})
                add(bid, f'- {self.label(ev)} on {sc} was not exercised: {d.get("reason")}. Its outcome is unknown [inaccessible: {bid}]')
            elif d.get('needs_model'):
                bid = self._add('B', (sc, ev, 'model'), {'screen': sc, 'event': ev, 'question': d['needs_model']})
                add(bid, f'- {self.label(ev)} on {sc}: the accepted input is unknown; the typed test value was rejected. Needs model or operator input [inaccessible: {bid}]')
            elif status == 'unreachable':
                bid = self._add('B', (sc, ev, 'unreachable'), {'screen': sc, 'event': ev, 'reason': 'state not reachable again after earlier actions changed app data'})
                add(bid, f'- {self.label(ev)} on this variant of {sc} was not reachable again after earlier audit actions changed the app\'s data [inaccessible: {bid}]')
            elif status == 'untested':
                why = self.stats.get('blocked_by') or 'audit budget ended'
                bid = self._add('B', (sc, ev, 'budget'), {'screen': sc, 'event': ev, 'reason': why})
                add(bid, f'- {self.label(ev)} on {sc} was not reached ' + (f'because the audit stopped: {why}' if self.stats.get('blocked_by') else 'before the audit budget ended') + f' [inaccessible: {bid}]')
            elif d.get('needs'):
                bid = self._add('B', (sc, ev, 'visual'), {'screen': sc, 'event': ev, 'reason': d['needs']})
                add(bid, f'- {self.label(ev)} on {sc}: {d["needs"]} [inaccessible: {bid}]')
        if self.stats.get('blocked_by'):
            bid = self._add('B', 'blocked', {'reason': self.stats['blocked_by']})
            U.append(f'- The audit stopped early: {self.stats["blocked_by"]}. Screens and behaviour beyond the explored states are unknown [inaccessible: {bid}]')
        bid = self._add('B', 'backend', {'reason': 'server-side behaviour is not observable from the device UI'})
        U.append(f'- Storage location, accounts and any server-side behaviour are not observable from the device UI and are not specified [inaccessible: {bid}]')

    # ── rendering ──
    def markdown(self, sections=SECTIONS, title='PRD'):
        out = [f'# {title} — {self.name}', '', 'Standing of each requirement: observed = seen on the device; inferred = derived from observations; '
               'advertised = public web text (not verified); proposed = a recorded design decision; inaccessible = not exercised.', '']
        for s in sections: out += [f'## {s}', *self.lines[s], '']
        return '\n'.join(out)

    def evidence_md(self):
        out = [f'# Evidence — audit {self.id}', '']
        for i, r in self.evidence.items():
            body = {k: v for k, v in r.items() if k != '_key'}
            out.append(f'{"##" if i[0] == "S" else "-"} {i} · {json.dumps(body, ensure_ascii=False)}')
        return '\n'.join(out) + '\n'

    def corpus(self):
        """Every text the device showed or the audit typed, for quote checks."""
        t = [e.get(k) for st in self.states.values() for e in st['elements'] for k in ('text', 'label', 'hint') if e.get(k)]
        t += [st['screen'] for st in self.states.values()] + list(self.stats.get('entered', {})) + [x for w in self.stats.get('first_launch', {}).get('walk', []) for x in w[3] + [w[4]]] + [eff['value'] for *_, eff in self.steps if 'value' in eff] + [r.get('title') or '' for r in self.research]
        return norm(' \u0001 '.join(map(str, t))).replace('"', "'").lower()  # q() writes inner double quotes as single

    def structured(self):
        return {'app': {'name': self.name, 'package': self.package, 'audit': self.id, 'mode': 'independent_redesign'},
                'sections': self.lines, 'evidence': {i: {k: v for k, v in r.items() if k != '_key'} for i, r in self.evidence.items()}}

TOGGLES = ('Switch', 'SwitchCompat', 'SwitchMaterial', 'MaterialSwitch', 'CheckBox', 'MaterialCheckBox', 'ToggleButton', 'RadioButton', 'CompoundButton')
TAGLESS_ERR = re.compile(r'\b(must|invalid|required|error)\b', re.I)

def check(prd_md, evidence_md, corpus, redesign=True):
    """Problems with a PRD (empty list: valid). Ported from App Factory source-app.mjs check(), adapted as the module docstring says."""
    bad = []
    parts = [(p.split('\n', 1)[0].strip(), p.split('\n', 1)[1] if '\n' in p else '') for p in re.split(r'^## +', prd_md, flags=re.M)[1:]]
    names = [n for n, _ in parts]
    for s in SECTIONS:
        if s not in names: bad.append(f'section "## {s}" missing')
        elif not dict(parts)[s].strip(): bad.append(f'section "{s}" is empty')
    ids = set(ID_LINE.findall(evidence_md))
    for name, body in parts:
        lines = body.split('\n')
        for i, line in enumerate(lines):
            at = f'{name}: "{line.strip()[:80]}"'
            own = re.sub(r'"[^"]*"', '""', line)  # wording rules judge the PRD's own words, not quoted device text (which may say "..." or "sync")
            if name != 'Sources' and VAGUE.search(own): bad.append(f'{at} — vague ({VAGUE.search(own).group(0)}): state exactly what is built')
            if redesign and name != 'Sources' and SOURCE_LOOK.search(own): bad.append(f'{at} — independent redesign: do not require the reference app\'s colours, icons or assets')
            if name in NO_TAG or not re.match(r'^\s*([-*]|\d+\.)\s+\S', line): continue
            tags = TAG.findall(line)
            if not tags: bad.append(f'{at} — no standing tag ([observed|inferred|advertised|proposed|inaccessible: <ids>])'); continue
            kinds = {k for k, _ in tags}
            if BACKEND.search(own) and not kinds & {'advertised', 'inaccessible'}: bad.append(f'{at} — backend behaviour stated without advertised evidence: move it to Unresolved behavior')
            for k, ref in tags:
                cited = ID.findall(ref)
                if not cited: bad.append(f'{at} — [{k}: …] cites no evidence id')
                for c in cited:
                    if c not in ids: bad.append(f'{at} — cites {c}, which the evidence does not define')
                    elif k == 'proposed' and c[0] != 'P': bad.append(f'{at} — a proposed requirement cites its decision record (P..), not {c}')
                    elif k == 'advertised' and c[0] != 'F': bad.append(f'{at} — an advertised requirement cites a web source (F..), not {c}')
                    elif k == 'inaccessible' and c[0] != 'B': bad.append(f'{at} — an inaccessible item cites its record (B..), not {c}')
            if name == 'Business rules' and not RULE_LINE.search(line) and not NONE_LINE.search(line): bad.append(f'{at} — a business rule is "- <show|hide|require|make optional|lock|unlock|enable|disable|set> <target> when <condition>" or "- none: <why>"')
            if name == 'Data lifecycle' and not (STATUS_LINE.search(line) or MOVE_LINE.search(line)): bad.append(f'{at} — a lifecycle line is "- <Record> statuses: …" or "- <Record>: <A> → <B> when <trigger>"')
            if line.count('"') % 2 == 0:
                for quoted in (x for x in re.findall(r'"([^"]*)"', line) if len(x) >= 4):  # pairs in order, then short ones dropped
                    if norm(quoted).lower() not in corpus: bad.append(f'{at} — "{quoted[:60]}" was not seen on the device or typed by the audit')
    lc = dict(parts).get('Data lifecycle', '').split('\n')
    for l in (x for x in lc if STATUS_LINE.search(x)):
        rec = l.split('statuses:')[0].lstrip('-* ').strip(); n = len([x for x in TAG.sub('', l.split('statuses:')[1]).split(',') if x.strip()])
        if n > 1 and not any(MOVE_LINE.search(x) and rec in x for x in lc): bad.append(f'Data lifecycle: {rec} has {n} statuses and no "{rec}: <A> → <B> when <trigger>" line')
    for c in ids:
        if not re.search(rf'\b{c}\b', prd_md): bad.append(f'{c} (evidence) is not cited by the PRD: specify it, or list it in Unresolved behavior')
    return bad

def generate(db, audit_id, name=None, research=(), artifacts=None):
    p = Prd(db, audit_id, name, research, artifacts).build()
    md, ev = p.markdown(), p.evidence_md()
    return {'markdown': md, 'evidence': ev, 'structured': p.structured(), 'problems': check(md, ev, p.corpus()),  # validated whole: ids cited across both
            'prd1': p.markdown(PRD1, 'PRD-1 · functional'), 'prd2': p.markdown(PRD2, 'PRD-2 · design and navigation')}

# ── ADR-0017: the target PRD pair (synthesized from one or more audits), validated deterministically ──
# PRD-1 (functional authority)   ## Requirements:        - R-01 · <title> · mandatory|optional · <DECISION> [evidence: <ref:>E04, S02] or [rationale: <text>]
#                                ## Acceptance criteria: - R-01: <independently checkable criterion>
# PRD-2 (UX authority)           ## Screen inventory:     - SCR-01 · <name> · states: default, empty, error   (the first screen is the start)
#                                ## Background behaviour: - BG-01 · <what runs without a screen>
#                                ## Navigation graph:     - SCR-01 -> SCR-02 · <trigger>
#                                ## Requirement mapping:  | R-01 | SCR-01/empty, BG-01 |
# Screen and component counts are free: functional parity is required for the selected requirements, structural parity is not.
SHEET_SIZE = 24  # screen designs per contact sheet image (tools.device_audit)
DECISIONS = ('RETAIN', 'MERGE', 'ENHANCE', 'REPLACE_UX', 'PROPOSE', 'UNKNOWN', 'EXCLUDE')
REQ = re.compile(r'^\s*-\s+(R-\d{2,})\s+·\s+(.+?)\s+·\s+(mandatory|optional)\s+·\s+([A-Z_]+)\s*(.*)$')
SCREEN = re.compile(r'^\s*-\s+(SCR-\d{2,})\s+·\s+([^·]+?)(?:\s+·\s+states:\s*(.+))?\s*$')

def _sections(md):
    return {p.split('\n', 1)[0].strip(): (p.split('\n', 1)[1] if '\n' in p else '').split('\n') for p in re.split(r'^## +', md, flags=re.M)[1:]}

def ux_improvements(section, reqs, evidence_ids):
    """ADR-0019 §27: problems with PRD-2's UX improvement matrix. Each row: | UX-nn | reference evidence id | R-ids | observed problem |
    proposed change | user benefit | measurement method | acceptance condition |. Evidence must be an id the audit recorded (a
    "<ref>:" prefix may name the reference): a defect the audit never saw is not an improvement over it."""
    rows = [c for line in section for c in [[x.strip() for x in line.strip().strip('|').split('|')]] if re.fullmatch(r'UX-\d{2,}', c[0])]
    if not rows: return ['PRD-2: "## UX improvements" has no "| UX-nn | evidence | R-ids | observed problem | change | benefit | measurement | acceptance |" row (feature parity is the minimum, not the objective)']
    known = {i.split(':')[-1] for i in evidence_ids or ()}; bad = []
    for c in rows:
        if len(c) < 8 or any(not x or x == '-' for x in c[:8]): bad.append(f'{c[0]}: needs all eight fields'); continue
        uid, ev, rs, problem, change, benefit, how, accept = c[:8]
        bad += [f'{uid}: cites {e}, which no audit evidence defines' for e in (x.strip() for x in ev.split(',')) if e and evidence_ids is not None and e.split(':')[-1] not in known]
        bad += [f'{uid}: names {r}, which PRD-1 does not define' for r in re.findall(r'R-\d{2,}', rs) if r not in reqs]
        if not re.findall(r'R-\d{2,}', rs): bad.append(f'{uid}: names no PRD-1 requirement it serves')
        bad += [f'{uid}: {n} "{v[:40]}" is under 5 words' for n, v in (('observed problem', problem), ('measurement', how), ('acceptance', accept)) if len(v.split()) < 5]
    return bad

def check_pair(prd1_md, prd2_md, evidence_ids=None, mandatory_in_all=False, ux_evidence=None):
    """Problems with a target PRD-1/PRD-2 pair, plus what the operator must see (exclusions, unknowns). evidence_ids: the
    audit evidence ids that exist (with an optional '<reference>:' prefix for multi-reference synthesis); None skips that check.
    mandatory_in_all: a mandatory requirement must cite evidence from every reference (the operator's 'common to all apps')."""
    refs = sorted({i.split(':', 1)[0] for i in evidence_ids or () if ':' in i})
    bad, a, b = [], _sections(prd1_md), _sections(prd2_md)
    for name, have in (('PRD-1', a), ('PRD-2', b)):
        for s in (('Requirements', 'Acceptance criteria') if name == 'PRD-1' else ('Screen inventory', 'Navigation graph', 'Requirement mapping')):
            if not any(x.strip() for x in have.get(s, ())): bad.append(f'{name}: section "## {s}" missing or empty')
    reqs, cited = {}, set()
    for line in a.get('Requirements', ()):
        if not line.strip().startswith('-'): continue
        m = REQ.match(line)
        if not m: bad.append(f'PRD-1 Requirements: "{line.strip()[:80]}" is not "- R-nn · title · mandatory|optional · DECISION [evidence: …] or [rationale: …]"'); continue
        rid, _, need, dec, rest = m.groups()
        if rid in reqs: bad.append(f'{rid}: defined twice')
        if dec not in DECISIONS: bad.append(f'{rid}: decision {dec} is not one of {", ".join(DECISIONS)}')
        ev = re.search(r'\[evidence:\s*([^\]]+)\]', rest); why = re.search(r'\[rationale:\s*([^\]]*\S[^\]]*)\]', rest)
        if not ev and not why: bad.append(f'{rid}: {dec} cites neither evidence nor a product rationale')
        if ev: cited |= {x.strip() for x in ev.group(1).split(',')}
        if ev and evidence_ids is not None:
            for ref in (x.strip() for x in ev.group(1).split(',')):
                if ref in evidence_ids: continue
                # ADR-0017 live: prose inside the list was reported as unknown evidence, which read as invented ids
                bad.append(f'{rid}: cites {ref}, which no audit evidence defines' if re.fullmatch(r'(?:[\w-]+:)?[A-Z]\d{2,}', ref) else
                           f'{rid}: [evidence: …] holds text, not only ids ({ref[:60]!r}); list ids separated by commas and explain in [rationale: …]')
        if mandatory_in_all and need == 'mandatory' and (gap := [r for r in refs if not ev or not any(x.strip().startswith(r + ':') for x in ev.group(1).split(','))]):
            bad.append(f'{rid}: mandatory, but cites no evidence from {", ".join(gap)} (mandatory = observed in every reference app; otherwise optional)')
        if need == 'mandatory' and dec in ('UNKNOWN', 'EXCLUDE'): bad.append(f'{rid}: an {dec} requirement cannot be mandatory (verify it, or exclude it with the operator)')
        reqs[rid] = (need, dec)
    # Live: an app's reading plans (12 recorded states) were dropped from the PRD unnoticed. Every recorded screen is either
    # built from or explicitly left out; silence about it is not a decision.
    if evidence_ids is not None and reqs:
        bad += [f'{i}: a screen the audit recorded is cited by no requirement (cite it, or leave it out with an EXCLUDE requirement that cites it and gives the rationale)'
                for i in sorted(evidence_ids) if re.fullmatch(r'(?:[\w-]+:)?S\d{2,}', i) and i not in cited]
    crit = {m.group(1) for line in a.get('Acceptance criteria', ()) if (m := re.match(r'^\s*-\s+(R-\d{2,}):\s*\S', line))}
    bad += [f'{r}: mandatory without an acceptance criterion' for r, (n, _) in reqs.items() if n == 'mandatory' and r not in crit]
    screens = {}
    for line in b.get('Screen inventory', ()):
        if line.strip().startswith('-'):
            if (m := SCREEN.match(line)): screens[m.group(1)] = {s.strip() for s in (m.group(3) or 'default').split(',') if s.strip()}
            else: bad.append(f'PRD-2 Screen inventory: "{line.strip()[:80]}" is not "- SCR-nn · name · states: …"')
    bg = {m.group(1) for line in b.get('Background behaviour', ()) if (m := re.match(r'^\s*-\s+(BG-\d{2,})\s+·\s+\S', line))}
    edges = [m.groups() for line in b.get('Navigation graph', ()) if (m := re.match(r'^\s*-\s+(SCR-\d{2,})\s+->\s+(SCR-\d{2,})', line))]
    bad += [f'navigation {x} -> {y}: {z} is not in the screen inventory' for x, y in edges for z in (x, y) if z not in screens]
    if screens:
        seen, todo = set(), [next(iter(screens))]
        while todo:
            s = todo.pop()
            if s not in seen: seen.add(s); todo += [y for x, y in edges if x == s]
        bad += [f'{s}: not reachable from the start screen {next(iter(screens))}' for s in screens if s not in seen]
    mapped = {}
    for line in b.get('Requirement mapping', ()):
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) < 2 or not re.fullmatch(r'R-\d{2,}', cells[0]): continue
        if cells[0] not in reqs: bad.append(f'mapping names {cells[0]}, which PRD-1 does not define')
        for t in filter(None, (x.strip() for x in cells[1].split(','))):
            scr, _, state = t.partition('/')
            if scr in bg and not state: mapped.setdefault(cells[0], []).append(t)
            elif scr not in screens: bad.append(f'{cells[0]} maps to {t}: no such screen or background behaviour')
            elif state and state not in screens[scr]: bad.append(f'{cells[0]} maps to {t}: {scr} has no state "{state}"')
            else: mapped.setdefault(cells[0], []).append(t)
    bad += [f'{r}: mandatory but mapped to no screen, state or background behaviour' for r, (n, _) in reqs.items() if n == 'mandatory' and r not in mapped]
    # ADR-0019 §27: a redesign of audited references states what it improves, with evidence; required once references exist
    if (ux := ux_evidence if ux_evidence is not None else evidence_ids) is not None: bad += ux_improvements(b.get('UX improvements', ()), reqs, ux)
    by = lambda d: sorted(r for r, (_, x) in reqs.items() if x == d)
    return {'problems': bad, 'valid': not bad, 'requirements': len(reqs), 'mandatory': sum(n == 'mandatory' for n, _ in reqs.values()),
            'screens': len(screens), 'states': sum(map(len, screens.values())), 'background': len(bg),
            'operator_review': {'excluded': by('EXCLUDE'), 'unknown': by('UNKNOWN'), 'proposed': by('PROPOSE')},
            'note': 'structural validity only: it does not prove the requirements cover the product'}

if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='Validate a target PRD-1/PRD-2 pair (ADR-0017)')
    ap.add_argument('--mandatory-in-all', action='store_true', help='every mandatory requirement cites evidence from every REF')
    ap.add_argument('prd1'); ap.add_argument('prd2'); ap.add_argument('--evidence', action='append', default=[], metavar='[REF=]EVIDENCE.md', help='audit evidence file; REF= prefixes its ids for multi-reference synthesis')
    x = ap.parse_args(); ids = None
    if x.evidence:
        ids = set()
        for e in x.evidence:
            ref, _, f = e.rpartition('=') if '=' in e else ('', '', e)
            ids |= {f'{ref}:{i}' if ref else i for i in ID_LINE.findall(Path(f).read_text(encoding='utf-8'))}
    r = check_pair(Path(x.prd1).read_text(encoding='utf-8'), Path(x.prd2).read_text(encoding='utf-8'), ids, x.mandatory_in_all)
    print(json.dumps(r, indent=1)); raise SystemExit(0 if r['valid'] else 1)
