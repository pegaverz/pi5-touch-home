#!/usr/bin/env python3
"""Pi5 Touch Home – Android (Waydroid) munkamenet- és alkalmazáskezelő.

Ha az Android még nem fut, elindítja a Waydroid munkamenetet, megvárja amíg
valóban betölt (Session RUNNING + sys.boot_completed == 1), és csak utána
nyitja meg a kért alkalmazást. Nem importál GTK-t, így CLI-ből is gyors.
"""
import configparser
import json
import os
import pwd
import re
import subprocess
import sys
import time

ANDROID_MARKER = "/var/lib/pi5-touch-home/android"
WAYDROID_TUNED_MARKER = "/var/lib/pi5-touch-home/waydroid-tuned"
ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
WAYDROID_CFG = "/var/lib/waydroid/waydroid.cfg"
WAYDROID_BASE_PROP = "/var/lib/waydroid/waydroid_base.prop"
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


def _user_home():
    su = os.environ.get("SUDO_USER")
    if su and su != "root":
        try:
            return pwd.getpwnam(su).pw_dir
        except KeyError:
            pass
    return os.path.expanduser("~")


def density_for_window(width, height):
    """Legnagyobb egész DPI (<= 180), amivel a rövidebb oldal >= 600 dp (tablet mód)."""
    shorter = min(int(width), int(height))
    if shorter <= 0:
        return 175
    return max(120, min(180, (shorter * 160) // 601))


def recommended_density(home_dir=None):
    """Kiszámolja az ajánlott Android DPI-t a kijelző és a dokk magasságából."""
    home = home_dir or _user_home()
    cfg_dir = os.path.join(home, ".config/pi5-touch-home")
    w, h = 1280, 720
    try:
        with open(os.path.join(cfg_dir, "display.json"), encoding="utf-8") as f:
            mode = str(json.load(f).get("mode") or "")
        if "x" in mode:
            mw, mh = (int(x) for x in mode.split("x", 1))
            if mw > 0 and mh > 0:
                w, h = mw, mh
    except (OSError, ValueError):
        pass

    dock_h = None
    try:
        with open(os.path.join(cfg_dir, "waybar/config.jsonc"), encoding="utf-8") as f:
            wb = json.load(f)
        if isinstance(wb.get("height"), int) and wb["height"] > 0:
            dock_h = wb["height"]
    except (OSError, ValueError):
        pass
    if dock_h is None:
        dock_h = max(1, round(88 * (w / 1920.0)))
    return density_for_window(w, max(1, h - dock_h))


def ensure_waydroid_props(cfg_path=WAYDROID_CFG, base_prop_path=WAYDROID_BASE_PROP, density=None):
    """Beállítja a qemu.hw.mainkeys=1 és ro.sf.lcd_density opciókat.

    Mind a waydroid.cfg [properties] szakaszába (upgrade-biztos), mind a
    waydroid_base.prop fájlba beírja, ha léteznek. Visszaadja, hogy változott-e fájl.
    """
    dpi = str(int(density) if density is not None else recommended_density())
    want = {"qemu.hw.mainkeys": "1", "ro.sf.lcd_density": dpi}
    changed = False

    if cfg_path and os.path.isfile(cfg_path):
        cp = configparser.ConfigParser()
        cp.optionxform = str
        cp.read(cfg_path, encoding="utf-8")
        if "properties" not in cp:
            cp["properties"] = {}
        cfg_changed = False
        for k, v in want.items():
            if cp["properties"].get(k) != v:
                cp["properties"][k] = v
                cfg_changed = True
        if cfg_changed:
            tmp = cfg_path + ".pth-tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                cp.write(f)
            os.replace(tmp, cfg_path)
            changed = True

    if base_prop_path and os.path.isfile(base_prop_path):
        with open(base_prop_path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        out = []
        seen = set()
        file_changed = False
        for ln in lines:
            s = ln.strip()
            matched = next((k for k in want if s.startswith(k + "=")), None)
            if matched:
                if matched not in seen:
                    target = f"{matched}={want[matched]}"
                    out.append(target)
                    if s != target:
                        file_changed = True
                    seen.add(matched)
                else:
                    file_changed = True
            else:
                out.append(ln)
        for k, v in want.items():
            if k not in seen:
                out.append(f"{k}={v}")
                file_changed = True
        if file_changed:
            tmp = base_prop_path + ".pth-tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(out) + "\n")
            os.replace(tmp, base_prop_path)
            changed = True
    return changed


def _focus_window(pkg):
    """Ha a Waydroid ablak már létezik (pl. minimalizálva), előrehozza."""
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return
    rc, out, _ = _run(["wlrctl", "toplevel", "list"], 2)
    if rc != 0 or not out:
        return
    ids = [ln.split(":", 1)[0].strip() for ln in out.splitlines() if ln.strip()]
    want_pkg = f"waydroid.{pkg}".lower()
    target = next((aid for aid in ids if aid.lower() == want_pkg), None)
    if target is None:
        target = next((aid for aid in ids if aid.lower() == "waydroid"), None)
    if target:
        _run(["wlrctl", "toplevel", "focus", target], 2)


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
            _focus_window(pkg)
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
        print("Használat: android.py status | start [timeout] | stop | launch <pkg> [timeout] | ensure-props", file=sys.stderr)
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
    if cmd == "ensure-props":
        print("changed" if ensure_waydroid_props() else "unchanged")
        return 0
    if cmd == "density-for" and len(argv) >= 4:
        try:
            print(density_for_window(int(argv[2]), int(argv[3])))
            return 0
        except ValueError:
            return 64
    return 64


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
