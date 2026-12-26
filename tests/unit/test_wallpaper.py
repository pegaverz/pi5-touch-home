"""wallpaper.py: beépített hátterek, ~/Könyvtár/Képek és a gyorsítótáruk."""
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
            for bad in (None, "", "builtin:nincs", wallpaper.OLD_DEFAULT, "picture:../../etc/passwd", "picture:hianyzik.jpg"):
                with self.subTest(bad=bad):
                    key, kind, _p = wallpaper.resolve_spec(bad, pic_root=pics)
                    self.assertEqual(key, wallpaper.DEFAULT_WALLPAPER)
                    self.assertEqual(kind, "sky")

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
    def test_ensure_cache_makes_the_pictures_once(self):
        with tempfile.TemporaryDirectory() as cache:
            old = os.path.join(cache, "blur_regi_dark.png")
            with open(old, "wb"):
                pass
            spec = wallpaper.BUILTINS[0]["key"]
            sharp, soft, ready = wallpaper.cache_paths(spec, 320, 180, cache_root=cache)
            self.assertFalse(ready)
            self.assertEqual(wallpaper.ensure_cache(spec, 320, 180, cache_root=cache), (sharp, soft))
            self.assertTrue(os.path.isfile(sharp) and os.path.isfile(soft))
            self.assertFalse(os.path.exists(old), "a régi elmosott képek helye felszabadul")
            before = os.stat(sharp).st_mtime_ns
            wallpaper.ensure_cache(spec, 320, 180, cache_root=cache)
            self.assertEqual(os.stat(sharp).st_mtime_ns, before)

    @unittest.skipUnless(HAS_PIL, "Pillow kell hozzá")
    def test_names_are_readable_on_a_white_photo(self):
        from PIL import Image
        import design
        with tempfile.TemporaryDirectory() as pics, tempfile.TemporaryDirectory() as cache:
            Image.new("RGB", (640, 360), (255, 255, 255)).save(os.path.join(pics, "feher.png"))
            sharp, _soft = wallpaper.ensure_cache("picture:feher.png", 1280, 664, cache_root=cache, pic_root=pics)
            with Image.open(sharp) as im:
                for up in range(4, 53, 4):                              # a nevek sávja az appsor alján
                    color = "#{:02x}{:02x}{:02x}".format(*im.getpixel((1200, 663 - up)))
                    self.assertGreaterEqual(design.contrast("#ffffff", color), 4.5, up)

    def test_sky_is_offered_but_the_photo_frame_keeps_its_own(self):
        self.assertEqual(wallpaper.DEFAULT_WALLPAPER, wallpaper.SKY["key"])
        self.assertNotIn(wallpaper.SKY["key"], wallpaper.BUILTIN_MAP)
        self.assertEqual([b["title"] for b in wallpaper.BUILTINS], ["Reggeli pára", "Erdei csend", "Esti öböl", "Naplemente"])

    @unittest.skipIf(cairo is None, "pycairo kell hozzá")
    def test_sky_thumbnail(self):
        with tempfile.TemporaryDirectory() as cache:
            tp = wallpaper.thumbnail_path(wallpaper.SKY["key"], 160, 90, cache_root=cache)
            self.assertEqual(cairo.ImageSurface.create_from_png(tp).get_width(), 160)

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
