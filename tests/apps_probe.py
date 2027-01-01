#!/usr/bin/env python3
"""Az Összes app panelje a színpadon (a próbaindító alatt); egy futás egy rész, így több is mehet egyszerre.

    python3 tests/probe.py -- python3 tests/apps_probe.py RÉSZ --out MAPPA [--mode 1920x1080] [--size 1.2] [--theme dark] [--n 30]

RÉSZ: kepek (minden állapotról egy kép), mozgas (nyitás, felhúzás és app indítása lelassítva, képenként), utak (nyitás, zárás,
váltás a panelek közt, húzás, keresés), arnyek (az ikonok alja mindkét témában: fehér, színes, halvány, futó), indit (lerakott app nyitása a
panelről, app fölött is), felre (félre tett ablak a panel alatt), kockak (idő az első képkockáig és a képkockák köze nyitáskor, húzáskor és
görgetéskor). Az appok a gép appjai és kitaláltak."""
import argparse
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stage  # noqa: E402
from net_probe import sheet  # noqa: E402
from stage import wait_for  # noqa: E402

PANEL, PAGE = "app.apps_panel.", "app.apps_page."
LONG = ("import types\nfor _i, _n in enumerate(('Megváltoztathatatlanságaitokért', 'Nagyon hosszú nevű alkalmazás három sorban is', 'WWWWWWWWWWWWWWWWWW')):\n"
        "    P = L.pth_apps_page; app.apps_page._collect_apps = (lambda old, a: lambda: [a] + old())(app.apps_page._collect_apps, "
        "P._DemoAppInfo(f'demo_hosszu{_i}.desktop', _n))")
fails = []


def check(ok, what):
    print(("  jó    " if ok else "  HIBA  ") + what, flush=True)
    ok or fails.append(what)
    return ok


class Run:
    def __init__(self, st, a):
        self.st, self.a, self.made = st, a, []
        self.tag = f"{a.mode}-{round(a.size * 100)}-{a.theme}-{a.n}"
        st.start_launcher()
        st.start_osk()
        st.start_field()
        os.environ.update(WAYLAND_DISPLAY=st.env["WAYLAND_DISPLAY"], HOME=st.home)
        sys.path.insert(0, st.src)
        import toplevels
        from window_probe import Pointer
        self.T, self.ptr = toplevels, Pointer(toplevels, os.path.join(st.run, st.env["WAYLAND_DISPLAY"]))
        # az appok száma a próbáé, minden más a valódi úton megy: hálózat nincs, a billentyűzet és az ablakfigyelő él
        st.launcher("L.pth_weather.fetch_open_meteo = lambda *a, **k: None; app.apps_page._collect_apps(); "
                    "_c = [app.apps_page._collect_apps()]; app.apps_page._collect_apps = lambda: list(_c[0]); L.os.environ.pop('PTH_TEST'); "
                    "app._start_toplevel_monitor(); app._watch_osk_dbus()")
        wait_for(lambda: st.launcher(f"len({PAGE}_items) == {PAGE}_total > 0"), 15)
        time.sleep(a.settle)
        k = stage.H / 720 * a.size
        self.bar_h, self.y = round(56 * k), stage.H - round(28 * k)

    def ui(self, src):
        return self.st.launcher(src)

    def bar(self, name):
        x = self.ui(f"next((a + b) // 2 for n, a, b in app.bar.layout().zones if n == {name!r})")
        self.ptr.click(x, self.y)

    def is_open(self):
        return self.ui(PANEL + "visible")

    def until(self, on, timeout=2.5):
        return wait_for(lambda: self.is_open() == on and self.ui(PANEL + "win.get_visible()") == on and not self.ui(PANEL + "glide.tid"), timeout)

    def close(self):
        self.ui(PANEL + "close(immediate=True); app.quick_settings.close(immediate=True)")
        time.sleep(0.2)

    def shot(self, name, wait=0.5):
        time.sleep(wait)
        path = f"{self.a.out}/{self.tag}-{name}.png"
        self.st.sh("grim", path)
        self.made.append((name, path))

    def box(self, src):
        """Egy elem közepe a képernyőn."""
        return self.ui(f"(lambda r: [r[1].get_x() + r[1].get_width() / 2, r[1].get_y() + r[1].get_height() / 2])({src}.compute_bounds({PANEL}win))")

    def front(self):
        return self.T.active_window(self.T.list_windows()) or {}

    def app_up(self):
        self.st.sh("wlrctl", "toplevel", "focus", "title:Próba", check=False)
        return wait_for(lambda: self.ui("app.app_in_front()"), 3)

    def home(self):
        self.ui("app.nav.go_home(reason='proba')")
        return wait_for(lambda: not self.ui("app.app_in_front()"), 4)


def kepek(r):
    r.ui(LONG + f"\n{PAGE}refresh()")
    wait_for(lambda: r.ui(f"len({PAGE}_items) == {PAGE}_total"), 8)
    r.app_up()
    r.bar("apps")
    r.shot("app fölött", 0.9)
    r.home()
    time.sleep(0.8)
    r.bar("apps")
    r.shot("Kezdolap", 0.8)
    r.ui(f"{PAGE}_items[2]['stand'].mark(True); {PAGE}_items[4]['stand'].mark(True)")
    r.ptr.click(*r.box(PAGE + "search_entry"))
    r.shot("kereso", 1.6)
    r.ui(PAGE + "search_entry.set_text('nincsilyen')")
    r.shot("ures+billentyu")
    r.ui(f"{PAGE}reset_filters(); {PAGE}drop_keyboard()")
    time.sleep(0.8)
    r.ui(PAGE + "search_entry.set_text('nincsilyen')")
    r.shot("ures")
    r.ui(PAGE + "reset_filters()")
    r.ui(PAGE + "trigger_long_press_demo(1)")
    r.shot("menu")
    r.ui(PANEL + "menu.hide()")
    r.ui(f"{PAGE}scroll.get_vadjustment().set_value(9999)")
    r.shot("alja")
    sheet(r.made, f"{r.a.out}/{r.tag}.png", cols=2, width=900)
    size = r.ui(f"(lambda b: [b.get_width(), b.get_height()])({PAGE}_items[0]['btn'].compute_bounds({PANEL}win)[1])")
    k = stage.H / 720 * r.a.size
    check(min(size) >= int(104 * k), f"érintési hely: {[round(v / k) for v in size]} dp")


def arnyek(r):
    from PIL import Image
    r.home()
    r.bar("apps")
    r.until(True)
    wait_for(lambda: r.ui(f"len({PAGE}_items) == {PAGE}_total"), 8)
    time.sleep(1)               # a lista vége még átállítja a futó appok jelét
    r.ui(f"[it['stand'].mark(i % 2 == 0, False) for i, it in enumerate({PAGE}_items)]")
    r.ui(f"[(setattr(it['stand'], 'dim', True), it['stand'].badge.set_opacity(0.42)) for it in {PAGE}_items[4:6]]")
    x, y, w, h = r.ui(f"(lambda b: [b.get_x(), b.get_y(), b.get_width(), b.get_height()])({PAGE}scroll.compute_bounds({PANEL}win)[1])")
    made = []
    for theme in ("light", "dark"):
        r.ui(f"L.SETTINGS['display']['theme'] = {theme!r}; app._recolor()")
        r.shot(theme, 0.6)
        made.append(Image.open(r.made[-1][1]).convert("RGB").crop([round(v) for v in (x, y, x + w, y + h * 0.62)]))
    out = Image.new("RGB", (made[0].width, 2 * made[0].height))
    for i, im in enumerate(made):
        out.paste(im, (0, i * im.height))
    out.save(f"{r.a.out}/{r.tag}-arnyek.png")


def mozgas(r):
    """A mozgás tizedannyi sebességgel, képenként."""
    def film(name, step, secs=2.2, end=None):
        step()
        made, t0 = [], time.monotonic()
        while time.monotonic() - t0 < secs:
            p = f"{r.a.out}/{r.tag}-{name}{len(made)}.png"
            r.st.sh("grim", p)
            made.append((f"{name} {round((time.monotonic() - t0) * 100)} ms", p))
            time.sleep(0.12)
        sheet(made, f"{r.a.out}/{r.tag}-mozgas-{name}.png", cols=4, width=480)
        end and end()
    r.app_up()
    r.ui("L.pth_design.MOTION.update(qs=1900, qs_out=1500)")
    film("nyit", lambda: r.ui(PANEL + "open()"))
    film("zar", lambda: r.ui(PANEL + "close()"), 1.8)
    film("gyorspanelrol", lambda: (r.ui("app.quick_settings.open()"), time.sleep(0.6), r.ui(PANEL + "open()")))
    r.ui("L.pth_design.MOTION.update(qs=190, qs_out=150)")
    r.close()
    r.home()
    time.sleep(0.6)
    made = []

    def pic(name):
        p = f"{r.a.out}/{r.tag}-huz{len(made)}.png"
        r.st.sh("grim", p)
        made.append((name, p))
    x, y0 = stage.W / 2, stage.H * 0.62
    r.ptr.move(x, y0)
    r.ptr.button(1)
    for up in (20, 60, 150, 300):
        r.ptr.move(x, y0 - up * stage.H / 720)
        time.sleep(0.15)
        pic(f"huzas {up}")
    r.ptr.button(0)
    time.sleep(0.06)
    pic("elengedve")
    time.sleep(0.4)
    pic("nyitva")
    sheet(made, f"{r.a.out}/{r.tag}-mozgas-huzas.png", cols=3, width=560)


def utak(r):
    """Minden nyitó, záró és váltó út; app fölött és a Kezdőlapon."""
    state = lambda: r.ui("[app.apps_panel.visible, app.quick_settings.is_visible(), app.app_switcher.is_visible()]")  # noqa: E731
    lit = lambda: r.ui("app.bar.state['open']['apps']")  # noqa: E731
    r.app_up()
    size, front = r.st.field("[st['win'].get_width(), st['win'].get_height()]"), r.front().get("app_id")
    for where in ("app", "Kezdőlap"):
        if where != "app":
            check(r.home(), "Kezdőlap")
            time.sleep(0.8)
        r.bar("apps")
        check(r.until(True) and lit(), f"{where}: a gomb nyitja, és kiemelt")
        check(where != "app" or r.front().get("app_id") == front, "az app a helyén marad")
        r.bar("apps")
        check(r.until(False) and not lit(), f"{where}: a gomb zárja")
        for how, act in (("mellé koppintás", lambda: r.ptr.click(20, stage.H // 3)), ("Vissza", lambda: r.bar("back")),
                         ("Escape", lambda: r.st.sh("wtype", "-k", "Escape", check=False))):
            r.bar("apps")
            r.until(True)
            if how == "Escape":
                r.ptr.click(*r.box(PANEL + "panel.get_child().get_first_child()"))       # a fogantyú: a réteg kapja a billentyűket
                time.sleep(0.2)
            act()
            check(r.until(False), f"{where}: {how} zárja")
            time.sleep(0.2)
        # a rács tetejéről lefelé: zár; görgetve: csak görget
        r.bar("apps")
        r.until(True)
        x, y = r.box(PAGE + "scroll")
        r.ptr.drag(x, y - 60, x, y - 10 * stage.H / 720, steps=6)
        time.sleep(0.5)
        check(r.is_open(), f"{where}: rövid lehúzás után visszacsúszik")
        r.ui(PANEL + "open()")
        r.until(True)
        r.ui(f"{PAGE}scroll.get_vadjustment().set_value(150)")
        r.ptr.drag(x, y - 60, x, y + 30, steps=8)
        time.sleep(0.5)
        check(r.is_open() or r.a.n < 20, f"{where}: görgetett listán a lehúzás nem zár")
        r.ui(f"{PAGE}scroll.get_vadjustment().set_value(0)")
        time.sleep(0.6)
        r.ptr.drag(x, y - 60, x, y + 220 * stage.H / 720, steps=14)
        check(r.until(False), f"{where}: lehúzás a tetejéről zárja")
        for name, goal in (("status", [False, True, False]), ("apps", [True, False, False]), ("switcher", [False, False, True]),
                           ("apps", [True, False, False]), ("status", [False, True, False]), ("status", [False, False, False])):
            r.bar(name)
            check(wait_for(lambda g=goal: state() == g, 2.5), f"{where}: váltás, {name}: {state()}")
            time.sleep(0.45)
    check(r.st.field("[st['win'].get_width(), st['win'].get_height()]") == size, "az app mérete nem változott")

    # felhúzás a Kezdőlapon
    x, y0 = stage.W / 2, stage.H * 0.62
    r.ptr.drag(x, y0, x, y0 - 50 * stage.H / 720, steps=6)
    check(r.until(False), "rövid felhúzás visszacsúszik")
    r.ptr.drag(x, y0, x, y0 - 220 * stage.H / 720, steps=14)
    check(r.until(True) and lit(), "felhúzás kinyitja")
    r.bar("home")
    check(r.until(False), "Kezdőlap gomb zárja")
    r.ui("app.home_page.pick; [c for c in [app.apps_container.get_last_child()]][0].emit('clicked')")
    check(r.until(True), "az appsor ikonja nyitja")
    r.ui(f"{PAGE}set_filter('web'); {PAGE}search_entry.set_text('ido')")
    r.close()
    r.bar("apps")
    r.until(True)
    check(r.ui(f"[{PAGE}_filter, {PAGE}search_entry.get_text(), {PAGE}get_scroll_y()]") == ["all", "", 0.0], "újranyitva: Mind, üres kereső, felül")

    # keresés
    check(not r.st.osk_open(), "nyitáskor nincs billentyűzet")
    r.ptr.click(*r.box(PAGE + "search_entry"))
    check(wait_for(r.st.osk_open, 4), "a keresőbe koppintva jön a billentyűzet")
    time.sleep(0.8)
    top, grid = r.box(PANEL + "panel"), r.ui(PAGE + "scroll.get_height()")
    row = r.ui(PAGE + "_items[0]['btn'].get_height()")
    kb = r.ui("app.quick_settings.form.keyboard_lift()")
    r.shot("billentyuzettel", 0.1)
    check(grid >= row, f"a kereső alatt {grid / row:.1f} sor app látszik (emelés {kb}, közép {top[1]:.0f})")
    r.st.sh("wtype", "nincsilyen", check=False)
    check(wait_for(lambda: r.ui(PAGE + "search_entry.get_text()") == "nincsilyen", 2), "a szöveg a keresőé")
    r.bar("kb")
    check(wait_for(lambda: not r.st.osk_open(), 4), "a billentyűzet gombja becsukja")
    time.sleep(0.6)
    r.ui(PANEL + "open()")
    r.until(True)
    r.ptr.click(*r.box(PAGE + "search_entry"))
    wait_for(r.st.osk_open, 4)
    r.ui("app._ind = []; app.launch_desktop_app = lambda **k: app._ind.append([k['desktop_id'], k['origin'] is not None])")
    want = r.ui(f"{PAGE}_items[-1]['name']")
    r.ui(f"{PAGE}search_entry.set_text({want!r})")
    r.st.sh("wtype", "-k", "Return", check=False)
    check(r.until(False) and len(r.ui("app._ind")) == 1, f"Enter: az első találat indul: {r.ui('app._ind')}")
    check(wait_for(lambda: not r.st.osk_open(), 4), "indításkor a billentyűzet eltűnik")
    r.ui("del app.launch_desktop_app")

    # lerakott app újranyitása a panelről, a másik app fölött: a Kezdőlap nem villan be
    lost = [ln for ln in r.st.log("launcher").splitlines() if any(w in ln for w in ("Traceback", "CRITICAL", "Gtk-WARNING"))]
    check(not lost, f"a felület naplója tiszta: {lost[:3]}")


def indit(r):
    """Lerakott app nyitása a panelről, egy másik app fölött és a Kezdőlapról; lelassítva, képenként. A Kezdőlap közben nem
    villanhat be, a másik app a háttérben marad."""
    r.ui("P = L.pth_apps_page; _uj = P._DemoAppInfo('hu.proba.Field.desktop', 'Próba'); "
         "app.apps_page._collect_apps = (lambda old: lambda: [_uj] + old())(app.apps_page._collect_apps); app.apps_page.refresh()")
    r.ui("import window_motion\napp.live_home._build(); app.live_home._button = window_motion.Button(app.live_home.scenes.command)\n"
         "for _ in app.live_home.rehearse(app.home_board): pass")
    time.sleep(1)
    other = [sys.executable, os.path.join(HERE, "wm_demo_win.py"), "pth-demo", "Másik ablak", "linux", "light"]
    for where in ("app", "Kezdolap"):
        check(r.app_up(), "a próbaablak elöl")
        time.sleep(0.8)
        r.bar("home")
        wait_for(lambda: not r.ui("app.app_in_front()"), 4)
        time.sleep(1)
        if where == "app":
            r.st.spawn("masik", other)
            wait_for(lambda: r.front().get("app_id") == "pth-demo", 6)
            r.st.sh("wlrctl", "toplevel", "maximize", "app_id:pth-demo", check=False)
            time.sleep(1)
        r.ui("app._oldal = []; _sp = app._switch_page_underneath; import live_home as LH")
        r.ui("LH.OPEN_S, LH.SLOW_S, L.pth_design.MOTION['qs_out'] = 2.8, 6.0, 1500")
        r.bar("apps")
        r.until(True)
        time.sleep(0.3)
        r.ptr.click(*r.box(PAGE + "_items[0]['stand']"))
        made, t0 = [], time.monotonic()
        print("élő kép:", r.ui("app.live_home.state"))
        while time.monotonic() - t0 < 4:
            p = f"{r.a.out}/{r.tag}-ind{len(made)}.png"
            r.st.sh("grim", p)
            made.append((f"{where} {round((time.monotonic() - t0) * 100)} ms", p))
            time.sleep(0.2)
        sheet(made, f"{r.a.out}/{r.tag}-indit-{where}.png", cols=4, width=480)
        check(wait_for(lambda: r.front().get("app_id") == "hu.proba.Field", 3), f"{where}: az app elöl van")
        back = [w for w in r.T.list_windows() if w.get("app_id") == "pth-demo"]
        check(where != "app" or (back and not back[0].get("minimized")), "a korábbi app a háttérben maradt")
        r.ui("LH.OPEN_S, LH.SLOW_S, L.pth_design.MOTION['qs_out'] = 0.28, 1.2, 150")
        if where == "app":
            r.st.procs.pop("masik").terminate()
            time.sleep(1)


def felre(r):
    """Félre tett ablak egy teljes méretű előtt, a panel alatt: nyitás és zárás után a helyükön vannak."""
    r.st.spawn("masik", [sys.executable, os.path.join(HERE, "wm_demo_win.py"), "pth-demo", "Másik ablak", "linux", "light"])
    wait_for(lambda: r.front().get("app_id") == "pth-demo", 6)
    r.app_up()
    r.T.activate_window(next(w for w in r.T.list_windows() if w.get("app_id") == "pth-demo"))
    time.sleep(0.5)
    r.ui("app.live_home.scenes.command('half right')")
    time.sleep(1.5)
    widths = lambda: r.T.query_toplevel_size(app_id="pth-demo", timeout=1.0)[0]  # noqa: E731
    half = widths()
    check(abs(half - stage.W / 2) < 40, f"a másik ablak a jobb félen, mögötte a mező appja: {half}")
    r.bar("apps")
    check(r.until(True), "a panel a két ablak fölött nyílik")
    r.shot("felre", 0.3)
    check(widths() == half, "közben nem mozdulnak")
    r.bar("back")
    check(r.until(False) and widths() == half, "Vissza csak a panelt zárja, az ablakok a helyükön")
    r.bar("apps")
    r.until(True)
    r.bar("home")
    check(r.until(False) and wait_for(lambda: not r.ui("app.app_in_front()"), 4), "Kezdőlap: a panel zárul, mindkettő lekerül")
    time.sleep(1)
    r.bar("apps")
    check(r.until(True), "a panel utána is nyílik")
    r.bar("apps")
    r.until(False)
    r.app_up()
    time.sleep(0.6)
    r.bar("apps")
    r.until(True)
    r.ui("app.nav.minimize_active(source='proba')")
    check(wait_for(lambda: not r.ui("app.app_in_front()"), 4), "lerakás a nyitott panel alatt")
    sheet(r.made, f"{r.a.out}/{r.tag}-felre.png", cols=1, width=900)


METER = """
import gc, time as _tt
app._gc = []
def _on_gc(ph, info, s=[0]):
    now = _tt.monotonic()
    if ph == 'start': s[0] = now
    elif now - s[0] > .004: app._gc.append([info['generation'], round((now - s[0]) * 1000)])
gc.callbacks.append(_on_gc)
class Meter:
    def __init__(self, w):
        self.t, self.on, self.paint, self.t0 = [], True, None, None
        w.add_tick_callback(self.tick)
    def tick(self, _w, clock):
        self.t.append([clock.get_frame_time(), _tt.monotonic() * 1e6])
        return self.on
def first(step):
    import time as _t
    p, box = app.apps_panel, {}
    p.sheet.queue_draw()
    def painted(clock):
        if p.sheet.alpha > 0 and 'ms' not in box:
            box['ms'] = round((_t.monotonic() - box['t0']) * 1000, 1)
            clock.disconnect(box['id'])
    box['t0'] = _t.monotonic()
    step()
    box['call'] = round((_t.monotonic() - box['t0']) * 1000, 1)
    box['id'] = p.win.get_frame_clock().connect('after-paint', painted)
    app._box = box
M = None
"""


def gaps(t):
    """A képkockák köze: a kocka szerinti és a valódi idő közül a kisebb. A réteg első kockájának órajele a megjelenése előttre
    szól, a valódi idő pedig ingadozik; ami tényleg kimaradt, az mindkettőn látszik."""
    return [min(b[0] - a[0], b[1] - a[1]) / 1000 for a, b in zip(t, t[1:], strict=False)]


def tell(name, per):
    flat = [g for one in per for g in one]
    late = [(n, i, round(g)) for n, one in enumerate(per) for i, g in enumerate(one) if g > 25]        # (kör, hányadik kocka, ms)
    print(f"{name}: {len(flat)} kocka, közép {statistics.median(flat):.1f} ms, leghosszabb {max(flat):.1f} ms, késő {len(late)} {late[:8]}", flush=True)
    return len(late)


def kockak(r):
    r.ui(METER)
    print("rajzoló:", r.ui("type(app.apps_panel.win.get_renderer() or app.win.get_renderer()).__name__"), "| appok:", r.ui(PAGE + "_total"))
    for where in ("app", "Kezdőlap"):
        r.app_up() if where == "app" else r.home()
        time.sleep(1)
        firsts, calls, opening = [], [], []
        for _ in range(10):
            r.ui(f"M = Meter({PANEL}sheet); first({PANEL}open)")
            time.sleep(0.45)
            box = r.ui("app._box")
            firsts.append(box["ms"])
            calls.append(box["call"])
            t = r.ui("(setattr(M, 'on', False), M.t)[1]")
            opening.append(gaps(t)[:14])
            r.ui(PANEL + "close()")
            time.sleep(0.35)
        print(f"{where}: első képkocka (ms): első {firsts[0]}, közép {statistics.median(firsts)}, leghosszabb {max(firsts)}; a hívás {calls}")
        check(max(firsts) <= 60, f"{where}: az első képkocka 60 ms-on belül")
        check(tell(f"{where}: nyitás", opening) == 0, f"{where}: nyitáskor nincs késő képkocka")
    qs = []
    for _ in range(10):
        r.ui("M = Meter(app.quick_settings.panel); app.quick_settings.open()")
        time.sleep(0.45)
        qs.append(gaps(r.ui("(setattr(M, 'on', False), M.t)[1]"))[:14])
        r.ui("app.quick_settings.close()")
        time.sleep(0.35)
    tell("mérce: a gyorspanel nyitása", qs)
    x, y0, pulls = stage.W / 2, stage.H * 0.62, []
    for i in range(8):
        r.ui("M = Meter(app.apps_panel.sheet)")
        up = 90 + 30 * i
        r.ptr.move(x, y0)
        r.ptr.button(1)
        for s in range(1, 31):
            r.ptr.move(x, y0 - up * s / 30)
        r.ptr.button(0)
        time.sleep(0.35)
        pulls.append(gaps(r.ui("(setattr(M, 'on', False), M.t)[1]")))
        r.close()
    check(tell("felhúzás", pulls) == 0, "felhúzáskor nincs késő képkocka")
    r.ui(PANEL + "open()")
    time.sleep(0.6)
    r.ui("M = Meter(app.apps_panel.sheet)")
    r.ui("""adj = app.apps_page.scroll.get_vadjustment()
def gorget(_w, clock, st=[0]):
    st[0] += 1
    span = max(1, adj.get_upper() - adj.get_page_size())
    p = st[0] * 14 % (2 * span)
    adj.set_value(p if p < span else 2 * span - p)
    return M.on
app.apps_panel.sheet.add_tick_callback(gorget)""")
    time.sleep(4)
    check(tell("görgetés", [gaps(r.ui("(setattr(M, 'on', False), M.t)[1]"))[1:]]) == 0, "görgetéskor nincs késő képkocka")
    print("szemétgyűjtés 4 ms felett [fok, ms]:", r.ui("app._gc"))


def main():
    parts = {"kepek": kepek, "arnyek": arnyek, "mozgas": mozgas, "utak": utak, "indit": indit, "felre": felre, "kockak": kockak}
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=parts)
    ap.add_argument("--src", default=f"{HERE}/../src")
    ap.add_argument("--out", default=".")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0)
    ap.add_argument("--theme", default="light")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--settle", type=float, default=6)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    stage.W, stage.H = map(int, a.mode.split("x"))
    st = stage.Stage(a.src, settings={"display": {"theme": a.theme, "accent": "mono"}}, size=a.size,
                     env={"PTH_DEMO_APPS_N": str(a.n), "PTH_DEMO_NO_ICON_NET": "1"})
    st.env["GSETTINGS_BACKEND"] = "keyfile"         # a billentyűzet magassága a beállításból jön
    st.env["MESA_SHADER_CACHE_DIR"] = os.path.join(a.out, "mesa")
    with st:
        parts[a.part](Run(st, a))
        bad = [ln for ln in st.log("launcher").splitlines() if any(w in ln for w in ("Traceback", "CRITICAL", "Gtk-WARNING", "Error"))]
        check(not bad, f"a felület naplója: {bad[:6] or 'tiszta'}")
        if bad:
            print(st.log("launcher")[-3000:])
    print(f"{a.part}: {len(fails)} hiba")
    return bool(fails)


if __name__ == "__main__":
    sys.exit(main())
