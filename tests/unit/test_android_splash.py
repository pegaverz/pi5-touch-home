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

        # Rögtön kész jel (30 ms múlva) -> tartja a minimum megjelenítési időt (500 ms)
        act = sm.mark_ready(gen=g1, now=100.03)
        self.assertEqual(act["action"], "reveal_and_fade")
        self.assertEqual(act["gen"], g1)
        self.assertEqual(act["delay_ms"], 470)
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

    def test_animations_disabled_keeps_500ms_on_launch_and_zero_fade(self):
        sm = android_splash.SplashStateMachine(animations=False, fade_ms=180)
        g1 = sm.begin("com.android.chrome", "Chrome", mode="launch", now=20.0)
        act = sm.mark_ready(gen=g1, now=20.01)
        self.assertEqual(act["action"], "reveal_and_fade")
        self.assertEqual(act["delay_ms"], 490)
        self.assertEqual(act["fade_ms"], 0)
        # S-07: fade_ms == 0 esetén is marad 'fading', csak finish_fade vált 'idle'-re
        self.assertEqual(sm.state, "fading")
        self.assertTrue(sm.is_active())
        self.assertFalse(sm.is_blocking_header())
        self.assertFalse(sm.finish_fade(g1 + 1))
        self.assertEqual(sm.state, "fading")
        self.assertTrue(sm.finish_fade(g1))
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())
        # switch (valódi új indítás másik Android-app mellett) is min. 500 ms
        g_sw = sm.begin("com.google.android.youtube", "YouTube", mode="switch", now=20.5)
        act_sw = sm.mark_ready(gen=g_sw, now=20.55)
        self.assertEqual(act_sw["delay_ms"], 450)
        self.assertEqual(act_sw["fade_ms"], 0)
        sm.finish_fade(g_sw)
        # resume (már futó app előhozása) azonnali (0 ms)
        g_res = sm.begin("com.google.android.youtube", "YouTube", mode="resume", now=21.0)
        act_res = sm.mark_ready(gen=g_res, now=21.01)
        self.assertEqual(act_res["delay_ms"], 0)
        self.assertEqual(act_res["fade_ms"], 0)
        sm.finish_fade(g_res)
        # cancel() továbbra is azonnali
        g2 = sm.begin("com.android.chrome", "Chrome", mode="launch", now=22.0)
        sm.mark_ready(gen=g2, now=22.01)
        self.assertEqual(sm.state, "fading")
        self.assertTrue(sm.cancel())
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


class TestAsyncTimeoutCheckS03(unittest.TestCase):
    def _make_splash(self, app, animations=True):
        sp = android_splash.AndroidSplash.__new__(android_splash.AndroidSplash)
        sp.app = app
        sp.sm = android_splash.SplashStateMachine(animations=animations, fade_ms=100)
        sp.win = None
        sp.bg = None
        sp.spinner = None
        sp._layer_mode = False
        sp._timeout_tid = 0
        sp._timeout_check_tid = 0
        sp._delay_tid = 0
        sp._fade_tid = 0
        sp._spin_tid = 0
        return sp

    def test_pending_callback_does_not_block_and_late_ready_reveals(self):
        from unittest import mock

        toasts = []
        revealed = []
        timers = []

        class FakeGLib:
            @staticmethod
            def timeout_add(ms, fn, *args):
                tid = len(timers) + 1
                timers.append((tid, ms, fn, args))
                return tid

            @staticmethod
            def source_remove(tid):
                return True

        class FakeApp:
            def _on_android_splash_before_timeout(self, pkg, gen):
                return "pending"

            def show_toast(self, msg, icon):
                toasts.append((msg, icon))

        sp = self._make_splash(FakeApp(), animations=True)
        g = sp.sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=0.0)
        with mock.patch.object(android_splash, "GLib", FakeGLib):
            sp._on_timeout(g)
            self.assertEqual(sp.sm.state, "checking")
            self.assertTrue(sp.sm.is_active())
            self.assertTrue(sp.sm.is_blocking_header())
            self.assertEqual(len(timers), 1)
            self.assertEqual(timers[0][1], int(android_splash.TIMEOUT_CHECK_WAIT_S * 1000))
            self.assertEqual(toasts, [])

            ok = sp.resolve_timeout_check(g, True, on_reveal=lambda: revealed.append(g))
            self.assertTrue(ok)
            self.assertEqual(toasts, [])
            # delay_ms > 0 vagy azonnali reveal
            if sp._delay_tid:
                timers[-1][2](*timers[-1][3])
            self.assertEqual(revealed, [g])
            self.assertEqual(sp.sm.state, "idle")

    def test_no_window_triggers_timeout_and_toast(self):
        from unittest import mock

        toasts = []

        class FakeApp:
            def _on_android_splash_before_timeout(self, pkg, gen):
                return "pending"

            def show_toast(self, msg, icon):
                toasts.append(msg)

        sp = self._make_splash(FakeApp())
        g = sp.sm.begin("com.android.chrome", "Chrome", mode="launch", now=0.0)
        with mock.patch.object(android_splash, "GLib", None):
            sp._on_timeout(g)
            self.assertEqual(sp.sm.state, "checking")
            res = sp.resolve_timeout_check(g, False)
            self.assertFalse(res)
            self.assertEqual(sp.sm.state, "idle")
            self.assertEqual(len(toasts), 1)
            self.assertIn("Chrome", toasts[0])

    def test_hung_check_watchdog_triggers_timeout_and_abort(self):
        from unittest import mock

        toasts = []
        aborted = []
        timers = []

        class FakeGLib:
            @staticmethod
            def timeout_add(ms, fn, *args):
                tid = len(timers) + 1
                timers.append((tid, ms, fn, args))
                return tid

            @staticmethod
            def source_remove(tid):
                return True

        class FakeApp:
            def _on_android_splash_before_timeout(self, pkg, gen):
                return "pending"

            def _on_android_splash_timeout_abort(self, pkg, gen):
                aborted.append((pkg, gen))

            def show_toast(self, msg, icon):
                toasts.append(msg)

        sp = self._make_splash(FakeApp())
        g = sp.sm.begin("com.android.vending", "Play Áruház", mode="launch", now=0.0)
        with mock.patch.object(android_splash, "GLib", FakeGLib):
            sp._on_timeout(g)
            self.assertEqual(sp.sm.state, "checking")
            # A háttérellenőrzés elakad → lejár a 2 mp-es őr
            timers[0][2](*timers[0][3])
            self.assertEqual(sp.sm.state, "idle")
            self.assertEqual(len(toasts), 1)
            self.assertEqual(aborted, [("com.android.vending", g)])
            # A későn megérkező régi döntés már hatástalan
            self.assertFalse(sp.resolve_timeout_check(g, True))
            self.assertEqual(sp.sm.state, "idle")

    def test_callback_exception_falls_back_to_timeout(self):
        toasts = []

        class FakeApp:
            def _on_android_splash_before_timeout(self, pkg, gen):
                raise RuntimeError("boom")

            def show_toast(self, msg, icon):
                toasts.append(msg)

        sp = self._make_splash(FakeApp())
        g = sp.sm.begin("com.android.chrome", "Chrome", mode="launch", now=0.0)
        sp._on_timeout(g)
        self.assertEqual(sp.sm.state, "idle")
        self.assertEqual(len(toasts), 1)

    def test_new_app_started_ignores_stale_timeout_decision(self):
        toasts = []
        revealed = []

        class FakeApp:
            def _on_android_splash_before_timeout(self, pkg, gen):
                return "pending"

            def show_toast(self, msg, icon):
                toasts.append(msg)

        sp = self._make_splash(FakeApp())
        g1 = sp.sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=0.0)
        sp._on_timeout(g1)
        self.assertEqual(sp.sm.state, "checking")

        # Közben elindul egy új app
        g2 = sp.sm.begin("com.android.chrome", "Chrome", mode="launch", now=0.5)
        self.assertNotEqual(g1, g2)
        self.assertEqual(sp.sm.state, "showing")

        # A régi g1 döntése semmit sem csinálhat
        self.assertFalse(sp.resolve_timeout_check(g1, True, on_reveal=lambda: revealed.append(g1)))
        self.assertFalse(sp.resolve_timeout_check(g1, False))
        self.assertEqual(sp.sm.state, "showing")
        self.assertEqual(sp.sm.pkg, "com.android.chrome")
        self.assertEqual(revealed, [])
        self.assertEqual(toasts, [])

    def test_launcher_before_timeout_does_not_block(self):
        import ast
        import pathlib
        import threading
        import time as _time
        from unittest import mock

        src = pathlib.Path(__file__).resolve().parents[2] / "src" / "launcher.py"
        tree = ast.parse(src.read_text(encoding="utf-8"))
        # Kiszereljük a metódust GTK import nélkül
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and any(
            isinstance(m, ast.FunctionDef) and m.name == "_on_android_splash_before_timeout" for m in n.body
        ))
        ns = {"threading": threading, "pth_android": mock.MagicMock(), "GLib": mock.MagicMock()}
        idle_calls = []
        ns["GLib"].idle_add = lambda fn, *args: idle_calls.append((fn, args))
        done_ev = threading.Event()

        def slow_drawn(pkg, timeout=1.0):
            _time.sleep(0.25)
            done_ev.set()
            return True

        ns["pth_android"].find_existing_window.return_value = None
        ns["pth_android"].is_app_drawn.side_effect = slow_drawn
        for m in cls.body:
            if isinstance(m, ast.FunctionDef) and m.name in (
                "_on_android_splash_before_timeout",
                "_on_android_splash_timeout_abort",
            ):
                exec(compile(ast.Module(body=[m], type_ignores=[]), str(src), "exec"), ns)  # noqa: S102  # saját forrásfájl AST-jéből kiszerelt metódusteszt GTK nélkül

        class FakeLauncher:
            def __init__(self, splash):
                self.android_splash = splash
                self.android_header = mock.MagicMock()
                self._android_launch_state = {"pkg": "com.google.android.youtube", "active": True, "spinner": False, "btn": None, "cancel_ev": threading.Event()}
                self.finished = []

            def finish_tile_launch(self, btn, err):
                self.finished.append((btn, err))

        sp = self._make_splash(None)
        g = sp.sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=0.0)
        fl = FakeLauncher(sp)
        sp.app = fl
        t0 = _time.monotonic()
        res = ns["_on_android_splash_before_timeout"](fl, "com.google.android.youtube", g)
        dt = _time.monotonic() - t0
        self.assertEqual(res, "pending")
        self.assertLess(dt, 0.1)  # nem blokkolta a hívó szálat
        sp.sm.begin_timeout_check(g)
        self.assertTrue(done_ev.wait(timeout=2.0))
        deadline = _time.monotonic() + 1.0
        while not idle_calls and _time.monotonic() < deadline:
            _time.sleep(0.01)
        self.assertEqual(len(idle_calls), 1)
        fn, args = idle_calls[0]
        self.assertEqual(args, (True, False))
        fn(*args)
        self.assertEqual(fl._android_launch_state["active"], False)
        self.assertTrue(fl._android_launch_state["cancel_ev"].is_set())


class TestRound5SplashSwitcherAndLinux(unittest.TestCase):
    def test_switcher_suspend_and_resume_keeps_loading_alive(self):
        sm = android_splash.SplashStateMachine(animations=True, fade_ms=180)
        g1 = sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=10.0)
        self.assertTrue(sm.is_loading())
        self.assertTrue(sm.is_blocking_header())

        # Appváltó megnyílik: elrejti a splasht, de az indítás és a gen változatlanul él!
        self.assertTrue(sm.suspend_overlay())
        self.assertEqual(sm.gen, g1)
        self.assertEqual(sm.state, "showing")
        self.assertTrue(sm.is_loading())
        self.assertFalse(sm.is_blocking_header())

        # Appváltó bezárul, még nem kész: visszajön a splash
        self.assertTrue(sm.resume_overlay())
        self.assertEqual(sm.state, "showing")
        self.assertTrue(sm.is_blocking_header())

        # Appváltó újra nyílik, és alatta elkészül az app -> reveal_under_overlay, Appváltó marad elöl!
        self.assertTrue(sm.suspend_overlay())
        act = sm.mark_ready(gen=g1, now=10.4)
        self.assertEqual(act["action"], "reveal_under_overlay")
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_loading())
        self.assertFalse(sm.resume_overlay())

    def test_linux_timeout_default_and_toast(self):
        sm = android_splash.SplashStateMachine(animations=True)
        g = sm.begin(
            pkg="", title="Fájlok", mode="launch",
            now=1.0, app_kind="linux", app_key="win:org.gnome.nautilus",
        )
        self.assertEqual(sm.timeout_s, 15.0)
        res = sm.on_timeout(g)
        self.assertEqual(res["action"], "timeout")
        self.assertIn("Fájlok", res["toast"])

    def test_min_show_500ms_for_launch_and_switch_zero_for_resume(self):
        for anim in (True, False):
            sm = android_splash.SplashStateMachine(animations=anim)
            g1 = sm.begin("a.b", "A", mode="launch", now=0.0)
            self.assertEqual(sm.mark_ready(g1, now=0.1)["delay_ms"], 400)
            sm.finish_fade(g1)
            g2 = sm.begin("c.d", "C", mode="switch", now=1.0)
            self.assertEqual(sm.mark_ready(g2, now=1.0)["delay_ms"], 500)
            sm.finish_fade(g2)
            g3 = sm.begin("a.b", "A", mode="resume", now=2.0)
            self.assertEqual(sm.mark_ready(g3, now=2.0)["delay_ms"], 0)
            sm.finish_fade(g3)

    def test_desktop_window_matching_variants(self):
        spec_naut = android_splash.extract_desktop_spec(desktop_id="org.gnome.Nautilus.desktop", name="Fájlok", kind="linux")
        self.assertEqual(
            android_splash.match_launched_desktop_window(
                {"id": 10, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": True, "minimized": False},
                spec_naut, before_ids={1, 2},
            ),
            "exact",
        )
        # Régi ablak nem számít újnak, ha nem változott az állapota
        self.assertIsNone(
            android_splash.match_launched_desktop_window(
                {"id": 1, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": False, "minimized": False},
                spec_naut, before_ids={1, 2},
            ),
        )
        # Egypéldányos app: meglévő ablak előre jön
        self.assertEqual(
            android_splash.match_launched_desktop_window(
                {"id": 1, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": True, "minimized": False},
                spec_naut, before_ids={1, 2}, before_active_id=2, before_minimized_ids={1},
            ),
            "single_instance",
        )
        # Párbeszédablak / engedélykérés soha nem maradhat az indítókép mögött
        self.assertEqual(
            android_splash.match_launched_desktop_window(
                {"id": 11, "app_id": "xdg-desktop-portal-gtk", "title": "Engedély", "active": True, "minimized": False},
                spec_naut, before_ids={1, 2},
            ),
            "dialog",
        )
        # Webapp / Chromium StartupWMClass egyezés
        spec_web = android_splash.extract_desktop_spec(
            desktop_id="chrome-custom.desktop", url="https://music.youtube.com", kind="webapp",
        )
        self.assertEqual(
            android_splash.match_launched_desktop_window(
                {"id": 20, "app_id": "chrome-music.youtube.com__-Default", "title": "YT Music", "active": True, "minimized": False},
                spec_web, before_ids={1},
            ),
            "exact",
        )
        # Elnyomott (másik app / Ház által megszakított) ablak nem zárhatja le az új indítást
        self.assertIsNone(
            android_splash.match_launched_desktop_window(
                {"id": 30, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": True, "minimized": False},
                spec_naut, before_ids={1}, suppressed_ids={30},
            ),
        )

    def test_merge_loading_entry_inserts_and_updates_without_active_conflict(self):
        import app_switcher
        entries = [
            {"id": 1, "app_id": "chromium", "title": "Chromium", "active": True, "minimized": False},
        ]
        loading = {
            "id": None, "app_id": "waydroid.com.google.android.youtube",
            "android_pkg": "com.google.android.youtube", "title": "YouTube",
            "app_key": "android:com.google.android.youtube", "app_kind": "android",
            "synthetic_loading": True,
        }
        merged = app_switcher.merge_loading_entry(entries, loading)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["title"], "YouTube")
        self.assertTrue(merged[0]["loading"])
        self.assertEqual(merged[0]["subtitle"], "Betöltés…")
        self.assertFalse(merged[1]["active"])

        # Ha már létezik az ablak, nem duplázza, hanem megjelöli Betöltés…-ként
        entries2 = [
            {"id": 1, "app_id": "chromium", "title": "Chromium", "active": False, "minimized": False},
            {"id": 5, "app_id": "waydroid.com.google.android.youtube", "android_pkg": "com.google.android.youtube", "title": "YouTube", "active": False, "minimized": False},
        ]
        merged2 = app_switcher.merge_loading_entry(entries2, loading)
        self.assertEqual(len(merged2), 2)
        self.assertEqual(merged2[0]["id"], 5)
        self.assertTrue(merged2[0]["loading"])

    def test_nav_home_minimize_close_and_switcher_with_loading_splash(self):
        import threading
        from unittest import mock
        import navigation as nav

        app = mock.MagicMock()
        app.stack.get_visible_child_name.return_value = "home"
        app.apps_page = None
        sp = android_splash.AndroidSplash.__new__(android_splash.AndroidSplash)
        sp.app = app
        sp.sm = android_splash.SplashStateMachine(animations=True)
        sp.win = None
        sp.bg = None
        sp.spinner = None
        sp._layer_mode = False
        sp._timeout_tid = 0
        sp._timeout_check_tid = 0
        sp._delay_tid = 0
        sp._fade_tid = 0
        sp._spin_tid = 0
        sp._loading_meta = {
            "app_key": "android:com.google.android.youtube",
            "app_id": "waydroid.com.google.android.youtube",
            "android_pkg": "com.google.android.youtube",
            "title": "YouTube",
        }
        sp._pending_on_reveal = None
        app.android_splash = sp
        app._android_launch_cancel = threading.Event()
        app._desktop_launch_cancel = threading.Event()
        app.app_switcher = mock.MagicMock()
        app.app_switcher.is_visible.return_value = False
        ctl = nav.NavigationController(app)

        # Appváltó nyitása betöltés közben NEM szakítja meg az indítást!
        g1 = sp.sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=0.0)
        with mock.patch.dict("os.environ", {"PTH_TEST": "1"}):
            ctl.open_switcher_over_app()
        self.assertEqual(sp.sm.gen, g1)
        self.assertFalse(app._android_launch_cancel.is_set())
        self.assertTrue(sp.sm.is_loading())

        # Másik app indítása betöltés közben: az előző suppressed (minimize) lesz
        ctl.note_app_launch("win:chromium", app_id="chromium", source="home")
        self.assertEqual(
            ctl.match_suppressed_window({"app_id": "waydroid.com.google.android.youtube", "title": "YouTube"}),
            "minimize",
        )

        # Ház gomb betöltés közben: megszakítja a splasht és elnyomja a későbbi felbukkanást
        sp.sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=1.0)
        sp._loading_meta = {
            "app_key": "android:com.google.android.youtube",
            "app_id": "waydroid.com.google.android.youtube",
            "android_pkg": "com.google.android.youtube",
            "title": "YouTube",
        }
        app._android_launch_cancel = threading.Event()
        with mock.patch.dict("os.environ", {"PTH_TEST": "1"}):
            ctl.go_home(reason="home_btn", minimize_windows=False)
        self.assertEqual(sp.sm.state, "idle")
        self.assertTrue(app._android_launch_cancel.is_set())
        self.assertEqual(
            ctl.match_suppressed_window({"app_id": "waydroid.com.google.android.youtube", "title": "YouTube"}),
            "minimize",
        )

        # Kártya bezárása az Appváltóban töltés közben: megszakítás + 'close' mód
        sp.sm.begin("com.google.android.youtube", "YouTube", mode="launch", now=2.0)
        app._android_launch_cancel = threading.Event()
        ctl.cancel_loading_app({
            "app_key": "android:com.google.android.youtube",
            "app_id": "waydroid.com.google.android.youtube",
            "android_pkg": "com.google.android.youtube",
        })
        self.assertEqual(sp.sm.state, "idle")
        self.assertTrue(app._android_launch_cancel.is_set())
        self.assertEqual(
            ctl.match_suppressed_window({"app_id": "waydroid.com.google.android.youtube", "title": "YouTube"}),
            "close",
        )

    def test_switcher_pick_loading_card_does_not_relaunch(self):
        from unittest import mock
        import app_switcher

        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.app = mock.MagicMock()
        closed = []
        sw.close = lambda *a, **kw: closed.append((a, kw))
        sw._on_pick({
            "app_id": "waydroid.com.google.android.youtube",
            "android_pkg": "com.google.android.youtube",
            "loading": True,
            "active": True,
            "minimized": False,
        })
        self.assertEqual(len(closed), 1)
        sw.app.launch_android_app.assert_not_called()
        sw.app.launch_desktop_app.assert_not_called()

    def test_a1_open_tile_cli_exit_code_both_directions(self):
        """A1: a launch-tile D-Bus hívás 0-s visszatérési értéke a siker; nem-nulla/kivétel = tartalék indítás."""
        import _helpers
        ns = _helpers.load_defs("launcher.py", ["handle_open_tile_cli"])
        handle_open_tile_cli = ns["handle_open_tile_cli"]
        apps = [("Fájlok", "", ("desktop_id", "org.gnome.Nautilus.desktop"), None, "org.gnome.Nautilus")]
        # Siker (rc == 0): nem indul közvetlenül még egyszer
        launched = []
        calls = []
        res_ok = handle_open_tile_cli(
            0, apps,
            activate_fn=lambda act, str_param=None: (calls.append((act, str_param)) or 0),
            launch_fn=lambda ent: launched.append(ent),
        )
        self.assertEqual(res_ok, "dbus")
        self.assertEqual(calls, [("launch-tile", "0")])
        self.assertEqual(launched, [])

        # Hiba (rc == 1): fallback közvetlen indítás + nav-app-launched
        launched.clear()
        calls.clear()
        res_err = handle_open_tile_cli(
            0, apps,
            activate_fn=lambda act, str_param=None: (calls.append((act, str_param)) or 1),
            launch_fn=lambda ent: launched.append(ent),
        )
        self.assertEqual(res_err, "fallback")
        self.assertEqual([c[0] for c in calls], ["launch-tile", "nav-app-launched"])
        self.assertEqual(len(launched), 1)

        # Kivétel: fallback közvetlen indítás
        launched.clear()
        def _boom(_act, str_param=None):
            raise RuntimeError("no bus")
        res_exc = handle_open_tile_cli(
            0, apps,
            activate_fn=_boom,
            launch_fn=lambda ent: launched.append(ent),
        )
        self.assertEqual(res_exc, "fallback")
        self.assertEqual(len(launched), 1)

        # False (bool) nem téveszthető össze a 0 kilépési kóddal
        launched.clear()
        res_bool = handle_open_tile_cli(
            0, apps,
            activate_fn=lambda act, str_param=None: False,
            launch_fn=lambda ent: launched.append(ent),
        )
        self.assertEqual(res_bool, "fallback")
        self.assertEqual(len(launched), 1)

    def test_a3_blank_check_uses_wayland_capture_not_grim_t(self):
        """A3: _is_window_content_drawn a capture_toplevel_png-t használja (nem grim -T-t)."""
        from unittest import mock
        import tempfile
        import os
        import toplevels

        def fake_cap(out_path, app_id=None, identifier=None, scale=0.25, timeout=0.35):
            with open(out_path, "wb") as f:
                f.write(b"fake")
            return True

        with mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}, clear=False):
            os.environ.pop("PTH_TEST", None)
            try:
                with mock.patch.object(toplevels, "capture_toplevel_png", side_effect=fake_cap) as m_cap, \
                     mock.patch.object(android_splash.pth_thumbs, "is_blank_png", return_value=True):
                    drawn = android_splash._is_window_content_drawn("chromium", identifier="ext-abc")
                    self.assertFalse(drawn)
                    m_cap.assert_called_once()
                    self.assertEqual(m_cap.call_args.kwargs.get("identifier"), "ext-abc")
                with mock.patch.object(toplevels, "capture_toplevel_png", side_effect=fake_cap), \
                     mock.patch.object(android_splash.pth_thumbs, "is_blank_png", return_value=False):
                    self.assertTrue(android_splash._is_window_content_drawn("chromium", identifier="ext-abc"))
                with mock.patch.object(toplevels, "capture_toplevel_png", return_value=False):
                    self.assertTrue(android_splash._is_window_content_drawn("chromium", identifier="ext-abc"))
            finally:
                os.environ["PTH_TEST"] = "1"
        self.assertTrue(tempfile.gettempdir())

    def test_a4_windowless_command_tile_completes_without_error(self):
        """A4: ablak nélkül, 0-val kilépő parancs-csempe rövid idő után command_done-nal zár."""
        import os
        from unittest import mock

        class _DoneProc:
            def poll(self):
                return 0

        class _EmptyCli:
            def pump_nonblocking(self):
                return False

            def snapshot(self):
                return []

            def close_conn(self):
                pass

        spec = {"kind": "command", "app_id": "", "match": "", "name": "Próba"}
        with mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}, clear=False):
            os.environ.pop("PTH_TEST", None)
            try:
                ok, reason, win = android_splash.wait_desktop_visual_ready(
                    spec, before_ids=set(), proc=_DoneProc(),
                    timeout_s=5.0, wl_cli=_EmptyCli(), close_cli=True,
                    command_exit_grace_s=0.05,
                )
            finally:
                os.environ["PTH_TEST"] = "1"
        self.assertTrue(ok)
        self.assertEqual(reason, "command_done")
        self.assertIsNone(win)

    def test_a2_wait_desktop_uses_passed_wayland_connection(self):
        """A2: a before_ids és az utána ellenőrzés ugyanazon a wl_cli kapcsolaton zajlik."""
        import os
        from unittest import mock

        class _FakeCli:
            def __init__(self):
                self.closed = False
                self.snaps = 0

            def pump_nonblocking(self):
                return True

            def snapshot(self):
                self.snaps += 1
                # A régi ablak (id=10) NEM új, a frissen nyílt (id=11) igen
                wins = [{"id": 10, "identifier": "ext-old", "app_id": "chromium", "title": "Régi", "minimized": False, "active": False}]
                if self.snaps >= 2:
                    wins.append({"id": 11, "identifier": "ext-new", "app_id": "chromium", "title": "Új", "minimized": False, "active": True})
                return wins

            def close_conn(self):
                self.closed = True

        cli = _FakeCli()
        spec = {"kind": "browser", "app_id": "chromium", "desktop_id": "", "match": "chromium", "name": "Chromium"}
        with mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}, clear=False):
            os.environ.pop("PTH_TEST", None)
            try:
                with mock.patch.object(android_splash.pth_toplevels, "query_toplevel_size", return_value=(1280, 620)), \
                     mock.patch.object(android_splash, "_is_window_content_drawn", return_value=True) as m_drawn, \
                     mock.patch.object(android_splash.pth_toplevels, "WaylandToplevelClient", side_effect=AssertionError("Nem szabad új kapcsolatot nyitni!")):
                    ok, reason, win = android_splash.wait_desktop_visual_ready(
                        spec, before_ids={10}, before_active_id=10, before_minimized_ids=(),
                        timeout_s=3.0, settle_ms=10, wl_cli=cli, close_cli=True,
                    )
            finally:
                os.environ["PTH_TEST"] = "1"
        self.assertTrue(ok)
        self.assertEqual(reason, "ready")
        self.assertEqual(win["identifier"], "ext-new")
        self.assertTrue(cli.closed)
        m_drawn.assert_called_with("chromium", identifier="ext-new")


if __name__ == "__main__":
    unittest.main()
