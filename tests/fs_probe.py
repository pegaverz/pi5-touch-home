#!/usr/bin/env python3
"""A gazda teljes képernyőjének átmenete a próbaszínpadon, ál-Android-ablakkal (71f): a lassan átrendeződő app soha nem látszik
a fejléc alatt, és az Android sávjaiból sem villan be semmi.

    PTH_STAGE=1920x1080 python3 tests/probe.py -- python3 tests/fs_probe.py [KÉPEK MAPPÁJA]

Az ál-app LAG_MS késéssel követi a „sávok” állapotát, a két sávja élénkpiros: ha egy képkockán piros látszik, az hiba.
Kilépési kód: 0 rendben, 1 hiba."""
import io
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
LAG_MS = 300
APP = "waydroid.com.example.proba"

WIN = '''
import os, sys, gi
gi.require_version("Gtk", "4.0"); gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Graphene, Gtk
app_id, flag, top, bottom, w, h, lag = sys.argv[1], sys.argv[2], *map(int, sys.argv[3:8])
GLib.set_prgname(app_id)
def rgb(r, g, b):
    c = Gdk.RGBA(); c.red, c.green, c.blue, c.alpha = r / 255, g / 255, b / 255, 1; return c
class App(Gtk.Widget):
    full = False
    def do_snapshot(self, s):
        W, H = self.get_width(), self.get_height(); y0, y1 = (0, H) if self.full else (top, H - bottom)
        box = lambda x, y, bw, bh, c: s.append_color(rgb(*c), Graphene.Rect().init(x, y, bw, bh))
        box(0, 0, W, H, (24, 26, 30))
        for k in range(0, (y1 - y0) // 60 + 1):
            y = y0 + k * 60
            box(40, y + 8, W * 0.3 + (k * 137) % 400, 36, ((k * 53) % 200 + 40, (k * 91) % 200 + 40, 200)) if y < y1 else None
        if not self.full:
            box(0, 0, W, top, (255, 0, 0)); box(0, H - bottom, W, bottom, (255, 0, 0))
win = Gtk.Window(title="Proba"); win.set_default_size(w, h); a = App(); win.set_child(a)
a.set_size_request(w, h)      # mint a Waydroid: az ablak képe akkor is teljes méretű, ha a labwc kisebbet kérne
def look():
    want = os.path.exists(flag)
    if want != a.full and not getattr(a, "due", 0):
        a.due = GLib.timeout_add(lag, lambda: (setattr(a, "full", os.path.exists(flag)), setattr(a, "due", 0), a.queue_draw(), False)[3])
    return True
GLib.timeout_add(15, look); win.present(); GLib.MainLoop().run()
'''

SETUP = '''
import os, android as A, android_bars as B, toplevels as T
for k in ("PTH_TEST",): os.environ.pop(k, None)
def _apply(pkg):
    open(FLAG, "w").close() if pkg else os.path.exists(FLAG) and os.unlink(FLAG)
    return "ok"
B.apply = _apply
A.fixed_display_size = lambda *a, **k: (SW, SH)
# A fejléc helyett (a színpadon ki van kapcsolva) egy szürke csík ugyanott, ugyanabban a rétegben
import gi
from gi.repository import Gtk, Gtk4LayerShell as LS
head = Gtk.Window(application=app, decorated=False, css_classes=["ds", "ds-dark"])
LS.init_for_window(head); LS.set_layer(head, LS.Layer.TOP); LS.set_exclusive_zone(head, -1)
for e in (LS.Edge.TOP, LS.Edge.LEFT, LS.Edge.RIGHT): LS.set_anchor(head, e, True)
css = Gtk.CssProvider(); css.load_from_string(".proba-fej { background: #556677; }")
Gtk.StyleContext.add_provider_for_display(head.get_display(), css, 900)
box = Gtk.Box(height_request=BAR, hexpand=True, css_classes=["proba-fej"]); head.set_child(box); head.set_visible(True)
def go(mode):
    on = mode == "fs_enter"
    app.android_splash.fs_transition.begin(mode, app_key=APP, timeout_s=2.5, on_commit=lambda: head.set_visible(not on),
        window_op=lambda: T.set_window_fullscreen({"app_id": APP, "title": ""}, on=on), reflow=B.reflow("com.example.proba" if on else "", APP))
'''


def film(st, act, secs):
    """[(ms, kép)] a színpad képernyőjéről."""
    from PIL import Image
    out, stop, t0 = [], threading.Event(), time.monotonic()

    def run():
        while not stop.is_set():
            t = time.monotonic()
            raw = subprocess.run(["grim", "-t", "ppm", "-"], env=st.env, capture_output=True, timeout=10, check=True).stdout
            out.append((round((t - t0) * 1000), raw))
    th = threading.Thread(target=run)
    th.start()
    time.sleep(0.15)
    act()
    time.sleep(secs)
    stop.set()
    th.join()
    return [(t, Image.open(io.BytesIO(r)).convert("RGB")) for t, r in out]


def reds(im):
    """Hány piros (Android-sáv) képpont látszik, ritkítva."""
    w, h = im.size
    px = im.load()
    return sum(1 for y in range(0, h, 4) for x in range(0, w, 16) if px[x, y][0] > 200 and max(px[x, y][1:]) < 60)


def main(argv):
    from stage import H, W, Stage
    out = argv[1] if len(argv) > 1 else ""
    bad = 0
    with Stage(SRC) as st:
        st.start_launcher()
        bar, dock = st.launcher("import ds, design; [int(ds.dp(design.SIZE[k])) for k in ('wm_bar', 'wb_height')]")
        flag = os.path.join(st.run, "full")
        st.spawn("app", [sys.executable, "-c", WIN, APP, flag, str(bar), str(dock), str(W), str(H), str(LAG_MS)])
        time.sleep(2.5)
        st.launcher(f"FLAG, APP, SW, SH = {flag!r}, {APP!r}, {W}, {H}; BAR = {bar}\n" + SETUP)
        time.sleep(0.5)
        for name, mode in (("be", "fs_enter"), ("ki", "fs_exit"), ("be2", "fs_enter"), ("ki2", "fs_exit")):
            fr = film(st, lambda m=mode: st.launcher(f"go({m!r})"), 2.0)
            idle = st.launcher("app.android_splash.fs_transition.state")
            worst = max((reds(im), t) for t, im in fr)
            ok = idle == "idle" and worst[0] == 0
            bad += not ok
            print("OK  " if ok else "HIBA", f"{W}x{H}", name, "képkocka", len(fr), "legtöbb piros (db, ms)", worst, idle)
            if out:
                for t, im in fr[:: max(1, len(fr) // 12)]:
                    im.resize((im.width // 3, im.height // 3)).save(os.path.join(out, f"{name}-{t:04d}.png"))
        err = [ln for ln in st.events("bg_error")]
        bad += bool(err)
        print(*err[:5], sep="\n")
        bad += len(st.events("bars_redraw")) != 4
        print([ln.split("android_bars")[-1][:90] for ln in st.events("bars_redraw")])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    sys.exit(main(sys.argv))
