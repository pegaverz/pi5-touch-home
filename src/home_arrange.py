#!/usr/bin/env python3
"""Pi5 Touch Home – az Otthon ablak csempéinek rendezése ujjal (home_panel.py).

A csempék a rácsban végig a helyükön maradnak; húzás közben csak a rajzuk tolódik el (Slide.put), ezért
nincs újraelrendezés. Az új sorrend a rendezés végén kerül a rácsba. A mozgást az ablak képkocka-órája
lépteti, és ha minden a helyén van, az óra megáll.
"""
import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Graphene  # noqa: E402

import ds as pth_ds  # noqa: E402

GLIDE_S = 0.07                # ennyi idő alatt teszi meg egy csempe a hátralévő útja kétharmadát
EDGE_DP, EDGE_SPEED_DP = 64, 620      # a lista szélének ekkora sávjában, legfeljebb ennyi dp/s-mal görget


def nearest_cell(cells, x, y):
    """A ponthoz legközelebbi közepű hely sorszáma."""
    return min(range(len(cells)), key=lambda i: math.hypot(cells[i][0] + cells[i][2] / 2 - x,
                                                          cells[i][1] + cells[i][3] / 2 - y))


def moved(order, key, index):
    """A sorrend, ha `key` az `index` helyre kerül; a közbenső elemek egyet lépnek."""
    rest = [k for k in order if k != key]
    return [*rest[:index], key, *rest[index:]]


def edge_speed(y, height, edge, top):
    """A görgetés sebessége az ujj helyén: a szélektől befelé nullára csökken."""
    if y < edge:
        return -top * min(1.0, (edge - y) / edge)
    if y > height - edge:
        return top * min(1.0, (y - height + edge) / edge)
    return 0.0


class Arrange:
    """Egy lap rendezése. `page`: home_panel.Page; `scroll`: a görgethető lista. A helyek a listaablakhoz
    képest értendők, így görgetés közben is az ujj alatt marad a csempe."""

    def __init__(self, page, scroll):
        self.page, self.scroll = page, scroll
        self.order = list(page.keys)
        self.touched = self.reset_wanted = False
        self.held = None                 # a húzott csempe
        self._finger, self._grab = (0.0, 0.0), (0.0, 0.0)
        self._pan = None                 # csempe mellett kezdett húzás: a lista görgetése
        self._off = {k: (0.0, 0.0, 0.0) for k in self.order}
        self._cells, self._last = [], None

    def _measure(self):
        """A helyek a rácsban; a rács sorrendje a rendezés végéig a kiinduló."""
        cells = []
        for t in self.page.views():
            ok, r = t.slide.compute_bounds(self.page.grid)
            if not ok:
                return False
            cells.append((r.get_x(), r.get_y(), r.get_width(), r.get_height()))
        self._cells = cells
        return bool(cells)

    def _in_grid(self, x, y):
        ok, p = self.scroll.compute_point(self.page.grid, Graphene.Point().init(x, y))
        return (p.x, p.y) if ok else (x, y)

    def _home(self, key):
        return self._cells[self.page.keys.index(key)]

    # ------------------------------------------------------------------ az ujj
    def press(self, x, y):
        self._finger, self._pan = (x, y), None
        gx, gy = self._in_grid(x, y)
        i = nearest_cell(self._cells, gx, gy) if self._measure() else None
        cx, cy, cw, ch = self._cells[i] if i is not None else (0, 0, 0, 0)
        if not (cx <= gx < cx + cw and cy <= gy < cy + ch):
            self._pan = (y, self.scroll.get_vadjustment().get_value())
            return
        key = self.order[i]
        hx, hy = self._home(key)[:2]
        dx, dy, _lift = self._off[key]
        self.held, self._grab = key, (gx - hx - dx, gy - hy - dy)
        self.page.tiles[key].slide.insert_before(self.page.grid, None)      # a többi fölött látszik

    def move(self, x, y):
        self._finger = (x, y)
        if self._pan is not None:
            self.scroll.get_vadjustment().set_value(self._pan[1] + self._pan[0] - y)

    def release(self):
        self.held = self._pan = None

    def reset(self, keys):
        """Az alapsorrend; a csempék a helyükre csúsznak."""
        self.reset_wanted = self.touched = False
        self.release()
        have = set(self.order)
        rows = [k for k in keys if k in have]
        self.order = rows + [k for k in self.order if k not in rows]

    # ------------------------------------------------------------------ mozgás
    def step(self, now, animated=True):
        """A következő állás; igaz, amíg bármi mozog. Nyugvó ujjnál nem kell új képkocka."""
        dt = now - self._last if self._last is not None and now - self._last < 0.1 else 1 / 60
        self._last = now
        if not self._cells and not self._measure():
            return False
        busy = False
        if self.held is not None:
            busy = self._autoscroll(dt)
            self._follow()
        k = 1.0 - math.exp(-dt / GLIDE_S) if animated else 1.0
        for i, key in enumerate(self.order):
            hx, hy = self._home(key)[:2]
            x, y, lift = self._off[key]
            if key == self.held:
                goal = (x, y, 1.0)
            else:
                goal = (self._cells[i][0] - hx, self._cells[i][1] - hy, 0.0)
            new = tuple(b if abs(b - a) < tiny else a + (b - a) * k
                        for a, b, tiny in zip((x, y, lift), goal, (0.4, 0.4, 0.02), strict=True))
            self._off[key] = new
            busy = busy or new != goal
            self.page.tiles[key].slide.put(1.0, new[1], new[0], new[2])
        if not busy:
            self._last = None
        return busy

    def _autoscroll(self, dt):
        adj, y = self.scroll.get_vadjustment(), self._finger[1]
        speed = edge_speed(y, self.scroll.get_height(), pth_ds.dp(EDGE_DP), pth_ds.dp(EDGE_SPEED_DP))
        old = adj.get_value()
        if speed:
            adj.set_value(old + speed * dt)
        return adj.get_value() != old

    def _follow(self):
        """A húzott csempe az ujj alatt; ha egy másik hely fölé ér, a többi helyet ad neki."""
        gx, gy = self._in_grid(*self._finger)
        hx, hy, w, h = self._home(self.held)
        x, y = gx - self._grab[0], gy - self._grab[1]
        self._off[self.held] = (x - hx, y - hy, self._off[self.held][2])
        i = nearest_cell(self._cells, x + w / 2, y + h / 2)
        if self.order[i] != self.held:
            self.order = moved(self.order, self.held, i)
            self.touched = True

    def settle(self):
        """A rendezés vége: minden csempe eltolás nélkül."""
        for key in self.page.keys:
            self.page.tiles[key].slide.put(1.0)
