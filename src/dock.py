#!/usr/bin/env python3
"""Pi5 Touch Home – az appsor rajza: az ikonok a dombon állnak, a futó app alatt fehér vonal van, a nevek árnyéka
bármilyen háttéren olvashatóvá teszi őket. Minden jel és árnyék egyszer elkészített kép. A méretek: dock_layout.py.
Az Összes app sima lapján ugyanez a rajz halkabb (`Stand.set_plain`): világosban leheletnyi, szoros árnyék, sötétben semmi, és a
futó app jele az alsó sáv vonalának színe.
"""
import cairo
import gi
from PIL import Image, ImageChops, ImageDraw, ImageFilter

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk, PangoCairo  # noqa: E402

import design as pth_design  # noqa: E402
import dock_layout as pth_layout  # noqa: E402
import ds as pth_ds  # noqa: E402
from topbar import Tween, ease  # noqa: E402

MARK_OPEN_MS, MARK_CLOSE_MS = 200, 180  # a futó app jelének nyitása és zárása (ms, középről)
MARK = (22, 4, 4)                       # a vonal szélessége, magassága, és a hely az ikon és a vonal közt (dp)
_made = {}                              # (rajz, méret, szín) → (textúra, a helye az ikon bal fölső sarkához képest)


def _rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def _texture(w, h, data, stride):
    return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(data), stride)


def _black(alpha):
    """Fekete kép egy átlátszóság-képből."""
    w, h = alpha.size
    return _texture(w, h, Image.merge("RGBA", (*[Image.new("L", (w, h))] * 3, alpha)).tobytes(), w * 4)


def mark(icon, ink=None):
    """A futó app jele egy `icon` képpontos ikon alatt: fehér vonal, világos képen is látható, halk árnyékkal; vagy a sima
    lapon `ink` színű vonal, árnyék nélkül."""
    key = "mark", icon, ink
    if key not in _made:
        k = pth_design.dp_factor(pth_ds.current_ui_scale())
        w, h, gap = (max(1, round(v * k)) for v in MARK)
        edge, fine = round(6 * k), 4                    # a lekerekítés négyszeres méretben rajzolva lesz sima
        size = w + 2 * edge, h + 2 * edge
        line = Image.new("L", [v * fine for v in size])
        ImageDraw.Draw(line).rounded_rectangle([v * fine for v in (edge, edge, edge + w, edge + h)], h * fine / 2, fill=255)
        line = line.resize(size, Image.Resampling.LANCZOS)
        where = _rect((icon - w) / 2 - edge, icon + gap - edge, *size)
        if ink:
            rgb = (int(ink[i:i + 2], 16) for i in (5, 3, 1))        # kék, zöld, piros, az átlátszósággal szorozva
            bands = [line.point([round(a * c / 255) for a in range(256)]) for c in rgb]
            _made[key] = _texture(*size, Image.merge("RGBA", (*bands, line)).tobytes(), size[0] * 4), where
            return _made[key]
        shade = ImageChops.offset(line, 0, max(1, round(k))).filter(ImageFilter.GaussianBlur(2 * k)).point(lambda v: v * 0.7)
        alpha = ImageChops.screen(line, shade)          # fekete árnyék, rajta a fehér vonal; a szín már az átlátszósággal szorozva
        _made[key] = _texture(*size, Image.merge("RGBA", (line, line, line, alpha)).tobytes(), size[0] * 4), where
    return _made[key]


def shadow(icon):
    """Lapos, lágy árnyék: az ikon ettől áll, nem lebeg."""
    if ("shadow", icon) not in _made:
        u, half = icon / 72, 0.5                        # fél felbontás: úgyis elmosott
        edge = 16 * u
        w, h = round((icon + 2 * edge) * half), round((icon + 2 * edge) * half)
        shape = Image.new("L", (w, h))
        box = [v * half for v in (edge + 6 * u, edge + 16 * u, edge + icon - 6 * u, edge + icon + 4 * u)]
        ImageDraw.Draw(shape).rounded_rectangle(box, pth_layout.radius(icon) * 0.75 * half, fill=204)
        _made["shadow", icon] = (_black(shape.filter(ImageFilter.GaussianBlur(7 * u * half))),
                                 _rect(-edge, -edge, w / half, h / half))
    return _made["shadow", icon]


def hint(icon):
    """Leheletnyi, szoros árnyék a világos lapon: a fehér ikon széle is látszik, de az ikon nem emelkedik el."""
    if ("hint", icon) not in _made:
        u = icon / 72
        edge = round(10 * u)
        shape = Image.new("L", (icon + 2 * edge,) * 2)
        box = [edge, edge + 2 * u, edge + icon - 1, edge + icon - 1 + 2 * u]
        ImageDraw.Draw(shape).rounded_rectangle(box, pth_layout.radius(icon), fill=41)
        _made["hint", icon] = _black(shape.filter(ImageFilter.GaussianBlur(2.5 * u))), _rect(-edge, -edge, *shape.size)
    return _made["hint", icon]


class Stand(Gtk.Box):
    """Egy ikon a dombon: alatta az árnyéka, és ha fut az app, a jele. `changed()`: mozgás nélkül lett más a képe."""

    def __init__(self, icon, badge, changed=lambda: None):
        super().__init__(halign=Gtk.Align.CENTER, width_request=icon, height_request=icon)
        self.icon, self.changed = icon, changed
        self.dim = False                    # halvány (nem telepített): az ikon átlátszik, az árnyéka folt lenne
        self._shadow, self._ink = shadow, None
        self._mark, self._tick = Tween(0.0), 0
        self.badge = badge
        self.append(badge)

    def set_plain(self, theme):
        """Az ikon nem a dombon áll, hanem egy `theme` témájú sima lapon."""
        self._shadow, self._ink = hint if theme == "light" else None, pth_design.palette(theme)["run"]
        self.queue_draw()

    def put(self, badge):
        self.remove(self.badge)
        self.badge = badge
        self.append(badge)

    def settle(self):
        """Azonnal leállítja a futó jelanimációt (pl. amikor az Összes app panel bezárul)."""
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        if self._mark.busy:
            self._mark.end()
            self.queue_draw()

    def mark(self, on, animate=True):
        """Megjelenik vagy eltűnik a futó app jele középről. Takarásban és kikapcsolt animációval rögtön."""
        goal = 1.0 if on else 0.0
        if goal == self._mark.b and not self._mark.busy:
            return
        root = self.get_root()
        visible_root = (
            root is not None
            and (root.get_visible() if self._ink is not None else root.is_active())
        )
        if animate and self.get_mapped() and visible_root:
            ms = MARK_OPEN_MS if on else MARK_CLOSE_MS
            if self._mark.to(goal, ms, curve=ease):
                self.queue_draw()
                if not self._tick:
                    self._tick = self.add_tick_callback(self._on_tick)
            return
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        self._mark.to(goal, 0)
        self.queue_draw()
        self.changed()

    def _on_tick(self, _widget, clock):
        now = clock.get_frame_time() / 1e6
        self._mark.step(now)
        self.queue_draw()
        if self._mark.busy:
            return True
        self._tick = 0
        return False

    def do_snapshot(self, snap):
        if not self.dim and self._shadow is not None:
            snap.append_texture(*self._shadow(self.icon))
        t = max(0.0, min(1.0, self._mark.v))
        if t > 0.0:
            cx = self.icon / 2.0
            if self._ink:
                k = pth_design.dp_factor(pth_ds.current_ui_scale())
                w, h, gap = (max(1, round(v * k)) for v in MARK)
                mw = w * t
                if mw >= 0.5:
                    c = Gdk.RGBA()
                    c.parse(self._ink)
                    c.alpha = min(1.0, t * 1.4)
                    snap.push_rounded_clip(pth_ds.rounded(cx - mw / 2.0, self.icon + gap, mw, h, min(mw, h) / 2.0))
                    snap.append_color(c, _rect(cx - mw / 2.0, self.icon + gap, mw, h))
                    snap.pop()
            else:
                snap.save()
                snap.translate(Graphene.Point().init(cx, 0.0))
                snap.scale(t, 1.0)
                snap.translate(Graphene.Point().init(-cx, 0.0))
                snap.push_opacity(min(1.0, t * 1.4))
                snap.append_texture(*mark(self.icon, None))
                snap.pop()
                snap.restore()
        self.snapshot_child(self.badge, snap)


class Caption(Gtk.Box):
    """Feliratok egymás alatt, halk, elmosott árnyékkal. Az árnyék csak akkor készül újra, ha a szöveg más lett."""

    def __init__(self, labels, k):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER, valign=Gtk.Align.START)
        self.labels, self.k = labels, k
        self._shade = None                  # (amihez készült, a kép, a helye)
        for lb in labels:
            self.append(lb)

    def _shaded(self):
        lines = []
        for lb in self.labels:
            ok, r = lb.compute_bounds(self)
            if ok and lb.get_visible():
                x, y = lb.get_layout_offsets()
                lines.append((lb.get_layout(), lb.get_text(), r.get_x() + x, r.get_y() + y))
        key = self.get_width(), self.get_height(), tuple(line[1:] for line in lines)
        if self._shade is None or self._shade[0] != key:
            edge = 10 * self.k
            w, h = (max(1, round((side + 2 * edge) / 2)) for side in key[:2])
            surf = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
            cr = cairo.Context(surf)
            cr.scale(0.5, 0.5)
            for layout, _text, x, y in lines:
                cr.move_to(x + edge, y + edge + self.k)
                PangoCairo.show_layout(cr, layout)
            surf.flush()
            alpha = Image.frombuffer("L", (surf.get_stride(), h), bytes(surf.get_data()), "raw", "L", 0, 1).crop((0, 0, w, h))
            # Szűk, sötét perem és tágabb, halk folt együtt: vékony betű mögött egyetlen elmosás alig látszana
            near, far = (alpha.filter(ImageFilter.GaussianBlur(r * self.k)).point([min(150, round(i * gain)) for i in range(256)])
                         for r, gain in ((0.9, 1.0), (2.4, 1.5)))
            self._shade = key, _black(ImageChops.screen(near, far)), _rect(-edge, -edge, 2 * w, 2 * h)
        return self._shade[1:]

    def do_snapshot(self, snap):
        if self.get_width() > 0:
            snap.append_texture(*self._shaded())
        for lb in self.labels:
            self.snapshot_child(lb, snap)
