"""63b kör 2. rész: számbillentyűzet (number, pin) egységtesztjei."""
import os
import re
import tempfile
import unittest
from unittest import mock

import _helpers

import design
import osk_layout
import settings

SCREENS = ((1280, 720), (1920, 1080))
FACTORS = [f for f, _n in settings.SIZE_STEPS]


def _template():
    with open(os.path.join(_helpers.SRC, "squeekboard-hu.yaml"), encoding="utf-8") as f:
        return f.read()


def _parse_yaml_parts(text):
    outlines = {}
    for m in re.finditer(r"^\s+([a-z0-9_-]+):\s*\{\s*width:\s*([0-9.]+),\s*height:\s*([0-9.]+)\s*\}", text, flags=re.M):
        outlines[m.group(1)] = (float(m.group(2)), float(m.group(3)))
    views_sec, _sep, btns_sec = text.partition("\nbuttons:\n")
    views_body = views_sec.split("\nviews:\n", 1)[1]
    view_names = re.findall(r"(?m)^    ([a-z0-9_]+):\s*$", views_body)
    views = {}
    for v in view_names:
        body = re.search(rf"(?ms)^    {re.escape(v)}:\n(.*?)(?=^    \w+:|^\S|\Z)", views_body).group(1)
        views[v] = [re.sub(r"\\(.)", r"\1", r).split() for r in re.findall(r'^\s+- "(.*)"$', body, flags=re.M)]
    defined = set()
    outline_map = {}
    cur_b = None
    for ln in btns_sec.splitlines():
        if ln.startswith("    ") and not ln.startswith("     ") and ":" in ln:
            kp, _, rest = ln.strip().partition(":")
            cur_b = kp.strip().strip('"').strip("'")
            defined.add(cur_b)
            mo = re.search(r'\boutline:\s*["\']?([^"\'\s,}]+)', rest)
            if mo:
                outline_map[cur_b] = mo.group(1)
        elif ln.startswith("        outline:"):
            outline_map[cur_b] = ln.split(":", 1)[1].strip().strip('"').strip("'")
    return outlines, views, defined, outline_map, btns_sec


class NumericLayoutTest(unittest.TestCase):
    def test_every_view_row_width_buttons_and_targets_across_all_modes(self):
        tmpl = _template()
        want_views = ["base", "letters", "upper", "symbols", "emoji_1", "emoji_2", "emoji_3"]
        for pin in (False, True):
            for w, h in SCREENS:
                for f in FACTORS:
                    for v in osk_layout.VARIANTS:
                        txt = osk_layout.build_numeric_keyboard(tmpl, v, w, h, f, pin=pin)
                        outlines, views, defined, outline_map, btns_sec = _parse_yaml_parts(txt)
                        self.assertEqual(list(views), want_views, (pin, w, h, f, v))
                        m = osk_layout.numeric_metrics(v, w, h, f)

                        # Minden nézet minden sora azonos széles, minden többkarakteres gombnévhez van leírás
                        for vname, rows in views.items():
                            want_rows = osk_layout.NUM_ROWS if vname == "base" else osk_layout.ROWS
                            want_w = m["pad_w"] if vname == "base" else osk_layout.COLS * m["key"]
                            want_h = osk_layout.NUM_ROW_U if vname == "base" else osk_layout.ROW_U
                            self.assertEqual(len(rows), want_rows, (pin, vname))
                            for i, row in enumerate(rows):
                                rw = 0.0
                                for k in row:
                                    if len(k) > 1:
                                        self.assertIn(k, defined, f"hiányzó gomb: pin={pin} {vname}/{k}")
                                    oname = outline_map.get(k, "default")
                                    self.assertIn(oname, outlines, f"hiányzó outline: {oname}")
                                    kw, kh = outlines[oname]
                                    self.assertAlmostEqual(kh, want_h, places=2, msg=(vname, k))
                                    rw += kw
                                self.assertAlmostEqual(rw, want_w, places=2, msg=(pin, v, w, h, f, vname, i))

                        # A 4 sor kitölti az 5 sor teljes magasságát
                        self.assertAlmostEqual(osk_layout.NUM_ROWS * osk_layout.NUM_ROW_U,
                                               osk_layout.ROWS * osk_layout.ROW_U, places=4)

                        # Szélességi arány: Széles <= 60%, Középső ~ 45%, középen; a 0 a 8 alatt van
                        pts = osk_layout.key_centers(txt, v, w, h, 56, f, view="base", numeric=True)
                        at = {k: (x, y) for _r, k, x, y in pts}
                        self.assertAlmostEqual(at["num_0"][0], at["num_8"][0], places=3, msg="0 a 8 alatt")
                        self.assertAlmostEqual(at["num_0"][0], at["num_5"][0], places=3)
                        self.assertAlmostEqual(at["num_0"][0], at["num_2"][0], places=3)
                        self.assertAlmostEqual(m["pad_w"] * m["px"] / w,
                                               osk_layout.NUM_SHARE[v], places=3, msg=(v, w, h, f))

                        # Minden view-cél létezik, és Shift/ABC/123 helyesen vált
                        for target in set(re.findall(r'(?:set_view|lock_view|unlock_view):\s*"([^"]+)"', btns_sec)):
                            self.assertIn(target, views, f"ismeretlen nézet: {target}")
                        self.assertIn('set_view: "letters"', btns_sec)
                        self.assertIn('unlock_view: "letters"', btns_sec)
                        self.assertIn('set_view: "base"', btns_sec)
                        self.assertNotIn('unlock_view: "base"', btns_sec)

    def test_number_has_punctuation_and_pin_omits_it(self):
        tmpl = _template()
        num_txt = osk_layout.build_numeric_keyboard(tmpl, "wide", 1280, 720, 1.0, pin=False)
        pin_txt = osk_layout.build_numeric_keyboard(tmpl, "wide", 1280, 720, 1.0, pin=True)
        for tok in ("num_comma", "num_dot", "num_minus"):
            self.assertIn(tok, num_txt)
            self.assertNotIn(tok, pin_txt)
        for tok in ("pin_blank_l", "pin_blank_r", "pin_blank_side"):
            self.assertIn(tok, pin_txt)
            self.assertNotIn(tok, num_txt)

    def test_full_keyboard_unchanged_and_generate_writes_number_and_pin(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osk_layout, "CFG_DIR", d):
            self.assertTrue(osk_layout.generate(1280, 720, 1.0, name="wide"))
            with open(os.path.join(osk_layout.keyboards_dir(), "hu.yaml"), encoding="utf-8") as f:
                full = f.read()
            self.assertNotIn("show_num", full)
            self.assertNotIn("num_0", full)
            for kind in ("number", "pin"):
                for fn in ("hu.yaml", "hu_wide.yaml"):
                    p = os.path.join(osk_layout.keyboards_dir(), kind, fn)
                    self.assertTrue(os.path.isfile(p), p)
                    with open(p, encoding="utf-8") as f:
                        txt = f.read()
                    self.assertIn("num_0", txt)
                    self.assertIn("show_num", txt)

    def test_css_keeps_rounded_corners_for_pin_and_styles_numeric_keys(self):
        for theme in ("light", "dark"):
            css = osk_layout.build_css(theme)
            pal = design.palette(theme)
            self.assertIn("sq_view.pin sq_button", css)
            self.assertIn("sq_view sq_button.num-enter", css)
            self.assertIn("sq_view sq_button.num-blank", css)
            self.assertIn(pal["on"], css)


if __name__ == "__main__":
    unittest.main()
