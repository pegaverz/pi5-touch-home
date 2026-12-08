"""Tartós indítási védelem, opcionális modulok, PWA-szinkron és Chromium policy tesztjei."""
import json
import os
import tempfile
import unittest

import _helpers

CONFIG_SH = os.path.join(_helpers.REPO, "config.sh")
if not os.path.isfile(CONFIG_SH):
    CONFIG_SH = os.path.join(os.path.dirname(_helpers.SRC), "config.sh")
PACKAGES_TXT = os.path.join(os.path.dirname(CONFIG_SH), "packages.txt")
PACK_CRX = os.path.join(os.path.dirname(CONFIG_SH), "scripts", "pack-crx.py")
if not os.path.isfile(PACK_CRX):
    PACK_CRX = os.path.join(_helpers.SRC, "pack-crx.py")


class TestResilienceAndPolicy(unittest.TestCase):
    def test_packages_txt_has_libgtk4_layer_shell0(self):
        with open(PACKAGES_TXT, encoding="utf-8") as f:
            pkgs = [ln.split("#", 1)[0].strip() for ln in f]
        self.assertIn("gir1.2-gtk4layershell-1.0", pkgs)
        self.assertIn("libgtk4-layer-shell0", pkgs)

    def test_optional_import_handles_missing_module_without_crash(self):
        logged = []
        ns = _helpers.load_defs(
            "launcher.py", ["_optional_import"],
            extra={"importlib": __import__("importlib"),
                   "log_exception": lambda *a: logged.append(a)},
        )
        self.assertIsNone(ns["_optional_import"]("pth_nonexistent_optional_mod_xyz"))
        self.assertEqual(len(logged), 1)
        self.assertIsNotNone(ns["_optional_import"]("json"))

    def test_safe_mode_crash_counter_and_error_tail(self):
        import safe_mode
        with tempfile.TemporaryDirectory() as d:
            cf = os.path.join(d, "crashes")
            with open(cf, "w", encoding="utf-8") as f:
                f.write("3\n")
            self.assertTrue(safe_mode.reset_crash_count(cf))
            with open(cf, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), "0")

            el = os.path.join(d, "errors.log")
            with open(el, "w", encoding="utf-8") as f:
                f.write("sor1\nsor2\nsor3\n")
            self.assertEqual(safe_mode.read_error_tail(el, max_lines=2), "sor2\nsor3")
            self.assertIn("nem olvasható", safe_mode.read_error_tail(os.path.join(d, "missing.log")))

    def test_chromium_policy_and_flags_disable_session_restore_prompt(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            cfg_txt = f.read()
        with open(os.path.join(_helpers.SRC, "chromium_pwa.py"), encoding="utf-8") as f:
            pwa_txt = f.read()
        self.assertIn("pi5-touch-home-launcher.service", cfg_txt)
        self.assertIn("launcher-watchdog.sh", cfg_txt)
        self.assertIn("a csomagtelepítés sikertelen", cfg_txt)
        self.assertIn("--disable-features=SessionRestoreInfobar", cfg_txt)
        self.assertIn("--hide-crash-restore-bubble", cfg_txt)
        self.assertIn("chromium_pwa.py", cfg_txt)
        self.assertIn("session_restore_infobar_times_shown", pwa_txt)
        self.assertIn("RestoreOnStartup", cfg_txt)

        if os.path.isfile(PACK_CRX):
            with open(PACK_CRX, encoding="utf-8") as f:
                pack_txt = f.read()
            self.assertIn('"RestoreOnStartup": 5', pack_txt)

    def test_sync_webapps_collects_snap_desktop_and_fixes_icon(self):
        ns = _helpers.load_defs(
            "launcher.py",
            ["_find_webapp_png", "_atomic_write_if_changed", "sync_webapps"],
            extra={},
        )
        with tempfile.TemporaryDirectory() as d:
            home = d
            snap_desk = os.path.join(home, "snap", "chromium", "current", "Desktop")
            user_apps = os.path.join(home, ".local", "share", "applications")
            user_icons = os.path.join(home, ".local", "share", "icons", "hicolor")
            snap_icons = os.path.join(home, "snap", "chromium", "current", ".local", "share", "icons", "hicolor")
            os.makedirs(snap_desk)
            os.makedirs(os.path.join(user_icons, "512x512", "apps"))

            stem = "chrome-cinhimbnkkaeohfgghhklpknlkffjgod-Default"
            icon_png = os.path.join(user_icons, "512x512", "apps", f"{stem}.png")
            with open(icon_png, "wb") as f:
                f.write(b"PNG")
            desk_src = os.path.join(snap_desk, f"{stem}.desktop")
            with open(desk_src, "w", encoding="utf-8") as f:
                f.write(
                    "[Desktop Entry]\n"
                    "Name=YouTube Music\n"
                    "Exec=/snap/bin/chromium --profile-directory=Default --app-id=cinhimbnkkaeohfgghhklpknlkffjgod\n"
                    f"Icon=/home/u/snap/chromium/3611/.local/share/icons/hicolor/512x512/apps/{stem}.png\n"
                )

            ns["USER_APPS"] = user_apps
            ns["USER_ICONS"] = user_icons
            ns["SNAP_CHROMIUM_ICONS"] = snap_icons
            ns["SYNC_MARK"] = "X-Pi5TouchHome-Sync=true"
            ns["webapp_desktop_dirs"] = lambda: [os.path.join(home, "Desktop"), snap_desk]

            self.assertTrue(ns["sync_webapps"]())
            dst = os.path.join(user_apps, f"{stem}.desktop")
            self.assertTrue(os.path.isfile(dst))
            with open(dst, encoding="utf-8") as f:
                txt = f.read()
            self.assertIn(f"Icon={icon_png}", txt)
            self.assertIn("X-Pi5TouchHome-Sync=true", txt)
            # Második futás változás nélkül False
            self.assertFalse(ns["sync_webapps"]())
            # Forrás törlése után takarít
            os.remove(desk_src)
            self.assertTrue(ns["sync_webapps"]())
            self.assertFalse(os.path.exists(dst))


if __name__ == "__main__":
    unittest.main()
