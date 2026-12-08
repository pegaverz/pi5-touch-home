"""app_filter, GNOME-opcionális viselkedés, squeekboard kiosztás és Android .desktop láthatóság tesztjei."""
import os
import tempfile
import unittest

import _helpers
import android
import app_filter
import display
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

    def test_standalone_gtk_apps_not_hidden(self):
        cases = [
            ("org.gnome.Nautilus.desktop", "GNOME;GTK;Utility;Core;FileManager;"),
            ("org.gnome.Loupe.desktop", "GNOME;GTK;Graphics;2DGraphics;RasterGraphics;Viewer;"),
            ("org.gnome.eog.desktop", "GNOME;GTK;Graphics;2DGraphics;RasterGraphics;Viewer;"),
            ("org.gnome.Papers.desktop", "GNOME;GTK;Office;Viewer;Graphics;2DGraphics;VectorGraphics;"),
            ("org.gnome.Evince.desktop", "GNOME;GTK;Office;Viewer;Graphics;2DGraphics;VectorGraphics;"),
            ("org.gnome.TextEditor.desktop", "GNOME;GTK;Utility;TextEditor;"),
            ("org.gnome.Calculator.desktop", "GNOME;GTK;Utility;Calculator;"),
            ("org.gnome.Console.desktop", "System;TerminalEmulator;Utility;GTK;GNOME;"),
            ("mpv.desktop", "AudioVideo;Audio;Video;Player;TV;"),
        ]
        for did, cats in cases:
            with self.subTest(did=did):
                self.assertFalse(
                    app_filter.is_hidden_app(
                        did,
                        categories=cats,
                        filename=f"/usr/share/applications/{did}",
                        should_show=True,
                    ),
                    f"{did} ({cats}) nem szűrhető ki",
                )
        # Belső/segéd bejegyzések továbbra is rejtve maradnak
        self.assertTrue(
            app_filter.is_hidden_app(
                "org.gnome.Papers-previewer.desktop",
                categories="GNOME;GTK;Office;Viewer;Graphics;",
                filename="/usr/share/applications/org.gnome.Papers-previewer.desktop",
                should_show=False,
            )
        )
        self.assertTrue(
            app_filter.is_hidden_app(
                "nautilus-autorun-software.desktop",
                categories="Utility;",
                filename="/usr/share/applications/nautilus-autorun-software.desktop",
                should_show=False,
            )
        )

    def test_android_apps_visibility_and_keep_enabled(self):
        cfg = {"android": {"keep_enabled_apps": ["com.android.deskclock"]}}
        for core in ("com.android.vending", "com.android.settings"):
            self.assertFalse(
                app_filter.is_hidden_app(f"waydroid.{core}.desktop", should_show=False, cfg=cfg),
                f"{core} maradjon látható még NoDisplay=true mellett is",
            )
        # Az Android Files (com.android.documentsui) rejtve marad az Összes appból, de nincs letiltva
        self.assertTrue(
            app_filter.is_hidden_app("waydroid.com.android.documentsui.desktop", should_show=True, cfg=cfg)
        )
        self.assertNotIn("com.android.documentsui", android.DEFAULT_DISABLED_MAP)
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
            with open(os.path.join(apps, "waydroid.com.android.settings.desktop"), "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\nType=Application\nName=Settings\nNoDisplay=true\n")

            # Android Files (documentsui) -> rejtve (NoDisplay=true)
            with open(os.path.join(apps, "waydroid.com.android.documentsui.desktop"), "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\nType=Application\nName=Files\nNoDisplay=false\n")

            # Letiltott appnál nincs NoDisplay -> kerüljön rá NoDisplay=true
            with open(os.path.join(apps, "waydroid.com.android.calculator2.desktop"), "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\nType=Application\nName=Calculator\n")

            # Visszakapcsolt app -> NoDisplay=false
            with open(os.path.join(apps, "waydroid.com.android.deskclock.desktop"), "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\nType=Application\nName=Clock\nNoDisplay=true\n")

            changed = android.sync_desktop_visibility(home_dir=home, settings_path=sf)
            self.assertEqual(changed, 4)
            self.assertEqual(android.sync_desktop_visibility(home_dir=home, settings_path=sf), 0)

            with open(os.path.join(apps, "waydroid.com.android.settings.desktop"), encoding="utf-8") as f:
                self.assertIn("NoDisplay=false\n", f.read())
            with open(os.path.join(apps, "waydroid.com.android.documentsui.desktop"), encoding="utf-8") as f:
                self.assertIn("NoDisplay=true\n", f.read())
            with open(os.path.join(apps, "waydroid.com.android.calculator2.desktop"), encoding="utf-8") as f:
                self.assertIn("NoDisplay=true\n", f.read())
            with open(os.path.join(apps, "waydroid.com.android.deskclock.desktop"), encoding="utf-8") as f:
                self.assertIn("NoDisplay=false\n", f.read())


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
        with open(pkg_file, encoding="utf-8") as f:
            pkgs = [
                ln.split("#", 1)[0].strip()
                for ln in f
                if ln.split("#", 1)[0].strip()
            ]
        for forbidden in ("ubuntu-desktop-minimal", "gnome-shell", "gdm3", "firefox"):
            self.assertNotIn(forbidden, pkgs)
        for req in ("labwc", "greetd", "squeekboard", "dconf-gsettings-backend",
                    "gsettings-desktop-schemas", "xdg-desktop-portal", "xdg-desktop-portal-gtk",
                    "gnome-keyring", "gvfs", "gvfs-backends", "polkitd",
                    "nautilus", "loupe", "papers", "gnome-text-editor",
                    "gnome-calculator", "gnome-console", "mpv"):
            self.assertIn(req, pkgs)


class TestDefaultDisplayResolution(unittest.TestCase):
    def test_fresh_default_is_720p_and_preserves_existing(self):
        with tempfile.TemporaryDirectory() as home:
            old_home = display.HOME
            old_cfg = display.CFG_DIR
            old_state = display.STATE
            old_env = display.ENV_FILE
            old_chrome = display.CHROME_INIT
            try:
                display.HOME = home
                display.CFG_DIR = os.path.join(home, ".config/pi5-touch-home")
                display.STATE = os.path.join(display.CFG_DIR, "display.json")
                display.ENV_FILE = os.path.join(display.CFG_DIR, "display.env")
                display.CHROME_INIT = os.path.join(home, ".chromium-browser.init")

                # Friss telepítés (nincs display.json): 1280x720 az alap
                st = display.state()
                self.assertEqual(st["mode"], "1280x720")
                self.assertEqual(display.ui_scale(1280, st["scale_factor"]), 0.6667)
                # Android DPI friss 1280x720-ra: a 44 dp-s fejléccel 617 px kliensmagasság →
                # 164 dpi (>= 600 dp; a v0.3 előtti 54 px-es fejléccel 607 px / 161 dpi volt)
                self.assertEqual(android.recommended_density(home), 164)

                # Meglévő 1920x1080 beállítás megmarad
                display.save(display.STATE, {"mode": "1920x1080", "scale_factor": 1.0})
                st2 = display.state()
                self.assertEqual(st2["mode"], "1920x1080")
                self.assertEqual(android.recommended_density(home), 246)  # 926 px kliens (66 px fejléc)
            finally:
                display.HOME = old_home
                display.CFG_DIR = old_cfg
                display.STATE = old_state
                display.ENV_FILE = old_env
                display.CHROME_INIT = old_chrome


if __name__ == "__main__":
    unittest.main()
