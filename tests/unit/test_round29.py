"""29: a sáv gombjai és a Gyorsbeállítások; a Kezdőlap gomb és az újranyitás élő képpel."""
import os
import time
import unittest
from unittest import mock

import _helpers  # noqa: F401
import bar_touch
import design
import live_home as lh
import navigation
import osk_proxy
import quick_settings


class BarTapTest(unittest.TestCase):
    MAIN = ("custom/back", "custom/home", "custom/switcher")
    CENTERS = {"left": (47, 125, 203, 1155, 1233), "center": (562, 640, 718, 1155, 1233),
               "right": (1077, 1155, 1233, 125, 47)}

    def test_every_button_is_found(self):
        for align, xs in self.CENTERS.items():
            for x, name in zip(xs, (*self.MAIN, "custom/kb", "custom/quick"), strict=True):
                for dx in (-37, 0, 37):
                    self.assertEqual(design.bar_button_at(x + dx, 1280, 2 / 3, align), name, (align, x + dx))

    def test_the_rest_is_empty(self):
        for align, xs in {"left": (260, 640, 1077), "center": (100, 480, 800, 1077), "right": (203, 640, 1000)}.items():
            for x in xs:
                self.assertIsNone(design.bar_button_at(x, 1280, 2 / 3, align), (align, x))

    def test_gaps_are_exactly_the_empty_places(self):
        for align, count in (("left", 1), ("center", 2), ("right", 1)):
            gaps = design.bar_gaps(1280, 2 / 3, align)
            self.assertEqual(len(gaps), count)
            for x in range(1280):
                self.assertEqual(any(a <= x < b for a, b in gaps), design.bar_button_at(x, 1280, 2 / 3, align) is None, (align, x))


class PanelClosesKeyboardTest(unittest.TestCase):
    """A Gyorsbeállítások nyitása bezárja a saját billentyűzetet, és az nem jön vissza magától."""

    def _gate(self, win="chromium:1"):
        g = osk_proxy.OskTapGate(gate_enabled=True)
        g.on_window_changed(win, now=0.0)
        g.on_touch_down()
        g.on_tap(now=10.0)
        self.assertTrue(g.decide_open(now=10.2)[0])
        g.on_touch_down()                       # a Gyorsbeállítások gombja a sávon
        g.on_touch_cancel()
        return g

    def test_returning_focus_does_not_open_but_a_field_tap_does(self):
        for win, android in (("chromium:1", False), ("Waydroid:1", True)):
            g = self._gate(win)
            g.on_manual_close(now=12.0)
            g.on_panel_open()
            g.on_osk_closed(by_focus_loss=False, overlay_open=True)
            self.assertFalse(g.decide_open(now=14.0, is_android=android)[0])
            g.on_touch_down()
            self.assertEqual(g.on_tap(now=16.0), "pending_suppressed")
            self.assertEqual(g.resolve_pending_reveal(has_field=True, now=16.3), "reveal_suppressed")

    def test_field_tap_opens_without_a_returning_focus_too(self):
        g = self._gate()
        g.on_manual_close(now=12.0)
        g.on_panel_open()
        g.on_osk_closed(by_focus_loss=False, overlay_open=True)
        g.on_touch_down()
        g.on_tap(now=16.0)
        self.assertEqual(g.decide_open(now=16.2), (True, "user_tap"))

    def test_focus_taken_by_the_panel_before_the_signal(self):
        g = self._gate()
        g.on_osk_closed(by_focus_loss=True, overlay_open=True)
        g.on_panel_open()
        self.assertFalse(g.decide_open(now=14.0)[0])

    def test_bar_button_and_launcher_field_still_open(self):
        g = self._gate()
        g.on_panel_open()
        g.on_manual_toggle(is_shown=False, is_suppressed=False)
        self.assertEqual(g.decide_open(now=14.0), (True, "manual_btn"))
        g = self._gate("io.pi5touchhome.Launcher")
        g.on_panel_open()
        self.assertFalse(g.decide_open(now=14.0, is_launcher=True)[0])
        g.on_launcher_allow(True)
        self.assertEqual(g.decide_open(now=15.0, is_launcher=True), (True, "launcher_tap"))


class BarClickTest(unittest.TestCase):
    """Egeres kattintás a sáv üres részén: a panel zárul; az érintést más intézi."""

    def _click(self, mouse=True, visible=True):
        panel = quick_settings.QuickSettingsPanel.__new__(quick_settings.QuickSettingsPanel)
        panel.visible, panel.close = visible, mock.Mock()
        with mock.patch.object(quick_settings.pth_edge, "is_mouse_device", return_value=mouse):
            panel._on_bar_click(mock.Mock(), 1, 5, 5)
        return panel.close.call_count

    def test_only_the_mouse_and_only_once(self):
        self.assertEqual(self._click(), 1)
        self.assertEqual(self._click(mouse=False), 0)
        self.assertEqual(self._click(visible=False), 0)


class PanelFirstTest(unittest.TestCase):
    def _ctl(self, open_):
        ctl = navigation.NavigationController.__new__(navigation.NavigationController)
        ctl.app, ctl.state = mock.Mock(), mock.Mock()
        ctl.app.live_home.busy.return_value = False
        ctl.app.quick_settings.is_visible.return_value = open_
        ctl.is_first_run = lambda: True
        return ctl

    def test_home_closes_the_panel_first(self):
        ctl = self._ctl(True)
        ctl.go_home(reason="dbus")
        ctl.app.quick_settings.close.assert_called_once_with(immediate=True)
        ctl = self._ctl(False)
        ctl.go_home(reason="dbus")
        ctl.app.quick_settings.close.assert_not_called()

    def test_keyboard_comes_after_the_panel(self):
        calls = []
        nav = mock.Mock()
        nav._activate_launcher_action.side_effect = lambda a: calls.append(a)
        with mock.patch.object(osk_proxy, "pth_waybar_nav", nav), \
                mock.patch.object(osk_proxy.threading, "Thread", side_effect=lambda target, daemon: mock.Mock(start=target)), \
                mock.patch.object(osk_proxy.time, "sleep"), \
                mock.patch.object(osk_proxy, "send_osk_ctl", side_effect=lambda c: calls.append(c)):
            nav.read_launcher_state.return_value = {"qs_open": False}
            self.assertFalse(osk_proxy.close_panel(then_show=True))
            self.assertEqual(calls, [])
            nav.read_launcher_state.return_value = {"qs_open": True}
            self.assertTrue(osk_proxy.close_panel(then_show=True))
            self.assertEqual(calls, ["close-quick-settings", "show"])

    def test_kb_button_action_keeps_panel_when_keyboard_open_or_double_tapped(self):
        bar = osk_proxy.BarState()
        # Nyitott billentyűzet: panellel és panel nélkül is csak a billentyűzetet csukja
        self.assertEqual(osk_proxy.kb_button_action(bar, True, 10.0, True), "hide")
        self.assertEqual(osk_proxy.kb_button_action(bar, True, 10.0, False), "hide")
        # Zárt billentyűzet: panellel előbb bezárja a panelt, panel nélkül azonnal nyitja
        self.assertEqual(osk_proxy.kb_button_action(bar, False, 10.0, True), "close_panel_then_show")
        self.assertEqual(osk_proxy.kb_button_action(bar, False, 10.0, False), "show")
        # Gyors dupla koppintás bezárás után: se panelt nem zár, se billentyűzetet nem nyit
        bar.on_hide(10.0)
        self.assertEqual(osk_proxy.kb_button_action(bar, False, 10.2, True), "ignore")
        self.assertEqual(osk_proxy.kb_button_action(bar, False, 10.2, False), "ignore")
        # A védőidő lejárta után, zárt billentyűzettel újra bezárja a panelt és nyitja a billentyűzetet
        after = 10.0 + osk_proxy.TOGGLE_GUARD_S + 0.05
        self.assertEqual(osk_proxy.kb_button_action(bar, False, after, True), "close_panel_then_show")
        self.assertEqual(osk_proxy.kb_button_action(bar, False, after, False), "show")
        # Újratöltés (kiosztásváltás) közben is nyitottnak számít
        bar.on_reload(True, 20.0)
        self.assertEqual(osk_proxy.kb_button_action(bar, False, 20.5, True), "hide")


class LiveCase(unittest.TestCase):
    """Réteg, kép és GTK nélküli élő kép: csak a döntések."""

    def setUp(self):
        with mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            self.live = lh.LiveHome(mock.Mock())
        for name in ("_ask_grab", "_open_layer", "_take_input", "_leave_app", "_arm_timeout", "_after_shown"):
            setattr(self.live, name, mock.Mock())
        self.live._tile_rect = mock.Mock(return_value=(100.0, 400.0, 80.0, 80.0))
        self.home = mock.Mock()
        self.live._home_texture = mock.Mock(return_value=self.home)
        self.why = None
        self.live._refusal = lambda: (setattr(self.live, "_ident", "ablak"), self.why)[1]
        self.live.app._current_monitor_size.return_value = (1280, 720)
        self.glib = mock.Mock()
        for obj, name, new in ((lh, "pth_ds", mock.Mock(dp=lambda v: v)), (lh, "GLib", self.glib),
                               (bar_touch, "boot_now", mock.Mock(return_value=100.0))):
            p = mock.patch.object(obj, name, new)
            p.start()
            self.addCleanup(p.stop)
        self.old_way = mock.Mock()


class PressTest(LiveCase):
    """A Kezdőlap gomb: mikor indul azonnal, mikor vár képre, mikor marad a mostani kilépés."""

    def _tap(self):
        self.live._down(125, 692, 99.8)
        self.live._tex, self.live._tex_at = "app", time.monotonic()
        self.live._up(125, 692, 99.9)

    def test_tap_picture_starts_at_once(self):
        self._tap()
        self.live._ask_grab.reset_mock()
        self.assertTrue(self.live.press(self.old_way))
        self.assertEqual((self.live.state, self.live._tex, self.live._home), ("fly", "app", self.home))
        self.live._ask_grab.assert_not_called()
        self.assertTrue(self.live.busy(), "a dupla koppintás nem kezdi újra")

    def test_tap_is_reported_with_the_picture_ready(self):
        """A Kezdőlap gomb a felengedéskor indul: ekkor már kész a kép, és a réteg szabad."""
        self.live.app.on_bar_tap.side_effect = lambda *a: self.assertTrue(self.live.press(self.old_way))
        self._tap()
        self.live.app.on_bar_tap.assert_called_once_with(125, 692, True)
        self.assertEqual(self.live.state, "fly")

    def test_fullscreen_edge_tap_is_not_the_home_button(self):
        self.live._full = True
        self._tap()
        self.assertFalse(self.live.app.on_bar_tap.call_args[0][2])

    def test_unused_picture_lets_the_home_screen_stop(self):
        self._tap()                                         # nem a Kezdőlap gomb volt
        self.home.close.assert_called()
        self.home.close.reset_mock()
        self.live.app.on_bar_tap.side_effect = lambda *_a: (setattr(self, "why", "switcher"), self.live.press(self.old_way))
        self._tap()
        self.home.close.assert_called()

    def test_old_or_other_picture_is_not_used(self):
        for spoil in (lambda k: (k[0] - 2 * lh.KEEP_S, *k[1:]), lambda k: (k[0], ("másik", k[1][1]), *k[2:])):
            self._tap()
            self.live._kept = spoil(self.live._kept)
            self.live._ask_grab.reset_mock()
            self.assertTrue(self.live.press(self.old_way))
            self.assertEqual(self.live.state, "armed")
            self.live._ask_grab.assert_called_once()
            self.live.abort()

    def test_refused_press_leaves_the_old_way(self):
        self.why = "quick_settings"
        self.assertFalse(self.live.press(self.old_way))
        self.old_way.assert_not_called()

    def test_black_or_late_picture_runs_the_old_way_once(self):
        self.assertTrue(self.live.press(self.old_way))
        self.live._grabbed(self.live._gen, None)
        self.old_way.assert_called_once()
        self.assertEqual(self.live.state, "idle")
        self.assertTrue(self.live.press(self.old_way))
        late = self.glib.timeout_add.call_args[0][1]
        late()
        late()
        self.assertEqual(self.old_way.call_count, 2)

    def test_motion_is_continuous_from_full_to_the_tile(self):
        start, tile = lh.full_frame(1280, 664), (100.0, 400.0, 80.0, 80.0)
        frames = [lh.fly_frame(start, i / 20, 1280, 664, tile, ease=lh.press_ease) for i in range(21)]
        for got, want in ((frames[0].card, start.card), (frames[-1].card, tile)):
            for a, b in zip(got, want, strict=True):
                self.assertAlmostEqual(a, b, places=3)
        widths = [f.card[2] for f in frames]
        self.assertEqual(widths, sorted(widths, reverse=True))
        self.assertTrue(0.3 <= lh.PRESS_S <= 0.35)


class PicturesTest(unittest.TestCase):
    def test_fresh_matching_picture_once(self):
        p = lh.Pictures()
        p.put("a", "méret", "kép", now=0.0)
        self.assertEqual(p.take("a", "méret", now=5.0), "kép")
        self.assertIsNone(p.take("a", "méret", now=5.0))
        p.put("a", "méret", "kép", now=0.0)
        self.assertIsNone(p.take("a", "más téma", now=5.0))
        p.put("a", "méret", "kép", now=0.0)
        self.assertIsNone(p.take("a", "méret", now=lh.PIC_AGE_S + 1))
        p.put("", "méret", "kép")
        self.assertIsNone(p.take("", "méret"))

    def test_only_the_last_few(self):
        p = lh.Pictures()
        for i in range(lh.PICS_MAX + 2):
            p.put(str(i), "k", i, now=0.0)
        self.assertEqual([p.take(str(i), "k", now=1.0) for i in range(lh.PICS_MAX + 2)], [None, None, 2, 3, 4, 5])


class OpenTest(LiveCase):
    """Újranyitás a csempéből: mikor indul, mikor adja át a helyét, mi állítja meg."""

    def setUp(self):
        super().setUp()
        self.why = None
        self.live._refusal = lambda opening=False, one=False: self.why
        self.live.app.nav._current_windows.return_value = []
        self.live.app.current_ds_theme.return_value = "dark"
        self.live._report = mock.Mock()
        self.win = {"identifier": "ablak", "app_id": "chromium", "minimized": True}
        self.shown = mock.Mock()

    def _open(self, pic="kép", pkg=""):
        if pic:
            self.live.pics.put("ablak", self.live._pic_key(), (pic, None))
        return self.live.open(self.win, pkg, self.shown)

    def test_only_a_parked_app_with_a_fresh_picture(self):
        self.assertFalse(self._open(pic=None))
        self.assertFalse(self.live.open(None, "", self.shown), "hideg indulás")
        self.win["minimized"] = False
        self.assertFalse(self._open())
        self.win["minimized"] = True
        self.why = "no_anim"
        self.assertFalse(self._open())
        self.why = None
        self.live._tile_rect.return_value = None
        self.assertFalse(self._open())
        self.assertEqual(self.live.state, "idle")

    def test_hands_over_when_the_window_is_there(self):
        self.assertTrue(self._open(pkg="a.b"))
        self.shown.assert_not_called()      # az ablak csak a réteg első képkockája után jöhet elő
        self.live._after_shown.assert_called_once_with(self.shown)
        self.live._t0 = time.monotonic() - 1.0
        self.live._step()
        self.assertEqual(self.live.state, "open", "kész ablak nélkül a kép marad")
        self.live.app_ready()
        self.live._step()
        self.assertEqual(self.live.state, "hand")
        self.live._t0 -= 1.0
        self.live._step()
        self.assertEqual(self.live._alpha, 0.0)

    def test_early_window_waits_for_the_motion(self):
        self._open(pkg="a.b")
        self.live.app_ready()
        self.live._step()
        self.assertEqual(self.live.state, "open")

    def test_any_bar_touch_stops_it_and_keeps_the_picture(self):
        self._open()
        self.live._down(47, 692, 1.0)
        self.assertEqual(self.live.state, "idle")
        self.live._ask_grab.assert_not_called()
        self.assertTrue(self.live.open(self.win, "", self.shown), "a következő nyitásnak is van képe")

    def test_stopped_before_the_first_frame_the_app_still_opens(self):
        self._open()
        self.live._shown_cb = self.shown
        self.live._down(47, 692, 1.0)
        self.shown.assert_called_once_with()
        self._open()
        self.live._shown_cb = self.shown
        self.live.abort()           # a Kezdőlap vagy egy másik app viszi: ez már nem jöhet elő
        self.shown.assert_called_once_with()

    def test_another_tile_wins_until_the_app_is_there(self):
        own, other = mock.Mock(), mock.Mock()
        self.live._home_button = lambda x, y: own if x < 200 else other if x < 400 else None
        self._open()
        self.live._t0 = time.monotonic()
        for x in (140, 900):        # dupla koppintás a saját csempéjén, üres hely
            self.live._pressed_on_layer(x, 440)
            self.assertEqual(self.live.state, "open")
        self.live._pressed_on_layer(300, 440)
        self.assertEqual(self.live.state, "idle")
        other.emit.assert_called_once_with("clicked")
        self.live.app.nav.cancel_reopening.assert_called_once_with()
        self._open()
        self.live._t0 = time.monotonic() - 1.0
        self.live._pressed_on_layer(300, 440)
        self.assertEqual(self.live.state, "open", "a kész képre koppintás nem a mögötte lévő csempének szól")
        own.emit.assert_not_called()

    def test_grows_from_the_tile_to_full(self):
        tile = (100.0, 400.0, 80.0, 80.0)
        fr = [lh.open_frame(i / 20, 1280, 664, tile) for i in range(21)]
        for a, b in zip(fr[0].card + fr[-1].card, tile + (0.0, 0.0, 1280.0, 664.0), strict=True):
            self.assertAlmostEqual(a, b, places=3)
        widths = [f.card[2] for f in fr]
        self.assertEqual(widths, sorted(widths))
        self.assertTrue(0.25 <= lh.OPEN_S <= 0.3)


class HomeWhileOpeningTest(unittest.TestCase):
    def test_no_cover_and_no_new_motion(self):
        ctl = navigation.NavigationController.__new__(navigation.NavigationController)
        ctl.app, ctl.state, ctl._home_at = mock.Mock(), mock.Mock(), -10.0
        ctl.app.live_home.busy.return_value = False
        ctl.app.live_home.opening.return_value = True
        ctl.app.quick_settings.is_visible.return_value = False
        ctl.is_first_run = lambda: False
        for name in ("_cancel_android_splash", "_leave_under_live", "_run_with_exit_cover", "persist_state"):
            setattr(ctl, name, mock.Mock())
        ctl._current_windows = lambda: []
        ctl._detect_foreground_app = lambda wins: None
        with mock.patch.dict(os.environ):
            os.environ.pop("PTH_TEST", None)
            ctl.go_home(reason="dbus")
        ctl.app.live_home.abort.assert_called_once()
        ctl.app.live_home.press.assert_not_called()
        ctl._run_with_exit_cover.assert_not_called()
        self.assertFalse(ctl._leave_under_live.call_args[1]["thumb"])


if __name__ == "__main__":
    unittest.main()
