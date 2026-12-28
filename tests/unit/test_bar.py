"""Az alsó sáv (56): a gombok helye, a régi beállítás átvétele, a hálózat ikonja, a felügyelő és a kapcsolat."""
import _helpers  # noqa: F401

import itertools
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import bar_layout
import bar_link
import bar_status
import bar_touch
import design
import settings

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../src")
SIZES = [(w, h, s) for w, h in ((1280, 720), (1920, 1080)) for s in (0.9, 1.0, 1.2)]


def every():
    """Minden elrendezés minden méretben, Otthon gombbal és nélküle, kevés és sok állapotikonnal."""
    for w, h, s in SIZES:
        f = h / 720 * s
        for mode in ("right", "left"):
            for ha in (False, True):
                for icons, dot in ((0, 0), (1, 0), (3, 1)):
                    yield f, w, bar_layout.compute(w, design.dp(56, f / 1.5), f, mode, ha, bar_layout.status_width(f, icons, dot))


class Layout(unittest.TestCase):
    def test_order(self):
        for mode, order in (("right", ["ha", "apps", "nav", "kb", "status"]), ("left", ["nav", "apps", "kb", "ha", "status"])):
            for ha in (True, False):
                lay = bar_layout.compute(1280, 56, 1.0, mode, ha)
                got = sorted(lay.bubbles, key=lambda n: lay.bubbles[n][0])
                self.assertEqual(got, [n for n in order if ha or n != "ha"])
                names = [n for n, _a, _b in lay.zones]
                i = names.index("back")
                self.assertEqual(names[i:i + 3], ["back", "home", "switcher"])

    def test_nothing_touches_and_every_button_is_big_enough(self):
        for f, w, lay in every():
            boxes = sorted(lay.bubbles.values())
            for (x, _y, bw, _h), (nx, *_rest) in zip(boxes, boxes[1:], strict=False):
                self.assertGreaterEqual(nx - x - bw, int(8 * f), (f, lay))
            self.assertGreaterEqual(boxes[0][0], int(12 * f))
            self.assertLessEqual(boxes[-1][0] + boxes[-1][2], w - int(12 * f))
            for name, a, b in lay.zones:
                self.assertGreaterEqual(b - a, int(56 * f), (name, f))

    def test_middle_is_centred_when_it_fits(self):
        for f, w, lay in every():
            x, _y, bw, _h = lay.bubbles["apps"]
            if abs(x + bw / 2 - w / 2) > 1:
                self.assertAlmostEqual(f * 1280 / w, 1.2, msg="csak a legnagyobb méreten csúszhat félre")

    def test_ha_does_not_move_the_others_in_the_default_layout(self):
        a, b = (bar_layout.compute(1280, 56, 1.0, "right", ha).bubbles for ha in (False, True))
        self.assertEqual({k: v for k, v in b.items() if k != "ha"}, a)

    def test_every_pixel_belongs_to_one_place(self):
        for _f, w, lay in every():
            gaps = bar_layout.gaps(lay)
            for x in range(0, w, 7):
                self.assertEqual(any(a <= x < b for a, b in gaps), bar_layout.button_at(lay, x) is None)
            for name, (x, _y, bw, _h) in lay.bubbles.items():
                got = bar_layout.button_at(lay, x + bw // 2)
                self.assertEqual(got, "home" if name == "nav" else name)

    def test_gap_between_two_buttons_goes_to_the_nearer(self):
        lay = bar_layout.compute(1280, 56, 1.0, "right")
        x, _y, w, _h = lay.bubbles["kb"]
        self.assertEqual([bar_layout.button_at(lay, x + w + i) for i in (1, 6)], ["kb", "status"])

    def test_navigation_can_be_left_out_and_the_middle_can_grow(self):
        lay = bar_layout.compute(1280, 56, 1.0, "right", True, nav=False, middle=("apps", "a", "b", "c"))
        self.assertNotIn("back", [n for n, _a, _b in lay.zones])
        first, last = lay.bubbles["apps"], lay.bubbles["c"]
        self.assertAlmostEqual((first[0] + last[0] + last[2]) / 2, 640, delta=1)

    def test_apps_fit_without_touching_anything(self):
        """1–12 app minden méretben, elrendezésben és állapot-buboréknál: semmi nem ér össze, senki nem lóg ki."""
        for w, h, s in SIZES:
            f = h / 720 * s
            for mode, ha, apps, (icons, dot) in itertools.product(("right", "left"), (True, False), (1, 6, 9, 12), ((0, 0), (1, 0), (3, 1))):
                bar_h = design.dp(56, f / 1.5)
                lay = bar_layout.compute(w, bar_h, f, mode, ha, bar_layout.status_width(f, icons, dot), apps=apps)
                boxes = sorted(lay.bubbles.values())
                for (x, _y, bw, _h), (nx, *_rest) in zip(boxes, boxes[1:], strict=False):
                    self.assertGreaterEqual(nx - x - bw, int(8 * f), (w, s, mode, ha, apps, lay))
                self.assertLessEqual(boxes[-1][0] + boxes[-1][2], w - int(12 * f))
                self.assertTrue(0 < lay.icons <= apps)
                spots = [bar_layout.app_rect(lay, i, design.dp(36, f / 1.5)) for i in range(lay.icons)]
                for i, (x, y, iw, ih) in enumerate(spots):
                    self.assertEqual(bar_layout.button_at(lay, x + iw // 2), f"app{i}")
                    self.assertTrue(0 <= y and y + ih <= bar_h)
                cells = [b - a for a, b in bar_layout.app_cells(lay)]
                self.assertGreaterEqual(min(cells), int(46 * f))
                self.assertLessEqual(max(cells), 52 * f + 1)
                self.assertIsNone(bar_layout.app_rect(lay, lay.icons, 36))
                self.assertIsNone(bar_layout.app_rect(lay, -1, 36))

    def test_logo_and_apps_share_one_bubble(self):
        """Elöl a logó, legalább 52 dp-n, utána hézag és átfedés nélkül az appok; a buborék egyik vége sem halott."""
        for (w, h, s), mode, ha, apps in itertools.product(SIZES, ("right", "left"), (True, False), (1, 3, 6, 12)):
            f = h / 720 * s
            lay = bar_layout.compute(w, design.dp(56, f / 1.5), f, mode, ha, apps=apps)
            self.assertNotIn("apps", lay.bubbles)
            x, y, bw, bh = lay.bubbles["dock"]
            logo = bar_layout.logo_box(lay)
            self.assertEqual(logo, (x, y, int(52 * f + 0.5), bh))
            zones = [z for z in lay.zones if z[0].startswith("app")]
            self.assertEqual([z[0] for z in zones], ["apps", *(f"app{i}" for i in range(lay.icons))])
            for (_n, _a, end), (_m, start, _b) in itertools.pairwise(zones):
                self.assertEqual(end, start)
            self.assertLessEqual(zones[0][1], x)
            self.assertGreaterEqual(zones[-1][2], x + bw)
            self.assertGreaterEqual(zones[0][2] - zones[0][1], 52 * f - 1)
            self.assertEqual(zones[0][2], x + logo[2])
            self.assertEqual(bar_layout.app_cells(lay)[-1][1] + int(4 * f + 0.5), x + bw)
            self.assertEqual(bar_layout.button_at(lay, x + logo[2] // 2), "apps")

    def test_alone_the_logo_keeps_its_own_button(self):
        for _f, _w, lay in every():
            self.assertEqual(bar_layout.logo_box(lay), lay.bubbles["apps"])

    def test_how_many_apps_fit(self):
        """`before`: a külön buborékkal ennyi fért ki; egyik méretben sem lehet kevesebb."""
        for size, ha, before, want in ((0.9, True, 12, 12), (1.0, True, 10, 10), (1.2, True, 5, 6),
                                       (0.9, False, 12, 12), (1.0, False, 12, 12), (1.2, False, 10, 11)):
            for (w, h), mode in itertools.product(((1280, 720), (1920, 1080)), ("right", "left")):
                f = h / 720 * size
                got = bar_layout.compute(w, design.dp(56, f / 1.5), f, mode, ha, apps=12).icons
                self.assertEqual(got, want, (w, size, mode, ha))
                self.assertGreaterEqual(got, before)

    def test_status_never_changes_the_number_of_apps(self):
        got = {(lay.icons, lay.bubbles["dock"][2]) for icons in range(4) for dot in (0, 1)
               for lay in [bar_layout.compute(1280, 56, 1.0, "right", True, bar_layout.status_width(1.0, icons, dot), apps=12)]}
        self.assertEqual(len(got), 1)

    def test_without_apps_nothing_changes(self):
        for _f, _w, lay in every():
            self.assertEqual((lay.icons, "dock" in lay.bubbles), (0, False))

    def test_survives_the_trip(self):
        lay = bar_layout.compute(1280, 56, 1.0, "left", True)
        self.assertEqual(bar_layout.unpack(json.loads(json.dumps(bar_layout.pack(lay)))), lay)
        lay = bar_layout.compute(1280, 56, 1.0, "left", True, apps=7)
        self.assertEqual(bar_layout.unpack(json.loads(json.dumps(bar_layout.pack(lay)))), lay)
        for bad in (None, {}, {"bubbles": {"a": "x"}, "zones": [], "width": 1}, []):
            self.assertIsNone(bar_layout.unpack(bad))


class Migration(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            return settings.load(path)["display"]

    def test_old_choice(self):
        for old, new in (("left", "left"), ("center", "right"), ("right", "right")):
            got = self.load({"setup_done": True, "display": {"nav_align": old}})
            self.assertEqual((got["bar_layout"], got["nav_align"]), (new, old))
        self.assertEqual(self.load({"setup_done": True, "display": {}})["bar_layout"], "left", "a régi alap a bal volt")
        self.assertEqual(self.load({})["bar_layout"], "right", "új telepítés")
        self.assertEqual(self.load({"display": {"nav_align": "left", "bar_layout": "right"}})["bar_layout"], "right")


class NetLook(unittest.TestCase):
    def test_icons(self):
        look = bar_status.net_look
        self.assertEqual(look(True, True, True, True, 80), ("net_cable", False))
        self.assertEqual([look(False, True, True, True, s)[0] for s in (0, 20, 40, 60, 90)],
                         ["wifi_0", "wifi_1", "wifi_2", "wifi_3", "halozat"])
        self.assertEqual(look(False, True, True, False, 0), ("wifi_off", True))
        self.assertEqual(look(False, True, False, False, 0), ("wifi_off", False), "kikapcsolva nem hiba")
        self.assertIsNone(look(False, False, True, False, 0))


class Fallback(unittest.TestCase):
    def test_watchers_are_only_woken_for_the_fallback_bar(self):
        import waybar_nav
        for mode, times in (("own", 0), ("waybar", 1), ("", 1)):
            with mock.patch.object(bar_link, "mode", return_value=mode), mock.patch.object(settings, "spawn_detached") as run, \
                    mock.patch.object(os, "getuid", return_value=1000, create=True):
                waybar_nav.notify_watchers()
                self.assertEqual(run.call_count, times, mode)

    def test_actions_inside_the_launcher_need_no_command(self):
        import waybar_nav
        with mock.patch.object(waybar_nav, "local_action", return_value=0) as act, mock.patch.object(subprocess, "run") as run:
            self.assertEqual(waybar_nav._activate_launcher_action("nav-return-origin", "x"), 0)
        act.assert_called_once_with("nav-return-origin", "x")
        run.assert_not_called()


@unittest.skipUnless(sys.platform == "linux" and shutil.which("flock"), "bash, flock kell hozzá")
class Supervisor(unittest.TestCase):
    """A bar-run.sh valódi futása, a sávok helyén bejegyzést író szkriptekkel."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.app, self.run_dir, self.home = (os.path.join(self.dir, n) for n in ("app", "run", "home"))
        for d in (self.app, self.run_dir, self.home + "/.config/pi5-touch-home", self.dir + "/bin"):
            os.makedirs(d)
        self.put("app/launcher.py", "import bar_link\n")
        self.put("app/VERSION", "1\n")
        self.put("app/display.py", "def stop_foreign_waybars():\n    pass\n")
        self.put("app/event_log.py", f"import sys\nopen({self.dir + '/log'!r}, 'a').write('esemény ' + ' '.join(sys.argv[1:]) + '\\n')\n")
        self.put("bin/waybar", f"#!/bin/sh\necho waybar >> {self.dir}/log\nexec sleep 30\n", 0o755)

    def put(self, name, text, mode=0o644):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, mode | stat.S_IRUSR)

    def bar(self, body):
        self.put("app/bar.py", f"import sys, time\nopen({self.dir + '/log'!r}, 'a').write('saját\\n')\n{body}\n")

    def log(self):
        try:
            with open(self.dir + "/log", encoding="utf-8") as f:
                return f.read().splitlines()
        except OSError:
            return []

    def start(self):
        proc = subprocess.Popen(["bash", os.path.join(SRC, "bar-run.sh")], stderr=subprocess.DEVNULL, start_new_session=True, env={
            **os.environ, "PTH_APP_DIR": self.app, "XDG_RUNTIME_DIR": self.run_dir, "HOME": self.home, "LABWC_PID": str(os.getpid()),
            "PATH": self.dir + "/bin:" + os.environ["PATH"]})
        self.addCleanup(lambda: (os.killpg(proc.pid, 15), proc.wait(5)))

    def until(self, what, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end and what not in self.log():
            time.sleep(0.05)
        return self.log()

    def test_three_quick_stops_start_the_fallback(self):
        self.bar("sys.exit(1)")
        self.start()
        got = self.until("waybar")
        self.assertEqual([ln for ln in got if ln in ("saját", "waybar")], ["saját"] * 3 + ["waybar"])
        self.assertIn("esemény --emit bar fallback bar-run ok=false rc=1", got)
        with open(self.run_dir + "/pi5-touch-home/bar-mode", encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "waybar")

    def test_slow_but_repeated_stops_start_the_fallback_too(self):
        self.bar("time.sleep(2.6)\nsys.exit(1)")          # három leállás már 5 mp-nél többet fed le
        self.start()
        got = self.until("waybar", 30)
        self.assertEqual([ln for ln in got if ln in ("saját", "waybar")], ["saját"] * 5 + ["waybar"])

    def test_asked_restart_is_not_a_failure(self):
        self.bar(f"n = open({self.dir + '/log'!r}).read().count('saját')\ntime.sleep(30) if n > 5 else sys.exit(0)")
        self.start()
        end = time.monotonic() + 8
        while time.monotonic() < end and self.log().count("saját") < 6:
            time.sleep(0.05)
        self.assertEqual(self.log(), ["saját"] * 6)

    def test_manual_choice_and_an_older_launcher_mean_waybar(self):
        self.bar("time.sleep(30)")
        for name, text in (("home/.config/pi5-touch-home/settings.json", '{"display": {"bar_waybar": true}}'), ("app/launcher.py", "import os\n")):
            with self.subTest(name):
                shutil.rmtree(self.run_dir + "/pi5-touch-home", True)
                if os.path.exists(self.dir + "/log"):
                    os.unlink(self.dir + "/log")
                self.put(name, text)
                self.start()
                self.assertEqual(self.until("waybar"), ["waybar"])
                self.put(name, "import bar_link\n" if name.endswith(".py") else "{}")

    def test_new_version_gets_a_new_chance(self):
        os.makedirs(self.run_dir + "/pi5-touch-home")
        self.put("run/pi5-touch-home/bar-fallback", "régi\n")
        self.bar("time.sleep(30)")
        self.start()
        self.assertEqual(self.until("saját"), ["saját"])


@unittest.skipUnless(hasattr(socket, "AF_UNIX") and hasattr(os, "getuid"), "helyi foglalat kell hozzá")
class KeyboardLink(unittest.TestCase):
    def test_the_bar_hears_the_keyboard_and_presses_its_button(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            pressed = []
            bt = bar_touch.BarTouch({"sw": 1280, "sh": 720, "bar_h": 56}, on_bar=pressed.append)
            with mock.patch.object(bt, "_open"):
                bt.start()
                with socket.socket(socket.AF_UNIX) as s:
                    s.settimeout(3)
                    s.connect(bar_touch.sock_path())
                    s.sendall(bar_touch.BAR_HELLO)
                    self.assertEqual(s.recv(16), b"0\n")
                    bt.tell_bar(True)
                    self.assertEqual(s.recv(16), b"1\n")
                    s.sendall(b"kb\nhold\nmas\n")
                    end = time.monotonic() + 3
                    while time.monotonic() < end and len(pressed) < 2:
                        time.sleep(0.01)
        self.assertEqual(pressed, ["kb", "hold"])


if __name__ == "__main__":
    unittest.main()
