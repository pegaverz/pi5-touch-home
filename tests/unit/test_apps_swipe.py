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
        # Képernyőszéli sávok -> a lisgd bal/felső szélmozdulatai maradnak!
        self.assertIsNone(sw.can_start_swipe("home", 10, 360, 1280, 664))     # bal szél
        self.assertIsNone(sw.can_start_swipe("home", 640, 10, 1280, 664))     # felső szél
        # A launcher alsó széle már az alsó sáv FÖLÖTT van -> indulhat onnan is!
        self.assertEqual(sw.can_start_swipe("home", 640, 650, 1280, 664), "up")
        self.assertEqual(sw.can_start_swipe("apps", 640, 650, 1280, 664, scroll_y_at_start=0.0), "down")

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

    def test_interrupt_settle_completes_target_page(self):
        self.assertEqual(sw.settle_interrupt_plan("home", True), {"commit": True, "target_page": "home", "switch": True})
        self.assertEqual(sw.settle_interrupt_plan("apps", True), {"commit": True, "target_page": "apps", "switch": True})
        self.assertEqual(sw.settle_interrupt_plan("apps", False), {"commit": True, "target_page": "apps", "switch": False})
        self.assertEqual(sw.settle_interrupt_plan(None, False)["commit"], False)

        # Valódi controller-szimuláció: beúszás alatti koppintás lefelé és felfelé is
        # befejezi a céloldalt ahelyett, hogy rajta hagyná az Összes appot a Kezdőlapon.
        committed = []
        ctrl = sw.AppsSwipeController(launcher=None)
        ctrl._anim_tick_id = 42
        ctrl._anim_target_page = "home"
        ctrl._anim_switch = True
        ctrl._stop_anim = lambda: setattr(ctrl, "_anim_tick_id", 0)
        ctrl._finish_commit = lambda tp, switch=False: committed.append((tp, switch))
        ctrl._set_offset = lambda _y: committed.append(("offset", _y))
        self.assertTrue(ctrl._complete_pending_anim())
        self.assertEqual(committed, [("home", True)])
        self.assertEqual(ctrl._anim_tick_id, 0)
        self.assertIsNone(ctrl._anim_target_page)

        committed.clear()
        ctrl._anim_tick_id = 43
        ctrl._anim_target_page = "apps"
        ctrl._anim_switch = True
        self.assertTrue(ctrl._complete_pending_anim())
        self.assertEqual(committed, [("apps", True)])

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
