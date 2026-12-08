#!/usr/bin/env python3
"""Pi5 Touch Home – Fényerő és Esti fény közös vezérlő.

Automatikus fényerő-módszer felismerés ebben a sorrendben:
  1. /sys/class/backlight/* (hardveres háttérvilágítás)
  2. DDC/CI (ddcutil, VCP 0x10)
  3. wlr gamma (zwlr_gamma_control_manager_v1)
  4. szoftveres sötétítő réteg (gtk4-layer-shell áteresztő OVERLAY, labwc / VC4 DRM tartalék)

Az esti fény (3400 K) és a fényerő közös állapotból dolgozik: sem gamma-, sem overlay-módban
nem írják felül egymást. A GTK nélküli részek közvetlenül importálhatók és unittesztelhetők.
"""
import glob
import math
import os
import socket
import struct
import subprocess
import threading

import settings as pth_settings

DEFAULT_BRIGHTNESS = 100
DEFAULT_NIGHT_KELVIN = 3400
GAMMA_MIN_SCALE = 0.20      # 0%-nál is olvasható maradjon a kijelző
OVERLAY_MAX_DARK_ALPHA = 0.72
OVERLAY_WARM_ALPHA = 0.18
OVERLAY_WARM_RGB = (255, 138, 36)
ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")

METHOD_LABELS = {
    "backlight": "Háttérvilágítás (/sys/class/backlight)",
    "ddc": "Képernyő (DDC/CI)",
    "gamma": "Szoftveres sötétítés (wlr gamma)",
    "overlay": "Szoftveres sötétítés (labwc)",
}


def clamp_brightness(val):
    try:
        return max(0, min(100, int(round(float(val)))))
    except (TypeError, ValueError):
        return DEFAULT_BRIGHTNESS


def clamp_kelvin(val):
    try:
        return max(1800, min(6500, int(round(float(val)))))
    except (TypeError, ValueError):
        return DEFAULT_NIGHT_KELVIN


def method_label(method):
    return METHOD_LABELS.get(str(method or "").strip().lower(), METHOD_LABELS["overlay"])


def kelvin_rgb_multipliers(kelvin):
    """Tanner Helland-féle 1800..6500 K fehérpont-szorzók (0.0..1.0 hármas)."""
    k = clamp_kelvin(kelvin)
    if k >= 6500:
        return (1.0, 1.0, 1.0)
    t = k / 100.0
    r = 255.0
    g = 99.4708025861 * math.log(t) - 161.1195681661
    b = 0.0 if t <= 19.0 else 138.5177312231 * math.log(t - 10.0) - 305.0447927307
    return (
        max(0.1, min(1.0, r / 255.0)),
        max(0.1, min(1.0, g / 255.0)),
        max(0.05, min(1.0, b / 255.0)),
    )


def compute_combined_factors(brightness_pct, night_light, method, kelvin=DEFAULT_NIGHT_KELVIN):
    """Kiszámolja a közös (r, g, b) gamma-szorzót ÉS az overlay RGBA rétegszínt.

    Hardveres fényerőnél (`backlight` / `ddc`) a gamma csak 1.0 × esti_fény szorzót ad,
    így nem sötétít duplán. Szoftveres módban együttesen számolja mindkettőt.
    """
    pct = clamp_brightness(brightness_pct)
    nl = bool(night_light)
    kr, kg, kb = kelvin_rgb_multipliers(kelvin if nl else 6500)
    if method in ("backlight", "ddc"):
        bscale = 1.0
    else:
        bscale = GAMMA_MIN_SCALE + (1.0 - GAMMA_MIN_SCALE) * (pct / 100.0)
    gamma_mult = (bscale * kr, bscale * kg, bscale * kb)

    if method == "overlay":
        dark_alpha = (1.0 - (pct / 100.0)) * OVERLAY_MAX_DARK_ALPHA
        warm_alpha = OVERLAY_WARM_ALPHA if nl else 0.0
        # Egyetlen RGBA réteg: összevont sötétítő + meleg fátyol (egyetlen rajzolási kör)
        total_alpha = 1.0 - (1.0 - dark_alpha) * (1.0 - warm_alpha)
        if total_alpha <= 0.004:
            overlay_rgba = (0.0, 0.0, 0.0, 0.0)
        else:
            wr, wg, wb = (c / 255.0 for c in OVERLAY_WARM_RGB)
            contrib_w = warm_alpha * (1.0 - dark_alpha)
            overlay_rgba = (
                (wr * contrib_w) / total_alpha,
                (wg * contrib_w) / total_alpha,
                (wb * contrib_w) / total_alpha,
                max(0.0, min(0.85, total_alpha)),
            )
    elif method in ("backlight", "ddc") and not gamma_supported_cache():
        warm_alpha = OVERLAY_WARM_ALPHA if nl else 0.0
        wr, wg, wb = (c / 255.0 for c in OVERLAY_WARM_RGB)
        overlay_rgba = (wr, wg, wb, warm_alpha)
    else:
        overlay_rgba = (0.0, 0.0, 0.0, 0.0)

    return {"gamma_rgb": gamma_mult, "overlay_rgba": overlay_rgba, "hw_pct": pct}


_GAMMA_STATE = {"supported": None}


def gamma_supported_cache():
    return bool(_GAMMA_STATE["supported"])


def find_backlight_dir(sys_root="/sys/class/backlight"):
    """Visszaadja az első használható `/sys/class/backlight/*` útvonalat vagy None-t."""
    if not os.path.isdir(sys_root):
        return None
    for path in sorted(glob.glob(os.path.join(sys_root, "*"))):
        b_file = os.path.join(path, "brightness")
        m_file = os.path.join(path, "max_brightness")
        if os.path.isfile(b_file) and os.path.isfile(m_file):
            try:
                if int(open(m_file, encoding="utf-8").read().strip()) > 0:
                    return path
            except (OSError, ValueError):
                continue
    return None


def detect_ddc(run_fn=None):
    """Igaz, ha a `ddcutil detect --terse` talál DDC/CI-képes kijelzőt."""
    if os.environ.get("PTH_TEST"):
        return False
    rf = run_fn or _run_cmd
    rc, out, _ = rf(["ddcutil", "detect", "--terse"], timeout=3.0)
    if rc != 0:
        return False
    low = (out or "").lower()
    return "display " in low and "invalid display" not in low


def _run_cmd(cmd, timeout=3.0):
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout or "", r.stderr or ""
    except (OSError, subprocess.TimeoutExpired):
        return 1, "", ""


class WlrGammaClient:
    """Könnyű Wayland kliens a `zwlr_gamma_control_manager_v1` kezeléséhez."""

    def __init__(self, wayland_sock=None):
        self.sock_path = wayland_sock or self._default_sock()
        self.sock = None
        self.next_id = 2
        self.gamma_size = 0
        self.gamma_ctl_id = 0
        self.supported = False
        self._lock = threading.Lock()

    @staticmethod
    def _default_sock():
        rd = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        wd = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        return os.path.join(rd, wd)

    @staticmethod
    def _msg(oid, op, pay=b""):
        return struct.pack("<II", oid, ((8 + len(pay)) << 16) | op) + pay

    @staticmethod
    def _pad_str(b):
        raw = b + b"\x00"
        return struct.pack("<I", len(raw)) + raw + b"\x00" * ((-len(raw)) % 4)

    def probe_and_bind(self):
        if os.environ.get("PTH_TEST") or not self.sock_path or not os.path.exists(self.sock_path):
            _GAMMA_STATE["supported"] = False
            return False
        self.close()
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(self.sock_path)
            s.settimeout(0.8)
            self.sock = s
            reg_id, sync_id = 2, 3
            self.next_id = 4
            s.sendall(
                self._msg(1, 1, struct.pack("<I", reg_id))
                + self._msg(1, 0, struct.pack("<I", sync_id))
            )
            buf = self._read_until_sync(sync_id)
            globals_ = self._parse_globals(buf, reg_id)
            outs = [g for g in globals_ if g[1] == "wl_output"]
            gams = [g for g in globals_ if g[1] == "zwlr_gamma_control_manager_v1"]
            if not outs or not gams:
                self.close()
                _GAMMA_STATE["supported"] = False
                return False
            mgr_id, out_id, ctl_id, sync2 = 4, 5, 6, 7
            self.next_id = 8
            gname, _, gver = gams[0]
            oname, _, over = outs[0]
            s.sendall(
                self._msg(reg_id, 0, struct.pack("<I", gname) + self._pad_str(b"zwlr_gamma_control_manager_v1")
                          + struct.pack("<II", min(gver, 1), mgr_id))
                + self._msg(reg_id, 0, struct.pack("<I", oname) + self._pad_str(b"wl_output")
                            + struct.pack("<II", min(over, 2), out_id))
                + self._msg(mgr_id, 0, struct.pack("<II", ctl_id, out_id))
                + self._msg(1, 0, struct.pack("<I", sync2))
            )
            buf2 = self._read_until_sync(sync2)
            size, failed = self._parse_gamma_events(buf2, ctl_id)
            if failed or size <= 0:
                self.close()
                _GAMMA_STATE["supported"] = False
                return False
            self.gamma_ctl_id = ctl_id
            self.gamma_size = size
            self.supported = True
            _GAMMA_STATE["supported"] = True
            return True
        except OSError:
            self.close()
            _GAMMA_STATE["supported"] = False
            return False

    def _read_until_sync(self, sync_id):
        buf = b""
        while True:
            try:
                chunk = self.sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if self._has_sync_done(buf, sync_id):
                    break
            except socket.timeout:
                break
        return buf

    @staticmethod
    def _has_sync_done(buf, sync_id):
        i = 0
        while i + 8 <= len(buf):
            oid, sz_op = struct.unpack_from("<II", buf, i)
            sz, op = sz_op >> 16, sz_op & 0xFFFF
            if sz < 8 or i + sz > len(buf):
                break
            if oid == sync_id and op == 0:
                return True
            i += sz
        return False

    @staticmethod
    def _parse_globals(buf, reg_id):
        res = []
        i = 0
        while i + 8 <= len(buf):
            oid, sz_op = struct.unpack_from("<II", buf, i)
            sz, op = sz_op >> 16, sz_op & 0xFFFF
            if sz < 8 or i + sz > len(buf):
                break
            if oid == reg_id and op == 0 and i + 16 <= len(buf):
                name, slen = struct.unpack_from("<II", buf, i + 8)
                iface = buf[i + 16:i + 16 + slen].rstrip(b"\x00").decode(errors="replace")
                v_off = i + 16 + ((slen + 3) & ~3)
                ver = struct.unpack_from("<I", buf, v_off)[0] if v_off + 4 <= i + sz else 1
                res.append((name, iface, ver))
            i += sz
        return res

    @staticmethod
    def _parse_gamma_events(buf, ctl_id):
        size, failed = 0, False
        i = 0
        while i + 8 <= len(buf):
            oid, sz_op = struct.unpack_from("<II", buf, i)
            sz, op = sz_op >> 16, sz_op & 0xFFFF
            if sz < 8 or i + sz > len(buf):
                break
            if oid == ctl_id:
                if op == 0 and sz >= 12:
                    size = struct.unpack_from("<I", buf, i + 8)[0]
                elif op == 1:
                    failed = True
            i += sz
        return size, failed

    def set_rgb_multipliers(self, mult_rgb):
        with self._lock:
            if not self.supported or not self.sock or self.gamma_size <= 0:
                return False
            mr, mg, mb = mult_rgb
            n = self.gamma_size
            denom = max(1, n - 1)
            ramps = []
            for m in (mr, mg, mb):
                ramps.append(b"".join(
                    struct.pack("<H", max(0, min(65535, int(round((idx / denom) * 65535.0 * m)))))
                    for idx in range(n)
                ))
            data = b"".join(ramps)
            fd = os.memfd_create("pth-gamma") if hasattr(os, "memfd_create") else -1
            if fd < 0:
                return False
            try:
                os.write(fd, data)
                os.lseek(fd, 0, os.SEEK_SET)
                pkt = self._msg(self.gamma_ctl_id, 0, b"")
                cmsg = (socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", fd))
                self.sock.sendmsg([pkt], [cmsg])
                return True
            except OSError:
                self.supported = False
                return False
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def close(self):
        self.supported = False
        self.gamma_size = 0
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


class BrightnessController:
    """Egységes háttérvilágítás + DDC/CI + közös wlr gamma / szoftveres sötétítő vezérlő."""

    def __init__(self, settings_dict=None, on_overlay=None):
        self.settings = settings_dict if settings_dict is not None else pth_settings.defaults()
        self.on_overlay = on_overlay
        self.method = "overlay"
        self.backlight_path = None
        self.gamma = WlrGammaClient()
        self._ddc_lock = threading.Lock()
        self._ddc_pending = None
        self._ddc_busy = False
        disp = self.settings.get("display") or {}
        self.brightness = clamp_brightness(disp.get("brightness", DEFAULT_BRIGHTNESS))
        self.night_light = bool(disp.get("night_light", False))
        self.kelvin = clamp_kelvin(disp.get("night_light_kelvin", DEFAULT_NIGHT_KELVIN))
        self._detect_method()

    def _detect_method(self):
        bl = find_backlight_dir()
        if bl is not None:
            self.backlight_path = bl
            self.method = "backlight"
            self.gamma.probe_and_bind()
            return self.method
        if detect_ddc():
            self.method = "ddc"
            self.gamma.probe_and_bind()
            return self.method
        if self.gamma.probe_and_bind():
            self.method = "gamma"
            return self.method
        self.method = "overlay"
        return self.method

    def detect_async(self, done_cb=None):
        """Újraellenőrzi a kijelző módszereket háttérszálon (nem blokkolja az UI-t)."""
        def work():
            m = self._detect_method()
            if done_cb is not None:
                done_cb(m)
        threading.Thread(target=work, daemon=True).start()

    def set_state(self, brightness=None, night_light=None, save=True):
        if brightness is not None:
            self.brightness = clamp_brightness(brightness)
        if night_light is not None:
            self.night_light = bool(night_light)
        if save:
            disp = self.settings.setdefault("display", {})
            disp["brightness"] = self.brightness
            disp["night_light"] = self.night_light
            disp["night_light_kelvin"] = self.kelvin
            pth_settings.save(self.settings)
        self.apply()

    def apply(self):
        res = compute_combined_factors(self.brightness, self.night_light, self.method, self.kelvin)
        if self.method == "backlight" and self.backlight_path:
            self._apply_backlight(res["hw_pct"])
        elif self.method == "ddc":
            self._apply_ddc_async(res["hw_pct"])
        if self.gamma.supported:
            self.gamma.set_rgb_multipliers(res["gamma_rgb"])
        if self.on_overlay is not None:
            self.on_overlay(res["overlay_rgba"])
        return res

    def _apply_backlight(self, pct):
        if os.environ.get("PTH_TEST") or not self.backlight_path:
            return
        try:
            max_v = int(open(os.path.join(self.backlight_path, "max_brightness"), encoding="utf-8").read().strip())
            val = max(1, int(round(max_v * (pct / 100.0))))
            bfile = os.path.join(self.backlight_path, "brightness")
            if os.access(bfile, os.W_OK):
                with open(bfile, "w", encoding="utf-8") as f:
                    f.write(str(val))
                return
        except (OSError, ValueError):
            pass
        if os.path.isfile(ROOT_HELPER):
            subprocess.Popen(
                ["sudo", "-n", ROOT_HELPER, "backlight", str(int(pct))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def _apply_ddc_async(self, pct):
        if os.environ.get("PTH_TEST"):
            return
        with self._ddc_lock:
            self._ddc_pending = int(pct)
            if self._ddc_busy:
                return
            self._ddc_busy = True

        def work():
            while True:
                with self._ddc_lock:
                    v = self._ddc_pending
                    self._ddc_pending = None
                    if v is None:
                        self._ddc_busy = False
                        return
                _run_cmd(["ddcutil", "setvcp", "10", str(v)], timeout=4.0)

        threading.Thread(target=work, daemon=True).start()


def make_dimmer_overlay(launcher):
    """Létrehozza a teljes képernyős, áteresztő gtk4-layer-shell sötétítő / esti fény réteget."""
    import cairo
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None

    if not pth_ds.layer_shell_supported(LS):
        return None

    win = Gtk.Window(application=launcher, title="DimmerOverlay", decorated=False)
    win.set_can_focus(False)
    win.set_can_target(False)
    try:
        LS.init_for_window(win)
        LS.set_layer(win, LS.Layer.OVERLAY)
        for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
            LS.set_anchor(win, edge, True)
        LS.set_exclusive_zone(win, -1)
        LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
        LS.set_namespace(win, "pi5-touch-home-dimmer")
    except Exception:
        win.destroy()
        return None

    rgba_state = {"rgba": (0.0, 0.0, 0.0, 0.0)}
    area = Gtk.DrawingArea(hexpand=True, vexpand=True)
    area.set_can_target(False)

    def draw(_a, cr, w, h):
        r, g, b, a = rgba_state["rgba"]
        cr.set_source_rgba(r, g, b, a)
        cr.paint()

    area.set_draw_func(draw)
    win.set_child(area)

    def clear_input(*_):
        surf = win.get_surface()
        if surf is not None and hasattr(surf, "set_input_region"):
            surf.set_input_region(cairo.Region())

    win.connect("map", clear_input)
    win.connect("realize", clear_input)
    win.set_visible(False)

    def set_rgba(rgba):
        rgba_state["rgba"] = rgba
        a = rgba[3] if len(rgba) >= 4 else 0.0
        if a <= 0.004:
            if win.get_visible():
                win.set_visible(False)
            return
        if not win.get_visible():
            win.set_visible(True)
            win.present()
        clear_input()
        area.queue_draw()

    return {"win": win, "set_rgba": set_rgba}
