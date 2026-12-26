#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap háttere: az Égbolt vagy egy kész kép.

Az Égbolt az óra jelenete teljes képernyőn, derült éggel, nap és hold nélkül. A widgetek képkészítő szálán, a
legutolsó helyen készül, és csak akkor, ha az ég színe láthatóan más lett. Amíg takarja valami, nem készül; ha
közben elavult, előkerüléskor előbb egy kisebb kép jön, a teljes puhán úszik rá.

Egy `Backdrop` van, és több felület (`Paper`) mutathatja: a Kezdőlap, az Összes app és a felbontás kérdése; az utóbbi
kettő az áttetsző felület színével fedve (`soft`).
"""
import functools
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import wallpaper as pth_wallpaper  # noqa: E402
from backdrop_sky import CHANGE, apart, coarse_scale, column, look, values  # noqa: E402

try:                                    # a widgetek nélkül is legyen háttér: ilyenkor a sima átmenet marad
    from widget_base import faded, rect, rgba, texture_bytes
    from widget_clock_scene import SCENE
    from widget_scene import LAST, SEEN, Job
except ImportError:                     # pragma: no cover
    SCENE = None

FADE_S, SHARPEN_S = 0.8, 0.35           # az új ég, illetve a teljes felbontású kép beúszása


@functools.cache
def _gray():
    """Színtelenítő mátrix és eltolás (a sorok a be-, az oszlopok a kimenő színek)."""
    row = [[v] * 3 + [0.0] for v in (0.2126, 0.7152, 0.0722)]
    return (Graphene.Matrix().init_from_float([v for r in (*row, [0.0, 0.0, 0.0, 1.0]) for v in r]),
            Graphene.Vec4().init(0.0, 0.0, 0.0, 0.0))


class Paper(Gtk.Widget):
    """Egy felület, amely a közös hátteret mutatja. `soft`: szöveg alá, az áttetsző felület színével fedve.
    `resized`: ez fut le, ha a felület mérete megváltozott."""

    def __init__(self, model, soft=False, resized=None):
        super().__init__(hexpand=True, vexpand=True, css_classes=["ds-paper"])
        self.model, self.soft = model, soft
        self._size, self._resized = None, resized
        if soft:
            self.connect("map", lambda *_: model.refresh())

    def do_size_allocate(self, w, h, _baseline):
        if self._resized is not None and self._size != (w, h):
            self._size = w, h
            self._resized()

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if w > 0 and h > 0:
            self.model.draw(snap, rect(0, 0, w, h), self.soft)


class Backdrop:
    """`app`: a launcher, `m`: a modulja (idő)."""

    def __init__(self, app, m):
        self.app, self.m = app, m
        self.papers = []
        self.theme, self.alarm = "dark", False
        self.sky = True                         # az Égbolt van-e kiválasztva
        self.size, self.ground = (0, 0), 0.81   # a Kezdőlap képpontban, és a látóhatár a magassága arányában
        self.texture = self.soft_texture = None
        self.look = self._asked = None          # a kint lévő kép ege, és amelyiket utoljára kértük
        self._old, self._fade_t0, self._fade_s, self._tick = None, None, 0.0, 0
        self._column = None                     # a sima átmenet képe: (az ég, a kép)
        self._gen, self._minute = 0, None

    def paper(self, soft=False, resized=None):
        p = Paper(self, soft, resized)
        self.papers.append(p)
        return p

    # -------------------------------------------------------------- mit mutasson
    def use(self, spec, size, ground, theme):
        """Új választás, méret vagy téma."""
        self.theme, self.size, self.ground = theme, size, ground
        kind = pth_wallpaper.resolve_spec(spec)[1]
        self._gen += 1
        self.sky = kind == "sky"
        if self.sky:
            self.soft_texture = None
            self._asked = None
            self.refresh(True)
            self._redraw()
            return
        self.pause()
        gen, k = self._gen, pth_design.dp_factor(pth_ds.current_ui_scale())
        if self.texture is None and pth_wallpaper.cache_paths(spec, *size, k)[2]:
            self._loaded(gen, *self._load(spec, size, k))      # induláskor rögtön a kész kép
            return
        threading.Thread(target=lambda: GLib.idle_add(self._loaded, gen, *self._load(spec, size, k)), daemon=True).start()

    @staticmethod
    def _load(spec, size, k):
        try:
            return tuple(Gdk.Texture.new_from_filename(p) for p in pth_wallpaper.ensure_cache(spec, *size, k))
        except Exception:  # noqa: BLE001  # nem írható vagy sérült kép: marad, ami van
            return None, None

    def _loaded(self, gen, sharp, soft):
        if gen == self._gen and sharp is not None:
            self.soft_texture, self.look = soft, None
            self._show(sharp, FADE_S / 2)
        return False

    def set_alarm(self, on):
        if self.alarm != bool(on):
            self.alarm = bool(on)
            self._redraw()

    def bytes(self):
        """A képek helye a memóriában."""
        return sum(texture_bytes(t) for t in (self.texture, self._old, self.soft_texture))

    # -------------------------------------------------------------- az Égbolt képe
    def _elevation(self):
        return pth_design.sun_elevation(self.m.now(), *pth_design.coords_from_cfg(self.app.settings_dict()))

    def _studio(self, make=True):
        board = getattr(self.app, "home_board", None)
        return board.studio(make) if board is not None and SCENE is not None else None

    def _seen(self):
        """Látszik-e valahol: a Kezdőlapét a tábla tudja, a többi felület a saját oldalával kerül elő."""
        board = getattr(self.app, "home_board", None)
        return board is not None and (board.alive or any(p.soft and p.get_mapped() for p in self.papers) and not board.covered())

    def refresh(self, late=False):
        """Ha az ég láthatóan megváltozott, új kép. `late`: most került elő, ezért a régi kép egy pillanatig se maradjon."""
        if not self.sky or not all(self.size) or not self._seen():
            return
        al = self._elevation()
        now = look(al)
        if self._asked is not None and apart(self._asked, now) < CHANGE:
            return
        studio = self._studio()
        if studio is None:
            self._redraw()
            return
        self._asked = now
        gen = self._gen
        w, h = self.size
        k, numbers = pth_design.dp_factor(pth_ds.current_ui_scale()), values(al, self.ground)
        if self.look is None or (late and apart(self.look, now) >= CHANGE):
            s = coarse_scale(w, h)
            studio.request(("paper", "coarse"), Job(SCENE, round(w * s), round(h * s), k * s, numbers, 0.0, frame=False),
                           lambda t: self._ready(t, gen, now, True), SEEN)
        studio.request(("paper",), Job(SCENE, w, h, k, numbers, 0.0, frame=False),
                       lambda t: self._ready(t, gen, now, False), LAST)

    def tick(self, now):
        """A launcher másodperces órája; percenként egyszer nézi meg az eget."""
        if now.minute != self._minute:
            self._minute = now.minute
            self.refresh()

    def pause(self):
        """Innentől nem látszik: ami még készülne, az elmarad."""
        studio = self._studio(make=False)
        if studio is not None and any([studio.cancel(("paper",)), studio.cancel(("paper", "coarse"))]):
            self._asked = None

    def _ready(self, texture, gen, now, coarse):
        if texture is None or gen != self._gen or (coarse and self.look == now):
            return
        sharpen = self.look == now              # ugyanaz az ég, csak élesebben
        first, self.look = self.look is None, now
        # Előkerüléskor nincs átúszás a régi égről: a rétegben és az első képkockán is rögtön a mostani álljon
        self._show(texture, SHARPEN_S if sharpen or first else 0.0 if coarse else FADE_S)

    # -------------------------------------------------------------- váltás és kirajzolás
    def _show(self, texture, seconds):
        board = getattr(self.app, "home_board", None)
        layer = board is not None and board.sight.layer is not None
        old, self.texture = self.texture or self._plain(), texture
        front = next((p for p in self.papers if p.get_mapped()), None)
        on = (self.app.settings_dict().get("display") or {}).get("animations", True)
        if seconds and front is not None and on and not layer:
            if self._old is None:               # ha már úszik, a célja lett élesebb
                self._old, self._fade_t0, self._fade_s = old, None, seconds
                self._tick = front.add_tick_callback(self._on_tick)
        else:
            self._old = None
        self._redraw()
        if layer:
            board.touch(self.papers[0])

    def _on_tick(self, _widget, clock):
        now = clock.get_frame_time() / 1e6
        if self._fade_t0 is None:
            self._fade_t0 = now
        self._redraw()
        if self._old is not None and now - self._fade_t0 < self._fade_s:
            self._share = max(0.0, (now - self._fade_t0) / self._fade_s)
            return True
        self._old = None
        return False

    _share = 0.0

    def _redraw(self):
        for p in self.papers:
            p.queue_draw()

    def _plain(self):
        """Sima átmenet ugyanazokkal a színekkel, amíg nincs kép."""
        now = look(self._elevation())
        if self._column is None or apart(self._column[0], now) >= CHANGE:
            rows = column(self._elevation(), self.ground)
            self._column = now, Gdk.MemoryTexture.new(1, len(rows) // 4, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(rows), 4)
        return self._column[1]

    def draw(self, snap, place, soft=False):
        if self.alarm:
            snap.append_color(_color(pth_design.pth_theme.COIL), place)
            return
        texture = (self.soft_texture if soft else None) or self.texture or self._plain()
        if self._old is not None and not soft:
            faded(snap, self._old, texture, place, self._share if self._fade_t0 is not None else 0.0)
        elif soft:
            snap.push_color_matrix(*_gray())       # hogy a háttér színe ne üssön át a semleges felületen
            snap.append_texture(texture, place)
            snap.pop()
        else:
            snap.append_texture(texture, place)
        if soft:
            snap.append_color(_color(*pth_design.GLASS[self.theme]), place)


def _color(hx, alpha=1.0):
    return rgba(*(int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5)), alpha)
