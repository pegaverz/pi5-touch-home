#!/usr/bin/env python3
"""Pi5 Touch Home – valódi alkalmazás- és webes app-ikonok feloldása és gyorsítótára.

Források sorrendje:
  - Linux app (`type == "app"`): `Gio.DesktopAppInfo.new(desktop_id)`
  - Böngésző (`type == "browser"`): Chromium .desktop / ikontéma
  - Android (`type == "android"`): `waydroid.<pkg>.desktop` vagy
    `~/.local/share/waydroid/data/icons/<pkg>.png`
  - Weboldal (`type == "webapp"`):
      1. Chromium által létrehozott helyi PNG (`~/.local/share/icons/hicolor/...`
         vagy `/opt/pi5-touch-home/icons/<app_id>.png` – az SVG monogramokat kihagyva),
      2. Helyi gyorsítótár (`~/.cache/pi5-touch-home/app-icons/`),
      3. Háttérszálas letöltés a céloldal HTML `<link rel="apple-touch-icon|icon|manifest">`
         és Web Manifest `icons` listájából (a legnagyobb elérhető felbontással), majd
         `/apple-touch-icon.png`, `/favicon.ico`, végül Google Favicon tartalék.
  - Ha nincs ikon: egységes semleges `webapp_fallback` SVG a saját ikonkészletből (monogram nélkül).
"""
import hashlib
from html.parser import HTMLParser
import io
import json
import os
import re
import tempfile
import urllib.parse

import settings

_MAX_HTML = 131072
_MAX_ICON_BYTES = 2 * 1024 * 1024
_PADDING_CACHE = {}


def cache_dir(root=None):
    if root:
        return root
    base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    return os.path.join(base, "pi5-touch-home", "app-icons")


def _url_key(url):
    return hashlib.sha256(str(url or "").strip().encode("utf-8")).hexdigest()[:16]


def cached_icon_path(url, cache_root=None):
    cdir = cache_dir(cache_root)
    stem = _url_key(url)
    for ext in (".png", ".svg"):
        cand = os.path.join(cdir, stem + ext)
        if os.path.isfile(cand):
            return cand
    return None


def find_local_webapp_icon(url, extra_icon_dirs=()):
    """Megkeresi a Chromium vagy a tiles-sync által letöltött helyi PNG ikont."""
    if not url:
        return None
    app_id = settings.webapp_app_id(url)
    host = (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")
    hicolor = os.path.expanduser("~/.local/share/icons/hicolor")
    opt_icons = "/opt/pi5-touch-home/icons"

    if app_id:
        for sz in ("512x512", "256x256", "128x128", "48x48"):
            cand = os.path.join(hicolor, sz, "apps", f"{app_id}.png")
            if os.path.isfile(cand):
                return cand
        for d in (opt_icons, *extra_icon_dirs):
            cand = os.path.join(d, f"{app_id}.png")
            if os.path.isfile(cand):
                return cand

    # Általánosabb keresés ugyanarra a hostra (pl. ha a Chromium Asztal-ikon eltérő útvonallal mentette)
    if host:
        for sz in ("512x512", "256x256", "128x128", "48x48"):
            d = os.path.join(hicolor, sz, "apps")
            try:
                for fn in os.listdir(d):
                    if fn.startswith("chrome-") and host in fn.lower() and fn.endswith(".png"):
                        p = os.path.join(d, fn)
                        if os.path.isfile(p):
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
        if not px:
            px = 180 if is_apple else 32
        score = px
        if is_apple:
            score += 1000
        elif px >= 128:
            score += 500
        low = full.lower()
        if "svg" in itype.lower() or low.endswith(".svg"):
            score += 150
        elif not low.endswith(".ico"):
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
    """Web App Manifest `icons` listájából a legnagyobb megfelelő URL-ek."""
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
            # ICO esetén válasszuk a legnagyobb felbontást, ha a Pillow listázza
            ico = getattr(im, "ico", None)
            if ico is not None and hasattr(ico, "sizes"):
                sizes = sorted(ico.sizes(), key=lambda s: s[0] * s[1], reverse=True)
                if sizes:
                    im = ico.getimage(sizes[0])
            im = im.convert("RGBA")
            w, h = im.size
            if min(w, h) < 16:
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


def _http_get(url, timeout=5, max_bytes=_MAX_ICON_BYTES, allow_truncate=False):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux aarch64) Pi5TouchHome/0.3",
            "Accept": "text/html,application/manifest+json,application/json,image/*,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "") or ""
            final_url = resp.geturl() or url
            data = resp.read(max_bytes if allow_truncate else (max_bytes + 1))
            if not allow_truncate and len(data) > max_bytes:
                return None, ctype, final_url
            return data, ctype, final_url
    except (OSError, urllib.error.URLError, ValueError):
        return None, "", url


def fetch_and_cache_webapp_icon(url, cache_root=None, timeout=5):
    """Letölti és elmenti egy webes app valódi ikonját (háttérszálon hívandó).
    Sikertelenségnél None."""
    if not settings.safe_url(url):
        return None
    existing = cached_icon_path(url, cache_root=cache_root)
    if existing:
        return existing

    parsed = urllib.parse.urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    host = (parsed.hostname or "").lower()
    candidates = []

    html_bytes, ctype, final_url = _http_get(url, timeout=timeout, max_bytes=_MAX_HTML, allow_truncate=True)
    if html_bytes and ("html" in ctype.lower() or b"<link" in html_bytes[:8192].lower()):
        html_txt = html_bytes.decode("utf-8", errors="ignore")
        html_icons, manifest_url = parse_html_icons(html_txt, final_url or url)
        if manifest_url:
            m_bytes, _mc, m_final = _http_get(
                manifest_url, timeout=timeout, max_bytes=_MAX_HTML, allow_truncate=True)
            if m_bytes:
                try:
                    m_obj = json.loads(m_bytes.decode("utf-8", errors="ignore"))
                    candidates.extend(parse_manifest_icons(m_obj, m_final or manifest_url))
                except ValueError:
                    pass
        candidates.extend(html_icons)

    for rel in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.ico"):
        cand = origin + rel
        if settings.safe_url(cand) and cand not in candidates:
            candidates.append(cand)
    if host:
        g = f"https://www.google.com/s2/favicons?domain={urllib.parse.quote(host)}&sz=128"
        if g not in candidates:
            candidates.append(g)

    dest_base = os.path.join(cache_dir(cache_root), _url_key(url))
    for cand in candidates[:8]:
        data, ict, _u = _http_get(cand, timeout=timeout, max_bytes=_MAX_ICON_BYTES)
        if not data:
            continue
        saved = _save_icon_bytes(data, ict, dest_base)
        if saved:
            return saved
    return None


def image_needs_padding(path):
    """Igaz, ha a kép széle átlátszó (kivágott ikon → egységes keret-háttér és margó kell)."""
    if not path:
        return True
    if path.lower().endswith(".svg"):
        return True
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return True
    key = (path, mtime)
    if key in _PADDING_CACHE:
        return _PADDING_CACHE[key]
    res = True
    try:
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("RGBA")
            w, h = im.size
            if w > 0 and h > 0:
                if abs(w - h) > max(w, h) * 0.15:
                    res = True
                else:
                    pts = [
                        (0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
                        (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2),
                    ]
                    min_a = min(im.getpixel(pt)[3] for pt in pts)
                    res = min_a < 230
    except Exception:
        res = True
    if len(_PADDING_CACHE) > 128:
        _PADDING_CACHE.clear()
    _PADDING_CACHE[key] = res
    return res
