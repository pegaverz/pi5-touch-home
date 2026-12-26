#!/usr/bin/env python3
"""A hőmérséklet-oldal számításai, a hőmérők kiválasztása és az elmúlt nap lekérése (ha_temps.py, ha_client.py)."""
import os
import sys
import tempfile
import time
import unittest
from collections import defaultdict
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _fake_ha  # noqa: E402
import _helpers  # noqa: E402,F401  (elkülönített HOME)
import ha_client  # noqa: E402
import ha_model as model  # noqa: E402
import ha_store as store  # noqa: E402
import ha_temps as T  # noqa: E402
import ha_text  # noqa: E402


def wait_for(fn, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return False


def found(h, **decisions):
    prefs = store.Prefs(os.path.join(tempfile.gettempdir(), "nincs-ilyen.json"))
    for k, v in decisions.items():
        setattr(prefs, k, v)
    classes = {e: s["attributes"].get("device_class") for e, s in h.states.items()}
    lay = model.build(h.areas, h.devices, h.entities, h.states, prefs, classes)
    return T.find(lay, h.states, h.entities, classes), prefs, lay


def page(h, **decisions):
    thermos, prefs, _lay = found(h, **decisions)
    return [t.id for t in thermos if T.on_page(t, prefs)]


def key(h, eid):
    return "r:" + next(r["id"] for r in h.entities if r["entity_id"] == eid)


class Choice(unittest.TestCase):
    def house(self, given=None):
        h = _fake_ha.House()
        h.area("a", "Szalon", given)
        h.area("b", "Műhely")
        d = h.device("Kombi", "a")
        h.sensor("sensor.a1", 21, "temperature", "°C", d, "Hőmérséklet")
        h.sensor("sensor.a1h", 40, "humidity", "%", d, "Pára")
        h.sensor("sensor.a2", 22, "temperature", "°C", h.device("Ablaknál", "a"), "Hőmérséklet")
        h.sensor("sensor.b1", 15, "temperature", "°C", h.device("Polc", "b"), "Hőmérséklet")
        return h

    def test_one_per_room(self):
        self.assertEqual(page(self.house()), ["sensor.a1", "sensor.b1"])
        self.assertEqual(page(self.house("sensor.a2")), ["sensor.a2", "sensor.b1"])

    def test_owner_decides(self):
        h = self.house()
        self.assertEqual(page(h, thermo_on={key(h, "sensor.a2")}, thermo_off={key(h, "sensor.b1")}),
                         ["sensor.a1", "sensor.a2"])
        self.assertEqual(page(h, thermo_off={key(h, "sensor.a1")}), ["sensor.b1"])      # nem lép elő helyette a másik
        self.assertEqual(page(h, rooms_off={"a"}, thermo_on={key(h, "sensor.a2")}), ["sensor.b1"])
        self.assertEqual(page(h, outside=key(h, "sensor.b1")), ["sensor.a1"])

    def test_hidden_tile_gives_way(self):
        h = self.house()
        self.assertEqual(page(h, hidden={key(h, "sensor.a1")}), ["sensor.a2", "sensor.b1"])

    def test_machine_is_left_out_but_listed(self):
        h = self.house()
        m = h.device("Gép", "b")
        for i in range(3):
            h.sensor(f"sensor.g{i}", 200, "temperature", "°C", m, f"Rész {i}")
        for i in range(3):
            h.entity(f"sensor.gx{i}", "x", m, f"Állapot {i}")
        thermos, prefs, _lay = found(h)
        self.assertIn("sensor.g2", [t.id for t in thermos])
        self.assertEqual([t.id for t in thermos if T.on_page(t, prefs)], ["sensor.a1", "sensor.b1"])

    def test_air_monitor_is_a_thermometer(self):
        h = _fake_ha.House()
        h.area("a", "Szalon")
        d = h.device("Levegő", "a")
        for c, u in (("carbon_dioxide", "ppm"), ("temperature", "°C"), ("humidity", "%"), ("pm25", "µg/m³"),
                     ("volatile_organic_compounds", "µg/m³"), ("atmospheric_pressure", "hPa")):
            h.sensor(f"sensor.{c}", 20, c, u, d, c)
        self.assertEqual(page(h), ["sensor.temperature"])

    def test_thermostat_without_own_sensor(self):
        h = _fake_ha.House()
        h.area("a", "Szalon")
        h.area("b", "Műhely")
        a = {"current_temperature": 20.5, "hvac_modes": ["off", "heat"], "temperature": 21}
        h.entity("climate.a", "heat", h.device("Radiátor", "a"), attrs=a)
        d = h.device("Fali", "b")
        h.entity("climate.b", "heat", d, attrs=a)
        h.sensor("sensor.b", 19, "temperature", "°C", d, "Hőmérséklet")
        self.assertEqual(page(h), ["climate.a", "sensor.b"])
        self.assertEqual(T.reading(h.states["climate.a"], "°C"), 20.5)

    def test_plug_and_service_are_not_room_thermometers(self):
        h = _fake_ha.House()
        h.area("a", "Szalon")
        d = h.device("Dugalj", "a")
        h.entity("switch.d", "on", d, attrs={"device_class": "outlet"})
        h.sensor("sensor.d", 41, "temperature", "°C", d, "Hőmérséklet")
        h.sensor("sensor.w", 3, "temperature", "°C", h.device("Időjárás", None, entry_type="service"), "Hőmérséklet")
        self.assertEqual(page(h), [])

    def test_house_without_rooms(self):
        h = _fake_ha.House()
        for i in range(3):
            h.sensor(f"sensor.x{i}", 20, "temperature", "°C", h.device(f"Mérő {i}"), "Hőmérséklet")
        self.assertEqual(len(page(h)), 3)

    def test_labels(self):
        h = self.house()
        for decisions, want in (({}, ["Szalon", "Műhely"]),
                                ({"thermo_on": {key(h, "sensor.a2")}},
                                 ["Szalon · Kombi", "Szalon · Ablaknál", "Műhely"])):
            thermos, prefs, lay = found(h, **decisions)
            rows = T.rows(thermos, prefs, dict(lay.rooms), h.states.get, "°C")
            self.assertEqual([r["label"] for r in rows.values() if r["on"]], want)
        self.assertEqual((rows["sensor.a1"]["value"], rows["sensor.a1"]["humidity"]), (21, 40))

    def test_shared_thermometer(self):
        h = self.house("sensor.b1")
        h.areas[1]["temperature_entity_id"] = "sensor.b1"
        thermos, prefs, lay = found(h)
        rows = T.rows(thermos, prefs, dict(lay.rooms), h.states.get, "°C")
        self.assertEqual([r["label"] for r in rows.values() if r["on"]], ["Szalon, Műhely"])


class Numbers(unittest.TestCase):
    def test_units(self):
        self.assertAlmostEqual(T.convert(50, "°F", "°C"), 10)
        self.assertAlmostEqual(T.convert(10, "°C", "°F"), 50)
        self.assertAlmostEqual(T.convert(293.15, "K", "°C"), 20)
        self.assertEqual(T.tint(71.6, "°F", "dark"), T.tint(22, "°C", "dark"))

    def test_colors(self):
        self.assertEqual(T.tint(-20, "°C", "dark"), (0x16, 0x1a, 0x5c))
        self.assertEqual(T.tint(22, "°C", "light"), (0xfb, 0xd3, 0x6c))
        self.assertEqual(T.tint(40, "°C", "light"), (0xff, 0x8d, 0x7f))
        self.assertEqual(T.wet(5, "%", "dark"), (0x46, 0x52, 0x5f))

    def test_scale(self):
        self.assertEqual(T.scale([(20.2, 22.7), (19.1, 21)]), (18, 23))
        self.assertEqual(T.scale([(21, 21)] * 3), (19, 24))
        self.assertEqual(T.scale([]), (18, 23))
        lo, hi = T.scale([(68.1, 72.9), (66, 70)], 2)
        self.assertEqual((lo % 2, hi % 2, (hi - lo) // 2), (0, 0, 5))

    def test_scale_follows_the_majority(self):
        warm = [(20.2, 22.7), (19.1, 21), (21, 23.5)]
        self.assertEqual(T.scale([*warm, (4, 7)]), (19, 24))
        self.assertEqual(T.scale([*warm, (4, 7), (45, 60)]), (19, 24))
        lo, hi = T.scale([(3, 24), (2, 23)])         # aki egy nap alatt végigjárja, az sem nyújtja 12 fölé
        self.assertLessEqual(hi - lo, T.BANDS_MAX)
        for spans in ([(5, 5), (22, 22)], [(0, 30)], [(-9.5, 2.6), (3, 3)]):
            lo, hi = T.scale(spans)
            self.assertTrue(T.BANDS_MIN <= hi - lo <= T.BANDS_MAX, spans)

    def test_columns_are_kept(self):
        v = {f"r{i}": 25 - i for i in range(12)}
        cols = T.assign(v, 5)
        self.assertEqual([cols[f"r{i}"] for i in (0, 4, 5, 11)], [0, 4, 0, 1])
        v["r0"] = 3
        self.assertEqual(T.assign(v, 5, cols), cols)
        self.assertEqual(T.assign({**v, "új": 20}, 5, cols)["új"], 2)
        self.assertEqual(T.assign({"a": None, "b": 20}, 5), {"b": 0, "a": 1})

    def test_spread(self):
        self.assertEqual(T.spread([10, 100], 60, 0, 400), [10, 100])
        self.assertEqual(T.spread([100, 100], 60, 0, 400), [70, 130])
        self.assertEqual(T.spread([0, 0, 0], 60, 2, 400), [2, 62, 122])
        self.assertEqual(T.spread([400, 400], 60, 0, 400), [340, 400])
        for want in ([5, 6, 7, 200], [390, 395, 399], [100, 150, 210, 215]):
            y = T.spread(want, 60, 0, 400)
            self.assertTrue(all(b - a >= 59.99 for a, b in zip(y, y[1:], strict=False)), y)

    def test_neighbours_do_not_flicker(self):
        self.assertEqual(T.reorder(["a", "b"], {"a": 103, "b": 100}, 8), ["a", "b"])
        self.assertEqual(T.reorder(["a", "b", "c"], {"a": 300, "b": 100, "c": 50}, 8), ["c", "b", "a"])


class Day(unittest.TestCase):
    END = 1_700_000_100.0

    def means(self, skip=()):
        first = int(self.END // 300) * 300 - T.DAY_S - 600
        return [{"start": (first + i * 300) * 1000, "end": (first + (i + 1) * 300) * 1000, "mean": i / 10}
                for i in range(T.SLOTS + 1) if i not in skip]

    def test_means(self):
        row = T.from_means(self.means(), self.END, 40.0)
        self.assertEqual((len(row), row[-1], None in row), (T.SLOTS + 1, 40.0, False))
        self.assertAlmostEqual(row[101] - row[100], 0.1)

    def test_gap_stays_but_short_one_is_bridged(self):
        row = T.from_means(self.means(skip=(*range(50, 53), *range(100, 130))), self.END, 40.0)
        self.assertNotIn(None, row[40:60])
        self.assertGreater(sum(v is None for v in row[98:132]), 25)
        h = T.History(self.END, {"x": row})
        self.assertIsNone(h.at("x", 112.5))

    def test_states(self):
        t0 = self.END - T.DAY_S
        row = T.from_states([{"s": "68", "lu": t0 - 50}, {"s": "unavailable", "lu": t0 + 9000}, {"s": "77", "lu": t0 + 18000}],
                            self.END, 24.0, "°F", "°C")
        self.assertAlmostEqual(row[3], 20)
        self.assertIsNone(row[40])
        self.assertAlmostEqual(row[100], 25)
        self.assertEqual(row[-1], 24.0)
        row = T.from_states([{"s": "heat", "a": {"current_temperature": 19}, "lu": t0}], self.END)
        self.assertEqual(row[5], 19)

    def test_at_and_trend(self):
        h = T.History(self.END, {"x": [20 + i / 100 for i in range(T.SLOTS + 1)], "üres": [None] * (T.SLOTS + 1)})
        self.assertAlmostEqual(h.at("x", 10.5), 20.105)
        self.assertEqual(h.at("x", T.SLOTS, 23.4), 23.4)
        self.assertNotIn("üres", h.rows)
        self.assertEqual([h.trend("x", v, "°C") for v in (24, 22.8, 22)], [1, 0, -1])
        self.assertEqual(h.trend("x", h.at("x", T.SLOTS - 12) + 0.5, "°F"), 0)
        self.assertEqual(h.span("x", 100), (21, 20 + T.SLOTS / 100))

    def test_time_texts(self):
        marks = T.hour_marks(self.END - T.DAY_S, self.END, 3)
        self.assertEqual(len(marks), 8)
        for t, text in marks:
            self.assertEqual(T.clock(t), text)
            self.assertEqual(int(text.split(":")[0]) % 3, 0)
        self.assertTrue(T.when(self.END - 86000, self.END).startswith("Tegnap "))
        for hours, (_seconds, every) in T.RANGES.items():
            start = self.END - hours * 3600
            self.assertEqual(T.first_slot(hours) * T.STEP_S, T.DAY_S - hours * 3600)
            self.assertIn(len(T.hour_marks(start, self.END, every)), (hours // every, hours // every + 1))


class Live(unittest.TestCase):
    """A valódi ügyfél az ál-Home Assistanttal."""

    def start(self, house):
        self.srv = _fake_ha.FakeHA(house)
        self.srv.__enter__()
        self.addCleanup(self.srv.__exit__)
        d = tempfile.mkdtemp()
        self.prefs = os.path.join(d, "devices.json")
        self.ha = ha_client.HomeAssistant(token_file=os.path.join(d, "t.json"), prefs_file=self.prefs, log=lambda _t: None)
        self.ha.set_token(self.srv.token)
        self.ha.start(self.srv.address)
        self.addCleanup(self.ha.stop, 5)
        self.assertTrue(wait_for(lambda: self.ha.snapshot["status"] == "connected"))
        return self.temps()

    def temps(self):
        return self.ha.snapshot["temps"]

    def history(self):
        self.ha.watch_history(True)
        self.assertTrue(wait_for(lambda: self.temps()["history"] is not None))
        return self.temps()["history"]

    def test_nothing_is_asked_until_needed(self):
        t = self.start(_fake_ha.temps_house(4))
        self.assertEqual((len(t["page"]), t["history"], self.srv.asked), (5, None, []))

    def test_one_common_request_and_a_fallback(self):
        self.start(_fake_ha.temps_house(6))
        h = self.history()
        self.assertEqual([m["type"] for m in self.srv.asked],
                         ["recorder/statistics_during_period", "history/history_during_period"])
        self.assertEqual(self.srv.asked[1]["entity_ids"], ["sensor.m1_t"])
        self.assertEqual({len(r) for r in h.rows.values()}, {T.SLOTS + 1})
        self.assertIsNone(h.at("sensor.m2_t", T.SLOTS - 10.5 * T.HOUR))
        self.assertIsNotNone(h.at("sensor.m1_t", 100))
        self.ha.watch_history(False)
        self.ha.watch_history(True)
        time.sleep(0.1)
        self.assertEqual(len(self.srv.asked), 2)       # friss, nem kérdez újra

    def test_fahrenheit(self):
        t = self.start(_fake_ha.temps_house(3, unit="°F"))
        self.assertEqual(t["unit"], "°F")
        h = self.history()
        for eid, r in self.temps()["items"].items():
            self.assertAlmostEqual(h.at(eid, T.SLOTS - 3), r["value"], delta=1.5)
        damp = self.temps()["items"]["sensor.m0_t"]
        self.assertAlmostEqual(h.at(damp["humidity_id"], T.SLOTS, damp["humidity"]), damp["humidity"])
        self.assertLess(h.span(damp["humidity_id"])[1], 100)

    def test_recorder_off(self):
        house = _fake_ha.temps_house(3)
        house.recorder = False
        self.start(house)
        self.assertEqual(self.history().rows, {})
        self.assertFalse(self.temps()["loading"])

    def test_decisions_survive_rename_and_restart(self):
        self.start(_fake_ha.temps_house(3))
        self.ha.set_outside("sensor.kint_t")
        self.ha.set_thermometer("sensor.m0_t", False)
        self.assertTrue(wait_for(lambda: self.temps()["page"] == ["sensor.m1_t", "sensor.m2_t"]))
        self.assertEqual(self.temps()["outside"], "sensor.kint_t")

        def rename(h):
            next(r for r in h.entities if r["entity_id"] == "sensor.m0_t")["entity_id"] = "sensor.uj_t"
            old = h.states.pop("sensor.m0_t")
            self.srv._fire("state_changed", {"entity_id": "sensor.m0_t", "old_state": old, "new_state": None})
            self.srv._set("sensor.uj_t", "21", old["attributes"])
        self.srv.edit(rename, "entity_registry_updated")
        self.assertTrue(wait_for(lambda: "sensor.uj_t" in self.temps()["items"]
                                 and self.temps()["page"] == ["sensor.m1_t", "sensor.m2_t"]))
        self.ha.set_thermometer("sensor.uj_t", True)
        self.ha.stop(5)
        saved = store.Prefs(self.prefs)
        self.assertEqual((saved.thermo_on, saved.thermo_off, bool(saved.outside)), (set(), set(), True))

    def test_live_value_reaches_the_page(self):
        self.start(_fake_ha.temps_house(3))
        self.srv.state("sensor.m0_t", "25.5")
        self.assertTrue(wait_for(lambda: self.temps()["items"]["sensor.m0_t"]["value"] == 25.5))


class Range(unittest.TestCase):
    """A hőmérséklet-oldal időtartamai: a valódi elem számol, a GTK helyén üres ős áll."""
    END = 1_700_000_100.0

    def setUp(self):
        class Widget:
            def __init__(self, **_k):
                pass

            def __getattr__(self, _name):
                return lambda *_a: None
        ns = _helpers.load_defs("home_temps.py", ["Thermo", "Pin", "GLIDE_S", "SCALE_S", "COLUMNS", "GAP_ALPHA", "RISE", "_dp"], {
            "Gtk": mock.MagicMock(Widget=Widget), "Texts": mock.MagicMock(), "temps": T,
            "pth_ds": SimpleNamespace(dp=int, note_h_drag=lambda: None), "pth_design": SimpleNamespace(
                SIZE={"ht_left": 78, "ht_bar": 72, "ht_play": 52, "ht_pin_h": 58, "ht_gap": 66, "hp_h": 584})})

        class Page(ns["Thermo"]):
            def get_width(self):
                return 820

            def get_height(self):
                return 500
        # a: reggel hideg volt, az utolsó hat órában alig változik; b: az utolsó hét órában nem mért
        day = [10.0] * 100 + [21.0] * (T.SLOTS - 99)
        self.rows = {"a": day, "b": [22.0] * (T.SLOTS - 84) + [None] * 85}
        self.t = Page(mock.MagicMock())
        self.refresh(0)
        self.now = 0.0
        self.run_for(1)

    def refresh(self, later, live=22.0):
        self.t.update({"page": ["a", "b"], "unit": "°C", "outside": None, "loading": False,
                       "items": {"a": {"value": 21.0}, "b": {"value": live}},
                       "history": T.History(self.END + later, dict(self.rows))}, True, {}, "dark")

    def run_for(self, seconds):
        for _ in range(round(seconds * 50)):
            self.now += 0.02
            self.t.step(self.now, True)

    def test_opens_on_the_whole_day_and_waits(self):
        self.assertEqual((self.t.hours, self.t.first, self.t.x, self.t.playing), (24, 0, T.SLOTS, False))

    def test_length_of_play(self):
        for hours, seconds in ((6, 5), (12, 7), (24, 9)):
            self.t.play_range(hours)
            self.assertEqual(self.t.x, T.SLOTS - hours * 12)
            self.run_for(seconds - 0.2)
            self.assertTrue(self.t.playing, hours)
            self.run_for(0.4)
            self.assertEqual((self.t.playing, self.t.x), (False, T.SLOTS), hours)
            self.t.toggle_play()                     # a lejátszás gomb is a választott időtartam elejéről megy
            self.assertEqual((self.t.playing, self.t.x), (True, T.SLOTS - hours * 12))

    def test_restart_and_change_while_playing(self):
        self.t.play_range(6)
        self.run_for(2)
        self.t.play_range(6)
        self.assertEqual((self.t.playing, self.t.x), (True, T.first_slot(6)))
        self.run_for(2)
        self.t.play_range(12)
        self.assertEqual((self.t.playing, self.t.x), (True, T.first_slot(12)))

    def test_scale_belongs_to_the_range(self):
        whole = self.t.goal
        self.assertEqual((self.t.lo, self.t.hi), whole)
        self.t.play_range(6)
        goal = self.t.goal
        self.assertEqual((whole, goal), ((10, 22), (19, 24)))
        self.run_for(0.04)
        self.assertTrue(whole[0] < self.t.lo < goal[0])      # úszik, nem ugrik
        self.run_for(1.5)
        self.assertEqual((self.t.lo, self.t.hi), goal)
        self.refresh(0, live=29.0)
        self.assertEqual(self.t.goal, goal)                  # lejátszás közben nem változik
        self.run_for(4)
        self.refresh(0, live=29.0)
        self.assertGreater(self.t.goal[1], 28)

    def test_room_without_data_in_the_range(self):
        self.t.play_range(6)
        self.run_for(1)
        self.assertEqual((set(self.t.pins), self.t.pins["b"].value, self.t.pins["b"].alpha), ({"a", "b"}, None, 0.35))
        self.t.enter()
        self.refresh(0, live=None)
        self.assertEqual(set(self.t.pins), {"a"})            # se mostani, se akkori értéke nincs
        self.t.play_range(24)
        self.assertEqual(set(self.t.pins), {"a", "b"})

    def test_refresh_keeps_the_moment(self):
        self.t.play_range(6)
        self.t.toggle_play()
        for x, later, want in ((250.0, 300, 249.0), (217.0, 900, 216.0)):
            self.t.x = x
            shown = self.t.data["history"].time(x)
            self.refresh(later)
            self.assertEqual(self.t.x, want)
            if want > self.t.first:
                self.assertEqual(self.t.data["history"].time(self.t.x), shown)

    def test_drag_covers_the_range(self):
        self.t.play_range(12)
        self.t._drag_begin(mock.MagicMock(), 100, 470)
        left, wide = self.t._track()
        for share in (0, 0.5, 1):
            self.t._seek(left + wide * share)
            self.assertAlmostEqual(self.t.x, T.SLOTS - 144 * (1 - share))
        self.assertFalse(self.t.playing)


class DayOutage(unittest.TestCase):
    """Egy hőmérő nyitott napi ablaka, ha közben kiesik a Home Assistant; a GTK helyén ál-elemek állnak."""
    EID = "sensor.m0_t"

    def setUp(self):
        new = mock.MagicMock
        gtk = new(**{f"{w}.side_effect": lambda **_k: new() for w in ("Box", "Overlay", "Button")})
        card = _helpers.load_defs("home_detail.py", ["Card"], {})["Card"]
        segments = _helpers.load_defs("home_temps.py", ["segments"], {"Gtk": gtk})["segments"]
        ns = _helpers.load_defs("home_day.py", ["Day", "TRENDS"], {
            "Gtk": gtk, "home_temps": SimpleNamespace(segments=segments), "View": lambda _d: new(), "pth_ds": new(**{"dp.side_effect": int}),
            "pth_design": SimpleNamespace(SIZE={"hp_det_tools": 1}), "temps": T, "ha_text": ha_text,
            "home_detail": SimpleNamespace(Card=card)})
        self.history = T.History(1_700_000_100.0, {self.EID: [20 + i / 100 for i in range(T.SLOTS + 1)]})
        self.owner = new(pal=defaultdict(str), theme="dark")
        self.day = ns["Day"](self.owner, self.EID, None, (0, 0, 9, 9), (0, 0, 99, 99), self.snap("connected"))

    def snap(self, status):
        item = {"value": 21.5, "humidity": None, "humidity_id": None, "battery": None, "tile": "t", "label": "Szoba"}
        return {"status": status, "favorites": [], "starred": [], "tiles": {"t": {"kind": "temperature"}},
                "temps": {"items": {self.EID: item}, "history": self.history, "unit": "°C", "loading": False}}

    def look(self):
        """Mi koppintható, és a tartalom átlátszósága."""
        def on(w):
            return all(c.args[0] for c in w.set_can_target.call_args_list[-1:])
        d = self.day
        buttons = {name: b for name, (b, _ic) in d.icons.items()} | {"görbe": d.view} | {f"{(T.SLOTS - first) // T.HOUR} óra": b for first, b in d.hours_seg[1].items()}
        self.assertFalse(d.card.set_opacity.called)          # az egész ablak nem halványul, az X sem
        self.assertFalse(d.icons["x"][0].set_opacity.called)
        return {n for n, w in buttons.items() if on(d.card) and on(w)}, d.view.set_opacity.call_args.args[0]

    def test_only_content_dims_until_it_is_back(self):
        everything = {"hide", "star", "x", "görbe", "6 óra", "12 óra", "24 óra"}
        self.assertEqual(self.look(), (everything, 1.0))
        for status in ("connecting", "offline"):
            self.assertTrue(self.day.refresh(self.snap(status)))
            self.assertEqual(self.look(), ({"x", "görbe", "6 óra", "12 óra", "24 óra"}, 0.4), status)
        self.day.refresh(self.snap("connected"))
        self.assertEqual(self.look(), (everything, 1.0))

    def test_x_closes_without_connection_and_then_nothing_reacts(self):
        self.day.refresh(self.snap("offline"))
        press = self.day.icons["x"][0].connect.call_args.args[1]
        press(None)
        self.owner.close_detail.assert_called_once_with()
        self.day.close()
        for status in ("offline", "connected"):
            self.day.refresh(self.snap(status))
            self.assertEqual(self.look()[0], set(), status)
        press(None)
        self.owner.close_detail.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
