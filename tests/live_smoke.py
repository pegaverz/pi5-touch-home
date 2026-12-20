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
import datetime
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
import event_log  # noqa: E402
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


def header_bg_colors(cfg=None, now=None):
    tname, accent, _align = display.resolved_appearance(cfg=cfg, now=now)
    pal = design.palette(tname, accent)
    def rgb(hx):
        h = hx.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    return rgb(pal["wm_active_bg"]), rgb(pal["wm_bg"])


def check_waybar_process():
    """Ellenőrzi, hogy pontosan egy waybar folyamat fut, a Pi5 Touch Home saját konfigjával."""
    procs = display.find_waybar_processes()
    own = [p for p in procs if p[1]]
    foreign = [p for p in procs if not p[1]]
    check(len(foreign) == 0, f"nincs idegen / konfig nélküli waybar (talált: {[p[2] for p in foreign]})")
    check(len(own) == 1, f"pontosan 1 saját waybar folyamat fut (db={len(own)})")


def near(px, rgb, tol=16):
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(px[:3], rgb[:3], strict=True))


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


def _ui_scale_for_display():
    w, _h, _dock_h, factor = android._display_base()
    return round(w / 1920.0 * factor, 4)


def _header_button_rects(sw, ui_scale):
    """Visszaadja az android_header 3 gombjának és a biztonsági résnek a képernyő-téglalapjait."""
    met = design.wm_metrics(ui_scale)
    right_edge = sw - met["border"] - met["pad_x"]
    close_x0 = right_edge - met["btn_w"]
    gap_x0 = close_x0 - met["gap"] - met["btn_w"]
    min_x0 = gap_x0 - met["gap"] - met["btn_w"]
    fs_x0 = min_x0 - met["gap"] - met["btn_w"]
    return {
        "fullscreen": (fs_x0, 0, fs_x0 + met["btn_w"], met["bar"]),
        "minimize": (min_x0, 0, min_x0 + met["btn_w"], met["bar"]),
        "gap": (gap_x0, 0, gap_x0 + met["btn_w"], met["bar"]),
        "close": (close_x0, 0, close_x0 + met["btn_w"], met["bar"]),
    }


def _click_screen(x, y):
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False, timeout=3)
    time.sleep(0.05)
    subprocess.run(["wlrctl", "pointer", "move", str(int(x)), str(int(y))], check=False, timeout=3)
    time.sleep(0.05)
    subprocess.run(["wlrctl", "pointer", "click", "left"], check=False, timeout=3)
    time.sleep(0.05)
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False, timeout=3)


def check_fixed_header_buttons(img, step_name, sw, ui_scale):
    """Ellenőrzi, hogy a fix módú 3 gombos fejlécen látszik mindhárom gomb és a rés tiszta."""
    act_rgb, _ina_rgb = header_bg_colors()
    rects = _header_button_rects(sw, ui_scale)
    for name in ("fullscreen", "minimize", "close"):
        x0, y0, x1, y1 = rects[name]
        glyph_px = 0
        for y in range(max(y0 + 4, 2), min(img.height, y1 - 4)):
            for x in range(max(x0 + 6, 0), min(img.width, x1 - 6)):
                px = img.getpixel((x, y))
                if not near(px, act_rgb, 24):
                    glyph_px += 1
        check(glyph_px >= 8, f"[{step_name}] látszik a fejléc '{name}' gombja ({glyph_px} px)")
    gx0, gy0, gx1, gy1 = rects["gap"]
    dirty_gap = 0
    for y in range(max(gy0 + 4, 2), min(img.height, gy1 - 4)):
        for x in range(max(gx0 + 6, 0), min(img.width, gx1 - 6)):
            if not near(img.getpixel((x, y)), act_rgb, 22):
                dirty_gap += 1
    check(dirty_gap == 0, f"[{step_name}] a lerakás és az X közti rés tiszta (dirty={dirty_gap} px)")


def check_step(step_name, out_dir, expect_size=None, expect_x=None,
               expect_fs=False, expect_max=None, tol=4, fixed_ui_scale=None):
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
        # Teljes képernyőn se fejléc (y=6), se dokk (y=sh-6) nem takarja el a képet.
        # Fehér videóháttér / világos szürke UI ne adjon hamis hibát: a téma valódi
        # színeihez szűk tűréssel, több ponton mérünk.
        tname, accent, _align = display.resolved_appearance()
        wb_hx = design.palette(tname, accent)["wb_bg"].lstrip("#")
        wb_rgb = tuple(int(wb_hx[i:i + 2], 16) for i in (0, 2, 4))
        top_xs = (sw // 6, sw // 2, (sw * 5) // 6)
        bot_xs = (24, sw // 4, sw // 2, (sw * 3) // 4, sw - 24)
        top_pxs = [img.getpixel((x, 6)) for x in top_xs]
        bot_pxs = [img.getpixel((x, sh - 6)) for x in bot_xs]
        hdr_visible = all(near(p, act_rgb, 14) or near(p, ina_rgb, 14) for p in top_pxs)
        dock_visible = all(near(p, wb_rgb, 4) for p in bot_pxs)
        check(not hdr_visible,
              f"[{step_name}] teljes képernyőn nincs fejléc felül (px={top_pxs}, téma={act_rgb})")
        check(not dock_visible,
              f"[{step_name}] teljes képernyőn nincs alsó dokk (px={bot_pxs}, téma={wb_rgb})")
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
        if fixed_ui_scale is not None:
            check_fixed_header_buttons(img, step_name, sw, fixed_ui_scale)
            tname, accent, _align = display.resolved_appearance()
            wb_hx = design.palette(tname, accent)["wb_bg"].lstrip("#")
            wb_rgb = tuple(int(wb_hx[i:i + 2], 16) for i in (0, 2, 4))
            bot_left_px = img.getpixel((10, sh - 6))
            check(near(bot_left_px, wb_rgb, 24),
                  f"[{step_name}] az alsó sáv (waybar) látszik a fix ablak alatt (px={bot_left_px}, elvárt={wb_rgb})")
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


def _osk_set(vis):
    subprocess.run(
        ["busctl", "--user", "call", "sm.puri.OSK0", "/sm/puri/OSK0",
         "sm.puri.OSK0", "SetVisible", "b", "true" if vis else "false"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
    )


def _osk_burst_and_check(label, out_dir, vis, sh, dock_h, sw, black_thresh=0.18, wait_after=0.35):
    """50 ms-os gyors sorozatképekkel figyeli a fekete villanást billentyűzet-váltáskor."""
    from PIL import Image
    # Alapkép a váltás előtt: villanás csak az, ami ehhez képest lesz fekete (egy eleve sötét
    # tartalom, pl. Android hibapárbeszéd elsötétített háttere, nem villanás)
    p0 = f"/tmp/_live_smoke_kb_{label}_base.ppm"
    subprocess.run(["grim", "-t", "ppm", p0], check=True, timeout=5)
    base = Image.open(p0).convert("RGB").load()
    try:
        os.remove(p0)
    except OSError:
        pass
    subprocess.Popen(
        ["busctl", "--user", "call", "sm.puri.OSK0", "/sm/puri/OSK0",
         "sm.puri.OSK0", "SetVisible", "b", "true" if vis else "false"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    max_black_ratio = 0.0
    worst_name = ""
    t0 = time.monotonic()
    for i in range(10):
        p = f"/tmp/_live_smoke_kb_{label}_{i}.ppm"
        t_shot = time.monotonic()
        subprocess.run(["grim", "-t", "ppm", p], check=True, timeout=5)
        im = Image.open(p).convert("RGB")
        try:
            os.remove(p)
        except OSError:
            pass
        pxs = im.load()
        black = 0
        tot = 0
        for y in range(60, sh - dock_h - 4, 12):
            for x in range(20, sw - 20, 24):
                tot += 1
                r, g, b = pxs[x, y]
                r0, g0, b0 = base[x, y]
                if r < 12 and g < 12 and b < 12 and not (r0 < 12 and g0 < 12 and b0 < 12):
                    black += 1
        ratio = black / max(1, tot)
        if ratio > max_black_ratio:
            max_black_ratio = ratio
            worst_name = f"frame{i}@{int((t_shot - t0) * 1000)}ms"
        rem = 0.05 - (time.monotonic() - t_shot)
        if rem > 0:
            time.sleep(rem)
    time.sleep(wait_after)
    check(max_black_ratio <= black_thresh,
          f"[{label}] nincs fekete villanás (max={max_black_ratio:.1%} @ {worst_name})")
    if out_dir:
        return grim_shot(out_dir, label, zoom_box=(0, int(sh * 0.30), sw, sh))
    return None


def _launcher_activate(action, arg=None):
    cmd = ["busctl", "--user", "call", "io.pi5touchhome.Launcher", "/io/pi5touchhome/Launcher",
           "org.gtk.Actions", "Activate", "sava{sv}", action]
    if arg is not None:
        cmd += ["1", "s", arg, "0"]
    else:
        cmd += ["0", "0"]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)


def _pixels_same(img_a, img_b, box, tol=10, min_match=0.98):
    x0, y0, x1, y1 = box
    pa, pb = img_a.load(), img_b.load()
    same = tot = 0
    for y in range(y0, y1, 4):
        for x in range(x0, x1, 4):
            tot += 1
            if all(abs(int(pa[x, y][c]) - int(pb[x, y][c])) <= tol for c in range(3)):
                same += 1
    return (same / max(1, tot)) >= min_match, (same / max(1, tot))


def _is_android_app_installed(pkg):
    """Igaz, ha a megadott Android csomag .desktop bejegyzése jelen van."""
    dp = os.path.expanduser(f"~/.local/share/applications/waydroid.{pkg}.desktop")
    return os.path.isfile(dp)


def _find_chromium_window(wins, before_cids=None):
    """Megkeresi a deb/snap Chromium ablakot (Android Chrome-ot kizárva)."""
    before = set(before_cids or ())
    for w in wins or ():
        aid = (w.get("app_id") or "").strip().lower()
        if toplevels.is_android_app_id(aid):
            continue
        if aid in ("chromium", "chromium-browser") or "chrom" in aid:
            if aid not in before or w.get("active"):
                return w
    return None


def check_keyboard(out_dir, sw, sh, dock_h, bar_h):
    """Ellenőrzi a képernyő-billentyűzetet Kezdőlapon, Összes appban, Beállításokban, Chromiumban és Androidban."""
    # 1. Kezdőlap (nem rendeződhet át)
    subprocess.run(["wtype", "-M", "logo", "-k", "h", "-m", "logo"], check=False)
    time.sleep(0.6)
    home_before = grim_shot(out_dir, "kb-01-home-before", zoom_box=(0, int(sh * 0.3), sw // 2, sh - dock_h))
    home_open = _osk_burst_and_check("kb-02-home-open", out_dir, True, sh, dock_h, sw)
    if home_before is not None and home_open is not None:
        # A billentyűzet fölötti rész (óra feletti háttér + felső ikonsáv + időjárás teteje) nem mozdulhat el
        ok_top, ratio = _pixels_same(home_before, home_open, (0, 0, sw, int(sh * 0.42)))
        check(ok_top, f"[kb-home] a Kezdőlap elrendezése nem mozdul meg nyitáskor (egyezés={ratio:.1%})")
    _osk_burst_and_check("kb-03-home-closed", out_dir, False, sh, dock_h, sw)

    # 2. Összes app kereső
    _launcher_activate("apps")
    time.sleep(0.5)
    grim_shot(out_dir, "kb-04-apps-before", zoom_box=(0, 0, sw, int(sh * 0.45)))
    _osk_burst_and_check("kb-04-apps-open", out_dir, True, sh, dock_h, sw)
    _osk_burst_and_check("kb-04-apps-closed", out_dir, False, sh, dock_h, sw)

    # 3. Beállítások szövegmező (Kezdőlap › Home Assistant URL)
    _launcher_activate("open-settings", "kezdolap")
    time.sleep(0.5)
    grim_shot(out_dir, "kb-05-settings-before", zoom_box=(int(sw * 0.25), 0, sw, sh - dock_h))
    _osk_burst_and_check("kb-05-settings-open", out_dir, True, sh, dock_h, sw)
    _osk_burst_and_check("kb-05-settings-closed", out_dir, False, sh, dock_h, sw)
    _launcher_activate("home")
    time.sleep(0.4)

    # 4. Chromium böngésző (világos oldal alul lévő szövegmezővel: villanás- és átméretezés-teszt)
    import urllib.parse
    html = (
        "<!doctype html><html><body style='margin:0;background:#f4f6f8;height:100vh;"
        "display:flex;flex-direction:column;justify-content:space-between;padding:18px;"
        "box-sizing:border-box;font-family:sans-serif'>"
        "<div style='color:#111827;font-size:20px;font-weight:600'>Chromium OSK teszt</div>"
        "<input id='q' value='Alul lévő beviteli mező' "
        "style='font-size:22px;padding:12px 16px;border:3px solid #0b66c3;border-radius:10px;"
        "background:#ffffff;color:#111827;width:70%'>"
        "</body></html>"
    )
    data_url = "data:text/html;charset=utf-8," + urllib.parse.quote(html)
    before_cids = {w.get("app_id") for w in toplevels.list_windows() if "chrom" in (w.get("app_id") or "").lower()}
    subprocess.Popen(["chromium", "--ozone-platform=wayland", "--new-window", data_url],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    cwin = None
    for _ in range(40):
        time.sleep(0.2)
        wins = toplevels.list_windows()
        cwin = _find_chromium_window(wins, before_cids=before_cids)
        if cwin:
            break
    time.sleep(0.8)
    if cwin:
        check(
            (cwin.get("app_id") or "").strip().lower() in ("chromium", "chromium-browser"),
            f"[kb-chromium] deb Chromium ablak-azonosító (app_id={cwin.get('app_id')})",
        )
        toplevels.activate_window(cwin)
        _osk_set(False)
        time.sleep(0.4)
        grim_shot(out_dir, "kb-06-chromium-before", zoom_box=(0, 0, sw, sh - dock_h))
        _osk_burst_and_check("kb-06-chromium-open", out_dir, True, sh, dock_h, sw, wait_after=0.5)
        ws = toplevels.list_windows()
        cw = next((w for w in ws if w.get("app_id") == cwin["app_id"] and not w.get("minimized")), None)
        if cw:
            sz = toplevels.query_toplevel_size(app_id=cw["app_id"], timeout=1.0)
            check(sz is not None and sz[1] <= sh - dock_h - 300,
                  f"[kb-chromium] az ablak átméreteződik a billentyűzet fölé (sz={sz})")
        _osk_burst_and_check("kb-07-chromium-closed", out_dir, False, sh, dock_h, sw, wait_after=0.5)
        ws2 = toplevels.list_windows()
        cw2 = next((w for w in ws2 if w.get("app_id") == cwin["app_id"] and not w.get("minimized")), None)
        if cw2:
            sz2 = toplevels.query_toplevel_size(app_id=cw2["app_id"], timeout=1.0)
            check(sz2 is not None and sz2[1] >= sh - dock_h - bar_h - 16,
                  f"[kb-chromium] bezáráskor visszaáll teljes magasságra (sz={sz2})")
        subprocess.run(["wlrctl", "toplevel", "close", cwin["app_id"]],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.4)
    else:
        bad("[kb-chromium] Chromium ablak megnyitása sikertelen")

    # 4b. YouTube Music PWA átméretezés + visszaállítás
    desktop_p = os.path.expanduser(
        "~/.local/share/applications/chrome-cinhimbnkkaeohfgghhklpknlkffjgod-Default.desktop"
    )
    if os.path.isfile(desktop_p):
        subprocess.Popen(["gio", "launch", desktop_p],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(2.5)
        _osk_set(True)
        time.sleep(0.55)
        ws = {w.get("app_id"): w for w in toplevels.list_windows()}
        pw = next((w for aid, w in ws.items() if "youtube" in (aid or "").lower() and not w.get("minimized")), None)
        if pw:
            sz = toplevels.query_toplevel_size(app_id=pw["app_id"], timeout=1.0)
            check(sz is not None and sz[1] <= sh - dock_h - 300,
                  f"[kb-ytm] a PWA átméreteződik a billentyűzet fölé (sz={sz})")
        _osk_set(False)
        time.sleep(0.55)
        ws2 = {w.get("app_id"): w for w in toplevels.list_windows()}
        pw2 = next((w for aid, w in ws2.items() if "youtube" in (aid or "").lower() and not w.get("minimized")), None)
        if pw2:
            sz2 = toplevels.query_toplevel_size(app_id=pw2["app_id"], timeout=1.0)
            check(sz2 is not None and sz2[1] >= sh - dock_h - bar_h - 16,
                  f"[kb-ytm] bezáráskor visszaáll teljes magasságra (sz={sz2})")
        close_id = (pw or pw2 or {}).get("app_id") or "chrome-music.youtube.com__-Default"
        subprocess.run(["wlrctl", "toplevel", "close", close_id],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.4)

    # 5. Android app (Beállítások: nem zsugorodik össze, nincs fekete villanás)
    ok_and, _msg_and = android.launch_app("com.android.settings")
    check(ok_and, f"[kb-android] Android Beállítások indítása: {_msg_and}")
    if ok_and:
        # Az ablak megjelenésére várunk (bezárt app után a hideg indulás 1,5 mp-nél tovább tarthat);
        # ha nincs ablak, az hiba, nem csendes kihagyás
        aw = None
        for _ in range(30):
            aw = next((w for w in toplevels.list_windows()
                       if toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")), None)
            if aw:
                break
            time.sleep(0.2)
        time.sleep(1.0)
        grim_shot(out_dir, "kb-08-android-before", zoom_box=(0, 0, sw, sh // 2))
        _osk_burst_and_check("kb-08-android-open", out_dir, True, sh, dock_h, sw, wait_after=0.45)
        if check(aw is not None, "[kb-android] látható Android ablak"):
            sz_a = toplevels.query_toplevel_size(app_id=aw["app_id"], timeout=1.0)
            land_w, land_h = android.mode_dimensions("landscape")
            check(sz_a is not None and abs(sz_a[0] - land_w) <= 6 and abs(sz_a[1] - land_h) <= 6,
                  f"[kb-android] megtartja a teljes {land_w}x{land_h} méretet (sz={sz_a})")
        _osk_burst_and_check("kb-09-android-closed", out_dir, False, sh, dock_h, sw, wait_after=0.45)
        android.close_active()
        time.sleep(0.5)


KEEP_APP_IDS = ("io.pi5touchhome.Launcher",)


def close_all_windows(timeout_s=8.0):
    """Tiszta kiinduló állapot: minden nyitott alkalmazásablak bezárása (Android appok
    force-stoppal, osztó leállítva, billentyűzet elrejtve), csak a Launcher marad.

    A futás előtt nyitva hagyott ablak (pl. YouTube PWA, egy videóoldalon álló Android
    YouTube) korábban hamis hibákat okozott: fókuszt lopott, és más állapotból indult az
    ablakkezelés."""
    import splitter
    splitter.stop_if_running()
    _osk_set(False)
    if android.is_fixed_window():
        for pkg in list(android.get_open_packages()):
            android.close_app(pkg, keep_hidden=True)
    if any(toplevels.is_android_app_id(w.get("app_id")) for w in toplevels.list_windows()):
        android.close_active()
    deadline = time.monotonic() + timeout_s
    left = []
    while True:
        left = [w for w in toplevels.list_windows()
                if (w.get("app_id") or "") not in KEEP_APP_IDS
                and not toplevels.is_ignored_window(w.get("app_id"), w.get("title"))]
        if not left or time.monotonic() >= deadline:
            break
        for w in left:
            aid = w.get("app_id") or ""
            if toplevels.is_android_app_id(aid):
                if aid.lower().startswith("waydroid."):
                    android.close_app(aid.split(".", 1)[1].strip(), keep_hidden=True)
                else:
                    android.close_active()
            elif aid:
                # S-01: Android-ablakra SOHA nem küldünk Wayland close-t
                subprocess.run(["wlrctl", "toplevel", "close", aid], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        time.sleep(0.6)
    android.clear_runtime_state()
    subprocess.run(["wtype", "-M", "logo", "-k", "h", "-m", "logo"], check=False)
    time.sleep(0.6)
    check(not left, "[00-tiszta] minden ablak bezárva a futás előtt"
          + (f" (maradt: {[w.get('app_id') for w in left]})" if left else ""))


def check_video_rotation(out_dir, land_sz, port_dims):
    """Regresszió (v0.3 fix3): videóoldalon álló YouTube-nál az álló ↔ fekvő váltás után az
    app maga teljes képernyős videóra vált (fs=0 → 1). Ezt a saját átméretezésünk okozza,
    ezért a figyelő nem kapcsolhat labwc teljes képernyőre (korábban 1280×716-on ragadt)."""
    port_pw, port_ch, port_x = port_dims
    subprocess.run(["timeout", "15", "waydroid", "app", "intent", "android.intent.action.VIEW",
                    "https://www.youtube.com/watch?v=jNQXAC9IVRw"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(5.0)
    check_step("20b-yt-video", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)
    android.toggle_window()
    time.sleep(2.5)
    check_step("20c-yt-video-allo", out_dir, expect_size=(port_pw, port_ch), expect_x=port_x,
               expect_fs=False, expect_max=False)
    android.toggle_window()
    check_step("20d-yt-video-fekvo", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)
    # A figyelő 1,2 mp-enként kérdez, a YouTube ~1–2 mp alatt vált: a késői hamis belépést is el kell kapni
    time.sleep(4.0)
    check_step("20e-yt-video-fekvo-utana", out_dir, expect_size=land_sz, expect_x=0,
               expect_fs=False, expect_max=True)


def check_home_dock_visible(img, sw, sh, dock_h, since_ts=0.0):
    """Ellenőrzi, hogy a Kezdőlapon a dokk teljesen a waybar fölött van és 0 dock_overlap történt."""
    bar_top = max(0, int(sh) - int(dock_h))
    expected_h = bar_top
    if img is not None and img.height >= sh and bar_top + 10 < sh:
        above_y = max(0, bar_top - 4)
        in_bar_y = min(sh - 1, bar_top + 10)
        xs = [int(sw * 0.12), int(sw * 0.5), int(sw * 0.88)]
        diffs = [
            max(abs(img.getpixel((x, above_y))[c] - img.getpixel((x, in_bar_y))[c]) for c in range(3))
            for x in xs
        ]
        check(
            max(diffs) >= 8,
            f"a Kezdőlap képernyőképen elkülönül az alsó sáv ({bar_top}px, kontraszt={max(diffs)})",
        )
    sdt = datetime.datetime.fromtimestamp(since_ts).astimezone() if since_ts else None
    recs = event_log.read_events(start_dt=sdt, limit=400)
    overlaps = [r for r in recs if r.get("cat") == "ui" and r.get("ev") == "dock_overlap"]
    check(len(overlaps) == 0, f"nincs dock_overlap az eseménynaplóban (db={len(overlaps)})")
    geoms = [
        r for r in recs
        if r.get("cat") == "ui" and r.get("ev") == "launcher_geom" and (r.get("d") or {}).get("page") == "home"
    ]
    if geoms:
        d = geoms[-1].get("d") or {}
        h = int(d.get("h") or 0)
        dbot = d.get("dock_bottom")
        wb_vis = bool(d.get("wb_vis"))
        geom_ok = wb_vis and abs(h - expected_h) <= 2 and (dbot is None or float(dbot) <= expected_h + 2)
        check(
            geom_ok,
            f"Kezdőlap dokk az alsó sáv fölött (h={h}, elvárt={expected_h}, dock_bottom={dbot}, wb_vis={wb_vis})",
        )
    else:
        check(False, "van friss launcher_geom bejegyzés a Kezdőlapról")


def _run_android_fixed_smoke(out_dir, sw, sh, dock_h, bar_h):
    """Android füstteszt az aktuális fix ablak módban (android.fixed_window=True)."""
    cw, ch, _dh, _bh = android.client_dimensions()
    land_sz = (cw, ch)
    ui_scale = _ui_scale_for_display()
    btn_rects = _header_button_rects(sw, ui_scale)

    def _btn_center(name):
        x0, y0, x1, y1 = btn_rects[name]
        return (x0 + x1) // 2, (y0 + y1) // 2

    if not _is_android_app_installed("com.google.android.youtube"):
        print("  KIHAGYVA: [android-fixed] YouTube Android app nincs telepítve, YouTube-lépések kihagyva", flush=True)
        ok_play, msg_play = android.launch_app("com.android.vending")
        check(ok_play, f"[09-play-aruhaz] Play Áruház indítása (fix mód): {msg_play}")
        time.sleep(2.0)
        check_step(
            "09-play-aruhaz", out_dir,
            expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
            fixed_ui_scale=ui_scale,
        )
        android.close_app("com.android.vending", keep_hidden=True)
        time.sleep(1.0)
        return

    # 2. YouTube Android app indítása → fix ablakméret (0, bar_h) + saját 3 gombos fejléc
    ok_launch, msg = android.launch_app("com.google.android.youtube")
    check(ok_launch, f"[02-yt-inditas] YouTube indítása (fix mód): {msg}")
    time.sleep(2.5)
    check_step(
        "02-yt-inditas", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 2b. YouTube → Appváltó nyit/zár → az app végig nem lerakott
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    time.sleep(0.8)
    wd_during_sw = [
        w for w in toplevels.list_windows()
        if toplevels.is_android_app_id(w.get("app_id"))
    ]
    check(
        bool(wd_during_sw) and not any(w.get("minimized") for w in wd_during_sw),
        f"[02b-yt-appvalto-nyitva] Appváltó nyitva: YouTube nem rakódott le ({wd_during_sw})",
    )
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    time.sleep(0.6)
    wd_after_sw = [
        w for w in toplevels.list_windows()
        if toplevels.is_android_app_id(w.get("app_id"))
    ]
    check(
        bool(wd_after_sw) and not any(w.get("minimized") for w in wd_after_sw),
        f"[02b-yt-appvalto-zarva] Appváltó bezárva: YouTube változatlanul elöl ({wd_after_sw})",
    )
    check_step(
        "02b-yt-appvalto-utan", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 3. Saját 3 gombos fejléc: Teljes képernyő gomb (⛶) megnyomása
    _click_screen(*_btn_center("fullscreen"))
    time.sleep(1.5)
    check_step("03-yt-fs-felejc-gomb", out_dir, expect_size=(sw, sh), expect_fs=True, expect_max=False)

    # 4. Kilépés alulról felhúzással (nav.py edge-bottom) → vissza fix ablakmódba
    nav.edge_gesture("bottom")
    time.sleep(1.2)
    check_step(
        "04-yt-fs-ki-edge", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 5. Teljes képernyő és kilépés az alsó szélre vitt egérrel (fullscreen_edge)
    fullscreen_watch.toggle_active_fullscreen()
    time.sleep(1.2)
    check_step("05-yt-fs-toggle", out_dir, expect_size=(sw, sh), expect_fs=True, expect_max=False)
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False, timeout=3)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "300", "500"], check=False, timeout=3)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "0", "500"], check=False, timeout=3)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "0", "200"], check=False, timeout=3)
    time.sleep(1.2)
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False, timeout=3)
    check_step(
        "06-yt-fs-ki-eger", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 6. Teljes képernyő és kilépés Vissza gombbal (nav.go_back)
    fullscreen_watch.toggle_active_fullscreen()
    time.sleep(1.2)
    check_step("07-yt-fs-back-elott", out_dir, expect_size=(sw, sh), expect_fs=True, expect_max=False)
    nav.go_back()
    time.sleep(1.2)
    check_step(
        "08-yt-fs-ki-back", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 7. Több párhuzamos Android app (Play Áruház ↔ YouTube): fix módban mindkettő teljes szélességű
    ok_play, msg_play = android.launch_app("com.android.vending")
    check(ok_play, f"[09-play-aruhaz] Play Áruház indítása (fix mód): {msg_play}")
    time.sleep(2.0)
    check_step(
        "09-play-aruhaz", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )
    android.launch_app("com.google.android.youtube")
    time.sleep(1.5)
    check_step(
        "10-yt-play-utan", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )
    open_set = set(android.get_open_packages())
    check(
        {"com.android.vending", "com.google.android.youtube"}.issubset(open_set),
        f"[10-nyitott-appok] mindkét Android app a háttérben marad (open={sorted(open_set)})",
    )

    # 8. Saját 3 gombos fejléc: Lerakás (_) gomb és visszahozás az Appváltóból
    _click_screen(*_btn_center("minimize"))
    time.sleep(1.0)
    vis_after_min = [
        w for w in toplevels.list_windows()
        if toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")
    ]
    check(not vis_after_min, f"[11-yt-lerakas] a '_' fejlécgomb lerakta az ablakot (maradt={vis_after_min})")
    check(
        "com.google.android.youtube" in android.get_open_packages(),
        "[11-yt-lerakas] lerakás után a csomag nyitva marad az open_packages listában",
    )
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    time.sleep(1.0)
    grim_shot(out_dir, "11-appvalto", zoom_box=(0, int(sh * 0.3), sw // 2, int(sh * 0.7)))
    subprocess.run(["wtype", "-k", "Escape"], check=False, timeout=3)
    time.sleep(0.4)
    android.launch_app("com.google.android.youtube")
    time.sleep(1.0)
    check_step(
        "12-yt-visszahozva", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 9. Saját 3 gombos fejléc: Bezárás (X) gomb + S-01 ellenőrzés (nincs Wayland close Androidra)
    t_close = time.time()
    _click_screen(*_btn_center("close"))
    time.sleep(1.2)
    open_after_x = android.get_open_packages()
    check(
        "com.google.android.youtube" not in open_after_x,
        f"[13-yt-bezaras-x] a fejléc 'X' gombja bezárta a YouTube-ot (open={open_after_x})",
    )
    check(
        "com.android.vending" in open_after_x,
        f"[13-yt-bezaras-x] a másik háttérapp (Play Áruház) nyitva maradt (open={open_after_x})",
    )
    vis_after_x = [
        w for w in toplevels.list_windows()
        if toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")
    ]
    check(
        not vis_after_x,
        f"[13-yt-bezaras-x] bezárás után nem ugrik elő váratlan háttérapp (vis={vis_after_x})",
    )
    sdt_close = datetime.datetime.fromtimestamp(t_close - 1.0).astimezone()
    close_evs = [
        r for r in event_log.read_events(start_dt=sdt_close, limit=100)
        if r.get("cat") == "app" and r.get("ev") == "close"
        and (r.get("d") or {}).get("pkg") == "com.google.android.youtube"
    ]
    check(bool(close_evs), "[13-yt-bezaras-x] az app/close esemény naplózódott az X gomb után")

    # Play Áruház előtérbe hozása, majd bezárás toplevels.close_window-val (S-01: Wayland opcode 5 nélkül)
    android.launch_app("com.android.vending")
    time.sleep(1.5)
    check_step(
        "14-play-ujra", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )
    w_play = next(
        (w for w in toplevels.list_windows() if toplevels.is_android_app_id(w.get("app_id"))),
        None,
    )
    closed_via_tl = toplevels.close_window(w_play) if w_play else False
    check(closed_via_tl, "[15-play-s01-bezaras] toplevels.close_window sikeres Waydroid ablakra (S-01)")
    time.sleep(1.5)
    check(
        not android.get_open_packages(),
        f"[15-play-s01-bezaras] minden Android csomag bezárva (open={android.get_open_packages()})",
    )
    r_wd = subprocess.run(["waydroid", "status"], capture_output=True, text=True, timeout=10, check=False)
    check(
        r_wd.returncode == 0 and "running" in (r_wd.stdout or "").lower(),
        f"[15-play-s01-bezaras] Waydroid konténer él bezárás után (hwcomposer SIGSEGV nélkül, rc={r_wd.returncode})",
    )


def _run_android_legacy_smoke(out_dir, sw, sh, dock_h, bar_h):
    """Régi (android.fixed_window=False) Android füstteszt – a mód kivezetéséig megtartva."""
    land_sz = android.mode_dimensions("landscape")
    port_pw, port_ch, port_x = display.portrait_geometry(sw, sh, dock_h, bar_h=bar_h)
    half_w, half_ch, _ = android.expected_dimensions("split_left")

    if not _is_android_app_installed("com.google.android.youtube"):
        print("  KIHAGYVA: [android-legacy] YouTube Android app nincs telepítve, YouTube-lépések kihagyva", flush=True)
        return

    # 2. YouTube Android app indítása → normál teljes méret
    ok_launch, msg = android.launch_app("com.google.android.youtube")
    check(ok_launch, f"[02-yt-inditas] YouTube indítása: {msg}")
    time.sleep(2.5)
    check_step("02-yt-inditas", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # 3. Álló ↔ fekvő váltás (kicsi)
    android.toggle_window()
    check_step("03-yt-allo", out_dir, expect_size=(port_pw, port_ch), expect_x=port_x, expect_fs=False, expect_max=False)

    # 4. Állóból közvetlenül felezés (a korábbi 60%-os csonka fejléc hiba!)
    subprocess.run([sys.executable, os.path.join(SRC, "splitter.py"), "half", "left"], check=False, timeout=5)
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
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False, timeout=3)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "300", "500"], check=False, timeout=3)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "0", "500"], check=False, timeout=3)
    time.sleep(0.08)
    subprocess.run(["wlrctl", "pointer", "move", "0", "200"], check=False, timeout=3)
    time.sleep(1.0)
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False, timeout=3)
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
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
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
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    time.sleep(0.8)
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    time.sleep(1.0)
    grim_shot(out_dir, "19-appvalto", zoom_box=(0, int(sh * 0.3), sw // 2, int(sh * 0.7)))
    subprocess.run(["wtype", "-k", "Escape"], check=False, timeout=3)
    time.sleep(0.4)
    w_yt = next((w for w in toplevels.list_windows() if toplevels.is_android_app_id(w.get("app_id"))), None)
    if w_yt:
        toplevels.activate_window(w_yt)
    time.sleep(0.6)
    check_step("20-yt-visszahozva", out_dir, expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=True)

    # 13b. Videóoldal + forgatás: az app saját teljes képernyője nem kapcsolhat labwc fullscreent
    check_video_rotation(out_dir, land_sz, (port_pw, port_ch, port_x))
    android.close_active()
    time.sleep(0.8)


def run_smoke(out_dir=None, kb_only=False):
    started_ts = time.time()
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    sw, sh, dock_h = android.window_dimensions()
    bar_h = android.titlebar_height()

    print(f"== Pi5 Touch Home live_smoke ({sw}x{sh}, dock={dock_h}, bar={bar_h}, fixed={android.is_fixed_window()}) ==", flush=True)

    # 0. Tiszta állapot (a futás előtt nyitva hagyott ablakok bezárása)
    close_all_windows()

    if kb_only:
        check_keyboard(out_dir, sw, sh, dock_h, bar_h)
        check_waybar_process()
        p_cnt = RESULTS.count(True)
        f_cnt = RESULTS.count(False)
        print(f"Eredmény: {p_cnt} OK, {f_cnt} HIBA", flush=True)
        return 0 if f_cnt == 0 else 1

    # 1. YouTube Music PWA fejlécikon
    check_ytm_pwa_icon(out_dir)

    if android.is_fixed_window():
        _run_android_fixed_smoke(out_dir, sw, sh, dock_h, bar_h)
    else:
        _run_android_legacy_smoke(out_dir, sw, sh, dock_h, bar_h)

    # 14. Képernyő-billentyűzet ellenőrzés (Kezdőlap, Összes app, Beállítások, Chromium, Android)
    check_keyboard(out_dir, sw, sh, dock_h, bar_h)

    # Tiszta lezárás → Kezdőlap kép
    android.close_active()
    time.sleep(0.8)
    check_waybar_process()
    home_img = grim_shot(out_dir, "21-kezdolap", zoom_box=(0, sh - dock_h - 4, sw // 2, sh))
    check_home_dock_visible(home_img, sw, sh, dock_h, since_ts=started_ts)

    p_cnt = RESULTS.count(True)
    f_cnt = RESULTS.count(False)
    print(f"Eredmény: {p_cnt} OK, {f_cnt} HIBA", flush=True)
    return 0 if f_cnt == 0 else 1


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="Képek + 3x kivágások mentési mappája")
    ap.add_argument("--kb-only", action="store_true", help="Csak a billentyűzet tesztek futtatása")
    args = ap.parse_args(argv[1:])
    return run_smoke(out_dir=args.out, kb_only=args.kb_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
