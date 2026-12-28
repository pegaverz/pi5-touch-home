"""19. kör egységtesztjei: indulás tele lemezzel és rossz szerkezetű fájlokkal, Biztonságos mód
tartalék felülete, félbeszakadt Linux-frissítés befejezése, greetd-újraindulás."""
import errno
import json
import os
import shutil
import subprocess
import tempfile
import time
import types
import unittest
from unittest import mock

import _helpers
import test_linux_update as tlu
from _helpers import posix
from test_round5_threading import _load_class_methods
from test_wifi_powersave import _extract_fn

import android
import display
import navigation as nav
import safe_mode
import wallpaper

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _bash(script):
    return subprocess.run([_helpers.find_bash(), "-c", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)


def _no_space(*_a, **_kw):
    raise OSError(errno.ENOSPC, "Nincs több hely")


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pth-r19-")
        self.addCleanup(shutil.rmtree, self.dir, True)


class TestStartupSurvives(_Tmp):
    """Rossz szerkezetű állapotfájl vagy tele lemez nem állíthatja le a felületet."""

    def test_display_state_ignores_wrong_shapes(self):
        p = os.path.join(self.dir, "display.json")
        for txt in ("null", "[]", "5", '{"mode": null, "scale_factor": null}',
                    '{"mode": 3, "scale_factor": "x"}', '{"scale_factor": 0}', '{"scale_factor": true}'):
            _write(p, txt)
            with mock.patch.object(display, "STATE", p):
                st = display.state()
            self.assertEqual((st["mode"], st["scale_factor"]), (display.DEFAULT_MODE, 1.0), txt)
        _write(p, '{"mode": "1920x1080", "scale_factor": 1.2}')
        with mock.patch.object(display, "STATE", p):
            st = display.state()
        self.assertEqual((st["mode"], st["scale_factor"]), ("1920x1080", 1.2))

    def test_generated_file_keeps_old_content_on_full_disk(self):
        p = os.path.join(self.dir, "w", "config.jsonc")
        self.assertTrue(display.write(p, "régi"))
        with mock.patch.object(display, "_atomic_write", _no_space), \
                mock.patch.object(display, "LOG", os.path.join(self.dir, "display.log")):
            self.assertFalse(display.write(p, "új"))
        self.assertEqual(_read(p), "régi")

    def test_launcher_load_json_checks_shape(self):
        load_json = _helpers.load_defs("launcher.py", ["load_json"])["load_json"]
        p = os.path.join(self.dir, "x.json")
        for txt in ("null", "[]", "5"):
            _write(p, txt)
            self.assertEqual(load_json(p, {"a": 1}), {"a": 1}, txt)
            self.assertIsNone(load_json(p, None), txt)
        _write(p, '{"b": 2}')
        self.assertEqual(load_json(p, {}), {"b": 2})
        self.assertEqual(load_json(p, None), {"b": 2})
        self.assertEqual(load_json(p, []), [])

    def test_speaker_config_ignores_wrong_shape(self):
        import speaker
        p = os.path.join(self.dir, "speaker.json")
        for txt in ("5", "null", "[1]"):
            _write(p, txt)
            with mock.patch.object(speaker.log, "error"):
                self.assertEqual(speaker.load_config(p)["port"], 8124, txt)

    def test_wallpaper_preview_on_full_disk(self):
        with mock.patch.object(wallpaper, "_atomic_write_png", _no_space), \
                mock.patch.object(wallpaper, "_atomic_write_surface", _no_space), \
                mock.patch.object(wallpaper, "_render_builtin_cairo", lambda *_a: None), \
                mock.patch("sys.stderr"):
            p = wallpaper.thumbnail_path(wallpaper.DEFAULT_WALLPAPER, 64, 36, cache_root=self.dir)
        self.assertFalse(os.path.exists(p))


class TestSafeMode(_Tmp):
    def test_falls_back_to_simple_ui(self):
        calls = []

        def broken():
            calls.append("teljes")
            raise RuntimeError("hiba")
        with mock.patch("traceback.print_exc"):
            self.assertEqual(safe_mode.run_first_working([broken, lambda: calls.append("tartalék")]), 1)
            self.assertRaises(RuntimeError, safe_mode.run_first_working, [broken])
        self.assertEqual(calls, ["teljes", "tartalék", "teljes"])

    def test_bridge_survives_settings_failure(self):
        with mock.patch("traceback.print_exc"):
            b = safe_mode._SafeModuleBridge(types.SimpleNamespace(load=_no_space))
        self.assertEqual(b.SETTINGS, {})

    def test_counter_reset_on_full_disk(self):
        p = os.path.join(self.dir, "launcher-crashes")
        _write(p, "3\n")
        with mock.patch("builtins.open", _no_space):
            self.assertTrue(safe_mode.reset_crash_count(p))
        self.assertFalse(os.path.exists(p))

    @needs_bash
    def test_watchdog_counter_reset_on_full_disk(self):
        p = os.path.join(self.dir, "launcher-crashes")
        _write(p, "3\n")
        fn = _extract_fn(os.path.join(_helpers.SRC, "launcher-watchdog.sh"), "write_crashes")
        r = _bash(f"set -u\nCRASH_FILE='{posix(p)}'\nmv() {{ return 1; }}\n{fn}\nwrite_crashes 2; ls '{posix(self.dir)}'; "
                  "write_crashes 0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["launcher-crashes"])
        self.assertEqual(os.listdir(self.dir), [])


@needs_bash
class TestInterruptedLinuxUpdate(unittest.TestCase):
    _make_sandbox = tlu.TestRootLinuxUpdate._make_sandbox

    def _sandbox(self, statuses):
        env = self._make_sandbox(with_sysrun=False)
        env.sb.add_bin("dpkg-query", "#!/bin/sh\nprintf '%s\\n' " + " ".join(statuses) + "\n")
        return env

    @_helpers.posix_only("a Git Bashben nincs flock")
    def test_half_installed_packages_are_counted(self):
        for statuses, want in ((["installed", "config-files"], 0),
                               (["installed", "unpacked", "half-configured", "half-installed"], 3)):
            env = self._sandbox(statuses)
            rc, out, err = env.sb.run("update", "check")
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out.strip().splitlines()[-1])["total"], want)

    @_helpers.posix_only("a Git Bashben nincs flock")
    def test_broken_dependencies_are_fixed_before_upgrade(self):
        env = self._sandbox(["installed"])
        rc, out, err = env.sb.run("update", "run")
        self.assertEqual(rc, 0, out + err)
        # A munkás a háttérben fut: terhelt gépen a nyom később készül el
        end = time.monotonic() + 15
        while time.monotonic() < end and not (os.path.exists(env.trace) and "full-upgrade" in _read(env.trace)):
            time.sleep(0.05)
        cmds = _read(env.trace).splitlines()
        fix = next(i for i, c in enumerate(cmds) if "-f install" in c)
        full = next(i for i, c in enumerate(cmds) if "full-upgrade" in c)
        self.assertLess(fix, full)


class TestInterruptedMessage(unittest.TestCase):
    setUp = tlu.TestUpdatesPyRecovery.setUp
    _panel = tlu.TestUpdatesPyRecovery._panel

    def test_power_cut_is_reported_once(self):
        now = int(time.time())
        tlu._write(self.status_f, json.dumps({
            "state": "running", "progress": 60, "message": "Csomagok telepítése…", "rc": None, "error": "",
            "log": self.log_f, "started": now - 900, "finished": 0, "pid": 0, "unit": ""}))
        self.ns["boot_epoch"] = lambda: float(now - 60)
        p = self._panel()
        p._recover_linux_run()
        self.assertFalse(p.running)
        self.assertIn("megszakadt", p._linux_prog_text)
        self.assertEqual(len(p.toasts), 1)
        p2 = self._panel()
        p2._recover_linux_run()
        self.assertEqual(len(p2.toasts), 0)


@needs_bash
class TestGreetdRestart(_Tmp):
    def test_restart_logs_in_again(self):
        cfg = os.path.join(_helpers.REPO, "config.sh")
        r = _bash("set -euo pipefail\n" + _extract_fn(cfg, "put_file")
                  + _extract_fn(cfg, "configure_greetd_restart")
                  + f"\nconfigure_greetd_restart '{posix(self.dir)}'\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        txt = _read(os.path.join(self.dir, "10-pi5-touch-home.conf"))
        self.assertEqual(txt.splitlines(), ["[Service]", "ExecStartPre=-/bin/rm -f /run/greetd.run"])
        self.assertIn("greetd.service.d/10-pi5-touch-home.conf",
                      _read(os.path.join(_helpers.SRC, "pi5-touch-home-uninstall")))


class TestAndroidRecovery(_Tmp):
    """Az Android összeomlása után pontosan egy, gazdával rendelkező munkamenet maradjon."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {
            "PTH_ANDROID_SESSION_LOCK": os.path.join(self.dir, "s.lock"),
            "PTH_ANDROID_STATE": os.path.join(self.dir, "w.json"),
            "XDG_RUNTIME_DIR": self.dir, "HOME": self.dir})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PTH_TEST", None)
        os.environ.pop("WAYLAND_DISPLAY", None)
        self.helper = os.path.join(self.dir, "helper")
        _write(self.helper, "")
        self.cmds, self.stops, self.owner = [], [], "b false"
        self.other_restarts = False

    def _run(self, cmd, _timeout=10):
        self.cmds.append(cmd)
        if "NameHasOwner" in cmd:
            return 0, self.owner + "\n", ""
        if "launch-keep" in cmd:
            if self.stops:
                return 0, "", ""
            if self.other_restarts and sum("launch-keep" in c for c in self.cmds) == 2:
                self.stops.append("másik")
                android._LAST_SESSION_STOP_TS = time.monotonic() + 0.001
            return 1, "", "cmd: Can't find service: activity"
        if cmd[:3] == ["waydroid", "session", "stop"]:
            self.stops.append("mi")
            return 0, "", ""
        return (1, "", "időkorlát") if cmd[:3] == ["waydroid", "app", "launch"] else (0, "", "")

    def _launch(self):
        with mock.patch.multiple(
                android, _run=self._run, ROOT_HELPER=self.helper, _LAST_SESSION_STOP_TS=0.0,
                activate_existing_window=lambda _p: False, _fast_container_state=lambda: "running",
                detailed_status=lambda: "running", app_window_geometry=lambda _p: ("landscape", 1280, 720),
                start_session_and_wait=lambda **_k: (True, ""), ensure_fixed_window_size=lambda *_a, **_k: None,
                display_bars_px=lambda: (44, 56)), mock.patch.object(android.time, "sleep"):
            return android.launch_app("com.example.app")

    def _cli(self):
        return [c for c in self.cmds if c[:3] == ["waydroid", "app", "launch"]]

    def test_cli_fallback_never_becomes_the_session(self):
        self.assertEqual(self._launch(), (True, "Elindítva"))
        self.assertEqual(self._cli(), [])
        self.assertEqual(self.stops, ["mi"])

    def test_cli_fallback_still_used_with_live_session(self):
        self.owner = "b true"
        self._launch()
        self.assertEqual(len(self._cli()), 1)

    def test_superseded_launch_does_not_open(self):
        with mock.patch.multiple(
                android, _run=self._run, ROOT_HELPER=self.helper,
                activate_existing_window=lambda _p: False, _fast_container_state=lambda: "stopped",
                start_session_and_wait=lambda **_k: (True, "")):
            res = android.launch_app("com.example.app", superseded=lambda: True)
        self.assertEqual(res, (False, ""))
        self.assertEqual(self.cmds, [])
        self.assertEqual(android.get_open_packages(), [])

    def test_second_launcher_does_not_stop_fresh_session(self):
        self.other_restarts = True
        self.assertTrue(self._launch()[0])
        self.assertEqual(self.stops, ["másik"])


YT = {"id": 1, "app_id": "waydroid.com.google.android.youtube", "title": "YouTube", "active": True,
      "minimized": False}


class TestPageOverApp(unittest.TestCase):
    """App fölött megnyitott lap (gyorsbeállítás hosszú nyomása) látszódjon, az app kerüljön háttérbe."""

    def _open(self, fn, wins):
        app = mock.MagicMock()
        app.android_splash = app.app_exit = None
        app._toplevel_monitor_wins = wins
        ctl = nav.NavigationController(app)
        ctl.persist_state = lambda: None
        with mock.patch.object(nav.pth_toplevels, "minimize_all_app_windows") as m, \
                mock.patch.object(ctl, "_current_windows", return_value=wins), \
                mock.patch.object(ctl, "_capture_fg_thumb"), \
                mock.patch.object(ctl, "_hide_osk_if_open"), \
                mock.patch.object(nav.pth_android, "get_runtime_state", return_value={}), \
                mock.patch.object(nav.threading, "Thread", side_effect=lambda target, daemon: mock.Mock(start=target)), \
                mock.patch.dict(os.environ):
            os.environ.pop("PTH_TEST", None)
            os.environ.pop("WAYLAND_DISPLAY", None)
            fn(ctl)
        return m.call_count

    def test_app_is_minimized(self):
        self.assertEqual(self._open(lambda c: c.open_settings("halozat/wifi"), [YT]), 1)
        self.assertEqual(self._open(lambda c: c.show_page("settings"), [YT]), 1)

    def test_nothing_to_minimize(self):
        self.assertEqual(self._open(lambda c: c.open_settings("hang"), [dict(YT, minimized=True)]), 0)


class TestDockWarning(unittest.TestCase):
    """Dock-hiba csak látható és tartósan rossz Kezdőlapról kerüljön a naplóba."""

    def setUp(self):
        self.logged, self.now = [], 100.0
        clock = types.SimpleNamespace(monotonic=lambda: self.now)
        ns = _helpers.load_defs("launcher.py", ["evaluate_home_dock_geometry"])
        meth = _load_class_methods("launcher.py", "Launcher", ["_check_launcher_layout"], extra_globals={
            "os": types.SimpleNamespace(environ={}), "time": clock, "DOCK_OVERLAP_CONFIRM_S": 4.0,
            "evaluate_home_dock_geometry": ns["evaluate_home_dock_geometry"],
            "pth_toplevels": nav.pth_toplevels,
            "pth_event_log": types.SimpleNamespace(log_event=lambda _c, ev, *_a, **_k: self.logged.append(ev))})
        self.check = meth["_check_launcher_layout"]
        self.app = mock.MagicMock()
        self.app._overlap_since = self.app._last_overlap_key = None
        self.app._last_overlap_ts = 0.0
        self.app._geom_check_src = 0
        self.app._toplevel_monitor_wins = []
        self.app._measure_launcher_layout.return_value = {
            "page": "home", "win_w": 1280, "win_h": 720, "mon_w": 1280, "mon_h": 720, "maximized": True,
            "fullscreened": False, "wb_cfg_h": 56, "wb_running": True, "wb_zone": 56, "dock_y": 500,
            "dock_bottom": 700}

    def test_covered_home_is_silent(self):
        self.app._toplevel_monitor_wins = [YT]
        self.check(self.app)
        self.now += 10
        self.check(self.app)
        self.assertNotIn("dock_overlap", self.logged)
        self.app._repair_home_geometry.assert_not_called()

    def test_only_lasting_overlap_is_an_error(self):
        self.check(self.app)
        self.assertNotIn("dock_overlap", self.logged)
        self.app._repair_home_geometry.assert_called_once()
        self.now += 4.1
        self.check(self.app)
        self.assertIn("dock_overlap", self.logged)


if __name__ == "__main__":
    unittest.main()
