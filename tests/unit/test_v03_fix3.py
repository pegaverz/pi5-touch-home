"""v0.3 javító kör 3 (v03-fix3) tiszta egységtesztjei: ablakkezelési regresszió (GTK / Wayland nélkül)."""
import unittest

import _helpers  # noqa: F401
import fullscreen_edge
import fullscreen_watch
import osk_proxy
import splitter


class TestDecideBasic(unittest.TestCase):
    def test_enter_and_exit(self):
        st = {"auto": False, "android_fs": False, "suppressed": False}
        action, new = fullscreen_watch.decide(st, True, False)
        self.assertEqual(action, "enter")
        self.assertTrue(new["auto"])
        action2, _ = fullscreen_watch.decide(new, False, True)
        self.assertEqual(action2, "exit")


class TestOskStillShrunk(unittest.TestCase):
    def test_restore_only_our_own_shrink(self):
        orig = (1280, 620)
        self.assertTrue(osk_proxy.still_shrunk((1280, 270), orig))
        self.assertTrue(osk_proxy.still_shrunk((1278, 270), orig))

    def test_splitter_or_user_resize_skips_restore(self):
        orig = (1280, 620)
        self.assertFalse(osk_proxy.still_shrunk((630, 618), orig))     # osztó: fél szélesség
        self.assertFalse(osk_proxy.still_shrunk((1280, 620), orig))    # már visszaállt
        self.assertFalse(osk_proxy.still_shrunk((1280, 600), orig))    # csak pár px eltérés
        self.assertFalse(osk_proxy.still_shrunk(None, orig))
        self.assertFalse(osk_proxy.still_shrunk((1280, 270), (0, 0)))

    def test_splitter_running_is_safe_without_runtime(self):
        self.assertIsInstance(osk_proxy.splitter_running(), bool)


class TestSplitterPlacementOrder(unittest.TestCase):
    def test_without_android_left_keeps_focus(self):
        handles = {2: {"app_id": "org.gnome.TextEditor"}, 4: {"app_id": "chromium"}, 3: {}}
        steps = splitter.placement_steps(handles, 2, 4, 3, 0.7)
        self.assertEqual([s[0] for s in steps], [2, 4, 3, 2])
        self.assertTrue(all(s[1] in "123456789" for s in steps[:3]))


class TestEdgeStripFresh(unittest.TestCase):
    def test_no_gtk_means_inactive_and_no_window(self):
        # GTK / Wayland nélkül (unit teszt) a figyelő nem épít ablakot és nem dob kivételt
        w = fullscreen_edge.FullscreenEdgeWatch(None)
        self.assertIsNone(w.win)
        w._set_active(True)
        self.assertIsNone(w.win)
        w._set_active(False)
        self.assertIsNone(w.win)


if __name__ == "__main__":
    unittest.main()
