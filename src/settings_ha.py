#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Szolgáltatások › Home Assistant.

  ha           – cím, kulcs (beillesztés a vágólapról / törlés), állapotsor
  ha_eszkozok  – szobánként az eszközök: csillag (Kedvencek) és látszik / nem látszik; a szoba címsorában
                 az egész szoba kapcsolója; a végén az alapból rejtett, de kapcsolható eszközök
  ha_szoba     – a kijelző szobája: a Kedvencek alapsorrendjében elöl áll
  a hőmérők lapjai: settings_temps.py, az időjárásé: settings_weather.py

A kulcs képernyőre, naplóba, állapotsorba nem kerül. A lista Gtk.ListView: csak a látható sorok
készülnek el, így több száz eszköznél is azonnal nyílik.
"""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, GObject, Gtk  # noqa: E402

import design  # noqa: E402
import ds  # noqa: E402
import ha_cameras  # noqa: E402
import ha_model  # noqa: E402
import ha_service  # noqa: E402
import ha_store  # noqa: E402
import settings as pth_settings  # noqa: E402
import settings_temps  # noqa: E402
import settings_weather  # noqa: E402

REASONS = {
    "address": "Rossz cím",
    "name": "Rossz cím: ilyen nevű gép most nem található a hálózaton",
    "unreachable": "Nem elérhető: ezen a címen semmi nem válaszol",
    "not_ha": "Rossz cím: itt nem a Home Assistant válaszol",
    "tls": "A cím tanúsítványa nem megbízható",
    "refused": "A Home Assistant kitiltotta ezt a gépet",
    "closed": "Megszakadt a kapcsolat, újracsatlakozás…",
    "auth": "Rossz kulcs: a Home Assistant nem fogadta el",
}
SUBPAGES = ("ha", "ha_eszkozok", "ha_szoba", *settings_temps.SUBPAGES, *settings_weather.SUBPAGES)
NO_ROOM = "Nincs megadva"


def status_text(snap, has_token):
    """Az állapotsor szövege."""
    st = snap["status"]
    if st == "off":
        return "Még nincs kulcs: illeszd be a Home Assistantból" if not has_token else "Leállítva"
    if st == "connecting":
        return "Kapcsolódás…"
    if st == "connected":
        c = snap["counts"]
        return f"Kapcsolódva, {c['rooms']} szoba, {c['devices']} eszköz"
    return REASONS.get(snap["reason"], REASONS["closed"])


def short_status(snap):
    """A Szolgáltatások lap sorának jobb oldala."""
    return {"off": "Nincs kulcs", "connecting": "Kapcsolódás…",
            "connected": "Kapcsolódva", "auth_failed": "Rossz kulcs"}.get(snap["status"], "Nincs kapcsolat")


class _DeviceRow:
    """Egy újrahasznosított listasor: szakaszcím vagy eszköz."""

    def __init__(self, page):
        self.page = page
        self.key = None
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.head = ds.label("", ("ds-section",), hexpand=True)
        self.room_switch = Gtk.Switch(css_classes=["ds-switch"], can_target=False, can_focus=False,
                                      valign=Gtk.Align.CENTER)
        box = Gtk.Box()
        box.append(self.head)
        box.append(self.room_switch)
        self.head_btn = Gtk.Button(css_classes=["ds-row", "ds-room-head"], child=box)
        self.head_btn.connect("clicked", lambda *_: self.page.toggle_room(self))
        self.star = ds.Icon("star")
        self.star_btn = Gtk.Button(css_classes=["ds-star"], child=self.star.widget)
        self.star_btn.connect("clicked", lambda *_: self.page.toggle_star(self))
        self.move_box = Gtk.Box(spacing=ds.dp(6), valign=Gtk.Align.FILL, css_classes=["ds-side", "ds-cam-order"])
        self.up_btn = ds.button("↑", lambda *_: self.page.move_camera(self, -1))
        self.dn_btn = ds.button("↓", lambda *_: self.page.move_camera(self, 1))
        for b in (self.up_btn, self.dn_btn):
            b.add_css_class("is-square")
            b.set_valign(Gtk.Align.CENTER)
            self.move_box.append(b)
        self.move_box.set_visible(False)
        self.switch = Gtk.Switch(css_classes=["ds-switch"], can_target=False, can_focus=False,
                                 valign=Gtk.Align.CENTER)
        # A csillag és a kamerasorrend nyilai a sorgomb mellett vannak, nem benne (lásd ds.split_row)
        self.row = ds.Row("", " ", on_tap=lambda: self.page.toggle_visible(self), trailing=self.switch)
        self.row.widget.set_hexpand(True)
        self.line = Gtk.Box(css_classes=["ds-line"])
        self.line.append(self.star_btn)
        self.line.append(self.row.widget)
        self.line.append(self.move_box)
        self.widget.append(self.head_btn)
        self.widget.append(self.line)

    def bind(self, item):
        self.key = item["key"]
        head = "room" not in item
        self.head_btn.set_visible(head)
        self.line.set_visible(not head)
        if head:
            self.head.set_label(item["name"])
            ds.set_class(self.head_btn, "is-first", item["first"])
            has_sw = item["area"] is not None or item.get("cameras_head", False)
            self.head_btn.set_can_target(has_sw)
            self.room_switch.set_visible(has_sw)
            if self.room_switch.get_active() == item["off"]:
                self.room_switch.set_active(not item["off"])
            self.head.set_opacity(0.55 if item["off"] else 1.0)
            return
        is_cam = bool(item.get("is_camera"))
        self.star_btn.set_visible(not is_cam)
        self.move_box.set_visible(is_cam and item.get("cam_count", 0) > 1)
        if is_cam:
            self.up_btn.set_sensitive(not item["first"])
            self.dn_btn.set_sensitive(not item["last"])
        self.row.title.set_label(item["name"])
        self.row.set_subtitle(item["sub"])
        ds.set_class(self.line, "is-first", item["first"])
        ds.set_class(self.line, "is-last", item["last"])
        ds.set_class(self.line, "is-cam-row", is_cam)
        self.paint(item)

    def paint(self, item):
        is_cam = bool(item.get("is_camera"))
        if is_cam:
            self.line.set_opacity(0.5 if item.get("group_off") else 1.0)
        else:
            on = item["favorite"] and item["visible"]
            self.star.set_name("star_on" if on else "star")
            self.star.set_color(self.page.colors[1 if on else 0])
            self.star.widget.set_opacity(1.0 if item["visible"] else 0.35)
            self.line.set_opacity(0.5 if item["visible"] and not item["active"] else 1.0)
        if self.switch.get_active() != item["visible"]:
            self.switch.set_active(item["visible"])


class HomeAssistantPages:
    """`cat`: a Szolgáltatások kategória (nav, f = beállításkeret, m = launcher modul)."""

    def __init__(self, cat):
        self.cat, self.f, self.app, self.m = cat, cat.f, cat.app, cat.m
        self._busy = False
        self._watching = False
        self._has_token = False
        self.colors = design.icon_colors("dark")
        self._items, self._order, self._bound = {}, [], set()
        self.row = ds.nav_row("Home Assistant", "A lakás eszközei, közvetlen kapcsolattal",
                              value="…", on_tap=lambda: self.f.push("ha"))
        self.thermo = settings_temps.ThermometerPages(self)
        self.weather = settings_weather.WeatherPages(self)
        cat.nav.add("ha", self._build_main())
        cat.nav.add("ha_eszkozok", self._build_devices())
        cat.nav.add("ha_szoba", self._build_rooms())

    # ------------------------------------------------------------------ közös
    def _ha(self):
        return ha_service.get(self.app, getattr(self.m, "log_text", None))

    def _address(self):
        return pth_settings.ha_url(self.m.SETTINGS)

    def _snap(self):
        ha = getattr(self.app, "ha", None)
        if ha is not None:
            return ha.snapshot
        return {"status": "connecting" if pth_settings.has_ha_token() else "off"}      # induláskor még tölt

    def _shown(self):
        return any(self.cat._shown(s) for s in ("root", *SUBPAGES))

    def watch(self):
        """Élő frissítés, amíg a lap látszik; utána a figyelő magától lekerül."""
        ha = getattr(self.app, "ha", None)
        if ha is not None and not self._watching:
            self._watching = True
            ha.add_listener(self._on_ha)
            self.refresh()

    def _on_ha(self, event, data):
        if not self._shown():
            self._watching = False
            self.app.ha.remove_listener(self._on_ha)
        elif event == "snapshot":
            self.refresh()

    def refresh(self):
        cur = self.cat.nav.current()
        if cur == "root":
            self.refresh_row()
        elif cur == "ha":
            self._refresh_main()
        elif cur == "ha_eszkozok":
            self._refresh_devices()
        elif cur == "ha_szoba":
            self._refresh_rooms()
        elif cur in settings_temps.SUBPAGES:
            self.thermo.refresh(cur)
        elif cur in settings_weather.SUBPAGES:
            self.weather.refresh(cur)

    def on_return(self):
        """Visszalépéskor előkerült lap: a legutóbbi pillanatképből, ami azóta jön, azt a figyelő hozza."""
        self.watch()
        self.refresh()

    def refresh_row(self):
        snap = self._snap()
        self.row.set_value(short_status(snap))
        c = snap.get("counts")
        self.row.set_subtitle(f"{c['rooms']} szoba, {c['devices']} eszköz" if c and c["devices"]
                              else "A lakás eszközei, közvetlen kapcsolattal")

    def on_show(self):
        self.watch()
        self.refresh_row()

    def on_sub(self, sub):
        self._ha()
        self.watch()
        if sub == "ha":
            self._has_token = self._ha().has_token()
            ds.disarm_entry(self.entry)
            self.entry.set_text(self._address())
            self.page.set_status("")
            self._refresh_main()
        elif sub == "ha_eszkozok":
            self._refresh_devices()
            if self._order:
                self.view.scroll_to(0, Gtk.ListScrollFlags.NONE, None)
        elif sub == "ha_szoba":
            self._refresh_rooms()
            self.room_page.scroll_top()
        elif sub in settings_temps.SUBPAGES:
            self.thermo.show(sub)
        elif sub in settings_weather.SUBPAGES:
            self.weather.show(sub)

    def on_leave(self, sub):
        if sub == "ha":
            ds.disarm_entry(self.entry)
            self.clear_btn.reset()
            self.m.set_osk_visible(False)

    # ------------------------------------------------------------------ kapcsolat
    def _build_main(self):
        page = self.page = ds.Page("Home Assistant")
        plate = page.section("Kapcsolat")
        self.entry = ds.entry("homeassistant.local:8123", purpose=Gtk.InputPurpose.URL)
        self.entry.connect("activate", lambda *_: self._save_address())
        cell = ds.entry_cell("Cím", self.entry, "Ahogy a böngészőben megnyitod; az Otthon csempe is ezt használja")
        acts = Gtk.Box(halign=Gtk.Align.START)
        acts.append(ds.button("Mentés", self._save_address, kind="primary"))
        cell.append(acts)
        plate.append(cell)
        ds.tap_only_entry(self.entry, on_tap_osk=self.m.set_osk_visible)
        page.watch_entry(self.entry)
        btns = Gtk.Box(spacing=ds.dp(8))
        self.paste_btn = ds.button("Beillesztés", self._paste)
        self.clear_btn = ds.ConfirmButton("Törlés", self._clear, confirm_text="Biztosan?")
        btns.append(self.paste_btn)
        btns.append(self.clear_btn.widget)
        self.key_row = ds.Row("Kulcs", "…", trailing=btns)
        plate.append(self.key_row.widget)
        self.state_row = ds.Row("Állapot", "…")
        plate.append(self.state_row.widget)
        page.note("A kulcsot a Home Assistantban hozd létre: a profilod Biztonság lapján, a "
                  "„Hosszú életű hozzáférési tokenek” alatt. Csak egyszer látszik: ott másold ki, "
                  "majd itt koppints a Beillesztésre. A kulcs ezen a gépen marad, és a képernyőn "
                  "sem jelenik meg.")
        plate = page.section("Lista")
        self.dev_row = ds.nav_row("Eszközök", "Kedvencek, és hogy mi látsszon", value="",
                                  on_tap=lambda: self.f.push("ha_eszkozok"))
        plate.append(self.dev_row.widget)
        self.here_row = ds.nav_row("A kijelző szobája", "Ennek az eszközei állnak elöl a Kedvencekben", value="",
                                   on_tap=lambda: self.f.push("ha_szoba"))
        plate.append(self.here_row.widget)
        plate.append(self.thermo.row.widget)
        plate.append(self.weather.row.widget)
        return page.widget

    def _refresh_main(self):
        snap = self._snap()
        self.key_row.set_subtitle("Megadva" if self._has_token else "Nincs megadva")
        self.clear_btn.widget.set_sensitive(self._has_token and not self._busy)
        self.paste_btn.set_sensitive(not self._busy)
        self.state_row.set_subtitle(status_text(snap, self._has_token))
        n = len(snap.get("tiles") or ())
        self.dev_row.set_value(f"{n} látszik" if n else "")
        has_cams = bool((snap.get("cameras") or {}).get("items"))
        self.dev_row.widget.set_sensitive(bool((snap.get("catalog") or {}).get("rooms")) or has_cams)
        areas = self._areas(snap)
        self.here_row.set_value(areas.get(snap.get("here"), NO_ROOM))
        self.here_row.widget.set_sensitive(bool(areas))
        self.thermo.refresh_row(snap)
        self.weather.refresh_row(snap)

    def _set_busy(self, on, text=None):
        self._busy = on
        self.page.set_busy(on, text)
        self._refresh_main()

    def _entered(self):
        """A beírt cím egységes alakban, vagy None (az ok az állapotsorban)."""
        self.m.set_osk_visible(False)
        raw = self.entry.get_text()
        addr = ha_store.normalize_address(raw)
        if addr is None:
            self.page.set_status("Rossz cím (pl. homeassistant.local:8123)" if raw.strip()
                                 else "Előbb add meg a címet")
        return addr

    def _save_address(self):
        addr = None if self._busy else self._entered()
        if addr is None:
            return
        self._apply(addr)
        if self._has_token:                      # az eredmény az állapotsorban jelenik meg
            self.page.set_status("Cím mentve")
            return
        self._set_busy(True, "Cím ellenőrzése…")
        self._ha().verify(addr, None, lambda reason: self._set_busy(
            False, REASONS[reason] if reason else "Cím mentve, most illeszd be a kulcsot"))

    def _apply(self, addr):
        ha_service.save_address(self.app, self.m.SETTINGS, addr)
        self.entry.set_text(addr)
        ha_service.start(self.app, self.m.SETTINGS, getattr(self.m, "log_text", None))
        self.watch()
        self._refresh_main()

    def _paste(self):
        addr = None if self._busy else self._entered()
        if addr is None:
            return

        def got(text):
            token = ha_store.clean_token(text)
            if token is None:
                self.page.set_status("A vágólapon nincs Home Assistant kulcs")
                return
            self._set_busy(True, "Kulcs ellenőrzése…")
            self._ha().verify(addr, token, lambda reason: self._verified(addr, token, reason))
        self._read_clipboard(got)

    def _verified(self, addr, token, reason):
        if reason:                               # semmit nem mentünk, a vágólap is marad
            self._set_busy(False, REASONS[reason])
            return
        try:
            self._ha().set_token(token)
        except OSError as e:
            self._set_busy(False, f"A kulcs nem menthető: {e.strerror}")
            return
        self._has_token = True
        self._apply(addr)
        self._set_busy(False, "Kulcs mentve")
        self._read_clipboard(lambda text: self._empty_clipboard()
                             if ha_store.clean_token(text) == token else None)

    def _clear(self):
        self._ha()
        ha_service.clear_token(self.app)
        self._has_token = False
        self.page.set_status("Kulcs törölve")
        self._refresh_main()

    def _clipboard(self):
        return self.page.widget.get_display().get_clipboard()

    def _read_clipboard(self, done):
        def ready(clip, res):
            try:
                text = clip.read_text_finish(res)
            except GLib.Error:                   # üres, vagy nem szöveg van rajta
                text = None
            done(text)
        self._clipboard().read_text_async(None, ready)

    def _empty_clipboard(self):
        # Előbb saját (üres) tartalom: a más programtól származót a GTK nem engedi közvetlenül törölni.
        clip = self._clipboard()
        clip.set_content(Gdk.ContentProvider.new_for_value(GObject.Value(GObject.TYPE_STRING, "")))
        clip.set_content(None)

    # ------------------------------------------------------------------ a kijelző szobája
    @staticmethod
    def _areas(snap):
        """A Home Assistant szobái: azonosító → név."""
        return dict((snap.get("catalog") or {}).get("areas") or ())

    def _build_rooms(self):
        self.room_page = ds.Page("A kijelző szobája")
        self._room_rows, self._room_list = {}, None
        return self.room_page.widget

    def _refresh_rooms(self):
        snap = self._snap()
        areas = self._areas(snap)
        rows = [("", NO_ROOM), *areas.items()]
        if rows != self._room_list:
            self._room_list = rows
            self.room_page.clear()
            plate = self.room_page.section()
            self._room_rows = {a: ds.RadioRow(name, on_tap=lambda a=a: self._pick_here(a)) for a, name in rows}
            for r in self._room_rows.values():
                plate.append(r.widget)
            self.room_page.note("A Kedvencek alapsorrendjében ez a szoba kerül előre. Amit az Otthon ablakban a "
                                "Rendezés gombbal átraktál, az marad.")
        self._show_here(snap.get("here") if snap.get("here") in areas else "")

    def _show_here(self, area):
        for a, r in self._room_rows.items():
            r.set_selected(a == area)

    def _pick_here(self, area):
        self._show_here(area)
        self._ha().set_here(area)

    # ------------------------------------------------------------------ eszközök
    def _build_devices(self):
        page = self.dev_page = ds.Page("Eszközök")
        fac = Gtk.SignalListItemFactory()
        fac.connect("setup", self._row_setup)
        fac.connect("bind", self._row_bind)
        fac.connect("unbind", self._row_unbind)
        self.model = Gtk.StringList()
        self.view = Gtk.ListView(model=Gtk.NoSelection(model=self.model), factory=fac,
                                 css_classes=["ds-list"], can_focus=False,
                                 margin_start=ds.dp(design.SIZE["sheet_pad_x"]),
                                 margin_end=ds.dp(design.SIZE["sheet_pad_x"]))
        page.scroll.set_child(self.view)
        return page.widget

    def _row_setup(self, _f, li):
        li.set_activatable(False)
        li.set_focusable(False)
        li.pth_row = _DeviceRow(self)
        li.set_child(li.pth_row.widget)

    def _row_bind(self, _f, li):
        row = li.pth_row
        item = self._items.get(li.get_item().get_string())
        if item is not None:
            row.bind(item)
            self._bound.add(row)

    def _row_unbind(self, _f, li):
        self._bound.discard(li.pth_row)

    def _refresh_devices(self):
        snap = self._snap()
        cat = snap.get("catalog") or {"rooms": [], "hidden": []}
        cams_data = snap.get("cameras") or {"on": True, "items": [], "page": []}
        cam_items = list(cams_data.get("items") or ())
        cam_on = bool(cams_data.get("on", True))
        fav = set(snap.get("favorites") or ())
        items, order = {}, []
        idx = 0
        if cam_items:
            hkey = "h:cameras"
            order.append(hkey)
            items[hkey] = {"key": hkey, "name": "Kamerák", "first": idx == 0, "area": None,
                           "cameras_head": True, "off": not cam_on}
            idx += 1
            for i, c in enumerate(cam_items):
                row_key = f"cam:{c['key']}"
                order.append(row_key)
                sub = "Kamera" if c["default"] else "Kamera, a Home Assistantban rejtett"
                items[row_key] = {
                    "key": row_key, "cam_key": c["key"], "name": c["name"], "room": ha_cameras.PAGE,
                    "is_camera": True, "cam_count": len(cam_items), "visible": c["visible"],
                    "active": c["on_page"], "group_off": not cam_on, "favorite": False,
                    "first": i == 0, "last": i == len(cam_items) - 1, "sub": sub,
                }
        sections = [(r["name"], r["items"], r["id"], r["off"]) for r in cat["rooms"]]
        if cat["hidden"]:
            sections.append(("Alapból rejtett", cat["hidden"], None, False))
        for title, rows, area, off in sections:
            rest = area is None
            order.append(f"h:{idx}:{title}")
            items[order[-1]] = {"key": order[-1], "name": title, "first": idx == 0, "area": area, "off": off}
            idx += 1
            for i, it in enumerate(rows):
                kind = ha_model.KIND_NAMES.get(it["kind"], "")
                if it["members"]:
                    kind += f", {it['members']} tagú csoport"
                order.append(it["key"])
                items[it["key"]] = {
                    **it, "favorite": it["key"] in fav, "first": i == 0, "last": i == len(rows) - 1,
                    "sub": f"{kind}, {it['room']}" if rest else kind}
        self._cam_order = [c["key"] for c in cam_items]
        self._items = items
        self.colors = design.icon_colors(self.f.theme)
        if order != self._order:
            self._splice(order)
        for row in list(self._bound):
            item = items.get(row.key)
            if item is not None:
                row.bind(item)
        shown = sum(1 for i in items.values() if i.get("active") and not i.get("is_camera"))
        total = sum(1 for i in items.values() if "visible" in i and not i.get("is_camera"))
        cam_shown = sum(1 for c in cam_items if c["on_page"])
        if cam_items:
            cam_note = f", {cam_shown}/{len(cam_items)} kamera"
        else:
            cam_note = ""
        self.dev_page.set_status(f"{shown} látszik, {total - shown} rejtett{cam_note}" if (total or cam_items) else "Nincs eszköz")

    def _splice(self, order):
        """Csak a megváltozott szakasz cserélődik, így a görgetés a helyén marad."""
        old, a = self._order, 0
        while a < min(len(old), len(order)) and old[a] == order[a]:
            a += 1
        b = 0
        while b < min(len(old), len(order)) - a and old[-1 - b] == order[-1 - b]:
            b += 1
        self._order = order
        self.model.splice(a, len(old) - a - b, order[a:len(order) - b])

    def toggle_star(self, row):
        item = self._items.get(row.key)
        if item is None or not item["visible"]:
            return
        on = not item["favorite"]
        if on and len(self._snap().get("starred") or ()) >= ha_model.MAX_FAVORITES:
            self.dev_page.set_status(f"Legfeljebb {ha_model.MAX_FAVORITES} csillagozott eszköz lehet")
            return
        item["favorite"] = on
        row.paint(item)
        self._ha().set_favorite(row.key, on)

    def toggle_visible(self, row):
        item = self._items.get(row.key)
        if item is None:
            return
        item["visible"] = not item["visible"]
        row.paint(item)
        if item.get("is_camera"):
            self._ha().set_camera_visible(item["cam_key"], item["visible"])
        else:
            self._ha().set_visible(row.key, item["visible"])

    def move_camera(self, row, delta):
        item = self._items.get(row.key)
        if item is None or not item.get("is_camera"):
            return
        new_order = ha_cameras.moved_order(self._cam_order, item["cam_key"], delta)
        if new_order != self._cam_order:
            self._cam_order = new_order
            self._ha().set_camera_order(new_order)

    def toggle_room(self, row):
        """Egy egész szoba (vagy a Kamerák csoport) kizárása vagy visszakapcsolása."""
        item = self._items.get(row.key)
        if item is None:
            return
        if item.get("cameras_head"):
            item["off"] = not item["off"]
            row.bind(item)
            self._ha().set_cameras_on(not item["off"])
            return
        if item["area"] is None:
            return
        item["off"] = not item["off"]
        row.bind(item)
        self._ha().set_room(item["area"], not item["off"])
