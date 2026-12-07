"""A kezdőlapi hangerő gyorspanel (volume_popover.py), audio.active_output_label
és a design.py .ds-vol-* CSS-tokenek GTK-független unit tesztjei."""
import threading
import time
import unittest

import _helpers  # noqa: F401
import audio
import design
import theme
import volume_popover as vp


class TestVolumeMapping(unittest.TestCase):
    def test_clamp_volume(self):
        self.assertEqual(vp.clamp_volume(-10), 0)
        self.assertEqual(vp.clamp_volume(0), 0)
        self.assertEqual(vp.clamp_volume(64.6), 65)
        self.assertEqual(vp.clamp_volume(135), 100)
        self.assertEqual(vp.clamp_volume("bad"), 50)
        self.assertEqual(vp.clamp_volume(None), 50)

    def test_volume_icon_name(self):
        self.assertEqual(vp.volume_icon_name(0, True), "hang_mute")
        self.assertEqual(vp.volume_icon_name(80, True), "hang_mute")
        self.assertEqual(vp.volume_icon_name(0, False), "hang_low")
        self.assertEqual(vp.volume_icon_name(5, False), "hang_low")
        self.assertEqual(vp.volume_icon_name(6, False), "hang_1")
        self.assertEqual(vp.volume_icon_name(50, False), "hang_1")
        self.assertEqual(vp.volume_icon_name(51, False), "hang")
        self.assertEqual(vp.volume_icon_name(100, False), "hang")

    def test_parse_wpctl_volume(self):
        self.assertEqual(vp.parse_wpctl_volume("Volume: 0.65\n"), (65, False))
        self.assertEqual(vp.parse_wpctl_volume("Volume: 0.40 [MUTED]\n"), (40, True))
        self.assertEqual(vp.parse_wpctl_volume("Volume: 1.25"), (100, False))
        self.assertEqual(vp.parse_wpctl_volume(""), (None, False))
        self.assertEqual(vp.parse_wpctl_volume("Volume: [MUTED]"), (None, True))


class TestVolumeThrottler(unittest.TestCase):
    def test_leading_immediate_then_trailing_latest(self):
        now = [10.0]
        sent = []
        scheduled = []
        cancelled = []

        def schedule(ms, cb):
            tid = len(scheduled) + 1
            scheduled.append((tid, ms, cb))
            return tid

        th = vp.VolumeThrottler(
            send_fn=sent.append,
            interval_s=0.08,
            now_fn=lambda: now[0],
            schedule_fn=schedule,
            cancel_fn=cancelled.append,
        )

        # Első esemény azonnal kimegy
        self.assertTrue(th.submit(30))
        self.assertEqual(sent, [30])
        self.assertEqual(scheduled, [])

        # Ablakon belül több gyors lépés: csak egy időzítő indul, az utolsó érték győz
        now[0] = 10.02
        self.assertFalse(th.submit(40))
        now[0] = 10.04
        self.assertFalse(th.submit(55))
        now[0] = 10.06
        self.assertFalse(th.submit(70))
        self.assertEqual(sent, [30])
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][1], 60)  # 80 ms - 20 ms

        # Trailing lefutás
        now[0] = 10.08
        scheduled[0][2]()
        self.assertEqual(sent, [30, 70])

        # Következő ablak után újra azonnal megy
        now[0] = 10.20
        self.assertTrue(th.submit(75))
        self.assertEqual(sent, [30, 70, 75])

        # Cancel törli a függőben lévő időzítőt
        now[0] = 10.21
        th.submit(80)
        th.cancel()
        self.assertEqual(len(cancelled), 1)
        scheduled[-1][2]()  # már nem küldhet semmit
        self.assertEqual(sent, [30, 70, 75])


class TestAsyncWpctlRunner(unittest.TestCase):
    def test_coalesces_volume_and_reports_mute(self):
        calls = []
        started = threading.Event()
        release = threading.Event()
        mute_done = threading.Event()

        def fake_run(cmd):
            calls.append(list(cmd))
            if cmd[1] == "set-volume" and len(calls) == 1:
                started.set()
                release.wait(timeout=2.0)
            return 0

        runner = vp.AsyncWpctlRunner(
            run_fn=fake_run,
            on_mute_done=mute_done.set,
        )
        try:
            runner.set_volume(20)
            self.assertTrue(started.wait(timeout=1.0))
            # Amíg az első wpctl fut, több lépés érkezik -> összevonódnak 65-re
            runner.set_volume(35)
            runner.set_volume(50)
            runner.set_volume(65)
            runner.set_mute(True)
            release.set()
            self.assertTrue(mute_done.wait(timeout=1.0))
            # A munkaszál biztosan végzett az összevont lépéssel is
            deadline = time.monotonic() + 1.0
            while len(calls) < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(
                calls,
                [
                    ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "0.20"],
                    ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "0.65"],
                    ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"],
                ],
            )
        finally:
            runner.stop()


class TestActiveOutputLabel(unittest.TestCase):
    def test_output_labels(self):
        self.assertEqual(audio.active_output_label(None), "")
        self.assertEqual(
            audio.active_output_label({
                "active_kind": "bt",
                "bt_name": "Konyhai hangszóró",
            }),
            "Konyhai hangszóró",
        )
        self.assertEqual(
            audio.active_output_label({"active_kind": "bt", "bt_name": ""}),
            "Bluetooth hangszóró",
        )
        self.assertEqual(
            audio.active_output_label({"active_kind": "hdmi", "bt_name": ""}),
            "Kijelző (HDMI)",
        )
        self.assertEqual(
            audio.active_output_label({"active_kind": None, "bt_name": ""}),
            "",
        )


class TestVolumePopoverDesignTokens(unittest.TestCase):
    def test_css_contains_vol_popover_rules(self):
        for acc in theme.ACCENT_PRESETS:
            css = design.build_css(1.0, acc)
            with self.subTest(accent=acc):
                for selector in (
                    ".ds-vol-backdrop",
                    ".ds.ds-light.ds-vol-backdrop",
                    ".ds.ds-dark.ds-vol-backdrop",
                    ".ds-vol-wrap",
                    ".ds-vol-card",
                    ".ds-vol-title",
                    ".ds-vol-out",
                    ".ds-vol-pct",
                    ".ds-vol-level",
                    ".ds-vol-mute",
                    ".ds.ds-light .ds-vol-mute.is-muted",
                    ".ds.ds-dark .ds-vol-mute.is-muted",
                ):
                    self.assertIn(selector, css)
        for key in ("vol_panel_w", "vol_level", "vol_seg", "vol_seg_cur"):
            self.assertIn(key, design.SIZE)
        self.assertIn("popover", design.MOTION)


if __name__ == "__main__":
    unittest.main()
