#!/usr/bin/env python3
"""Pi5 Touch Home – VNC (wayvnc) életben tartó figyelő.

Csak akkor és addig futtatja a wayvnc-t (kizárólag 127.0.0.1:5900, SSH-alagút
mögött), amíg a Beállításokban engedélyezve van (vnc.enabled) és az SSH aktív.
Ha a wayvnc leáll vagy beragad (nem ad RFB kézfogást a 127.0.0.1:5900 porton),
korlátozott várakozással (backoff) automatikusan újraindítja.

Használat:
  vnc_guard.py            figyelő hurok (egypéldányos zárolással)
  vnc_guard.py --probe    ellenőrzi, hogy a 127.0.0.1:5900 válaszol-e (0/1)
  vnc_guard.py --ensure   elindítja/felébreszti a háttérben futó figyelőt
"""
import errno
try:
    import fcntl
except ImportError:
    fcntl = None
import os
import signal
import socket
import subprocess
import sys
import threading
import time

APP_DIR = os.environ.get("PTH_APP_DIR", "/opt/pi5-touch-home")
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
for _d in (SRC_DIR, APP_DIR):
    if _d and _d not in sys.path:
        sys.path.insert(0, _d)

import settings as pth_settings  # noqa: E402

VNC_HOST = "127.0.0.1"
VNC_PORT = 5900
POLL_S = 5.0
START_GRACE_S = 4.0
PROBE_INTERVAL_S = 20.0
PROBE_RETRY_S = 2.0
PROBE_TIMEOUT_S = 1.5
FAIL_THRESHOLD = 2
STABLE_UPTIME_S = 30.0
BACKOFF_STEPS = (1.0, 2.0, 5.0, 15.0, 30.0)
LOG_MAX = 64 * 1024


def runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def lock_path():
    return os.path.join(runtime_dir(), "pi5-touch-home", "vnc-guard.lock")


def pid_path():
    return os.path.join(runtime_dir(), "pi5-touch-home", "vnc-guard.pid")


def ctl_socket_path():
    return os.path.join(runtime_dir(), "wayvncctl")


def log_path():
    return os.path.expanduser("~/.cache/pi5-touch-home/vnc.log")


def log_msg(msg, path=None):
    p = path or log_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            if os.path.getsize(p) >= LOG_MAX:
                os.replace(p, p + ".1")
        except OSError:
            pass
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def next_retry_delay(failures):
    """Exponenciális várakozás (1→2→5→15→30 mp) ismételt indulási hibánál."""
    idx = max(0, int(failures) - 1)
    if idx >= len(BACKOFF_STEPS):
        return BACKOFF_STEPS[-1]
    return BACKOFF_STEPS[idx]


def is_vnc_enabled(settings_path=None):
    cfg = pth_settings.load(settings_path)
    return bool((cfg.get("vnc") or {}).get("enabled", True))


def is_ssh_active(run_fn=None):
    fn = run_fn or subprocess.run
    for unit in ("ssh.service", "ssh.socket"):
        try:
            r = fn(
                ["systemctl", "is-active", "-q", unit],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
            if getattr(r, "returncode", r) == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def probe_rfb(host=VNC_HOST, port=VNC_PORT, timeout=PROBE_TIMEOUT_S):
    """Igaz, ha a VNC szerver TCP-n fogad és RFB kézfogással válaszol."""
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)
        banner = sock.recv(12)
        return isinstance(banner, (bytes, bytearray)) and banner.startswith(b"RFB ")
    except OSError:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def find_wayvnc_pids(user=None):
    u = user or pth_settings.login_user()
    cmd = ["pgrep", "-u", u, "-x", "wayvnc"] if u else ["pgrep", "-x", "wayvnc"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=4)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        if r.returncode != 0:
            return []
        return [int(tok) for tok in r.stdout.split() if tok.isdigit()]
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def stop_wayvnc(proc=None, user=None, timeout=2.0):
    """Leállítja a felügyelt és/vagy külső wayvnc folyamatokat."""
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
    pids = find_wayvnc_pids(user)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    if pids:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            alive = [p for p in pids if _pid_alive(p)]
            if not alive:
                break
            time.sleep(0.1)
        for pid in pids:
            if _pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except OSError as e:
        return e.errno == errno.EPERM


def session_alive():
    """Igaz, ha a Wayland munkamenet (labwc / socket) még él."""
    labwc_pid = os.environ.get("LABWC_PID", "").strip()
    if labwc_pid.isdigit() and not _pid_alive(int(labwc_pid)):
        return False
    wdisp = os.environ.get("WAYLAND_DISPLAY", "").strip()
    if wdisp:
        sock = wdisp if os.path.isabs(wdisp) else os.path.join(runtime_dir(), wdisp)
        if not os.path.exists(sock):
            return False
    return True


def _open_rotated_log(path=None):
    p = path or log_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            if os.path.getsize(p) >= LOG_MAX:
                os.replace(p, p + ".1")
        except OSError:
            pass
        return open(p, "a", encoding="utf-8")
    except OSError:
        return subprocess.DEVNULL


def _spawn_wayvnc():
    ctl = ctl_socket_path()
    if os.path.exists(ctl) and not find_wayvnc_pids():
        try:
            os.unlink(ctl)
        except OSError:
            pass
    out_f = _open_rotated_log()
    try:
        return subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            ["wayvnc", VNC_HOST, str(VNC_PORT)],
            stdin=subprocess.DEVNULL,
            stdout=out_f,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        if out_f not in (subprocess.DEVNULL, None):
            try:
                out_f.close()
            except OSError:
                pass


class VncSupervisor:
    """Állapotgép a wayvnc életben tartásához (tesztelhető, 0%- közeli üresjárati CPU)."""

    def __init__(
        self,
        is_enabled_fn=None,
        is_ssh_fn=None,
        probe_fn=None,
        find_pids_fn=None,
        spawn_fn=None,
        stop_fn=None,
        session_alive_fn=None,
        now_fn=None,
        log_fn=None,
        start_grace_s=START_GRACE_S,
        probe_interval_s=PROBE_INTERVAL_S,
        fail_threshold=FAIL_THRESHOLD,
    ):
        self._is_enabled = is_enabled_fn or is_vnc_enabled
        self._is_ssh = is_ssh_fn or is_ssh_active
        self._probe = probe_fn or probe_rfb
        self._find_pids = find_pids_fn or find_wayvnc_pids
        self._spawn = spawn_fn or _spawn_wayvnc
        self._stop = stop_fn or stop_wayvnc
        self._session_alive = session_alive_fn or session_alive
        self._now = now_fn or time.monotonic
        self._log = log_fn or log_msg
        self._start_grace_s = float(start_grace_s)
        self._probe_interval_s = float(probe_interval_s)
        self._fail_threshold = max(1, int(fail_threshold))

        self._child = None
        self._last_start_ts = 0.0
        self._last_probe_ts = 0.0
        self._probe_failures = 0
        self._crash_streak = 0
        self._next_start_after = 0.0
        self._prev_want = None

    def next_wait_seconds(self):
        if self._probe_failures > 0:
            return PROBE_RETRY_S
        if self._next_start_after > 0:
            rem = self._next_start_after - self._now()
            if 0 < rem < POLL_S:
                return max(0.2, rem)
        return POLL_S

    def shutdown(self):
        if self._child is not None:
            self._stop(self._child)
            self._child = None

    def step(self):
        if not self._session_alive():
            if self._child is not None:
                self._stop(self._child)
                self._child = None
            return "exit"

        now = self._now()
        try:
            en = bool(self._is_enabled())
        except Exception:  # noqa: BLE001
            en = True
        ssh_on = bool(self._is_ssh())
        want = en and ssh_on

        if not want:
            ext = self._find_pids()
            had_proc = (self._child is not None and self._child.poll() is None) or bool(ext)
            if had_proc:
                self._stop(self._child)
                self._log(f"wayvnc leállítva (vnc.enabled={en}, ssh={ssh_on})")
            elif self._prev_want is not False:
                self._log(f"wayvnc várakozik (vnc.enabled={en}, ssh={ssh_on})")
            self._child = None
            self._probe_failures = 0
            self._crash_streak = 0
            self._next_start_after = 0.0
            self._prev_want = False
            return "stopped"

        self._prev_want = True

        # Ha az általunk indított wayvnc közben kilépett
        if self._child is not None:
            rc = self._child.poll()
            if rc is not None:
                uptime = max(0.0, now - self._last_start_ts)
                if uptime >= STABLE_UPTIME_S:
                    self._crash_streak = 1
                else:
                    self._crash_streak += 1
                delay = next_retry_delay(self._crash_streak)
                self._next_start_after = now + delay
                self._log(f"wayvnc váratlanul kilépett (rc={rc}, futás={uptime:.1f}s); újraindítás {delay:.0f} mp múlva")
                self._child = None
                self._probe_failures = 0

        running = (self._child is not None and self._child.poll() is None) or bool(self._find_pids())
        if not running:
            if now < self._next_start_after:
                return "backoff"
            try:
                self._child = self._spawn()
                self._last_start_ts = now
                self._last_probe_ts = 0.0
                self._probe_failures = 0
                self._log(f"wayvnc elindítva ({VNC_HOST}:{VNC_PORT})")
                return "started"
            except OSError as e:
                self._crash_streak += 1
                delay = next_retry_delay(self._crash_streak)
                self._next_start_after = now + delay
                self._log(f"wayvnc indítási hiba: {e}; újrapróbálás {delay:.0f} mp múlva")
                return "start_error"

        # Futó wayvnc állapotának és elérhetőségének figyelése
        if self._last_start_ts > 0 and (now - self._last_start_ts) < self._start_grace_s:
            return "grace"

        need_probe = self._probe_failures > 0 or (now - self._last_probe_ts) >= self._probe_interval_s
        if not need_probe:
            return "idle"

        self._last_probe_ts = now
        if self._probe():
            self._probe_failures = 0
            if self._last_start_ts > 0 and (now - self._last_start_ts) >= STABLE_UPTIME_S:
                self._crash_streak = 0
            return "healthy"

        self._probe_failures += 1
        if self._probe_failures < self._fail_threshold:
            return "probe_retry"

        self._log(f"wayvnc nem válaszol a {VNC_HOST}:{VNC_PORT} címen ({self._probe_failures} próba) – újraindítás")
        self._stop(self._child)
        self._child = None
        self._probe_failures = 0
        self._crash_streak += 1
        delay = next_retry_delay(self._crash_streak)
        self._next_start_after = now + delay
        return "restarted_hung"


def _read_live_guard_pid():
    pp = pid_path()
    try:
        with open(pp, encoding="utf-8") as f:
            s = f.read().strip()
        if s.isdigit():
            pid = int(s)
            if _pid_alive(pid):
                return pid
    except OSError:
        pass
    return None


def wake_guard():
    """Azonnali ellenőrzésre ébreszti a futó vnc_guard folyamatot (SIGUSR1)."""
    pid = _read_live_guard_pid()
    if pid:
        try:
            os.kill(pid, signal.SIGUSR1)
            return True
        except OSError:
            pass
    return False


def ensure_guard_running(script_path=None):
    """Elindítja a vnc_guard figyelőt, ha még nem fut, különben felébreszti."""
    if os.environ.get("PTH_TEST"):
        return True
    if _read_live_guard_pid() is not None:
        wake_guard()
        return True
    sp = script_path
    if not sp:
        for cand in (os.path.join(APP_DIR, "vnc_guard.py"), os.path.abspath(__file__)):
            if os.path.isfile(cand):
                sp = cand
                break
    if not sp or not os.path.isfile(sp):
        return False
    try:
        pth_settings.spawn_detached([sys.executable, sp])
        return True
    except OSError:
        return False


def ensure_guard_running_async(script_path=None):
    if os.environ.get("PTH_TEST"):
        return None
    t = threading.Thread(target=ensure_guard_running, args=(script_path,), daemon=True)
    t.start()
    return t


def _acquire_single_instance_lock():
    if fcntl is None:
        return None
    lp = lock_path()
    os.makedirs(os.path.dirname(lp), mode=0o700, exist_ok=True)
    f = open(lp, "a+", encoding="utf-8")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _write_pid_file():
    pp = pid_path()
    try:
        os.makedirs(os.path.dirname(pp), mode=0o700, exist_ok=True)
        tmp = f"{pp}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"{os.getpid()}\n")
        os.replace(tmp, pp)
    except OSError:
        pass


def _remove_pid_file():
    pp = pid_path()
    try:
        with open(pp, encoding="utf-8") as f:
            if f.read().strip() != str(os.getpid()):
                return
        os.unlink(pp)
    except OSError:
        pass


def run_loop():
    lock_f = _acquire_single_instance_lock()
    if lock_f is None and fcntl is not None:
        return 0
    _write_pid_file()
    stop_evt = threading.Event()
    wake_evt = threading.Event()
    sup = VncSupervisor()

    def _on_stop(_signum, _frame):
        stop_evt.set()
        wake_evt.set()

    def _on_wake(_signum, _frame):
        wake_evt.set()

    signal.signal(signal.SIGTERM, _on_stop)
    signal.signal(signal.SIGINT, _on_stop)
    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, _on_wake)

    try:
        while not stop_evt.is_set():
            wake_evt.clear()
            res = sup.step()
            if res == "exit":
                break
            if res == "started":
                # Rövid ellenőrzés után azonnal az első próbát is futtathatja a következő körben
                wait_s = sup._start_grace_s
            else:
                wait_s = sup.next_wait_seconds()
            wake_evt.wait(wait_s)
    finally:
        sup.shutdown()
        _remove_pid_file()
        if lock_f is not None:
            try:
                lock_f.close()
            except OSError:
                pass
    return 0


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    if "--probe" in args:
        return 0 if probe_rfb() else 1
    if "--ensure" in args:
        return 0 if ensure_guard_running() else 1
    return run_loop()


if __name__ == "__main__":
    sys.exit(main())
