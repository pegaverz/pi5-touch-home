"""50. kör: ventilátor kézi mód (thermal_zone0/mode), passzív csúszka és biztonsági visszaállás."""
import ast
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

import _fake_gtk
import _helpers

SRC = _helpers.SRC
ROOT = os.path.dirname(SRC)
needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


def _load_top_funcs(filename, names, extra_globals=None):
    path = os.path.join(SRC, filename)
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), path)
    ns = {"os": os, "glob": __import__("glob")}
    if extra_globals:
        ns.update(extra_globals)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            mod = ast.Module(body=[node], type_ignores=[])
            exec(compile(mod, path, "exec"), ns)  # noqa: S102  # saját forrásfájl tesztelése
    return ns


class TestFanStateDetection(unittest.TestCase):
    def _make(self, tmp):
        def read_text(p):
            try:
                with open(p, encoding="utf-8") as f:
                    return f.read().strip()
            except OSError:
                return None

        def read_int(p):
            t = read_text(p)
            try:
                return int(t) if t is not None else None
            except ValueError:
                return None

        hw = os.path.join(tmp, "hwmon")
        tz = os.path.join(tmp, "tz")
        os.makedirs(hw, exist_ok=True)
        os.makedirs(tz, exist_ok=True)
        ns = _load_top_funcs(
            "launcher.py",
            {"fan_state"},
            {
                "THERMAL": tz,
                "read_text": read_text,
                "read_int": read_int,
                "fan_hwmon": lambda: hw if os.path.exists(os.path.join(hw, "pwm1")) else None,
            },
        )
        return hw, tz, ns["fan_state"]

    def test_detects_manual_from_mode_not_policy(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_DEMO_FAN", None)
            hw, tz, fan_state = self._make(tmp)
            # Hiányzó ventilátor
            self.assertEqual(fan_state(), (False, False, None, None))

            with open(os.path.join(hw, "pwm1"), "w", encoding="utf-8") as f:
                f.write("125\n")
            with open(os.path.join(hw, "fan1_input"), "w", encoding="utf-8") as f:
                f.write("4100\n")
            with open(os.path.join(tz, "policy"), "w", encoding="utf-8") as f:
                f.write("step_wise\n")
            with open(os.path.join(tz, "mode"), "w", encoding="utf-8") as f:
                f.write("enabled\n")
            self.assertEqual(fan_state(), (True, False, 49, 4100))

            with open(os.path.join(tz, "mode"), "w", encoding="utf-8") as f:
                f.write("disabled\n")
            self.assertEqual(fan_state(), (True, True, 49, 4100))

    def test_demo_fan_auto_percentage(self):
        with tempfile.TemporaryDirectory() as tmp:
            _hw, _tz, fan_state = self._make(tmp)
            with mock.patch.dict(os.environ, {"PTH_DEMO_FAN": "auto:49"}):
                has, manual, pct, rpm = fan_state()
                self.assertTrue(has)
                self.assertFalse(manual)
                self.assertEqual(pct, 49)
                self.assertGreater(rpm, 0)


class TestFanSliderAutoAndManual(unittest.TestCase):
    def setUp(self):
        ctx = _fake_gtk.loaded("settings_system", "ds", "settings", "event_log")
        self.loop, self.mods = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.fan_calls = []
        self.state = (True, False, 49, 3900)
        self.cfg = {}
        app = types.SimpleNamespace(
            cfg=self.cfg,
            load_error_msg=None,
            updates_panel=mock.MagicMock(),
            stack=types.SimpleNamespace(get_visible_child_name=lambda: "settings"),
            power_info=(4.88, 0),
            _fan_set=lambda key, msg=None: self.fan_calls.append((key, msg)),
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
            version_text=lambda: "0.7.0 (teszt)",
            fan_state=lambda: self.state,
            num=lambda v, d=2: f"{v:.{d}f}",
        )
        frame = types.SimpleNamespace(app=app, m=m, current="rendszer", push=lambda *_a: None)
        with mock.patch.object(self.mods["settings"], "detect_power_supply", return_value="non_official"):
            self.cat = self.mods["settings_system"].SystemCategory(frame)

    def test_auto_mode_shows_unrounded_passive_slider_and_blocks_drag(self):
        self.cat.fan_show()
        sl = self.cat.fan_cell.slider
        self.assertTrue(sl.passive)
        self.assertEqual(sl._value_text(), "49%")
        self.assertEqual(sl.sub, "")
        self.assertFalse(sl._props.get("can_target", True))
        # Koppintás / húzás passzív módban nem változtat semmit
        sl._tap(None, 1, 200, 10)
        sl._drag(types.SimpleNamespace(set_state=lambda *_: None, get_start_point=lambda: (True, 10, 10)), 150, 0)
        self.assertIsNone(self.cat._fan_pending)
        self.assertEqual(sl._value_text(), "49%")
        # Automatikusból kézire kapcsolva a mostani fordulathoz legközelebbi fokozatról indul, nem ugrik fel
        self.cat._fan_auto(False)
        self.assertEqual(self.fan_calls[-1][0], 40)
        self.assertEqual(sl.value, 40)

    def test_manual_starts_near_the_present_speed(self):
        step = self.mods["settings_system"].nearest_step
        steps = [20, 40, 60, 80, 100]
        self.assertEqual([step(p, steps) for p in (0, 29, 30, 31, 50, 71, 100)], [20, 20, 20, 40, 40, 80, 100])
        for now, want in ((0, 20), (29, 20), (75, 80), (100, 100)):
            self.state, self.cfg["fan"] = (True, False, now, 0), 60       # a legutóbbi kézi érték nem számít
            self.cat._fan_auto(False)
            self.assertEqual(self.fan_calls[-1][0], want)

    def test_manual_mode_uses_20_steps_and_active_fill(self):
        self.state = (True, True, 80, 5200)
        self.cfg["fan"] = 80
        self.cat.fan_show()
        sl = self.cat.fan_cell.slider
        self.assertFalse(sl.passive)
        self.assertEqual(sl.value, 80)
        self.assertEqual(sl._value_text(), "80%")
        self.assertEqual(sl.sub, "Kézi mód")
        self.assertTrue(sl._props.get("can_target", True))

    def test_missing_fan_disables_controls(self):
        self.state = (False, False, None, None)
        self.cat.fan_show()
        self.assertFalse(self.cat.fan_auto.widget._props.get("sensitive", True))
        self.assertFalse(self.cat.fan_cell.widget._props.get("sensitive", True))


class TestFanSafetyGuards(unittest.TestCase):
    def test_systemd_unit_and_uninstall_restore_fan_auto(self):
        with open(os.path.join(ROOT, "config.sh"), encoding="utf-8") as f:
            cfg_txt = f.read()
        self.assertIn(
            "ExecStopPost=-/usr/bin/sudo -n /opt/pi5-touch-home/pi5-touch-home-root fan auto",
            cfg_txt,
        )
        with open(os.path.join(SRC, "pi5-touch-home-uninstall"), encoding="utf-8") as f:
            un_txt = f.read()
        self.assertNotIn("pi5-touch-home-fan-policy", un_txt)
        stop_i = un_txt.index('pkill -u "$U" -f "$APP/"')
        fan_i = un_txt.index('"$APP/pi5-touch-home-root" fan auto')
        rm_app_i = un_txt.index('rm -rf "$APP"')
        self.assertLess(stop_i, fan_i)
        self.assertLess(fan_i, rm_app_i)

    def test_safe_mode_restore_fan_auto_calls_helper(self):
        import safe_mode

        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "calls.log")
            fake = os.path.join(tmp, "fake-root")
            with open(fake, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"#!/bin/sh\necho \"$*\" >> \"{_helpers.posix(log)}\"\n")
            os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
            if os.name == "posix":
                self.assertTrue(safe_mode.restore_fan_auto(helper=fake))
                with open(log, encoding="utf-8") as f:
                    self.assertEqual(f.read().strip(), "fan auto")
            else:
                with mock.patch("subprocess.run") as mrun:
                    self.assertTrue(safe_mode.restore_fan_auto(helper=fake))
                    mrun.assert_called_once()
                    self.assertEqual(mrun.call_args[0][0], [fake, "fan", "auto"])

    @needs_bash
    def test_watchdog_calls_fan_auto_on_crash_and_safe_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "fan.log")
            fake_root = os.path.join(tmp, "fake-root")
            with open(fake_root, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"#!/bin/sh\necho \"$*\" >> \"{_helpers.posix(log)}\"\n")
            os.chmod(fake_root, os.stat(fake_root).st_mode | stat.S_IXUSR)
            fail_py = os.path.join(tmp, "fail.py")
            with open(fail_py, "w", encoding="utf-8") as f:
                f.write("import sys; sys.exit(1)\n")
            safe_py = os.path.join(tmp, "safe.py")
            with open(safe_py, "w", encoding="utf-8") as f:
                f.write("import sys; sys.exit(42)\n")
            env = dict(
                os.environ,
                HOME=tmp,
                XDG_CACHE_HOME=os.path.join(tmp, "cache"),
                PYTHON=sys.executable,
                PTH_LAUNCHER_SCRIPT=fail_py,
                PTH_SAFE_MODE_SCRIPT=safe_py,
                PTH_ROOT_HELPER=_helpers.posix(fake_root),
                PTH_WATCHDOG_NO_WAYLAND="1",
                PTH_WATCHDOG_MAX_FAILS="1",
            )
            env.pop("PTH_TEST", None)
            bash = _helpers.find_bash()
            wd = _helpers.posix(os.path.join(SRC, "launcher-watchdog.sh"))
            # 1. futás: launcher összeomlik -> fan auto
            subprocess.run([bash, wd, "--once"], env=env, capture_output=True, timeout=30, check=False)
            # 2. futás: biztonságos mód indul -> fan auto
            subprocess.run([bash, wd, "--once"], env=env, capture_output=True, timeout=30, check=False)
            with open(log, encoding="utf-8") as f:
                lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
            self.assertEqual(lines, ["fan auto", "fan auto"])


if __name__ == "__main__":
    unittest.main()
