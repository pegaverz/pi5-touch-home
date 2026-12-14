#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Hely és idő (v0.3, 2. lépcső B kör).

Egy helyen minden, ami a nap járásához kell: a mostani dátum és idő, a hely (IP alapján vagy
Home Assistantból jóváhagyással, gyorsválasztással, kézzel), a mai napkelte és napnyugta egy
24 szegmenses nappal-sávon (ugyanaz a főzőlap-nyelv, mint a csúszkáké; a kezdőlap fénysávjának
kicsinyített mása), és az időzóna – ez korábban két helyen is szerepelt, most csak itt.

Aloldalak: hely, idozona.
"""
import os
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

import ds  # noqa: E402
import locate  # noqa: E402
import settings as pth_settings  # noqa: E402


def _coord(v):
    return f"{float(v):.4f}".replace(".", ",")


class PlaceCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._proposal = None
        self._asking = False
        self.nav = ds.NavStack("root", self._build_root())
        self.nav.add("hely", self._build_place())
        self.nav.add("idozona", self._build_tz())

    def _test(self):
        return bool(os.environ.get("PTH_TEST"))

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
            for e in (self.e_name, self.e_lat, self.e_lon):
                ds.disarm_entry(e)
            self._refresh_place()
        elif sub == "idozona":
            self._refresh_tz()

    def on_leave(self, sub):
        if sub == "hely":
            for e in (self.e_name, self.e_lat, self.e_lon):
                ds.disarm_entry(e)
            self.m.set_osk_visible(False)
        if self.nav.current() == "root":
            self._refresh_root()

    def tick(self):
        if self.nav.current() == "root":
            self._clock()

    # ------------------------------------------------------------------ hely
    def _build_place(self):
        page = ds.Page("Hely")
        self.place_page = page
        plate = page.section("Lekérdezés jóváhagyással")
        self.ask_ip, self.ask_ip_btn = ds.action_row(
            "IP-cím alapján", "Egy internetes szolgáltatás a nyilvános címből becsüli",
            "Lekérdezés", self._ask_ip)
        self.ask_ha, self.ask_ha_btn = ds.action_row(
            "Home Assistantból", "…", "Lekérdezés", self._ask_ha)
        plate.append(self.ask_ip.widget)
        plate.append(self.ask_ha.widget)
        self.prop_plate = page.section("Javaslat")
        self.prop_row = ds.Row("…", "…")
        self.prop_plate.append(self.prop_row.widget)
        acts = Gtk.Box(spacing=ds.dp(8), css_classes=["ds-cell"])
        acts.append(ds.button("Elvetés", self._prop_drop))
        acts.append(ds.button("Elfogadás", self._prop_take, kind="primary"))
        self.prop_plate.append(acts)
        page.set_section_visible(self.prop_plate, False)

        self.city_plate = page.section("Gyorsválasztás")
        self.city_rows = {}
        for cname, lat, lon in locate.COMMON_CITIES:
            rr = ds.RadioRow(cname, f"{_coord(lat)}, {_coord(lon)}",
                             on_tap=lambda n=cname, a=lat, o=lon: self._pick(n, a, o))
            self.city_rows[cname] = rr
            self.city_plate.append(rr.widget)

        plate = page.section("Kézzel")
        self.e_name = ds.entry("Város vagy hely neve")
        self.e_lat = ds.entry("pl. 47,4979", purpose=Gtk.InputPurpose.NUMBER)
        self.e_lon = ds.entry("pl. 19,0402", purpose=Gtk.InputPurpose.NUMBER)
        plate.append(ds.entry_cell("Név", self.e_name))
        coords = Gtk.Box(spacing=ds.dp(12), homogeneous=True, css_classes=["ds-cell"])
        for title, e in (("Szélesség", self.e_lat), ("Hosszúság", self.e_lon)):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(8))
            col.append(ds.label(title, ("ds-row-title",)))
            col.append(e)
            coords.append(col)
        plate.append(coords)
        for e in (self.e_name, self.e_lat, self.e_lon):
            e.connect("activate", lambda *_: self._save_manual())
            ds.tap_only_entry(e, on_tap_osk=lambda on: self.m.set_osk_visible(on))
            page.watch_entry(e)
        acts = Gtk.Box(spacing=ds.dp(8), margin_top=ds.dp(12))
        acts.append(ds.button("Mentés", self._save_manual, kind="primary"))
        page.content.append(acts)
        return page.widget

    def _refresh_place(self):
        name, lat, lon = self._loc()
        for cname, rr in self.city_rows.items():
            rr.set_selected(cname == name)
        self.e_name.set_text(name)
        self.e_lat.set_text(_coord(lat))
        self.e_lon.set_text(_coord(lon))
        ha = (self.m.SETTINGS.get("home_assistant_url") or locate.DEFAULT_HA).rstrip("/")
        self.ask_ha.set_subtitle(f"Az otthon helye innen: {ha}")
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
        self.f.refresh_rail()

    def _pick(self, name, lat, lon):
        self._save_location(name, lat, lon, f"Hely mentve: {name}")

    def _save_manual(self):
        loc, err = locate.parse_location(self.e_name.get_text(), self.e_lat.get_text(),
                                         self.e_lon.get_text())
        if err:
            self.place_page.set_status(err)
            return
        self.m.set_osk_visible(False)
        self.place_page.scroll.grab_focus()
        self._save_location(loc["name"], loc["lat"], loc["lon"], f"Hely mentve: {loc['name']}", manual=True)

    def _ask(self, work, src):
        if self._asking:
            return
        self._asking = True
        for b in (self.ask_ip_btn, self.ask_ha_btn):
            b.set_sensitive(False)
        self.place_page.set_busy(True, f"Lekérdezés: {src}…")

        def done(res):
            self._asking = False
            for b in (self.ask_ip_btn, self.ask_ha_btn):
                b.set_sensitive(True)
            if res is None:
                self.place_page.set_busy(False, "IP alapján most nem érhető el; válassz vagy add "
                                         "meg kézzel" if src == "IP-cím" else
                                         "A Home Assistant bejelentkezés nélkül nem adta ki; "
                                         "add meg kézzel")
                return
            self.place_page.set_busy(False, "Nézd át a javaslatot")
            self._proposal = (res, src)
            name, lat, lon, tz = res
            self.prop_row.title.set_label(name)
            sub = f"{_coord(lat)}, {_coord(lon)}, forrás: {src}"
            if tz and tz != self._tz():
                sub += f"; időzóna: {tz}"
            self.prop_row.set_subtitle(sub)
            self.place_page.set_section_visible(self.prop_plate, True)
        self.f.bg(work, done)

    def _ask_ip(self):
        self._ask(locate.by_ip, "IP-cím")

    def _ask_ha(self):
        url = self.m.SETTINGS.get("home_assistant_url") or locate.DEFAULT_HA
        self._ask(lambda: locate.by_home_assistant(url), "Home Assistant")

    def _prop_drop(self):
        self._proposal = None
        self.place_page.set_section_visible(self.prop_plate, False)
        self.place_page.set_status("Javaslat elvetve")

    def _prop_take(self):
        if not self._proposal:
            return
        (name, lat, lon, tz), src = self._proposal
        self._prop_drop()
        self._save_location(name, lat, lon, f"Hely mentve ({src}): {name}")
        if tz and tz != self._tz() and tz in locate.COMMON_TIMEZONES:
            self.set_timezone(tz, self.place_page.set_status)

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
        """Mentés + rendszer-időzóna a root segéden át (a régi _set_timezone logikája)."""
        self.m.SETTINGS["timezone"] = tz
        pth_settings.save(self.m.SETTINGS)
        say(f"Időzóna beállítása: {tz}…")
        if self.nav.current() == "idozona":
            self._refresh_tz()

        def done(rc, _o, err):
            if rc == 0:
                os.environ["TZ"] = tz
                if hasattr(time, "tzset"):
                    time.tzset()
                self.app._tick()
                self.app._recolor()
                say(f"Időzóna beállítva: {tz}")
            else:
                e = err.strip().splitlines()
                say("Időzóna mentve, rendszerhiba: " + (e[-1] if e else "nincs jogosultság"))
            if self.nav.current() == "idozona":
                self._refresh_tz()
            self.f.refresh_rail()
        self.m.run_async(self.m.root_cmd("timezone", tz), done, 10)
