"""settings.py: sérült JSON, földrajzi szélesség, csempék, URL-szűrés (Pi nélkül)."""
import glob
import io
import json
import math
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr

import _helpers  # noqa: F401  (sys.path: src/)
import settings


class SettingsTmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pth-unit-settings-")
        self.path = os.path.join(self.dir, "settings.json")
        self.fw = os.path.join(self.dir, "config.txt")     # nem létezik: táp = ismeretlen
        # a modul globális sorszámai ne keveredjenek a tesztek között
        settings._SAVE_SEQ["written"].pop(self.path, None)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def load(self):
        with redirect_stderr(io.StringIO()):
            return settings.load(self.path, fw_path=self.fw)


class TestBrokenJson(SettingsTmp):
    def test_missing_file_defaults_no_error(self):
        cfg = self.load()
        self.assertIsNone(settings.LOAD_ERROR)
        self.assertEqual(cfg["tiles"], settings.defaults(self.fw)["tiles"])

    def test_broken_json_defaults_and_error(self):
        self.write('{"setup_done": true, "tiles": [')
        cfg = self.load()
        self.assertIsNotNone(settings.LOAD_ERROR)
        self.assertIn("settings.json", settings.LOAD_ERROR)
        self.assertEqual(cfg["setup_done"], settings.defaults(self.fw)["setup_done"])
        # a load() nem nyúl a sérült fájlhoz
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"setup_done": true, "tiles": [')

    def test_non_object_root_is_error(self):
        for text in ("[]", '"x"', "42", "null"):
            with self.subTest(text=text):
                self.write(text)
                self.load()
                self.assertIsNotNone(settings.LOAD_ERROR)

    def test_save_keeps_broken_file_aside(self):
        self.write("{nem json")
        cfg = self.load()
        settings.save(cfg, self.path)
        broken = glob.glob(self.path + ".broken-*")
        self.assertEqual(len(broken), 1, "a sérült fájl félretéve")
        with open(broken[0], encoding="utf-8") as f:
            self.assertEqual(f.read(), "{nem json")
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["tiles"], cfg["tiles"])
        self.assertEqual([p for p in os.listdir(self.dir) if p.endswith(".tmp")], [], "nincs maradék tmp")

    def test_second_broken_file_gets_new_name(self):
        for _ in range(2):
            self.write("{x")
            settings._SAVE_SEQ["written"].pop(self.path, None)
            settings.save(self.load(), self.path)
        self.assertEqual(len(glob.glob(self.path + ".broken-*")), 2)

    def test_older_snapshot_never_overwrites_newer(self):
        old = settings.snapshot({"v": 1})
        new = settings.snapshot({"v": 2})
        self.assertTrue(settings.write_snapshot(new, self.path))
        self.assertFalse(settings.write_snapshot(old, self.path))
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"v": 2})


class TestLatitude(SettingsTmp):
    def test_coord(self):
        c = settings.coord
        self.assertEqual(c(47.5, 89.9), 47.5)
        self.assertEqual(c(90, 89.9), 89.9)
        self.assertEqual(c(-95.0, 89.9), -89.9)
        self.assertEqual(c(500, 180.0), 180.0)
        for bad in (True, False, None, "47.5", float("nan"), float("inf"), -math.inf, [1], {}):
            with self.subTest(bad=bad):
                self.assertIsNone(c(bad, 89.9))

    def test_location_merge(self):
        d = settings.defaults(self.fw)["location"]
        cases = [
            ({"lat": 90, "lon": 19}, 89.9, 19.0),
            ({"lat": -90.0, "lon": -200}, -89.9, -180.0),
            ({"lat": True, "lon": False}, d["lat"], d["lon"]),
            ({"lat": "47", "lon": None}, d["lat"], d["lon"]),
        ]
        for loc, lat, lon in cases:
            with self.subTest(loc=loc):
                self.write(json.dumps({"location": loc}))
                cfg = self.load()
                self.assertEqual(cfg["location"]["lat"], lat)
                self.assertEqual(cfg["location"]["lon"], lon)

    def test_nan_in_json(self):
        # A Python json elfogadja a NaN / Infinity literált: ezek se kerülhetnek be
        self.write('{"location": {"lat": NaN, "lon": Infinity}}')
        cfg = self.load()
        d = settings.defaults(self.fw)["location"]
        self.assertEqual((cfg["location"]["lat"], cfg["location"]["lon"]), (d["lat"], d["lon"]))

    def test_timezone_pattern(self):
        for tz, ok in (("Europe/Budapest", True), ("Etc/GMT+1", True), ("-x", False),
                       ("Europe/../etc", False), ("1abc", False), ("a" * 70, False)):
            with self.subTest(tz=tz):
                self.write(json.dumps({"timezone": tz}))
                got = self.load()["timezone"]
                self.assertEqual(got == tz, ok)


class TestTiles(SettingsTmp):
    def test_at_least_one_enabled(self):
        self.write(json.dumps({"tiles": [{"name": "A", "enabled": False}, {"name": "B", "enabled": False}]}))
        tiles = self.load()["tiles"]
        self.assertTrue(tiles[0]["enabled"])
        self.assertFalse(tiles[1]["enabled"])

    def test_invalid_tiles_dropped(self):
        self.write(json.dumps({"tiles": ["x", 3, {"name": ""}, {"subtitle": "nincs név"}, {"name": "Jó"}]}))
        self.assertEqual([t["name"] for t in self.load()["tiles"]], ["Jó"])

    def test_no_valid_tile_keeps_defaults(self):
        self.write(json.dumps({"tiles": [{"name": ""}, "x"]}))
        self.assertEqual(self.load()["tiles"], settings.defaults(self.fw)["tiles"])

    def test_package_names(self):
        for pkg, ok in (("com.xiaomi.smarthome", True), ("a.b", True), ("-com.x", False),
                        ("com", False), ("com..x", False), ("com.x;id", False), ("1com.x", False),
                        ("a." + "b" * 260, False), (None, False)):
            with self.subTest(pkg=pkg):
                self.assertEqual(settings.valid_package(pkg), ok)

    def test_safe_url(self):
        good = ["https://www.youtube.com", "http://homeassistant.local:8123/lovelace?x=1%20y"]
        bad = ["javascript:alert(1)", "file:///etc/passwd", "ftp://x", "https://", "https:///x",
               "https://a b", "https://a\nb", "https://a\"b", "https://a'b", "https://a`b",
               "https://a\\b", "https://a<b", "https://a>b", "https://a\x7fb", "https://a b", "https://a b",
               " https://x", "https://x/" + "a" * 2100, 42, None]
        for u in good:
            self.assertTrue(settings.safe_url(u), u)
        for u in bad:
            with self.subTest(u=repr(u)):
                self.assertFalse(settings.safe_url(u))

    def test_webapp_entries_filter(self):
        cfg = settings.defaults(self.fw)
        cfg["tiles"] = [
            {"name": "Jó\r\nNév\t", "type": "webapp", "url": "https://example.org/a%b", "enabled": True},
            {"name": "Rossz", "type": "webapp", "url": "https://x.org/\"; rm -rf /", "enabled": True},
            {"name": "JS", "type": "webapp", "url": "javascript:alert(1)", "enabled": True},
            {"name": "Ikon", "type": "webapp", "url": "https://y.org", "icon_url": "file:///etc/shadow",
             "enabled": True},
            {"name": "Ki", "type": "webapp", "url": "https://z.org", "enabled": False},
            {"name": "<svg>", "type": "webapp", "url": "https://w.org", "enabled": True},
        ]
        with redirect_stderr(io.StringIO()) as err:
            rows = settings.webapp_entries(cfg)
        names = [r[1] for r in rows]
        self.assertEqual(names, ["Jó  Név", "Ikon", "<svg>"])
        self.assertNotIn("\n", "".join(names))
        self.assertEqual(rows[1][3], "", "érvénytelen ikon-cím → általános ikon")
        self.assertEqual(rows[2][4], "W", "nem betű kezdőkarakter → W")
        self.assertIn("Rossz", err.getvalue())

    def test_keybind_keys(self):
        self.assertEqual(settings.tile_keybind_key(0), "1")
        self.assertEqual(settings.tile_keybind_key(11), "equal")
        self.assertIsNone(settings.tile_keybind_key(12))
        self.assertIsNone(settings.tile_keybind_key(-1))


if __name__ == "__main__":
    unittest.main()
