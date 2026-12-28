#!/usr/bin/env python3
"""Az alsó sáv mérése a színpadon: idő a kattintástól a gyorspanel és az Appváltó első képkockájáig, memória, folyamatszám.

    python3 tests/probe.py -- python3 tests/bar_latency.py [--src MAPPA] [--rounds N]

A régi (waybar) és a saját sávval is fut, amelyiket a próbált forrás indítja."""
import argparse
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from stage import H, W, Stage  # noqa: E402

HOOK = """
import time as _tm
shown = {}
def _watch(name, win):
    def _map(w):
        clock = w.get_frame_clock()
        def _paint(c):
            c.disconnect(sig[0])
            shown[name] = _tm.monotonic()
        sig = [clock.connect('after-paint', _paint)]
    win.connect('map', _map)
_watch('quick', app.quick_settings.win)
_watch('switcher', app.app_switcher.win)
"""


def spots(st):
    """A két gomb helye: a saját sávnál a közzétett elrendezésből, a waybarnál a számított helyéről."""
    got = st.launcher("getattr(app, 'bar', None) is not None and app.bar.linked and app.bar.layout().zones")
    if got:
        at = {n: (a + b) // 2 for n, a, b in got}
        return {"quick": at["status"], "switcher": at["switcher"]}
    sys.path.insert(0, st.src)
    import design
    find = lambda name: [x for x in range(W) if design.bar_button_at(x, W, 2 / 3, "left") == name]  # noqa: E731
    return {n: (r := find("custom/" + n))[len(r) // 2] for n in ("quick", "switcher")}


def pss(pid):
    with open(f"/proc/{pid}/smaps_rollup", encoding="utf-8") as f:
        return next(int(ln.split()[1]) for ln in f if ln.startswith("Pss:")) / 1024


def bar_procs():
    out = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
        except OSError:
            continue
        if os.path.basename(args[0]) == "waybar" or any(a.endswith(("/waybar_nav.py", "/bar.py")) for a in args[:3]):
            out[int(pid)] = " ".join(args[:4])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(HERE, "../src"))
    ap.add_argument("--rounds", type=int, default=12)
    a = ap.parse_args()
    with Stage(a.src, settings={"display": {"theme": "dark", "nav_align": "left"}}) as st:
        st.start_launcher()
        time.sleep(4)
        st.launcher(HOOK)
        where, times = spots(st), {"quick": [], "switcher": []}

        def click(x):
            st.sh("wlrctl", "pointer", "move", str(-4 * W), str(-4 * H))
            st.sh("wlrctl", "pointer", "move", str(x), str(H - 28))
            time.sleep(0.05)
            t0 = time.monotonic()
            st.sh("wlrctl", "pointer", "click", "left")
            return t0
        for _ in range(a.rounds):
            for name, x in where.items():
                st.launcher("shown.clear()")
                t0 = click(x)
                time.sleep(0.6)
                t1 = st.launcher(f"shown.get({name!r})")
                if t1:
                    times[name].append((t1 - t0) * 1000)
                click(x)
                time.sleep(0.6)
        for name, got in times.items():
            print(f"{name}: n={len(got)} közép={statistics.median(got):.0f} ms, legrosszabb={max(got):.0f} ms" if got else f"{name}: nincs mérés")
        procs = bar_procs()
        print(f"folyamat: {len(procs)}, memória: {sum(pss(p) for p in procs):.1f} MB (Pss)")


if __name__ == "__main__":
    main()
