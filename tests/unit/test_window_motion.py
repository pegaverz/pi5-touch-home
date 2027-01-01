"""Az ablakok mozgása (src/window_motion.py, src/live_home.py): hely, pálya, méretváltás, bezárás. Wayland nélkül."""
import os
import sys
import tempfile
import unittest
from unittest import mock

import _helpers

sys.path.insert(0, _helpers.SRC)
import live_home as lh  # noqa: E402
import navigation  # noqa: E402
import window_motion as wm  # noqa: E402

FULL, SMALL = (0.0, 0.0, 1280.0, 664.0), (217, 112, 845, 439)
SMALL_INNER = (218, 157, 843, 393)
MET = {"bar": 44, "border": 1, "btn_w": 48, "gap": 2, "pad_x": 4}


class PlaceTest(unittest.TestCase):
    def test_corners_from_the_pointer(self):
        self.assertEqual(wm.corners([(218, 157), (1060, 549), (639, 353)]), SMALL_INNER)
        self.assertEqual(wm.corners([(700, 300), (218, 157), (1060, 549), (639, 353)]), SMALL_INNER, "a réteg nyitásakor is belép")

    def test_incomplete_or_offscreen_is_unknown(self):
        self.assertIsNone(wm.corners([(218, 157), (1060, 549)]))
        self.assertIsNone(wm.corners([(700, 300), (218, 157), (1060, 549)]))
        self.assertIsNone(wm.corners([(0, 157), (742, 549), (321, 353)]), "balra kilóg: a mutató a képernyő szélén megállt")

    def test_outer_has_header_and_border(self):
        self.assertEqual(wm.outer(SMALL_INNER, 44, 1), SMALL)


class PathTest(unittest.TestCase):
    def setUp(self):
        self.rest = lh.small_frame(wm.Place(SMALL, True), 10)

    def test_small_window_starts_from_its_own_place(self):
        f = lh.drag_frame(640, 712, 640, 712, 1280, 664, rest=self.rest)
        self.assertEqual((f.card, f.zoom, f.dark), (tuple(map(float, SMALL)), 1.0, 0.0), "nem nagyítódik fel, mögötte a Kezdőlap a maga fényében")
        f = lh.drag_frame(640, 712, 660, 452, 1280, 664, rest=self.rest)
        self.assertLess(f.card[2], SMALL[2])
        self.assertAlmostEqual(f.card[2] / f.card[3], SMALL[2] / SMALL[3], msg="nem nyúlik")
        self.assertLess(f.card[1] + f.card[3], SMALL[1] + SMALL[3], "az ujjal emelkedik")

    def test_full_size_path_is_unchanged(self):
        f = lh.drag_frame(640, 712, 640, 712, 1280, 664)
        self.assertEqual(f, lh.full_frame(1280, 664))

    def test_reopening_and_cancel_end_at_its_own_place(self):
        tile = (300.0, 560.0, 72.0, 72.0)
        self.assertEqual(lh.open_frame(1.0, 1280, 664, tile, self.rest).card, self.rest.card)
        self.assertEqual(lh.open_frame(0.0, 1280, 664, tile, self.rest).card, tile)
        moved = lh.drag_frame(640, 712, 600, 400, 1280, 664, rest=self.rest)
        self.assertEqual(lh.back_frame(moved, 1.0, 1280, 664, self.rest), self.rest)

    def test_closing_stays_in_place(self):
        f = lh.gone_frame(self.rest, 1.0)
        self.assertEqual(f.alpha, 0.0)
        self.assertAlmostEqual(f.card[0] + f.card[2] / 2, SMALL[0] + SMALL[2] / 2)
        self.assertAlmostEqual(f.card[2], SMALL[2] * 0.86)

    def test_ease_starts_fast_and_lands_softly(self):
        self.assertEqual((wm.ease(0.0), wm.ease(1.0)), (0.0, 1.0))
        self.assertGreater(wm.ease(0.5), 0.75)

    def test_off_looks_at_every_side(self):
        self.assertEqual(wm.off((0, 0, 100, 100), (0, 0, 100, 103)), 3)
        self.assertEqual(wm.off((0, 0, 100, 100), (2, 0, 98, 100)), 2)


class ToggleTest(unittest.TestCase):
    """A méretváltás menete képek nélkül: mikor megy ki parancs, honnan hova tart."""

    def setUp(self):
        with mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            self.live = live = lh.LiveHome(mock.Mock())
        self.keys = []
        live._keys = mock.Mock(put=self.keys.append)
        live.app._current_monitor_size.return_value = (1280, 720)
        live.app.nav._is_osk_visible.return_value = False
        live.app.nav._current_windows.return_value = []
        live._home_texture = mock.Mock(return_value=mock.Mock())
        live._refusal = lambda opening=False, one=False: None
        live._ident = "a"
        for name in ("_ask_grab", "_open_layer", "_take_input", "_arm_timeout", "_report", "_leave_app", "_tile_rect"):
            setattr(live, name, mock.Mock())
        live._after_shown = lambda fn, ticks=2: fn()
        moving = mock.Mock(small=0.0, radii=lambda: (0.0, 0.0))
        for p in (mock.patch.object(lh, "pth_ds", mock.Mock(dp=lambda v: v, current_ui_scale=lambda: 0.667)),
                  mock.patch.object(lh.pth_bar_touch, "boot_now", lambda: 1.0),
                  mock.patch.object(lh, "GLib", mock.Mock()), mock.patch.object(lh.threading, "Thread", mock.Mock()),
                  mock.patch.object(lh.pth_design, "wm_metrics", lambda _s: MET),
                  mock.patch.object(lh.pth_motion, "Moving", mock.Mock(return_value=moving)),
                  mock.patch.object(lh.pth_motion, "crop", mock.Mock())):
            p.start()
            self.addCleanup(p.stop)

    def _shot(self):
        self.live._shot = "kép"
        self.live._pictures_ready()

    def _shrink(self):
        self.live.toggle()
        self._shot()

    def test_shrink_goes_to_the_place_reported_by_the_compositor(self):
        live = self.live
        self._shrink()
        self.assertEqual((live.state, self.keys), ("move", ["t"]))
        self.assertAlmostEqual(live._to[0][0], 1280 * 0.17, msg="mérésig a kisebb méret régiója")
        live.window_settled("a", False)
        self.assertEqual(self.keys, ["t", "p"])
        live._found(live._gen, SMALL_INNER, None)
        self.assertFalse(live._settled, "az app képének mérete is kell")
        live._found(live._gen, None, (843, 393))
        self.assertEqual((live._aim[2], live._settled), (SMALL, True))
        live._from = live._frame
        live._aim = (0.0, *live._aim[1:])
        live._step_move(wm.MOVE_S)
        self.assertEqual((live.state, live._frame.card), ("hand", SMALL))

    def test_next_time_it_aims_at_the_remembered_place(self):
        self.live._own["a"] = wm.Place((50, 60, 700, 400), True)
        self.live._places["a"] = wm.Place((0, 0, 640, 664), True)       # közben félre volt téve: oda nem tér vissza
        self._shrink()
        self.assertEqual(self.live._to, ((50, 60, 700, 400), 1.0))

    def test_grow_waits_for_the_place_first(self):
        live = self.live
        live._small = True
        live.toggle()
        self._shot()
        self.assertEqual((live.state, self.keys), ("armed", ["p"]))
        live._found(live._gen, SMALL_INNER, (843, 393))
        self.assertEqual((live.state, self.keys, live._to), ("move", ["p", "t"], (FULL, 0.0)))
        self.assertEqual(live._frame.card, SMALL)

    def test_own_header_app_has_no_frame_added(self):
        live = self.live
        live._small = True
        live.toggle()
        live._found(live._gen, (217, 112, 845, 616), (967, 738))
        self.assertEqual(live._card, wm.Place((217, 112, 845, 616), False))

    def test_pressed_again_turns_back(self):
        live = self.live
        self._shrink()
        live._frame = live._frame._replace(card=(100.0, 50.0, 1000.0, 520.0))
        live.toggle()
        self.assertEqual((live.state, self.keys, live._to), ("move", ["t", "t"], (FULL, 0.0)))
        self.assertEqual(live._from.card, (100.0, 50.0, 1000.0, 520.0), "onnan, ahol tart")
        live.window_settled("a", False)
        self.assertFalse(live._settled, "a korábbi váltás jelzése már nem számít")
        live.window_settled("a", True)
        self.assertTrue(live._settled)

    def test_pressed_while_preparing_is_not_lost(self):
        live = self.live
        live.toggle()
        live.toggle()
        self.assertEqual(live._more, 1)
        with mock.patch.object(live, "_reverse") as back:
            lh.GLib.idle_add = lambda fn: fn()
            self._shot()
        back.assert_called_once()

    def test_slow_app_is_not_waited_for_forever(self):
        self._shrink()
        self.live._step_move(wm.MOVE_S)
        self.assertEqual(self.live.state, "move")
        self.live._step_move(wm.MOVE_S + wm.WAIT_S)
        self.assertEqual(self.live.state, "hand")

    def test_other_window_behind_waits_for_the_real_background(self):
        live = self.live
        live._others = 1
        live._texture = mock.Mock()
        live.toggle()
        live._others = 1
        self._shot()
        self.assertEqual((live.state, live._home), ("hold", None))
        live.window_settled("a", False)
        live._found(live._gen, SMALL_INNER, (843, 393))
        self.assertEqual((live.state, live._still), ("move", None), "átlátszó háttér: a valódi ablakok látszanak")

    def test_no_motion_means_an_instant_switch(self):
        self.live._refusal = lambda **_k: "no_anim"
        self.live.toggle()
        self.assertEqual((self.live.state, self.keys), ("idle", ["t"]))
        self.live._refusal = lambda **_k: None
        self.live.app.nav._is_osk_visible.return_value = True
        self.live.toggle()
        self.assertEqual((self.live.state, self.keys), ("idle", ["t", "t"]))

    def test_late_picture_switches_instantly(self):
        self.live.toggle()
        self.live._give_up("late")
        self.assertEqual((self.live.state, self.keys), ("idle", ["t"]))

    def test_home_in_the_middle_flies_from_there(self):
        live = self.live
        self._shrink()
        live._frame = live._frame._replace(card=(100.0, 50.0, 1000.0, 520.0))
        self.assertTrue(live.press(mock.Mock()))
        self.assertEqual((live.state, live._from.card, live.busy()), ("fly", (100.0, 50.0, 1000.0, 520.0), True))
        live._leave_app.assert_called_once()
        self.assertFalse(live._small or live._alone, "félúton készült kép újranyitáskor nem használható")

    def test_bar_touch_does_not_stop_the_motion(self):
        self._shrink()
        self.live._down(640, 700, 1.0)
        self.live._up(640, 700, 1.1)
        self.assertEqual(self.live.state, "move")

    def _vanish(self, result):
        live, log = self.live, []
        live._small = True
        lh.threading.Thread = lambda target, **_k: mock.Mock(start=target)
        lh.GLib.idle_add = lambda fn, *a, **_k: fn(*a)
        got = live.vanish(lambda: result, lambda: log.append("kész"), lambda: log.append("maradt"), mock.Mock())
        live._found(live._gen, SMALL_INNER, (843, 393))
        self._shot()
        return got, log, live.state

    def test_closing_a_small_window(self):
        self.assertEqual(self._vanish(True), (True, ["kész"], "gone"))

    def test_window_that_asks_stays(self):
        self.assertEqual(self._vanish(False), (True, ["maradt"], "idle"))

    def test_half_grows_with_square_corners_and_returns_to_its_own_size(self):
        live = self.live
        live._small = True
        live._own["a"] = wm.Place(SMALL, True)
        live.toggle()
        self._shot()
        live._found(live._gen, (1, 45, 638, 618), (638, 618))
        self.assertEqual((live._frame.card, live._moving.square), ((0.0, 0.0, 640.0, 664.0), True))
        self.assertEqual(live._rest().radius, (0.0, 0.0))
        self.assertEqual(live._own["a"].rect, SMALL, "a fél nem írja felül a saját méretét")
        live.toggle()
        self.assertEqual(live._to, (SMALL, 1.0))

    def _down(self, late=False):
        live, log = self.live, []
        live._small = True
        lh.threading.Thread = lambda target, **_k: mock.Mock(start=target)
        lh.GLib.idle_add = lambda fn, *a, **_k: fn(*a)
        live._pic_key = lambda: "k"
        got = live.put_down(lambda: log.append("le"), lambda: log.append("kész"), lambda: log.append("azonnal"))
        if late:
            live._give_up("late")
        else:
            live._found(live._gen, (1, 45, 638, 618), (638, 618))
            self._shot()
        return got, log

    def test_one_window_goes_down_over_the_real_screen(self):
        live = self.live
        self.assertEqual(self._down(), (True, ["le", "kész"]))
        self.assertEqual((live.state, live._home, live._still), ("fly", None, None), "átlátszó: a többi ablak a helyén látszik")
        live._home_texture.assert_not_called()
        live._leave_app.assert_not_called()
        self.assertFalse(live.busy(), "a Kezdőlap gomb közben is él")
        self.assertIsNotNone(live.pics.take("a", "k"), "a visszahozásához")

    def test_one_window_without_a_picture_goes_down_at_once(self):
        self.assertEqual(self._down(late=True), (True, ["azonnal"]))
        self.assertEqual(self.live.state, "idle")

    def test_closing_one_window_leaves_the_others(self):
        live = self.live
        with mock.patch.object(live, "_home_texture") as home:
            live._small = True
            lh.threading.Thread = lambda target, **_k: mock.Mock(start=target)
            lh.GLib.idle_add = lambda fn, *a, **_k: fn(*a)
            log = []
            live.vanish(lambda: True, lambda: log.append("kész"), mock.Mock(), mock.Mock(), one=True)
            live._found(live._gen, SMALL_INNER, (843, 393))
            self._shot()
        home.assert_not_called()
        self.assertEqual((log, live.state, live._home), (["kész"], "gone", None))

    def test_full_size_window_keeps_its_exit(self):
        self.live._small = False
        self.assertFalse(self.live.vanish(mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock()))


class NavigationTest(unittest.TestCase):
    def test_motion_is_not_cut_before_home(self):
        for moving in (True, False):
            ctl = navigation.NavigationController.__new__(navigation.NavigationController)
            ctl.app = mock.Mock()
            live = ctl.app.live_home
            live.busy.return_value = live.opening.return_value = False
            live.press.return_value, live.moving.return_value = True, moving
            ctl.app.android_splash.is_bare_loading.return_value = False
            ctl.app._toplevel_monitor_wins = []
            ctl.go_home()
            ctl.minimize_active()
            self.assertEqual(live.abort.called, not moving)
            self.assertEqual(live.press.call_count, 2)


@unittest.skipUnless(hasattr(os, "mkfifo") and wm.GLib is not None, "FIFO és GLib kell")
class ButtonTest(unittest.TestCase):
    def test_script_reaches_the_running_interface(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td}):
            presses = []
            b = wm.Button(presses.append)
            for args in ([], ["half", "left"]):
                subprocess.run(["sh", os.path.join(_helpers.SRC, "window-size.sh"), *args], check=True, timeout=5)
            self.assertTrue(wm.pth_toplevels.ask_ui("unfull"))
            b._read(b.fd, 0)
            self.assertEqual(presses, ["size", "half left", "unfull"])
            b.close()
            self.assertEqual(os.listdir(os.path.dirname(b.path)), [])
            self.assertFalse(wm.pth_toplevels.ask_ui("size"), "nem fut: a hívó maga vált")


if __name__ == "__main__":
    unittest.main()
