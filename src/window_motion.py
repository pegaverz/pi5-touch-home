#!/usr/bin/env python3
"""Pi5 Touch Home – az ablakok mozgása: a mostani téglalapjából a leendőbe (a réteget a `live_home.py` adja).

A labwc nem animál, és az ablakok helyét sem árulja el. Az aktív ablak két sarkához viszont oda tudja tenni a mutatót
(`WarpCursor`, rejtett billentyűparancs az rc.xml-ben), a képernyőt fedő rétegünk pedig a belépéséből megkapja a pontos
helyet (`corners`). Így a kép az app saját, a gazda által beállított helyére érkezik, számolgatás nélkül.

A mozgó ablak (`Moving`) a képernyőképből készül: a fejléce állandó magasságú, az ikon és a cím balra, a gombok jobbra
tapadnak, a tartalma arányosan méreteződik. A végén a réteg elhalványul, alatta már a valódi ablak áll ugyanott."""
import os
import queue
import threading
from collections import namedtuple

import design as pth_design
import fs_transition as pth_fs_tr
import splitter as pth_splitter

try:
    import gi
    gi.require_version("Gsk", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import Gdk, GLib, Graphene, Gsk  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = GLib = Graphene = Gsk = None

MOVE_S = 0.26
GONE_S = 0.2            # bezárás: helyben, mint a kilépő takarásnál (design.py, ds-app-exit-out)
AIM_S = 0.08            # ennyi alatt simul bele a pályába, ha a mért hely eltér a várttól
WAIT_S = 0.5            # a mozgás után legfeljebb eddig vár a kép a lassan átrajzoló appra
HOLD_S = 0.5            # ha más ablak is van mögötte, a mozgás legfeljebb eddig várja meg a valódi háttért
FIND_S = 0.2            # ennyi alatt meg kell lennie az ablak helyének
CORNER = 10             # az rc.xml cornerRadius értéke 720 képpont magas képen
KEY_TOGGLE, KEY_PLACE = "t", "p"

Place = namedtuple("Place", "rect ssd")         # rect: az ablak a labwc fejlécével és keretével együtt; ssd: a labwc rajzolja


def corners(enters):
    """A `W-C-A-p` parancs utolsó három belépése: bal felső sarok, jobb alsó sarok, közép. Az ablak (x, y, szélesség,
    magasság) helye, vagy None, ha nem ez a három (a közép elárulja, ha az ablak kilóg a képről)."""
    if len(enters) < 3:
        return None
    (x, y), (x1, y1), (cx, cy) = enters[-3:]
    w, h = x1 - x + 1, y1 - y + 1
    if w < 2 or h < 2 or abs(cx - (x + w // 2)) > 1 or abs(cy - (y + h // 2)) > 1:
        return None
    return x, y, w, h


def outer(inner, bar, border):
    """A labwc fejlécével és keretével együtt; a mért hely ezek nélküli."""
    x, y, w, h = inner
    return x - border, y - bar - border, w + 2 * border, h + bar + 2 * border


def mix(a, b, t):
    return tuple(u + (v - u) * t for u, v in zip(a, b, strict=True))


def ease(t):
    """Gyorsan indul, lágyan áll meg."""
    return pth_fs_tr.ease_out_cubic_bezier(max(0.0, min(1.0, t)), 0.3, 0.1, 0.2, 1.0)


def off(a, b):
    """A két téglalap legnagyobb eltérése képpontban, az oldalaik szerint."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[0] + a[2] - b[0] - b[2]), abs(a[1] + a[3] - b[1] - b[3]))


def crop(shot, rect):
    """A képernyőkép egy része másolás nélkül. `shot`: (GLib.Bytes, szélesség, magasság, sorhossz, formátum)."""
    data, w, h, stride, fmt = shot
    x, y = max(0, round(rect[0])), max(0, round(rect[1]))
    cw, ch = min(w - x, round(rect[2])), min(h - y, round(rect[3]))
    part = GLib.Bytes.new_from_bytes(data, y * stride + x * 4, (ch - 1) * stride + cw * 4)
    return Gdk.MemoryTexture.new(cw, ch, getattr(Gdk.MemoryFormat, fmt), part, stride)


def grab_rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def rounded(rect, radii):
    """`radii`: egy szám, vagy (fölső, alsó) sarok."""
    top, low = radii if isinstance(radii, tuple) else (radii, radii)
    rr = Gsk.RoundedRect()
    sizes = [Graphene.Size().init(r, r) for r in (top, top, low, low)]
    rr.init(rect, *sizes)
    return rr


class Keys:
    """A rejtett parancsok sorban, saját szálon. A `wtype` indulása kb. 10 ms, a képkockák nem várhatnak rá."""

    def __init__(self):
        self._jobs, self._worker = queue.SimpleQueue(), None

    def put(self, key):
        if self._worker is None:
            self._worker = threading.Thread(target=self._loop, name="window-keys", daemon=True)
            self._worker.start()
        self._jobs.put(key)

    def _loop(self):
        while True:
            pth_splitter.press_key(self._jobs.get(), sleep_ms=5)


class Moving:
    """A mozgó ablak rajza. `src`: a kiinduló téglalap a képernyőképen, `small`: kis ablak volt-e (kerettel)."""

    def __init__(self, shot, src, ssd, small, theme, scale):
        met, pal = pth_design.wm_metrics(scale), pth_design.palette(theme)
        self.border, self.bar = met["border"], met["bar"] if ssd else 0
        self.right = met["pad_x"] + 6 * met["btn_w"] + 5 * met["gap"]      # a gombsor, az üres réssel együtt
        self.radius, self.bg, self.line = pth_design.dp(CORNER, scale), pal["bar"], pal["on"]
        self.base = None                        # ha lerakás vagy bezárás lett belőle: innen egyben kicsinyedik, fejlécestül
        self.small = 1.0 if small else 0.0      # mennyire kis ablak: a keret és a sarok ezzel megy át
        b = self.border if small and ssd else 0
        x, y, w, h = src[0] + b, src[1] + b, src[2] - 2 * b, src[3] - 2 * b
        self.head = crop(shot, (x, y, w, self.bar)) if self.bar else None
        self.body = crop(shot, (x, y + self.bar, w, h - self.bar))

    def radii(self):
        r = self.radius * self.small
        return (r, 0.0) if self.bar else (r, r)

    @staticmethod
    def _color(hx, alpha=1.0):
        c = Gdk.RGBA()
        c.parse(hx)
        c.alpha = alpha
        return c

    def draw(self, snap, rect, radii=None):
        if self.base is None:
            self._draw(snap, rect, radii)
            return
        s = rect[2] / self.base[2]
        snap.save()
        snap.translate(Graphene.Point().init(rect[0], rect[1]))
        snap.scale(s, s)
        self._draw(snap, (0.0, 0.0, self.base[2], rect[3] / s),
                   tuple(r / s for r in radii) if isinstance(radii, tuple) else radii / s)
        snap.restore()

    def _draw(self, snap, rect, radii):
        x, y, w, h = rect
        shape = rounded(grab_rect(x, y, w, h), self.radii() if radii is None else radii)
        snap.push_rounded_clip(shape)
        b = self.border * self.small if self.bar else 0.0
        x, y, w, h = x + b, y + b, w - 2 * b, h - 2 * b
        if self.head is not None:
            self._draw_head(snap, x, y, w)
        top, low = y + self.bar, h - self.bar
        tw, th = self.body.get_width(), self.body.get_height()
        s = max(w / tw, low / th)
        snap.push_clip(grab_rect(x, top, w, max(0.0, low)))
        snap.append_scaled_texture(self.body, Gsk.ScalingFilter.LINEAR, grab_rect(x, top, tw * s, th * s))
        snap.pop()
        if b > 0.0:         # a tartalom fölött: a sarkok ívén is végigfut, mint a valódi kereten
            snap.append_border(shape, [b] * 4, [self._color(self.line, min(1.0, self.small * 1.5))] * 4)
        snap.pop()

    def _draw_head(self, snap, x, y, w):
        # A betűk képpontra állnak: a mozgó fejléc kerek helyre kerül, így nem mosódik el
        x, y, tw, right = round(x), round(y), self.head.get_width(), min(self.right, w)
        edge = round(x + w)
        snap.append_color(self._color(self.bg), grab_rect(x, y, edge - x, self.bar))
        for clip, at in (((x, min(edge - x, tw) - right), x), ((edge - right, right), edge - tw)):
            snap.push_clip(grab_rect(clip[0], y, max(0.0, clip[1]), self.bar))
            snap.append_texture(self.head, grab_rect(at, y, tw, self.bar))
            snap.pop()

    def button_at(self, rect, x, y):
        """A méretgomb (jobbról a negyedik hely) alatt van-e az ujj, bőven mérve."""
        cell = self.right / 6
        cx = rect[0] + rect[2] - 3.5 * cell
        return bool(self.bar) and abs(x - cx) <= cell and rect[1] - 8 <= y <= rect[1] + self.bar * 1.4


# ------------------------------------------------------------------ a fejléc gombja
def button_path():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "pi5-touch-home", "window-size")


class Button:
    """A labwc a méretgombra és a fejléc duplakoppintására a `window-size.sh`-t futtatja, az egy csőbe ír: így a
    felület pár ezredmásodperc alatt megkapja (egy Python-parancs indulása ennek a sokszorosa)."""

    def __init__(self, on_press, path=None):
        self.path = path or button_path()
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.stop_file()
        os.mkfifo(self.path, 0o600)
        self.fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        with open(self.path + ".pid", "w", encoding="ascii") as f:
            f.write(f"{os.getpid()}\n")
        self.on_press = on_press
        self.watch = GLib.io_add_watch(self.fd, GLib.PRIORITY_HIGH, GLib.IO_IN, self._read)

    def _read(self, _fd, _cond):
        for _press in os.read(self.fd, 256).split():
            self.on_press()
        return True

    def stop_file(self):
        for p in (self.path, self.path + ".pid"):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass

    def close(self):
        GLib.source_remove(self.watch)
        os.close(self.fd)
        self.stop_file()
