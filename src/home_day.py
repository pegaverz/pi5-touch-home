#!/usr/bin/env python3
"""Pi5 Touch Home – egy hőmérő napja: nagy szám és az elmúlt nap görbéje (home_panel.py).

A hőmérséklet-oldal feliratából vagy a hőmérő csempéjéből nő ki, ugyanúgy, mint a többi részletablak
(home_detail.Card). A görbe egyszer készül el, képként; ujjal végighúzva csak a jelölő és a számok változnak.
"""
import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import ha_temps as temps  # noqa: E402
import ha_text  # noqa: E402
import home_detail  # noqa: E402
import home_temps  # noqa: E402

MIN_SPAN = {"t": 3.0, "p": 12.0}      # ennél kisebb ingadozás nem tölti ki a magasságot (°C, %)
TRENDS = {1: "melegszik", -1: "hűl"}
TOP, TALL = 0.117, 0.44               # a görbe helye a rajz magasságához képest
HALF = temps.SLOTS // 2


def curve(row, first, low, span, width, top, tall):
    """A görbe törött vonalai a hézagoknál megszakítva: [[(x, y), …], …]."""
    out, line, n = [], [], len(row) - 1 - first
    for i, v in enumerate(row[first:]):
        if v is None:
            if len(line) > 1:
                out.append(line)
            line = []
        else:
            line.append((width * i / n, top + tall - (v - low) * tall / span))
    return [*out, line] if len(line) > 1 else out


def apart(a, b, gap, low, high):
    """Két felirat közepe, ha összeérnének: ugyanabba az irányba széthúzva, a szélek közt."""
    if abs(a - b) >= gap:
        return a, b
    mid, side = (a + b) / 2, -1 if a <= b else 1
    mid = max(low + gap / 2, min(high - gap / 2, mid))
    return mid + side * gap / 2, mid - side * gap / 2


class View(Gtk.Widget):
    """A kártya rajza a gombok nélkül."""

    def __init__(self, day):
        super().__init__(hexpand=True, vexpand=True)
        self.day, self.texts = day, home_temps.Texts(self)
        self._made = self._tex = None
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", lambda _g, dx, _dy: (pth_ds.note_h_drag(), self._seek(self._from + dx)))
        drag.connect("drag-end", lambda *_: self.day.seek(None))
        drag.connect("cancel", lambda *_: self.day.seek(None))
        self.add_controller(drag)

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def _begin(self, g, x, y):
        if y < pth_ds.dp(190) or self.day.row() is None or self.day.closing:
            g.set_state(Gtk.EventSequenceState.DENIED)
            return
        g.set_state(Gtk.EventSequenceState.CLAIMED)
        self._from = x
        self._seek(x)

    def _seek(self, x):
        d = self.day
        d.seek(round(d.first + (temps.SLOTS - d.first) * max(0.0, min(1.0, x / self.get_width()))))

    def do_snapshot(self, snap):
        dp, d, put = pth_ds.dp, self.day, self.texts.put
        w, h = self.get_width(), self.get_height()
        fg, dim = home_temps.rgba(d.pal["fg"]), home_temps.rgba(d.pal["hp_dim"])
        put(snap, self.texts.layout(d.title, 26, 700, w - dp(28) - d.tools_w), dp(28), dp(19), fg)
        big = self.texts.layout(d.big, 84, 700, tight=0.04)
        put(snap, big, dp(26), dp(98) - big.get_pixel_size()[1] / 2, fg)
        put(snap, self.texts.layout(d.sub, 17, 500, w - dp(56)), dp(31), dp(146), dim)
        top = dp(190)
        row = d.row()
        if row is None:
            lay = self.texts.layout(d.why, 17, 500)
            put(snap, lay, w / 2, top + (h - top) / 2 - dp(20), dim, 0.5)
        else:
            snap.save()
            snap.translate(home_temps.Graphene.Point().init(0, top))
            self._plot(snap, row, w, h - top)
            snap.restore()

    def _plot(self, snap, row, w, h):
        dp, d = pth_ds.dp, self.day
        vals = [v for v in row[d.first:] if v is not None]
        low, high = min(vals), max(vals)
        span = max(high - low, MIN_SPAN[d.metric] * (1.8 if d.metric == "t" and d.unit == "°F" else 1))
        low = high - span                      # a csúcs mindig ugyanabban a magasságban van
        top, tall = h * TOP, h * TALL
        made = (tuple(row), d.first, d.metric, d.theme, w, h)
        if made != self._made:
            self._made, self._tex = made, self._paint(curve(row, d.first, low, span, w, top, tall), row, w, int(h))
        snap.append_texture(self._tex, home_temps.rect(0, 0, w, int(h)))
        ink, n = home_temps.rgba(temps.INK[d.theme]), temps.SLOTS - d.first

        def at(i):
            return w * (i - d.first) / n, top + tall - (row[i] - low) * tall / span
        end = d.history.end
        start = d.history.time(d.first)
        for t, text in temps.hour_marks(start, end, 4 if d.first == 0 else 2):
            x = w * (t - start) / (end - start)
            if dp(30) < x < w - dp(30):
                self.texts.put(snap, self.texts.layout(text, 15, 500), x, h - dp(31), ink, 0.5)
        if d.touch is not None:
            x = w * (d.touch - d.first) / n
            y = at(d.touch)[1] if row[d.touch] is not None else h
            snap.append_color(ink, home_temps.rect(x - dp(3) / 2, y, dp(3), h - y))
            if row[d.touch] is not None:
                for r, color in ((12, d.pal["hp_sheet"]), (8, d.pal["fg"])):
                    home_temps.disc(snap, home_temps.rgba(color), x - dp(r), y - dp(r), dp(2 * r), dp(2 * r))
            return
        tops = [max(range(d.first, len(row)), key=lambda i: -1e9 if row[i] is None else row[i]),
                min(range(d.first, len(row)), key=lambda i: 1e9 if row[i] is None else row[i])]
        spots, side = [at(i) for i in tops], dp(64)
        xs = [max(side, min(w - side, x)) for x, _y in spots]
        if abs(spots[0][1] - spots[1][1]) < dp(48):
            xs = apart(*xs, dp(84), side, w - side)
        for i, x, (_x, y), drop in zip(tops, xs, spots, (14, 18), strict=True):
            for text, weight, dy in ((d.text(row[i]), 600, 0), (temps.clock(round(d.history.time(i) / 60) * 60), 500, 20)):
                self.texts.put(snap, self.texts.layout(text, 15, weight), x, y + dp(drop + dy), ink, 0.5)

    def _paint(self, lines, row, w, h):
        """A görbe alatti terület képe: képpontra igazított oszlopok, mind az akkori érték színével."""
        d, surf = self.day, cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr, tint, n = cairo.Context(surf), temps.tint if d.metric == "t" else temps.wet, temps.SLOTS - d.first
        for line in lines:
            cr.move_to(line[0][0], h)
            for x, y in line:
                cr.line_to(x, y)
            cr.line_to(line[-1][0], h)
            cr.close_path()
        cr.clip()
        last, left = None, 0
        for i in range(d.first, len(row) + 1):       # a színe fél fokonként vált
            v = row[i] if i < len(row) else None
            color = None if v is None else tint(round(v * 2) / 2, d.unit, d.theme)
            if color == last and i < len(row):
                continue
            x = min(w, max(0, round(w * (i - d.first - 0.5) / n)))
            if last is not None:
                cr.set_source_rgb(*(c / 255 for c in last))
                cr.rectangle(left, 0, x - left if i < len(row) else w - left, h)
                cr.fill()
            last, left = color, x
        surf.flush()
        return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(bytes(surf.get_data())),
                                     surf.get_stride())


class Day(home_detail.Card):
    """`eid`: a hőmérő; `d`: a csempe élő értékei, ha onnan nyílt, különben None (a hőmérséklet-oldalról)."""

    def __init__(self, owner, eid, d, start, place, snap):
        super().__init__(owner, d["key"] if d else eid, start, place)
        self.eid, self.d = eid, d
        self.metric, self.first, self.touch = "t", 0, None
        self.theme, self.history, self.unit = owner.theme, None, "°C"
        self.title = self.big = self.sub = self.why = ""
        self.item, self._last_color = None, None
        self._build()
        self.refresh(snap)

    def _build(self):
        self.view = View(self)
        self.card = Gtk.Overlay(child=self.view)
        self.icons, self.tools = {}, Gtk.Box(halign=Gtk.Align.END, valign=Gtk.Align.START, css_classes=["ds-hp-det-tools"])
        for name, icon, fn in (("hide", "ha_hide", self._hide), ("star", "star", self._star),
                               ("x", "nav_close", self.owner.close_detail)):
            ic = pth_ds.Icon(icon, size_dp=26)
            ic.widget.set_halign(Gtk.Align.CENTER)
            b = Gtk.Button(css_classes=["ds-hp-x"], child=ic.widget)
            b.connect("clicked", lambda _b, fn=fn: self.closing or fn())
            self.icons[name] = (b, ic)
            self.tools.append(b)
        self.tools_w = pth_ds.dp(pth_design.SIZE["hp_det_tools"]) + pth_ds.dp(24)
        self.segs = Gtk.Box(halign=Gtk.Align.END, valign=Gtk.Align.START, spacing=pth_ds.dp(12),
                            css_classes=["ds-hp-segs"])
        self.metric_seg = self._seg((("t", "Hőfok"), ("p", "Pára")), self._set_metric)
        self.hours_seg = self._seg(((HALF, "12 óra"), (0, "24 óra")), self._set_first)
        self.card.add_overlay(self.tools)
        self.card.add_overlay(self.segs)

    def _seg(self, options, fn):
        """Kapcsoló két lehetőséggel; {érték: gomb} és a doboza."""
        box, btns = Gtk.Box(css_classes=["ds-hp-seg"], homogeneous=True), {}
        for value, text in options:
            b = btns[value] = Gtk.Button(css_classes=["ds-hp-segb"], label=text)
            b.connect("clicked", lambda _b, v=value: self.closing or fn(v))
            box.append(b)
        self.segs.append(box)
        return box, btns

    # ------------------------------------------------------------------ adatok
    def refresh(self, snap):
        """Új pillanatkép; hamis, ha a hőmérő (vagy a csempéje) megszűnt."""
        t = snap["temps"]
        item = t["items"].get(self.eid)
        d = snap["tiles"].get(self.key) if self.d is not None else None
        if item is None or (self.d is not None and d is None):
            return False
        self.item, self.d = item, d
        self.history, self.unit = t["history"], t["unit"]
        self.why = "Az elmúlt nap betöltése…" if t["loading"] else "Ehhez a hőmérőhöz most nincs előzmény"
        self.live = snap["status"] == "connected"
        self.star_key = item["tile"] if d is not None or (
            snap["tiles"].get(item["tile"]) or {}).get("kind") == "temperature" else None
        self.fav, self.starred = self.star_key in snap["favorites"], len(snap["starred"])
        self.title = d["full"] if d is not None else item["label"]
        if self.metric == "p" and item["humidity"] is None and self.row() is None:
            self.metric = "t"
        self.paint()
        return True

    def row(self):
        """A kiválasztott mérés sora, a végén a mostani értékkel; None, ha nincs előzménye."""
        r = self.history.rows.get(self.eid if self.metric == "t" else self.item["humidity_id"]) if self.history else None
        if r is None:
            return None
        now = self._now()
        r = [*r[:-1], now if now is not None else None]
        return r if sum(v is not None for v in r[self.first:]) > 1 else None

    def _now(self):
        return self.item["value" if self.metric == "t" else "humidity"]

    def text(self, v):
        return "–" if v is None else f"{ha_text.hu(v)}°" if self.metric == "t" else f"{round(v)}%"

    def paint(self):
        r, h = self.item, self.history
        row = self.row()
        if row is None:
            self.touch = None
        if self.touch is not None:
            v = row[self.touch]
            self.big = self.text(v)
            time = "Most" if self.touch >= temps.SLOTS else temps.when(h.time(self.touch), h.end)
            self.sub = time if v is not None else f"{time}, nincs adat"
        else:
            self.big = self.text(self._now())
            damp = f"{round(r['humidity'])}% páratartalom" if r["humidity"] is not None else ""
            trend = TRENDS.get(h.trend(self.eid, r["value"], self.unit), "") if h else ""
            power = f"elem {round(r['battery'])}%" if r["battery"] is not None else ""
            parts = ["páratartalom", power] if self.metric == "p" else [damp, trend, power]
            self.sub = ", ".join(x for x in parts if x)
            self.sub = self.sub[:1].upper() + self.sub[1:]
        for (box, btns), now, shown in ((self.metric_seg, self.metric, r["humidity_id"] is not None),
                                        (self.hours_seg, self.first, h is not None and self.eid in h.rows)):
            box.set_visible(shown)
            for value, b in btns.items():
                pth_ds.set_class(b, "is-on", value == now)
        self.icons["star"][0].set_visible(self.star_key is not None)
        self.icons["star"][1].set_name("star_on" if self.fav else "star")
        for _b, ic in self.icons.values():
            ic.set_color(self.pal["fg"])
        # Kapcsolat nélkül a betöltött nap nézhető marad és az X zár; az elrejtés és a csillag nem él
        self.card.set_can_target(not self.closing)
        for w in (self.view, self.icons["hide"][0], self.icons["star"][0]):
            w.set_opacity(1.0 if self.live else 0.4)
        for name in ("hide", "star"):
            self.icons[name][0].set_can_target(self.live)
        self.view.queue_draw()

    def set_palette(self, pal):
        self.pal, self.theme = pal, self.owner.theme
        self.paint()

    def seek(self, i):
        if i != self.touch:
            self.touch = i
            self.paint()

    def _set_metric(self, m):
        self.metric, self.touch = m, None
        self.paint()

    def _set_first(self, first):
        self.first, self.touch = first, None
        self.paint()

    # ------------------------------------------------------------------ műveletek
    def _star(self):
        if not self.fav and self.starred >= ha_text.model.MAX_FAVORITES:
            self.owner.app.show_toast(f"Legfeljebb {ha_text.model.MAX_FAVORITES} csillagozott eszköz lehet", "star")
            return
        self.owner.ha.set_favorite(self.star_key, not self.fav)

    def _hide(self):
        """A csempéből nyitva az eszköz rejtődik el, a hőmérséklet-oldalról nyitva csak onnan marad ki."""
        if self.d is not None:
            self.owner.ha.set_visible(self.key, False)
            self.owner.app.show_toast("Elrejtve. Az Eszközök lapon visszahozható", "ha_hide")
        else:
            self.owner.ha.set_thermometer(self.eid, False)
            self.owner.app.show_toast("Kimarad erről az oldalról. A Beállításokban visszahozható", "ha_hide")
        self.owner.close_detail()

    def warm(self):
        """Előmelegítéshez: egy kitalált nap, hogy a görbe és a feliratai is kirajzolódjanak."""
        if self.history is None and self._now() is not None:
            wave = [self._now() + (i % 48) / 12 for i in range(temps.SLOTS + 1)]
            self.history = temps.History(0.0, {self.eid: wave})
            self.paint()

    def failed(self):
        """Itt nincs mit kapcsolni."""

    # ------------------------------------------------------------------ mozgás
    def color(self):
        if self.d is not None:
            return home_detail.tile_color(self.d, self.pal)
        self.tile = self.owner.pin_rect(self.eid) or self.tile       # a felirat közben odébb mehetett
        self._last_color = self.owner.temps.color_at(self.eid) or self._last_color or home_temps.rgba(self.pal["hp_sheet"])
        return self._last_color
