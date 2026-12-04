#!/usr/bin/env python3
"""Pi5 Touch Home – gyors, tartós csatorna az Android billentyűeseményekhez.

A root segédből (pi5-touch-home-root waydroid-back) hívva egy tartós
lxc-attach munkameneten és 0600-s root Unix socketen át küldi a
KEYCODE_BACK (4) eseményt (/system/bin/cmd input keyevent 4), így nincs
ismételt Python/waydroid-CLI/lxc-attach indítási késés.
"""
import fcntl
import os
import select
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

# Időkorlátok: a kliens (12 mp) mindig tovább vár, mint a démon egy kérésre adott legrosszabb válaszideje
# (küldés + egy újraindított héjjal megismételt küldés), így nem küld kétszer Vissza-t.
SERVER_SEND_TIMEOUT_S = 1.5
CLIENT_TIMEOUT_S = 12.0
# A démon ennyi tétlenség után, vagy ha a konténer nem RUNNING, tisztán leáll
IDLE_EXIT_S = 300.0
STATE_CHECK_S = 5.0

if os.geteuid() != 0 and os.environ.get("PTH_TEST"):
    SOCK_PATH = os.environ.get("PTH_WD_SOCK", "/tmp/pth-wd-input.sock")
    LOCK_PATH = os.environ.get("PTH_WD_LOCK", "/tmp/pth-wd-input.lock")
    WD_LOCK_PATH = os.environ.get("PTH_WD_SHARED_LOCK", "/tmp/pth-waydroid.lock")
    WD_AWAKE_PATH = os.environ.get("PTH_WD_AWAKE", "/tmp/pth-waydroid.awake")
else:
    SOCK_PATH = "/run/pi5-touch-home-waydroid-input.sock"
    LOCK_PATH = "/run/pi5-touch-home-waydroid-input.lock"
    # A pi5-touch-home-root közös Waydroid zárja és ébresztési jelzője
    WD_LOCK_PATH = "/run/pi5-touch-home-waydroid.lock"
    WD_AWAKE_PATH = "/run/pi5-touch-home-waydroid.awake"


def _run(cmd, timeout=2.0):
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"},
        )
        return r.returncode, r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def container_state():
    rc, out = _run(["lxc-info", "-P", LXC_DIR, "-n", LXC_NAME, "-sH"], 2.0)
    return out.upper() if rc == 0 else "STOPPED"


def _shared_lock(wait_s):
    """A root segéd közös Waydroid zárja (flock), legfeljebb wait_s várakozással.
    Visszaadja a nyitott fájlt (zárva tartva) vagy None-t, ha nem sikerült."""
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
    return subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"},
    )


def _send_via_shell(proc, code, timeout=SERVER_SEND_TIMEOUT_S):
    if proc is None or proc.poll() is not None:
        return False
    cmd = f"/system/bin/cmd input keyevent {code}; echo {MARKER.decode()}\n".encode()
    try:
        proc.stdin.write(cmd)
        proc.stdin.flush()
    except OSError:
        return False
    fd = proc.stdout.fileno()
    buf = b""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = max(0.05, deadline - time.monotonic())
        r, _, _ = select.select([fd], [], [], rem)
        if not r:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            return False
        if not chunk:
            return False
        buf += chunk
        if MARKER in buf:
            return True
    return False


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
        except OSError:
            pass


def run_daemon(attach_argv=None, sock_path=SOCK_PATH, lock_path=LOCK_PATH,
               idle_exit_s=IDLE_EXIT_S, state_fn=None):
    """Tartós lxc-attach héjat tart nyitva és kiszolgálja a socket kéréseket.

    Tisztán leáll SIGTERM-re (pl. a waydroid-freeze előtt), idle_exit_s tétlenség után,
    vagy ha a konténer már nem RUNNING (STOPPED / FROZEN). A lock_path fájlt nem törli,
    így az flock kizárás akkor is működik, ha közben új démon indul."""
    real = attach_argv is None
    if state_fn is None:
        state_fn = container_state if real else (lambda: "RUNNING")
    lock_fd = open(lock_path, "w", encoding="utf-8")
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

    proc = _spawn_shell(attach_argv)
    last_req = time.monotonic()
    last_check = last_req
    try:
        while not stop:
            r, _, _ = select.select([srv], [], [], 1.0)
            if not r:
                now = time.monotonic()
                if idle_exit_s and now - last_req >= idle_exit_s:
                    break
                if now - last_check >= STATE_CHECK_S:
                    last_check = now
                    if state_fn() != "RUNNING":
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
                action = raw.decode("utf-8", errors="replace").strip()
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
        srv.close()
        _close_proc(proc)
        lock_fd.close()
    return 0


def _try_socket(action, sock_path=SOCK_PATH, timeout=CLIENT_TIMEOUT_S):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        s.sendall(f"{action}\n".encode("utf-8"))
        resp = s.recv(64)
        return resp.strip() == b"ok"
    except OSError:
        return False
    finally:
        s.close()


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
    if _try_socket(action, sock_path=sock_path):
        return 0
    if not ensure_fn():
        return 1
    try:
        subprocess.Popen(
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
        if os.path.exists(sock_path) and _try_socket(action, sock_path=sock_path):
            return 0
        time.sleep(0.02)
    return 0 if direct_keyevent(code) else 1


def main(argv):
    if len(argv) == 2 and argv[1] == "daemon":
        return run_daemon()
    if len(argv) == 3 and argv[1] == "send" and argv[2] in KEYCODES:
        return send_action(argv[2])
    print("Használat: waydroid_input.py send back | daemon", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
