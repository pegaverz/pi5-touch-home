"""28. kör: az elakadt Android videódekóder felismerése és lépcsőzetes gyógyítása."""
import os
import tempfile
import types
import unittest
from unittest import mock

import _helpers
import codec_heal
import fullscreen_watch
import toplevels
import waydroid_input

YT = codec_heal.YOUTUBE
BUF, PLAY, PAUSE = (6, 0), (3, 0), (2, 0)


class Sim:
    """Szimulált idő és lejátszó: `script(t, sim)` adja az állapotot."""

    def __init__(self, script, front=YT, restart_ok=True, reopen_ok=True):
        self.t, self.script, self.front = 0.0, script, front
        self.calls, self.events = [], []
        self.h = codec_heal.Healer(
            front_fn=lambda: self.front(self.t) if callable(self.front) else self.front,
            state_fn=lambda: self.script(self.t, self),
            restart_fn=lambda: (self.calls.append("media"), restart_ok)[1],
            reopen_fn=lambda p: (self.calls.append("reopen"), reopen_ok)[1],
            ask_fn=lambda: self.calls.append("ask"),
            bytes_fn=lambda: 0, net_fn=lambda: True,
            log_fn=lambda ev, **kv: self.events.append((ev, kv)),
            clock=lambda: self.t, sleep=self._sleep)

    def _sleep(self, s):
        self.t += s


class HealTest(unittest.TestCase):
    def test_media_restart_is_enough(self):
        s = Sim(lambda t, s: {YT: PLAY if "media" in s.calls else BUF})
        self.assertEqual(s.h.run(YT), "healed_media")
        self.assertEqual(s.calls, ["media"])
        self.assertIn("s", s.events[-1][1])

    def test_reopen_only_after_media_restart_failed(self):
        s = Sim(lambda t, s: {YT: PLAY if "reopen" in s.calls else BUF})
        self.assertEqual(s.h.run(YT), "healed_reopen")
        self.assertEqual(s.calls, ["media", "reopen"])

    def test_whole_android_only_by_question(self):
        s = Sim(lambda t, s: {YT: BUF})
        self.assertEqual(s.h.run(YT), "failed")
        self.assertEqual(s.calls, ["media", "reopen", "ask"])

    def test_playing_or_recovering_is_not_touched(self):
        for script in (lambda t, s: {YT: PLAY},
                       lambda t, s: {YT: BUF if t < 1.5 else PLAY},
                       lambda t, s: {YT: PAUSE},
                       lambda t, s: {},
                       lambda t, s: {YT: BUF, "com.spotify.music": PLAY}):
            s = Sim(script)
            self.assertEqual(s.h.run(YT), "ok")
            self.assertEqual(s.calls, [])

    def test_background_app_is_not_touched(self):
        s = Sim(lambda t, s: {YT: BUF}, front="com.android.chrome")
        self.assertEqual(s.h.run(YT), "ok")
        self.assertEqual(s.calls, [])

    def test_leaving_or_pausing_stops_before_reopen(self):
        s = Sim(lambda t, s: {YT: BUF}, front=lambda t: YT if t < 6 else "")
        self.assertEqual(s.h.run(YT), "left")
        s2 = Sim(lambda t, s: {YT: PAUSE if "media" in s.calls else BUF})
        self.assertEqual(s2.h.run(YT), "left")
        self.assertEqual((s.calls, s2.calls), (["media"], ["media"]))

    def test_silent_stall_needs_quiet_network_with_internet(self):
        def sim(rate, net=True):
            s = Sim(lambda t, s: {YT: PLAY if "media" in s.calls else BUF})
            s.h.bytes_fn = (lambda: None) if rate is None else (lambda: int(s.t * rate))
            s.h.net_fn = lambda: net
            return s.h.run(YT, "stall")
        self.assertEqual(sim(1000), "healed_media")
        self.assertEqual(sim(200_000), "ok")        # lassú, de élő letöltés
        self.assertEqual(sim(0, net=False), "ok")   # nincs internet
        self.assertEqual(sim(None), "ok")

    def test_pid_limit_fits_32_bit_locks(self):
        self.assertIn("echo 65535 > /proc/sys/kernel/pid_max", waydroid_input.PID_LIMIT_CMD)
        calls = []

        def run(cmd, _t):
            calls.append(cmd)
            return (0, "4321") if cmd[0] == "lxc-info" else (0, "")
        with mock.patch.object(waydroid_input, "_run", run):
            self.assertTrue(waydroid_input.limit_pids())
        # A konténer névterébe lép be: a gép saját korlátját nem írja át
        self.assertEqual(calls[1][:4], ["nsenter", "-t", "4321", "-p"])
        with mock.patch.object(waydroid_input, "_run", lambda *_: (1, "")):
            self.assertFalse(waydroid_input.limit_pids())
        with open(_helpers.ROOT_HELPER, encoding="utf-8") as f:
            self.assertIn("WAYDROID_PID_MAX=65535\n", f.read())

    def test_other_app_is_never_reopened(self):
        s = Sim(lambda t, s: {"com.android.chrome": BUF}, front="com.android.chrome")
        self.assertEqual(s.h.run("com.android.chrome"), "failed")
        self.assertNotIn("reopen", s.calls)

    def test_two_heals_in_five_minutes(self):
        s = Sim(lambda t, s: {YT: PLAY if s.calls and s.t < s.until else BUF})
        s.until = 0
        for i, want in enumerate(("healed_media", "healed_media", "budget")):
            s.t = i * 60.0
            s.until = s.t
            orig = s.h.restart_fn
            s.h.restart_fn = lambda o=orig: (setattr(s, "until", s.t + 30), o())[1]
            self.assertEqual(s.h.run(YT), want)
        self.assertEqual(s.calls, ["media", "media", "ask"])
        b = codec_heal.Budget()
        self.assertEqual([b.take(0), b.take(10), b.take(299), b.take(301)], [True, True, False, True])

    def test_one_heal_at_a_time(self):
        s = Sim(lambda t, s: {})
        s.h._busy.acquire()
        self.assertFalse(s.h.on_event("stall", YT))
        self.assertFalse(s.h.on_event("stall", ""))


class ParseTest(unittest.TestCase):
    def test_codec_line(self):
        self.assertEqual(codec_heal.parse_codec_line(b"codec=timeout pkg=com.google.android.youtube"), ("timeout", YT))
        self.assertEqual(codec_heal.parse_codec_line("codec=stall pkg=a.b"), ("stall", "a.b"))
        self.assertIsNone(codec_heal.parse_codec_line(b"fs=1 sz=1280x720"))
        self.assertIsNone(codec_heal.parse_codec_line(b""))

    def test_media_state(self):
        def row(pkg, st, pos):
            return f"package={pkg}\nstate=PlaybackState {{state={st}, position={pos}\n"
        txt = row(YT, 6, 0) + row(YT, 3, 5) + row(YT, 2, 9) + "rossz\n" + row("com.x.y", 2, 100)
        self.assertEqual(waydroid_input.parse_media_state(txt.encode()), {YT: (3, 5), "com.x.y": (2, 100)})
        self.assertEqual(waydroid_input.parse_media_state("state=PlaybackState {state=6, position=1"), {})

    def test_stall_watch(self):
        w = waydroid_input.StallWatch()
        feed = lambda st, t, pkg=YT: w.feed({YT: st}, pkg, t)  # noqa: E731
        self.assertEqual([feed(BUF, t) for t in (0, 6, 11, 12, 15, 72)], [False, False, False, True, False, True])
        self.assertFalse(feed((6, 500), 73))        # halad: újra számol
        self.assertFalse(feed(PLAY, 80))
        self.assertFalse(feed((6, 500), 86))
        self.assertFalse(feed((6, 500), 99, pkg="com.android.chrome"))
        self.assertFalse(w.feed({}, "", 200))

    def test_codec_hit(self):
        out = "1766524786.765 com.google.android.youtube\n"
        self.assertEqual(waydroid_input.parse_codec_hit(out, 1766524780.0), (1766524786.765, YT))
        self.assertIsNone(waydroid_input.parse_codec_hit(out, 1766524786.765))   # már láttuk
        self.assertEqual(waydroid_input.parse_codec_hit("5.0 com.android.chrome:gpu", 1)[1], "com.android.chrome")
        for bad in (None, "", "x y", "5.0", "5.0 ../x"):
            self.assertIsNone(waydroid_input.parse_codec_hit(bad, 1))

    def test_query_reads_only_new_lines(self):
        q = waydroid_input.CODEC_QUERY % 12.5
        self.assertIn("-T 12.500", q)
        self.assertIn("-s MediaCodec:E", q)


class WatcherTest(unittest.TestCase):
    def test_codec_line_reaches_healer_and_not_the_fullscreen_state(self):
        from test_round16c_fixed_display import _FakeCli, _FakeStream
        yt = {"id": 1, "app_id": f"waydroid.{YT}", "minimized": False, "fullscreen": False, "active": True}
        seen, stop, tick = [], [], [0]

        def select_fn(_f, _w, _x, _t):
            tick[0] += 1
            if tick[0] > 6:
                stop.append(1)
            return [11], [], []
        with tempfile.TemporaryDirectory() as d:
            st_p = os.path.join(d, "fullscreen.json")
            fullscreen_watch.run(
                cli=_FakeCli([yt]), stop_flag=stop, st_path=st_p, select_fn=select_fn, clock_fn=lambda: tick[0],
                stream=_FakeStream([[f"fs=0 pkg={YT}".encode()], [f"codec=timeout pkg={YT}".encode()]]),
                blocked_fn=lambda *_: False, enter_fn=lambda *_: True, exit_fn=lambda *_: True,
                healer=types.SimpleNamespace(on_event=lambda *a: seen.append(a)))
            self.assertIs(fullscreen_watch.read_state(st_p)["android_fs"], False)
        self.assertEqual(seen, [("timeout", YT)])


class DeadWindowTest(unittest.TestCase):
    def test_only_older_window_of_same_app_is_dead(self):
        ch = "waydroid.com.android.chrome"
        wins = [{"id": 7, "app_id": f"waydroid.{YT}", "seq": 5}, {"id": 2, "app_id": ch, "seq": 1},
                {"id": 3, "app_id": f"waydroid.{YT}", "seq": 0}, {"id": 4, "app_id": f"waydroid.{YT}", "seq": 3},
                {"id": 8, "app_id": "chromium", "seq": 6}, {"id": 9, "app_id": "chromium", "seq": 7},
                {"id": 10, "app_id": "waydroid", "seq": 8}, {"id": 11, "app_id": "waydroid", "seq": 9}]
        self.assertEqual(toplevels.dead_android_ids(wins), [3, 4])
        self.assertEqual(toplevels.dead_android_ids([]), [])

    def test_reopen_uses_close_and_launch(self):
        calls = []
        with mock.patch.object(codec_heal, "_root", lambda *a, **_k: (calls.append(a), (True, ""))[1]):
            self.assertTrue(codec_heal.reopen_app(YT))
        self.assertEqual([c[:3] for c in calls],
                         [("android-window", "close-only", YT), ("android-window", "launch-keep", YT)])
        self.assertEqual(len(calls[1]), 6)

    def test_watcher_closes_dead_window_once_after_settle(self):
        from test_round16c_fixed_display import _FakeCli, _FakeStream
        yt = {"app_id": f"waydroid.{YT}", "minimized": False, "fullscreen": False}
        closed, stop, t = [], [], [0.0]

        class Cli(_FakeCli):
            def snapshot(self):
                live = dict(yt, id=2, seq=2, active=True)
                # 4–6 mp között nincs régi ablak, utána egy új halott ablak ugyanazt a számot kapja
                return [live] if 4 <= t[0] < 6 else [live, dict(yt, id=1, seq=1, active=False)]

            def close_surface(self, wid):
                closed.append((wid, t[0] >= fullscreen_watch.DEAD_WINDOW_S))

        def select_fn(_f, _w, _x, _t):
            t[0] += 0.4
            if t[0] > 10:
                stop.append(1)
            return [], [], []
        with tempfile.TemporaryDirectory() as d:
            fullscreen_watch.run(cli=Cli([yt]), stop_flag=stop, st_path=os.path.join(d, "f.json"),
                                 select_fn=select_fn, clock_fn=lambda: t[0], stream=_FakeStream([]),
                                 blocked_fn=lambda *_: False)
        self.assertEqual(closed, [(1, True), (1, True)])


class RootHelperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.sb = _helpers.RootSandbox()
        except unittest.SkipTest:
            raise
        except Exception as e:
            raise unittest.SkipTest(str(e)) from e

    def test_validation_and_stopped_android(self):
        self.assertEqual(self.sb.run("waydroid-media-state", "x")[0], 64)
        self.assertEqual(self.sb.run("waydroid-media-restart", "x")[0], 64)
        self.assertEqual(self.sb.run("waydroid-media-state")[0], 0)
        self.assertEqual(self.sb.run("waydroid-media-restart")[0], 1)


if __name__ == "__main__":
    unittest.main()
