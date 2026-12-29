#!/usr/bin/env python3
"""Pi5 Touch Home – az ablakok mozgása: a mostani téglalapjából a leendőbe (a réteget a `live_home.py` adja).

A labwc nem animál, és az ablakok helyét sem árulja el. Az aktív ablak két sarkához viszont oda tudja tenni a mutatót
(`WarpCursor`, rejtett billentyűparancs az rc.xml-ben), a képernyőt fedő rétegünk pedig a belépéséből megkapja a pontos
helyet (`corners`). Így a kép az app saját, a gazda által beállított helyére érkezik, számolgatás nélkül.

A mozgó ablak (`Moving`) a képernyőképből készül: a fejléce állandó magasságú, az ikon és a cím balra, a gombok jobbra
tapadnak, a tartalma arányosan méreteződik. A végén a réteg elhalványul, alatta már a valódi ablak áll ugyanott.

Osztott nézetben és teljes képernyőre váltva (`Scenes`) egy kép (`Scene`) több ablakot is mozgat (`Track`). Itt a végső
helyek a `splitter.py` elrendezéséből ismertek. A valódi ablakokat a réteg alatt egy szál teszi a helyükre; ami addig nem
látszott, annak a helyén a réteg kinyílik (`Show`), és a kész, valódi ablak tűnik elő."""
import itertools
import math
import os
import queue
import subprocess
import sys
import threading
import time
from collections import namedtuple

import design as pth_design
import event_log as pth_event_log
import fs_transition as pth_fs_tr
import small_window as pth_small
import splitter as pth_splitter
import toplevels as pth_toplevels
import window_pairs as pth_pairs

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
SHOW_S = 0.2            # a takarásból előjövő ablak kinyílása,
SHOW_FROM = 0.94        # ekkoráról
DRAWN_S = 0.06
STRIP_S = 1.5           # az elválasztó csíkja legfeljebb eddig pótolja az induló osztót
SLOTS = {"size": 3.5, "split": 4.5, "full": 5.5}       # a fejléc gombjainak helye jobbról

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
                pth_splitter.press_key(job, sleep_ms=5)
                continue
            try:
                job()
            except Exception as e:  # noqa: BLE001  # a szál a következő kérésnek is kell
                pth_event_log.log_event("ui", "live_error", "window_motion", ok=False, err=f"{type(e).__name__}: {e}")


class Moving:
    """A mozgó ablak rajza. `src`: a kiinduló téglalap a képernyőképen, `small`: kis ablak volt-e (kerettel). `edge`: a keret
    külön, ha a sarka szögletes (osztott nézet). `bare`: teljes képernyős, a fejléce (`head`, ha megvan a képe) kint van.
    `own`: a saját fejlécű app teteje se nagyítódjon."""

    def __init__(self, shot, src, ssd, small, theme, scale, edge=None, bare=False, head=None, own=False, fill=None):
        met, pal = pth_design.wm_metrics(scale), pth_design.palette(theme)
        self.ssd, self.fill = ssd, fill         # fill: a saját fejléc egy oszlopa, ezzel szélesedik
        self.border, self.bar = met["border"], met["bar"] if ssd or own and (not bare or head is not None) else 0
        self.right = met["pad_x"] + 6 * met["btn_w"] + 5 * met["gap"]      # a gombsor, az üres réssel együtt
        self.radius, self.bg, self.line = pth_design.dp(CORNER, scale), pal["bar"], pal["on"]
        self.base = None                        # ha lerakás vagy bezárás lett belőle: innen egyben kicsinyedik, fejlécestül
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
        r = self.radius * self.small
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
        cell = self.right / 6
        if not self.ssd:
            return False
        cx = rect[0] + rect[2] - slot * cell
        return bool(self.bar) and abs(x - cx) <= cell and rect[1] - 8 <= y <= rect[1] + self.bar * 1.4


# ------------------------------------------------------------------ több ablak egyszerre
Pose = namedtuple("Pose", "rect small edge lift", defaults=(0.0, 0.0, 0.0))     # hol és milyen az ablak


def overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


class Track:
    """Egy mozgó ablak útja: `src` és `dst`: Pose. `gone`: helyben eltűnik (bezárták)."""

    def __init__(self, ident, moving, src, dst):
        self.ident, self.moving, self.src, self.dst = ident, moving, src, dst
        self.rect, self.gone, self.alpha = src.rect, False, 1.0

    def step(self, e, t):
        if self.gone:
            t = min(1.0, t / GONE_S) ** 2
            (x, y, w, h), k = self.src.rect, 1.0 - 0.14 * t
            self.moving.base = self.src.rect
            self.rect, self.alpha = (x + w * (1 - k) / 2, y + h * (1 - k) / 2, w * k, h * k), 1.0 - t
            return
        self.rect = mix(self.src.rect, self.dst.rect, e)
        self.moving.small, self.moving.edge, self.moving.lift = mix(self.src[1:], self.dst[1:], e)

    def draw(self, snap):
        if self.alpha > 0.0:
            snap.push_opacity(self.alpha)
            self.moving.draw(snap, self.rect, self.moving.radii())
            snap.pop()


class Show:
    """Egy eddig takart ablak helye: ha a valódi ablak kész, a réteg itt halványan kinyílik."""

    def __init__(self, rect):
        self.rect, self.at, self.p = rect, None, 0.0

    def hole(self):
        x, y, w, h = self.rect
        k = SHOW_FROM + (1.0 - SHOW_FROM) * ease(self.p)
        return x + w * (1 - k) / 2, y + h * (1 - k) / 2, w * k, h * k


class Scene:
    """Egy közös mozgás. `waits`: az ablakok, amelyekre a végén vár. `strip`: az osztó helye (honnan, hova, képe vagy None,
    színe, eleve látszik-e); `divider`: jön-e oda osztó: a csík a mozgás után is kint marad, amíg az a helyére ér. `dock`: (az alsó sáv képe vagy színe, magassága, kint volt-e, kint lesz-e)."""

    def __init__(self, size, tracks=(), shows=(), waits=(), strip=None, dock=None, ghost=None, divider=False):
        self.size, self.tracks, self.shows, self.waits = size, list(tracks), dict(shows), set(waits)
        self.strip, self.dock, self.ghost = strip, dock, ghost
        self.t = self.e = 0.0
        self.divider, self.filled = divider, 1.0 if divider else 0.0         # a csík a mozgás után: 1, amíg nincs osztó
        self.held = False       # áll, amíg az ablak bezárul
        self.late, self.ready_at = False, 0.0

    def settled(self, what, now):
        self.waits.discard(what)
        if what == "ready":
            self.divider = False
        show = self.shows.get(what)
        if show is not None and show.at is None:
            show.at = now

    def step(self, t, now):
        """Egy képkocka; igaz, ha minden a helyén van (vagy tovább már nem várunk)."""
        self.t, self.e = t, ease(t / MOVE_S)
        for tr in self.tracks:
            tr.step(self.e, t)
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

    def _draw_strip(self, snap):
        src, dst, picture, hx, solid = self.strip
        x, y, w, h = mix(src, dst, self.e)
        if picture is not None:
            snap.append_texture(picture, grab_rect(round(x), y, w, h))
            return
        p = 1.0 if solid else max((s.p for s in self.shows.values()), default=0.0)      # a pár második tagjával jön elő
        if p > 0.0:
            snap.append_color(Moving._color(hx, p), grab_rect(round(x), y, w, h))

    def fade(self, t, hand):
        """A mozgás utáni áttűnés; igaz, ha vége. Az induló osztó helyét addig a csík pótolja."""
        if self.divider and t < STRIP_S:
            self.ready_at = t
        elif self.filled > 0.0:         # az osztó a jelzése után még kirajzolja magát
            self.filled = min(1.0, max(0.0, 1.0 - (t - self.ready_at - DRAWN_S) / hand))
        return t >= hand and self.filled <= 0.0

    def paint(self, snap, w, h, home, still, alpha):
        full = grab_rect(0, 0, w, h)

        def _back(s):
            if home is not None:
                home.draw(s, 0.0, 0.0, 1.0)
            elif still is not None:
                s.append_texture(still, full)
            if self.ghost is not None and self.t < SHOW_S:              # a többi ablak, amely most kerül takarásba
                s.push_opacity(1.0 - self.t / SHOW_S)
                s.append_texture(self.ghost, full)
                s.pop()
        snap.push_opacity(alpha)
        snap.push_clip(full)
        self._around(snap, _back)
        self.draw(snap, (0.0, 0.0, w, h), 0.0)
        snap.pop()
        snap.pop()
        if alpha < 1.0 and self.filled > 0.0:
            snap.push_opacity(self.filled)
            self._draw_strip(snap)
            snap.pop()

    def draw(self, snap, rect, radii):
        """A mozgó ablakok háttér nélkül, a `rect` helyre kicsinyítve (a Kezdőlap a mozgás közepén)."""
        if not valid_rect(rect) or self.size[0] <= 0 or self.size[1] <= 0:
            return
        snap.push_rounded_clip(rounded(grab_rect(*rect), radii))
        snap.save()
        snap.translate(Graphene.Point().init(rect[0], rect[1]))
        snap.scale(rect[2] / self.size[0], rect[3] / self.size[1])
        if self.strip is not None:
            self._draw_strip(snap)
        for tr in self.tracks:
            tr.draw(snap)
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
    full, x = Pose((0.0, 0.0, float(w), float(h))), round(w * 0.51)
    left, right = Pose((0.0, 0.0, w - x, float(h)), 0.0, 1.0), Pose((float(x), 0.0, w - x, float(h)), 0.0, 1.0)
    small, div = Pose((w * 0.17, h * 0.17, w * 0.66, h * 0.66), 1.0, 1.0), (w - x, 0.0, 2 * x - w, float(h))

    def _track(src, dst, bare=False):
        return Track("a", make(src.rect, src.edge, bare), src, dst)

    def _frames(scene, still=None):
        scene.settled("b", 0.0)
        for t, p in ((0.0, 0.0), (0.05, 0.02), (0.15, 0.1), (0.4, 0.4)):
            scene.step(t, p)
            yield scene, still, 1.0
        yield scene, still, 0.5
    show, strip = {"b": Show(right.rect)}, (div, div, None, "#808080", False)
    yield from _frames(Scene((w, h), [_track(full, left)], show, strip=strip))
    yield from _frames(Scene((w, h), [_track(small, left)], {"b": Show(right.rect)}, strip=strip))
    yield from _frames(Scene((w, h), [_track(right, left), _track(left, right)], strip=(div, div, crop(picture, div), "", True)))
    closed = _track(right, right)
    closed.gone = True
    yield from _frames(Scene((w, h), [closed, _track(left, full)]))
    bare = full._replace(lift=1.0)
    still = Gdk.MemoryTexture.new(*picture[1:3], getattr(Gdk.MemoryFormat, picture[4]), picture[0], picture[3])
    for src, dst in ((full, bare), (bare, full)):
        yield from _frames(Scene((w, h), [_track(src, dst, src is bare)], dock=(still, 40, 1.0, 0.0)), still if dst is bare else None)


class Placer:
    """A valódi ablakok helyre tétele a réteg alatt, a parancsok szálán. `stop()` után nem nyúl több ablakhoz."""

    def __init__(self, steps, on_settled, before=None, after=None):
        """`steps`: [(azonosító, teendő, az új mérete, vagy None, ha nem változik)], az utolsó kapja a fókuszt; a teendő billentyű, `max`,
        `full`, `unfull` vagy None (csak előhozás)."""
        self.steps, self.on_settled, self.before, self.after = steps, on_settled, before, after
        self._stop, self.done = False, threading.Event()

    def stop(self):
        self._stop = True

    def __call__(self):
        try:
            self._work()
        finally:
            self.done.set()

    def _work(self):
        old = {i: pth_toplevels.query_toplevel_size(identifier=i, timeout=0.3) for i, _k, new in self.steps if new}
        if self.before is not None and not self._stop:
            self.before()
        if not self.steps:
            return
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=1.0)
            ids = {h.get("identifier"): hid for hid, h in cli.handles.items()}
            for ident, what, new in self.steps:
                if self._stop:
                    return
                if ids.get(ident) is not None:
                    self._place(cli, ids[ident], what)
                threading.Thread(target=self._wait, args=(ident, old.get(ident), new), daemon=True).start()
        finally:
            cli.close_conn()
        if self.after is not None and not self._stop:
            self.after()

    @staticmethod
    def _place(cli, hid, what):
        if what in ("full", "unfull"):
            cli.set_fullscreen(hid, on=what == "full")
            return
        if what == "max":
            cli.set_maximized(hid, on=True)
        cli.activate(hid, timeout=0.35)
        if what in (None, "max"):
            return
        end = time.monotonic() + 0.15       # a billentyűparancs az aktív ablakra hat
        while hid in cli.handles and not cli.handles[hid].get("active") and time.monotonic() < end:
            time.sleep(0.005)
            cli.pump_nonblocking()
        if hid not in cli.handles:          # közben bezárult: a billentyű a másik ablakot vinné el
            return
        if not cli.handles[hid].get("active") and any(
                oh != hid and h.get("active") for oh, h in cli.handles.items()):
            return
        pth_splitter.press_key(what, sleep_ms=5)

    def _wait(self, ident, old, new=None):
        """Az app átrajzolta-e magát: kétszer ugyanaz a mérete, és ha változnia kell, már nem a régi."""
        end, last = time.monotonic() + WAIT_S, None
        while time.monotonic() < end:
            time.sleep(pth_small.STEP_S)
            size = pth_toplevels.query_toplevel_size(identifier=ident, timeout=0.6)
            if size and size == last and (size != old or new and max(abs(u - v) for u, v in zip(size, new, strict=True)) <= 2):
                break
            last = size
        self.on_settled(ident)


class Scenes:
    """Az osztott nézet és a linuxos teljes képernyő mozgásai a `live_home.py` rétegén. Ahol nincs mozgás (kikapcsolt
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
        if cmd == "ready":
            self._settled("ready")
        elif cmd == "alone":
            self._alone(arg)
        elif cmd in ("size", "max"):
            self.live.toggle(grow=cmd == "max")
        elif cmd in ("split", "swap", "ratio", "full", "unfull"):
            kind = {"swap": "split", "unfull": "full"}.get(cmd, cmd)
            if not self.again(kind):
                if cmd == "ratio":
                    try:
                        val = float(arg)
                    except ValueError:
                        return
                    if not math.isfinite(val):
                        return
                    self.swap(ratio=val)
                else:
                    {"split": self.split, "swap": self.swap, "full": self.full,
                     "unfull": lambda: self.full(on=False)}[cmd]()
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
        if slot and any(t.moving.button_at(r, x, y, slot) for t in self.scene.tracks for r in (t.rect, t.src.rect)):
            self.again(self.kind)

    # ---- mi hol van
    def _wins(self):
        nav = self.live.app.nav
        wins = [w for w in nav._current_windows() if w.get("app_id") != pth_splitter.SPLIT_APP_ID
                and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))]
        front = pth_toplevels.front_window(wins)[0]
        return wins, front, nav._active_pair_for_fg(None, wins=wins) if front is not None else (None, None)

    def _layout(self, ratio):
        """Az osztott nézet helyei kerettel együtt, a réteg képpontjaiban."""
        live = self.live
        w, h = live.app._current_monitor_size()
        dock = live._px(pth_design.SIZE["wb_height"])
        met = pth_design.wm_metrics(live.scale())
        geo = pth_splitter.layout(w, h, dock, met["bar"], met["border"], live._px(pth_splitter.DIV_DP))[pth_pairs.valid_ratio(ratio)]
        left, right, div = geo["left"], geo["right"], geo["div"]
        b = 2 * met["border"]
        return {"left": (0.0, 0.0, float(left[2] + b), float(h - dock)),
                "right": (float(right[0]), 0.0, float(right[2] + b), float(h - dock)), "div": tuple(map(float, div))}

    def _client(self, rect, edge=True):
        """A labwc fejlécével rajzolt ablak tartalmának mérete a helyén."""
        met = pth_design.wm_metrics(self.live.scale())
        b = 2 * met["border"] * edge
        return round(rect[2]) - b, round(rect[3]) - b - met["bar"]

    def _work(self):
        w, h = self.live.app._current_monitor_size()
        return 0.0, 0.0, float(w), float(h - self.live._px(pth_design.SIZE["wb_height"]))

    def _pose(self, win, pair=None):
        """A `win` mostani (teljes képernyőnél a visszatérő) helye, vagy None, ha nem tudható."""
        if pair is not None:
            side = pth_pairs.pair_matches_window(pair, win)
            if side is not None:
                return Pose(self._layout(pair.get("ratio"))[side], 0.0, 1.0)
        if win.get("maximized"):
            return Pose(self._work())
        place = self.live._places.get(win.get("identifier"))
        return Pose(tuple(map(float, place.rect)), 1.0, 1.0) if place is not None else None

    def _ssd(self, ident):
        place, small = self.live._places.get(ident), getattr(self.live.app, "small_windows", None)
        return place.ssd if place is not None else small is None or not small.own_header(ident)

    def _moving(self, ident, pose, **kw):
        live = self.live
        return Moving(live._shot, pose.rect, self._ssd(ident), pose.small > 0.0, live.app.current_ds_theme(), live.scale(),
                      edge=pose.edge, own=True, **kw)

    # ---- a menet
    def _refused(self, full=False, opening=False):
        """A réteg elölről; igaz, ha most nem lehet mozgás."""
        live = self.live
        live.abort()
        self._more, self._next = 0, None
        why = live._refusal(opening=opening)
        if opening and why == "switcher":       # épp onnan választották
            why = None
        return why is not None or live.app.nav._is_osk_visible() or bool(live._full and not opening) != full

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
        elif more:
            self.command({"half": "swap"}.get(kind, kind))

    def later(self, fn):
        self._next = fn
        return True

    def home(self, again):
        """Kezdőlap a mozgás közepén: a kép onnan repül el, ahol tart. Ha a takart ablak már előtűnt, előbb befejeződik."""
        if self.live.state != "scene" or self.scene.held or self.scene.showing():
            return self.later(again)
        if self.placer is not None:
            self.placer.stop()
        return False

    def wait_placed(self):
        """Háttérszálból, a lerakás előtt: a félbehagyott áthelyezés már ne hozzon elő ablakot."""
        placer = self.placer
        if placer is not None and placer._stop:
            placer.done.wait(0.5)

    # ---- osztott nézet
    def _plain(self, *args):
        """Mozgás nélkül, a régi módon."""
        subprocess.Popen(  # noqa: S603  # fix saját szkript
            [sys.executable, pth_pairs.splitter_script_path(), *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)

    def split(self):
        """A fejléc gombja: párba állítja az elöl lévő ablakot, vagy ha már párban van, helyet cserél vele."""
        wins, front, (pair, _side) = self._wins()
        if front is None:
            return
        if pair is not None and pth_splitter.is_running():
            self.swap()
            return
        partner = None if pth_toplevels.is_android_app_id(front.get("app_id")) else pth_splitter.pick_partner(wins, front["id"])
        if partner is None:
            if pth_toplevels.is_android_app_id(front.get("app_id")) or self._refused():
                self._plain("split")
            else:
                self._halve(front, "left", wins)
            return
        self._pair_up(front, partner, front, 0.5, ("split",))

    def half(self, side):
        wins, front, (pair, mine) = self._wins()
        if front is None:
            return
        if pair is not None and pth_splitter.is_running():
            if mine != side:
                self.swap()
            return
        if pth_toplevels.is_android_app_id(front.get("app_id")):
            self._plain("half", side)
            return
        refs, _halves = pth_splitter.record_half_and_pick_pair(wins, front, side, pth_splitter.read_halves())
        if refs is not None:
            left, right = (next((w for w in wins if pth_toplevels.ref_matches_window(r, w, strict_identifier=True)), None) for r in refs)
            if left is not None and right is not None:
                self._pair_up(left, right, front, 0.5, ("half", side))
                return
        if self._refused():
            self._plain("half", side)
        else:
            self._halve(front, side, wins)

    def _halve(self, front, side, wins):
        """Egyetlen ablak félre: a másik félen a Kezdőlap marad, vagy ami mögötte van."""
        ident, dst = front["identifier"], Pose(self._layout(0.5)[side], 0.0, 1.0)
        behind = any(not w.get("minimized") for w in wins if w is not front)

        def _record():
            _refs, halves = pth_splitter.record_half_and_pick_pair(wins, front, side, pth_splitter.read_halves())
            pth_splitter.write_halves(halves)

        def _start():
            src = self._pose(front)
            if src is None or not valid_rect(src.rect):
                raise EmptyCropError(f"ismeretlen ablakhely (half): {src}")
            x, y, w, h = self._work()
            edge = dst.rect[0] + dst.rect[2]            # elválasztó nincs, a mögötte lévő ablak az éléig látszik
            rest = (edge, y, x + w - edge, h) if side == "left" else (x, y, dst.rect[0] - x, h)
            shows = {ident: Show(rest)} if behind else {}
            return Scene(self.live._size, [Track(ident, self._moving(ident, src), src, dst)], shows, {ident})
        placer = Placer([(ident, pth_splitter.key_for(side, 0.5), self._client(dst.rect))], self._from_thread, before=_record)
        if self._pose(front) is None:
            self.live._keys.put(placer)
            return
        self._begin("half", _start, placer)

    def _pair_up(self, left, right, front, ratio, plain):
        if self._refused():
            self._plain(*plain)
            return
        active = "right" if right is front else "left"
        other = left if right is front else right
        pair = pth_pairs.upsert_pair(left, right, ratio=ratio, active_side=active)
        if pair is None:
            self._plain(*plain)
            return
        geo = self._layout(ratio)

        def _start():
            live, tracks, shows, ghost = self.live, [], {}, None
            mine, theirs = self._pose(front), None if other.get("minimized") else self._pose(other)
            if theirs is not None and mine is not None and overlap(theirs.rect, mine.rect):
                theirs = None           # takarva: a képén a másik ablak is rajta lenne
            for win, pose, side in ((other, theirs, pth_pairs.other_side(active)), (front, mine, active)):
                ident = win["identifier"]
                if pose is None:
                    shows[ident] = Show(geo[side])
                else:
                    tracks.append(Track(ident, self._moving(ident, pose), pose, Pose(geo[side], 0.0, 1.0)))
            if not front.get("maximized") and live._others > (theirs is not None):
                ghost = live._texture()
            return Scene(live._size, tracks, shows, {left["identifier"], right["identifier"]}, self._strip(geo["div"]), ghost=ghost,
                         divider=True)
        self._begin("split", _start, self._pair_placer(pair, spawn=True))

    def _strip(self, dst, src=None, picture=None, solid=False):
        return src or dst, dst, picture, pth_design.palette(self.live.app.current_ds_theme())["bar"], solid

    def _pair_placer(self, pair, spawn=False, resized=True, before=None):
        """A pár két ablaka a helyére (az aktív marad elöl), és az osztó, ha kell, elindul."""
        pid, ratio, active = pair["id"], pth_pairs.valid_ratio(pair.get("ratio")), pair.get("active_side") or "left"
        spawn = spawn and not pth_splitter.is_running()
        if spawn:
            pth_splitter.mark_placed("")
            self._plain("restore", pid, "placed")
        geo = self._layout(ratio)
        steps = [(pth_pairs.member_ref(pair, s)["identifier"], pth_splitter.key_for(s, ratio), self._client(geo[s]) if resized else None)
                 for s in (pth_pairs.other_side(active), active)]

        def _tell():
            if spawn:
                pth_splitter.mark_placed(pid)
            else:
                pth_splitter._send_request({"cmd": "restore", "pair_id": pid, "placed": True})
        return Placer(steps, self._from_thread, before=before, after=_tell)

    def swap(self, ratio=None):
        """A pár két ablaka helyet cserél, vagy `ratio`: új arány. Az osztó kérésére is; ha nincs mozgás, ő maga vált."""
        _wins, _front, (pair, _side) = self._wins()
        plain = {"cmd": "set", "ratio": ratio} if ratio else {"cmd": "swap"}
        if pair is None or self._refused():
            pth_splitter._send_request(plain)
            return
        new = dict(pair, ratio=pth_pairs.valid_ratio(ratio or pair.get("ratio")))
        if not ratio:
            new.update(left=pair["right"], right=pair["left"], active_side=pth_pairs.other_side(pair.get("active_side") or "left"))
        old, geo = self._layout(pair.get("ratio")), self._layout(new["ratio"])

        def _start():
            tracks = []
            for side in (pth_pairs.other_side(new["active_side"]), new["active_side"]):     # az aktív fölül
                ident = pth_pairs.member_ref(new, side)["identifier"]
                src = Pose(old[side if ratio else pth_pairs.other_side(side)], 0.0, 1.0)
                tracks.append(Track(ident, self._moving(ident, src), src, Pose(geo[side], 0.0, 1.0)))
            return Scene(self.live._size, tracks, waits={t.ident for t in tracks}, divider=True,
                         strip=self._strip(geo["div"], old["div"], crop(self.live._shot, old["div"])))
        self._begin("split" if not ratio else "ratio", _start, self._pair_placer(
            new,
            before=lambda: pth_pairs.update_pair(pair["id"], **({"ratio": ratio} if ratio else {"swap": True}))))

    def reopen(self, pair, on_done):
        """A lerakott pár a helyén, halványból jön elő. Hamis, ha nincs hozzá mozgás."""
        if self._refused(opening=True):
            return False
        live, geo = self.live, self._layout(pair.get("ratio"))
        live._gen += 1
        live._full = False
        live._measure()
        live._home = live._home_texture(*live._size)
        if live._home is None:
            return False
        pid = pair["id"]
        pth_pairs.update_pair(pid, minimized=False, fullscreen_side=None)
        self.kind, self.placer = "reopen", self._pair_placer(pair, spawn=True, resized=False)
        live.state, live._first, placer = "armed", live.now(), self.placer
        idents = {s: pth_pairs.member_ref(pair, s)["identifier"] for s in ("left", "right")}
        try:
            self._play(Scene(live._size, shows={i: Show(geo[s]) for s, i in idents.items()}, waits=set(idents.values()),
                             strip=self._strip(geo["div"]), divider=True))
        except Exception as e:  # noqa: BLE001  # animáció hibája nem akadályozhatja meg a nyitást
            pth_event_log.log_event("ui", "live_error", "window_motion", ok=False, kind="reopen", err=f"{type(e).__name__}: {e}")
            live.abort()
            return False
        live._after_shown(lambda: (live._keys.put(placer), on_done()))
        return True

    # ---- az osztott nézet vége
    def member(self):
        """Az elöl lévő pár és a tagja, ha az osztó is fut."""
        _wins, front, (pair, _side) = self._wins()
        return (front, pair) if pair is not None and pth_splitter.is_running() else (None, None)

    def unsplit(self, front, pair):
        """Méretgomb a pár egyik tagján: a feléről nő teljes méretre, a másik mögötte marad."""
        if self._refused():
            self.live._keys.put(KEY_MAX)
            return
        ident = front["identifier"]
        side = pth_pairs.pair_matches_window(pair, front)
        geo = self._layout(pair.get("ratio"))
        other = pth_pairs.member_ref(pair, pth_pairs.other_side(side))["identifier"]

        def _apart():
            pth_pairs.remove_pair(pair["id"])
            pth_pairs.request_splitter_detach(wait_s=0.0, pair_id=pair["id"])

        def _start():
            there, src = Pose(geo[pth_pairs.other_side(side)], 0.0, 1.0), Pose(geo[side], 0.0, 1.0)
            return Scene(self.live._size, [Track(other, self._moving(other, there), there, there),
                                           Track(ident, self._moving(ident, src), src, Pose(self._work()))], waits={ident},
                         strip=self._strip(geo["div"], solid=True))
        self._begin("size", _start, Placer([(ident, "max", self._client(self._work(), False))], self._from_thread, before=_apart))

    def outlive(self, win, survivor, pair, close, on_done, on_stay, plain):
        """A pár egyik ablakát bezárják: ha tényleg eltűnt, a másik a feléről nő teljes méretre. `close` (háttérszálon)
        zárja be, és a másikat is ő teszi teljes méretűre. Hamis, ha nem vállalja."""
        if self.busy():
            return self.later(lambda: self.outlive(win, survivor, pair, close, on_done, on_stay, plain) or plain())
        if self._refused():
            return False
        geo, ident = self._layout(pair.get("ratio")), survivor["identifier"]
        side = pth_pairs.pair_matches_window(pair, win)
        old = [None]

        def _start():
            there, src = Pose(geo[side], 0.0, 1.0), Pose(geo[pth_pairs.other_side(side)], 0.0, 1.0)
            scene = Scene(self.live._size, [Track(win["identifier"], self._moving(win["identifier"], there), there, there),
                                            Track(ident, self._moving(ident, src), src, Pose(self._work()))], waits={ident},
                          strip=self._strip(geo["div"], solid=True))
            scene.held = True
            return scene

        def _work():
            old[0] = pth_toplevels.query_toplevel_size(identifier=ident, timeout=0.3)
            gone = False
            try:
                gone = close()
            finally:
                GLib.idle_add(_after, self.live._gen, gone)

        def _after(gen, gone):
            mine = self.scene is not None and gen == self.live._gen and self.live.state == "scene"
            if not gone:
                if mine:
                    self.live.abort()
                on_stay()
                return False
            on_done()
            if mine:
                self.scene.held, self.scene.tracks[0].gone = False, True
                self.live._t0 = None
                placer = Placer([], self._from_thread)
                threading.Thread(target=placer._wait, args=(ident, old[0], self._client(self._work(), False)), daemon=True).start()
            return False
        self._begin("close", _start, Placer([], self._from_thread, before=lambda: threading.Thread(target=_work, daemon=True).start()))
        return True

    def _alone(self, ident):
        """Az osztó jelzi: a pár másik ablaka eltűnt vagy lekerült."""
        pair = next((p for p in pth_pairs.load_pairs() for s in ("left", "right") if (p.get(s) or {}).get("identifier") == ident), None)
        if pair is not None and not pair.get("minimized") and not (self.busy() and self.kind == "close"):
            pth_pairs.remove_pair(pair["id"])
            self.alone({"identifier": ident}, pair)

    def alone(self, survivor, pair):
        """A pár másik ablaka magától tűnt el: a megmaradó a feléről nő teljes méretre."""
        if self.busy():                 # a saját bezárásunkat a jelenet már viszi
            if self.kind != "close":
                self.later(lambda: self.alone(survivor, pair))
            return
        ident = survivor["identifier"]
        side = next((s for s in ("left", "right") if (pair.get(s) or {}).get("identifier") == ident), None)
        src = Pose(self._layout(pair.get("ratio"))[side], 0.0, 1.0) if side else None
        size = pth_toplevels.query_toplevel_size(identifier=ident, timeout=0.2) if side else None
        off = size is not None and max(abs(u - v) for u, v in zip(size, self._client(src.rect), strict=True)) > 4      # még nem ért a felére
        if src is None or off or self._refused():
            self.live._keys.put(Placer([(ident, "max", None)], lambda _i: None))
            return
        self._begin("alone", lambda: Scene(self.live._size, [Track(ident, self._moving(ident, src), src, Pose(self._work()))], waits={ident}),
                    Placer([(ident, "max", self._client(self._work(), False))], self._from_thread))

    # ---- teljes képernyő
    def full(self, on=None):
        """Linuxos ablak a helyéről a teljes képernyőre, vagy vissza; `on` nélkül vált."""
        wins, front, (pair, _side) = self._wins()
        if front is None:
            return
        now = bool(front.get("fullscreen"))
        on = not now if on is None else on
        if on == now or pth_toplevels.is_android_app_id(front.get("app_id")):
            return
        ident = front["identifier"]
        if not on:
            pair = pth_pairs.find_pair_for_window(pth_pairs.load_pairs(), front)[0]
        placer = Placer([(ident, "full" if on else "unfull", (0, 0))], self._from_thread)
        if self._refused(full=now) or self._pose(front, pair) is None:
            self.live._keys.put(placer)
            return
        self._begin("full", (lambda: self._grow_full(front, pair)) if on else (lambda: self._shrink_full(front, pair, wins)), placer, full=True)

    def _grow_full(self, front, pair):
        live, ident = self.live, front["identifier"]
        w, h = live._size
        if w <= 0 or h <= 0:
            raise EmptyCropError(f"érvénytelen képernyőméret (full): {live._size}")
        src = self._pose(front, pair)
        if src is None or not valid_rect(src.rect):
            raise EmptyCropError(f"ismeretlen kiinduló hely (full): {src}")
        moving = self._moving(ident, src)
        dh = live._dock_px
        dock = (crop(live._shot, (0, h - dh, w, dh)) if dh > 0 else None) or live._dock_strip()
        self._head = (ident, live.app.current_ds_theme(), w, moving.head, moving.fill, dock)
        live._drop_home()
        live._still = live._texture()
        return Scene(live._size, [Track(ident, moving, src, Pose((0.0, 0.0, float(w), float(h)), 0.0, 0.0, 1.0))], waits={ident},
                     dock=(dock, dh, 1.0, 0.0))

    def _shrink_full(self, front, pair, wins):
        live, ident = self.live, front["identifier"]
        w, h = live._size
        if w <= 0 or h <= 0:
            raise EmptyCropError(f"érvénytelen képernyőméret (unfull): {live._size}")
        head, fill, dock = None, None, live._dock_strip()
        kept, self._head = self._head, None
        if kept is not None and kept[:3] == (ident, live.app.current_ds_theme(), w):
            head, fill, dock = kept[3:]
        dst, src = self._pose(front, pair), Pose((0.0, 0.0, float(w), float(h)), 0.0, 0.0, 1.0)
        if dst is None or not valid_rect(dst.rect):
            raise EmptyCropError(f"ismeretlen célhely (unfull): {dst}")
        behind = not front.get("maximized") and any(not x.get("minimized") for x in wins if x is not front)
        track = Track(ident, self._moving(ident, src, bare=True, head=head, fill=fill), src, dst)
        strip = self._strip(self._layout(pair.get("ratio"))["div"]) if pair is not None else None      # az osztó most indul újra
        return Scene(live._size, [track], {ident: Show(self._work())} if behind else {}, {ident}, strip,
                     (dock, live._dock_px, 0.0, 1.0), divider=pair is not None)

    def forget(self, wins):
        """Az ablaklista változott: a már nem teljes képernyős ablak fejlécének képe nem kell."""
        if self._head is not None and not self.busy() and not any(
                w.get("identifier") == self._head[0] and w.get("fullscreen") for w in wins or ()):
            self._head = None


# ------------------------------------------------------------------ a fejléc gombja
class Button:
    """A labwc a fejléc gombjaira és duplakoppintására a `window-size.sh`-t futtatja, az egy csőbe ír: így a felület pár
    ezredmásodperc alatt megkapja (egy Python-parancs indulása ennek a sokszorosa). Ide szól az osztó és a `nav.py` is."""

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
