"""Összes app húzásvezérlő (src/apps_swipe.py) egységtesztjei – GTK és Wayland nélkül."""
import unittest

import _helpers  # noqa: F401
import apps_swipe as sw


class TestAppsSwipeDecisions(unittest.TestCase):
    def test_can_start_swipe_pages_and_edges(self):
        # Kezdőlap középről -> 'up'
        self.assertEqual(sw.can_start_swipe("home", 640, 360, 1280, 664), "up")
        # Összes app tetején -> 'down'
        self.assertEqual(sw.can_start_swipe("apps", 640, 360, 1280, 664, scroll_y_at_start=0.0), "down")
        # Összes app görgetve -> tiltva (a lista görget)
        self.assertIsNone(sw.can_start_swipe("apps", 640, 360, 1280, 664, scroll_y_at_start=24.0))
        # Más oldalak -> tiltva
        self.assertIsNone(sw.can_start_swipe("settings", 640, 360, 1280, 664))
        self.assertIsNone(sw.can_start_swipe("first_run", 640, 360, 1280, 664))
        # Tiltott állapot (Appváltó, szerkesztés, menü, tisztító zár, stb.)
        self.assertIsNone(sw.can_start_swipe("home", 640, 360, 1280, 664, blocked=True))
        # Képernyőszéli sávok -> a lisgd szélmozdulatai maradnak!
        self.assertIsNone(sw.can_start_swipe("home", 10, 360, 1280, 664))     # bal szél
        self.assertIsNone(sw.can_start_swipe("home", 640, 10, 1280, 664))     # felső szél
        self.assertIsNone(sw.can_start_swipe("home", 640, 650, 1280, 664))    # alsó szél

    def test_classify_drag_direction_and_ambiguity(self):
        # Túl kicsi elmozdulás -> pending (koppintás / hosszú nyomás marad)
        self.assertEqual(sw.classify_drag(3, -5, "up"), "pending")
        # Egyértelmű felfelé húzás -> commit
        self.assertEqual(sw.classify_drag(6, -30, "up"), "commit")
        # Rossz irány (lefelé a Kezdőlapon) -> cancel
        self.assertEqual(sw.classify_drag(2, 30, "up"), "cancel")
        # Vízszintes vagy átlós bizonytalan -> cancel
        self.assertEqual(sw.classify_drag(30, -10, "up"), "cancel")
        self.assertEqual(sw.classify_drag(25, -25, "up"), "cancel")
        # Összes app: lefelé -> commit, felfelé -> cancel
        self.assertEqual(sw.classify_drag(4, 28, "down"), "commit")
        self.assertEqual(sw.classify_drag(4, -28, "down"), "cancel")

    def test_decide_release_distance_and_fling(self):
        h = 664.0
        # Lassú húzás < 25% -> visszacsúszik
        self.assertFalse(sw.decide_release(-120, -100, h, "up"))
        # Lassú húzás >= 25% -> átvált
        self.assertTrue(sw.decide_release(-170, -50, h, "up"))
        # Gyors felfelé pöccintés (rövidebb távolságon) -> átvált
        self.assertTrue(sw.decide_release(-60, -750, h, "up"))
        # Visszahúzás utáni apró mozdulat -> nem vált
        self.assertFalse(sw.decide_release(-5, -800, h, "up"))

        # Összes app → Kezdőlap (lefelé)
        self.assertFalse(sw.decide_release(100, 120, h, "down"))
        self.assertTrue(sw.decide_release(180, 40, h, "down"))
        self.assertTrue(sw.decide_release(55, 700, h, "down"))
        self.assertFalse(sw.decide_release(10, 900, h, "down"))

    def test_clamp_progress_and_easing(self):
        self.assertEqual(sw.clamp_progress(50, 600, "up"), 0.0)
        self.assertAlmostEqual(sw.clamp_progress(-300, 600, "up"), 0.5)
        self.assertEqual(sw.clamp_progress(-900, 600, "up"), 1.0)
        self.assertAlmostEqual(sw.clamp_progress(150, 600, "down"), 0.25)
        self.assertEqual(sw.ease_out_cubic(0.0), 0.0)
        self.assertEqual(sw.ease_out_cubic(1.0), 1.0)
        self.assertGreater(sw.ease_out_cubic(0.5), 0.5)


if __name__ == "__main__":
    unittest.main()
