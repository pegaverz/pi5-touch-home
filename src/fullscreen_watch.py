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
FS_PREPARE_WAIT_S = 0.4  # várakozás W-A-0 után, hogy a hwcomposer leadja az új W×H buffert


def next_retry_delay(failures):
    """Exponenciális várakozás (1→2→5→15→30 mp), ha a stream.start() hibázik."""
    idx = max(0, int(failures) - 1)
    if idx >= len(RETRY_BACKOFF_STEPS):
        return RETRY_BACKOFF_STEPS[-1]
    return RETRY_BACKOFF_STEPS[idx]
MAX_RECOVER = 3
RECOVER_COOLDOWN_S = 1.5
MODE_GRACE_S = 1.8      # ennyi ideig nem szól bele a friss módváltás után
# Ennyi ideig a saját ablakmód-váltásunk (fekvő / álló / felezés / teljes képernyő előkészítés)
# után az app fs=0 → fs=1 váltását nem fordítjuk teljes képernyőre: a YouTube videóoldala
# elforgatáskor magától teljes képernyős videóra vált (~1–2 mp), és a figyelő 1,2 mp-enként kérdez
FS_ENTER_GRACE_S = 3.5
FS_SIZE_TOL = 6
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
    """{"auto": bool, "app_id": str, "android_fs": True/False/None, "suppressed": bool}"""
    try:
        with open(path or state_path(), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return {
                "auto": bool(d.get("auto", False)),
                "app_id": str(d.get("app_id") or ""),
                "android_fs": d.get("android_fs") if d.get("android_fs") in (True, False) else None,
                "suppressed": bool(d.get("suppressed", False)),
            }
    except (OSError, ValueError):
        pass
    return {"auto": False, "app_id": "", "android_fs": None, "suppressed": False}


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


def parse_event(line):
    """A root segéd egy sora → (fs_val, size_tuple_vagy_None).
    fs_val: True / False / None (ismeretlen) / 'frozen'.
    size_tuple: (w, h) ha szerepel sz=WxH token, különben None.
    """
    raw = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
    parts = raw.strip().split()
    if not parts:
        return None, None
    first = parts[0]
    if first == "frozen":
        return "frozen", None
    fs_val = True if first == "fs=1" else (False if first == "fs=0" else None)
    sz = None
    for tok in parts[1:]:
        if tok.startswith("sz=") and "x" in tok[3:]:
            try:
                w, h = (int(v) for v in tok[3:].split("x", 1))
                if w > 0 and h > 0:
                    sz = (w, h)
            except ValueError:
                pass
    return fs_val, sz


def parse_line(line):
    """A root segéd egy sora → True / False / None (ismeretlen), vagy "frozen"."""
    return parse_event(line)[0]


def _size_mismatch(a, b, tol=4):
    if a is None or b is None:
        return False
    return abs(int(a[0]) - int(b[0])) > tol or abs(int(a[1]) - int(b[1])) > tol


def decide_geometry_recovery(window_fs, window_max, tl_size, android_size, expected,
                             splitter_active=False, attempts=0, last_recover_t=0.0,
                             now=0.0, tol=4):
    """Dönt a Waydroid ablak és a labwc toplevel közötti geometria-eltérés helyreállításáról.

    Visszaad: (action, new_attempts, give_up_bool), ahol action:
      None | "restore" | "re_fullscreen" | "give_up".
    Legfeljebb MAX_RECOVER (3) próbálkozást enged, utána "give_up" (nincs végtelen ciklus).
    """
    if splitter_active or not expected or len(expected) < 3:
        return None, 0, False
    ew, eh, emax = int(expected[0]), int(expected[1]), bool(expected[2])
    if ew <= 0 or eh <= 0:
        return None, attempts, False

    if window_fs:
        mismatch = _size_mismatch(tl_size, (ew, eh), tol=tol) or _size_mismatch(android_size, (ew, eh), tol=tol)
        if not mismatch:
            return None, 0, False
        if now - float(last_recover_t) < RECOVER_COOLDOWN_S:
            return None, attempts, False
        if attempts >= MAX_RECOVER:
            return "give_up", attempts, True
        return "re_fullscreen", attempts + 1, False

    if tl_size is None and android_size is None:
        return None, attempts, False

    mismatch = (
        (emax and not window_max)
        or _size_mismatch(tl_size, (ew, eh), tol=tol)
        or _size_mismatch(android_size, (ew, eh), tol=tol)
        or _size_mismatch(tl_size, android_size, tol=tol)
    )
    if not mismatch:
        return None, 0, False
    if now - float(last_recover_t) < RECOVER_COOLDOWN_S:
        return None, attempts, False
    if attempts >= MAX_RECOVER:
        return "give_up", attempts, True
    return "restore", attempts + 1, False


def enter_blocked(state_age_s, splitter_active, android_size, expected, tol=FS_SIZE_TOL):
    """Tiszta döntés: (blokkolva, ok) – szabad-e az app fs=0 → fs=1 váltását most labwc
    teljes képernyőre fordítani.

    Blokkolt, ha ablakmód-átmenet tart vagy épp véget ért (az Android ablak állapotfájlja
    FS_ENTER_GRACE_S-nél frissebb), ha az osztó fut, vagy ha az Android által jelentett
    kijelzőméret nem a nyugalmi ablakméret (pl. a W-A-f előkészítő W×(H-4) vagy egy
    félbemaradt nudge-méret): ezek a saját átméretezésünk mellékhatásai, nem felhasználói kérés.
    """
    if splitter_active:
        return True, "osztó fut"
    if state_age_s is not None and 0 <= float(state_age_s) < FS_ENTER_GRACE_S:
        return True, f"ablakmód-váltás {float(state_age_s):.1f} mp-e"
    if android_size is not None and expected and len(expected) >= 2:
        ew, eh = int(expected[0]), int(expected[1])
        if ew > 0 and eh > 0 and _size_mismatch(android_size, (ew, eh), tol=tol):
            return True, f"átmeneti méret {android_size[0]}x{android_size[1]} (nyugalmi {ew}x{eh})"
    return False, ""


def decide(st, android_fs, window_fs, transition=False):
    """Tiszta döntési függvény: mit tegyen a figyelő egy új Android-állapotnál.

    st: az eddigi állapot (read_state), android_fs: az app most teljes képernyős-e
    (True / False / None), window_fs: a Waydroid ablak most labwc-fullscreen-e,
    transition: ablakmód-átmenet tart (enter_blocked) – ekkor az fs=1 csak új alapállapot.
    Visszaad: (művelet, új állapot), ahol a művelet "enter" | "exit" | None.

    - Az app teljes képernyőre vált (az előző ismert állapot fs=0 volt) → enter (hacsak a felhasználó kézzel ki nem lépett,
      amíg az app még teljes képernyős volt: „suppressed”, vagy átmenet közben történt).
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
        if transition:
            return None, new
        # Csak valódi átmenetre (fs=0 → fs=1 ugyanannál az előtérbeli appnál): a Waydroidban
        # nincs státuszsáv, így a mTopIsFullscreen sok appnál (pl. Play Áruház) már induláskor
        # igaz – a kezdeti állapotra (prev = None) nem kapcsolunk (élesben téves bekapcsolás volt)
        if prev is not False:
            return None, new
        if st.get("suppressed"):
            return None, new
        if window_fs:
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


def enter_android_fullscreen(cli, win):
    """Teljes képernyőre teszi a megadott Android ablakot (0,0-tól W×H-ra).

    Előzetes kétlépéses előkészítés (W-A-f → W-A-0), hogy a labwc ne tartsa meg
    az ablakfejléc / álló mód eltolását teljes képernyőben.
    """
    if win is None:
        return False
    aid = str(win.get("app_id") or "").strip()
    pkg = aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
    use_splash = (not os.environ.get("PTH_TEST")) and pth_android.is_fixed_window()
    if use_splash:
        _signal_splash("fs_enter")
        time.sleep(0.05)
    ok = False
    try:
        if not os.environ.get("PTH_TEST"):
            pth_android.touch_runtime_state()
            if pth_android.prepare_fullscreen_geometry(wait_s=0.4, app_id=aid):
                deadline = time.monotonic() + FS_PREPARE_WAIT_S
                while time.monotonic() < deadline:
                    if hasattr(cli, "pump_nonblocking"):
                        try:
                            cli.pump_nonblocking()
                        except Exception as e:
                            print(f"fullscreen_watch: pump_nonblocking hiba: {e}", file=sys.stderr)
                    time.sleep(0.05)
        ok = bool(cli.set_fullscreen(win["id"], on=True))
        if ok and use_splash:
            sw, sh, _dh = pth_android.window_dimensions()
            pth_android.wait_app_visual_ready(
                pkg, want_size=(sw, sh), require_fullscreen=True,
                timeout_s=1.8, settle_ms=60, check_drawn=False,
            )
    finally:
        if use_splash:
            _signal_splash("ready")
    return ok


def exit_android_fullscreen(cli, win):
    """Kilép a teljes képernyőből és visszaállítja a mentett vagy fix ablakméretet."""
    if win is None:
        return False
    aid = str(win.get("app_id") or "").strip()
    pkg = aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
    use_splash = (not os.environ.get("PTH_TEST")) and pth_android.is_fixed_window()
    if use_splash:
        _signal_splash("fs_exit")
        time.sleep(0.05)
    ok = False
    try:
        if not os.environ.get("PTH_TEST"):
            pth_android.touch_runtime_state()
        ok = bool(cli.set_fullscreen(win["id"], on=False))
        if ok and not os.environ.get("PTH_TEST"):
            time.sleep(0.1)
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
                    timeout_s=1.8, settle_ms=60, check_drawn=False,
                )
    finally:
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


def _enter_blocked_now(android_sz):
    """enter_blocked() a futó rendszer adataival (állapotfájl kora, osztó, nyugalmi méret)."""
    if pth_android.is_fixed_window():
        return False, ""
    age = None
    try:
        p = pth_android._runtime_state_path()
        if os.path.exists(p):
            age = time.time() - os.path.getmtime(p)
    except OSError:
        pass
    try:
        import splitter as pth_splitter
        sp_active = bool(pth_splitter.is_running())
    except Exception:
        sp_active = False
    try:
        exp = pth_android.expected_dimensions()
    except Exception:
        exp = None
    return enter_blocked(age, sp_active, android_sz, exp)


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
    last_android_sz = None
    rec_attempts = 0
    last_rec_t = 0.0
    logged_give_up = False
    st = read_state()
    st.update({"auto": False, "android_fs": None})
    write_state(st)

    def _maybe_recover(front_win, android_sz):
        nonlocal rec_attempts, last_rec_t, logged_give_up
        if front_win is None or os.environ.get("PTH_TEST") or pth_android.is_fixed_window():
            return
        try:
            state_file = pth_android._runtime_state_path()
            if os.path.exists(state_file) and (time.time() - os.path.getmtime(state_file)) < MODE_GRACE_S:
                return
        except OSError:
            pass
        try:
            import splitter as pth_splitter
            sp_active = pth_splitter.is_running()
        except Exception:
            sp_active = False
        if front_win.get("fullscreen"):
            sw, sh, _ = pth_android.window_dimensions()
            exp = (sw, sh, False)
        else:
            exp = pth_android.expected_dimensions()
        tl_sz = pth_toplevels.query_toplevel_size(app_id=front_win.get("app_id"), timeout=0.4)
        act, rec_attempts, gave_up = decide_geometry_recovery(
            bool(front_win.get("fullscreen")),
            bool(front_win.get("maximized")),
            tl_sz,
            android_sz,
            exp,
            splitter_active=sp_active,
            attempts=rec_attempts,
            last_recover_t=last_rec_t,
            now=time.monotonic(),
        )
        if act == "restore":
            last_rec_t = time.monotonic()
            ok = pth_android.restore_window_mode()
            log(f"geometria-helyreállítás ({rec_attempts}/{MAX_RECOVER}) tl={tl_sz} android={android_sz} elvart={exp}: {'ok' if ok else 'hiba'}")
        elif act == "re_fullscreen":
            last_rec_t = time.monotonic()
            ok = enter_android_fullscreen(cli, front_win)
            log(f"fs-geometria-helyreállítás ({rec_attempts}/{MAX_RECOVER}) tl={tl_sz} android={android_sz} elvart={exp}: {'ok' if ok else 'hiba'}")
        elif gave_up and not logged_give_up:
            logged_give_up = True
            log(f"geometria-helyreállítás korlát elérve ({MAX_RECOVER}×): tl={tl_sz} android={android_sz} elvart={exp}")
        elif rec_attempts == 0:
            logged_give_up = False

    try:
        while not cli.finished and not stop:
            front = _android_front(cli)
            now = time.monotonic()
            if front is not None and not stream.alive() and now >= retry_at:
                if stream.start():
                    start_failures = 0
                    log("figyelés indul: " + str(front.get("app_id")))
                else:
                    start_failures += 1
                    delay = next_retry_delay(start_failures)
                    retry_at = now + delay
                    if start_failures <= len(RETRY_BACKOFF_STEPS):
                        log(f"figyelés indítása sikertelen ({start_failures}. próba), újrapróbálás {delay:.0f} mp múlva")
            elif front is None:
                start_failures = 0
                last_android_sz = None
                rec_attempts = 0
                logged_give_up = False
                if stream.alive():
                    stream.stop()
                    # A fájlból újra: a nav.py közben jelezhetett kézi kilépést („suppressed”),
                    # azt a memóriabeli másolat nem írhatja felül
                    st = read_state()
                    st["android_fs"] = None
                    write_state(st)
            fds = [cli.sock.fileno()]
            if stream.alive():
                fds.append(stream.fileno())
            timeout = None
            if front is not None and not stream.alive():
                timeout = max(0.2, retry_at - now)
            elif front is not None and rec_attempts > 0 and not logged_give_up:
                timeout = max(0.2, RECOVER_COOLDOWN_S - (now - last_rec_t))
            try:
                r, _, _ = select.select(fds, [], [], timeout)
            except InterruptedError:
                continue
            wl_changed = False
            if cli.sock.fileno() in r:
                wl_changed = cli.pump_nonblocking()
            if stream.alive() and stream.fileno() in r:
                lines = stream.read_lines()
                if lines is None:
                    stream.stop()
                    retry_at = time.monotonic() + RETRY_S
                    continue
                for ln in lines:
                    val, sz_val = parse_event(ln)
                    if val == "frozen":
                        stream.stop()
                        retry_at = time.monotonic() + RETRY_S
                        break
                    if sz_val is not None:
                        last_android_sz = sz_val
                    front = _android_front(cli)
                    if front is None:
                        continue
                    front_aid = str(front.get("app_id") or "")
                    cur = read_state()   # a nav.py közben jelezhetett kézi kilépést
                    if front_aid and st.get("app_id") and front_aid != st.get("app_id"):
                        # Másik Android-app került előtérbe: ne szivárogjon át az előző fs állapota
                        st["android_fs"] = None
                        st["suppressed"] = False
                        st["auto"] = bool(front.get("fullscreen"))
                        st["app_id"] = front_aid
                    else:
                        st.update({"suppressed": cur.get("suppressed", False), "auto": cur.get("auto", st.get("auto"))})
                    transition, why = False, ""
                    if val is True and st.get("android_fs") is False and not front.get("fullscreen"):
                        transition, why = _enter_blocked_now(sz_val or last_android_sz)
                    action, st = decide(st, val, bool(front.get("fullscreen")), transition=transition)
                    if transition:
                        log(f"app teljes képernyő átmenet közben ({why}) – nem követjük: {front.get('app_id')}")
                    st["app_id"] = str(front.get("app_id") or "")
                    if action:
                        last_rec_t = time.monotonic()
                        pth_android.touch_runtime_state()
                        if action == "enter":
                            ok = enter_android_fullscreen(cli, front)
                        else:
                            ok = exit_android_fullscreen(cli, front)
                        log(f"{action} {'ok' if ok else 'hiba'}: {st['app_id']}")
                    elif val is None:
                        log("ismeretlen dumpsys formátum (fs=?) – lásd: pi5-touch-home-root waydroid-info")
                    write_state(st)
                    _maybe_recover(front, last_android_sz)
            elif wl_changed:
                front = _android_front(cli)
                if front is not None:
                    _maybe_recover(front, last_android_sz)
            elif not r and front is not None and rec_attempts > 0 and not logged_give_up:
                _maybe_recover(front, last_android_sz)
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
