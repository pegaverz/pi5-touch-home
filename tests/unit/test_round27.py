"""27. kör: elhalványuló kijelző leállításkor, indulás 50%-on, leállási szolgáltatás."""
import os
import re
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

import _helpers
import display_brightness as db

POSIX = os.name == "posix"


def _read(*rel):
    with open(os.path.join(_helpers.REPO, *rel), encoding="utf-8") as f:
        return f.read()


class Bench:
    """Valódi vezérlő és elhalványító, kézzel léptetett időzítővel; `hw`: a monitornak küldött értékek."""

    def __init__(self, brightness, method="ddc"):
        self.cfg = {"display": {"brightness": brightness}}
        with mock.patch.dict(os.environ, {"PTH_TEST": "1", "PTH_DEMO_BRIGHT_METHOD": method, "XDG_RUNTIME_DIR": tempfile.gettempdir()}):
            self.ctl = db.BrightnessController(self.cfg)
        self.hw, self.cover, self.timers, self.saves = [], [], {}, []
        self.ctl._apply_ddc_async = self.hw.append
        self.dimmer = db.ShutdownDim(lambda: self.ctl, self.cover.append, self._add, self.timers.pop)
        self._next = 0

    def _add(self, _ms, fn):
        self._next += 1
        self.timers[self._next] = fn
        return self._next

    def tick(self, n=99):
        while self.timers and n:
            n -= 1
            for tid, fn in list(self.timers.items()):
                if not fn():
                    del self.timers[tid]


class TestShutdownDim(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(db.pth_settings, "save", side_effect=lambda *_a: self.fail("mentés a beállításokba"))
        p.start()
        self.addCleanup(p.stop)

    def test_dim_and_exact_restore(self):
        b = Bench(100)
        b.dimmer.dim()
        b.tick()
        self.assertEqual(b.hw, [db.ui_to_hw_pct(v) for v in (81, 62, 44, 25)])
        self.assertEqual((b.ctl.brightness, b.cfg["display"]["brightness"]), (100, 100))
        b.hw.clear()
        b.dimmer.restore()
        b.tick()
        self.assertEqual(b.hw[-1], db.ui_to_hw_pct(100))
        self.assertEqual(b.hw, sorted(b.hw))
        self.assertIsNone(b.ctl.temporary)
        self.assertEqual(b.cover, [True, False])

    def test_no_animation_is_one_switch(self):
        b = Bench(73)
        b.dimmer.dim(animate=False)
        b.dimmer.restore(animate=False)
        self.assertEqual(b.hw, [db.ui_to_hw_pct(25), db.ui_to_hw_pct(73)])
        self.assertFalse(b.timers)

    def test_low_brightness_and_unsupported_stay(self):
        for b in (Bench(25), Bench(10), Bench(100, method="")):
            b.dimmer.dim()
            b.dimmer.restore()
            self.assertEqual((b.hw, b.cover, b.timers), ([], [], {}))

    def test_cancel_midway_and_second_button(self):
        b = Bench(100)
        b.dimmer.dim()
        b.tick(1)
        b.dimmer.dim()                      # a másik gomb megerősítése: nem indul elölről
        self.assertEqual(len(b.timers), 1)
        b.dimmer.restore()
        self.assertLessEqual(len(b.timers), 1)
        b.tick()
        self.assertEqual(b.hw[-1], db.ui_to_hw_pct(100))
        self.assertGreaterEqual(min(b.hw), db.ui_to_hw_pct(62))

    def test_step_interval_is_above_ddc_limit(self):
        self.assertGreater(db.DIM_STEP_MS / 1000.0, db.DDC_MIN_INTERVAL_S)


class TestBootBrightness(unittest.TestCase):
    def _start(self, saved, new_boot):
        b = Bench(saved)
        with mock.patch.object(db.pth_settings, "save") as save:
            b.ctl.start(new_boot)
        return b.ctl.brightness, b.cfg["display"]["brightness"], b.hw, save.call_count

    def test_boot_caps_at_50(self):
        self.assertEqual(self._start(100, True), (50, 50, [db.ui_to_hw_pct(50)], 1))
        self.assertEqual(self._start(30, True), (30, 30, [db.ui_to_hw_pct(30)], 0))

    def test_launcher_restart_keeps_saved(self):
        self.assertEqual(self._start(100, False), (100, 100, [db.ui_to_hw_pct(100)], 0))


class TestShutdownService(unittest.TestCase):
    def test_unit_and_installers(self):
        cfg = _read("config.sh")
        unit = re.search(r"cat > /etc/systemd/system/pi5-touch-home-display-dim\.service <<'EOF'\n(.*?)\nEOF\n", cfg, re.S).group(1)
        for line in ("RemainAfterExit=yes", "TimeoutStopSec=3", "KillSignal=SIGKILL", "RequiresMountsFor=/opt",
                     "ExecStop=-/opt/pi5-touch-home/pi5-touch-home-root display-dim"):
            self.assertIn(line, unit.splitlines())
        # Alapértelmezett függőségekkel áll le a fájlrendszerek leválasztása előtt
        self.assertNotIn("DefaultDependencies", unit)
        self.assertIn("systemctl enable --now pi5-touch-home-display-dim.service", cfg)
        self.assertIn("pi5-touch-home-display-dim.service", _read("src", "pi5-touch-home-check"))

    def test_uninstall_does_not_dim(self):
        txt = _read("src", "pi5-touch-home-uninstall")
        rm = txt.index("/etc/systemd/system/pi5-touch-home-display-dim.service")
        reload_ = txt.index("systemctl daemon-reload", rm)
        self.assertLess(reload_, txt.index("systemctl stop pi5-touch-home-display-dim.service"))
        self.assertNotIn("disable --now pi5-touch-home-display-dim", txt)

    @unittest.skipUnless(POSIX, "hamis ddcutil csak Linuxon")
    def test_root_helper(self):
        """(a monitor válasza, várt írás) – a root segéd valódi ágával."""
        body = re.search(r"^display-dim\)\n(.*?)^    ;;$", _read("src", "pi5-touch-home-root"), re.S | re.M).group(1)
        want = f"setvcp 10 {db.ui_to_hw_pct(db.SHUTDOWN_BRIGHTNESS)}"
        cases = (('echo "VCP 10 C 100 100"', [want]), ('echo "VCP 10 C 29 100"', []), ('echo "VCP 10 C 12 100"', []),
                 ("exit 1", [want]), ("exec sleep 9", [want]))
        for answer, writes in cases:
            with self.subTest(answer), tempfile.TemporaryDirectory() as d:
                tool = os.path.join(d, "ddcutil")
                with open(tool, "w", encoding="utf-8") as f:
                    f.write(f'#!/bin/bash\necho "$*" >> "{d}/calls"\n{answer}\n')
                os.chmod(tool, os.stat(tool).st_mode | stat.S_IXUSR)
                r = subprocess.run(["bash", "-uc", "set -- display-dim\n" + body], capture_output=True, text=True, timeout=2.9,
                                   env=dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"]))
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
                with open(os.path.join(d, "calls"), encoding="utf-8") as f:
                    self.assertEqual([c for c in f.read().splitlines() if c.startswith("setvcp")], writes)


if __name__ == "__main__":
    unittest.main()
