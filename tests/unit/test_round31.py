"""31: bezárás alvó Androidnál – egyszer ébred, a felület nem vár, a közben kért megnyitás nyer."""
import os
import threading
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android

A, B = "com.a.app", "com.b.app"


class SleepingCloseTest(unittest.TestCase):
    def setUp(self):
        self.state, self.calls, self.open = "frozen", [], [A, B]
        self.during_close = self.during_wake = lambda: None

        def _run(cmd, *_a, **_kw):
            self.calls.append(" ".join(cmd[3:]))
            self.during_close()
            return 0, "", ""

        def _unfreeze():
            self.calls.append("ébred")
            self.state = "running"
            self.during_wake()
            return True

        def _remove(pkg, home_dir=None):
            self.open = [p for p in self.open if p != pkg]
            return list(self.open)
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        for patch in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(android.os.path, "isfile", return_value=True),
            mock.patch.multiple(
                android, _run=_run, unfreeze=_unfreeze, remove_open_package=_remove,
                _fast_container_state=lambda: self.state, waydroid_window_ids=lambda: [],
                _spawn_wake_maintenance=lambda delay_s=0: self.calls.append("karbantartás"),
                _minimize_android=lambda pkg=None: self.calls.append(f"lerak {pkg or 'mind'}")),
            mock.patch.object(android.pth_event_log, "log_event"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _closed(self):
        return [c for c in self.calls if "close-only" in c]

    def test_window_goes_first_then_wakes_and_closes(self):
        self.open = [A]
        self.assertTrue(android.close_app(A))
        self.assertEqual(self.calls, [f"lerak {A}", "ébred", f"android-window close-only {A}", "karbantartás"])

    def test_closing_all_wakes_once(self):
        with mock.patch.object(android.threading, "Thread") as th:
            for pkg in (A, B):
                self.assertTrue(android.close_app(pkg, wait=False))
        self.assertEqual(self.calls, [f"lerak {A}", f"lerak {B}"], "a hívó nem vár az ébredésre")
        for c in th.call_args_list:
            c.kwargs["target"](*c.kwargs["args"])
        self.assertEqual(self.calls.count("ébred"), 1)
        self.assertEqual(len(self._closed()), 2)

    def test_stopped_android_is_not_started(self):
        self.state = "stopped"
        self.assertTrue(android.close_app(A))
        self.assertEqual(self.calls, [])

    def test_reopening_during_the_wake_wins(self):
        def _reopen():
            android._OPENED[A] = android._OPENED[""] = next(android._OPENS)
        self.during_wake = _reopen
        self.assertTrue(android.close_app(A))
        self.assertEqual(self._closed(), [])
        self.assertNotIn("lerak mind", self.calls)

    def test_reopening_waits_for_a_running_close(self):
        opened, running = threading.Event(), []

        def _open():
            android.note_opening(A)
            opened.set()

        def _during():
            running.append(threading.Thread(target=_open))
            running[0].start()
            self.assertFalse(opened.wait(0.2), "a megnyitás a félbehagyott bezárás elé futna")
        self.during_close = _during
        android.close_app(A)
        running[0].join(2.0)
        self.assertTrue(opened.is_set())

    def test_another_app_opened_meanwhile_stays(self):
        self.during_close = lambda: android.note_opening(B)
        android.close_app(A)
        self.assertEqual(len(self._closed()), 1)
        self.assertNotIn("lerak mind", self.calls)


if __name__ == "__main__":
    unittest.main()
