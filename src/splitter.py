#!/usr/bin/env python3
"""Pi5 Touch Home – osztó két ablak között (félképernyő érintésre).

A fejléc ▭ gombja (`splitter.py split`) az aktív ablakot balra, a másik nyitott ablakot
jobbra teszi, közéjük pedig egy húzható osztót. Húzás után az osztó 30 / 50 / 70%-ra
pattan, duplakoppra a két ablak helyet cserél. Ha valamelyik ablak bezárul, kicsinyítik,
teljes méretre vagy teljes képernyőre vált, az osztó eltűnik.

A mozgást a felület adja (`window_motion.py`): az osztó a csövén szól neki, az a két ablakot is a helyére teszi, és
`placed` kéréssel jelez vissza, hogy már csak az osztó helye hiányzik. Ha a felület nem fut, minden azonnal vált.

Megvalósítás: a labwc-nek nincs külső ablakmozgató felülete, ezért a display.py által
generált rejtett billentyűparancsok (`split_keybinds_xml`: MoveTo + ResizeTo a fókuszban
lévő ablakra) végzik az elhelyezést; az osztó egy fejléc nélküli GTK3 ablak, amit szintén
billentyűparancs tesz a helyére (a Pi-n nincs gtk-layer-shell typelib). Üresjáratban 0% CPU:
a Wayland eseményeket a GLib főhurka figyeli, időzítő nincs.

Parancsok:
  splitter.py split          osztás az aktív ablakkal (fut már: az aktív pár cseréje / új pár)
  splitter.py set 30|50|70   az osztó helye (tesztekhez és billentyűhöz)
  splitter.py restore ID [placed]   egy tárolt pár; `placed`: a két ablak már a helyén áll
"""
import json
import os
import signal
import subprocess
import sys
import time

import toplevels as pth_toplevels
import window_pairs as pth_pairs

SPLIT_APP_ID = "io.pi5touchhome.Splitter"
RATIOS = (0.3, 0.5, 0.7)
# Rejtett billentyűparancsok: logo + ctrl + alt + szám (bal 1-3, jobb 4-6, osztó 7-9)
KEY_MODS = ("W-C-A-", ["-M", "logo", "-M", "ctrl", "-M", "alt"], ["-m", "alt", "-m", "ctrl", "-m", "logo"])
DIV_DP = 24
UI_WAIT_MS = 400        # ha a felület ennyi idő alatt nem válaszol, az osztó maga vált


def _rt_dir():
    rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rdir, "pi5-touch-home")


def log(msg):
    p = os.path.join(os.path.expanduser("~"), ".cache/pi5-touch-home/splitter.log")
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.exists(p) and os.path.getsize(p) > 64 * 1024:
            os.replace(p, p + ".1")
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%F %T ") + msg + "\n")
    except OSError:
        pass


def pid_path():
    return os.path.join(_rt_dir(), "splitter.pid")


def placed_path():
    return os.path.join(_rt_dir(), "splitter.placed")


def mark_placed(pair_id):
    """A felület jelzi az induló osztónak, hogy a pár két ablaka a helyén áll; üres `pair_id`: még nem."""
    try:
        with open(placed_path(), "w", encoding="utf-8") as f:
            f.write(pair_id)
    except OSError:
        pass


def wait_placed(pair_id, timeout_s=1.0):
    """Az osztó addig nem nyúl a fókuszhoz, amíg a felület rendezi az ablakokat. Hamis, ha az nem végzett."""
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        try:
            with open(placed_path(), encoding="utf-8") as f:
                if f.read() == pair_id:
                    return True
        except OSError:
            pass
        time.sleep(0.01)
    return False


def req_path():
    return os.path.join(_rt_dir(), "splitter.req")


DIALOG_APP_ID_PREFIXES = (
    "xdg-desktop-portal",
    "org.freedesktop.impl.portal",
    "org.gnome.shell.portal",
    "polkit",
    "org.gnome.polkit",
    "gcr-prompter",
    "pinentry",
    "zenity",
    "kdialog",
    "lxqt-sudo",
    "ssh-askpass",
    "org.gnome.keyring",
)


def halves_path():
    return os.path.join(_rt_dir(), "split-halves.json")


def read_halves(path=None):
    p = path or halves_path()
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_halves(data, path=None):
    p = path or halves_path()
    try:
        os.makedirs(os.path.dirname(p) or ".", mode=0o700, exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data or {}, f)
        os.replace(tmp, p)
    except OSError:
        pass


def is_half(identifier, path=None):
    """Igaz, ha ezt az ablakot mi tettük félre (osztó nélkül)."""
    return f"ext:{identifier}" in read_halves(path)


def forget_half(identifier, path=None):
    """A teljes méretre váltott ablak már nem fél: később kis ablakként ne kerüljön párba."""
    halves = read_halves(path)
    if halves.pop(f"ext:{identifier}", None) is not None:
        write_halves(halves, path)


def clear_halves(path=None):
    p = path or halves_path()
    try:
        os.remove(p)
    except OSError:
        pass


# ---------------- Tiszta függvények (unittesztelhetők) ----------------
def nearest_ratio(x, width):
    """Az osztó x helyéhez legközelebbi bepattanási arány."""
    if width <= 0:
        return 0.5
    f = float(x) / float(width)
    return min(RATIOS, key=lambda r: abs(r - f))


def key_for(side, ratio):
    """A bal / jobb / osztó elhelyezés billentyűje egy arányhoz (pl. ("left", 0.3) → "1")."""
    base = {"left": 0, "right": 3, "div": 6}[side]
    return str(base + RATIOS.index(ratio) + 1)


def placement_steps(handles, a, b, div, ratio, focus_id=None):
    """Az osztott elhelyezés (hid, billentyű, szünet_ms) lépései; az utolsó lépés fókuszál."""
    del handles
    steps = []
    for hid, side in ((a, "left"), (b, "right"), (div, "div")):
        if hid is not None:
            steps.append((hid, key_for(side, ratio), 80))
    target_focus = focus_id if focus_id in (a, b) else a
    return steps + [(target_focus, None, 0)]


def layout(width, height, dock_h, bar_h, border, div_w):
    """Képpont-geometria arányonként: {ratio: {"left": (x, y, w, h), "right": …, "div": …}}.
    A bal / jobb w, h a tartalom mérete (a labwc ResizeTo a tartalmat méretezi); a fejléc
    és a keret a tartalom fölé / köré kerül."""
    usable_h = max(200, int(height) - int(dock_h))
    out = {}
    for r in RATIOS:
        x_div = int(round(r * width)) - div_w // 2
        right_x = x_div + div_w
        ch = max(120, usable_h - bar_h - 2 * border)
        out[r] = {
            "left": (0, 0, max(120, x_div - 2 * border), ch),
            "right": (right_x, 0, max(120, int(width) - right_x - 2 * border), ch),
            "div": (x_div, 0, div_w, usable_h),
        }
    return out


def resize_xml(w, h, bar_h, border, bare_w=None):
    """A méretezés, hogy az ablak a keretével együtt pontosan kitöltse a helyét. w, h: a labwc-
    fejléces ablak tartalma; bare_w: a keret nélküli ablak szélessége (alap: w + a két keret).

    A saját fejlécet rajzoló appok (GNOME: Fájlok, Szövegszerkesztő, Számológép) körül nincs
    labwc-fejléc és -keret, náluk ezek helyét is a tartalom kapja; ezt a labwc a billentyű
    lenyomásakor, ablakonként dönti el.
    """
    def act(ww, hh):
        return f'<action name="ResizeTo" width="{ww}" height="{hh}" />'
    return (
        '      <action name="If">\n'
        '        <query decoration="none" />\n'
        f'        <then>{act(w + 2 * border if bare_w is None else bare_w, h + bar_h + 2 * border)}</then>\n'
        '        <else>\n'
        '          <action name="If">\n'
        '            <query decoration="border" />\n'
        f'            <then>{act(w, h + bar_h)}</then>\n'
        f'            <else>{act(w, h)}</else>\n'
        '          </action>\n'
        '        </else>\n'
        '      </action>\n'
    )


def keybinds_xml(width, height, dock_h, bar_h, border, div_w):
    """labwc <keybind> blokkok az osztó elhelyezéséhez (a fókuszban lévő ablakra hatnak)."""
    parts = []
    for r, geo in layout(width, height, dock_h, bar_h, border, div_w).items():
        for side in ("left", "right", "div"):
            x, y, w, h = geo[side]
            size = (f'      <action name="ResizeTo" width="{w}" height="{h}" />\n' if side == "div"
                    else resize_xml(w, h, bar_h, border))
            # régióban az ablak megőrzi a saját kisebb méretét (small_window.py)
            free = ('<action name="UnMaximize" />' if side == "div"
                    else f'<action name="SnapToRegion" region="pth-{side}-{round(r * 100)}" />')
            parts.append(
                f'    <keybind key="{KEY_MODS[0]}{key_for(side, r)}" overrideInhibition="yes">\n'
                f'      {free}\n'
                f'{size}'
                f'      <action name="MoveTo" x="{x}" y="{y}" />\n'
                '    </keybind>'
            )
    return "\n".join(parts)


def _notify_android_unavailable():
    """Értesítést küld a Launchernek, hogy fix Android-ablaknál az osztott nézet nem elérhető."""
    try:
        import toast as pth_toast
        return bool(pth_toast.show_remote(pth_toast.ANDROID_FIXED_UNAVAILABLE_MSG))
    except Exception:
        return False


def pick_partner(windows, active_id, allow_android=False):
    """A pár másik tagja: a legutóbb megnyílt, nem kicsinyített másik Linux/böngésző ablak."""
    cands = [w for w in windows
             if w.get("id") != active_id and not w.get("minimized")
             and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
             and w.get("app_id") != SPLIT_APP_ID
             and (allow_android or not pth_toplevels.is_android_app_id(w.get("app_id")))]
    return cands[-1] if cands else None


def broken_pair(handles, a_id, b_id):
    """Igaz, ha a pár már nem áll fenn (eltűnt, kicsinyítették, teljes méret / képernyő)."""
    for hid in (a_id, b_id):
        h = handles.get(hid)
        if not h or h.get("minimized") or h.get("maximized") or h.get("fullscreen"):
            return True
    return False


def is_dialog_window(handles, hid, a_id=None, b_id=None):
    """Igaz, ha az ablak rendszer-kérdésablak vagy a pár egyik tagjának párbeszédablaka."""
    h = handles.get(hid) if isinstance(handles, dict) else None
    if not isinstance(h, dict):
        return False
    aid = str(h.get("app_id") or "").strip().lower()
    if any(aid == p or aid.startswith(p) for p in DIALOG_APP_ID_PREFIXES):
        return True
    ttl = str(h.get("title") or "").strip().lower()
    if ttl and any(k in ttl for k in ("hitelesítés", "jelszó", "authentication", "password", "engedély")):
        return True
    # Szülő-gyermek lánc: ha a pár egyik tagja a szülő, ez a pár saját párbeszédablaka
    cur = h.get("parent")
    seen = {hid}
    for _ in range(8):
        if not cur or cur in seen:
            break
        if cur in (a_id, b_id):
            return True
        seen.add(cur)
        ph = handles.get(cur)
        cur = ph.get("parent") if isinstance(ph, dict) else None
    return False


def third_app_active(handles, a_id, b_id):
    """Az aktív app-ablak app_id-je, ha az nem a pár tagja és nem párbeszédablak."""
    for hid, h in handles.items():
        if not h.get("active") or hid in (a_id, b_id):
            continue
        aid = h.get("app_id") or ""
        if aid == SPLIT_APP_ID or pth_toplevels.is_ignored_window(aid, h.get("title")):
            continue
        if is_dialog_window(handles, hid, a_id, b_id):
            continue
        return aid or "?"
    return None


def _half_key(ref):
    """Stabil kulcs egy félre tett ablakhoz (elsősorban ext-foreign-toplevel identifier)."""
    ident = str((ref or {}).get("identifier") or "").strip()
    if ident:
        return f"ext:{ident}"
    aid = str((ref or {}).get("app_id") or "").strip().lower()
    ttl = str((ref or {}).get("title") or "").strip()
    return f"win:{aid}:{ttl}" if aid else ""


def record_half_and_pick_pair(windows, active_ref, side, saved_halves=None, now=None):
    """Rögzít egy félre tett Linux ablakot STABIL azonosítóval; ha a másik oldalon is van élő, párt ad.

    `active_ref`: dict (`{"identifier", "app_id", "title"}` vagy teljes ablak-dict) – wlr objektum-ID
    sosem kerül mentésre vagy összehasonlításra a `split-halves.json`-ban.
    Visszaadja: ((left_ref, right_ref) vagy None, frissített_halves_dict).
    """
    t = time.time() if now is None else float(now)
    side = "right" if side == "right" else "left"
    other_side = "left" if side == "right" else "right"
    live = []
    for w in (windows or ()):
        aid = str(w.get("app_id") or "")
        if aid == SPLIT_APP_ID or pth_toplevels.is_ignored_window(aid, w.get("title")):
            continue
        if pth_toplevels.is_android_app_id(aid):
            continue
        if w.get("minimized") or w.get("maximized") or w.get("fullscreen"):
            continue
        live.append(w)

    def _find_live(ref_dict):
        for w in live:
            if pth_toplevels.ref_matches_window(ref_dict, w, strict_identifier=True):
                return w
        return None

    act_ref = pth_toplevels.stable_ref(active_ref) if isinstance(active_ref, dict) else {"identifier": "", "app_id": "", "title": ""}
    if not act_ref.get("identifier") and not act_ref.get("app_id"):
        return None, (dict(saved_halves) if isinstance(saved_halves, dict) else {})
    act_key = _half_key(act_ref)

    old = saved_halves if isinstance(saved_halves, dict) else {}
    cleaned = {}
    for _k, v in old.items():
        if not isinstance(v, dict) or v.get("side") not in ("left", "right"):
            continue
        v_ref = pth_toplevels.stable_ref(v)
        if not v_ref.get("identifier") and not v_ref.get("app_id"):
            continue
        matched = _find_live(v_ref)
        if matched is not None:
            m_ref = pth_toplevels.stable_ref(matched)
            mk = _half_key(m_ref)
            if mk:
                cleaned[mk] = {
                    "identifier": m_ref["identifier"],
                    "app_id": m_ref["app_id"],
                    "title": m_ref["title"],
                    "side": v["side"],
                    "ts": float(v.get("ts", 0.0)),
                }

    act_live = _find_live(act_ref)
    if act_live is not None:
        act_ref = pth_toplevels.stable_ref(act_live)
        act_key = _half_key(act_ref)
    cleaned[act_key] = {
        "identifier": act_ref["identifier"],
        "app_id": act_ref["app_id"],
        "title": act_ref["title"],
        "side": side,
        "ts": t,
    }
    # Ha korábban már volt másik ablak az ellenkező oldalon, kész a pár!
    cands = [
        (float(v.get("ts", 0.0)), k, pth_toplevels.stable_ref(v))
        for k, v in cleaned.items()
        if k != act_key and v.get("side") == other_side
    ]
    if not cands:
        return None, cleaned
    cands.sort(key=lambda x: x[0], reverse=True)
    other_ref = cands[0][2]
    pair = (act_ref, other_ref) if side == "left" else (other_ref, act_ref)
    return pair, cleaned


# ---------------- Futó példány ----------------
def _pid_is_splitter(pid):
    """Igaz, ha a PID ténylegesen a splitter.py folyamathoz tartozik (újrahasznosított PID ellen)."""
    proc_cmd = f"/proc/{pid}/cmdline"
    if not os.path.exists("/proc"):
        return True
    try:
        with open(proc_cmd, "rb") as f:
            raw = f.read()
        return b"splitter.py" in raw
    except OSError:
        return False


def _running_pid():
    try:
        with open(pid_path(), encoding="utf-8") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        if not _pid_is_splitter(pid):
            return None
        return pid
    except (OSError, ValueError):
        return None


def is_running():
    return _running_pid() is not None


def stop_if_running(wait_s=0.5):
    """Leállítja a futó osztót (ha van), pl. álló/teljes képernyős váltás előtt."""
    pid = _running_pid()
    if pid is None:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    end = time.monotonic() + max(0.0, float(wait_s))
    while time.monotonic() < end:
        if _running_pid() is None:
            return True
        time.sleep(0.03)
    return _running_pid() is None


def _send_request(req):
    pid = _running_pid()
    if pid is None:
        return False
    os.makedirs(_rt_dir(), mode=0o700, exist_ok=True)
    with open(req_path(), "w", encoding="utf-8") as f:
        json.dump(req, f)
    os.kill(pid, signal.SIGUSR1)
    return True


def recolor(place=False):
    """A futó osztó átveszi a mostani témát és kiemelőszínt. `place`: a labwc újratöltése után, amikor a két ablak a
    régiójára ugrik vissza, a pontos helyüket is."""
    try:
        return _send_request({"cmd": "place" if place else "colors"})
    except OSError:
        return False


def press_key(key, sleep_ms=12):
    try:
        subprocess.run(["wtype", "-s", str(max(5, int(sleep_ms)))] + KEY_MODS[1] + ["-k", key] + KEY_MODS[2],  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                       timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def place_single_half(side=None):
    """Egy Linux/böngésző ablak elhelyezése bal vagy jobb félre; ha a másik oldalon is van, osztóval."""
    if side not in ("left", "right"):
        side = "left"
    cli = pth_toplevels.WaylandToplevelClient()
    try:
        cli.connect(timeout=2.0)
    except OSError:
        return 1
    try:
        snap = cli.snapshot()
        act = pth_toplevels.active_window(snap)
        if not act:
            return 0
        aid = act.get("app_id") or ""
        if pth_toplevels.is_android_app_id(aid):
            _notify_android_unavailable()
            return 0
        act_ref = pth_toplevels.stable_ref(act)
        if is_running():
            _send_request({"cmd": "half", "side": side, "ref": act_ref})
            return 0
        pair_refs, updated = record_half_and_pick_pair(snap, act_ref, side, read_halves())
        write_halves(updated)
        if pair_refs is not None:
            left_ref, right_ref = pair_refs
            return _launch_splitter_gtk(initial_pair_refs=(left_ref, right_ref), initial_focus_ref=act_ref)
        cli.activate(act["id"])
        time.sleep(0.12)
        press_key(key_for(side, 0.5))
        return 0
    finally:
        cli.close_conn()


class Splitter:
    def __init__(self, Gtk, GLib, Gdk, design, theme, initial_pair_refs=None,
                 initial_focus_ref=None, restore_pair_id=None, placed=False):
        self.Gtk, self.GLib, self.Gdk = Gtk, GLib, Gdk
        self.cli = pth_toplevels.WaylandToplevelClient()
        self.cli.connect(timeout=2.0)
        self.a = self.b = None
        self.last_active = None
        self._initial_pair_refs = initial_pair_refs
        self._initial_focus_ref = initial_focus_ref
        self._restore_pair_id = str(restore_pair_id or "").strip() or None
        self.pair_id = None
        self._placed = placed
        self._div_at = None     # az osztó mostani aránya
        self._asked = 0
        self._detached = False
        self.ratio = 0.5
        self.busy = True
        self.dragging = False
        self.press_x = None
        self.last_tap = 0.0
        self.area, self.design = None, design
        self.paint_colors(theme)
        scale = float(os.environ.get("PTH_UI_SCALE") or 0) or None
        disp = Gdk.Display.get_default()
        mon_obj = disp.get_monitor(0) if disp is not None else None
        if mon_obj is not None:
            mon = mon_obj.get_geometry()
            self.W, self.H = mon.width, mon.height
        else:
            self.W, self.H = 1280, 720
        if scale is None:
            scale = round(self.W / 1920.0, 4)
        self.div_w = design.dp(DIV_DP, scale)
        self.pill_w = design.dp(6, scale)
        self.pill_h = design.dp(72, scale)

    def paint_colors(self, theme):
        pal = self.design.palette(theme)
        self.col_bg, self.col_pill, self.col_drag = pal["bar"], pal["dim"], pal["on"]
        if self.area is not None:
            self.area.queue_draw()

    def _active_side(self):
        return "right" if self.last_active == self.b else "left"

    def _sync_pair_record(self, ratio=None, create_if_needed=True):
        """Szinkronizálja a futó osztott nézetet a közös `window_pairs` nyilvántartással."""
        if self._detached or self.a is None or self.b is None:
            return
        ha = self.cli.handles.get(self.a)
        hb = self.cli.handles.get(self.b)
        if not ha or not hb:
            return
        if not pth_pairs.is_pairable_window(ha) or not pth_pairs.is_pairable_window(hb):
            return
        r = self.ratio if ratio is None else ratio
        act_s = self._active_side()
        if self.pair_id:
            pth_pairs.write_running_pair_id(self.pair_id)
            updated = pth_pairs.update_pair(
                self.pair_id,
                ratio=r,
                active_side=act_s,
                minimized=False,
                fullscreen_side=None,
                left_win=ha,
                right_win=hb,
            )
            if updated is not None:
                return
        if create_if_needed:
            p = pth_pairs.upsert_pair(ha, hb, ratio=r, active_side=act_s, minimized=False)
            if p is not None:
                self.pair_id = p["id"]
                pth_pairs.write_running_pair_id(self.pair_id)

    def _track_last_active(self):
        prev = self.last_active
        for hid in (self.a, self.b):
            h = self.cli.handles.get(hid) if hid is not None else None
            if h and h.get("active"):
                self.last_active = hid
                break
        if self.pair_id and not self._detached and self.last_active != prev and self.last_active in (self.a, self.b):
            pth_pairs.update_pair(self.pair_id, active_side=self._active_side())

    def restore_focus(self):
        """Visszaadja a fókuszt arra az osztott appra, amelyik érintés/húzás előtt aktív volt."""
        target = self.last_active if self.last_active in (self.a, self.b) else self.a
        if target in self.cli.handles:
            try:
                self.cli.activate(target)
            except OSError:
                pass

    # --- Wayland ---
    def pump(self, *_):
        try:
            self.cli.pump_nonblocking()
        except OSError:
            self.quit()
            return False
        if self.cli.finished:
            self.quit()
            return False
        self._track_last_active()
        if not self.busy and broken_pair(self.cli.handles, self.a, self.b):
            ha = self.cli.handles.get(self.a)
            hb = self.cli.handles.get(self.b)
            # 1. Teljes képernyő (pl. videó): a pár felfüggesztve marad, kilépéskor visszaáll!
            if ha and hb and (ha.get("fullscreen") or hb.get("fullscreen")):
                fs_side = "left" if ha.get("fullscreen") else "right"
                if self.pair_id:
                    pth_pairs.update_pair(self.pair_id, fullscreen_side=fs_side, active_side=self._active_side())
                log(f"teljes képernyő ({fs_side}), az osztó leválik, a pár megmarad")
                self._detached = True
                self.quit()
                return False
            # 2. Szándékos közös lerakás: a pár már minimized=True állapotban van
            if self.pair_id:
                stored = pth_pairs.find_pair_by_id(pth_pairs.load_pairs(), self.pair_id)
                if stored is not None and stored.get("minimized"):
                    log("szándékos lerakás, az osztó leválik, a pár megmarad")
                    self._detached = True
                    self.quit()
                    return False
            # 3. Egyik ablak bezárult, összeomlott vagy lekerült: a pár megszűnik, a másik teljes méretű lesz és elöl marad
            log("a pár megszűnt: " + repr([ha, hb]))
            left = [h for h in (ha, hb) if h and not h.get("minimized")]
            survivor = left[0] if len(left) == 1 and not left[0].get("maximized") else None
            if survivor and pth_toplevels.ask_ui(f"alone {survivor.get('identifier')}"):
                self.quit()         # a felület növeli meg, a mostani helyéről
                return False
            if self.pair_id:
                pth_pairs.remove_pair(self.pair_id)
                self.pair_id = None
            if survivor:
                try:
                    self.cli.set_maximized(survivor["id"], on=True)
                    self.cli.activate(survivor["id"])
                except OSError:
                    pass
            self.quit()
            return False
        if not self.busy:
            other = third_app_active(self.cli.handles, self.a, self.b)
            if other:
                # 3. app előtérbe került: a pár együtt háttérbe kerül és megmarad
                if self.pair_id:
                    pth_pairs.update_pair(self.pair_id, minimized=True, active_side=self._active_side())
                log("másik app került előtérbe, a pár megmarad a háttérben: " + str(other))
                self._detached = True
                self.quit()
                return False
        return True

    def handle_of(self, app_id):
        for hid, h in self.cli.handles.items():
            if h.get("ready") and h.get("app_id") == app_id:
                return hid
        return None

    def activate(self, hid):
        if hid in self.cli.handles:
            self.cli.activate(hid)
            time.sleep(0.12)

    def apply(self, ratio, fast=False, placed=False):
        """Elhelyezi a bal / jobb ablakot és az osztót; a végén az előtte aktív app marad fókuszban.
        A `mark_splitter_ready` (A3) közvetlenül az utolsó lépés után (40 ms) megtörténik,
        a `700 ms`-os védelem csak a `self.busy` állapotra vonatkozik. `placed`: a két ablakot a felület már a
        helyére tette, csak az osztó hiányzik."""
        self._answered()
        self.busy = True
        self._fast_place = bool(fast)
        self.ratio = ratio
        self._sync_pair_record(ratio=ratio, create_if_needed=True)
        div = self.handle_of(SPLIT_APP_ID)
        focus_id = self.last_active if self.last_active in (self.a, self.b) else self.a
        log(f"elhelyezés {int(ratio * 100)}%: bal={self.a} jobb={self.b} osztó={div} fókusz={focus_id} pár={self.pair_id}")
        self._steps = placement_steps(self.cli.handles, self.a, self.b, div, ratio, focus_id=focus_id)
        if fast:
            self._steps = [(h, k, 20 if k else 0) for h, k, _p in self._steps]
        if placed:
            self._steps = [s for s in self._steps if s[0] == div or s[1] is None] if self._div_at != ratio else []
        self._div_at = ratio
        self._step()

    def _step(self):
        if not self._steps:
            if self.area is not None:
                self.area.queue_draw()
            # A3: a takarás levétele ne várja meg a 700 ms-os busy-védőt, csak 1-2 képkockát (~40 ms)
            if self.pair_id and not self._detached:
                self.GLib.timeout_add(40, self._signal_ready)
            # a labwc állapotváltozásai (unmaximize) beérkeznek, csak utána figyelünk a párra
            self.GLib.timeout_add(700, self._settle)
            return False
        hid, key, pause_ms = self._steps.pop(0)
        if hid in self.cli.handles:
            self.cli.activate(hid, timeout=0.35)
        if key:
            pre_ms = 35 if getattr(self, "_fast_place", False) else 70
            self.GLib.timeout_add(pre_ms, self._send, key, pause_ms)
        else:
            self.GLib.idle_add(self._step)
        return False

    def _signal_ready(self):
        if self.pair_id and not self._detached:
            pth_pairs.mark_splitter_ready(self.pair_id)
            pth_toplevels.ask_ui(f"ready {self.pair_id}")
        return False

    def _send(self, key, pause_ms=40):
        press_key(key, sleep_ms=(10 if getattr(self, "_fast_place", False) else 15))
        self.GLib.timeout_add(pause_ms, self._step)
        return False

    def _settle(self):
        self.pump()
        self.busy = False
        if self.pair_id and not self._detached:
            pth_pairs.mark_splitter_ready(self.pair_id)
        self.pump()
        return False

    def _ask(self, line, plain):
        """A mozgást a felület adja; ha nem fut vagy nem felel, `plain` azonnal vált."""
        self._answered()
        if not pth_toplevels.ask_ui(line):
            plain()
            return

        def _late():
            self._asked = 0
            plain()
            return False
        self._asked = self.GLib.timeout_add(UI_WAIT_MS, _late)

    def _answered(self):
        if self._asked:
            self.GLib.source_remove(self._asked)
            self._asked = 0

    def swap(self):
        self.a, self.b = self.b, self.a
        self._sync_pair_record(ratio=self.ratio, create_if_needed=True)
        self.apply(self.ratio)

    def on_request(self):
        try:
            req = json.load(open(req_path(), encoding="utf-8"))
            os.remove(req_path())
        except (OSError, ValueError):
            req = {"cmd": "split"}
        self._answered()
        self.pump()
        cmd = req.get("cmd")
        if cmd in ("colors", "place"):
            import settings
            cfg = settings.load()
            self.design.use_accent(cfg)
            self.paint_colors(self.design.resolve_current_theme(cfg))
            if cmd == "place" and not self.busy:
                self.apply(self.ratio, fast=True)
            return True
        if cmd == "detach":
            req_pid = str(req.get("pair_id") or "").strip()
            if req_pid and self.pair_id and req_pid != self.pair_id:
                log(f"detach figyelmen kívül hagyva (kért={req_pid}, futó={self.pair_id})")
                return True
            log(f"szándékos leválasztás (pár={self.pair_id})")
            self._detached = True
            self.quit()
            return False
        if cmd == "restore":
            pid = str(req.get("pair_id") or "").strip()
            p = pth_pairs.find_pair_by_id(pth_pairs.load_pairs(), pid)
            if p is not None:
                la = pth_toplevels.find_handle_by_ref(self.cli, pth_pairs.member_ref(p, "left"), strict_identifier=True)
                rb = pth_toplevels.find_handle_by_ref(self.cli, pth_pairs.member_ref(p, "right"), strict_identifier=True)
                if la is not None and rb is not None and la != rb:
                    self.a, self.b = la, rb
                    self.pair_id = p["id"]
                    pth_pairs.write_running_pair_id(self.pair_id)
                    self.ratio = pth_pairs.valid_ratio(p.get("ratio", 0.5))
                    self.last_active = rb if p.get("active_side") == "right" else la
                    self.apply(self.ratio, fast=True, placed=bool(req.get("placed")))
            return True
        if cmd == "swap":
            self.swap()
            return True
        if cmd == "set":
            try:
                r = float(req.get("ratio"))
            except (TypeError, ValueError):
                r = 0.5
            self.apply(min(RATIOS, key=lambda v: abs(v - r)))
        elif cmd == "half":
            side = req.get("side") if req.get("side") in ("left", "right") else "left"
            ref = req.get("ref")
            hid = (
                pth_toplevels.find_handle_by_ref(self.cli, ref, strict_identifier=True)
                if isinstance(ref, dict) else None
            )
            if hid in (self.a, self.b):
                self.last_active = hid
                if (side == "left" and hid != self.a) or (side == "right" and hid != self.b):
                    self.swap()
            elif hid in self.cli.handles:
                self.last_active = hid
                if side == "left":
                    self.a = hid
                else:
                    self.b = hid
                # Új pár jön létre -> a régi ütköző pár megszűnik
                self.pair_id = None
                self.apply(0.5)
        else:
            act = pth_toplevels.active_window(self.cli.snapshot())
            if act and pth_toplevels.is_android_app_id(act.get("app_id")):
                _notify_android_unavailable()
                return True
            if act and act.get("id") in (self.a, self.b):
                self.swap()
            elif act:
                self.last_active = act["id"]
                self.a, self.b = act["id"], self.a
                self.pair_id = None
                self.apply(self.ratio)
        return True

    # --- Felület ---
    def build(self):
        Gtk = self.Gtk
        self.win = Gtk.Window(title="Osztó")
        self.win.set_decorated(False)
        self.win.set_accept_focus(False)
        self.win.set_default_size(self.div_w, max(200, self.H // 2))
        self.win.set_size_request(self.div_w, 120)
        self.area = Gtk.DrawingArea()
        self.area.connect("draw", self.on_draw)
        self.win.add_events(self.Gdk.EventMask.BUTTON_PRESS_MASK | self.Gdk.EventMask.BUTTON_RELEASE_MASK
                            | self.Gdk.EventMask.POINTER_MOTION_MASK)
        self.win.add(self.area)
        # Nyers lenyomás / felengedés (a GTK3 gesztusai a wlr virtuális mutatóval és
        # érintéssel nem mindig adtak duplakoppot): rövid koppintás ×2 = csere, húzás = arány
        self.win.connect("button-press-event", self.on_press)
        self.win.connect("motion-notify-event", self.on_motion)
        self.win.connect("button-release-event", self.on_release)
        self.win.connect("destroy", lambda *_: self.quit())
        self.win.show_all()

    def on_draw(self, widget, cr):
        def rgb(hexs):
            h = hexs.lstrip("#")
            return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        cr.set_source_rgb(*rgb(self.col_bg))
        cr.paint()
        pw, ph = self.pill_w, self.pill_h
        x, y = (w - pw) / 2.0, (h - ph) / 2.0
        r = pw / 2.0
        cr.set_source_rgb(*rgb(self.col_drag if self.dragging else self.col_pill))
        cr.new_sub_path()
        cr.arc(x + r, y + r, r, 3.14159, 0)
        cr.arc(x + r, y + ph - r, r, 0, 3.14159)
        cr.close_path()
        cr.fill()
        return True

    def on_press(self, _w, ev):
        self._track_last_active()
        self.press_x = ev.x
        return True

    def on_motion(self, _w, ev):
        if self.press_x is not None and not self.dragging and abs(ev.x - self.press_x) > self.div_w / 2:
            self.dragging = True
            self.area.queue_draw()
        return True

    def on_release(self, _w, ev):
        if self.press_x is None:
            return True
        dx = ev.x - self.press_x
        self.press_x = None
        self.dragging = False
        if abs(dx) > self.div_w:
            x_div = int(round(self.ratio * self.W)) - self.div_w // 2
            target = nearest_ratio(x_div + ev.x, self.W)
            if target != self.ratio:
                self.area.queue_draw()
                self._ask(f"ratio {target}", lambda: self.apply(target))
                return True
            self.area.queue_draw()
            self.restore_focus()
            return True
        now = time.monotonic()
        if now - self.last_tap < 0.45:
            self.last_tap = 0.0
            self._ask("swap", self.swap)
        else:
            self.last_tap = now
            self.restore_focus()
        return True

    def quit(self, *_):
        clear_halves()
        try:
            if _running_pid() == os.getpid():
                os.remove(pid_path())
                pth_pairs.write_running_pair_id("")
        except OSError:
            pass
        try:
            self.Gtk.main_quit()
        except Exception:
            pass

    def run(self):
        snap = self.cli.snapshot()
        if self._restore_pair_id:
            pair = pth_pairs.find_pair_by_id(pth_pairs.load_pairs(), self._restore_pair_id)
            if pair is None:
                return 0
            la = pth_toplevels.find_handle_by_ref(self.cli, pth_pairs.member_ref(pair, "left"), strict_identifier=True)
            rb = pth_toplevels.find_handle_by_ref(self.cli, pth_pairs.member_ref(pair, "right"), strict_identifier=True)
            if la is None or rb is None or la == rb:
                pth_pairs.remove_pair(self._restore_pair_id)
                return 0
            self.pair_id = pair["id"]
            self.a, self.b = la, rb
            self.ratio = pth_pairs.valid_ratio(pair.get("ratio", 0.5))
            self.last_active = rb if pair.get("active_side") == "right" else la
        elif self._initial_pair_refs is not None:
            left_ref, right_ref = self._initial_pair_refs
            self.a = pth_toplevels.find_handle_by_ref(self.cli, left_ref, strict_identifier=True)
            self.b = pth_toplevels.find_handle_by_ref(self.cli, right_ref, strict_identifier=True)
            if self.a is None or self.b is None or self.a == self.b:
                log(f"a kezdeti pár nem található ezen a kapcsolaton: {left_ref!r} / {right_ref!r}")
                return 0
            f_hid = (
                pth_toplevels.find_handle_by_ref(self.cli, self._initial_focus_ref, strict_identifier=True)
                if isinstance(self._initial_focus_ref, dict) else None
            )
            self.last_active = f_hid if f_hid in (self.a, self.b) else self.a
        else:
            act = pth_toplevels.active_window(snap)
            if not act:
                return 0
            if pth_toplevels.is_android_app_id(act.get("app_id")):
                _notify_android_unavailable()
                return 0
            partner = pick_partner(snap, act["id"])
            if partner is None:
                # Nincs második ablak: egyszerű félképernyő osztó nélkül
                _, updated = record_half_and_pick_pair(snap, act, "left", read_halves())
                write_halves(updated)
                self.activate(act["id"])
                press_key(key_for("left", 0.5))
                return 0
            self.a, self.b = act["id"], partner["id"]
            self.last_active = act["id"]
        os.makedirs(_rt_dir(), mode=0o700, exist_ok=True)
        with open(pid_path(), "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        self.area = None
        if self._placed:            # a megjelenő ablakunk elvenné a fókuszt, amire a felület parancsai hatnak
            self._placed = wait_placed(self._restore_pair_id)
        self.build()
        GLib = self.GLib
        GLib.io_add_watch(self.cli.sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, self.pump)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self.on_request)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda *_: self.quit() or False)

        def first():
            end = time.monotonic() + 2.0
            while self.handle_of(SPLIT_APP_ID) is None and time.monotonic() < end:
                self.cli.pump_nonblocking()
                while self.Gtk.events_pending():
                    self.Gtk.main_iteration_do(False)
                time.sleep(0.015)
            if self._restore_pair_id:
                # Az indulás alatt a párt lerakhatták vagy felbonthatták: akkor nem hozhatja vissza
                now = pth_pairs.find_pair_by_id(pth_pairs.load_pairs(), self._restore_pair_id)
                if now is None or now.get("minimized"):
                    self._detached = True
                    self.quit()
                    return False
                self.ratio = pth_pairs.valid_ratio(now.get("ratio", 0.5))
            self.apply(self.ratio, fast=bool(self._restore_pair_id), placed=self._placed)
            return False
        GLib.timeout_add(25 if self._restore_pair_id else 80, first)
        self.Gtk.main()
        return 0


def _launch_splitter_gtk(initial_pair_refs=None, initial_focus_ref=None, restore_pair_id=None, placed=False):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import GLib as _GLib
    _GLib.set_prgname(SPLIT_APP_ID)
    from gi.repository import Gdk, Gtk
    import design as pth_design
    try:
        import display as pth_display
        theme, _align = pth_display.resolved_appearance()
    except Exception:
        theme = "light"
    return Splitter(
        Gtk, _GLib, Gdk, pth_design, theme,
        initial_pair_refs=initial_pair_refs,
        initial_focus_ref=initial_focus_ref,
        restore_pair_id=restore_pair_id,
        placed=placed,
    ).run()


def main(argv):
    if len(argv) >= 2 and argv[1] == "detach":
        return 0 if _send_request({"cmd": "detach"}) else 0
    if len(argv) >= 3 and argv[1] == "restore":
        pid = str(argv[2]).strip()
        placed = "placed" in argv[3:]
        if _send_request({"cmd": "restore", "pair_id": pid, "placed": placed}):
            return 0
        return _launch_splitter_gtk(restore_pair_id=pid, placed=placed)
    if len(argv) >= 2 and argv[1] == "half":
        side = argv[2] if len(argv) >= 3 and argv[2] in ("left", "right") else None
        return place_single_half(side=side)
    if len(argv) >= 2 and argv[1] == "set" and len(argv) == 3:
        try:
            r = float(argv[2]) / 100.0
        except ValueError:
            return 64
        return 0 if _send_request({"cmd": "set", "ratio": r}) else 1
    if len(argv) == 2 and argv[1] == "split":
        if _send_request({"cmd": "split"}):
            return 0
        return _launch_splitter_gtk()
    print("Használat: splitter.py split | half [left|right] | set 30|50|70 | restore <id> | detach", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
