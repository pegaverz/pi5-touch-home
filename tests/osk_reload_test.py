#!/usr/bin/env python3
"""A billentyűzet a saját újratöltéseink alatt (a Pi-n, fej nélküli labwc-n, valódi squeekboarddal).

    python3 tests/osk_reload_test.py [eset …]        esetek nélkül mind a `resized` nélkül (az kb. 6 perc), több színpadon egyszerre

Minden váltásnál négy helyzet: a Beállítások van elöl; app van elöl, de nincs fókuszban mező; a mezőnél kézzel becsukták;
nyitva van. Friss koppintás után is a
csukott csukva, a nyitott nyitva marad, a mező szövege és a kurzor megvan, és a labwc újratöltése nem méretezi át az appot.
A `fields` a jelszó- és tokenlapokat járja végig (az első indításét is): megnyitva írhatók, visszalépve semmi nem hozza
vissza a billentyűzetet; a `queue` két azonnal egymás után küldött parancsot; a `places` a teljes, félre tett és negyedes
ablakot minden felületméretben; a `resized` a jelszólapokat méret- és felbontásváltás után. FullHD-n: `PTH_STAGE=1920x1080`."""
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from stage import Stage, wait_for  # noqa: E402

SF = "app.settings_frame."
WATCH_S = 2.2


def accent(st):
    st.launcher(SF + "_accent_set('cobalt' if L.pth_design.accent() != 'cobalt' else 'petrol')")


def theme(st):
    st.launcher(SF + "_theme_set('dark' if app.current_ds_theme() != 'dark' else 'light')")


def auto_theme(st):
    """Napkelte és napnyugta: az automatikus téma az órát követi, a percenkénti frissítésből vált."""
    st.launcher("import datetime\n"
                "L.SETTINGS.setdefault('display', {})['theme'] = 'auto'\n"
                "_h = 0 if app.current_ds_theme() == 'light' else 12\n"
                "L.now = lambda: datetime.datetime.now().astimezone().replace(hour=_h, minute=30)\n"
                "app._recolor(); app.current_ds_theme()")


def labwc(st):
    st.sh("labwc", "--reconfigure")


def tiles(st):
    st.sh("python3", f"{st.src}/display.py", "prepare")
    labwc(st)


def bar(st):
    st.launcher("app.bar.send(quit=True)")          # a felügyelője azonnal újat indít


def nav_align(st):
    st.launcher(SF + "_bar_layout_set('left' if app.current_bar_layout() != 'left' else 'right')")


def variant(st):
    st.launcher(SF + "_kb_set('center' if L.pth_ds.pth_osk_layout.variant() != 'center' else 'wide')")


def update(st):
    """Frissítés után a közvetítő és a sáv is újraindul."""
    st.launcher("app.bar.send(quit=True)")
    st.procs["osk"].terminate()
    st.procs["osk"].wait(5)
    st.start_osk()


def scale(st):
    st.scale = 1.1 if getattr(st, "scale", 1.0) == 1.0 else 1.0
    st.sh("python3", f"{st.src}/display.py", "scale", str(st.scale))


def mode(st):
    """Felbontás: próba, majd visszaállítás."""
    st.sh("python3", f"{st.src}/display.py", "set", "1920x1080")
    time.sleep(0.8)
    st.sh("python3", f"{st.src}/display.py", "revert")


CASES = {f.__name__: f for f in (accent, theme, auto_theme, labwc, tiles, bar, nav_align, variant, update, scale, mode)}
RESTARTS = ("update",)              # itt maga a billentyűzet folyamata áll le: rövid időre eltűnik, de visszajön
KEEPS_SIZE = ("accent", "theme", "auto_theme", "labwc", "tiles", "variant")
ENTRY, ELSEWHERE = (600, 97), (600, 300)


FOCUS = "app.win.get_focus() is not None"


def fields(st):
    """(megnevezés, rendben van-e) párok. A próbaablak előbb lekerül: ha a lap egy app fölött nyílik, az átmenet vége még
    elveszi a fókuszt, a lap pedig csak utána látszik, ujjal addig nem lehet megnyitni a jelszólapot."""
    st.sh("wlrctl", "toplevel", "minimize", "title:Próba")
    time.sleep(0.8)
    net, svc = (f"app.settings_frame.cats['{c}']['impl']" for c in ("halozat", "szolgaltatasok"))
    arm = f"L.pth_ds.arm_entry({svc}.tok_entry, L.set_osk_visible)"          # ezt koppintás nyitja
    for name, page, opens in (("WiFi-jelszó", "halozat/wifi", f"{net}._open_password('Minta')"),
                              ("SMB-jelszó", "szolgaltatasok/smb", f"{svc}._smb_ask(True)"),
                              ("token", "szolgaltatasok/bemondasok", f"{SF}push('token'); {arm}")):
        st.launcher(f"app.open_settings('{page}')")
        time.sleep(0.4)
        st.launcher(opens)
        yield f"{name}, megnyitva", wait_for(st.osk_open, 3) and st.launcher(FOCUS)
        st.launcher(SF + "back()")
        yield f"{name}, visszalépve", wait_for(lambda: not st.osk_open(), 3) and not st.launcher(FOCUS)
        time.sleep(0.4)
        for change in (theme, accent, variant):
            change(st)
            end, seen = time.monotonic() + 1.5, set()
            while time.monotonic() < end:
                seen.add(st.osk_open())
                time.sleep(0.015)
            yield f"{name}, visszalépve, {change.__name__}", seen == {False} and not st.launcher(FOCUS)
    st.launcher("w = app.first_run; w.draft = dict(L.SETTINGS); w._start_gen = 1; w._start_steps(1, False)")
    time.sleep(0.6)
    yield "első indítás, magától csukva", not st.osk_open() and not st.launcher(FOCUS)
    st.launcher("w._fr_wifi_pick('Minta', True)")
    yield "első indítás, hálózat kiválasztva", wait_for(st.osk_open, 3) and st.launcher(FOCUS)
    st.launcher("w._fr_pw_cancel()")
    yield "első indítás, mégse", wait_for(lambda: not st.osk_open(), 3) and not st.launcher("w.fr_pw_entry.get_can_focus()")


def queue(st):
    """Két parancs, mielőtt a közvetítő bármelyiket olvasná: mindkettő érvényes."""
    st.sh("wlrctl", "toplevel", "activate", "title:Próba")
    time.sleep(0.4)
    for first, last, want in (("show", "launcher_hide", True), ("hide", "launcher_hide", False), ("show", "restyle", True), ("panel", "restyle", False)):
        st.procs["osk"].send_signal(signal.SIGSTOP)
        sent = st.launcher(f"[L.pth_osk.send_osk_ctl(c) for c in ('{first}', '{last}')]")
        st.procs["osk"].send_signal(signal.SIGCONT)
        yield f"{first} + {last}", sent == [True, True] and wait_for(lambda w=want: st.osk_open() == w, 3)
        time.sleep(1.2)


PLACES = (("teljes", 'action name="Maximize"'), ("bal fél", 'action name="SnapToEdge" direction="left"'),
          ("jobb fél", 'action name="SnapToEdge" direction="right"'), ("bal alsó negyed", 'action name="SnapToEdge" direction="down-left"'),
          ("jobb alsó negyed", 'action name="SnapToEdge" direction="down-right"'))


def places(st):
    """A nyitott billentyűzet fölé tett ablak egy képpontot se mozduljon: teljes, félre tett és negyedes, minden felületméretben."""
    rc = os.path.join(st.env["PTH_TPL"], "labwc/rc.xml")
    with open(rc, encoding="utf-8") as f:
        text = f.read()
    keys = "".join(f'<keybind key="W-C-A-F{i}"><{act}/></keybind>' for i, (_n, act) in enumerate(PLACES, 6))
    with open(rc, "w", encoding="utf-8") as f:
        f.write(text.replace("</keyboard>", keys + "</keyboard>"))
    ctl = "L.pth_osk.send_osk_ctl('{}')"
    for size in (1.0, 0.9, 1.1, 1.2):
        st.sh("python3", f"{st.src}/display.py", "scale", str(size))
        tiles(st)
        time.sleep(0.8)
        for i, (place, _act) in enumerate(PLACES, 6):
            st.launcher(ctl.format("hide"))
            wait_for(lambda: not st.osk_open(), 3)
            st.sh("wlrctl", "toplevel", "activate", "title:Próba")
            time.sleep(0.4)
            st.sh("wtype", "-M", "logo", "-M", "ctrl", "-M", "alt", "-k", f"F{i}", "-m", "alt", "-m", "ctrl", "-m", "logo")
            time.sleep(0.4)
            before = st.field("[st['win'].get_width(), st['win'].get_height()]")
            st.launcher(ctl.format("show"))
            wait_for(st.osk_open, 3)
            time.sleep(0.6)
            st.field("st['sizes'].clear()")
            for change in (labwc, accent):
                change(st)
                time.sleep(0.7)
            sizes = st.field("st['sizes']")
            yield f"{size}, {place}: {before} → {sizes}", len(sizes) == 1 and sizes[0][0] == before[0] and sizes[0] != [0, 0]


NET, SVC = (f"app.settings_frame.cats['{c}']['impl']" for c in ("halozat", "szolgaltatasok"))
SECRETS = (("WiFi-jelszó", "halozat/wifi", f"{NET}._open_password('Minta')", f"{NET}.pw_entry"),
           ("SMB-jelszó", "szolgaltatasok/smb", f"{SVC}._smb_ask(True)", f"{SVC}.smb_entry"),
           ("token", "szolgaltatasok/bemondasok", f"{SF}push('token'); L.pth_ds.arm_entry({SVC}.tok_entry, L.set_osk_visible)", f"{SVC}.tok_entry"),
           ("Home Assistant", "szolgaltatasok/ha", f"L.pth_ds.arm_entry({SVC}.ha.entry, L.set_osk_visible)", f"{SVC}.ha.entry"))


def resized(st):
    """A jelszólapok minden méretben és felbontáson, a váltás után újraindult felülettel (`PTH_MODES`, `PTH_SIZES`: csak ezek): a
    mezőbe koppintva a billentyűzet elsőre feljön, a mező látszik fölötte. A nyitott lapot érő újabb váltás után (ilyen a
    felbontás próbájának visszaállása) a szöveg megvan, és a billentyűzet magától nem jön fel."""
    hide = "L.pth_osk.send_osk_ctl('hide')"
    for mode_ in (os.environ.get("PTH_MODES") or "1280x720 1920x1080").split():
        w, h = map(int, mode_.split("x"))
        for size in map(float, (os.environ.get("PTH_SIZES") or "0.9 1.0 1.1 1.2").split()):
            st.sh("wlr-randr", "--output", "HEADLESS-1", "--custom-mode", mode_)
            st.write("display.json", {"mode": mode_, "scale_factor": size})
            st.sh("python3", f"{st.src}/display.py", "scale", str(size))
            st.procs["launcher"].terminate()        # a display.py is újraindítja; a sáv magától átméreteződik
            st.procs["launcher"].wait(5)
            os.unlink(st.ctl)
            st.start_launcher()
            live(st)
            st.sh("wlrctl", "toplevel", "minimize", "title:Próba")
            time.sleep(1.5)
            kb = st.launcher(f"L.pth_ds.pth_osk_layout.kb_height({h}, {size})")
            for name, page, opens, ent in SECRETS:
                where = (f"_ok, _r = {ent}.compute_bounds(app.win); "
                         "[_r.get_x(), _r.get_y(), _r.get_width(), _r.get_height(), app.win.get_width(), app.win.get_height()]")

                def tap(where=where, w=w, h=h, kb=kb):
                    x, y, ew, eh, _w, _h = st.launcher(where)
                    st.touch(x + ew / 3, y + eh / 2, size=(w, h))
                    up = wait_for(st.osk_open, 3)
                    time.sleep(0.5)
                    _x, y, _ew, eh, _ww, wh = st.launcher(where)
                    return up and 0 <= y and y + eh <= wh - kb, [round(v) for v in (y, y + eh, wh - kb)]
                st.launcher(f"app.open_settings('{page}')")
                time.sleep(0.5)
                st.launcher(opens)
                opened = wait_for(st.osk_open, 3)
                st.launcher(f"{ent}.set_text('alma')")
                st.launcher(hide)
                wait_for(lambda: not st.osk_open(), 3)
                time.sleep(0.5)
                first, at = tap()
                st.launcher(hide)
                wait_for(lambda: not st.osk_open(), 3)
                time.sleep(0.5)
                tiles(st)
                end, seen = time.monotonic() + 1.5, set()
                while time.monotonic() < end:
                    seen.add(st.osk_open())
                    time.sleep(0.02)
                again, at2 = tap()
                text = st.launcher(f"{ent}.get_text()")
                yield (f"{name}, {mode_}, {size}: nyit {opened}, koppintás {first} {at}, váltás után {sorted(seen)} {again} {at2}, {text}",
                       opened and first and again and seen == {False} and text == "alma")
                st.launcher(SF + "back()")
                wait_for(lambda: not st.osk_open(), 3)


CHECKS = {f.__name__: f for f in (fields, queue, places, resized)}
STATES = ("Beállítások elöl", "nincs mező", "kézzel becsukva", "nyitva")


def prepare(st, state):
    st.sh("wlrctl", "toplevel", "minimize" if state == STATES[0] else "activate", "title:Próba")
    time.sleep(0.4)
    ctl = "L.pth_osk.send_osk_ctl('{}')"
    if st.osk_open():
        st.launcher(ctl.format("hide"))
        wait_for(lambda: not st.osk_open(), 3)
        time.sleep(0.5)
    if state == STATES[0]:
        st.touch(*ELSEWHERE)
        return st.osk_open()
    st.field("st['other'].grab_focus()")
    time.sleep(0.4)
    st.touch(*ENTRY)
    if not wait_for(st.osk_open, 1.5):       # a kézi becsukás után a mezőre koppintás önmagában nem mindig nyit
        st.launcher(ctl.format("show"))
        wait_for(st.osk_open, 3)
    time.sleep(0.5)
    if state == "kézzel becsukva":
        st.launcher(ctl.format("hide"))
    elif state == "nincs mező":
        st.field("st['other'].grab_focus()")
        time.sleep(0.4)
        if st.osk_open():                    # a kézzel nyitott a fókusszal együtt nem csukódik be
            st.launcher(ctl.format("hide"))
    if state != "nyitva":
        wait_for(lambda: not st.osk_open(), 3)
        time.sleep(0.5)
        st.touch(*ELSEWHERE)
    return st.osk_open()


def spread(names, stages=5):
    """Az esetek szétosztása külön próbaindítókba; 1, ha bármelyik hibás."""
    runs = [subprocess.Popen([sys.executable, f"{HERE}/probe.py", "--limit", "400", "--", sys.executable, __file__, *part],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
            for part in (names[i::stages] for i in range(stages)) if part]
    for p in runs:
        out = p.communicate()[0]
        print("".join(ln for ln in out.splitlines(True) if p.returncode not in (0, 1) or ln.startswith(("  ", "HIBA"))), end="")
    bad = [p.returncode for p in runs if p.returncode]
    print(f"osk_reload_test: {'HIBA ' + str(bad) if bad else 'OK'}")
    return 1 if bad else 0


def live(st):
    st.launcher("L.os.environ.pop('PTH_TEST', None); app._start_toplevel_monitor()")


def main(names):
    bad = 0
    with Stage(f"{HERE}/../src", settings={"display": {"theme": "light", "accent": "mono"}},
               env={"PTH_DEMO_PAGE": "settings:megjelenes"}) as st:
        st.start_launcher()
        st.env.pop("PTH_TEST")               # innentől a valódi jelzések mennek, a színpadon belül
        st.start_osk()
        live(st)
        st.start_field()
        sys.path.insert(1, st.src)
        import toplevels
        from window_probe import Pointer
        # A wlrctl minden kattintáshoz új egeret hoz létre; ha közben nincs másik, az ablak az elsőt néha meg sem kapja.
        mouse = Pointer(toplevels, os.path.join(st.run, st.env["WAYLAND_DISPLAY"]))
        time.sleep(1)
        for name in names:
            for what, ok in CHECKS[name](st) if name in CHECKS else ():
                bad += not ok
                print(f"  {'OK' if ok else 'HIBA'}: {what}", flush=True)
            for state in () if name in CHECKS else STATES:
                want = state == "nyitva"
                ready = prepare(st, state) == want
                st.field("st['entry'].set_text('alma körte'); st['entry'].select_region(4, 4); st['sizes'].clear()")
                mark, seen = len(st.events()), []
                CASES[name](st)
                if name in RESTARTS:
                    wait_for(lambda w=want: st.osk_open() == w, 6)
                end = time.monotonic() + WATCH_S        # a felbontás próbája maga is mp-ekig tart
                while time.monotonic() < end:
                    seen.append(st.osk_open())
                    time.sleep(0.015)
                text, pos, sizes = st.field("[st['entry'].get_text(), st['entry'].get_position(), st['sizes']]")
                resized = name in KEEPS_SIZE and len(sizes) > 1
                ok = ready and set(seen) == {want} and (text, pos) == ("alma körte", 4) and not resized
                bad += not ok
                print(f"  {'OK' if ok else 'HIBA'}: {name}, {state}", flush=True)
                if not ok:
                    print(f"      előtte jó: {ready}, közben: {sorted(set(seen))}, mező: {text!r} {pos}, méretek: {sizes}")
                    print("\n".join("      " + e[:200] for e in st.events()[mark:] if '"osk"' in e))
        mouse.s.close()
    print(f"{'HIBA' if bad else 'OK'}: {bad} hibás")
    return 1 if bad else 0


if __name__ == "__main__":
    chosen = sys.argv[1:] or [*CASES, *(c for c in CHECKS if c != "resized")]
    sys.exit(main(chosen) if os.environ.get("PTH_PROBE") else spread(chosen))
