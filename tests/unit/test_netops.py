"""netops.py: nmcli / bluetoothctl kimenet-feldolgozás és a parancssorrend (Pi nélkül)."""
import unittest

import _helpers  # noqa: F401  (sys.path: src/)
import netops  # noqa: E402


class SplitTerse(unittest.TestCase):
    def test_escaped_colon_and_backslash(self):
        self.assertEqual(netops._split_terse(r"a\:b:c\\d:"), ["a:b", "c\\d", ""])


class WifiList(unittest.TestCase):
    OUT = "\n".join([
        "*:72:WPA2:Otthon",
        " :40:WPA2:Otthon",           # ugyanaz az SSID, gyengébb AP
        " :88:--:Nyitott",
        " :20:WPA1 WPA2:Kávé\\:zó",   # kettőspont az SSID-ben
        " :55::",                     # rejtett hálózat: kimarad
        "hibás sor",
    ])

    def test_parse(self):
        nets = netops.parse_wifi_list(self.OUT)
        self.assertEqual(set(nets), {"Otthon", "Nyitott", "Kávé:zó"})
        self.assertEqual(nets["Otthon"], {"signal": 72, "secured": True, "active": True})
        self.assertFalse(nets["Nyitott"]["secured"])
        self.assertEqual(nets["Kávé:zó"]["signal"], 20)

    def test_sorted(self):
        nets = netops.parse_wifi_list(self.OUT)
        order = [k for k, _ in netops.sorted_networks(nets, saved_ssids={"Kávé:zó"})]
        self.assertEqual(order, ["Otthon", "Kávé:zó", "Nyitott"])

    def test_empty(self):
        self.assertEqual(netops.parse_wifi_list(""), {})
        self.assertEqual(netops.parse_wifi_list(None), {})

    def test_active_wifi_and_summary(self):
        nets = netops.parse_wifi_list(self.OUT)
        self.assertEqual(netops.active_wifi(nets), ("Otthon", 72))
        self.assertEqual(netops.wifi_summary(*netops.active_wifi(nets)), "Otthon 72%")
        self.assertEqual(netops.active_wifi({}), (None, 0))
        self.assertEqual(netops.wifi_summary(None, 0), "Nincs kapcsolat")


class SavedWifi(unittest.TestCase):
    def test_only_wifi_profiles(self):
        out = "Otthon:1111:802-11-wireless\nVezetékes:2222:802-3-ethernet\nlo:3333:loopback\n" \
              "Másik\\:név:4444:wifi\nrossz::802-11-wireless"
        self.assertEqual(netops.parse_saved_wifi(out), [("Otthon", "1111"), ("Másik:név", "4444")])


class Signal(unittest.TestCase):
    def test_bars(self):
        cases = {0: 0, None: 0, -5: 0, 1: 1, 29: 1, 30: 2, 54: 2, 55: 3, 74: 3, 75: 4, 100: 4, 140: 4}
        for sig, bars in cases.items():
            self.assertEqual(netops.signal_bars(sig), bars, sig)


class Scan(unittest.TestCase):
    def test_saved_ssid_from_profile(self):
        calls = []

        def run(cmd, timeout):
            calls.append(cmd)
            if cmd[:4] == ["nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID"]:
                return 0, "*:70:WPA2:Otthon 5G\n", ""
            if cmd[:4] == ["nmcli", "-t", "-f", "NAME,UUID,TYPE"]:
                return 0, "Profil:abcd:802-11-wireless\n", ""
            if cmd[:3] == ["nmcli", "-g", "802-11-wireless.ssid"]:
                return 0, "Otthon 5G\n", ""
            return 1, "", "?"
        nets, saved, err = netops.wifi_scan(run, rescan=False)
        self.assertEqual(saved, {"Otthon 5G": "abcd"})
        self.assertIn("Otthon 5G", nets)
        self.assertEqual(err, "")
        self.assertEqual(calls[0][-2:], ["--rescan", "no"])

    def test_needs_password(self):
        self.assertTrue(netops.needs_password("Error: Secrets were required, but not provided."))
        self.assertFalse(netops.needs_password("Error: No network with SSID 'x' found."))

    def test_last_line(self):
        self.assertEqual(netops.last_line("", "a\nb\n"), "b")
        self.assertEqual(netops.last_line("x", ""), "x")
        self.assertEqual(netops.last_line("", ""), "ismeretlen hiba")


class Bluetooth(unittest.TestCase):
    def test_parse_devices(self):
        out = "Device aa:bb:cc:dd:ee:01 Konyhai hangszóró\nDevice AA:BB:CC:DD:EE:02 AA-BB-CC-DD-EE-02\n" \
              "[CHG] Controller x\n"
        self.assertEqual(netops.parse_bt_devices(out), {
            "AA:BB:CC:DD:EE:01": "Konyhai hangszóró", "AA:BB:CC:DD:EE:02": "AA-BB-CC-DD-EE-02"})

    def test_list_order_and_unnamed(self):
        all_devs = {"M1": "Zeta", "M2": "alfa", "M3": "Béta", "AA:BB": "AA-BB"}
        items = netops.bt_list(all_devs, paired={"M2", "M3"}, conn={"M3"})
        self.assertEqual(items, [("M3", "Béta", "connected"), ("M2", "alfa", "paired"),
                                 ("M1", "Zeta", "new")])

    def test_connect_cmds(self):
        self.assertEqual([c[1] for c in netops.bt_connect_cmds("M", paired=False)],
                         ["pair", "trust", "connect"])
        self.assertEqual([c[1] for c in netops.bt_connect_cmds("M", paired=True)],
                         ["trust", "connect"])

    def test_run_all_stops_on_error(self):
        seen = []

        def run(cmd, timeout):
            seen.append(cmd[1])
            return (1, "", "Failed to pair: org.bluez.Error.AuthenticationFailed") \
                if cmd[1] == "pair" else (0, "", "")
        ok, msg = netops.bt_connect(run, "M", paired=False)
        self.assertFalse(ok)
        self.assertIn("AuthenticationFailed", msg)
        self.assertEqual(seen, ["pair"])

    def test_disconnect_switches_audio_back(self):
        got = []
        ok, _ = netops.bt_disconnect(lambda c, t: (0, "", ""), "M", switch_audio=got.append)
        self.assertTrue(ok)
        self.assertEqual(got, [None])


class RadioState(unittest.TestCase):
    """A felső sor WiFi- és Bluetooth-gombja: a rendes állapot nem feltűnő, a kikapcsolt halvány, a baj jelzést kap."""

    def test_states(self):
        s = netops.radio_state
        self.assertEqual([s(True, None), s(True, True), s(False, None)], ["ok"] * 3)
        self.assertEqual(s(False, False), "off")
        self.assertEqual(s(False, True), "lost")
        self.assertEqual(s(False, True, expected=False), "ok", "nincs megjegyzett eszköz, vagy kábelen megy a hálózat")

    def test_wifi_device(self):
        d = netops.wifi_device
        self.assertEqual(d("wifi:connected\nethernet:unavailable\n"), (True, False))
        self.assertEqual(d("wifi:unavailable\nethernet:connected\n"), (False, True))
        self.assertEqual(d("wifi:disconnected\nethernet:connected (externally)\n"), (True, False), "az Android hídja nem kábel")
        self.assertEqual(d(""), (False, False))


if __name__ == "__main__":
    unittest.main()
