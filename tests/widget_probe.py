#!/usr/bin/env python3
"""A widgetek rácsa a színpadon (a próbaindító alatt): hol vannak az appok, és hogyan vált a 4 és az 5 soros elrendezés.

    python3 tests/probe.py -- python3 tests/widget_probe.py RÉSZ --out MAPPA [--mode 1920x1080] [--size 1.2]

RÉSZ: kep (két widget mindkét helyen), film (a váltás képenként, lelassítva), kocka (valódi sebességgel minden kirajzolt
képkocka adata: torz vagy régi méretű kép egyiken sem lehet), lapozas (gyors oda-vissza, lapozás közben, második oldalon),
rendezes (rendezés és húzás közben, kikapcsolt animációnál), takaras (app és Beállítások mögött), ablak (nyitott és
épp mozgó részletablak, ál-Home Assistant időjárásával), tartalek (a sáv
újraindul, majd a tartalék sáv jön és megy). Mind egy percen belül kész, és egyszerre is futhatnak."""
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
from dock_probe import Run, check, fails, tiles  # noqa: E402
from net_probe import sheet  # noqa: E402
from stage import wait_for  # noqa: E402

CLOCKS = [[("clock-1", 0, 0, 4, 2), ("clock-2", 4, 2, 4, 2)], [("clock-3", 2, 1, 2, 3)]]
SPOTS = "{n: {k: list(v) for k, v in p.spots().items()} for n, p in app.home_board.plans.at.items()}"
# Minden kirajzolt képkocka: mi látszik az egyes kártyákból
RECORD = """
import time, widget_board
frames = L._frames = []
if not hasattr(widget_board, '_draw'):
    widget_board._draw = widget_board.Board._dots         # minden kirajzolásban pontosan egyszer fut
def note(board, snap, scroll):
    w, shift = board.get_width(), board.scroll * board.get_width()
    L._frames.append((time.monotonic(), board.plans.rows, [
        (c.item.id, [round(v, 1) for v in c.rect], c._still is not None, c.image.texture and [c.image.texture.get_width(), c.image.texture.get_height()],
         list(c.size[2:]), [round(v, 1) for v in (c.image.spread(*c.rect[2:]).get_width(), c.image.spread(*c.rect[2:]).get_height())])
        for c in board.cards.values() if c.rect is not None and c.rect[0] + c.rect[2] > shift and c.rect[0] < shift + w]))
    widget_board._draw(board, snap, scroll)
widget_board.Board._dots = note
"""


def saved(pages):
    return {"version": 1, "pages": [[dict(zip(("id", "type", "x", "y", "w", "h"), (i, i.split("-")[0], *at), strict=True)) for i, *at in p]
                                    for p in pages]}


class Board(Run):
    def put(self, pages):
        """Ezek a widgetek, a mostani hely szerinti saját elrendezésként."""
        self.ui(f"""
import widget_layout as W
b = app.home_board
b.plans = W.Plans.parse({saved(pages)!r}, b.specs, b.plans.rows)
b._sync_cards(); b.go_to(0, animate=False)
""")
        self.calm()

    def apps(self, bar, wait=0.0):
        self.ui(f"L.SETTINGS['display']['bar_apps'] = {bar}; app.dock.moved(True)")
        time.sleep(wait)

    def rows(self):
        return self.ui("[app.home_board.plans.rows, round(app.home_board._grid.step_y - app.home_board._grid.gap)]")

    def spots(self):
        return {int(n): v for n, v in self.ui(SPOTS).items()}

    def file(self):
        with open(os.path.join(self.st.cfg, "widgets.json"), encoding="utf-8") as f:
            return f.read()

    def calm(self):
        """Semmi nem mozog, és minden kártya a helyén, a saját méretű képével van."""
        return wait_for(lambda: self.ui("""(lambda b: not b.moving() and b._switch is None and b.app.dock_wrap.get_opacity() == 1.0 and all(
            c.rect == c.goal and c._still is None and c.image.settled() and [c.image.texture.get_width(), c.image.texture.get_height()] == list(c.size[2:])
            for c in b.cards.values() if c.active))(app.home_board)"""), 12)


def kep(r):
    for bar, name in ((True, "savon"), (False, "kezdolapon")):
        r.apps(bar, 1.5)
        r.put(CLOCKS[:1])
        r.shot(name, 1.0)
        rows, high = r.rows()
        check(rows == (5 if bar else 4), f"{name}: {rows} sor, egy kocka {high} képpont magas")
    r.ui("app.home_board.start_arranging()")
    r.shot("rendezes-kezdolapon", 1.2)
    r.ui("app.home_board.finish()")
    r.apps(True, 1.5)
    r.ui("app.home_board.start_arranging()")
    r.shot("rendezes-savon", 1.2)
    r.ui("app.home_board.finish()")
    time.sleep(0.5)
    check(r.calm(), "a rendezés után minden a helyén")


def film(r):
    r.apps(True, 1.0)
    r.put([[("clock-1", 0, 0, 4, 2), ("clock-2", 4, 3, 4, 2), ("clock-3", 0, 2, 3, 3)]])
    r.ui("import widget_board; widget_board.GLIDE_S = 0.9")
    for bar, name in ((False, "sav-kezdolap"), (True, "kezdolap-sav")):
        r.apps(bar)
        made, t0 = [], time.monotonic()
        while time.monotonic() - t0 < 4.5:
            p = f"{r.a.out}/{r.tag}-{name}-{len(made):02}.png"
            r.st.sh("grim", p)
            made.append((f"{name} {round((time.monotonic() - t0) * 1000)} ms", p))
            time.sleep(0.1)
        pick = [made[round(i * (len(made) - 1) / 11)] for i in range(12)]
        sheet(pick, f"{r.a.out}/{r.tag}-film-{name}.png", cols=4, width=640)
        for _name, p in made:
            os.unlink(p)
        check(r.calm(), f"{name}: a végén minden a helyén")


def frames_ok(r, what, start=0):
    """A felvett képkockák: amíg a régi kép áll, semmi nem mozdul; utána minden kép a végső méretű és arányos."""
    frames = r.ui("L._frames")[start:]
    bad, held, moved = [], 0, 0
    for _t, _rows, cards in frames:
        for name, rect, still, tex, size, drawn in cards:
            if still:
                held += 1
                continue
            moved += 1
            if tex != size:
                bad.append(f"{name}: {tex} a {size} helyett")
            elif abs(drawn[0] / drawn[1] - tex[0] / tex[1]) > 0.006 * tex[0] / tex[1] or drawn[0] < rect[2] - 0.6 or drawn[1] < rect[3] - 0.6:
                bad.append(f"{name}: {tex} → {drawn}, a kártya {rect}")
    steps = [b[0] - a[0] for a, b in zip(frames, frames[1:], strict=False)]
    check(frames and not bad, f"{what}: {len(frames)} képkocka, ebből várakozó kártya {held}, mozgó {moved}; hibás: {bad[:3] or 'nincs'}")
    return steps


def kocka(r):
    r.ui(RECORD)
    layouts = {"két óra": CLOCKS[:1], "összenyomódó": [[("clock-1", 0, 0, 8, 2), ("clock-2", 0, 2, 4, 3), ("clock-3", 4, 2, 4, 3)]],
               "átkerülő": [[("clock-1", 0, 0, 8, 4), ("clock-2", 0, 4, 4, 1), ("clock-3", 4, 4, 4, 1)], [("clock-4", 0, 3, 4, 2)]]}
    for name, pages in layouts.items():
        r.apps(True, 1.0)
        r.put([[]])
        r.ui(f"import widget_layout as W; b = app.home_board; b.plans = W.Plans(5); b.plans.view.pages = "
             f"[[W.Item(i, 'clock', x, y, w, h, (2, 1)) for i, x, y, w, h in p] for p in {pages!r}]; b.plans.rearranged(); b._sync_cards()")
        r.calm()
        was = r.spots()
        gaps, waits = [], []
        for bar in (False, True) * 4:
            r.ui("L._frames.clear(); L._t0 = time.monotonic()")
            r.apps(bar, 1.3)
            gaps += frames_ok(r, f"{name} → {'sáv' if bar else 'Kezdőlap'}")
            got = [t for t, _n, cards in r.ui("L._frames") if not any(c[2] for c in cards)]
            waits.append((got[0] - r.ui("L._t0")) * 1000 if got else 0)
        check(r.spots() == was, f"{name}: nyolc váltás után minden pontosan a régi helyén")
        print(f"    indulásig {statistics.median(waits):.0f} (legfeljebb {max(waits):.0f}) ms, képkocka közép "
              f"{statistics.median(gaps) * 1000:.1f} ms, 25 ms fölötti {sum(g > 0.025 for g in gaps)} / {len(gaps)}", flush=True)


b = "app.home_board"


def begin(r):
    """Két oldal widgettel a sávos rácson. Visszaad egy ellenőrzést: a helyek és a fájl azóta változatlan-e."""
    r.apps(True, 1.0)
    r.put(CLOCKS)
    return unchanged(r)


def unchanged(r):
    r.ui(f"{b}.store.save({b}.plans); {b}.store.flush(3)")
    base, text = r.spots(), r.file()
    return lambda what: check(r.calm() and r.spots() == base and r.file() == text, f"{what}: a helyek és a fájl változatlan")


def lapozas(r):
    same = begin(r)
    for _ in range(9):                                      # gyors oda-vissza
        r.apps(False, 0.06)
        r.apps(True, 0.05)
    same("gyors oda-vissza")
    r.ui(f"{b}.go_to(1)")
    time.sleep(0.8)
    r.apps(False, 0.8)
    check(r.ui(f"[{b}.page, {b}.scroll]") == [1, 1.0], "a második oldalon váltva ott is marad")
    r.shot("masodik-oldal", 0.3)
    r.apps(True, 0.8)
    r.ui(f"{b}.go_to(0)")
    r.apps(False, 0.02)                                     # lapozás közben
    r.apps(True, 0.1)
    same("lapozás közben")
    x0, y = stage.W * 0.7, stage.H * 0.75
    r.ptr.move(x0, y)
    r.ptr.button(1)
    for i in range(1, 9):                                   # ujjal félig ellapozva
        r.ptr.move(x0 - i * stage.W * 0.04, y)
        time.sleep(0.02)
    r.apps(False, 0.3)
    r.ptr.move(x0 - stage.W * 0.4, y)
    r.ptr.button(0)
    time.sleep(0.8)
    check(r.ui(f"{b}.page") == 1 and r.calm(), "ujjal lapozás közben: a lapozás befejeződik")
    r.apps(True, 0.5)
    r.ui(f"{b}.go_to(0)")
    same("ujjal lapozás után")


def rendezes(r):
    begin(r)
    base = r.spots()
    r.ui(f"{b}.start_arranging()")                          # rendezés, húzás közben
    time.sleep(0.8)
    rect = r.ui(f"list({b}.cards['clock-2'].rect)")
    top = r.ui(f"{b}.translate_coordinates(app.win, 0, 0)")[1]
    x, y = rect[0] + rect[2] / 2, top + rect[1] + rect[3] / 2
    step = r.ui(f"[{b}._grid.step_x, {b}._grid.step_y]")
    r.ptr.move(x, y)
    r.ptr.button(1)
    for i in range(1, 11):
        r.ptr.move(x, y + i * step[1] / 10)
        time.sleep(0.02)
    r.apps(False, 0.4)
    check(r.rows()[0] == 5 and r.ui(f"{b}._drag is not None"), "húzás közben a rács még a régi")
    r.ptr.button(0)
    time.sleep(0.8)
    got = r.spots()
    check(r.rows()[0] == 4 and got[5]["clock-2"] == [0, 4, 3, 4, 2] and got[4] == base[4], f"elengedés után vált, a húzás megmaradt: {got[5]['clock-2']}")
    r.shot("huzas-utan-rendezes", 0.3)
    r.ui(f"{b}.finish()")
    time.sleep(0.6)
    check(r.calm() and r.ui("[app.dock_wrap.get_visible(), app.dock_wrap.get_opacity()]") == [True, 1.0], "a rendezés végén az appsor a Kezdőlapon")
    r.ui(f"{b}.start_arranging()")
    time.sleep(0.6)
    r.apps(True, 0.8)
    check(r.ui("app.dock_wrap.get_visible()") and r.rows()[0] == 5, "rendezés közben a sávra: a tálca helye marad")
    r.shot("rendezes-kozben-savra", 0.3)
    r.ui(f"{b}.finish()")
    time.sleep(0.6)
    check(not r.ui("app.dock_wrap.get_visible()") and r.calm(), "a rendezés végén az üres hely eltűnik")
    same = unchanged(r)

    r.ui("L.SETTINGS['display']['animations'] = False")     # animáció nélkül
    r.ui(RECORD)
    r.apps(False, 0.5)
    frames_ok(r, "animáció nélkül")
    places = {json.dumps([c[1] for c in cards]) for _t, _n, cards in r.ui("L._frames")}
    check(len(places) <= 2, f"animáció nélkül nincs köztes hely ({len(places)})")
    r.apps(True, 0.5)
    r.ui("L.SETTINGS['display']['animations'] = True")
    same("animáció nélkül")


def takaras(r):
    same = begin(r)
    r.ui(RECORD)
    r.live()                                                # app mögött
    r.open(0)
    check(not r.ui(f"{b}.alive"), "app mögött a tábla áll")
    for to in (False, True, False):
        r.apps(to, 0.6)
        r.ui("L._frames.clear()")                           # ami az app alatt készült, azt senki nem látta
        r.st.sh("wlrctl", "toplevel", "minimize", "app_id:pth-proba-a", check=False)
        time.sleep(1.2)
        frames_ok(r, f"app mögött váltva ({'sáv' if to else 'Kezdőlap'}), előkerüléskor")
        places = {json.dumps([c[1] for c in cards]) for _t, _n, cards in r.ui("L._frames")}
        check(len(places) == 1 and r.calm(), "előkerüléskor már semmi nem mozdul")
        r.st.sh("wlrctl", "toplevel", "focus", "app_id:pth-proba-a", check=False)
        time.sleep(1.0)
    r.st.sh("wlrctl", "toplevel", "close", "app_id:pth-proba-a", check=False)
    r.apps(True, 1.5)
    same("app mögött")

    r.ui("app.open_settings('megjelenes')")                 # a valódi kapcsoló
    time.sleep(0.8)
    r.ui("L._frames.clear()")
    r.ui("app.settings_frame._bar_apps_set(False)")
    time.sleep(0.4)
    r.ui("app.nav.go_home(reason='proba')")
    time.sleep(1.0)
    frames_ok(r, "a Beállításokban váltva")
    check(r.rows()[0] == 4 and r.calm(), "a Beállításokból visszatérve 4 sor")
    r.apps(True, 0.8)
    same("a Beállításokban váltva")


def ablak(r):
    same = begin(r)
    check(wait_for(lambda: r.ui(f"{b}.cards['clock-1'].opens()"), 15), "az óra részletablaka nyitható")
    time.sleep(2)
    opened = f"{b}.window is not None and {b}.window.start is not None and not {b}.window.busy()"
    for bar in (False, True):
        name = "sáv" if bar else "Kezdőlap"
        r.ui(f"{b}.open_window({b}.cards['clock-1'])")
        check(wait_for(lambda: r.ui(opened), 5), "kinyílt")
        r.apps(bar, 0.8)
        check(r.ui(opened), f"{name}: váltáskor az ablak nyitva marad")
        r.shot(f"ablak-{'savon' if bar else 'kezdolapon'}", 0.1)
        r.ui(f"{b}.close_window()")
        check(wait_for(lambda: r.ui(f"{b}.window is None"), 3) and r.calm(), f"{name}: a kártya új helyére csukódik")
        r.ui(f"{b}.open_window({b}.cards['clock-1'])")
        time.sleep(0.15)
        r.apps(not bar, 0.05)                               # nyílás, majd csukódás közben
        r.ui(f"{b}.close_window()")
        time.sleep(0.1)
        r.apps(bar, 0.5)
        check(wait_for(lambda: r.ui(f"{b}.window is None"), 3) and r.calm() and r.ui(f"{b}.cards['clock-1'].get_opacity()") == 1.0,
              f"{name}: nyíló és csukódó ablaknál is a helyére ér")
    same("részletablak")


def tartalek(r):
    same = begin(r)
    ok = wait_for(lambda: r.ui("app.bar.linked"), 5)        # a sáv újraindul, majd a tartalék jön
    r.ui("L._rows = []; import widget_board; _was = widget_board.Board.dock_moved; "
         "widget_board.Board.dock_moved = lambda self: (L._rows.append(self._rows()), _was(self))[1]")
    os.kill(r.st.bar_pid(), signal.SIGKILL)
    time.sleep(0.3)
    wait_for(lambda: r.ui("app.bar.linked"), 10)
    time.sleep(0.5)
    check(ok and r.ui("L._rows") == [], "a sáv újraindulása alatt a rács nem mozdul")
    for _ in range(3):
        wait_for(lambda: r.ui("app.bar.linked"), 10)
        os.kill(r.st.bar_pid(), signal.SIGKILL)
        time.sleep(0.15)
    check(wait_for(lambda: r.rows()[0] == 4, 15), "a tartalék sávnál 4 sor")
    time.sleep(1.5)
    r.shot("tartalek-sav", 0.3)
    same("tartalék sáv")
    os.unlink(os.path.join(r.st.run, "pi5-touch-home/bar-fallback"))
    os.kill(r.st.bar_pid(), signal.SIGTERM)
    check(wait_for(lambda: r.rows()[0] == 5, 20), "a saját sávval újra 5 sor")
    same("a saját sáv visszatért")


def main():
    parts = {f.__name__: f for f in (kep, film, kocka, lapozas, rendezes, takaras, ablak, tartalek)}
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=parts)
    ap.add_argument("--src", default=f"{HERE}/../src")
    ap.add_argument("--out", default=".")
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0)
    ap.add_argument("--theme", default="dark")
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--settle", type=float, default=4)
    a = ap.parse_args()
    a.tiles = tiles(a.n)
    os.makedirs(a.out, exist_ok=True)
    stage.W, stage.H = map(int, a.mode.split("x"))
    display = {"theme": a.theme, "accent": "mono", "bar_layout": "right", "bar_apps": True}
    with stage.Stage(a.src, settings={"display": display, "tiles": a.tiles}, size=a.size, env={"PTH_DEMO_NO_ICON_NET": "1"}) as st:
        st.write("widgets.json", saved(CLOCKS))
        if a.part == "ablak":
            st.start_ha()
        try:
            parts[a.part](Board(st, a))
        finally:
            for name in ("launcher", "bar"):
                bad = [ln for ln in st.log(name).splitlines() if any(w in ln for w in ("Traceback", "CRITICAL", "Gtk-WARNING", "Error"))]
                if not check(not bad, f"{name} naplója: {bad[:6] or 'tiszta'}"):
                    print(st.log(name)[-3500:])
    print(f"{a.part}: {len(fails)} hiba")
    return bool(fails)


if __name__ == "__main__":
    sys.exit(main())
