"""20/C: képernyőkép."""
import datetime
import os
import tempfile
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401

import screenshot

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


if __name__ == "__main__":
    unittest.main()
