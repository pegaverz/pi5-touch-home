"""Beállítások, visszalépés: az előkerülő lap már a becsúszás első képkockáján a friss értéket mutatja (44. kör).

Minden többszintű lap végig van járva: változtatás az aloldalon, visszalépés, és a sor értéke, a bal sáv összefoglalója
is jó. A valódi lapok futnak ál-GTK-val; háttérszál csak ott indul, ahol a próba elindítja.
"""
import copy
import datetime
import types
import unittest
from unittest import mock

import _fake_gtk
import _helpers  # noqa: F401

NOW = datetime.datetime(2026, 1, 15, 12, 0)


def thermometer(eid, name, value, **kw):
    return {"id": eid, "full": name, "value": value, "outside": False, "off": False, "on": True, **kw}


def snapshot():
    """Kapcsolódott Home Assistant két szobával, két hőmérővel és két időjárással."""
    device = {"key": "light.a", "name": "Lámpa", "kind": "light", "members": 0, "visible": True, "active": True, "room": "Alfa"}
    return {
        "status": "connected", "reason": None, "counts": {"rooms": 2, "devices": 2}, "tiles": {"light.a": {}, "light.b": {}},
        "catalog": {"rooms": [{"id": "a", "name": "Alfa", "off": False, "items": [device]}], "hidden": [],
                    "areas": {"a": "Alfa", "b": "Béta"}},
        "here": None, "favorites": [], "starred": [],
        "temps": {"unit": "°C", "outside": None, "page": ["sensor.a", "sensor.b"], "items": {
            "sensor.a": thermometer("sensor.a", "Alfa hőmérő", 21.5), "sensor.b": thermometer("sensor.b", "Udvari hőmérő", 3.0)}},
        "weather": {"choice": "", "name": "Otthon", "source": "weather.a", "rows": [
            {"key": "weather.a", "name": "Otthon"}, {"key": "weather.b", "name": "Állomás"}]},
    }


class FakeHa:
    """A kapcsolat: a módosítás a háttérszálán érvényesül, az új pillanatkép `deliver()`-kor jön meg."""

    def __init__(self):
        self.snapshot, self.listeners, self.pending = snapshot(), [], []

    def add_listener(self, fn):
        self.listeners.append(fn)

    def remove_listener(self, fn):
        self.listeners.remove(fn)

    def has_token(self):
        return True

    def later(self, change):
        self.pending.append(change)

    def deliver(self):
        snap = copy.deepcopy(self.snapshot)
        while self.pending:
            self.pending.pop(0)(snap)
        self.snapshot = snap
        for fn in list(self.listeners):
            fn("snapshot", snap)

    def set_outside(self, eid):
        self.later(lambda s: s["temps"].update(outside=eid or None))

    def set_weather(self, key):
        self.later(lambda s: s["weather"].update(choice=key))

    def set_here(self, area):
        self.later(lambda s: s.update(here=area or None))

    def set_thermometer(self, eid, on):
        self.later(lambda s: s["temps"].update(page=[e for e in s["temps"]["page"] if on or e != eid]))

    def hide(self, key):
        self.later(lambda s: s["tiles"].pop(key))


class SettingsBack(unittest.TestCase):
    def setUp(self):
        ctx = _fake_gtk.loaded("settings_frame", "ds", "settings", "netops", "net_model", "services_ui", "speaker", "locate", "android",
                               "ha_weather", "wallpaper")
        self.loop, self.mods = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        settings = self.mods["settings"]
        self.cfg = settings.load("nincs-ilyen.json")
        self.cfg["tiles"] = [{"id": "a", "name": "Alfa", "type": "webapp", "url": "https://a.example", "enabled": True},
                             {"id": "b", "name": "Béta", "type": "webapp", "url": "https://b.example", "enabled": True}]
        self.scans, self.commands = [], []
        speaker = {"duck_mode": "pause", "duck_level": 50, "volume": 80, "port": 8124, "token": ""}
        svc = self.mods["services_ui"]
        for target, name, value in (
                (settings, "save", lambda *_a, **_k: None), (settings, "has_ha_token", lambda: True),
                (self.mods["speaker"], "load_config", lambda: dict(speaker)),
                (self.mods["speaker"], "save_config", lambda c: speaker.update(c) or dict(speaker)),
                (self.mods["speaker"], "load_last_play", dict),
                (svc, "_run", lambda *_a, **_k: (0, "active", "")), (svc, "current_ip", lambda **_k: "192.0.2.1"),
                (svc, "read_ssh_status", lambda _m: {"active": True, "password_auth": True, "pairing_until": 0, "pairing_restore": True}),
                (svc, "parse_authorized_keys", list), (svc, "is_wayvnc_running", lambda: True), (svc, "detect_vnc_clients", lambda: 0),
                (svc, "conn_target", lambda *_a: ("user", "192.0.2.1", "gep", "192.0.2.1")),
                (self.mods["netops"], "wifi_scan", self._wifi_scan), (self.mods["netops"], "bt_devices", self._bt_scan),
                (self.mods["netops"], "bt_list", lambda *_a: list(self.bt)),
                (self.mods["android"], "detailed_status", lambda *_a, **_k: "stopped"),
                (self.mods["wallpaper"], "thumbnail_path", lambda *_a, **_k: None), (self.mods["wallpaper"], "list_user_pictures", list),
                (self.mods["android"], "sync_desktop_visibility", lambda *_a: None)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("subprocess.run", lambda *_a, **_k: types.SimpleNamespace(returncode=0, stdout="", stderr=""))
        p.start()
        self.addCleanup(p.stop)
        self.nets = {"Alfa-net": {"signal": 80, "secured": True, "active": True}, "Béta-net": {"signal": 60, "secured": True, "active": False}}
        self.bt = [("AA:BB", "Hangszóró", "connected"), ("CC:DD", "Fejhallgató", "paired")]
        self.ha = FakeHa()
        self.app = self._app()
        self.f = self.mods["settings_frame"].SettingsFrame(self.app, self._module())
        self.app.settings_frame = self.f
        for key in self.f.cats:
            self.f._ensure(key)

    # -------------------------------------------------- az app többi része
    def _wifi_scan(self, _run, _rescan):
        self.scans.append("wifi")
        return copy.deepcopy(self.nets), {"Alfa-net": "u1", "Béta-net": "u2"}, ""

    def _bt_scan(self, _run):
        self.scans.append("bt")
        return {}, {}, {}

    def _module(self):
        def run_async(cmd, done=None, timeout=30):
            self.commands.append(cmd)
            if done is not None and "modes" not in cmd:
                self.loop.add(done, 0, "", "")
        clear = self.mods["ds"].clear_box
        return types.SimpleNamespace(
            SETTINGS=self.cfg, DISPLAY_SCRIPT="display.py", CLOCK_TRIAL="", FAN_STEPS=(0, 10, 20), FAN_SAFE_TEMP=80, ERR_LOG="",
            BOOT_LOG="", HONAPOK=["január"], NAPOK=["hétfő"] * 7, SPEED_MB=1, THERMAL="", VCG_ROOT="",
            display_state=lambda: {"mode": "1280x720", "scale_factor": 1.0}, now=lambda: NOW, hm=lambda t: t.strftime("%H:%M"),
            sun_events=lambda _d: (NOW.replace(hour=7), NOW.replace(hour=16)), read_int=lambda _p: None, read_kv=lambda _p: {},
            clock_model=lambda k: ((1500, 2400), 2400 if k == "cpu" else 960), version_text=lambda: "0.7.0 (teszt)", clear=clear,
            run=lambda *_a, **_k: (0, "enabled", ""), run_async=run_async, spawn=self.commands.append, root_cmd=lambda *a: list(a),
            fan_state=lambda: (None, None, None, None), set_osk_visible=lambda *_a: None, wifi_connect=lambda *_a: (0, "", ""), num=str,
            load_json=lambda *_a, **_k: {})

    def _app(self):
        W = _fake_gtk.Widget
        app = types.SimpleNamespace(
            start_photo_frame=lambda *_a: None, apply_nav_align=lambda *_a: None, apply_wallpaper=lambda *_a: None,
            _android_start=lambda: None, _android_stop=lambda: None, _vol_read=lambda *_a: None, _speed_start=lambda: None,
            ha=self.ha, st_bt=W(label="Hangszóró"), wifi_state=("Alfa-net", 80), volume=50, muted=False, android="stopped",
            quick_settings=None, brightness_ctl=None, nav=None, win=None, announce=None, audio_monitor=None, vol_popover=None,
            android_sleep=None, photo_frame=None, dock_mgr=None, load_error_msg=None, updates_panel=mock.MagicMock(),
            nav_mode=types.SimpleNamespace(on=False, touch=True, listeners=[], choose=lambda _k: True), home_panel=None,
            dock=types.SimpleNamespace(on=False, where=lambda: "a kezdőlapon"),
            stack=types.SimpleNamespace(get_visible_child_name=lambda: "settings"), _recolor=lambda: None,
            _poll_status=lambda **_k: None, current_ds_theme=lambda: "dark", _fan_set=lambda *_a: None)
        app.updates_panel.widget = W()
        app.updates_panel.summary_text.return_value = "Naprakész"
        app.updates_panel.has_linux_update.return_value = app.updates_panel.has_app_update.return_value = False

        def set_wifi_state(ssid, signal):
            app.wifi_state = (ssid, signal)
            self.f.refresh_rail()

        def set_bt_state(names):
            app.st_bt.set_label(names[0] if names else "Nincs csatlakoztatva")
            self.f.refresh_rail()
        app.set_wifi_state, app.set_bt_state = set_wifi_state, set_bt_state
        net = app.net = self.mods["net_model"].NetModel(lambda *_a, **_k: (0, "", ""), self.loop.add, aud=lambda: self.cfg["audio"],
                                                        popen=mock.MagicMock())
        net.on_known = lambda kind: set_wifi_state(*net.wifi_now()) if kind == "wifi" else set_bt_state(net.bt_names())
        return app

    # -------------------------------------------------- segédek
    def impl(self, key):
        return self.f.cats[key]["impl"]

    def goto(self, path, *subs):
        self.f.open(path)
        for sub in subs:
            self.f.push(sub)
        self.loop.background()

    @staticmethod
    def row(r):
        """(érték, alcím), ahogy a képernyőn áll."""
        return r.value.get_label(), r.sub.get_label()

    def rail(self, key):
        return self.f.cats[key]["sum"].get_label()

    # -------------------------------------------------- Home Assistant
    def ha_pages(self):
        return self.impl("szolgaltatasok").ha

    def test_outside_thermometer(self):
        """Az Időjárás és a Hőmérséklet lapról nyitva is; a pillanatkép visszalépés előtt vagy után jön meg."""
        for first, sub, row in (("ha_idojaras", "ha_kinti", lambda p: p.weather.out_row), ("ha_homerok", "ha_kinti", lambda p: p.thermo.out_row)):
            for late in (False, True):
                with self.subTest(page=first, late=late):
                    self.ha.snapshot = snapshot()
                    self.goto("szolgaltatasok", "ha", first, sub)
                    pages = self.ha_pages()
                    pages.thermo._pick("sensor.b")
                    if not late:
                        self.ha.deliver()
                    self.f.back()
                    if late:
                        self.assertEqual(self.row(row(pages))[0], "Nincs megadva")
                        self.ha.deliver()
                    self.assertEqual(self.row(row(pages))[0], "Udvari hőmérő")

    def test_weather_source(self):
        self.goto("szolgaltatasok", "ha", "ha_idojaras", "ha_idojaras_forras")
        w = self.ha_pages().weather
        w._pick("weather.b")
        self.ha.deliver()
        self.f.back()
        self.assertEqual(self.row(w.source_row)[0], "Állomás")
        self.goto("szolgaltatasok", "ha", "ha_idojaras", "ha_idojaras_forras")
        w._pick(self.mods["ha_weather"].OFF)
        self.ha.deliver()
        self.f.back()
        self.f.back()
        self.assertEqual(self.row(w.row)[0], "Ne mutassa")

    def test_devices_and_room(self):
        self.goto("szolgaltatasok", "ha", "ha_eszkozok")
        pages = self.ha_pages()
        self.ha.hide("light.b")
        self.ha.deliver()
        self.f.back()
        self.assertEqual(self.row(pages.dev_row)[0], "1 látszik")
        self.goto("szolgaltatasok", "ha", "ha_szoba")
        pages._pick_here("b")
        self.ha.deliver()
        self.f.back()
        self.assertEqual(self.row(pages.here_row)[0], "Béta")
        self.goto("szolgaltatasok", "ha", "ha_homerok")
        self.ha.set_thermometer("sensor.b", False)
        self.ha.deliver()
        self.f.back()
        self.assertEqual(self.row(pages.thermo.row)[0], "1 hőmérő")
        self.ha.snapshot["status"] = "retry"
        self.f.back()
        self.assertEqual(self.row(pages.row)[0], "Nincs kapcsolat")

    # -------------------------------------------------- Hálózat
    def test_wifi(self):
        self.goto("halozat", "wifi")
        net = self.impl("halozat")
        self.nets["Béta-net"]["active"], self.nets["Alfa-net"]["active"] = True, False
        with mock.patch.object(self.mods["netops"], "wifi_up", lambda *_a: (0, "", "")):
            net._open_net("Béta-net")
            net._net_op("up")
            self.loop.threads.pop(0)()
            self.loop.idle()                                   # a művelet kész, az új lista még nem jött meg
        self.assertEqual(net.nav.current(), "wifi")
        shown = _fake_gtk.texts(net.wifi_plate)
        self.assertEqual(shown[shown.index("Béta-net") + 1], "Csatlakozva")
        self.assertNotEqual(shown[shown.index("Alfa-net") + 1], "Csatlakozva")
        self.f.back()
        self.assertEqual(self.row(net.wifi_row)[0], "Béta-net")
        self.assertIn("Béta-net", self.rail("halozat"))

    def test_bluetooth(self):
        self.goto("halozat", "bluetooth")
        net = self.impl("halozat")
        with mock.patch.object(self.mods["netops"], "bt_disconnect", lambda *_a: (True, "")):
            net._open_bt("AA:BB")
            net._bt_op("AA:BB", "disconnect")
            self.loop.threads.pop(0)()
            self.loop.idle()
        if net.nav.current() == "eszkoz":
            self.f.back()
        shown = _fake_gtk.texts(net.bt_plate)
        self.assertEqual(shown[shown.index("Hangszóró") + 1], "Párosítva")
        self.f.back()
        self.assertEqual(self.row(net.bt_row)[0], "Nincs csatlakoztatva")
        self.assertNotIn("Hangszóró", self.rail("halozat"))

    def test_back_starts_no_scan_and_keeps_a_running_one(self):
        self.goto("halozat", "wifi")
        net, before = self.impl("halozat"), list(self.scans)
        net._open_net("Alfa-net")
        self.f.back()
        self.assertEqual((self.scans, self.loop.threads), (before, []))
        net.net.wifi_scan()                                    # keresés közben ki- és vissza
        self.assertTrue(net.net.wifi.scanning)
        net._open_net("Alfa-net")
        self.f.back()
        self.assertTrue(net.net.wifi.scanning)
        self.nets["Gamma-net"] = {"signal": 40, "secured": False, "active": False}
        self.loop.background()
        self.assertIn("Gamma-net", _fake_gtk.texts(net.wifi_plate))

    def test_switched_off_pages_say_so_and_never_switch_on(self):
        for sub, kind, plate, word in (("wifi", "wifi", "wifi_plate", "A WiFi ki van kapcsolva"),
                                       ("bluetooth", "bt", "bt_plate", "A Bluetooth ki van kapcsolva")):
            net = self.impl("halozat")
            asked = []
            net.net.run = lambda cmd, *_a, **_k: (asked.append(cmd), (0, {"nmcli": "disabled", "bluetoothctl": "Powered: no"}[cmd[0]], ""))[1]  # noqa: B023
            self.goto("halozat", sub)
            self.assertIn(word, _fake_gtk.texts(getattr(net, plate)))
            row = net.wifi_switch if kind == "wifi" else net.bt_switch
            self.assertFalse(row.switch.get_active())
            self.assertFalse([c for c in asked if c[-1] == "on"], "magától nem kapcsol")
            net.net.run = lambda *_a, **_k: (1, "", "nem megy")
            row._tap()
            self.assertTrue(net.net.radio(kind).on, "rögtön átáll")
            self.loop.background()
            self.assertFalse(row.switch.get_active(), "nem sikerült, visszaállt")

    # -------------------------------------------------- Szolgáltatások
    def test_token(self):
        self.goto("szolgaltatasok", "bemondasok", "token")
        svc = self.impl("szolgaltatasok")
        svc.tok_entry.set_text("titok")
        svc._token_submit()
        self.assertEqual(self.row(svc.spk_tok_row)[0], "van")
        self.assertIn("Bearer", self.row(svc.spk_auth)[1])
        self.assertEqual(svc.tok_entry.get_text(), "")
        svc._speaker_duck_mode("duck")
        self.f.back()
        self.assertIn("lehalkul", self.row(svc.row_spk)[1])
        self.loop.background()
        self.assertIn("lehalkul", self.row(svc.row_spk)[1])

    def test_file_sharing(self):
        self.goto("szolgaltatasok")
        svc = self.impl("szolgaltatasok")
        self.assertEqual(self.row(svc.row_smb)[0], "Fut")
        self.goto("szolgaltatasok", "smb")
        svc._smb_disable()
        self.f.back()                                          # az eredmény csak a visszalépés után jön meg
        self.loop.idle()
        self.assertEqual(self.row(svc.row_smb)[0], "Áll")
        self.assertNotIn("SMB", self.rail("szolgaltatasok"))
        self.goto("szolgaltatasok/smb")
        svc._smb_show(False)
        svc._smb_ask(changing=False)
        svc.smb_entry.set_text("hosszujelszo")
        svc._smb_submit()
        self.assertEqual(svc.nav.current(), "smb")
        self.loop.threads.pop()()
        self.loop.idle()
        self.assertTrue(svc.smb_switch.switch.get_active())
        self.f.back()
        self.assertEqual(self.row(svc.row_smb)[0], "Fut")
        self.assertIn("SMB", self.rail("szolgaltatasok"))

    # -------------------------------------------------- a többi kategória
    def test_android_factory_apps(self):
        self.goto("android", "gyari")
        cat = self.impl("android")
        pkg, label = self.mods["android"].DEFAULT_DISABLED_APPS[0]
        cat._factory_set(pkg, label, True)
        self.f.back()
        self.assertTrue(self.row(cat.factory_row)[0].startswith("1 / "))

    def test_tile_and_icon(self):
        self.goto("kezdolap")
        cat = self.impl("kezdolap")
        cat.open_edit(0)
        cat.ed_name.set_text("Gamma")
        cat._open_icon_picker()
        cat._pick_icon("builtin:radio")
        if cat.nav.current() == "ikon":
            self.f.back()
        self.assertEqual(cat.nav.current(), "csempe")
        self.assertNotEqual(self.row(cat.icon_row)[0], "Alapértelmezett")
        self.assertEqual(cat.ed_name.get_text(), "Gamma", "a félbehagyott szöveg megmarad")
        cat._edit_save()
        self.assertIn("Gamma", _fake_gtk.texts(cat.tiles_plate))
        cat.open_edit(1)
        cat._edit_delete()
        self.assertNotIn("Béta", _fake_gtk.texts(cat.tiles_plate))
        self.assertEqual(self.rail("kezdolap"), "1 csempe")

    def test_resolution(self):
        self.goto("kijelzo", "felbontas")
        f = self.f
        modes = [{"w": 1280, "h": 720}, {"w": 1920, "h": 1080}]
        f._disp_show({"current": (1280, 720, 60), "modes": modes})
        f._disp_set(modes[1])
        f.back()
        self.assertEqual(self.row(f.res_row)[0], "1920×1080")
        self.assertIn("1920×1080", self.rail("kijelzo"))
        f._disp_show({"current": (1280, 720, 60), "modes": modes})       # még a régi mód él
        self.assertEqual(self.row(f.res_row)[0], "1920×1080")
        with mock.patch("time.monotonic", lambda: 1e9):                  # nem jött létre: a valódi mód látszik
            f._disp_show({"current": (1280, 720, 60), "modes": modes})
        self.assertEqual(self.row(f.res_row)[0], "1280×720")

    def test_place_and_timezone(self):
        self.goto("hely_ido", "hely")
        cat = self.impl("hely_ido")
        cat._ask_ha()
        self.f.back()
        with mock.patch.object(self.mods["locate"], "by_home_assistant", lambda _u: ("Teszthely", 48.0, 20.0, None)):
            self.loop.background()                                       # a válasz a visszalépés után
        self.assertEqual(self.row(cat.loc_row)[0], "Teszthely")
        self.assertIn("Teszthely", self.rail("hely_ido"))
        self.goto("hely_ido", "idozona")
        cat.set_timezone("Europe/London", lambda _t: None)
        self.f.back()
        self.assertIn("Europe/London", self.row(cat.tz_row)[1])

    def test_system_pages(self):
        cat = self.impl("rendszer")
        cat.clock_show = lambda: None                                      # a próba állása itt nem számít
        self.goto("rendszer", "orajel")
        self.f.m.clock_model = lambda _k: ((1500,), 1500)
        self.app.updates_panel.summary_text.return_value = "2 frissítés"
        self.f.back()
        self.assertIn("1500", self.row(cat.clk_row)[0])
        self.assertEqual(self.row(cat.upd_row)[1], "2 frissítés")

    # -------------------------------------------------- általános szabály
    def test_every_nested_category_repaints_on_return(self):
        """Új aloldal sem maradhat ki: akinek van, annak kötelező az `on_return`, és minden lapra hibátlanul lefut."""
        for key, c in self.f.cats.items():
            subs = [k._props["stack_name"] for k in c["nav"].stack._kids if k._props["stack_name"] != c["nav"].root]
            if not subs or c["impl"] is None:
                continue
            with self.subTest(category=key):
                self.assertTrue(callable(getattr(c["impl"], "on_return", None)))
                self.f.open(key)
                for sub in subs:
                    c["impl"].on_return(sub)

    def test_page_that_stayed_open_is_fresh_when_settings_reopen(self):
        self.goto("szolgaltatasok", "ha")
        self.ha.snapshot["here"] = "b"
        self.f.on_show()
        self.assertEqual(self.row(self.ha_pages().here_row)[0], "Béta")

    def test_settings_close_button_goes_home_and_guards_double_tap_and_modal(self):
        calls = []
        page = ["settings"]
        self.app.stack = types.SimpleNamespace(get_visible_child_name=lambda: page[0])
        self.app.home_page = _fake_gtk.Widget()

        def go_home(reason="home_btn"):
            calls.append(reason)
            page[0] = "home"

        self.app.nav = types.SimpleNamespace(
            go_home=go_home,
            state=types.SimpleNamespace(set_settings_path=lambda *_a: None),
        )
        # Aloldalról is egyből Kezdőlapra visz
        self.goto("kijelzo", "felbontas")
        self.assertIn("ds-settings-sheet", self.f.sheet.get_css_classes())
        self.f.close_btn.emit("clicked")
        self.assertEqual(calls, ["settings_close"])
        self.assertEqual(page[0], "home")
        # Dupla koppintás nem hívja meg újra
        self.f.close_btn.emit("clicked")
        self.assertEqual(calls, ["settings_close"])
        # Ha mégis settingsen állna, 0,45 mp-en belül a dupla koppintás nem hat
        page[0] = "settings"
        self.f.close_btn.emit("clicked")
        self.assertEqual(calls, ["settings_close"])
        # Nyitott modal fölött nem működik
        self.f._close_ts = 0.0
        modal = self.mods["ds"].Modal()
        modal.open()
        try:
            self.f.close_btn.emit("clicked")
            self.assertEqual(calls, ["settings_close"])
        finally:
            modal.close(immediate=True)
        # Modal bezárása után főlapról is bezár
        self.goto("kijelzo")
        self.f.close_btn.emit("clicked")
        self.assertEqual(calls, ["settings_close", "settings_close"])

    def test_about_logo_follows_theme_and_accent(self):
        design = self.mods["ds"].design
        self.addCleanup(design.use_accent, {})
        sysc = self.impl("rendszer")
        self.f.set_theme("dark")
        design.use_accent({"display": {"accent": "mono"}})
        self.f.set_theme("dark")
        self.assertEqual((sysc.about_logo.stroke, sysc.about_logo.dot), ("#111416", "#111416"))
        design.use_accent({"display": {"accent": "cobalt"}})
        self.f.set_theme("dark")
        self.assertEqual((sysc.about_logo.stroke, sysc.about_logo.dot), ("#ffffff", "#ffffff"))
        self.assertEqual(self.f.close_icon.color, design.palette("dark")["fg"])
        self.f.set_theme("light")
        self.assertEqual(self.f.close_icon.color, design.palette("light")["fg"])


if __name__ == "__main__":
    unittest.main()
