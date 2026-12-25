#!/usr/bin/env python3
"""Pi5 Touch Home – alsó navigációs sáv (waybar) állapotfigyelő és műveletek.

GTK nélkül importálható és tesztelhető.

Alparancsok:
  waybar_nav.py watch <home|switcher|kb|close|quick|ha>   élő JSON sorok waybarhoz (0% CPU, Wayland push + SIGUSR1)
  waybar_nav.py switcher                      Appváltó panel nyitása / zárása
  waybar_nav.py quick-settings                Gyorsbeállítások központ nyitása / zárása
  waybar_nav.py home-panel                    Otthon ablak nyitása / zárása
"""
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time

# Ne öljön meg egy korai SIGUSR1 indulás közben (még az importok előtt)!
if __name__ == "__main__":
    signal.signal(signal.SIGUSR1, lambda *_: None)

import bar_touch as pth_bar_touch
import event_log as pth_event_log
import settings as pth_settings
import toplevels as pth_toplevels


def _set_parent_death_signal():
    """Linux: a figyelő álljon le, ha a szülő (waybar) kilép (ne maradjon árva folyamat)."""
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6")
        libc.prctl(1, signal.SIGTERM, 0, 0, 0)  # PR_SET_PDEATHSIG = 1
    except Exception:  # noqa: BLE001
        pass


def state_path():
    rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rdir, "pi5-touch-home", "nav-state.json")


def read_launcher_state(path=None):
    p = path or state_path()
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return {
                "page": str(d.get("page") or "home"),
                "switcher_open": bool(d.get("switcher_open", False)),
                "qs_open": bool(d.get("qs_open", False)),
                "asking": bool(d.get("asking", False)),
                "menu": bool(d.get("menu", True)),
                "panel_open": bool(d.get("panel_open", False)),
            }
    except (OSError, ValueError):
        pass
    return {"page": "home", "switcher_open": False, "qs_open": False, "asking": False, "menu": True,
            "panel_open": False}


def write_launcher_state(page, switcher_open=False, qs_open=False, path=None, notify=True, asking=False,
                         menu=False, panel_open=False):
    """`asking`: egy bezárni kért app kérdezhet (az osk_proxy ilyenkor megnézi, a kérdésre koppintottak-e).
    `menu`: a Kezdőlapon van mit bezárnia a Visszának (menü, panel, szóló időzítő); a szélhúzás fényéhez.
    `panel_open`: az Otthon ablak van kint."""
    p = path or state_path()
    d = {
        "page": str(page or "home"),
        "switcher_open": bool(switcher_open),
        "qs_open": bool(qs_open),
        "asking": bool(asking),
        "menu": bool(menu),
        "panel_open": bool(panel_open),
    }
    parent = os.path.dirname(p) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".nav-state.", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if notify and not os.environ.get("PTH_TEST_NO_SIGNAL"):
        notify_watchers()
    return d


def overlay_open(path=None):
    """Kint van-e a Gyorsbeállítások, az Otthon ablak vagy az Appváltó (OVERLAY réteg az aktív app fölött)."""
    st = read_launcher_state(path)
    return st["qs_open"] or st["panel_open"] or st["switcher_open"]


def ha_button_path():
    return os.path.join(os.path.dirname(state_path()), "ha-button.json")


def write_ha_button(markup, path=None):
    """Az Otthon gomb kész (Pango-jelölésű) szövege a sávnak; csak a saját figyelőjét ébreszti."""
    p = path or ha_button_path()
    os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    pth_settings.atomic_write(p, json.dumps({"text": markup}, ensure_ascii=False) + "\n", mode=0o600)
    if not os.environ.get("PTH_TEST_NO_SIGNAL"):
        notify_watchers("ha")


def read_ha_button(path=None):
    try:
        with open(path or ha_button_path(), encoding="utf-8") as f:
            return str(json.load(f).get("text") or "")
    except (OSError, ValueError, AttributeError):
        return ""


TOAST_TOUCH_S = 1.0


def toast_touch_path():
    return os.path.join(os.path.dirname(state_path()), "toast-touch")


def note_toast_touch(path=None):
    """A koppintható üzenet jelzi, hogy a most kezdődő érintés az övé (lásd toast_took_touch)."""
    p = path or toast_touch_path()
    try:
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        with open(p, "w", encoding="ascii") as f:
            f.write("1")
    except OSError:
        pass


def toast_took_touch(path=None, now=None):
    try:
        return (time.time() if now is None else now) - os.stat(path or toast_touch_path()).st_mtime < TOAST_TOUCH_S
    except OSError:
        return False


FRAME_TOUCH_GRACE_S = 1.5


def frame_state_path():
    return os.path.join(os.path.dirname(state_path()), "photo-frame")


def write_frame_state(is_open, path=None):
    """A képkeret kint van-e; a bezárás ideje a fájl dátuma (lásd frame_swallows_touch)."""
    p = path or frame_state_path()
    try:
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        with open(p, "w", encoding="ascii") as f:
            f.write("open" if is_open else "closed")
    except OSError:
        pass


def frame_swallows_touch(path=None, now=None):
    """Igaz, ha a mostani érintés a képkereté: kint van, vagy épp ez az érintés zárta be.

    A kézmozdulat-figyelő és a billentyűzet kapuja közvetlenül az érintőképernyőt olvassa,
    ezért nekik külön kell tudniuk, hogy az első érintés csak kilép."""
    p = path or frame_state_path()
    try:
        with open(p, encoding="ascii") as f:
            if f.read().strip() == "open":
                return True
        return (time.time() if now is None else now) - os.stat(p).st_mtime < FRAME_TOUCH_GRACE_S
    except OSError:
        return False


# A billentyűzet zárása után ennyivel jön vissza az appot bezáró X: a dupla koppintás második
# érintése még ne az appot érje
APP_X_RETURN_S = 0.5


def read_osk_state(path=None):
    """A saját billentyűzet a sáv szemszögéből (az osk_proxy.py írja, és jelez is, ha változik).

    open: nyitva van (a záró csúszás már nem számít annak); closed_at: a zárás ideje
    (time.monotonic, folyamatok között közös). Halott proxy fájlja nem számít."""
    p = path or os.path.join(os.path.dirname(state_path()), "osk-state.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        os.kill(int(d["pid"]), 0)
        return {"open": bool(d.get("open")), "closed_at": float(d.get("closed_at") or 0.0)}
    except (OSError, ValueError, TypeError, KeyError):
        return {"open": False, "closed_at": 0.0}


def app_x_wait(osk, now=None):
    """Mikor látszhat az appot bezáró X: 0.0 most; pozitív: ennyi mp múlva; None: nyitva a billentyűzet."""
    osk = osk or {}
    if osk.get("open"):
        return None
    now = time.monotonic() if now is None else now
    left = float(osk.get("closed_at") or 0.0) + APP_X_RETURN_S - now
    # A pár ezredmásodperccel „jövőbeli” zárás is friss; a jóval későbbi (hibás) érték nem számít
    return min(left, APP_X_RETURN_S) if 0.0 < left < APP_X_RETURN_S + 1.0 else 0.0


def notify_watchers(kind=""):
    """Ébreszti a futó waybar_nav.py watch folyamatokat (azonnali UI frissítés); `kind`: csak az egyiket."""
    try:
        pth_settings.spawn_detached(
            ["pkill", "-USR1", "-u", str(os.getuid()), "-f", r"waybar_nav\.py watch" + (f" {kind}$" if kind else "")],
            start_new_session=False,
        )
    except OSError:
        pass


def module_payload(kind, launcher_state, windows, osk=None, now=None):
    """Előállítja a waybar custom modul JSON objektumát."""
    if kind == "home":
        # A Kezdőlap gomb nem kap állandó aktív kiemelést, hogy megjelenése
        # egységes maradjon a Vissza / Appváltó / Billentyűzet gombokkal.
        return {"text": "\u200b", "tooltip": "Kezdőlap", "class": "inactive"}
    if kind == "switcher":
        is_open = bool((launcher_state or {}).get("switcher_open"))
        return {"text": "\u200b", "tooltip": "Appváltó", "class": "active" if is_open else "inactive"}
    if kind == "quick":
        is_qs = bool((launcher_state or {}).get("qs_open"))
        return {"text": "\u200b", "tooltip": "Gyorsbeállítások", "class": "active" if is_qs else "inactive"}
    if kind == "kb":
        is_open = bool((osk or {}).get("open"))
        return {"text": "\u200b", "tooltip": "Billentyűzet", "class": "open" if is_open else "inactive"}
    if kind == "close":
        act = app_x_wait(osk, now) == 0.0 and pth_toplevels.has_visible_app_window(windows)
        return {"text": "\u200b" if act else "", "tooltip": "Bezárás", "class": "visible" if act else "hidden"}
    if kind == "ha":                       # üres szövegnél a waybar elrejti a gombot
        return {"text": read_ha_button(), "tooltip": "Otthon", "class": "live"}
    raise ValueError(f"ismeretlen modul: {kind}")


def format_module_line(kind, launcher_state, windows, osk=None, now=None):
    return json.dumps(module_payload(kind, launcher_state, windows, osk, now), ensure_ascii=False)


def _emit(last_line, kind, launcher_state, windows):
    osk = read_osk_state() if kind in ("kb", "close") else None
    line = format_module_line(kind, launcher_state, windows, osk)
    if line != last_line:
        print(line, flush=True)
        return line
    return last_line


def _wait_s(kind, idle_s):
    """A következő jelzésig várunk; csak a billentyűzet után visszatérő X kér egyszeri ébresztést."""
    left = app_x_wait(read_osk_state()) if kind == "close" else None
    return min(idle_s, left + 0.005) if left else idle_s


def cmd_watch(kind):
    if kind not in ("home", "switcher", "kb", "close", "quick", "ha"):
        print(f"Ismeretlen modul: {kind}", file=sys.stderr)
        return 64

    _set_parent_death_signal()
    # A szülő időközben már kiléphetett: ne induljon el árvaként
    initial_ppid = os.getppid()
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    os.set_blocking(w_fd, False)
    signal.set_wakeup_fd(w_fd, warn_on_full_buffer=False)
    signal.signal(signal.SIGUSR1, lambda *_: None)

    def _close_pipe():
        try:
            signal.set_wakeup_fd(-1)
        except (OSError, ValueError):
            pass
        for fd in (r_fd, w_fd):
            try:
                os.close(fd)
            except OSError:
                pass

    def _drain_pipe():
        try:
            os.read(r_fd, 256)
        except BlockingIOError:
            pass

    def _watch_state_only():
        last = _emit(None, kind, read_launcher_state(), [])
        try:
            while os.getppid() == initial_ppid:
                try:
                    readable, _, _ = select.select([r_fd], [], [], 30.0)
                except InterruptedError:
                    continue
                if r_fd in readable:
                    _drain_pipe()
                last = _emit(last, kind, read_launcher_state(), [])
        finally:
            _close_pipe()
        return 0

    demo = os.environ.get("PTH_TEST_TOPLEVELS")
    if demo is not None or not os.environ.get("WAYLAND_DISPLAY"):
        wins = pth_toplevels.list_windows()
        last = _emit(None, kind, read_launcher_state(), wins)
        if demo is not None:
            # Fej nélküli tesztben maradjon életben a folyamat amíg a waybar fut, és figyelje a SIGUSR1-et
            try:
                while os.getppid() == initial_ppid:
                    try:
                        readable, _, _ = select.select([r_fd], [], [], _wait_s(kind, 10.0))
                    except InterruptedError:
                        continue
                    if r_fd in readable:
                        _drain_pipe()
                    last = _emit(last, kind, read_launcher_state(), pth_toplevels.list_windows())
            finally:
                _close_pipe()
        else:
            _close_pipe()
        return 0

    # A Kezdőlap, Appváltó, Billentyűzet és Gyorsbeállítások gombok csak egy állapotfájltól
    # függenek: azonnal megjelennek Wayland-kapcsolat nélkül is, és SIGUSR1-re frissülnek.
    if kind in ("home", "switcher", "kb", "quick", "ha"):
        return _watch_state_only()

    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=2.0)
    except OSError:
        print(format_module_line(kind, read_launcher_state(), []), flush=True)
        _close_pipe()
        return 1

    last = _emit(None, kind, read_launcher_state(), cli.snapshot())
    wl_fd = cli.sock.fileno()
    try:
        while not cli.finished and os.getppid() == initial_ppid:
            try:
                readable, _, _ = select.select([wl_fd, r_fd], [], [], _wait_s(kind, 30.0))
            except InterruptedError:
                continue
            if r_fd in readable:
                _drain_pipe()
            if wl_fd in readable:
                cli.pump_nonblocking()
            last = _emit(last, kind, read_launcher_state(), cli.snapshot())
    finally:
        cli.close_conn()
        _close_pipe()
    return 0


def _activate_launcher_action(action, str_param=None):
    try:
        if str_param is not None:
            cmd = [
                "busctl", "--user", "call",
                "io.pi5touchhome.Launcher",
                "/io/pi5touchhome/Launcher",
                "org.gtk.Actions", "Activate",
                "sava{sv}", action, "1", "s", str(str_param), "0",
            ]
        else:
            cmd = [
                "busctl", "--user", "call",
                "io.pi5touchhome.Launcher",
                "/io/pi5touchhome/Launcher",
                "org.gtk.Actions", "Activate",
                "sava{sv}", action, "0", "0",
            ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3.0)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        return r.returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def cmd_switcher():
    if not pth_bar_touch.tapped():
        return 0
    pth_event_log.log_event("bar", "click", "waybar", btn="switcher")
    return _activate_launcher_action("app-switcher")


def cmd_quick_settings():
    """Megnyitja / bezárja a Gyorsbeállítások központot (OVERLAY réteg, az appok maradnak)."""
    if not pth_bar_touch.tapped():
        return 0
    pth_event_log.log_event("bar", "click", "waybar", btn="quick")
    return _activate_launcher_action("quick-settings")


def cmd_home_panel():
    """Megnyitja / bezárja az Otthon ablakot. Érintésnél a launcher már a felengedéskor megtette."""
    if not pth_bar_touch.tapped():
        return 0
    pth_event_log.log_event("bar", "click", "waybar", btn="ha")
    return _activate_launcher_action("home-panel")


def main(argv):
    if len(argv) >= 3 and argv[1] == "watch":
        return cmd_watch(argv[2])
    if len(argv) >= 2 and argv[1] == "switcher":
        return cmd_switcher()
    if len(argv) >= 2 and argv[1] == "quick-settings":
        return cmd_quick_settings()
    if len(argv) >= 2 and argv[1] == "home-panel":
        return cmd_home_panel()
    print("Használat: waybar_nav.py watch <home|switcher|kb|close|quick|ha> | switcher | quick-settings | home-panel",
          file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
