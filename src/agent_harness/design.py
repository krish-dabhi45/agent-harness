"""ADR-0016 M4: design evidence for each audited screen. Components are classified from the element tree (class, flags,
bounds) and measured in dp; the visual tone is measured from the screenshot as coarse colour families with pixel shares.
The output feeds the PRD's "Screen design" section, so a builder knows each screen's structure without guessing.

Exact colours are deliberately not reported: the redesign defines its own palette (prd.SOURCE_LOOK rejects hex values).
Measurements are geometry, never style: corner radius, elevation and typeface cannot be read from the tree and are
reported as not observed. Only standard-library code is used: the agent runtime ships no imaging library."""
import colorsys, hashlib, re, struct, zlib
from pathlib import Path
from collections import Counter

# ── screenshot tone ──
def png_rgb(data, step=4):
    """(width, height, [(r, g, b), ...]) sampling every `step`-th pixel of every `step`-th row. 8- or 16-bit RGB/RGBA, not
    interlaced; 16-bit channels are read by their high byte (the iOS simulator writes 16-bit RGBA screenshots, CI 2026-12-17)."""
    if data[:8] != b'\x89PNG\r\n\x1a\n': raise ValueError('not a PNG')
    pos, idat, w = 8, [], None
    while pos < len(data):
        n, kind = struct.unpack('>I4s', data[pos:pos+8]); body = data[pos+8:pos+8+n]; pos += 12 + n
        if kind == b'IHDR':
            w, h, depth, ctype, _, _, inter = struct.unpack('>IIBBBBB', body)
            if depth not in (8, 16) or ctype not in (2, 6) or inter: raise ValueError('unsupported PNG format')
            cw = depth // 8; bpp = (3 if ctype == 2 else 4) * cw  # bytes per channel, bytes per pixel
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
        if y % step == 0: out += [tuple(line[x:x+3*cw:cw]) for x in range(0, stride, bpp*step)]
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

def look(png):
    """Share of clearly coloured pixels (saturation > 0.35, value > 0.25) and the number of 30° hue groups they fall in, between
    the system bars (rows 6-90 %). Live two-Bible prototype: 0-8 % on every screen and one hue; the references 2-75 % and 7-12."""
    try: w, h, px = png_rgb(png)
    except (ValueError, struct.error, zlib.error, IndexError): return None
    per = (w + 3) // 4; rows = [p for i, p in enumerate(px) if 0.06 * h <= (i // per) * 4 < 0.90 * h]
    hsv = [colorsys.rgb_to_hsv(*(c / 255 for c in p)) for p in rows]
    vivid = [x for x, s, v in hsv if s > 0.35 and v > 0.25]
    # ADR-0019 §32 blank bands: the longest run of sampled rows with no visible content (every pixel within 12 of the row's first)
    run = best = 0
    for i in range(0, len(rows), per):
        r = rows[i:i + per]
        run = run + 1 if r and all(max(abs(a - b) for a, b in zip(p, r[0])) <= 12 for p in r) else 0; best = max(best, run)
    return {'coloured': round(len(vivid) / max(1, len(hsv)), 3), 'hues': len({round(x * 12) % 12 for x in vivid}),
            'blank_band': round(best / max(1, len(rows) // per), 3)}

# Advisory measurements only (ADR-0019 §32): no universal colourfulness floor; a reading screen may be restrained by design.
# The evaluator judges them against the creative brief and the screen's purpose.
MONOCHROME = 0.03  # under 3 % coloured: reported so the reviewer checks the restraint is intended
BLANK_BAND = 0.35  # an empty band over 35 % of the content height (app-factory D6 warn level): intended margin or unfinished area?

DIGITS = ('111101101101111', '010110010010111', '111001111100111', '111001111001111', '101101111001001',
          '111100111001111', '111100111101111', '111001001001001', '111101111101111', '111101111001111')  # 3x5 bitmap digits

def png_encode(w, h, rgb):
    """8-bit RGB PNG from a w*h*3 bytearray (no imaging library in the runtime)."""
    chunk = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b'')

def sheet(items, cols=6, step=5, gap=10):
    """One image of many screenshots: [(number, png bytes)] as thumbnails (every `step`-th pixel), each numbered in its top-left
    corner, so a model sees every recorded screen of an app in one image and reads the full one by its number."""
    thumbs = [(n, png_rgb(p, step)) for n, p in items]
    tw = max((w + step - 1) // step for _, (w, _, _) in thumbs); th = max((h + step - 1) // step for _, (_, h, _) in thumbs)
    rows = (len(thumbs) + cols - 1) // cols; W, H = cols * (tw + gap) + gap, rows * (th + gap) + gap
    img = bytearray(b'\x80' * (W * H * 3))
    def put(x, y, c): o = (y * W + x) * 3; img[o:o + 3] = bytes(c)
    for i, (n, (w, _, px)) in enumerate(thumbs):
        x0, y0, sw = gap + (i % cols) * (tw + gap), gap + (i // cols) * (th + gap), (w + step - 1) // step
        for j, c in enumerate(px): put(x0 + j % sw, y0 + j // sw, c)
        text, k = str(n), 4  # the number: black 3x5 digits at 4x on a white box
        for x in range(len(text) * 4 * k + k):
            for y in range(7 * k): put(x0 + x, y0 + y, (255, 255, 255))
        for d, ch in enumerate(text):
            for b, on in enumerate(DIGITS[int(ch)]):
                if on == '1':
                    for x in range(k):
                        for y in range(k): put(x0 + k + d * 4 * k + (b % 3) * k + x, y0 + k + (b // 3) * k + y, (0, 0, 0))
    return png_encode(W, H, img)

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

def screen_checks(elements, env, min_dp=48):
    """ADR-0018 §7/§8 objective layout checks of one captured screen, in dp from the device's own density and system bar
    frames: [{'check', 'severity', 'element', 'detail'}]. min_dp: the platform's touch-target minimum (Android 48 dp)."""
    if not env or not env.get('density_dpi'): return None
    k, W = 160 / env['density_dpi'], env.get('width_px') or 10**9
    bars = [b for b in (env.get('bars_px') or {}).values() if b]
    out, inside = [], lambda c, o: c is not o and c['bounds'][0] >= o['bounds'][0] and c['bounds'][1] >= o['bounds'][1] and c['bounds'][2] <= o['bounds'][2] and c['bounds'][3] <= o['bounds'][3]
    def add(check, sev, e, detail): out.append({'check': check, 'severity': sev, 'element': (label(e) or e.get('rid') or e['cls'])[:60], 'detail': detail})
    for e in elements:
        l, t, r, b = e['bounds']; w, h = round((r - l) * k), round((b - t) * k)
        # ADR-0018 live (440 dpi Xiaomi): a list row scrolled almost out of its viewport is a sliver, not a control
        if min(w, h) < 8: continue
        if 'clickable' in e['flags']:
            if min(w, h) < min_dp: add('touch-target', 'major', e, f'{w}x{h} dp, needs {min_dp}x{min_dp}')
            if not label(e) and not any(label(c) for c in elements if inside(c, e)): add('label', 'major', e, 'tappable element with no text or accessibility label')
            if 'covered' in e['flags']: add('overlap', 'major', e, f'covered by {e.get("covered_by")!s:.40}')
        backdrop = t <= 0 and r - l >= 0.98 * W  # a modal scrim drawn from the top edge covers the bars by design
        if (label(e) or 'clickable' in e['flags']) and not backdrop and (r - l) * (b - t) < 0.5 * W * (env.get('height_px') or 10**9):
            for bl, bt, br, bb in bars:
                if l < br and r > bl and t < bb and b > bt: add('insets', 'major', e, 'drawn under a system bar')
        if r > W + 1: add('clipping', 'minor', e, f'extends {round((r - W) * k)} dp past the screen edge')
    return out

def drift(png_a, png_b, top=0, bottom=0, cols=8, rows=16, limit=40):
    """ADR-0018 §9: coarse visual difference of two screenshots of the same screen/state: the share of grid cells (content area
    between the system bars, px) whose mean colour moved more than `limit` (RGB distance). Text and data changes move cells
    little; a changed composition, palette or asset moves many."""
    def grid(png):
        w, h, px = png_rgb(png, step=4); per = (w + 3) // 4
        cells = {}
        for i, p in enumerate(px):
            x, y = (i % per) * 4, (i // per) * 4
            if top <= y < h - bottom: cells.setdefault((x * cols // w, (y - top) * rows // max(1, h - top - bottom)), []).append(p)
        return {c: tuple(sum(v[j] for v in ps) / len(ps) for j in range(3)) for c, ps in cells.items()}
    a, b = grid(png_a), grid(png_b)
    moved = [c for c in a if c in b and sum((x - y) ** 2 for x, y in zip(a[c], b[c])) ** 0.5 > limit]
    return round(len(moved) / max(1, len(a)), 3)

def signature(comps): return {(c['kind'], c['labels'][0] if c['labels'] else '') for c in comps if c['kind'] not in ('scrolling region', 'text')}

def distinct(variants, limit=6):
    """[(state, comps)] keeping states whose component signatures differ (Jaccard < 0.5) from every state kept before."""
    kept = []
    for state, comps in sorted(variants, key=lambda v: -len(v[1])):
        sig = signature(comps)
        if all(len(sig & signature(c)) / max(1, len(sig | signature(c))) < 0.5 for _, c in kept): kept.append((state, comps))
        if len(kept) == limit: break
    return kept

# ── design-contract gate (pipeline stages 3-6: screen states, direction, tokens, assets, implementation) ──
# Every check recomputes or cross-references; nothing the model wrote about its own design is trusted. Result shape is the
# tests/live_cli.py `accept` contract, so failures go back to the model as a repair request (refine on failure).
# ADR-0018: DESIGN.md sections are found by heading name (numbering is free) and cite the PRD pair's own ids (R-nn, SCR-nn,
# BG-nn, prd.check_pair): one requirement identity from synthesis to acceptance. A filled section proves presence, never quality.
REQUIRED_TOKENS = ('bg', 'surface', 'surface-alt', 'ink', 'ink-muted', 'brand', 'on-brand', 'accent', 'success', 'danger', 'outline')
MOTION_MIN_MS, MOTION_MAX_MS = 50, 500  # shortcut: one range for phone UI motion (Material durations); per-pattern limits when measured
def _ms_ok(v):
    n = [int(x) for x in re.findall(r'\d+', v)]  # "200" or "150-250"
    return bool(n) and all(MOTION_MIN_MS <= x <= MOTION_MAX_MS for x in n)

CREATIVE_BRIEF = ('product identity', 'primary user goals', 'emotional goal', 'central visual idea', 'visual metaphor', 'interaction signature', 'negative patterns')
GENERIC = re.compile(r'\b(?:modern|clean|premium|minimal(?:ist)?|beautiful|intuitive|sleek|elegant|simple|nice|user[- ]friendly|polished|stunning|seamless|delightful)\b', re.I)
VISUAL_LANGUAGE = ('personality', 'colour', 'typography', 'iconography', 'imagery', 'composition', 'density', 'feedback', 'motion')
ASSET_SOURCES = ('icon-library:', 'platform-symbol', 'original-vector', 'native-drawing', 'user-provided', 'licensed:', 'generated:')
ASSET_FILE_FREE = ('icon-library:', 'platform-symbol', 'native-drawing')  # drawn by code or a bundled library: no file of its own
MAX_ASSET_BYTES = 1_000_000  # shortcut: one raster/vector size cap for phone assets; per-density limits when a target needs them
UNSAFE_SVG = re.compile(r'<script|<foreignObject|<!ENTITY|\son\w+\s*=|(?:xlink:)?href\s*=\s*["\'](?!#)|url\(\s*["\']?(?:https?:|//|file:)', re.I)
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

def section(md, *names):
    """Body of the first `## ` section whose title (after an optional `n.` number) starts with one of names ('' when absent)."""
    alt = '|'.join(re.escape(n) for n in names)
    m = re.search(rf'^## +(?:\d+\.\s*)?(?:{alt})\b.*?$(.*?)(?=^## |\Z)', md, re.M | re.S | re.I); return m.group(1) if m else ''

def tokens(md):
    """{token: {'light': hex, 'dark': hex, 'row': text}} from the Tokens table: the first two hex values of a row are light, dark."""
    out = {}
    for row in section(md, 'Tokens', 'Colour tokens', 'Color tokens').splitlines():
        cells = [c.strip().strip('`') for c in row.strip().strip('|').split('|')]
        hexes = HEX.findall(row)
        if row.lstrip().startswith('|') and len(hexes) >= 2: out[cells[0].replace('_', '-')] = {'light': hexes[0].upper(), 'dark': hexes[1].upper(), 'row': row}
    return out

def image_size(raw):
    """(format, width, height) of a PNG, JPEG, GIF or WebP from its header, or None when it is not a decodable image."""
    if raw[:8] == b'\x89PNG\r\n\x1a\n' and len(raw) > 24: return 'png', *struct.unpack('>II', raw[16:24])
    if raw[:6] in (b'GIF87a', b'GIF89a') and len(raw) > 10: return 'gif', *struct.unpack('<HH', raw[6:10])
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP' and len(raw) > 30:
        k = raw[12:16]
        if k == b'VP8 ': return 'webp', *(v & 0x3fff for v in struct.unpack('<HH', raw[26:30]))
        if k == b'VP8L': b = int.from_bytes(raw[21:25], 'little'); return 'webp', (b & 0x3fff) + 1, ((b >> 14) & 0x3fff) + 1
        if k == b'VP8X': return 'webp', int.from_bytes(raw[24:27], 'little') + 1, int.from_bytes(raw[27:30], 'little') + 1
    if raw[:2] == b'\xff\xd8':
        i = 2
        while i + 9 < len(raw) and raw[i] == 0xFF:
            mk, n = raw[i+1], struct.unpack('>H', raw[i+2:i+4])[0]
            if 0xC0 <= mk <= 0xCF and mk not in (0xC4, 0xC8, 0xCC): h, w = struct.unpack('>HH', raw[i+5:i+9]); return 'jpeg', w, h
            i += 2 + n
    return None

def _rows(body, first):
    """Table rows of a section whose first cell matches `first`: lists of stripped cells."""
    return [cells for row in body.splitlines() if row.lstrip().startswith('|')
            for cells in [[c.strip().strip('`') for c in row.strip().strip('|').split('|')]] if re.fullmatch(first, cells[0])]

def assets(design_md, root, src_dir, screens, imagery_none=None):
    """Problems with the Assets section: every asset record is complete, cites real screens, comes from an allowed source with a
    licence, and a bundled file exists, matches its recorded SHA-256, decodes (raster) or is safe (SVG), and is referenced by code."""
    body = section(design_md, 'Assets', 'Visual assets')
    if not body.strip(): return ['DESIGN.md has no "## Assets" section (list each asset, or "- none: <why this product needs no imagery or custom icons>")']
    rows, bad = _rows(body, r'A-\d{2,}'), []
    if not rows and not re.search(r'^\s*[-*]\s+none:\s*\S.{10,}', body, re.M | re.I): return ['Assets: no "| A-nn | purpose | placement | format | source | licence | path | sha256 | theme | a11y |" row and no "- none: <reason>" line']
    # live: "imagery: none" turned an illustrated reference into one ink on one ground, then the model wrote "none: operator decided"
    # itself: no imagery is accepted only from the operator's recorded decision (--objective-no-imagery), never from DESIGN.md text
    if not rows and not imagery_none:
        return ['Assets: "none" needs the operator\'s recorded decision (it is not one in this run; a DESIGN.md line cannot make it): give the product a visual device as A-nn rows: native-drawing (CustomPainter illustration, gradients, shapes), an icon-library set, or user-provided art']
    code = [f for f in Path(src_dir).rglob('*') if f.is_file() and f.suffix in ('.dart', '.kt', '.java', '.xml', '.yaml', '.swift', '.json')] if src_dir else []
    text = '\n'.join(f.read_text(encoding='utf-8', errors='replace') for f in code if f.stat().st_size < 2_000_000)
    for c in rows:
        if len(c) < 10 or any(not x for x in c[:10]): bad.append(f'{c[0]}: needs all ten fields (id, purpose, placement, format, source, licence, path, sha256, theme, a11y); "-" for none'); continue
        aid, _, place, fmt, src, lic, path, sha, _, _ = c[:10]
        bad += [f'{aid}: placement cites {s}, which PRD-2 does not have' for s in re.findall(r'SCR-\d{2,}', place) if s not in screens]
        if not re.search(r'SCR-\d{2,}|BG-\d{2,}|launcher|store', place, re.I): bad.append(f'{aid}: placement names no PRD-2 screen (SCR-nn)')
        if not src.lower().startswith(ASSET_SOURCES): bad.append(f'{aid}: source "{src}" is not one of {", ".join(ASSET_SOURCES)}'); continue
        if src.lower().startswith('generated:'): bad.append(f'{aid}: generated imagery needs an authorized image-generation capability; this harness grants none (image input is not generation)')
        if lic.lower() in ('-', 'unknown', 'n/a', 'none'): bad.append(f'{aid}: licence "{lic}" is not a licence; record the actual terms')
        if path == '-':
            if not src.lower().startswith(ASSET_FILE_FREE): bad.append(f'{aid}: a {src} asset needs its bundled file path')
            continue
        if root is None: continue  # file checks need the app directory; the caller reports them as not checked
        f = Path(root)/path
        if not f.is_file(): bad.append(f'{aid}: {path} does not exist'); continue
        raw = f.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha.lower(): bad.append(f'{aid}: {path} sha256 is {hashlib.sha256(raw).hexdigest()[:12]}…, DESIGN.md records {sha[:12]}…')
        if len(raw) > MAX_ASSET_BYTES: bad.append(f'{aid}: {path} is {len(raw)} bytes (limit {MAX_ASSET_BYTES}); optimize it')
        if f.suffix.lower() == '.svg' or fmt.lower() == 'svg':
            if (u := UNSAFE_SVG.search(raw.decode('utf-8', 'replace'))): bad.append(f'{aid}: {path} has unsafe or external SVG content ({u.group(0)[:30]!r})')
        elif f.suffix.lower() not in ('.xml', '.ttf', '.otf'):
            if not (sz := image_size(raw)): bad.append(f'{aid}: {path} does not decode as PNG, JPEG, GIF or WebP')
            elif sz[0] != fmt.lower().replace('jpg', 'jpeg'): bad.append(f'{aid}: {path} is {sz[0]}, DESIGN.md says {fmt}')
            elif min(sz[1:]) < 1: bad.append(f'{aid}: {path} has no pixels')
        if src_dir and f.stem not in text: bad.append(f'{aid}: no source or resource file references {f.name}; an asset that is never loaded does not render')
    return bad

def flutter_colours(src_dir):
    """#RRGGBB values written as Flutter Color(0xAARRGGBB) literals in the Dart sources."""
    return {('#' + m.upper()) for f in Path(src_dir).rglob('*.dart') for m in re.findall(r'0x[0-9A-Fa-f]{2}([0-9A-Fa-f]{6})\b', f.read_text(encoding='utf-8', errors='replace'))}

SCHEME_ROLES = ('primaryContainer', 'onPrimaryContainer', 'secondaryContainer', 'onSecondaryContainer')
THEME_FILE = re.compile(r'theme|token|colou?rs?|palette', re.I)  # the one place colour literals belong

def contract(design_md, prd1_md, prd2_md, res_dir=None, src_dir=None, root=None, imagery_none=None):
    """ADR-0018 design contract against the PRD pair and, when given, the code: {'criteria': {id: {'ok', 'error'?}}, 'not_checked',
    'classification': PASS | FAILED | PARTIAL | BLOCKED, 'all_passed'}. A required check that did not run never passes:
    PARTIAL when no check failed but some were not executed; BLOCKED when the inputs are unusable."""
    from .prd import REQ, SCREEN, _sections
    a, b = _sections(prd1_md), _sections(prd2_md)
    reqs = {m.group(1): m.group(3) for line in a.get('Requirements', ()) if (m := REQ.match(line))}
    screens = {m.group(1) for line in b.get('Screen inventory', ()) if (m := SCREEN.match(line))}
    bg = {m.group(1) for line in b.get('Background behaviour', ()) if (m := re.match(r'^\s*-\s+(BG-\d{2,})\s+·', line))}
    blocked = [x for x, ok in (('DESIGN.md is empty', design_md.strip()), ('PRD-1 defines no "- R-nn · …" requirement', reqs), ('PRD-2 defines no "- SCR-nn · …" screen', screens)) if not ok]
    if blocked: return {'criteria': {}, 'not_checked': {}, 'blocked': blocked, 'classification': 'BLOCKED', 'all_passed': False}
    r, nc, tok = {}, {}, tokens(design_md)
    def check(cid, problems): r[cid] = {'ok': not problems, **({'error': 'AssertionError: ' + '; '.join(problems)} if problems else {})}
    # G1 every required token has a light and a dark value
    check('G1-tokens', [f'token {t} has no light and dark hex in the DESIGN.md Tokens table' for t in REQUIRED_TOKENS if t not in tok])
    # G2 every contrast figure the document states is recomputed: a figure matching no plausible pair is invented
    bad = []
    for t, v in tok.items():
        claims = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?):1', v['row'])]
        on = re.search(r'\bon ([a-z][\w-]*)', v['row']); against = [on.group(1)] if on and on.group(1) in tok else ['bg', 'surface']
        # "ink on bg 15.35:1" in the bg row names its own foreground (live: read as bg on bg, 1.00:1)
        fg = (pair.group(1) if (pair := re.search(r'\b([a-z][\w-]*) on ([a-z][\w-]*)', v['row'])) and pair.group(1) in tok and pair.group(2) in tok else t)
        for claim, mode in zip(claims, ('light', 'dark')):
            actual = {x: contrast(tok[fg][mode], tok[x][mode]) for x in against if x in tok}
            if actual and all(abs(claim - y) > 0.15 for y in actual.values()):
                bad.append(f'{t} ({mode}) states {claim}:1, computed ' + ', '.join(f'{y:.2f}:1 on {x}' for x, y in actual.items()))
    check('G2-stated-contrast', bad)
    # G3 computed minimums for the pairs the components use, both themes
    outline_ui = 'outline' in tok and re.search(r'icon|border|stroke', HEX.sub('', tok['outline']['row']), re.I)
    pairs = [(x, y, 4.5) for x, y in TEXT_PAIRS] + [(x, y, 3.0) for x, y in UI_PAIRS + ([('outline', 'surface')] if outline_ui else [])]
    check('G3-contrast', [f'{x} on {y} ({m}) is {contrast(tok[x][m], tok[y][m]):.2f}:1, needs {need}:1' for x, y, need in pairs
                          if x in tok and y in tok for m in ('light', 'dark') if contrast(tok[x][m], tok[y][m]) < need])
    # G4 every PRD-2 screen has a design entry stating its visual hierarchy; every id the design cites exists in the PRD pair
    body = section(design_md, 'Screens')
    entries = dict(re.findall(r'^(?:###\s+|[-*]\s+)(SCR-\d{2,})\b(.*?)(?=^(?:###\s+|[-*]\s+)SCR-\d{2,}\b|\Z)', body, re.M | re.S))
    check('G4-traceability', [f'DESIGN.md cites {x}, which PRD-1/PRD-2 do not define' for x in sorted(set(re.findall(r'\b(?:R|SCR|BG)-\d{2,}\b', design_md)) - set(reqs) - screens - bg)]
          + [f'PRD-2 {s} has no entry in the DESIGN.md Screens section' for s in sorted(screens - set(entries))]
          + [f'{s}: the screen entry states no "hierarchy:" (what the eye meets first, second, third, and why)' for s, t in sorted(entries.items()) if not re.search(r'hierarchy:\s*\S', t, re.I)])
    # G10 the senior designer's critique, per screen: which reference design it answers and what it improves (live: the prototype
    # copied the reference's titles, tabs and data strings and dropped its imagery; nothing asked what to keep or fix)
    check('G10-reference-critique', [f'{s}: no "reference: <app>:D-nn or S-nn it answers (or none: new screen)"' for s, t in sorted(entries.items()) if not re.search(r'reference:\s*(?:none\b|\S*?\b[SD]\d{2,}\b)', t, re.I)]
          + [f'{s}: no "improve: <what fails in the reference, as seen in its screenshot> -> <our change>"' for s, t in sorted(entries.items()) if not re.search(r'improve:\s*(?:(?!\n\s*[-*]\s|hierarchy:)[^;]){8,}?(?:->|→)\s*\S[^;]{7,}', t, re.I)])
    # G5 every mandatory PRD-1 requirement is in the coverage section
    cov = section(design_md, 'Coverage', 'Requirement coverage')
    check('G5-coverage', [f'{x} (mandatory) is not in the DESIGN.md Coverage section' for x, need in reqs.items() if need == 'mandatory' and not re.search(rf'\b{x}\b', cov)])
    # G8 a concrete visual language: every element named, none vague (presence only; quality is judged on rendered screens)
    from .prd import VAGUE
    vl = section(design_md, 'Visual language', 'Art direction', 'Creative direction')
    lines = {k.lower().replace('color', 'colour'): v.strip() for k, v in re.findall(r'^\s*[-*]\s+\**([A-Za-z ]+?)\**\s*:\s*(.*)$', vl, re.M)}
    check('G8-visual-language', [f'Visual language: no "- {k}: …" line' for k in VISUAL_LANGUAGE if not any(n.startswith(k) for n in lines)]
          + [f'Visual language {k}: "{v[:60]}" is vague or too short to build from' for k, v in lines.items() if any(k.startswith(x) for x in VISUAL_LANGUAGE) and (len(v.split()) < 6 or VAGUE.search(v))])
    # G11 the creative brief: product-specific decisions a builder can act on, not adjectives (ADR-0019 §23)
    cb = section(design_md, 'Creative brief')
    cbl = {k.lower(): v.strip() for k, v in re.findall(r'^\s*[-*]\s+\**([A-Za-z ]+?)\**\s*:\s*(.*)$', cb, re.M)}
    check('G11-creative-brief', [f'Creative brief: no "- {k}: …" line' for k in CREATIVE_BRIEF if not any(n.startswith(k) for n in cbl)]
          + [f'Creative brief {k}: "{v[:60]}" has under 8 words beyond generic ones (modern, clean, premium, minimal…): say what the user sees, does and feels here' for k, v in cbl.items()
             if any(k.startswith(x) for x in CREATIVE_BRIEF) and len(GENERIC.sub(' ', v).split()) < 8])
    # G12 purposeful motion (ADR-0019 §28): what moves, why, how long, and what happens under reduced motion; static check only,
    # the transitions themselves need device evidence
    mo = _rows(section(design_md, 'Motion'), r'M-\d{2,}')
    check('G12-motion', ['DESIGN.md has no "## Motion" row "| M-nn | trigger | purpose | duration ms | reduced motion |"'] if not mo else
          [f'{c[0]}: needs trigger, purpose, duration and reduced-motion behaviour' for c in mo if len(c) < 5 or any(not x or x == '-' for x in c[:5])]
          + [f'{c[0]}: duration "{c[3]}" is not milliseconds between {MOTION_MIN_MS} and {MOTION_MAX_MS}' for c in mo if len(c) >= 5 and c[3] != '-' and not _ms_ok(c[3])])
    # G9 asset records (path, sha256, source, licence, decoding, SVG safety, referenced by code)
    root = root or (Path(src_dir).parent if src_dir else None)
    check('G9-assets', assets(design_md, root, src_dir, screens, imagery_none))
    if root is None and _rows(section(design_md, 'Assets', 'Visual assets'), r'A-\d{2,}'): nc['G9-asset-files'] = 'no app directory given: files, hashes and decoding not checked'
    # G6 the implementation's colours are the contract's tokens (Android values / values-night, or Flutter Color literals)
    dart = src_dir and any(Path(src_dir).rglob('*.dart'))
    if res_dir:
        bad = []
        for mode, sub in (('light', 'values'), ('dark', 'values-night')):
            f = Path(res_dir)/sub/'colors.xml'; xml = f.read_text(encoding='utf-8') if f.is_file() else ''
            have = {n.replace('_', '-'): h.upper() for n, h in re.findall(r'<color name="([\w]+)">\s*(#[0-9A-Fa-f]{6})\s*<', xml)}
            bad += [f'{sub}/colors.xml {t} is {have.get(t, "missing")}, DESIGN.md says {v[mode]}' for t, v in tok.items() if have.get(t) != v[mode]]
        check('G6-tokens-in-code', bad)
    elif dart:
        have = flutter_colours(src_dir)
        # a ColorScheme(...) without the container roles falls back to Material defaults (live: a purple navigation indicator)
        partial = [f'{f.relative_to(src_dir)}: ColorScheme(...) does not set {", ".join(x for x in SCHEME_ROLES if x + ":" not in t)} (unset roles fall back to framework defaults)'
                   for f in sorted(Path(src_dir).rglob('*.dart')) if 'ColorScheme(' in (t := f.read_text(encoding='utf-8', errors='replace')) and any(x + ':' not in t for x in SCHEME_ROLES)]
        check('G6-tokens-in-code', [f'{t} ({m}) {v[m]} is not defined in the Dart theme (a seed colour alone does not implement the tokens)' for t, v in tok.items() for m in ('light', 'dark') if v[m] not in have] + partial)
    else: nc['G6-tokens-in-code'] = 'no resource or Dart source directory given'
    # G7 screens take colours only from the theme: no colour literal outside the theme/token file(s)
    if src_dir:
        lit = re.compile(r'"#[0-9A-Fa-f]{6,8}"|\b0x[fF]{2}[0-9A-Fa-f]{6}\b|Color\.(?:parseColor|rgb|argb)\(|Color\(0x')
        check('G7-no-colour-literals', [f'{f.relative_to(src_dir)}:{i}: {m.group(0)}' for f in sorted(Path(src_dir).rglob('*')) if f.suffix in ('.java', '.kt', '.dart') and not THEME_FILE.search(f.stem)
                                        for i, line in enumerate(f.read_text(encoding='utf-8', errors='replace').splitlines(), 1) if (m := lit.search(line))])
    else: nc['G7-no-colour-literals'] = 'no source directory given'
    ok = all(v['ok'] for v in r.values())
    cls = 'FAILED' if not ok else 'PARTIAL' if nc else 'PASS'
    return {'criteria': r, 'not_checked': nc, 'classification': cls, 'all_passed': cls == 'PASS'}

EXIT = {'PASS': 0, 'FAILED': 1, 'PARTIAL': 2, 'BLOCKED': 3}

if __name__ == '__main__':
    import argparse, json
    p = argparse.ArgumentParser(description='Design-contract gate: recompute DESIGN.md claims against PRD-1, PRD-2 and the code. Exit 0 PASS, 1 FAILED, 2 PARTIAL (a required check did not run), 3 BLOCKED')
    p.add_argument('design'); p.add_argument('--prd1', required=True); p.add_argument('--prd2', required=True)
    p.add_argument('--res', help='Android res/ directory'); p.add_argument('--src', help='source directory (lib/ for Flutter)')
    p.add_argument('--root', help='directory asset paths are relative to (default: the parent of --src)'); p.add_argument('--out', help='write the result JSON here')
    a = p.parse_args(); rd = lambda f: Path(f).read_text(encoding='utf-8')
    res = contract(rd(a.design), rd(a.prd1), rd(a.prd2), a.res, a.src, a.root)
    if a.out: Path(a.out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1)); raise SystemExit(EXIT[res['classification']])
