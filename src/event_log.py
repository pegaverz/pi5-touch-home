#!/usr/bin/env python3
"""Pi5 Touch Home – „fekete doboz” eseménynapló és diagnosztikai csomag.

Közös, időbélyeges, soronként JSON (JSONL) eseménynapló (~/.cache/pi5-touch-home/events.log),
rotálva és gzip-pel tömörítve (max. néhány MB).

Tulajdonságok:
  - Nem blokkolja a főszálat (hosszú életű folyamatoknál pufferelt háttérszál, 2 mp / 16 sor).
  - SSD-kímélő (kötegelt O_APPEND írás, 2 MB rotálás, max. 3 tömörített archívum).
  - Személyes adat (jelszó, WiFi-jelszó, SSID, token, gépelt szöveg) automatikusan kiszűrve.
  - CLI: pi5-touch-home-events 07:10-07:15 | --last 10m | --cat nav,app | --json
  - Diagnosztikai csomag: export_diagnostic_bundle() -> ~/Könyvtár/Hibanaplók/hibanaplo-*.tar.gz
"""
import atexit
import datetime
try:
    import fcntl
except ImportError:  # Windows unittest
    fcntl = None
import gzip
import io
import ipaddress
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

MAX_BYTES = 2 * 1024 * 1024
MAX_ARCHIVES = 3
MAX_DIAG_BUNDLES = 10
QUEUE_MAX = 2048
FLUSH_INTERVAL_S = 2.0
FLUSH_BATCH = 16
MAX_STR_LEN = 240
LOG_EXCERPT_BYTES = 256 * 1024

ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")

# Kulcsszavak, amelyek értéke SOHA nem kerülhet a naplóba (kisbetűs részstring-egyezés)
_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "passphrase",
    "_pw",
    "pw_",
    "_pwd",
    "secret",
    "token",
    "ssid",
    "psk",
    "typed",
    "keystroke",
    "input_text",
    "search_text",
    "query",
    "bearer",
    "authorization",
    "cookie",
    "credential",
    "authsig",
    "api_key",
    "apikey",
)
_SENSITIVE_EXACT_KEYS = frozenset({"pw", "pwd", "pass", "text", "key"})

_SENSITIVE_LINE_RE = re.compile(
    r"(password|passwd|passphrase|psk|bearer\s+\S+|authorization:|token=|authsig|api_key|apikey)",
    re.IGNORECASE,
)

_LOCAL_IPV4_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("255.0.0.0/8"),
)
_LOCAL_IPV6_NETS = (
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("fe80::/10"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("ff00::/8"),
)
_NON_EMAIL_SUFFIXES = (
    ".service", ".socket", ".target", ".timer", ".mount",
    ".device", ".slice", ".scope", ".path", ".automount", ".swap",
)

_HDR_BEARER_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization)\s*([:=])\s*(?!\[REJTVE:)(?:bearer|basic)\s+[^\s\"',;\)\]}]+"
)
_HDR_JSON_RE = re.compile(
    r'(?i)(")(authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-auth-token)'
    r'(")(\s*:\s*")([^"\\]*(?:\\.[^"\\]*)*)(")'
)
_HDR_PLAIN_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-auth-token)"
    r"\s*([:=])\s*(?!\[REJTVE:)([^\r\n\"\}\]]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+(?!\[REJTVE:)[A-Za-z0-9._~+/=-]{6,}")
_URL_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)(?!\[REJTVE:)([^/\s:@?#]+:[^/\s@?#]+)@")
_URL_PARAM_RE = re.compile(
    r"(?i)([?&](?:token|access_token|refresh_token|id_token|auth|authsig|api_key|apikey|"
    r"key|secret|password|passwd|pwd|pw|pass|session|sid|sig|signature|cookie|credential|"
    r"code|psk)=)(?!\[REJTVE:)([^&\s\"'<>#\]\)\}]+)"
)
_NM_SSID_RE = re.compile(
    r"(?i)(Config:\s*added\s*'ssid'\s*value\s*|Trying to associate with SSID\s*|"
    r"Activation:\s*starting connection\s*)([\'\"])(?!\[REJTVE:)([^\'\"]+)\2"
)
_NM_PSK_RE = re.compile(
    r"(?i)(Config:\s*added\s*'psk'\s*value\s*)([\'\"])(?!\[REJTVE:)([^\'\"]+)\2"
)
_SENSITIVE_KV_KEYS = (
    r"password|passwd|passphrase|pwd|pw|wifi_pw|smb_pw|wpa_passphrase|"
    r"psk|wpa_psk|ssid|essid|wifi_ssid|ap_ssid|"
    r"api_key|apikey|secret_key|client_secret|auth_key|access_key|signing_key|private_key|"
    r"token|access_token|refresh_token|id_token|auth_token|authsig|secret|credential"
)
_JSON_KV_RE = re.compile(
    rf'(?i)(")({_SENSITIVE_KV_KEYS})(")(\s*:\s*")(?!\[REJTVE:)([^"\\]*(?:\\.[^"\\]*)*)(")'
)
_QUOTED_KV_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_])({_SENSITIVE_KV_KEYS})(\s*[:=]\s*)([\'\"])(?!\[REJTVE:)([^\'\"\r\n]*)\3"
)
_PLAIN_KV_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_])({_SENSITIVE_KV_KEYS})(\s*[:=]\s*)(?!\[REJTVE:)([^\s,;)\]\}}\'\"&]+)"
)
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{20,}|"
    r"sk-(?:live|test|proj)-[A-Za-z0-9_-]{16,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,})\b"
)
_MAC_RE = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_IPV4_RE = re.compile(
    r"(?<![0-9A-Za-z._-])"
    r"((?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3})"
    r"(?![0-9A-Za-z._-])"
)
_IPV6_RE = re.compile(r"(?<![0-9A-Fa-f:])((?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4})(?![0-9A-Za-z:])")


def _tag_for_key(key):
    kl = str(key or "").lower()
    if "psk" in kl:
        return "psk"
    if "ssid" in kl:
        return "ssid"
    if any(p in kl for p in ("password", "passwd", "passphrase", "pwd", "pw", "pass")):
        return "password"
    if "key" in kl:
        return "api_key"
    return "token"


def _is_local_ip_obj(ip):
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _is_local_ip_obj(ip.ipv4_mapped)
        return any(ip in net for net in _LOCAL_IPV6_NETS)
    return any(ip in net for net in _LOCAL_IPV4_NETS)


def _sanitize_line(ln):
    s = str(ln or "")
    if not s:
        return s
    s = _HDR_JSON_RE.sub(r'\1\2\3\4[REJTVE:header]\6', s)
    s = _HDR_BEARER_RE.sub(r"\1\2 [REJTVE:header]", s)
    s = _HDR_PLAIN_RE.sub(r"\1\2 [REJTVE:header]", s)
    s = _BEARER_RE.sub(r"\1 [REJTVE:token]", s)
    s = _URL_USERINFO_RE.sub(r"\1[REJTVE:auth]@", s)

    def _url_param_sub(m):
        name = m.group(1).lstrip("?&").rstrip("=").lower()
        tag = _tag_for_key(name) if name != "key" else "key"
        return f"{m.group(1)}[REJTVE:{tag}]"

    s = _URL_PARAM_RE.sub(_url_param_sub, s)
    s = _NM_SSID_RE.sub(r"\1\2[REJTVE:ssid]\2", s)
    s = _NM_PSK_RE.sub(r"\1\2[REJTVE:psk]\2", s)
    s = _JSON_KV_RE.sub(
        lambda m: f'{m.group(1)}{m.group(2)}{m.group(3)}{m.group(4)}[REJTVE:{_tag_for_key(m.group(2))}]{m.group(6)}',
        s,
    )
    s = _QUOTED_KV_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REJTVE:{_tag_for_key(m.group(1))}]{m.group(3)}",
        s,
    )
    s = _PLAIN_KV_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}[REJTVE:{_tag_for_key(m.group(1))}]",
        s,
    )
    s = _KNOWN_TOKEN_RE.sub("[REJTVE:token]", s)
    s = _MAC_RE.sub("[REJTVE:mac]", s)

    def _email_sub(m):
        dom = m.group(1).lower()
        if dom.endswith(_NON_EMAIL_SUFFIXES):
            return m.group(0)
        return "[REJTVE:email]"

    s = _EMAIL_RE.sub(_email_sub, s)

    def _ipv4_sub(m):
        raw_ip = m.group(1)
        try:
            ip = ipaddress.IPv4Address(raw_ip)
        except ValueError:
            return raw_ip
        return raw_ip if _is_local_ip_obj(ip) else "[REJTVE:ip]"

    def _ipv6_sub(m):
        raw_ip = m.group(1)
        try:
            ip = ipaddress.IPv6Address(raw_ip)
        except ValueError:
            return raw_ip
        return raw_ip if _is_local_ip_obj(ip) else "[REJTVE:ip]"

    s = _IPV4_RE.sub(_ipv4_sub, s)
    s = _IPV6_RE.sub(_ipv6_sub, s)
    return s


def sanitize_log_text(text):
    """Kiszűri az érzékeny adatokat (jelszó, token, kulcs, fejléc, SSID, MAC, külső IP, email)."""
    raw = str(text or "")
    if not raw:
        return ""
    ends_nl = raw.endswith("\n")
    out = [_sanitize_line(ln) for ln in raw.splitlines()]
    joined = "\n".join(out)
    return joined + ("\n" if ends_nl and joined else "")


def log_path(home_dir=None):
    """Az aktív eseménynapló útvonala (tesztben PTH_EVENTS_LOG felülírja)."""
    env_p = os.environ.get("PTH_EVENTS_LOG")
    if env_p:
        return env_p
    home = home_dir or os.path.expanduser("~")
    return os.path.join(home, ".cache", "pi5-touch-home", "events.log")


def _logging_disabled():
    return bool(os.environ.get("PTH_TEST") and not os.environ.get("PTH_EVENTS_LOG"))


def _is_sensitive_key(k):
    low = str(k or "").strip().lower()
    if not low:
        return False
    if low in _SENSITIVE_EXACT_KEYS:
        return True
    return any(part in low for part in _SENSITIVE_KEY_PARTS)


def _clean_str(val):
    s = str(val).replace("\r", " ").replace("\n", " ")
    s = sanitize_log_text(s)
    if len(s) > MAX_STR_LEN:
        s = s[:MAX_STR_LEN - 1] + "…"
    return s


def sanitize_value(val, depth=0):
    if depth > 4:
        return _clean_str(val)
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return round(val, 3)
    if isinstance(val, str):
        return _clean_str(val)
    if isinstance(val, dict):
        return sanitize_data(val, _depth=depth + 1)
    if isinstance(val, (list, tuple)):
        return [sanitize_value(x, depth=depth + 1) for x in val[:24]]
    return _clean_str(val)


OSK_ALLOWED_ACTIONS = frozenset({"allow", "block", "reveal", "hide", "toggle"})
OSK_ALLOWED_REASONS = frozenset({
    "fail_open",
    "android",
    "manual_btn",
    "launcher_tap",
    "manual_closed",
    "typing_next_field",
    "user_tap",
    "auto_focus_blocked",
    "calculator_manual_only",
    "ignored_switch_tap",
    "ignored_bar",
    "ignored_osk",
    "ignored_drag",
    "ignored_long_press",
    "ignored_calculator",
    "ignored_manual_closed",
    "ignored_unknown_pos",
    "new_signal_after_manual_close",
    "hide_key",
    "device_reconnected",
    "photo_frame",
    "toast",
    "ignored_overlay",
    "overlay_focus_return",
    "overlay_return",
    "panel",
})


def sanitize_data(data, cat="", _depth=0):
    """Eltávolítja az érzékeny mezőket; OSK-nál csak visible/source és rögzített action/reason marad."""
    if not isinstance(data, dict):
        return {}
    out = {}
    cat_l = str(cat or "").strip().lower()
    for k, v in data.items():
        ks = str(k or "").strip()
        if not ks or _is_sensitive_key(ks):
            continue
        if cat_l == "osk":
            if ks in ("visible", "source"):
                out[ks] = sanitize_value(v, depth=_depth)
            elif ks == "action" and isinstance(v, str) and v in OSK_ALLOWED_ACTIONS:
                out[ks] = v
            elif ks == "reason" and isinstance(v, str) and v in OSK_ALLOWED_REASONS:
                out[ks] = v
            continue
        if cat_l == "net" and ks.lower() in ("name", "network", "wifi", "ap", "bssid"):
            continue
        out[ks] = sanitize_value(v, depth=_depth)
    return out


def _iso_now(dt=None):
    if dt is None:
        dt = datetime.datetime.now().astimezone()
    return dt.isoformat(timespec="milliseconds")


def make_record(cat, ev, src="", data=None, ts=None, pid=None):
    cat_s = _clean_str(cat or "sys").lower()
    ev_s = _clean_str(ev or "event")
    rec = {
        "ts": ts or _iso_now(),
        "cat": cat_s,
        "ev": ev_s,
        "src": _clean_str(src or ""),
        "pid": int(os.getpid() if pid is None else pid),
        "d": sanitize_data(data or {}, cat=cat_s),
    }
    return rec


def _rotate_locked(path, max_bytes=MAX_BYTES, max_archives=MAX_ARCHIVES):
    try:
        if not os.path.exists(path) or os.path.getsize(path) < max_bytes:
            return
    except OSError:
        return
    # Régebbi archívumok léptetése
    for i in range(max_archives, 1, -1):
        src = f"{path}.{i - 1}.gz"
        dst = f"{path}.{i}.gz"
        if os.path.exists(src):
            try:
                os.replace(src, dst)
            except OSError:
                pass
    tmp_gz = f"{path}.1.gz.tmp.{os.getpid()}"
    dst_gz = f"{path}.1.gz"
    try:
        fd_gz = os.open(tmp_gz, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with open(path, "rb") as fin, os.fdopen(fd_gz, "wb") as raw_out, \
                gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=raw_out) as fout:
            shutil.copyfileobj(fin, fout, length=65536)
        os.replace(tmp_gz, dst_gz)
        # Aktív napló ürítése (O_APPEND írók a következő sorral újat kezdenek)
        fd = os.open(path, os.O_WRONLY | os.O_TRUNC, 0o600)
        os.close(fd)
    except OSError:
        try:
            os.unlink(tmp_gz)
        except OSError:
            pass


def _write_lines_atomic(path, lines, max_bytes=MAX_BYTES, max_archives=MAX_ARCHIVES):
    if not lines:
        return
    parent = os.path.dirname(path) or "."
    try:
        os.makedirs(parent, mode=0o700, exist_ok=True)
    except OSError:
        return
    payload = ("\n".join(lines) + "\n").encode("utf-8", errors="replace")
    lock_p = os.path.join(parent, "." + os.path.basename(path) + ".lock")
    lock_fd = None
    try:
        if fcntl is not None:
            lock_fd = os.open(lock_p, os.O_WRONLY | os.O_CREAT, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        _rotate_locked(path, max_bytes=max_bytes, max_archives=max_archives)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            view = memoryview(payload)
            written = 0
            while written < len(view):
                n = os.write(fd, view[written:])
                if n <= 0:
                    break
                written += n
        finally:
            os.close(fd)
        _rotate_locked(path, max_bytes=max_bytes, max_archives=max_archives)
    except OSError:
        pass
    finally:
        if lock_fd is not None:
            try:
                os.close(lock_fd)
            except OSError:
                pass


class EventLogger:
    """Háttérszálon pufferelő, SSD-kímélő eseménynaplózó."""

    def __init__(self, path=None, flush_interval_s=FLUSH_INTERVAL_S,
                 flush_batch=FLUSH_BATCH, max_bytes=MAX_BYTES,
                 max_archives=MAX_ARCHIVES):
        self._path = path
        self._flush_interval_s = max(0.05, float(flush_interval_s))
        self._flush_batch = max(1, int(flush_batch))
        self._max_bytes = int(max_bytes)
        self._max_archives = int(max_archives)
        self._q = queue.Queue(maxsize=QUEUE_MAX)
        self._stop = threading.Event()
        self._flush_ev = threading.Event()
        self._flushed_ev = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self.dropped = 0

    def _target_path(self):
        return self._path or log_path()

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="pth-event-log", daemon=True)
            self._thread.start()

    def is_running(self):
        t = self._thread
        return bool(t is not None and t.is_alive())

    def emit(self, cat, ev, src="", data=None, immediate=False):
        if _logging_disabled() and self._path is None:
            return
        rec = make_record(cat, ev, src=src, data=data)
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
        if immediate or not self.is_running():
            _write_lines_atomic(
                self._target_path(),
                [line],
                max_bytes=self._max_bytes,
                max_archives=self._max_archives,
            )
            return
        try:
            self._q.put_nowait(line)
        except queue.Full:
            self.dropped += 1

    def flush(self, timeout=2.0):
        if not self.is_running():
            return
        self._flushed_ev.clear()
        self._flush_ev.set()
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        self._flushed_ev.wait(timeout=timeout)

    def stop(self, timeout=2.0):
        t = self._thread
        if t is None:
            return
        self._stop.set()
        self._flush_ev.set()
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        t.join(timeout=timeout)

    def _drain_batch(self, buf):
        while len(buf) < self._flush_batch:
            try:
                item = self._q.get_nowait()
                if item is not None:
                    buf.append(item)
            except queue.Empty:
                break

    def _run(self):
        buf = []
        last_flush = time.monotonic()
        while True:
            if not buf:
                if self._stop.is_set() or self._flush_ev.is_set():
                    self._drain_batch(buf)
                else:
                    item = self._q.get()
                    if item is not None:
                        buf.append(item)
            elif len(buf) < self._flush_batch and not self._flush_ev.is_set() and not self._stop.is_set():
                rem = self._flush_interval_s - (time.monotonic() - last_flush)
                if rem > 0:
                    try:
                        item = self._q.get(timeout=rem)
                        if item is not None:
                            buf.append(item)
                    except queue.Empty:
                        pass
            self._drain_batch(buf)
            now_m = time.monotonic()
            want_flush = (
                len(buf) >= self._flush_batch
                or (buf and (now_m - last_flush) >= self._flush_interval_s)
                or self._flush_ev.is_set()
                or self._stop.is_set()
            )
            if want_flush:
                if self._flush_ev.is_set() or self._stop.is_set():
                    while True:
                        try:
                            item = self._q.get_nowait()
                            if item is not None:
                                buf.append(item)
                        except queue.Empty:
                            break
                if buf:
                    _write_lines_atomic(
                        self._target_path(),
                        buf,
                        max_bytes=self._max_bytes,
                        max_archives=self._max_archives,
                    )
                    buf.clear()
                last_flush = time.monotonic()
                if self._flush_ev.is_set():
                    self._flush_ev.clear()
                    self._flushed_ev.set()
            if self._stop.is_set() and self._q.empty() and not buf:
                break


_GLOBAL_LOGGER = EventLogger()
_ATEXIT_REGISTERED = False


def enable_async_writer():
    """Elindítja a globális háttérszálas, pufferelt eseményírót (hosszú életű folyamatokhoz)."""
    global _ATEXIT_REGISTERED
    if _logging_disabled():
        return
    _GLOBAL_LOGGER.start()
    if not _ATEXIT_REGISTERED:
        _ATEXIT_REGISTERED = True
        atexit.register(flush_and_stop)


def flush_events(timeout=1.5):
    _GLOBAL_LOGGER.flush(timeout=timeout)


def flush_and_stop(timeout=1.5):
    _GLOBAL_LOGGER.stop(timeout=timeout)


def log_event(cat, ev, src="", immediate=False, **data):
    """Biztonságos, kivételmentes eseménynaplózás bármely modulból."""
    try:
        _GLOBAL_LOGGER.emit(cat, ev, src=src, data=data, immediate=immediate)
    except Exception:  # noqa: S110  # a naplózó belső hibája nem okozhat rekurziót vagy összeomlást
        pass


# ------------------------------------------------------------------ olvasó & CLI
def _parse_time_bound(spec, ref_now=None, is_end=False):
    """Értelmez egy időpontot: 'HH:MM', 'HH:MM:SS' vagy ISO dátum-idő."""
    s = str(spec or "").strip()
    if not s:
        return None
    ref = ref_now or datetime.datetime.now().astimezone()
    tz = ref.tzinfo
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m:
        hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
            raise ValueError(f"érvénytelen időpont: {s}")
        if is_end and m.group(3) is None:
            return ref.replace(hour=hh, minute=mm, second=59, microsecond=999999)
        return ref.replace(hour=hh, minute=mm, second=ss, microsecond=999999 if is_end else 0)
    dt = datetime.datetime.fromisoformat(s.replace(" ", "T"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt


def parse_time_window(spec, ref_now=None):
    """Időablak értelmezése: '07:10-07:15' vagy '07:10–07:15' -> (start_dt, end_dt)."""
    s = str(spec or "").strip()
    if not s:
        return None, None
    # Támogatja az en-dash (–), em-dash (—) és a kötőjel (-) elválasztót (ISO dátum közbeni '-' nem törik)
    if "–" in s:
        left, right = s.split("–", 1)
    elif "—" in s:
        left, right = s.split("—", 1)
    elif ".." in s:
        left, right = s.split("..", 1)
    else:
        m = re.match(r"^(\d{1,2}:\d{2}(?::\d{2})?)\s*-\s*(\d{1,2}:\d{2}(?::\d{2})?)$", s)
        if not m:
            raise ValueError(f"érvénytelen időablak: {s} (pl. 07:10-07:15)")
        left, right = m.group(1), m.group(2)
    t0 = _parse_time_bound(left, ref_now=ref_now, is_end=False)
    t1 = _parse_time_bound(right, ref_now=ref_now, is_end=True)
    return t0, t1


def parse_last_duration(spec):
    """'10m', '30s', '2h' -> datetime.timedelta."""
    m = re.fullmatch(r"\s*(\d+)\s*([smhdSMHD]?)\s*", str(spec or ""))
    if not m:
        raise ValueError(f"érvénytelen időtartam: {spec} (pl. 10m, 30s, 2h)")
    val = int(m.group(1))
    unit = (m.group(2) or "m").lower()
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return datetime.timedelta(seconds=val * mult)


def _iter_log_files(path):
    """Kronológiai sorrendben adja vissza a létező tömörített és aktív naplófájlokat."""
    files = []
    for i in range(MAX_ARCHIVES, 0, -1):
        p = f"{path}.{i}.gz"
        if os.path.isfile(p):
            files.append((p, True))
    if os.path.isfile(path):
        files.append((path, False))
    return files


def read_events(path=None, start_dt=None, end_dt=None, categories=None, limit=None):
    """Beolvassa és szűri az eseményeket a rotált + aktív naplófájlokból."""
    p = path or log_path()
    cats = {str(c).strip().lower() for c in categories if str(c).strip()} if categories else None
    out = []
    for fp, is_gz in _iter_log_files(p):
        try:
            opener = (lambda x: gzip.open(x, "rt", encoding="utf-8", errors="replace")) if is_gz else (
                lambda x: open(x, "r", encoding="utf-8", errors="replace")
            )
            with opener(fp) as f:
                for line in f:
                    s = line.strip()
                    if not s or not s.startswith("{"):
                        continue
                    try:
                        rec = json.loads(s)
                    except ValueError:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    if cats and str(rec.get("cat") or "").lower() not in cats:
                        continue
                    if start_dt is not None or end_dt is not None:
                        ts_s = str(rec.get("ts") or "")
                        try:
                            dt = datetime.datetime.fromisoformat(ts_s)
                            if dt.tzinfo is None and start_dt is not None and start_dt.tzinfo is not None:
                                dt = dt.replace(tzinfo=start_dt.tzinfo)
                        except ValueError:
                            continue
                        if start_dt is not None and dt < start_dt:
                            continue
                        if end_dt is not None and dt > end_dt:
                            continue
                    out.append(rec)
        except OSError:
            continue
    if limit is not None and limit > 0 and len(out) > limit:
        out = out[-int(limit):]
    return out


def format_event(rec):
    """Egy JSONL rekord emberi olvasásra szánt egyetlen sora."""
    ts = str(rec.get("ts") or "")
    if "T" in ts:
        time_part = ts.split("T", 1)[1].split("+", 1)[0].split("Z", 1)[0]
    else:
        time_part = ts
    cat = str(rec.get("cat") or "").upper()[:7]
    ev = str(rec.get("ev") or "")
    src = str(rec.get("src") or "")
    d = rec.get("d") if isinstance(rec.get("d"), dict) else {}
    kv = []
    if src:
        kv.append(f"src={src}")
    for k, v in d.items():
        if isinstance(v, (dict, list)):
            vs = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        else:
            vs = str(v)
        kv.append(f"{k}={vs}")
    tail = " ".join(kv)
    return f"{time_part:<12} [{cat:<7}] {ev:<16} {tail}".rstrip()


# ------------------------------------------------------------------ probléma-összegző (--problems)
_PROBLEM_EV_PARTS = (
    "err",
    "fail",
    "timeout",
    "crash",
    "stuck",
    "abort",
    "broken",
    "watchdog",
    "fallback",
    "recover",
    "denied",
    "overlap",
    "repair_limit",
)
_PROBLEM_RESULT_VALS = frozenset({"error", "netd_broken", "timeout", "failed", "broken", "denied"})
_JOURNAL_PROBLEM_RE = re.compile(
    r"(Traceback|ERROR|CRITICAL|Gtk-CRITICAL|GLib-CRITICAL|Gdk-CRITICAL|Failed|Assertion|Exception|segfault|killed)",
    re.IGNORECASE,
)
_LOGCAT_PROBLEM_RE = re.compile(
    r"(FATAL EXCEPTION|ANR in|Fatal signal|SIGABRT|SIGSEGV|Tombstone|Abort message)",
    re.IGNORECASE,
)
_ERR_TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})")


def parse_since_spec(spec, ref_now=None):
    """Értelmez egy --since értéket: relatív ('10m', '30s', '2h', '1d') vagy abszolút ('07:10', ISO)."""
    s = str(spec or "").strip()
    if not s:
        return None
    ref = ref_now or datetime.datetime.now().astimezone()
    if re.fullmatch(r"\d+\s*[smhdSMHD]", s):
        return ref - parse_last_duration(s)
    return _parse_time_bound(s, ref_now=ref, is_end=False)


def detect_event_problems(recs):
    """Kiszűri az eseménynapló problémás vagy gyanús bejegyzéseit."""
    problems = []
    start_ts = []
    for rec in recs or ():
        cat = str(rec.get("cat") or "").lower()
        ev = str(rec.get("ev") or "").lower()
        d = rec.get("d") if isinstance(rec.get("d"), dict) else {}
        reasons = []
        if cat in ("err", "error"):
            reasons.append("hiba kategória")
        if any(part in ev for part in _PROBLEM_EV_PARTS):
            reasons.append(f"esemény: {ev}")
        if d.get("ok") is False:
            reasons.append("ok=False")
        res = str(d.get("result") or "").strip().lower()
        if res in _PROBLEM_RESULT_VALS:
            reasons.append(f"result={res}")
        if cat in ("sys", "launcher") and ev in ("start", "launcher_start"):
            start_ts.append(rec)
        if reasons:
            problems.append({
                "ts": rec.get("ts") or "",
                "cat": cat,
                "ev": rec.get("ev") or "",
                "src": rec.get("src") or "",
                "reason": ", ".join(dict.fromkeys(reasons)),
                "line": format_event(rec),
            })
    if len(start_ts) > 1:
        problems.append({
            "ts": start_ts[-1].get("ts") or "",
            "cat": "sys",
            "ev": "multiple_starts",
            "src": "event_log",
            "reason": f"{len(start_ts)} launcher-indítás a megadott időablakban",
            "line": f"Többszöri indítás ({len(start_ts)}×) a vizsgált időablakban",
        })
    return problems


def scan_errors_log(path=None, since_dt=None, home_dir=None, max_lines=40):
    """Beolvassa az errors.log since_dt utáni sorait / blokkjait."""
    if path is None:
        home = home_dir or os.path.expanduser("~")
        path = os.path.join(home, ".cache", "pi5-touch-home", "errors.log")
    if not path or not os.path.isfile(path):
        return []
    try:
        st = os.stat(path)
        if st.st_size == 0:
            return []
        if since_dt is not None:
            mtime_dt = datetime.datetime.fromtimestamp(st.st_mtime, tz=since_dt.tzinfo)
            if mtime_dt < since_dt - datetime.timedelta(seconds=2):
                return []
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return []

    if since_dt is None:
        return [ln for ln in lines if ln.strip()][-max_lines:]

    out = []
    cur_keep = None
    tz = since_dt.tzinfo
    for ln in lines:
        m = _ERR_TS_RE.search(ln)
        if m:
            try:
                dt = datetime.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}")
                if tz is not None:
                    dt = dt.replace(tzinfo=tz)
                cur_keep = (dt >= since_dt)
            except ValueError:
                pass
        if cur_keep is True and ln.strip():
            out.append(ln)
    if cur_keep is None:
        # Nincs időbélyeg a fájlban, de mtime >= since_dt
        return [ln for ln in lines if ln.strip()][-max_lines:]
    return out[-max_lines:]


def scan_journal_problems(since_dt=None, max_lines=40):
    """A pi5-touch-home-launcher.service user journal hiba/figyelmeztető sorai."""
    cmd = ["journalctl", "--user", "-u", "pi5-touch-home-launcher.service", "--no-pager"]
    if since_dt is not None:
        cmd += ["--since", since_dt.strftime("%Y-%m-%d %H:%M:%S")]
    else:
        cmd += ["-b", "-n", "200"]
    rc, out, _ = _run_safe(cmd, timeout=6.0)
    if rc != 0 or not out:
        return []
    hits = [ln for ln in out.splitlines() if _JOURNAL_PROBLEM_RE.search(ln)]
    return hits[-max_lines:]


def scan_logcat_problems(max_lines=40):
    """Waydroid logcat FATAL / ANR / crash sorok (nem ébreszti a fagyasztott konténert)."""
    if not os.path.isfile(ROOT_HELPER):
        return []
    rc, out, _ = _run_safe(["sudo", "-n", ROOT_HELPER, "waydroid-logcat"], timeout=10.0)
    if rc != 0 or not out:
        return []
    hits = [ln for ln in out.splitlines() if _LOGCAT_PROBLEM_RE.search(ln)]
    return hits[-max_lines:]


def collect_problems(path=None, start_dt=None, end_dt=None, categories=None,
                     errors_log_path=None, home_dir=None, include_system=True):
    """Összegyűjti a vizsgált időablak összes problémáját a 4 forrásból."""
    recs = read_events(path=path, start_dt=start_dt, end_dt=end_dt, categories=categories)
    ev_probs = detect_event_problems(recs)
    err_lines = scan_errors_log(path=errors_log_path, since_dt=start_dt, home_dir=home_dir)
    if include_system and not os.environ.get("PTH_TEST"):
        j_lines = scan_journal_problems(since_dt=start_dt)
        lc_lines = scan_logcat_problems()
    else:
        j_lines = []
        lc_lines = []
    total = len(ev_probs) + len(err_lines) + len(j_lines) + len(lc_lines)
    return {
        "since": start_dt.isoformat(timespec="seconds") if start_dt is not None else None,
        "until": end_dt.isoformat(timespec="seconds") if end_dt is not None else None,
        "event_count": len(recs),
        "total_problems": total,
        "events": ev_probs,
        "errors_log": err_lines,
        "journal": j_lines,
        "logcat": lc_lines,
    }


def format_problems_report(report):
    """Emberi olvasásra szánt rövid magyar probléma-összefoglaló."""
    tot = int(report.get("total_problems") or 0)
    since = report.get("since") or "kezdettől"
    head = (
        f"Összegzés ({since}, {report.get('event_count', 0)} esemény vizsgálva): "
        + (f"{tot} probléma / figyelmeztetés észlelve." if tot else "Nincs észlelt probléma.")
    )
    lines = [head]
    if report.get("events"):
        lines.append("\n[Eseménynapló]")
        for p in report["events"]:
            lines.append(f"  - {p['line']} ({p['reason']})")
    if report.get("errors_log"):
        lines.append("\n[errors.log]")
        for ln in report["errors_log"]:
            lines.append(f"  - {ln}")
    if report.get("journal"):
        lines.append("\n[Launcher journal]")
        for ln in report["journal"]:
            lines.append(f"  - {ln}")
    if report.get("logcat"):
        lines.append("\n[Waydroid logcat FATAL/ANR]")
        for ln in report["logcat"]:
            lines.append(f"  - {ln}")
    return "\n".join(lines)


# ------------------------------------------------------------------ diagnosztikai csomag
def _sanitize_log_text(text):
    return sanitize_log_text(text)


def _prune_old_bundles(out_dir, keep=MAX_DIAG_BUNDLES, keep_name=None):
    """Megtartja legfeljebb az utolsó `keep` db hibanaplo-*.tar.gz fájlt."""
    try:
        names = [
            n for n in os.listdir(out_dir)
            if n.startswith("hibanaplo-") and n.endswith(".tar.gz")
            and os.path.isfile(os.path.join(out_dir, n))
        ]
    except OSError:
        return
    if len(names) <= keep:
        return
    names.sort(key=lambda n: (n, os.path.getmtime(os.path.join(out_dir, n))))
    to_remove = len(names) - keep
    removed = 0
    for old_n in names:
        if removed >= to_remove:
            break
        if keep_name and old_n == keep_name:
            continue
        try:
            os.unlink(os.path.join(out_dir, old_n))
            removed += 1
        except OSError:
            pass


def _run_safe(cmd, timeout=8.0):
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout or "", r.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def previous_boot_errors(login_user="", run_fn=None):
    """Az előző rendszerindítás hibái a megmaradó naplóból: a hibasorok és a greetd / Waydroid /
    launcher utolsó sorai, gépnév nélkül, a felhasználónév és minden érzékeny adat maszkolva."""
    run = run_fn or _run_safe
    base = ["journalctl", "-b", "-1", "--no-pager", "-o", "short-iso", "--no-hostname"]
    parts = []
    for title, extra in (
        ("hibák", ["-p", "err", "-n", "300"]),
        ("greetd + waydroid-container + launcher", [
            "-n", "200", "_SYSTEMD_UNIT=greetd.service", "+", "_SYSTEMD_UNIT=waydroid-container.service",
            "+", "_SYSTEMD_USER_UNIT=pi5-touch-home-launcher.service"]),
    ):
        rc, out, _err = run(base + extra, timeout=8.0)
        body = out.strip() if rc == 0 else ""
        parts.append(f"=== előző indítás: {title} ===\n" + (body or "(nincs mentett bejegyzés)"))
    txt = sanitize_log_text("\n".join(parts))
    if login_user and len(login_user) >= 3 and login_user != "root":
        txt = re.sub(rf"\b{re.escape(login_user)}\b", "<user>", txt)
    host = os.uname().nodename if hasattr(os, "uname") else ""
    if len(host) >= 3 and host != "localhost":
        txt = re.sub(rf"\b{re.escape(host)}\b", "<host>", txt)
    return txt


def _read_tail_bytes(path, max_bytes=LOG_EXCERPT_BYTES):
    try:
        sz = os.path.getsize(path)
        with open(path, "rb") as f:
            if sz > max_bytes:
                f.seek(sz - max_bytes)
                f.readline()  # ne vágjon ketté egy sort
            return f.read()
    except OSError:
        return None


def _add_tar_bytes(tf, arcname, data_bytes):
    info = tarfile.TarInfo(name=arcname)
    info.size = len(data_bytes)
    info.mtime = int(time.time())
    info.mode = 0o600
    tf.addfile(info, io.BytesIO(data_bytes))


def export_diagnostic_bundle(out_dir=None, home_dir=None, include_system=True):
    """Összecsomagolja a szűrt naplók kivonatát a Könyvtár/Hibanaplók mappába.

    Visszaadja: (siker_bool, mentett_utvonal_vagy_hibauzenet).
    """
    home = home_dir or os.path.expanduser("~")
    cache_dir = os.path.join(home, ".cache", "pi5-touch-home")
    if out_dir is None:
        out_dir = os.path.join(home, "Könyvtár", "Hibanaplók")
    try:
        os.makedirs(out_dir, mode=0o700, exist_ok=True)
    except OSError as e:
        return False, f"Nem hozható létre a célmappa: {e}"

    flush_events(timeout=1.5)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    fname = f"hibanaplo-{stamp}.tar.gz"
    dst = os.path.join(out_dir, fname)
    fd, tmp = tempfile.mkstemp(prefix=".hibanaplo.", suffix=".tmp", dir=out_dir)
    os.close(fd)

    try:
        with tarfile.open(tmp, "w:gz") as tf:
            # 1. events.log + tömörített archívumok (minden sor szűrve)
            ev_p = log_path(home_dir=home)
            for fp, is_gz in _iter_log_files(ev_p):
                if not os.path.isfile(fp):
                    continue
                try:
                    if is_gz:
                        with gzip.open(fp, "rt", encoding="utf-8", errors="replace") as gf:
                            raw_txt = gf.read()
                    else:
                        with open(fp, encoding="utf-8", errors="replace") as pf:
                            raw_txt = pf.read()
                except OSError:
                    continue
                clean_bytes = sanitize_log_text(raw_txt).encode("utf-8", errors="replace")
                if is_gz:
                    buf = io.BytesIO()
                    with gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=buf) as g_out:
                        g_out.write(clean_bytes)
                    _add_tar_bytes(tf, os.path.basename(fp), buf.getvalue())
                else:
                    _add_tar_bytes(tf, os.path.basename(fp), clean_bytes)

            # 2. errors.log + egyéb belső naplók (szűrve)
            for name in (
                "errors.log", "errors.log.1", "session.log", "display.log",
                "fullscreen.log", "android-net.log", "clipboard.log", "vnc.log",
                "android-window.json",
            ):
                fp = os.path.join(cache_dir, name)
                raw = _read_tail_bytes(fp)
                if raw is not None:
                    clean = sanitize_log_text(raw.decode("utf-8", errors="replace")).encode("utf-8", errors="replace")
                    _add_tar_bytes(tf, name, clean)

            # nav-controller.json ($XDG_RUNTIME_DIR)
            rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid() if hasattr(os, 'getuid') else 1000}"
            nav_p = os.path.join(rdir, "pi5-touch-home", "nav-controller.json")
            raw_nav = _read_tail_bytes(nav_p, 65536)
            if raw_nav is not None:
                clean_nav = sanitize_log_text(raw_nav.decode("utf-8", errors="replace")).encode("utf-8", errors="replace")
                _add_tar_bytes(tf, "nav-controller.json", clean_nav)

            # K-01: Android telepítő napló és állapot (ha olvasható, szűrve + felhasználónév maszkolva)
            state_dir = os.environ.get("PTH_STATE_DIR") or "/var/lib/pi5-touch-home"
            login_u = os.path.basename(os.path.normpath(home or ""))
            for name in ("android-init.log", "android-init.status"):
                fp = os.path.join(state_dir, name)
                raw = _read_tail_bytes(fp, 262144)
                if raw is not None:
                    txt = sanitize_log_text(raw.decode("utf-8", errors="replace"))
                    if login_u and len(login_u) >= 3 and login_u != "root":
                        txt = re.sub(rf"\b{re.escape(login_u)}\b", "<user>", txt)
                    _add_tar_bytes(tf, name, txt.encode("utf-8", errors="replace"))

            # 3. Összefoglaló (érzékeny adatok nélkül)
            summary_lines = [
                f"Időpont: {_iso_now()}",
                f"Host: {os.uname().nodename if hasattr(os, 'uname') else 'unknown'}",
            ]
            ver_p = "/opt/pi5-touch-home/VERSION"
            if os.path.isfile(ver_p):
                try:
                    with open(ver_p, encoding="utf-8", errors="replace") as f:
                        summary_lines.append("Verzió: " + f.read().strip())
                except OSError:
                    pass
            sp = os.environ.get("PTH_SETTINGS") or os.path.join(home, ".config", "pi5-touch-home", "settings.json")
            if os.path.isfile(sp):
                try:
                    with open(sp, encoding="utf-8") as f:
                        cfg = json.load(f)
                    safe_cfg = {
                        "display": sanitize_data(cfg.get("display") or {}),
                        "android": sanitize_data(cfg.get("android") or {}),
                        "power_supply": cfg.get("power_supply"),
                    }
                    summary_lines.append("Beállítások (kivonat): " + json.dumps(safe_cfg, ensure_ascii=False))
                except (OSError, ValueError):
                    pass

            if include_system and not os.environ.get("PTH_TEST"):
                for title, cmd in (
                    ("pi5-touch-home-check", ["pi5-touch-home-check", "--brief"]),
                    ("waydroid status", ["waydroid", "status"]),
                    ("uptime", ["uptime"]),
                    ("free -m", ["free", "-m"]),
                ):
                    rc, out, err = _run_safe(cmd, timeout=6.0)
                    body = (out or err).strip()
                    summary_lines.append(f"\n=== {title} (rc={rc}) ===\n{body}")

                # 4. journalctl kivonat
                j_parts = []
                rc1, out1, _ = _run_safe(["journalctl", "--user", "-b", "-n", "400", "--no-pager"], timeout=8.0)
                if rc1 == 0 and out1:
                    j_parts.append("=== journalctl --user -b -n 400 ===\n" + _sanitize_log_text(out1))
                rc2, out2, _ = _run_safe(
                    ["journalctl", "-u", "greetd", "-u", "waydroid-container", "-b", "-n", "200", "--no-pager"],
                    timeout=8.0,
                )
                if rc2 == 0 and out2:
                    j_parts.append("=== journalctl greetd + waydroid-container ===\n" + _sanitize_log_text(out2))
                j_parts.append(previous_boot_errors(login_u))
                if j_parts:
                    _add_tar_bytes(tf, "journal.txt", "\n".join(j_parts).encode("utf-8", errors="replace"))

                # 5. logcat kivonat (a root segéden át, csak ha RUNNING – nem ébreszt!)
                if os.path.isfile(ROOT_HELPER):
                    rc_lc, out_lc, err_lc = _run_safe(["sudo", "-n", ROOT_HELPER, "waydroid-logcat"], timeout=10.0)
                    lc_txt = _sanitize_log_text(out_lc or err_lc or f"rc={rc_lc}")
                    _add_tar_bytes(tf, "logcat.txt", lc_txt.encode("utf-8", errors="replace"))

            summary_txt = sanitize_log_text("\n".join(summary_lines) + "\n")
            _add_tar_bytes(tf, "summary.txt", summary_txt.encode("utf-8", errors="replace"))

        os.chmod(tmp, 0o600)
        os.replace(tmp, dst)
        _prune_old_bundles(out_dir, keep=MAX_DIAG_BUNDLES, keep_name=fname)
        log_event("sys", "diag_export", "event_log", file=fname, ok=True)
        return True, dst
    except Exception as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False, f"Hibanapló mentési hiba: {e}"


# ------------------------------------------------------------------ CLI belépés
def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    path = None
    start_dt = None
    end_dt = None
    cats = None
    as_json = False
    problems_mode = False
    include_system = True
    errors_log_path = None
    limit = None
    window_pos = None

    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            print(
                "Használat: pi5-touch-home-events [07:10-07:15] [--since IDŐ] [--from IDŐ] [--to IDŐ]\n"
                "                                 [--last 10m] [--cat nav,app,win] [--limit N] [--json] [--file ÚTVONAL]\n"
                "           pi5-touch-home-events --problems [--since IDŐ] [--last 10m] [--cat ...] [--json] [--no-system]\n"
                "           pi5-touch-home-events --emit CAT EV [SRC] [k=v ...]\n"
                "           pi5-touch-home-events --export [CÉLMAPPA]"
            )
            return 0
        if a == "--emit" and i + 2 < len(args):
            cat, ev = args[i + 1], args[i + 2]
            rest = args[i + 3:]
            src = ""
            kv = {}
            for tok in rest:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kv[k] = v
                elif not src:
                    src = tok
            log_event(cat, ev, src=src, immediate=True, **kv)
            return 0
        if a == "--export":
            out_dir = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("-") else None
            ok, msg = export_diagnostic_bundle(out_dir=out_dir)
            print(msg)
            return 0 if ok else 1
        if a == "--problems":
            problems_mode = True
            i += 1
            continue
        if a == "--no-system":
            include_system = False
            i += 1
            continue
        if a == "--errors-log" and i + 1 < len(args):
            errors_log_path = args[i + 1]
            i += 2
            continue
        if a == "--file" and i + 1 < len(args):
            path = args[i + 1]
            i += 2
            continue
        if a == "--since" and i + 1 < len(args):
            try:
                start_dt = parse_since_spec(args[i + 1])
            except ValueError as e:
                print(str(e), file=sys.stderr)
                return 64
            i += 2
            continue
        if a == "--from" and i + 1 < len(args):
            try:
                start_dt = _parse_time_bound(args[i + 1], is_end=False)
            except ValueError as e:
                print(str(e), file=sys.stderr)
                return 64
            i += 2
            continue
        if a == "--to" and i + 1 < len(args):
            try:
                end_dt = _parse_time_bound(args[i + 1], is_end=True)
            except ValueError as e:
                print(str(e), file=sys.stderr)
                return 64
            i += 2
            continue
        if a == "--last" and i + 1 < len(args):
            try:
                delta = parse_last_duration(args[i + 1])
            except ValueError as e:
                print(str(e), file=sys.stderr)
                return 64
            now_dt = datetime.datetime.now().astimezone()
            start_dt = now_dt - delta
            end_dt = now_dt
            i += 2
            continue
        if a == "--cat" and i + 1 < len(args):
            cats = [c.strip() for c in args[i + 1].split(",") if c.strip()]
            i += 2
            continue
        if a == "--limit" and i + 1 < len(args):
            try:
                limit = int(args[i + 1])
            except ValueError:
                print(f"Érvénytelen --limit: {args[i + 1]}", file=sys.stderr)
                return 64
            i += 2
            continue
        if a == "--json":
            as_json = True
            i += 1
            continue
        if not a.startswith("-") and window_pos is None:
            window_pos = a
            i += 1
            continue
        print(f"Ismeretlen argumentum: {a}", file=sys.stderr)
        return 64

    if window_pos is not None:
        try:
            start_dt, end_dt = parse_time_window(window_pos)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 64

    if problems_mode:
        report = collect_problems(
            path=path,
            start_dt=start_dt,
            end_dt=end_dt,
            categories=cats,
            errors_log_path=errors_log_path,
            include_system=include_system,
        )
        if as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_problems_report(report))
        return 0

    recs = read_events(path=path, start_dt=start_dt, end_dt=end_dt, categories=cats, limit=limit)
    for rec in recs:
        if as_json:
            print(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
        else:
            print(format_event(rec))
    return 0


if __name__ == "__main__":
    sys.exit(main())
