"""23. kör: képernyőkép és billentyűzet, a képernyőképek új helye, képkeret-mappa, Szemkímélő nélkül."""
import json
import os
import tempfile
import unittest
from unittest import mock

import _helpers

import display_brightness as db
import event_log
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
            # a mezőbe koppintás ezután is kihozza (ellenőrzés után)
            g.on_touch_down()
            self.assertEqual(g.on_tap(now=12.0), "pending_suppressed")
            self.assertEqual(g.resolve_pending_reveal(has_field=True, now=12.3), "reveal_suppressed")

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

    def test_reasons_reach_the_event_log(self):
        for reason in ("ignored_overlay", "overlay_focus_return", "overlay_return", "toast", "panel"):
            self.assertEqual(event_log.sanitize_data({"action": "block", "reason": reason}, cat="osk")["reason"], reason)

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


class Monitor:
    """DDC-s monitor: a kikapcsolást is túlélő R/G/B erősítésekkel."""

    def __init__(self, *gains):
        self.v = dict(zip(db.GAIN_CODES, gains, strict=True))
        self.writes = 0
        self.deaf = False

    def __call__(self, cmd, timeout=0):
        if cmd[1] == "getvcp":
            return 0, "".join(f"VCP {c} C {self.v[c]} 100\n" for c in cmd[2:5]), ""
        self.writes += 1
        if not self.deaf:
            self.v.update(zip(cmd[2::2], (int(x) for x in cmd[3::2]), strict=True))
        return 0, "", ""

    @property
    def gains(self):
        return tuple(self.v[c] for c in db.GAIN_CODES)


class TestNightLightRemoved(unittest.TestCase):
    """A kivett Szemkímélő után a monitor egyszer visszakapja az eredeti színeit."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.gains = os.path.join(t.name, "ddc-gains.json")
        self.cfg = os.path.join(t.name, "settings.json")
        self.errors = []
        for obj, name, val in ((db, "GAINS_FILE", self.gains), (db, "_log_brightness_error", self.errors.append)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.save(self.cfg, {"display": {"theme": "dark", "brightness": 70, "night_light": True,
                                         "night_light_kelvin": 3400}})

    def save(self, path, obj):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def test_colours_come_back_once_then_the_setting_goes(self):
        self.save(self.gains, {"original": [50, 48, 52]})
        mon = Monitor(50, 38, 27)
        cfg = settings.load(self.cfg)
        self.assertFalse(db.forget_night_light(cfg, self.cfg), "előbb a színek, csak utána a beállítás")
        self.assertTrue(db.restore_monitor(mon))
        self.assertEqual(mon.gains, (50, 48, 52))
        self.assertFalse(os.path.exists(self.gains))
        self.assertTrue(db.forget_night_light(cfg, self.cfg))
        with open(self.cfg, encoding="utf-8") as f:
            disp = json.load(f)["display"]
        self.assertFalse([k for k in disp if "night" in k])
        self.assertEqual((disp["theme"], disp["brightness"]), ("dark", 70))
        self.assertTrue(db.restore_monitor(mon))
        self.assertFalse(db.forget_night_light(cfg, self.cfg))
        self.assertEqual(mon.writes, 1, "másodszorra már nem nyúl a monitorhoz")

    def test_never_used_monitor_is_untouched(self):
        mon = Monitor(40, 41, 42)
        self.assertTrue(db.restore_monitor(mon))
        self.assertEqual((mon.gains, mon.writes), ((40, 41, 42), 0))

    def test_deaf_monitor_keeps_the_original_for_the_next_start(self):
        self.save(self.gains, {"original": [50, 48, 52]})
        mon = Monitor(50, 38, 27)
        mon.deaf = True
        self.assertFalse(db.restore_monitor(mon))
        self.assertTrue(self.errors)
        self.assertEqual(db.load_saved_gains(), (50, 48, 52))
        self.assertFalse(db.forget_night_light(settings.load(self.cfg), self.cfg))

    def test_damaged_record_is_dropped(self):
        for bad in ([], {"original": [1, 2]}, {"original": [0, 5, 5]}, {"original": ["5", 5, 5]}):
            self.save(self.gains, bad)
            mon = Monitor(50, 50, 50)
            self.assertTrue(db.restore_monitor(mon))
            self.assertEqual(mon.writes, 0)
            self.assertFalse(os.path.exists(self.gains))

    def test_launcher_start_restores_before_reading_the_brightness(self):
        order = []
        with mock.patch.dict(os.environ), \
                mock.patch.object(db, "restore_monitor", lambda: order.append("szin")), \
                mock.patch.object(db, "find_backlight_dir", return_value=None), \
                mock.patch.object(db, "detect_ddc", side_effect=lambda: order.append("ddc") or True), \
                mock.patch.object(db, "read_ddc_brightness", return_value=80):
            os.environ.pop("PTH_TEST", None)
            db.BrightnessController(settings.defaults(), defer_detect=True)._probe_hardware()
        self.assertEqual(order, ["szin", "ddc"])

    def test_no_trace_on_the_surface(self):
        for name in ("quick_settings.py", "settings_frame.py", "settings.py", "launcher.py"):
            with open(os.path.join(_helpers.SRC, name), encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn("Szemkímélő", src)
            self.assertNotIn("night_light", src)


if __name__ == "__main__":
    unittest.main()
