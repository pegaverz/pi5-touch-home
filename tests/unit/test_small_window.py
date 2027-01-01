"""Az ablakok kisebb mérete (src/small_window.py) és a labwc régiói. Wayland nélkül."""
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import _helpers

sys.path.insert(0, _helpers.SRC)
import android_header  # noqa: E402
import design  # noqa: E402
import display  # noqa: E402
import osk_layout  # noqa: E402
import small_window as sw  # noqa: E402
from test_templates import template  # noqa: E402

WORK = (1280, 664)


class FixTest(unittest.TestCase):
    def test_nearly_full_size_is_replaced(self):
        self.assertEqual(sw.fix_for((1279, 663), WORK, False), sw.KEY_SMALL)
        self.assertEqual(sw.fix_for((1160, 600), WORK, True), sw.KEY_SMALL)
        self.assertIsNone(sw.fix_for((1130, 660), WORK, False), "csak az egyik irányban nagy: a gazda mérete")

    def test_too_big_app_is_centered_only_the_first_time(self):
        self.assertEqual(sw.fix_for((845, 616), WORK, True), sw.KEY_CENTER)
        self.assertIsNone(sw.fix_for((845, 616), WORK, False), "azóta a gazda oda is húzhatta")
        self.assertIsNone(sw.fix_for((845, 438), WORK, True))

    def test_outer_size(self):
        self.assertEqual(sw.outer_size((844, 394), 44, False), (844, 438))
        self.assertEqual(sw.outer_size((967, 738), 44, True), (845, 616))


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.keys, self.sizes, self.osk = [], [], False
        self.s = sw.SmallWindows(lambda: (1280, 664, 44), lambda: self.osk)
        self.win = {"identifier": "a", "app_id": "app", "title": "x", "active": True, "maximized": True}

        class Now:
            def __init__(self, target, args, daemon):
                self.go = lambda: target(*args)

            def start(self):
                self.go()
        for p in (mock.patch.object(sw.threading, "Thread", Now), mock.patch.object(sw.time, "sleep", lambda _s: None),
                  mock.patch.object(sw.pth_toplevels, "press_key", self.keys.append),
                  mock.patch.object(sw.pth_event_log, "log_event"),
                  mock.patch.object(sw.pth_waybar_nav, "read_osk_state", lambda: {"open": False, "closed_at": 0.0}),
                  mock.patch.object(sw.pth_toplevels, "list_windows", lambda: [self.win]),
                  mock.patch.object(sw.pth_toplevels, "query_toplevel_size", self._size)):
            p.start()
            self.addCleanup(p.stop)

    def _size(self, identifier, timeout):
        return self.sizes.pop(0) if len(self.sizes) > 1 else self.sizes[0]

    def show(self, full, *sizes, **kw):
        self.sizes = list(sizes)
        self.win = dict(self.win, maximized=full, **kw)
        self.s.on_windows([self.win])

    def test_window_opened_before_the_rule(self):
        """A tárolt mérete szinte teljes: az app előbb arra vált, onnan a kétharmadra."""
        self.show(True, (1281, 621))
        self.show(False, (1281, 621), (1279, 619), (1279, 619), (844, 394))
        self.assertEqual(self.keys, ["s"])

    def test_normal_window_needs_nothing(self):
        self.show(True, (1281, 621))
        self.show(False, (1281, 621), (844, 394))
        self.assertEqual(self.keys, [])

    def test_waits_until_the_app_has_redrawn(self):
        self.show(True, (1280, 664))
        self.show(False, (1280, 664), (1280, 664), (967, 738))
        self.assertEqual(self.keys, ["u", "c"], "saját fejlécű app: ki a régióból, és középre")

    def test_slow_growth_from_a_half_keeps_the_owners_size(self):
        """A félről lassan növő ablak fél mérete nem lehet a „teljes”: a gazda kis mérete elveszne."""
        self.show(True, (629, 621), (629, 621), (629, 621), (1281, 621))
        self.show(False, (1281, 621), (1281, 621), (1281, 621), (907, 452))
        self.assertEqual(self.keys, [])

    def test_keyboard_is_not_the_owner(self):
        self.show(True, (1281, 621))
        self.osk = True
        self.show(False, (1281, 379))
        self.assertEqual(self.keys, [])

    def test_window_dragged_to_an_edge_is_left_alone(self):
        for size in ((638, 618), (638, 286)):
            self.show(True, (1281, 621))
            self.show(False, size)
        self.assertEqual(self.keys, [])
        self.assertNotIn("a", self.s._seen, "a saját kisebb méretében még nem volt")

    def test_own_header_app_returns_to_its_own_size_not_to_the_half(self):
        """A GNOME-app duplakoppintásra maga vált: a labwc a teljes méret előtti felét adná vissza."""
        self.s._seen.add("a")
        self.show(True, (1280, 664))
        self.show(False, (680, 704), (680, 704), (844, 560))
        self.assertEqual(self.keys, ["u"])

    def test_proxy_open_osk_protects_csd_window_even_when_busy_is_false(self):
        """Ha a proxy állapotfájlja szerint nyitva a billentyűzet (pl. auto_focus_blocked → reveal után,
        új D-Bus jel nélkül), a saját fejlécű appot sem veszi ki a billentyűzet régiójából."""
        self.show(True, (1280, 664))
        self.osk = False
        with mock.patch.object(sw.pth_waybar_nav, "read_osk_state", lambda: {"open": True, "closed_at": 0.0}):
            self.show(False, (1280, 664), (1280, 424), (1280, 424))
        self.assertEqual(self.keys, [])

    def test_android_and_fullscreen_are_left_alone(self):
        self.show(True, (1280, 720), app_id="waydroid.com.example")
        self.show(False, (1280, 720))
        self.show(True, (1281, 621), app_id="app")
        self.show(False, (1280, 720), fullscreen=True)
        self.assertEqual(self.keys, [])


class RegionTest(unittest.TestCase):
    def setUp(self):
        self.rc = ET.fromstring(re.sub("<!--[A-Z-]+-->", "", template("labwc/rc.xml")))
        self.regions = {r.get("name"): r for r in self.rc.iter("region")}

    def test_small_region_matches_the_module(self):
        r = self.regions["pth-small"]
        self.assertEqual([r.get(k) for k in ("x", "y", "width", "height")], [f"{sw.EDGE:.0%}"] * 2 + [f"{sw.SHARE:.0%}"] * 2)

    def test_every_used_region_exists(self):
        xml = display.osk_keybinds_xml(2 / 3, 1280, 720, 56, 44)
        used = {a.get("region") for root in (self.rc, ET.fromstring(f"<x>{xml}</x>")) for a in root.iter("action")
                if a.get("name") == "SnapToRegion"}
        self.assertEqual(used, set(self.regions))

    def test_keyboard_region_height(self):
        """A labwc újratöltése a régióhoz igazítja az ablakot: ennek minden méretben a mostani helye legyen, képpontra."""
        for w, h in ((1280, 720), (1920, 1080), (3840, 2160)):
            for factor in (0.9, 1.0, 1.1, 1.2):
                with self.subTest(h=h, factor=factor):
                    s = display.ui_scale(w, factor)
                    dock, bar = design.dp(design.SIZE["wb_height"], s), design.wm_metrics(s)["bar"]
                    xml = display.osk_keybinds_xml(s, w, h, dock, bar)
                    pct = display.osk_region_percent(xml, h, dock)
                    self.assertEqual((h - dock) * pct // 100, h - dock - osk_layout.kb_height(h, factor))

    def test_android_header_has_no_frame(self):
        self.assertNotRegex(android_header.build_header_css(2 / 3, "light"), r"border-(top|left|right|bottom)")
        self.assertNotRegex(re.search(r"\.ds-exit-hdr \{[^}]*background[^}]*\}", design.build_css(2 / 3)).group(0), "border")


if __name__ == "__main__":
    unittest.main()
