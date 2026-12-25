"""Home Assistant kapcsolat, eszközlista és kulcskezelés az ál-kiszolgálóval (35. kör)."""
import _helpers  # noqa: F401  (saját HOME, src az útvonalon)

import json
import os
import stat
import tempfile
import threading
import time
import unittest
from unittest import mock

import _fake_ha as fake
import event_log
import ha_client
import ha_model as model
import ha_store as store
import ha_ws
import settings as pth_settings


def wait_for(fn, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return bool(fn())


def layout(house, prefs=None):
    return model.build(house.areas, house.devices, house.entities, house.states,
                       prefs or store.Prefs(os.devnull + "-nincs"))


def by_name(lay, name):
    hits = [t for t in lay.tiles.values() if t.name == name]
    assert len(hits) == 1, (name, len(hits))
    return hits[0]


class Address(unittest.TestCase):
    def test_forms(self):
        for raw, want in (("ha.local", "http://ha.local:8123"), (" 10.0.0.5:81 ", "http://10.0.0.5:81"),
                          ("http://ha.local:8123/lovelace/0?x=1", "http://ha.local:8123"),
                          ("https://ha.example.com", "https://ha.example.com"),
                          ("wss://ha.example.com:444/api", "https://ha.example.com:444"),
                          ("[fd00::1]", "http://[fd00::1]:8123")):
            self.assertEqual(ha_ws.normalize_address(raw), want)
        self.assertEqual(ha_ws.ws_target("https://ha.example.com"), ("ha.example.com", 443, True))
        self.assertEqual(ha_ws.ws_target("ha.local"), ("ha.local", 8123, False))

    def test_bad(self):
        for raw in ("", None, "ha local", "ftp://ha", "http://", "http://a:b@ha", "ha:99999", "x\ny"):
            self.assertIsNone(ha_ws.normalize_address(raw), raw)

    def test_mask_round_trip(self):
        for n in (0, 1, 3, 4, 5, 1000):
            data = bytes(i % 251 for i in range(n))
            self.assertEqual(ha_ws._mask(ha_ws._mask(data, b"\x01\x00\xff\x80"), b"\x01\x00\xff\x80"), data)


class Settings(unittest.TestCase):
    """Egyetlen közös cím van; a korábbi külön kapcsolati cím csak kulccsal együtt nyer."""

    def load(self, data, key=False):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "settings.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f)
            if key:
                store.save_token(fake.make_token(), pth_settings.ha_token_path(p))
            return pth_settings.load(p)

    def test_default(self):
        cfg = pth_settings.defaults()
        self.assertNotIn("home_assistant", cfg)
        self.assertEqual(pth_settings.ha_url(cfg), "http://homeassistant.local:8123")
        self.assertEqual(pth_settings.ha_url({}), pth_settings.DEFAULT_HA_URL)

    def test_old_connection_address_wins_only_with_a_key(self):
        old = {"home_assistant_url": "http://web.local:8123", "home_assistant": {"address": "http://ha.local:81"}}
        for key, want in ((True, "http://ha.local:81"), (False, "http://web.local:8123")):
            cfg = self.load(old, key)
            self.assertEqual(pth_settings.ha_url(cfg), want)
            self.assertNotIn("home_assistant", cfg)
        for bad in ({"address": ""}, {"address": "file:///etc/passwd"}, "x"):
            self.assertEqual(pth_settings.ha_url(self.load({**old, "home_assistant": bad}, True)),
                             "http://web.local:8123")
        self.assertEqual(pth_settings.ha_url(self.load({"home_assistant": {"address": ""}}, True)),
                         pth_settings.DEFAULT_HA_URL)

    def test_nothing_loads_without_a_key(self):
        ns = _helpers.load_defs("ha_service.py", ["start_later", "address"], {
            "pth_settings": mock.Mock(has_ha_token=lambda: False, ha_url=pth_settings.ha_url)})
        with mock.patch.object(threading, "Thread") as th:
            ns["start_later"](None, pth_settings.defaults())
            th.assert_not_called()
            ns["pth_settings"].has_ha_token = lambda: True
            ns["start_later"](None, pth_settings.defaults())
            th.assert_called_once()


class Token(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "ha-token.json")

    def test_only_a_real_key_shape_is_accepted(self):
        tok = fake.make_token()
        self.assertEqual(store.clean_token(f"  {tok[:40]}\n{tok[40:]}\r\n"), tok)
        for raw in ("", None, "titkosjelszo", "a.b.c", tok + ".x" * 3, "x" * 200):
            self.assertIsNone(store.clean_token(raw))

    def test_file_is_private_and_removable(self):
        tok = fake.make_token()
        store.save_token(tok, self.path)
        self.assertEqual(store.load_token(self.path), tok)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
            os.chmod(self.path, 0o644)
            store.load_token(self.path)
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        store.delete_token(self.path)
        store.delete_token(self.path)
        self.assertIsNone(store.load_token(self.path))

    def test_log_filter_hides_the_key(self):
        tok = fake.make_token()
        self.assertNotIn(tok, event_log.sanitize_log_text(f"valami {tok} vége"))

    def test_uninstall_removes_the_whole_config_dir(self):
        with open(os.path.join(_helpers.SRC, "pi5-touch-home-uninstall"), encoding="utf-8") as f:
            self.assertIn('rm -rf "$H/.config/pi5-touch-home"', f.read())
        self.assertTrue(store.token_path().startswith(os.path.dirname(pth_settings.settings_path())))


class Filter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.house = fake.demo_house()
        cls.lay = layout(cls.house)
        cls.names = [t.name for t in cls.lay.visible()]

    def test_four_hundred_entities_become_a_short_list(self):
        self.assertEqual(len(self.house.states), 400)
        self.assertEqual(len(self.names), 53)
        self.assertEqual(len(set(self.names)), 53)

    def test_one_device_is_one_tile(self):
        t = by_name(self.lay, "Hőmérő nappali")
        self.assertEqual(set(t.readings), {"temperature", "humidity", "battery"})
        plug = by_name(self.lay, "Tévé")
        self.assertEqual((plug.kind, plug.readings["power"]), ("outlet", "sensor.dugalj_0_power"))
        self.assertNotIn("temperature", plug.readings)      # a diagnosztikai hőmérő nem mérés
        smoke = by_name(self.lay, "Füstérzékelő")
        self.assertEqual({e.cls for e in smoke.alarms}, {"smoke", "carbon_monoxide"})
        fan = by_name(self.lay, "Mennyezeti ventilátor")
        self.assertEqual([e.id for e in fan.extras], ["light.ventilator"])

    def test_every_channel_is_a_tile_with_its_own_meter(self):
        left, right = by_name(self.lay, "Falikapcsoló bal"), by_name(self.lay, "Falikapcsoló jobb")
        self.assertEqual(left.readings["power"], "sensor.fali_1_1_power")
        self.assertEqual(right.readings["power"], "sensor.fali_1_2_power")

    def test_what_must_not_show(self):
        shown = {t.main.id for t in self.lay.visible()}
        domains = {model.domain_of(e) for e in shown}
        self.assertFalse(domains & {"media_player", "lock", "automation", "script", "scene", "camera",
                                    "update", "input_boolean", "button", "device_tracker"})
        for eid in ("switch.dugalj_0_led", "switch.hirdetesszuro", "cover.garazskapu", "light.rejtett_1",
                    "switch.letiltott", "binary_sensor.mozgas_0", "sensor.telefon_0_battery"):
            self.assertNotIn(eid, shown)

    def test_hidden_but_switchable_are_listed(self):
        rest = {t.main.id for t in self.lay.tiles.values() if not t.default}
        self.assertLessEqual({"lock.bejarat", "media_player.hangszoro_0", "automation.auto_0",
                              "cover.garazskapu", "switch.dugalj_0_led", "light.osszes_lampa"}, rest)
        self.assertNotIn("switch.letiltott", rest)
        self.assertNotIn("button.dugalj_0_restart", rest)

    def test_group_shows_only_when_its_members_are_hidden(self):
        self.assertIn("Előszoba csillár", self.names)
        self.assertNotIn("Összes lámpa", self.names)

    def test_rooms(self):
        rooms = list(dict.fromkeys(t.area for t in self.lay.visible()))
        self.assertEqual(rooms, ["nappali", "konyha", "halo", "gyerek", "furdo", "eloszoba", "garazs", ""])

    def test_entity_room_wins_over_device_room(self):
        h = fake.House()
        h.area("a", "Alfa")
        h.area("b", "Béta")
        h.entity("light.x", "on", h.device("Lámpa", "a"))["area_id"] = "b"
        self.assertEqual([t.area for t in layout(h).visible()], ["b"])

    def test_room_temperature(self):
        h = self.house
        self.assertEqual(model.room_temperature(self.lay, "nappali", h.states.get), 21.5)
        self.assertEqual(model.room_temperature(self.lay, "konyha", h.states.get), 21.5)
        self.assertIsNone(model.room_temperature(self.lay, "eloszoba", h.states.get))

    def test_multi_zone_contacts_are_separate(self):
        h = fake.House()
        d = h.device("Riasztó")
        for i in range(3):
            h.entity(f"binary_sensor.zona_{i}", "on", d, f"Ablak {i}", attrs={"device_class": "window"})
        self.assertEqual(len(layout(h).visible()), 3)


class Names(unittest.TestCase):
    def test_short(self):
        self.assertEqual(model.short_name("Nappali lámpa", "Nappali"), "Lámpa")
        self.assertEqual(model.short_name("NAPPALI - Állólámpa", "Nappali"), "Állólámpa")
        self.assertEqual(model.short_name("Konyhai lámpa", "Konyha"), "Konyhai lámpa")
        self.assertEqual(model.short_name("Nappali", "Nappali"), "Nappali")

    def test_no_two_same_names_in_a_room(self):
        h = fake.House()
        h.area("n", "Nappali")
        for i, name in enumerate(("Nappali lámpa", "Lámpa", "Tévé", "Tévé")):
            h.entity(f"light.l{i}", "off", h.device(name, "n"))
        shorts = [t.short for t in layout(h).visible()]
        self.assertEqual(shorts, ["Nappali lámpa", "Lámpa", "Tévé", "Tévé (2)"])

    def test_renamed_entity_wins_over_device_name(self):
        h = fake.House()
        h.entity("light.x", "off", h.device("TRADFRI bulb"), name=None)
        h.entities[0]["name"] = "Olvasólámpa"
        h.states["light.x"]["attributes"]["friendly_name"] = "Olvasólámpa"
        self.assertEqual([t.name for t in layout(h).visible()], ["Olvasólámpa"])


class Texts(unittest.TestCase):
    def test_status(self):
        ns = _helpers.load_defs("settings_ha.py", ["REASONS", "status_text", "short_status"])
        text, short = ns["status_text"], ns["short_status"]
        off, on = {"status": "off"}, {"status": "connected", "counts": {"rooms": 7, "devices": 34}}
        self.assertEqual(text(on, True), "Kapcsolódva, 7 szoba, 34 eszköz")
        self.assertEqual(text(off, False), "Még nincs kulcs: illeszd be a Home Assistantból")
        for reason, part in (("name", "Rossz cím"), ("not_ha", "Rossz cím"), ("auth", "Rossz kulcs"),
                             ("unreachable", "Nem elérhető"), ("ismeretlen", "Megszakadt")):
            self.assertIn(part, text({"status": "disconnected", "reason": reason}, True))
        self.assertEqual([short(off), short({"status": "auth_failed"})], ["Nincs kulcs", "Rossz kulcs"])


class Favorites(unittest.TestCase):
    def setUp(self):
        self.house = fake.demo_house()
        self.prefs = store.Prefs(os.devnull + "-nincs")
        self.lay = layout(self.house, self.prefs)

    def names(self, suggested=()):
        return [self.lay.tiles[k].name for k in model.favorites(
            self.lay, self.prefs, suggested, 1000.0, self.house.states.get)]

    def key(self, name):
        return by_name(self.lay, name).key

    def test_order(self):
        self.prefs.star(self.key("Porszívó"))
        self.prefs.note_use(self.key("Hűtő"), 1000.0)
        self.prefs.note_use(self.key("Tévé"), 1000.0)
        self.prefs.note_use(self.key("Tévé"), 1000.0)
        got = self.names(["switch.dugalj_2", "media_player.hangszoro_0", "nincs.ilyen"])
        self.assertEqual(got[:5], ["Porszívó", "Kávéfőző", "Tévé", "Hűtő", "Nappali állólámpa"])
        self.assertEqual(len(got), 12)

    def test_removed_does_not_come_back(self):
        k = self.key("Nappali állólámpa")
        self.prefs.note_use(k, 1000.0)
        self.prefs.unstar(k)
        self.assertNotIn("Nappali állólámpa", self.names(["light.lampa_0"]))
        self.prefs.star(k)
        self.assertEqual(self.names()[0], "Nappali állólámpa")

    def test_old_use_fades(self):
        self.prefs.note_use("a", 0.0)
        self.assertAlmostEqual(self.prefs.use_score("a", 14 * 86400), 0.5)

    def test_prefs_survive_reload_and_bad_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = store.Prefs(os.path.join(d, "x.json"))
            p.star("r:1")
            p.unstar("r:2")
            p.set_visible("r:3", False, True)
            p.set_visible("r:4", True, False)
            p.set_visible("r:5", False, False)
            p.note_use("r:1", 5.0)
            p.save()
            q = store.Prefs(p.path)
            self.assertEqual(q.dump(), p.dump())
            self.assertEqual((q.hidden, q.shown), ({"r:3"}, {"r:4"}))
            with open(p.path, "w", encoding="utf-8") as f:
                json.dump({"starred": 5, "usage": {"a": [1]}, "hidden": [None, "k"]}, f)
            self.assertEqual((store.Prefs(p.path).starred, store.Prefs(p.path).hidden), ([], {"k"}))


class Plan(unittest.TestCase):
    def test_toggle_is_explicit(self):
        self.assertEqual(model.plan("light.x", {"state": "on"}, "toggle")[1], "turn_off")
        self.assertEqual(model.plan("switch.x", {"state": "off"}, "toggle")[1], "turn_on")
        self.assertEqual(model.plan("cover.x", {"state": "open"}, "toggle")[1], "close_cover")
        self.assertEqual(model.plan("lock.x", {"state": "locked"}, "toggle")[1], "unlock")
        self.assertEqual(model.plan("scene.x", {"state": "unknown"}, "toggle")[:2], ("scene", "turn_on"))
        self.assertIsNone(model.plan("light.x", {"state": "unavailable"}, "toggle"))
        self.assertIsNone(model.plan("sensor.x", {"state": "1"}, "toggle"))

    def test_levels(self):
        light = {"state": "on", "attributes": {"supported_color_modes": ["brightness"], "brightness": 128}}
        d, s, data, ex = model.plan("light.x", light, "level", 40)
        self.assertEqual((d, s, data), ("light", "turn_on", {"brightness_pct": 40}))
        self.assertTrue(ex.met({"state": "on", "attributes": {"brightness": 102}}))
        self.assertFalse(ex.met({"state": "on", "attributes": {"brightness": 128}}))
        self.assertEqual(model.plan("light.x", light, "level", 0)[1], "turn_off")
        self.assertIsNone(model.plan("light.x", {"state": "on", "attributes": {
            "supported_color_modes": ["onoff"]}}, "level", 40))
        heat = {"state": "heat", "attributes": {"temperature": 21, "min_temp": 5, "max_temp": 25}}
        self.assertEqual(model.plan("climate.x", heat, "level", 40)[2], {"temperature": 25})
        blind = {"state": "open", "attributes": {"current_position": 100}}
        self.assertTrue(model.plan("cover.x", blind, "level", 30)[3].met({"state": "closing"}))


class Live(unittest.TestCase):
    """A teljes kapcsolat az ál-kiszolgálóval."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.srv = fake.FakeHA(suggestions=["switch.dugalj_2"])
        self.srv.__enter__()
        self.addCleanup(self.srv.__exit__)
        self.logged = []
        self.ha = ha_client.HomeAssistant(log=self.logged.append,
                                          token_file=os.path.join(self.dir.name, "ha-token.json"),
                                          prefs_file=os.path.join(self.dir.name, "ha-devices.json"))
        self.addCleanup(self.ha.stop, 5)
        self.events = []
        self.ha.add_listener(lambda e, d: self.events.append((e, d)))
        for name, value in (("BACKOFF_S", (0.1, 0.2)), ("REGISTRY_GAP_S", 0.05), ("REBUILD_GAP_S", 0.05),
                            ("SLOW_S", 0.05), ("PREFS_SAVE_S", 0.05)):
            p = mock.patch.object(ha_client, name, value)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.assertEqual(self.logged, [])

    def connect(self):
        self.ha.set_token(self.srv.token)
        self.ha.start(self.srv.address)
        self.assertTrue(wait_for(lambda: self.snap["status"] == "connected" and self.snap["favorites"]))

    @property
    def snap(self):
        return self.ha.snapshot

    def tile(self, eid):
        return next((t for t in self.snap["tiles"].values() if t["entity_id"] == eid), None)

    def failures(self):
        return [d["reason"] for e, d in self.events if e == "failed"]

    def test_nothing_runs_without_address_or_key(self):
        before = threading.active_count()
        self.ha.start(self.srv.address)
        self.ha.set_token(self.srv.token)
        self.ha.start("")
        self.ha.act("x", "toggle")
        self.assertEqual((self.snap["status"], threading.active_count()), ("off", before))
        self.assertEqual(self.srv.connects, 0)

    def test_all_lights_off(self):
        self.connect()
        lit = {e for e, st in self.srv.house.states.items() if e.startswith("light.") and st["state"] == "on"}
        self.ha.lights_off()
        self.assertTrue(wait_for(lambda: self.snap["summary"]["lights_on"] == 0))
        off = [c for c in self.srv.calls if c[:2] == ("light", "turn_off")]
        self.assertTrue(off)
        self.assertLessEqual({c[2] for c in off}, lit)
        self.assertEqual({c[0] for c in self.srv.calls}, {"light"})
        self.ha.stop(5)
        self.assertEqual(store.Prefs(self.ha.prefs_file).usage, {})     # nem számít használatnak

    def test_sync_and_favorites(self):
        self.connect()
        self.assertEqual(self.snap["counts"], {"rooms": 7, "devices": 53})
        self.assertEqual(self.snap["summary"]["lights_on"], 3)
        self.assertEqual(self.snap["tiles"][self.snap["favorites"][0]]["name"], "Kávéfőző")
        self.assertEqual(len(self.snap["favorites"]), 12)
        self.assertFalse(self.snap["stale"])

    def test_without_suggestions_too(self):
        self.srv.suggestions = None
        self.connect()
        self.assertEqual(self.snap["tiles"][self.snap["favorites"][0]]["name"], "Nappali állólámpa")

    def test_wrong_key_is_tried_once(self):
        self.ha.set_token(fake.make_token("rossz"))
        self.ha.start(self.srv.address)
        self.assertTrue(wait_for(lambda: self.snap["status"] == "auth_failed"))
        self.ha.network_changed()
        time.sleep(0.6)
        self.assertEqual(self.srv.auths, [False])

    def test_verify_does_not_touch_saved_state(self):
        got = []
        for tok, address in ((self.srv.token, self.srv.address), (None, self.srv.address),
                             (fake.make_token("rossz"), self.srv.address), (None, "http://127.0.0.1:1")):
            self.ha.verify(address, tok, got.append)
            n = len(got)
            wait_for(lambda n=n: len(got) > n or len(got) == 4)
        self.assertTrue(wait_for(lambda: len(got) == 4))
        self.assertCountEqual(got, [None, None, "auth", "unreachable"])
        self.assertFalse(self.ha.has_token())

    def test_live_changes(self):
        self.connect()
        self.srv.state("light.lampa_1", "on", brightness=255)
        self.assertTrue(wait_for(lambda: self.snap["summary"]["lights_on"] == 4))
        self.assertEqual(self.tile("light.lampa_1")["level"]["value"], 100)
        self.assertEqual(self.snap["summary"]["rooms"]["nappali"], 2)
        self.srv.state("binary_sensor.viz_0", "on")
        self.assertTrue(wait_for(lambda: self.snap["summary"]["alarms"]))
        self.assertEqual(self.snap["summary"]["alarms"][0]["kind"], "water")
        self.srv.state("sensor.homero_nappali_temperature", "23.1")
        self.assertTrue(wait_for(lambda: self.snap["rooms"][0]["temperature"] == 23.1))

    def test_rename_remove_and_new_device(self):
        self.connect()
        key = self.tile("light.lampa_2")["key"]
        self.ha.set_favorite(key, True)
        self.srv.rename("light.lampa_2", "Sarokfény")
        self.assertTrue(wait_for(lambda: self.tile("light.lampa_2")["name"] == "Sarokfény"))
        self.assertEqual(self.snap["favorites"][0], key)
        self.srv.remove("light.lampa_2")
        self.assertTrue(wait_for(lambda: self.tile("light.lampa_2") is None))
        self.assertNotIn(key, self.snap["favorites"])

        def add(h):
            h.entity("switch.uj", "off", h.device("Új konnektor", "konyha"))
            self.srv._set("switch.uj", "off")
        self.srv.edit(add, "device_registry_updated", "entity_registry_updated")
        self.assertTrue(wait_for(lambda: (self.tile("switch.uj") or {}).get("room") == "konyha"))

    def test_switching_shows_at_once_then_confirms(self):
        self.srv.delay = 0.3
        self.connect()
        key = self.tile("light.lampa_1")["key"]
        self.ha.act(key, "toggle")
        self.assertTrue(wait_for(lambda: self.tile("light.lampa_1")["on"], 0.25))
        self.assertEqual(self.srv.house.states["light.lampa_1"]["state"], "off")
        self.assertTrue(wait_for(lambda: self.srv.house.states["light.lampa_1"]["state"] == "on"))
        self.assertTrue(wait_for(lambda: not self.ha._core.pending))
        self.assertTrue(self.tile("light.lampa_1")["on"])
        self.assertEqual(self.failures(), [])

    def test_rejected_and_silent_calls_fall_back(self):
        self.connect()
        self.srv.rejected.add("light.lampa_1")
        self.srv.muted.add("light.lampa_2")
        self.ha.act(self.tile("light.lampa_1")["key"], "toggle")
        self.assertTrue(wait_for(lambda: self.failures() == ["rejected"]))
        self.assertTrue(wait_for(lambda: not self.tile("light.lampa_1")["on"]))
        with mock.patch.object(ha_client, "CONFIRM_S", 0.3):
            self.ha.act(self.tile("light.lampa_2")["key"], "toggle")
            self.assertTrue(wait_for(lambda: self.tile("light.lampa_2")["on"]))
            self.assertTrue(wait_for(lambda: self.failures() == ["rejected", "timeout"]))
        self.assertTrue(wait_for(lambda: not self.tile("light.lampa_2")["on"]))

    def test_dragged_slider_is_thinned_and_last_value_wins(self):
        self.connect()
        key = self.tile("light.lampa_0")["key"]
        for v in range(1, 81):
            self.ha.act(key, "level", v)
            time.sleep(0.01)
        self.assertTrue(wait_for(lambda: self.srv.calls and self.srv.calls[-1][3] == {"brightness_pct": 80}))
        self.assertLessEqual(len(self.srv.calls), 6)
        self.assertTrue(wait_for(lambda: self.tile("light.lampa_0")["level"]["value"] == 80))

    def test_outage_keeps_last_state_and_resyncs(self):
        self.connect()
        self.srv.down()
        self.assertTrue(wait_for(lambda: self.snap["status"] == "disconnected" and self.snap["stale"]))
        self.assertEqual(self.snap["counts"]["devices"], 53)
        self.ha.act(self.tile("light.lampa_1")["key"], "toggle")
        self.assertTrue(wait_for(lambda: self.failures() == ["offline"]))
        self.srv.house.states["light.lampa_1"]["state"] = "on"
        self.srv.up()
        self.assertTrue(wait_for(lambda: self.snap["status"] == "connected"))
        self.assertTrue(self.tile("light.lampa_1")["on"])

    def test_network_return_reconnects_at_once(self):
        self.connect()
        with mock.patch.object(ha_client, "BACKOFF_S", (60,)):
            self.srv.down()
            self.assertTrue(wait_for(lambda: self.snap["status"] == "disconnected"))
            self.srv.up()
            time.sleep(0.2)
            self.assertEqual(self.snap["status"], "disconnected")
            self.ha.network_changed()
            self.assertTrue(wait_for(lambda: self.snap["status"] == "connected", 3))

    def test_dead_connection_is_noticed(self):
        with mock.patch.object(ha_client, "PING_S", 0.2), mock.patch.object(ha_client, "PONG_S", 0.3):
            self.connect()
            self.assertTrue(wait_for(lambda: self.srv.pings))
            self.srv.silent = True
            self.assertTrue(wait_for(lambda: self.snap["status"] == "disconnected"))
            self.srv.silent = False
            self.assertTrue(wait_for(lambda: self.snap["status"] == "connected"))

    def test_hide_show_and_unfavorite(self):
        self.connect()
        lamp, lock = self.tile("light.lampa_0")["key"], None
        for i in self.snap["catalog"]["hidden"]:
            lock = i["key"] if i["name"] == "Okoszár" else lock
        self.ha.set_visible(lamp, False)
        self.ha.set_visible(lock, True)
        self.assertTrue(wait_for(lambda: self.tile("light.lampa_0") is None and self.tile("lock.bejarat")))
        self.assertEqual(self.snap["summary"]["lights_on"], 2)
        fav = self.snap["favorites"]
        self.ha.set_favorite(fav[1], False)
        self.assertTrue(wait_for(lambda: fav[1] not in self.snap["favorites"]))
        self.assertEqual(self.snap["favorites"], [fav[0], *fav[2:]])      # a többi nem ugrik
        self.ha.stop(5)
        saved = store.Prefs(self.ha.prefs_file)
        self.assertEqual((saved.hidden, saved.shown, saved.removed), ({lamp}, {lock}, {fav[1]}))

    def test_key_never_reaches_logs_or_other_files(self):
        with mock.patch.object(event_log, "log_event") as log:
            self.connect()
            self.srv.drop()
            wait_for(lambda: self.srv.connects > 1)
            self.ha.stop(5)
        self.assertNotIn(self.srv.token, repr(log.call_args_list) + repr(self.events) + repr(self.snap))
        for name in os.listdir(self.dir.name):
            if name != "ha-token.json":
                with open(os.path.join(self.dir.name, name), encoding="utf-8") as f:
                    self.assertNotIn(self.srv.token, f.read())

    def test_clear_token_stops_everything(self):
        self.connect()
        thread = self.ha._core.thread
        self.ha.clear_token()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual((self.snap["status"], self.ha.has_token()), ("off", False))


if __name__ == "__main__":
    unittest.main()
