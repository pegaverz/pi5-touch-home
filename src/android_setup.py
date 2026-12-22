#!/usr/bin/env python3
"""Pi5 Touch Home – Android (Waydroid) letöltés, haladás, újrapróbálás és biztonságos törlés.

GTK nélkül importálható és tesztelhető (homokozóban helyi HTTP-szerverrel és valódi
csatolással). A root segéd csak rögzített alparancsokon keresztül hívja.
"""
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile

try:
    import fcntl
except ImportError:
    fcntl = None

STATE_DIR = os.environ.get("PTH_STATE_DIR", "/var/lib/pi5-touch-home")
STATUS_FILE = os.environ.get("PTH_ANDROID_INIT_STATUS", os.path.join(STATE_DIR, "android-init.status"))
PENDING_FILE = os.environ.get("PTH_ANDROID_INIT_PENDING", os.path.join(STATE_DIR, "android-init-pending"))
CANCEL_FILE = os.environ.get("PTH_ANDROID_INIT_CANCEL", os.path.join(STATE_DIR, "android-init-cancel"))
DISABLED_FILE = os.environ.get("PTH_ANDROID_DISABLED", os.path.join(STATE_DIR, "android-disabled"))
DELETING_FILE = os.environ.get("PTH_ANDROID_DELETING", os.path.join(STATE_DIR, "android-deleting"))
MARKER_FILE = os.environ.get("PTH_ANDROID_MARKER", os.path.join(STATE_DIR, "android"))
TUNED_FILE = os.environ.get("PTH_WAYDROID_TUNED", os.path.join(STATE_DIR, "waydroid-tuned"))
LOG_FILE = os.environ.get("PTH_ANDROID_INIT_LOG", os.path.join(STATE_DIR, "android-init.log"))
WAYDROID_DIR = os.environ.get("PTH_WAYDROID_DIR", "/var/lib/waydroid")
EXTRA_IMAGES_DIR = os.environ.get("PTH_WAYDROID_EXTRA_IMAGES", "/etc/waydroid-extra/images")
MOUNTINFO_PATH = os.environ.get("PTH_MOUNTINFO", "/proc/self/mountinfo")

SYSTEM_OTA_URL = os.environ.get(
    "PTH_WAYDROID_SYSTEM_OTA",
    "https://ota.waydro.id/system/lineage/waydroid_arm64/GAPPS.json",
)
VENDOR_OTA_URL = os.environ.get(
    "PTH_WAYDROID_VENDOR_OTA",
    "https://ota.waydro.id/vendor/waydroid_arm64/MAINLINE.json",
)

STEP_LABELS = {
    "waiting_net": "Várakozás a hálózatra",
    "system": "Rendszer letöltése",
    "vendor": "Kiegészítő (vendor) letöltése",
    "verify_extract": "Ellenőrzés és kicsomagolás",
    "configure": "Beállítás",
    "deleting": "Android törlése",
    "done": "Az Android készen áll",
}

ERROR_MESSAGES = {
    "no_net": "Nincs internetkapcsolat",
    "no_space": "Kevés a szabad tárhely az Android letöltéséhez",
    "io_error": "Írási hiba történt a letöltés közben",
    "process_died": "A letöltő folyamat váratlanul leállt",
    "delete_interrupted": "A törlés félbeszakadt",
    "server_error": "A letöltési szerver nem elérhető",
    "bad_checksum": "Hibás letöltés (az ellenőrzőösszeg nem egyezik)",
    "bad_archive": "Hibás letöltés (a csomag nem csomagolható ki)",
    "configure_failed": "Az Android beállítása nem sikerült",
    "stalled": "A kapcsolat elakadt vagy megszakadt",
    "cancelled": "A letöltés megszakítva",
    "wrong_pagesize": "Nem 4K-s kernel fut (kernel=kernel8.img szükséges)",
    "missing_waydroid": "A waydroid csomag hiányzik",
    "mount_busy": "A Könyvtár még csatolva van – indítsd újra a Pi-t, és próbáld újra",
    "mount_check_failed": "A csatolási tábla nem ellenőrizhető – indítsd újra a Pi-t, és próbáld újra",
    "invalid_user": "Érvénytelen felhasználónév",
}

DEFAULT_MAX_TRIES = 3
DEFAULT_RETRY_SLEEP = 10
DEFAULT_NET_WAIT_S = 90
STALL_WARN_S = 60.0
STALL_ABORT_S = 180.0
SOCKET_TIMEOUT_S = 15.0
RECONNECT_INITIAL_S = 2.0
RECONNECT_MAX_S = 15.0
MIN_PROGRESS_RESET_BYTES = 1024
STATUS_INTERVAL_S = 2.0
CHUNK_SIZE = 128 * 1024
EXTRACTED_MIN_BYTES = int(3.2 * 1024 * 1024 * 1024)  # ~3,2 GiB (system.img + vendor.img)
SPACE_MARGIN_BYTES = 1024 * 1024 * 1024  # 1 GiB biztonsági ráhagyás
MIN_FREE_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB minimum szabad hely
USER_AGENT = "pi5-touch-home"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX_RE = re.compile(r"^[0-9a-f]+$", re.I)

_STOP_REQUESTED = False
_ACTIVE_STATES = ("waiting_net", "running", "stalled", "deleting")


def _handle_stop(_sig, _frame):
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def is_stop_requested(cancel_file=None):
    if _STOP_REQUESTED:
        return True
    cf = cancel_file if cancel_file is not None else CANCEL_FILE
    return bool(cf and os.path.exists(cf))


def log_line(msg, log_path=None):
    lp = log_path if log_path is not None else LOG_FILE
    try:
        os.makedirs(os.path.dirname(lp) or ".", exist_ok=True)
        with open(lp, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%F %T')}] {msg}\n")
    except OSError:
        pass


def atomic_write_json(path, data, mode=0o644):
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.write("\n")
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def is_pid_alive(pid, expected_tokens=None):
    """Ellenőrzi, hogy a megadott PID valóban fut-e (nem zombi és nem újrahasznált PID).

    Nem-root felhasználóból root folyamat ellenőrzésekor a /proc/<pid> létezéséből
    és a cmdline tartalmából dolgozik; EPERM esetén élőnek tekinti."""
    try:
        p = int(pid)
    except (TypeError, ValueError):
        return False
    if p <= 0:
        return False
    proc_dir = f"/proc/{p}"
    if os.path.isdir("/proc"):
        if not os.path.exists(proc_dir):
            return False
        try:
            with open(os.path.join(proc_dir, "stat"), encoding="utf-8", errors="replace") as f:
                stat_txt = f.read()
            rparen = stat_txt.rfind(")")
            if rparen != -1:
                fields = stat_txt[rparen + 2:].split()
                if fields and fields[0] == "Z":
                    return False
        except FileNotFoundError:
            return False
        except OSError:
            pass
        if expected_tokens:
            try:
                with open(os.path.join(proc_dir, "cmdline"), "rb") as f:
                    cmd = f.read().decode("utf-8", errors="replace").lower()
                if cmd and not any(tok.lower() in cmd for tok in expected_tokens):
                    return False
            except FileNotFoundError:
                return False
            except OSError:
                pass
        return True
    try:
        os.kill(p, 0)
        return True
    except PermissionError:
        return True
    except (ProcessLookupError, OSError):
        return False


def effective_status(info, expected_tokens=("android_setup", "android-init-once")):
    """Ha az állapotfájl futást jelez, de a benne lévő PID már nem él, végleges hibát ad."""
    if not isinstance(info, dict):
        return info
    st = info.get("state") or ""
    if st in ("waiting_net", "running", "stalled"):
        pid = info.get("pid")
        if pid is not None and not is_pid_alive(pid, expected_tokens=expected_tokens):
            out = dict(info)
            out["state"] = "failed"
            out["stalled"] = False
            out["speed_bps"] = 0
            out["eta_sec"] = None
            out["error_code"] = "process_died"
            out["message"] = ERROR_MESSAGES["process_died"]
            return out
    return info


def write_status(
    state,
    step="",
    attempt=1,
    max_attempts=DEFAULT_MAX_TRIES,
    downloaded=0,
    total=0,
    speed_bps=0.0,
    eta_sec=None,
    stalled=False,
    error_code="",
    message="",
    status_path=None,
    pid=None,
):
    sp = status_path if status_path is not None else STATUS_FILE
    dl = max(0, int(downloaded or 0))
    tot = max(0, int(total or 0))
    pct = round(min(100.0, (dl / tot) * 100.0), 1) if tot > 0 else None
    step_lbl = STEP_LABELS.get(step, step)
    if not message:
        if error_code and error_code in ERROR_MESSAGES:
            message = ERROR_MESSAGES[error_code]
        elif stalled:
            message = "Akadozik a kapcsolat, várakozás…"
        elif step_lbl:
            message = f"{step_lbl}…"
        else:
            message = "Android előkészítése…"
    eff_pid = None
    if pid is not None:
        try:
            eff_pid = int(pid)
        except (TypeError, ValueError):
            eff_pid = None
    elif str(state) in _ACTIVE_STATES:
        eff_pid = os.getpid()
    data = {
        "state": str(state),
        "step": str(step),
        "step_label": step_lbl,
        "attempt": max(1, int(attempt or 1)),
        "max_attempts": max(1, int(max_attempts or DEFAULT_MAX_TRIES)),
        "downloaded": dl,
        "total": tot,
        "percent": pct,
        "speed_bps": max(0, int(speed_bps or 0)),
        "eta_sec": int(eta_sec) if eta_sec is not None and eta_sec >= 0 else None,
        "stalled": bool(stalled),
        "error_code": str(error_code or ""),
        "message": str(message),
        "ts": int(time.time()),
    }
    if eff_pid is not None and eff_pid > 0:
        data["pid"] = eff_pid
    try:
        atomic_write_json(sp, data, mode=0o644)
    except OSError:
        pass
    return data


def read_status(status_path=None):
    sp = status_path if status_path is not None else STATUS_FILE
    try:
        with open(sp, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def is_active(status_path=None):
    """Fut-e most az Android letöltése vagy törlése."""
    info = effective_status(read_status(status_path))
    return isinstance(info, dict) and info.get("state") in _ACTIVE_STATES


def format_bytes(num_bytes):
    """Emberbarát méret magyar tizedesvesszővel (pl. '1,3 GB', '420 MB')."""
    b = max(0, float(num_bytes or 0))
    if b >= 1024 ** 3:
        return f"{b / (1024 ** 3):.1f} GB".replace(".", ",")
    if b >= 1024 ** 2:
        return f"{b / (1024 ** 2):.0f} MB"
    if b >= 1024:
        return f"{b / 1024:.0f} KB"
    return f"{int(b)} B"


def format_speed(bps):
    b = max(0, float(bps or 0))
    if b <= 0:
        return ""
    if b >= 1024 ** 2:
        return f"{b / (1024 ** 2):.1f} MB/mp".replace(".", ",")
    return f"{b / 1024:.0f} KB/mp"


def format_eta(eta_sec):
    if eta_sec is None:
        return ""
    s = max(0, int(eta_sec))
    if s >= 3600:
        h = s // 3600
        m = (s % 3600) // 60
        return f"~{h} ó {m} p"
    if s >= 60:
        m = s // 60
        sec = s % 60
        return f"~{m} p {sec} mp" if sec and m < 10 else f"~{m} p"
    return f"~{s} mp"


def format_progress_lines(info):
    """(rövid állapot, részletes sor) a Beállítások › Android és az Összes app szűrőhöz."""
    if not isinstance(info, dict):
        return "Android készül…", ""
    st = info.get("state") or ""
    step_lbl = info.get("step_label") or STEP_LABELS.get(info.get("step") or "", "")
    attempt = int(info.get("attempt") or 1)
    max_att = int(info.get("max_attempts") or DEFAULT_MAX_TRIES)
    dl = int(info.get("downloaded") or 0)
    tot = int(info.get("total") or 0)
    pct = info.get("percent")
    spd = int(info.get("speed_bps") or 0)
    eta = info.get("eta_sec")
    stalled = bool(info.get("stalled"))
    err = info.get("error_code") or ""
    msg = info.get("message") or ""

    if st == "deleting":
        return "Android törlése…", msg or "Az Android és adatai eltávolítása folyamatban…"
    if st == "failed":
        return ERROR_MESSAGES.get(err, msg or "A letöltés sikertelen"), msg
    if st == "cancelled":
        return "Letöltés megszakítva", "A letöltés bármikor újraindítható."
    if st == "waiting_net":
        return "Várakozás a hálózatra…", msg or "Internetes kapcsolat ellenőrzése…"
    if st == "done":
        return "Az Android készen áll", ""

    head = step_lbl or "Android letöltése"
    if stalled:
        head = "Akadozik a kapcsolat"
    elif pct is not None and (tot > 0):
        head = f"{head} ({int(round(pct))}%)"
    elif step_lbl:
        head = f"{step_lbl}…"

    parts = []
    if tot > 0:
        parts.append(f"{format_bytes(dl)} / {format_bytes(tot)}")
    elif dl > 0:
        parts.append(format_bytes(dl))
    if not stalled and spd > 0:
        parts.append(format_speed(spd))
    if not stalled and eta is not None and tot > dl:
        parts.append(f"hátra: {format_eta(eta)}")
    if attempt > 1:
        parts.append(f"{attempt}. próbálkozás a {max_att}-ból")
    return head, " – ".join(parts)


def format_short_pill(info):
    """Rövid felirat a Kezdőlap 'Android készül…' jelzésére."""
    if not isinstance(info, dict):
        return "Android készül…"
    if info.get("state") == "deleting":
        return "Android törlése…"
    if info.get("stalled"):
        return "Android: akadozik…"
    pct = info.get("percent")
    if pct is not None and int(info.get("total") or 0) > 0:
        return f"Android készül… {int(round(pct))}%"
    return "Android készül…"


class DownloadError(Exception):
    def __init__(self, code, detail="", retryable=True):
        super().__init__(detail or ERROR_MESSAGES.get(code, code))
        self.code = code
        self.detail = detail or ERROR_MESSAGES.get(code, code)
        self.retryable = bool(retryable)


MAX_REDIRECTS = 5


def _check_url_scheme(url, allow_http=False, context="letöltési"):
    parsed = urllib.parse.urlparse(str(url or ""))
    allowed = ("http", "https") if allow_http else ("https",)
    if parsed.scheme.lower() not in allowed:
        if parsed.scheme.lower() == "http" and not allow_http:
            raise DownloadError("server_error", f"Nem biztonságos {context} cím (csak HTTPS engedélyezett)", retryable=False)
        raise DownloadError("server_error", f"Érvénytelen {context} cím", retryable=False)
    return parsed


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_http=False, max_redirects=MAX_REDIRECTS):
        self.allow_http = bool(allow_http)
        self.max_redirects = max(0, int(max_redirects))
        self._count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._count += 1
        if self._count > self.max_redirects:
            raise DownloadError("server_error", "Túl sok átirányítás a letöltési szerveren")
        scheme = urllib.parse.urlparse(str(newurl or "")).scheme.lower()
        allowed = ("http", "https") if self.allow_http else ("https",)
        if scheme not in allowed:
            raise DownloadError("server_error", "Nem biztonságos átirányítás (HTTP tiltva)", retryable=False)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener(allow_http=False, max_redirects=MAX_REDIRECTS):
    return urllib.request.build_opener(_HttpsOnlyRedirect(allow_http=allow_http, max_redirects=max_redirects))


def _fetch_json(url, timeout=15.0, allow_http=False):
    _check_url_scheme(url, allow_http=allow_http, context="OTA")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    opener = _build_opener(allow_http=allow_http)
    try:
        with opener.open(req, timeout=timeout) as resp:  # noqa: S310  # nosec B310
            raw = resp.read(2 * 1024 * 1024)
            return json.loads(raw.decode("utf-8", errors="replace"))
    except DownloadError:
        raise
    except urllib.error.HTTPError as e:
        raise DownloadError("server_error", f"HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise DownloadError("no_net", str(e)) from e
    except ValueError as e:
        raise DownloadError("server_error", f"Érvénytelen OTA válasz: {e}") from e


def parse_ota_entry(data, allow_http=False):
    """Visszaad: (url, sha256_hex, size_int, datetime_int, filename)."""
    if not isinstance(data, dict):
        raise DownloadError("server_error", "Érvénytelen OTA formátum")
    entries = data.get("response")
    if not isinstance(entries, list) or not entries:
        raise DownloadError("server_error", "Üres OTA lista")
    item = entries[0]
    if not isinstance(item, dict):
        raise DownloadError("server_error", "Érvénytelen OTA bejegyzés")
    url = str(item.get("url") or "").strip()
    parsed = _check_url_scheme(url, allow_http=allow_http, context="letöltési")
    digest = str(item.get("id") or item.get("sha256") or "").strip().lower()
    if not digest or not _SHA256_RE.fullmatch(digest):
        raise DownloadError(
            "bad_checksum",
            "Hiányzó vagy érvénytelen SHA-256 ellenőrzőösszeg az OTA válaszban",
            retryable=False,
        )
    try:
        size = max(0, int(item.get("size") or 0))
    except (TypeError, ValueError):
        size = 0
    try:
        dt = max(0, int(item.get("datetime") or 0))
    except (TypeError, ValueError):
        dt = 0
    fname = os.path.basename(str(item.get("filename") or parsed.path or "image.zip"))
    if not fname or fname in (".", ".."):
        fname = "image.zip"
    return url, digest, size, dt, fname


def check_free_space(target_dir, required_bytes=0, min_free=MIN_FREE_BYTES,
                     extracted_bytes=None, already_downloaded=0):
    """Ellenőrzi a szabad tárhelyet (zip-ek + kicsomagolt képek + ráhagyás).
    Ha kevés, DownloadError('no_space')."""
    check_path = target_dir
    while check_path and not os.path.exists(check_path):
        parent = os.path.dirname(check_path)
        if parent == check_path:
            break
        check_path = parent
    if not check_path:
        check_path = "/"
    usage = shutil.disk_usage(check_path)
    req = max(0, int(required_bytes or 0))
    already = max(0, int(already_downloaded or 0))
    remaining_zip = max(0, req - already)
    mf = max(0, int(min_free or 0))
    if mf >= MIN_FREE_BYTES:
        if req > 0:
            est_ext = int(extracted_bytes) if extracted_bytes is not None else max(
                EXTRACTED_MIN_BYTES, int(req * 2.4)
            )
            need = max(mf, remaining_zip + est_ext + SPACE_MARGIN_BYTES)
        else:
            need = mf
    else:
        est_ext = int(extracted_bytes) if extracted_bytes is not None else int(req * 2.4)
        need = max(mf, remaining_zip + est_ext)
    if usage.free < need:
        raise DownloadError(
            "no_space",
            f"Kevés a szabad hely ({format_bytes(usage.free)} szabad, legalább {format_bytes(need)} kell)",
        )
    return usage.free


def verify_sha256(path, expected_hex, cancel_file=None):
    """Ellenőrzi a fájl SHA-256 összegét. Üres expected_hex esetén nem hagyja jóvá vakon."""
    exp = str(expected_hex or "").strip().lower()
    if not _SHA256_RE.fullmatch(exp):
        raise DownloadError("bad_checksum", "Hiányzó ellenőrzőösszeg az OTA válaszból")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if is_stop_requested(cancel_file):
                raise DownloadError("cancelled")
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    got = h.hexdigest().lower()
    if got != exp:
        raise DownloadError("bad_checksum", "Az ellenőrzőösszeg nem egyezik")
    return True


def _parse_content_range(header_val):
    """Visszaad: (start, end, total) vagy (None, None, 0)."""
    if not header_val:
        return None, None, 0
    m = re.match(r"^\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", str(header_val), re.I)
    if not m:
        return None, None, 0
    start = int(m.group(1))
    end = int(m.group(2))
    total = int(m.group(3)) if m.group(3).isdigit() else 0
    return start, end, total


def _parse_content_range_total(header_val):
    _s, _e, tot = _parse_content_range(header_val)
    if tot:
        return tot
    if not header_val:
        return 0
    m = re.search(r"/(\d+)\s*$", str(header_val).strip())
    return int(m.group(1)) if m else 0


def _interruptible_sleep(seconds, cancel_file=None, sleep_fn=time.sleep, step=0.2):
    """Megszakítható alvás közel nulla processzorterheléssel."""
    rem = max(0.0, float(seconds))
    while rem > 0:
        if is_stop_requested(cancel_file):
            raise DownloadError("cancelled")
        dt = min(rem, step)
        sleep_fn(dt)
        rem -= dt


def _io_error_from_os(exc, ctx="Fájlírás"):
    if getattr(exc, "errno", None) == errno.ENOSPC:
        return DownloadError("no_space", "Betelt a tárhely a letöltés vagy kicsomagolás közben")
    return DownloadError("io_error", f"{ctx} hiba: {exc}")


def download_file(
    url,
    dest_path,
    expected_sha256="",
    known_total=0,
    step="system",
    attempt=1,
    max_attempts=DEFAULT_MAX_TRIES,
    status_path=None,
    cancel_file=None,
    stall_warn_s=STALL_WARN_S,
    stall_abort_s=STALL_ABORT_S,
    socket_timeout_s=SOCKET_TIMEOUT_S,
    status_interval_s=STATUS_INTERVAL_S,
    chunk_size=CHUNK_SIZE,
    reconnect_initial_s=RECONNECT_INITIAL_S,
    reconnect_max_s=RECONNECT_MAX_S,
    min_progress_bytes=None,
    allow_http=False,
    now_fn=time.monotonic,
    sleep_fn=time.sleep,
):
    """Letölt egy fájlt Range-folytatással, valódi újracsatlakozással időtúllépéskor,
    elakadás-figyeléssel és ~2 mp-es állapotfrissítéssel.

    Időtúllépés vagy hálózati szakadás után a kapcsolatot azonnal lezárja, rövid,
    növekvő várakozás után (közel 0% CPU) új kapcsolattal folytatja Range-kéréssel.
    Új próbálkozásra (DownloadError('stalled')) csak akkor dob hibát, ha stall_abort_s
    ideig érdemben nem érkezett adat."""
    _check_url_scheme(url, allow_http=allow_http, context="letöltési")
    os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
    part_path = dest_path + ".part"
    if os.path.isfile(dest_path) and expected_sha256:
        try:
            verify_sha256(dest_path, expected_sha256, cancel_file=cancel_file)
            sz = os.path.getsize(dest_path)
            write_status(
                "running", step=step, attempt=attempt, max_attempts=max_attempts,
                downloaded=sz, total=max(sz, known_total), status_path=status_path,
            )
            return dest_path
        except DownloadError as e:
            if e.code == "cancelled":
                raise
            _safe_unlink(dest_path)

    downloaded = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
    expected_total = max(0, int(known_total or 0))
    total = expected_total
    start_ts = now_fn()
    start_bytes = downloaded
    last_data_ts = start_ts
    last_status_ts = 0.0
    stalled = False
    backoff = max(0.05, float(reconnect_initial_s))
    max_backoff = max(backoff, float(reconnect_max_s))
    high_water_bytes = downloaded
    bytes_since_progress = 0
    progress_thresh = (
        int(min_progress_bytes)
        if min_progress_bytes is not None
        else min(MIN_PROGRESS_RESET_BYTES, max(1, int(chunk_size)))
    )

    def _wait_and_reconnect(reason_exc=None, err_code="stalled"):
        nonlocal stalled, last_status_ts, backoff
        if is_stop_requested(cancel_file):
            raise DownloadError("cancelled")
        now = now_fn()
        silent = now - last_data_ts
        if silent >= stall_abort_s:
            if err_code == "no_net" and reason_exc is not None:
                raise DownloadError("no_net", str(reason_exc)) from reason_exc
            raise DownloadError("stalled") from reason_exc
        if silent >= stall_warn_s and not stalled:
            stalled = True
            write_status(
                "stalled", step=step, attempt=attempt, max_attempts=max_attempts,
                downloaded=downloaded, total=total, speed_bps=0, eta_sec=None,
                stalled=True, status_path=status_path,
            )
            last_status_ts = now
        wait_s = min(backoff, max(0.05, stall_abort_s - silent))
        _interruptible_sleep(wait_s, cancel_file=cancel_file, sleep_fn=sleep_fn)
        backoff = min(max_backoff, backoff * 1.8)

    while True:
        if is_stop_requested(cancel_file):
            raise DownloadError("cancelled")
        resume_from = downloaded
        headers = {"User-Agent": USER_AGENT}
        if resume_from > 0:
            headers["Range"] = f"bytes={resume_from}-"

        req = urllib.request.Request(url, headers=headers)  # noqa: S310
        resp = None
        retry_needed = False
        retry_exc = None
        retry_code = "stalled"
        try:
            try:
                opener = _build_opener(allow_http=allow_http)
                resp = opener.open(req, timeout=socket_timeout_s)  # noqa: S310  # nosec B310
            except DownloadError:
                raise
            except urllib.error.HTTPError as e:
                if e.code == 416 and resume_from > 0:
                    if expected_total and resume_from == expected_total:
                        try:
                            os.replace(part_path, dest_path)
                        except OSError as oe:
                            raise _io_error_from_os(oe, "Átnevezés") from oe
                        if expected_sha256:
                            verify_sha256(dest_path, expected_sha256, cancel_file=cancel_file)
                        return dest_path
                    _safe_unlink(part_path)
                    downloaded = 0
                    start_bytes = 0
                    start_ts = now_fn()
                    bytes_since_progress = 0
                    continue
                raise DownloadError("server_error", f"HTTP {e.code}") from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                retry_needed = True
                retry_exc = e
                retry_code = "no_net"
            else:
                code = getattr(resp, "status", 200)
                ctype = str(resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype or "application/xhtml" in ctype:
                    # A tükörszerver HTML hibaoldalt adott a fájl helyett: a .part MEGMARAD, újrapróbáljuk!
                    retry_needed = True
                    retry_exc = DownloadError("server_error", f"HTML választ adott a szerver ({ctype.split(';')[0]})")
                    retry_code = "stalled"
                elif code == 206 and resume_from > 0:
                    cr_start, _cr_end, cr_total = _parse_content_range(resp.headers.get("Content-Range"))
                    if cr_start is None or cr_start != resume_from:
                        # A tartomány nem egyezik: elölről kezdjük, ne korrumpáljuk a fájlt
                        _safe_unlink(part_path)
                        downloaded = 0
                        start_bytes = 0
                        start_ts = now_fn()
                        bytes_since_progress = 0
                        continue
                    if expected_total > 0 and cr_total > 0 and cr_total != expected_total:
                        # Folytatáskor más méretet adott a szerver: a félkész letöltés MEGMARAD, újrapróbáljuk!
                        retry_needed = True
                        retry_exc = DownloadError(
                            "server_error",
                            f"Eltérő fájlméret folytatáskor ({cr_total} ≠ {expected_total})",
                        )
                        retry_code = "stalled"
                    else:
                        mode = "ab"
                        downloaded = resume_from
                        if cr_total > 0:
                            total = cr_total
                            expected_total = cr_total
                else:
                    try:
                        cl = int(resp.headers.get("Content-Length") or 0)
                    except (TypeError, ValueError):
                        cl = 0
                    if resume_from > 0 and expected_total > 0 and cl > 0 and cl != expected_total:
                        # Folytatáskor más méretű teljes választ adott a szerver: a .part MEGMARAD, újrapróbáljuk!
                        retry_needed = True
                        retry_exc = DownloadError(
                            "server_error",
                            f"Eltérő fájlméret folytatáskor ({cl} ≠ {expected_total})",
                        )
                        retry_code = "stalled"
                    else:
                        mode = "wb"
                        if resume_from > 0:
                            # A szerver nem támogatja a Range-t: elölről írjuk a .part fájlt
                            downloaded = 0
                            start_bytes = 0
                            start_ts = now_fn()
                            bytes_since_progress = 0
                        if cl > 0:
                            total = cl
                            if expected_total == 0:
                                expected_total = cl
                        else:
                            total = expected_total

                if retry_needed:
                    pass
                else:
                    now0 = now_fn()
                    if last_status_ts == 0.0:
                        write_status(
                            "running", step=step, attempt=attempt, max_attempts=max_attempts,
                            downloaded=downloaded, total=total, speed_bps=0, eta_sec=None,
                            stalled=False, status_path=status_path,
                        )
                        last_status_ts = now0

                    try:
                        out_f = open(part_path, mode)  # noqa: SIM115
                    except OSError as oe:
                        raise _io_error_from_os(oe, "Fájlmegnyitás") from oe
                    try:
                        while True:
                            if is_stop_requested(cancel_file):
                                raise DownloadError("cancelled")
                            try:
                                # read1(): azonnal visszaadja a már megérkezett bájtokat, így
                                # egy későbbi socket-időtúllépés nem veszíti el a pufferelt részt.
                                read_fn = getattr(resp, "read1", resp.read)
                                chunk = read_fn(chunk_size)
                            except (TimeoutError, OSError) as e:
                                retry_needed = True
                                retry_exc = e
                                retry_code = "stalled"
                                break

                            now = now_fn()
                            if not chunk:
                                break
                            try:
                                out_f.write(chunk)
                            except OSError as oe:
                                raise _io_error_from_os(oe, "Fájlírás") from oe
                            downloaded += len(chunk)
                            if downloaded > high_water_bytes:
                                bytes_since_progress += downloaded - high_water_bytes
                                high_water_bytes = downloaded
                                if bytes_since_progress >= progress_thresh:
                                    last_data_ts = now
                                    bytes_since_progress = 0
                                    backoff = max(0.05, float(reconnect_initial_s))
                                    if stalled:
                                        stalled = False

                            if (now - last_status_ts) >= status_interval_s:
                                elapsed = max(0.001, now - start_ts)
                                spd = (downloaded - start_bytes) / elapsed
                                eta = ((total - downloaded) / spd) if (total > downloaded and spd > 100) else None
                                write_status(
                                    "running", step=step, attempt=attempt, max_attempts=max_attempts,
                                    downloaded=downloaded, total=total, speed_bps=spd, eta_sec=eta,
                                    stalled=False, status_path=status_path,
                                )
                                last_status_ts = now
                        try:
                            out_f.flush()
                        except OSError as oe:
                            raise _io_error_from_os(oe, "Fájlírás") from oe
                    finally:
                        try:
                            out_f.close()
                        except OSError as oe:
                            raise _io_error_from_os(oe, "Fájllezárás") from oe
        finally:
            if resp is not None:
                try:
                    resp.close()
                except OSError:
                    pass

        if retry_needed:
            _wait_and_reconnect(retry_exc, err_code=retry_code)
            continue

        if total > 0 and downloaded < total:
            # Korai EOF (szakadt kapcsolat): várunk és új kapcsolattal folytatjuk Range-kéréssel
            _wait_and_reconnect(
                DownloadError("stalled", f"A letöltés félbeszakadt ({format_bytes(downloaded)} / {format_bytes(total)})"),
                err_code="stalled",
            )
            continue
        break

    try:
        os.replace(part_path, dest_path)
    except OSError as oe:
        raise _io_error_from_os(oe, "Átnevezés") from oe
    write_status(
        "running", step=step, attempt=attempt, max_attempts=max_attempts,
        downloaded=downloaded, total=max(total, downloaded), speed_bps=0, eta_sec=0,
        stalled=False, status_path=status_path,
    )
    return dest_path


def extract_image_from_zip(zip_path, expected_member, out_dir, cancel_file=None):
    """Kicsomagolja a system.img / vendor.img fájlt path-traversal védelemmel."""
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, expected_member)
    tmp_target = target + ".tmp"
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            found = None
            for info in zf.infolist():
                bn = os.path.basename(info.filename)
                if bn == expected_member and ".." not in info.filename.split("/"):
                    found = info
                    break
            if found is None:
                raise DownloadError("bad_archive", f"Hiányzik a csomagból: {expected_member}")
            with zf.open(found, "r") as src, open(tmp_target, "wb") as dst:
                while True:
                    if is_stop_requested(cancel_file):
                        raise DownloadError("cancelled")
                    buf = src.read(1024 * 1024)
                    if not buf:
                        break
                    dst.write(buf)
                dst.flush()
        os.chmod(tmp_target, 0o644)
        os.replace(tmp_target, target)
    except zipfile.BadZipFile as e:
        _safe_unlink(tmp_target)
        raise DownloadError("bad_archive", "Sérült zip csomag") from e
    except OSError as e:
        _safe_unlink(tmp_target)
        raise _io_error_from_os(e, "Kicsomagolás") from e
    except BaseException:
        _safe_unlink(tmp_target)
        raise
    return target


def write_waydroid_cfg(waydroid_dir, system_ota, vendor_ota, system_dt, vendor_dt):
    """Biztonságosan létrehozza / frissíti a waydroid.cfg fájlt a letöltött képekhez."""
    os.makedirs(waydroid_dir, exist_ok=True)
    images_dir = os.path.join(waydroid_dir, "images")
    cfg_path = os.path.join(waydroid_dir, "waydroid.cfg")
    body = (
        "[waydroid]\n"
        "arch = arm64\n"
        "vendor_type = MAINLINE\n"
        f"system_datetime = {int(system_dt or 0)}\n"
        f"vendor_datetime = {int(vendor_dt or 0)}\n"
        "suspend_action = freeze\n"
        "mount_overlays = True\n"
        "auto_adb = False\n"
        f"images_path = {images_dir}\n"
        "binder = binder\n"
        "vndbinder = vndbinder\n"
        "hwbinder = hwbinder\n"
        f"system_ota = {system_ota}\n"
        f"vendor_ota = {vendor_ota}\n"
        "\n[properties]\n"
    )
    tmp = cfg_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(body)
        f.flush()
    os.chmod(tmp, 0o644)
    os.replace(tmp, cfg_path)


def run_download_and_extract(
    waydroid_dir=None,
    system_ota_url=None,
    vendor_ota_url=None,
    status_path=None,
    cancel_file=None,
    log_path=None,
    max_tries=DEFAULT_MAX_TRIES,
    retry_sleep=DEFAULT_RETRY_SLEEP,
    stall_warn_s=STALL_WARN_S,
    stall_abort_s=STALL_ABORT_S,
    socket_timeout_s=SOCKET_TIMEOUT_S,
    min_free_bytes=MIN_FREE_BYTES,
    allow_http=False,
    fetch_json_fn=None,
    sleep_fn=time.sleep,
):
    """Teljes letöltés + ellenőrzés + kicsomagolás újrapróbálással.
    A próbálkozás-számláló érdemi haladás után elölről indul.
    Visszaad: (system_dt, vendor_dt) vagy DownloadError."""
    wd = waydroid_dir or WAYDROID_DIR
    sys_ota = system_ota_url or SYSTEM_OTA_URL
    ven_ota = vendor_ota_url or VENDOR_OTA_URL
    cache_dir = os.path.join(wd, "cache_http")
    images_dir = os.path.join(wd, "images")
    os.makedirs(cache_dir, exist_ok=True)
    os.makedirs(images_dir, exist_ok=True)

    def _call_fetch(u):
        if fetch_json_fn is None:
            return _fetch_json(u, allow_http=allow_http)
        return fetch_json_fn(u)

    def _cached_bytes(paths):
        tot_b = 0
        for p in paths:
            if p and os.path.isfile(p):
                try:
                    tot_b += os.path.getsize(p)
                except OSError:
                    pass
        return tot_b

    max_attempts = max(1, int(max_tries))
    attempt = 1
    last_err = None
    best_downloaded = 0
    tracked_paths = ()
    while attempt <= max_attempts:
        if is_stop_requested(cancel_file):
            write_status("cancelled", step="", attempt=attempt, max_attempts=max_attempts,
                         error_code="cancelled", status_path=status_path)
            raise DownloadError("cancelled")
        try:
            write_status("running", step="system", attempt=attempt, max_attempts=max_attempts,
                         message="Letöltési adatok lekérése…", status_path=status_path)
            sys_url, sys_sha, sys_sz, sys_dt, sys_fn = parse_ota_entry(_call_fetch(sys_ota), allow_http=allow_http)
            ven_url, ven_sha, ven_sz, ven_dt, ven_fn = parse_ota_entry(_call_fetch(ven_ota), allow_http=allow_http)
            sys_zip = os.path.join(cache_dir, sys_fn)
            ven_zip = os.path.join(cache_dir, ven_fn)
            tracked_paths = (sys_zip, sys_zip + ".part", ven_zip, ven_zip + ".part")
            already = _cached_bytes(tracked_paths)
            best_downloaded = max(best_downloaded, already)
            check_free_space(
                wd,
                required_bytes=(sys_sz + ven_sz),
                min_free=min_free_bytes,
                already_downloaded=min(already, sys_sz + ven_sz),
            )

            log_line(f"Rendszer letöltése ({attempt}/{max_attempts}): {sys_fn}", log_path)
            download_file(
                sys_url, sys_zip, expected_sha256=sys_sha, known_total=sys_sz,
                step="system", attempt=attempt, max_attempts=max_attempts,
                status_path=status_path, cancel_file=cancel_file,
                stall_warn_s=stall_warn_s, stall_abort_s=stall_abort_s,
                socket_timeout_s=socket_timeout_s, allow_http=allow_http,
            )

            log_line(f"Kiegészítő letöltése ({attempt}/{max_attempts}): {ven_fn}", log_path)
            download_file(
                ven_url, ven_zip, expected_sha256=ven_sha, known_total=ven_sz,
                step="vendor", attempt=attempt, max_attempts=max_attempts,
                status_path=status_path, cancel_file=cancel_file,
                stall_warn_s=stall_warn_s, stall_abort_s=stall_abort_s,
                socket_timeout_s=socket_timeout_s, allow_http=allow_http,
            )

            write_status("running", step="verify_extract", attempt=attempt, max_attempts=max_attempts,
                         downloaded=sys_sz + ven_sz, total=sys_sz + ven_sz,
                         message="Ellenőrzés és kicsomagolás…", status_path=status_path)
            log_line("Rendszer ellenőrzése (SHA-256) és kicsomagolása…", log_path)
            try:
                verify_sha256(sys_zip, sys_sha, cancel_file=cancel_file)
            except DownloadError as e:
                if e.code == "bad_checksum":
                    _safe_unlink(sys_zip)
                    _safe_unlink(sys_zip + ".part")
                raise
            try:
                verify_sha256(ven_zip, ven_sha, cancel_file=cancel_file)
            except DownloadError as e:
                if e.code == "bad_checksum":
                    _safe_unlink(ven_zip)
                    _safe_unlink(ven_zip + ".part")
                raise

            extract_image_from_zip(sys_zip, "system.img", images_dir, cancel_file=cancel_file)
            extract_image_from_zip(ven_zip, "vendor.img", images_dir, cancel_file=cancel_file)
            write_waydroid_cfg(wd, sys_ota, ven_ota, sys_dt, ven_dt)
            # Sikeres kicsomagolás után a letöltött zip-eket törölhetjük a helyfelszabadításhoz
            _safe_unlink(sys_zip)
            _safe_unlink(ven_zip)
            return sys_dt, ven_dt
        except DownloadError as e:
            last_err = e
            log_line(f"Sikertelen próbálkozás ({attempt}/{max_attempts}): {e.code} – {e.detail}", log_path)
            if e.code == "cancelled":
                write_status("cancelled", step="", attempt=attempt, max_attempts=max_attempts,
                             error_code="cancelled", status_path=status_path)
                raise
            if not e.retryable or e.code in ("no_space", "io_error"):
                write_status("failed", step="", attempt=attempt, max_attempts=max_attempts,
                             error_code=e.code, message=e.detail, status_path=status_path)
                raise
            cur_downloaded = _cached_bytes(tracked_paths)
            if cur_downloaded >= best_downloaded + MIN_PROGRESS_RESET_BYTES:
                # Érdemi haladás történt: a 3 próbálkozás számlálója elölről indul!
                best_downloaded = cur_downloaded
                attempt = 1
                sleep_fn(retry_sleep)
                continue
            if attempt < max_attempts:
                attempt += 1
                sleep_fn(retry_sleep)
                continue
            write_status("failed", step="", attempt=attempt, max_attempts=max_attempts,
                         error_code=e.code, message=ERROR_MESSAGES.get(e.code, e.detail),
                         status_path=status_path)
            raise
        except OSError as e:
            de = _io_error_from_os(e, "Letöltés")
            log_line(f"Váratlan fájlhiba ({attempt}/{max_tries}): {de.code} – {de.detail}", log_path)
            write_status("failed", step="", attempt=attempt, max_attempts=max_tries,
                         error_code=de.code, message=de.detail, status_path=status_path)
            raise de from e
        except Exception as e:
            log_line(f"Váratlan hiba ({attempt}/{max_tries}): {e}\n{traceback.format_exc()}", log_path)
            write_status("failed", step="", attempt=attempt, max_attempts=max_tries,
                         error_code="server_error",
                         message=f"Váratlan hiba a letöltés közben: {e}",
                         status_path=status_path)
            raise DownloadError("server_error", str(e)) from e
    if last_err is not None:
        raise last_err
    raise DownloadError("server_error")


def _safe_unlink(path):
    try:
        if os.path.lexists(path) and not os.path.isdir(path):
            os.unlink(path)
    except OSError:
        pass


# =====================================================================
#  B2: Biztonságos csatolás-ellenőrzés és Android törlés (symlink-védett)
# =====================================================================
def _unescape_mountinfo(s):
    out = bytearray()
    b = s.encode("utf-8", "surrogateescape")
    i = 0
    while i < len(b):
        if b[i:i + 1] == b"\\" and i + 3 < len(b) and b[i + 1:i + 4].isdigit():
            out.append(int(b[i + 1:i + 4], 8))
            i += 4
        else:
            out.append(b[i])
            i += 1
    return out.decode("utf-8", "surrogateescape")


def mounts_under(target_dir, mountinfo_path=None):
    """Visszaadja a target_dir alatti (vagy vele egyező) összes csatolási pontot.
    Ha a mountinfo nem olvasható, OSError kivételt dob (fail-closed)."""
    mi = mountinfo_path if mountinfo_path is not None else MOUNTINFO_PATH
    base = os.path.normpath(str(target_dir)).rstrip("/")
    pre = base + "/"
    found = set()
    with open(mi, encoding="utf-8", errors="surrogateescape") as f:
        for ln in f:
            parts = ln.split()
            if len(parts) < 5:
                continue
            mp = os.path.normpath(_unescape_mountinfo(parts[4])).rstrip("/")
            if mp == base or mp.startswith(pre):
                found.add(mp)
    return sorted(found, key=len, reverse=True)


def _fd_mount_id(fd):
    """Visszaadja a megnyitott mappa csatolás-azonosítóját (mount ID) statx / fdinfo alapján."""
    try:
        import library_mount as _lm
        mid = _lm.MountOps().get_mount_id(fd)
        if mid is not None:
            return int(mid)
    except Exception:  # noqa: BLE001, S110  # tartalék: /proc/self/fdinfo/<fd>
        pass
    try:
        with open(f"/proc/self/fdinfo/{fd}", encoding="utf-8", errors="replace") as f:
            for ln in f:
                if ln.startswith("mnt_id:"):
                    return int(ln.split(":", 1)[1].strip())
    except (OSError, ValueError):
        pass
    return None


def safe_rmtree_nofollow(root_path, mountinfo_path=None, allowed_prefixes=None):
    """Biztonságosan töröl egy mappát szimbolikus link követése és csatolás-átlépés nélkül.
    - Ha a root_path szimbolikus link: csak magát a linket törli (a célt NEM!).
    - Ha alatta bármilyen csatolás van, vagy mountinfo nem olvasható: kivételt dob.
    - Törlés közben minden megnyitott alkönyvtár csatolás-azonosítóját (mount ID) összeveti
      a kiinduló mappa azonosítójával; eltérésnél azonnal megáll.
    - Nem használ rm -rf-et."""
    if not root_path or not os.path.isabs(root_path):
        raise ValueError(f"Érvénytelen útvonal: {root_path!r}")
    norm = os.path.normpath(root_path)
    if norm in ("/", "/home", "/var", "/var/lib", "/etc"):
        raise ValueError(f"Tiltott gyökérútvonal: {norm!r}")
    if allowed_prefixes is not None:
        if not any(norm == p.rstrip("/") or norm.startswith(p.rstrip("/") + "/") for p in allowed_prefixes):
            raise ValueError(f"Nem engedélyezett útvonal: {norm!r}")
    if not os.path.lexists(norm):
        return 0
    st_root = os.lstat(norm)
    if stat.S_ISLNK(st_root.st_mode):
        os.unlink(norm)
        return 0
    if not stat.S_ISDIR(st_root.st_mode):
        sz = st_root.st_size
        os.unlink(norm)
        return sz

    # Fail-closed csatolás-ellenőrzés közvetlenül a törlés előtt
    left = mounts_under(norm, mountinfo_path=mountinfo_path)
    if left:
        raise RuntimeError(f"Csatolás maradt a törlendő mappa alatt: {left}")

    freed = 0
    root_mnt_id = None

    # dir_fd alapú rekurzív törlés O_NOFOLLOW-val és mount ID ellenőrzéssel
    def _walk_fd(dir_fd):
        nonlocal freed
        with os.scandir(dir_fd) as it:
            entries = list(it)
        for ent in entries:
            name = ent.name
            if name in (".", ".."):
                continue
            try:
                lst = os.lstat(name, dir_fd=dir_fd)
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(lst.st_mode):
                os.unlink(name, dir_fd=dir_fd)
            elif stat.S_ISDIR(lst.st_mode):
                sub_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
                try:
                    if root_mnt_id is not None:
                        sub_mnt_id = _fd_mount_id(sub_fd)
                        if sub_mnt_id is None or sub_mnt_id != root_mnt_id:
                            raise RuntimeError(
                                f"Váratlan csatolás-azonosító törlés közben ({name}: {sub_mnt_id} ≠ {root_mnt_id})"
                            )
                    _walk_fd(sub_fd)
                finally:
                    os.close(sub_fd)
                os.rmdir(name, dir_fd=dir_fd)
            else:
                freed += lst.st_size
                os.unlink(name, dir_fd=dir_fd)

    # Komponensenkénti biztonságos megnyitás gyökértől (O_DIRECTORY | O_NOFOLLOW):
    # egyetlen közbülső symlink sem terelheti el a törlést!
    parts = [p for p in norm.split("/") if p]
    if not parts:
        raise ValueError(f"Érvénytelen útvonal: {norm!r}")
    pfd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for comp in parts[:-1]:
            nxt = os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=pfd)
            os.close(pfd)
            pfd = nxt
        base_name = parts[-1]
        dfd = os.open(base_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=pfd)
        try:
            root_mnt_id = _fd_mount_id(dfd)
            _walk_fd(dfd)
        finally:
            os.close(dfd)
        os.rmdir(base_name, dir_fd=pfd)
    finally:
        os.close(pfd)
    return freed


def dir_size_nofollow(root_path, mountinfo_path=None):
    """Mappa mérete szimbolikus linkek és csatolási pontok követése nélkül (pl. ~/Könyvtár kihagyva)."""
    if not root_path or not os.path.lexists(root_path):
        return 0
    norm = os.path.normpath(root_path)
    try:
        st_root = os.lstat(norm)
    except OSError:
        return 0
    if stat.S_ISLNK(st_root.st_mode):
        return 0
    if not stat.S_ISDIR(st_root.st_mode):
        return st_root.st_size
    try:
        blocked = set(mounts_under(norm, mountinfo_path=mountinfo_path))
    except OSError:
        blocked = set()
    root_dev = st_root.st_dev
    total = 0

    def _walk(path):
        nonlocal total
        if os.path.normpath(path) in blocked and os.path.normpath(path) != norm:
            return
        try:
            with os.scandir(path) as it:
                for ent in it:
                    p = os.path.join(path, ent.name)
                    try:
                        lst = os.lstat(p)
                    except OSError:
                        continue
                    if stat.S_ISLNK(lst.st_mode) or lst.st_dev != root_dev:
                        continue
                    if os.path.normpath(p) in blocked:
                        continue
                    if stat.S_ISDIR(lst.st_mode):
                        _walk(p)
                    else:
                        total += lst.st_size
        except OSError:
            pass

    _walk(norm)
    return total


def estimate_android_bytes(user_home, waydroid_dir=None, extra_images_dir=None, mountinfo_path=None):
    """Megbecsüli, mennyi hely szabadul fel az Android törlésével (a ~/Könyvtár NÉLKÜL)."""
    wd = waydroid_dir or WAYDROID_DIR
    ex = extra_images_dir or EXTRA_IMAGES_DIR
    wd_data = os.path.join(user_home, ".local", "share", "waydroid") if user_home else ""
    total = 0
    for p in (wd, ex, wd_data):
        if p:
            total += dir_size_nofollow(p, mountinfo_path=mountinfo_path)
    return total


def _open_dir_nofollow(base_dir, rel_parts):
    """Komponensenként O_DIRECTORY | O_NOFOLLOW megnyitás (egyik mappa sem lehet symlink)."""
    if not base_dir or not os.path.isabs(base_dir):
        return None
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    parts = [p for p in os.path.normpath(base_dir).split("/") if p] + list(rel_parts)
    try:
        dfd = os.open("/", flags)
    except OSError:
        return None
    try:
        for comp in parts:
            nxt = os.open(comp, flags, dir_fd=dfd)
            os.close(dfd)
            dfd = nxt
        return dfd
    except OSError:
        try:
            os.close(dfd)
        except OSError:
            pass
        return None


def clean_user_android_files(user_home):
    """Törli a felhasználói mappában lévő Android ikonokat, előnézeteket és állapotfájlt
    komponensenkénti O_DIRECTORY | O_NOFOLLOW + dir_fd használatával (symlink-védett)."""
    uh = os.path.normpath(user_home or "")
    if not uh or not os.path.isabs(uh):
        return

    # 1. ~/.local/share/applications/waydroid.*.desktop
    dfd = _open_dir_nofollow(uh, (".local", "share", "applications"))
    if dfd is not None:
        try:
            for fn in os.listdir(dfd):
                if fn.startswith("waydroid.") and fn.endswith(".desktop"):
                    try:
                        lst = os.lstat(fn, dir_fd=dfd)
                        if not stat.S_ISLNK(lst.st_mode) and not stat.S_ISDIR(lst.st_mode):
                            os.unlink(fn, dir_fd=dfd)
                    except OSError:
                        pass
        except OSError:
            pass
        finally:
            os.close(dfd)

    # 2. ~/.cache/pi5-touch-home/thumbs/*waydroid*
    dfd = _open_dir_nofollow(uh, (".cache", "pi5-touch-home", "thumbs"))
    if dfd is not None:
        try:
            for fn in os.listdir(dfd):
                if "waydroid" in fn.lower():
                    try:
                        lst = os.lstat(fn, dir_fd=dfd)
                        if not stat.S_ISLNK(lst.st_mode) and not stat.S_ISDIR(lst.st_mode):
                            os.unlink(fn, dir_fd=dfd)
                    except OSError:
                        pass
        except OSError:
            pass
        finally:
            os.close(dfd)

    # 3. ~/.cache/pi5-touch-home/android-window.json
    dfd = _open_dir_nofollow(uh, (".cache", "pi5-touch-home"))
    if dfd is not None:
        try:
            for fn in ("android-window.json",):
                try:
                    lst = os.lstat(fn, dir_fd=dfd)
                    if not stat.S_ISLNK(lst.st_mode) and not stat.S_ISDIR(lst.st_mode):
                        os.unlink(fn, dir_fd=dfd)
                except OSError:
                    pass
        finally:
            os.close(dfd)


def delete_android_files(
    user_home,
    waydroid_dir=None,
    extra_images_dir=None,
    state_dir=None,
    mountinfo_path=None,
    lib_dir=None,
    clean_user_files=True,
):
    """Ellenőrzi, hogy semmilyen csatolás nem maradt, majd törli az Android adatait.
    A ~/Könyvtár, Chromium, Linux-appok, settings.json és waydroid csomag MEGMARAD."""
    wd = os.path.normpath(waydroid_dir or WAYDROID_DIR)
    ex = os.path.normpath(extra_images_dir or EXTRA_IMAGES_DIR)
    sd = os.path.normpath(state_dir or STATE_DIR)
    uh = os.path.normpath(user_home)
    wd_data = os.path.join(uh, ".local", "share", "waydroid")

    # 1. Fail-closed csatolás-ellenőrzés MINDEN törlendő mappa előtt
    try:
        for check_d in (wd_data, wd, ex):
            if os.path.lexists(check_d):
                left = mounts_under(check_d, mountinfo_path=mountinfo_path)
                if left:
                    raise DownloadError("mount_busy", f"Csatolás maradt: {', '.join(left)}")
    except OSError as e:
        raise DownloadError("mount_check_failed", str(e)) from e

    # Védelem: a ~/Könyvtár soha nem eshet egyetlen törlendő útvonal alá sem
    if lib_dir:
        lib_norm = os.path.normpath(lib_dir)
        for check_d in (wd_data, wd, ex):
            if lib_norm == check_d or lib_norm.startswith(check_d + "/"):
                raise DownloadError("mount_busy", "A Könyvtár a törlendő útvonal alatt van")

    freed = 0
    started_delete = False
    try:
        for target in (wd, ex, wd_data):
            if os.path.lexists(target):
                started_delete = True
                freed += safe_rmtree_nofollow(target, mountinfo_path=mountinfo_path)
    except Exception as e:
        if started_delete:
            raise DownloadError(
                "delete_interrupted",
                f"A törlés részben futott le, majd megszakadt ({e}) – kattints a Törlés folytatására",
            ) from e
        raise

    if clean_user_files:
        clean_user_android_files(uh)

    # Android jelzőfájlok és félbemaradt letöltés törlése; android-disabled BEÁLLÍTÁSA,
    # hogy a következő bekapcsoláskor ne induljon újra magától.
    for fn in (
        "android",
        "waydroid-tuned",
        "android-library",
        "android-awake",
        "android-init-pending",
        "android-init-cancel",
        "android-init.status",
    ):
        _safe_unlink(os.path.join(sd, fn))

    os.makedirs(sd, exist_ok=True)
    disabled_p = os.path.join(sd, "android-disabled")
    with open(disabled_p, "w", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S\n"))
    try:
        os.chmod(disabled_p, 0o644)
    except OSError:
        pass
    return freed


def has_partial_download(waydroid_dir=None):
    wd = waydroid_dir or WAYDROID_DIR
    cache_dir = os.path.join(wd, "cache_http")
    if not os.path.isdir(cache_dir):
        return False
    try:
        return any(os.path.isfile(os.path.join(cache_dir, fn)) for fn in os.listdir(cache_dir))
    except OSError:
        return False


def main(argv):
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    cmd = argv[1] if len(argv) >= 2 else ""
    if cmd == "download":
        try:
            max_tries = int(os.environ.get("PTH_ANDROID_INIT_TRIES", DEFAULT_MAX_TRIES))
            retry_sleep = int(os.environ.get("PTH_ANDROID_INIT_RETRY_SLEEP", DEFAULT_RETRY_SLEEP))
            stall_warn = float(os.environ.get("PTH_ANDROID_STALL_WARN", STALL_WARN_S))
            stall_abort = float(os.environ.get("PTH_ANDROID_STALL_ABORT", STALL_ABORT_S))
            sock_to = float(os.environ.get("PTH_ANDROID_SOCKET_TIMEOUT", SOCKET_TIMEOUT_S))
            min_free = int(os.environ.get("PTH_ANDROID_MIN_FREE_BYTES", MIN_FREE_BYTES))
            run_download_and_extract(
                max_tries=max_tries,
                retry_sleep=retry_sleep,
                stall_warn_s=stall_warn,
                stall_abort_s=stall_abort,
                socket_timeout_s=sock_to,
                min_free_bytes=min_free,
            )
            return 0
        except DownloadError as e:
            if e.code == "cancelled":
                return 130
            print(f"{e.code}: {e.detail}", file=sys.stderr)
            return 1
        except Exception as e:
            log_line(f"Kezeletlen hiba a letöltőben: {e}\n{traceback.format_exc()}")
            write_status("failed", step="", error_code="io_error",
                         message=f"Váratlan hiba: {e}")
            print(f"io_error: {e}", file=sys.stderr)
            return 1
    if cmd == "estimate":
        uh = argv[2] if len(argv) >= 3 else ""
        if not uh or not os.path.isabs(uh):
            print("0")
            return 0
        print(str(estimate_android_bytes(uh)))
        return 0
    if cmd == "delete":
        args_rest = argv[2:]
        skip_user = False
        if "--skip-user-files" in args_rest:
            skip_user = True
            args_rest = [a for a in args_rest if a != "--skip-user-files"]
        uh = args_rest[0] if len(args_rest) >= 1 else ""
        lib = args_rest[1] if len(args_rest) >= 2 else ""
        if not uh or not os.path.isabs(uh):
            print("invalid_user: érvénytelen home könyvtár", file=sys.stderr)
            return 64
        try:
            freed = delete_android_files(uh, lib_dir=lib or None, clean_user_files=not skip_user)
            print(str(freed))
            return 0
        except DownloadError as e:
            print(f"{e.code}: {e.detail}", file=sys.stderr)
            return 3 if e.code == "delete_interrupted" else 2
    if cmd == "delete-user":
        uh = argv[2] if len(argv) >= 3 else ""
        if not uh or not os.path.isabs(uh):
            print("invalid_user: érvénytelen home könyvtár", file=sys.stderr)
            return 64
        clean_user_android_files(uh)
        return 0
    if cmd == "mounts-under":
        if len(argv) < 3:
            return 64
        try:
            for m in mounts_under(argv[2]):
                print(m)
            return 0
        except OSError as e:
            print(f"mount_check_failed: {e}", file=sys.stderr)
            return 2
    print("Használat: android_setup.py download | estimate HOME | delete HOME [LIB] | mounts-under DIR", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
