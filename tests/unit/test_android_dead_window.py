"""A leállított Android-app ablaka: a bezárás megszünteti, de élő appéhoz nem nyúl (71e)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

import _helpers

sys.path.insert(0, _helpers.SRC)
import android  # noqa: E402
import toplevels  # noqa: E402

A, OTHER = "org.example.a", "org.example.b"


def win(ident, pkg=A):
    return {"identifier": ident, "app_id": f"waydroid.{pkg}", "title": "", "id": 1}


class TestDeadWindows(unittest.TestCase):
    def setUp(self):
        self.windows = [win("régi"), win("más", OTHER)]
        self.closed, self.log = [], []
        for p in (mock.patch.object(toplevels, "list_windows", lambda: list(self.windows)),
                  mock.patch.object(toplevels, "close_dead_surfaces", self._close),
                  mock.patch.object(android.pth_event_log, "log_event", lambda *a, **k: self.log.append(k))):
            p.start()
            self.addCleanup(p.stop)

    def _close(self, wins):
        ids = [w["identifier"] for w in wins]
        self.closed += ids
        self.windows = [w for w in self.windows if w["identifier"] not in ids]
        return len(ids)

    def go(self, procs, after, reopened=False):
        return android._close_dead_windows(A, [win("régi")], procs, lambda: reopened, processes=lambda _p: after, sleep=lambda _s: None)

    def test_stopped_app_window_goes_and_the_other_stays(self):
        self.assertEqual(self.go({("5", "1")}, set()), "closed")
        self.assertEqual(self.closed, ["régi"])
        self.assertEqual([w["identifier"] for w in self.windows], ["más"])
        self.assertEqual(self.log[-1]["res"], "closed")

    def test_living_app_is_never_closed(self):
        self.assertEqual(self.go({("5", "1")}, {("5", "1")}), "alive")
        self.assertEqual(self.closed, [])
        self.assertFalse(self.log[-1]["ok"])

    def test_unknown_process_is_never_closed(self):
        self.assertEqual(self.go(set(), set()), "no_process")
        self.assertEqual(self.closed, [])

    def test_restarted_background_process_does_not_keep_the_window(self):
        self.assertEqual(self.go({("5", "1")}, {("9", "7")}), "closed")

    def test_reopened_app_is_left_alone(self):
        self.windows.append(win("új"))
        self.assertEqual(self.go({("5", "1")}, set(), reopened=True), "reopened")
        self.assertEqual(self.closed, [])

    def test_new_window_of_the_same_app_is_not_touched(self):
        self.windows.append(win("új"))
        self.assertEqual(self.go({("5", "1")}, set()), "closed")
        self.assertEqual(self.closed, ["régi"])

    def test_waydroid_closed_it_itself(self):
        self.windows = [win("más", OTHER)]
        self.assertEqual(self.go({("5", "1")}, set()), "self")
        self.assertEqual((self.closed, self.log), ([], []))

    def test_processes_by_name(self):
        with tempfile.TemporaryDirectory() as d:
            for pid, name in (("5", A), ("6", A + ":web"), ("7", A + "b"), ("8", OTHER), ("self", A)):
                os.makedirs(os.path.join(d, pid))
                with open(os.path.join(d, pid, "cmdline"), "wb") as f:
                    f.write(name.encode() + b"\0\0")
                with open(os.path.join(d, pid, "stat"), "w", encoding="utf-8") as f:
                    f.write(f"{pid} (a b) S " + " ".join(str(i) for i in range(4, 60)))
            self.assertEqual(android.app_processes(A, d), {("5", "22"), ("6", "22")})


if __name__ == "__main__":
    unittest.main()
