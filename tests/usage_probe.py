#!/usr/bin/env python3
"""Terhelés állapotonként (a Pi-n, a színpadon, ál-HA-val): processzor, memória, ébresztések.

    python3 tests/usage_probe.py [--src MAPPA] [--sec 20] [állapot …]

Folyamatonként az átlagos és a legnagyobb egymásodperces terhelés (100 = egy mag), a memória (PSS), és percre vetítve, mi
ébresztette a felületet: időzítők, képkockák, indított folyamatok, szálak."""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, f"{HERE}/unit"]
from leak_probe import proc  # noqa: E402
from stage import H, Stage, W, wait_for  # noqa: E402

HZ = os.sysconf("SC_CLK_TCK")
PANEL = "app.home_panel."


def busy(pid):
    with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
        v = f.read().rsplit(")", 1)[1].split()
    return int(v[11]) + int(v[12])


def kids(pid):
    out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, timeout=5).stdout.split()
    return [int(p) for p in out]


def wakes(pid):
    """Hányszor tért magához a folyamat bármelyik szála."""
    n = 0
    for tid in os.listdir(f"/proc/{pid}/task"):
        try:
            with open(f"/proc/{pid}/task/{tid}/status", encoding="utf-8", errors="replace") as f:
                n += next(int(ln.split()[1]) for ln in f if ln.startswith("voluntary_ctxt"))
        except (OSError, StopIteration):         # a szál közben véget ért
            continue
    return n


def front(st, on):
    st.sh("wlrctl", "toplevel", "activate" if on else "minimize", "title:Próba")


def video(st, on):
    if not on:
        st.launcher("app.quick_settings.close()")
        st.procs.pop("video").terminate()
        return
    clip = st.run + "/video.mkv"
    st.sh("ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={W}x{H}:rate=30:duration=6", "-c:v", "libx264",
          "-preset", "ultrafast", clip)
    st.spawn("video", ["mpv", "--no-config", "--no-audio", "--loop", "--fullscreen", "--really-quiet", "--wayland-app-id=video", clip])
    time.sleep(3)
    st.launcher("app.quick_settings.open()")


def photos(st, on):
    if not on:
        st.launcher("app.photo_frame.close('próba')")
        return
    from PIL import Image
    folder = os.path.join(st.home, "Könyvtár/Képek/Képkeret")
    os.makedirs(folder, exist_ok=True)
    for i in range(4):
        Image.effect_mandelbrot((1920, 1080), (-2.2 + i * 0.1, -1.2, 1.2, 1.2), 60).convert("RGB").save(f"{folder}/{i}.jpg")
    st.launcher("app.start_photo_frame()")
    if not wait_for(lambda: st.launcher("app.photo_frame.is_open()"), 15):
        raise RuntimeError("a képkeret nem nyílt ki")


STATES = {
    "Kezdőlap, derült": lambda st, on: on and st.tell_ha("state weather.otthon sunny"),
    "Kezdőlap, CPU-grafikon": lambda st, on: st.launcher(f"app.topbar.set_cpu({on})"),
    "Kezdőlap, havazás": lambda st, on: st.tell_ha("state weather.otthon " + ("snowy" if on else "sunny")),
    "Otthon ablak nyitva": lambda st, on: st.launcher(PANEL + ("open()" if on else "close()")),
    "Hőmérséklet lejátszás": lambda st, on: st.launcher(
        f"{PANEL}open(); {PANEL}_pick_room(L.sys.modules['home_panel'].TEMPS)" if on else PANEL + "close()"),
    "App mögött": front,
    "App mögött, CPU-grafikon": lambda st, on: (st.launcher(f"app.topbar.set_cpu({on})"), front(st, on)),
    "Képkeret": photos,
    "Videó, Gyorsbeállítások": video,
}

# amit mérés közben másodpercenként újra kell indítani: a lejátszás pár másodperc alatt a végére ér
KEEP = {"Hőmérséklet lejátszás": f"{PANEL}temps.playing or {PANEL}temps.toggle_play()"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=f"{HERE}/../src")
    ap.add_argument("--sec", type=float, default=20)
    ap.add_argument("states", nargs="*")
    a = ap.parse_args()
    if not os.environ.get("PTH_PROBE"):
        return subprocess.call([sys.executable, f"{HERE}/probe.py", "--limit", "400", "--", sys.executable, *sys.argv])
    with Stage(a.src, settings={"display": {"theme": "light", "accent": "mono"}}, env={"PTH_STAGE_METER": "1"}) as st:
        st.start_ha("--house", "temps", "--weather", '[{"state": "sunny"}]')
        st.start_launcher()
        st.start_osk()
        st.start_field()
        st.env.pop("PTH_TEST")
        st.launcher("L.pth_weather.fetch_open_meteo = lambda *a, **k: None; L.os.environ.pop('PTH_TEST'); app._start_toplevel_monitor()")
        wait_for(lambda: st.launcher("app.home_panel is not None and app.ha.snapshot['status']") == "connected", 15)
        front(st, False)
        time.sleep(8)
        osk = st.procs["osk"].pid
        for name in a.states or STATES:
            STATES[name](st, True)
            time.sleep(4)
            pids = {"felület": [st.procs["launcher"].pid], "labwc": [int(st.env["LABWC_PID"])], "sáv": [st.procs["waybar"].pid],
                    "billentyűzet": [osk, *kids(osk)]}
            st.launcher("meter.take() and None")
            woke = {k: sum(map(wakes, v)) for k, v in pids.items()}
            begin = last = {k: sum(map(busy, v)) for k, v in pids.items()}
            t0, top = time.monotonic(), dict.fromkeys(pids, 0)
            while time.monotonic() - t0 < a.sec:
                if name in KEEP:
                    st.launcher(KEEP[name])
                time.sleep(1)
                now = {k: sum(map(busy, v)) for k, v in pids.items()}
                top = {k: max(top[k], now[k] - last[k]) for k in now}
                last = now
            sec = time.monotonic() - t0
            woke = {k: sum(map(wakes, v)) - woke[k] for k, v in pids.items()}
            fired = st.launcher("meter.take()")
            print(f"== {name}")
            for k, v in pids.items():
                print(f"  {k:13} {(last[k] - begin[k]) * 100 / HZ / sec:6.1f} %  csúcs {top[k] * 100 / HZ:5.0f} %  "
                      f"{sum(proc(p)['pss'] for p in v):6.1f} MB  {woke[k] * 60 / sec:7.0f} ébredés/perc")
            print("  percenként: " + "; ".join(f"{n * 60 / sec:.0f}× {what}" for what, n in fired.items()), flush=True)
            STATES[name](st, False)
            time.sleep(2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
