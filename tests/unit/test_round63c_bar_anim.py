#!/usr/bin/env python3
"""63c/2 – Animáció az alsó sávon és az Összes appban: nyitás, zárás, kitűzés, megszakítás, koppintás, kikapcsolt animáció."""
import _helpers  # noqa: F401

import types
import unittest
from unittest import mock

import apps_page
import bar_dock
import bar_dock_anim
import bar_layout
import bar_link


def _lay(pinned, extra=0, nav=False, ha=True, width=1280):
    return bar_layout.compute(width, 56, 1.0, "right", ha, nav=nav, apps=pinned, extra=extra)


class TestDockMotionLifecycle(unittest.TestCase):
    def test_open_and_close_unpinned_icon_and_separator(self):
        dm = bar_dock_anim.DockMotion()
        # Kezdeti 3 kitűzött app (első állapot mozgás nélkül)
        lay3 = _lay(3, 0)
        dm.sync(lay3, ["a", "b", "c"], ["ta", "tb", "tc"], 30, mids=["id:a", "id:b", "id:c"], animated=True)
        self.assertFalse(dm.busy)
        self.assertEqual(dm.sep_presence.v, 0.0)
        cx_c_before = dm.items["id:c"].cx.v
        right_before = dm.right.v

        # 1. Nyitás: 1 kitűzetlen app jelenik meg → buborék szélesedik, többi elcsúszik, ikon és elválasztó kinő
        lay4 = _lay(3, 1)
        dm.sync(lay4, ["a", "b", "c", "run:x"], ["ta", "tb", "tc", "tx"], 30,
                mids=["id:a", "id:b", "id:c", "id:x"], animated=True)
        dm.set_marks([0, 1, 0, 2], animated=True)
        self.assertTrue(dm.busy)
        self.assertEqual(dm.items["id:x"].presence.v, 0.0)
        self.assertEqual(dm.items["id:x"].scale, bar_dock_anim.ICON_MIN_SCALE)
        self.assertEqual(dm.sep_presence.v, 0.0)

        # Félidő (~100 ms): ikon részben kinőtt, buborék már szélesebb, elválasztó megjelenőben, c már balra csúszik
        dm.step(10.000)
        dm.step(10.100)
        self.assertTrue(dm.busy)
        self.assertGreater(dm.items["id:x"].presence.v, 0.3)
        self.assertLess(dm.items["id:x"].presence.v, 1.0)
        self.assertGreater(dm.items["id:x"].scale, bar_dock_anim.ICON_MIN_SCALE)
        self.assertLess(dm.items["id:x"].scale, 1.0)
        self.assertGreater(dm.sep_presence.v, 0.3)
        self.assertLess(dm.items["id:c"].cx.v, cx_c_before)
        self.assertGreater(dm.right.v, right_before)
        # Futásjel középről nyílik (0 < run < 1), kitűzött b ikonja nem változik (presence=1)
        self.assertGreater(dm.items["id:b"].run.v, 0.3)
        self.assertEqual(dm.items["id:b"].presence.v, 1.0)
        self.assertEqual(dm.items["id:b"].scale, 1.0)

        # Végállapot (250 ms után): minden megállt, számláló leáll
        dm.step(10.250)
        self.assertFalse(dm.busy)
        self.assertEqual(dm.items["id:x"].presence.v, 1.0)
        self.assertEqual(dm.items["id:x"].scale, 1.0)
        self.assertEqual(dm.sep_presence.v, 1.0)
        self.assertEqual(dm.items["id:x"].run.v, 1.0)
        self.assertEqual(dm.items["id:x"].front.v, 1.0)

        # 2. Bezárás (~180 ms): ikon összemegy és elhalványul, elválasztó eltűnik, végén törlődik
        dm.sync(lay3, ["a", "b", "c"], ["ta", "tb", "tc"], 30, mids=["id:a", "id:b", "id:c"], animated=True)
        self.assertTrue(dm.busy)
        self.assertTrue(dm.items["id:x"].exiting)
        dm.step(20.000)
        dm.step(20.090)
        self.assertTrue(dm.busy)
        self.assertIn("id:x", dm.items)
        self.assertLess(dm.items["id:x"].presence.v, 0.7)
        self.assertGreater(dm.items["id:x"].presence.v, 0.0)
        self.assertLess(dm.sep_presence.v, 0.7)
        self.assertGreater(dm.sep_presence.v, 0.0)
        # 200 ms múlva befejeződött: kilépő elem eltávolítva, elválasztó 0, mozgás megállt
        dm.step(20.200)
        self.assertFalse(dm.busy)
        self.assertNotIn("id:x", dm.items)
        self.assertEqual(dm.sep_presence.v, 0.0)
        self.assertAlmostEqual(dm.items["id:c"].cx.v, cx_c_before, places=3)

    def test_pin_and_unpin_slides_icon_across_separator_without_fading(self):
        dm = bar_dock_anim.DockMotion()
        # Kezdetben: 2 kitűzött (a, b) | 2 kitűzetlen (x, y)
        dm.sync(_lay(2, 2), ["a", "b", "run:x", "run:y"], ["ta", "tb", "tx", "ty"], 30,
                mids=["id:a", "id:b", "id:x", "id:y"], animated=True)
        dm.set_marks([0, 0, 1, 2], animated=False)
        y_start_cx = dm.items["id:y"].cx.v

        # y kitűzése: a, b, y | x (kulcs megváltozik run:y -> app_y, de mid marad id:y!)
        dm.sync(_lay(3, 1), ["a", "b", "app_y", "run:x"], ["ta", "tb", "ty", "tx"], 30,
                mids=["id:a", "id:b", "id:y", "id:x"], animated=True)
        dm.set_marks([0, 0, 2, 1], animated=True)
        it_y = dm.items["id:y"]
        self.assertFalse(it_y.exiting)
        self.assertTrue(it_y.crossed)
        self.assertEqual(it_y.presence.v, 1.0)
        self.assertEqual(it_y.run.v, 1.0)
        dm.step(1.000)
        dm.step(1.080)
        # Átcsúszik balra az elválasztó másik oldalára, végig látható (presence=1.0, scale=1.0)
        self.assertEqual(it_y.presence.v, 1.0)
        self.assertEqual(it_y.scale, 1.0)
        self.assertLess(it_y.cx.v, y_start_cx)
        # Átszelő ikon felülre rajzolódik
        self.assertIs(dm.paint_items()[-1], it_y)
        dm.step(1.250)
        self.assertFalse(dm.busy)
        self.assertFalse(it_y.crossed)

        # Levétel: y visszakerül a kitűzetlen oldalra (a, b | x, y)
        y_pinned_cx = it_y.cx.v
        dm.sync(_lay(2, 2), ["a", "b", "run:x", "run:y"], ["ta", "tb", "tx", "ty"], 30,
                mids=["id:a", "id:b", "id:x", "id:y"], animated=True)
        self.assertTrue(dm.items["id:y"].crossed)
        self.assertEqual(dm.items["id:y"].presence.v, 1.0)
        dm.step(2.000)
        dm.step(2.080)
        self.assertGreater(dm.items["id:y"].cx.v, y_pinned_cx)
        self.assertEqual(dm.items["id:y"].presence.v, 1.0)
        dm.step(2.250)
        self.assertFalse(dm.busy)

    def test_interrupted_rapid_open_close_and_simultaneous_two_apps(self):
        dm = bar_dock_anim.DockMotion()
        dm.sync(_lay(2, 0), ["a", "b"], ["ta", "tb"], 30, mids=["id:a", "id:b"], animated=True)

        # Nyitás, majd 60 ms múlva azonnali bezárás → onnan indul vissza, ahol tart
        dm.sync(_lay(2, 1), ["a", "b", "run:x"], ["ta", "tb", "tx"], 30, mids=["id:a", "id:b", "id:x"], animated=True)
        dm.step(5.000)
        dm.step(5.060)
        mid_p = dm.items["id:x"].presence.v
        self.assertTrue(0.1 < mid_p < 0.99)
        dm.sync(_lay(2, 0), ["a", "b"], ["ta", "tb"], 30, mids=["id:a", "id:b"], animated=True)
        self.assertAlmostEqual(dm.items["id:x"].presence.v, mid_p, places=5, msg="nem ugorhat visszafordításkor")

        # 50 ms múlva újranyitás + még egy app egyszerre → x visszanő onnan, ahol tart, y is belép
        dm.step(5.060)
        dm.step(5.110)
        re_p = dm.items["id:x"].presence.v
        self.assertTrue(0.0 < re_p < mid_p)
        dm.sync(_lay(2, 2), ["a", "b", "run:x", "run:y"], ["ta", "tb", "tx", "ty"], 30,
                mids=["id:a", "id:b", "id:x", "id:y"], animated=True)
        self.assertFalse(dm.items["id:x"].exiting)
        self.assertAlmostEqual(dm.items["id:x"].presence.v, re_p, places=5)
        self.assertEqual(dm.items["id:y"].presence.v, 0.0)

        # Végére érve minden aktív ikon 1.0, nincs félméretű vagy láthatatlan maradék
        dm.step(5.110)
        dm.step(5.400)
        self.assertFalse(dm.busy)
        self.assertEqual(set(dm.items), {"id:a", "id:b", "id:x", "id:y"})
        for it in dm.items.values():
            self.assertFalse(it.exiting)
            self.assertEqual(it.presence.v, 1.0)
            self.assertEqual(it.scale, 1.0)

    def test_hit_test_uses_visible_positions_and_blocks_exiting_icons(self):
        dm = bar_dock_anim.DockMotion()
        lay4 = _lay(3, 1)
        dm.sync(lay4, ["a", "b", "c", "run:x"], ["ta", "tb", "tc", "tx"], 30,
                mids=["id:a", "id:b", "id:c", "id:x"], animated=True)
        x_cx = dm.items["id:x"].cx.v

        # Bezárás közben x eltűnőben van → x helyére koppintva None, nem koppintható!
        lay3 = _lay(3, 0)
        dm.sync(lay3, ["a", "b", "c"], ["ta", "tb", "tc"], 30, mids=["id:a", "id:b", "id:c"], animated=True)
        dm.step(1.000)
        dm.step(1.050)
        self.assertTrue(dm.busy)
        self.assertIsNone(dm.hit_test(x_cx, lay3), "az eltűnő ikon nem lehet koppintható")
        # Aktív ikon a látható helyén koppintható
        c_vis = dm.items["id:c"].cx.v
        self.assertEqual(dm.hit_test(c_vis, lay3), "app2")
        # A többi buborék (pl. status) közben is működik
        st_x = lay3.bubbles["status"][0] + 10
        self.assertEqual(dm.hit_test(st_x, lay3), "status")

    def test_disabled_animations_switch_immediately_with_zero_busy(self):
        dm = bar_dock_anim.DockMotion()
        dm.sync(_lay(2, 0), ["a", "b"], ["ta", "tb"], 30, mids=["id:a", "id:b"], animated=False)
        dm.sync(_lay(2, 1), ["a", "b", "run:x"], ["ta", "tb", "tx"], 30, mids=["id:a", "id:b", "id:x"], animated=False)
        dm.set_marks([0, 1, 2], animated=False)
        self.assertFalse(dm.busy)
        self.assertEqual(dm.items["id:x"].presence.v, 1.0)
        self.assertEqual(dm.items["id:x"].run.v, 1.0)
        self.assertEqual(dm.sep_presence.v, 1.0)
        dm.sync(_lay(2, 0), ["a", "b"], ["ta", "tb"], 30, mids=["id:a", "id:b"], animated=False)
        self.assertFalse(dm.busy)
        self.assertNotIn("id:x", dm.items)
        self.assertEqual(dm.sep_presence.v, 0.0)


class TestMotionIdsAndFinalWindowTarget(unittest.TestCase):
    def test_motion_ids_match_across_pin_and_unpin(self):
        unpinned_calc = types.SimpleNamespace(
            key="run:win:org.gnome.calculator",
            cfg={"type": "app", "desktop_id": "org.gnome.Calculator.desktop", "name": "Számológép"},
            item={"kind": "app", "app_id": "org.gnome.Calculator", "package": ""},
        )
        pinned_calc = types.SimpleNamespace(
            key="app_12345678",
            cfg={"type": "app", "desktop_id": "org.gnome.Calculator.desktop", "name": "Számológép"},
            item=None,
        )
        unpinned_and = types.SimpleNamespace(
            key="run:android:com.android.chrome",
            cfg={"type": "android", "package": "com.android.chrome", "name": "Chrome"},
            item={"kind": "android", "package": "com.android.chrome"},
        )
        pinned_and = types.SimpleNamespace(
            key="android_abcdef01",
            cfg={"type": "android", "package": "com.android.chrome", "name": "Chrome"},
            item=None,
        )
        self.assertEqual(bar_dock.motion_ids([unpinned_calc]), bar_dock.motion_ids([pinned_calc]))
        self.assertEqual(bar_dock.motion_ids([unpinned_and]), bar_dock.motion_ids([pinned_and]))

    def test_bar_host_layout_returns_final_settled_position_immediately_on_dock_change(self):
        app = types.SimpleNamespace(
            _current_monitor_size=lambda: (1280, 720),
            settings_dict=lambda: {"display": {"bar_layout": "right"}},
            home_panel=object(),
            nav_mode=types.SimpleNamespace(on=True),
        )
        host = bar_link.BarHost(app, lambda *_: None, lambda: None, lambda *_: None)
        host._layout = _lay(3, 0, nav=False, ha=True)
        # Új kitűzetlen app érkezik: a sáv még nem küldött vissza layout-ot, de layout() már a véglegest adja!
        fake_ds = types.SimpleNamespace(dp=lambda n: int(n), current_ui_scale=lambda: 2 / 3)
        with mock.patch.dict("sys.modules", {"ds": fake_ds}):
            host.tell(dock={"keys": ["a", "b", "c", "run:x"], "pinned": 3, "px": 36, "sig": "0123456789abcdef"})
            got = host.layout()
        self.assertEqual(got.icons, 4)
        self.assertEqual(got.split, 3)
        # Ha a sáv válasza megérkezik, onnantól a mért elrendezést adja
        host._line('{"layout": ' + __import__("json").dumps(bar_layout.pack(got)) + '}')
        self.assertFalse(host._dock_pending)
        self.assertEqual(host.layout(), got)


class TestAppsPageRunningAnimationGuards(unittest.TestCase):
    def test_closed_all_apps_skips_updates_and_settles_stands(self):
        stand_a = mock.Mock()
        stand_b = mock.Mock()
        page = apps_page.AppsPage.__new__(apps_page.AppsPage)
        page._live = False
        page.m = types.SimpleNamespace(SETTINGS={})
        page._items = [
            {"stand": stand_a, "tile_cfg": {"type": "app", "desktop_id": "org.gnome.Calculator.desktop"}},
            {"stand": stand_b, "tile_cfg": {"type": "app", "desktop_id": "org.gnome.TextEditor.desktop"}},
        ]
        # Csukott Összes appnál semmi nem fut
        page.update_running_states([("org.gnome.Calculator", "Számológép")], animate=True)
        stand_a.mark.assert_not_called()
        stand_b.mark.assert_not_called()

        # Nyitva élőben átadja az animate jelzőt
        page._live = True
        page.update_running_states([("org.gnome.Calculator", "Számológép")], animate=True)
        stand_a.mark.assert_called_once_with(True, animate=True)
        stand_b.mark.assert_called_once_with(False, animate=True)

        # Bezáráskor minden álló futó jelanimáció leáll
        page.on_gone()
        self.assertFalse(page._live)
        stand_a.settle.assert_called_once()
        stand_b.settle.assert_called_once()


if __name__ == "__main__":
    unittest.main()
