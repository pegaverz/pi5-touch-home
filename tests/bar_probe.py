#!/usr/bin/env python3
"""Az alsó sáv próbái a színpadon. Egy futás egy rész, így több is mehet egyszerre:

    python3 tests/probe.py -- python3 tests/bar_probe.py kep|mukodes|huzas|tartalek|szivargas [--size 1280x720 1.0] [--out MAPPA]

kep: a sáv képe minden elrendezésben, témában és kiemelőszínnel (a Kezdőlapot a próba játssza el); a gombok nem érhetnek össze.
mukodes: koppintás minden gombon, app fölött is; teljes képernyő, felbontásváltás; a Kezdőlap leállítása; késő képkockák.
huzas: a gombokról indított húzás nem süt el semmit, a remegő koppintás igen; hosszú nyomás a billentyűzet gombján.
tartalek: háromszori leállás, kézi váltás oda-vissza, régi változat visszaállítása; soha nincs két sáv.
szivargas: 200 téma- és elrendezésváltás."""
import argparse
import json
import os
import shutil
import signal
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "../src")
sys.path[:0] = [HERE, SRC]
import stage  # noqa: E402
from stage import Stage, wait_for  # noqa: E402

import bar_layout  # noqa: E402
import theme  # noqa: E402

ACCENTS = [a[0] for a in theme.ACCENTS]
FULL = {"net": ["wifi_3", False], "bt": True}
LONG = "Nappali · Teraszajtó nyitva, 12 lámpa ég"
fails = []


def check(ok, what):
    print(("  jó    " if ok else "  HIBA  ") + what, flush=True)
    ok or fails.append(what)
    return ok


class FakeHome:
    """A Kezdőlap foglalata a próba kezében: a sáv ide csatlakozik."""

    def __init__(self, st):
        path = os.path.join(st.run, "pi5-touch-home/bar.sock")
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path + ".t")
        self.srv.listen(1)
        os.replace(path + ".t", path)
        self.conn, _ = self.srv.accept()
        self.rx, self.layout, self.got = b"", None, []

    def tell(self, **msg):
        self.conn.sendall(json.dumps(msg).encode() + b"\n")

    def pump(self, seconds):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.conn.settimeout(left)
            try:
                self.rx += self.conn.recv(65536)
            except TimeoutError:
                break
            *lines, self.rx = self.rx.split(b"\n")
            for line in lines:
                msg = json.loads(line)
                self.layout = bar_layout.unpack(msg["layout"]) if "layout" in msg else self.layout
                self.got.append(msg)


def kep(a):
    from PIL import Image
    w, h, size = stage.W, stage.H, a.scale
    with Stage(SRC, settings={"display": {"theme": "dark"}}, size=size) as st:
        home = FakeHome(st)
        bar_h = round(56 * h / 720 * size)
        rows = []

        def shot(**state):
            home.tell(**state)
            home.pump(0.45)
            path = os.path.join(st.run, "s.png")
            st.sh("grim", "-g", f"0,{h - bar_h} {w}x{bar_h}", path)
            rows.append(Image.open(path).convert("RGB"))
            boxes = sorted(home.layout.bubbles.values())
            least = min(q[0] - p[0] - p[2] for p, q in zip(boxes, boxes[1:], strict=False))
            inside = boxes[0][0] >= 0 and boxes[-1][0] + boxes[-1][2] <= w
            wide = min(b - a for _n, a, b in home.layout.zones) / (h / 720 * size)
            check(least >= int(8 * h / 720 * size) and inside and wide >= 56, f"{w}×{h} {size} {state.get('look', {}).get('layout', '')} rés={least} keskenyebb gomb={wide:.0f} dp")
        shut = dict.fromkeys(("switcher", "status", "ha", "apps"), False)
        for th in ("dark", "light"):
            for layout in ("right", "left"):
                for ha in (True, False):
                    look = {"theme": th, "accent": "mono", "layout": layout, "ha": ha, "anim": True}
                    shot(look=look, live=[LONG if layout == "right" else "3 lámpa ég", layout == "left"], open=shut, mute=True, update=True, test=FULL)
        shot(look=look, test={"net": ["net_cable", False]}, mute=False, update=False)
        shot(look=look, test={"net": ["wifi_off", True]}, mute=False, update=False)
        for th in ("dark", "light"):
            for accent in ACCENTS:
                shot(look={"theme": th, "accent": accent, "layout": "right", "ha": True, "anim": True}, live=["3 lámpa ég", False],
                     open=dict.fromkeys(shut, True), mute=True, update=True, test=FULL)
        sheet = Image.new("RGB", (w, len(rows) * (bar_h + 6)), "#808080")
        for i, im in enumerate(rows):
            sheet.paste(im, (0, i * (bar_h + 6)))
        sheet.save(os.path.join(a.out, f"sav-{w}-{size}.png"))


class Hand:
    """Virtuális egér a színpadon (a labwc a fej nélküli módban ujjat nem fogad)."""

    def __init__(self, st):
        self.st = st

    def tap(self, x, y=None):
        st = self.st
        st.sh("wlrctl", "pointer", "move", str(-4 * stage.W), str(-4 * stage.H))
        st.sh("wlrctl", "pointer", "move", str(x), str(stage.H - 28 if y is None else y))
        st.sh("wlrctl", "pointer", "click", "left")


def bars(st):
    """Hány sáv fut: (saját, tartalék)."""
    out = [0, 0]
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
        except OSError:
            continue
        out[0] += len(args) > 1 and args[1].endswith("/bar.py")
        out[1] += os.path.basename(args[0]) == "waybar"
    return tuple(out)


def mukodes(a):
    with Stage(SRC, settings={"display": {"theme": "dark", "bar_layout": "right"}}) as st:
        st.start_ha("--house", "panel")
        st.start_launcher()
        st.start_osk()
        st.start_field()                # egy teljes méretű app
        st.env.pop("PTH_TEST")
        st.launcher("L.os.environ.pop('PTH_TEST'); L.pth_weather.fetch_open_meteo = lambda *a, **k: None; app._start_toplevel_monitor()")
        wait_for(lambda: st.launcher("app.home_panel is not None and app.ha.snapshot['status']") == "connected", 15)
        time.sleep(4)
        hand, at = Hand(st), {n: (p + q) // 2 for n, p, q in st.launcher("app.bar.layout().zones")}
        top = lambda: st.launcher("app.app_in_front()")  # noqa: E731
        state = lambda: st.launcher("[app.app_switcher.is_visible(), app.quick_settings.is_visible(), app.home_panel_open(), 'apps' if app.apps_panel.visible else app.stack.get_visible_child_name()]")  # noqa: E731

        def want(what, *goal, timeout=3):
            check(wait_for(lambda: tuple(state()) == goal, timeout), f"{what}: {state()}")
        check(top(), "az app van elöl")
        empty = sum(st.launcher("app.bar.gaps()")[0]) // 2
        st.launcher("app.bar.send(test={'frames': True})")
        for name, goal in (("status", (False, True, False, "home")), ("ha", (False, False, True, "home")),
                           ("switcher", (True, False, False, "home")),
                           ("apps", (False, False, False, "apps"))):
            hand.tap(at[name])
            want(f"{name} nyit app fölött", *goal)
            time.sleep(0.7)
            hand.tap(at[name])
            want(f"{name} zár", False, False, False, "home")
            time.sleep(0.7)
        check(top(), "az app közben elöl maradt")
        for name in ("status", "ha", "apps"):
            hand.tap(at[name])
            time.sleep(0.8)
            hand.tap(empty)
            want(f"{name}: üres helyre koppintás zárja", False, False, False, "home")
            time.sleep(0.6)
        hand.tap(at["status"])
        time.sleep(0.7)
        hand.tap(at["back"])
        want("Vissza zárja a panelt", False, False, False, "home")
        hand.tap(at["kb"])
        check(wait_for(st.osk_open, 5), "a billentyűzet kinyílik")
        time.sleep(0.8)
        hand.tap(at["kb"])
        check(wait_for(lambda: not st.osk_open(), 5), "a billentyűzet becsukódik")
        time.sleep(0.8)
        # a három panel közt oda-vissza: mindig csak egy van nyitva, és az app a helyén marad
        for name, goal in (("ha", (False, False, True, "home")), ("apps", (False, False, False, "apps")), ("ha", (False, False, True, "home")),
                           ("status", (False, True, False, "home")), ("apps", (False, False, False, "apps"))):
            hand.tap(at[name])
            want(f"váltás: {name}", *goal)
            time.sleep(0.75)
        check(top(), "az app a panelek alatt elöl maradt")
        hand.tap(at["home"])
        want("Kezdőlap gomb a nyitott panelnél", False, False, False, "home")
        check(wait_for(lambda: not top(), 3), "és az app is lekerül")
        st.sh("wlrctl", "toplevel", "focus", "title:" + st.field("st['win'].get_title()"), check=False)
        if check(wait_for(top, 4), "az app újra elöl"):
            time.sleep(0.8)
            hand.tap(at["home"])
            check(wait_for(lambda: not top(), 3), "Kezdőlap gomb app fölött")
        st.launcher("app.bar.send(test={'frames': True})")
        time.sleep(0.3)
        n, late, worst = st.launcher("app.bar.answer.get('frames')") or (0, 0, 0)
        check(n > 60 and late == 0, f"képkocka: {n}, késő: {late}, leghosszabb: {worst:.0f} ms")
        # teljes képernyőn a sáv eltűnik, a kész képe a Kezdőlapnál van; visszatérve ugyanott áll
        st.sh("wlrctl", "toplevel", "focus", "title:" + st.field("st['win'].get_title()"), check=False)
        time.sleep(0.8)
        before = st.field("[st['win'].get_width(), st['win'].get_height()]")
        st.launcher("app.android_splash.fs_transition._cached_dock_tex = None")
        st.field("st['win'].fullscreen()")
        check(wait_for(lambda: st.field("st['win'].get_height()") == stage.H, 3), "teljes képernyőn a sáv helye is az appé")
        check(wait_for(lambda: st.launcher("bool(app.android_splash.fs_transition._cached_dock_tex)"), 3), "a takart sáv képe megjött")
        st.field("st['win'].unfullscreen()")
        check(wait_for(lambda: st.field("[st['win'].get_width(), st['win'].get_height()]") == before, 3), f"vissza a helyére: {before}")
        # a Kezdőlap összeomlik app fölött: a sáv és az ablak a helyén marad
        st.sh("wlrctl", "toplevel", "focus", "title:" + st.field("st['win'].get_title()"), check=False)
        time.sleep(1)
        size, pid = st.field("[st['win'].get_width(), st['win'].get_height()]"), st.bar_pid()
        st.procs["launcher"].send_signal(signal.SIGKILL)
        time.sleep(1.5)
        check(st.bar_pid() == pid and bars(st) == (1, 0), "a sáv túléli a Kezdőlap leállását")
        check(st.field("[st['win'].get_width(), st['win'].get_height()]") == size, f"az ablak mérete nem változott: {size}")
        os.unlink(st.ctl)
        st.start_launcher()
        check(wait_for(lambda: st.launcher("app.bar.linked"), 5), "az újraindult Kezdőlap magától visszakapcsolódik")
        # felbontás- és méretváltás: ugyanaz a folyamat méreteződik át
        pid = st.bar_pid()
        for mode, scale in (("1920x1080", "1.0"), ("1920x1080", "1.2"), ("1280x720", "1.0")):
            st.write("display.json", {"mode": mode, "scale_factor": float(scale)})
            st.sh("wlr-randr", "--output", "HEADLESS-1", "--custom-mode", mode)
            st.sh(sys.executable, os.path.join(st.src, "display.py"), "prepare")
            w, h = map(int, mode.split("x"))
            free = h - int(56 * h / 720 * float(scale) + 0.5)
            check(wait_for(lambda f=free: st.field("st['win'].get_height()") == f, 4) and st.bar_pid() == pid,
                  f"{mode}, {scale}: az app magassága {free}")
        shutil.copy(st.run + "/bar.log", os.path.join(a.out, "mukodes-bar.log"))
        bad = [ln for ln in st.log("bar").splitlines() + st.log("launcher").splitlines() if "Traceback" in ln or "CRITICAL" in ln]
        check(not bad, f"nincs hiba a naplóban: {bad[:3]}")


def huzas(a):
    import toplevels
    from window_probe import Pointer
    with Stage(SRC, settings={"display": {"theme": "dark", "bar_layout": "right"}}) as st:
        home = FakeHome(st)
        home.tell(look={"theme": "dark", "accent": "mono", "layout": "right", "ha": True, "anim": True})
        st.start_osk()
        home.pump(1.5)
        ptr, y = Pointer(toplevels, os.path.join(st.run, st.env["WAYLAND_DISPLAY"])), stage.H - 28
        at = {n: (p + q) // 2 for n, p, q in home.layout.zones}
        taps = lambda: [m["tap"] for m in home.got if "tap" in m]  # noqa: E731
        home.got.clear()
        for x in at.values():
            for y0 in (y, stage.H - 54):
                ptr.drag(x, y0, x + 8, 300, steps=8)
                ptr.drag(x, y0, x + 40, y0, steps=4)
        home.pump(0.4)
        check(not taps() and not st.osk_open(), f"húzás egyetlen gombot sem süt el: {taps()}")
        for x in at.values():
            ptr.drag(x, y, x + 6, y - 6, steps=3)
        home.pump(0.6)
        check(taps() == [n for n in at if n != "kb"], f"remegő koppintásra mind működik: {taps()}")
        check(wait_for(st.osk_open, 5), "a billentyűzet gombja is")
        shape = lambda: st.sh(sys.executable, "-c", f"import sys; sys.path.insert(0, {st.src!r}); import osk_layout; print(osk_layout.variant())").strip()  # noqa: E731
        old = shape()
        ptr.move(at["kb"], y)
        ptr.button(1)
        time.sleep(0.9)
        ptr.button(0)
        check(wait_for(lambda: shape() != old, 4) and wait_for(st.osk_open, 6), f"hosszú nyomás: másik kiosztás, nyitva ({old} → {shape()})")
        time.sleep(1.5)
        check(st.osk_open(), "a felengedés nem zárja be")


def tartalek(a):
    src = os.path.join(os.environ["XDG_RUNTIME_DIR"], "src-copy")
    shutil.copytree(SRC, src)
    shutil.copy(os.path.join(HERE, "../config.sh"), os.path.join(src, "../config.sh"))
    with open(os.path.join(src, "VERSION"), "w", encoding="utf-8") as f:
        f.write("próba 1\n")
    log = os.path.join(os.environ["XDG_RUNTIME_DIR"], "events.log")
    with Stage(src, settings={"display": {"theme": "dark"}}, env={"PTH_EVENTS_LOG": log}) as st:
        st.start_launcher()
        check(wait_for(lambda: st.launcher("app.bar.linked"), 5), "a saját sáv fut")
        for i in range(2):
            pid = st.bar_pid()
            os.kill(pid, signal.SIGKILL)
            check(wait_for(lambda p=pid: st.bar_pid() not in (0, p) and bars(st) == (1, 0), 6), f"{i + 1}. leállás után a saját jön vissza")
            time.sleep(5)
        t0 = time.monotonic()
        for _ in range(3):
            pid = wait_for(st.bar_pid, 5)
            os.kill(pid, signal.SIGKILL)
            wait_for(lambda p=pid: st.bar_pid() != p, 3)
        check(wait_for(lambda: bars(st) == (0, 1), 6), f"három gyors leállás után a waybar indul ({time.monotonic() - t0:.1f} mp)")
        time.sleep(2)
        check(bars(st) == (0, 1), "csak a tartalék fut")
        with open(log, encoding="utf-8") as f:
            check('"fallback"' in f.read(), "a napló rögzíti")
        check(st.launcher("app.bar.fallback()"), "a Kezdőlap is tudja")
        st.launcher("app.bar.switch(False)")
        check(wait_for(lambda: bars(st) == (1, 0), 8), "kézi visszaváltás a sajátra")
        check(wait_for(lambda: st.launcher("app.bar.linked"), 5), "a saját sáv kapcsolódott")
        st.launcher("L.SETTINGS['display']['bar_waybar'] = True; L.pth_settings.save(L.SETTINGS); app.bar.switch(True)")
        check(wait_for(lambda: bars(st) == (0, 1), 8), "kézi váltás a tartalékra")
        time.sleep(1.5)
        st.launcher("L.SETTINGS['display']['bar_waybar'] = False; L.pth_settings.save(L.SETTINGS); app.bar.switch(False)")
        check(wait_for(lambda: bars(st) == (1, 0), 8), "és vissza")
        wait_for(lambda: st.launcher("app.bar.linked"), 5)
        # visszaállítás: a telepített Kezdőlap már nem ismeri a sávot
        with open(os.path.join(src, "launcher.py"), encoding="utf-8") as f:
            text = f.read()
        with open(os.path.join(src, "launcher.py"), "w", encoding="utf-8") as f:
            f.write(text.replace("import bar_link", "import regi_link"))
        st.procs["launcher"].send_signal(signal.SIGKILL)
        check(wait_for(lambda: bars(st) == (0, 1), 12), "régi változat mellett magától a waybar jön")
        log = st.log("bar")
        check("Traceback" not in log, "nincs hiba a naplóban" + log[-400:] * ("Traceback" in log))


def szivargas(a):
    from leak_probe import proc
    with Stage(SRC, settings={"display": {"theme": "dark"}}) as st:
        home, marks = FakeHome(st), []
        for i in range(201):
            home.tell(look={"theme": ("dark", "light")[i % 2], "accent": ACCENTS[i % 5], "layout": ("right", "left")[i // 2 % 2],
                            "ha": i % 3 > 0, "anim": True}, open={"status": i % 2 == 0, "apps": i % 4 == 0},
                      mute=i % 3 == 0, update=i % 5 == 0, live=[f"{i % 40} lámpa ég", False], test={"net": [f"wifi_{i % 4}", False], "bt": i % 2 == 0})
            home.pump(0.2)
            if i in (50, 100, 150, 200):
                home.pump(0.6)
                marks.append(proc(st.bar_pid()))
        print([f"{m['saját']:.2f} MB, fájl {m['fájl']}, szál {m['szál']}" for m in marks])
        grow = (marks[-1]["saját"] - marks[0]["saját"]) * 1024 / 150
        check(grow < 3 and marks[-1]["fájl"] == marks[0]["fájl"], f"növekedés váltásonként: {grow:.2f} kB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=("kep", "mukodes", "huzas", "tartalek", "szivargas"))
    ap.add_argument("--size", nargs=2, default=("1280x720", "1.0"))
    ap.add_argument("--out", default=".")
    a = ap.parse_args()
    stage.W, stage.H = map(int, a.size[0].split("x"))
    a.scale = float(a.size[1])
    os.makedirs(a.out, exist_ok=True)
    globals()[a.part](a)
    print(f"{a.part}: {len(fails)} hiba")
    return bool(fails)


if __name__ == "__main__":
    sys.exit(main())
