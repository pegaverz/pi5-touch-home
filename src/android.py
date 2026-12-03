#!/usr/bin/env python3
"""Pi5 Touch Home – Android (Waydroid) munkamenet- és alkalmazáskezelő.

Ha az Android még nem fut, elindítja a Waydroid munkamenetet, megvárja amíg
valóban betölt (Session RUNNING + sys.boot_completed == 1), és csak utána
nyitja meg a kért alkalmazást. Nem importál GTK-t, így CLI-ből is gyors.
"""
import os
import re
import subprocess
import sys
import time

ANDROID_MARKER = "/var/lib/pi5-touch-home/android"
WAYDROID_TUNED_MARKER = "/var/lib/pi5-touch-home/waydroid-tuned"
ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
WAYDROID_CFG = "/var/lib/waydroid/waydroid.cfg"
IMAGE_DIRS = (
    "/var/lib/waydroid/images",
    "/etc/waydroid-extra/images",
    "/usr/share/waydroid-extra/images",
)
DEFAULT_TIMEOUT = 90


def _run(cmd, timeout=10):
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def is_installed():
    """Igaz, ha a Waydroid képfájlok vagy a telepítési jelzőfájl megvan."""
    if os.path.isfile(ANDROID_MARKER):
        return True
    dirs = list(IMAGE_DIRS)
    try:
        with open(WAYDROID_CFG, encoding="utf-8", errors="replace") as f:
            for ln in f:
                m = re.match(r"^\s*images_path\s*=\s*(.+)$", ln)
                if m:
                    dirs.insert(0, m.group(1).strip())
    except OSError:
        pass
    for d in dirs:
        if d and os.path.isfile(os.path.join(d, "system.img")) and os.path.isfile(os.path.join(d, "vendor.img")):
            return True
    return False


def container_active():
    rc, out, _ = _run(["systemctl", "is-active", "waydroid-container.service"], 3)
    return rc == 0 and out.strip() == "active"


def status():
    """'running' | 'stopped' | 'not_installed'."""
    if not is_installed():
        return "not_installed"
    if not container_active():
        return "stopped"
    rc, out, err = _run(["waydroid", "status"], 6)
    txt = out + err
    if rc != 0 or "not initialized" in txt.lower():
        return "not_installed"
    if "RUNNING" in txt:
        return "running"
    return "stopped"


def is_running():
    return status() == "running"


def is_boot_completed():
    """Igaz, ha az Android rendszer befejezte az indulást (sys.boot_completed == 1)."""
    rc, out, _ = _run(["waydroid", "prop", "get", "sys.boot_completed"], 4)
    return rc == 0 and out.strip() == "1"


def _ensure_tuned_once():
    if os.path.isfile(WAYDROID_TUNED_MARKER) or not os.path.isfile(ROOT_HELPER):
        return
    if os.environ.get("PTH_TEST"):
        return
    _run(["sudo", "-n", ROOT_HELPER, "waydroid-tune"], 10)


def start_session_and_wait(timeout=DEFAULT_TIMEOUT, on_progress=None):
    """Elindítja a Waydroidot ha áll, és megvárja a teljes betöltést.

    Visszaadja: (siker_bool, magyar_uzenet).
    """
    if not is_installed():
        return False, "Az Android nincs telepítve"

    if is_running() and is_boot_completed():
        _ensure_tuned_once()
        return True, "Android kész"

    deadline = time.monotonic() + max(10, int(timeout))

    if not is_running():
        if on_progress:
            on_progress("Android indítása…")
        try:
            subprocess.Popen(
                ["waydroid", "session", "start"],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as e:
            return False, f"Android indítási hiba: {e}"

    saw_running = is_running()
    if saw_running and on_progress:
        on_progress("Android betöltése…")

    while time.monotonic() < deadline:
        if not saw_running:
            if is_running():
                saw_running = True
                if on_progress:
                    on_progress("Android betöltése…")
        if saw_running and is_boot_completed():
            _ensure_tuned_once()
            return True, "Android kész"
        time.sleep(1.0)

    if not saw_running:
        return False, f"Az Android nem indult el ({timeout} mp időkorlát)"
    return False, f"Az Android nem töltött be időben ({timeout} mp)"


def launch_app(pkg, timeout=DEFAULT_TIMEOUT, on_progress=None):
    """Elindítja az Androidot (ha áll), megvárja a betöltést, majd megnyitja az appot."""
    pkg = str(pkg or "").strip()
    if not pkg:
        return False, "Hiányzó Android csomagnév"
    was_running = is_running() and is_boot_completed()
    ok, msg = start_session_and_wait(timeout=timeout, on_progress=on_progress)
    if not ok:
        return False, msg

    if on_progress:
        on_progress("Alkalmazás megnyitása…")

    # Ha most ébredt fel az Android, az ActivityManager néha 1-2 mp-cel később fogad launch-ot
    attempts = 1 if was_running else 3
    last_err = ""
    for i in range(attempts):
        rc, out, err = _run(["waydroid", "app", "launch", pkg], 15)
        if rc == 0:
            return True, "Elindítva"
        last_err = (err or out).strip().splitlines()
        last_err = last_err[-1] if last_err else "ismeretlen hiba"
        if i + 1 < attempts:
            time.sleep(1.5)
    return False, f"Nem sikerült megnyitni ({pkg}): {last_err[:80]}"


def stop_session():
    rc, out, err = _run(["waydroid", "session", "stop"], 15)
    if rc == 0:
        return True, "Android leállítva"
    lines = (err or out).strip().splitlines()
    return False, (lines[-1] if lines else "Android leállítási hiba")


def _cli(argv):
    if len(argv) < 2:
        print("Használat: android.py status | start [timeout] | stop | launch <pkg> [timeout]", file=sys.stderr)
        return 64
    cmd = argv[1]
    if cmd == "status":
        st = status()
        print(st)
        return 0 if st == "running" else 1
    if cmd == "start":
        to = int(argv[2]) if len(argv) > 2 and argv[2].isdigit() else DEFAULT_TIMEOUT
        ok, msg = start_session_and_wait(timeout=to, on_progress=lambda m: print(m, flush=True))
        print(msg)
        return 0 if ok else 1
    if cmd == "stop":
        ok, msg = stop_session()
        print(msg)
        return 0 if ok else 1
    if cmd == "launch" and len(argv) >= 3:
        to = int(argv[3]) if len(argv) > 3 and argv[3].isdigit() else DEFAULT_TIMEOUT
        ok, msg = launch_app(argv[2], timeout=to, on_progress=lambda m: print(m, flush=True))
        print(msg)
        return 0 if ok else 1
    return 64


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
