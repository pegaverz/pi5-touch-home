"""Egységtesztek a window_thumbs modulhoz (kulcsok, blank-PNG szűrő, törlés/tisztítás, MRU)."""
import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
