"""Az ablakok mozgása képkockánként, valódi appokkal, a színpadon (a próbaindító alatt).

    python3 tests/probe.py -- python3 tests/motion_probe.py --out MAPPA [--theme dark] [--mode 1920x1080] [--size 0.9] APP LÉPÉS…

APP: demo, chromium, webapp, fajlok, szamologep. LÉPÉS: size (a fejléc gombja), toggle (ugyanaz gomb nélkül: a saját fejlécű
appokhoz), triple (háromszor gyorsan), home, min, reopen, close, homemid és closemid (mozgás közepén), up és upback (ujjal
alulról), other (egy másik ablak mögé), stuck (az app nem rajzolja át magát), raise, apps (Appváltó). Osztott nézet: split, split3 (háromszor
gyorsan), r30, r50, r70, swap (az osztó duplakoppintása), unsplit, closepair (az aktív bezárása), diepair (a másik magától
tűnik el), minpair, reopenpair, halfleft, halfright, splithome, splitclose, splitdie, splitback és splitapps
(mozgás közepén). Teljes képernyő: full, unfull,
fullhome. Előtte `other` vagy `with:APP` nyitja a párt. Minden lépésről egy lap készül a
képkockákkal, és kiírja az első változás idejét; a `meres` lépés felvétel nélkül mér: 12 váltás, késő kockák, nyugalmi terhelés.
A képeken az élő WiFi- és eszköznevek is látszanak: tárolóba nem kerülhetnek."""
import argparse
import json
import os
import signal
import statistics
import subprocess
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
app.live_home._button = window_motion.Button(app.live_home.scenes.command)
for _ in app.live_home.rehearse(app.home_board):
    pass
"""
DESKTOP = {"demo": "pth-demo", "chromium": "chromium", "fajlok": "org.gnome.Nautilus", "szamologep": "org.gnome.Calculator"}
COLS, CELL = 4, (400, 245)


class Motion:
    keep = False        # minden kocka külön is

    def __init__(self, st, app, theme, out):
        self.st, self.app, self.out, self.count, self.whole = st, app, out, 0, False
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

    # ---- osztott nézet és teljes képernyő
    def with_(self, app):
        if app == "demo":
            self.demo("w2", "pth-demo2", "Másik")
        else:
            self.p.open(app)
        self.raise_()

    def say(self, line):
        self.st.sh("sh", os.path.join(self.st.src, "window-size.sh"), *line.split())

    def _slot(self, slot):
        w = self.p.win()
        right = stage.W if w["maximized"] or not self._pair() or self._pair()["active_side"] == "right" else self._div()[0]
        return self.p.slot_x(right, slot), self.p.m["bar"] / 2

    def _pair(self):
        got = self.st.launcher("__import__('window_pairs').load_pairs()")
        return got[0] if got else None

    def _div(self):
        return self.st.launcher(f"app.live_home.scenes._layout({self._pair()['ratio']})['div']")

    def split(self):
        x, y = self._slot(4)
        self.p.ptr.click(x, y) if self.app in ("demo", "chromium", "webapp") and self.p.win()["maximized"] else self.say("split")

    def split3(self):
        x, y = self._slot(4)
        for _ in range(3):
            self.p.ptr.click(x, y)
            time.sleep(0.09)

    def _ratio(self, r):
        x, _y, w, h = self._div()
        self.p.ptr.move(x + w / 2, h / 3)
        time.sleep(0.05)
        self.p.ptr.button(1)
        for i in range(1, 9):
            self.p.ptr.move(x + w / 2 + (r * stage.W - x - w / 2) * i / 8, h / 3)
        self.p.ptr.button(0)

    def r30(self):
        self._ratio(0.3)

    def r50(self):
        self._ratio(0.5)

    def r70(self):
        self._ratio(0.7)

    def swap(self):
        x, _y, w, h = self._div()
        for _ in range(2):
            self.p.ptr.click(x + w / 2, h / 3)
            time.sleep(0.06)

    def unsplit(self):
        self.say("size")

    def closepair(self):
        self.close()

    def diepair(self):
        self.st.procs["w2"].kill()

    def minpair(self):
        self.min()

    def reopenpair(self):
        self.nav(f"restore_pair_with_cover('{self._pair()['id']}', source='home')")

    def halfleft(self):
        self.say("half left")

    def halfright(self):
        self.say("half right")

    def splithome(self):
        self.split()
        time.sleep(0.12)
        self.home()

    def splitclose(self):
        self.split()
        time.sleep(0.12)
        self.close()

    def splitdie(self):
        self.split()
        time.sleep(0.12)
        self.diepair()

    def splitback(self):
        self.split()
        time.sleep(0.12)
        self.st.launcher("app.go_back()")

    def apps(self):
        self.st.launcher("app._toggle_app_switcher()")

    def splitapps(self):
        self.split()
        time.sleep(0.12)
        self.apps()

    def full(self):
        self.say("full")

    def unfull(self):
        env = {k: v for k, v in self.st.env.items() if k != "PTH_TEST"}         # azzal a felületnek nem szólna
        subprocess.run([sys.executable, os.path.join(self.st.src, "nav.py"), "edge-top"], env=env, check=True, timeout=10)

    def fullhome(self):
        self.full()
        time.sleep(0.12)
        self.home()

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
            page = data if self.whole else data[:(h - self.p.dock) * stride]
            if t >= t0 - 0.02 and page != last:
                last = page
                raw = "RGBX" if fmt.startswith("R8") else "BGRX"
                out.append((round((t - t0) * 1000), Image.frombuffer("RGB", (w, h), data, "raw", raw, stride, 1)))
        return out

    def record(self, step):
        self.count += 1
        self.whole = "full" in step
        seen = len(self.st.events("live_home"))
        frames = self._frames(getattr(self, step))
        pick = frames if len(frames) <= 16 else [frames[round(i * (len(frames) - 1) / 15)] for i in range(16)]
        sheet = Image.new("RGB", (COLS * CELL[0], -(-len(pick) // COLS) * CELL[1]), "#808")
        for i, (t, im) in enumerate(pick):
            small = im.resize((CELL[0] - 4, (CELL[0] - 4) * stage.H // stage.W))
            ImageDraw.Draw(small).text((150, 205), f"{t} ms", fill="red")
            sheet.paste(small, (i % COLS * CELL[0], i // COLS * CELL[1]))
        sheet.save(os.path.join(self.out, f"{self.app}-{self.count:02}-{step}.png"))
        for i, (t, im) in enumerate(frames if self.keep else ()):
            im.save(os.path.join(self.out, f"{self.app}-{self.count:02}-{step}-{i:02}-{t}ms.png"))
        w = self.p.win(self.ident) or {}
        got = [json.loads(r)["d"] for r in self.st.events("live_home")[seen:]]
        print(f"{self.app}-{self.count:02}-{step:9} kocka={len(frames):3} első={next((t for t, _im in frames[1:]), None)} "
              f"teljes={w.get('maximized')} lerakva={w.get('minimized')} méret={self.p.size(self.ident)} "
              f"{[(d.get('act') or d.get('why') or d.get('err') or d.get('state'), d.get('ms'), d.get('late')) for d in got]}", flush=True)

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
            (self.split if self._pair() else self.toggle if self.app in ("fajlok", "szamologep") else self.size)()
            time.sleep(0.8)
        got = [json.loads(r)["d"] for r in self.st.events("live_home")[seen:]]
        got = [d for d in got if str(d.get("act")).startswith(("move", "split"))]
        print(f"mérés: {len(got)} váltás, első kocka {statistics.median(d['ms'] for d in got if d['ms'])} ms, "
              f"késő kocka váltásonként {[d['late'] for d in got]}, nyugalom {idle:.1f} % -> {self._idle():.1f} %")

    PAIR = ("split", "swap", "ratio 0.7", "ratio 0.5", "size")

    def parmeres(self, rounds=4, wait=1.1):
        """Felvétel nélkül: osztott nézet be, csere, arányok, ki, teljes képernyő oda-vissza."""
        time.sleep(1.5)
        idle, seen = self._idle(), len(self.st.events("live_home"))
        for _ in range(rounds):
            for line in (*self.PAIR, "full", "unfull"):
                self.say(line)
                time.sleep(wait)
        got = {}
        for r in self.st.events("live_home")[seen:]:
            d = json.loads(r)["d"]
            got.setdefault(d.get("act") or d.get("why") or d.get("err"), []).append((d.get("ms"), d.get("late"), d.get("fps")))
        for act, rows in got.items():
            print(f"mérés {act:12} első ms, késő, fps: {rows}")
        print(f"mérés: nyugalom {idle:.1f} % -> {self._idle():.1f} %")

    def _use(self):
        pid = self.st.procs["launcher"].pid
        with open(f"/proc/{pid}/status", encoding="utf-8") as f:
            got = dict(ln.split(":", 1) for ln in f)
        return int(got["VmRSS"].split()[0]) // 1024, int(got["Threads"]), len(os.listdir(f"/proc/{pid}/fd"))

    def szivargas(self):
        """200 váltás: memória (MB), szálak, nyitott fájlok 40 váltásonként."""
        for i in range(40):
            for line in self.PAIR:
                self.say(line)
                time.sleep(0.85)
            if i % 8 == 7 or i == 0:
                print(f"mérés: {5 * (i + 1)} váltás után {self._use()}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(HERE, "..", "src"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--theme", default="light")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0, choices=(0.9, 1.0, 1.2))
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("app")
    ap.add_argument("steps", nargs="+")
    a = ap.parse_args()
    stage.W, stage.H = (int(v) for v in a.mode.split("x"))
    os.makedirs(a.out, exist_ok=True)
    tiles = [{"type": "app", "desktop_id": f"{d}.desktop", "name": n, "enabled": True} for n, d in DESKTOP.items()]
    with stage.Stage(a.src, settings={"display": {"theme": a.theme, "accent": "bordeaux"}, "tiles": tiles}, size=a.size,
                     env={"XDG_CURRENT_DESKTOP": "labwc:wlroots", "GDK_BACKEND": "wayland",
                          # élesben a lefordított árnyalók megmaradnak; az első futás itt is hideg
                          "MESA_SHADER_CACHE_DIR": os.path.join(HERE, "..", "..", "mesa")}) as st:
        Motion.keep = a.keep
        m = Motion(st, a.app, a.theme, a.out)
        try:
            for step in a.steps:
                if step.startswith("with:"):
                    m.with_(step[5:])
                elif step in ("other", "raise", "meres", "parmeres", "szivargas"):
                    getattr(m, "raise_" if step == "raise" else step)()
                else:
                    m.record(step)
                time.sleep(0.9)
        except Exception:
            for name in ("labwc", "launcher"):
                print(f"--- {name}\n" + st.log(name)[-2500:])
            raise


if __name__ == "__main__":
    main()
