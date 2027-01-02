#!/usr/bin/env python3
"""A widgetek két elrendezése (4 sor: az appok a Kezdőlapon, 5 sor: az alsó sávon): átszámolás, követés, mentés.

A próbához használt widgetfajták csak itt léteznek. A véletlenszerű próba külön is futtatható, több elrendezéssel:
  python3 tests/unit/test_widget_plans.py --random 20000
"""
import json
import os
import random
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helpers  # noqa: E402,F401  (elkülönített HOME)
import bar_dock  # noqa: E402
import widget_layout as W  # noqa: E402
import widget_list  # noqa: E402
import widget_pose  # noqa: E402

try:
    import widget_board
except (ImportError, ValueError) as e:       # nincs GTK 4 (Windows)
    widget_board, NO_GTK = None, f"nincs GTK 4: {e}"
else:
    NO_GTK = ""

HOME, BAR = W.ROWS, W.ROWS_BAR
LEAST = [(w, h) for w in range(1, 5) for h in range(1, 4)]
# Minden fajtának más a legkisebb mérete: így a fájlból visszaolvasva is ugyanaz marad
SPECS = {"clock": ((2, 1), (4, 2)), **{f"p{w}{h}": ((w, h), (min(8, w + 1), min(4, h + 1))) for w, h in LEAST}}


def item(name, x, y, w, h, least=(1, 1)):
    return W.Item(name, f"p{least[0]}{least[1]}", x, y, w, h, least)


def plans(rows, *pages, touched=True):
    """Egy felhasználó által berendezett `rows` soros elrendezés, a másik belőle számolva."""
    out = W.Plans(rows)
    out.view.pages = [list(p) for p in pages]
    if touched:
        out.rearranged()
    else:
        out._follow()
    return out


def fault(layout):
    """Mi a baj az elrendezéssel; üres, ha semmi: senki nem lóg ki, nem fed másikat, és nem kisebb a megengedettnél."""
    for n, page in enumerate(layout.pages):
        taken = 0
        for i in page:
            if not (0 <= i.x and i.x + i.w <= W.COLS and 0 <= i.y and i.y + i.h <= layout.rows):
                return f"kilóg: {n}. oldal {i}"
            if i.w < i.least[0] or i.h < i.least[1]:
                return f"túl kicsi: {n}. oldal {i}"
            cells = sum(1 << W.COLS * y + x for y in range(i.y, i.y + i.h) for x in range(i.x, i.x + i.w))
            if cells & taken:
                return f"átfed: {n}. oldal {i}"
            taken |= cells
    return ""


def ids(layout):
    return sorted(i.id for p in layout.pages for i in p)


def still(layout, was):
    """A `was` óta ugyanott van-e minden, ami megmaradt; az üres oldalak eltűnése nem mozgás."""
    now = layout.spots()
    keep = {k: v for k, v in was.items() if k in now}
    pages = {n: m for m, n in enumerate(sorted({v[0] for v in keep.values()}))}
    there = {n: m for m, n in enumerate(sorted({now[k][0] for k in keep}))}
    return all((pages[v[0]], *v[1:]) == (there[now[k][0]], *now[k][1:]) for k, v in keep.items())


def made_up(rnd, rows):
    """Egy felhasználói elrendezés: 1–5 oldal, minden megengedett méret, a majdnem üres oldaltól a teliig."""
    pages, n = [], 0
    for _ in range(rnd.randint(1, W.MAX_PAGES)):
        page, tries = [], rnd.choice((1, 2, 4, 8, 20, 60))
        big = rnd.random() < 0.5
        for _ in range(tries):
            least = rnd.choice(LEAST) if big else (rnd.randint(1, 2), 1)
            w, h = rnd.randint(least[0], 8 if big else 3), rnd.randint(least[1], rows if big else 2)
            at = W.nearest(page, item(f"w-{n}", rnd.randint(0, 8 - w), rnd.randint(0, rows - h), w, h, least), rows=rows)
            if at is not None:
                page.append(at)
                n += 1
        pages.append(page)
    return pages


def random_trip(rnd):
    """Oda-vissza váltás egy előállított elrendezésen, közben felvétel, levétel, méretezés. (hiba, leghosszabb váltás mp)"""
    start = rnd.choice((HOME, BAR))
    away = HOME + BAR - start
    out = plans(start, *made_up(rnd, start))
    original, worst = out.view.spots(), 0.0

    def timed(fn, *args):
        nonlocal worst
        t0 = time.perf_counter()
        got = fn(*args)
        worst = max(worst, time.perf_counter() - t0)
        return got
    timed(W.derive, out.view.pages, away)
    for act in (None, *rnd.choices(("fel", "le", "méret", "váltás"), k=rnd.randint(0, 6))):
        if act is None:
            timed(out.show, away)
            if (start, away) == (HOME, BAR) and out.view.spots() != original:
                return "négyről ötre valami elmozdult", worst
            if (start, away) == (BAR, HOME) and any(
                    out.view.find(k)[1].h != v[4] or out.view.spots()[k][1:] != v[1:] for k, v in original.items() if v[2] + v[4] <= HOME):
                return "ötről négyre elmozdult, ami belefér", worst
        before, was = ids(out.view), {n: out.at[n].spots() for n in out.at}
        everyone = [i for p in out.view.pages for i in p]
        if act == "fel":
            kind, page = rnd.choice(list(SPECS)), rnd.randrange(len(out.view.pages))
            full = sum(map(bool, out.view.pages))
            new = timed(out.add, page, kind, SPECS[kind])
            if full > W.MAX_PAGES and new is not None:
                return "több mint öt oldalnál is fel lehetett tenni", worst
            if ids(out.view) != sorted([*before, *([new.id] if new else [])]):
                return "felvételkor más is változott", worst
        elif act == "le" and everyone:
            gone = rnd.choice(everyone)
            timed(out.remove, gone.id)
            if ids(out.view) != sorted(set(before) - {gone.id}):
                return "levételkor más is változott", worst
        elif act == "méret" and everyone and out.rows == away:
            one = rnd.choice(everyone)
            n, _ = out.view.find(one.id)
            size = W.replace(one, w=rnd.randint(one.least[0], 8), h=rnd.randint(one.least[1], away))
            solved = W.solve(out.view.pages[n], size, away)
            if solved is not None:
                out.view.pages[n] = solved
                timed(out.rearranged)
                if not still(out.other, was[start]):
                    return "a méretezés a másik elrendezést is megváltoztatta", worst
        elif act == "váltás":
            timed(out.show, HOME + BAR - out.rows)
            if not all(still(out.at[n], was[n]) and len(out.at[n].spots()) == len(was[n]) for n in was):
                return "maga a váltás írt át valamit", worst
        for layout in out.at.values():
            if fault(layout):
                return f"{layout.rows} sor: {fault(layout)}", worst
        if ids(out.view) != ids(out.other):
            return "a két elrendezésben nem ugyanazok a widgetek vannak", worst
    out.show(start)
    if not still(out.view, original):
        return "visszaváltáskor az érintetlen elrendezés nem a régi", worst
    again = W.Plans.parse(json.loads(json.dumps(out.dump())), SPECS, start)
    out.view.prune()
    if (again.view.spots(), again.other.spots()) != (out.view.spots(), out.other.spots()):
        return "a fájlból visszaolvasva más", worst
    return "", worst


def random_trips(count, seed=76):
    """(hibák, a leghosszabb egyetlen lépés mp-ben)"""
    faults, worst = [], 0.0
    for n in range(count):
        bad, took = random_trip(random.Random(f"{seed}-{n}"))
        worst = max(worst, took)
        if bad:
            faults.append((n, bad))
    return faults, worst


class RandomTest(unittest.TestCase):
    def test_nothing_is_ever_lost(self):
        faults, worst = random_trips(2500)
        self.assertEqual(faults, [])
        self.assertLess(worst, 0.5)         # lassú, terhelt gépen se legyen vaklárma; a Pi-n mért határ 50 ms


class DeriveTest(unittest.TestCase):
    def home(self, *pages):
        """Az ötsoros oldalak négy sorban."""
        out = plans(BAR, *pages)
        out.show(HOME)
        self.assertEqual(fault(out.view), "")
        self.assertEqual(ids(out.view), ids(out.other))
        return out.view.spots()

    def test_four_to_five_moves_nothing(self):
        out = plans(HOME, [item("a", 0, 0, 4, 4), item("b", 4, 2, 4, 2)], [item("c", 7, 3, 1, 1)])
        was = out.view.spots()
        out.show(BAR)
        self.assertEqual(out.view.spots(), was)

    def test_what_fits_stays(self):
        self.assertEqual(self.home([item("a", 0, 0, 4, 2), item("b", 4, 2, 4, 2)]), {"a": (0, 0, 0, 4, 2), "b": (0, 4, 2, 4, 2)})

    def test_what_hangs_out_goes_to_the_nearest_free_place(self):
        self.assertEqual(self.home([item("a", 2, 3, 4, 2)])["a"], (0, 2, 2, 4, 2))
        got = self.home([item("a", 0, 0, 4, 4), item("b", 0, 4, 2, 1)])
        self.assertEqual(got, {"a": (0, 0, 0, 4, 4), "b": (0, 4, 3, 2, 1)})

    def test_then_it_shrinks_but_not_below_its_least_size(self):
        full = [item("a", 0, 0, 8, 3), item("b", 0, 3, 8, 2, (2, 1))]
        self.assertEqual(self.home(full)["b"], (0, 0, 3, 8, 1))
        full[1] = item("b", 0, 3, 8, 2, (2, 2))
        self.assertEqual(self.home(full)["b"], (1, 0, 2, 8, 2))        # két sor alá nem mehet: új oldal, a saját méretében

    def test_full_height_widget_stays_in_its_columns(self):
        self.assertEqual(self.home([item("a", 3, 0, 2, 5), item("b", 0, 3, 3, 2), item("c", 5, 3, 3, 2)]),
                         {"a": (0, 3, 0, 2, 4), "b": (0, 0, 2, 3, 2), "c": (0, 5, 2, 3, 2)})

    def test_then_the_next_page_with_room(self):
        full = item("a", 0, 0, 8, 4)
        got = self.home([full, item("b", 0, 4, 2, 1)], [item("c", 0, 0, 8, 4)], [item("d", 4, 0, 4, 4)])
        self.assertEqual(got["b"], (2, 0, 3, 2, 1))
        self.assertEqual((got["a"], got["c"], got["d"]), ((0, 0, 0, 8, 4), (1, 0, 0, 8, 4), (2, 4, 0, 4, 4)))

    def test_each_page_keeps_its_own_before_strangers_come(self):
        """Az első oldalról kiszoruló nem veheti el a második oldal saját kilógójának a helyét."""
        got = self.home([item("a", 0, 0, 8, 4), item("b", 0, 4, 2, 1)], [item("c", 2, 0, 6, 4), item("d", 0, 3, 2, 2, (2, 2)),
                                                                        item("e", 0, 0, 2, 2)])
        self.assertEqual((got["d"], got["e"]), ((1, 0, 2, 2, 2), (1, 0, 0, 2, 2)))
        self.assertEqual(got["b"][0], 2)

    def test_sixth_page_only_when_all_are_full(self):
        pages = [[item(f"a{n}", 0, 0, 8, 4, (4, 3)), item(f"b{n}", 0, 4, 8, 1)] for n in range(W.MAX_PAGES)]
        got = self.home(*pages)
        self.assertEqual({v[0] for k, v in got.items() if k[0] == "b"}, {W.MAX_PAGES, W.MAX_PAGES + 1})    # oldalanként négy fér
        pages[1] = [item("c", 0, 0, 1, 1)]
        got = self.home(*pages)
        self.assertLess(max(v[0] for v in got.values()), W.MAX_PAGES)            # a korábbi, félig üres oldal is jó

    def test_empty_single_and_smallest(self):
        for rows in (HOME, BAR):
            out = plans(rows, [])
            out.show(HOME + BAR - rows)
            self.assertEqual((out.view.pages, out.view.empty()), ([[]], True))
        self.assertEqual(self.home([item("a", 5, 4, 1, 1)]), {"a": (0, 5, 3, 1, 1)})
        tiny = [item(f"m{x}-{y}", x, y, 1, 1) for y in range(BAR) for x in range(W.COLS)]
        got = self.home(tiny)
        self.assertEqual(sum(v[0] == 0 for v in got.values()), 32)
        self.assertEqual(sum(v[0] == 1 for v in got.values()), 8)


class FollowTest(unittest.TestCase):
    """Mikor melyik elrendezés az igazi."""

    def test_untouched_follows_the_other(self):
        out = plans(HOME, [item("a", 0, 0, 2, 2)])
        out.view.pages = [[item("a", 5, 1, 3, 2)]]
        out.rearranged()
        out.show(BAR)
        self.assertEqual(out.view.spots()["a"], (0, 5, 1, 3, 2))

    def test_once_rearranged_it_stays(self):
        out = plans(HOME, [item("a", 0, 0, 2, 2)])
        out.show(BAR)
        out.view.pages = [[item("a", 6, 3, 2, 2)]]
        out.rearranged()
        out.show(HOME)
        self.assertEqual(out.view.spots()["a"], (0, 0, 0, 2, 2))
        out.view.pages = [[item("a", 3, 0, 2, 2)]]
        out.rearranged()
        out.show(BAR)
        self.assertEqual(out.view.spots()["a"], (0, 6, 3, 2, 2))

    def test_the_default_belongs_to_nobody(self):
        """Az alaphelyzethez senki nem nyúlt: amelyiket először átrendezik, az lesz az igazi."""
        out = W.Plans.fresh(widget_list.DEFAULT, SPECS, HOME)
        self.assertEqual((out.touched, out.base), (set(), HOME))
        out.show(BAR)
        out.view.pages = [[W.replace(out.view.pages[0][0], x=4, y=0)]]
        out.rearranged()
        out.show(HOME)
        self.assertEqual(out.view.spots()["clock-1"], (0, 4, 0, 4, 2))

    def test_add_and_remove_are_common(self):
        for start in (HOME, BAR):
            for first in (start, HOME + BAR - start):
                out = plans(start, [item("a", 0, 0, 8, 2)], [item("b", 0, 0, 8, 4)])
                out.show(first)
                was = out.other.spots()
                new = out.add(0, "clock", SPECS["clock"])
                self.assertEqual(out.view.spots()[new.id][0], 0)
                self.assertEqual(out.other.spots()[new.id][0], 0)
                self.assertTrue(still(out.other, was))
                out.remove("a")
                out.remove("b")
                self.assertEqual(ids(out.view), [new.id])
                self.assertEqual(ids(out.other), [new.id])
                self.assertEqual(len(out.other.pages), 1)

    def test_new_widget_on_a_new_page(self):
        out = plans(HOME, [item("a", 0, 0, 2, 2)])
        out.show(BAR)
        out.view.pages[0] = [item("a", 1, 3, 2, 2)]
        out.rearranged()
        page = out.view.empty_page()
        new = out.add(page, "clock", SPECS["clock"])
        self.assertEqual((out.view.spots()[new.id][0], out.other.spots()[new.id][0]), (1, 1))

    def test_no_new_widget_while_there_are_too_many_pages(self):
        pages = [[item(f"a{n}", 0, 0, 8, 4, (4, 3)), item(f"b{n}", 0, 4, 4, 1, (4, 1))] for n in range(W.MAX_PAGES)]
        out = plans(BAR, *pages)
        out.show(HOME)
        self.assertEqual(len(out.view.pages), W.MAX_PAGES + 1)
        self.assertIsNone(out.add(W.MAX_PAGES, "clock", SPECS["clock"]))
        self.assertIsNone(out.view.empty_page())
        for i in list(out.view.pages[-1]):
            out.remove(i.id)
        out.view.prune()
        self.assertIsNone(out.add(0, "clock", SPECS["clock"]))          # öt oldal van, de ez tele van
        out.remove("a0")
        self.assertIsNotNone(out.add(0, "clock", SPECS["clock"]))

    def test_settings_are_common(self):
        out = plans(HOME, [item("a", 0, 0, 2, 2)])
        self.assertTrue(out.keep("a", {"város": "Próba"}))
        self.assertFalse(out.keep("nincs", {}))
        for layout in out.at.values():
            self.assertEqual(layout.find("a")[1].settings, {"város": "Próba"})
        self.assertEqual(W.Plans.parse(out.dump(), SPECS, BAR).view.find("a")[1].settings, {"város": "Próba"})

    def test_same_page_after_the_switch(self):
        out = plans(HOME, [item("a", 0, 0, 2, 2)], [item("b", 0, 0, 2, 2), item("c", 2, 0, 2, 2)], [item("d", 0, 0, 1, 1)])
        self.assertEqual(out.show(BAR, 1), 1)
        out.view.pages = [[out.view.pages[1][0], out.view.pages[0][0], out.view.pages[1][1]], [out.view.pages[2][0]]]
        out.view.pages[0] = [W.replace(i, x=2 * n) for n, i in enumerate(out.view.pages[0])]
        out.rearranged()
        self.assertEqual(out.show(HOME, 0), 1)          # a legtöbb közös widget a második oldalon van
        self.assertEqual(out.show(BAR, 2), 1)
        self.assertEqual(out.show(HOME, 1), 2)


class PictureTest(unittest.TestCase):
    def test_picture_fills_the_card_in_its_own_shape(self):
        for size, card in (((610, 224), (610, 214)), ((610, 214), (610, 224)), ((300, 300), (610, 224)), ((610, 224), (150, 400))):
            for focus in ((0.5, 0.3), (0.0, 1.0), (-2.0, 9.0)):
                x, y, w, h = widget_pose.fill(size, focus, *card)
                self.assertAlmostEqual(w / h, size[0] / size[1], places=6)
                self.assertTrue(x <= 1e-6 and y <= 1e-6 and x + w >= card[0] - 1e-6 and y + h >= card[1] - 1e-6)
        self.assertEqual(widget_pose.fill((610, 224), (0.5, 0.5), 610, 224), (0.0, 0.0, 610, 224))

    def test_only_rounding_counts_as_the_same_shape(self):
        self.assertTrue(widget_pose.alike((244, 90), (610, 224)))          # ugyanaz kisebb felbontásban
        self.assertFalse(widget_pose.alike((610, 224), (610, 214)))


@unittest.skipIf(NO_GTK, NO_GTK)
class SwitchTest(unittest.TestCase):
    """Mit tesz a tábla, amikor az appsor átköltözik; kijelző nélkül, a valódi döntésekkel."""

    def board(self, bar=True, alive=True, animated=True, layer=None, arranging=False):
        real = widget_board.Board

        class Fake:
            layout = real.layout
        for name in ("dock_moved", "_rows", "_on_screen", "_arrive", "_light_dock", "_switched", "_end_drag", "_lay"):
            setattr(Fake, name, getattr(real, name))
        out = Fake()
        out.app = types.SimpleNamespace(dock=types.SimpleNamespace(on=bar), dock_wrap=mock.Mock())
        out.plans = plans(BAR if bar else HOME, [item("a", 0, 0, 4, 2), item("b", 4, 3 if bar else 2, 4, 2)], [item("c", 0, 0, 2, 2)])
        out.saved = json.dumps(out.plans.dump())
        out.store, out.window, out._drag, out.arranging = mock.Mock(), None, None, arranging
        out.page, out.scroll, out.k, out._alive = 0, 0.0, 1.0, alive
        out._switch, out._dock_light, out._stretch, out._ghost = None, 1.0, False, mock.Mock()
        out._studio = mock.Mock()
        out._lay(1280, 600 if bar else 470)
        out.sight, out.animated = types.SimpleNamespace(layer=layer), lambda: animated
        out.get_width, out._room = lambda: 1280, lambda: (1280, 600 if out.app.dock.on else 470)
        out.cards = {i.id: types.SimpleNamespace(
            rect=(n * 1280 + 160 * i.x, 120 * i.y, 160 * i.w, 120 * i.h), goal=None, failed=False, active=n == 0, image=mock.Mock(),
            hold_still=mock.Mock(), refresh=mock.Mock()) for n, p in enumerate(out.layout.pages) for i in p}

        def aim():
            for n, page in enumerate(out.layout.pages):
                for i in page:
                    x, y, w, h = out._grid.rect(i.x, i.y, i.w, i.h)
                    out.cards[i.id].goal = (x + n * 1280, y, w, h)
        out._aim = mock.Mock(side_effect=aim)
        for name in ("_run", "_refresh", "_sync_active", "queue_allocate", "motion_changed", "close_window"):
            setattr(out, name, mock.Mock())
        return out

    def move(self, board, bar):
        board.app.dock.on = bar
        with mock.patch.object(widget_board.pth_event_log, "log_event"):
            board.dock_moved()

    def unchanged(self, board):
        board.store.save.assert_not_called()
        self.assertEqual(json.loads(board.saved)["touched"], board.plans.dump()["touched"])
        self.assertEqual(json.loads(board.saved)["pages"], board.plans.dump()["pages"])

    def test_cards_wait_for_their_new_pictures_and_start_together(self):
        board = self.board()
        old = {k: c.rect for k, c in board.cards.items()}
        board.cards["b"].image.settled.return_value = False
        self.move(board, False)
        self.assertEqual(board.plans.rows, HOME)
        self.assertEqual({k: c.rect for k, c in board.cards.items()}, old)              # még semmi nem mozdult
        for name in "ab":
            board.cards[name].hold_still.assert_called_once_with(True)
        board.cards["c"].hold_still.assert_not_called()                                 # a másik oldalon van
        board.app.dock_wrap.set_opacity.assert_called_once_with(0.0)                    # az appsor velük együtt tűnik elő
        now = time.monotonic()
        self.assertFalse(board._switched(now))
        board.cards["b"].image.settled.return_value = True
        self.assertTrue(board._switched(now))
        self.assertEqual([c.hold_still.call_args.args for c in board.cards.values()], [(False,)] * 3)
        self.unchanged(board)

    def test_waiting_has_an_end(self):
        board = self.board()
        board.cards["a"].image.settled.return_value = False
        self.move(board, False)
        self.assertFalse(board._switched(time.monotonic()))
        self.assertTrue(board._switched(time.monotonic() + widget_board.SWITCH_WAIT_S + 0.1))

    def test_without_any_picture_there_is_nothing_to_wait_for(self):
        board = self.board()
        board.cards["a"].image.texture = None
        board.cards["a"].image.settled.return_value = False
        self.move(board, False)
        self.assertTrue(board._switched(time.monotonic()))

    def test_behind_an_app_everything_is_ready_at_once(self):
        board = self.board(alive=False)
        for card in board.cards.values():
            card.active = False
        self.move(board, False)
        self.assertIsNone(board._switch)
        self.assertTrue(all(c.rect == c.goal for c in board.cards.values()))
        for name in "ab":
            board.cards[name].refresh.assert_called_once_with(widget_board.NEAR)        # mire előkerül, a képe is kész
        board.cards["c"].refresh.assert_not_called()
        self.unchanged(board)

    def test_a_layer_showing_home_is_redrawn(self):
        layer = mock.Mock()
        board = self.board(layer=layer)
        self.move(board, False)
        layer.renew.assert_called_once()
        self.assertTrue(all(c.rect == c.goal for c in board.cards.values()))

    def test_drag_ends_first(self):
        board = self.board(arranging=True)
        board._drag = {"what": "move", "card": board.cards["a"], "item": board.layout.find("a")[1],
                       "before": [list(p) for p in board.layout.pages], "spots": board.layout.spots()}
        board.layout.pages[0][0] = W.replace(board.layout.pages[0][0], x=0, y=3)
        self.move(board, False)
        self.assertEqual(board.plans.rows, BAR)                                         # az ujj alatt nem vált
        with mock.patch.object(widget_board.pth_event_log, "log_event"):
            board._end_drag()
        self.assertEqual(board.plans.rows, HOME)
        self.assertEqual(board.plans.at[BAR].spots()["a"], (0, 0, 3, 4, 2))             # a kész változás megmaradt
        board.store.save.assert_called_once()
        self.assertEqual(board.plans.touched, {BAR})
        board.app.dock_wrap.set_opacity.assert_not_called()                             # a helyén a tálca van

    def test_a_drag_back_to_its_place_is_not_a_change(self):
        board = self.board(arranging=True)
        board.plans.touched.clear()
        board._drag = {"what": "move", "card": board.cards["a"], "item": board.layout.find("a")[1],
                       "before": [list(p) for p in board.layout.pages], "spots": board.layout.spots()}
        board.layout.pages[0].reverse()
        board._end_drag()
        self.assertEqual(board.plans.touched, set())
        board.store.save.assert_not_called()

    def test_second_page_and_swipe(self):
        board = self.board()
        board.page, board.scroll = 1, 0.6
        board._drag = {"what": "page", "card": None, "from": 1.0}
        self.move(board, False)
        self.assertEqual((board.page, board.scroll, board._drag["from"]), (1, 0.6, 1.0))

    def test_closing_window_gives_way(self):
        for to, calls in ((0.0, 1), (1.0, 0)):
            board = self.board()
            board.window = types.SimpleNamespace(to=to)
            self.move(board, False)
            self.assertEqual(board.close_window.call_count, calls)

    def test_back_and_forth(self):
        board = self.board()
        for bar in (False, True) * 5:
            self.move(board, bar)
        self.assertEqual(board.plans.rows, BAR)
        self.unchanged(board)

    def test_row_count_follows_the_place_only(self):
        """A sáv újraindulása alatt marad, a tartalék sávnál 4 sor, induláskor a beállítás dönt."""
        for wanted, linked, mode, was, rows in ((True, False, "own", True, BAR), (True, False, "", True, BAR), (True, False, "waybar", True, HOME),
                                                (True, True, "own", False, BAR), (False, True, "own", True, HOME)):
            on = bar_dock.resolve_place(wanted, linked, mode, was)
            self.assertEqual(widget_board.Board._rows(types.SimpleNamespace(app=types.SimpleNamespace(dock=types.SimpleNamespace(on=on)))), rows)


OLD = {"version": 1, "pages": [[{"id": "clock-1", "type": "clock", "x": 4, "y": 2, "w": 4, "h": 2, "settings": {"q": 1}}],
                              [{"id": "x-1", "type": "ismeretlen", "x": 0, "y": 0, "w": 3, "h": 2},
                               {"id": "clock-2", "type": "clock", "x": 1, "y": 1, "w": 2, "h": 1}]]}


class FileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "widgets.json")
        self.log = mock.Mock()

    def load(self, rows=HOME, specs=SPECS):
        store = W.Store(self.path, self.log)
        out = store.load(specs, widget_list.DEFAULT, rows)
        store.flush(5)
        return out

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_old_file_belongs_to_where_the_apps_are(self):
        for rows, name in ((HOME, "home"), (BAR, "bar")):
            self.write(OLD)
            out = self.load(rows)
            want = {"clock-1": (0, 4, 2, 4, 2), "clock-2": (1, 1, 1, 2, 1)}
            self.assertEqual((out.rows, out.touched, out.base), (rows, {rows}, rows))
            self.assertEqual((out.view.spots(), out.other.spots()), (want, want))
            saved = self.read()                                         # rögtön átíródik
            self.assertEqual((saved["version"], saved["base"], saved["touched"]), (2, name, [name]))
            again = self.load(HOME + BAR - rows)                        # később már nem számít, hol vannak az appok
            self.assertEqual((again.touched, again.base), ({rows}, rows))
            self.assertEqual(again.at[HOME].find("clock-1")[1].settings, {"q": 1})
        self.log.assert_not_called()

    def test_loading_a_new_file_writes_nothing(self):
        self.write(OLD)
        self.load()
        was = os.stat(self.path).st_mtime_ns, self.read()
        for rows in (HOME, BAR):
            out = self.load(rows)
            out.show(HOME + BAR - rows)
        self.assertEqual((os.stat(self.path).st_mtime_ns, self.read()), was)

    def test_both_layouts_survive(self):
        out = plans(HOME, [item("a", 0, 0, 2, 2), item("b", 2, 0, 2, 2)], [item("c", 0, 0, 8, 4)])
        out.show(BAR)
        out.view.pages = [[item("c", 0, 0, 8, 5)], [item("b", 6, 3, 2, 2)], [item("a", 1, 1, 3, 4)]]
        out.rearranged()
        store = W.Store(self.path, self.log)
        store.save(out)
        store.flush(5)
        for rows in (HOME, BAR):
            again = self.load(rows)
            self.assertEqual({n: p.spots() for n, p in again.at.items()}, {n: p.spots() for n, p in out.at.items()})
            self.assertEqual((again.touched, again.rows), ({HOME, BAR}, rows))

    def test_older_program_can_read_it(self):
        """A 0.8.1 a `pages`-t és a `parked`-ot nézi; ott minden úgy van, ahogy ő írná."""
        self.write(OLD)
        self.load(BAR)
        saved = self.read()
        self.assertEqual([[{k: e[k] for k in ("id", "type", "x", "y", "w", "h")} for e in p] for p in saved["pages"]],
                         [[{k: e[k] for k in ("id", "type", "x", "y", "w", "h")} for e in p if e["type"] == "clock"] for p in OLD["pages"]])
        self.assertEqual(saved["parked"][0]["id"], "x-1")
        # Amit a régi program visszaír: egy elrendezés, az új mezők nélkül; ebből is el kell indulni
        back = {"version": 1, "pages": [[{k: v for k, v in e.items() if k != "bar"} for e in p] for p in saved["pages"]], "parked": saved["parked"]}
        self.write(back)
        self.assertEqual(ids(self.load(BAR).view), ["clock-1", "clock-2"])

    def test_unknown_widget_keeps_both_places(self):
        known = {**SPECS, "ismeretlen": ((1, 1), (3, 2))}
        self.write(OLD)
        out = self.load(HOME, known)
        out.show(BAR)
        out.view.pages[1] = [W.replace(i, x=5, y=3) if i.id == "x-1" else i for i in out.view.pages[1]]
        out.rearranged()
        self.write(out.dump())
        want = {n: p.spots()["x-1"] for n, p in out.at.items()}
        self.assertNotEqual(want[HOME], want[BAR])
        for rows in (HOME, BAR, HOME):                                  # egy változat, amelyik nem ismeri
            out = self.load(rows)
            self.assertEqual(ids(out.view), ["clock-1", "clock-2"])
            out.show(HOME + BAR - rows)
            out.rearranged()
            self.write(out.dump())
        later = self.load(HOME, known)                                  # és egy, amelyik megint igen
        self.assertEqual({n: p.spots()["x-1"] for n, p in later.at.items()}, want)
        self.assertEqual(later.parked, [])

    def test_damaged_details_are_repaired(self):
        good = plans(HOME, [item("a", 0, 0, 2, 2)], [item("b", 0, 0, 2, 2)]).dump()
        for change in ({"base": 3}, {"base": None, "touched": 7}, {"touched": [[], "bar"]}, {"touched": ["bar"], "base": "home"}):
            out = W.Plans.parse({**good, **change}, SPECS, BAR)
            self.assertEqual((ids(out.view), ids(out.other)), (["a", "b"], ["a", "b"]))
            self.assertTrue(out.touched)
        for bar in (None, 5, {}, {"page": -3, "x": "z", "y": 99, "w": 0, "h": True}, {"page": 10 ** 9, "x": 1, "y": 1, "w": 1, "h": 1}):
            data = json.loads(json.dumps(good))
            data["pages"][0][0]["bar"] = bar
            out = W.Plans.parse(data, SPECS, BAR)
            self.assertEqual((ids(out.view), fault(out.view)), (["a", "b"], ""))
            self.assertLessEqual(len(out.view.pages), 2)

    def test_more_than_five_pages_survive(self):
        pages = [[item(f"a{n}", 0, 0, 8, 4, (4, 3)), item(f"b{n}", 0, 4, 8, 1, (4, 1))] for n in range(W.MAX_PAGES)]
        out = plans(BAR, *pages)
        again = W.Plans.parse(out.dump(), SPECS, HOME)
        self.assertGreater(len(again.view.pages), W.MAX_PAGES)
        self.assertEqual((again.view.spots(), again.parked), (out.other.spots(), []))


if __name__ == "__main__":
    if "--random" in sys.argv:
        number = int(sys.argv[sys.argv.index("--random") + 1])
        bad, longest = random_trips(number)
        print(f"{number} elrendezés, {len(bad)} hiba, a leghosszabb lépés {longest * 1000:.1f} ms", bad[:5])
        sys.exit(bool(bad))
    unittest.main()
