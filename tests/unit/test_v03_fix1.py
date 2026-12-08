"""v0.3 javítókör (v03-fix1) tiszta egységtesztjei (GTK / Wayland nélkül)."""
import json
import os
import tempfile
import unittest

import _helpers  # noqa: F401
import app_switcher
import chromium_pwa
import display
import fullscreen_edge
import running_apps
import settings


class TestAndroidKeybindsAndFullscreenEdge(unittest.TestCase):
    def test_android_keybinds_include_fullscreen_prep(self):
        xml = display.android_keybinds_xml(1280, 720, 56, bar_h=44)
        self.assertIn('key="W-A-0"', xml)
        self.assertIn('<action name="UnMaximize" />', xml)
        self.assertIn('<action name="MoveTo" x="0" y="0" />', xml)
        self.assertIn('<action name="ResizeTo" width="1280" height="720" />', xml)

    def test_has_fullscreen_window(self):
        self.assertFalse(fullscreen_edge.has_fullscreen_window([]))
        self.assertFalse(fullscreen_edge.has_fullscreen_window([
            {"app_id": "io.pi5touchhome.Launcher", "title": "Kezdőképernyő", "fullscreen": True, "minimized": False},
            {"app_id": "waydroid.com.android.vending", "title": "Play", "fullscreen": True, "minimized": True},
            {"app_id": "chromium", "title": "Web", "fullscreen": False, "minimized": False},
        ]))
        self.assertTrue(fullscreen_edge.has_fullscreen_window([
            {"app_id": "waydroid.com.android.vending", "title": "Play", "fullscreen": True, "minimized": False},
        ]))


class TestChromiumPwaAndSwitcher(unittest.TestCase):
    def test_ensure_chromium_prefs_creates_fresh_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "Default", "Preferences")
            out_p = chromium_pwa.ensure_chromium_prefs(p)
            self.assertEqual(out_p, p)
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            self.assertFalse(data["browser"]["custom_chrome_frame"])
            self.assertEqual(data["browser"]["session_restore_infobar_times_shown"], 99)
            self.assertEqual(data["session"]["restore_on_startup"], 5)
            self.assertEqual(data["profile"]["exit_type"], "Normal")
            self.assertIn("hu-HU", data["intl"]["accept_languages"])

    def test_extract_and_read_pwa_start_url_from_leveldb(self):
        with tempfile.TemporaryDirectory() as d:
            ldb = os.path.join(d, "Default", "Sync Data", "LevelDB")
            os.makedirs(ldb, exist_ok=True)
            app_id = "cinhimbnkkaeohfgghhklpknlkffjgod"
            url = b"https://music.youtube.com/?source=pwa"
            rec = (
                b"web_apps-dt-" + app_id.encode("ascii")
                + b"\x97\x18\n\xac\x07\n"
                + bytes([len(url)]) + url
                + b"\x12\rYouTube Music"
            )
            with open(os.path.join(ldb, "000003.log"), "wb") as f:
                f.write(b"\x00\xff" + rec + b"\x00")
            urls = chromium_pwa.read_pwa_start_urls(os.path.join(d, "Default"))
            self.assertEqual(urls, {app_id: "https://music.youtube.com/?source=pwa"})

    def test_rewrite_pwa_desktop_and_alias(self):
        app_id = "cinhimbnkkaeohfgghhklpknlkffjgod"
        lines = [
            "[Desktop Entry]",
            "Version=1.0",
            "Type=Application",
            "Name=YouTube Music",
            f"Exec=/snap/bin/chromium --profile-directory=Default --app-id={app_id}",
            "Icon=chrome-old",
            f"StartupWMClass=crx_{app_id}",
        ]
        out, url_aid = chromium_pwa.rewrite_pwa_desktop_lines(
            lines,
            {app_id: "https://music.youtube.com/?source=pwa"},
            icon_path="/tmp/ytm-512.png",
        )
        self.assertEqual(url_aid, "chrome-music.youtube.com__-Default")
        joined = "\n".join(out)
        self.assertIn("--app=https://music.youtube.com/?source=pwa", joined)
        self.assertNotIn("--app-id=", joined)
        self.assertIn("Icon=/tmp/ytm-512.png", joined)
        self.assertIn("StartupWMClass=chrome-music.youtube.com__-Default", joined)

        alias = chromium_pwa.build_alias_desktop_lines(out, url_aid)
        self.assertIn("NoDisplay=true", alias)
        self.assertIn("X-Pi5TouchHome-Alias=true", alias)
        self.assertIn("Icon=/tmp/ytm-512.png", alias)

    def test_youtube_tile_does_not_steal_youtube_music_pwa(self):
        cfg = settings.defaults()
        win = {
            "id": 42,
            "app_id": "chrome-music.youtube.com__-Default",
            "title": "YouTube Music",
            "active": True,
            "minimized": False,
        }
        self.assertIsNone(app_switcher.find_matching_tile(win, cfg))
        self.assertFalse(
            running_apps.is_tile_running(
                {"id": "youtube", "type": "webapp", "url": "https://www.youtube.com", "match": "*youtube*"},
                cfg,
                [("chrome-music.youtube.com__-Default", "YouTube Music")],
            )
        )


if __name__ == "__main__":
    unittest.main()
