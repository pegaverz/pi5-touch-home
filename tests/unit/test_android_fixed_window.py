"""Az android.fixed_window (fix, mindig teljes méretű ablak) logika egységtesztjei – mindkét állásra."""
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

import _helpers  # noqa: F401
import android
import android_header
import display
import fullscreen_watch
import nav
import settings
import splitter
from test_templates import template


class TestAndroidFixedWindowSettings(unittest.TestCase):
    def test_default_is_off_and_merge(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "settings.json")
            cfg = settings.load(p)
            self.assertFalse(cfg["android"]["fixed_window"])
            self.assertFalse(android.is_fixed_window(settings_path=p))

            with open(p, "w", encoding="utf-8") as f:
                json.dump({"android": {"fixed_window": True}}, f)
            cfg2 = settings.load(p)
            self.assertTrue(cfg2["android"]["fixed_window"])
            self.assertTrue(android.is_fixed_window(settings_path=p))

            with open(p, "w", encoding="utf-8") as f:
                json.dump({"android": {"fixed_window": "yes"}}, f)
            cfg3 = settings.load(p)
            self.assertFalse(cfg3["android"]["fixed_window"])


class TestAndroidWindowModes(unittest.TestCase):
    def test_app_mode_and_expected_dimensions_both_states(self):
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "settings.json")
            os.makedirs(os.path.join(d, ".config/pi5-touch-home/labwc"), exist_ok=True)
            os.makedirs(os.path.join(d, ".config/pi5-touch-home/waybar"), exist_ok=True)
            with open(os.path.join(d, ".config/pi5-touch-home/display.json"), "w", encoding="utf-8") as f:
                json.dump({"mode": "1280x720", "scale_factor": 1.0}, f)
            with open(os.path.join(d, ".config/pi5-touch-home/waybar/config.jsonc"), "w", encoding="utf-8") as f:
                json.dump({"height": 56}, f)
            with open(os.path.join(d, ".config/pi5-touch-home/labwc/themerc-override"), "w", encoding="utf-8") as f:
                f.write("window.button.height: 44\nwindow.titlebar.padding.height: 0\n")

            old_st = os.environ.get("PTH_ANDROID_STATE")
            old_sp = os.environ.get("PTH_SETTINGS")
            st_p = os.path.join(d, "android-window.json")
            os.environ["PTH_ANDROID_STATE"] = st_p
            os.environ["PTH_SETTINGS"] = sp
            try:
                # 1. Kapcsoló KI: tiszteli a portrait módot
                with open(sp, "w", encoding="utf-8") as f:
                    json.dump({"android": {"fixed_window": False, "app_modes": {"com.example.app": "portrait"}}}, f)
                android.set_runtime_state("com.example.app", "portrait", home_dir=d)
                self.assertEqual(android.app_window_mode("com.example.app", settings_path=sp, home_dir=d), "portrait")
                mode, cw, ch = android.app_window_geometry("com.example.app", settings_path=sp, home_dir=d)
                self.assertEqual(mode, "portrait")
                self.assertLess(cw, 1280)
                self.assertEqual(ch, 620)
                self.assertEqual(android.expected_dimensions(home_dir=d), (cw, 620, False))

                # 2. Kapcsoló BE: mindig teljes méret, nem maximalizált (declarative MoveTo+ResizeTo)
                with open(sp, "w", encoding="utf-8") as f:
                    json.dump({"android": {"fixed_window": True, "app_modes": {"com.example.app": "portrait"}}}, f)
                self.assertEqual(android.app_window_mode("com.example.app", settings_path=sp, home_dir=d), "landscape")
                mode2, cw2, ch2 = android.app_window_geometry("com.example.app", settings_path=sp, home_dir=d)
                self.assertEqual((mode2, cw2, ch2), ("landscape", 1280, 620))
                self.assertEqual(android.expected_dimensions(home_dir=d, settings_path=sp), (1280, 620, False))
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st
                if old_sp is None:
                    os.environ.pop("PTH_SETTINGS", None)
                else:
                    os.environ["PTH_SETTINGS"] = old_sp


class TestDisplayWindowRules(unittest.TestCase):
    def test_window_rules_both_states_and_valid_rc_xml(self):
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "settings.json")
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"android": {"fixed_window": False}}, f)
            off_xml = display.android_window_rules_xml(1280, 720, 56, bar_h=44, settings_path=sp)
            self.assertIn('serverDecoration="yes"', off_xml)
            self.assertNotIn("fixedPosition", off_xml)

            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"android": {"fixed_window": True}}, f)
            on_xml_720 = display.android_window_rules_xml(1280, 720, 56, bar_h=44, settings_path=sp)
            self.assertIn('serverDecoration="no"', on_xml_720)
            self.assertIn('fixedPosition="yes"', on_xml_720)
            self.assertIn('<action name="UnMaximize" />', on_xml_720)
            self.assertIn('<action name="MoveTo" x="0" y="44" />', on_xml_720)
            self.assertIn('<action name="ResizeTo" width="1280" height="620" />', on_xml_720)

            on_xml_1080 = display.android_window_rules_xml(1920, 1080, 84, bar_h=66, settings_path=sp)
            self.assertIn('<action name="MoveTo" x="0" y="66" />', on_xml_1080)
            self.assertIn('<action name="ResizeTo" width="1920" height="930" />', on_xml_1080)

            tpl = template("labwc/rc.xml")
            full = (
                tpl.replace("<!--APP-KEYBINDS-->", "")
                   .replace("<!--ANDROID-KEYBINDS-->", "")
                   .replace("<!--ANDROID-WINDOW-RULES-->", on_xml_720)
            )
            root = ET.fromstring(full)
            rules = [r for r in root.iter("windowRule") if r.get("identifier") == "waydroid*"]
            self.assertEqual(len(rules), 1)
            self.assertEqual(rules[0].get("serverDecoration"), "no")
            self.assertEqual(rules[0].get("fixedPosition"), "yes")


class TestFullscreenAndNavInFixedMode(unittest.TestCase):
    def test_fullscreen_skips_wtype_prep_and_restore_when_fixed(self):
        class DummyCli:
            def __init__(self):
                self.calls = []

            def set_fullscreen(self, wid, on=True):
                self.calls.append((wid, on))
                return True

        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "settings.json")
            old_sp = os.environ.get("PTH_SETTINGS")
            old_test = os.environ.get("PTH_TEST")
            os.environ["PTH_SETTINGS"] = sp
            os.environ.pop("PTH_TEST", None)
            prep_calls = []
            rest_calls = []
            orig_prep = android.prepare_fullscreen_geometry
            orig_rest = android.restore_window_mode
            android.prepare_fullscreen_geometry = lambda wait_s=0.4: prep_calls.append(wait_s) or True
            android.restore_window_mode = lambda home_dir=None: rest_calls.append(True) or True
            try:
                with open(sp, "w", encoding="utf-8") as f:
                    json.dump({"android": {"fixed_window": True}}, f)
                cli = DummyCli()
                win = {"id": 7, "app_id": "waydroid.com.android.vending"}
                self.assertTrue(fullscreen_watch.enter_android_fullscreen(cli, win))
                self.assertTrue(fullscreen_watch.exit_android_fullscreen(cli, win))
                self.assertEqual(cli.calls, [(7, True), (7, False)])
                self.assertEqual(prep_calls, [])
                self.assertEqual(rest_calls, [])
                self.assertEqual(fullscreen_watch._enter_blocked_now((1280, 620)), (False, ""))
            finally:
                android.prepare_fullscreen_geometry = orig_prep
                android.restore_window_mode = orig_rest
                if old_sp is None:
                    os.environ.pop("PTH_SETTINGS", None)
                else:
                    os.environ["PTH_SETTINGS"] = old_sp
                if old_test is not None:
                    os.environ["PTH_TEST"] = old_test

    def test_nav_exit_fullscreen_skips_restore_when_fixed(self):
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "settings.json")
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"android": {"fixed_window": True}}, f)
            old_sp = os.environ.get("PTH_SETTINGS")
            old_test = os.environ.get("PTH_TEST")
            old_rd = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["PTH_SETTINGS"] = sp
            os.environ["XDG_RUNTIME_DIR"] = d
            os.environ.pop("PTH_TEST", None)
            rest_calls = []
            fs_calls = []
            orig_rest = android.restore_window_mode
            orig_set_fs = nav.pth_toplevels.set_window_fullscreen
            android.restore_window_mode = lambda home_dir=None: rest_calls.append(True) or True
            nav.pth_toplevels.set_window_fullscreen = lambda win, on=False: fs_calls.append((win.get("app_id"), on)) or True
            try:
                rc = nav.exit_fullscreen({"id": 1, "app_id": "waydroid.com.google.android.youtube"})
                self.assertEqual(rc, 0)
                self.assertEqual(fs_calls, [("waydroid.com.google.android.youtube", False)])
                self.assertEqual(rest_calls, [])
            finally:
                android.restore_window_mode = orig_rest
                nav.pth_toplevels.set_window_fullscreen = orig_set_fs
                if old_sp is None:
                    os.environ.pop("PTH_SETTINGS", None)
                else:
                    os.environ["PTH_SETTINGS"] = old_sp
                if old_test is not None:
                    os.environ["PTH_TEST"] = old_test
                if old_rd is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old_rd


class TestSplitterExcludesAndroid(unittest.TestCase):
    def test_pick_partner_respects_allow_android(self):
        wins = [
            {"id": 1, "app_id": "chromium", "title": "Böngésző", "active": True, "minimized": False},
            {"id": 2, "app_id": "waydroid.com.android.vending", "title": "Play", "active": False, "minimized": False},
            {"id": 3, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": False, "minimized": False},
        ]
        self.assertEqual(splitter.pick_partner(wins, 1, allow_android=True)["id"], 3)
        wins_no_lin = [wins[0], wins[1]]
        self.assertEqual(splitter.pick_partner(wins_no_lin, 1, allow_android=True)["id"], 2)
        self.assertIsNone(splitter.pick_partner(wins_no_lin, 1, allow_android=False))
        self.assertEqual(splitter.pick_partner(wins, 1, allow_android=False)["id"], 3)


class TestAndroidHeaderLogic(unittest.TestCase):
    def test_should_show_header(self):
        and_act = [{"id": 1, "app_id": "waydroid.com.android.vending", "title": "Play",
                    "active": True, "minimized": False, "fullscreen": False}]
        and_fs = [{"id": 1, "app_id": "waydroid", "title": "YouTube",
                   "active": True, "minimized": False, "fullscreen": True}]
        and_min = [{"id": 1, "app_id": "waydroid", "title": "Play",
                    "active": False, "minimized": True, "fullscreen": False}]
        lin_act = [{"id": 2, "app_id": "chromium", "title": "Chromium",
                    "active": True, "minimized": False, "fullscreen": False}]

        self.assertFalse(android_header.should_show_header(False, and_act))
        self.assertTrue(android_header.should_show_header(True, and_act))
        self.assertFalse(android_header.should_show_header(True, and_act, switcher_open=True))
        self.assertFalse(android_header.should_show_header(True, and_fs))
        self.assertFalse(android_header.should_show_header(True, and_min))
        self.assertFalse(android_header.should_show_header(True, lin_act))

    def test_header_info_and_css(self):
        info = android_header.header_info({"app_id": "waydroid.com.android.settings", "title": ""})
        self.assertEqual(info["package"], "com.android.settings")
        self.assertEqual(info["title"], "Android beállítások")

        info2 = android_header.header_info(
            {"app_id": "Waydroid", "title": "Waydroid"},
            active_pkg="com.android.vending",
            cfg={"tiles": [{"type": "android", "package": "com.android.vending", "name": "Play Áruház"}]},
        )
        self.assertEqual(info2["package"], "com.android.vending")
        self.assertEqual(info2["title"], "Play Áruház")

        info3 = android_header.header_info({"app_id": "Waydroid", "title": "Waydroid"})
        self.assertEqual(info3["title"], "Android")

        css = android_header.build_header_css(2 / 3, "dark", "sage")
        self.assertIn(".ds-android-hdr", css)
        self.assertIn("44px", css)


if __name__ == "__main__":
    unittest.main()
