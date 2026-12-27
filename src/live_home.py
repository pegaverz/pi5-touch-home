#!/usr/bin/env python3
"""Pi5 Touch Home – élő kép az alulról felhúzáshoz: az app képe az ujj alatt összehúzódik, mögötte a Kezdőlap.

Az ujjat a `bar_touch.py` olvasója adja a sáv foglalatán (`live` feliratkozás), csak az alsó szélről vagy a
sávról induló érintésnél. Az ujj letételekor elkészül a képernyő app-részének pillanatképe (állandó
Wayland-kapcsolat, saját szál) és a Kezdőlap képe; az első látható felfelé mozdulatra megjelenik a réteg.
Az app a húzás alatt a helyén marad és fut, így a mégse nyom nélküli. Elengedéskor a réteg takarásában
kerül le, a mostani kilépő takarás (`app_exit.py`) ilyenkor nem fut.

A Kezdőlap gomb ugyanezt a mozgást játssza le magától (`press`): a sávra letett ujjnál már elkészült képpel,
így a koppintás után azonnal indul. A fejléc Lerakás gombja is ezt kéri, ott a kép a koppintáskor készül.

A rétegben a Kezdőlap él (`HomeView`): egyszer teljes képként készül el, utána csak az a kártya rajzolódik újra, amelyen
változott valami (eső, új perc, új ég). Amíg a réteg kint van, a widgetek óráját is ez hajtja.

Újranyitáskor (`open`) ugyanez visszafelé: a távozáskor megőrzött kép a csempéből nő ki, közben a réteg alatt
előjön az ablak, és ha kint van, a kép áttűnik rá.

Ahol nincs élő kép (kikapcsolt animáció, fekete vagy késő kép, nyitott Appváltó…), ott minden a régi:
a húzást a lisgd viszi a Kezdőlapra."""
import math
import mmap
import os
import queue
import socket
import struct
import threading
import time
from collections import namedtuple

import bar_touch as pth_bar_touch
import design as pth_design
import dock_layout as pth_dock_layout
import edge_glow as pth_edge_glow
import event_log as pth_event_log
import fs_transition as pth_fs_tr
import render_gl as pth_render_gl
import toplevels as pth_toplevels
import waybar_nav as pth_waybar_nav

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gsk", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = GLib = Graphene = Gsk = Gtk = LS = None
    pth_ds = None

# Az egység a 720 egység magas kép képpontja, mint a bar_touch.py-ban
# A legkisebb dőlés jobbra és balra, ameddig a lisgd még felhúzásnak veszi (45° ± 23°; balra előbb nézi a vízszintest)
MIN_SLOPE_RIGHT, MIN_SLOPE_LEFT = math.tan(math.radians(22.0)), math.tan(math.radians(23.0))
START_RISE = 12.0       # ennyi felfelé tett úttól látszik a kép (kb. 3 mm)
FULL_D = 520.0          # ennyi út alatt húzódik össze egészen
SHRINK = 0.62
LIFT = 0.55             # az app képének alja az ujj útjának ekkora részével emelkedik: az ujj a képen marad
RADIUS = 24.0
ZOOM = 0.08
DARK = 0.6
FLY_S = 0.28
BACK_S = 0.22
LATE_S = 0.12           # ha a mozdulat után ennyivel sincs kép, a húzás a régi módon megy végig
FRESH_S = 0.3           # ennél régebbi kép helyett új készül (az ujj sokáig állt a szélen)
PRESS_S = 0.33          # a Kezdőlap gomb: a teljes képtől a csempéig
PRESS_WAIT_S = 0.09     # ha a gomb után ennyivel sincs kép, a mostani kilépés jön
KEEP_S = 0.5            # a koppintás ujjletételekor készült kép eddig friss a gombnak
OPEN_S = 0.28           # újranyitás: a csempétől a teljes képig
HAND_S = 0.1            # a kép áttűnése a valódi ablakra
SETTLE_S = 0.08         # a kint lévő Linux-ablak ennyi idő alatt biztosan kirajzolódott
SLOW_S = 1.2            # ha eddig sincs kint az ablak, a kép helyett az indítókép vár tovább
PICS_MAX = 4            # ennyi app képét őrizzük (egy kép kb. 3,5 MB)
PIC_AGE_S = 1800.0      # ennél régebbi kép már nem friss
GONE_WAIT_S = 2.0       # legkésőbb ennyi idő múlva a réteg akkor is eltűnik, ha az app nem került le

PATCH_WAIT_S = 0.15     # legfeljebb ennyit vár egy változott kártya arra, hogy a képkészítő szál végezzen
PATCH_REST = 7          # egy változott kártya kirajzolása után ennyiszer annyi szünet jön: a mozgásé az elsőbbség

Frame = namedtuple("Frame", "card radius zoom dark alpha")      # card: (x, y, szélesség, magasság)


# ------------------------------------------------------------------ döntés és mozgás
def rising(dx, rise):
    """Felfelé tart-e az ujj; a ferde is jó (a lisgd átlós irányaival egyezik)."""
    return rise > 0.0 and rise >= (MIN_SLOPE_LEFT if dx < 0 else MIN_SLOPE_RIGHT) * abs(dx)


def starts(dx, rise):
    return rise >= START_RISE and rising(dx, rise)


def enough(dx, rise):
    """Elég-e a Kezdőlaphoz: ugyanaz a határ, mint a lisgd-nél, de idő nélkül."""
    return rising(dx, rise) and math.hypot(dx, rise) >= pth_bar_touch.GESTURE_MIN


def drag_frame(x0, y0, x, y, w, h, k=1.0):
    """A húzás képe. Az ujj helye egységben, `w`×`h` a réteg képpontban, `k` egy egység képpontban."""
    d = max(0.0, y0 - y)
    p = min(1.0, d / FULL_D)
    s = 1.0 - SHRINK * p
    cw, ch = w * s, h * s
    left = x * k - x0 * k * s                       # az ujj a kép ugyanazon pontján marad
    return Frame((left, h - LIFT * d * k - ch, cw, ch), RADIUS * k * min(1.0, p / 0.12),
                 1.0 + ZOOM * (1.0 - p), DARK * (1.0 - p), 1.0)


def _mix(a, b, t):
    return a + (b - a) * t


def _rect(a, b, t):
    return tuple(_mix(u, v, t) for u, v in zip(a, b, strict=True))


def press_ease(t):
    """Álló képről indul: rövid gyorsulás, hosszú lassulás."""
    return pth_fs_tr.ease_out_cubic_bezier(t, 0.3, 0.1, 0.2, 1.0)


def full_frame(w, h):
    """Az app teljes méretben, mögötte a sötét, kissé közelebbi Kezdőlap."""
    return Frame((0.0, 0.0, float(w), float(h)), 0.0, 1.0 + ZOOM, DARK, 1.0)


def fly_frame(start, t, w, h, target=None, ease=pth_fs_tr.ease_out_cubic_bezier):
    """Elengedés után: a kép a csempéjébe (`target`: x, y, szélesség, magasság) vagy középen kicsinyedve tűnik el."""
    t = max(0.0, min(1.0, t))
    e = ease(t)
    radius = start.radius
    if target is None:
        target = (w * 0.4, h * 0.4, w * 0.2, h * 0.2)
    else:
        radius = _mix(start.radius, pth_dock_layout.radius(target[2]), e)
    return Frame(_rect(start.card, target, e), radius, _mix(start.zoom, 1.0, e), start.dark * (1.0 - e),
                 1.0 - max(0.0, (t - 0.45) / 0.55))


def open_frame(t, w, h, tile):
    """Újranyitás: a kép a csempéjéből teljes méretre nő, mögötte a Kezdőlap sötétedik."""
    t = max(0.0, min(1.0, t))
    e = press_ease(t)
    full = full_frame(w, h)
    return Frame(_rect(tile, full.card, e), _mix(pth_dock_layout.radius(tile[2]), 0.0, e), _mix(1.0, full.zoom, e), full.dark * e,
                 min(1.0, t / 0.3))


def back_frame(start, t, w, h):
    """Mégse: vissza teljes méretre."""
    e = pth_fs_tr.ease_out_cubic_bezier(max(0.0, min(1.0, t)))
    return Frame(_rect(start.card, (0.0, 0.0, float(w), float(h)), e), start.radius * (1.0 - e),
                 _mix(start.zoom, 1.0 + ZOOM, e), _mix(start.dark, DARK, e), 1.0)


def is_black(data, w, h, stride):
    """Csupa fekete kép (védett videó, elveszett réteg): 32 bites képpontok ritkított mintájából."""
    return all(max(data[o:o + 3]) <= 6 for y in range(8, h, 16) for o in range(y * stride + 32, y * stride + w * 4, 64))


def tile_index(tiles, app_id="", pkg="", matches=None):
    """Az app csempéjének helye a látható csempék között, vagy None. `matches(app_id, leíró)`: Linux-appokhoz."""
    for i, t in enumerate(tiles):
        kind = t.get("type", "webapp")
        if pkg or kind == "android":
            if pkg and kind == "android" and t.get("package") == pkg:
                return i
        elif app_id and matches is not None and matches(app_id, t):
            return i
    return None


def refusal(st):
    """Miért nincs élő kép: rövid ok, vagy None. `st`: a launcher pillanatnyi állapota."""
    for key in ("no_layer", "no_anim", "cpu", "first_run", "switcher", "quick_settings", "home_panel", "photo_frame", "clean",
                "loading", "leaving", "power_menu"):
        if st.get(key):
            return key
    return None if st.get("app") else "home"


class Pictures:
    """Az elhagyott appok legutóbbi képe, ablakonként; csak a memóriában, a legutóbbi néhány."""

    def __init__(self):
        self._d = {}

    def put(self, ident, key, pic, now=None):
        """`key`: minden, aminek a megnyitáskor egyeznie kell (méret, téma)."""
        self._d.pop(ident, None)
        if ident:
            self._d[ident] = (time.monotonic() if now is None else now, key, pic)
            while len(self._d) > PICS_MAX:
                del self._d[next(iter(self._d))]

    def take(self, ident, key, now=None):
        """Az ablak friss képe (egyszer használható), vagy None."""
        at, k, pic = self._d.pop(ident, (0.0, None, None))
        return pic if k == key and (time.monotonic() if now is None else now) - at < PIC_AGE_S else None


# ------------------------------------------------------------------ pillanatkép
_FORMATS = {1: "B8G8R8X8", 0: "B8G8R8X8", 0x34325258: "B8G8R8X8", 0x34325241: "B8G8R8X8",
            0x34324258: "R8G8B8X8", 0x34324241: "R8G8B8X8"}


class Grabber:
    """A képernyő egy részének gyors képe (wlr-screencopy) megmaradó kapcsolaton; egy szálból használható."""

    def __init__(self, path):
        self.path = path
        self.sock = None

    def close(self):
        if self.sock is not None:
            self.sock.close()
        self.sock = None

    def _new(self):
        if self._free:
            return self._free.pop()
        self._next += 1
        return self._next - 1

    def _send(self, oid, op, fmt="", *args, fd=None):
        msg = pth_toplevels._wl_msg(oid, op, struct.pack("<" + fmt, *args) if fmt else b"")
        if fd is None:
            self.sock.sendall(msg)
        else:
            socket.send_fds(self.sock, [msg], [fd])

    def _wait(self, oid, ops):
        """Az `oid` következő, `ops`-beli eseménye: (művelet, adat)."""
        end = time.monotonic() + 0.5
        while True:
            while len(self._buf) >= 8:
                o, sop = struct.unpack_from("<II", self._buf)
                size, op = sop >> 16, sop & 0xFFFF
                if size < 8:
                    raise OSError("hibás Wayland-üzenet")
                if len(self._buf) < size:
                    break
                data, self._buf = self._buf[8:size], self._buf[size:]
                if o == 1 and op == 0:
                    raise OSError("Wayland-hiba: " + data[12:].rstrip(b"\0").decode("utf-8", "replace"))
                if o == 1 and op == 1:
                    self._free.append(struct.unpack_from("<I", data)[0])
                elif o == self._reg and op == 0:
                    self._globals.setdefault(pth_toplevels._unpack_str(data, 4)[0], struct.unpack_from("<I", data)[0])
                if o == oid and op in ops:
                    return op, data
            if time.monotonic() > end:
                raise OSError("a kompozitor nem válaszol")
            more = self.sock.recv(65536)
            if not more:
                raise OSError("a kompozitor bontotta a kapcsolatot")
            self._buf += more

    def _connect(self):
        self._buf, self._next, self._free, self._globals, self._shape = b"", 2, [], {}, None
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock = s
        s.settimeout(0.5)
        s.connect(self.path)
        self._reg, sync = self._new(), self._new()
        self._send(1, 1, "I", self._reg)
        self._send(1, 0, "I", sync)
        self._wait(sync, (0,))
        ids = []
        for iface in ("wl_shm", "wl_output", "zwlr_screencopy_manager_v1"):
            if iface not in self._globals:
                raise OSError(f"nincs {iface}")
            oid = self._new()
            s.sendall(pth_toplevels._wl_msg(self._reg, 0, struct.pack("<I", self._globals[iface])
                                            + pth_toplevels._pack_str(iface) + struct.pack("<II", 1, oid)))
            ids.append(oid)
        self._shm, self._out, self._mgr = ids

    def grab(self, w, h):
        """A bal felső `w`×`h` rész: (adat, szélesség, magasság, sorhossz, formátum neve)."""
        try:
            return self._grab(w, h)
        except OSError:
            fresh = self.sock is None
            self.close()
            if fresh:
                raise
        try:
            return self._grab(w, h)      # a kompozitor közben újraindult
        except OSError:
            self.close()
            raise

    def _grab(self, w, h):
        if self.sock is None:
            self._connect()
        frame = self._new()
        self._send(self._mgr, 1, "IiIiiii", frame, 0, self._out, 0, 0, w, h)
        op, data = self._wait(frame, (0, 3))
        if op != 0:
            raise OSError("nem készült kép")
        shape = struct.unpack("<IIII", data)
        fmt, bw, bh, stride = shape
        if fmt not in _FORMATS:
            raise OSError(f"ismeretlen képformátum: {fmt:#x}")
        if shape != self._shape:
            if self._shape is not None:
                self._send(self._wlbuf, 0)
                self._send(self._pool, 1)
                self._mm.close()
            fd = os.memfd_create("pth-live-home")
            try:
                os.ftruncate(fd, stride * bh)
                self._mm = mmap.mmap(fd, stride * bh)
                self._pool, self._wlbuf = self._new(), self._new()
                self._send(self._shm, 0, "Ii", self._pool, stride * bh, fd=fd)
            finally:
                os.close(fd)
            self._send(self._pool, 0, "IiiiiI", self._wlbuf, 0, bw, bh, stride, fmt)
            self._shape = shape
        self._send(frame, 0, "I", self._wlbuf)
        op, _data = self._wait(frame, (2, 3))
        self._send(frame, 1)
        if op != 2:
            raise OSError("nem készült kép")
        return bytes(self._mm), bw, bh, stride, _FORMATS[fmt]


# ------------------------------------------------------------------ rajzolás
if Gtk is not None:
    class _Canvas(Gtk.Widget):
        def __init__(self, owner):
            super().__init__(hexpand=True, vexpand=True, can_target=False, can_focus=False)
            self._owner = owner

        def do_snapshot(self, snap):
            self._owner._draw(snap, float(self.get_width()), float(self.get_height()))
else:
    _Canvas = None


class HomeView:
    """A Kezdőlap képe az app alatt is, élőben. A lefedett ablak nem kap képkockát, ezért itt kell elrendezni és
    kirajzoltatni (a `Gtk.WidgetPaintable` ilyenkor üres). `base`: a teljes kép; `patches`: ami azóta változott."""

    def __init__(self, app, w, h):
        self.app, self.w, self.h = app, w, h
        self.board = app.home_board
        self.base, self.patches = None, {}
        self._rest = 0.0
        self._watch()
        self.base = self._render(0, 0, w, h)

    def _watch(self):
        if getattr(self.app, "topbar", None) is not None:
            self.app.topbar.settle()                # innentől képként látszik: egy félbemaradt mozgás ne ragadjon bele
        if self.board is not None:
            self.board.show_through(self)

    def resume(self):
        """A koppintáskor eltett kép újra kell: ami közben változott, az az első képkockán már az új."""
        if self.board is None or self.board.sight.layer is self:
            return
        self._watch()
        for card in self.board.cards.values():
            if card.active:
                self._patch(card)

    def close(self):
        if self.board is not None and self.board.sight.layer is self:
            self.board.show_through(None)

    def _render(self, x, y, w, h):
        page = self.app.home_page
        page.measure(Gtk.Orientation.HORIZONTAL, -1)
        page.measure(Gtk.Orientation.VERTICAL, self.w)
        page.allocate(self.w, self.h, -1, None)
        snap = Gtk.Snapshot()
        page.get_parent().snapshot_child(page, snap)
        node = snap.to_node()
        return self.app.win.get_renderer().render_texture(node, Graphene.Rect().init(x, y, w, h)) if node is not None else None

    def _patch(self, widget):
        """A `widget` helye a Kezdőlap mostani képéből, mindennel együtt, ami fölötte van."""
        ok, r = widget.compute_bounds(self.app.home_page)
        if not ok:
            self.patches.pop(widget, None)
            return
        x, y = max(0, math.floor(r.get_x())), max(0, math.floor(r.get_y()))
        right, low = min(self.w, math.ceil(r.get_x() + r.get_width())), min(self.h, math.ceil(r.get_y() + r.get_height()))
        if right > x and low > y:
            self.patches[widget] = (self._render(x, y, right - x, low - y), (x, y, right - x, low - y))

    def step(self, now):
        """Egy képkocka: a widgetek órája, és egy változott kártya, ha belefér; igaz, ha újra kell rajzolni. A kirajzolás
        megvárja a videokártyát, ezért csak akkor jön, amikor az épp nem más képen dolgozik."""
        if self.board is None:
            return False
        self.board.frames.beat(now)
        start, touched = time.monotonic(), self.board.touched
        if not touched or start < self._rest or (self.board.drawing() and start < self._rest + PATCH_WAIT_S):
            return False
        widget = next(iter(touched))
        del touched[widget]
        self._patch(widget)
        end = time.monotonic()
        self._rest = end + (end - start) * PATCH_REST
        return True

    def touch(self, widget):
        """Nem widget, de ez is változik (például a futó időzítő)."""
        if self.board is not None and widget.get_mapped():
            self.board.touch(widget)

    def draw(self, snap, x, y, zoom):
        for texture, (px, py, w, h) in ((self.base, (0, 0, self.w, self.h)), *self.patches.values()):
            snap.append_scaled_texture(texture, Gsk.ScalingFilter.LINEAR,
                                       Graphene.Rect().init(x + px * zoom, y + py * zoom, w * zoom, h * zoom))


def _color(alpha, hx="#000000"):
    c = Gdk.RGBA()
    c.parse(hx)
    c.alpha = alpha
    return c


class LiveHome:
    """A launcher oldala: feliratkozás az ujjra, a réteg, és a Kezdőlapra váltás."""

    def __init__(self, launcher):
        self.app = launcher
        # idle | armed (kép készül) | drag | fly (a Kezdőlapra) | back (mégse) | open (újranyitás) | hand (átadás)
        self.state = "idle"
        self.pics = Pictures()
        self.win = self.canvas = self._gesture = None
        self._conn, self._watch, self._retry, self._rx = None, 0, 0, b""
        self._jobs = queue.SimpleQueue()
        self._worker = None
        self._gen = 0
        self._full = False
        self._size = (0, 0)
        self._tap = None        # a sávra letett, még el nem húzott ujj helye
        self._tap_at = 0.0      # a legutóbbi koppintás vége
        self._kept = None       # a koppintás képei a Kezdőlap gombnak
        self._tick = self._timeout = 0
        self._reset()
        self._build()

    def _reset(self):
        self._tex = self._home = self._dock = None
        self._x0 = self._y0 = self._x = self._y = 0.0
        self._tex_at = self._wanted = self._first = None
        self._frame = self._from = None
        self._t0 = 0.0
        self._target = None
        self._gone = False
        self._press, self._fallback, self._shown_cb, self._ticks = False, None, None, 0
        self._app_info, self._ident, self._alone = ("", ""), "", False
        self._ready_at = self._on_slow = None
        self._pic = None        # a futó újranyitás képe: megszakításkor visszakerül a többi közé
        self._alpha = 1.0
        self._seen = {}         # képkocka sorszáma -> megjelenésének ideje
        self._first_n = None

    def _build(self):
        if Gtk is None or os.environ.get("PTH_TEST") or not pth_ds.layer_shell_supported(LS):
            return
        win = Gtk.Window(application=self.app, title="EloKezdolap", decorated=False, css_classes=["ds", "ds-live-win"])
        win.set_can_focus(False)
        LS.init_for_window(win)
        LS.set_layer(win, LS.Layer.OVERLAY)
        for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
            LS.set_anchor(win, edge, True)
        LS.set_exclusive_zone(win, -1)
        LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
        LS.set_namespace(win, "pi5-touch-home-live-home")
        self.canvas = _Canvas(self)
        win.set_child(self.canvas)
        win.set_visible(False)
        self.win = win

    # ---- feliratkozás
    def start(self):
        if self.win is not None:
            self._connect()

    def _connect(self):
        self._retry = 0
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(0.5)
            s.connect(pth_bar_touch.sock_path())
            s.sendall(pth_bar_touch.LIVE_HELLO)
            s.setblocking(False)
        except OSError:
            s.close()
            self._retry = GLib.timeout_add_seconds(3, self._connect)
            return False
        self._conn, self._rx = s, b""
        self._watch = GLib.io_add_watch(s.fileno(), GLib.PRIORITY_HIGH, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_data)
        return False

    def _on_data(self, _fd, _cond):
        try:
            data = self._conn.recv(4096)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            self._conn.close()
            self._conn, self._watch = None, 0
            self._lost()
            self._retry = GLib.timeout_add_seconds(3, self._connect)
            return False
        *lines, self._rx = (self._rx + data).split(b"\n")
        for line in lines:
            kind, x, y, at = line.split()
            try:
                {b"d": self._down, b"m": self._move, b"u": self._up, b"c": self._lost_at}[kind](float(x), float(y), float(at))
            except Exception as e:  # noqa: BLE001  # hibás kép ne hagyhasson takaró réteget a képernyőn
                pth_event_log.log_event("ui", "live_error", "live_home", ok=False, err=f"{type(e).__name__}: {e}")
                self.abort()
        return True

    def close(self):
        self.abort()
        for src in (self._watch, self._retry):
            if src:
                GLib.source_remove(src)
        self._watch = self._retry = 0
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        if self.win is not None:
            self.win.destroy()
            self.win = None

    # ---- az ujj
    def _refusal(self, opening=False):
        """`opening`: újranyitáskor az előző app takarását épp leváltjuk, és nem kell, hogy app legyen elöl."""
        app, nav = self.app, self.app.nav
        wins = nav._current_windows()
        front, _key = pth_toplevels.front_window(wins)

        def _on(name, check):
            obj = getattr(app, name, None)
            return obj is not None and bool(check(obj))
        why = refusal({
            "no_layer": self.win is None or getattr(app, "win", None) is None,
            "no_anim": not (app.settings_dict().get("display") or {}).get("animations", True),
            "cpu": not pth_render_gl.is_gpu(),
            "first_run": nav.is_first_run(),
            "switcher": _on("app_switcher", lambda o: o.is_visible()),
            "quick_settings": _on("quick_settings", lambda o: o.is_visible()),
            "home_panel": _on("home_panel", lambda o: o.is_visible()),
            "photo_frame": _on("photo_frame", lambda o: o.is_open()) or pth_waybar_nav.frame_swallows_touch(),
            "clean": pth_edge_glow.clean_locked(),
            "loading": not opening and _on("android_splash", lambda o: o.is_active()),
            "leaving": not opening and _on("app_exit", lambda o: o.is_active()),
            "power_menu": _on("power_menu", lambda o: o.visible),
            "app": opening or front is not None,
        })
        if why is None and not opening:
            self._full = any(w.get("fullscreen") and not w.get("minimized") for w in wins)
            fg = nav._detect_foreground_app(wins) or {}
            self._app_info = (str(front.get("app_id") or ""), str(fg.get("package") or ""))
            self._ident = str(front.get("identifier") or "")
            # Osztott nézet vagy kint lévő billentyűzet képe nem az app képe: újranyitáskor nem használható
            self._alone = sum(not w.get("minimized") and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
                              for w in wins) == 1 and not nav._is_osk_visible()
        return why

    def _down(self, x, y, _at):
        self._tap = (x, y)
        if self.state in ("fly", "back"):
            return
        if self.opening():      # a gazda mást kér: a mozgás megáll, a gomb teszi a dolgát
            self.stop_opening()
            return
        self.abort()
        if self._refusal() is not None:
            return
        # Teljes képernyőn nincs sáv: ott csak a lisgd szélsávja számít, a fölötte induló húzás az appé
        if self._full and y < 720.0 - pth_bar_touch.GESTURE_ZONE:
            return
        self._gen += 1
        self.state = "armed"
        self._x0, self._y0, self._x, self._y = x, y, x, y
        self._measure()
        if not self._ask_pictures():
            self.abort()

    def _measure(self):
        mw, mh = self.app._current_monitor_size()
        self._dock_px = int(pth_ds.dp(pth_design.SIZE["wb_height"]))
        self._size = (mw, mh if self._full else mh - self._dock_px)

    def _ask_pictures(self):
        """Az app képe a saját szálon készül, a Kezdőlapé és a sávé itt; hamis, ha a Kezdőlapé nincs meg."""
        self._ask_grab()
        w, h = self._size
        self._home = self._home_texture(w, h - self._dock_px if self._full else h)
        if self._home is None:
            pth_event_log.log_event("ui", "live_skip", "live_home", why="no_home")
            return False
        self._dock = self._dock_strip() if self._full else None
        return True

    # ---- a Kezdőlap gomb
    def press(self, fallback):
        """A felhúzás mozgása ujj nélkül. Hamis: a hívó lépjen ki a mostani módon; igaz: átvette, és ha mégsem
        készül el időben a kép, a `fallback` fut le."""
        kept, self._kept = self._kept, None
        if self.state != "idle" or self._refusal() is not None:
            if kept is not None:                # a Kezdőlap más úton jön elő
                kept[3].close()
            return False
        self._gen += 1
        self.state, self._press = "armed", True
        now = pth_bar_touch.boot_now()
        self._first = self._tap_at if now - self._tap_at < 1.0 else now
        self._measure()
        if kept is not None and time.monotonic() - kept[0] < KEEP_S and kept[1] == (self._ident, self._size):
            self._tex, self._home, self._dock = kept[2:]
            self._home.resume()
            self._fly_from_full()
            return True
        if not self._ask_pictures():
            self.abort()
            return False
        gen, self._fallback = self._gen, fallback

        def _late():
            if gen == self._gen and self.state == "armed":
                self._give_up("late")
            return False
        GLib.timeout_add(int(PRESS_WAIT_S * 1000), _late)
        return True

    def _give_up(self, why):
        pth_event_log.log_event("ui", "live_skip", "live_home", why=why)
        fallback = self._fallback
        self.abort()
        if fallback is not None:
            fallback()

    def _fly_from_full(self):
        self._frame = full_frame(*self._size)
        self._open_layer()
        self._target = self._tile_rect()
        self._animate("fly")
        self._t0 = None             # az első képkockától számít
        self._arm_timeout(GONE_WAIT_S)
        self._after_shown(self._leave_app)

    def _after_shown(self, fn):
        """`fn` a réteg első megjelent képkockája után: addig nem változhat alatta semmi, különben átvillanna."""
        gen, self._shown_cb, self._ticks = self._gen, fn, 0

        def _anyway():
            if gen == self._gen:
                self._run_shown()
            return False
        GLib.timeout_add(150, _anyway)

    def _run_shown(self):
        fn, self._shown_cb = self._shown_cb, None
        if fn is not None:
            fn()

    def _ask_grab(self):
        self._tex = None
        if self._worker is None:
            self._worker = threading.Thread(target=self._grab_loop, name="live-home-grab", daemon=True)
            self._worker.start()
        self._jobs.put((self._gen, *self._size))

    def _grab_loop(self):
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        grabber = Grabber(os.path.join(rt, os.environ.get("WAYLAND_DISPLAY") or "wayland-0"))
        while True:
            gen, w, h = self._jobs.get()
            shot = None
            try:
                shot = grabber.grab(w, h)
                if is_black(*shot[:4]):
                    shot = None
            except (OSError, ValueError, struct.error) as e:
                grabber.close()
                pth_event_log.log_event("ui", "live_error", "live_home", ok=False, err=str(e))
            GLib.idle_add(self._grabbed, gen, shot, priority=GLib.PRIORITY_HIGH)

    def _grabbed(self, gen, shot):
        if gen != self._gen or self.state != "armed":
            return False
        now = time.monotonic()
        if shot is None or (self._wanted is not None and now - self._wanted > LATE_S):
            self._give_up("black" if shot is None else "late")
            return False
        data, w, h, stride, fmt = shot
        self._tex = Gdk.MemoryTexture.new(w, h, getattr(Gdk.MemoryFormat, fmt), GLib.Bytes.new(data), stride)
        self._tex_at = now
        if self._press:
            self._fly_from_full()
        elif self._wanted is not None:
            self._show()
        return False

    def _move(self, x, y, at):
        if self._tap is not None and math.dist(self._tap, (x, y)) > pth_bar_touch.MOVE_LIMIT:
            self._tap = None
        if self.state not in ("armed", "drag"):
            return
        if self._first is None:
            self._first = at
        self._x, self._y = x, y
        if self.state == "drag" or self._wanted is not None or not starts(x - self._x0, self._y0 - y):
            return
        self._wanted = time.monotonic()
        if self._tex is not None and self._wanted - self._tex_at > FRESH_S:
            self._gen += 1
            self._first = at
            self._ask_grab()
        elif self._tex is not None:
            self._show()

    def _keep(self):
        """Koppintás volt: ha a Kezdőlap gombot érte, a kész képekkel azonnal indulhat."""
        kept = self._kept = (self._tex_at, (self._ident, self._size), self._tex, self._home, self._dock)

        def _drop():
            if self._kept is kept:
                self._kept = None
            return False
        GLib.timeout_add(int(KEEP_S * 1000), _drop)

    def _up(self, x, y, at):
        tap, self._tap = self._tap, None
        if tap is not None:
            self._tap_at = at
            if self.state == "armed" and self._tex is not None:
                self._keep()
            app_front = self.state == "armed" and not self._full
            self.abort(keep=self._kept is not None)
            self.app.on_bar_tap(*tap, app_front)
            if self._kept is not None:          # nem a Kezdőlap gomb volt: a Kezdőlap újra megáll
                self._kept[3].close()
            return
        if self.state != "drag":
            self.abort()
            return
        self._x, self._y = x, y
        dx, rise = x - self._x0, self._y0 - y
        if enough(dx, rise):
            self._fly()
        elif math.hypot(dx, rise) <= pth_bar_touch.MOVE_LIMIT and not self._far:
            self.abort()        # koppintás volt, a sáv gombja intézi
        else:
            self._go_back()

    def _lost_at(self, _x, _y, _at):
        self._lost()

    def _lost(self):
        """Második ujj vagy elveszett érintés: ebből nem lesz Kezdőlap."""
        self._tap = None
        if self.state == "drag":
            self._go_back()
        elif self.state == "armed":
            self.abort()

    # ---- újranyitás
    def _pic_key(self):
        mw, mh = self.app._current_monitor_size()
        return mw, mh, str(self.app.current_ds_theme())

    def open(self, win, pkg, on_shown, on_slow=None):
        """A lerakott `win` ablak képe a csempéjéből nő ki. Hamis, ha nincs hozzá friss kép: marad a mostani út.
        `on_shown`: az ablakot csak ekkor szabad előhozni, addig a réteg még nem takar; `on_slow`: az ablak késik."""
        self.abort()
        if not win or not win.get("minimized") or self._refusal(opening=True) is not None:
            return False
        ident = str(win.get("identifier") or "")
        pic = self.pics.take(ident, self._pic_key())
        if pic is None:
            return False
        self._full = False
        self._measure()
        self._app_info, self._ident = (str(win.get("app_id") or ""), pkg), ident
        self._target, self._home = self._tile_rect(), self._home_texture(*self._size)
        if self._target is None or self._home is None:
            self._reset()
            return False
        self._gen += 1
        self.state, self._tex, self._pic, self._on_slow = "open", pic, pic, on_slow
        self._first = pth_bar_touch.boot_now()
        self._t0 = None
        self._frame = open_frame(0.0, *self._size, self._target)
        self._open_layer()
        self._after_shown(on_shown)
        gen = self._gen

        def _slow():
            if gen == self._gen and self.state == "open":
                pth_event_log.log_event("ui", "live_skip", "live_home", why="open_slow")
                if self._on_slow is not None:
                    self._on_slow()
                self._pic = None
                GLib.timeout_add(60, self._end, gen)    # az indítókép előbb takarjon
            return False
        GLib.timeout_add(int(SLOW_S * 1000), _slow)
        return True

    def opening(self):
        return self.state in ("open", "hand")

    def stop_opening(self):
        """A mozgás megáll, de az app nyitása megy tovább (az előhozása még az első képkockára várhat)."""
        fn = self._shown_cb
        self.abort()
        if fn is not None:
            fn()

    def app_ready(self):
        """Az app ablaka kint van és kirajzolta magát: a kép a mozgás végén átadja a helyét."""
        if self.state == "open" and self._ready_at is None:
            self._ready_at = time.monotonic()

    def _window_ready(self):
        """Linux-ablaknál nincs külön jelzés: elöl van-e már."""
        front, _key = pth_toplevels.front_window(self.app.nav._current_windows())
        if front is not None and str(front.get("identifier") or "") == self._ident:
            self._ready_at = time.monotonic() + SETTLE_S

    # ---- a képek
    def _home_texture(self, w, h):
        """A Kezdőlap élő képe, vagy None. Innentől a widgetek is élnek, a réteg megjelenése előtt."""
        self.app._switch_page_underneath("home")
        view = HomeView(self.app, w, h)
        if view.base is None:
            view.close()
            return None
        return view

    def tick(self):
        """Másodpercenként: a futó időzítő a rétegben is jár."""
        if self._home is not None and self.state != "idle":
            self._home.touch(self.app.timer_card.widget)

    def rehearse(self, board):
        """A réteg mozgásának árnyalói előre lefordulnak: két képkocka egy sosem látszó képre."""
        w, h = board.space()
        shot = board.render(lambda snap: snap.append_color(_color(1.0), Graphene.Rect().init(0, 0, 64, 64)), 64, 64)

        class Still:
            @staticmethod
            def draw(snap, x, y, zoom):
                snap.append_scaled_texture(shot, Gsk.ScalingFilter.LINEAR, Graphene.Rect().init(x, y, w * zoom, h * zoom))
        for frame in (drag_frame(640.0, 700.0, 640.0, 500.0, w, h), fly_frame(full_frame(w, h), 0.8, w, h)):
            board.render(lambda snap, f=frame: self._paint(snap, w, h, f, Still, shot, None, 1.0), w, h)

    def _dock_strip(self):
        """Teljes képernyőn az alsó sáv nem látszik: a legutóbbi képe, annak híján a színe."""
        ft = getattr(getattr(self.app, "android_splash", None), "fs_transition", None)
        if ft is None:
            return pth_design.palette("dark")["bar"]
        key = ft._refresh_metrics()
        if ft._cache_key == key and ft._cached_dock_tex is not None:
            return ft._cached_dock_tex
        return ft._bar_hex

    def _tile_rect(self):
        """Az app csempéjének ikonja a rétegen, képpontban; None, ha nincs látható csempéje."""
        import android_splash as pth_android_splash
        import settings as pth_settings
        cfg = self.app.settings_dict()

        def _matches(aid, tile):
            kind = tile.get("type", "webapp")
            return pth_android_splash.desktop_app_id_matches(aid, {
                "kind": "linux" if kind == "app" else kind, "desktop_id": tile.get("desktop_id"),
                "match": pth_settings.tile_match(tile, cfg)})
        tiles = [t for t in cfg.get("tiles", []) if t.get("enabled", True)][:pth_settings.MAX_TILES]
        i = tile_index(tiles, *self._app_info, matches=_matches)
        btns = getattr(self.app, "dock_buttons", [])
        if i is None or i >= len(btns):
            return None
        ok, r = btns[i]._stand.compute_bounds(self.app.home_page)
        if not ok or r.get_width() < 8:
            return None
        return (r.get_x(), r.get_y(), r.get_width(), r.get_height())

    # ---- a réteg
    def _show(self):
        self.state = "drag"
        self._far = False
        self._step()
        self._open_layer()

    def _open_layer(self):
        LS.set_margin(self.win, LS.Edge.BOTTOM, 0 if self._full else self._dock_px)
        self.win.set_visible(True)
        self._take_input(self.state == "open")
        self._tick = self.canvas.add_tick_callback(self._on_tick)
        self.canvas.queue_draw()

    def _take_input(self, on):
        """Újranyitás közben a réteg kapja az érintést: az ablak már előjött mögötte, de a gazda a csempéket látja."""
        surf = self.win.get_surface()
        if surf is not None:
            import cairo
            w, h = self._size
            surf.set_input_region(cairo.Region(cairo.RectangleInt(0, 0, w, h)) if on else cairo.Region())
        if on:
            # Mindig új figyelő: az ujj alatt eltűnő réteg nem kap felengedést, a régi a következő koppintást lenyelné
            if self._gesture is not None:
                self.win.remove_controller(self._gesture)
            self._gesture = Gtk.GestureClick()
            self._gesture.connect("pressed", lambda _g, _n, x, y: self._pressed_on_layer(x, y))
            self.win.add_controller(self._gesture)

    def _home_button(self, x, y):
        w = self.app.home_page.pick(x, y, Gtk.PickFlags.DEFAULT)
        while w is not None and not isinstance(w, Gtk.Button):
            w = w.get_parent()
        return w

    def _pressed_on_layer(self, x, y):
        """Másik csempére (vagy a Kezdőlap más gombjára) koppintott, mielőtt az app odaért: az a kérés számít."""
        if self.state != "open" or self._t0 is None or time.monotonic() - self._t0 >= OPEN_S:
            return
        btn = self._home_button(x, y)
        tx, ty, tw, th = self._target
        if btn is None or btn is self._home_button(tx + tw / 2, ty + th / 2):
            return
        self.abort()
        self.app.nav.cancel_reopening()
        btn.emit("clicked")

    def _on_tick(self, _w, clock):
        self._note_timing(clock)
        old = (self._frame, self._alpha)
        self._step()
        changed = self._home is not None and self._home.step(clock.get_frame_time() / 1e6)
        if changed or (self._frame, self._alpha) != old:
            self.canvas.queue_draw()
        self._ticks += 1
        if self._ticks >= 2 and self._shown_cb is not None:
            self._run_shown()
        return True

    def _step(self):
        w, h = self._size
        if self.state == "drag":
            k = self.app._current_monitor_size()[1] / 720.0
            self._far = self._far or math.hypot(self._x - self._x0, self._y0 - self._y) > pth_bar_touch.MOVE_LIMIT
            self._frame = drag_frame(self._x0, self._y0, self._x, self._y, w, h, k)
            return
        if self._t0 is None:
            self._t0 = time.monotonic()
        t = time.monotonic() - self._t0
        if self.state == "open":
            self._frame = open_frame(t / OPEN_S, w, h, self._target)
            if self._ready_at is None and self._shown_cb is None and not self._app_info[1]:
                self._window_ready()
            if t >= OPEN_S and self._ready_at is not None and time.monotonic() >= self._ready_at:
                self._pic = None
                self._report("open")
                self._take_input(False)
                self._animate("hand")
        elif self.state == "hand":
            self._alpha = max(0.0, 1.0 - t / HAND_S)
            if t >= HAND_S:
                GLib.idle_add(self._end, self._gen)
        elif self.state == "back":
            self._frame = back_frame(self._from, t / BACK_S, w, h)
            if t >= BACK_S + 0.02:
                GLib.idle_add(self._end, self._gen)
        elif self.state == "fly":
            dur = PRESS_S if self._press else FLY_S
            self._frame = fly_frame(self._from, t / dur, w, h, self._target,
                                    **({"ease": press_ease} if self._press else {}))
            # A billentyűzet a réteg alatt csúszik le: addig takarunk
            if self._gone and t >= dur + 0.02 and not self.app.nav._is_osk_visible():
                GLib.idle_add(self._end, self._gen)

    def _draw(self, snap, w, h):
        if self._frame is not None and self._tex is not None:
            self._paint(snap, w, h, self._frame, self._home, self._tex, self._dock if self._full else None, self._alpha)

    def _paint(self, snap, w, h, f, home, tex, dock, alpha):
        """Egy képkocka. `f`: Frame, `home`: a Kezdőlap (`draw(snap, x, y, nagyítás)`), `tex`: az app képe, `dock`: a sáv
        képe vagy színe teljes képernyőn, különben None."""
        full = Graphene.Rect().init(0, 0, w, h)
        page_h = h - self._dock_px if dock is not None else h
        if alpha < 1.0:
            snap.push_opacity(alpha)
        snap.push_clip(full)
        zw, zh = w * f.zoom, page_h * f.zoom
        snap.push_clip(Graphene.Rect().init(0, 0, w, page_h))
        home.draw(snap, (w - zw) / 2, (page_h - zh) / 2, f.zoom)
        snap.pop()
        if dock is not None:
            strip = Graphene.Rect().init(0, page_h, w, h - page_h)
            if isinstance(dock, str):
                snap.append_color(_color(1.0, dock), strip)
            else:
                snap.append_texture(dock, strip)
        if f.dark > 0.0:
            snap.append_color(_color(f.dark), full)
        if f.alpha > 0.0:
            x, y, cw, ch = f.card
            rr = Gsk.RoundedRect()
            rr.init_from_rect(Graphene.Rect().init(x, y, cw, ch), f.radius)
            if f.alpha < 1.0:
                snap.push_opacity(f.alpha)
            snap.push_rounded_clip(rr)
            s = max(cw / tex.get_width(), ch / tex.get_height())
            tw, th = tex.get_width() * s, tex.get_height() * s
            snap.append_scaled_texture(tex, Gsk.ScalingFilter.LINEAR,
                                       Graphene.Rect().init(x + (cw - tw) / 2, y + (ch - th) / 2, tw, th))
            snap.pop()
            if f.alpha < 1.0:
                snap.pop()
        snap.pop()
        if alpha < 1.0:
            snap.pop()

    # ---- vége
    def _animate(self, state):
        self.state = state
        self._from, self._t0 = self._frame, time.monotonic()

    def _go_back(self):
        self._report("back")
        self._animate("back")
        self._arm_timeout(1.0)

    def _fly(self):
        self._report("home")
        self._target = self._tile_rect()
        self._animate("fly")
        self._arm_timeout(GONE_WAIT_S)
        self._leave_app()

    def _leave_app(self):
        gen = self._gen
        if self._alone:
            self.pics.put(self._ident, self._pic_key(), self._tex)

        def _gone():
            """Az app lekerült; a réteg csak a Kezdőlap következő képkockái után mehet el."""
            if gen != self._gen or self.state != "fly":
                return False
            left = [2]

            def _drawn(_w, _clock):
                left[0] -= 1
                if left[0] > 0:
                    return True
                self._gone = True
                return False
            self.app.home_page.queue_draw()
            self.app.home_page.add_tick_callback(_drawn)
            GLib.timeout_add(200, _no_frames)
            return False

        def _no_frames():
            if gen == self._gen:
                self._gone = True
            return False
        self.app.nav.go_home(reason="live", on_gone=_gone)

    def _arm_timeout(self, secs):
        gen = self._gen

        def _late():
            self._timeout = 0
            if gen == self._gen:
                pth_event_log.log_event("ui", "live_timeout", "live_home", state=self.state)
                self.abort()
            return False
        self._timeout = GLib.timeout_add(int(secs * 1000), _late)

    def _end(self, gen):
        if gen == self._gen:
            if self._press:
                self._report("press")
            if self.state == "fly" and self.app.home_board is not None:
                self.app.home_board.sight.soon(time.monotonic())        # a Kezdőlap már elöl van: ne álljon meg
            self.abort()
        return False

    def busy(self):
        """Már a Kezdőlapra visz: a második kérés (ugyanaz a mozdulat, dupla koppintás) nem kell."""
        return self.state == "fly" or self._press

    def abort(self, keep=False):
        """A réteg azonnal eltűnik; tétlenül hatástalan. `keep`: a Kezdőlap képe a gombnak még kellhet."""
        if self.state == "idle":
            return
        if self.state == "open" and self._pic is not None:
            self.pics.put(self._ident, self._pic_key(), self._pic)
        self.state = "idle"
        self._gen += 1
        if self._timeout:
            GLib.source_remove(self._timeout)
            self._timeout = 0
        if self._tick:
            self.canvas.remove_tick_callback(self._tick)
            self._tick = 0
        if self.win is not None:
            self.win.set_visible(False)
        home = self._home
        self._reset()
        if home is not None and not keep:       # ha közben nem került elő a Kezdőlap, minden megáll
            home.close()

    # ---- mérés (a naplóba és az élő próbának)
    def _note_timing(self, clock):
        if self._first_n is None:
            self._first_n = clock.get_frame_counter()
        for n in range(max(clock.get_history_start(), self._first_n, clock.get_frame_counter() - 8), clock.get_frame_counter()):
            t = clock.get_timings(n)
            if t is not None and t.get_complete() and t.get_presentation_time() > 0:
                self._seen[n] = t.get_presentation_time() / 1e6

    def _report(self, result):
        shown = sorted(self._seen.values())
        ms = fps = None
        if shown and self._first is not None:
            ms = round((shown[0] - (self._first - pth_bar_touch.boot_now() + time.monotonic())) * 1000)
        if len(shown) > 5:
            fps = round((len(shown) - 1) / max(0.001, shown[-1] - shown[0]))
        pth_event_log.log_event("ui", "live_home", "live_home", act=result, app=self._app_info[1] or self._app_info[0],
                                full=self._full, ms=ms, fps=fps,
                                tile=[round(self._target[i] + self._target[i + 2] / 2) for i in (0, 1)] if self._target else None)
