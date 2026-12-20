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
import subprocess
import threading

import settings as pth_settings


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


def preload_chromium(chrome_cmd):
    """Elindítja a Chromiumot ablak nélkül a háttérben, ha még nem fut."""
    if not chrome_cmd or is_chromium_running():
        return False
    try:
        import chromium_pwa as pth_chromium_pwa
        pth_chromium_pwa.ensure_chromium_prefs()
    except Exception:  # noqa: BLE001
        pass
    cmd = ["nice", "-n", "10", *chrome_cmd, "--no-startup-window", "--keep-alive-for-test"]
    try:
        pth_settings.spawn_detached(cmd)
        return True
    except OSError:
        return False


def start_background_preload(chrome_cmd, sync_webapps_fn=None):
    """Háttérszálon előtölti a gyakori adatokat és elindítja a Chromiumot."""
    def work():
        warm_cache(sync_webapps_fn=sync_webapps_fn)
        preload_chromium(chrome_cmd)

    threading.Thread(target=work, daemon=True).start()
