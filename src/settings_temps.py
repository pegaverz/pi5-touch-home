#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Szolgáltatások › Home Assistant › Hőmérséklet.

  ha_homerok  – a ház hőmérői, a szobák sorrendjében: melyik legyen az Otthon ablak hőmérséklet-oldalán
  ha_kinti    – a kinti hőmérő: az oldal fejlécébe és az órára kerül, a skálára nem; az Időjárás lapról is nyílik
"""
import ds
import ha_text

SUBPAGES = ("ha_homerok", "ha_kinti")
NONE = "Nincs megadva"


def reading(r, unit):
    return "Most nincs értéke" if r["value"] is None else f"{ha_text.hu(r['value'])} {unit}"


class ThermometerPages:
    """`pages`: a HomeAssistantPages, tőle jön a pillanatkép és a műveletek célja."""

    def __init__(self, pages):
        self.p = pages
        self.list_page, self.out_page = ds.Page("Hőmérséklet"), ds.Page("Kinti hőmérő")
        self._shape = self._out_shape = None
        self._rows, self._radios = {}, {}
        pages.cat.nav.add("ha_homerok", self.list_page.widget)
        pages.cat.nav.add("ha_kinti", self.out_page.widget)
        self.row = ds.nav_row("Hőmérséklet", "Melyik hőmérők legyenek az Otthon ablak hőmérséklet-oldalán", value="",
                              on_tap=lambda: pages.f.push("ha_homerok"))

    def refresh_row(self, snap):
        temps = snap.get("temps") or {"items": {}, "page": []}
        self.row.set_value(f"{len(temps['page'])} hőmérő" if temps["page"] else "")
        self.row.widget.set_sensitive(bool(temps["items"]))

    def show(self, sub):
        self.refresh(sub)
        (self.list_page if sub == "ha_homerok" else self.out_page).scroll_top()

    def refresh(self, sub):
        snap = self.p._snap()
        temps = snap.get("temps")
        if temps is not None:
            (self._refresh_list if sub == "ha_homerok" else self._refresh_outside)(temps)

    def _refresh_list(self, temps):
        """A kizárt szobák hőmérői kimaradnak: azok az oldalon sem látszanak."""
        shape = [(r["id"], r["full"]) for r in temps["items"].values() if not r["off"]]
        if shape != self._shape:
            self._shape, self._rows = shape, {}
            self.list_page.clear()
            self.out_row = ds.nav_row("Kinti hőmérő", "Az oldal fejlécébe és az órára kerül", value="",
                                      on_tap=lambda: self.p.f.push("ha_kinti"))
            self.list_page.section().append(self.out_row.widget)
            plate = self.list_page.section("Az oldalon") if shape else None
            for eid, name in shape:
                row = self._rows[eid] = ds.SwitchRow(
                    name, " ", on_toggle=lambda on, eid=eid: self.p._ha().set_thermometer(eid, on))
                plate.append(row.widget)
            self.list_page.note("Alapból szobánként egy hőmérő látszik: amelyiket a Home Assistantban a szobához "
                                "megadtad, különben az első. A gépek saját hőmérője alapból kimarad.")
        out = temps["items"].get(temps["outside"])
        self.out_row.set_value(out["full"] if out else NONE)
        for eid, row in self._rows.items():
            r = temps["items"][eid]
            row.set_subtitle("Ez a kinti hőmérő" if r["outside"] else reading(r, temps["unit"]))
            row.widget.set_sensitive(not r["outside"])
            row.set_active(r["on"])

    def _refresh_outside(self, temps):
        rows = [("", NONE), *((r["id"], r["full"]) for r in temps["items"].values())]
        if rows != self._out_shape:
            self._out_shape = rows
            self.out_page.clear()
            plate = self.out_page.section()
            self._radios = {eid: ds.RadioRow(name, " " if eid else None, on_tap=lambda eid=eid: self._pick(eid))
                            for eid, name in rows}
            for r in self._radios.values():
                plate.append(r.widget)
            self.out_page.note("Ennek a hőfoka áll a hőmérséklet-oldal fejlécében és az órán. Ha nincs megadva, az időjárásé.")
        for eid, r in temps["items"].items():
            self._radios[eid].set_subtitle(reading(r, temps["unit"]))
        self._mark(temps["outside"] or "")

    def _mark(self, eid):
        for k, r in self._radios.items():
            r.set_selected(k == eid)

    def _pick(self, eid):
        self._mark(eid)
        self.p._ha().set_outside(eid)
