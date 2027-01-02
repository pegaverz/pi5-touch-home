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

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
from widget_motion import Motion  # noqa: E402
from widget_pose import alike, fill  # noqa: E402
from widget_scene import MOVING, RADIUS, SEEN, VALUES, Job, Shade  # noqa: E402

PAD_X, PAD_Y = 22, 18               # a szöveg margója, dp
LIGHT_UP_S = 0.9                    # az első képen ennyi idő alatt erősödik fel a fény
LATE_S = 0.5                        # a már látszó, elavult képre ennyi idő alatt úszik rá a késve elkészült új
COARSE, SHARPEN_S = 0.4, 0.15       # a sietve kért kép kisebb felbontása, és mennyi idő alatt úszik rá a teljes
AWAY = -1                           # a kártya sem nem látszik, sem nem szomszédos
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


def faded(snap, old, new, place, share):
    """Két kép közt félúton; `share`: ennyi látszik az újból."""
    snap.push_cross_fade(share)
    snap.append_texture(old, place)
    snap.pop()
    snap.append_texture(new, place)
    snap.pop()


def moved(x, y, scale=1.0):
    t = Gsk.Transform().translate(Graphene.Point().init(x, y))
    return t if scale == 1.0 else t.scale(scale, scale)


WHITE = rgba(1, 1, 1)
FRAME = rgba(1, 1, 1, 0.5)          # a kártya kerete rendezéskor


# ------------------------------------------------------------------ szöveg
class Text:
    """Egy sor szöveg a widgetek közös betűjével. A méret képpont, a betűköz a méret arányában értendő."""

    def __init__(self, widget, text, size, weight=500, spacing=0.0, digits=False, alpha=1.0, room=None):
        """`alpha`: átlátszóság; `room`: legfeljebb ilyen széles, ami nem fér ki, annak a vége „…”."""
        self.size, self.color = size, WHITE if alpha >= 1.0 else rgba(1, 1, 1, alpha)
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
        if room is not None and lay.get_pixel_size()[0] > room:
            lay.set_width(int(room * Pango.SCALE))
            lay.set_ellipsize(Pango.EllipsizeMode.END)
        ink, logical = lay.get_pixel_extents()
        self.ink = (ink.x, ink.y, ink.width, ink.height)
        self.width, self.height = logical.width, logical.height
        self.baseline = lay.get_baseline() / Pango.SCALE           # az alapvonal a sor tetejétől

    def draw(self, snap, x, y):
        """A sor bal fölső sarka (x, y)."""
        snap.save()
        snap.translate(Graphene.Point().init(x, y))
        snap.append_layout(self.layout, self.color)
        snap.restore()


def text_shade(lines, size, radius, strength):
    """A sorok ([(Text, x, y)]) közös árnyéka egy `size` (szélesség, magasság) méretű képhez."""
    w, h = max(1, round(size[0] / 2)), max(1, round(size[1] / 2))
    surf = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    cr = cairo.Context(surf)
    cr.scale(0.5, 0.5)
    for text, x, y in lines:
        cr.move_to(x, y + radius / 12)
        PangoCairo.show_layout(cr, text.layout)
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


# ------------------------------------------------------------------ egy widget
class Widget:
    """Ebből származik minden widget. `card`: a kártyája, ezen át éri el a közös részeket:

    `card.k` (egy dp képpontban), `card.now()`, `card.place()` (szélesség, hosszúság), `card.picture(…)`,
    `card.data` (amit a `home()` adott), `card.moving()`, `card.keep(beállítások)`, `card.open()`. Kivételt bármelyik metódus dobhat:
    a kártya helyén felirat jelenik meg.
    """
    kind = name = ""
    least = usual = (1, 1)              # legkisebb és alap méret: (oszlop, sor)
    scene = None                        # widget_scene.Scene
    extras = ()                         # a további jelenetei (rétegek): az árnyalójuk induláskor, nyugalomban lefordul

    def __init__(self, card, settings):
        self.card, self.settings = card, settings

    def build(self):
        """A kép fölé kerülő tartalom (Gtk.Widget) vagy None."""

    def resize(self, cols, rows, width, height):
        """Új méret: kockában és képpontban. Utána mindig jön egy `refresh`."""

    def refresh(self, now):
        """Percváltáskor, átméretezéskor és megjelenéskor, de csak ha a widget látszik."""

    def home(self, snap):
        """Ami a Home Assistant pillanatképéből (ha_client.py) ennek a widgetnek kell; az eredmény a `card.data`.
        Csak amíg látszik, minden változásnál lefut; `refresh` akkor jön, ha az eredménye más lett. Kapcsolat
        nélkül nem fut, a `card.data` akkor None."""

    def entities(self):
        """Azok az entitások, amelyeknek a nyers állapota kell a pillanatkép `entities` részébe (egy érték, bármilyen
        fajta). A csempék, a hőmérők és az időjárás enélkül is benne vannak."""
        return ()

    def opens(self):
        """Van-e most mit megnyitni: a részletablak képe addig a memóriában készen áll."""
        return False

    def detail(self):
        """A részletablak tartalma, ha `opens()`: a `view`, ahogy a widget_window.py kéri. Egyszer jön létre."""

    def tap(self):
        """Koppintás a widgetre (rendezés közben nincs). Alapból a részletablakot nyitja, ha van."""
        self.card.open()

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
        self.paint(snap, self.get_width(), self.get_height())

    def paint(self, snap, w, h):
        try:
            self._draw(snap, w, h)
        except Exception as e:  # noqa: BLE001  # egy widget hibája nem viheti magával a Kezdőlapot
            GLib.idle_add(self._card.fail, e)


# ------------------------------------------------------------------ egy jelenet képe
def texture_bytes(texture):
    return texture.get_width() * texture.get_height() * 4 if texture is not None else 0


class Picture:
    """Egy jelenet képe: a kérése, az átúszása és a fölötte mozgó rétegek. `owner.redraw()`: új képkocka kell;
    `pace()`: milyen gyorsan mozoghat most (0: áll); `again()`: új képet kell kérni, mert egy réteg nem rajzolható;
    `failed()`: a jelenet sem az. A képkockák a tábla órájáról (`board.frames`) jönnek."""

    def __init__(self, owner, key, board, pace, again, failed):
        self.owner, self.key, self.board = owner, key, board
        self.again, self.failed = again, failed
        self.texture = None                     # a mostani kép
        self.focus = (0.5, 0.5)                 # a mostani kép fő pontja (Scene.focus)
        self.waiting = False                    # úton van egy új kép
        self._old = None                        # amiből épp átúszik: az előző, vagy az induló, fény nélküli
        self._fade_t0, self._fade_s, self._blend = None, 0.0, 0.0
        self._hold, self._fade_layers = set(), None     # az új alapképre váró, illetve azzal együtt átúszó rétegek
        self._stuck = False                     # hibás a rétege: marad az álló kép
        self._then = None                       # a képpel együtt kitett szövegváltás
        self.motion = Motion(owner, (*key, "motion"), board.studio, pace, self._stick, board.frames)

    def moving(self):
        """Lehet-e a kép fölött mozgó réteg: van videokártya, és az animáció nincs kikapcsolva."""
        return not self._stuck and self.board.animated() and self.board.studio().gpu

    def _stick(self):
        self._stuck = True
        self._hold.clear()
        self.motion.stop()
        self.again()

    def layers_ready(self):
        """Minden folyamatos réteg megvan és rajzolható is (nem vár még az új alapképre)."""
        return not self._hold and self.motion.ready()

    def request(self, scene, size, k, values, shades=(), then=None, blend=0.0, layers=(), dawn=False, rank=SEEN, coarse=False):
        """`size`: képpont; `dawn`: az első kép a fény nélküliből erősödjön fel; `rank`: elsőbbség; `coarse`: sietős, ezért
        előbb egy kisebb felbontású kép készül."""
        w, h = size
        values = tuple(float(v) for v in values) + (0.0,) * (VALUES - len(values))
        had = {layer.scene.name for layer in self.motion.layers if layer.pulse is None}
        want = {layer.scene.name for layer in layers if layer.pulse is None}
        new = want - had
        self._then, self._blend = then, max(blend, self._blend) if self.board.animated() else 0.0
        self.motion.set(layers, values, size, k, max(rank, MOVING))
        self._hold = (self._hold & want) | (new if self.texture is not None else set())
        studio, shades, focus = self.board.studio(), tuple(shades), scene.focus(values)
        if rank != SEEN:                        # nem rajzolódik ki, de mire előkerül, a rétegei is meglegyenek
            self._blend = 0.0
            self.motion.prime(rank)
            self.motion.rest()
        if self.texture is None and dawn:
            studio.request((*self.key, "dark"), Job(scene, w, h, k, values, 0.0, shades), self._dark_ready)
        if self.texture is None and coarse:
            small = max(1, round(w * COARSE)), max(1, round(h * COARSE))
            studio.request((*self.key, "coarse"), Job(scene, *small, k * COARSE, values, 1.0, shades), lambda t: self._coarse_ready(t, focus))
        if rank == SEEN:
            self.motion.prime(SEEN, missing=True)
        self.waiting = True
        studio.request(self.key, Job(scene, w, h, k, values, 1.0, shades), lambda t: self._ready(t, focus), rank)

    def hurry(self, settle=True):
        """Mindjárt látszik: ami még készül, az előre, és a szövege rögtön a mostani; a késő kép puhán úszik rá."""
        if self.waiting:
            self.board.studio().hurry(self.key)
            if settle:
                self.settle()
        self.motion.hurry(SEEN)

    def settle(self):
        """A kép még készül, de a szövege már nem lehet régi."""
        if self.waiting:
            self._blend = max(self._blend, LATE_S)
        then, self._then = self._then, None
        if then is not None:
            then()

    def pause(self):
        """Innentől nem látszik: semmi nem készül. Igaz, ha emiatt a kép elavult maradt."""
        self.motion.pause()
        self._end_fade()
        stale, self.waiting = self.waiting, False
        if stale:
            self._hold.clear()
            self._cancel()
        return stale

    def _cancel(self):
        studio = self.board.studio(make=False)
        if studio is not None:
            for key in (self.key, (*self.key, "dark"), (*self.key, "coarse")):
                studio.cancel(key)

    def stop(self):
        self._cancel()
        self._end_fade()
        self._hold.clear()
        self.motion.stop()
        self.texture = self._then = None
        self.waiting = False

    def bytes(self):
        return texture_bytes(self.texture) + self.motion.bytes()

    def _dark_ready(self, texture):
        self._old = texture

    def _coarse_ready(self, texture, focus):
        if self.texture is None and texture is not None:
            self._show(texture, focus)
            self._blend = max(self._blend, SHARPEN_S)

    def _ready(self, texture, focus):
        self.waiting = False
        if texture is None:
            self._hold.clear()
            self.failed()
            return
        self._show(texture, focus)

    def _show(self, texture, focus):
        old, self.texture, self.focus = self.texture, texture, focus
        blend, self._blend = self._blend, 0.0
        hold, self._hold = self._hold, set()
        then, self._then = self._then, None
        if then is not None:
            then()
        if old is None and self._old is not None:
            self._start_fade(self._old, LIGHT_UP_S)
        elif old is not None and blend and alike((old.get_width(), old.get_height()), (texture.get_width(), texture.get_height())):
            self._start_fade(old, blend, hold)
        self.owner.redraw()
        self.board.later()                      # jöhet, ami erre a képre várt

    # -------------------------------------------------------------- átúszás
    def _start_fade(self, texture, seconds, layers=None):
        self._old, self._fade_s, self._fade_t0, self._fade_layers = texture, seconds, None, layers
        self.board.frames.add(self._on_fade)

    def _on_fade(self, now):
        if self._fade_t0 is None:
            self._fade_t0 = now
        self.owner.redraw()
        if now - self._fade_t0 < self._fade_s:
            return True
        self._old = self._fade_layers = None
        return False

    def _end_fade(self):
        self.board.frames.drop(self._on_fade)
        self._old = self._fade_layers = None

    def light(self):
        """Hol tart a felerősödő fény vagy az átúszás (0–1)."""
        if self._old is None:
            return 1.0
        t = (self.board.frames.now - self._fade_t0) / self._fade_s if self._fade_t0 is not None else 0.0
        return 1.0 - (1.0 - max(0.0, min(1.0, t))) ** 3

    def settled(self):
        """Semmi nem készül épp: a kép és a rétegei is a kért méretűek."""
        return not self.waiting and self.motion.settled()

    def spread(self, w, h):
        """A kép helye egy w × h-s kártyán: mindig a saját arányaival tölti ki, ami nem fér ki belőle, az levágódik."""
        if self.texture is None:
            return rect(0, 0, w, h)
        return rect(*fill((self.texture.get_width(), self.texture.get_height()), self.focus, w, h))

    def draw(self, snap, place):
        light = self.light()
        if self.texture is None:
            snap.append_color(rgba(0.047, 0.075, 0.149), place)
            return
        if light < 1.0:
            faded(snap, self._old, self.texture, place, light)
        else:
            snap.append_texture(self.texture, place)
        self.motion.draw(snap, place, light, self._hold, self._fade_layers)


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
        self._still = None                      # váltáskor a régi kép, amíg az új elkészül (hold_still)
        self.failed = False
        self.level = AWAY                       # SEEN: látszik, NEAR: a szomszéd oldalon van, AWAY: egyik sem
        self.version = -1                       # a tábla melyik állapotából való a kép (Board.version)
        self.sheet = None                       # a részletablak képe és tartalma (widget_window.Sheet)
        self._content = self._drop_btn = self._handle = None
        self.data = None                        # ami a widgetnek a Home Assistantból kell (Widget.home)
        self.preview = preview                  # kis kép a tálcán: áll, és az első képe sem erősödik fel
        self._dawn = not preview and board.animated()
        self._rank = SEEN
        self.image = Picture(self, self.key, board, lambda: board.pace() if self.active else 0.0, self.refresh,
                             lambda: self.fail("a jelenet nem rajzolható ki"))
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

    def moving(self):
        return not self.preview and self.image.moving()

    def redraw(self):
        """Új képkocka kell a kártyáról, bármi mutatja is épp a Kezdőlapot."""
        self.queue_draw()
        self.board.touch(self)

    def picture(self, values, then=None, shades=(), blend=0.0, layers=()):
        """Új képet kér a jelenetből. `then`: a képpel egyszerre fut le (például az új idő kiírása);
        `shades`: a szövegek árnyéka (`text_shade`), a képbe kerül; `blend`: ennyi mp alatt úszik át az előző képből;
        `layers`: a kép fölött mozgó rétegek (widget_motion.Layer), ha a `moving()` igaz."""
        self.image.request(self.widget.scene, self.size[2:], self.k, values, shades, then and (lambda: self._call(then)), blend,
                           layers, self._dawn and self._rank == SEEN, self._rank)

    def open(self):
        """A widget részletablaka: innen nő ki."""
        self.board.open_window(self)

    # -------------------------------------------------------------- élet
    def _call(self, fn, *args):
        """A widget kódja csak innen fut: a hibája a kártyáját érinti, mást nem."""
        if self.failed:
            return None
        try:
            return fn(*args)
        except Exception as e:  # noqa: BLE001  # bármilyen hiba lehet egy widgetben
            self.fail(e)
            return None

    def fail(self, error):
        if self.failed:
            return False
        self.failed = True
        self.board.widget_failed(self.item.kind, error)
        self.image.stop()
        self.drop_sheet()
        widget, self.widget = self.widget, None
        if widget is not None:
            try:
                widget.stop()
            except Exception as e:  # noqa: BLE001  # már úgyis hibás
                print(f"widget leállítása ({self.item.kind}): {e}", file=sys.stderr, flush=True)
        self._set_content(pth_ds.label(FAILED_TEXT, ("ds-wg-failed",), xalign=0.5, wrap=True,
                                       justify=Gtk.Justification.CENTER, can_target=False))
        self.queue_resize()
        return False

    def set_size(self, size):
        """A végső méret; a kép ehhez készül, addig a régi tölti ki a helyet, a saját arányaival."""
        if size == self.size:
            return
        self.size = size
        if not self.failed:
            self._call(self.widget.resize, *size)
        if self.active:
            self.refresh()
        else:
            self.version = -1

    @property
    def active(self):
        return self.level == SEEN

    def set_active(self, on):
        self.set_level(SEEN if on else AWAY)

    def set_level(self, level):
        """Látszik-e, vagy mindjárt látszhat. Új kép csak akkor készül, ha a mostani elavult (Board)."""
        old = self.level
        if level == old:
            return
        if old == AWAY:                             # távol nem kapott híreket
            self.home_changed()
        self.level = level
        if not self.failed and SEEN in (old, level):
            self._call(self.widget.shown if level == SEEN else self.widget.hidden)
        if level == SEEN:
            self.image.hurry()
            self.redraw()                           # a mozgó réteg innen indul újra
        else:
            self.image.motion.rest()
        if level == AWAY:
            if self.image.pause():
                self.version = -1
            if self.sheet is not None:
                self.sheet.pause()

    def refresh(self, rank=SEEN):
        """Új kép és szöveg; `rank`: az elsőbbsége."""
        if self.size is not None:
            self.version, self._rank = self.board.version, rank
            self._take()
            if not self.failed:
                self._call(self.widget.refresh, self.now())

    def forget(self):
        """A képe kimegy a memóriából; ha újra kell, elkészül."""
        self.image.stop()
        self.version, self._dawn = -1, False

    def opens(self):
        return not self.failed and bool(self._call(self.widget.opens))

    def detail(self):
        return self._call(self.widget.detail)

    def drop_sheet(self):
        sheet, self.sheet = self.sheet, None
        if sheet is not None:
            sheet.stop()

    def _take(self):
        """A widget Home Assistant-adata a mostani pillanatképből."""
        old, snap = self.data, self.board.home()
        self.data = None
        if snap is not None and not self.failed:
            self._call(lambda: setattr(self, "data", self.widget.home(snap)))
        return self.data != old

    def home_changed(self):
        """Új adat jöhetett: a látszó kártya most frissül, a többi képe elavult, és a táblától kap újat."""
        if self._take():
            if self.sheet is not None and self.sheet.window is None:
                self.sheet.version = -1
            if self.active:
                self.refresh()
            else:
                self.version = -1

    def drop(self):
        """Végleg lekerül."""
        self.set_active(False)
        self.image.stop()
        self.drop_sheet()
        if not self.failed:
            self._call(self.widget.stop)
        for child in (self._content, self._drop_btn, self._handle):
            if child is not None:
                child.unparent()
        self._content = self._drop_btn = self._handle = None
        self.unparent()

    # -------------------------------------------------------------- rendezés
    def set_arranging(self, on):
        if on and self._handle is None:
            icon = pth_ds.Icon("nav_close", size_dp=22)
            icon.set_color(pth_design.palette("light")["fg"])
            icon.widget.set_halign(Gtk.Align.CENTER)
            self._drop_btn = Gtk.Button(css_classes=["ds-wg-control"], child=icon.widget)
            self._drop_btn.connect("clicked", lambda *_: self.board.take_off(self.item.id))
            size = pth_ds.Icon("widget_resize", size_dp=22)
            size.set_color(pth_design.palette("light")["fg"])
            self._handle = Gtk.CenterBox(css_classes=["ds-wg-control"], can_target=False, center_widget=size.widget)
            for child in (self._drop_btn, self._handle):
                child.set_parent(self)
        if self._handle is not None:
            for child in (self._drop_btn, self._handle):
                child.set_visible(on)
        if self._content is not None and not isinstance(self._content, Canvas):
            self._content.set_can_target(not on)

    def tap(self):
        if not self.failed:
            self._call(self.widget.tap)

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
        if self._content is not None:               # a végső méretében rendeződik el, és útközben arányosan nagyít
            self._content.measure(Gtk.Orientation.HORIZONTAL, -1)
            cw, ch = self.size[2:] if self.size is not None else (w, h)
            zoom = min(w / cw, h / ch)
            self._content.allocate(cw, ch, -1, None if (cw, ch) == (w, h) else moved(0, h - ch * zoom, zoom))
        side, out = math.ceil(CONTROL * self.k), round(CONTROL_OUT * self.k)
        for child, x, y in ((self._drop_btn, -out, -out), (self._handle, w + out - side, h + out - side)):
            if child is not None and child.get_visible():
                child.measure(Gtk.Orientation.HORIZONTAL, -1)
                child.allocate(side, side, -1, moved(x, y))

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if self.size is None:
            return
        if self._still is not None:
            snap.append_node(self._still)
            return
        snap.push_rounded_clip(rounded(0, 0, w, h, RADIUS * self.k))
        self.image.draw(snap, self.image.spread(w, h))
        snap.pop()
        if self._content is not None:
            self.snapshot_child(self._content, snap)
        if self._drop_btn is not None and self._drop_btn.get_visible():
            snap.append_border(rounded(0, 0, w, h, RADIUS * self.k), [2 * self.k] * 4, [FRAME] * 4)
            for child in (self._drop_btn, self._handle):
                self.snapshot_child(child, snap)

    def hold_still(self, on):
        """`on`: innentől pontosan az látszik, ami most, akármi készül is alatta."""
        if on and self._still is None and self.get_child_visible():
            snap = Gtk.Snapshot()
            self.do_snapshot(snap)
            self._still = snap.to_node()
        elif not on and self._still is not None:
            self._still = None
            self.redraw()

    def snapshot_content(self, snap):
        """Csak a felirat, a kép nélkül."""
        if self._content is not None:
            self.snapshot_child(self._content, snap)

    def rehearse(self, snap):
        """A kártya úgy, ahogy lapozás közben kerül elő: a betűi és az árnyalói előre elkészülnek."""
        w, h = self.size[2:]
        self.snapshot_shadow(snap, force=True)
        snap.push_rounded_clip(rounded(0, 0, w, h, RADIUS * self.k))
        self.image.draw(snap, rect(0, 0, w, h))
        snap.pop()
        if isinstance(self._content, Canvas):
            self._content.paint(snap, w, h)

    def snapshot_shadow(self, snap, force=False):
        """Az árnyék külön rajzolódik, hogy sose essen egy szomszéd kártyára."""
        if self.size is not None and (force or self.get_child_visible()):
            texture, place = self.board.shadow(*self.size[2:])
            w, h = self.size[2:] if force else (self.get_width(), self.get_height())
            sx, sy = w / self.size[2], h / self.size[3]                                     # átméretezéskor nyúlik
            snap.append_texture(texture, rect(place[0] * sx, place[1] * sy, place[2] * sx, place[3] * sy))
