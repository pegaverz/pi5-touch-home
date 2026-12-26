#!/usr/bin/env python3
"""Pi5 Touch Home – kész háttérképek és gyorsítótáruk (az Égboltot a backdrop.py rajzolja).

Kódból generált, szabad (MIT/CC0) beépített hátterek és a ~/Könyvtár/Képek alól
választott saját fotók kezelése. Választáskor vagy felbontásváltáskor egyszer elkészíti és eltárolja:
  1. a képernyőre vágott éles képet beégetett sötétítéssel (fent az állapotsor, alul az appsor nevei alatt),
  2. ugyanezt kicsiben és elmosva: szöveg alá, az áttetsző felület színével fedve ezt mutatja a Paper.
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

import settings

HAS_PIL = importlib.util.find_spec("PIL") is not None
Image = ImageFilter = ImageOps = None


def _ensure_pil():
    global Image, ImageFilter, ImageOps, HAS_PIL
    if Image is not None:
        return True
    try:
        from PIL import Image as _I, ImageFilter as _IF, ImageOps as _IO
        Image, ImageFilter, ImageOps = _I, _IF, _IO
        HAS_PIL = True
        return True
    except ImportError:  # pragma: no cover
        HAS_PIL = False
        return False

SKY = {"key": "builtin:egbolt", "id": "egbolt", "title": "Égbolt"}
DEFAULT_WALLPAPER = SKY["key"]
OLD_DEFAULT = "builtin:konyha_hajnali"      # a 42. körig ez volt az alap; ma „Reggeli pára” néven külön választható
SHADE_DP, SHADE = 170, 0.84                 # az alsó sötétítés magassága, és a széle az alján
SHADE_RGB = (6, 11, 22)
_VER = 6
_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
SHOTS_FOLDER = "Képernyőkép"

BUILTINS = (
    {
        "key": "builtin:reggeli_para",
        "id": "reggeli_para",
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
    """(kulcs, fajta, adat); a fajta: sky | builtin | picture. Ismeretlen kulcs, hiányzó fájl és a régi
    alapértelmezés: Égbolt."""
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
    return SKY["key"], "sky", SKY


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


def shade_at(up):
    """Az alsó sötétítés átlátszatlansága `up` dp-vel a kép alja fölött."""
    return SHADE * max(0.0, 1.0 - up / SHADE_DP) ** 1.1


def _apply_readability_scrim_pil(base, k):
    """Lágy sötétítés a felső sáv alatt és a bal oldalon, alul pedig az appsor nevei alatt, hogy szinte fehér
    fotón is olvashatók maradjanak. `k`: egy dp képpontban."""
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
    out = Image.alpha_composite(rgba, scrim).convert("RGB")
    low = min(h, round(SHADE_DP * k))
    column = Image.new("L", (1, low))
    column.putdata([round(255 * shade_at((low - y - 0.5) / k)) for y in range(low)])
    out.paste(Image.new("RGB", (w, low), SHADE_RGB), (0, h - low), column.resize((w, low)))
    return out


def _soften_pil(base, w, h):
    small = base.resize((max(48, w // 5), max(27, h // 5)), Image.Resampling.BILINEAR)
    return small.filter(ImageFilter.GaussianBlur(radius=8))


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


def _cairo_scrim(base_surf, k):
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
    low = cairo.LinearGradient(0, h, 0, h - SHADE_DP * k)
    for i in range(9):
        low.add_color_stop_rgba(i / 8, *(v / 255 for v in SHADE_RGB), shade_at(SHADE_DP * i / 8))
    cr.set_source(low)
    cr.paint()
    return out


def _cairo_soften(base_surf):
    w, h = base_surf.get_width(), base_surf.get_height()
    dw, dh = max(32, w // 24), max(18, h // 24)
    small = cairo.ImageSurface(cairo.FORMAT_ARGB32, dw, dh)
    cr = cairo.Context(small)
    cr.scale(dw / w, dh / h)
    cr.set_source_surface(base_surf, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    cr.paint()
    return small


def _source_stamp(kind, payload):
    if kind == "picture":
        try:
            st = os.stat(payload)
            return f"v{_VER}:pic:{payload}:{int(st.st_mtime_ns)}:{st.st_size}"
        except OSError:
            return f"v{_VER}:pic:{payload}:missing"
    return f"v{_VER}:builtin:{payload['id']}"


def cache_paths(spec, width, height, k=1.0, cache_root=None, pic_root=None):
    """(az éles kép útvonala, a kicsi elmosotté, mindkettő létezik-e). `k`: egy dp képpontban."""
    w = max(64, int(width))
    h = max(64, int(height))
    key, kind, payload = resolve_spec(spec, pic_root=pic_root)
    stamp = _source_stamp(kind, payload)
    img_hash = hashlib.sha256(f"{key}|{stamp}|{w}x{h}|{k:.3f}".encode()).hexdigest()[:16]
    paths = [os.path.join(cache_dir(cache_root), f"{name}_{img_hash}.png") for name in ("sharp", "soft")]
    return (*paths, all(map(os.path.isfile, paths)))


def _drop_old(cache_root=None):
    """A régi, témánként külön elmosott képek (a 42. körig) már senkinek nem kellenek."""
    cdir = cache_dir(cache_root)
    for name in os.listdir(cdir):
        if name.startswith("blur_"):
            os.unlink(os.path.join(cdir, name))


def ensure_cache(spec, width, height, k=1.0, cache_root=None, pic_root=None):
    """Elkészíti, ha még nincs meg, és visszaadja az (éles, elmosott) kép útvonalát."""
    w = max(64, int(width))
    h = max(64, int(height))
    _key, kind, payload = resolve_spec(spec, pic_root=pic_root)
    sharp_path, soft_path, ready = cache_paths(spec, w, h, k, cache_root=cache_root, pic_root=pic_root)
    if ready:
        return sharp_path, soft_path
    plain = payload if kind == "builtin" else BUILTINS[0]        # sérült képfájl vagy hiányzó Pillow helyett
    if _ensure_pil():
        try:
            base = _load_picture_pil(payload, w, h) if kind == "picture" else _render_builtin_pil(plain, w, h)
        except Exception:
            base = _render_builtin_pil(plain, w, h)
        _atomic_write_png(_apply_readability_scrim_pil(base, k), sharp_path)
        _atomic_write_png(_soften_pil(base, w, h), soft_path)
    else:
        base = _render_builtin_cairo(plain, w, h)
        _atomic_write_surface(_cairo_scrim(base, k), sharp_path)
        _atomic_write_surface(_cairo_soften(base), soft_path)
    try:
        _drop_old(cache_root)
    except OSError:
        pass
    return sharp_path, soft_path


def _sky_thumb(w, h):
    """Az Égbolt kis képe: ugyanaz a jelenet szürkületkor, Cairóval."""
    import backdrop_sky
    from widget_clock_scene import paint
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    cr = cairo.Context(surf)
    cr.scale(h / 360, h / 360)
    paint(cr, w * 360 / h, 360, backdrop_sky.values(-4.0, 0.80), 0.0)
    return surf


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
    if kind == "sky" and cairo is not None:
        write, arg = _atomic_write_surface, _sky_thumb(w, h)
    elif _ensure_pil():
        if kind == "picture":
            try:
                img = _load_picture_pil(payload, w, h)
            except Exception:
                img = _render_builtin_pil(BUILTINS[0], w, h)
        else:
            img = _render_builtin_pil(payload if kind == "builtin" else BUILTINS[0], w, h)
        write, arg = _atomic_write_png, img
    else:
        b_spec = payload if kind == "builtin" else BUILTINS[0]
        write, arg = _atomic_write_surface, _render_builtin_cairo(b_spec, w, h)
    try:
        write(arg, dest)
    except Exception as e:  # OSError vagy cairo.Error
        # Tele lemez: üres előnézet, de a Beállítások és a Kezdőlap felépül
        sys.stderr.write(f"háttérkép-előnézet nem írható: {e}\n")
    return dest
