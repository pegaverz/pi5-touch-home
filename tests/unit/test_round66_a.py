"""66a kör: az A rész (1–10. pont) regressziós tesztjei."""
import ast
import hashlib
import os
import tempfile
import threading
import types
import unittest
from unittest import mock

import _fake_gtk
import _helpers

import android
import android_sleep
import app_switcher
import apps_page
import bar_dock
import bar_status
import navigation
import net_model


class _FakeGLibError(Exception):
    pass


class Test01BarStatusDeviceError(unittest.TestCase):
    def test_failed_device_type_query_still_completes_scan(self):
        fake_glib = types.SimpleNamespace(
            Error=_FakeGLibError,
            Variant=lambda sig, val: (sig, val),
            source_remove=lambda *_a: None,
            timeout_add=lambda *_a: 1,
        )
        fake_gio = types.SimpleNamespace(DBusCallFlags=types.SimpleNamespace(NO_AUTO_START=0))

        class FakeBus:
            def __init__(self):
                self._res = {}

            def call(self, _dest, path, _iface, method, _args, _rt, _fl, _to, _can, cb):
                if method == "GetDevices":
                    cb(self, (["/org/nm/veth0", "/org/nm/wlan0"],))
                elif method == "Get" and path == "/org/nm/veth0":
                    cb(self, _FakeGLibError("device gone"))
                elif method == "Get" and path == "/org/nm/wlan0":
                    cb(self, (bar_status.WIFI_TYPE,))

            def call_finish(self, res):
                if isinstance(res, Exception):
                    raise res
                return types.SimpleNamespace(unpack=lambda: res)

        st = bar_status.Status(lambda: None)
        st.bus = FakeBus()
        chosen = []
        st._use_device = chosen.append
        with mock.patch.object(bar_status, "GLib", fake_glib), mock.patch.object(bar_status, "Gio", fake_gio):
            st._find_device()
        self.assertEqual(chosen, ["/org/nm/wlan0"])


class Test02SuppressedAndroidLaunch(unittest.TestCase):
    def _make_ctl(self):
        app = mock.MagicMock()
        app.android_splash = mock.MagicMock()
        app.android_splash.is_loading.return_value = False
        app.android_splash.loading_entry.return_value = None
        app.app_exit = None
        app._toplevel_monitor_wins = []
        ctl = navigation.NavigationController(app)
        ctl.persist_state = lambda: None
        return ctl

    def test_bare_waydroid_matches_only_when_runtime_pkg_matches(self):
        ctl = self._make_ctl()
        ctl.suppress_launch(
            app_key="android:com.pelda.a",
            app_id="waydroid.com.pelda.a",
            package="com.pelda.a",
            mode="minimize",
        )
        bare = {"app_id": "waydroid", "title": "Waydroid"}
        with mock.patch.object(navigation.pth_android, "get_runtime_state", return_value={"package": "com.pelda.b"}):
            self.assertIsNone(ctl.match_suppressed_window(bare))
        with mock.patch.object(navigation.pth_android, "get_runtime_state", return_value={}):
            self.assertIsNone(ctl.match_suppressed_window(bare))
        with mock.patch.object(navigation.pth_android, "get_runtime_state", return_value={"package": "com.pelda.a"}):
            self.assertEqual(ctl.match_suppressed_window(bare), "minimize")

    def test_new_android_launch_clears_other_android_suppression_but_keeps_linux(self):
        ctl = self._make_ctl()
        ctl.suppress_launch(app_key="win:org.pelda.editor", app_id="org.pelda.editor", mode="minimize")
        ctl.suppress_launch(
            app_key="android:com.pelda.a",
            app_id="waydroid.com.pelda.a",
            package="com.pelda.a",
            mode="close",
        )
        with mock.patch.object(ctl, "_park_active_pair_for_launch", return_value=None), \
                mock.patch.object(ctl, "_capture_fg_thumb"):
            ctl.note_app_launch("android:com.pelda.b", app_id="waydroid.com.pelda.b", package="com.pelda.b")
        self.assertIsNone(ctl.match_suppressed_window({"app_id": "waydroid.com.pelda.a", "title": "A"}))
        self.assertEqual(
            ctl.match_suppressed_window({"app_id": "org.pelda.editor", "title": "Editor"}),
            "minimize",
        )

        # Ugyanez Appváltóból
        ctl.suppress_launch(
            app_key="android:com.pelda.a",
            app_id="waydroid.com.pelda.a",
            package="com.pelda.a",
            mode="close",
        )
        ctl.activate_from_switcher({"android_pkg": "com.pelda.b", "app_id": "waydroid.com.pelda.b"})
        self.assertIsNone(ctl.match_suppressed_window({"app_id": "waydroid.com.pelda.a", "title": "A"}))
        self.assertEqual(
            ctl.match_suppressed_window({"app_id": "org.pelda.editor", "title": "Editor"}),
            "minimize",
        )

    def test_late_superseded_android_launch_does_not_focus_or_jump_ahead(self):
        sup_a = {"v": False}
        order = []
        entered_a = threading.Event()
        release_a = threading.Event()

        def fake_run(cmd, timeout=15):
            if "launch-keep" in cmd:
                pkg = cmd[cmd.index("launch-keep") + 1]
                order.append(("run", pkg))
                if pkg == "com.pelda.a":
                    entered_a.set()
                    release_a.wait(2.0)
                    sup_a["v"] = True
            return 0, "", ""

        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != "PTH_TEST"} | {"PTH_USER_HOME": home}, clear=True), \
                mock.patch.object(android, "_run", side_effect=fake_run), \
                mock.patch.object(android, "ROOT_HELPER", __file__), \
                mock.patch.object(android, "activate_existing_window", return_value=False), \
                mock.patch.object(android, "_fast_container_state", return_value="running"), \
                mock.patch.object(android, "start_session_and_wait", return_value=(True, "")), \
                mock.patch.object(android, "app_window_geometry", return_value=("landscape", 1280, 720)), \
                mock.patch.object(android, "_focus_window", side_effect=lambda p, **_k: order.append(("focus", p)) or True), \
                mock.patch.object(android, "ensure_fixed_window_size"):
            # Párhuzamos indítás: A bent van a _run-ban, közben B indul, majd A végez (superseded=True)
            res = {}

            def run_a():
                res["a"] = android.launch_app("com.pelda.a", superseded=lambda: sup_a["v"])

            def run_b():
                entered_a.wait(2.0)
                res["b"] = android.launch_app("com.pelda.b", superseded=lambda: False)

            ta = threading.Thread(target=run_a)
            tb = threading.Thread(target=run_b)
            ta.start()
            tb.start()
            entered_a.wait(2.0)
            release_a.set()
            ta.join(3.0)
            tb.join(3.0)

            self.assertEqual(res["a"], (False, ""))
            self.assertEqual(res["b"], (True, "Elindítva"))
            self.assertNotIn(("focus", "com.pelda.a"), order)
            self.assertEqual(order[-1], ("focus", "com.pelda.b"))
            self.assertEqual(android.get_open_packages(home_dir=home)[0], "com.pelda.b")


class Test03BarDockEmpty(unittest.TestCase):
    def test_empty_tiles_sends_empty_row_without_retrying(self):
        told = []
        bar = types.SimpleNamespace(linked=True, tell=lambda **kw: told.append(kw))
        app = types.SimpleNamespace(bar=bar, win=mock.MagicMock(), root_overlay=mock.MagicMock(),
                                    settings_dict=lambda: {"display": {"bar_apps": True}})
        m = types.SimpleNamespace(SETTINGS={"tiles": [{"id": "a", "enabled": False}]})
        with mock.patch.object(bar_dock.pth_link, "mode", return_value="own"), \
                mock.patch.object(bar_dock, "pth_tiles", types.SimpleNamespace(active_tiles=lambda _s: [])), \
                mock.patch.object(bar_dock, "GLib", mock.MagicMock()):
            dock = bar_dock.Dock(app, m)
            dock.oven = mock.MagicMock()
            dock.oven.get_mapped.return_value = True
            dock.oven.bake.return_value = None
            dock._sig = "oldsig"
            dock.later = mock.Mock()
            dock.sync()
        dock.later.assert_not_called()
        self.assertEqual(told, [{"dock": {"keys": []}, "run": [], "busy": ""}])
        self.assertIsNone(dock._sig)


class Test04BarIconsMismatch(unittest.TestCase):
    def _load_bar_classes(self):
        path = os.path.join(_helpers.SRC, "bar.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        ns = {
            "os": os,
            "json": __import__("json"),
            "time": __import__("time"),
            "pth_layout": __import__("bar_layout"),
            "pth_link": __import__("bar_link"),
            "GLib": types.SimpleNamespace(
                Bytes=types.SimpleNamespace(new=lambda b: b, new_from_bytes=lambda b, off, ln: b[off:off + ln]),
                timeout_add=lambda *_a: 1,
            ),
            "Gdk": types.SimpleNamespace(
                MemoryFormat=types.SimpleNamespace(B8G8R8A8_PREMULTIPLIED=0),
                MemoryTexture=types.SimpleNamespace(new=lambda w, h, _f, b, s: ("tex", w, h, b, s)),
            ),
            "OPEN_MS": 200,
        }
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Dock":
                mod = ast.Module(body=[node], type_ignores=[])
                exec(compile(mod, path, "exec"), ns)  # noqa: S102
        return ns["Dock"]

    def test_icons_mismatch_and_missing_keep_old_icons(self):
        Dock = self._load_bar_classes()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(bar_dock.pth_link, "icons_path", return_value=os.path.join(d, "bar-dock")):
            dock = Dock.__new__(Dock)
            dock.look = {}
            dock._changed = lambda: None
            dock.bar = types.SimpleNamespace(apps=["a"], icons=["old_tex"], set_apps=mock.Mock(), live=("", False))
            # Hiányzó fájl
            self.assertIsNone(dock._icons({"keys": ["a"], "px": 2, "sig": "s1"}))
            dock._from_home('{"dock": {"keys": ["a"], "px": 2, "sig": "s1"}}')
            dock.bar.set_apps.assert_not_called()

            # Eltérő aláírás (frissebb fájl, mint az üzenet)
            p = os.path.join(d, "bar-dock")
            with open(p, "wb") as f:
                f.write(b"newsig0000000000" + b"\x01" * (2 * 2 * 4))
            self.assertIsNone(dock._icons({"keys": ["a"], "px": 2, "sig": "oldsig0000000000"}))
            dock._from_home('{"dock": {"keys": ["a"], "px": 2, "sig": "oldsig0000000000"}}')
            dock.bar.set_apps.assert_not_called()

            # Üres lista viszont töröl
            dock._from_home('{"dock": {"keys": [], "px": 2, "sig": "empty"}}')
            dock.bar.set_apps.assert_called_once_with([], [])

    def test_set_apps_refuses_short_icon_list_for_non_empty_keys(self):
        path = os.path.join(_helpers.SRC, "bar.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Bar":
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name == "set_apps":
                        ns = {}
                        exec(compile(ast.Module([item], []), path, "exec"), ns)  # noqa: S102
                        bar = types.SimpleNamespace(apps=["a", "b"], icons=["t1", "t2"], queue_draw=mock.Mock(), place=mock.Mock())
                        ns["set_apps"](bar, ["a", "c"], [])
                        self.assertEqual((bar.apps, bar.icons), (["a", "b"], ["t1", "t2"]))
                        return
        self.fail("Bar.set_apps nem található")

    def test_bar_dock_rewrites_missing_icons_file_on_reconnect(self):
        with tempfile.TemporaryDirectory() as d:
            icon_p = os.path.join(d, "bar-dock")
            told = []
            bar_state = {"dock": {"keys": ["a"], "px": 2, "sig": "x"}}
            bar = types.SimpleNamespace(
                linked=True,
                state=bar_state,
                tell=lambda **kw: (bar_state.update(kw), told.append(kw)),
            )
            win = types.SimpleNamespace(get_renderer=lambda: object())
            app = types.SimpleNamespace(
                bar=bar,
                win=win,
                root_overlay=mock.MagicMock(),
                current_ds_theme=lambda: "dark",
                settings_dict=lambda: {"display": {"bar_apps": True}},
                _toplevel_monitor_wins=[],
            )
            tile = {"id": "a", "enabled": True, "type": "app", "desktop_id": "a.desktop"}
            m = types.SimpleNamespace(SETTINGS={"tiles": [tile]})
            data = b"\x02" * 16
            sig = hashlib.sha256(data).hexdigest()[:16]
            with mock.patch.object(bar_dock.pth_link, "mode", return_value="own"), \
                    mock.patch.object(bar_dock.pth_link, "icons_path", return_value=icon_p), \
                    mock.patch.object(bar_dock, "pth_tiles", types.SimpleNamespace(active_tiles=lambda _s: [tile])), \
                    mock.patch.object(bar_dock, "pth_ds", types.SimpleNamespace(dp=lambda _n: 2)), \
                    mock.patch.object(bar_dock, "GLib", mock.MagicMock()):
                dock = bar_dock.Dock(app, m)
                dock.oven = types.SimpleNamespace(get_mapped=lambda: True, bake=lambda *_a: data)
                dock._cell = lambda *_a: object()
                dock._sig = sig
                dock.tiles = {"a": bar_dock.Tile(dock, "a")}
                dock.sync()
                self.assertTrue(os.path.exists(icon_p))
                os.unlink(icon_p)
                told.clear()
                dock.moved()
                self.assertTrue(os.path.exists(icon_p))
                self.assertTrue(any("dock" in t for t in told))


class Test05And06NetModelAndQuickSettings(unittest.TestCase):
    def test_stale_refresh_radios_does_not_revert_power_toggle(self):
        jobs = []
        state = {"wifi": True, "bt": True}

        def run(cmd, timeout=30, input=None):
            if cmd == ["nmcli", "radio", "wifi"]:
                return 0, "enabled\n" if state["wifi"] else "disabled\n", ""
            if cmd == ["bluetoothctl", "show"]:
                return 0, f"\tPowered: {'yes' if state['bt'] else 'no'}\n", ""
            if cmd[:3] == ["nmcli", "radio", "wifi"]:
                state["wifi"] = cmd[3] == "on"
                return 0, "", ""
            if cmd[:2] == ["bluetoothctl", "power"]:
                state["bt"] = cmd[2] == "on"
                return 0, "", ""
            if "TYPE,STATE" in " ".join(cmd):
                return 0, "wifi:connected\n" if state["wifi"] else "wifi:unavailable\n", ""
            return 0, "", ""

        m = net_model.NetModel(run, lambda fn, *a: fn(*a), start=jobs.append, sleep=lambda _s: None)
        m.wifi.on, m.bt.on = True, True
        # Elindul a lekérdezés, de még nem futott le
        m.refresh_radios()
        stale_job = jobs.pop(0)
        # Közben a gazda kikapcsolja a Bluetooth-t és a WiFi-t, és ez be is fejeződik
        m.power("bt", False)
        jobs.pop(0)()
        m.power("wifi", False)
        jobs.pop(0)()
        self.assertIs(m.bt.on, False)
        self.assertIs(m.wifi.on, False)
        # Most érkezik meg a kapcsolás előtt indult lekérdezés régi válasza
        state["wifi"], state["bt"] = True, True
        stale_job()
        self.assertIs(m.bt.on, False)
        self.assertIs(m.wifi.on, False)

    def test_net_model_go_exception_always_clears_busy_flags(self):
        def boom(*_a, **_kw):
            raise RuntimeError("boom")

        done_calls = []
        m = net_model.NetModel(boom, lambda fn, *a: fn(*a), start=lambda fn: fn(), sleep=lambda _s: None)
        m.wifi.on, m.bt.on = True, True
        m.refresh_radios(then=lambda: done_calls.append("radios"))
        self.assertEqual(done_calls, ["radios"])
        m.wifi_scan()
        self.assertFalse(m.wifi.scanning)
        m.saved["Alma"] = "u1"
        m.wifi_op("up", "Alma", done=lambda ok, _ask: done_calls.append(("wop", ok)))
        self.assertIsNone(m.busy)
        self.assertEqual(done_calls[-1], ("wop", False))
        m.power("wifi", False)
        self.assertFalse(m.wifi.turning)
        m.bt_refresh("list")
        self.assertFalse(m.bt.scanning)
        m.bt_items = [("AA:00:00:00:00:01", "D", "paired")]
        m.bt_op("connect", "AA:00:00:00:00:01", done=lambda ok: done_calls.append(("bop", ok)))
        self.assertIsNone(m.busy)
        self.assertEqual(done_calls[-1], ("bop", False))

    def test_quick_settings_audio_thread_exceptions_clear_flags(self):
        with _fake_gtk.loaded("quick_settings", "audio", "ds", "settings", "event_log") as (loop, mods):
            qs_mod = mods["quick_settings"]
            qs = qs_mod.QuickSettingsPanel.__new__(qs_mod.QuickSettingsPanel)
            qs._sound_loading = False
            qs._sound_switching = False
            qs._out_loading = False
            qs._sound_choices = {"active_kind": "hdmi", "hdmi_sink": "hdmi", "bt_devices": []}
            qs._sound_sig = None
            qs._sound_rows = {}
            qs.visible = True
            qs.output_label = "HDMI"
            qs.sound_spin = mock.MagicMock()
            qs.sound_status = mock.MagicMock()
            qs.sound_plate = _fake_gtk.Widget()
            qs.nav = types.SimpleNamespace(stack=types.SimpleNamespace(get_transition_running=lambda: False))
            qs.app = types.SimpleNamespace(_vol_read=lambda: None, net=types.SimpleNamespace(refresh_radios=lambda: None))
            qs._sync_ui = lambda **_kw: None

            class SyncThread:
                def __init__(self, target, daemon=True):
                    self.target = target

                def start(self):
                    self.target()

            with mock.patch.dict(os.environ, {}, clear=False), \
                    mock.patch.object(qs_mod.threading, "Thread", SyncThread), \
                    mock.patch.object(qs_mod.pth_audio, "get_output_choices", side_effect=RuntimeError("boom")), \
                    mock.patch.object(qs_mod.pth_audio, "switch_output", side_effect=RuntimeError("boom")), \
                    mock.patch.object(qs_mod.pth_audio, "get_audio_state", side_effect=RuntimeError("boom")):
                os.environ.pop("PTH_TEST", None)
                qs._load_sound_outputs_async()
                loop.idle()
                self.assertFalse(qs._sound_loading)

                qs._select_output("bt", "AA:BB:CC:DD:EE:01", "Hangszóró")
                loop.idle()
                self.assertFalse(qs._sound_switching)

                qs._refresh_live_async()
                loop.idle()
                self.assertFalse(qs._out_loading)


class Test07AndroidSleepUnknownPlayback(unittest.TestCase):
    def test_unknown_playback_defers_before_freezing(self):
        now = [1000.0]
        frozen = []
        pb = ["unknown"]
        mgr = android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 5,
            active_window_fn=lambda: None,
            container_state_fn=lambda: "RUNNING",
            playback_state_fn=lambda: pb[0],
            freeze_fn=lambda: (frozen.append(now[0]), True)[1],
            now_fn=lambda: now[0],
            activity_age_fn=lambda: None,
            switcher_open_fn=lambda: False,
        )
        mgr.last_fg_ts = 0.0
        self.assertEqual(mgr.step(), "playing_unknown")
        self.assertEqual(frozen, [])
        now[0] += android_sleep.PLAYING_GRACE_S + 1
        self.assertEqual(mgr.step(), "playing_unknown")
        self.assertEqual(frozen, [])
        # Ha közben playing jön, nullázza a számlálót
        now[0] += android_sleep.PLAYING_GRACE_S + 1
        pb[0] = "playing"
        self.assertEqual(mgr.step(), "playing")
        pb[0] = "unknown"
        now[0] += android_sleep.PLAYING_GRACE_S + 1
        self.assertEqual(mgr.step(), "playing_unknown")
        now[0] += android_sleep.PLAYING_GRACE_S + 1
        self.assertEqual(mgr.step(), "playing_unknown")
        now[0] += android_sleep.PLAYING_GRACE_S + 1
        self.assertEqual(mgr.step(), "frozen_now")
        self.assertEqual(len(frozen), 1)


class Test08And10AppsPage(unittest.TestCase):
    def test_refresh_soon_collects_all_callbacks(self):
        cbs = []
        timers = {}
        next_id = [1]

        def add_timer(_ms, fn):
            tid = next_id[0]
            next_id[0] += 1
            timers[tid] = fn
            return tid

        fake_glib = types.SimpleNamespace(timeout_add=add_timer, source_remove=lambda tid: timers.pop(tid, None))
        page = apps_page.AppsPage.__new__(apps_page.AppsPage)
        page._soon = 0
        page._soon_then = []
        page.dirty = False
        page.refresh = lambda: cbs.append("refresh")
        with mock.patch.object(apps_page, "GLib", fake_glib):
            page.refresh_soon(600, lambda: cbs.append("cb1"))
            page.refresh_soon(1000)
            page.refresh_soon(1000, lambda: cbs.append("cb2"))
            self.assertEqual(len(timers), 1)
            next(iter(timers.values()))()
        self.assertEqual(cbs, ["refresh", "cb1", "cb2"])

    def test_app_sig_includes_command_and_icon_and_firefox_is_app(self):
        class App:
            def __init__(self, aid, name, cmd, icon):
                self._id, self._name, self._cmd, self._icon = aid, name, cmd, icon

            def get_id(self):
                return self._id

            def get_display_name(self):
                return self._name

            def get_commandline(self):
                return self._cmd

            def get_icon(self):
                return self._icon

        class Icon:
            def __init__(self, s):
                self._s = s

            def to_string(self):
                return self._s

        page = apps_page.AppsPage.__new__(apps_page.AppsPage)
        page.m = types.SimpleNamespace(SETTINGS={"tiles": []})
        page.app = types.SimpleNamespace()

        a1 = App("chrome-x.desktop", "Web", "chromium --app=https://a.example", Icon("icon-a"))
        a2 = App("chrome-x.desktop", "Web", "chromium --app=https://b.example", Icon("icon-a"))
        a3 = App("chrome-x.desktop", "Web", "chromium --app=https://a.example", Icon("icon-b"))
        self.assertNotEqual(page._app_sig_item(a1), page._app_sig_item(a2))
        self.assertNotEqual(page._app_sig_item(a1), page._app_sig_item(a3))

        ff = App("firefox.desktop", "Firefox", "firefox", Icon("firefox"))
        ch = App("chromium.desktop", "Chromium", "chromium", Icon("chromium"))
        self.assertEqual(page._tile_cfg_for_app(ff, "linux")["type"], "app")
        self.assertEqual(page._tile_cfg_for_app(ch, "linux")["type"], "browser")


class Test09AppSwitcher(unittest.TestCase):
    def test_note_windows_two_quick_closes_refreshes_with_latest_list(self):
        w1 = {"id": 1, "identifier": "id1", "app_id": "app1", "title": "1"}
        w2 = {"id": 2, "identifier": "id2", "app_id": "app2", "title": "2"}
        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.visible = True
        sw._shown_windows = [w1, w2]
        sw._load_gen = 10
        sw.app = types.SimpleNamespace(settings_dict=lambda: {})
        applied = []
        sw._apply_populated = lambda gen, ram, entries: applied.append((gen, [e["app_id"] for e in entries]))
        threads = []

        class ManualThread:
            def __init__(self, target, daemon=True):
                self.target = target

            def start(self):
                threads.append(self.target)

        fake_glib = types.SimpleNamespace(idle_add=lambda fn, *a: fn(*a))
        with mock.patch.object(app_switcher.threading, "Thread", ManualThread), \
                mock.patch.object(app_switcher, "GLib", fake_glib), \
                mock.patch.object(app_switcher.pth_thumbs, "sort_entries_mru", lambda es: es):
            sw.note_windows([w2])
            sw.note_windows([])
            # Előbb a régi, lassabb frissítés tér vissza, utána az új
            threads[0]()
            threads[1]()
        self.assertEqual([ids for gen, ids in applied if gen == sw._load_gen], [[]])

    def test_restart_linux_missing_desktop_does_not_close_window(self):
        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.app = types.SimpleNamespace()
        sw.close = mock.Mock()
        fake_gio = types.SimpleNamespace(DesktopAppInfo=types.SimpleNamespace(new=lambda _n: None))
        with mock.patch.object(app_switcher, "Gio", fake_gio), \
                mock.patch.object(app_switcher.pth_toplevels, "close_window") as cw:
            sw._restart({"app_id": "unknown.custom.app", "title": "Custom"})
        cw.assert_not_called()

    def test_restart_android_failed_close_does_not_relaunch(self):
        sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.app = mock.MagicMock()
        sw.close = mock.Mock()

        class SyncThread:
            def __init__(self, target, daemon=True):
                self.target = target

            def start(self):
                self.target()

        fake_glib = types.SimpleNamespace(idle_add=lambda fn, *a: fn(*a))
        with mock.patch.object(app_switcher.threading, "Thread", SyncThread), \
                mock.patch.object(app_switcher, "GLib", fake_glib), \
                mock.patch.object(app_switcher.pth_android, "close_app", return_value=False):
            sw._restart({"app_id": "waydroid.com.pelda.app", "android_pkg": "com.pelda.app", "title": "App"})
        sw.app.launch_android_app.assert_not_called()


if __name__ == "__main__":
    unittest.main()
