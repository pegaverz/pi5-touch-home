"""Részletablakok, kizárt szobák, a Kedvencek szabályai és a megerősítés (36b), kitalált házzal."""
import _helpers  # noqa: F401  (saját HOME, src az útvonalon)

import json
import os
import re
import tempfile
import time
import unittest
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from unittest import mock

import _fake_ha as fake
import design
import ha_client
import ha_model as model
import ha_store as store
import ha_text as text
import home_color
import theme
from test_home_assistant import layout, wait_for

NONE = os.devnull + "-nincs"


def ago(seconds):
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


class Case(unittest.TestCase):
    def setUp(self):
        self.house = fake.detail_house()
        self.prefs = store.Prefs(NONE)
        self.prefs.shown = {f"r:{e['id']}" for e in self.house.entities
                            if e["entity_id"].startswith(("lock.", "cover.", "scene."))}
        self.build()

    def build(self):
        self.lay = layout(self.house, self.prefs)

    def get(self, eid):
        return self.house.states.get(eid)

    def live(self, eid, state=None, confirm=False, **attrs):
        t = next(t for t in self.lay.tiles.values() if t.main.id == eid)
        st = self.house.states[eid]
        self.house.states[eid] = {**st, "state": state or st["state"], "attributes": {**st["attributes"], **attrs}}
        return model.live(t, self.get, confirm)

    def view(self, eid, state=None, value=None, **attrs):
        return text.detail(self.live(eid, state, **attrs), value)

    @staticmethod
    def words(items):
        return [i[2] for i in items]


class Views(Case):
    """Csak az látszik, amit az eszköz tényleg tud."""

    def test_lamp(self):
        v = self.view("light.szines")
        self.assertEqual((v["big"], v["slider"]["value"], v["slider"]["top"]), ("70%", 70, False))
        self.assertEqual([w[1] for w in v["whites"]], [2200, 2700, 3500, 5000])
        self.assertTrue(4 <= len(v["colors"]) <= 6)
        self.assertEqual([(w[2], w[3]) for w in v["buttons"]], [("Be", True), ("Ki", False)])
        self.assertEqual([w[1] for w in v["whites"] if w[3]], [2700])
        v = self.view("light.feher")
        self.assertEqual((len(v["whites"]), v["colors"]), (4, []))
        v = self.view("light.fenyero")
        self.assertEqual((v["whites"], v["colors"], v["big"]), ([], [], "Ki"))
        v = self.view("light.egyszeru")
        self.assertEqual((v["slider"], v["big"], self.words(v["buttons"])), (None, "Ki", ["Be", "Ki"]))

    def test_climate_action_is_live_and_never_stale(self):
        d = self.live("climate.klima", hvac_action="idle")
        self.assertEqual((d["action"], text.waiting(d)), ("idle", True))
        self.assertIsNone(self.live("climate.futes")["action"])
        st = {"state": "off", "attributes": {"hvac_action": "off", "hvac_modes": ["off", "cool"]}}
        expect = model.plan("climate.x", st, "mode", "cool")[3]
        self.assertNotIn("hvac_action", expect.overlay(st)["attributes"])       # a régi „ki” nem lehet „vár”
        now = {**st, "state": "cool", "attributes": {"hvac_action": "cooling"}}
        self.assertEqual(expect.overlay(now)["attributes"]["hvac_action"], "cooling")

    def test_group_members_carry_their_light(self):
        house = fake.tint_house()
        lay = layout(house, store.Prefs(NONE))
        groups = {t.name: model.live(t, house.states.get) for t in lay.tiles.values() if t.members}
        self.assertEqual([(m["level"]["value"], m["kelvin"]) for m in groups["Fehérek"]["members"]], [(80, 2700), (40, 5200)])
        hue = {n: theme.to_lch(home_color.tone(d, design.palette("dark")).rgb)[2] for n, d in groups.items()}
        self.assertTrue(60 < hue["Fehérek"] < 90 and 250 < hue["Eltérők"] < 275 and 50 < hue["Rokonok"] < 100, hue)

    def test_color_is_marked_by_its_hue(self):
        v = self.view("light.szines", color_mode="hs", hs_color=[214, 82])
        self.assertEqual([c[1][0] for c in v["colors"] if c[3]], [230])
        self.assertFalse(any(w[3] for w in v["whites"]))

    def test_sent_colors_and_swatch_matching_near_zero(self):
        self.assertEqual(text.COLORS, ((0, 100), (28, 100), (120, 100), (230, 100), (275, 95), (325, 75)))
        v = self.view("light.szines", color_mode="hs", hs_color=[0, 100])
        # Küldött érték és képernyőn látszó piros pötty elválik, a piros pötty valódi piros
        red_item = v["colors"][0]
        self.assertEqual(red_item[1], (0, 100))
        self.assertNotEqual(red_item[2], text.hs_rgb(0, 100))
        r, g, b = red_item[2]
        self.assertTrue(r > 200 and g < 60 and b < 60 and abs(g - b) <= 10, red_item[2])
        # 0° és 360° körül kissé eltérő visszajelzett értéknél is piros és mindig legfeljebb egy kijelölt
        for h in (348, 355, 359.5, 0, 5, 10, 13):
            vs = self.view("light.szines", color_mode="hs", hs_color=[h, 90])
            marked = [c[1] for c in vs["colors"] if c[3]]
            self.assertEqual(marked, [(0, 100)], h)
        # Határértéknél (14° a 0° és 28° között) és minden foknál legfeljebb egy pötty jelölhető ki
        for h in range(0, 360, 2):
            vs = self.view("light.szines", color_mode="hs", hs_color=[h, 95])
            marked = [c[1] for c in vs["colors"] if c[3]]
            self.assertLessEqual(len(marked), 1, (h, marked))
        # Távoli színnél (sárga 60°) egyik sem
        vs = self.view("light.szines", color_mode="hs", hs_color=[60, 100])
        self.assertEqual([c for c in vs["colors"] if c[3]], [])

    def test_color_picker_switch_only_on_color_reporting_lamps(self):
        v_col = self.view("light.szines")
        self.assertIs(v_col["color_picker"], True)
        self.assertTrue(v_col["colors"])
        self.assertIsNone(self.view("light.feher")["color_picker"])
        self.assertIsNone(self.view("light.fenyero")["color_picker"])
        self.assertIsNone(self.view("light.egyszeru")["color_picker"])
        # Kikapcsolva eltűnnek a színpöttyök, de a kapcsoló Ki állásban megmarad
        t = next(x for x in self.lay.tiles.values() if x.main.id == "light.szines")
        d_off = model.live(t, self.get, color_off={t.key})
        v_off = text.detail(d_off)
        self.assertIs(v_off["color_picker"], False)
        self.assertEqual(v_off["colors"], [])
        self.assertNotEqual(text.detail_shape(v_col), text.detail_shape(v_off))

    def test_cover_counts_the_other_way(self):
        v = self.view("cover.redony")
        self.assertEqual((v["big"], v["lines"], v["slider"]["value"], v["slider"]["top"]), ("40%", ["lehúzva"], 40, True))
        self.assertEqual(self.words(v["buttons"]), ["Fel", "Megáll", "Le"])
        d = self.live("cover.redony")
        self.assertEqual([text.slider_level(d, x) for x in (0, 40, 100)], [100, 60, 0])
        self.assertEqual([text.slider_text(d, x) for x in (0, 40, 100)], ["Nyitva", "40%", "Lehúzva"])
        v = self.view("cover.vaszon")
        self.assertEqual((v["slider"], self.words(v["buttons"])), (None, ["Fel", "Le"]))

    def test_gate_has_no_slider_to_slip_past_the_question(self):
        v = self.view("cover.kapu", current_position=0)
        self.assertEqual((v["slider"], v["confirm"], self.words(v["buttons"])), (None, None, ["Nyitás", "Zárás"]))

    def test_climate(self):
        v = self.view("climate.futes")
        self.assertEqual((v["big"], v["lines"]), ("21,5°", ["Most 20,9° van"]))
        self.assertEqual(self.words(v["modes"]), ["Fűtés", "Ki"])
        self.assertEqual([m[1] for m in v["modes"] if m[3]], ["heat"])
        v = self.view("climate.klima")
        self.assertEqual(self.words(v["modes"]), ["Hűtés", "Fűtés-hűtés", "Szárítás", "Szellőzés", "Ki"])
        self.assertEqual((text.stepped(v["target"], True), text.stepped(v["target"], False)), (25, 23))
        v = self.view("climate.klima", "heat_cool", temperature=None, target_temp_low=19, target_temp_high=24.5)
        self.assertEqual((v["big"], v["target"]), ("19,0–24,5°", None))

    def test_target_stays_in_range(self):
        target = {"value": 30, "min": 5, "max": 30, "step": 0.5}
        self.assertEqual(text.stepped(target, True), 30)
        self.assertEqual(text.stepped({**target, "value": 21.3}, True), 22.0)
        self.assertEqual(text.stepped({**target, "value": 5}, False), 5)

    def test_the_rest(self):
        v = self.view("humidifier.para")
        self.assertEqual((v["big"], v["lines"], self.words(v["buttons"])), ("50%", ["Most 43% a páratartalom"], ["Be", "Ki"]))
        v = self.view("fan.venti")
        self.assertEqual((v["big"], v["slider"]["step"], [e["name"] for e in v["extras"]]), ("40%", 20, ["Lámpa"]))
        v = self.view("vacuum.porszivo")
        self.assertEqual((v["big"], v["lines"], self.words(v["buttons"])),
                         ("Töltőn", ["Akkumulátor: 86%"], ["Indítás", "Szünet", "Vissza a töltőre"]))
        self.assertEqual(self.words(self.view("vacuum.porszivo", supported_features=8192)["buttons"]), ["Indítás"])
        self.assertEqual(self.view("switch.dugalj")["lines"], ["Fogyasztás most: 84 W"])
        self.assertEqual(self.view("switch.sima")["lines"], [])
        v = self.view("lock.zar")
        self.assertEqual((v["confirm"], self.words(v["buttons"])), (None, ["Nyitás", "Zárás"]))

    def test_sensors(self):
        v = self.view("sensor.levego_t")
        self.assertEqual((v["big"], v["lines"], v["buttons"], v["confirm"]),
                         ("22,4°", ["Páratartalom: 51%", "Elem: 87%"], [], None))
        self.assertEqual(self.view("binary_sensor.ablak")["big"], "Nyitva")
        self.assertEqual(self.view("binary_sensor.viz", "on")["big"], "Víz!")

    def test_gone_device_offers_nothing_to_press(self):
        for eid in ("light.szines", "climate.futes", "cover.redony", "vacuum.porszivo", "sensor.levego_t"):
            v = self.view(eid, "unavailable")
            self.assertEqual((v["big"], v["slider"], v["target"], v["buttons"], v["modes"]),
                             ("Nem érhető el", None, None, [], []), eid)

    def test_dragged_value_wins_and_shape_is_steady(self):
        real, held = self.view("light.szines"), self.view("light.szines", value=12)
        self.assertEqual((held["big"], held["slider"]["value"]), ("12%", 12))
        self.assertEqual(text.detail_shape(real), text.detail_shape(held))
        self.assertEqual(text.detail_shape(real), text.detail_shape(self.view("light.szines", "off")))
        self.assertNotEqual(text.detail_shape(real), text.detail_shape(self.view("light.feher")))
        self.assertEqual(self.view("climate.futes", value=23)["big"], "23,0°")

    def test_colors_fit_the_screen(self):
        for k in range(1500, 9000, 250):
            self.assertTrue(all(0 <= c <= 255 for c in text.kelvin_rgb(k)))
        self.assertEqual(text.hs_rgb(0, 100), (255, 0, 0))


class Confirm(Case):
    def test_any_switchable_device_can_ask(self):
        for eid, state, want in (("light.szines", "on", "Kikapcsolás? Koppints újra"), ("light.szines", "off", "Bekapcsolás? Koppints újra"),
                                 ("cover.redony", "open", "Lehúzás? Koppints újra"), ("vacuum.porszivo", "docked", "Indítás? Koppints újra"),
                                 ("scene.este", "unknown", "Indítás? Koppints újra")):
            self.assertEqual(text.confirm_text(self.live(eid, state, confirm=True)), want)
            self.assertIsNone(text.confirm_text(self.live(eid, state)))
        self.assertIsNone(text.ask_text(self.live("cover.redony", "opening", confirm=True), "stop"))
        for action, want in (("on", "Nyitás?"), ("off", "Zárás?")):
            self.assertEqual(text.ask_text(self.live("lock.zar", "locked"), action), want)
            self.assertEqual(text.ask_text(self.live("cover.kapu", "closed"), action), want)

    def test_common_switch_skips_them(self):
        lit = model.summary(self.lay, self.get, self.prefs)
        self.assertEqual(lit["lights_on"], lit["lights_off"])
        self.prefs.confirm = {t.key for t, _a, _c in model.lit_lights(self.lay, self.get, self.prefs).values()}
        out = model.summary(self.lay, self.get, self.prefs)
        self.assertEqual((out["lights_on"], out["lights_off"]), (lit["lights_on"], 0))


class Rooms(Case):
    def test_excluded_room_does_not_count_except_starred_and_alarms(self):
        before = model.summary(self.lay, self.get, self.prefs)
        self.prefs.rooms_off = {"konyha"}
        star = next(t for t in self.lay.visible() if t.main.id == "light.szines")
        self.prefs.starred = [star.key]
        self.house.states["binary_sensor.viz"]["state"] = "on"
        self.build()
        out = model.summary(self.lay, self.get, self.prefs)
        self.assertEqual({t.main.id for t in self.lay.visible() if t.area == "konyha"}, {"light.szines"})
        self.assertEqual([o["room"] for o in before["open"]], ["konyha"])
        self.assertEqual((out["open"], out["openings_total"]), ([], before["openings_total"] - 1))
        self.assertEqual([a["name"] for a in out["alarms"]], ["Mosogató alatt"])
        self.assertIn("binary_sensor.viz", self.lay.by_entity)
        self.assertEqual(out["rooms"].get("konyha"), 1)            # a csillagozott teljes értékű
        favs = model.favorites(self.lay, self.prefs, [], time.time(), self.get)
        self.assertEqual([k for k in favs if self.lay.tiles[k].area == "konyha"], [])     # csak a csillagozott marad

    def test_hidden_alarm_stays_silent(self):
        self.prefs.hidden = {next(t.key for t in self.lay.visible() if t.main.id == "binary_sensor.viz")}
        self.prefs.rooms_off = {"konyha"}
        self.house.states["binary_sensor.viz"]["state"] = "on"
        self.build()
        self.assertEqual(model.summary(self.lay, self.get, self.prefs)["alarms"], [])

    def test_other_can_be_excluded(self):
        self.prefs.rooms_off = {model.OTHER}
        self.assertTrue([t for t in self.lay.visible() if t.area == model.OTHER])
        self.build()
        self.assertFalse([t for t in self.lay.visible() if t.area == model.OTHER])


class Names(Case):
    def test_room_is_added_once(self):
        full = {t.main.id: t.full for t in self.lay.visible()}
        self.assertEqual((full["light.szines"], full["light.feher"]), ("Konyha · Lámpa", "Nappali · Lámpa"))
        self.assertEqual(full["binary_sensor.ablak"], "Konyhaablak")
        self.assertEqual(full["switch.sima"], "Hordozható")


class Favorites(Case):
    def names(self):
        auto = model.favorites(self.lay, self.prefs, [], time.time(), self.get, self.fresh)
        return [self.lay.tiles[k].main.id for k in [*self.prefs.starred, *auto]]

    fresh = False

    def test_lamp_of_a_machine_is_not_a_lamp(self):
        """A név nem számít: a készülék többi, nem lámpa jellegű entitása dönt."""
        self.assertNotIn("light.nyomtato", self.names())
        self.assertIn("light.szines", self.names())          # sok beállítása és fogyasztásmérése van
        self.prefs.star(next(t.key for t in self.lay.visible() if t.main.id == "light.nyomtato"))
        self.assertEqual(self.names()[0], "light.nyomtato")

    def test_unreachable_is_left_out_but_a_short_outage_is_not(self):
        key = next(t.key for t in self.lay.visible() if t.main.id == "light.feher")
        st = self.house.states["light.feher"]
        st.update(state="unavailable", last_changed=ago(7200))
        self.house.states["light.feher"] = {**st, "changed": st["last_changed"]}
        self.prefs.favorites = [key]
        self.assertIn("light.feher", self.names())           # ami bent van, a helyén marad
        self.fresh = True                                    # a teljes újraválogatásból a rég elérhetetlen kimarad
        self.assertNotIn("light.feher", self.names())
        self.house.states["light.feher"]["changed"] = ago(60)
        self.assertIn("light.feher", self.names())           # most indul a HA
        self.fresh = False
        self.prefs.favorites = []
        self.assertNotIn("light.feher", self.names())        # de újként nem kerül be
        self.prefs.star(key)
        self.house.states["light.feher"]["changed"] = ago(7200)
        self.assertEqual(self.names()[0], "light.feher")


class Prefs(unittest.TestCase):
    OLD = {"starred": ["r:reg1", "r:reg2"], "removed": ["r:reg3"], "hidden": ["r:reg4"], "shown": ["r:reg5"],
           "fav_day": "2026-12-25", "favorites": ["r:reg1", "r:reg9"], "usage": {"r:reg1": [2.5, 1766600000]}}

    def test_old_file_loads_without_loss(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ha-devices.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.OLD, f)
            p = store.Prefs(path)
            self.assertEqual((p.starred, p.removed, p.hidden, p.shown, p.favorites),
                             (["r:reg1", "r:reg2"], {"r:reg3"}, {"r:reg4"}, {"r:reg5"}, ["r:reg1", "r:reg9"]))
            self.assertEqual((p.rooms_off, p.confirm, p.usage), (set(), set(), {"r:reg1": (2.5, 1766600000.0)}))
            self.assertEqual((p.here, p.order), ("", {}))
            self.assertNotEqual(p.fav_rule, store.FAV_RULE)  # az új szabállyal egyszer újraválogatódik
            p.fav_rule, p.here = store.FAV_RULE, "konyha"
            p.set_order("*", ["r:reg2", "r:reg1"])
            p.rooms_off, p.confirm = {"", "konyha"}, {"r:reg2"}
            p.save()
            q = store.Prefs(path)
            self.assertEqual((q.fav_rule, q.rooms_off, q.confirm), (store.FAV_RULE, {"", "konyha"}, {"r:reg2"}))
            self.assertEqual((q.here, q.order), ("konyha", {"*": ["r:reg2", "r:reg1"]}))
            self.assertEqual(q.dump(), p.dump())


class Plans(unittest.TestCase):
    LAMP = {"state": "on", "attributes": {"supported_color_modes": ["color_temp", "hs"], "brightness": 100,
                                          "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6500}}

    def test_new_actions(self):
        self.assertEqual(model.plan("light.x", self.LAMP, "kelvin", 2600)[:3], ("light", "turn_on", {"color_temp_kelvin": 2600}))
        self.assertEqual(model.plan("light.x", self.LAMP, "hs", (212, 80))[2], {"hs_color": [212.0, 80.0]})
        self.assertIsNone(model.plan("light.x", self.LAMP, "hs", "kék"))
        self.assertIsNone(model.plan("switch.x", {"state": "on"}, "kelvin", 2600))
        heat = {"state": "off", "attributes": {"hvac_modes": ["off", "heat"]}}
        self.assertEqual(model.plan("climate.x", heat, "mode", "heat")[1:3], ("set_hvac_mode", {"hvac_mode": "heat"}))
        self.assertIsNone(model.plan("climate.x", heat, "mode", "cool"))
        self.assertEqual(model.plan("vacuum.x", {"state": "cleaning"}, "pause")[1], "pause")
        self.assertIsNone(model.plan("light.x", self.LAMP, "pause"))

    def test_whites(self):
        self.assertEqual(model.whites(self.LAMP["attributes"]), [2000, 2600, 3700, 6500])
        self.assertEqual(model.whites({"supported_color_modes": ["hs"]}), [])

    def test_slow_cover_is_not_a_failure(self):
        ex = model.plan("cover.x", {"state": "open", "attributes": {"current_position": 100}}, "level", 20)[3]
        at = {p: {"state": "open", "attributes": {"current_position": p}} for p in (100, 70)}
        self.assertEqual([(ex.met(at[p]), ex.under_way(at[p])) for p in (100, 70)], [(False, False), (False, True)])


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.srv = fake.FakeHA(house=fake.detail_house())
        self.srv.__enter__()
        self.addCleanup(self.srv.__exit__)
        self.prefs_file = os.path.join(tmp.name, "ha-devices.json")
        self.failed = []
        self.ha = ha_client.HomeAssistant(log=self.failed.append, token_file=os.path.join(tmp.name, "t.json"),
                                          prefs_file=self.prefs_file)
        self.addCleanup(self.ha.stop, 5)
        self.ha.add_listener(lambda e, d: e == "failed" and self.failed.append(d))
        for name in ("REGISTRY_GAP_S", "REBUILD_GAP_S", "SLOW_S", "PREFS_SAVE_S"):
            p = mock.patch.object(ha_client, name, 0.05)
            p.start()
            self.addCleanup(p.stop)

    def connect(self):
        self.ha.set_token(self.srv.token)
        self.ha.start(self.srv.address)
        self.assertTrue(wait_for(lambda: self.snap["status"] == "connected" and self.snap["favorites"]))

    @property
    def snap(self):
        return self.ha.snapshot

    def tile(self, eid):
        return next((t for t in self.snap["tiles"].values() if t["entity_id"] == eid), None)

    def test_waiting_brightness_does_not_switch_the_lamp_back(self):
        self.connect()
        key = self.tile("light.szines")["key"]
        self.ha.act(key, "level", 30)
        self.ha.act(key, "level", 55)              # ez még várakozik, amikor a közös lekapcsolás jön
        self.ha.lights_off()
        self.assertTrue(wait_for(lambda: self.snap["summary"]["lights_on"] == 0))
        time.sleep(ha_client.LEVEL_GAP_S + 0.15)
        self.assertEqual(self.srv.house.states["light.szines"]["state"], "off")
        self.assertNotIn({"brightness_pct": 55}, [c[3] for c in self.srv.calls])

    def test_lights_off_skips_confirmed_and_excluded(self):
        self.connect()
        self.ha.set_confirm(self.tile("light.szines")["key"], True)
        self.ha.set_room("nappali", False)
        self.assertTrue(wait_for(lambda: self.snap["summary"]["lights_off"] == 0 and self.tile("light.feher") is None))
        self.ha.lights_off()
        time.sleep(0.1)
        self.assertEqual(self.srv.calls, [])
        self.assertTrue(self.tile("light.szines")["confirm"])

    def test_room_choice_survives_rename_and_restart(self):
        self.connect()
        self.ha.set_favorite(self.tile("light.szines")["key"], True)
        self.ha.set_room("konyha", False)
        self.assertTrue(wait_for(lambda: "konyha" not in [r["id"] for r in self.snap["rooms"]]))
        self.assertIsNotNone(self.tile("light.szines"))

        def rename(h):
            next(a for a in h.areas if a["area_id"] == "konyha")["name"] = "Főzőhely"
        self.srv.edit(rename, "area_registry_updated")
        cat = lambda: next(r for r in self.snap["catalog"]["rooms"] if r["id"] == "konyha")      # noqa: E731
        self.assertTrue(wait_for(lambda: cat()["name"] == "Főzőhely"))
        self.assertTrue(cat()["off"])
        self.assertEqual({i["active"] for i in cat()["items"] if i["visible"]}, {True, False})
        self.ha.stop(5)
        self.assertEqual(store.Prefs(self.prefs_file).rooms_off, {"konyha"})
        self.ha.start(self.srv.address)
        self.assertTrue(wait_for(lambda: self.snap["status"] == "connected"))
        self.assertNotIn("konyha", [r["id"] for r in self.snap["rooms"]])
        self.ha.set_room("konyha", True)
        self.assertTrue(wait_for(lambda: "konyha" in [r["id"] for r in self.snap["rooms"]]))

    def test_unstarring_in_an_excluded_room_hides_the_tile(self):
        self.connect()
        key = self.tile("light.szines")["key"]
        self.ha.set_favorite(key, True)
        self.ha.set_room("konyha", False)
        self.ha.set_favorite(key, False)
        self.assertTrue(wait_for(lambda: self.tile("light.szines") is None))

    def test_alarm_from_an_excluded_room(self):
        self.connect()
        self.ha.set_room("konyha", False)
        self.assertTrue(wait_for(lambda: self.tile("binary_sensor.viz") is None))
        self.srv.state("binary_sensor.viz", "on")
        self.assertTrue(wait_for(lambda: self.snap["summary"]["alarms"]))

    def test_favorites_are_recounted_once_after_the_update(self):
        self.connect()
        lamp, late = self.tile("light.szines")["key"], self.tile("switch.sima")["key"]
        self.assertNotIn(late, self.snap["favorites"])       # magától nem férne be
        self.ha.stop(5)
        for rule, kept in ((None, False), (2, False), (store.FAV_RULE, True)):
            with open(self.prefs_file, "w", encoding="utf-8") as f:
                json.dump({"starred": [lamp], "fav_day": "2026-12-25", "favorites": [late], "fav_rule": rule}, f)
            self.ha.start(self.srv.address)
            self.assertTrue(wait_for(lambda: len(self.snap["favorites"]) > 3))
            self.assertIn(lamp, self.snap["favorites"])
            self.assertEqual(late in self.snap["favorites"], kept)
            self.ha.stop(5)
        self.assertEqual(store.Prefs(self.prefs_file).fav_rule, store.FAV_RULE)

    def test_error_names_the_room(self):
        self.connect()
        self.srv.rejected.add("light.szines")
        self.ha.act(self.tile("light.szines")["key"], "off")
        self.assertTrue(wait_for(lambda: self.failed))
        self.assertEqual((self.failed[0]["name"], self.failed[0]["reason"]), ("Konyha · Lámpa", "rejected"))

    def test_level_then_color_keeps_both(self):
        self.connect()
        key = self.tile("light.szines")["key"]
        for v in (20, 45):
            self.ha.act(key, "level", v)
        self.ha.act(key, "kelvin", 3600)
        self.assertTrue(wait_for(lambda: self.tile("light.szines").get("kelvin") == 3600))
        self.assertEqual([c[3] for c in self.srv.calls][-2:], [{"brightness_pct": 45}, {"color_temp_kelvin": 3600}])


    def test_dense_color_signals_are_merged(self):
        """Folyamatosan változó színhőmérsékletnél másodpercenként legfeljebb néhány új pillanatkép készül."""
        self.connect()
        got = []
        patch = mock.patch.object(ha_client, "SLOW_S", 0.5)
        patch.start()
        self.addCleanup(patch.stop)
        self.ha.add_listener(lambda event, data: got.append(data) if event == "snapshot" else None)
        for i in range(100):
            self.srv.state("light.szines", "on", color_mode="color_temp", color_temp_kelvin=2700 + 10 * i)
            time.sleep(0.01)
        self.assertTrue(wait_for(lambda: self.tile("light.szines").get("kelvin") == 3690))
        self.assertLessEqual(len(got), 6)


class BarStyle(unittest.TestCase):
    def test_touch_leaves_no_highlight(self):
        """A :hover érintés után a gombon maradhat, ezért állandó stílust nem adhat."""
        css = design.build_waybar_css(2 / 3, "dark")
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if ":hover" in sel and ".active" not in sel:
                self.assertRegex(body.strip(), r"^animation: [\w-]+ \d+ms ease-in 1;$", sel)
        for sel, body in re.findall(r"(#custom-\w+\.active[^{]*)\{([^{}]*)\}", css):
            self.assertIn("background-color", body, sel)


class Card(unittest.TestCase):
    def setUp(self):
        ns = _helpers.load_defs("home_detail.py", ["card_rect", "level_at"], {})
        self.rect, self.level = ns["card_rect"], ns["level_at"]

    def test_place(self):
        self.assertEqual(self.rect((12, 68, 1056, 584), 600, 476), (240, 122, 600, 476))
        self.assertEqual(self.rect((10, 10, 500, 400), 600, 476), (10, 10, 500, 400))

    def test_level_follows_the_finger(self):
        self.assertEqual([self.level(y, 400, 1, False) for y in (-20, 0, 100, 400, 900)], [100, 100, 75, 0, 0])
        self.assertEqual([self.level(y, 400, 1, True) for y in (0, 100, 400)], [0, 25, 100])
        self.assertEqual([self.level(y, 400, 20, False) for y in (5, 190, 380)], [100, 60, 0])
        self.assertEqual(self.level(0, 400, 100 / 3, False), 100)


class Outage(Case):
    """A nyitott részletablak, ha közben kiesik a Home Assistant; a GTK helyén ál-elemek állnak."""
    PAL = {"on": "bekapcsolt", "warn": "figyelem", "plate": "alap", "hp_level": "#808080"}

    def setUp(self):
        super().setUp()
        new = mock.MagicMock
        gtk = new(**{f"{w}.side_effect": lambda **_k: new() for w in ("Box", "Overlay", "Button")})
        ds = new(**{f"{w}.side_effect": lambda *_a, **_k: new() for w in ("label", "Icon")})
        ns = _helpers.load_defs("home_detail.py", ["Card", "Detail", "LINES", "HOLD_S", "ASK_S"], {
            "tile_color": lambda d, pal, _light: pal[{"on": "on", "warn": "warn"}.get(text.tile_look(d), "plate")],
            "Gtk": gtk, "GLib": new(), "pth_ds": ds, "ha_text": text, "_dp": lambda _n: 1, "_color": lambda c, _a=1: c,
            "home_color": home_color, "home_light": new(), "theme": theme,
            "_parse": lambda c: c, "Dot": lambda _c: new(), "LevelBar": lambda _f: new(dragging=False)})
        self.owner = new(pal=defaultdict(str, self.PAL))
        self.key = self.live("light.szines")["key"]
        self.card = ns["Detail"](self.owner, self.live("light.szines"), (0, 0, 10, 10), self.snap("connected"))

    def snap(self, status, state=None):
        return {"status": status, "tiles": {self.key: self.live("light.szines", state)}, "favorites": [], "starred": []}

    def look(self):
        """(koppintható, átlátszóság), és hogy a kapcsolás kimegy-e."""
        self.owner.ha.act.reset_mock()
        self.card._act("toggle")
        box = self.card.box
        return box.set_can_target.call_args.args[0], box.set_opacity.call_args.args[0], self.owner.ha.act.called

    def test_dims_and_ignores_taps_until_it_is_back(self):
        self.assertEqual(self.look(), (True, 1.0, True))
        for status in ("connecting", "offline"):
            self.card.refresh(self.snap(status))
            self.assertEqual(self.look(), (False, 0.4, False), status)
        self.card.refresh(self.snap("connected"))
        self.assertEqual(self.look(), (True, 1.0, True))

    def test_closing_card_follows_the_color_of_the_tile(self):
        self.assertEqual(self.card.color(), "bekapcsolt")
        self.card.close()
        self.card.refresh(self.snap("connected", "off"))
        self.assertEqual(self.card.color(), "alap")
        self.card.refresh(self.snap("connected", "on"))
        self.assertEqual(self.card.color(), "bekapcsolt")


if __name__ == "__main__":
    unittest.main()
