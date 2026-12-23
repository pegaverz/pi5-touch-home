#!/usr/bin/env python3
"""Pi5 Touch Home – a Beállítások › Megjelenés oldal „Képkeret” része."""
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import ds  # noqa: E402
import photo_frame as pth_frame  # noqa: E402
import settings as pth_settings  # noqa: E402

ANIMATION_NAMES = {"mixed": "Vegyes", "fade": "Áttűnés", "zoom": "Lassú nagyítás", "slide": "Csúszás"}


def interval_label(sec):
    return f"{sec} mp" if sec < 60 else f"{sec // 60} perc"


def photo_place(count):
    """Honnan jönnek a képek; üres mappánál azt is, hogy addig mi látszik."""
    place = " › ".join((pth_settings.LIBRARY_NAME, "Képek", pth_frame.FRAME_FOLDER))
    return f"{place} – üres, ezért a beépített háttérképek mennek" if count == 0 else place


class PhotoFrameSection:
    """Azonnal mentő beállítássorok; a figyelő idejét is rögtön átállítja."""

    def __init__(self, frame, page):
        self.app = frame.app
        self.m = frame.m
        self.page = page
        plate = page.section("Képkeret")
        self.enabled = ds.SwitchRow(
            "Képkeret", "Ha nem használod a gépet, a fotóidat mutatja",
            on_toggle=lambda on: self._save("enabled", bool(on),
                                            "Képkeret bekapcsolva" if on else "Képkeret kikapcsolva"))
        plate.append(self.enabled.widget)
        self.home = self._choice(
            plate, "Indulás a Kezdőlapon", "home_minutes",
            [(m, f"{m} perc") for m in pth_settings.FRAME_HOME_MINUTES],
            "Megnyitott appnál 15 perc után indul, lejátszás közben nem.")
        self.interval = self._choice(
            plate, "Képváltás", "interval_s",
            [(s, interval_label(s)) for s in pth_settings.FRAME_INTERVALS_S])
        self.animation = self._choice(
            plate, "Animáció", "animation",
            [(k, ANIMATION_NAMES[k]) for k in pth_settings.FRAME_ANIMATIONS])
        self.clock = ds.SwitchRow(
            "Óra és időjárás", "Nagy óra, dátum és hőfok a képeken",
            on_toggle=lambda on: self._save("clock", bool(on), "Óra és időjárás " + (
                "bekapcsolva" if on else "kikapcsolva")))
        plate.append(self.clock.widget)
        self.library = pth_frame.PhotoLibrary()
        self._counting = False
        self.source = ds.Row("Képek helye", photo_place(None), value="")
        plate.append(self.source.widget)
        row, _btn = ds.action_row(
            "Kipróbálás", "Azonnal elindul, érintésre eltűnik", "Kipróbálás", self.app.start_photo_frame)
        plate.append(row.widget)

    def _choice(self, plate, title, key, options, note=None):
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        cell.append(ds.label(title, ("ds-row-title",), ellipsize=False))
        names = dict(options)
        choice = ds.Choice(options, on_select=lambda v: self._save(key, v, f"{title}: {names[v]}"),
                           homogeneous=key != "animation")
        cell.append(choice.widget)
        if note:
            cell.append(ds.text(note, ("ds-row-sub",)))
        plate.append(cell)
        return choice

    def _save(self, key, value, status):
        cfg = self.m.SETTINGS.setdefault("photo_frame", dict(pth_settings.PHOTO_FRAME_DEFAULTS))
        cfg[key] = value
        pth_settings.save(self.m.SETTINGS)
        if key in ("enabled", "home_minutes") and self.app.photo_frame is not None:
            self.app.photo_frame.start_watching()
        self.page.set_status(status)

    def refresh_count(self):
        """A képek megszámolása háttérszálon (sok ezer fotónál se akadjon meg a felület)."""
        if self._counting:
            return
        self._counting = True

        def work():
            try:
                n = self.library.count()
            finally:
                self._counting = False
            GLib.idle_add(show, n)

        def show(n):
            self.source.set_subtitle(photo_place(n))
            self.source.set_value(f"{n} kép")
            return False

        threading.Thread(target=work, daemon=True).start()

    def refresh(self):
        self.refresh_count()
        cfg = dict(pth_settings.PHOTO_FRAME_DEFAULTS, **(self.m.SETTINGS.get("photo_frame") or {}))
        self.enabled.set_active(cfg["enabled"])
        self.clock.set_active(cfg["clock"])
        self.home.set_selected(cfg["home_minutes"])
        self.interval.set_selected(cfg["interval_s"])
        self.animation.set_selected(cfg["animation"])
