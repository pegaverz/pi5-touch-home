#!/usr/bin/env python3
"""Pi5 Touch Home – futó alkalmazások felismerése a nyitott ablakok (wlrctl) alapján.

GTK nélkül is importálható, hogy unittesztek közvetlenül ellenőrizhessék.
"""
import fnmatch
import os
import subprocess

import settings as pth_settings


def parse_toplevels(output):
    """A `wlrctl toplevel list` kimenetét `(app_id, title)` párok listájává alakítja."""
    res = []
    for line in str(output or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if ":" in s:
            aid, title = s.split(":", 1)
            res.append((aid.strip(), title.strip()))
        else:
            res.append((s, ""))
    return res


def query_toplevels(wlrctl_bin=None, timeout=1.5):
    """Lekérdezi az összes nyitott toplevel ablakot `wlrctl`-lel."""
    bin_path = wlrctl_bin or os.environ.get("PTH_WLRCTL", "wlrctl")
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            [bin_path, "toplevel", "list"],
            capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 0:
        return []
    return parse_toplevels(r.stdout)


def demo_running_tokens():
    """PTH_TEST + PTH_DEMO_RUNNING esetén megadott futó-jelölők (kisbetűs halmaz)."""
    if not os.environ.get("PTH_TEST"):
        return set()
    raw = os.environ.get("PTH_DEMO_RUNNING") or ""
    return {tok.strip().lower() for tok in raw.split(",") if tok.strip()}


def _matches_desktop_app_id(win_aid, desktop_id):
    did = str(desktop_id or "").strip().removesuffix(".desktop").lower()
    wa = str(win_aid or "").strip().lower()
    if not did or not wa:
        return False
    if wa == did:
        return True
    if wa.endswith("." + did) or did.endswith("." + wa):
        return True
    # Egyes GTK/GNOME appoknál (pl. org.gnome.Console ↔ kgx) a futó app_id rövidebb név
    aliases = {
        "org.gnome.console": ("kgx", "org.gnome.console"),
        "org.gnome.nautilus": ("org.gnome.nautilus", "nautilus"),
        "org.gnome.texteditor": ("org.gnome.texteditor", "gnome-text-editor"),
        "org.gnome.calculator": ("org.gnome.calculator", "gnome-calculator"),
        "org.gnome.clocks": ("org.gnome.clocks", "gnome-clocks"),
        "org.gnome.papers": ("org.gnome.papers", "papers", "evince"),
        "org.gnome.loupe": ("org.gnome.loupe", "loupe", "eog"),
    }
    if did in aliases and wa in aliases[did]:
        return True
    return False


def _match_wildcard_webapp(la, match, url):
    if not match or la in ("chromium", "chromium-browser") or not fnmatch.fnmatchcase(la, match.lower()):
        return False
    # A sima YouTube csempe (*youtube*) ne nyelje el a YouTube Music PWA-t (music.youtube.com)
    if "music.youtube." in la and "music.youtube." not in (url or "").lower():
        return False
    return True


def is_tile_running(tile_cfg, cfg, toplevels, android_active_pkg=None, demo_tokens=None,
                    exact_only=False):
    """Igaz, ha a csempe / app éppen fut a megadott ablaklista (vagy demó-jelölő) alapján."""
    t = tile_cfg or {}
    if demo_tokens is None:
        demo_tokens = demo_running_tokens()
    if demo_tokens:
        keys = (
            str(t.get("id") or "").strip().lower(),
            str(t.get("name") or "").strip().lower(),
            str(t.get("package") or "").strip().lower(),
            str(t.get("desktop_id") or "").strip().lower(),
            str(t.get("desktop_id") or "").strip().removesuffix(".desktop").lower(),
        )
        if any(k and k in demo_tokens for k in keys):
            return True

    if not toplevels:
        return False

    ttype = t.get("type", "webapp")
    if ttype == "android":
        pkg = str(t.get("package") or "").strip()
        if not pkg:
            return False
        target_aid = f"waydroid.{pkg}".lower()
        for aid, _title in toplevels:
            la = aid.lower()
            if la == target_aid:
                return True
            if la == "waydroid" and android_active_pkg and android_active_pkg.lower() == pkg.lower():
                return True
        return False

    if ttype == "webapp":
        url = pth_settings.resolve_tile_url(t, cfg or {})
        app_id = pth_settings.webapp_app_id(url) if url else None
        did = str(t.get("desktop_id") or "").strip().removesuffix(".desktop").lower()
        crx_id = ""
        if did.startswith("chrome-"):
            core = did[len("chrome-"):].rsplit("-", 1)[0]
            if core and "_" not in core and "." not in core:
                crx_id = f"crx_{core}"
        match = pth_settings.tile_match(t, cfg or {})
        for aid, _title in toplevels:
            la = aid.lower()
            if app_id and la == app_id.lower():
                return True
            if did and la == did:
                return True
            if crx_id and la == crx_id:
                return True
            if not exact_only and _match_wildcard_webapp(la, match, url):
                return True
        return False

    if ttype == "browser":
        for aid, _title in toplevels:
            la = aid.lower()
            if la in ("chromium", "chromium-browser", "google-chrome"):
                return True
            if la.startswith("chromium") and not la.startswith("chrome-"):
                return True
        return False

    if ttype == "app":
        did = t.get("desktop_id")
        for aid, _title in toplevels:
            if _matches_desktop_app_id(aid, did):
                return True
        return False

    return False
