#!/usr/bin/env python3
"""Szélre húzott ablakok próbája (a Pi-n, a színpadon): a valódi labwc, felület, sáv és billentyűzet.

    python3 tests/probe.py -- python3 tests/snap_probe.py kepek|menet|gepeles [--out MAPPA] [--theme light|dark] [--mode 1280x720] [--size 1.0]

kepek: a kijelölés húzás közben a bal, jobb és felső szélen meg egy sarokban, és hogy az ablak pontosan oda kerül-e.
menet: két ablak egymás mellett; az egyik lerakása, visszahozása a sávról, bezárása; méretgomb, teljes képernyő, elhúzás.
gepeles: a félre és az alsó negyedbe tett Chromium a billentyűzet fölé megy, és pontosan visszatér.
Az élő munkamenethez nem nyúl; a Chromium eldobható profillal fut."""
import argparse
import os
import sys
import time

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stage  # noqa: E402
import window_probe  # noqa: E402

SETUP = """
import os
import window_motion
os.environ.pop('PTH_TEST', None)
app._start_toplevel_monitor()
app._watch_osk_dbus()
app.live_home._build()
app.app_switcher._build()           # a színpad indulásakor még sima ablakként épült
app.live_home._button = window_motion.Button(app.live_home.scenes.command)
"""
# A két próbaablak tartalmának színe (wm_demo_win.py): erről ismerjük meg őket a képernyőképen
COLORS = {"light": {"A": (0xFF, 0xFF, 0xFF), "B": (0xF6, 0xF8, 0xF5)}, "dark": {"A": (0x1F, 0x21, 0x24), "B": (0x12, 0x14, 0x12)}}


class Snap:
    def __init__(self, st, a):
        self.st, self.a, self.p = st, a, window_probe.Probe(st, a.out)
        self.bar, self.b, self.low = self.p.m["bar"], self.p.m["border"], stage.H - self.p.dock
        self.work = (0, 0, stage.W, self.low)

    def launcher(self):
        self.st.start_launcher()
        time.sleep(2)
        self.st.launcher(SETUP)

    def demo(self, name):
        self.st.spawn("demo" + name, [sys.executable, os.path.join(HERE, "wm_demo_win.py"), "pth-demo" + name, "Próba " + name,
                                      {"A": "linux", "B": "android"}[name], self.a.theme])
        stage.wait_for(lambda: self.win(name), 15)
        time.sleep(1.2)

    def win(self, name):
        return next((w for w in self.p.wins() if w["app_id"] == "pth-demo" + name), None)

    def check(self, what, ok, info=""):
        self.p.bad += not ok
        print(f"{'  ' if ok else 'X '}{what}{'' if ok else f'  → {info}'}", flush=True)

    def place(self, name):
        """A próbaablak helye kerettel és fejléccel: a tartalmának színe alapján, egy friss képről."""
        im = Image.open(self.p.shot("hely")).convert("RGB")
        want, px = COLORS[self.a.theme][name], im.load()
        cols = [sum(px[x, y] == want for y in range(0, self.low, 8)) for x in range(stage.W)]
        rows = [sum(px[x, y] == want for x in range(0, stage.W, 16)) for y in range(self.low)]
        # a Kezdőlap feliratai is lehetnek ilyen színűek: csak a tömör rész számít
        xs, ys = ([i for i, n in enumerate(line) if n > max(6, 0.5 * max(line))] for line in (cols, rows))
        if not xs or not ys:
            return None
        full = xs[0] == 0 and xs[-1] == stage.W - 1          # teljes méretben nincs keret
        b = 0 if full else self.b
        return xs[0] - b, ys[0] - self.bar - b, xs[-1] + 1 + b, ys[-1] + 1 + b

    def at(self, name, want):
        """Megvárja, hogy az ablak ott legyen (a mozgásnak vége)."""
        got = stage.wait_for(lambda: (r := self.place(name)) and all(abs(u - v) <= 1 for u, v in zip(r, want, strict=True)) and r, 3)
        return bool(got), self.place(name)

    def half(self, side):
        return (0, 0, stage.W // 2, self.low) if side == "left" else (stage.W // 2, 0, stage.W, self.low)

    def quarter(self, side, low):
        x0, _y, x1, _l = self.half(side)
        return x0, self.low // 2 * low, x1, self.low // 2 * (1 + low)

    def drag(self, name, x, y, hold=None):
        """A fejlécénél fogva oda húzza."""
        x0, y0, *_ = self.place(name)
        self.p.ptr.drag(x0 + 150 * stage.W / 1280, y0 + self.bar / 2, x, y, hold=hold)
        time.sleep(0.4)

    def key(self, k):
        self.p.key(k)
        time.sleep(0.5)

    # ---- próbák
    def kepek(self):
        self.launcher()
        self.demo("A")
        mid = self.low * 0.55
        for name, x, y, want in (("bal", 1, mid, self.half("left")), ("jobb", stage.W - 2, mid, self.half("right")),
                                 ("sarok", stage.W - 2, self.low - 8, self.quarter("right", 1)), ("felso", stage.W / 2, 1, self.work)):
            self.key("t") if self.win("A")["maximized"] else None
            file = f"{name}-{stage.H}-{self.a.theme}"
            self.drag("A", x, y, hold=lambda f=file: self.p.shot(f))
            self.check(f"{name}: az ablak a kijelölt helyen", *self.at("A", want))
            edges = self.edges(file, want)
            self.check(f"{name}: a kijelölés ugyanaz a terület", sum(e > 0.25 for e in edges) >= 3, edges)
        self.key("t")
        here = self.place("A")
        self.drag("A", stage.W * 0.4, self.low * 0.4)
        now = self.place("A")
        self.check("máshol elengedve ott marad, a saját méretében", now[:2] != here[:2] and now[2] - now[0] == here[2] - here[0], now)

    def edges(self, file, rect):
        """A kijelölés kerete: a `rect` bal, felső, jobb és alsó szélén a kiemelőszín aránya (a húzott ablak takarhat belőle)."""
        sys.path.insert(0, self.st.src)
        import design
        on = tuple(int(design.palette(self.a.theme)["on"][i:i + 2], 16) for i in (1, 3, 5))
        im = Image.open(os.path.join(self.a.out, file + ".png")).convert("RGB")
        px = im.load()
        x0, y0, x1, y1 = rect
        return [round(sum(px[p] == on for p in line) / len(line), 2) for line in (
            [(x0, y) for y in range(y0, y1)], [(x, y0) for x in range(x0, x1)],
            [(x1 - 1, y) for y in range(y0, y1)], [(x, y1 - 1) for x in range(x0, x1)])]

    def nav(self, call):
        self.st.launcher("app.nav." + call)
        time.sleep(1.3)

    def icon(self, name):
        """Koppintás a sáv ikonjára."""
        x, y = self.st.launcher(f"""t = next(t for t in app.dock.extra.values() if t.item['app_id'] == 'pth-demo{name}')
r = app.dock.rect(t.index); app.dock._last = ('', 0); (r[0] + r[2] / 2, r[1] + r[3] / 2)""")
        self.p.ptr.click(x, y)
        self.p.ptr.move(stage.W / 2, stage.H / 3)
        time.sleep(1.3)

    def menet(self):
        self.launcher()
        self.demo("A")
        self.demo("B")
        left, right = self.half("left"), self.half("right")
        self.drag("B", stage.W - 2, self.low * 0.5)
        self.check("B jobbra", *self.at("B", right))
        self.st.launcher("L.pth_toplevels.activate_window(next(w for w in app.nav._current_windows() if w['app_id'] == 'pth-demoA'))")
        time.sleep(0.5)
        self.st.sh("sh", os.path.join(self.st.src, "window-size.sh"), "half", "left")
        self.check("A balra az ablakmenüből", *self.at("A", left))
        self.check("B közben a helyén", *self.at("B", right))
        self.p.shot("ketto")
        # lerakás és visszahozás
        self.nav("minimize_active(source='titlebar')")
        self.check("A lekerült", self.win("A")["minimized"])
        self.check("B a helyén, nem nőtt meg", *self.at("B", right))
        self.p.shot("egy-marad")
        self.check("a Kezdőlap látszó fele él", self.st.launcher("app.home_board is None or app.home_board.alive"))
        self.icon("A")
        self.check("A visszajött a felébe", *self.at("A", left))
        self.check("B közben a helyén", *self.at("B", right))
        n = len(self.st.events("live_home"))
        self.icon("B")
        self.check("a látszó B csak előre jön", self.win("B")["active"] and not self.win("A")["minimized"], self.p.wins())
        self.check("kinyíló mozgás nélkül", "act=open" not in " ".join(self.st.events("live_home")[n:]), self.st.events("live_home")[n:])
        self.icon("B")
        self.check("az aktív B ikonja csak őt rakja le", self.win("B")["minimized"] and not self.win("A")["minimized"], self.p.wins())
        self.icon("B")
        self.check("B vissza a felébe", *self.at("B", right))
        # gombok
        self.st.sh("sh", os.path.join(self.st.src, "window-size.sh"), "full")
        time.sleep(1.2)
        self.check("teljes képernyő", self.win("B")["fullscreen"])
        self.st.sh("sh", os.path.join(self.st.src, "window-size.sh"), "full")
        self.check("vissza a felébe", *self.at("B", right))
        self.p.ptr.click(self.p.slot_x(stage.W - self.b, 3), self.bar / 2)
        self.check("▢: félből teljes méret", *self.at("B", self.work))
        self.p.ptr.click(self.p.slot_x(stage.W, 3), self.bar / 2)
        time.sleep(1.2)
        small, size = self.place("B"), self.p.size(self.win("B")["identifier"])
        self.check("▢: onnan a saját kisebb méret", small is not None and stage.W * 0.6 < small[2] - small[0] < stage.W * 0.72, small)
        self.drag("B", stage.W - 2, self.low * 0.5)
        self.drag("B", stage.W * 0.5, self.low * 0.4)
        off = self.p.size(self.win("B")["identifier"])
        self.check("a félről elhúzva a saját mérete", off == size, (off, size))
        self.drag("B", stage.W - 2, self.low * 0.5)
        # a Kezdőlap látszó része
        self.nav("minimize_active(source='titlebar')")
        self.p.ptr.click(stage.W * 0.75, self.low * 0.97)
        time.sleep(0.4)
        self.check("a Kezdőlapra koppintva A ott marad", *self.at("A", left))
        self.icon("B")
        # Appváltó, bezárás, Kezdőlap
        self.st.launcher("app.nav.open_switcher_over_app()")
        time.sleep(1.5)
        self.p.shot("appvalto")
        self.check("két külön kártya", self.st.launcher("app.app_switcher.card_count()") == 2)
        self.st.launcher("app.app_switcher.close()")
        time.sleep(0.8)
        self.nav("close_active(source='titlebar')")
        self.check("B bezárult", self.win("B") is None)
        self.check("A a helyén marad", *self.at("A", left))
        self.demo("B")
        self.drag("B", stage.W - 2, self.low * 0.5)
        self.nav("go_home(reason='home_btn')")
        self.check("a Kezdőlap gomb mindent lerak", self.win("A")["minimized"] and self.win("B")["minimized"], self.p.wins())
        bad = [ln for ln in self.st.log("launcher").splitlines() if any(w in ln for w in ("Traceback", "CRITICAL", "Error"))]
        self.check("nincs hiba a naplóban", not bad and not self.st.events("live_error"), (bad, self.st.events("live_error")))

    def gepeles(self):
        self.st.start_osk()
        ident = self.p.open("chromium")
        for name, x, y, place in (("bal fél", 1, self.low * 0.5, self.half("left")), ("jobb alsó negyed", stage.W - 2, self.low - 8, self.quarter("right", 1)),
                                  ("teljes", stage.W / 2, 1, self.work)):
            at = {"bal fél": (150, self.bar / 2), "jobb alsó negyed": (150, self.bar / 2)}.get(name, (stage.W / 2 + 120, self.low / 2 + self.bar / 2))
            self.p.ptr.drag(at[0] * (stage.W / 1280 if at[0] == 150 else 1), at[1], x, y)
            time.sleep(1.0)
            before, file = self.p.size(ident), name.replace(" ", "-")
            self.p.shot(file + "-elotte")
            x0, y0, x1, _y1 = place
            self.st.touch(int((x0 + x1) / 2), int(y0 + self.bar + (self.low / 2 if name != "jobb alsó negyed" else self.low / 4)))
            time.sleep(0.5)
            self.st.touch(int(x0 + 120 * stage.W / 1280), int(y0 + self.bar + self.field_y()))
            self.check(f"{name}: a billentyűzet feljött", bool(stage.wait_for(self.st.osk_open, 4)))
            time.sleep(1.0)
            up = self.p.size(ident)
            self.check(f"{name}: a saját szélességében, a billentyűzet fölött", up[0] == before[0] and up != before, (before, up))
            self.p.shot(file + "-kozben")
            self.st.sh("wtype", "proba")
            self.st.sh("busctl", "--user", "call", "sm.puri.OSK0", "/sm/puri/OSK0", "sm.puri.OSK0", "SetVisible", "b", "false")
            stage.wait_for(lambda: not self.st.osk_open(), 4)
            time.sleep(0.9)
            self.check(f"{name}: pontosan vissza", self.p.size(ident) == before, (before, self.p.size(ident)))
            self.p.shot(file + "-utana")

    def field_y(self):
        """A próbaoldal mezője a tartalom tetejétől, a Chromium saját sávja alatt."""
        return 162 * stage.H / 720 * self.a.size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("kepek", "menet", "gepeles"))
    ap.add_argument("--src", default=os.path.join(HERE, "..", "src"))
    ap.add_argument("--out", default="out")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0)
    ap.add_argument("--theme", default="light", choices=("light", "dark"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    stage.W, stage.H = (int(v) for v in a.mode.split("x"))
    with stage.Stage(a.src, settings={"display": {"theme": a.theme, "bar_apps": True}}, size=a.size) as st:
        s = Snap(st, a)
        getattr(s, a.what)()
        print("rendben" if not s.p.bad else f"HIBA: {s.p.bad}")
    return min(s.p.bad, 100)


if __name__ == "__main__":
    sys.exit(main())
