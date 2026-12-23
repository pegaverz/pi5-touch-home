"""A sáv gombjai: a koppintás elsüti, a gombról indított húzás nem."""
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import _helpers
import bar_touch
import nav
import osk_proxy
import waybar_nav

GEOM = {"sw": 1280, "sh": 720, "bar_h": 56}


class Finger:
    """1920×1080-as nyers kijelző; a helyek a 1280×720-as képernyő képpontjai."""

    def __init__(self, geom=None):
        self.settled, self.homes = [], []
        self.bt = bar_touch.BarTouch(dict(geom or GEOM), on_settled=lambda: self.settled.append(1),
                                     on_home=lambda: self.homes.append(1))
        self.panel, self.n = bar_touch.Panel((0, 1920), (0, 1080)), 0

    def send(self, t, *evs):
        for code, v in evs:
            self.bt.feed(self.panel, t, bar_touch.EV_ABS, code, v)
        self.bt.feed(self.panel, t, bar_touch.EV_SYN, bar_touch.SYN_REPORT, 0)

    def pos(self, x, y):
        return (bar_touch.MT_X, round(x * 1.5)), (bar_touch.MT_Y, round(y * 1.5))

    def down(self, t, x, y, slot=0):
        self.n += 1
        self.send(t, (bar_touch.MT_SLOT, slot), (bar_touch.MT_ID, self.n), *self.pos(x, y))

    def move(self, t, x, y, slot=0):
        self.send(t, (bar_touch.MT_SLOT, slot), *self.pos(x, y))

    def up(self, t, slot=0):
        self.send(t, (bar_touch.MT_SLOT, slot), (bar_touch.MT_ID, -1))


class VerdictTest(unittest.TestCase):
    def test_tap_with_a_small_tremble_fires_on_release(self):
        f = Finger()
        f.down(10.0, 1077, 691)
        t = f.bt.lookup(10.01)
        self.assertIsNone(t.verdict(), "lent az ujj: még nem dőlt el")
        f.move(10.05, 1087, 680)
        self.assertIsNone(t.verdict())
        f.up(10.1)
        self.assertIs(t.verdict(), True)

    def test_swipe_never_fires_even_if_the_finger_returns(self):
        f = Finger()
        f.down(10.0, 1077, 691)
        t = f.bt.lookup(10.01)
        f.move(10.05, 1077, 660)
        self.assertIs(t.verdict(), False, "már húzás közben eldől")
        f.move(10.1, 1077, 691)
        f.up(10.2)
        self.assertIs(t.verdict(), False, "a gomb fölött felengedve is húzás marad")

    def test_late_command_still_finds_its_own_touch(self):
        f = Finger()
        f.down(10.0, 640, 691)
        f.move(10.05, 640, 500)
        f.up(10.1)
        self.assertIs(f.bt.lookup(10.4).verdict(), False)
        f.down(10.5, 561, 691)
        f.up(10.55)
        self.assertIs(f.bt.lookup(10.51).verdict(), True, "a húzás utáni koppintás él")
        self.assertIs(f.bt.lookup(10.02).verdict(), False, "az előző gomb parancsa a saját érintését kapja")

    def test_mouse_and_programs_are_not_held_back(self):
        f = Finger()
        self.assertIsNone(f.bt.lookup(5.0))
        f.down(10.0, 640, 691)
        f.up(10.1)
        self.assertIsNone(f.bt.lookup(12.0), "a régi érintés nem számít")
        f.down(20.0, 640, 300)
        self.assertIsNone(f.bt.lookup(20.05), "az ujj nem a sávon van")

    def test_second_finger_on_the_bar(self):
        f = Finger()
        f.down(10.0, 300, 300)
        f.move(10.1, 300, 100)
        f.down(10.2, 640, 691, slot=1)
        t = f.bt.lookup(10.21)
        f.up(10.3, slot=1)
        self.assertIs(t.verdict(), True, "a másik ujj görgetése nem számít")

    def test_same_scale_on_every_resolution(self):
        for sw, sh, bar in ((1920, 1080, 84), (1280, 720, 56)):
            f = Finger({"sw": sw, "sh": sh, "bar_h": bar})
            f.down(10.0, 640, 691)
            t = f.bt.lookup(10.0)
            f.move(10.1, 640, 670)
            self.assertFalse(t.moved)
            f.move(10.2, 640, 664)
            self.assertTrue(t.moved)

    def test_lost_events_cancel_the_press(self):
        f = Finger()
        f.down(10.0, 1077, 691)
        t = f.bt.lookup(10.0)
        f.bt.feed(f.panel, 10.1, bar_touch.EV_SYN, bar_touch.SYN_DROPPED, 0)
        self.assertIs(t.verdict(), False)
        self.assertTrue(f.settled)


class TopOfTheBarTest(unittest.TestCase):
    """A sáv 56 egység magas, a lisgd szélsávja 50: a fölső csíkról indított felhúzás is Kezdőlap."""

    def _swipe(self, y0, y1, dur=0.2, dx=0):
        f = Finger()
        f.down(10.0, 640, y0)
        f.move(10.0 + dur / 2, 640 + dx, y1)
        f.up(10.0 + dur)
        return len(f.homes)

    def test_only_the_strip_lisgd_does_not_see(self):
        self.assertEqual(self._swipe(667, 400), 1)
        self.assertEqual(self._swipe(691, 400), 0, "ezt a lisgd intézi, kétszer ne szóljon")
        self.assertEqual(self._swipe(640, 400), 0, "nem a sávról indult")
        self.assertEqual(self._swipe(667, 620), 0, "rövid")
        self.assertEqual(self._swipe(667, 400, dur=3.0), 0, "lassú")
        self.assertEqual(self._swipe(667, 590, dx=400), 0, "oldalra")

    def test_fullscreen_app_keeps_its_own_swipe(self):
        with mock.patch.object(nav, "go_home", return_value=0) as home, \
                mock.patch.object(nav, "active_fullscreen_window", return_value={"app_id": "x"}) as fs:
            nav.edge_gesture("bar")
            home.assert_not_called()
            fs.return_value = None
            nav.edge_gesture("bar")
            home.assert_called_once_with(source="gesture-bottom")


@unittest.skipUnless(hasattr(socket, "AF_UNIX") and os.path.exists("/proc/self/stat"), "csak Linuxon")
class ServerTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PTH_TEST", None)

    def _ask(self, f, act):
        out = []
        th = threading.Thread(target=lambda: out.append(bar_touch.tapped(timeout=3.0)))
        th.start()
        time.sleep(0.15)
        self.assertEqual(out, [], "az ujj még lent van")
        act()
        f.bt.rescan()       # a próbaujj nem eszközfájl: ez ébreszti a szálat
        th.join(3.0)
        return out[0]

    def test_without_the_server_the_button_works(self):
        self.assertTrue(bar_touch.tapped())

    def test_answers(self):
        f = Finger()
        with mock.patch.object(f.bt, "_open"):
            f.bt.start()
            self.assertTrue(bar_touch.tapped(), "egér: azonnal")
            t0 = bar_touch.process_start()
            f.down(t0, 640, 691)
            self.assertTrue(self._ask(f, lambda: f.up(t0 + 0.1)))
            f.down(t0 + 0.01, 640, 691)
            self.assertFalse(self._ask(f, lambda: f.move(t0 + 0.2, 640, 500)))


class ButtonsAskFirstTest(unittest.TestCase):
    def test_no_button_acts_on_a_swipe(self):
        for call in (lambda: nav.go_home(), lambda: nav.go_back(), lambda: nav.close_active(),
                     waybar_nav.cmd_switcher, waybar_nav.cmd_quick_settings):
            with mock.patch.object(bar_touch, "tapped", return_value=False) as asked, \
                    mock.patch.object(waybar_nav, "app_x_wait", return_value=0.0), \
                    mock.patch.object(waybar_nav, "_activate_launcher_action") as act, \
                    mock.patch.object(nav, "_run_cmd") as run, \
                    mock.patch.object(nav, "close_own_osk") as osk, \
                    mock.patch.object(nav.pth_toplevels, "close_window") as close, \
                    mock.patch.object(nav.pth_event_log, "log_event") as log:
                self.assertEqual(call(), 0)
                asked.assert_called_once()
                for m in (act, run, osk, close, log):
                    m.assert_not_called()

    def test_gestures_and_keys_do_not_wait(self):
        for src in ("gesture-bottom", "keybind"):
            with mock.patch.object(bar_touch, "tapped") as asked:
                self.assertTrue(nav._bar_tapped(src))
                asked.assert_not_called()

    def test_keyboard_button_sends_the_time_of_the_press(self):
        with open(os.path.join(_helpers.REPO, "config.sh"), encoding="utf-8") as f:
            self.assertIn('send_osk_ctl("toggle", at=bar_touch.process_start())', f.read())
        self.assertTrue(callable(osk_proxy.pth_bar_touch.BarTouch))


if __name__ == "__main__":
    unittest.main()
