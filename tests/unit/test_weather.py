"""weather.py: Open-Meteo feldolgozás, WMO leírások, lemezes gyorsítótár és offline eset."""
import datetime
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import _helpers  # noqa: F401
import weather


def _sample_raw():
    return {
        "current": {
            "time": "2026-05-14T10:00",
            "temperature_2m": 17.6,
            "weather_code": 2,
            "is_day": 1,
            "wind_speed_10m": 12.4,
        },
        "hourly": {
            "time": [
                "2026-05-14T10:00",
                "2026-05-14T13:00",
                "2026-05-14T16:00",
                "2026-05-14T19:00",
                "2026-05-14T22:00",
            ],
            "temperature_2m": [18, 21, 22, 17, 13],
            "weather_code": [2, 1, 0, 61, 3],
            "is_day": [1, 1, 1, 1, 0],
        },
        "daily": {
            "time": ["2026-05-14", "2026-05-15", "2026-05-16", "2026-05-17"],
            "weather_code": [2, 1, 61, 95],
            "temperature_2m_max": [22.2, 24.4, 18.8, 19.1],
            "temperature_2m_min": [10.4, 12.1, 9.9, 10.0],
            "sunrise": ["2026-05-14T05:14"],
            "sunset": ["2026-05-14T20:11"],
        },
    }


class TestWeatherParser(unittest.TestCase):
    def test_wmo_day_and_night(self):
        self.assertEqual(weather.wmo_info(0, is_day=True), ("Derült", "weather_sun"))
        self.assertEqual(weather.wmo_info(0, is_day=False), ("Derült", "weather_moon"))
        self.assertEqual(weather.wmo_info(95), ("Zivatar", "weather_storm"))
        self.assertEqual(weather.wmo_info(999)[1], "weather_cloud")

    def test_parse_open_meteo_fields(self):
        now = datetime.datetime(2026, 5, 14, 10, 0)
        parsed = weather.parse_open_meteo(_sample_raw(), now=now)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["current"]["temp"], 18)
        self.assertEqual(parsed["current"]["label"], "Változóan felhős")
        self.assertEqual(parsed["current"]["icon"], "weather_partly")
        self.assertEqual(parsed["current"]["wind"], 12)
        self.assertEqual(parsed["today_hi"], 22)
        self.assertEqual(parsed["today_lo"], 10)
        self.assertEqual(parsed["sunrise"], "05:14")
        self.assertEqual(parsed["sunset"], "20:11")
        self.assertEqual([h["time"] for h in parsed["hourly"]],
                         ["13:00", "16:00", "19:00", "22:00"])
        self.assertEqual(len(parsed["daily"]), 3)
        self.assertEqual(parsed["daily"][0]["name"], "Holnap")
        self.assertEqual(parsed["daily"][1]["name"], "Szombat")
        self.assertEqual(parsed["daily"][2]["name"], "Vasárnap")

    def test_parse_invalid_returns_none(self):
        for bad in (None, {}, {"current": {}}, {"current": {"temperature_2m": None}}):
            self.assertIsNone(weather.parse_open_meteo(bad))

    def test_demo_weather_modes(self):
        dec = datetime.datetime(2026, 12, 7, 11, 15)
        d = weather.demo_weather("1", now=dec, sunrise="07:17", sunset="15:53")
        self.assertIsNotNone(d)
        self.assertEqual(len(d["daily"]), 3)
        self.assertLess(d["current"]["temp"], 10)
        self.assertEqual((d["sunrise"], d["sunset"]), ("07:17", "15:53"))
        self.assertIsNone(weather.demo_weather("offline"))


class TestWeatherCache(unittest.TestCase):
    def test_cache_roundtrip_and_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "weather.json")
            now = datetime.datetime(2026, 5, 14, 10, 0)
            weather.save_cache(47.4979, 19.0402, _sample_raw(),
                               fetched_at=time.time() - 3600, cache_path=p)
            # Lejárt TTL esetén max_age=1800 → None
            self.assertIsNone(weather.load_cached(47.5, 19.04, max_age=1800, cache_path=p, now=now))
            # Offline vészhelyzetben (max_age=None) visszaadja a korábbi mentett adatot
            res = weather.load_cached(47.5, 19.04, max_age=None, cache_path=p, now=now)
            self.assertIsNotNone(res)
            self.assertEqual(res["current"]["temp"], 18)
            # Más helyhez nem keveri a régit
            self.assertIsNone(weather.load_cached(46.25, 20.14, max_age=None, cache_path=p, now=now))

    def test_fetch_network_error_is_silent_none(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("no net")):
            self.assertIsNone(weather.fetch_open_meteo(47.5, 19.04, timeout=0.1))


if __name__ == "__main__":
    unittest.main()
