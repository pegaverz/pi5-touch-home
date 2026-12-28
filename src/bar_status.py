#!/usr/bin/env python3
"""Pi5 Touch Home – az alsó sáv kapcsolat-jelzései: WiFi vagy kábel, Bluetooth.

A NetworkManager és a BlueZ jelzéseiből (rendszer D-Bus) él, magától semmit nem kérdez le. A sáv folyamatában fut, így a
Kezdőlap újraindulása alatt is igaz marad. A döntés (`net_look`) GTK nélküli, egységteszttel fedett."""
import netops as pth_netops

try:
    from gi.repository import Gio, GLib
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gio = GLib = None

NM, NM_PATH = "org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager"
BLUEZ, DEV1 = "org.bluez", "org.bluez.Device1"
PROPS, OBJMAN = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"
WIFI_TYPE, CONNECTED = 2, 100
LOST_MS = 2500              # hálózatváltás közben ne villanjon fel a megszakadás
ICONS = {0: "wifi_0", 1: "wifi_1", 2: "wifi_2", 3: "wifi_3"}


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
    """`on_change()`: a `net` (lásd net_look) vagy a `bt` (van-e csatlakozott eszköz) más lett."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.net, self.bt = None, False
        self.bus = None
        self._root, self._dev, self._dev_path, self._ap_path, self._strength = {}, {}, None, None, 0
        self._linked, self._lost_src, self._asked = set(), 0, 0

    def start(self):
        Gio.bus_get(Gio.BusType.SYSTEM, None, self._got_bus)

    def _got_bus(self, _src, res):
        try:
            self.bus = Gio.bus_get_finish(res)
        except GLib.Error:
            return
        sub = self.bus.signal_subscribe
        none = Gio.DBusSignalFlags.NONE
        sub(NM, PROPS, "PropertiesChanged", None, None, none, self._nm_props)
        sub(NM, NM, "DeviceAdded", NM_PATH, None, none, lambda *_: self._find_device())
        sub(NM, NM, "DeviceRemoved", NM_PATH, None, none, lambda *_: self._find_device())
        sub(BLUEZ, PROPS, "PropertiesChanged", None, DEV1, none, self._bt_props)
        sub(BLUEZ, OBJMAN, "InterfacesRemoved", None, None, none, self._bt_removed)
        for name, seen, gone in ((NM, self._load_nm, self._nm_gone), (BLUEZ, self._load_bt, self._bt_gone)):
            Gio.bus_watch_name_on_connection(self.bus, name, Gio.BusNameWatcherFlags.NONE,
                                             lambda *_a, f=seen: f(), lambda *_a, f=gone: f())

    def _call(self, dest, path, iface, method, args, done, on_error=None):
        def finish(bus, res):
            try:
                got = bus.call_finish(res).unpack()
            except GLib.Error:
                if on_error is not None:
                    on_error()
                return
            done(*got)
        self.bus.call(dest, path, iface, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, 5000, None, finish)

    def _get_all(self, path, iface, done):
        self._call(NM, path, PROPS, "GetAll", GLib.Variant("(s)", (iface,)), done)

    # ---- hálózat
    def _load_nm(self):
        self._get_all(NM_PATH, NM, self._root_known)
        self._find_device()

    def _nm_gone(self):
        self._root, self._dev, self._dev_path, self._ap_path = {}, {}, None, None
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
        ap = props.get("ActiveAccessPoint")
        if ap is not None and ap != self._ap_path:
            self._ap_path = ap
            if ap != "/":
                self._get_all(ap, NM + ".AccessPoint", lambda got: self._ap_props(ap, got))
        self._sync()

    def _ap_props(self, path, props):
        if path == self._ap_path and "Strength" in props:
            self._strength = props["Strength"]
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
        up = self._dev.get("State") == CONNECTED and self._ap_path not in (None, "/")
        look = net_look(wired, self._dev_path is not None and "State" in self._dev, self._root.get("WirelessEnabled"),
                        up, self._strength)
        if self._lost_src:
            if look is not None and look[1]:
                return
            GLib.source_remove(self._lost_src)
            self._lost_src = 0
        if look is not None and look[1] and self.net is not None and not self.net[1]:
            self._lost_src = GLib.timeout_add(LOST_MS, self._lost, look)
            return
        self._show(look)

    def _lost(self, look):
        self._lost_src = 0
        self._show(look)
        return False

    def _show(self, look):
        if look != self.net:
            self.net = look
            self.on_change()

    # ---- Bluetooth
    def _load_bt(self):
        def known(objects):
            self._linked = {p for p, ifaces in objects.items() if ifaces.get(DEV1, {}).get("Connected")}
            self._sync_bt()
        self._call(BLUEZ, "/", OBJMAN, "GetManagedObjects", None, known)

    def _bt_gone(self):
        self._linked = set()
        self._sync_bt()

    def _bt_props(self, _bus, _sender, path, _iface, _signal, params):
        _name, props, _gone = params.unpack()
        if "Connected" in props:
            (self._linked.add if props["Connected"] else self._linked.discard)(path)
            self._sync_bt()

    def _bt_removed(self, _bus, _sender, _path, _iface, _signal, params):
        path, ifaces = params.unpack()
        if DEV1 in ifaces:
            self._linked.discard(path)
            self._sync_bt()

    def _sync_bt(self):
        if bool(self._linked) != self.bt:
            self.bt = bool(self._linked)
            self.on_change()
