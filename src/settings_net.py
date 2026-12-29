#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Hálózat (v0.3): WiFi és Bluetooth aloldalakkal.

WiFi: hálózatlista (jelerősség a főzőlap-csúszka szegmenseivel), csatlakozás – jelszavas
új hálózatnál a jobb panelen belüli jelszóoldallal (magyar képernyő-billentyűzettel) –,
mentett hálózat részletei: csatlakozás / leválasztás / elfelejtés.
Bluetooth: keresés, párosítás és csatlakozás, megjegyzett hangszóró (indításkori
újracsatlakozás), eszköz részletei: csatlakozás / leválasztás / eltávolítás.
Az állapot és a műveletek a gyorspanellel közös modellé (net_model.py): minden hívás háttérszálon
fut, közben a fejlécben folyamatjelző forog, a felület nem akad meg.
"""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

import ds  # noqa: E402
import net_model  # noqa: E402
import netops  # noqa: E402
import settings as pth_settings  # noqa: E402

BT_STATE = {"connected": "Csatlakozva", "paired": "Párosítva",
            "new": "Új eszköz, koppints a párosításhoz"}


class NetworkCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self.net = self.app.net
        self._pw_ssid = None
        self._net_ssid = None
        self._bt_mac = None
        root = self._build_root()
        self.nav = ds.NavStack("root", root)
        self.nav.add("wifi", self._build_wifi())
        self.nav.add("jelszo", self._build_password())
        self.nav.add("halozat", self._build_net_detail())
        self.nav.add("bluetooth", self._build_bt())
        self.nav.add("eszkoz", self._build_bt_detail())
        self.net.viewers.append(self._seen)
        self.net.listeners.append(self._on_net)

    # ------------------------------------------------------------------ közös
    def _open(self):
        """A nyitott lapok, ha a Beállításokból épp a Hálózat látszik."""
        if self.f.current != "halozat" or self.app.stack.get_visible_child_name() != "settings":
            return []
        return self.nav.path

    def _seen(self, kind):
        return {net_model.WIFI: "wifi", net_model.BT: "bluetooth"}[kind] in self._open()

    def _on_net(self, kind):
        if self._seen(kind):
            (self._wifi_paint if kind == net_model.WIFI else self._bt_paint)()

    def _switch_row(self, kind, title):
        """A lap tetején: ugyanaz a kapcsoló, mint a gyorspanel lapjának fejlécében."""
        plate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-plate"])
        row = ds.SwitchRow(title, on_toggle=lambda on: self.net.power(kind, on))
        plate.append(row.widget)
        return row, plate

    # ------------------------------------------------------------------ gyökér
    def _build_root(self):
        page = ds.Page("Hálózat")
        self.root_page = page
        # egy lemez, két sor: a szakaszcím csak megismételné a sor nevét
        plate = page.section()
        self.wifi_row = ds.nav_row("WiFi", "Hálózatok, csatlakozás, mentett jelszavak",
                                   value="…", on_tap=lambda: self.f.push("wifi"))
        plate.append(self.wifi_row.widget)
        self.bt_row = ds.nav_row("Bluetooth", "Hangszóró párosítása és csatlakoztatása",
                                 value="…", on_tap=lambda: self.f.push("bluetooth"))
        plate.append(self.bt_row.widget)
        return page.widget

    def on_status(self):
        """A közös WiFi- és BT-állapotból (a kezdőlap és a bal sáv is ezt használja)."""
        ws = getattr(self.app, "wifi_state", None)
        connecting = bool(getattr(self.app, "_wifi_connecting", False))
        self.wifi_row.set_value("…" if ws is None else (ws[0] or ("Kapcsolódás…" if connecting else "Nincs kapcsolat")))
        bt = self.app.st_bt.get_label() if hasattr(self.app, "st_bt") else "…"
        self.bt_row.set_value(bt)
        aud = self.m.SETTINGS.get("audio") or {}
        last = (aud.get("bt_last_name") or "").strip()
        self.bt_row.set_subtitle(f"Megjegyezve: {last}, indításkor újracsatlakozik" if last
                                 else "Hangszóró párosítása és csatlakoztatása")

    def on_show(self):
        self.on_status()

    def on_sub(self, sub):
        if sub == "wifi":
            self.net.forget_notes(net_model.WIFI)
            self._wifi_paint()
            self.net.refresh_radios(then=lambda: self._seen(net_model.WIFI) and self.net.wifi_scan())
        elif sub == "bluetooth":
            self.net.forget_notes(net_model.BT)
            self._bt_paint()
            self.net.refresh_radios(then=lambda: self._seen(net_model.BT) and self.net.bt_refresh())

    def on_leave(self, sub):
        if sub == "jelszo":
            self.pw_entry.set_text("")
            ds.disarm_entry(self.pw_entry)
            self.m.set_osk_visible(False)
        elif sub == "bluetooth":
            self.net.left(net_model.BT)

    def on_return(self, page):
        if page == "root":
            self.on_status()
        elif page == "wifi":
            self._wifi_paint()
        elif page == "bluetooth":
            self._bt_paint()

    def tick(self):
        if self.nav.current() == "root":
            self.on_status()

    # ------------------------------------------------------------------ WiFi lista
    def _build_wifi(self):
        page = ds.Page("WiFi")
        self.wifi_page = page
        self.wifi_scan_btn = page.add_action(ds.button("Keresés", self._wifi_find))
        self.wifi_switch, plate = self._switch_row(net_model.WIFI, "WiFi")
        page.content.append(plate)
        self.wifi_plate = page.section("Elérhető hálózatok")
        self.wifi_plate.append(ds.Row("Keresés…", "Hálózatok listázása").widget)
        page.note("A mentett hálózatra koppintva látod a részleteit (csatlakozás, leválasztás, "
                  "elfelejtés). Új, jelszavas hálózatnál a jelszót itt adhatod meg.")
        return page.widget

    def _wifi_find(self):
        self.net.forget_notes(net_model.WIFI)
        self.net.wifi_scan()

    def _wifi_paint(self):
        """A lap a közös állapotból: kapcsoló, állapotsor, hálózatok; és a nyitott részletlap folyamatjelzője."""
        r, busy = self.net.wifi, self.net.busy
        work = busy is not None and busy.kind == net_model.WIFI
        self.wifi_switch.set_active(r.on is not False)
        self.wifi_scan_btn.set_sensitive(not r.scanning and r.on is not False)
        self.wifi_plate.set_sensitive(busy is None)
        ssid = self.net.wifi_now()[0]
        failed = r.fail or (r.trouble and "Nem sikerült: " + r.detail[:120])
        self.wifi_page.set_busy(work or r.scanning or r.turning, self.net.busy_text() if work else failed or r.note or (
            "" if r.on is False else "Hálózatok keresése…" if r.scanning else f"Csatlakozva: {ssid}" if ssid else f"{len(self.net.nets)} hálózat"))
        self._wifi_list(r.detail)
        if self.nav.current() == "halozat":
            self.net_page.set_busy(work, self.net.busy_text() if work else failed or "")

    def _wifi_list(self, err=""):
        """A hálózatlista sorai a legutóbbi ismert állapotból."""
        ds.clear_box(self.wifi_plate)
        if self.net.wifi.on is False:
            self.wifi_plate.append(ds.Row("A WiFi ki van kapcsolva",
                                          None if self.net.wired else "Internet és bemondás addig nem lesz").widget)
            return
        items = netops.sorted_networks(self.net.nets, self.net.saved)
        for ssid, n in items:
            saved = ssid in self.net.saved
            if n["active"]:
                sub = "Csatlakozva"
            elif saved:
                sub = "Mentett hálózat"
            else:
                sub = "Jelszavas" if n["secured"] else "Nyílt hálózat, jelszó nélkül"
            meter = ds.Meter(4, netops.signal_bars(n["signal"]))
            row = ds.Row(ssid, sub, on_tap=lambda s=ssid: self._wifi_tap(s),
                         value=f"{n['signal']}%", trailing=meter.widget,
                         chevron=saved or n["active"])
            if n["active"]:
                row.title.add_css_class("ds-strong")
            self.wifi_plate.append(row.widget)
        if not items:
            self.wifi_plate.append(ds.Row("Nincs látható hálózat",
                                          (err[:120] if err else "Próbáld újra a Keresés gombbal"))
                                   .widget)

    def _wifi_tap(self, ssid):
        if self.net.busy:
            self.wifi_page.set_status("Egy művelet még folyamatban van…")
            return
        n = self.net.nets.get(ssid) or {}
        if ssid in self.net.saved or n.get("active"):
            self._open_net(ssid)
        elif n.get("secured"):
            self._open_password(ssid)
        else:
            self._wifi_connect(ssid, None)

    def _wifi_connect(self, ssid, pw):
        def done(_ok, ask):
            if ask and self._seen(net_model.WIFI):
                self._open_password(ssid, retry=bool(pw))
        self.net.wifi_op("up", ssid, pw, done)

    # ------------------------------------------------------------------ jelszó
    def _build_password(self):
        page = ds.Page("Jelszó")
        self.pw_page = page
        plate = page.section()
        self.pw_entry = ds.tap_only_entry(ds.entry("A hálózat jelszava", password=True), on_tap_osk=self.m.set_osk_visible)
        page.watch_entry(self.pw_entry)
        self.pw_entry.connect("activate", lambda *_: self._pw_submit())
        self.pw_cell = ds.entry_cell("Hálózat", self.pw_entry,
                                     "A jelszó nem jelenik meg sehol, csak a hálózati profilba kerül")
        plate.append(self.pw_cell)
        acts = Gtk.Box(spacing=ds.dp(8), margin_top=ds.dp(12))
        acts.append(ds.button("Mégse", self.f.back))
        acts.append(ds.button("Csatlakozás", self._pw_submit, kind="primary"))
        page.content.append(acts)
        return page.widget

    def _open_password(self, ssid, retry=False):
        self._pw_ssid = ssid
        self.pw_page.set_title(ssid)
        texts = self.pw_cell.get_first_child()
        texts.get_first_child().set_label(f"„{ssid}” jelszava")
        self.pw_page.set_status("Hibás jelszó? Próbáld újra." if retry else "")
        self.pw_entry.set_text("")
        if self.nav.current() != "jelszo":
            self.f.push("jelszo")
        ds.arm_entry(self.pw_entry, self.m.set_osk_visible)      # a hálózat kiválasztása már szándék

    def _pw_submit(self):
        pw = self.pw_entry.get_text()
        if not pw:
            self.pw_page.set_status("Írd be a jelszót")
            return
        ssid = self._pw_ssid
        self.f.back()          # on_leave: mező törlése, billentyűzet le
        self._wifi_connect(ssid, pw)

    # ------------------------------------------------------------------ mentett hálózat
    def _build_net_detail(self):
        page = ds.Page("Hálózat")
        self.net_page = page
        return page.widget

    def _open_net(self, ssid):
        self._net_ssid = ssid
        n = self.net.nets.get(ssid) or {"signal": 0, "secured": True, "active": False}
        page = self.net_page
        page.clear()
        page.set_title(ssid)
        page.set_status("")
        plate = page.section("Állapot")
        plate.append(ds.Row("Kapcsolat", value="Csatlakozva" if n["active"]
                            else "Mentve, nincs csatlakozva").widget)
        meter = ds.Meter(4, netops.signal_bars(n["signal"]))
        plate.append(ds.Row("Jelerősség", value=f"{n['signal']}%", trailing=meter.widget).widget)
        plate.append(ds.Row("Védelem", value="Jelszavas" if n["secured"] else "Nyílt").widget)
        plate = page.section("Műveletek")
        uuid = self.net.saved.get(ssid)
        if n["active"] and uuid:
            row, _b = ds.action_row("Leválasztás", "A WiFi-kapcsolat bontása",
                                    "Leválasztás", lambda: self._net_op("down"))
            plate.append(row.widget)
        elif uuid:
            row, _b = ds.action_row("Csatlakozás", "A mentett jelszóval",
                                    "Csatlakozás", lambda: self._net_op("up"), kind="primary")
            plate.append(row.widget)
        if uuid:
            forget = ds.ConfirmButton("Elfelejtés", lambda: self._net_op("forget"))
            plate.append(ds.Row("Hálózat elfelejtése",
                                "A mentett jelszó törlődik, legközelebb újra meg kell adni",
                                trailing=forget.widget).widget)
        self.f.push("halozat")

    def _net_op(self, op):
        ssid = self._net_ssid

        def done(ok, ask):
            if self.nav.current() != "halozat":
                return
            if ok or ask:
                self.f.back()
            if ask:
                self._open_password(ssid, retry=True)
        self.net.wifi_op(op, ssid, done=done)

    # ------------------------------------------------------------------ Bluetooth
    def _build_bt(self):
        page = ds.Page("Bluetooth")
        self.bt_page = page
        self.bt_scan_btn = page.add_action(ds.button("Keresés", self._bt_find))
        self.bt_switch, plate = self._switch_row(net_model.BT, "Bluetooth")
        page.content.append(plate)
        self.bt_saved_plate = page.section("Megjegyzett hangszóró")
        self.bt_plate = page.section("Eszközök")
        page.note("Kereséskor a hangszóró legyen párosító módban (általában a Bluetooth-gomb "
                  "hosszan nyomva). Csatlakozáskor a hang magától átvált rá, ha a Hang › "
                  "Hangkimenet kapcsolója be van kapcsolva.")
        return page.widget

    def _bt_saved_show(self):
        ds.clear_box(self.bt_saved_plate)
        aud = self.m.SETTINGS.get("audio") or {}
        mac = (aud.get("bt_last_mac") or "").strip()
        name = (aud.get("bt_last_name") or mac).strip()
        if mac:
            self.bt_saved_plate.append(ds.Row(
                name, "Indításkor automatikusan újracsatlakozik",
                trailing=ds.button("Elfelejtés", self._bt_forget_saved)).widget)
        else:
            self.bt_saved_plate.append(ds.Row(
                "Nincs megjegyzett eszköz",
                "A következő csatlakoztatott eszközt megjegyzi a rendszer").widget)

    def _bt_forget_saved(self):
        aud = self.m.SETTINGS.setdefault("audio", {})
        aud["bt_last_mac"] = ""
        aud["bt_last_name"] = ""
        pth_settings.save(self.m.SETTINGS)
        self._bt_saved_show()
        self.bt_page.set_status("A megjegyzett eszköz törölve")

    def _bt_find(self):
        self.net.forget_notes(net_model.BT)
        self.net.bt_refresh("scan")

    def _bt_paint(self):
        r, busy = self.net.bt, self.net.busy
        work = busy is not None and busy.kind == net_model.BT
        self.bt_switch.set_active(r.on is not False)
        self.bt_scan_btn.set_sensitive(not r.scanning and r.on is not False)
        self.bt_plate.set_sensitive(busy is None)
        failed = r.fail or (r.trouble and "Nem sikerült: " + r.detail[:120])
        self.bt_page.set_busy(work or r.scanning or r.turning, self.net.busy_text() if work else failed or r.note or (
            "" if r.on is False else f"Keresés {netops.BT_SCAN_SECONDS} mp…" if r.scanning else f"{len(self.net.bt_items)} eszköz"))
        self._bt_saved_show()
        self._bt_list()
        if self.nav.current() == "eszkoz":
            self.dev_page.set_busy(work, self.net.busy_text() if work else failed or "")

    def _bt_list(self):
        ds.clear_box(self.bt_plate)
        if self.net.bt.on is False:
            self.bt_plate.append(ds.Row("A Bluetooth ki van kapcsolva").widget)
            return
        for mac, name, st in self.net.bt_items:
            row = ds.Row(name, BT_STATE[st], on_tap=lambda m=mac: self._bt_tap(m),
                         chevron=st != "new")
            if st == "connected":
                row.title.add_css_class("ds-strong")
            self.bt_plate.append(row.widget)
        if not self.net.bt_items:
            self.bt_plate.append(ds.Row("Nincs eszköz",
                                        "Kapcsold párosító módba, majd koppints a Keresésre")
                                 .widget)

    def _bt_tap(self, mac):
        if self.net.busy:
            self.bt_page.set_status("Egy művelet még folyamatban van…")
            return
        it = self.net.bt_item(mac)
        if it is None:
            return
        if it[2] == "new":
            self._bt_op(mac, "connect")
        else:
            self._open_bt(mac)

    def _build_bt_detail(self):
        page = ds.Page("Eszköz")
        self.dev_page = page
        return page.widget

    def _open_bt(self, mac):
        self._bt_mac = mac
        _m, name, st = self.net.bt_item(mac)
        page = self.dev_page
        page.clear()
        page.set_title(name)
        page.set_status("")
        plate = page.section("Állapot")
        plate.append(ds.Row("Kapcsolat", value=BT_STATE[st]).widget)
        addr = ds.Row("Cím", value=mac)
        addr.value.add_css_class("ds-mono")
        plate.append(addr.widget)
        plate = page.section("Műveletek")
        if st == "connected":
            row, _b = ds.action_row("Leválasztás", "A hang visszavált a kijelzőre (HDMI)",
                                    "Leválasztás", lambda: self._bt_op(mac, "disconnect"))
        else:
            row, _b = ds.action_row("Csatlakozás", "Megbízhatóként csatlakozik",
                                    "Csatlakozás", lambda: self._bt_op(mac, "connect"),
                                    kind="primary")
        plate.append(row.widget)
        rm = ds.ConfirmButton("Eltávolítás", lambda: self._bt_op(mac, "remove"))
        plate.append(ds.Row("Eszköz eltávolítása",
                            "A párosítás törlődik, legközelebb újra párosítani kell",
                            trailing=rm.widget).widget)
        self.f.push("eszkoz")

    def _bt_op(self, mac, op):
        self.net.bt_op(op, mac, lambda ok: ok and self.nav.current() == "eszkoz" and self.f.back())
