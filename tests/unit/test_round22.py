"""22. kör: az Appváltó kártyái felszabadulnak, a nagy pufferek visszajutnak, a billentyűzetteszt nem ad hamis OK-t."""
import ast
import ctypes
import os
import re
import subprocess
import sys
import types
import unittest
from unittest import mock

import _helpers

import design
import osk_proxy
import render_gl

SMOKE = os.path.join(_helpers.REPO, "tests", "live_smoke.py")
if not os.path.isfile(SMOKE):
    SMOKE = os.path.join(_helpers.REPO, "live_smoke.py")


class TestSwitcherCardsAreFreed(unittest.TestCase):
    """A kártya egyetlen kezelője sem hivatkozhat erősen a kártyára vagy a benne lévő elemekre."""

    def test_handlers_hold_only_weak_references(self):
        with open(os.path.join(_helpers.SRC, "app_switcher.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AppSwitcher")
        builders = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in ("_build_card", "_build_pair_card")]
        self.assertEqual(len(builders), 2)
        for fn in builders:
            handlers = [n for n in ast.walk(fn) if n is not fn and isinstance(n, (ast.Lambda, ast.FunctionDef))]
            self.assertGreater(len(handlers), 4)
            for h in handlers:
                used = {n.id for n in ast.walk(h) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
                self.assertFalse(used & {"card", "stack", "preview", "ask", "btns", "head", "x_btn"},
                                 f"{fn.name}, {h.lineno}. sor")


    def test_open_and_close_do_not_scale_text(self):
        """A GTK videokártyás rajzolója minden új nagyításhoz külön betűkészlet-másolatot tart meg."""
        css = design.build_css(1.0, None)
        for name in ("ds-switcher-in", "ds-switcher-out"):
            m = re.search(r"@keyframes " + name + r" \{(.*?\})\s*\}", css, re.S)
            self.assertIsNotNone(m, name)
            self.assertIn("translateY", m.group(1))
            self.assertNotIn("scale", m.group(1))
        # az indítóképen csak az ikon (az első elem) nőhet fel, a felirat nem
        users = re.findall(r"([^{}]*)\{[^{}]*animation: ds-splash-center-in", css)
        self.assertEqual(len(users), 1)
        self.assertTrue(users[0].strip().endswith(".ds-splash-center > :first-child"), users[0])

        self.assertIn(".ds-exit-card.is-exiting label { opacity: 0; }", css)


class TestWindowReturnsAfterKeyboard(unittest.TestCase):
    def test_wide_shadow_of_gnome_apps_is_not_a_user_resize(self):
        """A Szövegszerkesztő mért mérete árnyékkal 1402x426: a billentyűzet után vissza kell nőnie."""
        self.assertTrue(osk_proxy.still_shrunk((1402, 426), (1280, 664)))
        self.assertFalse(osk_proxy.still_shrunk((762, 740), (1280, 664)), "az osztott ablakhoz nem nyúl")


class TestBigBlocks(unittest.TestCase):
    def test_threshold_is_set_inside_the_process_only(self):
        lib = mock.Mock()
        lib.mallopt.return_value = 1
        before = dict(os.environ)
        with mock.patch.object(ctypes, "CDLL", return_value=lib):
            self.assertTrue(render_gl.return_big_blocks())
        lib.mallopt.assert_called_once_with(-3, 256 * 1024)
        self.assertEqual(before, dict(os.environ), "környezeti változót a megnyitott appok is örökölnének")

    def test_missing_mallopt_does_not_stop_start(self):
        with mock.patch.object(ctypes, "CDLL", return_value=object()):
            self.assertFalse(render_gl.return_big_blocks())

    @unittest.skipUnless(sys.platform.startswith("linux"), "csak Linuxon")
    def test_freed_buffers_return_to_the_system(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import render_gl\n"
                "def rss(): return int(open('/proc/self/statm').read().split()[1])\n"
                "ok = render_gl.return_big_blocks(); a = rss()\n"
                "for _ in range(5):\n    b = [bytearray(2_700_000) for _ in range(12)]; del b\n"
                "print(ok, (rss() - a) * 4096 < 3_000_000)")
        r = subprocess.run([sys.executable, "-c", code, _helpers.SRC], capture_output=True, text=True,
                           timeout=30, check=False)
        self.assertEqual(r.stdout.split(), ["True", "True"], r.stderr)


class _Image:
    def __init__(self, fn):
        self.fn = fn

    def load(self):
        fn = self.fn

        class Px:
            def __getitem__(self, xy):
                return fn(*xy)
        return Px()


class TestKeyboardSmokeIsHonest(unittest.TestCase):
    def setUp(self):
        with open(SMOKE, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = ("osk_area_change", "osk_really_switched")
        body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.ns = {"osk_layout": types.SimpleNamespace(expected_height=lambda: 240)}
        exec(compile(ast.Module(body, []), SMOKE, "exec"), self.ns)  # noqa: S102  # a saját tesztünk két függvénye

    def test_keyboard_that_never_opens_fails(self):
        page = _Image(lambda _x, _y: (40, 60, 60))
        ch = self.ns["osk_area_change"](page, page, 1280, 720, 56)
        self.assertEqual(ch, 0)
        self.assertFalse(self.ns["osk_really_switched"](True, False, ch), "ez adott eddig hamis OK-t")
        self.assertFalse(self.ns["osk_really_switched"](True, True, ch), "az állapot kevés, látszania is kell")
        self.assertFalse(self.ns["osk_really_switched"](True, None, 1.0))

    def test_visible_keyboard_passes_and_top_change_does_not_count(self):
        page = _Image(lambda _x, _y: (40, 60, 60))
        kb = _Image(lambda _x, y: (230, 230, 230) if y >= 424 else (40, 60, 60))
        top = _Image(lambda _x, y: (230, 230, 230) if y < 424 else (40, 60, 60))
        area = self.ns["osk_area_change"]
        self.assertTrue(self.ns["osk_really_switched"](True, True, area(page, kb, 1280, 720, 56)))
        self.assertTrue(self.ns["osk_really_switched"](False, False, area(kb, page, 1280, 720, 56)))
        self.assertEqual(area(page, top, 1280, 720, 56), 0)


if __name__ == "__main__":
    unittest.main()
