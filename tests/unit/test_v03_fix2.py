"""v0.3 javító kör 2 (v03-fix2) tiszta egységtesztjei (GTK / Wayland nélkül)."""
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

import _helpers  # noqa: F401
import android
import chromium_pwa
import display
import fullscreen_watch
import splitter
import toplevels
import waydroid_input


class TestChromiumPwaExecQuoting(unittest.TestCase):
    def test_quote_exec_arg_quotes_question_mark_and_percent(self):
        self.assertEqual(
            chromium_pwa.quote_exec_arg("--app=https://music.youtube.com/?source=pwa"),
            '"--app=https://music.youtube.com/?source=pwa"',
        )
        self.assertEqual(
            chromium_pwa.quote_exec_arg("--app=https://example.com/a%20b?x=1&y=2"),
            '"--app=https://example.com/a%%20b?x=1&y=2"',
        )
        self.assertEqual(
            chromium_pwa.quote_exec_arg("--app=https://www.youtube.com"),
            "--app=https://www.youtube.com",
        )

    def test_rewrite_pwa_desktop_quotes_url_with_query(self):
        app_id = "cinhimbnkkaeohfgghhklpknlkffjgod"
        lines = [
            "[Desktop Entry]",
            "Type=Application",
            "Name=YouTube Music",
            f"Exec=/snap/bin/chromium --profile-directory=Default --app-id={app_id}",
            "Icon=chrome-old",
        ]
        out, url_aid = chromium_pwa.rewrite_pwa_desktop_lines(
            lines,
            {app_id: "https://music.youtube.com/?source=pwa"},
            icon_path="/home/u/.local/share/icons/hicolor/512x512/apps/chrome-cinhimbnk-Default.png",
        )
        self.assertEqual(url_aid, "chrome-music.youtube.com__-Default")
        exec_line = next(ln for ln in out if ln.startswith("Exec="))
        self.assertEqual(
            exec_line,
            'Exec=/snap/bin/chromium --profile-directory=Default "--app=https://music.youtube.com/?source=pwa"',
        )


class TestWaydroidSizeAndRecovery(unittest.TestCase):
    def test_parse_display_size_and_fs_event(self):
        dump = (
            "  Display: mDisplayId=0 (organized)\n"
            "    init=1280x620 165dpi cur=1280x620 app=1280x620\n"
            "    mTopIsFullscreen=true\n"
        )
        self.assertEqual(waydroid_input.parse_display_size(dump), (1280, 620))
        self.assertIsNone(waydroid_input.parse_display_size("nincs cur"))
        line = waydroid_input.fs_line(False, (626, 618))
        self.assertEqual(line, b"fs=0 sz=626x618\n")
        self.assertEqual(fullscreen_watch.parse_event(line), (False, (626, 618)))
        self.assertIs(fullscreen_watch.parse_line(line), False)
        self.assertEqual(fullscreen_watch.parse_event(b"frozen\n"), ("frozen", None))

    def test_decide_geometry_recovery_bounds_and_cases(self):
        exp_land = (1280, 620, True)
        # Egyező normál állapot → nincs művelet, számláló nullázódik
        act, att, gave_up = fullscreen_watch.decide_geometry_recovery(
            False, True, (1280, 620), (1280, 620), exp_land, attempts=2, last_recover_t=0.0, now=10.0,
        )
        self.assertIsNone(act)
        self.assertEqual(att, 0)
        self.assertFalse(gave_up)

        # Android 1280x260-at ad vagy toplevel 626 marad → helyreállítás, max 3 próbálkozás
        act, att, gave_up = fullscreen_watch.decide_geometry_recovery(
            False, True, (626, 618), (1280, 620), exp_land, attempts=0, last_recover_t=0.0, now=10.0,
        )
        self.assertEqual(act, "restore")
        self.assertEqual(att, 1)
        self.assertFalse(gave_up)

        # Cooldown alatt nem próbálkozik újra
        act, att, gave_up = fullscreen_watch.decide_geometry_recovery(
            False, True, (626, 618), (1280, 620), exp_land, attempts=1, last_recover_t=10.0, now=10.5,
        )
        self.assertIsNone(act)
        self.assertEqual(att, 1)

        # 3. sikertelen próba után feladja (végtelen ciklus ellen)
        act, att, gave_up = fullscreen_watch.decide_geometry_recovery(
            False, True, (626, 618), (1280, 620), exp_land, attempts=3, last_recover_t=10.0, now=20.0,
        )
        self.assertEqual(act, "give_up")
        self.assertEqual(att, 3)
        self.assertTrue(gave_up)

        # Osztó aktív közben nem avatkozik közbe
        act, att, _ = fullscreen_watch.decide_geometry_recovery(
            False, False, (626, 618), (626, 618), exp_land, splitter_active=True, attempts=1, now=20.0,
        )
        self.assertIsNone(act)
        self.assertEqual(att, 0)

        # Fullscreen közben eltérő méret → re_fullscreen
        act, att, _ = fullscreen_watch.decide_geometry_recovery(
            True, False, (626, 618), (1280, 720), (1280, 720, False), attempts=0, last_recover_t=0.0, now=10.0,
        )
        self.assertEqual(act, "re_fullscreen")
        self.assertEqual(att, 1)


class TestLabwcKeybindsAndToplevelSizes(unittest.TestCase):
    def test_android_and_split_nudge_keybinds_valid_xml_unique(self):
        akb = display.android_keybinds_xml(1280, 720, 56, bar_h=44)
        skb = display.split_keybinds_xml(2 / 3, 1280, 720, 56, 44)
        root = ET.fromstring("<k>" + akb + "\n" + skb + "</k>")
        keys = [el.get("key") for el in root.iter("keybind")]
        self.assertEqual(len(keys), len(set(keys)))
        for k in ("W-A-0", "W-A-f", "W-A-l", "W-A-d", "W-A-r", "W-A-p", "W-A-q", "W-C-A-a", "W-C-A-f"):
            self.assertIn(k, keys)

    def test_expected_dimensions_and_split_state(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_d = os.path.join(d, ".config/pi5-touch-home")
            os.makedirs(os.path.join(cfg_d, "waybar"), exist_ok=True)
            with open(os.path.join(cfg_d, "settings.json"), "w", encoding="utf-8") as f:
                json.dump({"android": {"fixed_window": False}}, f)
            with open(os.path.join(cfg_d, "waybar/config.jsonc"), "w", encoding="utf-8") as f:
                json.dump({"height": 56}, f)
            android.set_runtime_state("com.google.android.youtube", "landscape", home_dir=d)
            w, h, mx = android.expected_dimensions(home_dir=d)
            self.assertEqual((w, h, mx), (1280, 620, True))
            android.set_runtime_state("com.google.android.youtube", "split_left", width=626, height=618, home_dir=d)
            self.assertEqual(android.expected_dimensions(home_dir=d), (626, 618, False))

    def test_demo_toplevel_sizes(self):
        old = os.environ.get("PTH_TEST_TOPLEVEL_SIZES")
        os.environ["PTH_TEST_TOPLEVEL_SIZES"] = json.dumps({
            "waydroid.com.google.android.youtube": [1280, 620],
            "io.pi5touchhome.Launcher": [1280, 720],
        })
        try:
            self.assertEqual(toplevels.query_toplevel_size(app_id_prefix="waydroid"), (1280, 620))
            self.assertEqual(len(toplevels.query_toplevel_sizes()), 1)
        finally:
            if old is None:
                os.environ.pop("PTH_TEST_TOPLEVEL_SIZES", None)
            else:
                os.environ["PTH_TEST_TOPLEVEL_SIZES"] = old

    def test_splitter_nudge_keys_count(self):
        nxml = splitter.nudge_keybinds_xml(1280, 720, 56, 44, 1, 16)
        root = ET.fromstring("<k>" + nxml + "</k>")
        self.assertEqual(len(list(root.iter("keybind"))), 6)


if __name__ == "__main__":
    unittest.main()
