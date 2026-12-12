"""ADR-0016 M4: design evidence for each audited screen. Components are classified from the element tree (class, flags,
bounds) and measured in dp; the visual tone is measured from the screenshot as coarse colour families with pixel shares.
The output feeds the PRD's "Screen design" section, so a builder knows each screen's structure without guessing.

Exact colours are deliberately not reported: the redesign defines its own palette (prd.SOURCE_LOOK rejects hex values).
Measurements are geometry, never style: corner radius, elevation and typeface cannot be read from the tree and are
reported as not observed. Only standard-library code is used: the agent runtime ships no imaging library."""
import colorsys, re, struct, zlib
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
