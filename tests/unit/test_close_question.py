"""Bezárás: a Kezdőlap csak a tényleg eltűnt ablak után jön; a kérdés elöl marad."""
import os
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401
import close_question
import navigation
import osk_proxy
import waybar_nav


def win(i, title="Dokumentum", app="org.gnome.TextEditor", **kw):
    return {"id": i, "identifier": f"id{i}", "app_id": app, "title": title, "minimized": False, "active": False, "maximized": True, **kw}


class FakeBus:
    """Csúcs -> (szerep, név, gyerekek)."""

    def __init__(self, tree):
        self.tree = tree

    def apps(self):
        return self.tree["apps"]

    def children(self, n):
        return self.tree[n][2]

    def role(self, n):
        return self.tree[n][0]

    def name(self, n):
        return self.tree[n][1]


class AskingTest(unittest.TestCase):
    def test_gtk4_dialog_inside_the_window(self):
        b = FakeBus({"apps": ["a"], "a": ("application", "", ["w"]), "w": ("window", "vers (Piszkozat) – Szövegszerkesztő", ["g"]),
                     "g": ("generic", "", ["d"]), "d": ("alert dialog", "", [])})
        ed, other = win(1, "vers (Piszkozat) – Szövegszerkesztő"), win(2, "Számológép")
        self.assertEqual(close_question.asking([ed, other], b), [ed])

    def test_chromium_title_differs_in_punctuation(self):
        b = FakeBus({"apps": ["a"], "a": ("application", "", ["f", "x"]), "f": ("frame", "Lap - Chromium", ["d"]),
                     "x": ("frame", "", []), "d": ("dialog", "", [])})
        w = win(1, "Lap -- Chromium", "chromium")
        self.assertEqual(close_question.asking([w], b), [w])

    def test_old_gtk_dialog_is_a_separate_window(self):
        b = FakeBus({"apps": ["a"], "a": ("application", "", ["f", "d"]), "f": ("frame", "Rajz", []), "d": ("alert", "Kérdés", [])})
        self.assertEqual(len(close_question.asking([win(1, "Rajz")], b)), 1)

    def test_window_without_dialog_is_not_a_question(self):
        b = FakeBus({"apps": ["a"], "a": ("application", "", ["f"]), "f": ("frame", "Rajz", ["g"]), "g": ("alert", "", [])})
        self.assertEqual(close_question.asking([win(1, "Rajz")], b), [])

    def test_dead_bus_means_we_do_not_know(self):
        b = close_question.Bus.__new__(close_question.Bus)
        b.conn = None
        with mock.patch.object(b, "_call", return_value=None):
            self.assertEqual(close_question.asking([win(1)], b), [])


class WaitTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        t = types.SimpleNamespace(monotonic=lambda: self.now, sleep=lambda s: setattr(self, "now", self.now + s))
        p = mock.patch.object(close_question, "time", t)
        p.start()
        self.addCleanup(p.stop)

    def _wait(self, targets, gone_at, asks=(), timeout=0.6):
        lw = lambda: [w for w in targets if self.now < gone_at.get(w["id"], 1e9)]  # noqa: E731
        return close_question.wait_closed(targets, timeout, list_fn=lw, ask_fn=lambda ws: [w for w in ws if w["id"] in asks])

    def test_plain_close_does_not_wait(self):
        self.assertEqual(self._wait([win(1)], {1: 0.015}), ([], []))
        self.assertLess(self.now, 0.05)

    def test_question_is_noticed_quickly(self):
        left, asks = self._wait([win(1)], {}, asks={1})
        self.assertEqual((len(left), len(asks)), (1, 1))
        self.assertLess(self.now, 0.1)

    def test_slow_close_is_left_over_but_not_asking(self):
        left, asks = self._wait([win(1)], {1: 3.0})
        self.assertEqual((len(left), asks), (1, []))

    def test_missing_identifier_is_not_a_closed_window(self):
        w = win(1)
        self.assertEqual(close_question.windows_left([w], [dict(w, identifier="")]), [w])
        self.assertEqual(close_question.windows_left([w], [win(2)]), [])


class CloseButtonTest(unittest.TestCase):
    """A valódi close_active: mit lát a felhasználó az X után."""

    def setUp(self):
        self.log = []
        self.wins = [win(1, active=True)]
        cover = types.SimpleNamespace(_layer_mode=True, cancel=lambda: self.log.append("takarás el"),
                                      reveal=lambda _g: self.log.append("kifutás"),
                                      show_cover=lambda **k: (self.log.append("kép" if k["texture"] else "ikon"), k["on_committed"](1)))
        app = types.SimpleNamespace(app_exit=cover, _toplevel_monitor_wins=self.wins, _show_raw=lambda p, **_k: self.log.append(p))
        self.nav = nav = navigation.NavigationController(app)
        nav.state.active_app = navigation.app_place("win:org.gnome.texteditor", app_id="org.gnome.TextEditor")

        class NowThread:
            def __init__(self, target, args=(), daemon=None):
                self.start = lambda: target(*args)
        self.left = ([], [])
        self.pair = (None, "")
        T = navigation.pth_toplevels
        for p in (mock.patch.dict(os.environ),
                  mock.patch.object(navigation, "threading", types.SimpleNamespace(Thread=NowThread)),
                  mock.patch.object(navigation, "GLib", types.SimpleNamespace(idle_add=lambda f, *a: f(*a))),
                  mock.patch.object(navigation.pth_fs_tr, "capture_region", return_value=(1, 1, b"abc")),
                  mock.patch.object(navigation.pth_fs_tr, "region_texture", side_effect=lambda s: s),
                  mock.patch.object(navigation.pth_close, "wait_closed", side_effect=lambda *_a, **_k: self.left),
                  mock.patch.object(T, "close_window", side_effect=lambda w: self.log.append(("zár", w["id"]))),
                  mock.patch.object(T, "minimize_matching_windows", side_effect=lambda _p: self.log.append("többi le")),
                  mock.patch.object(T, "set_window_maximized", side_effect=lambda *_a, **_k: self.log.append("teljes")),
                  mock.patch.object(T, "activate_window", side_effect=lambda w: self.log.append(("előre", w.get("id")))),
                  mock.patch.object(navigation.pth_pairs, "remove_pair", side_effect=lambda _i: self.log.append("pár vége")),
                  mock.patch.object(navigation.pth_pairs, "request_splitter_detach"),
                  mock.patch.object(navigation.pth_thumbs, "delete_thumb"),
                  mock.patch.object(navigation.pth_thumbs, "delete_window_thumbs"),
                  mock.patch.object(navigation.pth_android, "get_runtime_state", return_value={}),
                  mock.patch.object(navigation.pth_android, "get_open_packages", return_value=[]),
                  mock.patch.object(nav, "is_first_run", return_value=False),
                  mock.patch.object(nav, "_active_pair_for_fg", side_effect=lambda *_a, **_k: self.pair),
                  mock.patch.object(nav, "_focus_launcher_window"),
                  mock.patch.object(nav, "_is_osk_settling", return_value=False),
                  mock.patch.object(nav, "_hide_osk_if_open"),
                  mock.patch.object(nav, "persist_state")):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("PTH_TEST", None)

    def _windows(self, *wins):
        self.wins[:] = wins
        self.nav.on_windows_changed(list(wins))

    def test_plain_close_goes_home_after_the_window_is_gone(self):
        self.nav.close_active("dbus")
        self.assertEqual(self.log, ["kép", ("zár", 1), "többi le", "home", "kifutás"])
        self.assertIsNone(self.nav.state.active_app)

    def test_question_keeps_the_window_and_home_comes_after_the_answer(self):
        self.left = ([self.wins[0]], [self.wins[0]])
        self.nav.close_active("dbus")
        self.assertEqual(self.log, ["kép", ("zár", 1), "többi le", "takarás el"], "a Kezdőlap nem jön")
        self.assertIsNotNone(self.nav.state.active_app)
        self._windows(win(1, active=True))
        self.assertNotIn("home", self.log, "Mégse után marad")
        self._windows()
        self.assertIn("home", self.log, "Mentés vagy Elvetés után jön")

    def test_keyboard_gate_is_told_about_the_question(self):
        self.left = ([self.wins[0]], [self.wins[0]])
        self.nav.close_active("dbus")
        self.assertTrue(self.nav.question_open)
        self._windows()
        self.assertFalse(self.nav.question_open)

    def test_other_window_of_the_same_app_does_not_block_home(self):
        self.left = ([self.wins[0]], [])
        self.nav.close_active("dbus")
        self._windows(win(2, minimized=True))
        self.assertIn("home", self.log)

    def test_leaving_the_question_forgets_it(self):
        self.left = ([self.wins[0]], [self.wins[0]])
        self.nav.close_active("dbus")
        self._windows(win(1, minimized=True))
        self.assertEqual(self.nav._closing, [])

    def test_split_view(self):
        self.pair = ({"id": "p1", "left": {"identifier": "id1"}, "right": {"identifier": "id2"}}, "left")
        self.left = ([self.wins[0]], [self.wins[0]])
        self.nav.close_active("dbus")
        self.assertEqual(self.log, ["kép", ("zár", 1), "takarás el"], "a pár együtt marad")
        self.log.clear()
        self.left = ([], [])
        self.nav.close_active("dbus")
        self.assertNotIn("home", self.log)
        self.assertEqual(self.log[2:5], ["pár vége", "teljes", ("előre", None)])

    def test_questions_from_the_switcher_come_one_after_the_other(self):
        self.nav.app.app_switcher = types.SimpleNamespace(is_visible=lambda: False, close=lambda **_k: self.log.append("Appváltó el"))
        a, b = win(1, active=True), win(2, paired=True)
        self.wins[:] = [a, b]
        self.nav.show_questions([a, b])
        self.assertEqual(self.log[-5:], ["teljes", ("előre", 2), ("előre", 1), "többi le", "Appváltó el"])
        self._windows(b)
        self.assertEqual(self.log[-1], ("előre", 2))
        self.assertNotIn("home", self.log)
        self._windows()
        self.assertIn("home", self.log)

    def test_android_keeps_the_old_way(self):
        w = win(5, app="waydroid.com.x.y", active=True)
        with mock.patch.object(self.nav, "_close_target", return_value=(navigation.app_place("android:com.x.y", package="com.x.y"), w)), \
                mock.patch.object(self.nav, "_close_window") as new, mock.patch.object(self.nav, "_run_with_exit_cover") as old:
            self.nav.close_active("dbus")
        new.assert_not_called()
        old.assert_called_once()


class KeyboardGateTest(unittest.TestCase):
    """A „Mentés” gombra koppintva a visszatérő fókusz ne dobja fel a billentyűzetet."""

    def test_only_while_the_dialog_is_shown(self):
        w = win(1)
        with mock.patch.object(waybar_nav, "read_launcher_state", return_value={"asking": True}) as st, \
                mock.patch.object(close_question, "Bus") as bus, \
                mock.patch.object(close_question, "asking", return_value=[w]) as ask:
            self.assertTrue(osk_proxy._question_open(w))
            ask.return_value = []
            self.assertFalse(osk_proxy._question_open(w), "Mégse után a szövegre koppintva jöhet")
            bus.reset_mock()
            st.return_value = {"asking": False}
            self.assertFalse(osk_proxy._question_open(w))
            bus.assert_not_called()


if __name__ == "__main__":
    unittest.main()
