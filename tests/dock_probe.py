#!/usr/bin/env python3
"""Appok az alsó sávon, a színpadon (a próbaindító alatt); egy futás egy rész, így több is mehet egyszerre.

    python3 tests/probe.py -- python3 tests/dock_probe.py RÉSZ --out MAPPA [--mode 1920x1080] [--size 1.2] [--theme dark]

RÉSZ: kep (1, 6, 9 és 12 app minden elrendezésben), kezdolap (ki- és bekapcsolva, rendezés közben), utak (koppintás, lerakás, váltás,
panelek, félre tett ablakok, hosszú nyomás, húzás), leallas (a Kezdőlap újraindul, a tartalék sáv jön és megy), mozgas (lerakás,
újranyitás, app fölött is, lelassítva, képenként), nyilas (a közös buborék nyílása és záródása, félúton megfordítva is, app fel- és
levétele, lelassítva), kiemelve (nyitott panel mind az öt kiemelőszínnel, induló app), meres (idő az első képkockáig, késő képkockák, nyugalom, memória),
kapcsolas (200 ki- és bekapcsolás), kikapcsolva (a Kezdőlap képe; `--src` a régi változattal is). Az appok próbaablakok."""
import argparse
import json
import os
import signal
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stage  # noqa: E402
from net_probe import sheet  # noqa: E402
from stage import wait_for  # noqa: E402

NAMES = ["Naptár", "Térkép", "Zene", "Jegyzet", "Rádió", "Időjárás", "Hírek", "Böngésző", "Recept", "Kamra", "Posta", "Játék"]
BUILTIN = ["calendar", "maps", "yt_music", "notes", "radio", "weather", "news", "browser"]
LONG = "Nappali · Teraszajtó nyitva, 12 lámpa ég"
SETUP = """
import os, window_motion
L.pth_weather.fetch_open_meteo = lambda *a, **k: None
os.environ.pop('PTH_TEST', None)
app._start_toplevel_monitor(); app._watch_osk_dbus()
if app.live_home.win is None: app.live_home._build()
app.live_home._button = window_motion.Button(app.live_home.scenes.command)
for _ in app.live_home.rehearse(app.home_board): pass
"""
fails = []


def check(ok, what):
    print(("  jó    " if ok else "  HIBA  ") + what, flush=True)
    ok or fails.append(what)
    return ok


def app_id(i):
    return f"pth-proba-{chr(97 + i)}"


def tiles(n):
    """Beépített és „nincs saját ikonja” csempék vegyesen; mind egy-egy próbaablakot indít."""
    out = []
    for i in range(n):
        t = {"id": f"t{i}", "name": NAMES[i], "subtitle": "Próba", "type": "app", "desktop_id": app_id(i) + ".desktop", "enabled": True}
        if i < len(BUILTIN):
            t["icon"] = "builtin:" + BUILTIN[i]
        out.append(t)
    return out


class Run:
    def __init__(self, st, a):
        self.st, self.a, self.made = st, a, []
        self.tag = f"{a.mode}-{round(a.size * 100)}-{a.theme}"
        self.k = stage.H / 720 * a.size
        self.bar_h = int(56 * self.k + 0.5)
        self.y = stage.H - round(28 * self.k)
        d = os.path.join(st.home, ".local/share/applications")
        os.makedirs(d)
        for i in range(12):
            with open(f"{d}/{app_id(i)}.desktop", "w", encoding="utf-8") as f:
                f.write(f"[Desktop Entry]\nType=Application\nName={NAMES[i]}\nExec={sys.executable} {HERE}/wm_demo_win.py {app_id(i)} "
                        f"{NAMES[i]} linux {('light', 'dark')[i % 2]}\n")
        st.start_launcher()
        os.environ.update(WAYLAND_DISPLAY=st.env["WAYLAND_DISPLAY"], HOME=st.home)
        sys.path.insert(0, st.src)
        import toplevels
        from window_probe import Pointer
        self.T, self.ptr = toplevels, Pointer(toplevels, os.path.join(st.run, st.env["WAYLAND_DISPLAY"]))
        self.ptr.move(stage.W / 2, 5)
        wait_for(lambda: self.ui("app.bar.linked"), 5)
        time.sleep(a.settle)

    def ui(self, src):
        return self.st.launcher(src)

    def live(self):
        self.ui(SETUP)
        time.sleep(1)

    def at(self, name):
        return self.ui(f"next(((a + b) // 2 for n, a, b in app.bar.layout().zones if n == {name!r}), None)")

    def tap(self, name):
        self.ptr.click(self.at(name), self.y)

    def shot(self, name, wait=0.45, box=None):
        time.sleep(wait)
        path = f"{self.a.out}/{self.tag}-{name}.png"
        self.st.sh("grim", *(["-g", box] if box else []), path)
        self.made.append((name, path))
        return path

    def front(self):
        got = self.T.front_window(self.T.list_windows())[0]
        return got["app_id"] if got else None

    def wins(self):
        return {w["app_id"]: bool(w.get("minimized")) for w in self.T.list_windows() if str(w.get("app_id")).startswith("pth-proba")}

    def run_state(self):
        return self.ui("app.bar.state.get('run')")

    def open(self, i):
        """Elindítja és teljes méretre teszi."""
        self.tap(f"app{i}")
        ok = wait_for(lambda: self.front() == app_id(i), 10)
        self.st.sh("wlrctl", "toplevel", "maximize", f"app_id:{app_id(i)}", check=False)
        time.sleep(1.2)
        return ok

    def events(self, *acts):
        rows = [json.loads(r)["d"] for r in self.st.events("live_home")]
        return [d for d in rows if d.get("act") in acts]


# ------------------------------------------------------------------ képek
def kep(r):
    from PIL import Image
    rows = []
    for theme in ("dark", "light"):
        r.ui(f"L.SETTINGS['display']['theme'] = {theme!r}; app._recolor()")
        for layout in ("right", "left"):
            for ha in (True, False):
                r.ui(f"app.bar.tell(look=dict(app.bar.state['look'], layout={layout!r}, ha={ha}), live=[{LONG!r}, False], mute=True, update=True); "
                     "app.bar.send(test={'net': ['wifi_3', False], 'bt': True})")
                for n in (1, 3, 6, 12):
                    r.ui(f"L.SETTINGS['tiles'] = {tiles(n)!r}; app.reload_tiles(); app.bar.tell(run={[2, 1, 0, 1, *[0] * 8][:n]!r})")
                    path = r.shot("s", 0.5, f"0,{stage.H - r.bar_h} {stage.W}x{r.bar_h}")
                    rows.append(Image.open(path).convert("RGB"))
                    lay = r.ui("[list(app.bar.layout().bubbles.values()), app.bar.layout().icons, app.bar.layout().zones]")
                    boxes = sorted(lay[0])
                    least = min(q[0] - p[0] - p[2] for p, q in zip(boxes, boxes[1:], strict=False))
                    cell = min((b - a for name, a, b in lay[2] if name[3:].isdigit()), default=0) / r.k
                    inside = boxes[0][0] >= 0 and boxes[-1][0] + boxes[-1][2] <= stage.W
                    if not (least >= int(8 * r.k) and inside and cell >= 45 and lay[1]):
                        check(False, f"{theme} {layout} Otthon={ha} app={n}: rés {least}, hely {cell:.0f} dp, kifért {lay[1]}")
                    elif n == 12 and theme == "dark":
                        print(f"  {layout} Otthon={ha}: 12-ből {lay[1]} fér ki, egy hely {cell:.0f} dp")
    out = Image.new("RGB", (stage.W, len(rows) * (r.bar_h + 6)), "#808080")
    for i, im in enumerate(rows):
        out.paste(im, (0, i * (r.bar_h + 6)))
    out.save(f"{r.a.out}/{r.tag}-savok.png")


def kezdolap(r):
    r.shot("sávon")
    r.ui("app.home_board.start_arranging()")
    r.shot("rendezés", 1.2)
    r.ui("app.home_board.finish()")
    r.shot("rendezés után", 1.2)
    items = "[(i.kind, i.x, i.y, i.w, i.h) for p in app.home_board.layout.pages for i in p]"
    was = r.ui(items)
    high = r.ui("app.home_board.get_height()")
    r.ui("app.open_settings('megjelenes')")
    r.shot("beállítás", 0.8)
    r.ui("app.settings_frame.bar_apps_row.switch.set_active(False); app.settings_frame._bar_apps_set(False)")
    r.ui("app.nav.go_home(reason='proba')")
    r.shot("Kezdőlapon", 1.5)
    check(r.ui(items) == was and r.ui("app.home_board.get_height()") < high, "a widgetek kockája ugyanaz, a rács alacsonyabb")
    check(r.ui("len(app.dock_buttons)") == len(r.ui("app.settings_dict()['tiles']")), "az appsor visszajött")
    r.ui("app.settings_frame._bar_apps_set(True)")
    r.shot("újra a sávon", 1.5)
    check(r.ui("[len(app.dock_buttons), app.dock_wrap.get_visible(), app.apps_container.get_first_child() is None]") == [0, False, True],
          "a Kezdőlapon nincs appsor, és nem is épült fel")
    r.ui("app.open_settings('kezdolap')")
    r.shot("csempék", 0.8)
    r.ui("app.nav.go_home(reason='proba')")
    time.sleep(0.5)
    r.ptr.drag(stage.W / 2, stage.H * 0.7, stage.W / 2, stage.H * 0.2)
    check(wait_for(lambda: r.ui("app.apps_panel.visible"), 2), "a felhúzás az Összes appot hozza")
    r.shot("panel", 0.6)
    r.ui("app.apps_page.trigger_long_press_demo(3)")
    r.shot("panel menü", 0.5)
    sheet(r.made, f"{r.a.out}/{r.tag}-kezdolap.png", cols=3, width=640)


# ------------------------------------------------------------------ működés
def utak(r):
    r.st.start_osk()
    r.live()
    want = lambda what, *goal: check(wait_for(lambda: r.run_state()[:3] == list(goal), 4), f"{what}: jelek {r.run_state()[:3]}")  # noqa: E731
    r.tap("app0")
    check(wait_for(lambda: r.ui("app.bar.state.get('busy')") == "t0", 1), "induláskor az ikon jelez")
    check(wait_for(lambda: r.front() == app_id(0), 10), "nem fut: elindul")
    check(wait_for(lambda: not r.ui("app.bar.state.get('busy')"), 6), "a jelzés megáll")
    r.st.sh("wlrctl", "toplevel", "maximize", f"app_id:{app_id(0)}", check=False)
    want("elöl van", 2, 0, 0)
    time.sleep(1)
    r.tap("app0")
    check(wait_for(lambda: r.wins() == {app_id(0): True}, 3), "elöl van: lerakja")
    want("lerakva", 1, 0, 0)
    time.sleep(0.8)
    r.tap("app0")
    check(wait_for(lambda: r.front() == app_id(0), 3), "lerakva: előjön")
    time.sleep(1)
    x = r.at("app0")
    r.ptr.click(x, r.y)
    time.sleep(0.15)
    r.ptr.click(x, r.y)
    time.sleep(1.2)
    check(r.wins() == {app_id(0): True}, f"a gyors második koppintás nem vált vissza: {r.wins()}")
    r.tap("app0")
    wait_for(lambda: r.front() == app_id(0), 3)
    time.sleep(0.8)
    # app fölött egy másik: a Kezdőlap nem lehet elöl közben
    check(r.open(1), "app fölött a másik elindul")
    want("a másik a háttérben", 1, 2, 0)
    r.tap("app0")
    check(wait_for(lambda: r.front() == app_id(0), 3), "vissza az elsőre")
    want("cserélődtek", 2, 1, 0)
    # nyitott panelek
    for panel, seen in (("apps", "app.apps_panel.visible"), ("status", "app.quick_settings.is_visible()")):
        time.sleep(0.8)
        r.tap(panel)
        wait_for(lambda s=seen: r.ui(s), 2)
        time.sleep(0.5)
        r.tap("app1")
        check(wait_for(lambda s=seen: r.front() == app_id(1) and not r.ui(s), 3), f"nyitott panel ({panel}): becsukódik, és a másik app jön")
        time.sleep(0.8)
        r.tap(panel)
        wait_for(lambda s=seen: r.ui(s), 2)
        time.sleep(0.5)
        r.tap("app1")
        check(wait_for(lambda s=seen: r.front() is None and not r.ui(s), 3), f"nyitott panel ({panel}): becsukódik, és az elöl lévő lekerül: {r.front()}")
        time.sleep(0.8)
        r.tap("app0")
        wait_for(lambda: r.front() == app_id(0), 3)
    # Appváltó
    time.sleep(0.8)
    r.tap("switcher")
    wait_for(lambda: r.ui("app.app_switcher.is_visible()"), 2)
    time.sleep(0.8)
    r.tap("app1")
    check(wait_for(lambda: r.front() == app_id(1) and not r.ui("app.app_switcher.is_visible()"), 3), "az Appváltóból a másik app")
    time.sleep(0.8)
    r.tap("switcher")
    wait_for(lambda: r.ui("app.app_switcher.is_visible()"), 2)
    time.sleep(0.8)
    r.tap("app1")
    check(wait_for(lambda: not r.ui("app.app_switcher.is_visible()"), 3) and r.front() == app_id(1), "az elöl lévőé csak az Appváltót csukja")
    # két ablak egymás mellett: az ikon csak a sajátját rakja le, a látszó, de nem aktívé csak előrehozza
    time.sleep(0.8)
    r.ui("app.live_home.scenes.command('half left')")
    time.sleep(1.2)
    r.tap("app0")
    wait_for(lambda: r.front() == app_id(0), 3)
    time.sleep(1.2)
    r.ui("app.live_home.scenes.command('half right')")
    time.sleep(1.5)
    want("két fél: csak az aktív van elöl", 2, 1, 0)
    r.shot("felek", 0.2)
    r.tap("app1")
    check(wait_for(lambda: r.front() == app_id(1), 3) and r.wins() == {app_id(0): False, app_id(1): False}, f"a látszó előre jön: {r.wins()}")
    time.sleep(0.8)
    r.tap("app1")
    check(wait_for(lambda: r.wins() == {app_id(0): False, app_id(1): True}, 4), f"az aktív egyedül kerül le: {r.wins()}")
    time.sleep(1.2)
    r.tap("app1")
    check(wait_for(lambda: r.wins() == {app_id(0): False, app_id(1): False}, 4), f"és visszajön mellé: {r.wins()}")
    time.sleep(1.5)
    r.shot("felek-ujra", 0.2)
    r.tap("app2")
    check(wait_for(lambda: r.front() == app_id(2), 10), "a két fél fölött egy harmadik app")
    time.sleep(1.5)
    # hosszú nyomás, menü a képernyőn belül
    for name in ("app0", f"app{r.ui('app.bar.layout().icons') - 1}"):
        r.ptr.move(r.at(name), r.y)
        r.ptr.button(1)
        time.sleep(0.8)
        r.ptr.button(0)
        check(wait_for(lambda: r.ui("app.dock.menu_open()"), 1), f"hosszú nyomás ({name}): menü")
        r.shot("menu-" + name, 0.4)
        b = r.ui("(lambda g: [g.get_x(), g.get_x() + g.get_width(), g.get_y()])(app.dock.menu.panel.compute_bounds(app.dock.menu.win)[1])")
        check(b[0] >= 0 and b[1] <= stage.W and b[2] >= 0, f"a menü a képernyőn: {b}")
        check(r.front() == app_id(2), "a hosszú nyomásból nem lett koppintás")
        r.tap("back") if name == "app0" else r.ptr.click(stage.W / 2, 60)
        check(wait_for(lambda: not r.ui("app.dock.menu_open()"), 1.5), "becsukódik")
        time.sleep(0.5)
    # húzás oldalra: semmi; fölfelé a sáv bármelyik pontjáról a Kezdőlap jön (megállva az Appváltó), az ikon appja nem
    front, wins = r.front(), r.wins()
    for i in range(4):          # a 3. app nem fut: el sem indulhat
        r.ptr.drag(r.at(f"app{i}"), r.y, r.at(f"app{i}") + 50, r.y, steps=5)
    time.sleep(0.8)
    check((r.front(), r.wins()) == (front, wins), f"oldalra húzásból nem lesz koppintás: {r.front()} {r.wins()}")
    down = dict.fromkeys(wins, True)
    for i in (0, 2, 3):
        r.ptr.drag(r.at(f"app{i}"), r.y, r.at(f"app{i}") + 8, 300, steps=8, rest=0)
        check(wait_for(lambda: r.wins() == down, 3), f"fölhúzás az app{i} ikonjáról: a Kezdőlap jön: {r.wins()}")
        time.sleep(1.2)
        check(r.wins() == down, f"és az app{i} nem indul el, nem jön vissza: {r.wins()}")
        r.tap("app2")
        check(wait_for(lambda: r.front() == app_id(2), 4), "koppintásra az app2 visszajön")
        time.sleep(1.2)
    sheet(r.made, f"{r.a.out}/{r.tag}-utak.png", cols=2, width=800)


def leallas(r):
    from bar_probe import bars
    st = r.st
    r.live()
    r.open(0)
    pid = st.bar_pid()
    before = r.shot("elotte", 0.5, f"0,{stage.H - r.bar_h} {stage.W}x{r.bar_h}")
    x = r.at("app0")
    st.procs["launcher"].send_signal(signal.SIGKILL)
    st.procs["launcher"].wait()
    time.sleep(1)
    after = r.shot("kozben", 0.3, f"0,{stage.H - r.bar_h} {stage.W}x{r.bar_h}")
    with open(before, "rb") as f, open(after, "rb") as g:
        check(f.read() == g.read(), "a Kezdőlap nélkül az ikonok kint maradnak")
    r.ptr.click(x, r.y)
    time.sleep(0.8)
    check(r.front() == app_id(0) and st.bar_pid() == pid, "koppintásra ilyenkor semmi nem történik")
    os.unlink(st.ctl)
    st.start_launcher()
    check(wait_for(lambda: r.ui("app.bar.linked and app.dock.on and len(app.dock.tiles)"), 6) == len(r.a.tiles), "az új Kezdőlap átveszi")
    check(r.ui("len(app.dock_buttons)") == 0, "az appsor nem villan be a Kezdőlapra")
    r.live()
    r.tap("app0")
    check(wait_for(lambda: r.front() is None, 4), "és a koppintás megint működik")
    # a tartalék sáv alatt az appsor a Kezdőlapon, vissza a sávra
    r.ui("L.SETTINGS['display']['bar_waybar'] = True; L.pth_settings.save(L.SETTINGS); app.bar.switch(True)")
    check(wait_for(lambda: bars(st) == (0, 1), 8), "a tartalék sáv fut")
    check(wait_for(lambda: r.ui("[app.dock.on, len(app.dock_buttons), app.dock_wrap.get_visible()]") == [False, len(r.a.tiles), True], 5), "az appsor visszajött a Kezdőlapra")
    r.shot("tartalek", 1.5)
    r.ui("L.SETTINGS['display']['bar_waybar'] = False; L.pth_settings.save(L.SETTINGS); app.bar.switch(False)")
    check(wait_for(lambda: bars(st) == (1, 0), 8), "az eredeti sáv visszajött")
    check(wait_for(lambda: r.ui("[app.dock.on, len(app.dock_buttons), app.bar.layout().icons]") == [True, 0, len(r.a.tiles)], 5), "az appsor újra a sávon")
    r.shot("vissza", 1.5)
    sheet([m for m in r.made if m[0] in ("tartalek", "vissza")], f"{r.a.out}/{r.tag}-leallas.png", cols=2, width=800)


# ------------------------------------------------------------------ a közös buborék
def kiemelve(r):
    import theme
    from PIL import Image
    rows = []

    def add():
        rows.append(Image.open(r.shot("s", 0.5, f"0,{stage.H - r.bar_h} {stage.W}x{r.bar_h}")).convert("RGB"))
    n = len(r.a.tiles)
    for mode in ("dark", "light"):
        for key in [a[0] for a in theme.ACCENTS]:
            r.ui(f"L.SETTINGS['display'].update(theme={mode!r}, accent={key!r}); app._recolor()")
            r.ui(f"app.bar.tell(open={{'apps': True}}, run={[2, 1, 0, 1, *[0] * 8][:n]!r})")
            add()
        r.ui("app.bar.tell(open={'apps': False}, busy=list(app.dock.tiles)[2 % len(app.dock.tiles)])")
        add()
        r.ui("app.bar.tell(busy='')")
        for name in ("apps", "app0"):           # lenyomva: csak az az egy hely nyomódik be
            r.ptr.move(r.at(name), r.y)
            r.ptr.button(1)
            time.sleep(0.15)
            rows.append(Image.open(r.shot("s", 0, f"0,{stage.H - r.bar_h} {stage.W}x{r.bar_h}")).convert("RGB"))
            r.ptr.move(r.at(name), 100)
            r.ptr.button(0)
            time.sleep(0.4)
    out = Image.new("RGB", (stage.W, len(rows) * (r.bar_h + 6)), "#808080")
    for i, im in enumerate(rows):
        out.paste(im, (0, i * (r.bar_h + 6)))
    out.save(f"{r.a.out}/{r.tag}-kiemelve.png")


def nyilas(r):
    from PIL import Image
    r.ui("app.bar.send(test={'open_ms': 2200})")
    everyone = tiles(12)

    def film(name, *steps):
        rows = []
        for step, secs in steps:
            step()
            end = time.monotonic() + secs
            while time.monotonic() < end:
                p = r.shot("f", 0, f"0,{stage.H - r.bar_h} {stage.W}x{r.bar_h}")
                rows.append(Image.open(p).convert("RGB"))
                time.sleep(0.1)
        rows = [im for i, im in enumerate(rows) if not i or im.tobytes() != rows[i - 1].tobytes()]
        rows = rows if len(rows) <= 22 else [rows[round(i * (len(rows) - 1) / 21)] for i in range(22)]
        out = Image.new("RGB", (stage.W, len(rows) * (r.bar_h + 3)), "#808080")
        for i, im in enumerate(rows):
            out.paste(im, (0, i * (r.bar_h + 3)))
        out.save(f"{r.a.out}/{r.tag}-nyilas-{name}.png")
        time.sleep(1.2)

    def put(which):
        r.ui(f"L.SETTINGS['tiles'] = {[everyone[i] for i in which]!r}; app.reload_tiles()")
    on, off = (lambda v=v: r.ui(f"L.SETTINGS['display']['bar_apps'] = {v}; app.dock.moved(True)") for v in (True, False))
    first = list(range(len(r.a.tiles)))
    r.ui(f"app.bar.tell(run={[2, 1, 0, 1, *[0] * 8][:len(first)]!r})")
    film("be-ki", (off, 2.8), (on, 2.8))
    film("fordul", (off, 1.0), (on, 0.8), (off, 0.8), (on, 2.6))
    film("fel-le", (lambda: put([*first, 6]), 2.8), (lambda: put([*first[:2], *first[3:], 6]), 2.8))
    film("szukul", (lambda: put(range(12)), 2.8), (lambda: put(first[:1]), 2.8), (lambda: put([]), 2.8), (lambda: put(first), 2.8))


# ------------------------------------------------------------------ mozgás
def mozgas(r):
    """Lerakás, újranyitás, felhúzás a sáv ikonjába; app fölött is. Tizedannyi sebességgel, képenként."""
    r.live()
    r.ui("import live_home as LH; LH.PRESS_S, LH.OPEN_S, LH.FLY_S, LH.SLOW_S, LH.GONE_WAIT_S = 3.3, 2.8, 2.8, 8.0, 9.0")
    films = []

    def film(name, step, secs=3.8):
        step()
        made, t0 = [], time.monotonic()
        while time.monotonic() - t0 < secs:
            p = f"{r.a.out}/{r.tag}-{name}{len(made):02}.png"
            r.st.sh("grim", p)
            made.append((f"{name} {round((time.monotonic() - t0) * 100)} ms", p))
            time.sleep(0.16)
        pick = made if len(made) <= 12 else [made[round(i * (len(made) - 1) / 11)] for i in range(12)]
        sheet(pick, f"{r.a.out}/{r.tag}-mozgas-{name}.png", cols=4, width=480)
        films.append(name)
        got = r.events("press", "open", "home")
        goal, icon = got and got[-1].get("tile"), r.ui(f"[round(v) for v in app.dock.rect({r.goal})]")
        near = goal and max(abs(goal[0] - icon[0] - icon[2] / 2), abs(goal[1] - icon[1] - icon[3] / 2)) <= 2
        check(near, f"{name}: a cél az ikon ({goal}, {icon})")
    r.goal = 0
    r.open(0)
    film("lerakas", lambda: r.tap("app0"))
    film("ujra", lambda: r.tap("app0"), 3.4)
    r.tap("app0")
    time.sleep(5)
    r.goal = 1
    r.open(1)
    r.goal = 0
    film("app-folott", lambda: r.tap("app0"), 3.4)
    check(r.wins() == {app_id(0): False, app_id(1): False}, f"a másik app a háttérben maradt: {r.wins()}")
    # az app, amely nem fért ki: a célja az Összes app gomb
    r.ui("app.bar.layout()")
    last = len(r.a.tiles) - 1
    if r.ui("app.bar.layout().icons") <= last:
        r.st.spawn("ki", [sys.executable, f"{HERE}/wm_demo_win.py", app_id(last), "Kint", "linux", "light"])
        wait_for(lambda: r.front() == app_id(last), 6)
        r.st.sh("wlrctl", "toplevel", "maximize", f"app_id:{app_id(last)}", check=False)
        time.sleep(1)
        r.goal = last
        film("nem-fert-ki", lambda: r.ui("app.nav.minimize_active(source='proba')"))


METER = """
import time as _tt
class Meter:
    def __init__(self, w):
        self.t, self.on = [], True
        w.add_tick_callback(self.tick)
    def tick(self, _w, clock):
        self.t.append(clock.get_frame_time())
        return self.on
"""


def cpu(pid, secs=5):
    def ticks():
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return sum(map(int, f.read().rsplit(")", 1)[1].split()[11:13]))
    a = ticks()
    time.sleep(secs)
    return (ticks() - a) / secs * 100 / os.sysconf("SC_CLK_TCK")


def finger(r, name):
    """Koppintás úgy, ahogy élőben: az érintésolvasó az ujj letételekor és felemelésekor is szól, a sáv közben küldi a magáét."""
    x, y = r.at(name) * 720 / stage.H, r.y * 720 / stage.H
    r.ui(f"app.live_home._down({x}, {y}, L.pth_live_home.pth_bar_touch.boot_now())")
    r.ptr.click(r.at(name), r.y)
    r.ui(f"app.live_home._up({x}, {y}, L.pth_live_home.pth_bar_touch.boot_now())")


def meres(r):
    """`--off`: ugyanez a Kezdőlap csempéjével, mércének; a `--src` lehet a régi változat is."""
    from leak_probe import proc
    r.live()
    print(f"  a sáv memóriája: saját {proc(r.st.bar_pid())['saját']:.1f} MB, PSS {proc(r.st.bar_pid())['pss']:.1f} MB")
    if r.a.off:
        tile = lambda i: r.ui(f"app.dock_buttons[{i}].emit('clicked')")  # noqa: E731
        up, down = lambda: tile(0), lambda: r.ui("app.nav.minimize_active(source='proba')")  # noqa: E731
        tile(0)
        wait_for(lambda: r.front() == app_id(0), 10)
        r.st.sh("wlrctl", "toplevel", "maximize", f"app_id:{app_id(0)}", check=False)
        time.sleep(1.5)
    else:
        up = down = lambda: finger(r, "app0")
        r.open(0)
    print(f"  nyugalom app fölött: sáv {cpu(r.st.bar_pid(), 4):.2f} %, felület {cpu(r.st.procs['launcher'].pid, 4):.2f} %")

    def frames(what):
        n, late, worst = r.ui("app.bar.answer.get('frames')") or (0, 0, 0)
        check(late == 0, f"a sáv képkockái ({what}): {n}, késő: {late}, leghosszabb: {worst:.0f} ms")

    def moves(name, act, n):
        got = r.events(act)[n:]
        ms, late = [d["ms"] for d in got if d.get("ms") is not None], [d.get("late") for d in got]
        check(got and not sum(late), f"{name}: {len(got)} mozgás, első képkocka közép {statistics.median(ms) if ms else None} ms, "
              f"leghosszabb {max(ms, default=None)} ms, késő képkocka {late}")
    r.ui("app.bar.send(test={'frames': True})")
    seen = {a: len(r.events(a)) for a in ("press", "open")}
    for _ in range(12):                 # lerakás és újranyitás felváltva
        down()
        time.sleep(0.95)
        up()
        time.sleep(0.95)
    r.ui("app.bar.send(test={'frames': True})")
    time.sleep(0.3)
    frames("lerakás és újranyitás")
    moves("lerakás", "press", seen["press"])
    moves("újranyitás", "open", seen["open"])
    if r.a.off:
        return
    for _ in range(8):                  # a közös buborék szétnyílása és összehúzódása
        r.ui("app.settings_dict()['display']['bar_apps'] ^= True; app.dock.moved(True)")
        time.sleep(0.6)
    r.ui("app.bar.send(test={'frames': True})")
    time.sleep(0.3)
    frames("szétnyílás és összehúzódás")
    r.open(1)
    n = len(r.events("open"))
    for _ in range(6):                  # két teljes méretű app közt, a Kezdőlap nélkül
        for name in ("app0", "app1"):
            finger(r, name)
            time.sleep(0.95)
    moves("váltás app fölött", "open", n)
    check(len(r.events("open")) - n >= 11, "a hátul lévő app is az ikonjából nő ki")
    print("  kihagyva:", [json.loads(e)["d"] for e in r.st.events("live_skip")][-6:])


def kapcsolas(r):
    from leak_probe import proc
    r.ui("app.open_settings('megjelenes')")
    time.sleep(1)
    marks = []
    for i in range(200):
        r.ui(f"app.settings_frame._bar_apps_set({bool(i % 2)})")
        time.sleep(0.13)
        if i + 1 in (50, 100, 150, 200):
            time.sleep(1)
            marks.append((proc(r.st.procs["launcher"].pid), proc(r.st.bar_pid())))
    for who, n in (("felület", 0), ("sáv", 1)):
        ms = [m[n] for m in marks]
        grow = (ms[-1]["saját"] - ms[0]["saját"]) * 1024 / 150
        check(grow < 6 and ms[-1]["fájl"] - ms[0]["fájl"] < 3,
              f"{who}: {[round(m['saját'], 1) for m in ms]} MB, váltásonként {grow:.1f} kB, fájl {[m['fájl'] for m in ms]}")


def kikapcsolva(r):
    """Ugyanaz a kép a régi és az új változattal: a `--src` mondja, melyik készül."""
    r.ui("import datetime as _d; _t = L.now().replace(hour=11, minute=20, second=0, microsecond=0); L.now = lambda: _t; app._tick()")
    r.ui("L.os.environ['TZ'] = 'Europe/Budapest'")
    time.sleep(4)
    r.shot("ki", 1.0, f"0,0 {stage.W}x{stage.H - r.bar_h}")
    r.shot("ki-sav", 0.2, f"0,{stage.H - r.bar_h} {round(stage.W * 0.85)}x{r.bar_h}")       # az idő nélkül


def main():
    parts = {f.__name__: f for f in (kep, kiemelve, nyilas, kezdolap, utak, leallas, mozgas, meres, kapcsolas, kikapcsolva)}
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=parts)
    ap.add_argument("--src", default=f"{HERE}/../src")
    ap.add_argument("--out", default=".")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0)
    ap.add_argument("--theme", default="dark")
    ap.add_argument("--layout", default="right")
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--off", action="store_true")
    ap.add_argument("--settle", type=float, default=4)
    a = ap.parse_args()
    a.tiles = tiles(a.n)
    os.makedirs(a.out, exist_ok=True)
    stage.W, stage.H = map(int, a.mode.split("x"))
    display = {"theme": a.theme, "accent": "mono", "bar_layout": a.layout, "bar_apps": a.part != "kikapcsolva" and not a.off}
    with stage.Stage(a.src, settings={"display": display, "tiles": a.tiles}, size=a.size, env={"PTH_DEMO_NO_ICON_NET": "1", "PTH_DEMO_APPS_N": "20"}) as st:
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
