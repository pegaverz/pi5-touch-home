#!/usr/bin/env python3
"""Az óra időjárása: a forrás kiválasztása, a kiírt értékek, az előrejelzés (ha_weather.py) és a kapcsolat (ha_client.py)."""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _fake_ha  # noqa: E402
import _helpers  # noqa: E402,F401  (elkülönített HOME)
import ha_client  # noqa: E402
import ha_store as store  # noqa: E402
import ha_text  # noqa: E402
import ha_weather as W  # noqa: E402

CET = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 25, 10, 20, tzinfo=CET)


def wait_for(fn, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return False


def state(value="snowy", **attrs):
    return {"state": value, "attributes": {"temperature": -1.4, "temperature_unit": "°C", "supported_features": 3, **attrs}}


def snap(st, meter=None, lost=None, unit="°C", source="weather.a"):
    items = {"sensor.kint": {"value": meter, "full": "Kerti hőmérő"}} if meter is not False else {}
    return {"weather": {"source": source, "name": "Falu", "state": st, "lost": lost, "rows": [], "choice": "", "forecast": {}},
            "temps": {"unit": unit, "outside": "sensor.kint" if items else None, "items": items}}


class Source(unittest.TestCase):
    def rows(self, *entities, home=(47.5, 19.0, "Tanya")):
        """entities: (azonosító, név, egyéni azonosító, elrejtve)"""
        states = {e: {"state": "sunny", "attributes": {"friendly_name": n}} for e, n, _u, _h in entities}
        regs = [{"entity_id": e, "id": f"id-{e}", "unique_id": u, "hidden_by": h} for e, _n, u, h in entities]
        return [r["id"] for r in W.sources({"sensor.x": {"state": "1"}, **states}, regs, [], home)]

    def test_home_first_then_the_order_of_home_assistant(self):
        a, b, c = ("weather.a", "Falu", "x1", None), ("weather.b", "Város", "home", None), ("weather.c", "Hegy", "x3", None)
        self.assertEqual(self.rows(a, b, c), ["weather.b", "weather.a", "weather.c"])
        self.assertEqual(self.rows(a, c), ["weather.a", "weather.c"])
        self.assertEqual(self.rows(a, ("weather.c", "Hegy", "47.4979-19.0402-daily", None)), ["weather.c", "weather.a"])
        self.assertEqual(self.rows(a, ("weather.c", "Hegy", "-12.10-77.05", None)), ["weather.a", "weather.c"])
        self.assertEqual(self.rows(a, ("weather.c", "Tanya", "x", None)), ["weather.c", "weather.a"])
        self.assertEqual(self.rows(("weather.b", "Város", "home", "user"), a), ["weather.a", "weather.b"])
        self.assertEqual(self.rows(a, c, home=(None, None, None)), ["weather.a", "weather.c"])
        self.assertEqual(self.rows(), [])

    def test_pick(self):
        rows = [{"key": "r:1", "id": "weather.a"}, {"key": "r:2", "id": "weather.b"}]
        states = {"weather.a": state("unavailable"), "weather.b": state()}
        self.assertEqual(W.pick(rows, "", states.get), "weather.b")                    # az első működő
        self.assertEqual(W.pick(rows, "r:1", states.get), "weather.a")                 # a döntés akkor is marad
        self.assertEqual(W.pick(rows, "r:törölt", states.get), "weather.b")
        self.assertEqual(W.pick(rows, "", {}.get), "weather.a")
        self.assertIsNone(W.pick(rows, W.OFF, states.get))
        self.assertIsNone(W.pick([], "", states.get))

    def test_forecast_kinds(self):
        want = {0: {}, 1: {"daily": "daily"}, 2: {"hourly": "hourly"}, 3: {"hourly": "hourly", "daily": "daily"},
                4: {"daily": "twice_daily"}, 5: {"daily": "daily"}, None: {}, "x": {}}
        for bits, kinds in want.items():
            self.assertEqual(W.kinds(state(supported_features=bits)), kinds, bits)


class View(unittest.TestCase):
    def test_every_state_has_a_text_and_a_sky(self):
        self.assertEqual(len(W.CONDITIONS), 15)
        for name, (text, *sky) in W.CONDITIONS.items():
            v = W.view(snap(state(name)), 0)
            self.assertEqual((v["text"], v["sky"], v["temp"], v["temp_from"]), (text, tuple(sky), -1.4, "Falu"))
            self.assertTrue(text and len(sky) == 5 and all(0 <= x <= 1 for x in sky))

    def test_unknown_state_shows_only_the_temperature(self):
        v = W.view(snap(state("frogs")), 0)
        self.assertEqual((v["text"], v["sky"], v["temp"]), ("", W.CLEAR, -1.4))

    def test_outside_thermometer_wins_while_it_has_a_value(self):
        v = W.view(snap(state(), meter=3.6), 0)
        self.assertEqual((v["temp"], v["temp_from"]), (3.6, "Kerti hőmérő"))
        self.assertEqual(W.view(snap(state(), meter=None), 0)["temp_from"], "Falu")
        self.assertEqual(W.view(snap(state(), meter=False), 0)["temp_from"], "Falu")

    def test_home_window_shows_what_the_clock_does(self):
        """Az Otthon ablak kinti hőfoka: a megadott hőmérőé, különben az óráé; ha ott nincs, akkor itt sincs."""
        self.assertEqual(ha_text.outside(snap(state(), meter=3.6), 0), "3,6°")
        for s in (snap(state(temperature=0.6), meter=False), snap(state(temperature=0.4), meter=None),
                  snap(state(temperature=-1.4), meter=False)):
            self.assertEqual(ha_text.outside(s, 0), W.degrees(W.view(s, 0)["temp"]))
        self.assertIsNone(ha_text.outside(snap(None, meter=False, source=None), 0))
        self.assertIsNone(ha_text.outside(snap(state(), meter=False, lost=100), 101 + W.LOST_S))
        self.assertIsNone(ha_text.outside(ha_client.EMPTY, 0))

    def test_unavailable_source(self):
        for value in ("unavailable", "unknown"):
            self.assertIsNone(W.view(snap(state(value), meter=None), 0))
            v = W.view(snap(state(value), meter=3.6), 0)
            self.assertEqual((v["state"], v["text"], v["sky"], v["temp"]), (None, "", W.CLEAR, 3.6))

    def test_lost_connection_is_tolerated_for_two_hours(self):
        self.assertIsNotNone(W.view(snap(state(), meter=3.6, lost=100), 100 + W.LOST_S))
        self.assertIsNone(W.view(snap(state(), meter=3.6, lost=100), 101 + W.LOST_S))

    def test_nothing_without_a_source(self):
        self.assertIsNone(W.view(snap(None, meter=3.6, source=None), 0))
        self.assertIsNone(W.view(ha_client.EMPTY, 0))

    def test_units_follow_the_house(self):
        v = W.view(snap(state(temperature=50, temperature_unit="°F")), 0)
        self.assertAlmostEqual(v["temp"], 10)
        self.assertEqual(W.view(snap(state(temperature=50, temperature_unit="°F"), unit="°F"), 0)["temp"], 50)

    def test_degrees(self):
        self.assertEqual([W.degrees(v) for v in (-1.4, -0.4, 0.5, -0.5, 21.49, -20, None)], ["−1°", "0°", "1°", "0°", "21°", "−20°", ""])


class Forecast(unittest.TestCase):
    def test_hours_start_now_and_last_twelve(self):
        items = _fake_ha.forecast("hourly", NOW)
        out = W.hours(items, NOW, -1.0, "°C", "°C")
        self.assertEqual(([h for h, _v in out][:3], len(out), out[0]), (["most", *(str((NOW + timedelta(hours=i)).astimezone().hour)
                                                                                   for i in (1, 2))], 12, ("most", -1.0)))
        self.assertEqual(W.hours(items[:2], NOW, -1.0, "°C", "°C"), [])                # két pontból nincs görbe
        self.assertEqual(W.hours([], NOW, -1.0, "°C", "°C"), [])
        self.assertEqual(W.hours([{"datetime": "rossz", "temperature": 1}, {"temperature": 2}], NOW, None, "°C", "°C"), [])
        warm = W.hours([{**i, "temperature": 50} for i in items], NOW, None, "°F", "°C")
        self.assertTrue(all(abs(v - 10) < 0.01 for _h, v in warm))

    def test_twice_daily_becomes_daily(self):
        twice, daily = (W.days(_fake_ha.forecast(k, NOW), "°C", "°C") for k in ("twice_daily", "daily"))
        self.assertEqual(twice, daily)
        night = W.days([{"datetime": "2026-12-25T18:00:00+01:00", "is_daytime": False, "temperature": -7, "condition": "sunny"}], "°C", "°C")
        self.assertEqual(night[date(2026, 12, 25)], {"high": None, "low": -7, "state": "sunny", "rain": None})

    def test_midnight_belongs_to_its_own_day(self):
        for when in ("2026-12-26T00:00:00+00:00", "2026-12-26T00:00:00+13:00", "2026-12-26T00:00:00-08:00"):
            self.assertEqual(list(W.days([{"datetime": when, "temperature": 1}], "°C", "°C")), [date(2026, 12, 26)])

    def test_rain_chance(self):
        hourly = _fake_ha.forecast("hourly", NOW)
        self.assertEqual(W.rain_chance(hourly, {}, NOW), 70)
        plain = _fake_ha.forecast("hourly", NOW, extra=False)
        self.assertEqual(W.rain_chance(plain, {NOW.date(): {"rain": 40}}, NOW), 40)
        self.assertIsNone(W.rain_chance(plain, {}, NOW))

    def test_moon_words(self):
        turn = 6.283185307
        self.assertEqual([W.moon_word(turn * f) for f in (0.01, 0.25, 0.5, 0.75, 0.99)],
                         ["újhold", "növekvő hold", "telihold", "fogyó hold", "újhold"])


class Live(unittest.TestCase):
    """A valódi ügyfél az ál-Home Assistanttal."""

    def start(self, *sources, prefs=None, house=None):
        house = house or _fake_ha.temps_house(3)
        for kw in sources:
            _fake_ha.add_weather(house, **kw)
        self.srv = _fake_ha.FakeHA(house)
        self.srv.__enter__()
        self.addCleanup(self.srv.__exit__)
        d = tempfile.mkdtemp()
        self.prefs = os.path.join(d, "devices.json")
        if prefs is not None:
            with open(self.prefs, "w", encoding="utf-8") as f:
                json.dump(prefs, f)
        self.ha = ha_client.HomeAssistant(token_file=os.path.join(d, "t.json"), prefs_file=self.prefs, log=lambda _t: None)
        self.ha.set_token(self.srv.token)
        self.ha.start(self.srv.address)
        self.addCleanup(self.ha.stop, 5)
        self.assertTrue(wait_for(lambda: self.ha.snapshot["status"] == "connected"))
        return self.weather()

    def weather(self):
        return self.ha.snapshot["weather"]

    def view(self):
        return W.view(self.ha.snapshot, time.monotonic())

    def asked(self):
        return sorted(m["forecast_type"] for m in self.srv.forecasts.values())

    def test_no_weather_in_the_house(self):
        self.assertEqual((self.start()["source"], self.view()), (None, None))
        self.ha.watch_forecast(True)
        time.sleep(0.1)
        self.assertEqual(self.srv.forecasts, {})

    def test_state_arrives_and_changes(self):
        w = self.start({"state": "rainy"})
        self.assertEqual((w["source"], w["name"], self.view()["text"]), ("weather.otthon", "Otthoni idő", "Eső"))
        self.assertNotIn("weather.otthon", self.ha.snapshot["tiles"])
        self.srv.state("weather.otthon", "snowy", temperature=-3)
        self.assertTrue(wait_for(lambda: self.view()["text"] == "Havazás" and self.view()["temp"] == -3))
        self.srv.state("weather.otthon", "unavailable")
        self.assertTrue(wait_for(lambda: self.view() is None))

    def test_the_first_working_source_and_the_choice(self):
        two = {"oid": "masik", "name": "Tóparti idő", "uid": "x", "state": "sunny"}
        w = self.start(two, {"state": "unavailable"}, prefs={"starred": ["e:light.nincs"], "outside": "e:sensor.kint_t"})
        self.assertEqual([r["name"] for r in w["rows"]], ["Otthoni idő", "Tóparti idő"])
        self.assertEqual(w["source"], "weather.masik")
        self.srv.state("weather.otthon", "fog")
        self.assertTrue(wait_for(lambda: self.weather()["source"] == "weather.otthon"))
        self.ha.set_weather(w["rows"][1]["key"])
        self.assertTrue(wait_for(lambda: self.weather()["source"] == "weather.masik"))
        self.ha.set_weather(W.OFF)
        self.assertTrue(wait_for(lambda: self.view() is None))
        self.ha.stop(5)
        saved = store.Prefs(self.prefs)
        self.assertEqual((saved.weather, saved.starred, saved.outside), (W.OFF, ["e:light.nincs"], "e:sensor.kint_t"))

    def test_new_and_removed_source(self):
        self.start({"state": "rainy"})
        self.srv.remove("weather.otthon")
        self.assertTrue(wait_for(lambda: self.weather()["source"] is None and not self.weather()["rows"]))
        self.srv.edit(lambda h: _fake_ha.add_weather(h, oid="uj", name="Új idő", state="fog"), "entity_registry_updated")
        self.srv.state("weather.uj", "fog")
        self.assertTrue(wait_for(lambda: self.weather()["name"] == "Új idő"))

    def test_forecast_only_while_asked(self):
        self.start({})
        time.sleep(0.1)
        self.assertEqual((self.srv.forecasts, self.weather()["forecast"]), ({}, {}))
        self.ha.watch_forecast(True)
        self.assertTrue(wait_for(lambda: all(self.weather()["forecast"].get(k) for k in ("hourly", "daily"))))
        self.assertEqual(self.asked(), ["daily", "hourly"])
        self.srv.state("weather.otthon", "rainy")                 # változó idő: nem kérdez újra
        self.assertTrue(wait_for(lambda: self.view()["text"] == "Eső"))
        self.assertEqual(len([m for m in self.srv.asked if m["type"] == "weather/subscribe_forecast"]), 2)
        self.ha.watch_forecast(False)
        self.assertTrue(wait_for(lambda: not self.srv.forecasts))

    def test_twice_daily_only_source(self):
        self.start({"features": 4})
        self.ha.watch_forecast(True)
        self.assertTrue(wait_for(lambda: self.weather()["forecast"].get("daily")))
        self.assertEqual((self.asked(), list(self.weather()["forecast"])), (["twice_daily"], ["daily"]))

    def test_forecast_follows_the_source(self):
        w = self.start({}, {"oid": "masik", "name": "Tóparti idő", "uid": "x", "features": 1})
        self.ha.watch_forecast(True)
        self.assertTrue(wait_for(lambda: len(self.srv.forecasts) == 2))
        self.ha.set_weather(w["rows"][1]["key"])
        self.assertTrue(wait_for(lambda: [m["entity_id"] for m in self.srv.forecasts.values()] == ["weather.masik"]))

    def test_empty_answer_is_not_awaited(self):
        house = _fake_ha.temps_house(3)
        _fake_ha.add_weather(house)
        self.start(house=house)
        self.srv.muted.add("weather.otthon")
        self.ha.watch_forecast(True)
        self.assertTrue(wait_for(lambda: self.weather()["forecast"] == {"hourly": [], "daily": []}))

    def test_reconnect_keeps_the_weather_and_asks_again(self):
        with mock.patch.object(ha_client, "BACKOFF_S", (0.05,)):
            self.start({"state": "rainy"})
            self.ha.watch_forecast(True)
            self.assertTrue(wait_for(lambda: self.weather()["forecast"].get("daily")))
            self.srv.down()
            self.srv.forecasts.clear()
            self.assertTrue(wait_for(lambda: self.weather()["lost"] is not None))
            self.assertEqual((self.view()["text"], bool(self.weather()["forecast"]["daily"])), ("Eső", True))
            self.srv.up()
            self.assertTrue(wait_for(lambda: self.ha.snapshot["status"] == "connected" and self.weather()["lost"] is None, 15))
            self.assertTrue(wait_for(lambda: self.asked() == ["daily", "hourly"]))

    def test_any_entity_can_be_followed(self):
        house = _fake_ha.temps_house(3)
        house.entity("input_number.szint", "4", name="Szint", attrs={"unit_of_measurement": "cm"})
        self.start(house=house)
        self.assertEqual(self.ha.snapshot["entities"], {})
        self.ha.follow({"input_number.szint", "sensor.m0_t", "sensor.nincs"})
        self.assertTrue(wait_for(lambda: (self.ha.snapshot["entities"].get("input_number.szint") or {}).get("state") == "4"))
        self.assertIsNotNone(self.ha.snapshot["entities"]["sensor.m0_t"])
        self.assertIsNone(self.ha.snapshot["entities"]["sensor.nincs"])
        self.srv.state("input_number.szint", "5")
        self.assertTrue(wait_for(lambda: self.ha.snapshot["entities"]["input_number.szint"]["state"] == "5"))
        self.ha.follow(())
        self.assertTrue(wait_for(lambda: self.ha.snapshot["entities"] == {}))


if __name__ == "__main__":
    unittest.main()
