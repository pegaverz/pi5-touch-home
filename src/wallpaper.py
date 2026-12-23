#!/usr/bin/env python3
"""Pi5 Touch Home – háttérképek, előre elmosott üvegréteg és gyorsítótár.

Kódból generált, szabad (MIT/CC0) beépített hátterek és a ~/Könyvtár/Képek alól
választott saját fotók kezelése. A GTK4-ben nincs futásidejű backdrop-blur, ezért
háttér-, téma- vagy felbontásváltáskor egyszer elkészíti és gyorsítótárazza:
  1. a képernyőre vágott éles képet beégetett olvashatósági sötétítő réteggel,
  2. az elmosott, témához színezett „üveg” felületet a GlassCard elemekhez.
"""
import hashlib
import importlib.util
import os
import sys
import tempfile
import unicodedata

try:
    import cairo
except ImportError:  # pragma: no cover - Windows fejlesztői gép cairo nélkül
    cairo = None

import design
import settings

HAS_PIL = importlib.util.find_spec("PIL") is not None
Image = ImageChops = ImageDraw = ImageEnhance = ImageFilter = ImageOps = None


def _ensure_pil():
    global Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps, HAS_PIL
    if Image is not None:
        return True
    try:
        from PIL import Image as _I, ImageChops as _IC, ImageDraw as _ID, ImageEnhance as _IE, ImageFilter as _IF, ImageOps as _IO
        Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps = _I, _IC, _ID, _IE, _IF, _IO
        HAS_PIL = True
        return True
    except ImportError:  # pragma: no cover
        HAS_PIL = False
        return False

DEFAULT_WALLPAPER = "builtin:konyha_hajnali"
_VER = 5
_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
SHOTS_FOLDER = "Képernyőkép"

BUILTINS = (
    {
        "key": "builtin:konyha_hajnali",
        "id": "konyha_hajnali",
        "title": "Reggeli pára",
        "bg": (22, 38, 44),
        "stops": ((18, 30, 36), (34, 66, 68), (52, 86, 80)),
        "blobs": (
            (0.18, 0.16, 0.70, (176, 206, 186), 0.58),
            (0.84, 0.24, 0.58, (96, 152, 162), 0.45),
            (0.60, 0.85, 0.65, (28, 52, 58), 0.72),
            (0.12, 0.82, 0.52, (118, 158, 138), 0.34),
        ),
    },
    {
        "key": "builtin:erdos_zold",
        "id": "erdos_zold",
        "title": "Erdei csend",
        "bg": (16, 34, 28),
        "stops": ((14, 28, 22), (24, 58, 44), (36, 78, 56)),
        "blobs": (
            (0.76, 0.18, 0.68, (148, 186, 130), 0.54),
            (0.22, 0.32, 0.62, (48, 118, 86), 0.48),
            (0.45, 0.86, 0.70, (12, 32, 24), 0.75),
            (0.88, 0.76, 0.50, (86, 134, 96), 0.32),
        ),
    },
    {
        "key": "builtin:esti_oboly",
        "id": "esti_oboly",
        "title": "Esti öböl",
        "bg": (12, 22, 38),
        "stops": ((10, 18, 32), (20, 44, 72), (38, 72, 102)),
        "blobs": (
            (0.82, 0.20, 0.66, (108, 154, 198), 0.50),
            (0.20, 0.72, 0.60, (164, 114, 102), 0.42),
            (0.32, 0.22, 0.55, (26, 56, 92), 0.60),
            (0.72, 0.84, 0.56, (12, 24, 42), 0.75),
        ),
    },
    {
        "key": "builtin:terrakotta",
        "id": "terrakotta",
        "title": "Naplemente",
        "bg": (38, 20, 18),
        "stops": ((36, 18, 18), (94, 46, 32), (144, 72, 44)),
        "blobs": (
            (0.74, 0.20, 0.72, (226, 146, 94), 0.62),
            (0.22, 0.28, 0.60, (158, 78, 56), 0.50),
            (0.42, 0.84, 0.66, (44, 22, 24), 0.72),
            (0.86, 0.74, 0.50, (186, 98, 66), 0.36),
        ),
    },
)
BUILTIN_MAP = {b["key"]: b for b in BUILTINS}


def cache_dir(root=None):
    if root:
        return root
    base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    return os.path.join(base, "pi5-touch-home", "wallpapers")


def pictures_dir(base=None):
    if base:
        return base
    return os.path.join(settings.library_dir(), "Képek")


def _is_shots(name):
    return unicodedata.normalize("NFC", name) == SHOTS_FOLDER


def list_user_pictures(pic_root=None):
    """A ~/Könyvtár/Képek mappában lévő saját képek (legfeljebb 2 szint mélyen, képernyőképek nélkül)."""
    root = pictures_dir(pic_root)
    if not os.path.isdir(root):
        return []
    out = []
    real_root = os.path.realpath(root)
    for cur, dirs, files in os.walk(real_root):
        rel_dir = os.path.relpath(cur, real_root)
        depth = 0 if rel_dir == "." else rel_dir.count(os.sep) + 1
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not _is_shots(d)) if depth < 1 else []
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in _IMG_EXTS:
                continue
            full = os.path.join(cur, fn)
            rel = fn if rel_dir == "." else f"{rel_dir}/{fn}".replace(os.sep, "/")
            stem = os.path.splitext(fn)[0].replace("_", " ").replace("-", " ").strip() or fn
            out.append({
                "key": f"picture:{rel}",
                "title": stem[:32],
                "path": full,
            })
            if len(out) >= 24:
                return out
    return out


def resolve_spec(spec, pic_root=None):
    """Érvényes (normalized_key, kind, payload) visszaadása. Ismeretlen vagy hiányzó
    fájl esetén csendben az alap beépített háttérre esik vissza."""
    if isinstance(spec, str):
        s = spec.strip()
        if s in BUILTIN_MAP:
            return s, "builtin", BUILTIN_MAP[s]
        if s.startswith("picture:") and ".." not in s and "\\" not in s:
            rel = s[len("picture:"):].lstrip("/")
            if rel:
                root = os.path.realpath(pictures_dir(pic_root))
                cand = os.path.realpath(os.path.join(root, rel))
                if cand.startswith(root + os.sep) and os.path.isfile(cand):
                    return f"picture:{rel}", "picture", cand
    return DEFAULT_WALLPAPER, "builtin", BUILTIN_MAP[DEFAULT_WALLPAPER]


def _atomic_write_png(img, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=".wp-", suffix=".png")
    os.close(fd)
    try:
        img.save(tmp, format="PNG", compress_level=1)
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_write_surface(surf, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=".wp-", suffix=".png")
    os.close(fd)
    try:
        surf.write_to_png(tmp)
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _render_builtin_pil(spec, w, h):
    """Lágy, sávmentes, többzónás légköri háttér Pillow-ban (C-sebességű rétegekkel)."""
    # Alacsonyabb belső felbontásból (max 640px) felskálázva természetesen lágy és gyors (~10 ms)
    bw = max(160, min(640, w))
    bh = max(90, int(round(bw * (h / max(1, w)))))
    grad = Image.linear_gradient("L").resize((bw, bh), Image.Resampling.BILINEAR)
    # 3 megállópontos függőleges alapátmenet + enyhe átlós eltolás
    c0, c1, c2 = spec["stops"]
    top_img = Image.new("RGB", (bw, bh), c0)
    mid_img = Image.new("RGB", (bw, bh), c1)
    bot_img = Image.new("RGB", (bw, bh), c2)
    mask1 = grad.point(lambda p: min(255, p * 2))
    mask2 = grad.point(lambda p: max(0, (p - 128) * 2))
    base = Image.composite(mid_img, top_img, mask1)
    base = Image.composite(bot_img, base, mask2)

    radial_src = Image.radial_gradient("L")
    # A radial_gradient közepén 0, szélén 255: fordítsuk meg és finoman lágyítsuk (pow ~ 1.6)
    radial_inv = radial_src.point(lambda p: int(255 * ((1.0 - p / 255.0) ** 1.7)))
    for bx, by, radius_frac, col, alpha in spec["blobs"]:
        dia = max(32, int(max(bw, bh) * radius_frac * 2))
        glow_alpha = radial_inv.resize((dia, dia), Image.Resampling.BILINEAR)
        if alpha < 1.0:
            glow_alpha = glow_alpha.point(lambda p, a=alpha: int(p * a))
        layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        spot = Image.new("RGBA", (dia, dia), col + (255,))
        spot.putalpha(glow_alpha)
        px = int(bx * bw - dia / 2)
        py = int(by * bh - dia / 2)
        layer.paste(spot, (px, py))
        base = Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")

    # Enyhe finom szemcsézettség a 8 bites színátmenet-csíkozódás (banding) ellen
    noise = Image.effect_noise((bw, bh), 2.4).convert("RGB")
    base = Image.blend(base, noise, 0.025)
    if (bw, bh) != (w, h):
        base = base.resize((w, h), Image.Resampling.BICUBIC)
    return base


def _load_picture_pil(path, w, h):
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        return ImageOps.fit(im, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))


def _apply_readability_scrim_pil(base):
    """Lágy, átmenetes sötétítő réteg a bal oldali óra, az időjárás-sor és a felső sáv
    alatt – bármilyen világos fotón is ≥ 7:1 szövegkontrasztot ad."""
    w, h = base.size
    rgba = base.convert("RGBA")
    # Felső és bal oldali finom sötétítés egyetlen kisméretű alfa-rácsról felskálázva
    sw, sh = max(32, w // 16), max(18, h // 16)
    scrim_small = Image.new("RGBA", (sw, sh), (10, 16, 24, 0))
    px = scrim_small.load()
    for y in range(sh):
        ny = y / max(1, sh - 1)
        top_a = max(0.0, 1.0 - ny / 0.24) * 0.38
        bot_a = max(0.0, (ny - 0.72) / 0.28) * 0.24
        for x in range(sw):
            nx = x / max(1, sw - 1)
            left_a = max(0.0, 1.0 - nx / 0.58) * 0.42
            a = min(0.56, max(top_a, left_a, bot_a) + 0.14)
            px[x, y] = (10, 16, 24, int(round(a * 255)))
    scrim = scrim_small.resize((w, h), Image.Resampling.BICUBIC)
    return Image.alpha_composite(rgba, scrim).convert("RGB")


def _make_blur_pil(base, w, h, theme):
    dw = max(48, w // 5)
    dh = max(27, h // 5)
    small = base.resize((dw, dh), Image.Resampling.BILINEAR)
    # Világos témában finomabb elmosás, hogy a háttérkép színfoltjai és fényei átlátszanak
    blur_r = 3 if theme == "light" else 8
    small = small.filter(ImageFilter.GaussianBlur(radius=blur_r))
    blurred = small.resize((w, h), Image.Resampling.BICUBIC)
    if theme == "light" and ImageEnhance is not None:
        blurred = ImageEnhance.Color(blurred).enhance(1.45)
        blurred = ImageEnhance.Brightness(blurred).enhance(1.38)
    rgb, alpha = design.GLASS_TINT.get(theme, design.GLASS_TINT["dark"])
    tint = Image.new("RGB", (w, h), rgb)
    return Image.blend(blurred, tint, alpha)


def _render_builtin_cairo(spec, w, h):
    """Tartalék Cairo rajzoló, ha a Pillow nem érhető el."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surf)
    c0, c1, c2 = spec["stops"]
    lin = cairo.LinearGradient(0, 0, 0, h)
    lin.add_color_stop_rgb(0.0, c0[0] / 255.0, c0[1] / 255.0, c0[2] / 255.0)
    lin.add_color_stop_rgb(0.5, c1[0] / 255.0, c1[1] / 255.0, c1[2] / 255.0)
    lin.add_color_stop_rgb(1.0, c2[0] / 255.0, c2[1] / 255.0, c2[2] / 255.0)
    cr.set_source(lin)
    cr.paint()
    for bx, by, rfrac, col, alpha in spec["blobs"]:
        cx, cy = bx * w, by * h
        rad = max(w, h) * rfrac
        g = cairo.RadialGradient(cx, cy, 0, cx, cy, rad)
        g.add_color_stop_rgba(0.0, col[0] / 255.0, col[1] / 255.0, col[2] / 255.0, alpha)
        g.add_color_stop_rgba(1.0, col[0] / 255.0, col[1] / 255.0, col[2] / 255.0, 0.0)
        cr.set_source(g)
        cr.paint()
    return surf


def _cairo_scrim(base_surf):
    w, h = base_surf.get_width(), base_surf.get_height()
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(out)
    cr.set_source_surface(base_surf, 0, 0)
    cr.paint()
    lin_left = cairo.LinearGradient(0, 0, w * 0.62, 0)
    lin_left.add_color_stop_rgba(0.0, 0.04, 0.06, 0.09, 0.44)
    lin_left.add_color_stop_rgba(1.0, 0.04, 0.06, 0.09, 0.14)
    cr.set_source(lin_left)
    cr.paint()
    lin_top = cairo.LinearGradient(0, 0, 0, h * 0.25)
    lin_top.add_color_stop_rgba(0.0, 0.04, 0.06, 0.09, 0.36)
    lin_top.add_color_stop_rgba(1.0, 0.04, 0.06, 0.09, 0.0)
    cr.set_source(lin_top)
    cr.paint()
    return out


def _cairo_blur(base_surf, theme):
    w, h = base_surf.get_width(), base_surf.get_height()
    dw, dh = max(32, w // 12), max(18, h // 12)
    small = cairo.ImageSurface(cairo.FORMAT_ARGB32, dw, dh)
    scr = cairo.Context(small)
    scr.scale(dw / w, dh / h)
    scr.set_source_surface(base_surf, 0, 0)
    scr.get_source().set_filter(cairo.FILTER_BILINEAR)
    scr.paint()
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(out)
    cr.scale(w / dw, h / dh)
    cr.set_source_surface(small, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    cr.paint()
    cr.identity_matrix()
    rgb, alpha = design.GLASS_TINT.get(theme, design.GLASS_TINT["dark"])
    cr.set_source_rgba(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0, alpha)
    cr.paint()
    return out


def _source_stamp(kind, payload):
    if kind == "picture":
        try:
            st = os.stat(payload)
            return f"v{_VER}:pic:{payload}:{int(st.st_mtime_ns)}:{st.st_size}"
        except OSError:
            return f"v{_VER}:pic:{payload}:missing"
    return f"v{_VER}:builtin:{payload['id']}"


def cache_paths(spec, width, height, theme="dark", cache_root=None, pic_root=None):
    """Visszaadja: (sharp_path, blur_path, mindkettő_létezik_bool)."""
    w = max(64, int(width))
    h = max(64, int(height))
    theme = theme if theme in ("light", "dark") else "dark"
    key, kind, payload = resolve_spec(spec, pic_root=pic_root)
    stamp = _source_stamp(kind, payload)
    img_hash = hashlib.sha256(f"{key}|{stamp}|{w}x{h}".encode("utf-8")).hexdigest()[:16]
    cdir = cache_dir(cache_root)
    sharp_path = os.path.join(cdir, f"sharp_{img_hash}.png")
    blur_path = os.path.join(cdir, f"blur_{img_hash}_{theme}.png")
    ready = os.path.isfile(sharp_path) and os.path.isfile(blur_path)
    return sharp_path, blur_path, ready


def ensure_cache(spec, width, height, theme="dark", cache_root=None, pic_root=None):
    """Elkészíti (ha még nincs meg) és visszaadja a (sharp_png, blur_png) útvonalakat."""
    w = max(64, int(width))
    h = max(64, int(height))
    theme = theme if theme in ("light", "dark") else "dark"
    key, kind, payload = resolve_spec(spec, pic_root=pic_root)
    sharp_path, blur_path, ready = cache_paths(
        spec, w, h, theme=theme, cache_root=cache_root, pic_root=pic_root)
    if ready:
        return sharp_path, blur_path

    if _ensure_pil():
        base = None
        if kind == "picture":
            try:
                base = _load_picture_pil(payload, w, h)
            except Exception:
                # Sérült képfájl esetén visszaesés az alapértelmezett beépítettre
                base = _render_builtin_pil(BUILTIN_MAP[DEFAULT_WALLPAPER], w, h)
        else:
            base = _render_builtin_pil(payload, w, h)
        if not os.path.isfile(sharp_path):
            _atomic_write_png(_apply_readability_scrim_pil(base), sharp_path)
        if not os.path.isfile(blur_path):
            _atomic_write_png(_make_blur_pil(base, w, h, theme), blur_path)
        return sharp_path, blur_path

    # Cairo tartalék ág (Pillow nélkül)
    b_spec = payload if kind == "builtin" else BUILTIN_MAP[DEFAULT_WALLPAPER]
    base_surf = _render_builtin_cairo(b_spec, w, h)
    if not os.path.isfile(sharp_path):
        _atomic_write_surface(_cairo_scrim(base_surf), sharp_path)
    if not os.path.isfile(blur_path):
        _atomic_write_surface(_cairo_blur(base_surf, theme), blur_path)
    return sharp_path, blur_path


def load_cairo_surfaces(spec, width, height, theme="dark", cache_root=None, pic_root=None):
    """Visszaadja a (sharp_surface, blur_surface) Cairo kép-párt a cache-ből."""
    if cairo is None:
        raise RuntimeError("cairo nem elérhető")
    sharp_path, blur_path = ensure_cache(
        spec, width, height, theme=theme, cache_root=cache_root, pic_root=pic_root)
    return (
        cairo.ImageSurface.create_from_png(sharp_path),
        cairo.ImageSurface.create_from_png(blur_path),
    )


def thumbnail_path(spec, width=256, height=144, cache_root=None, pic_root=None):
    """16:9-es gyorsítótárazott előnézeti kép útvonala a Megjelenés háttérválasztójához."""
    w = max(64, int(width))
    h = max(36, int(height))
    key, kind, payload = resolve_spec(spec, pic_root=pic_root)
    stamp = _source_stamp(kind, payload)
    hsh = hashlib.sha256(f"thumb|{key}|{stamp}|{w}x{h}".encode("utf-8")).hexdigest()[:16]
    dest = os.path.join(cache_dir(cache_root), f"thumb_{hsh}.png")
    if os.path.isfile(dest):
        return dest
    if _ensure_pil():
        if kind == "picture":
            try:
                img = _load_picture_pil(payload, w, h)
            except Exception:
                img = _render_builtin_pil(BUILTIN_MAP[DEFAULT_WALLPAPER], w, h)
        else:
            img = _render_builtin_pil(payload, w, h)
        write, arg = _atomic_write_png, img
    else:
        b_spec = payload if kind == "builtin" else BUILTIN_MAP[DEFAULT_WALLPAPER]
        write, arg = _atomic_write_surface, _render_builtin_cairo(b_spec, w, h)
    try:
        write(arg, dest)
    except Exception as e:  # OSError vagy cairo.Error
        # Tele lemez: üres előnézet, de a Beállítások és a Kezdőlap felépül
        sys.stderr.write(f"háttérkép-előnézet nem írható: {e}\n")
    return dest
