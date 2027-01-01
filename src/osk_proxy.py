#!/usr/bin/env python3
"""Pi5 Touch Home – Wayland proxy és sima animáció a squeekboard billentyűzethez.

Feladatai:
  1. A squeekboard zwlr_layer_surface_v1.set_exclusive_zone kérését 0-ra írja felül,
     így a labwc nem zsugorítja át a Kezdőlapot és a maximalizált appokat, és nem
     keletkezik 0,5 mp-es fekete kompozitor-rés nyitáskor/záráskor.
  2. Saját másodlagos Wayland-kapcsolaton (wl_shm memfd) ~160 ms-os alulról felfelé /
     lefelé csúszó animációt játszik a billentyűzet utolsó renderelt képéből,
     anélkül, hogy az alsó navigációs sávot (waybar) lefedné.
  3. Normál Linux / Chromium / PWA ablakoknál (amelyeknél a belső tartalom alul
     takarásba kerülhet) az animáció takarásában méretezi át és állítja vissza az
     ablakot (W-C-A-k / W-C-A-j), így sem fekete, sem fehér villanás nem látszik.
     A félre vagy negyedbe tett ablak a saját oldalán megy föl, és a helyére tér vissza.
     A Launcher és a Waydroid (hwcomposer) mérete érintetlen marad.
"""
import array
import collections
import contextlib
import glob
import json
import mmap
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows unit tesztek
    fcntl = None

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bar_touch as pth_bar_touch  # noqa: E402

try:
    import design as pth_design
    import display as pth_display
    import edge_glow as pth_edge_glow
    import event_log as pth_event_log
    import osk_layout as pth_osk_layout
    import settings as pth_settings
    import toplevels as pth_toplevels
    import waybar_nav as pth_waybar_nav
except Exception:  # pragma: no cover - izolált tesztben opcionális
    pth_design = pth_display = pth_edge_glow = pth_event_log = pth_osk_layout = pth_settings = pth_toplevels = pth_waybar_nav = None


OPEN_ANIM_S = 0.165
CLOSE_ANIM_S = 0.155
CLOSE_WAIT_TIMEOUT_S = 0.25
SWAP_HOLD_S = 0.025
PROBE_CUTOFF_S = 0.08
AVOID_RESTORE_TIMEOUT_S = 0.24
AVOID_RESTORE_MIN_S = 0.14
# A mező fókuszvesztése után ennyivel kezdjük a takarásban az ablak visszaállítását. A squeekboard
# maga kb. 200 ms-ot vár a bezárással; mezőről mezőre lépésnél az új fókusz ennél jóval előbb megjön.
FOCUS_LOST_RESTORE_S = 0.06
# Ha a billentyűzet a fókuszvesztés után mégis kint marad (kézzel nyitották), az ablak visszakerül fölé
FOCUS_LOST_KEEP_S = 0.6
# Az elrejtő gomb után ennyi ideig a billentyűzet helye még elnyeli az érintést: az ujj második,
# akaratlan koppintása különben az alatta lévő ablakot tenné aktívvá (két ablaknál a másikat)
HIDE_GUARD_S = 0.4
TOGGLE_GUARD_S = 0.5     # a sáv X-ének dupla koppintása: a második érintés ne nyissa újra
OPEN_PENDING_S = 1.0     # kézi nyitás után legfeljebb eddig várunk a megjelenésre, közben zárható
RELOAD_HOLD_S = 4.0      # kiosztásváltáskor legfeljebb eddig számít nyitottnak az újrainduló billentyűzet
VARIANT_HOLD_S = 0.6     # a sáv billentyűzet-gombjának ennyi nyomva tartása vált a két kiosztás között

# Wayland opkódok
WL_DISPLAY_ID = 1
WL_DISPLAY_SYNC = 0
WL_DISPLAY_GET_REGISTRY = 1
WL_REGISTRY_BIND = 0
WL_REGISTRY_EV_GLOBAL = 0

WL_COMPOSITOR_CREATE_SURFACE = 0
WL_COMPOSITOR_CREATE_REGION = 1
WL_SHM_CREATE_POOL = 0
WL_SHM_POOL_CREATE_BUFFER = 0
WL_SHM_POOL_DESTROY = 1
WL_SHM_POOL_RESIZE = 2
WL_BUFFER_DESTROY = 0

WL_SURFACE_DESTROY = 0
WL_SURFACE_ATTACH = 1
WL_SURFACE_DAMAGE = 2
WL_SURFACE_SET_OPAQUE_REGION = 4
WL_SURFACE_SET_INPUT_REGION = 5
WL_SURFACE_COMMIT = 6
WL_SURFACE_DAMAGE_BUFFER = 9

WL_REGION_DESTROY = 0

LAYER_SHELL_GET_LAYER_SURFACE = 0
LAYER_SURFACE_SET_SIZE = 0
LAYER_SURFACE_SET_ANCHOR = 1
LAYER_SURFACE_SET_EXCLUSIVE_ZONE = 2
LAYER_SURFACE_SET_MARGIN = 3
LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY = 4
LAYER_SURFACE_ACK_CONFIGURE = 6
LAYER_SURFACE_DESTROY = 7
LAYER_SURFACE_EV_CONFIGURE = 0

# zwp_input_method_v2: a kompozitor ezen jelzi a squeekboardnak a beviteli mező fókuszát
IMM_GET_INPUT_METHOD = 0
IM_EV_ACTIVATE = 0
IM_EV_DEACTIVATE = 1
IM_EV_SURROUNDING_TEXT = 2
IM_EV_TEXT_CHANGE_CAUSE = 3
IM_EV_CONTENT_TYPE = 4
IM_EV_DONE = 5

ANCHOR_BOTTOM_LR = 14  # BOTTOM(2) | LEFT(4) | RIGHT(8)
ANCHOR_TOP_LEFT = 5     # TOP(1) | LEFT(4)
ANCHOR_TOP_RIGHT = 9    # TOP(1) | RIGHT(8)
LAYER_TOP = 2
LAYER_OVERLAY = 3       # a gyorspanel rétege: az ő mezőjéhez a billentyűzet is ide, fölé kerül

# zwp_virtual_keyboard_v1 opkódok (elrejtő gomb szűréséhez)
VKM_CREATE_VIRTUAL_KEYBOARD = 0
VK_KEYMAP = 0
VK_KEY = 1
VK_DESTROY = 3
HIDE_KEY_KEYSYMS = ("F24", "XF86KbdInputAssistCancel")
# A squeekboard hexadecimális keysym-értékeket küld az XKB keymapban (pl. 0xffd5 = F24)
HIDE_KEY_KEYSYM_VALS = {0xFFD5, 0x10081265}
_XKB_KEY_RE = re.compile(r'key\s+<([A-Za-z0-9_]+)>\s*\{[^}]*\[\s*([A-Za-z0-9_]+)\s*\]')
_XKB_CODE_RE = re.compile(r'<([A-Za-z0-9_]+)>\s*=\s*(\d+)\s*;')
_XKB_ALIAS_RE = re.compile(r'alias\s+<([A-Za-z0-9_]+)>\s*=\s*<([A-Za-z0-9_]+)>\s*;')


def _is_target_keysym(sym, target_names, target_vals):
    if sym in target_names:
        return True
    if target_vals and sym.lower().startswith("0x"):
        try:
            return int(sym, 16) in target_vals
        except ValueError:
            return False
    return False


def parse_xkb_keysym_evdev_codes(keymap_text, target_keysyms=HIDE_KEY_KEYSYMS,
                                  target_values=None):
    """Kinyeri a megadott XKB keysymekhez (név vagy hex érték) tartozó evdev keycode-okat (`xkb_keycode - 8`)."""
    txt = str(keymap_text or "")
    if not txt:
        return set()
    targets = set(target_keysyms)
    if target_values is None:
        tvals = HIDE_KEY_KEYSYM_VALS if tuple(target_keysyms) == HIDE_KEY_KEYSYMS else set()
    else:
        tvals = set(target_values)
    names = {nm for nm, ks in _XKB_KEY_RE.findall(txt) if _is_target_keysym(ks, targets, tvals)}
    if not names:
        return set()
    # Feloldja az esetleges aliasokat (<A> = <B>)
    aliases = _XKB_ALIAS_RE.findall(txt)
    changed = True
    while changed:
        changed = False
        for a, b in aliases:
            if a in names and b not in names:
                names.add(b)
                changed = True
    out = set()
    for nm, code_s in _XKB_CODE_RE.findall(txt):
        if nm in names:
            code = int(code_s)
            if code >= 8:
                out.add(code - 8)
    return out

# Koppintás-alapú OSK kapu (7b kör: A rész)
TAP_ALLOW_WINDOW_S = 1.2      # koppintás után ennyi ideig engedélyezett az OSK nyitás
NEW_SIGNAL_AFTER_CLOSE_S = 0.45  # kézi bezárás után csak friss koppintás + új jelzés nyithatja újra
APP_SWITCH_GRACE_S = 0.35     # ablakváltás/indítás utáni indító koppintás figyelmen kívül hagyása
# Visszatartott (SUPPRESSED) billentyűzetnél a koppintás után legfeljebb ennyit várunk az app jelzésére. A mező jelzése
# azonnal nyit, a fókuszvesztés azonnal lezárja; kivárni csak azt kell, amire semmi nem jön (a már fókuszban lévő címsor).
# Mért fókuszvesztés: üres hely és link már a lenyomáskor, újratöltés 1–9 ms, új lap 16–23 ms (terhelt gépen is),
# lapváltás 42 ms a felengedés után. Egyetlen határidő a select()-ben, nincs folyamatos időzítő.
SUPPRESSED_TAP_SETTLE_S = 0.25
MAX_TAP_DURATION_S = 0.45     # ennél hosszabb érintés hosszú nyomás, nem beviteli koppintás
MAX_TAP_MOVE_PX = 24.0        # 720p-re vonatkozó max elmozdulás koppintásnál (skálázva)
BTN_TOUCH = 330               # Linux input.h: BTN_TOUCH (0x14a)
BTN_LEFT = 272                # Linux input.h: BTN_LEFT (0x110)
EV_SYN = 0
EV_KEY = 1
EV_ABS = 3
ABS_X = 0
ABS_Y = 1
ABS_MT_SLOT = 47
ABS_MT_POSITION_X = 53
ABS_MT_POSITION_Y = 54
ABS_MT_TRACKING_ID = 57
NETLINK_KOBJECT_UEVENT = 15
EVIOCGABS_BASE = 0x80184540
INPUT_EVENT_FMT = "<qqHHi"
INPUT_EVENT_SIZE = struct.calcsize(INPUT_EVENT_FMT)


def is_calculator_app_id(app_id):
    """Igaz, ha az ablak a GNOME Számológép (ott csak a sáv gombja hozhatja fel a billentyűzetet)."""
    aid = str(app_id or "").strip().lower()
    return aid in ("org.gnome.calculator", "gnome-calculator")


def is_input_uevent(raw_bytes):
    """Igaz, ha egy kernel/libudev netlink uevent az `input` alrendszert érinti (add/change/remove)."""
    if not raw_bytes:
        return False
    # A libudev (group 2) üzenetben a bináris fejléc után NUL-szeparált KEY=VAL párok vannak
    data = bytes(raw_bytes)
    has_subsys = b"SUBSYSTEM=input\x00" in data or data.endswith(b"SUBSYSTEM=input")
    if not has_subsys:
        return False
    return (
        b"ACTION=add\x00" in data
        or b"ACTION=change\x00" in data
        or b"ACTION=remove\x00" in data
    )


def map_abs_to_screen(raw_val, abs_min, abs_max, screen_span):
    """Nyers EV_ABS koordinátát logikai képernyő-pixelre képez (csak memóriában, döntés idejére)."""
    span = float(abs_max) - float(abs_min)
    if span <= 0.0 or screen_span <= 0:
        return None
    frac = max(0.0, min(1.0, (float(raw_val) - float(abs_min)) / span))
    return frac * float(screen_span)


def classify_touch_region(y_px, screen_h, bar_h, kb_h=0, kb_open=False):
    """Besorolja az érintés Y koordinátáját: `'bar' | 'osk' | 'app' | 'unknown'`."""
    if y_px is None or screen_h <= 0:
        return "unknown"
    sh = float(screen_h)
    bh = max(0.0, float(bar_h or 0))
    if y_px >= (sh - bh):
        return "bar"
    if kb_open and kb_h > 0 and y_px >= (sh - bh - float(kb_h)):
        return "osk"
    return "app"


class TouchGestureTracker:
    """Rövid, alig elmozduló érintés (koppintás) elkülönítése görgetéstől, hosszú nyomástól,
    alsó sávtól és magától a billentyűzettől.

    Adatvédelem: koordináták csak az aktív érintés idejére, memóriában élnek, és
    felengedéskor azonnal törlődnek.
    """

    def __init__(self, x_range=None, y_range=None,
                 max_duration_s=MAX_TAP_DURATION_S, max_move_px=MAX_TAP_MOVE_PX,
                 get_current_x=None, get_current_y=None):
        self.x_range = x_range  # (min, max) vagy None
        self.y_range = y_range  # (min, max) vagy None
        self.max_duration_s = float(max_duration_s)
        self.max_move_px = float(max_move_px)
        self.get_current_x = get_current_x
        self.get_current_y = get_current_y
        self._active = False
        self._slot = 0
        self._down_ts = 0.0
        self._pending_x = None
        self._pending_y = None
        self._down_x = None
        self._down_y = None
        self._cur_x = None
        self._cur_y = None
        self._max_dist = 0.0

    def _clear_coords(self):
        self._pending_x = None
        self._pending_y = None
        self._down_x = None
        self._down_y = None
        self._cur_x = None
        self._cur_y = None
        self._max_dist = 0.0
        self._down_ts = 0.0
        self._active = False

    def _to_px(self, raw_val, rng, span):
        if rng is None or raw_val is None or span <= 0:
            return None
        return map_abs_to_screen(raw_val, rng[0], rng[1], span)

    def _update_pos(self, px_x, px_y):
        if px_x is not None:
            self._cur_x = px_x
            if self._active and self._down_x is None:
                self._down_x = px_x
        if px_y is not None:
            self._cur_y = px_y
            if self._active and self._down_y is None:
                self._down_y = px_y
        if self._active and self._down_x is not None and self._down_y is not None:
            dx = (self._cur_x - self._down_x) if self._cur_x is not None else 0.0
            dy = (self._cur_y - self._down_y) if self._cur_y is not None else 0.0
            dist = (dx * dx + dy * dy) ** 0.5
            if dist > self._max_dist:
                self._max_dist = dist

    def feed(self, ev_type, code, value, now=None, screen_w=1280, screen_h=720,
             bar_h=56, kb_h=0, kb_open=False):
        """Feldolgoz egyetlen `(ev_type, code, value)` input eseményt.

        Visszaadja:
          - `("down", None)` érintés indulásakor
          - `("tap", "app")` érvényes, rövid, alig elmozduló koppintásnál
          - `("ignore", reason)` elvetett érintésnél (`ignored_bar` | `ignored_osk` | `ignored_drag` | `ignored_long_press`)
          - `None` ha az esemény nem zár vagy indít érintést
        """
        t = time.monotonic() if now is None else float(now)
        if ev_type == EV_ABS:
            if code == ABS_MT_SLOT:
                self._slot = int(value)
                return None
            if self._slot != 0 and code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID):
                return None
            if code in (ABS_X, ABS_MT_POSITION_X):
                px_x = self._to_px(value, self.x_range, screen_w)
                if self._active:
                    self._update_pos(px_x, None)
                else:
                    self._pending_x = px_x
            elif code in (ABS_Y, ABS_MT_POSITION_Y):
                px_y = self._to_px(value, self.y_range, screen_h)
                if self._active:
                    self._update_pos(None, px_y)
                else:
                    self._pending_y = px_y
            return None

        if ev_type == EV_KEY and code == BTN_TOUCH:
            if value == 1:
                if self._pending_x is None and callable(self.get_current_x):
                    try:
                        self._pending_x = self._to_px(self.get_current_x(), self.x_range, screen_w)
                    except OSError:
                        pass
                if self._pending_y is None and callable(self.get_current_y):
                    try:
                        self._pending_y = self._to_px(self.get_current_y(), self.y_range, screen_h)
                    except OSError:
                        pass
                self._active = True
                self._down_ts = t
                self._down_x = self._pending_x
                self._down_y = self._pending_y
                self._cur_x = self._pending_x
                self._cur_y = self._pending_y
                self._max_dist = 0.0
                return ("down", None)
            if value == 0:
                if not self._active:
                    self._clear_coords()
                    return None
                dur = t - self._down_ts
                down_y = self._down_y if self._down_y is not None else self._cur_y
                end_y = self._cur_y if self._cur_y is not None else self._down_y
                max_dist = self._max_dist
                self._clear_coords()

                r_down = classify_touch_region(down_y, screen_h, bar_h, kb_h=kb_h, kb_open=kb_open)
                r_end = classify_touch_region(end_y, screen_h, bar_h, kb_h=kb_h, kb_open=kb_open)
                if r_down == "bar" or r_end == "bar":
                    return ("ignore", "ignored_bar")
                if r_down == "osk" or r_end == "osk":
                    return ("ignore", "ignored_osk")
                if r_down == "unknown" and r_end == "unknown":
                    return ("ignore", "ignored_unknown_pos")
                move_lim = self.max_move_px * max(1.0, float(screen_h) / 720.0)
                if max_dist > move_lim:
                    return ("ignore", "ignored_drag")
                if dur > self.max_duration_s:
                    return ("ignore", "ignored_long_press")
                return ("tap", "app")
        return None


def _rt_dir():
    rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rdir, "pi5-touch-home")


def osk_pid_path():
    return os.path.join(_rt_dir(), "osk-proxy.pid")


SHOWN_STATES = ("HOLD_OPEN", "OPEN_SWAP", "OPEN", "CLOSE_AVOID", "CLOSE_WAIT_ANIM", "CLOSING_SLIDE")


def osk_state_path():
    return os.path.join(_rt_dir(), "osk-state.json")


def write_osk_state(shown, kb_h=0, is_open=None, closed_at=0.0, lifted=""):
    """Atomikusan kiírja, hogy a billentyűzet TÉNYLEG látható-e a képernyőn (koordináta nélkül).

    is_open, closed_at: a sáv gombjainak és a Vissza gombnak (lásd BarState). lifted: annak a teljes méretű ablaknak az
    azonosítója, amely most a billentyűzet fölé húzódva kisebb."""
    try:
        d = _rt_dir()
        os.makedirs(d, mode=0o700, exist_ok=True)
        p = osk_state_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"shown": bool(shown), "kb_h": max(0, int(kb_h or 0)), "pid": os.getpid(),
                       "open": bool(shown if is_open is None else is_open),
                       "closed_at": float(closed_at), "lifted": str(lifted or "")}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
        return True
    except OSError:
        return False


def read_osk_shown_state():
    """Visszaadja `True`/`False`, ha az élő proxy állapotfájlja elérhető; különben `None`."""
    try:
        with open(osk_state_path(), encoding="utf-8") as f:
            data = json.load(f)
        pid = int(data.get("pid") or 0)
        if pid <= 0:
            return None
        os.kill(pid, 0)
        return bool(data.get("shown", False))
    except (OSError, ValueError, TypeError):
        return None


def read_osk_lifted():
    """A billentyűzet fölé húzódott, valójában teljes méretű ablak azonosítója, vagy üres."""
    if not read_osk_shown_state():
        return ""
    try:
        with open(osk_state_path(), encoding="utf-8") as f:
            return str(json.load(f).get("lifted") or "")
    except (OSError, ValueError, TypeError, AttributeError):
        return ""


def read_osk_height():
    """A képernyőn lévő billentyűzet mért magassága képpontban; 0, ha nincs kint."""
    if not read_osk_shown_state():
        return 0
    try:
        with open(osk_state_path(), encoding="utf-8") as f:
            return max(0, int(json.load(f).get("kb_h") or 0))
    except (OSError, ValueError, TypeError):
        return 0


REOPEN_S = 15.0         # az újrainduló közvetítő (frissítés) legfeljebb ennyi idő után hozza vissza a nyitott billentyűzetet


def _reopen_path():
    return os.path.join(_rt_dir(), "osk-reopen")


def _leave_reopen():
    """A nyitott billentyűzettel leálló közvetítő üzenete az utódjának."""
    try:
        with open(_reopen_path(), "w", encoding="utf-8"):
            pass
    except OSError:
        pass


def _take_reopen():
    try:
        age = time.time() - os.stat(_reopen_path()).st_mtime
        os.unlink(_reopen_path())
        return 0 <= age <= REOPEN_S
    except OSError:
        return False


def titlebar_path():
    return os.path.join(_rt_dir(), "osk-titlebar")


def _open_titlebar_fifo():
    """A labwc jele (rc.xml, TitleBar és Icon): `t`, ha az ujj egy ablakfejlécre ment, `m`, ha az ikonja menüt nyitott. Az ilyen
    érintésből az app semmit nem kap, ezért a mezője sem jelezhetne rá."""
    path = titlebar_path()
    try:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        os.mkfifo(path, 0o600)
        return os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except (OSError, AttributeError) as e:
        sys.stderr.write(f"az ablakfejlécek jele nem elérhető: {e}\n")
        return None


def osk_ctl_path():
    return os.path.join(_rt_dir(), "osk-ctl.json")


@contextlib.contextmanager
def _ctl_file(flags):
    """A parancsok közös fájlja zárolva. Helyben ürül, nem cserélődik: így két küldő és az olvasó is ugyanazt látja."""
    with os.fdopen(os.open(osk_ctl_path(), flags, 0o600), "r+b", buffering=0) as f:
        if fcntl is not None:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield f


def _queue_ctl(msg):
    with _ctl_file(os.O_RDWR | os.O_CREAT | os.O_APPEND) as f:
        f.write(json.dumps(msg).encode() + b"\n")


def take_osk_ctl():
    """A beérkezett parancsok, küldési sorrendben; mindegyik csak egyszer."""
    try:
        with _ctl_file(os.O_RDWR) as f:
            rows = f.read().splitlines()
            f.truncate(0)
    except OSError:
        return []
    out = []
    for row in rows:
        try:
            msg = json.loads(row)
        except ValueError:
            continue
        if isinstance(msg, dict):
            out.append(msg)
    return out


def _overlay_open():
    return pth_waybar_nav is not None and pth_waybar_nav.overlay_open()


def _question_open(win):
    """Az X után kérdező app („Menti a változtatásokat?”): a kérdésre tett koppintás nem a szövegmezőnek szól."""
    if not win or pth_waybar_nav is None or not pth_waybar_nav.read_launcher_state()["asking"]:
        return False
    import close_question as pth_close
    bus = pth_close.Bus()
    try:
        return bool(pth_close.asking([win], bus))
    finally:
        bus.close()


def send_osk_ctl(cmd, **data):
    """Könnyű jelzés küldése a futó `osk_proxy.py`-nak (`toggle` a gomb lenyomásának `at` idejével | `show`: csak nyit | `hide`: csak zár |
    `panel`: kinyílt a Gyorsbeállítások | `panel_field`: a gyorspanel egy mezője kéri | `launcher_allow` | `launcher_hide` | `reload`: új kiosztás betöltése |
    `reload_show`: ugyanez, és a billentyűzet előjön | `restyle`: új színek, a nyitott billentyűzet előbb becsukódhat)."""
    try:
        with open(osk_pid_path(), encoding="utf-8") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    try:
        _queue_ctl({"cmd": str(cmd), **data})
        os.kill(pid, signal.SIGUSR1)
        return True
    except OSError:
        return False


PANEL_GONE_S = 0.25     # ennyi idő alatt csúszik le a Gyorsbeállítások, és kapja vissza az app a fókuszt


def panel_is_open():
    """Igaz, ha nyitva van egy felületi panel (gyorspanel, Otthon ablak, Összes app)."""
    st = pth_waybar_nav.read_launcher_state() if pth_waybar_nav is not None else {}
    return bool(st.get("qs_open") or st.get("panel_open"))


def close_panel(then_show=False):
    """A sáv billentyűzet-gombja a nyitott panelt (gyorspanel, Otthon, Összes app) is bezárja; `then_show`: a billentyűzet csak
    utána jön, hogy ne a panel mögött nyíljon ki. Hamis, ha nincs nyitott panel."""
    if not panel_is_open():
        return False

    def _run():
        pth_waybar_nav._activate_launcher_action("close-quick-settings")
        if then_show:
            time.sleep(PANEL_GONE_S)
            send_osk_ctl("show")
    threading.Thread(target=_run, daemon=True).start()
    return True


def has_touch_or_pointer_cap(key_cap_text):
    """Igaz, ha a `/sys/class/input/eventX/device/capabilities/key` sor tartalmaz BTN_TOUCH vagy BTN_LEFT bitet."""
    txt = str(key_cap_text or "").strip()
    if not txt:
        return False
    parts = txt.split()
    bits = 0
    for word in parts:
        try:
            bits = (bits << 64) | int(word, 16)
        except ValueError:
            return False
    return bool((bits & (1 << BTN_TOUCH)) or (bits & (1 << BTN_LEFT)))


def parse_input_events(data):
    """Nyers Linux `input_event` bájtokból `(ev_type, code, value)` hármasok listája."""
    out = []
    n = len(data) // INPUT_EVENT_SIZE
    for i in range(n):
        _sec, _usec, ev_type, code, value = struct.unpack_from(INPUT_EVENT_FMT, data, i * INPUT_EVENT_SIZE)
        out.append((ev_type, code, value))
    return out


def nullify_surface_attach(pkt):
    """Ha egy `SUPPRESSED` réteget bezárás előtt ürítünk ki, a `wl_surface.attach`
    buffer azonosítóját 0-ra írjuk, így a Wayland `new_id` sorrend megmarad, de
    egyetlen pixel sem jelenik meg a `labwc`-n."""
    if len(pkt) >= 12:
        _oid, sop = struct.unpack_from("<II", pkt, 0)
        op = sop & 0xFFFF
        if op == WL_SURFACE_ATTACH:
            return pkt[:8] + struct.pack("<I", 0) + pkt[12:]
    return pkt


class OskTapGate:
    """Tiszta állapotgép: Linux/böngésző appokban a billentyűzet csak koppintásra jön fel.

    Adatvédelem: koordinátát, szöveget vagy mezőtartalmat soha nem tárol és nem naplóz;
    kizárólag a megjelenés/eltiltás okát adja vissza.
    """

    def __init__(self, gate_enabled=True, allow_window_s=TAP_ALLOW_WINDOW_S,
                 switch_grace_s=APP_SWITCH_GRACE_S,
                 new_signal_after_close_s=NEW_SIGNAL_AFTER_CLOSE_S,
                 suppressed_settle_s=SUPPRESSED_TAP_SETTLE_S):
        self.gate_enabled = bool(gate_enabled)
        self.allow_window_s = float(allow_window_s)
        self.switch_grace_s = float(switch_grace_s)
        self.new_signal_after_close_s = float(new_signal_after_close_s)
        self.suppressed_settle_s = float(suppressed_settle_s)
        self.active_win_key = ""
        self.win_changed_at = -10.0
        self.last_tap_at = -10.0
        self._last_tap_bypassed_grace = False
        self._touch_active = False
        self._allow_active_touch = False
        self._touch_field_confirmed = False
        self._focus_return = False    # az érintés ablakot váltott: a mező jelzése csak a visszatérő fókusz, nem válasz
        self.titlebar_touch = False   # az utolsó érintés az ablakfejlécre vagy az ablakmenüre ment, nem az appba
        self._menu_open = False       # a fejléc ikonjának menüje nyitva: a következő érintés is a labwc-é
        self.pending_reveal_at = 0.0
        self.late_field_until = 0.0   # mező nélküli koppintás: ha eddig mező kap fókuszt, annak szólt
        self.user_tapped_this_window = False
        self.was_open_in_this_window = False
        self.manual_open = False
        self.manual_closed = False
        self.manual_closed_at = -10.0
        self.launcher_allow = False
        self.suppressed_pending = False
        self.overlay_touch = False    # az utolsó érintés a felület egy lebegő paneljére ment
        self.overlay_return = False   # a billentyűzet nyitva volt, csak a panel vette el a fókuszt
        self.panel_field = False      # a gyorspanel saját mezője kéri a billentyűzetet
        self.for_panel = False        # a kint lévő billentyűzet a panel mezőjéé

    def _clear_pending_reveal(self):
        self.pending_reveal_at = self.late_field_until = 0.0

    def _reveal_for_tap(self):
        self._clear_pending_reveal()
        self.user_tapped_this_window = True
        self.was_open_in_this_window = True
        self.suppressed_pending = False
        return "reveal_suppressed"

    def on_im_commit(self, has_field, field_update=False):
        """Input-method `done` esemény. A koppintásra válaszoló mező (frissítés vagy új fókusz) azonnal nyit: lenyomva tartott
        ujjnál a felengedéskor (`on_tap`), utána itt. A fókuszvesztés lezárja a várakozást, onnan csak új mező nyithat.

        Visszaadja: `reveal_suppressed` | `focus_lost` | None."""
        if not has_field:
            self._touch_field_confirmed = False
            returned = self._focus_return and not self._touch_active    # a koppintás elvette a visszatért fókuszt
            if returned:
                self._focus_return = False
            if not self.pending_reveal_at:
                if returned:
                    self.late_field_until = self.last_tap_at + self.allow_window_s
                return None
            self.pending_reveal_at = 0.0
            self.late_field_until = self.last_tap_at + self.allow_window_s
            return "focus_lost"
        if self._focus_return:
            return None
        if self._touch_active:
            self._touch_field_confirmed = True
        elif self.pending_reveal_at and self.suppressed_pending and not self.manual_closed and not self.overlay_touch:
            return self._reveal_for_tap()
        return None

    def on_titlebar_touch(self):
        """A labwc szerint az ujj egy ablakfejlécre ment. A jel a felengedés után is megjöhet, ezért a várakozást is törli."""
        self.titlebar_touch = True
        self._touch_field_confirmed = False
        self._clear_pending_reveal()
        if not self._touch_active:
            self.last_tap_at = -10.0
            self._last_tap_bypassed_grace = False

    def on_window_menu(self):
        """A fejléc ikonja menüt nyitott: a következő érintés a menüé, vagy azt csukja be."""
        self.on_titlebar_touch()
        self._menu_open = True

    def pending_reveal_timeout(self, now=None):
        """Mennyi idő múlva jár le a visszatartott koppintás ellenőrzése, vagy None."""
        if not self.pending_reveal_at:
            return None
        t = time.monotonic() if now is None else float(now)
        return max(0.0, self.pending_reveal_at - t)

    def on_late_field(self, now=None):
        """Mező kapott fókuszt, miközben a billentyűzet vissza van tartva. Igaz, ha az előző, még érvényes koppintás
        nyitotta meg (lassú oldal, hideg indulás): a squeekboard ilyenkor nem feltétlenül kezd új megjelenítést."""
        t = time.monotonic() if now is None else float(now)
        until, self.late_field_until = self.late_field_until, 0.0
        if t > until or not self.suppressed_pending or self.manual_closed or self.overlay_touch:
            return False
        if self._focus_return and t < self.last_tap_at + self.suppressed_settle_s:
            self.pending_reveal_at = self.last_tap_at + self.suppressed_settle_s
            return False
        self.user_tapped_this_window = True
        self.was_open_in_this_window = True
        self.suppressed_pending = False
        return True

    def on_panel_field(self):
        """A gyorspanel mezője kéri: a panel nem ablak, ezért az aktív app szabályai itt nem számítanak."""
        self.panel_field = True
        self.manual_closed = False
        self.manual_closed_at = -10.0
        self._clear_pending_reveal()
        self._touch_field_confirmed = False

    def on_window_changed(self, win_key, now=None):
        wk = str(win_key or "").strip()
        if wk == self.active_win_key:
            return "noop"
        t = time.monotonic() if now is None else float(now)
        # Egymás mellett álló ablakok: a másikba tett érintés már az ablakváltás alatt is tart!
        # Csempe/Appváltó indításkor a felengedés megelőzi az ablakváltást (_touch_active=False).
        self._allow_active_touch = self._focus_return = bool(self._touch_active)
        self._touch_field_confirmed = False
        self._clear_pending_reveal()
        self.active_win_key = wk
        self.win_changed_at = t
        self.last_tap_at = -10.0
        self._last_tap_bypassed_grace = False
        self.user_tapped_this_window = False
        self.was_open_in_this_window = False
        self.manual_open = False
        self.manual_closed = False
        self.manual_closed_at = -10.0
        self.suppressed_pending = False
        self.overlay_touch = False
        self.overlay_return = False
        if not wk.lower().startswith("io.pi5touchhome.launcher"):
            self.launcher_allow = False
        return "reset"

    def on_touch_down(self, overlay=False):
        """overlay: az érintéskor a Gyorsbeállítások vagy az Appváltó volt kint. A rétegpanel nem
        ablak, ezért az aktív ablak közben is az alatta lévő app: a panelre tett koppintás nem az
        app mezőjének szól, és a bezárásakor visszatérő fókusz nem nyithat billentyűzetet."""
        self._touch_active = True
        self._allow_active_touch = self._focus_return = False
        self._touch_field_confirmed = False
        self._clear_pending_reveal()
        self.titlebar_touch, self._menu_open = self._menu_open, False
        self.overlay_touch = bool(overlay)
        if not overlay:
            self.overlay_return = False

    @property
    def touch_active(self):
        return self._touch_active

    def on_touch_cancel(self):
        self._touch_active = False
        self._allow_active_touch = False
        self._touch_field_confirmed = False

    def on_launcher_allow(self, on):
        self.panel_field = False
        self.launcher_allow = bool(on)
        if on:
            self._clear_pending_reveal()
            self.manual_closed = False
            self.manual_closed_at = -10.0
            self.user_tapped_this_window = True
        else:
            self.manual_open = False

    def on_manual_close(self, now=None):
        t = time.monotonic() if now is None else float(now)
        self._clear_pending_reveal()
        self._touch_field_confirmed = False
        self.manual_closed = True
        self.manual_closed_at = t
        self.manual_open = False
        self.launcher_allow = False
        self.panel_field = False
        self.last_tap_at = -10.0
        self._last_tap_bypassed_grace = False
        self.suppressed_pending = True

    def on_panel_open(self):
        """Kinyílt a Gyorsbeállítások: a billentyűzet becsukódik, és az appra visszatérő fókusz nem hozza
        vissza. A következő, már nem a panelre tett koppintás a szokásos módon nyitja."""
        self._clear_pending_reveal()
        self._touch_field_confirmed = False
        self.overlay_touch = True
        self.overlay_return = False
        self.panel_field = False
        self.manual_open = False
        self.manual_closed = False
        self.manual_closed_at = -10.0
        self.launcher_allow = False
        self.last_tap_at = -10.0
        self._last_tap_bypassed_grace = False
        self.user_tapped_this_window = False
        self.was_open_in_this_window = False

    def on_reload(self):
        """A csukott billentyűzet újraindul (új szín, kiosztás): a korábbi koppintás nem ennek szólt."""
        self._clear_pending_reveal()
        self._touch_field_confirmed = False
        self.last_tap_at = -10.0
        self._last_tap_bypassed_grace = False
        self.overlay_return = False
        self.user_tapped_this_window = False
        self.was_open_in_this_window = False

    def on_tap(self, now=None, is_calculator=False, has_field=True):
        t = time.monotonic() if now is None else float(now)
        bypass_grace = self._allow_active_touch
        confirmed = self._touch_field_confirmed
        self._touch_active = False
        self._allow_active_touch = False
        self._touch_field_confirmed = False
        self._clear_pending_reveal()
        if self.overlay_touch:
            return "ignored_overlay"
        if self.titlebar_touch:
            return "ignored_titlebar"
        if is_calculator:
            return "ignored_calculator"
        if not bypass_grace and (t - self.win_changed_at) <= self.switch_grace_s:
            return "ignored_switch_tap"
        if self.manual_closed:
            # Tartalék szabály: kézi bezárás után a sima koppintás NEM nyitja vissza a
            # visszatartott réteget (linkre koppintva nem ugrik vissza). Csak a sáv gombja
            # vagy friss koppintás után érkező új input-method jelzés hozza fel.
            self.last_tap_at = t
            self._last_tap_bypassed_grace = bypass_grace
            return "ignored_manual_closed"
        if self.suppressed_pending:
            self.last_tap_at = t
            self._last_tap_bypassed_grace = bypass_grace
            if not has_field:
                self.late_field_until = t + self.allow_window_s
                return "ignored_focus_lost"
            if confirmed or self.suppressed_settle_s <= 0.0:
                return self._reveal_for_tap()
            self.pending_reveal_at = t + self.suppressed_settle_s
            return "pending_suppressed"
        self.last_tap_at = t
        self._last_tap_bypassed_grace = bypass_grace
        return "armed"

    def resolve_pending_reveal(self, has_field, now=None):
        """A koppintásra a határidőig semmilyen jelzés nem jött: a fókuszban maradt mezőre (például a címsorra) szólhatott,
        ezért nyit. Ha nincs mező, várakozás a későn fókuszálóra (`on_late_field`)."""
        if not self.pending_reveal_at:
            return None
        t = time.monotonic() if now is None else float(now)
        if t < self.pending_reveal_at:
            return None
        self.pending_reveal_at = 0.0
        if not self.suppressed_pending or self.manual_closed or self.overlay_touch:
            return None
        if not has_field:
            self.late_field_until = self.last_tap_at + self.allow_window_s
            return "focus_lost"
        return self._reveal_for_tap()

    def decide_open(self, now=None, is_android=False, is_launcher=False, is_calculator=False, has_field=True):
        """has_field: van-e fókuszban szövegmező. Enélkül a billentyűzet csak kérésre jöhet: a squeekboard induláskor
        magától is megmutatja magát egy pillanatra."""
        t = time.monotonic() if now is None else float(now)
        self.for_panel = self.panel_field
        if self.panel_field:
            self.suppressed_pending = False
            return True, "panel_field"
        if not has_field and not self.manual_open and not (self.launcher_allow and is_launcher):
            self.suppressed_pending = True
            return False, "no_field"
        if not self.gate_enabled:
            self.suppressed_pending = False
            return True, "fail_open"
        if self.overlay_return:
            self.overlay_return = False
            self.user_tapped_this_window = True
            self.was_open_in_this_window = True
            self.suppressed_pending = False
            return True, "overlay_return"
        if self.overlay_touch and not self.manual_open and not (self.launcher_allow and is_launcher):
            self.suppressed_pending = True
            return False, "overlay_focus_return"
        if is_android:
            self.suppressed_pending = False
            return True, "android"
        if self.manual_open:
            self.suppressed_pending = False
            return True, "manual_btn"
        if is_calculator:
            self.suppressed_pending = True
            return False, "calculator_manual_only"
        if self.launcher_allow and is_launcher:
            self.suppressed_pending = False
            return True, "launcher_tap"
        if self.manual_closed:
            if (
                self.last_tap_at > self.manual_closed_at
                and (t - self.last_tap_at) <= self.new_signal_after_close_s
            ):
                self.manual_closed = False
                self.manual_closed_at = -10.0
                self.user_tapped_this_window = True
                self.was_open_in_this_window = True
                self.suppressed_pending = False
                return True, "new_signal_after_manual_close"
            self.suppressed_pending = True
            return False, "manual_closed"
        if self.was_open_in_this_window and self.user_tapped_this_window:
            self.suppressed_pending = False
            return True, "typing_next_field"
        tap_after_switch = (
            self.last_tap_at > (self.win_changed_at + self.switch_grace_s)
            or (self._last_tap_bypassed_grace and self.last_tap_at >= self.win_changed_at)
        )
        if tap_after_switch and self._focus_return and t < self.last_tap_at + self.suppressed_settle_s:
            # A koppintás ablakot váltott, és annak a régi mezője kapta vissza a fókuszt: még kiderül, elveszti-e
            self.pending_reveal_at = self.last_tap_at + self.suppressed_settle_s
            self.suppressed_pending = True
            return False, "focus_return"
        if tap_after_switch and (t - self.last_tap_at) <= self.allow_window_s:
            self.user_tapped_this_window = True
            self.was_open_in_this_window = True
            self.suppressed_pending = False
            return True, "user_tap"
        self.suppressed_pending = True
        return False, "auto_focus_blocked"

    def on_osk_closed(self, by_focus_loss=True, overlay_open=False):
        """overlay_open: a most kint lévő panel vette el a fókuszt; utána a nyitott billentyűzet
        visszajön, hogy a panel bezárása után minden úgy legyen, mint előtte."""
        self._clear_pending_reveal()
        self._touch_field_confirmed = False
        self.overlay_return = bool(by_focus_loss and overlay_open and not self.for_panel)
        self.for_panel = self.panel_field = False
        self.suppressed_pending = False
        self.manual_open = False
        self.launcher_allow = False
        if by_focus_loss:
            self.user_tapped_this_window = False
            self.was_open_in_this_window = False
            self.manual_closed = False
            self.manual_closed_at = -10.0

    def on_manual_toggle(self, is_shown, is_suppressed, now=None):
        self._clear_pending_reveal()
        if is_shown:
            self.on_manual_close(now=now)
            return "hide"
        self.manual_closed = False
        self.manual_closed_at = -10.0
        self.manual_open = True
        self.user_tapped_this_window = True
        self.was_open_in_this_window = True
        if is_suppressed:
            self.suppressed_pending = False
            return "reveal_suppressed"
        return "show_dbus"


def wl_msg(obj_id, op, payload=b""):
    """Wayland vezetékes üzenet összeállítása (8 bájtos fejléc + 4-re igazított payload)."""
    sz = 8 + len(payload)
    return struct.pack("<II", obj_id, (sz << 16) | (op & 0xFFFF)) + payload


def wl_str(text):
    """Wayland string kódolása (<I hossz + NUL + 4 bájtos padding)."""
    b = text.encode("utf-8") + b"\x00"
    pad = (-len(b)) & 3
    return struct.pack("<I", len(b)) + b + (b"\x00" * pad)


def iter_wl_messages(buf):
    """Teljes Wayland-csomagok kinyerése a nyers bájtpufferből.

    Visszaad: (packets_list, remaining_bytes).
    """
    packets = []
    pos = 0
    n = len(buf)
    while n - pos >= 8:
        obj_id, size_op = struct.unpack_from("<II", buf, pos)
        size = size_op >> 16
        op = size_op & 0xFFFF
        if size < 8 or (size & 3) != 0:
            raise ValueError(f"érvénytelen Wayland csomagméret: {size} (oid={obj_id}, op={op})")
        if n - pos < size:
            break
        packets.append((obj_id, op, buf[pos:pos + size]))
        pos += size
    return packets, buf[pos:]


def patch_exclusive_zone(pkt, zone=0):
    """Felülírja egy zwlr_layer_surface_v1.set_exclusive_zone csomag zónaértékét."""
    if len(pkt) != 12:
        return pkt
    return pkt[:8] + struct.pack("<i", int(zone))


def patch_layer(pkt, layer):
    """Egy zwlr_layer_shell_v1.get_layer_surface kérés rétegének cseréje."""
    return pkt[:20] + struct.pack("<I", int(layer)) + pkt[24:] if len(pkt) >= 24 else pkt


def parse_registry_global(pkt):
    """Kinyeri a (name, interface, version) hármast egy wl_registry.global eseményből."""
    if len(pkt) < 20:
        return None
    name, slen = struct.unpack_from("<II", pkt, 8)
    if slen == 0 or 16 + slen > len(pkt):
        return None
    iface = pkt[16:16 + slen - 1].decode("utf-8", "replace")
    aligned = (slen + 3) & ~3
    if 16 + aligned + 4 > len(pkt):
        return None
    ver = struct.unpack_from("<I", pkt, 16 + aligned)[0]
    return name, iface, ver


def parse_registry_bind(pkt):
    """Kinyeri a (name, new_id) párt egy wl_registry.bind kérésből."""
    if len(pkt) < 24:
        return None
    name = struct.unpack_from("<I", pkt, 8)[0]
    new_id = struct.unpack_from("<I", pkt, len(pkt) - 4)[0]
    return name, new_id


def ease_out_cubic(t):
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def ease_in_cubic(t):
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (t ** 3)


def visible_slide_height(kb_h, progress, opening=True):
    """Kiszámítja az aktuálisan látható billentyűzet-magasságot (px) a csúszáshoz."""
    if kb_h <= 0:
        return 0
    e = ease_out_cubic(progress) if opening else ease_in_cubic(progress)
    return max(0, min(int(kb_h), round(int(kb_h) * e)))


def should_avoid_window(win):
    """Eldönti egy aktív toplevel ablakról, hogy az OSK-hoz át kell-e méretezni. Azt, hogy a nem teljes méretű ablak félre
    vagy negyedbe van-e téve, csak a labwc tudja: a szabad kis ablakot a parancsa (display.py) a helyén hagyja.

    A Launchert és a Waydroidot sosem méretezzük át (a Launcher maga gördül, a Waydroid
    hwcomposer pedig ~450 ms fekete villanást és 220dp-s sávosodást okoz átméretezéskor).
    """
    if not isinstance(win, dict):
        return False
    aid = str(win.get("app_id") or "")
    if not aid or win.get("minimized") or win.get("fullscreen"):
        return False
    if "pi5touchhome.Launcher" in aid:
        return False
    if pth_toplevels is not None and pth_toplevels.is_android_app_id(aid):
        return False
    return not aid.lower().startswith("waydroid")


def same_size(a, b, tol=8):
    return bool(a and b) and abs(int(a[0]) - int(b[0])) <= tol and abs(int(a[1]) - int(b[1])) <= tol


def animations_enabled():
    """Igaz, ha a felhasználói beállításokban az animációk engedélyezve vannak."""
    if pth_settings is None:
        return True
    try:
        cfg = pth_settings.load()
        return bool((cfg.get("display") or {}).get("animations", True))
    except Exception:
        return True


def _create_memfd(size, name="pth-osk-anim"):
    if hasattr(os, "memfd_create"):
        fd = os.memfd_create(name)
        os.ftruncate(fd, size)
        return fd
    f = tempfile.TemporaryFile()
    fd = os.dup(f.fileno())
    f.close()
    os.ftruncate(fd, size)
    return fd


def _recv_wl(sock):
    fds = []
    data, ancdata, _flags, _addr = sock.recvmsg(65536, socket.CMSG_SPACE(64 * 4))
    for level, ctype, cdata in ancdata:
        if level == socket.SOL_SOCKET and ctype == socket.SCM_RIGHTS:
            arr = array.array("i")
            arr.frombytes(cdata[:len(cdata) - (len(cdata) % arr.itemsize)])
            fds.extend(arr)
    return data, fds


def _send_wl(sock, data, fds=()):
    if not data and not fds:
        return
    anc = []
    if fds:
        arr = array.array("i", fds)
        anc.append((socket.SOL_SOCKET, socket.SCM_RIGHTS, arr))
    view = memoryview(data)
    sent = sock.sendmsg([view], anc)
    while sent < len(data):
        sent += sock.send(view[sent:])


def _render_slide_frame(dst_mv, dst_off, src_bytes, width, kb_h, stride, vis_h):
    """Kitölti a memfd puffert: felül (kb_h - vis_h) átlátszó sor, alatta a billentyűzet teteje."""
    vis_h = max(0, min(int(kb_h), int(vis_h)))
    total = kb_h * stride
    if vis_h <= 0:
        dst_mv[dst_off:dst_off + total] = b"\x00" * total
        return
    pad_bytes = (kb_h - vis_h) * stride
    if pad_bytes > 0:
        dst_mv[dst_off:dst_off + pad_bytes] = b"\x00" * pad_bytes
    copy_bytes = vis_h * stride
    if len(src_bytes) >= copy_bytes:
        dst_mv[dst_off + pad_bytes:dst_off + total] = src_bytes[:copy_bytes]


class AnimClient:
    """Másodlagos Wayland kliens a billentyűzet 60 FPS-es fel/le csúszó animációjához."""

    def __init__(self, real_display):
        self.real_display = real_display
        self.sock = None
        self.buf = b""
        self.next_id = 2
        self.globals = {}
        self.compositor_id = None
        self.shm_id = None
        self.layer_shell_id = None
        self.empty_region_id = None
        self.memfd = -1
        self.mm = None
        self.mm_size = 0
        self.pool_id = None
        self.buf_ids = [None, None]
        self.buf_w = 0
        self.buf_h = 0
        self.buf_stride = 0
        self.buf_idx = 0
        self.surf_id = None
        self.ls_id = None
        self.configured = False
        self.swallow = False
        self.layer = LAYER_TOP
        self.guard_size = None   # a két szél érintéselnyelő csíkja: (szélesség, magasság, felső hely)
        self.guard_ids = None    # (pool, buffer, ((surface, layer_surface) balra, jobbra))
        self.pending_vis_h = None
        self.pending_on_mapped = None
        self.src_frame = None
        self.sync_cbs = {}
        self._retry_after = 0.0
        self._retry_delay = 0.5

    def _alloc(self):
        oid = self.next_id
        self.next_id += 1
        return oid

    def connect(self):
        self._disconnect(fire_callbacks=False)
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        path = self.real_display if os.path.isabs(self.real_display) else os.path.join(rt, self.real_display)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(path)
        except OSError:
            s.close()
            raise
        self.sock = s
        reg_id = self._alloc()
        sync_id = self._alloc()
        self.sync_cbs[sync_id] = "init"
        _send_wl(s, wl_msg(WL_DISPLAY_ID, WL_DISPLAY_GET_REGISTRY, struct.pack("<I", reg_id))
                 + wl_msg(WL_DISPLAY_ID, WL_DISPLAY_SYNC, struct.pack("<I", sync_id)))
        deadline = time.monotonic() + 2.0
        while self.sock is not None and time.monotonic() < deadline and "init" in self.sync_cbs.values():
            if not self.pump(timeout=0.1):
                break
        if self.sock is None:
            raise OSError("AnimClient kapcsolat megszakadt inicializáláskor")
        for name, (iface, ver) in self.globals.items():
            if iface == "wl_compositor":
                self.compositor_id = self._alloc()
                _send_wl(s, wl_msg(reg_id, WL_REGISTRY_BIND,
                                   struct.pack("<I", name) + wl_str(iface) + struct.pack("<II", min(ver, 4), self.compositor_id)))
            elif iface == "wl_shm":
                self.shm_id = self._alloc()
                _send_wl(s, wl_msg(reg_id, WL_REGISTRY_BIND,
                                   struct.pack("<I", name) + wl_str(iface) + struct.pack("<II", 1, self.shm_id)))
            elif iface == "zwlr_layer_shell_v1":
                self.layer_shell_id = self._alloc()
                _send_wl(s, wl_msg(reg_id, WL_REGISTRY_BIND,
                                   struct.pack("<I", name) + wl_str(iface) + struct.pack("<II", 1, self.layer_shell_id)))
        if self.compositor_id:
            self.empty_region_id = self._alloc()
            _send_wl(s, wl_msg(self.compositor_id, WL_COMPOSITOR_CREATE_REGION,
                               struct.pack("<I", self.empty_region_id)))
        self._retry_delay = 0.5
        self._retry_after = 0.0

    def maybe_reconnect(self, now=None):
        """Exponenciális backoff-os újracsatlakozás bontott AnimClient socket után."""
        if self.sock is not None:
            return True
        now = time.monotonic() if now is None else float(now)
        if now < self._retry_after:
            return False
        try:
            self.connect()
            return True
        except OSError:
            self._disconnect(fire_callbacks=False)
            self._retry_after = now + self._retry_delay
            self._retry_delay = min(10.0, self._retry_delay * 2.0)
            return False

    def _ensure_pool(self, w, h, stride):
        frame_bytes = h * stride
        need = frame_bytes * 2
        if self.buf_w == w and self.buf_h == h and self.buf_stride == stride and self.pool_id is not None:
            return
        pkt = b""
        for bid in self.buf_ids:
            if bid is not None:
                pkt += wl_msg(bid, WL_BUFFER_DESTROY)
        if self.pool_id is not None:
            pkt += wl_msg(self.pool_id, WL_SHM_POOL_DESTROY)
        if self.mm is not None:
            self.mm.close()
            self.mm = None
        if self.memfd >= 0:
            os.close(self.memfd)
            self.memfd = -1
        self.memfd = _create_memfd(need)
        self.mm = mmap.mmap(self.memfd, need)
        self.mm_size = need
        self.pool_id = self._alloc()
        b0, b1 = self._alloc(), self._alloc()
        self.buf_ids = [b0, b1]
        self.buf_w, self.buf_h, self.buf_stride = w, h, stride
        pkt1 = pkt + wl_msg(self.shm_id, WL_SHM_CREATE_POOL, struct.pack("<Ii", self.pool_id, need))
        _send_wl(self.sock, pkt1, [self.memfd])
        pkt2 = (wl_msg(self.pool_id, WL_SHM_POOL_CREATE_BUFFER,
                       struct.pack("<IiIIII", b0, 0, w, h, stride, 0))
                + wl_msg(self.pool_id, WL_SHM_POOL_CREATE_BUFFER,
                         struct.pack("<IiIIII", b1, frame_bytes, w, h, stride, 0)))
        _send_wl(self.sock, pkt2)

    def show(self, frame, vis_h, on_mapped=None):
        """Megjeleníti vagy frissíti az animációs rétegfelületet adott látható magassággal."""
        if not self.sock or not self.layer_shell_id or not self.shm_id or not frame:
            if callable(on_mapped):
                on_mapped()
            return
        w, h, stride, _fmt, data = frame
        self.src_frame = frame
        try:
            self._ensure_pool(w, h, stride)
            self.pending_vis_h = int(vis_h)
            if self.surf_id is None:
                self.configured = False
                self.pending_on_mapped = on_mapped
                self.surf_id = self._alloc()
                self.ls_id = self._alloc()
                pkt = (wl_msg(self.compositor_id, WL_COMPOSITOR_CREATE_SURFACE, struct.pack("<I", self.surf_id))
                       + wl_msg(self.layer_shell_id, LAYER_SHELL_GET_LAYER_SURFACE,
                                struct.pack("<IIII", self.ls_id, self.surf_id, 0, self.layer) + wl_str("pth-osk-anim"))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_SIZE, struct.pack("<II", 0, h))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_ANCHOR, struct.pack("<I", ANCHOR_BOTTOM_LR))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_EXCLUSIVE_ZONE, struct.pack("<i", 0))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_MARGIN, struct.pack("<iiii", 0, 0, 0, 0))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY, struct.pack("<I", 0))
                       + wl_msg(self.surf_id, WL_SURFACE_SET_INPUT_REGION, struct.pack("<I", self._input_region()))
                       + wl_msg(self.surf_id, WL_SURFACE_SET_OPAQUE_REGION, struct.pack("<I", 0))
                       + wl_msg(self.surf_id, WL_SURFACE_COMMIT))
                _send_wl(self.sock, pkt)
            elif self.configured:
                self.pending_on_mapped = None
                self._commit_frame(vis_h, on_mapped=on_mapped)
            else:
                if on_mapped is not None:
                    self.pending_on_mapped = on_mapped
        except OSError:
            self._disconnect()
            if callable(on_mapped):
                on_mapped()

    def set_edge_guard(self, size):
        """Átlátszó, érintéselnyelő csík a két szélen, `size` = (szélesség, magasság, felső hely); None: nincs.

        Nyitott billentyűzetnél a Chromium saját húzós lépése így nem viszi el az oldalt."""
        if size == self.guard_size or not self.sock:
            return
        if not self.layer_shell_id or not self.shm_id or not self.compositor_id:
            return
        try:
            if self.guard_ids is not None:
                pool, buf, sides = self.guard_ids
                self.guard_ids = self.guard_size = None
                _send_wl(self.sock, b"".join(wl_msg(ls, LAYER_SURFACE_DESTROY) + wl_msg(surf, WL_SURFACE_DESTROY)
                                             for surf, ls in sides)
                         + wl_msg(buf, WL_BUFFER_DESTROY) + wl_msg(pool, WL_SHM_POOL_DESTROY))
            if size is None:
                return
            w, h, top = size
            fd = _create_memfd(w * h * 4)        # csupa nulla: teljesen átlátszó
            try:
                # A kompozitor az azonosítókat a felhasználás sorrendjében, növekvően várja
                pool, buf, *side_ids = (self._alloc() for _ in range(6))
                _send_wl(self.sock, wl_msg(self.shm_id, WL_SHM_CREATE_POOL, struct.pack("<Ii", pool, w * h * 4)), [fd])
            finally:
                os.close(fd)
            sides = (tuple(side_ids[:2]), tuple(side_ids[2:]))
            pkt = wl_msg(pool, WL_SHM_POOL_CREATE_BUFFER, struct.pack("<IiIIII", buf, 0, w, h, w * 4, 0))
            for (surf, ls), anchor in zip(sides, (ANCHOR_TOP_LEFT, ANCHOR_TOP_RIGHT), strict=True):
                pkt += (wl_msg(self.compositor_id, WL_COMPOSITOR_CREATE_SURFACE, struct.pack("<I", surf))
                        + wl_msg(self.layer_shell_id, LAYER_SHELL_GET_LAYER_SURFACE,
                                 struct.pack("<IIII", ls, surf, 0, LAYER_TOP) + wl_str("pth-osk-edge"))
                        + wl_msg(ls, LAYER_SURFACE_SET_SIZE, struct.pack("<II", w, h))
                        + wl_msg(ls, LAYER_SURFACE_SET_ANCHOR, struct.pack("<I", anchor))
                        + wl_msg(ls, LAYER_SURFACE_SET_EXCLUSIVE_ZONE, struct.pack("<i", -1))
                        + wl_msg(ls, LAYER_SURFACE_SET_MARGIN, struct.pack("<iiii", top, 0, 0, 0))
                        + wl_msg(ls, LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY, struct.pack("<I", 0))
                        + wl_msg(surf, WL_SURFACE_COMMIT))
            _send_wl(self.sock, pkt)
            self.guard_ids, self.guard_size = (pool, buf, sides), size
        except OSError:
            self._disconnect()

    def _on_guard_configure(self, ls, serial):
        _pool, buf, sides = self.guard_ids
        surf = next(s for s, side_ls in sides if side_ls == ls)
        w, h, _top = self.guard_size
        _send_wl(self.sock, wl_msg(ls, LAYER_SURFACE_ACK_CONFIGURE, struct.pack("<I", serial))
                 + wl_msg(surf, WL_SURFACE_ATTACH, struct.pack("<Iii", buf, 0, 0))
                 + wl_msg(surf, WL_SURFACE_DAMAGE_BUFFER, struct.pack("<iiii", 0, 0, w, h))
                 + wl_msg(surf, WL_SURFACE_COMMIT))

    def _input_region(self):
        """Üres régió: az érintés átmegy; 0 (nincs régió): a felület elnyeli (elrejtő gomb után)."""
        return 0 if self.swallow else (self.empty_region_id or 0)

    def _commit_frame(self, vis_h, on_mapped=None):
        if self.surf_id is None or self.src_frame is None or self.mm is None or self.sock is None:
            return
        w, h, stride, _fmt, data = self.src_frame
        idx = self.buf_idx
        self.buf_idx ^= 1
        off = idx * (h * stride)
        _render_slide_frame(self.mm, off, data, w, h, stride, vis_h)
        pkt = (wl_msg(self.surf_id, WL_SURFACE_ATTACH, struct.pack("<Iii", self.buf_ids[idx], 0, 0))
               + wl_msg(self.surf_id, WL_SURFACE_DAMAGE_BUFFER, struct.pack("<iiii", 0, 0, w, h))
               + wl_msg(self.surf_id, WL_SURFACE_SET_INPUT_REGION, struct.pack("<I", self._input_region()))
               + wl_msg(self.surf_id, WL_SURFACE_SET_OPAQUE_REGION, struct.pack("<I", 0))
               + wl_msg(self.surf_id, WL_SURFACE_COMMIT))
        if on_mapped is not None:
            cb = self._alloc()
            self.sync_cbs[cb] = on_mapped
            pkt += wl_msg(WL_DISPLAY_ID, WL_DISPLAY_SYNC, struct.pack("<I", cb))
        _send_wl(self.sock, pkt)

    def hide(self):
        if self.sock and self.ls_id is not None:
            pkt = (wl_msg(self.ls_id, LAYER_SURFACE_DESTROY)
                   + wl_msg(self.surf_id, WL_SURFACE_DESTROY))
            try:
                _send_wl(self.sock, pkt)
            except OSError:
                pass
        self.ls_id = None
        self.surf_id = None
        self.configured = False
        self.swallow = False
        self.pending_vis_h = None
        self.pending_on_mapped = None

    def _disconnect(self, fire_callbacks=True):
        """Kapcsolat és erőforrások tiszta lezárása (EOF / hiba esetén nem pörög a select)."""
        pending_cbs = []
        if fire_callbacks:
            if callable(self.pending_on_mapped):
                pending_cbs.append(self.pending_on_mapped)
            for cb in self.sync_cbs.values():
                if callable(cb):
                    pending_cbs.append(cb)
        if self.mm is not None:
            try:
                self.mm.close()
            except Exception:  # noqa: S110  # mmap lezárási takarítás bontáskor
                pass
            self.mm = None
        self.mm_size = 0
        if self.memfd >= 0:
            try:
                os.close(self.memfd)
            except OSError:
                pass
            self.memfd = -1
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self.buf = b""
        self.next_id = 2
        self.globals.clear()
        self.compositor_id = None
        self.shm_id = None
        self.layer_shell_id = None
        self.empty_region_id = None
        self.pool_id = None
        self.buf_ids = [None, None]
        self.buf_w = self.buf_h = self.buf_stride = 0
        self.buf_idx = 0
        self.surf_id = None
        self.ls_id = None
        self.guard_size = self.guard_ids = None
        self.configured = False
        self.pending_vis_h = None
        self.pending_on_mapped = None
        self.sync_cbs.clear()
        for cb in pending_cbs:
            try:
                cb()
            except Exception:  # noqa: S110  # függő szinkron callback legjobb erőfeszítéssel
                pass

    def close(self):
        self.hide()
        self._disconnect(fire_callbacks=False)

    def pump(self, timeout=0.0):
        if not self.sock:
            return False
        try:
            r, _, _ = select.select([self.sock], [], [], timeout)
            if not r:
                return True
            data, fds = _recv_wl(self.sock)
        except OSError:
            self._disconnect()
            return False
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass
        if not data:
            self._disconnect()
            return False
        self.buf += data
        try:
            pkts, self.buf = iter_wl_messages(self.buf)
            for oid, op, pkt in pkts:
                if oid == 2 and op == WL_REGISTRY_EV_GLOBAL:
                    g = parse_registry_global(pkt)
                    if g:
                        self.globals[g[0]] = (g[1], g[2])
                elif oid == self.ls_id and op == LAYER_SURFACE_EV_CONFIGURE:
                    serial = struct.unpack_from("<I", pkt, 8)[0]
                    _send_wl(self.sock, wl_msg(self.ls_id, LAYER_SURFACE_ACK_CONFIGURE, struct.pack("<I", serial)))
                    self.configured = True
                    if self.pending_vis_h is not None:
                        cb = self.pending_on_mapped
                        self.pending_on_mapped = None
                        self._commit_frame(self.pending_vis_h, on_mapped=cb)
                elif (self.guard_ids is not None and op == LAYER_SURFACE_EV_CONFIGURE
                      and any(oid == ls for _s, ls in self.guard_ids[2])):
                    self._on_guard_configure(oid, struct.unpack_from("<I", pkt, 8)[0])
                elif oid in self.sync_cbs and op == 0:
                    cb = self.sync_cbs.pop(oid)
                    if callable(cb):
                        cb()
        except (OSError, ValueError):
            self._disconnect()
            return False
        return True


class WindowAvoider:
    """Az aktív Linux-ablak villanásmentes átméretezése a billentyűzet fölé, és vissza a helyére.

    A két parancsot a display.py írja az rc.xml-be. KEY_UP az aktív ablakra hat, és a régiójával megjegyzi, honnan jött;
    KEY_DOWN minden így elmozdított ablakot visszatesz, a lerakottat és a hátul lévőt is, mást nem bánt (amit a gazda közben
    átméretezett, az már nincs a régióban). Ezért bármelyiket kétszer küldeni sem árt."""

    KEY_UP, KEY_DOWN = "k", "j"

    def __init__(self):
        self.ident = ""             # az elmozdított ablak; üres: nincs ilyen
        self.app_id = ""
        self.orig = None            # a mérete előtte
        self.full = False           # teljes méretű volt-e
        self.restore_started_at = 0.0
        self.restore_done_ev = threading.Event()
        self._restore_cancel = threading.Event()
        self._lock = threading.Lock()
        self._gen = 0
        self._open_cancel = threading.Event()

    def lifted_full(self):
        """A most kisebb, de valójában teljes méretű ablak azonosítója (`write_osk_state`)."""
        with self._lock:
            return self.ident if self.full else ""

    @staticmethod
    def _find(wins, ident, aid):
        return next((w for w in wins if w.get("app_id") == aid and str(w.get("identifier") or "") == ident), None)

    @staticmethod
    def _size(ident, aid, timeout):
        return pth_toplevels.query_toplevel_size(app_id=aid, timeout=timeout, **({"identifier": ident} if ident else {}))

    def _forget(self):
        self.ident, self.app_id, self.orig, self.full = "", "", None, False

    def cancel_open(self):
        """Érvényteleníti a még futó nyitási / 90 ms-os újrapróbálkozó szálat."""
        with self._lock:
            self._gen += 1
            self._open_cancel.set()

    def on_osk_opened(self):
        if pth_toplevels is None:
            return
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._open_cancel.set()
            cancel_ev = threading.Event()
            self._open_cancel = cancel_ev
            # Még futó visszaállítás (a fókusz mégis visszajött): ne nyomjon többet
            self._restore_cancel.set()
            prev_restore = None if self.restore_ready() else self.restore_done_ev

        def work():
            if prev_restore is not None:
                prev_restore.wait(AVOID_RESTORE_TIMEOUT_S)
            try:
                act = pth_toplevels.active_window(pth_toplevels.list_windows())
                if not should_avoid_window(act):
                    return
                aid, ident = act["app_id"], str(act.get("identifier") or "")
                size = self._size(ident, aid, 0.3)
            except OSError:
                return
            with self._lock:
                if self._gen != gen or cancel_ev.is_set():
                    return
                self.ident, self.app_id, self.orig, self.full = ident, aid, size, bool(act.get("maximized"))
            # Nagy terhelésnél a labwc eldobhatja a virtuális billentyűt: ha nem történt semmi, még egyszer.
            # start_restore / cancel_open azonnal megszakítja a 90 ms-os várakozást.
            for _try in range(2):
                pth_toplevels.press_key(self.KEY_UP, sleep_ms=20)
                if cancel_ev.wait(0.09):
                    return
                now = self._size(ident, aid, 0.15)
                if size and now and not same_size(now, size, tol=2):
                    return
            with self._lock:
                if self._gen == gen and size and now and not self.full:
                    self._forget()          # szabadon álló kis ablak: a helyén maradt, nincs mit visszatenni
        threading.Thread(target=work, daemon=True).start()

    def start_restore(self):
        """Visszateszi az elmozdított ablakot, akkor is, ha közben lerakták vagy más lett az aktív. Igaz: a látható ablak
        visszanövésére várunk (a billentyűzet addig takarásban marad)."""
        with self._lock:
            self._gen += 1
            self._open_cancel.set()
            ident, aid, orig = self.ident, self.app_id, self.orig
            self._forget()
        if not aid or pth_toplevels is None:
            return False
        try:
            w = self._find(pth_toplevels.list_windows(), ident, aid)
        except OSError:
            return False
        if not w or w.get("maximized"):
            return False
        front = bool(w.get("active")) and not w.get("minimized") and not w.get("fullscreen")
        with self._lock:
            self.restore_started_at = time.monotonic()
            done_ev = self.restore_done_ev = threading.Event()
            stop_ev = self._restore_cancel = threading.Event()

        def watch():
            pth_toplevels.press_key(self.KEY_DOWN, sleep_ms=5)
            if not front:
                done_ev.set()       # a lerakott ablak csak előhozáskor rajzolja újra magát
                return
            deadline, retried = self.restore_started_at + AVOID_RESTORE_TIMEOUT_S, False
            while time.monotonic() < deadline and not stop_ev.wait(0.025):
                if time.monotonic() - self.restore_started_at < AVOID_RESTORE_MIN_S:
                    continue
                if same_size(self._size(ident, aid, 0.06), orig, tol=16):
                    break
                if not retried:
                    retried = True
                    pth_toplevels.press_key(self.KEY_DOWN, sleep_ms=5)
            done_ev.set()

        threading.Thread(target=watch, daemon=True).start()
        return front

    def restore_ready(self):
        if self.restore_done_ev.is_set():
            return True
        return (time.monotonic() - self.restore_started_at) >= AVOID_RESTORE_TIMEOUT_S


class SqueekboardProxySession:
    """Egy squeekboard kliens ↔ labwc kapcsolat kezelése."""

    def __init__(self, client_sock, server_sock, anim, tap_gate=None, active_info_fn=None, avoider=None):
        self.cs = client_sock
        self.ss = server_sock
        self.anim = anim
        # Közös a kapcsolatok között: a squeekboard újraindulása után is tudjuk, mit kell visszaállítani
        self.avoider = avoider if avoider is not None else WindowAvoider()
        self.tap_gate = tap_gate if tap_gate is not None else OskTapGate(gate_enabled=False)
        self.active_info_fn = active_info_fn
        self.c_buf = b""
        self.c_fd_q = collections.deque()
        self.s_buf = b""

        self.registry_ids = set()
        self.globals_by_name = {}
        self.layer_shell_ids = set()
        self.shm_ids = set()
        self.vkm_ids = set()
        self.imm_ids = set()
        self.im_ids = set()
        self._im_pending = None      # a következő „done” által érvényesített fókuszállapot
        self._im_field_update = False  # az aktuális IM-kötegben volt-e mezőállapot-frissítés
        self.has_field = False       # van-e most fókuszban lévő szövegmező
        self._focus_lost_at = 0.0    # 0: van fókuszban lévő mező (vagy már kezeltük)
        self._pre_restored = False   # az ablak visszaállítása már a bezárási kérés előtt elindult
        self._pre_at = 0.0           # mikor kezeltük a fókuszvesztést (0: nincs függőben)
        self.vk_ids = set()
        self.vk_hide_keycodes = {}  # vk_id -> set(evdev keycode)
        self.shm_pools = {}      # pool_id -> {"fd": dup_fd, "size": int}
        self.shm_buffers = {}    # buf_id -> (pool_id, off, w, h, stride, fmt)

        self.active_ls_id = None
        self.active_surf_id = None
        self.pending_attach_buf = 0
        self.last_frame = None   # (w, h, stride, fmt, bytes)
        self.kb_h = 0

        # Állapot: IDLE | WAIT_CFG | SUPPRESSED | HOLD_OPEN | OPEN_SWAP | OPEN | CLOSE_AVOID | CLOSE_WAIT_ANIM | CLOSING_SLIDE | CLOSE_GUARD
        self.state = "IDLE"
        self.held_open = []      # list of bytes
        self.held_close = []     # list of bytes
        self.held_close_pools = set()    # held_close-ban váró WL_SHM_POOL_DESTROY azonosítók
        self.held_close_buffers = set()  # held_close-ban váró WL_BUFFER_DESTROY azonosítók
        self.anim_start = 0.0
        self.anim_dur = 0.0
        self.anim_from_h = 0
        self.swap_at = 0.0
        self._close_wait_at = 0.0
        self.last_vis_h = 0
        self._manual_hide_pending = False
        self.guard_until = 0.0   # az elrejtő gomb után eddig nyeli el az érintést a billentyűzet helye

    def _close_pool(self, pool_id):
        p = self.shm_pools.pop(pool_id, None)
        if p:
            try:
                os.close(p["fd"])
            except OSError:
                pass

    def close(self):
        self.avoider.cancel_open()
        while self.c_fd_q:
            fd = self.c_fd_q.popleft()
            try:
                os.close(fd)
            except OSError:
                pass
        for pid in list(self.shm_pools):
            self._close_pool(pid)
        self.shm_buffers.clear()
        self.vk_ids.clear()
        self.vk_hide_keycodes.clear()
        self.held_open.clear()
        self.held_close.clear()
        self.held_close_pools.clear()
        self.held_close_buffers.clear()
        for s in (self.cs, self.ss):
            try:
                s.close()
            except OSError:
                pass

    def _snapshot_buffer(self, buf_id):
        info = self.shm_buffers.get(buf_id)
        if not info:
            return None
        pool_id, off, w, h, stride, fmt = info
        pool = self.shm_pools.get(pool_id)
        if not pool or w <= 0 or h <= 0 or stride <= 0:
            return None
        need = off + h * stride
        try:
            with mmap.mmap(pool["fd"], max(pool["size"], need), access=mmap.ACCESS_READ) as mm:
                raw = bytes(mm[off:off + h * stride])
            return (w, h, stride, fmt, raw)
        except (OSError, ValueError):
            return None

    def _flush_held_open(self):
        if self.held_open:
            _send_wl(self.ss, b"".join(self.held_open))
            self.held_open.clear()

    def _flush_held_close(self):
        if self.held_close:
            _send_wl(self.ss, b"".join(self.held_close))
            self.held_close.clear()
        if self.held_close_pools:
            for pid in list(self.held_close_pools):
                self._close_pool(pid)
            self.held_close_pools.clear()
        if self.held_close_buffers:
            for bid in list(self.held_close_buffers):
                self.shm_buffers.pop(bid, None)
            self.held_close_buffers.clear()

    def _log_gate(self, action, reason):
        if pth_event_log is not None:
            pth_event_log.log_event("osk", "gate", "osk_proxy", action=str(action), reason=str(reason))

    def _active_flags(self):
        aid = ""
        if callable(self.active_info_fn):
            try:
                info = self.active_info_fn() or {}
                aid = str(info.get("app_id") or "").strip().lower()
            except Exception:
                aid = ""
        is_andr = (aid == "waydroid" or aid.startswith("waydroid."))
        is_launch = (aid == "io.pi5touchhome.launcher" or not aid)
        is_calc = is_calculator_app_id(aid)
        return is_andr, is_launch, is_calc

    def _flush_held_open_null(self):
        """Suppressed surface eldobása protokollhiba nélkül: a buffer ID 0 lesz, így semmi nem jelenik meg."""
        if self.held_open:
            patched = [nullify_surface_attach(p) for p in self.held_open]
            _send_wl(self.ss, b"".join(patched))
            self.held_open.clear()

    def reveal_suppressed(self, reason="user_tap"):
        if self.state != "SUPPRESSED" or (reason == "user_tap" and not self.has_field):
            return False
        self._log_gate("reveal", reason)
        self._begin_open_anim()
        return True

    def _begin_open_anim(self):
        # Csak a nyitás UTÁNI fókuszvesztés számít (kézi nyitásnál lehet, hogy nincs is mező)
        self._pre_restored, self._pre_at, self._focus_lost_at = False, 0.0, 0.0
        self.anim_dur = OPEN_ANIM_S if animations_enabled() else 0.0
        self.anim_start = time.monotonic()
        if self.anim_dur <= 0.0 or not self.last_frame or not self.anim.sock:
            self._flush_held_open()
            self.state = "OPEN"
            self.last_vis_h = self.kb_h
            self._avoid()
            return
        self.state = "HOLD_OPEN"
        self.last_vis_h = max(1, visible_slide_height(self.kb_h, 0.02, opening=True))
        self.anim.show(self.last_frame, self.last_vis_h)

    def _begin_close_anim(self):
        self.avoider.cancel_open()
        self._focus_lost_at = 0.0
        if not self.last_frame or self.kb_h <= 0 or not animations_enabled() or not self.anim.sock:
            # Takarás nélkül is vissza kell állítani az ablakot (kikapcsolt animációnál is)
            self._pre_restored, self._pre_at = False, 0.0
            self.avoider.start_restore()
            self._flush_held_close()
            self._finish_close()
            return
        pre, self._pre_restored, self._pre_at = self._pre_restored, False, 0.0
        if pre and self.avoider.restore_ready():
            self._start_close_cover()
            return
        if pre or self.avoider.start_restore():
            self.state = "CLOSE_AVOID"
            return
        self._start_close_cover()

    def _finish_close(self):
        """A billentyűzet lement. Az elrejtő gomb után a helye még egy pillanatig elnyeli az érintést."""
        self.last_vis_h = 0
        if time.monotonic() < self.guard_until and self.last_frame and self.anim.sock:
            self.anim.swallow = True
            self.anim.show(self.last_frame, 0)
            self.state = "CLOSE_GUARD"
            return
        self.anim.hide()
        self.state = "IDLE"

    def _start_close_cover(self):
        if not self.anim.sock or not self.anim.layer_shell_id:
            self._flush_held_close()
            self.state = "IDLE"
            self.last_vis_h = 0
            return
        self.state = "CLOSE_WAIT_ANIM"
        self._close_wait_at = time.monotonic()
        self.last_vis_h = self.kb_h
        self.anim.swallow = time.monotonic() < self.guard_until

        def mapped():
            if self.state == "CLOSE_WAIT_ANIM":
                self._flush_held_close()
                self.state = "CLOSING_SLIDE"
                self.anim_start = time.monotonic()
                self.anim_dur = CLOSE_ANIM_S

        self.anim.show(self.last_frame, self.kb_h, on_mapped=mapped)

    def handle_client(self):
        data, fds = _recv_wl(self.cs)
        if not data and not fds:
            return False
        if fds:
            self.c_fd_q.extend(fds)
        fd_q = self.c_fd_q
        self.c_buf += data
        pkts, self.c_buf = iter_wl_messages(self.c_buf)
        direct_out = []
        direct_fds = []

        def flush_direct():
            if direct_out or direct_fds:
                _send_wl(self.ss, b"".join(direct_out), direct_fds)
                for _fd in direct_fds:
                    try:
                        os.close(_fd)
                    except OSError:
                        pass
                direct_out.clear()
                direct_fds.clear()

        for oid, op, pkt in pkts:
            # Minden kliens -> szerver FD fogyasztása sorrendben
            if oid in self.shm_ids and op == WL_SHM_CREATE_POOL and fd_q:
                fd = fd_q.popleft()
                pool_id, size = struct.unpack_from("<Ii", pkt, 8)
                self._close_pool(pool_id)
                self.held_close_pools.discard(pool_id)
                try:
                    dup_fd = os.dup(fd)
                    self.shm_pools[pool_id] = {"fd": dup_fd, "size": size}
                except OSError:
                    pass
                direct_fds.append(fd)
                direct_out.append(pkt)
                continue

            if oid in self.vk_ids and op == VK_KEYMAP and fd_q:
                fd = fd_q.popleft()
                _fmt, km_size = struct.unpack_from("<II", pkt, 8)
                if 0 < km_size <= 2 * 1024 * 1024:
                    try:
                        with mmap.mmap(fd, km_size, access=mmap.ACCESS_READ) as mm:
                            km_txt = mm.read(km_size).rstrip(b"\x00").decode("utf-8", "replace")
                        self.vk_hide_keycodes[oid] = parse_xkb_keysym_evdev_codes(km_txt)
                    except (OSError, ValueError):
                        self.vk_hide_keycodes[oid] = set()
                direct_fds.append(fd)
                direct_out.append(pkt)
                continue

            if oid in self.vk_ids and op == VK_KEY and len(pkt) >= 20:
                _t, keycode, kstate = struct.unpack_from("<III", pkt, 8)
                if keycode in self.vk_hide_keycodes.get(oid, ()):
                    # Elrejtő gomb: sem a lenyomás, sem a felengedés nem juthat el az apphoz!
                    if kstate == 1:
                        self.tap_gate.on_manual_close()
                        self._manual_hide_pending = True
                        self.guard_until = time.monotonic() + HIDE_GUARD_S
                        self._log_gate("hide", "hide_key")
                        _dbus_set_osk_async(False)
                    continue

            if oid in self.vk_ids and op == VK_DESTROY:
                self.vk_ids.discard(oid)
                self.vk_hide_keycodes.pop(oid, None)
            elif oid in self.vkm_ids and op == VKM_CREATE_VIRTUAL_KEYBOARD and len(pkt) >= 16:
                _seat_id, vk_new_id = struct.unpack_from("<II", pkt, 8)
                self.vk_ids.add(vk_new_id)
                self.vk_hide_keycodes[vk_new_id] = set()

            elif oid in self.imm_ids and op == IMM_GET_INPUT_METHOD and len(pkt) >= 16:
                self.im_ids.add(struct.unpack_from("<II", pkt, 8)[1])

            # Ha egy új get_layer_surface érkezik lezárás közben, előbb engedjük el a régi destroyokat
            if oid in self.layer_shell_ids and op == LAYER_SHELL_GET_LAYER_SURFACE:
                if self.held_close:
                    flush_direct()
                    self._flush_held_close()
                if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM", "CLOSING_SLIDE", "CLOSE_GUARD"):
                    self.anim.hide()
                ls_id, surf_id = struct.unpack_from("<II", pkt, 8)
                self.active_ls_id = ls_id
                self.active_surf_id = surf_id
                self.anim.layer = LAYER_OVERLAY if self.tap_gate.panel_field else LAYER_TOP
                if self.tap_gate.panel_field:
                    pkt = patch_layer(pkt, LAYER_OVERLAY)
                self.pending_attach_buf = 0
                self.state = "WAIT_CFG"
                direct_out.append(pkt)
                continue

            if oid == WL_DISPLAY_ID and op == WL_DISPLAY_GET_REGISTRY:
                reg_id = struct.unpack_from("<I", pkt, 8)[0]
                self.registry_ids.add(reg_id)
            elif oid in self.registry_ids and op == WL_REGISTRY_BIND:
                b = parse_registry_bind(pkt)
                if b:
                    gname, new_id = b
                    iface = self.globals_by_name.get(gname)
                    if iface == "zwlr_layer_shell_v1":
                        self.layer_shell_ids.add(new_id)
                    elif iface == "wl_shm":
                        self.shm_ids.add(new_id)
                    elif iface == "zwp_virtual_keyboard_manager_v1":
                        self.vkm_ids.add(new_id)
                    elif iface == "zwp_input_method_manager_v2":
                        self.imm_ids.add(new_id)
            elif oid in self.shm_pools:
                if op == WL_SHM_POOL_CREATE_BUFFER and len(pkt) >= 32:
                    buf_id, off, w, h, stride, fmt = struct.unpack_from("<IiIIII", pkt, 8)
                    self.held_close_buffers.discard(buf_id)
                    self.shm_buffers[buf_id] = (oid, off, w, h, stride, fmt)
                elif op == WL_SHM_POOL_RESIZE and len(pkt) >= 12:
                    self.shm_pools[oid]["size"] = struct.unpack_from("<i", pkt, 8)[0]
                elif op == WL_SHM_POOL_DESTROY:
                    if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
                        flush_direct()
                        self.held_close.append(pkt)
                        self.held_close_pools.add(oid)
                        continue
                    self._close_pool(oid)
            elif oid in self.shm_buffers and op == WL_BUFFER_DESTROY:
                if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
                    flush_direct()
                    self.held_close.append(pkt)
                    self.held_close_buffers.add(oid)
                    continue
                self.shm_buffers.pop(oid, None)

            if oid == self.active_ls_id:
                if op == LAYER_SURFACE_SET_EXCLUSIVE_ZONE:
                    raw_z = struct.unpack_from("<i", pkt, 8)[0] if len(pkt) >= 12 else 0
                    pkt = patch_exclusive_zone(pkt, 0)
                    z_key = (raw_z, self.kb_h, self.state)
                    if pth_event_log is not None and z_key != getattr(self, "_last_zone_log", None):
                        self._last_zone_log = z_key
                        pth_event_log.log_event(
                            "ui", "osk_zone", "osk_proxy",
                            raw_zone=raw_z, patched_zone=0, kb_h=self.kb_h, state=self.state,
                        )
                elif op == LAYER_SURFACE_SET_SIZE and len(pkt) >= 16:
                    _w, h = struct.unpack_from("<II", pkt, 8)
                    if h > 0:
                        self.kb_h = h
                        if pth_event_log is not None and h != getattr(self, "_last_kb_h_log", None):
                            self._last_kb_h_log = h
                            pth_event_log.log_event(
                                "ui", "osk_zone", "osk_proxy",
                                raw_zone=0, patched_zone=0, kb_h=h, state=self.state,
                            )
                elif op == LAYER_SURFACE_DESTROY:
                    flush_direct()
                    by_focus = not self._manual_hide_pending
                    self._manual_hide_pending = False
                    if self.state == "SUPPRESSED":
                        self._flush_held_open_null()
                        self.state = "IDLE"
                        self.tap_gate.on_osk_closed(by_focus_loss=by_focus)     # nem is látszott
                        direct_out.append(pkt)
                    elif self.state == "HOLD_OPEN":
                        # Gyors próba vagy azonnali megszakítás: a held_open-ben lévő
                        # new_id-k (pl. wl_surface.frame) miatt ki kell üríteni a
                        # várakozó csomagokat közvetlenül a destroy előtt.
                        self.avoider.cancel_open()
                        self._flush_held_open()
                        self.tap_gate.on_osk_closed(by_focus_loss=by_focus, overlay_open=_overlay_open())
                        elapsed = time.monotonic() - self.anim_start
                        if elapsed < PROBE_CUTOFF_S:
                            self.anim.hide()
                            self.state = "IDLE"
                            direct_out.append(pkt)
                        else:
                            self.state = "CLOSING_SLIDE"
                            self.anim_start = time.monotonic()
                            self.anim_dur = CLOSE_ANIM_S * (self.last_vis_h / max(1, self.kb_h))
                            self.anim_from_h = self.last_vis_h
                            direct_out.append(pkt)
                    elif self.state in ("OPEN", "OPEN_SWAP"):
                        self.tap_gate.on_osk_closed(by_focus_loss=by_focus, overlay_open=_overlay_open())
                        self.held_close.append(pkt)
                        self._begin_close_anim()
                    else:
                        self.state = "IDLE"
                        self.tap_gate.on_osk_closed(by_focus_loss=by_focus, overlay_open=_overlay_open())
                        direct_out.append(pkt)
                    continue

            if oid == self.active_surf_id:
                if op == WL_SURFACE_ATTACH and len(pkt) >= 12:
                    buf_id = struct.unpack_from("<I", pkt, 8)[0]
                    self.pending_attach_buf = buf_id
                    if buf_id:
                        snap = self._snapshot_buffer(buf_id)
                        if snap is not None:
                            self.last_frame = snap
                            self.kb_h = snap[1]
                    if self.state in ("WAIT_CFG", "SUPPRESSED", "HOLD_OPEN") and buf_id:
                        flush_direct()
                        self.held_open.append(pkt)
                        continue
                elif ((self.state == "WAIT_CFG" and self.held_open) or self.state in ("SUPPRESSED", "HOLD_OPEN")) and op in (
                    WL_SURFACE_DAMAGE, WL_SURFACE_DAMAGE_BUFFER, WL_SURFACE_COMMIT
                ):
                    flush_direct()
                    self.held_open.append(pkt)
                    if op == WL_SURFACE_COMMIT and self.state == "WAIT_CFG":
                        is_andr, is_launch, is_calc = self._active_flags()
                        allowed, reason = self.tap_gate.decide_open(
                            is_android=is_andr, is_launcher=is_launch, is_calculator=is_calc, has_field=self.has_field,
                        )
                        self._log_gate("allow" if allowed else "block", reason)
                        if allowed:
                            self._begin_open_anim()
                        else:
                            self.state = "SUPPRESSED"
                    continue
                elif op == WL_SURFACE_DESTROY:
                    if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
                        flush_direct()
                        self.held_close.append(pkt)
                        continue

            if self.held_close and self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM") and oid in (self.active_ls_id, self.active_surf_id):
                flush_direct()
                self.held_close.append(pkt)
                continue

            direct_out.append(pkt)

        # Maradék ismeretlen kérés FD-jei: CSAK akkor ürítjük, ha nincs félkész csomag a pufferben!
        if not self.c_buf:
            while fd_q:
                direct_fds.append(fd_q.popleft())
        flush_direct()
        return True

    def handle_server(self):
        data, fds = _recv_wl(self.ss)
        if not data and not fds:
            return False
        self.s_buf += data
        pkts, self.s_buf = iter_wl_messages(self.s_buf)
        for oid, op, pkt in pkts:
            if oid in self.registry_ids and op == WL_REGISTRY_EV_GLOBAL:
                g = parse_registry_global(pkt)
                if g:
                    self.globals_by_name[g[0]] = g[1]
            elif oid == self.active_ls_id and op == LAYER_SURFACE_EV_CONFIGURE and len(pkt) >= 20:
                _serial, _w, h = struct.unpack_from("<III", pkt, 8)
                if h > 0:
                    self.kb_h = h
            elif oid in self.im_ids:
                self._on_input_method_event(op)
        _send_wl(self.cs, data, fds)
        for _fd in fds:
            try:
                os.close(_fd)
            except OSError:
                pass
        return True

    def _on_input_method_event(self, op, now=None):
        if op == IM_EV_ACTIVATE:
            self._im_pending = True
        elif op == IM_EV_DEACTIVATE:
            self._im_pending = False
        elif op in (IM_EV_SURROUNDING_TEXT, IM_EV_CONTENT_TYPE):
            self._im_field_update = True
        elif op == IM_EV_DONE:
            field_upd = bool(getattr(self, "_im_field_update", False))
            self._im_field_update = False
            gate = getattr(self, "tap_gate", None)
            if self._im_pending is not None:
                active, self._im_pending = self._im_pending, None
                self.has_field = active
                self._after_im_commit(gate, active, field_update=False)
                if not active:
                    self._focus_lost_at = time.monotonic() if now is None else float(now)
                    return
                self._focus_lost_at = 0.0
                # Késve mégis új mező kapott fókuszt: a billentyűzet marad, az ablak újra fölé kerül
                self._undo_pre_restore()
                if self.state == "SUPPRESSED" and gate is not None and gate.on_late_field(now=now):
                    self.reveal_suppressed(reason="user_tap")
            elif field_upd and self.has_field:
                self._after_im_commit(gate, True, field_update=True)

    def _after_im_commit(self, gate, active, field_update):
        res = gate.on_im_commit(active, field_update=field_update) if gate is not None else None
        if res == "reveal_suppressed":
            self.reveal_suppressed(reason="user_tap")
        elif res == "focus_lost" and self.state == "SUPPRESSED":
            self._log_gate("block", res)

    def _avoid(self):
        """Az aktív app kitér a billentyűzet elől; a gyorspanel mezőjénél a panel alatt marad, ahol volt."""
        if not self.tap_gate.for_panel:
            self.avoider.on_osk_opened()

    def _undo_pre_restore(self):
        pending, self._pre_at, self._pre_restored = self._pre_at, 0.0, False
        if pending and self.state in ("OPEN", "OPEN_SWAP"):
            self._avoid()

    def _focus_lost_restore(self, now):
        """Fókuszvesztés után, még a nyitott billentyűzet takarásában visszaállítja az ablakot."""
        if self.state == "OPEN" and self._pre_at and now - self._pre_at >= FOCUS_LOST_KEEP_S:
            self._undo_pre_restore()
        if self.state != "OPEN" or not self._focus_lost_at or now - self._focus_lost_at < FOCUS_LOST_RESTORE_S:
            return
        self._focus_lost_at = 0.0
        if self.last_frame and self.anim.sock and animations_enabled():
            self._pre_at = now
            self._pre_restored = self.avoider.start_restore()

    def tick(self):
        now = time.monotonic()
        self._focus_lost_restore(now)
        if self.state == "HOLD_OPEN":
            p = (now - self.anim_start) / max(0.001, self.anim_dur)
            if p >= 1.0:
                self._flush_held_open()
                self.state = "OPEN_SWAP"
                self.swap_at = now + SWAP_HOLD_S
                self.last_vis_h = self.kb_h
            else:
                vh = max(1, visible_slide_height(self.kb_h, p, opening=True))
                if vh != self.last_vis_h:
                    self.last_vis_h = vh
                    self.anim.show(self.last_frame, vh)
        elif self.state == "OPEN_SWAP":
            if now >= self.swap_at:
                self.anim.hide()
                self.state = "OPEN"
                self._avoid()
        elif self.state == "CLOSE_AVOID":
            if self.avoider.restore_ready():
                self._start_close_cover()
        elif self.state == "CLOSE_WAIT_ANIM":
            if now - self._close_wait_at >= CLOSE_WAIT_TIMEOUT_S:
                self._flush_held_close()
                self.anim.hide()
                self.last_vis_h = 0
                self.state = "IDLE"
                for bid, info in list(self.shm_buffers.items()):
                    if info[0] not in self.shm_pools:
                        self.shm_buffers.pop(bid, None)
                if pth_event_log is not None:
                    pth_event_log.log_event("osk", "close_wait_timeout", "osk_proxy")
        elif self.state == "CLOSING_SLIDE":
            p = (now - self.anim_start) / max(0.001, self.anim_dur)
            start_h = self.anim_from_h or self.kb_h
            if p >= 1.0:
                self._finish_close()
                self.anim_from_h = 0
                if self.held_close or self.held_close_pools or self.held_close_buffers:
                    self._flush_held_close()
                for bid, info in list(self.shm_buffers.items()):
                    if info[0] not in self.shm_pools:
                        self.shm_buffers.pop(bid, None)
            else:
                vh = visible_slide_height(start_h, p, opening=False)
                if vh != self.last_vis_h:
                    self.last_vis_h = vh
                    self.anim.show(self.last_frame, vh)

        elif self.state == "CLOSE_GUARD" and now >= self.guard_until:
            self._finish_close()

    def next_timeout(self):
        if self.state == "CLOSE_GUARD":
            return max(0.01, self.guard_until - time.monotonic())
        if self.state in ("HOLD_OPEN", "CLOSING_SLIDE"):
            return 0.015
        if self.state in ("OPEN_SWAP", "CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
            return 0.02
        if self.state == "OPEN" and self._focus_lost_at:
            return max(0.0, self._focus_lost_at + FOCUS_LOST_RESTORE_S - time.monotonic())
        if self.state == "OPEN" and self._pre_at:
            return max(0.0, self._pre_at + FOCUS_LOST_KEEP_S - time.monotonic())
        return None


def _query_abs_info(fd, axis_codes):
    """Lekéri az első elérhető `(min, max, code)` EV_ABS tartományt a kernel `EVIOCGABS` ioctl-lel."""
    if fcntl is None:
        return None
    for code in axis_codes:
        buf = bytearray(24)
        try:
            fcntl.ioctl(fd, EVIOCGABS_BASE + int(code), buf)
            _val, mn, mx, _fuzz, _flat, _res = struct.unpack("6i", buf)
            if mx > mn:
                return (mn, mx, int(code))
        except OSError:
            continue
    return None


def _query_abs_value(fd, code):
    """Lekéri egy EV_ABS tengely aktuális értékét a kerneltől (csak memóriában, nem naplózva)."""
    if code is None or fcntl is None:
        return None
    buf = bytearray(24)
    try:
        fcntl.ioctl(fd, EVIOCGABS_BASE + int(code), buf)
        val, _mn, _mx, _fuzz, _flat, _res = struct.unpack("6i", buf)
        return int(val)
    except OSError:
        return None


def _open_input_devices(existing=None):
    """Megnyitja az olvasható érintő-/mutató `/dev/input/event*` eszközöket (nem blokkolva)."""
    devs = list(existing or ())
    open_paths = {d["path"] for d in devs}
    added = 0
    for path in sorted(glob.glob("/dev/input/event*")):
        if path in open_paths:
            continue
        bn = os.path.basename(path)
        cap_p = f"/sys/class/input/{bn}/device/capabilities/key"
        try:
            with open(cap_p, encoding="utf-8") as f:
                cap_txt = f.read().strip()
        except OSError:
            continue
        if not has_touch_or_pointer_cap(cap_txt):
            continue
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        x_info = _query_abs_info(fd, (ABS_MT_POSITION_X, ABS_X))
        y_info = _query_abs_info(fd, (ABS_MT_POSITION_Y, ABS_Y))
        x_rng = (x_info[0], x_info[1]) if x_info is not None else None
        y_rng = (y_info[0], y_info[1]) if y_info is not None else None
        x_code = x_info[2] if x_info is not None else None
        y_code = y_info[2] if y_info is not None else None
        devs.append({
            "fd": fd,
            "path": path,
            "buf": b"",
            "tracker": TouchGestureTracker(
                x_range=x_rng,
                y_range=y_rng,
                get_current_x=(lambda _fd=fd, _c=x_code: _query_abs_value(_fd, _c)) if x_code is not None else None,
                get_current_y=(lambda _fd=fd, _c=y_code: _query_abs_value(_fd, _c)) if y_code is not None else None,
            ),
        })
        added += 1
    return devs, added


def _open_input_uevent_sock():
    """Megnyitja a `NETLINK_KOBJECT_UEVENT` socketet (udev group 2, tartalék kernel group 1)."""
    af_nl = getattr(socket, "AF_NETLINK", None)
    if af_nl is None:
        return None
    for grp in (2, 1):
        try:
            s = socket.socket(af_nl, socket.SOCK_DGRAM, NETLINK_KOBJECT_UEVENT)
            s.setblocking(False)
            s.bind((0, grp))
            return s
        except OSError:
            try:
                s.close()
            except Exception:
                pass
    return None


def _query_screen_and_bar():
    """Lekéri az aktuális logikai képernyőméretet és az alsó sáv (waybar) magasságát."""
    sw, sh = 1280, 720
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista
            ["wlr-randr"], capture_output=True, text=True, timeout=1.5,
        )
        for ln in (r.stdout or "").splitlines():
            if "(current)" in ln:
                tok = ln.strip().split()[0]
                if "x" in tok:
                    ws, hs = tok.split("x", 1)
                    if ws.isdigit() and hs.isdigit() and int(ws) > 0 and int(hs) > 0:
                        sw, sh = int(ws), int(hs)
                        break
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    bar_h = 0
    wb_cfg = os.path.expanduser("~/.config/pi5-touch-home/waybar/config.jsonc")
    try:
        with open(wb_cfg, encoding="utf-8") as f:
            bh = json.load(f).get("height")
            if isinstance(bh, int) and bh > 0:
                bar_h = bh
    except (OSError, ValueError):
        pass
    if bar_h <= 0:
        if pth_design is not None and pth_display is not None:
            try:
                bar_h = pth_design.dp(pth_design.SIZE["wb_height"], pth_display.ui_scale(sw, 1.0))
            except Exception:
                bar_h = 0
    if bar_h <= 0:
        bar_h = max(40, round(56 * sh / 720.0))
    return sw, sh, bar_h


def _notify_bar():
    """Szól a sáv figyelőinek; külön szálon, hogy a nyitó animáció ne akadjon meg."""
    if pth_waybar_nav is not None and not os.environ.get("PTH_TEST_NO_SIGNAL"):
        threading.Thread(target=pth_waybar_nav.notify_watchers, daemon=True).start()


_DBUS_LOCK = threading.Lock()
_DBUS_COND = threading.Condition(_DBUS_LOCK)
_DBUS_WANT = None
_DBUS_WORKER = None


def _dbus_osk_worker():
    global _DBUS_WANT, _DBUS_WORKER
    while True:
        with _DBUS_COND:
            while _DBUS_WANT is None:
                if not _DBUS_COND.wait(timeout=5.0):
                    if _DBUS_WANT is None:
                        _DBUS_WORKER = None
                        return
            visible = _DBUS_WANT
            _DBUS_WANT = None
        try:
            subprocess.run(  # noqa: S603  # fix parancslista
                ["busctl", "--user", "call", "sm.puri.OSK0", "/sm/puri/OSK0",
                 "sm.puri.OSK0", "SetVisible", "b", "true" if visible else "false"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0,
            )
        except (OSError, subprocess.SubprocessError):
            pass


def _dbus_set_osk_async(visible):
    """Sorban küldi el a D-Bus SetVisible kérést: gyors nyit-zárnál mindig az utolsó kérés nyer."""
    global _DBUS_WANT, _DBUS_WORKER
    with _DBUS_COND:
        _DBUS_WANT = bool(visible)
        if _DBUS_WORKER is None or not _DBUS_WORKER.is_alive():
            _DBUS_WORKER = threading.Thread(target=_dbus_osk_worker, name="osk-dbus", daemon=True)
            _DBUS_WORKER.start()
        _DBUS_COND.notify()


def _dbus_show_when_ready(timeout_s=RELOAD_HOLD_S):
    """Előhozza a billentyűzetet, amint az újraindított squeekboard fent van a D-Buson.
    A visszaadott jelzővel leállítható, ha közben mégis bezárták."""
    cancel = threading.Event()

    def _run():
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and not cancel.is_set():
            try:
                r = subprocess.run(  # noqa: S603  # fix parancslista
                    ["busctl", "--user", "--auto-start=no", "call", "sm.puri.OSK0", "/sm/puri/OSK0",
                     "sm.puri.OSK0", "SetVisible", "b", "true"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0,
                )
                if r.returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError):
                pass
            time.sleep(0.1)
    threading.Thread(target=_run, daemon=True).start()
    return cancel


def edge_guard_size(sw, sh, bar_h, kb_h):
    """A két szélső csík (szélesség, magasság, felső hely): az ablakfejléc alatt kezdődik (a jobb szélen
    ott az X), és a billentyűzetig ér (a gombjait sem takarja)."""
    top = pth_design.dp(pth_design.SIZE["wm_bar"], pth_display.ui_scale(sw, 1.0))
    h = int(sh) - int(bar_h) - int(kb_h) - top
    return (pth_toplevels.edge_guard_width(sw), h, top) if kb_h > 0 and h > 0 else None


class BarState:
    """A billentyűzet a sáv és a Vissza gomb szemszögéből (tiszta állapotgép).

    Nyitva: a képernyőn van és nem épp csukódik, vagy kiosztásváltás miatt indul újra – ilyenkor
    a gomb ikonja nem villan vissza egy pillanatra."""

    def __init__(self):
        self.open = False
        self.closed_at = 0.0
        self.reload_until = 0.0
        self._no_reopen_until = 0.0
        self._pending_open_until = 0.0

    def is_open(self, shown, now):
        return bool(shown) or now < self.reload_until

    def opening(self, now):
        return now < self._pending_open_until

    def update(self, shown, now):
        """True, ha a sávnak szólni kell."""
        if shown or now >= self.reload_until:
            self.reload_until = 0.0
        if shown or now >= self._pending_open_until:
            self._pending_open_until = 0.0
        is_open = self.is_open(shown, now)
        if is_open == self.open:
            return False
        self.open = is_open
        if not is_open:
            self.closed_at = now
        return True

    def on_reload(self, shown, now):
        self._pending_open_until = 0.0
        if self.is_open(shown, now):
            self.reload_until = now + RELOAD_HOLD_S

    def on_show(self, now):
        self._no_reopen_until = 0.0
        self._pending_open_until = now + OPEN_PENDING_S

    def on_hide(self, now):
        self.reload_until = 0.0
        self._pending_open_until = 0.0
        self._no_reopen_until = now + TOGGLE_GUARD_S

    def button(self, shown, now):
        """A sáv billentyűzet-gombjának rövid nyomása: `hide`, `show` vagy `ignore`."""
        if self.is_open(shown, now) or self.opening(now):
            return "hide"
        return "ignore" if now < self._no_reopen_until else "show"


def kb_button_action(bar, shown, now, panel_open):
    """A sáv billentyűzet-gombjának döntése: `hide`, `ignore`, `close_panel_then_show` vagy `show`.

    Nyitott billentyűzetnél és a zárás utáni dupla koppintásnál a panel nyitva marad."""
    act = bar.button(shown, now)
    if act in ("hide", "ignore"):
        return act
    return "close_panel_then_show" if panel_open else "show"


def hold_action(touch, now):
    """A lenyomott billentyűzet-gomb (`bar_touch.Touch`): `toggle` felengedéskor, `switch` hosszú
    nyomásnál, `cancel`, ha az ujj elhúzódott, addig None."""
    if touch.moved:
        return "cancel"
    if (touch.up if touch.up is not None else now) - touch.down >= VARIANT_HOLD_S:
        return "switch"
    return "toggle" if touch.up is not None else None


def _stop_child(proc):
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            pass


def pump_wl_mon_or_disconnect(wl_mon):
    """Beolvassa a wl_mon Wayland-eseményeit.
    Visszaadja: (changed, disconnected). A lezárt kapcsolat (finished=True)
    és az OSError kivétel ugyanarra a lecsatlakozási útra megy."""
    if getattr(wl_mon, "finished", False):
        return False, True
    try:
        changed = wl_mon.pump_nonblocking()
        if getattr(wl_mon, "finished", False):
            return False, True
        return bool(changed), False
    except OSError:
        return False, True


def run_proxy():
    real_disp = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    proxy_name = os.environ.get("PTH_OSK_WAYLAND_DISPLAY", "pth-osk-wl")
    proxy_path = os.path.join(rt, proxy_name)
    for p in (proxy_path, proxy_path + ".lock"):
        try:
            os.unlink(p)
        except OSError:
            pass

    os.makedirs(_rt_dir(), mode=0o700, exist_ok=True)
    take_osk_ctl()                      # ami az előző közvetítőnek szólt, az már nem érvényes
    try:
        with open(osk_pid_path(), "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        os.chmod(osk_pid_path(), 0o600)
    except OSError:
        pass

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(proxy_path)
    os.chmod(proxy_path, 0o600)
    srv.listen(4)

    anim = AnimClient(real_disp)
    anim.connect()

    # Koppintás-alapú OSK kapu (7b kör: A rész): érintőeszközök + hotplug uevent + aktív ablak 0% CPU-val
    input_devs, _ = _open_input_devices()
    uevent_sock = _open_input_uevent_sock()
    titlebar_fd = _open_titlebar_fifo()
    tap_gate = OskTapGate(gate_enabled=bool(input_devs))
    active_win = {"app_id": "", "win_key": ""}

    disp_cfg_path = os.path.expanduser("~/.config/pi5-touch-home/display.json")
    wb_cfg_path = os.path.expanduser("~/.config/pi5-touch-home/waybar/config.jsonc")
    geom = {"sw": 1280, "sh": 720, "bar_h": 56, "stamp": None}

    def _sync_geom():
        try:
            dm = os.stat(disp_cfg_path).st_mtime_ns
        except OSError:
            dm = 0
        try:
            wm = os.stat(wb_cfg_path).st_mtime_ns
        except OSError:
            wm = 0
        stamp = (dm, wm)
        if stamp == geom["stamp"]:
            return
        sw, sh, bh = _query_screen_and_bar()
        geom["sw"], geom["sh"], geom["bar_h"], geom["stamp"] = sw, sh, bh, stamp

    _sync_geom()

    wl_mon = None
    wl_retry_delay = 0.5
    wl_retry_after = 0.0

    def _connect_wl_mon():
        nonlocal wl_mon, wl_retry_delay, wl_retry_after
        if pth_toplevels is None:
            return False
        c = None
        try:
            c = pth_toplevels.WaylandToplevelClient()
            c.connect(timeout=1.0)
            if getattr(c, "finished", False):
                raise OSError("wl_mon finished during connect")
            wl_mon = c
            wl_retry_delay = 0.5
            wl_retry_after = 0.0
            return True
        except OSError:
            if c is not None:
                try:
                    c.close_conn()
                except Exception:  # noqa: BLE001, S110  # legjobb erőfeszítéses socket-lezárás újracsatlakozás előtt
                    pass
            wl_mon = None
            wl_retry_after = time.monotonic() + wl_retry_delay
            wl_retry_delay = min(10.0, wl_retry_delay * 2.0)
            return False

    def _maybe_reconnect_wl_mon(now=None):
        if wl_mon is not None or pth_toplevels is None:
            return wl_mon is not None
        now = time.monotonic() if now is None else float(now)
        if now < wl_retry_after:
            return False
        ok = _connect_wl_mon()
        if ok:
            _sync_active_win()
            tap_gate.gate_enabled = bool(input_devs)
        return ok

    _connect_wl_mon()
    if wl_mon is None:
        tap_gate.gate_enabled = False

    def _sync_active_win():
        if wl_mon is None:
            return
        try:
            snap = wl_mon.snapshot()
            act = pth_toplevels.active_window(snap)
            if act is not None:
                aid = str(act.get("app_id") or "")
                ident = str(act.get("identifier") or "")
                wk = f"{aid}:{ident}" if ident else aid
            else:
                aid = "io.pi5touchhome.Launcher"
                wk = "io.pi5touchhome.Launcher"
            active_win["app_id"] = aid
            active_win["win"] = act
            active_win["all"] = snap
            active_win["win_key"] = wk
            tap_gate.on_window_changed(wk)
        except Exception:
            pass

    _sync_active_win()

    sig_r, sig_w = os.pipe()
    os.set_blocking(sig_r, False)
    os.set_blocking(sig_w, False)
    signal.set_wakeup_fd(sig_w, warn_on_full_buffer=False)
    ctl_pending = {"flag": False}
    ctl_queue = collections.deque()     # körönként egy: a gomb nyomása és a többi parancs így nem írja felül egymást

    def on_usr1(*_):
        ctl_pending["flag"] = True

    signal.signal(signal.SIGUSR1, on_usr1)

    def _wake():
        try:
            os.write(sig_w, b"t")
        except OSError:
            pass

    def _swipe_home():
        threading.Thread(target=subprocess.run, args=([sys.executable, os.path.join(HERE, "nav.py"), "edge-bar"],),
                         kwargs={"check": False}, daemon=True).start()

    def _from_bar(cmd):
        """A saját sáv gombja; az érintésolvasó szálából."""
        ctl_queue.append({"cmd": "bar_" + cmd})
        _wake()

    bar = BarState()

    def _glow_kind():
        """Mit csinálna most a szélről húzás (a fény szálából hívva)."""
        nav = pth_waybar_nav
        return pth_edge_glow.light_kind(
            nav.read_launcher_state(), active_win.get("all") if wl_mon is not None else None, osk_open=bar.open,
            blocked=nav.frame_swallows_touch() or pth_edge_glow.clean_locked())

    glow = None
    if pth_edge_glow is not None:
        glow = pth_edge_glow.EdgeGlow(real_disp, geom, _glow_kind)
        glow.start()
    bar_touch = pth_bar_touch.BarTouch(geom, on_settled=_wake, on_home=_swipe_home,
                                       on_frame=glow.feed if glow is not None else None, on_bar=_from_bar)
    try:
        bar_touch.start()
    except OSError as e:
        sys.stderr.write(f"a sáv érintésfigyelője nem indult: {e}\n")

    child_env = dict(os.environ, WAYLAND_DISPLAY=proxy_name)
    kb_dir = os.path.expanduser("~/.local/share/squeekboard/keyboards")
    if os.path.isdir(kb_dir) and not child_env.get("SQUEEKBOARD_KEYBOARDSDIR"):
        child_env["SQUEEKBOARD_KEYBOARDSDIR"] = kb_dir

    def _spawn_sq():
        env = pth_osk_layout.child_env(child_env) if pth_osk_layout is not None else child_env
        return subprocess.Popen(["squeekboard"], env=env)

    sq = _spawn_sq()
    sessions = []
    avoider = WindowAvoider()
    running = True
    last_shown_state = None
    show_cancel = None       # a kiosztásváltás utáni megjelenítés leállítója
    restyle = False          # új színek várnak a billentyűzet becsukódására

    def _sync_osk_state():
        nonlocal last_shown_state
        shown = any(s.state in SHOWN_STATES for s in sessions)
        kb_h = max((s.kb_h for s in sessions if s.state in SHOWN_STATES), default=0)
        bar_changed = bar.update(_is_shown(), time.monotonic())
        lifted = avoider.lifted_full()
        key = (shown, kb_h if shown else 0, lifted)
        if key != last_shown_state or bar_changed:
            first = last_shown_state is None
            last_shown_state = key
            write_osk_state(shown, kb_h if shown else 0, is_open=bar.open, closed_at=bar.closed_at, lifted=lifted)
            if bar_changed or first:
                bar_touch.tell_bar(bar.open)
                _notify_bar()
        if not bar.open:
            anim.set_edge_guard(None)
        elif bar_changed or (kb_h and anim.guard_size is None):
            _sync_geom()
            anim.set_edge_guard(edge_guard_size(geom["sw"], geom["sh"], geom["bar_h"], kb_h))

    def _is_shown():
        return any(s.state in ("OPEN", "OPEN_SWAP", "HOLD_OPEN") for s in sessions)

    _sync_osk_state()

    def _show_fresh():
        """A most induló squeekboard kézi nyitása."""
        nonlocal show_cancel
        tap_gate.on_manual_toggle(is_shown=False, is_suppressed=False)
        if show_cancel is not None:
            show_cancel.set()
        show_cancel = _dbus_show_when_ready()

    def _reload_sq(show=False):
        """Új kiosztás vagy szín betöltése: a squeekboard csak induláskor olvassa be."""
        nonlocal sq, restyle
        restyle = False
        now = time.monotonic()
        show = show or bar.is_open(_is_shown(), now)
        bar.on_reload(_is_shown(), now)
        for s in sessions:
            s.close()
        sessions.clear()
        anim.hide()
        _stop_child(sq)
        sq = _spawn_sq()
        if show:
            _show_fresh()
        else:
            tap_gate.on_reload()

    if _take_reopen():
        _show_fresh()

    def _hide_osk(reason):
        if show_cancel is not None:
            show_cancel.set()
        bar.on_hide(time.monotonic())
        tap_gate.on_manual_close()
        if pth_event_log is not None:
            pth_event_log.log_event("osk", "gate", "osk_proxy", action="hide", reason=reason)
        for s in sessions:
            if s.state != "IDLE":
                s._manual_hide_pending = True
        _dbus_set_osk_async(False)

    def _log_kb_click():
        if pth_event_log is not None:
            pth_event_log.log_event("bar", "click", "waybar", btn="kb")

    def _show_osk():
        bar.on_show(time.monotonic())
        is_supp = any(s.state == "SUPPRESSED" for s in sessions)
        act_t = tap_gate.on_manual_toggle(is_shown=False, is_suppressed=is_supp)
        if act_t == "reveal_suppressed":
            for s in sessions:
                s.reveal_suppressed(reason="manual_btn")
        elif act_t == "show_dbus":
            if pth_event_log is not None:
                pth_event_log.log_event("osk", "gate", "osk_proxy", action="allow", reason="manual_btn")
            _dbus_set_osk_async(True)

    def _toggle_osk():
        act_b = bar.button(_is_shown(), time.monotonic())
        if act_b == "hide":
            _hide_osk("manual_btn")
            return
        if act_b == "ignore":
            if pth_event_log is not None:
                pth_event_log.log_event("osk", "gate", "osk_proxy", action="block", reason="double_tap")
            return
        _show_osk()

    def _switch_variant():
        """A gomb hosszú nyomása: a másik kiosztás, nyitva."""
        close_panel()
        try:
            pth_osk_layout.switch_variant()
            _reload_sq(show=True)
        except (OSError, ValueError) as e:
            sys.stderr.write(f"billentyűzet-változat: {e}\n")

    def _kb_button():
        act = kb_button_action(bar, _is_shown(), time.monotonic(), panel_is_open())
        if act == "hide":
            _hide_osk("manual_btn")
        elif act == "ignore":
            if pth_event_log is not None:
                pth_event_log.log_event("osk", "gate", "osk_proxy", action="block", reason="double_tap")
        elif act == "close_panel_then_show":
            close_panel(then_show=True)
        else:
            _show_osk()

    def stop_sig(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop_sig)
    signal.signal(signal.SIGINT, stop_sig)

    pressed = None         # a billentyűzet-gombot nyomó érintés: koppintás, hosszú nyomás vagy húzás lesz belőle
    try:
        while running:
            if sq.poll() is not None:
                break
            if anim.sock is None:
                anim.maybe_reconnect()
            if wl_mon is None and pth_toplevels is not None:
                _maybe_reconnect_wl_mon()
            rlist = [srv, sig_r]
            if anim.sock is not None:
                rlist.append(anim.sock)
            if wl_mon is not None and wl_mon.sock is not None:
                rlist.append(wl_mon.sock)
            if uevent_sock is not None:
                rlist.append(uevent_sock)
            if titlebar_fd is not None:
                rlist.append(titlebar_fd)
            for dev in input_devs:
                rlist.append(dev["fd"])
            for s in sessions:
                rlist.extend([s.cs, s.ss])
            if not sessions:
                tmo = None
            else:
                finite = [t for t in (s.next_timeout() for s in sessions) if t is not None]
                tmo = min(finite) if finite else None
            if anim.sock is None:
                rem = max(0.05, anim._retry_after - time.monotonic())
                tmo = rem if tmo is None else min(tmo, rem)
            if wl_mon is None and pth_toplevels is not None:
                rem_wl = max(0.05, wl_retry_after - time.monotonic())
                tmo = rem_wl if tmo is None else min(tmo, rem_wl)
            if pressed is not None:
                rem_hold = max(0.01, pressed.down + VARIANT_HOLD_S - pth_bar_touch.boot_now())
                tmo = rem_hold if tmo is None else min(tmo, rem_hold)
            if bar.reload_until:
                rem_rl = max(0.01, bar.reload_until - time.monotonic())
                tmo = rem_rl if tmo is None else min(tmo, rem_rl)
            rem_rev = tap_gate.pending_reveal_timeout()
            if rem_rev is not None:
                tmo = rem_rev if tmo is None else min(tmo, rem_rev)
            if ctl_queue:
                tmo = 0
            try:
                rd, _, _ = select.select(rlist, [], [], tmo)
            except (InterruptedError, OSError):
                continue

            if sig_r in rd:
                try:
                    os.read(sig_r, 256)
                except BlockingIOError:
                    pass
            if ctl_pending["flag"]:
                ctl_pending["flag"] = False
                ctl_queue.extend(take_osk_ctl())
            if ctl_queue:
                ctl = ctl_queue.popleft()
                cmd = str(ctl.get("cmd") or "")
                if cmd == "launcher_allow":
                    tap_gate.on_launcher_allow(True)
                    for s in sessions:
                        s.reveal_suppressed(reason="launcher_tap")
                elif cmd == "panel_field":
                    tap_gate.on_panel_field()
                elif cmd == "launcher_hide":
                    tap_gate.on_launcher_allow(False)
                elif cmd == "toggle":
                    # A sáv gombja lenyomáskor szól: amíg az ujj rajta van, még lehet hosszú nyomás vagy húzás
                    at = ctl.get("at")
                    pressed = bar_touch.lookup(at) if isinstance(at, float) else None
                    if pressed is None:
                        _log_kb_click()
                        _kb_button()
                elif cmd == "bar_kb":
                    _kb_button()
                elif cmd == "bar_hold":
                    _switch_variant()
                elif cmd == "show":
                    now = time.monotonic()
                    if not bar.is_open(_is_shown(), now) and not bar.opening(now):
                        _toggle_osk()
                elif cmd == "hide":
                    now = time.monotonic()
                    if bar.is_open(_is_shown(), now) or bar.opening(now):
                        _hide_osk("back")
                elif cmd == "panel":
                    now = time.monotonic()
                    if bar.is_open(_is_shown(), now) or bar.opening(now):
                        _hide_osk("panel")
                    tap_gate.on_panel_open()
                elif cmd in ("reload", "reload_show"):
                    _reload_sq(show=cmd == "reload_show")
                elif cmd == "restyle":
                    restyle = True

            if wl_mon is not None and (getattr(wl_mon, "finished", False) or wl_mon.sock in rd):
                changed, disconnected = pump_wl_mon_or_disconnect(wl_mon)
                if disconnected:
                    wl_mon.close_conn()
                    wl_mon = None
                    wl_retry_after = time.monotonic() + wl_retry_delay
                    wl_retry_delay = min(10.0, wl_retry_delay * 2.0)
                    tap_gate.gate_enabled = False
                elif changed:
                    _sync_active_win()

            if uevent_sock is not None and uevent_sock in rd:
                saw_input = False
                while True:
                    try:
                        pkt = uevent_sock.recv(8192)
                    except BlockingIOError:
                        break
                    except OSError:
                        try:
                            uevent_sock.close()
                        except OSError:
                            pass
                        uevent_sock = None
                        break
                    if not pkt:
                        break
                    if is_input_uevent(pkt):
                        saw_input = True
                if saw_input:
                    bar_touch.rescan()
                    input_devs, added = _open_input_devices(existing=input_devs)
                    tap_gate.gate_enabled = bool(input_devs) and (wl_mon is not None)
                    if added > 0 and pth_event_log is not None:
                        pth_event_log.log_event(
                            "osk", "gate", "osk_proxy",
                            action="allow", reason="device_reconnected",
                        )

            for dev in list(input_devs):
                if dev["fd"] not in rd:
                    continue
                try:
                    chunk = os.read(dev["fd"], INPUT_EVENT_SIZE * 16)
                except BlockingIOError:
                    continue
                except OSError:
                    try:
                        os.close(dev["fd"])
                    except OSError:
                        pass
                    input_devs.remove(dev)
                    tap_gate.on_touch_cancel()
                    tap_gate.gate_enabled = bool(input_devs) and (wl_mon is not None)
                    continue
                if not chunk:
                    continue
                dev["buf"] += chunk
                usable = (len(dev["buf"]) // INPUT_EVENT_SIZE) * INPUT_EVENT_SIZE
                if usable <= 0:
                    continue
                evs = parse_input_events(dev["buf"][:usable])
                dev["buf"] = dev["buf"][usable:]
                _sync_geom()
                kb_open = any(s.state in ("OPEN", "OPEN_SWAP", "HOLD_OPEN") for s in sessions)
                kb_h = max((s.kb_h for s in sessions), default=0) if kb_open else 0
                is_calc = is_calculator_app_id(active_win.get("app_id"))
                tracker = dev["tracker"]
                for ev_type, code, value in evs:
                    ev_res = tracker.feed(
                        ev_type, code, value,
                        screen_w=geom["sw"], screen_h=geom["sh"],
                        bar_h=geom["bar_h"], kb_h=kb_h, kb_open=kb_open,
                    )
                    if ev_res is None:
                        continue
                    kind, reason = ev_res
                    if kind == "tap" and pth_waybar_nav is not None:
                        if pth_waybar_nav.frame_swallows_touch():
                            kind, reason = "ignore", "photo_frame"
                        elif pth_waybar_nav.toast_took_touch():
                            kind, reason = "ignore", "toast"
                    if kind == "down":
                        tap_gate.on_touch_down(overlay=_overlay_open() or _question_open(active_win.get("win")))
                    elif kind == "ignore":
                        tap_gate.on_touch_cancel()
                        if pth_event_log is not None and any(s.state == "SUPPRESSED" for s in sessions):
                            pth_event_log.log_event("osk", "gate", "osk_proxy", action="block", reason=reason)
                    elif kind == "tap":
                        res = tap_gate.on_tap(
                            is_calculator=is_calc,
                            has_field=any(s.has_field for s in sessions),
                        )
                        if res == "reveal_suppressed":
                            for s in sessions:
                                s.reveal_suppressed(reason="user_tap")
                        elif res in ("ignored_calculator", "ignored_manual_closed", "ignored_switch_tap",
                                     "ignored_overlay", "ignored_titlebar", "ignored_focus_lost"):
                            if pth_event_log is not None and any(s.state == "SUPPRESSED" for s in sessions):
                                pth_event_log.log_event("osk", "gate", "osk_proxy", action="block", reason=res)

            if titlebar_fd is not None and titlebar_fd in rd:       # az érintés után: a jel mindig az utolsó lenyomásé
                try:
                    marks = os.read(titlebar_fd, 64)
                except BlockingIOError:
                    marks = b""
                if b"m" in marks:
                    tap_gate.on_window_menu()
                elif marks:
                    tap_gate.on_titlebar_touch()

            held = hold_action(pressed, pth_bar_touch.boot_now()) if pressed is not None else None
            if held is not None:
                pressed = None
            if held == "toggle":
                _log_kb_click()
                _kb_button()
            elif held == "switch":
                _log_kb_click()
                _switch_variant()

            if srv in rd:
                cs = None
                ss = None
                try:
                    cs, _ = srv.accept()
                    real_path = real_disp if os.path.isabs(real_disp) else os.path.join(rt, real_disp)
                    ss = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    ss.connect(real_path)
                    sessions.append(SqueekboardProxySession(
                        cs, ss, anim,
                        tap_gate=tap_gate,
                        active_info_fn=lambda: active_win,
                        avoider=avoider,
                    ))
                except OSError:
                    for _s in (cs, ss):
                        if _s is not None:
                            try:
                                _s.close()
                            except OSError:
                                pass

            if anim.sock is not None and anim.sock in rd:
                anim.pump(timeout=0.0)

            dead = []
            for s in sessions:
                try:
                    if s.cs in rd and not s.handle_client():
                        dead.append(s)
                        continue
                    if s.ss in rd and not s.handle_server():
                        dead.append(s)
                        continue
                    s.tick()
                except Exception:
                    import traceback
                    traceback.print_exc()
                    dead.append(s)
            for s in dead:
                s.close()
                if s in sessions:
                    sessions.remove(s)

            if tap_gate.pending_reveal_at:
                rev = tap_gate.resolve_pending_reveal(has_field=any(s.has_field for s in sessions))
                if rev == "reveal_suppressed":
                    for s in sessions:
                        s.reveal_suppressed(reason="user_tap")
                elif rev == "focus_lost" and pth_event_log is not None and any(s.state == "SUPPRESSED" for s in sessions):
                    pth_event_log.log_event("osk", "gate", "osk_proxy", action="block", reason="focus_lost")

            _sync_osk_state()
            if restyle and not bar.open and all(s.state in ("IDLE", "SUPPRESSED") for s in sessions):
                _reload_sq()
    finally:
        if bar.open:
            _leave_reopen()
            if avoider.start_restore():          # az utód már nem tudná, hogy mi kicsinyítettük le az appot
                avoider.restore_done_ev.wait(AVOID_RESTORE_TIMEOUT_S)
        for s in sessions:
            s.close()
        for dev in input_devs:
            try:
                os.close(dev["fd"])
            except OSError:
                pass
        if uevent_sock is not None:
            try:
                uevent_sock.close()
            except OSError:
                pass
        if wl_mon is not None:
            wl_mon.close_conn()
        for fd in (sig_r, sig_w, *(() if titlebar_fd is None else (titlebar_fd,))):
            try:
                os.close(fd)
            except OSError:
                pass
        for p in (osk_pid_path(), osk_state_path(), titlebar_path()):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        _notify_bar()
        anim.close()
        _stop_child(sq)
        srv.close()
        for p in (proxy_path, proxy_path + ".lock"):
            try:
                os.unlink(p)
            except OSError:
                pass


if __name__ == "__main__":
    run_proxy()
