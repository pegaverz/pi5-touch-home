"""25. kör: a billentyűzet háromféle bezárása, X az alsó sávban, a két kiosztás végleges választója."""
import ast
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import _helpers
import design
import nav
import osk_layout
import osk_proxy
import waybar_nav

APP = [{"id": 1, "app_id": "chromium", "title": "x", "active": True, "minimized": False}]
OPEN_STATES = ("HOLD_OPEN", "OPEN_SWAP", "OPEN")
CLOSED_STATES = ("IDLE", "WAIT_CFG", "SUPPRESSED", "CLOSE_AVOID", "CLOSE_WAIT_ANIM", "CLOSING_SLIDE", "CLOSE_GUARD")


class RuntimeCase(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td.name, "PTH_TEST_NO_SIGNAL": "1"})
        p.start()
        self.addCleanup(p.stop)


class BackTest(RuntimeCase):
    """A valódi nav.go_back / nav.close_active a valódi állapotfájllal."""

    def _back(self, app_id="chromium", sent=True, **kw):
        cmds = []
        with mock.patch.object(osk_proxy, "send_osk_ctl", return_value=sent) as ctl, \
                mock.patch.object(nav, "_run_cmd", side_effect=lambda c, timeout=0: cmds.append(c) or 0), \
                mock.patch.object(nav, "active_toplevel_ex", return_value=("ok" if app_id else "empty", app_id, "")), \
                mock.patch.object(nav, "active_fullscreen_window", return_value=None), \
                mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            self.assertEqual(nav.go_back(**kw), 0)
        return [c.args[0] for c in ctl.call_args_list], cmds

    def test_first_back_only_closes_the_keyboard(self):
        osk_proxy.write_osk_state(True, 240)
        for app in ("chromium", "waydroid.com.x", nav.LAUNCHER_APP_ID, "org.gnome.TextEditor", None):
            for src in ("waybar", "gesture-left", "keybind"):
                self.assertEqual(self._back(app, source=src), (["hide"], []), (app, src))

    def test_next_back_is_the_usual_one(self):
        osk_proxy.write_osk_state(False, closed_at=time.monotonic())
        sent, cmds = self._back("chromium")
        self.assertEqual((sent, cmds[0][-4:]), ([], ["-k", "Left", "-m", "alt"]))
        self.assertIn("waydroid-back", self._back("waydroid.com.x")[1][0], "az Android saját billentyűzete")
        self.assertIn("Escape", self._back(None)[1][0])

    def test_closing_keyboard_does_not_swallow_the_second_back(self):
        """A lecsúszó billentyűzet még látszik, de a Vissza már az appé."""
        osk_proxy.write_osk_state(True, 240, is_open=False, closed_at=time.monotonic())
        self.assertEqual(self._back()[0], [])

    def test_dead_or_unreachable_proxy(self):
        osk_proxy.write_osk_state(True, 240)
        self.assertIn("SetVisible", self._back(sent=False)[1][0], "tartalék út")
        with open(osk_proxy.osk_state_path(), "w", encoding="utf-8") as f:
            json.dump({"open": True, "pid": 2 ** 22 + 7}, f)
        self.assertFalse(waybar_nav.read_osk_state()["open"])
        with open(osk_proxy.osk_state_path(), "w", encoding="utf-8") as f:
            f.write("[]")
        self.assertFalse(waybar_nav.read_osk_state()["open"])

    def test_late_touch_on_the_app_x_is_ignored(self):
        def closed(source="waybar"):
            with mock.patch.object(nav.pth_toplevels, "front_window", return_value=(APP[0], "")), \
                    mock.patch.object(nav.pth_toplevels, "list_windows", return_value=APP), \
                    mock.patch.object(nav.pth_toplevels, "close_window", return_value=True) as cl, \
                    mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
                nav.close_active(source=source)
            return cl.called
        osk_proxy.write_osk_state(True, 240)
        self.assertFalse(closed())
        self.assertTrue(closed("titlebar"), "az ablak saját fejléce nem változik")
        osk_proxy.write_osk_state(False, closed_at=time.monotonic())
        self.assertFalse(closed())
        osk_proxy.write_osk_state(False, closed_at=time.monotonic() - 0.6)
        self.assertTrue(closed())


class BarTest(RuntimeCase):
    def _payloads(self, now=None):
        osk = waybar_nav.read_osk_state()
        return (waybar_nav.module_payload("kb", {}, [], osk)["class"],
                waybar_nav.module_payload("close", {}, APP, osk, now)["class"])

    def test_every_open_and_close_path(self):
        """Az ikon a valódi állapotot követi, akárki zárja vagy nyitja a billentyűzetet."""
        for first in OPEN_STATES:
            for last in CLOSED_STATES:
                bar = osk_proxy.BarState()
                for t, st in ((10.0, "SUPPRESSED"), (11.0, first), (12.0, last)):
                    bar.update(st in OPEN_STATES, t)
                    osk_proxy.write_osk_state(st != "IDLE", 240, is_open=bar.open, closed_at=bar.closed_at)
                    want = ("open", "hidden") if st in OPEN_STATES else ("inactive", None)
                    kb, x = self._payloads(now=t)
                    self.assertEqual(kb, want[0], (first, last, st))
                    if want[1]:
                        self.assertEqual(x, want[1])
                self.assertEqual(self._payloads(now=12.0)[1], "hidden", "épp becsukódott")
                self.assertEqual(self._payloads(now=12.49)[1], "hidden")
                self.assertEqual(self._payloads(now=12.51)[1], "visible")

    def test_never_opened_keyboard_does_not_hide_the_app_x(self):
        osk_proxy.write_osk_state(False)
        self.assertEqual(self._payloads(), ("inactive", "visible"))
        self.assertEqual(waybar_nav.module_payload("close", {}, [], None)["class"], "hidden")

    def test_wait_right_at_the_closing(self):
        def wait(closed_at, now=100.0):
            return waybar_nav.app_x_wait({"open": False, "closed_at": closed_at}, now)
        self.assertEqual(wait(100.0), waybar_nav.APP_X_RETURN_S)
        self.assertEqual(wait(100.0004), waybar_nav.APP_X_RETURN_S, "kerekítés miatt sem jön vissza azonnal")
        self.assertAlmostEqual(wait(99.8), 0.3)
        self.assertEqual((wait(99.5), wait(0.0), wait(5000.0)), (0.0, 0.0, 0.0))
        self.assertIsNone(waybar_nav.app_x_wait({"open": True}))
        t = time.monotonic()
        osk_proxy.write_osk_state(False, closed_at=t)
        self.assertEqual(waybar_nav.read_osk_state()["closed_at"], t, "a kiírás nem kerekít")

    def test_layout_switch_keeps_the_x(self):
        bar = osk_proxy.BarState()
        self.assertTrue(bar.update(True, 10.0))
        bar.on_reload(True, 11.0)
        self.assertFalse(bar.update(False, 11.0), "az újrainduló billentyűzet nyitottnak számít")
        self.assertEqual(bar.button(False, 11.5), "hide", "közben is be lehet zárni")
        self.assertFalse(bar.update(True, 12.0))
        self.assertEqual(bar.reload_until, 0.0)
        bar.on_reload(True, 20.0)
        self.assertTrue(bar.update(False, 20.0 + osk_proxy.RELOAD_HOLD_S), "ha mégsem jön vissza, csukott")
        self.assertEqual(bar.reload_until, 0.0, "nem ébreszti tovább a proxyt")
        bar.on_reload(False, 30.0)
        self.assertFalse(bar.is_open(False, 30.1), "csukottról váltva csak a valódi megjelenés számít")

    def test_double_tap_on_the_x_does_not_reopen(self):
        bar = osk_proxy.BarState()
        bar.update(True, 10.0)
        self.assertEqual(bar.button(True, 11.0), "hide")
        bar.on_hide(11.0)
        bar.update(False, 11.05)
        self.assertEqual(bar.button(False, 11.3), "ignore")
        self.assertEqual(bar.button(False, 11.6), "show")

    @unittest.skipIf(os.name == "nt", "a Wayland-kapcsolat csak Linuxon")
    def test_edge_guard_on_the_wire(self):
        """A két szélső csík a kapcsolaton: felül a billentyűzetig ér, és bontás után újra felkerül."""
        import socket
        import struct
        self.assertEqual(osk_proxy.edge_guard_size(1280, 720, 56, 240), (20, 380, 44))
        self.assertIsNone(osk_proxy.edge_guard_size(1280, 720, 56, 0))
        a, b = socket.socketpair()
        self.addCleanup(b.close)
        an = osk_proxy.AnimClient("x")
        an.set_edge_guard((20, 380, 44))
        self.assertIsNone(an.guard_size, "kapcsolat nélkül később újra próbálja")
        an.sock, an.compositor_id, an.shm_id, an.layer_shell_id, an.next_id = a, 3, 4, 5, 10
        an.set_edge_guard((20, 380, 44))
        pool, buf, sides = an.guard_ids
        self.assertEqual((pool, buf, sides), (10, 11, ((12, 13), (14, 15))), "a kompozitor növekvő sorrendet vár")

        def sent():
            data, fds = osk_proxy._recv_wl(b)
            for fd in fds:
                os.close(fd)
            msgs = osk_proxy.iter_wl_messages(data)[0]
            anchors.extend(struct.unpack_from("<I", p, 8)[0] for o, op, p in msgs
                           if o in (13, 15) and op == osk_proxy.LAYER_SURFACE_SET_ANCHOR)
            return [(o, op) for o, op, _p in msgs]
        anchors = []
        first = sent()
        self.assertEqual(first[0], (4, osk_proxy.WL_SHM_CREATE_POOL))
        if len(first) == 1:
            first += sent()
        self.assertEqual(anchors, [osk_proxy.ANCHOR_TOP_LEFT, osk_proxy.ANCHOR_TOP_RIGHT])
        for surf, ls in sides:
            self.assertIn((surf, osk_proxy.WL_SURFACE_COMMIT), first)
            b.sendall(osk_proxy.wl_msg(ls, osk_proxy.LAYER_SURFACE_EV_CONFIGURE, struct.pack("<III", 7, 20, 380)))
            self.assertTrue(an.pump(1.0))
            self.assertIn((surf, osk_proxy.WL_SURFACE_ATTACH), sent())
        an.set_edge_guard(None)
        self.assertEqual({o for o, _op in sent()}, {pool, buf, 12, 13, 14, 15})
        self.assertIsNone(an.guard_ids)
        an.set_edge_guard((20, 380, 44))
        an._disconnect()
        self.assertIsNone(an.guard_size)

    def test_neighbours_do_not_move(self):
        """Az app X-e a sáv belső szélén van: eltűnésekor a külső gombok a helyükön maradnak."""
        for align in ("left", "center", "right"):
            c = design.build_waybar_config(2 / 3, align, bar_close=True)
            side = c["modules-left"] if align == "right" else c["modules-right"]
            inner = side[-1] if align == "right" else side[0]
            self.assertEqual(inner, "custom/close", align)
        for theme in ("light", "dark"):
            css = design.build_waybar_css(2 / 3, theme)
            self.assertIn("#custom-kb.open", css)
            self.assertIn("nav_kb_close.svg", css)

    @unittest.skipIf(os.name == "nt", "SIGUSR1 csak Linuxon")
    def test_live_watchers_follow_the_signal_and_the_x_returns_late(self):
        """A valódi waybar_nav.py watch folyamatok: jelzésre váltanak, az X magától, késve jön vissza."""
        env = dict(os.environ, PTH_TEST_TOPLEVELS="chromium|x|active")
        env.pop("WAYLAND_DISPLAY", None)
        procs = {}
        for kind in ("kb", "close"):
            procs[kind] = subprocess.Popen(
                [sys.executable, os.path.join(_helpers.SRC, "waybar_nav.py"), "watch", kind],
                stdout=subprocess.PIPE, env=env)
            self.addCleanup(procs[kind].stdout.close)
            self.addCleanup(procs[kind].wait)
            self.addCleanup(procs[kind].kill)

        def nxt(kind, timeout=8.0):
            if not select.select([procs[kind].stdout], [], [], timeout)[0]:
                return None
            return json.loads(procs[kind].stdout.readline())["class"]

        def tell(**kw):
            osk_proxy.write_osk_state(**kw)
            for p in procs.values():
                p.send_signal(signal.SIGUSR1)

        self.assertEqual((nxt("kb"), nxt("close")), ("inactive", "visible"))
        tell(shown=True, kb_h=240)
        self.assertEqual((nxt("kb"), nxt("close")), ("open", "hidden"))
        t0 = time.monotonic()
        tell(shown=True, kb_h=240, is_open=False, closed_at=t0)
        self.assertEqual(nxt("kb"), "inactive")
        self.assertEqual(nxt("close"), "visible")
        self.assertGreaterEqual(time.monotonic() - t0, waybar_nav.APP_X_RETURN_S - 0.01)
        self.assertLess(time.monotonic() - t0, waybar_nav.APP_X_RETURN_S + 1.0)


class VariantChoiceTest(unittest.TestCase):
    """A Beállítások választója és a sáv hosszú nyomása ugyanazt a fájlt írja és olvassa."""

    def _page(self):
        with open(os.path.join(_helpers.SRC, "settings_frame.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        fns = [n for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body
               if isinstance(n, ast.FunctionDef) and n.name in ("_kb_set", "_kb_file_changed")]
        self.assertEqual(len(fns), 2)
        ns = {"pth_osk_layout": osk_layout}
        exec(compile(ast.Module(body=fns, type_ignores=[]), "settings_frame", "exec"), ns)  # noqa: S102
        page = types.SimpleNamespace(kb_choice=mock.Mock(), app_page=mock.Mock())
        return page, ns

    def test_both_places_agree(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osk_layout, "CFG_DIR", d), \
                mock.patch.object(osk_proxy, "send_osk_ctl", return_value=True) as ctl:
            page, ns = self._page()
            ns["_kb_set"](page, "center")
            self.assertEqual(osk_layout.variant(), "center")
            ctl.assert_called_once_with("reload")       # csukott billentyűzet nem ugrik elő
            page.app_page.set_status.assert_called_with("Billentyűzet: Középső")
            osk_layout.switch_variant()                 # a sáv gombjának hosszú nyomása
            ns["_kb_file_changed"](page)
            page.kb_choice.set_selected.assert_called_with("wide")
            page.app_page.set_status.assert_called_with("Billentyűzet: Széles")
            with mock.patch.object(osk_layout, "generate", side_effect=OSError("tele")):
                ns["_kb_set"](page, "center")
            self.assertEqual(osk_layout.variant(), "wide")
            page.kb_choice.set_selected.assert_called_with("wide")


if __name__ == "__main__":
    unittest.main()
