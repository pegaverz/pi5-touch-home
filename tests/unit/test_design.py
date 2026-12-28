"""design.py (v0.3 dizájnrendszer) tiszta függvényei GTK nélkül: kontraszt mindkét
témában, téma-feloldás (napkelte / napnyugta), főzőlap-csúszka matek, dp-skálázás,
valamint a settings.json téma mezőinek ellenőrzése."""
import datetime
import os
import re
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
    BASES = ("sheet", "plate", "bar")          # ezeken áll szöveg és jel

    @staticmethod
    def looks():
        """Minden téma minden kiemeléssel: (név, szín kulcsa, színek)."""
        return [(name, key, design.palette(name, key)) for name in ("light", "dark") for key in theme.ACCENT_KEYS]

    def test_colors_of_the_new_look(self):
        """A gazda által jóváhagyott színek."""
        keys = ("fg", "dim", "sheet", "plate", "bar")
        self.assertEqual([design.palette("light")[k] for k in keys], ["#111416", "#575e65", "#d3d7da", "#f4f5f6", "#f4f5f6"])
        self.assertEqual([design.palette("dark")[k] for k in keys], ["#f2f4f5", "#a0a6ac", "#0c0d0e", "#1d2022", "#131516"])
        self.assertEqual({key: (day, night) for key, _name, day, night in theme.ACCENTS}, {
            "mono": (("#15181b", "#ffffff"), ("#f2f4f5", "#111416")),
            "bordeaux": (("#861c2c", "#ffffff"), ("#c0405a", "#ffffff")),
            "cobalt": (("#2f49f5", "#ffffff"), ("#4b62f7", "#ffffff")),
            "petrol": (("#0b5f66", "#ffffff"), ("#17808a", "#ffffff")),
            "plum": (("#5f2a78", "#ffffff"), ("#9352b5", "#ffffff")),
        })

    def test_surfaces_are_neutral(self):
        """A felületek szürkék: a három színösszetevő között csak árnyalatnyi a különbség."""
        for name in ("light", "dark"):
            for key, color in design.BASE[name].items():
                rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
                self.assertLessEqual(max(rgb) - min(rgb), 14, (name, key))

    def test_contrast_with_every_accent(self):
        c = design.contrast
        for name, key, p in self.looks():
            with self.subTest(theme=name, accent=key):
                for base in self.BASES:
                    self.assertGreaterEqual(c(p["fg"], p[base]), 7.0)
                    self.assertGreaterEqual(c(p["dim"], p[base]), 4.5)
                    self.assertGreaterEqual(c(p["on"], p[base]), 3.0)
                    self.assertGreaterEqual(c(p["danger"], p[base]), 3.0)
                for bg, fgs in (("on", ("on_fg", "on_dim")), ("on_press", ("on_fg",)), ("on_mute", ("fg",)),
                                ("slider_idle", ("fg", "rail_icon")),
                                ("danger", ("danger_fg",)), ("warn", ("warn_fg",)), ("fill", ("fg",)),
                                ("plate_press", ("fg",)), ("bar", ("wb_live",)), ("bubble", ("fg", "wb_live", "warn_text"))):
                    for fg in fgs:
                        self.assertGreaterEqual(c(p[fg], p[bg]), 4.5, (fg, bg))
                for bg in ("bubble", "sheet"):          # a futó app vonala a sávon és az Összes app panelen
                    self.assertGreaterEqual(c(p["run"], p[bg]), 3.0)
                self.assertGreater(c(p["on_press"], p["on"]), 1.1)
                for base in ("sheet", "plate"):
                    self.assertGreater(c(p["on_mute"], p[base]), 1.25)
                    self.assertGreater(c(p["slider_idle"], p[base]), 1.25)
                self.assertGreater(c(p["slider_idle"], p["on"]), 2.0)
                self.assertGreaterEqual(c("#111111", p["coil"]), 4.5)
                self.assertGreaterEqual(c("#ffffff", p["all_apps"]), 7.0)

    def test_accent_comes_from_the_settings(self):
        self.addCleanup(design.use_accent, {})
        design.use_accent({})
        self.assertEqual(design.accent(), "mono")
        self.assertFalse(design.use_accent({"display": {"accent": "teal"}}))          # régi vagy ismeretlen érték
        self.assertTrue(design.use_accent({"display": {"accent": "petrol"}}))
        self.assertEqual(design.palette("dark")["on"], "#17808a")
        self.assertIn("#17808a", design.build_css(2 / 3))
        self.assertIn("#17808a", design.build_waybar_css(2 / 3, "dark"))
        self.assertIn("#17808a", design.build_labwc_themerc(2 / 3, "dark"))

    def test_glass_is_readable_on_any_picture(self):
        for name in ("light", "dark"):
            p, (color, alpha) = design.palette(name), design.GLASS[name]
            for behind in ("#000000", "#ffffff"):
                seen = theme.mix(behind, color, alpha)
                with self.subTest(theme=name, behind=behind):
                    self.assertGreaterEqual(design.contrast(p["fg"], seen), 7.0)
                    self.assertGreaterEqual(design.contrast(p["dim"], seen), 4.5)
                    self.assertGreaterEqual(design.contrast(p["coil_text"], seen), 3.0)

    def test_selected_row_is_filled(self):
        css = design.build_css(2 / 3)
        for name in ("light", "dark"):
            p = design.palette(name)
            with self.subTest(theme=name):
                self.assertGreaterEqual(design.contrast(p["rail_icon"], p["sheet"]), 3.0)
                self.assertGreaterEqual(design.contrast(p["rail_icon"], p["rail_press"]), 3.0)
                for row in (".ds-rail-item.is-open", ".ds-hp-room.is-open"):
                    self.assertRegex(css, re.escape(f".ds.ds-{name} {row} {{") + f" background: {p['on']};")

    def test_accents_are_not_warnings(self):
        """Egyik kiemelés sem téveszthető össze a figyelmeztetéssel, az időzítővel és a veszéllyel; a bordóhoz közeli
        piros gombon ikon is van, a figyelmeztetésnek mindkét témában sötét kerete."""
        def lab(color):
            r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                       for v in (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)))
            xyz = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505, 0.2126 * r + 0.7152 * g + 0.0722 * b, \
                (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089
            x, y, z = (v ** (1 / 3) if v > 0.008856 else 7.787 * v + 16 / 116 for v in xyz)
            return 116 * y - 16, 500 * (x - y), 200 * (y - z)
        for name, key, p in self.looks():
            for a, b in (("on", "warn"), ("on", "coil"), ("warn", "coil"), ("on", "danger")):
                far = sum((u - v) ** 2 for u, v in zip(lab(p[a]), lab(p[b]), strict=True)) ** 0.5
                self.assertGreater(far, 25 if (key, b) == ("bordeaux", "danger") else 40, (name, key, a, b))
        css = design.build_css(2 / 3)
        self.assertEqual(len(re.findall(r"\.ds-btn\.is-danger \{[^}]*background-image: url\(\"data:image/svg", css)), 2)
        for selector in (".ds-hp-tile.is-warn {", ".ds-hp-btn.is-ask {"):
            for line in (ln for ln in css.split("\n") if selector in ln):
                self.assertIn("box-shadow: inset", line)

    def test_flat_without_light_and_glow(self):
        """A felületek síkok: nincs rajtuk színátmenet, színes árnyék vagy fényperem; árnyék csak a lebegő elemeké."""
        css = design.build_css(2 / 3) + design.build_waybar_css(2 / 3, "light") + design.build_waybar_css(2 / 3, "dark")
        for line in css.split("\n"):
            if "gradient" in line:
                self.assertIn(".ds-dock-frame", line)
        css = "\n".join(line for line in css.split("\n") if ".ds-icon-lip" not in line)      # az appok ikonja a maga képe
        for shadow in re.findall(r"(?:box|text)-shadow: ([^;}]*)", css):
            for color in re.findall(r"rgba\((\d+), (\d+), (\d+)", shadow):
                self.assertEqual(color, ("0", "0", "0"), shadow)

    def test_lit_state_is_not_only_a_color(self):
        """A kiválasztott gomb felirata vastagabb is, mint a többié."""
        css = design.build_css(2 / 3)
        for rule in (".ds-choice-opt.is-sel label", ".ds-hp-segb.is-on label", ".ds-hp-btn.is-on label",
                     ".ds-apps-filter-btn.is-sel label", ".ds-wp-card.is-sel .ds-wp-title"):
            self.assertRegex(css, re.escape(rule) + r"[^{]*\{[^}]*font-weight: 700")

    def test_icon_colors_follow_theme(self):
        self.assertEqual(len({c for name in ("light", "dark") for c in design.icon_colors(name)}), 4)
        self.assertEqual(design.icon_colors("light")[1], design.palette("light")["on_fg"])

    def test_no_old_colors_left(self):
        """A 42. körig használt zöld, fehér és szürke felületszínek, a kiemelőszín és a tesztváltozója sehol."""
        old = ("#121c28", "#17222f", "#1f2b3a", "#2a3644", "#1a3330", "#d8fff0", "#e9eef2", "#eef2f5", "#2d8662", "#f0b44c",
               "#1f8a5b", "#0d131a", "#253344")
        root = os.path.dirname(SRC)
        files = [os.path.join(SRC, n) for n in os.listdir(SRC) if n.endswith(".py")]
        files += [os.path.join(root, "config.sh"), os.path.join(SRC, "pi5-touch-home-root")]
        for path in files:
            if not os.path.isfile(path) or path.endswith("ha_temps.py"):        # a hőfokszínek nem változtak
                continue
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for word in (*old, "PTH_ACCENT", "ACCENT_PRESETS", "accent_fg", "is-accent"):
                self.assertNotIn(word, text, os.path.basename(path))

    def test_css_builds_both_themes(self):
        css = design.build_css(2 / 3)
        self.assertIn(".ds.ds-light .ds-rail", css)
        self.assertIn(".ds.ds-dark .ds-rail", css)
        self.assertIn(".ds.ds-light.ds-home", css)
        self.assertIn(".ds.ds-dark.ds-home", css)
        self.assertIn(".ds .ds-home-clock", css)
        self.assertIn(".ds .ds-dock-btn", css)
        self.assertIn(".ds .ds-dock-frame", css)
        self.assertIn(".ds.ds-light .ds-dock-frame.is-all", css)
        self.assertIn(".ds.ds-dark .ds-dock-frame.is-all", css)
        self.assertIn(".ds .ds-dock-frame.is-app-calendar", css)
        self.assertIn(".ds.ds-light .ds-apps-panel", css)
        self.assertIn(".ds.ds-dark .ds-apps-panel", css)
        self.assertIn(".ds entry.ds-apps-search", css)
        self.assertIn(".ds .ds-apps-filter-btn", css)
        self.assertIn(".ds .ds-apps-tile", css)
        self.assertIn(".ds.ds-modal-backdrop", css)
        self.assertIn(".ds .ds-modal-panel", css)
        self.assertIn(".ds .ds-dock-frame.is-wg-0", css)
        self.assertIn(".ds.ds-light .ds-glass", css)
        self.assertIn(".ds .ds-wp-card", css)
        self.assertIn(".ds .ds-foot", css)
        self.assertIn(".ds .ds-plate-scroll", css)
        self.assertIn("window.ds-switcher-win", css)
        self.assertIn(".ds .ds-switcher-panel", css)
        self.assertIn("ds-switcher-in", css)
        self.assertNotIn(".ds-back", css)
        self.assertNotIn("{", css.replace("{ ", "").split("}")[-1])   # nincs formázatlan maradék
        self.assertEqual(css.count("{"), css.count("}"))

    def test_waybar_css_themes_and_scales(self):
        for name in ("light", "dark"):
            for align in ("left", "center", "right"):
                for scale, want_w, want_icon in (
                    (2 / 3, "min-width: 68px;", "background-size: 28px 28px;"),
                    (1.0, "min-width: 102px;", "background-size: 42px 42px;"),
                ):
                    with self.subTest(theme=name, align=align, scale=scale):
                        css = design.build_waybar_css(
                            scale, name, icon_dir="/tmp/wb-icons", nav_align=align)
                        self.assertEqual(css.count("{"), css.count("}"))
                        self.assertIn(want_w, css)
                        self.assertIn(want_icon, css)
                        self.assertIn("color: transparent;", css)
                        self.assertIn("tooltip {", css)
                        for mod in ("#custom-back", "#custom-home", "#custom-switcher",
                                    "#custom-kb", "#custom-quick"):
                            self.assertIn(mod, css)
                        self.assertNotIn("#custom-home.active", css)
                        self.assertNotIn("/tmp/wb-icons/nav_home_active.svg", css)
                        self.assertIn("#custom-home:hover", css)
                        self.assertIn("#custom-switcher.active", css)
                        pal = design.palette(name)
                        self.assertIn(pal["bar"], css)
                        self.assertIn(pal["on"], css)
                        self.assertNotIn("border-top", css)
                        if align == "right":
                            self.assertIn("#custom-quick { margin-left:", css)
                            self.assertIn("#custom-switcher { margin-right:", css)
                        elif align == "left":
                            self.assertIn("#custom-back { margin-left:", css)
                            self.assertIn("#custom-quick { margin-right:", css)
        specs = design.waybar_icon_specs("dark")
        self.assertEqual(len(specs), 9)
        for _out_fn, svg_name, color in specs:
            with open(os.path.join(SRC, "icons", svg_name + ".svg"), encoding="utf-8") as f:
                rendered = design.icon_svg(f.read(), color, 28)
            self.assertNotIn("currentColor", rendered)
            self.assertIn(color, rendered)

    def test_waybar_config_all_alignments(self):
        c_left = design.build_waybar_config(2 / 3, "left")
        self.assertEqual(c_left["height"], 56)
        self.assertEqual(c_left["modules-left"], ["custom/back", "custom/home", "custom/switcher"])
        self.assertEqual(c_left["modules-center"], [])
        self.assertEqual(c_left["modules-right"], ["custom/kb", "custom/quick"])
        c_ctr = design.build_waybar_config(2 / 3, "center")
        self.assertEqual(c_ctr["modules-left"], [])
        self.assertEqual(c_ctr["modules-center"], ["custom/back", "custom/home", "custom/switcher"])
        self.assertEqual(c_ctr["modules-right"], ["custom/kb", "custom/quick"])
        c_right = design.build_waybar_config(1.0, "right")
        self.assertEqual(c_right["height"], 84)
        self.assertEqual(c_right["modules-left"], ["custom/quick", "custom/kb"])
        self.assertEqual(c_right["modules-center"], [])
        self.assertEqual(c_right["modules-right"], ["custom/back", "custom/home", "custom/switcher"])
        for c in (c_left, c_ctr, c_right):
            for mod in ("custom/back", "custom/home", "custom/switcher", "custom/kb", "custom/quick"):
                self.assertFalse(c[mod]["tooltip"])
            self.assertNotIn("custom/rotate", c)
            self.assertEqual(c["custom/back"]["tooltip-format"], "Vissza")
            self.assertEqual(c["custom/back"]["format"], "\u200b")
            self.assertEqual(c["custom/home"]["format"], "\u200b")
            self.assertNotIn("exec", c["custom/home"])
            for wmod in ("custom/switcher", "custom/kb", "custom/quick"):
                self.assertTrue(c[wmod]["exec"].startswith("trap '' USR1; exec "))
                self.assertEqual(c[wmod]["restart-interval"], 1)

    def test_every_button_is_in_the_fallback_bar(self):
        for align in ("left", "center", "right"):
            c = design.build_waybar_config(2 / 3, align)
            mods = c["modules-left"] + c["modules-center"] + c["modules-right"]
            self.assertEqual(sorted(mods), ["custom/back", "custom/home", "custom/kb", "custom/quick", "custom/switcher"])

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

    def test_logo_svgs_and_helper(self):
        import xml.etree.ElementTree as ET
        root_dir = os.path.dirname(SRC)
        light_p = os.path.join(root_dir, "docs", "logo", "logo.svg")
        dark_p = os.path.join(root_dir, "docs", "logo", "logo-dark.svg")
        with open(light_p, encoding="utf-8") as f:
            light_src = f.read()
        with open(dark_p, encoding="utf-8") as f:
            dark_src = f.read()
        self.assertEqual(light_src, design.logo_svg("#15181b", "#2f49f5"))
        self.assertEqual(dark_src, design.logo_svg("#f2f4f5", "#4b62f7"))
        for src in (light_src, dark_src):
            el = ET.fromstring(src)
            self.assertEqual(el.get("viewBox"), "0 0 100 100")
        sized = design.logo_svg("#f2f4f5", "#c0405a", 52)
        self.assertIn('width="52" height="52"', sized)
        self.assertIn('stroke="#f2f4f5"', sized)
        self.assertIn('fill="#c0405a"', sized)
        with self.assertRaises(ValueError):
            design.logo_svg("bad", "#ffffff", 52)
        with self.assertRaises(ValueError):
            design.logo_svg("#ffffff", 'red" x="1', 52)

    def test_settings_close_button_and_about_css(self):
        css = design.build_css(2 / 3)
        for token in (
            ".ds .ds-settings-sheet .ds-page-head",
            ".ds .ds-settings-close",
            ".ds .ds-settings-close-dot",
            ".ds .ds-about-hero",
            ".ds .ds-about-badge",
            ".ds .ds-about-name",
            ".ds.ds-light .ds-settings-close-dot",
            ".ds.ds-dark .ds-settings-close-dot",
            ".ds.ds-light .ds-about-badge",
            ".ds.ds-dark .ds-about-badge",
        ):
            self.assertIn(token, css)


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
        cfg = {"location": {"lat": 47.4979, "lon": 19.0402}, "display": {"theme": "auto", "accent": "teal"}}      # a régi kiemelőszínnek nincs hatása
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_DEMO_THEME", None)
            tname, _align = display.resolved_appearance(cfg=cfg, now=winter_after_sunset)
            self.assertEqual(tname, "dark")
            self.assertIn(f"window.active.title.bg.color: {design.palette('dark')['bar']}",
                          design.build_labwc_themerc(1.0, tname))


class TestSlider(unittest.TestCase):
    def test_snap(self):
        self.assertEqual(design.slider_snap(102, 80, 130, 5), 100)
        self.assertEqual(design.slider_snap(500, 80, 130, 5), 130)

    def test_empty_at_the_least_and_full_at_the_most(self):
        self.assertEqual([design.slider_share(v, 0, 100) for v in (0, 5, 50, 100)], [0.0, 0.05, 0.5, 1.0])
        self.assertEqual(design.slider_share(10, 10, 100), 0.0)

    def test_value_under_the_finger(self):
        w = 540
        for x, want in ((0, 0), (-40, 0), (w - 1, 100), (w + 50, 100), (w / 2, 50), (w * 0.31, 30)):
            self.assertEqual(design.slider_value_at(x, w, 0, 100, 5), want, x)
        self.assertEqual(design.slider_value_at(10, 0, 80, 130, 5), 80)
        for v in range(0, 101, 5):           # a kitöltés széle ott áll, ahol az ujj
            self.assertEqual(design.slider_value_at(w * design.slider_share(v, 0, 100), w, 0, 100, 5), v)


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
        self.assertEqual(cfg["display"]["wallpaper"], "builtin:egbolt")
        self.assertTrue(cfg["display"]["animations"])
        self.assertEqual(cfg["display"]["bar_layout"], "right")
        self.assertIs(cfg["display"]["bar_waybar"], False)
        self.assertEqual(cfg["display"]["accent"], "mono")

    def test_valid_values_kept(self):
        cfg = self._load({
            "display": {
                "theme": "dark",
                "accent": "plum",
                "nav_align": "center",
                "bar_layout": "left",
                "bar_waybar": True,
                "animations": False,
                "wallpaper": "builtin:erdos_zold",
            },
        })
        self.assertEqual(cfg["display"], {
            "animations": False,
            "theme": "dark",
            "accent": "plum",
            "nav_align": "center",
            "bar_layout": "left",
            "bar_apps": False,
            "nav_mode": "buttons", "nav_told": False,
            "bar_waybar": True,
            "wallpaper": "builtin:erdos_zold",
            "brightness": 100, "cpu_graph": False,
        })

    def test_old_default_wallpaper_becomes_the_sky(self):
        """Aki nem választott, annál a régi alap került a fájlba: Égbolt. Ugyanaz a kép ma külön néven választható."""
        for old, new in (("builtin:konyha_hajnali", "builtin:egbolt"), ("builtin:reggeli_para", "builtin:reggeli_para"),
                         ("picture:nyaralas.jpg", "picture:nyaralas.jpg")):
            self.assertEqual(self._load({"display": {"wallpaper": old}})["display"]["wallpaper"], new)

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
        self.assertEqual(cfg["display"]["wallpaper"], "builtin:egbolt")
        self.assertEqual(cfg["display"]["accent"], "mono")

    def test_keys_match_design_and_theme(self):
        self.assertEqual(settings.defaults()["display"]["accent"], theme.DEFAULT_ACCENT)
        self.assertEqual(set(settings.THEME_MODES), {k for k, _ in design.THEME_MODES})
        self.assertEqual(set(settings.BAR_LAYOUTS), {k for k, _ in design.BAR_LAYOUTS})
        self.assertEqual(settings.DEFAULT_BAR_LAYOUT, design.DEFAULT_BAR_LAYOUT)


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
        self.assertEqual(design.page_transition("home", "settings"), "slide_left")
        self.assertEqual(design.page_transition("settings", "home"), "slide_right")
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
