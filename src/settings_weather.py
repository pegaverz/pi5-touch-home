#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Szolgáltatások › Home Assistant › Időjárás.

  ha_idojaras         – az óra időjárása: honnan jön, és melyik a kinti hőmérő (ez ugyanaz, mint a Hőmérséklet lapon)
  ha_idojaras_forras  – a forrás: magától, a Home Assistant egyik időjárása, vagy ne mutassa
"""
import ds
import ha_weather as weather
from settings_temps import NONE

SUBPAGES = ("ha_idojaras", "ha_idojaras_forras")
AUTO, HIDDEN = "Automatikus", "Ne mutassa"


def choice_text(w):
    """A „Forrás” sor értéke."""
    if w["choice"] == weather.OFF:
        return HIDDEN
    return next((r["name"] for r in w["rows"] if r["key"] == w["choice"]), AUTO)


class WeatherPages:
    """`pages`: a HomeAssistantPages, tőle jön a pillanatkép és a műveletek célja."""

    def __init__(self, pages):
        self.p = pages
        self.page, self.source_page = ds.Page("Időjárás"), ds.Page("Forrás")
        pages.cat.nav.add("ha_idojaras", self.page.widget)
        pages.cat.nav.add("ha_idojaras_forras", self.source_page.widget)
        self.row = ds.nav_row("Időjárás", "Az óra ege, felirata és hőfoka", value="",
                              on_tap=lambda: pages.f.push("ha_idojaras"))
        plate = self.page.section()
        self.source_row = ds.nav_row("Forrás", " ", value="", on_tap=lambda: pages.f.push("ha_idojaras_forras"))
        self.out_row = ds.nav_row("Kinti hőmérő", "Ha megadod, az órán ennek a hőfoka áll", value="",
                                  on_tap=lambda: pages.f.push("ha_kinti"))
        for row in (self.source_row, self.out_row):
            plate.append(row.widget)
        self.page.note("Az időjárást a Home Assistant adja. Ha nincs benne időjárás, az óra csak az időt és a dátumot mutatja.")
        self._shape, self._radios = None, {}

    def refresh_row(self, snap):
        w = snap["weather"]
        self.row.set_value((HIDDEN if w["choice"] == weather.OFF else w["name"]) if w["rows"] else "")
        self.row.widget.set_sensitive(bool(w["rows"]))

    def show(self, sub):
        self.refresh(sub)
        (self.page if sub == "ha_idojaras" else self.source_page).scroll_top()

    def refresh(self, sub):
        snap = self.p._snap()
        (self._refresh_page if sub == "ha_idojaras" else self._refresh_sources)(snap)

    def _refresh_page(self, snap):
        w, temps = snap["weather"], snap["temps"]
        self.source_row.set_value(choice_text(w))
        self.source_row.set_subtitle(f"Most: {w['name']}" if w["source"] and not w["choice"] else "Melyik időjárást mutassa az óra")
        out = temps["items"].get(temps["outside"])
        self.out_row.set_value(out["full"] if out else NONE)
        self.out_row.widget.set_sensitive(bool(temps["items"]))

    def _refresh_sources(self, snap):
        w = snap["weather"]
        rows = [("", AUTO, "Az otthonod időjárása"), *((r["key"], r["name"], None) for r in w["rows"]), (weather.OFF, HIDDEN, None)]
        if rows != self._shape:
            self._shape = rows
            self.source_page.clear()
            plate = self.source_page.section()
            self._radios = {key: ds.RadioRow(name, sub, on_tap=lambda key=key: self._pick(key)) for key, name, sub in rows}
            for r in self._radios.values():
                plate.append(r.widget)
        self._mark(w["choice"] if w["choice"] in self._radios else "")

    def _mark(self, key):
        for k, r in self._radios.items():
            r.set_selected(k == key)

    def _pick(self, key):
        self._mark(key)
        self.p._ha().set_weather(key)
