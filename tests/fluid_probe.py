#!/usr/bin/env python3
"""Képkocka-sorozat (30–50 ms) mérőszkript Android-indításokhoz és launcher animációkhoz.

Használat a Pi-n:
    XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0 \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
    python3 /tmp/fluid_probe.py --phase before --out /tmp/pth-fluid-before
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time

sys.path.insert(0, "/opt/pi5-touch-home")
import android as pth_android  # noqa: E402
import toplevels as pth_toplevels  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

LAUNCHER_BUS = "io.pi5touchhome.Launcher"
LAUNCHER_OBJ = "/io/pi5touchhome/Launcher"


def bus_activate(action, str_param=None):
    cmd = [
        "busctl", "--user", "call",
        LAUNCHER_BUS, LAUNCHER_OBJ,
        "org.gtk.Actions", "Activate",
        "sava{sv}", action,
    ]
    if str_param is not None:
        cmd += ["1", "s", str(str_param), "0"]
    else:
        cmd += ["0", "0"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    return r.returncode == 0


def go_home():
    bus_activate("home")
    time.sleep(0.55)


def close_all_android():
    for pkg in list(pth_android.get_open_packages()):
        pth_android.close_app(pkg, keep_hidden=True)
    for aid in pth_android.waydroid_window_ids():
        subprocess.run(["wlrctl", "toplevel", "close", aid], capture_output=True, timeout=3)
    time.sleep(0.5)


def frame_stats(img_path, bar_h=44, dock_h=56):
    """Gyors vizuális elemzés egy 1280x720 képről: fejléc-sáv és kliens-terület statisztika."""
    if Image is None:
        return {}
    im = Image.open(img_path).convert("RGB")
    w, h = im.size
    # Felső sáv (fejléc helye: y=4..bar_h-4)
    hdr = im.crop((0, 4, w, min(bar_h - 2, h))).resize((64, 8))
    hpix = list(hdr.get_flattened_data()) if hasattr(hdr, "get_flattened_data") else list(hdr.getdata())
    # Egyszerű szín-egységesség a fejléc sávban (egyszínű fejléc -> alacsony szórás a középső sávon)
    mid_hdr = hpix[16:48]
    hr = [p[0] for p in mid_hdr]
    hg = [p[1] for p in mid_hdr]
    hb = [p[2] for p in mid_hdr]
    hdr_mean = (round(sum(hr) / len(hr), 1), round(sum(hg) / len(hg), 1), round(sum(hb) / len(hb), 1))
    hdr_spread = round(
        (max(hr) - min(hr) + max(hg) - min(hg) + max(hb) - min(hb)) / 3.0, 1
    )

    # Kliens terület (y=bar_h..h-dock_h) -> 64x36 rács
    client = im.crop((0, bar_h, w, max(bar_h + 10, h - dock_h))).resize((64, 36))
    cpix = list(client.get_flattened_data()) if hasattr(client, "get_flattened_data") else list(client.getdata())
    dark_frac = sum(1 for r, g, b in cpix if r < 18 and g < 18 and b < 18) / len(cpix)
    white_frac = sum(1 for r, g, b in cpix if r > 240 and g > 240 and b > 240) / len(cpix)
    # Kliens alsó fele vs felső fele különbség (részleges kirajzolás jelzésére)
    top_half = cpix[: len(cpix) // 2]
    bot_half = cpix[len(cpix) // 2:]
    top_dark = sum(1 for r, g, b in top_half if r < 18 and g < 18 and b < 18) / len(top_half)
    bot_dark = sum(1 for r, g, b in bot_half if r < 18 and g < 18 and b < 18) / len(bot_half)
    return {
        "size": [w, h],
        "hdr_mean": list(hdr_mean),
        "hdr_spread": hdr_spread,
        "client_dark": round(dark_frac, 3),
        "client_white": round(white_frac, 3),
        "top_dark": round(top_dark, 3),
        "bot_dark": round(bot_dark, 3),
    }, cpix


def pixel_diff(a, b):
    if not a or not b or len(a) != len(b):
        return 1.0
    tot = 0
    for (r1, g1, b1), (r2, g2, b2) in zip(a, b, strict=True):
        tot += abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)
    return round(tot / (len(a) * 3 * 255.0), 4)


def capture_sequence(label, out_dir, trigger_fn, duration_s=3.5, interval_ms=40, keep_max=10):
    """30-50 ms-os grim sorozatot rögzít /dev/shm-re, közben trigger_fn-t indít."""
    shm_dir = f"/dev/shm/pth_probe_{label}"
    shutil.rmtree(shm_dir, ignore_errors=True)
    os.makedirs(shm_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)

    # Wayland ablak-figyelő szál
    win_log = []
    stop_ev = threading.Event()
    t0 = time.monotonic()

    def poll_wins():
        while not stop_ev.is_set():
            dt = round((time.monotonic() - t0) * 1000.0, 1)
            try:
                wins = pth_toplevels.list_windows()
                wd = [w for w in wins if pth_toplevels.is_android_app_id(w.get("app_id"))]
                sz = pth_toplevels.query_toplevel_size(app_id_prefix="waydroid", timeout=0.18) if wd else None
                win_log.append({
                    "t_ms": dt,
                    "wd": [
                        {
                            "app_id": w.get("app_id"),
                            "active": bool(w.get("active")),
                            "minimized": bool(w.get("minimized")),
                            "fullscreen": bool(w.get("fullscreen")),
                        }
                        for w in wd
                    ],
                    "size": list(sz) if sz else None,
                })
            except Exception as e:
                win_log.append({"t_ms": dt, "err": str(e)})
            stop_ev.wait(0.06)

    # Képkocka 0: trigger előtt
    f0 = os.path.join(shm_dir, "f_000.ppm")
    subprocess.run(["grim", "-t", "ppm", f0], capture_output=True, timeout=4)
    frames = [(0.0, f0)]

    poller = threading.Thread(target=poll_wins, daemon=True)
    poller.start()

    # Trigger külön szálon, hogy a grim azonnal fusson
    trig_res = {}

    def run_trig():
        t_s = time.monotonic()
        try:
            trig_res["ret"] = trigger_fn()
        except Exception as e:
            trig_res["err"] = str(e)
        trig_res["elapsed_ms"] = round((time.monotonic() - t_s) * 1000.0, 1)

    t0 = time.monotonic()
    trig_t = threading.Thread(target=run_trig, daemon=True)
    trig_t.start()

    idx = 1
    while (time.monotonic() - t0) < duration_s:
        loop_t = time.monotonic()
        dt_ms = round((loop_t - t0) * 1000.0, 1)
        fp = os.path.join(shm_dir, f"f_{idx:03d}.ppm")
        r = subprocess.run(["grim", "-t", "ppm", fp], capture_output=True, timeout=4)
        if r.returncode == 0 and os.path.isfile(fp):
            frames.append((dt_ms, fp))
            idx += 1
        spent = (time.monotonic() - loop_t) * 1000.0
        rem_ms = interval_ms - spent
        if rem_ms > 2:
            time.sleep(rem_ms / 1000.0)

    stop_ev.set()
    poller.join(timeout=1.0)
    trig_t.join(timeout=8.0)

    # Elemzés
    analyzed = []
    prev_pix = None
    first_pix = None
    for i, (dt_ms, fp) in enumerate(frames):
        st, cpix = frame_stats(fp)
        if i == 0:
            first_pix = cpix
        diff_prev = pixel_diff(prev_pix, cpix) if prev_pix is not None else 0.0
        diff_first = pixel_diff(first_pix, cpix) if first_pix is not None else 0.0
        prev_pix = cpix
        analyzed.append({
            "idx": i,
            "t_ms": dt_ms,
            "diff_prev": diff_prev,
            "diff_first": diff_first,
            **st,
        })

    # Kulcs-kockák kiválasztása (0, legnagyobb változások, középső, utolsó)
    key_indices = {0, len(frames) - 1}
    changes = sorted(
        [(a["diff_prev"], a["idx"]) for a in analyzed[1:] if a["diff_prev"] >= 0.025],
        reverse=True,
    )
    for _d, ki in changes[: max(0, keep_max - 2)]:
        key_indices.add(ki)
        if ki - 1 > 0 and len(key_indices) < keep_max:
            key_indices.add(ki - 1)
    # Ha kevés a változás, egyenletesen mintavételezünk
    if len(key_indices) < min(6, len(frames)):
        step = max(1, len(frames) // 6)
        for k in range(0, len(frames), step):
            key_indices.add(k)

    saved_pngs = []
    for ki in sorted(key_indices):
        dt_ms, fp = frames[ki]
        out_name = f"{label}_{ki:03d}_{int(dt_ms):04d}ms.png"
        out_p = os.path.join(out_dir, out_name)
        if Image is not None:
            Image.open(fp).save(out_p, optimize=False)
            saved_pngs.append(out_name)

    shutil.rmtree(shm_dir, ignore_errors=True)
    return {
        "label": label,
        "frame_count": len(frames),
        "avg_step_ms": round(frames[-1][0] / max(1, len(frames) - 1), 1) if len(frames) > 1 else 0.0,
        "trigger": trig_res,
        "frames": analyzed,
        "win_log": win_log,
        "saved_pngs": saved_pngs,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", default="before")
    ap.add_argument("--out", required=True)
    ap.add_argument("--use-launcher-dbus", action="store_true",
                    help="Az appokat a launcher D-Bus akcióján át indítsa (after fázisban)")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    results = {"phase": args.phase, "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "sequences": []}

    def launch_pkg(pkg):
        if args.use_launcher_dbus:
            return bus_activate("launch-android", pkg)
        return pth_android.launch_app(pkg)

    # Tiszta indulás
    close_all_android()
    go_home()

    # 1. YouTube indítás
    print("1/6: YouTube indítása...", flush=True)
    results["sequences"].append(
        capture_sequence("01_youtube", args.out, lambda: launch_pkg("com.google.android.youtube"), duration_s=4.0)
    )
    time.sleep(0.8)

    # 2. Lerakás -> visszahozás (YouTube)
    print("2/6: YouTube lerakás -> visszahozás...", flush=True)
    bus_activate("nav-minimize")
    time.sleep(0.7)
    results["sequences"].append(
        capture_sequence("02_youtube_resume", args.out, lambda: launch_pkg("com.google.android.youtube"), duration_s=2.2)
    )
    time.sleep(0.6)

    # 3. Chrome Android indítás (YouTube marad a háttérben!)
    print("3/6: Chrome Android indítása...", flush=True)
    go_home()
    results["sequences"].append(
        capture_sequence("03_chrome", args.out, lambda: launch_pkg("com.android.chrome"), duration_s=4.0)
    )
    time.sleep(0.8)

    # 4. App-váltás Chrome -> YouTube
    print("4/6: App-váltás Chrome -> YouTube...", flush=True)
    results["sequences"].append(
        capture_sequence("04_switch_yt", args.out, lambda: launch_pkg("com.google.android.youtube"), duration_s=2.8)
    )
    time.sleep(0.8)

    # 5. Teljes képernyő BE majd KI
    print("5/6: Teljes képernyő BE / KI...", flush=True)
    results["sequences"].append(
        capture_sequence(
            "05_fs_enter", args.out,
            lambda: subprocess.run(["python3", "/opt/pi5-touch-home/fullscreen_watch.py", "toggle"], timeout=10).returncode,
            duration_s=2.4,
        )
    )
    time.sleep(0.5)
    results["sequences"].append(
        capture_sequence(
            "05_fs_exit", args.out,
            lambda: subprocess.run(["python3", "/opt/pi5-touch-home/nav.py", "edge-bottom"], timeout=10).returncode,
            duration_s=2.4,
        )
    )
    time.sleep(0.6)

    # 6. Play Áruház indítás
    print("6/6: Play Áruház indítása...", flush=True)
    go_home()
    results["sequences"].append(
        capture_sequence("06_playstore", args.out, lambda: launch_pkg("com.android.vending"), duration_s=4.0)
    )
    time.sleep(0.6)
    go_home()

    mpath = os.path.join(args.out, f"{args.phase}_metrics.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"Kész: {mpath}", flush=True)


if __name__ == "__main__":
    main()
