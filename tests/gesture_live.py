#!/usr/bin/env python3
"""A mozdulatok az élő gépen, virtuális érintéssel (csak tétlen gépen!): hányból hány jó.

    python3 tests/gesture_live.py haza|appvalto|vissza-bal|vissza-jobb|eger [--app APP_ID] [--n 20]

haza: felhúzás megállás nélkül az app fölött; appvalto: megállással, utána a szélről zárva; vissza-bal, vissza-jobb: a Beállításokból
a Kezdőlapra; eger: a sávról és (Gesztusoknál) a szélekről húzva. Az `--app` ablakának már futnia kell; a végén lerakva marad."""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, "/opt/pi5-touch-home"]
os.environ.setdefault("WAYLAND_DISPLAY", "wayland-0")
RUN = os.path.join(os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "pi5-touch-home")
import toplevels  # noqa: E402
from touch_inject import Touch  # noqa: E402

W, H = 1280, 720


def state():
    with open(os.path.join(RUN, "nav-state.json"), encoding="utf-8") as f:
        return json.load(f)


def win(app):
    return next((w for w in toplevels.list_windows() if w.get("app_id") == app), None)


def shown(app):
    w = win(app)
    return bool(w and not w.get("minimized"))


def wait(fn, secs=2.5):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.05)
    return bool(fn())


def action(name, arg=None):
    subprocess.run(["busctl", "--user", "call", "io.pi5touchhome.Launcher", "/io/pi5touchhome/Launcher", "org.gtk.Actions", "Activate", "sava{sv}",
                    name, *(["1", "s", arg] if arg is not None else ["0"]), "0"], check=False, capture_output=True, timeout=5)


def front(app):
    if app.startswith("waydroid."):
        action("launch-android", app.split(".", 1)[1])
    else:
        subprocess.run(["wlrctl", "toplevel", "focus", f"app_id:{app}"], check=False, timeout=5)
    wait(lambda: shown(app), 5)
    time.sleep(0.9)


def pull(t, x, still=0.0, y1=380, dur=0.22):
    n = 14
    t.down(x, 706)
    for i in range(1, n + 1):
        time.sleep(dur / n)
        t.move(x, 706 + (y1 - 706) * i / n)
    end = time.monotonic() + still
    while time.monotonic() < end:           # az ujj kicsit remeg
        time.sleep(0.03)
        t.move(x + (int(time.monotonic() * 30) % 3 - 1) * 2, y1 + int(time.monotonic() * 20) % 3)
    t.up()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("part")
    ap.add_argument("--app", default="org.gnome.Calculator")
    ap.add_argument("--n", type=int, default=20)
    a = ap.parse_args()
    t, good, bad, ptr = Touch(W, H), 0, [], None
    if a.part == "eger":
        import stage
        stage.W, stage.H = W, H
        from window_probe import Pointer
        ptr = Pointer(toplevels, os.path.join(os.path.dirname(RUN), os.environ["WAYLAND_DISPLAY"]))

    def note(ok, i):
        nonlocal good
        good += bool(ok)
        if not ok:
            bad.append((i, state(), win(a.app) and win(a.app).get("minimized")))
    for i in range(a.n):
        x = 180 + (i * 137) % 900
        if a.part == "haza":
            if not shown(a.app):
                front(a.app)
            pull(t, x)
            ok = wait(lambda: not shown(a.app))
            time.sleep(0.8)
            note(ok and not state()["switcher_open"] and state()["page"] == "home", i)
        elif a.part == "appvalto":
            if not shown(a.app):
                front(a.app)
            pull(t, x, still=0.62)
            ok = wait(lambda: state()["switcher_open"], 1.0)
            time.sleep(0.7)                 # a lisgd ennyi idő alatt biztosan szólt
            ok = ok and state()["switcher_open"] and shown(a.app)
            t.swipe(*((4, 300, 200, 305) if i % 2 else (W - 4, 300, W - 200, 305)), dur=0.15)
            note(ok and wait(lambda: not state()["switcher_open"]) and shown(a.app), i)
            time.sleep(0.4)
        elif a.part in ("vissza-bal", "vissza-jobb"):
            action("open-settings", "megjelenes")
            wait(lambda: state()["page"] == "settings")
            time.sleep(0.45)
            t.swipe(*((4, 300, 220, 305) if a.part == "vissza-bal" else (W - 4, 300, W - 220, 305)), dur=0.15)
            note(wait(lambda: state()["page"] == "home"), i)
            time.sleep(0.35)
        elif a.part == "eger":
            if not shown(a.app):
                front(a.app)
            hold = i % 2
            ptr.move(x, 692)
            ptr.button(1)
            for k in range(1, 15):
                ptr.move(x, 692 - 300 * k / 14)
            time.sleep(0.6 if hold else 0.0)
            ptr.button(0)
            if hold:
                ok = wait(lambda: state()["switcher_open"], 1.0) and shown(a.app)
                time.sleep(0.5)
                left = i % 4 == 1           # és egérrel vissza, a szélről
                ptr.drag(*((0, 300, 300, 305) if left else (W - 1, 300, W - 300, 305)), steps=10)
                ok = ok and wait(lambda: not state()["switcher_open"]) and shown(a.app)
            else:
                ok = wait(lambda: not shown(a.app)) and not state()["switcher_open"]
            note(ok, i)
            time.sleep(0.7)
    t.close()
    print(f"{a.part} {a.app}: {good}/{a.n}", *bad, sep="\n  " if bad else " ")
    return good != a.n


if __name__ == "__main__":
    sys.exit(main())
