"""45: a felület magától újraindul, ha a frissítés nem a Frissítés oldalról ment."""
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import _fake_gtk
import _helpers  # noqa: F401


class OutsideUpdateTest(unittest.TestCase):
    def setUp(self):
        ctx = _fake_gtk.loaded("updates")
        _loop, mods = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.up = mods["updates"]
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.pending = os.path.join(d.name, "app-update-pending")
        self.timers, self.quits, self.front, self.busy, self.build = [], [], False, False, "v1"
        for p in (mock.patch.object(self.up, "APP_PENDING_FILE", self.pending),
                  mock.patch.object(self.up, "GLib", SimpleNamespace(
                      timeout_add_seconds=lambda s, fn: self.timers.append((s, fn)))),
                  mock.patch.object(self.up, "Gio", mock.MagicMock())):
            p.start()
            self.addCleanup(p.stop)
        app = SimpleNamespace(app_in_front=lambda: self.front, show_toast=lambda *_a: None, quit=lambda: self.quits.append(1))
        self.watch = self.up.OutsideUpdate(app, lambda: self.busy, lambda: (self.build, 0.0))

    def run_timers(self):
        todo, self.timers = self.timers, []
        self.timers += [(s, fn) for s, fn in todo if fn()]

    def test_restarts_when_another_version_is_ready(self):
        with open(self.pending, "w", encoding="utf-8"):
            pass
        self.build = "v2"
        self.watch.check()
        self.assertEqual(self.timers, [], "még tart a telepítés")
        os.unlink(self.pending)
        self.watch.check()
        self.watch.check()
        self.run_timers()
        self.assertEqual(self.quits, [1])

    def test_waits_until_no_app_is_in_front(self):
        self.build, self.front = "v2", True
        self.watch.check()
        self.run_timers()
        self.assertEqual((self.quits, len(self.timers)), ([], 1))
        self.front = False
        self.run_timers()
        self.run_timers()
        self.assertEqual((self.quits, self.timers), ([1], []))

    def test_nothing_to_do(self):
        self.watch.check()                          # visszaállt az előző változat
        self.build, self.busy = "v2", True          # a Frissítés oldal maga indítja újra
        self.watch.check()
        self.assertEqual(self.timers, [])


if __name__ == "__main__":
    unittest.main()
