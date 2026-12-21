"""C2 egységtesztek: alap csempék (Xiaomi nélkül, Android YouTube) és Android-csempe állapotok."""
import os
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android
import settings


class TestC2DefaultTiles(unittest.TestCase):
    def test_defaults_remove_xiaomi_and_use_android_youtube(self):
        tiles = settings.DEFAULT_TILES
        ids = [t["id"] for t in tiles]
        self.assertNotIn("xiaomi", ids)
        yt = next(t for t in tiles if t["id"] == "youtube")
        self.assertEqual(yt["type"], "android")
        self.assertEqual(yt["package"], "com.google.android.youtube")
        self.assertTrue(yt["enabled"])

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
