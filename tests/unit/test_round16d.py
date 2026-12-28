#!/usr/bin/env python3
"""16d egységtesztek a valódi osztályokkal: indítókép várt mérete, megszakított átmenet,
a figyelő egyeztetése, felbontás-próba, fejléccím, billentyűzet-bezárás."""
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android
import android_header
import display
import fs_transition
import fullscreen_watch
import osk_proxy
import settings
import toplevels
from test_round5_threading import _load_class_methods
from test_round16c_fixed_display import _FakeStream

YT = "com.google.android.youtube"
ST = "com.android.settings"
APP_ID = "Waydroid"


class _FakeGlib:
    """Kézzel léptethető fő ciklus."""

    def __init__(self):
        self.now_us = 1_000_000
        self.jobs = {}
        self.n = 0

    def get_monotonic_time(self):
        return self.now_us

    def timeout_add(self, ms, cb, *a):
        self.n += 1
        self.jobs[self.n] = (self.now_us + ms * 1000, cb, a)
        return self.n

    def source_remove(self, tid):
        self.jobs.pop(tid, None)

    def idle_add(self, cb, *a):
        cb(*a)
        return 0


class TestLaunchSplashSize(unittest.TestCase):
    """0. pont: az indító által TÉNYLEGESEN átadott méret a valódi várakozással, 1280×720-as ablakkal."""

    def _launch(self, existing, fullscreen):
        win = {"id": 1, "app_id": APP_ID, "title": "YouTube", "active": True,
               "minimized": False, "fullscreen": fullscreen}
        ns = _load_class_methods("launcher.py", "Launcher", ["launch_android_app"], extra_globals={
            "pth_android": android, "pth_toplevels": toplevels, "threading": threading,
            "pth_navigation": types.SimpleNamespace(make_app_key=lambda k, p: f"{k}:{p}"),
            "pth_android_splash": types.SimpleNamespace(DEFAULT_TIMEOUT_S=45.0),
            "pth_event_log": mock.Mock(), "log_exception": lambda *a: self.fail(a), "sys": sys,
            "time": time,
            "GLib": types.SimpleNamespace(idle_add=lambda f: f(), timeout_add=lambda _ms, f: f()),
        })
        splash = mock.Mock()
        done, results = threading.Event(), []
        app = types.SimpleNamespace(
            android_splash=splash, android_header=mock.Mock(), nav=mock.Mock(), app_exit=None,
            _resolve_android_title=lambda _p, t: t or "YouTube",
            begin_tile_launch=lambda *a, **k: None, finish_tile_launch=lambda *a, **k: None)
        real_wait = android.wait_app_visual_ready
        reasons = []

        def wait(pkg, **kw):
            kw["timeout_s"] = 0.8     # a valódi várakozás, csak rövidebb időkorláttal
            t0 = time.monotonic()
            r = real_wait(pkg, **kw)
            self.waited = time.monotonic() - t0
            reasons.append(r)
            return r

        with tempfile.TemporaryDirectory() as d:
            prop = os.path.join(d, "waydroid_base.prop")
            with open(prop, "w", encoding="utf-8") as f:
                f.write("persist.waydroid.width=1280\npersist.waydroid.height=720\n")
            env = {k: v for k, v in os.environ.items() if k not in ("PTH_TEST", "PTH_TEST_TOPLEVELS")}
            env["WAYLAND_DISPLAY"] = "wayland-pth-nincs"
            with mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch.object(android, "WAYDROID_BASE_PROP", prop), \
                 mock.patch.object(android, "window_dimensions", return_value=(1280, 720, 56)), \
                 mock.patch.object(android, "find_existing_window", return_value=win if existing else None), \
                 mock.patch.object(android, "get_open_packages", return_value=[YT] if existing else []), \
                 mock.patch.object(android, "activate_existing_window", return_value=True), \
                 mock.patch.object(android, "launch_app", return_value=(True, "")), \
                 mock.patch.object(android, "close_app"), \
                 mock.patch.object(android, "is_first_boot", return_value=False), \
                 mock.patch.object(android, "is_app_drawn", return_value=True), \
                 mock.patch.object(android, "_fast_container_state", return_value="running"), \
                 mock.patch.object(android, "check_recent_crash", return_value=False), \
                 mock.patch.object(android, "wait_app_visual_ready", side_effect=wait), \
                 mock.patch.object(toplevels, "list_windows", side_effect=lambda: [dict(win)]), \
                 mock.patch.object(toplevels, "clear_android_fullscreen", create=True), \
                 mock.patch.object(toplevels, "query_toplevel_size", return_value=(1280, 720)):
                ns["launch_android_app"](
                    app, YT, title="YouTube", on_done=lambda ok, m: (results.append((ok, m)), done.set()))
                self.assertTrue(done.wait(5))
        self.assertEqual(results, [(True, "")])
        self.assertLess(self.waited, 0.6, "az indítókép csak az időkorlátnál tűnne el")
        return reasons, splash

    def test_cold_launch_ready_at_full_display_size(self):
        reasons, splash = self._launch(existing=False, fullscreen=False)
        self.assertEqual(reasons, [(True, "drawn")])
        splash.reveal.assert_called_once()

    def test_resume_ready_at_full_display_size(self):
        reasons, _ = self._launch(existing=True, fullscreen=False)
        self.assertEqual(reasons, [(True, "size_ready")])

    def test_window_left_fullscreen_does_not_block(self):
        for existing in (False, True):
            reasons, _ = self._launch(existing=existing, fullscreen=True)
            self.assertTrue(reasons[0][0], reasons)


class TestDeadSurface(unittest.TestCase):
    """Bezárt, majd újranyitott Android-appnál a legújabb (élő) ablak a cél, nem a halott régi."""

    def _cli(self):
        c = toplevels.WaylandToplevelClient()
        for i, (aid, mini, act) in enumerate((
                (f"waydroid.{YT}", True, False), (f"waydroid.{ST}", False, True), (f"waydroid.{YT}", True, False))):
            c.handles[100 + i] = {"id": 100 + i, "app_id": aid, "title": "t", "identifier": "", "ready": True,
                                  "active": act, "minimized": mini, "maximized": False, "fullscreen": False}
            c._order.append(100 + i)
        return c

    def test_resume_and_handle_lookup_use_newest_window(self):
        c = self._cli()
        with mock.patch.object(c, "_correlate_ext"):
            wins = c.snapshot()
        with mock.patch.object(android, "get_runtime_state",
                               return_value={"package": ST, "open_packages": [ST, YT]}):
            self.assertEqual(android.find_existing_window(YT, wins=wins)["id"], 102)
        self.assertEqual(toplevels._find_handle_id(c, {"app_id": f"waydroid.{YT}", "title": "t"}), 102)


class TestTransitionInterrupted(unittest.TestCase):
    """1. pont: a függő be- / kikapcsolás megszakításkor sem vész el."""

    def setUp(self):
        self.glib = _FakeGlib()
        app = mock.Mock()
        app.current_ds_theme.return_value = "dark"
        app.settings_dict.return_value = {"display": {"animations": True}}
        app.win = None
        for p in (mock.patch.object(fs_transition, "GLib", self.glib),
                  mock.patch.dict(os.environ, {"PTH_TEST": "1"})):
            p.start()
            self.addCleanup(p.stop)
        self.ft = fs_transition.FullscreenTransition(launcher=app)
        self.ft._layer_mode = True
        self.ft.win = mock.Mock()
        self.ft.canvas = mock.Mock()
        self.ft.canvas.add_tick_callback.return_value = 5
        self.fs = {"a": True}     # az ablak tényleges teljes képernyős állapota
        self.log = []

    def _begin(self, mode, key="a"):
        on = mode == "fs_enter"

        def op():
            self.fs[key] = on
            self.log.append((key, on))
        self.ft.begin(mode, on_commit=op, app_key=key) if not hasattr(self.ft, "is_running") else \
            self.ft.begin(mode, window_op=op, on_commit=lambda: None, app_key=key)

    def _frames(self, n, ms=16):
        for _ in range(n):
            self.glib.now_us += int(ms * 1000)
            for tid, (at, cb, a) in list(self.glib.jobs.items()):
                if at <= self.glib.now_us and tid in self.glib.jobs:
                    self.glib.jobs.pop(tid)
                    cb(*a)
            self.ft._on_tick(None, None)

    def test_exit_interrupted_mid_slide_turns_fullscreen_off_at_once(self):
        self._begin("fs_exit")
        self._frames(5)
        self.assertTrue(self.fs["a"])
        self.ft.cancel()
        self.assertFalse(self.fs["a"])
        self.assertEqual(self.ft.state, "idle")

    def test_exit_interrupted_by_other_app_launch_turns_fullscreen_off(self):
        self._begin("fs_exit")
        self._frames(3)
        self.ft.cancel(drop_enter=True)
        self.assertFalse(self.fs["a"])

    def test_enter_interrupted_by_home_still_enters_but_not_for_other_app(self):
        self.fs["a"] = False
        self._begin("fs_enter")
        self.ft.cancel()
        self.assertTrue(self.fs["a"])
        self.fs["a"] = False
        self._begin("fs_enter")
        self.ft.cancel(drop_enter=True)
        self.assertFalse(self.fs["a"])

    def test_new_transition_of_other_window_keeps_pending_exit(self):
        self.fs["b"] = False
        self._begin("fs_exit", "a")
        self._frames(3)
        self._begin("fs_enter", "b")
        self.assertFalse(self.fs["a"])
        self._frames(60)
        self.assertEqual(self.fs, {"a": False, "b": True})

    def test_opposite_transition_last_request_wins(self):
        self._begin("fs_exit")
        self._frames(3)
        self._begin("fs_enter")
        self._frames(60)
        self.assertTrue(self.fs["a"])
        self._begin("fs_exit")
        self._frames(60)
        self.assertFalse(self.fs["a"])
        self.assertEqual(self.ft.state, "idle")

    def test_slide_starts_only_after_window_switch_and_calm_frames(self):
        self.fs["a"] = False
        self._begin("fs_enter")
        self.assertFalse(self.fs["a"], "a váltás előtt az overlay előbb takar")
        for _ in range(6):
            self._frames(1)
            if self.fs["a"]:
                break
        self.assertTrue(self.fs["a"])
        self.assertEqual(self.ft.state, "settling")
        self._frames(2, ms=45)              # az átváltás utáni akadás még nem mozgás közben ér
        self.assertEqual(self.ft.state, "settling")
        self._frames(3)
        self.assertEqual(self.ft.state, "moving")
        self._frames(30)
        self.assertEqual(self.ft.state, "idle")
        self.assertLess(self.ft.last_transition_stats["max_ms"], 33)


class _Cli:
    """Kompozitor-utánzat: az ablak tényleges állapotát tartja."""

    def __init__(self, fullscreen=False):
        self.sock = types.SimpleNamespace(fileno=lambda: 10)
        self.finished = False
        self.w = {"id": 1, "app_id": APP_ID, "title": "", "active": True,
                  "minimized": False, "fullscreen": fullscreen}
        self.direct = []

    def snapshot(self):
        return [dict(self.w)]

    def set_fullscreen(self, _i, on=True):
        self.w["fullscreen"] = bool(on)
        self.direct.append(bool(on))
        return True

    def pump_nonblocking(self):
        return True

    def close_conn(self):
        pass


class TestWatcherVerifies(unittest.TestCase):
    """2. pont: a run() teljes ciklusa összeveti az app és az ablak állapotát."""

    def _run(self, lines, cli=None, enter_works=True, exit_works=True, hooks=None, ticks=60):
        cli = cli or _Cli()
        t = {"m": 100.0, "i": 0}
        stop, asked = [], []
        batches = [[ln.encode()] for ln in lines]
        stream = _FakeStream(batches)
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "fullscreen.json")

            def select_fn(_f, _w, _x, timeout):
                t["i"] += 1
                if t["i"] > ticks:
                    stop.append(1)
                    return [], [], []
                if hooks and t["i"] in hooks:
                    hooks[t["i"]](sp, cli)
                t["m"] += 0.3 if timeout is None else min(timeout, 0.3)
                ready = stream.batches and t["i"] % 8 == 1   # soronként ~2 mp
                return ([11] if ready else []), [], []

            def act(on, works):
                def fn(_c, _w):
                    asked.append(on)
                    if works:
                        cli.w["fullscreen"] = on
                    return True      # a launcher fogadta a kérést
                return fn

            fullscreen_watch.run(
                cli=cli, stream=stream, st_path=sp, blocked_fn=lambda *_: False,
                enter_fn=act(True, enter_works), exit_fn=act(False, exit_works), stop_flag=stop,
                clock_fn=lambda: t["m"], select_fn=select_fn, self_action_cooldown_s=0.0)
        return cli, asked

    def test_lost_exit_is_repaired_once(self):
        cli, asked = self._run([f"fs=0 pkg={YT}\n", f"fs=1 pkg={YT}\n", f"fs=0 pkg={YT}\n"], exit_works=False)
        self.assertEqual(asked, [True, False])
        self.assertFalse(cli.w["fullscreen"])
        self.assertEqual(cli.direct, [False])

    def test_lost_enter_is_repaired_once(self):
        cli, _ = self._run([f"fs=0 pkg={YT}\n", f"fs=1 pkg={YT}\n"], enter_works=False)
        self.assertTrue(cli.w["fullscreen"])
        self.assertEqual(cli.direct, [True])

    def test_youtube_settings_youtube_small_video_leaves_fullscreen(self):
        cli, _ = self._run([f"fs=0 pkg={YT}\n", f"fs=1 pkg={YT}\n", f"fs=0 pkg={ST}\n", f"fs=0 pkg={YT}\n"],
                           exit_works=False)
        self.assertFalse(cli.w["fullscreen"])

    def test_youtube_settings_youtube_still_fullscreen_returns(self):
        cli, _ = self._run([f"fs=0 pkg={YT}\n", f"fs=1 pkg={YT}\n", f"fs=0 pkg={ST}\n", f"fs=1 pkg={YT}\n"])
        self.assertTrue(cli.w["fullscreen"])

    def test_manual_toggle_is_not_overridden(self):
        def manual(sp, cli):
            st = dict(fullscreen_watch.read_state(sp), manual=True, auto=False)
            fullscreen_watch.write_state(st, sp)
            cli.w["fullscreen"] = True
        cli, asked = self._run([f"fs=0 pkg={ST}\n", f"fs=0 pkg={ST}\n"], hooks={3: manual})
        self.assertTrue(cli.w["fullscreen"])
        self.assertEqual((asked, cli.direct), ([], []))

    def test_manual_exit_is_not_overridden(self):
        def leave(sp, cli):
            fullscreen_watch.write_state(fullscreen_watch.note_manual_exit(fullscreen_watch.read_state(sp)), sp)
            cli.w["fullscreen"] = False
        cli, asked = self._run([f"fs=0 pkg={YT}\n", f"fs=1 pkg={YT}\n", f"fs=1 pkg={YT}\n"], hooks={12: leave})
        self.assertFalse(cli.w["fullscreen"])
        self.assertEqual((asked, cli.direct), ([True], []))


class TestWatcherStops(unittest.TestCase):
    """10. élő próba: a leállító jelre esemény nélkül is azonnal kilép (különben a régi példány marad)."""

    @_helpers.posix_only("a SIGTERM kezelője")
    def test_sigterm_wakes_idle_watcher(self):
        code = (
            "import os, socket, sys, types\n"
            "import fullscreen_watch as f\n"
            "a, b = socket.socketpair()\n"
            "class C:\n"
            "    sock, finished = a, False\n"
            "    def connect(self, timeout=0): print('kesz', flush=True)\n"
            "    def snapshot(self): return []\n"
            "    def pump_nonblocking(self): return True\n"
            "    def close_conn(self): pass\n"
            "f.pth_toplevels.WaylandToplevelClient = C\n"
            "f.TEST_CMD = 'true'\n"
            "f.run()\n")
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, PYTHONPATH=_helpers.SRC, WAYLAND_DISPLAY="x", XDG_RUNTIME_DIR=d, HOME=d)
            pr = subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(pr.stdout.readline().strip(), "kesz")
                time.sleep(0.3)
                pr.terminate()
                self.assertEqual(pr.wait(timeout=3), 0)
            finally:
                pr.kill()
                pr.wait()
                pr.stdout.close()


class TestDisplayTrial(unittest.TestCase):
    """3. pont: az őr rögtön a módváltás után indul, a próba nem nyúl az Androidhoz."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.calls = []

        def rec(name, ret=None):
            return lambda *a, **k: (self.calls.append((name, *map(str, a))), ret)[1]

        def popen(cmd, **_k):
            # a saját hatókör burka után a valódi parancs: python display.py <alparancs> …
            i = next(n for n, c in enumerate(cmd) if str(c).endswith("display.py"))
            self.calls.append(("spawn", *cmd[i + 1:]))
            return mock.Mock()
        self.trial = os.path.join(d.name, "trial.json")
        self.state = os.path.join(d.name, "display.json")
        for tgt, val in (("TRIAL", self.trial), ("STATE", self.state)):
            self._p(mock.patch.object(display, tgt, val))
        self._p(mock.patch.object(display, "current", return_value=("HDMI-A-1", 1280, 720, 60.0)))
        self._p(mock.patch.object(display, "set_mode", side_effect=rec("set_mode", True)))
        self._p(mock.patch.object(display, "apply_current", side_effect=rec("apply")))
        self._p(mock.patch.object(display, "restart_panels", side_effect=rec("panels")))
        self._p(mock.patch.object(display, "sync_android_density", side_effect=rec("android")))
        self._p(mock.patch.object(display, "_spawn_android_resize", side_effect=rec("resize"), create=True))
        self._p(mock.patch.object(display, "_clear_android_fullscreen", create=True))
        self._p(mock.patch.object(display.subprocess, "Popen", side_effect=popen))

    def _p(self, p):
        p.start()
        self.addCleanup(p.stop)

    def names(self):
        return [c[0] if c[0] != "spawn" else c[1] for c in self.calls]

    def test_guard_starts_right_after_mode_switch_and_android_untouched(self):
        self.assertEqual(display.cmd_set("1920x1080"), 0)
        self.assertEqual(self.names(), ["set_mode", "_trial-watch", "apply", "panels"])
        self.assertTrue(os.path.isfile(self.trial))

    def test_guard_runs_even_if_slow_step_fails(self):
        with mock.patch.object(display, "apply_current", side_effect=RuntimeError("x")), \
             self.assertRaises(RuntimeError):
            display.cmd_set("1920x1080")
        self.assertIn("_trial-watch", self.names())

    def test_keep_resizes_in_background_revert_does_not(self):
        display.cmd_set("1920x1080")
        self.calls.clear()
        display.cmd_keep()
        self.assertEqual(self.calls, [("resize", "1920", "1080")])
        display.cmd_set("1920x1080")
        self.calls.clear()
        display.cmd_revert()
        self.assertEqual(self.names(), ["set_mode", "apply", "panels"])


class TestSurvivesLauncherRestart(unittest.TestCase):
    """A próba a Kezdőlapot is újraindítja: a visszaállító őr és az Android nem halhat vele."""

    def test_guard_and_android_session_get_their_own_scope(self):
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(settings.shutil, "which", return_value="/usr/bin/systemd-run"), \
             mock.patch.object(display.subprocess, "Popen") as po:
            display._spawn_self("_trial-watch", 1.0, 15)
            cmd = po.call_args[0][0]
            self.assertIn("systemd-run --user --scope", cmd[2])
            self.assertEqual(cmd[-3:], ["_trial-watch", "1.0", "15"])
            spawned = []
            with mock.patch.object(android.pth_settings, "spawn_detached", side_effect=spawned.append), \
                 mock.patch.object(android, "_fast_container_state", return_value="stopped"), \
                 mock.patch.object(android, "is_installed", return_value=True), \
                 mock.patch.object(android, "_clear_session_tuned"), \
                 mock.patch.object(android, "sync_tune"), \
                 mock.patch.object(android.time, "sleep"), \
                 mock.patch.object(android.time, "monotonic", side_effect=iter(range(0, 9000, 50))):
                android.start_session_and_wait(timeout=10)
        self.assertEqual(spawned[0][-3:], ["waydroid", "session", "start"])
        self.assertIn("systemd-run --user --scope", spawned[0][2])

    @unittest.skipUnless(sys.platform.startswith("linux"), "csak Linuxon")
    def test_command_still_runs_without_systemd_user(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "systemd-run")
            with open(p, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nexit 1\n")
            os.chmod(p, 0o755)
            env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
            env["PATH"] = d + ":" + env["PATH"]
            with mock.patch.dict(os.environ, env, clear=True):
                r = subprocess.run(settings.own_scope(["echo", "a b", "c"]), capture_output=True, text=True, timeout=5)
        self.assertEqual(r.stdout, "a b c\n")


class TestHeaderLivePackage(unittest.TestCase):
    """5. pont: a cím a ténylegesen elöl lévő appé."""

    def _live(self, st, since, now):
        with mock.patch.object(android_header.pth_fs, "read_state", return_value=st), \
             mock.patch.object(android_header.pth_android, "get_open_packages", return_value=[YT, "com.android.vending"]):
            return android_header.live_front_package({}, since_ts=since, now=now)

    def test_live_package_wins_but_not_right_after_launch(self):
        st = {"pkg": YT, "pkg_ts": 100.0}
        self.assertEqual(self._live(st, 0.0, 200.0), YT)
        self.assertEqual(self._live(st, 199.0, 200.0), "")       # a régi app neve még beragadhat
        self.assertEqual(self._live(dict(st, pkg="com.android.vending", pkg_ts=199.5), 199.0, 200.0),
                         "com.android.vending")
        self.assertEqual(self._live(dict(st, pkg="com.android.systemui"), 0.0, 200.0), "")


class TestOskClose(unittest.TestCase):
    """7. pont: az ablak visszaállítása már a fókuszvesztéskor, a billentyűzet takarásában indul."""

    def setUp(self):
        self.t = 50.0
        p = mock.patch.object(osk_proxy.time, "monotonic", side_effect=lambda: self.t)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(osk_proxy, "animations_enabled", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.s = osk_proxy.SqueekboardProxySession(mock.Mock(), mock.Mock(), mock.Mock())
        self.s.state = "OPEN"
        self.s.last_frame = (1280, 304, 5120, 0, b"")
        self.s.kb_h = 304
        self.s.im_ids.add(30)
        self.s.active_ls_id = 40
        self.s.avoider = mock.Mock()
        self.s.avoider.start_restore.return_value = True
        self.s.avoider.restore_ready.return_value = True

    def _srv(self, *ops):
        data = b"".join(osk_proxy.wl_msg(30, op) for op in ops)
        with mock.patch.object(osk_proxy, "_recv_wl", return_value=(data, [])), \
             mock.patch.object(osk_proxy, "_send_wl"):
            self.assertTrue(self.s.handle_server())

    def _destroy(self):
        pkt = osk_proxy.wl_msg(40, osk_proxy.LAYER_SURFACE_DESTROY)
        with mock.patch.object(osk_proxy, "_recv_wl", return_value=(pkt, [])), \
             mock.patch.object(osk_proxy, "_send_wl"):
            self.s.handle_client()

    def test_restore_starts_before_close_request_and_slide_does_not_wait(self):
        self._srv(1, 5)
        self.assertLess(self.s.next_timeout(), 0.061)
        self.t += 0.07
        self.s.tick()
        self.s.avoider.start_restore.assert_called_once()
        self.assertEqual(self.s.state, "OPEN")
        self.t += 0.14
        self._destroy()
        self.assertEqual(self.s.state, "CLOSE_WAIT_ANIM")
        self.s.avoider.start_restore.assert_called_once()

    def test_field_to_field_keeps_everything(self):
        self._srv(1, 5)
        self.t += 0.03
        self.s.tick()
        self._srv(0, 5)
        self.t += 0.5
        self.s.tick()
        self.s.avoider.start_restore.assert_not_called()
        self.s.avoider.on_osk_opened.assert_not_called()
        self.assertEqual(self.s.state, "OPEN")

    def test_late_refocus_or_kept_open_shrinks_window_again(self):
        self._srv(1, 5)
        self.t += 0.1
        self.s.tick()
        self._srv(0, 5)
        self.s.avoider.on_osk_opened.assert_called_once()
        self._srv(1, 5)
        self.t += 0.1
        self.s.tick()
        self.t += 0.7
        self.s.tick()
        self.assertEqual(self.s.avoider.on_osk_opened.call_count, 2)
        self.assertEqual(self.s.state, "OPEN")

    def test_input_method_id_is_learned_from_squeekboard(self):
        self.s.im_ids.clear()
        self.s.globals_by_name[7] = "zwp_input_method_manager_v2"
        self.s.registry_ids.add(2)
        iface = osk_proxy.wl_str("zwp_input_method_manager_v2")
        pkts = osk_proxy.wl_msg(2, 0, struct.pack("<I", 7) + iface + struct.pack("<II", 1, 9))
        pkts += osk_proxy.wl_msg(9, 0, struct.pack("<II", 3, 33))
        with mock.patch.object(osk_proxy, "_recv_wl", return_value=(pkts, [])), \
             mock.patch.object(osk_proxy, "_send_wl"):
            self.s.handle_client()
        self.assertEqual(self.s.im_ids, {33})

    def test_shadow_framed_window_counts_as_shrunk(self):
        self.assertTrue(osk_proxy.still_shrunk((1313, 301), (1281, 665)))
        self.assertFalse(osk_proxy.still_shrunk((626, 618), (1281, 665)))
        self.assertFalse(osk_proxy.still_shrunk((1281, 665), (1281, 665)))


if __name__ == "__main__":
    unittest.main()
