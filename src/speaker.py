#!/usr/bin/env python3
"""Pi5 Touch Home: hálózati hangszóró szolgáltatás (HTTP :8124).

Alapból kikapcsolva (settings.json: speaker.enabled = false). Bekapcsolva
helyi hálózati TTS / hangfájl lejátszást fogad:

  GET  /status   {"status":"ok","state":"SPEAKER_READY" | "STATE_PLAYING_TTS" | "STATE_PAUSED"}
  POST /play     {"media_url": "...", "volume": 80, "expect_reply": false}
                 nem kötelező: "text" (a képernyőre kiírandó szöveg), "title", "level" (info | normal |
                 critical); a feliratot a Kezdőlap teszi ki (announce.py), a szöveg naplóba nem kerül
  POST /pause, /resume, /stop
  POST /volume   {"volume": 60}
  POST /listen   -> 403 (nincs mikrofon)

Token alapból nincs (az Otthon rendszer token nélkül küld). Ha a beállításban megadsz
egyet, minden kéréshez "Authorization: Bearer <token>" kell (különben 401).
Kérést csak helyi hálózatról fogad (privát / loopback / link-local forráscím).

Bemondás alatt a többi hang (YouTube, rádió...) a beállítás szerint:
  "pause": a lejátszók (MPRIS: Chromium, mpv...) megállnak, utána folytatják;
           ha nincs megállítható lejátszó, a többi hang lehalkul.
  "duck":  minden más hang a duck_level százalékára halkul, utána visszaáll.
A bemondás közben induló hang is lehalkul. Az eredeti hangerő appnként, lemezen is megvan, így
megszakadt szolgáltatás után is visszaáll. Az Android hangfolyama halkításon kívül mindig 100%.

Hangfájlt csak helyi címről fogad (privát IP, .local/.lan vagy egytagú név). Ha más néven
érkezik a cím, azt az "allowed_hosts" listába kell írni. Loopback, link-local és multicast
cím soha nem fogadható el. A hangfájlt a szolgáltatás maga tölti le (minden átirányítási
lépés és a feloldott IP-cím is ellenőrizve), az mpv csak csövön kapja meg a hangot.

Beállítás: ~/.config/pi5-touch-home/speaker.json
  {"port": 8124, "token": "", "duck_mode": "pause", "duck_level": 10, "volume": 80, "allowed_hosts": []}
Napló: journalctl --user -u pi5-touch-home-speaker -f
Próbahang parancssorból (Home Assistant nélkül, a kiválasztott kimeneten, lehalkítással):
  python3 /opt/pi5-touch-home/speaker.py --test
"""
import array
import datetime
import hmac
import http.client
import ipaddress
import json
import logging
import math
import os
import signal
import re
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import announce as pth_announce  # noqa: E402
import announce_timing as pth_timing  # noqa: E402

CONFIG_PATH = os.environ.get("PTH_SPEAKER_CONFIG",
                             os.path.expanduser("~/.config/pi5-touch-home/speaker.json"))
LAST_PLAY_PATH = os.environ.get("PTH_SPEAKER_LAST",
                                os.path.expanduser("~/.cache/pi5-touch-home/speaker-last.json"))
TEST_WAV = os.path.expanduser("~/.cache/pi5-touch-home/speaker-test-v1.wav")
DEFAULTS = {
    "port": 8124,
    "token": "",
    "duck_mode": "pause",
    "duck_level": 10,
    "volume": 80,
    "allowed_hosts": [],
    "tls_verify": None,
}
MAX_BODY = 64 * 1024
# Kapcsolatonkénti socket-időkorlát (lassú / félbehagyott kérés ne tartson fel szálat)
REQUEST_TIMEOUT = 10
# Egyszerre kiszolgált kérések felső korlátja (a többit azonnal lezárjuk)
MAX_CLIENTS = 16
# Hangfájl letöltése: kapcsolódás / olvasás időkorlát, átirányítások és méret felső korlátja
NET_TIMEOUT = 15
MAX_REDIRECTS = 5
MAX_MEDIA_BYTES = 64 * 1024 * 1024
# Egy bemondás legfeljebb ennyi ideig szólhat: egy beragadt (pl. el nem záródó
# hálózati) lejátszás se tartsa a többi hangot a végtelenségig lehalkítva.
MAX_PLAY_SECONDS = 300
# A felirat időzítéséhez legfeljebb ekkora hangfájlt nézünk át (nagyobbnál marad a becslés)
MAX_ANALYZE_BYTES = 16 * 1024 * 1024
ANALYZE_RATE = 8000

log = logging.getLogger("speaker")


def _private_dir_ok(path):
    """Saját tulajdonú, nem symlink, csak a tulajdonos számára elérhető könyvtár-e."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return (stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
            and (st.st_mode & 0o077) == 0)


def ipc_socket_path():
    """Az mpv vezérlő socket helye: XDG_RUNTIME_DIR, /run/user/UID, végül egy saját 0700-as
    mappa a ~/.cache alatt. Soha nem a közös /tmp. None, ha nincs biztonságos hely
    (ilyenkor a szünet / folytatás / hangerő parancs nem él, a lejátszás igen)."""
    name = "pi5-touch-home-tts.sock"
    cands = []
    xdg = os.environ.get("XDG_RUNTIME_DIR", "")
    if xdg and os.path.isabs(xdg):
        cands.append(xdg)
    cands.append(f"/run/user/{os.getuid()}")
    for d in cands:
        if _private_dir_ok(d):
            return os.path.join(d, name)
    d = os.path.expanduser("~/.cache/pi5-touch-home/run")
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        if not os.path.islink(d):
            os.chmod(d, 0o700)
    except OSError:
        return None
    p = os.path.join(d, name)
    return p if _private_dir_ok(d) and len(p.encode()) < 100 else None


IPC_PATH = ipc_socket_path()


def _atomic_write(path, text, mode=None):
    """Egyedi tmp fájl + fsync + os.replace: párhuzamos mentés vagy áramszünet sem
    hagy félkész/összekevert fájlt. A jogosultság a meglévő fájlé (új fájlnál 0644)."""
    if mode is None:
        try:
            mode = os.stat(path).st_mode & 0o7777
        except OSError:
            mode = 0o644
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_config(path=None):
    p = path or CONFIG_PATH
    cfg = dict(DEFAULTS)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("a gyökérelem nem objektum")
        cfg.update(data)
    except FileNotFoundError:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            _atomic_write(p, json.dumps(DEFAULTS, indent=2) + "\n", 0o600)
        except OSError:
            pass
    except (OSError, ValueError) as e:
        log.error("Hibás beállítófájl (%s): %s – alapértékekkel futok", p, e)
    try:
        cfg["port"] = max(1024, min(65535, int(cfg.get("port", 8124))))
    except (TypeError, ValueError):
        cfg["port"] = 8124
    cfg["token"] = str(cfg.get("token") or "").strip()
    cfg["duck_mode"] = "duck" if cfg.get("duck_mode") == "duck" else "pause"
    try:
        cfg["duck_level"] = max(0, min(100, int(round(float(cfg.get("duck_level", 10))))))
    except (TypeError, ValueError):
        cfg["duck_level"] = 10
    try:
        cfg["volume"] = max(5, min(100, int(round(float(cfg.get("volume", 80))))))
    except (TypeError, ValueError):
        cfg["volume"] = 80
    cfg["allowed_hosts"] = [str(h).lower() for h in (cfg.get("allowed_hosts") or [])]
    tv = cfg.get("tls_verify", None)
    cfg["tls_verify"] = None if tv is None else bool(tv)
    return cfg


def save_config(cfg, path=None):
    p = path or CONFIG_PATH
    clean = dict(DEFAULTS)
    clean.update(cfg)
    clean["port"] = max(1024, min(65535, int(clean.get("port", 8124))))
    clean["token"] = str(clean.get("token") or "").strip()
    clean["duck_mode"] = "duck" if clean.get("duck_mode") == "duck" else "pause"
    clean["duck_level"] = max(0, min(100, int(round(float(clean.get("duck_level", 10))))))
    clean["volume"] = max(5, min(100, int(round(float(clean.get("volume", 80))))))
    clean["allowed_hosts"] = [str(h).lower() for h in (clean.get("allowed_hosts") or [])]
    tv = clean.get("tls_verify", None)
    clean["tls_verify"] = None if tv is None else bool(tv)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    _atomic_write(p, json.dumps(clean, ensure_ascii=False, indent=2) + "\n", 0o600)
    return clean


def record_last_play(ip, kind="play", path=None):
    p = path or LAST_PLAY_PATH
    entry = {
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "epoch": int(time.time()),
        "ip": str(ip or ""),
        "kind": str(kind or "play"),
    }
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _atomic_write(p, json.dumps(entry, ensure_ascii=False, indent=2) + "\n")
    except OSError as e:
        log.warning("Utolsó bemondás mentése sikertelen: %s", e)
    return entry


def load_last_play(path=None):
    p = path or LAST_PLAY_PATH
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def make_test_wav(path=TEST_WAV):
    """Rövid, kellemes 3 hangú próbahang (~1,6 mp, 250 ms BT-ébresztő csenddel)."""
    if os.path.exists(path):
        return path
    sr = 22050
    dur_s = 1.65
    n = int(sr * dur_s)
    buf = array.array("h", [0]) * n
    tw = 2 * math.pi / sr
    # G5 (783.99 Hz) -> B5 (987.77 Hz) -> D6 (1174.66 Hz)
    notes = ((0.25, 783.99, 0.45), (0.50, 987.77, 0.45), (0.75, 1174.66, 0.80))
    for start_s, freq, length_s in notes:
        s0 = int(start_s * sr)
        cnt = min(int(length_s * sr), n - s0)
        for i in range(cnt):
            t = i / sr
            env = (1.0 - math.exp(-t / 0.008)) * math.exp(-t / (length_s * 0.42))
            v = (math.sin(tw * freq * i)
                 + 0.28 * math.sin(tw * 2 * freq * i)
                 + 0.08 * math.sin(tw * 3 * freq * i))
            sample = buf[s0 + i] + int(v * env * 13000)
            buf[s0 + i] = max(-32767, min(32767, sample))
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".test.", suffix=".wav", dir=d)
    os.close(fd)
    try:
        with wave.open(tmp, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(buf.tobytes())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def sh(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                           env=dict(os.environ, LC_ALL="C"))
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


LOCAL_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal")


def _norm_ip(ip):
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def addr_allowed(ip, require_private=True):
    """Hangfájl letölthető-e erről az IP-címről: loopback, link-local, multicast,
    nem meghatározott és fenntartott cím soha; egyébként (alapból) csak privát cím."""
    ip = _norm_ip(ip)
    if (ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_unspecified or ip.is_reserved):
        return False
    return ip.is_private or not require_private


CLIENT_ALLOWED_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),  # Tailscale / CGNAT VPN
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def client_allowed(addr):
    """Kérés csak kifejezetten engedett helyi / VPN tartományból jöhet –
    nyilvános, fenntartott vagy dokumentációs tartományból soha."""
    try:
        ip = _norm_ip(ipaddress.ip_address(str(addr).split("%", 1)[0]))
    except ValueError:
        return False
    if ip.is_multicast or ip.is_unspecified:
        return False
    return any(ip in net for net in CLIENT_ALLOWED_NETS)


def local_url(url, extra_hosts=()):
    """Csak a helyi hálózatról (privát IP vagy .local/.lan név) fogadunk hangfájl-címet.
    Ez gyors, névfeloldás nélküli előszűrés; a tényleges kapcsolódáskor a feloldott
    IP-cím is ellenőrizve van (lan_connect)."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # érvénytelen port → ValueError
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    host = parts.hostname.lower().rstrip(".")
    if host in extra_hosts:
        return True
    try:
        return addr_allowed(ipaddress.ip_address(host.split("%", 1)[0]))
    except ValueError:
        pass
    if host == "localhost" or host.endswith(".localhost"):
        return False
    # Rövidített / számos IPv4 alakok (pl. 2130706433, 0x7f.1, 127.1): nem fogadjuk el
    if re.fullmatch(r"[0-9a-fx.]+", host) and re.search(r"[0-9]", host):
        return False
    return "." not in host or host.endswith(LOCAL_SUFFIXES)


class MediaRejected(Exception):
    """A hangfájl-cím vagy a válasz nem fogadható el (nem helyi cím, nem hangfájl…)."""


class MediaCancelled(Exception):
    """A letöltést vagy lejátszást új kérés vagy leállítás megszakította."""


def _close_sock_quiet(s):
    if s is None:
        return
    try:
        s.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        s.close()
    except OSError:
        pass


def lan_connect(host, port, timeout, require_private=True, cancel_ev=None, on_sock=None):
    """Kapcsolódás a név feloldott címei közül az első engedélyezetthez. Az ellenőrzés a
    tényleges kapcsolódáskor történik, így DNS-trükkel sem vezethet loopbackra / kifelé."""
    if cancel_ev is not None and cancel_ev.is_set():
        raise MediaCancelled("megszakítva")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        if cancel_ev is not None and cancel_ev.is_set():
            raise MediaCancelled("megszakítva") from None
        raise MediaRejected(f"névfeloldási hiba: {host}: {e}") from None
    last = None
    for fam, stype, proto, _cn, sa in infos:
        if cancel_ev is not None and cancel_ev.is_set():
            raise MediaCancelled("megszakítva")
        try:
            ip = ipaddress.ip_address(sa[0].split("%", 1)[0])
        except ValueError:
            continue
        if not addr_allowed(ip, require_private):
            last = MediaRejected(f"nem helyi cím: {host} → {ip}")
            continue
        s = socket.socket(fam, stype, proto)
        if on_sock is not None:
            on_sock(s)
        if cancel_ev is not None and cancel_ev.is_set():
            _close_sock_quiet(s)
            raise MediaCancelled("megszakítva")
        try:
            s.settimeout(timeout)
            s.connect(sa)
            if cancel_ev is not None and cancel_ev.is_set():
                _close_sock_quiet(s)
                raise MediaCancelled("megszakítva")
            return s
        except OSError as e:
            _close_sock_quiet(s)
            if cancel_ev is not None and cancel_ev.is_set():
                raise MediaCancelled("megszakítva") from None
            last = e
    raise last or MediaRejected(f"nincs elérhető helyi cím: {host}")


class _LanHTTPConnection(http.client.HTTPConnection):
    require_private = True
    cancel_ev = None
    on_sock = None

    def connect(self):
        self.sock = lan_connect(
            self.host, self.port, self.timeout, self.require_private,
            cancel_ev=self.cancel_ev, on_sock=self.on_sock,
        )


class _LanHTTPSConnection(http.client.HTTPSConnection):
    require_private = True
    cancel_ev = None
    on_sock = None

    def connect(self):
        sock = lan_connect(
            self.host, self.port, self.timeout, self.require_private,
            cancel_ev=self.cancel_ev, on_sock=self.on_sock,
        )
        try:
            wrapped = self._context.wrap_socket(sock, server_hostname=self.host)
        except OSError:
            _close_sock_quiet(sock)
            if self.cancel_ev is not None and self.cancel_ev.is_set():
                raise MediaCancelled("megszakítva") from None
            raise
        if self.on_sock is not None:
            self.on_sock(wrapped)
        if self.cancel_ev is not None and self.cancel_ev.is_set():
            _close_sock_quiet(wrapped)
            raise MediaCancelled("megszakítva")
        self.sock = wrapped


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Az átirányítást nem követi magától: open_media lépésenként ellenőrzi."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _ = newurl
        return None


def _tls_context(require_private, verify_tls=None):
    """TLS-környezet: nyilvános (allowed_hosts) kiszolgálónál alapból ellenőrzött
    tanúsítvány, helyi LAN-on alapból engedi az önaláírt HA-tanúsítványt, hacsak
    a tls_verify=True beállítás nem kér szigorú ellenőrzést."""
    verify = (not require_private) if verify_tls is None else bool(verify_tls)
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _make_opener(require_private, cancel_ev=None, on_sock=None, verify_tls=None):
    sock_cb = staticmethod(on_sock) if on_sock is not None else None

    class H(urllib.request.HTTPHandler):
        def http_open(self, req):
            conn = type("C", (_LanHTTPConnection,), {
                "require_private": require_private,
                "cancel_ev": cancel_ev,
                "on_sock": sock_cb,
            })
            return self.do_open(conn, req)

    ctx = _tls_context(require_private, verify_tls=verify_tls)

    class HS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            conn = type("C", (_LanHTTPSConnection,), {
                "require_private": require_private,
                "cancel_ev": cancel_ev,
                "on_sock": sock_cb,
            })
            return self.do_open(conn, req, context=ctx)

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), H(), HS())


def open_media(url, extra_hosts=(), cancel_ev=None, on_sock=None, verify_tls=None):
    """Megnyitja a hangfájl-címet; minden átirányítási lépés újra ellenőrizve
    (helyi cím, feloldott IP), legfeljebb MAX_REDIRECTS lépés."""
    for _ in range(MAX_REDIRECTS + 1):
        if cancel_ev is not None and cancel_ev.is_set():
            raise MediaCancelled("megszakítva")
        if not local_url(url, extra_hosts):
            raise MediaRejected(f"nem helyi hangfájl-cím: {url}")
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        opener = _make_opener(
            require_private=host not in extra_hosts,
            cancel_ev=cancel_ev,
            on_sock=on_sock,
            verify_tls=verify_tls,
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Pi5TouchHomeSpeaker/1.0"})  # noqa: S310  # validate_media_url() előzetesen ellenőrzi a sémát és IP-t
        try:
            return opener.open(req, timeout=NET_TIMEOUT)
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
            e.close()
            if cancel_ev is not None and cancel_ev.is_set():
                raise MediaCancelled("megszakítva") from None
            if not loc:
                raise
            url = urljoin(url, loc.strip())
        except (OSError, http.client.HTTPException):
            if cancel_ev is not None and cancel_ev.is_set():
                raise MediaCancelled("megszakítva") from None
            raise
    raise MediaRejected("túl sok átirányítás")


# Ismert hangformátumok kezdő bájtjai: lejátszási lista (m3u, pls, HLS…) vagy más szöveg
# nem jut el az mpv-ig, így az sem tölthet le további címeket.
def looks_like_audio(head):
    h = bytes(head[:16])
    if len(h) < 4:
        return False
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE":
        return True
    if h[:4] in (b"RF64", b"OggS", b"fLaC", b"FORM", b".snd", b"\x1aE\xdf\xa3", b"#!AM", b"MAC "):
        return True
    if h[:3] == b"ID3":
        return True
    if h[0] == 0xFF and (h[1] & 0xE0) == 0xE0:   # MPEG audio / ADTS AAC keretszinkron
        return True
    if h[4:8] == b"ftyp":                        # MP4 / M4A
        return True
    return False


# ---------------- a többi hang kezelése bemondás alatt ----------------
# A hangrendszer (WirePlumber) appnként megjegyzi az utolsó hangerőt, és az app következő
# hangfolyamát azzal indítja. Ha egy hangfolyam lehalkítva szűnik meg, az új a lehalkított értéket
# kapja. Ezért az eredeti hangerőt az apphoz jegyezzük meg, lemezen is, és addig tartjuk számon,
# amíg vissza nem állt.
OWN_APP = "pi5-touch-home-speaker"
ANDROID_APP = "Waydroid"      # az Android hangja: a hangerejét a rendszer csúszkája adja, itt mindig 100%
FULL_VOL = 65536              # 100% a hangrendszer nyers skáláján
VOL_TOL = 330                 # ~0,5%: ennyi eltérés még ugyanaz a hangerő (kerekítés)
DONE_KEEP_S = 10              # visszaállítás után ennyi ideig még olvasható a régi, lehalkított érték
MAX_RECORDS = 32
NEW_STREAM_WAIT_S = 0.2       # ennyi idő alatt az új hangfolyam megkapja a megjegyzett hangerejét
DUCK_PATH = os.path.join(os.path.dirname(LAST_PLAY_PATH), "speaker-duck.json")
# A hangfolyam állandó azonosítója: ugyanaz a sorrend, amivel a WirePlumber megjegyzi
KEY_PROPS = ("media.role", "application.id", "application.name", "media.name", "node.name")

_vol_lock = threading.RLock()
_ducking = None               # az éppen halkító Ducker


def list_streams():
    """A szóló hangfolyamok (a bemondásé nélkül) sorszám szerint, vagy None, ha nem kérdezhető le."""
    rc, out = sh(["pactl", "-f", "json", "list", "sink-inputs"])
    if rc != 0:
        return None
    try:
        data = json.loads(out or "[]")
    except ValueError:
        return None
    res = []
    for s in data if isinstance(data, list) else ():
        try:
            props = s.get("properties") or {}
            app = props.get("application.name")
            vol = [int(ch["value"]) for ch in s["volume"].values()]
            if app == OWN_APP or not vol:
                continue
            key = next((f"{k}:{props[k]}" for k in KEY_PROPS if props.get(k)), f"index:{s['index']}")
            res.append({"idx": int(s["index"]), "key": key, "vol": vol, "android": app == ANDROID_APP})
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return sorted(res, key=lambda st: st["idx"])


def _same_vol(a, b):
    if len(a) != len(b):
        a, b = [max(a)], [max(b)]
    return all(abs(x - y) <= VOL_TOL for x, y in zip(a, b, strict=True))


def _set_vol(stream, vol):
    """Hangerő beállítása csatornánként (eltérő csatornaszámnál a legnagyobb érték mindegyikre)."""
    vals = vol if len(vol) == len(stream["vol"]) and len(set(vol)) > 1 else [max(vol)]
    return sh(["pactl", "set-sink-input-volume", str(stream["idx"]), *map(str, vals)])[0] == 0


def _load_records():
    """A lehalkított hangfolyamok: {key, idx, orig, low, pid, done}; pid = melyik folyamat halkította,
    done = mikor állt vissza (vagy None)."""
    try:
        with open(DUCK_PATH, encoding="utf-8") as f:
            data = json.load(f)
        recs = [{"key": str(r["key"]), "idx": int(r["idx"]), "orig": [int(v) for v in r["orig"]],
                 "low": [int(v) for v in r["low"]], "pid": int(r["pid"]), "done": r.get("done")} for r in data]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    now = time.time()
    return [r for r in recs if r["orig"] and r["low"]
            and (r["done"] is None or abs(now - r["done"]) <= DONE_KEEP_S)]


def _save_records(recs):
    try:
        if not recs:
            if os.path.exists(DUCK_PATH):
                os.unlink(DUCK_PATH)
            return
        os.makedirs(os.path.dirname(DUCK_PATH), exist_ok=True)
        _atomic_write(DUCK_PATH, json.dumps(recs[-MAX_RECORDS:], ensure_ascii=False) + "\n", 0o600)
    except OSError as e:
        log.warning("A lehalkítás mentése sikertelen: %s", e)


def _low_record(recs, stream):
    """Ha a hangfolyam mostani hangereje a mi lehalkított értékünk, az ahhoz tartozó bejegyzés."""
    hits = [r for r in recs if r["key"] == stream["key"] and _same_vol(r["low"], stream["vol"])]
    return next((r for r in hits if r["idx"] == stream["idx"]), hits[-1] if hits else None)


def _held_elsewhere():
    """Egy másik folyamat halkít-e éppen (a Beállítások próbahangja és a szolgáltatás külön fut)."""
    for pid in {r["pid"] for r in _load_records() if r["done"] is None} - {os.getpid()}:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if b"speaker.py" in f.read():
                    return True
        except OSError:
            continue
    return False


def restore_volumes():
    """Halkítás nélküli állapot: minden általunk lehalkított app visszakapja az eredeti hangerejét (az
    újonnan született hangfolyama is), az Android 100%. Amihez most nincs hangfolyam, az a következő
    megjelenésekor áll vissza. Hamis, ha a hangfolyamok nem kérdezhetők le."""
    with _vol_lock:
        streams = list_streams()
        if streams is None:
            return False
        recs = _load_records()
        settled = {}
        for s in streams:
            low = _low_record(recs, s)
            own = next((r for r in recs if r["key"] == s["key"] and r["idx"] == s["idx"]), None)
            if s["android"]:
                target = [FULL_VOL]
            elif low is not None:
                target = low["orig"]
            elif own is not None and _same_vol(own["orig"], s["vol"]):
                target = own["orig"]         # a lehalkítás talán még úton van: biztosan az eredeti maradjon
            else:
                target = None                # nem a mi értékünk: közben kézzel állították
            # Az Androidnál a felesleges beállítás kimarad, ha nincs mit visszavonni
            if target is not None and (low or own or not _same_vol([max(target)] * len(s["vol"]), s["vol"])):
                ok = _set_vol(s, target)
            else:
                ok = True
            if low is not None or own is not None or s["android"]:
                settled[s["key"]] = settled.get(s["key"], True) and ok
        now = time.time()
        changed = False
        for r in recs:
            if r["done"] is None and settled.get(r["key"]):
                r["done"] = now
                changed = True
        if changed:
            _save_records(recs)
        return True


class Ducker:
    def __init__(self, mode, level):
        self.mode, self.level = mode, level
        self.paused = []   # MPRIS lejátszók, amiket mi állítottunk meg
        self.seen = set()  # már kezelt hangfolyamok sorszáma

    def start(self):
        global _ducking
        if self.mode == "pause":
            _rc, out = sh(["playerctl", "-l"])
            for player in out.split():
                rc, st = sh(["playerctl", "-p", player, "status"])
                if rc == 0 and st.strip() == "Playing":
                    if sh(["playerctl", "-p", player, "pause"])[0] == 0:
                        self.paused.append(player)
        with _vol_lock:
            _ducking = self
            if self.paused:
                log.info("Megállítva bemondás idejére: %s", ", ".join(self.paused))
                # ami most is megvan, az marad; csak a bemondás közben induló hang halkul
                self.seen.update(s["idx"] for s in list_streams() or ())
            else:
                self.duck_new()

    def duck_new(self):
        """A még nem kezelt hangfolyamok lehalkítása. Az eredeti érték előbb kerül lemezre."""
        with _vol_lock:
            streams = [s for s in list_streams() or () if s["idx"] not in self.seen]
            if not streams:
                return
            recs = _load_records()
            todo = []
            for s in streams:
                self.seen.add(s["idx"])
                known = _low_record(recs, s)
                orig = [FULL_VOL] * len(s["vol"]) if s["android"] else known["orig"] if known else s["vol"]
                low = [round(v * self.level / 100) for v in orig]
                if low == orig:
                    continue
                recs = [r for r in recs if (r["key"], r["idx"]) != (s["key"], s["idx"])]
                recs.append({"key": s["key"], "idx": s["idx"], "orig": orig, "low": low,
                             "pid": os.getpid(), "done": None})
                todo.append((s, low))
            if not todo:
                return
            _save_records(recs)
            n = sum(_set_vol(s, low) for s, low in todo)
            if n:
                log.info("Lehalkítva %d hang (%d%%-ra)", n, self.level)

    def stop(self):
        global _ducking
        with _vol_lock:
            if _ducking is self:
                _ducking = None
            for _ in range(3):
                # ha a másik folyamat még halkít, a végén az állít vissza mindent
                if _held_elsewhere() or restore_volumes():
                    break
                time.sleep(0.3)
        for player in self.paused:
            sh(["playerctl", "-p", player, "play"])
        self.paused = []
        self.seen = set()


class StreamWatch:
    """Az új hangfolyamok figyelése: bemondás alatt lehalkulnak, máskor visszakapják az eredeti
    hangerejüket. Eseményre vár (pactl subscribe), nem kérdezget."""
    RETRY_S = 5

    def __init__(self):
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._proc = None
        self._timer = None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        with self._lock:
            self._stop.set()
            if self._timer is not None:
                self._timer.cancel()
            if self._proc is not None:
                self._proc.terminate()

    def _run(self):
        while not self._stop.is_set():
            try:
                with self._lock:
                    if self._stop.is_set():
                        return
                    self._proc = subprocess.Popen(
                        ["pactl", "subscribe"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, text=True, env=dict(os.environ, LC_ALL="C"))
                with self._proc as proc:
                    self._soon()             # a feliratkozás előtt született hangfolyamok
                    for line in proc.stdout:
                        if "'new' on sink-input" in line:
                            self._soon()
            except OSError as e:
                log.warning("A hangfolyamok nem figyelhetők: %s", e)
            self._stop.wait(self.RETRY_S)

    def _soon(self, delay=NEW_STREAM_WAIT_S):
        with self._lock:
            if self._timer is None and not self._stop.is_set():
                self._timer = threading.Timer(delay, self._check)
                self._timer.daemon = True
                self._timer.start()

    def _check(self):
        with self._lock:
            self._timer = None
        with _vol_lock:
            if self._stop.is_set():
                return
            if _ducking is not None:
                _ducking.duck_new()
            elif _held_elsewhere() or not restore_volumes():
                self._soon(self.RETRY_S)


# ---------------- lejátszás (mpv) ----------------
def _safe_log_url(url):
    """Eltávolítja az URL userinfo, query és fragment részeit naplózás előtt."""
    s = str(url or "").strip()
    if not s:
        return ""
    try:
        p = urlsplit(s)
    except ValueError:
        return "<érvénytelen-url>"
    if not p.scheme or not p.netloc:
        base = p.path or s.split("?", 1)[0].split("#", 1)[0]
        return f"{base}?[REJTVE:query]" if "?" in s else base
    host = p.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = p.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port else host
    out = f"{p.scheme}://{netloc}{p.path}"
    if p.query:
        out += "?[REJTVE:query]"
    return out


def analyze_sound(data):
    """(teljes hossz, csendek) a felirat időzítéséhez, vagy None. Az mpv alacsony elsőbbséggel, a
    lejátszástól függetlenül, valós időnél sokkal gyorsabban bontja ki a hangot."""
    cmd = ["nice", "-n", "10", "mpv", "--no-config", "--no-video", "--no-terminal", "--really-quiet",
           "--load-unsafe-playlists=no", "--ytdl=no", "--ao=pcm", "--ao-pcm-file=/dev/stdout",
           "--ao-pcm-waveheader=no", "--audio-format=s16", f"--audio-samplerate={ANALYZE_RATE}",
           "--audio-channels=mono", f"--length={MAX_PLAY_SECONDS}", "--", "-"]
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, timeout=20)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
    except (OSError, subprocess.SubprocessError):
        return None
    pcm = array.array("h")
    pcm.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    if r.returncode != 0 or len(pcm) < ANALYZE_RATE // 20:
        return None
    return pth_timing.find_silences(pcm, ANALYZE_RATE)


class SoundFollow:
    """A bemondás feliratának követése: a tényleges megszólalás, a hang állása és a szünetek, az mpv
    vezérlőcsatornájáról. Csak akkor üzen a Kezdőlapnak, ha a hang nem ott tart, ahol várható."""

    POLL_START_S = 0.04
    POLL_S = 0.2
    DRIFT_S = 0.05
    NO_IPC_S = 4.0          # ennyi idő után vezérlőcsatorna nélkül is kint a felirat

    def __init__(self, card, path=None):
        self.card = card
        self.path = path
        self.started = False
        self.timing = None          # analyze_sound eredménye, amint kész
        self._timing_sent = False
        self._sock = None
        self._buf = b""
        self._answered = False      # él-e a vezérlőcsatorna
        self._t0 = time.monotonic()
        self._last = None           # (állás, mikor, áll-e) az utoljára elküldött
        self._seen = None           # az előző lekérdezés

    def analyze(self, data):
        self.timing = analyze_sound(data)

    def wait_s(self):
        return self.POLL_S if self.started else self.POLL_START_S

    def _query(self):
        """(állás mp-ben, mikor, szünetel-e), vagy None, ha még nem szól."""
        if not self.path:
            return None
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self._sock.settimeout(0.3)
                self._sock.connect(self.path)
            t0 = time.monotonic()
            self._sock.sendall(b'{"command":["get_property","audio-pts"],"request_id":1}\n'
                               b'{"command":["get_property","pause"],"request_id":2}\n')
            got = {}
            while len(got) < 2:
                line, sep, rest = self._buf.partition(b"\n")
                if not sep:
                    chunk = self._sock.recv(4096)
                    if not chunk:
                        raise OSError("lezárva")
                    self._buf += chunk
                    continue
                self._buf = rest
                msg = json.loads(line)
                if msg.get("request_id") in (1, 2):       # a többi sor az mpv saját eseménye
                    got[msg["request_id"]] = msg.get("data")
        except (OSError, ValueError, AttributeError):
            self.close()
            return None
        self._answered = True
        if not isinstance(got[1], (int, float)):
            return None
        return float(got[1]), (t0 + time.monotonic()) / 2, got[2] is True

    def _start(self):
        self.started = True
        pth_announce.send("start", self.card)

    def poll(self):
        now = self._query()
        if not self.started:
            if now is not None and now[0] >= -self.POLL_START_S:
                self._start()
            elif not self._answered and time.monotonic() - self._t0 > self.NO_IPC_S:
                self._start()
            else:
                return
        if self.timing is not None and not self._timing_sent:
            self._timing_sent = True
            pth_announce.send("audio", self.card, dur=self.timing[0], silences=self.timing[1])
        if now is None:
            return
        pos, at, paused = now
        # Akadozó letöltésnél a hang szünet nélkül is állhat
        paused = paused or (self._seen is not None and at - self._seen[1] > 0.1 and abs(pos - self._seen[0]) < 0.005)
        self._seen = now
        if self._last is not None and self._last[2] == paused:
            due = self._last[0] + (0.0 if paused else at - self._last[1])
            if abs(pos - due) < self.DRIFT_S:
                return
        self._last = (pos, at, paused)
        pth_announce.send("pos", self.card, pos=round(pos, 3), t=round(at, 3), paused=paused)

    def finish(self, sound_ok, cancelled):
        """A hang véget ért: a felirat ideje innentől számít (hang nélkül hosszabb)."""
        self.close()
        if not self.started and sound_ok and not cancelled:
            self._start()                                 # annyira rövid, hogy közben nem láttuk szólni
        if self.started and (sound_ok or cancelled):
            pth_announce.send("end", self.card)
        elif not cancelled or self.card["level"] == "critical":
            pth_announce.send("fail", self.card)

    def close(self):
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        self._buf = b""


class Player:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self._cond = threading.Condition(self.lock)
        self.proc = None
        self.state = "SPEAKER_READY"
        self.gen = 0
        self.threads = set()   # aktív munkaszál (leállításkor megvárjuk)
        self._worker = None
        self._pending = None
        self._stopping = False
        self._active_cancel = None
        self._active_socks = set()
        self._active_resp = None

    def _effective_volume(self, volume, raw=False):
        base = max(5, min(100, int(self.cfg.get("volume", 80))))
        if raw or volume is None:
            return base
        req = max(0, min(100, int(volume)))
        return max(0, min(100, round(req * base / 100)))

    def _cancel_active_locked(self):
        """A folyamatban lévő letöltést és lejátszást megszakítja (lock alatt hívandó)."""
        if self._active_cancel is not None:
            self._active_cancel.set()
        for s in list(self._active_socks):
            _close_sock_quiet(s)
        self._active_socks.clear()
        if self._active_resp is not None:
            try:
                self._active_resp.close()
            except (OSError, ValueError, http.client.HTTPException):
                pass
            self._active_resp = None
        self._kill()

    @staticmethod
    def _drop(job):
        """Hang nélkül maradt kérés: a leváltott, meg sem szólalt kritikus szövege akkor is látsszon."""
        card = job[5] if job is not None else None
        if card is not None and card["level"] == "critical":
            pth_announce.send("fail", card)

    def play(self, url, volume, raw_volume=False, local_file=False, card=None):
        with self._cond:
            self._drop(self._pending)
            self._stopping = False
            self.gen += 1
            gen = self.gen
            self._cancel_active_locked()
            self._pending = (gen, url, volume, raw_volume, local_file, card)
            self.state = "STATE_PLAYING_TTS"
            if self._worker is None or not self._worker.is_alive():
                t = threading.Thread(target=self._worker_loop, daemon=True)
                self._worker = t
                self.threads.add(t)
                t.start()
            self._cond.notify_all()

    def _worker_loop(self):
        """Egyetlen sorosított lejátszó szál: két Ducker vagy mpv soha nem futhat egyszerre."""
        try:
            while True:
                with self._cond:
                    while self._pending is None and not self._stopping:
                        self._cond.wait()
                    if self._stopping and self._pending is None:
                        return
                    job = self._pending
                    self._pending = None
                    if job is None or job[0] != self.gen:
                        self._drop(job)
                        continue
                    cancel_ev = threading.Event()
                    self._active_cancel = cancel_ev
                    self._active_socks.clear()
                    self._active_resp = None
                try:
                    self._run_one(*job, cancel_ev=cancel_ev)
                finally:
                    with self._cond:
                        if self._active_cancel is cancel_ev:
                            self._active_cancel = None
                        self._active_socks.clear()
                        self._active_resp = None
        finally:
            with self._cond:
                cur = threading.current_thread()
                self.threads.discard(cur)
                if self._worker is cur:
                    self._worker = None

    @staticmethod
    def _mpv_cmd(eff_vol, source):
        cmd = ["mpv", "--no-video", "--no-terminal", "--really-quiet",
               "--audio-client-name=pi5-touch-home-speaker",
               # lejátszási listából semmi ne töltődjön be, youtube-dl / yt-dlp se fusson
               "--load-unsafe-playlists=no", "--ytdl=no"]
        if IPC_PATH:
            cmd.append(f"--input-ipc-server={IPC_PATH}")
        if source == "-":
            # a csőből előre olvas, így szünet alatt sem akad el a letöltés
            cmd += ["--cache=yes", "--demuxer-max-bytes=64MiB"]
        cmd += [f"--volume={eff_vol}", "--", source]
        return cmd

    def _feed(self, gen, resp, head, proc, follow=None):
        """A letöltött hangot csövön adja az mpv-nek (méret- és időkorláttal). Ha felirat is van hozzá,
        a teljes hangot a végén átnézi az időzítéshez."""
        total = len(head)
        kept = [head] if follow is not None else None
        whole = False
        try:
            proc.stdin.write(head)
            while total < MAX_MEDIA_BYTES:
                with self.lock:
                    if gen != self.gen:
                        break
                chunk = resp.read(64 * 1024)
                if not chunk:
                    whole = True
                    break
                total += len(chunk)
                if kept is not None:
                    kept.append(chunk)
                    if total > MAX_ANALYZE_BYTES:
                        kept = None
                proc.stdin.write(chunk)
            else:
                log.warning("A hangfájl túl nagy (> %d MB), a többit nem töltöm le",
                            MAX_MEDIA_BYTES // (1024 * 1024))
        except (OSError, ValueError, http.client.HTTPException) as e:
            if proc.poll() is None:
                log.warning("Hangfájl letöltése megszakadt: %s", e)
        finally:
            for c in (proc.stdin, resp):
                try:
                    c.close()
                except (OSError, ValueError, http.client.HTTPException):
                    pass
        if whole and kept:
            threading.Thread(target=follow.analyze, args=(b"".join(kept),), daemon=True).start()

    def _run_one(self, gen, url, volume, raw_volume=False, local_file=False, card=None, cancel_ev=None):
        ducker = None
        ducked = False
        resp = None
        proc = None
        feed_t = None
        err_t = None
        sound_ok = False
        follow = SoundFollow(card, IPC_PATH) if card is not None else None

        def reg_sock(s):
            with self.lock:
                if gen != self.gen or (cancel_ev is not None and cancel_ev.is_set()):
                    _close_sock_quiet(s)
                    return
                self._active_socks.add(s)

        try:
            eff_vol = self._effective_volume(volume, raw=raw_volume)
            head = b""
            if not local_file:
                try:
                    resp = open_media(
                        url,
                        self.cfg.get("allowed_hosts") or (),
                        cancel_ev=cancel_ev,
                        on_sock=reg_sock,
                        verify_tls=self.cfg.get("tls_verify"),
                    )
                    with self.lock:
                        if gen != self.gen or (cancel_ev is not None and cancel_ev.is_set()):
                            raise MediaCancelled("megszakítva")
                        self._active_resp = resp
                    head = resp.read(512)
                except MediaCancelled:
                    return
                except MediaRejected as e:
                    log.warning("Elutasított hangfájl-cím: %s", e)
                    return
                except (OSError, ValueError, http.client.HTTPException) as e:
                    if cancel_ev is not None and cancel_ev.is_set():
                        return
                    log.warning("A hangfájl nem tölthető le (%s): %s", _safe_log_url(url), e)
                    return
                if not looks_like_audio(head):
                    log.warning("Nem hangfájl (lejátszási lista vagy szöveg?), elutasítva: %s", _safe_log_url(url))
                    return
            with self.lock:
                if gen != self.gen or (cancel_ev is not None and cancel_ev.is_set()):
                    return
            ducker = Ducker(self.cfg["duck_mode"], self.cfg["duck_level"])
            ducker.start()
            ducked = True
            if IPC_PATH:
                try:
                    os.unlink(IPC_PATH)
                except FileNotFoundError:
                    pass
            cmd = self._mpv_cmd(eff_vol, url if local_file else "-")
            with self.lock:
                if gen != self.gen or (cancel_ev is not None and cancel_ev.is_set()):
                    return
                self.proc = subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                    cmd, stdin=(subprocess.DEVNULL if local_file else subprocess.PIPE),
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                proc = self.proc
            log.info("Bemondás: %s (hangerő %s%%)", _safe_log_url(url), eff_vol)
            errs = []
            err_t = threading.Thread(target=lambda: errs.append(proc.stderr.read()), daemon=True)
            err_t.start()
            if not local_file:
                feed_t = threading.Thread(target=self._feed, args=(gen, resp, head, proc, follow), daemon=True)
                feed_t.start()
                resp = None   # innentől a _feed zárja
            deadline = time.monotonic() + MAX_PLAY_SECONDS
            timed_out = False
            while proc.poll() is None:
                if cancel_ev is not None and cancel_ev.is_set():
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    break
                rem = deadline - time.monotonic()
                if rem <= 0:
                    timed_out = True
                    log.warning("A bemondás túllépte a %d mp-et, leállítva", MAX_PLAY_SECONDS)
                    proc.kill()
                    proc.wait()
                    break
                try:
                    proc.wait(timeout=min(0.25 if follow is None else follow.wait_s(), rem))
                except subprocess.TimeoutExpired:
                    if follow is not None:
                        follow.poll()
                    continue
            sound_ok = True
            if not timed_out:
                err_t.join(2)
                if proc.returncode not in (0, -signal.SIGTERM, -signal.SIGKILL):
                    sound_ok = False
                    err = b"".join(e for e in errs if e)
                    log.warning("mpv hiba (%s): %s", proc.returncode, err.decode(errors="replace")[-300:])
        except OSError as e:
            log.error("Nem indult a lejátszás: %s", e)
        finally:
            if follow is not None:
                follow.finish(sound_ok, cancelled=gen != self.gen or (cancel_ev is not None and cancel_ev.is_set()))
            if resp is not None:
                try:
                    resp.close()
                except (OSError, ValueError, http.client.HTTPException):
                    pass
            if feed_t is not None:
                feed_t.join(2)
            if ducked and ducker is not None:
                ducker.stop()
            with self._cond:
                if proc is not None and self.proc is proc:
                    self.proc = None
                if gen == self.gen and self._pending is None:
                    self.state = "SPEAKER_READY"

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass

    def _ipc(self, command):
        if not IPC_PATH:
            return False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(1)
                s.connect(IPC_PATH)
                s.sendall((json.dumps({"command": command}) + "\n").encode())
            return True
        except OSError:
            return False

    def pause(self):
        with self.lock:
            if self.state == "STATE_PLAYING_TTS" and self._ipc(["set_property", "pause", True]):
                self.state = "STATE_PAUSED"

    def resume(self):
        with self.lock:
            if self.state == "STATE_PAUSED" and self._ipc(["set_property", "pause", False]):
                self.state = "STATE_PLAYING_TTS"

    def stop(self):
        with self._cond:
            self.gen += 1
            self._drop(self._pending)
            self._pending = None
            self._cancel_active_locked()
            self.state = "SPEAKER_READY"
            self._cond.notify_all()

    def volume(self, vol):
        self._ipc(["set_property", "volume", vol])

    def shutdown(self, timeout=15):
        """Leállításkor: a lejátszás vége, és megvárjuk, hogy a munkaszál
        visszaállítsa a lehalkított/megállított hangokat (Ducker.stop)."""
        with self._cond:
            self._stopping = True
            self.gen += 1
            self._drop(self._pending)
            self._pending = None
            self._cancel_active_locked()
            self.state = "SPEAKER_READY"
            self._cond.notify_all()
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(max(0.0, timeout))


def play_test_sample(cfg=None):
    """Rövid próbahang lejátszása közvetlenül a kiválasztott kimeneten, lehalkítással."""
    c = cfg if cfg is not None else load_config()
    wav = make_test_wav()
    vol = max(5, min(100, int(c.get("volume", 80))))
    ducker = Ducker(c["duck_mode"], c["duck_level"])
    ducker.start()
    try:
        cmd = [
            "mpv", "--no-video", "--no-terminal", "--really-quiet",
            "--audio-client-name=pi5-touch-home-speaker",
            f"--volume={vol}", wav,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        if r.returncode != 0:
            err = (r.stderr or "").strip().splitlines()
            return False, err[-1] if err else f"mpv hiba ({r.returncode})"
        record_last_play("127.0.0.1", kind="test")
        return True, f"Próbahang lejátszva ({vol}%)"
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    finally:
        ducker.stop()


# ---------------- HTTP ----------------
def make_handler(cfg, player):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Pi5TouchHomeSpeaker/1.0"
        timeout = REQUEST_TIMEOUT   # socket időkorlát (lassú kliens ne tartson fel szálat)

        def log_message(self, fmt, *args):
            log.debug("%s %s", self.client_address[0], fmt % args)

        def _send(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self):
            # A token opcionális: üresen (alapérték, az Otthon rendszer így küld) nincs ellenőrzés.
            if not cfg["token"]:
                return True
            auth = self.headers.get("Authorization", "")
            if auth[:7].lower() != "bearer ":
                return False
            return hmac.compare_digest(auth[7:].strip().encode("utf-8"), cfg["token"].encode("utf-8"))

        def _body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    raise ValueError("túl nagy kérés")
                raw = self.rfile.read(n) if n > 0 else b""
                data = json.loads(raw.decode("utf-8")) if raw.strip().startswith(b"{") else {}
                return data if isinstance(data, dict) else {}
            except (ValueError, UnicodeDecodeError):
                return {}

        def _handle(self, method):
            path = self.path.split("?", 1)[0].lower()
            if method == "POST":
                try:
                    if int(self.headers.get("Content-Length") or 0) > MAX_BODY:
                        self.close_connection = True
                        return self._send(413, {"status": "error", "message": "Túl nagy kérés (413)"})
                except ValueError:
                    return self._send(400, {"status": "error", "message": "Hibás Content-Length"})
            body = self._body() if method == "POST" else {}
            if not self._authorized():
                log.warning("Elutasítva (401): %s %s", self.client_address[0], path)
                return self._send(401, {"status": "error",
                                        "message": "Unauthorized: érvénytelen vagy hiányzó Bearer token (401)"})
            if path == "/status":
                return self._send(200, {
                    "status": "ok",
                    "state": player.state,
                    "method": method,
                    "last": load_last_play(),
                })
            if method != "POST":
                return self._send(200, {"status": "ok", "info": "Pi5 Touch Home hangszóró", "state": player.state})
            if path == "/play":
                url = str(body.get("media_url") or body.get("audio_url") or "").strip()
                card = pth_announce.from_request(body)
                if card is not None and not (url and local_url(url, cfg["allowed_hosts"])):
                    pth_announce.send("fail", card)      # hang nem lesz, a szöveg akkor is látsszon
                if not url:
                    return self._send(200, {"status": "error", "message": "Hiányzó media_url mező"})
                if not local_url(url, cfg["allowed_hosts"]):
                    log.warning("Elutasított hangfájl-cím (nem helyi): %s", _safe_log_url(url))
                    return self._send(400, {"status": "error", "message": "Csak helyi hálózati hangfájl-cím fogadható el"})
                vol = body.get("volume")
                record_last_play(self.client_address[0], kind="play")
                player.play(url, int(vol) if isinstance(vol, (int, float)) else None,
                            **({"card": card} if card is not None else {}))
            elif path == "/test":
                wav = make_test_wav()
                record_last_play(self.client_address[0], kind="test")
                player.play(wav, None, raw_volume=True, local_file=True)
            elif path == "/pause":
                player.pause()
            elif path == "/resume":
                player.resume()
            elif path == "/stop":
                player.stop()
            elif path == "/volume":
                vol = body.get("volume")
                if not isinstance(vol, (int, float)) or not 0 <= vol <= 100:
                    return self._send(200, {"status": "error", "message": "Érvénytelen volume (0-100)"})
                player.volume(int(vol))
            elif path == "/listen":
                return self._send(403, {"status": "error", "message": "Forbidden: ezen a hangszórón nincs mikrofon (403)"})
            return self._send(200, {"status": "ok"})

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

    return Handler


class SpeakerHTTPServer(ThreadingHTTPServer):
    """Csak helyi hálózati kliens, legfeljebb MAX_CLIENTS egyidejű kérés (a többit lezárja)."""
    daemon_threads = True
    request_queue_size = MAX_CLIENTS

    def __init__(self, addr, handler, max_clients=MAX_CLIENTS):
        super().__init__(addr, handler)
        self._slots = threading.BoundedSemaphore(max_clients)

    def verify_request(self, request, client_address):
        if client_allowed(client_address[0]):
            return True
        log.warning("Elutasítva (nem helyi hálózat): %s", client_address[0])
        return False

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            log.warning("Túl sok egyidejű kérés, lezárva: %s", client_address[0])
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def _log_exception(exc_type, exc, tb):
    """Váratlan hiba a naplóba (journalctl), ne külső hibajelentőbe."""
    log.error("váratlan hiba", exc_info=(exc_type, exc, tb))


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.excepthook = _log_exception
    threading.excepthook = lambda a: _log_exception(a.exc_type, a.exc_value, a.exc_traceback)
    cfg = load_config()
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        ok, msg = play_test_sample(cfg)
        if ok:
            print(msg)
            sys.exit(0)
        print(msg, file=sys.stderr)
        sys.exit(1)
    watch = StreamWatch()    # induláskor a félbeszakadt bemondásból maradt halkítást is visszaállítja
    watch.start()
    player = Player(cfg)
    server = SpeakerHTTPServer(("0.0.0.0", int(cfg["port"])), make_handler(cfg, player))  # noqa: S104  # LAN hangszóró HTTP szerver, tűzfal védi  # nosec B104
    log.info("Hangszóró fut a :%s porton (%s, hangerő: %d%%, bemondás alatt: %s %d%%)", cfg["port"],
             "Bearer tokennel" if cfg["token"] else "token nélkül",
             cfg["volume"], cfg["duck_mode"], cfg["duck_level"])
    if not cfg["token"]:
        log.warning("A hangszóró API Bearer token nélkül fut – megbízhatatlan helyi hálózaton állíts be tokent!")
    # A serve_forever() a fő szálon fut, ezért a shutdown()-t külön szálról kérjük;
    # utána a Player megvárja, hogy a lehalkítás/megállítás visszaálljon.
    signal.signal(signal.SIGTERM,
                  lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    try:
        server.serve_forever()
    finally:
        player.shutdown()
        watch.stop()
        server.server_close()
        log.info("Hangszóró leállt")


if __name__ == "__main__":
    main()
