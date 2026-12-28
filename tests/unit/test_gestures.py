#!/usr/bin/env python3
"""58. kör: felhúzás és megállás = Appváltó; Gombok és Gesztusok; egér; a legpontosabb app-párosítás."""
import ast
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _helpers  # noqa: E402

import app_switcher  # noqa: E402
import bar_dock  # noqa: E402
import bar_layout  # noqa: E402
import bar_touch  # noqa: E402
import design  # noqa: E402
import fullscreen_edge  # noqa: E402
import live_home as lh  # noqa: E402
import nav  # noqa: E402
import nav_mode  # noqa: E402
import running_apps  # noqa: E402
import settings  # noqa: E402
import switcher_flight as sf  # noqa: E402


class StillTest(unittest.TestCase):
    def _path(self, points, now):
        s = sf.Still(*points[0][1:], points[0][0])
        for t, x, y in points[1:]:
            s.move(x, y, t)
        return s.check(now)

    def _pull(self, to=430.0, dur=0.2, t0=10.0):
        n = 12
        return [(t0 + dur * i / n, 640.0, 700.0 + (to - 700.0) * i / n) for i in range(n + 1)]

    def test_stopped_finger_without_events(self):
        path = self._pull()
        self.assertFalse(self._path(path, 10.35))
        self.assertTrue(self._path(path, 10.55))

    def test_tremble_is_still(self):
        shake = [(10.2 + 0.016 * i, 640.0 + (6, -6, 4, -5)[i % 4], 430.0 + (-6, 5, 6, -4)[i % 4]) for i in range(1, 30)]
        self.assertTrue(self._path(self._pull() + shake, 10.2 + 0.016 * 29))

    def test_slow_but_steady_pull_is_not(self):
        for speed in (25.0, 40.0, 100.0, 300.0):
            path = [(10.0 + 0.016 * i, 640.0, 700.0 - speed * 0.016 * i) for i in range(120)]
            for i in range(30, 120, 7):
                self.assertFalse(self._path(path[:i + 1], path[i][0]), f"{speed} egység/mp")

    def test_big_swing_is_not(self):
        path = self._pull() + [(10.2 + 0.05 * i, 640.0 + (25 if i % 2 else -25), 430.0) for i in range(1, 12)]
        self.assertFalse(self._path(path, 10.8))

    def test_old_points_are_dropped(self):
        s = sf.Still(640, 700, 0.0)
        for i in range(5000):
            s.move(640, 700 - i % 3, i * 0.01)
        self.assertLess(len(s.points), 80)


class WayTest(unittest.TestCase):
    def test_ways(self):
        self.assertEqual(sf.pause_way({"app": True, "drag": True}), "live")
        self.assertEqual(sf.pause_way({"app": True, "no_anim": True}), "plain")
        self.assertEqual(sf.pause_way({"app": True, "cpu": True}), "plain")
        self.assertEqual(sf.pause_way({}), "plain", "a Kezdőlapon is")

    def test_blocked(self):
        for key in (*sf.BLOCKED, "moving"):
            self.assertIsNone(sf.pause_way({"app": True, "drag": True, key: True}), key)
            self.assertIsNone(sf.pause_way({"no_anim": True, key: True}), key)


class GeometryTest(unittest.TestCase):
    def test_flight_starts_and_ends_exactly(self):
        whole, card = (1280.0, 664.0), (200.0, 60.0, 870.0, 451.3)
        src = (0.0, 0.0, *whole)
        show = sf.content(src, head=44)
        part = sf.Part(src, sf.placed(src, whole, card), (40.0, 250.0, 464.0, 261.0), show)
        rect, region = part.at(0.0)
        for a, b in ((rect, card), (region, src)):
            for u, v in zip(a, b, strict=True):
                self.assertAlmostEqual(u, v, delta=0.5)
        rect, region = part.at(1.0)
        self.assertEqual(rect, part.goal)
        self.assertAlmostEqual(region[2] / region[3], 464 / 261, places=3)
        self.assertGreaterEqual(region[1], 44.0, "a fejléc a kártyán már nem látszik")

    def test_halves_cover_the_picture(self):
        whole, card = (1280.0, 664.0), (100.0, 50.0, 640.0, 332.0)
        left, right = (sf.placed(r, whole, card) for r in ((0, 0, 632, 664), (648, 0, 632, 664)))
        self.assertEqual(left[0], 100.0)
        self.assertEqual(right[0] + right[2], 740.0)

    def test_keyboard_is_left_out(self):
        self.assertEqual(sf.content((0, 0, 1280, 664), 44, 0, 300), (0, 44, 1280, 320))


class SpentTest(unittest.TestCase):
    """A megállásból Appváltó lett: a lisgd elengedéskor jövő parancsa már semmit ne csináljon."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.makedirs(os.path.join(tmp.name, "pi5-touch-home"))
        patch = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp.name})
        patch.start()
        self.addCleanup(patch.stop)

    def test_window(self):
        self.assertFalse(bar_touch.gesture_spent(100.0), "nincs jel")
        bar_touch.note_spent(100.0)
        self.assertTrue(bar_touch.gesture_spent(101.0), "2 mp-en belül: a lisgd is szól")
        self.assertFalse(bar_touch.gesture_spent(99.0), "egy korábbi mozdulaté")
        self.assertFalse(bar_touch.gesture_spent(103.0), "elveszett elengedés sem némítja el a későbbieket")
        bar_touch.note_spent(100.0, 100.9 + bar_touch.SPENT_S)
        self.assertTrue(bar_touch.gesture_spent(100.95))
        self.assertFalse(bar_touch.gesture_spent(101.3), "a következő mozdulaté")

    def test_nav_drops_it(self):
        for args, dropped in ((["edge-bottom"], True), (["edge-bar"], True), (["back", "--source", "gesture-left"], True),
                              (["edge-mouse"], False), (["back"], False)):
            with mock.patch.object(nav, "pth_waybar_nav", mock.Mock(**{
                    "frame_swallows_touch.return_value": False, "pth_bar_touch.gesture_spent.return_value": True})), \
                    mock.patch.object(nav, "edge_gesture", return_value=7) as edge, \
                    mock.patch.object(nav, "go_back", return_value=7) as back, mock.patch.object(nav, "_log_ev"):
                self.assertEqual(nav.main(["nav.py", *args]), 0 if dropped else 7, args)
                self.assertEqual(edge.called or back.called, not dropped, args)


class PauseFlowTest(unittest.TestCase):
    """Az ujj útjából Kezdőlap, Appváltó vagy semmi; képek és réteg nélkül."""

    def setUp(self):
        with mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            self.live = live = lh.LiveHome(mock.Mock())
        for name in ("_ask_grab", "_fly", "_go_back", "_dock_strip", "_arm_timeout"):
            setattr(live, name, mock.Mock())
        live._home_texture = mock.Mock(return_value=mock.Mock())
        live._show = lambda: (setattr(live, "state", "drag"), setattr(live, "_far", False))
        self.why, self.st, self.wins = None, {"app": True}, []
        live._refusal = lambda *_a: self.why
        live._situation = lambda *_a: (self.st, self.wins, {"app_id": "proba"})
        live.app._current_monitor_size.return_value = (1280, 720)
        self.spent, self.now = [], 10.0
        for obj, name, new in ((lh, "pth_ds", mock.Mock(dp=lambda v: v)), (lh, "GLib", mock.Mock()),
                               (bar_touch, "boot_now", lambda: self.now), (bar_touch, "note_spent", self._note)):
            patch = mock.patch.object(obj, name, new)
            patch.start()
            self.addCleanup(patch.stop)

    def _note(self, down, end=None):
        self.spent.append((down, end))
        return down + 2.3 if end is None else end

    def _pull(self, y, still=0.4, y0=700.0, mouse=False, dur=0.2):
        self.live._down(640.0, y0, self.now, **({"mouse": True} if mouse else {}))
        self.live._tex, self.live._tex_at = "kép", time.monotonic()
        for i in range(1, 11):
            self.now += dur / 10
            self.live._move(640.0, y0 + (y - y0) * i / 10, self.now)
        self.now += still
        self._look()
        return y

    def _look(self):
        lift = self.live._lift
        if lift is not None and lift.src:
            self.live._look(lift)

    def _up(self, y):
        self.live._up(640.0, y, self.now)

    def _done(self):
        a = self.live.app
        return a.nav.open_switcher_from_live.called, a.open_switcher.called, self.live._fly.called, self.live._go_back.called

    def test_pause_moves_into_the_card(self):
        self._up(self._pull(430.0))
        self.assertEqual(self._done(), (True, False, False, False))
        self.assertEqual(self.live.state, "cards")
        self.assertEqual(self.spent[0], (10.0, None))
        self.assertAlmostEqual(self.spent[1][1], self.now + bar_touch.SPENT_S)

    def test_nothing_more_from_the_same_finger(self):
        self._pull(430.0)
        for y in (300.0, 100.0, 690.0):
            self.now += 0.5
            self.live._move(640.0, y, self.now)
            self._look()
        self._up(690.0)
        self.live.app.nav.open_switcher_from_live.assert_called_once()
        self.assertEqual(self._done()[1:], (False, False, False))

    def test_release_without_pause_is_home(self):
        self._up(self._pull(430.0, still=0.05))
        self.assertEqual(self._done(), (False, False, True, False))
        self.assertEqual(self.spent, [])

    def test_too_low_then_higher(self):
        self._pull(650.0)
        self.assertEqual(self._done(), (False, False, False, False))
        self.live._move(640.0, 450.0, self.now)
        self.now += 0.4
        self._look()
        self.assertTrue(self._done()[0], "följebb megállva már igen")

    def test_pulled_back(self):
        self._pull(430.0, still=0.05)
        self.live._step = mock.Mock()
        self.live._far = True
        self.live._move(640.0, 690.0, self.now)
        self._up(690.0)
        self.assertEqual(self._done(), (False, False, False, True))

    def test_second_finger_or_lost_touch(self):
        self._pull(430.0, still=0.05)
        self.live._lost_at(0, 0, 0)
        self.assertEqual(self._done(), (False, False, False, True))
        self.assertIsNone(self.live._lift)

    def test_lost_after_the_pause(self):
        self._pull(430.0)
        self.live._lost_at(0, 0, 0)
        self.assertEqual(self._done(), (True, False, False, False))
        self.assertIsNotNone(self.spent[-1][1], "az elveszett ujj után a következő mozdulat már él")

    def test_without_live_picture(self):
        self.why, self.st = "no_anim", {"app": True, "no_anim": True}
        self._up(self._pull(430.0))
        self.assertEqual(self._done(), (False, True, False, False))

    def test_from_home(self):
        self.why, self.st = "home", {}
        self._up(self._pull(430.0))
        self.assertEqual(self._done(), (False, True, False, False))

    def test_blocked_stays_as_it_was(self):
        self.why, self.st = "quick_settings", {"quick_settings": True}
        self._up(self._pull(430.0))
        self.assertEqual(self._done(), (False, False, False, False))
        self.assertEqual(self.spent, [], "az elengedés a mostani módon megy tovább")

    def test_fullscreen_only_from_the_edge(self):
        self.why, self.wins = "home", [{"fullscreen": True}]
        self._pull(430.0, y0=667.0)
        self.assertEqual(self._done(), (False, False, False, False))
        self._up(430.0)
        self._pull(430.0, y0=690.0)
        self.assertTrue(self._done()[1])

    def test_next_gesture_closes_the_spent_window(self):
        self._up(self._pull(430.0))
        self.live.state = "idle"
        self.now += 0.1
        self.live._down(640.0, 700.0, self.now)
        self.assertEqual(self.spent[-1], (10.0, self.now))

    def test_mouse_pause_and_home(self):
        self.why, self.st = "home", {}
        self._up(self._pull(430.0, mouse=True))
        self.assertTrue(self._done()[1])
        self.assertEqual(self.spent, [], "az egérre a lisgd nem szól")
        self.live.app.open_switcher.reset_mock()
        self._up(self._pull(430.0, still=0.02, mouse=True))
        self.live.app.nav.go_home.assert_called_once_with(reason="mouse")
        self.assertFalse(self.live.app.open_switcher.called)

    def test_mouse_messages(self):
        self.why, self.st = "home", {}
        self.live.mouse("m", 640, 500)
        self.live.mouse("u", 640, 400)
        self.live.app.nav.go_home.assert_not_called()
        self.live.mouse("d", 640, 700)
        self.now += 0.1
        self.live.mouse("m", 640, 400)
        self.live.mouse("u", 640, 400)
        self.live.app.nav.go_home.assert_called_once_with(reason="mouse")
        self.live.mouse("u", 640, 400)
        self.live.app.nav.go_home.assert_called_once()

    def test_mouse_and_finger_at_once(self):
        self._pull(430.0, still=0.05)
        self.live._down(100.0, 700.0, self.now, mouse=True)
        self.assertFalse(self.live._lift.mouse, "az ujjé az elsőbbség")
        self.live._lost_at(0, 0, 0)
        self.live.state = "idle"
        self.live.app.nav.go_home.reset_mock()
        self._pull(430.0, still=0.05, mouse=True)
        self.live._down(100.0, 700.0, self.now)
        self.assertFalse(self.live._lift.mouse)
        self.live.app.nav.go_home.assert_not_called()


class NavModeTest(unittest.TestCase):
    def _nav(self, touch=True, **disp):
        cfg = {"display": disp}
        app = types.SimpleNamespace(settings_dict=lambda: cfg, apply_nav_align=mock.Mock(), show_toast=mock.Mock())
        nm = nav_mode.NavMode(app)
        nm.touch = touch
        patch = mock.patch.object(nav_mode, "pth_settings", mock.Mock())
        self.save = patch.start().save
        self.addCleanup(patch.stop)
        return nm, cfg["display"], app

    def test_buttons_by_default(self):
        self.assertFalse(nav_mode.gestures({}, True))
        self.assertFalse(nav_mode.gestures({"display": {"nav_mode": "???"}}, True))
        self.assertTrue(nav_mode.gestures({"display": {"nav_mode": "gestures"}}, True))

    def test_switches_at_once_and_tells_once(self):
        nm, disp, app = self._nav(bar_layout="left")
        heard = []
        nm.listeners.append(lambda: heard.append(nm.on))
        nm.choose("gestures")
        nm.choose("buttons")
        nm.choose("gestures")
        self.assertEqual(heard, [True, False, True])
        self.assertEqual(app.apply_nav_align.call_count, 3)
        app.show_toast.assert_called_once()
        self.assertEqual(self.save.call_count, 3)
        self.assertEqual(disp["bar_layout"], "left", "az oldal a módok közt megmarad")

    def test_no_touchscreen_no_trap(self):
        nm, disp, app = self._nav(touch=False)
        self.assertFalse(nm.choose("gestures"))
        self.assertNotIn("nav_mode", disp)
        self.assertIn("nem található", nav_mode.hint({"display": disp}, False))
        nm, disp, app = self._nav(nav_mode="gestures")
        with mock.patch.object(nav_mode, "touch_present", return_value=False):
            nm._seat_changed()
        self.assertFalse(nm.on, "a gombok maguktól visszajönnek")
        self.assertEqual(disp["nav_mode"], "gestures")
        app.apply_nav_align.assert_called_once()
        with mock.patch.object(nav_mode, "touch_present", return_value=True):
            nm._seat_changed()
            nm._seat_changed()
        self.assertTrue(nm.on)
        self.assertEqual(app.apply_nav_align.call_count, 2, "változás nélkül semmi nem történik")

    def test_second_choice(self):
        on, off = {"display": {"nav_mode": "gestures"}}, {}
        self.assertEqual(nav_mode.place_choices(off, True, False), design.BAR_LAYOUTS)
        self.assertEqual(nav_mode.place_choices(on, True, True), design.BAR_HA_PLACES)
        self.assertIsNone(nav_mode.place_choices(on, True, False), "okosotthon nélkül nincs miről dönteni")
        self.assertEqual(nav_mode.place_choices(on, False, False), design.BAR_LAYOUTS)
        self.assertNotIn("Otthon ", " ".join(t for _k, t in design.BAR_HA_PLACES))

    def test_stored(self):
        got = settings._merge(settings.defaults(), {"display": {"nav_mode": "gestures", "nav_told": True}})["display"]
        self.assertEqual((got["nav_mode"], got["nav_told"]), ("gestures", True))
        got = settings._merge(settings.defaults(), {"display": {"nav_mode": 3, "nav_told": "x"}})["display"]
        self.assertEqual((got["nav_mode"], got["nav_told"]), ("buttons", False))


class LayoutTest(unittest.TestCase):
    """Gombokkal és nélkülük, appokkal a sávon és a Kezdőlapon."""

    def _all(self):
        for f in (0.9, 1.0, 1.2, 1.35, 1.5, 1.8):
            for mode in ("right", "left"):
                for ha in (True, False):
                    yield f, mode, ha, round((1280 if f <= 1.2 else 1920)), design.dp(56, f / 1.5)

    def test_nothing_overlaps_without_buttons(self):
        for f, mode, ha, w, h in self._all():
            for apps in (0, 3, 12):
                lay = bar_layout.compute(w, h, f, mode, ha, nav=False, apps=apps)
                self.assertNotIn("nav", lay.bubbles)
                self.assertFalse({"back", "home", "switcher"} & {n for n, _a, _b in lay.zones})
                boxes = sorted(lay.bubbles.values())
                self.assertGreaterEqual(boxes[0][0], 0)
                self.assertLessEqual(boxes[-1][0] + boxes[-1][2], w)
                for a, b in zip(boxes, boxes[1:], strict=False):
                    self.assertGreaterEqual(b[0], a[0] + a[2])

    def test_logo_alone_stays_in_the_middle(self):
        for f, mode, ha, w, h in self._all():
            x, _y, bw, _h = bar_layout.compute(w, h, f, mode, ha, nav=False).bubbles["apps"]
            self.assertAlmostEqual(x + bw / 2, w / 2, delta=1)

    def test_apps_get_the_room(self):
        for f, mode, ha, w, h in self._all():
            with_nav, without = (bar_layout.compute(w, h, f, mode, ha, nav=n, apps=12) for n in (True, False))
            self.assertGreaterEqual(without.icons, with_nav.icons)
        self.assertGreater(bar_layout.compute(1280, 67, 1.2, "right", True, nav=False, apps=12).icons,
                           bar_layout.compute(1280, 67, 1.2, "right", True, apps=12).icons)

    def test_ha_keeps_its_place(self):
        for mode in ("right", "left"):
            a, b = (bar_layout.compute(1280, 56, 1.0, mode, True, nav=n).bubbles for n in (True, False))
            for name in ("ha", "kb", "status"):
                self.assertEqual(a[name], b[name], (mode, name))
        right, left = (bar_layout.compute(1280, 56, 1.0, m, True, nav=False).bubbles for m in ("right", "left"))
        self.assertLess(right["ha"][0], 20)
        self.assertLess(left["ha"][0] + left["ha"][2], left["status"][0])


class SharpestMatchTest(unittest.TestCase):
    """Ha egy app azonosítója benne van egy másikéban, a jel és a mozgás a legpontosabb egyezésé."""
    LINUX = [{"id": "a", "type": "app", "desktop_id": "jegyzet.desktop"}, {"id": "b", "type": "app", "desktop_id": "org.proba.jegyzet.desktop"},
             {"id": "c", "type": "app", "desktop_id": "org.proba.jegyzettar.desktop"}]
    WEB = [{"id": "a", "type": "webapp", "url": "https://pelda.hu"}, {"id": "b", "type": "webapp", "url": "https://bolt.pelda.hu"},
           {"id": "c", "type": "webapp", "url": "https://x.hu", "match": "*pelda*"}]

    def _marks(self, tiles, aid):
        for order in (tiles, tiles[::-1]):
            tops = [(aid, "")]
            best = running_apps.best_ranks(order, {}, tops)
            got = {t["id"] for t in order if running_apps.is_tile_running(t, {}, tops, demo_tokens=(), best=best)}
            i = lh.tile_index(order, aid, "", lambda a, t: running_apps.tile_rank(t, {}, a, loose=True))
            win = app_switcher.find_matching_tile({"app_id": aid}, {"tiles": order})
            yield got, None if i is None else order[i]["id"], win and win["id"]
            front = bar_dock.states(order, {}, [{"app_id": aid}], [{"app_id": aid}])
            self.assertEqual({t["id"] for t, s in zip(order, front, strict=True) if s == 2}, got)

    def test_linux(self):
        for aid, want in (("org.proba.jegyzet", "b"), ("org.proba.jegyzettar", "c"), ("jegyzet", "a")):
            for got in self._marks(self.LINUX, aid):
                self.assertEqual(got, ({want}, want, want), aid)

    def test_web(self):
        for aid, want in (("chrome-pelda.hu__-Default", "a"), ("chrome-bolt.pelda.hu__-Default", "b"), ("chrome-bolt.pelda.hu_akcio_-Default", "b"),
                          ("chrome-masik-pelda.org__-Default", "c")):
            for got in self._marks(self.WEB, aid):
                self.assertEqual(got, ({want}, want, want), aid)

    def test_part_of_another_address_is_not_enough(self):
        self.assertFalse(running_apps.is_tile_running(self.WEB[0], {}, [("chrome-bolt.pelda.hu__-Default", "")], demo_tokens=()),
                         "akkor sem, ha a pontosabb nincs kitűzve")

    def test_same_app_twice(self):
        twins = [{"id": "a", "type": "app", "desktop_id": "x.desktop"}, {"id": "b", "type": "app", "desktop_id": "x.desktop"}]
        for got in self._marks(twins, "x"):
            self.assertEqual(got[0], {"a", "b"})


class MouseEdgeTest(unittest.TestCase):
    """Egérrel (VNC) a két szélről befelé húzva Vissza; csík csak Gesztusoknál, a lehető legkeskenyebb."""

    def test_strips(self):
        px = fullscreen_edge.MOUSE_PX
        self.assertEqual(fullscreen_edge.with_mouse_strips({}, 720, 56), {"left": (px, 0, 664), "right": (px, 0, 664)})
        android = {"left": (20, 44, 620), "right": (20, 44, 620)}
        self.assertEqual(fullscreen_edge.with_mouse_strips(android, 720, 56), android, "ahol már van csík, ott az marad")
        full = dict.fromkeys(("left", "right", "top", "bottom"), (20, 0, None))
        self.assertEqual(fullscreen_edge.with_mouse_strips(full, 720, 56), full)
        self.assertEqual(fullscreen_edge.with_mouse_strips({"title": (12, 50, 300)}, 720, 56)["title"], (12, 50, 300))

    def test_direction(self):
        back = fullscreen_edge.mouse_back
        self.assertTrue(back("left", 120, 10))
        self.assertTrue(back("right", -120, -20))
        for side, dx, dy in (("left", -120, 0), ("right", 120, 0), ("left", 60, 0), ("left", 100, 80), ("right", 0, 200)):
            self.assertFalse(back(side, dx, dy), (side, dx, dy))
        self.assertFalse(back("left", 100, 0, 1.5), "nagyobb kijelzőn arányosan több kell")


class SwitcherEdgeTest(unittest.TestCase):
    """A kártyasor fölött is Vissza a szélről húzás: különben gombok nélkül nem lehetne kilépni."""

    def test_edge_belongs_to_back(self):
        pull = app_switcher.is_edge_pull
        for x, dx in ((4, 10), (50, 5), (1276, -10), (1231, -5)):
            self.assertTrue(pull(x, dx, 1, 1280), (x, dx))
        for x, dx, dy in ((4, -10, 0), (4, 2, 0), (4, 6, 20), (300, 40, 0), (640, -40, 0), (1276, 10, 0)):
            self.assertFalse(pull(x, dx, dy, 1280), (x, dx, dy))
        self.assertTrue(pull(74, 10, 0, 1920, 1.5))


class NoCloseButtonTest(unittest.TestCase):
    """A sávon nincs X: a billentyűzet nyitott gombja sem az."""

    def test_keyboard_icon(self):
        self.assertNotIn("nav_close", [src for _f, src, _c in design.waybar_icon_specs("dark")])
        with open(os.path.join(_helpers.REPO, "src", "bar.py"), encoding="utf-8") as f:
            self.assertNotIn("nav_close", f.read())
        self.assertTrue(os.path.exists(os.path.join(_helpers.REPO, "src", "icons", "nav_keyboard_hide.svg")))
        self.assertIn("wb_close_bg", design.palette("dark"), "a tartalék sáv nyitott gombjának színe marad")


class BarClockTest(unittest.TestCase):
    """A sáv órája percenként egyszer rajzol, a perc elején: ha akkor az előző percet kapja, az egy percig kint marad."""

    def _drawn(self, now):
        """A `_status` által kiírt idő; a `bar.py` GTK nélkül nem tölthető be, ezért csak ez a két függvény fut."""
        with open(os.path.join(_helpers.REPO, "src", "bar.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        parts = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in ("time_text", "_status")]
        clock = types.SimpleNamespace(       # a kernel durva órája egy ütemmel (4 ms) késik
            time=lambda: now, localtime=lambda secs=None: time.gmtime(now - 0.004 if secs is None else secs))
        space = {"time": clock, "pth_layout": mock.MagicMock(PAD=1, ICON=1, ICON_GAP=1, DOT=1)}
        exec(compile(ast.Module(parts, []), "bar.py", "exec"), space)  # noqa: S102  # a saját forrásunk
        bar = mock.MagicMock(there={n: mock.Mock(v=0.0) for n in ("net", "bt", "mute", "dot")})
        bar.factor.return_value = 1.0
        bar.texts.layout.return_value.get_pixel_size.return_value = (40, 20)
        space["_status"](bar, mock.Mock(), 0, 0, 100, 48, 0.0)
        return bar.texts.layout.call_args_list[0][0][0]

    def test_new_minute_at_once(self):
        self.assertEqual(self._drawn(14 * 3600 + 18 * 60 + 0.0002), "14:18")
        self.assertEqual(self._drawn(14 * 3600 + 18 * 60 + 59.9), "14:18")
        self.assertEqual(self._drawn(15 * 3600 + 0.0002), "15:00")


class AndroidThumbTest(unittest.TestCase):
    """A közös Android-ablakban az elöl lévő app látszik: a többi kártyájára nem kerülhet az ő képe."""

    def _shots(self, entries, cached=()):
        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.app, sw.visible, sw._load_gen = types.SimpleNamespace(), True, 1
        got = []
        thumbs = mock.Mock(entry_thumb_key=lambda e: e["app_id"], get_thumb_path=lambda k: "kep.png" if k in cached else None,
                           capture_window=lambda k, **kw: got.append((k, kw["app_id"])) or "")
        tops = mock.Mock(list_toplevel_identifiers=lambda **_k: [{"app_id": "waydroid.a.video", "identifier": "1"}, {"app_id": "jegyzet", "identifier": "2"}],
                         is_android_app_id=lambda a: str(a).startswith("waydroid"))
        with mock.patch.object(app_switcher, "pth_thumbs", thumbs), mock.patch.object(app_switcher, "pth_toplevels", tops):
            sw._refresh_thumbs_bg(1, entries)
        return got

    @staticmethod
    def _droid(pkg, active):
        return {"app_id": f"waydroid.{pkg}", "real_app_id": "waydroid.a.video", "android_pkg": pkg, "active": active, "minimized": not active}

    def test_only_the_front_one(self):
        linux = {"app_id": "jegyzet", "active": False, "minimized": True}
        got = self._shots([self._droid("a.video", True), self._droid("a.bolt", False), linux])
        self.assertEqual(got, [("waydroid.a.video", "waydroid.a.video"), ("jegyzet", "jegyzet")], "a linuxos háttérben is a saját ablakáról készül")

    def test_none_when_all_are_behind(self):
        self.assertEqual(self._shots([self._droid("a.video", False), self._droid("a.bolt", False)]), [])
        self.assertEqual(self._shots([{"app_id": "waydroid", "active": False}]), [])

    def test_wrong_picture_is_replaced_in_front(self):
        self.assertEqual(self._shots([self._droid("a.bolt", True)], cached=("waydroid.a.bolt",)), [("waydroid.a.bolt", "waydroid.a.video")])


class InstallTest(unittest.TestCase):
    def test_installed_and_checked(self):
        for rel in ("config.sh", "tests/upload.sh", "src/pi5-touch-home-check"):
            with open(os.path.join(_helpers.REPO, rel), encoding="utf-8") as f:
                text = f.read()
            for name in ("switcher_flight", "nav_mode"):
                self.assertIn(f"/{name}.py", text, rel)


if __name__ == "__main__":
    unittest.main()
