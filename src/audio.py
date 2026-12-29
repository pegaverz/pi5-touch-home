#!/usr/bin/env python3
"""Pi5 Touch Home – Hangkimenet kezelés (Bluetooth / HDMI) és élő PipeWire figyelő.

- Felismeri a PipeWire/PulseAudio sinkeket (bluez_output.* és HDMI/ALSA) és a
  csatlakoztatott Bluetooth eszközöket.
- Váltáskor az alapértelmezett sinket (pactl + wpctl) ÉS minden aktív streamet
  (YouTube, Android, bemondás, időzítő, billentyűhang) azonnal átmozgat.
- Új hangfolyamnál visszaállítja, ami egy bemondás után halk maradt (stream_volume.py).
- pactl subscribe figyelő: BT csatlakozáskor (ha bt_auto_switch be van kapcsolva)
  automatikusan BT-re vált; BT lekapcsolásakor visszavált HDMI-re; élőben frissíti
  a Hang oldalt.
"""
import os
import subprocess
import threading
import time

import stream_volume as pth_stream_volume


def _run(cmd, timeout=8):
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def _wpctl_id_for_sink(sink_name):
    """Megkeresi egy pactl sink névhez tartozó PipeWire/wpctl node ID-t (pw-dump/wpctl)."""
    # pactl list sinks-ből kiolvasható az object.id tulajdonság!
    rc, out, _ = _run(["pactl", "list", "sinks"], 6)
    if rc != 0:
        return None
    cur_name = None
    for raw in out.splitlines():
        ln = raw.strip()
        if ln.startswith("Name:"):
            cur_name = ln.split(":", 1)[1].strip()
        elif cur_name == sink_name and ln.startswith("object.id ="):
            val = ln.split("=", 1)[1].strip().strip('"')
            if val.isdigit():
                return val
    return None


# Bluetooth hangprofil-UUID-k (A2DP Sink, Audio Source/Distribution, Headset, Handsfree)
_BT_AUDIO_UUIDS = ("0000110b", "00001108", "0000111e", "0000110d", "audio sink", "handsfree", "headset")


def is_bt_audio_info(info_text):
    """Igaz, ha a `bluetoothctl info <mac>` kimenete hangeszközt (hangszóró, fejhallgató) ír le.
    Billentyűzet, egér és egyéb nem hangeszközök kimaradnak."""
    low = str(info_text or "").lower()
    if not low:
        return False
    for line in low.splitlines():
        st = line.strip()
        if st.startswith("icon:"):
            val = st.split(":", 1)[1].strip()
            if val.startswith("audio-"):
                return True
        if st.startswith("uuid:") and any(tok in st for tok in _BT_AUDIO_UUIDS):
            return True
    return False


def mac_in_sink(mac, sink_name):
    """Igaz, ha a megadott MAC-címhez tartozik az adott `bluez_output.*` sink név."""
    clean = str(mac or "").strip().upper().replace(":", "_")
    if not clean or not sink_name:
        return False
    return clean in str(sink_name).upper()


def _parse_bt_devices(out):
    res = []
    for ln in (out or "").splitlines():
        p = ln.split(" ", 2)
        if len(p) == 3 and p[0] == "Device":
            res.append((p[1].strip().upper(), p[2].strip()))
    return res


def connected_bt_devices():
    """Csatlakoztatott Bluetooth eszközök: [(mac, name)]."""
    rc, out, _ = _run(["bluetoothctl", "devices", "Connected"], 6)
    if rc != 0:
        return []
    return _parse_bt_devices(out)


def list_bt_audio_devices():
    """Párosított Bluetooth hangeszközök (a nem csatlakozók is): [{'mac', 'name', 'connected'}]."""
    rc, out, _ = _run(["bluetoothctl", "devices", "Paired"], 6)
    if rc != 0:
        rc, out, _ = _run(["bluetoothctl", "paired-devices"], 6)
    if rc != 0:
        return []
    res = []
    for mac, name in _parse_bt_devices(out):
        rc_i, info, _ = _run(["bluetoothctl", "info", mac], 4)
        if rc_i != 0 or not is_bt_audio_info(info):
            continue
        connected = any(ln.strip().lower() == "connected: yes" for ln in info.splitlines())
        res.append({"mac": mac, "name": name or mac, "connected": connected})
    res.sort(key=lambda d: (not d["connected"], d["name"].lower()))
    return res


def get_output_choices(state=None, bt_devices=None):
    """A gyorspanel Hang lapjához: HDMI + párosított BT hangeszközök és a jelenleg aktív kimenet."""
    st = state if state is not None else get_audio_state()
    bt_sink = st.get("bt_sink") or ""
    active_kind = st.get("active_kind")
    active_mac = st.get("bt_mac") or ""
    devs = list_bt_audio_devices() if bt_devices is None else list(bt_devices)
    out = []
    for d in devs:
        mac = str(d.get("mac") or "").upper()
        is_active = active_kind == "bt" and (
            mac_in_sink(mac, bt_sink) or (not bt_sink and mac and mac == active_mac)
        )
        out.append({
            "mac": mac,
            "name": str(d.get("name") or mac),
            "connected": bool(d.get("connected")),
            "active": is_active,
        })
    return {
        "state": st,
        "active_kind": active_kind,
        "hdmi_sink": st.get("hdmi_sink"),
        "bt_devices": out,
    }


def get_audio_state():
    """Aktuális hangkimenet állapot lekérdezése (blokkoló, háttérszálról hívandó).

    Visszaadott dict:
      default_sink: str
      active_kind: "bt" | "hdmi" | None
      bt_sink: str | None
      hdmi_sink: str | None
      bt_connected: bool
      bt_mac: str
      bt_name: str
      sinks: list[dict]
    """
    rc1, out1, _ = _run(["pactl", "list", "short", "sinks"], 5)
    rc2, def_out, _ = _run(["pactl", "get-default-sink"], 5)
    default_sink = def_out.strip() if rc2 == 0 else ""

    sinks = []
    bt_sink = None
    hdmi_sink = None
    if rc1 == 0:
        for ln in out1.splitlines():
            parts = ln.split("\t")
            if len(parts) < 2:
                continue
            name = parts[1].strip()
            if not name or name == "auto_null":
                continue
            low = name.lower()
            if "bluez" in low or "bluetooth" in low:
                kind = "bt"
                if bt_sink is None:
                    bt_sink = name
            else:
                kind = "hdmi"
                if hdmi_sink is None or ("hdmi" in low and "hdmi" not in (hdmi_sink or "").lower()):
                    hdmi_sink = name
            sinks.append({"name": name, "kind": kind, "active": name == default_sink})

    bt_devs = connected_bt_devices()
    bt_mac = bt_devs[0][0] if bt_devs else ""
    bt_name = bt_devs[0][1] if bt_devs else ""
    bt_connected = bool(bt_sink or bt_devs)

    if default_sink and bt_sink and default_sink == bt_sink:
        active_kind = "bt"
    elif default_sink and ("bluez" in default_sink.lower() or "bluetooth" in default_sink.lower()):
        active_kind = "bt"
    elif default_sink and (hdmi_sink == default_sink or "alsa_output" in default_sink.lower() or "hdmi" in default_sink.lower()):
        active_kind = "hdmi"
    elif bt_sink and not hdmi_sink:
        active_kind = "bt"
    elif hdmi_sink:
        active_kind = "hdmi"
    else:
        active_kind = None

    return {
        "default_sink": default_sink,
        "active_kind": active_kind,
        "bt_sink": bt_sink,
        "hdmi_sink": hdmi_sink,
        "bt_connected": bt_connected,
        "bt_mac": bt_mac,
        "bt_name": bt_name,
        "sinks": sinks,
    }


def active_output_label(state):
    """Emberileg olvasható aktuális hangkimenet-név a gyorspanelhez / összefoglalóhoz."""
    st = state or {}
    kind = st.get("active_kind")
    if kind == "bt":
        name = str(st.get("bt_name") or "").strip()
        return name or "Bluetooth hangszóró"
    if kind == "hdmi":
        return "Kijelző (HDMI)"
    return ""


def _move_all_inputs(target_sink):
    """Minden jelenleg futó hangstream átmozgatása a cél sinkre."""
    rc, out, _ = _run(["pactl", "list", "short", "sink-inputs"], 5)
    moved = 0
    if rc == 0:
        for ln in out.splitlines():
            p = ln.split("\t")
            if p and p[0].strip().isdigit():
                r_m, _, _ = _run(["pactl", "move-sink-input", p[0].strip(), target_sink], 5)
                if r_m == 0:
                    moved += 1
    return moved


def switch_output(kind, bt_mac=None):
    """Hangkimenet váltás ('bt' vagy 'hdmi').

    Beállítja a default sinket (pactl + wpctl) ÉS átmozgat minden aktív streamet.
    Ha kind=='bt' és a bluez sink még nincs felépítve, megpróbálja feléleszteni az A2DP
    profilt bluetoothctl connect-tel.
    Visszaadja: (ok: bool, msg: str, state: dict).
    """
    st = get_audio_state()
    target = st["bt_sink"] if kind == "bt" else st["hdmi_sink"]
    want_mac = str(bt_mac or "").strip().upper()

    if kind == "bt" and (not target or (want_mac and not mac_in_sink(want_mac, target))):
        mac = want_mac or st["bt_mac"]
        target = None
        if mac:
            _run(["bluetoothctl", "connect", mac], 15)
            for _ in range(8):
                time.sleep(0.5)
                st = get_audio_state()
                for s in st.get("sinks") or ():
                    if s.get("kind") == "bt" and mac_in_sink(mac, s.get("name")):
                        target = s.get("name")
                        break
                if target:
                    break
                if not want_mac and st["bt_sink"]:
                    target = st["bt_sink"]
                    break
        if not target:
            return False, "A Bluetooth hangszóró hangprofilja nem elérhető – csatlakoztasd újra", st

    if not target:
        return False, "Nem található HDMI hangkimenet", st

    # 1. Alapértelmezett sink beállítása PulseAudio-compat (pactl) ÉS PipeWire (wpctl) szinten is
    rc_p, _, err_p = _run(["pactl", "set-default-sink", target], 5)
    wp_id = _wpctl_id_for_sink(target)
    if wp_id:
        _run(["wpctl", "set-default", wp_id], 5)

    # 2. Minden aktív stream azonnali átmozgatása (+ rövid ismétlés, ha valami újranyílik)
    _move_all_inputs(target)
    time.sleep(0.2)
    _move_all_inputs(target)

    # 3. Ellenőrzés
    new_st = get_audio_state()
    if rc_p != 0:
        return False, f"Váltás sikertelen: {err_p.strip()}", new_st
    label = (f"Bluetooth ({new_st['bt_name']})" if kind == "bt" and new_st["bt_name"]
             else ("Bluetooth" if kind == "bt" else "Kijelző (HDMI)"))
    return True, f"Hangkimenet átváltva: {label}", new_st


def _stop_proc(proc):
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


class AudioMonitor:
    """Háttérben futó pactl subscribe figyelő:

    - BT sink megjelenésekor (ha bt_auto_switch be van kapcsolva): automatikusan BT-re vált.
    - BT sink eltűnésekor: automatikusan visszavált HDMI-re.
    - Sink/server változáskor meghívja az on_change callbacket (UI élő frissítés).
    - Induláskor és új hangfolyam megjelenésekor visszaállítja a bemondás után halk maradt hangokat.
    """

    def __init__(self, get_auto_switch, on_change=None, debounce_s=0.25, max_wait_s=1.0):
        self._get_auto_switch = get_auto_switch
        self._on_change = on_change
        self._debounce_s = max(0.01, float(debounce_s))
        self._max_wait_s = max(self._debounce_s, float(max_wait_s))
        self._stop_evt = threading.Event()
        self._proc = None
        self._known_bt_sinks = set()
        self._lock = threading.Lock()
        self._debounce_cond = threading.Condition()
        self._dirty_at = None
        self._first_dirty = None
        self._due = set()            # az esedékes ellenőrzések
        self._last_notify = 0.0
        self._check_thread = threading.Thread(target=self._debounce_loop, daemon=True)
        self._check_thread.start()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self, timeout=2.0):
        """Leállítja a figyelést: a `pactl subscribe` folyamat és a munkaszálak is kilépnek."""
        self._stop_evt.set()
        with self._debounce_cond:
            self._debounce_cond.notify_all()
        _stop_proc(self._proc)
        half = max(0.1, float(timeout) / 2.0)
        self._thread.join(timeout=half)
        self._check_thread.join(timeout=half)

    def restore_streams(self):
        """A bemondás után halk maradt hangok visszaállítása a háttérszálon."""
        self._schedule(pth_stream_volume.restore)

    def _schedule(self, check):
        """Összevonja a gyorsan egymás után érkező pactl eseményeket egyetlen lekérdezéssé."""
        now_t = time.monotonic()
        with self._debounce_cond:
            self._due.add(check)
            if self._first_dirty is None:
                self._first_dirty = now_t
            self._dirty_at = now_t + self._debounce_s
            self._debounce_cond.notify()

    def _debounce_loop(self):
        while True:
            with self._debounce_cond:
                while not self._stop_evt.is_set() and self._dirty_at is None:
                    self._debounce_cond.wait()
                if self._stop_evt.is_set():
                    break
                while not self._stop_evt.is_set() and self._dirty_at is not None:
                    deadline = min(self._dirty_at, self._first_dirty + self._max_wait_s)
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._debounce_cond.wait(timeout=rem)
                if self._stop_evt.is_set():
                    break
                self._dirty_at = None
                self._first_dirty = None
                due, self._due = self._due, set()
            for check in due:
                try:
                    check()
                except Exception:  # noqa: BLE001
                    pass

    def _notify(self):
        if self._on_change:
            now_t = time.monotonic()
            if now_t - self._last_notify >= 0.25:
                self._last_notify = now_t
                self._on_change()

    def _check_transitions(self):
        st = get_audio_state()
        cur_bt = {s["name"] for s in st["sinks"] if s["kind"] == "bt"}
        with self._lock:
            prev_bt = set(self._known_bt_sinks)
            self._known_bt_sinks = cur_bt

        # Új BT hangszóró jelent meg
        if cur_bt - prev_bt and self._get_auto_switch():
            switch_output("bt")
        # BT hangszóró lekapcsolt, és eddig volt BT (vagy default BT volt)
        elif prev_bt and not cur_bt and st["hdmi_sink"]:
            switch_output("hdmi")
        self._notify()

    def _run_loop(self):
        # Kezdeti állapot felvétele
        st0 = get_audio_state()
        with self._lock:
            self._known_bt_sinks = {s["name"] for s in st0["sinks"] if s["kind"] == "bt"}

        attempts = 0
        while not self._stop_evt.is_set():
            try:
                p = subprocess.Popen(
                    ["pactl", "subscribe"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, env=dict(os.environ, LC_ALL="C", LANG="C"),
                )
                self._proc = p
                if self._stop_evt.is_set():   # a stop() az indítás közben jött
                    _stop_proc(p)
                self.restore_streams()        # ami a feliratkozásig indult vagy halk maradt
                if attempts > 0:
                    # Újrakapcsolódás után egyszer lekérdezi az állapotot és frissíti a felületet
                    self._schedule(self._check_transitions)
                attempts += 1
                assert p.stdout is not None  # noqa: S101  # subprocess.PIPE garantálja p.stdout értékét
                for raw in p.stdout:
                    if self._stop_evt.is_set():
                        break
                    ln = raw.lower()
                    if " on sink " in ln or " on server " in ln or " on card " in ln:
                        self._schedule(self._check_transitions)
                    elif "'new' on sink-input " in ln:
                        self.restore_streams()
                _stop_proc(p)
                p.stdout.close()
            except OSError:
                self._stop_evt.wait(5)
            self._stop_evt.wait(2)
