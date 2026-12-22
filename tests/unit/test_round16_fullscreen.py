"""16. kör: Android teljes képernyő követés, egyetlen Vissza és sima átmenet egységtesztjei.

A tesztek a Pi-ről mentett valódi (személyes adat nélküli) `dumpsys window displays`
kimeneteket használnak, és közvetlenül a valódi függvényeket hívják (GTK / Wayland nélkül).
"""
import os
import tempfile
import unittest

import _helpers  # noqa: F401
import design
import fs_transition
import fullscreen_watch
import waydroid_input

# Valódi Pi-ről (Waydroid MAINLINE) mentett dumpsys részletek (személyes adat nélkül)
DUMPSYS_YT_HOME = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x620 app=1280x620 rng=620x620-1280x1280
    mTopFullscreenOpaqueWindowState=Window{28eb88e u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}
    mTopIsFullscreen=false
      fl=LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR SPLIT_TOUCH HARDWARE_ACCELERATED DRAWS_SYSTEM_BAR_BACKGROUNDS
      vsysui=LAYOUT_STABLE LAYOUT_HIDE_NAVIGATION LAYOUT_FULLSCREEN IMMERSIVE_STICKY LIGHT_STATUS_BAR LIGHT_NAVIGATION_BAR
"""

DUMPSYS_YT_HOME_STUCK_TRUE = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi cur=1280x620 app=1280x620
    mTopFullscreenOpaqueWindowState=Window{28eb88e u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}
    mTopIsFullscreen=true
      fl=LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR SPLIT_TOUCH HARDWARE_ACCELERATED DRAWS_SYSTEM_BAR_BACKGROUNDS
      vsysui=LAYOUT_STABLE LAYOUT_HIDE_NAVIGATION LAYOUT_FULLSCREEN IMMERSIVE_STICKY LIGHT_STATUS_BAR LIGHT_NAVIGATION_BAR
"""

DUMPSYS_YT_FULLSCREEN = """
  Display: mDisplayId=0 (organized)
    init=1280x720 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x720 app=1280x720 rng=720x720-1280x1280
    mTopFullscreenOpaqueWindowState=Window{28eb88e u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}
    mTopIsFullscreen=true
      fl=KEEP_SCREEN_ON LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR SPLIT_TOUCH HARDWARE_ACCELERATED DRAWS_SYSTEM_BAR_BACKGROUNDS
      vsysui=LOW_PROFILE HIDE_NAVIGATION FULLSCREEN LAYOUT_STABLE LAYOUT_HIDE_NAVIGATION LAYOUT_FULLSCREEN IMMERSIVE_STICKY LIGHT_NAVIGATION_BAR
"""

DUMPSYS_YT_FULLSCREEN_BEFORE_RESIZE = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x620 app=1280x620 rng=620x620-1280x1280
    mTopFullscreenOpaqueWindowState=Window{28eb88e u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}
    mTopIsFullscreen=true
      fl=KEEP_SCREEN_ON LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR SPLIT_TOUCH HARDWARE_ACCELERATED DRAWS_SYSTEM_BAR_BACKGROUNDS
      vsysui=LOW_PROFILE HIDE_NAVIGATION FULLSCREEN LAYOUT_STABLE LAYOUT_HIDE_NAVIGATION LAYOUT_FULLSCREEN IMMERSIVE_STICKY LIGHT_NAVIGATION_BAR
"""

DUMPSYS_VENDING_INIT = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x620 app=1280x620 rng=620x620-1280x1280
    mTopFullscreenOpaqueWindowState=Window{bcc5480 u0 com.android.vending/com.android.vending.AssetBrowserActivity}
    mTopIsFullscreen=true
      fl=LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR SPLIT_TOUCH DRAWS_SYSTEM_BAR_BACKGROUNDS
      vsysui=LAYOUT_STABLE
"""

DUMPSYS_SETTINGS_INIT = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x620 app=1280x620 rng=620x620-1280x1280
    mTopFullscreenOpaqueWindowState=Window{99d01dd u0 com.android.settings/com.android.settings.Settings$NetworkDashboardActivity}
    mTopIsFullscreen=true
      fl=LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR SPLIT_TOUCH HARDWARE_ACCELERATED DRAWS_SYSTEM_BAR_BACKGROUNDS
      vsysui=LAYOUT_STABLE LAYOUT_FULLSCREEN LIGHT_STATUS_BAR LIGHT_NAVIGATION_BAR
"""

DUMPSYS_CHROME_FIRSTRUN = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x620 app=1280x620 rng=620x620-1280x1280
    mTopFullscreenOpaqueWindowState=Window{f64b1a2 u0 com.android.chrome/org.chromium.chrome.browser.firstrun.FirstRunActivity}
    mTopIsFullscreen=true
      fl=LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR SPLIT_TOUCH HARDWARE_ACCELERATED DRAWS_SYSTEM_BAR_BACKGROUNDS
      vsysui=LAYOUT_STABLE LIGHT_STATUS_BAR LIGHT_NAVIGATION_BAR
"""

DUMPSYS_KEYBOARD_FOCUS = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi cur=1280x620 app=1280x620
  mCurrentFocus=Window{abc123 u0 com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME}
    mTopFullscreenOpaqueWindowState=Window{29c2e54 u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}
    mTopIsFullscreen=true
"""

DUMPSYS_FORCE_SHOW_BARS = """
  Display: mDisplayId=0 (organized)
    init=1280x620 165dpi cur=1280x620
    mTopIsFullscreen=true
    mForceShowSystemBars=true
"""


class TestDumpsysParsing(unittest.TestCase):
    def test_youtube_home_and_fullscreen_distinguished(self):
        h = waydroid_input.parse_fullscreen_info(DUMPSYS_YT_HOME)
        self.assertIs(h["fs"], False)
        self.assertEqual(h["size"], (1280, 620))
        self.assertEqual(h["pkg"], "com.google.android.youtube")

        f0 = waydroid_input.parse_fullscreen_info(DUMPSYS_YT_FULLSCREEN_BEFORE_RESIZE)
        self.assertIs(f0["fs"], True)
        self.assertEqual(f0["size"], (1280, 620))
        self.assertEqual(f0["pkg"], "com.google.android.youtube")

        f1 = waydroid_input.parse_fullscreen_info(DUMPSYS_YT_FULLSCREEN)
        self.assertIs(f1["fs"], True)
        self.assertEqual(f1["size"], (1280, 720))

    def test_vending_settings_chrome_parse_pkg(self):
        v = waydroid_input.parse_fullscreen_info(DUMPSYS_VENDING_INIT)
        self.assertIs(v["fs"], False)
        self.assertEqual(v["pkg"], "com.android.vending")

        s = waydroid_input.parse_fullscreen_info(DUMPSYS_SETTINGS_INIT)
        self.assertIs(s["fs"], False)
        self.assertEqual(s["pkg"], "com.android.settings")

        c = waydroid_input.parse_fullscreen_info(DUMPSYS_CHROME_FIRSTRUN)
        self.assertIs(c["fs"], False)
        self.assertEqual(c["pkg"], "com.android.chrome")

        # Shorts utáni beragadt mTopIsFullscreen=true sem téveszt meg!
        stuck = waydroid_input.parse_fullscreen_info(DUMPSYS_YT_HOME_STUCK_TRUE)
        self.assertIs(stuck["fs"], False)
        self.assertEqual(stuck["pkg"], "com.google.android.youtube")

        # requestedVisibilities és FLAG_FULLSCREEN támogatás
        fl_dump = "      fl=FULLSCREEN LAYOUT_IN_SCREEN\n"
        self.assertIs(waydroid_input.parse_fullscreen(fl_dump), True)
        rv_dump = "      requestedVisibilities=-statusBars -navigationBars\n"
        self.assertIs(waydroid_input.parse_fullscreen(rv_dump), True)
        rv_vis = "      requestedVisibilities=+statusBars +navigationBars\n"
        self.assertIs(waydroid_input.parse_fullscreen(rv_vis), False)

    def test_keyboard_focus_returns_unknown_fs(self):
        kb = waydroid_input.parse_fullscreen_info(DUMPSYS_KEYBOARD_FOCUS)
        self.assertIsNone(kb["fs"])
        self.assertEqual(kb["pkg"], "com.google.android.inputmethod.latin")

    def test_force_show_system_bars_overrides(self):
        info = waydroid_input.parse_fullscreen_info(DUMPSYS_FORCE_SHOW_BARS)
        self.assertIs(info["fs"], False)

    def test_fs_line_and_parse_event_ex_roundtrip(self):
        line = waydroid_input.fs_line(True, (1280, 720), "com.google.android.youtube")
        fs_val, sz, pkg = fullscreen_watch.parse_event_ex(line)
        self.assertIs(fs_val, True)
        self.assertEqual(sz, (1280, 720))
        self.assertEqual(pkg, "com.google.android.youtube")

        # Visszafelé kompatibilis régi formátum (pkg nélkül)
        fs2, sz2, pkg2 = fullscreen_watch.parse_event_ex(b"fs=0 sz=1280x620\n")
        self.assertIs(fs2, False)
        self.assertEqual(sz2, (1280, 620))
        self.assertEqual(pkg2, "")

        self.assertEqual(fullscreen_watch.parse_event(line), (True, (1280, 720)))
        self.assertEqual(fullscreen_watch.parse_event_ex(b"frozen\n"), ("frozen", None, ""))

    def test_poll_interval_fast_enough_for_1s_target(self):
        self.assertLessEqual(waydroid_input.FS_POLL_S, 0.3)


class TestFullscreenDecideCases(unittest.TestCase):
    def _base(self):
        return {
            "auto": False,
            "app_id": "waydroid.com.google.android.youtube",
            "pkg": "com.google.android.youtube",
            "android_fs": None,
            "suppressed": False,
            "last_change_ts": 0.0,
        }

    def test_enter_then_exit_normal(self):
        st = self._base()
        a, st = fullscreen_watch.decide(st, False, False)
        self.assertIsNone(a)
        a, st = fullscreen_watch.decide(st, True, False)
        self.assertEqual(a, "enter")
        self.assertTrue(st["auto"])
        a, st = fullscreen_watch.decide(st, False, True)
        self.assertEqual(a, "exit")
        self.assertFalse(st["auto"])

    def test_play_store_settings_chrome_do_not_auto_enter(self):
        for dump in (DUMPSYS_VENDING_INIT, DUMPSYS_SETTINGS_INIT, DUMPSYS_CHROME_FIRSTRUN):
            info = waydroid_input.parse_fullscreen_info(dump)
            st = {
                "auto": False,
                "app_id": f"waydroid.{info['pkg']}",
                "pkg": info["pkg"],
                "android_fs": None,
                "suppressed": False,
            }
            act, st2 = fullscreen_watch.decide(st, info["fs"], False)
            self.assertIsNone(act, f"{info['pkg']} ne ugorjon teljes képernyőre")
            self.assertFalse(st2["auto"])

    def test_blocked_during_resize_cooldown_prevents_oscillation(self):
        self.assertTrue(fullscreen_watch.enter_blocked(100.0, rt_mtime=98.0, cooldown_s=3.5))
        self.assertFalse(fullscreen_watch.enter_blocked(105.0, rt_mtime=100.0, cooldown_s=3.5))
        self.assertTrue(fullscreen_watch.enter_blocked(105.0, splitter_running=True))
        self.assertTrue(
            fullscreen_watch.enter_blocked(105.0, android_sz=(1280, 616), rest_sz=(1280, 620))
        )
        # 1280x616 vs 1280x620: 4 px eltérés még a nudge tartományban van, nagyobb már tilt
        self.assertFalse(
            fullscreen_watch.enter_blocked(105.0, android_sz=(1280, 620), rest_sz=(1280, 620))
        )
        self.assertTrue(
            fullscreen_watch.enter_blocked(105.0, android_sz=(1280, 580), rest_sz=(1280, 620))
        )

        st = dict(self._base(), android_fs=False)
        act, st2 = fullscreen_watch.decide(st, True, False, blocked=True)
        self.assertIsNone(act)
        self.assertIs(st2["android_fs"], True)
        self.assertFalse(st2["auto"])

    def test_manual_fullscreen_not_undone_by_app_exit(self):
        st = dict(self._base(), auto=False, android_fs=True, suppressed=False, manual=True)
        act, st2 = fullscreen_watch.decide(st, False, True)
        self.assertIsNone(act)
        self.assertFalse(st2["auto"])

    def test_manual_exit_suppresses_until_app_exits(self):
        st = dict(self._base(), auto=True, android_fs=True, suppressed=False)
        st = fullscreen_watch.note_manual_exit(st)
        self.assertTrue(st["suppressed"])
        self.assertFalse(st["auto"])
        act, st = fullscreen_watch.decide(st, True, False)
        self.assertIsNone(act)
        act, st = fullscreen_watch.decide(st, False, False)
        self.assertIsNone(act)
        self.assertFalse(st["suppressed"])
        act, _ = fullscreen_watch.decide(st, True, False)
        self.assertEqual(act, "enter")

    def test_reconcile_after_home_and_resume(self):
        # App még mindig FS, de az ablak nem: reconcile=True visszaállítja
        st = dict(self._base(), auto=True, android_fs=None, suppressed=False)
        act, st2 = fullscreen_watch.decide(st, True, False, reconcile=True)
        self.assertEqual(act, "enter")
        self.assertTrue(st2["auto"])

        # App közben kilépett, de az ablak még FS: kilép
        st3 = dict(self._base(), auto=True, android_fs=None, suppressed=False)
        act, st4 = fullscreen_watch.decide(st3, False, True, reconcile=True)
        self.assertEqual(act, "exit")
        self.assertFalse(st4["auto"])

    def test_nav_back_sends_waydroid_back_before_exit(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "nav_r16_sut", os.path.join(_helpers.SRC, "nav.py")
        )
        nav_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nav_mod)
        events = []
        old_env = dict(os.environ)
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_RUNTIME_DIR"] = d
            os.environ["PTH_TEST"] = "1"
            os.environ["PTH_TEST_TOPLEVELS"] = "waydroid.com.google.android.youtube|YouTube|active,fullscreen"
            try:
                fullscreen_watch.write_state({
                    "auto": True,
                    "app_id": "waydroid.com.google.android.youtube",
                    "pkg": "com.google.android.youtube",
                    "android_fs": True,
                    "suppressed": False,
                })
                import toplevels as _tl
                nav_mod.pth_fs = fullscreen_watch
                nav_mod.pth_toplevels = _tl
                nav_mod.active_toplevel_ex = lambda wlrctl_bin=None: (
                    "ok", "waydroid.com.google.android.youtube", "YouTube"
                )
                nav_mod.exit_fullscreen = lambda w, mark_suppressed=True: events.append(
                    ("exit", mark_suppressed)
                ) or 0
                nav_mod._run_cmd = lambda cmd, timeout=3.0: events.append(
                    ("cmd", " ".join(cmd))
                ) or 0
                rc = nav_mod.go_back()
            finally:
                os.environ.clear()
                os.environ.update(old_env)
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(len(events), 2)
        self.assertEqual(events[0][0], "cmd")
        self.assertIn("waydroid-back", events[0][1])
        self.assertEqual(events[1], ("exit", False))


class TestFullscreenTransitionMath(unittest.TestCase):
    def test_motion_tokens_in_range(self):
        self.assertGreaterEqual(design.MOTION["fs_transition"], 250)
        self.assertLessEqual(design.MOTION["fs_transition"], 300)
        self.assertGreater(design.MOTION["fs_fade"], 0)

    def test_easing_monotonic_and_endpoints(self):
        self.assertAlmostEqual(fs_transition.ease_out_cubic_bezier(0.0), 0.0, places=4)
        self.assertAlmostEqual(fs_transition.ease_out_cubic_bezier(1.0), 1.0, places=4)
        prev = -1.0
        for i in range(11):
            v = fs_transition.ease_out_cubic_bezier(i / 10.0)
            self.assertGreaterEqual(v, prev)
            prev = v
        # ease-out: félidőben már bőven 0,5 felett jár
        self.assertGreater(fs_transition.ease_out_cubic_bezier(0.5), 0.7)

    def test_aspect_preserve_no_distortion(self):
        self.assertTrue(fs_transition.aspect_compatible(1280, 620, 1280, 720))
        self.assertFalse(fs_transition.aspect_compatible(372, 620, 1280, 720))

        # fit_cover_rect és fit_contain_rect: scale_x == scale_y (0% torzítás)
        for tw, th, bw, bh in ((1280, 620, 1280, 720), (1280, 720, 1280, 620), (1920, 930, 1920, 1080)):
            _x, _y, cw, ch = fs_transition.fit_cover_rect(tw, th, 0, 0, bw, bh)
            self.assertAlmostEqual(cw / ch, tw / th, places=4)
            _x, _y, kw, kh = fs_transition.fit_contain_rect(tw, th, 0, 0, bw, bh)
            self.assertAlmostEqual(kw / kh, tw / th, places=4)

    def test_enter_and_exit_frame_states(self):
        # Belépés: induláskor (0, 44, 1280, 620), sávok 1.0; végén (0, 0, 1280, 720), sávok 0.0
        s0 = fs_transition.compute_frame_state("fs_enter", 0.0, 0.0, 1280, 720, 44, 56, 1280, 620)
        self.assertEqual(s0["rect"], (0.0, 44.0, 1280.0, 620.0))
        self.assertAlmostEqual(s0["bars_opacity"], 1.0, places=3)
        self.assertFalse(s0["use_crossfade"])

        s1 = fs_transition.compute_frame_state("fs_enter", 1.0, 0.0, 1280, 720, 44, 56, 1280, 620)
        self.assertEqual(s1["rect"], (0.0, 0.0, 1280.0, 720.0))
        self.assertAlmostEqual(s1["bars_opacity"], 0.0, places=3)
        self.assertAlmostEqual(s1["fade_alpha"], 1.0, places=3)

        sf = fs_transition.compute_frame_state("fs_enter", 1.0, 1.0, 1280, 720, 44, 56, 1280, 620)
        self.assertAlmostEqual(sf["fade_alpha"], 0.0, places=3)

        # Kilépés: fordított irány
        e0 = fs_transition.compute_frame_state("fs_exit", 0.0, 0.0, 1280, 720, 44, 56, 1280, 720)
        self.assertEqual(e0["rect"], (0.0, 0.0, 1280.0, 720.0))
        self.assertAlmostEqual(e0["bars_opacity"], 0.0, places=3)
        e1 = fs_transition.compute_frame_state("fs_exit", 1.0, 0.0, 1280, 720, 44, 56, 1280, 720)
        self.assertEqual(e1["rect"], (0.0, 44.0, 1280.0, 620.0))
        self.assertAlmostEqual(e1["bars_opacity"], 1.0, places=3)

        # Eltérő képarány / hiányzó kép: crossfade (nincs nyújtás)
        p = fs_transition.compute_frame_state("fs_enter", 0.5, 0.0, 1280, 720, 44, 56, 372, 620)
        self.assertTrue(p["use_crossfade"])
        n = fs_transition.compute_frame_state("fs_enter", 0.5, 0.0, 1280, 720, 44, 56, 0, 0)
        self.assertTrue(n["use_crossfade"])


if __name__ == "__main__":
    unittest.main()
