#!/usr/bin/env python3
"""Az app_exit (atomi kilépési takaróréteg) és ExitStateMachine egységtesztjei."""
import os
import sys
import types
import unittest
from unittest import mock

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)
os.environ.setdefault("PTH_TEST", "1")

import app_exit  # noqa: E402
import design  # noqa: E402
import navigation  # noqa: E402


class TestExitStateMachine(unittest.TestCase):
    def test_motion_token_within_180_220_range(self):
        self.assertIn("app_exit", design.MOTION)
        self.assertGreaterEqual(design.MOTION["app_exit"], 180)
        self.assertLessEqual(design.MOTION["app_exit"], 220)
        self.assertIn("wm_bar", design.SIZE)
        self.assertIn("wb_height", design.SIZE)

    def test_animations_on_covering_exiting_idle_and_stale_gen(self):
        sm = app_exit.ExitStateMachine(animations=True, exit_ms=200)
        self.assertFalse(sm.is_active())
        g1 = sm.begin(app_key="android:com.android.chrome", title="Chrome", action="home", now=10.0)
        self.assertTrue(sm.is_active())
        self.assertEqual(sm.state, "covering")

        # Idegen generáció nem tudja lezárni
        self.assertEqual(sm.begin_exit(gen=g1 + 5, now=10.05)["action"], "noop")
        self.assertEqual(sm.state, "covering")

        act = sm.begin_exit(gen=g1, now=10.05)
        self.assertEqual(act["action"], "animate_and_hide")
        self.assertEqual(act["exit_ms"], 200)
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.is_active())

        self.assertFalse(sm.finish_exit(g1 + 1))
        self.assertTrue(sm.finish_exit(g1))
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())

    def test_animations_off_still_covers_then_hides_in_one_step(self):
        sm = app_exit.ExitStateMachine(animations=False, exit_ms=200)
        g = sm.begin(app_key="win:org.gnome.Console", title="Konzol", action="minimize", now=20.0)
        self.assertTrue(sm.is_active())
        act = sm.begin_exit(gen=g, now=20.03)
        self.assertEqual(act["action"], "animate_and_hide")
        self.assertEqual(act["exit_ms"], 0)
        # S-07: exit_ms == 0 esetén is marad 'exiting', csak finish_exit vált 'idle'-re
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.is_active())
        self.assertFalse(sm.finish_exit(g + 1))
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.finish_exit(g))
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())
        # cancel() továbbra is azonnali
        g2 = sm.begin(app_key="win:org.gnome.Console", title="Konzol", action="minimize", now=21.0)
        sm.begin_exit(gen=g2, now=21.01)
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.cancel())
        self.assertEqual(sm.state, "idle")

    def test_timeout_and_cancel_prevent_stuck_overlay(self):
        sm = app_exit.ExitStateMachine(animations=True, default_timeout_s=2.0)
        g1 = sm.begin(app_key="android:com.android.chrome", action="close", now=5.0)
        to = sm.on_timeout(g1)
        self.assertEqual(to["action"], "timeout")
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())

        g2 = sm.begin(app_key="android:com.google.android.youtube", action="home", now=6.0)
        self.assertTrue(sm.cancel())
        self.assertEqual(sm.state, "idle")
        self.assertEqual(sm.begin_exit(gen=g2, now=6.1)["action"], "noop")


class TestNavigationExitCoverWiring(unittest.TestCase):
    def test_nav_sync_fallback_under_pth_test(self):
        pages = []
        hdr_calls = []

        class FakeHeader:
            def hide_immediate(self):
                hdr_calls.append("hide")

            def refresh(self):
                hdr_calls.append("refresh")

        class FakeApp:
            android_header = FakeHeader()
            android_splash = None
            app_exit = None
            nav = None

            def _show_raw(self, page, push=False, preserve_scroll=False, scroll_y=0.0):
                pages.append(page)

            def current_ds_theme(self):
                return "dark"

            def settings_dict(self):
                return {"display": {"animations": True}}

        app = FakeApp()
        ctrl = navigation.NavigationController(app)
        ctrl.state.launch_app("android:com.android.chrome", app_id="waydroid.com.android.chrome", package="com.android.chrome", source="home")
        ctrl.go_home(reason="home_btn", minimize_windows=False)
        self.assertIn("hide", hdr_calls)
        self.assertEqual(pages[-1], "home")
        self.assertEqual(ctrl.state.launcher_page, "home")

    def test_android_header_blocks_refresh_while_exit_cover_active(self):
        import android_header

        fake_exit = mock.MagicMock()
        fake_exit.is_active.return_value = True
        fake_app = types.SimpleNamespace(
            android_splash=None,
            app_exit=fake_exit,
            app_switcher=None,
            quick_settings=None,
            current_ds_theme=lambda: "light",
            settings_dict=lambda: {"android": {"fixed_window": True}},
        )
        with mock.patch.object(android_header.AndroidHeader, "_build"):
            hdr = android_header.AndroidHeader(fake_app)
        hdr._layer_mode = True
        hdr.win = mock.MagicMock()
        hdr._enabled = True
        with mock.patch.object(android_header, "resolve_header_window") as res_m:
            hdr.refresh(wins=[])
        res_m.assert_not_called()


if __name__ == "__main__":
    unittest.main()
