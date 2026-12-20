"""U-01: root segéd új alparancsok (android-window, waydroid-*, vcgencmd poll)
és android_header._on_minimize egységtesztjei."""
import os
import threading
import time
import types
import unittest
from unittest import mock

import _helpers

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs bash")


@needs_bash
class TestRootNewSubcommandsU01(unittest.TestCase):
    def setUp(self):
        self.sb = _helpers.RootSandbox(
            subs={
                "VC": f'"{_helpers.posix(os.path.join(_helpers.ROOT_HELPER))}"',
            },
        )
        self.addCleanup(self.sb.cleanup)
        vc = self.sb.add_bin("fake-vcgencmd", """#!/bin/sh
case "$*" in
  "pmic_read_adc EXT5V_V") echo "EXT5V_V volt(24)=4.85000000V" ;;
  "get_throttled") echo "throttled=0x0" ;;
  "measure_clock arm") echo "frequency(0)=2400000000" ;;
  "measure_clock v3d") echo "frequency(0)=960000000" ;;
  *) echo "ok $*" ;;
esac
""")
        # A sandbox VC változója a fake-vcgencmd-re mutasson
        with open(self.sb.script, encoding="utf-8") as f:
            txt = f.read()
        txt = txt.replace(
            f'VC="{_helpers.posix(os.path.join(_helpers.ROOT_HELPER))}"',
            f'VC="{_helpers.posix(vc)}"',
            1,
        )
        with open(self.sb.script, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt)
        # Mock lxc-info (-sH) → STOPPED
        self.sb.add_bin("lxc-info", "#!/bin/sh\necho STOPPED\n")
        self.sb.add_bin("waydroid", "#!/bin/sh\necho 'Session: STOPPED'\n")

    def test_vcgencmd_poll_and_invalid_args(self):
        rc, out, err = self.sb.run("vcgencmd", "poll")
        self.assertEqual(rc, 0, err)
        self.assertIn("EXT5V_V", out)
        self.assertIn("throttled=0x0", out)
        self.assertIn("arm_frequency", out)
        self.assertIn("v3d_frequency", out)
        for bad in (
            ("vcgencmd", "measure_temp;id"),
            ("vcgencmd", "commands"),
            ("vcgencmd", "get_config", "arm_freq", "extra"),
            ("vcgencmd", "../evil"),
        ):
            with self.subTest(bad=bad):
                rc_b, _o, _e = self.sb.run(*bad)
                self.assertEqual(rc_b, 64)

    def test_waydroid_net_check_crashes_logcat_when_stopped(self):
        rc, out, _e = self.sb.run("waydroid-net-check")
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "stopped")

        rc_h, out_h, _e = self.sb.run("waydroid-net-heal")
        self.assertEqual(rc_h, 0)
        self.assertEqual(out_h.strip(), "stopped")

        rc_c, out_c, _e = self.sb.run("waydroid-crashes")
        self.assertEqual(rc_c, 0)
        self.assertEqual(out_c.strip(), "")

        rc_l, out_l, _e = self.sb.run("waydroid-logcat")
        self.assertEqual(rc_l, 0)
        self.assertIn("container=STOPPED", out_l)

    def test_waydroid_drawn_and_android_window_validation(self):
        self.assertEqual(self.sb.run("waydroid-drawn", "../bad")[0], 64)
        self.assertEqual(self.sb.run("waydroid-drawn")[0], 64)
        self.assertEqual(self.sb.run("android-window", "bogus", "com.example.app")[0], 64)
        self.assertEqual(self.sb.run("android-window", "launch", "../bad", "landscape", "1280", "620")[0], 64)
        self.assertEqual(self.sb.run("android-window", "close-only", "-evil")[0], 64)


class TestAndroidHeaderOnMinimizeU01(unittest.TestCase):
    def test_on_minimize_captures_active_win_before_hide_immediate(self):
        import android_header

        captured = []
        done = threading.Event()
        fake_app = types.SimpleNamespace(
            android_splash=None,
            app_exit=None,
            app_switcher=None,
            quick_settings=None,
            nav=None,
            current_ds_theme=lambda: "dark",
            settings_dict=lambda: {"android": {"fixed_window": True}},
        )
        with mock.patch.object(android_header.AndroidHeader, "_build"):
            hdr = android_header.AndroidHeader(fake_app)
        hdr._layer_mode = True
        hdr.win = mock.MagicMock()
        hdr._enabled = True
        hdr._active_win = {"id": 5, "app_id": "waydroid.com.android.chrome", "title": "Chrome"}
        old_test = os.environ.pop("PTH_TEST", None)
        try:
            with (
                mock.patch.object(android_header.pth_thumbs, "thumb_key", return_value="android:com.android.chrome"),
                mock.patch.object(
                    android_header.pth_thumbs,
                    "capture_window",
                    side_effect=lambda k, app_id="", is_active=False: (captured.append((k, app_id, is_active)), done.set()),
                ),
                mock.patch.object(android_header.pth_toplevels, "minimize_android_windows", return_value=True),
            ):
                hdr._on_minimize()
                self.assertIsNone(hdr._active_win)
                self.assertTrue(done.wait(timeout=2.0))
        finally:
            if old_test is not None:
                os.environ["PTH_TEST"] = old_test
            deadline = time.monotonic() + 0.5
            while not captured and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(captured, [("android:com.android.chrome", "waydroid.com.android.chrome", True)])


if __name__ == "__main__":
    unittest.main()
