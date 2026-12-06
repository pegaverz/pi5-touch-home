"""app_filter, GNOME-opcionális viselkedés, squeekboard kiosztás és Android .desktop láthatóság tesztjei."""
import os
import tempfile
import unittest

import _helpers
import android
import app_filter
import settings


class TestAppFilter(unittest.TestCase):
    def test_firefox_and_system_tools_hidden(self):
        hidden_ids = [
            "firefox.desktop",
            "firefox_firefox.desktop",
            "org.mozilla.firefox.desktop",
            "pi5-touch-home-return.desktop",
            "org.gnome.font-viewer.desktop",
            "org.freedesktop.IBus.Setup.desktop",
            "ibus-setup-table.desktop",
            "org.gnome.seahorse.Application.desktop",
            "org.gnome.Characters.desktop",
            "org.gnome.Sysprof.desktop",
            "info.desktop",
            "org.gnome.Logs.desktop",
            "update-manager.desktop",
            "org.gnome.DiskUtility.desktop",
            "nm-connection-editor.desktop",
            "htop.desktop",
            "python3.14.desktop",
            "Waydroid.desktop",
            "waydroid.app.install.desktop",
            "waydroid.market.desktop",
        ]
        for did in hidden_ids:
            with self.subTest(did=did):
                self.assertTrue(
                    app_filter.is_hidden_app(did, categories="Utility;", filename=f"/usr/share/applications/{did}"),
                    f"{did} rejtett kell legyen",
                )

    def test_system_category_filter_only_non_user(self):
        self.assertTrue(
            app_filter.is_hidden_app(
                "custom-tool.desktop",
                categories="System;Settings;",
                filename="/usr/share/applications/custom-tool.desktop",
            )
        )
        self.assertFalse(
            app_filter.is_hidden_app(
                "chromium_chromium.desktop",
                categories="Network;WebBrowser;",
                filename="/var/lib/snapd/desktop/applications/chromium_chromium.desktop",
            )
        )
        self.assertFalse(
            app_filter.is_hidden_app(
                "custom-app.desktop",
                categories="Utility;",
                filename="/home/u/.local/share/applications/custom-app.desktop",
            )
        )

    def test_android_apps_visibility_and_keep_enabled(self):
        cfg = {"android": {"keep_enabled_apps": ["com.android.deskclock"]}}
        for core in ("com.android.vending", "com.android.settings", "com.android.documentsui"):
            self.assertFalse(
                app_filter.is_hidden_app(f"waydroid.{core}.desktop", should_show=False, cfg=cfg),
                f"{core} maradjon látható még NoDisplay=true mellett is",
            )
        self.assertTrue(
            app_filter.is_hidden_app("waydroid.com.android.calculator2.desktop", should_show=True, cfg=cfg)
        )
        self.assertTrue(
            app_filter.is_hidden_app("waydroid.com.android.gallery3d.desktop", should_show=True, cfg=cfg)
        )
        self.assertTrue(
            app_filter.is_hidden_app("waydroid.com.google.android.googlequicksearchbox.desktop", should_show=True, cfg=cfg)
        )
        self.assertFalse(
            app_filter.is_hidden_app("waydroid.com.android.deskclock.desktop", should_show=False, cfg=cfg)
        )
        self.assertFalse(
            app_filter.is_hidden_app("waydroid.com.xiaomi.smarthome.desktop", should_show=True, cfg=cfg)
        )


class TestAndroidDesktopSync(unittest.TestCase):
    def test_sync_desktop_visibility(self):
        with tempfile.TemporaryDirectory() as home:
            apps = os.path.join(home, ".local/share/applications")
            os.makedirs(apps, exist_ok=True)
            sf = os.path.join(home, "settings.json")
            with open(sf, "w", encoding="utf-8") as f:
                f.write('{"android": {"keep_enabled_apps": ["com.android.deskclock"]}}')

            # Core appok NoDisplay=true-val jönnek a Waydroid user_manager.py-tól -> legyen false
            for pkg in ("com.android.settings", "com.android.documentsui"):
                with open(os.path.join(apps, f"waydroid.{pkg}.desktop"), "w", encoding="utf-8") as f:
                    f.write(f"[Desktop Entry]\nType=Application\nName={pkg}\nNoDisplay=true\n")

            # Letiltott appnál nincs NoDisplay -> kerüljön rá NoDisplay=true
            with open(os.path.join(apps, "waydroid.com.android.calculator2.desktop"), "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\nType=Application\nName=Calculator\n")

            # Visszakapcsolt app -> NoDisplay=false
            with open(os.path.join(apps, "waydroid.com.android.deskclock.desktop"), "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\nType=Application\nName=Clock\nNoDisplay=true\n")

            changed = android.sync_desktop_visibility(home_dir=home, settings_path=sf)
            self.assertEqual(changed, 4)
            self.assertEqual(android.sync_desktop_visibility(home_dir=home, settings_path=sf), 0)

            self.assertIn("NoDisplay=false\n", open(os.path.join(apps, "waydroid.com.android.settings.desktop")).read())
            self.assertIn("NoDisplay=false\n", open(os.path.join(apps, "waydroid.com.android.documentsui.desktop")).read())
            self.assertIn("NoDisplay=true\n", open(os.path.join(apps, "waydroid.com.android.calculator2.desktop")).read())
            self.assertIn("NoDisplay=false\n", open(os.path.join(apps, "waydroid.com.android.deskclock.desktop")).read())


class TestNoGnomeAndFirstRun(unittest.TestCase):
    def test_has_gnome_desktop_env_override(self):
        old = os.environ.get("PTH_WITH_DESKTOP")
        try:
            os.environ["PTH_WITH_DESKTOP"] = "0"
            self.assertFalse(settings.has_gnome_desktop())
            os.environ["PTH_WITH_DESKTOP"] = "1"
            self.assertTrue(settings.has_gnome_desktop())
        finally:
            if old is None:
                os.environ.pop("PTH_WITH_DESKTOP", None)
            else:
                os.environ["PTH_WITH_DESKTOP"] = old

    def test_first_run_no_duplicate_timezone_button(self):
        src = open(os.path.join(_helpers.SRC, "first_run.py"), encoding="utf-8").read()
        self.assertNotIn("Időzóna városa (offline)", src)
        self.assertNotIn('set_label(f"Időzóna: {tz}")', src)

    def test_packages_no_default_gnome(self):
        pkg_file = os.path.join(_helpers.REPO, "packages.txt")
        if not os.path.isfile(pkg_file):
            pkg_file = os.path.join(os.path.dirname(_helpers.SRC), "packages.txt")
        pkgs = [
            ln.split("#", 1)[0].strip()
            for ln in open(pkg_file, encoding="utf-8")
            if ln.split("#", 1)[0].strip()
        ]
        self.assertNotIn("ubuntu-desktop-minimal", pkgs)
        for req in ("labwc", "greetd", "squeekboard", "dconf-gsettings-backend",
                    "gsettings-desktop-schemas", "xdg-desktop-portal", "xdg-desktop-portal-gtk",
                    "gnome-keyring", "gvfs", "polkitd"):
            self.assertIn(req, pkgs)


if __name__ == "__main__":
    unittest.main()
