"""running_apps.py és dokk CSS-invariánsok tesztjei (GTK nélkül)."""
import unittest

import _helpers  # noqa: F401
import design
import running_apps
import settings


class TestRunningApps(unittest.TestCase):
    def test_parse_toplevels_and_match(self):
        out = (
            "chrome-www.youtube.com__-Default: YouTube\n"
            "chromium: Új lap\n"
            "org.gnome.Calculator: Számológép\n"
            "Waydroid: Android\n"
        )
        tops = running_apps.parse_toplevels(out)
        self.assertEqual(len(tops), 4)
        cfg = settings.defaults()

        yt = {"id": "youtube", "name": "YouTube", "type": "webapp", "url": "https://www.youtube.com"}
        pwa = {"id": "ytm", "name": "YouTube Music", "type": "webapp", "url": "",
               "desktop_id": "chrome-cinhimbnkkaeohfgghhklpknlkffjgod-Default.desktop"}
        ha = {"id": "home_assistant", "name": "Otthon", "type": "webapp", "url": "http://homeassistant.local:8123"}
        br = {"id": "browser", "name": "Böngésző", "type": "browser", "url": "https://www.google.com"}
        calc = {"id": "calc", "name": "Számológép", "type": "app", "desktop_id": "org.gnome.Calculator.desktop"}
        and_set = {"id": "a1", "name": "Android beállítások", "type": "android", "package": "com.android.settings"}
        and_play = {"id": "a2", "name": "Play Áruház", "type": "android", "package": "com.android.vending"}

        self.assertTrue(running_apps.is_tile_running(yt, cfg, tops))
        self.assertTrue(running_apps.is_tile_running(
            pwa, cfg, [("crx_cinhimbnkkaeohfgghhklpknlkffjgod", "YouTube Music")]))
        self.assertFalse(running_apps.is_tile_running(ha, cfg, tops))
        self.assertTrue(running_apps.is_tile_running(br, cfg, tops))
        self.assertTrue(running_apps.is_tile_running(calc, cfg, tops))
        self.assertTrue(running_apps.is_tile_running(
            and_set, cfg, tops, android_active_pkg="com.android.settings"))
        self.assertFalse(running_apps.is_tile_running(
            and_play, cfg, tops, android_active_pkg="com.android.settings"))

    def test_dock_css_has_no_tile_background_blob_and_reserves_dot_space(self):
        css = design.build_css(2 / 3, "sage")
        self.assertIn(".ds-dock-dot", css)
        self.assertIn(".ds-icon-state.is-launch", css)
        self.assertIn(".ds-icon-state.is-err", css)
        self.assertIn("is-running .ds-dock-dot", css)
        self.assertNotIn("ds-tile-pulse", css)
        self.assertNotIn(".ds-dock-btn.launching {", css)
        self.assertNotIn(".ds-apps-tile.launching {", css)


if __name__ == "__main__":
    unittest.main()
