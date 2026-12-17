"""CI: the harness's own screenshot measurement run on real device screenshots (ADR-0019 §32-33).

Every expected state was captured, decodes with the harness's PNG reader, renders content (not a blank frame), and two states of
one screen differ (a route that renders the same pixels for two states is broken). The colour share and empty band are reported,
never judged. Usage: python check_screens.py SCREENSHOT_DIR PLATFORM  -> writes SCREENSHOT_DIR/summary.json; exit 1 on a problem."""
import json, sys
from pathlib import Path
from agent_harness.design import look, png_rgb

EXPECTED = ('SCR-01-default', 'SCR-01-empty', 'SCR-02-default', 'SCR-02-invalid', 'journey-after-two-adds')
DIFFERENT = (('SCR-01-default', 'SCR-01-empty'), ('SCR-02-default', 'SCR-02-invalid'))
MIN_W, MIN_H = 300, 500  # a phone screen in device pixels, portrait

def changed(a, b):
    """Share of sampled pixels that differ: the harness's drift() ignores small text changes by design, an error line is one."""
    pa, pb = png_rgb(a, step=2)[2], png_rgb(b, step=2)[2]
    return sum(x != y for x, y in zip(pa, pb)) / max(1, len(pa)) if len(pa) == len(pb) else 1.0

def check(folder, platform):
    shots, problems, raw = {}, [], {}
    for n in EXPECTED:
        f = Path(folder)/f'{n}.png'
        if not f.is_file(): problems.append(f'{n}: not captured'); continue
        raw[n] = f.read_bytes()
        try: w, h, _ = png_rgb(raw[n], step=16)
        except ValueError as e: problems.append(f'{n}: the harness cannot decode it ({e})'); continue
        m = look(raw[n]); shots[n] = {'width': w, 'height': h, **m}
        if w < MIN_W or h < MIN_H: problems.append(f'{n}: {w}x{h} is not a full phone screen')
        if m['blank_band'] >= 0.95: problems.append(f'{n}: blank frame (one flat band over {m["blank_band"]:.0%} of the content height)')
    for a, b in DIFFERENT:
        if a in shots and b in shots and changed(raw[a], raw[b]) < 0.001: problems.append(f'{a} and {b} render the same pixels: the state route is not applied')
    return {'platform': platform, 'screens': shots, 'problems': problems}

if __name__ == '__main__':
    res = check(sys.argv[1], sys.argv[2])
    (Path(sys.argv[1])/'summary.json').write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    raise SystemExit(1 if res['problems'] else 0)
