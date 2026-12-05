#!/usr/bin/env python3
"""Pi5 Touch Home – keyclick memória- és leállítás-mérés homokozóban (root és hang nélkül).

Használat (saját D-Bus munkamenetben, hogy a monitor ne a valódi buszon fusson):
    dbus-run-session -- python3 tests/keyclick-mem.py SRC_DIR [ESEMÉNYEK=2000]

A daemon() bekötését utánozza (SettingsCache + ClickMixer + SinkWatcher +
FeedbackKeyMonitor), a pacat / pactl hamis szkript (semmi nem szól), a gombnyomások
a FeedbackKeyMonitor D-Bus szűrőjén mennek át (valódi Gio.DBusMessage). Kiírja:
RSS induláskor és N esemény után, a latencies_ms hosszát, és hogy a stop() tényleg
leállítja-e a figyelő szálat és a `pactl subscribe` folyamatot. Egy JSON sort ír
`KEYCLICK_MEM:` előtaggal; a régi kóddal is lefut (ELŐTTE mérés).
"""
import json
import os
import sys
import tempfile
import time


def rss_kb():
    with open("/proc/self/status", encoding="utf-8") as f:
        for ln in f:
            if ln.startswith("VmRSS:"):
                return int(ln.split()[1])
    return 0


def children_named(name):
    me = str(os.getpid())
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
                st = f.read()
        except OSError:
            continue
        comm = st[st.index("(") + 1:st.rindex(")")]
        ppid = st[st.rindex(")") + 2:].split()[1]
        if ppid == me and comm == name:
            out.append(int(pid))
    return out


def main():
    src = os.path.abspath(sys.argv[1])
    n_events = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    tmp = tempfile.mkdtemp(prefix="pth-kc-")
    bin_dir = os.path.join(tmp, "bin")
    os.makedirs(bin_dir)
    with open(os.path.join(bin_dir, "pacat"), "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\nexec cat > /dev/null\n")
    with open(os.path.join(bin_dir, "pactl"), "w", encoding="utf-8") as f:
        f.write(
            "#!/bin/sh\n"
            "case \"$1\" in\n"
            "  get-default-sink) echo alsa_output.fake-hdmi ;;\n"
            "  list) printf '1\\talsa_output.fake-hdmi\\tPipeWire\\ts16le\\tRUNNING\\n' ;;\n"
            "  subscribe) exec sleep 3600 ;;\n"
            "esac\n"
        )
    for fn in ("pacat", "pactl"):
        os.chmod(os.path.join(bin_dir, fn), 0o755)
    os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
    os.environ["HOME"] = tmp      # alapértelmezett settings.json (billentyűhang be, 10%)
    sys.path.insert(0, src)

    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    import keyclick
    import keyclick_feedback as kcfb

    sc = keyclick.SettingsCache()
    mixer = keyclick.ClickMixer(keep_open_idle=3.0)
    pressed = [0]

    def on_keypress(_app_id, _event):
        pressed[0] += 1
        enabled, vol = sc.reload()
        if enabled:
            mixer.trigger(vol)

    watcher = keyclick.SinkWatcher(mixer.set_target_sink)
    mon = kcfb.FeedbackKeyMonitor(on_keypress, lambda _v: None)
    mon.start(wait_ready=2.0)
    time.sleep(1.0)
    rss_start = rss_kb()

    def fake_msg(app_id="sm.puri.squeekboard", event="button-pressed"):
        msg = Gio.DBusMessage.new_method_call(
            "org.sigxcpu.Feedback", "/org/sigxcpu/Feedback",
            kcfb.FEEDBACK_IFACE, kcfb.FEEDBACK_MEMBER)
        msg.set_body(GLib.Variant("(ssa{sv}i)", (app_id, event, {}, -1)))
        return msg

    for _i in range(n_events):
        mon._on_monitor_msg(None, fake_msg(), True)
        time.sleep(0.005)
    # idegen app és felengedés nem számít gombnyomásnak
    mon._on_monitor_msg(None, fake_msg("org.example.other"), True)
    mon._on_monitor_msg(None, fake_msg(event="key-released"), True)
    time.sleep(0.6)
    rss_after = rss_kb()
    lat_len = len(mixer.latencies_ms)
    played = mixer.played_count

    pactl_before = len(children_named("sleep"))
    t0 = time.monotonic()
    mon.stop()
    mon_stop_s = time.monotonic() - t0
    mon_alive = bool(mon._thread is not None and mon._thread.is_alive())
    watcher.stop()
    for _i in range(40):
        if not children_named("sleep"):
            break
        time.sleep(0.05)
    pactl_after = len(children_named("sleep"))
    mixer.close()
    mixer_alive = mixer._thread.is_alive()
    pacat_left = len(children_named("cat"))

    res = {
        "events": n_events,
        "pressed": pressed[0],
        "played": played,
        "rss_start_kb": rss_start,
        "rss_after_kb": rss_after,
        "rss_growth_kb": rss_after - rss_start,
        "latencies_len": lat_len,
        "monitor_stop_s": round(mon_stop_s, 3),
        "monitor_thread_alive_after_stop": mon_alive,
        "pactl_subscribe_before_stop": pactl_before,
        "pactl_subscribe_after_stop": pactl_after,
        "mixer_thread_alive_after_close": mixer_alive,
        "pacat_left_after_close": pacat_left,
    }
    for pid in children_named("sleep"):
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    print("KEYCLICK_MEM: " + json.dumps(res), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
