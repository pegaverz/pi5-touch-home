#!/usr/bin/env python3
"""Pi5 Touch Home – navigáció Gombokkal vagy Gesztusokkal (Beállítások › Megjelenés › Navigációs sáv).

Gesztusoknál a Vissza, a Kezdőlap és az Appváltó gombja nincs a sávon, a helyét az appok kapják. A mozdulatok mindkét
módban ugyanúgy működnek. Érintőképernyő nélkül a gombok maradnak (vagy maguktól visszajönnek): a mentett választás
megmarad, csak nem lép életbe. A tartalék sávon (waybar) mindig vannak gombok."""
import os

import design as pth_design
import event_log as pth_event_log
import settings as pth_settings

HOW = "Alulról felhúzva a Kezdőlap, megállva az Appváltó, a bal vagy jobb szélről befelé húzva a Vissza."
TOLD_MS = 7000
HINTS = {
    "buttons": "A Vissza, a Kezdőlap és az Appváltó gombja az alsó sávon van. A mozdulatok így is működnek. " + HOW,
    "gestures": HOW + " A gombjaik nincsenek a sávon.",
    "no_touch": "A Gesztusokhoz érintőképernyő kell, és most nem található. Amíg nincs, a gombok maradnak a sávon.",
}


def gestures(cfg, touch):
    """Gombok nélküli-e most a sáv."""
    return bool(touch) and pth_design.nav_mode(cfg) == "gestures"


def touch_present(display=None):
    """Van-e érintőképernyő a kompozitor szerint."""
    if os.environ.get("PTH_TEST_TOUCH"):
        return os.environ["PTH_TEST_TOUCH"] == "1"
    from gi.repository import Gdk
    display = display or Gdk.Display.get_default()
    seat = display.get_default_seat() if display is not None else None
    return seat is not None and bool(seat.get_capabilities() & Gdk.SeatCapabilities.TOUCH)


def hint(cfg, touch):
    return HINTS["no_touch" if not touch else pth_design.nav_mode(cfg)]


def place_choices(cfg, touch, ha):
    """A sáv másik választója: a gombok oldala, Gesztusoknál az okosotthon gombjáé; None, ha nincs miről dönteni."""
    if not gestures(cfg, touch):
        return pth_design.BAR_LAYOUTS
    return pth_design.BAR_HA_PLACES if ha else None


class NavMode:
    """A Kezdőlap oldala: a választás, az érintőképernyő figyelése, és aki a változásról tudni akar (`listeners`)."""

    def __init__(self, app):
        self.app = app
        self.touch, self.listeners = True, []

    def start(self):
        """Az ablakrendszerrel együtt: innentől az érintőképernyő jövetele és távozása is számít, eseményből."""
        from gi.repository import Gdk
        self.touch = touch_present()
        display = Gdk.Display.get_default()
        seat = display.get_default_seat() if display is not None else None
        if seat is not None:
            for signal in ("device-added", "device-removed"):
                seat.connect(signal, lambda *_a: self._seat_changed())

    def _seat_changed(self):
        now = touch_present()
        if now != self.touch:
            self.touch = now
            pth_event_log.log_event("ui", "nav_mode", "nav_mode", touch=now, gestures=self.on)
            self.changed()

    @property
    def on(self):
        """Gesztusok módban vagyunk-e."""
        return gestures(self.app.settings_dict(), self.touch)

    def choose(self, key):
        """A választó: azonnal vált. A mozdulatokat az első bekapcsoláskor egyszer üzenet is elmondja."""
        cfg = self.app.settings_dict()
        disp = cfg.setdefault("display", {})
        if key == "gestures" and not self.touch:
            return False
        disp["nav_mode"] = key
        tell = key == "gestures" and not disp.get("nav_told")
        if tell:
            disp["nav_told"] = True
        pth_settings.save(cfg)
        pth_event_log.log_event("ui", "nav_mode", "nav_mode", mode=key)
        self.changed()
        if tell:
            self.app.show_toast(HOW, ms=TOLD_MS)
        return True

    def changed(self):
        self.app.apply_nav_align()
        edges = getattr(self.app, "fullscreen_edge", None)
        if edges is not None:               # az egér két szélső csíkja csak Gesztusoknál van
            edges.sync()
        for fn in self.listeners:
            fn()
