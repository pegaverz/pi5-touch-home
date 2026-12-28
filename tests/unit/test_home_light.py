#!/usr/bin/env python3
"""Az Otthon ablak fénye (home_light.py) és a csempék feliratai: olvashatóság, fényerő, átmenet, közös képek."""
import unittest

import _fake_gtk
import _helpers  # noqa: F401
import design
import ha_temps
import ha_text as text
import home_color
import theme


def contrast(a, b):
    return theme.contrast(*(c if isinstance(c, str) else theme.hexa(c) for c in (a, b)))


class Case(unittest.TestCase):
    def setUp(self):
        ctx = _fake_gtk.loaded("home_light")
        _loop, mods = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.light = mods["home_light"]
        self.addCleanup(self.light._images.clear)


class Look(Case):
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


def lamp(value=80, **kw):
    return {"alarm": False, "controllable": True, "kind": "light", "on": value > 0, "available": True, "members": [],
            "level": {"action": "brightness", "value": value}, **kw}


def climate(state, action=None, **kw):
    return {"alarm": False, "controllable": True, "kind": "climate", "state": state, "on": state != "off", "available": True,
            "members": [], "level": None, "action": action, **kw}


PAL = design.palette("dark")
HUES = [(h, s) for h in range(0, 360, 15) for s in (0, 12, 40, 70, 100)]


class Tones(unittest.TestCase):
    """home_color.tone(): egyetlen szín a csempének, a csúszkának és a részletablaknak."""

    def test_white_follows_the_table(self):
        for kelvin, low, full in theme.WHITES:
            for share, want in ((0.0, low), (1.0, full)):
                got = home_color.tone(lamp(kelvin=kelvin), PAL, share).rgb
                self.assertEqual(theme.hexa(got), want, kelvin)
        ends = [home_color.tone(lamp(kelvin=k), PAL).rgb for k in (1500, 2000, 6500, 9000)]
        self.assertEqual(ends[0], ends[1])
        self.assertEqual(ends[2], ends[3])

    def test_white_has_no_jumps(self):
        row = [home_color.tone(lamp(kelvin=k), PAL).rgb for k in range(1900, 6700, 10)]
        self.assertLess(max(home_color.distance(a, b) for a, b in zip(row, row[1:], strict=False)), 1.5)

    def test_without_temperature_it_is_the_warm_row(self):
        warm = home_color.tone(lamp(100, kelvin=2700), PAL)
        self.assertEqual(warm, home_color.tone(lamp(100), PAL))
        self.assertEqual(warm, home_color.tone({**lamp(), "level": None}, PAL))
        self.assertEqual((warm.fg, warm.dim), (theme.INK, theme.INK_DIM))

    def test_text_is_readable_on_every_tile(self):
        shares = (0.0, 0.01, 0.1, 0.53, 1.0)
        tiles = [home_color.tone(lamp(**kw), PAL, s) for s in shares
                 for kw in ([{"kelvin": k} for k in range(2000, 6600, 100)] + [{"hs": hs} for hs in HUES])]
        tiles += [home_color.tone(climate(m, a), PAL) for m in (*theme.CLIMATE, "heat_cool", "egyéni")
                  for a in (None, "idle", *home_color.ACTIONS)]
        for key in theme.ACCENT_KEYS:
            tiles += [home_color.tone({**lamp(), "kind": "outlet"}, design.palette(t, key)) for t in ("light", "dark")]
        for t in tiles:
            for color in (t.fg, t.dim):
                self.assertGreaterEqual(contrast(color, t.rgb), 4.5, t)
        for t in (home_color.tone(lamp(kelvin=k), PAL, s) for k in range(2700, 6600, 100) for s in shares):
            self.assertGreaterEqual(contrast(t.fg, t.rgb), 7.0, t)

    def test_text_colors_are_few(self):
        """Az ikonok képe a szövegszínnel készül: folyamatosan változó fénynél sem lehet belőlük akármennyi."""
        inks = {c for s in range(0, 101, 5) for kw in ([{"kelvin": k} for k in range(2000, 6600, 50)] + [{"hs": hs} for hs in HUES])
                for c in home_color.tone(lamp(**kw), PAL, s / 100)[2:]}
        self.assertLess(len(inks), 60)

    def test_colored_light_keeps_its_hue_but_not_its_glare(self):
        for hue in range(0, 360, 10):
            weak, full = (home_color.tone(lamp(hs=(hue, 100)), PAL, s).rgb for s in (0.0, 1.0))
            _l, chroma, got = theme.to_lch(full)
            self.assertLessEqual(chroma, home_color.MAX_CHROMA + 0.002)
            want = theme.to_lch(text.hs_rgb(hue, 100))[2]
            self.assertLess(abs((got - want + 180) % 360 - 180), 4, hue)
            self.assertLessEqual(theme.luminance(theme.hexa(weak)), theme.luminance(theme.hexa(full)) + 0.01)

    def test_red_tile_is_true_red_with_readable_light_text(self):
        for share in (0.0, 0.5, 1.0):
            t = home_color.tone(lamp(hs=(0, 100)), PAL, share)
            r, g, b = t.rgb
            self.assertTrue(r > 140 and g < 35 and b < 35, (share, t.rgb))
            self.assertEqual(t.fg, theme.INK_LIGHT)
            self.assertGreaterEqual(contrast(t.fg, t.rgb), 4.6)
            self.assertGreaterEqual(contrast(t.dim, t.rgb), 4.6)
        # A többi szín változatlanul sötét szöveget kap
        for hs in ((28, 100), (120, 100), (230, 100), (275, 95), (325, 75)):
            t = home_color.tone(lamp(hs=hs), PAL, 1.0)
            self.assertNotEqual(t.fg, theme.INK_LIGHT, hs)

    def test_red_orange_pink_transition_is_smooth_and_readable(self):
        # A három rögzített szín maradjon változatlan
        self.assertEqual(theme.hexa(home_color.tone(lamp(hs=(0, 100)), PAL, 1.0).rgb), "#c9120b")
        self.assertEqual(theme.hexa(home_color.tone(lamp(hs=(28, 100)), PAL, 1.0).rgb), "#ff7700")
        self.assertEqual(theme.hexa(home_color.tone(lamp(hs=(325, 75)), PAL, 1.0).rgb), "#f355ac")
        self.assertEqual(home_color.tone(lamp(hs=(0, 100)), PAL, 1.0).fg, theme.INK_LIGHT)
        self.assertEqual(home_color.tone(lamp(hs=(28, 100)), PAL, 1.0).fg, "#241302")
        self.assertEqual(home_color.tone(lamp(hs=(325, 75)), PAL, 1.0).fg, "#250f1b")

        # 0–360° fokonként: minden köztes színen >= 4,5:1 kontraszt, a piros határon nincs ugrás
        for share in (0.0, 0.5, 1.0):
            tones = [home_color.tone(lamp(hs=(h, 100)), PAL, share) for h in range(360)]
            for h, t in enumerate(tones):
                for c in (t.fg, t.dim):
                    self.assertGreaterEqual(contrast(c, t.rgb), 4.5, (share, h, theme.hexa(t.rgb), c))
            for h in range(360):
                d = home_color.distance(tones[h].rgb, tones[(h + 1) % 360].rgb)
                if h < 28 or h >= 325:
                    self.assertLessEqual(d, 8.0, (share, h, theme.hexa(tones[h].rgb), theme.hexa(tones[(h + 1) % 360].rgb), d))
                else:
                    self.assertLessEqual(d, 26.0, (share, h, d))
            if share == 1.0:
                orange_sw = [h for h in range(28) if (tones[h].fg == theme.INK_LIGHT) != (tones[h + 1].fg == theme.INK_LIGHT)]
                pink_sw = [h for h in range(325, 360) if (tones[h].fg == theme.INK_LIGHT) != (tones[(h + 1) % 360].fg == theme.INK_LIGHT)]
                self.assertEqual(len(orange_sw), 1, orange_sw)
                self.assertEqual(len(pink_sw), 1, pink_sw)

    def test_light_from_above_is_the_paler_own_color(self):
        for kw in ({"kelvin": 2700}, {"kelvin": 6500}, {"hs": (240, 100)}):
            t = home_color.tone(lamp(**kw), PAL, 1.0)
            self.assertAlmostEqual(t.shine, 0.55, places=2)
            self.assertGreater(home_color.tone(lamp(**kw), PAL, 0.1).shine, 0.5)

    def test_the_approved_warm_tile_stays(self):
        """A 2700 K-s lámpa felső fénye a jóváhagyott krémszínűtől szemre nem tér el."""
        for share in (0.1, 0.53, 0.75, 1.0):
            t = home_color.tone(lamp(kelvin=2700), PAL, share)
            for k in (0.0, 0.35, 0.75):             # a fény ereje a csempén fentről lefelé
                new = [v + (255 - v) * t.shine * k for v in t.rgb]
                old = [v + (c - v) * k for v, c in zip(t.rgb, theme.rgb("#fff4d9"), strict=True)]
                self.assertLess(home_color.distance(new, old), 9, (share, k))

    def group(self, *members):
        return lamp(60, members=[{"kind": "light", "on": True, **m} for m in members])

    def member(self, value, **kw):
        return {"level": {"action": "brightness", "value": value}, **kw}

    def test_group_mixes_by_brightness(self):
        warm, cold = self.member(90, kelvin=2700), self.member(10, kelvin=6500)
        rows = [home_color.tone(self.group(*m), PAL).rgb[2] for m in ((warm,), (warm, cold), (cold,))]
        self.assertEqual(rows, sorted(rows))
        self.assertLess(rows[1] - rows[0], rows[2] - rows[1])
        off = {**self.member(100, hs=(240, 100)), "on": False}
        self.assertEqual(home_color.tone(self.group(warm), PAL).rgb,
                         home_color.tone({**lamp(60, members=[]), "kelvin": 2700}, PAL).rgb)
        d = lamp(60, members=[{"kind": "light", "on": True, **warm}, {"kind": "light", **off}])
        self.assertEqual(theme.ink(theme.hexa(home_color.tone(d, PAL).rgb))[0], theme.INK)      # a nem égő tag színe nem számít

    def test_group_of_far_colors_takes_the_strongest(self):
        blue, red, amber, yellow = ((240, 100), (0, 100), (30, 100), (48, 90))
        d = self.group(self.member(90, hs=blue), self.member(30, hs=red))
        self.assertEqual(home_color.tone(d, PAL), home_color.tone(lamp(60, hs=blue), PAL))
        hue = [theme.to_lch(home_color.tone(x, PAL, 1.0).rgb)[2] for x in (
            lamp(hs=amber), self.group(self.member(50, hs=amber), self.member(50, hs=yellow)), lamp(hs=yellow))]
        self.assertEqual(hue, sorted(hue))

    def test_climate_shows_what_it_does(self):
        def color(state, action=None):
            return theme.hexa(home_color.tone(climate(state, action), PAL).rgb)
        for mode in ("cool", "heat", "dry", "fan_only"):
            self.assertEqual(color(mode), theme.CLIMATE[mode])
        for action, mode in (("cooling", "cool"), ("heating", "heat"), ("preheating", "heat"), ("defrosting", "heat"),
                             ("drying", "dry"), ("fan", "fan_only")):
            self.assertEqual(color("auto", action), theme.CLIMATE[mode])
            self.assertEqual(color("heat_cool", action), theme.CLIMATE[mode])
        self.assertEqual(color("cool", "fan"), theme.CLIMATE["cool"])
        self.assertEqual(color("auto"), theme.CLIMATE["auto"])
        self.assertEqual(home_color.tone(climate("cool", "idle"), PAL).rgb,
                         tuple(v * 0.82 for v in theme.rgb(theme.CLIMATE["cool"])))

    def test_everything_else_takes_the_accent(self):
        for theme_name in ("light", "dark"):
            for key in theme.ACCENT_KEYS:
                pal = design.palette(theme_name, key)
                for kind in ("outlet", "switch", "fan", "humidifier", "vacuum", "media_player", "water_heater"):
                    t = home_color.tone({**lamp(), "kind": kind}, pal)
                    self.assertEqual(t, (theme.rgb(pal["on"]), 0.0, pal["on_fg"], pal["on_dim"]))


class Motion(Case):
    ON = lamp(80, kelvin=2700)
    OFF = lamp(0)

    def run_for(self, light, t0, s, step=1 / 60):
        n = 0
        while light.step(t0 + n * step):
            n += 1
            self.assertLessEqual(n * step, s + 0.05)
        return n * step

    def test_first_sight_is_instant_then_it_glides(self):
        light, want = self.light.Light(), home_color.tone(self.ON, PAL)
        self.assertFalse(light.aim(self.ON, PAL, False))
        self.assertEqual(light.at, (1.0, *want.rgb, want.shine))
        self.assertTrue(light.aim(self.OFF, PAL, False))
        self.assertTrue(light.step(10.0))
        self.assertTrue(light.step(10.1))
        self.assertTrue(0 < light.on < 1)
        self.assertEqual(light.rgb, want.rgb)                       # a saját színéből sötétedik el
        self.assertAlmostEqual(0.1 + self.run_for(light, 10.1, 0.25), 0.25, delta=0.05)
        self.assertEqual(light.on, 0.0)

    def test_follows_the_light_and_can_turn_back(self):
        light = self.light.Light()
        light.aim(self.ON, PAL, False)
        for i, k in enumerate((3500, 5000, 6500)):
            light.aim(lamp(80, kelvin=k), PAL, False)
            light.step(i)
            light.step(i + 0.1)
        self.assertGreater(light.rgb[2], home_color.tone(self.ON, PAL).rgb[2])
        light.aim(self.OFF, PAL, False)
        light.step(5)
        light.step(5.05)
        before = light.at
        light.aim(self.ON, PAL, False)
        light.step(6)
        self.assertEqual(light.at, before)                          # nem ugrik
        self.run_for(light, 6, 0.25)
        self.assertEqual(light.rgb, home_color.tone(self.ON, PAL).rgb)

    def test_lights_up_in_its_own_color(self):
        light, blue = self.light.Light(), lamp(80, hs=(240, 100))
        light.aim(self.OFF, PAL, False)
        light.aim(blue, PAL, False)
        light.step(1)
        light.step(1.05)
        self.assertEqual(light.rgb, home_color.tone(blue, PAL).rgb)
        self.run_for(light, 1.05, 0.25)
        light.aim(self.OFF, PAL, True)
        just_on = {**lamp(80), "level": {"action": "brightness", "value": None}}
        light.aim(just_on, PAL, False)                              # a valódi fénye még nem érkezett meg
        self.assertEqual(light.tone, home_color.tone(blue, PAL))

    def test_unseen_change_costs_no_frames(self):
        light = self.light.Light()
        light.aim(self.ON, PAL, False)
        self.assertFalse(light.aim(lamp(80, kelvin=2710), PAL, False))
        self.assertEqual(light.rgb, home_color.tone(lamp(80, kelvin=2710), PAL).rgb)
        self.assertTrue(light.aim(lamp(80, kelvin=4000), PAL, False))

    def test_without_animation_it_jumps(self):
        light = self.light.Light()
        light.aim(self.ON, PAL, False)
        self.assertFalse(light.aim(self.OFF, PAL, True))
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

    def test_waiting_climate_says_so(self):
        def line(**kw):
            d = {**climate("cool", "idle"), "temperature": 23.0, "place": "Hálószoba", "open": [], "level": {"value": 24.0}, **kw}
            return "".join(text.tile_parts(d, text.tile_state(d), True))
        self.assertEqual(line(), "Hálószoba, 23,0°, hűtés, vár")
        self.assertEqual(line(state="heat_cool"), "Hálószoba, 23,0°, fűtés-hűtés, vár")
        self.assertEqual(line(temperature=None), "Hálószoba, hűtés, vár")
        for action in ("cooling", "defrosting", None):
            self.assertEqual(line(action=action), "Hálószoba, 23,0°, cél 24,0°")
        self.assertEqual(line(state="off", on=False), "Hálószoba, 23,0°, ki")


if __name__ == "__main__":
    unittest.main()
