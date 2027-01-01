#!/usr/bin/env python3
"""Pi5 Touch Home – Android segédek a Beállítások › Android kategóriához (settings_android.py).

A régi Android oldal (v0.2) a v0.3 B körében megszűnt; itt csak a GTK-oldali segédek maradtak:
a Waydroid-appok ikonjai, a vágólap-eszközök felismerése és a kategóriasáv összefoglalója.
"""
import shutil

import android as pth_android  # noqa: E402


_HAS_WL_CLIPBOARD = False


def _has_wl_clipboard():
    # A PATH bejárása csak addig, amíg nincs meg (a megtalált eszköz nem tűnik el);
    # így az 5 mp-es frissítés nem stat-ol minden alkalommal.
    global _HAS_WL_CLIPBOARD
    if not _HAS_WL_CLIPBOARD:
        _HAS_WL_CLIPBOARD = bool(shutil.which("wl-copy") and shutil.which("wl-paste"))
    return _HAS_WL_CLIPBOARD


def menu_summary(app, cfg):
    """Egysoros összefoglaló a kategóriasávba: állapot, alvás, képsűrűség."""
    if not pth_android.is_installed():
        return "Nincs telepítve"
    st = getattr(app, "android", "?")
    st_txt = {
        "running": "Fut",
        "frozen": "Alszik",
        "stopped": "Áll",
        "unknown": "Nem válaszol",
    }.get(st, "Telepítve")
    sm = int((cfg.get("android") or {}).get("sleep_minutes", 10))
    sleep_txt = "alvás ki" if sm <= 0 else f"alvás {sm} p"
    return f"{st_txt}, {sleep_txt}, {pth_android.recommended_density()} dpi"
