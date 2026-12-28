"""Egységtesztek a window_thumbs modulhoz (kulcsok, blank-PNG szűrő, törlés/tisztítás, MRU)."""
import os
import tempfile
import unittest

import _helpers  # noqa: F401  # saját HOME a tesztnek

import window_thumbs


class TestWindowThumbs(unittest.TestCase):
    def test_thumb_key_normalization(self):
        self.assertEqual(window_thumbs.thumb_key("waydroid.com.google.android.youtube"), "android:com.google.android.youtube")
        self.assertEqual(window_thumbs.thumb_key("Waydroid", "com.android.vending"), "android:com.android.vending")
        self.assertEqual(window_thumbs.thumb_key("chromium-browser"), "win:chromium-browser")
        self.assertEqual(window_thumbs.thumb_key(""), "")

    def test_is_blank_png_distinguishes_black_and_real_content(self):
        try:
            from PIL import Image
        except Exception:
            self.skipTest("Pillow nincs telepítve")
        with tempfile.TemporaryDirectory() as d:
            black_p = os.path.join(d, "black.png")
            Image.new("RGB", (320, 180), (0, 0, 0)).save(black_p)
            self.assertTrue(window_thumbs.is_blank_png(black_p))

            solid_p = os.path.join(d, "solid.png")
            Image.new("RGB", (320, 180), (240, 240, 240)).save(solid_p)
            self.assertTrue(window_thumbs.is_blank_png(solid_p))

            real_p = os.path.join(d, "real.png")
            im = Image.new("RGB", (320, 180), (240, 244, 242))
            for y in range(20, 160):
                for x in range(20, 300):
                    im.putpixel((x, y), ((x * 3) % 255, (y * 5) % 255, 120))
            im.save(real_p)
            self.assertFalse(window_thumbs.is_blank_png(real_p))

    def test_delete_prune_and_clear_all(self):
        with tempfile.TemporaryDirectory() as d:
            old = os.environ.get("PTH_THUMBS_DIR")
            os.environ["PTH_THUMBS_DIR"] = d
            try:
                k1 = window_thumbs.thumb_key("waydroid.com.google.android.youtube")
                k2 = window_thumbs.thumb_key("waydroid.com.android.vending")
                k3 = window_thumbs.thumb_key("chromium")
                for k in (k1, k2, k3):
                    with open(window_thumbs.thumb_path(k), "wb") as f:
                        f.write(b"x" * 100)
                self.assertIsNotNone(window_thumbs.get_thumb_path(k1))
                window_thumbs.delete_thumb(k2)
                self.assertIsNone(window_thumbs.get_thumb_path(k2))
                removed = window_thumbs.prune_thumbs([k1])
                self.assertEqual(removed, 1)
                self.assertIsNotNone(window_thumbs.get_thumb_path(k1))
                self.assertIsNone(window_thumbs.get_thumb_path(k3))
                self.assertEqual(window_thumbs.clear_all(), 1)
                self.assertIsNone(window_thumbs.get_thumb_path(k1))
            finally:
                if old is None:
                    os.environ.pop("PTH_THUMBS_DIR", None)
                else:
                    os.environ["PTH_THUMBS_DIR"] = old

    def test_sort_entries_mru_active_first_then_most_recent_left(self):
        entries = [
            {"app_id": "chromium", "title": "Chromium", "active": False, "minimized": True},
            {"app_id": "waydroid.com.android.vending", "android_pkg": "com.android.vending",
             "title": "Play", "active": False, "minimized": True},
            {"app_id": "waydroid.com.google.android.youtube", "android_pkg": "com.google.android.youtube",
             "title": "YouTube", "active": True, "minimized": False},
            {"app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": False, "minimized": True},
        ]
        mru = {
            "android:com.google.android.youtube": 50.0,
            "win:org.gnome.nautilus": 40.0,
            "android:com.android.vending": 30.0,
            "win:chromium": 10.0,
        }
        ordered = window_thumbs.sort_entries_mru(entries, mru_map=mru)
        self.assertEqual(
            [e["title"] for e in ordered],
            ["YouTube", "Fájlok", "Play", "Chromium"],
        )

    def test_is_loading_screen_filters_splash_and_preserves_previous(self):
        try:
            from PIL import Image, ImageDraw
        except Exception:
            self.skipTest("Pillow nincs telepítve")
        with tempfile.TemporaryDirectory() as d:
            splash_p = os.path.join(d, "splash.png")
            im = Image.new("RGB", (320, 180), (255, 255, 255))
            dr = ImageDraw.Draw(im)
            dr.rectangle((146, 76, 174, 104), fill=(230, 0, 20))
            im.save(splash_p)
            self.assertTrue(window_thumbs.is_loading_screen(splash_p, key="android:com.google.android.youtube", has_previous=False))
            self.assertTrue(window_thumbs.is_loading_screen(splash_p, key="win:org.gnome.nautilus", has_previous=True))
            # Sötét terminál (nem Android/Web) elsőre menthető
            term_p = os.path.join(d, "term.png")
            im_t = Image.new("RGB", (320, 180), (24, 24, 24))
            dr_t = ImageDraw.Draw(im_t)
            dr_t.rectangle((8, 6, 140, 18), fill=(180, 220, 190))
            im_t.save(term_p)
            self.assertFalse(window_thumbs.is_loading_screen(term_p, key="win:org.gnome.console", has_previous=False))


    def test_prune_skips_fresh_tmp_and_cleans_stale_tmp(self):
        import time

        with tempfile.TemporaryDirectory() as d:
            old = os.environ.get("PTH_THUMBS_DIR")
            os.environ["PTH_THUMBS_DIR"] = d
            try:
                now = time.time()
                fresh_tmp = os.path.join(d, ".th.fresh.png")
                stale_tmp = os.path.join(d, ".th.stale.png")
                other_dot = os.path.join(d, ".hidden.png")
                for p in (fresh_tmp, stale_tmp, other_dot):
                    with open(p, "wb") as f:
                        f.write(b"tmp")
                os.utime(fresh_tmp, (now - 30, now - 30))
                os.utime(stale_tmp, (now - 605, now - 605))
                os.utime(other_dot, (now - 900, now - 900))
                removed = window_thumbs.prune_thumbs([], now=now)
                self.assertEqual(removed, 1)
                self.assertTrue(os.path.exists(fresh_tmp))
                self.assertFalse(os.path.exists(stale_tmp))
                self.assertTrue(os.path.exists(other_dot))
            finally:
                if old is None:
                    os.environ.pop("PTH_THUMBS_DIR", None)
                else:
                    os.environ["PTH_THUMBS_DIR"] = old

    def test_app_switcher_restart_android_closes_exact_pkg_and_uses_launcher(self):
        import app_switcher
        import threading
        import time
        from unittest import mock

        closed = []
        launched = []
        idle_fns = []
        nav_activated = []
        done = threading.Event()

        class FakeGLib:
            @staticmethod
            def idle_add(fn, *args):
                idle_fns.append((fn, args))
                done.set()

        class FakeApp:
            def __init__(self):
                self.nav = mock.MagicMock()
                self.nav.activate_from_switcher.side_effect = lambda e: nav_activated.append(e)

            def launch_android_app(self, pkg, title="", source=""):
                launched.append((pkg, title, source))

        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.app = FakeApp()
        sw.close = mock.MagicMock()
        entry = {"app_id": "waydroid.com.android.chrome", "android_pkg": "com.android.chrome", "title": "Chrome"}
        with mock.patch.object(app_switcher, "GLib", FakeGLib), \
             mock.patch.object(app_switcher.pth_android, "close_app", side_effect=lambda p, keep_hidden=True: (closed.append((p, keep_hidden)), True)[1]), \
             mock.patch.object(time, "sleep", return_value=None):
            sw._restart(entry)
            self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(closed, [("com.android.chrome", True)])
        self.assertEqual(nav_activated, [entry])
        sw.close.assert_called_once_with(notify_nav=False, immediate=True)
        for fn, args in idle_fns:
            fn(*args)
        self.assertEqual(launched, [("com.android.chrome", "Chrome", "switcher")])

        # Fallback (nincs launch_android_app): close-app "$2", soha nem close-active
        spawned = []
        sw2 = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw2.app = object()
        sw2.close = mock.MagicMock()
        with mock.patch.object(app_switcher.pth_settings, "spawn_detached", side_effect=lambda cmd: spawned.append(cmd)):
            sw2._restart(entry)
        self.assertEqual(len(spawned), 1)
        cmd_str = " ".join(spawned[0])
        self.assertIn('close-app "$2"', cmd_str)
        self.assertNotIn("close-active", cmd_str)


if __name__ == "__main__":
    unittest.main()
