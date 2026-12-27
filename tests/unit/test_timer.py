"""Az időzítő: másodperces idő, a tekerhető dob mozgása, a kattanások útja, és a gyorspanel zárása / visszalépése."""
import os
import pathlib
import random
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import _helpers
import click_link
import countdown
import timer_wheel as tw
from test_round6_resources import pth_keyclick as keyclick


class Lengths(unittest.TestCase):
    def test_texts(self):
        for s, want in ((300, "5 perc"), (270, "4 p 30 mp"), (45, "45 mp"), (5999, "99 p 59 mp"), (0, "0 perc"), (3600, "60 perc")):
            self.assertEqual(countdown.length_text(s), want)
        for s, want in ((300, "5:00"), (4.2, "0:05"), (0, "0:00"), (6599.01, "110:00")):
            self.assertEqual(countdown.clock_text(s), want)

    def test_last_length_from_a_bad_file(self):
        self.assertEqual(countdown.saved_length(95), 95)
        for bad in (None, 0, -5, True, "300", 6000, 12.5):
            self.assertEqual(countdown.saved_length(bad), 300)

    def test_seconds_survive_and_the_old_form_goes_on(self):
        clock = {"wall": 1000.0, "mono": 10.0}
        make = lambda: countdown.Countdown(lambda: clock["wall"], lambda: clock["mono"], boot="a")  # noqa: E731
        a = make()
        a.start(95)
        a.add(60)
        state = a.state()
        self.assertEqual((state["len"], state["sec"]), (3, 155))
        clock["wall"] += 5
        clock["mono"] += 5
        b = make()
        self.assertTrue(b.restore(state))
        self.assertEqual((b.seconds, b.left()), (155, 150))
        old = make()
        self.assertTrue(old.restore({"end": 1605.0, "len": 10, "boot": "a", "due": 615.0}))
        self.assertEqual((old.seconds, old.left()), (600, 600))


class WheelMotion(unittest.TestCase):
    def wheel(self, wrap=False, at=0):
        self.crossed = []
        w = tw.Wheel(60 if wrap else 100, wrap, lambda speed: self.crossed.append((w.value, speed)))
        w.put(at)
        return w

    def fling(self, w, speed, seconds=0.06, t=100.0):
        w.grab(t)
        for i in range(1, 7):
            w.drag(t + seconds * i / 6, speed * seconds * i / 6)
        w.release(t + seconds, t + seconds)
        return t + seconds

    def play(self, w, t, step=1 / 60):
        path = [w.pos]
        while w.step(t := t + step):
            path.append(w.pos)
            self.assertLess(len(path), 600)
        return path

    def test_follows_the_finger_exactly(self):
        w = self.wheel(at=10)
        w.grab(1.0)
        for i, rows in enumerate((0.2, 1.4, 3.3, -2.5)):
            w.drag(1.1 + i / 10, rows)
            self.assertAlmostEqual(w.pos, 10 + rows)

    def test_the_finger_keeps_the_value_it_took(self):
        """Ami az ujj alatt volt a dob ívén, az a húzás közben is alatta marad."""
        for start in (-0.5, 0.0, 0.6):
            under = tw.row_at(start)
            for y in (-0.6, -0.2, 0.3, 0.7):
                pos = under - tw.row_at(y)
                self.assertAlmostEqual(tw.place(under - pos)[0], y, places=6)

    def test_spins_on_with_its_own_speed_and_never_overshoots(self):
        rnd = random.Random(5)
        for _ in range(400):
            w = self.wheel(wrap=rnd.random() < 0.5, at=rnd.randrange(60))
            speed = rnd.uniform(-90, 90)
            t = self.fling(w, speed)
            goal, start = w.goal, w.pos
            if w._run[4] == "coast":
                w.step(t + 0.001)
                self.assertAlmostEqual((w.pos - start) / 0.001, max(-95, min(95, speed)), delta=abs(speed) * 0.03 + 0.1)
            path = self.play(w, t)
            steps = [b - a for a, b in zip(path, path[1:], strict=False)]
            self.assertTrue(all(s * steps[0] >= -1e-9 for s in steps), "nem fordul vissza")
            self.assertEqual(w.value, goal)
            self.assertEqual(w.pos, w.value)
            self.assertFalse(w.moving)

    def test_a_still_finger_leaves_no_momentum(self):
        w = self.wheel(at=20)
        w.grab(1.0)
        w.drag(1.02, 3.3)
        w.release(1.30, 1.30)
        self.play(w, 1.30)
        self.assertEqual(w.value, 23)

    def test_a_touch_stops_it_at_once(self):
        w = self.wheel(at=20)
        t = self.fling(w, 50)
        w.step(t + 0.1)
        at = w.pos
        self.assertTrue(w.grab(t + 0.1))
        self.assertFalse(w.step(t + 0.2))
        self.assertEqual(w.pos, at)

    def test_minutes_stop_softly_at_both_ends_and_seconds_go_round(self):
        for at, rows, value in ((1, -9, 0), (98, 9, 99)):
            w = self.wheel(at=at)
            w.grab(1.0)
            w.drag(1.5, rows)
            self.assertEqual(w.value, value)
            self.assertTrue(0 < abs(w.pos - value) < 0.7, w.pos)
            w.release(2.0, 2.0)
            self.play(w, 2.0)
            self.assertEqual(w.pos, value)
            t = self.fling(w, 80 if value else -80)
            self.play(w, t)
            self.assertEqual(w.value, value)
        w = self.wheel(wrap=True, at=58)
        w.grab(1.0)
        w.drag(1.5, 4)
        w.release(2.0, 2.0, coast=False)
        self.assertEqual((w.value, w.pos), (2, 2.0))
        self.assertEqual([tw.Wheel(100).label(r) for r in (-1, 0, 99, 100)], [None, 0, 99, None])
        self.assertEqual(w.label(-1), 59)

    def test_every_value_on_the_way_is_reported_once(self):
        w = self.wheel(at=3)
        w.aim(9, 5.0)
        self.assertTrue(w.aimed)
        self.play(w, 5.0, 1 / 240)
        self.assertEqual([v for v, _s in self.crossed], [4, 5, 6, 7, 8, 9])

    def test_a_trembling_finger_does_not_rattle(self):
        w = self.wheel(at=3)
        w.grab(1.0)
        for i in range(40):
            w.drag(1.0 + i / 100, 0.5 + (0.03 if i % 2 else -0.03))
        self.assertLessEqual(len(self.crossed), 1)

    def test_aim_takes_the_short_way_round(self):
        for at, to, dist in ((58, 3, 5), (3, 58, -5), (0, 30, None), (7, 7, 0)):
            w = self.wheel(wrap=True, at=at)
            w.aim(to, 1.0)
            if dist:
                self.assertAlmostEqual(w._run[3], dist)
            self.play(w, 1.0)
            self.assertEqual(w.value, to)

    def test_start_while_it_spins(self):
        """Szabad pörgésnél a középső érték a kijelölt, gyorsgomb után az, amerre tart."""
        w = self.wheel(at=20)
        t = self.fling(w, 40)
        w.step(t + 0.15)
        shown = w.value
        self.assertEqual((w.choose(), w.pos, w.moving), (shown, shown, False))
        w.aim(45, 9.0)
        w.step(9.1)
        self.assertEqual((w.choose(), w.pos), (45, 45.0))

    def test_without_animation(self):
        w = self.wheel(at=20)
        w.aim(30, 1.0, animate=False)
        self.assertEqual((w.value, w.moving, len(self.crossed)), (30, False, 1))

    def test_five_values_are_visible(self):
        seen = [d for d in range(-4, 5) if abs(d) < tw.REACH]
        self.assertEqual(len(seen), 5)
        looks = [tw.place(d) for d in range(3)]
        self.assertEqual(looks[0], (0.0, 1.0, 1.0, 1.0))
        for a, b in zip(looks, looks[1:], strict=False):
            self.assertTrue(b[1] < a[1] and b[2] < a[2] and b[3] < a[3])


class Clicking(unittest.TestCase):
    def test_fast_spinning_is_sparser_and_softer(self):
        slow, fast = click_link.Ratchet(), click_link.Ratchet()
        self.assertEqual([slow.gain(i * 0.2, 5) for i in range(5)], [1.0] * 5)
        got = [fast.gain(i / 80, 80) for i in range(80)]
        loud = [g for g in got if g]
        self.assertLess(len(loud), 25)
        self.assertAlmostEqual(max(loud), click_link.QUIET)

    def test_messages(self):
        self.assertEqual(click_link.parse(click_link.message("minute", 0.5, 12.25)), ("minute", 0.5, 12.25))
        for bad in (b"", b"minute", b"minute x 1", b"minute 0 1", b"minute 7 1", b"minute nan 1", b"\xff 1 1"):
            self.assertIsNone(click_link.parse(bad))

    def test_no_server_is_no_trouble(self):
        with mock.patch.object(click_link.socket, "AF_UNIX", 1, create=True), \
                mock.patch.object(click_link.socket, "SOCK_SEQPACKET", 5, create=True), \
                mock.patch.object(click_link.socket, "socket") as sock:
            sock.return_value.connect.side_effect = FileNotFoundError
            c = click_link.Clicks("/nincs")
            c.open()
            for _ in range(5):
                c.play("minute")
            self.assertEqual(sock.call_count, 1, "nem próbálkozik minden kattanásnál")
            c.close()

    def test_a_ducked_volume_does_not_stick(self):
        cmd, _pcm = keyclick._click_play_cmd(10, "x")
        self.assertIn("--property=state.restore-props=false", cmd)
        m = types.SimpleNamespace(_lock=mock.MagicMock(), _forced_sink="x", _target_sink=None, _proc=None, _proc_sink=None,
                                  _close_proc=mock.Mock())
        with mock.patch.object(keyclick.subprocess, "Popen") as popen:
            keyclick.ClickMixer._ensure_proc(m)
        self.assertIn("--property=state.restore-props=false", popen.call_args.args[0])

    def test_voices(self):
        def pitch(samples):
            return sum(1 for a, b in zip(samples, samples[1:], strict=False) if a < 0 <= b)
        v = keyclick.VOICES
        self.assertLess(pitch(v["minute"]), pitch(v["second"]))
        for name, samples in v.items():
            self.assertLess(max(map(abs, samples)), 32767, name)
            self.assertLess(abs(samples[-1]), 400, name)
        self.assertLess(len(v["minute"]) / keyclick.SAMPLE_RATE, 0.025)

    @unittest.skipUnless(sys.platform.startswith("linux"), "SOCK_SEQPACKET csak Linuxon")
    def test_the_stream_is_open_only_while_a_page_is_connected(self):
        with tempfile.TemporaryDirectory() as d:
            path, changes, heard = os.path.join(d, "x", "clicks.sock"), [], []
            srv = keyclick.ClickServer(lambda: changes.append(srv.connected()), lambda *a: heard.append(a), path)
            srv.start()
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            c = click_link.Clicks(path)
            c.open()
            c.play("minute", 0.5)
            c.play("ismeretlen")
            c.play("stop")
            self._wait(lambda: len(heard) == 2)
            self.assertEqual([h[0] for h in heard], ["minute", "stop"])
            c.close()
            self._wait(lambda: changes == [True, False])
            c.open()
            self._wait(srv.connected)
            srv.stop()
            c.play("minute")
            c.play("minute")
            self.assertIsNone(c.sock)

    def _wait(self, fn):
        end = time.monotonic() + 3
        while not fn() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(fn())

    def test_the_last_sound_still_fits_before_the_stream_closes(self):
        m = types.SimpleNamespace(_cond=mock.MagicMock(), _want_open=True, _last_needed=0.0, _keep_open_idle=3.0, _active=[])
        keyclick.ClickMixer.set_open(m, False, linger=0.3)
        now = time.monotonic()
        self.assertTrue(keyclick.ClickMixer._need_locked(m, now))
        self.assertFalse(keyclick.ClickMixer._need_locked(m, now + 0.35))


class PanelWays(unittest.TestCase):
    """A „zárás” és a „vissza egy lapot” két külön művelet."""

    def setUp(self):
        self.src = {n: pathlib.Path(_helpers.SRC, n).read_text(encoding="utf-8") for n in ("launcher.py", "quick_settings.py")}

    def test_back_steps_one_page_then_closes(self):
        import navigation
        for deep in (True, False):
            qs = mock.Mock()
            qs.is_visible.return_value, qs.go_back.return_value = True, deep
            app = types.SimpleNamespace(quick_settings=qs)
            me = types.SimpleNamespace(app=app, state=mock.Mock())
            self.assertTrue(navigation.NavigationController.handle_launcher_back(me, reason="gesture"))
            self.assertEqual(qs.close.called, not deep)

    def test_the_keyboard_button_closes_the_whole_panel(self):
        body = self.src["launcher.py"].split("def _close_qs(*_a):")[1].split("close_qs.connect(")[0]
        self.assertIn("qs.close()", body)
        self.assertNotIn("go_back", body)

    def test_the_settings_button_opens_settings_itself(self):
        body = self.src["quick_settings.py"].split("def _open_settings(self):")[1].split("def ")[0]
        self.assertIn('self.app.show("settings")', body)

    def test_the_old_power_popup_is_gone(self):
        for path in pathlib.Path(_helpers.SRC).glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(".power_menu", text, path.name)
            self.assertNotIn("PowerMenu", text, path.name)


if __name__ == "__main__":
    unittest.main()
