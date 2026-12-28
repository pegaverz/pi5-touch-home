"""66b kör: a B rész (11–17. pont) regressziós tesztjei."""
import ast
import os
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import _fake_gtk
import _helpers

import android
import bar_link
import bar_touch
import osk_proxy
import small_window
import window_motion

SRC = _helpers.SRC
needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


def _load_launcher_defs(names, extra):
    return _helpers.load_defs("launcher.py", names, extra)


class Test11FanOrderAndSafety(unittest.TestCase):
    @needs_bash
    def test_root_fan_uses_lock_file_and_returns_75_when_busy(self):
        if os.name == "nt":
            self.skipTest("flock a POSIX-teszthez kell")
        import shutil
        if not shutil.which("flock"):
            self.skipTest("nincs flock")
        with tempfile.TemporaryDirectory() as d:
            hw = os.path.join(d, "hwmon", "hwmon1")
            tz = os.path.join(d, "tz")
            cdev = os.path.join(d, "cdev", "cooling_device0")
            lock_p = os.path.join(d, "fan.lock")
            for p in (hw, tz, cdev):
                os.makedirs(p, exist_ok=True)
            for p, v in (
                (os.path.join(hw, "name"), "cooling_fan\n"),
                (os.path.join(hw, "pwm1"), "0\n"),
                (os.path.join(tz, "mode"), "enabled\n"),
                (os.path.join(tz, "temp"), "55000\n"),
                (os.path.join(cdev, "type"), "pwm-fan\n"),
                (os.path.join(cdev, "cur_state"), "0\n"),
                (os.path.join(cdev, "max_state"), "4\n"),
            ):
                with open(p, "w", encoding="utf-8") as f:
                    f.write(v)
            sb = _helpers.RootSandbox(
                subs={"TZ": _helpers.posix(tz), "FAN_LOCK_FILE": _helpers.posix(lock_p)},
                raw=[
                    ("/sys/class/hwmon/hwmon*", _helpers.posix(os.path.join(d, "hwmon")) + "/hwmon*"),
                    ("/sys/class/thermal/cooling_device*", _helpers.posix(os.path.join(d, "cdev")) + "/cooling_device*"),
                ],
            )
            self.addCleanup(sb.cleanup)
            with open(lock_p, "w", encoding="utf-8") as lf:
                import fcntl
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                rc, _o, err = sb.run("fan", "50")
            self.assertEqual(rc, 75, err)

    def test_settings_system_auto_cancels_pending_manual_timer(self):
        with _fake_gtk.loaded("settings_system", "ds", "settings", "event_log") as (loop, mods):
            calls = []
            app = types.SimpleNamespace(
                cfg={},
                load_error_msg=None,
                updates_panel=mock.MagicMock(),
                stack=types.SimpleNamespace(get_visible_child_name=lambda: "settings"),
                power_info=(4.88, 0),
                _fan_set=lambda key, msg=None: calls.append(key),
                open_settings=lambda *_a: None,
            )
            m = types.SimpleNamespace(
                SETTINGS={"power_supply": "non_official"},
                FAN_STEPS=[20, 40, 60, 80, 100],
                FAN_SAFE_TEMP=75,
                THERMAL="/sys/class/thermal/thermal_zone0",
                CLOCK_TRIAL="",
                read_int=lambda _p: 56000,
                read_kv=lambda _p: {},
                clock_model=lambda k: ((1500, 2400), 2400 if k == "cpu" else 960),
                version_text=lambda: "0.7.0",
                fan_state=lambda: (True, True, 60, 3000),
                num=lambda v, d=2: f"{v:.{d}f}",
            )
            frame = types.SimpleNamespace(app=app, m=m, current="rendszer", push=lambda *_a: None)
            with mock.patch.object(mods["settings"], "detect_power_supply", return_value="non_official"):
                cat = mods["settings_system"].SystemCategory(frame)
            cat._fan_level(80)
            self.assertTrue(cat._fan_src)
            cat._fan_auto(True)
            self.assertEqual(cat._fan_src, 0)
            self.assertIsNone(cat._fan_pending)
            self.assertEqual(calls, ["auto"])

    def test_launcher_fan_queue_drops_manual_on_auto_and_checks_real_mode_with_backoff(self):
        with tempfile.TemporaryDirectory() as d:
            tz = os.path.join(d, "tz")
            os.makedirs(tz)
            mode_p = os.path.join(tz, "mode")
            temp_p = os.path.join(tz, "temp")
            with open(mode_p, "w", encoding="utf-8") as f:
                f.write("disabled\n")
            with open(temp_p, "w", encoding="utf-8") as f:
                f.write("78000\n")

            ran = []
            now = [100.0]

            def read_text(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        return f.read().strip()
                except OSError:
                    return None

            def read_int(p):
                t = read_text(p)
                return int(t) if t and t.isdigit() else None

            def fake_run_async(cmd, cb, _to=10):
                ran.append((cmd[-1], cb))

            fake_time = types.SimpleNamespace(monotonic=lambda: now[0])
            ns = _load_launcher_defs(
                {"FAN_SAFE_TEMP", "FAN_AUTO_BACKOFF_S", "fan_is_manual"},
                {"THERMAL": tz, "read_text": read_text, "read_int": read_int,
                 "run_async": fake_run_async, "ROOT_HELPER": "/opt/r", "STATE_PATH": "/tmp/s",
                 "save_json": lambda *_a: None},
            )
            ns["time"] = fake_time
            # Valódi mode="disabled" esetén akkor is kézi, ha cfg["fan"] == "auto"
            self.assertTrue(ns["fan_is_manual"]({"fan": "auto"}))
            with open(mode_p, "w", encoding="utf-8") as f:
                f.write("enabled\n")
            self.assertFalse(ns["fan_is_manual"]({"fan": "auto"}))
            with open(mode_p, "w", encoding="utf-8") as f:
                f.write("disabled\n")

            # Launcher metódusok kinyerése
            path = os.path.join(SRC, "launcher.py")
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read(), path)
            methods = {}
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and node.name == "Launcher":
                    for item in node.body:
                        if isinstance(item, ast.FunctionDef) and item.name in ("_fan_set", "_poll_power", "_pace"):
                            mod = ast.Module(body=[item], type_ignores=[])
                            exec(compile(mod, path, "exec"), ns)  # noqa: S102
                            methods[item.name] = ns[item.name]

            sysc = mock.MagicMock()
            app = types.SimpleNamespace(
                cfg={"fan": "auto"},
                _fan_busy=False,
                _fan_cur=None,
                _fan_queued=None,
                _fan_auto_fails=0,
                _fan_auto_retry_at=0.0,
                settings_frame=types.SimpleNamespace(impl=lambda _n: sysc),
                _pace=lambda: None,
                _fan_show=lambda: None,
                stack=types.SimpleNamespace(get_visible_child_name=lambda: "other"),
                _last_power_poll=0.0,
                _polls={},
                _home_hidden=lambda: True,
                _poll_status=lambda: True,
                _poll_vnc=lambda: True,
                _tick_src=1,
                _tick_needed=lambda: True,
            )
            app._fan_set = lambda key, msg=None, safety=False: methods["_fan_set"](app, key, msg, safety=safety)

            # 1. Egyszerre egy parancs, a legutóbbi kézi marad, majd az "auto" eldobja a kézit
            app._fan_set(40)
            app._fan_set(60)
            app._fan_set(80)
            self.assertEqual(len(ran), 1)
            self.assertEqual(ran[0][0], "40")
            app._fan_set("auto")
            ran[0][1](0, "", "")
            self.assertEqual([c[0] for c in ran], ["40", "auto"])
            ran[1][1](1, "", "hiba")  # sikertelen auto (nem safety)
            self.assertFalse(app._fan_busy)
            sysc.cancel_pending_fan.assert_called()

            # 2. _poll_power a valódi mode="disabled" alapján indul és sikertelenségnél ritkulva próbál újra
            ran.clear()
            ns["read_int"] = lambda p: 78000 if p.endswith("/temp") else None
            methods["_poll_power"](app, force=False)
            self.assertEqual(len(ran), 1)
            self.assertEqual(ran[0][0], "auto")
            ran[0][1](1, "", "hiba")
            self.assertGreater(app._fan_auto_retry_at, now[0])
            now[0] += 5.0
            methods["_poll_power"](app, force=False)
            self.assertEqual(len(ran), 1, "5 mp múlva még nem próbálhatja újra")
            now[0] = app._fan_auto_retry_at + 0.1
            methods["_poll_power"](app, force=False)
            self.assertEqual(len(ran), 2)


class Test12SmallWindowThreadSafety(unittest.TestCase):
    def test_geometry_only_called_on_main_thread(self):
        main_tid = threading.get_ident()
        geom_errors = []
        done = threading.Event()

        def geom():
            if threading.get_ident() != main_tid:
                geom_errors.append(threading.current_thread().name)
            return (1280, 664, 44)

        win = {"identifier": "a", "app_id": "app", "title": "x", "active": True, "maximized": True}
        with mock.patch.object(small_window.pth_toplevels, "query_toplevel_size", return_value=(1281, 621)), \
                mock.patch.object(small_window.pth_toplevels, "list_windows", return_value=[win]), \
                mock.patch.object(small_window.pth_splitter, "is_running", return_value=False), \
                mock.patch.object(small_window.pth_splitter, "is_half", return_value=False), \
                mock.patch.object(small_window.pth_splitter, "forget_half"), \
                mock.patch.object(small_window.pth_pairs, "is_member", return_value=False), \
                mock.patch.object(small_window.pth_waybar_nav, "read_osk_state", return_value={"open": False}), \
                mock.patch.object(small_window.time, "sleep", lambda _s: None):
            s = small_window.SmallWindows(geom, lambda: False, on_settled=lambda *_a: done.set())
            s.on_windows([win])
            self.assertTrue(done.wait(2.0))
            done.clear()
            s.on_windows([dict(win, maximized=False)])
            self.assertTrue(done.wait(2.0))
        self.assertEqual(geom_errors, [])
        self.assertTrue(hasattr(s, "_lock"))


class Test13WindowMotionPlaceRefusesWrongWindow(unittest.TestCase):
    def test_place_does_not_press_key_when_other_window_is_active(self):
        class FakeCli:
            def __init__(self):
                self.handles = {1: {"active": False}, 2: {"active": True}}

            def activate(self, _hid, timeout=0.35):
                pass

            def pump_nonblocking(self):
                pass

        with mock.patch.object(window_motion.pth_splitter, "press_key") as pk, \
                mock.patch.object(window_motion.time, "sleep", lambda _s: None):
            t_vals = iter([0.0, 0.01, 0.2, 0.3])
            with mock.patch.object(window_motion.time, "monotonic", side_effect=lambda: next(t_vals, 1.0)):
                window_motion.Placer._place(FakeCli(), 1, "l")
        pk.assert_not_called()

    def test_place_presses_key_when_target_is_active(self):
        class FakeCli:
            def __init__(self):
                self.handles = {1: {"active": True}, 2: {"active": False}}

            def activate(self, _hid, timeout=0.35):
                pass

            def pump_nonblocking(self):
                pass

        with mock.patch.object(window_motion.pth_splitter, "press_key") as pk:
            window_motion.Placer._place(FakeCli(), 1, "l")
        pk.assert_called_once_with("l", sleep_ms=5)


class Test14FullscreenEdgeReconnect(unittest.TestCase):
    def test_hup_clears_strips_and_schedules_reconnect_and_stop_cancels(self):
        with _fake_gtk.loaded("fullscreen_edge", "ds", "settings", "event_log") as (loop, mods):
            fe = mods["fullscreen_edge"]
            watch = fe.FullscreenEdgeWatch.__new__(fe.FullscreenEdgeWatch)
            watch.app = types.SimpleNamespace(_osk_visible=False, nav_mode=None)
            watch.strips = {"top": _fake_gtk.Widget()}
            watch._want = {"top": (1, 0, None)}
            watch._over = watch._made_over = None
            watch._cli = mock.MagicMock()
            watch._watch_id = 11
            watch._retry_id = 0
            watch._stopped = False
            watch._monitor = None
            watch._supported = True
            shown = []
            watch._show = shown.append

            with mock.patch.object(fe.GLib, "IOCondition", types.SimpleNamespace(IN=1, HUP=16, ERR=8), create=True):
                alive = watch._on_wl_io(5, 16)
            self.assertFalse(alive)
            self.assertIsNone(watch._cli)
            self.assertEqual(shown, [{}])
            self.assertTrue(watch._retry_id)
            watch.stop()
            self.assertEqual(watch._retry_id, 0)
            self.assertEqual(loop.timers, {})


class Test15BadLineKeepsLinkAlive(unittest.TestCase):
    def test_bar_link_conn_survives_handler_exception(self):
        seen = []

        def on_line(line):
            if line == "bad":
                raise ValueError("rossz üzenet")
            seen.append(line)

        fake_glib = types.SimpleNamespace(
            PRIORITY_HIGH=0, IO_IN=1, IO_HUP=16, IO_ERR=8,
            io_add_watch=lambda *_a: 7, source_remove=lambda *_a: None,
        )
        fake_sock = types.SimpleNamespace(
            setblocking=lambda _v: None,
            fileno=lambda: 9,
            recv=lambda _n: b"bad\nok\n",
            close=lambda: None,
        )
        with mock.patch.object(bar_link, "GLib", fake_glib):
            conn = bar_link.Conn(fake_sock, on_line, lambda: None)
            alive = conn._ready(9, 1)
        self.assertTrue(alive)
        self.assertEqual(seen, ["ok"])

    def test_live_home_on_data_survives_bad_split(self):
        import live_home
        calls = []
        lh = live_home.LiveHome.__new__(live_home.LiveHome)
        lh._conn = types.SimpleNamespace(recv=lambda _n: b"broken_line\nd 10 20 1.5\n")
        lh._rx = b""
        lh._down = lambda x, y, at: calls.append((x, y, at))
        lh._move = lh._up = lh._lost_at = lambda *_a: None
        lh.abort = mock.Mock()
        alive = lh._on_data(9, 1)
        self.assertTrue(alive)
        self.assertEqual(calls, [(10.0, 20.0, 1.5)])

    def test_bar_touch_from_bar_survives_callback_exception(self):
        seen = []

        def on_bar(cmd):
            if cmd == "kb":
                raise RuntimeError("boom")
            seen.append(cmd)

        bt = bar_touch.BarTouch({"sw": 1280, "sh": 720, "bar_h": 56}, on_bar=on_bar)
        conn = types.SimpleNamespace(recv=lambda _n: b"kb hold\n", close=lambda: None)
        bt.bars = [conn]
        bt._from_bar(conn)
        self.assertEqual(seen, ["hold"])


class Test16OskProxyCloseWaitTimeout(unittest.TestCase):
    def test_close_wait_anim_times_out_and_flushes_held_close(self):
        sent = []
        sess = osk_proxy.SqueekboardProxySession.__new__(osk_proxy.SqueekboardProxySession)
        sess.state = "CLOSE_WAIT_ANIM"
        sess.held_close = [b"\x01\x00\x00\x00\x08\x00\x00\x00"]
        sess.held_close_pools = {1}
        sess.held_close_buffers = {2}
        sess.shm_pools = {}
        sess.shm_buffers = {2: (1, 0, 10, 10, 40, 0)}
        sess.kb_h = 260
        sess.last_vis_h = 260
        sess._focus_lost_at = 0.0
        sess._pre_at = 0.0
        sess._close_wait_at = time.monotonic() - 1.0
        sess.anim = mock.MagicMock()
        sess._flush_held_close = lambda: (sent.extend(sess.held_close), sess.held_close.clear(), sess.held_close_pools.clear(), sess.held_close_buffers.clear())
        sess.tick()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sess.state, "IDLE")
        self.assertEqual(sess.last_vis_h, 0)
        sess.anim.hide.assert_called_once()


class Test17AndroidCloseAppRestore(unittest.TestCase):
    def test_failed_close_restores_package_without_stealing_front(self):
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"PTH_USER_HOME": home}), \
                mock.patch.object(android, "ROOT_HELPER", __file__), \
                mock.patch.object(android, "_fast_container_state", return_value="running"), \
                mock.patch.object(android, "_run", return_value=(1, "", "err")), \
                mock.patch.object(android, "_minimize_android"):
            env_patch = {k: v for k, v in os.environ.items() if k != "PTH_TEST"} | {"PTH_USER_HOME": home}
            with mock.patch.dict(os.environ, env_patch, clear=True):
                android.record_open_package("com.pelda.a", home_dir=home)
                ok = android.close_app("com.pelda.a", home_dir=home)
                self.assertFalse(ok)
                self.assertIn("com.pelda.a", android.get_open_packages(home_dir=home))

    def test_failed_unfreeze_restores_package(self):
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.object(android, "ROOT_HELPER", __file__), \
                mock.patch.object(android, "_fast_container_state", return_value="frozen"), \
                mock.patch.object(android, "unfreeze", return_value=False), \
                mock.patch.object(android, "_minimize_android"):
            env_patch = {k: v for k, v in os.environ.items() if k != "PTH_TEST"} | {"PTH_USER_HOME": home}
            with mock.patch.dict(os.environ, env_patch, clear=True):
                android.record_open_package("com.pelda.a", home_dir=home)
                ok = android.close_app("com.pelda.a", home_dir=home, wait=True)
                self.assertFalse(ok)
                self.assertIn("com.pelda.a", android.get_open_packages(home_dir=home))

    def test_failed_close_keeps_newer_app_in_front(self):
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.object(android, "ROOT_HELPER", __file__), \
                mock.patch.object(android, "_fast_container_state", return_value="running"), \
                mock.patch.object(android, "_minimize_android"):
            env_patch = {k: v for k, v in os.environ.items() if k != "PTH_TEST"} | {"PTH_USER_HOME": home}

            def fake_run(_cmd, timeout=15):
                android.record_open_package("com.pelda.b", home_dir=home)
                return 1, "", "err"

            with mock.patch.dict(os.environ, env_patch, clear=True), \
                    mock.patch.object(android, "_run", side_effect=fake_run):
                android.record_open_package("com.pelda.a", home_dir=home)
                ok = android.close_app("com.pelda.a", home_dir=home)
                self.assertFalse(ok)
                self.assertEqual(android.get_open_packages(home_dir=home), ["com.pelda.b", "com.pelda.a"])


if __name__ == "__main__":
    unittest.main()
