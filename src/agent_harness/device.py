"""Android device backend for reference-app audits (P4.5, ADR-0011): Maestro `maestro mcp` over stdio for screen reads, adb for actions.

Screen reads use only Maestro's `inspect_screen` (allowlisted): its `run` tool executes arbitrary flows (scripts, permission
grants) and its cloud tools upload app binaries. Taps, keys, text and launches go through adb with validated arguments.
Ownership: the MCP SDK starts `maestro mcp` in its own process group and kills only that group. On the device, Maestro's
driver (dev.mobile.maestro) is stopped only when this backend started it; any other automation holding the device is reported
as DEVICE_BUSY, never terminated. A run-owned lease (flock, released by the OS if the process dies) serializes device use.
Normalization follows App Factory's android-screen.mjs `flatten` (krish-dabhi45/app-factory f309cf0, MIT)."""
import asyncio, hashlib, json, os, re, shutil, time
from pathlib import Path
from .execution import lock_exclusive

MAESTRO_VERSION = '2.11.0'
SDK = Path(os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT') or Path.home()/'Android'/'Sdk')
ADB = shutil.which('adb') or str(SDK/'platform-tools'/'adb')
# App Factory's pinned copy (pipeline.mjs maestro-install); an operator path overrides it.
MAESTRO_BIN = os.environ.get('AGENT_HARNESS_MAESTRO') or str(Path(os.environ.get('APP_FACTORY_HOME') or Path.home()/'.app-factory')/f'maestro-{MAESTRO_VERSION}'/'bin'/'maestro')
DRIVER = 'dev.mobile.maestro'
FOREIGN = ('com.mobilenext.mobilecli.DeviceServer', 'uiautomator')  # other UiAutomation holders: reported, never stopped

def host_maestro_clients():
    """Pids of processes on this machine whose command line names Maestro (a client that may own the on-device driver)."""
    out = []
    for p in Path('/proc').iterdir():
        if p.name.isdigit() and int(p.name) != os.getpid():
            try: cmd = (p/'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace').lower()
            except OSError: continue
            if 'maestro' in cmd: out.append(int(p.name))
    return out
TEXT_OK = re.compile(r'^[A-Za-z0-9 ._@-]{1,64}$')  # adb `input text` goes through the device shell: no metacharacters
ROUTE_OK = re.compile(r'/[A-Za-z0-9_./-]{0,63}')  # same reason: a launch route reaches the device shell
PACKAGE = re.compile(r'[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+')
KEYS = {'back': 'KEYCODE_BACK', 'enter': 'KEYCODE_ENTER'}
# In-app ad units (native ads in lists): marked by ad-SDK resource ids or ad labels. An element that is one, or contains one
# (the ad's card), is never tapped (found on a live third-party audit, ADR-0015).
AD_RID = re.compile(r'(?:^|[:/_])(?:ad|ads|native_?ad|nativead|adview|ad_?view|ad_?choices|adchoices|max_platform_native|admob|applovin|sponsored)(?:_|$)', re.I)
AD_TEXT = re.compile(r'^\W*(?:ad|ads|sponsored|promoted|adchoices|install|install now|get the app|download|download now)\W*$', re.I)
def ad_element(e, els):
    marked = lambda x: bool(AD_RID.search(x.get('rid') or '') or AD_TEXT.match(x.get('text') or ''))
    if marked(e): return True
    x1, y1, x2, y2 = e.get('bounds') or (0, 0, 0, 0)
    area = lambda b: max(0, b[2]-b[0])*max(0, b[3]-b[1])
    screen = max((area(o['bounds']) for o in els if o.get('bounds')), default=0)
    if area((x1, y1, x2, y2)) > 0.5*screen: return False  # a screen-sized container holding an ad card is not the ad
    return any(marked(o) for o in els if o is not e and (b := o.get('bounds')) and x1 <= b[0] and y1 <= b[1] and b[2] <= x2 and b[3] <= y2)

def opaque_surface(e, els):
    """An unlabelled control covering most of the screen with no labelled content inside: what a tap does cannot be known
    from the screen (overlays, ads, media); the explorer does not tap it blind."""
    if e.get('text') or e.get('label'): return False
    area = lambda b: max(0, b[2]-b[0])*max(0, b[3]-b[1])
    b = e.get('bounds') or (0, 0, 0, 0); screen = max((area(o['bounds']) for o in els if o.get('bounds')), default=0)
    inside = [o for o in els if o is not e and (c := o.get('bounds')) and b[0] <= c[0] and b[1] <= c[1] and c[2] <= b[2] and c[3] <= b[3] and (o.get('text') or o.get('label'))]
    return screen > 0 and area(b) >= 0.5*screen and not inside

# Full-screen ad SDK activities run inside the audited package but are not the app (found on a live audit, ADR-0015):
# never recorded, screenshotted, tapped or typed into; only the system Back key is sent to them.
AD_ACTIVITY = re.compile(r'(?:^|[/.])(?:com\.applovin|com\.google\.android\.gms\.ads|com\.facebook\.ads|com\.unity3d\.(?:ads|services)|com\.ironsource|'
                         r'com\.vungle|com\.mbridge|com\.bytedance\.sdk\.openadsdk|com\.inmobi|com\.chartboost|com\.adcolony|com\.startapp|com\.yandex\.mobile\.ads)\.')
DEAD = re.compile(r'Device server died|did not start up in time|UNAVAILABLE|instrumentation could not be initialized|already registered|Connection refused', re.I)
READ_TIMEOUT, ACTION_TIMEOUT, COLD_TIMEOUT = 20, 15, 120
RECONNECT_WAIT = 300  # ADR-0017 live (CPH2471): the USB link dropped and came back within minutes; the run waits, it does not stop

class DeviceError(Exception):
    def __init__(self, code, msg): super().__init__(msg); self.code = code

def maestro_env():
    env = {**os.environ, 'MAESTRO_CLI_NO_ANALYTICS': '1', 'MAESTRO_CLI_ANALYSIS_NOTIFICATION_DISABLED': 'true'}
    java = os.environ.get('JAVA_HOME') or next((str(p) for p in (Path.home()/'.local'/'jdk-17',) if p.is_dir()), None)
    if java: env['JAVA_HOME'] = java; env['PATH'] = f'{java}/bin{os.pathsep}{env["PATH"]}'
    env['PATH'] = f'{Path(ADB).parent}{os.pathsep}{env["PATH"]}'
    return env

# ───────────── normalization (App Factory flatten, kept structured) ─────────────
def _owners(n, acc):
    if ':id/' in (n.get('rid') or ''): acc.add(n['rid'].split(':id/')[0])
    for c in n.get('c') or (): _owners(c, acc)
    return acc

def elements(hierarchy, package=None):
    """Maestro inspect_screen JSON -> elements with something to read or act on. Bounds are device pixels.
    With package: only windows that app owns (the root's children are windows; one whose resource ids name another
    package, e.g. the keyboard, launcher or status bar, is dropped; id-less windows such as Flutter's are kept).
    Occlusion: a clickable view drawn later (after the element's subtree, so not an ancestor or child) consumes touches
    where it overlaps. A fully covered element is flagged 'covered' (its 'covered_by' named); a partly covered one keeps
    its bounds but its tap point 'at' moves to the centre of its largest uncovered band ('partly_covered')."""
    out, touch, order = [], [], [0]
    def walk(n):
        i = order[0]; order[0] += 1
        b = re.match(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]', n.get('b') or '')
        rid = n.get('rid') or ''
        said = {k: n[s] for k, s in (('text', 'txt'), ('label', 'a11y'), ('hint', 'hint'), ('value', 'val')) if n.get(s)}
        # 'focused' is left out: focus moves on its own and is not part of a state
        flags = [k for k in ('clickable', 'checked', 'selected', 'scroll') if n.get(k)] + (['disabled'] if n.get('enabled') is False else [])
        e = None
        if b:
            x1, y1, x2, y2 = (max(0, v) if i < 2 else v for i, v in enumerate(map(int, b.groups())))  # partly off-screen: the visible part
            chrome = rid.startswith('com.android.systemui:id/') and not n.get('txt') and not n.get('a11y')
            if x2 > x1 and y2 > y1 and not chrome and (said or flags or rid):
                if n.get('clickable'): touch.append((i, (x1, y1, x2, y2), n.get('txt') or n.get('a11y') or ''))  # '' = unlabelled: ids and class names are never presented as visible text
                if said or flags:
                    e = {'ref': f'e{len(out)+1}', 'cls': (n.get('cls') or 'View').rsplit('.', 1)[-1], 'rid': rid, **said, 'flags': flags,
                         'bounds': [x1, y1, x2, y2], 'at': [(x1+x2)//2, (y1+y2)//2], '_i': i}
                    out.append(e)
        for c in n.get('c') or (): walk(c)
        if e: e['_end'] = order[0]
    for root in hierarchy.get('elements') or ():
        for w in (root.get('c') or () if package and not root.get('b') else (root,)):
            if not package or _owners(w, set()) <= {'android', package}: walk(w)
    for e in out:
        _occlude(e, [(r, name) for j, r, name in touch if j >= e['_end'] and r[0] < e['bounds'][2] and r[2] > e['bounds'][0] and r[1] < e['bounds'][3] and r[3] > e['bounds'][1]])
        del e['_i'], e['_end']
    return out

MIN_BAND = 12  # px: a visible sliver narrower than this is not a reliable tap target

def _occlude(e, over):
    """Uncovered part of e given overlapping touch-consuming views drawn on top of it."""
    if not over: return
    x1, y1, x2, y2 = e['bounds']
    def free(lo, hi, cuts):
        spans = [(lo, hi)]
        for a, b in cuts: spans = [s for p, q in spans for s in ((p, min(q, a)), (max(p, b), q)) if s[1]-s[0] >= MIN_BAND]
        return max(spans, key=lambda s: s[1]-s[0], default=None)
    rows = free(y1, y2, [(r[1], r[3]) for r, _ in over if r[0] <= x1 and r[2] >= x2])   # views spanning the full width cut rows
    cols = free(x1, x2, [(r[0], r[2]) for r, _ in over if r[1] <= y1 and r[3] >= y2])   # views spanning the full height cut columns
    at = None
    if rows and cols: at = [(cols[0]+cols[1])//2, (rows[0]+rows[1])//2]
    # shortcut: a view covering only a corner is handled by checking the chosen point; exact free-region search waits for evidence of need
    if at and any(r[0] <= at[0] < r[2] and r[1] <= at[1] < r[3] for r, _ in over): at = None
    if at is None: e['flags'].append('covered'); e['covered_by'] = over[-1][1]
    elif at != e['at']: e['flags'].append('partly_covered'); e['at'] = at

def element_key(e):
    """Identity of an element across observations: id, else label, else (for actionable ones) text; never coordinates."""
    name = e['rid'] or e.get('label') or (e.get('text') if 'clickable' in e['flags'] or e['cls'].endswith('EditText') else '') or ''
    return f"{e['cls']}|{name}"

def signature(focus, els):
    """Content-free state identity (DroidBot's view-signature idea): window plus the set of element identities and their
    enabled/checked flags. Free text of unnamed labels is excluded, so clocks and counters do not create new states;
    repeated rows collapse (set semantics).
    ADR-0016 M4: content inside a scrolling container counts by resource id only, so scroll positions and changing data in
    a feed (card labels, counters) stay one state; fixed chrome keeps its full identity, and a selected tab is part of it."""
    els = [e for e in els if not e['rid'].startswith('com.android.systemui')]
    scrolls = [e for e in els if 'scroll' in e['flags'] and 'bounds' in e]
    def scrolled(e):
        b = e.get('bounds')
        return b is not None and any(s is not e and s['bounds'][0] <= b[0] and s['bounds'][1] <= b[1] and b[2] <= s['bounds'][2] and b[3] <= s['bounds'][3] for s in scrolls)
    parts = set()
    for e in els:
        key = (f"{e['cls']}|{e['rid']}" if e['rid'] else None) if scrolled(e) else element_key(e)
        if key: parts.add(f"{key}|{'d' if 'disabled' in e['flags'] else ''}{'c' if 'checked' in e['flags'] else ''}{'s' if 'selected' in e['flags'] else ''}")
    return hashlib.sha256(json.dumps([focus, sorted(parts)]).encode()).hexdigest()[:16]

def compact(els):
    """One line per element for a model (App Factory's line format, with refs)."""
    def line(e):
        said = ' '.join(f'{k}={json.dumps(e[k], ensure_ascii=False)}' for k in ('text', 'label', 'hint', 'value') if e.get(k))
        rid = f' id={e["rid"].split(":id/")[-1]}' if e['rid'] else ''
        return f"{e['ref']} {e['cls']} {said}{rid} at={e['at'][0]},{e['at'][1]}{''.join(f' [{f}]' for f in e['flags'])}".replace('  ', ' ')
    return '\n'.join(map(line, els))

def parse_focus(text):
    m = re.search(r'mCurrentFocus=Window\{\S+ \S+ ([^\s/}]+)(?:/([^\s}]+))?\}', text)
    if not m: return None, None
    pkg, act = m.group(1), m.group(2)
    return (pkg, act.rsplit('.', 1)[-1]) if act else (None, pkg)  # no '/': a system window (e.g. NotificationShade)

# ───────────── lease ─────────────
def build_tool(name, sdk=None):
    """[path] of the SDK build tool `name` in the newest build-tools version that has it (numeric order: 35.0.0 after 9.0.0),
    with the platform's executable suffix (Windows: aapt2.exe, d8.bat)."""
    ver = lambda p: tuple(int(x) if x.isdigit() else -1 for x in re.split(r'[.-]', p.parent.name))
    found = [p for ext in ('', '.exe', '.bat') for p in Path(sdk or SDK).glob(f'build-tools/*/{name}{ext}') if p.is_file()]
    return sorted(found, key=ver)[-1:]

class Lease:
    """Exclusive, run-owned claim on one device serial. flock/msvcrt lock: released by the OS when the holder dies (no stale lease)."""
    def __init__(self, directory, serial, owner):
        self.path = Path(directory)/f'{re.sub(r"[^A-Za-z0-9._-]", "_", serial)}.lease'; self.owner = owner; self.fd = None
    def acquire(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try: lock_exclusive(fd)
        except BlockingIOError:
            try: held = os.read(fd, 4096).decode(errors='replace')
            except OSError: held = ''  # Windows: the holder's locked byte cannot be read
            os.close(fd)
            raise DeviceError('DEVICE_BUSY', f'device is leased by another run: {held or "unknown holder"}') from None
        os.ftruncate(fd, 0); os.write(fd, json.dumps({**self.owner, 'pid': os.getpid(), 'since': time.time()}).encode()); self.fd = fd
    def release(self):
        if self.fd is not None:
            try: os.ftruncate(self.fd, 0)
            finally: os.close(self.fd); self.fd = None  # closing the fd releases the lock

# ───────────── device ─────────────
def crashes(log, package):
    """Crashes of `package` in `logcat -b crash` text: [{'key', 'at', 'exception', 'frame'}], oldest first. Only the given
    package's own crash records are read (ADR-0016 live: the app crashed on start and the model saw only another app)."""
    out, lines = [], log.splitlines()
    for i, l in enumerate(lines):
        m = re.search(r'^(\S+ \S+)\s+(\d+).*AndroidRuntime: Process: ' + re.escape(package) + r', PID: (\d+)', l)
        if not m: continue
        body = [x.split('AndroidRuntime: ', 1)[-1].strip() for x in lines[i+1:i+60] if f' {m.group(3)} ' in x and 'AndroidRuntime: ' in x]
        exc = [b for b in body if not b.startswith('at ') and not b.startswith('...')]
        frame = next((b for b in body if b.startswith('at ' + package)), None)
        cause = [b for b in exc if b.startswith('Caused by:')]
        out.append({'key': f'{m.group(1)}/{m.group(3)}', 'at': m.group(1), 'exception': (cause[-1] if cause else exc[0] if exc else 'unknown')[:300], 'frame': frame})
    return out

class AndroidDevice:
    """One authorized app on one leased device. Every read returns an observation id; actions name the observation they
    were chosen from, and a target that has moved or vanished since is rejected (STALE_ELEMENT) rather than guessed."""
    def __init__(self, serial, package, lease_dir, owner, *, max_restarts=3, adb=ADB, maestro=MAESTRO_BIN):
        # both reach the device shell or adb argv: strict formats, no quoting games
        if not PACKAGE.fullmatch(package): raise DeviceError('INVALID_ARGUMENT', f'not an Android package name: {package!r}')
        if not re.fullmatch(r'[A-Za-z0-9._:-]{1,64}', serial): raise DeviceError('INVALID_ARGUMENT', f'not an adb serial: {serial!r}')
        self.serial, self.package, self.adb, self.maestro = serial, package, adb, maestro
        if lease_dir is None:  # machine-wide, so runs of any workspace or state directory exclude each other
            from .ide import state_home
            lease_dir = state_home()/'device-leases'
        self.lease = Lease(lease_dir, serial, {'serial': serial, **owner})
        self.session = self._task = self._stop = None; self._lock = asyncio.Lock()
        self.max_restarts, self.restarts, self.driver_pid, self.boot_id = max_restarts, 0, None, None
        self.last = None  # latest observation
        self.stats = {'reads': 0, 'read_ms': 0.0, 'actions': 0, 'cold_ms': None, 'restarts': 0}

    async def _adb(self, *args, timeout=ACTION_TIMEOUT, check=True, merge=False):
        p = await asyncio.create_subprocess_exec(self.adb, '-s', self.serial, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            async with asyncio.timeout(timeout): out, err = await p.communicate()
        except BaseException as e:  # timeout or cancellation: our own adb client process only
            if p.returncode is None: p.kill(); await p.wait()
            if isinstance(e, TimeoutError): raise DeviceError('TIMEOUT', f'adb {args[0]} did not finish within {timeout}s') from None
            raise
        if check and p.returncode: raise DeviceError('UNAVAILABLE', f'adb {args[0]} failed: {(err or out).decode(errors="replace").strip()[:300]}')
        return out + err if merge else out  # merge: adb install reports its failure reason on stderr (ADR-0017, CPH2471)

    async def _sh(self, cmd, **kw): return (await self._adb('shell', cmd, **kw)).decode(errors='replace')

    async def open(self):
        if not Path(self.maestro).is_file(): raise DeviceError('DEPENDENCY_MISSING', f'Maestro {MAESTRO_VERSION} not found at {self.maestro} (set AGENT_HARNESS_MAESTRO)')
        self.lease.acquire()
        try:
            state = (await self._adb('get-state', check=False, timeout=10)).decode().strip()
            if state != 'device': raise DeviceError('UNAVAILABLE', f'device {self.serial} is not connected (adb state: {state or "absent"})')
            self.boot_id = (await self._sh('cat /proc/sys/kernel/random/boot_id')).strip()
            # not installed yet is allowed (device_install may install it); launching it then reports NOT_FOUND
            self.device_build = (await self._sh('getprop ro.build.fingerprint')).strip()
            # display geometry for design measurements in dp (ADR-0016 M4): the override value wins over the physical one
            size, dens = await self._sh('wm size', check=False), await self._sh('wm density', check=False)
            wh, dpi = re.findall(r'(\d+)x(\d+)', size), re.findall(r'(\d+)', dens)
            self.display = {'width_px': int(wh[-1][0]), 'height_px': int(wh[-1][1]), 'density_dpi': int(dpi[-1])} if wh and dpi else None
            self.installed = (await self._sh(f'pm path {self.package}', check=False)).startswith('package:')
            self.app_version = re.findall(r'(versionCode=\S+|lastUpdateTime=[^\n]+)', await self._sh(f'dumpsys package {self.package}'))[:2]
            await self._refuse_foreign(driver_too=True)
            # ADR-0017 live: a run opened on a sleeping phone; wake it and dismiss a non-secure lock (a PIN/pattern is never bypassed)
            await self._sh('input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; cmd statusbar collapse', check=False)
        except BaseException: self.lease.release(); raise
        return self

    async def use(self, package):
        """Point this connection (one device lease) at another granted app; an observation of the previous app is not
        acted on. The grant check is the caller's (Tools: the operator's app list)."""
        if not PACKAGE.fullmatch(package): raise DeviceError('INVALID_ARGUMENT', f'not an Android package name: {package!r}')
        if package == self.package: return self
        self.package, self.last = package, None
        self.installed = (await self._sh(f'pm path {package}', check=False)).startswith('package:')
        self.app_version = re.findall(r'(versionCode=\S+|lastUpdateTime=[^\n]+)', await self._sh(f'dumpsys package {package}'))[:2]
        return self

    async def _refuse_foreign(self, driver_too):
        """DEVICE_BUSY when another automation process holds the device's UiAutomation; never terminates one with an owner."""
        procs = await self._sh('ps -A -o PID,ARGS', check=False)
        busy = [n for n in FOREIGN if re.search(rf'\b{re.escape(n)}\b', procs)]
        pid = next((l.split()[0] for l in procs.splitlines() if l.split()[1:2] == [DRIVER]), None)
        if driver_too and pid and pid != self.driver_pid:
            # ADR-0017 live: a USB drop left a run's Maestro driver on the phone; with this run holding the device lease and
            # no Maestro client on this machine it has no owner, and it blocked every later run. Only then is it stopped.
            if not host_maestro_clients(): await self._sh(f'am force-stop {DRIVER}', check=False); pid = None
            else: busy.append(f'{DRIVER} (pid {pid}, not started by this run)')
        if busy: raise DeviceError('DEVICE_BUSY', f'other automation holds {self.serial}: {", ".join(busy)}. Stop it, or wait for its owner to finish.')
        return pid

    async def _hold(self, ready, stop):
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client, StdioServerParameters
        try:
            with open(os.devnull, 'w') as log:
                async with stdio_client(StdioServerParameters(command=self.maestro, args=['mcp', '--no-viewer'], env=maestro_env()), errlog=log) as (r, w), ClientSession(r, w) as s:
                    await s.initialize()
                    if 'inspect_screen' not in {t.name for t in (await s.list_tools()).tools}: raise DeviceError('UNSUPPORTED', 'maestro mcp does not offer inspect_screen')
                    self.session = s; ready.set_result(None); await stop.wait()
        except BaseException as e:
            if not ready.done(): ready.set_exception(e if isinstance(e, Exception) else ConnectionError(type(e).__name__))
            if not isinstance(e, Exception): raise
        finally: self.session = None

    async def _connect(self):
        if self.session is not None and self._task and not self._task.done(): return
        ready, self._stop = asyncio.get_running_loop().create_future(), asyncio.Event()
        self._task = asyncio.create_task(self._hold(ready, self._stop)); await ready

    async def _drop(self):
        if self._task:
            self._stop.set()
            try: await asyncio.wait_for(self._task, 10)
            except Exception: self._task.cancel()
        self.session = self._task = None

    async def _inspect(self):
        t0 = time.monotonic(); cold = self.session is None
        async with asyncio.timeout(COLD_TIMEOUT if cold else READ_TIMEOUT):
            await self._connect()
            r = await self.session.call_tool('inspect_screen', {'device_id': self.serial})
        text = ''.join(getattr(c, 'text', '') for c in r.content)
        if r.is_error or not text.startswith('{'): return None, text
        if cold:
            self.stats['cold_ms'] = round((time.monotonic()-t0)*1000)
            if self.driver_pid is None: self.driver_pid = await self._refuse_foreign(driver_too=False)  # the driver this run started
        return json.loads(text), None

    async def observe(self, screenshot=False):
        """Read the screen. Recovers a dead driver this run owns (bounded); returns the observation dict."""
        async with self._lock:
            t0 = time.monotonic()
            try: h, err = await self._inspect()
            except TimeoutError: h, err = None, 'Device server died: inspect_screen timed out'
            if h is None and DEAD.search(err or '') and await self._reconnected():
                await self._drop(); self.driver_pid = None  # the old driver went with the link; this run starts a new one
                try: h, err = await self._inspect()
                except TimeoutError: h, err = None, 'inspect_screen timed out after the device reconnected'
            if h is None and DEAD.search(err or ''):
                if self.restarts >= self.max_restarts: raise DeviceError('UNAVAILABLE', f'Maestro driver failed {self.restarts+1} times; recovery budget exhausted: {err[:200]}')
                self.restarts += 1; self.stats['restarts'] += 1
                await self._drop()
                pid = await self._refuse_foreign(driver_too=False)
                if pid and pid != self.driver_pid: raise DeviceError('DEVICE_BUSY', f'{DRIVER} pid {pid} was not started by this run; not stopping it')
                if pid: await self._sh(f'am force-stop {DRIVER}', check=False)
                self.driver_pid = None
                try: h, err = await self._inspect()
                except TimeoutError: h, err = None, 'inspect_screen timed out after restart'
            if h is None: raise DeviceError('UNAVAILABLE', f'screen read failed: {(err or "")[:300]}')
            # one round trip: the stale-target check (boot id) and the foreground window. `displays` only: plain `dumpsys window`
            # starts with the LAST ANR snapshot (live CPH2471: an old ANR of another app reported it as the foreground for hours)
            q = 'cat /proc/sys/kernel/random/boot_id; dumpsys window displays | grep -m1 mCurrentFocus'
            try: out = await self._sh(q, check=False)
            except DeviceError as e:  # read-only: one retry (a busy emulator can stall one adb call); actions are never retried
                if e.code != 'TIMEOUT': raise
                out = await self._sh(q, check=False, timeout=ACTION_TIMEOUT*2)
            boot, _, win = out.partition('\n')
            if boot.strip() != self.boot_id: raise DeviceError('STALE_TARGET', f'{self.serial} rebooted or was replaced since the lease (boot id changed)')
            focus = parse_focus(win)
            els = elements(h, self.package)
            full = re.search(r'/([^\s}]+)\}', win)  # the full activity class (focus keeps the short name for states)
            obs = {'id': hashlib.sha256(f'{time.monotonic_ns()}{self.serial}'.encode()).hexdigest()[:12], 'ts': time.time(), 'package': focus[0], 'activity': focus[1],
                   'activity_class': full.group(1) if full else None,
                   'elements': els, 'state': signature(focus, els), 'raw': h, 'mono': time.monotonic()}
            if screenshot: obs['png'] = await self._adb('exec-out', 'screencap', '-p', timeout=30)
            self.stats['reads'] += 1; self.stats['read_ms'] += (time.monotonic()-t0)*1000
            self.last = obs
            return obs

    def is_ad(self, obs): return bool(AD_ACTIVITY.search(obs.get('activity_class') or obs.get('activity') or ''))
    def in_app(self, obs): return obs['package'] == self.package and not self.is_ad(obs)

    async def crash(self):
        """The newest crash of the authorized app in the system crash log that was not reported yet, or None."""
        found = crashes(await self._sh('logcat -d -b crash', check=False), self.package)
        seen = self.__dict__.setdefault('_crashes_seen', set()); new = [c for c in found if c['key'] not in seen]
        seen.update(c['key'] for c in found)
        return new[-1] if new else None

    async def _act(self, obs_id, *cmd):
        if not self.last or self.last['id'] != obs_id: raise DeviceError('STALE_SCREEN', 'that observation is no longer current: observe the screen again')
        # Back is a system key: allowed over an ad or a system window (no package: lock screen, shade, system dialog), never another app
        if not self.in_app(self.last) and not ((self.is_ad(self.last) or not self.last['package']) and cmd[-1] == KEYS['back']): raise DeviceError('DENIED', f'the foreground app is {self.last["package"] or self.last["activity"]}, not the authorized {self.package}')
        await self._sh(' '.join(cmd)); self.stats['actions'] += 1; self.last = None

    async def resolve(self, obs_id, ref):
        """The element `ref` of observation obs_id, re-checked on a fresh read: the same element (by identity) at its current
        place; STALE_ELEMENT if it is gone or no longer enabled."""
        if not self.last or self.last['id'] != obs_id: raise DeviceError('STALE_SCREEN', 'that observation is no longer current: observe the screen again')
        old = next((e for e in self.last['elements'] if e['ref'] == ref), None)
        if not old: raise DeviceError('NOT_FOUND', f'no element {ref} in observation {obs_id}')
        if time.monotonic()-self.last['mono'] < 1.0: return obs_id, old  # just read: no re-read needed
        fresh = await self.observe()
        same = [e for e in fresh['elements'] if element_key(e) == element_key(old)]
        e = min(same, key=lambda e: abs(e['at'][0]-old['at'][0])+abs(e['at'][1]-old['at'][1]), default=None)
        if not e or 'disabled' in e['flags']: raise DeviceError('STALE_ELEMENT', f'{ref} ({element_key(old)}) is no longer on screen or enabled')
        return fresh['id'], e

    async def tap(self, obs_id, ref):
        obs_id, e = await self.resolve(obs_id, ref)
        if ad_element(e, self.last['elements'] if self.last else []): raise DeviceError('DENIED', 'that element is advertising content; ads are never tapped')
        await self._act(obs_id, 'input', 'tap', str(e['at'][0]), str(e['at'][1])); return e

    async def type_text(self, obs_id, ref, text):
        """Focus the field, clear it, type text (validated charset: adb input runs through the device shell)."""
        if not TEXT_OK.fullmatch(text): raise DeviceError('INVALID_ARGUMENT', 'text: 1-64 characters from A-Z a-z 0-9 space . _ @ -')
        obs_id, e = await self.resolve(obs_id, ref)
        x, y = e['at']
        # BACK while the keyboard is shown only hides it, so later taps are not covered by it
        await self._act(obs_id, f'input tap {x} {y} && input keyevent KEYCODE_MOVE_END {" ".join(["KEYCODE_DEL"]*64)} && input text {text.replace(" ", "%s")}; '
                                'if dumpsys input_method | grep -q mInputShown=true; then input keyevent KEYCODE_BACK; fi')
        return e

    async def key(self, obs_id, name):
        if name not in KEYS: raise DeviceError('INVALID_ARGUMENT', f'key must be one of {sorted(KEYS)}')
        await self._act(obs_id, 'input', 'keyevent', KEYS[name])

    async def scroll(self, obs_id, ref):
        obs_id, e = await self.resolve(obs_id, ref)
        x1, y1, x2, y2 = e['bounds']; x = (x1+x2)//2
        await self._act(obs_id, 'input', 'swipe', str(x), str(y2-(y2-y1)//5), str(x), str(y1+(y2-y1)//5), '400')

    async def install(self, apk, clean=False):
        """Install a build of the granted app only: the APK's package name (read with aapt2) must equal the grant's.
        Plain `adb install -r` (an update: app data kept): no runtime permissions granted (-g), no downgrade (-d), no test-only
        flag override. clean=True uninstalls first (app data LOST); only the operator-approved device_clean_install passes it."""
        aapt2 = build_tool('aapt2')
        if not aapt2: raise DeviceError('DEPENDENCY_MISSING', f'aapt2 not found under {SDK}/build-tools; cannot verify the APK before installing')
        p = await asyncio.create_subprocess_exec(str(aapt2[-1]), 'dump', 'packagename', str(apk), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(p.communicate(), 60)
        name = out.decode(errors='replace').strip()
        if p.returncode or name != self.package: raise DeviceError('DENIED', f'{Path(apk).name} is package {name or "unknown"} ({err.decode(errors="replace").strip()[:120]}); the grant covers only {self.package}')
        note = ''
        if clean:
            await self._adb('uninstall', self.package, timeout=60, check=False)
            note = 'clean install approved by the operator: the previous build was uninstalled and its app data cleared'
        r = (await self._adb('install', '-r', str(apk), timeout=180, check=False, merge=True)).decode(errors='replace')
        if 'INSTALL_FAILED_UPDATE_INCOMPATIBLE' in r:
            # ADR-0017: never uninstall on our own (ADR-0016's automatic reinstall wiped app data and hid the real defect, a
            # keystore regenerated on every build). The update is refused and the cause reported.
            raise DeviceError('SIGNATURE_MISMATCH', 'the installed build is signed with another key, so this update was NOT installed; app data is untouched. '
                              'Sign every build with one debug keystore kept outside the build output (never regenerate it per build). '
                              'Replacing the installed build (its data is lost) needs the operator: device_clean_install, approved per call.')
        if 'Success' not in r: raise DeviceError('CONFLICT' if 'INSTALL_FAILED' in r else 'UNAVAILABLE', f'install failed: {r.strip()[-300:]}')
        self.signing_note = note
        self.app_version = re.findall(r'(versionCode=\S+|lastUpdateTime=[^\n]+)', await self._sh(f'dumpsys package {self.package}'))[:2]
        self.stats['actions'] += 1; self.last = None
        return self.app_version

    async def environment(self):
        """ADR-0018 §7: the rendering environment measured from the device (never assumed): display px and dpi, font scale,
        animator scale (0 = reduce motion), night mode, enabled accessibility services and the system bar frames in px."""
        out = await self._sh('settings get system font_scale; settings get global animator_duration_scale; cmd uimode night; '
                             'settings get secure enabled_accessibility_services; dumpsys window displays | grep "InsetsSource type="', check=False)
        lines = out.splitlines() + [''] * 4
        num = lambda s: float(s) if re.fullmatch(r'\d+(?:\.\d+)?', s.strip()) else None
        bars = {}
        for kind, *b in re.findall(r'InsetsSource type=(?:ITYPE_)?(STATUS_BAR|NAVIGATION_BAR|statusBars|navigationBars)\S* frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\] visible=true', out):
            bars.setdefault('status' if kind.lower().startswith('status') else 'navigation', [int(v) for v in b])
        return {**(self.display or {}), 'font_scale': num(lines[0]), 'animator_scale': num(lines[1]), 'night': (re.search(r'Night mode: (\w+)', lines[2]) or [None, None])[1],
                'a11y_services': [s for s in lines[3].strip().split(':') if s and s != 'null'], 'bars_px': bars}

    async def screenshot(self): return await self._adb('exec-out', 'screencap', '-p', timeout=30)

    async def clear_data(self):
        """`pm clear` of the granted package: its data on the device is lost. Only the operator's audit flag reaches this."""
        r = await self._sh(f'pm clear {self.package}', check=False)
        # some OEM builds refuse it over adb (CPH2471, ADR-0015); the audit stops rather than call kept data a first launch
        if 'Success' not in r: raise DeviceError('UNAVAILABLE', f'pm clear {self.package} was refused ({r.strip()[:120]}): this device does not let adb clear app data, so a first launch cannot be audited here (an emulator allows it)')
        self.stats['actions'] += 1; self.last = None

    async def recover_back(self):
        """Back while another app is in front (the explorer leaving a foreign screen it reached); no observation check."""
        await self._sh('input keyevent KEYCODE_BACK'); self.stats['actions'] += 1; self.last = None

    async def _reconnected(self, wait=None):
        """False while the device stays connected (a driver failure is the driver's). After a dropped link: wait for it (bounded),
        wake the screen and dismiss a non-secure lock, then True; UNAVAILABLE if it does not come back."""
        if (await self._adb('get-state', check=False, timeout=10)).decode().strip() == 'device': return False
        end = time.monotonic() + (RECONNECT_WAIT if wait is None else wait)
        while time.monotonic() < end:
            await asyncio.sleep(3)
            if (await self._adb('get-state', check=False, timeout=10)).decode().strip() == 'device':
                await self._sh('input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; cmd statusbar collapse', check=False)
                return True
        raise DeviceError('UNAVAILABLE', f'device {self.serial} disconnected and did not come back within {RECONNECT_WAIT if wait is None else wait}s: check its USB cable and mode')

    async def installed_build(self):
        """SHA-256 of the installed APK as the device holds it (an `adb install` of one APK stores the same bytes as base.apk),
        or None for split or unreadable installs. Identifies the build after a harness restart, when no install ran yet."""
        out = await self._sh(f'pm path {self.package}', check=False)
        paths = [x.split(':', 1)[1].strip() for x in out.splitlines() if x.startswith('package:')]
        if len(paths) != 1 or not re.fullmatch(r'[\w./=~+-]+', paths[0]): return None
        h = (await self._sh(f'sha256sum {paths[0]}', check=False)).split()
        return h[0] if h and re.fullmatch(r'[0-9a-f]{64}', h[0]) else None

    async def launch(self, restart=False, route=None):
        """Start the authorized app's launcher activity (force-stopping it first when restart). route: the Flutter initial
        route (intent extra "route", read by FlutterActivity), so a prototype opens directly on one screen state."""
        act = (await self._sh(f'cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {self.package}')).strip().splitlines()[-1]
        if not act.startswith(self.package + '/'): raise DeviceError('NOT_FOUND', f'{self.package} has no launcher activity')
        if route is not None and not ROUTE_OK.fullmatch(route): raise DeviceError('INVALID_ARGUMENT', f'route {route!r}: "/" then letters, digits, _ . / - (at most 64)')
        if restart or route is not None: await self._sh(f'am force-stop {self.package}')  # an initial route applies only to a new activity
        # A sleeping or swipe-locked screen hides the app (found live, ADR-0015). Wake it and dismiss a non-secure lock and
        # the notification shade; a PIN/pattern lock is never bypassed (its prompt stays and the app is reported not in front).
        await self._sh('input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; cmd statusbar collapse', check=False)
        await self._sh(f'am start -W -n {act}' + (f' --es route {route}' if route else ''), timeout=60); self.stats['actions'] += 1; self.last = None

    async def close(self):
        try:
            await self._drop()
            if self.driver_pid:  # stop the driver only if it is still the one this run started
                procs = await self._sh('ps -A -o PID,ARGS', check=False)
                if any(l.split()[:2] == [self.driver_pid, DRIVER] for l in procs.splitlines()): await self._sh(f'am force-stop {DRIVER}', check=False)
        except Exception: pass
        finally: self.lease.release()
