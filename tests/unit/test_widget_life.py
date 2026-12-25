#!/usr/bin/env python3
"""A Kezdőlap élősége, képkocka-órája és memóriája, és a részletablak mozgásának geometriája, GTK nélkül."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helpers  # noqa: E402,F401  (elkülönített HOME)
import widget_life as life  # noqa: E402
import widget_pose as P  # noqa: E402


class SightTest(unittest.TestCase):
    def setUp(self):
        self.sight = life.Sight()

    def test_seen_only_when_mapped_and_uncovered(self):
        for mapped, covered, want in ((True, False, True), (True, True, False), (False, False, False), (False, True, False)):
            self.assertEqual(self.sight.seen(mapped, covered, 1.0), want, (mapped, covered))

    def test_a_layer_shows_it_over_an_app(self):
        self.sight.layer = "élő kép"
        self.assertTrue(self.sight.seen(True, True, 1.0))
        self.sight.layer = None
        self.assertFalse(self.sight.seen(True, True, 1.0))

    def test_lives_ahead_of_showing_up_but_not_for_long(self):
        self.sight.soon(10.0)
        self.assertTrue(self.sight.seen(True, True, 10.0 + life.SOON_S / 2))
        self.assertFalse(self.sight.seen(True, True, 10.1 + life.SOON_S), "a mégsem előkerült Kezdőlap megáll")
        self.sight.soon(20.0)
        self.sight.gone()
        self.assertFalse(self.sight.seen(True, True, 20.1))

    def test_no_frames_means_it_is_hidden(self):
        """Alvó kijelző, eltakaró réteg: a kompozitor nem ad képkockát a kérésre."""
        self.sight.ask(1.0)
        self.assertTrue(self.sight.seen(True, False, 1.0 + life.STARVE_S / 2))
        self.assertFalse(self.sight.seen(True, False, 1.1 + life.STARVE_S))
        self.assertTrue(self.sight.starved)
        self.assertFalse(self.sight.seen(True, False, 100.0))
        self.sight.got()
        self.assertTrue(self.sight.seen(True, False, 100.1))

    def test_a_still_home_screen_is_not_hidden(self):
        self.sight.ask(1.0)
        self.sight.got()
        self.assertTrue(self.sight.seen(True, False, 500.0))


class FramesTest(unittest.TestCase):
    def setUp(self):
        self.host, self.asked = mock.Mock(), mock.Mock()
        self.host.add_tick_callback.return_value = 7
        self.frames = life.Frames(self.host, self.asked)

    def tick(self, t):
        return self.host.add_tick_callback.call_args.args[0](self.host, mock.Mock(get_frame_time=lambda: t * 1e6))

    def test_runs_until_everything_is_done(self):
        left = [2]
        self.frames.add(lambda now: left.append(now) or len(left) < 3)
        self.assertTrue(self.tick(1.0))
        self.assertFalse(self.tick(1.016), "üres listával az óra is megáll")
        self.assertEqual(left, [2, 1.0, 1.016])
        self.frames.add(lambda _now: False)
        self.assertEqual(self.host.add_tick_callback.call_count, 2)

    def test_the_layer_drives_it_while_it_covers(self):
        seen = []
        self.frames.add(lambda now: seen.append(now) or True)
        self.frames.lead(True)
        self.assertFalse(self.tick(1.0), "a takart ablak órája nem léptet")
        self.frames.beat(2.0)
        self.assertEqual(seen, [2.0])
        self.frames.lead(False)
        self.assertTrue(self.tick(3.0))
        self.assertEqual(seen, [2.0, 3.0])


class MemoryTest(unittest.TestCase):
    def test_far_pages_go_first_then_the_big_pictures(self):
        spare = [(life.BIG, 30, "nagy"), (life.FAR, 5, "távoli kicsi"), (life.FAR, 20, "távoli"), (life.BIG, 40, "nagyobb")]
        self.assertEqual(life.overflow(10, spare, 105), [])
        self.assertEqual(life.overflow(10, spare, 90), ["távoli"])
        self.assertEqual(life.overflow(10, spare, 80), ["távoli", "távoli kicsi"])
        self.assertEqual(life.overflow(10, spare, 50), ["távoli", "távoli kicsi", "nagyobb"])
        self.assertEqual(life.overflow(10, spare, 0), ["távoli", "távoli kicsi", "nagyobb", "nagy"], "a látszó sosem megy ki")

    def test_free_memory_is_optional(self):
        with mock.patch("builtins.open", side_effect=OSError):
            self.assertIsNone(life.free_memory())
        with mock.patch("builtins.open", mock.mock_open(read_data="MemTotal: 9 kB\nMemAvailable: 2 kB\n")):
            self.assertEqual(life.free_memory(), 2048)


class PoseTest(unittest.TestCase):
    """Kis, széles, magas és szélen álló kártyák, eltérő helyen lévő égitesttel."""
    CASES = [((24, 190, 610, 238), (140, 40, 1000, 560), face, big)
             for face in ((250, 128), (500, 200), (40, 60)) for big in ((594, 226), (120, 300), (900, 150))]
    CASES += [((24, 12, 298, 112), (140, 180, 1000, 300), (30, 80), (594, 140)), ((1200, 40, 700, 900), (460, 98, 1000, 800), (350, 700), (500, 300))]

    def test_starts_on_the_card_and_ends_in_place(self):
        for start, place, face, big in self.CASES:
            a, b = P.pose(0.0, start, place, face, big), P.pose(1.0, start, place, face, big)
            self.assertEqual((a.rect, a.face, a.foot), (start, (0.0, 0.0, 1.0), (0.0, 0.0, 1.0)))
            self.assertEqual((a.face_alpha, a.foot_alpha, a.text_alpha), (1.0, 1.0, 0.0))
            self.assertEqual((b.rect, b.face_alpha, b.foot_alpha, b.text_alpha), (place, 0.0, 0.0, 1.0))
            for got in (*b.big, *(v - w for v, w in zip(b.text, (0, 0, 1), strict=True))):
                self.assertAlmostEqual(got, 1.0 if got == b.big[2] else 0.0)

    def test_common_point_stays_common(self):
        for start, place, face, big in self.CASES:
            x, y, s = P.pose(0.0, start, place, face, big).big
            self.assertAlmostEqual(x + big[0] * s, face[0])
            self.assertAlmostEqual(y + big[1] * s, face[1])

    def test_no_gap_anywhere_on_the_way(self):
        """A nagy kép és a kártya képe végig kitölti a kivágást: üres sáv sosem látszik."""
        for start, place, face, big in self.CASES:
            for n in range(101):
                p = P.pose(n / 100, start, place, face, big)
                w, h = p.rect[2:]
                for (x, y, s), (iw, ih), alpha in ((p.big, place[2:], 1.0), (p.face, start[2:], p.face_alpha)):
                    if alpha > 0.0:
                        self.assertTrue(x < 0.01 and y < 0.01 and x + iw * s > w - 0.01 and y + ih * s > h - 0.01, (n, start, face, big, p))
                self.assertTrue(p.foot[2] * start[2] <= w + 0.01 and p.text[2] * place[2] <= w + 0.01, "a felirat nem csonkul")

    def test_texts_never_overlap(self):
        for n in range(101):
            p = P.pose(n / 100, *self.CASES[0])
            self.assertFalse(p.foot_alpha and p.text_alpha)
            self.assertFalse(p.face_alpha and p.text_alpha)

    def test_turning_back_is_shorter(self):
        self.assertEqual((P.seconds(0.0, 1.0), P.seconds(1.0, 0.0)), (P.OPEN_S, P.CLOSE_S))
        self.assertAlmostEqual(P.seconds(0.5, 0.0), P.CLOSE_S / 2)
        self.assertAlmostEqual(P.seconds(0.05, 0.0), P.CLOSE_S * P.LEAST, msg="a legrövidebb út sem ugrás")

    def test_window_fits_every_screen(self):
        for w, h, k in ((1280, 664, 1.0), (1920, 1016, 1.5), (3840, 2080, 3.0), (800, 440, 1.0)):
            (x, y, pw, ph), scale = P.fit(w, h, 1000, 560, k)
            self.assertTrue(x >= 0 and y >= 0 and x + pw <= w and y + ph <= h and scale <= k)
            self.assertAlmostEqual(pw / ph, 1000 / 560, delta=0.01)


if __name__ == "__main__":
    unittest.main()
