#!/usr/bin/env python3
"""Pi5 Touch Home – gyors, adatvédelmi szempontból tiszta ablak-pillanatképek és MRU sorrend.

- Csak a `~/.cache/pi5-touch-home/thumbs/` mappába (`0o700`, fájlok `0o600`) ment,
  SHA-1 rövidített fájlnévvel; soha nem ír képadatot vagy ablakcímet a hibanaplóba.
- Háttérszálon, kis felbontásban (`grim -T <ext_identifier> -s 0.32 -l 1`) rögzít,
  üres/fekete képkockák kiszűrésével (`is_blank_png`), hogy ne írjon felül érvényes képet.
- Bezáráskor törli az app pillanatképét; induláskor üríti az előző munkamenet maradékát.
"""
import hashlib
import os
import subprocess
import tempfile
import threading
import time

try:
    from PIL import Image
except Exception:  # pragma: no cover - opcionális
    Image = None

try:
    import toplevels as pth_toplevels
except Exception:  # pragma: no cover
    pth_toplevels = None

THUMBS_SUBDIR = ".cache/pi5-touch-home/thumbs"
CAPTURE_SCALE = "0.40"
MIN_NONBLANK_BYTES = 3500

_lock = threading.Lock()
_mru = {}          # key -> monotonic timestamp
_in_flight = set() # currently capturing keys
_mem_mtime = {}    # key -> mtime_ns


def thumbs_dir(home_dir=None):
    override = os.environ.get("PTH_THUMBS_DIR")
    if override:
        return override
    home = home_dir or os.path.expanduser("~")
    return os.path.join(home, THUMBS_SUBDIR)


def thumb_key(app_id="", android_pkg="", identifier=""):
    """Stabil, kisbetűs kulcs egy ablakhoz vagy Android csomaghoz.

    Ha `identifier` (ext-foreign-toplevel) adott és nem Android, két azonos appú
    ablak (pl. két Chromium) külön előnézeti képet kap.
    """
    pkg = str(android_pkg or "").strip().lower()
    if pkg:
        return f"android:{pkg}"
    aid = str(app_id or "").strip().lower()
    if aid.startswith("waydroid."):
        p = aid.split(".", 1)[1].strip()
        if p:
            return f"android:{p}"
    ident = str(identifier or "").strip().lower()
    if ident and aid:
        return f"win:{aid}:{ident}"
    return f"win:{aid}" if aid else ""


def thumb_path(key, home_dir=None):
    k = str(key or "").strip()
    if not k:
        return ""
    h = hashlib.sha1(k.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
    return os.path.join(thumbs_dir(home_dir=home_dir), f"{h}.png")


def get_thumb_path(key, home_dir=None):
    """Visszaadja a meglévő pillanatkép útvonalát, vagy None-t ha még nincs."""
    p = thumb_path(key, home_dir=home_dir)
    if p and os.path.isfile(p):
        try:
            if os.path.getsize(p) > 0:
                return p
        except OSError:
            pass
    return None


def _image_bg_metrics(path):
    """Visszaadja (span, mean_luma, bg_ratio, mid_non_bg) mérőszámokat a 32×18-as mintán."""
    with Image.open(path) as im:
        small = im.convert("RGB").resize((32, 18))
        px = list(small.getdata())
    if not px:
        return None
    rs = [p[0] for p in px]
    gs = [p[1] for p in px]
    bs = [p[2] for p in px]
    span = max(max(rs) - min(rs), max(gs) - min(gs), max(bs) - min(bs))
    mean_luma = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in px) / len(px)
    buckets = {}
    for r, g, b in px:
        bkey = (r // 16, g // 16, b // 16)
        buckets[bkey] = buckets.get(bkey, 0) + 1
    dom_key = max(buckets, key=buckets.get)
    dom_rgb = tuple(c * 16 + 8 for c in dom_key)
    bg_cnt = sum(
        1 for r, g, b in px
        if max(abs(r - dom_rgb[0]), abs(g - dom_rgb[1]), abs(b - dom_rgb[2])) <= 18
    )
    mid_rows = px[3 * 32 : 14 * 32]
    mid_non_bg = sum(
        1 for r, g, b in mid_rows
        if max(abs(r - dom_rgb[0]), abs(g - dom_rgb[1]), abs(b - dom_rgb[2])) > 18
    )
    return span, mean_luma, bg_cnt / len(px), mid_non_bg / max(1, len(mid_rows))


def is_blank_png(path):
    """Igaz, ha a kép túl kicsi, olvashatatlan, vagy egyszínű/fekete (nem érdemes menteni)."""
    if not path or not os.path.isfile(path):
        return True
    try:
        sz = os.path.getsize(path)
    except OSError:
        return True
    if sz < MIN_NONBLANK_BYTES:
        # Kis méretű PNG még lehet tiszta vektoros/világos UI (pl. Számológép), ezért
        # ha Pillow elérhető, pixel-szórás alapján döntünk; nélküle a méretküszöb dönt.
        if Image is None:
            return True
    if Image is None:
        return False
    try:
        m = _image_bg_metrics(path)
        if m is None:
            return True
        span, mean_luma, _bg_ratio, _mid_non_bg = m
        if span < 10:
            return True
        if mean_luma < 5.0 and span < 24:
            return True
        return False
    except Exception:
        return True


def is_loading_screen(path, key="", has_previous=False):
    """Igaz, ha a kép egy töltőképernyőre hasonlít (egyszínű háttér közepén pici logó/spinner).

    Ha már van korábbi jó pillanatkép (`has_previous=True`), szigorúbban őrzi azt;
    első képként Android/Web appoknál szűri ki a tipikus töltőképernyőket (a sötét
    Linux terminált nem téveszti össze velük).
    """
    if Image is None or not path or not os.path.isfile(path):
        return False
    try:
        m = _image_bg_metrics(path)
        if m is None:
            return True
        _span, _mean_luma, bg_ratio, mid_non_bg = m
        if bg_ratio >= 0.87 and mid_non_bg <= 0.05:
            if has_previous:
                return True
            k = str(key or "").strip().lower()
            if k.startswith("android:") or k.startswith("win:chrome-"):
                return True
        return False
    except Exception:
        return False


def _ensure_dir(home_dir=None):
    d = thumbs_dir(home_dir=home_dir)
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        return d
    except OSError:
        return ""


def _resolve_identifier(app_id):
    aid = str(app_id or "").strip().lower()
    if not aid or pth_toplevels is None:
        return ""
    try:
        items = pth_toplevels.list_toplevel_identifiers(timeout=0.5)
    except Exception:
        return ""
    for it in items:
        if str(it.get("app_id") or "").strip().lower() == aid and it.get("identifier"):
            return str(it["identifier"])
    return ""


def _crop_android_bars(path, bar_h=None, dock_h=None, mon_h=None):
    """Levágja a nem teljes képernyős Android előnézet tetejéről és aljáról az Android saját
    rendszersávjait, hogy az Appváltóban és a kilépő animációban soha ne látszódjanak."""
    if Image is None or not path or not os.path.isfile(path):
        return False
    if bar_h is None or dock_h is None or mon_h is None:
        try:
            import android as pth_android
            _sw, sh, dh = pth_android.window_dimensions()
            bh = pth_android.titlebar_height()
            mon_h = sh if mon_h is None else mon_h
            bar_h = bh if bar_h is None else bar_h
            dock_h = dh if dock_h is None else dock_h
        except Exception:
            mon_h, bar_h, dock_h = 720, 44, 56
    if mon_h <= 0 or (bar_h <= 0 and dock_h <= 0):
        return False
    try:
        with Image.open(path) as im:
            iw, ih = im.size
            if iw <= 0 or ih <= 10:
                return False
            top_px = max(0, int(round(ih * (float(bar_h) / float(mon_h)))))
            bot_px = max(0, int(round(ih * (float(dock_h) / float(mon_h)))))
            if top_px + bot_px >= ih - 8:
                return False
            cropped = im.crop((0, top_px, iw, ih - bot_px))
            cropped.save(path, format="PNG", compress_level=1)
        return True
    except Exception:
        return False


def _save_tmp_if_valid(tmp_path, final_path, key, crop_android=False):
    if crop_android and str(key or "").strip().lower().startswith("android:"):
        _crop_android_bars(tmp_path)
    has_prev = bool(final_path and os.path.isfile(final_path))
    if is_blank_png(tmp_path) or is_loading_screen(tmp_path, key=key, has_previous=has_prev):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return ""
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    try:
        os.replace(tmp_path, final_path)
        with _lock:
            try:
                _mem_mtime[key] = os.stat(final_path).st_mtime_ns
            except OSError:
                _mem_mtime[key] = time.time_ns()
        return final_path
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return ""


def capture_window(key, app_id=None, identifier=None, is_active=False, home_dir=None,
                   crop_geom=None, allow_screen_fallback=True, is_fullscreen=False):
    """Szinkron pillanatkép-rögzítés egy ablakról (háttérszálból hívandó).

    Sorrend:
      1. Közvetlen Wayland ext-image-copy-capture (`toplevels.capture_toplevel_png`) –
         bármely látható, háttérben lévő vagy lerakott ablakra működik `grim 1.4` alatt is.
      2. `grim -T <ext_identifier>` tartalék (ha újabb grim van fenn).
      3. Aktív ablak elhagyásakor képernyő-kivágás vagy teljes képernyő (`grim`), hogy
         mindig valódi kép maradjon a kártyán, ne színes tartalék (csak ha
         `allow_screen_fallback=True`, azaz nincs nyitva a képernyő-billentyűzet).
    """
    k = str(key or "").strip()
    if not k or os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return ""
    d = _ensure_dir(home_dir=home_dir)
    if not d:
        return ""
    final_path = thumb_path(k, home_dir=home_dir)
    ident = str(identifier or "").strip() or _resolve_identifier(app_id)

    crop_android = (not bool(is_fullscreen)) and k.lower().startswith("android:")

    def _run_wayland_capture():
        if pth_toplevels is None or not hasattr(pth_toplevels, "capture_toplevel_png"):
            return ""
        if not ident and not app_id:
            return ""
        fd, tmp = tempfile.mkstemp(prefix=".th.", suffix=".png", dir=d)
        os.close(fd)
        try:
            ok = pth_toplevels.capture_toplevel_png(
                tmp,
                app_id=app_id,
                identifier=ident,
                scale=float(CAPTURE_SCALE),
                timeout=1.5,
            )
            if ok:
                res = _save_tmp_if_valid(tmp, final_path, k, crop_android=crop_android)
                if res:
                    return res
        except (OSError, ValueError, RuntimeError):
            pass
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        return ""

    def _run_grim(args):
        fd, tmp = tempfile.mkstemp(prefix=".th.", suffix=".png", dir=d)
        os.close(fd)
        try:
            r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                ["grim", *args, tmp],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.5,
            )
            if r.returncode == 0:
                res = _save_tmp_if_valid(tmp, final_path, k, crop_android=crop_android)
                if res:
                    return res
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        return ""

    res = _run_wayland_capture()
    if res:
        return res

    if ident:
        res = _run_grim(["-T", ident, "-s", CAPTURE_SCALE, "-l", "1"])
        if res:
            return res

    if is_active and allow_screen_fallback:
        if crop_geom:
            res = _run_grim(["-s", CAPTURE_SCALE, "-l", "1", "-g", str(crop_geom)])
            if res:
                return res
        res = _run_grim(["-s", CAPTURE_SCALE, "-l", "1"])
        if res:
            return res
    return ""


def capture_window_async(key, app_id=None, identifier=None, is_active=False,
                         on_done=None, home_dir=None, crop_geom=None,
                         allow_screen_fallback=True, is_fullscreen=False):
    """Nem blokkoló, deduplikált háttérszálas pillanatkép-rögzítés."""
    k = str(key or "").strip()
    if not k or os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return False
    with _lock:
        if k in _in_flight:
            return False
        _in_flight.add(k)

    def work():
        path = ""
        try:
            path = capture_window(
                k, app_id=app_id, identifier=identifier,
                is_active=is_active, home_dir=home_dir, crop_geom=crop_geom,
                allow_screen_fallback=allow_screen_fallback,
                is_fullscreen=is_fullscreen,
            )
        finally:
            with _lock:
                _in_flight.discard(k)
        if callable(on_done) and path:
            try:
                on_done(k, path)
            except Exception:
                pass

    threading.Thread(target=work, name="pth-thumb", daemon=True).start()
    return True


def delete_thumb(key, home_dir=None):
    """Bezáráskor azonnal törli az app pillanatképét a lemezről és a memóriából."""
    k = str(key or "").strip()
    if not k:
        return
    with _lock:
        _mem_mtime.pop(k, None)
        _mru.pop(k, None)
    p = thumb_path(k, home_dir=home_dir)
    if p and os.path.isfile(p):
        try:
            os.unlink(p)
        except OSError:
            pass


def delete_window_thumbs(win_or_ref, also_plain=False, home_dir=None):
    """Azonnal törli egy bezárt ablak azonosítós (és opcionálisan app_id alapú) előnézetét."""
    if not isinstance(win_or_ref, dict):
        return 0
    removed = 0
    aid = str(win_or_ref.get("app_id") or "").strip()
    pkg = str(win_or_ref.get("android_pkg") or "").strip()
    ident = str(win_or_ref.get("identifier") or "").strip()
    keys = []
    if ident and aid:
        keys.append(thumb_key(app_id=aid, android_pkg=pkg, identifier=ident))
    if also_plain or not ident:
        k_plain = thumb_key(app_id=aid, android_pkg=pkg)
        if k_plain:
            keys.append(k_plain)
    seen = set()
    for k in keys:
        if not k or k in seen:
            continue
        seen.add(k)
        p = thumb_path(k, home_dir=home_dir)
        existed = bool(p and os.path.isfile(p))
        delete_thumb(k, home_dir=home_dir)
        if existed:
            removed += 1
    return removed


STALE_TMP_S = 600.0  # 10 percnél régebbi elárvult .th.* ideiglenes fájlok takarítása


def prune_thumbs(live_keys, home_dir=None, stale_tmp_s=STALE_TMP_S, now=None):
    """Törli az elárvult pillanatképeket, amelyekhez már nincs futó ablak.

    A ponttal kezdődő ideiglenes fájlokat (pl. folyamatban lévő `.th.*.png`) kihagyja,
    kivéve a `stale_tmp_s`-nél régebbi elárvult `.th.*` fájlokat.
    """
    keep_names = set()
    for k in (live_keys or ()):
        ks = str(k or "").strip()
        if ks:
            keep_names.add(os.path.basename(thumb_path(ks, home_dir=home_dir)))
    d = thumbs_dir(home_dir=home_dir)
    if not os.path.isdir(d):
        return 0
    now_ts = time.time() if now is None else float(now)
    removed = 0
    try:
        for fn in os.listdir(d):
            full = os.path.join(d, fn)
            if fn.startswith("."):
                if fn.startswith(".th.") and stale_tmp_s is not None:
                    try:
                        if (now_ts - os.stat(full).st_mtime) >= float(stale_tmp_s):
                            os.unlink(full)
                            removed += 1
                    except OSError:
                        pass
                continue
            if fn.endswith(".png") and fn not in keep_names:
                try:
                    os.unlink(full)
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def clear_all(home_dir=None):
    """Törli az összes pillanatképet (induláskor / Mind bezárása esetén)."""
    with _lock:
        _mem_mtime.clear()
        _mru.clear()
    d = thumbs_dir(home_dir=home_dir)
    if not os.path.isdir(d):
        return 0
    removed = 0
    try:
        for fn in os.listdir(d):
            if fn.endswith(".png"):
                try:
                    os.unlink(os.path.join(d, fn))
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def record_mru(key, ts=None):
    """Rögzíti az app legutóbbi használati idejét (legutóbb használt balra rendezéshez)."""
    k = str(key or "").strip()
    if not k:
        return
    with _lock:
        _mru[k] = time.monotonic() if ts is None else float(ts)


def get_mru_ts(key):
    with _lock:
        return float(_mru.get(str(key or "").strip(), 0.0))


def entry_thumb_key(entry):
    if not entry:
        return ""
    if entry.get("is_pair") and entry.get("thumb_key"):
        return str(entry["thumb_key"])
    return thumb_key(
        entry.get("app_id") or "",
        entry.get("android_pkg") or "",
        identifier=entry.get("identifier") or "",
    )


def sort_entries_mru(entries, mru_map=None):
    """Aktív/elöl lévő kártya első, a többi csökkenő MRU idő szerint (legutóbb használt balra)."""
    if not entries:
        return []
    if mru_map is None:
        with _lock:
            snap = dict(_mru)
    else:
        snap = dict(mru_map)

    indexed = list(enumerate(entries))

    def _key(item):
        idx, e = item
        act = 0 if e.get("active") else 1
        k = entry_thumb_key(e)
        ts = float(snap.get(k, 0.0))
        vis = 0 if not e.get("minimized") else 1
        return (act, -ts, vis, idx)

    indexed.sort(key=_key)
    return [e for _, e in indexed]
