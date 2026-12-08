"""Gyorsbeállítások központ, fényerő/esti fény, MPRIS, toast és design tokenek unit tesztjei."""
import os
import tempfile
import unittest

import _helpers  # noqa: F401
import design
import display_brightness as dbright
import mpris
import quick_settings as qs
import settings
import volume_popover as vp


class TestQuickSettingsPure(unittest.TestCase):
    def test_sliders_match_segment_count(self):
        vol_segs = design.level_count(vp.VOL_LO, vp.VOL_HI, vp.VOL_STEP)
        br_segs = design.level_count(qs.BRIGHT_LO, qs.BRIGHT_HI, qs.BRIGHT_STEP)
        self.assertEqual(vol_segs, 21)
        self.assertEqual(br_segs, vol_segs)

    def test_panel_helpers(self):
        self.assertEqual(qs.panel_halign_for_nav("left"), "end")
        self.assertEqual(qs.panel_halign_for_nav("center"), "end")
        self.assertEqual(qs.panel_halign_for_nav("right"), "start")
        self.assertEqual(qs.wifi_tile_subtitle(False, "Otthon"), "Kikapcsolva")
        self.assertEqual(qs.wifi_tile_subtitle(True, "KonyhaWiFi", 85), "KonyhaWiFi")
        self.assertEqual(qs.wifi_tile_subtitle(True, None, 0), "Nincs hálózat")
        self.assertEqual(qs.bt_tile_subtitle(False, "Hangszóró"), "Kikapcsolva")
        self.assertEqual(qs.bt_tile_subtitle(True, "Nincs csatlakoztatva"), "Bekapcsolva")
        self.assertEqual(qs.bt_tile_subtitle(True, "Hangszóró"), "Hangszóró")
        self.assertEqual(qs.night_tile_subtitle(False), "Ki")
        self.assertEqual(qs.night_tile_subtitle(True, 3400), "Be (3400 K)")
        self.assertEqual(qs.media_subtitle("Előadó", "Spotify"), "Előadó · Spotify")

    def test_css_and_waybar_assets(self):
        css = design.build_css(2 / 3, "sage")
        for token in (".ds-qs-panel", ".ds-qs-tile", ".ds-qs-media", ".ds-toast-pill"):
            self.assertIn(token, css)
        self.assertEqual(css.count("{"), css.count("}"))
        wcss = design.build_waybar_css(2 / 3, "dark", "sage")
        self.assertIn("#custom-quick.active", wcss)
        names = {spec[0] for spec in design.waybar_icon_specs("light")}
        self.assertIn("nav_quick_active.svg", names)


class TestBrightnessAndNightLight(unittest.TestCase):
    def test_gamma_and_hw_combine_without_overlay(self):
        # Támogatás nélküli kijelzőnél (None) nincs szoftveres előtét és nincs változtatás
        res_none = dbright.compute_combined_factors(45, True, None, 3400)
        self.assertEqual(res_none, {"gamma_rgb": (1.0, 1.0, 1.0), "hw_pct": 100})
        self.assertNotIn("overlay_rgba", res_none)
        self.assertEqual(dbright.method_label(None), dbright.METHOD_UNSUPPORTED)

        # wlr gamma módban mindkét szorzó együtt érvényesül, és hardveresnél nincs dupla sötétítés
        g_both = dbright.compute_combined_factors(50, True, "gamma", 3400)["gamma_rgb"]
        g_dim = dbright.compute_combined_factors(50, False, "gamma", 3400)["gamma_rgb"]
        self.assertAlmostEqual(g_both[0], g_dim[0], places=3)
        self.assertLess(g_both[2], g_dim[2])
        g_hw = dbright.compute_combined_factors(50, False, "backlight", 3400)["gamma_rgb"]
        self.assertEqual(g_hw, (1.0, 1.0, 1.0))

    def test_unsupported_resets_saved_software_brightness(self):
        with tempfile.TemporaryDirectory() as d:
            sf = os.path.join(d, "settings.json")
            orig_sp = settings.settings_path
            try:
                settings.settings_path = lambda path=None: path or sf
                cfg = settings.defaults()
                cfg["display"]["brightness"] = 45
                cfg["display"]["night_light"] = True
                settings.save(cfg, sf)
                orig_bl = dbright.find_backlight_dir
                orig_ddc = dbright.detect_ddc
                orig_env = os.environ.get("PTH_TEST")
                try:
                    os.environ["PTH_TEST"] = "1"
                    dbright.find_backlight_dir = lambda *a, **kw: None
                    dbright.detect_ddc = lambda *a, **kw: False
                    ctl = dbright.BrightnessController(cfg, persist_reset=True)
                finally:
                    dbright.find_backlight_dir = orig_bl
                    dbright.detect_ddc = orig_ddc
                    if orig_env is None:
                        os.environ.pop("PTH_TEST", None)
                    else:
                        os.environ["PTH_TEST"] = orig_env
                self.assertIsNone(ctl.method)
                self.assertFalse(ctl.supports_brightness())
                self.assertFalse(ctl.supports_night_light())
                self.assertEqual(ctl.brightness, 100)
                self.assertIs(ctl.night_light, False)
                reloaded = settings.load(sf)
                self.assertEqual(reloaded["display"]["brightness"], 100)
                self.assertIs(reloaded["display"]["night_light"], False)
            finally:
                settings.settings_path = orig_sp

    def test_backlight_detection(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(dbright.find_backlight_dir(d))
            bl = os.path.join(d, "intel_backlight")
            os.makedirs(bl)
            open(os.path.join(bl, "brightness"), "w").write("100\n")
            open(os.path.join(bl, "max_brightness"), "w").write("255\n")
            self.assertEqual(dbright.find_backlight_dir(d), bl)

    def test_settings_display_brightness_validation(self):
        with tempfile.TemporaryDirectory() as d:
            sf = os.path.join(d, "settings.json")
            open(sf, "w").write('{"display": {"brightness": 140, "night_light": true, "night_light_kelvin": 1000}}')
            loaded = settings.load(sf)
            self.assertEqual(loaded["display"]["brightness"], 100)
            self.assertIs(loaded["display"]["night_light"], True)
            self.assertEqual(loaded["display"]["night_light_kelvin"], 1800)


class TestMprisPure(unittest.TestCase):
    def test_parse_and_pick_filters_empty_and_playerctld(self):
        self.assertIsNone(mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.playerctld", "playerctld",
            {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "X"}},
        ))
        self.assertIsNone(mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.chromium.instance1", "Chromium",
            {"PlaybackStatus": "Stopped", "Metadata": {"xesam:title": "Videó"}},
        ))
        self.assertIsNone(mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.chromium.instance1", "Chromium",
            {"PlaybackStatus": "Playing", "Metadata": {}},
        ))
        paused = mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.mpv", "mpv",
            {"PlaybackStatus": "Paused", "Metadata": {"xesam:title": "Dal A", "xesam:artist": ["Zenész"]}},
        )
        playing = mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.spotify", "Spotify",
            {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "Reggeli jazz", "xesam:artist": ["Rádió"]}},
        )
        self.assertEqual(mpris.pick_active_player([paused, playing])["player"], "Spotify")
        self.assertIsNone(mpris.pick_active_player([]))


if __name__ == "__main__":
    unittest.main()
