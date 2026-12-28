"""63b kör 1. rész: a három észlelt hiba és a bar_touch._run óvintézkedés regressziós tesztjei."""
import os
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401

import android
import android_header
import bar_touch
import fullscreen_watch
import live_home as lh
import navigation
import osk_proxy
import window_motion as wm


class _FakeBytes:
    def __init__(self, raw):
        self._raw = raw

    def get_size(self):
        return len(self._raw)

    @classmethod
    def new_from_bytes(cls, data, offset, length):
        if offset < 0 or length < 0 or offset + length > len(data._raw):
            raise OverflowError(f"érvénytelen szelet: off={offset}, len={length}, total={len(data._raw)}")
        return cls(data._raw[offset:offset + length])


class _FakeMemTex:
    @staticmethod
    def new(w, h, fmt, part, stride):
        if w <= 0 or h <= 0:
            raise ValueError(f"érvénytelen textúra méret: {w}x{h}")
        return types.SimpleNamespace(w=w, h=h, fmt=fmt, part=part, stride=stride,
                                     get_width=lambda: w, get_height=lambda: h)


class Test01WindowMotionCrop(unittest.TestCase):
    def _shot(self, w=100, h=80):
        stride = w * 4
        return (_FakeBytes(bytes(stride * h)), w, h, stride, "B8G8R8X8")

    def _patch_gdk(self):
        fake_glib = types.SimpleNamespace(Bytes=_FakeBytes)
        fake_gdk = types.SimpleNamespace(
            MemoryTexture=_FakeMemTex,
            MemoryFormat=types.SimpleNamespace(B8G8R8X8=1),
        )
        return mock.patch.object(wm, "GLib", fake_glib), mock.patch.object(wm, "Gdk", fake_gdk)

    def test_crop_clips_all_four_edges_and_returns_none_when_empty(self):
        shot = self._shot(100, 80)
        p1, p2 = self._patch_gdk()
        with p1, p2:
            # Bal és felső túllógás: a levágott rész jöjjön le a szélességből és a magasságból is
            tex = wm.crop(shot, (-20, -10, 50, 40))
            self.assertIsNotNone(tex)
            self.assertEqual((tex.w, tex.h), (30, 30))

            # Jobb és alsó túllógás
            tex2 = wm.crop(shot, (80, 60, 50, 40))
            self.assertIsNotNone(tex2)
            self.assertEqual((tex2.w, tex2.h), (20, 20))

            # Semmi nem marad: minden irányban és 0/negatív méretnél None
            for bad in (
                (100, 0, 20, 20),
                (120, 0, 20, 20),
                (0, 80, 20, 20),
                (-60, 0, 50, 40),
                (0, -60, 50, 40),
                (10, 10, 0, 20),
                (10, 10, 20, 0),
                (10, 10, -5, 20),
                (10, 10, 20, -5),
            ):
                self.assertIsNone(wm.crop(shot, bad), f"üresnek kell lennie: {bad}")

    def test_moving_csd_exit_fullscreen_with_cached_head_does_not_crash(self):
        shot = self._shot(1280, 720)
        saved_head = _FakeMemTex.new(1280, 44, 1, _FakeBytes(bytes(1280 * 44 * 4)), 1280 * 4)
        p1, p2 = self._patch_gdk()
        with p1, p2:
            mv = wm.Moving(shot, (0.0, 0.0, 1280.0, 720.0), ssd=False, small=False,
                           theme="dark", scale=2 / 3, bare=True, head=saved_head, own=True)
            self.assertIsNotNone(mv.body)
            self.assertEqual((mv.body.w, mv.body.h), (1280, 720))

    def test_empty_crop_skips_motion_and_switches_immediately(self):
        with mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            live = lh.LiveHome(mock.Mock())
        jobs = []
        live._keys = mock.Mock(put=jobs.append)
        live.app._current_monitor_size.return_value = (1280, 720)
        live.app.current_ds_theme.return_value = "dark"
        live.app.nav._is_osk_visible.return_value = False
        live.app.small_windows = None
        live._home_texture = mock.Mock(return_value=mock.Mock())
        live._refusal = lambda opening=False: None
        for name in ("_ask_grab", "_open_layer", "_take_input", "_arm_timeout", "_report", "_after_shown"):
            setattr(live, name, mock.Mock())
        p1, p2 = self._patch_gdk()
        with p1, p2, \
                mock.patch.object(lh, "pth_ds", mock.Mock(dp=lambda v: v, current_ui_scale=lambda: 2 / 3)), \
                mock.patch.object(lh, "GLib", mock.Mock()), \
                mock.patch.object(wm, "GLib", mock.Mock(Bytes=_FakeBytes)), \
                mock.patch.object(lh.pth_bar_touch, "boot_now", lambda: 1.0):
            # 1. Scenes._begin: üres kivágásnál a mozgás elmarad, a placer azonnal megy
            placer = wm.Placer([("a", "unfull", (0, 0))], lambda _i: None)
            live.scenes._begin(
                "full",
                lambda: wm.Scene((1280, 720), [wm.Track("a", wm.Moving(self._shot(100, 80), (200, 0, 50, 50), True, False, "dark", 2 / 3),
                                                        wm.Pose((200, 0, 50, 50)), wm.Pose((0, 0, 100, 80)))]),
                placer,
                full=True,
            )
            live._shot = self._shot(100, 80)
            live._pictures_ready()
            self.assertEqual(live.state, "idle")
            self.assertEqual(jobs, [placer])

            # 2. LiveHome._pictures_ready kis ablaknál üres kivágással: a fallback azonnal lefut
            fb = mock.Mock()
            live.state = "armed"
            live._small = True
            live._card = wm.Place((500, 500, 100, 100), True)
            live._shot = self._shot(100, 80)
            live._tex = None
            live._fallback = fb
            live._then = mock.Mock()
            live._pictures_ready()
            self.assertEqual(live.state, "idle")
            fb.assert_called_once()


class Test02AndroidHeaderAfterClose(unittest.TestCase):
    def _make_header(self, cfg=None):
        h = android_header.AndroidHeader.__new__(android_header.AndroidHeader)
        h.app = mock.Mock(spec=["settings_dict", "current_ds_theme", "android_splash", "app_exit",
                                "app_switcher", "quick_settings"])
        h.app.settings_dict.return_value = cfg or {}
        h.app.current_ds_theme.return_value = "dark"
        h.app.android_splash = None
        h.app.app_exit = None
        h.app.app_switcher = None
        h.app.quick_settings = None
        h.win = mock.Mock()
        h.title_lbl = mock.Mock()
        h.icon_slot = mock.Mock()
        h.icon_slot.get_first_child.return_value = None
        h._layer_mode = True
        h._enabled = True
        h.visible = False
        h._cli = None
        h._active_win = None
        h._last_top_key = None
        h.shown_package = ""
        h._last_icon_key = None
        h._plain_icon = None
        h._rt_poll_id = 0
        h._last_rt_mtime = 0
        h._forced_pkg = ""
        h._forced_ts = 0.0
        h._closed_pkgs = {}
        return h

    def test_close_clears_stale_title_and_shows_emerging_app_immediately(self):
        pkg_a, pkg_b = "com.pelda.elso", "com.pelda.masodik"
        cfg = {
            "tiles": [
                {"type": "android", "package": pkg_a, "name": "Első App"},
                {"type": "android", "package": pkg_b, "name": "Második App"},
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            fs_p = os.path.join(td, "fullscreen.json")
            now = time.time()
            fullscreen_watch.write_state({"pkg": pkg_a, "pkg_ts": now, "auto": False, "suppressed": False,
                                          "manual": False, "android_fs": False, "app_id": f"waydroid.{pkg_a}",
                                          "last_change_ts": now, "ime_top": 0}, path=fs_p)
            env_patch = {k: v for k, v in os.environ.items() if k != "PTH_TEST"} | {
                "PTH_USER_HOME": td,
                "XDG_RUNTIME_DIR": td,
            }
            with mock.patch.dict(os.environ, env_patch, clear=True), \
                    mock.patch.object(fullscreen_watch, "state_path", return_value=fs_p), \
                    mock.patch.object(android_header, "pth_ds", mock.Mock(dp=lambda v: v, Icon=lambda *_a, **_k: mock.Mock(widget=mock.Mock()))), \
                    mock.patch.object(android, "ROOT_HELPER", __file__), \
                    mock.patch.object(android, "_fast_container_state", return_value="running"), \
                    mock.patch.object(android, "_minimize_android") as min_m, \
                    mock.patch.object(android, "_run", return_value=(1, "", "slow/fail")):
                android.record_open_package(pkg_b, home_dir=td)
                android.record_open_package(pkg_a, home_dir=td)

                h = self._make_header(cfg)
                win_a = {"id": 1, "app_id": f"waydroid.{pkg_a}", "title": "Első App", "minimized": False, "fullscreen": False, "active": True}
                win_b = {"id": 2, "app_id": f"waydroid.{pkg_b}", "title": "Második App", "minimized": False, "fullscreen": False, "active": True}
                with mock.patch.object(android_header.pth_toplevels, "list_windows", return_value=[win_a]):
                    h.reveal_for_package(pkg_a)
                self.assertEqual(h.shown_package, pkg_a)

                # Bezárás: hide_immediate + close_app (sikertelen/lassú is lehet)
                h.hide_immediate()
                self.assertFalse(h.visible)
                # wait=False esetén a futó Androidnál is azonnal lerakja és visszatér
                spawned = []
                real_thread = android.threading.Thread

                def track_thread(*a, **kw):
                    t = real_thread(*a, **kw)
                    spawned.append(t)
                    return t

                with mock.patch.object(android.threading, "Thread", side_effect=track_thread), \
                        mock.patch.object(android, "waydroid_window_ids", return_value=[]):
                    android.close_app(pkg_a, home_dir=td, keep_hidden=True, wait=False)
                    min_m.assert_called()

                    # Ha előkerül a B app (még a fullscreen_watch következő 1,2 mp-es köre előtt!):
                    h.refresh(wins=[win_b])
                    self.assertEqual(h.shown_package, pkg_b)
                    self.assertEqual(h.title_lbl.set_text.call_args[0][0], "Második App")
                    for t in spawned:
                        t.join(timeout=2.0)

    def test_slow_android_close_does_not_block_or_leave_window_unminimized(self):
        pkg_a = "com.pelda.lassu"
        gate = threading.Event()
        minimized = []

        def slow_run(*_a, **_kw):
            gate.wait(2.0)
            return 1, "", "timeout"

        with tempfile.TemporaryDirectory() as td:
            fs_p = os.path.join(td, "fullscreen.json")
            env_patch = {k: v for k, v in os.environ.items() if k != "PTH_TEST"} | {
                "PTH_USER_HOME": td,
                "XDG_RUNTIME_DIR": td,
            }
            spawned = []
            real_thread = android.threading.Thread

            def track_thread(*a, **kw):
                t = real_thread(*a, **kw)
                spawned.append(t)
                return t

            with mock.patch.dict(os.environ, env_patch, clear=True), \
                    mock.patch.object(fullscreen_watch, "state_path", return_value=fs_p), \
                    mock.patch.object(android, "ROOT_HELPER", __file__), \
                    mock.patch.object(android, "_fast_container_state", return_value="running"), \
                    mock.patch.object(android, "waydroid_window_ids", return_value=[]), \
                    mock.patch.object(android.threading, "Thread", side_effect=track_thread), \
                    mock.patch.object(android, "_minimize_android", side_effect=lambda p=None: minimized.append(p)), \
                    mock.patch.object(android, "_run", side_effect=slow_run):
                android.record_open_package(pkg_a, home_dir=td)
                t0 = time.monotonic()
                ok = android.close_app(pkg_a, home_dir=td, keep_hidden=True, wait=False)
                dt = time.monotonic() - t0
                gate.set()
                for t in spawned:
                    t.join(timeout=2.0)
                self.assertTrue(ok)
                self.assertLess(dt, 0.3, "a wait=False bezárás nem blokkolhat a lassú close-only parancson")
                self.assertTrue(minimized, "az Android ablakot azonnal le kell rakni")

    def test_navigation_close_active_minimizes_before_slow_android_close(self):
        pkg_a = "com.pelda.navlassu"
        order = []
        app = mock.MagicMock()
        app.android_splash = None
        app.app_exit = None
        app.live_home = None
        app.quick_settings = None
        app.home_panel = None
        app.dock = None
        app.apps_panel = None
        app._toplevel_monitor_wins = [{"id": 1, "app_id": f"waydroid.{pkg_a}", "title": "A", "active": True, "minimized": False, "fullscreen": False}]
        hdr = mock.MagicMock()
        hdr.front_target.return_value = (app._toplevel_monitor_wins[0], pkg_a)
        app.android_header = hdr
        ctl = navigation.NavigationController(app)
        ctl.persist_state = lambda: None

        class SyncThread:
            def __init__(self, target, daemon=True):
                self.target = target

            def start(self):
                self.target()

        env_patch = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        with mock.patch.dict(os.environ, env_patch, clear=True), \
                mock.patch.object(navigation.threading, "Thread", SyncThread), \
                mock.patch.object(navigation, "GLib", types.SimpleNamespace(idle_add=lambda fn, *a: fn(*a))), \
                mock.patch.object(navigation.pth_pairs, "load_pairs", return_value=[]), \
                mock.patch.object(navigation.pth_thumbs, "delete_thumb"), \
                mock.patch.object(navigation.pth_thumbs, "delete_window_thumbs"), \
                mock.patch.object(navigation.pth_thumbs, "get_thumb_path", return_value=""), \
                mock.patch.object(navigation.pth_toplevels, "minimize_all_app_windows",
                                  side_effect=lambda: order.append("minimize_all")), \
                mock.patch.object(navigation.pth_android, "close_app",
                                  side_effect=lambda *a, **kw: order.append("close_app")):
            ctl.close_active(source="android_header")
        hdr.mark_closed.assert_called_once_with(pkg_a)
        hdr.hide_immediate.assert_called_once_with(closed_pkg=pkg_a)
        self.assertEqual(order, ["minimize_all", "close_app"])


class Test03OskRapidOpenClose(unittest.TestCase):
    def test_rapid_open_then_close_within_150ms_closes(self):
        bar = osk_proxy.BarState()
        self.assertEqual(bar.button(False, 10.0), "show")
        bar.on_show(10.0)
        # 0,15 mp múlva a billentyűzet még nem jelent meg (shown=False), de a második koppintás bezárja
        self.assertEqual(bar.button(False, 10.15), "hide")
        bar.on_hide(10.15)
        # Ha ezután még 0,15 mp-en belül koppintanak, az már a szándékos dupla koppintás elleni védelem
        self.assertEqual(bar.button(False, 10.30), "ignore")

    def test_dbus_set_osk_async_runs_in_order_and_ends_at_last_request(self):
        seen = []
        first_started = threading.Event()
        release_first = threading.Event()
        done_second = threading.Event()

        def fake_run(cmd, **_kw):
            if "SetVisible" not in cmd:
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")
            val = cmd[-1] == "true"
            if val and not first_started.is_set():
                first_started.set()
                release_first.wait(2.0)
            seen.append(val)
            if not val:
                done_second.set()
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(osk_proxy.subprocess, "run", side_effect=fake_run):
            osk_proxy._dbus_set_osk_async(True)
            self.assertTrue(first_started.wait(1.0))
            osk_proxy._dbus_set_osk_async(False)
            time.sleep(0.05)
            # A második kérés nem előzheti meg az elsőt
            self.assertEqual(seen, [])
            release_first.set()
            self.assertTrue(done_second.wait(2.0))
            self.assertEqual(seen, [True, False])


class Test04BarTouchRunErrorThrottle(unittest.TestCase):
    def test_bar_touch_run_pauses_and_rate_limits_error_log(self):
        bt = bar_touch.BarTouch({"sw": 1280, "sh": 720, "bar_h": 56})
        now = [100.0]
        sleeps = []
        logs = []
        calls = [0]

        def fake_step(_srv):
            calls[0] += 1
            if calls[0] <= 4:
                raise OSError("bad fd")
            if calls[0] == 5:
                now[0] += 61.0
                raise OSError("still bad")
            raise SystemExit(0)

        def fake_sleep(s):
            sleeps.append(s)
            now[0] += s

        bt._step = fake_step
        with mock.patch.object(bar_touch.time, "monotonic", side_effect=lambda: now[0]), \
                mock.patch.object(bar_touch.time, "sleep", side_effect=fake_sleep), \
                mock.patch.object(bar_touch, "pth_event_log", mock.Mock(log_event=lambda *a, **kw: logs.append((a, kw)))):
            with self.assertRaises(SystemExit):
                bt._run(mock.Mock())
        self.assertEqual(len(sleeps), 5)
        self.assertTrue(all(s >= 0.5 for s in sleeps), f"minden hiba után >=0,5 mp szünet kell: {sleeps}")
        self.assertEqual(len(logs), 2, f"percenként legfeljebb egy sor mehet a naplóba: {len(logs)}")


if __name__ == "__main__":
    unittest.main()
