"""ADR-0016 M4: design evidence for each audited screen. Components are classified from the element tree (class, flags,
bounds) and measured in dp; the visual tone is measured from the screenshot as coarse colour families with pixel shares.
The output feeds the PRD's "Screen design" section, so a builder knows each screen's structure without guessing.

Exact colours are deliberately not reported: the redesign defines its own palette (prd.SOURCE_LOOK rejects hex values).
Measurements are geometry, never style: corner radius, elevation and typeface cannot be read from the tree and are
reported as not observed. Only standard-library code is used: the agent runtime ships no imaging library."""
import colorsys, re, struct, zlib
from pathlib import Path
from collections import Counter

# ── screenshot tone ──
def png_rgb(data, step=4):
    """(width, height, [(r, g, b), ...]) sampling every `step`-th pixel of every `step`-th row. 8-bit RGB/RGBA, not interlaced."""
    if data[:8] != b'\x89PNG\r\n\x1a\n': raise ValueError('not a PNG')
    pos, idat, w = 8, [], None
    while pos < len(data):
        n, kind = struct.unpack('>I4s', data[pos:pos+8]); body = data[pos+8:pos+8+n]; pos += 12 + n
        if kind == b'IHDR':
            w, h, depth, ctype, _, _, inter = struct.unpack('>IIBBBBB', body)
            if depth != 8 or ctype not in (2, 6) or inter: raise ValueError('unsupported PNG format')
            bpp = 3 if ctype == 2 else 4
        elif kind == b'IDAT': idat.append(body)
        elif kind == b'IEND': break
    if w is None: raise ValueError('PNG has no header')
    raw, stride, out, prev = zlib.decompress(b''.join(idat)), w * bpp, [], bytearray(w * bpp)
    for y in range(h):
        f, line = raw[y*(stride+1)], bytearray(raw[y*(stride+1)+1:(y+1)*(stride+1)])
        if f == 1:
            for i in range(bpp, stride): line[i] = (line[i] + line[i-bpp]) & 255
        elif f == 2: line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif f == 3:
            for i in range(stride): line[i] = (line[i] + ((line[i-bpp] if i >= bpp else 0) + prev[i]) // 2) & 255
        elif f == 4:
            for i in range(stride):
                a, b, c = (line[i-bpp] if i >= bpp else 0), prev[i], (prev[i-bpp] if i >= bpp else 0)
                p = a + b - c; pa, pb, pc = abs(p-a), abs(p-b), abs(p-c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        if y % step == 0: out += [tuple(line[x:x+3]) for x in range(0, stride, bpp*step)]
        prev = line
    return w, h, out

HUES = [(15, 'red'), (40, 'orange'), (65, 'yellow'), (90, 'lime'), (150, 'green'), (180, 'teal'), (200, 'cyan'), (225, 'sky blue'),
        (255, 'blue'), (275, 'indigo'), (300, 'purple'), (335, 'pink'), (360, 'red')]

def family(rgb):
    """Coarse colour words: lightness, saturation and hue family (no exact value)."""
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    light = 'very dark' if l < 0.15 else 'dark' if l < 0.35 else 'mid' if l < 0.65 else 'light' if l < 0.88 else 'very light'
    if s < 0.15 or l < 0.06 or l > 0.97: return f'{light} neutral'
    hue = next(n for limit, n in HUES if h * 360 < limit)
    return f'{light} {"muted " if s < 0.45 else "vivid " if s > 0.75 else ""}{hue}'

def decodable(png):
    try: return png_rgb(png, step=10**6)[:2]
    except (ValueError, struct.error, zlib.error, IndexError): return None

def tone(png):
    """{'mode': 'dark'|'light'|'mixed', 'families': [(family, percent), ...]} measured over sampled pixels; None if unreadable."""
    try: _, _, px = png_rgb(png)
    except (ValueError, struct.error, zlib.error, IndexError): return None
    if not px: return None
    fam = Counter(family(p) for p in px); n = len(px)
    dark = sum(v for k, v in fam.items() if k.startswith(('very dark', 'dark'))) / n
    return {'mode': 'dark' if dark > 0.55 else 'light' if dark < 0.25 else 'mixed',
            'families': [(k, round(100 * v / n)) for k, v in fam.most_common(6) if 100 * v / n >= 2]}

# ── components ──
TOGGLE = re.compile(r'Switch|CheckBox|ToggleButton|RadioButton|CompoundButton')
def label(e): return e.get('text') or e.get('label') or e.get('hint') or ''

def components(elements, display):
    """Classified components of one screen state, top to bottom: {'kind', 'labels', 'box_dp': [x, y, w, h], 'id'}."""
    W, H, k = display['width_px'], display['height_px'], 160 / display['density_dpi']
    dp = lambda v: round(v * k)
    els = [e for e in elements if not e['rid'].startswith('com.android.systemui') and e['bounds'][2] > e['bounds'][0] and e['bounds'][3] > e['bounds'][1]]
    inside = lambda c, o: c is not o and c['bounds'][0] >= o['bounds'][0] and c['bounds'][1] >= o['bounds'][1] and c['bounds'][2] <= o['bounds'][2] and c['bounds'][3] <= o['bounds'][3]
    area = lambda e: (e['bounds'][2] - e['bounds'][0]) * (e['bounds'][3] - e['bounds'][1])
    used, out = set(), []
    def add(kind, e, labels, box=None):
        l, t, r, b = box or e['bounds']
        out.append({'kind': kind, 'labels': [x for x in labels if x][:6], 'box_dp': [dp(l), dp(t), dp(r - l), dp(b - t)], 'id': e['rid'].split(':id/')[-1] if e and e['rid'] else ''})
    def texts_in(o): return [label(c) for c in els if inside(c, o) and label(c)]
    clickable = [e for e in els if 'clickable' in e['flags'] and area(e) < 0.9 * W * H]
    # bottom navigation: three or more tappable targets on one line in the bottom eighth, spread across the width
    bottom = [e for e in clickable if (e['bounds'][1] + e['bounds'][3]) / 2 > H * 0.85 and dp(e['bounds'][3] - e['bounds'][1]) < 110
              and e['bounds'][2] - e['bounds'][0] < 0.4 * W and len(label(e)) <= 30]
    if bottom: base = max(e['bounds'][3] for e in bottom); bottom = [e for e in bottom if base - e['bounds'][3] <= 24 / k]  # one bar: shared bottom edge
    if len({round((e['bounds'][0] + e['bounds'][2]) / 2 / (W / 10)) for e in bottom}) >= 3 and max(e['bounds'][2] for e in bottom) - min(e['bounds'][0] for e in bottom) > 0.6 * W:
        bottom.sort(key=lambda e: e['bounds'][0])
        add('bottom navigation bar' if len(bottom) >= 4 else 'bottom action bar', None, [label(e) or ' / '.join(texts_in(e)) or '(icon only)' for e in bottom],
            [0, min(e['bounds'][1] for e in bottom), W, max(e['bounds'][3] for e in bottom)])
        out[-1]['items'] = len(bottom); used |= {id(e) for e in bottom} | {id(c) for e in bottom for c in els if inside(c, e)}
    # top app bar: a back/close or menu control and a title within the top 10 %
    top = [e for e in els if e['bounds'][3] <= H * 0.12 and id(e) not in used and (label(e) or 'clickable' in e['flags']) and len(label(e)) <= 40]
    if any('clickable' in e['flags'] and dp(e['bounds'][2] - e['bounds'][0]) <= 72 for e in top) and any(label(e) for e in top):
        title = next((label(e) for e in top if label(e) and 'clickable' not in e['flags']), next(label(e) for e in top if label(e)))
        acts = [label(e) or '(icon)' for e in top if 'clickable' in e['flags'] and label(e) != title]
        add('top app bar', None, [title] + acts, [0, min(e['bounds'][1] for e in top), W, max(e['bounds'][3] for e in top)])
        out[-1]['actions'] = len(acts); used |= {id(e) for e in top}
    for e in sorted(els, key=lambda e: (e['bounds'][1], e['bounds'][0])):
        if id(e) in used or any(o.get('_container') and inside(e, o) for o in els): continue  # parts of a tappable container
        w, h = dp(e['bounds'][2] - e['bounds'][0]), dp(e['bounds'][3] - e['bounds'][1])
        cls, own = e['cls'], label(e)
        if 'scroll' in e['flags']: kind = 'scrolling region'; labels = []
        elif cls.endswith('EditText'): kind, labels = 'text field', [e.get('hint') or e.get('label') or '']
        elif TOGGLE.search(cls): kind, labels = 'toggle', [own]
        elif 'SeekBar' in cls: kind, labels = 'slider', [own]
        elif 'ProgressBar' in cls: kind, labels = 'progress indicator', [own]
        elif 'clickable' in e['flags']:
            inner = texts_in(e)
            if area(e) > 0.4 * W * H:  # a full-screen touch layer: its children are the real structure
                kind, labels = 'tappable overlay region', [own]; add(kind, e, labels); continue
            if own and h <= 64 and len(own) <= 30: kind = 'full-width button' if w >= 0.8 * dp(W) else 'chip / small button' if h <= 40 and w < 0.45 * dp(W) else 'button'
            elif inner and h > 72: kind = 'tappable card'
            elif inner: kind = 'tappable list row' if w >= 0.6 * dp(W) else 'tappable tile'
            elif own: kind = 'tappable text block'
            else: kind = 'icon button' if w <= 72 and h <= 72 else 'tappable image area'
            labels = [own] + inner; e['_container'] = True
        elif cls.endswith('ImageView') and w >= 0.3 * dp(W) and h >= 80: kind, labels = 'image / illustration', []
        elif own: kind, labels = 'headline text' if h >= 30 and len(own) <= 40 else 'text', [own]
        else: continue
        add(kind, e, labels)
    for e in els: e.pop('_container', None)
    seen, uniq = set(), []
    for c in sorted(out, key=lambda c: (c['box_dp'][1], c['box_dp'][0])):
        if (c['kind'], tuple(c['box_dp'])) not in seen: seen.add((c['kind'], tuple(c['box_dp']))); uniq.append(c)
    return uniq

def layout(comps, display):
    """Measured geometry: side margin and vertical gaps between consecutive full-width-ish components (dp)."""
    W = round(display['width_px'] * 160 / display['density_dpi'])
    body = [c for c in comps if c['kind'] not in ('bottom navigation bar', 'top app bar', 'scrolling region') and c['box_dp'][2] >= 0.6 * W]
    margins = Counter(c['box_dp'][0] for c in body)
    gaps = [b['box_dp'][1] - (a['box_dp'][1] + a['box_dp'][3]) for a, b in zip(body, body[1:]) if b['box_dp'][1] >= a['box_dp'][1] + a['box_dp'][3]]
    return {'width_dp': W, 'height_dp': round(display['height_px'] * 160 / display['density_dpi']),
            'side_margin_dp': margins.most_common(1)[0][0] if margins else None, 'gaps_dp': sorted(set(gaps))[:6]}

def signature(comps): return {(c['kind'], c['labels'][0] if c['labels'] else '') for c in comps if c['kind'] not in ('scrolling region', 'text')}

def distinct(variants, limit=6):
    """[(state, comps)] keeping states whose component signatures differ (Jaccard < 0.5) from every state kept before."""
    kept = []
    for state, comps in sorted(variants, key=lambda v: -len(v[1])):
        sig = signature(comps)
        if all(len(sig & signature(c)) / max(1, len(sig | signature(c))) < 0.5 for _, c in kept): kept.append((state, comps))
        if len(kept) == limit: break
    return kept

# ── design-contract gate (pipeline stages 3-6: screen states, direction, tokens, implementation) ──
# Every check recomputes or cross-references; nothing the model wrote about its own design is trusted. Result shape is the
# tests/live_cli.py `accept` contract, so failures go back to the model as a repair request (refine on failure).
REQUIRED_TOKENS = ('bg', 'surface', 'surface-alt', 'ink', 'ink-muted', 'brand', 'on-brand', 'accent', 'success', 'danger', 'outline')
TEXT_PAIRS = [(t, b) for t in ('ink', 'ink-muted') for b in ('bg', 'surface', 'surface-alt')] + [('on-brand', 'brand')]  # WCAG 1.4.3: 4.5:1
UI_PAIRS = [(t, 'surface') for t in ('brand', 'accent', 'success', 'danger')]  # WCAG 1.4.11: 3:1; outline too when used for icons/borders
HEX = re.compile(r'#[0-9A-Fa-f]{6}\b')

def contrast(a, b):
    """WCAG 2.x contrast ratio of two #RRGGBB colours."""
    def lum(h):
        c = [int(h[i:i+2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)

def section(md, n):
    """Body of the `## n.` section of DESIGN.md ('' when absent)."""
    m = re.search(rf'^## {n}\..*?$(.*?)(?=^## |\Z)', md, re.M | re.S); return m.group(1) if m else ''

def tokens(md):
    """{token: {'light': hex, 'dark': hex, 'row': text}} from the §2 table: the first two hex values of a row are light, dark."""
    out = {}
    for row in section(md, 2).splitlines():
        cells = [c.strip().strip('`') for c in row.strip().strip('|').split('|')]
        hexes = HEX.findall(row)
        if row.lstrip().startswith('|') and len(hexes) >= 2: out[cells[0].replace('_', '-')] = {'light': hexes[0].upper(), 'dark': hexes[1].upper(), 'row': row}
    return out

def contract(design_md, task_md, prd_md, res_dir=None, src_dir=None):
    """{'criteria': {id: {'ok', 'error'?}}, 'all_passed', 'not_checked', 'classification'} for DESIGN.md and, when given, the code."""
    r, nc, tok = {}, {}, tokens(design_md)
    def check(cid, problems): r[cid] = {'ok': not problems, **({'error': 'AssertionError: ' + '; '.join(problems)} if problems else {})}
    # G1 every required token has a light and a dark value
    check('G1-tokens', [f'token {t} has no light and dark hex in DESIGN.md §2' for t in REQUIRED_TOKENS if t not in tok])
    # G2 every contrast figure the document states is recomputed: a figure matching no plausible pair is invented
    bad = []
    for t, v in tok.items():
        claims = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?):1', v['row'])]
        on = re.search(r'\bon ([a-z][\w-]*)', v['row']); against = [on.group(1)] if on and on.group(1) in tok else ['bg', 'surface']
        for claim, mode in zip(claims, ('light', 'dark')):
            actual = {b: contrast(v[mode], tok[b][mode]) for b in against if b in tok}
            if actual and all(abs(claim - a) > 0.15 for a in actual.values()):
                bad.append(f'{t} ({mode}) states {claim}:1, computed ' + ', '.join(f'{a:.2f}:1 on {b}' for b, a in actual.items()))
    check('G2-stated-contrast', bad)
    # G3 computed minimums for the pairs the components use, both themes
    outline_ui = 'outline' in tok and re.search(r'icon|border|stroke', HEX.sub('', tok['outline']['row']), re.I)
    pairs = [(a, b, 4.5) for a, b in TEXT_PAIRS] + [(a, b, 3.0) for a, b in UI_PAIRS + ([('outline', 'surface')] if outline_ui else [])]
    check('G3-contrast', [f'{a} on {b} ({m}) is {contrast(tok[a][m], tok[b][m]):.2f}:1, needs {need}:1' for a, b, need in pairs
                          if a in tok and b in tok for m in ('light', 'dark') if contrast(tok[a][m], tok[b][m]) < need])
    # G4 every reference screen the design cites exists in the PRD; every screen answers a D-id or states [decided]
    known = set(re.findall(r'^### S\d+ .*? — (D\d+) \(state', prd_md, re.M))
    screens = re.findall(r'^### (6\.\d+ [^\n]*)\n(.*?)(?=^### |^## |\Z)', section(design_md, 6) + '\n## ', re.M | re.S)
    check('G4-traceability', [f'DESIGN.md cites {d}, which the PRD Screen design does not have' for d in sorted(set(re.findall(r'\bD\d{2}\b', design_md)) - known)]
          + [f'screen "{h}" names no PRD D-id and no [decided] line' for h, body in screens if not re.search(r'\bD\d{2}\b|\[decided', h + body)]
          + ([] if screens else ['DESIGN.md §6 has no "### 6.n" screen']))
    # G5 every TASK requirement is mapped to a screen and component
    ids = re.findall(r'^- \*\*(B\d+)\b', task_md, re.M); mapped = set(re.findall(r'^\|\s*(B\d+)\s*\|', section(design_md, 9), re.M))
    check('G5-coverage', [f'TASK {i} is not in DESIGN.md §9 coverage' for i in ids if i not in mapped] + ([] if ids else ['TASK.md lists no "- **B<n>" requirement']))
    # G6 the implementation's colour resources are the contract's tokens (Android values / values-night)
    if res_dir:
        bad = []
        for mode, sub in (('light', 'values'), ('dark', 'values-night')):
            f = Path(res_dir)/sub/'colors.xml'; xml = f.read_text(encoding='utf-8') if f.is_file() else ''
            have = {n.replace('_', '-'): h.upper() for n, h in re.findall(r'<color name="([\w]+)">\s*(#[0-9A-Fa-f]{6})\s*<', xml)}
            bad += [f'{sub}/colors.xml {t} is {have.get(t, "missing")}, DESIGN.md says {v[mode]}' for t, v in tok.items() if have.get(t) != v[mode]]
        check('G6-tokens-in-code', bad)
    else: nc['G6-tokens-in-code'] = 'no resource directory given'
    # G7 screens take colours only from resources: no colour literal in source code
    if src_dir:
        lit = re.compile(r'"#[0-9A-Fa-f]{6,8}"|\b0x[fF]{2}[0-9A-Fa-f]{6}\b|Color\.(?:parseColor|rgb|argb)\(|Color\(0x')
        check('G7-no-colour-literals', [f'{f.relative_to(src_dir)}:{i}: {m.group(0)}' for f in sorted(Path(src_dir).rglob('*')) if f.suffix in ('.java', '.kt', '.dart')
                                        for i, line in enumerate(f.read_text(encoding='utf-8', errors='replace').splitlines(), 1) if (m := lit.search(line))])
    else: nc['G7-no-colour-literals'] = 'no source directory given'
    ok = all(v['ok'] for v in r.values())
    return {'criteria': r, 'all_passed': ok, 'not_checked': nc, 'classification': 'all_mandatory_verified' if ok and not nc else 'failed' if not ok else 'partial'}

if __name__ == '__main__':
    import argparse, json
    p = argparse.ArgumentParser(description='Design-contract gate: recompute DESIGN.md claims against TASK.md, PRD.md and the code')
    p.add_argument('design'); p.add_argument('--task', required=True); p.add_argument('--prd', required=True)
    p.add_argument('--res', help='Android res/ directory'); p.add_argument('--src', help='source directory'); p.add_argument('--out', help='write the result JSON here')
    a = p.parse_args(); rd = lambda f: Path(f).read_text(encoding='utf-8')
    res = contract(rd(a.design), rd(a.task), rd(a.prd), a.res, a.src)
    if a.out: Path(a.out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1)); raise SystemExit(0 if res['all_passed'] else 1)
