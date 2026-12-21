"""locate.py: koordináta-értelmezés, kézi hely, IP / Home Assistant válaszok, időzóna-feliratok.
A hálózati hívásokat egy hamis fetch helyettesíti (internet nélkül fut)."""
import unittest
import urllib.error

import _helpers  # noqa: F401  (a src/ a keresési útra kerül)
import locate


class TestCoords(unittest.TestCase):
    def test_comma_and_dot(self):
        self.assertAlmostEqual(locate.parse_coord("47,4979", -90, 90), 47.4979)
        self.assertAlmostEqual(locate.parse_coord(" 19.0402 ", -180, 180), 19.0402)

    def test_out_of_range_and_garbage(self):
        self.assertIsNone(locate.parse_coord("91", -90, 90))
        self.assertIsNone(locate.parse_coord("nan", -90, 90))
        self.assertIsNone(locate.parse_coord("abc", -90, 90))
        self.assertIsNone(locate.parse_coord("", -90, 90))

    def test_parse_location(self):
        loc, err = locate.parse_location("  Szeged ", "46,253", "20,1414")
        self.assertIsNone(err)
        self.assertEqual(loc, {"name": "Szeged", "lat": 46.253, "lon": 20.1414})
        loc, err = locate.parse_location("", "1", "2", default_name="Saját hely")
        self.assertEqual(loc["name"], "Saját hely")

    def test_parse_location_errors(self):
        loc, err = locate.parse_location("X", "a", "2")
        self.assertIsNone(loc)
        self.assertIn("számot", err)
        loc, err = locate.parse_location("X", "95", "2")
        self.assertIsNone(loc)
        self.assertIn("−90 és 90", err)


class TestAnswers(unittest.TestCase):
    def test_ipwho(self):
        d = {"city": "Debrecen", "latitude": 47.53, "longitude": 21.62,
             "timezone": {"id": "Europe/Budapest"}}
        self.assertEqual(locate.from_ip_answer(d), ("Debrecen", 47.53, 21.62, "Europe/Budapest"))

    def test_ip_api(self):
        d = {"status": "success", "city": "", "lat": "47.5", "lon": "19.0", "timezone": "UTC"}
        self.assertEqual(locate.from_ip_answer(d), ("Helyi város", 47.5, 19.0, "UTC"))

    def test_bad_answers(self):
        self.assertIsNone(locate.from_ip_answer({"city": "X"}))
        self.assertIsNone(locate.from_ip_answer({"lat": "x", "lon": 1}))
        self.assertIsNone(locate.from_ip_answer([]))
        self.assertIsNone(locate.from_ha_answer({"message": "401: Unauthorized"}))

    def test_ha(self):
        d = {"location_name": "Otthon", "latitude": 46.07, "longitude": 18.23,
             "time_zone": "Europe/Budapest"}
        self.assertEqual(locate.from_ha_answer(d), ("Otthon", 46.07, 18.23, "Europe/Budapest"))


class TestFetch(unittest.TestCase):
    def test_by_ip_falls_back_to_second_service(self):
        calls = []

        def fetch(url, timeout):
            calls.append(url)
            if url == locate.IP_SERVICES[0]:
                raise urllib.error.URLError("nincs net")
            return {"city": "Pécs", "lat": 46.07, "lon": 18.23, "timezone": "Europe/Budapest"}
        self.assertEqual(locate.by_ip(fetch=fetch)[0], "Pécs")
        self.assertEqual(calls, list(locate.IP_SERVICES))

    def test_by_ip_none(self):
        def fetch(_url, _timeout):
            raise OSError("le")
        self.assertIsNone(locate.by_ip(fetch=fetch))

    def test_by_ha_url(self):
        seen = []

        def fetch(url, _timeout):
            seen.append(url)
            return {"latitude": 1, "longitude": 2}
        self.assertEqual(locate.by_home_assistant("http://ha.local:8123/", fetch=fetch),
                         ("Otthon", 1.0, 2.0, None))
        self.assertEqual(seen, ["http://ha.local:8123/api/config"])
        locate.by_home_assistant("", fetch=fetch)
        self.assertEqual(seen[-1], locate.DEFAULT_HA + "/api/config")

    def test_localize_city_hu_and_ascii_ip_fallback(self):
        self.assertTrue(locate.IP_SERVICES[0].startswith("https://"))
        self.assertTrue(any("lang=hu" in u for u in locate.IP_SERVICES))
        seen = []

        def fetch(url, _timeout):
            seen.append(url)
            if "geocoding-api.open-meteo.com" in url:
                self.assertIn("language=hu", url)
                return {
                    "results": [
                        {"name": "Győr", "latitude": 47.6875, "longitude": 17.6504},
                    ]
                }
            return {"status": "success", "city": "Gyor", "lat": 47.68, "lon": 17.65, "timezone": "Europe/Budapest"}

        res = locate.by_ip(fetch=fetch)
        self.assertEqual(res[0], "Győr")
        self.assertTrue(any("geocoding-api.open-meteo.com" in u for u in seen))

    def test_localize_city_hu_rejects_far_mismatch(self):
        def fetch(_url, _timeout):
            return {"results": [{"name": "Győr", "latitude": 10.0, "longitude": 10.0}]}
        self.assertEqual(locate.localize_city_hu("Gyor", lat=47.68, lon=17.65, fetch=fetch), "Gyor")


class TestLabels(unittest.TestCase):
    def test_known_and_unknown(self):
        self.assertEqual(locate.tz_label("Europe/Budapest")[0], "Budapest")
        self.assertEqual(locate.tz_label("America/New_York"), ("New York", "America/New_York"))

    def test_lists_consistent(self):
        for tz in locate.COMMON_TIMEZONES:
            self.assertIn(tz, locate.TZ_LABELS)
            self.assertIn(tz, locate.TZ_CITIES)


class TestSearch(unittest.TestCase):
    def test_offline_accent_insensitive(self):
        hits = locate.search_cities_offline("gyor")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "Győr")
        self.assertEqual(hits[0]["timezone"], "Europe/Budapest")
        self.assertIn("Győr-Moson-Sopron", locate.format_place_subtitle(hits[0]))
        self.assertEqual(locate.search_cities_offline("   "), [])

    def test_online_search_and_offline_fallback(self):
        seen = []

        def fake_fetch(url, _timeout):
            seen.append(url)
            return {
                "results": [
                    {
                        "name": "Siófok",
                        "admin1": "Somogy",
                        "country": "Magyarország",
                        "latitude": 46.9092,
                        "longitude": 18.058,
                        "timezone": "Europe/Budapest",
                    }
                ]
            }

        hits, offline = locate.search_cities("Siófok", fetch=fake_fetch)
        self.assertFalse(offline)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["name"], "Siófok")
        self.assertIn("language=hu", seen[0])

        def fail_fetch(_url, _timeout):
            raise OSError("nincs net")

        hits2, offline2 = locate.search_cities("szeged", fetch=fail_fetch)
        self.assertTrue(offline2)
        self.assertEqual(hits2[0]["name"], "Szeged")

        # Túl rövid lekérdezés nem küld hálózati hívást
        self.assertEqual(locate.search_cities("a", fetch=fail_fetch), ([], False))


if __name__ == "__main__":
    unittest.main()
