"""Android indítókép (src/android_splash.py) és HAS_DRAWN parser (src/waydroid_input.py) egységtesztjei."""
import unittest

import _helpers  # noqa: F401
import android_splash
import waydroid_input


class TestSplashStateMachine(unittest.TestCase):
    def test_show_ready_and_fade_lifecycle(self):
        sm = android_splash.SplashStateMachine(animations=True, fade_ms=180)
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())
        self.assertFalse(sm.is_blocking_header())

        g1 = sm.begin("com.google.android.youtube", "YouTube", mode="launch", timeout_s=8.0, now=100.0)
        self.assertEqual(sm.state, "showing")
        self.assertTrue(sm.is_active())
        self.assertTrue(sm.is_blocking_header())
        self.assertEqual(sm.timeout_s, 8.0)

        # Rögtön kész jel (30 ms múlva) -> tartja a minimum megjelenítési időt (120 ms)
        act = sm.mark_ready(gen=g1, now=100.03)
        self.assertEqual(act["action"], "reveal_and_fade")
        self.assertEqual(act["gen"], g1)
        self.assertEqual(act["delay_ms"], 90)
        self.assertEqual(act["fade_ms"], 180)
        self.assertEqual(sm.state, "fading")
        self.assertTrue(sm.is_active())
        self.assertFalse(sm.is_blocking_header())

        # Elhalványulás vége -> idle
        self.assertTrue(sm.finish_fade(g1))
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())

    def test_timeout_dismisses_and_returns_toast(self):
        sm = android_splash.SplashStateMachine(animations=True)
        g1 = sm.begin("com.android.vending", "Play Áruház", mode="launch", timeout_s=8.0, now=10.0)
        res = sm.on_timeout(g1)
        self.assertEqual(res["action"], "timeout")
        self.assertIn("Play Áruház", res["toast"])
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())
        # Kései kész jel már nem csinál semmit
        self.assertEqual(sm.mark_ready(gen=g1, now=20.0)["action"], "noop")

    def test_stale_generation_ignored(self):
        sm = android_splash.SplashStateMachine(animations=True)
        g1 = sm.begin("com.google.android.youtube", "YouTube", now=1.0)
        g2 = sm.begin("com.android.chrome", "Chrome", now=1.2)
        self.assertNotEqual(g1, g2)
        self.assertEqual(sm.mark_ready(gen=g1, now=1.5)["action"], "noop")
        self.assertEqual(sm.on_timeout(g1)["action"], "noop")
        self.assertEqual(sm.state, "showing")
        act = sm.mark_ready(gen=g2, now=1.6)
        self.assertEqual(act["action"], "reveal_and_fade")
        self.assertEqual(act["pkg"], "com.android.chrome")

    def test_cancel_clears_active_splash(self):
        sm = android_splash.SplashStateMachine(animations=True)
        g1 = sm.begin("com.android.chrome", "Chrome", now=5.0)
        self.assertTrue(sm.cancel())
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())
        self.assertFalse(sm.cancel())
        self.assertEqual(sm.mark_ready(gen=g1, now=5.5)["action"], "noop")

    def test_animations_disabled_zero_delay_and_fade(self):
        sm = android_splash.SplashStateMachine(animations=False, fade_ms=180)
        g1 = sm.begin("com.android.chrome", "Chrome", mode="launch", now=20.0)
        act = sm.mark_ready(gen=g1, now=20.01)
        self.assertEqual(act["action"], "reveal_and_fade")
        self.assertEqual(act["delay_ms"], 0)
        self.assertEqual(act["fade_ms"], 0)
        self.assertEqual(sm.state, "idle")

    def test_transition_mode_default_timeout_and_no_toast(self):
        sm = android_splash.SplashStateMachine(animations=True)
        g1 = sm.begin("", "", mode="fs_enter", now=30.0)
        self.assertEqual(sm.timeout_s, android_splash.TRANSITION_TIMEOUT_S)
        res = sm.on_timeout(g1)
        self.assertEqual(res["action"], "timeout")
        self.assertEqual(res["toast"], "")


class TestWaydroidDrawnParser(unittest.TestCase):
    def test_ignores_splash_screen_and_requires_has_drawn(self):
        splash_dump = """
  Window #1 Window{abc u0 Splash Screen com.google.android.youtube}:
    mViewVisibility=0x0 mHasSurface=true
    mDrawState=HAS_DRAWN
  mCurrentFocus=Window{abc u0 Splash Screen com.google.android.youtube}
"""
        self.assertFalse(waydroid_input.parse_window_drawn(splash_dump, "com.google.android.youtube"))

        not_drawn_dump = """
  Window #1 Window{def u0 com.google.android.youtube/com.google.android.youtube.HomeActivity}:
    mViewVisibility=0x0 mHasSurface=true
    mDrawState=DRAW_PENDING
  mCurrentFocus=Window{def u0 com.google.android.youtube/com.google.android.youtube.HomeActivity}
"""
        self.assertFalse(waydroid_input.parse_window_drawn(not_drawn_dump, "com.google.android.youtube"))

        ready_dump = """
  Window #1 Window{def u0 com.google.android.youtube/com.google.android.youtube.HomeActivity}:
    mViewVisibility=0x0 mHasSurface=true
    isReadyForDisplay()=true
    mDrawState=HAS_DRAWN
  mCurrentFocus=Window{def u0 com.google.android.youtube/com.google.android.youtube.HomeActivity}
"""
        self.assertTrue(waydroid_input.parse_window_drawn(ready_dump, "com.google.android.youtube"))
        # Másik csomagra hamis
        self.assertFalse(waydroid_input.parse_window_drawn(ready_dump, "com.android.chrome"))


class TestSlowLaunchAndCrashDetection(unittest.TestCase):
    def test_default_timeout_allows_slow_android_start(self):
        self.assertGreaterEqual(android_splash.DEFAULT_TIMEOUT_S, 30.0)
        sm = android_splash.SplashStateMachine(animations=True)
        g = sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=1.0)
        self.assertEqual(g, 1)
        self.assertGreaterEqual(sm.timeout_s, 30.0)

    def test_parse_recent_crash_filters_old_and_detects_fresh_pkg_crash(self):
        import time as _time
        import android

        now = _time.mktime((2026, 12, 14, 11, 20, 0, 0, 0, -1))
        since = _time.mktime((2026, 12, 14, 11, 19, 40, 0, 0, -1))
        old_crash = (
            "12-14 11:10:00.100 E/AndroidRuntime(123): FATAL EXCEPTION: main\n"
            "12-14 11:10:00.101 E/AndroidRuntime(123): Process: com.google.android.youtube, PID: 123\n"
        )
        self.assertFalse(android.parse_recent_crash_for_pkg(old_crash, "com.google.android.youtube", since_epoch=since, now_epoch=now))

        fresh_crash = (
            "12-14 11:19:45.100 E/AndroidRuntime(456): FATAL EXCEPTION: main\n"
            "12-14 11:19:45.101 E/AndroidRuntime(456): Process: com.google.android.youtube, PID: 456\n"
        )
        self.assertTrue(android.parse_recent_crash_for_pkg(fresh_crash, "com.google.android.youtube", since_epoch=since, now_epoch=now))
        self.assertFalse(android.parse_recent_crash_for_pkg(fresh_crash, "com.android.vending", since_epoch=since, now_epoch=now))

        anr_log = "12-14 11:19:50.000 E/ActivityManager(294): ANR in com.google.android.youtube\n"
        self.assertTrue(android.parse_recent_crash_for_pkg(anr_log, "com.google.android.youtube", since_epoch=since, now_epoch=now))

    def test_waydroid_cli_launch_ok_rejects_session_errors(self):
        import android

        self.assertTrue(android._waydroid_cli_launch_ok(0, "Starting app", ""))
        self.assertFalse(android._waydroid_cli_launch_ok(0, "RuntimeError: Already tracking a session", ""))
        self.assertFalse(android._waydroid_cli_launch_ok(1, "", "Error"))


if __name__ == "__main__":
    unittest.main()
