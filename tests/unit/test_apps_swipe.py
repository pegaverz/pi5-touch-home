"""Összes app húzásvezérlő (src/apps_swipe.py) egységtesztjei – GTK és Wayland nélkül."""
import unittest

import _helpers  # noqa: F401
import apps_swipe as sw


class TestAppsSwipeDecisions(unittest.TestCase):
    def test_only_home_and_never_from_the_screen_edges(self):
        self.assertTrue(sw.can_start_swipe("home", 640, 360, 1280, 664))
        self.assertTrue(sw.can_start_swipe("home", 640, 650, 1280, 664))      # a lap alja már a sáv fölött van
        for page in ("settings", "first_run", "ask"):
            self.assertFalse(sw.can_start_swipe(page, 640, 360, 1280, 664))
        self.assertFalse(sw.can_start_swipe("home", 640, 360, 1280, 664, blocked=True))
        self.assertFalse(sw.can_start_swipe("home", 10, 360, 1280, 664))      # a bal és a felső szél a lisgdé
        self.assertFalse(sw.can_start_swipe("home", 640, 10, 1280, 664))
        self.assertFalse(sw.can_start_swipe("home", 640, 360, 0, 0))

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
        # Új határok: 12% (~80 px) vagy 300 px/mp pöccintés
        self.assertAlmostEqual(sw.DISTANCE_FRAC, 0.12)
        self.assertAlmostEqual(sw.FLING_PX_PER_S, 300.0)
        # Lassú húzás < 12% -> visszacsúszik
        self.assertFalse(sw.decide_release(-50, -80, h, "up"))
        # Lassú húzás >= 12% (~80 px) -> átvált
        self.assertTrue(sw.decide_release(-85, -40, h, "up"))
        # Könnyed felfelé pöccintés (>= 300 px/mp, >= 20 px) -> átvált
        self.assertTrue(sw.decide_release(-35, -320, h, "up"))
        # Visszahúzás utáni apró mozdulat -> nem vált
        self.assertFalse(sw.decide_release(-5, -800, h, "up"))

        # Összes app → Kezdőlap (lefelé) ugyanígy
        self.assertFalse(sw.decide_release(50, 80, h, "down"))
        self.assertTrue(sw.decide_release(85, 40, h, "down"))
        self.assertTrue(sw.decide_release(35, 320, h, "down"))
        self.assertFalse(sw.decide_release(10, 900, h, "down"))

    def test_release_velocity_uses_last_100ms(self):
        # Korábbi lassú mozgás (t=0.0..0.3), majd az utolsó 100 ms-ban gyors pöccintés
        samples = [(0.00, 0.0), (0.15, -5.0), (0.30, -10.0), (0.35, -28.0), (0.40, -50.0)]
        vy = sw.compute_release_velocity(samples, now=0.40)
        self.assertAlmostEqual(vy, -400.0, delta=15.0)
        # Ha elengedés előtt >100 ms-ig állt az ujj -> 0.0 (nincs téves pöccintés)
        self.assertEqual(sw.compute_release_velocity(samples, now=0.60), 0.0)
        # Lefelé ugyanígy
        down_samples = [(0.00, 0.0), (0.20, 5.0), (0.25, 22.0), (0.30, 40.0)]
        self.assertAlmostEqual(sw.compute_release_velocity(down_samples, now=0.30), 350.0, delta=15.0)

    def test_settling_is_shorter_when_little_is_left(self):
        self.assertEqual(sw.settle_ms(600, 600), 200.0)
        self.assertLess(sw.settle_ms(60, 600), 120.0)
        self.assertGreaterEqual(sw.settle_ms(0, 600), 80.0)


if __name__ == "__main__":
    unittest.main()
