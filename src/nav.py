#!/usr/bin/env python3
"""Pi5 Touch Home – ablakfüggő navigáció (Android / Launcher / egyéb appok).

Az aktív ablakot a wlroots foreign-toplevel protokollon (wlrctl) keresztül
ellenőrzi. Ha Android-ablak (Waydroid / waydroid.*) van előtérben, a
root segéden (pi5-touch-home-root waydroid-back) keresztül küldi a
KEYCODE_BACK eseményt; más ablakoknál a korábbi működés marad (Launcher:
Escape, egyéb ablakok: Alt+Left).
"""
import os
import subprocess
import sys
import time

WLRCTL = os.environ.get("PTH_WLRCTL", "wlrctl")
WTYPE = os.environ.get("PTH_WTYPE", "wtype")
ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")


def is_android_app_id(app_id):
    """Igaz, ha az app_id Waydroid / Android ablakot jelöl."""
    aid = str(app_id or "").strip().lower()
    return aid == "waydroid" or aid.startswith("waydroid.")


def active_toplevel(wlrctl_bin=None):
    """Visszaadja az aktív toplevel (app_id, title) párját, vagy (None, '')."""
    try:
        r = subprocess.run(
            [wlrctl_bin or WLRCTL, "toplevel", "list", "state:active"],
            capture_output=True, text=True, timeout=2.0,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    if r.returncode != 0 or not r.stdout:
        return None, ""
    for line in r.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        if ":" in s:
            aid, title = s.split(":", 1)
            return aid.strip(), title.strip()
        return s, ""
    return None, ""


def _run_cmd(cmd, timeout=3.0):
    try:
        r = subprocess.run(cmd, timeout=timeout)
        return r.returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def go_back(from_keybind=False, wlrctl_bin=None, wtype_bin=None, root_helper=None):
    """Kontextusfüggő Vissza művelet az aktív ablak alapján."""
    app_id, _ = active_toplevel(wlrctl_bin=wlrctl_bin)
    if is_android_app_id(app_id):
        return _run_cmd(["sudo", "-n", root_helper or ROOT_HELPER, "waydroid-back"], timeout=4.0)

    if from_keybind:
        time.sleep(0.15)
    wt = wtype_bin or WTYPE
    if app_id is None:
        return _run_cmd([wt, "-k", "Escape"], timeout=2.0)
    return _run_cmd([wt, "-M", "alt", "-k", "Left", "-m", "alt"], timeout=2.0)


def main(argv):
    if len(argv) >= 2 and argv[1] == "back":
        from_kb = "--from-keybind" in argv[2:]
        return go_back(from_keybind=from_kb)
    print("Használat: nav.py back [--from-keybind]", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
