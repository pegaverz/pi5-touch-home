"""toplevels.py, waybar_nav.py és app_switcher.py tiszta egységtesztjei (Wayland / GTK nélkül)."""
import json
import os
import tempfile
import unittest

import _helpers  # noqa: F401
import app_switcher
import settings
import toplevels
import waybar_nav


class TestToplevelsAndHomeVisibility(unittest.TestCase):
    def test_parse_demo_windows_pipe_and_json(self):
        raw = (
            "io.pi5touchhome.Launcher|Kezdőképernyő|maximized\n"
            "chrome-www.youtube.com__-Default|YouTube|active,maximized\n"
            "chromium|Google – Chromium|minimized\n"
        )
        wins = toplevels.parse_demo_windows(raw)
        self.assertEqual(len(wins), 3)
        self.assertTrue(toplevels.is_ignored_window(wins[0]["app_id"], wins[0]["title"]))
        self.assertTrue(wins[1]["active"])
        self.assertTrue(wins[2]["minimized"])

        jraw = json.dumps([
            {"id": 10, "app_id": "waydroid.com.foo", "title": "Android", "active": False, "minimized": True},
            {"id": 11, "app_id": "chromium", "title": "Google", "active": True, "minimized": False},
        ])
        jwins = toplevels.parse_demo_windows(jraw)
        self.assertEqual(len(jwins), 2)
        sorted_w = toplevels.sort_windows(jwins)
        self.assertEqual(sorted_w[0]["app_id"], "chromium")

    def test_home_visible_and_active_window_detection(self):
        wins_none = []
        wins_min = [{"id": 1, "app_id": "chromium", "title": "Google", "active": False, "minimized": True}]
        wins_open = [{"id": 2, "app_id": "chromium", "title": "YouTube", "active": True, "minimized": False}]

        self.assertTrue(toplevels.is_home_visible({"page": "home", "switcher_open": False}, wins_none))
        self.assertTrue(toplevels.is_home_visible({"page": "home", "switcher_open": False}, wins_min))
        self.assertFalse(toplevels.is_home_visible({"page": "home", "switcher_open": False}, wins_open))
        self.assertFalse(toplevels.is_home_visible({"page": "settings", "switcher_open": False}, wins_none))
        self.assertFalse(toplevels.is_home_visible({"page": "apps", "switcher_open": False}, wins_none))
        self.assertFalse(toplevels.is_home_visible({"page": "home", "switcher_open": True}, wins_none))

        self.assertFalse(toplevels.has_visible_app_window(wins_none))
        self.assertFalse(toplevels.has_visible_app_window(wins_min))
        self.assertTrue(toplevels.has_visible_app_window(wins_open))
        self.assertFalse(toplevels.has_visible_app_window([
            {"id": 99, "app_id": "io.pi5touchhome.Launcher", "title": "Kezdőképernyő", "active": True},
        ]))


class TestWaybarNav(unittest.TestCase):
    def test_module_payloads(self):
        st_home = {"page": "home", "switcher_open": False, "qs_open": False}
        st_set = {"page": "settings", "switcher_open": False, "qs_open": False}
        st_sw = {"page": "home", "switcher_open": True, "qs_open": False}
        st_qs = {"page": "home", "switcher_open": False, "qs_open": True}
        wins_open = [{"id": 1, "app_id": "chromium", "title": "YouTube", "active": True, "minimized": False}]

        self.assertEqual(waybar_nav.module_payload("home", st_home, []), {"text": "\u200b", "tooltip": "Kezdőlap", "class": "inactive"})
        self.assertEqual(waybar_nav.module_payload("home", st_set, []), {"text": "\u200b", "tooltip": "Kezdőlap", "class": "inactive"})
        self.assertEqual(waybar_nav.module_payload("home", st_home, wins_open), {"text": "\u200b", "tooltip": "Kezdőlap", "class": "inactive"})
        self.assertEqual(waybar_nav.module_payload("switcher", st_sw, []), {"text": "\u200b", "tooltip": "Appváltó", "class": "active"})
        self.assertEqual(waybar_nav.module_payload("switcher", st_home, []), {"text": "\u200b", "tooltip": "Appváltó", "class": "inactive"})
        self.assertEqual(waybar_nav.module_payload("quick", st_qs, []), {"text": "\u200b", "tooltip": "Gyorsbeállítások", "class": "active"})
        self.assertEqual(waybar_nav.module_payload("quick", st_home, []), {"text": "\u200b", "tooltip": "Gyorsbeállítások", "class": "inactive"})
        self.assertEqual(waybar_nav.module_payload("close", st_home, []), {"text": "", "tooltip": "Bezárás", "class": "hidden"})
        self.assertEqual(waybar_nav.module_payload("close", st_home, wins_open), {"text": "\u200b", "tooltip": "Bezárás", "class": "visible"})

    def test_state_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "nav-state.json")
            old = os.environ.get("PTH_TEST_NO_SIGNAL")
            os.environ["PTH_TEST_NO_SIGNAL"] = "1"
            try:
                waybar_nav.write_launcher_state("apps", switcher_open=True, qs_open=True, path=p)
                st = waybar_nav.read_launcher_state(path=p)
                self.assertEqual(st, {"page": "apps", "switcher_open": True, "qs_open": True, "asking": False, "menu": False,
                                      "panel_open": False})
            finally:
                if old is None:
                    os.environ.pop("PTH_TEST_NO_SIGNAL", None)
                else:
                    os.environ["PTH_TEST_NO_SIGNAL"] = old


class TestAppSwitcherPure(unittest.TestCase):
    def test_build_window_entries_filters_and_labels(self):
        cfg = settings.defaults()
        wins = [
            {"id": 1, "app_id": "io.pi5touchhome.Launcher", "title": "Kezdőképernyő", "active": False, "minimized": False},
            {"id": 2, "app_id": "chromium", "title": "Google – Chromium", "active": False, "minimized": True},
            {"id": 3, "app_id": "chrome-www.youtube.com__-Default", "title": "YouTube", "active": True, "minimized": False},
            {"id": 4, "app_id": "waydroid.com.example", "title": "Android app", "active": False, "minimized": False},
        ]
        entries = app_switcher.build_window_entries(wins, cfg)
        self.assertEqual([e["id"] for e in entries], [3, 4, 2])
        self.assertEqual(entries[0]["title"], "YouTube")
        self.assertIn("Előtérben", entries[0]["subtitle"])
        self.assertIn("Android", entries[1]["subtitle"])
        self.assertIn("Háttérben", entries[2]["subtitle"])

    def test_android_icon_package_resolution(self):
        cfg = {
            "tiles": [
                {"id": "play", "type": "android", "name": "Play Áruház", "package": "com.android.vending"},
            ]
        }
        self.assertEqual(app_switcher.resolve_android_package("waydroid.com.android.vending"), "com.android.vending")
        self.assertEqual(app_switcher.resolve_android_package("Waydroid", "com.android.vending"), "com.android.vending")
        self.assertEqual(app_switcher.resolve_android_package("chromium", "com.android.vending"), "")

        wins = [
            {"id": 1, "app_id": "waydroid.com.android.settings", "title": "Beállítások", "active": False, "minimized": False},
            {"id": 2, "app_id": "Waydroid", "title": "Play Áruház", "active": True, "minimized": False},
        ]
        entries = app_switcher.build_window_entries(wins, cfg, android_active_pkg="com.android.vending")
        self.assertEqual(entries[0]["tile"]["id"], "play")
        self.assertEqual(app_switcher.synthetic_tile_for_entry(entries[0]), {
            "type": "android", "package": "com.android.vending", "name": "Play Áruház",
        })
        self.assertIsNone(entries[1]["tile"])
        self.assertEqual(app_switcher.synthetic_tile_for_entry(entries[1]), {
            "type": "android", "package": "com.android.settings", "name": "Beállítások",
        })
        self.assertIsNone(app_switcher.synthetic_tile_for_entry({"app_id": "chromium", "title": "Chromium"}))


if __name__ == "__main__":
    unittest.main()
