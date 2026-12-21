"""launcher.py tiszta függvényei GTK nélkül (a forrásból kiemelve):
sun_events (napkelte / napnyugta, sarki esetek, gyorsítótár) és a labwc gyorsbillentyű-XML
(keybinds_xml_for: ablakminta-szűrés és XML-escape)."""
import datetime
import io
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr

import _helpers
import design
import settings

UTC = datetime.timezone.utc


def load_sun(lat, lon):
    design._SUN_EVENTS_CACHE.clear()
    ns = _helpers.load_defs(
        "launcher.py",
        ["_latlon", "sun_elevation", "sun_events"],
        extra={"pth_design": design, "SETTINGS": {"location": {"lat": lat, "lon": lon}}},
    )
    ns["_sun_events_calc"] = design._sun_events_calc
    ns["_SUN_EVENTS_CACHE"] = design._SUN_EVENTS_CACHE
    return ns


def minutes(dt):
    dt = dt.astimezone(UTC)
    return dt.hour * 60 + dt.minute


class TestSunEvents(unittest.TestCase):
    def assertNear(self, dt, hh_mm_utc, tol=6):
        want = int(hh_mm_utc[:2]) * 60 + int(hh_mm_utc[3:])
        self.assertLessEqual(abs(minutes(dt) - want), tol, f"{dt.astimezone(UTC):%H:%M}Z ≠ {hh_mm_utc}Z")

    def test_budapest(self):
        ns = load_sun(47.4979, 19.0402)
        rise, sset = ns["sun_events"](datetime.date(2026, 6, 21))
        self.assertNear(rise, "02:46")      # 04:46 nyári idő
        self.assertNear(sset, "18:45")      # 20:45
        rise, sset = ns["sun_events"](datetime.date(2026, 12, 21))
        self.assertNear(rise, "06:29")      # 07:29 téli idő
        self.assertNear(sset, "14:55")      # 15:55
        self.assertIsNotNone(rise.tzinfo)
        self.assertLess(rise, sset)

    def test_southern_hemisphere(self):
        ns = load_sun(-33.8688, 151.2093)   # Sydney, decemberben nyár
        rise, sset = ns["sun_events"](datetime.date(2026, 12, 21))
        self.assertNear(rise, "18:41")      # 05:41 helyi (UTC+11), előző UTC-nap
        self.assertNear(sset, "09:05")      # 20:05 helyi

    def test_polar_day_and_night(self):
        for lat in (89.9, -89.9, 78.2):
            ns = load_sun(lat, 15.6)
            for day in (datetime.date(2026, 6, 21), datetime.date(2026, 12, 21)):
                with self.subTest(lat=lat, day=day):
                    self.assertEqual(ns["sun_events"](day), (None, None))

    def test_exact_pole_no_zero_division(self):
        ns = load_sun(90.0, 0.0)
        for day in (datetime.date(2026, 3, 20), datetime.date(2026, 6, 21)):
            self.assertEqual(ns["_sun_events_calc"](day, 90.0, 0.0), (None, None))
            self.assertEqual(ns["_sun_events_calc"](day, -90.0, 0.0), (None, None))

    def test_cache_per_day_and_place(self):
        ns = load_sun(47.5, 19.0)
        calls = []
        real = design._sun_events_calc
        orig_calc = design._sun_events_calc
        design._sun_events_calc = lambda *a: calls.append(a) or real(*a)
        try:
            d = datetime.date(2026, 5, 1)
            a = ns["sun_events"](d)
            b = ns["sun_events"](d)
            self.assertIs(a, b)
            self.assertEqual(len(calls), 1, "ugyanarra a napra egyszer számol")
            ns["sun_events"](d + datetime.timedelta(days=1))
            self.assertEqual(len(calls), 2)
            for i in range(30):                   # a gyorsítótár nem nő korlátlanul
                ns["sun_events"](d + datetime.timedelta(days=2 + i))
            self.assertLessEqual(len(design._SUN_EVENTS_CACHE), 17)
        finally:
            design._sun_events_calc = orig_calc


class TestKeybinds(unittest.TestCase):
    def setUp(self):
        self.ns = _helpers.load_defs("launcher.py", ["_KEYBIND_MATCH_RE", "keybinds_xml_for"],
                                     extra={"pth_settings": settings})

    def xml(self, apps):
        with redirect_stderr(io.StringIO()) as err:
            out = self.ns["keybinds_xml_for"](apps)
        root = ET.fromstring(f"<keyboard>{out}</keyboard>")   # érvényes XML
        return out, root, err.getvalue()

    @staticmethod
    def app(name, match):
        return (name, "", "", None, match)

    def test_valid_match(self):
        out, root, _ = self.xml([self.app("YouTube", "*youtube*"), self.app("Android", None)])
        kbs = root.findall("keybind")
        self.assertEqual([k.get("key") for k in kbs], ["W-1", "W-2"])
        self.assertEqual(kbs[0].find("action/query").get("identifier"), "*youtube*")
        self.assertIsNone(kbs[1].find("action/query"))
        self.assertIn("launcher.py --open 1", kbs[1].find("action").get("command"))

    def test_injection_rejected(self):
        evil = ['x" /><action name="Execute" command="rm -rf /"/><query identifier="y',
                "a'b", "a<b", "a&b", "a b", "a\nb", "é*", "x" * 129]
        out, root, err = self.xml([self.app(f"T{i}", m) for i, m in enumerate(evil)])
        self.assertNotIn("rm -rf", out)
        for k in root.findall("keybind"):
            self.assertIsNone(k.find("action/query"), "érvénytelen minta: csak indít")
            self.assertTrue(k.find("action").get("command").startswith("python3 /opt/pi5-touch-home/launcher.py --open "))
        self.assertIn("érvénytelen", err)

    def test_quoteattr_still_applied(self):
        # a minta-szűrő mögött is escape-elve kerül az attribútumba
        out, root, _ = self.xml([self.app("Waydroid", "waydroid*"), self.app("C", "chromium.*-Default")])
        self.assertIn('identifier="waydroid*"', out)
        self.assertEqual(root.findall("keybind")[1].find("action/query").get("identifier"), "chromium.*-Default")

    def test_max_twelve(self):
        _out, root, _ = self.xml([self.app(f"A{i}", f"app{i}*") for i in range(15)])
        keys = [k.get("key") for k in root.findall("keybind")]
        self.assertEqual(len(keys), settings.MAX_TILES)
        self.assertEqual(keys[-3:], ["W-0", "W-minus", "W-equal"])


class TestHomeDockGeometry(unittest.TestCase):
    def setUp(self):
        self.ns = _helpers.load_defs(
            "launcher.py",
            ["evaluate_home_dock_geometry"],
        )
        self.eval = self.ns["evaluate_home_dock_geometry"]

    def test_valid_home_above_waybar(self):
        r = self.eval("home", 1280, 664, 720, True, 56, dock_bottom=654)
        self.assertFalse(r["overlap"])
        self.assertEqual(r["expected_h"], 664)
        self.assertEqual(r["reason"], "ok")

    def test_launcher_expanded_into_waybar_is_overlap(self):
        r = self.eval("home", 1280, 720, 720, True, 56, dock_bottom=710)
        self.assertTrue(r["overlap"])
        self.assertEqual(r["reason"], "height_mismatch")

    def test_waybar_missing_on_home_is_overlap(self):
        r = self.eval("home", 1280, 720, 720, False, 0, wb_cfg_h=56)
        self.assertTrue(r["overlap"])
        self.assertEqual(r["reason"], "waybar_not_running")

    def test_dock_widget_overflowing_bottom_is_overlap(self):
        r = self.eval("home", 1280, 664, 720, True, 56, dock_bottom=680)
        self.assertTrue(r["overlap"])
        self.assertEqual(r["reason"], "dock_below_expected")

    def test_other_page_and_custom_size_ignored(self):
        r1 = self.eval("settings", 1280, 720, 720, True, 56)
        r2 = self.eval("home", 1280, 720, 720, True, 56, custom_size=True)
        self.assertFalse(r1["overlap"])
        self.assertFalse(r2["overlap"])


class TestHomeRepairLimit(unittest.TestCase):
    def setUp(self):
        self.ns = _helpers.load_defs(
            "launcher.py",
            ["evaluate_home_repair_limit"],
        )
        self.limit = self.ns["evaluate_home_repair_limit"]

    def test_enforces_2s_cooldown_and_5_per_minute_with_single_limit_log(self):
        ts = []
        cnt = 0
        logged = False

        # 1. javítás t=100.0 -> engedélyezve
        r = self.limit(ts, 100.0, count=cnt, limit_logged=logged)
        self.assertTrue(r["allow"])
        self.assertEqual(r["count"], 1)
        self.assertFalse(r["log_limit"])
        ts, cnt, logged = r["timestamps"], r["count"], r["limit_logged"]

        # 2 mp-en belül (t=101.5) -> elutasítva cooldown miatt, nincs limit esemény
        r = self.limit(ts, 101.5, count=cnt, limit_logged=logged)
        self.assertFalse(r["allow"])
        self.assertEqual(r["reason"], "cooldown")
        self.assertFalse(r["log_limit"])
        ts, cnt, logged = r["timestamps"], r["count"], r["limit_logged"]

        # További 4 javítás 2 mp-es közökkel (t=102, 104, 106, 108) -> összesen 5/perc
        for t in (102.0, 104.0, 106.0, 108.0):
            r = self.limit(ts, t, count=cnt, limit_logged=logged)
            self.assertTrue(r["allow"])
            self.assertFalse(r["log_limit"])
            ts, cnt, logged = r["timestamps"], r["count"], r["limit_logged"]
        self.assertEqual(cnt, 5)

        # 6. próbálkozás percen belül (t=110.0) -> túllépés, egyszer naplózza a dock_repair_limit-et
        r = self.limit(ts, 110.0, count=cnt, limit_logged=logged)
        self.assertFalse(r["allow"])
        self.assertEqual(r["reason"], "rate_limit")
        self.assertTrue(r["log_limit"])
        self.assertEqual(r["count"], 5)
        ts, cnt, logged = r["timestamps"], r["count"], r["limit_logged"]

        # További próbálkozások a percen belül (t=115, t=125) -> nem javít és nem spammeli a limit eseményt
        for t in (115.0, 125.0):
            r = self.limit(ts, t, count=cnt, limit_logged=logged)
            self.assertFalse(r["allow"])
            self.assertFalse(r["log_limit"])
            ts, cnt, logged = r["timestamps"], r["count"], r["limit_logged"]

        # 60 mp eltelte után (t=160.1) az első kikerül az ablakból -> újra engedélyezett (count=6)
        r = self.limit(ts, 160.1, count=cnt, limit_logged=logged)
        self.assertTrue(r["allow"])
        self.assertEqual(r["count"], 6)
        self.assertFalse(r["log_limit"])


if __name__ == "__main__":
    unittest.main()
