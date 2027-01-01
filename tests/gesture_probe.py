#!/usr/bin/env python3
"""Felhúzás és megállás, Gombok és Gesztusok, a színpadon (a próbaindító alatt); egy futás egy rész, így több is mehet egyszerre.

    python3 tests/probe.py -- python3 tests/gesture_probe.py RÉSZ --out MAPPA [--mode 1920x1080] [--size 1.2] [--theme light] [--n 3]

RÉSZ: mozgas (megállás teljes méretű, kis, félre tett, teljes képernyős és Android-ablakból, lelassítva, képenként), dontes (megállás,
visszahúzás, túl alacsony, sima felhúzás, mégse, a Kezdőlapról, tiltások, élő kép nélkül), meres (idő az első képkockáig, késő képkockák),
modok (Gombok és Gesztusok váltása, `--home`: az appok a Kezdőlapon; beállítás, üzenet, a billentyűzet gombja), eger (húzás a sávról és a szélekről),
billentyuzet (megállás nyitott billentyűzettel).
Az ujjat az érintésolvasó helyett a próba mondja; az appok próbaablakok (a `Run` a dock_probe.py-ból)."""
import argparse
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dock_probe  # noqa: E402
import stage  # noqa: E402
from dock_probe import app_id, check, fails, tiles  # noqa: E402
from net_probe import sheet  # noqa: E402
from stage import wait_for  # noqa: E402

DROID = "hu.proba.video"
FINGER = """
import live_home as LH, switcher_flight as SF, bar_touch as BT
class Finger:
    '''Az érintésolvasó üzenetei: `path`: [(várakozás ms, x, y)], az utolsó után `up` ms múlva felemel.'''
    def go(self, path, up, mouse=False):
        self.busy, (x, y) = True, path[0][1:]
        live = app.live_home
        live._down(x, y, BT.boot_now(), **({'mouse': True} if mouse else {}))
        def step(i):
            if i < len(path):
                _w, x, y = path[i]
                live._move(x, y, BT.boot_now())
                GLib.timeout_add(path[i + 1][0] if i + 1 < len(path) else up, step, i + 1)
            else:
                live._up(*path[-1][1:], BT.boot_now())
                self.busy = False
            return False
        GLib.timeout_add(path[1][0], step, 1)
finger = Finger()
app.app_switcher._build()           # a színpad indulásakor még sima ablakként épült
"""


class Run(dock_probe.Run):
    def live(self):
        super().live()
        self.ui(FINGER)

    def pull(self, x0=640, y0=700, x1=640, y1=430, ms=220, still=700, extra=(), wait=True, mouse=False):
        """Felhúzás `ms` alatt, a végén `still` ideig áll."""
        n = max(3, ms // 16)
        path = [(0, x0, y0)] + [(16, x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n + 1)] + list(extra)
        self.ui(f"finger.go({path!r}, {still}, mouse={mouse})")
        if wait:
            wait_for(lambda: not self.ui("finger.busy"), 5 + still / 1000)

    def switcher(self):
        return self.ui("app.app_switcher.is_visible()")

    def close_switcher(self):
        self.ui("app.app_switcher.close()")
        wait_for(lambda: not self.ui("app.app_switcher.win.get_visible()"), 3)
        time.sleep(0.3)

    def spawn(self, i, kind="linux", size=(), ident=None, full=False):
        aid = ident or app_id(i)
        self.st.spawn(f"app{i}", [sys.executable, f"{HERE}/wm_demo_win.py", aid, dock_probe.NAMES[i], kind, ("light", "dark")[i % 2],
                                  *map(str, size)])
        wait_for(lambda: self.front() == aid, 8)
        if not size:
            self.st.sh("wlrctl", "toplevel", "maximize", f"app_id:{aid}", check=False)
        if full:
            self.st.sh("wlrctl", "toplevel", "fullscreen", f"app_id:{aid}", check=False)
        time.sleep(1.0)


def slow(r, secs):
    r.ui(f"SF.FLY_S = {secs}; SF.pth_design.MOTION['switcher_fly'] = {round(secs * 1000)}; app._recolor(); "
         f"L.pth_ds.load_css() if hasattr(L.pth_ds, 'load_css') else None")


def mozgas(r):
    r.live()
    slow(r, 1.8)
    for i in range(1, r.a.n):
        r.spawn(i)

    def film(name, **kw):
        r.pull(wait=False, **kw)
        time.sleep(0.35)
        made, t0 = [], time.monotonic()
        while time.monotonic() - t0 < 2.6:
            p = f"{r.a.out}/{r.tag}-{r.a.n}-{name}{len(made):02}.png"
            r.st.sh("grim", p)
            made.append((f"{name} {round((time.monotonic() - t0) * 1000)}", p))
            time.sleep(0.05)
        pick = made if len(made) <= 12 else [made[round(i * (len(made) - 1) / 11)] for i in range(12)]
        sheet(pick, f"{r.a.out}/{r.tag}-{r.a.n}-megallas-{name}.png", cols=4, width=480)
        for _n, p in made:
            os.unlink(p)
        check(r.switcher(), f"{name}: az Appváltó kint van")
        got = r.events("switcher")
        check(got and got[-1]["found"], f"{name}: a kép a kártyájába ment: {got[-1:]}")
        r.close_switcher()
    r.spawn(0)
    film("teljes")
    r.ui("app.live_home.scenes.command('full')")
    wait_for(lambda: any(w.get("fullscreen") for w in r.T.list_windows()), 4)
    time.sleep(1.2)
    film("teljes-kepernyo")
    check(any(w.get("fullscreen") for w in r.T.list_windows()), "az app teljes képernyős maradt")
    r.ui("app.live_home.scenes.command('unfull')")
    time.sleep(1.5)
    if r.a.n > 1:
        r.ui("app.live_home.scenes.command('half left')")
        time.sleep(1.5)
        film("felre")
    r.spawn(9, size=(620, 420))
    film("kis")
    r.ui(f"L.pth_android.get_runtime_state = lambda *a: {{'package': {DROID!r}, 'open_packages': [{DROID!r}]}}")
    r.spawn(10, "android", ident=f"waydroid.{DROID}")
    film("android")


def dontes(r):
    r.live()
    # a Kezdőlapon
    r.pull(still=600)
    check(wait_for(r.switcher, 2), "Kezdőlap, megállás: Appváltó")
    r.shot("kezdolaprol", 0.6)
    r.close_switcher()
    r.spawn(1)
    r.spawn(0)
    front = r.front()
    home = lambda: wait_for(lambda: r.front() is None, 3)  # noqa: E731

    def back():
        r.tap("app0")
        wait_for(lambda: r.front() == front, 4)
        time.sleep(1)
    r.pull(still=20)
    check(home() and not r.switcher(), "megállás nélkül: Kezdőlap")
    time.sleep(0.6)
    back()
    r.pull(ms=2600, y1=200, still=20)
    check(home() and not r.switcher(), "lassú, folyamatos húzás: Kezdőlap")
    time.sleep(0.6)
    back()
    r.pull(still=600)
    check(wait_for(r.switcher, 2) and r.front() == front, "megállás: Appváltó, az app a helyén")
    time.sleep(0.8)
    r.shot("appvalto", 0.1)
    r.ptr.click(stage.W / 2, stage.H * 0.86)
    check(wait_for(lambda: not r.switcher(), 2) and r.front() == front, "mellé koppintva az app folytatódik")
    time.sleep(0.6)
    r.pull(still=30, extra=[(16, 640 + dx, 430 + dy) for dx, dy in [(5, 0), (-4, 5), (3, -4), (0, 4)] * 8])
    check(wait_for(r.switcher, 2), "remegő ujj: Appváltó")
    r.close_switcher()
    r.pull(still=20, extra=[(16, 640, 430 + 270 * i / 12) for i in range(1, 13)])
    time.sleep(0.6)
    check(not r.switcher() and r.front() == front, "visszahúzva: az app a helyén")
    r.pull(y1=650, still=700)
    time.sleep(0.5)
    check(not r.switcher() and r.front() == front, "túl alacsonyan megállva: semmi")
    r.pull(still=20, extra=[(16, 640, 430)] + [(450, 640, 430)] + [(16, 640 + 20 * i, 430 - 10 * i) for i in range(20)])
    time.sleep(0.8)
    check(r.switcher() and r.front() == front, "az Appváltó után ugyanaz az ujj már semmit nem tesz")
    r.close_switcher()
    # ugyanebből a mozdulatból jövő parancs
    said = r.ui("[BT.gesture_spent(app.live_home._spent[0] + 0.1), BT.gesture_spent(app.live_home._spent[1] + 0.05)]")
    check(said == [True, False], f"a lisgd utólagos kérése elvész, a későbbi nem: {said}")
    for name, on, off in (("Összes app", "app.apps_panel.open()", "app.apps_panel.close()"),
                          ("Gyorsbeállítások", "app._open_quick_settings()", "app.quick_settings.close()")):
        r.ui(on)
        time.sleep(0.6)
        r.pull(still=600)
        check(not r.switcher(), f"nyitott panelnél ({name}) nincs Appváltó")
        r.ui(off)
        time.sleep(0.6)
    r.ui("L.SETTINGS['display']['animations'] = False; app.app_switcher.set_animations(False)")
    r.pull(still=600)
    check(wait_for(r.switcher, 2) and r.front() == front, "kikapcsolt animációval is Appváltó")
    r.shot("mozgas-nelkul", 0.4)
    r.close_switcher()
    r.ui("L.SETTINGS['display']['animations'] = True")
    r.pull(still=600)
    wait_for(r.switcher, 2)
    r.ui("app.nav.go_home(reason='proba')")
    check(home() and not r.switcher(), "a mozgás közben kért Kezdőlap")
    time.sleep(1)
    check(r.ui("[app.live_home.state, app.app_switcher.flight is None, app.live_home.win.get_visible()]") == ["idle", True, False], "nem maradt réteg")
    r.shot("vegul", 0.2)
    sheet(r.made, f"{r.a.out}/{r.tag}-dontes.png", cols=2, width=800)


def meres(r):
    r.live()
    for i in range(1, r.a.n):
        r.spawn(i)
    r.spawn(0)
    from leak_probe import proc
    marks = []
    for i in range(18):
        r.pull(still=450)
        wait_for(r.switcher, 2)
        time.sleep(0.8)
        r.close_switcher()
        if i in (5, 11, 17):
            marks.append(proc(r.st.procs["launcher"].pid)["saját"])
    check(marks[-1] - marks[0] < 6, f"a felület memóriája 6, 12 és 18 mozgás után: {[round(m, 1) for m in marks]} MB")
    got = r.events("switcher")
    ms = [d["ms"] for d in got if d.get("ms") is not None]
    check(len(got) == 18 and all(d["found"] for d in got), f"{len(got)} mozgás; a megállástól az első képkockáig közép {statistics.median(ms)} ms, "
          f"leghosszabb {max(ms)} ms, késő képkocka {[d['late'] for d in got]}")


def modok(r):
    """Gombok és Gesztusok közti váltás lelassítva, a négy párosítás, a beállítás lapja, a billentyűzet gombja."""
    from PIL import Image
    r.live()
    r.spawn(1)
    r.spawn(0)
    strip = f"0,{stage.H - r.bar_h} {stage.W}x{r.bar_h}"
    rows = []

    def film(step, secs=2.4, every=0.12):
        step()
        end = time.monotonic() + secs
        while time.monotonic() < end:
            im = Image.open(r.shot("f", 0, strip)).convert("RGB")
            if not rows or im.tobytes() != rows[-1].tobytes():
                rows.append(im)
            time.sleep(every)
        rows.append(Image.new("RGB", (stage.W, 6), "#c03030"))

    def mode(key):
        r.ui(f"app.settings_frame._nav_mode_set({key!r})")
    r.ui("app.bar.send(test={'open_ms': 1800})")
    centre = "(lambda b: round(b[0] + b[2] / 2))(app.bar.layout().bubbles.get('apps') or app.bar.layout().bubbles['dock'])"
    was = r.ui(centre)
    film(lambda: mode("gestures"))
    names = r.ui("[z[0] for z in app.bar.layout().zones]")
    check(not {"back", "home", "switcher"} & set(names) and "kb" in names, f"gombok nélkül: {names}")
    if r.a.home:
        check(abs(r.ui(centre) - stage.W / 2) <= 1, f"a logó középen: {was} → {r.ui(centre)}")
    film(lambda: mode("buttons"))
    check("home" in r.ui("[z[0] for z in app.bar.layout().zones]"), "a gombok visszajöttek")
    film(lambda: r.ui("app.bar.send(test={'open_ms': 280}); app.settings_frame._nav_mode_set('gestures')"), 0.6)
    film(lambda: r.ui(f"app.settings_frame._bar_apps_set({r.a.home})"), 1.2, 0.3)          # a másik kapcsoló ebben a módban
    check(r.ui("app.dock.on") == r.a.home, "az appok helye Gesztusoknál is azonnal vált")
    film(lambda: r.ui(f"app.settings_frame._bar_apps_set({not r.a.home})"), 1.2, 0.3)
    r.st.start_osk()
    time.sleep(0.5)
    film(lambda: r.tap("kb"), 1.6, 0.2)
    check(r.st.osk_open(), "a billentyűzet kint van")
    film(lambda: r.tap("kb"), 1.2, 0.2)
    keep = rows if len(rows) <= 40 else [rows[round(i * (len(rows) - 1) / 39)] for i in range(40)]
    out = Image.new("RGB", (stage.W, sum(im.height + 3 for im in keep)), "#808080")
    y = 0
    for im in keep:
        out.paste(im, (0, y))
        y += im.height + 3
    out.save(f"{r.a.out}/{r.tag}-modok-{'kezdolap' if r.a.home else 'sav'}.png")
    r.made.clear()
    # a mozgás célja: a sáv ikonja, vagy a Kezdőlap csempéje
    r.ui("goals = []; _fly = app.live_home._fly; app.live_home._fly = lambda: (_fly(), goals.append(app.live_home._target))[0]")
    r.pull(still=20)
    wait_for(lambda: r.front() is None, 3)
    time.sleep(0.6)
    goal = r.ui("[round(goals[-1][i] + goals[-1][i + 2] / 2) for i in (0, 1)]")
    icon = r.ui("[round(v) for v in app.dock.rect(0)]") if not r.a.home else r.ui(
        "(lambda b: [round(b.get_x()), round(b.get_y()), round(b.get_width()), round(b.get_height())])(app.dock_buttons[0]._stand.compute_bounds(app.home_page)[1])")
    check(abs(goal[0] - icon[0] - icon[2] / 2) <= 2 and abs(goal[1] - icon[1] - icon[3] / 2) <= 2, f"a kép a saját ikonjába repül: {goal}, {icon}")
    r.shot("kezdolap", 0.3)
    r.ui("app.open_settings('megjelenes')")
    time.sleep(0.7)
    scroll = "(lambda f: f(f, app.settings_frame.nav_choice.widget))(lambda f, w: w if isinstance(w, L.Gtk.ScrolledWindow) else f(f, w.get_parent()))"
    see = f"(lambda s: s.get_vadjustment().set_value(app.settings_frame.nav_choice.widget.compute_bounds(s.get_child())[1].get_y() - 80))({scroll})"
    r.ui(see)
    r.shot("beallitas", 0.5)
    r.ui("L.SETTINGS['display'].pop('nav_told'); app.settings_frame._nav_mode_set('buttons'); app.settings_frame._nav_mode_set('gestures')")
    r.shot("uzenet", 0.5)
    r.ui("L.os.environ['PTH_TEST_TOUCH'] = '0'; app.nav_mode._seat_changed()")
    check("home" in wait_for(lambda: [n for n in r.ui("[z[0] for z in app.bar.layout().zones]") if n == "home"], 2), "érintőképernyő nélkül visszajönnek a gombok")
    r.shot("nincs-erinto", 0.5)
    r.ui("L.os.environ['PTH_TEST_TOUCH'] = '1'; app.nav_mode._seat_changed()")
    check(wait_for(lambda: "home" not in r.ui("[z[0] for z in app.bar.layout().zones]"), 2), "és újra a Gesztusok")
    sheet(r.made, f"{r.a.out}/{r.tag}-beallitas-{'kezdolap' if r.a.home else 'sav'}.png", cols=2, width=900)


def eger(r):
    """Valódi (virtuális) egérrel: a sávról felhúzva Kezdőlap, megállva Appváltó; a szélekről Vissza."""
    r.live()
    r.spawn(1)
    r.spawn(0)
    front = r.front()
    x = r.at("status") - 200

    def drag(x0, y0, x1, y1, still):
        r.ptr.move(x0, y0)
        r.ptr.button(1)
        for i in range(1, 15):
            r.ptr.move(x0 + (x1 - x0) * i / 14, y0 + (y1 - y0) * i / 14)
        time.sleep(still)
        r.ptr.button(0)
    r.ptr.click(r.at("app0"), r.y)
    check(wait_for(lambda: r.front() is None, 3), "a kattintás ugyanaz: az elöl lévő app lekerül")
    time.sleep(0.8)
    r.ptr.click(r.at("app0"), r.y)
    wait_for(lambda: r.front() == front, 3)
    time.sleep(1)
    n = 5
    good = 0
    for _ in range(n):
        drag(x, r.y, x, stage.H * 0.5, 0.0)
        good += bool(wait_for(lambda: r.front() is None, 2)) and not r.switcher()
        time.sleep(0.6)
        r.ptr.click(r.at("app0"), r.y)
        wait_for(lambda: r.front() == front, 3)
        time.sleep(0.7)
    check(good == n, f"felhúzás a sávról: Kezdőlap {good}/{n}")
    check(len(r.events("home")) >= n, "élő képpel")
    good = 0
    for _ in range(n):
        drag(x, r.y, x, stage.H * 0.5, 0.6)
        good += bool(wait_for(r.switcher, 1)) and r.front() == front
        time.sleep(0.5)
        r.close_switcher()
    check(good == n, f"megállva: Appváltó {good}/{n}")
    # a szélek csak Gesztusoknál élnek
    r.ui("backs = []; L.pth_fullscreen_edge.pth_nav.go_back = lambda **kw: backs.append(kw)")
    r.ui("app.fullscreen_edge = app.fullscreen_edge or L.pth_fullscreen_edge.FullscreenEdgeWatch(app)")
    r.ui("app.fullscreen_edge._supported or app.fullscreen_edge._build()")
    for mode, want in (("buttons", 0), ("gestures", 2)):
        r.ui(f"app.nav_mode.choose({mode!r}); backs.clear()")
        time.sleep(0.7)
        drag(0, 300, 300, 310, 0.0)
        drag(stage.W - 1, 300, stage.W - 300, 290, 0.0)
        drag(0, 300, 20, 600, 0.0)
        time.sleep(0.3)
        got = r.ui("backs")
        check(len(got) == want, f"{mode}: a két szélről egérrel {got}")
    r.ui("app.quick_settings.toggle()")
    time.sleep(0.9)
    r.ui("backs.clear()")
    drag(0, 300, 300, 310, 0.0)
    time.sleep(0.3)
    check(len(r.ui("backs")) == 1, "nyitott panel fölött is él")
    r.ui("app.quick_settings.close()")


def billentyuzet(r):
    """Nyitott saját billentyűzettel: előbb becsukódik, a kártyán a fölötte lévő rész van."""
    r.live()
    r.spawn(1)
    r.st.start_osk()
    r.st.start_field()
    time.sleep(1)
    r.tap("kb")
    check(wait_for(r.st.osk_open, 4), "a billentyűzet kint van")
    time.sleep(1)
    r.shot("elotte", 0.1)
    r.pull(still=30, extra=[(16, 640, 430), (320, 640, 430)], wait=False)
    for i in range(5):
        r.shot(f"kozben{i}", 0.17)
    check(wait_for(r.switcher, 2), "Appváltó")
    check(wait_for(lambda: not r.st.osk_open(), 2), "a billentyűzet becsukódott")
    r.shot("vegul", 1.3)
    check(r.events("switcher")[-1]["found"], "a kép a kártyájába ment")
    r.close_switcher()
    r.shot("utana", 0.3)
    sheet(r.made, f"{r.a.out}/{r.tag}-billentyuzet.png", cols=4, width=480)


def main():
    parts = {f.__name__: f for f in (mozgas, dontes, meres, modok, eger, billentyuzet)}
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=parts)
    ap.add_argument("--src", default=f"{HERE}/../src")
    ap.add_argument("--out", default=".")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0)
    ap.add_argument("--theme", default="dark")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--home", action="store_true", help="az appok a Kezdőlapon, nem a sávon")
    ap.add_argument("--nav", default="buttons")
    ap.add_argument("--settle", type=float, default=4)
    a = ap.parse_args()
    a.tiles = tiles(6)
    os.makedirs(a.out, exist_ok=True)
    stage.W, stage.H = map(int, a.mode.split("x"))
    display = {"theme": a.theme, "accent": "mono", "bar_layout": "right", "bar_apps": not a.home, "nav_mode": a.nav}
    with stage.Stage(a.src, settings={"display": display, "tiles": a.tiles}, size=a.size,
                     env={"PTH_DEMO_NO_ICON_NET": "1", "PTH_DEMO_APPS_N": "20", "PTH_TEST_TOUCH": "1"}) as st:
        try:
            parts[a.part](Run(st, a))
        finally:
            for name in ("launcher", "bar"):
                bad = [ln for ln in st.log(name).splitlines() if any(w in ln for w in ("Traceback", "CRITICAL", "Gtk-WARNING", "Error"))]
                if not check(not bad, f"{name} naplója: {bad[:6] or 'tiszta'}"):
                    print(st.log(name)[-3500:])
    print(f"{a.part}: {len(fails)} hiba")
    return bool(fails)


if __name__ == "__main__":
    sys.exit(main())
