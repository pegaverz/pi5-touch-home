#!/usr/bin/env python3
"""Pi5 Touch Home – egységes app-ikon feloldás, 96 px élességkapu és adaptív kompozitor.

Prioritási sorrend dokk- és választó-ikonokhoz:
  1. Kézi felülbírálás a csempén (`tile["icon"]`):
       - `builtin:<kulcs>`: beépített egységes vektorikon színes márkakeretben
       - `picture:<relatív>`: felhasználó saját képe a ~/Könyvtár/Képek alól
  2. Beépített gyakori appok párosítása URL / app-id alapján
     (Naptár, Térkép, YouTube Music, Jegyzettömb, Rádió, Időjárás, Hírek, Böngésző) –
     elsőbbséget kapnak a webes faviconokkal szemben (pl. közös Google „G” elkerülése).
  3. Valódi külső forrás (`min >= 96 px` vagy vektoros SVG):
       - Linux `.desktop` (`Gio.DesktopAppInfo` legnagyobb témaikon vagy SVG)
       - Android (`waydroid.<pkg>.desktop` vagy helyi Waydroid PNG)
       - Weboldal (Chromium helyi PNG -> gyorsítótár -> HTML/Web Manifest letöltés)
     Minden külső ikon átesik az adaptív kompozitoron:
       - Kitöltő négyzet: szélétől széléig kitölti a keretet.
       - Kerek / átlátszó szélű logó: látható tartalmi keretre vágva (`visible_content_bbox`),
         ~65%-os méretben pontosan vízszintesen és függőlegesen középre téve, a logó fő
         színéből képzett lágy (vagy világos logónál mély) háttéren – soha nem fehér matrica.
  4. Tartalék: ha nincs legalább 96 px-es forrás (vagy offline/nincs kép), a saját
     beépített semleges SVG (`webapp_fallback` / `android`) jelenik meg.
"""
from collections import OrderedDict, deque
import hashlib
from html.parser import HTMLParser
import io
import ipaddress
import json
import math
import os
import re
import socket
import tempfile
import threading
import time
import urllib.parse
import zlib

import design
import settings
import wallpaper as pth_wallpaper

MIN_RASTER_PX = 96
MIN_ANDROID_RASTER_PX = 48
_COMPOSITOR_VER = 8
LIGHT_NEUTRAL_CARD = (224, 231, 238)
DARK_NEUTRAL_CARD = (36, 49, 66)
_MAX_HTML = 131072
_MAX_ICON_BYTES = 2 * 1024 * 1024
_LOCAL_FAIL_TTL = 300
RENDERED_MAX = 300            # ennyi elkészült ikon útvonala marad a memóriában,
RENDERED_FILES_MAX = 600      # és ennyi képe a lemezen; mindkettőből a legrégebben használt esik ki
_RENDERED_MEM = OrderedDict()
_RENDERED_LOCK = threading.Lock()
_NET_STATE = threading.local()

BUILTIN_APPS = (
    {"key": "calendar", "label": "Google Naptár", "svg": "app_calendar",
     "bg": "#1967d2", "fg": "#ffffff", "css": "is-app-calendar"},
    {"key": "maps", "label": "Google Térkép", "svg": "app_maps",
     "bg": "#1e8e3e", "fg": "#ffffff", "css": "is-app-maps"},
    {"key": "yt_music", "label": "YouTube Music", "svg": "app_music",
     "bg": "#d91e36", "fg": "#ffffff", "css": "is-app-yt_music"},
    {"key": "notes", "label": "Jegyzettömb", "svg": "app_notes",
     "bg": "#d97706", "fg": "#ffffff", "css": "is-app-notes"},
    {"key": "radio", "label": "Rádió", "svg": "app_radio",
     "bg": "#6d28d9", "fg": "#ffffff", "css": "is-app-radio"},
    {"key": "weather", "label": "Időjárás", "svg": "app_weather",
     "bg": "#0284c7", "fg": "#ffffff", "css": "is-app-weather"},
    {"key": "news", "label": "Hírek", "svg": "app_news",
     "bg": "#0f766e", "fg": "#ffffff", "css": "is-app-news"},
    {"key": "browser", "label": "Böngésző", "svg": "app_browser",
     "bg": "#1a73e8", "fg": "#ffffff", "css": "is-app-browser"},
    {"key": "fallback", "label": "Semleges webikon", "svg": "webapp_fallback",
     "bg": None, "fg": None, "css": "is-neutral"},
)
BUILTIN_MAP = {item["key"]: item for item in BUILTIN_APPS}


def cache_dir(root=None):
    if root:
        return root
    base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    return os.path.join(base, "pi5-touch-home", "app-icons")


def _url_key(url):
    return hashlib.sha256(str(url or "").strip().encode("utf-8")).hexdigest()[:16]


def raster_size(path):
    """Visszaadja a raszterkép (szélesség, magasság) méretét, vagy None-t (pl. SVG/hiba)."""
    if not path or str(path).lower().endswith(".svg") or not os.path.isfile(path):
        return None
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:
        return None


def is_sharp_raster(path, min_px=MIN_RASTER_PX):
    sz = raster_size(path)
    return sz is not None and min(sz[0], sz[1]) >= min_px


is_local_host = settings.is_local_host
is_local_url = settings.is_local_url


def match_builtin_icon(tile, url=""):
    """Beépített app-ikon kulcsának feloldása manuális beállítás vagy URL/app-id alapján.
    Kézi `picture:...` esetén None, `builtin:<kulcs>` esetén a kulcs."""
    t = tile or {}
    manual = settings.clean_tile_icon(t.get("icon"))
    if manual.startswith("builtin:"):
        k = manual[8:]
        if k in BUILTIN_MAP:
            return k
    if manual.startswith("picture:"):
        return None

    ttype = t.get("type", "webapp")
    if ttype == "android":
        return None
    if ttype == "browser":
        return "browser"

    eff_url = (url or t.get("url") or "").strip().lower()
    parsed = urllib.parse.urlparse(eff_url if "://" in eff_url else f"https://{eff_url}" if eff_url else "")
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = (parsed.path or "").lower()
    did = str(t.get("desktop_id") or "").lower()
    tid = str(t.get("id") or "").lower()
    sub = str(t.get("subtitle") or "").lower()

    if ("calendar.google." in host or (host.endswith("google.com") and "/calendar" in path)
            or "calendar" in did or tid in ("calendar", "naptar")):
        return "calendar"
    if ("maps.google." in host or "maps.app.goo.gl" in host
            or (host.endswith("google.com") and "/maps" in path)
            or "openstreetmap." in host or "waze.com" in host or tid in ("maps", "terkep")):
        return "maps"
    if ("music.youtube.com" in host or "open.spotify.com" in host or "spotify.com" in host
            or "tidal.com" in host or "deezer.com" in host or "ytmusic" in tid):
        return "yt_music"
    if ("keep.google." in host or "notion.so" in host or "evernote.com" in host
            or "notes" in tid or "jegyzet" in tid or "notes" in did):
        return "notes"
    if ("radio.garden" in host or "tunein.com" in host or host.startswith("radio.")
            or "radio" in host or "radio" in sub or "radio" in tid):
        return "radio"
    if ("idokep.hu" in host or "met.hu" in host or "koponyeg.hu" in host
            or "accuweather.com" in host or "weather.com" in host or "yr.no" in host
            or "weather" in tid or "idojaras" in tid):
        return "weather"
    if ("telex.hu" in host or "444.hu" in host or "hvg.hu" in host or "24.hu" in host
            or "index.hu" in host or "news.google." in host or "bbc." in host
            or "news" in tid or "hirek" in tid):
        return "news"
    if ttype != "webapp" and not did.startswith("chrome-") and any(
            b in did for b in ("chromium", "chrome", "firefox", "brave", "epiphany")):
        return "browser"
    return None


def resolve_custom_picture(spec, pic_root=None):
    """Biztonságos útvonal ~/Könyvtár/Képek alatti egyedi csempeikonhoz, vagy None."""
    cleaned = settings.clean_tile_icon(spec)
    if not cleaned.startswith("picture:"):
        return None
    rel = cleaned[len("picture:"):]
    root = os.path.realpath(pth_wallpaper.pictures_dir(pic_root))
    cand = os.path.realpath(os.path.join(root, rel))
    if cand.startswith(root + os.sep) and os.path.isfile(cand):
        return cand
    return None


def tile_icon_label(tile):
    """Emberileg olvasható ikonnev a Beállítások › Kezdőlap csempeszerkesztőjéhez."""
    spec = settings.clean_tile_icon((tile or {}).get("icon"))
    if spec.startswith("builtin:"):
        meta = BUILTIN_MAP.get(spec[8:])
        if meta:
            return meta["label"]
    if spec.startswith("picture:"):
        name = os.path.basename(spec[8:])
        return name[:28] if name else "Saját kép"
    return "Alapértelmezett"


def is_youtube_main_url(url):
    u = str(url or "").strip().lower()
    host = (urllib.parse.urlparse(u if "://" in u else f"https://{u}").hostname or "").lower()
    host = host.removeprefix("www.").removeprefix("m.")
    return host in ("youtube.com", "youtu.be")


def cached_icon_path(url, cache_root=None, min_px=MIN_RASTER_PX):
    cdir = cache_dir(cache_root)
    stem = _url_key(url)
    for ext in (".svg", ".png"):
        cand = os.path.join(cdir, stem + ext)
        if not os.path.isfile(cand):
            continue
        if ext == ".png" and not is_sharp_raster(cand, min_px=min_px):
            continue
        return cand
    return None


def find_local_webapp_icon(url, extra_icon_dirs=(), min_px=MIN_RASTER_PX, desktop_id="", icon_path=""):
    """Megkeresi a Chromium vagy tiles-sync legalább min_px-es helyi PNG/SVG ikonját."""
    hicolor = os.path.expanduser("~/.local/share/icons/hicolor")
    opt_icons = "/opt/pi5-touch-home/icons"

    if icon_path and os.path.isfile(icon_path):
        if icon_path.lower().endswith(".svg") or is_sharp_raster(icon_path, min_px=min_px):
            return icon_path

    did = str(desktop_id or "").strip()
    if did.startswith("chrome-"):
        stem = did.removesuffix(".desktop")
        for sz in ("512x512", "256x256", "128x128", "96x96"):
            cand = os.path.join(hicolor, sz, "apps", f"{stem}.png")
            if is_sharp_raster(cand, min_px=min_px):
                return cand
        for d in (opt_icons, *extra_icon_dirs):
            cand = os.path.join(d, f"{stem}.png")
            if is_sharp_raster(cand, min_px=min_px):
                return cand

    if not url:
        return None
    app_id = settings.webapp_app_id(url)
    host = (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")

    if app_id:
        for sz in ("512x512", "256x256", "128x128", "96x96"):
            cand = os.path.join(hicolor, sz, "apps", f"{app_id}.png")
            if is_sharp_raster(cand, min_px=min_px):
                return cand
        for d in (opt_icons, *extra_icon_dirs):
            cand = os.path.join(d, f"{app_id}.png")
            if is_sharp_raster(cand, min_px=min_px):
                return cand

    if host:
        for sz in ("512x512", "256x256", "128x128", "96x96"):
            d = os.path.join(hicolor, sz, "apps")
            try:
                for fn in sorted(os.listdir(d)):
                    if fn.startswith("chrome-") and host in fn.lower() and fn.endswith(".png"):
                        p = os.path.join(d, fn)
                        if is_sharp_raster(p, min_px=min_px):
                            return p
            except OSError:
                pass
    return None


def _parse_sizes(sizes_str):
    best = 0
    for tok in str(sizes_str or "").lower().split():
        if tok == "any":
            best = max(best, 512)
        else:
            m = re.match(r"^(\d+)x(\d+)$", tok)
            if m:
                best = max(best, min(int(m.group(1)), int(m.group(2))))
    return best


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "link":
            return
        d = {k.lower(): (v or "") for k, v in attrs if k}
        href = d.get("href", "").strip()
        if not href:
            return
        rels = {r.strip().lower() for r in d.get("rel", "").split()}
        self.links.append((rels, href, d.get("sizes", ""), d.get("type", "")))


def parse_html_icons(html_text, base_url):
    """Visszaad: ([rangsorolt ikon-URL-ek], manifest_url_vagy_None)."""
    p = _LinkParser()
    try:
        p.feed(html_text or "")
    except Exception:
        pass
    scored = []
    manifest_url = None
    for rels, href, sizes, itype in p.links:
        full = urllib.parse.urljoin(base_url, href)
        if not settings.safe_url(full):
            continue
        if "manifest" in rels and manifest_url is None:
            manifest_url = full
            continue
        if "mask-icon" in rels:
            continue
        is_apple = "apple-touch-icon" in rels or "apple-touch-icon-precomposed" in rels
        is_icon = "icon" in rels
        if not (is_apple or is_icon):
            continue
        px = _parse_sizes(sizes)
        is_svg = "svg" in itype.lower() or full.lower().endswith(".svg")
        if px and px < MIN_RASTER_PX and not is_svg:
            continue
        if not px:
            px = 180 if is_apple else (512 if is_svg else 32)
        score = px + (1000 if is_apple else (500 if px >= 128 else 0))
        if is_svg:
            score += 200
        elif not full.lower().endswith(".ico"):
            score += 100
        scored.append((score, full))
    scored.sort(key=lambda x: x[0], reverse=True)
    seen = set()
    urls = []
    for _sc, u in scored:
        if u not in seen:
            seen.add(u)
            urls.append(u)
    return urls, manifest_url


def parse_manifest_icons(manifest_obj, manifest_url):
    """Web App Manifest `icons` listájából a legnagyobb (>= 96 px vagy SVG) URL-ek."""
    if not isinstance(manifest_obj, dict):
        return []
    icons = manifest_obj.get("icons")
    if not isinstance(icons, list):
        return []
    scored = []
    for item in icons:
        if not isinstance(item, dict):
            continue
        purpose = str(item.get("purpose") or "").lower()
        if "monochrome" in purpose:
            continue
        src = str(item.get("src") or "").strip()
        if not src:
            continue
        full = urllib.parse.urljoin(manifest_url, src)
        if not settings.safe_url(full):
            continue
        px = _parse_sizes(item.get("sizes", "")) or 128
        is_svg = "svg" in str(item.get("type") or "").lower() or full.lower().endswith(".svg")
        if px < MIN_RASTER_PX and not is_svg:
            continue
        score = px + (200 if "any" in purpose or "maskable" not in purpose else 0)
        scored.append((score, full))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [u for _s, u in scored]


def _atomic_write(data, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=".ic-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _save_icon_bytes(data, ctype, dest_base):
    if not data or len(data) > _MAX_ICON_BYTES:
        return None
    head = data[:512].lstrip().lower()
    if b"<html" in head or b"<!doctype html" in head:
        return None
    if ("svg" in (ctype or "").lower() and b"<svg" in head) or head.startswith(b"<svg") or (
            head.startswith(b"<?xml") and b"<svg" in data[:1024].lower()):
        dest = dest_base + ".svg"
        _atomic_write(data, dest)
        return dest
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            ico = getattr(im, "ico", None)
            if ico is not None and hasattr(ico, "sizes"):
                sizes = sorted(ico.sizes(), key=lambda s: s[0] * s[1], reverse=True)
                if sizes:
                    im = ico.getimage(sizes[0])
            im = im.convert("RGBA")
            w, h = im.size
            if min(w, h) < MIN_RASTER_PX:
                return None
            if max(w, h) > 256:
                im.thumbnail((256, 256), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            dest = dest_base + ".png"
            _atomic_write(buf.getvalue(), dest)
            return dest
    except Exception:
        return None


_MAX_REDIRECTS = 5
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def _is_public_ip(ip):
    """Igaz, ha az IP-cím nyilvánosan irányítható (nem loopback, privát, link-local, CGNAT stb.)."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast
            or ip.is_unspecified or ip.is_reserved or not ip.is_global):
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return False
    return True


def _url_allowed(url, allow_local=True):
    """SSRF-védelem: nyilvános webapp ikon-letöltésnél (allow_local=False) tiltja a
    helyi/belső neveket és minden nem-nyilvános IP-re oldódó címet."""
    if not settings.safe_url(url):
        return False
    if allow_local:
        return True
    if is_local_url(url):
        return False
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").strip().rstrip(".")
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
        return _is_public_ip(ip)
    except ValueError:
        pass
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return False
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        except ValueError:
            return False
        if not _is_public_ip(ip):
            return False
    return True


def _http_get(url, timeout=5, max_bytes=_MAX_ICON_BYTES, allow_truncate=False, allow_local=True, https_only=False):
    import urllib.error
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            _ = newurl
            return None

    _NET_STATE.last_err = False
    opener = urllib.request.build_opener(_NoRedirect())
    cur_url = url
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux aarch64) Pi5TouchHome/0.3",
        "Accept": "text/html,application/manifest+json,application/json,image/*,*/*;q=0.8",
    }
    for _ in range(_MAX_REDIRECTS + 1):
        if not _url_allowed(cur_url, allow_local=allow_local) or (https_only and not cur_url.lower().startswith("https:")):
            return None, "", cur_url
        req = urllib.request.Request(cur_url, headers=headers)  # noqa: S310  # _url_allowed() ellenőrzi a http/https sémát és IP-t
        try:
            with opener.open(req, timeout=timeout) as resp:
                ctype = resp.headers.get("Content-Type", "") or ""
                final_url = resp.geturl() or cur_url
                data = resp.read(max_bytes if allow_truncate else (max_bytes + 1))
                if not allow_truncate and len(data) > max_bytes:
                    return None, ctype, final_url
                return data, ctype, final_url
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
            e.close()
            if not loc:
                return None, "", cur_url
            cur_url = urllib.parse.urljoin(cur_url, loc.strip())
        except (OSError, urllib.error.URLError, ValueError):
            _NET_STATE.last_err = True
            return None, "", cur_url
    return None, "", cur_url


def fetch_https(url, max_bytes, timeout=4):
    """Egy https cím tartalma, vagy None. Az átirányítások célja is ellenőrzött: nyilvános címről nem vezethet a helyi
    hálózatra."""
    if urllib.parse.urlsplit(url).scheme != "https":
        return None
    return _http_get(url, timeout=timeout, max_bytes=max_bytes, allow_local=is_local_url(url), https_only=True)[0]


def _fail_marker_path(url, cache_root=None):
    return os.path.join(cache_dir(cache_root), _url_key(url) + ".fail")


def _local_fail_fresh(url, cache_root=None, ttl=_LOCAL_FAIL_TTL):
    p = _fail_marker_path(url, cache_root)
    try:
        st = os.stat(p)
        return (time.time() - st.st_mtime) < ttl
    except OSError:
        return False


def _mark_local_fail(url, cache_root=None):
    p = _fail_marker_path(url, cache_root)
    try:
        _atomic_write(b"1", p)
    except OSError:
        pass


def _clear_local_fail(url, cache_root=None):
    p = _fail_marker_path(url, cache_root)
    try:
        os.unlink(p)
    except OSError:
        pass


def fetch_and_cache_webapp_icon(url, cache_root=None, timeout=5):
    """Letölti és elmenti egy webes app legalább 96 px-es valódi ikonját (háttérszálon).

    Helyi címekre (.local, privát IP, localhost) közvetlenül a szerverről próbálkozik
    (HTML, manifest.json, apple-touch-icon, Home Assistant /static/icons/…), soha nem
    a Google favicon-szolgáltatáson át, rövidebb időkorláttal és hiba-gyorsítótárral.
    """
    if not settings.safe_url(url):
        return None
    existing = cached_icon_path(url, cache_root=cache_root)
    if existing:
        return existing

    local = is_local_url(url)
    if local and _local_fail_fresh(url, cache_root=cache_root):
        return None

    eff_timeout = min(float(timeout), 2.0) if local else timeout
    parsed = urllib.parse.urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    host = (parsed.hostname or "").lower()
    candidates = []
    manifest_urls = []

    _NET_STATE.last_err = False
    html_bytes, ctype, final_url = _http_get(
        url, timeout=eff_timeout, max_bytes=_MAX_HTML, allow_truncate=True, allow_local=local)
    if local and not html_bytes and getattr(_NET_STATE, "last_err", False):
        _mark_local_fail(url, cache_root=cache_root)
        return None

    if html_bytes and ("html" in ctype.lower() or b"<link" in html_bytes[:8192].lower()):
        html_txt = html_bytes.decode("utf-8", errors="ignore")
        html_icons, manifest_url = parse_html_icons(html_txt, final_url or url)
        if manifest_url and (local or not is_local_url(manifest_url)):
            manifest_urls.append(manifest_url)
        candidates.extend(u for u in html_icons if local or not is_local_url(u))

    if local:
        for mrel in ("/manifest.json", "/manifest.webmanifest"):
            mcand = origin + mrel
            if settings.safe_url(mcand) and mcand not in manifest_urls:
                manifest_urls.append(mcand)

    for m_url in manifest_urls[:2]:
        m_bytes, _mc, m_final = _http_get(
            m_url, timeout=eff_timeout, max_bytes=_MAX_HTML, allow_truncate=True, allow_local=local)
        if m_bytes:
            try:
                m_obj = json.loads(m_bytes.decode("utf-8", errors="ignore"))
                for u in parse_manifest_icons(m_obj, m_final or m_url):
                    if (local or not is_local_url(u)) and u not in candidates:
                        candidates.append(u)
            except ValueError:
                pass
        if manifest_urls and m_url == manifest_urls[0] and candidates:
            break

    direct_rels = (
        (
            "/static/icons/favicon-192x192.png",
            "/static/icons/favicon-512x512.png",
            "/static/icons/apple-touch-icon.png",
            "/apple-touch-icon.png",
            "/apple-touch-icon-precomposed.png",
            "/favicon-192x192.png",
            "/favicon.svg",
            "/icon-192.png",
            "/icon-512.png",
            "/icon.svg",
        )
        if local
        else ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png")
    )
    for rel in direct_rels:
        cand = origin + rel
        if settings.safe_url(cand) and cand not in candidates:
            candidates.append(cand)
    if host and not local:
        g = f"https://www.google.com/s2/favicons?domain={urllib.parse.quote(host)}&sz=128"
        if g not in candidates:
            candidates.append(g)

    dest_base = os.path.join(cache_dir(cache_root), _url_key(url))
    for cand in candidates[:12]:
        if not local and is_local_url(cand):
            continue
        _NET_STATE.last_err = False
        data, ict, _u = _http_get(
            cand, timeout=eff_timeout, max_bytes=_MAX_ICON_BYTES, allow_local=local)
        if not data:
            if local and getattr(_NET_STATE, "last_err", False):
                _mark_local_fail(url, cache_root=cache_root)
                return None
            continue
        saved = _save_icon_bytes(data, ict, dest_base)
        if saved:
            if local:
                _clear_local_fail(url, cache_root=cache_root)
            return saved
    if local:
        _mark_local_fail(url, cache_root=cache_root)
    return None


# ---------------------------------------------------------------- adaptív kompozitor
def webapp_fallback_idx(name="", url=""):
    """Webapp névből/URL-ből determinisztikus paletta-index (0..len-1) a harmonizáló háttérhez."""
    key = (name or url or "").strip().lower()
    if not key:
        return 0
    return zlib.crc32(key.encode("utf-8")) % len(design.WEBAPP_FALLBACK_COLORS)


def webapp_fallback_hex(name="", url=""):
    return design.WEBAPP_FALLBACK_COLORS[webapp_fallback_idx(name, url)]


def visible_content_bbox(im, alpha_thresh=32):
    """A kép ténylegesen látható pixeleinek határoló téglalapja (alpha > alpha_thresh)."""
    rgba = im.convert("RGBA")
    mask = rgba.getchannel("A").point(lambda a: 255 if a > alpha_thresh else 0)
    return mask.getbbox()


def _trim_faint_edges(cropped, min_edge_opacity=48):
    """Levágja az ikon szélén maradt halvány 1–3 px árnyékcsíkokat (pl. SVG árnyéksáv)."""
    cw, ch = cropped.size
    if cw < 16 or ch < 16:
        return cropped
    px = cropped.load()
    y0, y1 = 0, ch
    while y1 - y0 > 12:
        row_a = sorted(px[x, y1 - 1][3] for x in range(cw))
        if row_a[len(row_a) * 3 // 4] < min_edge_opacity:
            y1 -= 1
        else:
            break
    while y1 - y0 > 12:
        row_a = sorted(px[x, y0][3] for x in range(cw))
        if row_a[len(row_a) * 3 // 4] < min_edge_opacity:
            y0 += 1
        else:
            break
    x0, x1 = 0, cw
    while x1 - x0 > 12:
        col_a = sorted(px[x1 - 1, y][3] for y in range(y0, y1))
        if col_a[len(col_a) * 3 // 4] < min_edge_opacity:
            x1 -= 1
        else:
            break
    while x1 - x0 > 12:
        col_a = sorted(px[x0, y][3] for y in range(y0, y1))
        if col_a[len(col_a) * 3 // 4] < min_edge_opacity:
            x0 += 1
        else:
            break
    if (x0, y0, x1, y1) != (0, 0, cw, ch):
        return cropped.crop((x0, y0, x1, y1))
    return cropped


def _is_white_mat_px(rgba_px):
    r, g, b, a = rgba_px
    return a >= 230 and min(r, g, b) >= 236 and (max(r, g, b) - min(r, g, b)) <= 24


def _strip_white_mat(rgba):
    """Ha a kép négy sarka átlátszatlan fehér keret egy színes középpont körül,
    eltávolítja a szélhez kapcsolódó fehér hátteret (hogy ne fehér matrica legyen)."""
    w, h = rgba.size
    if w < 16 or h < 16:
        return rgba
    px = rgba.load()
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    if not all(_is_white_mat_px(px[cx, cy]) for cx, cy in corners):
        return rgba
    # Van-e belül nem-fehér tartalom?
    x0, y0, x1, y1 = int(w * 0.2), int(h * 0.2), int(w * 0.8), int(h * 0.8)
    has_dark = False
    for yy in range(y0, y1, max(1, (y1 - y0) // 16)):
        for xx in range(x0, x1, max(1, (x1 - x0) // 16)):
            if not _is_white_mat_px(px[xx, yy]) and px[xx, yy][3] > 30:
                has_dark = True
                break
        if has_dark:
            break
    if not has_dark:
        return rgba

    out = rgba.copy()
    opx = out.load()
    seen = bytearray(w * h)
    q = deque()
    for xx in range(w):
        for yy in (0, h - 1):
            if _is_white_mat_px(opx[xx, yy]):
                seen[yy * w + xx] = 1
                q.append((xx, yy))
    for yy in range(h):
        for xx in (0, w - 1):
            if not seen[yy * w + xx] and _is_white_mat_px(opx[xx, yy]):
                seen[yy * w + xx] = 1
                q.append((xx, yy))
    while q:
        x, y = q.popleft()
        opx[x, y] = (opx[x, y][0], opx[x, y][1], opx[x, y][2], 0)
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                idx = ny * w + nx
                if not seen[idx] and _is_white_mat_px(opx[nx, ny]):
                    seen[idx] = 1
                    q.append((nx, ny))
    return out


def _is_full_bleed_square(cropped):
    cw, ch = cropped.size
    if cw <= 0 or ch <= 0:
        return False
    # Valódi négyzetes csempe (pl. YouTube), nem lekerekített sarkú ablakikon (pl. Konzol)
    if abs(cw - ch) > max(cw, ch) * 0.06:
        return False
    pts = [
        (min(cw - 1, 1), min(ch - 1, 1)),
        (max(0, cw - 2), min(ch - 1, 1)),
        (min(cw - 1, 1), max(0, ch - 2)),
        (max(0, cw - 2), max(0, ch - 2)),
        (cw // 2, min(ch - 1, max(1, int(ch * 0.03)))),
        (cw // 2, max(0, min(ch - 1, int(ch * 0.97)))),
        (min(cw - 1, max(1, int(cw * 0.03))), ch // 2),
        (max(0, min(cw - 1, int(cw * 0.97))), ch // 2),
    ]
    return min(cropped.getpixel(pt)[3] for pt in pts) >= 230


def extract_dominant_color(im):
    """Kinyeri a látható logó domináns (élénk) márkaszínét `(r, g, b)` formában."""
    rgba = im.convert("RGBA")
    small = rgba.copy()
    small.thumbnail((40, 40))
    w, h = small.size
    px = small.load()
    chroma_bins = {}
    all_bins = {}
    total_opaque = 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a < 128:
                continue
            total_opaque += 1
            key = (r >> 4, g >> 4, b >> 4)
            bucket = all_bins.get(key)
            if bucket is None:
                all_bins[key] = [0, 0, 0, 0]
                bucket = all_bins[key]
            bucket[0] += r
            bucket[1] += g
            bucket[2] += b
            bucket[3] += 1

            spread = max(r, g, b) - min(r, g, b)
            luma = (r * 299 + g * 587 + b * 114) // 1000
            if spread >= 24 and 22 <= luma <= 242:
                cb = chroma_bins.get(key)
                if cb is None:
                    chroma_bins[key] = [0.0, 0, 0, 0, 0]
                    cb = chroma_bins[key]
                cb[0] += spread * (a / 255.0)
                cb[1] += r
                cb[2] += g
                cb[3] += b
                cb[4] += 1
    if chroma_bins:
        best = max(chroma_bins.values(), key=lambda v: v[0])
        n = best[4]
        # Apró (<8%-os) színes részlet (pl. óra piros másodpercmutatója) ne színezze át a semleges logót
        if n >= max(6, int(total_opaque * 0.08)):
            return (int(best[1] / n), int(best[2] / n), int(best[3] / n))
    if all_bins:
        # Leggyakoribb nem-tiszta-fehér árnyalat
        nonwhite = [v for v in all_bins.values()
                    if min(v[0] / v[3], v[1] / v[3], v[2] / v[3]) < 238]
        best = max(nonwhite or all_bins.values(), key=lambda v: v[3])
        n = best[3]
        return (int(best[0] / n), int(best[1] / n), int(best[2] / n))
    return (45, 75, 110)


def _rel_lum(rgb):
    def ch(c):
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])


def _contrast_rgb(a, b):
    la, lb = _rel_lum(a), _rel_lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def derived_logo_bg(cropped_im, dominant_rgb=None):
    """Egységes, kontrasztos keretháttér RGB a logó körvonala és fényessége alapján.

    - Sötét vagy közepes tónusú ikonok (pl. Számológép, Konzol, Órák, mpv): tiszta
      világos semleges háttér (#e8edf2), így nem olvadnak bele a sötét keretbe és nincs
      véletlenszerű pasztell árnyalat.
    - Világos szélű / fehér ikonok (pl. fehér piktogramok, Dokumentummegjelenítő):
      mély palakék (#243142) vagy erősen telített márkás sötét tónus.
    """
    small = cropped_im.convert("RGBA")
    small.thumbnail((32, 32))
    sw, sh = small.size
    px = small.load()

    opaque = []
    outer_lums = []
    chroma_n = 0
    for y in range(sh):
        row_op = [px[x, y][:3] for x in range(sw) if px[x, y][3] >= 128]
        if row_op:
            outer_lums.append(_rel_lum(row_op[0]))
            outer_lums.append(_rel_lum(row_op[-1]))
        for x in range(sw):
            r, g, b, a = px[x, y]
            if a < 128:
                continue
            opaque.append((r, g, b))
            if (max(r, g, b) - min(r, g, b)) >= 26:
                chroma_n += 1

    if not opaque:
        return LIGHT_NEUTRAL_CARD

    dark_n = sum(1 for p in opaque if _rel_lum(p) <= 0.25)
    dark_frac = dark_n / len(opaque)
    chroma_frac = chroma_n / len(opaque)
    outer_median = sorted(outer_lums)[len(outer_lums) // 2] if outer_lums else 0.5
    dom = dominant_rgb or extract_dominant_color(cropped_im)
    r, g, b = dom
    vivid = chroma_frac >= 0.45 and max(r, g, b) >= 175

    # Semleges / sötét / tompított ikonok (Számológép, Konzol, Órák, mpv): egységes világos kártya
    if (outer_median < 0.44 or dark_frac >= 0.03) and not vivid:
        return LIGHT_NEUTRAL_CARD

    avg_fg = (
        sum(p[0] for p in opaque) // len(opaque),
        sum(p[1] for p in opaque) // len(opaque),
        sum(p[2] for p in opaque) // len(opaque),
    )
    if vivid and _contrast_rgb(avg_fg, (240, 242, 245)) >= 2.6 and outer_median < 0.65:
        return (int(r * 0.18 + 255 * 0.82),
                int(g * 0.18 + 255 * 0.82),
                int(b * 0.18 + 255 * 0.82))
    if _contrast_rgb(avg_fg, LIGHT_NEUTRAL_CARD) >= 3.2 and outer_median < 0.72:
        return LIGHT_NEUTRAL_CARD

    # Világos vagy fehér külső szélű ikon: mély semleges vagy élénk márkás tónus
    if max(r, g, b) - min(r, g, b) >= 24 and chroma_frac >= 0.22:
        return (int(r * 0.44 + 14 * 0.56),
                int(g * 0.44 + 22 * 0.56),
                int(b * 0.44 + 32 * 0.56))
    return DARK_NEUTRAL_CARD


def _detect_monochrome_circle_badge(cropped):
    """Ha a logó egyszínű kerek korongban ül (pl. Receptek/Nosalty), visszaadja a
    `(kör_rgb, belső_kivágás_Image)` párt, különben `None`-t."""
    cw, ch = cropped.size
    if cw < 32 or ch < 32 or abs(cw - ch) > max(cw, ch) * 0.15:
        return None
    px = cropped.load()
    cx, cy = cw / 2.0, ch / 2.0
    r_base = min(cw, ch) / 2.0
    samples = []
    for r_frac, steps in ((0.84, 24), (0.70, 16)):
        rad = r_base * r_frac
        for k in range(steps):
            ang = 2.0 * math.pi * k / steps
            x = min(cw - 1, max(0, int(round(cx + rad * math.cos(ang)))))
            y = min(ch - 1, max(0, int(round(cy + rad * math.sin(ang)))))
            p = px[x, y]
            if p[3] < 220:
                return None
            samples.append(p[:3])
    rs = sorted(c[0] for c in samples)
    gs = sorted(c[1] for c in samples)
    bs = sorted(c[2] for c in samples)
    mid = len(samples) // 2
    ring_rgb = (rs[mid], gs[mid], bs[mid])
    matches = sum(
        1 for c in samples
        if max(abs(c[0] - ring_rgb[0]), abs(c[1] - ring_rgb[1]), abs(c[2] - ring_rgb[2])) <= 32
    )
    if matches < len(samples) * 0.92:
        return None

    from PIL import Image
    flat = Image.new("RGBA", (cw, ch), (*ring_rgb, 255))
    flat.paste(cropped, (0, 0), cropped)
    fpx = flat.load()
    pts = []
    for y in range(ch):
        for x in range(cw):
            r, g, b, _a = fpx[x, y]
            if abs(r - ring_rgb[0]) + abs(g - ring_rgb[1]) + abs(b - ring_rgb[2]) > 55:
                pts.append((x, y))
    if not pts:
        return None
    ix0 = min(p[0] for p in pts)
    iy0 = min(p[1] for p in pts)
    ix1 = max(p[0] for p in pts) + 1
    iy1 = max(p[1] for p in pts) + 1
    if (ix1 - ix0) >= cw * 0.88 and (iy1 - iy0) >= ch * 0.88:
        return None
    return ring_rgb, flat.crop((ix0, iy0, ix1, iy1))


def composite_dock_icon(im, target_px, allow_white_badge=False):
    """Egységes target_px × target_px ikon + típus ('kitöltő' | 'logó-háttér') előállítása."""
    from PIL import Image
    rgba = im.convert("RGBA")
    if not allow_white_badge:
        rgba = _strip_white_mat(rgba)
    bbox = visible_content_bbox(rgba)
    if bbox is None:
        return rgba.resize((target_px, target_px), Image.Resampling.LANCZOS), "kitöltő"

    cropped = _trim_faint_edges(rgba.crop(bbox))
    if _is_full_bleed_square(cropped):
        cw, ch = cropped.size
        side = min(cw, ch)
        lx = (cw - side) // 2
        ly = (ch - side) // 2
        sq = cropped.crop((lx, ly, lx + side, ly + side))
        return sq.resize((target_px, target_px), Image.Resampling.LANCZOS), "kitöltő"

    if not allow_white_badge:
        circle_badge = _detect_monochrome_circle_badge(cropped)
        if circle_badge is not None:
            ring_rgb, inner_im = circle_badge
            iw, ih = inner_im.size
            max_side = max(12, round(target_px * 0.62))
            scale = min(max_side / iw, max_side / ih)
            nw = max(1, round(iw * scale))
            nh = max(1, round(ih * scale))
            scaled = inner_im.resize((nw, nh), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (target_px, target_px), (*ring_rgb, 255))
            ox = round((target_px - nw) / 2)
            oy = round((target_px - nh) / 2)
            canvas.paste(scaled, (ox, oy), scaled)
            return canvas, "kitöltő"

    cw, ch = cropped.size
    ratio = 0.78 if allow_white_badge else 0.65
    max_side = max(12, round(target_px * ratio))
    scale = min(max_side / cw, max_side / ch)
    nw = max(1, round(cw * scale))
    nh = max(1, round(ch * scale))
    scaled = cropped.resize((nw, nh), Image.Resampling.LANCZOS)

    bg_rgb = (255, 255, 255) if allow_white_badge else derived_logo_bg(cropped)
    canvas = Image.new("RGBA", (target_px, target_px), (*bg_rgb, 255))
    ox = round((target_px - nw) / 2)
    oy = round((target_px - nh) / 2)
    canvas.paste(scaled, (ox, oy), scaled)
    return canvas, "logó-háttér"


def _rendered(sig):
    """Egy már elkészült ikon (útvonal, típus), vagy None."""
    with _RENDERED_LOCK:
        got = _RENDERED_MEM.get(sig)
        if got is None or not os.path.isfile(got[0]):
            return None
        _RENDERED_MEM.move_to_end(sig)
        return got


def _keep_rendered(sig, dest, kind, new=False):
    """Az elkészült ikon megjegyzése; új képnél a mappa is a korlátja alá kerül."""
    with _RENDERED_LOCK:
        _RENDERED_MEM[sig] = (dest, kind)
        _RENDERED_MEM.move_to_end(sig)
        while len(_RENDERED_MEM) > RENDERED_MAX:
            _RENDERED_MEM.popitem(last=False)
        used = {path for path, _kind in _RENDERED_MEM.values()}
    try:
        if not new:
            os.utime(dest)                       # a fájl kora: mikor kellett utoljára
            return dest, kind
        with os.scandir(os.path.dirname(dest)) as it:
            files = [(e.stat().st_mtime_ns, e.path) for e in it if e.name.endswith(".png")]
        for _age, path in sorted(files)[:max(0, len(files) - RENDERED_FILES_MAX)]:
            if path not in used:
                os.unlink(path)
    except OSError:
        pass
    return dest, kind


def prepare_dock_icon(src_path, target_px, cache_root=None, allow_white_badge=False,
                      min_px=MIN_RASTER_PX):
    """Raszter ikon előkészítése és lemezes gyorsítótárazása -> (png_útvonal, típus) vagy (None, None)."""
    if not src_path or not os.path.isfile(src_path):
        return None, None
    try:
        st = os.stat(src_path)
    except OSError:
        return None, None
    sig = f"{_COMPOSITOR_VER}|{os.path.realpath(src_path)}|{st.st_mtime_ns}|{target_px}|{int(allow_white_badge)}"
    if got := _rendered(sig):
        return got

    rdir = os.path.join(cache_dir(cache_root), "rendered")
    digest = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:20]
    dest = os.path.join(rdir, f"{digest}.png")

    try:
        from PIL import Image
        with Image.open(src_path) as im:
            w, h = im.size
            if min(w, h) < min_px:
                return None, None
            if os.path.isfile(dest):
                kind = "kitöltő" if (w == h and min(w, h) >= min_px and _is_full_bleed_square(im.convert("RGBA"))) else "logó-háttér"
                return _keep_rendered(sig, dest, kind)
            out_im, kind = composite_dock_icon(im, target_px, allow_white_badge=allow_white_badge)
            buf = io.BytesIO()
            out_im.save(buf, format="PNG")
            _atomic_write(buf.getvalue(), dest)
            return _keep_rendered(sig, dest, kind, new=True)
    except Exception:
        return None, None


def prepare_dock_icon_bytes(png_bytes, key_tag, target_px, cache_root=None):
    """Elő-raszterezett (pl. Linux .desktop SVG) ikon kompozitálása és gyorsítótárazása."""
    if not png_bytes:
        return None, None
    sig = f"{_COMPOSITOR_VER}|bytes|{key_tag}|{target_px}"
    if got := _rendered(sig):
        return got
    rdir = os.path.join(cache_dir(cache_root), "rendered")
    digest = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:20]
    dest = os.path.join(rdir, f"{digest}.png")
    if os.path.isfile(dest):
        return _keep_rendered(sig, dest, "logó-háttér")
    try:
        from PIL import Image
        with Image.open(io.BytesIO(png_bytes)) as im:
            out_im, kind = composite_dock_icon(im, target_px, allow_white_badge=False)
            buf = io.BytesIO()
            out_im.save(buf, format="PNG")
            _atomic_write(buf.getvalue(), dest)
            return _keep_rendered(sig, dest, kind, new=True)
    except Exception:
        return None, None
