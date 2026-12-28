#!/usr/bin/env python3
"""Pi5 Touch Home – egy widget részletablaka. A képe már a koppintás előtt kész (`Sheet`), az ablak pedig egy növekvő
kivágás rajta (`Window`, a geometriája: widget_pose.py): semmi nem nyúlik, és utólag semmi nem élesedik.

A `view` a widgeté (`Widget.detail`), dp-ben számol, és a kártyával együtt él:
  WIDTH, height()          a méret; ahol nem fér el, az ablak arányosan kisebb
  scene                    a háttér jelenete; a `focus` pontja köti a kártya képéhez
  open(ha), close(ha)      ami csak nyitott ablakhoz kell (például az előrejelzés)
  update(snap, now)        az új pillanatkép: igaz, ha más látszik, None, ha már nincs mit mutatni
  paint(window, k, now, moving) → (V, árnyékok, rétegek, átúszás mp-ben, tartalom); a tartalom: `draw(snapshot)`;
                           a `window.place` az ablak helye képpontban, és szöveghez ez adandó a `Text`-nek
"""
import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import GLib, Graphene, Gsk, Gtk  # noqa: E402

import ds as pth_ds  # noqa: E402
from fs_transition import lerp  # noqa: E402
from home_detail import DIM  # noqa: E402
from widget_base import Picture, moved, rect, rgba  # noqa: E402
from widget_pose import ease, fit, pose, seconds  # noqa: E402
from widget_scene import RADIUS, SEEN  # noqa: E402

BLEND_S = 0.25                  # nyitott ablakban az új tartalom és kép ennyi idő alatt úszik át
LAYER_WAIT_S = 0.1              # legfeljebb ennyit vár a nyitás a mozgó rétegekre; utána nélkülük indul, és beúsznak
X_SIZE, X_EDGE = 56, 16         # a bezáró gomb és a helye a sarokban, dp


class Spec:
    """Amit a `view.paint` az ablakból lát."""

    def __init__(self, sheet, place):
        self.place, self.create_pango_layout = place, sheet.card.create_pango_layout


class Sheet:
    """Egy részletablak képe és tartalma. Amíg a kártya látszik, a képe után, ráérősen frissül; ha a koppintáskor mégsem
    kész, `hurry` sietteti."""

    def __init__(self, card, view):
        self.card, self.view, self.board = card, view, card.board
        self.window = None                       # amíg nyitva van
        self.version = -1
        self.place, self.k = None, self.board.k  # a kész kép helye és léptéke
        self._hurrying = None                    # ehhez a mérethez már sietve készül az első kép
        self.node = self.old_node = None         # a kész tartalom, és amiből épp átúszik
        self.image = Picture(self, (*card.key, "window"), self.board, self._pace, self._again, self._failed)

    def _pace(self):
        """Az ablak kinövése közben a csapadék áll, utána onnan megy tovább."""
        return self.board.pace(front=True) if self.window is not None and not self.window.busy() else 0.0

    def redraw(self):
        if self.window is not None:
            self.window.redraw()

    def has_picture(self):
        """Van-e már a mostani ablakmérethez való alapkép."""
        return self.image.texture is not None and self.place is not None and self.place == self._fit()[0]

    def ready(self):
        """Nyitható-e most: az alapkép és a mozgó rétegei is készek a mostani ablakhoz."""
        return self.has_picture() and self.image.layers_ready()

    def due(self):
        return self.version != self.board.version or (self.place not in (None, self._fit()[0]) and not self.image.waiting)

    def need(self):
        """Kb. ennyi memória kell neki, bájt: a kép és egy ugyanekkora réteg."""
        _x, _y, w, h = self._fit()[0]
        return w * h * 4 * 2

    def _fit(self):
        return fit(*self.board.space(), self.view.WIDTH, self.view.height(), self.board.k)

    def guard(self, fn):
        """A widget kódja: a hibája az ablakot bezárja, mást nem érint."""
        try:
            return fn()
        except Exception as e:  # noqa: BLE001  # bármilyen hiba lehet egy widgetben
            self.board.widget_failed(self.card.item.kind, e)
            if self.window is not None:
                GLib.idle_add(lambda: self.board.close_window(animate=False) and False)
            return None

    def _again(self):
        """Hibás réteg: álló kép készül; ha az ablak még nem indult el, a régi kép helyett rögtön az új."""
        if self.window is not None and self.window.start is None:
            self.image.stop()
            self.place = self._hurrying = None
            self.update(True, coarse=True)
        else:
            self.update(True)

    def _failed(self):
        self.guard(self._raise)

    def _raise(self):
        raise RuntimeError("a részletablak nem rajzolható ki")

    def update(self, force, rank=SEEN, coarse=False):
        """Hamis, ha nincs mit mutatni."""
        snap, self.version = self.board.home(), self.board.version
        changed = self.guard(lambda: self.view.update(snap, self.board.now()) if snap is not None else None)
        if changed is None:
            return False
        if changed or force:
            self.guard(lambda: self._paint(rank, coarse))
        return True

    def hurry(self):
        """Az ujj letételekor: a kép és a rétegei is azonnal készüljenek, előbb kisebb felbontásban."""
        shown = self.window is not None and self.window.start is not None
        if self.has_picture() or (self._hurrying == self._fit()[0] and self.image.waiting):
            self.image.hurry(settle=shown)
        else:
            self.image.stop()
            self.place = None
            self._hurrying = self._fit()[0]
            self.update(True, coarse=True)

    def _paint(self, rank, coarse):
        place, k = self._fit()
        values, shades, layers, blend, content = self.view.paint(Spec(self, place), k, self.board.now(), self.image.moving())
        snap = Gtk.Snapshot()                               # egyszer épül fel: a mozgó réteg képkockái csak újra kiteszik
        content(snap)
        node = snap.to_node()
        shown = self.window is not None and self.window.start is not None
        self.image.request(self.view.scene, place[2:], k, values, shades, lambda: self._show(node, place, k),
                           max(blend, BLEND_S) if shown else 0.0, layers, rank=rank, coarse=coarse)

    def _show(self, node, place, k):
        """Az új kép kész: a tartalma és a helye vele együtt vált."""
        self._hurrying = None
        if self.node is not node:
            quiet = self.window is not None and not self.window.busy() and place == self.place
            self.old_node, self.node = self.node if quiet else None, node
            if self.window is not None:
                self.window.written = False
        if place != self.place:
            self.place, self.k = place, k
            if self.window is not None:
                self.window.queue_allocate()

    def focus(self):
        fx, fy = self.image.focus
        return fx * self.place[2], fy * self.place[3]

    def bytes(self):
        return self.image.bytes()

    def pause(self):
        if self.image.pause():
            self.version = -1

    def stop(self):
        self.image.stop()
        self.node = self.old_node = self.place = self._hurrying = None
        self.version = -1


class Window(Gtk.Widget):
    """A kinövő ablak a Kezdőlap fölött. Ha a képe még nem kész, addig semmi nem változik a képernyőn."""

    def __init__(self, card, sheet):
        super().__init__(hexpand=True, vexpand=True)
        self.card, self.sheet, self.board = card, sheet, card.board
        self.e, self._from, self.to, self._t0 = 0.0, 0.0, 1.0, None         # hol tart a kinövés
        self.start = None                        # a kártya helye; None: még nem indult el
        self._face = self._text = None           # a kártya felirata és az ablak tartalma képként, amíg mozog
        self.written = False                     # a `_text` a mostani tartalom
        self._later = None                       # a mozgás végén frissíteni kell; igaz: akkor is, ha az adat ugyanaz
        self._waited, self._wait_src = False, 0  # a mozgó rétegekre való várakozás időkorlátja
        sheet.window = self
        icon = pth_ds.Icon("nav_close", size_dp=28)
        icon.set_color("#ffffff")
        icon.widget.set_halign(Gtk.Align.CENTER)
        self.x = Gtk.Button(css_classes=["ds-wg-x"], child=icon.widget)
        self.x.connect("clicked", lambda *_: self._tapped(outside=True))
        self.x.set_parent(self)
        tap = Gtk.GestureClick(button=1)
        tap.connect("released", self._on_tap)
        self.add_controller(tap)
        sheet.guard(lambda: sheet.view.open(self._ha()))
        if not self._can_start():
            self._arm_wait()

    def _ha(self):
        return getattr(self.board.app, "ha", None)

    def _can_start(self):
        """Indulhat-e a kinövés: az alapkép kész, és a rétegei is (vagy lejárt rájuk az időkorlát)."""
        return self.sheet.has_picture() and (self.sheet.image.layers_ready() or self._waited)

    def _arm_wait(self):
        if not self._waited and not self._wait_src:
            self._wait_src = GLib.timeout_add(round(LAYER_WAIT_S * 1000), self._wait_over)

    def _drop_wait(self):
        if self._wait_src:
            GLib.source_remove(self._wait_src)
            self._wait_src = 0

    def _wait_over(self):
        self._wait_src = 0
        self._waited = True
        if self.start is None and self._can_start():
            self.queue_allocate()
        return False

    def busy(self):
        """Mozog-e, vagy épp indulna."""
        return self.e != self.to or self.start is None

    def redraw(self):
        if self.start is None:
            if self._can_start():
                self.queue_allocate()            # a késve elkészült kép vagy réteg: most indulhat
            else:
                self._arm_wait()
        self.queue_draw()
        self.board.touch(self)

    # -------------------------------------------------------------- tartalom
    def refresh(self):
        """Új perc, hely vagy beállítás."""
        self._update(force=True)

    def home_changed(self):
        self._update(force=False)

    def _update(self, force):
        if self.to == 0.0:
            return
        if self.start is not None and self.busy():
            self._later = force or bool(self._later)         # mozgás közben minden idő a képkockáké
        elif not self.sheet.update(force):
            self.board.close_window()

    def _write(self):
        """Az ablak tartalma képként: mozgás közben így nem kell minden képkockához új betűméret."""
        if self._text is None or not self.written:
            self._text, self.written = self.board.render(lambda snap: snap.append_node(self.sheet.node), *self.sheet.place[2:]), True

    # -------------------------------------------------------------- mozgás
    def _go(self, to):
        self._drop_wait()
        if to == 1.0 and self.start is None and self.sheet.image._hold:
            self.sheet.image._blend = max(self.sheet.image._blend, BLEND_S)
        ok, r = self.card.compute_bounds(self)   # a kártya mostani helye
        if ok:
            self.start = r.get_x(), r.get_y(), r.get_width(), r.get_height()
        elif self.start is None:
            self.start = self.sheet.place
        self._from, self.to, self._t0 = self.e, to, None
        self._face = self._face or self.board.render(self.card.snapshot_content, *self.start[2:])
        self._write()
        if to == 0.0:
            self.card.image.motion.prime(SEEN)   # mire a kártya képe előtűnik, a csapadéka is a mostani
        self.card.set_opacity(0.0)               # a kártya maga nő meg, a helyén nem marad belőle semmi
        self.board.motion_changed()
        self.board.frames.add(self._step)

    def _step(self, now):
        if self._t0 is None:
            self._t0 = now
        p = (now - self._t0) / seconds(self._from, self.to)
        self.e = self.to if p >= 1.0 or not self.board.animated() else lerp(self._from, self.to, ease(p))
        self.redraw()
        if self.e != self.to:
            self._write()                        # épp most lett kész egy új tartalom
            return True
        self._face = self._text = None
        if self.to == 0.0:
            self._gone()
        else:
            self.board.motion_changed()
            if self._later is not None:
                self.board.frames.add(self._catch_up)
        return False

    def _catch_up(self, _now):
        """A mozgás közben jött adat, az érkezés utáni képkockában."""
        force, self._later = self._later, None
        if force is not None:
            self._update(force)
        return False

    def _tapped(self, outside):
        """Mozgás közben bármelyik koppintás megfordítja, onnan, ahol tart."""
        if self.start is None or (self.busy() and self.to == 1.0) or (not self.busy() and outside):
            self.board.close_window()
        elif self.busy():
            self.sheet.guard(lambda: self.sheet.view.open(self._ha()))
            self._go(1.0)

    def _on_tap(self, _gesture, _n, x, y):
        px, py, w, h = self.sheet.place or (0, 0, 0, 0)
        self._tapped(not (px <= x < px + w and py <= y < py + h))

    def close(self, animate=True):
        closing = self.to == 0.0
        if not closing:
            self.sheet.guard(lambda: self.sheet.view.close(self._ha()))
        if animate and self.start is not None:
            if not closing:
                self._go(0.0)
        else:
            self.to = self.e = 0.0
            self._gone()

    def _gone(self):
        self._drop_wait()
        self.board.frames.drop(self._step)
        self.board.frames.drop(self._catch_up)
        self.sheet.window = None
        self.card.set_opacity(1.0)
        self.x.unparent()
        pth_ds.free_gestures(self)
        self.board.window_closed()

    # -------------------------------------------------------------- GTK
    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, _w, _h, _baseline):
        (x, y, pw, _ph), k = self.sheet.place or (0, 0, 0, 0), self.sheet.k
        side = max(self.x.measure(Gtk.Orientation.HORIZONTAL, -1)[0], round(X_SIZE * k))
        self.x.allocate(side, side, -1, moved(x + pw - side - X_EDGE * k, y + X_EDGE * k))
        if self.start is None:
            if self._can_start():
                self._go(1.0)
            else:
                self._arm_wait()

    def do_snapshot(self, snap):
        self.board.sight.got()
        if self.start is None:
            return
        size = self.get_width(), self.get_height()
        snap.append_color(rgba(*(v / 255 for v in DIM[:3]), DIM[3] * self.e), rect(0, 0, *size))
        paint(snap, self.sheet, self.card.image, self.start, self.e, self._face, self._text, lambda: self.snapshot_child(self.x, snap))


def paint(snap, sheet, card, start, e, face=None, text=None, button=lambda: None):
    """Az ablak `e` állásban. `card`: a kártya képe (Picture); `face`, `text`: a kártya felirata és az ablak tartalma
    képként (mozgás közben; nyugalomban maga a tartalom rajzolódik)."""
    place, k = sheet.place, sheet.k
    p = pose(e, start, place, (card.focus[0] * start[2], card.focus[1] * start[3]), sheet.focus())
    x, y, w, h = p.rect
    shadow, (sx, sy, sw, sh) = sheet.board.shadow(*place[2:])      # kész kép: képkockánként elmosva túl drága lenne
    zx, zy = w / place[2], h / place[3]
    snap.append_texture(shadow, rect(x + sx * zx, y + sy * zy, sw * zx, sh * zy))

    def pictures():
        bx, by, s = p.big
        sheet.image.draw(snap, rect(x + bx, y + by, place[2] * s, place[3] * s))
        if p.face_alpha > 0.0:
            fx, fy, s = p.face
            _faded(snap, p.face_alpha, lambda: card.draw(snap, rect(x + fx, y + fy, start[2] * s, start[3] * s)))
    clipped(snap, p.rect, lerp(RADIUS * sheet.board.k, RADIUS * k, e), pictures)
    if p.foot_alpha > 0.0 and face is not None:
        fx, fy, s = p.foot
        _faded(snap, p.foot_alpha, lambda: snap.append_texture(face, rect(x + fx, y + fy, start[2] * s, start[3] * s)))
    if p.text_alpha > 0.0:
        tx, ty, s = p.text
        spot = rect(x + tx, y + ty, place[2] * s, place[3] * s)

        def content():
            if text is not None:
                snap.append_texture(text, spot)
                return
            light = sheet.image.light() if sheet.old_node is not None else 1.0
            snap.save()
            snap.transform(moved(x, y))
            if light < 1.0:
                _faded(snap, 1.0 - light, lambda: snap.append_node(sheet.old_node))
                _faded(snap, light, lambda: snap.append_node(sheet.node))
            else:
                sheet.old_node = None
                snap.append_node(sheet.node)
            snap.restore()

        def cross():
            snap.save()
            snap.transform(moved(x + tx, y + ty, s))
            snap.transform(moved(-place[0], -place[1]))
            button()
            snap.restore()
        _faded(snap, p.text_alpha, content)
        _faded(snap, p.text_alpha, cross)


def clipped(snap, shape, radius, draw):
    """A `draw` lekerekített sarkokkal, három sávban: a nagy középsőnek elég az egyenes kivágás, az a videokártyának
    harmadannyi munka. A sávok egész képponton érnek össze, így nincs köztük varrat."""
    x, y, w, h = shape
    top, low = math.ceil(y + radius), math.floor(y + h - radius)
    if low <= top:
        bands = ((y, y + h, (radius, radius)),)
    else:
        bands = ((y, top, (radius, 0)), (top, low, (0, 0)), (low, y + h, (0, radius)))
    for start, end, (above, below) in bands:
        band = rect(x, start, w, end - start)
        if above or below:
            a, b, clip = Graphene.Size(), Graphene.Size(), Gsk.RoundedRect()
            a.init(above, above)
            b.init(below, below)
            clip.init(band, a, a, b, b)
            snap.push_rounded_clip(clip)
        else:
            snap.push_clip(band)
        draw()
        snap.pop()


def _faded(snap, alpha, draw):
    if alpha < 1.0:
        snap.push_opacity(alpha)
    draw()
    if alpha < 1.0:
        snap.pop()
