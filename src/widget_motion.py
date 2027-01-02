#!/usr/bin/env python3
"""Pi5 Touch Home – mozgás egy widget kész képe fölött: olcsó, külön rétegek (eső, hó, köd, villámfény).

A nagy kép közben áll. Egy réteg képét a közös képkészítő szál rajzolja (`Studio`), legfeljebb `fps`-szer
másodpercenként. A következő képet mindig az előző tényleges kirajzolása kéri: ami nem látszik, az nem is készül.
A rétegeknek saját idejük van: ha valami miatt állniuk kell, onnan mennek tovább, ahol megálltak.
"""
import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import GLib

from widget_scene import MOVING, SEEN, Job, Scene

EARLY_S = 0.002                  # ennyivel előbb is szólhat az időzítő
T_WRAP = 3600.0                  # az árnyaló ideje ennyinél újraindul, hogy a lebegőpontos szám pontos maradjon
FADE_S = 0.3                     # a késve elkészülő réteg ennyi idő alatt úszik be (ne ugorjon rá)


@dataclass(frozen=True)
class Layer:
    """`scale`: a felbontása a képéhez képest. `pulse(t)` → (erősség 0–1, ennyi mp múlva változik): a réteg képe
    egyszer készül el, és csak az erőssége változik; két felvillanás közt semmi nem fut."""
    scene: Scene
    fps: float = 20
    scale: float = 1.0
    pulse: Callable | None = None


def beat_after(now, period):
    """A következő ütem. Az ütemek a közös órához igazodnak, így több widget rétege egyszerre lép, és egy képkocka elég
    nekik."""
    return (math.floor(now / period) + 1) * period


class Motion:
    """`owner.redraw()`: új képkocka kell. `studio()`: a képkészítő, `pace()`: milyen gyorsan léphet most (1: a saját
    ütemében, 0: áll), `failed()`: egy réteg nem rajzolható ki."""

    def __init__(self, owner, key, studio, pace, failed, frames=None):
        self.owner, self.key, self.studio, self.pace, self.failed = owner, key, studio, pace, failed
        self.frames = frames
        self.layers, self.job = [], None
        self._tex, self._due, self._busy = {}, {}, set()
        self._missed, self._fade = set(), {}    # amelyik nélkül már rajzoltunk, és az átúszása (kezdőidő vagy None)
        self._src = 0
        self._lag, self._stood = 0.0, None      # ennyivel jár a rétegek ideje a valódi mögött, és mióta állnak

    def set(self, layers, values=(), size=(1, 1), k=1.0, rank=MOVING):
        """Mostantól ezek mozognak; ami eddig is, az az új kép elkészültéig a régivel folytatódik."""
        old = set(self.names())
        self.layers, self.job = list(layers), (tuple(values), size, k)
        for name in old - set(self.names()):
            self._forget(name)
        now = time.monotonic()
        for layer in layers:
            self._due[layer.scene.name] = now                # egy álló réteg képe is elavult
            if layer.pulse is not None:
                self._ask(layer, now, rank)
        self.owner.redraw()

    def prime(self, rank, missing=False):
        """Minden (vagy csak a még hiányzó) folyamatos réteg egy képe, kirajzolás nélkül is."""
        now = time.monotonic()
        for layer in self.layers:
            if layer.pulse is None and (not missing or layer.scene.name not in self._tex):
                self._ask(layer, now, rank)

    def hurry(self, rank=SEEN):
        """A hiányzó vagy már úton lévő folyamatos rétegek sürgetése."""
        now, studio = time.monotonic(), self.studio(make=False)
        for layer in self.layers:
            if layer.pulse is not None:
                continue
            name = layer.scene.name
            if name in self._busy and studio is not None and studio.hurry((*self.key, name), rank):
                continue
            if name not in self._tex:
                self._ask(layer, now, rank)

    def rest(self):
        """Innentől álljon, és a következő kirajzoláskor onnan menjen tovább, ahol most tart."""
        self._stood = self._stood or time.monotonic()

    def catch_up(self):
        """Takarásból előkerül: ott tartson, ahol járna."""
        self._stood = None

    def _forget(self, name):
        self._tex.pop(name, None)
        self._due.pop(name, None)
        self._missed.discard(name)
        self._fade.pop(name, None)
        if not self._fade and self.frames is not None:
            self.frames.drop(self._on_fade)
        self._cancel(name)

    def _cancel(self, name):
        self._busy.discard(name)
        studio = self.studio(make=False)
        if studio is not None:
            studio.cancel((*self.key, name))

    def pause(self):
        """Semmi nem készül és nem vár; a képek megmaradnak."""
        for name in list(self._busy):
            self._cancel(name)
        if self._src:
            GLib.source_remove(self._src)
            self._src = 0
        if self._fade:
            self._fade.clear()
            if self.frames is not None:
                self.frames.drop(self._on_fade)

    def stop(self):
        self.pause()
        for layer in self.layers:
            self._forget(layer.scene.name)
        self.layers = []

    def names(self):
        return tuple(layer.scene.name for layer in self.layers)

    def ready(self):
        """Minden folyamatos rétegnek van már képe."""
        return all(layer.scene.name in self._tex for layer in self.layers if layer.pulse is None)

    def settled(self):
        """Nincs úton réteg képe."""
        return not self._busy

    def bytes(self):
        return sum(t.get_width() * t.get_height() * 4 for t in self._tex.values())

    # -------------------------------------------------------------- idő
    def _time(self, now):
        if self._stood is not None:
            if self.pace() <= 0.0:
                return self._stood - self._lag
            self._lag += now - self._stood
            self._stood = None
        return now - self._lag

    # -------------------------------------------------------------- rajz
    def _on_fade(self, now):
        for name, t0 in list(self._fade.items()):
            if t0 is None:
                self._fade[name] = now
            elif now - t0 >= FADE_S:
                del self._fade[name]
        self.owner.redraw()
        return bool(self._fade)

    def _fade_of(self, name):
        if name not in self._fade:
            return 1.0
        t0 = self._fade[name]
        if t0 is None:
            return 0.0
        now = self.frames.now if self.frames is not None else time.monotonic()
        t = max(0.0, min(1.0, (now - t0) / FADE_S))
        return 1.0 - (1.0 - t) ** 3

    def draw(self, snap, place, alpha=1.0, hold=(), fade=None):
        """A rétegek a `place` téglalapba; innen indul a következő képük is. `hold`: még az új alapképre váró rétegek;
        `fade`: ezek veszik át az `alpha`-t (None: mind)."""
        now = time.monotonic()
        if self.pace() <= 0.0:
            self.rest()
        t = self._time(now)
        for layer in self.layers:
            name = layer.scene.name
            if name in hold:
                continue
            tex = self._tex.get(name)
            if tex is None:
                if layer.pulse is None:
                    self._missed.add(name)
                continue
            base = alpha if fade is None or name in fade else 1.0
            power = base * (layer.pulse(t)[0] if layer.pulse is not None else self._fade_of(name))
            if power <= 0.0:
                continue
            if power < 1.0:
                snap.push_opacity(power)
            snap.append_texture(tex, place)
            if power < 1.0:
                snap.pop()
        self._arm(now)

    def _arm(self, now):
        if self._src or not self.layers or self.pace() <= 0.0:
            return
        waits = [max(0.0, self._due[layer.scene.name] - now) for layer in self.layers
                 if layer.scene.name not in self._busy]
        if waits:
            self._src = GLib.timeout_add(max(1, round(min(waits) * 1000)), self._step)

    def _step(self):
        self._src = 0
        pace = self.pace()
        if pace <= 0.0:                          # a következő rajzolás indítja újra
            return False
        now, redraw = time.monotonic(), False
        for layer in self.layers:
            name = layer.scene.name
            if name in self._busy or self._due[name] > now + EARLY_S:
                continue
            if layer.pulse is None:
                self._due[name] = beat_after(now + EARLY_S, 1.0 / (layer.fps * pace))
                self._ask(layer, now)
                continue
            _power, rest = layer.pulse(self._time(now))
            self._due[name] = now + (rest or 1.0 / (layer.fps * pace))
            redraw = True
        if redraw:
            self.owner.redraw()
        else:
            self._arm(now)
        return False

    def _ask(self, layer, now, rank=MOVING):
        values, (w, h), k = self.job
        name = layer.scene.name
        self._busy.add(name)
        self.studio().request((*self.key, name), Job(layer.scene, max(1, round(w * layer.scale)), max(1, round(h * layer.scale)),
                                                     k * layer.scale, values, time=self._time(now) % T_WRAP),
                              lambda tex: self._ready(name, tex), rank)

    def _ready(self, name, tex):
        self._busy.discard(name)
        if name not in self._due:
            return
        if tex is None:
            self.failed()
            return
        late = name not in self._tex and name in self._missed
        self._missed.discard(name)
        self._tex[name] = tex
        if late:
            if self.frames is not None:
                self._fade[name] = None
                self.frames.add(self._on_fade)
            else:
                self._fade[name] = time.monotonic()
        self.owner.redraw()
