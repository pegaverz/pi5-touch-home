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
import threading
import time
import types
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helpers  # noqa: E402,F401  (elkülönített HOME)
import widget_layout as W  # noqa: E402
import widget_list  # noqa: E402

try:
    import cairo
    import widget_base
    import widget_board
    import widget_clock
    import widget_clock_detail
    import widget_clock_scene
    import widget_motion
    import widget_window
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
        out = W.Plans()
        out.view.pages = [list(p) for p in pages]
        out.rearranged()
        return out

    def test_default_is_the_clock_in_the_second_row(self):
        out = W.Plans.parse(widget_list.DEFAULT, SPECS)
        self.assertEqual([places(p) for p in out.view.pages], [{"clock-1": (0, 1, 4, 2)}])

    def test_adding_until_the_page_is_full(self):
        out = self.layout([])
        added = 0
        while out.add(0, "clock", SPECS["clock"]) is not None:
            added += 1
            self.check_page(out.view.pages[0])
        self.assertGreaterEqual(added, 4)                      # négy teljes méretű, utána kisebbek
        self.assertEqual(len({i.id for i in out.view.pages[0]}), added)

    def test_pages_limit_and_pruning(self):
        out = W.Layout([[item("a", 0, 0, 1, 1)]])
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
        out = W.Plans.parse(saved, SPECS)
        self.assertEqual([i.id for i in out.view.pages[0]], ["clock-1"])
        again = W.Plans.parse(json.loads(json.dumps(out.dump())), SPECS)
        self.assertEqual(again.parked[0]["settings"], {"q": 1})
        later = W.Plans.parse(again.dump(), {**SPECS, "ismeretlen": ((1, 1), (3, 2))})     # egy későbbi változat már ismeri
        self.assertEqual({i.id for i in later.view.pages[0]}, {"x-1", "clock-1"})
        self.check_page(later.view.pages[0])
        self.assertEqual(later.parked, [])

    def test_bad_entries_are_repaired(self):
        saved = {"pages": [[{"type": "clock", "x": -5, "y": "z", "w": 99, "h": True}, {"type": "clock", "id": "clock-1", "x": 0, "y": 0},
                            "szemét", {"x": 1}, {"type": "clock", "id": "clock-1", "w": 1, "h": 1}], "szemét"]}
        out = W.Plans.parse(saved, SPECS)
        self.assertEqual(sum(map(len, out.view.pages)), 3)
        for page in out.view.pages:
            self.check_page(page)
        self.assertEqual(len({i.id for p in out.view.pages for i in p}), 3)

    def test_not_a_layout(self):
        for bad in (None, [], {}, {"pages": 3}, "x"):
            with self.assertRaises(ValueError):
                W.Plans.parse(bad, SPECS)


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
            self.assertEqual([i.id for i in out.view.pages[0]], ["clock-1"])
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
        card = SimpleNamespace(failed=False, board=board, item=SimpleNamespace(kind="rossz"), image=mock.Mock(),
                               widget=SimpleNamespace(stop=stop), _set_content=mock.Mock(), queue_resize=mock.Mock(),
                               drop_sheet=mock.Mock())
        card.fail = lambda e: widget_base.Card.fail(card, e)

        def broken():
            raise ZeroDivisionError("próba")
        with mock.patch.object(widget_base.pth_ds, "label", return_value="felirat") as label, mock.patch("builtins.print"):
            widget_base.Card._call(card, broken)
            widget_base.Card._call(card, broken)               # a hibás widget kódja többet nem fut
        board.widget_failed.assert_called_once()
        self.assertEqual((label.call_args.args[0], stopped), ("Ez a widget most nem működik", [1]))
        card._set_content.assert_called_once_with("felirat")
        card.drop_sheet.assert_called_once()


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
        for cols in (2, 3):
            self.assertEqual(widget_clock.date_texts(t, cols)[0], "dec. 25., péntek")

    def test_sun_and_moon_are_where_they_should_be(self):
        al, f, day = self.state(2026, 12, 25, 11, 42)
        self.assertTrue(day == 1.0 and 15 < al < 25 and abs(f - 0.5) < 0.02)                   # delel
        self.assertTrue(self.state(2026, 12, 25, 8, 0)[1] < 0.25 < 0.75 < self.state(2026, 12, 25, 15, 0)[1])
        al, f, day = self.state(2026, 12, 25, 23, 42)
        self.assertTrue(day == 0.0 and al < -40 and abs(f - 0.5) < 0.05)

    def test_moon_phase(self):
        def phase(*when):
            return widget_clock.moon_phase(datetime.datetime(*when, tzinfo=datetime.timezone.utc)) / (2 * math.pi)
        self.assertAlmostEqual(phase(2000, 1, 6, 18, 14), 0.0)
        for full in ((2024, 2, 24, 12, 30), (2025, 3, 14, 6, 55), (2026, 12, 24, 1, 28)):
            self.assertAlmostEqual(phase(*full), 0.5, delta=0.03)              # az átlagos hónap fél napot tévedhet
        for new in ((2024, 4, 8, 18, 21), (2026, 8, 12, 17, 37)):              # napfogyatkozások
            self.assertLess(min(phase(*new), 1 - phase(*new)), 0.03)
        self.assertLess(phase(2026, 12, 17, 5, 43), 0.5)                       # első negyed: növekvő

    def clock(self, cols, rows, w, h, place=(47.5, 19.0)):
        clock = widget_clock.Clock.__new__(widget_clock.Clock)                 # kártya és kijelző nélkül
        clock.card = SimpleNamespace(k=1.0, place=lambda: place)
        clock.cols, clock.rows = cols, rows
        return clock

    def test_southern_moon_is_mirrored(self):
        now, room = datetime.datetime(2026, 12, 17, 22, 0, tzinfo=self.CET), (16, 283, 48, 200)
        lit = []
        for lat, north in ((47.5, 1.0), (-33.9, -1.0)):
            v = self.clock(2, 3, 299, 320, (lat, 19.0)).values(now, room, (18, 14, 281, 44), 299, 320)
            self.assertEqual((v[7:11], v[11]), ((18, 14, 281, 44), north))
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 100, 100)
            widget_clock_scene._moon(cairo.Context(surf), 50, 50, 40, v[6], north, 1.0)
            surf.flush()
            lit.append([surf.get_data()[50 * surf.get_stride() + 4 * x] > 120 for x in (25, 75)])
        self.assertEqual(lit, [[False, True], [True, False]])                  # növekvő: északon a jobb, délen a bal fele

    def test_new_and_full_moon_shapes(self):
        for phase, share in ((0.0, 0.0), (math.pi / 2, 0.5), (math.pi, 1.0), (1.5 * math.pi, 0.5), (2 * math.pi - 1e-9, 0.0)):
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 100, 100)
            widget_clock_scene._moon(cairo.Context(surf), 50, 50, 40, phase, 1.0, 1.0)
            surf.flush()
            blue = bytes(surf.get_data())[::4]
            self.assertAlmostEqual(sum(b > 120 for b in blue) / (math.pi * 1600), share, delta=0.02)
            self.assertGreater(sum(b > 0 for b in blue), 4900)                 # a sötét része is halványan látszik

    def test_sky_is_free_of_the_time_and_the_date(self):
        """Minden megengedett méretben, a legkisebb és a legnagyobb felületen, egy teljes napon át."""
        em = 2.3
        for width, height in ((1422, 599), (1280, 464), (1164, 398), (1067, 371)):
            grid = W.Grid(width, height, 1.0, 12, 19)
            for cols in range(2, W.COLS + 1):
                for rows in range(1, W.ROWS + 1):
                    _x, _y, w, h = grid.rect(0, 0, cols, rows)
                    size = widget_clock.digit_size(w, h, rows, em, 160 if cols > 2 else 0)
                    room = x0, x1, y0, hz = widget_clock.free_sky(w, h, rows, size * em, 14 if cols > 2 else 48,
                                                                        widget_clock.CAP * size, False)
                    self.assertLessEqual(widget_clock.CAP * size, h * (0.35 if rows > 1 else 0.60) + 0.01)
                    if rows > 1:
                        self.assertLess(hz, h - widget_clock.BOTTOM - widget_clock.CAP * size)
                        self.assertGreaterEqual(y0, 48 if cols == 2 else 14)
                        lowest = max(widget_clock_scene.hill(0, x, h, hz / h) for x in range(0, w, 5))
                        self.assertLess(lowest, h - widget_clock.BOTTOM - widget_clock.CAP * size)
                    else:
                        self.assertGreaterEqual(x0, widget_base.PAD_X + size * em + 12)
                    for step in range(144):
                        al, f, day = self.state(2026, 12, 25, step // 6, step % 6 * 10)
                        x, y, r = widget_clock.orbit(room, h, al, f, day)
                        where = (width, cols, rows, step, x, y, r)
                        self.assertTrue(r > 4 and x0 <= x - r and x + r <= x1 and y - r >= y0, where)
                        self.assertTrue(day or y + 0.9 * r <= hz + 0.01, where)

    def test_every_place_and_hour_gives_a_usable_picture(self):
        room = (16, 594, 14, 112)
        for lat in (-90, -78, -33.9, 0, 47.5, 66.6, 69.6, 90):
            for lon in (-179.9, -122, 0, 19, 151, 180):
                for month in (3, 6, 9, 12):
                    for hour in range(0, 24, 3):
                        al, f, day = v = self.state(2026, month, 21, hour, 10, lat=lat, lon=lon)
                        x, y, r = widget_clock.orbit(room, 219, *v)
                        where = (lat, lon, month, hour, v)
                        self.assertTrue(all(math.isfinite(n) for n in (al, x, y, r)) and day in (0.0, 1.0), where)
                        self.assertTrue(16 <= x - r and x + r <= 594 and 14 <= y - r and r > 0, where)
                        self.assertTrue(al > -15 or day == 0.0, where)                          # mély éjben nincs nap



class Holder:
    """Ennyi kell egy szöveghez kijelző nélkül."""

    def __init__(self):
        self.context = widget_base.PangoCairo.FontMap.get_default().create_context()

    def create_pango_layout(self, text):
        layout = widget_base.Pango.Layout.new(self.context)
        layout.set_text(text, -1)
        return layout


def boxes(lines, k):
    out = []
    for text, x, y in lines:
        ink, _logical = text.layout.get_pixel_extents()
        out.append(((x + ink.x) / k, (y + ink.y) / k, (x + ink.x + ink.width) / k, (y + ink.y + ink.height) / k))
    return out


def gap(a, b):
    return max(max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3]))


@needs_gtk
class WeatherTest(unittest.TestCase):
    CET = datetime.timezone(datetime.timedelta(hours=1))
    NOW = datetime.datetime(2026, 9, 24, 20, 0, tzinfo=CET)
    HOLDER = None

    def clock(self, cols, rows, w, h, k=1.0):
        clock = widget_clock.Clock.__new__(widget_clock.Clock)
        clock.card = mock.Mock(k=k, size=(cols, rows, w, h), data=None)
        clock.card.place.return_value = (47.5, 19.0)
        clock.cols, clock.rows, clock._laid, clock._sky = cols, rows, None, None
        type(self).HOLDER = clock.canvas = self.HOLDER or Holder()
        return clock

    def told(self, state="partlycloudy", temp=-20.0):
        text, *sky = widget_clock.weather.CONDITIONS[state]
        return {"text": text, "temp": widget_clock.weather.degrees(temp), "sky": tuple(sky), "open": True}

    def test_labels_never_touch_anything(self):
        """Minden méretben, a legkisebb és a legnagyobb felületen, a leghosszabb feliratokkal."""
        for width, height, k in ((1280, 539, 0.9), (1920, 668, 1.8)):
            grid = W.Grid(width, height, k, 12, 19)
            for cols in range(2, W.COLS + 1):
                for rows in range(1, W.ROWS + 1):
                    w, h = grid.rect(0, 0, cols, rows)[2:]
                    clock = self.clock(cols, rows, w, h, k)
                    for state in ("partlycloudy", "windy-variant", "exceptional"):
                        lines, room, _box = clock.lay_out(self.NOW, self.told(state), w, h)
                        places, where = boxes(lines, k), (k, cols, rows, state)
                        for i, a in enumerate(places):
                            self.assertTrue(min(a[0], a[1], w / k - a[2], h / k - a[3]) > 4, where)
                            for b in places[i + 1:]:
                                self.assertGreater(gap(a, b), 2, where)
                            if rows > 1:                         # minden felirat a látóhatár alatt vagy a szabad ég fölött van
                                self.assertTrue(a[1] > room[3] or a[3] <= room[2], where)

    def test_what_is_written_at_each_size(self):
        def words(cols, rows, told):
            clock = self.clock(cols, rows, 150 * cols, 110 * rows)
            lines = clock.lay_out(self.NOW, told, 150 * cols, 110 * rows)[0]
            return [t.layout.get_text() for t, _x, _y in lines][1 if rows == 1 else 2:]
        snow = self.told("snowy", -1)
        self.assertEqual([words(c, r, snow) for c, r in ((4, 2), (3, 2), (2, 2), (2, 3), (4, 1), (3, 1), (2, 1))],
                         [["−1°", "Havazás"], ["−1°", "Havazás"], ["−1°"], ["−1°", "Havazás"], ["havazás", "−1°"], ["−1°"], ["−1°"]])
        self.assertEqual([words(c, r, {**snow, "text": ""}) for c, r in ((4, 2), (2, 3), (4, 1))], [["−1°"]] * 3)
        self.assertEqual([words(c, r, widget_clock.NOTHING) for c, r in ((4, 2), (2, 3), (4, 1))], [[]] * 3)

    def test_without_weather_the_clock_is_the_old_one(self):
        clock = self.clock(4, 1, 600, 100)
        _lines, room, box = clock.lay_out(self.NOW, widget_clock.NOTHING, 600, 100)
        self.assertEqual((room[3], box), (72, widget_clock.NO_DATE))
        self.assertAlmostEqual(clock.lay_out(self.NOW, self.told(), 600, 100)[1][3], 66)
        self.assertEqual(clock.values(self.NOW, room, box, 600, 100)[12:17], (0, 0, 0, 0, 0))
        self.assertFalse(clock.opens())
        clock.card.data = {**self.told(), "open": False}         # csak a kinti hőmérő él
        self.assertFalse(clock.opens())
        clock.card.data = self.told()
        self.assertTrue(clock.opens())

    def test_sky_blends_only_when_it_changes(self):
        clock, blends = self.clock(4, 2, 600, 220), []
        clock.card.moving.return_value = True
        clock.card.picture.side_effect = lambda _v, blend, layers, **_kw: blends.append((blend, [n.scene.name for n in layers]))
        for data in (None, None, self.told("rainy"), self.told("rainy", 3), self.told("fog"), None):
            clock.card.data = data
            with mock.patch.object(widget_clock, "text_shade"):      # a CI-ben nincs PyGObject–Cairo híd
                clock.refresh(self.NOW)
        s = widget_clock.BLEND_S
        self.assertEqual(blends, [(0.0, []), (0.0, []), (s, ["clock-fall"]), (0.0, ["clock-fall"]), (s, ["clock-fog"]), (s, [])])

    def test_lightning_is_rare_and_gentle(self):
        lit = [widget_clock_scene.flash(t / 100)[0] for t in range(1300)]
        self.assertTrue(max(lit) <= 1.0 and lit[200:640] == [0.0] * 440 and lit[850:1290] == [0.0] * 440)
        self.assertAlmostEqual(widget_clock_scene.flash(2.0)[1], widget_clock_scene.FLASH_EVERY_S - 2.0)
        self.assertGreaterEqual(widget_clock_scene.FLASH_EVERY_S, 6)

    def test_layers_for_each_state(self):
        for state, (_text, *sky) in widget_clock.weather.CONDITIONS.items():
            names = [n.scene.name for n in widget_clock_scene.layers((0.0,) * 12 + tuple(sky) + (0.0,) * 3)]
            want = {"fog": ["clock-fog"], "lightning": ["clock-bolt"], "lightning-rainy": ["clock-bolt", "clock-fall"]}.get(
                state, ["clock-fall"] if state in ("rainy", "pouring", "snowy", "snowy-rainy", "hail") else [])
            self.assertEqual(names, want, state)


@needs_gtk
class OrderTest(unittest.TestCase):
    """Milyen sorrendben készülnek a képek, és mi vár a nagy mozgások alatt."""

    def setUp(self):
        s = self.studio = widget_scene.Studio.__new__(widget_scene.Studio)
        s._cond, s._jobs, s._seq, s._quiet, s._stop = threading.Condition(), {}, 0, False, False
        for key, rank in (("nagy", widget_scene.BIG), ("szomszéd", widget_scene.NEAR), ("eső", widget_scene.MOVING), ("látszó", widget_scene.SEEN)):
            s.request(key, "kérés", None, rank)

    def drain(self):
        out = []
        while (key := self.studio._next()) is not None:
            out.append(key)
            self.studio.cancel(key)
        return out

    def test_what_is_seen_comes_first(self):
        self.assertEqual(self.drain(), ["látszó", "eső", "szomszéd", "nagy"])

    def test_big_motion_holds_back_the_rest(self):
        self.studio.quiet(True)
        self.assertEqual(self.drain(), ["látszó", "eső"])
        self.assertFalse(self.studio.busy())
        self.studio.quiet(False)
        self.assertEqual(self.drain(), ["szomszéd", "nagy"])

    def test_a_tap_hurries_the_big_picture(self):
        self.assertTrue(self.studio.hurry("nagy"))
        self.assertFalse(self.studio.hurry("nincs"))
        self.assertEqual(self.drain()[:2], ["nagy", "látszó"])

    def test_withdrawn_or_replaced_picture_stops_between_two_strips(self):
        seq = self.studio._jobs["nagy"][1]
        self.assertTrue(self.studio.cancel("nagy"))
        self.assertFalse(self.studio.cancel("nagy"))
        with self.assertRaises(widget_scene.Stale):
            self.studio._between(None, "nagy", seq, widget_scene.BIG)

    def test_urgent_ones_get_in_between_two_strips(self):
        self.studio._one = lambda _gl, key: (made.append(key), self.studio.cancel(key))
        made = []
        self.assertTrue(self.studio._between(None, "szomszéd", self.studio._jobs["szomszéd"][1], widget_scene.NEAR))
        self.assertEqual(made, ["látszó", "eső"])


@needs_gtk
class MotionTest(unittest.TestCase):
    def setUp(self):
        self.studio, self.free, self.timers = mock.Mock(), True, []
        glib = mock.patch.object(widget_motion.GLib, "timeout_add", side_effect=lambda ms, fn: self.timers.append((ms, fn)) or len(self.timers))
        glib.start()
        self.addCleanup(glib.stop)
        self.host, self.failed = mock.Mock(), mock.Mock()
        self.motion = widget_motion.Motion(self.host, ("a", "motion"), lambda make=True: self.studio, lambda: self.free, self.failed)
        self.rain = widget_motion.Layer(widget_clock_scene.FALL, fps=20)

    def fire(self):
        self.timers.pop(0)[1]()

    def test_each_drawn_frame_asks_for_the_next(self):
        self.motion.set([self.rain], (1.0,), (100, 50), 1.0)
        self.motion.draw(mock.Mock(), None)
        self.fire()
        key, job, done, rank = self.studio.request.call_args.args
        self.assertEqual(rank, widget_scene.MOVING)
        self.assertEqual((key, job.width, job.height, job.scene.name), (("a", "motion", "clock-fall"), 100, 50, "clock-fall"))
        self.assertEqual(self.timers, [])                        # amíg nincs kész, nem kér többet
        done("kép")
        self.assertEqual(self.timers, [])                        # és amíg ki nem rajzolták, akkor sem
        snap = mock.Mock()
        self.motion.draw(snap, None)
        snap.append_texture.assert_called_once()
        self.assertTrue(0 < self.timers[0][0] <= 50)

    def test_stands_while_not_free(self):
        self.motion.set([self.rain], (1.0,), (100, 50), 1.0)
        self.free = False
        self.motion.draw(mock.Mock(), None)
        self.assertEqual(self.timers, [])
        self.free = True
        self.motion.draw(mock.Mock(), None)
        self.free = False
        self.fire()                                              # közben megindult a rendezés
        self.assertEqual((self.studio.request.call_count, self.timers), (0, []))

    def test_goes_on_where_it_stopped(self):
        """Mozgás közben áll a csapadék; utána onnan megy tovább, takarásból előkerülve viszont ott tart, ahol járna."""
        with mock.patch.object(widget_motion.time, "monotonic", side_effect=lambda: self.now):
            self.now = 100.0
            self.motion.set([self.rain], (1.0,), (100, 50), 1.0)
            self.free = False
            self.motion.draw(mock.Mock(), None)
            self.now = 130.0
            self.assertEqual(self.motion._time(self.now), 100.0)
            self.free = True
            self.assertEqual(self.motion._time(self.now), 100.0)
            self.assertEqual(self.motion._time(131.0), 101.0)
            self.free = False
            self.motion.rest()
            self.now, self.free = 140.0, True
            self.motion.catch_up()
            self.assertEqual(self.motion._time(self.now), 110.0)

    def test_layers_of_all_widgets_step_together(self):
        for now in (10.0, 10.01, 10.049):
            self.assertAlmostEqual(widget_motion.beat_after(now, 0.05), 10.05)
        self.assertAlmostEqual(widget_motion.beat_after(10.051, 0.05), 10.10)
        self.assertAlmostEqual(widget_motion.beat_after(10.051, 0.10), 10.10)        # a fele ütem is ezekre esik

    def test_pause_leaves_nothing_behind(self):
        self.motion.set([self.rain], (1.0,), (100, 50), 1.0)
        self.motion.draw(mock.Mock(), None)
        self.fire()
        self.assertFalse(self.motion.ready())
        self.studio.request.call_args.args[2](mock.Mock(get_width=lambda: 100, get_height=lambda: 50))
        self.motion.draw(mock.Mock(), None)
        with mock.patch.object(widget_motion.GLib, "source_remove") as remove:
            self.motion.pause()
        remove.assert_called_once()
        self.assertEqual((self.motion.bytes(), self.motion.ready(), self.motion._src), (20000, True, 0))     # a kép marad

    def test_removed_and_broken_layer(self):
        self.motion.set([self.rain], (1.0,), (100, 50), 1.0)
        self.motion.draw(mock.Mock(), None)
        self.fire()
        done = self.studio.request.call_args.args[2]
        self.motion.set([], (1.0,), (100, 50), 1.0)
        self.studio.cancel.assert_called_with(("a", "motion", "clock-fall"))
        done(None)
        self.failed.assert_not_called()
        self.motion.set([self.rain], (1.0,), (100, 50), 1.0)
        self.motion.draw(mock.Mock(), None)
        self.timers = self.timers[-1:]
        self.fire()
        self.studio.request.call_args.args[2](None)
        self.failed.assert_called_once()

    def test_lightning_draws_only_while_it_flashes(self):
        bolt = widget_motion.Layer(widget_clock_scene.BOLT, fps=20, pulse=lambda t: (0.0, 4.0))
        self.motion.set([bolt], (1.0,), (100, 50), 1.0)
        self.studio.request.call_args.args[2]("kép")             # a képe egyszer készül el
        snap = mock.Mock()
        self.motion.draw(snap, None)
        snap.append_texture.assert_not_called()
        self.fire()
        self.motion.draw(snap, None)
        self.assertEqual((self.studio.request.call_count, 3900 < self.timers[-1][0] <= 4000), (1, True))

    def test_pulse_layer_does_not_block_ready_or_fade_in(self):
        bolt = widget_motion.Layer(widget_clock_scene.BOLT, fps=20, pulse=lambda t: (0.7, 0.0))
        self.motion.set([bolt], (1.0,), (100, 50), 1.0)
        self.assertTrue(self.motion.ready())
        snap = mock.Mock()
        self.motion.draw(snap, None)
        self.studio.request.call_args.args[2]("villám")
        self.motion.draw(snap, None)
        snap.push_opacity.assert_called_once_with(0.7)

    def test_late_continuous_layer_fades_in_instead_of_popping(self):
        frames = SimpleNamespace(now=10.0, fns=[], add=lambda fn: frames.fns.append(fn),
                                 drop=lambda fn: frames.fns.remove(fn) if fn in frames.fns else None)
        motion = widget_motion.Motion(self.host, ("a", "motion"), lambda make=True: self.studio, lambda: True, self.failed, frames)
        fog = widget_motion.Layer(widget_clock_scene.FOG, fps=10, scale=0.5)
        motion.set([fog], (1.0,), (100, 50), 1.0)
        motion.prime(widget_scene.SEEN, missing=True)
        done = self.studio.request.call_args.args[2]
        self.assertEqual(self.studio.request.call_args.args[3], widget_scene.SEEN)
        snap = mock.Mock()
        motion.draw(snap, None)                                  # még hiányzó réteggel rajzoltunk
        snap.append_texture.assert_not_called()
        done("köd")
        self.assertIn(motion._on_fade, frames.fns)
        motion.draw(snap, None)                                  # az első kockán még 0, nem ugrik rá
        snap.append_texture.assert_not_called()
        motion._on_fade(10.0)                                    # indul az átúszás
        frames.now = 10.0 + widget_motion.FADE_S / 2
        motion.draw(snap, None)
        self.assertAlmostEqual(snap.push_opacity.call_args.args[0], 0.875, places=3)
        snap.append_texture.assert_called_once()
        self.assertFalse(motion._on_fade(10.0 + widget_motion.FADE_S))
        snap.reset_mock()
        motion.draw(snap, None)
        snap.push_opacity.assert_not_called()                    # kész: teljes erővel rajzolódik
        snap.append_texture.assert_called_once()


class Tex(str):
    """Egy kész kép helyett a neve."""
    __slots__ = ()

    def get_width(self):
        return 200

    def get_height(self):
        return 100


@needs_gtk
class LayerSyncTest(unittest.TestCase):
    """Hiányzó, késő és hibás rétegek; kártya-átúszás és részletablak-nyitás időkorláttal."""

    def make_board(self):
        studio = mock.Mock(gpu=True)
        studio.hurry.return_value = False
        frames = SimpleNamespace(now=1.0, fns=[], add=lambda fn: frames.fns.append(fn) if fn not in frames.fns else None,
                                 drop=lambda fn: frames.fns.remove(fn) if fn in frames.fns else None)
        return SimpleNamespace(studio=lambda make=True: studio, frames=frames, animated=lambda: True,
                               later=mock.Mock(), k=1.0, space=lambda: (1280, 664), now=lambda: None,
                               version=1, home=lambda: {"ok": 1}, widget_failed=mock.Mock(),
                               close_window=mock.Mock(), touch=mock.Mock(), pace=lambda front=False: 1.0,
                               _studio=studio)

    def test_card_weather_switch_holds_new_layer_and_fades_with_sky(self):
        board, owner = self.make_board(), mock.Mock()
        pic = widget_base.Picture(owner, ("c", False), board, lambda: 1.0, mock.Mock(), mock.Mock())
        fog = widget_motion.Layer(widget_clock_scene.FOG, fps=10, scale=0.5)
        pic.request(widget_clock_scene.SCENE, (200, 100), 1.0, (0.0,) * 19, rank=widget_scene.SEEN)
        board._studio.request.call_args.args[2](Tex("derült"))
        board._studio.request.reset_mock()
        # Átvált ködösre: a réteg is SEEN elsőbbséggel készül, de nem ugrik rá a régi derült képre
        pic.request(widget_clock_scene.SCENE, (200, 100), 1.0, (0.0,) * 19, blend=1.5, layers=[fog], rank=widget_scene.SEEN)
        calls = {c.args[0]: (c.args[2], c.args[3] if len(c.args) > 3 else widget_scene.SEEN) for c in board._studio.request.call_args_list}
        self.assertEqual(calls[("c", False, "motion", "clock-fog")][1], widget_scene.SEEN)
        self.assertEqual(calls[("c", False)][1], widget_scene.SEEN)
        calls[("c", False, "motion", "clock-fog")][0]("köd")
        self.assertFalse(pic.layers_ready())
        snap = mock.Mock()
        pic.draw(snap, None)
        self.assertEqual([c.args[0] for c in snap.append_texture.call_args_list], ["derült"])
        # Megérkezik az új alapkép: együtt úszik át a köddel
        calls[("c", False)][0](Tex("köd-alap"))
        self.assertTrue(pic.layers_ready())
        pic._on_fade(1.0)
        board.frames.now = 1.75
        snap.reset_mock()
        pic.draw(snap, None)
        self.assertAlmostEqual(snap.push_opacity.call_args.args[0], pic.light(), places=4)
        self.assertEqual(snap.append_texture.call_args_list[-1].args[0], "köd")
        # Ha már látszó ködnél jön egy új alapkép átúszással (pl. élesítés), a köd nem tűnik el
        pic._on_fade(3.0)
        board._studio.request.reset_mock()
        pic.request(widget_clock_scene.SCENE, (200, 100), 1.0, (0.0,) * 19, blend=0.25, layers=[fog], rank=widget_scene.SEEN)
        board._studio.request.call_args.args[2](Tex("köd-alap-2"))
        pic._on_fade(3.0)
        board.frames.now = 3.0
        snap.reset_mock()
        pic.draw(snap, None)
        snap.push_opacity.assert_not_called()
        self.assertEqual(snap.append_texture.call_args_list[-1].args[0], "köd")

    def test_sheet_waits_for_layers_and_hurry_keeps_inflight_work(self):
        board = self.make_board()
        card = SimpleNamespace(key=("clock", False), board=board, item=SimpleNamespace(kind="clock"),
                               create_pango_layout=lambda _t: None)
        fog = widget_motion.Layer(widget_clock_scene.FOG, fps=10, scale=0.5)
        view = SimpleNamespace(WIDTH=1000, height=lambda: 560, scene=widget_clock_scene.SCENE,
                               update=lambda _s, _n: True,
                               paint=lambda _w, _k, _n, mv: ((0.0,) * 19, (), [fog] if mv else (), 0.0, lambda _s: None))
        sheet = widget_window.Sheet(card, view)
        sheet.hurry()
        calls = {c.args[0]: (c.args[2], c.args[3] if len(c.args) > 3 else widget_scene.SEEN) for c in board._studio.request.call_args_list}
        self.assertIn(("clock", False, "window", "coarse"), calls)
        self.assertEqual(calls[("clock", False, "window", "motion", "clock-fog")][1], widget_scene.SEEN)
        # Második hurry (ujj felengedése) nem dobja el a készülő képeket
        board._studio.cancel.reset_mock()
        sheet.hurry()
        board._studio.cancel.assert_not_called()
        # A durva alapkép kész, de a köd még hiányzik -> még nem nyitható
        calls[("clock", False, "window", "coarse")][0]("durva")
        self.assertTrue(sheet.has_picture())
        self.assertFalse(sheet.ready())
        # Megérkezik a köd -> nyitható
        calls[("clock", False, "window", "motion", "clock-fog")][0]("köd")
        self.assertTrue(sheet.ready())

    def test_broken_layer_falls_back_to_static_before_open(self):
        board = self.make_board()
        card = SimpleNamespace(key=("clock", False), board=board, item=SimpleNamespace(kind="clock"),
                               create_pango_layout=lambda _t: None)
        fog = widget_motion.Layer(widget_clock_scene.FOG, fps=10, scale=0.5)
        seen_moving = []
        view = SimpleNamespace(WIDTH=1000, height=lambda: 560, scene=widget_clock_scene.SCENE,
                               update=lambda _s, _n: True,
                               paint=lambda _w, _k, _n, mv: (seen_moving.append(mv) or (0.0,) * 19, (), [fog] if mv else (), 0.0, lambda _s: None))
        sheet = widget_window.Sheet(card, view)
        sheet.window = SimpleNamespace(start=None, written=False, busy=lambda: True, redraw=mock.Mock(), queue_allocate=mock.Mock())
        sheet.hurry()
        calls = {c.args[0]: c.args[2] for c in board._studio.request.call_args_list}
        calls[("clock", False, "window", "coarse")]("durva-mozgo")
        board._studio.request.reset_mock()
        # A köd réteg elromlik: eldobja a köd nélküli durva képet, és álló képet kér
        calls[("clock", False, "window", "motion", "clock-fog")](None)
        self.assertEqual(seen_moving, [True, False])
        self.assertIsNone(sheet.image.texture)
        self.assertFalse(sheet.image.moving())
        fallback = {c.args[0]: c.args[2] for c in board._studio.request.call_args_list}
        fallback[("clock", False, "window", "coarse")]("allo-kodos")
        self.assertTrue(sheet.ready())

    def test_window_starts_without_layer_after_timeout(self):
        timers, removed = [], []
        sheet = SimpleNamespace(
            has_picture=lambda: True,
            image=SimpleNamespace(layers_ready=lambda: False),
            place=(100, 50, 1000, 560), k=1.0,
        )
        win = widget_window.Window.__new__(widget_window.Window)
        win.sheet, win.start, win._waited, win._wait_src = sheet, None, False, 0
        win.queue_allocate = mock.Mock()
        with mock.patch.object(widget_window.GLib, "timeout_add",
                               side_effect=lambda ms, fn: timers.append((ms, fn)) or len(timers)), \
             mock.patch.object(widget_window.GLib, "source_remove", side_effect=removed.append):
            self.assertFalse(win._can_start())
            win._arm_wait()
            self.assertEqual(len(timers), 1)
            self.assertEqual(timers[0][0], round(widget_window.LAYER_WAIT_S * 1000))
            timers[0][1]()                                       # lejárt a 0,1 mp
            self.assertTrue(win._can_start())
            win.queue_allocate.assert_called_once()
            # Ha idő előtt megjön a réteg, a várakozás időzítője törlődik
            win._waited, win._wait_src = False, 0
            win._arm_wait()
            win._drop_wait()
            self.assertEqual((win._wait_src, removed), (0, [2]))


@needs_gtk
class DetailTest(unittest.TestCase):
    CET = datetime.timezone(datetime.timedelta(hours=1))
    NOW = datetime.datetime(2026, 12, 25, 10, 20, tzinfo=CET)

    def snap(self, forecast, features=3, **attrs):
        a = {"temperature": -1.0, "temperature_unit": "°C", "supported_features": features, **attrs}
        return {"weather": {"source": "weather.a", "name": "Falu", "state": {"state": "snowy", "attributes": a}, "lost": None,
                            "forecast": forecast}, "temps": {"unit": "°C", "outside": None, "items": {}}}

    def view(self):
        card = mock.Mock()
        card.place.return_value = (47.5, 19.0)
        return widget_clock_detail.View(card)

    def forecast(self, **kw):
        import _fake_ha
        return {k: _fake_ha.forecast(k, self.NOW, **kw) for k in ("hourly", "daily")}

    def test_everything_known(self):
        v = self.view()
        self.assertTrue(v.update(self.snap(self.forecast(), apparent_temperature=-4, humidity=82, wind_speed=14, wind_speed_unit="km/h"), self.NOW))
        self.assertEqual((len(v.hourly), len(v.daily), v.daily[0], v.height()), (12, 5, ("ma", "1°  −7°", "Havazás"), 560))
        self.assertEqual(v.today, "Hőérzet −4°, ma 1° / −7°")
        self.assertRegex(v.foot, r"^Szél 14 km/h, pára 82%, csapadék esélye 70%, napkelte 7:\d\d, napnyugta 15:\d\d, (telihold|fogyó hold)$")
        self.assertFalse(v.update(self.snap(self.forecast(), apparent_temperature=-4, humidity=82, wind_speed=14, wind_speed_unit="km/h"), self.NOW))

    def test_missing_data_leaves_no_gap(self):
        v = self.view()
        v.update(self.snap({}, features=0), self.NOW)
        self.assertEqual((v.hourly, v.daily, v.today, v.height()), ((), (), "", 300))
        self.assertTrue(v.foot.startswith("Napkelte "))
        v.update(self.snap({"daily": self.forecast(extra=False)["daily"]}, features=1), self.NOW)
        self.assertEqual((v.hourly, len(v.daily), v.today, v.height()), ((), 5, "Ma 1° / −7°", 430))

    def test_waiting_and_giving_up(self):
        v = self.view()
        v.update(self.snap({"hourly": None, "daily": None}), self.NOW)
        self.assertEqual((v.hourly, v.daily, v.height()), (None, None, 560))
        v._since = time.monotonic() - widget_clock_detail.WAIT_S        # ennyi ideje van nyitva
        self.assertTrue(v.update(self.snap({"hourly": None, "daily": None}), self.NOW))
        self.assertEqual((v.hourly, v.daily, v.height()), ((), (), 300))

    def test_nothing_to_show(self):
        snap = self.snap({})
        snap["weather"]["state"]["state"] = "unavailable"
        self.assertIsNone(self.view().update(snap, self.NOW))

    def test_texts_fit_at_every_size(self):
        window = Holder()
        for w, h, k in ((1280, 664, 0.9), (1920, 996, 1.8)):
            for state, forecast, features in (("snowy", self.forecast(temp=-20.0), 3), ("exceptional", {}, 0)):
                v, snap = self.view(), self.snap(forecast, features, apparent_temperature=-28, humidity=100, wind_speed=128, wind_speed_unit="km/h")
                snap["weather"]["state"]["state"] = state
                snap["weather"]["state"]["attributes"]["temperature"] = -20.0
                snap["weather"]["name"] = "Egy nagyon hosszú nevű időjárás-forrás a hegyekből"
                v.update(snap, self.NOW)
                window.place, scale = widget_window.fit(w, h, v.WIDTH, v.height(), k)
                self.assertTrue(window.place[0] > 0 and window.place[1] > 0 and scale <= k)
                shown = []
                with mock.patch.object(widget_clock_detail, "text_shade", side_effect=lambda lines, *_a, out=shown: out.extend(lines)):
                    v.paint(window, scale, self.NOW, True)
                places = boxes(shown, scale)
                for i, a in enumerate(places):
                    self.assertTrue(min(a[0], a[1], v.WIDTH - a[2], v.height() - a[3]) > 8, (k, state, i))
                    for b in places[i + 1:]:
                        self.assertGreater(gap(a, b), 1.5, (k, state, shown[i][0].layout.get_text()))


if __name__ == "__main__":
    unittest.main()
