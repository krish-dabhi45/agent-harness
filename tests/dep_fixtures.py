"""Builders for dependency-provisioning tests and benchmarks: real wheels, npm tarballs, native archives and a local
HTTP origin. Every artifact is generated locally; nothing is downloaded from the internet."""
import hashlib, http.server, io, json, os, tarfile, threading, time, zipfile
from contextlib import contextmanager
from pathlib import Path

# Pure-stdlib PNG crop utility shipped as the fixture wheel 'pngcrop' (8-bit RGB/RGBA, non-interlaced).
PNGCROP = r'''
import struct, sys, zlib
def read_png(path):
    data = open(path, 'rb').read()
    if data[:8] != b'\x89PNG\r\n\x1a\n': raise SystemExit('not a PNG file')
    pos, idat = 8, b''
    while pos < len(data):
        n, = struct.unpack('>I', data[pos:pos+4]); kind = data[pos+4:pos+8]; body = data[pos+8:pos+8+n]; pos += 12+n
        if kind == b'IHDR': w, h, depth, ctype, _, _, interlace = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT': idat += body
        elif kind == b'IEND': break
    if depth != 8 or ctype not in (2, 6) or interlace: raise SystemExit('only 8-bit RGB/RGBA non-interlaced PNG is supported')
    bpp = 3 if ctype == 2 else 4; stride = w*bpp; raw = zlib.decompress(idat); rows = []; prev = bytearray(stride)
    for y in range(h):
        f = raw[y*(stride+1)]; line = bytearray(raw[y*(stride+1)+1:(y+1)*(stride+1)])
        for i in range(stride):
            a = line[i-bpp] if i >= bpp else 0; b = prev[i]; c = prev[i-bpp] if i >= bpp else 0
            if f == 1: line[i] = (line[i]+a) & 255
            elif f == 2: line[i] = (line[i]+b) & 255
            elif f == 3: line[i] = (line[i]+(a+b)//2) & 255
            elif f == 4:
                p = a+b-c; pa, pb, pc = abs(p-a), abs(p-b), abs(p-c)
                line[i] = (line[i]+(a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line); prev = line
    return w, h, ctype, bpp, rows
def write_png(path, w, h, ctype, rows):
    chunk = lambda k, b: struct.pack('>I', len(b))+k+b+struct.pack('>I', zlib.crc32(k+b))
    raw = b''.join(b'\0'+bytes(r) for r in rows)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, ctype, 0, 0, 0))+chunk(b'IDAT', zlib.compress(raw))+chunk(b'IEND', b''))
def crop(src, dst, x, y, cw, ch):
    w, h, ctype, bpp, rows = read_png(src)
    if x < 0 or y < 0 or cw < 1 or ch < 1 or x+cw > w or y+ch > h: raise SystemExit(f'crop box outside the {w}x{h} image')
    write_png(dst, cw, ch, ctype, [r[x*bpp:(x+cw)*bpp] for r in rows[y:y+ch]])
def main():
    a = sys.argv[1:]
    if a == ['--self-test']:
        import os, tempfile
        d = tempfile.mkdtemp(); s = os.path.join(d, 's.png'); t = os.path.join(d, 't.png')
        write_png(s, 3, 2, 2, [bytearray([0,0,0, 1,0,0, 2,0,0]), bytearray([0,1,0, 1,1,0, 2,1,0])])
        crop(s, t, 1, 1, 2, 1); assert read_png(t)[4] == [bytearray([1,1,0, 2,1,0])]
        print('pngcrop self-test ok'); return
    if len(a) != 6: raise SystemExit('usage: pngcrop SRC DST X Y WIDTH HEIGHT')
    crop(a[0], a[1], *map(int, a[2:])); print(f'cropped {a[0]} -> {a[1]}: {a[4]}x{a[5]} at ({a[2]},{a[3]})')
'''

def sha256(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def sha512(p): return hashlib.sha512(Path(p).read_bytes()).hexdigest()

def build_wheel(out, name, version, modules, scripts=None, requires=()):
    dist = f'{name}-{version}.dist-info'; files = dict(modules)
    files[f'{dist}/METADATA'] = f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n'+''.join(f'Requires-Dist: {r}\n' for r in requires)
    files[f'{dist}/WHEEL'] = 'Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n'
    if scripts: files[f'{dist}/entry_points.txt'] = '[console_scripts]\n'+''.join(f'{k} = {v}\n' for k, v in scripts.items())
    files[f'{dist}/RECORD'] = ''.join(k+',,\n' for k in files)+f'{dist}/RECORD,,\n'
    p = Path(out)/f'{name}-{version}-py3-none-any.whl'
    with zipfile.ZipFile(p, 'w') as z:
        for k, v in files.items(): z.writestr(zipfile.ZipInfo(k, (2020, 1, 1, 0, 0, 0)), v)
    return p

def pngcrop_wheel(out): return build_wheel(out, 'pngcrop', '1.0', {'pngcrop.py': PNGCROP}, {'pngcrop': 'pngcrop:main'})

def _tar(p, members, mode='w:gz'):
    with tarfile.open(p, mode) as tf:
        for name, (data, perm) in members.items():
            data = data.encode() if isinstance(data, str) else data
            ti = tarfile.TarInfo(name); ti.size = len(data); ti.mode = perm; ti.mtime = 0
            tf.addfile(ti, io.BytesIO(data))
    return p

def build_npm(out, name, version, files, bin=None, deps=None, scripts=None):
    pkg = {'name': name, 'version': version, 'license': 'MIT'} | ({'bin': bin} if bin else {}) | ({'dependencies': deps} if deps else {}) | ({'scripts': scripts} if scripts else {})
    members = {'package/package.json': (json.dumps(pkg), 0o644)} | {f'package/{k}': (v, 0o755 if k in (bin or {}).values() else 0o644) for k, v in files.items()}
    return _tar(Path(out)/f'{name}-{version}.tgz', members)

def build_archive(out, name, members):
    return _tar(Path(out)/name, members)

def wheel_tool(exe, wheels, smoke=('--self-test',), output=None, **extra):
    return {'install': 'wheel', 'executable': exe, 'package': {'ecosystem': 'pypi', 'name': exe, 'version': '1.0'},
            'artifacts': [{'source': str(w), 'sha256': sha256(w)} if not isinstance(w, dict) else w for w in wheels],
            'smoke': {'argv': list(smoke), 'exit': 0} | ({'output': output} if output else {}), 'license': 'MIT'} | extra

def write_catalog(path, tools, capabilities, policy=None):
    path = Path(path); path.write_text(json.dumps({'version': 2, 'policy': policy or {}, 'capabilities': capabilities, 'tools': tools}))
    os.chmod(path, 0o600); return path

def png_rgb(path, w, h, pixel):
    """Write an 8-bit RGB PNG whose pixel (x, y) is pixel(x, y); filter 0, zlib (the tool under test decodes it)."""
    import struct, zlib
    chunk = lambda k, b: struct.pack('>I', len(b))+k+b+struct.pack('>I', zlib.crc32(k+b))
    raw = b''.join(b'\0'+bytes(c for x in range(w) for c in pixel(x, y)) for y in range(h))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))+chunk(b'IDAT', zlib.compress(raw))+chunk(b'IEND', b''))

@contextmanager
def serve(routes, stall=()):
    """Local HTTP origin on 127.0.0.1. routes: {path: bytes}. Paths in stall send headers and then hang."""
    log = []
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            log.append(self.path)
            if self.path in stall:
                self.send_response(200); self.send_header('Content-Length', '1000000'); self.end_headers(); self.wfile.write(b'x'); self.wfile.flush()
                time.sleep(30); return
            body = routes.get(self.path)
            if body is None: self.send_response(404); self.end_headers(); return
            if isinstance(body, tuple):  # ('redirect', location)
                self.send_response(302); self.send_header('Location', body[1]); self.send_header('Content-Length', '0'); self.end_headers(); return
            ctype = 'text/html' if self.path.endswith('/') else 'application/json' if body[:1] == b'{' else 'application/octet-stream'
            self.send_response(200); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try: yield f'http://127.0.0.1:{srv.server_address[1]}', log
    finally: srv.shutdown(); srv.server_close()
