"""A Kezdőlap felső sávja (src/topbar.py): állapotok, helyszámítás, mozgás, processzormérés. GTK nélkül."""
import os
import re
import sys
import types
import unittest
from unittest import mock

from _helpers import SRC
from test_round5_threading import _load_class_methods

sys.path.insert(0, SRC)
import settings  # noqa: E402
import net_model
import topbar as tb  # noqa: E402


class TestLooks(unittest.TestCase):
    def test_wifi(self):
        on = tb.wifi_look("Vendég háló", 80, "ok")
        self.assertEqual((on.icon, on.mode, on.text, on.say), ("halozat", "on", "Vendég háló", "WiFi, csatlakozva: Vendég háló"))
        self.assertEqual([tb.wifi_look("A", s, "ok").icon for s in (0, 10, 40, 60)], ["wifi_0", "wifi_1", "wifi_2", "wifi_3"])
        lost, off, other = (tb.wifi_look(None, 0, s) for s in ("lost", "off", "ok"))
        self.assertEqual((lost.mode, lost.text), ("warn", "Nincs kapcsolat"))
        self.assertEqual([(x.mode, x.text) for x in (off, other)], [("none", "")] * 2, "kikapcsolva és kábelnél nincs jelzés")

    def test_bluetooth(self):
        two = tb.bt_look(["Hangszóró", "Fejhallgató"], "ok")
        self.assertEqual((two.text, two.extra, two.say), ("Hangszóró", "+1", "Bluetooth, csatlakozva: Hangszóró, Fejhallgató"))
        self.assertEqual(tb.bt_look(["Hangszóró"], "ok").extra, "")
        self.assertEqual([tb.bt_look([], s).mode for s in ("ok", "off", "lost")], ["none", "none", "warn"])

    def test_volume(self):
        self.assertEqual([(x.mode, x.text) for x in (tb.volume_look(45, False, "i"), tb.volume_look(0, False, "i"),
                                                     tb.volume_look(45, True, "i"), tb.volume_look(None, False, "i"))],
                         [("on", "45%"), ("grey", "0%"), ("grey", "Néma"), ("none", "")])

    def test_name_is_one_line(self):
        self.assertEqual(tb.wifi_look(" a\n b ", 80, "ok").text, "a b")


class TestLowPower(unittest.TestCase):
    """A határ a launcher.py-é; a körülötte ingadozó táp jelzése nem ugrálhat."""
    with open(os.path.join(SRC, "launcher.py"), encoding="utf-8") as _f:
        LIMIT = float(re.search(r"^LOW_VOLT = ([0-9.]+)", _f.read(), re.M).group(1))

    def run_values(self, *rows):
        p = tb.LowPower()
        return [p.feed(volt < self.LIMIT, fw, t) for t, volt, fw in rows]

    def test_normal_load_is_quiet(self):
        """Terhelés alatt 4,78–4,83 V a rendes: ettől soha nincs jelzés."""
        self.assertFalse(any(self.run_values(*[(i * 5, 4.78 + i % 6 / 100, False) for i in range(60)])))

    def test_really_low_twice_shows_it(self):
        self.assertEqual(self.run_values((0, 4.69, False), (5, 4.69, False)), [False, True])

    def test_one_dip_is_not_shown(self):
        rows = [(i * 5, 4.68 if i % 3 == 0 else 4.73, False) for i in range(40)]
        self.assertFalse(any(self.run_values(*rows)))

    def test_two_in_a_row_show_it_and_a_minute_hides_it(self):
        volts = [4.69, 4.68] + [4.72] * 5 + [4.69] + [4.73] * 14
        got = self.run_values(*[(i * 5, v, False) for i, v in enumerate(volts)])
        self.assertEqual(got, [False] + [True] * 19 + [False] * 2, "az újabb esés elölről kezdi a percet")

    def test_sparse_polls_on_the_home_page(self):
        """Rendes feszültségnél percenként mérünk: két ilyen mérés egy perc."""
        self.assertEqual(self.run_values((0, 4.6, False), (5, 4.6, False), (10, 4.75, False), (70, 4.75, False)), [False, True, True, False])

    def test_quick_repeat_is_not_a_confirmation(self):
        self.assertEqual(self.run_values((0, 4.6, False), (0.6, 4.6, False), (5, 4.6, False)), [False, False, True])

    def test_hidden_for_long(self):
        """App mögött nem mérünk: ami közben volt, nem számít sem megerősítésnek, sem rendes percnek."""
        self.assertEqual(self.run_values((0, 4.6, False), (900, 4.6, False), (905, 4.6, False), (910, 4.9, False), (2000, 4.9, False),
                                         (2060, 4.9, False)), [False, False, True, True, True, False])

    def test_firmware_flag_shows_at_once(self):
        self.assertEqual(self.run_values((0, 4.85, False), (5, 4.85, True), (10, 4.85, False), (70, 4.85, False)), [False, True, True, False])


class TestFit(unittest.TestCase):
    def test_long_name_gives_way_first(self):
        self.assertEqual(tb.shares([180, 60], 240), [180, 60])
        self.assertEqual(tb.shares([180, 60], 200), [140, 60])
        self.assertEqual(tb.shares([180, 170], 200), [100, 100])
        self.assertEqual(tb.shares([], 50), [])

    def test_names_shrink_before_the_rest(self):
        levels = [500, 380, 300]
        self.assertEqual(tb.fit(900, [180, 180], 90, levels), (0, [180, 180]))
        self.assertEqual(tb.fit(700, [180, 180], 90, levels), (0, [100, 100]))
        self.assertEqual(tb.fit(679, [180, 180], 90, levels), (1, [149, 150]))
        self.assertEqual(tb.fit(500, [180, 40], 90, levels), (2, [160, 40]))

    def test_nothing_sticks_out(self):
        for room in range(480, 1000, 7):
            n, got = tb.fit(room, [180, 120], 90, [500, 380, 300])
            self.assertLessEqual([500, 380, 300][n] + sum(got), room)


class TestTween(unittest.TestCase):
    def test_starts_at_the_first_frame_and_arrives(self):
        t = tb.Tween(0.0)
        self.assertTrue(t.to(10.0, 100))
        t.step(5.0)
        self.assertEqual(t.v, 0.0)
        t.step(5.05)
        self.assertTrue(5.0 < t.v < 10.0, "gyorsan indul")
        t.step(5.2)
        self.assertEqual((t.v, t.busy, t.step(5.3)), (10.0, False, False))

    def test_turns_back_from_where_it_is(self):
        t = tb.Tween((0.0, 1.0))
        t.to((1.0, 0.0), 100)
        t.step(0.0)
        t.step(0.03)
        mid = t.v
        t.to((0.0, 1.0), 100)
        t.step(0.04)
        self.assertEqual(t.v, mid)

    def test_same_goal_does_not_restart_and_zero_is_instant(self):
        t = tb.Tween(0.0)
        t.to(1.0, 100)
        self.assertFalse(t.to(1.0, 100))
        self.assertTrue(t.to(1.0, 0))
        self.assertEqual((t.v, t.busy), (1.0, False))

    def test_pulse(self):
        self.assertEqual((tb.pulse(0.0), tb.pulse(0.4), tb.pulse(1.0)), (0.0, 1.0, 0.0))


class TestCpu(unittest.TestCase):
    def load(self):
        self.t, self.v = 100.0, (0, 0)
        return tb.CpuLoad(read=lambda: self.v, clock=lambda: self.t)

    def after(self, c, sec, idle, total):
        self.t += sec
        self.v = self.v[0] + idle, self.v[1] + total
        c.sample()

    def test_newest_is_last(self):
        c = self.load()
        self.after(c, 1.0, 300, 400)
        self.after(c, 1.01, 0, 400)
        self.assertEqual(list(c.bars)[-3:], [None, 25.0, 100.0])
        self.assertEqual((len(c.bars), c.now), (30, 100.0))

    def test_gap_stays_empty(self):
        c = self.load()
        self.after(c, 1.0, 200, 400)
        self.after(c, 5.0, 100, 2000)
        self.assertEqual(list(c.bars)[-7:], [None, 50.0] + [None] * 5)
        self.after(c, 1.0, 100, 400)
        self.assertEqual(c.now, 75.0)
        self.after(c, 9999.0, 100, 400)
        self.assertEqual(set(c.bars), {None})

    def test_unreadable(self):
        c = self.load()
        self.v = None
        self.t += 1
        c.sample()
        self.assertIsNone(c.now)
        self.assertIsNone(tb.cpu_times("/nincs/ilyen"))

    def test_bar_height(self):
        self.assertEqual([tb.bar_height(v, 26, 2) for v in (None, 0, 50, 100)], [0, 2, 13, 26])


class TestSetting(unittest.TestCase):
    def test_off_by_default_and_kept(self):
        self.assertIs(settings.defaults()["display"]["cpu_graph"], False)
        for given, want in ((True, True), ("igen", False), (1, False)):
            got = settings._merge(settings.defaults(), {"display": {"cpu_graph": given}})
            self.assertIs(got["display"]["cpu_graph"], want)


class TestRadioQuestion(unittest.TestCase):
    """Amíg nem tudjuk, miért nincs kapcsolat, a kapszula a régi marad."""

    def setUp(self):
        self.asked = []
        env = {"pth_topbar": tb, "pth_netops": tb.pth_netops, "SETTINGS": {"audio": {"bt_last_mac": "AA"}},
               "run_async": lambda cmd, done, *_a: self.asked.append((cmd[0], done))}
        fns = _load_class_methods("launcher.py", "Launcher", ["_sync_radio_pills", "_radio_known", "_poll_radios"], env)
        self.app = a = types.SimpleNamespace(topbar=mock.Mock(), wifi_state=("Háló", 80), _bt_names=["Hangszóró"], _wired=False,
                                             _radio_on={"wifi": None, "bt": None}, _radio_asked=set(),
                                             net=net_model.NetModel(None, None))
        for name, fn in fns.items():
            setattr(a, name, types.MethodType(fn, a))
        a._poll_radios(True, True)

    def shown(self, name):
        return next((c.args[1].mode for c in reversed(self.app.topbar.show.call_args_list) if c.args[0] == name), None)

    def lose(self):
        self.app.topbar.reset_mock()
        self.app.wifi_state, self.app._bt_names = (None, 0), []
        self.app._poll_radios(False, False)
        self.app._sync_radio_pills()

    def test_lost_or_switched_off(self):
        for wifi, bt, want in (("wifi:disconnected\n", "Powered: yes", "warn"), ("wifi:unavailable\n", "Powered: no", "none")):
            self.setUp()
            self.lose()
            self.assertEqual((self.shown("wifi"), self.shown("bt")), (None, None), "hamis jelzés")
            for (name, done), out in zip(self.asked, (wifi, bt), strict=True):
                done(0, out, "")
                self.assertEqual(self.shown("wifi" if name == "nmcli" else "bt"), want)

    def test_wire_and_failed_question(self):
        self.lose()
        self.asked[0][1](0, "wifi:disconnected\nethernet:connected\n", "")
        self.asked[1][1](1, "", "hiba")
        self.assertEqual((self.shown("wifi"), self.shown("bt")), ("none", "none"))

    def test_asked_once_and_reconnect_wins(self):
        self.lose()
        self.app._poll_radios(False, False)
        self.assertEqual(len(self.asked), 2)
        self.app.wifi_state = ("Másik", 60)
        self.app._poll_radios(True, None)
        self.asked[0][1](0, "wifi:unavailable\n", "")
        self.assertEqual(self.shown("wifi"), "on")


if __name__ == "__main__":
    unittest.main()
