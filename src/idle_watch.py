#!/usr/bin/env python3
"""Pi5 Touch Home – tétlenség-figyelő a kompozitor jelzéséből (ext_idle_notifier_v1).

A labwc szól, ha adott ideje nem volt érintés, egér- vagy billentyűhasználat, és akkor is,
amikor újra van: közben nincs lekérdezés, a várakozás 0% processzor. Két jelzésfajta:
  - "input": csak a valódi bemenetet nézi (get_input_idle_notification, v2),
  - "awake": az ébren tartó kérést is (videót lejátszó böngésző, mpv); ha ez nem lesz tétlen,
    miközben bemenet nincs, akkor valamelyik ablak épp lejátszik.
GTK nélkül importálható és unittesztelhető.
"""
import os
import socket
import struct

import toplevels as pth_toplevels

IFACE = "ext_idle_notifier_v1"
_msg = pth_toplevels._wl_msg


class IdleWatch:
    """Egy Wayland-kapcsolat, névvel azonosított tétlenségi jelzésekkel.

    on_event(név, idle): idle=True, ha letelt az idő, False, ha újra van tevékenység.
    """

    def __init__(self, on_event, socket_path=None):
        self.on_event = on_event
        self.socket_path = socket_path
        self.sock = None
        self.version = 0
        self.idle = {}            # név → bool
        self._ids = {}            # név → objektumazonosító
        self._names = {}          # objektumazonosító → név
        self._buf = bytearray()
        self._next = 2
        self._notifier = 0
        self._seat = 0

    # ------------------------------------------------------------ kapcsolat
    def _path(self):
        if self.socket_path:
            return self.socket_path
        rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        disp = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        return disp if os.path.isabs(disp) else os.path.join(rdir, disp)

    def _new_id(self):
        oid = self._next
        self._next += 1
        return oid

    def connect(self, timeout=1.5):
        """Igaz, ha a kompozitor tudja a tétlenségi jelzést."""
        self.close()
        self._next = 2
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(self._path())
            reg, sync = self._new_id(), self._new_id()
            sock.sendall(_msg(1, 1, struct.pack("<I", reg)) + _msg(1, 0, struct.pack("<I", sync)))
            found, done, buf = {}, False, bytearray()
            while not done:
                chunk = sock.recv(8192)
                if not chunk:
                    raise OSError("a kompozitor bontotta a kapcsolatot")
                buf.extend(chunk)
                for oid, op, body in self._take(buf):
                    if oid == reg and op == 0:
                        name = struct.unpack_from("<I", body, 0)[0]
                        iface, off = pth_toplevels._unpack_str(body, 4)
                        ver = struct.unpack_from("<I", body, off)[0]
                        found.setdefault(iface, (name, ver))
                    elif oid == sync:
                        done = True
            if IFACE not in found or "wl_seat" not in found:
                sock.close()
                return False
            self._notifier, self._seat = self._new_id(), self._new_id()
            self.version = min(found[IFACE][1], 2)
            sock.sendall(
                self._bind(reg, found[IFACE][0], IFACE, self.version, self._notifier)
                + self._bind(reg, found["wl_seat"][0], "wl_seat", 1, self._seat))
        except OSError:
            sock.close()
            raise
        sock.setblocking(False)
        self.sock = sock
        return True

    @staticmethod
    def _bind(reg, name, iface, version, oid):
        return _msg(reg, 0, struct.pack("<I", name) + pth_toplevels._pack_str(iface)
                    + struct.pack("<II", version, oid))

    def close(self):
        sock, self.sock = self.sock, None
        self._ids.clear()
        self._names.clear()
        self.idle.clear()
        self._buf.clear()
        if sock is not None:
            sock.close()

    # ------------------------------------------------------------ jelzések
    def watch(self, name, timeout_ms, kind="input"):
        """Jelzés kérése (azonos névnél a régi megszűnik). False, ha nincs kapcsolat."""
        self.unwatch(name)
        if self.sock is None:
            return False
        oid = self._new_id()
        # v1-es kompozitoron csak a közös jelzés van: ott lejátszás alatt nem lesz tétlen
        op = 2 if kind == "input" and self.version >= 2 else 1
        self._ids[name], self._names[oid], self.idle[name] = oid, name, False
        return self._send(_msg(self._notifier, op,
                               struct.pack("<III", oid, max(1, int(timeout_ms)), self._seat)))

    def unwatch(self, name):
        oid = self._ids.pop(name, None)
        self.idle.pop(name, None)
        if oid is not None:
            self._names.pop(oid, None)
            self._send(_msg(oid, 0))

    def _send(self, data):
        if self.sock is None:
            return False
        try:
            self.sock.sendall(data)
            return True
        except OSError:
            return False

    @staticmethod
    def _take(buf):
        """A teljes üzenetek kivétele a pufferből: [(objektum, művelet, törzs)]."""
        out, i = [], 0
        while i + 8 <= len(buf):
            oid, sop = struct.unpack_from("<II", buf, i)
            size = sop >> 16
            if size < 8 or i + size > len(buf):
                break
            out.append((oid, sop & 0xFFFF, bytes(buf[i + 8:i + size])))
            i += size
        del buf[:i]
        return out

    def pump(self):
        """A beérkezett jelzések feldolgozása; False, ha a kapcsolat megszakadt."""
        if self.sock is None:
            return False
        while True:
            try:
                chunk = self.sock.recv(4096)
            except BlockingIOError:
                break
            except OSError:
                return False
            if not chunk:
                return False
            self._buf.extend(chunk)
        for oid, op, _body in self._take(self._buf):
            if oid == 1 and op == 0:      # wl_display.error
                return False
            name = self._names.get(oid)
            if name is None or op not in (0, 1):
                continue
            self.idle[name] = op == 0
            self.on_event(name, op == 0)
        return True
