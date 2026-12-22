#!/usr/bin/env python3
"""Pi5 Touch Home – Android teljes képernyő követése (valódi labwc fullscreen).

Ha az előtérben lévő Android app teljes képernyős (immerzív) módba vált – például a
YouTube videó teljes képernyőre kapcsol –, a Waydroid ablakot valódi kompozitor-szintű
teljes képernyőre teszi (a labwc ilyenkor a fejlécet és az alsó sávot is elrejti), és
kilépéskor visszaállítja.

Terhelés: a Wayland ablaklistát eseményvezérelten figyeli (zwlr_foreign_toplevel, 0%
üresjárati CPU). Az Androidot csak akkor kérdezi, ha Android-ablak van elöl: ilyenkor a
root segéd `waydroid-fswatch` alparancsa a meglévő tartós lxc-attach csatornán ~1,2 mp-
enként lekérdezi az állapotot, és csak változáskor küld sort. Alvó (fagyasztott)
Androidot nem ébreszt.

Kézi kilépés (felső / alsó szélről húzás, Vissza) után nem lép vissza magától, amíg az
app ki nem lép a saját teljes képernyős módjából (a nav.py ezt az állapotfájlból látja).

Parancsok:
  fullscreen_watch.py            a figyelő (a labwc autostart indítja)
  fullscreen_watch.py state      a jelenlegi állapotfájl kiírása (hibakereséshez)
"""
import json
import os
import select
import shlex
import signal
import subprocess
import sys
import tempfile
import time

import android as pth_android
import toplevels as pth_toplevels

ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
RETRY_S = 10.0          # a figyelés újraindítása előtt (pl. alvó Android, hiba)
RETRY_BACKOFF_STEPS = (1.0, 2.0, 5.0, 15.0, 30.0)
FS_PREPARE_WAIT_S = 0.06  # rövid várakozás W-A-0 után (a _wait_waydroid_size már megvárta a méretet)
MODE_CHANGE_COOLDOWN_S = 3.5   # ablakmód-váltás után ennyi mp-ig ne kapcsoljon automatikusan
SELF_ACTION_COOLDOWN_S = 1.6   # saját enter/exit után ennyi mp-ig ne ugorjon oda-vissza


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
                "last_change_ts": float(d.get("last_change_ts") or 0.0),
            }
    except (OSError, ValueError, TypeError):
        pass
    return {"auto": False, "app_id": "", "pkg": "", "android_fs": None, "suppressed": False, "last_change_ts": 0.0}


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


def parse_event(line):
    """A root segéd egy sora → (fs_val, size_tuple_vagy_None)."""
    fs_val, sz, _pkg = parse_event_ex(line)
    return fs_val, sz


def parse_line(line):
    """A root segéd egy sora → True / False / None (ismeretlen), vagy "frozen"."""
    return parse_event_ex(line)[0]


def enter_blocked(now, rt_mtime=0.0, splitter_running=False, android_sz=None,
                  rest_sz=None, cooldown_s=MODE_CHANGE_COOLDOWN_S, tol=8):
    """Igaz, ha ablakmód-váltás/osztó/átméretezés miatt most tiltott az automatikus belépés.

    Megakadályozza, hogy a saját átméretezésünk miatti app-újrarendezés téves be- vagy
    kilépési ciklust (oda-vissza ugrálást) indítson.
    """
    if splitter_running:
        return True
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
    - Visszahozáskor (reconcile=True): ha korábban automatikus teljes képernyőben voltunk
      és az app még mindig fs=1 (de az ablak nem), visszalép; ha az app fs=0, de az ablak
      még teljes képernyős (auto=True), kilép.
    - Az app kilép → exit, de csak ha a teljes képernyőt mi kapcsoltuk be („auto”);
      a kézzel (⛶) bekapcsoltat nem bántja.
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
    if st.get("auto") and window_fs:
        new["auto"] = False
        return "exit", new
    new["auto"] = False
    return None, new


def note_manual_exit(st):
    """A felhasználó kilépett a teljes képernyőből (gesztus / Vissza): amíg az app maga
    is teljes képernyős, ne lépjen vissza magától."""
    new = dict(st)
    if new.get("android_fs") is True:
        new["suppressed"] = True
    new["auto"] = False
    return new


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
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.buf = b""
            return True
        except OSError:
            self.proc = None
            return False

    def fileno(self):
        return self.proc.stdout.fileno() if self.proc else -1

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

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
        try:
            self.proc.stdout.close()
        except (OSError, AttributeError):
            pass
        self.proc = None


def _signal_splash(cmd):
    if os.environ.get("PTH_TEST"):
        return
    try:
        subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            [
                "busctl", "--user", "call",
                "io.pi5touchhome.Launcher",
                "/io/pi5touchhome/Launcher",
                "org.gtk.Actions", "Activate",
                "sava{sv}", "android-splash", "1", "s", str(cmd), "0",
            ],
            capture_output=True, text=True, timeout=1.5,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def _runtime_state_mtime():
    try:
        return os.path.getmtime(pth_android.runtime_state_path())
    except (OSError, AttributeError):
        return 0.0


def _splitter_running():
    try:
        rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        pidf = os.path.join(rdir, "pi5-touch-home", "splitter.pid")
        if not os.path.isfile(pidf):
            return False
        with open(pidf, encoding="utf-8") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def enter_android_fullscreen(cli, win, signal_splash=True):
    """Teljes képernyőre teszi a megadott Android ablakot (0,0-tól W×H-ra).

    Előzetes előkészítés (W-A-f → W-A-0), hogy a labwc ne tartsa meg az ablakfejléc /
    álló mód eltolását teljes képernyőben.
    """
    if win is None:
        return False
    aid = str(win.get("app_id") or "").strip()
    pkg = aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
    use_splash = bool(signal_splash) and not os.environ.get("PTH_TEST")
    if use_splash:
        _signal_splash("fs_enter")
        time.sleep(0.06)
    ok = False
    try:
        if not os.environ.get("PTH_TEST"):
            pth_android.touch_runtime_state()
            if pth_android.prepare_fullscreen_geometry(wait_s=0.25, app_id=aid):
                deadline = time.monotonic() + FS_PREPARE_WAIT_S
                while time.monotonic() < deadline:
                    if hasattr(cli, "pump_nonblocking"):
                        try:
                            cli.pump_nonblocking()
                        except Exception as e:
                            print(f"fullscreen_watch: pump_nonblocking hiba: {e}", file=sys.stderr)
                    time.sleep(0.02)
        ok = bool(cli.set_fullscreen(win["id"], on=True))
        if ok and use_splash:
            sw, sh, _dh = pth_android.window_dimensions()
            pth_android.wait_app_visual_ready(
                pkg, want_size=(sw, sh), require_fullscreen=True,
                timeout_s=1.0, settle_ms=30, check_drawn=False,
            )
    finally:
        if not os.environ.get("PTH_TEST"):
            pth_android.touch_runtime_state()
        if use_splash:
            _signal_splash("ready")
    return ok


def exit_android_fullscreen(cli, win, signal_splash=True):
    """Kilép a teljes képernyőből és visszaállítja a mentett vagy fix ablakméretet."""
    if win is None:
        return False
    aid = str(win.get("app_id") or "").strip()
    pkg = aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
    use_splash = bool(signal_splash) and not os.environ.get("PTH_TEST")
    if use_splash:
        _signal_splash("fs_exit")
        time.sleep(0.06)
    ok = False
    try:
        if not os.environ.get("PTH_TEST"):
            pth_android.touch_runtime_state()
        ok = bool(cli.set_fullscreen(win["id"], on=False))
        if ok and not os.environ.get("PTH_TEST"):
            time.sleep(0.05)
            pth_android.restore_window_mode(app_id=aid)
            if hasattr(cli, "activate"):
                try:
                    cli.activate(win["id"])
                except Exception as e:
                    print(f"fullscreen_watch: activate hiba: {e}", file=sys.stderr)
            if use_splash:
                cw, ch, _dh, _bh = pth_android.client_dimensions()
                pth_android.wait_app_visual_ready(
                    pkg, want_size=(cw, ch), require_fullscreen=False,
                    timeout_s=1.0, settle_ms=30, check_drawn=False,
                )
    finally:
        if not os.environ.get("PTH_TEST"):
            pth_android.touch_runtime_state()
        if use_splash:
            _signal_splash("ready")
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
                write_state(note_manual_exit(read_state()))
                ok = exit_android_fullscreen(cli, win)
            else:
                ok = cli.set_fullscreen(win["id"], on=False)
        else:
            if is_android:
                st = read_state()
                st["suppressed"] = False
                st["auto"] = False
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


def run():
    if not os.environ.get("WAYLAND_DISPLAY"):
        print("fullscreen_watch: nincs WAYLAND_DISPLAY", file=sys.stderr)
        return 1
    if not TEST_CMD and not os.path.isfile(ROOT_HELPER):
        return 0
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))

    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=2.0)
    except OSError:
        return 1
    stream = _Stream()
    retry_at = 0.0
    start_failures = 0
    reconcile_pending = False
    self_action_until = 0.0
    st = read_state()
    st.update({"auto": False, "android_fs": None, "pkg": ""})
    write_state(st)

    try:
        while not cli.finished and not stop:
            front = _android_front(cli)
            now = time.monotonic()
            if front is not None and not stream.alive() and now >= retry_at:
                if stream.start():
                    start_failures = 0
                    reconcile_pending = True
                    log("figyelés indul: " + str(front.get("app_id")))
                else:
                    start_failures += 1
                    delay = next_retry_delay(start_failures)
                    retry_at = now + delay
                    if start_failures <= len(RETRY_BACKOFF_STEPS):
                        log(f"figyelés indítása sikertelen ({start_failures}. próba), újrapróbálás {delay:.0f} mp múlva")
            elif front is None:
                start_failures = 0
                if stream.alive():
                    stream.stop()
                    # A fájlból újra: a nav.py közben jelezhetett kézi kilépést („suppressed”),
                    # azt a memóriabeli másolat nem írhatja felül
                    st = read_state()
                    st["android_fs"] = None
                    write_state(st)
                    reconcile_pending = False
            fds = [cli.sock.fileno()]
            if stream.alive():
                fds.append(stream.fileno())
            timeout = None
            if front is not None and not stream.alive():
                timeout = max(0.2, retry_at - now)
            try:
                r, _, _ = select.select(fds, [], [], timeout)
            except InterruptedError:
                continue
            if cli.sock.fileno() in r:
                cli.pump_nonblocking()
            if stream.alive() and stream.fileno() in r:
                lines = stream.read_lines()
                if lines is None:
                    stream.stop()
                    retry_at = time.monotonic() + RETRY_S
                    continue
                for ln in lines:
                    val, sz_val, pkg_val = parse_event_ex(ln)
                    if val == "frozen":
                        stream.stop()
                        retry_at = time.monotonic() + RETRY_S
                        break
                    front = _android_front(cli)
                    if front is None:
                        continue
                    front_aid = str(front.get("app_id") or "")
                    cur = read_state()   # a nav.py / header közben frissíthette az állapotot
                    app_changed = bool(front_aid and st.get("app_id") and front_aid != st.get("app_id"))
                    pkg_changed = bool(pkg_val and st.get("pkg") and pkg_val != st.get("pkg"))
                    if app_changed or pkg_changed:
                        # Másik Android-app került előtérbe: ne szivárogjon át az előző fs állapota
                        st["android_fs"] = None
                        st["suppressed"] = False
                        st["auto"] = bool(front.get("fullscreen"))
                        st["app_id"] = front_aid
                        st["pkg"] = pkg_val
                        reconcile_pending = False
                    else:
                        st.update({
                            "suppressed": cur.get("suppressed", False),
                            "auto": cur.get("auto", st.get("auto")),
                            "last_change_ts": cur.get("last_change_ts", 0.0),
                        })
                        if pkg_val:
                            st["pkg"] = pkg_val
                    now_m = time.monotonic()
                    blocked = False
                    if not os.environ.get("PTH_TEST") and val is True:
                        if now_m < self_action_until:
                            blocked = True
                        else:
                            cw, ch, _dh, _bh = pth_android.client_dimensions()
                            blocked = enter_blocked(
                                time.time(),
                                rt_mtime=_runtime_state_mtime(),
                                splitter_running=_splitter_running(),
                                android_sz=sz_val,
                                rest_sz=(cw, ch),
                            )
                    # Ha épp egy saját átmenet után vagyunk, a visszapattanó exit-et is elnyeljük
                    if val is False and now_m < self_action_until and not st.get("auto"):
                        st["android_fs"] = False
                        st["app_id"] = front_aid
                        write_state(st)
                        continue
                    do_reconcile = reconcile_pending
                    if val is not None:
                        reconcile_pending = False
                    action, st = decide(
                        st, val, bool(front.get("fullscreen")),
                        blocked=blocked, reconcile=do_reconcile,
                    )
                    st["app_id"] = front_aid
                    if action:
                        pth_android.touch_runtime_state()
                        st["last_change_ts"] = time.time()
                        write_state(st)
                        if action == "enter":
                            ok = enter_android_fullscreen(cli, front)
                        else:
                            ok = exit_android_fullscreen(cli, front)
                        self_action_until = time.monotonic() + SELF_ACTION_COOLDOWN_S
                        log(f"{action} {'ok' if ok else 'hiba'}: {st['app_id']}")
                    elif val is None and not pkg_val:
                        log("ismeretlen dumpsys formátum (fs=?) – lásd: pi5-touch-home-root waydroid-info")
                    write_state(st)
    finally:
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
