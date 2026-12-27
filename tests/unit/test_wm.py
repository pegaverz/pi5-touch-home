"""Ablakkezelés (v0.3): labwc téma a dizájnrendszerből, fejléc-kiosztás és egérkötések,
Android teljes képernyő döntési logika, szélgesztusok – Pi és Wayland nélkül."""
import os
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET

import _helpers
import design
import fullscreen_watch
import waybar_nav

from test_templates import template

ICONS = os.path.join(_helpers.SRC, "icons")


def _sources():
    out = {}
    for _name, icon in design.WM_BUTTONS:
        with open(os.path.join(ICONS, icon + ".svg"), encoding="utf-8") as f:
            out[icon] = f.read()
    return out


def _themerc(text):
    d = {}
    for ln in text.splitlines():
        if ln.startswith("#") or ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        d[k.strip()] = v.strip()
    return d


class TestWmTheme(unittest.TestCase):
    def test_metrics_touch_targets(self):
        for s, w in ((2 / 3, 1280), (1.0, 1920)):
            m = design.wm_metrics(s)
            f = w / 1280.0
            # ≥ 44 dp érintési cél mindkét felbontáson (dp × 1,5 × UI_SCALE)
            self.assertGreaterEqual(m["btn_h"], round(44 * f) - 1)
            self.assertGreaterEqual(m["btn_w"], m["btn_h"])
            self.assertEqual(m["bar"], m["btn_h"])
        self.assertEqual(design.wm_metrics(2 / 3)["bar"], 44)
        self.assertEqual(design.wm_metrics(1.0)["bar"], 66)

    def test_all_buttons_fit_portrait_android_window(self):
        """Az álló Android-ablak (9:16) fejlécén is kifér az ikon + mind a 6 gombhely: a
        labwc a ki nem férő gombokat elhagyja (a ⛶ tűnne el először)."""
        import display
        for (w, h, dock), s in (((1280, 720, 59), 2 / 3), ((1920, 1080, 88), 1.0)):
            m = design.wm_metrics(s)
            pw = display.portrait_geometry(w, h, dock, bar_h=m["bar"])[0]
            slots = len(design.WM_LAYOUT.replace(":", ",").split(","))
            need = 2 * m["pad_x"] + slots * m["btn_w"] + (slots - 2) * m["gap"] + 2 * m["border"]
            self.assertLessEqual(need, pw, f"{w}x{h}: {need} px kell, az álló ablak {pw} px")

    def test_themerc_values_and_contrast(self):
        for tname in ("light", "dark"):
            t = _themerc(design.build_labwc_themerc(2 / 3, tname))
            self.assertEqual(t["window.button.height"], "44")
            self.assertEqual(t["window.titlebar.padding.height"], "0")
            self.assertEqual(t["window.label.text.justify"], "left")
            # nincs beragadó (érintés utáni) kiemelés a gombokon
            self.assertEqual(t["window.button.hover.bg.color"], "#00000000")
            for k, v in t.items():
                if k.endswith(".color") and k != "window.button.hover.bg.color":
                    self.assertRegex(v, r"^#[0-9a-f]{6}$", k)
            act, ina = t["window.active.title.bg.color"], t["window.inactive.title.bg.color"]
            self.assertGreaterEqual(design.contrast(t["window.active.label.text.color"], act), 7.0)
            self.assertGreaterEqual(design.contrast(t["window.inactive.label.text.color"], ina), 4.5)
            # félképernyőn a keret és a felirat mutatja a fókuszt
            self.assertGreaterEqual(design.contrast(t["window.active.border.color"], act), 3.0)
            self.assertGreaterEqual(design.contrast(t["window.active.border.color"], t["window.inactive.border.color"]), 3.0)
            # ikon (nem szöveg) az aktív fejlécen ≥ 3:1 (WCAG 1.4.11)
            self.assertGreaterEqual(
                design.contrast(t["window.active.button.unpressed.image.color"], act), 3.0)
            self.assertGreaterEqual(
                design.contrast(t["window.inactive.button.unpressed.image.color"], ina), 3.0)

    def test_button_files(self):
        files = design.wm_button_files(_sources(), 2 / 3, "light")
        for name, _icon in design.WM_BUTTONS:
            for st in ("active", "inactive"):
                self.assertIn(f"{name}-{st}.svg", files)
                # a hover kép az alappal azonos → a labwc nem rajzol kiemelést
                self.assertEqual(files[f"{name}_hover-{st}.svg"], files[f"{name}-{st}.svg"])
        for fname, svg in files.items():
            self.assertNotIn("currentColor", svg, fname)
            self.assertIn('width="48" height="44"', svg, fname)
            ET.fromstring(svg)
        pal = design.palette("light")
        self.assertIn(pal["fg"], files["close-active.svg"])
        self.assertIn(pal["dim"], files["close-inactive.svg"])

    def test_icons_drawn_on_24_grid(self):
        for icon in set(i for _n, i in design.WM_BUTTONS):
            with open(os.path.join(ICONS, icon + ".svg"), encoding="utf-8") as f:
                svg = f.read()
            self.assertIn('viewBox="0 0 24 24"', svg)
            self.assertIn("currentColor", svg)
            ET.fromstring(svg)


class TestWmTemplates(unittest.TestCase):
    def _rc(self):
        tpl = template("labwc/rc.xml")
        return ET.fromstring(tpl.replace("<!--APP-KEYBINDS-->", "")
                             .replace("<!--ANDROID-KEYBINDS-->", "")
                             .replace("<!--ANDROID-WINDOW-RULES-->", ""))

    def test_theme_and_layout(self):
        root = self._rc()
        theme = root.find("theme")
        self.assertEqual(theme.findtext("name"), design.WM_THEME_NAME)
        self.assertEqual(theme.findtext("titlebar/layout"), design.WM_LAYOUT)
        self.assertEqual(theme.findtext("titlebar/showTitle"), "yes")
        fonts = {f.get("place"): f for f in theme.findall("font")}
        self.assertEqual(fonts["ActiveWindow"].findtext("name"), design.FONT)
        # labwc: minden azonosító legfeljebb egyszer, pontosan egy kettőspont
        ids = re.split(r"[:,]", design.WM_LAYOUT)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(design.WM_LAYOUT.count(":"), 1)
        self.assertTrue(design.WM_LAYOUT.endswith(",menu,close"), "a Bezárás előtt üres rés")

    def _ctx(self, name):
        root = self._rc()
        for c in root.iter("context"):
            if c.get("name") == name:
                return c
        self.fail(f"nincs <context name={name!r}>")

    def _key(self, key):
        return next(k for k in self._rc().iter("keybind") if k.get("key") == key)

    def test_button_bindings(self):
        def acts(c):
            return [a.get("name") for a in c.iter("action")]
        cmds = lambda c: [a.get("command") for a in c.iter("action")]  # noqa: E731
        self.assertIn("/opt/pi5-touch-home/window-size.sh full", cmds(self._ctx("Shade")))
        self.assertIn("ToggleFullscreen", acts(self._key("W-C-A-f")), "ha a felület nem fut")
        self.assertIn("Maximize", acts(self._key("W-C-A-m")))
        half = self._ctx("AllDesktops")
        self.assertEqual(acts(half), ["If", "None", "Execute"])
        exec_act = next(a for a in half.iter("action") if a.get("name") == "Execute")
        self.assertIn("window-size.sh split", exec_act.get("command"))
        self.assertEqual(set(acts(self._ctx("WindowMenu"))), {"None"})
        self.assertIn("ShowMenu", acts(self._ctx("Icon")))
        # a meglévő működés marad: címsor húzás + duplakopp, Android ▢ = álló / fekvő
        title = self._ctx("Title")
        self.assertIn("Move", acts(title))
        for ctx in (title, self._ctx("Maximize")):          # a futó felület vált, mozgással
            self.assertIn("/opt/pi5-touch-home/window-size.sh", [a.get("command") for a in ctx.iter("action")])
        pick = next(a for a in self._key("W-C-A-t").iter("action") if a.find("query[@maximized='both']") is not None)
        self.assertEqual([pick.find(b + "/action").get("name") for b in ("then", "else")], ["UnSnap", "Maximize"],
                         "a régió ne ragadjon az ablakon")
        self.assertIn("nav.py close", ET.tostring(self._ctx("Close"), encoding="unicode"))
        self.assertIn("nav.py minimize", ET.tostring(self._ctx("Iconify"), encoding="unicode"))

    def test_resize_snapping_and_launcher_unchanged(self):
        root = self._rc()
        self.assertEqual(root.findtext("resize/minimumArea"), "36")
        self.assertEqual(root.findtext("snapping/topMaximize"), "yes")
        rules = [r for r in root.iter("windowRule")]
        launcher = [r for r in rules if r.get("title") == "Kezdőképernyő"][0]
        self.assertEqual(launcher.get("fixedPosition"), "yes")
        self.assertIn("ToggleAlwaysOnBottom", [a.get("name") for a in launcher.iter("action")])

    def test_maximize_all_but_android(self):
        rules = [r for r in self._rc().iter("windowRule") if r.get("identifier") == "*"]
        self.assertEqual(len(rules), 1)
        r = rules[0]
        self.assertEqual(r.get("type"), "normal")
        q = [x.get("identifier") for x in r.iter("query")]
        self.assertIn("waydroid*", q)
        # előbb a kisebb méret, hogy a labwc azt tárolja el; a két közbülső lépés a teljes képernyős ablakra nem hat
        self.assertEqual([a.get("name") for a in r.findall("action/else/action")], ["SnapToRegion", "ResizeRelative", "Maximize"])

    def test_menu_xml(self):
        m = ET.fromstring(template("labwc/menu.xml"))
        menu = m.find("menu")
        self.assertEqual(menu.get("id"), "pth-window")
        labels = [i.get("label") for i in menu.iter("item")]
        self.assertIn("Bal oldali félre", labels)
        self.assertIn("Teljes képernyő", labels)

    def test_gestures_fullscreen_aware(self):
        g = template("gestures.sh")
        self.assertIn("nav.py", g)
        auto = template("labwc/autostart")
        self.assertIn("fullscreen_watch.py", auto)


class TestFullscreenDecide(unittest.TestCase):
    def setUp(self):
        self.st = {"auto": False, "app_id": "", "android_fs": None, "suppressed": False}

    def test_enter_and_exit(self):
        _a, st0 = fullscreen_watch.decide(self.st, False, False)
        a, st = fullscreen_watch.decide(st0, True, False)
        self.assertEqual(a, "enter")
        self.assertTrue(st["auto"])
        a, st2 = fullscreen_watch.decide(st, True, True)
        self.assertIsNone(a)
        a, st3 = fullscreen_watch.decide(st2, False, True)
        self.assertEqual(a, "exit")
        self.assertFalse(st3["auto"])

    def test_initial_fullscreen_state_is_ignored(self):
        # élesben: a Play Áruház már induláskor fs=1-et adott (Waydroidban nincs státuszsáv)
        a, st = fullscreen_watch.decide(self.st, True, False)
        self.assertIsNone(a)
        self.assertFalse(st["auto"])
        a, _ = fullscreen_watch.decide(st, True, False)
        self.assertIsNone(a)

    def test_unknown_does_nothing(self):
        a, st = fullscreen_watch.decide(self.st, None, False)
        self.assertIsNone(a)
        self.assertIsNone(st["android_fs"])

    def test_manual_fullscreen_not_undone(self):
        # kézi ⛶: az app nem teljes képernyős → nem lépünk ki helyette
        st = dict(self.st, android_fs=False, manual=True)
        a, _ = fullscreen_watch.decide(st, False, True)
        self.assertIsNone(a)

    def test_manual_exit_suppresses_until_app_leaves(self):
        _a, st = fullscreen_watch.decide(dict(self.st, android_fs=False), True, False)
        st = fullscreen_watch.note_manual_exit(st)
        self.assertTrue(st["suppressed"])
        self.assertFalse(st["auto"])
        # a figyelő újraindul (pl. fókuszváltás után): nem lép vissza magától
        st_restart = dict(st, android_fs=None)
        a, st = fullscreen_watch.decide(st_restart, True, False)
        self.assertIsNone(a)
        a, st = fullscreen_watch.decide(st, False, False)
        self.assertIsNone(a)
        self.assertFalse(st["suppressed"])
        a, _ = fullscreen_watch.decide(st, True, False)
        self.assertEqual(a, "enter")

    def test_parse_line_and_state_file(self):
        self.assertIs(fullscreen_watch.parse_line(b"fs=1"), True)
        self.assertIs(fullscreen_watch.parse_line(b"fs=0\n"), False)
        self.assertIsNone(fullscreen_watch.parse_line(b"fs=?"))
        self.assertEqual(fullscreen_watch.parse_line(b"frozen"), "frozen")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x", "fullscreen.json")
            fullscreen_watch.write_state({"auto": True, "app_id": "waydroid.a.b",
                                          "android_fs": True, "suppressed": False}, p)
            self.assertTrue(fullscreen_watch.read_state(p)["auto"])
            with open(p, "w") as f:
                f.write("{rossz")
            self.assertFalse(fullscreen_watch.read_state(p)["auto"])


class TestWaybarNoRotate(unittest.TestCase):
    def test_rotate_module_removed(self):
        with self.assertRaises(ValueError):
            waybar_nav.module_payload("rotate", {"page": "home", "switcher_open": False}, [])

    def test_waybar_css_has_no_rotate(self):
        css = design.build_waybar_css(2 / 3, "dark")
        self.assertNotIn("#custom-rotate", css)
        self.assertNotIn("nav_rotate.svg", css)


if __name__ == "__main__":
    unittest.main()


class TestSplitterColors(unittest.TestCase):
    def test_takes_the_new_accent_while_running(self):
        from types import SimpleNamespace
        from unittest import mock

        import design
        import settings
        import splitter
        self.addCleanup(design.use_accent, {})
        disp = SimpleNamespace(get_monitor=lambda _i: None)
        gdk = SimpleNamespace(Display=SimpleNamespace(get_default=lambda: disp))
        with mock.patch.object(splitter.pth_toplevels, "WaylandToplevelClient"):
            sp = splitter.Splitter(None, None, gdk, design, "light")
        self.assertEqual(sp.col_drag, design.palette("light")["on"])
        sp.area, sp.pump = mock.Mock(), lambda: None
        with tempfile.TemporaryDirectory() as d:
            req = os.path.join(d, "keres.json")
            with open(req, "w", encoding="utf-8") as f:
                f.write('{"cmd": "colors"}')
            with mock.patch.object(splitter, "req_path", lambda: req), mock.patch.object(
                    settings, "load", lambda: {"display": {"theme": "dark", "accent": "cobalt"}}):
                self.assertTrue(sp.on_request())
        self.assertEqual((sp.col_bg, sp.col_drag), ("#131516", "#4b62f7"))
        sp.area.queue_draw.assert_called_once()


class TestSplitter(unittest.TestCase):
    def setUp(self):
        import splitter
        self.sp = splitter

    def test_nearest_ratio_snaps(self):
        self.assertEqual(self.sp.nearest_ratio(100, 1280), 0.3)
        self.assertEqual(self.sp.nearest_ratio(700, 1280), 0.5)
        self.assertEqual(self.sp.nearest_ratio(1200, 1280), 0.7)

    def test_layout_no_overlap_and_portrait_fits(self):
        import display
        for (w, h, dock), s in (((1280, 720, 59), 2 / 3), ((1920, 1080, 88), 1.0)):
            m = design.wm_metrics(s)
            div = design.dp(self.sp.DIV_DP, s)
            geo = self.sp.layout(w, h, dock, m["bar"], m["border"], div)
            for _r, g in geo.items():
                lx, _, lw, _ = g["left"]
                dx, _, dw, dh = g["div"]
                rx, _, rw, _ = g["right"]
                self.assertLessEqual(lx + lw + 2 * m["border"], dx)
                self.assertEqual(dx + dw, rx)
                self.assertLessEqual(rx + rw + 2 * m["border"], w)
                self.assertEqual(dh, h - dock)
            # álló Android 30%-on: a bal oldali hely nem keskenyebb, mint az álló ablak
            pw = display.portrait_geometry(w, h, dock, bar_h=m["bar"])[0]
            self.assertGreaterEqual(geo[0.3]["left"][2] + 2 * m["border"] + div // 2, pw)

    def test_keybinds_xml_valid_and_unique(self):
        xml = self.sp.keybinds_xml(1280, 720, 59, 44, 1, 24)
        root = ET.fromstring("<k>" + xml + "</k>")
        keys = [k.get("key") for k in root.iter("keybind")]
        self.assertEqual(len(keys), 9)
        self.assertEqual(len(set(keys)), 9)
        self.assertTrue(all(k.startswith("W-C-A-") for k in keys))

    def test_pick_partner_and_broken_pair(self):
        wins = [{"id": 1, "app_id": "a"}, {"id": 2, "app_id": "b", "minimized": True},
                {"id": 3, "app_id": "c"}, {"id": 4, "app_id": "io.pi5touchhome.Splitter"}]
        self.assertEqual(self.sp.pick_partner(wins, 1)["id"], 3)
        self.assertIsNone(self.sp.pick_partner(wins[:2], 1))
        h = {1: {"ready": True}, 3: {"ready": True}}
        self.assertFalse(self.sp.broken_pair(h, 1, 3))
        self.assertTrue(self.sp.broken_pair({1: {}, 3: {"maximized": True}}, 1, 3))
        self.assertTrue(self.sp.broken_pair({1: {}}, 1, 3))

    def test_third_app_ends_split(self):
        h = {1: {"active": False, "app_id": "a"}, 3: {"active": False, "app_id": "c"},
             9: {"active": True, "app_id": "io.pi5touchhome.Launcher", "title": "Appváltó"}}
        self.assertIsNone(self.sp.third_app_active(h, 1, 3))
        # Rendszer-kérdésablak (portal / polkit) nem szünteti meg az osztást
        h[9] = {"active": True, "app_id": "xdg-desktop-portal-gtk", "title": "Fájl megnyitása"}
        self.assertIsNone(self.sp.third_app_active(h, 1, 3))
        # A pár saját párbeszédablaka (parent hivatkozással) sem szünteti meg
        h[9] = {"active": True, "app_id": "custom-dialog", "title": "Kérdés", "parent": 1}
        self.assertIsNone(self.sp.third_app_active(h, 1, 3))
        # Valódi másik app előtérbe kerülésekor véget ér az osztás
        h[9] = {"active": True, "app_id": "chromium"}
        self.assertEqual(self.sp.third_app_active(h, 1, 3), "chromium")

    def test_record_half_and_pick_pair(self):
        wins = [
            {"id": 1, "identifier": "ext-naut", "app_id": "org.gnome.Nautilus", "title": "Fájlok", "minimized": False, "maximized": False, "fullscreen": False},
            {"id": 2, "identifier": "ext-calc", "app_id": "org.gnome.Calculator", "title": "Számológép", "minimized": False, "maximized": False, "fullscreen": False},
        ]
        # Első ablak balra -> nincs pár (elválasztó nem kell)
        pair1, saved1 = self.sp.record_half_and_pick_pair(wins, wins[0], "left", {}, now=10.0)
        self.assertIsNone(pair1)
        # Nyers wlr objektum-ID NEM kerülhet a mentett fájlba (A2)!
        self.assertTrue(all("id" not in v for v in saved1.values()))
        # Második kapcsolat teljesen más wlr ID-kkal: a stabil identifier megtalálja!
        wins_conn2 = [
            {"id": 42, "identifier": "ext-naut", "app_id": "org.gnome.Nautilus", "title": "Fájlok", "minimized": False, "maximized": False, "fullscreen": False},
            {"id": 99, "identifier": "ext-calc", "app_id": "org.gnome.Calculator", "title": "Számológép", "minimized": False, "maximized": False, "fullscreen": False},
        ]
        pair2, _saved2 = self.sp.record_half_and_pick_pair(wins_conn2, wins_conn2[1], "right", saved1, now=12.0)
        self.assertIsNotNone(pair2)
        self.assertEqual((pair2[0]["identifier"], pair2[1]["identifier"]), ("ext-naut", "ext-calc"))
        # Fordított sorrendben: ha 1 jobb, 2 bal -> (2 bal, 1 jobb)
        p_a, s_a = self.sp.record_half_and_pick_pair(wins, wins[0], "right", {}, now=10.0)
        self.assertIsNone(p_a)
        p_b, _s_b = self.sp.record_half_and_pick_pair(wins_conn2, wins_conn2[1], "left", s_a, now=11.0)
        self.assertEqual((p_b[0]["identifier"], p_b[1]["identifier"]), ("ext-calc", "ext-naut"))

    def test_two_chromium_windows_distinguished_by_identifier(self):
        import toplevels
        w1 = {"id": 10, "identifier": "ext-chr-a", "app_id": "chromium", "title": "Új lap", "ready": True, "minimized": False, "maximized": False, "fullscreen": False, "active": True}
        w2 = {"id": 11, "identifier": "ext-chr-b", "app_id": "chromium", "title": "Új lap", "ready": True, "minimized": False, "maximized": False, "fullscreen": False, "active": False}
        # Két különböző kapcsolat eltérő wlr ID-kkal
        pair1, saved1 = self.sp.record_half_and_pick_pair([w1, w2], w1, "left", {}, now=1.0)
        self.assertIsNone(pair1)
        w1_b = dict(w1, id=77, active=False)
        w2_b = dict(w2, id=55, active=True)
        pair2, _ = self.sp.record_half_and_pick_pair([w1_b, w2_b], w2_b, "right", saved1, now=2.0)
        self.assertEqual((pair2[0]["identifier"], pair2[1]["identifier"]), ("ext-chr-a", "ext-chr-b"))

        class _FakeCli:
            handles = {55: w2_b, 77: w1_b}

        self.assertEqual(toplevels.find_handle_by_ref(_FakeCli(), pair2[0]), 77)
        self.assertEqual(toplevels.find_handle_by_ref(_FakeCli(), pair2[1]), 55)
        self.assertEqual(toplevels._find_handle_id(_FakeCli(), {"id": 10, "identifier": "ext-chr-b", "app_id": "chromium"}), 55)
        # Hiányzó identifier esetén NEM szabad a másik Chromiumot eltalálni!
        self.assertIsNone(toplevels._find_handle_id(_FakeCli(), {"id": 77, "identifier": "ext-chr-gone", "app_id": "chromium"}))

    def test_correlate_ext_identifiers_sticky_and_same_title(self):
        import toplevels
        wlr = [
            {"id": 1, "app_id": "chromium", "title": "Új lap"},
            {"id": 2, "app_id": "chromium", "title": "Új lap"},
        ]
        ext = [
            {"identifier": "id-1", "app_id": "chromium", "title": "Új lap"},
            {"identifier": "id-2", "app_id": "chromium", "title": "Új lap"},
        ]
        m1 = toplevels.correlate_ext_identifiers(wlr, ext)
        self.assertEqual(m1, {1: "id-1", 2: "id-2"})
        # Az első ablak bezárul: a második megtartja a saját azonosítóját
        m2 = toplevels.correlate_ext_identifiers([wlr[1]], [ext[1]], sticky=m1)
        self.assertEqual(m2, {2: "id-2"})

    def test_placement_steps_restores_requested_focus(self):
        steps = self.sp.placement_steps({}, 1, 2, 9, 0.5, focus_id=2)
        self.assertEqual(steps[-1], (2, None, 0))
        steps_def = self.sp.placement_steps({}, 1, 2, 9, 0.5, focus_id=99)
        self.assertEqual(steps_def[-1], (1, None, 0))

    def test_generated_rc_has_split_keys(self):
        import display
        xml = display.split_keybinds_xml(2 / 3, 1280, 720, 59, 44)
        self.assertIn('key="W-C-A-9"', xml)


class TestCardSwitcherHelpers(unittest.TestCase):
    def setUp(self):
        import app_switcher
        self.sw = app_switcher

    def test_ram_summary(self):
        txt = "MemTotal:        8245000 kB\nMemFree:  100 kB\nMemAvailable:    5204000 kB\n"
        r = self.sw.ram_summary(txt)
        self.assertEqual(r["label"], "RAM: 2,9 / 8 GB")
        self.assertAlmostEqual(r["frac"], (8245000 - 5204000) / 8245000)
        self.assertIsNone(self.sw.ram_summary("MemTotal: 10 kB\n"))

    def test_fmt_mem(self):
        self.assertEqual(self.sw.fmt_mem(312.4), "312 MB")
        self.assertEqual(self.sw.fmt_mem(1536), "1,5 GB")
        self.assertEqual(self.sw.fmt_mem(None), "")

    def test_app_memory_from_proc_tree(self):
        root = tempfile.mkdtemp()

        def mk(pid, ppid, comm, args, rss_pages):
            d = os.path.join(root, str(pid))
            os.makedirs(d)
            fields = ["S", str(ppid)] + ["0"] * 19 + [str(rss_pages)] + ["0"] * 10
            open(os.path.join(d, "stat"), "w").write(f"{pid} ({comm}) " + " ".join(fields))
            open(os.path.join(d, "cmdline"), "wb").write(b"\0".join(a.encode() for a in args) + b"\0")
        mk(10, 1, "gnome-text-edit", ["/usr/bin/gnome-text-editor"], 25600)   # 100 MB
        mk(11, 10, "helper", ["/usr/libexec/helper"], 2560)                   # 10 MB, gyermek
        mk(20, 1, "python3", ["python3", "demo.py", "pth-demo"], 5120)        # 20 MB
        mk(30, 1, "bash", ["bash"], 9999)
        self.assertAlmostEqual(self.sw.app_memory_mb("org.gnome.TextEditor", root), 110.0, delta=1)
        self.assertAlmostEqual(self.sw.app_memory_mb("pth-demo", root), 20.0, delta=1)
        self.assertIsNone(self.sw.app_memory_mb("waydroid.com.android.vending", root))
        self.assertIsNone(self.sw.app_memory_mb("chrome-youtube", root))
        self.assertIsNone(self.sw.app_memory_mb("nincs-ilyen", root))

    def test_card_tint_and_restart_plan(self):
        self.assertEqual(self.sw.card_tint("chromium"), self.sw.card_tint("chromium"))
        self.assertTrue(0 <= self.sw.card_tint("x") < 8)
        self.assertEqual(self.sw.restart_plan("waydroid.com.android.vending"), ("android", "com.android.vending"))
        self.assertEqual(self.sw.restart_plan("org.gnome.TextEditor"), ("desktop", "org.gnome.TextEditor"))
        self.assertEqual(self.sw.restart_plan(""), (None, None))
