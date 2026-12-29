#!/usr/bin/env python3
"""70c – WiFi, Bluetooth és hangerő egységes állapotjelzés (egy igazság mindenhol)."""
import os
import sys
import types
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if os.path.join(TESTS_DIR, "unit") not in sys.path:
    sys.path.insert(0, os.path.join(TESTS_DIR, "unit"))

import _helpers  # noqa: E402, F401
import audio  # noqa: E402
import bar_status  # noqa: E402
import net_model  # noqa: E402
import netops  # noqa: E402
import quick_settings as qs  # noqa: E402
import topbar  # noqa: E402
from test_round5_threading import _load_class_methods  # noqa: E402


class FakeGLib:
    """Kézben tartott időzítő-órajel a kiesés/elcsendesedés próbáihoz."""

    def __init__(self):
        self.now_ms = 0
        self._next_id = 1
        self._timers = {}

    def Variant(self, sig, val):
        return (sig, val)

    def timeout_add(self, ms, fn, *args):
        tid = self._next_id
        self._next_id += 1
        self._timers[tid] = (self.now_ms + int(ms), fn, args)
        return tid

    def source_remove(self, tid):
        self._timers.pop(tid, None)
        return True

    def advance(self, ms):
        target = self.now_ms + int(ms)
        while True:
            due = [(at, tid) for tid, (at, _fn, _a) in self._timers.items() if at <= target]
            if not due:
                break
            at, tid = min(due)
            self.now_ms = at
            _, fn, args = self._timers.pop(tid)
            if fn(*args):
                self._timers[tid] = (self.now_ms + 1000, fn, args)
        self.now_ms = target


class FakeSystemBus:
    """Ál-NetworkManager és ál-BlueZ D-Bus válaszadó (valódi hálózat nélkül)."""

    def __init__(self):
        self.nm_root = {"PrimaryConnectionType": "802-11-wireless", "WirelessEnabled": True}
        self.dev_path = "/dev/wifi0"
        self.dev_state = bar_status.CONNECTED
        self.ap_path = "/ap/1"
        self.aps = {
            "/ap/1": {"Ssid": list(b"TesztHalo"), "Strength": 76},
            "/ap/2": {"Ssid": list(b"MasikHalo"), "Strength": 62},
        }
        self.bt_objects = {
            "/org/bluez/hci0": {bar_status.ADAPTER1: {"Powered": True}},
            "/org/bluez/hci0/dev_1": {bar_status.DEV1: {"Connected": True, "Alias": "TesztHangszoro"}},
        }
        self.calls = []

    def call(self, dest, path, iface, method, args, done, on_error=None):
        self.calls.append((dest, path, iface, method, args))
        if dest == bar_status.NM:
            if method == "GetDevices":
                done([self.dev_path] if self.dev_path else [])
                return
            if method == "Get" and args == ("(ss)", (bar_status.NM + ".Device", "DeviceType")):
                done(bar_status.WIFI_TYPE)
                return
            if method == "GetAll":
                target_iface = args[1][0]
                if path == bar_status.NM_PATH and target_iface == bar_status.NM:
                    done(dict(self.nm_root))
                    return
                if path == self.dev_path and target_iface == bar_status.NM + ".Device":
                    done({"State": self.dev_state})
                    return
                if path == self.dev_path and target_iface == bar_status.NM + ".Device.Wireless":
                    done({"ActiveAccessPoint": self.ap_path})
                    return
                if target_iface == bar_status.NM + ".AccessPoint":
                    ap = self.aps.get(path)
                    if ap is not None:
                        done(dict(ap))
                        return
        elif dest == bar_status.BLUEZ:
            if method == "GetManagedObjects":
                done({p: {k: dict(v) for k, v in ifaces.items()} for p, ifaces in self.bt_objects.items()})
                return
            if method == "GetAll":
                target_iface = args[1][0]
                obj = self.bt_objects.get(path, {})
                if target_iface in obj:
                    done(dict(obj[target_iface]))
                    return
        if on_error is not None:
            on_error()


class _FakeParams:
    def __init__(self, payload):
        self._payload = payload

    def unpack(self):
        return self._payload


def _four_places(st):
    """A négy felületi hely (alsó sáv, felső sáv, gyorspanel, Beállítások) állapota egy pillanatképből."""
    snap = st.snapshot()
    ssid = snap["wifi_ssid"]
    sig = snap["wifi_signal"]
    w_on = snap["wifi_on"]
    wired = snap["wired"]
    connecting = bool(snap.get("wifi_connecting", False))
    state = netops.radio_state(bool(ssid), w_on, not wired, connecting=connecting)
    top = topbar.wifi_look(ssid, sig, state)
    tile = qs.wifi_tile_subtitle(bool(w_on), ssid, sig, connecting=connecting)
    settings_txt = netops.wifi_summary(ssid, sig, connecting=connecting)
    return {
        "bar": st.net,
        "top": (top.mode, top.text),
        "qs": tile,
        "settings": settings_txt,
        "snap": snap,
    }


class TestWifiReconnectBugAndUnifiedTruth(unittest.TestCase):
    """A 15:50-es hiba (újracsatlakozás közbeni köztes állapot törölte az SSID-t) és a négy hely egyezése."""

    def _make(self):
        glib = FakeGLib()
        bus = FakeSystemBus()
        changes = []
        st = bar_status.Status(lambda: changes.append(st.snapshot()))
        st.bus = object()
        st._call = bus.call
        return glib, bus, st, changes

    def test_intermediate_states_after_ap_set_do_not_leave_ssid_none(self):
        """A 15:50-es pontos forgatókönyv: ActiveAccessPoint megjön 50-es (config) állapotban, utána 70/80/90 -> 100.
        A régi kódban a 70/80/90 törölte az SSID-t, 100-nál nem kérdezte le újra -> sáv jó, felület 'Nincs kapcsolat'."""
        glib, bus, st, _changes = self._make()
        with mock.patch.object(bar_status, "GLib", glib):
            st._load_nm()
            self.assertEqual(st.snapshot()["wifi_ssid"], "TesztHalo")

            # WiFi megszakad (AP -> /, State -> 30)
            bus.ap_path = "/"
            bus.dev_state = 30
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device.Wireless", {"ActiveAccessPoint": "/"}, [])))
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": 30}, [])))
            glib.advance(5000)
            p = _four_places(st)
            self.assertEqual(p["bar"], ("wifi_off", True))
            self.assertEqual(p["top"], ("warn", "Nincs kapcsolat"))

            # Újracsatlakozás (ahogy a NetworkManager naplójában 15:48:22-kor történt):
            # 40 (prepare) -> 50 (config) -> AP megjelenik -> 70 (ip-config) -> 80 (ip-check) -> 90 (secondaries) -> 100 (activated)
            bus.dev_state = 40
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": 40}, [])))
            p = _four_places(st)
            self.assertEqual(p["top"][1], "Kapcsolódás…")
            self.assertEqual(p["qs"], "Kapcsolódás…")
            self.assertEqual(p["settings"], "Kapcsolódás…")
            self.assertFalse(p["bar"][1], "kapcsolódás közben az alsó sáv ne jelezzen hibát")

            bus.dev_state = 50
            bus.ap_path = "/ap/1"
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": 50}, [])))
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device.Wireless", {"ActiveAccessPoint": "/ap/1"}, [])))
            for mid in (70, 80, 90):
                bus.dev_state = mid
                st._nm_props(None, None, bus.dev_path, None, None,
                             _FakeParams((bar_status.NM + ".Device", {"State": mid}, [])))
            bus.dev_state = bar_status.CONNECTED
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": bar_status.CONNECTED}, [])))

            # Mind a négy hely azonnal a csatlakozott hálózatot mutassa!
            p = _four_places(st)
            self.assertEqual(p["snap"]["wifi_ssid"], "TesztHalo")
            self.assertEqual(p["bar"], ("halozat", False))
            self.assertEqual(p["top"], ("on", "TesztHalo"))
            self.assertEqual(p["qs"], "TesztHalo")
            self.assertEqual(p["settings"], "TesztHalo 76%")

    def test_short_1s_dropout_does_not_flicker_anywhere(self):
        """1 mp-es kiesés és visszatérés: egyik helyen sem villanhat fel a 'Nincs kapcsolat'."""
        glib, bus, st, changes = self._make()
        with mock.patch.object(bar_status, "GLib", glib):
            st._load_nm()
            changes.clear()
            bus.dev_state = 30
            bus.ap_path = "/"
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": 30}, [])))
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device.Wireless", {"ActiveAccessPoint": "/"}, [])))
            glib.advance(1000)
            # 1 mp után még mindig a régi kapcsolat látszik mindenhol
            p = _four_places(st)
            self.assertEqual(p["snap"]["wifi_ssid"], "TesztHalo")
            self.assertEqual(p["bar"], ("halozat", False))
            self.assertEqual(p["top"], ("on", "TesztHalo"))
            self.assertEqual(p["qs"], "TesztHalo")
            self.assertEqual(p["settings"], "TesztHalo 76%")

            # Visszatér 1 mp-nél
            bus.ap_path = "/ap/1"
            bus.dev_state = bar_status.CONNECTED
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device.Wireless", {"ActiveAccessPoint": "/ap/1"}, [])))
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": bar_status.CONNECTED}, [])))
            glib.advance(3000)
            # Egyetlen pillanatban sem ment ki None SSID
            self.assertTrue(all(s["wifi_ssid"] == "TesztHalo" for s in changes),
                            f"rövid kiesésnél nem villoghatott volna: {changes}")

    def test_dropout_5s_and_60s_and_switch_network_and_10_rapid_and_restart(self):
        """5 mp, 60 mp kiesés, hálózatváltás, 10 gyors váltás és jelzésforrás újraindulása: mindenhol egyezik."""
        glib, bus, st, _changes = self._make()
        with mock.patch.object(bar_status, "GLib", glib):
            st._load_nm()
            # 5 mp kiesés -> visszatérés
            for outage_ms in (5000, 60000):
                bus.dev_state = 30
                bus.ap_path = "/"
                st._nm_props(None, None, bus.dev_path, None, None,
                             _FakeParams((bar_status.NM + ".Device", {"State": 30}, [])))
                st._nm_props(None, None, bus.dev_path, None, None,
                             _FakeParams((bar_status.NM + ".Device.Wireless", {"ActiveAccessPoint": "/"}, [])))
                glib.advance(outage_ms)
                p = _four_places(st)
                self.assertEqual(p["bar"], ("wifi_off", True))
                self.assertEqual(p["top"], ("warn", "Nincs kapcsolat"))
                self.assertEqual(p["qs"], "Nincs hálózat")
                self.assertEqual(p["settings"], "Nincs kapcsolat")

                bus.ap_path = "/ap/1"
                bus.dev_state = bar_status.CONNECTED
                st._nm_props(None, None, bus.dev_path, None, None,
                             _FakeParams((bar_status.NM + ".Device.Wireless", {"ActiveAccessPoint": "/ap/1"}, [])))
                st._nm_props(None, None, bus.dev_path, None, None,
                             _FakeParams((bar_status.NM + ".Device", {"State": bar_status.CONNECTED}, [])))
                glib.advance(1000)
                p = _four_places(st)
                self.assertEqual(p["top"], ("on", "TesztHalo"))
                self.assertEqual(p["qs"], "TesztHalo")
                self.assertEqual(p["settings"], "TesztHalo 76%")
                self.assertEqual(p["bar"], ("halozat", False))

            # Másik hálózatra váltás
            bus.dev_state = 50
            bus.ap_path = "/ap/2"
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": 50}, [])))
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device.Wireless", {"ActiveAccessPoint": "/ap/2"}, [])))
            bus.dev_state = bar_status.CONNECTED
            st._nm_props(None, None, bus.dev_path, None, None,
                         _FakeParams((bar_status.NM + ".Device", {"State": bar_status.CONNECTED}, [])))
            glib.advance(1000)
            p = _four_places(st)
            self.assertEqual(p["top"], ("on", "MasikHalo"))
            self.assertEqual(p["qs"], "MasikHalo")
            self.assertEqual(p["settings"], "MasikHalo 62%")
            self.assertEqual(p["bar"], ("wifi_3", False))

            # 10 gyors váltás egymás után -> elcsendesedés után pontosan egyszer kérdez le valódi állapotot
            bus.calls.clear()
            for i in range(10):
                state = bar_status.CONNECTED if i % 2 else 50
                ap = "/ap/1" if i % 2 else "/"
                bus.dev_state = state
                bus.ap_path = ap
                st._nm_props(None, None, bus.dev_path, None, None,
                             _FakeParams((bar_status.NM + ".Device", {"State": state}, [])))
                glib.advance(50)
            # Valódi állapot a buszon: /ap/1, CONNECTED, de az AP-jelzést szándékosan nem küldtük el!
            bus.calls.clear()
            glib.advance(1500)
            self.assertTrue(bus.calls, "elcsendesedés után egyszer le kell kérdezni a valódi állapotot")
            p = _four_places(st)
            self.assertEqual(p["top"], ("on", "TesztHalo"))
            self.assertEqual(p["qs"], "TesztHalo")
            self.assertEqual(p["settings"], "TesztHalo 76%")
            self.assertEqual(p["bar"], ("halozat", False))
            # További 60 mp nyugalomban: 0 új lekérdezés (a 70 takarékossága megmarad)
            bus.calls.clear()
            glib.advance(60000)
            self.assertEqual(bus.calls, [], "nyugalomban nem szabad újra lekérdezni")

            # Jelzésforrás (NM) újraindulása
            st._nm_gone()
            self.assertFalse(st.snapshot()["nm_up"])
            st._load_nm()
            glib.advance(1000)
            p = _four_places(st)
            self.assertEqual(p["top"], ("on", "TesztHalo"))
            self.assertEqual(p["bar"], ("halozat", False))

    def test_bluetooth_loss_return_and_settled_refresh(self):
        """Bluetooth eszköz elvesztése, visszatérése és elcsendesedés utáni egyszeri lekérdezés."""
        glib, bus, st, _changes = self._make()
        with mock.patch.object(bar_status, "GLib", glib):
            st._load_bt()
            self.assertTrue(st.bt)
            self.assertEqual(st.snapshot()["bt_names"], ["TesztHangszoro"])

            # Elveszik
            bus.bt_objects["/org/bluez/hci0/dev_1"][bar_status.DEV1]["Connected"] = False
            st._bt_props(None, None, "/org/bluez/hci0/dev_1", None, None,
                         _FakeParams((bar_status.DEV1, {"Connected": False}, [])))
            self.assertFalse(st.bt)
            self.assertEqual(st.snapshot()["bt_names"], [])

            # Visszatér, de a név jelzése elmaradt -> elcsendesedés után GetManagedObjects helyrehozza
            st._bt_devs.clear()
            bus.bt_objects["/org/bluez/hci0/dev_1"][bar_status.DEV1]["Connected"] = True
            bus.calls.clear()
            st._bt_props(None, None, "/org/bluez/hci0/dev_1", None, None,
                         _FakeParams((bar_status.DEV1, {"Connected": True}, [])))
            glib.advance(1500)
            self.assertTrue(st.bt)
            self.assertEqual(st.snapshot()["bt_names"], ["TesztHangszoro"])
            self.assertTrue(any(m == "GetManagedObjects" for _d, _p, _i, m, _a in bus.calls))

            # Nyugalomban nincs több lekérdezés
            bus.calls.clear()
            glib.advance(60000)
            self.assertEqual(bus.calls, [])

    def test_audio_monitor_does_not_drop_trailing_notify(self):
        """AudioMonitor._notify ne dobja el az utolsó értesítést két gyors sink-váltás után."""
        hits = []
        mon = object.__new__(audio.AudioMonitor)
        mon._on_change = lambda: hits.append(1)
        mon._last_notify = 0.0
        mon._notify()
        mon._notify()
        self.assertEqual(len(hits), 2, "a második (végleges) hangerő-értesítést nem szabad eldobni")

    def test_launcher_propagates_connecting_and_audio_event_to_all_views(self):
        """A launcher a kapcsolódást, BT-t és hangerő-váltást is továbbítja a gyorspanelnek, felső sávnak és Beállításoknak."""
        glib = FakeGLib()
        env = {
            "os": os, "GLib": glib, "pth_netops": netops, "pth_topbar": topbar,
            "pth_volume_popover": __import__("volume_popover"),
            "pth_event_log": types.SimpleNamespace(log_event=lambda *_a, **_kw: None),
            "SETTINGS": {"audio": {}},
            "run_async": lambda cmd, done, *_a: done(0, "", ""),
        }
        fns = _load_class_methods(
            "launcher.py", "Launcher",
            ["_on_bar_status", "set_wifi_state", "_sync_radio_pills", "_on_audio_event", "_vol_read"],
            env,
        )
        qs_mock = types.SimpleNamespace(
            wifi_ssid=None, wifi_signal=0, wifi_enabled=True, wifi_connecting=False,
            bt_device="", bt_powered=False,
            is_visible=lambda: True, _sync_ui=mock.Mock(), on_audio_event=mock.Mock(),
        )
        net_cat = types.SimpleNamespace(on_status=mock.Mock())
        sf_mock = types.SimpleNamespace(refresh_rail=mock.Mock(), impl=lambda k: net_cat if k == "halozat" else None, current="halozat")
        tb_mock = types.SimpleNamespace(show=mock.Mock())
        st_wifi = types.SimpleNamespace(set_label=mock.Mock())
        st_vol = types.SimpleNamespace(set_label=mock.Mock())
        app = types.SimpleNamespace(
            _bar_status={}, _wired=False, _radio_on={"wifi": True, "bt": True}, _radio_asked=set(),
            wifi_state=(None, 0), _wifi_connecting=False, _bt_names=[], _vol_retry_src=0,
            volume=50, muted=False,
            net=net_model.NetModel(None, None),
            quick_settings=qs_mock, settings_frame=sf_mock, topbar=tb_mock,
            st_wifi=st_wifi, st_vol=st_vol,
            stack=types.SimpleNamespace(get_visible_child_name=lambda: "settings"),
            show_toast=mock.Mock(), set_bt_state=mock.Mock(), _poll_radios=mock.Mock(),
            apply_volume_ui=mock.Mock(),
        )
        for name, fn in fns.items():
            setattr(app, name, types.MethodType(fn, app))

        with mock.patch.dict(os.environ, {"PTH_TEST": ""}, clear=False):
            app._on_bar_status({
                "nm_up": True, "wifi_ssid": None, "wifi_signal": 0, "wifi_on": True,
                "wifi_connecting": True, "wired": False,
                "bt_up": True, "bt_on": True, "bt_names": [],
            })
            self.assertTrue(app._wifi_connecting)
            self.assertTrue(qs_mock.wifi_connecting)
            st_wifi.set_label.assert_called_with("Kapcsolódás…")
            last_wifi_look = next(c.args[1] for c in reversed(tb_mock.show.call_args_list) if c.args[0] == "wifi")
            self.assertEqual((last_wifi_look.mode, last_wifi_look.text), ("grey", "Kapcsolódás…"))
            net_cat.on_status.assert_called()

            # Hangkimenet-esemény frissíti a gyorspanelt is, és sikertelen wpctl után 1x újrapróbál
            app._on_audio_event()
            qs_mock.on_audio_event.assert_called_once()
            self.assertNotEqual(app._vol_retry_src, 0)
            glib.advance(600)
            self.assertEqual(app._vol_retry_src, 0)


if __name__ == "__main__":
    unittest.main()
