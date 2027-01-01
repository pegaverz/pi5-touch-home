"""27c: élő kép az alulról felhúzáshoz – mikor indul, mikor elég, hogyan mozog, mikor marad ki."""
import inspect
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import _helpers
import bar_touch
import live_home as lh
import navigation
from test_bar_touch import Finger
from test_round26 import Lisgd


class LimitsTest(unittest.TestCase):
    def test_whatever_lisgd_takes_home_is_enough(self):
        """A lisgd „haza” ítélete után az élő kép sem ugorhat vissza, és fordítva: elég, amit a lisgd is elfogad."""
        g, homes = Lisgd(), 0
        for x0 in (200, 640, 1100):
            for y0 in (671, 700, 719):
                for dx in (-160, -80, -30, 0, 30, 64, 80, 160):
                    for rise in (-20, 10, 28, 40, 64, 66, 69, 70, 71, 120, 300, 600):
                        cmd = g.swipe(x0, y0, x0 + dx, y0 - rise, 300)
                        home = cmd == ["edge-bottom"]
                        homes += home
                        self.assertEqual(lh.enough(dx, rise), home, (x0, y0, dx, rise))
        self.assertGreater(homes, 100)

    def test_slow_pull_is_enough_too(self):
        self.assertIsNone(Lisgd().swipe(640, 700, 640, 400, 2600))
        self.assertTrue(lh.enough(0, 300), "az időnek nincs szerepe")

    def test_starts_only_on_a_visible_upward_move(self):
        for dx, rise in ((0, 0), (0, 6), (5, 11), (40, 13), (0, -30), (200, 30)):
            self.assertFalse(lh.starts(dx, rise), (dx, rise))
        for dx, rise in ((0, 12), (10, 14), (-25, 20)):
            self.assertTrue(lh.starts(dx, rise), (dx, rise))


class MotionTest(unittest.TestCase):
    W, H = 1280, 664

    def test_shrinks_with_the_finger(self):
        f = lh.drag_frame(640, 700, 640, 700, self.W, self.H)
        self.assertEqual((f.card, f.radius, f.zoom, f.dark), ((0, 0, self.W, self.H), 0, 1.08, 0.6))
        f = lh.drag_frame(640, 700, 640, 180, self.W, self.H)
        self.assertAlmostEqual(f.card[2] / self.W, 0.38)
        self.assertAlmostEqual(f.zoom, 1.0)
        self.assertAlmostEqual(f.dark, 0.0)
        self.assertEqual(lh.drag_frame(640, 700, 640, 40, self.W, self.H).card[2], f.card[2], "tovább nem kisebb")

    def test_finger_stays_on_the_picture(self):
        for x0 in (30, 640, 1250):
            for d in range(40, 640, 20):
                for dx in (-200, 0, 200):
                    x, y = x0 + dx, 712 - d
                    left, top, w, h = lh.drag_frame(x0, 712, x, y, self.W, self.H).card
                    self.assertTrue(left <= x <= left + w, (x0, d, dx))
                    self.assertTrue(top <= y <= top + h + 48, (x0, d, dx))      # az indulás a képen kívül, a sávon van

    def test_same_on_every_resolution(self):
        a = lh.drag_frame(640, 700, 700, 500, 1280, 664)
        b = lh.drag_frame(640, 700, 700, 500, 1920, 996, k=1.5)
        for u, v in zip(a.card, b.card, strict=True):
            self.assertAlmostEqual(u * 1.5, v)

    def test_flies_into_the_tile_or_to_the_middle(self):
        s = lh.drag_frame(640, 700, 700, 500, self.W, self.H)
        self.assertEqual(lh.fly_frame(s, 0.0, self.W, self.H, (900, 560, 64, 64)).card, s.card)
        end = lh.fly_frame(s, 1.0, self.W, self.H, (900, 560, 64, 64))
        for got, want in zip((*end.card, end.zoom, end.dark, end.alpha), (900, 560, 64, 64, 1, 0, 0), strict=True):
            self.assertAlmostEqual(got, want, places=3)
        x, y, w, h = lh.fly_frame(s, 1.0, self.W, self.H).card
        self.assertAlmostEqual(x + w / 2, self.W / 2)
        self.assertAlmostEqual(y + h / 2, self.H / 2)

    def test_cancel_ends_exactly_on_the_app(self):
        s = lh.drag_frame(640, 700, 700, 500, self.W, self.H)
        self.assertEqual(lh.back_frame(s, 0.0, self.W, self.H).card, s.card)
        end = lh.back_frame(s, 1.0, self.W, self.H)
        for got, want in zip((*end.card, end.radius, end.alpha), (0, 0, self.W, self.H, 0, 1), strict=True):
            self.assertAlmostEqual(got, want, places=3)


class PictureTest(unittest.TestCase):
    def test_black_picture(self):
        w, h, stride = 64, 48, 64 * 4
        self.assertTrue(lh.is_black(bytes((0, 0, 0, 255)) * w * h, w, h, stride), "az átlátszatlanság nem számít")
        self.assertFalse(lh.is_black(bytes((0, 40, 0, 255)) * w * h, w, h, stride))


class TileTest(unittest.TestCase):
    TILES = [{"type": "webapp"}, {"type": "android", "package": "a.b"}, {"type": "browser"}]

    def test_own_tile(self):
        def _browser(aid, t):
            return aid == "chromium" and t["type"] == "browser"
        self.assertEqual(lh.tile_index(self.TILES, "waydroid.a.b", "a.b", _browser), 1)
        self.assertEqual(lh.tile_index(self.TILES, "chromium", "", _browser), 2)
        self.assertIsNone(lh.tile_index(self.TILES, "org.gnome.TextEditor", "", _browser))
        self.assertIsNone(lh.tile_index(self.TILES, "waydroid.x.y", "x.y", _browser))


class RefusalTest(unittest.TestCase):
    def test_only_over_an_app(self):
        self.assertIsNone(lh.refusal({"app": True}))
        self.assertEqual(lh.refusal({}), "home", "Kezdőlap, Beállítások: nincs elöl app")
        for key in ("no_layer", "no_anim", "cpu", "first_run", "switcher", "quick_settings", "photo_frame", "clean",
                    "loading", "leaving"):
            self.assertEqual(lh.refusal({"app": True, key: True}), key)


class _Sub:
    def __init__(self):
        self.lines = []

    def sendall(self, data):
        self.lines += [ln.split()[0].decode() for ln in data.splitlines()]


class PublishTest(unittest.TestCase):
    def _finger(self):
        f = Finger()
        s = _Sub()
        f.bt.subs.append(s)
        return f, s

    def test_only_a_finger_from_the_bottom(self):
        f, s = self._finger()
        f.down(10.0, 640, 400)
        f.move(10.1, 640, 200)
        f.up(10.2)
        self.assertEqual(s.lines, [])
        f.down(11.0, 640, 667)
        f.move(11.1, 640, 500)
        f.move(11.2, 640, 500)
        f.up(11.3)
        self.assertEqual(s.lines, ["d", "m", "u"], "álló ujj nem küld semmit")

    def test_second_finger_and_lost_events_cancel(self):
        f, s = self._finger()
        f.down(10.0, 640, 700)
        f.move(10.1, 640, 600)
        f.down(10.2, 300, 300, slot=1)
        f.move(10.3, 640, 500)
        self.assertEqual(s.lines, ["d", "m", "c"])
        f.up(10.4)
        f.up(10.5, slot=1)
        f.down(11.0, 640, 700)
        f.bt.feed(f.panel, 11.1, bar_touch.EV_SYN, bar_touch.SYN_DROPPED, 0)
        self.assertEqual(s.lines[3:], ["d", "c"])

    def test_dead_subscriber_is_dropped(self):
        f = Finger()
        s = mock.Mock()
        s.sendall.side_effect = BrokenPipeError
        f.bt.subs.append(s)
        f.down(10.0, 640, 700)
        self.assertEqual(f.bt.subs, [])

    @unittest.skipUnless(hasattr(socket, "AF_UNIX") and os.path.exists("/proc/self/stat"), "csak Linuxon")
    def test_over_the_real_socket(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            f = Finger()
            with mock.patch.object(f.bt, "_open"):
                f.bt.start()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                    c.settimeout(3.0)
                    c.connect(bar_touch.sock_path())
                    c.sendall(bar_touch.LIVE_HELLO)
                    end = time.monotonic() + 3.0
                    while not f.bt.subs and time.monotonic() < end:
                        time.sleep(0.01)
                    f.down(10.0, 640, 700)
                    self.assertEqual(c.recv(200), b"d 640.00 700.00 10.000000\n")
                end = time.monotonic() + 3.0
                while f.bt.subs and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertEqual(f.bt.subs, [], "a kilépett Kezdőlapot elfelejti")


class FlowTest(unittest.TestCase):
    """Az ujj eseményeiből lett döntés (réteg és kép nélkül)."""

    def setUp(self):
        with mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            self.live = lh.LiveHome(mock.Mock())
        for name in ("_ask_grab", "_fly", "_go_back", "_dock_strip"):
            setattr(self.live, name, mock.Mock())
        self.live._home_texture = mock.Mock(return_value=mock.Mock())
        self.live._show = lambda: (setattr(self.live, "state", "drag"), setattr(self.live, "_far", False))
        self.live._refusal = lambda: None
        self.live.app._current_monitor_size.return_value = (1280, 720)
        for name, new in (("pth_ds", mock.Mock(dp=lambda v: v)), ("GLib", mock.Mock())):
            patch = mock.patch.object(lh, name, new)
            patch.start()
            self.addCleanup(patch.stop)

    def _pull(self, *points, y0=700):
        self.live._down(640, y0, 1.0)
        self.live._tex, self.live._tex_at = "kép", time.monotonic()
        for y in points:
            self.live._move(640, y, 1.1)
        shown = self.live.state == "drag"
        self.live._up(640, points[-1] if points else y0, 1.2)
        return shown, self.live._fly.called, self.live._go_back.called

    def test_pull_goes_home_once(self):
        self.assertEqual(self._pull(680, 500), (True, True, False))

    def test_returned_finger_cancels(self):
        self.live._step = mock.Mock()
        self.live._down(640, 700, 1.0)
        self.live._tex, self.live._tex_at = "kép", time.monotonic()
        self.live._move(640, 400, 1.1)
        self.live._far = True
        self.live._up(640, 695, 1.2)
        self.assertTrue(self.live._go_back.called)
        self.assertFalse(self.live._fly.called)

    def test_tap_and_tremble_show_nothing(self):
        self.assertEqual(self._pull(), (False, False, False))
        self.assertEqual(self._pull(691), (False, False, False))
        self.assertEqual(self.live.state, "idle")

    def test_refused_pull_stays_the_old_one(self):
        self.live._refusal = lambda: "home"
        self.assertEqual(self._pull(500), (False, False, False))

    def test_fullscreen_only_from_the_edge_zone(self):
        self.live._full = True
        self.assertEqual(self._pull(400, y0=667), (False, False, False))

    def test_missing_home_picture(self):
        self.live._home_texture.return_value = None
        self.assertEqual(self._pull(400), (False, False, False), "az app ne látsszon a saját képe mögött")

    def test_late_or_black_picture(self):
        self.live._down(640, 700, 1.0)
        self.live._move(640, 600, 1.1)
        self.assertIsNotNone(self.live._wanted)
        self.live._grabbed(self.live._gen, None)
        self.assertEqual(self.live.state, "idle")


class NavigationTest(unittest.TestCase):
    def test_second_request_of_the_same_swipe(self):
        """A réteg már a Kezdőlapra visz: a lisgd ugyanabból a húzásból jövő kérése nem kell."""
        ctl = navigation.NavigationController.__new__(navigation.NavigationController)
        ctl.app = mock.Mock()
        ctl.app.live_home.busy.return_value = True
        ctl.is_first_run = mock.Mock(side_effect=AssertionError("nem juthat idáig"))
        ctl.go_home(reason="dbus")
        ctl.app.live_home.abort.assert_not_called()

    @unittest.skipIf(navigation.GLib is None, "GTK nélkül")
    def test_leaves_under_the_live_picture(self):
        ctl = navigation.NavigationController.__new__(navigation.NavigationController)
        calls, done = [], threading.Event()
        ctl.app = mock.Mock()
        ctl.app.live_home.scenes.wait_placed = lambda: calls.append("helyén")
        ctl._capture_fg_thumb = lambda **kw: calls.append(("kép", kw["allow_screen"]))
        ctl._focus_launcher_window = lambda: calls.append("fókusz")
        with mock.patch.object(navigation.GLib, "idle_add", side_effect=lambda fn: (fn(), done.set())):
            ctl._leave_under_live([], lambda: calls.append("takar"), lambda: calls.append("lerak"),
                                  lambda: calls.append("kész"))
            self.assertTrue(done.wait(3.0))
        self.assertEqual(calls, ["takar", ("kép", False), "helyén", "lerak", "fókusz", "kész"])

    def _minimizer(self, **live):
        ctl = navigation.NavigationController.__new__(navigation.NavigationController)
        ctl.app = mock.Mock()
        for name, val in {"busy": False, "opening": False, "press": True, **live}.items():
            getattr(ctl.app.live_home, name).return_value = val
        ctl.app.android_splash.is_bare_loading.return_value = False
        ctl.app._toplevel_monitor_wins = []
        ctl.go_home = mock.Mock()
        ctl._cancel_android_splash = mock.Mock(side_effect=InterruptedError("a régi kilépés"))
        return ctl

    def test_minimize_moves_like_the_home_button(self):
        ctl = self._minimizer()
        ctl.minimize_active(source="titlebar")
        ctl.app.live_home.press.assert_called_once()
        with self.assertRaises(InterruptedError):       # késő kép: a mostani kilépés, második próba nélkül
            ctl.app.live_home.press.call_args[0][0]()
        ctl.app.live_home.press.assert_called_once()

    def test_minimize_without_live_picture_is_the_old_one(self):
        with self.assertRaises(InterruptedError):
            self._minimizer(press=False).minimize_active()

    def test_minimize_during_other_motion(self):
        ctl = self._minimizer(busy=True)
        ctl.minimize_active()
        ctl.app.live_home.press.assert_not_called()
        ctl.go_home.assert_not_called()
        ctl = self._minimizer(opening=True)
        ctl.minimize_active()
        ctl.app.live_home.press.assert_not_called()
        ctl.go_home.assert_called_once()

    def test_every_new_view_removes_the_layer(self):
        self.assertIn("self._cancel_live_home()", inspect.getsource(navigation.NavigationController._cancel_exit_cover))


class InstallTest(unittest.TestCase):
    def test_installed_and_checked(self):
        for rel in ("config.sh", "tests/upload.sh", "src/pi5-touch-home-check"):
            with open(os.path.join(_helpers.REPO, rel), encoding="utf-8") as f:
                self.assertIn("/live_home.py", f.read(), rel)


if __name__ == "__main__":
    unittest.main()
