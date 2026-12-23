"""20/C: képernyőkép, Szemkímélő fény a monitor színerősítésével, csempesorok."""
import datetime
import os
import tempfile
import types
import unittest
from unittest import mock

import _helpers

import display_brightness as db
import screenshot
import settings

NOW = datetime.datetime(2026, 12, 22, 17, 5, 9)  # noqa: DTZ001


class TestScreenshotFile(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = os.path.join(t.name, "Képernyőkép")

    def run_ok(self, cmd, **_k):
        with open(cmd[-1], "wb") as f:
            f.write(b"png")
        return types.SimpleNamespace(returncode=0)

    def test_dated_name_and_no_overwrite(self):
        a = screenshot.take(self.dir, NOW, run=self.run_ok)
        b = screenshot.take(self.dir, NOW, run=self.run_ok)
        self.assertEqual(sorted(os.listdir(self.dir)), ["Képernyőkép 2026-12-22 17-05-09 (2).png",
                                                        "Képernyőkép 2026-12-22 17-05-09.png"])
        self.assertNotEqual(a, b)
        with mock.patch.dict(os.environ, {"HOME": "/h", "USERPROFILE": "/h"}):
            self.assertEqual(screenshot.folder().replace(os.sep, "/"), "/h/Könyvtár/Képek/Képernyőkép")

    def test_failure_leaves_nothing(self):
        def half(cmd, **_k):
            self.run_ok(cmd)
            return types.SimpleNamespace(returncode=1)

        def missing(cmd, **_k):
            raise FileNotFoundError("grim")
        for run in (half, missing):
            self.assertIsNone(screenshot.take(self.dir, NOW, run=run))
            self.assertEqual(os.listdir(self.dir), [])


class TestScreenshotFlow(unittest.TestCase):
    """A launcher valódi menete: előbb eltűnik a panel, csak utána készül a kép."""

    now, osk = 0.0, None

    def _start(self, osk_before=False):
        from test_round5_threading import _load_class_methods
        timers, order, opened = [], [], []
        glib = types.SimpleNamespace(timeout_add=lambda ms, fn: timers.append((ms, fn)),
                                     idle_add=lambda fn, *a: fn(*a))
        thread = types.SimpleNamespace(Thread=lambda target, daemon: types.SimpleNamespace(start=target))
        meth = _load_class_methods("launcher.py", "Launcher", ["take_screenshot", "_open_file"], extra_globals={
            "GLib": glib, "threading": thread, "SHOT_SETTLE_MS": 300,
            "SHOT_OSK_SETTLE_MS": 700, "SHOT_OSK_WAIT_S": 2.0, "time": types.SimpleNamespace(monotonic=lambda: self.now),
            "pth_osk": types.SimpleNamespace(read_osk_shown_state=lambda: self.osk),
            "pth_screenshot": types.SimpleNamespace(take=lambda: order.append("grim") or "/k/a.png"),
            "pth_settings": types.SimpleNamespace(spawn_app=opened.append),
            "pth_event_log": mock.MagicMock()})
        app = types.SimpleNamespace(
            toast=types.SimpleNamespace(hide=lambda immediate: order.append("toast el")),
            quick_settings=types.SimpleNamespace(osk_before=osk_before,
                                                 win=types.SimpleNamespace(get_visible=lambda: self.vis)),
            show_toast=lambda msg, icon, on_tap=None: order.append((msg, on_tap)))
        app._open_file = lambda p: meth["_open_file"](app, p)
        self.vis = True
        return app, meth, timers, order, opened

    def test_waits_for_the_keyboard_that_was_open_before(self):
        app, meth, timers, _order, _opened = self._start(osk_before=True)
        meth["take_screenshot"](app)
        self.vis, self.osk = False, False
        self.assertTrue(timers[0][1](), "a billentyűzet még nem jött vissza")
        self.osk = True
        self.assertFalse(timers[0][1]())
        self.assertEqual(timers[1][0], 700)

    def test_missing_keyboard_does_not_block_the_picture(self):
        app, meth, timers, _order, _opened = self._start(osk_before=True)
        meth["take_screenshot"](app)
        self.vis, self.now = False, 2.5
        self.assertFalse(timers[0][1]())

    def test_waits_for_the_panel_then_offers_the_picture(self):
        app, meth, timers, order, opened = self._start()
        meth["take_screenshot"](app)
        meth["take_screenshot"](app)                    # dupla koppintás: egy kép
        self.assertEqual(len(timers), 1)
        self.assertTrue(timers[0][1](), "amíg a panel látszik, vár")
        self.assertEqual(order, ["toast el"])
        self.vis = False
        self.assertFalse(timers[0][1]())
        self.assertEqual(timers[1][0], 300)
        timers[1][1]()
        self.assertEqual(order[1], "grim")
        self.assertEqual(order[2][0], "Képernyőkép mentve")
        order[2][1]()
        self.assertEqual(opened, [["gio", "open", "/k/a.png"]])


class Monitor:
    """DDC-s monitor: a kikapcsolást is túlélő erősítésekkel."""

    def __init__(self, gains=(50, 50, 50)):
        self.v = dict(zip(db.GAIN_CODES, gains, strict=True))
        self.writes = 0
        self.deaf = False

    def __call__(self, cmd, timeout=0):
        if cmd[1] == "getvcp":
            return 0, "".join(f"VCP {c} C {self.v[c]} 100\n" for c in cmd[2:5]), ""
        self.writes += 1
        if not self.deaf:
            self.v.update(zip(cmd[2::2], (int(x) for x in cmd[3::2]), strict=True))
        return 0, "", ""

    @property
    def gains(self):
        return tuple(self.v[c] for c in db.GAIN_CODES)


class TestNightLight(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.file = os.path.join(t.name, "g.json")
        self.errors = []
        for obj, name, val in ((db, "GAINS_FILE", self.file), (db, "_log_brightness_error", self.errors.append)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.mon = Monitor((50, 48, 52))
        self.ctl = db.BrightnessController(settings.defaults(), defer_detect=True)

    def test_parse(self):
        self.assertEqual(db.parse_ddc_gains("VCP 16 C 50 100\nVCP 18 C 50 100\nVCP 1A C 49 100\n"), (50, 50, 49))
        for bad in ("", "VCP 16 C 50 100\nVCP 18 C 50 100\n", "VCP 16 C 0 100\nVCP 18 C 5 100\nVCP 1A C 5 100",
                    "VCP 16 ERR\nVCP 18 C 5 100\nVCP 1A C 5 100"):
            self.assertIsNone(db.parse_ddc_gains(bad))

    def test_supported_with_gains_but_without_gamma(self):
        self.assertFalse(self.ctl.supports_night_light())
        self.ctl._commit_detection({"method": "ddc", "ddc_gains": (50, 50, 50)})
        self.assertTrue(self.ctl.supports_night_light())

    def test_on_is_warmer_and_off_restores_exactly(self):
        self.assertTrue(self.ctl._write_gains(True, self.mon))
        r, g, b = self.mon.gains
        self.assertEqual(r, 50)
        self.assertLess(g, 48)
        self.assertLess(b, g)
        self.assertTrue(self.ctl._write_gains(True, self.mon))
        self.assertEqual(self.mon.writes, 1, "ismételt bekapcsolás nem ír, és nem melegít tovább")
        self.assertTrue(self.ctl._write_gains(False, self.mon))
        self.assertEqual(self.mon.gains, (50, 48, 52))
        self.assertFalse(os.path.exists(self.file))

    def test_restart_while_on_keeps_the_original(self):
        self.ctl._write_gains(True, self.mon)
        fresh = db.BrightnessController(settings.defaults(), defer_detect=True)
        fresh._write_gains(True, self.mon)
        fresh._write_gains(False, self.mon)
        self.assertEqual(self.mon.gains, (50, 48, 52))

    def test_never_touched_when_never_used(self):
        self.assertTrue(self.ctl._write_gains(False, self.mon))
        self.assertEqual(self.mon.writes, 0)

    def test_deaf_monitor_is_reported_and_original_kept(self):
        self.mon.deaf = True
        self.assertFalse(self.ctl._write_gains(True, self.mon))
        self.assertEqual(self.mon.writes, 2)
        self.assertTrue(self.errors)
        self.assertEqual(db.load_saved_gains(), (50, 48, 52))

    def test_damaged_file(self):
        for txt in ("", "[]", '{"original": [1, 2]}', '{"original": [0, 5, 5]}', '{"original": ["5", 5, 5]}'):
            with open(self.file, "w") as f:
                f.write(txt)
            self.assertIsNone(db.load_saved_gains())


class TestTiles(unittest.TestCase):
    def test_rows_and_names(self):
        ns = _helpers.load_defs("quick_settings.py", ["tile_rows"])
        self.assertEqual([len(r) for r in ns["tile_rows"]("abcdefg")], [2, 3, 2])
        self.assertEqual([len(r) for r in ns["tile_rows"]("abcdef")], [2, 2, 2])
        for f in ("quick_settings.py", "settings_frame.py"):
            with open(os.path.join(_helpers.SRC, f), encoding="utf-8") as fh:
                src = fh.read()
            self.assertIn("Szemkímélő", src)
            self.assertNotIn("Esti fény", src)


if __name__ == "__main__":
    unittest.main()
