"""A 12b kör javításainak egységtesztjei (B5-B7, C8-C10)."""
import hashlib
import os
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android
import android_setup


class TestDeleteStateAndPartialError(unittest.TestCase):
    def test_delete_state_none_running_and_interrupted(self):
        with tempfile.TemporaryDirectory() as d:
            marker = os.path.join(d, "android-deleting")
            with mock.patch.dict(os.environ, {"PTH_ANDROID_DELETING": marker}):
                self.assertEqual(android.delete_state(), "none")
                self.assertFalse(android.is_deleting())
                self.assertFalse(android.is_delete_interrupted())

                # Halott PID -> interrupted
                with open(marker, "w", encoding="utf-8") as f:
                    f.write("999999\n2026-12-21 15:00:00\n")
                self.assertEqual(android.delete_state(), "interrupted")
                self.assertFalse(android.is_deleting())
                self.assertTrue(android.is_delete_interrupted())
                self.assertEqual(android.detailed_status(), "delete_interrupted")
                self.assertEqual(android.tile_availability("com.google.android.youtube")[0], "not_installed")

                # Régi PID nélküli jelzőfájl -> interrupted
                with open(marker, "w", encoding="utf-8") as f:
                    f.write("2026-12-21 15:00:00\n")
                self.assertEqual(android.delete_state(), "interrupted")

                # Élő PID (szimulált) -> running
                with open(marker, "w", encoding="utf-8") as f:
                    f.write(f"{os.getpid()}\n2026-12-21 15:00:00\n")
                with mock.patch("android_setup.is_pid_alive", return_value=True):
                    self.assertEqual(android.delete_state(), "running")
                    self.assertTrue(android.is_deleting())
                    self.assertEqual(android.detailed_status(), "deleting")

    def test_partial_delete_reports_honest_interrupted_error_and_preserves_library(self):
        with tempfile.TemporaryDirectory() as d:
            uh = os.path.join(d, "home")
            lib = os.path.join(uh, "Könyvtár")
            wd = os.path.join(d, "waydroid")
            ex = os.path.join(d, "extra")
            sd = os.path.join(d, "state")
            mi = os.path.join(d, "mountinfo")
            for p in (lib, os.path.join(wd, "images"), ex, sd):
                os.makedirs(p, exist_ok=True)
            keep_file = os.path.join(lib, "fontos.txt")
            with open(keep_file, "wb") as f:
                f.write(b"eredeti tartalom")
            with open(keep_file, "rb") as f:
                sha_before = hashlib.sha256(f.read()).hexdigest()
            with open(os.path.join(wd, "images", "system.img"), "wb") as f:
                f.write(b"S" * 64)
            with open(mi, "w", encoding="utf-8") as f:
                f.write("1 0 0:1 / / rw - ext4 /dev/sda1 rw\n")

            orig_rm = android_setup.safe_rmtree_nofollow
            calls = {"n": 0}

            def flaky_rm(path, **kw):
                calls["n"] += 1
                if calls["n"] == 1:
                    return orig_rm(path, **kw)
                raise OSError("simulated power loss")

            with mock.patch("android_setup.safe_rmtree_nofollow", side_effect=flaky_rm):
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.delete_android_files(
                        uh, waydroid_dir=wd, extra_images_dir=ex, state_dir=sd,
                        mountinfo_path=mi, lib_dir=lib,
                    )
            self.assertEqual(ctx.exception.code, "delete_interrupted")
            self.assertIn("részben", ctx.exception.detail)
            with open(keep_file, "rb") as f:
                sha_after = hashlib.sha256(f.read()).hexdigest()
            self.assertEqual(sha_before, sha_after)


class TestPlayStoreAndColdBootResize(unittest.TestCase):
    def test_open_play_store_page_passes_view_action_and_uri(self):
        with mock.patch("android.is_installed", return_value=True), \
                mock.patch("android.start_session_and_wait", return_value=(True, "ok")), \
                mock.patch("android._run", return_value=(0, "", "")) as m_run:
            ok, _msg = android.open_play_store_page("com.google.android.youtube")
        self.assertTrue(ok)
        env = dict(os.environ)
        env.pop("PTH_TEST", None)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("android.os.path.isfile", return_value=True), \
                mock.patch("android.is_installed", return_value=True), \
                mock.patch("android.start_session_and_wait", return_value=(True, "ok")), \
                mock.patch("android._run", return_value=(0, "", "")) as m_run:
            ok, msg = android.open_play_store_page("com.google.android.youtube")
        self.assertTrue(ok)
        self.assertIn("Play", msg)
        m_run.assert_called_once()
        cmd = m_run.call_args[0][0]
        self.assertIn("com.google.android.youtube", cmd)
        self.assertIn("intent", cmd)

    def test_wait_app_visual_ready_does_not_resize_window(self):
        """16c: fix kijelzőméretű Android mellett a wait_app_visual_ready nem hív átméretezést."""
        calls = {"restore": 0}
        now = {"t": 0.0}

        def fake_mono():
            now["t"] += 0.6
            return now["t"]

        def fake_restore(**_kw):
            calls["restore"] += 1
            return True

        fake_tl = mock.Mock()
        fake_tl.list_windows.return_value = [{"app_id": "waydroid.com.android.vending", "minimized": False, "fullscreen": False}]
        fake_tl.is_android_app_id.return_value = True
        fake_tl.query_toplevel_size.return_value = (1280, 720)

        env = dict(os.environ, WAYLAND_DISPLAY="wayland-0", PTH_TEST_TOPLEVELS="1")
        env.pop("PTH_TEST", None)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.dict("sys.modules", {"toplevels": fake_tl}), \
                mock.patch("android.restore_window_mode", side_effect=fake_restore), \
                mock.patch("android._fast_container_state", return_value="running"), \
                mock.patch("android.is_app_drawn", return_value=True), \
                mock.patch("android.time.monotonic", side_effect=fake_mono), \
                mock.patch("android.time.sleep"):
            ok, reason = android.wait_app_visual_ready(
                "com.android.vending", want_size=(1280, 720),
                timeout_s=20.0, settle_ms=0, check_drawn=True,
            )
        self.assertTrue(ok)
        self.assertEqual(reason, "drawn")
        self.assertEqual(calls["restore"], 0)


@unittest.skipIf(os.name == "nt", "bash szükséges a watchdog teszthez")
class TestWatchdogPlannedRestart(unittest.TestCase):
    def test_five_planned_restarts_never_trigger_safe_mode_but_real_crash_does(self):
        watchdog = os.path.join(_helpers.SRC, "launcher-watchdog.sh")
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "pi5-touch-home")
            os.makedirs(cache, exist_ok=True)
            fake_launcher = os.path.join(d, "fake_launcher.py")
            with open(fake_launcher, "w", encoding="utf-8") as f:
                f.write("import sys; sys.exit(143)\n")
            fake_safe = os.path.join(d, "fake_safe.py")
            with open(fake_safe, "w", encoding="utf-8") as f:
                f.write("import sys; sys.exit(0)\n")
            os.chmod(fake_launcher, stat.S_IRWXU)
            crash_file = os.path.join(cache, "launcher-crashes")
            planned_file = os.path.join(cache, "launcher-planned-restart")
            err_log = os.path.join(cache, "errors.log")
            base_env = dict(
                os.environ,
                XDG_CACHE_HOME=d,
                PTH_WATCHDOG_NO_WAYLAND="1",
                PTH_WATCHDOG_STABLE_SEC="5",
                PTH_WATCHDOG_MAX_FAILS="3",
                PTH_CRASH_FILE=crash_file,
                PTH_PLANNED_RESTART_FILE=planned_file,
                PTH_ERROR_LOG=err_log,
                PTH_LAUNCHER_SCRIPT=fake_launcher,
                PTH_SAFE_MODE_SCRIPT=fake_safe,
            )
            # 5 gyors tervezett újraindítás: 0 crash!
            for _ in range(5):
                with open(planned_file, "w", encoding="utf-8") as f:
                    import time as _t
                    f.write(f"{int(_t.time())}\n")
                r = subprocess.run(["bash", watchdog, "--once"], env=base_env, timeout=10)
                self.assertEqual(r.returncode, 1)
                self.assertFalse(os.path.exists(planned_file))
            self.assertFalse(os.path.exists(crash_file))

            # Valódi gyors összeomlás (marker nélkül): növeli a számlálót
            r = subprocess.run(["bash", watchdog, "--once"], env=base_env, timeout=10)
            self.assertEqual(r.returncode, 1)
            with open(crash_file, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), "1")


class TestAndroidModalRealLauncherShape(unittest.TestCase):
    def test_modal_attaches_to_root_overlay_not_window_and_cleans_up(self):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            self.skipTest("nincs kijelző GTK4-hez")
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk
            if not Gtk.init_check():
                self.skipTest("nincs GTK4 kijelző")
            import importlib.util
            import sys as _sys
            import ds
            if _helpers.SRC not in _sys.path or _sys.path[0] != _helpers.SRC:
                _sys.path.insert(0, _helpers.SRC)
            spec = importlib.util.spec_from_file_location(
                "settings_android_test_12b",
                os.path.join(_helpers.SRC, "settings_android.py"),
            )
            settings_android = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(settings_android)
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"GTK4 nem elérhető: {e}")

        ds.init(2 / 3)
        overlay = Gtk.Overlay()
        stack = Gtk.Box()
        overlay.set_child(stack)
        win = mock.Mock()
        win.get_child.return_value = overlay

        # A valódi launcher attribútumnevei: win + root_overlay (NINCS 'window'!)
        class RealShapeApp:
            pass

        app = RealShapeApp()
        app.win = win
        app.root_overlay = overlay
        app.android = "running"
        app._android_op_busy = False
        app.current_ds_theme = lambda: "light"
        app.drawer_dirty = False
        self.assertFalse(hasattr(app, "window"))

        frame = mock.Mock()
        frame.app = app
        frame.m = mock.Mock()
        frame.m.SETTINGS = {"android": {}}

        cat = settings_android.AndroidCategory(frame)
        ok = cat._open_modal("Teszt cím", "Alszöveg", [("Nem", "primary", None)])
        self.assertTrue(ok)
        self.assertIsNotNone(cat._modal)
        self.assertTrue(cat._modal.visible)
        self.assertIs(cat._modal.backdrop.get_parent(), overlay)

        # Vissza / dismiss_modal eltávolítja a backdropot
        self.assertTrue(cat.dismiss_modal())
        self.assertIsNone(cat._modal)
        self.assertFalse(cat.dismiss_modal())

        # Újramutatás + oldalváltás (on_leave) is eltávolítja
        ok2 = cat._open_modal("Törlés?", "Sub", [("Nem", "primary", None)])
        self.assertTrue(ok2)
        bd2 = cat._modal.backdrop
        self.assertIs(bd2.get_parent(), overlay)
        cat.on_leave("root")
        self.assertIsNone(cat._modal)
        self.assertIsNone(bd2.get_parent())

        # Hiányzó overlay esetén NEM nyelheti el némán: False + látható státuszüzenet
        app_broken = RealShapeApp()
        app_broken.win = None
        app_broken.root_overlay = None
        app_broken.current_ds_theme = lambda: "light"
        app_broken._android_op_busy = False
        frame2 = mock.Mock()
        frame2.app = app_broken
        frame2.m = mock.Mock()
        frame2.m.SETTINGS = {"android": {}}
        cat2 = settings_android.AndroidCategory(frame2)
        with mock.patch.object(cat2, "set_status") as m_st:
            self.assertFalse(cat2._open_modal("X", "Y", []))
            m_st.assert_called_once()
            self.assertIn("megerősítő ablakot", m_st.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
