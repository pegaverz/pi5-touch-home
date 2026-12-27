"""net_model.py: a gyorspanel és a Beállítások közös WiFi- és Bluetooth-állapota, utánzott nmcli és bluetoothctl mellett."""
import collections
import subprocess
import unittest
from unittest import mock

import _helpers  # noqa: F401  (sys.path: src/)
import net_model
import netops
import osk_proxy

SPK, KEY, NEW = "AA:00:00:00:00:01", "AA:00:00:00:00:02", "AA:00:00:00:00:03"


class Machine:
    """Utánzott gép: a parancsok állapotot váltanak; a feladatok csak a `step()`-re futnak le."""

    def __init__(self):
        self.wifi, self.bt, self.playing, self.wired = True, True, False, False
        self.active = "Alma"
        self.nets = {"Alma": (80, "WPA2"), "Birs": (90, "WPA2"), "Citrom": (40, "WPA2"), "Dió": (20, "")}
        self.saved = {"Alma": "u1", "Birs": "u2"}
        self.devs = {SPK: ("Doboz", "paired"), KEY: ("Klaviatúra", "paired")}
        self.fail, self.calls, self.jobs, self.scans = {}, [], collections.deque(), []
        self.sounds, self.saves, self.told = [], 0, []
        self.aud = {}
        m = self.m = net_model.NetModel(self.run, lambda fn, *a: fn(*a), audio=lambda k, mac: self.sounds.append((k, mac)),
                                        aud=lambda: self.aud, save=self.save, start=self.jobs.append, popen=self.popen, sleep=lambda _s: None)
        m.listeners.append(self.told.append)
        self.seen = {"wifi", "bt"}
        m.viewers.append(lambda kind: kind in self.seen)

    def save(self):
        self.saves += 1

    def step(self, n=50):
        while self.jobs and n:
            self.jobs.popleft()()
            n -= 1

    def popen(self, cmd):
        self.scans.append(cmd)
        return Scan(self)

    def run(self, cmd, timeout=30, input=None):
        self.calls.append(cmd)
        line = " ".join(cmd)
        for part, res in self.fail.items():
            if part in line:
                return res
        if line == "nmcli radio wifi":
            return 0, "enabled\n" if self.wifi else "disabled\n", ""
        if line.startswith("nmcli radio wifi "):
            self.wifi = line.endswith("on")
            self.active = self.active if self.wifi else None
        elif "TYPE,STATE device" in line:
            return 0, ("wifi:" + ("connected" if self.active else "disconnected") if self.wifi else "wifi:unavailable") + (
                "\nethernet:connected\n" if self.wired else "\n"), ""
        elif "wifi list" in line:
            return 0, "".join(f"{'*' if s == self.active else ' '}:{sig}:{sec}:{s}\n" for s, (sig, sec) in self.nets.items()), ""
        elif "NAME,UUID,TYPE" in line:
            return 0, "".join(f"{s}:{u}:802-11-wireless\n" for s, u in self.saved.items()), ""
        elif "802-11-wireless.ssid" in line:
            return 0, next(s for s, u in self.saved.items() if u == cmd[-1]), ""
        elif "con up" in line:
            self.active = next(s for s, u in self.saved.items() if u == cmd[-1])
        elif "con down" in line:
            self.active = None
        elif "con delete" in line:
            self.saved = {s: u for s, u in self.saved.items() if u != cmd[-1]}
            self.active = self.active if self.active in self.saved else None
        elif "wifi connect" in line:
            self.active, self.saved[cmd[-1]] = cmd[-1], "u9"
        elif line == "bluetoothctl show":
            return 0, f"\tPowered: {'yes' if self.bt else 'no'}\n", ""
        elif line.startswith("bluetoothctl power"):
            self.bt = line.endswith("on")
        elif line.startswith("bluetoothctl devices"):
            want = {"Paired": ("paired", "connected"), "Connected": ("connected",)}.get(cmd[-1], ("new", "paired", "connected"))
            return 0, "".join(f"Device {m} {n}\n" for m, (n, st) in self.devs.items() if st in want), ""
        elif line.startswith("bluetoothctl info"):
            return 0, "\tIcon: " + ("input-keyboard" if cmd[-1] == KEY else "audio-card") + "\n", ""
        elif line.startswith(("bluetoothctl connect", "bluetoothctl disconnect")):
            self.devs[cmd[-1]] = self.devs[cmd[-1]][0], "connected" if cmd[1] == "connect" else "paired"
        elif line.startswith("bluetoothctl remove"):
            del self.devs[cmd[-1]]
        elif line.startswith("pactl"):
            return 0, f"1\tbluez_output.x\t\ts16le\t{'RUNNING' if self.playing else 'SUSPENDED'}\n", ""
        return 0, "", ""


class Scan:
    """A futó keresés: az első várakozás alatt előkerül egy új eszköz, a második végén magától leáll."""

    def __init__(self, machine):
        self.machine, self.rounds, self.dead = machine, 0, False

    def wait(self, _timeout=None):
        self.rounds += 1
        if self.rounds == 1 and not self.dead:
            self.machine.devs[NEW] = "Új doboz", "new"
            raise subprocess.TimeoutExpired("x", 1)
        self.dead = True

    def poll(self):
        return 0 if self.dead else None

    def terminate(self):
        self.dead = True


class Wifi(unittest.TestCase):
    def setUp(self):
        self.g = Machine()
        self.m = self.g.m
        self.m.wifi_scan()
        self.g.step()

    def test_only_one_scan_and_one_operation_at_a_time(self):
        self.m.wifi_scan()
        self.m.wifi_scan()
        self.assertEqual(len(self.g.jobs), 1)
        self.g.step()
        self.assertTrue(self.m.wifi_op("up", "Birs"))
        self.assertFalse(self.m.wifi_op("up", "Alma"))
        self.assertFalse(self.m.bt_op("connect", SPK), "a Bluetooth is megvárja")
        self.assertEqual(self.m.busy_word("wifi", "Birs"), "Csatlakozás…")
        self.assertEqual(self.m.busy_word("wifi", "Alma"), "")
        self.g.step()
        self.assertIsNone(self.m.busy)
        self.assertEqual(self.m.wifi_now()[0], "Birs")
        self.assertEqual(self.m.wifi.note, "Csatlakozva: Birs")

    def test_a_list_from_before_the_operation_is_thrown_away(self):
        self.m.wifi_scan()
        scan = self.g.jobs.popleft()
        self.m.wifi_op("up", "Birs")
        self.g.jobs.popleft()()                     # a művelet végzett, a keresés még fut
        self.g.active, was = "Alma", self.g.active
        scan()                                      # a régi állapotot hozza
        self.assertEqual(self.m.wifi_now()[0], "Birs")
        self.g.active = was
        self.assertTrue(self.m.wifi.scanning, "új lista készül")
        self.g.step()
        self.assertEqual(self.m.wifi_now()[0], "Birs")
        self.assertFalse(self.m.wifi.scanning)

    def test_wrong_password_keeps_the_old_state_and_never_leaks(self):
        got = []
        self.g.fail["wifi connect"] = 4, "", "Error: Connection activation failed: Secrets were required, but not provided."
        self.m.wifi_op("up", "Citrom", "nagyontitkos", lambda *a: got.append(a))
        self.g.step()
        self.assertEqual(got, [(False, True)])
        self.assertEqual(self.m.wifi.trouble, {"Citrom": "Hibás jelszó"})
        self.assertEqual(self.m.wifi_now()[0], "Alma")
        self.assertNotIn("nagyontitkos", repr(self.g.calls) + repr(vars(self.m.wifi)))

    def test_forget_and_disconnect_need_a_saved_profile(self):
        self.assertFalse(self.m.wifi_op("forget", "Citrom"))
        self.m.wifi_op("forget", "Alma")
        self.g.step()
        self.assertNotIn("Alma", self.m.saved)
        self.assertIsNone(self.m.wifi_now()[0])

    def test_power_answers_at_once_and_goes_back_on_failure(self):
        radio = []
        self.m.on_radio = lambda *a: radio.append(a)
        self.m.power("wifi", False)
        self.assertIs(self.m.wifi.on, False)
        self.assertEqual(radio, [("wifi", False)])
        self.assertIsNone(self.m.wifi_now()[0])
        self.assertFalse(self.m.wifi_op("up", "Birs"))
        self.m.radio_seen("wifi", True)             # a rendszer még a régit mondja
        self.assertIs(self.m.wifi.on, False)
        self.g.step()
        self.assertFalse(self.g.wifi)
        self.g.fail["radio wifi on"] = 1, "", "nem megy"
        self.m.power("wifi", True)
        self.assertIs(self.m.wifi.on, True)
        self.g.step()
        self.assertIs(self.m.wifi.on, False)
        self.assertEqual(self.m.wifi.fail, "Nem sikerült bekapcsolni")
        self.assertEqual(radio[-1], ("wifi", False))

    def test_quick_taps_end_in_the_last_position(self):
        for on in (False, True, False):
            self.m.power("wifi", on)
        self.assertEqual(len(self.g.jobs), 1)
        self.g.step()
        self.assertEqual((self.g.wifi, self.m.wifi.on, self.m.wifi.turning), (False, False, False))

    def test_switched_on_it_looks_around_only_if_somebody_watches(self):
        self.m.power("wifi", False)
        self.g.step()
        for seen in (False, True):
            self.g.seen = {"wifi"} if seen else set()
            self.g.calls.clear()
            self.m.power("wifi", True)
            self.g.step()
            self.assertEqual(any("list" in c for c in self.g.calls), seen)

    def test_a_failed_scan_keeps_the_known_list(self):
        self.g.fail["wifi list"] = 1, "", "Error: scanning not allowed"
        self.m.wifi_scan()
        self.g.step()
        self.assertEqual(len(self.m.nets), 4)

    def test_rows_stay_where_they_are(self):
        self.assertEqual(netops.keep_order(["B", "A"], ["A", "C", "B", "D"]), ["B", "A", "C", "D"])
        self.assertEqual(netops.keep_order([], ["A", "B"]), ["A", "B"])


class Bluetooth(unittest.TestCase):
    def setUp(self):
        self.g = Machine()
        self.m = self.g.m

    def test_looking_never_switches_it_on(self):
        self.g.bt = False
        self.m.refresh_radios(then=self.m.bt_refresh)
        self.g.step()
        self.assertFalse(self.g.bt)
        self.assertEqual((self.m.bt.on, self.g.scans), (False, []))
        self.m.bt_refresh("scan")
        self.assertFalse(self.g.jobs)
        netops.bt_devices(self.g.run)
        self.assertNotIn("power", {c[1] for c in self.g.calls if c[0] == "bluetoothctl"})

    def test_scan_finds_new_devices_and_their_kind(self):
        self.m.bt_refresh()
        self.g.step()
        self.assertEqual([(n, st) for _m, n, st in self.m.bt_items], [("Doboz", "paired"), ("Klaviatúra", "paired"), ("Új doboz", "new")])
        self.assertEqual(self.m.kinds, {SPK: "speaker", KEY: "keyboard", NEW: "speaker"})

    def test_playing_speaker_is_not_disturbed_unasked(self):
        self.g.playing = True
        self.m.bt_refresh("auto")
        self.g.step()
        self.assertEqual((self.g.scans, len(self.m.bt_items)), ([], 2))
        self.m.bt_refresh("scan")
        self.g.step()
        self.assertEqual(len(self.g.scans), 1)

    def test_closing_the_last_page_stops_the_scan(self):
        proc = []
        self.m.popen = lambda cmd: proc.append(Scan(self.g)) or proc[-1]
        real = self.m._bt_found

        def close_midway(items):
            real(items)
            if proc:
                self.g.seen = {"wifi"}
                self.m.left("bt")
        self.m._bt_found = close_midway
        self.m.bt_refresh()
        self.g.step()
        self.assertTrue(proc[0].dead)
        self.assertFalse(self.m.bt.scanning)
        self.g.seen = {"bt"}
        self.m._scan_stop.clear()
        self.m.left("bt")
        self.assertFalse(self.m._scan_stop.is_set(), "a másik helyen még nézik")

    def test_new_device_pairs_connects_and_is_remembered(self):
        self.g.devs[NEW] = "Új doboz", "new"
        for auto in (True, False):
            self.g.devs[NEW] = "Új doboz", "new"
            self.g.aud["bt_auto_switch"] = auto
            self.m.bt_refresh("list")
            self.g.step()
            self.g.calls.clear()
            self.g.sounds.clear()
            with mock.patch.object(netops.time, "sleep"):
                self.m.bt_op("connect", NEW)
                self.assertEqual(self.m.busy_text(), "Párosítás és csatlakozás: Új doboz…")
                self.g.step()
            self.assertEqual([c[1] for c in self.g.calls[:3]], ["pair", "trust", "connect"])
            self.assertEqual(self.g.sounds, [("bt", NEW)] if auto else [])
        self.assertEqual((self.g.aud["bt_last_mac"], self.g.saves), (NEW, 2))
        self.assertEqual(self.m.bt_names(), ["Új doboz"])
        self.m.bt_op("remove", NEW)
        self.g.step()
        self.assertEqual((self.g.aud["bt_last_mac"], self.m.bt_item(NEW)), ("", None))

    def test_trouble_is_short_hungarian(self):
        self.assertEqual(netops.bt_trouble("Failed to connect: org.bluez.Error.Failed br-connection-page-timeout"), "Nem válaszol, kapcsold be")
        self.assertEqual(netops.bt_trouble("Device AA not available"), "Már nem látszik, keresd újra")
        self.assertEqual(netops.wifi_trouble("", "Error: No network with SSID 'x' found."), "Most nem látszik")
        self.assertEqual(netops.wifi_trouble("", "Error: valami más"), "Nem sikerült")


class PanelKeyboard(unittest.TestCase):
    """A gyorspanel mezője: a billentyűzet app fölött is jön, a panel fölé, és bezáráskor nem marad ott az appnak."""

    def test_gate(self):
        g = osk_proxy.OskTapGate()
        g.on_window_changed("chromium:1", now=1.0)
        g.on_panel_open()
        self.assertEqual(g.decide_open(now=5.0), (False, "overlay_focus_return"))
        g.on_panel_field()
        self.assertEqual(g.decide_open(now=5.0, has_field=False), (True, "panel_field"))
        self.assertTrue(g.for_panel)
        g.on_launcher_allow(False)
        g.on_osk_closed(by_focus_loss=True, overlay_open=True)
        self.assertFalse(g.overlay_return or g.for_panel or g.panel_field)
        self.assertFalse(g.decide_open(now=6.0)[0], "a panel után az app mezője nem hozza vissza")

    def test_layer(self):
        import struct
        pkt = osk_proxy.wl_msg(5, 0, struct.pack("<IIII", 9, 8, 0, osk_proxy.LAYER_TOP) + osk_proxy.wl_str("osk"))
        got = osk_proxy.patch_layer(pkt, osk_proxy.LAYER_OVERLAY)
        self.assertEqual(struct.unpack_from("<IIII", got, 8), (9, 8, 0, osk_proxy.LAYER_OVERLAY))
        self.assertEqual((len(got), got[24:]), (len(pkt), pkt[24:]))


if __name__ == "__main__":
    unittest.main()
