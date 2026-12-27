"""C2 egységtesztek: alap csempék (Xiaomi nélkül, Android YouTube) és Android-csempe állapotok."""
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android
import settings


def _load_tiles_module():
    """Betölti a valódi src/tiles.py modult minimális GTK stubokkal (GTK nélkül is fut)."""
    fake_gi = types.ModuleType("gi")
    fake_gi.require_version = lambda *_a, **_kw: None
    fake_repo = types.ModuleType("gi.repository")
    for mod_name in ("Gdk", "GdkPixbuf", "Gio", "GLib", "Gtk", "Pango"):
        setattr(fake_repo, mod_name, types.SimpleNamespace())
    fake_ds = types.ModuleType("ds")
    fake_app_icons = types.ModuleType("app_icons")
    fake_app_icons.MIN_RASTER_PX = 48
    stubs = {
        "gi": fake_gi,
        "gi.repository": fake_repo,
        "ds": fake_ds,
        "app_icons": fake_app_icons,
        "dock": types.ModuleType("dock"),
    }
    tiles_path = os.path.join(_helpers.SRC, "tiles.py")
    spec = importlib.util.spec_from_file_location("_tiles_under_test", tiles_path)
    mod = importlib.util.module_from_spec(spec)
    saved = {k: sys.modules.get(k) for k in stubs}
    try:
        sys.modules.update(stubs)
        spec.loader.exec_module(mod)
        return mod
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


class TestC2DefaultTiles(unittest.TestCase):
    def test_defaults_remove_xiaomi_and_use_android_youtube(self):
        tiles = settings.DEFAULT_TILES
        ids = [t["id"] for t in tiles]
        self.assertNotIn("xiaomi", ids)
        yt = next(t for t in tiles if t["id"] == "youtube")
        self.assertEqual(yt["type"], "android")
        self.assertEqual(yt["package"], "com.google.android.youtube")
        self.assertTrue(yt["enabled"])

    def test_fresh_empty_settings_load_android_youtube(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "settings.json")
            cfg = settings.load(cfg_path)
            yt = next(t for t in cfg["tiles"] if t["id"] == "youtube")
            self.assertEqual(yt["type"], "android")
            self.assertEqual(yt["package"], "com.google.android.youtube")
            self.assertNotIn("url", yt)
            self.assertTrue(yt["enabled"])

    def test_android_tile_click_notifications_and_actions(self):
        tiles_mod = _load_tiles_module()

        class _FakeApp:
            def __init__(self):
                self.toasts = []
                self.settings_opened = []
                self.store_calls = []
                self.app_calls = []

            def show_toast(self, msg, icon_name=None):
                self.toasts.append((msg, icon_name))

            def open_settings(self, path):
                self.settings_opened.append(path)

            def launch_android_store(self, pkg, title=None, btn=None):
                self.store_calls.append((pkg, title, btn))

            def launch_android_app(self, pkg, title=None, source=None, btn=None, origin=None):
                self.app_calls.append((pkg, title, source, btn))

        def invoke(av_state, pkg="com.google.android.youtube", name="YouTube"):
            mgr = tiles_mod.TilesManager.__new__(tiles_mod.TilesManager)
            mgr.app = _FakeApp()
            btn = object()
            with mock.patch.object(tiles_mod.pth_android, "tile_availability", return_value=(av_state, "")):
                mgr._handle_android_tile_click(btn, pkg, name)
            return mgr.app, btn

        # 1. Nincs fent az app: YouTube névvel
        app, btn = invoke("missing_app", "com.google.android.youtube", "YouTube")
        self.assertEqual(app.toasts, [("A YouTube nincs telepítve, megnyitom a Play Áruházat", "android")])
        self.assertEqual(app.store_calls, [("com.google.android.youtube", "YouTube", btn)])
        self.assertEqual(app.settings_opened, [])
        self.assertEqual(app.app_calls, [])

        # 1b. Másik Android-csempe neve szerepeljen
        app, btn = invoke("missing_app", "com.spotify.music", "Spotify")
        self.assertEqual(app.toasts, [("A Spotify nincs telepítve, megnyitom a Play Áruházat", "android")])
        self.assertEqual(app.store_calls, [("com.spotify.music", "Spotify", btn)])

        # 2. Nincs Android
        app, _btn = invoke("not_installed", "com.google.android.youtube", "YouTube")
        self.assertEqual(app.toasts, [("Ehhez előbb telepíteni kell az Androidot", "android")])
        self.assertEqual(app.settings_opened, ["android"])
        self.assertEqual(app.store_calls, [])
        self.assertEqual(app.app_calls, [])

        # 3. Az Android még készül
        app, _btn = invoke("initializing", "com.google.android.youtube", "YouTube")
        self.assertEqual(app.toasts, [("Az Android még készül", "android")])
        self.assertEqual(app.settings_opened, ["android"])
        self.assertEqual(app.store_calls, [])
        self.assertEqual(app.app_calls, [])

        # 4. Telepített app: nincs értesítés, változatlan indítás
        app, btn = invoke("ready", "com.google.android.youtube", "YouTube")
        self.assertEqual(app.toasts, [])
        self.assertEqual(app.app_calls, [("com.google.android.youtube", "YouTube", "home", btn)])
        self.assertEqual(app.settings_opened, [])
        self.assertEqual(app.store_calls, [])

    def test_existing_user_tiles_not_overwritten(self):
        custom = {
            "setup_done": True,
            "tiles": [
                {"id": "xiaomi", "name": "Xiaomi", "type": "android",
                 "package": "com.xiaomi.smarthome", "enabled": True},
                {"id": "youtube", "name": "YouTube", "type": "webapp",
                 "url": "https://www.youtube.com", "enabled": True},
            ],
        }
        merged = settings._merge(settings.defaults(), custom)
        self.assertEqual(len(merged["tiles"]), 2)
        self.assertEqual(merged["tiles"][0]["id"], "xiaomi")
        self.assertEqual(merged["tiles"][1]["type"], "webapp")

    def test_tile_availability_states(self):
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.object(android, "is_deleting", return_value=False), \
                 mock.patch.object(android, "is_initializing", return_value=True), \
                 mock.patch.object(android, "is_installed", return_value=False):
                self.assertEqual(
                    android.tile_availability("com.google.android.youtube", home_dir=home),
                    ("initializing", "Android készül…"),
                )
            with mock.patch.object(android, "is_deleting", return_value=False), \
                 mock.patch.object(android, "is_initializing", return_value=False), \
                 mock.patch.object(android, "is_installed", return_value=False):
                self.assertEqual(
                    android.tile_availability("com.google.android.youtube", home_dir=home),
                    ("not_installed", "Nincs Android"),
                )
            with mock.patch.object(android, "is_deleting", return_value=False), \
                 mock.patch.object(android, "is_initializing", return_value=False), \
                 mock.patch.object(android, "is_installed", return_value=True):
                self.assertEqual(
                    android.tile_availability("com.google.android.youtube", home_dir=home),
                    ("missing_app", "Nincs telepítve"),
                )
                self.assertEqual(
                    android.tile_availability("com.android.vending", home_dir=home),
                    ("ready", ""),
                )
                apps_dir = os.path.join(home, ".local", "share", "applications")
                os.makedirs(apps_dir, exist_ok=True)
                with open(os.path.join(apps_dir, "waydroid.com.google.android.youtube.desktop"), "w") as f:
                    f.write("[Desktop Entry]\nName=YouTube\n")
                self.assertEqual(
                    android.tile_availability("com.google.android.youtube", home_dir=home),
                    ("ready", ""),
                )


if __name__ == "__main__":
    unittest.main()
