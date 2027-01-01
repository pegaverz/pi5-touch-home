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
import io
import json
import os
import re
import subprocess
import sys
import time

# SSH-ból indítva hiányzik; nélküle a Chromium X11-et keres és azonnal kilép
os.environ.setdefault("XDG_SESSION_TYPE", "wayland")

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src") if os.path.isdir(os.path.join(HERE, "src")) else os.path.abspath(
    os.path.join(HERE, "..", "src")
)
if os.path.isdir("/opt/pi5-touch-home") and not os.path.isfile(os.path.join(SRC, "android.py")):
    SRC = "/opt/pi5-touch-home"
sys.path.insert(0, SRC)

import android  # noqa: E402
import close_question  # noqa: E402
import design  # noqa: E402
import display  # noqa: E402
import display_brightness  # noqa: E402
import event_log  # noqa: E402
import fullscreen_watch  # noqa: E402
import nav  # noqa: E402
import osk_layout  # noqa: E402
import screenshot  # noqa: E402
import settings  # noqa: E402
import toplevels  # noqa: E402
import bar_layout  # noqa: E402
import bar_link  # noqa: E402
import waybar_nav  # noqa: E402

ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
RESULTS = []
SKIPPED = []


def ok(msg):
    RESULTS.append(True)
    print(f"  OK: {msg}", flush=True)


def bad(msg):
    RESULTS.append(False)
    print(f"  HIBA: {msg}", flush=True)


def skip(msg):
    SKIPPED.append(msg)
    print(f"  KIHAGYVA: {msg}", flush=True)


def check(cond, msg):
    (ok if cond else bad)(msg)
    return cond


def _run_step(name, fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        bad(f"[{name}] váratlan hiba: {e}")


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
    tname, _align = display.resolved_appearance(cfg=cfg, now=now)
    h = design.palette(tname)["bar"].lstrip("#")
    bar = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    return bar, bar


def bar_at():
    """A sáv gombjainak közepe: {gomb: x}, és az üres részek közepe ("üres")."""
    if bar_link.own_pid():
        with open(os.path.join(bar_link.run_dir(), "bar-layout.json"), encoding="utf-8") as f:
            lay = bar_layout.unpack(json.load(f))
        zones, gaps = lay.zones, bar_layout.gaps(lay)
    else:
        sw, align = 1280, design.nav_align_mode(settings.load())
        names = [(x, design.bar_button_at(x, sw, _ui_scale_for_display(), align)) for x in range(sw)]
        spans = {n: [x for x, m in names if m == n] for n in {m for _x, m in names} - {None}}
        zones = [("status" if n == "custom/quick" else n.split("/")[1], xs[0], xs[-1]) for n, xs in spans.items()]
        gaps = design.bar_gaps(sw, _ui_scale_for_display(), align)
    return {**{n: (a + b) // 2 for n, a, b in zones}, "üres": [(a + b) // 2 for a, b in gaps]}


def check_waybar_process():
    """Pontosan egy alsó sáv fut: a saját, vagy a tartalék (waybar) a figyelőivel."""
    procs = display.find_waybar_processes()
    own = [p for p in procs if p[1]]
    foreign = [p for p in procs if not p[1]]
    check(len(foreign) == 0, f"nincs idegen / konfig nélküli waybar (talált: {[p[2] for p in foreign]})")
    if bar_link.own_pid():
        check(not own, f"a saját sáv mellett nem fut waybar (db={len(own)})")
        return
    check(len(own) == 1, f"pontosan 1 saját waybar folyamat fut (db={len(own)})")
    for mod in ("switcher", "kb", "quick"):
        r = subprocess.run(
            ["pgrep", "-u", str(os.getuid()), "-f", f"waybar_nav\\.py watch {mod}$"],
            capture_output=True, text=True, check=False,
        )
        pids = [ln for ln in (r.stdout or "").splitlines() if ln.strip().isdigit()]
        check(len(pids) == 1, f"waybar figyelő '{mod}' pontosan 1 példányban fut (db={len(pids)})")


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
        tname, _align = display.resolved_appearance()
        wb_hx = design.palette(tname)["bar"].lstrip("#")
        wb_rgb = tuple(int(wb_hx[i:i + 2], 16) for i in (0, 2, 4))
        top_xs = (sw // 6, sw // 2, (sw * 5) // 6)
        bot_xs = (24, sw // 4, sw // 2, (sw * 3) // 4, sw - 24)
        top_pxs = [img.getpixel((x, 6)) for x in top_xs]
        bot_pxs = [img.getpixel((x, sh - 6)) for x in bot_xs]
        hdr_visible = all(near(p, act_rgb, 8) or near(p, ina_rgb, 8) for p in top_pxs)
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
            tname, _align = display.resolved_appearance()
            wb_hx = design.palette(tname)["bar"].lstrip("#")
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
        skip("[01-ytm-pwa] YouTube Music PWA nincs telepítve")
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


def _osk_shown():
    """A billentyűzet állapota a proxy szerint: True / False, vagy None, ha nem olvasható."""
    p = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                     "pi5-touch-home", "osk-state.json")
    try:
        with open(p, encoding="utf-8") as f:
            return bool(json.load(f).get("shown"))
    except (OSError, ValueError, AttributeError):
        return None


def osk_area_change(before, after, sw, sh, dock_h):
    """A billentyűzet helyén (a sáv fölött, a tényleges magasságában) megváltozott képpontok aránya."""
    pb, pa = before.load(), after.load()
    changed = tot = 0
    for y in range(sh - dock_h - osk_layout.expected_height() + 6, sh - dock_h - 4, 6):
        for x in range(10, sw - 10, 10):
            tot += 1
            changed += any(abs(int(pb[x, y][c]) - int(pa[x, y][c])) > 10 for c in range(3))
    return changed / max(1, tot)


def osk_really_switched(want, shown, change, min_change=0.35):
    """Csak akkor igaz, ha az állapot a kért, ÉS a képernyőn is látszik a váltás."""
    return shown is bool(want) and change >= min_change


def _osk_burst_and_check(label, out_dir, vis, sh, dock_h, sw, black_thresh=0.18, wait_after=0.35, use_bar_btn=False):
    """50 ms-os gyors sorozatképekkel figyeli a fekete villanást billentyűzet-váltáskor."""
    from PIL import Image
    # Alapkép a váltás előtt: villanás csak az, ami ehhez képest lesz fekete (egy eleve sötét
    # tartalom, pl. Android hibapárbeszéd elsötétített háttere, nem villanás)
    p0 = f"/tmp/_live_smoke_kb_{label}_base.ppm"
    subprocess.run(["grim", "-t", "ppm", p0], check=True, timeout=5)
    base_im = Image.open(p0).convert("RGB")
    base = base_im.load()
    try:
        os.remove(p0)
    except OSError:
        pass
    if use_bar_btn:
        subprocess.Popen(
            ["/opt/pi5-touch-home/osk-toggle.sh"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:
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
    # A villanásmentesség magában semmit nem ér: a meg sem nyíló billentyűzet sem villan
    p1 = f"/tmp/_live_smoke_kb_{label}_end.ppm"
    subprocess.run(["grim", "-t", "ppm", p1], check=True, timeout=5)
    change = osk_area_change(base_im, Image.open(p1).convert("RGB"), sw, sh, dock_h)
    try:
        os.remove(p1)
    except OSError:
        pass
    shown = _osk_shown()
    check(osk_really_switched(vis, shown, change),
          f"[{label}] a billentyűzet tényleg {'megjelent' if vis else 'eltűnt'} "
          f"(állapot={shown}, változott képterület={change:.0%})")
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


def _events_since(t0, cat=None):
    """Események `t0` óta. A napló legfeljebb FLUSH_INTERVAL_S késéssel kerül lemezre: azt kivárja."""
    time.sleep(max(0.0, t0 + event_log.FLUSH_INTERVAL_S + 0.3 - time.time()))
    return event_log.read_events(start_dt=datetime.datetime.fromtimestamp(t0).astimezone(),
                                 categories=[cat] if cat else None)


def check_keyboard_home(out_dir, win, sw, sh, dock_h, bar_h):
    """Nyitott billentyűzetnél: felülről húzásra semmi; alulról húzásra és a Kezdőlap gombra a Kezdőlap jön,
    és az ablak utána teljes magassággal tér vissza."""
    import touch_inject
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[kb-kezdolap] {e}")
        return

    def _open_osk():
        if not _osk_shown():
            subprocess.run(["/opt/pi5-touch-home/osk-toggle.sh"], check=False, timeout=5)
            time.sleep(1.2)
        return _osk_shown() is True

    def _size():
        return toplevels.query_toplevel_size(app_id=win["app_id"], identifier=win["identifier"], timeout=1.0)

    def _now():
        return next((w for w in toplevels.list_windows() if w.get("identifier") == win["identifier"]), {})

    try:
        opened, before = _open_osk(), grim_shot(None, "kb-felul-elott")
        touch.swipe(sw // 2, 3, sw // 2 + 5, int(sh * 0.36), 0.2)
        time.sleep(0.8)
        same, match = _pixels_same(before, grim_shot(None, "kb-felul-utan"), (0, 0, sw, int(sh * 0.3)))
        check(opened and same and _osk_shown() is True,
              f"[kb-kezdolap] felülről húzásra az ablak és a billentyűzet marad (egyezés={match:.3f})")
        for name, act in (
                ("az alulról húzás", lambda: touch.swipe(int(sw * 0.3), sh - 8, int(sw * 0.3) + 10, sh - 300, 0.15)),
                ("a gombról indított húzás", lambda: touch.swipe(sw // 2, sh - 8, sw // 2 + 10, sh - 300, 0.15)),
                ("a Kezdőlap gomb", lambda: subprocess.run(
                    [sys.executable, os.path.join(SRC, "nav.py"), "home", "--source", "waybar"], check=False, timeout=5))):
            opened, t0 = _open_osk(), time.time()
            act()
            _check_home("kb-kezdolap", f"nyitott billentyűzetnél {name}", 2.0)
            check(opened and _osk_shown() is False, f"[kb-kezdolap] {name} után a billentyűzet csukva")
            evs = _events_since(t0 - 0.1)
            live = [r for r in evs if r.get("ev") == "live_home" and (r.get("d") or {}).get("act") in ("home", "press")]
            other = [r.get("ev") for r in evs if r.get("ev") in ("exit_cover", "live_error", "live_timeout", "live_skip")]
            check(len(live) == 1 and not other,
                  f"[kb-kezdolap] {name}: az app élő képe megy a Kezdőlapra, az ikonja nem villan be ({len(live)}, {other})")
            toplevels.activate_window(_now())
            time.sleep(1.2)
            sz = _size()
            check(bool(_now().get("maximized")) and sz is not None and sz[1] >= sh - dock_h - bar_h - 16,
                  f"[kb-kezdolap] {name} után az ablak teljes magassággal jön vissza (sz={sz})")
        grim_shot(out_dir, "kb-08-kezdolap-utan")
    finally:
        touch.close()
        _osk_set(False)


def check_keyboard(out_dir, sw, sh, dock_h, bar_h):
    """Ellenőrzi a képernyő-billentyűzetet Kezdőlapon, Összes appban, Beállításokban, Chromiumban és Androidban."""
    # A Kezdőlap oldalain a program kérése szándékosan nem nyitja meg a billentyűzetet (csak
    # koppintás vagy a sáv gombja), ezért itt is a sáv gombjának valódi útja nyitja.
    # 1. Kezdőlap (nem rendeződhet át)
    subprocess.run(["wtype", "-M", "logo", "-k", "h", "-m", "logo"], check=False)
    time.sleep(0.6)
    home_before = grim_shot(out_dir, "kb-01-home-before", zoom_box=(0, int(sh * 0.3), sw // 2, sh - dock_h))
    home_open = _osk_burst_and_check("kb-02-home-open", out_dir, True, sh, dock_h, sw, use_bar_btn=True)
    if home_before is not None and home_open is not None:
        # A billentyűzet fölötti rész (óra feletti háttér + felső ikonsáv + időjárás teteje) nem mozdulhat el
        ok_top, ratio = _pixels_same(home_before, home_open, (0, 0, sw, int(sh * 0.42)))
        check(ok_top, f"[kb-home] a Kezdőlap elrendezése nem mozdul meg nyitáskor (egyezés={ratio:.1%})")
    _osk_burst_and_check("kb-03-home-closed", out_dir, False, sh, dock_h, sw)

    # 2. Beállítások szövegmező (Kezdőlap › Home Assistant URL)
    _launcher_activate("open-settings", "kezdolap")
    time.sleep(0.5)
    grim_shot(out_dir, "kb-05-settings-before", zoom_box=(int(sw * 0.25), 0, sw, sh - dock_h))
    _osk_burst_and_check("kb-05-settings-open", out_dir, True, sh, dock_h, sw, use_bar_btn=True)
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
        # A sáv billentyűzet gombjának valódi útját (osk-toggle.sh) használjuk!
        _osk_burst_and_check("kb-06-chromium-open", out_dir, True, sh, dock_h, sw, wait_after=0.5, use_bar_btn=True)
        ws = toplevels.list_windows()
        cw = next((w for w in ws if w.get("app_id") == cwin["app_id"] and not w.get("minimized")), None)
        if cw:
            sz = toplevels.query_toplevel_size(app_id=cw["app_id"], timeout=1.0)
            check(sz is not None and sz[1] <= sh - dock_h - osk_layout.expected_height() + 2,
                  f"[kb-chromium] az ablak átméreteződik a billentyűzet fölé (sz={sz})")
        _osk_burst_and_check("kb-07-chromium-closed", out_dir, False, sh, dock_h, sw, wait_after=0.5, use_bar_btn=True)
        ws2 = toplevels.list_windows()
        cw2 = next((w for w in ws2 if w.get("app_id") == cwin["app_id"] and not w.get("minimized")), None)
        if cw2:
            sz2 = toplevels.query_toplevel_size(app_id=cw2["app_id"], timeout=1.0)
            check(sz2 is not None and sz2[1] >= sh - dock_h - bar_h - 16,
                  f"[kb-chromium] bezáráskor visszaáll teljes magasságra (sz={sz2})")
        # Nyitott billentyűzetnél a Vissza csak azt zárja: az oldal és az app marad
        title = (cw2 or {}).get("title")
        subprocess.run(["/opt/pi5-touch-home/osk-toggle.sh"], check=False, timeout=5)
        time.sleep(0.8)
        shown_b = _osk_shown()
        nav.go_back()
        time.sleep(0.8)
        cw3 = next((w for w in toplevels.list_windows() if w.get("app_id") == cwin["app_id"]), None)
        check(shown_b is True and _osk_shown() is False and cw3 is not None and cw3.get("title") == title,
              f"[kb-chromium] a Vissza csak a billentyűzetet zárta be (nyitva volt={shown_b}, most={_osk_shown()})")
        check_keyboard_home(out_dir, cwin, sw, sh, dock_h, bar_h)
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
        time.sleep(4.0)
        subprocess.run(["/opt/pi5-touch-home/osk-toggle.sh"], check=False, timeout=5)
        time.sleep(1.0)
        ws = {w.get("app_id"): w for w in toplevels.list_windows()}
        pw = next((w for aid, w in ws.items() if "youtube" in (aid or "").lower() and not w.get("minimized")), None)
        if check(pw is not None, "[kb-ytm] a PWA ablaka megnyílt"):
            sz = toplevels.query_toplevel_size(app_id=pw["app_id"], timeout=1.0)
            check(sz is not None and sz[1] <= sh - dock_h - osk_layout.expected_height() + 2,
                  f"[kb-ytm] a PWA átméreteződik a billentyűzet fölé (sz={sz})")
        subprocess.run(["/opt/pi5-touch-home/osk-toggle.sh"], check=False, timeout=5)
        time.sleep(1.0)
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
    else:
        skip("[kb-ytm] YouTube Music PWA nincs telepítve")

    # 6. Elrejtő gomb (lefelé nyíl) valódi kattintása virtuális mutatóval
    _osk_set(False)
    time.sleep(0.3)
    subprocess.run(["/opt/pi5-touch-home/osk-toggle.sh"], check=False, timeout=5)
    time.sleep(0.7)
    grim_shot(out_dir, "kb-10-hide-before", zoom_box=(int(sw * 0.78), sh - dock_h - 110, sw, sh - dock_h))
    check(_osk_shown() is True, "[kb-hide-key] az elrejtés előtt a billentyűzet tényleg nyitva van")
    # Az elrejtő gomb helye a bekapcsolt kiosztás-változatban
    with open(osk_layout.TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    keys = osk_layout.key_centers(tpl, osk_layout.variant(), sw, sh, dock_h, display.state()["scale_factor"])
    hx, hy = next((int(x), int(y)) for _r, k, x, y in keys if k == "hide_kb")
    _click_screen(hx, hy)
    time.sleep(0.6)
    grim_shot(out_dir, "kb-10-hide-after", zoom_box=(int(sw * 0.78), sh - dock_h - 110, sw, sh - dock_h))
    shown_after = _osk_shown()
    check(shown_after is False, f"[kb-hide-key] az elrejtő gombra kattintás eltüntette a billentyűzetet (shown={shown_after})")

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
        _osk_burst_and_check("kb-08-android-open", out_dir, True, sh, dock_h, sw, wait_after=0.45, use_bar_btn=True)
        if check(aw is not None, "[kb-android] látható Android ablak"):
            sz_a = toplevels.query_toplevel_size(app_id=aw["app_id"], timeout=1.0)
            disp_w, disp_h = android.window_dimensions()[:2]
            check(sz_a is not None and abs(sz_a[0] - disp_w) <= 6 and abs(sz_a[1] - disp_h) <= 6,
                  f"[kb-android] megtartja a teljes {disp_w}x{disp_h} méretet (sz={sz_a})")
        _osk_burst_and_check("kb-09-android-closed", out_dir, False, sh, dock_h, sw, wait_after=0.45, use_bar_btn=True)
        android.close_active()
        time.sleep(0.5)


KEEP_APP_IDS = ("io.pi5touchhome.Launcher",)


def open_app_windows():
    """A felhasználó nyitott ablakai (a lerakottak is)."""
    return [w for w in toplevels.list_windows()
            if (w.get("app_id") or "") not in KEEP_APP_IDS
            and not toplevels.is_ignored_window(w.get("app_id"), w.get("title"))]


def close_all_windows(timeout_s=8.0):
    """Tiszta kiinduló állapot: minden nyitott alkalmazásablak bezárása (Android appok
    force-stoppal, billentyűzet elrejtve), csak a Launcher marad.

    A futás előtt nyitva hagyott ablak (pl. YouTube PWA, egy videóoldalon álló Android
    YouTube) korábban hamis hibákat okozott: fókuszt lopott, és más állapotból indult az
    ablakkezelés."""
    _osk_set(False)
    for pkg in list(android.get_open_packages()):
        android.close_app(pkg, keep_hidden=True)
    if any(toplevels.is_android_app_id(w.get("app_id")) for w in toplevels.list_windows()):
        android.close_active()
    deadline = time.monotonic() + timeout_s
    left = []
    while True:
        left = open_app_windows()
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


def check_home_dock_visible(img, sw, sh, dock_h, since_ts=0.0):
    """A Kezdőlapon az appsor teljesen a waybar fölött van, és 0 dock_overlap történt."""
    bar_top = max(0, int(sh) - int(dock_h))
    expected_h = bar_top
    if img is not None and img.height >= sh and bar_top + 10 < sh:
        want = header_bg_colors()[0]
        xs = [int(sw * 0.02), int(sw * 0.5), int(sw * 0.98)]
        check(all(near(img.getpixel((x, min(sh - 1, bar_top + 1)))[:3], want, 6) for x in xs)
              and not all(near(img.getpixel((x, bar_top - 100))[:3], want, 2) for x in xs),
              f"a Kezdőlap képernyőképen az alsó sáv a helyén, fölötte a Kezdőlap ({bar_top}px)")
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


def open_from_launcher(step_name, pkg, label, max_s):
    """App nyitása a launcher saját útján (a csempéje akciójával), és az indítókép idejének mérése.

    Az `android.launch_app` megkerüli az indítóképet, ezért azzal nem látszana, ha beragad.
    """
    tiles = [t for t in (settings.load().get("tiles") or []) if t.get("enabled", True)]
    idx = next((i for i, t in enumerate(tiles)
                if t.get("type") == "android" and t.get("package") == pkg), None)
    act, arg = ("launch-tile", str(idx)) if idx is not None else ("launch-android", pkg)
    t0 = time.time()
    r = subprocess.run(
        ["busctl", "--user", "call", "io.pi5touchhome.Launcher", "/io/pi5touchhome/Launcher",
         "org.gtk.Actions", "Activate", "sava{sv}", act, "1", "s", arg, "0"],
        capture_output=True, text=True, timeout=5, check=False)
    check(r.returncode == 0, f"[{step_name}] {label} nyitása a launcherből ({act})")
    since = datetime.datetime.fromtimestamp(t0 - 0.2).astimezone()
    ready = None
    end = time.monotonic() + max_s + 5.0
    while ready is None and time.monotonic() < end:
        time.sleep(0.25)
        ready = next((x.get("d") or {} for x in event_log.read_events(start_dt=since, limit=200)
                      if x.get("ev") == "splash_ready" and (x.get("d") or {}).get("pkg") == pkg), None)
    ms = int((ready or {}).get("ms") or 0)
    check(ready is not None and ms <= max_s * 1000,
          f"[{step_name}] a „Betöltés…” kép {ms if ready else '–'} ms múlva eltűnt (határ {max_s:.0f} mp)")


def _run_android_fixed_smoke(out_dir, sw, sh, dock_h, bar_h):
    """Android füstteszt a fix kijelzőméretű (0,0 W×H, soha nem átméreteződő) ablak módban."""
    land_sz = (sw, sh)
    ui_scale = _ui_scale_for_display()
    btn_rects = _header_button_rects(sw, ui_scale)

    def _btn_center(name):
        x0, y0, x1, y1 = btn_rects[name]
        return (x0 + x1) // 2, (y0 + y1) // 2

    has_yt = _is_android_app_installed("com.google.android.youtube")
    primary_pkg = "com.google.android.youtube" if has_yt else "com.android.vending"
    primary_lbl = "YouTube" if has_yt else "Play Áruház"
    secondary_pkg = "com.android.vending" if has_yt else "com.android.settings"
    secondary_lbl = "Play Áruház" if has_yt else "Android Beállítások"
    if not has_yt:
        skip("[android-youtube] YouTube Android app nincs telepítve – a fix módú próbák Play Áruház + Android Beállítások appokkal futnak")

    # 2. Fő Android app indítása → fix ablakméret (0, bar_h) + saját 3 gombos fejléc
    open_from_launcher("02-inditas", primary_pkg, primary_lbl, max_s=14.0)
    time.sleep(1.0)
    check_step(
        "02-inditas", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 2b. Appváltó nyit/zár → az app végig nem lerakott
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    time.sleep(0.8)
    wd_during_sw = [
        w for w in toplevels.list_windows()
        if toplevels.is_android_app_id(w.get("app_id"))
    ]
    check(
        bool(wd_during_sw) and not any(w.get("minimized") for w in wd_during_sw),
        f"[02b-appvalto-nyitva] Appváltó nyitva: {primary_lbl} nem rakódott le ({wd_during_sw})",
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
        f"[02b-appvalto-zarva] Appváltó bezárva: {primary_lbl} változatlanul elöl ({wd_after_sw})",
    )
    check_step(
        "02b-appvalto-utan", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 3. Saját 3 gombos fejléc: Teljes képernyő gomb (⛶) megnyomása
    _click_screen(*_btn_center("fullscreen"))
    time.sleep(1.5)
    check_step("03-fs-fejlec-gomb", out_dir, expect_size=(sw, sh), expect_fs=True, expect_max=False)

    # 4. Kilépés felülről lehúzással (nav.py edge-top) → vissza fix ablakmódba
    nav.edge_gesture("top")
    time.sleep(1.2)
    check_step(
        "04-fs-ki-edge", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 5. Teljes képernyő és kilépés az alsó szélre vitt egérrel (fullscreen_edge)
    fullscreen_watch.toggle_active_fullscreen()
    time.sleep(1.2)
    check_step("05-fs-toggle", out_dir, expect_size=(sw, sh), expect_fs=True, expect_max=False)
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
        "06-fs-ki-eger", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 6. Teljes képernyő és kilépés Vissza gombbal (nav.go_back)
    fullscreen_watch.toggle_active_fullscreen()
    time.sleep(1.2)
    check_step("07-fs-back-elott", out_dir, expect_size=(sw, sh), expect_fs=True, expect_max=False)
    nav.go_back()
    time.sleep(1.2)
    check_step(
        "08-fs-ki-back", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 7. Több párhuzamos Android app: fix módban mindkettő teljes szélességű
    ok_sec, msg_sec = android.launch_app(secondary_pkg)
    check(ok_sec, f"[09-masodik-app] {secondary_lbl} indítása (fix mód): {msg_sec}")
    time.sleep(2.0)
    check_step(
        "09-masodik-app", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )
    android.launch_app(primary_pkg)
    time.sleep(1.5)
    check_step(
        "10-fo-masodik-utan", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )
    open_set = set(android.get_open_packages())
    check(
        {primary_pkg, secondary_pkg}.issubset(open_set),
        f"[10-nyitott-appok] mindkét Android app a háttérben marad (open={sorted(open_set)})",
    )

    # 8. Saját 3 gombos fejléc: Lerakás (_) gomb és visszahozás az Appváltóból
    _click_screen(*_btn_center("minimize"))
    time.sleep(1.0)
    vis_after_min = [
        w for w in toplevels.list_windows()
        if toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")
    ]
    check(not vis_after_min, f"[11-lerakas] a '_' fejlécgomb lerakta az ablakot (maradt={vis_after_min})")
    check(
        primary_pkg in android.get_open_packages(),
        "[11-lerakas] lerakás után a csomag nyitva marad az open_packages listában",
    )
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    time.sleep(1.0)
    grim_shot(out_dir, "11-appvalto", zoom_box=(0, int(sh * 0.3), sw // 2, int(sh * 0.7)))
    subprocess.run(["wtype", "-k", "Escape"], check=False, timeout=3)
    time.sleep(0.4)
    open_from_launcher("12-visszahozva", primary_pkg, primary_lbl, max_s=4.0)
    time.sleep(0.5)
    check_step(
        "12-visszahozva", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )

    # 9. Saját 3 gombos fejléc: Bezárás (X) gomb + S-01 ellenőrzés (nincs Wayland close Androidra)
    t_close = time.time()
    _click_screen(*_btn_center("close"))
    time.sleep(1.2)
    open_after_x = android.get_open_packages()
    check(
        primary_pkg not in open_after_x,
        f"[13-bezaras-x] a fejléc 'X' gombja bezárta: {primary_lbl} (open={open_after_x})",
    )
    check(
        secondary_pkg in open_after_x,
        f"[13-bezaras-x] a másik háttérapp ({secondary_lbl}) nyitva maradt (open={open_after_x})",
    )
    vis_after_x = [
        w for w in toplevels.list_windows()
        if toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")
    ]
    check(
        not vis_after_x,
        f"[13-bezaras-x] bezárás után nem ugrik elő váratlan háttérapp (vis={vis_after_x})",
    )
    sdt_close = datetime.datetime.fromtimestamp(t_close - 1.0).astimezone()
    close_evs = []
    deadline_ev = time.monotonic() + 3.0
    while True:
        close_evs = [
            r for r in event_log.read_events(start_dt=sdt_close, limit=200)
            if r.get("cat") == "app" and r.get("ev") == "close"
            and (r.get("d") or {}).get("pkg") == primary_pkg
        ]
        if close_evs or time.monotonic() >= deadline_ev:
            break
        time.sleep(0.25)
    check(bool(close_evs), "[13-bezaras-x] az app/close esemény naplózódott az X gomb után")

    # Második app előtérbe hozása, majd bezárás toplevels.close_window-val (S-01: Wayland opcode 5 nélkül)
    android.launch_app(secondary_pkg)
    time.sleep(1.5)
    check_step(
        "14-masodik-ujra", out_dir,
        expect_size=land_sz, expect_x=0, expect_fs=False, expect_max=False,
        fixed_ui_scale=ui_scale,
    )
    w_sec = next(
        (w for w in toplevels.list_windows() if toplevels.is_android_app_id(w.get("app_id"))),
        None,
    )
    closed_via_tl = toplevels.close_window(w_sec) if w_sec else False
    check(closed_via_tl, "[15-s01-bezaras] toplevels.close_window sikeres Waydroid ablakra (S-01)")
    time.sleep(1.5)
    check(
        not android.get_open_packages(),
        f"[15-s01-bezaras] minden Android csomag bezárva (open={android.get_open_packages()})",
    )
    r_wd = subprocess.run(["waydroid", "status"], capture_output=True, text=True, timeout=10, check=False)
    check(
        r_wd.returncode == 0 and "running" in (r_wd.stdout or "").lower(),
        f"[15-s01-bezaras] Waydroid konténer él bezárás után (hwcomposer SIGSEGV nélkül, rc={r_wd.returncode})",
    )


def _visible_apps():
    return [w.get("app_id") for w in open_app_windows() if not w.get("minimized")]


def _wait_home(max_s):
    """Hány mp múlva tűnt el minden app a Kezdőlap elől (None: nem tűnt el), és 1,5 mp-en belül visszaugrott-e."""
    t0 = time.monotonic()
    while _visible_apps():
        if time.monotonic() - t0 > max_s:
            return None, False
        time.sleep(0.03)
    took = time.monotonic() - t0
    back, end = False, time.monotonic() + 1.5
    while time.monotonic() < end and not back:
        back = bool(_visible_apps())
        time.sleep(0.05)
    return took, back


def _check_home(step, what, max_s):
    took, back = _wait_home(max_s)
    check(took is not None and not back,
          f"[{step}] {what}: {'nem jött a Kezdőlap' if took is None else f'Kezdőlap {took:.1f} mp múlva'}"
          + (", de az app visszaugrott" if back else ""))


def _fullscreen_video(touch):
    """A megnyitott YouTube egyik videója teljes képernyőre (1280x720-as helyek)."""
    touch.tap(400, 257)
    time.sleep(4.0)
    for _ in range(4):
        touch.tap(400, 270)
        time.sleep(0.35)
        touch.tap(805, 481)
        time.sleep(2.0)
        if fullscreen_watch.read_state().get("auto"):
            return True
    return False


def check_touch_nav(out_dir, sw, sh, dock_h, bar_h):
    """Vissza és szélmozdulatok valódi érintéssel: Android Beállítások (aloldal, gyökér) és teljes képernyős videó."""
    import touch_inject
    if (sw, sh) != (1280, 720):
        skip(f"[touch-nav] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[touch-nav] {e}")
        return
    bar_y = sh - dock_h // 2
    at = bar_at()

    def _back_btn():
        if "back" in at:
            touch.tap(at["back"], bar_y)
        else:
            touch.swipe(2, 300, 230, 315, 0.15)

    try:
        # Aloldalról a Vissza az appon belül marad; a gyökérről a Kezdőlap jön
        open_from_launcher("16-vissza", "com.android.settings", "Android Beállítások", max_s=14.0)
        time.sleep(2.0)
        box = (490, bar_h + 60, sw - 30, sh - dock_h - 20)      # a jobb hasáb
        root = grim_shot(out_dir, "16-gyoker")
        for name, act in (("a Vissza gomb", _back_btn),
                          ("a bal szélről húzás", lambda: touch.swipe(2, 300, 230, 315, 0.15)),
                          ("a jobb szélről húzás", lambda: touch.swipe(sw - 3, 300, sw - 230, 315, 0.15))):
            touch.tap(600, 262)
            time.sleep(1.8)
            sub = grim_shot(None, "aloldal")
            same, match = _pixels_same(root, sub, box, min_match=0.985)
            if not check(not same, f"[16-vissza] {name} előtt az aloldal nyílt meg ({match:.3f})"):
                continue
            act()
            time.sleep(1.8)
            same, match = _pixels_same(root, grim_shot(None, "vissza"), box, min_match=0.985)
            check("waydroid.com.android.settings" in _visible_apps() and same,
                  f"[16-vissza] {name} aloldalról egyet lép, és az appon belül marad ({match:.3f})")
        _back_btn()
        _check_home("17-gyoker", "Vissza az app gyökeréről", 4.0)
        android.close_app("com.android.settings", keep_hidden=True)

        # Teljes képernyős videóból egyetlen alulról húzás a Kezdőlapra visz
        yt = "com.google.android.youtube"
        if not _is_android_app_installed(yt):
            skip("[18-video] YouTube nincs telepítve")
            return
        open_from_launcher("18-video", yt, "YouTube", max_s=14.0)
        time.sleep(4.0)
        if not _fullscreen_video(touch):
            skip("[18-video] nem nyílt teljes képernyős videó (hálózat vagy a YouTube elrendezése)")
            return
        grim_shot(out_dir, "18-video-teljes")
        touch.swipe(640, sh - 8, 650, sh - 250, 0.15)
        _check_home("18-video", "egy alulról húzás a teljes képernyős videóból", 2.0)
        check(not any(w.get("fullscreen") for w in open_app_windows()), "[18-video] az app kilépett a teljes képernyőből")
        grim_shot(out_dir, "18-kezdolap")
    finally:
        touch.close()
        for pkg in list(android.get_open_packages()):
            android.close_app(pkg, keep_hidden=True)


def check_bar_swipe(sw, sh, dock_h):
    """Az alsó sáv minden gombjáról indított felhúzás csak a Kezdőlapra visz, a gomb nem sül el; a koppintás él."""
    import touch_inject
    if (sw, sh) != (1280, 720):
        skip(f"[bar-swipe] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[bar-swipe] {e}")
        return
    at = bar_at()
    pos = {name: at[k] for name, k in (("Vissza", "back"), ("Kezdőlap", "home"), ("Appváltó", "switcher"), ("Összes app", "apps"),
                                       ("billentyűzet", "kb"), ("Gyorsbeállítások", "status"), ("Otthon", "ha")) if k in at}
    y, app = sh - dock_h // 2, "org.gnome.Calculator"

    def _win():
        return next((w for w in toplevels.list_windows() if w.get("app_id") == app), None)

    def _panels():
        st = waybar_nav.read_launcher_state()
        return bool(st.get("switcher_open") or st.get("qs_open") or _osk_shown())

    def _front():
        toplevels.activate_window(_win())
        time.sleep(0.9)

    try:
        subprocess.Popen(["gnome-calculator"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        for _ in range(40):
            time.sleep(0.2)
            if _win():
                break
        else:
            bad("[bar-swipe] a Számológép nem indult el")
            return
        t_all = time.time()
        for name, x in pos.items():
            for y0, where in ((y, ""), (sh - dock_h + 3, " fölső széléről")):
                _front()
                touch.swipe(x, y0, x + 8, sh - 300, 0.15)
                time.sleep(0.9)
                w = _win()
                check(w is not None and w.get("minimized") and not _panels(),
                      f"[bar-swipe] felhúzás: {name} gomb{where}: csak a Kezdőlap jön "
                      f"(ablak={'nincs' if w is None else 'lerakva' if w.get('minimized') else 'elöl'})")
        clicks = [(r.get("d") or {}).get("btn") for r in _events_since(t_all, "bar") if r.get("ev") == "click"]
        check(not clicks, f"[bar-swipe] a felhúzások egyetlen gombot sem sütöttek el ({clicks})")
        # Koppintás kis remegéssel: a gomb működik, és nem késik érezhetően
        if "Kezdőlap" in pos:
            name, does = "Kezdőlap", "az app lerakva"

            def _done():
                w = _win()
                return w is not None and bool(w.get("minimized"))
        else:
            name, does = "Gyorsbeállítások", "a gyorspanel nyitva"

            def _done():
                return bool(waybar_nav.read_launcher_state().get("qs_open"))
        _front()
        t0 = time.monotonic()
        touch.down(pos[name], y)
        time.sleep(0.05)
        touch.move(pos[name] + 8, y - 8)
        time.sleep(0.05)
        touch.up()
        while not _done() and time.monotonic() - t0 < 3.0:
            time.sleep(0.01)
        took = time.monotonic() - t0
        check(_done() and took < 0.6, f"[bar-swipe] remegő koppintás ({name}): {does} ({took * 1000:.0f} ms)")
        if name == "Gyorsbeállítások" and waybar_nav.read_launcher_state().get("qs_open"):
            touch.tap(pos[name], y)
            time.sleep(0.6)
    finally:
        touch.close()
        if _win() is not None:
            toplevels.close_window(_win())


SLOW_APP = """
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk
def start(app):
    win = Gtk.ApplicationWindow(application=app, title="Lassan zarulo proba")
    win.connect("close-request", lambda w: GLib.timeout_add(2500, lambda: (w.destroy(), False)[1]) > 0)
    win.maximize()
    win.present()
app = Gtk.Application(application_id="hu.pi5touchhome.LassuProba")
app.connect("activate", start)
app.run([])
"""


def check_close_question(out_dir, sw, sh, dock_h):
    """X után a kérdező app és a kérdése elöl marad; a Kezdőlap csak a tényleges bezárulás után jön."""
    import tempfile
    import touch_inject
    if (sw, sh) != (1280, 720):
        skip(f"[x-kerdes] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[x-kerdes] {e}")
        return

    def _open(cmd):
        before = {w.get("identifier") for w in toplevels.list_windows()}
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(50):
            time.sleep(0.2)
            new = [w for w in open_app_windows() if w.get("identifier") not in before]
            if new:
                time.sleep(1.5)
                return new[0]
        bad(f"[x-kerdes] nem nyílt meg: {cmd[0]}")
        return None

    def _now(w):
        return next((x for x in toplevels.list_windows() if x.get("identifier") == w["identifier"]), None)

    def _asks(w):
        bus = close_question.Bus()
        try:
            cur = _now(w)
            return bool(cur and close_question.asking([cur], bus))
        finally:
            bus.close()

    def _key(*args):
        subprocess.run(["wtype", *args], check=False, timeout=5)

    def _x():
        _osk_set(False)
        time.sleep(0.6)
        subprocess.run([sys.executable, os.path.join(SRC, "nav.py"), "close", "--source", "titlebar"], check=False, timeout=5)

    def _question(w, name):
        time.sleep(1.2)
        cur = _now(w)
        check(cur is not None and not cur.get("minimized") and cur.get("active") and _asks(w),
              f"[x-kerdes] {name}: az ablak és a kérdés elöl marad")

    def _cancel(w, name):
        title = (_now(w) or {}).get("title")
        _key("-k", "Escape")
        time.sleep(0.8)
        cur = _now(w)
        check(cur is not None and not cur.get("minimized") and cur.get("title") == title and not _asks(w),
              f"[x-kerdes] {name}: Mégse után az app nyitva marad")

    def _answered(w, name, act):
        act()
        _check_home("x-kerdes", f"{name}: a válasz után", 2.0)
        check(_now(w) is None, f"[x-kerdes] {name}: az ablak bezárult")

    try:
        with tempfile.TemporaryDirectory() as tmp:
            ed = _open(["gnome-text-editor", "--new-window"])
            if ed is not None:
                _key("mentetlen")
                time.sleep(0.5)
                _x()
                _question(ed, "Szövegszerkesztő")
                grim_shot(out_dir, "19-x-kerdes")
                _cancel(ed, "Szövegszerkesztő")
                # Az Appváltó kártyájának X-e a lerakott appnál is előhozza a kérdést
                nav.go_home(source="test")
                time.sleep(1.2)
                subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"], check=False, timeout=5)
                time.sleep(1.4)
                touch.tap(874, 212)
                _question(ed, "Appváltó X")
                _answered(ed, "Appváltó X", lambda: touch.tap(640, 446))

            page = os.path.join(tmp, "kerdez.html")
            with open(page, "w", encoding="utf-8") as f:
                f.write("<title>Kerdezo proba</title><body style='background:#cde'>"
                        "<script>onbeforeunload=e=>{e.preventDefault();return 'x'}</script>")
            ch = _open(["chromium", "--ozone-platform=wayland", "--new-window", "file://" + page])
            if ch is not None:
                touch.tap(400, 420)      # a Chromium csak akkor kérdez, ha már hozzáértek az oldalhoz
                time.sleep(0.6)
                _x()
                _question(ch, "Chromium")
                _cancel(ch, "Chromium")
                _x()
                time.sleep(1.2)
                _answered(ch, "Chromium", lambda: _key("-k", "Return"))

            slow_py = os.path.join(tmp, "lassu.py")
            with open(slow_py, "w", encoding="utf-8") as f:
                f.write(SLOW_APP)
            slow = _open([sys.executable, slow_py])
            if slow is not None:
                _x()
                time.sleep(1.0)
                check(_now(slow) is not None and not _asks(slow), "[x-kerdes] a lassan záródó app nem számít kérdésnek")
                _check_home("x-kerdes", "a lassan záródó app után", 3.5)
    finally:
        touch.close()
        for w in open_app_windows():
            toplevels.close_window(w)


def check_edge_glow(out_dir, sw, sh, only=None):
    """A szélhúzás fénye valódi érintéssel: a tartott ujjnál van, a színe jó, és elengedés után eltűnik.
    `only`: csak ezek a lépések (beallitasok, kezdolap, chromium, youtube)."""
    import touch_inject
    if (sw, sh) != (1280, 720):
        skip(f"[szelfeny] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[szelfeny] {e}")
        return

    def _want(step):
        return not only or step in only

    fg_hex = design.BASE["dark"]["fg"].lstrip("#")
    fg_rgb = tuple(int(fg_hex[i:i + 2], 16) for i in (0, 2, 4))

    def _lit(img, x, around=None):
        """Az erős fehér csík sorai a kijelző szélén (edge_glow.COLORS['go']); a mellette lévő sötét folt
        megkülönbözteti a világos videókockától."""
        lo, hi = (max(0, around - 80), min(sh, around + 80)) if around is not None else (0, sh)
        halo_x = x + 14 if x < sw // 2 else x - 14
        return [y for y in range(lo, hi)
                if near(img.getpixel((x, y))[:3], fg_rgb, 32)
                and not near(img.getpixel((halo_x, y))[:3], fg_rgb, 32)]

    def _pull(name, side, y0, y1, back=None):
        """Behúzás 200 képponttal, `back`: ennyire vissza is viszi; kép a tartott ujjal, majd elengedve."""
        x0, sign = (3, 1) if side == "left" else (sw - 4, -1)
        touch.down(x0, y0)
        try:
            for i in range(1, 16):
                time.sleep(0.012)
                touch.move(x0 + sign * 200 * i / 15, y0 + (y1 - y0) * i / 15)
            time.sleep(0.15)
            held = grim_shot(out_dir, f"szelfeny-{name}")
            for i in range(1, 16) if back is not None else ():
                time.sleep(0.012)
                touch.move(x0 + sign * (200 + (back - 200) * i / 15), y1)
        finally:
            touch.up()
        time.sleep(0.45)
        return held, grim_shot(out_dir, f"szelfeny-{name}-utana")

    def _glow(name, side, y0, y1, what, **kw):
        x = 2 if side == "left" else sw - 3
        held, after = _pull(name, side, y0, y1, **kw)
        rows = _lit(held, x, around=y1)
        mid = sum(rows) / len(rows) if rows else -1
        check(len(rows) > 35 and abs(mid - y1) <= 12, f"[szelfeny] {what}: erős fehér csík az ujjnál (ujj={y1}, fény={mid:.0f})")
        check(len(_lit(after, x, around=y1)) < 20, f"[szelfeny] {what}: elengedés után eltűnik")

    def _page():
        return waybar_nav.read_launcher_state().get("page")

    def _wait_page(want, secs=2.0):
        end = time.monotonic() + secs
        while _page() != want and time.monotonic() < end:
            time.sleep(0.05)
        return _page() == want

    try:
        if _want("beallitasok"):
            for side in ("left", "right"):
                _launcher_activate("open-settings", "kezdolap")
                time.sleep(1.2)
                _glow(f"vissza-{side}", side, 300, 340, f"visszavitt ujj ({side})", back=10)
                check(_page() == "settings", f"[szelfeny] visszavitt ujj ({side}): nincs Vissza")
                _glow(f"beallitasok-{side}", side, 300, 340, f"Beállítások ({side})")
                check(_wait_page("home"), f"[szelfeny] Beállítások ({side}): a húzás visszalépett")
        if _want("kezdolap"):
            _launcher_activate("home")
            time.sleep(1.0)
            before = grim_shot(None, "szelfeny-elotte")
            held, after = _pull("kezdolap", "left", 300, 330)
            old, new = before.getpixel((12, 330)), held.getpixel((12, 330))
            diff = [n - o for n, o in zip(new, old, strict=True)]
            check(max(map(abs, diff)) >= 6 and not _lit(held, 2) and diff[1] - max(diff[0], diff[2]) <= 8,
                  f"[szelfeny] Kezdőlap: halvány szürke fény ({old} → {new})")
            check(near(after.getpixel((2, 330)), before.getpixel((2, 330)), 6), "[szelfeny] Kezdőlap: elengedés után eltűnik")
        if _want("chromium"):
            subprocess.Popen(["chromium", "--ozone-platform=wayland", "--new-window",
                              "data:text/html,<body style='background:%23405060'><input autofocus>"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            win = None
            for _ in range(60):
                time.sleep(0.25)
                win = _find_chromium_window(toplevels.list_windows())
                if win:
                    break
            if check(win is not None, "[szelfeny] a Chromium elindult"):
                time.sleep(2.5)
                _osk_set(False)
                time.sleep(0.8)
                held, _after = _pull("chromium", "left", 300, 330)
                check(not _lit(held, 2), "[szelfeny] Chromium: nincs fény")
                touch.tap(bar_at()["kb"], sh - 28)
                time.sleep(1.2)
                if check(_osk_shown(), "[szelfeny] Chromium: a billentyűzet kinyílt"):
                    _glow("chromium-bill", "left", 250, 280, "Chromium nyitott billentyűzettel")
                    time.sleep(0.6)
                    check(not _osk_shown(), "[szelfeny] a húzás a billentyűzetet zárta be")
                toplevels.close_window(win)
                time.sleep(1.0)
        if _want("youtube"):
            yt = "com.google.android.youtube"
            if not _is_android_app_installed(yt):
                skip("[szelfeny] YouTube nincs telepítve")
                return
            was_open = yt in android.get_open_packages()
            open_from_launcher("szelfeny", yt, "YouTube", max_s=14.0)
            time.sleep(4.0)
            if not _fullscreen_video(touch):
                skip("[szelfeny] nem nyílt teljes képernyős videó (hálózat vagy a YouTube elrendezése)")
                return
            _glow("youtube", "left", 300, 340, "YouTube teljes képernyőn")
            end_fs = time.monotonic() + 3.5
            while any(w.get("fullscreen") for w in open_app_windows()) and time.monotonic() < end_fs:
                time.sleep(0.1)
            check(not any(w.get("fullscreen") for w in open_app_windows()), "[szelfeny] YouTube: a húzás kilépett a teljes képernyőből")
            if not was_open:
                android.close_app(yt, keep_hidden=True)
    finally:
        touch.close()
        _launcher_activate("home")


def check_live_home(out_dir, sw, sh, only=None):
    """Az alulról felhúzás élő képe valódi érintéssel, képkockánként: mégse, Kezdőlapra repülés, villanás nélkül.
    `only`: csak ezek a lépések (youtube, teljes, chromium, szoveg)."""
    import threading

    import live_home
    import touch_inject
    from PIL import Image
    if (sw, sh) != (1280, 720):
        skip(f"[elokep] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[elokep] {e}")
        return
    page_box = (0, 60, sw, sh - 60)     # állapotsor és alsó sáv nélkül

    def _want(step):
        return not only or step in only

    def _pull(rise=330, ms=300, back=None, y0=704):
        """Felhúzás; `back`: elengedés előtt ennyire hozza vissza az ujját."""
        path = [rise * i / (ms // 10) for i in range(1, ms // 10 + 1)]
        if back is not None:
            path += [rise + (back - rise) * i / 25 for i in range(1, 26)]
        touch.down(560, y0)
        try:
            time.sleep(0.03)
            for d in path:
                time.sleep(0.01)
                touch.move(560 + d / 6, y0 - d)
        finally:
            touch.up()

    def _record(act, tail=1.0):
        """A képernyő képei `act` alatt és után: [(mp az elengedéstől, kép)]."""
        grabber = live_home.Grabber(os.path.join(os.environ["XDG_RUNTIME_DIR"], os.environ["WAYLAND_DISPLAY"]))
        raw, stop = [], threading.Event()

        def _loop():
            while not stop.is_set():
                raw.append((time.monotonic(), grabber.grab(sw, sh)))
        th = threading.Thread(target=_loop, daemon=True)
        th.start()
        act()
        up = time.monotonic()
        time.sleep(tail)
        stop.set()
        th.join(2.0)
        grabber.close()
        return [(t - up, Image.frombuffer("RGB", (w, h), data, "raw", "BGRX" if fmt[0] == "B" else "RGBX", stride, 1).convert("RGB"))
                for t, (data, w, h, stride, fmt) in raw]

    def _size(win):
        return toplevels.query_toplevel_size(identifier=win["identifier"])

    def _live_events(t0, step, want):
        time.sleep(event_log.FLUSH_INTERVAL_S + 0.3)        # az utolsó húzás bejegyzése is kerüljön lemezre
        evs = _events_since(t0)
        got = [e.get("d") or {} for e in evs if e.get("ev") == "live_home"]
        check([d.get("act") for d in got] == want, f"[elokep] {step}: élő kép minden húzásnál ({[d.get('act') for d in got]})")
        check(not [e for e in evs if e.get("ev") in ("exit_cover", "live_error", "live_timeout", "live_skip")],
              f"[elokep] {step}: nincs kilépő takarás és hiba")
        return got

    def _step(step, wins, still=True, y0=704, **slow):
        """Egy nyitott app végigpróbálása; `still`: az app képe áll, a mégse képpontra összevethető."""
        ids = {w["identifier"] for w in wins}

        def _hidden():
            return [bool(w.get("minimized")) for w in toplevels.list_windows() if w.get("identifier") in ids]
        t0, before, sizes = time.time(), grim_shot(None, "elokep").convert("RGB"), [_size(w) for w in wins]
        shots = _record(lambda: _pull(back=6, y0=y0))
        same = _pixels_same(before, shots[-1][1], page_box)[1]
        hidden, now = _hidden(), [_size(w) for w in wins]
        check(not any(hidden) and now == sizes and (same > 0.98 or not still),
              f"[elokep] {step}: visszahúzott ujjnál az app a helyén marad ({same:.3f}, {sizes} → {now}, lerakva: {hidden})")
        if still:
            late = [t for t, im in shots if t > live_home.BACK_S + 0.12 and _pixels_same(before, im, page_box)[1] < 0.98]
            check(not late, f"[elokep] {step}: a mégse után nincs villanás {[round(t, 2) for t in late]}")
        shots = _record(lambda: _pull(y0=y0, **slow))
        home = shots[-1][1]
        if out_dir:
            for n, (_t, im) in enumerate(shots[:: max(1, len(shots) // 8)]):
                im.save(os.path.join(out_dir, f"elokep-{step}-{n}.png"))
        late = [t for t, im in shots if t > live_home.FLY_S + 0.15 and _pixels_same(home, im, page_box)[1] < 0.97]
        check(all(_hidden()) and not late, f"[elokep] {step}: a Kezdőlap jött, villanás nélkül {[round(t, 2) for t in late]}")
        check(not _osk_shown(), f"[elokep] {step}: nincs billentyűzet a Kezdőlapon")
        _live_events(t0, step, ["back", "home"])

    def _speed(step, y0=704):
        """Felvétel nélkül, videó mellett: a kép ideje és a húzás képkockaszáma (határ: 80 ms, 50/mp)."""
        t0 = time.time()
        for _ in range(3):
            _pull(ms=400, back=6, y0=y0)
            time.sleep(0.6)
        got = _live_events(t0, step, ["back"] * 3)
        ms, fps = [d.get("ms") or 999 for d in got] or [999], [d.get("fps") or 0 for d in got] or [0]
        check(sorted(ms)[len(ms) // 2] <= 80 and sorted(fps)[len(fps) // 2] >= 50, f"[elokep] {step}: {ms} ms, {fps} képkocka/mp")

    def _open(cmd, frag):
        old = {w.get("identifier") for w in toplevels.list_windows()}
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(60):
            time.sleep(0.25)
            win = next((w for w in toplevels.list_windows()
                        if w.get("identifier") not in old and frag in str(w.get("app_id")).lower()), None)
            if win is not None:
                time.sleep(2.0)
                opened.append(win)
                return win
        check(False, f"[elokep] {frag} elindult")
        return None

    def _chromium():
        return _open(["chromium", "--ozone-platform=wayland", "--new-window",
                      "data:text/html,<body style='background:%23405060'>"], "chrom")

    opened, yt = [], "com.google.android.youtube"
    try:
        if _want("youtube") or _want("teljes"):
            if _is_android_app_installed(yt):
                def _yt():
                    return [w for w in toplevels.list_windows()
                            if w.get("app_id") == f"waydroid.{yt}" and not w.get("minimized")]
                open_from_launcher("elokep", yt, "YouTube", max_s=14.0)
                time.sleep(3.0)
                if _want("youtube"):
                    _speed("youtube")
                    _step("youtube", _yt(), still=False, ms=60, rise=170)
                    _launcher_activate("launch-android", yt)
                    time.sleep(2.0)
                if _want("teljes"):
                    if _fullscreen_video(touch):
                        time.sleep(1.0)
                        _speed("teljes", y0=717)
                        _step("teljes", _yt(), still=False, y0=717)
                    else:
                        skip("[elokep] nem nyílt teljes képernyős videó (hálózat vagy a YouTube elrendezése)")
                android.close_app(yt, keep_hidden=True)
            else:
                skip("[elokep] YouTube nincs telepítve")
        ch = _chromium() if _want("chromium") else None
        if ch is not None and _want("chromium"):
            _osk_set(False)
            time.sleep(0.8)
            _step("chromium", [ch], ms=2600)        # a 2 mp-nél lassabb húzás is a Kezdőlapra visz
        ed = _open(["gnome-text-editor", "--new-window"], "texteditor") if _want("szoveg") else None
        if ed is not None and _want("szoveg"):
            size = _size(ed)
            touch.tap(600, 300)
            time.sleep(0.3)
            _osk_set(True)
            time.sleep(1.2)
            if check(_osk_shown(), "[elokep] szoveg: a billentyűzet nyitva van"):
                _step("szoveg", [ed])
                toplevels.activate_window(ed)
                time.sleep(1.2)
                check(_size(ed) == size, f"[elokep] szoveg: az ablak teljes méretben tér vissza ({size} → {_size(ed)})")
    finally:
        touch.close()
        for win in opened:
            toplevels.close_window(win)
        _launcher_activate("home")


def check_home_button(out_dir, sw, sh, dock_h, only=None, by="home"):
    """A Kezdőlap gomb és az újranyitás élő képe, valamint a Gyorsbeállítások a sáv gombjainál, valódi érintéssel.
    `only`: csak ezek a lépések (youtube, teljes, chromium, szoveg, gyors, panel). Az app csempéje kell hozzá.
    `by="minimize"`: ugyanez a fejléc Lerakás gombjával (youtube, chromium, szoveg, gyors, felre, x)."""
    import threading

    import live_home
    import touch_inject
    from PIL import Image
    if (sw, sh) != (1280, 720):
        skip(f"[kezdogomb] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[kezdogomb] {e}")
        return
    cfg, at = settings.load(), bar_at()
    back_x, home_x, kb_x, quick_x = (at[k] for k in ("back", "home", "kb", "status"))
    y, page_box = sh - dock_h // 2, (0, 60, sw, sh - dock_h - 4)
    yt = "com.google.android.youtube"
    rects = _header_button_rects(sw, _ui_scale_for_display())
    min_at, close_at = (((x0 + x1) // 2, (y0 + y1) // 2) for x0, y0, x1, y1 in (rects["minimize"], rects["close"]))
    leave_at = min_at if by == "minimize" else (home_x, y)
    only = only or (["youtube", "chromium", "szoveg", "gyors", "felre", "x"] if by == "minimize"
                    else ["youtube", "teljes", "chromium", "szoveg", "gyors", "panel"])

    def _want(step):
        return step in only

    def _record(act, tail):
        """Képernyőképek `act` alatt és után: [(mp az elengedéstől, kép)]."""
        grabber = live_home.Grabber(os.path.join(os.environ["XDG_RUNTIME_DIR"], os.environ["WAYLAND_DISPLAY"]))
        raw, stop = [], threading.Event()

        def _loop():
            while not stop.is_set():
                raw.append((time.monotonic(), grabber.grab(sw, sh)))
        th = threading.Thread(target=_loop, daemon=True)
        th.start()
        act()
        up = time.monotonic()
        time.sleep(tail)
        stop.set()
        th.join(2.0)
        grabber.close()
        return [(t - up, Image.frombuffer("RGB", (w, h), data, "raw", "BGRX" if fmt[0] == "B" else "RGBX", stride, 1).convert("RGB"))
                for t, (data, w, h, stride, fmt) in raw]

    def _save(step, shots):
        for t, im in shots:
            if out_dir and -0.05 < t < 0.9:
                im.save(os.path.join(out_dir, f"kezdogomb-{step}-{int(t * 1000):+05d}.png"))

    def _live(t0, act):
        evs = _events_since(t0)
        bad_evs = [e.get("ev") for e in evs if e.get("ev") in ("exit_cover", "live_error", "live_timeout", "live_skip")]
        got = [e.get("d") or {} for e in evs if e.get("ev") == "live_home" and (e.get("d") or {}).get("act") == act]
        return got, bad_evs

    def _front():
        w = next((w for w in toplevels.list_windows() if w.get("active") and not w.get("minimized")), None)
        return str((w or {}).get("app_id") or "")

    def _home_and_back(step, frag, still=True, tiled=True, leave=None):
        """Az elöl lévő app: Kezdőlap gomb, majd a csempéjére koppintva újra elő. Visszaadja a csempe helyét.
        `tiled`: van-e csempéje a Kezdőlapon; enélkül csak a kimenet nézhető."""
        before = grim_shot(None, "kezdogomb").convert("RGB")
        t0 = time.time()
        shots = _record(leave or (lambda: touch.tap(*leave_at)), 1.1 if by == "home" else 1.4)
        _save(f"{step}-ki", shots)
        home = shots[-1][1]
        got, errs = _live(t0, "press")
        ms, tile = (got[0].get("ms"), got[0].get("tile")) if got else (None, None)
        check(len(got) == 1 and not errs and ms is not None and ms <= 100,
              f"[kezdogomb] {step}: {'a Kezdőlap' if by == 'home' else 'a Lerakás'} gomb élő képpel, {ms} ms múlva indul ({got}, {errs})")
        late = [round(t, 2) for t, im in shots if t > live_home.PRESS_S + (0.25 if by == "home" else 0.5) and _pixels_same(home, im, page_box)[1] < 0.97]
        check(not late and frag not in _front(), f"[kezdogomb] {step}: a Kezdőlap jött, villanás nélkül {late}")
        apps_x = at.get("apps")
        tile_ok = bool(tile) if tiled else (tile is None or (apps_x is not None and abs(tile[0] - apps_x) <= 40))
        if not check(tile_ok, f"[kezdogomb] {step}: a csempéje {'megvan' if tiled else 'nincs kint (Összes app gomb)'} ({tile})") or not tiled or not tile:
            return None
        time.sleep(0.8)
        t0 = time.time()
        shots = _record(lambda: touch.tap(*tile), 1.6)
        _save(f"{step}-be", shots)
        got, errs = _live(t0, "open")
        check(len(got) == 1 and not errs and frag in _front(), f"[kezdogomb] {step}: újranyitva a csempéjéből nő ki ({got}, {errs}, {_front()})")
        sames = [(t, _pixels_same(home, im, page_box)[1]) for t, im in shots]
        began = next((t for t, s in sames if t > 0 and s < 0.9), None)
        check(began is not None and not [t for t, s in sames if t > began and s > 0.97],
              f"[kezdogomb] {step}: a Kezdőlap nem villan vissza (indulás: {began and round(began, 3)} s)")
        if still:
            full = [(t, _pixels_same(before, im, page_box)[1]) for t, im in shots]
            done = next((t for t, s in full if s > 0.97), None)
            check(done is not None and done > live_home.OPEN_S * 0.6 and not [t for t, s in full if t > done + 0.02 and s < 0.95],
                  f"[kezdogomb] {step}: az app a mozgás végén van kint, villanás nélkül ({done and round(done, 3)} s)")
        return tile

    def _open(cmd, frag):
        old = {w.get("identifier") for w in toplevels.list_windows()}
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(60):
            time.sleep(0.25)
            win = next((w for w in toplevels.list_windows()
                        if w.get("identifier") not in old and frag in str(w.get("app_id")).lower()), None)
            if win is not None:
                time.sleep(2.5)
                _osk_set(False)
                time.sleep(0.8)
                opened.append(win)
                return win
        check(False, f"[kezdogomb] {frag} elindult")
        return None

    def _qs():
        return bool(waybar_nav.read_launcher_state().get("qs_open"))

    def _panel(name, x, want):
        """A Gyorsbeállítások megnyitása a gombjával, majd koppintás a sáv `x` helyére."""
        touch.tap(quick_x, y)
        time.sleep(0.9)
        ok = _qs()
        touch.tap(x, y)
        time.sleep(1.3)
        check(ok and not _qs() and want(), f"[kezdogomb] Gyorsbeállítások + {name} (nyitva: {ok}, utána: {_qs()}, elöl: {_front()})")

    opened, tile = [], None
    try:
        if (_want("youtube") or _want("teljes")) and not _is_android_app_installed(yt):
            skip("[kezdogomb] YouTube nincs telepítve")
        elif _want("youtube") or _want("teljes"):
            open_from_launcher("kezdogomb", yt, "YouTube", max_s=14.0)
            time.sleep(3.0)
            if _want("youtube"):
                _home_and_back("youtube", "youtube", still=False)
            if _want("teljes"):
                if _fullscreen_video(touch):
                    time.sleep(1.0)
                    t0 = time.time()
                    shots = _record(lambda: _launcher_activate("home"), 1.2)
                    _save("teljes-ki", shots)
                    got, errs = _live(t0, "press")
                    check(len(got) == 1 and got[0].get("full") and not errs and "youtube" not in _front(),
                          f"[kezdogomb] teljes képernyőről élő képpel a Kezdőlapra ({got}, {errs})")
                    if got and got[0].get("tile"):
                        time.sleep(1.5)
                        t0 = time.time()
                        shots = _record(lambda: touch.tap(*got[0]["tile"]), 1.6)
                        _save("teljes-be", shots)
                        opens, errs = _live(t0, "open")
                        check(len(opens) == 1 and not errs and "youtube" in _front(),
                              f"[kezdogomb] a teljes képernyőről lerakott YouTube a csempéjéből nő ki ({opens}, {errs})")
                else:
                    skip("[kezdogomb] nem nyílt teljes képernyős videó (hálózat vagy a YouTube elrendezése)")
            android.close_app(yt, keep_hidden=True)
        if _want("szoveg") and _open(["gnome-text-editor", "--new-window"], "texteditor"):
            tiles = [t for t in cfg.get("tiles", []) if t.get("enabled", True)]
            # A saját fejlécében nincs Lerakás gomb: ott a menü és a gyorsbillentyű útja.
            # Ha az „Appok az alsó sávon” be van kapcsolva, a futó, kitűzetlen app is kap sáv-ikont.
            _home_and_back("szoveg", "TextEditor",
                           tiled=bool((cfg.get("display") or {}).get("bar_apps"))
                           or any("texteditor" in str(t.get("desktop_id")).lower() for t in tiles),
                           leave=(lambda: _launcher_activate("nav-minimize")) if by == "minimize" else None)
            toplevels.close_window(opened.pop())
            time.sleep(1.0)
        if any(map(_want, ("chromium", "gyors", "panel", "felre", "x"))):
            if not _open(["chromium", "--ozone-platform=wayland", "--new-window",
                          "data:text/html,<body style='background:%23405060'>"], "chrom"):
                return
            tile = _home_and_back("chromium", "chrom")
        if _want("gyors") and tile and by == "minimize":
            touch.tap(*leave_at)
            time.sleep(1.5)
            home, t0 = grim_shot(None, "kezdogomb").convert("RGB"), time.time()
            for i in range(5):
                touch.tap(*tile)
                time.sleep(0.45 + 0.08 * i)
                touch.tap(*leave_at)
                time.sleep(0.45 + 0.08 * (4 - i))
            time.sleep(1.8)
            got, errs = _live(t0, "press")
            same = _pixels_same(home, grim_shot(out_dir, "lerakas-gyors").convert("RGB"), page_box)[1]
            check(same > 0.97 and "chrom" not in _front() and "live_error" not in errs and "live_timeout" not in errs,
                  f"[kezdogomb] 5 gyors újranyitás és Lerakás után tiszta Kezdőlap ({same:.3f}, {len(got)} élő, {errs}, {_front()})")
            touch.tap(*tile)
            time.sleep(1.5)
            check("chrom" in _front(), "[kezdogomb] utána az app rendesen előjön")
        elif _want("gyors") and tile:
            touch.tap(home_x, y)
            time.sleep(1.2)
            home, t0 = grim_shot(None, "kezdogomb").convert("RGB"), time.time()
            for i in range(10):
                touch.tap(*tile)
                time.sleep(0.12 + 0.05 * i)
                touch.tap(home_x, y)
                time.sleep(0.12 + 0.05 * (9 - i))
            time.sleep(1.5)
            _got, errs = _live(t0, "press")
            same = _pixels_same(home, grim_shot(out_dir, "kezdogomb-gyors").convert("RGB"), page_box)[1]
            check(same > 0.97 and "chrom" not in _front() and "live_error" not in errs and "live_timeout" not in errs,
                  f"[kezdogomb] 10 gyors nyitás és Kezdőlap után tiszta Kezdőlap ({same:.3f}, {errs}, {_front()})")
            touch.tap(*tile)
            time.sleep(1.5)
            check("chrom" in _front(), "[kezdogomb] utána az app rendesen előjön")
            touch.tap(home_x, y)
            time.sleep(1.2)
            touch.tap(*tile)
            time.sleep(0.08)
            touch.tap(1178, 31)      # a Beállítások gombja a Kezdőlapon
            time.sleep(1.5)
            check(waybar_nav.read_launcher_state().get("page") == "settings" and "chrom" not in _front(),
                  f"[kezdogomb] mozgás közben a Kezdőlap más gombja nyer ({waybar_nav.read_launcher_state().get('page')}, {_front()})")
            _launcher_activate("home")
            time.sleep(1.0)
            touch.tap(*tile)
            time.sleep(1.5)
        if _want("felre"):
            # Az ujjal a fejlécénél a két szélre húzott (szerveroldali fejlécű) ablakokból csak az egyik
            # kerül le, a másik a helyén marad. Saját fejlécű GNOME-appokat a labwc ujjal nem húz szélre.
            ch = opened[-1]
            ch2 = _open(["chromium", "--ozone-platform=wayland", "--new-window",
                         "data:text/html,<body style='background:%23354840'>"], "chrom")
            if ch2 is not None:
                size = lambda w: toplevels.query_toplevel_size(identifier=w["identifier"], timeout=1.0) or (0, 0)  # noqa: E731
                half = lambda w: abs(size(w)[0] - sw / 2) < 12  # noqa: E731
                touch.swipe(sw * 0.35, 24, sw - 2, 300, dur=0.7)
                time.sleep(1.2)
                toplevels.activate_window(ch)
                time.sleep(0.8)
                touch.swipe(sw * 0.35, 24, 2, 300, dur=0.7)
                time.sleep(1.2)
                check(half(ch) and half(ch2), f"[kezdogomb] felre: a két szélre húzott ablak fele-fele ({size(ch)}, {size(ch2)})")
                t0 = time.time()
                half_min = (min_at[0] - sw // 2, min_at[1])
                shots = _record(lambda: touch.tap(*half_min), 1.4)
                _save("felre-ki", shots)
                got, errs = _live(t0, "down")
                low = {w["identifier"]: bool(w.get("minimized")) for w in toplevels.list_windows() if w.get("identifier")}
                check(low.get(ch["identifier"]) and not low.get(ch2["identifier"]) and half(ch2) and len(got) == 1 and not errs,
                      f"[kezdogomb] felre: csak az egyik ablak kerül le, élő képpel, a másik a helyén marad ({low}, {got}, {errs})")
                toplevels.activate_window(ch)
                time.sleep(1.2)
                check(half(ch), f"[kezdogomb] felre: a lerakott ablak a felébe jön vissza ({size(ch)})")
                toplevels.close_window(opened.pop())
                time.sleep(0.8)
                check(half(ch), "[kezdogomb] felre: a megmaradó nem nő meg, amikor a másik bezárul")
                toplevels.set_window_maximized(ch, on=True)
                toplevels.activate_window(ch)
                time.sleep(1.0)
        if _want("x"):
            t0 = time.time()
            shots = _record(lambda: touch.tap(*close_at), 1.6)
            _save("x", shots)
            got, _errs = _live(t0, "press")
            covers = [e for e in _events_since(t0) if e.get("ev") == "exit_cover"]
            check(not got and len(covers) == 1 and not any(w.get("identifier") == opened[-1]["identifier"] for w in toplevels.list_windows()),
                  f"[kezdogomb] az X a helyén tünteti el az appot, nem a csempébe repül ({got}, {len(covers)} takarás)")
        if _want("panel"):
            app = {w["identifier"] for w in opened}

            def _app_up():
                return any(w.get("identifier") in app and not w.get("minimized") for w in toplevels.list_windows())
            _panel("Vissza: csak a panel zárul", back_x, lambda: _app_up() and not _osk_shown())
            _panel("Gyorsbeállítások gomb", quick_x, lambda: _app_up() and not _osk_shown())
            _panel("a sáv üres része", at["üres"][0], lambda: _app_up() and not _osk_shown())
            _panel("billentyűzet: előtte zárul a panel", kb_x, lambda: _app_up() and bool(_osk_shown()))
            grim_shot(out_dir, "kezdogomb-panel-kb")
            _osk_set(False)
            time.sleep(0.8)
            _panel("Kezdőlap", home_x, lambda: not _app_up())
    finally:
        touch.close()
        for win in opened:
            toplevels.close_window(win)
        _launcher_activate("home")


def check_sleeping_close(out_dir, sw, sh, only=None):
    """Bezárás alvó Androidnál: az app és az ablaka eltűnik, az Android egyszer ébred, aztán visszaalszik.
    `only`: csak ezek a lépések (x, valto, mind, ujra); a visszaalvást (5+ perc lépésenként) csak a `vissza` nézi."""
    import touch_inject
    yt = "com.google.android.youtube"
    if (sw, sh) != (1280, 720) or not _is_android_app_installed(yt):
        skip("[alvo-bezaras] 1280x720 és telepített YouTube kell hozzá")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[alvo-bezaras] {e}")
        return
    x0, y0, x1, y1 = _header_button_rects(sw, _ui_scale_for_display())["close"]
    sleep_s = int((settings.load().get("android") or {}).get("sleep_minutes") or 0) * 60
    only = only or ["x", "valto", "mind", "ujra", "vissza"]

    def _windows():
        return [w for w in toplevels.list_windows() if str(w.get("app_id")).startswith("waydroid.")]

    def _shown():
        return [w for w in _windows() if not w.get("minimized")]

    def _wait(cond, secs):
        t = time.monotonic()
        while time.monotonic() - t < secs:
            if cond():
                return round(time.monotonic() - t, 2)
            time.sleep(0.03)
        return None

    def _freeze():
        """A friss ébredés türelmi ideje alatt a root segéd nem altat: ezt kivárja."""
        return _wait(lambda: android.freeze() or time.sleep(2.0), 150) is not None and android._fast_container_state() == "frozen"

    def _tap_x():
        touch.tap((x0 + x1) // 2, (y0 + y1) // 2)

    def _tap_all():
        """„Mind bezárása”: két koppintás, a második megerősít."""
        for _ in range(2):
            touch.tap(1166, 43)
            time.sleep(0.4)

    acts = {"x": _tap_x, "valto": lambda: touch.tap(873, 218), "mind": _tap_all, "ujra": _tap_x}
    try:
        for step, act in acts.items():
            if step not in only:
                continue
            if android.is_playing():        # a gazda közben videót indított: nem vesszük el előle
                skip(f"[alvo-bezaras] {step} és a többi: lejátszás folyik")
                return
            for d in ("40", "-40"):        # a hosszú várakozás alatt megnyílt képkeretet az egér mozdulása zárja
                subprocess.run(["wlrctl", "pointer", "move", d, d], check=False, timeout=3)
                time.sleep(0.1)
            time.sleep(0.8)
            open_from_launcher("alvo-bezaras", yt, "YouTube", max_s=20.0)
            time.sleep(4.0)
            if step == "mind":
                _launcher_activate("launch-android", "com.android.settings")
                time.sleep(4.0)
            if step in ("valto", "mind"):
                _launcher_activate("home")
                time.sleep(1.0)
            elif android.is_playing():
                # A YouTube főoldali automatikus előnézete blokkolná a fagyasztást: a Keresés fülre lépve csendben marad
                touch.tap(sw - 120, 96)
                time.sleep(1.5)
            if not check(_freeze(), f"[alvo-bezaras] {step}: az Android elaltatva"):
                android.close_app(yt, keep_hidden=True)
                continue
            if step in ("valto", "mind"):
                subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"],
                               check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                time.sleep(1.5)
                grim_shot(out_dir, f"alvo-{step}-elotte")
            asleep, t0 = android._fast_container_state() == "frozen", time.time()
            act()
            hidden = _wait(lambda: not _shown(), 5.0)
            if step == "ujra":      # azonnal: a bezárás még fut
                _launcher_activate("launch-android", yt)
                time.sleep(6.0)
                grim_shot(out_dir, "alvo-ujra")
                evs = [e.get("ev") for e in _events_since(t0, "app")]
                check(asleep and hidden is not None and "close" in evs and bool(_shown()) and yt in android.get_open_packages(),
                      f"[alvo-bezaras] ujra: a bezárás közben kért megnyitás nyer (aludt: {asleep}, eltűnt: {hidden} s, {evs})")
                android.close_app(yt)
                continue
            gone = _wait(lambda: not _windows(), 15.0)
            time.sleep(event_log.FLUSH_INTERVAL_S + 0.5)        # az ébredés bejegyzése is kerüljön lemezre
            grim_shot(out_dir, f"alvo-{step}-utana")
            wakes = [e for e in _events_since(t0, "android") if e.get("ev") == "wake_to_close"]
            check(asleep and hidden is not None and hidden < 1.0 and gone is not None and len(wakes) == 1
                  and not android.get_open_packages(),
                  f"[alvo-bezaras] {step}: az app {hidden} s, az ablaka {gone} s múlva tűnt el (aludt: {asleep}, ébredés: {len(wakes)})")
            if sleep_s and "vissza" in only:
                back = _wait(lambda: android._fast_container_state() == "frozen", sleep_s + 180)
                check(back is not None, f"[alvo-bezaras] {step}: az Android {back} s múlva magától visszaaludt")
    finally:
        touch.close()
        for pkg in list(android.get_open_packages()):
            android.close_app(pkg, keep_hidden=True)
        _launcher_activate("home")


def check_panel_keyboard(out_dir, sw, sh, dock_h, only=None):
    """A Gyorsbeállítások nyitása bezárja a billentyűzetet, és az nem jön vissza magától; a sáv üres része
    érintésre és egérrel is zárja a panelt. `only`: csak ezek a lépések (chromium, szoveg, kep, eger)."""
    import touch_inject
    if (sw, sh) != (1280, 720):
        skip(f"[panel-bill] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[panel-bill] {e}")
        return
    at = bar_at()
    back_x, kb_x, quick_x, gaps = (at[k] for k in ("back", "kb", "status", "üres"))
    y, beside = sh - dock_h // 2, (200, 200)
    shots_dir = screenshot.folder()

    def _want(step):
        return not only or step in only

    def _qs():
        return bool(waybar_nav.read_launcher_state().get("qs_open"))

    def _quick(name):
        touch.tap(quick_x, y)
        time.sleep(1.0)
        return check(_qs() and not _osk_shown() and not waybar_nav.read_osk_state()["open"],
                     f"[panel-bill] {name}: a panel nyitva, a billentyűzet zárva (panel: {_qs()}, billentyűzet: {_osk_shown()})")

    def _open(cmd, frag):
        old = {w.get("identifier") for w in toplevels.list_windows()}
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(60):
            time.sleep(0.25)
            win = next((w for w in toplevels.list_windows()
                        if w.get("identifier") not in old and frag in str(w.get("app_id")).lower()), None)
            if win is not None:
                time.sleep(2.5)
                return win
        check(False, f"[panel-bill] {frag} elindult")
        return None

    def _field(name):
        """A mezőbe koppintva a billentyűzet előjön."""
        touch.tap(400, 250)
        time.sleep(1.3)
        return check(bool(_osk_shown()), f"[panel-bill] {name}: a mezőbe koppintva jön a billentyűzet")

    def _app_steps(name):
        ways = [("a sáv üres része", lambda: touch.tap(gaps[0], y)), ("a panel mellett", lambda: touch.tap(*beside)),
                ("Vissza", lambda: touch.tap(back_x, y)), ("a sáv üres része egérrel", lambda: _click_screen(gaps[0], y))]
        for how, act in ways:
            if not _field(name) or not _quick(f"{name}, {how}"):
                return
            act()
            seen = []
            for _ in range(10):
                time.sleep(0.2)
                seen.append(bool(_osk_shown()))
            check(not _qs() and not any(seen), f"[panel-bill] {name}, {how}: a panel zárva, a billentyűzet nem jött vissza ({_qs()}, {seen})")
        if _field(name) and _quick(f"{name}, billentyűzet-gomb"):
            touch.tap(kb_x, y)
            time.sleep(1.6)
            check(not _qs() and bool(_osk_shown()), f"[panel-bill] {name}: a sáv gombja a panel után hozza a billentyűzetet")

    def _picture():
        """A panelből indított képernyőképen csak az app van, és utána sem jön fel a billentyűzet."""
        from PIL import Image
        _osk_set(False)
        time.sleep(1.0)
        want = grim_shot(None, "panel-bill").convert("RGB")
        touch.tap(kb_x, y)
        time.sleep(1.5)
        if not check(bool(_osk_shown()), "[panel-bill] képernyőkép: a billentyűzet nyitva van") or not _quick("képernyőkép"):
            return
        grim_shot(out_dir, "panel-bill-panel")
        before = set(os.listdir(shots_dir)) if os.path.isdir(shots_dir) else set()
        touch.tap(769, 370)        # a Képernyőkép csempe
        time.sleep(3.0)
        new = sorted(set(os.listdir(shots_dir)) - before) if os.path.isdir(shots_dir) else []
        if not check(len(new) == 1 and not _osk_shown(), f"[panel-bill] egy képernyőkép készült, a billentyűzet zárva ({len(new)}, {_osk_shown()})"):
            return
        path = os.path.join(shots_dir, new[0])
        with Image.open(path) as im:
            same = _pixels_same(want, im.convert("RGB"), (0, 330, sw, sh - dock_h - 4))[1]
        os.unlink(path)
        check(same > 0.97, f"[panel-bill] a képernyőképen nincs billentyűzet ({same:.3f})")

    opened = []
    try:
        touch.tap(640, 200)         # ha épp a képkeret megy, az első érintés csak kilép belőle
        time.sleep(2.0)
        for step, cmd, frag in (
            ("chromium", ["chromium", "--ozone-platform=wayland", "--new-window",
                          "data:text/html,<textarea style='position:fixed;inset:0;font-size:30px'>"], "chrom"),
            ("szoveg", ["gnome-text-editor", "--new-window"], "texteditor"),
        ):
            if not _want(step) and not (step == "chromium" and _want("kep")):
                continue
            win = _open(cmd, frag)
            if win is None:
                continue
            opened.append(win)
            if _want(step):
                _app_steps(step)
            if step == "chromium" and _want("kep"):
                _picture()
            _osk_set(False)
            time.sleep(0.8)
        if _want("eger"):
            for x in gaps:
                for how, act in (("egérrel", _click_screen), ("érintéssel", touch.tap)):
                    touch.tap(quick_x, y)
                    time.sleep(1.0)
                    was = _qs()
                    act(x, y)
                    time.sleep(1.0)
                    check(was and not _qs(), f"[panel-bill] x={x}: az üres rész {how} zárja a panelt ({was}, {_qs()})")
            _click_screen(quick_x, y)
            time.sleep(1.0)
            was = _qs()
            _click_screen(quick_x, y)
            time.sleep(1.0)
            check(was and not _qs(), f"[panel-bill] egérrel a Gyorsbeállítások gomb nyit és zár ({was}, {_qs()})")
    finally:
        touch.close()
        for win in opened:
            toplevels.close_window(win)
        _launcher_activate("home")


class _SoundServer:
    """Halk próbahang a gép saját hálózati címén (loopback címről a hangszóró nem fogad el hangot)."""

    def __init__(self):
        import http.server
        import math
        import socket
        import struct
        import threading
        import wave
        rate = 16000

        def _tone(*parts):
            """Hang; több hossznál csend és hang felváltva."""
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                for k, seconds in enumerate(parts):
                    loud = 3000 if len(parts) == 1 or k % 2 else 0
                    w.writeframes(b"".join(struct.pack("<h", int(loud * math.sin(2 * math.pi * 440 * i / rate)))
                                           for i in range(int(rate * seconds))))
            return buf.getvalue()
        files = {"/hang.wav": _tone(3), "/hosszu.wav": _tone(8), "/rossz.wav": b"ez nem hang\n" * 20,
                 "/beszed.wav": _tone(0.2, 3.0, 0.6, 0.9, 0.3)}         # két mondat: csend, hang, csend, hang, csend

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                data = files.get(self.path, b"")
                self.send_response(200 if data else 404)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_a):
                pass
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))        # csomag nem megy ki, csak a saját cím derül ki
            ip = s.getsockname()[0]
        self.srv = http.server.ThreadingHTTPServer((ip, 0), Handler)
        self.base = f"http://{ip}:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


ANN_LONG = ("Próbaszöveg a hosszú bemondáshoz, amelyből sok mondat követi egymást. Ez a mondat csak a hely kitöltésére való. " * 6).strip()
ANN_TWO = "Ez itt a felirat első próbamondata, amely két teljes sort is megtölt. Utána jön egy rövid."


def check_announce(out_dir, sw, sh, dock_h, only=None):
    """A bemondás felirata, néma-halk helyi hanggal. A nyitott appokat lerakja, de nem zárja be. `only`: csak ezek a
    lépések (rovid, hosszu, kritikus, nelkul, nema, weboldal, billentyuzet, keret, zar, video)."""
    import http.client

    import speaker
    import touch_inject
    if (sw, sh) != (1280, 720):
        skip(f"[bemondas] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    cfg, conf = speaker.load_config(), settings.load().get("speaker") or {}
    if not conf.get("enabled") or not conf.get("show_text", True):
        skip("[bemondas] a „Bemondások fogadása” vagy a „Szöveg a képernyőn” ki van kapcsolva")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[bemondas] {e}")
        return
    snd = _SoundServer()
    at = bar_at()
    # (a fedés színe, erőssége): bármi van alatta, a képpontok ebben a sávban maradnak
    shades = {"sima": ((0, 0, 0), 0.78), "kritikus": ((125, 26, 16), 0.90)}

    def _want(step):
        return not only or step in only

    def _req(path, body=None):
        head = {"Content-Type": "application/json", **({"Authorization": f"Bearer {cfg['token']}"} if cfg["token"] else {})}
        con = http.client.HTTPConnection("127.0.0.1", cfg["port"], timeout=5)
        try:
            con.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), head)
            return json.load(con.getresponse())
        finally:
            con.close()

    def _say(file="hang.wav", **fields):
        return _req("/play", {"media_url": f"{snd.base}/{file}", "volume": 5, **fields})

    def _shaded(px, kind, rows, xs=range(20, sw - 20, 7)):
        """A megadott helyeken a fedés látszik-e."""
        rgb, a = shades[kind]
        return all(rgb[c] * a - 4 <= px[x, y][c] <= rgb[c] * a + 255 * (1 - a) + 4
                   for y in rows for x in xs for c in range(3))

    bar_rgb = header_bg_colors()[0]

    def _box(name="", kind="sima"):
        """A felirat (címsorral együtt): (felső, alsó, jobb széle, a fedés alja); None, ha nincs kint."""
        px = grim_shot(out_dir if name else None, f"bemondas-{name}" if name else "bemondas").load()
        if not _shaded(px, kind, (12, 26, 40)):
            return None
        # A jobb margón nincs szöveg: ott látszik, meddig ér a fedés (sötét sávnál és nyitott
        # billentyűzetnél a sötét felület szélén is ugyanaz a tartomány, ott a határ adott)
        bar_top = sh - dock_h
        has_bar = (kind == "sima" and bar_top + 4 < sh
                   and all(near(px[x, bar_top + 2][:3], bar_rgb, 6) for x in (20, sw // 2, sw - 20)))
        if has_bar and _osk_shown():
            end = bar_top - osk_layout.expected_height()
        elif has_bar:
            end = bar_top
        else:
            end = next((y for y in range(50, sh) if not _shaded(px, kind, (y,), range(sw - 30, sw - 4, 5))), sh)
        rows, right = [], 0
        for y in range(50, end):
            # A háttér a fedés alatt legfeljebb kb. 60-as; a halvány szó is 100 fölött van
            xs = [x for x in range(30, sw, 2) if px[x, y][1] >= 95]
            if xs and xs[0] < 60:
                rows.append(y)
                right = max(right, *xs)
        if not rows:
            return None
        return rows[0], rows[-1], right, end

    def _wait_card(want, secs, kind="sima"):
        t0 = time.monotonic()
        while time.monotonic() - t0 < secs:
            if (_box(kind=kind) is not None) == want:
                return round(time.monotonic() - t0, 1)
            time.sleep(0.1)
        return None

    def _quiet():
        """A hang vége a `/status` szerint."""
        for _ in range(150):
            if _req("/status")["state"] == "SPEAKER_READY":
                return True
            time.sleep(0.1)
        return False

    def _home():
        for d in ("40", "-40"):               # a kint lévő képkeretet az egér mozdulása zárja
            subprocess.run(["wlrctl", "pointer", "move", d, d], check=False, timeout=3)
            time.sleep(0.1)
        time.sleep(0.8)
        _launcher_activate("home")
        time.sleep(1.2)

    def _tap():
        touch.tap(sw // 2, 150)               # a fedésen bárhol, a szövegtől távol

    def _frame():
        return waybar_nav.frame_swallows_touch()

    def _placed(box, name, floor):
        """A felirat a helyén van, és nem lóg ki."""
        check(box is not None and box[2] <= sw - 30 and box[3] == floor and 30 <= floor - box[1] <= 50,
              f"[bemondas] {name}: a szöveg nem lóg ki, a fedés a helyén ér véget ({box}, várt alja: {floor})")

    floor = sh - dock_h
    try:
        _home()
        if _want("rovid"):
            _say("beszed.wav", text=ANN_TWO, title="Konyha", level="normal")
            took = _wait_card(True, 4.0)
            t0 = time.monotonic()
            time.sleep(0.4)
            box = _box("rovid")
            if check(took is not None and box is not None, f"[bemondas] rövid: a felirat megjelent ({took} mp)"):
                _placed(box, "rövid", floor)
                second = None
                while time.monotonic() - t0 < 8.0 and second is None:
                    now = _box()
                    if now is not None and now[0] > box[0] + 40:
                        second = round(time.monotonic() - t0, 2)
                check(second is not None and abs(second - 3.8) <= 0.6,
                      f"[bemondas] rövid: a második mondat a hangbeli helyén jön ({second} mp, várt: 3,8)")
                _quiet()
                time.sleep(0.4)
                full = _box("rovid-vege")
                check(full is not None and full[0] < box[0] - 40, f"[bemondas] rövid: a végén a teljes szöveg látszik ({full})")
            gone = _wait_card(False, 8.0)
            check(gone is not None and 3.0 <= gone <= 6.5, f"[bemondas] rövid: a hang után {gone} mp-cel tűnt el")
        if _want("hosszu"):
            _say("hosszu.wav", text=ANN_LONG, title="Hosszú próba")
            _wait_card(True, 4.0)
            time.sleep(1.0)
            box = _box("hosszu")
            if check(box is not None, "[bemondas] hosszú: a felirat megjelent"):
                _placed(box, "hosszú", floor)
                touch.tap(at["status"], sh - dock_h // 2)
                time.sleep(1.0)
                state = waybar_nav.read_launcher_state()
                check(state.get("qs_open") is True, "[bemondas] hosszú: közben az alsó sáv használható")
                touch.tap(at["status"], sh - dock_h // 2)
                time.sleep(0.6)
                state = _req("/status")["state"]
                _tap()
                time.sleep(0.8)
                check(_box() is None, "[bemondas] hosszú: koppintásra azonnal eltűnik")
                check(state == "STATE_PLAYING_TTS" and _req("/status")["state"] == "STATE_PLAYING_TTS",
                      "[bemondas] hosszú: a koppintás a hangot nem állítja le")
            _quiet()
            time.sleep(0.5)
            check(_box() is None, "[bemondas] hosszú: a hang végén nem jön vissza")
        if _want("kritikus"):
            _say(text="Próba: ez egy kritikus üzenet", title="Riasztás", level="critical")
            check(_wait_card(True, 4.0, "kritikus") is not None, "[bemondas] kritikus: a piros felirat megjelent")
            _quiet()
            time.sleep(6.5)
            check(_box("kritikus", "kritikus") is not None, "[bemondas] kritikus: a hang után is kint marad")
            _say(text="Próba: közben jött másik", level="normal")
            check(_wait_card(True, 4.0) is not None and _box(kind="kritikus") is None, "[bemondas] kritikus: az új bemondás látszik")
            _quiet()
            check(_wait_card(True, 8.0, "kritikus") is not None, "[bemondas] kritikus: a végén a nyugtázatlan visszajön")
            _tap()
            time.sleep(0.8)
            check(_box(kind="kritikus") is None and _box() is None, "[bemondas] kritikus: koppintásra lekerül")
        if _want("nelkul"):
            t0 = time.time()
            _say()
            states = set()
            for _ in range(15):
                states.add(_req("/status")["state"])
                time.sleep(0.1)
            check("STATE_PLAYING_TTS" in states and _quiet(), f"[bemondas] szöveg nélkül: a hang szól ({states})")
            check(not [e for e in _events_since(t0, "ui") if str(e.get("ev")).startswith("announce")],
                  "[bemondas] szöveg nélkül: nincs felirat")
        if _want("nema"):
            _say("rossz.wav", text="Próba: ehhez nincs hang")
            check(_wait_card(True, 4.0) is not None, "[bemondas] lejátszhatatlan hang: a szöveg megjelent")
            gone = _wait_card(False, 13.0)
            check(gone is not None and 8.0 <= gone <= 11.5, f"[bemondas] lejátszhatatlan hang: {gone} mp-ig látszott")
        if _want("weboldal"):
            before = {w["id"] for w in toplevels.list_windows()}

            def _page():
                return next((w for w in toplevels.list_windows()
                             if w["id"] not in before and "chrom" in str(w.get("app_id")).lower()), None)
            subprocess.Popen(["chromium", "--ozone-platform=wayland", "--new-window",
                              "data:text/html,<body style='background:white;font-size:40px'>" + "fekete szöveg " * 150],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            win = None
            for _ in range(40):
                win = _page()
                if win:
                    break
                time.sleep(0.25)
            if check(win is not None, "[bemondas] fehér weboldal megnyitva"):
                time.sleep(2.0)
                _say("beszed.wav", text=ANN_TWO, title="Weboldal")
                _wait_card(True, 4.0)
                time.sleep(0.6)
                _placed(_box("weboldal"), "fehér weboldal", floor)
                _tap()
                time.sleep(0.8)
                check(_box() is None and _page() is not None,
                      "[bemondas] weboldal: a koppintás csak a feliratot zárja")
                toplevels.close_window(win)
            _quiet()
            _launcher_activate("home")
            time.sleep(1.0)
        if _want("billentyuzet"):
            _launcher_activate("home")
            time.sleep(1.0)
            touch.tap(at["kb"], sh - dock_h // 2)
            time.sleep(1.5)
            if check(bool(_osk_shown()), "[bemondas] a billentyűzet kinyílt"):
                _say(text="Próba: nyitott billentyűzetnél ez a hosszabb mondat is kifér a billentyűzet fölött")
                _wait_card(True, 4.0)
                time.sleep(0.4)
                top = floor - osk_layout.expected_height()
                _placed(_box("billentyuzet"), "billentyűzet fölött", top)
                _tap()
                time.sleep(0.8)
                check(bool(_osk_shown()) and _box() is None, "[bemondas] a koppintás csak a feliratot zárja, a billentyűzetet nem")
                _osk_set(False)
            _quiet()
            _launcher_activate("home")
            time.sleep(1.0)
        if _want("keret"):
            _say(text="Próba: a képkeret előtt", level="critical")
            _wait_card(True, 4.0, "kritikus")
            _launcher_activate("photo-frame")
            time.sleep(3.0)
            box = _box("keret", "kritikus")
            if check(_frame() and box is not None, f"[bemondas] a képkeret elindult, a felirat fölötte van ({_frame()}, {box})"):
                _placed(box, "képkeret", sh)
                _tap()
                time.sleep(1.5)
                check(_frame() and _box(kind="kritikus") is None, "[bemondas] a koppintás csak a feliratot zárja, a képkeret marad")
                _quiet()
                _say(text="Próba: a képkeret alatt")
                check(_wait_card(True, 4.0) is not None and _frame(), "[bemondas] futó képkeretnél is megjelenik")
                _quiet()
                check(_wait_card(False, 8.0) is not None and _frame(), "[bemondas] a képkeret utána is fut")
            _home()
        if _want("zar"):
            touch.tap(at["status"], sh - dock_h // 2)
            time.sleep(1.2)
            touch.tap(1160, 370)              # a Gyorsbeállítások „Takarítási zár” csempéje
            time.sleep(2.0)
            _say(text="Próba: takarítás közben", level="critical")
            _wait_card(True, 4.0, "kritikus")
            time.sleep(0.5)
            box = _box("zar", "kritikus")
            on = subprocess.run(["pgrep", "-f", "clean_lock\\.py"], capture_output=True, timeout=5, check=False).returncode == 0
            if check(on and box is not None, f"[bemondas] takarítási zár fölött is látszik (zár: {on}, {box})"):
                _placed(box, "takarítási zár", sh)
                _tap()
                time.sleep(0.8)
                check(_box(kind="kritikus") is not None, "[bemondas] takarítási zár alatt érintésre nem reagál")
            for _ in range(70):
                if subprocess.run(["pgrep", "-f", "clean_lock\\.py"], capture_output=True, timeout=5, check=False).returncode:
                    break
                time.sleep(0.5)
            time.sleep(3.0)
            box = _box(kind="kritikus")
            if check(box is not None, "[bemondas] a zár után is kint van"):
                _tap()
                time.sleep(0.8)
                check(_box(kind="kritikus") is None, "[bemondas] a zár után koppintásra bezárul")
        if _want("video"):
            yt = "com.google.android.youtube"
            if not _is_android_app_installed(yt) or android.is_playing():
                skip("[bemondas] teljes képernyős videó: nincs YouTube, vagy épp lejátszás folyik")
                return
            was_open = yt in android.get_open_packages()
            open_from_launcher("bemondas", yt, "YouTube", max_s=14.0)
            time.sleep(4.0)
            if not _fullscreen_video(touch):
                skip("[bemondas] nem nyílt teljes képernyős videó (hálózat vagy a YouTube elrendezése)")
            else:
                time.sleep(3.0)
                _say(text="Próba: videó közben")
                _wait_card(True, 4.0)
                time.sleep(0.4)
                box = _box("video")
                if check(box is not None, "[bemondas] teljes képernyős videó fölött is megjelenik"):
                    _placed(box, "videó", sh)
                    a, b = grim_shot(None, "v1"), (time.sleep(1.0), grim_shot(None, "v2"))[1]
                    same, match = _pixels_same(a, b, (100, 60, 1180, box[0] - 30), tol=2, min_match=0.999)
                    check(not same, f"[bemondas] a videó közben megy tovább ({match:.3f})")
                    _tap()
                    time.sleep(0.8)
                    full = fullscreen_watch.read_state().get("auto")
                    check(_box() is None and full, f"[bemondas] a koppintás csak a feliratot zárja, a teljes képernyő marad ({full})")
                _quiet()
                touch.swipe(2, 300, 230, 315, 0.15)
                time.sleep(1.5)
                # A próba indította: ne szóljon tovább. A szünet gomb a lejátszó közepén van, ez kilépés után
                # az egész ablak vagy a kisebb lejátszó; két lassú koppintás, mert a gyors dupla tekerés
                for spot in ((640, 360), (416, 278)) * 2:
                    if not android.is_playing():
                        break
                    touch.tap(*spot)
                    time.sleep(0.8)
                    touch.tap(*spot)
                    time.sleep(2.0)
                check(not android.is_playing(), "[bemondas] a próbához indított videó megállt")
            _launcher_activate("home")
            if not was_open:
                android.close_app(yt, keep_hidden=True)
    finally:
        snd.close()
        touch.close()
        _launcher_activate("home")


def check_shutdown_dim(out_dir, sw, sh):
    """A megerősítésre váró Újraindítás gombnál a monitor halványul, bezárás és a 4 mp lejárta után visszaáll.
    A gombra mindig csak egyszer koppint: az újraindítás nem indul el."""
    import touch_inject
    if (sw, sh) != (1280, 720):
        skip(f"[halvanyul] az érintési helyek 1280x720-ra szólnak (most {sw}x{sh})")
        return
    saved = (settings.load().get("display") or {}).get("brightness", 100)
    before, low = display_brightness.read_ddc_brightness(), display_brightness.ui_to_hw_pct(display_brightness.SHUTDOWN_BRIGHTNESS)
    if before is None or before <= low:
        skip(f"[halvanyul] a monitor fényereje nem olvasható, vagy eleve alacsony ({before})")
        return
    try:
        touch = touch_inject.Touch(sw, sh)
    except OSError as e:
        skip(f"[halvanyul] {e}")
        return
    dock_h = android.window_dimensions()[2]
    quick_x = bar_at()["status"]

    def _menu_open(img):
        r, g, b = img.getpixel((830, 492))[:3]
        return r > g + 40 and r > b + 40

    try:
        _launcher_activate("home")
        time.sleep(1.0)
        for how in ("Mégse", "4 mp lejárta"):
            if not waybar_nav.read_launcher_state().get("qs_open"):
                touch.tap(quick_x, sh - dock_h // 2)
                time.sleep(0.9)
            touch.tap(700, 610)
            time.sleep(0.8)
            if not check(_menu_open(grim_shot(out_dir, "halvanyul-0")), "[halvanyul] a bekapcsoló menü megnyílt"):
                return
            touch.tap(830, 492)
            time.sleep(1.7)
            got = display_brightness.read_ddc_brightness()
            grim_shot(out_dir, "halvanyul-1")
            check(got == low, f"[halvanyul] megerősítésre várva a monitor {before} → {got} (várt {low})")
            if how == "Mégse":
                touch.tap(700, 610)
            else:
                time.sleep(2.5)
            time.sleep(1.7)
            got = display_brightness.read_ddc_brightness()
            check(got == before, f"[halvanyul] {how} után visszaáll ({got}, várt {before})")
        now = (settings.load().get("display") or {}).get("brightness", 100)
        check(now == saved, f"[halvanyul] a mentett fényerő nem változott ({saved} → {now})")
    finally:
        if waybar_nav.read_launcher_state().get("qs_open"):
            touch.tap(quick_x, sh - dock_h // 2)
            time.sleep(0.6)
        touch.close()


def check_apps_swipe_unblocked():
    """Ellenőrzi a valódi, elindult Launcher példányon, hogy alaphelyzetben az
    apps_swipe._is_blocked() False (még az embedded=True, visible=True ask_modal mellett is)."""
    import tempfile
    probe = (
        "import json, sys\n"
        f"sys.path.insert(0, {SRC!r})\n"
        "from gi.repository import GLib\n"
        "import launcher\n"
        "app = launcher.Launcher()\n"
        "res = {}\n"
        "def _check():\n"
        "    res['page'] = app.stack.get_visible_child_name() if getattr(app, 'stack', None) else None\n"
        "    res['ask_visible'] = bool(getattr(getattr(app, 'ask_modal', None), 'visible', False))\n"
        "    res['blocked'] = bool(app.apps_swipe._is_blocked())\n"
        "    app.quit()\n"
        "    return False\n"
        "def _on_act(*_a):\n"
        "    GLib.idle_add(_check)\n"
        "app.connect('activate', _on_act)\n"
        "app.run([])\n"
        "print('PTH_SWIPE_PROBE=' + json.dumps(res))\n"
    )
    env = dict(os.environ)
    env["PTH_TEST"] = "1"
    env["PTH_NO_LAYER_PRELOAD"] = "1"
    with tempfile.TemporaryDirectory(prefix="pth-swipe-smoke-") as td:
        env["PTH_EVENTS_LOG"] = os.path.join(td, "events.log")
        env["PTH_CRASH_FILE"] = os.path.join(td, "crashes")
        r = subprocess.run(
            [sys.executable, "-c", probe],
            env=env, capture_output=True, text=True, timeout=20, check=False,
        )
    line = next((ln for ln in (r.stdout or "").splitlines() if ln.startswith("PTH_SWIPE_PROBE=")), None)
    if not check(r.returncode == 0 and line is not None,
                 f"[apps-swipe] valódi launcher próba lefutott (rc={r.returncode})"):
        if r.stderr:
            print(r.stderr[-400:], flush=True)
        return
    data = json.loads(line.split("=", 1)[1])
    check(
        data.get("blocked") is False,
        f"[apps-swipe] alaphelyzetben _is_blocked() == False (kapott={data})",
    )


def _print_summary():
    p_cnt = RESULTS.count(True)
    f_cnt = RESULTS.count(False)
    s_cnt = len(SKIPPED)
    print(f"Eredmény: {p_cnt} OK, {f_cnt} HIBA, {s_cnt} KIHAGYVA", flush=True)
    for reason in SKIPPED:
        print(f"  (kihagyva: {reason})", flush=True)
    return 0 if f_cnt == 0 else 1


def run_smoke(out_dir=None, kb_only=False):
    RESULTS.clear()
    SKIPPED.clear()
    started_ts = time.time()
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    sw, sh, dock_h = android.window_dimensions()
    bar_h = android.titlebar_height()

    print(f"== Pi5 Touch Home live_smoke ({sw}x{sh}, dock={dock_h}, bar={bar_h}) ==", flush=True)

    # 0. Tiszta állapot (a futás előtt nyitva hagyott ablakok bezárása)
    _run_step("00-tiszta", close_all_windows)

    if kb_only:
        _run_step("keyboard", lambda: check_keyboard(out_dir, sw, sh, dock_h, bar_h))
        _run_step("waybar", lambda: check_waybar_process())
        return _print_summary()

    # 1. YouTube Music PWA fejlécikon
    _run_step("01-ytm-pwa", lambda: check_ytm_pwa_icon(out_dir))

    _run_step("android-fixed", lambda: _run_android_fixed_smoke(out_dir, sw, sh, dock_h, bar_h))

    # Vissza és szélmozdulatok valódi érintéssel
    _run_step("touch-nav", lambda: check_touch_nav(out_dir, sw, sh, dock_h, bar_h))

    _run_step("bar-swipe", lambda: check_bar_swipe(sw, sh, dock_h))

    _run_step("x-kerdes", lambda: check_close_question(out_dir, sw, sh, dock_h))

    _run_step("halvanyul", lambda: check_shutdown_dim(out_dir, sw, sh))

    _run_step("szelfeny", lambda: check_edge_glow(out_dir, sw, sh))

    _run_step("elokep", lambda: check_live_home(out_dir, sw, sh))

    _run_step("kezdogomb", lambda: check_home_button(out_dir, sw, sh, dock_h))

    _run_step("lerakas", lambda: check_home_button(out_dir, sw, sh, dock_h, by="minimize"))

    _run_step("alvo-bezaras", lambda: check_sleeping_close(out_dir, sw, sh))

    _run_step("panel-bill", lambda: check_panel_keyboard(out_dir, sw, sh, dock_h))
    # 23. A bemondás szövegkártyája
    _run_step("bemondas", lambda: check_announce(out_dir, sw, sh, dock_h))

    # 14. Képernyő-billentyűzet ellenőrzés (Kezdőlap, Összes app, Beállítások, Chromium, Android)
    _run_step("keyboard", lambda: check_keyboard(out_dir, sw, sh, dock_h, bar_h))

    # Valódi launcher alaphelyzet: apps_swipe._is_blocked() == False
    _run_step("apps-swipe", check_apps_swipe_unblocked)

    # Tiszta lezárás → Kezdőlap kép
    def _finish_home():
        android.close_active()
        time.sleep(0.8)
        check_waybar_process()
        home_img = grim_shot(out_dir, "21-kezdolap", zoom_box=(0, sh - dock_h - 4, sw // 2, sh))
        check_home_dock_visible(home_img, sw, sh, dock_h, since_ts=started_ts)

    _run_step("21-kezdolap", _finish_home)
    return _print_summary()


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="Képek + 3x kivágások mentési mappája")
    ap.add_argument("--kb-only", action="store_true", help="Csak a billentyűzet tesztek futtatása")
    ap.add_argument("--close-open", action="store_true",
                    help="A most nyitott appokat bezárhatja (enélkül ilyenkor el sem indul)")
    ap.add_argument("--dim-only", action="store_true",
                    help="Csak a leállítás előtti elhalványulás (a nyitott appokat nem zárja be)")
    ap.add_argument("--glow-only", nargs="*", metavar="LÉPÉS", default=None,
                    help="Csak a szélhúzás fénye: beallitasok kezdolap chromium youtube (üresen mind); a nyitott appokat lerakja, "
                         "de nem zárja be")
    ap.add_argument("--announce-only", nargs="*", metavar="LÉPÉS", default=None,
                    help="Csak a bemondás szövegkártyája: rovid hosszu kritikus nelkul nema billentyuzet keret zar video (üresen "
                         "mind); a nyitott appokat lerakja, de nem zárja be")
    ap.add_argument("--live-home-only", nargs="*", metavar="LÉPÉS", default=None,
                    help="Csak a felhúzás élő képe: youtube teljes chromium szoveg (üresen mind)")
    ap.add_argument("--home-button-only", nargs="*", metavar="LÉPÉS", default=None,
                    help="Csak a Kezdőlap gomb és az újranyitás: youtube teljes chromium szoveg gyors panel (üresen mind)")
    ap.add_argument("--minimize-only", nargs="*", metavar="LÉPÉS", default=None,
                    help="Csak a fejléc Lerakás gombja és az újranyitás: youtube chromium szoveg gyors felre x (üresen mind)")
    ap.add_argument("--sleep-close-only", nargs="*", metavar="LÉPÉS", default=None,
                    help="Csak a bezárás alvó Androidnál: x valto mind ujra, és a visszaalvás: vissza (üresen mind)")
    ap.add_argument("--panel-only", nargs="*", metavar="LÉPÉS", default=None,
                    help="Csak a Gyorsbeállítások és a billentyűzet: chromium szoveg kep eger (üresen mind)")
    args = ap.parse_args(argv[1:])
    if args.dim_only:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("halvanyul", lambda: check_shutdown_dim(args.out, *android.window_dimensions()[:2]))
        return _print_summary()
    if args.glow_only is not None:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("szelfeny", lambda: check_edge_glow(args.out, *android.window_dimensions()[:2], only=args.glow_only))
        return _print_summary()
    if args.announce_only is not None:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("bemondas", lambda: check_announce(args.out, *android.window_dimensions()[:3], only=args.announce_only))
        return _print_summary()
    opened = open_app_windows()
    if opened and not args.close_open:
        print(f"Nyitott appok: {[w.get('app_id') for w in opened]}. A teszt bezárná ezeket; "
              "kérdezd meg a gazdát, utána: --close-open", file=sys.stderr)
        return 3
    if args.live_home_only is not None:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("elokep", lambda: check_live_home(args.out, *android.window_dimensions()[:2], only=args.live_home_only))
        return _print_summary()
    if args.home_button_only is not None:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("kezdogomb", lambda: check_home_button(args.out, *android.window_dimensions()[:3], only=args.home_button_only))
        _run_step("waybar", check_waybar_process)
        return _print_summary()
    if args.minimize_only is not None:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("00-tiszta", close_all_windows)
        _run_step("lerakas", lambda: check_home_button(args.out, *android.window_dimensions()[:3], only=args.minimize_only, by="minimize"))
        return _print_summary()
    if args.sleep_close_only is not None:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("00-tiszta", close_all_windows)
        _run_step("alvo-bezaras", lambda: check_sleeping_close(args.out, *android.window_dimensions()[:2], only=args.sleep_close_only))
        return _print_summary()
    if args.panel_only is not None:
        if args.out:
            os.makedirs(args.out, exist_ok=True)
        _run_step("panel-bill", lambda: check_panel_keyboard(args.out, *android.window_dimensions()[:3], only=args.panel_only))
        return _print_summary()
    return run_smoke(out_dir=args.out, kb_only=args.kb_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
