#!/usr/bin/env python3
"""Pi5 Touch Home – Android teljes képernyő követése (valódi labwc fullscreen).

Ha az előtérben lévő Android app teljes képernyős (immerzív) módba vált – például a
YouTube videó teljes képernyőre kapcsol –, a Waydroid ablakot valódi kompozitor-szintű
teljes képernyőre teszi (a labwc ilyenkor a fejlécet és az alsó sávot is elrejti), és
kilépéskor visszaállítja.

Terhelés: a Wayland ablaklistát eseményvezérelten figyeli (zwlr_foreign_toplevel, 0%
üresjárati CPU). Az Androidot csak akkor kérdezi, ha Android-ablak van elöl: ilyenkor a
root segéd `waydroid-fswatch` alparancsa a meglévő tartós lxc-attach csatornán lekérdezi
az állapotot, és csak változáskor küld sort: érintés után sűrűn, nyugalomban ritkán
(`Activity` szól neki, a kompozitor tétlenségi jelzéséből). Alvó (fagyasztott) Androidot
nem ébreszt.

Kézi kilépés (felső / alsó szélről húzás, Vissza) után nem lép vissza magától, amíg az
app ki nem lép a saját teljes képernyős módjából (a nav.py ezt az állapotfájlból látja).

A váltás után VERIFY_S múlva összeveti az app és az ablak állapotát, és ha nem egyeznek,
egyszer közvetlenül javítja (a launcher csak a kérést igazolja vissza, a váltást nem). A
fejléc ⛶ gombjával bekapcsolt teljes képernyőt („manual”) és a kézi kilépést nem írja felül.

Az Android saját sávjait a gazda teljes képernyőjén az `android_bars.py` rejti el; itt a `Keeper` ügyel rá, hogy minden
más esetben visszajöjjenek.

Parancsok:
  fullscreen_watch.py            a figyelő (a labwc autostart indítja)
  fullscreen_watch.py state      a jelenlegi állapotfájl kiírása (hibakereséshez)
"""
import json
import os
import re
import select
import shlex
import signal
import subprocess
import sys
import tempfile
import time

import android as pth_android
import android_bars as pth_bars
import codec_heal as pth_codec
import idle_watch as pth_idle
import toplevels as pth_toplevels

ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
RETRY_S = 5.0           # a figyelés újraindítása előtt (pl. alvó Android, hiba)
RETRY_BACKOFF_STEPS = (1.0, 2.0, 5.0, 15.0, 30.0)
FS_PREPARE_WAIT_S = 0.0
MODE_CHANGE_COOLDOWN_S = 0.0   # fix 1280×720 mellett nincs átméretezés-utórezgés
DEAD_WINDOW_S = 1.0
SELF_ACTION_COOLDOWN_S = 0.45  # rövid visszapattanás-gátló saját enter/exit után
VERIFY_S = 1.0                 # ennyivel egy esemény után: app és ablak állapotának összevetése
VERIFY_BLOCKED_RETRY_S = 0.3   # zár alatt ennyivel később újra
VERIFY_BLOCKED_TRIES = 10
MANUAL_SETTLE_S = 2.0          # a ⛶ koppintás után ennyi ideig lehet az ablak még kicsi
CALM_AFTER_S = 4.0             # ennyi érintés, egér és billentyű nélküli idő után ritkulhat az Android kérdezése
PENDING_POLL_S = 0.12          # rövid ébredés, ha zár alatt érkezett fs=1 kérés


def next_retry_delay(failures):
    """Exponenciális várakozás (1→2→5→15→30 mp), ha a stream.start() hibázik."""
    idx = max(0, int(failures) - 1)
    if idx >= len(RETRY_BACKOFF_STEPS):
        return RETRY_BACKOFF_STEPS[-1]
    return RETRY_BACKOFF_STEPS[idx]


# Csak a fej nélküli teszthez (PTH_TEST=1): a root segéd helyett ez a parancs adja a sorokat
TEST_CMD = os.environ.get("PTH_FSWATCH_CMD") if os.environ.get("PTH_TEST") == "1" else None
LOG_MAX = 64 * 1024


def state_path():
    rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rdir, "pi5-touch-home", "fullscreen.json")


def log_path():
    return os.path.join(os.path.expanduser("~"), ".cache/pi5-touch-home/fullscreen.log")


def log(msg):
    p = log_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.exists(p) and os.path.getsize(p) > LOG_MAX:
            os.replace(p, p + ".1")
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%F %T ") + msg + "\n")
    except OSError:
        pass


def read_state(path=None):
    """{"auto": bool, "app_id": str, "android_fs": True/False/None, "suppressed": bool, ...}"""
    try:
        with open(path or state_path(), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return {
                "auto": bool(d.get("auto", False)),
                "app_id": str(d.get("app_id") or ""),
                "pkg": str(d.get("pkg") or ""),
                "android_fs": d.get("android_fs") if d.get("android_fs") in (True, False) else None,
                "suppressed": bool(d.get("suppressed", False)),
                "manual": bool(d.get("manual", False)),
                "pkg_ts": float(d.get("pkg_ts") or 0.0),
                "last_change_ts": float(d.get("last_change_ts") or 0.0),
                "ime_top": int(d.get("ime_top") or 0),
            }
    except (OSError, ValueError, TypeError):
        pass
    return {"auto": False, "app_id": "", "pkg": "", "android_fs": None, "suppressed": False,
            "manual": False, "pkg_ts": 0.0, "last_change_ts": 0.0, "ime_top": 0}


def write_state(st, path=None):
    p = path or state_path()
    parent = os.path.dirname(p) or "."
    try:
        os.makedirs(parent, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".fullscreen.", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except OSError:
        pass


def parse_event_ex(line):
    """A root segéd egy sora → (fs_val, size_tuple_vagy_None, pkg_str).
    fs_val: True / False / None (ismeretlen) / 'frozen'.
    size_tuple: (w, h) ha szerepel sz=WxH token, különben None.
    pkg_str: a fókuszált Android csomag neve, ha szerepel pkg=... token.
    """
    raw = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
    parts = raw.strip().split()
    if not parts:
        return None, None, ""
    first = parts[0]
    if first == "frozen":
        return "frozen", None, ""
    fs_val = True if first == "fs=1" else (False if first == "fs=0" else None)
    sz = None
    pkg = ""
    for tok in parts[1:]:
        if tok.startswith("sz=") and "x" in tok[3:]:
            try:
                w, h = (int(v) for v in tok[3:].split("x", 1))
                if w > 0 and h > 0:
                    sz = (w, h)
            except ValueError:
                pass
        elif tok.startswith("pkg="):
            pkg = tok[4:].strip()
    return fs_val, sz, pkg


def parse_ime_top(line):
    """A nyitott Android-billentyűzet felső széle a sor ime= mezőjéből (0: nincs nyitva)."""
    raw = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
    m = re.search(r"\bime=(\d+)\b", raw)
    return int(m.group(1)) if m else 0


def parse_event(line):
    """A root segéd egy sora → (fs_val, size_tuple_vagy_None)."""
    fs_val, sz, _pkg = parse_event_ex(line)
    return fs_val, sz


def parse_line(line):
    """A root segéd egy sora → True / False / None (ismeretlen), vagy "frozen"."""
    return parse_event_ex(line)[0]


def enter_blocked(now, rt_mtime=0.0, android_sz=None,
                  rest_sz=None, cooldown_s=MODE_CHANGE_COOLDOWN_S, tol=2):
    """Igaz, ha ablakmód-váltás vagy átméretezés miatt most tiltott az automatikus belépés.

    Megakadályozza, hogy a saját átméretezésünk miatti app-újrarendezés téves be- vagy
    kilépési ciklust (oda-vissza ugrálást) indítson.
    """
    if rt_mtime and cooldown_s > 0 and (float(now) - float(rt_mtime)) < float(cooldown_s):
        return True
    if android_sz and rest_sz and len(android_sz) == 2 and len(rest_sz) == 2:
        aw, ah = int(android_sz[0]), int(android_sz[1])
        rw, rh = int(rest_sz[0]), int(rest_sz[1])
        if rw > 0 and rh > 0 and (abs(aw - rw) > tol or abs(ah - rh) > tol):
            return True
    return False


def decide(st, android_fs, window_fs, blocked=False, reconcile=False):
    """Tiszta döntési függvény: mit tegyen a figyelő egy új Android-állapotnál.

    st: az eddigi állapot (read_state), android_fs: az app most teljes képernyős-e
    (True / False / None), window_fs: a Waydroid ablak most labwc-fullscreen-e,
    blocked: átmenet-zár aktív-e (enter_blocked), reconcile: Ház / Appváltó visszahozás
    utáni első egyeztetés-e.
    Visszaad: (művelet, új állapot), ahol a művelet "enter" | "exit" | None.

    - Az app teljes képernyőre vált (az előző ismert állapot fs=0 volt) → enter (hacsak a
      felhasználó kézzel ki nem lépett: „suppressed”, vagy átmenet-zár aktív: „blocked”).
    - Visszahozáskor / appváltáskor (reconcile=True): ha korábban automatikus teljes
      képernyőben volt és az app még mindig fs=1 (de az ablak nem), visszalép.
    - Az app kis nézetben van, de az ablak teljes képernyős → exit, bármi hagyta is úgy;
      kivéve, ha a felhasználó a ⛶ gombbal kapcsolta be („manual”).
    - Ismeretlen állapot (None) → semmi.
    """
    new = dict(st)
    prev = st.get("android_fs")
    if android_fs is None:
        return None, new
    new["android_fs"] = android_fs
    if android_fs is True:
        if st.get("suppressed"):
            return None, new
        if window_fs:
            # Már egyezik; ha nem kézi, a kilépést is mi követjük (és a Vissza az appnak megy)
            if not st.get("manual"):
                new["auto"] = True
            return None, new
        if blocked:
            return None, new
        # Visszahozáskor, ha automatikus FS-ből mentünk el és az app még mindig FS:
        if reconcile and st.get("auto"):
            new["auto"] = True
            return "enter", new
        # Csak valódi átmenetre (fs=0 → fs=1 ugyanannál az előtérbeli appnál): a Play Áruház
        # és az Android Beállítások már induláskor mTopIsFullscreen=true-t jelentenek
        if prev is not False:
            return None, new
        new["auto"] = True
        return "enter", new
    # android_fs is False
    new["suppressed"] = False
    new["auto"] = False
    if window_fs and not st.get("manual"):
        return "exit", new
    return None, new


def mismatch(st, window_fs):
    """Kell-e közvetlen javítás: True = az ablak legyen teljes, False = ne legyen, None = rendben."""
    if st.get("android_fs") is True and not window_fs:
        return True if st.get("auto") and not st.get("suppressed") else None
    if st.get("android_fs") is False and window_fs:
        return None if st.get("manual") else False
    return None


def note_manual_exit(st):
    """A felhasználó kilépett a teljes képernyőből (gesztus / Vissza): amíg az app maga
    is teljes képernyős, ne lépjen vissza magától."""
    new = dict(st)
    if new.get("android_fs") is True:
        new["suppressed"] = True
    new["auto"] = False
    new["manual"] = False
    return new


def leave_for_home(win, state=None):
    """Alulról húzás / Ház gomb teljes képernyőből: az új állapot, és kell-e Vissza az appnak.

    Visszahozáskor az app normál ablakban jöjjön: az ablak teljes képernyőjét a hívó veszi le, az
    app sajátjából (pl. YouTube-videó) pedig egy Android-Vissza léptet ki."""
    new = dict(state if state is not None else read_state())
    is_android = pth_toplevels.is_android_app_id((win or {}).get("app_id"))
    need_back = bool(is_android and (new.get("auto") or new.get("manual")) and new.get("android_fs") is True)
    new.update({"auto": False, "suppressed": False, "manual": False})
    return new, need_back


class _Stream:
    """A root segéd `waydroid-fswatch` folyamata (sorokat ad: fs=1 / fs=0 / fs=? / frozen)."""

    def __init__(self):
        self.proc = None
        self.buf = b""

    def start(self):
        try:
            cmd = shlex.split(TEST_CMD) if TEST_CMD else ["sudo", "-n", ROOT_HELPER, "waydroid-fswatch"]
            self.proc = subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                cmd,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True, bufsize=0,
            )
            os.set_blocking(self.proc.stdin.fileno(), False)
            self.buf = b""
            return True
        except OSError:
            self.proc = None
            return False

    def fileno(self):
        return self.proc.stdout.fileno() if self.proc else -1

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def tell(self, word):
        """Jelzés a figyelőnek: "active" | "idle" | "poke" (waydroid_input.Pace). Ha nem megy át, a sűrű kérdezés marad."""
        if self.proc is None or self.proc.stdin is None:
            return
        try:
            self.proc.stdin.write(word.encode("ascii") + b"\n")
        except (OSError, ValueError):
            pass        # a folyamat épp leállt: a kimenete lezárultát a fő ciklus kezeli

    def read_lines(self):
        """Visszaadja a beolvasott teljes sorokat; üres lista + EOF esetén None."""
        try:
            chunk = os.read(self.fileno(), 4096)
        except OSError:
            chunk = b""
        if not chunk:
            return None
        self.buf += chunk
        lines = self.buf.split(b"\n")
        self.buf = lines.pop()
        return lines

    def stop(self):
        if self.proc is None:
            return
        try:
            if self.proc.poll() is None:
                # sudo a jelzést továbbadja a root segéd python kliensének
                self.proc.terminate()
                self.proc.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            try:
                self.proc.kill()
                self.proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        for f in (self.proc.stdin, self.proc.stdout):
            try:
                f.close()
            except (OSError, AttributeError):
                pass
        self.proc = None


class Activity:
    """Az érintés, egér (VNC is) és billentyű jele a figyelőnek, a kompozitor tétlenségi jelzéséből (idle_watch.py).

    Csak akkor él, amíg Android-app van elöl; közben nincs lekérdezés. Ha a jelzés nem érhető el vagy megszakad, a
    figyelő „active”-ot kap, vagyis sűrűn kérdez tovább."""

    def __init__(self, tell, watch=None):
        self._tell = tell
        self._watch = watch or pth_idle.IdleWatch(self._on_idle)

    def _on_idle(self, _name, idle):
        self._tell("idle" if idle else "active")

    def start(self):
        if self._watch.sock is None:
            try:
                if not self._watch.connect():
                    log("nincs tétlenségi jelzés: az Android kérdezése sűrű marad")
                    return
            except OSError as e:
                log(f"a tétlenségi jelzés nem érhető el ({e}): az Android kérdezése sűrű marad")
                return
        self._watch.watch("fs", CALM_AFTER_S * 1000)

    def stop(self):
        self._watch.unwatch("fs")

    def fileno(self):
        return self._watch.sock.fileno() if self._watch.sock is not None else -1

    def pump(self):
        if not self._watch.pump():
            self._watch.close()
            self._tell("active")


def _signal_splash(cmd):
    """D-Bus jelzés a launchernek az átmenet indításához; igaz, ha sikerült."""
    if os.environ.get("PTH_TEST"):
        return False
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            [
                "busctl", "--user", "call",
                "io.pi5touchhome.Launcher",
                "/io/pi5touchhome/Launcher",
                "org.gtk.Actions", "Activate",
                "sava{sv}", "android-splash", "1", "s", str(cmd), "0",
            ],
            capture_output=True, text=True, timeout=1.5,
        )
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _runtime_state_mtime():
    try:
        return os.path.getmtime(pth_android.runtime_state_path())
    except (OSError, AttributeError):
        return 0.0


def enter_android_fullscreen(cli, win, signal_splash=True):
    """Teljes képernyőre teszi a fix méretű Android ablakot (átméretezés nélkül).

    Ha a launcher válaszol a D-Bus jelzésre, a `fs_transition` előbb lefedi a sávokat
    valódi ikonokkal, elrejti a fejlécet, bekapcsolja a teljes képernyőt és 250 ms alatt
    simán kicsúsztatja őket. Különben közvetlenül `set_fullscreen(True)` fut.
    """
    if win is None:
        return False
    use_splash = bool(signal_splash) and not os.environ.get("PTH_TEST")
    if not os.environ.get("PTH_TEST"):
        pth_android.touch_runtime_state()
    if use_splash and _signal_splash("fs_enter"):
        return True
    ok = bool(cli.set_fullscreen(win["id"], on=True))
    if not os.environ.get("PTH_TEST"):
        pth_android.touch_runtime_state()
    return ok


def exit_android_fullscreen(cli, win, signal_splash=True, bars=False):
    """Kilép a teljes képernyőből (átméretezés nélkül, valódi sáv-becsúszással).

    Ha a launcher válaszol a D-Bus jelzésre, a `fs_transition` még teljes képernyő
    felett csúsztatja be a valódi sávokat 250 ms alatt, majd a végén villanásmentesen
    kapcsolja ki a labwc teljes képernyőt. Különben közvetlenül `set_fullscreen(False)` fut.
    `bars`: az Android sávjai is visszajönnek, ezért az app átrendeződését is takarja.
    """
    if win is None:
        return False
    use_splash = bool(signal_splash) and not os.environ.get("PTH_TEST")
    if not os.environ.get("PTH_TEST"):
        pth_android.touch_runtime_state()
    if use_splash and _signal_splash("fs_exit_bars" if bars else "fs_exit"):
        return True
    ok = bool(cli.set_fullscreen(win["id"], on=False))
    if not os.environ.get("PTH_TEST"):
        pth_android.touch_runtime_state()
    return ok


def toggle_active_fullscreen():
    """Kézi teljes képernyő ki/be az aktív ablakra (labwc fejléc ⛶ gomb / menü)."""
    if not os.environ.get("WAYLAND_DISPLAY"):
        return 1
    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
    except OSError:
        return 1
    try:
        win = pth_toplevels.active_window(cli.snapshot())
        if win is None:
            return 1
        is_android = pth_toplevels.is_android_app_id(win.get("app_id"))
        if win.get("fullscreen"):
            if is_android:
                st = read_state()
                write_state(note_manual_exit(st))
                ok = exit_android_fullscreen(cli, win, bars=pth_bars.reflows_on_exit(st))
            else:
                ok = cli.set_fullscreen(win["id"], on=False)
        else:
            if is_android:
                st = read_state()
                st["suppressed"] = False
                st["auto"] = False
                st["manual"] = True
                st["last_change_ts"] = time.time()
                write_state(st)
                ok = enter_android_fullscreen(cli, win)
            else:
                ok = cli.set_fullscreen(win["id"], on=True)
        return 0 if ok else 1
    finally:
        cli.close_conn()


def _android_front(cli):
    """Az elöl lévő Android ablak handle-je (dict), ha van."""
    w = pth_toplevels.active_window(cli.snapshot())
    if w and pth_toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized"):
        return w
    return None


def _front_package():
    """Az elöl lévő Android-app csomagja friss ablaklistából (a gyógyító szál kérdezi)."""
    w = pth_toplevels.active_window(pth_toplevels.list_windows())
    aid = str((w or {}).get("app_id") or "")
    return aid.split(".", 1)[1] if aid.lower().startswith("waydroid.") and not w.get("minimized") else ""


def run(cli=None, stream=None, st_path=None, blocked_fn=None, enter_fn=None,
        exit_fn=None, stop_flag=None, clock_fn=None, select_fn=None,
        self_action_cooldown_s=SELF_ACTION_COOLDOWN_S, verify_s=VERIFY_S, healer=None, bars=None, activity=None):
    own_cli = cli is None
    if own_cli:
        if not os.environ.get("WAYLAND_DISPLAY"):
            print("fullscreen_watch: nincs WAYLAND_DISPLAY", file=sys.stderr)
            return 1
        if not TEST_CMD and not os.path.isfile(ROOT_HELPER):
            return 0
    stop = stop_flag if stop_flag is not None else []
    wake_r = -1
    if own_cli:
        # A select a jelkezelő után magától folytatódna: a leállító jel egy csövön ébreszti fel
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_w, False)
        signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)
        signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=2.0)
        except OSError:
            return 1
    if stream is None:
        stream = _Stream()
    _clock = clock_fn or time.monotonic
    _select = select_fn or select.select
    _enter = enter_fn or enter_android_fullscreen
    _exit = exit_fn or exit_android_fullscreen

    if healer is None and own_cli:
        healer = pth_codec.Healer(front_fn=_front_package)
    if bars is None and own_cli:
        bars = pth_bars.Keeper()
    if activity is None and own_cli:
        activity = Activity(stream.tell)
    told_win = None         # az elöl lévő ablak, amelyről a figyelő tud
    retry_at = 0.0
    start_failures = 0
    reconcile_pending = False
    pending_enter = False
    pending_app_id = ""
    pending_pkg = ""
    auto_keys = set()       # appok, amelyek automatikus teljes képernyőből kerültek háttérbe
    last_key = ""           # a legutóbb elöl látott app (csomag, ennek híján ablakazonosító)
    verify_at = None        # az esedékes egyeztetés ideje (eseményenként legfeljebb egy)
    verify_tries = 0
    self_action_until = 0.0
    dead_at = None          # a kettős Android-ablak régebbijének bezárási ideje
    dead_done = set()
    st = read_state(st_path)
    st.update({"auto": False, "android_fs": None, "pkg": "", "ime_top": 0})
    write_state(st, st_path)

    def _is_blocked(now_m, sz_val):
        if callable(blocked_fn):
            return bool(blocked_fn(now_m, sz_val))
        if now_m < self_action_until:
            return True
        if os.environ.get("PTH_TEST"):
            return False
        return enter_blocked(
            time.time(),
            rt_mtime=_runtime_state_mtime(),
            android_sz=sz_val,
            rest_sz=pth_android.fixed_display_size(),
        )

    def _clear_pending():
        nonlocal pending_enter, pending_app_id, pending_pkg
        pending_enter = False
        pending_app_id = ""
        pending_pkg = ""

    def _arm_verify():
        nonlocal verify_at, verify_tries
        verify_at = _clock() + float(verify_s)
        verify_tries = 0

    def _verify(front_win, now_m):
        """Egyszeri összevetés: ha az ablak nem követte az appot, közvetlen javítás."""
        nonlocal verify_at, verify_tries, self_action_until
        if verify_at is None or now_m < verify_at:
            return
        if front_win is None or pending_enter:
            verify_at = None
            return
        cur = read_state(st_path)      # a kézi kilépés / ⛶ közben is íródhatott
        cur["android_fs"] = st.get("android_fs")
        win_fs = bool(front_win.get("fullscreen"))
        if (cur.get("manual") and not win_fs
                and time.time() - cur.get("last_change_ts", 0.0) > MANUAL_SETTLE_S):
            cur["manual"] = st["manual"] = False
            write_state(cur, st_path)
        want = mismatch(cur, win_fs)
        if want is True and _is_blocked(now_m, None) and verify_tries < VERIFY_BLOCKED_TRIES:
            verify_tries += 1
            verify_at = now_m + VERIFY_BLOCKED_RETRY_S
            return
        verify_at = None
        if want is None:
            return
        ok = bool(cli.set_fullscreen(front_win["id"], on=want))
        self_action_until = _clock() + float(self_action_cooldown_s)
        log(f"egyeztetés: ablak {'teljes' if want else 'kicsi'} {'ok' if ok else 'hiba'}: {last_key}")

    def _maybe_fire_pending(front_win, now_m):
        nonlocal st, self_action_until
        if not pending_enter:
            return
        if front_win is None:
            _clear_pending()
            return
        f_aid = str(front_win.get("app_id") or "")
        if pending_app_id and f_aid and f_aid != pending_app_id:
            _clear_pending()
            return
        cur = read_state(st_path)
        if cur.get("suppressed") or bool(front_win.get("fullscreen")):
            _clear_pending()
            return
        if st.get("android_fs") is not True:
            _clear_pending()
            return
        if _is_blocked(now_m, None):
            return
        # Zár lejárt, ugyanaz az app még mindig teljes képernyős, nem kézzel kilépett → belépés!
        _clear_pending()
        st["suppressed"] = False
        st["auto"] = True
        st["app_id"] = f_aid
        if pending_pkg:
            st["pkg"] = pending_pkg
        if not os.environ.get("PTH_TEST"):
            pth_android.touch_runtime_state()
        st["last_change_ts"] = time.time()
        write_state(st, st_path)
        ok = _enter(cli, front_win)
        self_action_until = _clock() + float(self_action_cooldown_s)
        _arm_verify()
        log(f"enter(pending) {'ok' if ok else 'hiba'}: {st['app_id']}")

    try:
        while not getattr(cli, "finished", False) and not stop:
            front = _android_front(cli)
            now = _clock()
            old_ids = pth_toplevels.dead_android_ids(cli.snapshot())
            dead_done &= set(old_ids)      # a kompozitor a megszűnt ablak számát újra kiosztja
            dead = [i for i in old_ids if i not in dead_done]
            if not dead:
                dead_at = None
            elif dead_at is None:
                dead_at = now + DEAD_WINDOW_S      # az új ablak előbb rajzoljon
            elif now >= dead_at:
                dead_at = None
                for wid in dead:
                    dead_done.add(wid)
                    cli.close_surface(wid)
                log(f"régi, halott Android-ablak bezárva: {len(dead)}")
                continue
            if front is not None and not stream.alive() and now >= retry_at:
                if stream.start():
                    start_failures = 0
                    reconcile_pending = True
                    if bars is not None:
                        bars.forget()
                    if activity is not None:
                        activity.start()
                    log("figyelés indul: " + str(front.get("app_id")))
                else:
                    start_failures += 1
                    delay = next_retry_delay(start_failures)
                    retry_at = now + delay
                    if start_failures <= len(RETRY_BACKOFF_STEPS):
                        log(f"figyelés indítása sikertelen ({start_failures}. próba), újrapróbálás {delay:.0f} mp múlva")
            elif front is None:
                start_failures = 0
                _clear_pending()
                if activity is not None:
                    activity.stop()
                if stream.alive():
                    stream.stop()
                    # A fájlból újra: a nav.py közben jelezhetett kézi kilépést („suppressed”),
                    # azt a memóriabeli másolat nem írhatja felül
                    st = read_state(st_path)
                    st["android_fs"] = None
                    st["pkg"] = ""      # nincs élő adat: a fejléc ne higgyen a réginek
                    st["ime_top"] = 0
                    write_state(st, st_path)
                    reconcile_pending = False
                verify_at = None

            win_now = front and (front.get("id"), front.get("app_id"), bool(front.get("fullscreen")))
            if win_now != told_win:
                if activity is not None and told_win and win_now and stream.alive():
                    stream.tell("poke")     # ablak- vagy appváltás érintés nélkül is lehet
                told_win = win_now

            # A1: új sor nélkül is nézzük meg, lejárt-e a zár egy függőben lévő fs=1 kérésnél
            if pending_enter:
                _maybe_fire_pending(front, now)
            _verify(front, now)
            if bars is not None:
                bars.feed(pth_bars.wanted(front, read_state(st_path)), now)

            fds = [cli.sock.fileno()]
            if wake_r >= 0:
                fds.append(wake_r)
            if stream.alive():
                fds.append(stream.fileno())
            if activity is not None and activity.fileno() >= 0:
                fds.append(activity.fileno())
            timeout = None
            if pending_enter:
                timeout = PENDING_POLL_S
            elif front is not None and not stream.alive():
                timeout = max(0.2, retry_at - now)
            if dead_at is not None:
                left = max(0.02, dead_at - now)
                timeout = left if timeout is None else min(timeout, left)
            if verify_at is not None:
                left = max(0.02, verify_at - now)
                timeout = left if timeout is None else min(timeout, left)
            if bars is not None and bars.due is not None:
                left = max(0.02, bars.due - now)
                timeout = left if timeout is None else min(timeout, left)
            try:
                r, _, _ = _select(fds, [], [], timeout)
            except InterruptedError:
                continue
            if activity is not None and activity.fileno() in r:
                activity.pump()
            if cli.sock.fileno() in r:
                cli.pump_nonblocking()
                front_after = _android_front(cli)
                if pending_enter and (
                    front_after is None
                    or str(front_after.get("app_id") or "") != pending_app_id
                    or bool(front_after.get("fullscreen"))
                ):
                    _clear_pending()
            if stream.alive() and stream.fileno() in r:
                lines = stream.read_lines()
                if lines is None:
                    stream.stop()
                    retry_at = _clock() + RETRY_S
                    continue
                for ln in lines:
                    codec = pth_codec.parse_codec_line(ln)
                    if codec is not None:
                        if healer is not None:
                            healer.on_event(*codec)
                        continue
                    val, sz_val, pkg_val = parse_event_ex(ln)
                    if val == "frozen":
                        _clear_pending()
                        stream.stop()
                        retry_at = _clock() + RETRY_S
                        break
                    front = _android_front(cli)
                    if front is None:
                        _clear_pending()
                        continue
                    front_aid = str(front.get("app_id") or "")
                    cur = read_state(st_path)   # a nav.py / header közben frissíthette az állapotot
                    st["ime_top"] = parse_ime_top(ln)
                    if val is None:
                        if st["ime_top"] != cur.get("ime_top"):
                            write_state(dict(cur, ime_top=st["ime_top"]), st_path)
                        # Billentyűzet / engedélykérő van fókuszban, vagy ismeretlen a formátum:
                        # az alatta lévő app állapota nem változott
                        if not pkg_val:
                            log("ismeretlen dumpsys formátum (fs=?) – lásd: pi5-touch-home-root waydroid-info")
                        continue
                    key = pkg_val or front_aid
                    st.update({
                        "suppressed": cur.get("suppressed", False),
                        "auto": cur.get("auto", st.get("auto")),
                        "manual": cur.get("manual", False),
                        "last_change_ts": cur.get("last_change_ts", 0.0),
                    })
                    if last_key and key != last_key:
                        # Másik Android-app került előtérbe ugyanabban az ablakban
                        if st.get("auto"):
                            auto_keys.add(last_key)
                        else:
                            auto_keys.discard(last_key)
                        _clear_pending()
                        st["android_fs"] = None
                        st["suppressed"] = False
                        st["auto"] = key in auto_keys
                        reconcile_pending = True
                    last_key = key
                    st["app_id"] = front_aid
                    if pkg_val:
                        if pkg_val != st.get("pkg"):
                            st["pkg_ts"] = time.time()
                        st["pkg"] = pkg_val
                    now_m = _clock()
                    blocked = _is_blocked(now_m, sz_val) if val is True else False
                    # Ha épp egy saját átmenet után vagyunk, a visszapattanó exit-et is elnyeljük
                    if val is False and now_m < self_action_until and not st.get("auto"):
                        _clear_pending()
                        st["android_fs"] = False
                        write_state(st, st_path)
                        _arm_verify()
                        continue
                    prev_fs = st.get("android_fs")
                    do_reconcile = reconcile_pending
                    reconcile_pending = False
                    action, st = decide(
                        st, val, bool(front.get("fullscreen")),
                        blocked=blocked, reconcile=do_reconcile,
                    )
                    if val is False:
                        _clear_pending()
                    elif (
                        val is True
                        and action is None
                        and blocked
                        and not st.get("suppressed")
                        and not bool(front.get("fullscreen"))
                        and (prev_fs is False or (do_reconcile and st.get("auto")))
                    ):
                        # A1: ne vesszen el a zár alatt érkező valódi belépés-kérés!
                        pending_enter = True
                        pending_app_id = front_aid
                        pending_pkg = pkg_val or st.get("pkg") or ""
                    if action:
                        _clear_pending()
                        if not os.environ.get("PTH_TEST"):
                            pth_android.touch_runtime_state()
                        st["last_change_ts"] = time.time()
                        write_state(st, st_path)
                        if action == "enter":
                            ok = _enter(cli, front)
                        else:
                            ok = _exit(cli, front)
                        self_action_until = _clock() + float(self_action_cooldown_s)
                        log(f"{action} {'ok' if ok else 'hiba'}: {st['app_id']}")
                    _arm_verify()
                    write_state(st, st_path)
            elif pending_enter:
                _maybe_fire_pending(_android_front(cli), _clock())
    finally:
        if own_cli:
            stream.stop()
            cli.close_conn()
    return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == "state":
        print(json.dumps(read_state(), ensure_ascii=False))
        return 0
    if len(argv) >= 2 and argv[1] == "toggle":
        return toggle_active_fullscreen()
    if len(argv) == 1:
        return run()
    print("Használat: fullscreen_watch.py [state | toggle]", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
