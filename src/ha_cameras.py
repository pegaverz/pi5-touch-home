#!/usr/bin/env python3
"""Pi5 Touch Home – kamerák kiválasztása, sorrendje, elrendezése és állapotszövegei (GTK és hálózat nélkül).

Semmi nem dönthet kamera neve, gyártója vagy nyelve alapján; a kulcs a Home Assistant
nyilvántartási azonosítója („r:<id>”), így az átnevezést túléli. A valódi képfájlok és a
címek itt soha nem íródnak naplóba vagy lemezre.
"""
import gzip
import http.client
import re
import ssl
from datetime import datetime
from urllib.parse import quote, urljoin, urlsplit

import ha_model as model
import ha_store as store

PAGE = "◎"                       # az oldal kulcsa a szobák sávjában (a szobák azonosítója más alakú)
MAX_BYTES = 16 * 1024 * 1024     # letöltési mérethatár egy állóképhez (4K JPEG bőven belefér)
REQUEST_TIMEOUT_S = 10.0
POLL_INTERVAL_S = 1.0
PREFETCH_MAX_AGE_S = 30.0        # ennyi idő után újra a sorba kerül a Kamerák oldal nyitásakor
STALE_S = 10.0                   # ennyi csend után lejátszás közben „Nincs friss kép”
VIDEO_TIMEOUT_S = 8.0            # ha ennyi idő alatt nem jön első kocka, visszavált képre
VIDEO_LAG_SKIP_S = 10.0          # ennél nagyobb késésnél ugrás az élő végére
VIDEO_RETRY_MAX = 2              # futó videó szakadása után kétszer újrapróbálja, utána Lejátszás gomb
VIDEO_MAX_FPS = 15               # legfeljebb ennyi kocka/mp (720p BGRA <= 60% egy magon)
HLS_STREAM_FEATURE = 2           # Home Assistant CameraEntityFeature.STREAM
SUPPORTED_VIDEO_MIMES = frozenset({"video/x-h264", "video/x-h265", "image/jpeg"})
BACKOFF_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)

ASPECT_DEFAULT = 16.0 / 9.0
ASPECT_MIN = 0.35
ASPECT_MAX = 3.5

OPEN_LABEL_MIN_W_DP = 260        # ettől kisebb csempén a „Megnyitás” helyett csak nyíl ikon látszik
MIN_TAP_DP = 48
MODAL_MARGIN_DP = 16
MODAL_HEAD_DP = 56
FS_HIDE_S = 3.0

_ENTITY_RE = re.compile(r"^camera\.[A-Za-z0-9_]+$")


class Camera:
    """Egy Home Assistant kamera-entitás leírója."""
    __slots__ = ("id", "key", "name", "area", "order", "default", "features", "state", "stream_type")

    def __init__(self, eid, reg, dev, st, order, name):
        a = model.attrs_of(st)
        self.id = eid
        self.key = f"r:{reg['id']}" if reg.get("id") else f"e:{eid}"
        self.name = name
        self.area = reg.get("area_id") or dev.get("area_id") or model.OTHER
        self.order = order
        self.default = not reg.get("hidden_by")
        self.features = int(model.number(a.get("supported_features")) or 0)
        self.state = str((st or {}).get("state") or "")
        self.stream_type = str(a.get("frontend_stream_type") or "").strip().lower()


def _camera_name(eid, reg, dev, st):
    a = model.attrs_of(st)
    raw = (a.get("friendly_name") or reg.get("name") or dev.get("name_by_user")
           or dev.get("name") or reg.get("original_name") or eid)
    return str(raw).strip() or eid


def find(areas, devices, entities, states):
    """A ház kamerái a Home Assistant sorrendjében (letiltott entitások és eszközök nélkül).

    A HA-ban elrejtett (`hidden_by`) kamerák `default=False` értékkel szerepelnek, hogy a
    Beállításokban igény szerint visszakapcsolhatók legyenek. A letiltottak (`disabled_by`)
    kimaradnak, mint a többi eszköznél.
    """
    valid_areas = {a["area_id"] for a in areas or () if a.get("area_id")}
    regs = {r["entity_id"]: r for r in entities or () if r.get("entity_id")}
    devs = {d["id"]: d for d in devices or () if d.get("id")}
    rank = {eid: i for i, eid in enumerate(regs)}
    rows = []
    for eid, st in (states or {}).items():
        if model.domain_of(eid) != "camera":
            continue
        reg = regs.get(eid, {})
        dev = devs.get(reg.get("device_id"), {})
        if reg.get("disabled_by") or dev.get("disabled_by"):
            continue
        name = _camera_name(eid, reg, dev, st)
        cam = Camera(eid, reg, dev, st, rank.get(eid, len(rank)), name)
        if cam.area not in valid_areas:
            cam.area = model.OTHER
        rows.append(cam)
    rows.sort(key=lambda c: (c.order, c.id))
    seen = {}
    for c in rows:
        n = seen[c.name] = seen.get(c.name, 0) + 1
        if n > 1:
            c.name = f"{c.name} ({n})"
    return rows


def is_shown(cam, prefs):
    """Egyedi kamerakapcsoló: a gazda döntése nyer, különben a HA alapértéke (`not hidden_by`)."""
    if cam.key in prefs.cam_shown:
        return True
    if cam.key in prefs.cam_hidden:
        return False
    return cam.default


def ordered(cams, prefs):
    """Kamerák a gazda sorrendjében; az újak a végére kerülnek a HA sorrendjében."""
    own = list(getattr(prefs, "cam_order", ()) or ())
    if not own:
        return list(cams)
    at = {k: i for i, k in enumerate(own)}
    return sorted(cams, key=lambda c: (at.get(c.key, len(at)), c.order, c.id))


def visible_list(cams, prefs):
    """Az oldalon ténylegesen látható kamerák listája (a közös kapcsolót is figyelembe véve)."""
    if not getattr(prefs, "cameras_on", True):
        return []
    return [c for c in ordered(cams, prefs) if is_shown(c, prefs)]


def snapshot_data(cams, prefs):
    """A pillanatkép `cameras` szótára: cím és kulcs nélkül."""
    rows = ordered(cams, prefs)
    on = bool(getattr(prefs, "cameras_on", True))
    items = [
        {
            "id": c.id,
            "key": c.key,
            "name": c.name,
            "area": c.area,
            "default": c.default,
            "visible": is_shown(c, prefs),
            "on_page": on and is_shown(c, prefs),
            "features": c.features,
            "state": c.state,
            "stream_type": c.stream_type,
        }
        for c in rows
    ]
    return {
        "on": on,
        "items": items,
        "page": [it["id"] for it in items if it["on_page"]],
    }


def row_subtitle(count):
    """A bal sáv „Kamerák” sorának alcíme."""
    return f"{int(count)} kamera"


def backoff_delay(failures):
    """Hibánál ritkuló próbálkozási szünet (1, 2, 4, 8, 16, legfeljebb 30 mp)."""
    if failures <= 0:
        return 0.0
    return BACKOFF_S[min(failures - 1, len(BACKOFF_S) - 1)]


def format_time(wall_ts):
    """Óra:perc alak (pl. „13:02”)."""
    if wall_ts is None:
        return ""
    d = datetime.fromtimestamp(wall_ts)
    return f"{d.hour:02d}:{d.minute:02d}"


def status_text(playing, has_frame, last_ok_wall, last_ok_mono, live_fresh, error, now_mono,
                started_mono=None, powered_off=False, stale_same=False):
    """A kamera címkéjének szövege és fajtája: („szöveg”, „live” | „stale” | „error” | „time” | „empty”).

    Az „Élő” kizárólag akkor jelenik meg, ha lejátszás közben tényleg jött friss kép STALE_S időn belül.
    Kikapcsolt (`powered_off`) kameránál idő, „Élő” és Lejátszás gomb nélkül „Nem elérhető”.
    """
    if powered_off:
        return "Nem elérhető", "error"
    if playing:
        if error and not has_frame:
            return "Nem elérhető", "error"
        if stale_same and has_frame:
            t = format_time(last_ok_wall)
            return (f"Nincs friss kép · {t}" if t else "Nincs friss kép"), "stale"
        fresh = (live_fresh and last_ok_mono is not None and (now_mono - last_ok_mono) < STALE_S and not error)
        if fresh:
            return "Élő", "live"
        if has_frame:
            stale = error or (last_ok_mono is not None and (now_mono - last_ok_mono) >= STALE_S)
            if stale:
                t = format_time(last_ok_wall)
                return (f"Nincs friss kép · {t}" if t else "Nincs friss kép"), "stale"
            t = format_time(last_ok_wall)
            return (t, "time") if t else ("", "empty")
        if started_mono is not None and (now_mono - started_mono) >= STALE_S:
            return "Nincs friss kép", "stale"
        return "", "empty"
    if error and not has_frame:
        return "Nem elérhető", "error"
    if has_frame:
        t = format_time(last_ok_wall)
        return (t, "time") if t else ("", "empty")
    return "", "empty"


def parse_proxy_url(address, entity_id):
    """(scheme, host, port, path) a HA állókép-kéréshez, vagy None hibás adatnál."""
    norm = store.normalize_address(address)
    if norm is None or not isinstance(entity_id, str) or not _ENTITY_RE.fullmatch(entity_id):
        return None
    p = urlsplit(norm)
    port = p.port or (443 if p.scheme == "https" else store.DEFAULT_PORT)
    return p.scheme, p.hostname, port, f"/api/camera_proxy/{quote(entity_id, safe='.')}"


def has_hls(features):
    """Igaz, ha a kamera a HA szerint támogat élő folyamot (CameraEntityFeature.STREAM)."""
    try:
        return bool(int(features or 0) & HLS_STREAM_FEATURE)
    except (TypeError, ValueError):
        return False


def stream_mode(features, stream_type="", stream_types=None):
    """A HA által jelzett élő videóút: 'hls' | 'mjpeg' | 'webrtc'.

    Kizárólag a HA képességeiből és állapotattribútumaiból dönt, gyártó és név nélkül.
    """
    if stream_types is not None:
        types = {str(t or "").strip().lower() for t in stream_types if t}
        if "hls" in types:
            return "hls"
        if "web_rtc" in types or "webrtc" in types:
            return "webrtc"
    st = str(stream_type or "").strip().lower()
    if st in ("web_rtc", "webrtc"):
        return "webrtc"
    if st == "hls":
        return "hls"
    if has_hls(features):
        return "hls"
    return "mjpeg"


def is_supported_video_mime(mime_or_caps):
    """Igaz, ha a folyam tömörítése támogatott (H.265, H.264, MJPEG vagy nyers videó)."""
    if not mime_or_caps:
        return True
    head = str(mime_or_caps).split(",", 1)[0].strip().lower()
    if not head or head == "video/x-raw":
        return True
    return head in SUPPORTED_VIDEO_MIMES


def is_hw_decoder(name, klass=""):
    """Igaz, ha a GStreamer dekóder hardveres (klass vagy névminta alapján)."""
    if klass and "hardware" in str(klass).lower():
        return True
    low = str(name or "").lower()
    return low.startswith(("v4l2", "vaapi", "vah26", "vadec", "omx", "nvh")) and "dec" in low


def mjpeg_stream_url(address, entity_id):
    """A HA MJPEG folyamának címe (kulcs nélkül; a kulcs csak fejlécben megy)."""
    norm = store.normalize_address(address)
    if norm is None or not isinstance(entity_id, str) or not _ENTITY_RE.fullmatch(entity_id):
        return None
    return f"{norm}/api/camera_proxy_stream/{quote(entity_id, safe='.')}"


def join_ha_url(address, rel_or_abs):
    """Relatív HA folyamútvonal összeillesztése a báziscímmel (nem naplózza)."""
    norm = store.normalize_address(address)
    if norm is None or not isinstance(rel_or_abs, str):
        return None
    s = rel_or_abs.strip()
    if not s:
        return None
    if s.startswith(("http://", "https://")):
        base = urlsplit(norm)
        cand = urlsplit(s)
        if (cand.scheme, cand.hostname, cand.port) != (base.scheme, base.hostname, base.port):
            return None
        return s
    if not s.startswith("/"):
        s = "/" + s
    return norm + s


def pick_hls_subplaylist(master_url, playlist_text, address):
    """A HA master_playlist.m3u8 szövegéből az al-lejátszási lista címe (hlsdemux2 kompatibilis)."""
    if not isinstance(master_url, str) or not isinstance(playlist_text, str):
        return master_url
    fallback = None
    expect_variant = False
    for ln in playlist_text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#"):
            if s.upper().startswith("#EXT-X-STREAM-INF"):
                expect_variant = True
            continue
        if ".m3u8" in s:
            cand = join_ha_url(address, urljoin(master_url, s)) or master_url
            if expect_variant:
                return cand
            if fallback is None:
                fallback = cand
        expect_variant = False
    return fallback or master_url


def _fetch_playlist_bytes(url, timeout=VIDEO_TIMEOUT_S, max_bytes=256 * 1024, cancel_event=None):
    """Egyetlen GET kérés http.client-tel (átirányítás nélkül, így a kulcs nem szivároghat)."""
    if cancel_event is not None and cancel_event.is_set():
        raise OSError("cancelled")
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("bad_stream_url")
    port = p.port or (443 if p.scheme == "https" else store.DEFAULT_PORT)
    path = p.path + (f"?{p.query}" if p.query else "")
    conn = None
    try:
        if p.scheme == "https":
            conn = http.client.HTTPSConnection(p.hostname, port, timeout=timeout, context=ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(p.hostname, port, timeout=timeout)
        if cancel_event is not None and cancel_event.is_set():
            raise OSError("cancelled")
        conn.request("GET", path, headers={"Accept": "application/vnd.apple.mpegurl, */*", "Connection": "close"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"http_{resp.status}")
        raw = resp.read(max_bytes)
        return raw
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def resolve_hls_subplaylist(address, master_url, timeout=VIDEO_TIMEOUT_S, opener=None, cancel_event=None):
    """Letölti a master HLS-listát (gzip-támogatással), és visszaadja a közvetlen al-lista címét.

    A kulcsot tartalmazó címet soha nem írja naplóba. Hibánál ValueError vagy OSError.
    """
    full = join_ha_url(address, master_url)
    if full is None:
        raise ValueError("bad_stream_url")
    if opener is not None:
        raw = opener(full, timeout=timeout)
    else:
        raw = _fetch_playlist_bytes(full, timeout=timeout, cancel_event=cancel_event)
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace")
    return pick_hls_subplaylist(full, text, address)


def should_probe_hls_frame(fail_count, features, is_playing, ha_state="", stream_type=""):
    """Állókép kinyerése a HLS-videó egy kockájából: 2 egymás utáni 500/időtúllépés után, ha nem megy lejátszás."""
    if str(ha_state or "") == "unavailable":
        return False
    return int(fail_count or 0) >= 2 and stream_mode(features, stream_type) == "hls" and not bool(is_playing)


def video_target_size(src_w, src_h, max_w, max_h, mode="contain"):
    """Kimeneti videóméret: páros képpontok, aránytartó, nagyítás nélkül."""
    tw, th = target_decode_size(src_w, src_h, max_w, max_h, mode=mode)
    return max(2, tw & ~1), max(2, th & ~1)


def video_caps_string(width=None, height=None, fmt="BGRA"):
    """Sima memóriás BGRA/RGBA GStreamer caps (YUV és dmabuf kizárva)."""
    base = f"video/x-raw(memory:SystemMemory),format={fmt}"
    if width and height:
        w = max(2, int(width) & ~1)
        h = max(2, int(height) & ~1)
        return f"{base},width={w},height={h}"
    return base


def sanitize_gst_err(text):
    """Eltávolít URL-t, útvonalat és tokengyanús szót a GStreamer hibaüzenetből naplózás előtt."""
    if not text:
        return "gst_err"
    kept = []
    for w in str(text).split():
        low = w.lower()
        if any(bad in low for bad in ("http", "://", "/", "token", "bearer", "eyj", "camera.")):
            continue
        kept.append(w)
    return (" ".join(kept)[:60] or "gst_err")


def clamp_aspect(width, height):
    """Képarány biztonságos határok közé szorítva; érvénytelen méretnél 16:9."""
    if not width or not height or width <= 0 or height <= 0:
        return ASPECT_DEFAULT
    return max(ASPECT_MIN, min(ASPECT_MAX, float(width) / float(height)))


def target_decode_size(src_w, src_h, dst_w, dst_h, mode="cover"):
    """Mekkora képpontméretre kicsinyítsük a forrásképet a háttérszálon (nagyítás soha).

    `cover`: vágás után is éles maradjon a célterületen; `contain`: teljes kép beleférjen.
    """
    sw, sh = max(1, int(src_w)), max(1, int(src_h))
    dw, dh = max(1, int(dst_w)), max(1, int(dst_h))
    scale = min(dw / sw, dh / sh) if mode == "contain" else max(dw / sw, dh / sh)
    if scale >= 1.0:
        return sw, sh
    return max(1, round(sw * scale)), max(1, round(sh * scale))


def fit_cover_rect(src_w, src_h, dst_w, dst_h):
    """Középre vágott (torzításmentes) rajzolási téglalap (dx, dy, dw, dh) a célkeretben."""
    sw, sh = float(max(1, src_w)), float(max(1, src_h))
    dw, dh = float(max(1, dst_w)), float(max(1, dst_h))
    scale = max(dw / sw, dh / sh)
    rw, rh = sw * scale, sh * scale
    return (dw - rw) / 2.0, (dh - rh) / 2.0, rw, rh


def fit_contain_rect(src_w, src_h, dst_w, dst_h):
    """Teljes kép torzítás és vágás nélkül középre igazítva (dx, dy, dw, dh)."""
    sw, sh = float(max(1, src_w)), float(max(1, src_h))
    dw, dh = float(max(1, dst_w)), float(max(1, dst_h))
    scale = min(dw / sw, dh / sh)
    rw, rh = sw * scale, sh * scale
    return (dw - rw) / 2.0, (dh - rh) / 2.0, rw, rh


def grid_plan(count, avail_w, avail_h, gap, pad):
    """A kamerarács méretei a látható területből, arányokkal (16:9 csempék).

    1 kamera: egy nagy kép. 2: egymás mellett. 3–4: 2×2, görgetés nélkül kifér.
    Több: 2 oszlop, görgethető.
    """
    n = int(count)
    aw, ah = max(1, int(avail_w)), max(1, int(avail_h))
    g, p = max(0, int(gap)), max(0, int(pad))
    inner_w = max(1, aw - 2 * p)
    inner_h = max(1, ah - 2 * p)
    if n <= 0:
        return {"cols": 0, "rows": 0, "cell_w": 0, "cell_h": 0, "scrollable": False, "gap": g, "pad": p}
    if n == 1:
        cols, rows = 1, 1
        max_cw, max_ch = inner_w, inner_h
        cw = min(max_cw, int(max_ch * ASPECT_DEFAULT))
        ch = max(1, round(cw / ASPECT_DEFAULT))
        if ch > max_ch:
            ch = max_ch
            cw = max(1, round(ch * ASPECT_DEFAULT))
        scrollable = False
    elif n == 2:
        cols, rows = 2, 1
        max_cw = max(1, (inner_w - g) // 2)
        max_ch = inner_h
        cw = min(max_cw, int(max_ch * ASPECT_DEFAULT))
        ch = max(1, round(cw / ASPECT_DEFAULT))
        if ch > max_ch:
            ch = max_ch
            cw = max(1, round(ch * ASPECT_DEFAULT))
        scrollable = False
    elif n <= 4:
        cols, rows = 2, 2
        max_cw = max(1, (inner_w - g) // 2)
        max_ch = max(1, (inner_h - g) // 2)
        cw = min(max_cw, int(max_ch * ASPECT_DEFAULT))
        ch = max(1, round(cw / ASPECT_DEFAULT))
        if ch > max_ch:
            ch = max_ch
            cw = max(1, round(ch * ASPECT_DEFAULT))
        scrollable = False
    else:
        cols = 2
        rows = (n + 1) // 2
        cw = max(1, (inner_w - g) // 2)
        ch = max(1, round(cw / ASPECT_DEFAULT))
        scrollable = (rows * ch + (rows - 1) * g + 2 * p) > ah
    return {"cols": cols, "rows": rows, "cell_w": cw, "cell_h": ch, "scrollable": scrollable, "gap": g, "pad": p}


def modal_rect(screen_w, screen_h, bar_h, margin, header_h, aspect=ASPECT_DEFAULT, min_w=0):
    """A nagy kameraablak helye és képmérete: (x, y, card_w, card_h, img_w, img_h).

    Az alsó sáv fölötti terület közepén, `margin` margóval; a kép arányához igazodik fekete csík nélkül.
    """
    sw, sh = max(1, int(screen_w)), max(1, int(screen_h))
    bh = max(0, int(bar_h))
    m = max(0, int(margin))
    hh = max(0, int(header_h))
    asp = max(ASPECT_MIN, min(ASPECT_MAX, float(aspect or ASPECT_DEFAULT)))
    top_area = max(1, sh - bh)
    avail_w = max(1, sw - 2 * m)
    avail_h = max(1, top_area - 2 * m)
    img_max_h = max(1, avail_h - hh)
    if avail_w / img_max_h > asp:
        img_h = img_max_h
        img_w = max(1, round(img_h * asp))
    else:
        img_w = avail_w
        img_h = max(1, round(img_w / asp))
    card_w = min(avail_w, max(img_w, int(min_w)))
    card_h = min(avail_h, img_h + hh)
    x = (sw - card_w) // 2
    y = (top_area - card_h) // 2
    return x, y, card_w, card_h, img_w, img_h


def show_open_label(tile_w, factor):
    """Igaz, ha a „Megnyitás” gomb felirata kifér a csempére (71a óta mindig csak ikon)."""
    return False


def tile_overlay_rects(tile_w, tile_h, factor, btn_dp=48, margin_dp=10, wait_w_dp=84, wait_h_dp=28):
    """A csempére tett elemek elhelyezése képpontban (átfedés-ellenőrzéshez, GTK nélkül).

    A lejátszás/megállítás gomb pontosan a látható kép (az alsó névsáv nélküli rész) közepén áll.
    """
    f = max(0.5, float(factor))
    tw, th = float(max(1, tile_w)), float(max(1, tile_h))
    bar_h = min(th, round((34 if th < 155 * f else 38) * f))
    btn = round(btn_dp * f)
    m = round(margin_dp * f)
    ww = round(wait_w_dp * f)
    wh = round(wait_h_dp * f)
    vis_h = max(1.0, th - bar_h)
    return {
        "info_bar": (0.0, th - bar_h, tw, float(bar_h)),
        "open_btn": (tw - m - btn, float(m), float(btn), float(btn)),
        "wait_pill": (float(m), float(m), float(ww), float(wh)),
        "center_btn": ((tw - btn) / 2.0, (vis_h - btn) / 2.0, float(btn), float(btn)),
    }


def is_tap(start, now, size, slop):
    """Koppintás-e az érintés: a kezdetétől legfeljebb `slop` távolságra, a `size` méretű elemen belül van (és volt végig:
    az elhúzott érintésnek nincs `start`-ja)."""
    return (start is not None and (now[0] - start[0]) ** 2 + (now[1] - start[1]) ** 2 <= slop ** 2
            and 0 <= now[0] < size[0] and 0 <= now[1] < size[1])


def moved_order(order, key, delta):
    """`key` elmozdítása egy sorral fel (`delta=-1`) vagy le (`delta=+1`)."""
    lst = list(order)
    if key not in lst:
        return lst
    i = lst.index(key)
    j = i + delta
    if 0 <= j < len(lst):
        lst[i], lst[j] = lst[j], lst[i]
    return lst
