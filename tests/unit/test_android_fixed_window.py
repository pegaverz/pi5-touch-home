"""Az egyetlen (fix, mindig teljes méretű) Android-ablak logika egységtesztjei."""
import json
import os
import tempfile
import time as _time
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

import _helpers  # noqa: F401
import android
import android_header
import android_sleep
import app_switcher
import display
import fullscreen_watch
import nav
import settings
import splitter
import toast
from test_templates import template


class TestLegacyAndroidSettingsMigration(unittest.TestCase):
    def test_drops_legacy_fixed_window_and_app_modes_silently(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "settings.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({
                    "setup_done": True,
                    "android": {
                        "autostart": True,
                        "sleep_minutes": 30,
                        "fixed_window": False,
                        "app_modes": {"com.android.vending": "portrait"},
                        "keep_enabled_apps": ["com.android.calculator2"],
                    },
                }, f)
            cfg = settings.load(p)
            self.assertTrue(cfg["setup_done"])
            self.assertTrue(cfg["android"]["autostart"])
            self.assertEqual(cfg["android"]["sleep_minutes"], 30)
            self.assertEqual(cfg["android"]["keep_enabled_apps"], ["com.android.calculator2"])
            self.assertNotIn("fixed_window", cfg["android"])
            self.assertNotIn("app_modes", cfg["android"])


class TestAndroidWindowModes(unittest.TestCase):
    def test_legacy_window_state_still_uses_fixed_landscape_geometry(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".config/pi5-touch-home/labwc"), exist_ok=True)
            os.makedirs(os.path.join(d, ".config/pi5-touch-home/waybar"), exist_ok=True)
            with open(os.path.join(d, ".config/pi5-touch-home/display.json"), "w", encoding="utf-8") as f:
                json.dump({"mode": "1280x720", "scale_factor": 1.0}, f)
            with open(os.path.join(d, ".config/pi5-touch-home/waybar/config.jsonc"), "w", encoding="utf-8") as f:
                json.dump({"height": 56}, f)
            with open(os.path.join(d, ".config/pi5-touch-home/labwc/themerc-override"), "w", encoding="utf-8") as f:
                f.write("window.button.height: 44\nwindow.titlebar.padding.height: 0\n")

            old_st = os.environ.get("PTH_ANDROID_STATE")
            st_p = os.path.join(d, "android-window.json")
            os.environ["PTH_ANDROID_STATE"] = st_p
            try:
                for legacy_mode in ("portrait", "split_left", "split_right"):
                    with open(st_p, "w", encoding="utf-8") as f:
                        json.dump({"package": "com.example.app", "mode": legacy_mode}, f)
                    mode, cw, ch = android.app_window_geometry("com.example.app", home_dir=d)
                    self.assertEqual((mode, cw, ch), ("landscape", 1280, 620))
                    self.assertEqual(android.expected_dimensions(home_dir=d), (1280, 720, False))
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st


class TestDisplayWindowRules(unittest.TestCase):
    def test_fixed_window_rules_and_valid_rc_xml(self):
        on_xml_720 = display.android_window_rules_xml(1280, 720, 56, bar_h=44)
        self.assertIn('serverDecoration="no"', on_xml_720)
        self.assertIn('fixedPosition="yes"', on_xml_720)
        self.assertIn('<action name="UnMaximize" />', on_xml_720)
        self.assertIn('<action name="MoveTo" x="0" y="0" />', on_xml_720)
        self.assertIn('<action name="ResizeTo" width="1280" height="720" />', on_xml_720)

        on_xml_1080 = display.android_window_rules_xml(1920, 1080, 84, bar_h=66, border_px=2)
        self.assertIn('<action name="MoveTo" x="0" y="0" />', on_xml_1080)
        self.assertIn('<action name="ResizeTo" width="1920" height="1080" />', on_xml_1080)

        tpl = template("labwc/rc.xml")
        full = (
            tpl.replace("<!--APP-KEYBINDS-->", "")
               .replace("<!--ANDROID-KEYBINDS-->", "")
               .replace("<!--ANDROID-WINDOW-RULES-->", on_xml_720)
        )
        root = ET.fromstring(full)
        rules = [r for r in root.iter("windowRule") if r.get("identifier") == "waydroid*"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].get("serverDecoration"), "no")
        self.assertEqual(rules[0].get("fixedPosition"), "yes")
        # 16c: nincs többé Android átméretező gyorsbillentyű
        kb = display.android_keybinds_xml(1280, 720, 56, bar_h=44, border_px=1)
        self.assertEqual(kb, "")


class TestFullscreenAndNavInFixedMode(unittest.TestCase):
    def test_fullscreen_toggles_without_resize(self):
        class DummyCli:
            def __init__(self):
                self.calls = []

            def set_fullscreen(self, wid, on=True):
                self.calls.append((wid, on))
                return True

        old_test = os.environ.pop("PTH_TEST", None)
        prep_calls = []
        rest_calls = []
        orig_prep = android.prepare_fullscreen_geometry
        orig_rest = android.restore_window_mode
        android.prepare_fullscreen_geometry = lambda wait_s=0.4, app_id=None: prep_calls.append(wait_s) or True
        android.restore_window_mode = lambda home_dir=None, app_id=None: rest_calls.append(True) or True
        try:
            with unittest.mock.patch.object(fullscreen_watch, "_signal_splash", return_value=False):
                cli = DummyCli()
                win = {"id": 7, "app_id": "waydroid.com.android.vending"}
                self.assertTrue(fullscreen_watch.enter_android_fullscreen(cli, win))
                self.assertTrue(fullscreen_watch.exit_android_fullscreen(cli, win))
                self.assertEqual(cli.calls, [(7, True), (7, False)])
                # 16c: nincs többé előkészítő/visszaállító átméretezés!
                self.assertEqual(prep_calls, [])
                self.assertEqual(rest_calls, [])
        finally:
            android.prepare_fullscreen_geometry = orig_prep
            android.restore_window_mode = orig_rest
            if old_test is not None:
                os.environ["PTH_TEST"] = old_test

    def test_nav_exit_fullscreen_skips_resize_when_fixed(self):
        with tempfile.TemporaryDirectory() as d:
            old_test = os.environ.get("PTH_TEST")
            old_rd = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = d
            os.environ.pop("PTH_TEST", None)
            rest_calls = []
            fs_calls = []
            orig_rest = android.restore_window_mode
            orig_set_fs = nav.pth_toplevels.set_window_fullscreen
            android.restore_window_mode = lambda home_dir=None, app_id=None: rest_calls.append(True) or True
            nav.pth_toplevels.set_window_fullscreen = lambda win, on=False: fs_calls.append((win.get("app_id"), on)) or True
            try:
                with unittest.mock.patch.object(nav, "_signal_android_splash", return_value=False):
                    rc = nav.exit_fullscreen({"id": 1, "app_id": "waydroid.com.google.android.youtube"})
                self.assertEqual(rc, 0)
                self.assertEqual(fs_calls, [("waydroid.com.google.android.youtube", False)])
                self.assertEqual(rest_calls, [])
            finally:
                android.restore_window_mode = orig_rest
                nav.pth_toplevels.set_window_fullscreen = orig_set_fs
                if old_test is not None:
                    os.environ["PTH_TEST"] = old_test
                if old_rd is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old_rd


class TestSplitterExcludesAndroid(unittest.TestCase):
    def test_pick_partner_excludes_android_by_default(self):
        wins = [
            {"id": 1, "app_id": "chromium", "title": "Böngésző", "active": True, "minimized": False},
            {"id": 2, "app_id": "waydroid.com.android.vending", "title": "Play", "active": False, "minimized": False},
            {"id": 3, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": False, "minimized": False},
        ]
        self.assertEqual(splitter.pick_partner(wins, 1)["id"], 3)
        wins_no_lin = [wins[0], wins[1]]
        self.assertIsNone(splitter.pick_partner(wins_no_lin, 1))


class TestFixedModeButtonsAndToast(unittest.TestCase):
    def test_splitter_notify_unavailable(self):
        toasts = []
        orig_toast = toast.show_remote
        toast.show_remote = lambda msg, timeout=2.0: toasts.append(msg) or True
        try:
            self.assertTrue(splitter._notify_android_unavailable())
            self.assertEqual(toasts, [toast.ANDROID_FIXED_UNAVAILABLE_MSG])
        finally:
            toast.show_remote = orig_toast


class TestAndroidHeaderVisibility(unittest.TestCase):
    def test_stays_visible_on_focus_loss_and_after_restart(self):
        yt_act = {"id": 10, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube",
                  "active": True, "minimized": False, "fullscreen": False}
        yt_nofocus = dict(yt_act, active=False)
        yt_min = dict(yt_act, active=False, minimized=True)
        yt_fs = dict(yt_act, active=True, fullscreen=True)
        lin_act = {"id": 20, "app_id": "chromium", "title": "Chromium",
                   "active": True, "minimized": False, "fullscreen": False}
        lin_nofocus = dict(lin_act, active=False)

        # 1. Aktív Android → látszik
        w, key = android_header.resolve_header_window(True, [yt_act])
        self.assertIsNotNone(w)
        self.assertEqual(w["id"], 10)

        # 2. Fókuszvesztés (pl. waybar, toast): nem tűnik el!
        w2, key2 = android_header.resolve_header_window(True, [yt_nofocus], last_top_key=key)
        self.assertIsNotNone(w2)
        self.assertEqual(w2["id"], 10)

        # 3. Launcher-újraindítás (last_top_key=None), Android nincs lerakva → azonnal visszajön!
        w3, _ = android_header.resolve_header_window(True, [yt_nofocus], last_top_key=None)
        self.assertIsNotNone(w3)
        self.assertEqual(w3["id"], 10)

        # 4. Kezdőlap (minden ablak lerakva) → eltűnik
        w4, _ = android_header.resolve_header_window(True, [yt_min], last_top_key=key2)
        self.assertIsNone(w4)

        # 5. Appváltó vagy Gyorsbeállítások elöl → eltűnik, de last_top_key megmarad
        w5, k5 = android_header.resolve_header_window(True, [yt_nofocus], last_top_key=key2, switcher_open=True)
        self.assertIsNone(w5)
        self.assertEqual(k5, key2)
        w6, _ = android_header.resolve_header_window(True, [yt_nofocus], last_top_key=key2, qs_open=True)
        self.assertIsNone(w6)

        # 6. Teljes képernyős Android → eltűnik
        w7, _ = android_header.resolve_header_window(True, [yt_fs], last_top_key=key2)
        self.assertIsNone(w7)

        # 7. Linux ablak elöl (és annak fókuszvesztése) → eltűnik
        w8, k8 = android_header.resolve_header_window(True, [lin_act, yt_nofocus], last_top_key=key2)
        self.assertIsNone(w8)
        w9, _ = android_header.resolve_header_window(True, [lin_nofocus, yt_nofocus], last_top_key=k8)
        self.assertIsNone(w9)

        # 8. Kikapcsolt fix mód → sosem jelenik meg
        w10, _ = android_header.resolve_header_window(False, [yt_act])
        self.assertIsNone(w10)


class TestMultiWindowAndFastActivate(unittest.TestCase):
    def test_ensure_waydroid_props_keeps_single_window_hwcomposer(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "waydroid.cfg")
            base = os.path.join(d, "waydroid_base.prop")
            sp = os.path.join(d, "settings.json")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write("[properties]\n")
            with open(base, "w", encoding="utf-8") as f:
                f.write("persist.waydroid.multi_windows=true\n")

            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"android": {}}, f)
            android.ensure_waydroid_props(cfg_path=cfg, base_prop_path=base, density=175, home_dir=d, settings_path=sp)
            with open(base, encoding="utf-8") as f:
                self.assertIn("persist.waydroid.multi_windows=false", f.read())

    def test_open_packages_and_switcher_cards(self):
        with tempfile.TemporaryDirectory() as d:
            old_st = os.environ.get("PTH_ANDROID_STATE")
            os.environ["PTH_ANDROID_STATE"] = os.path.join(d, "android-window.json")
            try:
                android.record_open_package("com.google.android.youtube", home_dir=d)
                android.record_open_package("com.android.chrome", home_dir=d)
                android.record_open_package("com.android.vending", home_dir=d)
                pkgs = android.get_open_packages(home_dir=d)
                self.assertEqual(pkgs, ["com.android.vending", "com.android.chrome", "com.google.android.youtube"])

                wins = [{"id": 1, "app_id": "waydroid.com.android.vending", "title": "Play", "active": True, "minimized": False}]
                entries = app_switcher.build_window_entries(
                    wins, {}, android_active_pkg="com.android.vending", android_open_pkgs=pkgs
                )
                self.assertEqual(len(entries), 3)
                self.assertEqual([e["android_pkg"] for e in entries], pkgs)
                self.assertTrue(entries[0]["active"])
                self.assertFalse(entries[1]["active"])

                rem = android.remove_open_package("com.android.chrome", home_dir=d)
                self.assertEqual(rem, ["com.android.vending", "com.google.android.youtube"])
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st

    def test_find_and_activate_existing_window_skips_relaunch(self):
        wins = [
            {"id": 1, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube",
             "minimized": True, "active": False},
            {"id": 2, "app_id": "waydroid.com.android.chrome", "title": "Chrome",
             "minimized": False, "active": True},
        ]
        with tempfile.TemporaryDirectory() as d:
            old_st = os.environ.get("PTH_ANDROID_STATE")
            os.environ["PTH_ANDROID_STATE"] = os.path.join(d, "android-window.json")
            try:
                android.record_open_package("com.google.android.youtube", home_dir=d)
                android.record_open_package("com.android.chrome", home_dir=d)
                found = android.find_existing_window("com.google.android.youtube", wins=wins, home_dir=d)
                self.assertIsNotNone(found)
                self.assertEqual(found["id"], 1)
                self.assertIsNone(android.find_existing_window("com.android.vending", wins=wins, home_dir=d))
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st


class TestAndroidNetWatchdog(unittest.TestCase):
    def test_sleep_manager_checks_and_heals_when_running_and_on_route_change(self):
        import time as _time
        checks = []
        heals = []
        now_t = [100.0]
        route = [("wlan0", "0101A8C0")]
        net_state = ["ok"]

        def do_check():
            checks.append(now_t[0])
            return net_state[0]

        def do_heal():
            heals.append(now_t[0])
            net_state[0] = "ok"
            return "ok"

        mgr = android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            active_window_fn=lambda: None,
            container_state_fn=lambda: "RUNNING",
            is_playing_fn=lambda: False,
            freeze_fn=lambda: True,
            unfreeze_fn=lambda: True,
            now_fn=lambda: now_t[0],
            activity_age_fn=lambda: None,
            wake_heal_fn=do_heal,
            net_check_fn=do_check,
            net_check_interval_s=45.0,
            host_route_fn=lambda: tuple(route),
        )
        # 1. Első futás: ellenőriz, ok -> nem gyógyít
        mgr.step()
        _time.sleep(0.05)
        self.assertEqual(len(checks), 1)
        self.assertEqual(len(heals), 0)

        # 2. 10 mp múlva még nem esedékes, route változatlan -> nem ellenőriz
        now_t[0] = 110.0
        mgr.step()
        _time.sleep(0.05)
        self.assertEqual(len(checks), 1)

        # 3. WiFi route változik + net elment (no_dns) -> azonnal ellenőriz és gyógyít!
        net_state[0] = "no_dns"
        route[0] = ("wlan0", "0201A8C0")
        now_t[0] = 115.0
        mgr.step()
        _time.sleep(0.08)
        self.assertEqual(len(checks), 2)
        self.assertEqual(len(heals), 1)

        # 4. 46 mp múlva periodikusan újra ellenőriz
        now_t[0] = 162.0
        mgr.step()
        _time.sleep(0.05)
        self.assertEqual(len(checks), 3)
        self.assertEqual(len(heals), 1)


class TestCrossConnectionHandleMatchAndMultiMinimize(unittest.TestCase):
    def test_find_handle_id_avoids_stale_id_collision_across_connections(self):
        import toplevels

        class FakeCli:
            def __init__(self, handles):
                self.handles = handles

        # Egy friss Wayland-kapcsolaton az ID=10 már a Chromiumé, míg a Waydroid ID=11!
        cli = FakeCli({
            10: {"id": 10, "app_id": "chromium", "title": "Chromium", "minimized": True},
            11: {"id": 11, "app_id": "waydroid.com.android.chrome", "title": "Chrome", "minimized": False},
        })
        # Az AndroidHeader régi kapcsolatából származó target még id=10 és régi app_id!
        stale_target = {"id": 10, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube"}
        hid = toplevels._find_handle_id(cli, stale_target)
        self.assertEqual(hid, 11)

    def test_minimized_waydroid_marks_all_switcher_cards_minimized(self):
        wins = [{"id": 1, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube",
                 "active": False, "minimized": True}]
        pkgs = ["com.android.vending", "com.android.chrome", "com.google.android.youtube"]
        entries = app_switcher.build_window_entries(
            wins, {}, android_active_pkg="com.android.vending", android_open_pkgs=pkgs
        )
        self.assertEqual(len(entries), 3)
        self.assertTrue(all(e["minimized"] and not e["active"] for e in entries))

    def test_header_info_tracks_foreground_package_over_stale_toplevel_appid(self):
        # multi_windows=false: a toplevel app_id még az első appé, de runtime_state már a második!
        win = {"id": 1, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube"}
        info = android_header.header_info(win, active_pkg="com.android.settings", cfg={})
        self.assertEqual(info["package"], "com.android.settings")
        self.assertEqual(info["title"], "Android beállítások")

    def test_find_handle_id_never_swaps_two_android_apps_on_stale_id(self):
        import toplevels

        class FakeCli:
            def __init__(self, handles):
                self.handles = handles

        # Friss kapcsolaton az ID=10 a Play Áruházé, ID=11 a YouTube-é
        cli = FakeCli({
            10: {"id": 10, "app_id": "waydroid.com.android.vending", "title": "Google Play Áruház", "minimized": False, "active": False},
            11: {"id": 11, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube", "minimized": False, "active": True},
        })
        # Régi kapcsolatról jövő target: id=10 volt a YouTube! Nem keverheti össze a Play Áruházzal!
        yt_target = {"id": 10, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube"}
        self.assertEqual(toplevels._find_handle_id(cli, yt_target), 11)
        # Hiányzó harmadik csomagra több Android ablak mellett None-t ad, nem más appot
        missing = {"id": 10, "app_id": "waydroid.com.android.chrome", "title": "Chrome"}
        self.assertIsNone(toplevels._find_handle_id(cli, missing))

    def test_resolve_header_window_shows_for_non_fs_active_even_if_bg_is_fs(self):
        wins = [
            {"id": 1, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube",
             "minimized": False, "active": True, "fullscreen": False},
            {"id": 2, "app_id": "waydroid.com.android.vending", "title": "Google Play Áruház",
             "minimized": False, "active": False, "fullscreen": True},
        ]
        win, _ = android_header.resolve_header_window(True, wins)
        self.assertIsNotNone(win)
        self.assertEqual(win["app_id"], "waydroid.com.google.android.youtube")

    def test_close_app_avoids_wayland_close_and_filters_ghost_cards(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            old_st = os.environ.get("PTH_ANDROID_STATE")
            old_test = os.environ.get("PTH_TEST")
            os.environ["PTH_ANDROID_STATE"] = os.path.join(d, "android-window.json")
            os.environ.pop("PTH_TEST", None)
            try:
                android.record_open_package("com.google.android.youtube", home_dir=d)
                android.record_open_package("com.android.vending", home_dir=d)

                calls = []
                min_calls = []

                def fake_run(cmd, timeout=15):
                    calls.append(list(cmd))
                    return 0, "", ""

                import toplevels
                with (
                    mock.patch.object(android, "_fast_container_state", return_value="running"),
                    mock.patch.object(os.path, "isfile", return_value=True),
                    mock.patch.object(android, "_run", side_effect=fake_run),
                    mock.patch.object(android.pth_event_log, "log_event", return_value=None),
                    mock.patch.object(
                        android,
                        "waydroid_window_ids",
                        return_value=["waydroid.com.google.android.youtube", "waydroid.com.android.vending"],
                    ),
                    mock.patch.object(toplevels, "minimize_android_windows", side_effect=lambda: min_calls.append(True)),
                ):
                    ok = android.close_app("com.google.android.youtube", home_dir=d, keep_hidden=True)

                self.assertTrue(ok)
                self.assertEqual(android.get_open_packages(home_dir=d), ["com.android.vending"])
                # Soha nem küld wlrctl toplevel close-t (hwcomposer SIGSEGV ellen)
                self.assertFalse(any(len(c) >= 3 and c[:3] == ["wlrctl", "toplevel", "close"] for c in calls))
                self.assertEqual(len(min_calls), 1)

                # A Waylandben maradt szellem waydroid.youtube toplevel nem jelenhet meg az Appváltóban
                wins_with_ghost = [
                    {"id": 1, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube", "active": False, "minimized": True},
                    {"id": 2, "app_id": "waydroid.com.android.vending", "title": "Play", "active": False, "minimized": True},
                ]
                entries = app_switcher.build_window_entries(
                    wins_with_ghost, {}, android_active_pkg="com.android.vending", android_open_pkgs=["com.android.vending"],
                )
                self.assertEqual([e["android_pkg"] for e in entries], ["com.android.vending"])

                # Ha nincs több nyitott csomag (open_pkgs=[]), a szellem-ablak teljesen eltűnik
                entries_empty = app_switcher.build_window_entries(
                    wins_with_ghost, {}, android_active_pkg="", android_open_pkgs=[],
                )
                self.assertEqual(entries_empty, [])

                # find_existing_window sem adhatja vissza a bezárt szellem-ablakot
                self.assertIsNone(android.find_existing_window("com.google.android.youtube", wins=wins_with_ghost, home_dir=d))
                self.assertIsNotNone(android.find_existing_window("com.android.vending", wins=wins_with_ghost, home_dir=d))
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st
                if old_test is not None:
                    os.environ["PTH_TEST"] = old_test

    def test_launch_app_dead_object_skips_cli_fallback_and_recovers_session(self):
        from unittest import mock
        calls = []
        stop_calls = []

        class FakeLock:
            ok = True
            def __init__(self, **_kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *_a):
                return False

        helper_results = [
            (1, "Exception occurred while executing 'start':\nandroid.view.Surface$OutOfResourcesException: DEAD_OBJECT\n\tat android.os.Binder.execTransact(Binder.java:1244)\n", ""),
            (0, "Starting: Intent { pkg=com.google.android.youtube }\n", ""),
        ]

        def fake_run(cmd, _timeout=10):
            calls.append(list(cmd))
            if "android-window" in cmd:
                return helper_results.pop(0)
            return (0, "", "")

        old_test = os.environ.pop("PTH_TEST", None)
        with tempfile.TemporaryDirectory() as d:
            old_st = os.environ.get("PTH_ANDROID_STATE")
            os.environ["PTH_ANDROID_STATE"] = os.path.join(d, "android-window.json")
            try:
                with (
                    mock.patch.object(android, "activate_existing_window", return_value=False),
                    mock.patch.object(android, "_fast_container_state", return_value="running"),
                    mock.patch.object(android, "start_session_and_wait", return_value=(True, "Android kész")),
                    mock.patch.object(android, "_stop_session_locked", side_effect=lambda: stop_calls.append(True)),
                    mock.patch.object(android, "SessionLock", FakeLock),
                    mock.patch.object(android, "_focus_window", return_value=None),
                    mock.patch.object(android, "_run", side_effect=fake_run),
                    mock.patch.object(android.pth_event_log, "log_event", return_value=None),
                    mock.patch.object(android.os.path, "isfile", return_value=True),
                ):
                    ok, msg = android.launch_app("com.google.android.youtube")
                self.assertTrue(ok)
                self.assertEqual(msg, "Elindítva")
                self.assertEqual(len(stop_calls), 1)
                self.assertFalse(any(c[:3] == ["waydroid", "app", "launch"] for c in calls))
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st
                if old_test is not None:
                    os.environ["PTH_TEST"] = old_test

    def test_close_handle_android_returns_without_wayland_opcode_5(self):
        from unittest import mock

        import toplevels

        class FakeSock:
            def __init__(self):
                self.sent = []

            def sendall(self, data):
                self.sent.append(data)

        for aid, expected_args in (
            ("waydroid.com.google.android.youtube", ["close-app", "com.google.android.youtube"]),
            ("Waydroid", ["close-active"]),
        ):
            cli = toplevels.WaylandToplevelClient(socket_path="/tmp/dummy")
            cli.sock = FakeSock()
            cli.handles[42] = {"id": 42, "app_id": aid, "title": "Android"}
            with mock.patch.object(toplevels.subprocess, "run") as m_run:
                res = cli.close_handle(42)
            self.assertTrue(res)
            self.assertEqual(cli.sock.sent, [], f"Opcode 5 elküldve Android ablakra ({aid})!")
            m_run.assert_called_once()
            cmd = m_run.call_args[0][0]
            self.assertTrue(cmd[1].endswith("android.py"))
            self.assertEqual(cmd[2:], expected_args)

        # Nem-Android ablak továbbra is elküldi a Wayland close-t (opcode 5)
        cli_lin = toplevels.WaylandToplevelClient(socket_path="/tmp/dummy")
        cli_lin.sock = FakeSock()
        cli_lin.handles[99] = {"id": 99, "app_id": "chromium", "title": "Chromium"}
        with mock.patch.object(cli_lin, "_wait_sync") as m_sync, \
             mock.patch.object(toplevels.subprocess, "run") as m_run:
            res_lin = cli_lin.close_handle(99)
        self.assertTrue(res_lin)
        m_run.assert_not_called()
        self.assertEqual(len(cli_lin.sock.sent), 1)
        self.assertEqual(cli_lin.sock.sent[0][:8], toplevels._wl_msg(99, 5))
        m_sync.assert_called_once()


class TestProtocolAndStateLockS08(unittest.TestCase):
    def test_wl_seat_capabilities_ignored_and_pending_sync_cleaned(self):
        import struct
        import toplevels

        cli = toplevels.WaylandToplevelClient(socket_path="/tmp/dummy")
        cli._mgr_id = 3
        cli._seat_id = 4

        # wl_seat::capabilities(caps=7): oid=4, op=0, size=12
        cli._buf.extend(toplevels._wl_msg(4, 0, struct.pack("<I", 7)))
        cli._process_buf()
        self.assertEqual(cli._sync_done, set())
        self.assertEqual(cli._pending_syncs, set())

        # Valódi kiküldött sync ID elfogadva, majd _wait_sync után törölve
        sid = cli._alloc_sync()
        self.assertIn(sid, cli._pending_syncs)
        cli._buf.extend(toplevels._wl_msg(sid, 0, struct.pack("<I", 123)))
        cli._process_buf()
        self.assertNotIn(sid, cli._pending_syncs)
        self.assertIn(sid, cli._sync_done)
        cli._wait_sync(sid, timeout=0.1)
        self.assertNotIn(sid, cli._sync_done)
        self.assertNotIn(sid, cli._pending_syncs)

    def test_destroy_survives_blocking_io_error(self):
        import toplevels
        class FlakySock:
            def __init__(self):
                self.fail_once = True
                self.sent = []

            def send(self, data):
                if self.fail_once:
                    self.fail_once = False
                    raise BlockingIOError(11, "EAGAIN")
                self.sent.append(bytes(data))
                return len(data)

        cli = toplevels.WaylandToplevelClient(socket_path="/tmp/dummy")
        cli.sock = FlakySock()
        cli.handles[10] = {"id": 10, "app_id": "chromium", "title": "Chromium", "ready": True}
        cli._order.append(10)
        cli._buf.extend(toplevels._wl_msg(10, 6))  # closed
        cli._process_buf()
        self.assertEqual(cli.sock.sent, [])
        self.assertEqual(bytes(cli._send_buf), toplevels._wl_msg(10, 7))
        cli._flush_send_buf()
        self.assertEqual(cli.sock.sent, [toplevels._wl_msg(10, 7)])
        self.assertEqual(len(cli._send_buf), 0)

    def test_find_handle_id_case_insensitive(self):
        import toplevels
        cli = toplevels.WaylandToplevelClient(socket_path="/tmp/dummy")
        cli.handles[7] = {"id": 7, "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": True, "minimized": False}
        hid = toplevels._find_handle_id(cli, {"id": 99, "app_id": "org.gnome.nautilus", "title": "fájlok"})
        self.assertEqual(hid, 7)
        hid2 = toplevels._find_handle_id(cli, {"id": 7, "app_id": "ORG.GNOME.NAUTILUS", "title": ""})
        self.assertEqual(hid2, 7)

    def test_parallel_record_remove_multiprocess_no_lost_entries(self):
        if android.fcntl is None:
            self.skipTest("fcntl nem érhető el (nem POSIX)")
        import subprocess
        import sys

        src_dir = _helpers.SRC
        with tempfile.TemporaryDirectory() as d:
            state_p = os.path.join(d, "android-window.json")
            pkgs = [f"com.example.app{i}" for i in range(10)]
            old_st = os.environ.get("PTH_ANDROID_STATE")
            os.environ["PTH_ANDROID_STATE"] = state_p
            try:
                procs = []
                for p in pkgs:
                    code = (
                        f"import os, sys; sys.path.insert(0, {src_dir!r}); "
                        f"os.environ['PTH_ANDROID_STATE'] = {state_p!r}; "
                        f"import android; android.record_open_package({p!r}, home_dir={d!r})"
                    )
                    procs.append(subprocess.Popen([sys.executable, "-c", code]))
                for pr in procs:
                    self.assertEqual(pr.wait(timeout=10), 0)
                got = set(android.get_open_packages(home_dir=d))
                self.assertEqual(got, set(pkgs))

                # Párhuzamos remove az első 5-re: az utolsó 5 maradjon meg maradéktalanul
                rem_procs = []
                for p in pkgs[:5]:
                    code = (
                        f"import os, sys; sys.path.insert(0, {src_dir!r}); "
                        f"os.environ['PTH_ANDROID_STATE'] = {state_p!r}; "
                        f"import android; android.remove_open_package({p!r}, home_dir={d!r})"
                    )
                    rem_procs.append(subprocess.Popen([sys.executable, "-c", code]))
                for pr in rem_procs:
                    self.assertEqual(pr.wait(timeout=10), 0)
                got_after = set(android.get_open_packages(home_dir=d))
                self.assertEqual(got_after, set(pkgs[5:]))
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st


class TestSessionRecoverRetry(unittest.TestCase):
    def _run_launch(self, helper_results, cli_results=None):
        from unittest import mock

        cli_results = list(cli_results or [])
        helper_q = list(helper_results)
        stop_calls = []
        sleeps = []
        events = []

        class FakeLock:
            ok = True
            def __init__(self, **_kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *_a):
                return False

        def fake_run(cmd, _timeout=10):
            if "android-window" in cmd:
                return helper_q.pop(0) if helper_q else (1, "still failing", "")
            return cli_results.pop(0) if cli_results else (1, "cli fail", "")

        old_test = os.environ.pop("PTH_TEST", None)
        with tempfile.TemporaryDirectory() as d:
            old_st = os.environ.get("PTH_ANDROID_STATE")
            os.environ["PTH_ANDROID_STATE"] = os.path.join(d, "android-window.json")
            try:
                with (
                    mock.patch.object(android, "activate_existing_window", return_value=False),
                    mock.patch.object(android, "_fast_container_state", return_value="running"),
                    mock.patch.object(android, "start_session_and_wait", return_value=(True, "Android kész")),
                    mock.patch.object(android, "_stop_session_locked", side_effect=lambda: stop_calls.append(True)),
                    mock.patch.object(android, "SessionLock", FakeLock),
                    mock.patch.object(android, "_focus_window", return_value=None),
                    mock.patch.object(android, "_run", side_effect=fake_run),
                    mock.patch.object(android.time, "sleep", side_effect=lambda s: sleeps.append(s)),
                    mock.patch.object(android.pth_event_log, "log_event", side_effect=lambda *a, **kw: events.append((a, kw))),
                    mock.patch.object(android.os.path, "isfile", return_value=True),
                ):
                    ok, msg = android.launch_app("com.google.android.youtube")
                return ok, msg, stop_calls, sleeps, events
            finally:
                if old_st is None:
                    os.environ.pop("PTH_ANDROID_STATE", None)
                else:
                    os.environ["PTH_ANDROID_STATE"] = old_st
                if old_test is not None:
                    os.environ["PTH_TEST"] = old_test

    def test_transient_error_retries_without_session_stop(self):
        ok, _msg, stops, sleeps, _events = self._run_launch(
            helper_results=[
                (1, "Exception occurred while executing 'start': temporary error", ""),
                (0, "Starting: Intent", ""),
            ],
            cli_results=[(1, "cli temporary error", "")],
        )
        self.assertTrue(ok)
        self.assertEqual(stops, [])
        self.assertEqual(sleeps, [1.5])

    def test_two_failures_trigger_single_session_stop_and_log_400_sanitized(self):
        long_err = "Exception occurred while executing 'start': token=secret123 " + ("X" * 380)
        ok, _msg, stops, sleeps, events = self._run_launch(
            helper_results=[
                (1, long_err, ""),
                (1, long_err, ""),
                (0, "Starting: Intent", ""),
            ],
            cli_results=[(1, "cli error", "")],
        )
        self.assertTrue(ok)
        self.assertEqual(len(stops), 1)
        self.assertEqual(sleeps, [1.5])
        rec_evs = [kw for a, kw in events if len(a) >= 2 and a[1] == "session_recover"]
        self.assertEqual(len(rec_evs), 1)
        self.assertGreater(len(rec_evs[0]["msg"]), 80)
        self.assertLessEqual(len(rec_evs[0]["msg"]), 400)
        self.assertNotIn("secret123", rec_evs[0]["msg"])

    def test_dead_object_stops_session_immediately(self):
        ok, _msg, stops, sleeps, events = self._run_launch(
            helper_results=[
                (1, "Exception occurred while executing 'start': DEAD_OBJECT", ""),
                (0, "Starting: Intent", ""),
            ],
        )
        self.assertTrue(ok)
        self.assertEqual(len(stops), 1)
        self.assertEqual(sleeps, [])
        rec_evs = [kw for a, kw in events if len(a) >= 2 and a[1] == "session_recover"]
        self.assertEqual(len(rec_evs), 1)
        self.assertTrue(rec_evs[0]["broken"])


class TestAndroidNetHealBackoff(unittest.TestCase):
    def test_heal_network_preserves_exact_reason_and_non_error_states(self):
        from unittest import mock

        events = []
        old_test = os.environ.pop("PTH_TEST", None)
        try:
            with (
                mock.patch.object(android.os.path, "isfile", return_value=True),
                mock.patch.object(android.pth_event_log, "log_event", side_effect=lambda *a, **kw: events.append((a, kw))),
                mock.patch.object(android, "_log_net_heal", return_value=None),
            ):
                for st in ("stopped", "frozen", "booting"):
                    with mock.patch.object(android, "_run", return_value=(0, st + "\n", "")):
                        self.assertEqual(android.heal_network(), st)
                self.assertEqual(events, [])

                with mock.patch.object(android, "_run", return_value=(1, "no_dns\n", "")):
                    self.assertEqual(android.heal_network(), "no_dns")
                self.assertEqual(events[-1][1]["result"], "no_dns")

                with mock.patch.object(android, "_run", return_value=(1, "", "Command timed out after 45 seconds")):
                    self.assertEqual(android.heal_network(), "timeout")
                self.assertEqual(events[-1][1]["result"], "timeout")
        finally:
            if old_test is not None:
                os.environ["PTH_TEST"] = old_test

    def test_host_offline_skips_heal_and_logs_once_and_backoff_resets(self):
        import time as _time
        from unittest import mock

        import android_sleep

        now = [100.0]
        route = [()]
        heals = []
        events = []
        mgr = android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 0,
            container_state_fn=lambda: "RUNNING",
            active_window_fn=lambda: None,
            now_fn=lambda: now[0],
            net_check_fn=lambda: "no_ping",
            wake_heal_fn=lambda: (heals.append(now[0]), "no_ping")[1],
            host_route_fn=lambda: route[0],
            net_check_interval_s=10.0,
        )
        with (
            mock.patch.object(android_sleep.pth_event_log, "log_event", side_effect=lambda *a, **kw: events.append((a, kw))),
            mock.patch.object(android_sleep.pth_android, "_log_net_heal", return_value=None),
        ):
            # Host offline: egyszer naplóz, nem hív heal_fn-t
            mgr._maybe_check_network(now[0])
            now[0] += 60.0
            mgr._maybe_check_network(now[0])
            self.assertEqual(heals, [])
            off_evs = [a for a, _kw in events if len(a) >= 2 and a[1] == "android_net_host_offline"]
            self.assertEqual(len(off_evs), 1)

            # Host online: 1. hiba -> 5 perc (300 s) backoff
            route[0] = (("wlan0", "0101A8C0"),)
            mgr._maybe_check_network(now[0])
            deadline = _time.monotonic() + 2.0
            while len(heals) < 1 and _time.monotonic() < deadline:
                _time.sleep(0.01)
            self.assertEqual(len(heals), 1)
            self.assertEqual(mgr._heal_fail_count, 1)

            # 120 mp múlva még backoff alatt
            now[0] += 120.0
            mgr._maybe_check_network(now[0])
            _time.sleep(0.05)
            self.assertEqual(len(heals), 1)

            # 300+ mp múlva újra próbál -> 2. hiba -> 15 perc (900 s) backoff
            now[0] += 200.0
            mgr._maybe_check_network(now[0])
            deadline = _time.monotonic() + 2.0
            while len(heals) < 2 and _time.monotonic() < deadline:
                _time.sleep(0.01)
            self.assertEqual(len(heals), 2)
            self.assertEqual(mgr._heal_fail_count, 2)

            # Útvonalváltás azonnal törli a backoffot
            route[0] = (("wlan0", "0201A8C0"),)
            now[0] += 5.0
            mgr._maybe_check_network(now[0])
            deadline = _time.monotonic() + 2.0
            while len(heals) < 3 and _time.monotonic() < deadline:
                _time.sleep(0.01)
            self.assertEqual(len(heals), 3)


class TestNetdBrokenProtection(unittest.TestCase):
    """61. kör: netd_broken megerősítés, app/lejátszás védelem és egyszeri újraindítás."""

    def _wait_idle(self, mgr):
        deadline = _time.monotonic() + 2.0
        while _time.monotonic() < deadline:
            if mgr._heal_lock.acquire(blocking=False):
                mgr._heal_lock.release()
                return
            _time.sleep(0.005)

    def test_single_netd_error_and_empty_query_never_restart(self):
        # Egyszeri netd_broken, majd ok -> nem indít újra
        seq = iter(["netd_broken", "ok", "", "query_failed"])
        restarts = []
        now = [100.0]
        mgr = android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            active_window_fn=lambda: None,
            container_state_fn=lambda: "RUNNING",
            is_playing_fn=lambda: False,
            freeze_fn=lambda: True,
            unfreeze_fn=lambda: True,
            now_fn=lambda: now[0],
            activity_age_fn=lambda: None,
            net_check_fn=lambda: next(seq, "ok"),
            wake_heal_fn=lambda: "ok",
            restart_session_fn=lambda: restarts.append(1),
            sleep_fn=lambda _s: None,
            host_route_fn=lambda: (("wlan0", "0101A8C0"),),
            net_check_interval_s=10.0,
        )
        mgr._maybe_check_network(now[0])
        self._wait_idle(mgr)
        self.assertEqual(restarts, [])

        # Üres / query_failed válasz -> nem indít újra
        now[0] += 600.0
        mgr._maybe_check_network(now[0])
        self._wait_idle(mgr)
        self.assertEqual(restarts, [])

        # android._is_real_netd_broken: üres vagy unknown nem valódi netd_broken
        self.assertFalse(android._is_real_netd_broken(2, ""))
        self.assertFalse(android._is_real_netd_broken(2, "netd_broken:"))
        self.assertFalse(android._is_real_netd_broken(2, "netd_broken:unknown"))
        self.assertFalse(android._is_real_netd_broken(1, "netd_broken:stopped"))
        self.assertTrue(android._is_real_netd_broken(2, "netd_broken:stopped"))

    def test_repeated_netd_broken_without_app_restarts_once_per_session(self):
        restarts = []
        marked = []
        now = [100.0]
        mgr = android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            active_window_fn=lambda: None,
            container_state_fn=lambda: "RUNNING",
            is_playing_fn=lambda: False,
            freeze_fn=lambda: True,
            unfreeze_fn=lambda: True,
            now_fn=lambda: now[0],
            activity_age_fn=lambda: None,
            net_check_fn=lambda: "netd_broken",
            wake_heal_fn=lambda: "netd_broken",
            restart_session_fn=lambda: restarts.append(1),
            net_restart_attempted_fn=lambda: bool(marked),
            mark_net_restart_fn=lambda: marked.append(1),
            sleep_fn=lambda _s: None,
            host_route_fn=lambda: (("wlan0", "0101A8C0"),),
            net_check_interval_s=10.0,
        )
        mgr._maybe_check_network(now[0])
        self._wait_idle(mgr)
        self.assertEqual(len(restarts), 1)
        self.assertEqual(len(marked), 1)

        # Ugyanabban a munkamenetben újabb hiba -> NEM indít újra még egyszer
        now[0] += 50.0
        mgr._maybe_check_network(now[0])
        self._wait_idle(mgr)
        self.assertEqual(len(restarts), 1)

    def test_netd_broken_defers_while_app_in_front_or_playing(self):
        restarts = []
        marked = []
        active = ["waydroid.com.google.android.youtube"]
        playing = [True]
        now = [100.0]
        mgr = android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            active_window_fn=lambda: active[0],
            container_state_fn=lambda: "RUNNING",
            is_playing_fn=lambda: playing[0],
            freeze_fn=lambda: True,
            unfreeze_fn=lambda: True,
            now_fn=lambda: now[0],
            activity_age_fn=lambda: None,
            net_check_fn=lambda: "netd_broken",
            wake_heal_fn=lambda: "netd_broken",
            restart_session_fn=lambda: restarts.append(1),
            net_restart_attempted_fn=lambda: bool(marked),
            mark_net_restart_fn=lambda: marked.append(1),
            sleep_fn=lambda _s: None,
            host_route_fn=lambda: (("wlan0", "0101A8C0"),),
            net_check_interval_s=300.0,
        )
        # 1. Android app elöl -> nem indít újra, elhalasztja
        mgr.step()
        self._wait_idle(mgr)
        self.assertEqual(restarts, [])
        self.assertTrue(mgr._pending_netd_restart)

        # 2. Appot letették, de zene még szól -> még mindig nem indít újra
        active[0] = None
        now[0] += 15.0
        mgr.step()
        self._wait_idle(mgr)
        self.assertEqual(restarts, [])
        self.assertTrue(mgr._pending_netd_restart)

        # 3. Lejátszás is megállt -> most végrehajtja egyszer
        playing[0] = False
        now[0] += 15.0
        mgr.step()
        self._wait_idle(mgr)
        self.assertEqual(len(restarts), 1)
        self.assertFalse(mgr._pending_netd_restart)

    def test_manual_restart_clears_flag_and_allows_retry_while_self_restart_does_not(self):
        import tempfile
        restarts = []
        now = [100.0]
        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td}),
                mock.patch.object(android, "detailed_status", return_value="running"),
                mock.patch.object(android, "_run", return_value=(0, "", "")),
            ):
                mgr = android_sleep.AndroidSleepManager(
                    get_sleep_minutes=lambda: 10,
                    active_window_fn=lambda: None,
                    container_state_fn=lambda: "RUNNING",
                    playback_state_fn=lambda: "idle",
                    freeze_fn=lambda: True,
                    unfreeze_fn=lambda: True,
                    now_fn=lambda: now[0],
                    activity_age_fn=lambda: None,
                    net_check_fn=lambda: "netd_broken",
                    wake_heal_fn=lambda: "netd_broken",
                    restart_session_fn=lambda: (
                        restarts.append(now[0]),
                        android._stop_session_locked(clear_net_flag=False),
                    ),
                    sleep_fn=lambda _s: None,
                    host_route_fn=lambda: (("wlan0", "0101A8C0"),),
                    net_check_interval_s=10.0,
                )
                # 1. hiba: újraindít és beállítja a közös jelzőfájlt
                mgr._maybe_check_network(now[0])
                self._wait_idle(mgr)
                self.assertEqual(len(restarts), 1)
                self.assertTrue(android.net_restart_attempted())

                # 2. hiba ugyanabban a saját újraindítás utáni munkamenetben: nem indul újra
                now[0] += 50.0
                mgr._maybe_check_network(now[0])
                self._wait_idle(mgr)
                self.assertEqual(len(restarts), 1)

                # Kézi leállítás törli a jelzőt -> a következő új munkamenet új esélyt kap
                android._stop_session_locked(clear_net_flag=True)
                self.assertFalse(android.net_restart_attempted())

                # 3. hiba az új kézi munkamenetben: ismét újraindít
                now[0] += 50.0
                mgr._maybe_check_network(now[0])
                self._wait_idle(mgr)
                self.assertEqual(len(restarts), 2)
                self.assertTrue(android.net_restart_attempted())

    def test_playback_state_unknown_and_playing_defer_idle_restarts(self):
        restarts = []
        marked = []
        freezes = []
        pb_state = ["playing"]
        now = [100.0]
        mgr = android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            active_window_fn=lambda: None,
            container_state_fn=lambda: "RUNNING",
            playback_state_fn=lambda: pb_state[0],
            freeze_fn=lambda: (freezes.append(1), True)[1],
            unfreeze_fn=lambda: True,
            now_fn=lambda: now[0],
            activity_age_fn=lambda: None,
            net_check_fn=lambda: "netd_broken",
            wake_heal_fn=lambda: "netd_broken",
            restart_session_fn=lambda: restarts.append(pb_state[0]),
            net_restart_attempted_fn=lambda: bool(marked),
            mark_net_restart_fn=lambda: marked.append(1),
            sleep_fn=lambda _s: None,
            host_route_fn=lambda: (("wlan0", "0101A8C0"),),
            net_check_interval_s=300.0,
        )
        # 1. playing -> elhalasztja
        mgr.step()
        self._wait_idle(mgr)
        self.assertEqual(restarts, [])
        self.assertTrue(mgr._pending_netd_restart)

        # 2. unknown -> nem számít csendnek, továbbra is vár
        pb_state[0] = "unknown"
        now[0] += 15.0
        mgr.step()
        self._wait_idle(mgr)
        self.assertEqual(restarts, [])
        self.assertTrue(mgr._pending_netd_restart)

        # 66a/7: az altatás is halaszt unknown esetén, csak egymás utáni sikertelen kérdések után fagyaszt
        now[0] += 10 * 60 + 1
        self.assertEqual(mgr.step(), "playing_unknown")
        self.assertEqual(freezes, [])
        now[0] += android_sleep.PLAYING_GRACE_S + 1
        self.assertEqual(mgr.step(), "playing_unknown")
        self.assertEqual(freezes, [])
        now[0] += android_sleep.PLAYING_GRACE_S + 1
        self.assertEqual(mgr.step(), "frozen_now")
        self.assertEqual(len(freezes), 1)
        self.assertEqual(restarts, [])

        # 3. újra RUNNING és biztos idle -> most végrehajtja egyszer
        pb_state[0] = "idle"
        mgr._assumed_frozen = False
        now[0] += 15.0
        mgr.step()
        self._wait_idle(mgr)
        self.assertEqual(restarts, ["idle"])
        self.assertFalse(mgr._pending_netd_restart)

    def test_stop_session_flag_preserved_on_self_restart_and_exit_info_parse(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td}):
                android.mark_net_restart_attempted()
                self.assertTrue(android.net_restart_attempted())
                with (
                    mock.patch.object(android, "detailed_status", return_value="running"),
                    mock.patch.object(android, "_run", return_value=(0, "", "")),
                ):
                    # Saját újraindítás nem törli a jelzőt
                    android._stop_session_locked(clear_net_flag=False)
                    self.assertTrue(android.net_restart_attempted())
                    # Kézi leállítás törli
                    android._stop_session_locked(clear_net_flag=True)
                    self.assertFalse(android.net_restart_attempted())

        raw = (
            "=== exit-info ===\n"
            "  timestamp=2026-12-28 08:03:18.400 pid=4581 reason=10 (USER REQUESTED) subreason=0 status=0\n"
            "  description=stop com.example.app due to update\n"
            "=== am events ===\n"
            "12-28 08:03:18.410 I am_proc_died: [0,4581,com.example.app,0,11]\n"
            "=== package ===\n"
            "  versionName=1.2.3\n"
            "  lastUpdateTime=2026-12-28 08:03:18\n"
        )
        info = android.parse_exit_info(raw)
        self.assertEqual(info["reason"], "10")
        self.assertIn("update", info["description"])
        self.assertIn("am_proc_died", info["am_last"])
        self.assertEqual(info["versionName"], "1.2.3")


if __name__ == "__main__":
    unittest.main()
