"""Az osztott nézet és a teljes képernyő mozgásai (src/window_motion.py: Scene, Scenes, Placer; src/splitter.py). Wayland nélkül."""
import os
import sys
import tempfile
import unittest
from unittest import mock

import _helpers

sys.path.insert(0, _helpers.SRC)
import live_home as lh  # noqa: E402
import splitter  # noqa: E402
import window_motion as wm  # noqa: E402
import window_pairs  # noqa: E402

MET = {"bar": 44, "border": 1, "btn_w": 48, "gap": 2, "pad_x": 4}
WORK = (0.0, 0.0, 1280.0, 664.0)
LEFT, RIGHT = (0.0, 0.0, 632.0, 664.0), (648.0, 0.0, 632.0, 664.0)


def win(n, **kw):
    return {"id": ord(n), "identifier": n, "app_id": f"app.{n}", "title": n, "maximized": True, "minimized": False,
            "fullscreen": False, "active": False, **kw}


class SceneTest(unittest.TestCase):
    def _scene(self, **kw):
        tracks = [wm.Track("a", mock.Mock(), wm.Pose(WORK), wm.Pose(LEFT, 0.0, 1.0))]
        return wm.Scene((1280, 664), tracks, {"b": wm.Show(RIGHT)}, {"a", "b"}, **kw)

    def test_moves_from_place_to_place(self):
        s = self._scene()
        s.step(0.0, 0.0)
        self.assertEqual(s.tracks[0].rect, WORK)
        s.step(wm.MOVE_S, 0.0)
        self.assertEqual((s.tracks[0].rect, s.tracks[0].moving.edge), (LEFT, 1.0))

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

    def test_strip_stands_in_for_the_starting_divider(self):
        s = self._scene(divider=True)
        self.assertFalse(s.fade(0.2, 0.1), "az osztó még nincs ott")
        self.assertEqual(s.filled, 1.0)
        s.settled("ready", 0.0)
        self.assertFalse(s.fade(0.21, 0.1))
        self.assertTrue(s.fade(0.21 + wm.DRAWN_S + 0.1, 0.1))
        s = self._scene(divider=True)
        s.fade(wm.STRIP_S - 0.01, 0.1)
        self.assertTrue(s.fade(wm.STRIP_S + 0.21, 0.1), "nem ragad kint, ha az osztó el sem indul")
        self.assertTrue(self._scene().fade(0.1, 0.1))

    def test_ratio_change_never_opens_a_gap(self):
        a = wm.Track("a", mock.Mock(), wm.Pose(LEFT), wm.Pose((0.0, 0.0, 376.0, 664.0)))
        b = wm.Track("b", mock.Mock(), wm.Pose(RIGHT), wm.Pose((392.0, 0.0, 888.0, 664.0)))
        s = wm.Scene((1280, 664), [a, b])
        for i in range(27):
            s.step(i / 100, 0.0)
            self.assertAlmostEqual(b.rect[0] - a.rect[0] - a.rect[2], 16.0, msg="végig az elválasztó szélessége")
            self.assertAlmostEqual(b.rect[0] + b.rect[2], 1280.0)

    def test_closed_window_fades_in_place(self):
        t = wm.Track("a", mock.Mock(), wm.Pose(LEFT), wm.Pose(LEFT))
        t.gone = True
        t.step(1.0, wm.GONE_S)
        self.assertEqual(t.alpha, 0.0)
        self.assertAlmostEqual(t.rect[0] + t.rect[2] / 2, 316.0)


class ScenesTest(unittest.TestCase):
    """A kérések menete képek és Wayland nélkül."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.pairs = os.path.join(td.name, "p.json")
        env = mock.patch.dict(os.environ, {"PTH_TEST": "1", "XDG_RUNTIME_DIR": td.name, "PTH_WINDOW_PAIRS_FILE": self.pairs,
                                           "PTH_WINDOW_PAIRS_DIR": td.name})
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(td.name, "pi5-touch-home"))
        self.live = live = lh.LiveHome(mock.Mock())
        self.scenes, self.jobs, self.sent, self.spawned = live.scenes, [], [], []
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
        self.running = False
        self.scenes._plain = lambda *a: self.spawned.append(a)
        for p in (mock.patch.object(lh, "pth_ds", mock.Mock(dp=lambda v: v, current_ui_scale=lambda: 0.667)),
                  mock.patch.object(lh, "GLib", mock.Mock()), mock.patch.object(wm, "GLib", mock.Mock()),
                  mock.patch.object(lh.pth_bar_touch, "boot_now", lambda: 1.0),
                  mock.patch.object(wm.pth_design, "wm_metrics", lambda _s: MET),
                  mock.patch.object(splitter, "DIV_DP", 16), mock.patch.dict(wm.pth_design.SIZE, {"wb_height": 56}),
                  mock.patch.object(splitter, "is_running", lambda: self.running),
                  mock.patch.object(splitter, "_send_request", self.sent.append),
                  mock.patch.object(wm, "Moving", mock.Mock(side_effect=lambda *a, **k: mock.Mock())),
                  mock.patch.object(wm, "crop", mock.Mock())):
            p.start()
            self.addCleanup(p.stop)
        self.set_wins(win("a", active=True), win("b"))

    def _refusal(self, opening=False):
        front = wm.pth_toplevels.front_window(self.wins)[0] or {}
        self.live._full = bool(front.get("fullscreen"))
        return self.why

    def set_wins(self, *wins):
        self.wins = list(wins)
        nav = self.live.app.nav
        nav._current_windows.return_value = self.wins

        def _pair(_fg, wins=None):
            front = wm.pth_toplevels.front_window(wins)[0]
            return window_pairs.find_pair_for_window(window_pairs.load_pairs(), front)
        nav._active_pair_for_fg.side_effect = _pair

    def shot(self):
        self.live._shot = "kép"
        self.live._pictures_ready()

    def paired(self, ratio=0.5):
        self.running = True
        self.set_wins(win("a", active=True, maximized=False), win("b", maximized=False))
        return window_pairs.upsert_pair(self.wins[0], self.wins[1], ratio=ratio, active_side="left")

    def tracks(self):
        return [(t.ident, t.src.rect, t.dst.rect) for t in self.scenes.scene.tracks]

    def test_split_with_a_covered_partner(self):
        self.scenes.command("split")
        self.assertEqual((self.live.state, self.jobs), ("armed", []))
        self.shot()
        self.assertEqual((self.live.state, self.tracks()), ("scene", [("a", WORK, LEFT)]))
        self.assertEqual(self.scenes.scene.shows["b"].rect, RIGHT)
        pair = window_pairs.load_pairs()[0]
        self.assertEqual(self.spawned, [("restore", pair["id"], "placed")])
        self.assertEqual([(i, k) for i, k, _n in self.jobs[0].steps], [("b", "5"), ("a", "2")], "az aktív marad elöl")

    def test_partner_beside_moves_from_its_place(self):
        self.live._places = {"a": wm.Place((0, 0, 500, 400), True), "b": wm.Place((700, 200, 400, 300), True)}
        self.set_wins(win("a", active=True, maximized=False), win("b", maximized=False))
        self.scenes.command("split")
        self.shot()
        self.assertEqual(self.tracks(), [("b", (700.0, 200.0, 400.0, 300.0), RIGHT), ("a", (0.0, 0.0, 500.0, 400.0), LEFT)])
        self.assertFalse(self.scenes.scene.shows)

    def test_no_motion_means_the_old_way(self):
        self.why = "no_anim"
        self.scenes.command("split")
        self.assertEqual((self.live.state, self.spawned, window_pairs.load_pairs()), ("idle", [("split",)], []))
        self.paired()
        self.scenes.command("ratio 0.7")
        self.scenes.command("swap")
        self.assertEqual(self.sent, [{"cmd": "set", "ratio": 0.7}, {"cmd": "swap"}], "az osztó ne várjon hiába")

    def test_late_picture_places_the_windows_anyway(self):
        self.scenes.command("split")
        self.live._give_up("late")
        self.assertEqual((self.live.state, len(self.jobs)), ("idle", 1))

    def test_single_window_goes_beside_the_home_page(self):
        self.set_wins(win("a", active=True))
        self.scenes.command("half right")
        self.shot()
        self.assertEqual(self.tracks(), [("a", WORK, RIGHT)])
        self.assertFalse(self.scenes.scene.shows or self.scenes.scene.divider)

    def test_ratio_and_swap(self):
        self.paired()
        self.scenes.command("ratio 0.7")
        self.shot()
        self.assertEqual([t[1] for t in self.tracks()], [RIGHT, LEFT])
        self.assertEqual(self.tracks()[1][2], (0.0, 0.0, 888.0, 664.0))
        self.live.abort()
        self.scenes.command("swap")
        self.shot()
        self.assertEqual(self.tracks(), [("b", RIGHT, LEFT), ("a", LEFT, RIGHT)], "az aktív halad fölül")
        self.jobs[-1].before()
        pair = window_pairs.load_pairs()[0]
        self.assertEqual((pair["left"]["identifier"], pair["active_side"]), ("b", "right"))
        self.jobs[-1].after()
        self.assertEqual(self.sent, [{"cmd": "restore", "pair_id": pair["id"], "placed": True}])

    def test_pressed_three_times_ends_like_once(self):
        self.scenes.command("split")
        self.scenes.command("split")
        self.shot()
        self.scenes.command("split")
        with mock.patch.object(self.scenes, "split") as again:
            self.scenes.ended()
            again.assert_not_called()
            self.live.state = "scene"
            self.scenes.command("split")
            self.live.state = "idle"
            self.scenes.reset()
            self.scenes.ended()
            again.assert_called_once()

    def test_size_button_ends_the_split(self):
        pair = self.paired()
        self.scenes.command("size")
        self.shot()
        self.assertEqual(self.tracks(), [("b", RIGHT, RIGHT), ("a", LEFT, WORK)], "a másik alatta marad")
        with mock.patch.object(window_pairs, "request_splitter_detach") as off:
            self.jobs[0].before()
        off.assert_called_once()
        self.assertIsNone(window_pairs.find_pair_by_id(window_pairs.load_pairs(), pair["id"]))
        self.assertEqual(self.jobs[0].steps[0][:2], ("a", "max"))

    def test_survivor_grows_when_the_other_disappears(self):
        self.paired()
        self.set_wins(win("b", active=True, maximized=False))
        self.scenes.command("alone b")
        self.shot()
        self.assertEqual((self.tracks(), window_pairs.load_pairs()), ([("b", RIGHT, WORK)], []))

    def test_disappearing_during_another_motion_is_not_lost(self):
        self.paired()
        self.scenes.command("swap")
        self.shot()
        self.scenes.command("alone a")
        self.assertEqual(self.live.state, "scene")
        self.set_wins(win("a", active=True, maximized=False))
        self.live.abort()
        self.scenes.ended()
        self.shot()
        self.assertEqual(self.tracks()[0][0::2], ("a", WORK))

    def test_home_in_the_middle_stops_the_placing(self):
        self.scenes.command("split")
        self.shot()
        self.assertTrue(self.live.press(mock.Mock()))
        self.assertEqual(self.live.state, "fly")
        self.assertTrue(self.jobs[0]._stop, "a lerakott ablakot nem hozza vissza")
        self.live._leave_app.assert_called_once()

    def test_home_waits_if_the_partner_is_already_visible(self):
        self.scenes.command("split")
        self.shot()
        self.scenes.scene.shows["b"].p = 0.5
        self.assertTrue(self.live.press(mock.Mock()))
        self.assertEqual(self.live.state, "scene")
        self.live.abort()
        self.scenes.ended()
        self.live.app.nav.go_home.assert_called_once()

    def test_fullscreen_and_back(self):
        full = (0.0, 0.0, 1280.0, 720.0)
        self.scenes.command("full")
        self.shot()
        t = self.scenes.scene.tracks[0]
        self.assertEqual((t.src.rect, t.dst), (WORK, wm.Pose(full, 0.0, 0.0, 1.0)))
        self.assertEqual((self.scenes.scene.dock[2:], self.jobs[0].steps[0][1]), ((1.0, 0.0), "full"))
        self.live.abort()
        self.set_wins(win("a", active=True, fullscreen=True), win("b"))
        self.scenes.forget(self.wins)
        self.assertIsNotNone(self.scenes._head)
        self.scenes.command("unfull")
        self.shot()
        t = self.scenes.scene.tracks[0]
        self.assertEqual((t.src.rect, t.dst.rect, self.scenes.scene.dock[2:]), (full, WORK, (0.0, 1.0)))
        self.assertEqual(self.jobs[1].steps[0][1], "unfull")
        self.assertIsNone(self.scenes._head, "a fejléc képe nem marad a memóriában")

    def test_android_is_left_alone(self):
        self.set_wins(win("a", active=True, app_id="waydroid.x"), win("b"))
        self.scenes.command("full")
        self.scenes.command("split")
        self.assertEqual((self.live.state, self.jobs, self.spawned), ("idle", [], [("split",)]))

    def test_lowered_pair_appears_in_place(self):
        pair = self.paired()
        self.running = False
        for w in self.wins:
            w["minimized"] = True
        done = mock.Mock()
        self.assertTrue(self.scenes.reopen(pair, done))
        self.assertEqual((self.tracks(), [s.rect for s in self.scenes.scene.shows.values()]), ([], [LEFT, RIGHT]))
        done.assert_called_once()

    def test_survivor_not_on_its_half_is_not_moved_from_there(self):
        self.paired()
        self.set_wins(win("b", active=True, maximized=False))
        with mock.patch.object(wm.pth_toplevels, "query_toplevel_size", lambda **_k: (843, 393)):
            self.scenes.command("alone b")
        self.assertEqual((self.live.state, self.jobs[0].steps), ("idle", [("b", "max", None)]))

    def test_what_waited_for_a_late_picture_still_happens(self):
        self.scenes.command("split")
        then = mock.Mock()
        self.scenes.later(then)
        self.live._give_up("late")
        then.assert_called_once()

    def test_leaving_fullscreen_to_the_home_page_keeps_the_pair_lowered(self):
        pair = self.paired()
        for lowered, restored in ((True, 0), (False, 1)):
            window_pairs.update_pair(pair["id"], fullscreen_side="left")
            got = window_pairs.reconcile_with_windows([dict(w, minimized=lowered) for w in self.wins])
            self.assertEqual((len(got["restore_from_fs"]), got["pairs"][0]["minimized"]), (restored, lowered))

    def test_fullscreen_member_returns_beside_its_partner(self):
        self.paired()
        self.set_wins(win("a", active=True, maximized=False, fullscreen=True), win("b", maximized=False))
        self.running = False
        self.scenes.command("unfull")
        self.shot()
        self.assertEqual(self.tracks()[0][2], LEFT)
        self.assertTrue(self.scenes.scene.divider and self.scenes.scene.strip, "az újrainduló osztóig a csík látszik")

    def test_closing_one_of_the_pair(self):
        pair, log = self.paired(), []
        wm.GLib.idle_add = lambda fn, *a, **_k: fn(*a)
        with mock.patch.object(wm.threading, "Thread", lambda target, args=(), **_k: mock.Mock(start=lambda: target(*args))), \
                mock.patch.object(wm.pth_toplevels, "query_toplevel_size", lambda **_k: (1280, 620)):
            for gone, want in ((False, (["marad"], "idle")), (True, (["kész"], "scene"))):
                log.clear()
                self.jobs.clear()
                self.assertTrue(self.scenes.outlive(self.wins[0], {"identifier": "b"}, pair, lambda g=gone: g,
                                                    lambda: log.append("kész"), lambda: log.append("marad"), mock.Mock()))
                self.shot()
                self.jobs[0]()
                self.assertEqual((log, self.live.state), want)
        self.assertTrue(self.scenes.scene.tracks[0].gone)
        self.assertEqual(self.tracks()[1], ("b", RIGHT, WORK))


class SplitterTest(unittest.TestCase):
    def _splitter(self):
        s = splitter.Splitter.__new__(splitter.Splitter)
        s.GLib, s._asked = mock.Mock(), 0
        s.GLib.timeout_add.return_value = 7
        return s

    def test_asks_the_interface_and_falls_back(self):
        s, plain = self._splitter(), mock.Mock()
        with mock.patch.object(splitter.pth_toplevels, "ask_ui", return_value=False):
            s._ask("swap", plain)
        plain.assert_called_once()
        with mock.patch.object(splitter.pth_toplevels, "ask_ui", return_value=True):
            s._ask("swap", plain)
        plain.assert_called_once()
        s.GLib.timeout_add.call_args[0][1]()
        self.assertEqual(plain.call_count, 2, "ha a felület lefagyott, az osztó maga vált")

    def test_waits_until_the_windows_are_placed(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td}):
            os.makedirs(os.path.join(td, "pi5-touch-home"))
            splitter.mark_placed("")
            self.assertFalse(splitter.wait_placed("p1", 0.03))
            splitter.mark_placed("p1")
            self.assertTrue(splitter.wait_placed("p1", 0.03))


if __name__ == "__main__":
    unittest.main()
