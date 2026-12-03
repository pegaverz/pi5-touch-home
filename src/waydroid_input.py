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

if os.geteuid() != 0 and os.environ.get("PTH_TEST"):
    SOCK_PATH = os.environ.get("PTH_WD_SOCK", "/tmp/pth-wd-input.sock")
    LOCK_PATH = os.environ.get("PTH_WD_LOCK", "/tmp/pth-wd-input.lock")
else:
    SOCK_PATH = "/run/pi5-touch-home-waydroid-input.sock"
    LOCK_PATH = "/run/pi5-touch-home-waydroid-input.lock"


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


def ensure_running():
    st = container_state()
    if st == "FROZEN":
        _run(["lxc-unfreeze", "-P", LXC_DIR, "-n", LXC_NAME], 3.0)
        st = container_state()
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


def _send_via_shell(proc, code, timeout=2.0):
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


def run_daemon(attach_argv=None, sock_path=SOCK_PATH, lock_path=LOCK_PATH):
    """Tartós lxc-attach héjat tart nyitva és kiszolgálja a socket kéréseket."""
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
    try:
        while not stop:
            r, _, _ = select.select([srv], [], [], 5.0)
            if not r:
                if proc.poll() is not None:
                    if attach_argv is None and not ensure_running():
                        break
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
        _close_proc(proc)
        srv.close()
        for p in (sock_path, lock_path):
            try:
                os.unlink(p)
            except OSError:
                pass
        lock_fd.close()
    return 0


def _try_socket(action, sock_path=SOCK_PATH, timeout=1.8):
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


def send_action(action, sock_path=SOCK_PATH):
    code = KEYCODES.get(action)
    if not code:
        return 64
    if _try_socket(action, sock_path=sock_path):
        return 0
    if not ensure_running():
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
