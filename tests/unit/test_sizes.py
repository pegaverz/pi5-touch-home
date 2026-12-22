"""20/B: négy méretfokozat – a tárolt értéktől a Chromium, a GTK és az Android szorzójáig."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from unittest import mock

import _helpers

import android
import design
import display
import settings

STEPS = [f for f, _n in settings.SIZE_STEPS]


class TestSteps(unittest.TestCase):
    def test_names_have_no_percent(self):
        self.assertEqual([n for _f, n in settings.SIZE_STEPS], ["Kicsi", "Normál", "Nagy", "Extra nagy"])
        with open(os.path.join(_helpers.SRC, "settings_frame.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("felületméret", src.lower())
        self.assertIn("ds.Choice(list(pth_settings.SIZE_STEPS)", src)

    def test_nearest_step(self):
        for v, want in ((0.8, .9), (0.94, .9), (0.95, 1.0), (1, 1.0), (1.05, 1.0), (1.06, 1.1), (1.15, 1.1),
                        (1.16, 1.2), (1.3, 1.2), (0, 1.0), (None, 1.0), ("1.2", 1.0), (True, 1.0), (9, 1.0),
                        (float("nan"), 1.0)):
            self.assertEqual(settings.snap_size(v), want, v)


    def test_wallpaper_cards_fit_in_four_columns(self):
        fn = _helpers.load_defs("settings_frame.py", ["wp_card_dp"], {"pth_settings": settings})["wp_card_dp"]
        self.assertEqual([fn(f) for f in STEPS], [156, 156, 156, 137])


class SizeCase(unittest.TestCase):
    """Ideiglenes HOME a valódi display.py / android.py alatt."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = t.name
        cfg = os.path.join(self.home, ".config/pi5-touch-home")
        self.sets = {}
        for name, val in {
            "HOME": self.home, "CFG_DIR": cfg, "STATE": os.path.join(cfg, "display.json"),
            "ENV_FILE": os.path.join(cfg, "display.env"), "LOG": os.path.join(self.home, "d.log"),
            "TRIAL": os.path.join(self.home, ".cache/pi5-touch-home/display-trial.json"),
            "CHROME_INIT": os.path.join(self.home, ".chromium-browser.init"),
            "TPL": os.path.join(self.home, "nincs-sablon"),
            "gsettings": lambda _s, k, v: self.sets.update({k: v}),
            "gsettings_get": lambda _s, _k: "1.25",
        }.items():
            p = mock.patch.object(display, name, val)
            p.start()
            self.addCleanup(p.stop)

    def store(self, mode, factor):
        display.save(display.STATE, {"mode": mode, "scale_factor": factor})

    def generate(self, mode, factor):
        self.store(mode, factor)
        st = display.state()
        w, h = display.parse_mode(mode)
        s = display.ui_scale(w, st["scale_factor"])
        display.generate(s, st["scale_factor"], width=w, height=h)
        bars = design.wm_metrics(s)["bar"]
        os.makedirs(os.path.join(display.CFG_DIR, "labwc"), exist_ok=True)
        os.makedirs(os.path.join(display.CFG_DIR, "waybar"), exist_ok=True)
        with open(os.path.join(display.CFG_DIR, "labwc/themerc-override"), "w") as f:
            f.write(f"window.button.height: {bars}\nwindow.titlebar.padding.height: 0\n")
        with open(os.path.join(display.CFG_DIR, "waybar/config.jsonc"), "w") as f:
            json.dump({"height": design.dp(design.SIZE["wb_height"], s)}, f)
        with open(display.CHROME_INIT, encoding="utf-8") as f:
            return float(re.search(r"device-scale-factor=([\d.]+)", f.read()).group(1))


class TestEverySizeEverywhere(SizeCase):
    def test_old_value_is_snapped_and_saved(self):
        self.generate("1280x720", 1.25)
        with open(display.STATE, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["scale_factor"], 1.2)

    def test_android_untouched_at_normal(self):
        for mode, dpi in (("1280x720", 165), ("1920x1080", 247)):
            self.generate(mode, 1.0)
            self.assertEqual(android.recommended_density(self.home), dpi)
            self.assertEqual(android.recommended_font_scale(self.home), 1.0)

    def test_browser_gtk_and_android_text_match(self):
        for mode in ("1280x720", "1920x1080"):
            w, h = display.parse_mode(mode)
            normal = android.normal_density(w, h)
            for f in STEPS:
                with self.subTest(mode=mode, size=f):
                    chrome = self.generate(mode, f)
                    dpi = android.recommended_density(self.home)
                    text = dpi / 160 * android.recommended_font_scale(self.home)
                    self.assertAlmostEqual(chrome, normal / 160 * f, places=3)
                    self.assertAlmostEqual(text / chrome, 1.0, delta=0.012)
                    self.assertAlmostEqual(float(self.sets["text-scaling-factor"]), chrome, places=3)
                    self.assertLessEqual(dpi, normal, "a DPI sosem nő")
                    _w, client_h, _d, _b = android.client_dimensions(self.home)
                    self.assertGreaterEqual(client_h * 160 / dpi, 600, "YouTube táblagépes marad")

    def test_scale_command(self):
        self.store("1280x720", 1.0)
        calls = []
        with mock.patch.object(display, "apply_current", lambda f: calls.append(f)), \
                mock.patch.object(display, "sync_android_density", lambda: calls.append("android")), \
                mock.patch.object(display, "restart_panels", lambda: calls.append("panel")):
            self.assertEqual(display.cmd_scale("1.1"), 0)
            self.assertEqual(calls, [1.1, "android", "panel"])
            self.assertEqual(display.cmd_scale("1.1"), 0)
            self.assertEqual(len(calls), 3, "azonos fokozatnál nincs újraindítás")
            for bad in ("x", "0", "nan", "120"):
                self.assertEqual(display.cmd_scale(bad), 64, bad)
        self.assertEqual(display.state()["scale_factor"], 1.1)


@unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")
class TestLiveAndroidFont(unittest.TestCase):
    """A root segéd valódi részlete hamis Android `settings` paranccsal: csak eltérésnél ír."""

    def run_part(self, cur, want):
        with open(_helpers.ROOT_HELPER, encoding="utf-8") as f:
            part = re.search(r'^CUR_FONT=.*?\|\| true$', f.read(), re.S | re.M).group(0)
        part = part.replace('\\"', '"').replace("\\$", "$")
        script = ('settings() { if [ "$1" = get ]; then echo "$FAKE"; else echo "put $4" >&2; fi; }\n'
                  f"FAKE='{cur}'; TARGET_FONT='{want}'\n" + part.replace(">/dev/null 2>&1 || true", "") + "\ntrue")
        r = subprocess.run([_helpers.find_bash(), "-c", script], capture_output=True, text=True, timeout=30)
        return r.stderr.strip()

    def test_only_writes_on_difference(self):
        for cur, want, out in (("null", "1.00", ""), ("1.0", "1.00", ""), ("1", "1.00", ""), ("1.1", "1.10", ""),
                               ("1.0", "1.10", "put 1.10"), ("null", "0.90", "put 0.90"),
                               ("1.25", "1.00", "put 1.00")):
            self.assertEqual(self.run_part(cur, want), out, (cur, want))


if __name__ == "__main__":
    unittest.main()
