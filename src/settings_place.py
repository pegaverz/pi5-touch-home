#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Hely és idő (v0.3 / v0.5.1).

Közös egyszerű helykeresőt (place_search.PlaceSearchWidget) használ az Első indítás
varázslóval. A kézi koordináták és a Home Assistant lekérdezés a „Speciális” rész
alatt maradtak meg, alapból összecsukva.
"""
import os
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

import ds  # noqa: E402
import locate  # noqa: E402
import place_search  # noqa: E402
import settings as pth_settings  # noqa: E402


def _coord(v):
    return f"{float(v):.4f}".replace(".", ",")


class PlaceCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._asking = False
        self._spec_open = False
        self.nav = ds.NavStack("root", self._build_root())
        self.nav.add("hely", self._build_place())
        self.nav.add("idozona", self._build_tz())

    def _loc(self):
        loc = self.m.SETTINGS.get("location") or {}
        return (str(loc.get("name", "Budapest")), float(loc.get("lat", 47.4979)),
                float(loc.get("lon", 19.0402)))

    def _tz(self):
        return self.m.SETTINGS.get("timezone", "Europe/Budapest")

    # ------------------------------------------------------------------ gyökér
    def _build_root(self):
        page = ds.Page("Hely és idő")
        self.page = page
        plate = page.section("Most")
        self.date_row = ds.Row("Dátum", value="…")
        self.time_row = ds.Row("Idő", value="…")
        plate.append(self.date_row.widget)
        plate.append(self.time_row.widget)

        plate = page.section("Hely")
        self.loc_row = ds.nav_row("Hely", "…", value="…", on_tap=lambda: self.f.push("hely"))
        plate.append(self.loc_row.widget)

        plate = page.section("A nap ma")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(8))
        top = Gtk.Box(spacing=ds.dp(12))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                        valign=Gtk.Align.CENTER)
        texts.append(ds.label("Nappal", ("ds-row-title",)))
        self.day_sub = ds.label("…", ("ds-row-sub",))
        texts.append(self.day_sub)
        top.append(texts)
        self.day_len = ds.label("…", ("ds-value-big",), xalign=1.0, ellipsize=False,
                                valign=Gtk.Align.CENTER)
        top.append(self.day_len)
        cell.append(top)
        self.day_bar = ds.Progress(24)       # egy szegmens = egy óra, 0–24
        cell.append(self.day_bar.widget)
        scale = Gtk.Box(homogeneous=True)
        for h in (0, 6, 12, 18):
            scale.append(ds.label(f"{h}", ("ds-row-sub",)))
        cell.append(scale)
        plate.append(cell)
        self.rise_row = ds.Row("Napkelte", value="…")
        self.set_row = ds.Row("Napnyugta", value="…")
        plate.append(self.rise_row.widget)
        plate.append(self.set_row.widget)

        plate = page.section("Időzóna")
        self.tz_row = ds.nav_row("Időzóna", "…", value="…", on_tap=lambda: self.f.push("idozona"))
        plate.append(self.tz_row.widget)
        page.note("A napkelte és a napnyugta a kezdőlap égboltszínét, az automatikus témát és a "
                  "24 órás fénysávot is vezérli.")
        return page.widget

    def _refresh_root(self):
        name, lat, lon = self._loc()
        self.loc_row.set_value(name)
        self.loc_row.set_subtitle(f"{_coord(lat)}, {_coord(lon)}")
        tz = self._tz()
        city, desc = locate.tz_label(tz)
        self.tz_row.set_value(city)
        self.tz_row.set_subtitle(f"{tz}, {desc.lower()}" if tz != "UTC" else desc)
        self._clock()
        now = self.m.now()
        rise, sset = self.m.sun_events(now.date())
        if rise and sset:
            self.rise_row.set_value(self.m.hm(rise))
            self.set_row.set_value(self.m.hm(sset))
            mins = (sset - rise).total_seconds() / 60
            self.day_len.set_label(f"{int(mins // 60)} ó {int(mins % 60)} p")
            self.day_sub.set_label(f"{self.m.hm(rise)} és {self.m.hm(sset)} között világos")
            a = rise.hour + rise.minute / 60
            b = sset.hour + sset.minute / 60
            lit = {h for h in range(24) if h + 0.5 > a and h + 0.5 < b}
        else:
            for r in (self.rise_row, self.set_row):
                r.set_value("nincs")
            self.day_len.set_label("–")
            self.day_sub.set_label("Ma nincs napkelte vagy napnyugta ezen a helyen")
            lit = set()
        self.day_bar.set_lit(lit, now.hour)

    def _clock(self):
        n = self.m.now()
        self.date_row.set_value(f"{n.year}. {self.m.HONAPOK[n.month - 1]} {n.day}., "
                                f"{self.m.NAPOK[n.weekday()]}")
        self.time_row.set_value(n.strftime("%H:%M"))

    # ------------------------------------------------------------------ keret-felület
    def on_show(self):
        self._refresh_root()

    def on_sub(self, sub):
        if sub == "hely":
            self.place_search.disarm()
            for e in (self.e_name, self.e_lat, self.e_lon):
                ds.disarm_entry(e)
            self._refresh_place()
        elif sub == "idozona":
            self._refresh_tz()

    def on_leave(self, sub):
        if sub == "hely":
            self.place_search.disarm()
            for e in (self.e_name, self.e_lat, self.e_lon):
                ds.disarm_entry(e)
            self.m.set_osk_visible(False)

    def on_return(self, page):
        if page == "root":
            self._refresh_root()

    def tick(self):
        if self.nav.current() == "root":
            self._clock()

    # ------------------------------------------------------------------ hely (közös kereső + Speciális)
    def _build_place(self):
        page = ds.Page("Hely")
        self.place_page = page
        self.place_search = place_search.PlaceSearchWidget(
            page,
            on_pick=self._on_place_picked,
            on_pick_tz=lambda tz: self.set_timezone(tz, self.place_page.set_status),
            on_status=self.place_page.set_status,
            osk_fn=lambda on: self.m.set_osk_visible(on),
        )

        # Speciális rész: kézi koordináták és Home Assistant (alapból összecsukva)
        spec_plate = page.section("Speciális")
        self.spec_toggle_row = ds.Row(
            "Speciális beállítások",
            "Kézi koordináták és Home Assistant lekérdezés",
            value="Kinyitás",
            on_tap=self._toggle_spec,
        )
        spec_plate.append(self.spec_toggle_row.widget)

        self.spec_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(1))
        self.spec_box.set_visible(False)

        self.ask_ha, self.ask_ha_btn = ds.action_row(
            "Home Assistantból", "…", "Lekérdezés", self._ask_ha)
        self.spec_box.append(self.ask_ha.widget)

        self.e_name = ds.entry("Város vagy hely neve")
        self.e_lat = ds.entry("pl. 47,4979", purpose=Gtk.InputPurpose.NUMBER)
        self.e_lon = ds.entry("pl. 19,0402", purpose=Gtk.InputPurpose.NUMBER)
        self.spec_box.append(ds.entry_cell("Név", self.e_name))
        coords = Gtk.Box(spacing=ds.dp(12), homogeneous=True, css_classes=["ds-cell"])
        for title, e in (("Szélesség", self.e_lat), ("Hosszúság", self.e_lon)):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(8))
            col.append(ds.label(title, ("ds-row-title",)))
            col.append(e)
            coords.append(col)
        self.spec_box.append(coords)
        for e in (self.e_name, self.e_lat, self.e_lon):
            e.connect("activate", lambda *_: self._save_manual())
            ds.tap_only_entry(e, on_tap_osk=lambda on: self.m.set_osk_visible(on))
            page.watch_entry(e)
        acts = Gtk.Box(spacing=ds.dp(8), css_classes=["ds-cell"])
        acts.append(ds.button("Kézi mentés", self._save_manual, kind="primary"))
        self.spec_box.append(acts)
        spec_plate.append(self.spec_box)
        return page.widget

    def _toggle_spec(self):
        self._spec_open = not self._spec_open
        self.spec_box.set_visible(self._spec_open)
        self.spec_toggle_row.set_value("Becsukás" if self._spec_open else "Kinyitás")

    def _refresh_place(self):
        name, lat, lon = self._loc()
        tz = self._tz()
        self.place_search.set_current(name, lat, lon, tz)
        self.e_name.set_text(name)
        self.e_lat.set_text(_coord(lat))
        self.e_lon.set_text(_coord(lon))
        self.ask_ha.set_subtitle(f"Az otthon helye innen: {pth_settings.ha_url(self.m.SETTINGS)}")
        self.place_page.set_status(f"Most: {name}")

    def _save_location(self, name, lat, lon, msg, manual=False):
        loc = {"name": name, "lat": float(lat), "lon": float(lon)}
        if manual:
            loc["manual"] = True
        self.m.SETTINGS["location"] = loc
        pth_settings.save(self.m.SETTINGS)
        self.app._recolor()
        self._refresh_place()
        self.place_page.set_status(msg)
        self._changed()

    def _changed(self):
        """A hely vagy az időzóna megváltozott (akár már a visszalépés után): a látszó lap és a bal sáv is kövesse."""
        self.on_return(self.nav.current())
        self.f.refresh_rail()

    def _on_place_picked(self, name, lat, lon, tz, source):
        msg = f"Hely mentve: {name}" if source == "search" else f"Hely meghatározva: {name}"
        self._save_location(name, lat, lon, msg)
        if tz and tz != self._tz():
            self.set_timezone(tz, self.place_page.set_status)

    def _save_manual(self):
        loc, err = locate.parse_location(self.e_name.get_text(), self.e_lat.get_text(),
                                         self.e_lon.get_text())
        if err:
            self.place_page.set_status(err)
            return
        self.m.set_osk_visible(False)
        self.place_page.scroll.grab_focus()
        self._save_location(loc["name"], loc["lat"], loc["lon"], f"Hely mentve: {loc['name']}", manual=True)

    def _ask_ha(self):
        if self._asking:
            return
        self._asking = True
        self.ask_ha_btn.set_sensitive(False)
        self.place_page.set_busy(True, "Lekérdezés: Home Assistant…")
        url = pth_settings.ha_url(self.m.SETTINGS)

        def done(res):
            self._asking = False
            self.ask_ha_btn.set_sensitive(True)
            if res is None:
                self.place_page.set_busy(False, "A Home Assistant bejelentkezés nélkül nem adta ki; add meg kézzel")
                return
            name, lat, lon, tz = res
            self.place_page.set_busy(False, f"Hely mentve (Home Assistant): {name}")
            self._save_location(name, lat, lon, f"Hely mentve (Home Assistant): {name}")
            if tz and tz != self._tz():
                self.set_timezone(tz, self.place_page.set_status)
        self.f.bg(lambda: locate.by_home_assistant(url), done)

    # ------------------------------------------------------------------ időzóna
    def _build_tz(self):
        page = ds.Page("Időzóna")
        self.tz_page = page
        self.tz_plate = page.section("Gyakori időzónák")
        self.tz_rows = {}
        page.note("A rendszeróra is átáll; a kezdőlap órája és égboltja azonnal követi.")
        return page.widget

    def _refresh_tz(self):
        cur = self._tz()
        zones = list(locate.COMMON_TIMEZONES)
        if cur not in zones:
            zones.insert(0, cur)
        if list(self.tz_rows) != zones:
            self.m.clear(self.tz_plate)
            self.tz_rows = {}
            for z in zones:
                city, desc = locate.tz_label(z)
                rr = ds.RadioRow(city, desc if z == "UTC" else f"{desc}, {z}",
                                 on_tap=lambda zz=z: self.set_timezone(zz, self.tz_page.set_status))
                self.tz_rows[z] = rr
                self.tz_plate.append(rr.widget)
        for z, rr in self.tz_rows.items():
            rr.set_selected(z == cur)

    def set_timezone(self, tz, say):
        """Mentés + rendszer-időzóna a root segéden át."""
        self.m.SETTINGS["timezone"] = tz
        pth_settings.save(self.m.SETTINGS)
        say(f"Időzóna beállítása: {tz}…")
        if self.nav.current() == "idozona":
            self._refresh_tz()
        self._changed()

        def done(rc, _o, err):
            if rc == 0:
                os.environ["TZ"] = tz
                if hasattr(time, "tzset"):
                    time.tzset()
                self.app._tell_bar_look()
                self.app._tick()
                self.app._recolor()
                say(f"Időzóna beállítva: {tz}")
            else:
                e = err.strip().splitlines()
                say("Időzóna mentve, rendszerhiba: " + (e[-1] if e else "nincs jogosultság"))
            if self.nav.current() == "idozona":
                self._refresh_tz()
            self._changed()
        self.m.run_async(self.m.root_cmd("timezone", tz), done, 10)
