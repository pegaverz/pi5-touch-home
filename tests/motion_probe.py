"""Az ablakok mozgása képkockánként, valódi appokkal, a színpadon (a próbaindító alatt).

    python3 tests/probe.py -- python3 tests/motion_probe.py --out MAPPA [--theme dark] [--mode 1920x1080] [--size 0.9] APP LÉPÉS…

APP: demo, chromium, webapp, fajlok, szamologep. LÉPÉS: size (a fejléc gombja), toggle (ugyanaz gomb nélkül: a saját fejlécű
appokhoz), triple (háromszor gyorsan), home, min, reopen, close, homemid és closemid (mozgás közepén), up és upback (ujjal
alulról), other (egy másik ablak mögé), stuck (az app nem rajzolja át magát), raise. Minden lépésről egy lap készül a
képkockákkal, és kiírja az első változás idejét; a `meres` lépés felvétel nélkül mér: 12 váltás, késő kockák, nyugalmi terhelés.
A képeken az élő WiFi- és eszköznevek is látszanak: tárolóba nem kerülhetnek."""
import argparse
import json
import os
import signal
import statistics
import sys
import threading
import time

from PIL import Image, ImageDraw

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
app.live_home._button = window_motion.Button(app.live_home.toggle)
app.live_home.rehearse(app.home_board)
"""
DESKTOP = {"demo": "pth-demo", "chromium": "chromium", "fajlok": "org.gnome.Nautilus", "szamologep": "org.gnome.Calculator"}
COLS, CELL = 4, (400, 245)


class Motion:
    def __init__(self, st, app, theme, out):
        self.st, self.app, self.out, self.count = st, app, out, 0
        self.p = window_probe.Probe(st, out)
        st.start_launcher()
        time.sleep(3)
        st.launcher(SETUP)
        self.p.ptr.move(stage.W * 0.7, stage.H * 0.4)
        self.theme = theme
        if app == "demo":
            self.demo("w", "pth-demo", "Próba")
        else:
            self.p.open(app)
        self.ident = self.p.win()["identifier"]
        import live_home
        self.grabber = live_home.Grabber(os.path.join(st.run, st.env["WAYLAND_DISPLAY"]))

    def demo(self, name, app_id, title):
        self.st.spawn(name, [sys.executable, os.path.join(HERE, "wm_demo_win.py"), app_id, title, "linux", self.theme])
        time.sleep(2.5)

    # ---- a gazda mozdulatai
    def button(self):
        """A méretgomb helye a teljes méretű vagy a kis ablakon."""
        bar = self.p.m["bar"]
        if self.p.win(self.ident)["maximized"]:
            return self.p.slot_x(stage.W, 3), bar / 2
        x, y, w, _h = self.st.launcher(f"list(app.live_home._places['{self.ident}'].rect)")
        return self.p.slot_x(x + w, 3), y + bar / 2

    def nav(self, call):
        self.st.launcher(f"app.nav.{call}")

    def size(self):
        self.p.ptr.click(*self.button())

    def toggle(self):
        self.st.launcher("app.live_home.toggle()")

    def triple(self):
        x, y = self.button()
        for _ in range(3):
            self.p.ptr.click(x, y)
            time.sleep(0.09)

    def home(self):
        self.nav("go_home(reason='home_btn')")

    def min(self):
        self.nav("minimize_active(source='titlebar')")

    def close(self):
        self.nav("close_active(source='titlebar')")

    def homemid(self):
        self.size()
        time.sleep(0.16)
        self.home()

    def closemid(self):
        self.size()
        time.sleep(0.16)
        self.close()

    def reopen(self):
        self.st.launcher(f"""w = next(w for w in app.nav._current_windows() if w['identifier'] == '{self.ident}')
show = lambda: L.pth_toplevels.activate_window(w)
app.live_home.open(w, '', show) or show()""")

    def _finger(self, name, x, y):
        self.st.launcher(f"import bar_touch; app.live_home.{name}({x}, {y}, bar_touch.boot_now())")

    def up(self, back=False):
        self._finger("_down", 640, 712)
        time.sleep(0.06)
        ys = [712 - i * (9 if back else 28) for i in range(1, 13)]
        for y in ys + (ys[::-1] if back else []):
            self._finger("_move", 660, y)
            time.sleep(0.012)
        self._finger("_up", 660, 700 if back else ys[-1])

    def upback(self):
        self.up(back=True)

    def stuck(self):
        x, y = self.button()
        self.st.procs["w"].send_signal(signal.SIGSTOP)
        self.p.ptr.click(x, y)
        time.sleep(1.1)
        self.st.procs["w"].send_signal(signal.SIGCONT)

    def other(self):
        self.demo("w2", "pth-demo2", "Másik")
        self.raise_()

    def raise_(self):
        self.p.T.activate_window(self.p.win(self.ident))
        time.sleep(0.5)

    # ---- felvétel
    def _frames(self, fn):
        frames, stop = [], threading.Event()

        def _loop():
            while not stop.is_set():
                t = time.monotonic()
                frames.append((t, *self.grabber.grab(stage.W, stage.H)))
                time.sleep(max(0.0, 0.012 - (time.monotonic() - t)))
        rec = threading.Thread(target=_loop)
        rec.start()
        time.sleep(0.06)
        t0 = time.monotonic()
        fn()
        time.sleep(0.75)
        stop.set()
        rec.join()
        out, last = [], None
        for t, data, w, h, stride, fmt in frames:
            page = data[:(h - self.p.dock) * stride]
            if t >= t0 - 0.02 and page != last:
                last = page
                raw = "RGBX" if fmt.startswith("R8") else "BGRX"
                out.append((round((t - t0) * 1000), Image.frombuffer("RGB", (w, h), data, "raw", raw, stride, 1)))
        return out

    def record(self, step):
        self.count += 1
        frames = self._frames(getattr(self, step))
        pick = frames if len(frames) <= 16 else [frames[round(i * (len(frames) - 1) / 15)] for i in range(16)]
        sheet = Image.new("RGB", (COLS * CELL[0], -(-len(pick) // COLS) * CELL[1]), "#808")
        for i, (t, im) in enumerate(pick):
            small = im.resize((CELL[0] - 4, (CELL[0] - 4) * stage.H // stage.W))
            ImageDraw.Draw(small).text((150, 205), f"{t} ms", fill="red")
            sheet.paste(small, (i % COLS * CELL[0], i // COLS * CELL[1]))
        sheet.save(os.path.join(self.out, f"{self.app}-{self.count:02}-{step}.png"))
        w = self.p.win(self.ident) or {}
        print(f"{self.app}-{self.count:02}-{step:9} kocka={len(frames):3} első={next((t for t, _im in frames[1:]), None)} "
              f"teljes={w.get('maximized')} lerakva={w.get('minimized')} méret={self.p.size(self.ident)}", flush=True)

    # ---- mérés
    def _idle(self):
        def _ticks():
            with open(f"/proc/{self.st.procs['launcher'].pid}/stat", encoding="utf-8") as f:
                return sum(map(int, f.read().rsplit(")", 1)[1].split()[11:13]))
        start = _ticks()
        time.sleep(5)
        return (_ticks() - start) / 5 * 100 / os.sysconf("SC_CLK_TCK")

    def meres(self):
        time.sleep(1.5)
        idle, seen = self._idle(), len(self.st.events("live_home"))
        for _ in range(12):
            (self.toggle if self.app in ("fajlok", "szamologep") else self.size)()
            time.sleep(0.8)
        got = [json.loads(r)["d"] for r in self.st.events("live_home")[seen:]]
        got = [d for d in got if d["act"].startswith("move")]
        print(f"mérés: {len(got)} váltás, első kocka {statistics.median(d['ms'] for d in got if d['ms'])} ms, "
              f"késő kocka váltásonként {[d['late'] for d in got]}, nyugalom {idle:.1f} % -> {self._idle():.1f} %")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(HERE, "..", "src"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--theme", default="light")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0, choices=(0.9, 1.0, 1.2))
    ap.add_argument("app")
    ap.add_argument("steps", nargs="+")
    a = ap.parse_args()
    stage.W, stage.H = (int(v) for v in a.mode.split("x"))
    os.makedirs(a.out, exist_ok=True)
    tiles = [{"type": "app", "desktop_id": f"{d}.desktop", "name": n, "enabled": True} for n, d in DESKTOP.items()]
    with stage.Stage(a.src, settings={"display": {"theme": a.theme, "accent": "bordeaux"}, "tiles": tiles}, size=a.size,
                     env={"XDG_CURRENT_DESKTOP": "labwc:wlroots", "GDK_BACKEND": "wayland"}) as st:
        m = Motion(st, a.app, a.theme, a.out)
        for step in a.steps:
            if step in ("other", "raise", "meres"):
                getattr(m, "raise_" if step == "raise" else step)()
            else:
                m.record(step)
            time.sleep(0.9)


if __name__ == "__main__":
    main()
