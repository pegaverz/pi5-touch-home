"""Gyorsbeállítások központ, fényerő/esti fény, MPRIS, toast és design tokenek unit tesztjei."""
import os
import tempfile
import unittest
from pathlib import Path

import _helpers  # noqa: F401
import audio
import datetime
import design
import display_brightness as dbright
import mpris
import power_menu
import quick_settings as qs
import settings


class TestQuickSettingsPure(unittest.TestCase):
    def test_media_line_and_cover(self):
        import tempfile

        import mpris
        props = {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "Szám", "mpris:artUrl": "file:///x.png"}}
        self.assertEqual(mpris.parse_mpris_snapshot("org.mpris.MediaPlayer2.x", "", props)["art"], "file:///x.png")
        for bad in ("", "http://example.org/a.png", "file:///nincs/ilyen.png", "nem cím"):
            self.assertIsNone(mpris.load_cover(bad, 8))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "borító kép.png")
            path.write_bytes(b"nem kep")
            self.assertIsNone(mpris.load_cover(path.as_uri(), 8))
            try:
                from PIL import Image
            except ImportError:
                return
            Image.new("RGBA", (40, 20), (255, 0, 0, 255)).save(path)
            self.assertEqual(mpris.load_cover(path.as_uri(), 8), b"\xff\0\0" * 64)

    def test_panel_helpers(self):
        self.assertEqual(qs.panel_halign_for_nav("left"), "end")
        self.assertEqual(qs.panel_halign_for_nav("center"), "end")
        self.assertEqual(qs.panel_halign_for_nav("right"), "start")
        self.assertEqual(qs.wifi_tile_subtitle(False, "Otthon"), "Kikapcsolva")
        self.assertEqual(qs.wifi_tile_subtitle(True, "KonyhaWiFi", 85), "KonyhaWiFi")
        self.assertEqual(qs.wifi_tile_subtitle(True, None, 0), "Nincs hálózat")
        self.assertEqual(qs.bt_tile_subtitle(False, "Hangszóró"), "Kikapcsolva")
        self.assertEqual(qs.bt_tile_subtitle(True, "Nincs csatlakoztatva"), "Bekapcsolva")
        self.assertEqual(qs.bt_tile_subtitle(True, "Hangszóró"), "Hangszóró")
        self.assertEqual(qs.media_subtitle("Előadó", "Spotify"), "Előadó · Spotify")
        self.assertEqual(qs.format_panel_date(datetime.datetime(2026, 12, 27)), "vasárnap, december 27.")

    def test_css_and_waybar_assets(self):
        css = design.build_css(2 / 3)
        for token in (".ds-qs-panel", ".ds-qs-tile", ".ds-qs-media", ".ds-qs-round",
                      ".ds-qs-power-pop", ".ds-qs-dot", ".ds-toast-pill"):
            self.assertIn(token, css)
        self.assertEqual(css.count("{"), css.count("}"))
        wcss = design.build_waybar_css(2 / 3, "dark")
        self.assertIn("#custom-quick.active", wcss)
        names = {spec[0] for spec in design.waybar_icon_specs("light")}
        self.assertIn("nav_quick_active.svg", names)
        for icon in ("qs_chevron.svg", "update.svg"):
            self.assertTrue((Path(design.__file__).parent / "icons" / icon).is_file(), icon)

    def test_audio_bt_filter_and_choices(self):
        speaker_info = "Name: Hangszóró\nIcon: audio-card\nConnected: yes\nUUID: Audio Sink (0000110b-0000-1000-8000-00805f9b34fb)\n"
        headset_info = "Name: Fejhallgató\nIcon: audio-headset\nConnected: no\n"
        kb_info = "Name: Billentyűzet\nIcon: input-keyboard\nUUID: Human Interface Device (00001124-0000-1000-8000-00805f9b34fb)\n"
        mouse_info = "Name: Egér\nIcon: input-mouse\nUUID: HID over GATT (00001812-0000-1000-8000-00805f9b34fb)\n"
        self.assertTrue(audio.is_bt_audio_info(speaker_info))
        self.assertTrue(audio.is_bt_audio_info(headset_info))
        self.assertFalse(audio.is_bt_audio_info(kb_info))
        self.assertFalse(audio.is_bt_audio_info(mouse_info))
        self.assertFalse(audio.is_bt_audio_info(""))
        self.assertTrue(audio.mac_in_sink("AA:BB:CC:11:22:33", "bluez_output.AA_BB_CC_11_22_33.1"))
        self.assertFalse(audio.mac_in_sink("AA:BB:CC:11:22:44", "bluez_output.AA_BB_CC_11_22_33.1"))
        choices = audio.get_output_choices(
            state={"active_kind": "bt", "hdmi_sink": "hdmi0", "bt_sink": "bluez_output.AA_BB.1", "bt_mac": "AA:BB"},
            bt_devices=[{"mac": "AA:BB", "name": "Egy", "connected": True},
                        {"mac": "CC:DD", "name": "Kettő", "connected": False}],
        )
        self.assertEqual([d["active"] for d in choices["bt_devices"]], [True, False])

    def test_theme_toggle_and_power_actions(self):
        cfg = settings.defaults()
        cfg["display"]["theme"] = "light"
        self.assertEqual(design.effective_theme_after_toggle(cfg), "dark")
        cfg["display"]["theme"] = "dark"
        self.assertEqual(design.effective_theme_after_toggle(cfg), "light")
        cfg["display"]["theme"] = "auto"
        self.assertEqual(design.effective_theme_after_toggle(cfg, demo="dark"), "light")
        self.assertEqual(design.effective_theme_after_toggle(cfg, demo="light"), "dark")

        calls = []
        dims = []
        timers = []
        app = type("App", (), {
            "timer_end": None, "android": "running", "brightness_ctl": None,
            "do_poweroff": lambda _s: calls.append("poweroff"),
            "do_reboot": lambda _s: calls.append("reboot"),
            "_android_start": lambda _s: calls.append("android_start"),
            "_android_stop": lambda _s: calls.append("android_stop"),
        })()
        pa = power_menu.PowerActions(
            app,
            on_dim=dims.append,
            on_done=lambda k: calls.append(("done", k)),
            timeout_add_s=lambda _s, cb: (timers.append(cb), len(timers))[1],
            source_remove=lambda _i: None,
            idle_add=lambda fn: fn(),
            status_fn=lambda: "running",
        )
        pa.prepare(lambda: True)
        self.assertEqual(pa.label_for("android"), "Android leállítása")
        self.assertTrue(pa.sensitive_for("poweroff"))
        pa.click("poweroff")
        self.assertEqual(calls, [])
        self.assertIn("biztos?", pa.label_for("poweroff"))
        pa.click("poweroff")
        self.assertEqual(calls, [("done", True), "poweroff"])
        # Futó időzítőnél tiltott
        app.timer_end = 9999999999
        pa.prepare(lambda: True)
        self.assertFalse(pa.sensitive_for("poweroff"))
        self.assertFalse(pa.sensitive_for("reboot"))
        self.assertIn("időzítő", pa.note())
        pa.click("poweroff")
        self.assertEqual(len(calls), 2)


class TestBrightness(unittest.TestCase):
    def test_gamma_or_hardware_dims_never_both(self):
        # Támogatás nélküli kijelzőnél (None) nincs szoftveres előtét és nincs változtatás
        self.assertEqual(dbright.brightness_factors(45, None), {"gamma": 1.0, "hw_pct": 100})
        self.assertEqual(dbright.method_label(None), dbright.METHOD_UNSUPPORTED)
        self.assertAlmostEqual(dbright.brightness_factors(50, "gamma")["gamma"], 0.6)
        for m in ("backlight", "ddc"):
            self.assertEqual(dbright.brightness_factors(50, m)["gamma"], 1.0)

    def test_unsupported_resets_saved_software_brightness(self):
        with tempfile.TemporaryDirectory() as d:
            sf = os.path.join(d, "settings.json")
            orig_sp = settings.settings_path
            try:
                settings.settings_path = lambda path=None: path or sf
                cfg = settings.defaults()
                cfg["display"]["brightness"] = 45
                settings.save(cfg, sf)
                orig_bl = dbright.find_backlight_dir
                orig_ddc = dbright.detect_ddc
                orig_env = os.environ.get("PTH_TEST")
                try:
                    os.environ["PTH_TEST"] = "1"
                    dbright.find_backlight_dir = lambda *a, **kw: None
                    dbright.detect_ddc = lambda *a, **kw: False
                    ctl = dbright.BrightnessController(cfg, persist_reset=True)
                finally:
                    dbright.find_backlight_dir = orig_bl
                    dbright.detect_ddc = orig_ddc
                    if orig_env is None:
                        os.environ.pop("PTH_TEST", None)
                    else:
                        os.environ["PTH_TEST"] = orig_env
                self.assertIsNone(ctl.method)
                self.assertFalse(ctl.supports_brightness())
                self.assertEqual(ctl.brightness, 100)
                reloaded = settings.load(sf)
                self.assertEqual(reloaded["display"]["brightness"], 100)
            finally:
                settings.settings_path = orig_sp

    def test_backlight_detection(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(dbright.find_backlight_dir(d))
            bl = os.path.join(d, "intel_backlight")
            os.makedirs(bl)
            open(os.path.join(bl, "brightness"), "w").write("100\n")
            open(os.path.join(bl, "max_brightness"), "w").write("255\n")
            self.assertEqual(dbright.find_backlight_dir(d), bl)

    def test_settings_display_brightness_validation(self):
        with tempfile.TemporaryDirectory() as d:
            sf = os.path.join(d, "settings.json")
            open(sf, "w").write('{"display": {"brightness": 140}}')
            loaded = settings.load(sf)
            self.assertEqual(loaded["display"]["brightness"], 100)

    def test_ui_to_hw_pct_maps_0_to_5_and_100_to_100(self):
        self.assertEqual(dbright.ui_to_hw_pct(0), 5)
        self.assertEqual(dbright.ui_to_hw_pct(-10), 5)
        self.assertEqual(dbright.ui_to_hw_pct(100), 100)
        self.assertEqual(dbright.ui_to_hw_pct(120), 100)
        self.assertEqual(dbright.ui_to_hw_pct(50), 52)
        vals = [dbright.ui_to_hw_pct(i) for i in range(0, 101, 5)]
        self.assertEqual(vals[0], 5)
        self.assertEqual(vals[-1], 100)
        self.assertEqual(vals, sorted(vals))
        self.assertEqual(dbright.hw_to_ui_pct(0), 0)
        self.assertEqual(dbright.hw_to_ui_pct(5), 0)
        self.assertEqual(dbright.hw_to_ui_pct(100), 100)
        for m in ("ddc", "backlight", "gamma"):
            self.assertEqual(dbright.brightness_factors(0, m)["hw_pct"], 5)
            self.assertEqual(dbright.brightness_factors(100, m)["hw_pct"], 100)

    def test_parse_ddc_brightness(self):
        self.assertEqual(dbright.parse_ddc_brightness("VCP 10 C 70 100"), 70)
        self.assertEqual(dbright.parse_ddc_brightness("VCP 0x10 C 0 100"), 0)
        self.assertEqual(dbright.parse_ddc_brightness("VCP 10 C 50 200"), 25)
        self.assertIsNone(dbright.parse_ddc_brightness("Display not found"))
        self.assertIsNone(dbright.parse_ddc_brightness("VCP 10 C 10 0"))

    def test_ddc_throttle_clamps_floor_coalesces_and_logs_errors(self):
        import threading
        from unittest import mock

        seen = []
        sleeps = []
        clock = {"t": 10.0}
        done = threading.Event()
        errors = []

        def fake_mono():
            return clock["t"]

        def fake_sleep(dt):
            sleeps.append(dt)
            clock["t"] += dt

        def fake_run(cmd, timeout=4.0):
            v = int(cmd[-1])
            seen.append(v)
            if v == 5:
                return 1, "", "I2C write failed"
            if v == 80:
                done.set()
            return 0, "", ""

        ctl = dbright.BrightnessController({"display": {"brightness": 0}}, defer_detect=True)
        with mock.patch.object(dbright, "_log_brightness_error", side_effect=lambda msg, **kw: errors.append((msg, kw))):
            # 0% a hardver felé mindig >= 5%
            ctl._apply_ddc_async(0, run_fn=fake_run, sleep_fn=fake_sleep, monotonic_fn=fake_mono, min_interval_s=0.2)
            for _ in range(50):
                if seen:
                    break
                import time
                time.sleep(0.01)
            self.assertEqual(seen, [5])
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0][1]["value"], 5)
            # Hiba után nem ragad be: a következő írás gond nélkül lefut, közbensők összevonva
            ctl._apply_ddc_async(30, run_fn=fake_run, sleep_fn=fake_sleep, monotonic_fn=fake_mono, min_interval_s=0.2)
            ctl._apply_ddc_async(55, run_fn=fake_run, sleep_fn=fake_sleep, monotonic_fn=fake_mono, min_interval_s=0.2)
            ctl._apply_ddc_async(80, run_fn=fake_run, sleep_fn=fake_sleep, monotonic_fn=fake_mono, min_interval_s=0.2)
            self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(seen[-1], 80)
        self.assertTrue(all(v >= 5 for v in seen))
        for _ in range(50):
            if not ctl._ddc_busy:
                break
            import time
            time.sleep(0.01)
        self.assertFalse(ctl._ddc_busy)


class TestMprisPure(unittest.TestCase):
    def test_parse_and_pick_filters_empty_and_playerctld(self):
        self.assertIsNone(mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.playerctld", "playerctld",
            {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "X"}},
        ))
        self.assertIsNone(mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.chromium.instance1", "Chromium",
            {"PlaybackStatus": "Stopped", "Metadata": {"xesam:title": "Videó"}},
        ))
        self.assertIsNone(mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.chromium.instance1", "Chromium",
            {"PlaybackStatus": "Playing", "Metadata": {}},
        ))
        paused = mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.mpv", "mpv",
            {"PlaybackStatus": "Paused", "Metadata": {"xesam:title": "Dal A", "xesam:artist": ["Zenész"]}},
        )
        playing = mpris.parse_mpris_snapshot(
            "org.mpris.MediaPlayer2.spotify", "Spotify",
            {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "Reggeli jazz", "xesam:artist": ["Rádió"]}},
        )
        self.assertEqual(mpris.pick_active_player([paused, playing])["player"], "Spotify")
        self.assertIsNone(mpris.pick_active_player([]))


if __name__ == "__main__":
    unittest.main()
