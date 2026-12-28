"""Csoportok, sorrend és rendezés az Otthon ablakban (36c), két egymástól különböző kitalált házzal."""
import _helpers

import math
import os
import tempfile
import unittest
from unittest import mock

import _fake_ha as fake
import ha_client
import ha_model as model
import ha_store as store
import ha_text as text
from test_home_assistant import layout, wait_for

NONE = os.devnull + "-nincs"
KITCHEN = ("light.techo_1", "light.techo_2", "light.techo_3", "light.barra")


class Case(unittest.TestCase):
    def setUp(self):
        self.house, self.prefs = fake.group_house(), store.Prefs(NONE)
        self.build()

    def build(self):
        self.lay = layout(self.house, self.prefs)
        self.by_id = {t.main.id: t for t in self.lay.tiles.values()}

    def key(self, eid):
        return self.by_id[eid].key

    def ids(self, keys):
        return [self.lay.tiles[k].main.id for k in keys]

    def get(self, eid):
        return self.house.states.get(eid)

    def put(self, state, *eids):
        for e in eids:
            self.house.states[e]["state"] = state

    def live(self, eid):
        return model.live(self.by_id[eid], self.get, self.key(eid) in self.prefs.confirm, self.prefs.confirm)

    def favs(self, fresh=False):
        return self.ids([*self.prefs.starred, *model.favorites(self.lay, self.prefs, [], 1e9, self.get, fresh)])


class Shown(Case):
    def test_default(self):
        """Két tag és egy szoba kell hozzá; a több szobás csak saját szobával látszik."""
        want = {"light.techo": "cocina", "light.cocina": "cocina", "light.mostrador": "cocina", "light.abajo": "living",
                "light.faroles": "patio", "cover.persianas": "dorm", "switch.enchufes": "dorm", "fan.fans": "living",
                "light.bucle_a": "living", "light.bucle_b": "living"}
        got = {t.main.id: t.area for t in self.lay.visible() if t.members}
        self.assertEqual(got, want)
        for eid in ("light.casa", "light.solo"):
            self.assertFalse(self.by_id[eid].default, eid)

    def test_members_are_the_last_ones_and_a_loop_ends(self):
        self.assertCountEqual([e.id for e in self.lay.groups["light.casa"]], [*KITCHEN, "light.sofa", "light.shelf"])
        for eid in ("light.bucle_a", "light.bucle_b"):
            self.assertCountEqual([e.id for e in self.lay.groups[eid]], ["light.sofa", "light.shelf"])
        self.house.states["light.bucle_a"]["attributes"]["entity_id"] = ["light.bucle_b"]
        self.house.states["light.bucle_b"]["attributes"]["entity_id"] = ["light.bucle_a"]
        self.build()
        self.assertEqual(self.lay.groups["light.bucle_a"], [])
        self.assertFalse(self.by_id["light.bucle_a"].visible)

    def test_own_choice_wins(self):
        self.prefs.set_visible(self.key("light.casa"), True, False)
        self.prefs.set_visible(self.key("light.techo"), False, True)
        self.build()
        self.assertTrue(self.by_id["light.casa"].visible)
        self.assertFalse(self.by_id["light.techo"].visible)
        self.assertEqual(self.by_id["light.casa"].area, model.OTHER)

    def test_only_the_structure_decides(self):
        """Átnevezett szobák, eszközök és entitások mellett is ugyanaz az eredmény."""
        before = {k: (t.visible, t.area, len(t.members)) for k, t in self.lay.tiles.items()}
        for i, a in enumerate(self.house.areas):
            a["name"] = f"Ω{i}"
        for i, d in enumerate(self.house.devices):
            d["name"] = f"设备 {i}"
        for i, st in enumerate(self.house.states.values()):
            st["attributes"]["friendly_name"] = f"x{i}"
        self.build()
        self.assertEqual({k: (t.visible, t.area, len(t.members)) for k, t in self.lay.tiles.items()}, before)

    def test_house_without_groups(self):
        house = fake.detail_house()
        lay = layout(house)
        self.assertEqual((lay.groups, [t for t in lay.tiles.values() if t.members]), ({}, []))


class Counting(Case):
    def summary(self):
        return model.summary(self.lay, self.get, self.prefs)

    def test_every_lamp_counts_once(self):
        s = self.summary()
        self.assertEqual((s["lights_on"], s["lights_off"], s["rooms"]), (2, 2, {"cocina": 1, "living": 1}))

    def test_hidden_members_count_through_the_group(self):
        self.prefs.hidden = {self.key(e) for e in KITCHEN}
        self.build()
        s = self.summary()
        self.assertEqual((s["lights_on"], s["rooms"]["cocina"]), (2, 1))
        self.put("on", "light.farol_1", "light.farol_2")          # ezeket a HA-ban rejtették el
        self.assertEqual(self.summary()["rooms"]["patio"], 2)
        self.prefs.hidden |= {self.key(e) for e in ("light.techo", "light.cocina", "light.mostrador", "light.abajo")}
        self.build()
        self.assertNotIn("cocina", self.summary()["rooms"])       # semmi nem látszik belőle

    def test_asking_member_is_left_alone(self):
        self.prefs.confirm = {self.key("light.techo_1")}
        lit = model.lit_lights(self.lay, self.get, self.prefs)
        self.assertEqual({e: asks for e, (_t, _a, asks) in lit.items()}, {"light.techo_1": True, "light.sofa": False})
        self.prefs.hidden = {self.key("light.techo_1")}
        self.build()
        self.assertTrue(model.lit_lights(self.lay, self.get, self.prefs)["light.techo_1"][2])

    def test_excluded_room_stays_out(self):
        self.prefs.shown = {self.key("light.casa")}
        self.prefs.rooms_off = {"cocina"}
        self.build()
        self.assertEqual(self.summary()["lights_on"], 1)


class Tile(Case):
    def test_partly_on(self):
        for eid, want in (("light.techo", "1 / 3 ég"), ("cover.persianas", "1 / 2 nyitva"), ("switch.enchufes", "Ki")):
            self.assertEqual(text.tile_state(self.live(eid)), want)
        self.put("on", "switch.enchufe_1")
        self.assertEqual(text.tile_state(self.live("switch.enchufes")), "1 / 2 bekapcsolva")
        self.put("on", "light.techo_2", "light.techo_3")
        self.assertEqual(text.tile_state(self.live("light.techo")), "Be")
        self.assertEqual(text.tile_state(self.live("light.sofa")), "60%")

    def test_on_follows_the_members(self):
        """Van, ahol a HA csak akkor mondja bekapcsoltnak a csoportot, ha minden tagja ég."""
        self.put("off", "light.techo")
        d = self.live("light.techo")
        self.assertEqual((d["on"], text.tile_look(d)), (True, "on"))

    def test_detail_lists_the_members(self):
        v = text.detail(self.live("light.techo"))
        self.assertEqual([(m["name"], m["on"]) for m in v["members"]],
                         [("Techo 1", True), ("Techo 2", False), ("Techo 3", False)])
        self.assertIn("1 / 3 ég", v["lines"])
        names = [m["name"] for m in self.live("light.casa")["members"]]
        self.assertIn("Cocina · Barra", names)

    def test_group_asks_for_its_member(self):
        self.assertIsNone(text.confirm_text(self.live("light.techo")))
        self.prefs.confirm = {self.key("light.techo_2")}
        d = self.live("light.techo")
        self.assertEqual((d["confirm"], text.confirm_text(d)), (False, "Kikapcsolás? Koppints újra"))
        self.assertEqual([text.ask_text(m, "toggle") for m in d["members"]], [None, "Bekapcsolás?", None])


class Favorites(Case):
    def test_wider_group_stands_for_its_members(self):
        got = self.favs()
        self.assertIn("light.cocina", got)
        for eid in (*KITCHEN, "light.techo", "light.mostrador"):
            self.assertNotIn(eid, got)
        self.assertEqual(len(got), len(set(got)))

    def test_starred_member_always_stays(self):
        self.prefs.star(self.key("light.barra"))
        got = self.favs()
        self.assertEqual(got[0], "light.barra")
        self.assertIn("light.cocina", got)

    def test_starred_group_replaces_too(self):
        self.prefs.star(self.key("cover.persianas"))
        self.assertNotIn("cover.persiana_1", self.favs())

    def test_removed_group_gives_the_members_back(self):
        for eid in ("light.cocina", "light.techo", "light.mostrador", "light.abajo"):
            self.prefs.unstar(self.key(eid))
        got = self.favs()
        self.assertTrue({"light.techo_1", "light.barra"} <= set(got))

    def test_new_group_takes_the_place_of_its_members(self):
        self.prefs.favorites = [self.key(e) for e in ("switch.cafetera", "light.techo_1", "light.barra")]
        self.assertEqual(self.favs()[:2], ["switch.cafetera", "light.cocina"])

    def test_nothing_changes_by_itself(self):
        self.prefs.favorites = [self.key(e) for e in self.favs()]
        first = self.favs()
        for i in range(30):
            self.prefs.note_use(self.key("switch.enchufe_1"), 1e9 + i)
        self.put("unavailable", "switch.cafetera", "light.cocina")
        self.assertEqual(self.favs(), first)

    def test_missing_device_keeps_its_place(self):
        self.prefs.favorites = ["r:elment", self.key("switch.cafetera")]
        rows = model.favorites(self.lay, self.prefs, [], 1e9, self.get)
        self.assertEqual(rows[:2], ["r:elment", self.key("switch.cafetera")])


class Order(Case):
    def order(self, keys, here="", own=None):
        return self.ids(model.arranged(self.lay, keys, here, own))

    def test_rooms_then_kinds(self):
        keys = [t.key for t in self.lay.visible()]
        got = self.order(keys)
        rooms = list(dict.fromkeys(self.by_id[e].area for e in got))
        self.assertEqual(rooms, ["cocina", "living", "patio", "dorm"])
        self.assertEqual([e for e in got if self.by_id[e].area == "cocina"],
                         ["light.techo", "light.cocina", "light.mostrador", *KITCHEN, "switch.cafetera", "sensor.cocina_t"])
        rooms = list(dict.fromkeys(self.by_id[e].area for e in self.order(keys, "dorm")))
        self.assertEqual(rooms, ["dorm", "cocina", "living", "patio"])
        self.assertEqual(self.order(keys, "nincs_ilyen"), got)

    def test_own_order_and_newcomers(self):
        keys = [self.key(e) for e in ("light.sofa", "light.barra", "switch.cafetera", "light.shelf")]
        own = [keys[2], "r:elment", keys[0]]
        self.assertEqual(self.order(keys, own=own), ["switch.cafetera", "light.sofa", "light.barra", "light.shelf"])

    def test_absent_ones_stay_in_the_saved_order(self):
        self.prefs.set_order("cocina", ["a", "b", "c"])
        self.prefs.set_order("cocina", ["c", "a"])
        self.assertEqual(self.prefs.order, {"cocina": ["c", "a", "b"]})
        self.prefs.set_order("cocina", None)
        self.assertEqual(self.prefs.order, {})


class RoomName(unittest.TestCase):
    def test_not_repeated(self):
        for name, room, want in (("Barra", "Cocina", "Cocina"), ("Cocina todo", "Cocina", ""), ("Living", "Living room", ""),
                                 ("LIVING ROOM", "Living room", ""), ("Lámpa", "", ""), ("Bad", "Badezimmer", ""),
                                 ("Room", "Living room", "Living room")):
            self.assertEqual(model.place_before(name, room), want, (name, room))


class Arranging(unittest.TestCase):
    CELLS = [(x * 100, y * 50, 90, 40) for y in range(3) for x in range(3)]

    def setUp(self):
        ns = _helpers.load_defs("home_arrange.py", ["nearest_cell", "moved", "edge_speed"], {"math": math})
        self.near, self.moved, self.speed = ns["nearest_cell"], ns["moved"], ns["edge_speed"]

    def test_moves(self):
        self.assertEqual(self.moved("abcd", "a", 2), ["b", "c", "a", "d"])
        self.assertEqual(self.moved("abcd", "d", 0), ["d", "a", "b", "c"])
        self.assertEqual(self.moved("abcd", "b", 1), list("abcd"))

    def test_nearest(self):
        self.assertEqual([self.near(self.CELLS, x, y) for x, y in ((0, 0), (145, 20), (500, 500), (95, 70))], [0, 1, 8, 3])

    def test_scrolls_only_at_the_edges(self):
        self.assertEqual([self.speed(y, 400, 50, 600) for y in (25, 50, 200, 350, 375, 900, -40)],
                         [-300, 0, 0, 0, 300, 600, -600])


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.srv = fake.FakeHA(house=fake.group_house())
        self.srv.__enter__()
        self.addCleanup(self.srv.__exit__)
        self.failed = []
        self.prefs_file = os.path.join(tmp.name, "ha-devices.json")
        self.ha = ha_client.HomeAssistant(log=self.failed.append, token_file=os.path.join(tmp.name, "t.json"),
                                          prefs_file=self.prefs_file)
        self.addCleanup(self.ha.stop, 5)
        self.ha.add_listener(lambda e, d: e == "failed" and self.failed.append(d))
        for name in ("REGISTRY_GAP_S", "REBUILD_GAP_S", "SLOW_S", "PREFS_SAVE_S"):
            p = mock.patch.object(ha_client, name, 0.05)
            p.start()
            self.addCleanup(p.stop)
        self.ha.set_token(self.srv.token)
        self.ha.start(self.srv.address)
        self.assertTrue(wait_for(lambda: self.snap["status"] == "connected" and self.snap["favorites"]))

    @property
    def snap(self):
        return self.ha.snapshot

    def tile(self, eid):
        return next((t for t in self.snap["tiles"].values() if t["entity_id"] == eid), None)

    def lit(self, eid):
        return sum(1 for m in self.tile(eid)["members"] if m["on"])

    def test_tap_switches_all_at_once(self):
        self.srv.delay = 0.3
        key = self.tile("light.techo")["key"]
        self.ha.act(key, "toggle")
        self.assertTrue(wait_for(lambda: self.lit("light.techo") == 0, 0.25))      # a válasz előtt
        self.assertTrue(wait_for(lambda: self.srv.house.states["light.techo_1"]["state"] == "off"))
        self.ha.act(key, "toggle")
        self.assertTrue(wait_for(lambda: self.lit("light.techo") == 3, 0.25))
        self.assertTrue(wait_for(lambda: self.srv.house.states["light.techo_3"]["state"] == "on"))
        self.assertTrue(wait_for(lambda: not self.ha._core.pending))
        self.assertEqual([c[1:3] for c in self.srv.calls], [("turn_off", "light.techo"), ("turn_on", "light.techo")])
        self.assertEqual((self.lit("light.techo"), self.failed), (3, []))

    def test_silent_member_falls_back_without_a_message(self):
        self.srv.muted.add("light.techo_2")
        with mock.patch.object(ha_client, "CONFIRM_S", 0.3):
            self.ha.act(self.tile("light.techo")["key"], "on")
            self.assertTrue(wait_for(lambda: self.lit("light.techo") == 3, 0.25))
            self.assertTrue(wait_for(lambda: self.lit("light.techo") == 2))
        self.assertEqual(self.failed, [])

    def test_rejected_group_puts_the_members_back(self):
        self.srv.rejected.add("light.techo")
        self.ha.act(self.tile("light.techo")["key"], "off")
        self.assertTrue(wait_for(lambda: self.failed))
        self.assertTrue(wait_for(lambda: self.lit("light.techo") == 1))

    def test_member_has_its_own_switch(self):
        self.ha.act(self.tile("light.techo")["key"], "on", entity_id="light.techo_2")
        self.assertTrue(wait_for(lambda: self.srv.calls))
        self.assertEqual(self.srv.calls[0][1:3], ("turn_on", "light.techo_2"))
        self.assertTrue(wait_for(lambda: self.lit("light.techo") == 2))
        self.ha.act(self.tile("light.techo")["key"], "on", entity_id="light.sofa")      # nem tagja
        self.assertEqual(len(self.srv.calls), 1)

    def test_all_off_goes_to_the_lamps(self):
        self.ha.set_confirm(self.tile("light.sofa")["key"], True)
        self.ha.set_visible(self.tile("light.techo_1")["key"], False)
        self.assertTrue(wait_for(lambda: self.tile("light.techo_1") is None))
        self.assertEqual((self.snap["summary"]["lights_on"], self.snap["summary"]["lights_off"]), (2, 1))
        self.ha.lights_off()
        self.assertTrue(wait_for(lambda: self.snap["summary"]["lights_on"] == 1))
        self.assertEqual([c[1:3] for c in self.srv.calls], [("turn_off", "light.techo_1")])

    def test_waiting_group_level_does_not_switch_back(self):
        key = self.tile("light.techo")["key"]
        self.ha.act(key, "level", 30)
        self.ha.act(key, "level", 55)
        self.ha.lights_off()
        self.assertFalse(wait_for(lambda: {"brightness_pct": 55} in [c[3] for c in self.srv.calls], 0.5))

    def test_order_settings_survive_restart_and_rename(self):
        self.ha.set_here("dorm")
        self.assertTrue(wait_for(lambda: self.snap["here"] == "dorm"))
        self.assertEqual(self.snap["tiles"][self.snap["favorites"][0]]["room"], "dorm")
        self.assertEqual(self.snap["catalog"]["areas"][0], ("cocina", "Cocina"))
        room = lambda: next(r["tiles"] for r in self.snap["rooms"] if r["id"] == "cocina")      # noqa: E731
        base = room()
        self.ha.set_order("cocina", base[::-1])
        self.assertTrue(wait_for(lambda: room() == base[::-1]))
        self.srv.rename("light.barra", "Encimera")
        self.assertTrue(wait_for(lambda: self.tile("light.barra")["name"] == "Encimera"))
        self.assertEqual((room(), self.snap["arranged"]), (base[::-1], ["cocina"]))
        self.ha.stop(5)
        self.ha.start(self.srv.address)
        self.assertTrue(wait_for(lambda: self.snap["status"] == "connected"))
        self.assertEqual((room(), self.snap["here"]), (base[::-1], "dorm"))
        self.ha.set_order("cocina", None)
        self.assertTrue(wait_for(lambda: room() == base))

    def test_deleted_device_leaves_an_empty_place(self):
        gone = self.tile("light.cocina")["key"]
        self.assertIn(gone, self.snap["favorites"])
        self.srv.remove("light.cocina")
        self.assertTrue(wait_for(lambda: self.tile("light.cocina") is None and gone not in self.ha._core.prefs.favorites))
        self.assertTrue(wait_for(lambda: self.tile("light.techo")["key"] in self.snap["favorites"]))

    def test_color_picker_decision_persists_and_updates_group(self):
        # Mindhárom tag színesre állítása, majd egyiknél a Színválasztó kikapcsolása -> a csoportnál is eltűnik
        for eid in ("light.techo", "light.techo_1", "light.techo_2", "light.techo_3"):
            st = self.srv.house.states[eid]
            self.srv.state(eid, st["state"], supported_color_modes=["color_temp", "xy"])
        self.assertTrue(wait_for(lambda: self.tile("light.techo")["colors"] is True))
        self.ha.set_color_picker(self.tile("light.techo_2")["key"], False)
        self.assertTrue(wait_for(lambda: self.tile("light.techo")["colors"] is False))
        self.assertIs(self.tile("light.techo_2")["color_picker"], False)
        self.assertIsNone(self.tile("light.techo")["color_picker"])
        # Újraindítás után is megmarad
        self.ha.stop(5)
        self.ha.start(self.srv.address)
        self.assertTrue(wait_for(lambda: self.snap["status"] == "connected"))
        self.assertFalse(self.tile("light.techo")["colors"])
        self.assertIs(self.tile("light.techo_2")["color_picker"], False)

    def test_unavailable_member_does_not_flicker_group_colors(self):
        # Vegyes csoport: techo_1 színes, techo_2/3 csak color_temp; a csoport HA szerint xy-t is jelent
        self.srv.state("light.techo", "on", supported_color_modes=["color_temp", "xy"])
        self.srv.state("light.techo_1", "on", supported_color_modes=["color_temp", "xy"])
        self.srv.state("light.techo_2", "off", supported_color_modes=["color_temp"])
        self.srv.state("light.techo_3", "off", supported_color_modes=["color_temp"])
        self.assertTrue(wait_for(lambda: self.tile("light.techo")["colors"] is False))
        # A két színtelen tag átmenetileg unavailable lesz, attribútumok nélkül -> NEM ugorhat fel a színválasztó!
        self.srv.house.states["light.techo_2"] = {"entity_id": "light.techo_2", "state": "unavailable", "attributes": {}}
        self.srv.house.states["light.techo_3"] = {"entity_id": "light.techo_3", "state": "unavailable", "attributes": {}}
        self.srv.state("light.techo_2", "unavailable")
        self.srv.state("light.techo_3", "unavailable")
        self.assertTrue(wait_for(lambda: not self.tile("light.techo_2")["available"]))
        self.assertFalse(self.tile("light.techo")["colors"])


class GroupColors(Case):
    """Csoport színválasztója: csupa színes, vegyes, színtelen, ágyazott, elérhetetlen, ismeretlen."""

    def _set_modes(self, eid, modes, state="on"):
        st = self.house.states[eid]
        a = {**st["attributes"], "supported_color_modes": modes}
        if modes is None:
            a.pop("supported_color_modes", None)
        self.house.states[eid] = {**st, "state": state, "attributes": a}

    def test_all_color_mixed_and_plain_groups(self):
        # Csupa színes csoport
        self._set_modes("light.techo", ["color_temp", "xy"])
        for eid in ("light.techo_1", "light.techo_2", "light.techo_3"):
            self._set_modes(eid, ["color_temp", "xy"])
        d = self.live("light.techo")
        self.assertTrue(d["colors"])
        self.assertIs(d["color_picker"], True)

        # Vegyes csoport (még ha a csoport xy-t jelent is): a csoportnál nincs szín, a színes tagnál van
        self._set_modes("light.techo_2", ["color_temp"])
        d = self.live("light.techo")
        self.assertFalse(d["colors"])
        self.assertIsNone(d["color_picker"])
        self.assertTrue(self.live("light.techo_1")["colors"])

        # Színtelen tagok, miközben a csoport xy-t jelent
        for eid in ("light.techo_1", "light.techo_2", "light.techo_3"):
            self._set_modes(eid, ["color_temp"])
        self.assertFalse(self.live("light.techo")["colors"])

    def test_nested_group_uses_leaf_members(self):
        # light.cocina tartalmazza light.techo-t (3 végső tag) és light.barra-t
        self._set_modes("light.cocina", ["color_temp", "rgb"])
        for eid in KITCHEN:
            self._set_modes(eid, ["color_temp", "rgb"])
        self.assertTrue(self.live("light.cocina")["colors"])
        # Egyetlen végső tag színtelen -> a külső csoportnál sincs szín
        self._set_modes("light.techo_3", ["color_temp"])
        self.assertFalse(self.live("light.cocina")["colors"])

    def test_unavailable_and_unknown_members(self):
        self._set_modes("light.techo", ["color_temp", "xy"])
        for eid in ("light.techo_1", "light.techo_2", "light.techo_3"):
            self._set_modes(eid, ["color_temp", "xy"])
        # Egy elérhetetlen tag attribútumok nélkül is megőrzi a known_colors alapján a színképességet
        self._set_modes("light.techo_2", None, state="unavailable")
        known = {"light.techo_1": True, "light.techo_2": True, "light.techo_3": True}
        d = model.live(self.by_id["light.techo"], self.get, known_colors=known)
        self.assertTrue(d["colors"])
        # Ha az elérhetetlen tag korábban színtelen volt, a csoport továbbra is színtelen marad
        known["light.techo_2"] = False
        d = model.live(self.by_id["light.techo"], self.get, known_colors=known)
        self.assertFalse(d["colors"])
        # Ha egyetlen tag adata sem ismert (mind unavailable és nincs előzmény), a csoport saját adata számít
        for eid in ("light.techo_1", "light.techo_2", "light.techo_3"):
            self._set_modes(eid, None, state="unavailable")
        d = model.live(self.by_id["light.techo"], self.get, known_colors={})
        self.assertTrue(d["colors"])
        self._set_modes("light.techo", ["color_temp"])
        d = model.live(self.by_id["light.techo"], self.get, known_colors={})
        self.assertFalse(d["colors"])

    def test_color_off_on_group_or_member(self):
        self._set_modes("light.techo", ["color_temp", "xy"])
        for eid in ("light.techo_1", "light.techo_2", "light.techo_3"):
            self._set_modes(eid, ["color_temp", "xy"])
        # A csoporton kikapcsolva: színek eltűnnek, de a csoport kapcsolója Ki állásban marad; a tagok színezhetők
        d = model.live(self.by_id["light.techo"], self.get, color_off={self.key("light.techo")})
        self.assertFalse(d["colors"])
        self.assertIs(d["color_picker"], False)
        self.assertTrue(model.live(self.by_id["light.techo_1"], self.get, color_off={self.key("light.techo")})["colors"])
        # Egy tagon kikapcsolva: a csoportnál is eltűnik
        d = model.live(self.by_id["light.techo"], self.get, color_off={self.key("light.techo_1")})
        self.assertFalse(d["colors"])
        self.assertIsNone(d["color_picker"])


if __name__ == "__main__":
    unittest.main()
