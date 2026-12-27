#!/usr/bin/env python3
"""Próbaindító: egy parancsot elkülönítve futtat, és a végén mindent leállít, ami belőle indult.

    python3 tests/probe.py [--limit MP] [--live] -- parancs …

Elkülönítés: saját, eldobható XDG_RUNTIME_DIR és saját D-Bus, így a próba nem éri el (és nem írja felül) az élő
munkamenet foglalatait; saját hibanapló (PTH_ERROR_LOG, a végén kiírja), az élő errors.log érintetlen; és saját folyamat-névtér, így az élő folyamatokat nem is látja, jelet sem küldhet nekik.
A `--live` ezt kihagyja: annak, ami az élő kijelzőn mér.

Leállítás: a parancs végén, hibánál, INT / TERM / HUP jelre, időkorlátnál, és ha megszűnt, ami indította (a
hívó szkript, az SSH-kapcsolat) vagy a kimenetét olvasta. A leszármazottak akkor is megvannak, ha démonná váltak:
a próbaindító a kernelnél befogadónak jelentkezik (PR_SET_CHILD_SUBREAPER). Két példányban fut, a külső a
belsőre ügyel és viszont, ezért bármelyikük kilövése után is rend marad.

Szkriptből, az elején:  [ -n "${PTH_PROBE:-}" ] || exec python3 "$(dirname "$0")/probe.py" -- bash "$0" "$@"
Kilépési kód: a parancsé; 124: időkorlát, 129: megszűnt az indítója, 128 + jel: jelre állt le.
"""
import argparse
import contextlib
import ctypes
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time

LIMIT_S = 1800
TERM_S = float(os.environ.get("PTH_PROBE_TERM_S", 3))      # ennyi idő jut a szabályos leállásra,
KILL_S = 3.0                                               # és ennyi a kényszerítettre
PR_SET_CHILD_SUBREAPER = 36
WALL = ["unshare", "--user", "--map-current-user", "--pid", "--fork", "--kill-child", "--mount-proc"]
SIGNALS = (signal.SIGINT, signal.SIGTERM, *([signal.SIGHUP] if hasattr(signal, "SIGHUP") else []))


def parents():
    """Minden folyamat szülője: {pid: ppid}."""
    out = {}
    for name in filter(str.isdigit, os.listdir("/proc")):
        with contextlib.suppress(OSError), open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as f:
            out[int(name)] = int(f.read().rsplit(")", 1)[1].split()[1])
    return out


def ancestors(pid):
    table, out = parents(), []
    while (pid := table.get(pid, 0)) > 1:
        out.append(pid)
    return out


def descendants(pid):
    kids = {}
    for p, parent in parents().items():
        kids.setdefault(parent, []).append(p)
    out, queue = [], [pid]
    while queue:
        more = kids.get(queue.pop(), [])
        out += more
        queue += more
    return out


def reap():
    """A kilépett gyerekek (a befogadottak is) eltakarítása; {pid: kilépési kód}."""
    out = {}
    with contextlib.suppress(ChildProcessError):
        while (got := os.waitpid(-1, os.WNOHANG))[0]:
            code = os.waitstatus_to_exitcode(got[1])
            out[got[0]] = code if code >= 0 else 128 - code
    return out


def sweep(patience):
    """Minden leszármazott leállítása, `patience` másodpercig szabályosan; ahány az első körben volt."""
    first = None
    for sig, seconds in ((signal.SIGTERM, patience), (signal.SIGKILL, KILL_S)):
        end, told = time.monotonic() + seconds, set()
        while time.monotonic() < end:
            reap()
            left = descendants(os.getpid())
            first = len(left) if first is None else first
            if not left:
                return first
            for pid in left:                     # közben is születhet új, azt is meg kell szólítani
                if pid not in told:
                    told.add(pid)
                    with contextlib.suppress(OSError):
                        os.kill(pid, sig)
            time.sleep(0.05)
    return first


def supervise(cmd, limit, patience):
    """A parancs futtatása, amíg véget nem ér vagy le nem kell állítani; (kilépési kód, mennyi maradt utána)."""
    ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    got, (wake_r, wake_w) = [], os.pipe()
    os.set_blocking(wake_w, False)
    signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)
    for sig in SIGNALS:
        signal.signal(sig, lambda s, _f: got.append(s))
    signal.signal(signal.SIGCHLD, lambda *_: None)

    poll, gone = select.poll(), set()
    poll.register(wake_r, select.POLLIN)
    for pid in ancestors(os.getpid()):
        with contextlib.suppress(OSError):
            gone.add(fd := os.pidfd_open(pid))
            poll.register(fd, select.POLLIN)
    for fd in (1, 2):                            # az olvasó eltűnése így is kiderül, ha a próba épp nem ír
        with contextlib.suppress(OSError):
            os.fstat(fd)
            gone.add(fd)
            poll.register(fd, 0)

    child, code, end = subprocess.Popen(cmd).pid, None, time.monotonic() + limit
    while code is None:
        code = reap().get(child)
        if code is not None:
            break
        if got:
            code = 128 + got[0]
        elif time.monotonic() >= end:
            code = 124
        else:
            ready = {fd for fd, _e in poll.poll(max(0.0, end - time.monotonic()) * 1000)}
            if ready & gone:
                code = 129
            elif wake_r in ready:
                os.read(wake_r, 512)
    return code, sweep(patience)


def unmount(folder):
    """A portálok és a gvfs FUSE-csatolásai kilőtt kiszolgáló után megmaradnak."""
    with open("/proc/self/mounts", encoding="utf-8") as f:
        for point in [ln.split()[1] for ln in f]:
            if point.startswith(folder + "/"):
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    subprocess.run(["fusermount3", "-uz", point], capture_output=True, timeout=5)


def wall():
    """A saját folyamat-névtér parancsa. Ahol nem engedélyezett, ott a felület jelküldése van kikapcsolva: a sávját
    felhasználó szerint keresi, így az élő is megkapná."""
    try:
        if subprocess.run([*WALL, "true"], capture_output=True, timeout=10).returncode == 0:
            return WALL
    except (OSError, subprocess.TimeoutExpired):
        pass
    os.environ.update(PTH_TEST_NO_SIGNAL="1", PTH_TEST_NO_WB_RELOAD="1")
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=float, default=LIMIT_S)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--inner", default=None, help=argparse.SUPPRESS)
    ap.add_argument("cmd", nargs="+")
    a = ap.parse_args()
    folder = a.inner
    if a.inner is None:                          # a külső példány: a parancsa a belső
        folder = "" if a.live else tempfile.mkdtemp(prefix="pth-probe-")
        os.environ["PTH_PROBE"] = "1"
        if folder:
            os.environ["XDG_RUNTIME_DIR"] = folder
            for name in ("DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY", "DISPLAY"):
                os.environ.pop(name, None)
            os.environ["PTH_ERROR_LOG"] = os.path.join(folder, "errors.log")     # az élő hibanaplóba ne kerüljön
        cmd = [sys.executable, os.path.abspath(__file__), "--limit", str(a.limit), "--inner", folder, "--", *a.cmd]
        patience = TERM_S + KILL_S               # a belsőnek legyen ideje rendet tenni
        limit = a.limit + patience + 5
    else:
        cmd, limit = ([*wall(), "dbus-run-session", "--", *a.cmd] if folder else a.cmd), a.limit
        patience = TERM_S
    try:
        code, left = supervise(cmd, limit, patience)
        if left:
            with contextlib.suppress(OSError):
                print(f"probe: {left} ottmaradt folyamat leállítva", file=sys.stderr, flush=True)
    finally:
        if folder:
            if a.inner is None:
                with contextlib.suppress(OSError), open(os.path.join(folder, "errors.log"), encoding="utf-8", errors="replace") as f:
                    print("probe: a felület hibái:\n" + f.read()[-8000:], file=sys.stderr, flush=True)
            unmount(folder)
            shutil.rmtree(folder, ignore_errors=True)
    # A kimenet olvasója már nem biztos, hogy megvan: a kilépéskori ürítés hibája ne írja át a kódot
    os._exit(code)


if __name__ == "__main__":
    main()
