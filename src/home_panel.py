#!/usr/bin/env python3
"""Pi5 Touch Home – az Otthon gomb és az abból kinövő ablak (Home Assistant).

A gombot az alsó sáv rajzolja (bar.py); az élő szövegét ez a modul adja, a szélességére vágva (a tartalék sávnak,
a waybarnak kész jelöléssel, fájlban). Az ablak egyetlen, a sávot is lefedő átlátszó OVERLAY réteg: a gomb helyén ugyanazt rajzolja, mint a
sáv, így a kinövés első és utolsó képkockája azonos vele, és közben semmi nem ugrik. Érintést csak a sáv
fölött, a gombon és a sáv üres részein vesz el; a sáv többi gombja alatta működik.

Csak mentett kulcs mellett töltődik be (ha_service.py). Zárva nincs időzítője és nem rajzol: a változásokból
csak a gomb szövegét követi, az ablak nyitáskor frissül.

Egy eszköz részletablaka (home_detail.py) ugyanebben a rétegben, a panel fölött van: hosszú nyomás, a csempe
jele, érzékelőnél és fűtésnél a sima koppintás nyitja. Amíg kint van, a csempék sorrendje nem változik.

A „Hőmérséklet” sor lapja nem csempékből áll: a home_temps.py rajzolja, egy szoba napja a home_day.py. Az elmúlt
napot csak akkor kérjük, amíg ezek valamelyike látszik (`_watch_day`).

Nyitott ablaknál egy csempe magától nem mozdul el (`_held`); a felhasználó a Rendezés gombbal húzhatja át
őket (home_arrange.py).
"""
import os
import time
from collections import deque

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import event_log as pth_event_log  # noqa: E402
import ha_cameras  # noqa: E402
import ha_temps  # noqa: E402
import ha_text  # noqa: E402
import home_arrange  # noqa: E402
import home_cameras  # noqa: E402
import home_day  # noqa: E402
import home_detail  # noqa: E402
import home_light  # noqa: E402
import home_temps  # noqa: E402
import osk_proxy as pth_osk  # noqa: E402
import waybar_nav as pth_waybar_nav  # noqa: E402
from fs_transition import ease_out_cubic_bezier, lerp  # noqa: E402

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS  # noqa: E402
except (ImportError, ValueError):
    LS = None

FAVORITES, TEMPS, CAMERAS = ha_text.model.FAVORITES, ha_temps.PAGE, ha_cameras.PAGE
OPEN_S, CLOSE_S = 0.38, 0.26
TILE_S, TILE_DELAY_S, TILE_STEP_S, TILE_RISE = 0.32, 0.07, 0.016, 26
NUM_SIZES = ((36, 300, 0.045, ""), (30, 300, 0.045, "is-m"), (24, 400, 0.03, "is-s"), (18, 500, 0.01, "is-xs"))      # mint a CSS-ben
STAGGER_MAX = 15              # ennyi csempe fér ki egyszerre; a többi azonnal a helyén van
FLY_SCALE = 1.25
LIFT = 0.04                   # a rendezéskor felemelt csempe ennyivel nagyobb
SHADE = (0, 0, 0, 0.45)
ARM_S = 4.0                   # ennyi ideig várja a zár és a kapu a megerősítő koppintást
SENT_S = 1.5
OTHER_SOURCE_S = 0.7          # ugyanaz a koppintás két úton is ideér (érintésolvasó, sáv vagy réteg)
REPEAT_S = 0.25
WARM_AT = (0.0, 0.15, 0.4, 0.7, 0.88, 0.95, 1.0)      # az előmelegítés állásai
WARM_STILL = ((0.3, 0), (0.7, 0), (0.95, 0), (1.0, 40), (1.0, -40), (1.0, 80))     # csukás; görgetés (dp) a sarkok fölött
WARM_LIGHT = (255, 218, 156, 0.55)                    # közben ilyen fény ég a csempéken: szín, felső fény
AFTER_WARM_S = 5
WARM_KINDS = ("light", "climate", "temperature")      # ezek részletablaka is előre kirajzolódik
LONG_PRESS_S = 0.45


def _rgba(color, alpha=1.0):
    c = Gdk.RGBA()
    c.parse(color)
    c.alpha = alpha
    return c


def _rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def _point(x, y):
    return Graphene.Point().init(x, y)


def fade(e, start, end=1.0):
    """0 a `start` előtt, 1 az `end` után."""
    return max(0.0, min(1.0, (e - start) / (end - start)))


def panel_rect(width, height, factor, side):
    """A panel végső helye a képernyőn, a gombja oldalán (`side`: start | middle | end); nagy felületméretnél a képernyőhöz
    igazodik."""
    def d(name):
        return pth_design.dp(pth_design.SIZE[name], factor)
    gap, top = d("hp_gap"), height - d("wb_height")
    w, h = min(d("hp_w"), width - 2 * gap), min(d("hp_h"), top - 2 * gap)
    return {"start": gap, "end": width - gap - w}.get(side, (width - w) // 2), top - gap - h, w, h


def grow_rect(btn, pan, e):
    """A kinövő panel látható téglalapja és függőleges eltolása: e=0 a gomb, e=1 a teljes panel."""
    bx, by, bw, bh = btn
    px, py, pw, ph = pan
    dy = (by + bh - py - ph) * (1.0 - e)
    left, right = lerp(bx, px, e), lerp(bx + bw, px + pw, e)
    top, bottom = py + dy + (ph - bh) * (1.0 - e), py + ph + dy
    return (left, top, right - left, bottom - top), dy


class Slide(Gtk.Widget):
    """Egy elem, amely elrendezés nélkül halványodhat, csúszhat és fölemelkedhet (a mozgásnál csak
    újrarajzol). `lift`: 0–1, a felemelt csempe kicsit nagyobb és árnyéka van."""

    def __init__(self, child, **kw):
        super().__init__(**kw)
        self.set_layout_manager(Gtk.BinLayout())
        self.child, self.alpha, self.at = child, 1.0, (0.0, 0.0, 0.0)
        child.set_parent(self)

    def put(self, alpha, dy=0.0, dx=0.0, lift=0.0):
        if (alpha, (dx, dy, lift)) != (self.alpha, self.at):
            self.alpha, self.at = alpha, (dx, dy, lift)
            self.queue_draw()

    def do_snapshot(self, snap):
        if self.alpha <= 0.0:
            return
        if self.alpha < 1.0:
            snap.push_opacity(self.alpha)
        dx, dy, lift = self.at
        snap.translate(_point(dx, dy))
        if lift > 0.0:
            w, h, k = self.get_width(), self.get_height(), pth_ds.zoom(1.0 + LIFT * lift)
            snap.translate(_point(w * (1.0 - k) / 2, h * (1.0 - k) / 2))
            snap.scale(k, k)
            home_light.shadow(snap, "lift", 0, 0, w, h, lift)
        self.snapshot_child(self.child, snap)
        if self.alpha < 1.0:
            snap.pop()

    def drop(self):
        self.child.unparent()


class Scene(Gtk.Widget):
    """A teljes képernyős réteg: sötétítés, panel, a gomb képe és a repülő ikon."""

    def __init__(self, owner, panel):
        super().__init__(hexpand=True, vexpand=True)
        self.owner, self.panel = owner, panel
        panel.set_parent(self)

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, _w, _h, _baseline):
        x, y, w, h = self.owner.pan
        self.panel.measure(Gtk.Orientation.HORIZONTAL, -1)
        self.panel.allocate(w, h, -1, Gsk.Transform().translate(_point(x, y)))
        det = self.owner.detail
        if det is not None:
            x, y, w, h = det.place
            det.card.measure(Gtk.Orientation.HORIZONTAL, -1)
            det.card.allocate(w, h, -1, Gsk.Transform().translate(_point(x, y)))

    def do_snapshot(self, snap):
        self.owner.draw(snap, self.get_width(), self.get_height())


class TileButton(Gtk.Button):
    """Egy csempe gombja; a felületét, a fényével együtt, maga rajzolja (a figyelmeztetőét a CSS)."""

    def __init__(self, tile, child):
        super().__init__(css_classes=["ds-hp-tile"], child=child)
        self.tile = tile

    def do_snapshot(self, snap):
        ok, b = self.compute_bounds(self)
        if ok and self.tile.look != "warn":
            self.tile.light.draw(snap, self.tile.owner.pal, b.get_x(), b.get_y(), b.get_width(), b.get_height(),
                                 pth_ds.dp(pth_design.SIZE["hp_tile_radius"]), bool(self.get_state_flags() & Gtk.StateFlags.ACTIVE))
        self.snapshot_child(self.get_child(), snap)


class TileView:
    """Egy csempe. A koppintás a gombé, a mozgás a körülötte lévő `Slide`-é. A részletablak jele a gomb
    mellett van, nem benne. `everywhere`: a Kedvencek között, ott a szoba neve is rajta van."""

    def __init__(self, owner, key, everywhere):
        self.owner, self.key, self.everywhere = owner, key, everywhere
        self.light = home_light.Light()
        self.icon = pth_ds.Icon("ha_switch", size_dp=pth_design.SIZE["hp_tile_icon"])
        self.icon.widget.set_halign(Gtk.Align.START)
        self.icon.widget.set_valign(Gtk.Align.START)
        self.value = pth_ds.label("", ("ds-hp-num",), hexpand=True)      # érzékelőnél: a nagy szám, mellette az ikon
        self.name = pth_ds.label("", ("ds-hp-name",))
        self.state = pth_ds.label("", ("ds-hp-state",))
        self.top = Gtk.Box()
        self.top.append(self.value)
        self.top.append(self.icon.widget)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.top)
        box.append(Gtk.Box(vexpand=True))
        box.append(self.name)
        box.append(self.state)
        self.btn = TileButton(self, box)
        self.btn.connect("clicked", lambda *_: owner.tap(self))
        self.btn.add_controller(owner.long_press(self))
        self.more_icon = pth_ds.Icon("ha_more", size_dp=22)
        self.more_icon.widget.set_halign(Gtk.Align.CENTER)
        self.more = Gtk.Button(css_classes=["ds-hp-more"], child=self.more_icon.widget, halign=Gtk.Align.END,
                               valign=Gtk.Align.START)
        self.more.connect("clicked", lambda *_: owner.open_detail(self.key))
        over = Gtk.Overlay(child=self.btn)
        over.add_overlay(self.more)
        self.slide = Slide(over, hexpand=True)
        self.slide.set_size_request(-1, pth_ds.dp(pth_design.SIZE["hp_tile_h"]))
        self.look = self._drawn = self._pal = self._inks = None
        self.armed = None            # a megerősítésre váró művelet
        self._note, self._note_src = None, 0

    def paint(self, d, pal, live):
        look = ha_text.tile_look(d)
        pth_ds.set_class(self.btn, "is-warn", look == "warn")
        if self.light.aim(d, pal, self.owner.still() or pal is not self._pal):      # színváltáskor sem úszik, a felirattal vált
            self.owner.light_up(self)
        drawn = (look, self.light.at)
        if drawn != self._drawn or pal is not self._pal:
            self._drawn, self._pal, self.look = drawn, pal, look
            self.btn.queue_draw()
        inks = (self.light.tone.fg, self.light.tone.dim) if look == "on" else (None, None)
        if inks != self._inks:
            self._inks = inks
            for lb, color in zip((self.name, self.state), inks, strict=True):
                pth_ds.set_ink(lb, color)
        action, sensor = ha_text.tap_action(d), ha_text.is_sensor(d)
        self.btn.set_can_target(live)
        self.more.set_can_target(live)
        self.more.set_visible(not sensor and self.owner.arrange is None)
        self.btn.set_opacity(1.0 if d["available"] else 0.5)
        if self.armed is not None and action != self.armed:       # közben máshol megváltozott
            self.clear_note()
        self.icon.set_name(ha_text.icon(d))
        self.tint(pal)
        self.value.set_visible(sensor)
        if sensor:
            value, number = ha_text.sensor_value(d)
            css = self.owner.num_class(value, number)
            for c in ("is-m", "is-s", "is-xs"):
                pth_ds.set_class(self.value, c, c == css)
            state = d["place"] if self.everywhere else ""
        else:
            parts = ha_text.tile_parts(d, ha_text.tile_state(d), self.everywhere)
            value, state = "", self._note or self.owner.fit_state(parts)
        self.state.set_visible(bool(state))
        for lb, text in ((self.value, value), (self.name, ha_text.tile_name(d, self.everywhere)), (self.state, state)):
            if lb.get_label() != text:
                lb.set_label(text)

    def tint(self, pal):
        """Az ikonok színe; felgyulladáskor és kialváskor félúton vált."""
        if self.look == "warn":
            a = b = pal["warn_fg"]
        elif self.light.on > 0.5:
            a, b = self.light.tone.fg, self.light.tone.dim
        else:
            a = b = pal["dim"]
        self.icon.set_color(a)
        self.more_icon.set_color(b)

    def tick(self, now, pal):
        """A fény következő képkockája; igaz, amíg változik."""
        moving = self.light.step(now)
        self.tint(pal)
        self.btn.queue_draw()
        return moving

    def note(self, text, seconds, armed=None):
        """Átmeneti állapotsor (megerősítés, elindítva)."""
        self.clear_note()
        self._note, self.armed = text, armed
        self._note_src = GLib.timeout_add(int(seconds * 1000), self._note_over)
        self.owner.repaint(self)

    def _note_over(self):
        self._note_src = 0
        self.clear_note()
        self.owner.repaint(self)
        return False

    def clear_note(self):
        if self._note_src:
            GLib.source_remove(self._note_src)
        self._note, self._note_src, self.armed = None, 0, None

    def drop(self):
        self.clear_note()
        self.owner.light_down(self)
        self.slide.drop()


class Page:
    """Egy szoba (vagy a Kedvencek) csempéi; a sorrend csak akkor mozdul, ha a lista is változott."""

    def __init__(self, owner, room_id):
        self.owner, self.room_id = owner, room_id
        gap = pth_ds.dp(pth_design.SIZE["hp_tile_gap"])
        self.grid = Gtk.Grid(column_homogeneous=True, column_spacing=gap, row_spacing=gap,
                             valign=Gtk.Align.START, css_classes=["ds-hp-grid"])
        for col in range(3):         # kevés csempénél is három oszlop
            self.grid.attach(Gtk.Box(hexpand=True), col, 0, 1, 1)
        self.keys, self.tiles = [], {}

    def set_keys(self, keys):
        if keys == self.keys:
            return
        for k in self.keys:
            self.grid.remove(self.tiles[k].slide)
            if k not in keys:
                self.tiles.pop(k).drop()
        for i, k in enumerate(keys):
            if k not in self.tiles:
                self.tiles[k] = TileView(self.owner, k, self.room_id == FAVORITES)
            self.grid.attach(self.tiles[k].slide, i % 3, 1 + i // 3, 1, 1)
        self.keys = list(keys)

    def views(self):
        return [self.tiles[k] for k in self.keys]


class HomePanel:
    """`app`: a launcher, `ha`: ha_client.HomeAssistant."""

    def __init__(self, app, ha):
        self.app, self.ha = app, ha
        self.win = self.scene = None
        self.is_open = False
        self.e = 0.0                 # 0: a gomb, 1: a kinyílt panel
        self._from, self._to, self._t0 = 0.0, 0.0, None
        self._tick = 0
        self._tiles_t0 = None
        self._stagger = []
        self._lights = set()         # a csempék, amelyeknek épp változik a fénye
        self._new_page = False       # most került ki egy lap: ott minden fény rögtön a helyén van
        self._texts = pth_ds.Texts(app.win)
        self._warm_jobs = deque()    # az előmelegítés hátralévő lépései, képkockánként egy
        self.detail = None           # a nyitott (vagy épp záródó) részletablak
        self.arrange = None          # a folyamatban lévő rendezés
        self._held = {}              # lap → a nyitás óta kint lévő csempék sorrendje
        self.card = self.day_card = (0, 0, 1, 1)
        self.temps = None            # a hőmérséklet-oldal, az első megnyitásáig nincs
        self.cameras = None          # a kamerák oldala, az első megnyitásáig nincs
        self._day_wanted = False
        self._scrolled_at = -10.0
        self._room_names = {}
        self._src, self._src_at = "", -10.0
        self._frames, self._told = [], False
        self._last_frame = 0
        self._markup = None
        self.btn = self.pan = (0, 0, 1, 1)
        self.bubble = True           # a gomb a saját sáv buboréka, nem a tartaléké
        self.pages, self.page, self.room = {}, None, FAVORITES
        self._scrolled = None        # a görgethető részben lévő lap
        self._rooms, self._room_btns = None, {}
        self._room_icons = {}
        self._cam_row_icon = None
        self.pal = {}
        self._layouts = {}
        self.set_theme(app.current_ds_theme())
        ha.add_listener(self._on_ha)
        self._on_ha("snapshot", ha.snapshot)

    # ------------------------------------------------------------------ a gomb a sávon
    def _layout(self, text, size_dp, weight):
        lay = self.app.win.create_pango_layout(text)
        f = Pango.FontDescription()
        f.set_family('Inter Variable, Inter, Ubuntu')
        f.set_weight(Pango.Weight(weight))
        f.set_absolute_size(pth_ds.dp(size_dp) * Pango.SCALE)
        lay.set_font_description(f)
        return lay

    def _live_text(self):
        """A gomb élő szövege a szélességére vágva, és hogy figyelmeztető-e."""
        *parts, warn = ha_text.bar_label(self.ha.snapshot)
        s = pth_design.SIZE
        room = pth_ds.dp(s["wb_ha_w"]) - pth_ds.dp(s["wb_ha_text"]) - pth_ds.dp(s["wb_ha_pad"]) - 1
        lay = self._layout("", 15, 500)

        def fits(text):
            lay.set_text(text, -1)
            return lay.get_pixel_size()[0] <= room
        return ha_text.shorten(parts, fits), warn

    def _write_button(self):
        text, warn = self._live_text()
        color = self.pal["warn_text" if warn else "wb_live"]
        self._layouts["live"] = (self._layout(text, 15, 500), color)
        self._layouts["title"] = (self._layout("Otthon", 17, 700), self.pal["fg"])
        self._layouts["shut"] = (self._layout("Bezárás", 17, 600), self.pal["on_fg" if self.bubble else "fg"])
        big, small = (pth_ds.dp(v) * 0.75 for v in (17, 15))      # képpont → pont (96 dpi)
        markup = (f'<span font_size="{big:g}pt" weight="700">Otthon</span>\n'
                  f'<span font_size="{small:g}pt" weight="500" foreground="{color}">'
                  f'{GLib.markup_escape_text(text)}</span>')
        self.app.bar.tell(live=[text, bool(warn)])
        if markup != self._markup:
            self._markup = markup
            self._publish(markup)
        if self.is_open:
            self.scene.queue_draw()

    @staticmethod
    def _publish(markup):
        try:
            pth_waybar_nav.write_ha_button(markup)
        except OSError as e:
            pth_event_log.log_event("ui", "ha_button_err", "home_panel", ok=False, err=str(e.strerror))

    def forget(self):
        """Törölték a kulcsot: a gomb és az ablak eltűnik."""
        self.close(immediate=True)
        if self.cameras is not None:
            self.cameras.deactivate()
        self.ha.remove_listener(self._on_ha)
        self.app.bar.tell(live=["", False])
        self._publish("")

    # ------------------------------------------------------------------ felépítés
    def _build(self):
        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-hp-rail"])
        rail.set_size_request(pth_ds.dp(pth_design.SIZE["hp_rail"]), -1)
        rail.append(Gtk.Box(css_classes=["ds-hp-head"]))        # ide repül az ikon és az „Otthon”
        self.room_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.room_scroll = self._scroller(self.room_box)
        self.rooms_slide = Slide(self.room_scroll, vexpand=True)
        rail.append(self.rooms_slide)
        self.off_btn = Gtk.Button(css_classes=["ds-hp-off"], label="Lámpák lekapcsolása")
        self.off_btn.connect("clicked", lambda *_: self.ha.lights_off())
        self.off_slide = Slide(self.off_btn)
        rail.append(self.off_slide)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-hp-body"], hexpand=True)
        top = Gtk.Box(css_classes=["ds-hp-top"])
        self.sum = pth_ds.label("", ("ds-hp-sum",), hexpand=True)
        top.append(self.sum)
        self.temps_sum = home_temps.Line(21, 700)
        self.temps_sum.set_visible(False)
        top.append(self.temps_sum)
        self.reset_btn = Gtk.Button(css_classes=["ds-hp-act"], label="Alaphelyzet")
        self.reset_btn.connect("clicked", lambda *_: self.reset_arrange())
        self.arr_btn = Gtk.Button(css_classes=["ds-hp-act"], label="Rendezés")
        self.arr_btn.connect("clicked", lambda *_: self.finish_arrange() if self.arrange else self.start_arrange())
        top.append(self.reset_btn)
        top.append(self.arr_btn)
        self.range_seg = home_temps.segments([(h, f"{h} óra") for h in ha_temps.RANGES], self._play_range)
        self.range_seg[0].set_visible(False)
        top.append(self.range_seg[0])
        self.x_icon = pth_ds.Icon("nav_close", size_dp=26)
        self.x_icon.widget.set_halign(Gtk.Align.CENTER)
        x = Gtk.Button(css_classes=["ds-hp-x"], child=self.x_icon.widget)
        x.connect("clicked", lambda *_: self.close())
        top.append(x)
        self.top_slide = Slide(top)
        body.append(self.top_slide)
        self.scroll = self._scroller(None)
        self.scroll.set_vexpand(True)
        self.scroll.get_vadjustment().connect("value-changed", self._on_scrolled)
        self.arr_drag = Gtk.GestureDrag(propagation_phase=Gtk.PropagationPhase.NONE)      # csak rendezéskor él
        self.arr_drag.connect("drag-begin", self._arr_begin)
        self.arr_drag.connect("drag-update", self._arr_move)
        self.arr_drag.connect("drag-end", self._arr_end)
        self.arr_drag.connect("cancel", self._arr_end)
        self.scroll.add_controller(self.arr_drag)
        body.append(self.scroll)
        self.body = body

        panel = Gtk.Box(css_classes=["ds-hp-panel"])
        panel.append(rail)
        panel.append(body)
        self.scene = Scene(self, panel)
        tap = Gtk.GestureClick()
        tap.connect("released", self._on_tap_beside)
        self.scene.add_controller(tap)

        win = self.win = Gtk.Window(application=self.app, title="Otthon", decorated=False, css_classes=["ds", "ds-hp-win"])
        if pth_ds.layer_shell_supported(LS):
            LS.init_for_window(win)
            LS.set_layer(win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(win, edge, True)
            LS.set_exclusive_zone(win, -1)
            LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
            LS.set_namespace(win, "pi5-touch-home-otthon")
        win.set_can_focus(False)
        win.set_child(self.scene)
        win.connect("map", lambda *_: self._apply_region())
        self._paint_theme()
        self.set_animations(self._animated())

    @staticmethod
    def _scroller(child):
        sc = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=child,
                                vscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        sc.set_kinetic_scrolling(True)
        return sc

    def _measure(self):
        w, h = self.app._current_monitor_size()
        if min(w, h) <= 0:
            w, h = 1280, 720
        self.btn = self.app.bar.ha_rect(w, h)
        if self.bubble == self.app.bar.fallback():      # közben a másik sáv került ki: más a gomb színe
            self.bubble = not self.bubble
            self._write_button()
        if self.bubble:
            side = "end" if self.app.current_bar_layout() == "left" else "start"
        else:
            side = "start" if self.app.current_nav_align() == "center" else "middle"
        pan = panel_rect(w, h, pth_ds.current_ui_scale(), side)
        card, day = (home_detail.card_rect(pan, *(pth_ds.dp(pth_design.SIZE[k]) for k in names))
                     for names in (("hp_det_w", "hp_det_h"), ("hp_day_w", "hp_day_h")))
        if (pan, card, day) != (self.pan, self.card, self.day_card):
            self.pan, self.card, self.day_card = pan, card, day
            self.scene.queue_allocate()
        self.size = (w, h)
        if self.cameras is not None:
            d0 = pth_ds.dp
            self.cameras.grid.set_viewport_size(max(1, pan[2] - d0(pth_design.SIZE["hp_rail"])), max(1, pan[3] - d0(62)))
        if isinstance(self.detail, home_cameras.CameraModal):
            self.detail.resize_for_screen()
        d = pth_ds.dp
        inner = pan[2] - d(pth_design.SIZE["hp_rail"]) - 2 * d(20) - 2 * d(pth_design.SIZE["hp_tile_gap"])
        self._tile_text = inner // 3 - 2 * d(16) - 1        # egy csempe felirataira jutó szélesség

    def prepare(self):
        """Előre felépíti az ablakot, és a mozgás néhány állását láthatatlanul, textúrába kirajzolja, hogy az
        első nyitás is folyamatos legyen: a betűk, ikonok és árnyalók ekkor kerülnek a videokártyára."""
        if self.win is not None:
            return False
        self._build()
        self._measure()
        self._refresh(self.ha.snapshot)
        if self._animated() and (not os.environ.get("PTH_TEST") or os.environ.get("PTH_TEST_WARM")) and not self.app.panels_blocked():
            tiles = [t for r in self.ha.snapshot["rooms"] for t in r["tiles"]]
            kinds = [next((t for t in tiles if self._data[t]["kind"] == k), None) for k in WARM_KINDS]
            self._warm_jobs = deque([lambda: None, *(lambda e=e: self._warm(e) for e in WARM_AT),
                                     *(lambda e=e, dy=dy: self._warm(e, dy) for e, dy in WARM_STILL)])
            for t in filter(None, kinds):       # a felépítés és a kirajzolás közé kell egy elrendezés
                self._warm_jobs += (lambda t=t: self._warm_detail(t), self._warm_detail)
            if self.ha.snapshot["temps"]["page"]:
                self._warm_jobs += (lambda: self._warm_temps(True), lambda: self._warm_temps(False))
            self.win.set_visible(True)
            self._start_tick()
        return False

    # ------------------------------------------------------------------ téma, mozgás
    def _animated(self):
        return bool((self.app.settings_dict().get("display") or {}).get("animations", True))

    def set_theme(self, theme):
        self.theme = "light" if theme == "light" else "dark"
        self.pal = pth_design.palette(self.theme)
        self._write_button()
        if self.win is not None:
            self._paint_theme()

    def _paint_theme(self):
        pth_ds.set_theme_class(self.win, self.theme)
        self.x_icon.set_color(self.pal["fg"])
        for page in self.pages.values():
            for t in page.views():
                self.repaint(t)
        if self.room == TEMPS:
            self._show_temps(self.ha.snapshot)
        if getattr(self, "cameras", None) is not None:
            self.cameras.set_palette(self.pal)
        for rid, (ic, _name) in getattr(self, "_room_icons", {}).items():
            ic.set_color(self.pal["on_fg"] if rid == self.room else self.pal["fg"])
        if self.detail is not None:
            self.detail.set_palette(self.pal)

    def set_animations(self, on):
        if self.win is not None:
            pth_ds.set_class(self.win, "no-anim", not on)
        if getattr(self, "cameras", None) is not None:
            self.cameras.set_animations(on)

    # ------------------------------------------------------------------ adatok
    def _on_ha(self, event, data):
        if event == "failed":
            self.app.show_toast(ha_text.FAILED.get(data["reason"], "{name}: nem sikerült").format(name=data["name"]),
                                "launch_err")
            if self.detail is not None and self.detail.key == data["key"]:
                self.detail.failed()
            return
        self._write_button()
        if self.is_open:
            self._refresh(data)
        elif self.win is None and data["status"] == "connected":
            GLib.idle_add(self.prepare, priority=GLib.PRIORITY_LOW)

    def _keys(self, snap, room):
        if room != FAVORITES:
            want = next((r["tiles"] for r in snap["rooms"] if r["id"] == room), None)
        else:
            want = snap["favorites"]
        if want is None:
            return None
        old = [k for k in self._held.get(room, ()) if k in want] if self.is_open else []   # nyitva semmi nem mozdul
        self._held[room] = keys = old + [k for k in want if k not in old]
        return keys

    def _refresh(self, snap):
        """A látható rész frissítése helyben."""
        self._live = snap["status"] == "connected"
        self._data = snap["tiles"]
        self._room_names = {r["id"]: r["name"] for r in snap["catalog"]["rooms"]}
        if self.arrange is not None:
            self._refresh_arrange(snap)
            return
        if self.detail is not None:
            self._refresh_detail(snap)
            return
        self._fill_rooms(snap)
        on_cams = self.room == CAMERAS and bool((snap.get("cameras") or {}).get("page"))
        if self.room == CAMERAS and not on_cams:
            if self.cameras is not None:
                self.cameras.deactivate()
            self._show_room(FAVORITES)
            return
        on_temps = self.room == TEMPS and bool(snap["temps"]["page"])
        self._swap("cameras" if on_cams else "temps" if on_temps else "tiles")
        if on_cams:
            self._show_cameras(snap)
            return
        if on_temps:
            self._show_temps(snap)
            return
        keys = self._keys(snap, self.room)
        if keys is None:             # a szoba közben megszűnt
            self._show_room(FAVORITES)
            return
        page = self.pages.get(self.room)
        if page is None:
            page = self.pages[self.room] = Page(self, self.room)
        page.set_keys([k for k in keys if k in self._data])
        self._new_page = page is not self.page
        if self._new_page:
            self.page = page
            if page is not self._scrolled:       # a hőmérséklet-oldalról visszatérve még a régi van benne
                self._scrolled = page
                self.scroll.set_child(page.grid)
            self.scroll.get_vadjustment().set_value(0)
        self._fill_page(snap)
        self._new_page = False

    def _fill_page(self, snap):
        page = self.page
        for t in page.views():
            self.repaint(t)
        room = next((r["name"] for r in snap["rooms"] if r["id"] == self.room), None)
        arr = self.arrange is not None
        self.sum.set_label(ha_text.ARRANGE_HINT if arr else
                           ha_text.headline(snap, room if self.room != FAVORITES else None))
        self.arr_btn.set_label("Kész" if arr else "Rendezés")
        pth_ds.set_class(self.arr_btn, "is-main", arr)
        self.arr_btn.set_visible(arr or (self._live and len(page.keys) > 1))
        self.reset_btn.set_visible(arr)
        page.grid.set_opacity(1.0 if self._live else 0.35)
        self._fill_off(snap)

    def _fill_off(self, snap):
        lit = self._live and snap["summary"]["lights_off"] > 0
        self.off_btn.set_can_target(lit)         # a helye megmarad, a szobalista nem ugrik
        self.off_btn.set_opacity(1.0 if lit else 0.0)

    # ------------------------------------------------------------------ a hőmérséklet- és a kameraoldal
    def _swap(self, mode):
        """A csempék, a hőmérő és a kamerák közül az egyik látszik, a fejléc szövegével együtt."""
        on_temps = mode == "temps"
        on_cams = mode == "cameras"
        on_tiles = mode == "tiles"
        if on_temps and self.temps is None:
            self.temps = home_temps.Thermo(self)
            self.temps.add_css_class("ds-hp-temps")
            self.body.append(self.temps)
        if on_cams and self.cameras is None:
            self.cameras = home_cameras.CameraPage(self)
            self.body.append(self.cameras.root)
        if not on_cams and self.cameras is not None and self.cameras._active:
            self.cameras.pause_page()
        for w, shown in (
            (self.scroll, on_tiles),
            (self.sum, on_tiles or on_cams),
            (self.temps_sum, on_temps),
            (self.temps, on_temps),
            (self.cameras.root if self.cameras is not None else None, on_cams),
        ):
            if w is not None:
                w.set_visible(shown)
        if on_temps or on_cams:
            self.page = None
            self.arr_btn.set_visible(False)
            self.reset_btn.set_visible(False)
        if not on_temps:
            self.range_seg[0].set_visible(False)

    def _show_cameras(self, snap):
        if self.cameras is None:
            self.cameras = home_cameras.CameraPage(self)
            self.body.append(self.cameras.root)
        self.cameras.set_palette(self.pal)
        self.cameras.set_animations(self._animated())
        if not self.cameras._active and self.is_open:
            self.cameras.activate(snap)
        else:
            self.cameras.update(snap)
        self.sum.set_label(ha_text.headline(snap, "Kamerák"))
        self._fill_off(snap)

    def open_camera_modal(self, eid, rect, handover_p=None, handover_stats=None):
        """Nagy kameraablak a rácsból kinőve, az Otthon ablak fölé."""
        if self.cameras is None or not self._can_open():
            return
        self._disarm()
        self._put_card(home_cameras.CameraModal(self, self.cameras, eid, rect,
                                                handover_p=handover_p, handover_stats=handover_stats))
        self._grow("camera")

    def sync_region(self):
        """Teljes képernyős kamera be- vagy kilépésekor az érintési terület frissítése."""
        self._apply_region()

    def _show_temps(self, snap):
        self.temps.update(snap["temps"], self._live, self.pal, self.theme)
        self.temps_head()
        self._fill_range()
        self._fill_off(snap)

    def _fill_range(self):
        """Az időtartam választója: előzmény nélkül nincs, betöltés közben és kapcsolat nélkül halvány."""
        (box, btns), ready = self.range_seg, self._live and self.temps.has_day()
        box.set_visible(self.temps.has_bar())
        box.set_can_target(ready)
        box.set_opacity(1.0 if ready else 0.35)
        for hours, b in btns.items():
            pth_ds.set_class(b, "is-on", hours == self.temps.hours)

    def _play_range(self, hours):
        self.temps.play_range(hours)
        self._fill_range()

    def temps_head(self):
        """Fejléc: a mutatott időpont és az akkori kinti hőfok."""
        t, data = self.temps, self.temps.data
        if not self._live:
            self.temps_sum.show(ha_text.headline(self.ha.snapshot), self.pal["fg"])
            return
        now, h = t.x >= ha_temps.SLOTS, data["history"]
        out = ha_text.outside(self.ha.snapshot, time.monotonic()) if now else None
        if not now and data["outside"]:
            v = h.at(data["outside"], t.x, data["items"][data["outside"]]["value"])
            out = f"{ha_text.hu(v)}°" if v is not None else None
        time_text = "Most" if now else ha_temps.when(h.time(t.x), h.end)
        self.temps_sum.show(f"{time_text}, kint {out}" if out else time_text, self.pal["fg"])


    def pin_rect(self, eid):
        """Egy szoba feliratának helye a képernyőn, vagy None."""
        r = self.temps.pin_rect(eid) if self.temps is not None else None
        ok, b = self.temps.compute_bounds(self.scene) if r is not None else (False, None)
        return (r[0] + b.get_x(), r[1] + b.get_y(), r[2], r[3]) if ok else None

    def open_day(self, eid):
        """Egy szoba napja a hőmérséklet-oldalról."""
        start = self.pin_rect(eid)
        if start is not None and self._can_open():
            self._put_card(home_day.Day(self, eid, None, start, self.day_card, self.ha.snapshot))
            self._grow("day")

    def _watch_day(self):
        """Az elmúlt nap csak addig kell, amíg látszik."""
        on = self.is_open and (self.room == TEMPS or isinstance(self.detail, home_day.Day))
        if on != self._day_wanted:
            self._day_wanted = on
            self.ha.watch_history(on)

    # ------------------------------------------------------------------ szobák és csempék
    def _refresh_detail(self, snap):
        """Nyitott részletablaknál a csempék a helyükön maradnak; a lista a záródása után igazodik."""
        if self.page is not None:
            self._fill_page(snap)
        elif self.room == TEMPS and snap["temps"]["page"]:
            self._show_temps(snap)
        elif self.room == CAMERAS and self.cameras is not None:
            self.cameras.update(snap)
        if not self.detail.refresh(snap):
            self.close_detail()
        if [r[0] for r in self._room_rows(snap)] == self._rooms:
            self._fill_rooms(snap)

    def _room_rows(self, snap):
        """A bal sáv sorai: [(kulcs, név, alcím)]."""
        rows = [(FAVORITES, "Kedvencek", ha_text.house_sub(snap["summary"]))]
        cam_page = (snap.get("cameras") or {}).get("page") or ()
        if cam_page:
            rows.append((CAMERAS, "Kamerák", ha_cameras.row_subtitle(len(cam_page))))
        if snap["temps"]["page"]:
            out = ha_text.outside(snap, time.monotonic())
            rows.append((TEMPS, "Hőmérséklet", f"Kint {out}" if out else ""))
        return rows + [(r["id"], r["name"], ha_text.room_sub(r)) for r in snap["rooms"]]

    def room_name(self, rid):
        return self._room_names.get(rid, "")

    # -------------------------------------------------- a csempék fénye és feliratai
    def still(self):
        """A fény most azonnal a helyére ugorjon: zárt ablak, most kikerült lap, vagy nincs animáció."""
        return not self.is_open or self._new_page or not self._animated()

    def light_up(self, tile):
        self._lights.add(tile)
        self._start_tick()

    def light_of(self, d):
        """Egy csempe élő fénye; ha a csempe épp nincs kint, egy vele egyező."""
        t = self.page.tiles.get(d["key"]) if self.page is not None else None
        if t is not None:
            return t.light
        light = home_light.Light()
        light.aim(d, self.pal, True)
        return light

    def light_down(self, tile):
        self._lights.discard(tile)

    def _text_fits(self, text, size, weight, tight, less=0):
        return self._texts.layout(text, size, weight, tight=tight).get_pixel_size()[0] <= self._tile_text - less

    def fit_state(self, parts):
        """A csempe alsó sora; ha nem fér ki, a szoba neve rövidül, az állapot nem."""
        return ha_text.shorten(parts, lambda t: self._text_fits(t, 15, 500, 0.0))

    def num_class(self, text, number):
        """A nagy érték mérete: a legnagyobb, amelyiken kifér; a szöveges állapot eleve kisebb."""
        icon = pth_ds.dp(pth_design.SIZE["hp_tile_icon"] + 6)
        return next((css for size, weight, tight, css in NUM_SIZES[0 if number else 2:]
                     if self._text_fits(text, size, weight, tight, icon)), NUM_SIZES[-1][3])

    def repaint(self, tile):
        d = self._data.get(tile.key)
        if d is not None:
            tile.paint(d, self.pal, self._live)

    def _row_icon_name(self, rid, snap):
        if rid == FAVORITES:
            return "star"
        if rid == CAMERAS:
            return "ha_camera"
        if rid == TEMPS:
            return "ha_temp"
        mdi = next((r.get("icon", "") for r in snap["rooms"] if r["id"] == rid), "")
        return ha_text.room_icon(mdi)

    def _fill_rooms(self, snap):
        rooms = self._room_rows(snap)
        ids = [r[0] for r in rooms]
        if ids != self._rooms:
            self._rooms = ids
            pth_ds.clear_box(self.room_box)
            self._room_btns = {}
            self._room_icons = {}
            self._cam_row_icon = None
            for rid in ids:
                name, sub = pth_ds.label("", ("ds-hp-room-name",)), pth_ds.label("", ("ds-hp-room-sub",))
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
                box.append(name)
                box.append(sub)
                iname = self._row_icon_name(rid, snap)
                ic = pth_ds.Icon(iname, size_dp=22)
                ic.widget.set_size_request(pth_ds.dp(22), pth_ds.dp(22))
                ic.widget.set_halign(Gtk.Align.CENTER)
                ic.widget.set_valign(Gtk.Align.CENTER)
                ic.set_color(self.pal["on_fg"] if rid == self.room else self.pal["fg"])
                row_content = Gtk.Box(spacing=pth_ds.dp(10), valign=Gtk.Align.CENTER, hexpand=True)
                row_content.append(ic.widget)
                row_content.append(box)
                b = Gtk.Button(css_classes=["ds-hp-room"], child=row_content)
                b.connect("clicked", lambda _b, r=rid: self._pick_room(r))
                self.room_box.append(b)
                self._room_btns[rid] = (b, name, sub)
                self._room_icons[rid] = (ic, iname)
                if rid == CAMERAS:
                    self._cam_row_icon = ic
            for rid in [r for r in self.pages if r not in ids]:
                self._drop_page(rid)
        for rid, name, sub in rooms:
            b, name_lb, sub_lb = self._room_btns[rid]
            pth_ds.set_class(b, "is-open", rid == self.room)
            for lb, text in ((name_lb, name), (sub_lb, sub)):
                if lb.get_label() != text:
                    lb.set_label(text)
            sub_lb.set_visible(bool(sub))
            ic, cur_name = self._room_icons[rid]
            want_name = self._row_icon_name(rid, snap)
            if want_name != cur_name:
                ic.set_name(want_name)
                self._room_icons[rid] = (ic, want_name)
            ic.set_color(self.pal["on_fg"] if rid == self.room else self.pal["fg"])

    def _drop_page(self, rid):
        page = self.pages.pop(rid)
        if page is self.page:
            self.page = None
        if page is self._scrolled:
            self._scrolled = None
            self.scroll.set_child(None)
        page.set_keys([])

    # ------------------------------------------------------------------ koppintások
    def _pick_room(self, rid):
        self.finish_arrange()
        if rid == self.room:
            self.scroll.get_vadjustment().set_value(0)
            return
        if rid == TEMPS and self.temps is not None:
            self.temps.enter()
        self._show_room(rid)
        self._start_tiles()

    def _show_room(self, rid):
        self._disarm()
        self.room = rid
        self._refresh(self.ha.snapshot)
        self._watch_day()

    def _disarm(self):
        if self.page is not None:
            for t in self.page.views():
                t.clear_note()

    def _on_scrolled(self, *_):
        self._scrolled_at = time.monotonic()

    def long_press(self, tile):
        """Hosszú nyomás a csempén; görgetés közben nem sül el, és elengedéskor nem kapcsol."""
        default = Gtk.Settings.get_default().get_property("gtk-long-press-time") or 500
        g = Gtk.GestureLongPress(delay_factor=max(0.5, min(2.0, LONG_PRESS_S * 1000 / default)))
        g.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def pressed(gesture, _x, _y):
            if time.monotonic() - self._scrolled_at > LONG_PRESS_S:
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)      # a gomb koppintása elmarad
                self.open_detail(tile.key)
        g.connect("pressed", pressed)
        return g

    def tap(self, tile):
        d = self._data.get(tile.key)
        idle = self._live and self.detail is None and self.arrange is None
        act = ha_text.tap_action(d) if d is not None and idle else None
        if act is None:
            return
        if act == "detail":
            self.open_detail(tile.key)
            return
        ask = ha_text.confirm_text(d)
        if ask and tile.armed is None:
            tile.note(ask, ARM_S, armed=act)
            return
        if ask:
            tile.clear_note()
        self.ha.act(tile.key, act)
        if d["on"] is None and d["kind"] in ha_text.model.PRESS_DOMAINS:
            tile.note("Elindítva", SENT_S)
        else:
            self.repaint(tile)

    def _on_tap_beside(self, _g, _n, x, y):
        def inside(r):
            return r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]
        if not self.is_open:
            return
        if isinstance(self.detail, home_cameras.CameraModal) and self.detail.fullscreen:
            return
        if inside(self.btn):
            self.toggle("layer")
        elif y >= self.size[1] - pth_ds.dp(pth_design.SIZE["wb_height"]):
            self.tap_beside("layer")
        elif not inside(self.pan if self.detail is None else self.detail.place):
            self.back()

    def tap_beside(self, source):
        """Koppintás a sáv üres részén; mint a gombnál, két úton is ideérhet."""
        if self.is_open and not self._again(source):
            self.back()

    # ------------------------------------------------------------------ részletablak
    def _can_open(self):
        return self.is_open and self._live and self.detail is None and self.arrange is None

    def open_detail(self, key):
        d = self._data.get(key)
        rect = self.tile_rect(key) if d is not None and self._can_open() else None
        if rect is None:
            return
        self._disarm()
        self._put_detail(d, rect)
        self._grow(d["kind"])

    def _grow(self, kind):
        """A már kirakott kártya kinyílik."""
        self.detail.go(1.0)
        self._watch_day()
        self._frames, self._last_frame = [], 0
        if self._animated():
            self._start_tick()
        else:
            self.detail.e = 1.0
        pth_event_log.log_event("ui", "home_detail", "home_panel", kind=kind)

    def _put_detail(self, d, rect):
        """Hőmérőnél a napja, minden másnál a részletablak."""
        snap = self.ha.snapshot
        day = d["kind"] == "temperature" and d["entity_id"] in snap["temps"]["items"]
        self._put_card(home_day.Day(self, d["entity_id"], d, rect, self.day_card, snap) if day
                       else home_detail.Detail(self, d, rect, snap))

    def _put_card(self, card):
        self.detail = card
        self.detail.card.set_parent(self.scene)
        self.scene.panel.set_can_target(False)

    def close_detail(self):
        det = self.detail
        if det is None or det.closing:
            return
        det.close()
        det.go(0.0)
        self._frames, self._last_frame = [], 0
        if self._animated():
            self._start_tick()
        else:
            self._drop_detail()

    def _drop_detail(self, refresh=True):
        """A részletablak eltűnik, és a lista felzárkózik."""
        det, self.detail = self.detail, None
        if det is None:
            return
        was_full = getattr(det, "full_layer", False)
        det.drop()
        self.scene.panel.set_can_target(True)
        if was_full:
            self._apply_region()
        self.scene.queue_draw()
        if refresh:
            self._refresh(self.ha.snapshot)
        self._watch_day()

    def back(self):
        """A Vissza és a mellé koppintás: előbb a teljes képernyő / részletablak vagy a rendezés, utána az Otthon ablak."""
        if self.detail is not None and not self.detail.closing:
            if hasattr(self.detail, "handle_back"):
                self.detail.handle_back()
            else:
                self.close_detail()
        elif self.arrange is not None:
            self.finish_arrange()
        else:
            self.close()

    def tile_rect(self, key):
        """Egy látható csempe helye a képernyőn, vagy None (a részletablak innen nő ki)."""
        t = self.page.tiles.get(key) if self.page is not None else None
        ok, r = t.btn.compute_bounds(self.scene) if t is not None else (False, None)
        return (r.get_x(), r.get_y(), r.get_width(), r.get_height()) if ok else None

    # ------------------------------------------------------------------ rendezés
    def start_arrange(self):
        """A csempék nem kapcsolnak, hanem húzhatók, a „Kész” gombig vagy az ablak zárásáig."""
        if not self.is_open or not self._live or self.detail is not None or self.page is None:
            return
        self._disarm()
        self._tiles_t0 = None
        self._place_tiles(None)
        self.arrange = home_arrange.Arrange(self.page, self.scroll)
        self._arr_mode(True)
        self._fill_page(self.ha.snapshot)

    def _arr_mode(self, on):
        self.arr_drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE if on else Gtk.PropagationPhase.NONE)
        self.scroll.set_kinetic_scrolling(not on)        # a lista saját húzása elvinné az ujjat
        for t in self.page.views():
            t.slide.set_can_target(not on)

    def finish_arrange(self, refresh=True):
        """A rendezés vége; ha a felhasználó mozdított valamit, a sorrend mentődik."""
        arr = self.arrange
        if arr is None:
            return
        self._arr_mode(False)
        self.arrange = None
        arr.settle()
        self.page.set_keys(arr.order)
        self._held[self.room] = list(arr.order)
        if arr.touched:
            self.ha.set_order(self.room, arr.order)
        (self._refresh if refresh else self._fill_page)(self.ha.snapshot)

    def reset_arrange(self):
        """Vissza az alapsorrendre; a rendezés közben is azonnal látszik."""
        if self.arrange is not None:
            self.arrange.reset_wanted = True
            self.ha.set_order(self.room, None)
            self._refresh_arrange(self.ha.snapshot)

    def _refresh_arrange(self, snap):
        """Rendezés közben csak az értékek frissülnek; a lista a végén igazodik."""
        keys = next((r["tiles"] for r in snap["rooms"] if r["id"] == self.room), None)
        if self.room == FAVORITES:
            keys = snap["favorites"]
        if keys is None:                         # a szoba közben megszűnt
            self.finish_arrange()
            return
        if self.arrange.reset_wanted and self.room not in snap["arranged"]:
            self.arrange.reset(keys)
            self._held[self.room] = list(self.arrange.order)
            self._start_tick()
        self._fill_page(snap)
        if [r[0] for r in self._room_rows(snap)] == self._rooms:
            self._fill_rooms(snap)

    def _arr_begin(self, gesture, x, y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        if self.arrange is not None:
            self._arr_from = (x, y)
            self.arrange.press(x, y)
            self._start_tick()

    def _arr_move(self, _gesture, dx, dy):
        if self.arrange is not None:
            self.arrange.move(self._arr_from[0] + dx, self._arr_from[1] + dy)
            self._start_tick()

    def _arr_end(self, *_):
        if self.arrange is not None:
            self.arrange.release()
            self._start_tick()

    # ------------------------------------------------------------------ nyitás, zárás
    def is_visible(self):
        return self.is_open

    def _again(self, source):
        """Egy koppintás két úton is ideérhet: az érintésolvasótól, és a sáv parancsaként vagy a rétegtől."""
        now = time.monotonic()
        if now - self._src_at < (REPEAT_S if source == self._src else OTHER_SOURCE_S):
            return True
        self._src, self._src_at = source, now
        return False

    def toggle(self, source):
        if self.app.asked() or self._again(source):
            return
        if self.is_open:
            self.close()
        else:
            self.open()

    def open(self):
        if self.is_open or self.app.panels_blocked():
            return
        self.app.close_for_home_panel()
        pth_osk.send_osk_ctl("panel")           # a billentyűzet becsukódik, és nem is jön vissza magától
        if self.win is None:
            self._build()
        self._end_warm()
        self._drop_detail(refresh=False)
        self._held = {}
        self._measure()
        if self.e <= 0.0:
            self.room = FAVORITES
            self.room_scroll.get_vadjustment().set_value(0)
            self.scroll.get_vadjustment().set_value(0)
        self._refresh(self.ha.snapshot)
        self.is_open = True
        self._watch_day()
        self.app.sync_nav_state(notify=False)
        self._start_tiles()
        self._animate(1.0)
        if self.win.get_visible():
            self._apply_region()
        else:
            if not pth_ds.layer_shell_supported(LS):
                self.win.set_default_size(*self.size)
            self.win.set_visible(True)
        GLib.idle_add(self._prefetch_cameras, priority=GLib.PRIORITY_LOW)
        pth_event_log.log_event("ui", "home_panel", "home_panel", open=True)

    def _prefetch_cameras(self):
        """Az Otthon ablak nyitása után háttérben, egymás után előre töltődnek a kameraképek."""
        if not self.is_open:
            return False
        snap = self.ha.snapshot
        if not (snap.get("cameras") or {}).get("page"):
            return False
        if self.cameras is None:
            self.cameras = home_cameras.CameraPage(self)
            self.cameras.root.set_visible(False)
            self.body.append(self.cameras.root)
        self.cameras.prefetch(snap)
        return False

    def close(self, immediate=False):
        if not self.is_open:
            if immediate and self.win is not None:
                self._animate(0.0, now=True)
            return
        self.finish_arrange(refresh=False)
        self.is_open = False
        self._watch_day()
        if self.temps is not None:
            self.temps.playing = False
        if self.cameras is not None:
            self.cameras.deactivate()
        self._disarm()
        if self.detail is not None:
            self.detail.close()                 # az ablakkal együtt halványul el
        self.app.sync_nav_state(notify=False)
        self._apply_region()                    # eltűnés közben az érintés már az appé
        self._animate(0.0, now=immediate)
        pth_event_log.log_event("ui", "home_panel", "home_panel", open=False)

    def _apply_region(self):
        surf = self.win.get_surface()
        if surf is None:
            return
        region = cairo.Region()
        if self.is_open:
            w, h = self.size
            if isinstance(self.detail, home_cameras.CameraModal) and self.detail.fullscreen:
                region.union(cairo.RectangleInt(0, 0, w, h))
            else:
                top = h - pth_ds.dp(pth_design.SIZE["wb_height"])
                region.union(cairo.RectangleInt(0, 0, w, top))
                if not self.bubble:                 # a saját sáv maga szól a gombjáról és az üres részéről
                    region.union(cairo.RectangleInt(*(int(v) for v in self.btn)))
                    for left, right in self.app.bar.gaps():
                        region.union(cairo.RectangleInt(int(left), top, int(right - left), h - top))
        surf.set_input_region(region)
        self.scene.queue_draw()                 # az új terület csak a következő kirajzolással él

    # ------------------------------------------------------------------ mozgás
    def _animate(self, to, now=False):
        self._from, self._to, self._t0 = self.e, to, None
        self._frames, self._last_frame = [], 0
        if now or not self._animated():
            self._tiles_t0 = None
            self._place_tiles(None)
            self._set_e(to)
            self._finish()
            return
        self._start_tick()

    def bar_moved(self):
        """A sáv gombjai máshová kerültek (például új állapotikon nyílt mellettük)."""
        if self.win is not None and (self.is_open or self.e > 0.0):
            self._measure()
            self._apply_region()

    def _start_tiles(self):
        self._place_tiles(None)
        self._stagger = self.page.views()[:STAGGER_MAX] if self.page is not None and self._animated() else []
        self._tiles_t0 = -1.0 if self._stagger else None
        self._place_tiles(0.0)
        if self._stagger:
            self._start_tick()

    def _place_tiles(self, t):
        """A csempék a beúszás `t` másodpercében; None: mind a helyén."""
        for i, tile in enumerate(self._stagger):
            e = 1.0 if t is None else ease_out_cubic_bezier((t - TILE_DELAY_S - i * TILE_STEP_S) / TILE_S)
            tile.slide.put(e, pth_ds.dp(TILE_RISE) * (1.0 - e))

    def start_tick(self):
        """A home_temps.py kéri, ha mozogni kezd."""
        if self.is_open:
            self._start_tick()

    def _start_tick(self):
        if not self._tick:
            self._last_frame = 0         # a mozgások közti szünet nem kihagyott képkocka
            self._tick = self.scene.add_tick_callback(self._on_tick)

    def _warm(self, e, shift=None):
        """A mozgás `e` állása egy eldobott textúrába; `shift`: a csempék nem beúsznak, hanem ennyivel (dp) elgörgetve
        állnak. Közben minden második csempe világít, mert lehet, hogy épp semmi nincs bekapcsolva."""
        self._stagger = tiles = self.page.views()[:STAGGER_MAX] if self.page is not None else []
        real = [(t, t.light.at) for t in tiles[::2]]
        for i, (t, _at) in enumerate(real):
            t.light.at = (0.5 if i == 1 else 1.0, *WARM_LIGHT)
            t.btn.queue_draw()
        self._set_e(e)
        if shift is None:
            self._place_tiles(e * (TILE_DELAY_S + TILE_S + len(tiles) * TILE_STEP_S))
        else:
            for t in tiles:
                t.slide.put(1.0, pth_ds.dp(shift))
        self._render_away(e)
        for t, t.light.at in real:
            t.btn.queue_draw()
        self._place_tiles(None)
        self._set_e(0.0)

    def _render_away(self, e):
        snap = Gtk.Snapshot()
        self._draw(snap, *self.size, e)
        home_light.warm(snap, self.pal, *self.size)
        for i, (size, weight, tight, _css) in enumerate(NUM_SIZES):      # a nagy számok betűi
            self._texts.put(snap, self._texts.layout("−0123456789,°% Zárva", size, weight, tight=tight),
                            0, i * pth_ds.dp(48), _rgba(self.pal["fg"]))

        node = snap.to_node()
        if node is not None:
            self.win.get_renderer().render_texture(node, _rect(0, 0, *self.size))

    def _warm_detail(self, key=None):
        """Egy részletablak előmelegítése: a `key` csempéé felépül, a következő hívás kirajzolja és eldobja."""
        if key is not None:
            if key in self._data:
                self._put_detail(self._data[key], (*self.pan[:2], 100, 100))
                if isinstance(self.detail, home_day.Day):
                    self.detail.warm()
            return
        if self.detail is not None:
            self._set_e(1.0)
            if self.detail.glow is not None:                 # mintha égő csempéből nőne ki
                self.detail.glow = home_light.Light()
                self.detail.glow.at = (1.0, *WARM_LIGHT)
            for e in (0.05, 0.4, 0.8, 1.0):
                self.detail.e = e
                self._render_away(1.0)
            self._set_e(0.0)
            self._drop_detail(refresh=False)

    def _after_warm(self):
        """Az eldobott képeket a rajzoló csak pár másodperc múlva, a következő rajznál takarítja el; az ne az első
        nyitás legyen, mert 30 ms-ot késne tőle."""
        if not self.is_open and self.win.get_realized():
            snap = Gtk.Snapshot()
            snap.append_color(_rgba(self.pal["bar"]), _rect(0, 0, 1, 1))
            self.win.get_renderer().render_texture(snap.to_node(), _rect(0, 0, 1, 1))
        return False

    def _warm_temps(self, show):
        """A hőmérséklet-oldal előmelegítése: előbb megjelenik, a következő hívás kirajzolja, és visszavált."""
        self.room = TEMPS if show else self.room
        if not show and self.temps is not None:
            self.temps.step(0.0, False)
            self._set_e(1.0)
            self._render_away(1.0)
            self._set_e(0.0)
            self.room = FAVORITES
        self._refresh(self.ha.snapshot)

    def _end_warm(self):
        if self._warm_jobs:
            self._warm_jobs.clear()
            self._drop_detail(refresh=False)
            self.win.set_visible(False)

    def _on_tick(self, _w, clock):
        now = clock.get_frame_time() / 1e6
        if self._warm_jobs:
            self._warm_jobs.popleft()()
            if self._warm_jobs:
                return True
            GLib.idle_add(lambda: (self.is_open or self.win.set_visible(False), False)[1])
            GLib.timeout_add_seconds(AFTER_WARM_S, self._after_warm)
            self._tick = 0
            return False
        if self._last_frame:
            self._frames.append((now - self._last_frame) * 1000.0)
        self._last_frame = now
        busy = False
        if self._tiles_t0 is not None:
            if self._tiles_t0 < 0:
                self._tiles_t0 = now
            t = now - self._tiles_t0
            self._place_tiles(t)
            if t >= TILE_DELAY_S + TILE_S + len(self._stagger) * TILE_STEP_S:
                self._tiles_t0 = None
            else:
                busy = True
        if self.e != self._to:
            if self._t0 is None:
                self._t0 = now
            opening = self._to > 0.5
            p = (now - self._t0) / (OPEN_S if opening else CLOSE_S)
            ease = ease_out_cubic_bezier(p) if opening else ease_out_cubic_bezier(p, 0.4, 0.0, 0.2, 1.0)
            self._set_e(self._to if p >= 1.0 else lerp(self._from, self._to, ease))
            busy = busy or p < 1.0
        if self.detail is not None and self.detail.step(now):
            busy = True
        if self.arrange is not None and self.arrange.step(now, self._animated()):
            busy = True
        self._told = self._told or busy
        self._lights = {t for t in self._lights if t.tick(now, self.pal)}
        busy = busy or bool(self._lights)
        if self.room == TEMPS and self.temps is not None and self.temps.step(now, self._animated()):
            busy = True
        if self.detail is not None:
            self.scene.queue_draw()
        if busy:
            return True
        self._tick = 0
        self._report()
        # A kész kép után, különben az utolsó képkocka elmaradna
        GLib.idle_add(lambda: (self._finish(), False)[1])
        return False

    def _report(self):
        f, told, self._told = self._frames, self._told, False
        if len(f) > 5 and told:                  # egy csempe fényének változása nem külön esemény
            pth_event_log.log_event("ui", "home_panel_frames", "home_panel", open=self.is_open, n=len(f),
                                    max_ms=round(max(f), 1), avg_ms=round(sum(f) / len(f), 1),
                                    detail=self.detail is not None, arrange=self.arrange is not None,
                                    temps=self.room == TEMPS)
        self._frames = []

    def _set_e(self, e):
        self.e = e
        self.rooms_slide.put(fade(e, 0.82))
        self.off_slide.put(fade(e, 0.6))
        self.top_slide.put(fade(e, 0.3))
        self.scene.queue_draw()

    def _finish(self):
        if self.detail is not None and self.detail.closing and (self.detail.e <= 0.0 or not self.is_open):
            self._drop_detail(refresh=self.is_open)
        if not self.is_open and self.e <= 0.0 and not self._warm_jobs:
            self.win.set_visible(False)

    # ------------------------------------------------------------------ rajzolás
    def _text(self, snap, name, x, y, alpha=1.0):
        lay, color = self._layouts[name]
        if alpha <= 0.0:
            return
        snap.save()
        snap.translate(_point(x, y))
        snap.append_layout(lay, _rgba(color, alpha))
        snap.restore()

    def _icon(self, snap, name, color, x, y, size, px=None):
        tex = pth_ds.icon_texture(name, color, px or int(size))
        if tex is not None:
            snap.append_texture(tex, _rect(x, y, size, size))

    def draw(self, snap, w, h):
        if not self._warm_jobs:
            self._draw(snap, w, h, self.e)

    def _draw(self, snap, w, h, e):
        dp, s, pal = pth_ds.dp, pth_design.SIZE, self.pal
        bar_top = h - dp(s["wb_height"])
        bx, by, bw, bh = self.btn
        px, py = self.pan[:2]
        shade = Gdk.RGBA()
        shade.red, shade.green, shade.blue, shade.alpha = (*(v / 255 for v in SHADE[:3]), SHADE[3] * e)
        snap.append_color(shade, _rect(0, 0, w, bar_top))
        # a gomb helye: a sáv színe, hogy a sáv saját gombja ne látsszon alóla; rajta ugyanaz a gomb, nyitva kiemelve
        snap.append_color(_rgba(pal["bar"]), _rect(bx, by, bw, bh))
        face, lit = pal["bubble" if self.bubble else "bar"], fade(e, 0.2, 0.7) if self.bubble else 0.0
        for color, alpha in ((face, 1.0), (pal["on"], lit)):
            if self.bubble and alpha > 0.0:
                snap.push_rounded_clip(home_light.rounded(bx, by, bw, bh, bh / 2))
                snap.append_color(_rgba(color, alpha), _rect(bx, by, bw, bh))
                snap.pop()

        (x, y, rw, rh), dy = grow_rect(self.btn, self.pan, e)
        radius = lerp(bh / 2 if self.bubble else dp(12), dp(s["hp_radius"]), e)
        if e > 0.0:
            home_light.shadow(snap, "window", x, y, rw, rh, e)
            snap.push_rounded_clip(home_light.rounded(x, y, rw, rh, radius))
            snap.save()
            snap.translate(_point(0, dy))
            self.scene.snapshot_child(self.scene.panel, snap)
            snap.restore()
            cover = 1.0 - fade(e, 0.0, 0.25)      # a sáv színéből úszik át a panelébe
            if cover > 0.0:
                snap.append_color(_rgba(face, cover), _rect(x, y, rw, rh))
            snap.pop()

        # a gomb felirata: „Otthon” és az élő szöveg, nyitva „Bezárás”
        title_h, live_h = (self._layouts[k][0].get_pixel_size()[1] for k in ("title", "live"))
        ty = by + (bh - title_h - live_h) / 2.0
        self._text(snap, "live", bx + dp(s["wb_ha_text"]), ty + title_h, 1.0 - fade(e, 0.0, 0.3))
        shut = fade(e, 0.5)
        if shut > 0.0:
            snap.push_opacity(shut)
            size = dp(28)
            self._icon(snap, "ha_down", pal["on_fg" if self.bubble else "fg"], bx + dp(14), by + (bh - size) / 2.0, size)
            lay = self._layouts["shut"][0]
            self._text(snap, "shut", bx + dp(s["wb_ha_text"]), by + (bh - lay.get_pixel_size()[1]) / 2.0)
            snap.pop()

        # az ikon és az „Otthon” a panel bal felső sarkába repül
        size = dp(s["wb_ha_icon"])
        ix, iy = bx + dp(s["wb_ha_pad"]), by + (bh - size) / 2.0
        k = pth_ds.zoom(lerp(1.0, FLY_SCALE, e))
        snap.save()
        snap.translate(_point(lerp(ix, px + dp(18), e), lerp(iy, py + dp(14), e)))
        snap.scale(k, k)
        self._icon(snap, "nav_ha", pal["fg"], 0, 0, size, px=int(size * FLY_SCALE + 0.5) if e > 0.0 else size)
        self._text(snap, "title", bx + dp(s["wb_ha_text"]) - ix, lerp(ty - iy, (size - title_h) / 2.0, e))
        snap.restore()

        if self.detail is not None:
            self.detail.draw(snap, self.scene, w, bar_top, 1.0 if self.is_open or self._warm_jobs else fade(e, 0.5))
