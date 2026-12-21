"""2. rész egységtesztek: Android belső médiahangerejének maximumra állítása."""
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(TESTS_DIR, "..", ".."))
SRC = os.path.join(ROOT, "src")
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import _helpers  # noqa: E402
import android as pth_android  # noqa: E402
import android_sleep as pth_android_sleep  # noqa: E402

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestRootWaydroidVolume(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-wd-vol-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.state = os.path.join(self.tmp, "state")
        self.lxc_dir = os.path.join(self.tmp, "lxc")
        self.android_bin = os.path.join(self.tmp, "android-bin")
        os.makedirs(self.state)
        os.makedirs(self.lxc_dir)
        os.makedirs(self.android_bin)
        self.wd_cfg = os.path.join(self.tmp, "waydroid.cfg")
        self.wd_prop = os.path.join(self.tmp, "waydroid_base.prop")
        with open(self.wd_cfg, "w", encoding="utf-8") as f:
            f.write("[properties]\n")
        with open(self.wd_prop, "w", encoding="utf-8") as f:
            f.write("")

        self.sb = _helpers.RootSandbox(subs={
            "STATE": _helpers.posix(self.state),
            "WAYDROID_LXC_DIR": _helpers.posix(self.lxc_dir),
            "WAYDROID_CFG_FILE": _helpers.posix(self.wd_cfg),
            "WAYDROID_BASE_PROP_FILE": _helpers.posix(self.wd_prop),
            "WAYDROID_LOCK": _helpers.posix(os.path.join(self.tmp, "wd.lock")),
        })
        self.addCleanup(self.sb.cleanup)

        self.lxc_state_file = os.path.join(self.tmp, "lxc_state")
        self.vol_file = os.path.join(self.tmp, "vol_line")
        self.cmd_log = os.path.join(self.tmp, "cmd.log")
        self.wake_log = os.path.join(self.tmp, "wake.log")
        cmd_p = os.path.join(self.android_bin, "cmd")
        with open(cmd_p, "w", encoding="utf-8", newline="\n") as f:
            f.write(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"$*\" >> '{_helpers.posix(self.cmd_log)}'\n"
                "case \"$*\" in\n"
                "    *'media_session volume'*--get*)\n"
                f"        cat '{_helpers.posix(self.vol_file)}'\n"
                "        ;;\n"
                "esac\n"
                "exit 0\n"
            )
        os.chmod(cmd_p, 0o755)

        self.sb.add_bin(
            "waydroid",
            f"#!/bin/sh\nprintf 'waydroid %s\\n' \"$*\" >> '{_helpers.posix(self.wake_log)}'\nexit 0\n",
        )
        self.sb.add_bin(
            "lxc-unfreeze",
            f"#!/bin/sh\nprintf 'lxc-unfreeze %s\\n' \"$*\" >> '{_helpers.posix(self.wake_log)}'\nexit 0\n",
        )
        self.sb.add_bin("lxc-info", f"#!/bin/sh\ncat '{_helpers.posix(self.lxc_state_file)}'\n")
        self.sb.add_bin(
            "lxc-attach",
            "#!/bin/sh\n"
            "case \"$*\" in\n"
            "    *getprop*sys.boot_completed*)\n"
            "        echo \"1\"\n"
            "        exit 0\n"
            "        ;;\n"
            "esac\n"
            "last=\"\"\n"
            "for a in \"$@\"; do last=\"$a\"; done\n"
            f"PATH='{_helpers.posix(self.android_bin)}':\"$PATH\" sh -c \"$last\"\n",
        )

    def test_rejects_invalid_arguments(self):
        for args in (("min",), ("100",), ("0",), ("--max",), ("max;id",), ("max", "extra")):
            rc, _out, _err = self.sb.run("waydroid-volume", *args)
            self.assertEqual(rc, 64, f"Hibás argumentum átment: {args}")

    def test_stopped_or_frozen_skips_without_waking(self):
        for st in ("STOPPED", "FROZEN"):
            with open(self.lxc_state_file, "w", encoding="utf-8") as f:
                f.write(st + "\n")
            rc, _out, err = self.sb.run("waydroid-volume", "max")
            self.assertEqual(rc, 0, err)
            self.assertFalse(os.path.exists(self.cmd_log))
            self.assertFalse(os.path.exists(self.wake_log))

    def test_running_raises_media_volume_to_max(self):
        with open(self.lxc_state_file, "w", encoding="utf-8") as f:
            f.write("RUNNING\n")
        with open(self.vol_file, "w", encoding="utf-8") as f:
            f.write("[V] will get volume\n[V] volume is 7 in range [0..15]\n")
        for args in ((), ("max",)):
            if os.path.exists(self.cmd_log):
                os.remove(self.cmd_log)
            rc, out, err = self.sb.run("waydroid-volume", *args)
            self.assertEqual(rc, 0, err)
            self.assertEqual(out.strip(), "volume=7->15/15")
            with open(self.cmd_log, encoding="utf-8") as f:
                lines = [ln.strip() for ln in f if ln.strip()]
            self.assertEqual(
                lines,
                [
                    "media_session volume --stream 3 --get",
                    "media_session volume --stream 3 --set 15",
                ],
            )

    def test_running_already_max_skips_set(self):
        with open(self.lxc_state_file, "w", encoding="utf-8") as f:
            f.write("RUNNING\n")
        with open(self.vol_file, "w", encoding="utf-8") as f:
            f.write("[V] volume is 25 in range [0..25]\n")
        rc, out, err = self.sb.run("waydroid-volume", "max")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "volume=25/25")
        with open(self.cmd_log, encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip()]
        self.assertEqual(lines, ["media_session volume --stream 3 --get"])


class TestAndroidSyncMediaVolume(unittest.TestCase):
    def test_sync_media_volume_calls_root_helper(self):
        calls = []

        def fake_run(cmd, timeout=0):
            calls.append((cmd, timeout))
            return 0, "", ""

        with mock.patch.dict(os.environ, {"PTH_TEST": ""}), \
             mock.patch("os.path.isfile", return_value=True), \
             mock.patch.object(pth_android, "is_installed", return_value=True), \
             mock.patch.object(pth_android, "_run", side_effect=fake_run):
            ok = pth_android.sync_media_volume()
        self.assertTrue(ok)
        self.assertEqual(calls, [(["sudo", "-n", pth_android.ROOT_HELPER, "waydroid-volume", "max"], 20)])

    def test_wake_heal_syncs_media_volume(self):
        done = threading.Event()
        calls = []

        def fake_sync_vol():
            calls.append("vol")
            done.set()
            return True

        mgr = pth_android_sleep.AndroidSleepManager(
            get_sleep_minutes=lambda: 10,
            active_window_fn=lambda: "waydroid.com.google.android.youtube",
            container_state_fn=lambda: "FROZEN",
            unfreeze_fn=lambda: True,
        )
        with mock.patch.dict(os.environ, {"PTH_TEST": ""}), \
             mock.patch.object(pth_android, "heal_network", return_value="ok"), \
             mock.patch.object(pth_android, "sync_night_mode", return_value=True), \
             mock.patch.object(pth_android, "sync_media_volume", side_effect=fake_sync_vol):
            res = mgr.step()
            self.assertEqual(res, "unfrozen")
            self.assertTrue(done.wait(timeout=3.0))
        self.assertEqual(calls, ["vol"])


if __name__ == "__main__":
    unittest.main()
