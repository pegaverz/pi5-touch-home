"""24. kör: alacsonyabb billentyűzet, két kiosztás-változat, elkülönített tesztnapló."""
import json
import math
import os
import re
import tempfile
import unittest
from unittest import mock

import _helpers
import design
import display
import event_log
import bar_touch
import osk_layout
import osk_proxy
import settings

SCREENS = ((1280, 720), (1920, 1080))
FACTORS = [f for f, _n in settings.SIZE_STEPS]


def _template():
    with open(os.path.join(_helpers.SRC, "squeekboard-hu.yaml"), encoding="utf-8") as f:
        return f.read()


def squeekboard_height(w, h, scale_h, scale_v, phys_mm=None):
    """A squeekboard 1.43.1 számítása (state.rs, get_preferred_height_and_arrangement)."""
    pw, ph = phys_mm or (60, 120)          # ismeretlen fizikai méretnél ezt feltételezi
    if pw < ph:                            # állónak hiszi: a képernyő fele × az ÁLLÓ szorzó
        ratio = (7 / 12) if min(pw, ph) < 115 else (5 / 16)
        base = min(int(h / ((h / w) / ratio)), h // 2)
        return min(int(base * scale_v), int(h * 2 / 3))
    ideal = math.ceil(9.48 * 4 * w / pw)
    base = min(max(h // 3, min(ideal, math.ceil(w * 500 / 1600))), h // 2)
    return min(int(base * scale_h), int(h * 2 / 3))


class HeightTest(unittest.TestCase):
    def test_old_setting_had_no_effect(self):
        """Ez volt a hiba: csak a fekvő szorzó volt beállítva, a kijelző pedig nem közöl méretet."""
        self.assertEqual(squeekboard_height(1280, 720, 0.62, 1.0), 360)
        self.assertEqual(squeekboard_height(1920, 1080, 0.50, 1.0), 540)

    def test_real_height_at_every_size_and_resolution(self):
        want = {(720, 0.9): 240, (720, 1.0): 266, (720, 1.1): 293, (720, 1.2): 302,
                (1080, 0.9): 360, (1080, 1.0): 400, (1080, 1.1): 440, (1080, 1.2): 453}
        for w, h in SCREENS:
            for f in FACTORS:
                kb = osk_layout.kb_height(h, f)
                self.assertEqual(kb, want[(h, f)])
                self.assertLessEqual(kb, h * 0.42 + 1e-9, (h, f))
                vals = {k: float(v) for _s, k, v in osk_layout.gsettings_values(h, f)}
                sh = vals["scale-in-horizontal-screen-orientation"]
                sv = vals["scale-in-vertical-screen-orientation"]
                self.assertEqual(squeekboard_height(w, h, sh, sv), kb, (h, f, "ismeretlen fizikai méret"))
                self.assertEqual(squeekboard_height(w, h, sh, sv, (344, 194)), kb, (h, f, '15,6" fizikai méret'))

    def test_current_height_prefers_the_measured_value(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osk_layout, "CFG_DIR", d), \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            self.assertEqual(osk_layout.current_height(720), 266, "adat nélkül a hívó magasságából")
            osk_layout.generate(1920, 1080, 1.1)
            self.assertEqual(osk_layout.current_height(720), 440, "a generált kijelzőméretből")
            self.assertTrue(osk_proxy.write_osk_state(True, 351))
            self.assertEqual(osk_layout.current_height(720), 351, "nyitva a mért érték")
            osk_proxy.write_osk_state(False, 0)
            self.assertEqual(osk_layout.current_height(720), 440)


class LayoutTest(unittest.TestCase):
    def test_every_key_is_kept_in_both_variants(self):
        keys = {}
        for v in osk_layout.VARIANTS:
            keys[v] = [(r, k) for r, k, _x, _y in osk_layout.key_centers(_template(), v, 1280, 720, 56)]
        self.assertEqual(keys["wide"], keys["center"])
        names = {k for _r, k in keys["wide"]}
        self.assertTrue(set("0123456789qwertzuiopőúöasdfghjkléáűüíyxcvbnmó@/?!.,-") <= names)
        self.assertTrue({"Tab", "show_upper", "show_upper_r", "show_symbols", "show_emoji",
                         "BackSpace", "Return", "Left", "Right", "hide_kb", "space"} <= names)
        self.assertNotIn("preferences", names)

    def test_wide_fills_and_center_is_centered(self):
        for w, h in SCREENS:
            for f in FACTORS:
                for v in osk_layout.VARIANTS:
                    m = osk_layout.metrics(v, w, h, f)
                    left = m["side"] * m["px"]
                    pts = osk_layout.key_centers(_template(), v, w, h, 56, f)
                    for row in range(osk_layout.ROWS):
                        xs = [p[2] for p in pts if p[0] == row]
                        self.assertGreater(min(xs), left)
                        self.assertLess(max(xs), w - left)
                        # A bal és jobb margó a gombok külső szélén egyezik
                        self.assertAlmostEqual(min(xs) - left, (w - left) - max(xs), delta=1.5 * m["key"] * m["px"])
                    self.assertEqual(m["side"] == 0, v == "wide")
                    if v == "center":
                        self.assertGreater(m["side"], 0, (w, h, f))
                    ys = [p[3] for p in pts]
                    self.assertGreater(min(ys), h - 56 - osk_layout.kb_height(h, f))
                    self.assertLess(max(ys), h - 56)

    def test_key_centers_match_the_layout_grid(self):
        """A 720p-s Normál (wide) kiosztás sorszélei és gombközéppontjai pontosan illeszkednek."""
        unit = 1280 / osk_layout.COLS
        row_h = osk_layout.kb_height(720, 1.0) / osk_layout.ROWS
        top = 720 - 56 - osk_layout.kb_height(720, 1.0)
        at = {k: (x, y) for _r, k, x, y in osk_layout.key_centers(_template(), "wide", 1280, 720, 56)}
        self.assertAlmostEqual(at["0"][0], 0.5 * unit, places=3)
        self.assertAlmostEqual(at["0"][1], top + 0.5 * row_h, places=3)
        self.assertAlmostEqual(at["BackSpace"][0], 13.75 * unit, places=3)
        self.assertAlmostEqual(at["Tab"][0], 1.25 * unit, places=3)
        self.assertAlmostEqual(at["Return"][0], 13.5 * unit, places=3)
        self.assertAlmostEqual(at["show_upper"][0], 0.625 * unit, places=3)
        self.assertAlmostEqual(at["show_upper_r"][0], 13.875 * unit, places=3)
        self.assertAlmostEqual(at["hide_kb"][0], 13.875 * unit, places=3)
        self.assertAlmostEqual(at["hide_kb"][1], top + 4.5 * row_h, places=3)

    def test_center_key_is_laptop_sized(self):
        for w, h in SCREENS:
            m = osk_layout.metrics("center", w, h, 1.0)
            mm = 15.6 * 25.4 * 16 / math.hypot(16, 9) / w
            self.assertAlmostEqual(m["key"] * m["px"] * mm, 17, delta=0.5)
            self.assertAlmostEqual(osk_layout.ROW_U * m["px"] * mm, 14.5, delta=0.5)

    def test_every_row_fits_and_outlines_and_buttons_exist(self):
        """Minden nézet minden sora pontosan COLS széles, minden gombnév és cél létezik."""
        t = _template()
        views = re.findall(r"(?m)^    ([a-z0-9_]+):\s*$", t.split("\nbuttons:\n")[0].split("\nviews:\n")[1])
        self.assertEqual(views, ["base", "upper", "symbols", "emoji_1", "emoji_2", "emoji_3"])
        btns_sec = t.partition("\nbuttons:\n")[2]
        defined = set()
        for ln in btns_sec.splitlines():
            if ln.startswith("    ") and not ln.startswith("     ") and ":" in ln:
                defined.add(ln.strip().partition(":")[0].strip().strip('"').strip("'"))
        for view in views:
            body = re.search(rf"(?ms)^    {re.escape(view)}:\n(.*?)(?=^    \w+:|^\S)", t).group(1)
            rows = [re.sub(r"\\(.)", r"\1", r).split() for r in re.findall(r'^\s+- "(.*)"$', body, flags=re.M)]
            self.assertEqual(len(rows), osk_layout.ROWS, view)
            for row in rows:
                for k in row:
                    if len(k) > 1:
                        self.assertIn(k, defined, f"hiányzó gomb-leírás: {view}/{k}")
            for w, h in SCREENS:
                for f in FACTORS:
                    for v in osk_layout.VARIANTS:
                        m = osk_layout.metrics(v, w, h, f)
                        pts = osk_layout.key_centers(t, v, w, h, 56, f, view=view)
                        self.assertEqual({p[0] for p in pts}, set(range(osk_layout.ROWS)), (view, v, w, f))
                        left = m["side"] * m["px"]
                        top = h - 56 - osk_layout.kb_height(h, f)
                        for p in pts:
                            self.assertGreater(p[2], left, (view, p))
                            self.assertLess(p[2], w - left, (view, p))
                            self.assertGreater(p[3], top, (view, p))
                            self.assertLess(p[3], h - 56, (view, p))
            # Minden sor pontosan azonos szélességű (COLS × alapgomb)
            outline_map = {}
            cur_b = None
            for ln in btns_sec.splitlines():
                if ln.startswith("    ") and not ln.startswith("     ") and ":" in ln:
                    kp, _, rest = ln.strip().partition(":")
                    cur_b = kp.strip().strip('"').strip("'")
                    mo = re.search(r'\boutline:\s*["\']?([^"\'\s,}]+)', rest)
                    if mo:
                        outline_map[cur_b] = mo.group(1)
                elif ln.startswith("        outline:"):
                    outline_map[cur_b] = ln.split(":", 1)[1].strip().strip('"').strip("'")
            for i, row in enumerate(rows):
                rw = sum(osk_layout.KEY_WIDTHS[outline_map.get(k, "default")] for k in row)
                self.assertAlmostEqual(rw, osk_layout.COLS, places=4, msg=f"{view} sor {i}: {rw}")
        for name in set(re.findall(r'outline: "([^"]+)"', t)):
            self.assertIn(name, osk_layout.KEY_WIDTHS)
            self.assertIn(f"    {name}: {{ width", osk_layout.build_keyboard(t, "center", 1280, 720))
        for target in set(re.findall(r'(?:set_view|lock_view|unlock_view):\s*"([^"]+)"', btns_sec)):
            self.assertIn(target, views, f"ismeretlen nézet: {target}")
        self.assertNotIn("show_prefs", btns_sec)
        self.assertNotIn("preferences", defined)

    def test_same_scale_in_both_directions(self):
        """A panel és a kiosztás aránya egyezik, így a sarkok és a betűk nem torzulnak."""
        for v in osk_layout.VARIANTS:
            m = osk_layout.metrics(v, 1920, 1080, 1.2)
            total = 2 * m["side"] + osk_layout.COLS * m["key"]
            self.assertAlmostEqual(1920 / total, osk_layout.kb_height(1080, 1.2) / (osk_layout.ROWS * osk_layout.ROW_U), places=6)


class VariantSwitchTest(unittest.TestCase):
    def test_switch_and_back(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osk_layout, "CFG_DIR", d):
            self.assertEqual(osk_layout.child_env({"A": "1"}), {"A": "1"}, "generálás előtt a gyári marad")
            self.assertTrue(osk_layout.generate(1920, 1080, 1.1))
            osk_layout.write_style()
            self.assertFalse(osk_layout.generate(1920, 1080, 1.1), "változás nélkül nem kell újratölteni")
            hu = os.path.join(osk_layout.keyboards_dir(), "hu.yaml")
            wide = open(hu, encoding="utf-8").read()
            self.assertEqual(osk_layout.variant(), "wide")
            self.assertEqual(osk_layout.switch_variant(), "center")
            self.assertEqual(osk_layout.variant(), "center")
            center = open(hu, encoding="utf-8").read()
            self.assertNotEqual(wide, center)
            self.assertEqual(osk_layout.expected_height(), 440, "a magasság váltáskor nem változik")
            for sub in ("url", "email", "terminal"):
                with open(os.path.join(osk_layout.keyboards_dir(), sub, "hu_wide.yaml"), encoding="utf-8") as f:
                    self.assertEqual(f.read(), center)
            self.assertFalse(osk_layout.generate(1920, 1080, 1.1), "méretgeneráláskor marad a választott")
            self.assertEqual(osk_layout.switch_variant(), "wide")
            self.assertEqual(open(hu, encoding="utf-8").read(), wide)
            env = osk_layout.child_env({})
            self.assertEqual(env["SQUEEKBOARD_KEYBOARDSDIR"], osk_layout.keyboards_dir())
            self.assertTrue(env["G_RESOURCE_OVERLAYS"].startswith("/sm/puri/squeekboard="))
            self.assertRaises(ValueError, osk_layout.switch_variant, "kicsi")

    def test_command_signals_the_running_keyboard(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osk_layout, "CFG_DIR", d), \
                mock.patch.object(osk_proxy, "send_osk_ctl", return_value=True) as ctl, \
                mock.patch("builtins.print"):
            self.assertEqual(osk_layout.main(["osk_layout.py", "center"]), 0)
            ctl.assert_called_once_with("reload_show")
            self.assertEqual(osk_layout.variant(), "center")
            self.assertEqual(osk_layout.main(["osk_layout.py", "x"]), 64)

    def test_long_press_switches_and_tap_toggles(self):
        t = bar_touch.Touch(10.0, 1155.0, 690.0)
        self.assertIsNone(osk_proxy.hold_action(t, 10.2), "még nem dőlt el")
        self.assertEqual(osk_proxy.hold_action(t, 10.7), "switch")
        t.up = 10.2
        self.assertEqual(osk_proxy.hold_action(t, 10.9), "toggle", "későn nézve is rövid nyomás volt")
        t.move(1155.0, 600.0)
        self.assertEqual(osk_proxy.hold_action(t, 10.9), "cancel", "a húzás se ne nyisson, se ne váltson")

    def test_window_restore_survives_the_keyboard_restart(self):
        """A squeekboard új kapcsolatot nyit: a lekicsinyített ablakot akkor is vissza kell állítani."""
        import socket
        av = osk_proxy.WindowAvoider()
        av.shrunk_app_id = "chromium"
        for _ in range(2):
            a, b = socket.socketpair()
            s = osk_proxy.SqueekboardProxySession(a, b, None, avoider=av)
            self.assertIs(s.avoider, av)
            s.close()
        self.assertEqual(av.shrunk_app_id, "chromium")


class _Anim:
    """A záró animáció felületének helyettesítője: feljegyzi, elnyeli-e épp az érintést."""

    def __init__(self):
        self.sock = self.layer_shell_id = 1
        self.swallow = False
        self.log = []

    def show(self, _frame, vis_h, on_mapped=None):
        self.log.append((vis_h, self.swallow))
        if on_mapped:
            on_mapped()

    def hide(self):
        self.swallow = False
        self.log.append(("hide", False))


class RestoreTest(unittest.TestCase):
    """A billentyűzet után minden ablak visszakapja a méretét."""

    def _restore(self, sizes, orig, shrunk, ident="b"):
        av, sent = osk_proxy.WindowAvoider(), []
        av._run_wtype_key = sent.append
        av.shrunk_app_id, av.shrunk_ident, av.shrunk_size = "app", ident, shrunk
        av.orig_w, av.orig_h = orig
        wins = [{"app_id": "app", "identifier": "a", "maximized": True, "active": False},
                {"app_id": "app", "identifier": "b", "maximized": False, "active": True}]
        fake = mock.Mock()
        fake.list_windows.return_value = wins
        fake.set_window_maximized.side_effect = lambda w: sent.append(w["identifier"])
        fake.query_toplevel_size.side_effect = lambda app_id=None, timeout=1, identifier=None: sizes[identifier]
        with mock.patch.object(osk_proxy, "pth_toplevels", fake), \
                mock.patch.object(osk_proxy, "splitter_running", lambda: False):
            started = av.start_restore()
            av.restore_done_ev.wait(2)
        return started, sent

    def test_window_that_cannot_shrink_enough_is_restored(self):
        started, sent = self._restore({"b": (1402, 738)}, (1280, 664), (1402, 738))
        self.assertTrue(started)
        self.assertEqual(sent[:1], ["b"], "Számológép")

    def test_second_window_of_the_same_app_is_restored(self):
        started, sent = self._restore({"a": (1280, 664), "b": (1402, 546)}, (1280, 664), (1402, 546))
        self.assertTrue(started)
        self.assertEqual(sent[:1], ["b"])

    def test_window_resized_by_someone_else_is_left_alone(self):
        self.assertEqual(self._restore({"b": (640, 664)}, (1280, 664), (1402, 546))[1], [])


class SplitFocusTest(unittest.TestCase):
    """Osztott nézet: az elrejtő gomb második, akaratlan érintése ne a másik ablakot aktiválja."""

    def _close(self, by_hide_key, animations=True):
        import socket
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        anim, clock = _Anim(), [100.0]
        s = osk_proxy.SqueekboardProxySession(a, b, anim)
        s.avoider.start_restore = lambda: False
        s.state, s.kb_h, s.last_frame = "OPEN", 240, (1, 240, 4, 0, b"")
        with mock.patch.object(osk_proxy.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(osk_proxy, "animations_enabled", lambda: animations):
            if by_hide_key:
                s.guard_until = clock[0] + osk_proxy.HIDE_GUARD_S
            s._begin_close_anim()
            states = []
            while s.state != "IDLE" and clock[0] < 102:
                states.append((round(clock[0] - 100, 2), s.state, anim.swallow))
                clock[0] += 0.02
                s.tick()
        return states, anim

    def test_hide_key_swallows_the_second_touch(self):
        for animations in (True, False):
            states, anim = self._close(True, animations)
            self.assertTrue(states and all(sw for _t, _s, sw in states), "végig elnyeli az érintést")
            self.assertGreaterEqual(states[-1][0], osk_proxy.HIDE_GUARD_S - 0.03)
            self.assertLess(states[-1][0], osk_proxy.HIDE_GUARD_S + 0.03, "utána rögtön szabad")
            self.assertEqual(states[-1][1], "CLOSE_GUARD")
            self.assertEqual(anim.log[-1], ("hide", False))

    def test_other_closings_do_not_block_the_app(self):
        states, _anim = self._close(False)
        self.assertFalse(any(sw for _t, _s, sw in states))
        self.assertLess(states[-1][0], 0.2)


class StyleTest(unittest.TestCase):
    def test_new_style_reloads_the_keyboard_once(self):
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osk_layout, "CFG_DIR", d), \
                mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(osk_proxy, "send_osk_ctl", return_value=True) as ctl:
            self.assertTrue(display.sync_osk(size=(1280, 720, 1.0)))
            self.assertFalse(display.sync_osk())
            self.assertEqual(ctl.call_args_list, [mock.call("reload")], "változás nélkül nem indul újra")
            with open(os.path.join(osk_layout.style_dir(), "style.css"), encoding="utf-8") as f:
                self.assertIn(design.palette("light")["on"], f.read())
            icon_p = os.path.join(osk_layout.style_dir(), "icons", osk_layout.HIDE_ICON_NAME)
            self.assertTrue(os.path.isfile(icon_p))
            with open(icon_p, encoding="utf-8") as f:
                svg = f.read()
            self.assertIn('fill="black"', svg)
            self.assertNotIn("currentColor", svg)

    def test_css_uses_design_colors_and_visible_press(self):
        for t in ("light", "dark"):
            css, pal = osk_layout.build_css(t), design.palette(t)
            press = re.search(r"sq_button:active,.*?background: (#\w+)", css, re.S).group(1)
            key = re.search(r"sq_view sq_button, .*?background: (#\w+)", css, re.S).group(1)
            self.assertGreaterEqual(design.contrast(press, pal["fg"]), 3.5, f"{t}: a betű lenyomva is olvasható")
            self.assertGreaterEqual(design.contrast(key, pal["fg"]), 7)
            self.assertGreaterEqual(design.contrast(key, press), 1.8, f"{t}: a lenyomás jól látszik")
            self.assertEqual(css.count("{"), css.count("}"))


@unittest.skipIf(os.name == "nt", "a Pi-n / Linuxon futó tesztekre vonatkozik")
class TestLogIsolation(unittest.TestCase):
    def test_logs_go_to_a_temporary_home(self):
        tmp = os.environ["PTH_UNIT_HOME"]
        with mock.patch.dict(os.environ):
            os.environ.pop("PTH_EVENTS_LOG", None)        # a run-static.sh ezzel külön fájlt is adhat
            self.assertTrue(event_log.log_path().startswith(tmp + os.sep))
        self.assertEqual(os.path.expanduser("~"), tmp)
        for fn in ("safe_mode.py", "launcher.py", "display_brightness.py"):
            self.assertTrue(_helpers.load_defs(fn, ["ERR_LOG"])["ERR_LOG"].startswith(tmp + os.sep), fn)
        self.assertTrue(osk_proxy.osk_pid_path().startswith(tmp + os.sep), "a futó billentyűzetnek sem szól")

    def test_every_test_file_loads_the_helpers(self):
        for fn in sorted(os.listdir(_helpers.HERE)):
            if fn.startswith("test_") and fn.endswith(".py"):
                with open(os.path.join(_helpers.HERE, fn), encoding="utf-8") as f:
                    self.assertRegex(f.read(), r"(?m)^\s*(import _helpers|from _helpers import)", fn)


class StateFileTest(unittest.TestCase):
    def test_state_file_has_the_height(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            osk_proxy.write_osk_state(True, 240)
            with open(osk_proxy.osk_state_path(), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["kb_h"], 240)
            self.assertEqual(osk_proxy.read_osk_height(), 240)


if __name__ == "__main__":
    unittest.main()
