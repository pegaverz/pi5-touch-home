"""wallpaper.py: beépített hátterek, ~/Könyvtár/Képek és gyorsítótárazott üvegréteg."""
import importlib.util
import os
import tempfile
import unittest

try:
    import cairo
except ImportError:
    cairo = None

import _helpers  # noqa: F401, E402
import wallpaper  # noqa: E402

HAS_PIL = importlib.util.find_spec("PIL") is not None
needs_graphics = unittest.skipUnless(
    cairo is not None or HAS_PIL,
    "U-01 / CI: nincs pycairo vagy Pillow – javítás az 5. körben",
)


class TestWallpaperSpecs(unittest.TestCase):
    def test_builtins_resolve(self):
        for b in wallpaper.BUILTINS:
            key, kind, payload = wallpaper.resolve_spec(b["key"])
            self.assertEqual(key, b["key"])
            self.assertEqual(kind, "builtin")
            self.assertEqual(payload["id"], b["id"])

    def test_unknown_and_traversal_fall_back_to_default(self):
        with tempfile.TemporaryDirectory() as pics:
            for bad in (None, "", "builtin:nincs", "picture:../../etc/passwd", "picture:hianyzik.jpg"):
                with self.subTest(bad=bad):
                    key, kind, _p = wallpaper.resolve_spec(bad, pic_root=pics)
                    self.assertEqual(key, wallpaper.DEFAULT_WALLPAPER)
                    self.assertEqual(kind, "builtin")

    @needs_graphics
    def test_list_user_pictures_and_resolve(self):
        with tempfile.TemporaryDirectory() as pics:
            with open(os.path.join(pics, ".rejtett.jpg"), "wb") as f:
                f.write(b"x")
            with open(os.path.join(pics, "nem_kep.txt"), "w", encoding="utf-8") as f:
                f.write("hi")
            p1 = os.path.join(pics, "konyha_foto.png")
            if cairo is not None:
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 32, 18)
                surf.write_to_png(p1)
            else:
                from PIL import Image
                Image.new("RGB", (32, 18), (40, 80, 90)).save(p1, format="PNG")
            found = wallpaper.list_user_pictures(pic_root=pics)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["key"], "picture:konyha_foto.png")
            key, kind, path = wallpaper.resolve_spec("picture:konyha_foto.png", pic_root=pics)
            self.assertEqual((key, kind, path), ("picture:konyha_foto.png", "picture", os.path.realpath(p1)))


@needs_graphics
class TestWallpaperCache(unittest.TestCase):
    def test_ensure_cache_hits_and_produces_cairo_surfaces(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            s1, b1, ready0 = wallpaper.cache_paths(
                "builtin:konyha_hajnali", 320, 180, theme="dark", cache_root=cache_dir)
            self.assertFalse(ready0)
            sharp_p, blur_p = wallpaper.ensure_cache(
                "builtin:konyha_hajnali", 320, 180, theme="dark", cache_root=cache_dir)
            self.assertEqual((sharp_p, blur_p), (s1, b1))
            self.assertTrue(os.path.isfile(sharp_p))
            self.assertTrue(os.path.isfile(blur_p))
            mtime_before = os.stat(sharp_p).st_mtime_ns
            # Második hívás cache-ből jön, nem rajzolja újra az éles réteget
            sharp_l, blur_l = wallpaper.ensure_cache(
                "builtin:konyha_hajnali", 320, 180, theme="light", cache_root=cache_dir)
            self.assertEqual(os.stat(sharp_l).st_mtime_ns, mtime_before)
            self.assertNotEqual(blur_l, blur_p)

            if cairo is not None:
                s_surf, b_surf = wallpaper.load_cairo_surfaces(
                    "builtin:konyha_hajnali", 320, 180, theme="light", cache_root=cache_dir)
                self.assertEqual((s_surf.get_width(), s_surf.get_height()), (320, 180))
                self.assertEqual((b_surf.get_width(), b_surf.get_height()), (320, 180))

    def test_thumbnail_path_creates_png(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            tp = wallpaper.thumbnail_path(
                "builtin:terrakotta", width=160, height=90, cache_root=cache_dir)
            self.assertTrue(os.path.isfile(tp))
            if cairo is not None:
                surf = cairo.ImageSurface.create_from_png(tp)
                self.assertEqual((surf.get_width(), surf.get_height()), (160, 90))


if __name__ == "__main__":
    unittest.main()
