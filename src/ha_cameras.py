#!/usr/bin/env python3
"""Pi5 Touch Home – kamerák kiválasztása, sorrendje, elrendezése és állapotszövegei (GTK és hálózat nélkül).

Semmi nem dönthet kamera neve, gyártója vagy nyelve alapján; a kulcs a Home Assistant
nyilvántartási azonosítója („r:<id>”), így az átnevezést túléli. A valódi képfájlok és a
címek itt soha nem íródnak naplóba vagy lemezre.
"""
import re
from datetime import datetime
from urllib.parse import quote, urlsplit

import ha_model as model
import ha_store as store

PAGE = "◎"                       # az oldal kulcsa a szobák sávjában (a szobák azonosítója más alakú)
MAX_BYTES = 16 * 1024 * 1024     # letöltési mérethatár egy állóképhez (4K JPEG bőven belefér)
REQUEST_TIMEOUT_S = 10.0
POLL_INTERVAL_S = 1.0
PREFETCH_MAX_AGE_S = 30.0        # ennyi idő után újra a sorba kerül a Kamerák oldal nyitásakor
STALE_S = 10.0                   # ennyi csend után lejátszás közben „Nincs friss kép”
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
    __slots__ = ("id", "key", "name", "area", "order", "default", "features", "state")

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
    """Igaz, ha a „Megnyitás” gomb felirata kifér a csempére (különben csak nyíl ikon)."""
    return float(tile_w) >= OPEN_LABEL_MIN_W_DP * float(factor)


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
