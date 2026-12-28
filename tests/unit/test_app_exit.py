#!/usr/bin/env python3
"""Az app_exit (atomi kilépési takaróréteg) és ExitStateMachine egységtesztjei."""
import os
import sys
import types
import unittest
from unittest import mock

import _helpers
SRC = _helpers.SRC
if SRC not in sys.path:
    sys.path.insert(0, SRC)
os.environ.setdefault("PTH_TEST", "1")

import app_exit  # noqa: E402
import design  # noqa: E402
import navigation  # noqa: E402


class TestExitStateMachine(unittest.TestCase):
    def test_motion_token_within_180_220_range(self):
        self.assertIn("app_exit", design.MOTION)
        self.assertGreaterEqual(design.MOTION["app_exit"], 180)
        self.assertLessEqual(design.MOTION["app_exit"], 220)
        self.assertIn("wm_bar", design.SIZE)
        self.assertIn("wb_height", design.SIZE)

    def test_animations_on_covering_exiting_idle_and_stale_gen(self):
        sm = app_exit.ExitStateMachine(animations=True, exit_ms=200)
        self.assertFalse(sm.is_active())
        g1 = sm.begin(app_key="android:com.android.chrome", title="Chrome", action="home", now=10.0)
        self.assertTrue(sm.is_active())
        self.assertEqual(sm.state, "covering")

        # Idegen generáció nem tudja lezárni
        self.assertEqual(sm.begin_exit(gen=g1 + 5, now=10.05)["action"], "noop")
        self.assertEqual(sm.state, "covering")

        act = sm.begin_exit(gen=g1, now=10.05)
        self.assertEqual(act["action"], "animate_and_hide")
        self.assertEqual(act["exit_ms"], 200)
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.is_active())

        self.assertFalse(sm.finish_exit(g1 + 1))
        self.assertTrue(sm.finish_exit(g1))
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())

    def test_animations_off_still_covers_then_hides_in_one_step(self):
        sm = app_exit.ExitStateMachine(animations=False, exit_ms=200)
        g = sm.begin(app_key="win:org.gnome.Console", title="Konzol", action="minimize", now=20.0)
        self.assertTrue(sm.is_active())
        act = sm.begin_exit(gen=g, now=20.03)
        self.assertEqual(act["action"], "animate_and_hide")
        self.assertEqual(act["exit_ms"], 0)
        # S-07: exit_ms == 0 esetén is marad 'exiting', csak finish_exit vált 'idle'-re
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.is_active())
        self.assertFalse(sm.finish_exit(g + 1))
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.finish_exit(g))
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())
        # cancel() továbbra is azonnali
        g2 = sm.begin(app_key="win:org.gnome.Console", title="Konzol", action="minimize", now=21.0)
        sm.begin_exit(gen=g2, now=21.01)
        self.assertEqual(sm.state, "exiting")
        self.assertTrue(sm.cancel())
        self.assertEqual(sm.state, "idle")

    def test_timeout_and_cancel_prevent_stuck_overlay(self):
        sm = app_exit.ExitStateMachine(animations=True, default_timeout_s=2.0)
        g1 = sm.begin(app_key="android:com.android.chrome", action="close", now=5.0)
        to = sm.on_timeout(g1)
        self.assertEqual(to["action"], "timeout")
        self.assertEqual(sm.state, "idle")
        self.assertFalse(sm.is_active())

        g2 = sm.begin(app_key="android:com.google.android.youtube", action="home", now=6.0)
        self.assertTrue(sm.cancel())
        self.assertEqual(sm.state, "idle")
        self.assertEqual(sm.begin_exit(gen=g2, now=6.1)["action"], "noop")


class TestNavigationExitCoverWiring(unittest.TestCase):
    def test_nav_sync_fallback_under_pth_test(self):
        pages = []
        hdr_calls = []

        class FakeHeader:
            def hide_immediate(self):
                hdr_calls.append("hide")

            def refresh(self):
                hdr_calls.append("refresh")

        class FakeApp:
            android_header = FakeHeader()
            android_splash = None
            app_exit = None
            nav = None

            def _show_raw(self, page, push=False, preserve_scroll=False, scroll_y=0.0):
                pages.append(page)

            def current_ds_theme(self):
                return "dark"

            def settings_dict(self):
                return {"display": {"animations": True}}

        app = FakeApp()
        ctrl = navigation.NavigationController(app)
        ctrl.state.launch_app("android:com.android.chrome", app_id="waydroid.com.android.chrome", package="com.android.chrome", source="home")
        ctrl.go_home(reason="home_btn", minimize_windows=False)
        self.assertIn("hide", hdr_calls)
        self.assertEqual(pages[-1], "home")
        self.assertEqual(ctrl.state.launcher_page, "home")

    def test_android_header_blocks_refresh_while_exit_cover_active(self):
        import android_header

        fake_exit = mock.MagicMock()
        fake_exit.is_active.return_value = True
        fake_app = types.SimpleNamespace(
            android_splash=None,
            app_exit=fake_exit,
            app_switcher=None,
            quick_settings=None,
            current_ds_theme=lambda: "light",
            settings_dict=lambda: {"android": {}},
        )
        with mock.patch.object(android_header.AndroidHeader, "_build"):
            hdr = android_header.AndroidHeader(fake_app)
        hdr._layer_mode = True
        hdr.win = mock.MagicMock()
        hdr._enabled = True
        with mock.patch.object(android_header, "resolve_header_window") as res_m:
            hdr.refresh(wins=[])
        res_m.assert_not_called()

    def test_exit_cover_uses_contain_not_fill_to_prevent_distortion(self):
        src_p = os.path.join(SRC, "app_exit.py")
        with open(src_p, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("Gtk.ContentFit.CONTAIN", txt)
        self.assertNotIn("Gtk.ContentFit.FILL", txt)

    def test_capture_fg_thumb_skips_linux_and_disables_screen_fallback_when_osk_open(self):
        fake_app = types.SimpleNamespace(
            android_splash=None,
            _osk_visible=True,
            _toplevel_monitor_wins=[
                {"app_id": "chromium", "active": True, "minimized": False, "title": "Test"}
            ],
        )
        ctrl = navigation.NavigationController(fake_app)
        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch("osk_proxy.read_osk_shown_state", return_value=None):
            os.environ.pop("PTH_TEST", None)
            with mock.patch.object(navigation.pth_thumbs, "capture_window") as m_cap:
                res = ctrl._capture_fg_thumb(sync=True)
                self.assertEqual(res, "")
                m_cap.assert_not_called()

            # Android nyitott OSK mellett: ablakpuffer oké, teljes képernyős grim-tartalék tiltva
            fake_app._toplevel_monitor_wins = [
                {"app_id": "waydroid.com.android.settings", "active": True, "minimized": False, "title": "Settings"}
            ]
            with mock.patch.object(navigation.pth_thumbs, "capture_window", return_value="/tmp/ok.png") as m_cap:
                res = ctrl._capture_fg_thumb(sync=True)
                self.assertEqual(res, "/tmp/ok.png")
                self.assertFalse(m_cap.call_args.kwargs.get("allow_screen_fallback", True))

    def test_hide_osk_if_open_uses_launcher_helper(self):
        calls = []
        fake_app = types.SimpleNamespace(
            _osk_visible=True,
            _set_osk_visible_helper=lambda on: calls.append(on),
        )
        ctrl = navigation.NavigationController(fake_app)
        with mock.patch("osk_proxy.read_osk_shown_state", return_value=None):
            self.assertTrue(ctrl._hide_osk_if_open())
            self.assertEqual(calls, [False])
            fake_app._osk_visible = False
            self.assertFalse(ctrl._hide_osk_if_open())
            self.assertEqual(calls, [False])

    def test_minimize_active_does_not_hide_osk_before_cover(self):
        with open(os.path.join(SRC, "navigation.py"), encoding="utf-8") as f:
            nav_src = f.read()
        idx = nav_src.index("def minimize_active(")
        body = nav_src[idx:nav_src.index("\n    def ", idx)]
        cov_idx = body.index("def _covered():")
        self.assertNotIn("set_osk_visible(False)", body[:cov_idx])
        self.assertNotIn("_hide_osk_if_open()", body[:cov_idx])
        self.assertIn("_hide_osk_if_open()", body[cov_idx:])

        # nav.py go_home sem zárhatja be a billentyűzetet a launcher takarórétege ELŐTT!
        with open(os.path.join(SRC, "nav.py"), encoding="utf-8") as f:
            nav_cli = f.read()
        g_idx = nav_cli.index("def go_home(")
        g_body = nav_cli[g_idx:g_idx + 700]
        self.assertLess(g_body.index('_activate_launcher_action("home")'), g_body.index("_hide_osk()"))

        # Ha az OSK épp az elmúlt 0,6 mp-ben zárult be (visszanövés közben), Linux capture tiltva
        import time
        fake_app = types.SimpleNamespace(
            android_splash=None,
            _osk_visible=False,
            _osk_closed_at=time.monotonic(),
            _toplevel_monitor_wins=[
                {"app_id": "chromium", "active": True, "minimized": False, "title": "Test"}
            ],
        )
        ctrl = navigation.NavigationController(fake_app)
        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch("osk_proxy.read_osk_shown_state", return_value=None):
            os.environ.pop("PTH_TEST", None)
            with mock.patch.object(navigation.pth_thumbs, "capture_window") as m_cap:
                self.assertEqual(ctrl._capture_fg_thumb(sync=True), "")
                m_cap.assert_not_called()

    def test_suppressed_osk_allows_linux_thumb_capture(self):
        import osk_proxy
        fake_app = types.SimpleNamespace(
            android_splash=None,
            _osk_visible=True,  # D-Bus szerint látható (visszatartott!)
            _osk_closed_at=-10.0,
            _toplevel_monitor_wins=[
                {"app_id": "chromium", "active": True, "minimized": False, "title": "Web"}
            ],
        )
        ctrl = navigation.NavigationController(fake_app)
        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch("osk_proxy.read_osk_shown_state", return_value=None):
            os.environ.pop("PTH_TEST", None)
            with mock.patch.object(osk_proxy, "read_osk_shown_state", return_value=False):
                with mock.patch.object(navigation.pth_thumbs, "capture_window", return_value="/tmp/chr.png") as m_cap:
                    self.assertEqual(ctrl._capture_fg_thumb(sync=True), "/tmp/chr.png")
                    self.assertTrue(m_cap.call_args.kwargs.get("allow_screen_fallback"))

    def test_should_show_exit_header_matrix(self):
        # Android fix ablak: mindig fejléc
        self.assertTrue(app_exit.should_show_exit_header(is_android=True, tex_w=512, tex_h=248))
        # Teljes képernyő és pár: soha fejléc
        self.assertFalse(app_exit.should_show_exit_header(is_android=True, full_cover=True, tex_w=512, tex_h=288))
        self.assertFalse(app_exit.should_show_exit_header(is_android=False, is_pair=True, tex_w=512, tex_h=248))
        # Linux SSD (Chromium 1281x621 -> 512x248): kell a 44 dp fejléc!
        self.assertTrue(app_exit.should_show_exit_header(is_android=False, tex_w=512, tex_h=248, mon_w=1280, mon_h=720, dock_h=56, bar_h=44))
        # Linux CSD (Számológép 1280x664 -> 512x266): saját fejléc van a képen!
        self.assertFalse(app_exit.should_show_exit_header(is_android=False, tex_w=512, tex_h=266, mon_w=1280, mon_h=720, dock_h=56, bar_h=44))
        # Teljes képernyős grim tartalék (1280x720 -> 512x288): nincs dupla fejléc
        self.assertFalse(app_exit.should_show_exit_header(is_android=False, tex_w=512, tex_h=288, mon_w=1280, mon_h=720, dock_h=56, bar_h=44))


if __name__ == "__main__":
    unittest.main()
