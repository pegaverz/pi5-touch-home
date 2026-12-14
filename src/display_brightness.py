#!/usr/bin/env python3
"""Pi5 Touch Home – Fényerő és Esti fény közös vezérlő.

Automatikus fényerő-módszer felismerés ebben a sorrendben:
  1. /sys/class/backlight/* (hardveres háttérvilágítás)
  2. DDC/CI (ddcutil, VCP 0x10)
  3. wlr gamma (zwlr_gamma_control_manager_v1)

Ha egyik valódi módszer sem elérhető a kijelzőn, a fényerő-állítás és az esti fény
nem támogatott (`method = None`); szoftveres előtét-réteg nincs.
Az esti fény (3400 K, csak működő wlr gamma mellett) és a fényerő közös állapotból
dolgozik, így nem írják felül egymást. A GTK nélküli részek közvetlenül importálhatók
és unittesztelhetők.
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
ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")

METHOD_UNSUPPORTED = "Ez a kijelző nem támogatja a fényerő állítását."
METHOD_LABELS = {
    "backlight": "Háttérvilágítás (/sys/class/backlight)",
    "ddc": "Képernyő (DDC/CI)",
    "gamma": "Képernyőszínek (wlr gamma)",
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
    return METHOD_LABELS.get(str(method or "").strip().lower(), METHOD_UNSUPPORTED)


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
    """Kiszámolja a közös (r, g, b) gamma-szorzót és a hardveres fényerőt.

    Hardveres fényerőnél (`backlight` / `ddc`) a gamma csak 1.0 × esti_fény szorzót ad,
    így nem sötétít duplán. Működő `gamma` módban együttesen számolja mindkettőt.
    Ha nincs támogatott módszer (`None`), változatlan (1.0, 1.0, 1.0) / 100%-ot ad.
    """
    if method not in ("backlight", "ddc", "gamma"):
        return {"gamma_rgb": (1.0, 1.0, 1.0), "hw_pct": DEFAULT_BRIGHTNESS}
    pct = clamp_brightness(brightness_pct)
    nl = bool(night_light)
    kr, kg, kb = kelvin_rgb_multipliers(kelvin if nl else 6500)
    if method in ("backlight", "ddc"):
        bscale = 1.0
    else:
        bscale = GAMMA_MIN_SCALE + (1.0 - GAMMA_MIN_SCALE) * (pct / 100.0)
    gamma_mult = (bscale * kr, bscale * kg, bscale * kb)
    return {"gamma_rgb": gamma_mult, "hw_pct": pct}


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
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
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
    """Egységes háttérvilágítás + DDC/CI + wlr gamma vezérlő (előtét-réteg nélkül)."""

    def __init__(self, settings_dict=None, persist_reset=False, defer_detect=False):
        self.settings = settings_dict if settings_dict is not None else pth_settings.defaults()
        self.method = None
        self.backlight_path = None
        self.gamma = WlrGammaClient()
        self._ddc_lock = threading.Lock()
        self._ddc_pending = None
        self._ddc_busy = False
        self._bl_lock = threading.Lock()
        self._bl_pending = None
        self._bl_busy = False
        disp = self.settings.get("display") or {}
        self.brightness = clamp_brightness(disp.get("brightness", DEFAULT_BRIGHTNESS))
        self.night_light = bool(disp.get("night_light", False))
        self.kelvin = clamp_kelvin(disp.get("night_light_kelvin", DEFAULT_NIGHT_KELVIN))
        if not defer_detect:
            self._detect_method()
            self._sanitize_unsupported(save=persist_reset)

    def supports_brightness(self):
        return self.method in ("backlight", "ddc", "gamma")

    def supports_night_light(self):
        return self.method == "gamma" or bool(self.gamma.supported)

    def _sanitize_unsupported(self, save=False):
        """A korábbi szoftveres fényerő/esti fény mentett értékeit visszaállítja, ha nincs támogatás."""
        changed = False
        disp = self.settings.setdefault("display", {})
        if not self.supports_brightness():
            self.brightness = DEFAULT_BRIGHTNESS
            if disp.get("brightness", DEFAULT_BRIGHTNESS) != DEFAULT_BRIGHTNESS:
                disp["brightness"] = DEFAULT_BRIGHTNESS
                changed = True
        if not self.supports_night_light():
            self.night_light = False
            if disp.get("night_light", False):
                disp["night_light"] = False
                changed = True
        if save and changed:
            pth_settings.save(self.settings)

    def _probe_hardware(self):
        """Háttérszálon is biztonságosan futtatható kijelző-felderítés (nem módosít self állapotot)."""
        gamma = WlrGammaClient()
        if os.environ.get("PTH_TEST"):
            demo_m = os.environ.get("PTH_DEMO_BRIGHT_METHOD", "").strip().lower()
            if demo_m in ("backlight", "ddc", "gamma"):
                if demo_m == "gamma":
                    gamma.supported = True
                return {"method": demo_m, "backlight_path": None, "gamma": gamma}
        bl = find_backlight_dir()
        if bl is not None:
            gamma.probe_and_bind()
            return {"method": "backlight", "backlight_path": bl, "gamma": gamma}
        if detect_ddc():
            gamma.probe_and_bind()
            return {"method": "ddc", "backlight_path": None, "gamma": gamma}
        if gamma.probe_and_bind():
            return {"method": "gamma", "backlight_path": None, "gamma": gamma}
        return {"method": None, "backlight_path": None, "gamma": gamma}

    def _commit_detection(self, probe, persist_reset=False):
        """A felderítés eredményét a főszálon alkalmazza a vezérlőre és a beállításokra."""
        old_gamma = self.gamma
        new_gamma = probe.get("gamma")
        if new_gamma is not None and new_gamma is not old_gamma:
            if old_gamma is not None:
                old_gamma.close()
            self.gamma = new_gamma
        self.backlight_path = probe.get("backlight_path")
        self.method = probe.get("method")
        disp = self.settings.get("display") or {}
        self.brightness = clamp_brightness(disp.get("brightness", self.brightness))
        self.night_light = bool(disp.get("night_light", self.night_light))
        self.kelvin = clamp_kelvin(disp.get("night_light_kelvin", self.kelvin))
        self._sanitize_unsupported(save=persist_reset)
        return self.method

    def _detect_method(self):
        probe = self._probe_hardware()
        old_gamma = self.gamma
        new_gamma = probe.get("gamma")
        if new_gamma is not None and new_gamma is not old_gamma:
            if old_gamma is not None:
                old_gamma.close()
            self.gamma = new_gamma
        self.backlight_path = probe.get("backlight_path")
        self.method = probe.get("method")
        return self.method

    @staticmethod
    def _dispatch_main(fn, dispatch_fn=None):
        if dispatch_fn is not None:
            dispatch_fn(fn)
            return
        try:
            from gi.repository import GLib
            GLib.idle_add(lambda: (fn(), False)[1])
            return
        except Exception:
            pass
        fn()

    def detect_async(self, done_cb=None, persist_reset=False, dispatch_fn=None):
        """Újraellenőrzi a kijelző módszereket háttérszálon; az állapotot és a callbacket főszálon frissíti."""
        def work():
            probe = self._probe_hardware()

            def finish():
                m = self._commit_detection(probe, persist_reset=persist_reset)
                if done_cb is not None:
                    done_cb(m)

            self._dispatch_main(finish, dispatch_fn=dispatch_fn)

        threading.Thread(target=work, daemon=True).start()

    def set_state(self, brightness=None, night_light=None, save=True):
        if brightness is not None and self.supports_brightness():
            self.brightness = clamp_brightness(brightness)
        if night_light is not None and self.supports_night_light():
            self.night_light = bool(night_light)
        if save:
            disp = self.settings.setdefault("display", {})
            disp["brightness"] = self.brightness if self.supports_brightness() else DEFAULT_BRIGHTNESS
            disp["night_light"] = self.night_light if self.supports_night_light() else False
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
            self._apply_backlight_async(pct)

    def _apply_backlight_async(self, pct, run_fn=None):
        """A root segédprogramon keresztüli háttérvilágítás-írást sorosítja (csak a legutolsó érték fut le)."""
        if os.environ.get("PTH_TEST"):
            return
        rf = run_fn or _run_cmd
        with self._bl_lock:
            self._bl_pending = int(pct)
            if self._bl_busy:
                return
            self._bl_busy = True

        def work():
            while True:
                with self._bl_lock:
                    v = self._bl_pending
                    self._bl_pending = None
                    if v is None:
                        self._bl_busy = False
                        return
                rf(["sudo", "-n", ROOT_HELPER, "backlight", str(v)], timeout=4.0)

        threading.Thread(target=work, daemon=True).start()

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
