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
                if k.endswith(".color") and k not in ("window.button.hover.bg.color", "snapping.overlay.edge.bg.color",
                                                     "snapping.overlay.edge.border.color"):
                    self.assertRegex(v, r"^#[0-9a-f]{6}$", k)
            act, ina = t["window.active.title.bg.color"], t["window.inactive.title.bg.color"]
            self.assertGreaterEqual(design.contrast(t["window.active.label.text.color"], act), 7.0)
            self.assertGreaterEqual(design.contrast(t["window.inactive.label.text.color"], ina), 4.5)
            # egymás mellett álló ablakoknál a keret és a felirat mutatja a fókuszt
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
        self.assertEqual([c.get("name") for c in self._rc().iter("context") if c.get("name") == "AllDesktops"], [])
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


class TestWindowIdentifiers(unittest.TestCase):
    def test_two_chromium_windows_distinguished_by_identifier(self):
        import toplevels

        class _FakeCli:
            """Egy másik kapcsolat, eltérő wlr-azonosítókkal."""
            handles = {n: {"identifier": i, "app_id": "chromium", "title": "Új lap", "ready": True} for n, i in
                       ((55, "ext-chr-b"), (77, "ext-chr-a"))}

        for ident, want in (("ext-chr-a", 77), ("ext-chr-b", 55)):
            self.assertEqual(toplevels.find_handle_by_ref(_FakeCli(), {"identifier": ident, "app_id": "chromium"}), want)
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


if __name__ == "__main__":
    unittest.main()
