"""Az ablakmenü félre tétele és a teljes képernyő mozgásai (src/window_motion.py: Scene, Scenes, Placer). Wayland nélkül."""
import os
import sys
import unittest
from unittest import mock

import _helpers

sys.path.insert(0, _helpers.SRC)
import live_home as lh  # noqa: E402
import window_motion as wm  # noqa: E402

MET = {"bar": 44, "border": 1, "btn_w": 48, "gap": 2, "pad_x": 4}
WORK = (0.0, 0.0, 1280.0, 664.0)
LEFT, RIGHT = (0.0, 0.0, 640.0, 664.0), (640.0, 0.0, 640.0, 664.0)


def win(n, **kw):
    return {"id": ord(n), "identifier": n, "app_id": f"app.{n}", "title": n, "maximized": True, "minimized": False,
            "fullscreen": False, "active": False, **kw}


class SceneTest(unittest.TestCase):
    def _scene(self):
        track = wm.Track("a", mock.Mock(), wm.Pose(WORK), wm.Pose(LEFT, 0.0, 1.0))
        return wm.Scene((1280, 664), track, {"b": wm.Show(RIGHT)}, {"a", "b"})

    def test_moves_from_place_to_place(self):
        s = self._scene()
        s.step(0.0, 0.0)
        self.assertEqual(s.track.rect, WORK)
        s.step(wm.MOVE_S, 0.0)
        self.assertEqual((s.track.rect, s.track.moving.edge), (LEFT, 1.0))

    def test_hidden_window_waits_until_it_is_drawn(self):
        s = self._scene()
        self.assertFalse(s.step(wm.MOVE_S, 1.0))
        self.assertFalse(s.showing(), "félig átrajzolt ablak nem látszhat")
        s.settled("a", 1.0)
        s.settled("b", 1.0)
        self.assertFalse(s.step(wm.MOVE_S, 1.0 + wm.SHOW_S / 2))
        self.assertTrue(s.showing())
        self.assertTrue(s.step(wm.MOVE_S + 0.1, 1.01 + wm.SHOW_S))
        self.assertEqual(s.shows["b"].hole(), RIGHT)

    def test_slow_app_is_not_waited_for_forever(self):
        s = self._scene()
        self.assertFalse(s.step(wm.MOVE_S + wm.WAIT_S - 0.01, 1.0))
        self.assertTrue(s.step(wm.MOVE_S + wm.WAIT_S, 1.0))
        self.assertTrue(s.late)


class ScenesTest(unittest.TestCase):
    """A kérések menete képek és Wayland nélkül."""

    def setUp(self):
        env = mock.patch.dict(os.environ, {"PTH_TEST": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.live = live = lh.LiveHome(mock.Mock())
        self.scenes, self.jobs = live.scenes, []
        live._keys = mock.Mock(put=self.jobs.append)
        live.app._current_monitor_size.return_value = (1280, 720)
        live.app.current_ds_theme.return_value = "light"
        live.app.nav._is_osk_visible.return_value = False
        live.app.small_windows = None
        live._home_texture = mock.Mock(return_value=mock.Mock())
        self.why = None
        live._refusal = self._refusal
        for name in ("_ask_grab", "_open_layer", "_take_input", "_arm_timeout", "_report", "_leave_app", "_tile_rect", "_texture",
                     "_dock_strip"):
            setattr(live, name, mock.Mock())
        live._after_shown = lambda fn, ticks=2: fn()
        for p in (mock.patch.object(lh, "pth_ds", mock.Mock(dp=lambda v: v, current_ui_scale=lambda: 0.667)),
                  mock.patch.object(lh, "GLib", mock.Mock()), mock.patch.object(wm, "GLib", mock.Mock()),
                  mock.patch.object(lh.pth_bar_touch, "boot_now", lambda: 1.0),
                  mock.patch.object(wm.pth_design, "wm_metrics", lambda _s: MET),
                  mock.patch.dict(wm.pth_design.SIZE, {"wb_height": 56}),
                  mock.patch.object(wm, "Moving", mock.Mock(side_effect=lambda *a, **k: mock.Mock())),
                  mock.patch.object(wm, "crop", mock.Mock())):
            p.start()
            self.addCleanup(p.stop)
        self.set_wins(win("a", active=True), win("b"))

    def _refusal(self, opening=False, one=False):
        front = wm.pth_toplevels.front_window(self.wins)[0] or {}
        self.live._full = bool(front.get("fullscreen"))
        return self.why

    def set_wins(self, *wins):
        self.wins = list(wins)
        self.live.app.nav._current_windows.return_value = self.wins

    def shot(self):
        self.live._shot = "kép"
        self.live._pictures_ready()

    def track(self):
        t = self.scenes.scene.track
        return t.ident, t.src.rect, t.dst.rect

    def test_half_from_full_size(self):
        self.set_wins(win("a", active=True))
        self.scenes.command("half right")
        self.assertEqual((self.live.state, self.jobs), ("armed", []))
        self.shot()
        self.assertEqual((self.live.state, self.track()), ("scene", ("a", WORK, RIGHT)))
        self.assertFalse(self.scenes.scene.shows, "a másik felén a Kezdőlap")
        self.assertEqual((self.jobs[0].ident, self.jobs[0].what, self.jobs[0].new), ("a", "r", (638, 618)))

    def test_what_was_behind_appears_beside_it(self):
        self.scenes.command("half left")
        self.shot()
        self.assertEqual([s.rect for s in self.scenes.scene.shows.values()], [RIGHT])

    def test_beside_another_window_it_switches_at_once(self):
        """A félről a másik félre: a mögötte lévő ablakok képe nem ismert, a háttér nem villanhat el."""
        self.set_wins(win("a", active=True, maximized=False), win("b", maximized=False))
        self.scenes.command("half left")
        self.assertEqual((self.live.state, [j.what for j in self.jobs]), ("idle", ["l"]))

    def test_no_motion_or_late_picture_still_places_it(self):
        self.why = "no_anim"
        self.scenes.command("half left")
        self.assertEqual((self.live.state, len(self.jobs)), ("idle", 1))
        self.why = None
        self.scenes.command("half left")
        self.live._give_up("late")
        self.assertEqual((self.live.state, len(self.jobs)), ("idle", 2))

    def test_half_twice_does_not_turn_to_the_other_side(self):
        self.scenes.command("half right")
        self.shot()
        self.scenes.command("half right")
        with mock.patch.object(self.scenes, "half") as again:
            self.scenes.ended()
        again.assert_not_called()

    def test_full_pressed_three_times_ends_like_once(self):
        self.scenes.command("full")
        self.scenes.command("full")
        self.shot()
        self.scenes.command("full")
        with mock.patch.object(self.scenes, "full") as again:
            self.scenes.ended()
            again.assert_not_called()
            self.live.state = "scene"
            self.scenes.command("full")
            self.live.state = "idle"
            self.scenes.reset()
            self.scenes.ended()
            again.assert_called_once()

    def test_home_in_the_middle_stops_the_placing(self):
        self.scenes.command("half left")
        self.shot()
        self.assertTrue(self.live.press(mock.Mock()))
        self.assertEqual(self.live.state, "fly")
        self.assertTrue(self.jobs[0]._stop, "a lerakott ablakot nem hozza vissza")
        self.live._leave_app.assert_called_once()

    def test_home_waits_if_the_window_behind_is_already_visible(self):
        self.scenes.command("half left")
        self.shot()
        self.scenes.scene.shows["a"].p = 0.5
        self.assertTrue(self.live.press(mock.Mock()))
        self.assertEqual(self.live.state, "scene")
        self.live.abort()
        self.scenes.ended()
        self.live.app.nav.go_home.assert_called_once()

    def test_fullscreen_and_back(self):
        full = (0.0, 0.0, 1280.0, 720.0)
        self.scenes.command("full")
        self.shot()
        t = self.scenes.scene.track
        self.assertEqual((t.src.rect, t.dst), (WORK, wm.Pose(full, 0.0, 0.0, 1.0)))
        self.assertEqual((self.scenes.scene.dock[2:], self.jobs[0].what), ((1.0, 0.0), "full"))
        self.live.abort()
        self.set_wins(win("a", active=True, fullscreen=True), win("b"))
        self.scenes.forget(self.wins)
        self.assertIsNotNone(self.scenes._head)
        self.scenes.command("unfull")
        self.shot()
        t = self.scenes.scene.track
        self.assertEqual((t.src.rect, t.dst.rect, self.scenes.scene.dock[2:]), (full, WORK, (0.0, 1.0)))
        self.assertEqual(self.jobs[1].what, "unfull")
        self.assertIsNone(self.scenes._head, "a fejléc képe nem marad a memóriában")

    def test_half_returns_to_its_half_from_fullscreen(self):
        self.live._places["a"] = wm.Place(LEFT, True)
        self.set_wins(win("a", active=True, maximized=False, fullscreen=True), win("b", maximized=False))
        self.scenes.command("unfull")
        self.shot()
        dst = self.scenes.scene.track.dst
        self.assertEqual((dst.rect, dst.small, dst.edge), (LEFT, 0.0, 1.0), "szögletes sarokkal, kerettel")

    def test_android_is_left_alone(self):
        self.set_wins(win("a", active=True, app_id="waydroid.x"), win("b"))
        self.scenes.command("full")
        self.scenes.command("half left")
        self.assertEqual((self.live.state, self.jobs), ("idle", []))

    def test_what_waited_for_a_late_picture_still_happens(self):
        self.scenes.command("full")
        then = mock.Mock()
        self.scenes.later(then)
        self.live._give_up("late")
        then.assert_called_once()


if __name__ == "__main__":
    unittest.main()
