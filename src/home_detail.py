#!/usr/bin/env python3
"""Pi5 Touch Home – egy eszköz részletablaka az Otthon ablak fölött (home_panel.py).

A mozgás a `Card` dolga, a hőmérő napi ablaka (home_day.py) is ebből készül: onnan nő ki, amire
koppintottak, és oda húzódik vissza, mindig annak a mostani színére. A kártya mindvégig a végső helyén és
méretében van elrendezve; mozgás közben csak a kivágása, a háttere és az eltolása változik, így nincs
újraelrendezés. Hogy mi van benne, azt a ha_text.detail() mondja meg, a kapcsolás a ha_client.act() dolga.

Húzás és léptetés közben a saját érték látszik (`held`), amíg a valódi utol nem éri.
"""
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import ha_text  # noqa: E402
import home_color  # noqa: E402
import home_light  # noqa: E402
import theme  # noqa: E402
from fs_transition import ease_out_cubic_bezier, lerp  # noqa: E402

OPEN_S, CLOSE_S = 0.34, 0.24
FADE = 0.12                   # a kártya útjának ekkora elején tűnik elő a csempe felirata fölött
DIM = (0, 0, 0, 0.60)
HOLD_S = 1.0                  # elengedés után ennyi ideig várjuk a valódi értéket
ASK_S = 4.0
LINES = 3


def _dp(name):
    return pth_ds.dp(pth_design.SIZE[name])


def _color(rgb, alpha=1.0):
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = (*(v / 255 for v in rgb), alpha)
    return c


def _parse(color):
    c = Gdk.RGBA()
    c.parse(color)
    return c


def _fill(snap, color, x, y, w, h, r=0.0):
    if r:
        snap.push_rounded_clip(home_light.rounded(x, y, w, h, r))
    snap.append_color(color, Graphene.Rect().init(x, y, w, h))
    if r:
        snap.pop()


def card_rect(pan, width, height):
    """A kártya helye: a panel közepe fölött, legfeljebb akkora, mint a panel."""
    x, y, w, h = pan
    cw, ch = min(width, w), min(height, h)
    return x + (w - cw) // 2, y + (h - ch) // 2, cw, ch


def level_at(pos, height, step, top):
    """A csúszka értéke az ujj helyén; `top`: felülről telik."""
    share = max(0.0, min(1.0, pos / height if top else 1.0 - pos / height))
    return min(100, round(round(share * 100 / step) * step, 2))


class LevelBar(Gtk.Widget):
    """Függőleges csúszka: az ujj helye az érték, már az érintéskor."""

    def __init__(self, on_change):
        super().__init__(css_classes=["ds-hp-level"], valign=Gtk.Align.FILL)
        self.on_change = on_change             # (érték, vége-e)
        self.value, self.step, self.top = 0, 1, False
        self.plate = self.grip = _color((128, 128, 128))
        self.fill, self.light = None, home_light.Light()
        self.dragging, self._y0 = False, 0.0
        self.set_size_request(_dp("hp_level_w"), -1)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", lambda _g, _dx, dy: self._move(self._y0 + dy))
        drag.connect("drag-end", lambda *_: self.release())
        drag.connect("cancel", lambda *_: self.release())
        self.add_controller(drag)

    def _begin(self, gesture, _x, y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.dragging, self._y0 = True, y
        self._move(y)

    def _move(self, y):
        v = level_at(y, max(1, self.get_height()), self.step, self.top)
        if self.dragging and v != self.value:
            self.value = v
            self.light.go(self.fill(v), True)
            self.queue_draw()
            self.on_change(v, False)

    def release(self):
        """A húzás vége; az utolsó érték akkor is kimegy, ha a húzás megszakadt."""
        if self.dragging:
            self.dragging = False
            self.on_change(self.value, True)

    def show(self, sl, fill, plate, grip, now):
        """`fill`: a kitöltés színe (home_color.Tone) egy értéknél; `now`: a színe is azonnal váltson. Igaz, ha a színe
        még úszik a helyére."""
        self.step, self.top, self.fill = sl["step"], sl["top"], fill
        self.plate, self.grip = plate, grip
        now = now or self.dragging or not self.value       # üres csúszkán nincs miből átúszni
        if not self.dragging:
            self.value = sl["value"]
        self.queue_draw()
        return self.light.go(fill(self.value), now)

    def tick(self, now):
        """A szín következő képkockája; igaz, amíg változik."""
        self.queue_draw()
        return self.light.step(now)

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        snap.push_rounded_clip(home_light.rounded(0, 0, w, h, _dp("hp_radius")))
        _fill(snap, self.plate, 0, 0, w, h)
        fh = h * self.value / 100.0
        if fh > 0:
            y = 0 if self.top else h - fh
            home_light.surface(snap, home_light.rgba(self.light.rgb), 0, y, w, fh, 0, self.light.shine)
            gh, inset = pth_ds.dp(5), pth_ds.dp(56)
            gap = pth_ds.dp(10)
            gy = fh - gap - gh if self.top else y + gap
            _fill(snap, self.grip, inset, max(0, min(h - gh, gy)), w - 2 * inset, gh, gh / 2)
        snap.pop()


class Dot(Gtk.Widget):
    """Egy fényszín kör alakú mintája; a kiválasztottat gyűrű jelzi."""

    def __init__(self, rgb):
        super().__init__(can_target=False)
        self.rgb, self.ring = rgb, None
        self.set_size_request(_dp("hp_dot"), _dp("hp_dot"))

    def mark(self, ring):
        self.ring = ring
        self.queue_draw()

    def do_snapshot(self, snap):
        size, line = self.get_width(), pth_ds.dp(3)
        inset = 2 * line if self.ring is not None else 0
        _fill(snap, _color(self.rgb), inset, inset, size - 2 * inset, size - 2 * inset, size / 2 - inset)
        ring = self.ring if self.ring is not None else _color((0, 0, 0), 0.16)
        snap.append_border(home_light.rounded(0, 0, size, size, size / 2), [line if self.ring is not None else 1] * 4, [ring] * 4)


def tile_color(d, pal, light):
    """Egy csempe alapszíne most, a fényével (home_light.Light) együtt."""
    if ha_text.tile_look(d) == "warn":
        return _parse(pal["warn"])
    a, k = _parse(pal["plate"]), light.on
    if not k:
        return a
    b = home_light.rgba(light.rgb)
    return _color([255 * lerp(getattr(a, c), getattr(b, c), k) for c in ("red", "green", "blue")])


class Card:
    """Egy kinövő és visszahúzódó kártya mozgása és rajza. `rect`: ahonnan kinő, a képernyőn; `place`: a kész
    kártya helye. A leszármazott adja a tartalmat (`card`), a kiindulás színét (`color`) és sarkát (`corner`); ha
    csempéből nő ki, a `glow` a csempe fénye."""
    glow = None
    corner = 20

    def __init__(self, owner, key, rect, place):
        self.owner, self.key, self.tile, self.place = owner, key, rect, place
        self.pal = owner.pal
        self.e, self._from, self._to, self._t0 = 0.0, 0.0, 1.0, None
        self.closing = False

    def go(self, to):
        self._from, self._to, self._t0 = self.e, to, None

    def close(self):
        self.closing = True
        self.card.set_can_target(False)

    def refresh(self, snap):
        """Új pillanatkép; hamis, ha az eszköz megszűnt."""
        d = snap["tiles"].get(self.key)
        if d is not None:
            self.update(d, snap)
        return d is not None

    def step(self, now):
        """A mozgás következő állása; igaz, amíg tart."""
        if self.e == self._to:
            return False
        if self._t0 is None:
            self._t0 = now
        p = (now - self._t0) / (OPEN_S if self._to > 0.5 else CLOSE_S)
        self.e = self._to if p >= 1.0 else lerp(self._from, self._to, ease_out_cubic_bezier(p))
        return self.e != self._to

    def draw(self, snap, scene, width, height, alpha):
        """`height`: a sáv fölötti rész; `alpha`: a becsukódó Otthon ablakkal együtt halványul."""
        e, pal = self.e, self.pal
        if alpha < 1.0:
            snap.push_opacity(alpha)
        _fill(snap, _color(DIM[:3], DIM[3] * e), 0, 0, width, height)
        a, b = self.color(), _parse(pal["sheet"])      # a `tile` helyét is ez igazítja
        fx, fy, fw, fh = self.place
        tx, ty, tw, th = self.tile
        x, y, w, h = lerp(tx, fx, e), lerp(ty, fy, e), lerp(tw, fw, e), lerp(th, fh, e)
        bg = Gdk.RGBA()
        bg.red, bg.green, bg.blue, bg.alpha = (lerp(getattr(a, c), getattr(b, c), e) for c in
                                               ("red", "green", "blue", "alpha"))
        r = lerp(pth_ds.dp(self.corner), _dp("hp_radius"), e)
        solid = min(1.0, e / FADE)               # az első pillanatban a csempe felirata még átlátszik rajta
        bg.alpha *= solid
        home_light.shadow(snap, "card", x, y, w, h, e)
        light = 0.0
        if self.glow is not None and self.glow.on:
            light = (1.0 - e) * solid * self.glow.on * self.glow.shine
        home_light.surface(snap, bg, x, y, w, h, r, light)
        snap.push_rounded_clip(home_light.rounded(x, y, w, h, r))
        shown = max(0.0, (e - 0.25) / 0.75)
        if shown > 0.0:
            if shown < 1.0:
                snap.push_opacity(shown)
            snap.save()
            snap.translate(Graphene.Point().init(x - fx, y - fy))
            scene.snapshot_child(self.card, snap)
            snap.restore()
            if shown < 1.0:
                snap.pop()
        snap.pop()
        if alpha < 1.0:
            snap.pop()

    def drop(self, drawn=None):
        """Vége: a kártya mindent elenged, különben a gombjaival egymást tartanák bent (lásd ds.free_gestures).
        `drawn`: a húzható, saját rajzú eleme."""
        self.card.unparent()
        if drawn is not None:
            pth_ds.free_gestures(drawn)
        vars(self).clear()


class Detail(Card):
    """`owner`: a HomePanel; `d`: a csempe élő értékei; `rect`: a csempe helye a képernyőn."""

    def __init__(self, owner, d, rect, snap):
        super().__init__(owner, d["key"], rect, owner.card)
        self.d, self.glow = d, owner.light_of(d)
        self.held, self._until, self._hold_src = None, 0.0, 0
        self._ask, self._ask_src = None, 0
        self.shape = None
        self._build()
        self.update(d, snap)

    # ------------------------------------------------------------------ felépítés
    def _build(self):
        self.box = Gtk.Box(css_classes=["ds-hp-det"], spacing=pth_ds.dp(36))
        self.icons = {}
        tools = Gtk.Box(halign=Gtk.Align.END, valign=Gtk.Align.START, css_classes=["ds-hp-det-tools"])
        for name, icon, fn in (("hide", "ha_hide", self._hide), ("star", "star", self._star),
                               ("x", "nav_close", self.owner.close_detail)):
            ic = self.icons[name] = pth_ds.Icon(icon, size_dp=26)
            ic.widget.set_halign(Gtk.Align.CENTER)
            b = Gtk.Button(css_classes=["ds-hp-x"], child=ic.widget)
            b.connect("clicked", lambda _b, fn=fn: self.closing or fn())
            tools.append(b)
        self.card = Gtk.Overlay(child=self.box)
        self.card.add_overlay(tools)

    def _rebuild(self, v):
        """A tartalom az eszköz mostani képességeihez."""
        self._unask()
        pth_ds.clear_box(self.box)
        self.level = None
        if v["slider"] is not None:
            self.level = LevelBar(self._dragged)
            self.box.append(self.level)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.title = pth_ds.label("", ("ds-hp-det-title",), wrap=True)
        self.title.set_lines(2)
        self.title.set_margin_end(_dp("hp_det_tools"))
        self.room = pth_ds.label("", ("ds-hp-det-dim",))
        self.big = pth_ds.label("", ("ds-hp-det-big",))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self.big)
        self.lines = [pth_ds.label("", ("ds-hp-det-dim",)) for _ in range(LINES)]
        for lb in self.lines:
            body.append(lb)
        if v["target"] is not None:
            pm = Gtk.Box(homogeneous=True, spacing=pth_ds.dp(10), css_classes=["ds-hp-det-pm"])
            for text, up in (("−", False), ("+", True)):
                b = Gtk.Button(css_classes=["ds-hp-btn", "is-step"], label=text)
                b.connect("clicked", lambda _b, up=up: self._step(up))
                pm.append(b)
            body.append(pm)
        self.dots = []
        for part in ("whites", "colors"):
            if v[part]:
                body.append(self._dot_row(v[part], ends=("Meleg", "Hideg") if part == "whites" else None))
        self.btns = {}
        self.rows = {}
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-hp-det-rows"])
        grids = [self._button_grid(items, min(4, len(items))) for items in (v["modes"], v["buttons"]) if items]
        if v["members"]:                    # csoport: a közös vezérlés alatt a tagok, együtt görgethetők
            for g in grids:
                body.append(g)
        for m in v["members"]:
            rows.append(self._row(m["entity_id"], m["name"], lambda e=m["entity_id"]: self._member(e)))
        for ex in v["extras"]:
            rows.append(self._row(ex["entity_id"], ex["name"], lambda e=ex["entity_id"]: self._extra(e)))
        if v["color_picker"] is not None:
            rows.append(self._row("color_picker", "Színválasztó", self._color_picker))
        if v["confirm"] is not None:
            rows.append(self._row("confirm", "Megerősítés kapcsolás előtt", self._confirm))
        if rows.get_first_child() is not None:
            body.append(rows)
        sc = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                                child=body, vexpand=True)
        for w in (self.title, self.room, sc):
            col.append(w)
        for g in grids if not v["members"] else ():
            col.append(g)
        self.box.append(col)

    def _dot_row(self, items, ends=None):
        row = Gtk.Box(spacing=pth_ds.dp(8 if ends else 10), css_classes=["ds-hp-det-dots"])
        if ends:
            row.append(pth_ds.label(ends[0], ("ds-hp-dot-end",), ellipsize=False, valign=Gtk.Align.CENTER))
        for action, value, rgb, _on in items:
            dot = Dot(rgb)
            b = Gtk.Button(css_classes=["ds-hp-dot"], child=dot)
            b.connect("clicked", lambda _b, a=action, x=value: self._act(a, x))
            self.dots.append(dot)
            row.append(b)
        if ends:
            row.append(pth_ds.label(ends[1], ("ds-hp-dot-end",), ellipsize=False, valign=Gtk.Align.CENTER))
        return row

    def _button_grid(self, items, cols):
        grid = Gtk.Grid(column_homogeneous=True, column_spacing=pth_ds.dp(10), row_spacing=pth_ds.dp(10),
                        css_classes=["ds-hp-det-btns"])
        for i, (action, value, text, _on) in enumerate(items):
            lb = pth_ds.label(text, xalign=0.5)
            b = Gtk.Button(css_classes=["ds-hp-btn"], child=lb, hexpand=True)
            b.connect("clicked", lambda _b, a=action, x=value: self._press(a, x))
            self.btns[(action, value)] = (b, lb)
            grid.attach(b, i % cols, i // cols, 1, 1)
        return grid

    def _row(self, rid, text, fn):
        """Kapcsolós sor: az egész koppintható, a kapcsoló csak kijelez."""
        sw = Gtk.Switch(css_classes=["ds-switch"], can_target=False, can_focus=False, valign=Gtk.Align.CENTER)
        box = Gtk.Box(spacing=pth_ds.dp(12))
        lb = pth_ds.label(text, hexpand=True)
        box.append(lb)
        box.append(sw)
        b = Gtk.Button(css_classes=["ds-hp-row"], child=box)
        b.connect("clicked", lambda *_: fn())
        self.rows[rid] = (b, lb, sw)
        return b

    # ------------------------------------------------------------------ frissítés
    def _real(self):
        """A csúszka vagy a cél valódi értéke, ha van ilyen."""
        v = ha_text.detail(self.d)
        part = v["slider"] or v["target"]
        return part["value"] if part is not None else None

    def _dragging(self):
        return self.level is not None and self.level.dragging

    def _check_held(self):
        if self.held is None or self._dragging():
            return
        real, moving = self._real(), self.d["state"] in ("opening", "closing")
        if real is None or abs(real - self.held) < 0.05 or (time.monotonic() >= self._until and not moving):
            self.held = None

    def update(self, d, snap):
        """Új élő értékek; húzás közben az ujj értéke marad. Záródás közben már csak a csempe színe számít."""
        self.d, self.glow = d, self.owner.light_of(d)
        if self.closing:
            return
        self.live = snap["status"] == "connected"
        self.fav = self.key in snap["favorites"]
        self.starred = len(snap["starred"])
        if self.shape is not None:
            self._check_held()
        self._paint()

    def _paint(self):
        d = self.d
        v = ha_text.detail(d, self.held)
        shape = ha_text.detail_shape(v)
        if shape != self.shape:
            if self.shape is not None and self._dragging():
                return
            self.shape = shape
            self._rebuild(v)
        room = self.owner.room_name(d["room"])
        for lb, text in ((self.title, d["short"]), (self.room, room), (self.big, v["big"]),
                         *zip(self.lines, [*v["lines"], *[""] * LINES], strict=False)):
            if lb.get_label() != text:
                lb.set_label(text)
        # A redőny sora húzás közben is a helyén marad, hogy alatta semmi ne ugráljon
        steady = self.lines[0] if v["slider"] is not None and v["slider"]["top"] else None
        for lb in (self.room, *self.lines):
            lb.set_visible(bool(lb.get_label()) or lb is steady)
        pth_ds.set_class(self.big, "is-text", not any(c.isdigit() for c in v["big"]))
        pal = self.pal
        if self.level is not None:
            grip = _color((255, 255, 255), 0.55) if v["slider"]["top"] else _color((0, 0, 0), 0.22)
            if ha_text.tile_look(d) == "on" or d["kind"] == "light":       # ugyanaz a szín, mint a csempén
                last = self.glow.tone if ha_text.unreported(d) else None

                def fill(x):
                    return last or home_color.tone(d, pal, x / 100)
                if d["kind"] != "light":
                    grip = home_light.rgba(pal["on_fg"], 0.45)
            else:
                plain = home_color.Tone(theme.rgb(pal["hp_level"]), 0.0, pal["fg"], pal["dim"])

                def fill(_x):
                    return plain
            now, self._drawn_pal = self.owner.still() or pal is not self._drawn_pal, pal
            if self.level.show(v["slider"], fill, _parse(pal["plate"]), grip, now):
                self.owner.light_up(self)
        ring = _parse(pal["fg"])
        for dot, item in zip(self.dots, [*v["whites"], *v["colors"]], strict=True):
            dot.mark(ring if item[3] else None)
        for action, value, text, on in [*v["modes"], *v["buttons"]]:
            b, lb = self.btns[(action, value)]
            ask = self._ask == (action, value)
            pth_ds.set_class(b, "is-on", on and not ask)
            for m in theme.CLIMATE if action == "mode" else ():
                pth_ds.set_class(b, f"is-{m}", on and not ask and value != "off" and m == home_color.climate_mode(d))
            pth_ds.set_class(b, "is-ask", ask)
            lb.set_label(ha_text.ask_text(d, self._as_action(action, value)) or text if ask else text)
        for ex in [*v["extras"], *v["members"]]:
            b, lb, sw = self.rows[ex["entity_id"]]
            b.set_sensitive(ex["available"] and ex["on"] is not None)
            ask = ha_text.ask_text(ex, "toggle") if self._ask == ("member", ex["entity_id"]) else None
            lb.set_label(f"{ex['name']}: {ask}" if ask else ex["name"])
            if sw.get_active() != bool(ex["on"]):
                sw.set_active(bool(ex["on"]))
        if v["color_picker"] is not None and self.rows["color_picker"][2].get_active() != v["color_picker"]:
            self.rows["color_picker"][2].set_active(v["color_picker"])
        if v["confirm"] is not None and self.rows["confirm"][2].get_active() != v["confirm"]:
            self.rows["confirm"][2].set_active(v["confirm"])
        self.box.set_can_target(self.live)
        self.box.set_opacity(1.0 if self.live else 0.4)
        self.icons["star"].set_name("star_on" if self.fav else "star")
        for ic in self.icons.values():
            ic.set_color(pal["fg"])

    def set_palette(self, pal):
        self.pal, self.glow = pal, self.owner.light_of(self.d)
        self._paint()

    def tick(self, now, _pal):
        """A csúszka színének következő képkockája; igaz, amíg változik."""
        return self.level is not None and self.level.tick(now)

    # ------------------------------------------------------------------ műveletek
    def _act(self, action, value=None, entity_id=None):
        if not self.closing and self.live:
            self.owner.ha.act(self.key, action, value, entity_id)

    @staticmethod
    def _as_action(action, value):
        """A megerősítés szempontjából egy üzemmód be- vagy kikapcsolás."""
        return ("off" if value == "off" else "on") if action == "mode" else action

    def _press(self, action, value):
        if self._sure((action, value), ha_text.ask_text(self.d, self._as_action(action, value))):
            self.held = None
            self._act(action, value)
        self._paint()

    def _sure(self, what, ask):
        """Mehet-e a művelet: nem kell kérdezni, vagy ez már a megerősítő koppintás."""
        ok = not ask or self._ask == what
        self._unask()
        if not ok:
            self._ask = what
            self._ask_src = GLib.timeout_add(int(ASK_S * 1000), self._ask_over)
        return ok

    def _member(self, eid):
        """Egy csoport egy tagjának saját kapcsolója."""
        m = next((x for x in self.d["members"] if x["entity_id"] == eid), None)
        if m is not None and self._sure(("member", eid), ha_text.ask_text(m, "toggle")):
            self._act("off" if m["on"] else "on", entity_id=eid)
        self._paint()

    def _ask_over(self):
        self._ask, self._ask_src = None, 0
        self._paint()
        return False

    def _unask(self):
        if self._ask_src:
            GLib.source_remove(self._ask_src)
        self._ask, self._ask_src = None, 0

    def _hold(self, value):
        """A saját érték marad kint, amíg a valódi utoléri, de legfeljebb HOLD_S ideig."""
        self.held, self._until = value, time.monotonic() + HOLD_S
        if self._hold_src:
            GLib.source_remove(self._hold_src)
        self._hold_src = GLib.timeout_add(int(HOLD_S * 1000) + 20, self._hold_over)

    def _hold_over(self):
        self._hold_src = 0
        self._check_held()
        self._paint()
        return False

    def _dragged(self, value, done):
        self._hold(value)
        if not done or self._sent != value:
            self._sent = value
            self._act("level", ha_text.slider_level(self.d, value))
        self._paint()

    _sent = _drawn_pal = None

    def _step(self, up):
        target = ha_text.detail(self.d, self.held)["target"]
        if target is None:
            return
        value = ha_text.stepped(target, up)
        if value != target["value"]:
            self._hold(value)
            self._act("level", value)
            self._paint()

    def _extra(self, eid):
        ex = next((x for x in self.d["extras"] if x["entity_id"] == eid), None)
        if ex is not None:
            self._act("off" if ex["on"] else "on", entity_id=eid)

    def _color_picker(self):
        self.owner.ha.set_color_picker(self.key, not self.d["color_picker"])

    def _confirm(self):
        self.owner.ha.set_confirm(self.key, not self.d["confirm"])

    def _star(self):
        if not self.fav and self.starred >= ha_text.model.MAX_FAVORITES:
            self.owner.app.show_toast(f"Legfeljebb {ha_text.model.MAX_FAVORITES} csillagozott eszköz lehet", "star")
            return
        self.owner.ha.set_favorite(self.key, not self.fav)

    def _hide(self):
        self.owner.ha.set_visible(self.key, False)
        self.owner.app.show_toast("Elrejtve. Az Eszközök lapon visszahozható", "ha_hide")
        self.owner.close_detail()

    def failed(self):
        """A kapcsolás nem sikerült: vissza a valódi értékre."""
        if not self._dragging():
            self.held = None
            self._paint()

    # ------------------------------------------------------------------ mozgás
    def color(self):
        return tile_color(self.d, self.pal, self.glow)

    def close(self):
        if self.level is not None:
            self.level.release()
        super().close()

    def drop(self):
        self.owner.light_down(self)
        if self.level is not None:
            self.level.release()
        self._unask()
        if self._hold_src:
            GLib.source_remove(self._hold_src)
            self._hold_src = 0
        super().drop(self.level)
