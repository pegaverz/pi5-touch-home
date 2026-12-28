#!/usr/bin/env python3
"""Unit tesztek a 6. javítási körhöz (háttér-erőforrások, zombik, tiszta leállítás).

Lefedett találatok: M9, M10, KO5, KO6, KO7, KO18, KO20, A3, A4, A5.
GTK / gi nélkül futtatható.
"""
import ast
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import _helpers

ROOT = _helpers.REPO
SRC = _helpers.SRC

import android as pth_android  # noqa: E402
import android_sleep as pth_android_sleep  # noqa: E402
import audio as pth_audio  # noqa: E402
import display as pth_display  # noqa: E402
import fullscreen_edge as pth_fullscreen_edge  # noqa: E402
import fullscreen_watch as pth_fullscreen_watch  # noqa: E402
try:
    import keyclick as pth_keyclick  # noqa: E402
except ModuleNotFoundError as _e:  # pragma: no cover - konténerben nincs gi
    if _e.name != "gi":
        raise
    _stub_kcfb = types.ModuleType("keyclick_feedback")
    _stub_kcfb.FeedbackKeyMonitor = object
    sys.modules["keyclick_feedback"] = _stub_kcfb
    import keyclick as pth_keyclick  # noqa: E402
import settings as pth_settings  # noqa: E402


def _extract_method(py_path, class_name, method_name, extra_globals):
    """Kiemel egy metódust egy GTK-t igénylő modulból AST segítségével."""
    with open(py_path, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src, filename=py_path)
    target = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == method_name:
                    target = item
                    break
    if target is None:
        raise AssertionError(f"{class_name}.{method_name} nem található: {py_path}")
    mod_ast = ast.Module(body=[target], type_ignores=[])
    ast.fix_missing_locations(mod_ast)
    ns = dict(extra_globals)
    exec(compile(mod_ast, py_path, "exec"), ns)  # noqa: S102  # AST-ből kiemelt metódus futtatása tesztben
    return ns[method_name]


class TestRound6M9AndroidSleep(unittest.TestCase):
    """M9: cgroup v2 alapú állapotolvasás + ritkított FROZEN_POLL_S + tiszta stop()."""

    def test_frozen_poll_not_aggressive(self):
        self.assertGreaterEqual(pth_android_sleep.FROZEN_POLL_S, 20.0)
        self.assertGreaterEqual(pth_android_sleep.IDLE_POLL_S, 15.0)
        self.assertGreaterEqual(pth_android_sleep.NET_CHECK_INTERVAL_S, 300.0)
        self.assertGreaterEqual(pth_android_sleep.CRASH_CHECK_INTERVAL_S, 300.0)

    def test_android_sleep_uses_cached_wl_active_window_and_launcher_no_3s_geom_watch(self):
        mgr = pth_android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            container_state_fn=lambda: "STOPPED",
            is_playing_fn=lambda: False,
            freeze_fn=lambda: True,
            unfreeze_fn=lambda: True,
        )
        with mock.patch.object(pth_android_sleep.pth_nav, "active_toplevel", side_effect=AssertionError("ne hívjon új socketet")):
            mgr._sync_wl_active_snapshot([{"id": 1, "app_id": "waydroid.com.android.settings", "active": True}], wake=False)
            self.assertEqual(mgr._default_active_window(), "waydroid.com.android.settings")
            mgr._sync_wl_active_snapshot([{"id": 1, "app_id": "waydroid.com.android.settings", "active": False}], wake=False)
            self.assertIsNone(mgr._default_active_window())

        with open(os.path.join(SRC, "launcher.py"), encoding="utf-8") as f:
            lsrc = f.read()
        self.assertNotIn("timeout_add_seconds(3, self._geom_watch)", lsrc)

    def test_wait_app_visual_ready_throttles_is_app_drawn(self):
        fake_wl = types.SimpleNamespace(
            list_windows=lambda: [{"id": 1, "app_id": "waydroid.org.test", "active": True, "minimized": False, "fullscreen": False}],
            is_android_app_id=lambda aid: str(aid or "").startswith("waydroid"),
            query_toplevel_size=lambda **_kw: (1280, 720),
        )
        drawn_calls = []

        def fake_drawn(_pkg, timeout=1.5):
            drawn_calls.append(time.monotonic())
            return False

        orig_mod = sys.modules.get("toplevels")
        sys.modules["toplevels"] = fake_wl
        try:
            with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=False), \
                 mock.patch.object(pth_android, "is_app_drawn", side_effect=fake_drawn), \
                 mock.patch.object(pth_android, "_fast_container_state", return_value="running"):
                os.environ.pop("PTH_TEST", None)
                os.environ.pop("PTH_TEST_TOPLEVELS", None)
                ok, reason = pth_android.wait_app_visual_ready(
                    "org.test",
                    want_size=(1280, 720),
                    timeout_s=0.6,
                    check_drawn=True,
                    drawn_fallback_s=0.0,
                    drawn_check_interval_s=0.25,
                )
        finally:
            if orig_mod is None:
                sys.modules.pop("toplevels", None)
            else:
                sys.modules["toplevels"] = orig_mod
        self.assertFalse(ok)
        self.assertEqual(reason, "timeout")
        # 0.6 mp alatt legfeljebb 4 hívás (0.0 + 0.25 + 0.50 + deadline = max 4, szemben a 12-vel)
        self.assertLessEqual(len(drawn_calls), 4)

    def test_read_cgroup_waydroid_state_variants(self):
        with tempfile.TemporaryDirectory() as td:
            # Hiányzó könyvtár → None
            self.assertIsNone(pth_android_sleep.read_cgroup_waydroid_state(td))

            cg = os.path.join(td, "system.slice", "waydroid-container.service", "lxc.payload.waydroid")
            os.makedirs(cg)

            # cgroup.freeze = 1 → FROZEN
            with open(os.path.join(cg, "cgroup.freeze"), "w", encoding="utf-8") as f:
                f.write("1\n")
            with open(os.path.join(cg, "cgroup.events"), "w", encoding="utf-8") as f:
                f.write("populated 1\nfrozen 1\n")
            self.assertEqual(pth_android_sleep.read_cgroup_waydroid_state(td), "FROZEN")

            # cgroup.freeze = 0, populated = 1 → RUNNING
            with open(os.path.join(cg, "cgroup.freeze"), "w", encoding="utf-8") as f:
                f.write("0\n")
            with open(os.path.join(cg, "cgroup.events"), "w", encoding="utf-8") as f:
                f.write("populated 1\nfrozen 0\n")
            self.assertEqual(pth_android_sleep.read_cgroup_waydroid_state(td), "RUNNING")

            # populated = 0 → STOPPED
            with open(os.path.join(cg, "cgroup.events"), "w", encoding="utf-8") as f:
                f.write("populated 0\nfrozen 0\n")
            self.assertEqual(pth_android_sleep.read_cgroup_waydroid_state(td), "STOPPED")

    def test_default_container_state_skips_sudo_when_cgroup_available(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_TEST", None)
            with mock.patch.object(os.path, "isfile", return_value=True), \
                 mock.patch.object(pth_android_sleep, "read_cgroup_waydroid_state", return_value="FROZEN"), \
                 mock.patch.object(pth_android_sleep.subprocess, "run") as mock_run:
                st = pth_android_sleep._default_container_state()
                self.assertEqual(st, "FROZEN")
                mock_run.assert_not_called()

    def test_stop_joins_loop_cleanly(self):
        mgr = pth_android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            active_window_fn=lambda: None,
            container_state_fn=lambda: "STOPPED",
            is_playing_fn=lambda: False,
            freeze_fn=lambda: True,
            unfreeze_fn=lambda: True,
        )
        t = threading.Thread(target=mgr._run_loop, daemon=True)
        mgr._thread = t
        t.start()
        time.sleep(0.05)
        mgr.stop(timeout=1.0)
        self.assertFalse(t.is_alive())


class TestRound6M10SpawnDetached(unittest.TestCase):
    """M10: spawn_detached automatikusan elnyeli a kilépett gyermekfolyamatot (nincs zombi)."""

    def test_spawn_detached_reaps_child_automatically(self):
        proc = pth_settings.spawn_detached([sys.executable, "-c", "pass"])
        deadline = time.monotonic() + 3.0
        while proc.returncode is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(proc.returncode, 0)

    def test_spawn_detached_raises_on_missing_binary(self):
        with self.assertRaises(FileNotFoundError):
            pth_settings.spawn_detached(["/nonexistent-pth-binary-xyz"])


class TestRound6KO5VcgencmdBatching(unittest.TestCase):
    """KO5: pi5-touch-home-root vcgencmd poll / poll_init és launcher _poll_power."""

    @unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")
    def test_root_helper_vcgencmd_poll_and_poll_init(self):
        helper = os.path.join(SRC, "pi5-touch-home-root")
        with tempfile.TemporaryDirectory() as td:
            fake_vc = os.path.join(td, "vcgencmd")
            with open(fake_vc, "w", encoding="utf-8", newline="\n") as f:
                f.write(
                    "#!/bin/sh\n"
                    'case "$*" in\n'
                    '  "pmic_read_adc EXT5V_V") echo "EXT5V_V volt(24)=5.1200V" ;;\n'
                    '  "get_throttled") echo "throttled=0x0" ;;\n'
                    '  "measure_clock arm") echo "frequency(0)=2400000000" ;;\n'
                    '  "measure_clock v3d") echo "frequency(0)=800000000" ;;\n'
                    '  "get_config arm_freq") echo "arm_freq=2400" ;;\n'
                    '  "get_config v3d_freq") echo "v3d_freq=800" ;;\n'
                    '  *) exit 1 ;;\n'
                    "esac\n"
                )
            os.chmod(fake_vc, os.stat(fake_vc).st_mode | stat.S_IXUSR)

            # Az ellenőrzéshez egy másolatot futtatunk, ahol a VC a fake_vc-re mutat
            with open(helper, encoding="utf-8") as f:
                script_txt = f.read()
            patched = script_txt.replace(
                "VC=/usr/bin/vcgencmd",
                f'VC="{_helpers.posix(fake_vc)}"',
            )
            self.assertNotEqual(patched, script_txt)
            tmp_helper = os.path.join(td, "helper")
            with open(tmp_helper, "w", encoding="utf-8", newline="\n") as f:
                f.write(patched)
            os.chmod(tmp_helper, 0o755)

            run = [_helpers.find_bash(), _helpers.posix(tmp_helper)]
            r_poll = subprocess.run([*run, "vcgencmd", "poll"], capture_output=True, text=True, timeout=5)
            self.assertEqual(r_poll.returncode, 0, r_poll.stderr)
            self.assertIn("EXT5V_V volt(24)=5.1200V", r_poll.stdout)
            self.assertIn("throttled=0x0", r_poll.stdout)
            self.assertIn("arm_frequency(0)=2400000000", r_poll.stdout)
            self.assertIn("v3d_frequency(0)=800000000", r_poll.stdout)
            self.assertNotIn("arm_freq=", r_poll.stdout)

            r_init = subprocess.run([*run, "vcgencmd", "poll_init"], capture_output=True, text=True, timeout=5)
            self.assertEqual(r_init.returncode, 0, r_init.stderr)
            self.assertIn("arm_freq=2400", r_init.stdout)
            self.assertIn("v3d_freq=800", r_init.stdout)

            r_bad = subprocess.run([*run, "vcgencmd", "poll_bad"], capture_output=True, text=True, timeout=5)
            self.assertEqual(r_bad.returncode, 64)

    def test_launcher_poll_power_batches_and_throttles_on_home(self):
        launcher_p = os.path.join(SRC, "launcher.py")
        with open(launcher_p, encoding="utf-8") as f:
            txt = f.read()
        # A test-root-safety.sh 3.8 ellenőrzései megmaradtak
        self.assertIn('VCG_ROOT = f"sudo -n {ROOT_HELPER} vcgencmd"', txt)
        self.assertIn("V='{VCG_ROOT}'", txt)

        calls = []
        fake_now = [100.0]

        def fake_run_async(cmd, cb, timeout):
            calls.append(cmd)

        ns = {
            "read_int": lambda _p: 45000,
            "fan_is_manual": lambda cfg=None: isinstance((cfg or {}).get("fan"), int),
            "FAN_SAFE_TEMP": 80,
            "LOW_VOLT": 4.80,
            "ROOT_HELPER": "/opt/pi5-touch-home/pi5-touch-home-root",
            "VCG_ROOT": "sudo -n /opt/pi5-touch-home/pi5-touch-home-root vcgencmd",
            "run_async": fake_run_async,
            "time": types.SimpleNamespace(monotonic=lambda: fake_now[0]),
        }
        poll_power = _extract_method(launcher_p, "Launcher", "_poll_power", ns)

        every = next(ast.literal_eval(n.value) for n in ast.walk(ast.parse(txt))
                     if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "HOME_POWER_POLL_S")
        self.assertGreaterEqual(every, 60.0)
        fan = []
        fake_self = types.SimpleNamespace(
            HOME_POWER_POLL_S=every,
            stack=types.SimpleNamespace(get_visible_child_name=lambda: "home"),
            cfg={},
            _last_power_poll=0.0,
            _power_low=False,
            _fan_busy=False,
            _fan_cur=None,
            _fan_queued=None,
            _fan_auto_fails=0,
            _fan_auto_retry_at=0.0,
            _vcg_prefix="sudo -n /opt/pi5-touch-home/pi5-touch-home-root vcgencmd",
            _clk_static_cfg=None,
            _fan_set=lambda *a, **_kw: fan.append(a),
        )
        # Első futás: azonnal lefut egyetlen kötegelt sudo hívással
        poll_power(fake_self)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], ["sudo", "-n", "/opt/pi5-touch-home/pi5-touch-home-root", "vcgencmd", "poll"])

        # Jó tápnál home-on a következő mérésig minden 5 mp-es ütem kimarad
        for at in range(5, int(every), 5):
            fake_now[0] = 100.0 + at
            poll_power(fake_self)
        self.assertEqual(len(calls), 1)
        fake_now[0] = 101.0 + every
        poll_power(fake_self)
        self.assertEqual(len(calls), 2)

        # Alacsony tápnál 5 mp múlva is azonnal lefut
        fake_self._power_low = True
        fake_now[0] += 5.0
        poll_power(fake_self)
        self.assertEqual(len(calls), 3)

        # Takart Kezdőlapnál (ott csak a kézi ventilátorfokozat hőfokőre jár) sem mér sűrűbben, de a forró gépet lehűti
        fake_self._power_low, fake_self.cfg = False, {"fan": 1}
        for _ in range(3):
            fake_now[0] += 5.0
            poll_power(fake_self)
        self.assertEqual((len(calls), fan), (3, []))
        ns["read_int"] = lambda _p: 81000
        _extract_method(launcher_p, "Launcher", "_poll_power", ns)(fake_self)
        self.assertEqual([f[0] for f in fan], ["auto"])
        self.assertEqual(len(calls), 3)


class TestRound6KO6KeyclickIdle(unittest.TestCase):
    """KO6: ClickMixer idle állapotban Condition.wait()-en alszik (0 ébredés), daemon sink poll >= 60 mp."""

    def test_click_mixer_does_not_busy_spin_when_idle(self):
        checks = []
        orig_need = pth_keyclick.ClickMixer._need_locked

        def counted_need(self_m, now_t):
            checks.append(now_t)
            return orig_need(self_m, now_t)

        with mock.patch.object(pth_keyclick, "get_default_sink", return_value="dummy"), \
             mock.patch.object(pth_keyclick.ClickMixer, "_need_locked", counted_need):
            mixer = pth_keyclick.ClickMixer(keep_open_idle=0.5, forced_sink="dummy")
            try:
                time.sleep(0.18)
                # Induláskor max 2-3 ellenőrzés, aztán blokkoló wait (nem 6+ mint 30ms pollingnál)
                self.assertLessEqual(len(checks), 3)
            finally:
                mixer.close()
        self.assertFalse(mixer._thread.is_alive())

    def test_daemon_fallback_sink_poll_interval(self):
        self.assertGreaterEqual(pth_keyclick.SINK_FALLBACK_POLL_S, 60.0)


class TestRound6KO7DoShutdown(unittest.TestCase):
    """KO7: Launcher.do_shutdown minden háttér-erőforrást és alfolyamatot leállít."""

    def test_do_shutdown_cleans_up_all_components(self):
        launcher_p = os.path.join(SRC, "launcher.py")
        events = []

        class FakeProc:
            def __init__(self, name):
                self.name = name
                self._alive = True

            def poll(self):
                return None if self._alive else 0

            def terminate(self):
                events.append(f"{self.name}.terminate")
                self._alive = False

            def wait(self, timeout=None):
                events.append(f"{self.name}.wait")
                return 0

            def kill(self):
                events.append(f"{self.name}.kill")

        fake_gtk_app = types.SimpleNamespace(do_shutdown=lambda _s: events.append("gtk.do_shutdown"))
        ns = {
            "Gtk": types.SimpleNamespace(Application=fake_gtk_app),
            "subprocess": subprocess,
        }
        do_shutdown = _extract_method(launcher_p, "Launcher", "do_shutdown", ns)

        fake_self = types.SimpleNamespace(
            audio_monitor=types.SimpleNamespace(stop=lambda timeout=0.5: events.append("audio.stop")),
            android_sleep=types.SimpleNamespace(stop=lambda timeout=0.5: events.append("android_sleep.stop")),
            mpris=types.SimpleNamespace(stop=lambda: events.append("mpris.stop")),
            fullscreen_edge=types.SimpleNamespace(stop=lambda: events.append("fs_edge.stop")),
            brightness_ctl=types.SimpleNamespace(
                gamma=types.SimpleNamespace(close=lambda: events.append("gamma.close"))
            ),
            vol_popover=types.SimpleNamespace(
                throttler=types.SimpleNamespace(cancel=lambda: events.append("vol.cancel")),
                runner=types.SimpleNamespace(stop=lambda timeout=0.5: events.append("vol.stop")),
            ),
            quick_settings=types.SimpleNamespace(
                throttler=types.SimpleNamespace(cancel=lambda: events.append("qs.cancel")),
                runner=types.SimpleNamespace(stop=lambda timeout=0.5: events.append("qs.stop")),
            ),
            _trial_stop_load=lambda: events.append("load.stop"),
            alarm_proc=FakeProc("alarm"),
            settings_frame=types.SimpleNamespace(_clean_proc=FakeProc("clean")),
        )
        do_shutdown(fake_self)

        for expected in (
            "audio.stop",
            "android_sleep.stop",
            "mpris.stop",
            "fs_edge.stop",
            "gamma.close",
            "vol.cancel",
            "vol.stop",
            "qs.cancel",
            "qs.stop",
            "load.stop",
            "alarm.terminate",
            "alarm.wait",
            "clean.terminate",
            "gtk.do_shutdown",
        ):
            self.assertIn(expected, events)
        self.assertIsNone(fake_self.alarm_proc)

    def test_fullscreen_edge_stop_clears_watch_and_closes_cli(self):
        closed = []
        removed = []
        watch = pth_fullscreen_edge.FullscreenEdgeWatch.__new__(pth_fullscreen_edge.FullscreenEdgeWatch)
        watch._watch_id = 42
        watch._cli = types.SimpleNamespace(close_conn=lambda: closed.append(True))
        watch._monitor = None
        watch._want = watch.strips = {}
        watch._supported = False
        with mock.patch.object(
            pth_fullscreen_edge,
            "GLib",
            types.SimpleNamespace(source_remove=lambda wid: removed.append(wid)),
        ):
            watch.stop()
        self.assertEqual(removed, [42])
        self.assertEqual(closed, [True])
        self.assertEqual(watch._watch_id, 0)
        self.assertIsNone(watch._cli)


class TestRound6KO18AudioDebounce(unittest.TestCase):
    """KO18: AudioMonitor egy burst eseménysorozatból egyetlen _check_transitions hívást csinál."""

    def test_burst_pactl_events_coalesced_to_single_check(self):
        r_fd, w_fd = os.pipe()
        r_file = os.fdopen(r_fd, "r", encoding="utf-8", buffering=1)
        w_file = os.fdopen(w_fd, "w", encoding="utf-8", buffering=1)

        class FakePopen:
            def __init__(self, *_a, **_kw):
                self.stdout = r_file
                self._dead = False

            def poll(self):
                return 0 if self._dead else None

            def terminate(self):
                self._dead = True
                try:
                    w_file.close()
                except OSError:
                    pass

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.terminate()

        state_calls = []

        def fake_state():
            state_calls.append(time.monotonic())
            return {"sinks": [], "hdmi_sink": "hdmi", "bt_sink": None, "default": "hdmi"}

        with mock.patch.object(pth_audio, "get_audio_state", side_effect=fake_state), \
             mock.patch.object(pth_audio.pth_stream_volume, "restore"), \
             mock.patch.object(pth_audio.subprocess, "Popen", FakePopen):
            mon = pth_audio.AudioMonitor(lambda: False, debounce_s=0.06, max_wait_s=0.3)
            try:
                # Kezdeti állapot lekérése után küldünk 15 gyors eseményt
                time.sleep(0.05)
                init_calls = len(state_calls)
                for i in range(15):
                    w_file.write(f"Event 'change' on sink #{i}\n")
                w_file.flush()
                time.sleep(0.22)
                burst_calls = len(state_calls) - init_calls
                self.assertEqual(burst_calls, 1)
            finally:
                mon.stop(timeout=1.5)
                try:
                    w_file.close()
                except OSError:
                    pass


class TestRound6KO20CleanLockWait(unittest.TestCase):
    """KO20: settings_frame.start_clean_lock nem használ GLib.child_watch_add-ot, Popen.wait()-tel vár."""

    def test_no_child_watch_add_and_reaps_clean_proc(self):
        sf_path = os.path.join(SRC, "settings_frame.py")
        with open(sf_path, encoding="utf-8") as f:
            txt = f.read()
        self.assertNotIn("child_watch_add", txt)

        idle_calls = []
        done_evt = threading.Event()

        def fake_idle_add(fn, *args):
            idle_calls.append((fn, args))
            fn(*args)
            done_evt.set()
            return 1

        ns = {
            "__file__": sf_path,
            "os": os,
            "time": time,
            "threading": threading,
            "CLEAN_SECONDS": 20,
            "pth_theme": types.SimpleNamespace(DEFAULT_ACCENT="teal"),
            "_note_clean_lock": lambda _frame: None,
            "GLib": types.SimpleNamespace(idle_add=fake_idle_add),
        }
        start_clean = _extract_method(sf_path, "SettingsFrame", "start_clean_lock", ns)
        on_done = _extract_method(sf_path, "SettingsFrame", "_on_clean_proc_done", ns)

        toasts = []
        fallback = []
        fake_self = types.SimpleNamespace(
            m=types.SimpleNamespace(SETTINGS={}, UI_SCALE=0.6667),
            theme="dark",
            _clean_proc=None,
            app=types.SimpleNamespace(
                stack=types.SimpleNamespace(get_visible_child_name=lambda: "home"),
                show_toast=lambda msg, ico: toasts.append((msg, ico)),
            ),
            disp_page=types.SimpleNamespace(set_status=lambda _s: None),
            _start_clean_page_fallback=lambda: fallback.append(True),
        )
        fake_self._on_clean_proc_done = types.MethodType(on_done, fake_self)

        # Valódi gyors folyamat (rc=1) -> gyors hiba fallback
        real_popen = subprocess.Popen

        class FastFailPopen:
            def __init__(self, cmd, **kw):
                self._p = real_popen([sys.executable, "-c", "import sys; sys.exit(1)"])

            def wait(self):
                return self._p.wait()

            def poll(self):
                return self._p.poll()

        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch.object(subprocess, "Popen", FastFailPopen):
            os.environ.pop("PTH_TEST_CLEAN_PAGE", None)
            start_clean(fake_self)
            self.assertTrue(done_evt.wait(timeout=3.0))
        self.assertEqual(len(fallback), 1)
        self.assertIsNone(fake_self._clean_proc)


class TestRound6A3FullscreenBackoff(unittest.TestCase):
    """A3: fullscreen_watch.stream.start() sikertelenségnél exponenciális backoff."""

    def test_next_retry_delay_schedule(self):
        self.assertEqual(pth_fullscreen_watch.next_retry_delay(1), 1.0)
        self.assertEqual(pth_fullscreen_watch.next_retry_delay(2), 2.0)
        self.assertEqual(pth_fullscreen_watch.next_retry_delay(3), 5.0)
        self.assertEqual(pth_fullscreen_watch.next_retry_delay(4), 15.0)
        self.assertEqual(pth_fullscreen_watch.next_retry_delay(5), 30.0)
        self.assertEqual(pth_fullscreen_watch.next_retry_delay(99), 30.0)


class TestRound6A4LogRotationAndAutostartBackoff(unittest.TestCase):
    """A4: naplórotáció (display.log, android-net.log, session.log) és autostart backoff."""

    def test_display_log_rotates_over_limit(self):
        with tempfile.TemporaryDirectory() as td:
            log_p = os.path.join(td, "display.log")
            with open(log_p, "wb") as f:
                f.write(b"x" * 200)
            with mock.patch.object(pth_display, "LOG", log_p), \
                 mock.patch.object(pth_display, "LOG_MAX_BYTES", 100):
                pth_display.log("friss sor")
            self.assertTrue(os.path.isfile(log_p + ".1"))
            with open(log_p, encoding="utf-8") as f:
                self.assertIn("friss sor", f.read())

    def test_android_net_log_rotates_over_limit(self):
        with tempfile.TemporaryDirectory() as td:
            log_p = os.path.join(td, ".cache", "pi5-touch-home", "android-net.log")
            os.makedirs(os.path.dirname(log_p), exist_ok=True)
            with open(log_p, "wb") as f:
                f.write(b"y" * 200)
            with mock.patch.object(pth_android, "NET_LOG_MAX_BYTES", 100):
                pth_android._log_net_heal("uj uzenet", home_dir=td)
            self.assertTrue(os.path.isfile(log_p + ".1"))
            with open(log_p, encoding="utf-8") as f:
                self.assertIn("uj uzenet", f.read())

    def test_config_sh_has_session_log_rotation_and_autostart_backoff(self):
        cfg_p = os.path.join(ROOT, "config.sh")
        with open(cfg_p, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn('session.log.1', txt)
        self.assertIn('1048576', txt)
        self.assertIn('[ $d -gt 60 ] && d=60', txt)


class TestRound6A5YouTubeInject(unittest.TestCase):
    """A5: src/yt-ext/inject.js nem használ 3 mp-es setInterval pollingot."""

    def test_inject_js_event_driven_no_set_interval(self):
        js_p = os.path.join(SRC, "yt-ext", "inject.js")
        with open(js_p, encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("setInterval", js)
        self.assertIn("MutationObserver", js)
        self.assertIn("onStateChange", js)
        self.assertIn("yt-navigate-finish", js)


class TestCheckWaydroidBooting(unittest.TestCase):
    """pi5-touch-home-check: booting állapotban info sor, nem HIBA."""

    @unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")
    def test_check_script_treats_waydroid_booting_as_info(self):
        bash = _helpers.find_bash()
        chk_p = os.path.join(SRC, "pi5-touch-home-check")
        with open(chk_p, encoding="utf-8") as f:
            chk_src = f.read()
        start = chk_src.index("wd_net_once()")
        end = chk_src.index("esac", start) + 4
        snippet = chk_src[start:end]
        with tempfile.TemporaryDirectory() as td:
            app_dir = os.path.join(td, "app")
            os.makedirs(app_dir)
            helper = os.path.join(app_dir, "pi5-touch-home-root")
            with open(helper, "w", encoding="utf-8", newline="\n") as f:
                f.write("#!/bin/sh\necho booting\nexit 1\n")
            os.chmod(helper, 0o755)
            script = (
                f"APP='{_helpers.posix(app_dir)}'\n"
                "BRIEF=1\n"
                "ERRS=0\n"
                "id() { echo 1000; }\n"
                'sudo() { shift; "$@"; }\n'
                'ok() { echo "OK: $*"; }\n'
                'info() { echo "INFO: $*"; }\n'
                'err() { ERRS=$((ERRS + 1)); echo "ERR: $*"; }\n'
                + snippet + "\n"
                + 'echo "ERRS=$ERRS"\n'
            )
            r = subprocess.run([bash, "-c", script], capture_output=True, text=True, encoding="utf-8", check=True)
            self.assertIn("INFO: Android még indul", r.stdout)
            self.assertIn("ERRS=0", r.stdout)


if __name__ == "__main__":
    unittest.main()
