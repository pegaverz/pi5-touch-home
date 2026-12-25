#!/usr/bin/env python3
"""Pi5 Touch Home – mozgás egy widget kész képe fölött: olcsó, külön rétegek (eső, hó, köd, villámfény).

A nagy kép közben áll. Egy réteg képét a közös képkészítő szál rajzolja (`Studio`), legfeljebb `fps`-szer
másodpercenként. A következő képet mindig az előző tényleges kirajzolása kéri: ha a Kezdőlapot app vagy képkeret
takarja, vagy alszik a kijelző, a kompozitor nem ad képkockát, és a mozgás magától megáll.
"""
import time
from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import GLib

from widget_scene import Job, Scene

T_WRAP = 3600.0                  # az árnyaló ideje ennyinél újraindul, hogy a lebegőpontos szám pontos maradjon


@dataclass(frozen=True)
class Layer:
    """`scale`: a felbontása a képéhez képest. `pulse(t)` → (erősség 0–1, ennyi mp múlva változik): a réteg képe
    egyszer készül el, és csak az erőssége változik; két felvillanás közt semmi nem fut."""
    scene: Scene
    fps: float = 20
    scale: float = 1.0
    pulse: Callable | None = None


class Motion:
    """`host`: a widget, amelyen a rétegek vannak. `studio()`: a képkészítő, `free()`: mozoghat-e most, `failed()`:
    egy réteg nem rajzolható ki."""

    def __init__(self, host, key, studio, free, failed):
        self.host, self.key, self.studio, self.free, self.failed = host, key, studio, free, failed
        self.layers, self.job = [], None
        self._tex, self._due, self._busy = {}, {}, set()
        self._src = 0

    def set(self, layers, values=(), size=(1, 1), k=1.0):
        """Mostantól ezek mozognak; ami eddig is, az az új kép elkészültéig a régivel folytatódik."""
        old = {layer.scene.name for layer in self.layers}
        self.layers, self.job = list(layers), (tuple(values), size, k)
        names = {layer.scene.name for layer in layers}
        for name in old - names:
            self._forget(name)
        now = time.monotonic()
        for layer in layers:
            self._due[layer.scene.name] = now                # egy álló réteg képe is elavult
            if layer.pulse is not None:
                self._ask(layer, now)
        self.host.queue_draw()

    def _forget(self, name):
        self._tex.pop(name, None)
        self._due.pop(name, None)
        self._busy.discard(name)
        studio = self.studio(make=False)
        if studio is not None:
            studio.cancel((*self.key, name))

    def stop(self):
        for layer in self.layers:
            self._forget(layer.scene.name)
        self.layers = []
        if self._src:
            GLib.source_remove(self._src)
            self._src = 0

    # -------------------------------------------------------------- rajz
    def draw(self, snap, place, alpha=1.0):
        """A rétegek a `place` téglalapba; innen indul a következő képük is."""
        now = time.monotonic()
        for layer in self.layers:
            tex = self._tex.get(layer.scene.name)
            power = alpha * (layer.pulse(now)[0] if layer.pulse is not None else 1.0)
            if tex is None or power <= 0.0:
                continue
            if power < 1.0:
                snap.push_opacity(power)
            snap.append_texture(tex, place)
            if power < 1.0:
                snap.pop()
        self._arm(now)

    def _arm(self, now):
        if self._src or not self.layers or not self.free():
            return
        waits = [max(0.0, self._due[layer.scene.name] - now) for layer in self.layers
                 if layer.scene.name not in self._busy]
        if waits:
            self._src = GLib.timeout_add(max(1, round(min(waits) * 1000)), self._step)

    def _step(self):
        self._src = 0
        if not self.free():                      # a következő rajzolás indítja újra
            return False
        now, redraw = time.monotonic(), False
        for layer in self.layers:
            name = layer.scene.name
            if name in self._busy or self._due[name] > now + 0.002:
                continue
            if layer.pulse is None:
                self._due[name] = max(self._due[name] + 1.0 / layer.fps, now)
                self._ask(layer, now)
                continue
            _power, rest = layer.pulse(now)
            self._due[name] = now + (rest or 1.0 / layer.fps)
            redraw = True
        if redraw:
            self.host.queue_draw()
        else:
            self._arm(now)
        return False

    def _ask(self, layer, now):
        values, (w, h), k = self.job
        name = layer.scene.name
        self._busy.add(name)
        self.studio().request((*self.key, name), Job(layer.scene, max(1, round(w * layer.scale)), max(1, round(h * layer.scale)),
                                                     k * layer.scale, values, time=now % T_WRAP), lambda tex: self._ready(name, tex))

    def _ready(self, name, tex):
        self._busy.discard(name)
        if name not in self._due:
            return
        if tex is None:
            self.failed()
            return
        self._tex[name] = tex
        self.host.queue_draw()
