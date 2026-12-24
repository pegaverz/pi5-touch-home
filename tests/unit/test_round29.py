"""29: a sáv gombjai és a Gyorsbeállítások; a Kezdőlap gomb és az újranyitás élő képpel."""
import unittest
from unittest import mock

import _helpers  # noqa: F401
import design
import navigation
import osk_proxy


class BarTapTest(unittest.TestCase):
    CENTERS = {"left": (47, 125, 203, 1155, 1233), "center": (562, 640, 718, 1155, 1233),
               "right": (1077, 1155, 1233, 125, 47)}

    def test_buttons_are_not_empty_bar(self):
        for align, xs in self.CENTERS.items():
            for x in xs:
                for dx in (-37, 0, 37):
                    self.assertFalse(design.bar_tap_empty(x + dx, 1280, 2 / 3, align), (align, x + dx))

    def test_the_rest_is(self):
        for align, xs in {"left": (260, 640, 1077), "center": (100, 480, 800, 1077), "right": (203, 640, 1000)}.items():
            for x in xs:
                self.assertTrue(design.bar_tap_empty(x, 1280, 2 / 3, align), (align, x))

    def test_visible_app_close_button_counts(self):
        self.assertFalse(design.bar_tap_empty(1077, 1280, 2 / 3, "left", bar_close=True))
        self.assertFalse(design.bar_tap_empty(203, 1280, 2 / 3, "right", bar_close=True))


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


if __name__ == "__main__":
    unittest.main()
