#!/usr/bin/env python3
"""Pi5 Touch Home – frissítés utáni újratöltés a futó munkamenetben.

A launcher az indulásakor hívja (háttérszálon). Ha a /opt/pi5-touch-home/VERSION a munkamenet
(labwc) indulása óta, vagy a launcher legutóbbi indulása óta változott – frissítés,
visszaállítás vagy kézi config.sh –, a többi futó komponenst is újratölti:

- felhasználói szolgáltatások: systemctl --user daemon-reload, a végén a hangszóró újraindítása (ha fut;
  az épp szóló bemondást legfeljebb SPEAKER_WAIT_S ideig megvárja);
- labwc: a méretfüggő beállítások újragenerálása (display.py window-rules) + labwc --reconfigure;
- alsó sáv: a saját szolgáltatása indul újra; a régebbi munkamenet waybar-hurka előbb leáll (start_bar);
- billentyűhang (keyclick.py), kézmozdulatok (lisgd): leállítás, az autostart hurkai azonnal
  újraindítják őket az új fájlokkal.

Normál indításkor (nincs változás) semmit nem csinál. A munkamenet-indító és az autostart
változását a root segéd jelzi (REBOOT_REQUIRED=1), azt csak újraindítás hozza be.
Az állapot a $XDG_RUNTIME_DIR/pi5-touch-home/session-build fájlban van (újraindításkor törlődik), és csak
a befejezett újratöltés után frissül: ha a launcher közben leáll, a következő indulása elölről kezdi.
"""
import http.client
import json
import os
import subprocess
import sys
import threading
import time

APP = os.environ.get("PTH_APP_DIR", "/opt/pi5-touch-home")
VERSION_FILE = os.path.join(APP, "VERSION")
SPEAKER_UNIT = "pi5-touch-home-speaker.service"
SPEAKER_WAIT_S = 60


def _runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def _stamp_path():
    return os.path.join(_runtime_dir(), "pi5-touch-home", "session-build")


def waybar_reload_marker_path():
    return os.path.join(_runtime_dir(), "pi5-touch-home", "waybar-reloading")


def _set_waybar_reload_deadline(ttl_s):
    p = waybar_reload_marker_path()
    try:
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        tmp = f"{p}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"{time.time() + float(ttl_s):.3f}\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except OSError:
        pass


def waybar_reload_remaining_s(now=None):
    """Visszaadja a tervezett waybar-újraindításból hátralévő mp-et (lejárt/hiányzó = 0.0)."""
    p = waybar_reload_marker_path()
    try:
        with open(p, encoding="utf-8") as f:
            until = float(f.read().strip())
    except (OSError, ValueError):
        return 0.0
    t = time.time() if now is None else float(now)
    rem = until - t
    if rem <= 0.0:
        try:
            os.unlink(p)
        except OSError:
            pass
        return 0.0
    return rem


def _log(msg):
    try:
        p = os.path.expanduser("~/.cache/pi5-touch-home/session.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} {msg}\n")
    except OSError:
        pass


def build_id():
    """A telepített változat azonosítója: a VERSION tartalma + módosítási ideje."""
    st = os.stat(VERSION_FILE)
    with open(VERSION_FILE, encoding="utf-8", errors="replace") as f:
        return f"{st.st_mtime_ns} {f.read().strip()}", st.st_mtime


def _labwc_pid():
    pid = os.environ.get("LABWC_PID", "")
    if pid.isdigit():
        return int(pid)
    try:
        out = subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "labwc"],  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                             capture_output=True, text=True, timeout=3).stdout.split()
        return int(out[0]) if out else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def proc_start_time(pid):
    """Egy folyamat indulási ideje (epoch mp) a /proc alapján, vagy None."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as f:
            rest = f.read().rsplit(")", 1)[1].split()
        ticks = int(rest[19])  # 22. mező: starttime (a 3. mezőtől számolva a 20.)
        with open("/proc/stat", encoding="ascii") as f:
            btime = next(int(ln.split()[1]) for ln in f if ln.startswith("btime "))
        return btime + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def needs_reload():
    """Igaz, ha a munkamenet / a legutóbbi befejezett újratöltés óta új változat települt.
    Az állapotot ilyenkor a hívó írja, az újratöltés végén (mark_reloaded)."""
    try:
        cur, mtime = build_id()
    except OSError:
        return False
    sp = _stamp_path()
    try:
        with open(sp, encoding="utf-8") as f:
            prev = f.read().strip()
    except OSError:
        prev = None
    if prev is None:
        # Első launcher-indulás ebben a munkamenetben (vagy egy régebbi launcher frissített):
        # ha a VERSION frissebb a labwc indulásánál, a munkamenet közben települt új változat
        pid = _labwc_pid()
        started = proc_start_time(pid) if pid else None
        changed = started is not None and mtime > started + 2
    else:
        changed = prev != cur
    if not changed:
        mark_reloaded(cur)
    return changed


def mark_reloaded(cur):
    """Ehhez a változathoz nem kell több újratöltés."""
    sp = _stamp_path()
    try:
        os.makedirs(os.path.dirname(sp), mode=0o700, exist_ok=True)
        tmp = f"{sp}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(cur + "\n")
        os.replace(tmp, sp)
    except OSError:
        pass


def _run(cmd, timeout=15, env=None):
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                              timeout=timeout, env=env).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


def _speaker_busy():
    """Szól-e épp bemondás, a hangszóró saját állapota szerint (ha nem válaszol: nem)."""
    try:
        with open(os.environ.get("PTH_SPEAKER_CONFIG")
                  or os.path.expanduser("~/.config/pi5-touch-home/speaker.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        token = str(cfg.get("token") or "").strip()
        con = http.client.HTTPConnection("127.0.0.1", int(cfg.get("port") or 8124), timeout=2)
        try:
            con.request("GET", "/status", headers={"Authorization": f"Bearer {token}"} if token else {})
            return json.loads(con.getresponse().read()).get("state") in ("STATE_PLAYING_TTS", "STATE_PAUSED")
        finally:
            con.close()
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
        return False


def restart_speaker(wait_s=SPEAKER_WAIT_S):
    """A futó hangszóró újraindítása az új kóddal; a kikapcsoltat nem indítja el. Az eredmény szövege."""
    if _run(["systemctl", "--user", "is-active", "-q", SPEAKER_UNIT], 5) != 0:
        return "hangszóró nem fut"
    until = time.monotonic() + wait_s
    while _speaker_busy() and time.monotonic() < until:
        time.sleep(0.5)
    if _run(["systemctl", "--user", "try-restart", SPEAKER_UNIT], 30) != 0:
        return "a hangszóró újraindítása NEM sikerült"
    return "hangszóró újraindítva"


BAR_UNIT = "pi5-touch-home-bar.service"


def start_bar(pid):
    """Az alsó sáv az új kóddal. A 0.7 előtti munkamenet autostart-hurka a waybart újra meg újra elindítaná: az előbb áll le,
    maga a waybar viszont marad, amíg a saját sáv kész nem lesz (bar.py), így a képernyő nem marad sáv nélkül."""
    uid = str(os.getuid())
    _run(["pkill", "-u", uid, "-f", "^sh -c .*while kill -0.*waybar -c"], 5)
    if _run(["systemctl", "--user", "restart", BAR_UNIT], 15) == 0:
        return True
    try:
        subprocess.Popen([os.path.join(APP, "bar-run.sh")], env=dict(os.environ, **({"LABWC_PID": str(pid)} if pid else {})),  # noqa: S603  # fix parancs
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
    except OSError:
        return False
    return True


def reload_session():
    """A futó komponensek újratöltése az új változattal (hiba esetén a többi lépés megy tovább)."""
    uid = str(os.getuid())
    _set_waybar_reload_deadline(12.0)
    try:
        import event_log as pth_event_log
        pth_event_log.log_event("ui", "session_reload", "post_update", phase="start")
    except Exception:
        pth_event_log = None
    _run(["systemctl", "--user", "daemon-reload"])
    if _run(["systemctl", "--user", "is-active", "-q", "xdg-desktop-portal.service"], 5) == 0:
        _run(["systemctl", "--user", "try-restart", "xdg-desktop-portal.service"], 15)
    _run(["systemctl", "--user", "stop", "waybar.service"], 5)
    _run([sys.executable, os.path.join(APP, "display.py"), "window-rules"], 30)
    if os.path.isfile(os.path.join(APP, "system_theme.py")):
        _run([sys.executable, os.path.join(APP, "system_theme.py"), "sync"], 25)
    pid = _labwc_pid()
    if pid:
        _run(["labwc", "--reconfigure"], 5, env=dict(os.environ, LABWC_PID=str(pid)))
    start_bar(pid)
    # Csak maga a python folyamat (az autostart „sh -c … keyclick.py” hurka marad, újraindítja)
    _run(["pkill", "-u", uid, "-f", "^[^ ]*python3? " + os.path.join(APP, "keyclick[.]py")], 5)
    _run(["pkill", "-u", uid, "-f", "^[^ ]*python3? " + os.path.join(APP, "fullscreen_watch[.]py")], 5)
    osk_script = os.path.join(APP, "osk_proxy.py")
    osk_pat = "^[^ ]*python3? " + os.path.join(APP, "osk_proxy[.]py")
    osk_loop_pat = "while kill -0.*osk_proxy[.]py"
    if _run(["pgrep", "-u", uid, "-f", osk_pat], 5) == 0:
        _run(["pkill", "-u", uid, "-f", osk_pat], 5)
        _run(["pkill", "-u", uid, "-x", "squeekboard"], 5)
    # Ha a felügyeleti hurok leállt (pl. régi config.sh cleanup miatt), indítsuk újra
    # magát a normál hurkot a labwc PID-jéhez kötve, ne árván futó osk_proxy folyamatot!
    if pid and os.path.isfile(osk_script) and _run(["pgrep", "-u", uid, "-f", osk_loop_pat], 5) != 0:
        loop_cmd = (
            "d=2; while kill -0 $LABWC_PID 2>/dev/null; do t0=$(date +%s); "
            f"python3 {osk_script}; "
            "[ $(( $(date +%s) - t0 )) -ge 30 ] && d=2; sleep $d; d=$((d * 2)); "
            "[ $d -gt 60 ] && d=60; done"
        )
        env_osk = dict(os.environ, LABWC_PID=str(pid))
        env_osk.setdefault("SQUEEKBOARD_KEYBOARDSDIR", os.path.expanduser("~/.local/share/squeekboard/keyboards"))
        try:
            subprocess.Popen(  # noqa: S603  # fix felügyeleti hurok, nincs felhasználói bemenet
                ["sh", "-c", loop_cmd],
                env=env_osk,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError:
            pass
    _run(["pkill", "-u", uid, "-x", "lisgd"], 5)
    # Régi vnc_guard felügyeleti hurok leállítása, majd az őr SIGHUP-pal (a wayvnc marad,
    # az élő VNC-kapcsolat nem szakadhat meg); utána egyetlen új hurok + őr indul (--ensure).
    vnc_pat = "^[^ ]*python3? " + os.path.join(APP, "vnc_guard[.]py")
    _run(["pkill", "-u", uid, "-f", "while kill -0.*vnc_guard[.]py"], 5)
    _run(["pkill", "-HUP", "-u", uid, "-f", vnc_pat], 5)
    for _ in range(15):
        if _run(["pgrep", "-u", uid, "-f", vnc_pat], 2) != 0:
            break
        time.sleep(0.1)
    if os.path.isfile(os.path.join(APP, "vnc_guard.py")):
        env_vnc = dict(os.environ, LABWC_PID=str(pid)) if pid else None
        _run([sys.executable, os.path.join(APP, "vnc_guard.py"), "--ensure"], 10, env=env_vnc)
    _set_waybar_reload_deadline(3.5)
    speaker = restart_speaker()
    if pth_event_log is not None:
        pth_event_log.log_event("ui", "session_reload", "post_update", phase="done")
    _log(f"frissítés után: {speaker}; labwc, alsó sáv, billentyűhang, teljes képernyő figyelő, kézmozdulatok, VNC figyelő újratöltve")


def maybe_reload_async():
    """A launcher indulásakor: ha kell, háttérszálon újratölt (a felületet nem akasztja)."""
    if os.environ.get("PTH_TEST"):
        return

    def work():
        try:
            if needs_reload():
                cur = build_id()[0]
                reload_session()
                mark_reloaded(cur)
        except Exception as e:  # noqa: BLE001 – a launcher indulását semmi nem akaszthatja meg
            _log(f"frissítés utáni újratöltés hiba: {e}")

    threading.Thread(target=work, daemon=True).start()


if __name__ == "__main__":
    if "--check" in sys.argv[1:]:
        print("reload" if needs_reload() else "nothing")
    elif "--reload" in sys.argv[1:]:
        reload_session()
    else:
        print("használat: post_update.py --check | --reload", file=sys.stderr)
        sys.exit(64)
