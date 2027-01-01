"""Visszatartott billentyűzet: csak a mezőnek szóló koppintás nyissa (osk_proxy.py)."""
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src")]

import _helpers  # noqa: E402

import osk_proxy  # noqa: E402

UP = 11.0


class Held:
    """Egy ablak, amely megnyitáskor mezőre fókuszált: a billentyűzet kész, de vissza van tartva."""

    def __init__(self):
        self.gate = g = osk_proxy.OskTapGate(gate_enabled=True)
        self.s = s = osk_proxy.SqueekboardProxySession.__new__(osk_proxy.SqueekboardProxySession)
        s._im_pending, s.has_field, s._focus_lost_at, s._pre_at, s._pre_restored = None, True, 0.0, 0.0, False
        s.state, s.tap_gate = "SUPPRESSED", g
        s._log_gate = mock.Mock()
        s._begin_open_anim = lambda: setattr(s, "state", "HOLD_OPEN")
        g.on_window_changed("app:1", now=5.0)
        assert g.decide_open(now=6.0) == (False, "auto_focus_blocked")

    @property
    def shown(self):
        return self.s.state != "SUPPRESSED"

    def im(self, at, *ops):
        for op in (*ops, osk_proxy.IM_EV_DONE):
            self.s._on_input_method_event(op, now=at)

    def lost(self, at):
        self.im(at, osk_proxy.IM_EV_DEACTIVATE)

    def focused(self, at):
        self.im(at, osk_proxy.IM_EV_ACTIVATE, osk_proxy.IM_EV_SURROUNDING_TEXT, osk_proxy.IM_EV_CONTENT_TYPE)

    def updated(self, at):
        self.im(at, osk_proxy.IM_EV_SURROUNDING_TEXT, osk_proxy.IM_EV_CONTENT_TYPE)

    def down(self, **kw):
        self.gate.on_touch_down(**kw)

    def up(self, at=UP):
        res = self.gate.on_tap(now=at, has_field=self.s.has_field)
        if res == "reveal_suppressed":
            self.s.reveal_suppressed()
        return res

    def wait(self, at):
        """A főciklus a várakozás lejártakor."""
        if self.gate.resolve_pending_reveal(has_field=self.s.has_field, now=at) == "reveal_suppressed":
            self.s.reveal_suppressed()


class TapAnswerTest(unittest.TestCase):
    def test_field_answer_before_lifting_the_finger(self):
        for answer in (Held.updated, Held.focused):
            h = Held()
            h.down()
            answer(h, UP - 0.03)
            self.assertFalse(h.shown, "az ujj még lent: lehet húzás is")
            self.assertEqual(h.up(), "reveal_suppressed")
            self.assertTrue(h.shown)

    def test_field_answer_after_lifting_the_finger_opens_at_once(self):
        for answer in (Held.updated, Held.focused):
            h = Held()
            h.down()
            self.assertEqual(h.up(), "pending_suppressed")
            answer(h, UP + 0.02)
            self.assertTrue(h.shown)
            self.assertIsNone(h.gate.pending_reveal_timeout(now=UP + 0.02))

    def test_slow_focus_loss_never_shows(self):
        for late in (0.02, 0.06, 0.1, 0.2):
            with self.subTest(late=late):
                h = Held()
                h.down()
                h.up()
                h.wait(UP + late - 0.001)
                self.assertFalse(h.shown)
                h.lost(UP + late)
                self.assertIsNone(h.gate.pending_reveal_timeout(now=UP + late), "nincs mire várni")
                h.wait(UP + 1.0)
                self.assertFalse(h.shown)

    def test_slow_loss_then_late_field_still_opens(self):
        for late in (0.15, 0.5):
            h = Held()
            h.down()
            h.up()
            h.lost(UP + 0.1)
            h.focused(UP + late)
            self.assertTrue(h.shown)

    def test_answer_taken_back_while_down(self):
        h = Held()
        h.down()
        h.updated(UP - 0.04)
        h.lost(UP - 0.02)
        self.assertEqual(h.up(), "ignored_focus_lost")
        self.assertFalse(h.shown)

    def test_tap_without_any_answer_opens_after_the_wait(self):
        h = Held()
        h.down()
        h.up()
        h.wait(UP + osk_proxy.SUPPRESSED_TAP_SETTLE_S - 0.01)
        self.assertFalse(h.shown)
        h.wait(UP + osk_proxy.SUPPRESSED_TAP_SETTLE_S + 0.001)
        self.assertTrue(h.shown, "a már fókuszban lévő címsor nem jelez")

    def test_focus_returning_to_another_window_is_not_an_answer(self):
        for window_first in (True, False):
            h = Held()
            h.down()
            steps = [lambda g=h.gate: g.on_window_changed("app:2", now=UP - 0.05), lambda x=h: (x.focused(UP - 0.05), x.updated(UP - 0.05))]
            for step in steps if window_first else reversed(steps):
                step()
            h.gate.suppressed_pending = True
            self.assertEqual(h.up(), "pending_suppressed")
            h.lost(UP + 0.03)           # az ablak üres helyére ment
            h.wait(UP + 1.0)
            self.assertFalse(h.shown)

    def _switched(self):
        h = Held()
        h.down()
        h.gate.on_window_changed("app:2", now=UP - 0.05)
        return h

    def test_keyboard_ready_after_a_window_switching_tap_waits(self):
        # A squeekboard csak a felengedés után kész; a visszatért fókuszt a koppintás 4–10 ms múlva veszi el
        for loss, late, shown in ((0.008, None, False), (0.2, None, False), (0.008, 0.01, True), (None, None, True)):
            with self.subTest(loss=loss, late=late):
                h = self._switched()
                h.focused(UP - 0.04)
                self.assertEqual(h.up(), "armed")
                self.assertEqual(h.gate.decide_open(now=UP + 0.003), (False, "focus_return"))
                if loss:
                    h.lost(UP + loss)
                if late:
                    h.focused(UP + late)
                h.wait(UP + 0.3)
                self.assertEqual(h.shown, shown)

    def test_focus_lost_before_the_keyboard_is_ready(self):
        h = self._switched()
        h.focused(UP - 0.04)
        h.up()
        h.lost(UP + 0.005)
        self.assertEqual(h.gate.decide_open(now=UP + 0.006, has_field=False), (False, "no_field"))
        h.focused(UP + 0.01)
        self.assertTrue(h.shown, "a másik ablak mezője elsőre nyit")

    def test_focus_returning_after_lifting_waits_too(self):
        h = self._switched()
        h.gate.suppressed_pending = True
        h.s.has_field = False
        h.up()
        h.focused(UP + 0.02)
        self.assertFalse(h.shown)
        h.lost(UP + 0.03)
        h.wait(UP + 1.0)
        self.assertFalse(h.shown)

    def test_manual_close_and_drag_ignore_the_answer(self):
        h = Held()
        h.gate.on_manual_close(now=UP - 1)
        h.down()
        h.up()
        h.updated(UP + 0.02)
        self.assertFalse(h.shown)
        h = Held()
        h.down()
        h.updated(UP - 0.02)
        h.gate.on_touch_cancel()
        h.updated(UP + 0.02)
        h.wait(UP + 1.0)
        self.assertFalse(h.shown)


class TitlebarTest(unittest.TestCase):
    def test_titlebar_never_opens_while_the_field_keeps_focus(self):
        for mark_after in (False, True):        # a labwc jele terhelt gépen a felengedés után is jöhet
            h = Held()
            h.down()
            if not mark_after:
                h.gate.on_titlebar_touch()
            self.assertEqual(h.up(), "pending_suppressed" if mark_after else "ignored_titlebar")
            if mark_after:
                h.gate.on_titlebar_touch()
            h.wait(UP + 1.0)
            self.assertFalse(h.shown)
            self.assertFalse(h.gate.decide_open(now=UP + 0.3)[0], "a visszatérő fókusz sem nyitja")

    def test_titlebar_of_another_window(self):
        h = Held()
        h.down()
        h.gate.on_titlebar_touch()
        h.gate.on_window_changed("app:2", now=UP - 0.04)
        h.focused(UP - 0.03)
        self.assertEqual(h.up(), "ignored_titlebar")
        self.assertFalse(h.gate.decide_open(now=UP + 0.1)[0])

    def test_next_tap_on_the_field_opens(self):
        h = Held()
        h.down()
        h.gate.on_titlebar_touch()
        h.up()
        h.down()
        h.up(UP + 1)
        h.wait(UP + 2)
        self.assertTrue(h.shown)

    def test_window_menu_takes_the_next_tap_too(self):
        h = Held()
        h.down()
        h.gate.on_titlebar_touch()
        h.up()
        h.gate.on_window_menu()
        h.down()
        self.assertEqual(h.up(UP + 1), "ignored_titlebar")
        h.wait(UP + 2)
        self.assertFalse(h.shown)
        h.down()
        self.assertEqual(h.up(UP + 3), "pending_suppressed")

    def test_labwc_tells_about_both(self):
        with open(os.path.join(_helpers.REPO, "config.sh"), encoding="utf-8") as f:
            text = f.read()
        bar = re.search(r'<context name="TitleBar">(.*?)</context>', text, re.S).group(1)
        self.assertRegex(bar, r'(?s)button="Left" action="Press".*name="Focus".*name="Raise".*echo t 1.*/osk-titlebar')
        icon = re.search(r'<context name="Icon">(.*?)</context>', text, re.S).group(1)
        self.assertRegex(icon, r'(?s)ShowMenu.*echo m 1.*/osk-titlebar')

    @unittest.skipUnless(hasattr(os, "mkfifo"), "csak Linuxon")
    def test_mark_arrives_and_a_stale_one_does_not(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=d):
            os.mkdir(os.path.join(d, "pi5-touch-home"))
            with open(osk_proxy.titlebar_path(), "w", encoding="ascii") as f:       # a közvetítő nélkül érkezett jel
                f.write("t\n")
            fd = osk_proxy._open_titlebar_fifo()
            try:
                with self.assertRaises(BlockingIOError):
                    os.read(fd, 8)
                with open(osk_proxy.titlebar_path(), "r+b", buffering=0) as f:
                    f.write(b"m\n")
                self.assertEqual(os.read(fd, 8), b"m\n")
            finally:
                os.close(fd)


if __name__ == "__main__":
    unittest.main()
