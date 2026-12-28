#!/usr/bin/env python3
"""Szivárgáspróba (a Pi-n, a színpadon): sokszori nyitás és zárás, váltás; nő-e közben a felület.

    python3 tests/leak_probe.py [--src MAPPA] [eset …]      esetek nélkül mind, négy színpadon egyszerre

Mintánként (0, 10 %, 25 %, 50 %, 75 %, 100 %) a felület saját memóriája, szálai, nyitott fájljai, élő időzítői, képkocka-
figyelői és Python-objektumai; a labwc és a billentyűzet memóriája. Az első negyed a betöltés, utána a növekedés a hiba:
a 25 % és a 100 % közötti változást írja ki egy körre vetítve."""
import argparse
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, f"{HERE}/unit"]
import _fake_ha  # noqa: E402
import net_probe  # noqa: E402
from stage import Stage, wait_for  # noqa: E402

PANEL = "app.home_panel."
CLOCK = "next(c for c in app.home_board.cards.values() if c.item.kind == 'clock')"
CATS = "for _k in list(app.settings_frame.cats): app.settings_frame.select(_k, animate=False)"
ACCENTS = "[a[0] for a in L.pth_design.pth_theme.ACCENTS]"
# eset: (körök, várakozás mp, előkészítés, a kör lépései)
CASES = {
    "gyorsbeallitasok": (200, 0.24, "", ["app.quick_settings.open()", "app.quick_settings.close()"]),
    # az Időzítő lap: nyitás, pörgetés, indítás és leállítás minden ötödik körben
    "idozito": (200, 0.12, """qs = app.quick_settings
def tekeres(n):
    qs.timer_page.dial.aim((n * 397) % 5999 + 1)
    n % 5 == 0 and (app._timer_start(90) if n % 2 else app._timer_stop())""",
                ["app.quick_settings.open(); app.quick_settings.show_page('timer')",
                 "_t = globals().get('_t', 0) + 1; tekeres(_t)", "app.quick_settings.close()"]),
    # a WiFi, a Bluetooth és a jelszó lap (utánzott nmcli és bluetoothctl), minden ötödik körben más hálózatlistával és kapcsolással
    "halozat": (200, 0.16, """qs = app.quick_settings
def halo(n):
    if n % 5 == 0:
        app.net.nets = {f'Háló {n % 7} {i}': {'signal': 90 - i, 'secured': i % 3 > 0, 'active': i == 0} for i in range(n % 9 + 3)}
        app.net.tell('wifi')
    n % 10 == 0 and app.set_radio('bt', n % 20 == 0)""",
                ["qs.open(); qs.show_page('wifi')", "qs.ask_password('Pince')", "qs.go_back()", "qs.go_back(); qs.show_page('bt')",
                 "_h = globals().get('_h', 0) + 1; halo(_h)", "qs.close()"]),
    # nyitva tartott gyorspanelen lapváltás: nyitás és zárás közben nincs
    "lapvaltas": (200, 0.24, "app.quick_settings.open()", ["app.quick_settings.show_page('sound')", "app.quick_settings.go_back()"]),
    # az Összes app: nyitás, minden harmadik körben keresés a billentyűzet fölött, szűrés és a hosszú nyomás menüje
    "appok": (200, 0.24, """def appok(n):
    p, q = app.apps_panel, app.apps_page
    q.search_entry.set_text('ab'[n % 2])
    n % 3 == 0 and p.raise_for(lambda: None)
    n % 3 == 1 and q.trigger_long_press_demo(0)
    n % 3 == 2 and q.set_filter('linux')""",
              ["app.apps_panel.open()", "_a = globals().get('_a', 0) + 1; appok(_a)", "app.apps_panel.close()"]),
    "otthon": (200, 0.28, "", [PANEL + "open()", PANEL + "close()"]),
    "reszletablak": (200, 0.26, PANEL + "open()",
                     [PANEL + "open_detail(next(k for k in %s_data if %stile_rect(k)))" % (PANEL, PANEL), PANEL + "close_detail()"]),
    "appvalto": (200, 0.24, "", ["app.app_switcher.open()", "app.app_switcher.close()"]),
    "ora": (200, 0.3, "", [f"app.home_board.open_window({CLOCK})", "app.home_board.close_window()"]),
    # a felső sáv: csatlakozás, bontás, megszakadás, másik név, hangerő, a grafikon ki és be
    "felsosav": (200, 0.2, """bar, T = app.topbar, L.pth_topbar
app._poll_status = app._poll_power = app._poll_vnc = app._vol_read = lambda *a, **k: True
for _i in app._polls.values(): GLib.source_remove(_i)
app._polls = {}
def sav(n):
    bar.show('wifi', T.wifi_look(('Konyha', 'Vendégháló', None)[n % 3], 80, 'lost'))
    bar.show('bt', T.bt_look(['Hangszóró', 'Fülhallgató'][:n % 3], 'ok'))
    bar.volume(n * 7 % 101, n % 5 == 0, 'hang')
    bar.status('power', f'Alacsony táp (4,{n % 90 + 10} V)' if n % 4 > 1 else '', 'warn', 'Alacsony táp')
    bar.set_cpu(n % 2)""", ["_s = globals().get('_s', 0) + 1; sav(_s)"]),
    "beallitasok": (200, 0.12, "app.open_settings('kijelzo')", [CATS, "app.settings_frame.select('kijelzo', animate=False)"]),
    # aloldal be és vissza, illetve Kezdőlap és Beállítások közt, a valódi mozgással
    "aloldal": (200, 0.26, "app.open_settings('kezdolap'); _nav = app.settings_frame.impl('kezdolap').nav",
                ["_nav.push('csempe')", "_nav.pop()"]),
    "lapok": (200, 0.27, "", ["app.nav.show_page('settings')", "app.nav.show_page('home')"]),
    "szin": (100, 0.35, "app.open_settings('megjelenes')",
             [f"_n = globals().get('_n', 0) + 1; app.settings_frame._accent_set({ACCENTS}[_n % 5])"]),
    "tema": (50, 0.5, "app.open_settings('megjelenes')",
             ["app.settings_frame._theme_set('dark' if app.current_ds_theme() != 'dark' else 'light')"]),
    "ha": (500, 0.04, "", []),
    # folyamatosan változó színhőmérséklet, közben a lámpa részletablaka nyílik és csukódik
    "fenyszin": (200, 0.27, PANEL + "open(); " + PANEL + "_pick_room('eros')",
                 [PANEL + "open_detail(%spage.keys[0])" % PANEL, PANEL + "close_detail()"]),
}


def proc(pid):
    def read(name):
        with open(f"/proc/{pid}/{name}", encoding="utf-8", errors="replace") as f:
            return f.read()
    roll = read("smaps_rollup")
    kb = {k: int(re.search(rf"^{k}:\s+(\d+)", roll, re.M)[1]) for k in ("Pss", "Private_Dirty")}
    return {"pss": kb["Pss"] / 1024, "saját": kb["Private_Dirty"] / 1024, "fájl": len(os.listdir(f"/proc/{pid}/fd")),
            "szál": len(os.listdir(f"/proc/{pid}/task"))}


def one(src, name):
    rounds, wait, setup, steps = CASES[name]
    with Stage(src, settings={"display": {"theme": "light", "accent": "mono"}}, env={"PTH_STAGE_METER": "1"}) as st:
        house = "tint" if name == "fenyszin" else "panel"
        st.start_ha("--house", house, "--weather", '[{"state": "sunny"}]')
        name == "halozat" and net_probe.Net(st)
        st.start_launcher()
        st.start_osk()
        st.env.pop("PTH_TEST")
        # az időjárást csak az ál-HA adja, a hálózatra semmi nem megy ki
        st.launcher("L.pth_weather.fetch_open_meteo = lambda *a, **k: None; L.os.environ.pop('PTH_TEST'); app._start_toplevel_monitor()")
        if not wait_for(lambda: st.launcher("app.home_panel is not None and app.ha.snapshot['status']") == "connected", 15):
            raise RuntimeError("az ál-HA nem kapcsolódott")
        time.sleep(6)                        # a felület felkészülése (bemelegítés, előre épített lapok)
        if setup:
            st.launcher(setup)
            time.sleep(1)
        lamp = next(k for k in _fake_ha.panel_house().states if k.startswith("light."))

        def sample():
            time.sleep(1.2)
            c = st.launcher("meter.counts()")
            return {**proc(st.procs["launcher"].pid), **c, "labwc": proc(int(st.env["LABWC_PID"]))["saját"],
                    "sáv": proc(st.bar_pid())["saját"]}
        marks = {round(rounds * f): None for f in (0, 0.1, 0.25, 0.5, 0.75, 1)}
        marks[0] = sample()
        for i in range(1, rounds + 1):
            for step in steps:
                st.launcher(step)
                time.sleep(wait)
            if name == "fenyszin":
                for n in range(13, 19):          # az „erős” szoba első hat lámpája
                    st.tell_ha(f'attrs light.t{n:03d} {{"color_temp_kelvin": {2000 + (i * 397 + n * 211) % 4500}}}')
            if name == "ha":
                st.tell_ha(f"state {lamp} {'on' if i % 2 else 'off'}")
                time.sleep(wait)
            if i in marks:
                marks[i] = sample()
        print(f"== {name}: {rounds} kör")
        for i, m in marks.items():
            print(f"  {i:4}  " + "  ".join(f"{k} {v:.1f}" if isinstance(v, float) else f"{k} {v}" for k, v in m.items()))
        a, b = marks[round(rounds * 0.25)], marks[rounds]
        grow = {k: b[k] - a[k] for k in b}
        per = {k: grow[k] * 1024 / (rounds * 0.75) for k in ("saját", "labwc", "sáv")}
        print("  növekedés körönként: " + ", ".join(f"{k} {v:.1f} kB" for k, v in per.items())
              + "; összesen: " + ", ".join(f"{k} {grow[k]:+d}" for k in ("szál", "fájl", "időzítő", "figyelő", "objektum")), flush=True)
        bad = [ln for ln in st.log("launcher").splitlines() if "Traceback" in ln or "CRITICAL" in ln]
        if bad:
            print("  a felület naplójában:", bad[:3])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=f"{HERE}/../src")
    ap.add_argument("--stages", type=int, default=4)
    ap.add_argument("cases", nargs="*")
    a = ap.parse_args()
    names = a.cases or list(CASES)
    if os.environ.get("PTH_PROBE"):
        for name in names:
            one(a.src, name)
        return 0
    runs, code = [], 0
    while names or runs:
        while names and len(runs) < a.stages:
            runs.append(subprocess.Popen([sys.executable, f"{HERE}/probe.py", "--limit", "400", "--", sys.executable, __file__,
                                          "--src", a.src, names.pop(0)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, errors="replace"))
        out = runs[0].communicate()[0]
        rc = runs.pop(0).returncode
        code = code or rc
        print("".join(ln for ln in out.splitlines(True) if rc or ln.startswith(("==", "  "))), end="", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
