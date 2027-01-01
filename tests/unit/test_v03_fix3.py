"""v0.3 javító kör 3 (v03-fix3) tiszta egységtesztjei: ablakkezelési regresszió (GTK / Wayland nélkül)."""
import unittest

import _helpers  # noqa: F401
import fullscreen_edge
import fullscreen_watch


class TestDecideBasic(unittest.TestCase):
    def test_enter_and_exit(self):
        st = {"auto": False, "android_fs": False, "suppressed": False}
        action, new = fullscreen_watch.decide(st, True, False)
        self.assertEqual(action, "enter")
        self.assertTrue(new["auto"])
        action2, _ = fullscreen_watch.decide(new, False, True)
        self.assertEqual(action2, "exit")


class TestEdgeStripFresh(unittest.TestCase):
    def test_no_gtk_means_inactive_and_no_window(self):
        # GTK / Wayland nélkül (unit teszt) a figyelő nem épít ablakot és nem dob kivételt
        w = fullscreen_edge.FullscreenEdgeWatch(None)
        self.assertFalse(w._supported)
        w.sync()
        self.assertEqual(w.strips, {})
        w.stop()


if __name__ == "__main__":
    unittest.main()
