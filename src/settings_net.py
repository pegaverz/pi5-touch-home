#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Hálózat (v0.3): WiFi és Bluetooth aloldalakkal.

WiFi: hálózatlista (jelerősség a főzőlap-csúszka szegmenseivel), csatlakozás – jelszavas
új hálózatnál a jobb panelen belüli jelszóoldallal (magyar képernyő-billentyűzettel) –,
mentett hálózat részletei: csatlakozás / leválasztás / elfelejtés.
Bluetooth: keresés, párosítás és csatlakozás, megjegyzett hangszóró (indításkori
újracsatlakozás), eszköz részletei: csatlakozás / leválasztás / eltávolítás.
Minden nmcli / bluetoothctl hívás háttérszálon fut (netops.py), közben a fejlécben
folyamatjelző forog, a felület nem akad meg.
"""
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import audio as pth_audio  # noqa: E402
import ds  # noqa: E402
import netops  # noqa: E402
import settings as pth_settings  # noqa: E402

BT_STATE = {"connected": "Csatlakozva", "paired": "Párosítva",
            "new": "Új eszköz, koppints a párosításhoz"}


class NetworkCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self.nets = {}
        self.saved = {}            # ssid → profil uuid
        self.bt_items = []
        self.busy = False
        self._wifi_scanning = False
        self._wifi_again = None    # keresés közben lezárult művelet üzenete: utána új lista kell
        self._bt_scanning = False
        self._bt_again = None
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

    # ------------------------------------------------------------------ közös
    def _thread(self, work, done):
        def run():
            res = work()
            GLib.idle_add(lambda: (done(res), False)[1])
        threading.Thread(target=run, daemon=True).start()

    def _run(self, cmd, timeout=30, **kw):
        return self.m.run(cmd, timeout, **kw)

    def _test(self):
        return bool(os.environ.get("PTH_TEST"))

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
        self.wifi_row.set_value("…" if ws is None else (ws[0] or "Nincs kapcsolat"))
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
            self.wifi_scan(rescan=True)
        elif sub == "bluetooth":
            self.bt_refresh(scan=False, then_scan=True)

    def on_leave(self, sub):
        if sub == "jelszo":
            self.pw_entry.set_text("")
            ds.disarm_entry(self.pw_entry)
            self.m.set_osk_visible(False)

    def on_return(self, page):
        if page == "root":
            self.on_status()
        elif page == "wifi" and self.nets:
            self._wifi_list()
        elif page == "bluetooth":
            self._bt_saved_show()
            if self.bt_items:
                self._bt_list()

    def tick(self):
        if self.nav.current() == "root":
            self.on_status()

    # ------------------------------------------------------------------ WiFi lista
    def _build_wifi(self):
        page = ds.Page("WiFi")
        self.wifi_page = page
        self.wifi_scan_btn = page.add_action(ds.button("Keresés", lambda: self.wifi_scan(True)))
        self.wifi_plate = page.section("Elérhető hálózatok")
        self.wifi_plate.append(ds.Row("Keresés…", "Hálózatok listázása").widget)
        page.note("A mentett hálózatra koppintva látod a részleteit (csatlakozás, leválasztás, "
                  "elfelejtés). Új, jelszavas hálózatnál a jelszót itt adhatod meg.")
        return page.widget

    def wifi_scan(self, rescan=True, msg=None):
        if self._wifi_scanning:
            self._wifi_again = msg or self._wifi_again
            return
        self._wifi_scanning = True
        self.wifi_scan_btn.set_sensitive(False)
        self.wifi_page.set_busy(True, msg or "Hálózatok keresése…")

        def done(res):
            self._wifi_scanning = False
            self.wifi_scan_btn.set_sensitive(True)
            nets, saved, err = res
            self.nets, self.saved = nets, saved
            self.wifi_page.set_busy(self.busy)
            again, self._wifi_again = self._wifi_again, None
            if again:                            # ez a lista még a művelet előtti állapotot mutathatja
                self.wifi_scan(rescan=False, msg=again)
                return
            self._wifi_show(err, msg)
        self._thread(lambda: netops.wifi_scan(self._run, rescan), done)

    def _wifi_list(self, err=""):
        """A hálózatlista sorai a legutóbbi ismert állapotból."""
        ds.clear_box(self.wifi_plate)
        items = netops.sorted_networks(self.nets, self.saved)
        for ssid, n in items:
            saved = ssid in self.saved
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

    def _wifi_known(self):
        """A kapcsolat a listából a közös állapotba (felső sor, bal sáv, a Hálózat lap sora)."""
        ssid, signal = netops.active_wifi(self.nets)
        if hasattr(self.app, "set_wifi_state"):
            self.app.set_wifi_state(ssid, signal)
        return ssid

    def _wifi_done(self, op, ssid):
        """Egy sikeres művelet eredménye rögtön, még az új lista előtt."""
        for name, n in self.nets.items():
            n["active"] = name == ssid if op == "up" else n["active"] and name != ssid
        if op == "forget":
            self.saved.pop(ssid, None)
        self._wifi_known()

    def _wifi_show(self, err="", msg=None):
        self._wifi_list(err)
        ssid_act = self._wifi_known()
        if msg and not self.busy:
            self.wifi_page.set_status(msg)
        elif not self.busy:
            self.wifi_page.set_status(f"Csatlakozva: {ssid_act}" if ssid_act
                                      else f"{len(self.nets)} hálózat")

    def _wifi_tap(self, ssid):
        if self.busy:
            self.wifi_page.set_status("Egy művelet még folyamatban van…")
            return
        n = self.nets.get(ssid) or {}
        if ssid in self.saved or n.get("active"):
            self._open_net(ssid)
        elif n.get("secured"):
            self._open_password(ssid)
        else:
            self._wifi_connect(ssid, None)

    def _set_busy(self, on, page, text=None):
        self.busy = on
        page.set_busy(on, text)
        self.wifi_plate.set_sensitive(not on)
        self.bt_plate.set_sensitive(not on)

    def _wifi_connect(self, ssid, pw):
        self._set_busy(True, self.wifi_page, f"Csatlakozás: {ssid}…")
        uuid = self.saved.get(ssid) if pw is None else None

        def work():
            if uuid:
                return self.m.run(["nmcli", "con", "up", "uuid", uuid], netops.CONNECT_TIMEOUT)
            return self.m.wifi_connect(ssid, pw, netops.CONNECT_TIMEOUT)

        def done(res):
            rc, out, err = res
            self._set_busy(False, self.wifi_page)
            if rc == 0:
                self._wifi_done("up", ssid)
                self.app._poll_status(force=True)
                self.wifi_scan(rescan=False, msg=f"Csatlakozva: {ssid}")
            elif netops.needs_password(err) or (pw and "secret" in (err or "").lower()):
                self._open_password(ssid, retry=bool(pw))
            else:
                self.wifi_page.set_status("Nem sikerült: " + netops.last_line(out, err)[:120])
        self._thread(work, done)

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
        n = self.nets.get(ssid) or {"signal": 0, "secured": True, "active": False}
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
        uuid = self.saved.get(ssid)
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
        if self.busy:
            return
        ssid = self._net_ssid
        uuid = self.saved.get(ssid)
        if not uuid:
            return
        text = {"up": f"Csatlakozás: {ssid}…", "down": f"Leválasztás: {ssid}…",
                "forget": f"{ssid} elfelejtése…"}[op]
        self._set_busy(True, self.net_page, text)
        fn = {"up": netops.wifi_up, "down": netops.wifi_down, "forget": netops.wifi_forget}[op]

        def done(res):
            rc, out, err = res
            self._set_busy(False, self.net_page)
            if rc != 0:
                if op == "up" and netops.needs_password(err):
                    self.f.back()
                    self._open_password(ssid, retry=True)
                    return
                self.net_page.set_status("Nem sikerült: " + netops.last_line(out, err)[:120])
                return
            msg = {"up": f"Csatlakozva: {ssid}", "down": f"Leválasztva: {ssid}",
                   "forget": f"Elfelejtve: {ssid}"}[op]
            self._wifi_done(op, ssid)
            self.app._poll_status(force=True)
            if self.nav.current() == "halozat":
                self.f.back()
            self.wifi_scan(rescan=False, msg=msg)
        self._thread(lambda: fn(self._run, uuid), done)

    # ------------------------------------------------------------------ Bluetooth
    def _build_bt(self):
        page = ds.Page("Bluetooth")
        self.bt_page = page
        self.bt_scan_btn = page.add_action(ds.button("Keresés", lambda: self.bt_refresh(True)))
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

    def bt_refresh(self, scan=False, then_scan=False, msg=None):
        if self._bt_scanning:
            self._bt_again = msg or self._bt_again
            return
        self._bt_scanning = True
        self.bt_scan_btn.set_sensitive(False)
        self._bt_saved_show()
        self.bt_page.set_busy(True, f"Keresés {netops.BT_SCAN_SECONDS} mp…" if scan
                              else (msg or "Eszközök listázása…"))

        def done(res):
            self._bt_scanning = False
            self.bt_scan_btn.set_sensitive(True)
            self.bt_page.set_busy(self.busy)
            again, self._bt_again = self._bt_again, None
            if again:
                self.bt_refresh(scan=False, msg=again)
                return
            self.bt_items = netops.bt_list(*res)
            self._bt_known()
            self._bt_show(msg)
            if then_scan and self.nav.current() == "bluetooth":
                self.bt_refresh(scan=True)
        self._thread(lambda: netops.bt_devices(self._run, scan), done)

    def _bt_known(self):
        """A csatlakozott eszközök a listából a közös állapotba, mint a WiFi-nél."""
        if hasattr(self.app, "set_bt_state"):
            self.app.set_bt_state([name for _m, name, st in self.bt_items if st == "connected"])

    def _bt_done(self, op, mac):
        """Egy sikeres művelet eredménye rögtön, még az új lista előtt."""
        state = {"connect": "connected", "disconnect": "paired", "remove": None}[op]
        items = [(m, name, state if m == mac else st) for m, name, st in self.bt_items]
        self.bt_items = [it for it in items if it[2] is not None]
        self._bt_known()

    def _bt_list(self):
        ds.clear_box(self.bt_plate)
        for mac, name, st in self.bt_items:
            row = ds.Row(name, BT_STATE[st], on_tap=lambda m=mac: self._bt_tap(m),
                         chevron=st != "new")
            if st == "connected":
                row.title.add_css_class("ds-strong")
            self.bt_plate.append(row.widget)
        if not self.bt_items:
            self.bt_plate.append(ds.Row("Nincs eszköz",
                                        "Kapcsold párosító módba, majd koppints a Keresésre")
                                 .widget)

    def _bt_show(self, msg=None):
        self._bt_list()
        if not self.busy:
            self.bt_page.set_status(msg or f"{len(self.bt_items)} eszköz")

    def _bt_item(self, mac):
        for it in self.bt_items:
            if it[0] == mac:
                return it
        return None

    def _bt_tap(self, mac):
        if self.busy:
            self.bt_page.set_status("Egy művelet még folyamatban van…")
            return
        it = self._bt_item(mac)
        if it is None:
            return
        if it[2] == "new":
            self._bt_op(mac, "connect", self.bt_page)
        else:
            self._open_bt(mac)

    def _build_bt_detail(self):
        page = ds.Page("Eszköz")
        self.dev_page = page
        return page.widget

    def _open_bt(self, mac):
        self._bt_mac = mac
        _m, name, st = self._bt_item(mac)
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
                                    "Leválasztás", lambda: self._bt_op(mac, "disconnect", page))
        else:
            row, _b = ds.action_row("Csatlakozás", "Megbízhatóként csatlakozik",
                                    "Csatlakozás", lambda: self._bt_op(mac, "connect", page),
                                    kind="primary")
        plate.append(row.widget)
        rm = ds.ConfirmButton("Eltávolítás", lambda: self._bt_op(mac, "remove", page))
        plate.append(ds.Row("Eszköz eltávolítása",
                            "A párosítás törlődik, legközelebb újra párosítani kell",
                            trailing=rm.widget).widget)
        self.f.push("eszkoz")

    def _bt_op(self, mac, op, page):
        if self.busy:
            return
        it = self._bt_item(mac)
        name = it[1] if it else mac
        paired = bool(it and it[2] != "new")
        text = {"connect": f"Párosítás és csatlakozás: {name}…" if not paired
                else f"Csatlakozás: {name}…",
                "disconnect": f"Leválasztás: {name}…", "remove": f"{name} eltávolítása…"}[op]
        self._set_busy(True, page, text)
        auto = bool((self.m.SETTINGS.get("audio") or {}).get("bt_auto_switch", True))
        test = self._test()

        def to_bt(m):
            if not test:
                pth_audio.switch_output("bt", bt_mac=m)

        def to_hdmi(_m):
            if not test:
                pth_audio.switch_output("hdmi")

        def work():
            if op == "connect":
                return netops.bt_connect(self._run, mac, paired, to_bt if auto else None)
            if op == "disconnect":
                return netops.bt_disconnect(self._run, mac, to_hdmi)
            return netops.bt_remove(self._run, mac)

        def done(res):
            ok, err = res
            self._set_busy(False, page)
            if not ok:
                page.set_status(f"{name}: {err[:120]}")
                return
            aud = self.m.SETTINGS.setdefault("audio", {})
            if op == "connect":
                aud["bt_last_mac"] = mac.upper()
                aud["bt_last_name"] = name
                pth_settings.save(self.m.SETTINGS)
                msg = f"Csatlakozva és megjegyezve: {name}"
            elif op == "disconnect":
                msg = f"Leválasztva: {name}"
            else:
                if (aud.get("bt_last_mac") or "").upper() == mac.upper():
                    aud["bt_last_mac"] = ""
                    aud["bt_last_name"] = ""
                    pth_settings.save(self.m.SETTINGS)
                msg = f"Eltávolítva: {name}"
            self._bt_done(op, mac)
            if self.nav.current() == "eszkoz":
                self.f.back()
            GLib.timeout_add_seconds(2, lambda: (self.app._poll_status(force=True), False)[1])
            self.bt_refresh(scan=False, msg=msg)
        self._thread(work, done)
