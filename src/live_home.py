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

A kis ablak a saját helyéről indul és oda tér vissza (`_card`), nem nagyítódik fel. A kisebb és a teljes méret közti
váltás (`toggle`) és a kis ablak bezárása (`vanish`) is ezen a rétegen megy; a geometriája a `window_motion.py`-ban van.
Ha a kis, félre vagy negyedbe tett ablak mellett más is látszik, a lerakása (`put_down`) és a bezárása csak azt az egyet
viszi el: a réteg ilyenkor átlátszó, a mozgó kép mögött a valódi képernyő marad. Az ablakmenü félre tételének és a teljes
képernyőnek a mozgásait (`scenes`) is a réteg adja.

Ha a felhúzott ujj a Kezdőlaphoz már elég magasan megáll, az Appváltó jön elő (`_look`), és a kép a kártyájába simul
(`switcher_flight.py`). Élő kép nélkül is, akkor mozgás nélkül. Ebből a mozdulatból más már nem lesz.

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
import small_window as pth_small
import switcher_flight as pth_flight
import toplevels as pth_toplevels
import waybar_nav as pth_waybar_nav
import window_motion as pth_motion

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


def drag_frame(x0, y0, x, y, w, h, k=1.0, rest=None):
    """A húzás képe. Az ujj helye egységben, `w`×`h` a réteg képpontban, `k` egy egység képpontban, `rest`: a kis ablak
    nyugalmi képe (a teljes méretűé nélküle)."""
    rest = rest or full_frame(w, h)
    rx, ry, rw, rh = rest.card
    d = max(0.0, y0 - y)
    p = min(1.0, d / FULL_D)
    s = 1.0 - SHRINK * p
    cw, ch = rw * s, rh * s
    left = x * k - (x0 * k - rx) * s                # az ujj a kép ugyanazon pontján marad
    return Frame((left, ry + rh - LIFT * d * k - ch, cw, ch), _mix(rest.radius, RADIUS * k, min(1.0, p / 0.12)),
                 _mix(rest.zoom, 1.0, p), rest.dark * (1.0 - p), 1.0)


def _mix(a, b, t):
    if isinstance(a, tuple) or isinstance(b, tuple):        # (fölső, alsó) sarok: a kis ablaknak csak a teteje kerek
        a, b = (v if isinstance(v, tuple) else (v, v) for v in (a, b))
        return pth_motion.mix(a, b, t)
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


def small_frame(place, radius):
    """A kis ablak a helyén: mögötte a Kezdőlap a maga méretében és fényében."""
    return Frame(tuple(float(v) for v in place.rect), (radius, 0.0) if place.ssd else (radius, radius), 1.0, 0.0, 1.0)


def gone_frame(start, t, k=1.0):
    """Bezárás: a kis ablak helyben, kissé süllyedve és kicsinyedve tűnik el, mint a teljes méretű a kilépő takaráson."""
    t = max(0.0, min(1.0, t))
    e = t * t
    x, y, w, h = start.card
    s = 1.0 - 0.14 * e
    return start._replace(card=(x + w * (1 - s) / 2, y + h * (1 - s) / 2 + 28.0 * k * e, w * s, h * s), alpha=1.0 - e)


def open_frame(t, w, h, tile, rest=None):
    """Újranyitás: a kép a csempéjéből teljes méretre (`rest`: a kis ablak helyére) nő, mögötte a Kezdőlap sötétedik."""
    t = max(0.0, min(1.0, t))
    e = press_ease(t)
    full = rest or full_frame(w, h)
    return Frame(_rect(tile, full.card, e), _mix(pth_dock_layout.radius(tile[2]), full.radius, e), _mix(1.0, full.zoom, e), full.dark * e,
                 min(1.0, t / 0.3))


def start_rect(tile, icon, panel):
    """Panelről nyitott app: a csempéje, ha látszik, különben az ikonja a panelen. Mind (x, y, szélesség, magasság)."""
    if tile is None or panel is None:
        return icon
    apart = (tile[0] >= panel[0] + panel[2] or tile[0] + tile[2] <= panel[0]
             or tile[1] >= panel[1] + panel[3] or tile[1] + tile[3] <= panel[1])
    return tile if apart else icon


def back_frame(start, t, w, h, rest=None):
    """Mégse: vissza a helyére."""
    rest = rest or full_frame(w, h)
    e = pth_fs_tr.ease_out_cubic_bezier(max(0.0, min(1.0, t)))
    return Frame(_rect(start.card, rest.card, e), _mix(start.radius, rest.radius, e),
                 _mix(start.zoom, rest.zoom, e), _mix(start.dark, rest.dark, e), 1.0)


def is_black(data, w, h, stride):
    """Csupa fekete kép (védett videó, elveszett réteg): 32 bites képpontok ritkított mintájából."""
    return all(max(data[o:o + 3]) <= 6 for y in range(8, h, 16) for o in range(y * stride + 32, y * stride + w * 4, 64))


def tile_index(tiles, app_id="", pkg="", matches=None):
    """Az app csempéjének helye a látható csempék között, vagy None. `matches(app_id, leíró)`: Linux-appokhoz, mennyire
    illik rá (`running_apps.tile_rank`); a legpontosabb nyer."""
    best = where = None
    for i, t in enumerate(tiles):
        kind = t.get("type", "webapp")
        if pkg or kind == "android":
            if pkg and kind == "android" and t.get("package") == pkg:
                return i
        elif app_id and matches is not None:
            rank = matches(app_id, t)
            if rank and (best is None or rank > best):
                best, where = rank, i
    return where


def refusal(st):
    """Miért nincs élő kép: rövid ok, vagy None. `st`: a launcher pillanatnyi állapota."""
    for key in ("no_layer", "no_anim", "cpu", "first_run", "switcher", "quick_settings", "home_panel", "apps_panel",
                "photo_frame", "clean", "loading", "leaving"):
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

    def renew(self):
        """Az egész kép elavult (az appsor átköltözött)."""
        self.base, self.patches = self._render(0, 0, self.w, self.h), {}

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


class Lift:
    """Az alulról indult ujj (vagy a sávról húzott egér) útja. `over`: a megállása már eldőlt, `spent`: ebből már az Appváltó
    jött elő."""

    def __init__(self, x, y, at, mouse=False):
        self.x0, self.y0, self.x, self.y, self.down, self.mouse = x, y, x, y, at, mouse
        self.still = pth_flight.Still(x, y, at)
        self.src, self.over, self.spent = 0, False, False

    def move(self, x, y, at):
        self.x, self.y = x, y
        self.still.move(x, y, at)


class LiveHome:
    """A launcher oldala: feliratkozás az ujjra, a réteg, és a Kezdőlapra váltás."""

    def __init__(self, launcher):
        self.app = launcher
        # idle | armed (kép készül) | drag | fly (a Kezdőlapra) | back (mégse) | open (újranyitás) | hand (átadás)
        # hold (vár a mögötte lévő ablakokra) | move (méretváltás) | wait (záruló ablak) | gone (bezárult)
        # scene (félre tétel vagy teljes képernyő: `window_motion.Scenes`) | cards (áll, amíg az Appváltó átveszi)
        self.state = "idle"
        self.pics = Pictures()
        self.win = self.canvas = self._gesture = None
        self._conn, self._watch, self._retry, self._rx = None, 0, 0, b""
        self._jobs = queue.SimpleQueue()
        self._worker = None
        self._gen = 0
        self._full = self._over_bar = False
        self._size = (0, 0)
        self._tap = None        # a sávra letett, még el nem húzott ujj helye
        self._tap_at = 0.0      # a legutóbbi koppintás vége
        self._lift = None       # az alulról indult ujj a letételétől az elengedéséig (`Lift`)
        self._spent = (0.0, 0.0)        # a legutóbbi elhasznált mozdulat (`bar_touch.note_spent`)
        self._kept = None       # a koppintás képei a Kezdőlap gombnak
        self._tick = self._timeout = 0
        self._keys = pth_motion.Keys()
        self._button = None
        self._places = {}       # azonosító -> a nem teljes méretű ablak legutóbbi mért helye
        self._own = {}          # azonosító -> a saját kisebb mérete: félre tett helyről ide nem kerül
        self.scenes = pth_motion.Scenes(self)
        self._scene = None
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
        self._osk_up = False    # kint van-e a billentyűzet, tehát az ablak most feljebb és kisebb
        self._one = False       # csak az elöl lévő ablak megy el, a többi a helyén marad
        self._app_info, self._ident, self._alone = ("", ""), "", False
        self._ready_at = self._on_slow = None
        self._held = None       # panelről nyitva: az ablak előhozása a mozgás végéig vár
        self._pic = None        # a futó újranyitás képe: megszakításkor visszakerül a többi közé
        self._alpha = 1.0
        self._small, self._card, self._enters, self._then = False, None, None, None
        self._inner = self._bulk = None
        self._shot = None       # az egész képernyőkép: a többi látszó ablaké, vagy a mozgás állóképe
        self._others, self._moving, self._more, self._still = 0, None, 0, None
        self._to, self._aim, self._ssd, self._settled = None, None, True, False
        self._scene = None
        self.scenes.reset()
        self._frames = pth_motion.Frames()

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
        ptr = Gtk.EventControllerMotion()
        ptr.connect("enter", lambda _c, x, y: self._entered(x, y))
        win.add_controller(ptr)
        self.win = win

    # ---- feliratkozás
    def start(self):
        if self.win is not None:
            self._button = pth_motion.Button(self.scenes.command)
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
            try:
                kind, x, y, at = line.split()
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
        if self._button is not None:
            self._button.close()
            self._button = None
        if self.win is not None:
            self.win.destroy()
            self.win = None

    # ---- az ujj
    def _situation(self, opening=False):
        """A felület pillanatnyi állapota a döntésekhez, az ablakok és az elöl lévő: (állapot, ablakok, ablak)."""
        app, nav = self.app, self.app.nav
        wins = nav._current_windows()
        front, _key = pth_toplevels.front_window(wins)

        def _on(name, check):
            obj = getattr(app, name, None)
            return obj is not None and bool(check(obj))
        return {
            "no_layer": self.win is None or getattr(app, "win", None) is None,
            "no_anim": not (app.settings_dict().get("display") or {}).get("animations", True),
            "cpu": not pth_render_gl.is_gpu(),
            "first_run": nav.is_first_run(),
            "switcher": _on("app_switcher", lambda o: o.is_visible()),
            "quick_settings": _on("quick_settings", lambda o: o.is_visible()),
            "home_panel": _on("home_panel", lambda o: o.is_visible()),
            "apps_panel": _on("apps_panel", lambda o: o.is_visible()),
            "photo_frame": _on("photo_frame", lambda o: o.is_open()) or pth_waybar_nav.frame_swallows_touch(),
            "clean": pth_edge_glow.clean_locked(),
            "loading": not opening and _on("android_splash", lambda o: o.is_active()),
            "leaving": not opening and _on("app_exit", lambda o: o.is_active()),
            "asked": app.asked(),
            "arranging": _on("home_board", lambda o: o.arranging),
            "app": opening or front is not None,
        }, wins, front

    def _refusal(self, opening=False, one=False):
        """`opening`: újranyitáskor az előző app takarását épp leváltjuk, és nem kell, hogy app legyen elöl. `one`: csak az
        elöl lévő ablak megy el; a helye ilyenkor a billentyűzet fölött is az övé."""
        nav = self.app.nav
        st, wins, front = self._situation(opening)
        why = refusal(st)
        if why is None and not opening:
            self._full = any(w.get("fullscreen") and not w.get("minimized") for w in wins)
            fg = nav._detect_foreground_app(wins) or {}
            self._app_info = (str(front.get("app_id") or ""), str(fg.get("package") or ""))
            self._ident = str(front.get("identifier") or "")
            # A kint lévő billentyűzettel együtt készült kép nem az app képe: újranyitáskor nem használható
            shown = sum(not w.get("minimized") and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
                        for w in wins)
            osk = nav._is_osk_visible()
            # A sávról váltogatva a hátul lévő appok nincsenek lerakva: a teljes méretű úgyis eltakarja őket
            self._alone = (shown == 1 or self.app.dock.on and bool(front.get("maximized"))) and not osk
            self._small = not pth_toplevels.fills_screen(front) and (one or not osk)
            self._osk_up = osk
            self._others = shown - 1
        return why

    def _down(self, x, y, at, mouse=False):
        if self._lift is not None:
            if mouse:               # az ujj és az egér egyszerre: az ujjé az elsőbbség, abból egy művelet lesz
                return
            self._lost()
        if at < self._spent[1]:             # új mozdulat: a parancsa már nem az elhasznált előzőé
            self._spent = (self._spent[0], pth_bar_touch.note_spent(self._spent[0], at))
        self._lift = Lift(x, y, at, mouse)
        self._tap = None if mouse else (x, y)
        if self.state in ("fly", "back", "hold", "move", "scene", "wait", "gone", "cards") or self.scenes.busy():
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
        elif self._small:
            self._find()

    def _measure(self):
        mw, mh = self.app._current_monitor_size()
        self._dock_px = int(pth_ds.dp(pth_design.SIZE["wb_height"]))
        h = mh if self._full else mh - self._dock_px
        self._size = (mw, h) if mw > 0 and h > 0 else (0, 0)

    def _ask_pictures(self):
        """Az app képe a saját szálon készül, a Kezdőlapé és a sávé itt; hamis, ha a Kezdőlapé nincs meg. Ha csak egy ablak
        megy el, a háttér maga a képernyő."""
        w, h = self._size
        if w <= 0 or h <= 0 or (self._full and h <= self._dock_px):
            pth_event_log.log_event("ui", "live_skip", "live_home", why="bad_size", size=list(self._size),
                                    dock=self._dock_px, full=self._full)
            return False
        self._ask_grab()
        if self._one:
            return True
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
        if self.scenes.busy():
            return self.scenes.home(lambda: self.app.nav.go_home(reason="home_btn")) or self._fly_from_move()
        if self.moving():               # méretváltás közben: onnan repül a csempéjébe, ahol épp tart
            return self._fly_from_move()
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
            self._tex, self._home, self._dock, self._card, self._shot = kept[2:]
            self._home.resume()
            self._fly_from_full()
            return True
        return self._prepare(self._fly_from_full, fallback)

    def _prepare(self, then, fallback):
        """Kép és hely kérése; ha megvan, `then` indul, ha késik, `fallback`. Hamis, ha el sem kezdhető."""
        self._then, self._fallback = then, fallback
        if not self._ask_pictures():
            self.abort()
            return False
        if self._small:
            self._find()
        gen = self._gen

        def _late():
            if gen == self._gen and self.state == "armed":
                self._give_up("late")
            return False
        GLib.timeout_add(int((pth_motion.FIND_S if self._small else PRESS_WAIT_S) * 1000), _late)
        return True

    def _give_up(self, why):
        pth_event_log.log_event("ui", "live_skip", "live_home", why=why)
        fallback, scene = self._fallback, self.scenes.placer is not None
        self.abort()
        if fallback is not None:
            fallback()
        if scene:
            self.scenes.ended()         # ami a képre várva jött

    def _rest(self):
        """Az app nyugalmi képe: teljes méretben, vagy a kis ablak a helyén."""
        if self._card is None:
            return full_frame(*self._size)
        w, h = self._size
        tiled = pth_motion.is_tiled(self._card.rect, (0.0, 0.0, float(w), float(h)))
        return small_frame(self._card, 0.0 if tiled else self._px(pth_motion.CORNER))

    @staticmethod
    def _px(n):
        return pth_ds.dp(n)

    def _count_from_here(self):
        """A láthatatlan réteg képkockái nem számítanak a mérésbe."""
        self._frames = pth_motion.Frames()

    def _fly_from_full(self):
        self._count_from_here()
        self._frame = self._rest()
        self._open_layer()
        self._target = self._tile_rect()
        self._animate("fly")
        self._t0 = None             # az első képkockától számít
        self._arm_timeout(GONE_WAIT_S)
        self._after_shown(self._leave_app)

    def _after_shown(self, fn, ticks=2):
        """`fn` a réteg első megjelent képkockája után: addig nem változhat alatta semmi, különben átvillanna."""
        gen, self._shown_cb, self._ticks = self._gen, fn, 2 - ticks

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
        if gen != self._gen:
            return False
        if self.state == "move":        # a visszafordulás állóképe (`_reverse`)
            if self._more % 2 and shot is not None:
                self._still = self._texture(shot)
                self._turn()
            self._more = 0
            return False
        if self.state != "armed":
            return False
        now = time.monotonic()
        if shot is None or (self._wanted is not None and now - self._wanted > LATE_S):
            self._give_up("black" if shot is None else "late")
            return False
        if shot[1] <= 0 or shot[2] <= 0 or (shot[1], shot[2]) != self._size:
            pth_event_log.log_event("ui", "live_skip", "live_home", why="size_mismatch",
                                    shot=[shot[1], shot[2]], size=list(self._size))
            self._give_up("size_mismatch")
            return False
        self._shot = (GLib.Bytes.new(shot[0]), *shot[1:])
        self._tex_at = now
        if not self._small:
            self._tex = self._texture()
        try:
            self._pictures_ready()
        except Exception as e:  # noqa: BLE001  # animáció hibája nem omlaszthatja össze a felületet
            pth_event_log.log_event("ui", "live_error", "live_home", ok=False, err=f"{type(e).__name__}: {e}")
            self._give_up("error")
        return False

    def _texture(self, shot=None):
        data, w, h, stride, fmt = shot or self._shot
        return Gdk.MemoryTexture.new(w, h, getattr(Gdk.MemoryFormat, fmt),
                                     data if isinstance(data, GLib.Bytes) else GLib.Bytes.new(data), stride)

    def _pictures_ready(self):
        """Megvan a kép (és kis ablaknál a helye is): indulhat, amire kellett."""
        if self._small:
            if self._shot is None or self._card is None:
                return
            if self._tex is None:
                self._tex = pth_motion.crop(self._shot, self._card.rect)
                if self._tex is None:
                    self._give_up("empty_crop")
                    return
        if self._then is not None:
            then, self._then = self._then, None
            try:
                then()
            except Exception as e:  # noqa: BLE001  # animáció hibája nem omlaszthatja össze a felületet
                pth_event_log.log_event("ui", "live_error", "live_home", ok=False, err=f"{type(e).__name__}: {e}")
                self._give_up("error")
        elif self._wanted is not None:
            self._show()
        elif self._small:
            self._close_layer()         # a hely megvan; a réteg csak akkor kell, ha az ujj elindul

    # ---- a kis ablak helye
    def _find(self):
        """Az aktív ablak helye a labwc-től: a láthatatlan réteg a mutató belépéseiből kapja meg (`window_motion.py`)."""
        self._enters, self._inner, self._bulk = [], None, None
        if not self._tick:
            self._open_layer()
            self._after_shown(lambda: self._keys.put(pth_motion.KEY_PLACE), ticks=1)
        else:
            self._keys.put(pth_motion.KEY_PLACE)
        gen, ident = self._gen, self._ident

        def _bulk():
            size = pth_toplevels.query_toplevel_size(identifier=ident, timeout=0.3)
            GLib.idle_add(self._found, gen, None, size or (0, 0), priority=GLib.PRIORITY_HIGH)
        threading.Thread(target=_bulk, daemon=True).start()

    def _entered(self, x, y):
        if self._enters is None:
            return
        self._enters.append((round(x), round(y)))
        inner = pth_motion.corners(self._enters)
        if inner is not None:
            self._enters = None
            self._found(self._gen, inner, None)

    def _found(self, gen, inner, bulk):
        """A hely (`inner`) és az app képének mérete (`bulk`) külön érkezik. A saját fejlécű app képe az árnyékával nagyobb,
        mint az ablak; ha egyezik, a fejlécet a labwc rajzolja."""
        if gen != self._gen:
            return False
        inner, bulk = self._inner, self._bulk = inner or self._inner, bulk or self._bulk
        if inner is None or bulk is None:
            return False
        self._inner, ssd = None, bulk == inner[2:]
        met = pth_design.wm_metrics(pth_ds.current_ui_scale())
        place = pth_motion.Place(pth_motion.outer(inner, met["bar"], met["border"]) if ssd else inner, ssd)
        w, h = self.app._current_monitor_size()
        tiled = pth_motion.is_tiled(place.rect, (0.0, 0.0, float(w), float(h - self._dock_px)))
        for known in (self._places, *([] if tiled or self._osk_up else [self._own])):
            known[self._ident] = place
            while len(known) > 16:
                del known[next(iter(known))]
        if self.state == "armed":
            self._card = place
            self._pictures_ready()
        elif self.state in ("hold", "move") and self._to is not None and self._to[1] == 1.0:
            self._aim = (time.monotonic(), self._to[0], place.rect)
            self._settled = True
            if self.state == "hold":
                self._begin_move()
        return False

    # ---- méretváltás
    def moving(self):
        return self.state in ("hold", "move") or self.scenes.busy()

    @staticmethod
    def scale():
        return pth_ds.current_ui_scale()

    @staticmethod
    def now():
        return pth_bar_touch.boot_now()

    def toggle(self, grow=False):
        """A fejléc méretgombja vagy duplakoppintása: teljes méret és kis ablak között; a félre tett ablak teljes méretre nő.
        Mozgás közben visszafordul. `grow`: csak nagyítani szabad (ablakmenü)."""
        if self.scenes.again("size"):
            return
        if self.state == "move":
            self._reverse()
            return
        if self.state == "armed" and self._then is not None or self.state == "hold":
            self._more += 1
            return
        self.abort()
        why = self._refusal()
        if grow and why is None and not self._small:
            self._keys.put(pth_motion.KEY_MAX)
            return
        if why is None and (self._full or self.app.nav._is_osk_visible()):
            why = "osk"
        if why is not None:
            self._keys.put(pth_motion.KEY_MAX if grow else pth_motion.KEY_TOGGLE)
            return
        self._gen += 1
        self.state, self._first = "armed", pth_bar_touch.boot_now()
        self._measure()
        self._prepare(self._start_move, lambda: self._keys.put(pth_motion.KEY_TOGGLE))

    def _start_move(self):
        w, h = self._size
        full = (0.0, 0.0, float(w), float(h))
        scale = pth_ds.current_ui_scale()
        square = self._small and pth_motion.is_tiled(self._card.rect, full)
        if self._small:
            src, self._ssd, dst = self._card.rect, self._card.ssd, (full, 0.0)
        else:
            known, seen = self._own.get(self._ident), self._places.get(self._ident)
            src, self._ssd = full, seen.ssd if seen else True
            e, s = pth_small.EDGE, pth_small.SHARE
            dst = (known.rect if known else (w * e, h * e, w * s, h * s), 1.0)
        try:
            self._moving = pth_motion.Moving(self._shot, src, self._ssd, self._small, self.app.current_ds_theme(), scale)
        except pth_motion.EmptyCropError as e:
            pth_event_log.log_event("ui", "crop_invalid", "live_home", ok=False, err=str(e))
            self._give_up("empty_crop")
            return
        self._moving.square = square
        self._frame, self._to = Frame(tuple(float(v) for v in src), 0.0, 1.0, 0.0, 1.0), dst
        self._from_small = self._moving.small
        if self._others:                # a kép mögött más ablak is van: az élő Kezdőlap ott nem igaz
            self._drop_home()
            self._still = self._texture()
        self._open_layer()
        self._count_from_here()
        self._take_input(True)
        self._arm_timeout(3.0)
        self._after_shown(lambda: self._keys.put(pth_motion.KEY_TOGGLE))
        if self._others and not self._small:
            # Kicsinyítésnél a valódi háttér a réteg alatt áll össze: a mozgás azt várja meg, és akkor átlátszó lesz
            self.state, gen = "hold", self._gen

            def _enough():
                if gen == self._gen and self.state == "hold":
                    self.abort()
                return False
            GLib.timeout_add(int(pth_motion.HOLD_S * 1000), _enough)
            return
        self._begin_move()

    def _begin_move(self):
        if self.state == "hold":
            self._still = None
        self._animate("move")
        self._t0 = None
        self._from_small = self._moving.small
        if self._more % 2:
            self._more = 0
            GLib.idle_add(lambda gen=self._gen: (gen == self._gen and self.state == "move" and self._reverse(), False)[1])

    def _reverse(self):
        """Újra megnyomták: onnan fordul vissza, ahol tart."""
        if self._home is None and self._still is None:      # átlátszó volt: a mostani képernyő lesz az állóképe
            self._more += 1
            if self._more == 1:
                self._ask_grab()
            return
        self._turn()

    def _turn(self):
        self._more = 0
        w, h = self._size
        if self._to[1] == 1.0:
            self._to = ((0.0, 0.0, float(w), float(h)), 0.0)
        else:
            known = self._own.get(self._ident) or self._places.get(self._ident)     # a félből a saját kisebb méretére
            self._to = (known.rect, 1.0) if known else self._to
        self._aim, self._settled = None, False
        self._begin_move()
        self._arm_timeout(3.0)
        self._keys.put(pth_motion.KEY_TOGGLE)

    def window_settled(self, ident, full):
        """Az ablak a réteg alatt felvette az új méretét (`small_window.py`)."""
        if self.state not in ("hold", "move") or ident != self._ident or full != (self._to[1] == 0.0):
            return
        if full:
            self._settled = True
        else:
            self._find()                # és hol áll: oda érkezik a kép is

    def _step_move(self, t):
        rect, small = self._to
        if self._aim is not None:
            at, old, new = self._aim
            rect = pth_motion.mix(old, new, min(1.0, (time.monotonic() - at) / pth_motion.AIM_S))
        e = pth_motion.ease(t / pth_motion.MOVE_S)
        self._moving.small = self._from_small + (small - self._from_small) * e
        self._frame = self._from._replace(card=pth_motion.mix(self._from.card, rect, e), radius=self._moving.radii())
        there = pth_motion.off(self._frame.card, rect if self._aim is None else self._aim[2]) < 0.5
        if there and self._settled or t >= pth_motion.MOVE_S + pth_motion.WAIT_S:
            self._report("move" if self._settled else "move_late")
            self._frame = self._frame._replace(card=self._aim[2] if self._aim else rect)
            self._take_input(False)
            self._animate("hand")

    def _scene_frame(self):
        """Változik, amíg a jelenet mozog: ebből látszik, hogy újra kell rajzolni."""
        return (self._scene.t if self._scene.t < pth_motion.MOVE_S + 0.02 else -1.0, *(s.p for s in self._scene.shows.values()))

    def _step_scene(self, t):
        scene = self._scene
        done = scene.step(t, time.monotonic())
        self._frame = self._scene_frame()
        if done:
            self._report(self.scenes.kind + ("_late" if scene.late else ""))
            self._take_input(False)
            self._animate("hand")

    def remember_front(self):
        """A sávról egy másik appra váltanak: az elöl lévőről az ujj letételekor készült kép az ő visszatérő mozgásához kell."""
        kept = self._kept
        if kept is not None and self._refusal() is None and self._alone and kept[1] == (self._ident, self._size):
            self.pics.put(self._ident, self._pic_key(), (kept[2], kept[5]))

    def _drop_home(self):
        if self._home is not None:
            self._home.close()
            self._home = None

    def _fly_from_move(self):
        w, h = self._size
        if self._home is None:
            self._home = self._home_texture(w, h - self._dock_px if self._full else h)
            if self._home is None:
                self.abort()
                return False
        self._still, self._others, self._alone, self._press = None, 0, False, True
        self._small = False             # a kép félúton készült: újranyitáskor nem használható
        self._take_input(False)
        if self._scene is not None:     # a mozgó ablak, a háttér nélkül
            self._scene.dock = None
            self._tex, self._frame = self._scene, Frame((0.0, 0.0, float(w), float(h)), 0.0, 1.0, 0.0, 1.0)
        else:
            self._moving.base = self._frame.card
        self._target = self._tile_rect()
        self._animate("fly")
        self._t0 = None
        self._arm_timeout(GONE_WAIT_S)
        self._leave_app()
        return True

    # ---- egyetlen ablak lerakása
    def put_down(self, hide, on_done, plain):
        """Csak az elöl lévő ablak megy a csempéjébe, a mellette látszó a helyén marad. `hide` (háttérszálon) rakja le a réteg
        takarásában. Hamis, ha nem vállalja; ha a kép késik, `plain` fut."""
        if self.scenes.busy():
            return self.scenes.later(lambda: self.put_down(hide, on_done, plain) or plain())
        self.abort()
        if self._refusal(one=True) is not None or not self._small:
            return False
        self._gen += 1
        self.state, self._one, self._first = "armed", True, pth_bar_touch.boot_now()
        self._measure()

        def _start():
            self._count_from_here()
            self._frame, self._target = self._rest(), self._tile_rect()
            self.state = "wait"
            self._open_layer()
            self._arm_timeout(GONE_WAIT_S)
            if not self._osk_up:
                self.pics.put(self._ident, self._pic_key(), (self._tex, self._card))
            self._after_shown(_hide)

        def _hide():
            gen = self._gen

            def _work():
                try:
                    hide()
                except Exception as e:  # noqa: BLE001  # a réteg semmilyen hibánál nem maradhat ott
                    pth_event_log.log_event("ui", "live_error", "live_home", ok=False, err=f"{type(e).__name__}: {e}")
                GLib.idle_add(_after, gen)
            threading.Thread(target=_work, daemon=True).start()

        def _after(gen):
            on_done()
            if gen == self._gen and self.state == "wait":
                self._gone = True
                self._animate("fly")
                self._t0 = None
            return False
        return self._prepare(_start, plain)

    # ---- a kis ablak bezárása
    def vanish(self, hide, on_done, on_stay, plain, one=False):
        """`hide` (háttérszálon) bezárja az ablakot; ha eltűnt, a képe helyben enyészik el, ha maradt, `on_stay` jön.
        Hamis, ha nem vállalja; ha a kép késik, `plain` fut. `one`: mellette más is látszik, és a helyén marad."""
        def _start():
            self._then = None
            self.state = "wait"
            if self._moving is not None:
                self._moving.base = self._frame.card
            self._frame = self._frame or self._rest()
            self._arm_timeout(3.0)
            self._open_layer()
            self._take_input(True)
            self._after_shown(_hide)

        def _hide():
            gen = self._gen

            def _work():
                gone = None
                try:
                    gone = hide()
                except Exception as e:  # noqa: BLE001  # a réteg semmilyen hibánál nem maradhat ott
                    pth_event_log.log_event("ui", "live_error", "live_home", ok=False, err=f"{type(e).__name__}: {e}")
                GLib.idle_add(_after, gen, gone)
            threading.Thread(target=_work, daemon=True).start()

        def _after(gen, gone):
            if gone is False:
                if gen == self._gen:
                    self.abort()
                on_stay()
                return False
            on_done()
            if gen == self._gen and self.state == "wait":
                self._still = None
                self._animate("gone")
                self._t0 = None
            return False
        if self.scenes.busy():
            return self.scenes.later(lambda: self.vanish(hide, on_done, on_stay, plain, one) or plain())
        if one:
            self.abort()
        elif self.moving():
            if self._home is None:
                self._home = self._home_texture(*self._size)
            _start()
            return True
        if self.state != "idle" or self._refusal(one=one) is not None or not self._small:
            return False
        self._gen += 1
        self.state, self._one, self._first = "armed", one, pth_bar_touch.boot_now()
        self._measure()
        return self._prepare(_start, plain)

    def mouse(self, kind, x, y):
        """Egérrel húzzák a sávról (`bar.py`): ugyanaz történjen, mint ujjal. A lisgd erre nem szól, a Kezdőlap itt indul."""
        at = pth_bar_touch.boot_now()
        if kind == "d":
            self._down(x, y, at, mouse=True)
        elif self._lift is not None and self._lift.mouse:       # ha közben ujj érkezett, az övé a mozdulat
            {"m": self._move, "u": self._up, "c": self._lost_at}[kind](x, y, at)

    # ---- megállás
    def _watch_pause(self):
        """Figyelés csak a felfelé elindult ujjnál, és csak amíg lent van: az álló ujj nem küld eseményt."""
        lift = self._lift
        if lift is None or lift.over or lift.src or not starts(lift.x - lift.x0, lift.y0 - lift.y):
            return
        lift.src = GLib.timeout_add(pth_flight.LOOK_MS, self._look, lift)

    def _look(self, lift):
        if lift is not self._lift or lift.over:
            lift.src = 0
            return False
        if not enough(lift.x - lift.x0, lift.y0 - lift.y) or not lift.still.check(pth_bar_touch.boot_now()):
            return True
        lift.src, lift.over = 0, True
        self._paused(lift)
        return False

    def _paused(self, lift):
        st, wins, front = self._situation()
        full = any(w.get("fullscreen") and not w.get("minimized") for w in wins)
        if full and lift.y0 < 720.0 - pth_bar_touch.GESTURE_ZONE:       # teljes képernyőn ott nincs sáv: a húzás az appé
            return
        way = pth_flight.pause_way({**st, "drag": self.state == "drag", "moving": self.state not in ("idle", "armed", "drag")
                                    or self.scenes.busy()})
        pth_event_log.log_event("gesture", "pause", "live_home", way=way or "", mouse=lift.mouse, app=front is not None,
                                rise=round(lift.y0 - lift.y))
        if way is None:
            return
        lift.spent, self._tap = True, None
        if not lift.mouse:
            self._spent = (lift.down, pth_bar_touch.note_spent(lift.down))
        if way == "live":
            self.state = "cards"
            self._arm_timeout(pth_flight.GIVE_UP_S + 1.0)
            self.app.nav.open_switcher_from_live(self)
        else:
            self.abort()
            self.app.open_switcher()

    def _lifted(self, at):
        """Az ujj felment vagy elveszett. Igaz, ha a mozdulata már elhozta az Appváltót: több dolga nincs."""
        lift, self._lift = self._lift, None
        if lift is None:
            return False
        if lift.src:
            GLib.source_remove(lift.src)
        if lift.spent and not lift.mouse:
            self._spent = (lift.down, pth_bar_touch.note_spent(lift.down, at + pth_bar_touch.SPENT_S))
        return lift.spent

    def backdrop_node(self):
        """A réteg mostani képe az app képe nélkül: az Appváltó ezzel kezd ugyanúgy, ahogy a réteg abbahagyja."""
        snap, (w, h) = Gtk.Snapshot(), self._size
        self._paint(snap, float(w), float(h), self._frame._replace(alpha=0.0), self._home, self._tex, self._dock if self._full else None, 1.0)
        return snap.to_node()

    def _move(self, x, y, at):
        lift = self._lift
        if lift is not None:
            lift.move(x, y, at)
            self._watch_pause()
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
            self._shot = None
            self._ask_grab()
        elif self._tex is not None:
            self._show()

    def _keep(self):
        """Koppintás volt: ha a Kezdőlap gombot érte, a kész képekkel azonnal indulhat."""
        kept = self._kept = (self._tex_at, (self._ident, self._size), self._tex, self._home, self._dock, self._card,
                             self._shot)

        def _drop():
            if self._kept is kept:
                self._kept = None
            return False
        GLib.timeout_add(int(KEEP_S * 1000), _drop)

    def _up(self, x, y, at):
        lift = self._lift
        if self._lifted(at):
            return
        tap, self._tap = self._tap, None
        if tap is not None:
            self._tap_at = at
            if self._press or self.state in ("fly", "open", "hand") or self.state == "armed" and self._then is not None:
                self.app.on_bar_tap(*tap, False)        # a koppintás gombja megelőzte ezt a jelzést: a mozgása már megy
                return
            if self.state == "armed" and self._tex is not None:
                self._keep()
            scene = self.scenes.busy()
            app_front = scene or self.state in ("armed", "hold", "move") and not self._full
            if not scene and self.state not in ("hold", "move", "wait", "gone"):
                self.abort(keep=self._kept is not None)
            self.app.on_bar_tap(*tap, app_front)
            if self._kept is not None:          # nem a Kezdőlap gomb volt: a Kezdőlap újra megáll
                self._kept[3].close()
            return
        if self.state != "drag":
            if self.state not in ("hold", "move", "scene", "wait", "gone", "cards") and not self.scenes.busy():
                self.abort()
            if lift is not None and lift.mouse and enough(x - lift.x0, lift.y0 - y):
                self.app.nav.go_home(reason="mouse")        # az ujjnál ezt a lisgd kéri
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
        """Második ujj vagy elveszett érintés: ebből nem lesz Kezdőlap, és Appváltó sem."""
        if self._lifted(pth_bar_touch.boot_now()):
            return
        self._tap = None
        if self.state == "drag":
            self._go_back()
        elif self.state == "armed" and not self.scenes.busy():
            self.abort()

    # ---- újranyitás
    def _pic_key(self):
        mw, mh = self.app._current_monitor_size()
        return mw, mh, str(self.app.current_ds_theme())

    def open(self, win, pkg, on_shown, on_slow=None, origin=None):
        """A lerakott `win` ablak képe a csempéjéből nő ki. Hamis, ha nincs hozzá friss kép: marad a mostani út.
        `on_shown`: az ablakot csak ekkor szabad előhozni, addig a réteg még nem takar; `on_slow`: az ablak késik.
        `origin`: egy panelről nyitják, (az app ikonja a panelen, a panel helye), vagy egy app fölött a sávról, (az ikon a
        sávon, None). Ilyenkor a háttér az, ami valóban ott van
        (a csukódó panel, alatta a másik app), a Kezdőlap képe nem villan be, és az ablak a mozgás végén jön elő; ha a csempe
        nem látszik, a panel ikonja a kiindulás."""
        self.abort()
        behind = origin is not None and origin[1] is None and win and not win.get("active")     # a sávról: hátul is lehet
        if not win or not (win.get("minimized") or behind) or self._refusal(opening=True) is not None:
            return False
        ident = str(win.get("identifier") or "")
        pic = self.pics.take(ident, self._pic_key())
        if pic is None:
            return False
        self._full = False
        self._measure()
        self._app_info, self._ident = (str(win.get("app_id") or ""), pkg), ident
        if origin is None and pth_toplevels.front_window(self.app.nav._current_windows())[0] is not None:
            origin = (self._tile_rect(), None)          # a Kezdőlap mellett más ablak is látszik: az a helyén marad
        if origin is None:
            self._target, self._home = self._tile_rect(), self._home_texture(*self._size)
        else:
            front = pth_toplevels.front_window(self.app.nav._current_windows())[0]
            dock = self.app.dock
            seen = dock.shown_for(*self._app_info, pinned_idx=self._tile_index()) if dock.on else front is None      # a sávon app fölött is látszik
            self._target = start_rect(self._tile_rect() if seen else None, *origin)
        if self._target is None or origin is None and self._home is None:
            self._reset()
            return False
        self._gen += 1
        self.state, self._pic, self._on_slow = "open", pic, on_slow
        self._tex, self._card = pic
        self._first = pth_bar_touch.boot_now()
        self._t0 = None
        self._frame = open_frame(0.0, *self._size, self._target, self._rest())
        self._open_layer()
        if origin is None:
            self._after_shown(on_shown)
        else:
            self._held = on_shown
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
        return self.state == "open" or self.state == "hand" and self._scene is None

    def stop_opening(self):
        """A mozgás megáll, de az app nyitása megy tovább (az előhozása még az első képkockára várhat)."""
        fn = self._shown_cb or self._held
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
        """A réteg mozgásának árnyalói előre lefordulnak: pár képkocka egy sosem látszó képre, lépésenként egy."""
        w, h = board.space()
        shot = board.render(lambda snap: snap.append_color(_color(1.0), Graphene.Rect().init(0, 0, 64, 64)), 64, 64)

        class Still:
            @staticmethod
            def draw(snap, x, y, zoom):
                snap.append_scaled_texture(shot, Gsk.ScalingFilter.LINEAR, Graphene.Rect().init(x, y, w * zoom, h * zoom))
        for frame in (drag_frame(640.0, 700.0, 640.0, 500.0, w, h), fly_frame(full_frame(w, h), 0.8, w, h)):
            board.render(lambda snap, f=frame: self._paint(snap, w, h, f, Still, shot, None, 1.0), w, h)
            yield True
        picture, scale = (GLib.Bytes.new(bytes(w * h * 4)), w, h, w * 4, "B8G8R8X8"), pth_ds.current_ui_scale()
        moving = pth_motion.Moving(picture, (0, 0, w, h), True, False, "light", scale)
        moving.small = 0.5
        for alpha in (1.0, 0.5):
            f = Frame((w * 0.1, h * 0.1, w * 0.8, h * 0.8), moving.radii(), 1.0, 0.0, 1.0)
            board.render(lambda snap, f=f, a=alpha: self._paint(snap, w, h, f, Still, moving, None, a), w, h)
            yield True
        for scene, still, alpha in pth_motion.rehearsal(lambda rect, edge, bare: pth_motion.Moving(
                picture, rect, True, False, "light", scale, edge=edge, bare=bare), picture, w, h):
            board.render(lambda snap, s=scene, p=still, a=alpha: s.paint(snap, w, h, None if p else Still, p, a), w, h)
            yield True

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
        """Az app csempéjének ikonja a rétegen, képpontban; None, ha nincs látható csempéje. Ha az appok az alsó sávon vannak,
        ott az ikonja (kitűzött vagy kitűzetlen futó), vagy ha nem fért ki, az Összes app gomb."""
        i, dock = self._tile_index(), self.app.dock
        if dock.on:
            return dock.rect_for(*self._app_info, pinned_idx=i)
        btns = getattr(self.app, "dock_buttons", [])
        if i is None or i >= len(btns):
            return None
        ok, r = btns[i]._stand.compute_bounds(self.app.home_page)
        if not ok or r.get_width() < 8:
            return None
        return (r.get_x(), r.get_y(), r.get_width(), r.get_height())

    def _tile_index(self):
        """Hányadik kitűzött app van most a rétegen, vagy None."""
        import running_apps as pth_running
        import settings as pth_settings
        cfg = self.app.settings_dict()

        def _matches(aid, tile):
            return pth_running.tile_rank(tile, cfg, aid, loose=True)
        tiles = [t for t in cfg.get("tiles", []) if t.get("enabled", True)][:pth_settings.MAX_TILES]
        return tile_index(tiles, *self._app_info, matches=_matches)

    # ---- a réteg
    def _show(self):
        self.state = "drag"
        self._far = False
        self._step()
        self._open_layer()

    def _open_layer(self):
        # Az alsó sávon lévő ikonig a réteg a sáv fölé is leér, de ott csak a repülő kép látszik belőle
        self._over_bar = self.app.dock.on and not self._full
        LS.set_margin(self.win, LS.Edge.BOTTOM, 0 if self._full or self._over_bar else self._dock_px)
        self.win.set_visible(True)
        self._take_input(self.state == "open" or self._enters is not None)
        if not self._tick:
            self._tick = self.canvas.add_tick_callback(self._on_tick)
        self.canvas.queue_draw()

    def _close_layer(self):
        if self._tick:
            self.canvas.remove_tick_callback(self._tick)
            self._tick = 0
        self._ticks, self._shown_cb = 0, None
        if self.win is not None:
            self.win.set_visible(False)

    def _take_input(self, on):
        """Újranyitás és méretváltás közben a réteg kapja az érintést: az ablak már máshol van alatta, mint ahol a gazda
        látja. A sáv fölötti terület bal alsó képpontja kimarad: a `W-C-A-p` parancs oda lép ki."""
        surf = self.win.get_surface()
        if surf is not None:
            import cairo
            w, h = self._size
            area = cairo.Region(cairo.RectangleInt(0, 0, w, h)) if on else cairo.Region()
            area.subtract(cairo.RectangleInt(0, h - 1 - (self._dock_px if self._full else 0), 1, 1))
            surf.set_input_region(area)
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
        """Másik csempére (vagy a Kezdőlap más gombjára) koppintott, mielőtt az app odaért: az a kérés számít. A mozgó
        ablak méretgombja (ott is, ahonnan indult) visszafordítja; más koppintás ilyenkor senkié."""
        if self.state == "move":
            if any(self._moving.button_at(r, x, y) for r in (self._frame.card, self._from.card)):
                self.toggle()
            return
        if self.state == "scene":
            self.scenes.pressed(x, y)
            return
        if self.state != "open" or self._home is None or self._t0 is None or time.monotonic() - self._t0 >= OPEN_S:
            return
        btn = self._home_button(x, y)
        tx, ty, tw, th = self._target
        if btn is None or btn is self._home_button(tx + tw / 2, ty + th / 2):
            return
        self.abort()
        self.app.nav.cancel_reopening()
        btn.emit("clicked")

    def _recover_error(self, gen=None):
        """Animációs hiba után a réteg azonnal eltűnik, a függő váltás pedig lefut."""
        if gen is not None and gen != self._gen:
            return False
        pending = self._shown_cb or self._held or (self._fallback if self.state == "armed" else None)
        scene = self.scenes.placer is not None and self.state == "armed"
        self.abort()
        if pending is not None:
            try:
                pending()
            except Exception as e:  # noqa: BLE001
                pth_event_log.log_event("ui", "live_error", "live_home", ok=False, err=f"{type(e).__name__}: {e}")
        if scene:
            self.scenes.ended()
        return False

    def _on_tick(self, _w, clock):
        try:
            self._frames.note(clock)
            old = (self._frame, self._alpha)
            if self.state not in ("armed", "hold", "wait", "cards"):
                self._step()
            changed = self._home is not None and self._home.step(clock.get_frame_time() / 1e6)
            if changed or (self._frame, self._alpha) != old:
                self.canvas.queue_draw()
            self._ticks += 1
            if self._ticks >= 2 and self._shown_cb is not None:
                self._run_shown()
            return True
        except Exception as e:  # noqa: BLE001  # animációs hiba soha ne hagyjon takaró réteget vagy omoljon össze
            pth_event_log.log_event("ui", "live_error", "live_home", ok=False, state=self.state,
                                    err=f"{type(e).__name__}: {e}")
            self._recover_error()
            return False

    def _step(self):
        w, h = self._size
        if self.state == "drag":
            k = self.app._current_monitor_size()[1] / 720.0
            self._far = self._far or math.hypot(self._x - self._x0, self._y0 - self._y) > pth_bar_touch.MOVE_LIMIT
            self._frame = drag_frame(self._x0, self._y0, self._x, self._y, w, h, k, self._rest())
            return
        if self._t0 is None:
            self._t0 = time.monotonic()
        t = time.monotonic() - self._t0
        if self.state == "open":
            self._frame = open_frame(t / OPEN_S, w, h, self._target, self._rest())
            if t >= OPEN_S and self._held is not None:
                fn, self._held = self._held, None
                fn()
            if self._ready_at is None and self._shown_cb is None and self._held is None and not self._app_info[1]:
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
            self._frame = back_frame(self._from, t / BACK_S, w, h, self._rest())
            if t >= BACK_S + 0.02:
                GLib.idle_add(self._end, self._gen)
        elif self.state == "move":
            self._step_move(t)
        elif self.state == "scene":
            self._step_scene(t)
        elif self.state == "gone":
            self._frame = gone_frame(self._from, t / pth_motion.GONE_S, h / 664.0)
            if t >= pth_motion.GONE_S + 0.02:
                GLib.idle_add(self._end, self._gen)
        elif self.state == "fly":
            dur = PRESS_S if self._press else FLY_S
            self._frame = fly_frame(self._from, t / dur, w, h, self._target,
                                    **({"ease": press_ease} if self._press else {}))
            # A billentyűzet a réteg alatt csúszik le: addig takarunk
            if self._gone and t >= dur + 0.02 and (self._one or not self.app.nav._is_osk_visible()):
                GLib.idle_add(self._end, self._gen)

    def _draw(self, snap, w, h):
        try:
            if self._over_bar:
                h -= self._dock_px
            if w <= 0.0 or h <= 0.0:
                return
            if self._scene is not None and self.state in ("scene", "hand"):
                self._scene.paint(snap, w, h, self._home, self._still, self._alpha)
            elif self._frame is not None and (self._tex is not None or self._moving is not None):
                self._paint(snap, w, h, self._frame, self._home, self._moving or self._tex, self._dock if self._full else None, self._alpha)
            elif self.state == "armed":     # látható tartalom nélkül a réteg nem kap mutatót
                snap.append_color(_color(0.002), Graphene.Rect().init(0, 0, w, h))
        except Exception as e:  # noqa: BLE001  # rajzolási hiba ne omlassza össze a felületet
            pth_event_log.log_event("ui", "live_error", "live_home", ok=False, state=self.state,
                                    err=f"{type(e).__name__}: {e}")
            self._frame = self._scene = None
            if GLib is not None:
                GLib.idle_add(self._recover_error, self._gen)
            else:
                self._recover_error(self._gen)

    def _paint_others(self, snap, w, h, f):
        """A többi látszó ablak a helyén halványul el, amikor a kis ablak a Kezdőlapra megy: a képernyőképből, az elöl
        lévő helye nélkül."""
        x, y, cw, ch = self._card.rect
        if cw <= 0 or ch <= 0:
            return
        left = 1.0 - (1.0 - f.card[2] / cw) / 0.25 if self.state != "gone" else 0.0
        if self.state in ("drag", "cards", "fly", "back", "wait") and left > 0.0:
            if self._still is None:
                self._still = self._texture()
            snap.push_opacity(min(1.0, left))
            for r in ((0, 0, w, y), (0, y + ch, w, h - y - ch), (0, y, x, ch), (x + cw, y, w - x - cw, ch)):
                if r[2] > 0 and r[3] > 0:
                    snap.push_clip(Graphene.Rect().init(*r))
                    snap.append_texture(self._still, Graphene.Rect().init(0, 0, self._still.get_width(), self._still.get_height()))
                    snap.pop()
            snap.pop()

    def _paint(self, snap, w, h, f, home, tex, dock, alpha):
        """Egy képkocka. `f`: Frame, `home`: a Kezdőlap (`draw(snap, x, y, nagyítás)`), `tex`: az app képe, `dock`: a sáv
        képe vagy színe teljes képernyőn, különben None. Mozgó ablaknál `tex` maga rajzol, és ha `home` sincs, a háttér a
        képernyőkép (`_still`), vagy átlátszó: ott a valódi ablakok látszanak."""
        full = Graphene.Rect().init(0, 0, w, h)
        page_h = h - self._dock_px if dock is not None else h
        if alpha < 1.0:
            snap.push_opacity(alpha)
        snap.push_clip(full if not self._over_bar else Graphene.Rect().init(0, 0, w, h + self._dock_px))
        zw, zh = w * f.zoom, page_h * f.zoom
        snap.push_clip(Graphene.Rect().init(0, 0, w, page_h))
        if home is not None:
            home.draw(snap, (w - zw) / 2, (page_h - zh) / 2, f.zoom)
        elif self._still is not None:
            snap.append_texture(self._still, full)
        snap.pop()
        if home is not None and self._others and self._card is not None and self._moving is None:
            self._paint_others(snap, w, h, f)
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
            if f.alpha < 1.0:
                snap.push_opacity(f.alpha)
            if isinstance(tex, (pth_motion.Moving, pth_motion.Scene)):
                tex.draw(snap, f.card, f.radius)
            elif cw > 0.0 and ch > 0.0 and tex.get_width() > 0 and tex.get_height() > 0:
                snap.push_rounded_clip(pth_motion.rounded(Graphene.Rect().init(x, y, cw, ch), f.radius))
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
        if self._alone or self._small:
            self.pics.put(self._ident, self._pic_key(), (self._tex, self._card))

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
        if self._timeout:
            GLib.source_remove(self._timeout)

        def _late():
            self._timeout = 0
            if gen == self._gen:
                pth_event_log.log_event("ui", "live_timeout", "live_home", state=self.state)
                self.abort()
            return False
        self._timeout = GLib.timeout_add(int(secs * 1000), _late)

    def _end(self, gen):
        if gen == self._gen:
            if self._press or self._one and self.state == "fly":
                self._report("press" if self._press else "down")
            if self.state == "fly" and self.app.home_board is not None:
                self.app.home_board.sight.soon(time.monotonic())        # a Kezdőlap már elöl van: ne álljon meg
            scene = self._scene is not None and self.state == "hand"
            self.abort()
            if scene:
                self.scenes.ended()
        return False

    def busy(self):
        """Már a Kezdőlapra visz: a második kérés (ugyanaz a mozdulat, dupla koppintás) nem kell."""
        return (self.state == "fly" or self._press) and not self._one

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
    def _report(self, result):
        shown = self._frames.times()
        ms = fps = None
        if shown and self._first is not None:
            ms = round((shown[0] - (self._first - pth_bar_touch.boot_now() + time.monotonic())) * 1000)
        if len(shown) > 5:
            fps = round((len(shown) - 1) / max(0.001, shown[-1] - shown[0]))
        pth_event_log.log_event("ui", "live_home", "live_home", act=result, app=self._app_info[1] or self._app_info[0],
                                full=self._full, ms=ms, fps=fps,
                                late=self._frames.late(),
                                tile=[round(self._target[i] + self._target[i + 2] / 2) for i in (0, 1)] if self._target else None)
