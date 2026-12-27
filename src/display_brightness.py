#!/usr/bin/env python3
"""Pi5 Touch Home – a kijelző fényereje.

Automatikus módszer-felismerés ebben a sorrendben:
  1. /sys/class/backlight/* (hardveres háttérvilágítás)
  2. DDC/CI (ddcutil, VCP 0x10)
  3. wlr gamma (zwlr_gamma_control_manager_v1)

Ha egyik sem elérhető a kijelzőn, a fényerő-állítás nem támogatott (`method = None`); szoftveres
előtét-réteg nincs. A GTK nélküli részek közvetlenül importálhatók és unittesztelhetők.

A korábbi Szemkímélő a monitor R/G/B erősítését írta át (DDC/CI 0x16, 0x18, 0x1A), és a monitor ezt
megjegyzi. Ha ilyen maradt, a restore_monitor() egyszer visszaírja az eredetit (Kezdőlap indulása,
eltávolító).
"""
import datetime
import glob
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time

import event_log as pth_event_log
import settings as pth_settings

DEFAULT_BRIGHTNESS = 100
MIN_HW_PCT = 5              # 0% csúszka = 5% kijelző-fényerő (soha nem teljesen fekete)
MAX_HW_PCT = 100
DDC_MIN_INTERVAL_S = 0.20   # legfeljebb 5 DDC-írás másodpercenként
GAMMA_MIN_SCALE = 0.20      # 0%-nál is olvasható maradjon a kijelző
# Teljes fényerőnél az USB-túláram miatt újraindításkor elveszhet az SSD, ezért a leállás és az indulás
# halványabb kijelzővel megy (a csúszka szerinti értékek; a leállási szolgáltatás ugyanezt írja).
SHUTDOWN_BRIGHTNESS = 40
BOOT_BRIGHTNESS = 50
DIM_STEPS = 4
DIM_STEP_MS = 220           # a DDC_MIN_INTERVAL_S fölött, így egyik lépés sem marad ki
ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
ERR_LOG = os.environ.get("PTH_ERROR_LOG") or os.path.expanduser("~/.cache/pi5-touch-home/errors.log")
_DDC_VCP_RE = re.compile(r"\bVCP\s+(?:0x)?10\s+C\s+(\d+)\s+(\d+)", re.IGNORECASE)

GAIN_CODES = ("16", "18", "1A")      # DDC/CI: piros, zöld, kék erősítés
GAINS_FILE = os.path.expanduser("~/.config/pi5-touch-home/ddc-gains.json")
_GAIN_RE = re.compile(r"\bVCP\s+(?:0x)?(16|18|1A)\s+C\s+(\d+)\s+(\d+)", re.IGNORECASE)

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


def ui_to_hw_pct(ui_pct):
    """Leképezi a 0–100% felületi fényerőt egyenletesen az 5–100% kijelző-tartományra."""
    u = clamp_brightness(ui_pct)
    return max(MIN_HW_PCT, min(MAX_HW_PCT, int(round(MIN_HW_PCT + (MAX_HW_PCT - MIN_HW_PCT) * (u / 100.0)))))


def hw_to_ui_pct(hw_pct):
    """Visszaleképezi a kijelző 5–100% értékét a 0–100% felületi csúszkára."""
    try:
        v = float(hw_pct)
    except (TypeError, ValueError):
        return DEFAULT_BRIGHTNESS
    if v <= MIN_HW_PCT:
        return 0
    return clamp_brightness((v - MIN_HW_PCT) * 100.0 / (MAX_HW_PCT - MIN_HW_PCT))


def ramp(start, end, steps=DIM_STEPS):
    """Egyenletes lépések `start` után `end`-ig (az utolsó pontosan `end`); üres, ha nincs mit állítani."""
    a, b = clamp_brightness(start), clamp_brightness(end)
    out = []
    for i in range(1, steps + 1):
        v = b if i == steps else int(round(a + (b - a) * i / steps))
        if v != (out[-1] if out else a):
            out.append(v)
    return out


def parse_ddc_brightness(text):
    """Kinyeri a `ddcutil getvcp 10 --brief` kimenetéből a (0..100%) aktuális értéket, vagy None."""
    m = _DDC_VCP_RE.search(str(text or ""))
    if not m:
        return None
    cur = int(m.group(1))
    max_v = int(m.group(2))
    if max_v <= 0:
        return None
    return max(0, min(100, int(round(cur * 100.0 / max_v))))


def _log_brightness_error(msg, value=None, rc=None):
    txt = pth_event_log.sanitize_log_text(str(msg or "Ismeretlen DDC-hiba")[:300])
    pth_event_log.log_event("display", "brightness_ddc_err", "display_brightness", ok=False, value=value, rc=rc, err=txt)
    if os.environ.get("PTH_TEST"):
        return
    try:
        parent = os.path.dirname(ERR_LOG)
        if parent:
            os.makedirs(parent, exist_ok=True)
        ts = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        with open(ERR_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] display_brightness: {txt}\n")
    except OSError:
        pass


def method_label(method):
    return METHOD_LABELS.get(str(method or "").strip().lower(), METHOD_UNSUPPORTED)


def brightness_factors(brightness_pct, method):
    """A közös gamma-szorzó (csak wlr gamma módban sötétít) és a hardveres fényerő."""
    if method not in ("backlight", "ddc", "gamma"):
        return {"gamma": 1.0, "hw_pct": DEFAULT_BRIGHTNESS}
    pct = clamp_brightness(brightness_pct)
    gamma = GAMMA_MIN_SCALE + (1.0 - GAMMA_MIN_SCALE) * (pct / 100.0) if method == "gamma" else 1.0
    return {"gamma": gamma, "hw_pct": ui_to_hw_pct(pct)}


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


def read_ddc_brightness(run_fn=None):
    """Lekéri a kijelző aktuális DDC/CI fényerejét (0..100%), vagy None ha nem olvasható."""
    if os.environ.get("PTH_TEST") and run_fn is None:
        return None
    rf = run_fn or _run_cmd
    rc, out, _ = rf(["ddcutil", "getvcp", "10", "--brief"], timeout=3.0)
    if rc != 0:
        return None
    return parse_ddc_brightness(out)


def parse_ddc_gains(text):
    """Az R/G/B erősítés a `ddcutil getvcp 16 18 1A --brief` kimenetéből, vagy None."""
    got = {m.group(1).upper(): (int(m.group(2)), int(m.group(3)))
           for m in _GAIN_RE.finditer(str(text or ""))}
    vals = [got.get(c, (0, 0)) for c in GAIN_CODES]
    if any(cur <= 0 or top <= 0 or cur > top for cur, top in vals):
        return None
    return tuple(cur for cur, _top in vals)


def read_ddc_gains(run_fn=None):
    if os.environ.get("PTH_TEST") and run_fn is None:
        return None
    rc, out, _ = (run_fn or _run_cmd)(["ddcutil", "getvcp", *GAIN_CODES, "--brief"], timeout=4.0)
    return parse_ddc_gains(out) if rc == 0 else None


def load_saved_gains(path=None):
    """A Szemkímélő előtti erősítések, ha a monitor még melegre van állítva."""
    try:
        with open(path or GAINS_FILE, encoding="utf-8") as f:
            v = json.load(f).get("original")
    except (OSError, ValueError, AttributeError):
        return None
    if (isinstance(v, list) and len(v) == 3
            and all(isinstance(x, int) and not isinstance(x, bool) and 0 < x <= 255 for x in v)):
        return tuple(v)
    return None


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

    def set_scale(self, scale):
        with self._lock:
            if not self.supported or not self.sock or self.gamma_size <= 0:
                return False
            n = self.gamma_size
            denom = max(1, n - 1)
            data = 3 * b"".join(
                struct.pack("<H", max(0, min(65535, int(round((idx / denom) * 65535.0 * scale)))))
                for idx in range(n))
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
        self._ddc_last_write_ts = 0.0
        self._bl_lock = threading.Lock()
        self._bl_pending = None
        self._bl_busy = False
        disp = self.settings.get("display") or {}
        self.brightness = clamp_brightness(disp.get("brightness", DEFAULT_BRIGHTNESS))
        self.temporary = None       # ideiglenes fényerő: a kijelzőn érvényes, a beállításokba nem kerül
        if not defer_detect:
            self._detect_method()
            self._sanitize_unsupported(save=persist_reset)

    def supports_brightness(self):
        return self.method in ("backlight", "ddc", "gamma")

    def _sanitize_unsupported(self, save=False):
        """A korábbi szoftveres fényerő mentett értékét visszaállítja, ha nincs támogatás."""
        changed = False
        disp = self.settings.setdefault("display", {})
        if not self.supports_brightness():
            self.brightness = DEFAULT_BRIGHTNESS
            if disp.get("brightness", DEFAULT_BRIGHTNESS) != DEFAULT_BRIGHTNESS:
                disp["brightness"] = DEFAULT_BRIGHTNESS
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
        restore_monitor()
        bl = find_backlight_dir()
        if bl is not None:
            return {"method": "backlight", "backlight_path": bl, "gamma": gamma}
        if detect_ddc():
            return {"method": "ddc", "backlight_path": None, "gamma": gamma, "hw_current": read_ddc_brightness()}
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
        self._sanitize_unsupported(save=persist_reset)
        if persist_reset:
            forget_night_light(self.settings)
        hw_cur = probe.get("hw_current")
        if self.method == "ddc" and hw_cur is not None and hw_cur < MIN_HW_PCT:
            pth_event_log.log_event(
                "display", "brightness_floor_restore", "display_brightness",
                hw_before=hw_cur, hw_target=ui_to_hw_pct(self.brightness), ui_pct=self.brightness,
            )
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

    def set_state(self, brightness=None, save=True):
        if brightness is not None and self.supports_brightness():
            self.brightness = clamp_brightness(brightness)
            self.temporary = None
        if save:
            disp = self.settings.setdefault("display", {})
            disp["brightness"] = self.brightness if self.supports_brightness() else DEFAULT_BRIGHTNESS
            pth_settings.save(self.settings)
        self.apply()

    def set_temporary(self, brightness):
        """Ideiglenes fényerő mentés nélkül; None: vissza a beállított értékre."""
        self.temporary = None if brightness is None else clamp_brightness(brightness)
        self.apply()

    def start(self, new_boot=False):
        """A Kezdőlap indulása: rendszerindítás után legfeljebb BOOT_BRIGHTNESS, egyébként a mentett érték."""
        if new_boot and self.supports_brightness() and self.brightness > BOOT_BRIGHTNESS:
            self.set_state(brightness=BOOT_BRIGHTNESS)
        else:
            self.apply()

    def apply(self):
        cur = self.brightness if self.temporary is None else self.temporary
        res = brightness_factors(cur, self.method)
        if self.method == "backlight" and self.backlight_path:
            self._apply_backlight(res["hw_pct"])
        elif self.method == "ddc":
            self._apply_ddc_async(res["hw_pct"])
        if self.gamma.supported:
            self.gamma.set_scale(res["gamma"])
        return res

    def _apply_backlight(self, pct):
        if os.environ.get("PTH_TEST") or not self.backlight_path:
            return
        safe_pct = max(MIN_HW_PCT, min(MAX_HW_PCT, int(pct)))
        try:
            max_v = int(open(os.path.join(self.backlight_path, "max_brightness"), encoding="utf-8").read().strip())
            val = max(1, int(round(max_v * (safe_pct / 100.0))))
            bfile = os.path.join(self.backlight_path, "brightness")
            if os.access(bfile, os.W_OK):
                with open(bfile, "w", encoding="utf-8") as f:
                    f.write(str(val))
                return
        except (OSError, ValueError):
            pass
        if os.path.isfile(ROOT_HELPER):
            self._apply_backlight_async(safe_pct)

    def _apply_backlight_async(self, pct, run_fn=None):
        """A root segédprogramon keresztüli háttérvilágítás-írást sorosítja (csak a legutolsó érték fut le)."""
        if os.environ.get("PTH_TEST"):
            return
        rf = run_fn or _run_cmd
        safe_pct = max(MIN_HW_PCT, min(MAX_HW_PCT, int(pct)))
        with self._bl_lock:
            self._bl_pending = safe_pct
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

    def _apply_ddc_async(self, pct, run_fn=None, sleep_fn=None, monotonic_fn=None,
                         min_interval_s=DDC_MIN_INTERVAL_S):
        """Ritkított, sorosított DDC/CI írás (max 5/mp, a végén mindig a pontos értékkel)."""
        if os.environ.get("PTH_TEST") and run_fn is None:
            return
        rf = run_fn or _run_cmd
        sf = sleep_fn or time.sleep
        mf = monotonic_fn or time.monotonic
        safe_pct = max(MIN_HW_PCT, min(MAX_HW_PCT, int(pct)))
        with self._ddc_lock:
            self._ddc_pending = safe_pct
            if self._ddc_busy:
                return
            self._ddc_busy = True

        def work():
            try:
                while True:
                    with self._ddc_lock:
                        v = self._ddc_pending
                        last_ts = self._ddc_last_write_ts
                        if v is None:
                            self._ddc_busy = False
                            return
                    elapsed = mf() - last_ts
                    if last_ts > 0.0 and elapsed < (min_interval_s - 1e-6):
                        sf(min_interval_s - elapsed)
                        # A várakozás alatt beérkezhetett frissebb csúszkaérték: azt írjuk ki.
                        continue
                    with self._ddc_lock:
                        v = self._ddc_pending
                        self._ddc_pending = None
                        if v is None:
                            self._ddc_busy = False
                            return
                    try:
                        rc, out, err = rf(["ddcutil", "setvcp", "10", str(v)], timeout=4.0)
                        if rc != 0:
                            detail = (err or out or f"rc={rc}").strip()
                            _log_brightness_error(f"ddcutil setvcp 10 {v} hiba: {detail}", value=v, rc=rc)
                    except Exception as e:
                        _log_brightness_error(f"ddcutil setvcp 10 {v} kivétel: {e}", value=v, rc=-1)
                    finally:
                        with self._ddc_lock:
                            self._ddc_last_write_ts = mf()
            finally:
                with self._ddc_lock:
                    self._ddc_busy = False

        threading.Thread(target=work, daemon=True).start()


class ShutdownDim:
    """Elhalványulás a leállítás megerősítésekor, és visszaállás, ha mégsem lesz belőle semmi.

    `cover(on)`: a képen futó sötétítés; `timeout_add` és `source_remove`: a GLib megfelelői.
    """

    def __init__(self, get_ctl, cover, timeout_add, source_remove):
        self._get_ctl = get_ctl
        self._cover = cover
        self._timeout_add = timeout_add
        self._source_remove = source_remove
        self._tid = 0
        self.active = False

    def dim(self, animate=True):
        ctl = self._get_ctl()
        if self.active or ctl is None or not ctl.supports_brightness() or ctl.brightness <= SHUTDOWN_BRIGHTNESS:
            return
        self.active = True
        self._cover(True)
        self._run(ctl, SHUTDOWN_BRIGHTNESS, animate)

    def restore(self, animate=True):
        if not self.active:
            return
        self.active = False
        self._cover(False)
        self._run(self._get_ctl(), None, animate)

    def _run(self, ctl, target, animate):
        """`target` None: vissza a beállított értékre."""
        if self._tid:
            self._source_remove(self._tid)
            self._tid = 0
        cur = ctl.brightness if ctl.temporary is None else ctl.temporary
        steps = ramp(cur, ctl.brightness if target is None else target)[:-1] if animate else []
        steps.append(target)

        def step():
            ctl.set_temporary(steps.pop(0))
            if steps:
                return True
            self._tid = 0
            return False

        if step():
            self._tid = self._timeout_add(DIM_STEP_MS, step)


def restore_monitor(run_fn=None):
    """A Szemkímélő előtti színerősítés visszaírása a monitorba. Igaz, ha a monitor az eredeti
    értékekkel áll, vagy sosem melegítettük; a feljegyzés csak siker után törlődik."""
    if not os.path.exists(GAINS_FILE) or (os.environ.get("PTH_TEST") and run_fn is None):
        return True
    rf = run_fn or _run_cmd
    want = load_saved_gains()
    done = want is None                     # sérült feljegyzés: nincs mit visszaírni
    for _try in range(2):
        if done or read_ddc_gains(rf) == want:
            break
        args = [x for code, v in zip(GAIN_CODES, want, strict=True) for x in (code, str(v))]
        rf(["ddcutil", "setvcp", *args], timeout=6.0)
    done = done or read_ddc_gains(rf) == want
    if done:
        try:
            os.unlink(GAINS_FILE)
        except OSError:
            pass
    else:
        _log_brightness_error(f"a monitor nem vette vissza az eredeti színerősítést: {want}")
    pth_event_log.log_event("display", "monitor_colors_restored", "display_brightness", ok=done)
    return done


def forget_night_light(cfg, path=None):
    """A Szemkímélő beállításának törlése a fájlból, de csak ha a monitor már az eredeti színekkel áll.
    (A settings.load() a megszűnt kulcsokat eldobja, ezért elég újramenteni.)"""
    try:
        with open(path or pth_settings.settings_path(), encoding="utf-8") as f:
            stale = "night_light" in (json.load(f).get("display") or {})
    except (OSError, ValueError, AttributeError):
        return False
    if not stale or os.path.exists(GAINS_FILE):
        return False
    pth_settings.save(cfg, path)
    return True


if __name__ == "__main__":
    if sys.argv[1:] == ["restore-monitor"]:
        sys.exit(0 if restore_monitor() else 1)
    print("Használat: display_brightness.py restore-monitor", file=sys.stderr)
    sys.exit(64)
