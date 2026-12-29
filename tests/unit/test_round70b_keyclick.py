"""70b kör – billentyűhang kijelző (HDMI) / mint a többi hang / ki egységtesztek."""
import json
import os
import tempfile
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401

import keyclick
import settings as pth_settings


SAMPLE_PACTL_BOTH = """\
Sink #58
\tState: SUSPENDED
\tName: alsa_output.platform-1000.hdmi.hdmi-stereo
\tDescription: HDMI 0
\tMute: no
\tVolume: front-left: 65536 / 100% / 0.00 dB,   front-right: 65536 / 100% / 0.00 dB
\tProperties:
\t\talsa.card = "0"
\t\talsa.card_name = "vc4-hdmi-0"
\t\talsa.device = "0"
\t\tapi.alsa.path = "hdmi:0"
\t\tdevice.api = "alsa"
\t\tdevice.profile.name = "hdmi-stereo"
\tPorts:
\t\thdmi-output-0: HDMI / DisplayPort (type: HDMI, priority: 5900, available)
\tActive Port: hdmi-output-0

Sink #88
\tState: SUSPENDED
\tName: bluez_output.AA_BB_CC_DD_EE_FF.1
\tDescription: Hangszoro
\tMute: no
\tVolume: front-left: 22938 /  35% / -27.36 dB,   front-right: 22938 /  35% / -27.36 dB
\tProperties:
\t\tdevice.api = "bluez5"
\t\tdevice.bus = "bluetooth"
\tPorts:
\t\theadset-output: Headset (type: Headset, priority: 0, available)
\tActive Port: headset-output
"""

SAMPLE_PACTL_TWO_HDMI = """\
Sink #58
\tState: SUSPENDED
\tName: alsa_output.platform-a.hdmi.hdmi-stereo
\tMute: no
\tVolume: front-left: 32768 /  50% / -18.00 dB
\tProperties:
\t\talsa.card = "0"
\t\talsa.card_name = "vc4-hdmi-0"
\t\talsa.device = "0"
\t\tapi.alsa.path = "hdmi:0"
\t\tdevice.api = "alsa"
\tPorts:
\t\thdmi-output-0: HDMI (type: HDMI, available)
\tActive Port: hdmi-output-0

Sink #59
\tState: SUSPENDED
\tName: alsa_output.platform-b.hdmi.hdmi-stereo
\tMute: no
\tVolume: front-left: 32768 /  50% / -18.00 dB
\tProperties:
\t\talsa.card = "1"
\t\talsa.card_name = "vc4-hdmi-1"
\t\talsa.device = "0"
\t\tapi.alsa.path = "hdmi:1"
\t\tdevice.api = "alsa"
\tPorts:
\t\thdmi-output-1: HDMI (type: HDMI, available)
\tActive Port: hdmi-output-1
"""


class TestSettingsMigration(unittest.TestCase):
    def test_legacy_enabled_migrates_to_hdmi_and_disabled_stays_off(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "settings.json")
            # Új / alapértelmezett: Kijelző ('hdmi')
            self.assertEqual(pth_settings.load(p)["audio"]["keyclick_mode"], "hdmi")
            self.assertTrue(pth_settings.load(p)["audio"]["keyclick_enabled"])

            # Régi bekapcsolt -> Kijelző ('hdmi')
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"audio": {"keyclick_enabled": True, "keyclick_volume": 25}}, f)
            cfg = pth_settings.load(p)
            self.assertEqual(cfg["audio"]["keyclick_mode"], "hdmi")
            self.assertTrue(cfg["audio"]["keyclick_enabled"])
            self.assertEqual(cfg["audio"]["keyclick_volume"], 25)

            # Régi kikapcsolt -> Ki ('off')
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"audio": {"keyclick_enabled": False}}, f)
            cfg = pth_settings.load(p)
            self.assertEqual(cfg["audio"]["keyclick_mode"], "off")
            self.assertFalse(cfg["audio"]["keyclick_enabled"])

            # Mindhárom új mód megmarad és szinkronban tartja a keyclick_enabled kulcsot
            for mode, exp_en in (("hdmi", True), ("follow", True), ("off", False)):
                with open(p, "w", encoding="utf-8") as f:
                    json.dump({"audio": {"keyclick_mode": mode}}, f)
                cfg = pth_settings.load(p)
                self.assertEqual(cfg["audio"]["keyclick_mode"], mode)
                self.assertEqual(cfg["audio"]["keyclick_enabled"], exp_en)


class TestSinkParsingAndRouting(unittest.TestCase):
    def test_parse_sinks_and_select_active_hdmi_among_two(self):
        sinks = keyclick.parse_sinks(SAMPLE_PACTL_BOTH)
        self.assertEqual(len(sinks), 2)
        self.assertTrue(sinks[0]["is_hdmi"])
        self.assertFalse(sinks[0]["is_bt"])
        self.assertEqual(sinks[0]["hdmi_index"], 0)
        self.assertEqual(sinks[0]["volume_pct"], 100)
        self.assertTrue(sinks[1]["is_bt"])
        self.assertFalse(sinks[1]["is_hdmi"])
        self.assertEqual(sinks[1]["volume_pct"], 35)

        # Két HDMI-kimenetnél a használt kijelzőé (DRM sysfs: HDMI-A-2 -> 1-es index)
        two = keyclick.parse_sinks(SAMPLE_PACTL_TWO_HDMI)
        with tempfile.TemporaryDirectory() as drm:
            for name, status, en in (("card1-HDMI-A-1", "disconnected", "disabled"),
                                     ("card1-HDMI-A-2", "connected", "enabled")):
                d = os.path.join(drm, name)
                os.makedirs(d)
                with open(os.path.join(d, "status"), "w", encoding="utf-8") as f:
                    f.write(status + "\n")
                with open(os.path.join(d, "enabled"), "w", encoding="utf-8") as f:
                    f.write(en + "\n")
            idx = keyclick.active_hdmi_display_indices(drm)
            self.assertEqual(idx, [1])
            chosen = keyclick.select_hdmi_sink(two, idx)
            self.assertEqual(chosen["name"], "alsa_output.platform-b.hdmi.hdmi-stereo")

    def test_routes_for_all_three_modes_volume_mute_and_hdmi_fallback(self):
        sinks = keyclick.parse_sinks(SAMPLE_PACTL_BOTH)
        bt_name = "bluez_output.AA_BB_CC_DD_EE_FF.1"
        hdmi_name = "alsa_output.platform-1000.hdmi.hdmi-stereo"

        # 1. Kijelző mód BT fő kimenet mellett: HDMI-re megy, 100%-nál lehalkítva kompenzál, BT-t nem nyitja
        r = keyclick.resolve_keyclick_route("hdmi", sinks, bt_name, [0])
        self.assertEqual(r["sink"], hdmi_name)
        self.assertTrue(r["using_hdmi"])
        self.assertTrue(r["secondary_hdmi"])
        self.assertFalse(r["keep_open_while_osk"])
        self.assertFalse(r["system_muted"])
        self.assertLess(r["gain_scale"], 0.3)
        self.assertIsNone(r["alsa_fallback"])

        # 2. Másodlagos HDMI 0%-on van (BT fő kimenet): ALSA-eszközön hallható, a HDMI tárolt hangereje érintetlen
        sinks_zero = [dict(sinks[0], volume_pct=0), dict(sinks[1])]
        r0 = keyclick.resolve_keyclick_route("hdmi", sinks_zero, bt_name, [0])
        self.assertTrue(r0["using_hdmi"])
        self.assertEqual(r0["alsa_fallback"], "plughw:0,0")
        self.assertGreater(r0["gain_scale"], 0.05)

        # 3. Rendszer elnémítva (BT mute=True): billentyűhang is elhallgat
        sinks_muted = [dict(sinks[0]), dict(sinks[1], mute=True)]
        rm = keyclick.resolve_keyclick_route("hdmi", sinks_muted, bt_name, [0])
        self.assertTrue(rm["system_muted"])

        # 4. Mint a többi hang mód BT-n: BT-re megy és nyitva tartja a csatornát látható billentyűzetnél
        rf = keyclick.resolve_keyclick_route("follow", sinks, bt_name, [0])
        self.assertEqual(rf["sink"], bt_name)
        self.assertTrue(rf["keep_open_while_osk"])
        self.assertEqual(rf["gain_scale"], 1.0)

        # 5. Ki mód: semmi nem fut
        ro = keyclick.resolve_keyclick_route("off", sinks, bt_name, [0])
        self.assertIsNone(ro["sink"])
        self.assertFalse(ro["keep_open_while_osk"])

        # 6. Nincs HDMI-hang (eltűnt vagy nem elérhető): magától a 'follow' szerint BT-re esik vissza
        r_no_hdmi = keyclick.resolve_keyclick_route("hdmi", [sinks[1]], bt_name, [])
        self.assertEqual(r_no_hdmi["sink"], bt_name)
        self.assertFalse(r_no_hdmi["using_hdmi"])
        self.assertTrue(r_no_hdmi["keep_open_while_osk"])


class TestKeyclickControllerLifecycle(unittest.TestCase):
    def test_hdmi_disappear_return_mode_switch_and_zero_wake_when_hidden(self):
        sinks_both = keyclick.parse_sinks(SAMPLE_PACTL_BOTH)
        bt_name = "bluez_output.AA_BB_CC_DD_EE_FF.1"
        hdmi_name = "alsa_output.platform-1000.hdmi.hdmi-stereo"
        state = {"mode": "hdmi", "vol": 20, "sinks": list(sinks_both)}
        resolve_calls = []

        class _SC:
            mode = "hdmi"

            def reload(self):
                self.mode = state["mode"]
                return (self.mode != "off", state["vol"])

        def fake_resolve(mode):
            resolve_calls.append(mode)
            return keyclick.resolve_keyclick_route(mode, state["sinks"], bt_name, [0])

        mixer = mock.MagicMock()
        mixer._want_open = False
        server = types.SimpleNamespace(connected=lambda: False, stop=mock.Mock())
        watchers, monitors = [], []

        def mk_watcher(cb):
            w = types.SimpleNamespace(cb=cb, stop=mock.Mock())
            watchers.append(w)
            return w

        def mk_monitor(_kp, _vis):
            m = mock.MagicMock()
            monitors.append(m)
            return m

        ctrl = keyclick.KeyclickController(
            _SC(), mixer, server, mk_watcher, mk_monitor, resolve_route=fake_resolve,
        )
        ctrl.sync_settings()
        # Láthatatlan billentyűzetnél audio-esemény nem indít pactl lekérdezést és nem nyit streamet
        resolve_calls.clear()
        mixer.reset_mock()
        ctrl.on_audio_event()
        self.assertEqual(resolve_calls, [])
        mixer.warm.assert_not_called()
        mixer.set_open.assert_not_called()

        # 1. Billentyűzet megjelenik Kijelző módban -> HDMI-re melegít, BT nem nyílik meg
        ctrl.on_osk_visible(True)
        self.assertEqual(mixer.set_route.call_args.args[0], hdmi_name)
        mixer.warm.assert_called_once()
        mixer.set_open.assert_not_called()

        # 2. HDMI eltűnik -> automatikusan BT-re vált és nyitva tartja (nincs kihagyás)
        mixer.reset_mock()
        state["sinks"] = [sinks_both[1]]
        ctrl.on_audio_event()
        self.assertEqual(mixer.set_route.call_args.args[0], bt_name)
        mixer.set_open.assert_called_once_with(True)
        mixer._want_open = True

        # 3. HDMI visszajön -> visszatér HDMI-re és elengedi a BT nyitvatartást
        mixer.reset_mock()
        state["sinks"] = list(sinks_both)
        ctrl.on_audio_event()
        self.assertEqual(mixer.set_route.call_args.args[0], hdmi_name)
        mixer.set_open.assert_called_once_with(False)
        mixer.warm.assert_called_once()
        mixer._want_open = False

        # 4. Azonnali váltás Mint a többi hang módra (újraindítás nélkül) -> BT nyitva tartás
        mixer.reset_mock()
        state["mode"] = "follow"
        ctrl.sync_settings()
        self.assertEqual(mixer.set_route.call_args.args[0], bt_name)
        mixer.set_open.assert_called_once_with(True)
        mixer._want_open = True

        # 5. Billentyűzet elrejtése -> BT azonnal bezár (linger=0)
        mixer.reset_mock()
        ctrl.on_osk_visible(False)
        mixer.set_open.assert_called_once_with(False, linger=0.0)
        mixer._want_open = False

        # 6. Kikapcsolás -> figyelők leállnak
        state["mode"] = "off"
        ctrl.sync_settings()
        monitors[0].stop.assert_called_once()
        watchers[0].stop.assert_called_once()
        ctrl.stop()


if __name__ == "__main__":
    unittest.main()
