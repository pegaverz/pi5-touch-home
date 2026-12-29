#!/usr/bin/env python3
"""Pi5 Touch Home – közös kapcsolat-jelzések: WiFi vagy kábel, Bluetooth.

A NetworkManager és a BlueZ jelzéseiből (rendszer D-Bus) él, magától semmit nem kérdez le. A sáv folyamatában fut, így a
Kezdőlap újraindulása alatt is igaz marad, és ugyanezt a pillanatképet adja tovább a Kezdőlapnak (nem fut két külön
figyelő). Ha a D-Bus vagy a szolgáltatások újraindulnak, magától újrakapcsolódik és egyszer lekérdezi az állapotot.
A döntés (`net_look`, `decode_ssid`) GTK nélküli, egységteszttel fedett."""
import netops as pth_netops

try:
    from gi.repository import Gio, GLib
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gio = GLib = None

NM, NM_PATH = "org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager"
BLUEZ, DEV1, ADAPTER1 = "org.bluez", "org.bluez.Device1", "org.bluez.Adapter1"
PROPS, OBJMAN = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"
WIFI_TYPE, CONNECTED = 2, 100
LOST_MS = 2500              # hálózatváltás közben ne villanjon fel a megszakadás
RECONNECT_MS = 1500         # D-Bus megszakadás után ennyi múlva kapcsolódik újra
ICONS = {0: "wifi_0", 1: "wifi_1", 2: "wifi_2", 3: "wifi_3"}


def decode_ssid(raw):
    """A NetworkManager AccessPoint Ssid (bájttömb) értékének dekódolása, vagy None."""
    if not raw:
        return None
    try:
        if isinstance(raw, (bytes, bytearray)):
            s = bytes(raw).decode("utf-8", "replace").strip("\x00").strip()
        elif isinstance(raw, str):
            s = raw.strip("\x00").strip()
        else:
            s = bytes(int(b) & 0xFF for b in raw).decode("utf-8", "replace").strip("\x00").strip()
    except (TypeError, ValueError):
        return None
    return s or None


def net_look(wired, has_wifi, enabled, connected, strength):
    """(ikon, figyelmeztető-e), vagy None, ha nincs mit mutatni."""
    if wired:
        return "net_cable", False
    if not has_wifi:
        return None
    if connected:
        return ICONS.get(pth_netops.signal_bars(strength), "halozat"), False
    return "wifi_off", bool(enabled)


class Status:
    """`on_change()`: a `net`, a `bt` vagy a `snapshot()` (WiFi név/jelerősség/rádió, BT nevek/rádió) más lett."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.net, self.bt = None, False
        self.bus = None
        self._root, self._dev, self._dev_path, self._ap_path = {}, {}, None, None
        self._ssid, self._strength = None, 0
        self._nm_up, self._bt_up = False, False
        self._linked, self._bt_devs, self._bt_adapters = set(), {}, {}
        self._lost_src, self._asked, self._reconnect_src = 0, 0, 0
        self._last_snap = None

    def start(self):
        self._reconnect_src = 0
        Gio.bus_get(Gio.BusType.SYSTEM, None, self._got_bus)

    def _schedule_reconnect(self):
        if GLib is None or self._reconnect_src:
            return
        self._reconnect_src = GLib.timeout_add(RECONNECT_MS, self._retry_bus)

    def _retry_bus(self):
        self._reconnect_src = 0
        self.start()
        return False

    def _on_bus_closed(self, *_a):
        self.bus = None
        self._nm_gone()
        self._bt_gone()
        self._schedule_reconnect()

    def _got_bus(self, _src, res):
        try:
            self.bus = Gio.bus_get_finish(res)
        except GLib.Error:
            self._schedule_reconnect()
            return
        self.bus.connect("closed", self._on_bus_closed)
        sub = self.bus.signal_subscribe
        none = Gio.DBusSignalFlags.NONE
        sub(NM, PROPS, "PropertiesChanged", None, None, none, self._nm_props)
        sub(NM, NM, "DeviceAdded", NM_PATH, None, none, lambda *_: self._find_device())
        sub(NM, NM, "DeviceRemoved", NM_PATH, None, none, lambda *_: self._find_device())
        sub(BLUEZ, PROPS, "PropertiesChanged", None, DEV1, none, self._bt_props)
        sub(BLUEZ, PROPS, "PropertiesChanged", None, ADAPTER1, none, self._bt_adapter_props)
        sub(BLUEZ, OBJMAN, "InterfacesAdded", None, None, none, self._bt_added)
        sub(BLUEZ, OBJMAN, "InterfacesRemoved", None, None, none, self._bt_removed)
        for name, seen, gone in ((NM, self._load_nm, self._nm_gone), (BLUEZ, self._load_bt, self._bt_gone)):
            Gio.bus_watch_name_on_connection(self.bus, name, Gio.BusNameWatcherFlags.NONE,
                                             lambda *_a, f=seen: f(), lambda *_a, f=gone: f())

    def _call(self, dest, path, iface, method, args, done, on_error=None):
        if self.bus is None:
            if on_error is not None:
                on_error()
            return

        def finish(bus, res):
            try:
                got = bus.call_finish(res).unpack()
            except GLib.Error:
                if on_error is not None:
                    on_error()
                return
            done(*got)
        self.bus.call(dest, path, iface, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, 5000, None, finish)

    def _get_all(self, path, iface, done, dest=NM):
        self._call(dest, path, PROPS, "GetAll", GLib.Variant("(s)", (iface,)), done)

    # ---- pillanatkép a Kezdőlapnak
    def _wifi_connected(self):
        return self._dev.get("State") == CONNECTED and self._ap_path not in (None, "/")

    def _bt_connected_names(self):
        return [d["name"] for _p, d in sorted(self._bt_devs.items()) if d.get("connected") and d.get("name")]

    def snapshot(self):
        up = self._wifi_connected()
        w_on = self._root.get("WirelessEnabled") if self._nm_up else None
        if w_on is not None:
            w_on = bool(w_on)
        bt_on = None
        if self._bt_up:
            bt_on = any(self._bt_adapters.values()) if self._bt_adapters else False
        return {
            "nm_up": bool(self._nm_up),
            "wifi_ssid": self._ssid if up else None,
            "wifi_signal": int(self._strength) if up else 0,
            "wifi_on": w_on,
            "wired": bool(str(self._root.get("PrimaryConnectionType") or "").startswith("802-3")),
            "bt_up": bool(self._bt_up),
            "bt_on": bt_on,
            "bt_names": self._bt_connected_names(),
        }

    def _emit_change(self):
        self._last_snap = self.snapshot()
        self.on_change()

    def _notify_snap_if_changed(self):
        snap = self.snapshot()
        if snap != self._last_snap:
            self._last_snap = snap
            self.on_change()

    # ---- hálózat
    def _load_nm(self):
        self._nm_up = True
        self._get_all(NM_PATH, NM, self._root_known)
        self._find_device()

    def _nm_gone(self):
        self._nm_up = False
        self._root, self._dev, self._dev_path, self._ap_path = {}, {}, None, None
        self._ssid, self._strength = None, 0
        self._sync()

    def _root_known(self, props):
        self._root = {k: props.get(k) for k in ("PrimaryConnectionType", "WirelessEnabled")}
        self._sync()

    def _find_device(self):
        """Az első WiFi-eszköz megkeresése; csak az eszközök változásakor fut."""
        self._asked += 1
        ask = self._asked
        found = []

        def devices(paths):
            left = [len(paths)]

            def one(path, kind=None):
                left[0] -= 1
                if kind == WIFI_TYPE:
                    found.append(path)
                if not left[0] and ask == self._asked:
                    self._use_device(sorted(found)[0] if found else None)
            if not paths:
                if ask == self._asked:
                    self._use_device(None)
                return
            for path in paths:
                self._call(NM, path, PROPS, "Get", GLib.Variant("(ss)", (NM + ".Device", "DeviceType")),
                           lambda kind, p=path: one(p, kind), on_error=lambda p=path: one(p, None))
        self._call(NM, NM_PATH, NM, "GetDevices", None, devices)

    def _use_device(self, path):
        self._dev_path, self._dev, self._ap_path = path, {}, None
        self._ssid, self._strength = None, 0
        if path is None:
            self._sync()
            return
        self._get_all(path, NM + ".Device", lambda props: self._device_props(path, props))
        self._get_all(path, NM + ".Device.Wireless", lambda props: self._device_props(path, props))

    def _device_props(self, path, props):
        if path != self._dev_path:
            return
        if "State" in props:
            self._dev["State"] = props["State"]
            if props["State"] != CONNECTED:
                self._ssid, self._strength = None, 0
        ap = props.get("ActiveAccessPoint")
        if ap is not None and ap != self._ap_path:
            self._ap_path = ap
            if ap == "/":
                self._ssid, self._strength = None, 0
            else:
                self._get_all(ap, NM + ".AccessPoint", lambda got: self._ap_props(ap, got))
        self._sync()

    def _ap_props(self, path, props):
        if path != self._ap_path:
            return
        changed = False
        if "Strength" in props:
            self._strength = int(props["Strength"] or 0)
            changed = True
        if "Ssid" in props:
            self._ssid = decode_ssid(props["Ssid"])
            changed = True
        if changed:
            self._sync()

    def _nm_props(self, _bus, _sender, path, _iface, _signal, params):
        iface, props, _gone = params.unpack()
        if iface == NM and path == NM_PATH:
            mine = {k: props[k] for k in ("PrimaryConnectionType", "WirelessEnabled") if k in props}
            if mine:
                self._root.update(mine)
                self._sync()
        elif iface.startswith(NM + ".Device"):
            self._device_props(path, props)
        elif iface == NM + ".AccessPoint":
            self._ap_props(path, props)

    def _sync(self):
        wired = str(self._root.get("PrimaryConnectionType") or "").startswith("802-3")
        up = self._wifi_connected()
        look = net_look(wired, self._dev_path is not None and "State" in self._dev, self._root.get("WirelessEnabled"),
                        up, self._strength)
        if self._lost_src:
            if look is not None and look[1]:
                self._notify_snap_if_changed()
                return
            if GLib is not None:
                GLib.source_remove(self._lost_src)
            self._lost_src = 0
        if look is not None and look[1] and self.net is not None and not self.net[1] and GLib is not None:
            self._lost_src = GLib.timeout_add(LOST_MS, self._lost, look)
            self._notify_snap_if_changed()
            return
        self._show(look)

    def _lost(self, look):
        self._lost_src = 0
        self._show(look)
        return False

    def _show(self, look):
        if look != self.net:
            self.net = look
            self._emit_change()
        else:
            self._notify_snap_if_changed()

    # ---- Bluetooth
    @staticmethod
    def _dev_name(props):
        return str(props.get("Alias") or props.get("Name") or props.get("Address") or "").strip()

    def _bt_apply_objects(self, objects):
        self._bt_adapters = {}
        self._bt_devs = {}
        self._linked = set()
        for p, ifaces in (objects or {}).items():
            if ADAPTER1 in ifaces:
                self._bt_adapters[p] = bool(ifaces[ADAPTER1].get("Powered", False))
            if DEV1 in ifaces:
                dprops = ifaces[DEV1]
                conn = bool(dprops.get("Connected", False))
                self._bt_devs[p] = {"connected": conn, "name": self._dev_name(dprops)}
                if conn:
                    self._linked.add(p)
        self._sync_bt()

    def _load_bt(self):
        self._bt_up = True
        self._call(BLUEZ, "/", OBJMAN, "GetManagedObjects", None, self._bt_apply_objects)

    def _bt_gone(self):
        self._bt_up = False
        self._linked = set()
        self._bt_devs = {}
        self._bt_adapters = {}
        self._sync_bt()

    def _bt_dev_loaded(self, path, props):
        cur = self._bt_devs.setdefault(path, {"connected": False, "name": ""})
        if "Connected" in props:
            cur["connected"] = bool(props["Connected"])
            (self._linked.add if cur["connected"] else self._linked.discard)(path)
        nm = self._dev_name(props)
        if nm:
            cur["name"] = nm
        self._sync_bt()

    def _bt_props(self, _bus, _sender, path, _iface, _signal, params):
        _name, props, _gone = params.unpack()
        cur = self._bt_devs.setdefault(path, {"connected": False, "name": ""})
        changed = False
        if "Connected" in props:
            cur["connected"] = bool(props["Connected"])
            (self._linked.add if cur["connected"] else self._linked.discard)(path)
            changed = True
        if "Alias" in props or "Name" in props:
            nm = self._dev_name(props)
            if nm and nm != cur["name"]:
                cur["name"] = nm
                changed = True
        if cur["connected"] and not cur["name"]:
            self._get_all(path, DEV1, lambda got, p=path: self._bt_dev_loaded(p, got), dest=BLUEZ)
        if changed:
            self._sync_bt()

    def _bt_adapter_props(self, _bus, _sender, path, _iface, _signal, params):
        _name, props, _gone = params.unpack()
        if "Powered" in props:
            self._bt_adapters[path] = bool(props["Powered"])
            self._sync_bt()

    def _bt_added(self, _bus, _sender, _path, _iface, _signal, params):
        path, ifaces = params.unpack()
        changed = False
        if ADAPTER1 in ifaces:
            self._bt_adapters[path] = bool(ifaces[ADAPTER1].get("Powered", False))
            changed = True
        if DEV1 in ifaces:
            dprops = ifaces[DEV1]
            conn = bool(dprops.get("Connected", False))
            self._bt_devs[path] = {"connected": conn, "name": self._dev_name(dprops)}
            (self._linked.add if conn else self._linked.discard)(path)
            changed = True
        if changed:
            self._sync_bt()

    def _bt_removed(self, _bus, _sender, _path, _iface, _signal, params):
        path, ifaces = params.unpack()
        changed = False
        if DEV1 in ifaces:
            self._linked.discard(path)
            if path in self._bt_devs:
                self._bt_devs.pop(path, None)
                changed = True
        if ADAPTER1 in ifaces and path in self._bt_adapters:
            self._bt_adapters.pop(path, None)
            changed = True
        if changed:
            self._sync_bt()

    def _sync_bt(self):
        if bool(self._linked) != self.bt:
            self.bt = bool(self._linked)
            self._emit_change()
        else:
            self._notify_snap_if_changed()
