#!/usr/bin/env python3
"""Pi5 Touch Home – az ablakok kisebb mérete (a fejléc ▢ gombja, duplakopp, lehúzás a fejlécnél).

A kisebb méretet a labwc tárolja ablakonként, innen kapja vissza az ablak, amikor már nem teljes méretű. A `config.sh`
ablakszabálya nyitáskor a `pth-small` régiót adja meg neki, a billentyűzet pedig régióba, a szélre húzás félre teszi az
ablakot, ezek nem írják felül. Így a gombhoz nem kell program, és a gazda saját mérete megmarad.

Amit a labwc nem tud, azt itt, a kisebb méretre váltás után pótoljuk. Ha a tárolt méret szinte teljes (a gazda ekkorára
húzta, vagy az ablak még a szabály előtt nyílt), a `pth-small` lép a helyére; ha az app legkisebb mérete miatt az első
alkalommal kilógna, középre kerül. A félre vagy negyedbe tett ablak a gazda választása, ahhoz nem nyúlunk. A saját
fejlécű appok (GNOME) maguk váltanak, ott a labwc a legutóbbi régiót vagy felet adná vissza: azokat ki is vesszük belőle.
Ablakesemény nélkül itt semmi nem fut.
"""
import threading
import time

import event_log as pth_event_log
import toplevels as pth_toplevels
import waybar_nav as pth_waybar_nav

# A pth-small régió (config.sh, rc.xml): a munkaterület ekkora része, középen
EDGE, SHARE = 0.17, 0.66
NEAR_FULL = 0.9
CSD_SHADOW = 122        # a saját fejlécű GTK-appok árnyéka; a kompozitor ezzel együtt méri a kis ablakot
KEY_FREE, KEY_SMALL, KEY_CENTER = "u", "s", "c"
STEP_S = 0.03           # ilyen sűrűn nézzük, átrajzolta-e már magát az app,
WAIT_S = 0.8            # és legfeljebb eddig


def outer_size(size, bar_h, csd):
    """A mért méretből az ablak helye a képernyőn: a labwc fejléce hozzáadódik, a saját árnyék lejön."""
    w, h = size
    return (w - CSD_SHADOW, h - CSD_SHADOW) if csd else (w, h + bar_h)


def fix_for(outer, work, first):
    """Mit kell tenni a most kisebbre váltott ablakkal: KEY_SMALL, KEY_CENTER vagy None. `first`: a nyitás óta először
    kisebb, tehát még a régió bal felső sarkánál áll."""
    if all(o >= NEAR_FULL * w for o, w in zip(outer, work, strict=True)):
        return KEY_SMALL
    if first and any(o > (1 - EDGE) * w for o, w in zip(outer, work, strict=True)):
        return KEY_CENTER
    return None


def is_tiled_size(size, work, bar_h):
    """A labwc fejlécével rajzolt ablak mért mérete fél (szélre tett) vagy negyed (sarokba tett) helyé-e."""
    return abs(size[0] - work[0] / 2) <= 4 and any(abs(size[1] + bar_h - part) <= 4 for part in (work[1], work[1] / 2))


def settled_size(ident, old=None, wide=0):
    """Az ablak mérete, amikor az app már átrajzolta magát (kétszer ugyanaz, nem az `old`, és legalább `wide` széles), vagy
    ami WAIT_S után van."""
    end, last = time.monotonic() + WAIT_S, None
    while True:
        time.sleep(STEP_S)
        size = pth_toplevels.query_toplevel_size(identifier=ident, timeout=0.6)
        if time.monotonic() >= end or (size and size == last != old and size[0] >= wide):
            return size
        last = size


class SmallWindows:
    def __init__(self, geometry, busy, on_settled=None):
        """`geometry()`: (szélesség, a sáv fölötti magasság, fejléc); `busy()`: a billentyűzet épp méretezi az ablakot;
        `on_settled(azonosító, teljes méretű-e)`: háttérszálból, amikor az ablak az új méretén megállapodott."""
        self.geometry, self.busy, self.on_settled = geometry, busy, on_settled or (lambda *_a: None)
        self._lock = threading.Lock()
        self._work = None
        self._max = {}          # azonosító -> teljes méretű-e
        self._full = {}         # azonosító -> a teljes méretű ablak mért mérete
        self._small = {}        # azonosító -> a kis ablak legutóbbi mért mérete
        self._seen = set()      # a nyitásuk óta voltak már kisebbek

    def on_windows(self, wins):
        """Az ablakfigyelő hívja; az átváltott ablakkal szál foglalkozik."""
        now = {w["identifier"]: w for w in wins or () if w.get("identifier")
               and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
               and not pth_toplevels.is_android_app_id(w.get("app_id"))}
        grown, shrunk = [], []
        with self._lock:
            before, self._max = self._max, {i: bool(w.get("maximized")) for i, w in now.items()}
            for sizes in (self._full, self._small):
                for ident in [i for i in sizes if i not in now]:
                    del sizes[ident]
            self._seen &= now.keys()
            for ident, full in self._max.items():
                if full and not before.get(ident):
                    grown.append(ident)
                elif before.get(ident) and not full and not now[ident].get("fullscreen"):
                    shrunk.append(ident)
        if grown or shrunk or now:
            geom = self.geometry()
            with self._lock:
                self._work = geom
        else:
            geom = None
        for ident in grown:
            threading.Thread(target=self._grown, args=(ident, geom), daemon=True).start()
        for ident in shrunk:
            threading.Thread(target=self._shrunk, args=(ident, geom), daemon=True).start()

    def _grown(self, ident, geom):
        wide = NEAR_FULL * geom[0]                  # félről jőve a fele még nem az
        with self._lock:
            old_small = self._small.get(ident)
        size = settled_size(ident, old_small, wide)
        with self._lock:
            if size and size[0] >= wide and self._max.get(ident):
                self._full[ident] = size
        self.on_settled(ident, True)

    def own_header(self, ident, geom=None):
        """A saját fejlécű app teljes méretben a labwc fejlécének helyét is kitölti."""
        with self._lock:
            g = geom if geom is not None else self._work
            full = self._full.get(ident)
        if g is None:
            g = self.geometry()
        _w, work_h, bar_h = g
        return full is not None and full[1] > work_h - bar_h / 2

    def _shrunk(self, ident, geom):
        size = self._fit(ident, geom)
        if size:
            with self._lock:
                self._small[ident] = size
        self.on_settled(ident, False)

    def _fit(self, ident, geom):
        """A most kisebbre váltott ablak rendbe tétele; a megállapodott mérete, vagy None."""
        with self._lock:
            first, old = ident not in self._seen, self._full.get(ident)
        for turn in range(2):       # a visszaállított kis méretnél is lehet nagyobb az app legkisebb mérete
            size = settled_size(ident, old)
            if self.busy() or pth_waybar_nav.read_osk_state().get("open"):
                return None         # nem a gazda váltott kisebbre
            own = self.own_header(ident, geom)
            if size and not own and is_tiled_size(size, geom[:2], geom[2]):
                return size         # félre vagy negyedbe tette
            if turn == 0 and own and self._press(ident, KEY_FREE):
                size = settled_size(ident)
            work_w, work_h, bar_h = geom
            with self._lock:
                if not size or self._max.get(ident, True):
                    return None
                self._seen.add(ident)
            key = fix_for(outer_size(size, bar_h, self.own_header(ident, geom)), (work_w, work_h), first)
            if key is None or not self._press(ident, key) or key == KEY_CENTER:
                return size
            pth_event_log.log_event("win", "small", "small_window", w=size[0], h=size[1])
            first, old = True, size
        return size

    @staticmethod
    def _press(ident, key):
        """A billentyűparancs mindig az épp aktív ablakra hat, ezért csak akkor megy ki, ha az a miénk."""
        act = pth_toplevels.active_window(pth_toplevels.list_windows())
        if not act or act.get("identifier") != ident or act.get("maximized"):
            return False
        pth_toplevels.press_key(key)
        return True
