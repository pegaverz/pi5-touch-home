#!/usr/bin/env python3
"""A Kezdőlap widgetjei: rács, ütközés és arrébb csúsztatás, oldalak, mentés, hibás widget, az óra számításai.

A próbához használt widgetfajták csak itt léteznek, a telepített programban nem.
"""
import datetime
import json
import math
import os
import random
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helpers  # noqa: E402,F401  (elkülönített HOME)
import widget_layout as W  # noqa: E402
import widget_list  # noqa: E402

try:
    import widget_base
    import widget_board
    import widget_clock
    import widget_scene
except (ImportError, ValueError) as e:       # nincs GTK 4 (Windows)
    widget_base = None
    NO_GTK = f"nincs GTK 4: {e}"
else:
    NO_GTK = ""
needs_gtk = unittest.skipIf(NO_GTK, NO_GTK)

SPECS = {"clock": ((2, 1), (4, 2)), "a": ((1, 1), (2, 2)), "nagy": ((4, 3), (8, 4))}


def item(name, x, y, w, h, least=(1, 1)):
    return W.Item(name, "a", x, y, w, h, least)


def places(items):
    return {i.id: (i.x, i.y, i.w, i.h) for i in items}


class Checks(unittest.TestCase):
    def check_page(self, page):
        """Senki sem lóg ki, senki sem fed másikat, és senki sem kisebb a megengedettnél."""
        for n, i in enumerate(page):
            self.assertTrue(0 <= i.x and i.x + i.w <= W.COLS and 0 <= i.y and i.y + i.h <= W.ROWS, i)
            self.assertTrue(i.w >= i.least[0] and i.h >= i.least[1], i)
            for o in page[n + 1:]:
                self.assertFalse(W.overlaps(i, o), (i, o))


class GridTest(Checks):
    def test_cells_fill_the_board_with_even_gaps(self):
        for width, height, k in ((1280, 480, 1.0), (1920, 697, 1.8), (1024, 420, 0.9), (2560, 1000, 2.0)):
            g = W.Grid(width, height, k, 12, 19)
            x, y, w, h = g.rect(0, 0, W.COLS, W.ROWS)
            self.assertEqual((x, y), (round(24 * k), round(12 * k)))
            self.assertAlmostEqual(x + w, width - 24 * k, delta=1)
            self.assertAlmostEqual(y + h, height - 19 * k, delta=1)
            for n in range(W.COLS - 1):
                left, right = g.rect(n, 0, 1, 1), g.rect(n + 1, 0, 1, 1)
                self.assertAlmostEqual(right[0] - left[0] - left[2], 12 * k, delta=1)

    def test_positions_and_sizes_round_trip(self):
        g = W.Grid(1920, 718, 1.5, 12, 19)
        for x in range(W.COLS):
            for y in range(W.ROWS):
                left, up, w, h = g.rect(x, y, W.COLS - x, W.ROWS - y)
                self.assertEqual(g.cell_at(left, up), (x, y))
                self.assertEqual(g.span(w, h), (W.COLS - x, W.ROWS - y))


class SolveTest(Checks):
    def test_covered_widget_slides_to_the_nearest_free_place(self):
        page = [item("a", 0, 0, 2, 2), item("b", 4, 0, 2, 2)]
        out = W.solve(page, item("a", 4, 0, 2, 2))
        self.check_page(out)
        self.assertEqual(places(out)["a"], (4, 0, 2, 2))            # a mozgatott ott marad, ahol az ujj van
        self.assertEqual(places(out)["b"][2:], (2, 2))
        self.assertLessEqual(abs(places(out)["b"][0] - 4) + abs(places(out)["b"][1]), 2)

    def test_the_others_stay_where_they_are(self):
        page = [item("a", 0, 0, 2, 2), item("b", 4, 0, 2, 2), item("c", 6, 2, 2, 2)]
        self.assertEqual(places(W.solve(page, item("a", 0, 2, 2, 2))),
                         {"a": (0, 2, 2, 2), "b": (4, 0, 2, 2), "c": (6, 2, 2, 2)})

    def test_neighbour_shrinks_only_down_to_its_least_size(self):
        page = [item("a", 0, 0, 2, 4), item("b", 2, 0, 6, 4, least=(3, 2))]
        out = W.solve(page, item("a", 0, 0, 4, 4))
        self.check_page(out)
        self.assertEqual(places(out)["a"], (0, 0, 4, 4))
        self.assertEqual(places(out)["b"], (4, 0, 4, 4))
        self.assertEqual(places(W.solve(page, item("a", 0, 0, 5, 4)))["b"], (5, 0, 3, 4))
        self.assertIsNone(W.solve(page, item("a", 0, 0, 6, 4)))

    def test_rejected_move_changes_nothing(self):
        page = [item("a", 0, 0, 4, 4, least=(4, 4)), item("b", 4, 0, 4, 4, least=(4, 4))]
        before = places(page)
        self.assertIsNone(W.solve(page, item("a", 2, 0, 4, 4, least=(4, 4))))
        self.assertEqual(places(page), before)
        self.assertEqual(places(W.solve(page, item("a", 4, 0, 4, 4, least=(4, 4)))),
                         {"a": (4, 0, 4, 4), "b": (0, 0, 4, 4)})     # helycsere viszont lehet

    def test_moving_out_of_the_grid_or_below_least_is_clamped(self):
        self.assertEqual(places([W.inside(item("a", 7, -3, 3, 9))]), {"a": (5, 0, 3, 4)})
        self.assertEqual(places([W.inside(item("a", 0, 0, 1, 1, least=(3, 2)))]), {"a": (0, 0, 3, 2)})

    def test_random_pages_never_overlap(self):
        rnd = random.Random(39)
        rejected = 0
        for _ in range(400):
            page = []
            for n in range(rnd.randint(1, 9)):
                least = rnd.randint(1, 2), rnd.randint(1, 2)
                new = W.nearest(page, W.Item(f"w{n}", "a", rnd.randrange(8), rnd.randrange(4),
                                             rnd.randint(least[0], 4), rnd.randint(least[1], 3), least))
                if new is not None:
                    page.append(new)
            one = rnd.choice(page)
            out = W.solve(page, W.replace(one, x=rnd.randrange(8), y=rnd.randrange(4), w=rnd.randint(one.least[0], 5)))
            if out is None:
                rejected += 1
                continue
            self.check_page(out)
            self.assertEqual({i.id for i in out}, {i.id for i in page})
        self.assertLess(rejected, 100)


class LayoutTest(Checks):
    def layout(self, *pages):
        return W.Layout([list(p) for p in pages])

    def test_default_is_the_clock_in_the_second_row(self):
        out = W.Layout.parse(widget_list.DEFAULT, SPECS)
        self.assertEqual([places(p) for p in out.pages], [{"clock-1": (0, 1, 4, 2)}])

    def test_adding_until_the_page_is_full(self):
        out = self.layout([])
        added = 0
        while out.add(0, "clock", SPECS["clock"]) is not None:
            added += 1
            self.check_page(out.pages[0])
        self.assertGreaterEqual(added, 4)                      # négy teljes méretű, utána kisebbek
        self.assertEqual(len({i.id for i in out.pages[0]}), added)

    def test_pages_limit_and_pruning(self):
        out = self.layout([item("a", 0, 0, 1, 1)])
        for n in range(1, W.MAX_PAGES):
            self.assertEqual(out.empty_page(), n)
            out.pages[n].append(item(f"p{n}", 0, 0, 1, 1))
        self.assertIsNone(out.empty_page())
        out.remove("p2")
        self.assertEqual(out.empty_page(), 2)                  # a meglévő üres oldal, nem egy új
        self.assertEqual(out.prune(current=3), 2)              # a mostani oldal eggyel előrébb került
        self.assertEqual([[i.id for i in p] for p in out.pages], [["a"], ["p1"], ["p3"], ["p4"]])
        for name in ("a", "p1", "p3", "p4"):
            out.remove(name)
        self.assertEqual((out.prune(3), out.pages), (0, [[]]))  # egy üres oldal mindig marad

    def test_unknown_widget_is_kept_but_not_shown(self):
        saved = {"version": 1, "pages": [[{"id": "x-1", "type": "ismeretlen", "x": 0, "y": 0, "w": 3, "h": 2, "settings": {"q": 1}},
                                          {"id": "clock-1", "type": "clock", "x": 0, "y": 0, "w": 4, "h": 2}]]}
        out = W.Layout.parse(saved, SPECS)
        self.assertEqual([i.id for i in out.pages[0]], ["clock-1"])
        again = W.Layout.parse(json.loads(json.dumps(out.dump())), SPECS)
        self.assertEqual(again.parked[0]["settings"], {"q": 1})
        later = W.Layout.parse(again.dump(), {**SPECS, "ismeretlen": ((1, 1), (3, 2))})     # egy későbbi változat már ismeri
        self.assertEqual({i.id for i in later.pages[0]}, {"x-1", "clock-1"})
        self.check_page(later.pages[0])
        self.assertEqual(later.parked, [])

    def test_bad_entries_are_repaired(self):
        saved = {"pages": [[{"type": "clock", "x": -5, "y": "z", "w": 99, "h": True}, {"type": "clock", "id": "clock-1", "x": 0, "y": 0},
                            "szemét", {"x": 1}, {"type": "clock", "id": "clock-1", "w": 1, "h": 1}], "szemét"]}
        out = W.Layout.parse(saved, SPECS)
        self.assertEqual(sum(map(len, out.pages)), 3)
        for page in out.pages:
            self.check_page(page)
        self.assertEqual(len({i.id for p in out.pages for i in p}), 3)

    def test_not_a_layout(self):
        for bad in (None, [], {}, {"pages": 3}, "x"):
            with self.assertRaises(ValueError):
                W.Layout.parse(bad, SPECS)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path, self.log = os.path.join(self.dir.name, "sub", "widgets.json"), mock.Mock()
        self.store = W.Store(self.path, self.log)

    def test_save_and_load(self):
        out = self.store.load(SPECS, widget_list.DEFAULT)
        self.log.assert_not_called()                           # a hiányzó fájl nem hiba
        for _ in range(5):
            out.add(0, "a", SPECS["a"])
            self.store.save(out)
        self.store.flush(5)
        again = W.Store(self.path).load(SPECS, widget_list.DEFAULT)
        self.assertEqual(again.dump(), out.dump())
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["widgets.json"])     # félkész fájl nem marad

    def test_broken_file_is_set_aside(self):
        os.makedirs(os.path.dirname(self.path))
        for text in ("{\"pages\": [[", "[]", "\udcff".encode("utf-8", "surrogateescape")):
            with open(self.path, "wb") as f:
                f.write(text if isinstance(text, bytes) else text.encode())
            self.log.reset_mock()
            out = self.store.load(SPECS, widget_list.DEFAULT)
            self.assertEqual([i.id for i in out.pages[0]], ["clock-1"])
            self.log.assert_called_once()
            self.assertFalse(os.path.exists(self.path))
        self.assertTrue(any(".broken-" in n for n in os.listdir(os.path.dirname(self.path))))


@needs_gtk
class FaultyWidgetTest(unittest.TestCase):
    def test_bad_module_does_not_touch_the_others(self):
        good = types.ModuleType("widget_jo")
        good.Jo = type("Jo", (widget_base.Widget,), {"kind": "jo", "name": "Jó"})
        empty = types.ModuleType("widget_ures")
        log = mock.Mock()
        with mock.patch.dict(sys.modules, {"widget_jo": good, "widget_ures": empty}):
            out = widget_board.load_widgets(("jo", "ures", "nincsilyen"), log)
        self.assertEqual(out, {"jo": good.Jo, "ures": None, "nincsilyen": None})
        self.assertEqual([c.args[0] for c in log.call_args_list], ["ures", "nincsilyen"])

    def test_every_listed_widget_loads(self):
        out = widget_board.load_widgets()
        for kind, cls in out.items():
            self.assertTrue(cls.name and cls.scene, kind)
            self.assertTrue(cls.least[0] <= cls.usual[0] <= W.COLS and cls.least[1] <= cls.usual[1] <= W.ROWS, kind)

    def test_error_in_a_widget_stays_in_its_card(self):
        board, stopped = mock.Mock(), []

        def stop():
            stopped.append(1)
            raise RuntimeError("leálláskor is")
        card = SimpleNamespace(failed=False, board=board, item=SimpleNamespace(kind="rossz"), _cancel=mock.Mock(),
                               widget=SimpleNamespace(stop=stop), _set_content=mock.Mock(), queue_resize=mock.Mock())
        card.fail = lambda e: widget_base.Card.fail(card, e)

        def broken():
            raise ZeroDivisionError("próba")
        with mock.patch.object(widget_base.pth_ds, "label", return_value="felirat") as label, mock.patch("builtins.print"):
            widget_base.Card._call(card, broken)
            widget_base.Card._call(card, broken)               # a hibás widget kódja többet nem fut
        board.widget_failed.assert_called_once()
        self.assertEqual((label.call_args.args[0], stopped), ("Ez a widget most nem működik", [1]))
        card._set_content.assert_called_once_with("felirat")


@needs_gtk
class SceneTest(unittest.TestCase):
    def test_without_gpu_every_listed_widget_can_be_painted(self):
        mask = bytes(80 * 24)
        for cls in widget_board.load_widgets().values():
            shade = widget_scene.Shade(mask, 77, 24, 80, 6.0, 0.5)
            job = widget_scene.Job(cls.scene, 155, 48, 1.0, (0.5,) * widget_scene.VALUES, 1.0, (shade, shade))
            data, w, h, stride = widget_scene._paint(job, widget_scene.soften(job.shades))
            self.assertEqual((w, h, len(bytes(data))), (155, 48, stride * 48))

    def test_shades_are_blurred_and_combined(self):
        dot = bytearray(64 * 64)
        dot[64 * 32 + 32] = 255
        big = bytes(b for b in bytearray([255]) * 64 * 64)
        self.assertIsNone(widget_scene.soften(()))
        w, h, out = widget_scene.soften((widget_scene.Shade(bytes(dot), 64, 64, 64, 8.0, 1.0),))
        self.assertTrue((w, h) == (64, 64) and 0 < out[64 * 32 + 34] < 255)
        _w, _h, out = widget_scene.soften([widget_scene.Shade(big, 64, 64, 64, 8.0, 0.5)] * 2)
        self.assertAlmostEqual(out[64 * 32 + 32], 191, delta=2)    # két fél erősségű árnyék együtt háromnegyed


@needs_gtk
class ClockTest(unittest.TestCase):
    CET = datetime.timezone(datetime.timedelta(hours=1))

    def state(self, *when, lat=47.5, lon=19.0):
        return widget_clock.sky_state(datetime.datetime(*when, tzinfo=self.CET), lat, lon)

    def test_texts(self):
        t = datetime.datetime(2026, 12, 25, 7, 4)
        self.assertEqual(widget_clock.time_text(t), "7:04")
        self.assertEqual(widget_clock.date_texts(t, 4)[0], "december 25., péntek")
        self.assertEqual(widget_clock.date_texts(t, 2)[0], "dec. 25., péntek")

    def test_sun_and_moon_are_where_they_should_be(self):
        al, x, y, day = self.state(2026, 12, 25, 11, 42)
        self.assertTrue(day == 1.0 and 15 < al < 25 and abs(x - 0.5) < 0.02 and y < 0.27)      # delel
        self.assertTrue(self.state(2026, 12, 25, 8, 0)[1] < 0.25 < 0.75 < self.state(2026, 12, 25, 15, 30)[1])
        al, x, _y, day = self.state(2026, 12, 25, 23, 42)
        self.assertTrue(day == 0.0 and al < -40 and abs(x - 0.5) < 0.05)

    def test_every_place_and_hour_gives_a_usable_picture(self):
        for lat in (-90, -78, -33.9, 0, 47.5, 66.6, 69.6, 90):
            for lon in (-179.9, -122, 0, 19, 151, 180):
                for month in (3, 6, 9, 12):
                    for hour in range(0, 24, 3):
                        v = self.state(2026, month, 21, hour, 10, lat=lat, lon=lon)
                        self.assertTrue(all(math.isfinite(n) for n in v), (lat, lon, month, hour, v))
                        self.assertTrue(0 <= v[1] <= 1 and 0 <= v[2] <= 1 and v[3] in (0.0, 1.0), (lat, lon, month, hour, v))
                        self.assertTrue(v[0] > -15 or v[3] == 0.0, (lat, lon, month, hour, v))    # mély éjben nincs nap


if __name__ == "__main__":
    unittest.main()
