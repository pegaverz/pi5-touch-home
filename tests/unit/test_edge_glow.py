"""27b: a bal és a jobb szél fénye – határok, szín, mikor ne, és a fény útja az időben."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _helpers
import bar_touch
import edge_glow as eg
import osk_proxy
import waybar_nav
from test_bar_touch import Finger
from test_round26 import Lisgd

HOME = {"page": "home", "menu": False}
APP = {"id": 1, "app_id": "org.gnome.Nautilus", "title": "x", "active": True, "minimized": False, "fullscreen": False}


def _swipe(x0, y0, x1, y1, ms=200, width=1280):
    t = bar_touch.Touch(10.0, x0, y0)
    t.move(x1, y1)
    t.up = 10.0 + ms / 1000.0
    return eg.Swipe(t, width)


class SameLimitsAsLisgdTest(unittest.TestCase):
    def test_every_swipe_agrees(self):
        """A fény pontosan akkor erős, amikor a lisgd a valódi beállításaival Visszát küldene."""
        g, backs = Lisgd(), 0
        for x0, sign in ((0, 1), (50, 1), (51, 1), (1280, -1), (1230, -1), (1229, -1)):
            for dx in (-80, 0, 30, 64, 65, 69, 70, 71, 200, 600):
                for dy in (-300, -90, -40, -29, 0, 25, 29, 31, 84, 86, 260):
                    for ms in (30, 1999, 2000, 2600):
                        x1, y1 = x0 + sign * dx, 360 + dy
                        cmd = g.swipe(x0, 360, x1, y1, ms)
                        sw = _swipe(x0, 360, x1, y1, ms)
                        lit = sw.side is not None and sw.measure(99.0)[2]
                        back = cmd is not None and cmd[0] == "back"
                        backs += back
                        self.assertEqual(lit, back, (x0, dx, dy, ms))
                        if back:
                            self.assertEqual(cmd[-1], f"gesture-{sw.side}")
        self.assertGreater(backs, 50)

    def test_wide_screen_uses_the_real_right_edge(self):
        self.assertEqual(_swipe(1700, 300, 1600, 300, width=1706).side, "right")
        self.assertIsNone(_swipe(1275, 300, 1100, 300, width=1706).side)


class KindTest(unittest.TestCase):
    def _kind(self, nav=None, win=None, **kw):
        return eg.light_kind(dict(HOME, **(nav or {})), [dict(APP, **win)] if win is not None else [], **kw)

    def test_gray_only_on_the_bare_home_page(self):
        self.assertEqual(self._kind(), "idle")
        for nav in ({"page": "settings"}, {"page": "first_run"}, {"menu": True}, {"qs_open": True}, {"switcher_open": True}):
            self.assertEqual(self._kind(nav), "go", nav)
        self.assertEqual(self._kind(osk_open=True), "go")
        self.assertEqual(self._kind(win={"active": False}), "go", "látszik egy app: nem biztos")
        self.assertEqual(eg.light_kind({"page": "home"}, []), "go", "nem tudni, van-e nyitott menü")
        self.assertEqual(eg.light_kind(HOME, None), "go", "nem tudni, mi van elöl")
        self.assertEqual(self._kind(win={"minimized": True, "active": False}), "idle")

    def test_apps(self):
        self.assertEqual(self._kind(win={}), "go")
        self.assertEqual(self._kind(win={"app_id": "waydroid.com.android.settings"}), "go")
        for aid in ("chromium", "chrome-music.youtube.com__-Default"):
            self.assertIsNone(self._kind(win={"app_id": aid}), "ott a böngésző nyila látszik")
            self.assertEqual(self._kind(win={"app_id": aid}, osk_open=True), "go", "a billentyűzetet zárja")
            self.assertEqual(self._kind(win={"app_id": aid, "fullscreen": True}), "go", "a teljes képernyőből lép ki")
            self.assertEqual(self._kind({"qs_open": True}, win={"app_id": aid}), "go")

    def test_frame_and_clean_lock(self):
        self.assertIsNone(self._kind(blocked=True))
        self.assertIsNone(self._kind(blocked=True, osk_open=True))
        self.assertIsNone(self._kind({"page": "clean"}))

    def test_home_menus_reach_the_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "nav-state.json")
            self.assertTrue(waybar_nav.read_launcher_state(p)["menu"])
            for menu in (True, False):
                waybar_nav.write_launcher_state("home", path=p, notify=False, menu=menu)
                self.assertIs(waybar_nav.read_launcher_state(p)["menu"], menu)


class LightTest(unittest.TestCase):
    def _run(self, light, t0, secs):
        out = []
        for i in range(round(secs / 0.01) + 1):
            out.append(light.step(t0 + i * 0.01))
            if light.done:
                break
        return out

    def _light(self, dx, dy=0, **kw):
        t = bar_touch.Touch(10.0, 5, 300)
        t.move(5 + dx, 300 + dy)
        return eg.Light(eg.Swipe(t, 1280), **kw), t

    def test_shape_is_the_chosen_one(self):
        rx, ry, a, sw, sh = eg.shape(130)
        w = 150 * (1 - 2.718281828 ** -1)
        for got, want in ((rx, 0.4 * w), (ry, 60 + 0.5 * w), (a, 0.62), (sw, 4), (sh, 0.8 * w)):
            self.assertAlmostEqual(got, want, places=5)
        self.assertAlmostEqual(eg.shape(25)[2], 0.31)
        rx, _ry, a, sw, _sh = eg.shape(130, 1.0)
        self.assertAlmostEqual(rx, 0.5 * w, places=5)
        self.assertAlmostEqual(a, 0.92)
        self.assertEqual(sw, 6.0)

    def test_strong_when_enough_and_weak_again_when_the_finger_returns(self):
        light, t = self._light(60)
        self.assertAlmostEqual(self._run(light, 10.1, 0.2)[-1][0][2], 0.62)
        t.move(105, 320)
        got = self._run(light, 10.3, 0.2)[-1]
        self.assertAlmostEqual(got[0][2], 0.92)
        self.assertEqual(got[1], 320)
        t.move(45, 320)
        self.assertLess(self._run(light, 10.5, 0.2)[-1][0][2], 0.62)
        t.move(6, 320)
        self.assertIsNone(light.step(10.8))

    def test_slow_and_slanted_swipes_fade_with_the_finger_still_down(self):
        light, t = self._light(150)
        self.assertIsNotNone(self._run(light, 11.5, 0.3)[-1])
        self.assertIsNone(self._run(light, 12.0, 0.4)[-1])
        self.assertFalse(light.done, "az ujj még lent van")
        light, t = self._light(100, 60)
        self.assertLess(self._run(light, 10.1, 0.4)[-1][2], 0.7)
        t.move(30, 700)
        self.assertIsNone(self._run(light, 10.6, 0.4)[-1], "görgetés a szélen")

    def test_release(self):
        light, t = self._light(150)
        self._run(light, 10.0, 0.2)
        t.up = 10.2
        out = self._run(light, 10.2, 1.0)
        self.assertAlmostEqual(len(out) * 0.01, 0.18, delta=0.03)
        self.assertEqual(out[1][0], out[-2][0], "érvényes: a helyén tűnik el")
        light, t = self._light(60)
        self._run(light, 10.0, 0.2)
        t.up = 10.2
        out = [f for f in self._run(light, 10.2, 1.0) if f]
        self.assertLess(out[-1][0][0], out[0][0][0] / 3, "érvénytelen: visszahúzódik")
        self.assertLess(len(out), 25)

    def test_gray_never_gets_strong(self):
        light, _t = self._light(200, gray=True)
        got = self._run(light, 10.0, 0.4)[-1]
        self.assertAlmostEqual(got[0][2], 0.62)
        self.assertEqual(got[2], eg.GRAY_ALPHA)

    def test_without_animations_nothing_moves(self):
        light, t = self._light(60, animate=False)
        self.assertIsNone(light.step(10.1))
        t.move(120, 310)
        first = light.step(10.2)
        t.move(300, 340)
        self.assertEqual(light.step(10.3), first)
        self.assertFalse(light.busy)
        t.up = 10.4
        self.assertIsNone(light.step(10.4))
        self.assertTrue(light.done)

    def test_a_tap_on_the_edge_shows_nothing(self):
        light, t = self._light(2)
        self.assertIsNone(light.step(10.0))
        t.up = 10.1
        self.assertIsNone(light.step(10.1))
        self.assertTrue(light.done)


class FeedTest(unittest.TestCase):
    """A bar_touch olvasójából: csak a szélről indult, egyetlen ujj számít."""

    def setUp(self):
        self.glow = eg.EdgeGlow("wayland-x", {"sw": 1280, "sh": 720}, lambda: "go")
        self.f = Finger()
        self.f.bt.on_frame = self.glow.feed

    def test_edge_only(self):
        self.f.down(10.0, 300, 300)
        self.f.move(10.1, 500, 300)
        self.assertIsNone(self.glow.swipe)
        self.f.up(10.2)
        self.f.down(11.0, 1278, 300)
        self.f.move(11.1, 1100, 305)
        self.assertEqual(self.glow.swipe.side, "right")
        d, y, valid, _p = self.glow.swipe.measure(11.1)
        self.assertTrue(valid)
        self.assertAlmostEqual(d, 178, delta=1)
        self.assertAlmostEqual(y, 305, delta=1)

    def test_second_finger_cancels_until_all_are_up(self):
        self.f.down(10.0, 5, 300)
        self.f.move(10.1, 120, 300)
        self.f.down(10.2, 600, 300, slot=1)
        first = self.glow.swipe
        self.assertFalse(first.measure(10.2)[2])
        self.f.up(10.3)
        self.f.down(10.4, 5, 300)
        self.assertIs(self.glow.swipe, first, "a másik ujj még lent van")
        self.f.up(10.5)
        self.f.up(10.5, slot=1)
        self.f.down(10.6, 5, 300)
        self.assertIsNot(self.glow.swipe, first)

    def test_the_thread_sleeps_on_other_touches(self):
        with mock.patch.object(eg.os, "write") as wake:
            self.f.down(10.0, 5, 300)
            self.f.up(10.1)
            self.assertEqual(wake.call_count, 2)
            self.f.down(11.0, 500, 300)
            self.f.move(11.1, 500, 200)
            self.f.up(11.2)
            self.assertEqual(wake.call_count, 2)


class MarkerTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        os.makedirs(os.path.join(d.name, "pi5-touch-home"))
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d.name})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(setattr, eg, "_h_drag_noted", -1e9)
        eg._h_drag_noted = -1e9

    def test_slider_drag(self):
        self.assertFalse(eg.h_dragging())
        eg.note_h_drag()
        self.assertTrue(eg.h_dragging())
        self.assertFalse(eg.h_dragging(time.time() + eg.H_DRAG_FRESH_S + 0.1))

    @unittest.skipUnless(os.path.isdir("/proc/self"), "csak Linuxon")
    def test_clean_lock_counts_only_while_it_runs(self):
        self.assertFalse(eg.clean_locked())
        code = "import edge_glow, sys; edge_glow.note_clean_lock(); print(1, flush=True); sys.stdin.read()"
        p = subprocess.Popen([sys.executable, "-c", code, "clean_lock.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             env=dict(os.environ, PYTHONPATH=os.path.join(_helpers.REPO, "src")))
        p.stdout.readline()
        self.assertTrue(eg.clean_locked())
        p.communicate(timeout=10)
        self.assertFalse(eg.clean_locked())


class WiringTest(unittest.TestCase):
    def test_textures(self):
        left, right = eg.glow_texture("#131516"), eg.glow_texture("#131516", mirrored=True)
        mid = eg.TEX_H // 2 * eg.TEX_W * 4
        self.assertGreater(left[mid + 3], 245)
        self.assertEqual(left[mid + (eg.TEX_W - 1) * 4 + 3], 0)
        self.assertEqual(right[mid + (eg.TEX_W - 1) * 4:mid + eg.TEX_W * 4], left[mid:mid + 4])
        self.assertTrue(all(max(left[i:i + 3]) <= left[i + 3] for i in range(0, len(left), 4)), "előszorzott")

    def test_installed_and_wired(self):
        self.assertIs(osk_proxy.pth_edge_glow, eg)
        for rel in ("config.sh", "src/pi5-touch-home-check", "tests/upload.sh"):
            with open(os.path.join(_helpers.REPO, rel), encoding="utf-8") as f:
                self.assertIn("edge_glow.py", f.read(), rel)


if __name__ == "__main__":
    unittest.main()
