#!/usr/bin/env python3
"""A fej nélküli ablakkezelő-teszt vezérlője (tests/test-wm.sh hívja, a labwc már fut).

Virtuális egérrel (wlrctl) a valódi fejlécgombokra kattint, az eredményt a
zwlr_foreign_toplevel állapotból és a képernyőkép képpontjaiból ellenőrzi, és grim
képeket készít (a fejlécről 3× nagyított kivágással).

  wm_drive.py SRC_DIR OUT_DIR PREFIX WxH light|dark
Kimenet: soronként „OK: …” / „HIBA: …”; kilépési kód = a hibák száma (max. 100).
"""
import os
import struct
import subprocess
import sys
import time

SRC, OUT, PREFIX, MODE, THEME = sys.argv[1:6]
sys.path.insert(0, SRC)
os.environ["PTH_TEST"] = "1"

import design as pth_design  # noqa: E402
import fullscreen_watch  # noqa: E402
import display  # noqa: E402
import toplevels  # noqa: E402
from PIL import Image  # noqa: E402

W, H = (int(v) for v in MODE.split("x"))
S = display.ui_scale(W, 1.0)
M = pth_design.wm_metrics(S)
LINUX_ID = "pth-demo"
SECOND_ID = "pth-demo2"        # az osztott nézet másik fele: Android-ablakkal nem osztható a képernyő
ANDROID_ID = "waydroid.com.android.vending"
CONTENT_BG = {  # a wm_demo_win.py tartalomszínei
    ("linux", "light"): (0xFF, 0xFF, 0xFF), ("linux", "dark"): (0x1F, 0x21, 0x24),
    ("android", "light"): (0xF6, 0xF8, 0xF5), ("android", "dark"): (0x12, 0x14, 0x12),
}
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


# ---------------- Wayland állapot ----------------
cli = toplevels.WaylandToplevelClient()
cli.connect(timeout=3.0)


def windows():
    deadline = time.monotonic() + 0.15
    while time.monotonic() < deadline:
        cli.sock.settimeout(0.05)
        try:
            cli.pump_nonblocking()
        except OSError:
            pass
        time.sleep(0.03)
    return {w.get("app_id"): w for w in cli.snapshot()}


def wait_for(pred, timeout=4.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ws = windows()
        if pred(ws):
            return ws
    return windows()


def handle_req(app_id, op, payload=b""):
    """Nyers zwlr_foreign_toplevel_handle_v1 kérés (0 set_maximized, 1 unset_maximized)."""
    w = windows().get(app_id)
    if not w:
        return False
    sync = cli._alloc_id()
    cli.sock.sendall(toplevels._wl_msg(w["id"], op, payload)
                     + toplevels._wl_msg(1, 0, struct.pack("<I", sync)))
    cli._wait_sync(sync, timeout=1.5)
    return True


def activate(app_id):
    w = windows().get(app_id)
    if w:
        cli.activate(w["id"])
    time.sleep(0.4)


# ---------------- Bevitel ----------------
def tap(x, y, double=False):
    """Koppintás a képernyő (x, y) pontjára: a mutatót a bal felső sarokba toljuk, onnan
    relatívan a célra (a virtuális mutatón nincs gyorsítás)."""
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "-20000"], check=False)
    subprocess.run(["wlrctl", "pointer", "move", str(int(x)), str(int(y))], check=False)
    time.sleep(0.12)
    subprocess.run(["wlrctl", "pointer", "click", "left"], check=False)
    if double:
        time.sleep(0.08)
        subprocess.run(["wlrctl", "pointer", "click", "left"], check=False)
    time.sleep(0.5)
    # A mutató félre (ne takarja a következő képet)
    subprocess.run(["wlrctl", "pointer", "move", "-20000", "20000"], check=False)


def slot_x(right_edge, slot):
    """A jobb oldali gombsor slot-adik gombjának közepe (0 = Bezárás, 1 = rés, 2 = _,
    3 = ▢, 4 = ▭, 5 = ⛶), a fejléc jobb szélétől számolva."""
    return right_edge - M["pad_x"] - slot * (M["btn_w"] + M["gap"]) - M["btn_w"] / 2


def icon_x(left_edge):
    return left_edge + M["pad_x"] + M["btn_w"] / 2


BAR_Y = M["bar"] / 2


# ---------------- Képek ----------------
def shot(name):
    p = os.path.join(OUT, f"{PREFIX}-{name}.png")
    subprocess.run(["grim", p], check=True)
    return Image.open(p).convert("RGB")


def zoom_bar(img, name, x0=0, x1=None, y0=0):
    """3× nagyított fejléc-kivágás (legközelebbi szomszéd: a képpontok élesek maradnak)."""
    x1 = W if x1 is None else x1
    crop = img.crop((int(x0), int(y0), int(x1), int(y0 + M["bar"] + 2)))
    crop = crop.resize((crop.width * 3, crop.height * 3), Image.NEAREST)
    crop.save(os.path.join(OUT, f"{PREFIX}-{name}-fejlec3x.png"))


def near(px, rgb, tol=6):
    return all(abs(a - b) <= tol for a, b in zip(px, rgb, strict=True))


# ---------------- A teszt ----------------
def main():
    ws = wait_for(lambda ws: LINUX_ID in ws and ANDROID_ID in ws, timeout=8.0)
    if not check(LINUX_ID in ws and ANDROID_ID in ws, "mindkét próbaablak megjelent"):
        return

    # 1. Alapból teljes méret (a normal típusú ablakokra), az Android a saját szabályával
    check(ws[LINUX_ID].get("maximized"), "a Linux ablak teljes méretben nyílik (windowRule Maximize)")
    check(not ws[ANDROID_ID].get("maximized"),
          "az Android ablak nem kap Maximize-t (a saját álló / fekvő szabálya marad)")
    img = shot("android-ablakos")
    zoom_bar(img, "linux-inaktiv", 0, W)
    # Az álló Android-ablak fejléce (középre helyezve): 3× kivágás a teljes fejlécről
    import re
    txt = open(os.path.expanduser("~/.config/pi5-touch-home/waybar/config.jsonc"), encoding="utf-8").read()
    dock = int(re.search(r'"height"\s*:\s*(\d+)', txt).group(1))
    pw, ph, _x = display.portrait_geometry(W, H, dock, bar_h=M["bar"])
    x0 = max(0, (W - pw) // 2 - 12)
    # a fejléc teteje: a labwc az ablakot (fejléccel együtt) függőlegesen középre teszi
    y0 = max(0, (H - dock - (ph + M["bar"])) // 2 - 2)
    zoom_bar(img, "android-allo", x0, min(W, x0 + pw + 24), y0)

    # 1b. perf: a teljes képernyő figyelő üresjáratban nem fogyaszt CPU-t (select, időzítő
    # nélkül) – Android elöl (álcsatorna fut) és Linux ablak elöl is
    def watcher_ticks(pat=os.path.join(SRC, "fullscreen_watch.py")):  # noqa: B008  # tesztsegéd alapértelmezett útvonal
        r = subprocess.run(["pgrep", "-f", pat], capture_output=True, text=True, timeout=5)
        tot = 0
        for pid in r.stdout.split():
            try:
                f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
                tot += int(f[11]) + int(f[12])
            except (OSError, IndexError, ValueError):
                pass
        return tot, bool(r.stdout.split())
    for label, app in (("Android elöl", ANDROID_ID), ("Linux ablak elöl", LINUX_ID)):
        activate(app)
        time.sleep(1.0)
        t0, alive = watcher_ticks()
        time.sleep(6.0)
        t1, _ = watcher_ticks()
        check(alive and t1 - t0 <= 2, f"perf: a figyelő 6 mp alatt {t1 - t0} tick CPU ({label}; ≤ 2 = ~0%)")

    # 2. Linux ablak teljes méretben: fejléc + gombok
    activate(LINUX_ID)
    img = shot("linux-max")
    zoom_bar(img, "linux-max", 0, W)
    lin = CONTENT_BG[("linux", THEME)]
    check(not near(img.getpixel((W // 2, 2)), lin), "teljes méretben is látszik a fejléc")
    check(near(img.getpixel((W // 2, int(M["bar"]) + 12)), lin),
          f"a fejléc pontosan {M['bar']} px magas (alatta már a tartalom)")

    # 3. Az üres rés a Bezárás előtt nem csinál semmit
    tap(slot_x(W, 1), BAR_Y)
    ws = windows()
    check(LINUX_ID in ws and ws[LINUX_ID].get("maximized") and not ws[LINUX_ID].get("minimized"),
          "a Bezárás előtti rés koppintásra nem csinál semmit (ablak marad, menü nincs)")
    img2 = shot("res-utan")
    diff = sum(1 for x in range(0, W, 7) for y in range(int(M["bar"]) + 4, H - 140, 23)
               if not near(img2.getpixel((x, y)), img.getpixel((x, y)), 10))
    check(diff < 8, f"a rés után nem nyílt menü (eltérő mintapontok: {diff})")

    # 4. Duplakopp a címsoron = vissza ablakos méretre, újra = teljes méret
    tap(W / 2, BAR_Y, double=True)
    ws = wait_for(lambda ws: not ws[LINUX_ID].get("maximized"))
    check(not ws[LINUX_ID].get("maximized"), "duplakopp a címsoron: ablakos méret")
    img = shot("linux-ablakos")
    handle_req(LINUX_ID, 0)
    ws = wait_for(lambda ws: ws[LINUX_ID].get("maximized"))

    # 5. ▢ Teljes méret gomb: ki / be
    tap(slot_x(W, 3), BAR_Y)
    ws = wait_for(lambda ws: not ws[LINUX_ID].get("maximized"))
    check(not ws[LINUX_ID].get("maximized"), "▢ gomb: teljes méretből ablakos méret")
    handle_req(LINUX_ID, 0)
    ws = wait_for(lambda ws: ws[LINUX_ID].get("maximized"))

    # 6. ⛶ Teljes képernyő: se fejléc, se alsó sáv
    tap(slot_x(W, 5), BAR_Y)
    ws = wait_for(lambda ws: ws[LINUX_ID].get("fullscreen"))
    check(ws[LINUX_ID].get("fullscreen"), "⛶ gomb: teljes képernyő")
    time.sleep(0.4)
    img = shot("linux-fs")
    check(near(img.getpixel((W // 2, 2)), lin) and near(img.getpixel((W - 3, H - 3)), lin)
          and near(img.getpixel((3, H - 3)), lin),
          "teljes képernyőn nincs fejléc és nincs alsó sáv (a sarkokban is a tartalom)")

    # 7. Kilépés a felső szélről lehúzással (nav.py edge-top, a lisgd ezt hívja)
    subprocess.run([sys.executable, os.path.join(SRC, "nav.py"), "edge-top"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    ws = wait_for(lambda ws: not ws[LINUX_ID].get("fullscreen"))
    check(not ws[LINUX_ID].get("fullscreen") and ws[LINUX_ID].get("maximized"),
          "felső szélről lehúzás: kilép a teljes képernyőből, a teljes méret megmarad")
    time.sleep(0.3)
    img = shot("linux-fs-utan")
    check(not near(img.getpixel((W // 2, H - 3)), lin), "kilépés után az alsó sáv újra látszik")

    # 7b. Ugyanez az alsó szélre vitt egérrel
    tap(slot_x(W, 5), BAR_Y)
    wait_for(lambda ws: ws[LINUX_ID].get("fullscreen"))
    subprocess.run([sys.executable, os.path.join(SRC, "nav.py"), "edge-mouse"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    ws = wait_for(lambda ws: not ws[LINUX_ID].get("fullscreen"))
    check(not ws[LINUX_ID].get("fullscreen"), "alsó szélre vitt egér: kilép a teljes képernyőből")

    # 7c. Linux / Chromium F11: az app maga kéri a teljes képernyőt (nincs rá labwc kötés)
    # (A wtype minden híváskor új virtuális billentyűzetet hoz létre; az első leütés a
    # keymap-csere miatt néha elvész – ez a tesztsegéd sajátja, ezért egy újrapróba.)
    def f11(want):
        for attempt in (1, 2):
            subprocess.run(["wtype", "-s", "150", "-P", "F11", "-s", "60", "-p", "F11"], check=False)
            ws = wait_for(lambda ws: bool(ws[LINUX_ID].get("fullscreen")) == want, timeout=2.5)
            if bool(ws[LINUX_ID].get("fullscreen")) == want:
                return attempt
        return 0

    activate(LINUX_ID)
    n = f11(True)
    check(n > 0, f"F11 (az app kérése): teljes képernyő (leütés: {n or 'nem sikerült'})")
    n = f11(False) if n else 0
    check(n > 0, f"F11 újra: vissza (leütés: {n or 'nem sikerült'})")
    if windows()[LINUX_ID].get("fullscreen"):      # ne húzza magával a további lépéseket
        cli.set_fullscreen(windows()[LINUX_ID]["id"], on=False)
        wait_for(lambda ws: not ws[LINUX_ID].get("fullscreen"))

    # 8. ▭ Osztott nézet: az elöl lévő balra, a másik Linux ablak jobbra, köztük az osztó; a másik ablak a próba-Android
    # színeit viseli, hogy a képen elváljanak
    second = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "wm_demo_win.py"),
                               SECOND_ID, "Másik ablak", "android", THEME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(lambda ws: SECOND_ID in ws, timeout=8.0)
    activate(LINUX_ID)
    andr = CONTENT_BG[("android", THEME)]
    div = pth_design.dp(24, S)

    def at(img, fx):
        return img.getpixel((int(fx * W), H // 2))

    def split_ready(want_left, want_right, timeout=6.0):
        end = time.monotonic() + timeout
        img = None
        while time.monotonic() < end:
            time.sleep(0.5)
            p = os.path.join(OUT, f"{PREFIX}-_tmp.png")
            subprocess.run(["grim", p], check=True)
            img = Image.open(p).convert("RGB")
            os.remove(p)
            if near(at(img, 0.12), want_left) and near(at(img, 0.88), want_right):
                return True
        return False

    def div_zoom(img, name, ratio):
        x = int(ratio * W)
        crop = img.crop((x - 4 * div, 0, x + 4 * div, H))
        crop.resize((crop.width * 3, crop.height * 3), Image.NEAREST).save(
            os.path.join(OUT, f"{PREFIX}-{name}-3x.png"))

    tap(slot_x(W, 4), BAR_Y)
    ok50 = split_ready(lin, andr)
    time.sleep(1.5)          # az osztó is a helyére kerül
    img = shot("oszto-50")
    check(ok50 and not near(at(img, 0.5), lin) and not near(at(img, 0.5), andr),
          "▭: ez az ablak balra, a másik jobbra, középen az osztó (50%)")
    div_zoom(img, "oszto-50", 0.5)
    tap(W / 2, H // 2, double=True)
    okx = split_ready(andr, lin)
    time.sleep(1.5)
    shot("oszto-csere")
    check(okx, "duplakopp az osztón: a két ablak helyet cserél")
    split_cmd = [sys.executable, os.path.join(SRC, "splitter.py"), "set"]
    subprocess.run(split_cmd + ["30"], check=False, timeout=10)
    time.sleep(2.5)
    img = shot("oszto-30")
    check(near(at(img, 0.15), andr) and near(at(img, 0.6), lin) and not near(at(img, 0.3), andr),
          "osztó 30%-on")
    zoom_bar(img, "oszto-30-bal", 0, int(0.3 * W) + div)
    div_zoom(img, "oszto-30", 0.3)
    subprocess.run(split_cmd + ["70"], check=False, timeout=10)
    time.sleep(2.5)
    img = shot("oszto-70")
    check(near(at(img, 0.6), andr) and near(at(img, 0.85), lin), "osztó 70%-on")
    handle_req(LINUX_ID, 0)
    time.sleep(1.5)
    windows()
    gone = not any(h.get("app_id") == "io.pi5touchhome.Splitter" and h.get("ready")
                   for h in cli.handles.values())
    check(gone, "teljes méretre váltáskor az osztó eltűnik")
    second.terminate()
    second.wait(timeout=5)

    # 9. App ikon: kis ablakmenü
    handle_req(LINUX_ID, 0)
    wait_for(lambda ws: ws[LINUX_ID].get("maximized"))
    before = shot("ikonmenu-elott")
    tap(icon_x(0), BAR_Y)
    time.sleep(0.3)
    img = shot("ikonmenu")
    diff = sum(1 for x in range(0, W // 3, 5) for y in range(int(M["bar"]) + 4, H // 2, 9)
               if not near(img.getpixel((x, y)), before.getpixel((x, y)), 10))
    check(diff > 40, f"ikonra koppintás: megnyílik az ablakmenü (eltérő mintapontok: {diff})")
    subprocess.run(["wtype", "-k", "Escape"], check=False)
    time.sleep(0.4)

    # 10. _ Kicsinyítés
    tap(slot_x(W, 2), BAR_Y)
    ws = wait_for(lambda ws: ws[LINUX_ID].get("minimized"))
    check(ws[LINUX_ID].get("minimized"), "_ gomb: kicsinyítés")
    activate(LINUX_ID)
    handle_req(LINUX_ID, 0)
    wait_for(lambda ws: ws[LINUX_ID].get("maximized") and not ws[LINUX_ID].get("minimized"))

    # 10b. Kártyás Appváltó (D rész): az alsó sáv Appváltó gombjának parancsa
    subprocess.run([sys.executable, os.path.join(SRC, "waybar_nav.py"), "switcher"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    time.sleep(3.0)
    img = shot("appvalto")
    # Az Appváltó-ablak skipTaskbar (a foreign-toplevel lista nem mutatja): az indító állapotfájlja szól
    sys.path.insert(0, SRC)
    import waybar_nav
    sw_open = bool(waybar_nav.read_launcher_state().get("switcher_open"))
    check(sw_open, "a kártyás Appváltó megnyílik")
    top = int(H * 0.30)
    crop = img.crop((0, top, W // 2, min(H, top + int(H * 0.36))))
    crop.resize((crop.width * 3, crop.height * 3), Image.NEAREST).save(
        os.path.join(OUT, f"{PREFIX}-appvalto-3x.png"))
    subprocess.run(["wtype", "-s", "150", "-k", "Escape"], check=False)
    time.sleep(0.8)

    # 11. Android ablak: fejléc teljes méretben, ⛶, kilépés a Vissza / alsó szél felől
    activate(ANDROID_ID)
    handle_req(ANDROID_ID, 0)
    ws = wait_for(lambda ws: ws[ANDROID_ID].get("maximized"))
    time.sleep(0.4)
    img = shot("android-max")
    zoom_bar(img, "android-max", 0, W)
    andr = CONTENT_BG[("android", THEME)]

    # 11a. Automatikus teljes képernyő (YouTube-videó): a figyelő az fs=1 / fs=0 sorra vált
    feed = os.path.join(os.environ["XDG_RUNTIME_DIR"], "fsfeed")

    def push(line):
        with open(feed, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        time.sleep(0.3)

    def android_fs(want, timeout=4.0):
        return wait_for(lambda ws: bool(ws[ANDROID_ID].get("fullscreen")) == want, timeout)

    time.sleep(1.2)          # a figyelő elindítja a csatornát, ha Android van elöl
    push("fs=1")             # kezdeti állapot (Play Áruház-eset élesben): nem kapcsolhat
    time.sleep(1.0)
    check(not windows()[ANDROID_ID].get("fullscreen"),
          "a kezdeti fs=1 nem kapcsol teljes képernyőre (élesben téves volt a Play Áruháznál)")
    push("fs=0")
    push("fs=1")
    ws = android_fs(True)
    check(ws[ANDROID_ID].get("fullscreen"), "Android immerzív mód (fs=1): a figyelő valódi teljes képernyőre vált")
    time.sleep(0.4)
    img = shot("android-auto-fs")
    check(near(img.getpixel((W // 2, 2)), andr) and near(img.getpixel((W // 2, H - 3)), andr),
          "automatikus teljes képernyő: se fejléc, se alsó sáv (nincs fekete sáv)")
    push("fs=0")
    ws = android_fs(False)
    check(not ws[ANDROID_ID].get("fullscreen") and ws[ANDROID_ID].get("maximized"),
          "az app kilép (fs=0): visszaáll, a teljes méret megmarad")
    push("fs=1")
    android_fs(True)
    # A Vissza az appnak szól (az lép ki magától); a kézi kilépés a felső szélről lehúzás
    subprocess.run([sys.executable, os.path.join(SRC, "nav.py"), "edge-top"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    ws = android_fs(False)
    st = fullscreen_watch.read_state()
    check(not ws[ANDROID_ID].get("fullscreen") and st.get("suppressed"),
          "felső szélről lehúzás: kilép a teljes képernyőből, és megjegyzi a kézi kilépést")
    activate(LINUX_ID)
    time.sleep(0.8)
    activate(ANDROID_ID)
    time.sleep(1.2)
    push("fs=1")             # a csatorna újraindul, és az app még mindig teljes képernyős
    time.sleep(1.2)
    ws = windows()
    check(not ws[ANDROID_ID].get("fullscreen") and fullscreen_watch.read_state().get("suppressed"),
          "kézi kilépés után ablakváltáskor sem ugrik vissza magától")
    push("fs=0")
    push("fs=1")
    ws = android_fs(True)
    check(ws[ANDROID_ID].get("fullscreen"), "az app új teljes képernyős módja már újra vált")
    push("fs=0")
    android_fs(False)

    # 11b. Kézi ⛶ az Android-ablakon: a fejlécét a launcher rajzolja, a gombja ezt a parancsot hívja
    subprocess.run([sys.executable, os.path.join(SRC, "fullscreen_watch.py"), "toggle"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    ws = wait_for(lambda ws: ws[ANDROID_ID].get("fullscreen"))
    check(ws[ANDROID_ID].get("fullscreen"), "Android ablak: ⛶ teljes képernyő")
    time.sleep(0.4)
    img = shot("android-fs")
    check(near(img.getpixel((W // 2, 2)), andr) and near(img.getpixel((W // 2, H - 3)), andr),
          "Android teljes képernyő: se fejléc, se alsó sáv")
    subprocess.run([sys.executable, os.path.join(SRC, "nav.py"), "edge-mouse"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    ws = wait_for(lambda ws: not ws[ANDROID_ID].get("fullscreen"))
    check(not ws[ANDROID_ID].get("fullscreen"), "Android: alsó szélre vitt egér kilép a teljes képernyőből")
    time.sleep(0.3)
    shot("android-fs-utan")

    # 12. Bezárás (Linux): a jobb szélső gomb
    activate(LINUX_ID)
    tap(slot_x(W, 0), BAR_Y)
    ws = wait_for(lambda ws: LINUX_ID not in ws)
    check(LINUX_ID not in ws, "X gomb: bezárja a Linux ablakot")


if __name__ == "__main__":
    try:
        main()
    finally:
        cli.close_conn()
    sys.exit(min(100, RESULTS.count(False)))
