#!/usr/bin/env python3
"""Pi5 Touch Home: hálózati hangszóró szolgáltatás (HTTP :8124).

Alapból kikapcsolva (settings.json: speaker.enabled = false). Bekapcsolva
helyi hálózati TTS / hangfájl lejátszást fogad:

  GET  /status   {"status":"ok","state":"SPEAKER_READY" | "STATE_PLAYING_TTS" | "STATE_PAUSED"}
  POST /play     {"media_url": "...", "volume": 80, "expect_reply": false}
  POST /pause, /resume, /stop
  POST /volume   {"volume": 60}
  POST /listen   -> 403 (nincs mikrofon)

Token alapból nincs. Ha a beállításban megadsz egyet, minden kéréshez
"Authorization: Bearer <token>" kell (különben 401).

Bemondás alatt a többi hang (YouTube, rádió...) a beállítás szerint:
  "pause": a lejátszók (MPRIS: Chromium, mpv...) megállnak, utána folytatják;
           ha nincs megállítható lejátszó, a többi hang lehalkul.
  "duck":  minden más hang a duck_level százalékára halkul, utána visszaáll.

Hangfájlt csak helyi címről fogad (privát IP, .local/.lan vagy egytagú név). Ha más néven
érkezik a cím, azt az "allowed_hosts" listába kell írni.

Beállítás: ~/.config/pi5-touch-home/speaker.json
  {"port": 8124, "token": "", "duck_mode": "pause", "duck_level": 10, "volume": 80, "allowed_hosts": []}
Napló: journalctl --user -u pi5-touch-home-speaker -f
Próbahang parancssorból (Home Assistant nélkül, a kiválasztott kimeneten, lehalkítással):
  python3 /opt/pi5-touch-home/speaker.py --test
"""
import array
import datetime
import ipaddress
import json
import logging
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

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
}
IPC_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "pi5-touch-home-tts.sock")
MAX_BODY = 64 * 1024
# Egy bemondás legfeljebb ennyi ideig szólhat: egy beragadt (pl. el nem záródó
# hálózati) lejátszás se tartsa a többi hangot a végtelenségig lehalkítva.
MAX_PLAY_SECONDS = 300

log = logging.getLogger("speaker")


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
            cfg.update(json.load(f))
    except FileNotFoundError:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(DEFAULTS, f, indent=2)
                f.write("\n")
            os.chmod(p, 0o600)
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
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(buf.tobytes())
    os.replace(tmp, path)
    return path


def sh(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, LC_ALL="C"))
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def local_url(url, extra_hosts=()):
    """Csak a helyi hálózatról (privát IP vagy .local/.lan név) fogadunk hangfájl-címet."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    host = parts.hostname.lower()
    if host in extra_hosts:
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private and not ip.is_link_local
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home.arpa", ".internal"))


# ---------------- a többi hang kezelése bemondás alatt ----------------
class Ducker:
    def __init__(self, mode, level):
        self.mode, self.level = mode, level
        self.paused = []   # MPRIS lejátszók, amiket mi állítottunk meg
        self.ducked = {}   # sink-input index -> eredeti hangerő (%)

    def start(self):
        if self.mode == "pause":
            _rc, out = sh(["playerctl", "-l"])
            for player in out.split():
                rc, st = sh(["playerctl", "-p", player, "status"])
                if rc == 0 and st.strip() == "Playing":
                    if sh(["playerctl", "-p", player, "pause"])[0] == 0:
                        self.paused.append(player)
            if self.paused:
                log.info("Megállítva bemondás idejére: %s", ", ".join(self.paused))
                return
        self._duck()

    def _duck(self):
        rc, out = sh(["pactl", "-f", "json", "list", "sink-inputs"])
        if rc != 0:
            return
        try:
            streams = json.loads(out or "[]")
        except ValueError:
            return
        for s in streams:
            try:
                props = s.get("properties") or {}
                if props.get("application.name") == "pi5-touch-home-speaker":
                    continue
                idx = s["index"]
                vols = [int(str(ch["value_percent"]).rstrip("%")) for ch in s["volume"].values()]
            except (KeyError, ValueError, AttributeError):
                continue
            orig = max(vols) if vols else 100
            new = max(0, round(orig * self.level / 100))
            if sh(["pactl", "set-sink-input-volume", str(idx), f"{new}%"])[0] == 0:
                self.ducked[idx] = orig
        if self.ducked:
            log.info("Lehalkítva %d hang (%d%%-ra)", len(self.ducked), self.level)

    def stop(self):
        for idx, orig in self.ducked.items():
            sh(["pactl", "set-sink-input-volume", str(idx), f"{orig}%"])
        for player in self.paused:
            sh(["playerctl", "-p", player, "play"])
        self.ducked, self.paused = {}, []


# ---------------- lejátszás (mpv) ----------------
class Player:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.proc = None
        self.state = "SPEAKER_READY"
        self.gen = 0
        self.threads = set()   # futó lejátszó szálak (leállításkor megvárjuk őket)

    def _effective_volume(self, volume, raw=False):
        base = max(5, min(100, int(self.cfg.get("volume", 80))))
        if raw or volume is None:
            return base
        req = max(0, min(100, int(volume)))
        return max(0, min(100, round(req * base / 100)))

    def play(self, url, volume, raw_volume=False):
        with self.lock:
            self._kill()
            self.gen += 1
            gen = self.gen
            self.state = "STATE_PLAYING_TTS"
            t = threading.Thread(target=self._run, args=(gen, url, volume, raw_volume), daemon=True)
            self.threads.add(t)
            t.start()

    def _run(self, gen, url, volume, raw_volume=False):
        ducker = Ducker(self.cfg["duck_mode"], self.cfg["duck_level"])
        ducker.start()
        try:
            try:
                os.unlink(IPC_PATH)
            except FileNotFoundError:
                pass
            eff_vol = self._effective_volume(volume, raw=raw_volume)
            cmd = ["mpv", "--no-video", "--no-terminal", "--really-quiet",
                   "--audio-client-name=pi5-touch-home-speaker",
                   f"--input-ipc-server={IPC_PATH}",
                   f"--volume={eff_vol}", url]
            with self.lock:
                if gen != self.gen:
                    return
                self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                proc = self.proc
            log.info("Bemondás: %s (hangerő %s%%)", url, eff_vol)
            try:
                _out, err = proc.communicate(timeout=MAX_PLAY_SECONDS)
            except subprocess.TimeoutExpired:
                log.warning("A bemondás túllépte a %d mp-et, leállítva", MAX_PLAY_SECONDS)
                proc.kill()
                proc.communicate()
            else:
                if proc.returncode not in (0, -signal.SIGTERM):
                    log.warning("mpv hiba (%s): %s", proc.returncode, (err or b"").decode(errors="replace")[-300:])
        except OSError as e:
            log.error("Nem indult a lejátszás: %s", e)
        finally:
            ducker.stop()
            with self.lock:
                self.threads.discard(threading.current_thread())
                if gen == self.gen:
                    self.proc = None
                    self.state = "SPEAKER_READY"

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def _ipc(self, command):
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
        with self.lock:
            self.gen += 1
            self._kill()
            self.state = "SPEAKER_READY"

    def volume(self, vol):
        self._ipc(["set_property", "volume", vol])

    def shutdown(self, timeout=15):
        """Leállításkor: a lejátszás vége, és megvárjuk, hogy a lejátszó szálak
        visszaállítsák a lehalkított/megállított hangokat (Ducker.stop)."""
        self.stop()
        deadline = time.monotonic() + timeout
        with self.lock:
            threads = list(self.threads)
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))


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
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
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
            if not cfg["token"]:
                return True
            auth = self.headers.get("Authorization", "")
            return auth[:7].lower() == "bearer " and auth[7:].strip() == cfg["token"]

        def _body(self):
            try:
                n = min(int(self.headers.get("Content-Length") or 0), MAX_BODY)
                raw = self.rfile.read(n) if n > 0 else b""
                data = json.loads(raw.decode("utf-8")) if raw.strip().startswith(b"{") else {}
                return data if isinstance(data, dict) else {}
            except (ValueError, UnicodeDecodeError):
                return {}

        def _handle(self, method):
            path = self.path.split("?", 1)[0].lower()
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
                if not url:
                    return self._send(200, {"status": "error", "message": "Hiányzó media_url mező"})
                if not local_url(url, cfg["allowed_hosts"]):
                    log.warning("Elutasított hangfájl-cím (nem helyi): %s", url)
                    return self._send(400, {"status": "error", "message": "Csak helyi hálózati hangfájl-cím fogadható el"})
                vol = body.get("volume")
                record_last_play(self.client_address[0], kind="play")
                player.play(url, int(vol) if isinstance(vol, (int, float)) else None)
            elif path == "/test":
                wav = make_test_wav()
                record_last_play(self.client_address[0], kind="test")
                player.play(wav, None, raw_volume=True)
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


def _log_exception(exc_type, exc, tb):
    """Váratlan hiba a naplóba (journalctl), ne az Ubuntu hibajelentőjébe (apport)."""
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
    player = Player(cfg)
    server = ThreadingHTTPServer(("0.0.0.0", int(cfg["port"])), make_handler(cfg, player))
    server.daemon_threads = True
    log.info("Hangszóró fut a :%s porton (%s, hangerő: %d%%, bemondás alatt: %s %d%%)", cfg["port"],
             "Bearer tokennel" if cfg["token"] else "token nélkül",
             cfg["volume"], cfg["duck_mode"], cfg["duck_level"])
    # A serve_forever() a fő szálon fut, ezért a shutdown()-t külön szálról kérjük;
    # utána a Player megvárja, hogy a lehalkítás/megállítás visszaálljon.
    signal.signal(signal.SIGTERM,
                  lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    try:
        server.serve_forever()
    finally:
        player.shutdown()
        server.server_close()
        log.info("Hangszóró leállt")


if __name__ == "__main__":
    main()
