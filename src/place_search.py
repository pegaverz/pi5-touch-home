#!/usr/bin/env python3
"""Pi5 Touch Home – közös egyszerű helyválasztó widget (C1).

Az Első indítás varázslója és a Beállítások › Hely és idő közösen használja:
- Felül a kiválasztott hely (jól láthatóan, alapból az időzónából)
- Egy kereső: „Település keresése” (gépelés közben Open-Meteo találatok, offline beépített városok)
- Mellette egyetlen gomb: „Helyem megkeresése” (internetcím alapján, csak koppintásra, azonnal kiválasztja)
- Időzóna egyetlen sorban, koppintásra nyitható (alapból nincs kinyitva)
- A billentyűzet nem takarja a keresőt és a találatokat.
"""
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import ds  # noqa: E402
import locate  # noqa: E402


class PlaceSearchWidget:
    def __init__(self, page, on_pick, on_pick_tz=None, on_status=None, osk_fn=None):
        """on_pick(name, lat, lon, tz, source), on_pick_tz(tz), on_status(msg), osk_fn(on)."""
        self.page = page
        self.on_pick = on_pick
        self.on_pick_tz = on_pick_tz
        self.on_status = on_status or page.set_status
        self.osk_fn = osk_fn
        self._search_src = 0
        self._search_gen = 0
        self._asking_ip = False
        self._tz_open = False
        self._cur_tz = "Europe/Budapest"
        self._tz_rows = {}
        self._build()

    def _build(self):
        # 1. Kiválasztott hely felül + kereső + „Helyem megkeresése” egyetlen tömbben
        plate = self.page.section("Kiválasztott hely")
        self.cur_row = ds.Row("Budapest", "Europe/Budapest", value="Kiválasztva")
        plate.append(self.cur_row.widget)

        search_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                              spacing=ds.dp(10))
        top_row = Gtk.Box(spacing=ds.dp(8))
        self.search_entry = ds.entry("Település keresése")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("changed", self._on_query_changed)
        self.search_entry.connect("activate", lambda *_: self._trigger_search_now())
        top_row.append(self.search_entry)

        self.ip_btn = ds.button("Helyem megkeresése", self._ask_ip, kind="secondary")
        self.ip_btn.set_valign(Gtk.Align.CENTER)
        top_row.append(self.ip_btn)
        search_cell.append(top_row)
        plate.append(search_cell)

        if self.osk_fn is not None:
            ds.tap_only_entry(self.search_entry, on_tap_osk=self.osk_fn)
        else:
            ds.tap_only_entry(self.search_entry)
        self.page.watch_entry(self.search_entry)

        # 2. Találatok közvetlenül a kereső alatt (csak gépeléskor látszik)
        self.results_plate = self.page.section("Találatok")
        self.page.set_section_visible(self.results_plate, False)

        # 3. Időzóna egyetlen sorban, alapból becsukva
        tz_sec = self.page.section("Időzóna")
        self.tz_summary_row = ds.Row("Időzóna", "Módosításhoz koppints rá", value="…",
                                     on_tap=self._toggle_tz_list)
        tz_sec.append(self.tz_summary_row.widget)
        self.tz_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(1))
        self.tz_list_box.set_visible(False)
        tz_sec.append(self.tz_list_box)

    def set_current(self, name, lat, lon, tz):
        self._cur_tz = tz or "Europe/Budapest"
        city, desc = locate.tz_label(self._cur_tz)
        coord_txt = f"{float(lat):.4f}, {float(lon):.4f}".replace(".", ",")
        self.cur_row.title.set_label(str(name or "Budapest"))
        self.cur_row.set_subtitle(coord_txt)
        self.tz_summary_row.set_value(city)
        self.tz_summary_row.set_subtitle(
            f"{self._cur_tz}, {desc.lower()}" if self._cur_tz != "UTC" else desc
        )
        self._refresh_tz_rows()

    def disarm(self):
        ds.disarm_entry(self.search_entry)
        if self._search_src:
            GLib.source_remove(self._search_src)
            self._search_src = 0

    def _toggle_tz_list(self):
        self._tz_open = not self._tz_open
        self.tz_list_box.set_visible(self._tz_open)
        if self._tz_open:
            self._refresh_tz_rows()

    def _refresh_tz_rows(self):
        zones = list(locate.COMMON_TIMEZONES)
        if self._cur_tz and self._cur_tz not in zones:
            zones.insert(0, self._cur_tz)
        if list(self._tz_rows) != zones:
            ds.clear_box(self.tz_list_box)
            self._tz_rows = {}
            for z in zones:
                city, desc = locate.tz_label(z)
                rr = ds.RadioRow(
                    city,
                    desc if z == "UTC" else f"{desc}, {z}",
                    selected=(z == self._cur_tz),
                    on_tap=lambda zz=z: self._pick_tz(zz),
                )
                self._tz_rows[z] = rr
                self.tz_list_box.append(rr.widget)
        for z, rr in self._tz_rows.items():
            rr.set_selected(z == self._cur_tz)

    def _pick_tz(self, tz):
        self._cur_tz = tz
        self._tz_open = False
        self.tz_list_box.set_visible(False)
        city, desc = locate.tz_label(tz)
        self.tz_summary_row.set_value(city)
        self.tz_summary_row.set_subtitle(
            f"{tz}, {desc.lower()}" if tz != "UTC" else desc
        )
        self._refresh_tz_rows()
        if self.on_pick_tz is not None:
            self.on_pick_tz(tz)

    def _on_query_changed(self, _entry):
        if self._search_src:
            GLib.source_remove(self._search_src)
            self._search_src = 0
        q = self.search_entry.get_text().strip()
        if len(q) < 2:
            self._search_gen += 1
            self.page.set_section_visible(self.results_plate, False)
            return
        self._search_src = GLib.timeout_add(300, self._run_search_timer)

    def _run_search_timer(self):
        self._search_src = 0
        self._trigger_search_now()
        return False

    def _trigger_search_now(self):
        q = self.search_entry.get_text().strip()
        if len(q) < 2:
            self.page.set_section_visible(self.results_plate, False)
            return
        self._search_gen += 1
        gen = self._search_gen
        self.page.set_busy(True, "Keresés…")

        def work():
            hits, offline = locate.search_cities(q, limit=5)
            GLib.idle_add(self._show_results, gen, hits, offline, q)
        threading.Thread(target=work, daemon=True).start()

    def _show_results(self, gen, hits, offline, query):
        if gen != self._search_gen:
            return False
        self.page.set_busy(False)
        ds.clear_box(self.results_plate)
        if not hits:
            msg = "Nincs találat" + (" (internet nélkül)" if offline else "")
            self.results_plate.append(ds.Row(msg, f"„{query}”").widget)
            self.page.set_section_visible(self.results_plate, True)
            return False
        for item in hits:
            sub = locate.format_place_subtitle(item)
            if offline:
                sub = (sub + " (beépített)").strip()
            row = ds.Row(
                item["name"],
                sub,
                on_tap=lambda it=item: self._select_item(it),
            )
            self.results_plate.append(row.widget)
        self.page.set_section_visible(self.results_plate, True)
        return False

    def _select_item(self, item):
        self._search_gen += 1
        self.page.set_section_visible(self.results_plate, False)
        if self.osk_fn is not None:
            self.osk_fn(False)
        self.page.scroll.grab_focus()
        tz = item.get("timezone") or self._cur_tz
        self.set_current(item["name"], item["lat"], item["lon"], tz)
        self.on_pick(item["name"], item["lat"], item["lon"], tz, "search")

    def _ask_ip(self):
        if self._asking_ip:
            return
        self._asking_ip = True
        self.ip_btn.set_sensitive(False)
        self.page.set_busy(True, "Hely keresése internetcím alapján…")

        def work():
            res = locate.by_ip()
            GLib.idle_add(self._after_ip, res)
        threading.Thread(target=work, daemon=True).start()

    def _after_ip(self, res):
        self._asking_ip = False
        self.ip_btn.set_sensitive(True)
        if res is None:
            self.page.set_busy(False, "Nem sikerült meghatározni a helyet – keress név alapján")
            return False
        name, lat, lon, tz = res
        self.page.set_busy(False, f"Kiválasztva: {name}")
        self.page.set_section_visible(self.results_plate, False)
        use_tz = tz if tz else self._cur_tz
        self.set_current(name, lat, lon, use_tz)
        self.on_pick(name, lat, lon, use_tz, "ip")
        return False
