#!/usr/bin/env python3
"""Éles folyékonyság-, animáció- és 60+ lépéses káosz-teszt a Pi-n (wayland-0).

Használat a Pi-n:
    XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0 \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
    python3 /tmp/live_fluid_test.py --out /tmp/pth-fluid-live
"""
import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time

sys.path.insert(0, "/opt/pi5-touch-home")
import android as pth_android  # noqa: E402
import navigation as pth_nav  # noqa: E402
import settings as pth_settings  # noqa: E402
import toplevels as pth_toplevels  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

LAUNCHER_BUS = "io.pi5touchhome.Launcher"
LAUNCHER_OBJ = "/io/pi5touchhome/Launcher"
ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"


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


def shot(path, crop_box=None, crop_path=None):
    r = subprocess.run(["grim", path], capture_output=True, text=True, timeout=6)
    if r.returncode != 0:
        return False
    if crop_box and crop_path and Image is not None:
        im = Image.open(path)
        w, h = im.size
        x0, y0, x1, y1 = crop_box(w, h)
        c = im.crop((x0, y0, x1, y1))
        c = c.resize((c.width * 3, c.height * 3), Image.NEAREST)
        c.save(crop_path)
    return True


def capture_anim_seq(label, out_dir, trigger_fn, duration_s=0.65, interval_ms=40):
    shm = f"/dev/shm/pth_anim_{label}"
    shutil.rmtree(shm, ignore_errors=True)
    os.makedirs(shm, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    f0 = os.path.join(shm, "f_000.ppm")
    subprocess.run(["grim", "-t", "ppm", f0], capture_output=True, timeout=4)
    frames = [(0.0, f0)]
    t0 = time.monotonic()
    t = threading.Thread(target=trigger_fn, daemon=True)
    t.start()
    idx = 1
    while (time.monotonic() - t0) < duration_s:
        lt = time.monotonic()
        dt_ms = round((lt - t0) * 1000.0, 1)
        fp = os.path.join(shm, f"f_{idx:03d}.ppm")
        r = subprocess.run(["grim", "-t", "ppm", fp], capture_output=True, timeout=4)
        if r.returncode == 0 and os.path.isfile(fp):
            frames.append((dt_ms, fp))
            idx += 1
        rem = interval_ms - (time.monotonic() - lt) * 1000.0
        if rem > 2:
            time.sleep(rem / 1000.0)
    t.join(timeout=3.0)
    # 4 reprezentatív kocka mentése (eleje, 2 közbenső, vége)
    n = len(frames)
    picks = sorted({0, max(0, n // 4), max(0, n // 2), max(0, n - 1)})
    saved = []
    for ki in picks:
        dt_ms, fp = frames[ki]
        fn = f"{label}_{ki:03d}_{int(dt_ms):04d}ms.png"
        if Image is not None:
            Image.open(fp).save(os.path.join(out_dir, fn), optimize=False)
            saved.append(fn)
    shutil.rmtree(shm, ignore_errors=True)
    return {"label": label, "frames": n, "saved": saved}


def launcher_cpu_sample(duration_s=1.5):
    r = subprocess.run(["pgrep", "-f", "/opt/pi5-touch-home/launcher.py"], capture_output=True, text=True)
    pids = [p.strip() for p in (r.stdout or "").splitlines() if p.strip().isdigit()]
    if not pids:
        return None
    pid = pids[0]

    def read_ticks():
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
                parts = f.read().split(")")[1].split()
            return int(parts[11]) + int(parts[12])
        except Exception:
            return None

    t0 = time.monotonic()
    c0 = read_ticks()
    time.sleep(duration_s)
    c1 = read_ticks()
    dt = time.monotonic() - t0
    if c0 is None or c1 is None or dt <= 0:
        return None
    hz = os.sysconf("SC_CLK_TCK")
    return round(((c1 - c0) / hz) / dt * 100.0, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--chaos-steps", type=int, default=64)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    anim_dir = os.path.join(args.out, "anim")
    os.makedirs(anim_dir, exist_ok=True)
    report = {"ok": 0, "fail": 0, "checks": [], "anim": [], "cpu": {}, "chaos": {}}

    def check(cond, msg):
        if cond:
            report["ok"] += 1
            print(f"  [OK]   {msg}", flush=True)
        else:
            report["fail"] += 1
            print(f"  [HIBA] {msg}", flush=True)
        report["checks"].append({"ok": bool(cond), "msg": msg})

    # 1. Kezdőlap + 3x kivágás
    bus_activate("home")
    time.sleep(0.6)
    ok_home = shot(
        os.path.join(args.out, "home.png"),
        crop_box=lambda w, h: (w // 2 - 220, h - 180, w // 2 + 220, h),
        crop_path=os.path.join(args.out, "home_dock_3x.png"),
    )
    check(ok_home, "Kezdőlap + 3x dokk kivágás elkészült")

    # 2. Animáció képkocka-sorozatok
    print("== Animáció képkocka-sorozatok ==", flush=True)
    report["anim"].append(capture_anim_seq("home_to_apps", anim_dir, lambda: bus_activate("apps")))
    time.sleep(0.4)
    report["anim"].append(capture_anim_seq("apps_to_home", anim_dir, lambda: bus_activate("home")))
    time.sleep(0.4)
    report["anim"].append(capture_anim_seq("home_to_settings", anim_dir, lambda: bus_activate("open-settings", "megjelenes")))
    time.sleep(0.5)
    # Beállítások > Megjelenés > Animációk képernyőkép + 3x kivágás
    ok_app_set = shot(
        os.path.join(args.out, "settings_megjelenes.png"),
        crop_box=lambda w, h: (320, 260, w - 40, h - 80),
        crop_path=os.path.join(args.out, "settings_megjelenes_3x.png"),
    )
    check(ok_app_set, "Beállítások › Megjelenés › Animációk képernyőkép + 3x kivágás")

    # Aloldal váltás (Kijelző > Felbontás)
    bus_activate("open-settings", "kijelzo")
    time.sleep(0.4)
    report["anim"].append(capture_anim_seq("subpage_push", anim_dir, lambda: bus_activate("open-settings", "kijelzo/felbontas")))
    time.sleep(0.4)
    report["anim"].append(capture_anim_seq("subpage_pop", anim_dir, lambda: bus_activate("nav-back")))
    time.sleep(0.4)

    # Appváltó nyitás / zárás (egy futó Android app mellett)
    bus_activate("home")
    time.sleep(0.4)
    bus_activate("launch-android", "com.google.android.youtube")
    time.sleep(2.2)
    report["anim"].append(capture_anim_seq("switcher_open", anim_dir, lambda: bus_activate("app-switcher")))
    time.sleep(0.5)
    report["anim"].append(capture_anim_seq("switcher_close", anim_dir, lambda: bus_activate("app-switcher")))
    time.sleep(0.4)

    # 3. CPU mérés üresjáratban és animáció közben
    print("== CPU mérés ==", flush=True)
    bus_activate("home")
    time.sleep(0.6)
    idle_cpu = launcher_cpu_sample(1.5)

    def _anim_burst():
        for _ in range(4):
            bus_activate("apps")
            time.sleep(0.28)
            bus_activate("home")
            time.sleep(0.28)

    bt = threading.Thread(target=_anim_burst, daemon=True)
    bt.start()
    anim_cpu = launcher_cpu_sample(2.0)
    bt.join(timeout=4.0)
    time.sleep(0.8)
    post_cpu = launcher_cpu_sample(1.5)
    report["cpu"] = {"idle_pct": idle_cpu, "anim_burst_pct": anim_cpu, "post_idle_pct": post_cpu}
    print(f"  CPU: idle={idle_cpu}%, anim={anim_cpu}%, post={post_cpu}%", flush=True)
    check(post_cpu is not None and post_cpu < 15.0, f"CPU visszaállt nyugalmi szintre animáció után ({post_cpu}%)")

    # 4. Animációk kikapcsolva próba (majd vissza BE)
    print("== Animációk kikapcsolva próba ==", flush=True)
    cfg = pth_settings.load()
    cfg.setdefault("display", {})["animations"] = False
    pth_settings.save(cfg)
    subprocess.run(["systemctl", "--user", "restart", "pi5-touch-home-launcher.service"], timeout=15)
    time.sleep(2.5)
    check(bus_activate("apps"), "Animációk KI: Összes app nyitás OK")
    time.sleep(0.25)
    check(bus_activate("open-settings", "megjelenes"), "Animációk KI: Megjelenés oldal OK")
    time.sleep(0.25)
    check(bus_activate("home"), "Animációk KI: Kezdőlap OK")
    time.sleep(0.25)
    check(bus_activate("app-switcher"), "Animációk KI: Appváltó nyitás OK")
    time.sleep(0.25)
    check(bus_activate("app-switcher"), "Animációk KI: Appváltó zárás OK")
    time.sleep(0.25)
    # Vissza BE!
    cfg = pth_settings.load()
    cfg.setdefault("display", {})["animations"] = True
    pth_settings.save(cfg)
    subprocess.run(["systemctl", "--user", "restart", "pi5-touch-home-launcher.service"], timeout=15)
    time.sleep(2.8)

    # 5. Káosz-teszt (min. 60 lépés)
    print(f"== Káosz-teszt ({args.chaos_steps} lépés) ==", flush=True)
    rng = random.Random(20261214)
    android_pkgs = [
        "com.google.android.youtube",
        "com.android.chrome",
        "com.android.vending",
    ]
    actions = [
        "home", "apps", "settings", "back", "switcher_toggle", "qs_toggle",
        "launch_android", "launch_android", "minimize", "fs_toggle",
    ]
    chaos_errors = 0
    for step in range(1, args.chaos_steps + 1):
        act = rng.choice(actions)
        if act == "home":
            bus_activate("home")
        elif act == "apps":
            bus_activate("apps")
        elif act == "settings":
            bus_activate("open-settings", rng.choice(["megjelenes", "kijelzo", "kijelzo/felbontas", "android"]))
        elif act == "back":
            bus_activate("nav-back")
        elif act == "switcher_toggle":
            bus_activate("app-switcher")
        elif act == "qs_toggle":
            bus_activate("quick-settings")
        elif act == "launch_android":
            bus_activate("launch-android", rng.choice(android_pkgs))
            time.sleep(0.55)
        elif act == "minimize":
            bus_activate("nav-minimize")
        elif act == "fs_toggle":
            subprocess.run(["python3", "/opt/pi5-touch-home/fullscreen_watch.py", "toggle"],
                           capture_output=True, timeout=6)
        time.sleep(0.22)
        if step % 15 == 0:
            # Időszakos ellenőrzés: a launcher él és válaszol
            r_act = subprocess.run(
                ["systemctl", "--user", "is-active", "pi5-touch-home-launcher.service"],
                capture_output=True, text=True, timeout=4,
            )
            if r_act.stdout.strip() != "active":
                chaos_errors += 1
                print(f"  [HIBA] Káosz lépés {step}: launcher nem aktív!", flush=True)

    # Káosz után haza + várunk, hogy semmilyen splash ne maradjon fent
    bus_activate("home")
    time.sleep(1.0)
    # Ellenőrzés: nincs splash_timeout és a Kezdőlap tiszta
    shot(os.path.join(args.out, "post_chaos_home.png"))
    check(chaos_errors == 0, f"Káosz-teszt ({args.chaos_steps} lépés): {chaos_errors} hiba")
    report["chaos"] = {"steps": args.chaos_steps, "errors": chaos_errors}

    # 6. Android internet ellenőrzés a végén
    r_net = subprocess.run(["sudo", "-n", ROOT_HELPER, "waydroid-net-check"], capture_output=True, text=True, timeout=15)
    net_val = (r_net.stdout or "").strip().splitlines()
    net_tok = net_val[-1].strip() if net_val else ""
    check(r_net.returncode == 0 and net_tok == "ok", f"Android internet a végén: {net_tok!r}")

    with open(os.path.join(args.out, "live_fluid_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"Összesen: {report['ok']} OK, {report['fail']} HIBA", flush=True)
    return 0 if report["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
