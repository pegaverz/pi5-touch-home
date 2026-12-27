#!/usr/bin/env python3
"""Pi5 Touch Home – ablakpárok (két osztott nézetű Linux/böngésző ablak egyetlen egységként).

Egyetlen igazságforrás minden útvonal (alsó sáv, fejléc, Appváltó, csempe, Összes app,
gyorsbillentyű, ablakfigyelő, osztó) számára.

- Tárolás: `$XDG_RUNTIME_DIR/pi5-touch-home/window-pairs.json` (0600, atomi írás + flock).
  Induláskor (launcher / munkamenet / Pi újraindítás) törlődik: a párok nem maradnak meg.
- Az ablakok kizárólag stabil `ext_foreign_toplevel_list_v1` azonosítóval (`identifier`,
  `app_id` és `title` ellenőrzéssel) szerepelnek, így két azonos appú ablak (pl. két Chromium)
  sosem keveredik össze.
- Android (`waydroid*`) ablak nem lehet párban.
- Egy ablak egyszerre legfeljebb egy párban lehet; több pár párhuzamosan is létezhet.
- GTK nélkül importálható és egységtesztelhető.
"""
import contextlib
import copy
import json
import os
import subprocess
import tempfile
import time
import uuid

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows unit tesztek
    fcntl = None

try:
    from PIL import Image, ImageDraw
except Exception:  # pragma: no cover - opcionális
    Image = None
    ImageDraw = None

import design as pth_design
import toplevels as pth_toplevels
import window_thumbs as pth_thumbs

RATIOS = (0.3, 0.5, 0.7)
DIV_DP = 24
PAIR_VERSION = 1
MAXIMIZE_SETTLE_GRACE_S = 2.0
_DARK = pth_design.palette("dark")     # az osztott előnézet kerete a sötét téma színeivel


def _rt_dir():
    override = os.environ.get("PTH_WINDOW_PAIRS_DIR")
    if override:
        return override
    rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rdir, "pi5-touch-home")


def pairs_path():
    override = os.environ.get("PTH_WINDOW_PAIRS_FILE")
    if override:
        return override
    return os.path.join(_rt_dir(), "window-pairs.json")


def _lock_path(path=None):
    p = path or pairs_path()
    return f"{p}.lock"


def ready_path():
    return os.path.join(_rt_dir(), "splitter.ready")


def active_pair_path():
    return os.path.join(_rt_dir(), "splitter.pair")


def read_running_pair_id():
    """A jelenleg futó osztó pár-azonosítója (vagy '' ha nincs / nem ismert)."""
    try:
        with open(active_pair_path(), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_running_pair_id(pair_id):
    p = active_pair_path()
    try:
        os.makedirs(os.path.dirname(p) or ".", mode=0o700, exist_ok=True)
        pid = str(pair_id or "").strip()
        if not pid:
            if os.path.exists(p):
                os.remove(p)
            return
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(pid)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except OSError:
        pass


def valid_ratio(ratio):
    try:
        v = float(ratio)
    except (TypeError, ValueError):
        return 0.5
    return min(RATIOS, key=lambda r: abs(r - v))


def pair_thumb_key(pair_id):
    pid = str(pair_id or "").strip()
    return f"pair:{pid}" if pid else ""


def other_side(side):
    return "right" if side == "left" else "left"


def ref_key(ref):
    if not isinstance(ref, dict):
        return ""
    ident = str(ref.get("identifier") or "").strip()
    if ident:
        return f"ext:{ident}"
    aid = str(ref.get("app_id") or "").strip().lower()
    ttl = str(ref.get("title") or "").strip()
    return f"win:{aid}:{ttl}" if aid else ""


def clean_ref(win_or_ref):
    return pth_toplevels.stable_ref(win_or_ref)


def is_pairable_window(win):
    """Igaz, ha az ablak lehet osztott pár tagja (Linux/böngésző, nem Android, nem saját)."""
    if not isinstance(win, dict):
        return False
    aid = str(win.get("app_id") or "").strip()
    ttl = str(win.get("title") or "").strip()
    if not aid:
        return False
    if pth_toplevels.is_ignored_window(aid, ttl):
        return False
    if pth_toplevels.is_android_app_id(aid):
        return False
    return True


def refs_same_window(a, b):
    """Igaz, ha két stabil hivatkozás ugyanarra az ablakra mutat."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    aid_a = str(a.get("identifier") or "").strip()
    aid_b = str(b.get("identifier") or "").strip()
    if aid_a and aid_b:
        if aid_a != aid_b:
            return False
        app_a = str(a.get("app_id") or "").strip().lower()
        app_b = str(b.get("app_id") or "").strip().lower()
        return (not app_a or not app_b or app_a == app_b)
    if aid_a or aid_b:
        return False
    app_a = str(a.get("app_id") or "").strip().lower()
    app_b = str(b.get("app_id") or "").strip().lower()
    ttl_a = str(a.get("title") or "").strip()
    ttl_b = str(b.get("title") or "").strip()
    return bool(app_a and app_a == app_b and ttl_a == ttl_b)


def pair_matches_window(pair, win):
    """Visszaadja: `'left' | 'right' | None`."""
    if not isinstance(pair, dict) or not isinstance(win, dict):
        return None
    for side in ("left", "right"):
        ref = pair.get(side)
        if isinstance(ref, dict) and pth_toplevels.ref_matches_window(ref, win, strict_identifier=True):
            return side
    return None


def find_pair_for_window(pairs, win):
    """Megkeresi a párt, amelynek `win` tagja. Visszaadja: `(pair, side)` vagy `(None, None)`."""
    if not isinstance(win, dict):
        return None, None
    for p in pairs or ():
        side = pair_matches_window(p, win)
        if side is not None:
            return p, side
    return None, None


def is_member(identifier, path=None):
    """Igaz, ha ez az ablak egy pár tagja."""
    return any((p.get(s) or {}).get("identifier") == identifier for p in load_pairs(path) for s in ("left", "right"))


def find_pair_by_id(pairs, pair_id):
    pid = str(pair_id or "").strip()
    if not pid:
        return None
    for p in pairs or ():
        if str(p.get("id") or "") == pid:
            return p
    return None


def member_ref(pair, side):
    if not isinstance(pair, dict):
        return {"identifier": "", "app_id": "", "title": ""}
    s = "right" if side == "right" else "left"
    return clean_ref(pair.get(s) or {})


def active_member_ref(pair):
    if not isinstance(pair, dict):
        return {"identifier": "", "app_id": "", "title": ""}
    return member_ref(pair, pair.get("active_side") or "left")


@contextlib.contextmanager
def _file_lock(path=None):
    p = _lock_path(path)
    parent = os.path.dirname(p) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd = None
    try:
        fd = open(p, "a+", encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        if fcntl is not None:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fd is not None:
            if fcntl is not None:
                try:
                    fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                fd.close()
            except OSError:
                pass


def _read_unlocked(path=None):
    p = path or pairs_path()
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("pairs"), list):
            return [dict(x) for x in data["pairs"] if isinstance(x, dict) and x.get("id")]
    except (OSError, ValueError):
        pass
    return []


def _write_unlocked(pairs, path=None):
    p = path or pairs_path()
    parent = os.path.dirname(p) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    payload = {"version": PAIR_VERSION, "pairs": list(pairs or ())}
    fd, tmp = tempfile.mkstemp(prefix=".pairs.", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


_loaded = (None, None, [])     # (útvonal, a fájl jele, a tartalma)


def load_pairs(path=None):
    """A párok; a fájlt csak akkor olvassa be újra, ha változott (minden mentés új fájl)."""
    global _loaded
    p = path or pairs_path()
    try:
        st = os.stat(p)
    except OSError:
        return []
    sig = st.st_ino, st.st_mtime_ns, st.st_size
    got = _loaded
    if got[:2] != (p, sig):
        got = _loaded = p, sig, _read_unlocked(path=p)
    return copy.deepcopy(got[2])


def save_pairs(pairs, path=None):
    with _file_lock(path):
        _write_unlocked(pairs, path=path)
    return list(pairs or ())


def delete_pair_thumb(pair_id):
    k = pair_thumb_key(pair_id)
    if k:
        pth_thumbs.delete_thumb(k)


def clear_all(path=None, delete_thumbs=True):
    """Törli az összes párt (pl. launcher induláskor vagy Mind bezárása után)."""
    with _file_lock(path):
        old = _read_unlocked(path=path)
        p = path or pairs_path()
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass
    if delete_thumbs:
        for pr in old:
            delete_pair_thumb(pr.get("id"))
    return old


def upsert_pair(left_win, right_win, ratio=0.5, active_side="left",
                minimized=False, fullscreen_side=None, path=None, now=None):
    """Létrehoz vagy frissít egy párt; Androidot elutasít, régi ütköző párokat felbont."""
    if not is_pairable_window(left_win) or not is_pairable_window(right_win):
        return None
    l_ref = clean_ref(left_win)
    r_ref = clean_ref(right_win)
    if refs_same_window(l_ref, r_ref):
        return None
    r_val = valid_ratio(ratio)
    act_s = "right" if active_side == "right" else "left"
    fs_s = fullscreen_side if fullscreen_side in ("left", "right") else None
    t = time.time() if now is None else float(now)

    removed_ids = []
    with _file_lock(path):
        pairs = _read_unlocked(path=path)
        kept = []
        existing_id = None
        for p in pairs:
            pl = p.get("left") or {}
            pr = p.get("right") or {}
            has_l = refs_same_window(pl, l_ref) or refs_same_window(pr, l_ref)
            has_r = refs_same_window(pl, r_ref) or refs_same_window(pr, r_ref)
            if has_l and has_r:
                existing_id = str(p["id"])
                continue
            if has_l or has_r:
                removed_ids.append(str(p["id"]))
                continue
            kept.append(p)
        pair_id = existing_id or f"pair-{uuid.uuid4().hex[:8]}"
        new_pair = {
            "id": pair_id,
            "left": l_ref,
            "right": r_ref,
            "ratio": r_val,
            "active_side": act_s,
            "minimized": bool(minimized),
            "fullscreen_side": fs_s,
            "updated_at": t,
        }
        kept.append(new_pair)
        _write_unlocked(kept, path=path)

    for rid in removed_ids:
        delete_pair_thumb(rid)
    return new_pair


def update_pair(pair_id, ratio=None, active_side=None, minimized=None,
                fullscreen_side="UNCHANGED", left_win=None, right_win=None,
                swap=False, path=None, now=None):
    """Frissíti egy meglévő pár állapotát (arány, csere, aktív oldal, lerakás, teljes képernyő)."""
    pid = str(pair_id or "").strip()
    if not pid:
        return None
    t = time.time() if now is None else float(now)
    with _file_lock(path):
        pairs = _read_unlocked(path=path)
        target = None
        for p in pairs:
            if str(p.get("id") or "") == pid:
                target = p
                break
        if target is None:
            return None
        if left_win is not None and is_pairable_window(left_win):
            target["left"] = clean_ref(left_win)
        if right_win is not None and is_pairable_window(right_win):
            target["right"] = clean_ref(right_win)
        if swap:
            target["left"], target["right"] = target.get("right"), target.get("left")
            if target.get("active_side") in ("left", "right"):
                target["active_side"] = other_side(target["active_side"])
            if target.get("fullscreen_side") in ("left", "right"):
                target["fullscreen_side"] = other_side(target["fullscreen_side"])
        if ratio is not None:
            target["ratio"] = valid_ratio(ratio)
        if active_side in ("left", "right"):
            target["active_side"] = active_side
        if minimized is not None:
            target["minimized"] = bool(minimized)
        if fullscreen_side != "UNCHANGED":
            target["fullscreen_side"] = fullscreen_side if fullscreen_side in ("left", "right") else None
        target["updated_at"] = t
        _write_unlocked(pairs, path=path)
        return dict(target)


def remove_pair(pair_id, path=None, delete_thumb=True):
    """Eltávolít egy párt és törli a hozzá tartozó előnézeti képet."""
    pid = str(pair_id or "").strip()
    if not pid:
        return None
    removed = None
    with _file_lock(path):
        pairs = _read_unlocked(path=path)
        kept = []
        for p in pairs:
            if str(p.get("id") or "") == pid:
                removed = p
            else:
                kept.append(p)
        if removed is not None:
            _write_unlocked(kept, path=path)
    if removed is not None and delete_thumb:
        delete_pair_thumb(pid)
    return removed


def reconcile_with_windows(windows, path=None, now=None, ignore_maximized=False):
    """Összeveti a tárolt párokat a valódi élő ablakokkal.

    Szabályok:
    - Ha bármelyik tag bezárult/összeomlott: pár megszűnik, az életben maradt tag `survivors`-ba kerül
      (teljes méretre állítandó, elöl tartandó).
    - Ha egy tag teljes képernyőre vált: pár felfüggesztve marad (`fullscreen_side`).
    - Ha egy tag kilép a teljes képernyőből és mindkettő él: `restore_from_fs`-be kerül.
    - Ha egy tag teljes méretre (maximized) vált és nincs lerakva / teljes képernyőn: pár megszűnik.
    - Párbeszédablak a párt NEM bontja fel.
    - Ha egy tag címe változott (`identifier` ugyanaz), a tárolt cím frissül.
    """
    t = time.time() if now is None else float(now)
    live = [w for w in (windows or ()) if isinstance(w, dict) and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))]
    dissolved = []
    survivors = []
    restore_from_fs = []
    removed_ids = []
    changed = False

    with _file_lock(path):
        pairs = _read_unlocked(path=path)
        if not pairs:
            return {"pairs": [], "dissolved": [], "survivors": [], "restore_from_fs": []}
        kept = []
        for p in pairs:
            l_ref = p.get("left") or {}
            r_ref = p.get("right") or {}
            lw = next((w for w in live if pth_toplevels.ref_matches_window(l_ref, w, strict_identifier=True)), None)
            rw = next((w for w in live if pth_toplevels.ref_matches_window(r_ref, w, strict_identifier=True)), None)
            if lw is None or rw is None:
                dissolved.append(dict(p))
                removed_ids.append(str(p["id"]))
                if lw is not None:
                    survivors.append(clean_ref(lw))
                elif rw is not None:
                    survivors.append(clean_ref(rw))
                changed = True
                continue

            # Címek frissítése stabil identifier mellett
            for side, w in (("left", lw), ("right", rw)):
                new_ttl = str(w.get("title") or "").strip()
                if new_ttl and str((p.get(side) or {}).get("title") or "") != new_ttl:
                    p[side] = clean_ref(w)
                    p["updated_at"] = t
                    changed = True

            # Teljes képernyő követése (videó kilépéskor pár visszaáll)
            l_fs = bool(lw.get("fullscreen"))
            r_fs = bool(rw.get("fullscreen"))
            prev_fs = p.get("fullscreen_side")
            if l_fs or r_fs:
                new_fs = "left" if l_fs else "right"
                if prev_fs != new_fs:
                    p["fullscreen_side"] = new_fs
                    p["updated_at"] = t
                    changed = True
                kept.append(p)
                continue
            elif prev_fs in ("left", "right"):
                p["fullscreen_side"] = None
                p["minimized"] = bool(lw.get("minimized") and rw.get("minimized"))      # a Kezdőlap a lerakás után lép ki belőle
                p["updated_at"] = t
                changed = True
                if not p["minimized"]:
                    restore_from_fs.append(dict(p))
                kept.append(p)
                continue

            # Maximalizálásra váltás (nem lerakott párnál, elhelyezés után) megszünteti a párt.
            # A frissen létrehozott / frissített párnál rövid türelmi időt hagyunk, hogy a labwc
            # UnMaximize művelete biztosan megérkezzen a figyelőhöz.
            if not ignore_maximized and not p.get("minimized"):
                updated_at = float(p.get("updated_at") or 0.0)
                if (t - updated_at) >= MAXIMIZE_SETTLE_GRACE_S:
                    if lw.get("maximized") or rw.get("maximized"):
                        dissolved.append(dict(p))
                        removed_ids.append(str(p["id"]))
                        changed = True
                        continue

            kept.append(p)

        if changed:
            _write_unlocked(kept, path=path)

    for rid in removed_ids:
        delete_pair_thumb(rid)

    return {
        "pairs": kept,
        "dissolved": dissolved,
        "survivors": survivors,
        "restore_from_fs": restore_from_fs,
    }


def find_pair_for_spec(pairs, windows, spec, match_fn):
    """Csempe / Összes app indításnál: ha a találat ablak egy pár tagja, visszaadja `(pair, matched_win)`."""
    if not pairs or not windows or not callable(match_fn):
        return None, None
    for w in windows:
        if not is_pairable_window(w):
            continue
        if match_fn(w.get("app_id"), spec):
            p, _side = find_pair_for_window(pairs, w)
            if p is not None:
                return p, w
    return None, None


def group_switcher_entries(entries, pairs):
    """Összevonja az Appváltó kártyáit párok szerint.

    - Ha egy pár MINDKÉT tagja jelen van, EGY széles pár-kártyát ad vissza (`is_pair=True`, `app_count=2`).
    - A pár tagjai nem jelennek meg külön kártyaként.
    - A pár aktív, ha bármelyik tagja aktív; lerakott, ha mindkettő lerakott.
    """
    raw = list(entries or ())
    if not pairs or not raw:
        return raw

    paired_idx_map = {}  # entry index -> (pair_id, side)
    pair_slots = {}      # pair_id -> {"pair": p, "left": idx, "right": idx}
    for p in pairs:
        pid = str(p.get("id") or "")
        if not pid:
            continue
        li = ri = None
        for idx, e in enumerate(raw):
            if idx in paired_idx_map or e.get("loading") or e.get("android_pkg"):
                continue
            side = pair_matches_window(p, e)
            if side == "left" and li is None:
                li = idx
            elif side == "right" and ri is None:
                ri = idx
        if li is not None and ri is not None and li != ri:
            paired_idx_map[li] = (pid, "left")
            paired_idx_map[ri] = (pid, "right")
            pair_slots[pid] = {"pair": p, "left": li, "right": ri}

    if not pair_slots:
        return raw

    emitted_pairs = set()
    out = []
    for idx, e in enumerate(raw):
        info = paired_idx_map.get(idx)
        if info is None:
            out.append(e)
            continue
        pid, _side = info
        if pid in emitted_pairs:
            continue
        emitted_pairs.add(pid)
        slot = pair_slots[pid]
        p = slot["pair"]
        le = raw[slot["left"]]
        re_ = raw[slot["right"]]
        is_active = bool(le.get("active") or re_.get("active"))
        is_min = bool(le.get("minimized") and re_.get("minimized"))
        act_side = p.get("active_side") if p.get("active_side") in ("left", "right") else "left"
        if re_.get("active") and not le.get("active"):
            act_side = "right"
        elif le.get("active") and not re_.get("active"):
            act_side = "left"
        out.append({
            "is_pair": True,
            "pair_id": pid,
            "pair": dict(p),
            "ratio": valid_ratio(p.get("ratio", 0.5)),
            "active_side": act_side,
            "left_entry": le,
            "right_entry": re_,
            "members": [le, re_],
            "app_count": 2,
            "app_id": str(le.get("app_id") or ""),
            "title": f"{le.get('title') or 'App'} + {re_.get('title') or 'App'}",
            "active": is_active,
            "minimized": is_min,
            "loading": False,
            "android_pkg": "",
            "thumb_key": pair_thumb_key(pid),
        })
    return out


def total_app_count(cards):
    """Összes app darabszáma az Appváltóban (egy pár 2 appnak számít)."""
    return sum(int(c.get("app_count", 1) or 1) for c in (cards or ()))


def _hex_rgb(hexs, fallback=(23, 34, 47)):
    s = str(hexs or "").lstrip("#")
    if len(s) != 6:
        return fallback
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return fallback


def compose_pair_preview_png(left_path, right_path, out_path, ratio=0.5,
                             width=1280, height=620, div_w=24,
                             bg_hex=_DARK["sheet"], div_hex=_DARK["bar"], pill_hex=_DARK["dim"]):
    """Összerak egy valódi arányú osztott előnézetet két külön ablak-képből (0600, atomi)."""
    if Image is None or not out_path:
        return ""
    if not (left_path and os.path.isfile(left_path)) and not (right_path and os.path.isfile(right_path)):
        return ""
    r = valid_ratio(ratio)
    W, H = max(200, int(width)), max(120, int(height))
    dw = max(4, int(div_w))
    x_div = max(10, min(W - dw - 10, int(round(r * W)) - dw // 2))
    lw = max(10, x_div)
    rw = max(10, W - (x_div + dw))

    canvas = Image.new("RGB", (W, H), _hex_rgb(bg_hex))
    for path, x0, tw in ((left_path, 0, lw), (right_path, x_div + dw, rw)):
        if not path or not os.path.isfile(path):
            continue
        try:
            with Image.open(path) as im:
                src = im.convert("RGB")
                # Arányos kitöltés középre vágással (soha nem nyújtja el az egyik ablakot!)
                sw, sh = src.size
                if sw > 0 and sh > 0:
                    sc = max(tw / float(sw), H / float(sh))
                    nw, nh = max(tw, int(round(sw * sc))), max(H, int(round(sh * sc)))
                    resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
                    cx = max(0, (nw - tw) // 2)
                    cy = max(0, (nh - H) // 2)
                    canvas.paste(resized.crop((cx, cy, cx + tw, cy + H)), (x0, 0))
        except Exception:
            continue

    draw = ImageDraw.Draw(canvas)
    draw.rectangle((x_div, 0, x_div + dw - 1, H - 1), fill=_hex_rgb(div_hex))
    pw = max(4, dw // 4)
    ph = max(24, H // 8)
    px0 = x_div + (dw - pw) // 2
    py0 = (H - ph) // 2
    draw.rounded_rectangle((px0, py0, px0 + pw, py0 + ph), radius=pw // 2, fill=_hex_rgb(pill_hex))

    parent = os.path.dirname(out_path) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".pair.", suffix=".png", dir=parent)
    os.close(fd)
    try:
        canvas.save(tmp, format="PNG", compress_level=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, out_path)
        return out_path
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return ""


def capture_pair_thumb(pair, width=1280, height=620, div_w=24, bg_hex=_DARK["sheet"],
                       div_hex=_DARK["bar"], pill_hex=_DARK["dim"], prefer_windows=False,
                       capture_win_fn=None):
    """Elmenti az osztott nézet takaróképét a meglévő előnézet-tárba (0600).

    `prefer_windows=True` esetén (pl. 3. app indításakor, amikor az indítókép már
    takarhatja a képernyőt!) a két ablak SAJÁT pufferéből (`capture_toplevel_png` /
    gyorsítótárazott előnézet) állítja össze a képet, így sosem kerül rá idegen takarás.
    """
    if not isinstance(pair, dict) or not pair.get("id"):
        return ""
    if capture_win_fn is None and (os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY")):
        return ""
    pid = str(pair["id"])
    k = pair_thumb_key(pid)
    out = pth_thumbs.thumb_path(k)
    if not out:
        return ""
    parent = os.path.dirname(out) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass

    def _compose_from_members():
        paths = []
        for side in ("left", "right"):
            ref = pair.get(side) or {}
            aid = str(ref.get("app_id") or "").strip()
            ident = str(ref.get("identifier") or "").strip()
            mk = pth_thumbs.thumb_key(app_id=aid, identifier=ident)
            mp = pth_thumbs.get_thumb_path(mk) if mk else ""
            if not mp and mk and callable(capture_win_fn):
                mp = capture_win_fn(mk, aid, ident) or ""
            elif not mp and mk and os.environ.get("WAYLAND_DISPLAY"):
                mp = pth_thumbs.capture_window(mk, app_id=aid, identifier=ident, is_active=False) or ""
            if not mp and aid:
                pk_plain = pth_thumbs.thumb_key(app_id=aid)
                mp = pth_thumbs.get_thumb_path(pk_plain) or ""
            paths.append(mp)
        return compose_pair_preview_png(
            paths[0],
            paths[1],
            out,
            ratio=pair.get("ratio", 0.5),
            width=width,
            height=height,
            div_w=div_w,
            bg_hex=bg_hex,
            div_hex=div_hex,
            pill_hex=pill_hex,
        )

    if prefer_windows:
        return _compose_from_members()

    # 1. Valódi élő képernyőrészlet az alsó sáv fölött (mindkét ablak + elválasztó pontosan!)
    fd, tmp = tempfile.mkstemp(prefix=".pair-cap.", suffix=".png", dir=parent)
    os.close(fd)
    try:
        geom = f"0,0 {max(200, int(width))}x{max(120, int(height))}"
        r = subprocess.run(  # noqa: S603  # fix grim parancslista
            ["grim", "-g", geom, "-s", "0.75", "-l", "1", tmp],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=1.5,
        )
        if r.returncode == 0 and not pth_thumbs.is_blank_png(tmp):
            os.chmod(tmp, 0o600)
            os.replace(tmp, out)
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass

    # 2. Tartalék: két külön ablak-bélyegkép összeillesztése valódi arányban
    return _compose_from_members()


def splitter_script_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "splitter.py")


def request_splitter_detach(wait_s=0.45, pair_id=None, send_fn=None, is_running_fn=None, running_pair_fn=None):
    """Szándékos leválasztás: az osztó kilép anélkül, hogy felbontaná a párt.

    Ha `pair_id` adott (A2), CSAK akkor állítja le a futó osztót, ha az tényleg
    ahhoz a párhoz tartozik (különben másik pár élő osztója érintetlen marad!).
    """
    want_pid = str(pair_id or "").strip() if pair_id is not None else ""
    try:
        import splitter as pth_splitter
        running_fn = is_running_fn or pth_splitter.is_running
        if not running_fn():
            return False
        if want_pid:
            cur_pid = (running_pair_fn or read_running_pair_id)()
            if cur_pid and cur_pid != want_pid:
                return False
        payload = {"cmd": "detach"}
        if want_pid:
            payload["pair_id"] = want_pid
        if send_fn is not None:
            send_fn(payload)
        else:
            pth_splitter._send_request(payload)
        end = time.monotonic() + max(0.0, float(wait_s))
        while time.monotonic() < end:
            if not running_fn():
                return True
            if want_pid:
                cur_after = (running_pair_fn or read_running_pair_id)()
                if cur_after and cur_after != want_pid:
                    return False
            time.sleep(0.02)
        return not running_fn()
    except Exception:
        return False


def wait_splitter_ready(pair_id, since_ts=0.0, timeout_s=1.4):
    """Megvárja, míg az osztó beállította a visszaállított pár két ablakát és az elválasztót."""
    pid = str(pair_id or "").strip()
    p = ready_path()
    end = time.monotonic() + max(0.1, float(timeout_s))
    while time.monotonic() < end:
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and str(d.get("pair_id") or "") == pid:
                if float(d.get("ts") or 0.0) >= float(since_ts or 0.0):
                    return True
        except (OSError, ValueError):
            pass
        time.sleep(0.03)
    return False


def mark_splitter_ready(pair_id):
    p = ready_path()
    try:
        os.makedirs(os.path.dirname(p) or ".", mode=0o700, exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pair_id": str(pair_id or ""), "ts": time.time()}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except OSError:
        pass


def restore_pair(pair_id, wait_ready=True, timeout_s=1.1):
    """Visszaállít egy lerakott párt (ugyanarra az oldalra, arányra és elválasztóval, aktív fókuszban)."""
    pairs = load_pairs()
    pair = find_pair_by_id(pairs, pair_id)
    if pair is None:
        return False
    if os.environ.get("PTH_TEST"):
        update_pair(pair_id, minimized=False, fullscreen_side=None)
        return True
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False

    t0 = time.time()
    update_pair(pair_id, minimized=False, fullscreen_side=None)

    # Ha már fut osztó, közvetlenül kérjük a restore-t (0 ms GTK indulási költség!)
    try:
        import splitter as pth_splitter
        if pth_splitter.is_running():
            pth_splitter._send_request({"cmd": "restore", "pair_id": str(pair_id)})
            if wait_ready:
                wait_splitter_ready(pair_id, since_ts=t0, timeout_s=timeout_s)
            return True
    except Exception:
        pass

    # Párhuzamosan elindítjuk az osztót, amíg a Wayland kapcsolat felébreszti a két ablakot
    l_ref = member_ref(pair, "left")
    r_ref = member_ref(pair, "right")
    act_s = pair.get("active_side") if pair.get("active_side") in ("left", "right") else "left"
    try:
        proc = subprocess.Popen(  # noqa: S603  # fix saját szkript
            ["python3", splitter_script_path(), "restore", str(pair_id)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    if proc is None:
        return False
    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=1.0)
        l_hid = pth_toplevels.find_handle_by_ref(cli, l_ref, strict_identifier=True)
        r_hid = pth_toplevels.find_handle_by_ref(cli, r_ref, strict_identifier=True)
        if l_hid is None or r_hid is None or l_hid == r_hid:
            remove_pair(pair_id)
            return False
        other_hid = r_hid if act_s == "left" else l_hid
        act_hid = l_hid if act_s == "left" else r_hid
        cli.activate(other_hid, timeout=0.4)
        cli.activate(act_hid, timeout=0.4)
    except OSError:
        pass
    finally:
        cli.close_conn()
    if wait_ready:
        wait_splitter_ready(pair_id, since_ts=t0, timeout_s=timeout_s)
    return True


def minimize_pair(pair_id):
    """Szándékosan együtt lerakja a pár két ablakát, az osztó leválasztásával (a pár megmarad)."""
    pair = find_pair_by_id(load_pairs(), pair_id)
    if pair is None:
        return False
    update_pair(pair_id, minimized=True)
    request_splitter_detach(wait_s=0.35, pair_id=pair_id)
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return True
    l_ref = member_ref(pair, "left")
    r_ref = member_ref(pair, "right")
    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        for ref in (l_ref, r_ref):
            hid = pth_toplevels.find_handle_by_ref(cli, ref, strict_identifier=True)
            if hid is not None:
                cli.minimize(hid)
    except OSError:
        pass
    finally:
        cli.close_conn()
    return True


def unpair(pair_id, maximize_both=True):
    """Szétválasztás: a pár megszűnik, az osztó (csak ha ehhez a párhoz tartozik) kilép, mindkét ablak teljes méretű."""
    removed = remove_pair(pair_id, delete_thumb=True)
    if removed is None:
        return False
    request_splitter_detach(wait_s=0.35, pair_id=pair_id)
    if not maximize_both or os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return True
    l_ref = member_ref(removed, "left")
    r_ref = member_ref(removed, "right")
    act_s = removed.get("active_side") if removed.get("active_side") in ("left", "right") else "left"
    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        for ref in (r_ref, l_ref) if act_s == "left" else (l_ref, r_ref):
            hid = pth_toplevels.find_handle_by_ref(cli, ref, strict_identifier=True)
            if hid is not None:
                cli.set_maximized(hid, on=True)
                cli.activate(hid)
    except OSError:
        pass
    finally:
        cli.close_conn()
    return True


def close_pair(pair_id):
    """Bezárja a pár mindkét ablakát és azonnal törli a párt + az összes (azonosítós is) előnézetét."""
    removed = remove_pair(pair_id, delete_thumb=True)
    if removed is None:
        return False
    request_splitter_detach(wait_s=0.35, pair_id=pair_id)
    l_ref = member_ref(removed, "left")
    r_ref = member_ref(removed, "right")
    for ref in (l_ref, r_ref):
        pth_thumbs.delete_window_thumbs(ref, also_plain=True)
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return True
    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        for ref in (l_ref, r_ref):
            hid = pth_toplevels.find_handle_by_ref(cli, ref, strict_identifier=True)
            if hid is not None:
                cli.close_handle(hid)
    except OSError:
        pass
    finally:
        cli.close_conn()
    return True


def cleanup_on_launcher_start(windows=None):
    """Újraindítás után a pár nem marad meg, és a korábban félméretben maradt ablakokat teljes méretre állítja."""
    old_pairs = clear_all(delete_thumbs=True)
    if not old_pairs or os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return len(old_pairs)
    request_splitter_detach(wait_s=0.2)
    refs = []
    for p in old_pairs:
        refs.append(member_ref(p, "left"))
        refs.append(member_ref(p, "right"))
    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=1.2)
        for ref in refs:
            hid = pth_toplevels.find_handle_by_ref(cli, ref, strict_identifier=True)
            if hid is not None:
                h = cli.handles.get(hid) or {}
                if not h.get("maximized") and not h.get("fullscreen"):
                    cli.set_maximized(hid, on=True)
    except OSError:
        pass
    finally:
        cli.close_conn()
    return len(old_pairs)
