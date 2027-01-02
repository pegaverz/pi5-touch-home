#!/usr/bin/env python3
"""Pi5 Touch Home – gyors, tartós csatorna az Android billentyűeseményekhez.

A root segédből (pi5-touch-home-root waydroid-back) hívva egy tartós
lxc-attach munkameneten és 0600-s root Unix socketen át küldi a
KEYCODE_BACK (4) eseményt (/system/bin/cmd input keyevent 4), így nincs
ismételt Python/waydroid-CLI/lxc-attach indítási késés.

Ugyanez a héj szolgálja ki a teljes képernyő figyelést (pi5-touch-home-root
waydroid-fswatch): amíg legalább egy figyelő kapcsolódik, lekérdezi, hogy az
előtérben lévő Android app elrejtette-e a rendszersávokat (immerzív / teljes
képernyős mód, pl. YouTube videó), és csak változáskor küld egy sort ("fs=1" /
"fs=0" / "fs=?"). Érintés, Vissza vagy változás után FS_POLL_S-enként kérdez,
nyugalomban FS_CALM_POLL_S-enként (`Pace`); hogy nyugalom van, azt a figyelő
mondja meg, e nélkül a sűrű lekérdezés marad. Figyelő nélkül nincs lekérdezés,
és a figyelés soha nem ébreszt fel fagyasztott (alvó) konténert.
"""
import functools
import re
try:
    import fcntl
except ImportError:
    fcntl = None
import os
import select
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time

LXC_DIR = "/var/lib/waydroid/lxc"
LXC_NAME = "waydroid"
KEYCODES = {"back": "4"}
MARKER = b"__PTH_OK__"
# A figyelés lekérdezései gyorsan fogyasztják az Android folyamatszámait; 65535 fölött a 32 bites
# médiafolyamatok beragadnak (lásd android_pid_limit a root segédben)
PID_LIMIT_CMD = "echo 65535 > /proc/sys/kernel/pid_max"


def limit_pids():
    """A konténer folyamat-névterének korlátja (belül a /proc/sys csak olvasható, ezért kívülről)."""
    rc, pid = _run(["lxc-info", "-P", LXC_DIR, "-n", LXC_NAME, "-pH"], 2.0)
    if rc != 0 or not pid.isdigit():
        return False
    return _run(["nsenter", "-t", pid, "-p", "--", "/bin/sh", "-c", PID_LIMIT_CMD], 2.0)[0] == 0


# Teljes képernyő figyelés: csak amíg előtérbeli Android-app figyelője kapcsolódik
FS_POLL_S = 0.25           # érintés vagy változás után
FS_CALM_POLL_S = 1.5       # nyugalomban: a magától véget érő videót is 2 mp-en belül észre kell venni
FS_ACTIVE_S = 4.0          # egy esemény után ennyi ideig sűrű
FS_QUERY_TIMEOUT_S = 2.0
# A szűrés itt, Pythonban történik: az Androidban minden grep / sed / awk külön folyamat lenne
DISPLAYS_QUERY = "dumpsys window displays 2>/dev/null"
WINDOW_QUERY = "dumpsys window %s 2>/dev/null"      # egyetlen ablak, a dumpsys-beli azonosítójával
WINDOWS_QUERY = "dumpsys window windows 2>/dev/null"
# Elakadt videódekóder figyelése (codec_heal.py): ritkán, és csak az előző lekérdezés óta érkezett
# MediaCodec-hibák közül; a teljes naplót nem olvassa
CODEC_POLL_S = 3.0
CODEC_LOOKBACK_S = 20.0
CODEC_QUERY_TIMEOUT_S = 2.0
CODEC_QUERY = (
    "set -- $(logcat -d -b main -v epoch -T %.3f -s MediaCodec:E 2>/dev/null | "
    "grep 'TIMED_OUT.*FLUSHING' | tail -n 1); "
    "[ -n \"$2\" ] && echo \"$1 $(tr '\\0' '\\n' < /proc/$2/cmdline 2>/dev/null | head -n 1)\""
)
# Ugyanakkor a lejátszók állapota: a beragadt médiafolyamat többnyire hibasor nélkül tölt a végtelenbe
MEDIA_QUERY = "dumpsys media_session 2>/dev/null"
MEDIA_PLAYING, MEDIA_BUFFERING = 3, 6    # android.media.session.PlaybackState
STALL_S = 12.0             # ennyi ideig álló pozíciójú töltés már gyanús
STALL_REPEAT_S = 60.0      # tartós töltésnél ennyi idő múlva jelez újra
# A mi elrejtésünk, csak a kézi teljes képernyő idejére. A Waydroid Androidja (13) pontosan ezt az értéket figyeli, egy
# appra szólót (`immersive.full=<csomag>`) nem ismer. Hogy melyik appé, azt a tulajdonság mondja meg; az az Android
# újraindulásával elvész, a beállítás nem: a root segéd ebből látja, hogy a talált érték már csak maradvány
IMMERSIVE_VALUE = "immersive.full=*"
IMMERSIVE_PROP = "waydroid.pth_immersive"
IMMERSIVE_WAIT_S = 0.7     # ennyit várunk, amíg az Android tényleg átrendezi a sávokat
IMMERSIVE_STEP_S = 0.03
BARS_QUERY = "dumpsys window displays 2>/dev/null | grep -E 'InsetsSource type=ITYPE_(STATUS|NAVIGATION)_BAR ' | head -n 2"
# Az értesítési panel és a gyorsbeállítás soha ne nyíljon le, és a felső sáv tartalma se látszódjon: ablakban a mi
# fejlécünk takarja, teljes képernyőn viszont a nulla magas sávból is az appra rajzolódna. Újra elküldve nem változtat semmit
PANEL_LOCK_CMD = ("cmd statusbar send-disable-flag statusbar-expansion clock system-icons notification-icons "
                  ">/dev/null 2>&1; cmd statusbar collapse >/dev/null 2>&1")
DRAWN_QUERY = ("dumpsys window windows 2>/dev/null | "
               "grep -E 'Window #|mCurrentFocus=|mDrawState=|mHasSurface=|mViewVisibility=|isReadyForDisplay'")
DRAWN_QUERY_TIMEOUT_S = 1.5
_PKG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_FS_RE = re.compile(r"\bmTopIsFullscreen=(true|false)\b")
_FORCE_RE = re.compile(r"\bmForceShowSystemBars=(true|false)\b")
_CUR_SZ_RE = re.compile(r"\bcur=(\d+)x(\d+)\b")
_FOCUS_PKG_RE = re.compile(r"mCurrentFocus=Window\{[^\}]*\s+([A-Za-z][A-Za-z0-9_.-]*)/")
_WIN_HDR_RE = re.compile(r"Window\s+#\d+\s+Window\{\S+\s+\S+\s+([^\}]+)\}")

# Időkorlátok: a kliens (12 mp) mindig tovább vár, mint a démon egy kérésre adott legrosszabb válaszideje
# (küldés + egy újraindított héjjal megismételt küldés), így nem küld kétszer Vissza-t.
SERVER_SEND_TIMEOUT_S = 1.5
CLIENT_TIMEOUT_S = 12.0
# A démon ennyi tétlenség után, vagy ha a konténer nem RUNNING, tisztán leáll
IDLE_EXIT_S = 300.0
STATE_CHECK_S = 5.0

if getattr(os, "geteuid", lambda: 1000)() != 0 and os.environ.get("PTH_TEST"):
    SOCK_PATH = os.environ.get("PTH_WD_SOCK", "/tmp/pth-wd-input.sock")  # noqa: S108  # csak PTH_TEST tesztmódban aktív  # nosec B108
    LOCK_PATH = os.environ.get("PTH_WD_LOCK", "/tmp/pth-wd-input.lock")  # noqa: S108  # csak PTH_TEST tesztmódban aktív  # nosec B108
    WD_LOCK_PATH = os.environ.get("PTH_WD_SHARED_LOCK", "/tmp/pth-waydroid.lock")  # noqa: S108  # csak PTH_TEST tesztmódban aktív  # nosec B108
    WD_AWAKE_PATH = os.environ.get("PTH_WD_AWAKE", "/tmp/pth-waydroid.awake")  # noqa: S108  # csak PTH_TEST tesztmódban aktív  # nosec B108
else:
    SOCK_PATH = "/run/pi5-touch-home-waydroid-input.sock"
    LOCK_PATH = "/run/pi5-touch-home-waydroid-input.lock"
    # A pi5-touch-home-root közös Waydroid zárja és ébresztési jelzője
    WD_LOCK_PATH = "/run/pi5-touch-home-waydroid.lock"
    WD_AWAKE_PATH = "/run/pi5-touch-home-waydroid.awake"


def _run(cmd, timeout=2.0):
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd, capture_output=True, text=True, timeout=timeout,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"},
        )
        return r.returncode, r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def container_state():
    rc, out = _run(["lxc-info", "-P", LXC_DIR, "-n", LXC_NAME, "-sH"], 2.0)
    return out.upper() if rc == 0 else "STOPPED"


CGROUP_DIR = f"/sys/fs/cgroup/lxc.payload.{LXC_NAME}"


def quick_state(cgroup=CGROUP_DIR):
    """Mint a container_state, de külön folyamat nélkül, a konténer cgroupjából; ha az nem olvasható, az lxc-info dönt."""
    try:
        with open(os.path.join(cgroup, "cgroup.events"), encoding="ascii") as f:
            ev = dict(ln.split(None, 1) for ln in f.read().splitlines())
        with open(os.path.join(cgroup, "cgroup.freeze"), encoding="ascii") as f:
            freeze = f.read().strip()
    except (OSError, ValueError):
        return container_state()
    if ev.get("populated") != "1" or freeze not in ("0", "1"):
        return container_state()
    return "FROZEN" if freeze == "1" or ev.get("frozen") == "1" else "RUNNING"


def _shared_lock(wait_s):
    """A root segéd közös Waydroid zárja (flock), legfeljebb wait_s várakozással.
    Visszaadja a nyitott fájlt (zárva tartva) vagy None-t, ha nem sikerült."""
    if fcntl is None:
        return None
    try:
        fd = os.open(WD_LOCK_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    except OSError:
        return None
    deadline = time.monotonic() + max(0.0, wait_s)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.monotonic() >= deadline:
                os.close(fd)
                return None
            time.sleep(0.05)


def _mark_awake():
    try:
        with open(WD_AWAKE_PATH, "a", encoding="utf-8"):
            pass
        os.utime(WD_AWAKE_PATH, None)
        os.chmod(WD_AWAKE_PATH, 0o644)
    except OSError:
        pass


def ensure_running():
    """Ha a konténer alszik (FROZEN), a közös zár alatt felébreszti. Igaz, ha RUNNING."""
    st = container_state()
    if st == "FROZEN":
        fd = _shared_lock(4.0)
        try:
            if container_state() == "FROZEN":
                _run(["lxc-unfreeze", "-P", LXC_DIR, "-n", LXC_NAME], 3.0)
            st = container_state()
        finally:
            if fd is not None:
                os.close(fd)
        if st == "RUNNING":
            _mark_awake()
    return st == "RUNNING"


def _attach_cmd(extra_args=()):
    return [
        "lxc-attach", "-P", LXC_DIR, "-n", LXC_NAME,
        "--clear-env", "--set-var", "PATH=/system/bin:/vendor/bin",
        "--", *extra_args,
    ]


def direct_keyevent(code):
    rc, _ = _run(_attach_cmd(["/system/bin/cmd", "input", "keyevent", str(code)]), 3.0)
    return rc == 0


def _spawn_shell(attach_argv=None):
    argv = attach_argv or _attach_cmd(["/system/bin/sh"])
    return subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"},
    )


def _run_in_shell(proc, command, timeout):
    """Parancs a tartós héjban; visszaadja a kimenetét a jelzőig (bytes), vagy None-t
    hiba / időtúllépés esetén (akkor a héjat újra kell indítani)."""
    if proc is None or proc.poll() is not None:
        return None
    cmd = f"{command}; echo {MARKER.decode()}\n".encode()
    try:
        proc.stdin.write(cmd)
        proc.stdin.flush()
    except OSError:
        return None
    fd = proc.stdout.fileno()
    buf = b""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = max(0.05, deadline - time.monotonic())
        r, _, _ = select.select([fd], [], [], rem)
        if not r:
            continue
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            return None
        if not chunk:
            return None
        buf += chunk
        i = buf.find(MARKER)
        if i >= 0:
            return buf[:i]
    return None


def _send_via_shell(proc, code, timeout=SERVER_SEND_TIMEOUT_S):
    return _run_in_shell(proc, f"/system/bin/cmd input keyevent {code}", timeout) is not None


_IGNORED_FOCUS_PARTS = (
    "inputmethod",
    "gboard",
    "squeekboard",
    "permissioncontroller",
    "packageinstaller",
    "com.android.systemui",
)


def is_ignored_focus_pkg(pkg):
    """Igaz, ha a fókuszált Android csomag billentyűzet vagy rendszer-párbeszédablak."""
    p = str(pkg or "").strip().lower()
    if not p:
        return False
    return any(part in p for part in _IGNORED_FOCUS_PARTS)


_ATTR_FL_RE = re.compile(r"^\s*fl=(.+)$", re.M)
_ATTR_VSYSUI_RE = re.compile(r"^\s*vsysui=(.+)$", re.M)
_ATTR_REQ_VIS_RE = re.compile(r"requestedVisibilities=([^\n]+)")
_FS_TOKEN_RE = re.compile(r"(?<![A-Z_])(?:FULLSCREEN|HIDE_NAVIGATION)\b")
_FL_FS_TOKEN_RE = re.compile(r"(?<![A-Z_])FULLSCREEN\b")


def parse_fullscreen(text):
    """A dumpsys kimenetéből: True = az előtérbeli app elrejtette a rendszersávokat
    (valódi teljes képernyő / immerzív mód), False = nem, None = nem állapítható meg.

    Waydroidon a `policy_control=immersive.full=*` és a státuszsáv hiánya miatt az
    `mTopIsFullscreen` hamisan `true` lehet (Play Áruház, Beállítások, Chrome, YouTube
    kezdőlap Shorts után). Ezért ha a legfelső ablak `fl=` / `vsysui=` /
    `requestedVisibilities=` attribútumai jelen vannak, azokból döntünk:
      - `fl=` tartalmaz valódi `FULLSCREEN` flaget (nem `LAYOUT_FULLSCREEN`), vagy
      - `vsysui=` tartalmaz valódi `FULLSCREEN` vagy `HIDE_NAVIGATION` flaget
        (nem `LAYOUT_FULLSCREEN` / `LAYOUT_HIDE_NAVIGATION`), vagy
      - `requestedVisibilities=` tartalmaz `-statusBars` vagy `-navigationBars` tokent.
    Régi (csak `mTopIsFullscreen=`) kimenetnél visszafelé kompatibilis fallback marad.
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    t = str(text or "")
    f = _FORCE_RE.search(t)
    if f and f.group(1) == "true":
        return False

    m_fl = _ATTR_FL_RE.search(t)
    m_vs = _ATTR_VSYSUI_RE.search(t)
    m_rv = _ATTR_REQ_VIS_RE.search(t)
    if m_fl or m_vs or m_rv:
        if m_fl and _FL_FS_TOKEN_RE.search(m_fl.group(1)):
            return True
        if m_vs and _FS_TOKEN_RE.search(m_vs.group(1)):
            return True
        if m_rv:
            rv = m_rv.group(1)
            if "-statusBars" in rv or "-navigationBars" in rv:
                return True
        return False

    m = _FS_RE.search(t)
    if not m:
        return None
    return m.group(1) == "true"


def parse_fullscreen_info(text):
    """Teljes állapot kiolvasása a dumpsys window displays kimenetéből.

    Visszaad: {"fs": True|False|None, "size": (w, h)|None, "pkg": str}.
    Ha a fókuszált ablak billentyűzet vagy rendszerpárbeszéd, `fs` = None.
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    raw = str(text or "")
    pkg = parse_focus_pkg(raw)
    if not pkg:
        m_top = re.search(
            r"mTopFullscreenOpaqueWindowState=Window\{[^\}]*\s+([A-Za-z][A-Za-z0-9_.-]*)/",
            raw,
        )
        if m_top:
            pkg = m_top.group(1).strip()
    fs_val = None if is_ignored_focus_pkg(pkg) else parse_fullscreen(raw)
    return {"fs": fs_val, "size": parse_display_size(raw), "pkg": pkg}


def parse_display_size(text):
    """Kiolvassa a dumpsys window displays cur=WxH értékét, vagy None-t."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    m = _CUR_SZ_RE.search(str(text or ""))
    if not m:
        return None
    try:
        w, h = int(m.group(1)), int(m.group(2))
        return (w, h) if w > 0 and h > 0 else None
    except ValueError:
        return None


_IME_RE = re.compile(r"type=ITYPE_IME frame=\[\d+,(\d+)\]\[\d+,(\d+)\][^\n]*?\bvisible=true")


def parse_ime_top(text):
    """A nyitott Android-billentyűzet felső széle képpontban (0: nincs nyitva)."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    m = _IME_RE.search(str(text or ""))
    return int(m.group(1)) if m and int(m.group(2)) > int(m.group(1)) else 0


_BAR_RE = re.compile(r"type=ITYPE_(STATUS|NAVIGATION)_BAR frame=\[\d+,(\d+)\]\[\d+,(\d+)\][^\n]*?\bvisible=(true|false)")


def parse_bars_visible(text):
    """Foglalnak-e helyet az Android saját sávjai: True = mindkettő, False = egyik sem, None = vegyes vagy ismeretlen.
    Az elrejtett alsó sáv `visible=true` marad, csak a mérete lesz nulla."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    seen = {n: vis == "true" and int(y1) > int(y0) for n, y0, y1, vis in _BAR_RE.findall(str(text or ""))}
    return seen["STATUS"] if len(seen) == 2 and seen["STATUS"] == seen["NAVIGATION"] else None


_DISPLAYS_KEEP = ("cur=", "mCurrentFocus=", "mForceShowSystemBars=", "mTopIsFullscreen=",
                  "mTopFullscreenOpaqueWindowState=", "=ITYPE_IME frame=")
_DISPLAYS_MAX = 12         # a kijelző saját sorai elöl vannak, utánuk már ablakonkénti másolatok jönnek
_BARS_KEEP = ("InsetsSource type=ITYPE_STATUS_BAR ", "InsetsSource type=ITYPE_NAVIGATION_BAR ")
_TOP_ID_RE = re.compile(r"mTopFullscreenOpaqueWindowState=Window\{([0-9a-fA-F]+) ")
_WINDOW_KEEP = ("fl=", "vsysui=", "requestedVisib", "mForceShowSystemBars")


def pick_displays(text):
    """A `dumpsys window displays` kimenetéből csak azok a sorok, amelyekből döntünk."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    keep, bars = [], []
    for ln in text.splitlines():
        if len(keep) < _DISPLAYS_MAX and any(k in ln for k in _DISPLAYS_KEEP):
            keep.append(ln)
        elif len(bars) < len(_BARS_KEEP) and any(k in ln for k in _BARS_KEEP):
            bars.append(ln)
    return "".join(ln + "\n" for ln in keep + bars)


def pick_window(text, wid):
    """A `wid` ablak saját kérései a sávokról (a blokkja elejéről), vagy "", ha nincs benne a kimenetben."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    i = text.find(f"Window{{{wid} ")
    if i < 0:
        return ""
    return "".join(ln + "\n" for ln in text[i:].splitlines()[:15] if any(k in ln for k in _WINDOW_KEEP))


def window_to_ask(text):
    """Melyik ablak részletei kellenek még a döntéshez; "", ha a `pick_displays` sorai már eldöntik.

    Az `mTopIsFullscreen` csak akkor biztosan „nem”, ha mindkét Android-sáv látszik is."""
    m = _TOP_ID_RE.search(text)
    if not m or is_ignored_focus_pkg(parse_focus_pkg(text)):
        return ""
    force = _FORCE_RE.search(text)
    if force and force.group(1) == "true":
        return ""
    top = _FS_RE.search(text)
    if top and top.group(1) == "false" and parse_bars_visible(text) is True:
        return ""
    return m.group(1)


class FsQuery:
    """Egy lekérdezési kör: egy `dumpsys`, és csak ha az nem dönti el, még egy a legfelső ablakról."""

    def __init__(self):
        self.by_id = True       # az Android tud-e egyetlen ablakot kiírni; ha nem, a teljes listából keressük ki

    def __call__(self, run):
        """`run(parancs)` → kimenet vagy None. Visszaad: a parse_fullscreen_info szövege, vagy None (hibás héj)."""
        out = run(DISPLAYS_QUERY)
        if out is None:
            return None
        text = pick_displays(out)
        wid = window_to_ask(text)
        if not wid:
            return text
        if self.by_id:
            out = run(WINDOW_QUERY % wid)
            if out is None:
                return None
            attrs = pick_window(out, wid)
            if attrs:
                return text + attrs
        out = run(WINDOWS_QUERY)
        if out is None:
            return None
        attrs = pick_window(out, wid)
        if attrs:
            self.by_id = False      # a teljes listában megvan, egyedül kérve nem volt
        return text + attrs


class Pace:
    """Mikor kérdezzen újra a figyelő. Ritkán csak akkor, ha minden figyelő nyugalmat jelzett, és FS_ACTIVE_S ideje
    semmi nem történt: aki nem tud az érintésről, annak a sűrű lekérdezés jár."""

    def __init__(self):
        self._calm = set()
        self._until = 0.0

    def poke(self, now):
        """Történt valami (Vissza, app- vagy állapotváltás): egy ideig sűrűn."""
        self._until = max(self._until, now + FS_ACTIVE_S)

    def hint(self, who, data, now):
        """A figyelő jelzése: "active" | "idle" | "poke". Igaz, ha azonnal kérdezni kell."""
        words = data.decode("ascii", errors="replace").split()
        for w in words:
            if w == "idle":
                self._calm.add(who)
            elif w == "active":
                self._calm.discard(who)
        if "active" in words or "poke" in words:
            self.poke(now)
            return True
        return False

    def forget(self, who):
        self._calm.discard(who)

    def delay(self, watchers, now):
        calm = now >= self._until and all(w in self._calm for w in watchers)
        return FS_CALM_POLL_S if calm else FS_POLL_S


def immersive_cmd(pkg):
    """A sávok elrejtése, amíg a `pkg` app teljes képernyős; üres névvel vissza. Ha már úgy áll, nem ír."""
    want = IMMERSIVE_VALUE if pkg else ""
    return (f"cur=\"$(cmd settings get global policy_control 2>/dev/null)\"; [ \"$cur\" = null ] && cur=; "
            f"setprop {IMMERSIVE_PROP} '{pkg}'; "
            f"[ \"$cur\" = '{want}' ] || cmd settings put global policy_control '{want}' >/dev/null 2>&1")


def parse_codec_hit(text, since):
    """A CODEC_QUERY kimenete → (a hiba ideje, csomagnév), vagy None, ha `since` óta nincs új hiba."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    parts = str(text or "").split()
    try:
        ts = float(parts[0])
    except (IndexError, ValueError):
        return None
    pkg = parts[1].split(":", 1)[0] if len(parts) > 1 else ""
    return (ts, pkg) if ts > since and _PKG_RE.fullmatch(pkg) else None


_MEDIA_RE = re.compile(r"package=(\S+)|state=PlaybackState \{state=(\d+), position=(\d+)")


def parse_media_state(text):
    """A MEDIA_QUERY kimenete → {csomag: (állapot, pozíció)}. Több munkamenetnél a szóló az erősebb."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    out, pkg = {}, ""
    for m in _MEDIA_RE.finditer(str(text or "")):
        if m.group(1):
            pkg = m.group(1)
        elif pkg and out.get(pkg, (0, 0))[0] != MEDIA_PLAYING:
            out[pkg] = (int(m.group(2)), int(m.group(3)))
    return out


class StallWatch:
    """Jelez, ha az elöl lévő app STALL_S ideje ugyanott áll és tölt."""

    def __init__(self):
        self.key = None
        self.due = 0.0

    def feed(self, states, pkg, now):
        st, pos = states.get(pkg, (0, 0))
        if not pkg or st != MEDIA_BUFFERING:
            self.key = None
            return False
        if self.key != (pkg, pos):
            self.key, self.due = (pkg, pos), now + STALL_S
            return False
        if now < self.due:
            return False
        self.due = now + STALL_REPEAT_S
        return True


def fs_line(state, size=None, pkg=None, ime_top=0):
    parts = [{True: "fs=1", False: "fs=0"}.get(state, "fs=?")]
    if size and len(size) == 2 and size[0] > 0 and size[1] > 0:
        parts.append(f"sz={int(size[0])}x{int(size[1])}")
    p = str(pkg or "").strip()
    if p and _PKG_RE.fullmatch(p):
        parts.append(f"pkg={p}")
    if ime_top:
        parts.append(f"ime={int(ime_top)}")
    return (" ".join(parts) + "\n").encode("utf-8")


def parse_focus_pkg(text):
    """Kiolvassa az mCurrentFocus csomagnevét a dumpsys window windows kimenetéből."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    m = _FOCUS_PKG_RE.search(str(text or ""))
    return m.group(1).strip() if m else ""


def parse_window_drawn(text, pkg):
    """Igaz, ha a kért csomag valódi (nem Splash/Starting) ablaka elöl van és HAS_DRAWN.

    Ellenőrzi, hogy:
      - ha van mCurrentFocus, az a kért csomagra (vagy annak ablakára) mutat,
      - a csomaghoz tartozó Window blokk NEM 'Splash Screen' / 'Starting ',
      - mDrawState=HAS_DRAWN, mHasSurface!=false, és mViewVisibility==0x0 (ha szerepel).
    """
    want = str(pkg or "").strip()
    if not want:
        return False
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    raw = str(text or "")
    if not raw.strip():
        return False

    focus_pkg = parse_focus_pkg(raw)
    if focus_pkg and focus_pkg != want:
        return False

    blocks = []
    cur_name = None
    cur_lines = []
    for ln in raw.splitlines():
        m = _WIN_HDR_RE.search(ln)
        if m:
            if cur_name is not None:
                blocks.append((cur_name, "\n".join(cur_lines)))
            cur_name = m.group(1).strip()
            cur_lines = [ln]
        elif cur_name is not None:
            cur_lines.append(ln)
    if cur_name is not None:
        blocks.append((cur_name, "\n".join(cur_lines)))

    for wname, body in blocks:
        low = wname.lower()
        if "splash screen" in low or low.startswith("starting "):
            continue
        if f"{want}/" not in wname and wname != want:
            continue
        if "mDrawState=HAS_DRAWN" not in body:
            continue
        if "mHasSurface=false" in body:
            continue
        if "mViewVisibility=" in body and "mViewVisibility=0x0" not in body:
            continue
        if "isReadyForDisplay()=false" in body:
            continue
        return True
    return False


def _set_immersive(proc, pkg, wait_s=IMMERSIVE_WAIT_S):
    """Átállítja a sávokat, és megvárja, amíg az Android követi: (válasz, él-e még a héj).

    A „late” nem hiba: ha az app maga is elrejti a sávokat, a visszakapcsolásnak nincs látható jele."""
    t0 = time.monotonic()
    if _run_in_shell(proc, immersive_cmd(pkg), FS_QUERY_TIMEOUT_S) is None:
        return b"err\n", False
    while True:
        out = _run_in_shell(proc, BARS_QUERY, FS_QUERY_TIMEOUT_S)
        if out is None:
            return b"err\n", False
        ms = int((time.monotonic() - t0) * 1000)
        if parse_bars_visible(out) is (not pkg):
            return f"ok {ms}\n".encode(), True
        if ms >= wait_s * 1000:
            return f"late {ms}\n".encode(), True
        time.sleep(IMMERSIVE_STEP_S)


def _close_proc(proc):
    if proc is None:
        return
    try:
        if proc.stdin:
            proc.stdin.close()
    except OSError:
        pass
    try:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=1.0)
    except (OSError, subprocess.TimeoutExpired):
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            pass


def run_daemon(attach_argv=None, sock_path=SOCK_PATH, lock_path=LOCK_PATH,
               idle_exit_s=IDLE_EXIT_S, state_fn=None):
    """Tartós lxc-attach héjat tart nyitva és kiszolgálja a socket kéréseket.

    Tisztán leáll SIGTERM-re (pl. a waydroid-freeze előtt), idle_exit_s tétlenség után,
    vagy ha a konténer már nem RUNNING (STOPPED / FROZEN). A lock_path fájlt nem törli,
    így az flock kizárás akkor is működik, ha közben új démon indul."""
    real = attach_argv is None
    # A rendszeres ellenőrzés a cgroupból olvas, a kérések előtti az lxc-info-ból
    poll_state = state_fn or (quick_state if real else (lambda: "RUNNING"))
    if state_fn is None:
        state_fn = container_state if real else (lambda: "RUNNING")
    lock_fd = open(lock_path, "w", encoding="utf-8")
    if fcntl is not None:
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_fd.close()
            return 0

    try:
        os.unlink(sock_path)
    except FileNotFoundError:
        pass

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o177)
    try:
        srv.bind(sock_path)
        os.chmod(sock_path, 0o600)
    finally:
        os.umask(old_umask)
    srv.listen(8)

    stop = False

    def _on_sig(_signum, _frame):
        nonlocal stop
        stop = True

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _on_sig)
        signal.signal(signal.SIGINT, _on_sig)

    if real:
        limit_pids()
    proc = _spawn_shell(attach_argv)
    last_req = time.monotonic()
    last_check = last_req
    watchers = []          # teljes képernyő figyelők (nyitva tartott kapcsolatok)
    max_watchers = 64
    fs_state = "init"      # utoljára küldött állapot (True / False / None)
    next_poll = 0.0
    pace = Pace()
    fs_query = FsQuery()
    next_codec = 0.0
    stall = StallWatch()
    lock_panel = False     # új figyelő jött (elöl van egy Android-app): a panel tiltását újra elküldjük
    codec_since = 0.0      # az utoljára látott dekóderhiba / lekérdezés ideje (epoch)
    sel = selectors.DefaultSelector()
    sel.register(srv, selectors.EVENT_READ, data="srv")

    def _soon():
        """Egy kérésünk után (Vissza, sávok) az app hamarosan válthat."""
        nonlocal next_poll
        t = time.monotonic()
        pace.poke(t)
        next_poll = min(next_poll, t + FS_POLL_S)

    def _drop(conn):
        pace.forget(conn)
        try:
            sel.unregister(conn)
        except (KeyError, ValueError, OSError):
            pass
        try:
            watchers.remove(conn)
        except ValueError:
            pass
        try:
            conn.close()
        except OSError:
            pass

    def _broadcast(line):
        for c in list(watchers):
            try:
                c.sendall(line)
            except OSError:
                _drop(c)

    try:
        while not stop:
            now = time.monotonic()
            wait = 1.0
            if watchers:
                wait = max(0.05, min(wait, next_poll - now))
            events = sel.select(timeout=wait)
            srv_ready = False
            # Lezárt figyelő-kapcsolatok takarítása
            for key, _mask in events:
                if key.fileobj is srv:
                    srv_ready = True
                    continue
                c = key.fileobj
                try:
                    data = c.recv(64)
                except OSError:
                    data = b""
                if not data:
                    _drop(c)
                elif pace.hint(c, data, time.monotonic()):
                    next_poll = 0.0
            if watchers and time.monotonic() >= next_poll:
                last_req = time.monotonic()
                st = poll_state()
                if st != "RUNNING":
                    # Fagyasztott / leállt konténert a figyelés nem ébreszt fel
                    break
                wlock = _shared_lock(0.25) if real else None
                if real and fcntl is not None and wlock is None:
                    # A root segéd épp fagyaszt/ébreszt – kihagyjuk ezt a kört
                    next_poll = time.monotonic() + FS_POLL_S
                else:
                    try:
                        if lock_panel:
                            lock_panel = False
                            _run_in_shell(proc, PANEL_LOCK_CMD, FS_QUERY_TIMEOUT_S)
                        out = fs_query(functools.partial(_run_in_shell, proc, timeout=FS_QUERY_TIMEOUT_S))
                    finally:
                        if wlock is not None:
                            os.close(wlock)
                    if out is None:
                        _close_proc(proc)
                        proc = _spawn_shell(attach_argv)
                        new_state, new_size, new_pkg, new_ime = None, None, "", 0
                    else:
                        info = parse_fullscreen_info(out)
                        new_state = info["fs"]
                        new_size = info["size"]
                        new_pkg = info["pkg"]
                        new_ime = parse_ime_top(out)
                    new_tuple = (new_state, new_size, new_pkg, new_ime)
                    if new_tuple != fs_state:
                        fs_state = new_tuple
                        pace.poke(time.monotonic())
                        _broadcast(fs_line(new_state, new_size, new_pkg, new_ime))
                    now = time.monotonic()
                    next_poll = now + pace.delay(watchers, now)
                    if out is not None and time.monotonic() >= next_codec:
                        next_codec = time.monotonic() + CODEC_POLL_S
                        asked = time.time()
                        since = max(codec_since, asked - CODEC_LOOKBACK_S)
                        wlock = _shared_lock(0.25) if real else None
                        if not real or fcntl is None or wlock is not None:
                            try:
                                cout = _run_in_shell(
                                    proc, CODEC_QUERY % since + "; echo; " + MEDIA_QUERY, CODEC_QUERY_TIMEOUT_S)
                            finally:
                                if wlock is not None:
                                    os.close(wlock)
                            head, _, media = (cout or b"").partition(b"\n")
                            hit = parse_codec_hit(head, since)
                            if cout is None:
                                _close_proc(proc)
                                proc = _spawn_shell(attach_argv)
                            else:
                                # Kis átfedés, hogy a határon érkező sor se vesszen el
                                codec_since = hit[0] if hit else max(codec_since, asked - 1.0)
                                if stall.feed(parse_media_state(media), new_pkg, time.monotonic()):
                                    _broadcast(f"codec=stall pkg={new_pkg}\n".encode())
                            if hit:
                                _broadcast(f"codec=timeout pkg={hit[1]}\n".encode())
            if not srv_ready:
                now = time.monotonic()
                if idle_exit_s and now - last_req >= idle_exit_s:
                    break
                if now - last_check >= STATE_CHECK_S:
                    last_check = now
                    if poll_state() != "RUNNING":
                        # Fagyasztott / leállt konténernél ne maradjon beragadt héj
                        break
                    if proc is None or proc.poll() is not None:
                        _close_proc(proc)
                        proc = _spawn_shell(attach_argv)
                continue
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            with conn:
                conn.settimeout(0.5)
                try:
                    raw = conn.recv(64)
                except OSError:
                    continue
                line, _, rest = raw.partition(b"\n")
                action = line.decode("utf-8", errors="replace").strip()
                if action == "fswatch":
                    # Csak futó konténernél (a figyelés nem ébreszt); az első állapot a
                    # következő lekérdezéskor megy ki
                    if state_fn() != "RUNNING":
                        try:
                            conn.sendall(b"frozen\n")
                        except OSError:
                            pass
                        continue
                    if len(watchers) >= max_watchers:
                        try:
                            conn.sendall(b"err\n")
                        except OSError:
                            pass
                        continue
                    # A „with” a kapcsolatot lezárja: a figyelő egy másolatot kap (rövid
                    # küldési időkorláttal, hogy egy beragadt olvasó ne állítsa meg a démont)
                    w = conn.dup()
                    w.settimeout(1.0)
                    watchers.append(w)
                    sel.register(w, selectors.EVENT_READ, data="watcher")
                    fs_state = "init"
                    lock_panel = True
                    pace.poke(time.monotonic())
                    pace.hint(w, rest, time.monotonic())    # a kéréssel együtt beérkezett jelzés
                    next_poll = 0.0
                    last_req = time.monotonic()
                    continue
                if action.startswith("drawn "):
                    pkg = action.split(" ", 1)[1].strip()
                    if not _PKG_RE.fullmatch(pkg):
                        try:
                            conn.sendall(b"err\n")
                        except OSError:
                            pass
                        continue
                    last_req = time.monotonic()
                    if state_fn() != "RUNNING":
                        try:
                            conn.sendall(b"frozen\n")
                        except OSError:
                            pass
                        continue
                    wlock = _shared_lock(0.4) if real else None
                    if real and fcntl is not None and wlock is None:
                        try:
                            conn.sendall(b"wait\n")
                        except OSError:
                            pass
                        continue
                    try:
                        out = _run_in_shell(proc, DRAWN_QUERY, DRAWN_QUERY_TIMEOUT_S)
                        if out is None:
                            _close_proc(proc)
                            proc = _spawn_shell(attach_argv)
                            out = _run_in_shell(proc, DRAWN_QUERY, DRAWN_QUERY_TIMEOUT_S)
                    finally:
                        if wlock is not None:
                            os.close(wlock)
                    resp_b = b"drawn\n" if (out is not None and parse_window_drawn(out, pkg)) else b"wait\n"
                    try:
                        conn.sendall(resp_b)
                    except OSError:
                        pass
                    continue
                if action.startswith("immersive "):
                    pkg = action.split(" ", 1)[1].strip()
                    if pkg != "off" and not _PKG_RE.fullmatch(pkg):
                        resp_b = b"err\n"
                    elif state_fn() != "RUNNING":
                        resp_b = b"frozen\n"
                    else:
                        last_req = time.monotonic()
                        wlock = _shared_lock(2.0) if real else None
                        try:
                            resp_b, alive = _set_immersive(proc, "" if pkg == "off" else pkg)
                        finally:
                            if wlock is not None:
                                os.close(wlock)
                        if not alive:
                            _close_proc(proc)
                            proc = _spawn_shell(attach_argv)
                        _soon()
                    try:
                        conn.sendall(resp_b)
                    except OSError:
                        pass
                    continue
                code = KEYCODES.get(action)
                if not code:
                    try:
                        conn.sendall(b"err\n")
                    except OSError:
                        pass
                    continue
                last_req = time.monotonic()
                # Fagyasztott konténerbe nem írunk (a héj és a válaszvárás beragadna):
                # előbb ébresztés, utána a felolvadt héjon egyetlen küldés
                st = state_fn()
                if st == "FROZEN" and real:
                    ensure_running()
                    st = state_fn()
                if st != "RUNNING":
                    try:
                        conn.sendall(b"err\n")
                    except OSError:
                        pass
                    break
                wlock = _shared_lock(2.0) if real else None
                try:
                    ok = _send_via_shell(proc, code)
                    if not ok:
                        _close_proc(proc)
                        proc = None
                        if attach_argv is None and not ensure_running():
                            try:
                                conn.sendall(b"err\n")
                            except OSError:
                                pass
                            break
                        proc = _spawn_shell(attach_argv)
                        ok = _send_via_shell(proc, code)
                finally:
                    if wlock is not None:
                        os.close(wlock)
                _soon()
                try:
                    conn.sendall(b"ok\n" if ok else b"err\n")
                except OSError:
                    pass
    finally:
        # A socketet töröljük, a zárfájlt nem (különben egy közben induló démon is megkapná a zárat)
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        for c in list(watchers):
            _drop(c)
        try:
            sel.close()
        except OSError:
            pass
        srv.close()
        _close_proc(proc)
        lock_fd.close()
    return 0


def _try_socket_ex(action, sock_path=SOCK_PATH, timeout=CLIENT_TIMEOUT_S):
    """Visszatérés: 'ok', 'connect_failed', 'timeout' vagy 'err'.
    A 'timeout' azt jelenti, hogy a kérés elment a démonhoz, csak a válasz késett –
    ilyenkor nem szabad újraküldeni (elkerüli a dupla Vissza-t)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    connected = False
    try:
        s.connect(sock_path)
        connected = True
        s.sendall(f"{action}\n".encode("utf-8"))
        resp = s.recv(64)
        return "ok" if resp.strip() == b"ok" else "err"
    except (socket.timeout, TimeoutError):
        return "timeout" if connected else "connect_failed"
    except OSError:
        return "err" if connected else "connect_failed"
    finally:
        s.close()


def _try_socket(action, sock_path=SOCK_PATH, timeout=CLIENT_TIMEOUT_S):
    return _try_socket_ex(action, sock_path=sock_path, timeout=timeout) == "ok"


def send_action(action, sock_path=SOCK_PATH, state_fn=None, ensure_fn=None):
    code = KEYCODES.get(action)
    if not code:
        return 64
    state_fn = state_fn or container_state
    ensure_fn = ensure_fn or ensure_running
    # Fagyasztott Androidnál előbb ébresztés, és csak utána egyetlen küldés
    st = state_fn()
    if st == "FROZEN":
        if not ensure_fn():
            return 1
    elif st != "RUNNING":
        return 1
    res = _try_socket_ex(action, sock_path=sock_path)
    if res == "ok":
        return 0
    if res == "timeout":
        # A démon már átvette a kérést; az ismétlés dupla Vissza-t okozna
        return 1
    if not ensure_fn():
        return 1
    try:
        subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            [sys.executable, os.path.abspath(__file__), "daemon"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"},
        )
    except OSError:
        return 0 if direct_keyevent(code) else 1

    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if os.path.exists(sock_path):
            res2 = _try_socket_ex(action, sock_path=sock_path)
            if res2 == "ok":
                return 0
            if res2 == "timeout":
                return 1
        time.sleep(0.02)
    return 0 if direct_keyevent(code) else 1


def watch_fullscreen(sock_path=SOCK_PATH, state_fn=None, out=None, hints=0):
    """A teljes képernyő figyelés kliense (a root segéd waydroid-fswatch alparancsa):
    a démontól kapott sorokat (fs=1 / fs=0 / fs=?) továbbítja a stdout-ra, a stdin-ről
    (`hints`) kapott jelzéseket (lásd Pace.hint) pedig a démonnak, amíg a kapcsolat él.
    Fagyasztott konténert nem ébreszt: akkor "frozen" és kilépési kód 3."""
    state_fn = state_fn or container_state
    out = out or sys.stdout.buffer
    if state_fn() != "RUNNING":
        out.write(b"frozen\n")
        out.flush()
        return 3

    def _connect():
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(sock_path)
            s.sendall(b"fswatch\n")
            return s
        except OSError:
            s.close()
            return None

    s = _connect()
    if s is None:
        try:
            subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                [sys.executable, os.path.abspath(__file__), "daemon"],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"},
            )
        except OSError:
            return 1
        deadline = time.monotonic() + 2.0
        while s is None and time.monotonic() < deadline:
            time.sleep(0.05)
            if os.path.exists(sock_path):
                s = _connect()
        if s is None:
            return 1
    fds = [s] if hints is None else [s, hints]
    try:
        while True:
            ready, _, _ = select.select(fds, [], [])
            if hints in ready:
                try:
                    data = os.read(hints, 64)
                except OSError:
                    data = b""
                if not data:
                    fds = [s]       # nincs (már), aki jelezzen: a démon kérdezzen sűrűn
                try:
                    s.sendall(data or b"active\n")
                except OSError:
                    break
            if s not in ready:
                continue
            try:
                chunk = s.recv(256)
            except OSError:
                break
            if not chunk:
                break
            try:
                out.write(chunk)
                out.flush()
            except (OSError, ValueError):
                break
            if chunk.strip() == b"frozen":
                return 3
    finally:
        s.close()
    return 0


def _ask_daemon(line, sock_path=SOCK_PATH, timeout=2.0):
    """Egy kérés a démonhoz; ha nem fut, elindítja. Visszaadja a válasz sorát, vagy None-t."""
    def _ask():
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(sock_path)
            s.sendall(f"{line}\n".encode("utf-8"))
            return s.recv(64).decode("utf-8", errors="replace").strip()
        except OSError:
            return None
        finally:
            s.close()

    ans = _ask()
    if ans is not None:
        return ans
    try:
        subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            [sys.executable, os.path.abspath(__file__), "daemon"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"},
        )
    except OSError:
        return None
    deadline = time.monotonic() + 1.5
    while ans is None and time.monotonic() < deadline:
        time.sleep(0.03)
        if os.path.exists(sock_path):
            ans = _ask()
    return ans


def query_drawn(pkg, sock_path=SOCK_PATH, state_fn=None, timeout=2.0):
    """Lekérdezi a tartós démonon át, hogy a kért Android csomag ablaka kirajzolódott-e.

    Nem ébreszt fagyasztott konténert. Kiírja: 'drawn' | 'wait' | 'frozen' | 'err'.
    """
    p = str(pkg or "").strip()
    if not _PKG_RE.fullmatch(p):
        return 64
    state_fn = state_fn or container_state
    if state_fn() != "RUNNING":
        print("frozen")
        return 0
    ans = _ask_daemon(f"drawn {p}", sock_path=sock_path, timeout=timeout)
    if ans in ("drawn", "wait", "frozen"):
        print(ans)
        return 0
    print("err")
    return 1


def set_immersive(pkg, sock_path=SOCK_PATH, state_fn=None):
    """Az Android sávjai a `pkg` appnál el, vagy "off"-ra vissza. Nem ébreszt fagyasztott konténert.

    Kiírja: 'ok MS' | 'late MS' | 'frozen' | 'err'."""
    p = str(pkg or "").strip()
    if p != "off" and not _PKG_RE.fullmatch(p):
        return 64
    if (state_fn or container_state)() != "RUNNING":
        print("frozen")
        return 3
    ans = _ask_daemon(f"immersive {p}", sock_path=sock_path, timeout=CLIENT_TIMEOUT_S) or "err"
    print(ans)
    return 0 if ans.startswith(("ok", "late")) else (3 if ans == "frozen" else 1)


def main(argv):
    if len(argv) == 2 and argv[1] == "daemon":
        return run_daemon()
    if len(argv) == 2 and argv[1] == "watch-fs":
        return watch_fullscreen()
    if len(argv) == 3 and argv[1] == "drawn":
        return query_drawn(argv[2])
    if len(argv) == 3 and argv[1] == "immersive":
        return set_immersive(argv[2])
    if len(argv) == 3 and argv[1] == "send" and argv[2] in KEYCODES:
        return send_action(argv[2])
    print("Használat: waydroid_input.py send back | watch-fs | drawn PKG | immersive PKG|off | daemon", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
