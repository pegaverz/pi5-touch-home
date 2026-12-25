"""design.py (v0.3 dizájnrendszer) tiszta függvényei GTK nélkül: kontraszt mindkét
témában, téma-feloldás (napkelte / napnyugta), főzőlap-csúszka matek, dp-skálázás,
valamint a settings.json téma / kiemelőszín mezőinek ellenőrzése."""
import datetime
import os
import tempfile
import unittest

import _helpers  # noqa: F401  (sys.path → src/)
import design
import settings
import theme

TZ = datetime.timezone(datetime.timedelta(hours=1))


def at(h, m=0):
    return datetime.datetime(2026, 12, 6, h, m, tzinfo=TZ)


class TestPalette(unittest.TestCase):
    def test_contrast_both_themes_all_accents(self):
        for name in ("light", "dark"):
            for acc in theme.ACCENT_PRESETS:
                p = design.palette(name, acc)
                with self.subTest(theme=name, accent=acc):
                    # törzsszöveg: AAA, másodlagos szöveg és gombfelirat: AA
                    self.assertGreaterEqual(design.contrast(p["fg"], p["plate"]), 7.0)
                    self.assertGreaterEqual(design.contrast(p["fg"], p["sheet"]), 7.0)
                    self.assertGreaterEqual(design.contrast(p["rail_fg"], p["rail"]), 7.0)
                    self.assertGreaterEqual(design.contrast(p["dim"], p["plate"]), 4.5)
                    self.assertGreaterEqual(design.contrast(p["dim"], p["sheet"]), 4.5)
                    self.assertGreaterEqual(design.contrast(p["rail_dim"], p["rail"]), 4.5)
                    self.assertGreaterEqual(design.contrast(p["accent_fg"], p["accent"]), 4.5)
                    self.assertGreaterEqual(design.contrast(p["danger_fg"], p["danger"]), 4.5)
                    self.assertGreaterEqual(design.contrast(p["warn_fg"], p["warn"]), 4.5)
                    self.assertGreaterEqual(design.contrast("#111111", p["coil"]), 4.5)
                    # Alsó navigációs sáv (waybar) kontraszt és aktív állapot
                    self.assertGreaterEqual(design.contrast(p["wb_fg"], p["wb_bg"]), 7.0)
                    self.assertGreaterEqual(design.contrast(p["wb_dim"], p["wb_bg"]), 4.5)
                    self.assertGreaterEqual(design.contrast(p["wb_close_fg"], p["wb_bg"]), 7.0)
                    self.assertGreaterEqual(design.contrast(p["wb_active_fg"], p["wb_active_bg"]), 7.0)
                    self.assertGreaterEqual(design.contrast(p["wb_active_border"], p["wb_bg"]), 3.0)
                    self.assertGreaterEqual(design.contrast(p["wb_active_bg"], p["wb_bg"]), 1.15)
                    # a kiválasztott fül (= lap) elválik a sávtól
                    self.assertGreater(design.contrast(p["rail"], p["sheet"]), 1.15)
                    # Üvegkártya legrosszabb esetű háttér fölötti kontrasztja (tiszta fekete / fehér fölött is)
                    grgb, ga = design.GLASS_TINT[name]
                    for bg_c in ((0, 0, 0), (255, 255, 255)):
                        blended = "#" + "".join(
                            f"{int(round(bg_c[i] * (1 - ga) + grgb[i] * ga)):02x}"
                            for i in range(3)
                        )
                        self.assertGreaterEqual(design.contrast(p["glass_fg"], blended), 7.0)
                        self.assertGreaterEqual(design.contrast(p["glass_dim"], blended), 4.5)
                        self.assertGreaterEqual(design.contrast(p["coil_text"], blended), 3.0)

    def test_selected_rail_item_contrast(self):
        """A kiválasztott kategória saját kiemelése: halvány kiemelőszínű folt + csík +
        kiemelőszínű ikon – olvasható, és nem olvad bele sem a lapba, sem a sávba."""
        for name in ("light", "dark"):
            for acc in theme.ACCENT_PRESETS:
                p = design.palette(name, acc)
                sel = p["rail_sel"]
                with self.subTest(theme=name, accent=acc):
                    self.assertGreaterEqual(design.contrast(p["rail_fg"], sel), 7.0)
                    self.assertGreaterEqual(design.contrast(p["rail_sel_dim"], sel), 4.5)
                    # nem szöveges jel (csík, ikon): WCAG 1.4.11, legalább 3:1
                    self.assertGreaterEqual(design.contrast(p["rail_mark"], sel), 3.0)
                    self.assertGreaterEqual(design.contrast(p["rail_mark"], p["rail"]), 3.0)
                    self.assertGreaterEqual(design.contrast(p["rail_icon"], p["rail"]), 3.0)
                    self.assertGreaterEqual(design.contrast(p["rail_icon"], p["rail_press"]), 3.0)
                    # a folt elválik a laptól és a sávtól is
                    self.assertGreaterEqual(design.contrast(sel, p["sheet"]), 1.2)
                    self.assertGreaterEqual(design.contrast(sel, p["rail"]), 1.15)
                    # és tényleg a kiemelőszín árnyalata (nem szürke)
                    r, g, b = (int(sel[i:i + 2], 16) for i in (1, 3, 5))
                    self.assertGreaterEqual(max(r, g, b) - min(r, g, b), 12)

    def test_home_active_colors(self):
        """Az Otthon ablak aktív elemei: olvashatók, és elválnak a kikapcsolttól és a figyelmeztetőtől."""
        for name in ("light", "dark"):
            for acc in theme.ACCENT_PRESETS:
                p = design.palette(name, acc)
                c = design.contrast
                with self.subTest(theme=name, accent=acc):
                    for bg, fgs in (("hp_on", ("hp_on_fg", "hp_on_dim")), ("hp_on_press", ("hp_on_fg", "hp_on_dim")),
                                    ("hp_open", ("hp_open_fg", "hp_open_dim")),
                                    ("hp_open_press", ("hp_open_fg", "hp_open_dim")),
                                    ("hp_tile", ("fg", "hp_dim")), ("hp_warn", ("hp_warn_fg",))):
                        for fg in fgs:
                            self.assertGreaterEqual(c(p[fg], p[bg]), 4.5, (fg, bg))
                    self.assertGreaterEqual(c(p["hp_on"], p["hp_tile"]), 3.0)
                    self.assertGreaterEqual(c(p["hp_on"], p["hp_sheet"]), 3.0)
                    self.assertGreaterEqual(c(p["hp_ring"], p["hp_sheet"]), 3.0)
                    self.assertEqual(p["hp_warn"], "#f0b44c")
                    if name == "light":
                        self.assertEqual((p["hp_on"], p["hp_on_fg"], p["hp_on_press"], p["hp_on_icon"]),
                                         (p["accent"], p["accent_fg"], p["accent_press"], p["accent_fg"]))
                        self.assertEqual(p["hp_open"], p["accent"])
                        self.assertGreaterEqual(c(p["hp_open"], p["hp_rail"]), 3.0)
                        self.assertGreaterEqual(c(p["hp_on"], p["hp_warn"]), 3.0)
                    else:
                        self.assertEqual((p["hp_on"], p["hp_on_fg"], p["hp_on_icon"], p["hp_open"]),
                                         ("#f2f5f7", "#0d131a", None, p["hp_sel"]))

    def test_icon_colors_follow_theme_and_accent(self):
        seen = set()
        for name in ("light", "dark"):
            for acc in theme.ACCENT_PRESETS:
                base, sel = design.icon_colors(name, acc)
                self.assertNotEqual(base, sel)
                seen.add(sel)
        self.assertEqual(len(seen), 6)   # 2 téma × 3 kiemelőszín, mind más

    def test_css_builds_both_themes(self):
        css = design.build_css(2 / 3, "teal")
        self.assertIn(".ds.ds-light .ds-rail", css)
        self.assertIn(".ds.ds-dark .ds-rail", css)
        self.assertIn(".ds.ds-light.ds-home", css)
        self.assertIn(".ds.ds-dark.ds-home", css)
        self.assertIn(".ds .ds-home-clock", css)
        self.assertIn(".ds .ds-dock-btn", css)
        self.assertIn(".ds .ds-dock-frame", css)
        self.assertIn(".ds .ds-dock-frame.is-lg", css)
        self.assertIn(".ds.ds-light .ds-dock-frame.is-all", css)
        self.assertIn(".ds.ds-dark .ds-dock-frame.is-all", css)
        self.assertIn(".ds .ds-dock-frame.is-app-calendar", css)
        self.assertIn(".ds.ds-light.ds-apps", css)
        self.assertIn(".ds.ds-dark.ds-apps", css)
        self.assertIn(".ds entry.ds-apps-search", css)
        self.assertIn(".ds .ds-apps-filter-btn", css)
        self.assertIn(".ds .ds-apps-tile", css)
        self.assertIn(".ds.ds-modal-backdrop", css)
        self.assertIn(".ds .ds-modal-panel", css)
        self.assertIn(".ds .ds-dock-frame.is-wg-0", css)
        self.assertIn(".ds .ds-glass-wrap", css)
        self.assertIn(".ds .ds-wp-card", css)
        self.assertIn(".ds .ds-foot", css)
        self.assertIn(".ds .ds-plate-scroll", css)
        self.assertIn("window.ds-switcher-win", css)
        self.assertIn(".ds .ds-switcher-panel", css)
        self.assertIn("ds-switcher-in", css)
        self.assertNotIn(".ds-back", css)
        self.assertNotIn("{", css.replace("{ ", "").split("}")[-1])   # nincs formázatlan maradék
        self.assertEqual(css.count("{"), css.count("}"))

    def test_waybar_css_themes_accents_and_scales(self):
        for name in ("light", "dark"):
            for acc in theme.ACCENT_PRESETS:
                for align in ("left", "center", "right"):
                    for scale, want_w, want_icon in (
                        (2 / 3, "min-width: 68px;", "background-size: 28px 28px;"),
                        (1.0, "min-width: 102px;", "background-size: 42px 42px;"),
                    ):
                        with self.subTest(theme=name, accent=acc, align=align, scale=scale):
                            css = design.build_waybar_css(
                                scale, name, acc, icon_dir="/tmp/wb-icons", nav_align=align)
                            self.assertEqual(css.count("{"), css.count("}"))
                            self.assertIn(want_w, css)
                            self.assertIn(want_icon, css)
                            self.assertIn("color: transparent;", css)
                            self.assertIn("tooltip {", css)
                            for mod in ("#custom-back", "#custom-home", "#custom-switcher",
                                        "#custom-kb", "#custom-close", "#custom-quick"):
                                self.assertIn(mod, css)
                            self.assertNotIn("#custom-home.active", css)
                            self.assertNotIn("/tmp/wb-icons/nav_home_active.svg", css)
                            self.assertIn("#custom-home:hover", css)
                            self.assertIn("#custom-switcher.active", css)
                            pal = design.palette(name, acc)
                            self.assertIn(pal["wb_bg"], css)
                            self.assertIn(pal["wb_active_bg"], css)
                            if align == "right":
                                self.assertIn("#custom-quick { margin-left:", css)
                                self.assertIn("#custom-switcher { margin-right:", css)
                            elif align == "left":
                                self.assertIn("#custom-back { margin-left:", css)
                                self.assertIn("#custom-quick { margin-right:", css)
        specs = design.waybar_icon_specs("dark", "teal")
        self.assertEqual(len(specs), 10)
        for _out_fn, svg_name, color in specs:
            with open(os.path.join(SRC, "icons", svg_name + ".svg"), encoding="utf-8") as f:
                rendered = design.icon_svg(f.read(), color, 28)
            self.assertNotIn("currentColor", rendered)
            self.assertIn(color, rendered)

    def test_waybar_config_all_alignments(self):
        c_left = design.build_waybar_config(2 / 3, "left", bar_close=True)
        self.assertEqual(c_left["height"], 56)
        self.assertEqual(c_left["modules-left"], ["custom/back", "custom/home", "custom/switcher"])
        self.assertEqual(c_left["modules-center"], [])
        self.assertEqual(c_left["modules-right"], ["custom/close", "custom/kb", "custom/quick"])
        c_ctr = design.build_waybar_config(2 / 3, "center", bar_close=True)
        self.assertEqual(c_ctr["modules-left"], [])
        self.assertEqual(c_ctr["modules-center"], ["custom/back", "custom/home", "custom/switcher"])
        self.assertEqual(c_ctr["modules-right"], ["custom/close", "custom/kb", "custom/quick"])
        c_right = design.build_waybar_config(1.0, "right", bar_close=True)
        self.assertEqual(c_right["height"], 84)
        self.assertEqual(c_right["modules-left"], ["custom/quick", "custom/kb", "custom/close"])
        self.assertEqual(c_right["modules-center"], [])
        self.assertEqual(c_right["modules-right"], ["custom/back", "custom/home", "custom/switcher"])
        for c in (c_left, c_ctr, c_right):
            for mod in ("custom/back", "custom/home", "custom/switcher", "custom/kb",
                        "custom/close", "custom/quick"):
                self.assertFalse(c[mod]["tooltip"])
            self.assertNotIn("custom/rotate", c)
            self.assertEqual(c["custom/back"]["tooltip-format"], "Vissza")
            self.assertEqual(c["custom/back"]["format"], "\u200b")
            self.assertEqual(c["custom/home"]["format"], "\u200b")
            self.assertNotIn("exec", c["custom/home"])
            for wmod in ("custom/switcher", "custom/kb", "custom/close", "custom/quick"):
                self.assertTrue(c[wmod]["exec"].startswith("trap '' USR1; exec "))
                self.assertEqual(c[wmod]["restart-interval"], 1)

    def test_app_close_button_is_off_by_default(self):
        """Az appot bezáró X csak kérésre van a sávon, és kikapcsolva a helye sem marad ott."""
        for align in ("left", "center", "right"):
            c = design.build_waybar_config(2 / 3, align)
            mods = c["modules-left"] + c["modules-center"] + c["modules-right"]
            self.assertEqual(sorted(mods), ["custom/back", "custom/home", "custom/kb", "custom/quick", "custom/switcher"])
        self.assertFalse(design.bar_close_on({}))
        self.assertFalse(design.bar_close_on({"display": {"bar_close": "igen"}}))
        self.assertTrue(design.bar_close_on({"display": {"bar_close": True}}))

    def test_no_subpage_back_button_in_settings(self):
        """Az aloldalak fejlécében nincs külön vissza gomb (a dokk „← Vissza” intézi)."""
        for fname in os.listdir(SRC):
            if fname.startswith("settings_") and fname.endswith(".py") or fname == "ds.py":
                with open(os.path.join(SRC, fname), encoding="utf-8") as f:
                    src = f.read()
                with self.subTest(file=fname):
                    self.assertNotIn("back_label", src)
                    self.assertNotIn("on_back", src)


SRC = _helpers.SRC


def _categories():
    """A settings_frame.CATEGORIES kulcsai GTK nélkül (forrásból olvasva)."""
    import ast
    with open(os.path.join(SRC, "settings_frame.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "CATEGORIES":
            return [k for k, _n in ast.literal_eval(node.value)]
    return []


class TestIcons(unittest.TestCase):
    def test_every_category_has_an_icon(self):
        import xml.etree.ElementTree as ET
        cats = _categories()
        self.assertGreaterEqual(len(cats), 10)
        for key in cats:
            path = os.path.join(SRC, "icons", key + ".svg")
            with self.subTest(icon=key):
                self.assertTrue(os.path.isfile(path), path)
                with open(path, encoding="utf-8") as f:
                    src = f.read()
                root = ET.fromstring(src)
                self.assertEqual(root.get("viewBox"), "0 0 24 24")
                self.assertEqual(root.get("stroke"), "currentColor")
                self.assertEqual(root.get("fill"), "none")
                # egy szín: más szín nincs a fájlban
                self.assertNotRegex(src, r"#[0-9a-fA-F]{3,6}")
        self.assertTrue(os.path.isfile(os.path.join(SRC, "icons", "LICENSE.md")))

    def test_all_svg_icons_valid(self):
        import xml.etree.ElementTree as ET
        svgs = sorted(f for f in os.listdir(os.path.join(SRC, "icons")) if f.endswith(".svg"))
        self.assertGreaterEqual(len(svgs), 20)
        for fn in svgs:
            path = os.path.join(SRC, "icons", fn)
            with self.subTest(icon=fn):
                with open(path, encoding="utf-8") as f:
                    src = f.read()
                root = ET.fromstring(src)
                self.assertEqual(root.get("viewBox"), "0 0 24 24")
                self.assertEqual(root.get("stroke"), "currentColor")
                self.assertEqual(root.get("fill"), "none")
                self.assertNotRegex(src, r"#[0-9a-fA-F]{3,6}")

    def test_icon_svg_recolor_and_size(self):
        with open(os.path.join(SRC, "icons", "hang.svg"), encoding="utf-8") as f:
            src = f.read()
        out = design.icon_svg(src, "#1d5fa7", 36)
        self.assertIn('width="36"', out)
        self.assertIn('height="36"', out)
        self.assertIn('viewBox="0 0 24 24"', out)
        self.assertNotIn("currentColor", out)
        self.assertIn("#1d5fa7", out)
        with self.assertRaises(ValueError):
            design.icon_svg(src, 'red" onload="x', 24)


class TestScale(unittest.TestCase):
    def test_dp_is_physical_size_at_720p(self):
        self.assertEqual(design.dp(52, 1280 / 1920), 52)        # 1280×720, 100%
        self.assertEqual(design.dp(52, 1.0), 78)                # FullHD: ugyanaz a fizikai méret
        self.assertEqual(design.dp(52, 1280 / 1920 * 1.3), 68)  # felületméret 130%

    def test_scale_css(self):
        self.assertEqual(design.scale_css("a { margin: -14px 0px 3px; }", 1.5),
                         "a { margin: -21px 0px 5px; }")
        self.assertEqual(design.scale_css("b { min-height: 1px; }", 0.5), "b { min-height: 1px; }")


class TestTheme(unittest.TestCase):
    def test_fixed(self):
        self.assertEqual(design.resolve_theme("light", at(23), at(7), at(16)), "light")
        self.assertEqual(design.resolve_theme("dark", at(12), at(7), at(16)), "dark")

    def test_auto_follows_sunrise_sunset(self):
        rise, sset = at(7, 12), at(15, 55)
        self.assertEqual(design.resolve_theme("auto", at(7, 11), rise, sset), "dark")
        self.assertEqual(design.resolve_theme("auto", at(7, 12), rise, sset), "light")
        self.assertEqual(design.resolve_theme("auto", at(15, 54), rise, sset), "light")
        self.assertEqual(design.resolve_theme("auto", at(15, 55), rise, sset), "dark")

    def test_auto_polar_falls_back_to_elevation(self):
        self.assertEqual(design.resolve_theme("auto", at(12), None, None, sun_up=False), "dark")
        self.assertEqual(design.resolve_theme("auto", at(12), None, None, sun_up=True), "light")

    def test_theme_mode_default_and_garbage(self):
        self.assertEqual(design.theme_mode({}), "auto")
        self.assertEqual(design.theme_mode({"display": {"theme": "neon"}}), "auto")
        self.assertEqual(design.theme_mode({"display": {"theme": "dark"}}), "dark")

    def test_resolve_current_theme_follows_real_sunset_and_fallback(self):
        cet = datetime.timezone(datetime.timedelta(hours=1))
        cest = datetime.timezone(datetime.timedelta(hours=2))
        budapest = {"location": {"lat": 47.4979, "lon": 19.0402}, "display": {"theme": "auto"}}
        # Télen 16:04 CET-kor Budapesten már sötét van (napnyugta ~15:54), nem 18 óráig világos
        winter_after_sunset = datetime.datetime(2026, 12, 13, 16, 4, tzinfo=cet)
        self.assertEqual(design.resolve_current_theme(budapest, now=winter_after_sunset, demo=""), "dark")
        self.assertTrue(design.is_dark_now(budapest, now=winter_after_sunset, demo=""))

        # Nyáron 19:30 CEST-kor Budapesten még világos van (napnyugta ~20:45)
        summer_before_sunset = datetime.datetime(2026, 6, 21, 19, 30, tzinfo=cest)
        self.assertEqual(design.resolve_current_theme(budapest, now=summer_before_sunset, demo=""), "light")
        self.assertFalse(design.is_dark_now(budapest, now=summer_before_sunset, demo=""))

        # Hiányzó / hibás hely esetén ésszerű tartalékkal (Budapest) számol
        self.assertEqual(
            design.resolve_current_theme({"location": {"lat": "rossz"}}, now=winter_after_sunset, demo=""),
            "dark",
        )
        # Kézi felülírás
        self.assertEqual(
            design.resolve_current_theme({"display": {"theme": "light"}}, now=winter_after_sunset, demo=""),
            "light",
        )
        self.assertEqual(design.resolve_current_theme(budapest, now=summer_before_sunset, demo="dark"), "dark")

    def test_display_and_live_smoke_use_common_theme_source(self):
        import os
        from unittest import mock
        import display

        cet = datetime.timezone(datetime.timedelta(hours=1))
        winter_after_sunset = datetime.datetime(2026, 12, 13, 16, 4, tzinfo=cet)
        cfg = {"location": {"lat": 47.4979, "lon": 19.0402}, "display": {"theme": "auto", "accent": "teal"}}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_DEMO_THEME", None)
            os.environ.pop("PTH_ACCENT", None)
            tname, accent, _align = display._waybar_theme_and_accent(cfg=cfg, now=winter_after_sunset)
            self.assertEqual(tname, "dark")
            self.assertEqual(accent, "teal")
            pal = design.palette("dark", "teal")
            self.assertIn(
                f"window.active.title.bg.color: {pal['wm_active_bg']}",
                design.build_labwc_themerc(1.0, tname, accent),
            )


class TestLevel(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(design.level_count(80, 130, 5), 11)
        self.assertEqual(design.level_count(0, 100, 5), 21)

    def test_lit_and_snap(self):
        self.assertEqual(design.level_lit(80, 80, 130, 5), 1)      # a legkisebbnél is egy ég
        self.assertEqual(design.level_lit(100, 80, 130, 5), 5)
        self.assertEqual(design.level_lit(130, 80, 130, 5), 11)
        self.assertEqual(design.level_snap(102, 80, 130, 5), 100)
        self.assertEqual(design.level_snap(500, 80, 130, 5), 130)

    def test_value_at(self):
        w = 1100
        self.assertEqual(design.level_value_at(0, w, 80, 130, 5), 80)
        self.assertEqual(design.level_value_at(-40, w, 80, 130, 5), 80)
        self.assertEqual(design.level_value_at(w - 1, w, 80, 130, 5), 130)
        self.assertEqual(design.level_value_at(w + 50, w, 80, 130, 5), 130)
        self.assertEqual(design.level_value_at(450, w, 80, 130, 5), 100)   # 5. szegmens
        self.assertEqual(design.level_value_at(10, 0, 80, 130, 5), 80)


class TestSettingsFields(unittest.TestCase):
    def _load(self, data):
        import json
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "settings.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f)
            return settings.load(p, fw_path=os.path.join(d, "nincs.txt"))

    def test_defaults(self):
        cfg = self._load({})
        self.assertEqual(cfg["display"]["theme"], "auto")
        self.assertEqual(cfg["display"]["nav_align"], "left")
        self.assertEqual(cfg["display"]["wallpaper"], "builtin:konyha_hajnali")
        self.assertTrue(cfg["display"]["animations"])
        self.assertIs(cfg["display"]["bar_close"], False)
        self.assertNotIn("accent", cfg["display"])

    def test_valid_values_kept(self):
        cfg = self._load({
            "display": {
                "theme": "dark",
                "accent": "teal",
                "nav_align": "center",
                "bar_close": True,
                "animations": False,
                "wallpaper": "builtin:erdos_zold",
            },
        })
        self.assertEqual(cfg["display"], {
            "animations": False,
            "theme": "dark",
            "accent": "teal",
            "nav_align": "center",
            "bar_close": True,
            "wallpaper": "builtin:erdos_zold",
            "brightness": 100,
        })

    def test_invalid_values_dropped(self):
        cfg = self._load({
            "display": {
                "theme": "Sötét",
                "accent": "#ff00ff",
                "nav_align": "top",
                "wallpaper": "picture:../../etc/passwd",
            },
        })
        self.assertEqual(cfg["display"]["theme"], "auto")
        self.assertEqual(cfg["display"]["nav_align"], "left")
        self.assertEqual(cfg["display"]["wallpaper"], "builtin:konyha_hajnali")
        self.assertNotIn("accent", cfg["display"])

    def test_keys_match_design_and_theme(self):
        self.assertEqual(set(settings.THEME_MODES), {k for k, _ in design.THEME_MODES})
        self.assertEqual(set(settings.ACCENT_KEYS), set(theme.ACCENT_PRESETS))
        self.assertEqual(set(settings.NAV_ALIGNS), {k for k, _ in design.NAV_ALIGNS})


class TestMotionAndTransitions(unittest.TestCase):
    def test_motion_and_easing_tokens(self):
        for k in ("out", "in", "in_out"):
            self.assertIn(k, design.EASING)
            self.assertIn("cubic-bezier", design.EASING[k])
        for k in (
            "page", "category", "subpage", "modal", "modal_out",
            "popover", "popover_out", "qs", "qs_out",
            "switcher", "switcher_out", "card_close",
            "toast", "toast_out", "home_in", "press",
            "splash_in", "splash_fade",
        ):
            self.assertIn(k, design.MOTION)
            self.assertGreater(design.MOTION[k], 0)
            self.assertLessEqual(design.MOTION[k], 250)

    def test_page_transition_directions(self):
        self.assertEqual(design.page_transition("home", "apps"), "over_up")
        self.assertEqual(design.page_transition("apps", "home"), "under_down")
        self.assertEqual(design.page_transition("home", "settings"), "over_left")
        self.assertEqual(design.page_transition("apps", "settings"), "over_left")
        self.assertEqual(design.page_transition("settings", "home"), "under_right")
        self.assertEqual(design.page_transition("settings", "apps"), "under_right")
        self.assertEqual(design.page_transition("home", "home"), "crossfade")
        self.assertEqual(design.page_transition("", "home"), "crossfade")

    def test_build_css_contains_motion_keyframes_and_no_anim_guard(self):
        css = design.build_css(2 / 3)
        for token in (
            "@keyframes ds-modal-in",
            "@keyframes ds-modal-out",
            "@keyframes ds-switcher-in",
            "@keyframes ds-switcher-out",
            "@keyframes ds-card-out",
            "@keyframes ds-qs-in",
            "@keyframes ds-qs-out",
            "@keyframes ds-toast-in",
            "@keyframes ds-toast-out",
            "@keyframes ds-home-in",
            "@keyframes ds-splash-out",
            ".no-anim, .no-anim *",
            "transform: scale(0.96)",
            "transform: scale(0.94)",
        ):
            self.assertIn(token, css)


class TestTabletSwitcherStyle(unittest.TestCase):
    def test_switcher_scrim_and_card_dimensions(self):
        import app_switcher

        for t in ("light", "dark"):
            pal = design.palette(t)
            self.assertIn("0.96", pal["switcher_scrim"])
            self.assertIn("linear-gradient", pal["switcher_top_scrim"])
            self.assertIn("switcher_active_glow", pal)
        # 2 teljes kártya + 3. belóg 1280-on, és 2 kártya kényelmesen elfér középen
        cw = app_switcher.AppSwitcher.CARD_W_DP
        pw = app_switcher.AppSwitcher.PREVIEW_W_DP
        ph = app_switcher.AppSwitcher.PREVIEW_H_DP
        self.assertGreaterEqual(cw, 460)
        self.assertLess(36 + 2 * cw + 22 + 36, 1280)
        self.assertGreater(36 + 3 * cw + 44, 1280)
        self.assertAlmostEqual(pw / ph, 16 / 9, places=1)


if __name__ == "__main__":
    unittest.main()
