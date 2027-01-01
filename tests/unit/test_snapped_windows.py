"""71b: szélre húzott (fél, negyed) és kis ablakok: mi marad a helyén lerakáskor és bezáráskor, mit tesz a sáv ikonja, hova
megy az ablak a billentyűzet elől, és a labwc beállításai. Wayland nélkül."""
import os
import re
import sys
import threading
import types
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import _helpers

sys.path.insert(0, _helpers.SRC)
import bar_dock  # noqa: E402
import design  # noqa: E402
import display  # noqa: E402
import navigation  # noqa: E402
import osk_layout  # noqa: E402
import osk_proxy  # noqa: E402
import settings  # noqa: E402
import small_window  # noqa: E402
import toplevels  # noqa: E402
import window_motion as wm  # noqa: E402
from test_templates import template  # noqa: E402

WORK = (0.0, 0.0, 1280.0, 664.0)


def win(i, **kw):
    return {"id": i, "identifier": f"id{i}", "app_id": f"app.{i}", "title": f"Ablak {i}", "minimized": False, "active": False,
            "maximized": False, "fullscreen": False, **kw}


class SeenTest(unittest.TestCase):
    def test_what_is_seen_beside_the_front_window(self):
        a, b, low = win(1, active=True), win(2), win(3, minimized=True)
        home = win(9, app_id=toplevels.LAUNCHER_APP_ID)
        self.assertEqual(toplevels.seen_beside([home, a, b, low], a), [b])
        self.assertEqual(toplevels.seen_beside([a, low], a), [])
        for full in ({"maximized": True}, {"fullscreen": True}, {"app_id": "waydroid.com.pelda"}):
            self.assertEqual(toplevels.seen_beside([a, b], dict(a, **full)), [], full)
        self.assertEqual(toplevels.seen_beside([a, dict(b, maximized=True)], a), [dict(b, maximized=True)], "mögötte is látszik")

    def test_is_seen(self):
        a, b = win(1, active=True), win(2)
        self.assertTrue(toplevels.is_seen([a, b], b))
        self.assertTrue(toplevels.is_seen([a, b], a))
        self.assertFalse(toplevels.is_seen([dict(a, maximized=True), b], b), "a teljes méretű mögött")
        self.assertFalse(toplevels.is_seen([a, dict(b, minimized=True)], dict(b, minimized=True)))
        self.assertFalse(toplevels.is_seen([], b))


class MinimizeTest(unittest.TestCase):
    """A valódi `minimize_active`: egy ablak kerül le, vagy minden, és jön a Kezdőlap."""

    def _press(self, wins, lifted="", live_ok=True):
        log = []
        live = mock.Mock()
        live.busy.return_value = live.opening.return_value = live.moving.return_value = False
        live.press.side_effect = lambda _f: log.append("Kezdőlap") or True
        live.put_down.side_effect = lambda hide, done, _plain: (hide(), done(), live_ok)[2]
        app = types.SimpleNamespace(live_home=live, _toplevel_monitor_wins=list(wins))
        nav = navigation.NavigationController(app)
        with mock.patch.object(navigation.pth_toplevels, "minimize_window", side_effect=lambda w: log.append(w["id"])), \
                mock.patch.object(osk_proxy, "read_osk_lifted", return_value=lifted), \
                mock.patch.object(nav, "_hide_osk_if_open"):
            nav.minimize_active(source="titlebar")
        return log

    def test_only_the_one_when_others_are_seen(self):
        self.assertEqual(self._press([win(1, active=True), win(2)]), [1])
        self.assertEqual(self._press([win(2), win(1, active=True), win(3, maximized=True)]), [1], "az aktív, nem az első")

    def test_home_when_nothing_else_is_seen(self):
        self.assertEqual(self._press([win(1, active=True), win(2, minimized=True)]), ["Kezdőlap"])

    def test_home_from_full_size(self):
        self.assertEqual(self._press([win(1, active=True, maximized=True), win(2)]), ["Kezdőlap"])
        self.assertEqual(self._press([win(1, active=True), win(2)], lifted="id1"), ["Kezdőlap"],
                         "a billentyűzet fölé húzódott teljes méretű ablak nem kis ablak")

    def test_home_button_lowers_everything(self):
        nav = navigation.NavigationController(types.SimpleNamespace(live_home=None))
        self.assertTrue(nav.state.go_home()["minimize_all"])


class BarTest(unittest.TestCase):
    """Mit tesz a sáv ikonja az aktív, a látszó és a lerakott ablaknál."""

    def _dock(self, wins):
        d = bar_dock.Dock.__new__(bar_dock.Dock)
        live = mock.Mock()
        live.open.return_value = True
        d.app = types.SimpleNamespace(nav=mock.Mock(), live_home=live, app_switcher=None, panels_blocked=lambda: False,
                                      _close_small_popups=mock.Mock())
        d.app.nav._current_windows.return_value = wins
        d.m, d.tiles, d.extra, d.menu = types.SimpleNamespace(SETTINGS={}), {}, {}, None
        d.hide_menu, d._panels, d.rect = mock.Mock(), list, lambda _i: (0, 0, 1, 1)
        d._read_android_runtime = lambda _w: ("", [])
        return d, live

    def _tap(self, wins, target):
        d, live = self._dock(wins)
        item = next(it for it in bar_dock.unpinned_running([], {}, wins, d.front_windows(wins)) if it["app_id"] == target)
        tile = mock.Mock(key=item["key"], index=0, cfg={"name": "x"})
        tile.has_css_class.return_value = False
        with mock.patch.object(toplevels, "activate_window") as raised, mock.patch.object(bar_dock.pth_event_log, "log_event"):
            d._act_extra(tile)
        return ("le" if d.app.nav.minimize_active.called else "nyílik" if live.open.called else
                "előre" if raised.called else None)

    def test_active_visible_and_lowered(self):
        wins = [win(1, active=True), win(2), win(3, minimized=True)]
        self.assertEqual([self._tap(wins, f"app.{i}") for i in (1, 2, 3)], ["le", "előre", "nyílik"])

    def test_covered_window_opens_with_motion(self):
        self.assertEqual(self._tap([win(1, active=True, maximized=True), win(2)], "app.2"), "nyílik")

    def test_after_tapping_the_home_page_nothing_is_active(self):
        d, _live = self._dock([])
        self.assertEqual(d.front_windows([win(1), win(2)]), [])
        self.assertEqual(d.front_windows([win(1), win(2, minimized=True)]), [win(1)], "az egyetlen látszó ablakot lerakja")
        self.assertEqual(d.front_windows([win(1, maximized=True), win(2)]), [win(1, maximized=True)])


class KeyboardTest(unittest.TestCase):
    """A W-C-A-k / W-C-A-j parancsok: fél, negyed és teljes ablak minden méretnél."""

    @staticmethod
    def _xml(w, h, factor):
        s = display.ui_scale(w, factor)
        m = design.wm_metrics(s)
        dock = design.dp(design.SIZE["wb_height"], s)
        return ET.fromstring(f"<k>{display.osk_keybinds_xml(s, w, h, dock, m['bar'])}</k>"), m, dock

    def test_every_place_ends_exactly_above_the_keyboard(self):
        for factor, _name in settings.SIZE_STEPS:
            for w, h in ((1280, 720), (1920, 1080)):
                root, m, dock = self._xml(w, h, factor)
                up, _down = root.findall("keybind")
                seen = {}
                for act in up.findall(".//else/action[@name='If']"):
                    if act.find("then/action[@name='SnapToRegion']") is None:
                        continue
                    query = act.find("query").attrib
                    move = act.find("then/action[@name='MoveTo']")
                    sizes = [(int(a.get("width")), int(a.get("height"))) for a in act.findall(".//action[@name='ResizeTo']")]
                    seen[next(iter(query.values()))] = int(move.get("x")), int(move.get("y")), sizes
                self.assertEqual(set(seen), {"both", "left", "right", "down-left", "down-right"}, "a felső negyed elfér fölötte")
                b2 = 2 * m["border"]
                for place, (x, y, (bare, framed, full)) in seen.items():
                    with self.subTest(place=place, factor=factor, w=w):
                        for outer in (bare[1], framed[1] + b2, full[1] + m["bar"] + b2):
                            self.assertEqual(y + outer + osk_layout.kb_height(h, factor) + dock, h)
                        if place != "both":
                            self.assertEqual((bare[0], full[0] + b2), (w // 2, w // 2), "a saját szélességében")
                            self.assertEqual(x, w // 2 if place.endswith("right") else 0, "a saját oldalán")
                self.assertLessEqual((h - dock) // 2, h - dock - osk_layout.kb_height(h, factor), "a felső negyed nincs takarásban")

    def test_everything_returns_where_it_was(self):
        root, _m, _dock = self._xml(1280, 720, 1.0)
        down = root.findall("keybind")[1]
        back = {a.find("query").get("tiled_region"): a.find("then/action").attrib for a in down.findall("action[@name='ForEach']")}
        self.assertEqual(back, {"pth-osk": {"name": "Maximize"}, **{
            f"pth-osk-{e}": {"name": "SnapToEdge", "direction": e} for e in ("left", "right", "down-left", "down-right")}})


class AvoiderTest(unittest.TestCase):
    """A valódi WindowAvoider egy labwc-t utánzó ablakkal."""

    def setUp(self):
        self.keys, self.win, self.size = [], win(1, active=True), [640, 620]
        self.moved = (640, 354)         # amekkora a billentyűzet fölött lesz; None: a labwc a helyén hagyja
        self.home = (640, 620)
        fake = types.SimpleNamespace(
            list_windows=lambda: [dict(self.win)], active_window=toplevels.active_window, press_key=self._key,
            is_android_app_id=toplevels.is_android_app_id, query_toplevel_size=lambda **_k: tuple(self.size))
        p = mock.patch.object(osk_proxy, "pth_toplevels", fake)
        p.start()
        self.addCleanup(p.stop)
        self.av = osk_proxy.WindowAvoider()
        self.first = threading.Event()
        self.addCleanup(self._join)         # a következő próba ablakához már ne nyúljon senki

    @staticmethod
    def _join():
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.daemon:
                t.join(2)

    def _key(self, key, sleep_ms=0):
        self.keys.append(key)
        self.first.set()
        if key == "k" and self.moved:
            self.size[:], self.win["maximized"] = self.moved, False
        elif key == "j":
            self.size[:] = self.home

    def _open(self):
        self.av.on_osk_opened()
        self.assertTrue(self.first.wait(2))
        self._join()

    def test_half_window_goes_up_and_back(self):
        self._open()
        self.assertEqual((self.keys, self.av.ident, self.av.lifted_full()), (["k"], "id1", ""))
        self.assertTrue(self.av.start_restore())
        self.assertTrue(self.av.restore_done_ev.wait(2))
        self.assertEqual((self.keys, tuple(self.size)), (["k", "j"], self.home))

    def test_full_size_window_is_remembered(self):
        self.win["maximized"], self.size[:], self.home = True, (1280, 620), (1280, 620)
        self._open()
        self.assertEqual(self.av.lifted_full(), "id1")
        self.av.start_restore()
        self.assertEqual(self.av.lifted_full(), "")

    def test_free_small_window_stays_and_nobody_waits(self):
        self.moved = None
        self._open()
        self.assertEqual(self.keys, ["k", "k"], "egyszer próbálja újra, ha nem történt semmi")
        self.assertFalse(self.av.start_restore())
        self.assertEqual(self.keys, ["k", "k"])

    def test_lowered_or_covered_window_is_put_back_without_waiting(self):
        self._open()
        self.win.update(active=False, minimized=True)
        self.assertFalse(self.av.start_restore())
        self.assertTrue(self.av.restore_done_ev.wait(2))
        self.assertEqual(self.keys, ["k", "j"])

    def test_window_made_full_size_meanwhile_is_left_alone(self):
        self._open()
        self.win["maximized"] = True
        self.assertFalse(self.av.start_restore())
        self.assertEqual(self.keys, ["k"])

    def test_fast_close_cancels_the_retry(self):
        self.moved = None
        self.av.on_osk_opened()
        self.assertTrue(self.first.wait(2))
        self.av.start_restore()
        self.av.restore_done_ev.wait(2)
        threading.Event().wait(0.15)
        self.assertEqual(self.keys.count("k"), 1)

    def test_restored_without_animations(self):
        self._open()
        s = osk_proxy.SqueekboardProxySession(mock.Mock(), mock.Mock(), mock.Mock(), avoider=self.av)
        s.state, s.last_frame, s.kb_h, s.active_ls_id = "OPEN", (1280, 304, 5120, 0, b""), 304, 40
        pkt = osk_proxy.wl_msg(40, osk_proxy.LAYER_SURFACE_DESTROY)
        with mock.patch.object(osk_proxy, "animations_enabled", return_value=False), \
                mock.patch.object(osk_proxy, "_recv_wl", return_value=(pkt, [])), mock.patch.object(osk_proxy, "_send_wl"):
            s.handle_client()
        self.assertEqual(s.state, "IDLE")
        self.assertTrue(self.av.restore_done_ev.wait(2))
        self.assertEqual(self.keys, ["k", "j"])


class PlaceTest(unittest.TestCase):
    def test_halves_and_quarters(self):
        left, right = wm.half_rect("left", WORK), wm.half_rect("right", WORK)
        self.assertEqual((left, right), ((0.0, 0.0, 640.0, 664.0), (640.0, 0.0, 640.0, 664.0)))
        for rect in (left, right, (0, 332, 640, 332), (640, 0, 640, 332)):
            self.assertTrue(wm.is_tiled(rect, WORK), rect)
        for rect in (WORK, (100, 50, 640, 332), (0, 0, 700, 664)):
            self.assertFalse(wm.is_tiled(rect, WORK), rect)

    def test_measured_size_tells_a_tiled_window(self):
        for size in ((638, 618), (639, 619), (638, 286)):
            self.assertTrue(small_window.is_tiled_size(size, (1280, 664), 44), size)
        for size in ((844, 394), (638, 500), (1281, 621), (680, 704)):
            self.assertFalse(small_window.is_tiled_size(size, (1280, 664), 44), size)


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.rc = ET.fromstring(re.sub("<!--[A-Z-]+-->", "", template("labwc/rc.xml")))

    def _key(self, key):
        return next(k for k in self.rc.iter("keybind") if k.get("key") == key)

    def test_snapping(self):
        snap = self.rc.find("snapping")
        self.assertTrue(int(snap.find("range").get("outer")) >= 24 and snap.find("range").get("inner"))
        self.assertGreater(int(snap.findtext("cornerRange")), int(snap.find("range").get("outer")), "a sarok ujjal is megvan")
        self.assertLess(int(snap.findtext("cornerRange")) * 2, 1080 / 4, "a szél nagy része a fél")
        self.assertEqual((snap.findtext("overlay/enabled"), snap.findtext("topMaximize")), ("yes", "yes"))

    def test_menu_halves_are_the_same_as_dragging(self):
        for key, side in wm.KEY_HALF.items():
            act = self._key(f"W-C-A-{side}").find(".//action[@name='SnapToEdge']")
            self.assertEqual(act.get("direction"), key)

    def test_small_window_commands_leave_tiled_windows_alone(self):
        for key in "sc":
            act = self._key(f"W-C-A-{key}").find("action")
            self.assertIn({"tiled": "any"}, [q.attrib for q in act.findall("query")], key)
            self.assertIsNone(act.find("then"), "a kizárt ablakra semmi")

    def test_nothing_is_left_of_the_old_view(self):
        text = open(os.path.join(_helpers.REPO, "config.sh"), encoding="utf-8").read()
        live = text[text.index('put_file "$APP/labwc/menu.xml"'):]
        for word in ("splitter", "Splitter", "AllDesktops", "pth-left", "pth-right", "desk,", "Osztott"):
            self.assertNotIn(word, live.split("KEYBINDS=", 1)[0], word)

    def test_overlay_follows_theme_and_accent(self):
        self.addCleanup(design.use_accent, {})
        seen = set()
        for accent in ("mono", "cobalt"):
            design.use_accent({"display": {"accent": accent}})
            for theme in ("light", "dark"):
                rows = dict(ln.split(": ", 1) for ln in design.build_labwc_themerc(2 / 3, theme).splitlines() if ": " in ln and ln[0] != "#")
                pal = design.palette(theme)
                on = pal["on"]
                self.assertEqual((rows["snapping.overlay.edge.bg.color"], rows["snapping.overlay.edge.border.color"]),
                                 (on + design.SNAP_FILL, f"{on},{pal['on_fg']}"))
                self.assertEqual((rows["snapping.overlay.edge.bg.enabled"], rows["snapping.overlay.edge.border.enabled"]), ("yes", "yes"))
                seen.add(on)
        self.assertEqual(len(seen), 4, "téma- és színváltásra is változik")


if __name__ == "__main__":
    unittest.main()
