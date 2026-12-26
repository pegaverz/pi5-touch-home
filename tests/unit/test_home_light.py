#!/usr/bin/env python3
"""Az Otthon ablak fénye (home_light.py) és a csempék feliratai: olvashatóság, fényerő, átmenet, közös képek."""
import unittest

import _fake_gtk
import _helpers  # noqa: F401
import design
import ha_temps
import ha_text as text


def lum(rgb):
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (v / 255 for v in rgb)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a, b):
    a, b = sorted((lum(a), lum(b)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


class Case(unittest.TestCase):
    def setUp(self):
        ctx = _fake_gtk.loaded("home_light")
        _loop, mods = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.light = mods["home_light"]
        self.addCleanup(self.light._images.clear)


class Look(Case):
    def test_tile_text_is_readable_at_every_brightness(self):
        for theme in ("light", "dark"):
            pal = design.palette(theme)
            for share in (0.0, 0.01, 0.35, 0.8, 1.0):
                for ink in ("lit_fg", "lit_dim"):
                    self.assertGreaterEqual(contrast(rgb(pal[ink]), self.light.lit_rgb(pal, share)), 4.5, (theme, share, ink))

    def test_the_ends_are_the_approved_colors(self):
        pal = design.palette("dark")
        self.assertEqual(self.light.lit_rgb(pal, 1.0), rgb("#ffda9c"))
        self.assertEqual(self.light.lit_rgb(pal, 0.0), rgb("#da9648"))
        steps = [lum(self.light.lit_rgb(pal, s / 10)) for s in range(11)]
        self.assertEqual(steps, sorted(set(steps)))

    def test_white_text_on_every_evening_band(self):
        for v in range(-200, 400, 5):
            self.assertGreaterEqual(contrast((255, 255, 255), ha_temps.tint(v / 10, "°C", "dark")), 4.5, v / 10)

    def test_light_falls_from_above(self):
        mid = [self.light.ray(0.5, v / 10) for v in range(11)]
        self.assertEqual(mid, sorted(mid, reverse=True))
        self.assertGreater(mid[0], 0.7)
        self.assertEqual(mid[-1], 0.0)
        self.assertAlmostEqual(self.light.ray(0.2, 0.1), self.light.ray(0.8, 0.1))


class Images(Case):
    def test_shared_and_capped(self):
        made = []
        for i in range(100):
            self.light._shared(i, lambda i=i: made.append(i) or i)
            self.light._shared("mindig", lambda: made.append("mindig") or 1)
        self.assertEqual(made.count("mindig"), 1)
        self.assertEqual(len(self.light._images), self.light.MAX_IMAGES)

    def test_shadow_fades_out_at_its_edge(self):
        for kind in self.light.SHADOWS:
            for scale in (0.6, 2 / 3, 1.2):
                c = self.light.Shadow(kind, scale).corner
                self.assertEqual(len(c), len(c[0]))
                self.assertLess(max(c[0]), 0.02, kind)              # nincs látható széle
                self.assertGreater(c[-1][-1], 0.6, kind)
                self.assertLess(len(c), 120, kind)                  # kis kép marad


class Motion(Case):
    ON = {"alarm": False, "controllable": True, "kind": "light", "on": True, "available": True, "members": [],
          "level": {"action": "brightness", "value": 80}}

    def run_for(self, light, t0, s, step=1 / 60):
        n = 0
        while light.step(t0 + n * step):
            n += 1
            self.assertLessEqual(n * step, s + 0.05)
        return n * step

    def test_first_sight_is_instant_then_it_glides(self):
        light = self.light.Light()
        self.assertFalse(light.aim(self.ON, False))
        self.assertEqual((light.on, light.share), (1.0, 0.8))
        self.assertTrue(light.aim({**self.ON, "on": False}, False))
        self.assertTrue(light.step(10.0))
        self.assertTrue(light.step(10.1))
        self.assertTrue(0 < light.on < 1)
        self.assertEqual(light.share, 0.8)                          # kialvás közben nem változik a színe
        self.assertAlmostEqual(0.1 + self.run_for(light, 10.1, 0.25), 0.25, delta=0.05)
        self.assertEqual(light.on, 0.0)

    def test_follows_the_brightness_and_can_turn_back(self):
        light = self.light.Light()
        light.aim(self.ON, False)
        for i, v in enumerate((70, 50, 20)):
            light.aim({**self.ON, "level": {"action": "brightness", "value": v}}, False)
            light.step(i)
            light.step(i + 0.1)
        self.assertTrue(0.2 < light.share < 0.8)
        light.aim({**self.ON, "on": False}, False)
        light.step(5)
        light.step(5.05)
        before = light.on
        light.aim(self.ON, False)
        light.step(6)
        self.assertEqual(light.on, before)                          # nem ugrik
        self.run_for(light, 6, 0.25)
        self.assertEqual((light.on, light.share), (1.0, 0.8))

    def test_without_animation_it_jumps(self):
        light = self.light.Light()
        light.aim(self.ON, False)
        self.assertFalse(light.aim({**self.ON, "on": False}, True))
        self.assertEqual(light.on, 0.0)


class Labels(unittest.TestCase):
    def tile(self, **kw):
        return {"name": "Páramentesítő", "short": "Páramentesítő", "place": "Konyha", "kind": "outlet", "members": [], **kw}

    def test_favorites_name_the_room_below(self):
        d = self.tile()
        self.assertEqual(text.tile_name(d, True), "Páramentesítő")
        self.assertEqual("".join(text.tile_parts(d, "Ki", True)), "Konyha, ki")
        self.assertEqual("".join(text.tile_parts(d, "63%", True)), "Konyha, 63%")
        self.assertEqual("".join(text.tile_parts(d, "Ki", False)), "Ki")
        self.assertEqual("".join(text.tile_parts(self.tile(place=""), "Ki", True)), "Ki")

    def test_only_the_room_is_cut(self):
        parts = text.tile_parts(self.tile(place="Tetőtéri nappali"), "40% lehúzva", True)
        cut = text.shorten(parts, lambda t: len(t) <= 22)
        self.assertTrue(cut.endswith(", 40% lehúzva"), cut)
        self.assertLessEqual(len(cut), 22)

    def test_brightness_share(self):
        level = {"action": "brightness", "value": 60}
        on, off = {"on": True}, {"on": False}
        for members, lv, want in (([], level, 0.6), ([], None, 1.0), ([], {"action": "position", "value": 20}, 1.0),
                                  ([on, off, off], level, 0.2), ([on, on], level, 0.6), ([off, off], level, 0.6)):
            self.assertAlmostEqual(text.light_share(self.tile(kind="light", members=members, level=lv)), want)

    def test_own_color_only_when_colored(self):
        self.assertIsNone(text.own_color(self.tile(kind="light", hs=None)))
        self.assertIsNone(text.own_color(self.tile(kind="light", hs=[30, 4])))
        self.assertIsNotNone(text.own_color(self.tile(kind="light", hs=[272, 65])))


if __name__ == "__main__":
    unittest.main()
