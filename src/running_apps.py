#!/usr/bin/env python3
"""Pi5 Touch Home – futó alkalmazások felismerése a nyitott ablakok (wlrctl) alapján.

GTK nélkül is importálható, hogy unittesztek közvetlenül ellenőrizhessék.
"""
import fnmatch
import os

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


# Mennyire biztos, hogy az ablak a csempéé: (fajta, a leírt betűk száma); a nagyobb nyer
EXACT, SAME_APP, PATTERN = 3, 2, 1


def _host_of(app_id):
    """A `chrome-<gép>_<útvonal>_-Profil` ablak webcímének gépe, vagy üres."""
    return app_id[len("chrome-"):].split("_", 1)[0].removeprefix("www.") if app_id.startswith("chrome-") else ""


def _letters(pattern):
    return len(pattern.replace("*", "").replace("?", ""))


def tile_rank(tile, cfg, app_id, android_active_pkg=None, loose=False):
    """Mennyire illik az `app_id` ablak a csempére, vagy None, ha nem az övé. Ha egy azonosító benne van egy másikéban, a
    pontosabb egyezés a nagyobb. `loose`: Linux-appnál a névminta is elég (a mozgás céljához)."""
    t, la = tile or {}, str(app_id or "").strip().lower()
    ttype = t.get("type", "webapp")
    if not la:
        return None
    if ttype == "android":
        pkg = str(t.get("package") or "").strip().lower()
        own = la == f"waydroid.{pkg}" or la == "waydroid" and str(android_active_pkg or "").lower() == pkg
        return (EXACT, len(pkg)) if pkg and own else None

    if ttype == "webapp":
        url = pth_settings.resolve_tile_url(t, cfg or {})
        did = str(t.get("desktop_id") or "").strip().removesuffix(".desktop").lower()
        names = {str((pth_settings.webapp_app_id(url) if url else None) or "").lower(), did}
        if did.startswith("chrome-"):
            core = did[len("chrome-"):].rsplit("-", 1)[0]
            if core and "_" not in core and "." not in core:
                names.add(f"crx_{core}")
        if la in names:
            return EXACT, len(la)
        match = str(pth_settings.tile_match(t, cfg or {}) or "").lower()
        if not _match_wildcard_webapp(la, match, url):
            return None
        host = _letters(match)
        if t.get("match") and t.get("id") != "home_assistant":
            return PATTERN, host
        # A címből lett minta: a gépnév egésze számít, egy másik cím részeként nem
        return (SAME_APP, host) if _host_of(la) == match.strip("*").removeprefix("www.") else None

    if ttype == "browser":
        if la in ("chromium", "chromium-browser", "google-chrome"):
            return EXACT, len(la)
        return (PATTERN, len("chromium")) if la.startswith("chromium") else None

    if ttype == "app":
        did = str(t.get("desktop_id") or "").strip().removesuffix(".desktop").lower()
        if la == did:
            return EXACT, len(la)
        if _matches_desktop_app_id(la, did):
            return SAME_APP, min(len(la), len(did))
        match = str(pth_settings.tile_match(t, cfg or {}) or "").lower()
        if loose and match and fnmatch.fnmatchcase(la, match):
            return PATTERN, _letters(match)
    return None


def filter_android_toplevels(toplevels, open_packages=None, include_background=True):
    """Kiszűri a már bezárt Android-appok hátramaradt Wayland-felületeit az egységes `open_packages` alapján.

    Ha `open_packages` None, nem szűr (régi hívók / tesztek kompatibilitása).
    Ha gyűjtemény (akár üres), csak a benne lévő Android-csomagok maradnak futónak; ha van élő
    Waydroid-felület és `include_background` igaz, a háttérben futó nyitott csomagok is bekerülnek.
    """
    if open_packages is None:
        return list(toplevels or ())
    open_set = {str(p or "").strip().lower() for p in open_packages if str(p or "").strip()}
    out = []
    seen_android = set()
    has_android_surface = False
    for aid, title in toplevels or ():
        la = str(aid or "").strip().lower()
        if la == "waydroid":
            has_android_surface = True
            if open_set:
                out.append((aid, title))
        elif la.startswith("waydroid."):
            has_android_surface = True
            pkg = la.split(".", 1)[1].strip()
            if pkg in open_set:
                seen_android.add(pkg)
                out.append((aid, title))
        else:
            out.append((aid, title))
    if include_background and has_android_surface:
        for p in open_packages:
            ps = str(p or "").strip()
            pl = ps.lower()
            if pl and pl not in seen_android:
                seen_android.add(pl)
                out.append((f"waydroid.{ps}", ps))
    return out


def best_ranks(tiles, cfg, toplevels, android_active_pkg=None):
    """Ablakonként a csempék legpontosabb egyezése (`is_tile_running`, `best`)."""
    out = {}
    for aid in {aid for aid, _title in toplevels or ()}:
        got = [r for r in (tile_rank(t, cfg, aid, android_active_pkg) for t in tiles) if r is not None]
        if got:
            out[aid] = max(got)
    return out


def is_tile_running(tile_cfg, cfg, toplevels, android_active_pkg=None, demo_tokens=None, best=None):
    """Igaz, ha a csempe / app éppen fut a megadott ablaklista (vagy demó-jelölő) alapján. `best`: a többi csempével együtt
    (`best_ranks`): az ablak csak azé, amelyikre a legpontosabban illik."""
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
    for aid, _title in toplevels or ():
        rank = tile_rank(t, cfg, aid, android_active_pkg)
        if rank is not None and (best is None or rank >= best.get(aid, rank)):
            return True
    return False
