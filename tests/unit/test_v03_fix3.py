"""v0.3 javító kör 3 (v03-fix3) tiszta egységtesztjei: ablakkezelési regresszió (GTK / Wayland nélkül)."""
import unittest

import _helpers  # noqa: F401
import fullscreen_edge
import fullscreen_watch
import osk_proxy


class TestEnterBlocked(unittest.TestCase):
    """Az app fs=0 → 1 váltása csak nyugalmi állapotban kapcsolhat labwc teljes képernyőre."""

    LAND = (1280, 620, True)

    def test_fresh_mode_change_blocks(self):
        blocked, why = fullscreen_watch.enter_blocked(0.4, False, (1280, 620), self.LAND)
        self.assertTrue(blocked)
        self.assertIn("ablakmód", why)
        blocked, _ = fullscreen_watch.enter_blocked(
            fullscreen_watch.FS_ENTER_GRACE_S - 0.1, False, (1280, 620), self.LAND)
        self.assertTrue(blocked)

    def test_splitter_blocks(self):
        blocked, why = fullscreen_watch.enter_blocked(60.0, True, (630, 618), (630, 618, False))
        self.assertTrue(blocked)
        self.assertIn("osztó", why)

    def test_prepare_nudge_size_blocks(self):
        # A W-A-f előkészítő W×(H-4) mérete (1280×716) nem nyugalmi ablakméret
        blocked, why = fullscreen_watch.enter_blocked(60.0, False, (1280, 716), self.LAND)
        self.assertTrue(blocked)
        self.assertIn("1280x716", why)

    def test_steady_state_allows(self):
        self.assertEqual(fullscreen_watch.enter_blocked(60.0, False, (1280, 620), self.LAND), (False, ""))
        self.assertEqual(fullscreen_watch.enter_blocked(None, False, None, None), (False, ""))
        # A Waydroid a felezett ablaknál pár px-lel kisebbet jelent (626 vs 630): még nyugalmi
        self.assertFalse(fullscreen_watch.enter_blocked(60.0, False, (626, 618), (630, 618, False))[0])

    def test_negative_age_ignored(self):
        # Óraugrás (jövőbeli mtime) ne tartsa örökre zárva a figyelőt
        self.assertFalse(fullscreen_watch.enter_blocked(-5.0, False, (1280, 620), self.LAND)[0])


class TestDecideTransition(unittest.TestCase):
    def test_transition_turns_enter_into_new_baseline(self):
        st = {"auto": False, "android_fs": False, "suppressed": False}
        action, new = fullscreen_watch.decide(st, True, False, transition=True)
        self.assertIsNone(action)
        self.assertIs(new["android_fs"], True)
        self.assertFalse(new["auto"])
        # A következő (változatlan) fs=1 sem kapcsol utólag: nincs „késői” hamis belépés
        action2, _ = fullscreen_watch.decide(new, True, False)
        self.assertIsNone(action2)

    def test_without_transition_enter_still_works(self):
        st = {"auto": False, "android_fs": False, "suppressed": False}
        action, new = fullscreen_watch.decide(st, True, False)
        self.assertEqual(action, "enter")
        self.assertTrue(new["auto"])

    def test_exit_not_blocked_by_transition(self):
        st = {"auto": True, "android_fs": True, "suppressed": False}
        action, _ = fullscreen_watch.decide(st, False, True, transition=True)
        self.assertEqual(action, "exit")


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
