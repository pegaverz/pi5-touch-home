#!/usr/bin/env python3
"""Pi5 Touch Home – Wayland proxy és sima animáció a squeekboard billentyűzethez.

Feladatai:
  1. A squeekboard zwlr_layer_surface_v1.set_exclusive_zone kérését 0-ra írja felül,
     így a labwc nem zsugorítja át a Kezdőlapot és a maximalizált appokat, és nem
     keletkezik 0,5 mp-es fekete kompozitor-rés nyitáskor/záráskor.
  2. Saját másodlagos Wayland-kapcsolaton (wl_shm memfd) ~160 ms-os alulról felfelé /
     lefelé csúszó animációt játszik a billentyűzet utolsó renderelt képéből,
     anélkül, hogy az alsó navigációs sávot (waybar) lefedné.
  3. Normál Linux / Chromium / PWA ablakoknál (amelyeknél a belső tartalom alul
     takarásba kerülhet) az animáció takarásában méretezi át és állítja vissza az
     ablakot (W-C-A-k / W-C-A-j), így sem fekete, sem fehér villanás nem látszik.
     A Launcher és a Waydroid (hwcomposer) mérete érintetlen marad.
"""
import array
import collections
import mmap
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import design as pth_design
    import display as pth_display
    import event_log as pth_event_log
    import settings as pth_settings
    import toplevels as pth_toplevels
except Exception:  # pragma: no cover - izolált tesztben opcionális
    pth_design = pth_display = pth_event_log = pth_settings = pth_toplevels = None


OPEN_ANIM_S = 0.165
CLOSE_ANIM_S = 0.155
SWAP_HOLD_S = 0.025
PROBE_CUTOFF_S = 0.08
AVOID_RESTORE_TIMEOUT_S = 0.24
AVOID_RESTORE_MIN_S = 0.14
KB_SHARE_FALLBACK = 0.50

# Wayland opkódok
WL_DISPLAY_ID = 1
WL_DISPLAY_SYNC = 0
WL_DISPLAY_GET_REGISTRY = 1
WL_REGISTRY_BIND = 0
WL_REGISTRY_EV_GLOBAL = 0

WL_COMPOSITOR_CREATE_SURFACE = 0
WL_COMPOSITOR_CREATE_REGION = 1
WL_SHM_CREATE_POOL = 0
WL_SHM_POOL_CREATE_BUFFER = 0
WL_SHM_POOL_DESTROY = 1
WL_SHM_POOL_RESIZE = 2
WL_BUFFER_DESTROY = 0

WL_SURFACE_DESTROY = 0
WL_SURFACE_ATTACH = 1
WL_SURFACE_DAMAGE = 2
WL_SURFACE_SET_OPAQUE_REGION = 4
WL_SURFACE_SET_INPUT_REGION = 5
WL_SURFACE_COMMIT = 6
WL_SURFACE_DAMAGE_BUFFER = 9

WL_REGION_DESTROY = 0

LAYER_SHELL_GET_LAYER_SURFACE = 0
LAYER_SURFACE_SET_SIZE = 0
LAYER_SURFACE_SET_ANCHOR = 1
LAYER_SURFACE_SET_EXCLUSIVE_ZONE = 2
LAYER_SURFACE_SET_MARGIN = 3
LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY = 4
LAYER_SURFACE_ACK_CONFIGURE = 6
LAYER_SURFACE_DESTROY = 7
LAYER_SURFACE_EV_CONFIGURE = 0

ANCHOR_BOTTOM_LR = 14  # BOTTOM(2) | LEFT(4) | RIGHT(8)
LAYER_TOP = 2


def wl_msg(obj_id, op, payload=b""):
    """Wayland vezetékes üzenet összeállítása (8 bájtos fejléc + 4-re igazított payload)."""
    sz = 8 + len(payload)
    return struct.pack("<II", obj_id, (sz << 16) | (op & 0xFFFF)) + payload


def wl_str(text):
    """Wayland string kódolása (<I hossz + NUL + 4 bájtos padding)."""
    b = text.encode("utf-8") + b"\x00"
    pad = (-len(b)) & 3
    return struct.pack("<I", len(b)) + b + (b"\x00" * pad)


def iter_wl_messages(buf):
    """Teljes Wayland-csomagok kinyerése a nyers bájtpufferből.

    Visszaad: (packets_list, remaining_bytes).
    """
    packets = []
    pos = 0
    n = len(buf)
    while n - pos >= 8:
        obj_id, size_op = struct.unpack_from("<II", buf, pos)
        size = size_op >> 16
        op = size_op & 0xFFFF
        if size < 8 or (size & 3) != 0:
            raise ValueError(f"érvénytelen Wayland csomagméret: {size} (oid={obj_id}, op={op})")
        if n - pos < size:
            break
        packets.append((obj_id, op, buf[pos:pos + size]))
        pos += size
    return packets, buf[pos:]


def patch_exclusive_zone(pkt, zone=0):
    """Felülírja egy zwlr_layer_surface_v1.set_exclusive_zone csomag zónaértékét."""
    if len(pkt) != 12:
        return pkt
    return pkt[:8] + struct.pack("<i", int(zone))


def parse_registry_global(pkt):
    """Kinyeri a (name, interface, version) hármast egy wl_registry.global eseményből."""
    if len(pkt) < 20:
        return None
    name, slen = struct.unpack_from("<II", pkt, 8)
    if slen == 0 or 16 + slen > len(pkt):
        return None
    iface = pkt[16:16 + slen - 1].decode("utf-8", "replace")
    aligned = (slen + 3) & ~3
    if 16 + aligned + 4 > len(pkt):
        return None
    ver = struct.unpack_from("<I", pkt, 16 + aligned)[0]
    return name, iface, ver


def parse_registry_bind(pkt):
    """Kinyeri a (name, new_id) párt egy wl_registry.bind kérésből."""
    if len(pkt) < 24:
        return None
    name = struct.unpack_from("<I", pkt, 8)[0]
    new_id = struct.unpack_from("<I", pkt, len(pkt) - 4)[0]
    return name, new_id


def ease_out_cubic(t):
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def ease_in_cubic(t):
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (t ** 3)


def visible_slide_height(kb_h, progress, opening=True):
    """Kiszámítja az aktuálisan látható billentyűzet-magasságot (px) a csúszáshoz."""
    if kb_h <= 0:
        return 0
    e = ease_out_cubic(progress) if opening else ease_in_cubic(progress)
    return max(0, min(int(kb_h), round(int(kb_h) * e)))


def should_avoid_window(win):
    """Eldönti egy aktív toplevel ablakról, hogy az OSK-hoz át kell-e méretezni.

    A Launchert és a Waydroidot sosem méretezzük át (a Launcher maga gördül, a Waydroid
    hwcomposer pedig ~450 ms fekete villanást és 220dp-s sávosodást okoz átméretezéskor).
    """
    if not isinstance(win, dict):
        return False
    aid = str(win.get("app_id") or "")
    if not aid or win.get("minimized") or win.get("fullscreen"):
        return False
    if "pi5touchhome.Launcher" in aid or "pi5touchhome.Splitter" in aid:
        return False
    if pth_toplevels is not None and pth_toplevels.is_android_app_id(aid):
        return False
    if aid.lower().startswith("waydroid"):
        return False
    return bool(win.get("maximized"))


def splitter_running():
    """Igaz, ha az osztó (splitter.py) fut: akkor ő helyezi el az ablakokat, az OSK nem méretez."""
    try:
        import splitter as pth_splitter
        return bool(pth_splitter.is_running())
    except Exception:
        return False


def still_shrunk(cur_size, orig_size, tol=8, min_drop=40):
    """Igaz, ha az ablak még abban az OSK-zsugorított állapotban van, amibe mi tettük:
    a szélessége a régi (a W-C-A-k teljes szélességet tart), a magassága érezhetően kisebb.

    Ha közben más méretezte át (osztó: fél szélesség, felhasználó: maximalizálás vagy
    húzás), a visszaállítás (W-C-A-j = Maximize) már ártana, ezért elmarad."""
    if not cur_size or not orig_size:
        return False
    cw, ch = int(cur_size[0]), int(cur_size[1])
    ow, oh = int(orig_size[0]), int(orig_size[1])
    if ow <= 0 or oh <= 0:
        return False
    return abs(cw - ow) <= tol and ch <= oh - min_drop


def animations_enabled():
    """Igaz, ha a felhasználói beállításokban az animációk engedélyezve vannak."""
    if pth_settings is None:
        return True
    try:
        cfg = pth_settings.load()
        return bool((cfg.get("display") or {}).get("animations", True))
    except Exception:
        return True


def _create_memfd(size, name="pth-osk-anim"):
    if hasattr(os, "memfd_create"):
        fd = os.memfd_create(name)
        os.ftruncate(fd, size)
        return fd
    f = tempfile.TemporaryFile()
    fd = os.dup(f.fileno())
    f.close()
    os.ftruncate(fd, size)
    return fd


def _recv_wl(sock):
    fds = []
    data, ancdata, _flags, _addr = sock.recvmsg(65536, socket.CMSG_SPACE(64 * 4))
    for level, ctype, cdata in ancdata:
        if level == socket.SOL_SOCKET and ctype == socket.SCM_RIGHTS:
            arr = array.array("i")
            arr.frombytes(cdata[:len(cdata) - (len(cdata) % arr.itemsize)])
            fds.extend(arr)
    return data, fds


def _send_wl(sock, data, fds=()):
    if not data and not fds:
        return
    anc = []
    if fds:
        arr = array.array("i", fds)
        anc.append((socket.SOL_SOCKET, socket.SCM_RIGHTS, arr))
    view = memoryview(data)
    sent = sock.sendmsg([view], anc)
    while sent < len(data):
        sent += sock.send(view[sent:])


def _render_slide_frame(dst_mv, dst_off, src_bytes, width, kb_h, stride, vis_h):
    """Kitölti a memfd puffert: felül (kb_h - vis_h) átlátszó sor, alatta a billentyűzet teteje."""
    vis_h = max(0, min(int(kb_h), int(vis_h)))
    total = kb_h * stride
    if vis_h <= 0:
        dst_mv[dst_off:dst_off + total] = b"\x00" * total
        return
    pad_bytes = (kb_h - vis_h) * stride
    if pad_bytes > 0:
        dst_mv[dst_off:dst_off + pad_bytes] = b"\x00" * pad_bytes
    copy_bytes = vis_h * stride
    if len(src_bytes) >= copy_bytes:
        dst_mv[dst_off + pad_bytes:dst_off + total] = src_bytes[:copy_bytes]


class AnimClient:
    """Másodlagos Wayland kliens a billentyűzet 60 FPS-es fel/le csúszó animációjához."""

    def __init__(self, real_display):
        self.real_display = real_display
        self.sock = None
        self.buf = b""
        self.next_id = 2
        self.globals = {}
        self.compositor_id = None
        self.shm_id = None
        self.layer_shell_id = None
        self.empty_region_id = None
        self.memfd = -1
        self.mm = None
        self.mm_size = 0
        self.pool_id = None
        self.buf_ids = [None, None]
        self.buf_w = 0
        self.buf_h = 0
        self.buf_stride = 0
        self.buf_idx = 0
        self.surf_id = None
        self.ls_id = None
        self.configured = False
        self.pending_vis_h = None
        self.pending_on_mapped = None
        self.src_frame = None
        self.sync_cbs = {}
        self._retry_after = 0.0
        self._retry_delay = 0.5

    def _alloc(self):
        oid = self.next_id
        self.next_id += 1
        return oid

    def connect(self):
        self._disconnect(fire_callbacks=False)
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        path = self.real_display if os.path.isabs(self.real_display) else os.path.join(rt, self.real_display)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(path)
        except OSError:
            s.close()
            raise
        self.sock = s
        reg_id = self._alloc()
        sync_id = self._alloc()
        self.sync_cbs[sync_id] = "init"
        _send_wl(s, wl_msg(WL_DISPLAY_ID, WL_DISPLAY_GET_REGISTRY, struct.pack("<I", reg_id))
                 + wl_msg(WL_DISPLAY_ID, WL_DISPLAY_SYNC, struct.pack("<I", sync_id)))
        deadline = time.monotonic() + 2.0
        while self.sock is not None and time.monotonic() < deadline and "init" in self.sync_cbs.values():
            if not self.pump(timeout=0.1):
                break
        if self.sock is None:
            raise OSError("AnimClient kapcsolat megszakadt inicializáláskor")
        for name, (iface, ver) in self.globals.items():
            if iface == "wl_compositor":
                self.compositor_id = self._alloc()
                _send_wl(s, wl_msg(reg_id, WL_REGISTRY_BIND,
                                   struct.pack("<I", name) + wl_str(iface) + struct.pack("<II", min(ver, 4), self.compositor_id)))
            elif iface == "wl_shm":
                self.shm_id = self._alloc()
                _send_wl(s, wl_msg(reg_id, WL_REGISTRY_BIND,
                                   struct.pack("<I", name) + wl_str(iface) + struct.pack("<II", 1, self.shm_id)))
            elif iface == "zwlr_layer_shell_v1":
                self.layer_shell_id = self._alloc()
                _send_wl(s, wl_msg(reg_id, WL_REGISTRY_BIND,
                                   struct.pack("<I", name) + wl_str(iface) + struct.pack("<II", 1, self.layer_shell_id)))
        if self.compositor_id:
            self.empty_region_id = self._alloc()
            _send_wl(s, wl_msg(self.compositor_id, WL_COMPOSITOR_CREATE_REGION,
                               struct.pack("<I", self.empty_region_id)))
        self._retry_delay = 0.5
        self._retry_after = 0.0

    def maybe_reconnect(self, now=None):
        """Exponenciális backoff-os újracsatlakozás bontott AnimClient socket után."""
        if self.sock is not None:
            return True
        now = time.monotonic() if now is None else float(now)
        if now < self._retry_after:
            return False
        try:
            self.connect()
            return True
        except OSError:
            self._disconnect(fire_callbacks=False)
            self._retry_after = now + self._retry_delay
            self._retry_delay = min(10.0, self._retry_delay * 2.0)
            return False

    def _ensure_pool(self, w, h, stride):
        frame_bytes = h * stride
        need = frame_bytes * 2
        if self.buf_w == w and self.buf_h == h and self.buf_stride == stride and self.pool_id is not None:
            return
        pkt = b""
        for bid in self.buf_ids:
            if bid is not None:
                pkt += wl_msg(bid, WL_BUFFER_DESTROY)
        if self.pool_id is not None:
            pkt += wl_msg(self.pool_id, WL_SHM_POOL_DESTROY)
        if self.mm is not None:
            self.mm.close()
            self.mm = None
        if self.memfd >= 0:
            os.close(self.memfd)
            self.memfd = -1
        self.memfd = _create_memfd(need)
        self.mm = mmap.mmap(self.memfd, need)
        self.mm_size = need
        self.pool_id = self._alloc()
        b0, b1 = self._alloc(), self._alloc()
        self.buf_ids = [b0, b1]
        self.buf_w, self.buf_h, self.buf_stride = w, h, stride
        pkt1 = pkt + wl_msg(self.shm_id, WL_SHM_CREATE_POOL, struct.pack("<Ii", self.pool_id, need))
        _send_wl(self.sock, pkt1, [self.memfd])
        pkt2 = (wl_msg(self.pool_id, WL_SHM_POOL_CREATE_BUFFER,
                       struct.pack("<IiIIII", b0, 0, w, h, stride, 0))
                + wl_msg(self.pool_id, WL_SHM_POOL_CREATE_BUFFER,
                         struct.pack("<IiIIII", b1, frame_bytes, w, h, stride, 0)))
        _send_wl(self.sock, pkt2)

    def show(self, frame, vis_h, on_mapped=None):
        """Megjeleníti vagy frissíti az animációs rétegfelületet adott látható magassággal."""
        if not self.sock or not self.layer_shell_id or not self.shm_id or not frame:
            if callable(on_mapped):
                on_mapped()
            return
        w, h, stride, _fmt, data = frame
        self.src_frame = frame
        try:
            self._ensure_pool(w, h, stride)
            self.pending_vis_h = int(vis_h)
            if self.surf_id is None:
                self.configured = False
                self.pending_on_mapped = on_mapped
                self.surf_id = self._alloc()
                self.ls_id = self._alloc()
                pkt = (wl_msg(self.compositor_id, WL_COMPOSITOR_CREATE_SURFACE, struct.pack("<I", self.surf_id))
                       + wl_msg(self.layer_shell_id, LAYER_SHELL_GET_LAYER_SURFACE,
                                struct.pack("<IIII", self.ls_id, self.surf_id, 0, LAYER_TOP) + wl_str("pth-osk-anim"))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_SIZE, struct.pack("<II", 0, h))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_ANCHOR, struct.pack("<I", ANCHOR_BOTTOM_LR))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_EXCLUSIVE_ZONE, struct.pack("<i", 0))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_MARGIN, struct.pack("<iiii", 0, 0, 0, 0))
                       + wl_msg(self.ls_id, LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY, struct.pack("<I", 0))
                       + wl_msg(self.surf_id, WL_SURFACE_SET_INPUT_REGION, struct.pack("<I", self.empty_region_id or 0))
                       + wl_msg(self.surf_id, WL_SURFACE_SET_OPAQUE_REGION, struct.pack("<I", 0))
                       + wl_msg(self.surf_id, WL_SURFACE_COMMIT))
                _send_wl(self.sock, pkt)
            elif self.configured:
                self.pending_on_mapped = None
                self._commit_frame(vis_h, on_mapped=on_mapped)
            else:
                if on_mapped is not None:
                    self.pending_on_mapped = on_mapped
        except OSError:
            self._disconnect()
            if callable(on_mapped):
                on_mapped()

    def _commit_frame(self, vis_h, on_mapped=None):
        if self.surf_id is None or self.src_frame is None or self.mm is None or self.sock is None:
            return
        w, h, stride, _fmt, data = self.src_frame
        idx = self.buf_idx
        self.buf_idx ^= 1
        off = idx * (h * stride)
        _render_slide_frame(self.mm, off, data, w, h, stride, vis_h)
        pkt = (wl_msg(self.surf_id, WL_SURFACE_ATTACH, struct.pack("<Iii", self.buf_ids[idx], 0, 0))
               + wl_msg(self.surf_id, WL_SURFACE_DAMAGE_BUFFER, struct.pack("<iiii", 0, 0, w, h))
               + wl_msg(self.surf_id, WL_SURFACE_SET_INPUT_REGION, struct.pack("<I", self.empty_region_id or 0))
               + wl_msg(self.surf_id, WL_SURFACE_SET_OPAQUE_REGION, struct.pack("<I", 0))
               + wl_msg(self.surf_id, WL_SURFACE_COMMIT))
        if on_mapped is not None:
            cb = self._alloc()
            self.sync_cbs[cb] = on_mapped
            pkt += wl_msg(WL_DISPLAY_ID, WL_DISPLAY_SYNC, struct.pack("<I", cb))
        _send_wl(self.sock, pkt)

    def hide(self):
        if self.sock and self.ls_id is not None:
            pkt = (wl_msg(self.ls_id, LAYER_SURFACE_DESTROY)
                   + wl_msg(self.surf_id, WL_SURFACE_DESTROY))
            try:
                _send_wl(self.sock, pkt)
            except OSError:
                pass
        self.ls_id = None
        self.surf_id = None
        self.configured = False
        self.pending_vis_h = None
        self.pending_on_mapped = None

    def _disconnect(self, fire_callbacks=True):
        """Kapcsolat és erőforrások tiszta lezárása (EOF / hiba esetén nem pörög a select)."""
        pending_cbs = []
        if fire_callbacks:
            if callable(self.pending_on_mapped):
                pending_cbs.append(self.pending_on_mapped)
            for cb in self.sync_cbs.values():
                if callable(cb):
                    pending_cbs.append(cb)
        if self.mm is not None:
            try:
                self.mm.close()
            except Exception:  # noqa: S110  # mmap lezárási takarítás bontáskor
                pass
            self.mm = None
        self.mm_size = 0
        if self.memfd >= 0:
            try:
                os.close(self.memfd)
            except OSError:
                pass
            self.memfd = -1
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self.buf = b""
        self.next_id = 2
        self.globals.clear()
        self.compositor_id = None
        self.shm_id = None
        self.layer_shell_id = None
        self.empty_region_id = None
        self.pool_id = None
        self.buf_ids = [None, None]
        self.buf_w = self.buf_h = self.buf_stride = 0
        self.buf_idx = 0
        self.surf_id = None
        self.ls_id = None
        self.configured = False
        self.pending_vis_h = None
        self.pending_on_mapped = None
        self.sync_cbs.clear()
        for cb in pending_cbs:
            try:
                cb()
            except Exception:  # noqa: S110  # függő szinkron callback legjobb erőfeszítéssel
                pass

    def close(self):
        self.hide()
        self._disconnect(fire_callbacks=False)

    def pump(self, timeout=0.0):
        if not self.sock:
            return False
        try:
            r, _, _ = select.select([self.sock], [], [], timeout)
            if not r:
                return True
            data, fds = _recv_wl(self.sock)
        except OSError:
            self._disconnect()
            return False
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass
        if not data:
            self._disconnect()
            return False
        self.buf += data
        try:
            pkts, self.buf = iter_wl_messages(self.buf)
            for oid, op, pkt in pkts:
                if oid == 2 and op == WL_REGISTRY_EV_GLOBAL:
                    g = parse_registry_global(pkt)
                    if g:
                        self.globals[g[0]] = (g[1], g[2])
                elif oid == self.ls_id and op == LAYER_SURFACE_EV_CONFIGURE:
                    serial = struct.unpack_from("<I", pkt, 8)[0]
                    _send_wl(self.sock, wl_msg(self.ls_id, LAYER_SURFACE_ACK_CONFIGURE, struct.pack("<I", serial)))
                    self.configured = True
                    if self.pending_vis_h is not None:
                        cb = self.pending_on_mapped
                        self.pending_on_mapped = None
                        self._commit_frame(self.pending_vis_h, on_mapped=cb)
                elif oid in self.sync_cbs and op == 0:
                    cb = self.sync_cbs.pop(oid)
                    if callable(cb):
                        cb()
        except (OSError, ValueError):
            self._disconnect()
            return False
        return True


class WindowAvoider:
    """Chromium/PWA ablakok villanásmentes átméretezése a billentyűzet fölé."""

    def __init__(self):
        self.shrunk_app_id = None
        self.deferred_app_id = None
        self.orig_h = 0
        self.orig_w = 0
        self.deferred_orig = None
        self.shrunk_at = 0.0
        self.restore_started_at = 0.0
        self.restore_done_ev = threading.Event()
        self._lock = threading.Lock()
        self._gen = 0
        self._open_cancel = threading.Event()

    def _run_wtype_key(self, key):
        try:
            subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                ["wtype", "-M", "logo", "-M", "ctrl", "-M", "alt", "-s", "20", "-k", key,
                 "-s", "20", "-m", "alt", "-m", "ctrl", "-m", "logo"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def cancel_open(self):
        """Érvényteleníti a még futó nyitási / 90 ms-os újrapróbálkozó szálat."""
        with self._lock:
            self._gen += 1
            self._open_cancel.set()

    def on_osk_opened(self):
        if pth_toplevels is None:
            return
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._open_cancel.set()
            cancel_ev = threading.Event()
            self._open_cancel = cancel_ev

        def work():
            try:
                wins = pth_toplevels.list_windows()
                act = pth_toplevels.active_window(wins)
            except Exception:
                return
            if not should_avoid_window(act) or splitter_running():
                return
            aid = act["app_id"]
            sz = None
            try:
                sz = pth_toplevels.query_toplevel_size(app_id=aid, timeout=0.3)
            except Exception:  # noqa: S110  # opcionális méretlekérdezés elkerüléshez
                pass
            orig_h = int(sz[1]) if sz else 0
            with self._lock:
                if self._gen != gen or cancel_ev.is_set():
                    return
                self.shrunk_app_id = aid
                self.deferred_app_id = None
                self.deferred_orig = None
                self.orig_h = orig_h
                self.orig_w = int(sz[0]) if sz else 0
                self.shrunk_at = time.monotonic()
            self._run_wtype_key("k")
            # Ellenőrzés nagy terhelés esetére (ha a labwc eldobta a virtuális billentyűt);
            # start_restore / cancel_open azonnal megszakítja a 90 ms-os várakozást.
            if cancel_ev.wait(0.09):
                return
            try:
                act2 = pth_toplevels.active_window(pth_toplevels.list_windows())
                if not act2 or act2.get("app_id") != aid:
                    return
                sz2 = pth_toplevels.query_toplevel_size(app_id=aid, timeout=0.15)
                if sz2 and sz2[1] >= max(350, (orig_h or 620) - 40):
                    with self._lock:
                        if self._gen != gen or cancel_ev.is_set() or self.shrunk_app_id != aid:
                            return
                    self._run_wtype_key("k")
            except Exception:  # noqa: S110  # opcionális késleltetett OSK-méretezési javítás
                pass
        threading.Thread(target=work, daemon=True).start()

    def start_restore(self):
        """Visszaállítja az átméretezett ablakot, ha még aktív és látható.

        Visszaadja True-t, ha valóban visszaállításra várunk (ekkor a billentyűzet
        addig takarásban marad), különben False-t.
        """
        with self._lock:
            self._gen += 1
            self._open_cancel.set()
            aid = self.shrunk_app_id
            orig_h = self.orig_h
            orig_w = self.orig_w
        if not aid or pth_toplevels is None:
            return False
        if splitter_running():
            # Az osztó közben átvette az ablakok elhelyezését: a Maximize szétverné az osztást
            with self._lock:
                self.shrunk_app_id = None
                self.orig_h = self.orig_w = 0
            return False
        try:
            wins = pth_toplevels.list_windows()
        except Exception:
            return False
        w = next((x for x in wins if x.get("app_id") == aid), None)
        if not w or w.get("maximized") or w.get("fullscreen"):
            with self._lock:
                self.shrunk_app_id = None
                self.orig_h = self.orig_w = 0
            return False
        if w.get("minimized") or not w.get("active"):
            # Másik ablak aktív vagy minimalizálva lett: halasztott visszaállítás az OSK bezárása utánra
            with self._lock:
                self.shrunk_app_id = None
                self.orig_h = self.orig_w = 0
                self.deferred_app_id = aid
                self.deferred_orig = (orig_w, orig_h)
            return False
        with self._lock:
            self.shrunk_app_id = None
            self.orig_h = self.orig_w = 0
            self.restore_started_at = time.monotonic()
            self.restore_done_ev.clear()

        def watch():
            # Csak ha még a mi zsugorított méretünkön áll (közben senki más nem méretezte át)
            try:
                cur = pth_toplevels.query_toplevel_size(app_id=aid, timeout=0.08)
            except Exception:
                cur = None
            if cur is not None and orig_w > 0 and not still_shrunk(cur, (orig_w, orig_h)):
                self.restore_done_ev.set()
                return
            self._run_wtype_key("j")
            retried = False
            deadline = time.monotonic() + AVOID_RESTORE_TIMEOUT_S
            while time.monotonic() < deadline:
                if time.monotonic() - self.restore_started_at >= AVOID_RESTORE_MIN_S:
                    try:
                        sz = pth_toplevels.query_toplevel_size(app_id=aid, timeout=0.06)
                        if sz and sz[1] >= max(360, orig_h - 16):
                            break
                        if not retried and (time.monotonic() - self.restore_started_at) >= 0.14:
                            retried = True
                            self._run_wtype_key("j")
                    except Exception:  # noqa: S110  # visszaállítás-figyelő ciklus legjobb erőfeszítéssel
                        pass
                time.sleep(0.025)
            self.restore_done_ev.set()

        threading.Thread(target=watch, daemon=True).start()
        return True

    def restore_ready(self):
        if self.restore_done_ev.is_set():
            return True
        return (time.monotonic() - self.restore_started_at) >= AVOID_RESTORE_TIMEOUT_S

    def check_deferred_restore(self):
        """Ha az ablak az OSK zárásakor minimalizált/inaktív volt, újrafókuszáláskor visszaállítja."""
        with self._lock:
            aid = self.deferred_app_id
            orig = self.deferred_orig
        if not aid or pth_toplevels is None:
            return
        if splitter_running():
            with self._lock:
                self.deferred_app_id = None
                self.deferred_orig = None
            return
        try:
            wins = pth_toplevels.list_windows()
        except Exception:
            return
        w = next((x for x in wins if x.get("app_id") == aid), None)
        if w is None or w.get("maximized") or w.get("fullscreen"):
            with self._lock:
                self.deferred_app_id = None
                self.deferred_orig = None
            return
        if w.get("active") and not w.get("minimized") and not w.get("maximized"):
            with self._lock:
                self.deferred_app_id = None
                self.deferred_orig = None
            if orig and orig[0] > 0:
                try:
                    cur = pth_toplevels.query_toplevel_size(app_id=aid, timeout=0.15)
                except Exception:
                    cur = None
                if cur is not None and not still_shrunk(cur, orig):
                    return
            self._run_wtype_key("j")


class SqueekboardProxySession:
    """Egy squeekboard kliens ↔ labwc kapcsolat kezelése."""

    def __init__(self, client_sock, server_sock, anim):
        self.cs = client_sock
        self.ss = server_sock
        self.anim = anim
        self.avoider = WindowAvoider()
        self.c_buf = b""
        self.s_buf = b""

        self.registry_ids = set()
        self.globals_by_name = {}
        self.layer_shell_ids = set()
        self.shm_ids = set()
        self.shm_pools = {}      # pool_id -> {"fd": dup_fd, "size": int}
        self.shm_buffers = {}    # buf_id -> (pool_id, off, w, h, stride, fmt)

        self.active_ls_id = None
        self.active_surf_id = None
        self.pending_attach_buf = 0
        self.last_frame = None   # (w, h, stride, fmt, bytes)
        self.kb_h = 0

        # Állapot: IDLE | WAIT_CFG | HOLD_OPEN | OPEN_SWAP | OPEN | CLOSE_AVOID | CLOSE_WAIT_ANIM | CLOSING_SLIDE
        self.state = "IDLE"
        self.held_open = []      # list of bytes
        self.held_close = []     # list of bytes
        self.held_close_pools = set()    # held_close-ban váró WL_SHM_POOL_DESTROY azonosítók
        self.held_close_buffers = set()  # held_close-ban váró WL_BUFFER_DESTROY azonosítók
        self.anim_start = 0.0
        self.anim_dur = 0.0
        self.anim_from_h = 0
        self.swap_at = 0.0
        self.last_vis_h = 0

    def _close_pool(self, pool_id):
        p = self.shm_pools.pop(pool_id, None)
        if p:
            try:
                os.close(p["fd"])
            except OSError:
                pass

    def close(self):
        self.avoider.cancel_open()
        for pid in list(self.shm_pools):
            self._close_pool(pid)
        self.shm_buffers.clear()
        self.held_open.clear()
        self.held_close.clear()
        self.held_close_pools.clear()
        self.held_close_buffers.clear()
        for s in (self.cs, self.ss):
            try:
                s.close()
            except OSError:
                pass

    def _snapshot_buffer(self, buf_id):
        info = self.shm_buffers.get(buf_id)
        if not info:
            return None
        pool_id, off, w, h, stride, fmt = info
        pool = self.shm_pools.get(pool_id)
        if not pool or w <= 0 or h <= 0 or stride <= 0:
            return None
        need = off + h * stride
        try:
            with mmap.mmap(pool["fd"], max(pool["size"], need), access=mmap.ACCESS_READ) as mm:
                raw = bytes(mm[off:off + h * stride])
            return (w, h, stride, fmt, raw)
        except (OSError, ValueError):
            return None

    def _flush_held_open(self):
        if self.held_open:
            _send_wl(self.ss, b"".join(self.held_open))
            self.held_open.clear()

    def _flush_held_close(self):
        if self.held_close:
            _send_wl(self.ss, b"".join(self.held_close))
            self.held_close.clear()
        if self.held_close_pools:
            for pid in list(self.held_close_pools):
                self._close_pool(pid)
            self.held_close_pools.clear()
        if self.held_close_buffers:
            for bid in list(self.held_close_buffers):
                self.shm_buffers.pop(bid, None)
            self.held_close_buffers.clear()

    def _begin_open_anim(self):
        self.anim_dur = OPEN_ANIM_S if animations_enabled() else 0.0
        self.anim_start = time.monotonic()
        if self.anim_dur <= 0.0 or not self.last_frame or not self.anim.sock:
            self._flush_held_open()
            self.state = "OPEN"
            self.last_vis_h = self.kb_h
            self.avoider.on_osk_opened()
            return
        self.state = "HOLD_OPEN"
        self.last_vis_h = max(1, visible_slide_height(self.kb_h, 0.02, opening=True))
        self.anim.show(self.last_frame, self.last_vis_h)

    def _begin_close_anim(self):
        self.avoider.cancel_open()
        if not self.last_frame or self.kb_h <= 0 or not animations_enabled() or not self.anim.sock:
            self._flush_held_close()
            self.anim.hide()
            self.state = "IDLE"
            self.last_vis_h = 0
            return
        if self.avoider.start_restore():
            self.state = "CLOSE_AVOID"
            return
        self._start_close_cover()

    def _start_close_cover(self):
        if not self.anim.sock or not self.anim.layer_shell_id:
            self._flush_held_close()
            self.state = "IDLE"
            self.last_vis_h = 0
            return
        self.state = "CLOSE_WAIT_ANIM"
        self.last_vis_h = self.kb_h

        def mapped():
            if self.state == "CLOSE_WAIT_ANIM":
                self._flush_held_close()
                self.state = "CLOSING_SLIDE"
                self.anim_start = time.monotonic()
                self.anim_dur = CLOSE_ANIM_S

        self.anim.show(self.last_frame, self.kb_h, on_mapped=mapped)

    def handle_client(self):
        data, fds = _recv_wl(self.cs)
        if not data and not fds:
            return False
        fd_q = collections.deque(fds)
        self.c_buf += data
        pkts, self.c_buf = iter_wl_messages(self.c_buf)
        direct_out = []
        direct_fds = []

        def flush_direct():
            if direct_out or direct_fds:
                _send_wl(self.ss, b"".join(direct_out), direct_fds)
                for _fd in direct_fds:
                    try:
                        os.close(_fd)
                    except OSError:
                        pass
                direct_out.clear()
                direct_fds.clear()

        for oid, op, pkt in pkts:
            # Minden kliens -> szerver FD fogyasztása sorrendben
            if oid in self.shm_ids and op == WL_SHM_CREATE_POOL and fd_q:
                fd = fd_q.popleft()
                pool_id, size = struct.unpack_from("<Ii", pkt, 8)
                self._close_pool(pool_id)
                self.held_close_pools.discard(pool_id)
                try:
                    dup_fd = os.dup(fd)
                    self.shm_pools[pool_id] = {"fd": dup_fd, "size": size}
                except OSError:
                    pass
                direct_fds.append(fd)
                direct_out.append(pkt)
                continue

            # Ha egy új get_layer_surface érkezik lezárás közben, előbb engedjük el a régi destroyokat
            if oid in self.layer_shell_ids and op == LAYER_SHELL_GET_LAYER_SURFACE:
                if self.held_close:
                    flush_direct()
                    self._flush_held_close()
                if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM", "CLOSING_SLIDE"):
                    self.anim.hide()
                ls_id, surf_id = struct.unpack_from("<II", pkt, 8)
                self.active_ls_id = ls_id
                self.active_surf_id = surf_id
                self.pending_attach_buf = 0
                self.state = "WAIT_CFG"
                direct_out.append(pkt)
                continue

            if oid == WL_DISPLAY_ID and op == WL_DISPLAY_GET_REGISTRY:
                reg_id = struct.unpack_from("<I", pkt, 8)[0]
                self.registry_ids.add(reg_id)
            elif oid in self.registry_ids and op == WL_REGISTRY_BIND:
                b = parse_registry_bind(pkt)
                if b:
                    gname, new_id = b
                    iface = self.globals_by_name.get(gname)
                    if iface == "zwlr_layer_shell_v1":
                        self.layer_shell_ids.add(new_id)
                    elif iface == "wl_shm":
                        self.shm_ids.add(new_id)
            elif oid in self.shm_pools:
                if op == WL_SHM_POOL_CREATE_BUFFER and len(pkt) >= 32:
                    buf_id, off, w, h, stride, fmt = struct.unpack_from("<IiIIII", pkt, 8)
                    self.held_close_buffers.discard(buf_id)
                    self.shm_buffers[buf_id] = (oid, off, w, h, stride, fmt)
                elif op == WL_SHM_POOL_RESIZE and len(pkt) >= 12:
                    self.shm_pools[oid]["size"] = struct.unpack_from("<i", pkt, 8)[0]
                elif op == WL_SHM_POOL_DESTROY:
                    if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
                        flush_direct()
                        self.held_close.append(pkt)
                        self.held_close_pools.add(oid)
                        continue
                    self._close_pool(oid)
            elif oid in self.shm_buffers and op == WL_BUFFER_DESTROY:
                if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
                    flush_direct()
                    self.held_close.append(pkt)
                    self.held_close_buffers.add(oid)
                    continue
                self.shm_buffers.pop(oid, None)

            if oid == self.active_ls_id:
                if op == LAYER_SURFACE_SET_EXCLUSIVE_ZONE:
                    raw_z = struct.unpack_from("<i", pkt, 8)[0] if len(pkt) >= 12 else 0
                    pkt = patch_exclusive_zone(pkt, 0)
                    z_key = (raw_z, self.kb_h, self.state)
                    if pth_event_log is not None and z_key != getattr(self, "_last_zone_log", None):
                        self._last_zone_log = z_key
                        pth_event_log.log_event(
                            "ui", "osk_zone", "osk_proxy",
                            raw_zone=raw_z, patched_zone=0, kb_h=self.kb_h, state=self.state,
                        )
                elif op == LAYER_SURFACE_SET_SIZE and len(pkt) >= 16:
                    _w, h = struct.unpack_from("<II", pkt, 8)
                    if h > 0:
                        self.kb_h = h
                        if pth_event_log is not None and h != getattr(self, "_last_kb_h_log", None):
                            self._last_kb_h_log = h
                            pth_event_log.log_event(
                                "ui", "osk_zone", "osk_proxy",
                                raw_zone=0, patched_zone=0, kb_h=h, state=self.state,
                            )
                elif op == LAYER_SURFACE_DESTROY:
                    flush_direct()
                    if self.state == "HOLD_OPEN":
                        # Gyors próba vagy azonnali megszakítás: a held_open-ben lévő
                        # new_id-k (pl. wl_surface.frame) miatt ki kell üríteni a
                        # várakozó csomagokat közvetlenül a destroy előtt.
                        self.avoider.cancel_open()
                        self._flush_held_open()
                        elapsed = time.monotonic() - self.anim_start
                        if elapsed < PROBE_CUTOFF_S:
                            self.anim.hide()
                            self.state = "IDLE"
                            direct_out.append(pkt)
                        else:
                            self.state = "CLOSING_SLIDE"
                            self.anim_start = time.monotonic()
                            self.anim_dur = CLOSE_ANIM_S * (self.last_vis_h / max(1, self.kb_h))
                            self.anim_from_h = self.last_vis_h
                            direct_out.append(pkt)
                    elif self.state in ("OPEN", "OPEN_SWAP"):
                        self.held_close.append(pkt)
                        self._begin_close_anim()
                    else:
                        self.state = "IDLE"
                        direct_out.append(pkt)
                    continue

            if oid == self.active_surf_id:
                if op == WL_SURFACE_ATTACH and len(pkt) >= 12:
                    buf_id = struct.unpack_from("<I", pkt, 8)[0]
                    self.pending_attach_buf = buf_id
                    if buf_id:
                        snap = self._snapshot_buffer(buf_id)
                        if snap is not None:
                            self.last_frame = snap
                            self.kb_h = snap[1]
                    if self.state in ("WAIT_CFG", "HOLD_OPEN") and buf_id:
                        flush_direct()
                        self.held_open.append(pkt)
                        continue
                elif ((self.state == "WAIT_CFG" and self.held_open) or self.state == "HOLD_OPEN") and op in (
                    WL_SURFACE_DAMAGE, WL_SURFACE_DAMAGE_BUFFER, WL_SURFACE_COMMIT
                ):
                    flush_direct()
                    self.held_open.append(pkt)
                    if op == WL_SURFACE_COMMIT and self.state == "WAIT_CFG":
                        self._begin_open_anim()
                    continue
                elif op == WL_SURFACE_DESTROY:
                    if self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
                        flush_direct()
                        self.held_close.append(pkt)
                        continue

            if self.held_close and self.state in ("CLOSE_AVOID", "CLOSE_WAIT_ANIM") and oid in (self.active_ls_id, self.active_surf_id):
                flush_direct()
                self.held_close.append(pkt)
                continue

            direct_out.append(pkt)

        # Maradék ismeretlen kérés FD-jei
        while fd_q:
            direct_fds.append(fd_q.popleft())
        flush_direct()
        return True

    def handle_server(self):
        data, fds = _recv_wl(self.ss)
        if not data and not fds:
            return False
        self.s_buf += data
        pkts, self.s_buf = iter_wl_messages(self.s_buf)
        for oid, op, pkt in pkts:
            if oid in self.registry_ids and op == WL_REGISTRY_EV_GLOBAL:
                g = parse_registry_global(pkt)
                if g:
                    self.globals_by_name[g[0]] = g[1]
            elif oid == self.active_ls_id and op == LAYER_SURFACE_EV_CONFIGURE and len(pkt) >= 20:
                _serial, _w, h = struct.unpack_from("<III", pkt, 8)
                if h > 0:
                    self.kb_h = h
        _send_wl(self.cs, data, fds)
        for _fd in fds:
            try:
                os.close(_fd)
            except OSError:
                pass
        return True

    def tick(self):
        now = time.monotonic()
        if self.state == "HOLD_OPEN":
            p = (now - self.anim_start) / max(0.001, self.anim_dur)
            if p >= 1.0:
                self._flush_held_open()
                self.state = "OPEN_SWAP"
                self.swap_at = now + SWAP_HOLD_S
                self.last_vis_h = self.kb_h
            else:
                vh = max(1, visible_slide_height(self.kb_h, p, opening=True))
                if vh != self.last_vis_h:
                    self.last_vis_h = vh
                    self.anim.show(self.last_frame, vh)
        elif self.state == "OPEN_SWAP":
            if now >= self.swap_at:
                self.anim.hide()
                self.state = "OPEN"
                self.avoider.on_osk_opened()
        elif self.state == "CLOSE_AVOID":
            if self.avoider.restore_ready():
                self._start_close_cover()
        elif self.state == "CLOSING_SLIDE":
            p = (now - self.anim_start) / max(0.001, self.anim_dur)
            start_h = self.anim_from_h or self.kb_h
            if p >= 1.0:
                self.anim.hide()
                self.state = "IDLE"
                self.last_vis_h = 0
                self.anim_from_h = 0
                if self.held_close or self.held_close_pools or self.held_close_buffers:
                    self._flush_held_close()
                for bid, info in list(self.shm_buffers.items()):
                    if info[0] not in self.shm_pools:
                        self.shm_buffers.pop(bid, None)
            else:
                vh = visible_slide_height(start_h, p, opening=False)
                if vh != self.last_vis_h:
                    self.last_vis_h = vh
                    self.anim.show(self.last_frame, vh)

    def next_timeout(self):
        if self.state in ("HOLD_OPEN", "CLOSING_SLIDE"):
            return 0.015
        if self.state in ("OPEN_SWAP", "CLOSE_AVOID", "CLOSE_WAIT_ANIM"):
            return 0.02
        if self.avoider.deferred_app_id is not None:
            return 0.8
        return None


def run_proxy():
    real_disp = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    proxy_name = os.environ.get("PTH_OSK_WAYLAND_DISPLAY", "pth-osk-wl")
    proxy_path = os.path.join(rt, proxy_name)
    for p in (proxy_path, proxy_path + ".lock"):
        try:
            os.unlink(p)
        except OSError:
            pass

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(proxy_path)
    os.chmod(proxy_path, 0o600)
    srv.listen(4)

    anim = AnimClient(real_disp)
    anim.connect()

    child_env = dict(os.environ, WAYLAND_DISPLAY=proxy_name)
    kb_dir = os.path.expanduser("~/.local/share/squeekboard/keyboards")
    if os.path.isdir(kb_dir) and not child_env.get("SQUEEKBOARD_KEYBOARDSDIR"):
        child_env["SQUEEKBOARD_KEYBOARDSDIR"] = kb_dir
    sq = subprocess.Popen(["squeekboard"], env=child_env)
    sessions = []
    running = True

    def stop_sig(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop_sig)
    signal.signal(signal.SIGINT, stop_sig)

    last_deferred_check = time.monotonic()
    try:
        while running:
            if sq.poll() is not None:
                break
            if anim.sock is None:
                anim.maybe_reconnect()
            rlist = [srv]
            if anim.sock is not None:
                rlist.append(anim.sock)
            for s in sessions:
                rlist.extend([s.cs, s.ss])
            if not sessions:
                tmo = None
            else:
                finite = [t for t in (s.next_timeout() for s in sessions) if t is not None]
                tmo = min(finite) if finite else None
            if anim.sock is None:
                rem = max(0.05, anim._retry_after - time.monotonic())
                tmo = rem if tmo is None else min(tmo, rem)
            try:
                rd, _, _ = select.select(rlist, [], [], tmo)
            except (InterruptedError, OSError):
                continue

            if srv in rd:
                cs, _ = srv.accept()
                real_path = real_disp if os.path.isabs(real_disp) else os.path.join(rt, real_disp)
                ss = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                ss.connect(real_path)
                sessions.append(SqueekboardProxySession(cs, ss, anim))

            if anim.sock is not None and anim.sock in rd:
                anim.pump(timeout=0.0)

            dead = []
            for s in sessions:
                try:
                    if s.cs in rd and not s.handle_client():
                        dead.append(s)
                        continue
                    if s.ss in rd and not s.handle_server():
                        dead.append(s)
                        continue
                    s.tick()
                except Exception:
                    import traceback
                    traceback.print_exc()
                    dead.append(s)
            for s in dead:
                s.close()
                if s in sessions:
                    sessions.remove(s)

            now = time.monotonic()
            if now - last_deferred_check >= 0.8:
                last_deferred_check = now
                for s in sessions:
                    if s.state == "IDLE" and s.avoider.deferred_app_id is not None:
                        s.avoider.check_deferred_restore()
    finally:
        for s in sessions:
            s.close()
        anim.close()
        if sq.poll() is None:
            sq.terminate()
            try:
                sq.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    sq.kill()
                    sq.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        srv.close()
        for p in (proxy_path, proxy_path + ".lock"):
            try:
                os.unlink(p)
            except OSError:
                pass


if __name__ == "__main__":
    run_proxy()
