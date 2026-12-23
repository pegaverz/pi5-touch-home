"""23. kör: képernyőkép és billentyűzet, a képernyőképek új helye, képkeret-mappa, Szemkímélő nélkül."""
import os
import tempfile
import unittest

import _helpers  # noqa: F401

import osk_proxy
import screenshot
import settings
import wallpaper
import waybar_nav


class TestKeyboardAfterPanel(unittest.TestCase):
    """A Gyorsbeállítások nem ablak: alatta az app marad aktív, a koppintások mégsem az appnak szólnak."""

    def gate(self, win="chromium:1"):
        g = osk_proxy.OskTapGate(gate_enabled=True)
        g.on_window_changed(win, now=0.0)
        return g

    def test_tile_tap_does_not_open_on_returning_focus(self):
        for win, android in (("chromium:1", False), ("Waydroid:1", True)):
            g = self.gate(win)
            g.on_touch_down(overlay=True)
            self.assertEqual(g.on_tap(now=10.0), "ignored_overlay")
            self.assertEqual(g.decide_open(now=10.2, is_android=android), (False, "overlay_focus_return"))
            # a mezőbe koppintás ezután is azonnal kihozza
            g.on_touch_down()
            self.assertEqual(g.on_tap(now=12.0), "reveal_suppressed")

    def test_field_tap_and_android_still_open(self):
        g = self.gate()
        g.on_touch_down()
        g.on_tap(now=10.0)
        self.assertEqual(g.decide_open(now=10.2), (True, "user_tap"))
        self.assertEqual(self.gate("Waydroid:1").decide_open(now=5.0, is_android=True), (True, "android"))

    def test_open_keyboard_comes_back_once(self):
        g = self.gate()
        g.on_touch_down()
        g.on_tap(now=10.0)
        g.decide_open(now=10.2)
        g.on_osk_closed(by_focus_loss=True, overlay_open=True)      # a panel elvette a fókuszt
        g.on_touch_down(overlay=True)
        g.on_tap(now=12.0)
        self.assertEqual(g.decide_open(now=12.2), (True, "overlay_return"))
        g.on_osk_closed(by_focus_loss=True)
        self.assertFalse(g.decide_open(now=14.0)[0])

    def test_return_is_forgotten_after_window_change_or_other_touch(self):
        for step in (lambda g: g.on_window_changed("other:2", now=11.0), lambda g: g.on_touch_down()):
            g = self.gate()
            g.on_osk_closed(by_focus_loss=True, overlay_open=True)
            step(g)
            self.assertFalse(g.decide_open(now=15.0)[0])

    def test_manual_button_beats_the_panel(self):
        g = self.gate()
        g.on_touch_down(overlay=True)
        g.on_tap(now=10.0)
        g.on_manual_toggle(is_shown=False, is_suppressed=False)
        self.assertEqual(g.decide_open(now=10.5), (True, "manual_btn"))

    def test_panel_and_toast_state_files(self):
        with tempfile.TemporaryDirectory() as d:
            p, t = os.path.join(d, "nav.json"), os.path.join(d, "toast")
            for kw, want in (({}, False), ({"qs_open": True}, True), ({"switcher_open": True}, True)):
                waybar_nav.write_launcher_state("home", path=p, notify=False, **kw)
                self.assertEqual(waybar_nav.overlay_open(p), want)
            self.assertFalse(waybar_nav.toast_took_touch(t))
            waybar_nav.note_toast_touch(t)
            self.assertTrue(waybar_nav.toast_took_touch(t))
            self.assertFalse(waybar_nav.toast_took_touch(t, now=os.stat(t).st_mtime + 5))


class TestScreenshotFolderMove(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.lib = t.name
        self.old = os.path.join(t.name, "Képernyőképek")
        self.new = os.path.join(t.name, "Képek", "Képernyőkép")

    def put(self, folder, name, data):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)

    def read(self, name):
        with open(os.path.join(self.new, name), "rb") as f:
            return f.read()

    def test_moves_without_overwrite_and_removes_empty_folder(self):
        self.put(self.old, "a.png", b"regi")
        self.put(self.old, "b.png", b"b")
        self.put(self.new, "a.png", b"uj")
        self.put(self.new, "a (2).png", b"masik")
        self.assertEqual(screenshot.migrate_old(self.lib), 2)
        self.assertEqual([self.read(n) for n in ("a.png", "a (2).png", "a (3).png", "b.png")],
                         [b"uj", b"masik", b"regi", b"b"])
        self.assertFalse(os.path.exists(self.old))
        self.assertEqual(screenshot.migrate_old(self.lib), 0)

    def test_folder_with_other_files_stays(self):
        self.put(self.old, "a.png", b"a")
        self.put(self.old, "jegyzet.txt", b"gazda")
        self.assertEqual(screenshot.migrate_old(self.lib), 1)
        self.assertEqual(os.listdir(self.old), ["jegyzet.txt"])

    def test_shots_are_not_offered_as_wallpaper(self):
        pics = os.path.join(self.lib, "Képek")
        self.put(self.new, "s.png", b"x")
        self.put(pics, "sajat.jpg", b"x")
        self.assertEqual([p["key"] for p in wallpaper.list_user_pictures(pics)], ["picture:sajat.jpg"])

    def test_library_subfolders(self):
        self.assertIn("Képek/Képernyőkép", settings.LIBRARY_SUBDIRS)
        self.assertNotIn("Képernyőképek", settings.LIBRARY_SUBDIRS)


if __name__ == "__main__":
    unittest.main()
