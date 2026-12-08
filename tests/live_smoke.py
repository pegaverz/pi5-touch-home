#!/usr/bin/env python3
"""Éles ablakkezelési és PWA-ikon füstteszt a Pi-n (wayland-0 + Waydroid + labwc).

Minden lépés után automatikusan ellenőrzi:
  1. A Wayland toplevel valós mérete (ext_image_copy_capture) == Waydroid méret (waydroid-info),
  2. Nem-fullscreen módban a felső fejléc végigér az ablak bal szélétől a jobb széléig (nincs
     60%-os csonka fejléc vagy kilógó tartalom),
  3. Teljes képernyőben (1280x720) a tartalom a teljes képernyőt kitölti fejléc és alsó sáv nélkül,
  4. A YouTube Music PWA fejlécében a saját piros-fehér ikonja látszik.

Használat a Pi-n:
  WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/1000 python3 live_smoke.py [--out DIR]
"""
import argparse
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src") if os.path.isdir(os.path.join(HERE, "src")) else os.path.abspath(
    os.path.join(HERE, "..", "src")
)
if os.path.isdir("/opt/pi5-touch-home") and not os.path.isfile(os.path.join(SRC, "android.py")):
    SRC = "/opt/pi5-touch-home"
sys.path.insert(0, SRC)

import android  # noqa: E402
import design  # noqa: E402
import display  # noqa: E402
import fullscreen_watch  # noqa: E402
import nav  # noqa: E402
import toplevels  # noqa: E402

ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
RESULTS = []


def ok(msg):
    RESULTS.append(True)
    print(f"  OK: {msg}", flush=True)


def bad(msg):
    RESULTS.append(False)
    print(f"  HIBA: {msg}", flush=True)


def check(cond, msg):
    (ok if cond else bad)(msg)
    return cond


def parse_waydroid_cur_size(info_text):
    """Kinyeri a waydroid-info kimenetéből a cur=WxH (vagy Physical size: WxH) méretet."""
    m = re.search(r"\bcur=(\d+)x(\d+)\b", str(info_text or ""))
    if not m:
        m = re.search(r"Physical size:\s*(\d+)x(\d+)", str(info_text or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def query_waydroid_size():
    r = subprocess.run(
        ["sudo", "-n", ROOT_HELPER, "waydroid-info"],
        capture_output=True, text=True, timeout=15,
    )
    if r.returncode != 0:
        return None, r.stderr.strip()
    return parse_waydroid_cur_size(r.stdout), r.stdout


def header_bg_colors():
    tname, accent, _align = display._waybar_theme_and_accent()
    pal = design.palette(tname, accent)
    def rgb(hx):
        h = hx.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    return rgb(pal["wm_active_bg"]), rgb(pal["wm_bg"])


def near(px, rgb, tol=16):
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(px[:3], rgb[:3]))


def is_header_pixel(px, active_rgb, inactive_rgb):
    return near(px, active_rgb, 18) or near(px, inactive_rgb, 18)


def grim_shot(out_dir, name, zoom_box=None):
    from PIL import Image
    p = os.path.join(out_dir, f"{name}.png") if out_dir else f"/tmp/_live_smoke_{name}.png"
    subprocess.run(["grim", p], check=True, timeout=5)
    img = Image.open(p).convert("RGB")
    if out_dir and zoom_box is not None:
        x0, y0, x1, y1 = zoom_box
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(img.width, int(x1)), min(img.height, int(y1))
        if x1 > x0 and y1 > y0:
            crop = img.crop((x0, y0, x1, y1))
            crop = crop.resize((crop.width * 3, crop.height * 3), Image.NEAREST)
            crop.save(os.path.join(out_dir, f"{name}-3x.png"))
    if not out_dir:
        try:
            os.remove(p)
        except OSError:
            pass
    return img


def check_step(step_name, out_dir, expect_size=None, expect_x=None,
               expect_fs=False, expect_max=None, tol=4):
    """Ellenőrzi a Waydroid ablak geometriáját (toplevel == Waydroid == grim fejléc)."""
    time.sleep(0.5)
    ws = {w.get("app_id"): w for w in toplevels.list_windows()}
    w_entry = next((v for k, v in ws.items() if toplevels.is_android_app_id(k)), None)
    if not check(w_entry is not None, f"[{step_name}] van látható Waydroid ablak"):
        return None
    if expect_max is not None:
        check(bool(w_entry.get("maximized")) == expect_max,
              f"[{step_name}] maximized={w_entry.get('maximized')} (elvárt={expect_max})")
    check(bool(w_entry.get("fullscreen")) == expect_fs,
          f"[{step_name}] fullscreen={w_entry.get('fullscreen')} (elvárt={expect_fs})")

    tl_sz = toplevels.query_toplevel_size(app_id=w_entry["app_id"], timeout=1.0)
    wd_sz, _raw = query_waydroid_size()
    check(tl_sz is not None and wd_sz is not None,
          f"[{step_name}] méretek lekérdezve: tl={tl_sz}, waydroid={wd_sz}")
    if tl_sz and wd_sz:
        match = abs(tl_sz[0] - wd_sz[0]) <= tol and abs(tl_sz[1] - wd_sz[1]) <= tol
        check(match, f"[{step_name}] toplevel ({tl_sz[0]}x{tl_sz[1]}) == Waydroid ({wd_sz[0]}x{wd_sz[1]})")
    if expect_size and tl_sz:
        exp_ok = abs(tl_sz[0] - expect_size[0]) <= tol and abs(tl_sz[1] - expect_size[1]) <= tol
        check(exp_ok, f"[{step_name}] elvárt méret {expect_size[0]}x{expect_size[1]} (kapott={tl_sz})")

    sw, sh, _dock_h = android.window_dimensions()
    bar_h = android.titlebar_height()
    if expect_fs:
        zbox = (0, 0, sw, 90)
    else:
        x0 = 0 if expect_x is None else expect_x
        w_hdr = (tl_sz[0] if tl_sz else sw)
        zbox = (max(0, x0 - 10), 0, min(sw, x0 + w_hdr + 10), bar_h + 12)
    img = grim_shot(out_dir, step_name, zoom_box=zbox)
    act_rgb, ina_rgb = header_bg_colors()

    if expect_fs:
        # Teljes képernyőn se fejléc (y=6), se dokk (y=sh-6) nem takarja el a képet
        top_px = img.getpixel((sw // 2, 6))
        bot_px = img.getpixel((sw // 2, sh - 6))
        check(not is_header_pixel(top_px, act_rgb, ina_rgb),
              f"[{step_name}] teljes képernyőn nincs fejléc felül (px={top_px})")
        check(not near(bot_px, (245, 247, 245), 25),
              f"[{step_name}] teljes képernyőn nincs alsó dokk (px={bot_px})")
    elif tl_sz:
        x0 = 0 if expect_x is None else expect_x
        # A fejléc jobb széle pont az ablak jobb széléig ér (nincs 60%-os csonka fejléc);
        # y=bar_h-4 a címsor alsó sávján van (elkerüli a felső 10 px lekerekítést és a gombikonokat is)
        right_hdr_x = min(sw - 6, x0 + tl_sz[0] - 8)
        mid_hdr_x = min(sw - 6, x0 + tl_sz[0] // 2)
        py = max(2, bar_h - 4)
        p_mid = img.getpixel((mid_hdr_x, py))
        p_right = img.getpixel((right_hdr_x, py))
        check(is_header_pixel(p_mid, act_rgb, ina_rgb) and is_header_pixel(p_right, act_rgb, ina_rgb),
              f"[{step_name}] a fejléc végigér x={x0}..{x0 + tl_sz[0]} (mid={p_mid}, right={p_right})")
    return img


def check_ytm_pwa_icon(out_dir):
    desktop_p = os.path.expanduser(
        "~/.local/share/applications/chrome-cinhimbnkkaeohfgghhklpknlkffjgod-Default.desktop"
    )
    if not os.path.isfile(desktop_p):
        ok("[01-ytm-pwa] YouTube Music PWA nincs telepítve, kihagyva")
        return
    subprocess.Popen(
        ["gio", "launch", desktop_p],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    time.sleep(3.5)
    bar_h = android.titlebar_height()
    img = grim_shot(out_dir, "01-ytm-pwa", zoom_box=(0, 0, 420, bar_h + 10))
    # A fejléc bal oldalán (x=8..38, y=4..bar_h-4) a YouTube Music élénkpiros köre látszik
    red_px = 0
    blue_px = 0
    for x in range(8, 38):
        for y in range(4, max(8, bar_h - 4)):
            r, g, b = img.getpixel((x, y))
            if r > 175 and g < 70 and b < 90:
                red_px += 1
            elif b > 170 and r < 90:
                blue_px += 1
    check(red_px >= 25 and red_px > blue_px,
          f"[01-ytm-pwa] saját piros PWA ikon a fejlécben (piros={red_px} px, kék={blue_px} px)")
    subprocess.run(["wlrctl", "toplevel", "close", "chrome-music.youtube.com__-Default"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)


def run_smoke(out_dir=None):
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    sw, sh, dock_h = android.window_dimensions()
    bar_h = android.titlebar_height()
    land_sz = android.mode_dimensions("landscape")
    port_pw, port_ch, port_x = display.portrait_geometry(sw, sh, dock_h, bar_h=bar_h)
    half_w, half_ch, _ = android.expected_dimensions("split_left")

    print(f"== Pi5 Touch Home live_smoke ({sw}x{sh}, dock={dock_h}, bar={bar_h}) ==", flush=True)

    # 1. YouTube Music PWA fejlécikon
    check_ytm_pwa_icon(out_dir)

    # 2. YouTube Android app indítása → normál teljes méret
    ok_launch, msg = android.launch_app("com.google.android.youtube")
    check(ok_launch, f"[02-yt-inditas] YouTube indítása: {msg}")
    time.sleep(2.5)
    check_step("02-yt-inditas", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # 3. Álló ↔ fekvő váltás (kicsi)
    android.toggle_window()
    check_step("03-yt-allo", out_dir, expect_size=(port_pw, port_ch), expect_x=port_x, expect_fs=False, expect_max=False)

    # 4. Állóból közvetlenül felezés (a korábbi 60%-os csonka fejléc hiba!)
    subprocess.run([sys.executable, os.path.join(SRC, "splitter.py"), "half", "left"], check=False)
    check_step("04-yt-felezes-allobol", out_dir, expect_size=(half_w, half_ch), expect_x=0, expect_fs=False, expect_max=False)

    # 5. Felezésből teljes képernyő (a korábbi elcsúszott tartalom hiba!)
    fullscreen_watch.toggle_active_fullscreen()
    check_step("05-yt-fs-felezesbol", out_dir, expect_size=(sw, sh), expect_fs=True)

    # 6. Kilépés alulról felhúzással (nav.py edge-bottom)
    nav.edge_gesture("bottom")
    check_step("06-yt-fs-ki-edge", out_dir, expect_size=(half_w, half_ch), expect_x=0, expect_fs=False, expect_max=False)

    # 7. Duplakopp a címsoron (nem-teljesből vissza teljes méretre!)
    android.title_double_click()
    check_step("07-yt-duplakopp-teljes", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # 8. Teljes képernyő gombbal és kilépés az alsó szélre vitt egérrel (fullscreen_edge)
    fullscreen_watch.toggle_active_fullscreen()
    check_step("08-yt-fs-teljesbol", out_dir, expect_size=(sw, sh), expect_fs=True)
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "300", "500"], check=False)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "0", "500"], check=False)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "0", "200"], check=False)
    time.sleep(1.0)
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False)
    check_step("09-yt-fs-ki-eger", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # 10. Állóból → teljes képernyő → kilépés Vissza gombbal → vissza fekvőbe
    android.toggle_window()
    check_step("10-yt-allo-ujra", out_dir, expect_size=(port_pw, port_ch), expect_x=port_x, expect_fs=False, expect_max=False)
    fullscreen_watch.toggle_active_fullscreen()
    check_step("11-yt-fs-allobol", out_dir, expect_size=(sw, sh), expect_fs=True)
    nav.go_back()
    check_step("12-yt-fs-ki-back", out_dir, expect_size=(port_pw, port_ch), expect_x=port_x, expect_fs=False, expect_max=False)
    android.toggle_window()
    check_step("13-yt-fekvo-vissza", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # 11. Osztott nézet második ablakkal + közben toggle-window (az osztó tisztán bezáródik!)
    ed = subprocess.Popen(["gnome-text-editor"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(1.8)
    android.apply_app_window("com.google.android.youtube", mode="landscape", focus=True)
    time.sleep(0.6)
    subprocess.Popen([sys.executable, os.path.join(SRC, "splitter.py"), "split"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(2.2)
    check_step("14-yt-osztott-nezet", out_dir, expect_size=(half_w, half_ch), expect_x=0, expect_fs=False, expect_max=False)

    android.toggle_window()
    time.sleep(0.5)
    sp_alive = any(w.get("app_id") == "io.pi5touchhome.Splitter" for w in toplevels.list_windows())
    check(not sp_alive, "[15-yt-osztott-ki-teljes] toggle-window után az osztó bezárult")
    check_step("15-yt-osztott-ki-teljes", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)
    subprocess.run(["wlrctl", "toplevel", "close", "org.gnome.TextEditor"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ed.terminate()
    except OSError:
        pass
    android.toggle_window()
    check_step("16-yt-teljesbol-allo", out_dir, expect_size=(port_pw, port_ch), expect_x=port_x, expect_fs=False, expect_max=False)

    # 12. Play Áruház ↔ YouTube appváltás
    android.launch_app("com.android.vending")
    time.sleep(1.5)
    play_mode = android.app_window_mode("com.android.vending")
    play_w, play_h, play_max = android.expected_dimensions(play_mode)
    play_x = port_x if play_mode == "portrait" else 0
    check_step("17-play-aruhaz", out_dir, expect_size=(play_w, play_h), expect_x=play_x,
               expect_fs=False, expect_max=play_max)
    android.launch_app("com.google.android.youtube")
    time.sleep(1.5)
    check_step("18-yt-play-utan", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # 13. Kicsinyítés és visszahozás az Appváltóból
    subprocess.run(["wlrctl", "toplevel", "minimize", "waydroid.com.google.android.youtube"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.8)
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    grim_shot(out_dir, "19-appvalto", zoom_box=(0, int(sh * 0.3), sw // 2, int(sh * 0.7)))
    subprocess.run(["wtype", "-k", "Escape"], check=False)
    time.sleep(0.4)
    w_yt = next((w for w in toplevels.list_windows() if toplevels.is_android_app_id(w.get("app_id"))), None)
    if w_yt:
        toplevels.activate_window(w_yt)
    time.sleep(0.6)
    check_step("20-yt-visszahozva", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # Tiszta lezárás → Kezdőlap kép
    android.close_active()
    time.sleep(0.8)
    grim_shot(out_dir, "21-kezdolap", zoom_box=(0, sh - dock_h - 4, sw // 2, sh))

    p_cnt = RESULTS.count(True)
    f_cnt = RESULTS.count(False)
    print(f"Eredmény: {p_cnt} OK, {f_cnt} HIBA", flush=True)
    return 0 if f_cnt == 0 else 1


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="Képek + 3x kivágások mentési mappája")
    args = ap.parse_args(argv[1:])
    return run_smoke(out_dir=args.out)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
