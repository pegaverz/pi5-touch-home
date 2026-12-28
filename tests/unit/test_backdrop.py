"""Az Égbolt háttér (backdrop_sky.py) és az appsor (dock_layout.py) számai."""
import datetime
import types
import unittest

import _helpers  # noqa: F401, E402
import design
import dock_layout

try:
    import backdrop_sky as sky
except ImportError:                 # a jelenetek modulja a pycairo és a Pillow nélkül nem tölthető be
    sky = None

BUDAPEST = 47.4979, 19.0402


@unittest.skipIf(sky is None, "pycairo és Pillow kell hozzá")
class TestSky(unittest.TestCase):
    def pictures(self, day):
        """Hány új kép kell egy nap alatt, és melyik percekben."""
        start = datetime.datetime(*day, tzinfo=datetime.timezone.utc)
        last, out = None, []
        for minute in range(24 * 60):
            now = sky.look(design.sun_elevation(start + datetime.timedelta(minutes=minute), *BUDAPEST))
            if last is None or sky.apart(last, now) >= sky.CHANGE:
                last = now
                out.append(minute)
        return out

    def test_only_a_changing_sky_is_drawn(self):
        for day in ((2026, 12, 21), (2026, 6, 21)):
            times = self.pictures(day)
            self.assertLess(len(times), 320, day)
            self.assertGreater(len(times), 60, day)
            gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
            self.assertLessEqual(min(gaps), 2)                  # napkelte és napnyugta körül sűrűn
            self.assertGreater(max(gaps), 150)                  # délben és éjjel órákig semmi

    def test_steps_are_too_small_to_see(self):
        """Két egymás utáni perc ege között sincs ugrás."""
        for tenth in range(-200, 200):
            self.assertLess(sky.apart(sky.look(tenth / 10), sky.look(tenth / 10 + 0.17)), 0.05, tenth / 10)

    def test_horizon_is_under_the_top_of_the_icons(self):
        for height, row in ((664, 134), (545, 110), (745, 134)):
            h = sky.horizon(height, row)
            self.assertAlmostEqual(h, 0.81, delta=0.03)
            self.assertLess(h * height, height - row + 20)
        self.assertEqual(sky.horizon(0, 134), 0.81)

    def test_scene_gets_a_clear_sky_without_sun_or_text(self):
        v = sky.values(10.0, 0.81)
        self.assertEqual(len(v), 20)
        self.assertLess(v[2], -1)                               # az égitest messze a kép fölött
        self.assertEqual(v[12:18], (0.0,) * 6)

    def test_plain_gradient_has_the_colors_of_the_sky(self):
        from widget_scene import sky as color
        rows = sky.column(-20.0, 0.8, 100)
        self.assertEqual(len(rows), 400)
        for a, b in zip(rows[:3], color(0.005 / 0.8, -20.0), strict=True):
            self.assertAlmostEqual(a / 255, b, delta=0.01)
        self.assertLess(max(rows[-4:-1]), 12)

    def test_first_picture_is_small(self):
        for w, h in ((1280, 664), (1920, 996)):
            s = sky.coarse_scale(w, h)
            self.assertLessEqual(w * s * h * s, sky.COARSE_PX * 1.01)


class TestPaperSize(unittest.TestCase):
    def test_every_new_size_is_reported_once(self):
        """Induláskor a kijelző méretére készült kép nem maradhat a Kezdőlap alatt: percváltáskor elugrana a látóhatár."""
        try:
            import backdrop
        except (ImportError, ValueError):
            self.skipTest("GTK nélkül nem fut")
        got = []
        paper = types.SimpleNamespace(_size=None, _resized=lambda: got.append(paper._size))
        for size in ((1280, 664), (1280, 664), (1920, 996)):
            backdrop.Paper.do_size_allocate(paper, *size, -1)
        self.assertEqual(got, [(1280, 664), (1920, 996)])


class TestDock(unittest.TestCase):
    def test_sizes(self):
        icons = {n: dock_layout.row(n, 1280).icon for n in range(1, 13)}
        self.assertEqual([icons[n] for n in (1, 6, 7, 9, 10, 12)], [72, 72, 64, 64, 56, 56])
        self.assertEqual([dock_layout.row(n, 1280).gap for n in (4, 8)], [44, 26])

    def test_every_count_fits_at_every_size(self):
        for width, tight in ((1280, False), (1422, False), (1067, True), (985, True)):
            for n in range(1, 13):
                m = dock_layout.row(n, width, tight)
                with self.subTest(width=width, n=n):
                    self.assertLessEqual((n + 1) * m.cell + n * m.gap, width - 2 * dock_layout.MARGIN + 0.01)
                    self.assertGreaterEqual(m.gap, dock_layout.LEAST_GAP - 0.01)
                    self.assertGreaterEqual(m.cell, m.icon + 10)        # az érintési terület nagyobb az ikonnál

    def test_height_does_not_depend_on_the_apps(self):
        """Így a widgetek rácsa sem mozdul, ha egy app fel- vagy lekerül; az ikonok alja is ugyanott marad."""
        for tight in (False, True):
            rows = [dock_layout.row(n, 1280, tight) for n in range(1, 13)]
            self.assertEqual(len({m.height for m in rows}), 1)
            self.assertEqual(len({m.top + m.icon for m in rows}), 1)


if __name__ == "__main__":
    unittest.main()
