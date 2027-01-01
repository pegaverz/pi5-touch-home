"""46. kör: a saját újratöltéseink nem nyitják és nem csukják a billentyűzetet; a labwc csak akkor tölt újra, ha látszik."""
import os
import re
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

import _helpers  # noqa: E402  # elsőként: saját HOME
import design  # noqa: E402
import display  # noqa: E402
import fs_transition  # noqa: E402
import osk_layout  # noqa: E402
import osk_proxy  # noqa: E402
from test_round5_threading import _load_class_methods  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


class GateTest(unittest.TestCase):
    def gate(self):
        g = osk_proxy.OskTapGate()
        g.on_window_changed("chromium:1", now=1.0)
        return g

    def test_a_starting_keyboard_never_opens_without_a_field(self):
        g = self.gate()
        g.on_tap(now=5.0)
        self.assertEqual(g.decide_open(now=5.3, has_field=False), (False, "no_field"))
        self.assertEqual(g.decide_open(now=5.3, is_android=True, has_field=False), (False, "no_field"))
        self.assertEqual(osk_proxy.OskTapGate(gate_enabled=False).decide_open(now=5.3, has_field=False), (False, "no_field"))

    def test_asking_for_it_works_without_a_field(self):
        g = self.gate()
        g.on_manual_toggle(is_shown=False, is_suppressed=False, now=5.0)
        self.assertEqual(g.decide_open(now=5.3, has_field=False), (True, "manual_btn"))
        g = self.gate()
        g.on_launcher_allow(True)
        self.assertEqual(g.decide_open(now=5.3, is_launcher=True, has_field=False), (True, "launcher_tap"))

    def test_a_tap_before_the_reload_does_not_count(self):
        g = self.gate()
        g.on_manual_close(now=4.0)
        g.on_tap(now=5.0)
        g.on_reload()
        self.assertEqual(g.decide_open(now=5.3), (False, "manual_closed"), "kézzel becsukva az is marad")
        g = self.gate()
        g.on_tap(now=5.0)
        g.on_reload()
        self.assertEqual(g.decide_open(now=5.3), (False, "auto_focus_blocked"))
        self.assertEqual(g.on_tap(now=6.0), "pending_suppressed", "a következő koppintás a mezőre ellenőrzés után nyit")
        self.assertEqual(g.resolve_pending_reveal(has_field=True, now=6.1), "reveal_suppressed")


class SessionTest(unittest.TestCase):
    def session(self):
        s = osk_proxy.SqueekboardProxySession.__new__(osk_proxy.SqueekboardProxySession)
        s._im_pending, s.has_field, s._focus_lost_at, s._pre_at, s._pre_restored, s.state = None, False, 0.0, 0.0, False, "SUPPRESSED"
        s._begin_open_anim = mock.Mock()
        s._log_gate = mock.Mock()
        return s

    def test_field_follows_the_compositor(self):
        s = self.session()
        s._on_input_method_event(osk_proxy.IM_EV_ACTIVATE)
        self.assertFalse(s.has_field, "csak a „done” érvényesíti")
        s._on_input_method_event(osk_proxy.IM_EV_DONE)
        self.assertTrue(s.has_field)
        s._on_input_method_event(osk_proxy.IM_EV_DEACTIVATE)
        s._on_input_method_event(osk_proxy.IM_EV_DONE)
        self.assertFalse(s.has_field)

    def test_a_tap_reveals_only_over_a_field(self):
        s = self.session()
        self.assertFalse(s.reveal_suppressed("user_tap"))
        self.assertTrue(s.reveal_suppressed("manual_btn"))
        s.has_field = True
        self.assertTrue(s.reveal_suppressed("user_tap"))


class ReopenTest(unittest.TestCase):
    def test_the_open_keyboard_comes_back_once_and_only_soon(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            os.makedirs(osk_proxy._rt_dir())
            self.assertFalse(osk_proxy._take_reopen())
            osk_proxy._leave_reopen()
            self.assertTrue(osk_proxy._take_reopen())
            self.assertFalse(osk_proxy._take_reopen())
            osk_proxy._leave_reopen()
            old = os.stat(osk_proxy._reopen_path()).st_mtime - osk_proxy.REOPEN_S - 5
            os.utime(osk_proxy._reopen_path(), (old, old))
            self.assertFalse(osk_proxy._take_reopen())


class ReloadTest(unittest.TestCase):
    def test_new_colour_waits_new_layout_does_not(self):
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(osk_proxy, "send_osk_ctl") as ctl, \
                mock.patch.object(osk_layout, "write_style", return_value=True), \
                mock.patch.object(osk_layout, "generate", return_value=True):
            display.sync_osk()
            display.sync_osk(size=(1280, 720, 1.0))
        self.assertEqual([c.args for c in ctl.call_args_list], [("restyle",), ("reload",)])

    def test_labwc_reloads_only_when_it_shows(self):
        def win(**kw):
            return {"app_id": "chromium", "minimized": False, "fullscreen": False, "maximized": True, **kw}
        self.assertEqual(display.theme_reload_due(None), "idle")
        self.assertEqual(display.theme_reload_due([win(minimized=True)]), "idle")
        self.assertEqual(display.theme_reload_due([win()]), "now")
        self.assertEqual(display.theme_reload_due([win(fullscreen=True)]), "wait")
        self.assertEqual(display.theme_reload_due([win(app_id="waydroid.com.pelda")]), "wait")
        self.assertEqual(display.theme_reload_due([win(fullscreen=True), win(maximized=False)]), "now")

    def test_the_caller_times_the_labwc_reload(self):
        told = []
        with mock.patch.object(display, "sync_waybar_style", return_value=""), mock.patch.object(display, "sync_osk"), \
                mock.patch.object(display, "current", return_value=None), mock.patch.object(display, "reconfigure_labwc") as now, \
                mock.patch.object(display, "sync_labwc_style", return_value=True):
            display.sync_waybar_theme("dark", on_labwc=lambda: told.append(1))
            self.assertEqual((told, now.called), ([1], False))


class ColourTest(unittest.TestCase):
    def test_the_fallback_window_theme_matches_the_design(self):
        with open(os.path.join(ROOT, "config.sh"), encoding="utf-8") as f:
            block = f.read().split('put_file "$APP/labwc/themerc-override"', 1)[1].split("\nEOF\n", 1)[0]
        want = dict(re.findall(r"^(\S+color): (#\w+)$", design.build_labwc_themerc(1.0, "dark"), re.M))
        got = re.findall(r"^(\S+color): (#\w+)$", block, re.M)
        self.assertGreater(len(got), 8)
        self.assertEqual(got, [(k, want[k]) for k, _v in got])

    def test_the_bar_fallback_is_the_dark_bar(self):
        self.assertEqual(fs_transition.BAR_FALLBACK, design.palette("dark")["bar"])
        with mock.patch.object(fs_transition, "Gdk", None):
            want = tuple(v / 255 for v in struct.pack(">I", int(fs_transition.BAR_FALLBACK[1:], 16))[1:])
            for wrong in (None, "", "#12", "zzzzzz"):
                self.assertEqual(fs_transition._hex_to_rgba(wrong)[:3], want)



class FakeGLib:
    def __init__(self):
        self.live, self.idle, self.n = {}, [], 0

    def timeout_add_seconds(self, every, fn):
        self.n += 1
        self.live[self.n] = (every * 1000, fn)
        return self.n

    def timeout_add(self, ms, fn):
        self.n += 1
        self.live[self.n] = (ms, fn)
        return self.n

    def source_remove(self, src):
        del self.live[src]

    def idle_add(self, fn, *args):
        self.idle.append((fn, args))


POLLS = ((10, "_poll_status", "_last_status_poll", 8.0), (5, "_poll_power", "_last_power_poll", 4.5),
         (5, "_poll_vnc", "_last_vnc_poll", 4.5))


class PaceTest(unittest.TestCase):
    """App mögött a Kezdőlap órája és lekérdezései állnak."""

    def app(self, covered=False, fan="auto"):
        self.glib = FakeGLib()
        self.names = ["_pace", "_tick_needed", "_framed", "_home_hidden", "_beat", "_poll_late", "_poll_now", "_on_network_changed"]
        meth = _load_class_methods("launcher.py", "Launcher", self.names, extra_globals={
            "GLib": self.glib, "POLL_AFTER_MS": 600, "time": mock.Mock(monotonic=lambda: 100.0),
            "fan_is_manual": lambda cfg: isinstance(cfg.get("fan"), int)})
        board = types.SimpleNamespace(on=covered, alive=False)
        board.covered = lambda: board.on
        a = types.SimpleNamespace(home_board=board, photo_frame=None, timer_end=None, alarm_on=False, cfg={"fan": fan},
                                  _polls=None, _tick_src=0, _tick=mock.Mock(), _poll_status=mock.Mock(), _poll_power=mock.Mock(),
                                  _poll_vnc=mock.Mock(), _last_status_poll=0.0, _last_power_poll=99.0, _last_vnc_poll=0.0,
                                  _fan_busy=False, _fan_queued=None, POLLS=POLLS)
        for n in self.names:
            setattr(a, n, types.MethodType(meth[n], a))
        return a

    def test_nothing_starts_before_the_home_is_built(self):
        a = self.app()
        a._pace()
        self.assertEqual(self.glib.live, {})

    def test_covered_home_wakes_nothing(self):
        a = self.app()
        a._pace(start=True)
        self.assertEqual(sorted(ms for ms, _fn in self.glib.live.values()), [1000, 5000, 5000, 10000])
        a.home_board.on = True
        a._pace()
        self.assertEqual(set(self.glib.live), {a._tick_src}, "a lekérdezések azonnal állnak, az óra a következő ütemén")
        self.assertFalse(a._beat())
        self.assertEqual(a._tick_src, 0)

    def test_uncovered_home_catches_up(self):
        a = self.app(covered=True)
        a._pace(start=True)
        self.assertEqual(self.glib.live, {})
        a.home_board.on = False
        a._pace()
        a._tick.assert_called_once()
        late = [fn for ms, fn in self.glib.live.values() if ms == 600]
        self.assertEqual(len(late), 1)
        self.assertFalse(late[0]())
        self.assertEqual([args for _fn, args in self.glib.idle], [("_poll_status",), ("_poll_vnc",)], "ami friss, azt nem kérdezi újra")
        fn, args = self.glib.idle[0]
        self.assertFalse(fn(*args))
        a._poll_status.assert_called_once_with(force=True)
        a._pace()
        self.assertEqual(len(self.glib.live), 5, "kétszer szólva sincs két óra")

    def test_what_must_run_behind_an_app_runs(self):
        a = self.app(covered=True, fan=2)
        a._pace(start=True)
        self.assertEqual([ms for ms, _fn in self.glib.live.values()], [5000], "kézi ventilátorfokozatnál a hőfokőr")
        for field, value in (("timer_end", 200.0), ("alarm_on", True)):
            a = self.app(covered=True)
            setattr(a, field, value)
            a._pace(start=True)
            self.assertEqual([ms for ms, _fn in self.glib.live.values()], [1000], field)
            self.assertTrue(a._beat())

    def test_under_the_photo_frame_only_the_clock_runs(self):
        a = self.app()
        a._pace(start=True)
        a.photo_frame = types.SimpleNamespace(is_open=lambda: True)
        self.assertTrue(a._beat())
        self.assertEqual([ms for ms, _fn in self.glib.live.values()], [1000])
        a.photo_frame = None
        self.assertTrue(a._beat())
        self.assertEqual(sorted(ms for ms, _fn in self.glib.live.values()), [600, 1000, 5000, 5000, 10000])

    def test_a_new_network_is_read_even_when_covered(self):
        a = self.app(covered=True)
        a._on_network_changed()
        a._poll_status.assert_not_called()
        a._pace(start=True)
        a._on_network_changed()
        a._poll_status.assert_called_once_with(force=True)


class LeakTest(unittest.TestCase):
    def test_moving_zoom_has_few_steps(self):
        zoom = _helpers.load_defs("ds.py", ["zoom"])["zoom"]
        sizes = {zoom(1.0 + 0.25 * i / 5000) for i in range(5001)}
        self.assertLessEqual(len(sizes), 51)
        self.assertEqual((min(sizes), max(sizes)), (1.0, 1.25))
        for name in ("home_panel.py",):          # minden mozgó nagyítás ezen megy át
            with open(os.path.join(ROOT, "src", name), encoding="utf-8") as f:
                src = f.read()
            self.assertEqual(len(re.findall(r"snap\.scale\(k, k\)", src)), len(re.findall(r"\bk = pth_ds\.zoom\(|, pth_ds\.zoom\(", src)))

    def test_a_closed_card_lets_everything_go(self):
        freed = []
        card = _helpers.load_defs("home_detail.py", ["Card"], {"pth_ds": types.SimpleNamespace(free_gestures=freed.append)})["Card"]
        c = card(types.SimpleNamespace(pal={}), "a", (0, 0, 1, 1), (0, 0, 9, 9))
        c.card = shown = mock.Mock()
        c.button = lambda: c
        c.drop("csúszka")
        shown.unparent.assert_called_once_with()
        self.assertEqual((freed, vars(c)), (["csúszka"], {}))

    def test_gestures_are_removed(self):
        free = _helpers.load_defs("ds.py", ["free_gestures"])["free_gestures"]
        w = mock.Mock(observe_controllers=lambda: ["a", "b"])
        free(w)
        self.assertEqual([c.args for c in w.remove_controller.call_args_list], [("a",), ("b",)])


if __name__ == "__main__":
    unittest.main()
