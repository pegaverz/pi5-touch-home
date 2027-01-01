#!/usr/bin/env python3
"""Pi5 Touch Home – az ablakok mozgása: a mostani téglalapjából a leendőbe (a réteget a `live_home.py` adja).

A labwc nem animál, és az ablakok helyét sem árulja el. Az aktív ablak két sarkához viszont oda tudja tenni a mutatót
(`WarpCursor`, rejtett billentyűparancs az rc.xml-ben), a képernyőt fedő rétegünk pedig a belépéséből megkapja a pontos
helyet (`corners`). Így a kép az app saját, a gazda által beállított helyére érkezik, számolgatás nélkül.

A mozgó ablak (`Moving`) a képernyőképből készül: a fejléce állandó magasságú, az ikon és a cím balra, a gombok jobbra
tapadnak, a tartalma arányosan méreteződik. A végén a réteg elhalványul, alatta már a valódi ablak áll ugyanott.

Az ablakmenüből félre téve és teljes képernyőre váltva (`Scenes`) a végső hely előre ismert (`Scene`, `Track`). A valódi
ablakot a réteg alatt egy szál teszi a helyére; ami addig nem látszott, annak a helyén a réteg kinyílik (`Show`), és a
valódi, mögötte lévő ablak tűnik elő. A szélre húzást a labwc maga végzi, abban itt nincs dolgunk."""
import itertools
import math
import os
import queue
import threading
import time
from collections import namedtuple

import design as pth_design
import event_log as pth_event_log
import fs_transition as pth_fs_tr
import small_window as pth_small
import toplevels as pth_toplevels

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
KEY_MAX = "m"
KEY_HALF = {"left": "l", "right": "r"}
SHOW_S = 0.2            # a takarásból előjövő ablak kinyílása,
SHOW_FROM = 0.94        # ekkoráról
CELLS = 5               # a fejléc gombhelyei jobbról (design.py WM_LAYOUT), az üres réssel együtt
SLOTS = {"size": 3.5, "full": 4.5}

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


def half_rect(side, work):
    """A képernyő bal vagy jobb fele, ahová a labwc a szélre húzott ablakot teszi. `work`: a sáv fölötti terület."""
    x, y, w, h = work
    half = float(int(w) // 2)
    return (x if side == "left" else x + w - half), y, half, h


def is_tiled(rect, work, tol=2.0):
    """Fél vagy negyed helyen áll-e az ablak: ilyenkor a labwc szögletes sarkokkal rajzolja."""
    halves = [half_rect(side, work) for side in ("left", "right")]
    quarters = [(x, y + low * h / 2, w, h / 2) for x, y, w, h in halves for low in (0, 1)]
    return any(off(rect, r) <= tol for r in (*halves, *quarters))


def mix(a, b, t):
    return tuple(u + (v - u) * t for u, v in zip(a, b, strict=True))


def ease(t):
    """Gyorsan indul, lágyan áll meg."""
    return pth_fs_tr.ease_out_cubic_bezier(max(0.0, min(1.0, t)), 0.3, 0.1, 0.2, 1.0)


def off(a, b):
    """A két téglalap legnagyobb eltérése képpontban, az oldalaik szerint."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[0] + a[2] - b[0] - b[2]), abs(a[1] + a[3] - b[1] - b[3]))


class EmptyCropError(ValueError):
    """A kivágandó téglalapból semmi nem maradt a képen."""


def _finite(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def valid_rect(rect):
    """Véges, pozitív méretű `(x, y, w, h)` téglalap-e."""
    try:
        x, y, w, h = rect
    except (TypeError, ValueError):
        return False
    return all(_finite(v) for v in (x, y, w, h)) and w > 0 and h > 0


def crop_bounds(w, h, rect):
    """A `rect` téglalap a kép négy oldalára vágva: `(x, y, cw, ch)`, vagy None, ha érvénytelen vagy semmi nem marad."""
    if not (_finite(w) and _finite(h)) or w <= 0 or h <= 0 or not valid_rect(rect):
        return None
    iw, ih = int(w), int(h)
    x0, y0 = max(0, round(rect[0])), max(0, round(rect[1]))
    x1, y1 = min(iw, round(rect[0] + rect[2])), min(ih, round(rect[1] + rect[3]))
    if x1 <= x0 or y1 <= y0 or x0 >= iw or y0 >= ih:
        return None
    return x0, y0, x1 - x0, y1 - y0


def _log_crop_invalid(rect, shot=None, why="bounds"):
    info = None
    if isinstance(shot, (tuple, list)) and len(shot) >= 4:
        data, w, h, stride = shot[:4]
        size = data.get_size() if hasattr(data, "get_size") else (len(data) if data is not None else -1)
        info = [w, h, stride, size]
    pth_event_log.log_event("ui", "crop_invalid", "window_motion", ok=False, why=why, rect=repr(rect), shot=info)


def crop(shot, rect):
    """A képernyőkép egy része másolás nélkül, vagy None, ha érvénytelen vagy semmi nem marad. `shot`: (GLib.Bytes, szélesség, magasság, sorhossz, formátum)."""
    if not isinstance(shot, (tuple, list)) or len(shot) != 5:
        _log_crop_invalid(rect, shot, "shot")
        return None
    data, w, h, stride, fmt = shot
    box = crop_bounds(w, h, rect)
    if box is None or data is None or not _finite(stride) or int(stride) < int(w) * 4:
        _log_crop_invalid(rect, shot, "bounds")
        return None
    x, y, cw, ch = box
    st = int(stride)
    offset = y * st + x * 4
    length = (ch - 1) * st + cw * 4
    total = data.get_size() if hasattr(data, "get_size") else len(data)
    if offset < 0 or length <= 0 or offset + length > total:
        _log_crop_invalid(rect, shot, "buffer")
        return None
    part = GLib.Bytes.new_from_bytes(data, offset, length)
    return Gdk.MemoryTexture.new(cw, ch, getattr(Gdk.MemoryFormat, fmt), part, st)


def grab_rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def rounded(rect, radii):
    """`radii`: egy szám, vagy (fölső, alsó) sarok."""
    top, low = radii if isinstance(radii, tuple) else (radii, radii)
    rr = Gsk.RoundedRect()
    sizes = [Graphene.Size().init(r, r) for r in (top, top, low, low)]
    rr.init(rect, *sizes)
    return rr


LATE_FRAME_S = 0.025    # ennél nagyobb szünet két képkocka közt: késő kocka (a naplóba)


class Frames:
    """Egy mozgás megjelent képkockáinak ideje, a naplóhoz és az élő próbáknak."""

    def __init__(self):
        self._seen, self._first = {}, None          # a képkocka sorszáma -> a megjelenése

    def note(self, clock):
        if self._first is None:
            self._first = clock.get_frame_counter()
        for n in range(max(clock.get_history_start(), self._first, clock.get_frame_counter() - 8), clock.get_frame_counter()):
            t = clock.get_timings(n)
            if t is not None and t.get_complete() and t.get_presentation_time() > 0:
                self._seen[n] = t.get_presentation_time() / 1e6

    def times(self):
        return sorted(self._seen.values())

    def late(self):
        return sum(b - a > LATE_FRAME_S for a, b in itertools.pairwise(self.times()))


class Keys:
    """A rejtett parancsok (és az ablakok áthelyezése: hívható munka) sorban, saját szálon. A `wtype` indulása kb. 10 ms,
    a képkockák nem várhatnak rá."""

    def __init__(self):
        self._jobs, self._worker = queue.SimpleQueue(), None

    def put(self, key):
        if self._worker is None:
            self._worker = threading.Thread(target=self._loop, name="window-keys", daemon=True)
            self._worker.start()
        self._jobs.put(key)

    def _loop(self):
        while True:
            job = self._jobs.get()
            if not callable(job):
                pth_toplevels.press_key(job, sleep_ms=5)
                continue
            try:
                job()
            except Exception as e:  # noqa: BLE001  # a szál a következő kérésnek is kell
                pth_event_log.log_event("ui", "live_error", "window_motion", ok=False, err=f"{type(e).__name__}: {e}")


class Moving:
    """A mozgó ablak rajza. `src`: a kiinduló téglalap a képernyőképen, `small`: kis ablak volt-e (kerettel). `edge`: a keret
    külön, ha a sarka szögletes (félre vagy negyedbe tett ablak). `bare`: teljes képernyős, a fejléce (`head`, ha megvan a képe) kint van.
    `own`: a saját fejlécű app teteje se nagyítódjon."""

    def __init__(self, shot, src, ssd, small, theme, scale, edge=None, bare=False, head=None, own=False, fill=None):
        met, pal = pth_design.wm_metrics(scale), pth_design.palette(theme)
        self.ssd, self.fill = ssd, fill         # fill: a saját fejléc egy oszlopa, ezzel szélesedik
        self.border, self.bar = met["border"], met["bar"] if ssd or own and (not bare or head is not None) else 0
        self.right = met["pad_x"] + CELLS * met["btn_w"] + (CELLS - 1) * met["gap"]      # a gombsor, az üres réssel együtt
        self.radius, self.bg, self.line = pth_design.dp(CORNER, scale), pal["bar"], pal["on"]
        self.base = None                        # ha lerakás vagy bezárás lett belőle: innen egyben kicsinyedik, fejlécestül
        self.square = False                     # szögletes sarkú helyről indul (`is_tiled`)
        self.small = 1.0 if small else 0.0      # mennyire kis ablak: a keret és a sarok ezzel megy át
        self.edge = edge                        # a keret, ha nem a sarokkal együtt változik
        self.lift = 1.0 if bare else 0.0        # a fejléc ekkora része úszott ki fölfelé
        if not valid_rect(src):
            _log_crop_invalid(src, shot, "src")
            raise EmptyCropError(f"érvénytelen kiinduló téglalap: {src}")
        b = self.border if (small or edge) and ssd else 0
        x, y, w, h = src[0] + b, src[1] + b, src[2] - 2 * b, src[3] - 2 * b
        top = 0 if bare else self.bar
        if w <= 0 or h <= top:
            _log_crop_invalid((x, y + top, w, h - top), shot, "body_size")
            raise EmptyCropError(f"üres képkivágás: {src}")
        self.head = head if bare else crop(shot, (x, y, w, self.bar)) if self.bar > 0 else None
        if not ssd and not bare and self.head is not None and self.bar > 0:
            self.fill = crop(shot, (max(x, x + w - self.right - 1), y, 1, self.bar))
        self.body = crop(shot, (x, y + top, w, h - top))
        if self.body is None:
            raise EmptyCropError(f"üres képkivágás: {src}")

    def radii(self):
        r = 0.0 if self.square else self.radius * self.small
        return (r, 0.0) if self.ssd else (r, r)

    @staticmethod
    def _color(hx, alpha=1.0):
        c = Gdk.RGBA()
        c.parse(hx)
        c.alpha = alpha
        return c

    def draw(self, snap, rect, radii=None):
        if not valid_rect(rect):
            return
        if self.base is None:
            self._draw(snap, rect, radii)
            return
        if not valid_rect(self.base):
            return
        s = rect[2] / self.base[2]
        if not _finite(s) or s <= 0.0:
            return
        snap.save()
        snap.translate(Graphene.Point().init(rect[0], rect[1]))
        snap.scale(s, s)
        self._draw(snap, (0.0, 0.0, self.base[2], rect[3] / s),
                   tuple(r / s for r in radii) if isinstance(radii, tuple) else radii / s)
        snap.restore()

    def _draw(self, snap, rect, radii):
        if not valid_rect(rect):
            return
        x, y, w, h = rect
        shape = rounded(grab_rect(x, y, w, h), self.radii() if radii is None else radii)
        snap.push_rounded_clip(shape)
        edge = self.small if self.edge is None else self.edge
        b = self.border * edge if self.ssd else 0.0
        x, y, w, h = x + b, y + b, w - 2 * b, h - 2 * b
        if w > 0.0 and h > 0.0:
            bar = self.bar * (1.0 - self.lift)
            if bar > 0.0:
                self._draw_head(snap, x, y - self.bar * self.lift, w)
            top, low = y + bar, h - bar
            tw, th = self.body.get_width(), self.body.get_height()
            if tw > 0 and th > 0 and low > 0.0:
                s = max(w / tw, low / th)
                snap.push_clip(grab_rect(x, top, w, low))
                snap.append_scaled_texture(self.body, Gsk.ScalingFilter.LINEAR, grab_rect(x, top, tw * s, th * s))
                snap.pop()
        if b > 0.0:         # a tartalom fölött: a sarkok ívén is végigfut, mint a valódi kereten
            snap.append_border(shape, [b] * 4, [self._color(self.line, min(1.0, edge * 1.5))] * 4)
        snap.pop()

    def _draw_head(self, snap, x, y, w):
        # A betűk képpontra állnak: a mozgó fejléc kerek helyre kerül, így nem mosódik el
        x, y, right = round(x), round(y), min(self.right, w)
        edge = round(x + w)
        if self.fill is None:
            snap.append_color(self._color(self.bg), grab_rect(x, y, edge - x, self.bar))
        else:
            snap.append_scaled_texture(self.fill, Gsk.ScalingFilter.NEAREST, grab_rect(x, y, edge - x, self.bar))
        if self.head is None:
            return
        tw = self.head.get_width()
        for clip, at in (((x, min(edge - x, tw) - right), x), ((edge - right, right), edge - tw)):
            snap.push_clip(grab_rect(clip[0], y, max(0.0, clip[1]), self.bar))
            snap.append_texture(self.head, grab_rect(at, y, tw, self.bar))
            snap.pop()

    def button_at(self, rect, x, y, slot=SLOTS["size"]):
        """A méretgomb (jobbról a negyedik hely) vagy a `slot` gombja alatt van-e az ujj, bőven mérve."""
        cell = self.right / CELLS
        if not self.ssd:
            return False
        cx = rect[0] + rect[2] - slot * cell
        return bool(self.bar) and abs(x - cx) <= cell and rect[1] - 8 <= y <= rect[1] + self.bar * 1.4


# ------------------------------------------------------------------ ismert helyre
Pose = namedtuple("Pose", "rect small edge lift", defaults=(0.0, 0.0, 0.0))     # hol és milyen az ablak


class Track:
    """A mozgó ablak útja: `src` és `dst`: Pose."""

    def __init__(self, ident, moving, src, dst):
        self.ident, self.moving, self.src, self.dst = ident, moving, src, dst
        self.rect = src.rect

    def step(self, e):
        self.rect = mix(self.src.rect, self.dst.rect, e)
        self.moving.small, self.moving.edge, self.moving.lift = mix(self.src[1:], self.dst[1:], e)

    def draw(self, snap):
        self.moving.draw(snap, self.rect, self.moving.radii())


class Show:
    """Egy eddig takart ablak helye: ha a valódi ablak kész, a réteg itt halványan kinyílik."""

    def __init__(self, rect):
        self.rect, self.at, self.p = rect, None, 0.0

    def hole(self):
        x, y, w, h = self.rect
        k = SHOW_FROM + (1.0 - SHOW_FROM) * ease(self.p)
        return x + w * (1 - k) / 2, y + h * (1 - k) / 2, w * k, h * k


class Scene:
    """Egy mozgás. `waits`: az ablakok, amelyekre a végén vár. `dock`: (az alsó sáv képe vagy színe, magassága, kint
    volt-e, kint lesz-e)."""

    def __init__(self, size, track, shows=(), waits=(), dock=None):
        self.size, self.track, self.shows, self.waits, self.dock = size, track, dict(shows), set(waits), dock
        self.t = self.e = 0.0
        self.late = False

    def settled(self, what, now):
        self.waits.discard(what)
        show = self.shows.get(what)
        if show is not None and show.at is None:
            show.at = now

    def step(self, t, now):
        """Egy képkocka; igaz, ha minden a helyén van (vagy tovább már nem várunk)."""
        self.t, self.e = t, ease(t / MOVE_S)
        self.track.step(self.e)
        for show in self.shows.values():
            show.p = 0.0 if show.at is None else min(1.0, (now - show.at) / SHOW_S)
        if t < MOVE_S:
            return False
        self.late = bool(self.waits) and t >= MOVE_S + WAIT_S
        return self.late or not self.waits and all(s.p >= 1.0 for s in self.shows.values())

    def showing(self):
        return any(s.p > 0.0 for s in self.shows.values())

    def _around(self, snap, back):
        """A háttér a kinyíló helyek körül teljesen, bennük halványodva."""
        w, h = self.size
        x = 0.0
        for show in sorted(self.shows.values(), key=lambda s: s.rect[0]):
            hx, hy, hw, hh = show.hole()
            for part in ((x, 0, hx - x, h), (hx, 0, hw, hy), (hx, hy + hh, hw, h - hy - hh)):
                self._clipped(snap, part, back)
            if show.p < 1.0:
                snap.push_opacity(1.0 - show.p)
                self._clipped(snap, (hx, hy, hw, hh), back)
                snap.pop()
            x = hx + hw
        self._clipped(snap, (x, 0, w - x, h), back)

    @staticmethod
    def _clipped(snap, rect, draw):
        if rect[2] > 0 and rect[3] > 0:
            snap.push_clip(grab_rect(*rect))
            draw(snap)
            snap.pop()

    def paint(self, snap, w, h, home, still, alpha):
        full = grab_rect(0, 0, w, h)

        def _back(s):
            if home is not None:
                home.draw(s, 0.0, 0.0, 1.0)
            elif still is not None:
                s.append_texture(still, full)
        snap.push_opacity(alpha)
        snap.push_clip(full)
        self._around(snap, _back)
        self.draw(snap, (0.0, 0.0, w, h), 0.0)
        snap.pop()
        snap.pop()

    def draw(self, snap, rect, radii):
        """A mozgó ablak háttér nélkül, a `rect` helyre kicsinyítve (a Kezdőlap a mozgás közepén)."""
        if not valid_rect(rect) or self.size[0] <= 0 or self.size[1] <= 0:
            return
        snap.push_rounded_clip(rounded(grab_rect(*rect), radii))
        snap.save()
        snap.translate(Graphene.Point().init(rect[0], rect[1]))
        snap.scale(rect[2] / self.size[0], rect[3] / self.size[1])
        self.track.draw(snap)
        if self.dock is not None:
            picture, dh, src, dst = self.dock
            w, h = self.size
            y = h - dh * (src + (dst - src) * self.e)
            if y < h:
                if isinstance(picture, str):
                    snap.append_color(Moving._color(picture), grab_rect(0, y, w, dh))
                else:
                    snap.append_texture(picture, grab_rect(0, round(y), w, dh))
        snap.restore()
        snap.pop()


def rehearsal(make, picture, w, h):
    """A valódi mozgások pár kockája az árnyalók előre fordításához, sorban kirajzolandó: (jelenet, állókép vagy None,
    átlátszóság). `make(hely, keret, bare)`: egy mozgó ablak. A rajzolónak más árnyaló kell a képpontra eső, a tört és a
    lekerekített vágáshoz, ezért nem elég egyetlen kocka."""
    whole = (0.0, 0.0, float(w), float(h))
    full, left = Pose(whole), Pose(half_rect("left", whole), 0.0, 1.0)
    small = Pose((w * 0.17, h * 0.17, w * 0.66, h * 0.66), 1.0, 1.0)

    def _track(src, dst, bare=False):
        return Track("a", make(src.rect, src.edge, bare), src, dst)

    def _frames(scene, still=None):
        scene.settled("b", 0.0)
        for t, p in ((0.0, 0.0), (0.05, 0.02), (0.15, 0.1), (0.4, 0.4)):
            scene.step(t, p)
            yield scene, still, 1.0
        yield scene, still, 0.5
    yield from _frames(Scene((w, h), _track(full, left), {"b": Show(half_rect("right", whole))}))
    yield from _frames(Scene((w, h), _track(small, left)))
    bare = full._replace(lift=1.0)
    still = Gdk.MemoryTexture.new(*picture[1:3], getattr(Gdk.MemoryFormat, picture[4]), picture[0], picture[3])
    for src, dst in ((full, bare), (bare, full)):
        yield from _frames(Scene((w, h), _track(src, dst, src is bare), dock=(still, 40, 1.0, 0.0)), still if dst is bare else None)


class Placer:
    """A valódi ablak helyre tétele a réteg alatt, a parancsok szálán. `stop()` után nem nyúl hozzá."""

    def __init__(self, ident, what, new, on_settled):
        """`what`: billentyű, `full` vagy `unfull`; `new`: az ablak új mérete."""
        self.ident, self.what, self.new, self.on_settled = ident, what, new, on_settled
        self._stop, self.done = False, threading.Event()

    def stop(self):
        self._stop = True

    def __call__(self):
        try:
            self._work()
        finally:
            self.done.set()

    def _work(self):
        old = pth_toplevels.query_toplevel_size(identifier=self.ident, timeout=0.3)
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=1.0)
            hid = next((i for i, h in cli.handles.items() if h.get("identifier") == self.ident), None)
            if self._stop:
                return
            if hid is not None:
                self._place(cli, hid, self.what)
            threading.Thread(target=self._wait, args=(self.ident, old, self.new), daemon=True).start()
        finally:
            cli.close_conn()

    @staticmethod
    def _place(cli, hid, what):
        if what in ("full", "unfull"):
            cli.set_fullscreen(hid, on=what == "full")
            return
        cli.activate(hid, timeout=0.35)
        end = time.monotonic() + 0.15       # a billentyűparancs az aktív ablakra hat
        while hid in cli.handles and not cli.handles[hid].get("active") and time.monotonic() < end:
            time.sleep(0.005)
            cli.pump_nonblocking()
        if hid not in cli.handles:          # közben bezárult: a billentyű a másik ablakot vinné el
            return
        if not cli.handles[hid].get("active") and any(
                oh != hid and h.get("active") for oh, h in cli.handles.items()):
            return
        pth_toplevels.press_key(what, sleep_ms=5)

    def _wait(self, ident, old, new):
        """Az app átrajzolta-e magát: kétszer ugyanaz a mérete, és ha változnia kell, már nem a régi."""
        end, last = time.monotonic() + WAIT_S, None
        while time.monotonic() < end:
            time.sleep(pth_small.STEP_S)
            size = pth_toplevels.query_toplevel_size(identifier=ident, timeout=0.6)
            if size and size == last and (size != old or max(abs(u - v) for u, v in zip(size, new, strict=True)) <= 2):
                break
            last = size
        self.on_settled(ident)


class Scenes:
    """Az ablakmenü félre tétele és a linuxos teljes képernyő mozgásai a `live_home.py` rétegén. Ahol nincs mozgás (kikapcsolt
    animáció, késő kép, nyitott billentyűzet…), ott minden azonnal vált."""

    def __init__(self, live):
        self.live = live
        self.scene = self.placer = None
        self.kind = ""
        self._more, self._next = 0, None
        self._head = None       # a teljes képernyőre vitt ablak fejléce és a sáv: (azonosító, téma, szélesség, fejléc, sáv)

    # ---- kérések
    def command(self, line):
        cmd, _sp, arg = line.partition(" ")
        if cmd in ("size", "max"):
            self.live.toggle(grow=cmd == "max")
        elif cmd in ("full", "unfull"):
            if not self.again("full"):
                self.full(on=False if cmd == "unfull" else None)
        elif cmd == "half" and not self.again(cmd):
            self.half("right" if arg == "right" else "left")

    def busy(self):
        return self.live.state == "scene" or self.live.state == "armed" and self.placer is not None

    def again(self, kind):
        """Mozgás közben ugyanaz a gomb: a végén fordul (kétszer nyomva semmi); más kérés ilyenkor nem számít."""
        if not self.busy():
            return False
        self._more ^= kind == self.kind
        return True

    def pressed(self, x, y):
        slot = SLOTS.get(self.kind)
        track = self.scene.track
        if slot and any(track.moving.button_at(r, x, y, slot) for r in (track.rect, track.src.rect)):
            self.again(self.kind)

    # ---- mi hol van
    def _wins(self):
        """(az elöl lévő ablak, látszik-e mögötte vagy mellette másik)."""
        wins = [w for w in self.live.app.nav._current_windows()
                if not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))]
        front = pth_toplevels.front_window(wins)[0]
        return front, any(not w.get("minimized") for w in wins if w is not front)

    def _client(self, rect, edge=True):
        """A labwc fejlécével rajzolt ablak tartalmának mérete a helyén."""
        met = pth_design.wm_metrics(self.live.scale())
        b = 2 * met["border"] * edge
        return round(rect[2]) - b, round(rect[3]) - b - met["bar"]

    def _work(self):
        w, h = self.live.app._current_monitor_size()
        return 0.0, 0.0, float(w), float(h - self.live._px(pth_design.SIZE["wb_height"]))

    def _pose(self, win):
        """A `win` mostani (teljes képernyőnél a visszatérő) helye, vagy None, ha nem tudható."""
        if win.get("maximized"):
            return Pose(self._work())
        place = self.live._places.get(win.get("identifier"))
        if place is None:
            return None
        return Pose(tuple(map(float, place.rect)), 0.0 if is_tiled(place.rect, self._work()) else 1.0, 1.0)

    def _ssd(self, ident):
        place, small = self.live._places.get(ident), getattr(self.live.app, "small_windows", None)
        return place.ssd if place is not None else small is None or not small.own_header(ident)

    def _moving(self, ident, pose, **kw):
        live = self.live
        return Moving(live._shot, pose.rect, self._ssd(ident), pose.small > 0.0, live.app.current_ds_theme(), live.scale(),
                      edge=pose.edge, own=True, **kw)

    # ---- a menet
    def _refused(self, full=False):
        """A réteg elölről; igaz, ha most nem lehet mozgás."""
        live = self.live
        live.abort()
        self._more, self._next = 0, None
        return live._refusal() is not None or live.app.nav._is_osk_visible() or bool(live._full) != full

    def _begin(self, kind, start, placer, full=False):
        """Kép kérése; ha kész, `start()` adja a jelenetet (`Scene`), és a `placer` a réteg alatt dolgozik. Ha a kép késik,
        a `placer` mozgás nélkül teszi meg ugyanazt."""
        live = self.live
        self.kind, self.placer = kind, placer
        live._gen += 1
        live.state, live._first, live._full = "armed", live.now(), full
        live._measure()

        def _start():
            try:
                scene = start()
            except EmptyCropError as e:
                pth_event_log.log_event("ui", "crop_invalid", "window_motion", ok=False, kind=kind, err=str(e))
                live._give_up("empty_crop")
                return
            except Exception as e:  # noqa: BLE001  # animáció hibája soha ne állítsa meg a felületet
                pth_event_log.log_event("ui", "live_error", "window_motion", ok=False, kind=kind, err=f"{type(e).__name__}: {e}")
                live._give_up("error")
                return
            self._play(scene)
            live._after_shown(lambda: live._keys.put(placer))
        if not live._prepare(_start, lambda: live._keys.put(placer)):
            live._keys.put(placer)

    def _play(self, scene):
        live = self.live
        self.scene = live._scene = scene
        live._small = False
        live._frame = live._scene_frame()
        live._open_layer()
        live._count_from_here()
        live._take_input(True)
        live._arm_timeout(3.0)
        live._animate("scene")
        live._t0 = None

    def _settled(self, what):
        if self.scene is not None and self.live.state in ("scene", "hand"):
            self.scene.settled(what, time.monotonic())
        return False

    def _from_thread(self, ident):
        GLib.idle_add(self._settled, ident, priority=GLib.PRIORITY_HIGH)

    def reset(self):
        """A réteg eltűnt. A megkezdett áthelyezés befejeződik, hogy az ablakok ne maradjanak félúton."""
        self.scene = self.placer = None

    def ended(self):
        """A mozgás végigment: ami közben jött, az most következik."""
        kind, more, then = self.kind, self._more, self._next
        self._more, self._next = 0, None
        if then is not None:
            then()
        elif more and kind != "half":
            self.command(kind)

    def later(self, fn):
        self._next = fn
        return True

    def home(self, again):
        """Kezdőlap a mozgás közepén: a kép onnan repül el, ahol tart. Ha a takart ablak már előtűnt, előbb befejeződik."""
        if self.live.state != "scene" or self.scene.showing():
            return self.later(again)
        if self.placer is not None:
            self.placer.stop()
        return False

    def wait_placed(self):
        """Háttérszálból, a lerakás előtt: a félbehagyott áthelyezés már ne hozzon elő ablakot."""
        placer = self.placer
        if placer is not None and placer._stop:
            placer.done.wait(0.5)

    # ---- félre (ablakmenü)
    def half(self, side):
        """Az elöl lévő ablak a képernyő bal vagy jobb felére, mint a szélre húzva."""
        front, behind = self._wins()
        if front is None or pth_toplevels.is_android_app_id(front.get("app_id")):
            return
        ident, dst = front["identifier"], Pose(half_rect(side, self._work()), 0.0, 1.0)
        placer = Placer(ident, KEY_HALF[side], self._client(dst.rect), self._from_thread)
        # Másik látszó ablak mellől indulva a háttér nem ismert: ott azonnal vált, mint a húzás végén
        if self._refused() or behind and not front.get("maximized"):
            self.live._keys.put(placer)
            return

        def _start():
            src = self._pose(front)
            if src is None or not valid_rect(src.rect):
                raise EmptyCropError(f"ismeretlen ablakhely (half): {src}")
            shows = {ident: Show(half_rect("right" if side == "left" else "left", self._work()))} if behind else {}
            return Scene(self.live._size, Track(ident, self._moving(ident, src), src, dst), shows, {ident})
        self._begin("half", _start, placer)

    # ---- teljes képernyő
    def full(self, on=None):
        """Linuxos ablak a helyéről a teljes képernyőre, vagy vissza; `on` nélkül vált."""
        front, behind = self._wins()
        if front is None:
            return
        now = bool(front.get("fullscreen"))
        on = not now if on is None else on
        if on == now or pth_toplevels.is_android_app_id(front.get("app_id")):
            return
        ident = front["identifier"]
        placer = Placer(ident, "full" if on else "unfull", (0, 0), self._from_thread)
        if self._refused(full=now) or not on and self._pose(front) is None:      # odafelé a helyét most mérjük meg
            self.live._keys.put(placer)
            return
        self._begin("full", (lambda: self._grow_full(front)) if on else (lambda: self._shrink_full(front, behind)), placer, full=True)

    def _grow_full(self, front):
        live, ident = self.live, front["identifier"]
        w, h = live._size
        if w <= 0 or h <= 0:
            raise EmptyCropError(f"érvénytelen képernyőméret (full): {live._size}")
        src = self._pose(front)
        if src is None or not valid_rect(src.rect):
            raise EmptyCropError(f"ismeretlen kiinduló hely (full): {src}")
        moving = self._moving(ident, src)
        dh = live._dock_px
        dock = (crop(live._shot, (0, h - dh, w, dh)) if dh > 0 else None) or live._dock_strip()
        self._head = (ident, live.app.current_ds_theme(), w, moving.head, moving.fill, dock)
        live._drop_home()
        live._still = live._texture()
        return Scene(live._size, Track(ident, moving, src, Pose((0.0, 0.0, float(w), float(h)), 0.0, 0.0, 1.0)), waits={ident},
                     dock=(dock, dh, 1.0, 0.0))

    def _shrink_full(self, front, behind):
        live, ident = self.live, front["identifier"]
        w, h = live._size
        if w <= 0 or h <= 0:
            raise EmptyCropError(f"érvénytelen képernyőméret (unfull): {live._size}")
        head, fill, dock = None, None, live._dock_strip()
        kept, self._head = self._head, None
        if kept is not None and kept[:3] == (ident, live.app.current_ds_theme(), w):
            head, fill, dock = kept[3:]
        dst, src = self._pose(front), Pose((0.0, 0.0, float(w), float(h)), 0.0, 0.0, 1.0)
        if dst is None or not valid_rect(dst.rect):
            raise EmptyCropError(f"ismeretlen célhely (unfull): {dst}")
        track = Track(ident, self._moving(ident, src, bare=True, head=head, fill=fill), src, dst)
        return Scene(live._size, track, {ident: Show(self._work())} if behind and not front.get("maximized") else {}, {ident},
                     (dock, live._dock_px, 0.0, 1.0))

    def forget(self, wins):
        """Az ablaklista változott: a már nem teljes képernyős ablak fejlécének képe nem kell."""
        if self._head is not None and not self.busy() and not any(
                w.get("identifier") == self._head[0] and w.get("fullscreen") for w in wins or ()):
            self._head = None


# ------------------------------------------------------------------ a fejléc gombja
class Button:
    """A labwc a fejléc gombjaira és duplakoppintására a `window-size.sh`-t futtatja, az egy csőbe ír: így a felület pár
    ezredmásodperc alatt megkapja (egy Python-parancs indulása ennek a sokszorosa). Ide szól a `nav.py` is."""

    def __init__(self, on_press, path=None):
        self.path = path or pth_toplevels.ui_pipe()
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.stop_file()
        os.mkfifo(self.path, 0o600)
        self.fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        with open(self.path + ".pid", "w", encoding="ascii") as f:
            f.write(f"{os.getpid()}\n")
        self.on_press = on_press
        self.watch = GLib.io_add_watch(self.fd, GLib.PRIORITY_HIGH, GLib.IO_IN, self._read)

    def _read(self, _fd, _cond):
        for line in os.read(self.fd, 1024).decode("utf-8", "replace").splitlines():
            try:
                self.on_press(line.strip())
            except Exception as e:  # noqa: BLE001  # hibás parancs ne állítsa le a figyelőt és ne omoljon össze a felület
                pth_event_log.log_event("ui", "live_error", "window_motion", ok=False, line=line.strip(),
                                        err=f"{type(e).__name__}: {e}")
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
