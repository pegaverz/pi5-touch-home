#!/usr/bin/env python3
"""Pi5 Touch Home – jel a bal és a jobb szélen, amíg az ujj onnan befelé húz (Vissza).

A mozdulatot a lisgd hajtja végre, ez csak mutatja, mi fog történni, ezért ugyanazokkal a határokkal
dönt (szélsáv, út, idő, dőlés). Fehér csík: a húzás csinál valamit; szürke: biztosan nincs hova visszalépni.
Chromiumban nincs jel, ott a böngésző saját nyila látszik.

Az érintést a `bar_touch.py` olvasója adja (`feed`), saját szál rajzol. A jel előre elkészített kis
textúra, amelyet a kompozitor méretez, így egy képkocka csak pár üzenet. A réteg csak húzás közben
létezik (layer-shell OVERLAY, üres érintési régió, billentyűfókusz nélkül), tétlenül a szál alszik.
"""
import math
import mmap
import os
import select
import socket
import struct
import sys
import threading
import time

import bar_touch as pth_bar_touch
import design as pth_design
import settings as pth_settings
import toplevels as pth_toplevels

GESTURE_DEG = 23.0      # a lisgd tűrése; a sáv, az út és az idő határa a bar_touch.py-ban
FADE_DEG = 45.0         # eddig gyengül el a ferde húzás fénye (a szél menti görgetésnél nincs fény)
SHOW_MIN = 4.0          # ennyi befelé tett út alatt nincs réteg
STRONG_S = 0.09
WEAKEN_S = 0.15
VANISH_S = 0.18         # érvényes húzás után
RETRACT_S = 0.22        # érvénytelen húzás után
GRAY_ALPHA = 0.55
# (folt, csík): sík, színtelen, hogy bármilyen app fölött látszódjon
COLORS = {k: (pth_design.BASE["dark"]["bar"], pth_design.BASE["dark"][ink]) for k, ink in (("go", "fg"), ("idle", "dim"))}

H_DRAG_FRESH_S = 0.8    # mint a ds.H_DRAG_HOLD_S
H_DRAG_EVERY_S = 0.2
_h_drag_noted = -1e9


# ------------------------------------------------------------------ jelzések a többi folyamattól
def _rt_file(name):
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "pi5-touch-home", name)


def note_h_drag():
    """A Kezdőlap jelzi, hogy az ujj egy csúszkát vagy a kártyasort húzza: az nem Vissza lesz."""
    global _h_drag_noted
    now = time.monotonic()
    if now - _h_drag_noted < H_DRAG_EVERY_S:
        return
    _h_drag_noted = now
    try:
        with open(_rt_file("h-drag"), "w", encoding="ascii") as f:
            f.write("1")
    except (OSError, AttributeError):
        pass


def h_dragging(now=None):
    try:
        return (time.time() if now is None else now) - os.stat(_rt_file("h-drag")).st_mtime < H_DRAG_FRESH_S
    except OSError:
        return False


def note_clean_lock():
    """A takarítási zár folyamata jelzi, hogy fut (a halott folyamat fájlja nem számít)."""
    try:
        with open(_rt_file("clean-lock.pid"), "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
    except (OSError, AttributeError):
        pass


def clean_locked():
    try:
        with open(_rt_file("clean-lock.pid"), encoding="ascii") as f:
            pid = int(f.read())
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return b"clean_lock.py" in f.read()
    except (OSError, ValueError):
        return False


# ------------------------------------------------------------------ döntés
def light_kind(nav, windows, osk_open=False, blocked=False):
    """"go": a húzás csinál valamit, "idle": biztosan nem, None: ne legyen fény. A nav.go_back sorrendje.

    `windows`: az ablaklista, None: nem tudni (akkor meleg fény); `blocked`: képkeret vagy takarítási zár."""
    if blocked or nav.get("page") == "clean":
        return None
    if osk_open or nav.get("qs_open") or nav.get("panel_open") or nav.get("switcher_open") or windows is None:
        return "go"
    win = pth_toplevels.active_window(windows)
    if win is not None and win.get("fullscreen"):
        return "go"
    if win is not None and pth_toplevels.is_browser_app_id(win.get("app_id")):
        return None
    if pth_toplevels.is_home_visible(nav, windows) and not nav.get("menu", True):
        return "idle"
    return "go"


class Swipe:
    """Egy szélről indult ujj a lisgd szemével. Az egység a 720 egység magas kép képpontja."""

    def __init__(self, touch, width):
        self.touch = touch
        self.dead = False       # második ujj, csúszka: ebből már nem lesz Vissza
        zone = pth_bar_touch.GESTURE_ZONE
        self.side = "left" if touch.x0 <= zone else "right" if touch.x0 >= width - zone else None

    def expires(self):
        return self.touch.down + pth_bar_touch.GESTURE_MAX_S

    def measure(self, now):
        """(befelé tett út, az ujj magassága, elég-e a Visszához, a fény ereje 0–1)."""
        t = self.touch
        now = now if t.up is None else t.up
        dx, dy = t.x - t.x0, t.y - t.y0
        d = dx if self.side == "left" else -dx
        deg = math.degrees(math.atan2(abs(dy), d)) if d > 0 else 90.0
        if self.dead or now >= self.expires():
            return max(0.0, d), t.y, False, 0.0
        # A lisgd a 45 fokos irányt (balról fel, jobbról le) a vízszintes előtt nézi, ott hamarabb ferde
        diagonal_first = (dy < 0) == (self.side == "left")
        valid = (deg < 45.0 - GESTURE_DEG if diagonal_first else deg <= GESTURE_DEG) and math.hypot(dx, dy) >= pth_bar_touch.GESTURE_MIN
        return max(0.0, d), t.y, valid, max(0.0, min(1.0, (FADE_DEG - deg) / (FADE_DEG - GESTURE_DEG)))


def shape(d, strong=0.0):
    """A jel mérete: (vízszintes sugár, függőleges sugár, átlátszóság, a csík szélessége, a csík magassága)."""
    w = 150.0 * (1.0 - math.exp(-max(0.0, d) / 130.0))
    return (w * (0.4 + 0.1 * strong), 60.0 + 0.5 * w, min(1.0, d / 50.0) * (0.62 + 0.3 * strong),
            4.0 + 2.0 * strong, 0.8 * w)


def _toward(value, target, step):
    return min(target, value + step) if value < target else max(target, value - step)


class Light:
    """Egy húzás fénye az időben: `step` adja a következő képkockát."""

    def __init__(self, swipe, gray=False, animate=True):
        self.swipe, self.gray, self.animate = swipe, gray, animate
        self.strong, self.fade, self.back = 0.0, 1.0, 1.0
        self.busy = False       # ujjmozgás nélkül is változik még
        self.done = False
        self._t = None
        self._still = None

    def step(self, now):
        """(shape, az ujj magassága, erősség 0–1), vagy None, ha most nincs mit mutatni."""
        dt = 0.0 if self._t is None else max(0.0, min(0.05, now - self._t))
        self._t = now
        d, y, valid, power = self.swipe.measure(now)
        up = self.swipe.touch.up is not None
        if not self.animate:
            self.done = up
            if up or not valid:
                self._still = None
                return None
            if self._still is None:
                self._still = (shape(pth_bar_touch.GESTURE_MIN, 0.0 if self.gray else 1.0), y, self._alpha())
            return self._still
        want = 1.0 if valid and not self.gray else 0.0
        if up and valid:
            power, step = 0.0, dt / VANISH_S
        else:
            step = dt / WEAKEN_S
            if up:
                self.back = max(0.0, self.back - dt / RETRACT_S)
                d *= self.back ** 2
        self.strong = _toward(self.strong, want, dt / STRONG_S)
        self.fade = _toward(self.fade, power, step)
        hidden = self.fade <= 0.0 or d < SHOW_MIN
        self.done = up and hidden
        self.busy = not self.done and (up or self.fade != power or self.strong != want)
        if hidden:
            return None
        return shape(d, self.strong), y, self._alpha() * self.fade

    def _alpha(self):
        return GRAY_ALPHA if self.gray else 1.0


# ------------------------------------------------------------------ rajzolás
TEX_W, TEX_H, STRIP_H = 64, 128, 64


def _pixel(rgb, a):
    r, g, b = (round(c * a) for c in rgb)
    return bytes((b, g, r, round(255 * a)))


def _rgb(hx):
    return tuple(int(hx[i:i + 2], 16) for i in (1, 3, 5))


def glow_texture(color, mirrored=False):
    """Sík fél ellipszis a bal szélen (tükrözve a jobbon), sima széllel (ARGB, előszorzott)."""
    rgb, out = _rgb(color), bytearray()
    for j in range(TEX_H):
        v = (j + 0.5) / TEX_H * 2.0 - 1.0
        row = [_pixel(rgb, max(0.0, min(1.0, (1.0 - math.hypot(i / (TEX_W - 1), v)) * TEX_W / 2))) for i in range(TEX_W)]
        out += b"".join(reversed(row) if mirrored else row)
    return bytes(out)


def strip_texture(color):
    """Egy képpont széles csík, a két vége elhalványul."""
    rgb = _rgb(color)
    return b"".join(_pixel(rgb, min(1.0, 4.0 * min(j + 0.5, STRIP_H - j - 0.5) / STRIP_H)) for j in range(STRIP_H))


# Wayland kérések
_COMP_SURFACE, _COMP_REGION = 0, 1
_SURF_DESTROY, _SURF_ATTACH, _SURF_FRAME, _SURF_INPUT, _SURF_COMMIT, _SURF_DAMAGE = 0, 1, 3, 5, 6, 9
_LAYER_OVERLAY = 3
_ANCHOR = {"left": 1 | 4, "right": 1 | 8}      # felső sarok
_NEEDED = {"wl_compositor": 4, "wl_subcompositor": 1, "wl_shm": 1, "wp_viewporter": 1,
           "wp_alpha_modifier_v1": 1, "zwlr_layer_shell_v1": 1}
FRAME_WAIT_S = 0.05


class GlowLayer:
    """A fény Wayland-felülete: 1×1-es átlátszó réteg a sarokban, rajta két méretezett alfelület."""

    def __init__(self, display):
        self.display = display
        self.sock = None
        self._reset()

    def _reset(self):
        self.buf, self.next_id, self.free, self.ids, self.found = b"", 2, [], {}, {}
        self.colors, self.buffers, self.pool = None, {}, 0
        self.root = self.layer = self.frame_cb = 0
        self.parts = {}             # név -> (surface, subsurface, viewport, alpha)
        self.side = None
        self.configured = False
        self.sent_at = 0.0

    def _new(self):
        if self.free:
            return self.free.pop()
        self.next_id += 1
        return self.next_id - 1

    def _send(self, *msgs, fd=None):
        data = b"".join(pth_toplevels._wl_msg(oid, op, struct.pack("<" + fmt, *args) if fmt else b"")
                        for oid, op, fmt, *args in msgs)
        if fd is None:
            self.sock.sendall(data)
        else:
            socket.send_fds(self.sock, [data], [fd])

    def connect(self):
        """Kapcsolódás, ha kell; hamis, ha a kompozitor nem tudja, ami a fényhez kell."""
        if self.sock is not None:
            return bool(self.ids)
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(1.0)
            s.connect(os.path.join(rt, self.display))       # teljes útvonalnál az marad
        except OSError:
            s.close()
            raise
        self._reset()
        self.sock = s
        reg, sync = self._new(), self._new()
        self._send((1, 1, "I", reg), (1, 0, "I", sync))
        end = time.monotonic() + 1.0
        while sync not in self.free:        # a szinkron visszajelzése után a kompozitor felszabadítja
            if time.monotonic() > end:
                raise OSError("a kompozitor nem válaszol")
            self.pump(reg)
        if len(self.found) < len(_NEEDED):
            return False
        for iface, ver in _NEEDED.items():
            oid = self._new()
            name = self.found[iface]
            self.sock.sendall(pth_toplevels._wl_msg(
                reg, 0, struct.pack("<I", name) + pth_toplevels._pack_str(iface) + struct.pack("<II", ver, oid)))
            self.ids[iface] = oid
        self.ids["region"] = self._new()
        self._send((self.ids["wl_compositor"], _COMP_REGION, "I", self.ids["region"]))
        return True

    def close(self):
        if self.sock is not None:
            self.sock.close()
        self.sock = None
        self._reset()

    def pump(self, reg=None):
        """A beérkezett események; hibánál OSError."""
        data = self.sock.recv(16384)
        if not data:
            raise OSError("a kompozitor bontotta a kapcsolatot")
        self.buf += data
        while len(self.buf) >= 8:
            oid, sop = struct.unpack_from("<II", self.buf)
            size, op = sop >> 16, sop & 0xFFFF
            if size < 8:
                raise OSError("hibás Wayland-üzenet")
            if len(self.buf) < size:
                break
            msg, self.buf = self.buf[8:size], self.buf[size:]
            if oid == 1 and op == 0:
                raise OSError("Wayland-hiba: " + msg[12:].rstrip(b"\0").decode("utf-8", "replace"))
            if oid == 1:
                self.free.append(struct.unpack_from("<I", msg)[0])
            elif oid == reg and op == 0:
                iface = pth_toplevels._unpack_str(msg, 4)[0]
                if iface in _NEEDED:
                    self.found[iface] = struct.unpack_from("<I", msg)[0]
            elif oid == self.frame_cb and op == 0:
                self.frame_cb = 0
            elif oid == self.layer and self.layer and op == 0:
                self._send((oid, 6, "I", struct.unpack_from("<I", msg)[0]))
                self.configured = True
            elif oid == self.layer and self.layer and op == 1:
                self.hide()

    def set_colors(self, colors):
        """`colors`: {"go": (fény, csík), "idle": (fény, csík)}."""
        if colors == self.colors:
            return
        if self.pool:
            self._send(*((b, 0, "") for b, _w, _h in self.buffers.values()), (self.pool, 1, ""))
        tex = {"clear": (1, 1, bytes(4))}
        for kind, (glow, strip) in colors.items():
            tex[kind, "left"] = (TEX_W, TEX_H, glow_texture(glow))
            tex[kind, "right"] = (TEX_W, TEX_H, glow_texture(glow, mirrored=True))
            tex[kind, "strip"] = (1, STRIP_H, strip_texture(strip))
        blob = b"".join(t[2] for t in tex.values())
        fd = os.memfd_create("pth-edge-glow")
        try:
            os.ftruncate(fd, len(blob))
            with mmap.mmap(fd, len(blob)) as mm:
                mm[:] = blob
            self.pool = self._new()
            self._send((self.ids["wl_shm"], 0, "Ii", self.pool, len(blob)), fd=fd)
        finally:
            os.close(fd)
        self.buffers, off = {}, 0
        for key, (w, h, data) in tex.items():
            b = self._new()
            self._send((self.pool, 0, "IiiiiI", b, off, w, h, w * 4, 0))
            self.buffers[key] = (b, w, h)
            off += len(data)
        self.colors = colors

    def _show(self, side):
        ids = self.ids
        self.side, self.configured = side, False
        self.root = self._new()
        self._send((ids["wl_compositor"], _COMP_SURFACE, "I", self.root))
        self.layer = self._new()
        self.sock.sendall(pth_toplevels._wl_msg(
            ids["zwlr_layer_shell_v1"], 0, struct.pack("<IIII", self.layer, self.root, 0, _LAYER_OVERLAY)
            + pth_toplevels._pack_str("pi5-touch-home-edge-glow")))
        self._send((self.layer, 0, "II", 1, 1), (self.layer, 1, "I", _ANCHOR[side]), (self.layer, 2, "i", -1),
                   (self.layer, 4, "I", 0), (self.root, _SURF_INPUT, "I", ids["region"]), (self.root, _SURF_COMMIT, ""))
        for name in ("glow", "strip"):
            surf = self._new()
            self._send((ids["wl_compositor"], _COMP_SURFACE, "I", surf), (surf, _SURF_INPUT, "I", ids["region"]))
            sub = self._new()
            self._send((ids["wl_subcompositor"], 1, "III", sub, surf, self.root))
            view = self._new()
            self._send((ids["wp_viewporter"], 1, "II", view, surf))
            alpha = self._new()
            self._send((ids["wp_alpha_modifier_v1"], 1, "II", alpha, surf))
            self.parts[name] = (surf, sub, view, alpha)

    def waiting(self):
        """Az előző képkocka még úton van (vagy a réteg még nem kapott helyet)."""
        return (bool(self.frame_cb) or (bool(self.layer) and not self.configured)) and (
            time.monotonic() - self.sent_at < FRAME_WAIT_S)

    def draw(self, side, kind, y, geom):
        """`geom`: (fény szélessége, fél magassága, átlátszósága, csík szélessége, magassága), képpontban."""
        if self.layer and self.side != side:
            self.hide()
        if not self.layer:
            self._show(side)
            self.sent_at = time.monotonic()
        if not self.configured:
            return False
        rx, ry, a, sw, sh = geom
        msgs = []
        for name, w, h, key in (("glow", rx, 2 * ry, (kind, side)), ("strip", sw, sh, (kind, "strip"))):
            surf, sub, view, alpha = self.parts[name]
            buf, bw, bh = self.buffers[key]
            w, h = max(1, round(w)), max(1, round(h))
            msgs += [(surf, _SURF_ATTACH, "Iii", buf, 0, 0), (surf, _SURF_DAMAGE, "iiii", 0, 0, bw, bh),
                     (view, 2, "ii", w, h), (alpha, 1, "I", round(max(0.0, min(1.0, a)) * 0xFFFFFFFF)),
                     (surf, _SURF_COMMIT, ""), (sub, 1, "ii", 0 if side == "left" else 1 - w, round(y - h / 2))]
        self.frame_cb = self._new()
        self._send(*msgs, (self.root, _SURF_ATTACH, "Iii", self.buffers["clear"][0], 0, 0),
                   (self.root, _SURF_DAMAGE, "iiii", 0, 0, 1, 1), (self.root, _SURF_FRAME, "I", self.frame_cb),
                   (self.root, _SURF_COMMIT, ""))
        self.sent_at = time.monotonic()
        return True

    def hide(self):
        if not self.layer:
            return
        msgs = []
        for surf, sub, view, alpha in self.parts.values():
            msgs += [(alpha, 0, ""), (view, 0, ""), (sub, 0, ""), (surf, _SURF_DESTROY, "")]
        self._send(*msgs, (self.layer, 7, ""), (self.root, _SURF_DESTROY, ""))
        self.parts, self.root, self.layer, self.frame_cb, self.configured = {}, 0, 0, 0, False


class EdgeGlow:
    """Az érintésolvasó szálából kapja az ujjakat (`feed`), és saját szálon rajzol."""

    def __init__(self, display, geom, kind_fn):
        self.layer = GlowLayer(display)
        self.geom = geom            # {"sw", "sh"}: az osk_proxy tartja frissen
        self.kind_fn = kind_fn      # a light_kind eredménye a húzás kezdetén
        self.swipe = None           # a legutóbbi szélről indult húzás (az olvasó szála írja)
        self.light = None
        self._seen = None
        self._last = None
        self._held = None           # ugyanaz, amíg az ujj lent van
        self._many = False          # több ujj volt lent: amíg mind fel nem emelkedik, nem mozdulat
        self._wake_r = self._wake_w = -1

    def feed(self, began, live):
        """Egy képkocka az érintőkijelzőtől: az új és a lent lévő ujjak."""
        if len(live) > 1:
            self._many = True
            if self._held is not None:
                self._held.dead = True
        elif not live:
            self._many = False
        elif began and not self._many:
            sw = Swipe(began[0], 720.0 * float(self.geom["sw"]) / max(1.0, float(self.geom["sh"])))
            if sw.side is not None:
                self._held = self.swipe = sw
        if self._held is None:
            return
        if self._held.touch.up is not None:
            self._held = None
        try:
            os.write(self._wake_w, b"g")
        except OSError:
            pass

    def start(self):
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)
        threading.Thread(target=self._run, name="edge-glow", daemon=True).start()

    def _begin(self, swipe):
        """Az ujj letételekor: mire az első mozdulat megjön, a kapcsolat és a döntés kész."""
        self._seen, self._last, self.light = swipe, None, None
        kind = self.kind_fn() if self.layer.connect() else None
        if kind is None:
            return
        disp = pth_settings.load().get("display") or {}
        self.layer.set_colors(COLORS)
        self.light = Light(swipe, gray=kind == "idle", animate=bool(disp.get("animations", True)))

    def _tick(self):
        """Egy lépés; visszaadja, meddig alhat a szál (None: a következő érintésig)."""
        swipe = self.swipe
        if swipe is not None and swipe is not self._seen:
            self.layer.hide()
            self._begin(swipe)
        light = self.light
        if light is None:
            return None
        if self.layer.waiting():
            return FRAME_WAIT_S
        if not light.swipe.dead and h_dragging():
            light.swipe.dead = True
        now = pth_bar_touch.boot_now()
        frame = light.step(now)
        if light.done or frame is None:
            self.layer.hide()
            self._last = None
            if light.done:
                self.light = None
                return None
        elif frame != self._last:
            (rx, ry, a, sw, sh), y, alpha = frame
            k = float(self.geom["sh"]) / 720.0
            if self.layer.draw(light.swipe.side, "idle" if light.gray else "go", y * k,
                               (rx * k, ry * k, a * alpha, sw * k, sh * k)):
                self._last = frame
            return FRAME_WAIT_S
        if light.busy:
            return 0.016
        left = light.swipe.expires() - now
        return left + 0.001 if left > 0 else None

    def _run(self):
        wait = None
        while True:
            fds = [self._wake_r] + ([self.layer.sock] if self.layer.sock is not None else [])
            try:
                rd, _, _ = select.select(fds, [], [], wait)
                if self._wake_r in rd:
                    os.read(self._wake_r, 256)
                if self.layer.sock is not None and self.layer.sock in rd:
                    self.layer.pump()
                wait = self._tick()
            except OSError as e:
                # A kompozitor elment vagy hibát jelzett: a következő húzás újra kapcsolódik
                sys.stderr.write(f"szélfény: {e}\n")
                self.layer.close()
                self.light, wait = None, None
