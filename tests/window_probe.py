#!/usr/bin/env python3
"""Ablakméret-próba (a Pi-n, a színpadon): a fejléc „kisebb ablak” gombja valódi appokkal.

    python3 tests/probe.py -- python3 tests/window_probe.py [--src MAPPA] [--out MAPPA] [--mode 1280x720] [--size 1.0] [app …]

Appok: chromium, webapp, fajlok, szamologep. Megméri az ablak tartalmát (a kompozitortól), és képet ment minden lépésről.
Az élő munkamenethez nem nyúl; a Chromium eldobható profillal fut."""
import argparse
import json
import os
import socket
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stage  # noqa: E402

BTN_LEFT = 0x110
PAGE = "data:text/html,<title>Pr%C3%B3ba</title><body style='background:%23fff;font:24px sans-serif'><h1>Pr%C3%B3ba</h1><input autofocus>"


class Pointer:
    """Virtuális mutató lenyomással, húzással és felengedéssel (a wlrctl csak kattintani tud)."""

    def __init__(self, T, path):
        self.T, self.t0 = T, time.monotonic()
        self.s = socket.socket(socket.AF_UNIX)
        self.s.connect(path)
        self.s.sendall(T._wl_msg(1, 1, struct.pack("<I", 2)) + T._wl_msg(1, 0, struct.pack("<I", 3)))
        buf, found, done = b"", {}, False
        while not done:
            buf += self.s.recv(65536)
            while len(buf) >= 8:
                oid, sop = struct.unpack_from("<II", buf)
                size, op = sop >> 16, sop & 0xFFFF
                if len(buf) < size:
                    break
                msg, buf = buf[8:size], buf[size:]
                if oid == 2 and op == 0:
                    found[T._unpack_str(msg, 4)[0]] = struct.unpack_from("<I", msg)[0]
                done |= oid == 3
        name = "zwlr_virtual_pointer_manager_v1"
        self.s.sendall(T._wl_msg(2, 0, struct.pack("<I", found[name]) + T._pack_str(name) + struct.pack("<II", 1, 4))
                       + T._wl_msg(4, 0, struct.pack("<II", 0, 5)))

    def _send(self, op, fmt, *args):
        t = int((time.monotonic() - self.t0) * 1000)
        self.s.sendall(self.T._wl_msg(5, op, struct.pack("<I" + fmt, t, *args)) + self.T._wl_msg(5, 4))
        time.sleep(0.012)

    def move(self, x, y):
        self._send(1, "IIII", int(x), int(y), stage.W, stage.H)

    def button(self, down):
        self._send(2, "II", BTN_LEFT, int(down))

    def click(self, x, y):
        self.move(x, y)
        time.sleep(0.05)
        self.button(1)
        time.sleep(0.05)
        self.button(0)

    def drag(self, x0, y0, x1, y1, steps=24, hold=None, rest=0.4):
        self.move(x0, y0)
        time.sleep(0.05)
        self.button(1)
        for i in range(1, steps + 1):
            self.move(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps)
        time.sleep(rest)
        if hold:
            hold()
        self.button(0)


class Probe:
    def __init__(self, st, out):
        sys.path.insert(0, st.src)
        os.environ.update(WAYLAND_DISPLAY=st.env["WAYLAND_DISPLAY"], HOME=st.home)
        import design
        import display
        import toplevels
        self.st, self.out, self.T = st, out, toplevels
        self.m = design.wm_metrics(display.ui_scale(stage.W, st.size))
        self.dock = design.dp(design.SIZE["wb_height"], display.ui_scale(stage.W, st.size))
        self.ptr = Pointer(toplevels, os.path.join(st.run, st.env["WAYLAND_DISPLAY"]))
        self.bad = 0

    def wins(self):
        return [w for w in self.T.list_windows() if not self.T.is_ignored_window(w.get("app_id"), w.get("title"))]

    def win(self, ident=None):
        ws = self.wins()
        return next((w for w in ws if w.get("identifier") == ident), None) if ident else self.T.active_window(ws)

    def size(self, ident):
        return self.T.query_toplevel_size(identifier=ident, timeout=1.0)

    def shot(self, name):
        path = os.path.join(self.out, name + ".png")
        self.st.sh("grim", path)
        return path

    def note(self, app, step, ident, want=None):
        self.ptr.move(2, stage.H / 2)       # a mutató alatt felugró súgó beleszámítana a méretbe
        time.sleep(0.3)
        w, sz = self.win(ident) or {}, self.size(ident)
        ok = want is None or want(bool(w.get("maximized")), sz)
        self.bad += not ok
        print(f"{'  ' if ok else 'X '}{app:12} {step:34} teljes={int(bool(w.get('maximized')))} méret={sz}", flush=True)
        self.shot(f"{app}-{step.replace(' ', '_')}")
        return sz

    def slot_x(self, right, slot):
        """A jobb oldali gombsor slot-adik helyének közepe: 0 bezárás, 2 lerakás, 3 méret, 4 teljes képernyő."""
        m = self.m
        return right - m["pad_x"] - slot * (m["btn_w"] + m["gap"]) - m["btn_w"] / 2

    def key(self, k):
        self.st.sh("wtype", "-M", "logo", "-M", "ctrl", "-M", "alt", "-s", "20", "-k", k, "-s", "20",
                   "-m", "alt", "-m", "ctrl", "-m", "logo")

    def open(self, app):
        prof = os.path.join(self.st.run, "chr")
        pref = os.path.join(prof, "Default/Preferences")
        if not os.path.exists(pref):                    # a labwc fejléce, mint élesben (config.sh)
            os.makedirs(os.path.dirname(pref))
            with open(pref, "w", encoding="utf-8") as f:
                json.dump({"browser": {"custom_chrome_frame": False}}, f)
        chrome = ["chromium", f"--user-data-dir={prof}", "--no-first-run", "--ozone-platform=wayland",
                  "--password-store=basic", f"--force-device-scale-factor={0.6667 * 1.25 * self.st.size * stage.W / 1280:.3f}"]
        cmd = {"chromium": [*chrome, PAGE], "webapp": [*chrome, "--app=" + PAGE],
               "fajlok": ["nautilus", "--new-window", self.st.home], "szamologep": ["gnome-calculator"]}[app]
        before = {w.get("identifier") for w in self.wins()}
        self.st.spawn(f"app-{app}", cmd)
        new = stage.wait_for(lambda: next((w for w in self.wins() if w.get("identifier") not in before), None), 30)
        time.sleep(3)
        return new["identifier"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(HERE, "..", "src"))
    ap.add_argument("--out", default="/tmp")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0, choices=(0.9, 1.0, 1.2))
    ap.add_argument("apps", nargs="*")
    a = ap.parse_args()
    stage.W, stage.H = (int(v) for v in a.mode.split("x"))
    os.makedirs(a.out, exist_ok=True)
    env = {"XDG_CURRENT_DESKTOP": "labwc:wlroots", "GDK_BACKEND": "wayland"}
    with stage.Stage(a.src, env=env, size=a.size) as st:
        p = Probe(st, a.out)
        st.start_launcher()
        time.sleep(4)
        # a próbafelület alapból nem figyeli az ablakokat; a root segéd itt /bin/false
        st.launcher("import os; os.environ.pop('PTH_TEST'); app._start_toplevel_monitor(); app.fullscreen_edge._build(); app._watch_osk_dbus()")
        st.start_osk()
        time.sleep(1)
        for app in a.apps or ("chromium", "webapp", "fajlok", "szamologep"):
            run(p, app)
    print("hibás lépés:", p.bad)
    return min(1, p.bad)


def near(a, b):
    return all(abs(x - y) <= 6 for x, y in zip(a, b, strict=True))       # a Chromium a nagyítása miatt kerekít


def run(p, app):
    ident = p.open(app)
    if app == "chromium":               # a böngésző a legutóbbi méretével nyílik: másodszorra, mint a gazdánál
        p.T.close_window(p.win(ident))
        time.sleep(3)
        ident = p.open(app)
    # a GNOME-appok a saját fejlécüket rajzolják, azon nincs méretgomb: ott a kompozitornak szóló kérés a gomb
    ssd, W, bar = app in ("chromium", "webapp"), stage.W, p.m["bar"]
    work_h = stage.H - p.dock
    shadow = 0 if ssd else 122
    grab = 3 if ssd else 0              # a labwc kerete kívülről is megfogható
    sx, sy, sw, sh = 0.17 * W, 0.17 * work_h, 0.66 * W, 0.66 * work_h

    def full(m, _sz):
        return m

    def small(m, sz, w=sw, h=sh):
        """A várt kis méret; az app legkisebb mérete lehet nagyobb."""
        h -= bar if ssd else 0
        return not m and -6 <= sz[0] - shadow - w <= 200 and -6 <= sz[1] - shadow - h <= 200

    def press(right=None, y=None):
        if ssd:
            p.ptr.click(p.slot_x(right or W, 3), y or bar / 2)
        else:
            p.T.set_window_maximized(p.win(ident), on=not p.win(ident).get("maximized"))
        time.sleep(1.2)

    def grow():
        p.T.set_window_maximized(p.win(ident), on=True)
        time.sleep(1.0)

    def osk(on):
        """A sáv billentyűzet gombja (jobbról a második)."""
        f = W / 1280
        p.st.touch(int(W - 125 * f), int(stage.H - p.dock / 2))
        stage.wait_for(lambda: p.st.osk_open() == on, 6)
        time.sleep(1.5)
    p.note(app, "01 nyitas", ident, full)
    press()
    first = p.note(app, "02 gomb kisebb", ident, small)
    press(sx + sw, sy + bar / 2)
    p.note(app, "03 gomb teljes", ident, full)
    press()
    p.note(app, "04 gomb kisebb", ident, lambda m, sz: not m and near(sz, first))
    # a gazda elhúzza, aztán a jobb alsó sarkánál átméretezi
    p.ptr.drag(W / 2, sy + bar * 0.6, W / 2 - 100, sy + bar * 0.6 - 60)
    p.ptr.drag(sx - 100 + first[0] - shadow + grab, sy - 60 + first[1] - shadow + (bar if ssd else 0) + grab, W - 260, work_h - 120)
    time.sleep(0.8)
    own = p.note(app, "05 elhuzva atmeretezve", ident, lambda m, sz: not m)
    grow()
    press()
    p.note(app, "06 sajat meret vissza", ident, lambda m, sz: not m and near(sz, own))
    p.T.minimize_window(p.win(ident))
    time.sleep(1.2)
    p.shot(f"{app}-07a_lerakva")
    p.T.activate_window(p.win(ident))
    time.sleep(1.2)
    p.note(app, "07 lerakas utan", ident, lambda m, sz: not m and near(sz, own))
    osk(True)
    p.note(app, "08a kis ablak billentyuzettel", ident, lambda m, sz: not m and near(sz, own))
    osk(False)
    p.note(app, "08b kis ablak utana", ident, lambda m, sz: not m and near(sz, own))
    grow()
    osk(True)
    p.note(app, "08c billentyuzet folott", ident, lambda m, sz: not m and (sz[1] < work_h * 0.75 and sz[0] >= W or not ssd))
    osk(False)
    p.note(app, "08d billentyuzet zarva teljes", ident, full)
    press()
    p.note(app, "09 billentyuzet utan", ident, lambda m, sz: not m and near(sz, own))
    grow()
    p.ptr.drag(W / 2, bar * 0.6, W / 2, bar * 0.6 + 220, hold=lambda: p.shot(f"{app}-10a_huzas_kozben"))
    time.sleep(0.8)
    p.note(app, "10 lehuzva", ident, lambda m, sz: not m and near(sz, own))
    grow()
    p.ptr.drag(W / 2, 3, W / 2, 300)
    time.sleep(0.8)
    if ssd:
        p.note(app, "11 a felso szelrol huzva marad", ident, full)
    grow()
    # félre, mellette egy másik ablak
    other = p.st.spawn("app-pair", [sys.executable, os.path.join(HERE, "wm_demo_win.py"), "pth-demo", "Másik ablak", "linux", "light"])
    time.sleep(2.5)
    p.T.activate_window(p.win(ident))
    time.sleep(0.5)
    p.ptr.drag(W / 2, bar * 0.6, 2, work_h / 2)
    time.sleep(1)
    tile = W / 2 + (0 if ssd else 40)       # a saját fejlécű app keskeny, láthatatlan szegélyével
    half = p.note(app, "12a felre", ident, lambda m, sz: not m and abs(sz[0] - tile) < 8)
    osk(True)
    p.note(app, "12b felre billentyuzettel", ident, lambda m, sz: not m and sz[0] < W * 0.6 and (sz[1] < half[1] * 0.75 or not ssd))
    osk(False)
    p.note(app, "12c felre, utana", ident, lambda m, sz: not m and near(sz, half))
    press(W / 2)
    p.note(app, "13 felrol teljes", ident, full)
    time.sleep(1)
    press()
    p.note(app, "14 fel utan kisebb", ident, lambda m, sz: not m and near(sz, own))
    other.terminate()
    time.sleep(0.5)
    # szinte teljes méretre húzva a következő kisebb méret újra az alap
    p.key("s")
    time.sleep(0.8)
    p.note(app, "15 alap kisebb", ident, small)
    p.ptr.drag(W / 2, sy + bar * 0.6, W / 2 - sx + 8, bar * 0.6 + 4)
    h = first[1] - shadow + (bar if ssd else 0)
    p.ptr.drag(8 + first[0] - shadow + grab, 4 + h + grab, W - 14, work_h - 10)
    time.sleep(0.8)
    p.note(app, "16 szinte teljes", ident, lambda m, sz: not m and sz[0] > 0.9 * W)
    grow()
    press()
    p.note(app, "17 ujra az alap", ident, small)
    p.T.close_window(p.win(ident))
    time.sleep(1.5)


if __name__ == "__main__":
    sys.exit(main())
