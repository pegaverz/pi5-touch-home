"""17b: legfelső ablak követése, appok saját hatókörben, életben maradó Chromium-előtöltés."""
import json
import os
import signal
import sys
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401  # saját HOME a tesztnek

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))

import android  # noqa: E402
import android_header  # noqa: E402
import chromium_pwa  # noqa: E402
import nav  # noqa: E402
import navigation  # noqa: E402
import preload  # noqa: E402
import settings  # noqa: E402
import toplevels  # noqa: E402
import waybar_nav  # noqa: E402

YT = "com.google.android.youtube"
ST = "com.android.settings"


def win(i, aid, active=False, mini=False):
    return {"id": i, "app_id": aid, "title": "t", "active": active, "minimized": mini, "fullscreen": False}


class TestFrontWindow(unittest.TestCase):
    def test_x_button_visible_without_focus(self):
        for wins, cls in (([win(1, f"waydroid.{YT}")], "visible"), ([win(1, "chromium", mini=True)], "hidden"),
                          ([win(9, toplevels.LAUNCHER_APP_ID, active=True)], "hidden"), ([], "hidden")):
            self.assertEqual(waybar_nav.module_payload("close", {}, wins)["class"], cls, wins)

    def test_front_window_is_what_header_shows(self):
        yt, cr = win(1, f"waydroid.{YT}"), win(2, "chromium")
        w, key = toplevels.front_window([yt, dict(cr, active=True)])
        self.assertEqual(w["id"], 2)
        # A fókusz elveszett: a legutóbb legfelső marad az, a fejléc is ugyanígy dönt
        self.assertEqual(toplevels.front_window([yt, cr], key)[0]["id"], 2)
        self.assertEqual(android_header.resolve_header_window(True, [yt, cr], last_top_key=key), (None, key))
        self.assertEqual(android_header.resolve_header_window(True, [yt, cr], last_top_key=("id", 1))[0]["id"], 1)

    def _header(self, w, wins):
        h = android_header.AndroidHeader.__new__(android_header.AndroidHeader)
        h.app = mock.Mock(spec=["settings_dict"])
        h.app.settings_dict.return_value = {}
        h.title_lbl, h.icon_slot = mock.Mock(), mock.Mock()
        h.icon_slot.get_first_child.return_value = None
        h._forced_pkg, h._forced_ts, h.shown_package, h._cli = "", 0.0, "", None
        h._active_win, h.visible = w, True
        h._last_icon_key = YT
        h._last_top_key = toplevels.front_window(wins)[1]
        return h

    def test_title_ignores_stale_runtime_package_and_x_closes_shown_app(self):
        w = win(1, f"waydroid.{YT}")
        h = self._header(w, [w])
        with mock.patch.object(android, "get_runtime_state", return_value={"package": ST}), \
             mock.patch.object(android_header, "live_front_package", return_value=""):
            h._update_content(w)
            self.assertNotEqual(h.title_lbl.set_text.call_args[0][0], "Android beállítások")
            ctl = navigation.NavigationController.__new__(navigation.NavigationController)
            ctl.app = mock.Mock(android_header=h)
            fg, target = ctl._close_target([w])
        self.assertEqual((fg["package"], target["id"]), (YT, 1))

    def test_close_target_uses_live_package_shown_in_header(self):
        w = win(1, f"waydroid.{YT}")
        h = self._header(w, [w])
        h.shown_package = ST
        ctl = navigation.NavigationController.__new__(navigation.NavigationController)
        ctl.app = mock.Mock(android_header=h)
        self.assertEqual(ctl._close_target([w])[0]["package"], ST)
        # Linux-ablak elöl: a fejléc csomagja nem számít
        cr = win(2, "chromium", active=True)
        fg, target = ctl._close_target([w, cr])
        self.assertEqual((fg["app_key"], target["id"]), ("win:chromium", 2))
        self.assertEqual(ctl._close_target([]), (None, None))

    def test_nav_fallback_closes_unfocused_android_window(self):
        with mock.patch.object(nav.pth_toplevels, "list_windows", return_value=[win(1, f"waydroid.{YT}")]), \
             mock.patch.object(nav.pth_android, "close_app", return_value=True) as close, \
             mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            self.assertEqual(nav.close_active(), 0)
        close.assert_called_once_with(YT)


class TestOwnScopeLaunch(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(settings.shutil, "which", side_effect=lambda c: None if c == "nincs" else f"/usr/bin/{c}")
        p.start()
        self.addCleanup(p.stop)
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        e = mock.patch.dict(os.environ, env, clear=True)
        e.start()
        self.addCleanup(e.stop)

    def test_app_command_runs_in_scope_and_missing_command_raises(self):
        with mock.patch.object(settings, "spawn_detached") as sp:
            settings.spawn_app(["chromium", "--app=x"])
            with self.assertRaises(FileNotFoundError):
                settings.spawn_app(["nincs"])
        sp.assert_called_once()
        cmd = sp.call_args[0][0]
        self.assertIn("systemd-run --user --scope", cmd[2])
        self.assertEqual(cmd[-2:], ["chromium", "--app=x"])

    def test_desktop_app_runs_in_scope_with_token(self):
        info = mock.Mock()
        info.get_filename.return_value = "/usr/share/applications/org.gnome.TextEditor.desktop"
        ctx = mock.Mock()
        ctx.get_startup_notify_id.return_value = "tok"
        with mock.patch.object(settings, "spawn_detached") as sp:
            self.assertTrue(settings.launch_desktop(info, ctx))
        info.launch.assert_not_called()
        self.assertEqual(sp.call_args[0][0][-3:], ["gio", "launch", info.get_filename()])
        self.assertEqual(sp.call_args[1]["env"]["XDG_ACTIVATION_TOKEN"], "tok")
        info.get_filename.return_value = None
        settings.launch_desktop(info, ctx)
        info.launch.assert_called_once_with([], ctx)


class TestPreload(unittest.TestCase):
    def test_background_mode_enabled_and_other_state_kept(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "Local State")
            self.assertTrue(chromium_pwa.ensure_background_mode(p))
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"profile": {"x": 1}, "background_mode": {"enabled": False}}, f)
            self.assertTrue(chromium_pwa.ensure_background_mode(p))
            with open(p, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"profile": {"x": 1}, "background_mode": {"enabled": True}})
            with open(p, "w", encoding="utf-8") as f:
                f.write("{serult")
            self.assertFalse(chromium_pwa.ensure_background_mode(p))
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), "{serult")

    def test_preload_starts_in_own_scope(self):
        with mock.patch.object(preload, "drop_outdated_preload"), \
             mock.patch.object(preload, "is_chromium_running", return_value=False), \
             mock.patch.object(chromium_pwa, "ensure_chromium_prefs"), \
             mock.patch.object(chromium_pwa, "ensure_background_mode") as bg, \
             mock.patch.object(settings, "spawn_app") as sp:
            self.assertTrue(preload.preload_chromium(["chromium"]))
        bg.assert_called_once_with()
        self.assertEqual(sp.call_args[0][0][-3:], ["chromium", "--no-startup-window", preload.KEEP_FLAG])

    def test_outdated_scale_waits_for_last_window_then_stops(self):
        old = f"/usr/lib/chromium/chromium {preload.SCALE_FLAG}1.8750 {preload.KEEP_FLAG}"
        with tempfile.TemporaryDirectory() as td:
            init = os.path.join(td, "init")
            with open(init, "w", encoding="utf-8") as f:
                f.write(f'X="{preload.SCALE_FLAG}1.2500"\n')
            with mock.patch.object(preload, "CHROME_INIT", init), \
                 mock.patch.object(preload, "find_preloaded", side_effect=[(77, old), (77, old), None]), \
                 mock.patch.object(preload, "_has_chromium_window", side_effect=[True, True, False]), \
                 mock.patch.object(preload.os, "kill") as kill:
                waits = []
                self.assertTrue(preload.drop_outdated_preload(sleep_fn=waits.append))
            kill.assert_called_once_with(77, signal.SIGTERM)
            self.assertEqual(waits, [1.0, 1.0])
            with mock.patch.object(preload, "CHROME_INIT", init), \
                 mock.patch.object(preload, "find_preloaded", return_value=(77, old.replace("1.8750", "1.2500"))), \
                 mock.patch.object(preload.os, "kill") as kill:
                self.assertFalse(preload.drop_outdated_preload())
            kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
