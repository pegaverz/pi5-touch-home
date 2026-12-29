#!/usr/bin/env python3
"""70. kör – egységtesztek a mért erőforrás-pazarlások javításaihoz."""
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if os.path.join(TESTS_DIR, "unit") not in sys.path:
    sys.path.insert(0, os.path.join(TESTS_DIR, "unit"))

from test_round6_resources import pth_keyclick as keyclick  # noqa: E402


class TestKeyclickVisibilityAndIdle(unittest.TestCase):
    """1. pont: gombhang csak tényleges láthatóságra, szünetben elpihen, láthatatlannál azonnal zár."""

    def test_read_osk_shown_follows_live_proxy_state(self):
        """A tényleges láthatóság (osk-state.json) előnyt élvez a squeekboard kérésével szemben."""
        self.assertTrue(hasattr(keyclick, "read_osk_shown"), "hiányzik a read_osk_shown függvény")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "osk-state.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"shown": False, "kb_h": 0, "pid": os.getpid(), "open": False}, f)
            self.assertIs(keyclick.read_osk_shown(p), False)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"shown": True, "kb_h": 240, "pid": os.getpid(), "open": True}, f)
            self.assertIs(keyclick.read_osk_shown(p), True)
            # Halott PID esetén None (nem megbízható régi állapot)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"shown": True, "kb_h": 240, "pid": 99999999, "open": True}, f)
            with mock.patch("os.kill", side_effect=ProcessLookupError):
                self.assertIsNone(keyclick.read_osk_shown(p))

    def test_warm_closes_after_idle_hdmi_and_longer_on_bt(self):
        """Látható billentyűzetnél warm() megnyitja, de gépelési szünetben elpihen; BT-n tovább marad nyitva."""
        self.assertTrue(hasattr(keyclick.ClickMixer, "warm"), "hiányzik a ClickMixer.warm()")
        self.assertGreater(keyclick.KEEP_OPEN_BT_S, keyclick.KEEP_OPEN_HDMI_S)

        with mock.patch.object(keyclick, "get_default_sink", return_value="alsa_output.hdmi"):
            m_hdmi = keyclick.ClickMixer(keep_open_idle=None, forced_sink="alsa_output.hdmi")
            try:
                m_hdmi.warm()
                now = time.monotonic()
                self.assertFalse(m_hdmi._want_open)
                self.assertTrue(m_hdmi._need_locked(now))
                self.assertFalse(m_hdmi._need_locked(now + keyclick.KEEP_OPEN_HDMI_S + 0.2))
            finally:
                m_hdmi.close()

        with mock.patch.object(keyclick, "get_default_sink", return_value="bluez_output.AA_BB.1"):
            m_bt = keyclick.ClickMixer(keep_open_idle=None, forced_sink="bluez_output.AA_BB.1")
            try:
                m_bt.warm()
                now = time.monotonic()
                self.assertFalse(m_bt._want_open)
                self.assertTrue(m_bt._need_locked(now + keyclick.KEEP_OPEN_HDMI_S + 0.5))
                self.assertFalse(m_bt._need_locked(now + keyclick.KEEP_OPEN_BT_S + 0.2))
            finally:
                m_bt.close()

    def test_hidden_osk_closes_immediately_without_linger(self):
        """Láthatatlan billentyűzetnél (linger=0) azonnal bezár, nem marad nyitva."""
        m = types.SimpleNamespace(
            _cond=mock.MagicMock(), _want_open=False, _last_needed=time.monotonic(),
            _keep_open_idle=None, _forced_sink="bluez_output.AA_BB.1", _target_sink="bluez_output.AA_BB.1",
            _active=[],
        )
        keyclick.ClickMixer.set_open(m, False, linger=0.0)
        self.assertFalse(keyclick.ClickMixer._need_locked(m, time.monotonic()))

    def test_controller_stops_watchers_when_disabled_and_warms_on_visible(self):
        """Kikapcsolt gombhangnál nem fut figyelő és nincs nyitott csatorna; látható OSK csak bemelegít."""
        state = {"enabled": False, "vol": 15}
        sc = types.SimpleNamespace(reload=lambda: (state["enabled"], state["vol"]))
        mixer = mock.MagicMock()
        server = types.SimpleNamespace(connected=lambda: False, stop=mock.Mock())
        watchers, monitors = [], []

        def mk_watcher(_cb):
            w = mock.MagicMock()
            watchers.append(w)
            return w

        def mk_monitor(_kp, _vis):
            m = mock.MagicMock()
            monitors.append(m)
            return m

        ctrl = keyclick.KeyclickController(sc, mixer, server, mk_watcher, mk_monitor, get_sink=lambda: "hdmi")
        ctrl.sync_settings()
        self.assertEqual(len(watchers), 0)
        self.assertEqual(len(monitors), 0)
        mixer.set_open.assert_called_with(False, linger=0.0)

        # Bekapcsolás
        state["enabled"] = True
        ctrl.sync_settings()
        self.assertEqual(len(watchers), 1)
        self.assertEqual(len(monitors), 1)
        monitors[0].start.assert_called_once()

        # Látható billentyűzet -> warm(), nem set_open(True)
        mixer.reset_mock()
        ctrl.on_osk_visible(True)
        mixer.warm.assert_called_once()
        mixer.set_open.assert_not_called()

        # Láthatatlan billentyűzet -> azonnal zár
        mixer.reset_mock()
        ctrl.on_osk_visible(False)
        mixer.set_open.assert_called_once_with(False, linger=0.0)

        # Újra kikapcsolás -> figyelők leállnak
        state["enabled"] = False
        ctrl.sync_settings()
        monitors[0].stop.assert_called_once()
        watchers[0].stop.assert_called_once()
        ctrl.stop()


if __name__ == "__main__":
    unittest.main()
