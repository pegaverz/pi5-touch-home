#!/usr/bin/env python3
"""63c/1 – Android-app azonnali eltűnése minden bezárási úton, egységes futóállapotból."""
import _helpers  # noqa: F401

import os
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import android
import app_switcher
import bar_dock
import bar_layout
import navigation
import running_apps

YT_PKG = "com.google.android.youtube"
CHROME_PKG = "com.android.chrome"

TILES = [
    {"id": "yt", "type": "android", "package": YT_PKG, "name": "YouTube", "enabled": True},
    {"id": "br", "type": "browser", "name": "Böngésző", "enabled": True},
]


def _win(app_id, title="", wid=1, minimized=False, active=False):
    return {"id": wid, "app_id": app_id, "title": title, "minimized": minimized, "active": active}


class TestUnifiedAndroidRunningState(unittest.TestCase):
    """A sáv, az Összes app, a Kezdőlap és az Appváltó ugyanabból az egy állapotból dolgozik."""

    def test_dead_waydroid_surface_is_not_running_anywhere(self):
        wins = [
            _win(f"waydroid.{YT_PKG}", "YouTube", wid=1, minimized=True),
            _win(f"waydroid.{CHROME_PKG}", "Chrome", wid=2, minimized=True),
        ]
        # Chrome bezárult, csak YouTube van open_packages-ben, de a halott Wayland-felület még él
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"PTH_ANDROID_STATE": os.path.join(d, "aw.json")}):
            android.set_runtime_state(YT_PKG, "landscape", open_packages=[YT_PKG])
            active_pkg, open_pkgs = android.read_running_state()
            self.assertEqual(active_pkg, YT_PKG)
            self.assertEqual(open_pkgs, [YT_PKG])

            # 1. Egységes szűrés (Összes app és Kezdőlap ugyanebből dolgozik)
            raw_tops = [(w["app_id"], w["title"]) for w in wins]
            eff = running_apps.filter_android_toplevels(raw_tops, open_pkgs)
            chrome_tile = {"id": "ch", "type": "android", "package": CHROME_PKG, "name": "Chrome"}
            yt_tile = TILES[0]
            self.assertFalse(running_apps.is_tile_running(chrome_tile, {}, eff, android_active_pkg=active_pkg))
            self.assertTrue(running_apps.is_tile_running(yt_tile, {}, eff, android_active_pkg=active_pkg))

            # 2. Alsó sáv: kitűzött (states) és kitűzetlen (unpinned_running)
            st_both_pinned = bar_dock.states([yt_tile, chrome_tile], {}, wins, [], active_pkg, open_pkgs=open_pkgs)
            self.assertEqual(st_both_pinned, [1, 0])
            extra = bar_dock.unpinned_running(TILES, {}, wins, [], android_pkg=active_pkg, open_pkgs=open_pkgs)
            self.assertEqual(extra, [])

            # 3. Appváltó
            _ram, entries = app_switcher.collect_switcher_snapshot(
                {"tiles": TILES}, list_windows_fn=lambda: wins,
            )
            self.assertEqual([e["android_pkg"] for e in entries], [YT_PKG])

    def test_single_android_app_closed_leaves_zero_running_even_while_surface_exists(self):
        wins = [_win(f"waydroid.{CHROME_PKG}", "Chrome", wid=2, minimized=False, active=True)]
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"PTH_ANDROID_STATE": os.path.join(d, "aw.json")}):
            # Üres állapotfájl = minden Android app bezárva
            active_pkg, open_pkgs = android.read_running_state()
            self.assertEqual((active_pkg, open_pkgs), ("", []))
            chrome_tile = {"id": "ch", "type": "android", "package": CHROME_PKG, "name": "Chrome"}
            eff = running_apps.filter_android_toplevels([(w["app_id"], w["title"]) for w in wins], open_pkgs)
            self.assertFalse(running_apps.is_tile_running(chrome_tile, {}, eff, android_active_pkg=active_pkg))
            self.assertEqual(bar_dock.states([chrome_tile], {}, wins, wins, active_pkg, open_pkgs=open_pkgs), [0])
            self.assertEqual(bar_dock.unpinned_running(TILES, {}, wins, wins, android_pkg=active_pkg, open_pkgs=open_pkgs), [])
            _ram, entries = app_switcher.collect_switcher_snapshot({"tiles": TILES}, list_windows_fn=lambda: wins)
            self.assertEqual(entries, [])


class TestImmediateCloseAllPaths(unittest.TestCase):
    """Minden bezárási úton azonnal eltűnik a futók közül, még a háttérmunka előtt."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_path = os.path.join(self.tmp.name, "android-window.json")
        self.p_env = mock.patch.dict(os.environ, {"PTH_ANDROID_STATE": self.state_path, "PTH_TEST": "1"})
        self.p_env.start()
        self.addCleanup(self.p_env.stop)
        self.notifications = []
        self._listener = lambda: self.notifications.append(android.read_running_state())
        android.add_open_packages_listener(self._listener)
        self.addCleanup(lambda: android.remove_open_packages_listener(self._listener))

    def test_header_close_active_removes_immediately_and_notifies(self):
        android.set_runtime_state(CHROME_PKG, "landscape", open_packages=[CHROME_PKG, YT_PKG])
        self.notifications.clear()
        wins = [
            _win(f"waydroid.{CHROME_PKG}", "Chrome", wid=1, active=True),
            _win(f"waydroid.{YT_PKG}", "YouTube", wid=2, minimized=True),
        ]
        app = types.SimpleNamespace(
            _toplevel_monitor_wins=wins,
            android_header=types.SimpleNamespace(
                front_target=lambda ws: (ws[0], CHROME_PKG),
                mark_closed=mock.Mock(),
                hide_immediate=mock.Mock(),
                refresh=mock.Mock(),
            ),
            android_splash=None,
            app_exit=None,
            quick_settings=None,
            home_panel=None,
            dock=None,
            apps_panel=None,
            win=None,
            _show_raw=mock.Mock(),
            _set_osk_visible_helper=mock.Mock(),
            _osk_visible=False,
            _osk_dbus_visible=False,
            _osk_closed_at=-10.0,
        )
        nav = navigation.NavigationController(app)
        nav.close_active(source="android_header")
        # Azonnal, szinkronban kikerült a futók közül, és csak Chrome tűnt el
        self.assertEqual(android.get_open_packages(), [YT_PKG])
        self.assertTrue(self.notifications, "változásjelzés nem érkezett")
        self.assertEqual(self.notifications[-1][1], [YT_PKG])

    def test_bar_long_press_close_background_and_frozen_is_immediate(self):
        android.set_runtime_state(YT_PKG, "landscape", open_packages=[YT_PKG, CHROME_PKG])
        self.notifications.clear()
        wins = [
            _win(f"waydroid.{YT_PKG}", "YouTube", wid=1, minimized=True),
            _win(f"waydroid.{CHROME_PKG}", "Chrome", wid=2, minimized=True),
        ]
        told = []
        bar = types.SimpleNamespace(
            linked=True,
            tell=lambda **kw: told.append(kw),
            layout=lambda: bar_layout.compute(1280, 56, 1.0, "right", False, apps=1, extra=1),
        )
        nav = types.SimpleNamespace(
            _current_windows=lambda: list(wins),
            _active_pair_for_fg=lambda *_a, **_k: (None, None),
            close_active=mock.Mock(),
        )
        app = types.SimpleNamespace(
            bar=bar,
            nav=nav,
            android_header=types.SimpleNamespace(mark_closed=mock.Mock()),
            settings_dict=lambda: {"display": {"bar_apps": True}},
            _toplevel_monitor_wins=list(wins),
            _current_monitor_size=lambda: (1280, 720),
            current_bar_layout=lambda: "right",
            nav_mode=types.SimpleNamespace(on=False),
        )
        m = types.SimpleNamespace(SETTINGS={"tiles": list(TILES)}, px=lambda n: n)
        with mock.patch.object(bar_dock.pth_link, "mode", return_value="own"):
            dock = bar_dock.Dock(app, m)
        et = bar_dock.Tile(dock, f"run:android:{CHROME_PKG}", extra=True)
        et.index = 1
        et.item = {"key": et.key, "kind": "android", "app_id": f"waydroid.{CHROME_PKG}",
                   "package": CHROME_PKG, "wins": [wins[1]], "front": False}
        dock.extra = {et.key: et}
        gate = threading.Event()

        def slow_run(cmd, timeout=10):
            gate.wait(2.0)
            return 0, "", ""

        with mock.patch.dict(os.environ, {"PTH_TEST": ""}), \
                mock.patch.object(android.os.path, "isfile", return_value=True), \
                mock.patch.object(android, "_fast_container_state", return_value="frozen"), \
                mock.patch.object(android, "unfreeze", side_effect=lambda: (gate.wait(2.0), True)[1]), \
                mock.patch.object(android, "_minimize_android"), \
                mock.patch.object(android, "_spawn_wake_maintenance"), \
                mock.patch.object(android, "_run", side_effect=slow_run):
            dock._close_extra(et)
            # Még az alvó Android ébresztése ELŐTT azonnal eltűnt a futók közül!
            self.assertEqual(android.get_open_packages(), [YT_PKG])
            self.assertTrue(self.notifications)
            gate.set()

    def test_late_stale_window_event_does_not_bring_closed_icon_back(self):
        android.set_runtime_state(CHROME_PKG, "landscape", open_packages=[CHROME_PKG, YT_PKG])
        ticket = android.begin_close_app(CHROME_PKG)
        self.assertIsNotNone(ticket)
        # Késő, régi Wayland esemény érkezik a bezárt Chrome ablakáról (akár active=True-val is!)
        late_wins = [
            _win(f"waydroid.{CHROME_PKG}", "Chrome", wid=1, active=True, minimized=False),
            _win(f"waydroid.{YT_PKG}", "YouTube", wid=2, minimized=True),
        ]
        active_pkg, open_pkgs = android.read_running_state()
        extra = bar_dock.unpinned_running(TILES, {}, late_wins, [late_wins[0]], android_pkg=active_pkg, open_pkgs=open_pkgs)
        self.assertEqual(extra, [])
        chrome_tile = {"id": "ch", "type": "android", "package": CHROME_PKG, "name": "Chrome"}
        eff = running_apps.filter_android_toplevels([(w["app_id"], w["title"]) for w in late_wins], open_pkgs)
        self.assertFalse(running_apps.is_tile_running(chrome_tile, {}, eff, android_active_pkg=active_pkg))
        self.assertTrue(running_apps.is_tile_running(TILES[0], {}, eff, android_active_pkg=active_pkg))

    def test_failed_close_restores_package_and_notifies_bar_and_all_apps(self):
        android.set_runtime_state(CHROME_PKG, "landscape", open_packages=[CHROME_PKG, YT_PKG])
        self.notifications.clear()
        with mock.patch.dict(os.environ, {"PTH_TEST": ""}), \
                mock.patch.object(android.os.path, "isfile", return_value=True), \
                mock.patch.object(android, "_fast_container_state", return_value="running"), \
                mock.patch.object(android, "_minimize_android"), \
                mock.patch.object(android, "_run", return_value=(1, "", "lxc error")):
            ok = android.close_app(CHROME_PKG, keep_hidden=True, wait=True)
        self.assertFalse(ok)
        # Visszakerült a futók közé, és a figyelők értesültek a visszatérésről
        self.assertIn(CHROME_PKG, android.get_open_packages())
        self.assertIn(YT_PKG, android.get_open_packages())
        self.assertGreaterEqual(len(self.notifications), 2)
        self.assertEqual(self.notifications[0][1], [YT_PKG])
        self.assertIn(CHROME_PKG, self.notifications[-1][1])

    def test_reopen_during_close_keeps_app_open_and_blocks_old_close(self):
        android.set_runtime_state(CHROME_PKG, "landscape", open_packages=[CHROME_PKG])
        started_close = threading.Event()
        release_close = threading.Event()
        close_calls = []
        min_calls = []

        def fake_run(cmd, timeout=10):
            close_calls.append(list(cmd))
            if "close-only" in cmd:
                started_close.set()
                release_close.wait(2.0)
            return 0, "", ""

        with mock.patch.dict(os.environ, {"PTH_TEST": ""}), \
                mock.patch.object(android.os.path, "isfile", return_value=True), \
                mock.patch.object(android, "_fast_container_state", return_value="running"), \
                mock.patch.object(android, "_minimize_android", side_effect=lambda *a: min_calls.append(a)), \
                mock.patch.object(android, "waydroid_window_ids", return_value=[f"waydroid.{CHROME_PKG}"]), \
                mock.patch.object(android, "_run", side_effect=fake_run):
            ticket = android.begin_close_app(CHROME_PKG)
            self.assertEqual(android.get_open_packages(), [])
            t_close = threading.Thread(
                target=android.finish_close_app,
                args=(ticket,),
                kwargs={"keep_hidden": True, "wait": True},
                daemon=True,
            )
            t_close.start()
            self.assertTrue(started_close.wait(2.0))
            min_before_reopen = len(min_calls)

            # Bezárás közben újranyitás: azonnal jelzi a nyitást, és megvárja a régi close-only végét
            android.mark_opening(CHROME_PKG)
            self.assertTrue(android.is_close_superseded(ticket))

            reopened_done = threading.Event()

            def reopen_bg():
                android.note_opening(CHROME_PKG)
                android.record_open_package(CHROME_PKG)
                reopened_done.set()

            t_open = threading.Thread(target=reopen_bg, daemon=True)
            t_open.start()
            time.sleep(0.05)
            # Amíg a régi close-only tart, a nyitás megvárja a zárat (nem nyit rá a close-only-ra)
            self.assertFalse(reopened_done.is_set())
            release_close.set()
            t_close.join(timeout=2.0)
            t_open.join(timeout=2.0)
            self.assertTrue(reopened_done.is_set())
            # A régi bezárás befejeződése NEM minimalizálta az új ablakot és NEM vette le az ikont!
            self.assertEqual(len(min_calls), min_before_reopen)
            self.assertEqual(android.get_open_packages(), [CHROME_PKG])

    def test_reopen_before_close_runs_skips_close_only_completely(self):
        android.set_runtime_state(CHROME_PKG, "landscape", open_packages=[CHROME_PKG])
        run_mock = mock.Mock(return_value=(0, "", ""))
        min_mock = mock.Mock()
        with mock.patch.dict(os.environ, {"PTH_TEST": ""}), \
                mock.patch.object(android.os.path, "isfile", return_value=True), \
                mock.patch.object(android, "_fast_container_state", return_value="running"), \
                mock.patch.object(android, "_minimize_android", min_mock), \
                mock.patch.object(android, "_run", run_mock):
            ticket = android.begin_close_app(CHROME_PKG)
            android.mark_opening(CHROME_PKG)
            android.record_open_package(CHROME_PKG)
            ok = android.finish_close_app(ticket, keep_hidden=True, wait=True)
        self.assertTrue(ok)
        run_mock.assert_not_called()
        min_mock.assert_not_called()
        self.assertEqual(android.get_open_packages(), [CHROME_PKG])

    def test_app_switcher_close_entry_and_close_all_are_immediate(self):
        android.set_runtime_state(CHROME_PKG, "landscape", open_packages=[CHROME_PKG, YT_PKG])
        self.notifications.clear()

        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.visible = True
        sw._load_gen = 1
        sw._shown_windows = []
        sw._shown_android_pkgs = {CHROME_PKG, YT_PKG}
        sw._preview_slots = {}
        sw.backdrop = types.SimpleNamespace(has_css_class=lambda _c: True)
        sw.plate = types.SimpleNamespace(get_first_child=lambda: None)
        sw.app = types.SimpleNamespace(
            settings_dict=lambda: {"tiles": list(TILES)},
            android_header=types.SimpleNamespace(mark_closed=mock.Mock()),
            android_splash=None,
            nav=types.SimpleNamespace(commit_home_underneath=mock.Mock(), cancel_loading_app=mock.Mock()),
        )
        sw._finish_closing = mock.Mock()

        entry = {
            "id": 2, "app_id": f"waydroid.{CHROME_PKG}", "android_pkg": CHROME_PKG,
            "title": "Chrome", "active": False, "minimized": True,
        }
        gate = threading.Event()
        with mock.patch.object(app_switcher.threading, "Thread") as th_cls:
            sw._on_close_entry(entry)
            # Még a háttérszál indulása/futása ELŐTT azonnal kikerült Chrome, YouTube maradt!
            self.assertEqual(android.get_open_packages(), [YT_PKG])
            self.assertEqual(self.notifications[-1][1], [YT_PKG])
            th_cls.assert_called_once()

            # Mind bezárása: az összes maradék Android-app is azonnal eltűnik a háttérszál előtt
            th_cls.reset_mock()
            sw._close_all()
            self.assertEqual(android.get_open_packages(), [])
            self.assertEqual(self.notifications[-1][1], [])
            th_cls.assert_called_once()
        gate.set()

    def test_close_all_two_android_apps_does_not_repopulate_ghost_card(self):
        android.set_runtime_state(CHROME_PKG, "landscape", open_packages=[CHROME_PKG, YT_PKG])
        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.visible = True
        sw._load_gen = 3
        sw._shown_windows = []
        sw._shown_android_pkgs = {CHROME_PKG, YT_PKG}
        sw._preview_slots = {}
        sw.plate = types.SimpleNamespace(get_first_child=lambda: None)
        sw._populate = mock.Mock(side_effect=lambda: setattr(sw, "_load_gen", sw._load_gen + 1))
        sw.app = types.SimpleNamespace(
            settings_dict=lambda: {"tiles": list(TILES)},
            android_header=types.SimpleNamespace(mark_closed=mock.Mock()),
            android_splash=None,
            nav=types.SimpleNamespace(commit_home_underneath=mock.Mock(), cancel_loading_app=mock.Mock()),
        )
        sw._finish_closing = mock.Mock()

        # A valódi launcherhez hasonlóan az open_packages minden változásakor szól az Appváltónak
        def _cb():
            sw.on_android_state_changed(android.get_open_packages())

        android.add_open_packages_listener(_cb)
        self.addCleanup(lambda: android.remove_open_packages_listener(_cb))
        with mock.patch.object(app_switcher.threading, "Thread") as th_cls:
            sw._close_all()
        sw._populate.assert_not_called()
        self.assertEqual(sw._load_gen, 4)
        self.assertEqual(sw._shown_android_pkgs, set())
        self.assertEqual(android.get_open_packages(), [])
        th_cls.assert_called_once()


if __name__ == "__main__":
    unittest.main()
