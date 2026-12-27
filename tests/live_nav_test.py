#!/usr/bin/env python3
"""Éles navigációs, több-appos Android/Linux és káoszteszt a Pi-n (wayland-0).

Használat a Pi-n:
    XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0 \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
    python3 /tmp/live_nav_test.py --out /tmp/pth-nav-out
"""
import argparse
import datetime
import json
import os
import random
import subprocess
import sys
import tarfile
import time

sys.path.insert(0, "/opt/pi5-touch-home")
import android as pth_android  # noqa: E402
import android_header as pth_android_header  # noqa: E402
import event_log as pth_event_log  # noqa: E402
import navigation as pth_nav  # noqa: E402
import toplevels as pth_toplevels  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

LAUNCHER_BUS = "io.pi5touchhome.Launcher"
LAUNCHER_OBJ = "/io/pi5touchhome/Launcher"
OSK_BUS = "sm.puri.OSK0"
OSK_OBJ = "/sm/puri/OSK0"
ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"


class TestRunner:
    def __init__(self, out_dir):
        self.out_dir = out_dir
        os.makedirs(out_dir, exist_ok=True)
        self.ok_count = 0
        self.fail_count = 0
        self.failures = []
        self.screenshots = []

    def check(self, cond, msg):
        if cond:
            self.ok_count += 1
            print(f"  [OK]   {msg}", flush=True)
            return True
        self.fail_count += 1
        self.failures.append(msg)
        print(f"  [HIBA] {msg}", flush=True)
        return False

    def bus_activate(self, action, str_param=None):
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

    def osk_visible(self):
        r = subprocess.run(
            ["busctl", "--user", "get-property", OSK_BUS, OSK_OBJ, OSK_BUS, "Visible"],
            capture_output=True, text=True, timeout=3,
        )
        return "true" in (r.stdout or "").lower()

    def set_osk(self, vis):
        subprocess.run(
            ["busctl", "--user", "call", OSK_BUS, OSK_OBJ, OSK_BUS, "SetVisible", "b", "true" if vis else "false"],
            capture_output=True, text=True, timeout=3,
        )

    def nav_state(self):
        p = pth_nav.controller_state_path()
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    def visible_app_windows(self):
        wins = pth_toplevels.list_windows()
        return [
            w for w in wins
            if not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
            and not w.get("minimized")
        ]

    def all_app_windows(self):
        wins = pth_toplevels.list_windows()
        return [
            w for w in wins
            if not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
        ]

    def wait_for(self, pred, timeout=12.0, step=0.25):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            val = pred()
            if val:
                return val
            time.sleep(step)
        return pred()

    def run_nav_py(self, *args):
        r = subprocess.run(
            ["python3", "/opt/pi5-touch-home/nav.py", *args],
            capture_output=True, text=True, timeout=20,
        )
        return r.returncode

    def shot(self, name, crop_box=None, crop_name=None):
        path = os.path.join(self.out_dir, name)
        r = subprocess.run(["grim", path], capture_output=True, text=True, timeout=8)
        if r.returncode != 0:
            print(f"  [WARN] grim {name} rc={r.returncode}: {r.stderr.strip()}", flush=True)
            return None
        self.screenshots.append(name)
        if crop_box and crop_name and Image is not None:
            try:
                im = Image.open(path)
                w, h = im.size
                x0, y0, x1, y1 = crop_box(w, h)
                c = im.crop((x0, y0, x1, y1))
                c = c.resize((c.width * 3, c.height * 3), Image.NEAREST)
                cpath = os.path.join(self.out_dir, crop_name)
                c.save(cpath)
                self.screenshots.append(crop_name)
            except Exception as e:
                print(f"  [WARN] crop {crop_name}: {e}", flush=True)
        return path

    def recent_events(self, since_dt):
        return pth_event_log.read_events(since=since_dt)

    def scroll_apps_grid(self, dy=240):
        subprocess.run(["wlrctl", "pointer", "move", "-4000", "-4000"], capture_output=True, timeout=3)
        subprocess.run(["wlrctl", "pointer", "move", "640", "360"], capture_output=True, timeout=3)
        for _ in range(3):
            subprocess.run(["wlrctl", "pointer", "scroll", str(int(dy))], capture_output=True, timeout=3)
            time.sleep(0.08)
        time.sleep(0.25)

    def launch_android(self, pkg):
        app_key = pth_nav.make_app_key("android", pkg)
        self.bus_activate("nav-app-launched", app_key)
        time.sleep(0.15)
        ok, msg = pth_android.launch_app(pkg)
        if not ok:
            print(f"  [WARN] android.launch_app({pkg}) -> {msg}", flush=True)
        vis = self.wait_for(
            lambda: any(pth_toplevels.is_android_app_id(w.get("app_id")) for w in self.visible_app_windows()),
            timeout=25.0,
        )
        time.sleep(0.8)
        return bool(ok and vis)

    def launch_linux(self, desktop_id, app_id_hint):
        app_key = pth_nav.make_app_key("win", desktop_id)
        self.bus_activate("nav-app-launched", app_key)
        time.sleep(0.15)
        if desktop_id == "org.gnome.Nautilus.desktop":
            subprocess.Popen(["nautilus", "--new-window"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif desktop_id == "chromium_chromium.desktop":
            subprocess.Popen(
                ["chromium", "--no-first-run", "--disable-session-crashed-bubble", "about:blank"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen(["gtk-launch", desktop_id], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        vis = self.wait_for(
            lambda: any(app_id_hint in str(w.get("app_id") or "").lower() for w in self.visible_app_windows()),
            timeout=15.0,
        )
        time.sleep(0.7)
        return bool(vis)

    def close_all_test_windows(self):
        for pkg in list(pth_android.get_open_packages()):
            try:
                pth_android.close_app(pkg, keep_hidden=True)
            except Exception:
                pass
        for w in self.all_app_windows():
            if not pth_toplevels.is_android_app_id(w.get("app_id")):
                pth_toplevels.close_window(w)
        pth_toplevels.minimize_all_app_windows()
        self.bus_activate("home")
        time.sleep(0.8)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/pth-nav-out")
    args = ap.parse_args()

    t = TestRunner(args.out)
    t0_dt = datetime.datetime.now().astimezone()

    print("=== 0. Tiszta kiinduló állapot ===", flush=True)
    t.close_all_test_windows()
    t.set_osk(False)
    time.sleep(0.5)

    # ------------------------------------------------------------------
    print("\n=== 1. Összes app billentyűzet-hiba ===", flush=True)
    t.bus_activate("apps")
    time.sleep(0.9)
    st = t.nav_state()
    t.check(st.get("launcher_page") == "apps", f"Összes app megnyílt (page={st.get('launcher_page')})")
    t.check(not t.osk_visible(), "Összes app megnyitásakor OSK NEM ugrott fel")
    t.shot(
        "01-apps-no-osk.png",
        crop_box=lambda w, h: (max(0, w - 420), 0, w, 120),
        crop_name="01z-apps-search-3x.png",
    )

    # Keresőmezőre koppintás (jobb felső sarok: x ~ w-140, y ~ 48)
    im_w = 1920
    if Image is not None:
        try:
            im_w = Image.open(os.path.join(args.out, "01-apps-no-osk.png")).size[0]
        except Exception:
            pass
    subprocess.run(["wlrctl", "pointer", "move", "-4000", "-4000"], capture_output=True, timeout=3)
    subprocess.run(["wlrctl", "pointer", "move", str(im_w - 150), "52"], capture_output=True, timeout=3)
    subprocess.run(["wlrctl", "pointer", "click"], capture_output=True, timeout=3)
    osk_on = t.wait_for(t.osk_visible, timeout=3.5, step=0.2)
    t.check(bool(osk_on), "Keresőmezőre koppintva feljött a billentyűzet")
    t.shot("02-apps-osk-on-tap.png")

    t.run_nav_py("back", "--source", "waybar")
    time.sleep(0.8)
    t.check(t.nav_state().get("launcher_page") == "home", "Összes app -> Vissza -> Kezdőlap")
    t.check(not t.osk_visible(), "Visszalépéskor OSK eltűnt")

    # ------------------------------------------------------------------
    print("\n=== 2. Összes app -> YouTube -> lerakás (scroll) és X ===", flush=True)
    t.bus_activate("apps")
    time.sleep(0.5)
    t.scroll_apps_grid(240)
    m_yt = datetime.datetime.now().astimezone()
    t.check(t.launch_android("com.google.android.youtube"),
            "YouTube elindult Összes appból")
    sy_saved = float(t.nav_state().get("apps_scroll_y") or 0.0)
    t.shot("03-yt-from-apps.png")

    t.run_nav_py("minimize", "--source", "titlebar")
    time.sleep(2.3)
    st = t.nav_state()
    t.check(st.get("launcher_page") == "apps", f"YouTube lerakás -> vissza Összes app (page={st.get('launcher_page')})")
    t.check(abs(float(st.get("apps_scroll_y") or 0) - sy_saved) < 2.0,
            f"Görgetési pozíció megmaradt (scroll_y={st.get('apps_scroll_y')}, várt={sy_saved})")
    t.check(len(t.visible_app_windows()) == 0, "Lerakás után 0 látható app-ablak")
    evs_yt = [e for e in t.recent_events(m_yt) if e.get("cat") == "nav" and e.get("ev") == "transition"]
    t.check(any(str(e.get("data", {}).get("to", "")).startswith("apps") for e in evs_yt),
            f"events.log rögzítette az apps átmenetet (talált={len(evs_yt)})")
    t.shot("04-back-to-apps-scroll.png")

    # Újra YouTube Összes appból -> X -> vissza Összes app
    t.check(t.launch_android("com.google.android.youtube"),
            "YouTube újra elindult Összes appból")
    t.run_nav_py("close", "--source", "titlebar")
    time.sleep(1.5)
    st = t.nav_state()
    t.check(st.get("launcher_page") == "apps", f"YouTube X -> vissza Összes app (page={st.get('launcher_page')})")
    t.check(abs(float(st.get("apps_scroll_y") or 0) - sy_saved) < 2.0,
            f"YouTube X után görgetés megmaradt (scroll_y={st.get('apps_scroll_y')}, várt={sy_saved})")
    t.check("com.google.android.youtube" not in pth_android.get_open_packages(),
            "YouTube kikerült az open_packages listából X után")
    t.shot("05-yt-close-to-apps.png")

    # ------------------------------------------------------------------
    print("\n=== 3. Kezdőlap/dokk -> app -> lerakás -> Kezdőlap ===", flush=True)
    t.bus_activate("home")
    time.sleep(0.5)
    t.check(t.launch_android("com.google.android.youtube"),
            "YouTube elindult Kezdőlapról")
    t.run_nav_py("minimize", "--source", "android_header")
    time.sleep(1.0)
    t.check(t.nav_state().get("launcher_page") == "home", "Kezdőlapról indított app lerakása -> Kezdőlap")
    t.check(len(t.visible_app_windows()) == 0, "Kezdőlapról lerakva 0 látható app-ablak")
    t.shot("06-dock-min-home.png")

    # ------------------------------------------------------------------
    print("\n=== 4. Három Android app egyszerre (YouTube + Chrome + Play Áruház) ===", flush=True)
    tri = [
        ("com.google.android.youtube", "07-android-yt.png", "07z-hdr-yt-3x.png"),
        ("com.android.chrome", "08-android-chrome.png", "08z-hdr-chrome-3x.png"),
        ("com.android.vending", "09-android-play.png", "09z-hdr-play-3x.png"),
    ]
    for idx, (pkg, png, crop_png) in enumerate(tri, 1):
        t.bus_activate("apps")
        time.sleep(0.4)
        ok_l = t.launch_android(pkg)
        t.check(ok_l, f"{idx}. Android app elindult ({pkg})")
        rt_pkg = str((pth_android.get_runtime_state() or {}).get("package") or "")
        vis_w = t.visible_app_windows()
        hdr = pth_android_header.header_info(vis_w[0] if vis_w else {}, active_pkg=rt_pkg)
        t.check(hdr.get("package") == pkg, f"Android-fejléc csomag egyezik: {hdr.get('package')} == {pkg} (cím={hdr.get('title')})")
        t.shot(
            png,
            crop_box=lambda w, h: (0, 0, w, 64),
            crop_name=crop_png,
        )
        t.run_nav_py("minimize", "--source", "android_header")
        time.sleep(1.1)
        vis_after = t.visible_app_windows()
        t.check(len(vis_after) == 0, f"{idx}. Android app ({pkg}) lerakása -> 0 látható ablak (maradt={len(vis_after)})")
        t.check(t.nav_state().get("launcher_page") == "apps", f"{idx}. Android app lerakás -> vissza Összes app")

    open_pkgs = pth_android.get_open_packages()
    t.check(
        all(p in open_pkgs for p, _, _ in tri),
        f"Mindhárom Android app él a háttérben (open_packages={open_pkgs})",
    )

    # Appváltó megnyitása (3 Android kártya látszik)
    t.bus_activate("app-switcher")
    time.sleep(0.8)
    t.check(bool(t.nav_state().get("switcher_open")), "Appváltó megnyílt (3 Android app)")
    t.shot("10-switcher-3-android.png")

    # Appváltó bezárása + Chrome visszahozása (előtte apps-on voltunk)
    t.bus_activate("app-switcher")
    time.sleep(0.3)
    t.bus_activate("nav-app-launched", pth_nav.make_app_key("android", "com.android.chrome"))
    time.sleep(0.15)
    t.check(pth_android.activate_existing_window("com.android.chrome"), "Chrome visszahozva az Appváltóból")
    time.sleep(0.9)
    t.check(len(t.visible_app_windows()) >= 1, "Chrome látható visszahozás után")

    # X csak Chrome-ot zárja be, a másik kettő megmarad és nem ugrik elő
    t.run_nav_py("close", "--source", "titlebar")
    time.sleep(1.5)
    rem_pkgs = pth_android.get_open_packages()
    t.check("com.android.chrome" not in rem_pkgs, f"Chrome bezárva (open_packages={rem_pkgs})")
    t.check(
        "com.google.android.youtube" in rem_pkgs and "com.android.vending" in rem_pkgs,
        "YouTube és Play Áruház megmaradt a háttérben",
    )
    t.check(len(t.visible_app_windows()) == 0, "X után másik háttér-Android app NEM ugrott elő")
    t.check(t.nav_state().get("launcher_page") == "apps", "Appváltóból (apps előzmény) bezárt app -> vissza apps")

    # ------------------------------------------------------------------
    print("\n=== 5. Vissza gomb láncok ===", flush=True)
    t.bus_activate("home")
    time.sleep(0.4)
    t.bus_activate("open-settings", "rendszer")
    time.sleep(0.6)
    t.check(t.nav_state().get("launcher_page") == "settings", "Beállítások › Rendszer megnyílt")
    t.run_nav_py("back", "--source", "waybar")
    time.sleep(0.6)
    if t.nav_state().get("launcher_page") == "settings":
        t.run_nav_py("back", "--source", "waybar")
        time.sleep(0.6)
    t.check(t.nav_state().get("launcher_page") == "home", "Beállítások Vissza lánc -> Kezdőlap")

    # Android gyökér-Vissza teszt (Play Áruház Összes appból)
    t.bus_activate("apps")
    time.sleep(0.4)
    t.check(t.launch_android("com.android.vending"), "Play Áruház elindult Összes appból")
    back_returned = False
    for _ in range(4):
        t.run_nav_py("back", "--source", "waybar")
        time.sleep(1.1)
        if len(t.visible_app_windows()) == 0:
            back_returned = True
            break
    t.check(back_returned, "Android gyökér-Vissza háttérbe tette a Waydroidot")
    t.check(t.nav_state().get("launcher_page") == "apps", f"Android gyökér-Vissza -> origin (page={t.nav_state().get('launcher_page')})")

    # ------------------------------------------------------------------
    print("\n=== 6. Appváltó -> app -> lerakás -> előző hely (Kezdőlapról is) ===", flush=True)
    t.bus_activate("home")
    time.sleep(0.4)
    t.bus_activate("app-switcher")
    time.sleep(0.5)
    t.check(bool(t.nav_state().get("switcher_open")), "Appváltó megnyílt Kezdőlapról")
    t.bus_activate("app-switcher")
    time.sleep(0.3)
    t.bus_activate("nav-app-launched", pth_nav.make_app_key("android", "com.google.android.youtube"))
    time.sleep(0.15)
    pth_android.activate_existing_window("com.google.android.youtube")
    time.sleep(0.8)
    t.run_nav_py("minimize", "--source", "android_header")
    time.sleep(1.0)
    t.check(t.nav_state().get("launcher_page") == "home", "Kezdőlap -> Appváltó -> YouTube -> lerakás -> Kezdőlap")

    # ------------------------------------------------------------------
    print("\n=== 7. Linux appok (Fájlok/Nautilus + Chromium) ===", flush=True)
    t.bus_activate("apps")
    time.sleep(0.5)
    t.scroll_apps_grid(200)
    t.check(t.launch_linux("org.gnome.Nautilus.desktop", "nautilus"),
            "Nautilus elindult Összes appból")
    sy_linux = float(t.nav_state().get("apps_scroll_y") or 0.0)
    t.run_nav_py("minimize", "--source", "titlebar")
    time.sleep(1.0)
    st = t.nav_state()
    t.check(st.get("launcher_page") == "apps", f"Nautilus lerakás -> vissza Összes app (page={st.get('launcher_page')})")
    t.check(abs(float(st.get("apps_scroll_y") or 0) - sy_linux) < 2.0,
            f"Nautilus lerakás scroll_y megmaradt ({st.get('apps_scroll_y')}, várt={sy_linux})")

    # Kezdőlapról Chromium (desktop_id=chromium_chromium.desktop vs Wayland app_id=chromium)
    t.bus_activate("home")
    time.sleep(0.4)
    t.check(t.launch_linux("chromium_chromium.desktop", "chrom"),
            "Chromium elindult Kezdőlapról")
    t.run_nav_py("minimize", "--source", "titlebar")
    time.sleep(1.0)
    t.check(t.nav_state().get("launcher_page") == "home", "Chromium lerakás -> Kezdőlap")
    t.check(len(t.visible_app_windows()) == 0, "Chromium lerakása után Nautilus NEM ugrott elő")
    t.shot("11-linux-min-origin.png")

    # Nautilus újra Összes appból -> X -> vissza Összes app (Chromium nem ugrik elő)
    t.bus_activate("apps")
    time.sleep(0.4)
    t.bus_activate("nav-app-launched", pth_nav.make_app_key("win", "org.gnome.Nautilus.desktop"))
    time.sleep(0.15)
    pth_toplevels.activate_window({"app_id": "org.gnome.Nautilus"})
    time.sleep(0.8)
    t.run_nav_py("close", "--source", "titlebar")
    time.sleep(1.2)
    t.check(t.nav_state().get("launcher_page") == "apps", "Nautilus X -> vissza Összes app")
    t.check(len(t.visible_app_windows()) == 0, "Nautilus X után Chromium NEM ugrott elő")
    for w in t.all_app_windows():
        if "chrom" in str(w.get("app_id") or "").lower():
            pth_toplevels.close_window(w)
    time.sleep(0.8)

    # ------------------------------------------------------------------
    print("\n=== 8. Káoszteszt (84 véletlenszerű lépés, seed=42) ===", flush=True)
    t.close_all_test_windows()
    rng = random.Random(42)
    chaos_dt = datetime.datetime.now().astimezone()
    chaos_steps = 84
    chaos_ok = 0
    chaos_fail = 0
    # Modellezzük a várt launcher oldalt és app-origin térképet a szabályok szerint
    exp_page = "home"
    exp_stack = []
    exp_active = None  # ("android", pkg) | None
    exp_origins = {}   # key -> launcher_page
    android_pool = ["com.google.android.youtube", "com.android.chrome", "com.android.vending"]

    for step_i in range(1, chaos_steps + 1):
        if exp_active is not None:
            action = rng.choices(
                ["minimize", "home", "close", "switch_android", "back_home_check"],
                weights=[45, 25, 15, 10, 5],
            )[0]
        else:
            action = rng.choices(
                ["open_apps", "open_settings", "home", "back", "launch_android", "switcher_cycle"],
                weights=[24, 14, 14, 18, 22, 8],
            )[0]

        if action == "open_apps":
            if exp_page != "apps" and (not exp_stack or exp_stack[-1] != exp_page):
                exp_stack.append(exp_page)
            t.bus_activate("apps")
            time.sleep(0.28)
            exp_page = "apps"
            ok = (t.nav_state().get("launcher_page") == "apps") and (not t.osk_visible())
        elif action == "open_settings":
            if exp_page != "settings" and (not exp_stack or exp_stack[-1] != exp_page):
                exp_stack.append(exp_page)
            t.bus_activate("open-settings", "rendszer")
            time.sleep(0.32)
            exp_page = "settings"
            ok = (t.nav_state().get("launcher_page") == "settings")
        elif action == "home":
            t.run_nav_py("home", "--source", "waybar")
            time.sleep(0.45 if exp_active else 0.25)
            exp_page = "home"
            exp_stack.clear()
            exp_active = None
            ok = (t.nav_state().get("launcher_page") == "home") and (len(t.visible_app_windows()) == 0)
        elif action == "back":
            t.run_nav_py("back", "--source", "waybar")
            time.sleep(0.35)
            st_now = t.nav_state().get("launcher_page")
            if exp_page != "home":
                want = "home"
                while exp_stack:
                    cand = exp_stack.pop()
                    if cand != exp_page:
                        want = cand
                        break
                if exp_page == "settings" and st_now == "settings":
                    # Beállítások aloldalról szülőre lépett vissza
                    exp_stack.append(want)
                    ok = True
                else:
                    exp_page = want
                    ok = (st_now == want)
            else:
                ok = (st_now == "home")
        elif action == "switcher_cycle":
            t.bus_activate("app-switcher")
            time.sleep(0.25)
            t.run_nav_py("back", "--source", "waybar")
            time.sleep(0.25)
            st_now = t.nav_state()
            ok = (not st_now.get("switcher_open")) and (st_now.get("launcher_page") == exp_page)
        elif action == "launch_android":
            pkg = rng.choice(android_pool)
            src = exp_page if exp_page in ("home", "apps", "settings") else "home"
            ok_l = t.launch_android(pkg)
            if ok_l:
                exp_origins[f"android:{pkg}"] = src
                exp_active = ("android", pkg)
            ok = ok_l
        elif action == "switch_android":
            pkg = rng.choice(android_pool)
            ok_l = t.launch_android(pkg)
            if ok_l:
                exp_origins[f"android:{pkg}"] = exp_page
                exp_active = ("android", pkg)
            ok = ok_l
        elif action == "minimize":
            cur_key = f"{exp_active[0]}:{exp_active[1]}"
            want_page = exp_origins.pop(cur_key, "home")
            t.run_nav_py("minimize", "--source", "android_header")
            time.sleep(0.75)
            st_now = t.nav_state()
            vis_now = t.visible_app_windows()
            exp_active = None
            exp_page = want_page
            ok = (st_now.get("launcher_page") == want_page) and (len(vis_now) == 0)
        elif action == "close":
            cur_key = f"{exp_active[0]}:{exp_active[1]}"
            want_page = exp_origins.pop(cur_key, "home")
            t.run_nav_py("close", "--source", "titlebar")
            time.sleep(1.1)
            st_now = t.nav_state()
            vis_now = t.visible_app_windows()
            exp_active = None
            exp_page = want_page
            ok = (st_now.get("launcher_page") == want_page) and (len(vis_now) == 0)
        else:  # back_home_check
            t.run_nav_py("home", "--source", "waybar")
            time.sleep(0.45)
            exp_active = None
            exp_page = "home"
            ok = (t.nav_state().get("launcher_page") == "home") and (len(t.visible_app_windows()) == 0)

        if ok:
            chaos_ok += 1
        else:
            chaos_fail += 1
            print(f"  [CHAOS HIBA] step={step_i} action={action} exp_page={exp_page} got={t.nav_state().get('launcher_page')} vis={len(t.visible_app_windows())}", flush=True)

    time.sleep(2.3)
    chaos_evs = t.recent_events(chaos_dt)
    nav_evs = [e for e in chaos_evs if e.get("cat") == "nav"]
    t.check(chaos_fail == 0 and len(nav_evs) >= 40,
            f"Káoszteszt: {chaos_ok}/{chaos_steps} lépés OK, {chaos_fail} hiba ({len(nav_evs)} nav esemény a naplóban)")

    # ------------------------------------------------------------------
    print("\n=== 9. Hibanapló-mentés és adatvédelmi ellenőrzés ===", flush=True)
    ok_b, bundle = pth_event_log.export_diagnostic_bundle()
    t.check(bool(ok_b) and os.path.isfile(bundle), f"Hibanapló csomag létrejött: {os.path.basename(bundle)}")
    has_events = False
    leaked = []
    try:
        with tarfile.open(bundle, "r:gz") as tf:
            names = tf.getnames()
            has_events = any(n.endswith("events.log") for n in names)
            for m in tf.getmembers():
                if m.name.endswith("events.log"):
                    raw = tf.extractfile(m).read().decode("utf-8", errors="replace")
                    for bad in ('"password"', '"passwd"', '"psk"', '"ssid"', '"typed"', '"secret"'):
                        if bad in raw.lower():
                            leaked.append(bad)
    finally:
        try:
            os.unlink(bundle)
        except OSError:
            pass
    t.check(has_events, "Hibanapló csomag tartalmazza az events.log fájlt")
    t.check(len(leaked) == 0, f"events.log nem tartalmaz érzékeny mezőket (leaked={leaked})")

    # ------------------------------------------------------------------
    print("\n=== 10. Android internet + végső Kezdőlap füstteszt ===", flush=True)
    t.close_all_test_windows()
    r_net = subprocess.run(["sudo", "-n", ROOT_HELPER, "waydroid-net-check"], capture_output=True, text=True, timeout=20)
    net_out = (r_net.stdout or "").strip()
    t.check(r_net.returncode == 0 and "ok" in net_out.lower(), f"Android internet ellenőrzés: rc={r_net.returncode} out={net_out!r}")

    t.shot(
        "12-final-home.png",
        crop_box=lambda w, h: (0, max(0, h - 72), w, h),
        crop_name="12z-bottom-bar-3x.png",
    )

    total_evs = len(t.recent_events(t0_dt))
    print(f"\n=== ÖSSZEGZÉS: {t.ok_count} OK, {t.fail_count} HIBA | {total_evs} naplóesemény | {len(t.screenshots)} kép ===", flush=True)
    if t.failures:
        print("HIBÁK:")
        for f in t.failures:
            print(f"  - {f}")
    sys.exit(0 if t.fail_count == 0 else 1)


if __name__ == "__main__":
    main()
