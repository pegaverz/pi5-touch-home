#!/usr/bin/env python3
"""Pi5 Touch Home – osztó két ablak között (félképernyő érintésre).

A fejléc ▭ gombja (`splitter.py split`) az aktív ablakot balra, a másik nyitott ablakot
jobbra teszi, közéjük pedig egy húzható osztót. Húzás után az osztó 30 / 50 / 70%-ra
pattan, duplakoppra a két ablak helyet cserél. Ha valamelyik ablak bezárul, kicsinyítik,
teljes méretre vagy teljes képernyőre vált, az osztó eltűnik.

Megvalósítás: a labwc-nek nincs külső ablakmozgató felülete, ezért a display.py által
generált rejtett billentyűparancsok (`split_keybinds_xml`: MoveTo + ResizeTo a fókuszban
lévő ablakra) végzik az elhelyezést; az osztó egy fejléc nélküli GTK3 ablak, amit szintén
billentyűparancs tesz a helyére (a Pi-n nincs gtk-layer-shell typelib). Üresjáratban 0% CPU:
a Wayland eseményeket a GLib főhurka figyeli, időzítő nincs.

Parancsok:
  splitter.py split          osztás az aktív ablakkal (fut már: az aktív pár cseréje / új pár)
  splitter.py set 30|50|70   az osztó helye (tesztekhez és billentyűhöz)
"""
import json
import os
import signal
import subprocess
import sys
import time

import toplevels as pth_toplevels

SPLIT_APP_ID = "io.pi5touchhome.Splitter"
RATIOS = (0.3, 0.5, 0.7)
# Rejtett billentyűparancsok: logo + ctrl + alt + szám (bal 1-3, jobb 4-6, osztó 7-9)
KEY_MODS = ("W-C-A-", ["-M", "logo", "-M", "ctrl", "-M", "alt"], ["-m", "alt", "-m", "ctrl", "-m", "logo"])
DIV_DP = 24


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


def req_path():
    return os.path.join(_rt_dir(), "splitter.req")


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


def nudge_key_for(side, ratio):
    """A Waydroid SSD fejlécszinkron előkészítő billentyűje (w - 2 px): bal a..c, jobb d..f."""
    base = {"left": 0, "right": 3}[side]
    return "abcdef"[base + RATIOS.index(ratio)]


def placement_steps(handles, a, b, div, ratio):
    """Az osztott elhelyezés (hid, billentyű, szünet_ms) lépései; az utolsó lépés csak fókuszál.

    Az Android (Waydroid) ablak mindig UTOLSÓKÉNT kapja a nudge (w-2) + végső méretet, és a
    végén ő marad fókuszban: a Waydroid a következő configure-nál (fókuszvesztés, másik ablak
    áthelyezése) a megelőző, nudge méretre ugrik vissza (élesben 626 → 624, rés az osztó előtt).
    Android nélküli párnál a bal ablak marad fókuszban, mint eddig."""
    other, droid = [], []
    for hid, side in ((a, "left"), (b, "right"), (div, "div")):
        if hid is None:
            continue
        aid = (handles.get(hid) or {}).get("app_id") or ""
        if side in ("left", "right") and pth_toplevels.is_android_app_id(aid):
            droid.append((hid, nudge_key_for(side, ratio), 220))
            droid.append((hid, key_for(side, ratio), 80))
        else:
            other.append((hid, key_for(side, ratio), 80))
    focus = droid[0][0] if droid else a
    return other + droid + [(focus, None, 0)]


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


def keybinds_xml(width, height, dock_h, bar_h, border, div_w):
    """labwc <keybind> blokkok az osztó elhelyezéséhez (a fókuszban lévő ablakra hatnak)."""
    parts = []
    for r, geo in layout(width, height, dock_h, bar_h, border, div_w).items():
        for side in ("left", "right", "div"):
            x, y, w, h = geo[side]
            parts.append(
                f'    <keybind key="{KEY_MODS[0]}{key_for(side, r)}" overrideInhibition="yes">\n'
                '      <action name="UnMaximize" />\n'
                f'      <action name="ResizeTo" width="{w}" height="{h}" />\n'
                f'      <action name="MoveTo" x="{x}" y="{y}" />\n'
                '    </keybind>'
            )
    return "\n".join(parts)


def nudge_keybinds_xml(width, height, dock_h, bar_h, border, div_w):
    """labwc <keybind> blokkok az Android (Waydroid) SSD fejléc-szinkronizáláshoz (w - 2)."""
    parts = []
    for r, geo in layout(width, height, dock_h, bar_h, border, div_w).items():
        for side in ("left", "right"):
            x, y, w, h = geo[side]
            nw = max(120, int(w) - 2)
            parts.append(
                f'    <keybind key="{KEY_MODS[0]}{nudge_key_for(side, r)}" overrideInhibition="yes">\n'
                '      <action name="UnMaximize" />\n'
                f'      <action name="ResizeTo" width="{nw}" height="{h}" />\n'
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


def _android_fixed_window():
    """Igaz, ha az android.fixed_window mód aktív (osztott nézetben Android nem használható)."""
    try:
        import android as pth_android
        return bool(pth_android.is_fixed_window())
    except Exception:
        return False


def pick_partner(windows, active_id, allow_android=None):
    """A pár másik tagja: a legutóbb megnyílt, nem kicsinyített másik app-ablak."""
    if allow_android is None:
        allow_android = not _android_fixed_window()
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


def third_app_active(handles, a_id, b_id):
    """Az aktív app-ablak app_id-je, ha az nem a pár tagja (és nem a Launcher / az osztó)."""
    for hid, h in handles.items():
        if not h.get("active") or hid in (a_id, b_id):
            continue
        aid = h.get("app_id") or ""
        if aid == SPLIT_APP_ID or pth_toplevels.is_ignored_window(aid, h.get("title")):
            continue
        return aid or "?"
    return None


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


def _wtype_key(key):
    try:
        subprocess.run(["wtype", "-s", "40"] + KEY_MODS[1] + ["-k", key] + KEY_MODS[2],  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                       timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def _update_android_split_state(app_id, side, ratio, width=None, height=None):
    """Frissíti az Android ablak futásidejű módját félképernyő / osztás esetén."""
    if not pth_toplevels.is_android_app_id(app_id):
        return
    try:
        import android as pth_android
    except Exception:
        return
    st = pth_android.get_runtime_state()
    pkg = str(st.get("package") or "").strip()
    if not pkg and str(app_id).lower().startswith("waydroid."):
        pkg = str(app_id)[len("waydroid."):]
    if width is None or height is None:
        try:
            sw, sh, dock_h = pth_android.window_dimensions()
            bar_h = pth_android.titlebar_height()
            geo = layout(sw, sh, dock_h, bar_h, 1, max(12, round(DIV_DP * sw / 1920.0)))
            _x, _y, width, height = geo[min(RATIOS, key=lambda r: abs(r - ratio))][side]
        except Exception:
            width, height = None, None
    pth_android.set_runtime_state(pkg or "Waydroid", f"split_{side}", width=width, height=height)


def _android_split_left_to_normal():
    """Igaz, ha az Android futásidejű módja már kilépett a split módból (pl. portrait/landscape)."""
    try:
        import android as pth_android
        m = str(pth_android.get_runtime_state().get("mode") or "")
        return m in ("landscape", "portrait")
    except Exception:
        return False


def place_single_half(side=None):
    """Egyetlen aktív ablak elhelyezése bal vagy jobb félre (osztó nélkül)."""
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
        is_android = pth_toplevels.is_android_app_id(aid)
        if is_android and _android_fixed_window():
            _notify_android_unavailable()
            return 0
        if side not in ("left", "right"):
            side = "left"
            if is_android:
                try:
                    import android as pth_android
                    if pth_android.get_runtime_state().get("mode") == "split_left":
                        side = "right"
                except Exception:
                    pass
        cli.activate(act["id"])
        time.sleep(0.12)
        if is_android:
            _update_android_split_state(aid, side, 0.5)
            _wtype_key(nudge_key_for(side, 0.5))
            time.sleep(0.22)
        _wtype_key(key_for(side, 0.5))
        return 0
    finally:
        cli.close_conn()


class Splitter:
    def __init__(self, Gtk, GLib, Gdk, design, theme_accent):
        self.Gtk, self.GLib, self.Gdk = Gtk, GLib, Gdk
        self.cli = pth_toplevels.WaylandToplevelClient()
        self.cli.connect(timeout=2.0)
        self.a = self.b = None
        self.ratio = 0.5
        self.busy = True
        self.dragging = False
        self.press_x = None
        self.last_tap = 0.0
        tname, accent = theme_accent
        pal = design.palette(tname, accent)
        self.col_bg = pal.get("wm_bg") or pal["wb_bg"]
        self.col_pill = pal.get("wm_dim") or pal["dim"]
        self.col_drag = pal.get("accent_mark") or pal["accent"]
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
        if not self.busy and broken_pair(self.cli.handles, self.a, self.b):
            log("a pár megszűnt: " + repr([self.cli.handles.get(h) for h in (self.a, self.b)]))
            self.quit()
            return False
        if not self.busy:
            for hid in (self.a, self.b):
                h = self.cli.handles.get(hid)
                if h and pth_toplevels.is_android_app_id(h.get("app_id")) and _android_split_left_to_normal():
                    log("az Android ablak kilépett a split módból, az osztó leáll")
                    self.quit()
                    return False
        if not self.busy:
            other = third_app_active(self.cli.handles, self.a, self.b)
            if other:
                # Az osztó mindig felül van: más app előtérbe kerülésekor az osztott nézet véget ér
                log("másik app került előtérbe, az osztott nézet véget ér: " + str(other))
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

    def apply(self, ratio):
        """Elhelyezi a bal / jobb ablakot és az osztót; a végén a bal ablak marad fókuszban.
        Nem blokkol: a lépések GLib-időzítővel követik egymást, így közben az osztó is
        feldolgozza a saját átméretezését és a bemenetet."""
        self.busy = True
        self.ratio = ratio
        div = self.handle_of(SPLIT_APP_ID)
        log(f"elhelyezés {int(ratio * 100)}%: bal={self.a} jobb={self.b} osztó={div}")
        self._steps = placement_steps(self.cli.handles, self.a, self.b, div, ratio)
        for hid, side in ((self.a, "left"), (self.b, "right")):
            aid = (self.cli.handles.get(hid) or {}).get("app_id") or ""
            if hid is not None and pth_toplevels.is_android_app_id(aid):
                _update_android_split_state(aid, side, ratio)
        self._step()

    def _step(self):
        if not self._steps:
            if self.area is not None:
                self.area.queue_draw()
            # a labwc állapotváltozásai (unmaximize) beérkeznek, csak utána figyelünk a párra
            self.GLib.timeout_add(700, self._settle)
            return False
        hid, key, pause_ms = self._steps.pop(0)
        if hid in self.cli.handles:
            self.cli.activate(hid)
        if key:
            self.GLib.timeout_add(120, self._send, key, pause_ms)
        else:
            self.GLib.idle_add(self._step)
        return False

    def _send(self, key, pause_ms=80):
        _wtype_key(key)
        self.GLib.timeout_add(pause_ms, self._step)
        return False

    def _settle(self):
        self.pump()
        self.busy = False
        self.pump()
        return False

    def swap(self):
        self.a, self.b = self.b, self.a
        self.apply(self.ratio)

    def on_request(self):
        try:
            req = json.load(open(req_path(), encoding="utf-8"))
            os.remove(req_path())
        except (OSError, ValueError):
            req = {"cmd": "split"}
        self.pump()
        if req.get("cmd") == "set":
            try:
                r = float(req.get("ratio"))
            except (TypeError, ValueError):
                r = 0.5
            self.apply(min(RATIOS, key=lambda v: abs(v - r)))
        else:
            act = pth_toplevels.active_window(self.cli.snapshot())
            if act and pth_toplevels.is_android_app_id(act.get("app_id")) and _android_fixed_window():
                _notify_android_unavailable()
                return True
            if act and act.get("id") in (self.a, self.b):
                self.swap()
            elif act:
                self.a, self.b = act["id"], self.a
                self.apply(self.ratio)
        return True

    # --- Felület ---
    def build(self):
        Gtk = self.Gtk
        self.win = Gtk.Window(title="Osztó")
        self.win.set_decorated(False)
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
                self.apply(target)
                return True
            self.area.queue_draw()
            return True
        now = time.monotonic()
        if now - self.last_tap < 0.45:
            self.last_tap = 0.0
            self.swap()
        else:
            self.last_tap = now
        return True

    def quit(self, *_):
        try:
            if _running_pid() == os.getpid():
                os.remove(pid_path())
        except OSError:
            pass
        try:
            self.Gtk.main_quit()
        except Exception:
            pass

    def run(self):
        snap = self.cli.snapshot()
        act = pth_toplevels.active_window(snap)
        if not act:
            return 0
        if pth_toplevels.is_android_app_id(act.get("app_id")) and _android_fixed_window():
            _notify_android_unavailable()
            return 0
        partner = pick_partner(snap, act["id"])
        if partner is None:
            # Nincs második ablak: egyszerű félképernyő osztó nélkül (Waydroidnál SSD nudge-dzsal)
            aid = act.get("app_id") or ""
            is_android = pth_toplevels.is_android_app_id(aid)
            side = "left"
            if is_android:
                try:
                    import android as pth_android
                    if pth_android.get_runtime_state().get("mode") == "split_left":
                        side = "right"
                except Exception:
                    pass
                _update_android_split_state(aid, side, 0.5)
            self.activate(act["id"])
            if is_android:
                _wtype_key(nudge_key_for(side, 0.5))
                time.sleep(0.22)
            _wtype_key(key_for(side, 0.5))
            return 0
        self.a, self.b = act["id"], partner["id"]
        os.makedirs(_rt_dir(), mode=0o700, exist_ok=True)
        with open(pid_path(), "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        self.area = None
        self.build()
        GLib = self.GLib
        GLib.io_add_watch(self.cli.sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, self.pump)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self.on_request)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda *_: self.quit() or False)

        def first():
            end = time.monotonic() + 3.0
            while self.handle_of(SPLIT_APP_ID) is None and time.monotonic() < end:
                self.cli.pump_nonblocking()
                while self.Gtk.events_pending():
                    self.Gtk.main_iteration_do(False)
                time.sleep(0.05)
            self.apply(self.ratio)
            return False
        GLib.timeout_add(150, first)
        self.Gtk.main()
        return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == "half":
        stop_if_running()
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
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import GLib as _GLib
        _GLib.set_prgname(SPLIT_APP_ID)
        from gi.repository import Gdk, Gtk
        import design as pth_design
        try:
            import display as pth_display
            tname, accent, _align = pth_display._waybar_theme_and_accent()
        except Exception:
            tname, accent = "light", None
        return Splitter(Gtk, _GLib, Gdk, pth_design, (tname, accent)).run()
    print("Használat: splitter.py split | half [left|right] | set 30|50|70", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
