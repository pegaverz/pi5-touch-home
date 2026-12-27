"""Az Összes app panelje: hely és méret, a zárás útjai a navigációból, és honnan nő ki a panelről nyitott app."""
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401
import apps_panel
import design
import live_home
import navigation

SCREENS = [(w, h, k * h / 720) for w, h in ((1280, 720), (1920, 1080), (1366, 768), (1024, 600)) for k in (0.9, 1.0, 1.2, 1.5)]


class Place(unittest.TestCase):
    def test_full_size_on_a_normal_screen(self):
        self.assertEqual(apps_panel.panel_place(1280, 664, 1.0, 640), (250, 780, 580, 6))

    def test_edges_ratio_and_touch_size_everywhere(self):
        size = design.SIZE
        for w, h, k in SCREENS:
            room = h - round(size["wb_height"] * k)
            for center in (0, w / 2, w):
                with self.subTest(w=w, h=h, k=k, center=center):
                    x, pw, ph, cols = apps_panel.panel_place(w, room, k, center)
                    edge = apps_panel.EDGE * k
                    self.assertGreaterEqual(x, round(edge) - 1)
                    self.assertLessEqual(x + pw, w - edge + 1)
                    self.assertLessEqual(ph, room - 2 * edge + 1)
                    self.assertAlmostEqual(pw / ph, size["apps_w"] / size["apps_h"], delta=0.02)
                    self.assertGreaterEqual((pw - 2 * apps_panel.PAD * k) / cols, size["apps_tile"] * k)

    def test_follows_the_button_until_the_edge(self):
        self.assertEqual(apps_panel.panel_place(1280, 664, 1.0, 500)[0], 110)
        self.assertEqual(apps_panel.panel_place(1280, 664, 1.0, 100)[0], 16)
        self.assertEqual(apps_panel.panel_place(1280, 664, 1.0, 1270)[0], 1280 - 16 - 780)


class Origin(unittest.TestCase):
    ICON, PANEL = (300, 200, 60, 60), (250, 68, 780, 580)

    def test_visible_tile_wins_else_the_icon(self):
        self.assertEqual(live_home.start_rect((100, 500, 72, 72), self.ICON, self.PANEL), (100, 500, 72, 72))
        self.assertEqual(live_home.start_rect((600, 500, 72, 72), self.ICON, self.PANEL), self.ICON)      # a panel alatt
        self.assertEqual(live_home.start_rect((200, 500, 72, 72), self.ICON, self.PANEL), self.ICON)      # félig alatta
        self.assertEqual(live_home.start_rect(None, self.ICON, self.PANEL), self.ICON)                    # app takarja, vagy nincs csempéje

    def test_open_panel_stops_the_live_picture(self):
        self.assertEqual(live_home.refusal({"apps_panel": True, "app": True}), "apps_panel")


class Closing(unittest.TestCase):
    def controller(self, front=False):
        app = mock.MagicMock()
        app.quick_settings = app.home_panel = None
        app.vol_popover = None
        app.tiles_mgr.ctx_menu.visible = False
        app.apps_panel = types.SimpleNamespace(is_visible=lambda: True, back=mock.Mock(), close=mock.Mock())
        wins = [{"id": 1, "app_id": "x.app", "title": "X", "active": True, "minimized": False}] if front else []
        app._toplevel_monitor_wins = wins
        return navigation.NavigationController(app), app

    def test_back_goes_to_the_panel_first(self):
        ctl, app = self.controller()
        ctl.persist_state = lambda: None
        self.assertTrue(ctl.handle_launcher_back())
        app.apps_panel.back.assert_called_once()

    def test_home_button_closes_it_at_once_over_an_app(self):
        for front in (True, False):
            ctl, app = self.controller(front)
            ctl._close_quick_settings()
            app.apps_panel.close.assert_called_once_with(immediate=front)


if __name__ == "__main__":
    unittest.main()
