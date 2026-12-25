#!/bin/bash
# A speaker.py (hálózati hangszóró, :8124) homokozós próbája a Pi-n, root NÉLKÜL:
# hamis mpv / playerctl / pactl (nem szól, nem halkít le semmit), saját port és beállítófájl,
# helyi médiaszerver a gép LAN-címén. A futó (éles) hangszóró szolgáltatást nem érinti.
set -u
T=$HOME/.cache/pi5-touch-home-test/speaker
rm -rf "$T"
mkdir -p "$T/bin" "$T/media"

SRC="$(dirname "$0")/src"
[ -f "$SRC/speaker.py" ] || SRC="$(dirname "$0")/../src"
SRC="$(cd "$SRC" && pwd)"

cat > "$T/bin/mpv" <<EOF
#!/bin/sh
printf '%s\n' "\$@" > "$T/mpv-args.tmp"
cat > "$T/mpv-in.tmp"
mv -f "$T/mpv-args.tmp" "$T/mpv-args"
mv -f "$T/mpv-in.tmp" "$T/mpv-in"
EOF
printf '#!/bin/sh\nexit 1\n' > "$T/bin/playerctl"
printf '#!/bin/sh\nexit 1\n' > "$T/bin/pactl"
chmod +x "$T/bin/mpv" "$T/bin/playerctl" "$T/bin/pactl"

LAN_IP="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' | head -n1)"
[ -n "$LAN_IP" ] || { echo "nincs privát LAN IPv4 cím – a teszt nem futtatható"; exit 1; }

export PATH="$T/bin:$PATH"
export PTH_SPEAKER_CONFIG="$T/speaker.json"
export PTH_SPEAKER_LAST="$T/last.json"
export PTH_STREAM_VOLUME_STATE="$T/streams.json"
SPK_PORT=18124

python3 -I - "$SRC" "$T" "$LAN_IP" "$SPK_PORT" <<'PY'
import http.server, ipaddress, json, os, socket, subprocess, sys, threading, time, urllib.request, urllib.error

src, T, lan_ip, spk_port = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
sys.path.insert(0, src)
FAIL = 0


def check(cond, msg):
    global FAIL
    print(("   ✓ " if cond else "   ✗ ") + msg)
    if not cond:
        FAIL = 1


# ---------------- egységtesztek ----------------
print("== local_url / címszűrés ==")
os.environ.pop("XDG_RUNTIME_DIR", None)
import speaker  # noqa: E402

lu = speaker.local_url
check(lu("http://192.168.1.10:8123/api/tts_proxy/a.mp3"), "privát IPv4 elfogadva")
check(lu("http://homeassistant.local:8123/x.mp3"), ".local név elfogadva")
check(lu("http://homeassistant:8123/x.mp3"), "egytagú név elfogadva")
check(lu("https://[fd00::5]/x.mp3"), "ULA IPv6 elfogadva")
for bad in ("http://127.0.0.1/x", "http://127.1.2.3/x", "http://[::1]/x", "http://localhost/x",
            "http://foo.localhost/x", "http://169.254.1.1/x", "http://[fe80::1]/x",
            "http://224.0.0.251/x", "http://239.255.255.250/x", "http://[ff02::1]/x",
            "http://0.0.0.0/x", "http://8.8.8.8/x", "http://example.com/x",
            "http://2130706433/x", "http://0x7f.1/x", "http://[::ffff:127.0.0.1]/x",
            "file:///etc/passwd", "ftp://192.168.1.2/x", "http://192.168.1.2:99999/x"):
    check(not lu(bad), f"elutasítva: {bad}")
check(lu("http://pub.example.com/x", ["pub.example.com"]), "allowed_hosts név elfogadva")

print("== kliens forráscím ==")
for ok in ("192.168.1.5", "10.1.2.3", "127.0.0.1", "169.254.3.3", "100.64.1.1", "fd00::1", "::ffff:192.168.1.7"):
    check(speaker.client_allowed(ok), f"engedett kliens: {ok}")
for bad in ("8.8.8.8", "1.1.1.1", "2001:4860:4860::8888", "::ffff:8.8.8.8"):
    check(not speaker.client_allowed(bad), f"tiltott kliens: {bad}")

print("== hangformátum felismerés ==")
check(speaker.looks_like_audio(b"ID3\x04\x00" + b"\x00" * 20), "MP3 (ID3)")
check(speaker.looks_like_audio(b"\xff\xfb\x90\x00" + b"\x00" * 20), "MP3 keret")
check(speaker.looks_like_audio(b"RIFF\x24\x00\x00\x00WAVEfmt "), "WAV")
check(speaker.looks_like_audio(b"OggS\x00\x02" + b"\x00" * 20), "Ogg")
check(not speaker.looks_like_audio(b"#EXTM3U\nhttp://1.2.3.4/x\n"), "m3u elutasítva")
check(not speaker.looks_like_audio(b"[playlist]\nFile1=http://x\n"), "pls elutasítva")
check(not speaker.looks_like_audio(b"<html><body>"), "HTML elutasítva")

print("== IPC socket helye ==")
ipc = speaker.IPC_PATH
check(ipc is not None and not ipc.startswith("/tmp"), f"nem /tmp: {ipc}")

# ---------------- helyi médiaszerver (LAN IP) ----------------
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes(range(256)) * 40


class Media(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path
        if p == "/a.mp3":
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(MP3)))
            self.end_headers()
            self.wfile.write(MP3)
        elif p.startswith("/r/"):
            tgt = {"ok": "/a.mp3", "lo": f"http://127.0.0.1:{self.server.server_port}/a.mp3",
                   "ext": "http://8.8.8.8/a.mp3", "ll": "http://169.254.1.1/a.mp3",
                   "loop": "/r/loop"}[p[3:]]
            self.send_response(302)
            self.send_header("Location", tgt)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif p == "/list.m3u":
            b = f"#EXTM3U\nhttp://{lan_ip}:{self.server.server_port}/a.mp3\n".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()


media = http.server.ThreadingHTTPServer((lan_ip, 0), Media)
media.daemon_threads = True
mport = media.server_port
threading.Thread(target=media.serve_forever, daemon=True).start()
M = f"http://{lan_ip}:{mport}"


def start_speaker(token=""):
    cfg = {"port": spk_port, "token": token, "duck_mode": "duck", "duck_level": 10,
           "volume": 80, "allowed_hosts": []}
    with open(os.environ["PTH_SPEAKER_CONFIG"], "w") as f:
        json.dump(cfg, f)
    logf = open(os.path.join(T, "speaker.log"), "a")
    p = subprocess.Popen([sys.executable, "-I", os.path.join(src, "speaker.py")],
                         stdout=logf, stderr=logf, env=dict(os.environ))
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", spk_port), 0.2).close()
            return p
        except OSError:
            time.sleep(0.1)
    raise SystemExit("a hangszóró nem indult el")


def req(path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(f"http://127.0.0.1:{spk_port}{path}", data=data,
                               method="POST" if data is not None else "GET")
    r.add_header("Content-Type", "application/json")
    if token is not None:
        r.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def clear_mpv():
    for f in ("mpv-args", "mpv-in"):
        try:
            os.unlink(os.path.join(T, f))
        except FileNotFoundError:
            pass


def wait_play(timeout=6, token=None):
    end = time.time() + timeout
    while time.time() < end:
        if os.path.exists(os.path.join(T, "mpv-in")):
            break
        time.sleep(0.1)
    # várjunk, amíg a lejátszó szál végez
    while time.time() < end and req("/status", token=token)[1].get("state") != "SPEAKER_READY":
        time.sleep(0.1)
    if not os.path.exists(os.path.join(T, "mpv-in")):
        return None, None
    return (open(os.path.join(T, "mpv-args")).read().split("\n"),
            open(os.path.join(T, "mpv-in"), "rb").read())


def no_play(wait=2.0):
    time.sleep(wait)
    return not os.path.exists(os.path.join(T, "mpv-in"))


print("== token nélkül (alapérték: az Otthon rendszer így küld) ==")
sp = start_speaker("")
try:
    st, _ = req("/status")
    check(st == 200, "GET /status token nélkül: 200")
    clear_mpv()
    st, d = req("/play", {"media_url": f"{M}/a.mp3", "volume": 50})
    check(st == 200 and d.get("status") == "ok", "POST /play token nélkül: 200")
    args, data = wait_play()
    check(data == MP3, "a hang csövön, bájtra pontosan eljutott az mpv-hez")
    check(args is not None and "--load-unsafe-playlists=no" in args, "mpv: --load-unsafe-playlists=no")
    check(args is not None and "--ytdl=no" in args, "mpv: --ytdl=no")
    check(args is not None and args[-2:] == ["-", ""] and "--" in args, "mpv: forrás a cső (-), nem az URL")
    check(args is not None and not any(a.startswith("http") for a in args), "az mpv nem kap URL-t")
    check(args is not None and any(a.startswith("--input-ipc-server=") and "/tmp/" not in a for a in args),
          "IPC socket nem /tmp alatt")

    clear_mpv()
    req("/play", {"media_url": f"{M}/r/ok"})
    _a, data = wait_play()
    check(data == MP3, "helyi átirányítás (302 → ugyanaz a gép) lejátszva")

    for name, desc in (("lo", "loopbackra"), ("ext", "internetre"), ("ll", "link-local címre"),
                       ("loop", "végtelen körbe")):
        clear_mpv()
        req("/play", {"media_url": f"{M}/r/{name}"})
        check(no_play(2.5 if name != "loop" else 3), f"átirányítás {desc}: nincs lejátszás")

    clear_mpv()
    req("/play", {"media_url": f"{M}/list.m3u"})
    check(no_play(), "lejátszási lista (m3u): nincs lejátszás")

    for bad in ("http://127.0.0.1:8123/x.mp3", "http://localhost/x.mp3", "http://169.254.0.1/x.mp3",
                "http://224.0.0.251/x.mp3", "http://8.8.8.8/x.mp3"):
        st, _ = req("/play", {"media_url": bad})
        check(st == 400, f"azonnal elutasítva (400): {bad}")

    # túl nagy kérés: 413 (a törzset be sem olvassa)
    s = socket.create_connection(("127.0.0.1", spk_port), 3)
    s.sendall(b"POST /play HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
              b"Content-Length: 1000000\r\n\r\n{")
    resp = s.recv(200)
    s.close()
    check(b" 413 " in resp.split(b"\r\n", 1)[0], "túl nagy kérés (1 MB): 413")

    clear_mpv()
    st, _ = req("/test", {})
    _a, _d = wait_play()
    check(st == 200 and _a is not None and any(x.endswith(".wav") for x in _a), "/test próbahang: helyi WAV fájl")

    print("== időkorlát és egyidejű kérések ==")
    idle = []
    for _ in range(speaker.MAX_CLIENTS):
        c = socket.create_connection(("127.0.0.1", spk_port), 3)
        c.sendall(b"GET /status HTTP/1.1\r\n")   # félbehagyott kérés
        idle.append(c)
    time.sleep(0.5)
    extra = socket.create_connection(("127.0.0.1", spk_port), 3)
    extra.settimeout(3)
    try:
        extra.sendall(b"GET /status HTTP/1.1\r\nHost: x\r\n\r\n")
        got = extra.recv(100)
    except OSError:
        got = b""
    extra.close()
    check(got == b"", f"{speaker.MAX_CLIENTS}+1. egyidejű kérés azonnal lezárva")
    t0 = time.time()
    idle[0].settimeout(speaker.REQUEST_TIMEOUT + 5)
    try:
        idle[0].recv(100)
    except OSError:
        pass
    dt = time.time() - t0
    check(dt <= speaker.REQUEST_TIMEOUT + 2, f"félbehagyott kérés lezárva {dt:.1f} mp után (≤ {speaker.REQUEST_TIMEOUT} + 2)")
    for c in idle:
        c.close()
    time.sleep(0.5)
    st, _ = req("/status")
    check(st == 200, "utána újra kiszolgál")
finally:
    sp.terminate()
    sp.wait(10)

print("== tokennel (a launcherben megadva) ==")
sp = start_speaker("titok-123")
try:
    check(req("/status")[0] == 401, "token nélkül: 401")
    check(req("/status", token="rossz")[0] == 401, "rossz token: 401")
    check(req("/status", token="titok-12")[0] == 401, "részleges token: 401")
    check(req("/status", token="titok-123")[0] == 200, "helyes token: 200")
    clear_mpv()
    check(req("/play", {"media_url": f"{M}/a.mp3"})[0] == 401, "POST /play token nélkül: 401")
    check(no_play(1.5), "token nélkül nincs lejátszás")
    req("/play", {"media_url": f"{M}/a.mp3"}, token="titok-123")
    _a, data = wait_play(token="titok-123")
    check(data == MP3, "helyes tokennel lejátszva")
finally:
    sp.terminate()
    sp.wait(10)

media.shutdown()
print()
print("MINDEN RENDBEN (hangszóró homokozó)" if FAIL == 0 else "VOLT HIBA")
sys.exit(FAIL)
PY
RC=$?
[ "$RC" = 0 ] || { echo "--- speaker.log ---"; tail -n 30 "$T/speaker.log" 2>/dev/null; }
exit "$RC"
