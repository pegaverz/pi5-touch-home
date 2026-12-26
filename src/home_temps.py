#!/usr/bin/env python3
"""Pi5 Touch Home – a hőmérséklet-oldal az Otthon ablakban (home_panel.py): egy óriás hőmérő.

Vízszintes színsávok, fokonként egy; minden szoba a saját hőfokának magasságában áll, és csak függőlegesen
mozog. Lent az elmúlt 6, 12 vagy 24 óra idősávja: húzható és lejátszható. Az egész egyetlen, kézzel rajzolt elem, így mozgás
közben nincs elrendezés. A mozgást az ablak képkocka-órája lépteti (`step`), és ha minden a helyén van, megáll.
A számítás a ha_temps.py dolga.
"""
import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gsk, Gtk, Pango  # noqa: E402

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import ha_temps as temps  # noqa: E402
import ha_text  # noqa: E402

GLIDE_S = 0.07                # a feliratok ennyi idő alatt teszik meg a hátralévő útjuk kétharmadát
SCALE_S = 0.11                # és ennyi alatt a fokskála
COLUMNS = 5
GAP_ALPHA = 0.35              # akinek épp nincs értéke
RISE = 26
MAX_LAYOUTS = 500


def _dp(name):
    return pth_ds.dp(pth_design.SIZE[name])


def rgba(color, alpha=1.0):
    """Gdk.RGBA „#rrggbb” szövegből vagy (r, g, b) hármasból."""
    c = Gdk.RGBA()
    if isinstance(color, str):
        c.parse(color)
    else:
        c.red, c.green, c.blue = (v / 255 for v in color)
    c.alpha = alpha
    return c


def rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def disc(snap, color, x, y, w, h):
    """Teljesen lekerekített folt (kör vagy hosszúkás)."""
    rr = Gsk.RoundedRect()
    rr.init_from_rect(rect(x, y, w, h), min(w, h) / 2)
    snap.push_rounded_clip(rr)
    snap.append_color(color, rect(x, y, w, h))
    snap.pop()


def segments(options, fn):
    """Választó egymás mellett álló gombokkal: `options`: [(érték, felirat)]; (a doboza, {érték: gomb})."""
    box, btns = Gtk.Box(css_classes=["ds-hp-seg"], homogeneous=True), {}
    for value, text in options:
        b = btns[value] = Gtk.Button(css_classes=["ds-hp-segb"], label=text)
        b.connect("clicked", lambda _b, v=value: fn(v))
        box.append(b)
    return box, btns


class Texts:
    """Feliratok rajzolása elrendezés nélkül. A kész szövegek megmaradnak: mozgás közben ugyanazok a számok
    jönnek elő újra meg újra."""

    def __init__(self, widget):
        self.widget, self.made = widget, {}

    def layout(self, text, size, weight, width=0, tight=0.0):
        """`size`: dp; `width`: ennél hosszabb szöveg végét levágja (képpont); `tight`: betűköz-szűkítés (em)."""
        key = (text, pth_ds.dp(size), weight, width)
        lay = self.made.get(key)
        if lay is None:
            if len(self.made) >= MAX_LAYOUTS:
                self.made.clear()
            lay = self.made[key] = self.widget.create_pango_layout(text)
            f = Pango.FontDescription()
            f.set_family("Inter Variable, Inter, Ubuntu")
            f.set_weight(Pango.Weight(weight))
            f.set_absolute_size(key[1] * Pango.SCALE)
            lay.set_font_description(f)
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_font_features_new("tnum=1"))      # egyforma széles számjegyek
            if tight:
                attrs.insert(Pango.attr_letter_spacing_new(int(-tight * key[1] * Pango.SCALE)))
            lay.set_attributes(attrs)
            if width:
                lay.set_width(int(width) * Pango.SCALE)
                lay.set_ellipsize(Pango.EllipsizeMode.END)
        return lay

    @staticmethod
    def put(snap, lay, x, y, color, align=0.0):
        """`align`: 0: az `x`-nél kezdődik, 0.5: köré igazodik."""
        if align:
            x -= lay.get_pixel_size()[0] * align
        snap.save()
        snap.translate(Graphene.Point().init(x, y))
        snap.append_layout(lay, color)
        snap.restore()


class Line(Gtk.Widget):
    """Egy szövegsor, amelynek a változása nem rendezi újra az ablakot."""

    def __init__(self, size, weight):
        super().__init__(hexpand=True, valign=Gtk.Align.FILL)
        self.size, self.weight, self.text, self.color = size, weight, "", None
        self.texts = Texts(self)

    def show(self, text, color):
        if (text, color) != (self.text, self.color):
            self.text, self.color = text, color
            self.queue_draw()

    def do_snapshot(self, snap):
        if self.text:
            lay = self.texts.layout(self.text, self.size, self.weight, self.get_width())
            self.texts.put(snap, lay, 0, (self.get_height() - lay.get_pixel_size()[1]) / 2, rgba(self.color))


class Pin:
    """Egy szoba felirata; `y`: a teteje most (None: még sehol), `want`: ahol a hőfoka szerint volna, `last`: az
    utolsó ismert hőfoka, hézagban itt marad."""
    __slots__ = ("column", "y", "to", "want", "alpha", "fade", "value", "last")

    def __init__(self, column):
        self.column, self.y, self.to, self.want = column, None, 0.0, 0.0
        self.alpha, self.fade, self.value, self.last = 0.0, 0.0, None, None


class Thermo(Gtk.Widget):
    """`owner`: a HomePanel (start_tick, open_day, temps_head)."""

    def __init__(self, owner):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.owner, self.texts = owner, Texts(self)
        self.data, self.live, self.pal, self.theme = None, False, {}, "dark"
        self.pins, self.columns, self.order = {}, 0, []
        self.x, self.playing, self.dragging = float(temps.SLOTS), False, False
        self.hours, self.first = 24, 0           # a választott időtartam, és hol kezdődik a rácsban
        self.lo, self.hi, self.goal = 0.0, 1.0, None
        self._last, self._press = None, None
        tap = Gtk.GestureClick()
        tap.connect("pressed", lambda _g, _n, x, y: setattr(self, "_press", self._hit(x, y)))
        tap.connect("released", self._tapped)
        self.add_controller(tap)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_move)
        drag.connect("drag-end", self._drag_end)
        drag.connect("cancel", self._drag_end)
        self.add_controller(drag)

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, _w, _h, _baseline):
        self._assign(list(self.pins))
        self._jump()

    # ------------------------------------------------------------------ adatok
    def enter(self):
        """Az oldal megnyitása: a mostani hőfokok, a feliratok a helyükre emelkednek."""
        self.x, self.playing, self.dragging = float(temps.SLOTS), False, False
        self.goal = None
        for p in self.pins.values():
            p.y, p.alpha = None, 0.0

    def update(self, data, live, pal, theme):
        old, self.data = self.data, data
        self.live, self.pal, self.theme = live, pal, theme
        a, b = old and old["history"], data["history"]
        if a is not b and self.x < temps.SLOTS:          # a nap vége odébb került: ugyanazt az időpontot mutatja
            self.x = min(float(temps.SLOTS), max(float(self.first), self.x - (b.end - a.end) / temps.STEP_S)) if a and b else self.x
        if not self.has_day():
            self.playing, self.x = False, float(temps.SLOTS)
        self._fit(keep=self.playing or self.dragging)
        self.queue_draw()
        self.owner.start_tick()

    def _fit(self, keep=False):
        """Kik látszanak, és mekkora skálán. `keep`: a skála most nem változhat."""
        spans = {i: s for i in self.data["page"] if (s := self._span(i)) is not None}
        for i in [i for i in self.pins if i not in spans]:
            del self.pins[i]
        self._assign(list(spans))
        opening = self.goal is None
        if opening or not keep:
            self.goal = temps.scale(list(spans.values()), temps.degree(self.data["unit"]))
        if opening:
            self.lo, self.hi = self.goal
        self._place()

    def _span(self, eid):
        """Egy szoba legkisebb és legnagyobb értéke a választott időtartamban, a mostanival együtt."""
        h, v = self.data["history"], self.data["items"][eid]["value"]
        s = h.span(eid, self.first) if h is not None else None
        if v is None or s is None:
            return s if v is None else (v, v)
        return min(s[0], v), max(s[1], v)

    def has_day(self):
        h = self.data["history"]
        return h is not None and any(i in h.rows for i in self.data["page"])

    def has_bar(self):
        """Betöltés közben az idősáv helye már megvan, előzmény nélkül nincs idősáv."""
        return self.has_day() or self.data["loading"]

    def value(self, eid):
        h, v = self.data["history"], self.data["items"][eid]["value"]
        return v if self.x >= temps.SLOTS or h is None else h.at(eid, self.x, v)

    # ------------------------------------------------------------------ elhelyezés
    def _area(self):
        """(a színes rész magassága, az oszlopok bal széle, egy oszlop szélessége)"""
        w, h = self.get_width(), self.get_height()
        left = _dp("ht_left")
        return h - (_dp("ht_bar") if self.has_bar() else 0), left, (w - left) / max(1, self.columns)

    def _assign(self, shown):
        """Kinek melyik az oszlopa. Amíg ugyanazok a szobák vannak kint, nem változik."""
        height = self.get_height() or _dp("hp_h")
        fit = max(1, int((height - _dp("ht_bar")) // _dp("ht_gap")))
        columns = max(min(COLUMNS, len(shown)), math.ceil(len(shown) / fit), 1)
        if columns == self.columns and {i for ids in self.order for i in ids} == set(shown):
            return
        old = {i: p.column for i, p in self.pins.items()} if columns == self.columns else None
        self.columns = columns
        cols = temps.assign({i: self.data["items"][i]["value"] for i in shown}, columns, old)
        for i, c in cols.items():
            if i in self.pins:
                self.pins[i].column = c
            else:
                self.pins[i] = Pin(c)
        self.order = [[i for i in self.pins if self.pins[i].column == c] for c in range(columns)]

    def _place(self):
        """Hová kell kerülniük a feliratoknak a mostani időpontban."""
        if self.data is None or self.goal is None or self.get_height() <= 0:
            return
        height, lo, hi = self._area()[0], self.lo, self.hi
        tall, gap, edge = _dp("ht_pin_h"), _dp("ht_gap"), pth_ds.dp(2)
        for i, p in self.pins.items():
            p.value = v = self.value(i)
            p.fade = 1.0 if v is not None else GAP_ALPHA
            if v is not None:
                p.last = v
            elif p.last is None:
                p.last = sum(self._span(i)) / 2
            p.want = height - (min(hi, max(lo, p.last)) - lo) * height / (hi - lo) - tall / 2
        for c, ids in enumerate(self.order):
            self.order[c] = ids = temps.reorder(ids, {i: self.pins[i].want for i in ids}, pth_ds.dp(8))
            top, bottom = edge, height - tall - edge
            for i, y in zip(ids, temps.spread([min(bottom, max(top, self.pins[i].want)) for i in ids], gap, top, bottom),
                            strict=True):
                self.pins[i].to = y

    def _jump(self):
        """Ami már kint van, azonnal a helyén (átméretezéskor és kikapcsolt animációnál)."""
        if self.goal is not None:
            self.lo, self.hi = self.goal
            self._place()
        for p in self.pins.values():
            if p.y is not None:
                p.y, p.alpha = p.to, p.fade

    def step(self, now, animated):
        """A következő képkocka; igaz, amíg valami mozog."""
        dt = min(0.1, now - self._last) if self._last is not None else 0.0
        self._last = now
        if self.data is None or self.goal is None or self.get_height() <= 0:
            return False
        if self.playing:
            self.x += dt * (temps.SLOTS - self.first) / temps.RANGES[self.hours][0]
            if self.x >= temps.SLOTS:
                self.x, self.playing = float(temps.SLOTS), False
            self.owner.temps_head()
        moving, k = self.playing, 1.0 - math.exp(-dt / SCALE_S)
        for name, to in zip(("lo", "hi"), self.goal, strict=True):
            v = getattr(self, name)
            v += (to - v) * k
            moving |= abs(to - v) > 0.004
            setattr(self, name, v if abs(to - v) > 0.004 else to)
        self._place()
        if not animated:
            for p in self.pins.values():
                p.y = p.to
            self._jump()
        k = 1.0 - math.exp(-dt / GLIDE_S)
        for p in self.pins.values():
            if p.y is None:
                p.y = p.to + pth_ds.dp(RISE)
            for name, to, near in (("y", p.to, 0.25), ("alpha", p.fade, 0.01)):
                v = getattr(p, name)
                v += (to - v) * k
                moving |= abs(to - v) > near
                setattr(p, name, v if abs(to - v) > near else to)
        self.queue_draw()
        if not moving:
            self._last = None
        return moving

    # ------------------------------------------------------------------ érintés
    def _track(self):
        """Az idősáv csúszkája: (bal széle, szélessége)."""
        left = pth_ds.dp(14) + _dp("ht_play") + pth_ds.dp(30)
        return left, max(1, self.get_width() - left - pth_ds.dp(38))

    def _hit(self, x, y):
        """Mi van az ujj alatt: „play”, „track”, egy szoba azonosítója, vagy None."""
        if self.data is None or not self.live:
            return None
        height, left, wide = self._area()
        if y >= height:
            return None if not self.has_day() else "play" if x < self._track()[0] - pth_ds.dp(18) else "track"
        for i, p in self.pins.items():
            px = left + p.column * wide
            if p.y is not None and px - pth_ds.dp(4) <= x < px + wide and p.y <= y < p.y + _dp("ht_pin_h"):
                return i
        return None

    def _tapped(self, _g, _n, x, y):
        hit, self._press = self._press, None
        if hit == "play" and self._hit(x, y) == "play":
            self.toggle_play()
        elif hit in self.pins:
            self.playing = False
            self.owner.open_day(hit)

    def toggle_play(self):
        self.playing = not self.playing
        if self.playing and self.x >= temps.SLOTS:
            self.x = float(self.first)
        self._last = None
        self.queue_draw()
        self.owner.start_tick()

    def play_range(self, hours):
        """Az utolsó `hours` óra lejátszása az elejéről."""
        self.hours, self.first = hours, temps.first_slot(hours)
        self.x, self.playing, self.dragging = float(self.first), True, False
        self._fit()
        self._last = None
        self.queue_draw()
        self.owner.temps_head()
        self.owner.start_tick()

    def _drag_begin(self, g, x, y):
        if self._hit(x, y) != "track":
            g.set_state(Gtk.EventSequenceState.DENIED)
            return
        g.set_state(Gtk.EventSequenceState.CLAIMED)
        self.playing, self.dragging, self._from = False, True, x
        self._seek(x)

    def _drag_move(self, _g, dx, _dy):
        if self.dragging:
            pth_ds.note_h_drag()
            self._seek(self._from + dx)

    def _drag_end(self, *_):
        self.dragging = False

    def _seek(self, x):
        left, wide = self._track()
        self.x = self.first + (temps.SLOTS - self.first) * max(0.0, min(1.0, (x - left) / wide))
        self.owner.temps_head()
        self.queue_draw()
        self.owner.start_tick()

    # ------------------------------------------------------------------ rajzolás
    def pin_rect(self, eid):
        """Egy szoba felirata a widgeten belül, vagy None (a napi ablak innen nő ki)."""
        p = self.pins.get(eid)
        if p is None or p.y is None:
            return None
        _h, left, wide = self._area()
        return left + p.column * wide - pth_ds.dp(4), p.y, min(wide, _dp("ht_pin_w")), _dp("ht_pin_h")

    def color_at(self, eid):
        """A felirat alatti sáv színe."""
        p = self.pins.get(eid)
        if p is None or p.y is None:
            return None
        height, deg = self._area()[0], temps.degree(self.data["unit"])
        v = self.lo + (height - p.y - _dp("ht_pin_h") / 2) * (self.hi - self.lo) / height
        return rgba(self._tint(math.floor(v / deg) * deg, deg))

    def _tint(self, low, deg):
        return temps.tint(low + deg / 2, self.data["unit"], self.theme)

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if self.data is None or self.goal is None or self.hi <= self.lo:
            return
        height, left, wide = self._area()
        if not self.live:
            snap.push_opacity(0.35)
        self._draw_bands(snap, w, height)
        ink = temps.INK[self.theme]
        for i, p in self.pins.items():
            if p.y is None or p.alpha <= 0.0:
                continue
            x, r = left + p.column * wide, self.data["items"][i]
            color = rgba(ink, p.alpha)
            num = self.texts.layout("–" if p.value is None else f"{ha_text.hu(p.value)}°", 31, 700, tight=0.02)
            self.texts.put(snap, num, x, p.y - pth_ds.dp(2), color)
            if p.value is not None and not self.goal[0] <= p.value <= self.goal[1]:
                arrow = self.texts.layout("↑" if p.value > self.goal[1] else "↓", 22, 700)
                self.texts.put(snap, arrow, x + num.get_pixel_size()[0] + pth_ds.dp(5), p.y + pth_ds.dp(4), color)
            name = self.texts.layout(r["label"], 17, 600, int(wide - pth_ds.dp(8)))
            self.texts.put(snap, name, x, p.y + pth_ds.dp(34), color)
        if self.has_bar():
            self._draw_bar(snap, w, h, height)
        if not self.live:
            snap.pop()

    def _draw_bands(self, snap, w, height):
        deg, per = temps.degree(self.data["unit"]), height / (self.hi - self.lo)
        low = math.floor(self.lo / deg) * deg
        ink = rgba(temps.INK[self.theme], 0.75)
        while low < self.hi:
            top, bottom = (round(height - (v - self.lo) * per) for v in (low + deg, low))
            top, bottom = max(0, top), min(height, bottom)
            if bottom > top:
                snap.append_color(rgba(self._tint(low, deg)), rect(0, top, w, bottom - top))
                lay = self.texts.layout(f"{ha_text.hu(low, 0)}°", 15, 600)
                self.texts.put(snap, lay, pth_ds.dp(20), bottom - pth_ds.dp(3) - lay.get_pixel_size()[1], ink)
            low += deg

    def _draw_bar(self, snap, w, h, top):
        dp, pal = pth_ds.dp, self.pal
        snap.append_color(rgba(pal["sheet"]), rect(0, top, w, h - top))
        if not self.has_day():                        # még tölt
            snap.push_opacity(0.35)
        size, icon = _dp("ht_play"), dp(24)
        x, y = dp(14), top + (h - top - size) / 2
        rim = dp(1)                                  # világosban a sötét perem mutatja (sötétben a két szín egyforma)
        disc(snap, rgba(pal["mark"]), x, y, size, size)
        disc(snap, rgba(pal["on"]), x + rim, y + rim, size - 2 * rim, size - 2 * rim)
        tex = pth_ds.icon_texture("media_pause" if self.playing else "media_play", pal["on_fg"], icon)
        if tex is not None:
            snap.append_texture(tex, rect(round(x + (size - icon) / 2), round(y + (size - icon) / 2), icon, icon))
        left, wide = self._track()
        disc(snap, rgba(pal["dim"], 0.35), left, top + dp(24), wide, dp(6))
        if self.has_day():
            h, n, free = self.data["history"], temps.SLOTS - self.first, 0.0
            start = h.time(self.first)
            for t, text in temps.hour_marks(start, h.end, temps.RANGES[self.hours][1]):
                lay = self.texts.layout(text, 14, 500)
                at, half = left + wide * (t - start) / (h.end - start), lay.get_pixel_size()[0] / 2
                if at - half >= free:                 # óraátállításkor egy óra kétszer is sorra kerül
                    free = at + half + dp(6)
                    self.texts.put(snap, lay, at, top + dp(46), rgba(pal["dim"]), 0.5)
            knob = dp(30)
            disc(snap, rgba(pal["fg"]), left + wide * (self.x - self.first) / n - knob / 2, top + dp(12), knob, knob)
        else:
            snap.pop()
