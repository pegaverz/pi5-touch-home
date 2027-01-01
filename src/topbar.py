#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap felső sávja: kapszulák névvel és mozgással, és a választható CPU-grafikon.

A kapszulákat egyetlen elem (`TopBar`) rendezi el, a saját méretük sosem kér új elrendezést a Kezdőlaptól: mozgás
közben csak a sáv helyezi át őket (`queue_allocate`), a widgetek és az appsor nem mozdulnak. Nyugalomban semmi nem fut.

A GTK nélküli rész (állapot → kinézet, helyszámítás, `Tween`, `CpuLoad`) egységteszttel fedett: tests/unit/test_topbar.py.
"""
import os
import time
from collections import deque, namedtuple

import design as pth_design
import netops as pth_netops

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Graphene, Gsk, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = Graphene = Gsk = GLib = Gtk = pth_ds = None

# dp
H, RIM, ICON, TEXT_GAP, END, GAP = 48, 4, 20, 11, 18, 10
NAME_MAX, NAME_MIN = 180, 90        # egy név legfeljebb ekkora, és szűk helyen idáig rövidül
RISE = 12                           # innen úszik fel az új név
CPU_PAD, CPU_GAP, CPU_H = 16, 10, 26
CPU_N = 30                          # ennyi oszlop = ennyi másodperc

OPEN_MS, TEXT_MS, TEXT_OUT_MS, POP_MS = 280, 240, 120, 260
COLOR_MS = pth_design.MOTION["recolor"]
POP = 0.1
VOL_REST_S = 0.6                    # ennyi szünet után számít új hangerő-változtatásnak

# mode: on (kiemelőszín), warn (sárga), grey (semleges kör), none (halvány kerek gomb), plain (kerek gomb)
Look = namedtuple("Look", "icon mode text extra say", defaults=("", "", ""))


class LowPower:
    """Mikor látszódjon az „Alacsony táp” jelzés, hogy a határ körül ingadozó feszültségnél ne ugráljon: két egymás utáni
    alacsony mérés kell hozzá, és csak egy percnyi rendes feszültség után tűnik el. A firmware jelzésére azonnal látszik."""
    CONFIRM_S = (4.0, 15.0)     # ennyi idővel az első után számít másodiknak a mérés
    CLEAR_S = 58.0
    GAP_S = 75.0                # ennél ritkább mérések közt (app mögött) nem tudni, végig rendben volt-e

    def __init__(self):
        self.on = False
        self._first = self._good = self._last = None

    def feed(self, low, firmware, now):
        """Egy mérés; látszódjon-e a jelzés."""
        gap, self._last = self._last is None or now - self._last > self.GAP_S, now
        if not low and not firmware:
            self._first = None
            if self._good is None or gap:
                self._good = now
            self.on = self.on and now - self._good < self.CLEAR_S
            return self.on
        self._good = None
        if self._first is None or now - self._first > self.CONFIRM_S[1]:
            self._first = now
        self.on = self.on or firmware or now - self._first >= self.CONFIRM_S[0]
        return self.on


# ------------------------------------------------------------------ állapot → kinézet
def one_line(text):
    return " ".join(str(text or "").split())


def wifi_look(ssid, signal, state):
    """`state`: a netops.radio_state szava, ha nincs kapcsolat."""
    if ssid:
        icon = {0: "wifi_0", 1: "wifi_1", 2: "wifi_2", 3: "wifi_3"}.get(pth_netops.signal_bars(signal), "halozat")
        return Look(icon, "on", one_line(ssid), "", f"WiFi, csatlakozva: {one_line(ssid)}")
    if state == "connecting":
        return Look("wifi_0", "grey", "Kapcsolódás…", "", "WiFi, kapcsolódás")
    if state == "lost":
        return Look("wifi_off", "warn", "Nincs kapcsolat", "", "WiFi, nincs kapcsolat")
    return Look("wifi_off", "none", say="WiFi, kikapcsolva" if state == "off" else "WiFi, nincs csatlakozva")


def bt_look(names, state):
    names = [one_line(n) for n in names or () if one_line(n)]
    if names:
        extra = f"+{len(names) - 1}" if len(names) > 1 else ""
        return Look("bluetooth", "on", names[0], extra, "Bluetooth, csatlakozva: " + ", ".join(names))
    if state == "lost":
        return Look("bluetooth", "warn", "Nincs kapcsolat", "", "Bluetooth, nincs kapcsolat")
    return Look("bluetooth", "none", say="Bluetooth, kikapcsolva" if state == "off" else "Bluetooth, nincs csatlakoztatott eszköz")


def volume_look(vol, muted, icon):
    if vol is None:
        return Look(icon, "none", say="Hangerő")
    if muted:
        return Look(icon, "grey", "Néma", "", "Hangerő: néma")
    return Look(icon, "on" if vol > 0 else "grey", f"{vol}%", "", f"Hangerő: {vol}%")


# ------------------------------------------------------------------ helyszámítás
def shares(names, room):
    """A nevek szélessége `room` helyen: előbb a leghosszabb rövidül, a rövid név egészben marad."""
    left, out = room, [0] * len(names)
    order = sorted(range(len(names)), key=lambda i: names[i])
    for n, i in enumerate(order):
        out[i] = max(0, min(names[i], int(left // (len(order) - n))))
        left -= out[i]
    return out


def fit(room, names, least, levels):
    """Mi fér ki. `names`: a nevek szélessége, `least`: idáig rövidülhet egy név, `levels`: a többi elem szélessége
    egyre szűkebb formában. Az első forma nyer, amellyel a nevek is elférnek: (hányadik, a nevek szélessége)."""
    need = sum(min(n, least) for n in names)
    for i, fixed in enumerate(levels):
        if fixed + need <= room:
            return i, shares(names, room - fixed)
    return len(levels) - 1, shares(names, room - levels[-1])


# ------------------------------------------------------------------ mozgás
def ease(t):
    """Gyorsan indul, lágyan áll meg."""
    return 1.0 - (1.0 - t) ** 4


def pulse(p):
    """A dobbanás nagysága: gyorsan nő, lassabban ül vissza."""
    t = p / 0.4 if p < 0.4 else (1.0 - p) / 0.6
    return t * t * (3.0 - 2.0 * t)


class Tween:
    """Egy érték (szám vagy számok sora) útja. Új cél mindig a pillanatnyi értéktől indul; az óra az első képkockán."""
    __slots__ = ("v", "a", "b", "dur", "wait", "t0", "curve")

    def __init__(self, v):
        self.v = self.b = v
        self.dur = 0.0

    @property
    def busy(self):
        return self.dur > 0.0

    def to(self, target, ms, wait=0, curve=ease):
        """Igaz, ha van teendő; `ms` = 0: azonnal ott van."""
        if ms <= 0:
            moved, self.v, self.b, self.dur = self.v != target, target, target, 0.0
            return moved
        if target == self.b:
            return False
        self.a, self.b, self.t0, self.curve = self.v, target, None, curve
        self.dur, self.wait = ms / 1000.0, wait / 1000.0
        return True

    def step(self, now):
        """Egy képkocka; igaz, ha változott."""
        if not self.dur:
            return False
        if self.t0 is None:
            self.t0 = now
        t = (now - self.t0 - self.wait) / self.dur
        if t >= 1.0:
            self.v, self.dur = self.b, 0.0
            return True
        e = self.curve(max(0.0, t))
        if isinstance(self.b, tuple):
            self.v = tuple(p + (q - p) * e for p, q in zip(self.a, self.b, strict=True))
        else:
            self.v = self.a + (self.b - self.a) * e
        return True

    def end(self):
        self.v, self.dur = self.b, 0.0


# ------------------------------------------------------------------ processzor
def _parse_cpu_line(raw):
    try:
        line = raw.split(b"\n", 1)[0]
        v = [int(x) for x in line.split()[1:9]]       # a vendégidő (9., 10.) a user-ben már benne van
        return v[3] + v[4], sum(v)
    except (ValueError, IndexError):
        return None


def cpu_times(path="/proc/stat"):
    """(tétlen, összes) órajel az összes magon, vagy None."""
    try:
        with open(path, "rb") as f:
            return _parse_cpu_line(f.read(160))
    except OSError:
        return None


class ProcStatReader:
    """Egyetlen nyitott fájlleíróval olvassa a /proc/stat első sorát (open/close és alfolyamat nélkül)."""

    def __init__(self, path="/proc/stat"):
        self.path = path
        self._fd = -1
        try:
            self._fd = os.open(path, os.O_RDONLY)
        except OSError:
            self._fd = -1

    def __call__(self):
        if self._fd < 0:
            try:
                self._fd = os.open(self.path, os.O_RDONLY)
            except OSError:
                return None
        try:
            if hasattr(os, "pread"):
                raw = os.pread(self._fd, 160, 0)
            else:
                os.lseek(self._fd, 0, os.SEEK_SET)
                raw = os.read(self._fd, 160)
            return _parse_cpu_line(raw)
        except OSError:
            self.close()
            return None

    def close(self):
        fd, self._fd = self._fd, -1
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def boot_clock():
    """Másodperc az indulás óta, az alvás idejével együtt."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class CpuLoad:
    """Az elmúlt `CPU_N` másodperc terhelése (0–100), a legfrissebb a végén; None: arról a másodpercről nincs mérés."""

    def __init__(self, read=None, clock=boot_clock):
        self._own_reader = ProcStatReader() if read is None else None
        self.read = self._own_reader if self._own_reader is not None else read
        self.clock = clock
        self.bars = deque([None] * CPU_N, maxlen=CPU_N)
        self.last, self.at = self.read(), clock()

    @property
    def now(self):
        return self.bars[-1]

    def sample(self):
        at = self.clock()
        dt = at - self.at
        if dt < 0.5:
            return False
        got = self.read()
        if dt < 2.3:
            load = None
            if got and self.last and got[1] > self.last[1]:
                load = max(0.0, min(100.0, 100.0 * (1.0 - (got[0] - self.last[0]) / (got[1] - self.last[1]))))
            self.bars.append(load)
        else:
            for _ in range(min(round(dt), CPU_N)):      # kimaradás után a hosszú átlag hamis lenne
                self.bars.append(None)
        self.last, self.at = got, at
        return True

    def close(self):
        if self._own_reader is not None:
            self._own_reader.close()
            self._own_reader = None


def bar_height(load, full, least):
    return 0 if load is None else max(least, round(load * full / 100))


# ------------------------------------------------------------------ rajz
if Gtk is not None:
    def _rgb(hx):
        return tuple(int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5))

    def _paint(rgb, alpha=1.0):
        c = Gdk.RGBA()
        c.red, c.green, c.blue, c.alpha = (*rgb, alpha)
        return c

    def _alpha_only():
        return Graphene.Matrix().init_from_float([0.0] * 15 + [1.0])

    class Word:
        """Egy felirat a kapszulában; az elköszönő a helyén marad, amíg elhalványul."""

        def __init__(self, text="", extra="", alpha=1.0, drop=0.0):
            self.text, self.extra, self.cap = text, extra, 0        # cap: ennél hosszabban nem fér ki (0: egészben)
            self.alpha, self.drop = Tween(alpha), Tween(drop)

        def step(self, now):
            a, b = self.alpha.step(now), self.drop.step(now)
            return a or b

        @property
        def busy(self):
            return self.alpha.busy or self.drop.busy

    class Capsule(Gtk.Button):
        """Egy kapszula: körben az ikon, mellette a felirat. A hátterét a stílusa adja, minden mást maga rajzol."""

        def __init__(self, look, on_tap, there=True):
            super().__init__(css_classes=["ds-home-pill", "is-cap"])
            self.look, self.known = look, False
            self.connect("clicked", lambda *_: on_tap())
            self.texts = pth_ds.Texts(self)
            self.w, self.there = Tween(float(pth_ds.dp(H))), Tween(1.0 if there else 0.0)
            self.fill, self.base, self.pop = Tween(0.0), Tween(0.0), Tween(1.0)
            self.color, self.ink, self.fg = Tween((0.0,) * 3), Tween((0.0,) * 3), Tween((0.0,) * 3)
            self.grey, self.grey_a = Tween((0.0,) * 3), 1.0
            self.ink_hex, self.pal = "#000000", None
            self.word, self.gone = Word(), []
            self._say(look.say)

        def _say(self, text):
            self.update_property([Gtk.AccessibleProperty.LABEL], [text])

        # ---- mit mutat
        def show_look(self, look, ms, quiet=False, words=True):
            """`quiet`: csak a szám más, a felirat helyben cserélődik; `words`: hamis, ha a feliratot a sáv választja."""
            old, self.look = self.look, look
            if look == old:
                return False
            if look.say != old.say:
                self._say(look.say)
            if words and (look.text, look.extra) != (self.word.text, self.word.extra):
                if quiet and look.text and self.word.text:
                    self.word.text, self.word.extra = look.text, look.extra
                else:
                    self._swap(look.text, look.extra, ms)
            if look.mode != old.mode:
                self._dress(ms)
                if look.mode == "warn":
                    self.beat(ms)
            self.queue_draw()
            return True

        def beat(self, ms):
            if ms and not self.pop.busy:
                self.pop.v = self.pop.b = 0.0
                self.pop.to(1.0, POP_MS, curve=lambda t: t)

        def _swap(self, text, extra, ms):
            old = self.word
            if not ms:
                self.word, self.gone = Word(text, extra), []
                return
            if old.text:
                old.alpha.to(0.0, TEXT_OUT_MS if text else TEXT_MS)
                if not text:
                    old.drop.to(1.0, OPEN_MS)
                self.gone = self.gone[-2:] + [old]
            back = next((w for w in self.gone if (w.text, w.extra) == (text, extra) and w is not old), None)
            if back is not None:                # meggondolta magát: onnan jön vissza, ahol tart
                self.gone.remove(back)
            self.word = back or Word(text, extra, 0.0, 1.0)
            wait = TEXT_OUT_MS // 2 if old.text else 0          # a két név ne egymáson látszódjon
            self.word.alpha.to(1.0, TEXT_MS, wait)
            self.word.drop.to(0.0, TEXT_MS, wait)

        def _dress(self, ms):
            """A mostani állapot színei a mostani palettából."""
            mode, pal, short = self.look.mode, self.pal, ms and COLOR_MS
            if pal is None:
                return
            lit = mode in ("on", "warn")
            if lit or not self.fill.v:              # összehúzódás közben a régi színe marad
                self.color.to(_rgb(pal["warn" if mode == "warn" else "on"]), short if self.fill.v else 0)
            self.fill.to(1.0 if lit else 0.0, ms)
            self.base.to(1.0 if lit or mode == "grey" else 0.0, ms)
            self.ink_hex = pal[{"on": "on_fg", "warn": "warn_fg", "none": "dim"}.get(mode, "fg")]
            self.ink.to(_rgb(self.ink_hex), short)
            self.fg.to(_rgb(pal["fg"]), short)

        def recolor(self, pal, ms):
            self.pal, self.grey_a = pal, pal.get("pill_off_a", 1.0)
            self.grey.to(_rgb(pal["pill_off"]), ms and COLOR_MS)
            if self.fill.b == 0.0 and self.fill.busy:
                self.fill.end()
            self._dress(ms)
            self.queue_draw()

        # ---- méret
        def text_width(self):
            return self._wide(self.look.text) + self._tail(self.look.extra)

        def _wide(self, text):
            return self.texts.layout(text, 16, 600).get_pixel_size()[0] if text else 0

        def _name(self, text, extra, cap):
            """A név képe `cap` széles helyre (0: egészben), és mekkora valójában: a „…” után nem marad üres hely."""
            room = cap - self._tail(extra) if cap else 0
            if room <= 0 or self._wide(text) <= room:
                return self.texts.layout(text, 16, 600), self._wide(text)
            lay = self.texts.layout(text, 16, 600, room)
            ink = lay.get_line_readonly(0).get_pixel_extents()[0]       # a sor névleges szélessége a teljes hely volna
            return lay, min(room, ink.x + ink.width + 1)

        def _tail(self, extra):
            return pth_ds.dp(6) + self._wide(extra) if extra else 0

        def name_width(self, cap):
            return self._name(self.look.text, self.look.extra, cap)[1] + self._tail(self.look.extra)

        @staticmethod
        def around():
            """A felirat körüli hely."""
            return pth_ds.dp(H) - pth_ds.dp(RIM) + pth_ds.dp(TEXT_GAP) + pth_ds.dp(END)

        # ---- képkocka
        def tweens(self):
            return self.w, self.there, self.fill, self.base, self.pop, self.color, self.ink, self.fg, self.grey

        def step(self, now):
            """(a helye változott, a rajza változott)"""
            moved = [t.step(now) for t in self.tweens()]
            words = [w.step(now) for w in (self.word, *self.gone)]
            self.gone = [w for w in self.gone if w.busy or w.alpha.v > 0.0]
            return moved[0] or moved[1], any(moved[1:]) or any(words)

        @property
        def busy(self):
            return any(t.busy for t in self.tweens()) or any(w.busy for w in (self.word, *self.gone))

        def end(self):
            for t in self.tweens():
                t.end()
            self.word.alpha.end()
            self.word.drop.end()
            self.gone = []

        # ---- rajz
        def do_snapshot(self, snap):
            w, h = self.get_width(), self.get_height()
            if w <= 0:
                return
            partly = self.there.v < 1.0
            if partly:
                snap.push_clip(pth_ds.rect(0, 0, w, h))
            self.draw(snap, w, h)
            child = self.get_child()
            if child is not None:
                self.snapshot_child(child, snap)
            if partly:
                snap.pop()

        def rehearse(self, snap, w, h):
            """Egy mozgás közepe, ahogy sosem látszik: félig kitöltött, dobbanó kör, színt váltó ikon, úszó név."""
            kept = [(t, t.v, t.dur) for t in self.tweens()], self.word
            for t, v in ((self.fill, 0.5), (self.base, 0.5), (self.pop, 0.2)):
                t.v, t.dur = v, 1.0
            self.ink.dur, self.word = 1.0, Word("Áő 0123456789%", "+1", 0.5, 0.5)
            self.draw(snap, w, h)
            for t, v, dur in kept[0]:
                t.v, t.dur = v, dur
            self.word = kept[1]

        def draw(self, snap, w, h):
            disc, mid = h - 2 * pth_ds.dp(RIM), h / 2
            k = 1.0 + POP * pulse(self.pop.v) if self.pop.busy else 1.0
            if k != 1.0:                    # csak a kör és az ikon képe nő, felirat nincs rajta
                snap.save()
                snap.translate(Graphene.Point().init(mid, mid))
                snap.scale(k, k)
                snap.translate(Graphene.Point().init(-mid, -mid))
            if self.base.v > 0.0 and self.fill.v < 1.0:
                self._disc(snap, mid, disc / 2, self.grey.v, self.base.v * self.grey_a)
            if self.fill.v > 0.0:
                self._disc(snap, mid, disc / 2 * self.fill.v, self.color.v)
            self._icon(snap, 0, h)
            if k != 1.0:
                snap.restore()
            x = pth_ds.dp(RIM) + disc + pth_ds.dp(TEXT_GAP)
            if w > x and (self.word.text or self.gone):
                snap.push_clip(pth_ds.rect(x, 0, w - x - pth_ds.dp(2), h))
                for word in (*self.gone, self.word):
                    self._word(snap, word, x, h)
                snap.pop()

        @staticmethod
        def _disc(snap, mid, r, rgb, alpha=1.0):
            box = pth_ds.rect(mid - r, mid - r, 2 * r, 2 * r)
            snap.push_rounded_clip(pth_ds.rounded(mid - r, mid - r, 2 * r, 2 * r, r))
            snap.append_color(_paint(rgb, alpha), box)
            snap.pop()

        def _icon(self, snap, x, h):
            """Az ikon az `x`-nél kezdődő, `h` széles négyzet közepén, egész képponton."""
            px = pth_ds.dp(ICON)
            px += (h - px) % 2
            tex = pth_ds.icon_texture(self.look.icon, "#ffffff" if self.ink.busy else self.ink_hex, px)
            if tex is None:
                return
            if self.ink.busy:               # színátmenet közben nem készül minden árnyalatból új kép
                snap.push_color_matrix(_alpha_only(), Graphene.Vec4().init(*self.ink.v, 0.0))
            snap.append_texture(tex, pth_ds.rect(x + (h - px) // 2, (h - px) // 2, px, px))
            if self.ink.busy:
                snap.pop()

        def _word(self, snap, word, x, h):
            if not word.text or word.alpha.v <= 0.0:
                return
            lay, wide = self._name(word.text, word.extra, word.cap)
            high = lay.get_pixel_size()[1]
            y = (h - high) // 2 + round(pth_ds.dp(RISE) * word.drop.v)
            ink = _paint(self.fg.v, word.alpha.v)
            self.texts.put(snap, lay, x, y, ink)
            if word.extra:
                self.texts.put(snap, self.texts.layout(word.extra, 16, 600), x + wide + pth_ds.dp(6), y, ink)

    class Graph(Gtk.Widget):
        """A processzor oszlopai és a százalék; külön elem, hogy másodpercenként csak ez rajzolódjon újra."""

        def __init__(self, cpu):
            super().__init__(can_target=False, hexpand=True, vexpand=True)
            self.cpu = cpu

        def do_snapshot(self, snap):
            self.cpu.draw_graph(snap, self.get_height())

    class CpuCapsule(Capsule):
        def __init__(self, on_tap):
            super().__init__(Look("rendszer", "plain", say="Processzorhasználat"), on_tap, there=False)
            self.load, self.wide = None, Tween(1.0)         # wide: 0, ha csak a százalék fér ki
            self.graph = Graph(self)
            self.set_child(self.graph)

        def tweens(self):
            return (*super().tweens(), self.wide)

        def step(self, now):
            geo, drawn = super().step(now)
            if drawn or geo:
                self.graph.queue_draw()
            return geo, drawn

        def _sizes(self):
            dp = pth_ds.dp
            col, gap = max(1, dp(3)), max(1, dp(1))
            left = dp(CPU_PAD) + dp(ICON) + dp(CPU_GAP)
            return col, gap, left, CPU_N * (col + gap) - gap, self._wide("100%")

        def width(self, graph):
            _col, _gap, left, bars, num = self._sizes()
            return left + (bars + pth_ds.dp(CPU_GAP) if graph else 0) + num + pth_ds.dp(END)

        def say_now(self):
            now = self.load.now if self.load is not None else None
            txt = "Processzorhasználat" + (f": {round(now)}%" if now is not None else "")
            if txt != getattr(self, "_last_say", None):
                self._last_say = txt
                self._say(txt)

        def recolor(self, pal, ms):
            before = self.color.v
            super().recolor(pal, ms)
            self.color.to(before, 0)
            self.color.to(_rgb(pal["on"]), ms and COLOR_MS)
            self.graph.queue_draw()

        def draw(self, snap, w, h):
            self._icon(snap, pth_ds.dp(CPU_PAD) - (h - pth_ds.dp(ICON)) // 2, h)

        def draw_graph(self, snap, h):
            if self.load is None:
                return
            dp = pth_ds.dp
            col, gap, left, _bars, num = self._sizes()
            end = round(self.w.v) - dp(END)
            now = self.load.now
            lay = self.texts.layout("–" if now is None else f"{round(now)}%", 16, 600)
            wide, high = lay.get_pixel_size()
            self.texts.put(snap, lay, end - wide, (h - high) // 2, _paint(self.fg.v))
            if self.wide.v <= 0.0:
                return
            full, least = dp(CPU_H), max(1, dp(2))
            right, floor, ink = end - num - dp(CPU_GAP), (h + full) // 2, _paint(self.color.v, self.wide.v)
            for i, load in enumerate(reversed(self.load.bars)):
                x, tall = right - col - i * (col + gap), bar_height(load, full, least)
                if x < left:
                    break
                if tall:
                    snap.append_color(ink, pth_ds.rect(x, floor - tall, col, tall))

    class TopBar(Gtk.Widget):
        """A sáv. `tap`: név → mit csináljon a koppintás; `visible()`: látszik-e most a Kezdőlap a saját ablakán;
        `animated()`: be vannak-e kapcsolva az animációk; `changed()`: mozgás nélkül lett más (élő réteg);
        `settled()`: a kapszulák a helyükre értek."""

        def __init__(self, tap, visible, animated, changed, settled):
            super().__init__(css_classes=["ds-home-bar"], hexpand=True)
            self.visible, self.animated, self.changed, self.settled = visible, animated, changed, settled
            self.wifi = Capsule(Look("halozat", "none", say="WiFi"), tap["wifi"])
            self.bt = Capsule(Look("bluetooth", "none", say="Bluetooth"), tap["bt"])
            self.vol = Capsule(Look("hang", "none", say="Hangerő"), tap["vol"])
            self.android = Capsule(Look("android", "none"), tap["android"], there=False)
            self.vnc = Capsule(Look("kijelzo", "none"), tap["vnc"], there=False)
            self.power = Capsule(Look("ha_plug", "none"), tap["power"], there=False)
            self.cpu = CpuCapsule(tap["cpu"])
            self.left = self.wifi, self.bt, self.vol
            self.right = self.android, self.vnc, self.power, self.cpu
            self.caps = self.left + self.right
            for c in self.caps:
                c.set_parent(self)
                c.set_child_visible(c.there.b > 0.0)
            self.pal = None
            self.short = {}                 # az állapotjelzések rövidebb felirata
            self._src = self._cpu_src = 0
            self._cpu_on = self._cpu_driven = self._cpu_hidden = False
            self._room, self._vol_at = 0, -9.0

        # ---- amit a Kezdőlap mond
        def show(self, name, look, known=True, quiet=False):
            """Egy kapszula új állapota. Az első ismert állapot mozgás nélkül jelenik meg."""
            c = getattr(self, name)
            ms = OPEN_MS if c.known and self._can_move() else 0
            c.known = c.known or known
            if c.show_look(look, ms, quiet):
                self._aim(ms)

        def volume(self, vol, muted, icon):
            old, look = self.vol.look, volume_look(vol, muted, icon)
            number = old.text.endswith("%") and look.text.endswith("%")
            self.show("vol", look, known=vol is not None, quiet=number)
            now = time.monotonic()
            if look.text != old.text and old.text:
                if now - self._vol_at > VOL_REST_S and self._can_move():
                    self.vol.beat(POP_MS)
                    self._run()
                self._vol_at = now

        def status(self, name, text, mode="on", short=""):
            """Időnként megjelenő jelzés; `text` = "": nincs. `short`: a felirata szűk helyen."""
            c = getattr(self, name)
            ms = OPEN_MS if c.known and self._can_move() else 0
            c.known = True
            self.short[name] = short or text
            changed = c.there.to(1.0 if text else 0.0, ms)
            if text:
                look = Look(c.look.icon, mode, text, "", text)
                changed = c.show_look(look, ms if c.there.v > 0.0 else 0, words=False) or changed
            if changed:
                self._aim(ms)

        def _sync_cpu_timer(self):
            need_own = self._cpu_on and not self._cpu_driven
            if need_own and not self._cpu_src:
                self._cpu_src = GLib.timeout_add_seconds(1, self._cpu_beat)
            elif not need_own and self._cpu_src:
                GLib.source_remove(self._cpu_src)
                self._cpu_src = 0

        def set_cpu_driver(self, driven, hidden=False):
            """Ha a Kezdőlap 1 mp-es órája úgyis fut (`driven`), nincs külön CPU-időzítő;
            `hidden` esetén csak a mintavétel megy, rajzolás és felületfrissítés nincs."""
            self._cpu_driven = bool(driven)
            self._cpu_hidden = bool(hidden)
            self._sync_cpu_timer()

        def set_cpu(self, on):
            """A CPU-grafikon be- vagy kikapcsolása; kikapcsolva se időzítő, se mérés nincs."""
            on = bool(on)
            if on == self._cpu_on:
                return
            self._cpu_on = on
            if on:
                self.cpu.load = CpuLoad()
                self._sync_cpu_timer()
            else:
                self._sync_cpu_timer()
                if self.cpu.load is not None:
                    self.cpu.load.close()
                    self.cpu.load = None
            ms = OPEN_MS if self._can_move() else 0
            self.cpu.there.to(1.0 if on else 0.0, ms)
            self._aim(ms)

        def cpu_step(self):
            """Egy másodperces CPU-minta: takarásban csak mér (0 rajzolás), láthatóan csak a grafikont frissíti."""
            if not self._cpu_on or self.cpu.load is None:
                return
            if not self.cpu.load.sample():
                return
            if self._cpu_hidden:
                return
            if self.visible():
                self.cpu.say_now()
                self.cpu.graph.queue_draw()
            else:
                self.changed()

        def _cpu_beat(self):
            self.cpu_step()
            return True

        def wake(self):
            """Látszik a Kezdőlap: a grafikon az első képkockán a teljes, friss előzményt mutassa."""
            if self._cpu_on and self.cpu.load is not None:
                if self.cpu.load.clock() - self.cpu.load.at >= 0.9:
                    self.cpu.load.sample()
                self.cpu.say_now()
                self.cpu.graph.queue_draw()

        def recolor(self, pal, alarm=False):
            """A téma és a kiemelés színei. `alarm`: a riasztás narancs lapján minden sötét."""
            if alarm:
                pal = {**pal, "fg": "#111111", "dim": "#111111", "pill_off": "#111111", "pill_off_a": 0.16}
            if pal == self.pal:
                return
            ms = OPEN_MS if self.pal is not None and not alarm and self._can_move() else 0
            self.pal = pal
            for c in self.caps:
                c.recolor(pal, ms)
            if ms:
                self._run()
            else:
                self.changed()

        def stop(self):
            self._cpu_on = False
            self._sync_cpu_timer()
            if self.cpu.load is not None:
                self.cpu.load.close()
                self.cpu.load = None
            self.settle()

        def rehearse(self, render, page):
            """A mozgás árnyalói és betűi az első igazi mozgás előtt, nyugalomban, egy sosem látszó képen."""
            w, h = pth_ds.dp(H) * 5, pth_ds.dp(H)
            ok, place = self.compute_bounds(page)
            if not ok or self.pal is None:
                return
            x, y = round(place.get_x()), round(place.get_y())

            def draw(snap):
                page.get_parent().snapshot_child(page, snap)
                snap.translate(Graphene.Point().init(x, y))
                for alpha in (1.0, 0.5):
                    if alpha < 1.0:
                        snap.push_opacity(alpha)
                    snap.push_rounded_clip(pth_ds.rounded(0, 0, w, h, h / 2))
                    snap.append_color(_paint(_rgb(self.pal["pill"])), pth_ds.rect(0, 0, w, h))
                    snap.pop()
                    self.wifi.rehearse(snap, w, h)
                    if alpha < 1.0:
                        snap.pop()
                    snap.translate(Graphene.Point().init(w, 0))
            render(draw, page.get_width(), y + h, [(x + h, y, w, h)])

        # ---- mozgás
        def _can_move(self):
            return bool(self.get_mapped() and self._room and self.animated() and self.visible())

        @property
        def moving(self):
            return bool(self._src)

        def _run(self):
            if not self._src:
                self._src = self.add_tick_callback(self._frame)

        def _frame(self, _widget, clock):
            now, moved, busy = clock.get_frame_time() / 1e6, False, False
            for c in self.caps:
                if c.busy:
                    geo, drawn = c.step(now)
                    moved = moved or geo
                    busy = busy or c.busy
                    if drawn:
                        c.queue_draw()
            if moved:
                self.queue_allocate()
            if busy:
                return True
            self._src = 0
            self.settled()
            return False

        def settle(self):
            """Minden mozgás azonnal a végére ér (a Kezdőlap közben eltűnt, vagy egy réteg mutatja tovább)."""
            if self._src:
                self.remove_tick_callback(self._src)
                self._src = 0
            for c in self.caps:
                if c.busy:
                    c.end()
                    c.queue_draw()
            self.queue_allocate()

        # ---- elrendezés
        def _forms(self, on, wide):
            """Az állapotjelzések (`on`) és a grafikon egyre szűkebb formái: [(kint van-e a grafikon rajza, {kapszula:
            felirat})]. Előbb a rajz tűnik el, aztán a feliratok rövidülnek, végül kerek gomb marad a jelzésből."""
            text = {c: c.look.text for c in on}
            forms = [(True, dict(text)), (False, dict(text))]
            if self.power in on:
                text[self.power] = self.short["power"]
                forms.append((False, dict(text)))
            for c in on:
                text[c] = ""
                forms.append((False, dict(text)))
            return [(graph, words, sum(wide(c, w) for c, w in words.items())) for graph, words in forms]

        def _aim(self, ms, place=True):
            """Hová tart az egész sáv: mindenkinek a szélessége a mostani helyen."""
            if not self._room:
                return
            dp = pth_ds.dp
            small, gap, around = dp(H), dp(GAP), Capsule.around()

            def wide(c, text):
                return around + c._wide(text) if text else small

            named = [c for c in (self.wifi, self.bt) if c.look.mode == "on"]
            names = [min(c.text_width(), dp(NAME_MAX)) for c in named]
            on = [c for c in (self.android, self.vnc, self.power) if c.there.b > 0.0]
            cpu = self.cpu.there.b > 0.0
            # a hangerőnek mindig a „100%” helye marad ki, így húzás közben a nevek nem mozdulnak
            fixed = (max(wide(self.vol, t) for t in (self.vol.look.text, "100%"))
                     + sum(around if c in named else wide(c, c.look.text) for c in (self.wifi, self.bt))
                     + (2 + len(on) + cpu) * gap)
            forms = self._forms(on, wide)
            n, got = fit(self._room, names, dp(NAME_MIN), [fixed + w + (self.cpu.width(g) if cpu else 0) for g, _t, w in forms])
            graph, words, _w = forms[n]
            caps = dict(zip(named, got, strict=True))
            for c in (self.wifi, self.bt):
                if c.word.cap != caps.get(c, 0):
                    c.word.cap = caps.get(c, 0)
                    c.queue_draw()
            goal = {c: wide(c, c.look.text) for c in self.left} | {c: around + c.name_width(cap) for c, cap in caps.items()}
            goal |= {c: wide(c, t) for c, t in words.items()}
            if cpu:
                goal[self.cpu] = self.cpu.width(graph)
                self._go(self.cpu.wide, 1.0 if graph else 0.0, ms)
            for c, text in words.items():
                if text and c.word.text:
                    c.word.text = text
                elif text != c.word.text:
                    c._swap(text, "", ms)
            for c, width in goal.items():
                self._go(c.w, float(width), ms if c.there.v > 0.0 else 0)     # aki most jelenik meg, a helyén nyílik ki
            if ms:
                self._run()
            else:
                if place:
                    self.queue_allocate()
                self.changed()

        @staticmethod
        def _go(tween, target, ms):
            if tween.b != target:
                tween.to(target, ms)

        def do_measure(self, orientation, _for_size):
            h = pth_ds.dp(H) if orientation == Gtk.Orientation.VERTICAL else 0
            return h, h, -1, -1

        def do_size_allocate(self, w, h, _baseline):
            if w != self._room:
                self._room = w
                self._aim(0, place=False)
            x = 0
            for c in self.left:
                x += self._put(c, x, h, False)
            x = w
            for c in reversed(self.right):
                x -= self._put(c, x, h, True)

        def _put(self, c, x, h, from_right):
            """A kapszula a helyére; vissza: mennyi helyet foglal a résével."""
            there = c.there.v
            c.set_child_visible(there > 0.0)
            if there <= 0.0:
                return 0
            w, gap = round(c.w.v * there), round(pth_ds.dp(GAP) * there)
            if c.get_opacity() != min(1.0, there):
                c.set_opacity(min(1.0, there))
            c.measure(Gtk.Orientation.HORIZONTAL, -1)
            c.measure(Gtk.Orientation.VERTICAL, -1)
            c.allocate(max(1, w), h, -1, Gsk.Transform().translate(Graphene.Point().init(x - w if from_right else x, 0)))
            return w + gap
