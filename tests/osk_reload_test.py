#!/usr/bin/env python3
"""A billentyűzet a saját újratöltéseink alatt (a Pi-n, fej nélküli labwc-n, valódi squeekboarddal).

    python3 tests/osk_reload_test.py [eset …]        esetek nélkül mind, négy színpadon egyszerre

Minden váltásnál négy helyzet: a Beállítások van elöl; app van elöl, de nincs fókuszban mező; a mezőnél kézzel becsukták;
nyitva van. Friss koppintás után is a
csukott csukva, a nyitott nyitva marad, a mező szövege és a kurzor megvan, és a labwc újratöltése nem méretezi át az appot.
A `fields` a jelszó- és tokenlapokat járja végig (az első indításét is): megnyitva írhatók, visszalépve semmi nem hozza
vissza a billentyűzetet; a `queue` két azonnal egymás után küldött parancsot."""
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
    st.sh("pkill", "-USR2", "-x", "waybar")


def nav_align(st):
    st.launcher(SF + "_nav_align_set('center' if app.current_nav_align() != 'center' else 'left')")


def variant(st):
    st.launcher(SF + "_kb_set('center' if L.pth_ds.pth_osk_layout.variant() != 'center' else 'wide')")


def update(st):
    """Frissítés után a közvetítő és a sáv is újraindul."""
    for name in ("osk", "waybar"):
        st.procs[name].terminate()
        st.procs[name].wait(5)
    st.start_bar()
    st.start_osk()


def scale(st):
    st.scale = 1.1 if getattr(st, "scale", 1.0) == 1.0 else 1.0
    st.sh("python3", f"{st.src}/display.py", "scale", str(st.scale))
    st.start_bar()


def mode(st):
    """Felbontás: próba, majd visszaállítás."""
    st.sh("python3", f"{st.src}/display.py", "set", "1920x1080")
    time.sleep(0.8)
    st.sh("python3", f"{st.src}/display.py", "revert")
    st.start_bar()


CASES = {f.__name__: f for f in (accent, theme, auto_theme, labwc, tiles, bar, nav_align, variant, update, scale, mode)}
RESTARTS = ("update",)              # itt maga a billentyűzet folyamata áll le: rövid időre eltűnik, de visszajön
KEEPS_SIZE = ("accent", "theme", "auto_theme", "labwc", "tiles", "variant")
ENTRY, ELSEWHERE = (600, 97), (600, 300)


FOCUS = "app.win.get_focus() is not None"


def fields(st):
    """(megnevezés, rendben van-e) párok."""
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


CHECKS = {f.__name__: f for f in (fields, queue)}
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


def spread(names, stages=4):
    """Az esetek szétosztása külön próbaindítókba; 1, ha bármelyik hibás."""
    runs = [subprocess.Popen([sys.executable, f"{HERE}/probe.py", "--limit", "150", "--", sys.executable, __file__, *part],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
            for part in (names[i::stages] for i in range(stages)) if part]
    for p in runs:
        out = p.communicate()[0]
        print("".join(ln for ln in out.splitlines(True) if p.returncode not in (0, 1) or ln.startswith(("  ", "HIBA"))), end="")
    bad = [p.returncode for p in runs if p.returncode]
    print(f"osk_reload_test: {'HIBA ' + str(bad) if bad else 'OK'}")
    return 1 if bad else 0


def main(names):
    bad = 0
    with Stage(f"{HERE}/../src", settings={"display": {"theme": "light", "accent": "mono"}},
               env={"PTH_DEMO_PAGE": "settings:megjelenes"}) as st:
        st.start_launcher()
        st.env.pop("PTH_TEST")               # innentől a valódi jelzések mennek, a színpadon belül
        st.start_osk()
        st.launcher("L.os.environ.pop('PTH_TEST'); app._start_toplevel_monitor()")
        st.start_field()
        time.sleep(1)
        for name in names:
            for what, ok in CHECKS[name](st) if name in CHECKS else ():
                bad += not ok
                print(f"  {'OK' if ok else 'HIBA'}: {what}", flush=True)
            for state in () if name in CHECKS else STATES:
                want = state == "nyitva"
                ready = prepare(st, state) == want
                st.field("st['entry'].set_text('alma körte'); st['entry'].select_region(4, 4); st['sizes'].clear()")
                mark, seen, end = len(st.events()), [], time.monotonic() + WATCH_S
                CASES[name](st)
                if name in RESTARTS:
                    wait_for(lambda w=want: st.osk_open() == w, 6)
                    end = time.monotonic() + WATCH_S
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
    print(f"{'HIBA' if bad else 'OK'}: {bad} hibás")
    return 1 if bad else 0


if __name__ == "__main__":
    chosen = sys.argv[1:] or [*CASES, *CHECKS]
    sys.exit(main(chosen) if os.environ.get("PTH_PROBE") else spread(chosen))
