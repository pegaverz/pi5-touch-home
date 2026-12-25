#!/usr/bin/env python3
"""Pi5 Touch Home – egy widget részletablaka: a kártyából nő ki, és oda húzódik vissza, ugyanazzal a mozgással, mint
az Otthon ablak kártyái (home_detail.py). A háttere is egy jelenet képe, a kártya képéből úszik át.

A `view` a widgeté, dp-ben számol:
  WIDTH, height()          a méret; ahol nem fér el, az ablak arányosan kisebb
  scene                    a háttér jelenete
  open(ha), close(ha)      ami csak nyitott ablakhoz kell (például az előrejelzés)
  update(snap, now)        az új pillanatkép: igaz, ha más látszik, None, ha már nincs mit mutatni
  paint(window, k, now, moving) → (V, árnyékok, rétegek, átúszás mp-ben, tartalom); a tartalom: `draw(snapshot)`
"""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import ds as pth_ds  # noqa: E402
from fs_transition import ease_out_cubic_bezier, lerp  # noqa: E402
from home_detail import CLOSE_S, DIM, OPEN_S  # noqa: E402
from widget_base import Picture, moved, rect, rgba, rounded  # noqa: E402
from widget_scene import RADIUS  # noqa: E402

SHARPEN_S = 0.2                 # ennyi idő alatt úszik át a kártya megnyúlt képe a nagyba
EDGE_X, EDGE_Y = 24, 12         # ennyi marad körülötte legalább, dp
X_SIZE, X_EDGE = 56, 16         # a bezáró gomb és a helye a sarokban, dp


def fit(w, h, width, height, k):
    """((x, y, szélesség, magasság) képpontban, egy dp képpontban) egy w × h-s felületen, középen."""
    k = min(k, (w - 2 * EDGE_X * k) / width, (h - 2 * EDGE_Y * k) / height)
    pw, ph = round(width * k), round(height * k)
    return ((w - pw) // 2, (h - ph) // 2, pw, ph), k


class Window(Gtk.Widget):
    def __init__(self, card, view):
        super().__init__(hexpand=True, vexpand=True)
        self.card, self.view, self.board = card, view, card.board
        self.e, self._from, self._to, self._t0 = 0.0, 0.0, 1.0, None        # hol tart a kinövés
        self._tick = 0
        self._size = self.place = self.start = None
        self.k = self.board.k
        self._ask = None                         # a kinövés végére váró képkérés
        self._content = self._face = None        # az ablak tartalma, és a kártyáé, ahonnan kinő
        self.image = Picture(self, (*card.key, "window"), self.board, lambda: self.e == 1.0 and self._to == 1.0,
                             self.repaint, self._failed, texture=card.image.texture)
        icon = pth_ds.Icon("nav_close", size_dp=28)
        icon.set_color("#ffffff")
        icon.widget.set_halign(Gtk.Align.CENTER)
        self.x = Gtk.Button(css_classes=["ds-wg-x"], child=icon.widget)
        self.x.connect("clicked", lambda *_: self.board.close_window())
        self.x.set_parent(self)
        tap = Gtk.GestureClick(button=1)
        tap.connect("released", self._on_tap)
        self.add_controller(tap)
        self._guard(lambda: (view.open(self._ha()), view.update(self.board.home(), self.board.now())))

    def _ha(self):
        return getattr(self.board.app, "ha", None)

    def _guard(self, fn):
        """A widget kódja: a hibája az ablakot bezárja, mást nem érint."""
        try:
            return fn()
        except Exception as e:  # noqa: BLE001  # bármilyen hiba lehet egy widgetben
            self.board.widget_failed(self.card.item.kind, e)
            GLib.idle_add(lambda: self.board.close_window(animate=False) and False)
            return False

    def _failed(self):
        self._guard(self._raise)

    def _raise(self):
        raise RuntimeError("a részletablak nem rajzolható ki")

    # -------------------------------------------------------------- tartalom
    def refresh(self):
        """Új perc, hely vagy beállítás."""
        self._update(force=True)

    def home_changed(self):
        self._update(force=False)

    def _update(self, force):
        if self._to == 0.0 or self._size is None:
            return
        snap = self.board.home()
        changed = self._guard(lambda: self.view.update(snap, self.board.now()) if snap is not None else None)
        if changed is None:
            self.board.close_window()
        elif changed or force:
            if fit(*self._size, self.view.WIDTH, self.view.height(), self.board.k)[0] != self.place:
                self.queue_allocate()
            else:
                self.repaint()

    def repaint(self):
        if self.place is not None and self._to == 1.0:
            self._guard(self._paint)

    def _paint(self):
        values, shades, layers, blend, content = self.view.paint(self, self.k, self.board.now(), self.image.moving())
        snap = Gtk.Snapshot()                               # egyszer épül fel: a mozgó réteg képkockái csak újra kiteszik
        content(snap)
        node = snap.to_node()
        self._content = self._content or node               # az első rögtön látszik, a többi a képével együtt
        first = self.image.texture is self.card.image.texture
        self._ask = lambda: self.image.request(self.view.scene, self.place[2:], self.k, values, shades, lambda: self._show(node),
                                               SHARPEN_S if first else blend, layers)
        if self.e == 1.0:
            self._request()
        self.queue_draw()

    def _request(self):
        """A nagy kép kérése. Kinövés közben még a kártyáé nyúlik: a videokártya addig a mozgásé."""
        ask, self._ask = self._ask, None
        if ask is not None:
            ask()

    def _show(self, node):
        self._content = node

    # -------------------------------------------------------------- mozgás
    def _spot(self):
        """A kártya mostani helye."""
        ok, r = self.card.compute_bounds(self)
        return (r.get_x(), r.get_y(), r.get_width(), r.get_height()) if ok else self.place

    def _go(self, to):
        self._from, self._to, self._t0 = self.e, to, None
        self._face = self.card.face()
        self.start = self._spot()
        self.card.set_opacity(0.0)               # a kártya maga nő meg, a helyén nem marad belőle semmi
        if not self._tick:
            self._tick = self.add_tick_callback(self._step)

    def _step(self, _widget, clock):
        now = clock.get_frame_time() / 1e6
        self._t0 = self._t0 or now
        p = (now - self._t0) / (OPEN_S if self._to else CLOSE_S)
        self.e = self._to if p >= 1.0 or not self.board.animated() else lerp(self._from, self._to, ease_out_cubic_bezier(p))
        self.queue_draw()
        if self.e != self._to:
            return True
        self._tick = 0
        if self._to == 0.0:
            self._gone()
        else:
            self._request()
        return False

    def close(self, animate=True):
        if self._to == 0.0 and animate:
            return
        if self._to == 1.0:
            self._guard(lambda: self.view.close(self._ha()))
        self.set_can_target(False)
        if animate and self.start is not None:
            self._go(0.0)
        else:
            self._to = 0.0
            self._gone()

    def _gone(self):
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        self.image.stop()
        self.card.set_opacity(1.0)
        self.x.unparent()
        self.board.window_closed()

    def _on_tap(self, _gesture, _n, x, y):
        px, py, w, h = self.place
        if not (px <= x < px + w and py <= y < py + h):
            self.board.close_window()

    # -------------------------------------------------------------- GTK
    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, w, h, _baseline):
        self._size = w, h
        place, k = fit(w, h, self.view.WIDTH, self.view.height(), self.board.k)
        side = max(self.x.measure(Gtk.Orientation.HORIZONTAL, -1)[0], round(X_SIZE * k))
        x, y, pw, _ph = place
        self.x.allocate(side, side, -1, moved(x + pw - side - X_EDGE * k, y + X_EDGE * k))
        if place != self.place:
            self.place, self.k = place, k
            self.repaint()
            if self.start is None:
                self._go(1.0)

    def do_snapshot(self, snap):
        if self.start is None:
            return
        e = self.e
        snap.append_color(rgba(*(v / 255 for v in DIM[:3]), DIM[3] * e), rect(0, 0, self.get_width(), self.get_height()))
        x, y, w, h = (lerp(a, b, e) for a, b in zip(self.start, self.place, strict=True))
        shape = rounded(x, y, w, h, lerp(RADIUS * self.board.k, RADIUS * self.k, e))
        snap.append_outset_shadow(shape, rgba(0, 0, 0, 0.6 * e), 0, 16 * self.k, 0, 40 * self.k)
        snap.push_rounded_clip(shape)
        self.image.draw(snap, rect(x, y, w, h))
        if self._face is not None and e < 0.3:
            self._faded(snap, 1.0 - e / 0.3, x, y, lambda: self._face.snapshot(snap, self.start[2], self.start[3]))
        if self._content is not None and e > 0.25:
            self._faded(snap, (e - 0.25) / 0.75, x, y, lambda: snap.append_node(self._content))
            self._faded(snap, (e - 0.25) / 0.75, x - self.place[0], y - self.place[1], lambda: self.snapshot_child(self.x, snap))
        snap.pop()

    def _faded(self, snap, alpha, x, y, draw):
        if alpha < 1.0:
            snap.push_opacity(alpha)
        snap.save()
        snap.transform(moved(x, y))
        draw()
        snap.restore()
        if alpha < 1.0:
            snap.pop()
