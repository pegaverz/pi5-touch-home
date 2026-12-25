"""Az Otthon gomb és ablak (36a): szövegek, koppintások, helyek a sávon és a képernyőn."""
import _helpers

import os
import unittest

import _fake_ha as fake
import design
import ha_model as model
import ha_store as store
import ha_text as text
from fs_transition import lerp

S = 2 / 3
ALIGNS = ("left", "center", "right")


def snap(status="connected", lights=0, opened=(), alarms=(), openings=1):
    return {"status": status, "summary": {
        "lights_on": lights, "lights_off": lights, "openings_total": openings,
        "open": [{"name": n, "kind": k} for n, k in opened],
        "alarms": [{"name": n, "kind": k} for n, k in alarms]}}


def label(s):
    a, b, c, warn = text.bar_label(s)
    return a + b + c, warn


class BarText(unittest.TestCase):
    def test_order(self):
        door, leak = [("Teraszajtó", "door")], [("Vízóra", "water")]
        for s, want in ((snap("disconnected", 3, door, leak), ("Nincs kapcsolat", False)),
                        (snap("auth_failed"), ("Nincs kapcsolat", False)),
                        (snap(lights=3, opened=door, alarms=leak), ("Víz: Vízóra", True)),
                        (snap(alarms=[*leak, ("Konyha", "smoke")]), ("2 riasztás", True)),
                        (snap(lights=3, opened=door), ("Teraszajtó nyitva", True)),
                        (snap(opened=[*door, ("Bejárat", "door")]), ("2 ajtó nyitva", True)),
                        (snap(opened=[("A", "window")] * 3), ("3 ablak nyitva", True)),
                        (snap(opened=[*door, ("A", "window")]), ("2 ajtó, ablak nyitva", True)),
                        (snap(lights=3), ("3 lámpa ég", False)),
                        (snap(), ("Nem ég lámpa", False))):
            self.assertEqual(label(s), want)

    def test_the_room_is_named_too(self):
        s = snap()
        s["summary"]["open"] = [{"name": "Ablak", "kind": "window", "place": "Konyha"}]
        self.assertEqual((label(s), text.headline(s)), (("Konyha · Ablak nyitva", True), "Konyha · Ablak nyitva"))
        s["summary"]["alarms"] = [{"name": "Érzékelő", "kind": "water", "place": "Fürdő"}]
        self.assertEqual((label(s)[0], text.headline(s)), ("Víz: Fürdő · Érzékelő",) * 2)
        parts = ("Gyerekszoba · ", "Ablak", " nyitva")
        self.assertEqual(text.shorten(parts, lambda t: len(t) <= 24), "Gyerekszoba · Ab… nyitva")
        self.assertEqual(text.shorten(parts, lambda t: len(t) <= 16), "Gyereksz… nyitva")

    def test_only_the_name_gets_shorter(self):
        parts = ("Víz: ", "Mosogató alatti érzékelő", " nyitva")
        self.assertEqual(text.shorten(parts, lambda s: True), "".join(parts))
        for n in (16, 20, 25):
            out = text.shorten(parts, lambda s, n=n: len(s) <= n)
            self.assertLessEqual(len(out), n)
            self.assertTrue(out.startswith("Víz: M") and out.endswith("… nyitva"), out)

    def test_headline(self):
        door = [("Teraszajtó", "door"), ("Konyhaablak", "window")]
        self.assertEqual(text.headline(snap(opened=door)), "Teraszajtó, Konyhaablak nyitva")
        self.assertEqual(text.headline(snap(opened=door), "Konyha"), "Konyha")
        self.assertEqual(text.headline(snap()), "Minden ajtó és ablak zárva")
        self.assertEqual(text.headline(snap(openings=0)), "Kedvencek")
        self.assertEqual(text.headline(snap("disconnected"), "Konyha"), "Nincs kapcsolat a Home Assistanttal")


class Tiles(unittest.TestCase):
    """A 12 szobás ál-ház minden csempéje."""

    def setUp(self):
        self.house = h = fake.panel_house()
        prefs = store.Prefs(os.devnull + "-nincs")
        prefs.shown = {f"r:{e['id']}" for e in h.entities if e["entity_id"].startswith(("lock.", "cover."))}
        self.lay = model.build(h.areas, h.devices, h.entities, h.states, prefs)

    def tile(self, name, state=None):
        t = next(t for t in self.lay.visible() if t.name == name)
        if state is not None:
            self.house.states[t.main.id] = {**self.house.states[t.main.id], "state": state}
        return {"name": t.name, **model.live(t, self.house.states.get)}

    def test_the_house_is_big_enough(self):
        self.assertEqual(len(self.house.areas), 12)
        self.assertGreaterEqual(len(self.lay.visible()), 40)

    def test_state_and_look(self):
        for name, state, want in (
                ("Konyha pultvilágítás", None, ("70%", "on")), ("Konyha étkezőlámpa", None, ("Ki", "off")),
                ("Karácsonyfa", None, ("Be, 18 W", "on")), ("Nappali fűtés", None, ("20,9°, cél 21,5°", "on")),
                ("Nappali redőny", None, ("40% lehúzva", "off")), ("Hálószoba redőny", None, ("Lehúzva", "off")),
                ("Nappali redőny", "closing", ("Lemegy", "off")), ("Garázskapu", None, ("Zárva", "off")),
                ("Garázskapu", "open", ("Nyitva", "warn")), ("Okoszár", None, ("Zárva", "off")),
                ("Porszívó", None, ("Töltőn, 86%", "off")), ("Teraszajtó", None, ("Nyitva", "warn")),
                ("Konyhaablak", None, ("Zárva", "sensor")), ("Vízóra", None, ("Száraz", "sensor")),
                ("Vízóra", "on", ("Víz!", "warn")), ("Füstjelző", "on", ("Füst!", "warn")),
                ("Kinti levegő", None, ("−1,2°, 81%", "sensor")),
                ("Konyha étkezőlámpa", "unavailable", ("Nem érhető el", "off"))):
            with self.subTest(name=name, state=state):
                d = self.tile(name, state)
                self.assertEqual((text.tile_state(d), text.tile_look(d)), want)

    def test_every_tile_has_an_icon_file(self):
        for n in {*text.ICONS.values(), "ha_down", "nav_ha", "ha_more", "ha_hide"}:
            self.assertTrue(os.path.exists(os.path.join(_helpers.SRC, "icons", n + ".svg")), n)
        for t in self.lay.visible():
            self.assertIn(self.tile(t.name)["kind"], text.ICONS)

    def test_taps(self):
        for name, state, want in (("Konyha étkezőlámpa", None, ("toggle", None)), ("Teraszajtó", None, ("detail", None)),
                                  ("Kinti levegő", None, ("detail", None)), ("Nappali fűtés", None, ("detail", None)), ("Hálószoba redőny", None, ("on", None)),
                                  ("Nappali redőny", None, ("off", None)), ("Nappali redőny", "opening", ("stop", None)),
                                  ("Okoszár", None, ("toggle", "Nyitás? Koppints újra")),
                                  ("Okoszár", "unlocked", ("toggle", "Zárás? Koppints újra")),
                                  ("Garázskapu", None, ("on", "Nyitás? Koppints újra")),
                                  ("Garázskapu", "opening", ("stop", None)),
                                  ("Garázskapu", "open", ("off", "Zárás? Koppints újra")),
                                  ("Tükörlámpa", "unavailable", (None, None))):
            with self.subTest(name=name, state=state):
                d = self.tile(name, state)
                self.assertEqual((text.tap_action(d), text.confirm_text(d)), want)

    def test_room_line(self):
        room = {"temperature": 22.4, "lights_on": 1, "tiles": [1, 2]}
        self.assertEqual(text.room_sub(room), "22,4°, 1 lámpa ég")
        self.assertEqual(text.room_sub({**room, "lights_on": 0}), "22,4°")
        self.assertEqual(text.room_sub({"temperature": None, "lights_on": 0, "tiles": [1, 2]}), "2 eszköz")


class Bar(unittest.TestCase):
    def test_place_in_every_layout(self):
        for has_x in (False, True):
            for align in ALIGNS:
                conf = design.build_waybar_config(S, align, bar_close=has_x, ha=True)
                self.assertIn(design.BAR_HA, conf["modules-left" if align == "center" else "modules-center"])
                conf = design.build_waybar_config(S, align, bar_close=has_x)
                self.assertNotIn(design.BAR_HA, [m for k, v in conf.items() if k.startswith("modules-") for m in v])

    def test_the_other_buttons_do_not_move(self):
        for width, scale in ((1280, S), (1280, .6), (1280, .8), (1920, 1.0)):
            for align in ALIGNS:
                for has_x in (False, True):
                    for x in range(0, width, 3):
                        old = design.bar_button_at(x, width, scale, align, has_x)
                        new = design.bar_button_at(x, width, scale, align, has_x, True)
                        self.assertIn(new, (old, design.BAR_HA) if old is None else (old,), (scale, align, has_x, x))

    def test_wide_button_is_found_and_gaps_match(self):
        for scale in (.6, S, .8):
            for align in ALIGNS:
                x, _y, w, _h = design.ha_button_rect(1280, 720, scale, align)
                for has_x in (False, True):
                    for px in (x, x + w // 2, x + w - 1):
                        self.assertEqual(design.bar_button_at(px, 1280, scale, align, has_x, True), design.BAR_HA)
                    gaps = design.bar_gaps(1280, scale, align, has_x, True)
                    for px in range(1280):
                        self.assertEqual(any(a <= px < b for a, b in gaps),
                                         design.bar_button_at(px, 1280, scale, align, has_x, True) is None)

    def test_rect(self):
        self.assertEqual(design.ha_button_rect(1280, 720, S, "center"), (12, 666, 236, 52))
        for align in ("left", "right"):
            self.assertEqual(design.ha_button_rect(1280, 720, S, align), (522, 666, 236, 52))


class Panel(unittest.TestCase):
    def setUp(self):
        ns = _helpers.load_defs("home_panel.py", ["panel_rect", "grow_rect", "fade"],
                                {"pth_design": design, "lerp": lerp})
        self.rect, self.grow, self.fade = ns["panel_rect"], ns["grow_rect"], ns["fade"]

    def test_place(self):
        self.assertEqual(self.rect(1280, 720, S, "center"), (12, 68, 1056, 584))
        for align in ("left", "right"):
            self.assertEqual(self.rect(1280, 720, S, align), (112, 68, 1056, 584))

    def test_fits_the_screen_in_every_size(self):
        for w, h in ((1280, 720), (1920, 1080), (1024, 600)):
            for scale in (.6, S, .8, 1.0):
                for align in ALIGNS:
                    x, y, pw, ph = self.rect(w, h, scale, align)
                    self.assertTrue(x > 0 and y > 0 and x + pw < w and y + ph < h - design.dp(56, scale))

    def test_grows_out_of_the_button(self):
        btn, pan = design.ha_button_rect(1280, 720, S, "left"), self.rect(1280, 720, S, "left")
        self.assertEqual(self.grow(btn, pan, 0.0)[0], btn)
        self.assertEqual(self.grow(btn, pan, 1.0), (pan, 0.0))
        tops = [self.grow(btn, pan, e / 10)[0][1] for e in range(11)]
        self.assertEqual(tops, sorted(tops, reverse=True))

    def test_fade(self):
        self.assertEqual([self.fade(e, .5) for e in (0, .5, .75, 1)], [0, 0, .5, 1])


if __name__ == "__main__":
    unittest.main()
