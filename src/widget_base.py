#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap widgetjeinek alapja: a `Widget` osztály, a közös kártya és a szövegek.

Új widget: egy `widget_<azonosító>.py` fájl egy `Widget` leszármazottal, és egy sor a `widget_list.py`-ban.
A kártya, a perem, az árnyék, a betűk és a margók az itteniek, a modul csak a tartalmát és a jelenetét adja.
Leírás és minta: docs/DESIGN.md.
"""
import math
import sys

import cairo
import gi
from PIL import Image, ImageDraw, ImageFilter

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango, PangoCairo  # noqa: E402

import ds as pth_ds  # noqa: E402
from widget_scene import RADIUS, VALUES, Job, Shade  # noqa: E402

PAD_X, PAD_Y = 22, 18               # a szöveg margója, dp
LIGHT_UP_S = 0.9                    # az első képen ennyi idő alatt erősödik fel a fény
FAILED_TEXT = "Ez a widget most nem működik"
CONTROL, CONTROL_OUT = 44, 12       # rendezéskor az X és a méretező fogantyú, és mennyire lógnak ki, dp


def rgba(red, green, blue, alpha=1.0):
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = red, green, blue, alpha
    return c


def rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def rounded(x, y, w, h, radius):
    r = Gsk.RoundedRect()
    r.init_from_rect(rect(x, y, w, h), min(radius, w / 2, h / 2))
    return r


def moved(x, y, scale=1.0):
    t = Gsk.Transform().translate(Graphene.Point().init(x, y))
    return t if scale == 1.0 else t.scale(scale, scale)


WHITE = rgba(1, 1, 1)
FRAME = rgba(1, 1, 1, 0.5)          # a kártya kerete rendezéskor


# ------------------------------------------------------------------ szöveg
class Text:
    """Egy sor szöveg a widgetek közös betűjével. A méret képpont, a betűköz a méret arányában értendő."""

    def __init__(self, widget, text, size, weight=500, spacing=0.0, digits=False):
        self.size = size
        self.layout = lay = widget.create_pango_layout(text)
        font = Pango.FontDescription()
        font.set_family("Inter Variable, Inter, Ubuntu")
        font.set_weight(weight)
        font.set_absolute_size(size * Pango.SCALE)
        lay.set_font_description(font)
        attrs = Pango.AttrList()
        if digits:                                      # egyforma széles számjegyek
            attrs.insert(Pango.attr_font_features_new("tnum"))
        if spacing:
            attrs.insert(Pango.attr_letter_spacing_new(int(spacing * size * Pango.SCALE)))
        lay.set_attributes(attrs)
        ink, logical = lay.get_pixel_extents()
        self.ink = (ink.x, ink.y, ink.width, ink.height)
        self.width, self.height = logical.width, logical.height

    def draw(self, snap, x, y):
        """A sor bal fölső sarka (x, y)."""
        snap.save()
        snap.translate(Graphene.Point().init(x, y))
        snap.append_layout(self.layout, WHITE)
        snap.restore()

    def shade(self, x, y, size, radius, strength):
        """Az (x, y)-ba rajzolt sor árnyéka egy `size` (szélesség, magasság) méretű kártya képéhez."""
        w, h = max(1, round(size[0] / 2)), max(1, round(size[1] / 2))
        surf = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
        cr = cairo.Context(surf)
        cr.scale(0.5, 0.5)
        cr.move_to(x, y + radius / 12)
        PangoCairo.show_layout(cr, self.layout)
        surf.flush()
        return Shade(bytes(surf.get_data()), w, h, surf.get_stride(), radius, strength)


def card_shadow(w, h, k):
    """A kártya lágy árnyéka nyolcad felbontásban (úgyis elmosott), és a helye a kártyához képest."""
    small, edge, inset = 8, 40 * k, 8 * k
    tw, th = math.ceil((w + 2 * edge) / small), math.ceil((h + 2 * edge) / small)
    big = Image.new("L", (tw * 2, th * 2))
    left, up = edge + inset, edge + inset + 14 * k
    ImageDraw.Draw(big).rounded_rectangle([v * 2 / small for v in (left, up, edge + w - inset, edge + h - inset + 14 * k)],
                                          (RADIUS - 8) * k * 2 / small, fill=168)
    alpha = big.filter(ImageFilter.GaussianBlur(17 * k * 2 / small)).resize((tw, th), Image.Resampling.BOX)
    data = Image.merge("RGBA", (*[Image.new("L", (tw, th))] * 3, alpha)).tobytes()
    texture = Gdk.MemoryTexture.new(tw, th, Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED, GLib.Bytes.new(data), tw * 4)
    return texture, (-edge, -edge, tw * small, th * small)


def largest(widget, text, width, height, **font):
    """A legnagyobb betűméret, amelynél a szöveg látható része belefér a megadott helybe."""
    probe = Text(widget, text, 200.0, **font)
    return max(1.0, 200.0 * min(width / max(1, probe.ink[2]), height / max(1, probe.ink[3])))


# ------------------------------------------------------------------ egy widget
class Widget:
    """Ebből származik minden widget. `card`: a kártyája, ezen át éri el a közös részeket:

    `card.k` (egy dp képpontban), `card.now()`, `card.place()` (szélesség, hosszúság), `card.picture(…)`,
    `card.keep(beállítások)`. Kivételt bármelyik metódus dobhat: a kártya helyén felirat jelenik meg.
    """
    kind = name = ""
    least = usual = (1, 1)              # legkisebb és alap méret: (oszlop, sor)
    scene = None                        # widget_scene.Scene

    def __init__(self, card, settings):
        self.card, self.settings = card, settings

    def build(self):
        """A kép fölé kerülő tartalom (Gtk.Widget) vagy None."""

    def resize(self, cols, rows, width, height):
        """Új méret: kockában és képpontban. Utána mindig jön egy `refresh`."""

    def refresh(self, now):
        """Percváltáskor, átméretezéskor és megjelenéskor, de csak ha a widget látszik."""

    def shown(self):
        """A widget láthatóvá vált (közvetlenül utána `refresh` jön, ha közben telt az idő)."""

    def hidden(self):
        """Nem látszik: innentől ne rajzoljon, és ne kérdezzen le semmit."""

    def stop(self):
        """Lekerült a Kezdőlapról, vagy a program leáll."""


class Canvas(Gtk.Widget):
    """Saját rajzú tartalom: a `draw(snapshot, szélesség, magasság)` mindig a pillanatnyi méretet kapja, ezért
    átméretezés közben is éles. Árnyékot ne itt rajzolj (lapozáskor lassú lenne), hanem a `card.picture`-rel."""

    def __init__(self, card, draw):
        super().__init__(can_target=False)
        self._card, self._draw = card, draw

    def do_snapshot(self, snap):
        try:
            self._draw(snap, self.get_width(), self.get_height())
        except Exception as e:  # noqa: BLE001  # egy widget hibája nem viheti magával a Kezdőlapot
            GLib.idle_add(self._card.fail, e)


# ------------------------------------------------------------------ kártya
class Card(Gtk.Widget):
    """Egy feltett widget kerete: kép, tartalom, rendezéskor az X és a fogantyú. `board`: widget_board.Board."""

    def __init__(self, board, item, cls, preview=False):
        super().__init__()
        self.board, self.item, self.cls = board, item, cls
        self.key = (item.id, preview)
        self.rect = self.goal = None            # a pillanatnyi és a végső hely (x, y, szélesség, magasság)
        self.spot = None                        # a pillanatnyi hely transzformációként (Board.do_size_allocate)
        self.size = None                        # a kért méret: (oszlop, sor, szélesség, magasság)
        self.active = self.failed = False
        self.version = -1                       # a tábla melyik állapotából való a kép (Board.version)
        self._content = self._drop_btn = self._handle = None
        self._tex = self._dark = None           # a kép, és az induló, fény nélküli változata
        self._fade = self._fade_t0 = 0
        self._light_up = not preview and board.animated()
        self._then = None                       # a képpel együtt kitett szövegváltás
        self.widget = None
        if cls is None:
            self.fail("a modul nem töltődött be")
        else:
            self._call(self._create)

    def _create(self):
        self.widget = self.cls(self, dict(self.item.settings))
        self._set_content(self.widget.build())

    def _set_content(self, child):
        if self._content is not None:
            self._content.unparent()
        self._content = child
        if child is not None:
            child.set_parent(self)

    # -------------------------------------------------------------- amit a widget használ
    @property
    def k(self):
        return self.board.k

    def now(self):
        return self.board.now()

    def place(self):
        return self.board.place()

    def keep(self, settings):
        """A widget saját beállításainak mentése."""
        self.board.keep_settings(self.item.id, settings)

    def picture(self, values, then=None, shades=()):
        """Új képet kér a jelenetből. `then`: a képpel egyszerre fut le (például az új idő kiírása);
        `shades`: a szövegek árnyéka (`Text.shade`), a képbe kerül."""
        _cols, _rows, w, h = self.size
        values = tuple(float(v) for v in values) + (0.0,) * (VALUES - len(values))
        self._then = then
        studio = self.board.studio()
        if self._tex is None and self._light_up:
            studio.request((*self.key, "dark"), Job(self.widget.scene, w, h, self.k, values, 0.0, tuple(shades)), self._dark_ready)
        studio.request(self.key, Job(self.widget.scene, w, h, self.k, values, 1.0, tuple(shades)), self._ready)

    # -------------------------------------------------------------- élet
    def _call(self, fn, *args):
        """A widget kódja csak innen fut: a hibája a kártyáját érinti, mást nem."""
        if self.failed:
            return
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001  # bármilyen hiba lehet egy widgetben
            self.fail(e)

    def fail(self, error):
        if self.failed:
            return False
        self.failed = True
        self.board.widget_failed(self.item.kind, error)
        self._cancel()
        widget, self.widget = self.widget, None
        if widget is not None:
            try:
                widget.stop()
            except Exception as e:  # noqa: BLE001  # már úgyis hibás
                print(f"widget leállítása ({self.item.kind}): {e}", file=sys.stderr, flush=True)
        self._tex = self._dark = self._then = None
        self._set_content(pth_ds.label(FAILED_TEXT, ("ds-wg-failed",), xalign=0.5, wrap=True,
                                       justify=Gtk.Justification.CENTER, can_target=False))
        self.queue_resize()
        return False

    def set_size(self, size):
        """A végső méret; a kép ehhez készül, közben a régi nyúlik."""
        if size == self.size:
            return
        self.size = size
        if not self.failed:
            self._call(self.widget.resize, *size)
        if self.active:
            self.refresh()

    def set_active(self, on):
        """Látszik-e. Megjelenéskor csak akkor készül új kép, ha közben elavult."""
        if on == self.active:
            return
        self.active = on
        if not self.failed:
            self._call(self.widget.shown if on else self.widget.hidden)

    def refresh(self):
        if self.size is not None:
            self.version = self.board.version
            if not self.failed:
                self._call(self.widget.refresh, self.now())

    def settle(self):
        """A kép még készül, de a szövege már nem lehet régi."""
        then, self._then = self._then, None
        if then is not None:
            self._call(then)

    def _cancel(self):
        studio = self.board.studio(make=False)
        if studio is not None:
            studio.cancel(self.key)
            studio.cancel((*self.key, "dark"))

    def drop(self):
        """Végleg lekerül."""
        self.set_active(False)
        self._cancel()
        if not self.failed:
            self._call(self.widget.stop)
        self._stop_fade()
        for child in (self._content, self._drop_btn, self._handle):
            if child is not None:
                child.unparent()
        self._content = self._drop_btn = self._handle = None
        self.unparent()

    # -------------------------------------------------------------- kép
    def _dark_ready(self, texture):
        self._dark = texture

    def _ready(self, texture):
        if self.failed:
            return
        if texture is None:
            self.fail("a jelenet nem rajzolható ki")
            return
        first, self._tex = self._tex is None, texture
        self.settle()
        if first and self._light_up and self._dark is not None:
            self._fade_t0 = None
            self._fade = self.add_tick_callback(self._on_fade)
        self.queue_draw()

    def _on_fade(self, _widget, clock):
        now = clock.get_frame_time() / 1e6
        self._fade_t0 = self._fade_t0 or now
        self.queue_draw()
        if now - self._fade_t0 < LIGHT_UP_S:
            return True
        self._fade, self._dark, self._light_up = 0, None, False
        return False

    def _stop_fade(self):
        if self._fade:
            self.remove_tick_callback(self._fade)
            self._fade = 0

    def _light(self):
        """Mennyire erősödött már fel a fény (0–1)."""
        clock = self.get_frame_clock()
        if not self._fade or self._fade_t0 is None or clock is None:
            return 0.0 if self._fade else 1.0
        t = max(0.0, min(1.0, (clock.get_frame_time() / 1e6 - self._fade_t0) / LIGHT_UP_S))
        return 1.0 - (1.0 - t) ** 3

    # -------------------------------------------------------------- rendezés
    def set_arranging(self, on):
        if on and self._handle is None:
            icon = pth_ds.Icon("nav_close", size_dp=22)
            icon.set_color("#0d131a")
            icon.widget.set_halign(Gtk.Align.CENTER)
            self._drop_btn = Gtk.Button(css_classes=["ds-wg-control"], child=icon.widget)
            self._drop_btn.connect("clicked", lambda *_: self.board.take_off(self.item.id))
            size = pth_ds.Icon("widget_resize", size_dp=22)
            size.set_color("#0d131a")
            self._handle = Gtk.CenterBox(css_classes=["ds-wg-control"], can_target=False, center_widget=size.widget)
            for child in (self._drop_btn, self._handle):
                child.set_parent(self)
        if self._handle is not None:
            for child in (self._drop_btn, self._handle):
                child.set_visible(on)
        if self._content is not None and not isinstance(self._content, Canvas):
            self._content.set_can_target(not on)

    def control_at(self, x, y):
        """Rendezéskor mi van a kártya (x, y) pontján: "drop", "size", "card" vagy None."""
        w, h, side, out = self.get_width(), self.get_height(), CONTROL * self.k, CONTROL_OUT * self.k
        if 0 <= x + out < side and 0 <= y + out < side:
            return "drop"
        if 0 <= w + out - x < side and 0 <= h + out - y < side:
            return "size"
        return "card" if 0 <= x < w and 0 <= y < h else None

    # -------------------------------------------------------------- GTK
    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, w, h, _baseline):
        if self._content is not None:
            self._content.measure(Gtk.Orientation.HORIZONTAL, -1)
            self._content.allocate(w, h, -1, None)
        side, out = math.ceil(CONTROL * self.k), round(CONTROL_OUT * self.k)
        for child, x, y in ((self._drop_btn, -out, -out), (self._handle, w + out - side, h + out - side)):
            if child is not None and child.get_visible():
                child.measure(Gtk.Orientation.HORIZONTAL, -1)
                child.allocate(side, side, -1, moved(x, y))

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if self.size is None:
            return
        whole, light = rect(0, 0, w, h), self._light()
        snap.push_rounded_clip(rounded(0, 0, w, h, RADIUS * self.k))
        if self._tex is None:
            snap.append_color(rgba(0.043, 0.055, 0.075), whole)
        elif light < 1.0 and self._dark is not None:
            snap.push_cross_fade(light)
            snap.append_texture(self._dark, whole)
            snap.pop()
            snap.append_texture(self._tex, whole)
            snap.pop()
        else:
            snap.append_texture(self._tex, whole)
        snap.pop()
        if self._content is not None:
            self.snapshot_child(self._content, snap)
        if self._drop_btn is not None and self._drop_btn.get_visible():
            snap.append_border(rounded(0, 0, w, h, RADIUS * self.k), [2 * self.k] * 4, [FRAME] * 4)
            for child in (self._drop_btn, self._handle):
                self.snapshot_child(child, snap)

    def snapshot_shadow(self, snap):
        """Az árnyék külön rajzolódik, hogy sose essen egy szomszéd kártyára."""
        if self.size is not None and self.get_child_visible():
            texture, place = self.board.shadow(*self.size[2:])
            sx, sy = self.get_width() / self.size[2], self.get_height() / self.size[3]      # átméretezéskor nyúlik
            snap.append_texture(texture, rect(place[0] * sx, place[1] * sy, place[2] * sx, place[3] * sy))
