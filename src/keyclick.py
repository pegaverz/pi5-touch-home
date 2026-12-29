#!/usr/bin/env python3
"""Pi5 Touch Home – alacsony késleltetésű billentyűhang a képernyő-billentyűzethez.

1. Valódi gombnyomás-érzékelés (keyclick_feedback.py):
   A squeekboard libfeedback D-Bus hívásait figyeli (TriggerFeedback
   "sm.puri.squeekboard", "button-pressed"), így csak valódi gombnyomásra szól,
   a gombok közötti / melletti üres területre koppintva nem.
2. Aktív hangkimenet követése (BT és HDMI):
   A pacat stream közvetlenül a mindenkori alapértelmezett sinkre nyílik
   (--device=<sink>, media.role=event és stream-restore nélkül), a SinkWatcher
   pedig pactl subscribe-bal figyeli a BT ↔ HDMI váltást és azonnal átállítja
   a nyitott streamet az új kimenetre.
3. Az időzítő dobjai (click_link.py) egy helyi foglalaton kérnek hangot ugyanebből a streamből.
"""
import array
import collections
import json
import math
import os
import signal
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import click_link as pth_click_link  # noqa: E402
import keyclick_feedback as pth_kcfb  # noqa: E402
import settings as pth_settings  # noqa: E402

SAMPLE_RATE = 22050
FRAME_MS = 10
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000   # 220 minta = 10 ms
SILENCE_BYTES = b"\x00" * (FRAME_SAMPLES * 2)
# Egy bemondás alatt lehalkított (akár nullára vett) hangerő ne ragadjon meg: a WirePlumber különben a következő
# megnyitáskor is azt adná vissza, és a kattanás néma maradna
NO_SAVED_VOLUME = "--property=state.restore-props=false"
LATENCY_KEEP = 256   # a késésmérésből legfeljebb ennyi utolsó érték marad (korlátos memória)
KEEP_OPEN_HDMI_S = 1.5
KEEP_OPEN_BT_S = 6.0


def osk_state_path():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "pi5-touch-home", "osk-state.json")


def read_osk_shown(path=None):
    """Tényleges láthatóság az élő osk_proxy állapotfájljából (True/False), vagy None ha nem él."""
    p = path or osk_state_path()
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        pid = int(data.get("pid") or 0)
        if pid <= 0:
            return None
        os.kill(pid, 0)
        return bool(data.get("shown", False))
    except (OSError, ValueError, TypeError):
        return None


def _run(cmd, timeout=5):
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired):
        return 1, "", ""


def is_bt_sink(sink_name):
    low = (sink_name or "").lower()
    return "bluez" in low or "bluetooth" in low


def get_default_sink():
    """Aktív alapértelmezett PipeWire/PulseAudio sink neve (auto_null nélkül)."""
    rc, out, _ = _run(["pactl", "get-default-sink"], 4)
    if rc == 0:
        name = out.strip()
        if name and name != "auto_null":
            return name
    rc2, out2, _ = _run(["pactl", "list", "short", "sinks"], 4)
    if rc2 == 0:
        for ln in out2.splitlines():
            parts = ln.split("\t")
            if len(parts) >= 2 and parts[1].strip() and parts[1].strip() != "auto_null":
                return parts[1].strip()
    return None


def find_sink_by_kind(kind):
    """Sink feloldása: 'hdmi' / 'bt' vagy pontos sink név."""
    if not kind:
        return get_default_sink()
    low = kind.lower()
    if low not in ("hdmi", "bt"):
        return kind
    rc, out, _ = _run(["pactl", "list", "short", "sinks"], 4)
    if rc != 0:
        return None
    fallback_hdmi = None
    for ln in out.splitlines():
        parts = ln.split("\t")
        if len(parts) < 2:
            continue
        name = parts[1].strip()
        if not name or name == "auto_null":
            continue
        if low == "bt" and is_bt_sink(name):
            return name
        if low == "hdmi" and not is_bt_sink(name):
            if "hdmi" in name.lower():
                return name
            if fallback_hdmi is None:
                fallback_hdmi = name
    return fallback_hdmi if low == "hdmi" else None


def build_click_samples():
    """Előre legenerált ~18 ms-os puha kattanás (int16 minta lista, teljes hangerőre)."""
    dur = 0.018
    n = int(SAMPLE_RATE * dur)
    samples = []
    tw = 2.0 * math.pi / SAMPLE_RATE
    for i in range(n):
        t = i / SAMPLE_RATE
        env = (1.0 - math.exp(-t / 0.0007)) * math.exp(-t / 0.0042)
        v = (0.75 * math.sin(tw * 1150.0 * i)
             + 0.35 * math.sin(tw * 2450.0 * i))
        samples.append(v * env * 26000.0)
    return samples


CLICK_SAMPLES = build_click_samples()


def _knock(freq):
    """Egy forgókapcsoló tompa kattanása: mély, gyorsan elhaló kopogás, egy csipetnyi felhanggal."""
    tw, out = 2.0 * math.pi / SAMPLE_RATE, []
    for i in range(int(SAMPLE_RATE * 0.020)):
        t = i / SAMPLE_RATE
        body = math.sin(tw * freq * i) * math.exp(-t / 0.0045)
        edge = 0.30 * math.sin(tw * freq * 2.7 * i) * math.exp(-t / 0.0012)
        out.append((1.0 - math.exp(-t / 0.0005)) * (body + edge) * 26000.0)
    return out


def _notes(*freqs, note_s=0.075, tail_s=0.16):
    """Rövid, lágy hangok egymás után; az utolsó lecseng."""
    tw, step = 2.0 * math.pi / SAMPLE_RATE, int(SAMPLE_RATE * note_s)
    out = [0.0] * (step * (len(freqs) - 1) + int(SAMPLE_RATE * tail_s))
    for k, freq in enumerate(freqs):
        for i in range(len(out) - k * step):
            t = i / SAMPLE_RATE
            env = (1.0 - math.exp(-t / 0.003)) * math.exp(-t / 0.035) * min(1.0, (tail_s - t) / 0.01 if t < tail_s else 0.0)
            out[k * step + i] += env * (math.sin(tw * freq * i) + 0.18 * math.sin(tw * 2 * freq * i)) * 19000.0
    return out


VOICES = {"minute": _knock(760.0), "second": _knock(1080.0), "start": _notes(660.0, 880.0), "stop": _notes(440.0)}


class ClickMixer:
    """Folyamatosan nyitott pacat PCM keverő — nulla folyamatindítás koppintásonként.

    Zárkezelés: a `_lock` csak a rövid állapotváltozásokat védi (aktív kattanások,
    cél-kimenet, nyitva tartás). A pacat folyamatot kizárólag a keverő szál nyitja,
    írja és zárja (`_loop`); a többi szál (D-Bus figyelő, SinkWatcher) csak a
    célt állítja, a szál a következő keretnél vált át. Így nem írhat a szál egy más
    szálon közben bezárt csőbe, és a lassú folyamatzárás nem tartja a zárat."""

    def __init__(self, keep_open_idle=None, forced_sink=None, track_latency=True):
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._active = []          # lista: [minta_index, gain, t0, counted, minták]
        self._want_open = False
        self._last_needed = 0.0
        self._keep_open_idle = keep_open_idle
        self._forced_sink = forced_sink
        self._target_sink = forced_sink or get_default_sink()
        self._proc_sink = None
        self._proc = None
        self._stop = False
        self._track_latency = bool(track_latency)
        self.played_count = 0
        # korlátos: folyamatos futásnál sem nő (a démonban ki is van kapcsolva)
        self.latencies_ms = collections.deque(maxlen=LATENCY_KEEP)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _idle_limit_locked(self):
        limit = getattr(self, "_keep_open_idle", None)
        if limit is not None:
            return float(limit)
        sink = getattr(self, "_forced_sink", None) or getattr(self, "_target_sink", None)
        return KEEP_OPEN_BT_S if is_bt_sink(sink) else KEEP_OPEN_HDMI_S

    def warm(self):
        """Megnyitja a csatornát (pl. billentyűzet megjelenésekor), de tétlenül elpihen."""
        with self._cond:
            self._last_needed = time.monotonic()
            self._cond.notify_all()

    def set_open(self, should_be_open, linger=None):
        """`linger`: záráskor ennyi másodpercig még nyitva marad, hogy az utolsó hang kifusson (0 = azonnal zár)."""
        with self._cond:
            self._want_open = bool(should_be_open)
            if should_be_open:
                self._last_needed = time.monotonic()
            elif linger is not None:
                if linger <= 0.0:
                    self._last_needed = 0.0
                else:
                    self._last_needed = time.monotonic() - ClickMixer._idle_limit_locked(self) + linger
            self._cond.notify_all()

    def set_target_sink(self, sink_name):
        """Új cél-kimenet; a nyitott streamet a keverő szál állítja át (_ensure_proc)."""
        if self._forced_sink:
            return
        with self._cond:
            self._target_sink = sink_name
            self._cond.notify_all()

    def trigger(self, volume_pct=10, t0=None, samples=None):
        gain = max(0.01, min(1.0, float(volume_pct) / 100.0))
        now_t = time.monotonic() if t0 is None else t0
        with self._cond:
            self._last_needed = time.monotonic()
            self._active.append([0, gain, now_t, False, samples or CLICK_SAMPLES])
            self._cond.notify_all()

    def _ensure_proc(self):
        # csak a keverő szál hívja
        with self._lock:
            sink = self._forced_sink or self._target_sink
        if not sink:
            sink = get_default_sink()
            if sink:
                with self._lock:
                    if not self._forced_sink:
                        self._target_sink = sink
        if self._proc is not None and self._proc.poll() is None:
            if sink == self._proc_sink:
                return self._proc
        self._close_proc()
        latency_ms = 20 if is_bt_sink(sink) else 15
        cmd = [
            "pacat", "--playback",
            "--format=s16le",
            f"--rate={SAMPLE_RATE}",
            "--channels=1",
            f"--latency-msec={latency_ms}",
            "--property=state.restore-target=false",
            NO_SAVED_VOLUME,
            "--property=application.name=keyclick",
        ]
        if sink:
            cmd.append(f"--device={sink}")
        env = dict(os.environ, LC_ALL="C", LANG="C")
        try:
            self._proc = subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            self._proc_sink = sink
            return self._proc
        except OSError:
            self._proc = None
            self._proc_sink = None
            return None

    def _close_proc(self):
        p, self._proc = self._proc, None
        self._proc_sink = None
        if p is not None:
            try:
                if p.stdin:
                    p.stdin.close()
            except OSError:
                pass
            try:
                p.terminate()
                p.wait(timeout=1.0)
            except Exception:  # noqa: BLE001
                try:
                    p.kill()
                    p.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass

    def _render_frame(self):
        """Egy 10 ms-os keret polifonikus keverése (a keverés a záron kívül fut)."""
        now_t = time.monotonic()
        with self._lock:
            if not self._active:
                return SILENCE_BYTES
            active, self._active = self._active, []
        buf = array.array("h", [0]) * FRAME_SAMPLES
        still = []
        for item in active:
            pos, gain, t0, counted, samples = item
            n_clk = len(samples)
            if not counted:
                item[3] = True
                self.played_count += 1
                if self._track_latency:
                    self.latencies_ms.append((now_t - t0) * 1000.0)
            take = min(FRAME_SAMPLES, n_clk - pos)
            for i in range(take):
                s = buf[i] + int(samples[pos + i] * gain)
                if s > 32767:
                    s = 32767
                elif s < -32768:
                    s = -32768
                buf[i] = s
            if pos + take < n_clk:
                item[0] = pos + take
                still.append(item)
        with self._lock:
            # a keverés közben érkezett új kattanások a lista végére kerültek
            self._active = still + self._active
        return buf.tobytes()

    def _need_locked(self, now_t):
        return (
            self._want_open
            or bool(self._active)
            or (self._last_needed > 0.0 and (now_t - self._last_needed) < ClickMixer._idle_limit_locked(self))
        )

    def _loop(self):
        next_tick = time.monotonic()
        while True:
            with self._cond:
                if self._stop:
                    break
                need = self._need_locked(time.monotonic())
            if not need:
                if self._proc is not None:
                    self._close_proc()
                with self._cond:
                    while not self._stop and not self._need_locked(time.monotonic()):
                        self._cond.wait()
                    if self._stop:
                        break
                next_tick = time.monotonic()
                continue

            proc = self._ensure_proc()
            if proc is None or proc.stdin is None:
                with self._cond:
                    if not self._stop:
                        self._cond.wait(timeout=0.2)
                next_tick = time.monotonic()
                continue

            chunk = self._render_frame()
            try:
                proc.stdin.write(chunk)
                proc.stdin.flush()
            except (OSError, ValueError):
                # ValueError: lezárt cső (a folyamat közben kilépett)
                self._close_proc()
                with self._cond:
                    if not self._stop:
                        self._cond.wait(timeout=0.1)
                next_tick = time.monotonic()
                continue

            next_tick += FRAME_MS / 1000.0
            sleep_s = next_tick - time.monotonic()
            if sleep_s > 0:
                woke_for_sound = False
                with self._cond:
                    if not self._stop and not self._active and self._need_locked(time.monotonic()):
                        self._cond.wait(timeout=sleep_s)
                        woke_for_sound = bool(self._active)
                if woke_for_sound:
                    next_tick = time.monotonic()
                elif sleep_s > 0:
                    rem = next_tick - time.monotonic()
                    if rem > 0 and self._active:
                        time.sleep(rem)
            elif sleep_s < -0.1:
                next_tick = time.monotonic()

    def close(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        self._thread.join(timeout=2.0)
        if not self._thread.is_alive():
            self._close_proc()   # a szál már nem használja a folyamatot


def stop_subscriber(proc):
    """Egy `pactl subscribe` folyamat leállítása (TERM, majd szükség esetén KILL)."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=1.0)
    except (OSError, subprocess.TimeoutExpired):
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            pass


class SinkWatcher:
    """Figyeli az alapértelmezett hangkimenet váltását (BT ↔ HDMI) pactl subscribe-bal."""

    def __init__(self, on_sink_change):
        self._on_sink_change = on_sink_change
        self._stop_evt = threading.Event()
        self._subscribed_evt = threading.Event()
        self._proc = None
        self._last_sink = get_default_sink()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def is_healthy(self):
        return self._thread.is_alive() and self._subscribed_evt.is_set()

    def stop(self, timeout=2.0):
        """Leállítja a figyelést: a `pactl subscribe` folyamat is kilép."""
        self._stop_evt.set()
        stop_subscriber(self._proc)
        self._thread.join(timeout=timeout)

    def _loop(self):
        env = dict(os.environ, LC_ALL="C", LANG="C")
        while not self._stop_evt.is_set():
            try:
                p = subprocess.Popen(
                    ["pactl", "subscribe"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, env=env,
                )
                self._proc = p
                if self._stop_evt.is_set():   # a stop() az indítás közben jött
                    stop_subscriber(p)
                assert p.stdout is not None  # noqa: S101  # subprocess.PIPE garantálja p.stdout értékét
                self._subscribed_evt.set()
                for raw in p.stdout:
                    if self._stop_evt.is_set():
                        break
                    ln = raw.lower()
                    if " on server " in ln or " on sink " in ln:
                        cur = get_default_sink()
                        if cur and cur != self._last_sink:
                            self._last_sink = cur
                            self._on_sink_change(cur)
                self._subscribed_evt.clear()
                stop_subscriber(p)
                p.stdout.close()
            except OSError:
                self._subscribed_evt.clear()
                self._stop_evt.wait(2.0)
            self._subscribed_evt.clear()
            self._stop_evt.wait(1.0)


def _click_play_cmd(volume_pct, target):
    """A próbakattanás pacat parancsa és PCM adata az adott kimenetre."""
    bt = is_bt_sink(target)
    gain = max(0.01, min(1.0, float(volume_pct) / 100.0))

    # SUSPENDED BT A2DP sink felébredéséhez bevezető csend, hogy ne vágja le a kattanást
    lead_samples = int(SAMPLE_RATE * (0.30 if bt else 0.02))
    tail_samples = int(SAMPLE_RATE * (0.15 if bt else 0.10))
    pcm = (
        b"\x00" * (lead_samples * 2)
        + array.array("h", [max(-32767, min(32767, int(s * gain))) for s in CLICK_SAMPLES]).tobytes()
        + b"\x00" * (tail_samples * 2)
    )
    cmd = [
        "pacat", "--playback", "--format=s16le", f"--rate={SAMPLE_RATE}",
        "--channels=1", f"--latency-msec={20 if bt else 15}",
        "--property=state.restore-target=false",
        NO_SAVED_VOLUME,
        "--property=application.name=keyclick-test",
    ]
    if target:
        cmd.append(f"--device={target}")
    return cmd, pcm


def _play_click_blocking(volume_pct, sink):
    if volume_pct is None:
        cfg = pth_settings.load()
        aud = cfg.get("audio") or {}
        if not aud.get("keyclick_enabled", True):
            return False
        volume_pct = aud.get("keyclick_volume", 10)
    cmd, pcm = _click_play_cmd(volume_pct, sink or get_default_sink())
    env = dict(os.environ, LC_ALL="C", LANG="C")
    p = None
    try:
        p = subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        )
        p.communicate(pcm, timeout=4)
    except subprocess.TimeoutExpired:
        if p is not None:
            try:
                p.kill()
                p.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
    except OSError:
        pass
    return True


def play_click(volume_pct=None, sink=None, wait=False):
    """Egyetlen próbakattanás lejátszása az aktív kimeneten (pl. Hang oldal Próbahang).

    Alapból azonnal visszatér: a beállításolvasás, a `pactl get-default-sink` és a
    lejátszás is háttérszálon fut (a felület fő szála nem vár). wait=True (parancssor,
    --test) esetén megvárja, és kikapcsolt billentyűhangnál False-t ad."""
    if wait:
        return _play_click_blocking(volume_pct, sink)
    threading.Thread(target=_play_click_blocking, args=(volume_pct, sink), daemon=True).start()
    return True


class SettingsCache:
    """settings.json mtime-alapú gyors olvasója."""

    def __init__(self):
        self._lock = threading.Lock()
        self._mtime = -1.0
        self.enabled = True
        self.volume = 10
        self.reload()

    def reload(self):
        p = pth_settings.settings_path()
        try:
            mt = os.path.getmtime(p)
        except OSError:
            mt = 0.0
        with self._lock:
            if mt != self._mtime:
                self._mtime = mt
                cfg = pth_settings.load()
                aud = cfg.get("audio") or {}
                self.enabled = bool(aud.get("keyclick_enabled", True))
                self.volume = int(aud.get("keyclick_volume", 10))
            return self.enabled, self.volume


SINK_FALLBACK_POLL_S = 60.0
SETTINGS_POLL_S = 10.0


class ClickServer:
    """A felület kattanásai: amíg egy lap kapcsolódik, a stream nyitva van, és minden üzenete egy hang."""

    def __init__(self, on_change, on_voice, path=None):
        self._on_change, self._on_voice = on_change, on_voice
        self._lock, self._conns, self._path = threading.Lock(), set(), path or pth_click_link.sock_path()
        self._srv = None

    def start(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            if os.path.exists(self._path):
                os.unlink(self._path)
            self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self._srv.bind(self._path)
            os.chmod(self._path, 0o600)
            self._srv.listen(4)
        except OSError as e:
            print(f"keyclick: a felület hangjai nem érhetők el: {e}", file=sys.stderr)
            return
        threading.Thread(target=self._accept, daemon=True).start()

    def connected(self):
        with self._lock:
            return bool(self._conns)

    def _accept(self):
        while True:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            with self._lock:
                self._conns.add(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            self._on_change()
            while data := conn.recv(64):
                got = pth_click_link.parse(data)
                if got is not None and got[0] in VOICES:
                    self._on_voice(*got)
        except OSError:
            pass
        finally:
            with self._lock:
                self._conns.discard(conn)
            conn.close()
            self._on_change()

    def stop(self):
        with self._lock:
            conns = list(self._conns)
        for s in [self._srv, *conns]:
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()


class KeyclickController:
    """A billentyűhang démon GTK nélküli vezérlője: kikapcsolva minden figyelőt leállít,
    láthatatlan billentyűzetnél azonnal zár, láthatónál csak bemelegít és gépelés szünetében elpihen."""

    def __init__(self, settings_cache, mixer, server, make_watcher, make_monitor,
                 get_sink=get_default_sink):
        self._sc = settings_cache
        self._mixer = mixer
        self._server = server
        self._make_watcher = make_watcher
        self._make_monitor = make_monitor
        self._get_sink = get_sink
        self._lock = threading.Lock()
        self._active = False
        self._osk_vis = False
        self.watcher = None
        self.monitor = None

    def _follow_sink(self):
        sink = self._get_sink()
        if sink:
            self._mixer.set_target_sink(sink)

    def sync_settings(self):
        enabled, _vol = self._sc.reload()
        with self._lock:
            was = self._active
            self._active = bool(enabled)
            if enabled and not was:
                self._follow_sink()
                self.watcher = self._make_watcher(self._mixer.set_target_sink)
                self.monitor = self._make_monitor(self.on_keypress, self.on_osk_visible)
                self.monitor.start()
            elif not enabled and was:
                self._osk_vis = False
                mon, self.monitor = self.monitor, None
                wat, self.watcher = self.watcher, None
                self._mixer.set_open(False, linger=0.0)
                if mon is not None:
                    mon.stop()
                if wat is not None:
                    wat.stop()
            elif not enabled:
                self._mixer.set_open(False, linger=0.0)
        return enabled

    def on_osk_visible(self, vis):
        vis = bool(vis)
        self._osk_vis = vis
        enabled, _vol = self._sc.reload()
        if not enabled:
            self._mixer.set_open(False, linger=0.0)
            return
        if vis:
            self._follow_sink()
            self._mixer.warm()
        elif not self._server.connected():
            self._mixer.set_open(False, linger=0.0)

    def on_link(self):
        enabled, _vol = self._sc.reload()
        if not enabled:
            self._mixer.set_open(False, linger=0.0)
            return
        if self._server.connected():
            self._follow_sink()
            self._mixer.warm()
        elif not self._osk_vis:
            self._mixer.set_open(False, linger=0.3)

    def on_voice(self, voice, gain, t0):
        enabled, vol = self._sc.reload()
        if enabled:
            self._mixer.trigger(vol * gain, t0=t0, samples=VOICES[voice])

    def on_keypress(self, _app_id, _event):
        enabled, vol = self._sc.reload()
        if enabled:
            self._mixer.trigger(vol)

    def stop(self):
        with self._lock:
            self._active = False
            mon, self.monitor = self.monitor, None
            wat, self.watcher = self.watcher, None
        if mon is not None:
            mon.stop()
        if wat is not None:
            wat.stop()
        self._server.stop()
        self._mixer.close()


def daemon():
    sc = SettingsCache()
    mixer = ClickMixer(keep_open_idle=None, track_latency=False)
    ctrl_box = [None]

    server = ClickServer(
        lambda: ctrl_box[0] and ctrl_box[0].on_link(),
        lambda v, g, t0: ctrl_box[0] and ctrl_box[0].on_voice(v, g, t0),
    )
    ctrl = KeyclickController(
        sc, mixer, server,
        make_watcher=SinkWatcher,
        make_monitor=pth_kcfb.FeedbackKeyMonitor,
    )
    ctrl_box[0] = ctrl
    server.start()
    ctrl.sync_settings()

    try:
        if hasattr(pth_kcfb, "run_settings_watch_loop"):
            pth_kcfb.run_settings_watch_loop(pth_settings.settings_path(), ctrl.sync_settings)
        else:
            stop_evt = threading.Event()
            signal.signal(signal.SIGTERM, lambda *_a: stop_evt.set())
            while not stop_evt.wait(SINK_FALLBACK_POLL_S):
                ctrl.sync_settings()
    except KeyboardInterrupt:
        pass
    finally:
        ctrl.stop()


def _read_keyclick_stream_latency():
    """PipeWire/PulseAudio tényleges Buffer Latency és Sink Latency kiolvasása (ms)."""
    rc, out, _ = _run(["pactl", "list", "sink-inputs"], 4)
    if rc != 0:
        return None, None
    blocks = out.split("Sink Input #")
    for blk in blocks[1:]:
        if 'application.name = "keyclick"' not in blk:
            continue
        buf_ms = None
        sink_ms = None
        for raw in blk.splitlines():
            ln = raw.strip()
            if ln.startswith("Buffer Latency:") and "usec" in ln:
                try:
                    buf_ms = int(ln.split(":", 1)[1].strip().split()[0]) / 1000.0
                except ValueError:
                    pass
            elif ln.startswith("Sink Latency:") and "usec" in ln:
                try:
                    sink_ms = int(ln.split(":", 1)[1].strip().split()[0]) / 1000.0
                except ValueError:
                    pass
        return buf_ms, sink_ms
    return None, None


def run_benchmark(count=10, interval_ms=70, volume_pct=20, sink_spec=None):
    """Mérés: 10 gyors valódi D-Bus gombnyomás → 10 kattanás az adott kimeneten."""
    target = find_sink_by_kind(sink_spec) if sink_spec else get_default_sink()
    if not target:
        print(f"Hiba: nem található hangkimenet ({sink_spec or 'default'})")
        return 1

    mixer = ClickMixer(keep_open_idle=1.0, forced_sink=target)
    mixer.set_open(True)
    # Várjuk meg, míg a pacat stream él a cél sinken (BT A2DP felébredés ~0.4-0.5 mp)
    time.sleep(0.55)
    buf_ms, sink_ms = _read_keyclick_stream_latency()

    detected = []
    pending_t0 = []

    def on_keypress(app_id, event):
        t0 = pending_t0.pop(0) if pending_t0 else time.monotonic()
        detected.append((app_id, event))
        mixer.trigger(volume_pct, t0=t0)

    mon = pth_kcfb.FeedbackKeyMonitor(on_keypress)
    mon.start(wait_ready=1.5)

    for _i in range(count):
        pending_t0.append(time.monotonic())
        pth_kcfb.send_test_feedback("sm.puri.squeekboard", "button-pressed")
        time.sleep(interval_ms / 1000.0)

    # Negatív szűrés ellenőrzése: idegen app + key-released nem adhat kattanást
    before_neg = len(detected)
    pth_kcfb.send_test_feedback("org.example.other", "button-pressed")
    pth_kcfb.send_test_feedback("sm.puri.squeekboard", "key-released")
    time.sleep(0.25)
    false_cnt = len(detected) - before_neg

    played = mixer.played_count
    lats = list(mixer.latencies_ms)
    mon.stop()
    mixer.close()

    avg_ms = sum(lats) / len(lats) if lats else 0.0
    max_ms = max(lats) if lats else 0.0
    lat_extra = ""
    if buf_ms is not None or sink_ms is not None:
        b_s = f"{buf_ms:.1f}" if buf_ms is not None else "?"
        s_s = f"{sink_ms:.1f}" if sink_ms is not None else "?"
        lat_extra = f" | PipeWire buffer: {b_s} ms, sink: {s_s} ms"
    print(
        f"Kimenet: {target} | Koppintás: {count} | Érzékelt: {len(detected)}/{count} "
        f"| Kikevert kattanás: {played}/{count} | Fals: {false_cnt} "
        f"| Szoftveres késés átlag: {avg_ms:.1f} ms, max: {max_ms:.1f} ms{lat_extra}"
    )
    return 0 if (len(detected) == count and played == count and false_cnt == 0) else 1


def _parse_cli(argv):
    args = list(argv[1:])
    sink_spec = None
    if "--sink" in args:
        idx = args.index("--sink")
        if idx + 1 < len(args):
            sink_spec = args[idx + 1]
            del args[idx:idx + 2]
    return args, sink_spec


if __name__ == "__main__":
    cli_args, cli_sink = _parse_cli(sys.argv)
    if cli_args and cli_args[0] == "--test":
        vol = int(cli_args[1]) if len(cli_args) > 1 else None
        target = find_sink_by_kind(cli_sink) if cli_sink else None
        sys.exit(0 if play_click(vol, sink=target, wait=True) else 1)
    if cli_args and cli_args[0] == "--bench":
        cnt = int(cli_args[1]) if len(cli_args) > 1 else 10
        sys.exit(run_benchmark(cnt, sink_spec=cli_sink))
    daemon()
