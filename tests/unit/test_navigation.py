"""Központi navigációs logika (src/navigation.py) egységtesztjei – a DESIGN.md táblázat minden átmenetére."""
import os
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401
import navigation as nav


class TestNavigationTransitions(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.st = nav.NavigationState(logger=lambda cat, ev, d: self.events.append((cat, ev, d)))

    # 1. Ház gomb: bármely állapotból mindig Kezdőlap
    def test_01_home_from_anywhere(self):
        self.st.open_page("apps", reason="dock")
        self.st.set_apps_scroll(240.0)
        self.st.launch_app("android:com.google.android.youtube", package="com.google.android.youtube", source="apps")
        res = self.st.go_home(reason="bar_home")
        self.assertEqual(res["dest"]["page"], "home")
        self.assertTrue(res["minimize_all"])
        self.assertTrue(res["hide_osk"])
        self.assertEqual(self.st.launcher_page, "home")
        self.assertIsNone(self.st.active_app)
        self.assertEqual(self.st.nav_stack, [])
        self.assertEqual(self.st.apps_scroll_y, 0.0)

    # 2–3. Kezdőlap -> Összes app / Beállítások
    def test_02_open_apps_and_settings_push_home(self):
        self.st.open_page("apps", reason="dock_apps")
        self.assertEqual(self.st.launcher_page, "apps")
        self.assertEqual(self.st.nav_stack[-1]["page"], "home")

        self.st.open_page("settings", path="halozat/wifi", reason="top_wifi")
        self.assertEqual(self.st.launcher_page, "settings")
        self.assertEqual(self.st.settings_path, "halozat/wifi")
        self.assertEqual([x["page"] for x in self.st.nav_stack], ["home", "apps"])

    # 4 & 11. Kezdőlap/dokk -> app -> lerakás -> Kezdőlap
    def test_03_dock_launch_minimize_returns_home(self):
        self.st.launch_app("android:com.google.android.youtube", package="com.google.android.youtube", source="home")
        res = self.st.minimize_app("android:com.google.android.youtube", live_app_keys={"android:com.google.android.youtube"})
        self.assertEqual(res["dest"]["page"], "home")
        self.assertTrue(res["minimize_all"])
        self.assertEqual(self.st.launcher_page, "home")

    # 5 & 10. Összes app (scroll_y=320) -> YouTube -> lerakás -> Összes app ugyanazzal a görgetéssel
    def test_04_apps_launch_minimize_returns_apps_with_same_scroll(self):
        self.st.open_page("apps", reason="dock_apps")
        self.st.set_apps_scroll(320.5)
        self.st.launch_app(
            "android:com.google.android.youtube",
            package="com.google.android.youtube",
            source="apps",
            scroll_y=320.5,
        )
        # Kritikus: az indítás NEM válthatta home-ra a launcher_page-et!
        self.assertEqual(self.st.launcher_page, "apps")
        res = self.st.minimize_app(
            "android:com.google.android.youtube",
            live_app_keys={"android:com.google.android.youtube", "win:chromium"},
        )
        self.assertEqual(res["dest"]["page"], "apps")
        self.assertAlmostEqual(res["dest"]["scroll_y"], 320.5)
        self.assertTrue(res["preserve_scroll"])
        self.assertTrue(res["minimize_all"])  # Chromium nem ugorhat elő!
        self.assertEqual(self.st.launcher_page, "apps")
        self.assertAlmostEqual(self.st.apps_scroll_y, 320.5)

    # 14. Összes app -> YouTube -> X -> Összes app (több app nyitva, más app nem ugrik elő)
    def test_05_apps_launch_close_returns_apps_without_popping_other_app(self):
        self.st.open_page("apps")
        self.st.set_apps_scroll(180.0)
        self.st.launch_app("android:com.google.android.youtube", package="com.google.android.youtube", source="apps")
        res = self.st.close_app(
            "android:com.google.android.youtube",
            live_app_keys={"android:com.google.android.youtube", "android:com.android.chrome"},
        )
        self.assertEqual(res["dest"]["page"], "apps")
        self.assertAlmostEqual(res["scroll_y"], 180.0)
        self.assertTrue(res["minimize_all"])
        self.assertIsNone(res["activate_app"])

    # 6. Beállításokból indított app -> lerakás -> Beállítások ugyanarra az útvonalra
    def test_06_settings_origin_preserved(self):
        self.st.open_page("settings", path="android")
        self.st.launch_app("android:com.android.settings", package="com.android.settings", source="ui")
        res = self.st.minimize_app("android:com.android.settings")
        self.assertEqual(res["dest"]["page"], "settings")
        self.assertEqual(res["dest"]["path"], "android")

    # 7–9. Appváltó megnyitása Összes appból -> app aktiválása -> lerakás -> Összes app (scroll megmarad)
    def test_07_switcher_from_apps_returns_to_apps(self):
        self.st.open_page("apps")
        self.st.set_apps_scroll(410.0)
        self.st.open_overlay("app_switcher")
        self.st.launch_app("win:chromium", app_id="chromium", source="switcher")
        res = self.st.minimize_app("win:chromium", live_app_keys={"win:chromium"})
        self.assertEqual(res["dest"]["page"], "apps")
        self.assertAlmostEqual(res["scroll_y"], 410.0)
        self.assertTrue(res["minimize_all"])

    # 9 & 12. Appváltó megnyitása élő appból (App A) -> App B -> lerakás -> vissza App A-ra, majd App A lerakása -> origin
    def test_08_switcher_from_live_app_returns_to_prev_app_then_origin(self):
        self.st.open_page("apps")
        self.st.set_apps_scroll(150.0)
        self.st.launch_app("win:chromium", app_id="chromium", source="apps")
        self.st.open_overlay("app_switcher")
        self.st.launch_app("win:org.gnome.nautilus", app_id="org.gnome.Nautilus", source="switcher")

        # Nautilus lerakása -> vissza Chromiumra
        r1 = self.st.minimize_app("win:org.gnome.nautilus", live_app_keys={"win:chromium", "win:org.gnome.nautilus"})
        self.assertEqual(r1["dest"]["kind"], "app")
        self.assertEqual(r1["dest"]["app_key"], "win:chromium")
        self.assertFalse(r1["minimize_all"])

        # Chromium lerakása -> vissza Összes app (150.0)
        r2 = self.st.minimize_app("win:chromium", live_app_keys={"win:chromium", "win:org.gnome.nautilus"})
        self.assertEqual(r2["dest"]["kind"], "launcher")
        self.assertEqual(r2["dest"]["page"], "apps")
        self.assertAlmostEqual(r2["scroll_y"], 150.0)
        self.assertTrue(r2["minimize_all"])

    # 13. Érvénytelen / megszűnt origin -> Kezdőlap tartalék
    def test_09_missing_or_closed_origin_falls_back_to_home(self):
        self.st.launch_app("win:chromium", app_id="chromium", source="home")
        self.st.open_overlay("app_switcher")
        self.st.launch_app("win:org.gnome.nautilus", app_id="org.gnome.Nautilus", source="switcher")
        # Chromium közben bezáródott (nincs a live_app_keys-ben!)
        r = self.st.minimize_app("win:org.gnome.nautilus", live_app_keys={"win:org.gnome.nautilus"})
        self.assertEqual(r["dest"]["kind"], "launcher")
        self.assertEqual(r["dest"]["page"], "home")

    # 13b. Ön-origin és ciklus elleni védelem
    def test_10_self_origin_and_cycle_prevention(self):
        self.st.launch_app("win:a", app_id="a", source="home")
        # Ugyanazt az appot választjuk ki újra az Appváltóból
        self.st.open_overlay("app_switcher")
        self.st.launch_app("win:a", app_id="a", source="switcher")
        self.assertEqual(self.st.app_origins["win:a"]["page"], "home")

        # A -> Appváltó -> B -> Appváltó -> A (ciklus!)
        self.st.open_overlay("app_switcher")
        self.st.launch_app("win:b", app_id="b", source="switcher")
        self.assertEqual(self.st.app_origins["win:b"]["app_key"], "win:a")
        self.st.open_overlay("app_switcher")
        self.st.launch_app("win:a", app_id="a", source="switcher")
        # A originje NEM mutathat B-re (ciklus lenne)
        self.assertNotEqual(self.st.app_origins["win:a"].get("app_key"), "win:b")

    # 13c. Transient oldal (clean/ask/first_run) soha nem lehet origin
    def test_11_transient_page_never_becomes_origin(self):
        self.st.open_page("clean", push=False)
        self.st.launch_app("win:chromium", app_id="chromium", source="ui")
        self.assertEqual(self.st.app_origins["win:chromium"]["page"], "home")

    # 17. Android gyökér-Vissza -> origin
    def test_12_app_back_root_returns_to_origin(self):
        self.st.open_page("apps")
        self.st.set_apps_scroll(260.0)
        self.st.launch_app("android:com.android.vending", package="com.android.vending", source="apps")
        res = self.st.app_back_root("android:com.android.vending", live_app_keys={"android:com.android.vending"})
        self.assertEqual(res["dest"]["page"], "apps")
        self.assertAlmostEqual(res["scroll_y"], 260.0)
        self.assertTrue(res["minimize_all"])

    # 18–22. Vissza gomb láncok a launcheren
    def test_13_launcher_back_chains(self):
        # Kezdőlap -> Beállítások aloldal -> Vissza -> Beállítások gyökér -> Vissza -> Kezdőlap
        self.st.open_page("settings", path="halozat/wifi")
        r1 = self.st.launcher_back(settings_can_pop=True)
        self.assertEqual(r1["action"], "settings_back")

        # Overlay nyitva -> Vissza bezárja, nem lép ki
        self.st.open_overlay("quick_settings")
        r_ov = self.st.launcher_back(settings_can_pop=False)
        self.assertEqual(r_ov["action"], "close_overlay")
        self.assertEqual(r_ov["overlay"], "quick_settings")
        self.assertEqual(self.st.launcher_page, "settings")

        # Beállítások gyökér -> Vissza -> Kezdőlap
        r2 = self.st.launcher_back(settings_can_pop=False)
        self.assertEqual(r2["action"], "show_page")
        self.assertEqual(r2["dest"]["page"], "home")

        # Kezdőlap -> Összes app -> Vissza -> Kezdőlap
        self.st.open_page("apps")
        r3 = self.st.launcher_back()
        self.assertEqual(r3["action"], "show_page")
        self.assertEqual(r3["dest"]["page"], "home")

        # Kezdőlap -> Vissza -> marad Kezdőlapon
        r4 = self.st.launcher_back()
        self.assertEqual(r4["action"], "noop_home")

    # 23. Három Android app egymás után -> mindegyik lerakása vissza az originre
    def test_14_three_android_apps_sequential_minimize(self):
        pkgs = [
            "com.google.android.youtube",
            "com.android.chrome",
            "com.android.vending",
        ]
        self.st.open_page("apps")
        self.st.set_apps_scroll(95.0)
        live = set()
        for pkg in pkgs:
            key = nav.make_app_key("android", pkg)
            live.add(key)
            self.st.launch_app(key, package=pkg, source="apps", scroll_y=95.0)
            res = self.st.minimize_app(key, live_app_keys=live)
            self.assertEqual(res["dest"]["page"], "apps")
            self.assertAlmostEqual(res["scroll_y"], 95.0)
            self.assertTrue(res["minimize_all"])

    # 24. Linux .desktop ID vs. Wayland app_id eltérés (pl. Snap Chromium) megőrzi az origint
    def test_15_controller_aliases_desktop_id_to_wayland_app_id(self):
        calls = []

        class _FakeAppsPage:
            def get_scroll_y(self):
                return 215.0

        class _FakeLauncher:
            apps_page = _FakeAppsPage()
            win = None
            android_header = None
            _toplevel_monitor_wins = []

            def _show_raw(self, page, push=False, preserve_scroll=False, scroll_y=None):
                calls.append((page, preserve_scroll, scroll_y))

        old_test = os.environ.get("PTH_TEST")
        os.environ["PTH_TEST"] = "1"
        try:
            app = _FakeLauncher()
            ctl = nav.NavigationController(app)
            ctl.show_page("apps", reason="ui")
            ctl.note_app_launch("win:chromium_chromium", app_id="chromium_chromium", source="apps", scroll_y=215.0)
            # Wayland ablak eltérő app_id-val jelenik meg
            wins = [{"id": 10, "app_id": "chromium", "title": "Chromium", "active": True, "minimized": False}]
            app._toplevel_monitor_wins = wins
            ctl.on_windows_changed(wins)
            self.assertIn("win:chromium", ctl.state.app_origins)
            self.assertEqual(ctl.state.app_origins["win:chromium"]["page"], "apps")
            self.assertAlmostEqual(ctl.state.app_origins["win:chromium"]["scroll_y"], 215.0)

            ctl.minimize_active(source="titlebar")
            self.assertEqual(ctl.state.launcher_page, "apps")
            self.assertEqual(calls[-1], ("apps", True, 215.0))
        finally:
            if old_test is None:
                os.environ.pop("PTH_TEST", None)
            else:
                os.environ["PTH_TEST"] = old_test

    # 25. Saját magától bezáródó app (Ctrl+Q) visszatér az originre, induláskor viszont nem ugrik vissza korán
    def test_16_controller_external_close_returns_to_origin_only_after_seen(self):
        calls = []

        class _FakeLauncher:
            apps_page = None
            win = None
            android_header = None
            _toplevel_monitor_wins = []

            def _show_raw(self, page, push=False, preserve_scroll=False, scroll_y=None):
                calls.append((page, preserve_scroll, scroll_y))

        old_test = os.environ.get("PTH_TEST")
        os.environ["PTH_TEST"] = "1"
        try:
            app = _FakeLauncher()
            ctl = nav.NavigationController(app)
            ctl.show_page("apps", reason="ui")
            ctl.note_app_launch("win:org.gnome.nautilus", app_id="org.gnome.Nautilus", source="apps", scroll_y=140.0)
            # Ablak még nem jelent meg -> üres lista NEM ugorhat vissza korán
            ctl.on_windows_changed([])
            self.assertIsNotNone(ctl.state.active_app)
            self.assertEqual(len(calls), 1)  # csak az eredeti show_page("apps")

            # Ablak megjelenik, majd bezáródik magától
            wins = [{"id": 11, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": True, "minimized": False}]
            ctl.on_windows_changed(wins)
            self.assertTrue(ctl._seen_active_window)
            ctl.on_windows_changed([])
            self.assertIsNone(ctl.state.active_app)
            self.assertEqual(ctl.state.launcher_page, "apps")
            self.assertEqual(calls[-1], ("apps", True, 140.0))
        finally:
            if old_test is None:
                os.environ.pop("PTH_TEST", None)
            else:
                os.environ["PTH_TEST"] = old_test

    # 26. Lerakás közbeni közbenső Wayland esemény nem válthat ki hamis win_vanished -> home ugrást
    def test_17_minimize_suppresses_stale_wayland_win_vanished_race(self):
        calls = []

        class _FakeLauncher:
            apps_page = None
            win = None
            android_header = None
            _toplevel_monitor_wins = []

            def _show_raw(self, page, push=False, preserve_scroll=False, scroll_y=None):
                calls.append((page, preserve_scroll, scroll_y))

        old_test = os.environ.get("PTH_TEST")
        os.environ["PTH_TEST"] = "1"
        try:
            app = _FakeLauncher()
            ctl = nav.NavigationController(app)
            ctl.show_page("apps", reason="ui")
            ctl.note_app_launch("android:com.google.android.youtube", package="com.google.android.youtube", source="apps", scroll_y=180.0)
            vis = [{"id": 20, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube", "active": True, "minimized": False}]
            app._toplevel_monitor_wins = vis
            ctl.on_windows_changed(vis)

            # Lerakás elindul: átáll apps-ra, de az aszinkron minimize még nem ért véget
            ctl.minimize_active(source="android_header")
            self.assertEqual(ctl.state.launcher_page, "apps")

            # Közbenső Wayland esemény még láthatónak mutatja, majd eltűnik (minimized=True)
            ctl.on_windows_changed(vis)
            ctl.on_windows_changed([dict(vis[0], active=False, minimized=True)])
            self.assertEqual(ctl.state.launcher_page, "apps")
            self.assertEqual(calls[-1][0], "apps")

            # Ugyanarra az állapotra a persist_state() nem ír feleslegesen újra
            with tempfile.TemporaryDirectory() as td, \
                 mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td}):
                ctl._last_persisted_payload = None
                ctl.persist_state()
                nav_p = nav.controller_state_path()
                st0 = os.stat(nav_p)
                with open(nav_p, "w", encoding="utf-8") as f:
                    f.write("marker")
                ctl.persist_state()
                with open(nav_p, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "marker")
                if os.name == "posix":
                    self.assertEqual(st0.st_mode & 0o777, 0o600)
        finally:
            if old_test is None:
                os.environ.pop("PTH_TEST", None)
            else:
                os.environ["PTH_TEST"] = old_test


class TestSubprocessCleanupS05(unittest.TestCase):
    def test_focus_launcher_window_uses_run_with_timeout_on_daemon_thread(self):
        import subprocess
        import threading

        ctl = nav.NavigationController.__new__(nav.NavigationController)
        ctl.app = mock.MagicMock()
        ctl.app.win = None
        done = threading.Event()
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"] = cmd
            seen["timeout"] = kw.get("timeout")
            seen["daemon"] = threading.current_thread().daemon
            done.set()

        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=False), \
             mock.patch.dict(os.environ, {"PTH_TEST": ""}, clear=False), \
             mock.patch.object(subprocess, "run", side_effect=fake_run), \
             mock.patch.object(subprocess, "Popen", side_effect=AssertionError("nem használhat Popen-t")):
            ctl._focus_launcher_window()
            self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(seen["cmd"][:3], ["wlrctl", "toplevel", "focus"])
        self.assertEqual(seen["timeout"], 2.0)
        self.assertTrue(seen["daemon"])

    def test_keyclick_play_click_blocking_kills_and_waits_on_timeout(self):
        import ast
        import pathlib
        import subprocess

        src = pathlib.Path(__file__).resolve().parents[2] / "src" / "keyclick.py"
        tree = ast.parse(src.read_text(encoding="utf-8"))
        fn_node = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "_play_click_blocking"
        )
        proc = mock.MagicMock()
        proc.communicate.side_effect = subprocess.TimeoutExpired(cmd=["pacat"], timeout=4)
        fake_sub = mock.MagicMock()
        fake_sub.TimeoutExpired = subprocess.TimeoutExpired
        fake_sub.DEVNULL = subprocess.DEVNULL
        fake_sub.PIPE = subprocess.PIPE
        fake_sub.Popen.return_value = proc
        ns = {
            "os": os,
            "subprocess": fake_sub,
            "pth_settings": mock.MagicMock(),
            "_click_play_cmd": lambda vol, sink: (["pacat"], b"\x00\x00"),
            "get_default_sink": lambda: "dummy-sink",
        }
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), str(src), "exec"), ns)  # noqa: S102  # saját forrásfájl AST-jéből kiszerelt függvényteszt GTK nélkül
        ok = ns["_play_click_blocking"](50, "dummy-sink")
        self.assertTrue(ok)
        proc.kill.assert_called_once()
        proc.wait.assert_called_once_with(timeout=1.0)


class TestSwitcherWinVanishedGuard(unittest.TestCase):
    def _make_ctl(self, switcher_visible=False, overlay=None):
        calls = []
        sw = mock.MagicMock()
        sw.is_visible.return_value = switcher_visible
        sw._populate.side_effect = lambda wins_snapshot=None: calls.append(("refresh", wins_snapshot))
        app = mock.MagicMock()
        app.app_switcher = sw
        app.android_header = mock.MagicMock()
        app.android_splash = None
        app.app_exit = None
        app._show_raw.side_effect = lambda page, **kw: calls.append(("show", page))
        ctl = nav.NavigationController(app)
        ctl.state.overlay = overlay
        ctl.persist_state = lambda: None
        return ctl, sw, app, calls

    def test_minimized_android_app_does_not_close_switcher(self):
        ctl, sw, _app, calls = self._make_ctl(switcher_visible=True, overlay="app_switcher")
        vis = [{"id": 1, "app_id": "waydroid.com.android.chrome", "title": "Chrome", "active": True, "minimized": False}]
        minimized = [{"id": 1, "app_id": "waydroid.com.android.chrome", "title": "Chrome", "active": False, "minimized": True}]
        with mock.patch.object(nav.pth_android, "is_fixed_window", return_value=True), \
             mock.patch.object(nav.pth_android, "get_open_packages", return_value=["com.android.chrome", "com.google.android.youtube"]), \
             mock.patch.object(nav.pth_android, "get_runtime_state", return_value={"package": "com.android.chrome"}):
            ctl.on_windows_changed(vis)
            self.assertTrue(ctl._seen_active_window)
            ctl._suppress_win_until = 0.0
            ctl.on_windows_changed(minimized)
        self.assertEqual(ctl.state.overlay, "app_switcher")
        self.assertEqual(ctl.state.active_app["app_key"], "android:com.android.chrome")
        self.assertEqual(calls, [])

    def test_minimized_linux_app_does_not_trigger_win_vanished(self):
        ctl, _sw, _app, calls = self._make_ctl(switcher_visible=False, overlay=None)
        vis = [{"id": 2, "app_id": "chromium", "title": "Chromium", "active": True, "minimized": False}]
        minimized = [{"id": 2, "app_id": "chromium", "title": "Chromium", "active": False, "minimized": True}]
        with mock.patch.object(nav.pth_android, "is_fixed_window", return_value=True), \
             mock.patch.object(nav.pth_android, "get_open_packages", return_value=[]), \
             mock.patch.object(nav.pth_android, "get_runtime_state", return_value={}):
            ctl.on_windows_changed(vis)
            ctl.on_windows_changed(minimized)
        self.assertEqual(ctl.state.active_app["app_key"], "win:chromium")
        self.assertEqual(calls, [])

    def test_real_close_while_switcher_open_only_refreshes_cards(self):
        ctl, sw, _app, calls = self._make_ctl(switcher_visible=True, overlay="app_switcher")
        vis = [{"id": 1, "app_id": "waydroid.com.android.chrome", "title": "Chrome", "active": True, "minimized": False}]
        with mock.patch.object(nav.pth_android, "is_fixed_window", return_value=True), \
             mock.patch.object(nav.pth_android, "get_open_packages", return_value=["com.android.chrome"]), \
             mock.patch.object(nav.pth_android, "get_runtime_state", return_value={"package": "com.android.chrome"}):
            ctl.on_windows_changed(vis)
        # Valódi bezárás (ablak eltűnt a listából) nyitott Appváltó mellett
        with mock.patch.object(nav.pth_android, "is_fixed_window", return_value=True), \
             mock.patch.object(nav.pth_android, "get_open_packages", return_value=[]), \
             mock.patch.object(nav.pth_android, "get_runtime_state", return_value={}):
            ctl.on_windows_changed([])
        self.assertEqual(ctl.state.overlay, "app_switcher")
        self.assertIsNone(ctl.state.active_app)
        sw.close.assert_not_called()
        self.assertEqual(calls, [("refresh", [])])

    def test_real_close_without_switcher_returns_to_origin(self):
        ctl, _sw, _app, calls = self._make_ctl(switcher_visible=False, overlay=None)
        ctl.state.launcher_page = "apps"
        ctl.note_app_launch("win:chromium", app_id="chromium", source="apps")
        vis = [{"id": 2, "app_id": "chromium", "title": "Chromium", "active": True, "minimized": False}]
        with mock.patch.object(nav.pth_android, "is_fixed_window", return_value=True), \
             mock.patch.object(nav.pth_android, "get_open_packages", return_value=[]), \
             mock.patch.object(nav.pth_android, "get_runtime_state", return_value={}):
            ctl.on_windows_changed(vis)
            ctl.on_windows_changed([])
        self.assertEqual(ctl.state.launcher_page, "apps")
        self.assertEqual(calls, [("show", "apps")])

    def test_minimize_and_back_for_apps_and_home_origins(self):
        cases = [
            ("apps", "win:chromium", "chromium", "", [{"id": 1, "app_id": "chromium", "title": "C", "active": True, "minimized": False}], [], {}, "home"),
            ("apps", "android:com.google.android.youtube", "waydroid.com.google.android.youtube", "com.google.android.youtube", [{"id": 2, "app_id": "waydroid.com.google.android.youtube", "title": "YT", "active": True, "minimized": False}], ["com.google.android.youtube"], {"package": "com.google.android.youtube"}, "home"),
            ("home", "win:chromium", "chromium", "", [{"id": 1, "app_id": "chromium", "title": "C", "active": True, "minimized": False}], [], {}, "noop_home"),
            ("home", "android:com.google.android.youtube", "waydroid.com.google.android.youtube", "com.google.android.youtube", [{"id": 2, "app_id": "waydroid.com.google.android.youtube", "title": "YT", "active": True, "minimized": False}], ["com.google.android.youtube"], {"package": "com.google.android.youtube"}, "noop_home"),
        ]
        for origin, app_key, app_id, pkg, vis, open_pkgs, rt, expected_back in cases:
            with self.subTest(origin=origin, app_key=app_key):
                ctl, _sw, app, calls = self._make_ctl(switcher_visible=False, overlay=None)
                app.apps_page = None
                app.tiles_mgr = None
                app.power_menu = None
                app.vol_popover = None
                app.quick_settings = None
                app.app_switcher = None
                app.settings_frame = None
                app.first_run = None
                app.alarm_on = False
                app.stack = mock.MagicMock()
                app.stack.get_visible_child_name.side_effect = lambda _c=ctl: _c.state.launcher_page
                app._toplevel_monitor_wins = vis
                with mock.patch.dict(os.environ, {"PTH_TEST": "1"}), \
                     mock.patch.object(nav.pth_android, "is_fixed_window", return_value=True), \
                     mock.patch.object(nav.pth_android, "get_open_packages", return_value=open_pkgs), \
                     mock.patch.object(nav.pth_android, "get_runtime_state", return_value=rt):
                    if origin == "apps":
                        ctl.show_page("apps", push=True, reason="ui")
                    ctl.note_app_launch(app_key, app_id=app_id, package=pkg, source=origin, scroll_y=120.0 if origin == "apps" else None)
                    ctl.on_windows_changed(vis)
                    ctl.minimize_active(source="titlebar")
                    # Lerakás utáni késői minimized=True esemény ne rontsa el a célt
                    ctl.on_windows_changed([dict(vis[0], active=False, minimized=True)])
                    self.assertEqual(ctl.state.launcher_page, origin)
                    self.assertIsNone(ctl.state.active_app)
                    ctl.handle_launcher_back(reason="waybar")
                    if expected_back == "home":
                        self.assertEqual(ctl.state.launcher_page, "home")
                        self.assertEqual(calls[-1], ("show", "home"))
                    else:
                        self.assertEqual(ctl.state.launcher_page, "home")

    def test_switcher_open_after_external_minimize_uses_launcher_place(self):
        ctl, _sw, app, _calls = self._make_ctl(switcher_visible=False, overlay=None)
        app.apps_page = None
        vis = [{"id": 2, "app_id": "chromium", "title": "Chromium", "active": True, "minimized": False}]
        minimized = [{"id": 2, "app_id": "chromium", "title": "Chromium", "active": False, "minimized": True}]
        with mock.patch.dict(os.environ, {"PTH_TEST": "1"}), \
             mock.patch.object(nav.pth_android, "is_fixed_window", return_value=True), \
             mock.patch.object(nav.pth_android, "get_open_packages", return_value=[]), \
             mock.patch.object(nav.pth_android, "get_runtime_state", return_value={}):
            ctl.show_page("apps", push=True, reason="ui")
            ctl.note_app_launch("win:chromium", app_id="chromium", source="apps", scroll_y=200.0)
            app._toplevel_monitor_wins = vis
            ctl.on_windows_changed(vis)
            app._toplevel_monitor_wins = minimized
            ctl.on_windows_changed(minimized)
            # Nincs látható előtér-app, tehát a pre_switcher_place az Összes app legyen
            ctl.on_switcher_open()
        self.assertEqual(ctl.state.pre_switcher_place["kind"], "launcher")
        self.assertEqual(ctl.state.pre_switcher_place["page"], "apps")
        self.assertAlmostEqual(ctl.state.pre_switcher_place["scroll_y"], 200.0)


if __name__ == "__main__":
    unittest.main()
