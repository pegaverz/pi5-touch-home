#!/usr/bin/env python3
"""Appok az alsó sávon (57b): hol van az appsor, melyik app fut és van elöl, mit tesz a koppintás."""
import _helpers  # noqa: F401

import types
import unittest
from unittest import mock

import bar_dock

TILES = [{"id": "a", "type": "app", "desktop_id": "org.pelda.A.desktop"}, {"id": "b", "type": "app", "desktop_id": "org.pelda.B.desktop"},
         {"id": "c", "type": "android", "package": "com.pelda.c"}]


def win(app_id, minimized=False, active=False):
    return {"app_id": app_id, "title": "", "minimized": minimized, "active": active}


class Place(unittest.TestCase):
    def test_where_the_row_lives(self):
        go = bar_dock.resolve_place
        self.assertFalse(go(False, True, "own", True), "kikapcsolva mindig a Kezdőlapon")
        self.assertTrue(go(True, True, "own", False))
        self.assertTrue(go(True, False, "own", True), "a sáv újraindulása alatt marad")
        self.assertFalse(go(True, False, "waybar", True), "a tartalék sávnál visszajön")
        self.assertFalse(go(True, False, "own", False), "csak a jelentkező saját sávra megy vissza")
        self.assertTrue(go(True, False, "", True), "induláskor a sáv még sehol")


class States(unittest.TestCase):
    def test_running_and_front(self):
        a, b = win("org.pelda.A", active=True), win("org.pelda.B", minimized=True)
        self.assertEqual(bar_dock.states(TILES, {}, [a, b], [a]), [2, 1, 0])
        self.assertEqual(bar_dock.states(TILES, {}, [], []), [0, 0, 0])
        droid = win("Waydroid", active=True)
        self.assertEqual(bar_dock.states(TILES, {}, [droid], [droid], "com.pelda.c"), [0, 0, 2])
        self.assertEqual(bar_dock.states(TILES, {}, [droid], [droid], "com.pelda.mas"), [0, 0, 0])

    def test_both_windows_of_a_pair_are_in_front(self):
        a, b = win("org.pelda.A", active=True), win("org.pelda.B")
        self.assertEqual(bar_dock.states(TILES, {}, [a, b], [a, b]), [2, 2, 0])

    def test_two_pinned_android_apps_only_front_is_state_2(self):
        tiles = [
            {"id": "aa", "type": "android", "package": "com.pelda.a"},
            {"id": "ab", "type": "android", "package": "com.pelda.b"},
        ]
        # Külön Waydroid ablakok: A elöl, B háttérben
        wa, wb = win("waydroid.com.pelda.a", active=True), win("waydroid.com.pelda.b", minimized=True)
        st_sep = bar_dock.states(tiles, {}, [wa, wb], [wa], "com.pelda.a", open_pkgs=["com.pelda.a", "com.pelda.b"])
        self.assertEqual(st_sep, [2, 1])
        self.assertEqual(bar_dock.decide(st_sep[0], False), "down")
        self.assertEqual(bar_dock.decide(st_sep[1], False), "open")

        # Közös Waydroid ablak: A aktív, B nyitva a háttérben
        wd = win("Waydroid", active=True)
        st_shared = bar_dock.states(tiles, {}, [wd], [wd], "com.pelda.a", open_pkgs=["com.pelda.a", "com.pelda.b"])
        self.assertEqual(st_shared, [2, 1])
        self.assertEqual(bar_dock.decide(st_shared[0], False), "down")
        self.assertEqual(bar_dock.decide(st_shared[1], False), "open")

    def test_pinned_and_unpinned_android_apps_and_closing_ghost(self):
        tiles = [{"id": "aa", "type": "android", "package": "com.pelda.a"}]
        wa = win("waydroid.com.pelda.a", active=True)
        wb = win("waydroid.com.pelda.b", minimized=True)
        # A (kitűzött) elöl, B (kitűzetlen) háttérben
        self.assertEqual(bar_dock.states(tiles, {}, [wa, wb], [wa], "com.pelda.a", open_pkgs=["com.pelda.a", "com.pelda.b"]), [2])
        extra = bar_dock.unpinned_running(tiles, {}, [wa, wb], [wa], android_pkg="com.pelda.a", open_pkgs=["com.pelda.a", "com.pelda.b"])
        self.assertEqual([(e["package"], e["front"]) for e in extra], [("com.pelda.b", False)])

        # B (kitűzetlen) elöl, A (kitűzött) háttérben – külön ablakkal és közös Waydroid ablakkal is
        wa_bg, wb_fg = win("waydroid.com.pelda.a", minimized=True), win("waydroid.com.pelda.b", active=True)
        self.assertEqual(bar_dock.states(tiles, {}, [wa_bg, wb_fg], [wb_fg], "com.pelda.b", open_pkgs=["com.pelda.a", "com.pelda.b"]), [1])
        extra_b = bar_dock.unpinned_running(tiles, {}, [wa_bg, wb_fg], [wb_fg], android_pkg="com.pelda.b", open_pkgs=["com.pelda.a", "com.pelda.b"])
        self.assertEqual([(e["package"], e["front"]) for e in extra_b], [("com.pelda.b", True)])

        wd = win("Waydroid", active=True)
        self.assertEqual(bar_dock.states(tiles, {}, [wd], [wd], "com.pelda.b", open_pkgs=["com.pelda.a", "com.pelda.b"]), [1])
        extra_sh = bar_dock.unpinned_running(tiles, {}, [wd], [wd], android_pkg="com.pelda.b", open_pkgs=["com.pelda.a", "com.pelda.b"])
        self.assertEqual([(e["package"], e["front"]) for e in extra_sh], [("com.pelda.b", True)])

        # Bezárás alatt álló Android-ablak (63c): már nincs open_pkgs-ben, ne legyen se elöl, se futó
        self.assertEqual(bar_dock.states(tiles, {}, [wa, wb], [wa], "com.pelda.a", open_pkgs=["com.pelda.b"]), [0])
        self.assertEqual(bar_dock.states(tiles, {}, [wd], [wd], "com.pelda.a", open_pkgs=["com.pelda.b"]), [0])
        self.assertEqual(bar_dock.states(tiles, {}, [wd], [wd], "com.pelda.a", open_pkgs=[]), [0])
        extra_cl = bar_dock.unpinned_running(tiles, {}, [wa, wb], [wa], android_pkg="com.pelda.a", open_pkgs=["com.pelda.b"])
        self.assertEqual([(e["package"], e["front"]) for e in extra_cl], [("com.pelda.b", False)])

    def test_tap(self):
        self.assertEqual([bar_dock.decide(s, False) for s in (0, 1, 2)], ["open", "open", "down"])
        self.assertEqual([bar_dock.decide(s, True) for s in (0, 1, 2)], ["open", "open", "back"])

    def test_keys_are_unique(self):
        self.assertEqual(bar_dock.keys_of([{"id": "x"}, {"id": "x"}, {"name": "Y"}, {}]), ["x", "x+", "Y", "app"])


class Taps(unittest.TestCase):
    def setUp(self):
        self.live = types.SimpleNamespace(state="idle", scenes=mock.Mock())
        self.live.scenes.busy.return_value = False
        bar = types.SimpleNamespace(linked=True, fallback=lambda: False, tell=mock.Mock())
        app = types.SimpleNamespace(bar=bar, live_home=self.live, settings_dict=lambda: {"display": {"bar_apps": True}})
        with mock.patch.object(bar_dock.pth_link, "mode", return_value="own"):
            self.dock = bar_dock.Dock(app, types.SimpleNamespace(SETTINGS={}))
        self.dock.tiles = {k: bar_dock.Tile(self.dock, k) for k in "ab"}
        self.did = []
        self.dock._act = lambda t: self.did.append(t.key)
        self.now = 100.0
        for name, fake in (("time", types.SimpleNamespace(monotonic=lambda: self.now)), ("GLib", mock.Mock())):
            p = mock.patch.object(bar_dock, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def test_second_tap_on_the_same_icon_is_the_same_move(self):
        for key, at in (("a", 100.0), ("a", 100.5), ("b", 100.55), ("a", 100.6), ("a", 101.3)):
            self.now = at
            self.dock.tap(key)
        self.assertEqual(self.did, ["a", "b", "a", "a"])

    def test_waits_for_the_picture_of_the_touch_reader(self):
        self.live.state = "armed"
        self.dock.tap("a")
        self.assertEqual(self.did, [])
        self.dock.lifted()
        self.dock.lifted()
        self.assertEqual(self.did, ["a"], "csak egyszer")

    def test_unknown_icon_or_the_row_on_the_home_page(self):
        self.dock.tap("nincs")
        self.dock.on = False
        self.dock.tap("a")
        self.assertEqual(self.did, [])

    def test_starting_app_is_told_once(self):
        self.dock.tiles["b"].add_css_class("launching")
        self.dock.app.bar.tell.assert_called_with(busy="b")
        self.dock.tiles["b"].remove_css_class("launching")
        self.dock.app.bar.tell.assert_called_with(busy="")


if __name__ == "__main__":
    unittest.main()
