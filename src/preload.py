#!/usr/bin/env python3
"""Pi5 Touch Home – Háttér-előtöltés (Chromium + gyakran használt adatok).

A kezdőlap megjelenése után késleltetve fut le, így nem lassítja a bootot:
- a fő konfigurációs és gyorsítótár-fájlokat beolvassa az OS lapgyorsítótárába,
- frissíti a Chromium webapp .desktop fájlokat és előolvassa az ikonokat,
- alacsony prioritással (`nice -n 10`) ablak nélkül elindítja a Chromiumot
  (`--no-startup-window --keep-alive-for-test`), így a YouTube és Home Assistant
  első megnyitása is melegindítás lesz.
"""
import getpass
import os
import re
import signal
import subprocess
import threading
import time

import settings as pth_settings
import toplevels as pth_toplevels

KEEP_FLAG = "--keep-alive-for-test"
SCALE_FLAG = "--force-device-scale-factor="
CHROME_INIT = "~/.chromium-browser.init"


def _read_into_page_cache(paths):
    for p in paths:
        try:
            with open(os.path.expanduser(p), "rb") as f:
                while f.read(65536):
                    pass
        except OSError:
            pass


def warm_cache(sync_webapps_fn=None):
    """Gyakori fájlok és webapp-bejegyzések előolvasása háttérszálon."""
    _read_into_page_cache([
        "~/.config/pi5-touch-home/settings.json",
        "~/.config/pi5-touch-home/display.json",
        "~/.config/pi5-touch-home/state.json",
        "~/.cache/pi5-touch-home/boots.json",
        "/opt/pi5-touch-home/VERSION",
    ])
    if sync_webapps_fn is not None:
        try:
            sync_webapps_fn()
        except Exception:  # noqa: BLE001
            pass


def is_chromium_running():
    try:
        user = getpass.getuser()
    except (OSError, KeyError):
        user = ""
    for proc_name in ("chromium", "chrome"):
        cmd = ["pgrep", "-u", user, "-x", proc_name] if user else ["pgrep", "-x", proc_name]
        try:
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            if r.returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            pass
    return False


def scale_of(text):
    """Az utolsó méretarány-kapcsoló értéke egy parancssorban / beállításfájlban, vagy None."""
    m = re.findall(re.escape(SCALE_FLAG) + r"([0-9.]+)", text or "")
    return float(m[-1]) if m else None


def find_preloaded(proc_dir="/proc"):
    """Az általunk előtöltött Chromium fő folyamata: (pid, parancssor) vagy None."""
    try:
        pids = [p for p in os.listdir(proc_dir) if p.isdigit()]
    except OSError:
        return None
    for pid in pids:
        try:
            if os.stat(os.path.join(proc_dir, pid)).st_uid != os.getuid():
                continue
            with open(os.path.join(proc_dir, pid, "cmdline"), "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if KEEP_FLAG in cmd and "chrom" in cmd.split(" ", 1)[0] and "--type=" not in cmd:
            return int(pid), cmd
    return None


def _has_chromium_window():
    return any(str(w.get("app_id") or "").lower().startswith(("chromium", "chrome-"))
               for w in pth_toplevels.list_windows())


def drop_outdated_preload(sleep_fn=time.sleep):
    """Felbontás- vagy méretváltás után a régi méretarányú háttér-Chromium leállítása.

    Nyitott ablakot nem zár be: megvárja, amíg a gazda bezárja az utolsót (háttérszálon fut).
    """
    found = find_preloaded()
    if found is None:
        return False
    pid, cmd = found
    try:
        with open(os.path.expanduser(CHROME_INIT), encoding="utf-8") as f:
            want = scale_of(f.read())
    except OSError:
        return False
    if want is None or scale_of(cmd) == want:
        return False
    while _has_chromium_window():
        sleep_fn(1.0)
    now = find_preloaded()
    if now is None or now[0] != pid:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    for _ in range(50):
        if find_preloaded() is None:
            break
        sleep_fn(0.1)
    return True


def preload_chromium(chrome_cmd):
    """Elindítja a Chromiumot ablak nélkül a háttérben, ha még nem fut."""
    if not chrome_cmd:
        return False
    drop_outdated_preload()
    if is_chromium_running():
        return False
    try:
        import chromium_pwa as pth_chromium_pwa
        pth_chromium_pwa.ensure_chromium_prefs()
        pth_chromium_pwa.ensure_background_mode()
    except Exception:  # noqa: BLE001
        pass
    cmd = ["nice", "-n", "10", *chrome_cmd, "--no-startup-window", KEEP_FLAG]
    try:
        pth_settings.spawn_app(cmd)
        return True
    except OSError:
        return False


def start_background_preload(chrome_cmd, sync_webapps_fn=None):
    """Háttérszálon előtölti a gyakori adatokat és elindítja a Chromiumot."""
    def work():
        warm_cache(sync_webapps_fn=sync_webapps_fn)
        preload_chromium(chrome_cmd)

    threading.Thread(target=work, daemon=True).start()
