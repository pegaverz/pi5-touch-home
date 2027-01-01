#!/usr/bin/env python3
"""63b/3 – Kitűzetlen futó appok az alsó sávon: elrendezés, felismerés, stabil sorrend és műveletek."""
import _helpers  # noqa: F401

import ast
import itertools
import json
import os
import tempfile
import types
import unittest
from unittest import mock

import bar_dock
import bar_layout
import design
import settings

SIZES = [(w, h, s) for w, h in ((1280, 720), (1920, 1080)) for s in (0.9, 1.0, 1.1, 1.2)]
PINNED_TILES = [
    {"id": "calc", "type": "app", "desktop_id": "org.gnome.Calculator.desktop", "name": "Számológép", "enabled": True},
    {"id": "ha", "type": "webapp", "url": "http://homeassistant.local:8123", "name": "Otthon", "enabled": True},
    {"id": "yt", "type": "android", "package": "com.google.android.youtube", "name": "YouTube", "enabled": True},
]


def win(app_id, title="", wid=None, minimized=False, active=False):
    d = {"app_id": app_id, "title": title, "minimized": minimized, "active": active}
    if wid is not None:
        d["id"] = wid
    return d


class LayoutExtraApps(unittest.TestCase):
    def test_zero_extra_is_identical_to_before(self):
        for w, h, s in SIZES:
            f = h / 720 * s
            bar_h = design.dp(56, f / 1.5)
            for mode, ha, nav, apps in itertools.product(("right", "left"), (False, True), (True, False), (0, 3, 6)):
                a = bar_layout.compute(w, bar_h, f, mode, ha, nav=nav, apps=apps)
                b = bar_layout.compute(w, bar_h, f, mode, ha, nav=nav, apps=apps, extra=0)
                self.assertEqual(a, b)
                self.assertEqual((a.split, a.sep), (0, 0))
                self.assertIsNone(bar_layout.sep_x(a))

    def test_other_bubbles_never_move_or_shrink(self):
        for w, h, s in SIZES:
            f = h / 720 * s
            bar_h = design.dp(56, f / 1.5)
            for mode, ha, nav in itertools.product(("right", "left"), (False, True), (True, False)):
                base = bar_layout.compute(w, bar_h, f, mode, ha, nav=nav, apps=3, extra=0)
                base_other = {k: v for k, v in base.bubbles.items() if k not in ("apps", "dock")}
                for extra in (1, 3, 6, 12):
                    lay = bar_layout.compute(w, bar_h, f, mode, ha, nav=nav, apps=3, extra=extra)
                    other = {k: v for k, v in lay.bubbles.items() if k not in ("apps", "dock")}
                    self.assertEqual(other, base_other, (w, s, mode, ha, nav, extra))

    def test_separator_geometry_and_hit_zones_across_all_sizes(self):
        for w, h, s in SIZES:
            f = h / 720 * s
            bar_h = design.dp(56, f / 1.5)
            for mode, ha, nav, pinned, extra in itertools.product(
                ("right", "left"), (False, True), (True, False), (0, 1, 3, 6), (0, 1, 6),
            ):
                for icons, dot in ((0, 0), (3, 1)):
                    st_w = bar_layout.status_width(f, icons, dot)
                    lay = bar_layout.compute(w, bar_h, f, mode, ha, st_w, nav=nav, apps=pinned, extra=extra)
                    boxes = sorted(lay.bubbles.values())
                    for (x, _y, bw, _bh), (nx, *_rest) in zip(boxes, boxes[1:], strict=False):
                        self.assertGreaterEqual(nx - x - bw, int(8 * f), (w, s, mode, ha, nav, pinned, extra))
                    self.assertGreaterEqual(boxes[0][0], int(12 * f))
                    self.assertLessEqual(boxes[-1][0] + boxes[-1][2], w - int(12 * f))
                    if lay.icons:
                        cells = bar_layout.app_cells(lay)
                        self.assertEqual(len(cells), lay.icons)
                        for i in range(lay.icons):
                            r = bar_layout.app_rect(lay, i, design.dp(36, f / 1.5))
                            self.assertIsNotNone(r)
                            self.assertEqual(bar_layout.button_at(lay, r[0] + r[2] // 2), f"app{i}")
                        if lay.split:
                            sx = bar_layout.sep_x(lay)
                            self.assertIsNotNone(sx)
                            self.assertGreater(sx, cells[lay.split - 1][1])
                            self.assertLess(sx, cells[lay.split][0])
                            # Az elválasztónál sincs halott képpont a buborékon belül
                            self.assertIsNotNone(bar_layout.button_at(lay, int(sx)))
                        else:
                            self.assertIsNone(bar_layout.sep_x(lay))

    def test_pinned_always_has_priority_over_extra(self):
        # 1280x720, 1.2x, ha=True, nav=True: 6 kitűzött tölti ki a helyet → 0 kitűzetlen fér ki, a kitűzöttek nem csökkennek
        f = 1.2
        bar_h = design.dp(56, f / 1.5)
        only_pin = bar_layout.compute(1280, bar_h, f, "right", True, nav=True, apps=6, extra=0)
        with_ext = bar_layout.compute(1280, bar_h, f, "right", True, nav=True, apps=6, extra=4)
        self.assertEqual(only_pin.icons, 6)
        self.assertEqual(with_ext.icons, 6)
        self.assertEqual((with_ext.split, with_ext.sep), (0, 0))
        self.assertEqual(bar_layout.extra_capacity(1280, bar_h, f, "right", True, nav=True, pinned=6), 0)
        # Gesztusokkal (nav=False) viszont több hely szabadul fel, ott kiférnek kitűzetlen futó appok is
        gest_cap = bar_layout.extra_capacity(1280, bar_h, f, "right", True, nav=False, pinned=6)
        self.assertGreater(gest_cap, 0)

    def test_pack_unpack_preserves_split_and_sep_and_accepts_legacy(self):
        lay = bar_layout.compute(1280, 56, 1.0, "right", True, apps=3, extra=2)
        self.assertEqual(lay.split, 3)
        self.assertGreater(lay.sep, 0)
        raw = json.loads(json.dumps(bar_layout.pack(lay)))
        self.assertEqual(bar_layout.unpack(raw), lay)
        raw.pop("split")
        raw.pop("sep")
        legacy = bar_layout.unpack(raw)
        self.assertIsNotNone(legacy)
        self.assertEqual((legacy.split, legacy.sep), (0, 0))


class UnpinnedRecognition(unittest.TestCase):
    def test_excludes_pinned_own_and_system_windows(self):
        wins = [
            win("io.pi5touchhome.Launcher", "Kezdőképernyő", wid=1),
            win("io.pi5touchhome.Splitter", "", wid=2),
            win("io.pi5touchhome.Dialog", "Kérdés", wid=3),
            win("squeekboard", "", wid=4),
            win("waybar", "", wid=5),
            win("", "Üres", wid=6),
            win("org.gnome.Calculator", "Számológép", wid=7, active=True),     # kitűzve
            win("org.gnome.TextEditor", "jegyzet.txt", wid=8),                 # kitűzetlen
        ]
        got = bar_dock.unpinned_running(PINNED_TILES, {}, wins, [wins[-2]])
        self.assertEqual([g["key"] for g in got], ["run:win:org.gnome.texteditor"])
        self.assertFalse(got[0]["front"])

    def test_multi_window_app_collapses_to_one_icon(self):
        w1 = win("org.gnome.TextEditor", "egy.txt", wid=10, minimized=True)
        w2 = win("gnome-text-editor", "ketto.txt", wid=11, active=True)
        got = bar_dock.unpinned_running(PINNED_TILES, {}, [w1, w2], [w2])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["key"], "run:win:org.gnome.texteditor")
        self.assertEqual(len(got[0]["wins"]), 2)
        self.assertTrue(got[0]["front"])

    def test_split_pair_shows_both_apps_in_front(self):
        w1 = win("org.gnome.TextEditor", "egy.txt", wid=20, active=True)
        w2 = win("org.gnome.Nautilus", "Fájlok", wid=21)
        got = bar_dock.unpinned_running(PINNED_TILES, {}, [w1, w2], [w1, w2])
        self.assertEqual([(g["key"], g["front"]) for g in got], [
            ("run:win:org.gnome.texteditor", True),
            ("run:win:org.gnome.nautilus", True),
        ])

    def test_android_unpinned_and_closed_ghosts(self):
        wd = win("Waydroid", "Android", wid=30, active=True)
        # Nyitott csomagok: YouTube (kitűzve) + Spotify (kitűzetlen) + SystemUI (belső)
        got = bar_dock.unpinned_running(
            PINNED_TILES, {}, [wd], [wd],
            android_pkg="com.spotify.music",
            open_pkgs=["com.google.android.youtube", "com.spotify.music", "com.android.systemui"],
        )
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["key"], "run:android:com.spotify.music")
        self.assertEqual(got[0]["kind"], "android")
        self.assertTrue(got[0]["front"])
        # Üres open_pkgs = bezárt szellemablak → ne jelenjen meg
        ghost = bar_dock.unpinned_running(PINNED_TILES, {}, [wd], [], android_pkg="", open_pkgs=[])
        self.assertEqual(ghost, [])

    def test_android_settings_appears_as_running_app_and_hidden_stay_hidden(self):
        import android
        import android_header

        # 1. Android Beállítások egyedül nyitva (külön ablak és közös Waydroid ablak is)
        ws = win("waydroid.com.android.settings", "Beállítások", wid=40, active=True)
        got_alone = bar_dock.unpinned_running(
            PINNED_TILES, {}, [ws], [ws],
            android_pkg="com.android.settings",
            open_pkgs=["com.android.settings"],
        )
        self.assertEqual([(g["key"], g["package"], g["front"]) for g in got_alone], [
            ("run:android:com.android.settings", "com.android.settings", True),
        ])
        self.assertEqual(bar_dock.Dock._android_title("com.android.settings"), "Android beállítások")

        # 2. Android Beállítások + egy másik Android-app (mindkettő elöl is)
        wy = win("waydroid.com.google.android.youtube", "YouTube", wid=41, active=True)
        ws_bg = win("waydroid.com.android.settings", "Beállítások", wid=40, minimized=True)
        got_yt_front = bar_dock.unpinned_running(
            PINNED_TILES, {}, [wy, ws_bg], [wy],
            android_pkg="com.google.android.youtube",
            open_pkgs=["com.google.android.youtube", "com.android.settings"],
        )
        self.assertEqual([(g["package"], g["front"]) for g in got_yt_front], [("com.android.settings", False)])
        self.assertEqual(
            bar_dock.states(PINNED_TILES, {}, [wy, ws_bg], [wy], "com.google.android.youtube",
                            open_pkgs=["com.google.android.youtube", "com.android.settings"]),
            [0, 0, 2],
        )

        # Beállítások elöl, YouTube háttérben (közös Waydroid ablaknál is)
        wd = win("Waydroid", "Android", wid=42, active=True)
        got_set_front = bar_dock.unpinned_running(
            PINNED_TILES, {}, [wd], [wd],
            android_pkg="com.android.settings",
            open_pkgs=["com.android.settings", "com.google.android.youtube"],
        )
        self.assertEqual([(g["package"], g["front"]) for g in got_set_front], [("com.android.settings", True)])
        self.assertEqual(
            bar_dock.states(PINNED_TILES, {}, [wd], [wd], "com.android.settings",
                            open_pkgs=["com.android.settings", "com.google.android.youtube"]),
            [0, 0, 1],
        )

        # 3. Bezáráskor eltűnik (még ha a szellemablak még él is)
        got_closed = bar_dock.unpinned_running(
            PINNED_TILES, {}, [ws], [ws], android_pkg="", open_pkgs=[],
        )
        self.assertEqual(got_closed, [])

        # 4. Valódi belső rendszerfelületek továbbra is rejtve maradnak
        hidden_pkgs = [
            "com.android.systemui",
            "com.android.launcher3",
            *android.HIDDEN_INTERNAL_PACKAGES,
        ]
        got_hidden = bar_dock.unpinned_running(
            PINNED_TILES, {}, [wd], [wd],
            android_pkg="com.android.systemui",
            open_pkgs=hidden_pkgs,
        )
        self.assertEqual(got_hidden, [])

        # 5. Másik Android-appból átlépve a Beállítások bekerül az open_packages listába
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"PTH_ANDROID_STATE": os.path.join(d, "aw.json")}):
            android.set_runtime_state("com.google.android.youtube", "landscape",
                                      open_packages=["com.google.android.youtube"])
            self.assertTrue(android_header.sync_live_package("com.android.settings", now=100.0))
            self.assertEqual(android.read_running_state(),
                             ("com.android.settings", ["com.android.settings", "com.google.android.youtube"]))
            # Belső csomag soha nem kerül be
            self.assertFalse(android_header.sync_live_package("com.android.systemui", now=100.0))
            self.assertFalse(android_header.sync_live_package("com.android.launcher3", now=100.0))


class StableOrderTracker(unittest.TestCase):
    def _it(self, name, front=False):
        return {"key": f"run:win:{name}", "front": front}

    def test_new_goes_to_end_and_switching_never_reorders(self):
        tr = bar_dock.RunningTracker()
        got = tr.update([self._it("a", True)], 4)
        self.assertEqual([x["key"] for x in got], ["run:win:a"])
        got = tr.update([self._it("a"), self._it("b", True)], 4)
        self.assertEqual([x["key"] for x in got], ["run:win:a", "run:win:b"])
        # Váltás vissza a-ra: a sorrend nem ugrál!
        got = tr.update([self._it("a", True), self._it("b")], 4)
        self.assertEqual([x["key"] for x in got], ["run:win:a", "run:win:b"])
        # Új app (c) a végére kerül
        got = tr.update([self._it("a"), self._it("b"), self._it("c", True)], 4)
        self.assertEqual([x["key"] for x in got], ["run:win:a", "run:win:b", "run:win:c"])

    def test_overflow_keeps_most_recently_used_in_stable_order(self):
        tr = bar_dock.RunningTracker()
        tr.update([self._it("a", True)], 2)
        tr.update([self._it("a"), self._it("b", True)], 2)
        # Visszaváltunk a-ra → a frissebb, mint b
        tr.update([self._it("a", True), self._it("b")], 2)
        # Nyílik c: a és c a 2 legutóbb használt, és az eredeti [a, c] sorrendben maradnak
        got = tr.update([self._it("a"), self._it("b"), self._it("c", True)], 2)
        self.assertEqual([x["key"] for x in got], ["run:win:a", "run:win:c"])
        # Ha b kerül előre az Appváltóból → [b, c]
        got = tr.update([self._it("a"), self._it("b", True), self._it("c")], 2)
        self.assertEqual([x["key"] for x in got], ["run:win:b", "run:win:c"])
        # Ha c bezárul → [a, b] marad
        got = tr.update([self._it("a"), self._it("b", True)], 2)
        self.assertEqual([x["key"] for x in got], ["run:win:a", "run:win:b"])


class DockRunningBehavior(unittest.TestCase):
    def _make_dock(self, on=True, wins=None, tiles=None):
        told = []
        bar = types.SimpleNamespace(
            linked=True,
            tell=lambda **kw: told.append(kw),
            layout=lambda: bar_layout.compute(1280, 56, 1.0, "right", False, apps=len(tiles or []), extra=2),
        )
        nav = types.SimpleNamespace(
            _current_windows=lambda: list(wins or []),
            _active_pair_for_fg=lambda *_a, **_k: (None, None),
            minimize_active=mock.Mock(),
            close_active=mock.Mock(),
            commit_home_underneath=mock.Mock(),
        )
        tiles_mgr = types.SimpleNamespace(_save_and_sync=mock.Mock())
        app = types.SimpleNamespace(
            bar=bar,
            nav=nav,
            win=types.SimpleNamespace(get_renderer=lambda: object()),
            root_overlay=mock.MagicMock(),
            live_home=None,
            app_switcher=None,
            tiles_mgr=tiles_mgr,
            settings_frame=None,
            android_header=types.SimpleNamespace(mark_closed=mock.Mock()),
            panels_blocked=lambda: False,
            _close_small_popups=mock.Mock(),
            _current_monitor_size=lambda: (1280, 720),
            current_bar_layout=lambda: "right",
            current_ds_theme=lambda: "dark",
            nav_mode=types.SimpleNamespace(on=False),
            settings_dict=lambda: {"display": {"bar_apps": on}},
            _toplevel_monitor_wins=list(wins or []),
            launch_android_app=mock.Mock(),
        )
        m = types.SimpleNamespace(SETTINGS={"tiles": list(tiles or [])}, px=lambda n: n)
        with mock.patch.object(bar_dock.pth_link, "mode", return_value="own"):
            dock = bar_dock.Dock(app, m)
        return dock, app, m, told

    def test_tell_running_is_noop_when_apps_on_home(self):
        dock, _app, _m, told = self._make_dock(on=False, wins=[win("org.gnome.TextEditor", wid=1)])
        dock.sync = mock.Mock()
        dock.tell_running()
        dock.sync.assert_not_called()
        self.assertEqual(told, [])

    def test_tell_running_only_syncs_when_visible_extra_keys_change(self):
        w1 = win("org.gnome.TextEditor", "A", wid=1, active=True)
        dock, app, _m, told = self._make_dock(on=True, wins=[w1], tiles=[PINNED_TILES[0]])
        dock._sig = "abc"
        dock.tiles = {"calc": bar_dock.Tile(dock, "calc")}
        dock.tiles["calc"].cfg = PINNED_TILES[0]
        dock.tiles["calc"].index = 0
        sync_mock = mock.Mock()
        dock.sync = sync_mock
        # Először megjelenik az új kitűzetlen app → sync() kell
        dock.tell_running()
        sync_mock.assert_called_once()
        # Ha már benne van self.extra-ban és csak fókusz/minimalizálás változik → nincs sync(), csak run!
        sync_mock.reset_mock()
        et = bar_dock.Tile(dock, "run:win:org.gnome.texteditor", extra=True)
        et.index = 1
        et.item = {"key": "run:win:org.gnome.texteditor", "kind": "app", "app_id": "org.gnome.TextEditor",
                   "package": "", "wins": [w1], "front": True}
        dock.extra = {et.key: et}
        app._toplevel_monitor_wins = [win("org.gnome.TextEditor", "A", wid=1, minimized=True, active=False)]
        dock.tell_running()
        sync_mock.assert_not_called()
        self.assertEqual(told, [{"run": [0, 1]}])

    def test_index_for_resolves_pinned_and_extra_and_android(self):
        dock, _app, _m, _told = self._make_dock(on=True, tiles=[PINNED_TILES[0]])
        et_lin = bar_dock.Tile(dock, "run:win:org.gnome.texteditor", extra=True)
        et_lin.index = 1
        et_lin.item = {"kind": "app", "app_id": "org.gnome.TextEditor", "package": "", "wins": [win("org.gnome.TextEditor")]}
        et_and = bar_dock.Tile(dock, "run:android:com.spotify.music", extra=True)
        et_and.index = 2
        et_and.item = {"kind": "android", "app_id": "waydroid.com.spotify.music", "package": "com.spotify.music", "wins": []}
        dock.extra = {et_lin.key: et_lin, et_and.key: et_and}
        self.assertEqual(dock.index_for("org.gnome.Calculator", pinned_idx=0), 0)
        self.assertEqual(dock.index_for("gnome-text-editor"), 1)
        self.assertEqual(dock.index_for("waydroid.com.spotify.music", "com.spotify.music"), 2)
        self.assertIsNone(dock.index_for("org.unknown.App"))

    def test_hold_menu_pin_and_close_extra(self):
        w1 = win("org.gnome.TextEditor", "Jegyzet", wid=50, active=True)
        dock, app, m, _told = self._make_dock(on=True, wins=[w1], tiles=[dict(PINNED_TILES[0])])
        et = bar_dock.Tile(dock, "run:win:org.gnome.texteditor", extra=True)
        et.index = 1
        et.cfg = {"type": "app", "desktop_id": "org.gnome.TextEditor.desktop", "name": "Szövegszerkesztő"}
        et.item = {"key": et.key, "kind": "app", "app_id": "org.gnome.TextEditor", "package": "", "title": "Jegyzet",
                   "wins": [w1], "front": True}
        dock.extra = {et.key: et}
        fake_tiles = types.SimpleNamespace(active_tiles=lambda cfg: [t for t in cfg.get("tiles", []) if t.get("enabled", True)])
        with mock.patch.object(bar_dock, "pth_tiles", fake_tiles):
            name, sub, actions = dock._extra_menu(et)
            self.assertEqual(name, "Szövegszerkesztő")
            self.assertEqual(sub, "")
            self.assertEqual([(a[0], a[2]) for a in actions], [("Kitűzés", True), ("Bezárás", True)])
            # Kitűzés hozzáadja a csempékhez és szinkronizálja
            actions[0][3]()
            self.assertEqual(len(m.SETTINGS["tiles"]), 2)
            self.assertEqual(m.SETTINGS["tiles"][-1]["desktop_id"], "org.gnome.TextEditor.desktop")
            app.tiles_mgr._save_and_sync.assert_called_once()
            # Bezárás elöl lévő ablaknál nav.close_active-ot hív
            actions[1][3]()
            app.nav.close_active.assert_called_once_with(source="bar")

            # Maximum csempeszámnál a Kitűzés tiltott
            m.SETTINGS["tiles"] = [{"id": f"t{i}", "enabled": True} for i in range(settings.MAX_TILES)]
            _n2, sub2, acts2 = dock._extra_menu(et)
            self.assertIn("maximum", sub2.lower())
            self.assertFalse(acts2[0][2])
            self.assertTrue(acts2[1][2])

    def test_tap_extra_focuses_background_and_minimizes_front(self):
        w_bg = win("org.gnome.TextEditor", "Jegyzet", wid=60, minimized=True, active=False)
        dock, app, _m, _told = self._make_dock(on=True, wins=[w_bg], tiles=[dict(PINNED_TILES[0])])
        et = bar_dock.Tile(dock, "run:win:org.gnome.texteditor", extra=True)
        et.index = 1
        et.cfg = {"type": "app", "desktop_id": "org.gnome.TextEditor.desktop", "name": "Szövegszerkesztő"}
        et.item = {"key": et.key, "kind": "app", "app_id": "org.gnome.TextEditor", "package": "", "wins": [w_bg], "front": False}
        dock.extra = {et.key: et}
        with mock.patch.object(bar_dock.pth_toplevels, "activate_window") as act:
            dock._act_extra(et)
            act.assert_called_once_with(w_bg)
        # Most elöl van → lerakja
        w_fg = win("org.gnome.TextEditor", "Jegyzet", wid=60, minimized=False, active=True)
        app.nav._current_windows = lambda: [w_fg]
        dock._act_extra(et)
        app.nav.minimize_active.assert_called_once_with(source="bar")


class BarPinnedParsing(unittest.TestCase):
    def test_from_home_passes_pinned_and_supports_bar_apps_max(self):
        path = os.path.join(_helpers.SRC, "bar.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        ns = {
            "os": os,
            "json": json,
            "time": __import__("time"),
            "pth_layout": bar_layout,
            "pth_link": __import__("bar_link"),
            "GLib": types.SimpleNamespace(
                Bytes=types.SimpleNamespace(new=lambda b: b, new_from_bytes=lambda b, off, ln: b[off:off + ln]),
                timeout_add=lambda *_a: 1,
            ),
            "Gdk": types.SimpleNamespace(
                MemoryFormat=types.SimpleNamespace(B8G8R8A8_PREMULTIPLIED=0),
                MemoryTexture=types.SimpleNamespace(new=lambda w, h, _f, b, s: ("tex", w, h, b, s)),
            ),
            "OPEN_MS": 200,
        }
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Dock":
                exec(compile(ast.Module(body=[node], type_ignores=[]), path, "exec"), ns)  # noqa: S102
        Dock = ns["Dock"]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(bar_dock.pth_link, "icons_path", return_value=os.path.join(d, "bar-dock")):
            keys = [f"k{i}" for i in range(14)]
            sig = "0123456789abcdef"
            with open(os.path.join(d, "bar-dock"), "wb") as f:
                f.write(sig.encode("ascii") + b"\x01" * (len(keys) * 2 * 2 * 4))
            dock = Dock.__new__(Dock)
            dock.look = {}
            dock._changed = lambda: None
            dock.bar = types.SimpleNamespace(apps=[], icons=[], set_apps=mock.Mock(), live=("", False))
            dock._from_home(json.dumps({"dock": {"keys": keys, "pinned": 10, "px": 2, "sig": sig}}))
            dock.bar.set_apps.assert_called_once()
            got_keys, got_icons, got_pinned = dock.bar.set_apps.call_args.args
            self.assertEqual(len(got_keys), 14)
            self.assertEqual(len(got_icons), 14)
            self.assertEqual(got_pinned, 10)


if __name__ == "__main__":
    unittest.main()
