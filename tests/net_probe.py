#!/usr/bin/env python3
"""A gyorspanel WiFi és Bluetooth lapja a színpadon, utánzott nmcli-vel és bluetoothctl-lel (a próbaindító alatt).

    python3 tests/probe.py -- python3 tests/net_probe.py --out MAPPA [--mode 1920x1080] [--size 1.2] [--theme dark] MIT…

MIT: kepek (minden állapotról egy kép), mozgas (a lap és a jelszó lap útja lelassítva), kockak (a becsúszás képkockái a
videokártyával), nyugalom (processzoridő nyitás előtt, zárás után, nyitott lappal), app (a jelszó lap egy app fölött: hol a
billentyűzet, és kié a szöveg). A nevek kitaláltak, a gép valódi
hálózatához és eszközeihez semmi nem nyúl."""
import argparse
import json
import os
import stat
import statistics
import sys
import time

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stage  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import fcntl, json, os, sys, time
P = os.environ["PTH_FAKE_NET"]
prog, a = os.path.basename(sys.argv[0]), sys.argv[1:]
line = " ".join(a)
def load():
    with open(P, encoding="utf-8") as f:
        return json.load(f)
def change(fn):
    with open(P, "r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        s = json.load(f); fn(s); f.seek(0); f.truncate(); json.dump(s, f)
s = load()
def act(word, fn):
    time.sleep(s["slow"])
    if word in load()["fail"]:
        print(load()["fail"][word], file=sys.stderr); sys.exit(4)
    change(fn)
if prog == "nmcli":
    if line == "radio wifi": print("enabled" if s["wifi"] else "disabled")
    elif line.startswith("radio wifi"): act("power", lambda s: s.update(wifi=a[-1] == "on", active=s["active"] if a[-1] == "on" else None))
    elif line.endswith("device"):
        print("wifi:" + (("connected" if s["active"] else "disconnected") if s["wifi"] else "unavailable"))
        if s["wired"]: print("ethernet:connected")
    elif "wifi list" in line:
        if line.endswith("yes"): time.sleep(s["slow"])
        s = load()
        if s["wifi"]:
            for n, sig, sec in s["nets"]: print(f"{'*' if n == s['active'] else ' '}:{sig}:{sec}:{n}")
    elif "NAME,UUID" in line:
        for n in s["saved"]: print(f"{n}:u-{n}:802-11-wireless")
    elif "802-11-wireless.ssid" in line: print(a[-1][2:])
    elif "con up" in line: act("up", lambda s: s.update(active=a[-1][2:]))
    elif "con down" in line: act("down", lambda s: s.update(active=None))
    elif "con delete" in line: act("forget", lambda s: (s["saved"].remove(a[-1][2:]), s.update(active=None if s["active"] == a[-1][2:] else s["active"])))
    elif "wifi connect" in line:
        pw = sys.stdin.readline().strip() if "--ask" in a else ""
        if "--ask" in a and pw != "jelszo123":
            time.sleep(s["slow"]); print("Error: Connection activation failed: Secrets were required, but not provided.", file=sys.stderr); sys.exit(4)
        act("up", lambda s: (s["saved"].append(a[-1]), s.update(active=a[-1])))
else:
    want = {"Paired": ("paired", "connected"), "Connected": ("connected",)}
    if a[:1] == ["show"]: print("\tPowered: " + ("yes" if s["bt"] else "no"))
    elif a[:1] == ["power"]: act("power", lambda s: s.update(bt=a[1] == "on"))
    elif a[:1] == ["devices"]:
        for m, (n, st, _i) in s["devs"].items():
            st = "paired" if st == "connected" and not s["bt"] else st
            if st in want.get(a[-1], ("new", "paired", "connected")): print(f"Device {m} {n}")
    elif a[:1] == ["info"]: print("\tIcon: " + s["devs"].get(a[1], ["", "", "x"])[2])
    elif "scan" in a:
        change(lambda s: s.update(scans=s["scans"] + 1)); time.sleep(1.5)
        change(lambda s: s["devs"].update(s["near"])); time.sleep(3)
    elif a[0] in ("connect", "disconnect"):
        act(a[0], lambda s: s["devs"][a[1]].__setitem__(1, "connected" if a[0] == "connect" else "paired"))
    elif a[0] == "remove": act("remove", lambda s: s["devs"].pop(a[1]))
'''
NETS = [["Kertvég", 82, "WPA2"], ["Padlás", 64, "WPA2"], ["Vendégháló", 71, ""], ["Szomszéd 12", 48, "WPA2"], ["Műhely", 33, "WPA3"],
        ["Pince", 18, "WPA2"]]
LONG = [[f"Nagyon hosszú nevű hálózat a harmadik emeletről {i}", 90 - 3 * i, "WPA2" if i % 3 else ""] for i in range(24)]
SPK, EAR, KBD = "AA:00:00:00:00:01", "AA:00:00:00:00:02", "AA:00:00:00:00:03"
DEVS = {SPK: ["Kis hangszóró", "connected", "audio-card"], EAR: ["Fejhallgató", "paired", "audio-headphones"],
        KBD: ["Billentyűzet", "paired", "input-keyboard"]}
NEAR = {"AA:00:00:00:00:04": ["Új hangfal", "new", "audio-card"], "AA:00:00:00:00:05": ["Okosóra", "new", "watch"]}
BASE = {"wifi": True, "bt": True, "wired": False, "active": "Kertvég", "nets": NETS, "saved": ["Kertvég", "Padlás"], "devs": DEVS,
        "near": NEAR, "slow": 0.1, "fail": {}, "scans": 0}
QS = "app.quick_settings."


class Net:
    def __init__(self, st):
        self.st, self.path = st, os.path.join(st.run, "fake-net.json")
        bin_dir = os.path.join(st.run, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        for prog in ("nmcli", "bluetoothctl"):
            with open(f"{bin_dir}/{prog}", "w", encoding="utf-8") as f:
                f.write(FAKE)
            os.chmod(f"{bin_dir}/{prog}", stat.S_IRWXU)
        st.env.update(PATH=bin_dir + ":" + os.environ["PATH"], PTH_FAKE_NET=self.path)
        self.set()

    def set(self, **over):
        with open(self.path + ".new", "w", encoding="utf-8") as f:
            json.dump({**BASE, **over}, f)
        os.replace(self.path + ".new", self.path)

    def get(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def start(self, meter=False):
        self.st.start_launcher()
        self.st.start_osk()
        # a valódi eszközök elérhetetlenek: a felület csak az utánzott parancsokat találhatja meg
        assert self.st.launcher("__import__('shutil').which('nmcli')").startswith(self.st.run), "nem az utánzott nmcli futna"
        self.st.launcher("L.os.environ.pop('PTH_TEST', None); app._start_toplevel_monitor(); app._watch_osk_dbus()")
        self.st.launcher("L.pth_audio.switch_output = lambda *a, **k: (True, '', {})")
        time.sleep(7)           # a felület felkészülése (a lapok sorai, az első lista)

    def page(self, name):
        self.st.launcher(QS + f"open(); {QS}show_page({name!r})")

    def tap(self, page, row, lst=0):
        self.st.launcher(f"{QS}{page}.lists[{lst}].rows[{row}].btn.emit('clicked')")

    def reset(self, **over):
        self.st.launcher(QS + "close(immediate=True); app.net.nets, app.net.saved, app.net.bt_items = {}, {}, []")
        self.set(**over)
        self.st.launcher("app._kesz = False; app.net.refresh_radios(then=lambda: (app.net.wifi_scan(rescan=False), "
                         "app.net.bt_refresh('list'), setattr(app, '_kesz', True)))")
        stage.wait_for(lambda: self.st.launcher("app._kesz and not (app.net.wifi.scanning or app.net.bt.scanning)"), 8)
        time.sleep(0.3)


def shots(st, net, out, tag):
    made = []

    def shot(name, wait=0.7):
        time.sleep(wait)
        path = f"{out}/{tag}-{name}.png"
        st.sh("grim", path)
        made.append((name, path))
    st.launcher(QS + "open()")
    shot("főlap")
    net.reset()
    net.page("wifi")
    shot("wifi", 1)
    net.tap("wifi_page", 0)
    shot("wifi-kinyitva")
    st.launcher(QS + "wifi_page.lists[0].rows[0].forget._tap()")
    shot("wifi-biztosan", 0.3)
    net.reset(slow=1.5, fail={"up": "Error: Timeout expired"})
    net.page("wifi")
    time.sleep(1.8)
    net.tap("wifi_page", 1)
    shot("wifi-csatlakozik", 0.5)
    shot("wifi-hiba", 1.6)
    net.reset(wifi=False)
    net.page("wifi")
    shot("wifi-ki")
    net.reset(nets=[], active=None)
    net.page("wifi")
    shot("wifi-üres")
    net.reset(nets=LONG, active=LONG[5][0], saved=[LONG[5][0]])
    net.page("wifi")
    time.sleep(0.8)
    shot("wifi-sok")
    st.launcher(QS + "wifi_page.scroll.get_vadjustment().set_value(500)")
    shot("wifi-görgetve", 0.3)
    st.launcher(f"{QS}ask_password({LONG[3][0]!r})")
    shot("jelszó", 1.2)
    st.launcher(QS + "pw_page.entry.set_text('rosszjelszo')")
    st.launcher(QS + "pw_page._submit()")
    shot("jelszó-rossz", 1)
    net.reset()
    net.page("bt")
    shot("bt", 2.6)
    net.tap("bt_page", 0)
    shot("bt-kinyitva")
    net.reset(slow=1.5, fail={"connect": "Failed to connect: org.bluez.Error.Failed br-connection-page-timeout"})
    net.page("bt")
    time.sleep(0.5)
    net.tap("bt_page", 1)
    shot("bt-csatlakozik")
    shot("bt-hiba", 1.6)
    net.reset(bt=False)
    net.page("bt")
    shot("bt-ki")
    net.reset(devs={}, near={})
    net.page("bt")
    shot("bt-üres")
    net.reset()
    st.launcher(QS + "close(immediate=True); app.open_settings('halozat/wifi')")
    shot("beáll-wifi", 1)
    st.launcher("app.open_settings('halozat/bluetooth')")
    shot("beáll-bt", 1)
    sheet(made, f"{out}/{tag}.png")


def sheet(made, path, cols=4, width=640):
    pics = [(n, Image.open(p).convert("RGB")) for n, p in made]
    h = round(width * pics[0][1].height / pics[0][1].width)
    rows = -(-len(pics) // cols)
    out = Image.new("RGB", (cols * (width + 6), rows * (h + 24)), "#808080")
    pen = ImageDraw.Draw(out)
    for i, (name, im) in enumerate(pics):
        x, y = i % cols * (width + 6), i // cols * (h + 24)
        out.paste(im.resize((width, h), Image.LANCZOS), (x, y + 20))
        pen.text((x + 4, y + 4), name.encode("ascii", "replace").decode(), fill="black")
    out.save(path)
    print("lap:", path, flush=True)


def motion(st, net, out, tag):
    """A mozgás tízszer lassabban, képenként."""
    net.reset()
    st.launcher(f"L.pth_design.MOTION['subpage'] = 1900; {QS}nav.duration = 1900; {QS}open()")
    time.sleep(0.6)
    for name, step in (("be", QS + "show_page('wifi')"), ("jelszo", QS + "ask_password('Pince')"), ("vissza", QS + "go_back()")):
        st.launcher(step)
        made, t0 = [], time.monotonic()
        while time.monotonic() - t0 < 2.2:
            p = f"{out}/{tag}-m{len(made)}.png"
            st.sh("grim", p)
            made.append((f"{name} {round((time.monotonic() - t0) * 100)} ms", p))
            time.sleep(0.12)
        sheet(made, f"{out}/{tag}-mozgas-{name}.png")
        time.sleep(0.5)


FRAMES = """
class Kockak:
    def __init__(self):
        self.t, self.on = [], True
        qs = app.quick_settings
        def tick(_w, clock):
            self.t.append(clock.get_frame_time())
            return self.on
        qs.panel.add_tick_callback(tick)
K = None
"""


def frames(st, net):
    """Közben mindig rajzoltat, ezért a kimaradt képkocka is látszik; csak a mozgás idejét nézi."""
    net.reset(nets=LONG, active=LONG[5][0], saved=[LONG[5][0]])
    st.launcher(FRAMES)
    print("rajzoló:", st.launcher("type(app.quick_settings.win.get_renderer() or app.win.get_renderer()).__name__"))
    # a Hang lap a mérce: a panel legelső lapváltásának saját ára nála jelenik meg
    steps = {"Hang be": (QS + "open()", QS + "show_page('sound')"), "WiFi be": (QS + "open()", QS + "show_page('wifi')"), "Bluetooth be": (QS + "open()", QS + "show_page('bt')"),
             "vissza": (QS + "open(); " + QS + "show_page('wifi')", QS + "go_back()"),
             "jelszó be": (QS + "open(); " + QS + "show_page('wifi')", QS + f"ask_password({LONG[3][0]!r})"),
             "jelszó vissza": (QS + "open(); " + QS + f"show_page('wifi'); {QS}ask_password('Pince')", QS + "go_back()")}
    for name, (before, step) in steps.items():
        gaps, late, calls = [], [], []
        for _ in range(8):
            st.launcher(before)
            time.sleep(0.9)
            st.launcher("K = Kockak()")
            time.sleep(0.1)
            calls.append(st.launcher(f"import time as _t; K.start = len(K.t); _a = _t.monotonic(); {step}; round((_t.monotonic() - _a) * 1000, 1)"))
            time.sleep(0.4)
            t = st.launcher("(setattr(K, 'on', False), K.t[max(0, K.start - 1):])[1]")
            got = [(b - a) / 1000 for a, b in zip(t, t[1:], strict=False)][:14]
            gaps += got
            late.append(sum(g > 25 for g in got))
            st.launcher(QS + "close(immediate=True)")
            time.sleep(0.15)
        slow = [(i, round(g)) for i, g in enumerate(gaps) if g > 25]
        print(f"   késők helye (kocka, ms): {slow}") if slow else None
        print(f"{name}: {len(gaps)} kocka, közép {statistics.median(gaps):.1f} ms, leghosszabb {max(gaps):.1f} ms, késő {sum(late)} (nyitásonként {late}), a hívás {calls} ms", flush=True)


def idle(st):
    """A felület processzorideje zárt panellel, egy megnyitás és bezárás után, és nyitott, nyugvó lappal."""
    def cpu():
        with open(f"/proc/{st.procs['launcher'].pid}/stat", encoding="utf-8") as f:
            f = f.read().rsplit(")", 1)[1].split()
        return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")
    for name, step in (("még nem volt nyitva", "None"), ("nyitás és zárás után", QS + "open(); " + QS + "show_page('bt')"),
                       ("nyitott WiFi lap", QS + "open(); " + QS + "show_page('wifi')")):
        st.launcher(step)
        time.sleep(7)                               # a keresés lefut
        if name.startswith("nyitás"):
            st.launcher(QS + "close()")
            time.sleep(2)
        a = cpu()
        time.sleep(12)
        print(f"processzor, {name}: {(cpu() - a) / 12 * 100:.2f} %", flush=True)


def over_app(st, net, out, tag):
    """App fölött: a billentyűzet a panel fölött, a szöveg a jelszómezőé, az app mérete marad, és utána nem jön fel neki."""
    net.reset()
    st.start_field()
    time.sleep(1)
    size = st.field("st['sizes'][-1]")
    st.touch(stage.W // 2, 100)
    time.sleep(1.5)
    print("app mezője: billentyűzet", st.osk_open())
    net.page("wifi")
    time.sleep(1)
    print("panel nyitva: billentyűzet", st.osk_open())
    st.launcher(QS + "ask_password('Pince')")
    time.sleep(1.5)
    n = len(st.field("st['sizes']"))
    st.sh("grim", f"{out}/{tag}-app.png")
    print("jelszó lap: billentyűzet", st.osk_open(), "| fókusz a mezőn", st.launcher(QS + "pw_page.entry.get_focus_child() is not None"),
          "| app mérete változatlan", st.field("st['sizes'][-1]") == size and n)
    # a bal oldali betűk egyike a billentyűzeten: a rétege a panel fölött van-e
    kb = st.launcher("L.pth_quick_settings.pth_osk.read_osk_height()")
    y = stage.H - round(56 * st.size * stage.H / 720) - round(kb * 5 / 8)
    st.touch(stage.W // 4, y)
    time.sleep(0.4)
    print("koppintás a billentyűzetre: panel nyitva", st.launcher(QS + "visible"), "| a mező hossza",
          st.launcher(QS + "pw_page.entry.get_text_length() if hasattr(app.quick_settings.pw_page.entry, 'get_text_length') else len(app.quick_settings.pw_page.entry.get_text())"),
          "| az app mezője", repr(st.field("st['entry'].get_text()")))
    st.launcher(QS + "go_back()")
    time.sleep(1)
    print("vissza: billentyűzet", st.osk_open(), "| mező", repr(st.launcher(QS + "pw_page.entry.get_text()")), "| panel", st.launcher(QS + "nav.current()"))
    st.launcher(QS + "close()")
    time.sleep(1.5)
    print("panel zárva: billentyűzet", st.osk_open())
    st.touch(stage.W // 2, 100)
    time.sleep(1.5)
    print("újra az app mezője: billentyűzet", st.osk_open())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=f"{HERE}/../src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", default="1280x720")
    ap.add_argument("--size", type=float, default=1.0)
    ap.add_argument("--theme", default="light")
    ap.add_argument("what", nargs="+", choices=["kepek", "mozgas", "kockak", "nyugalom", "app"])
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    stage.W, stage.H = map(int, a.mode.split("x"))
    tag = f"{a.mode}-{round(a.size * 100)}-{a.theme}"
    st = stage.Stage(a.src, settings={"display": {"theme": a.theme, "accent": "mono"}}, size=a.size)
    st.env["GSETTINGS_BACKEND"] = "keyfile"         # a billentyűzet magassága a beállításból jön
    # a videokártya programjai az élő gépen is megmaradnak a gyorsítótárban; itt a próbák között
    st.env["MESA_SHADER_CACHE_DIR"] = os.path.join(a.out, "mesa")
    with st:
        net = Net(st)
        net.start()
        for what in a.what:
            {"kepek": lambda: shots(st, net, a.out, tag), "mozgas": lambda: motion(st, net, a.out, tag),
             "kockak": lambda: frames(st, net), "nyugalom": lambda: idle(st), "app": lambda: over_app(st, net, a.out, tag)}[what]()
        bad = [ln for ln in st.log("launcher").splitlines() if any(w in ln for w in ("Traceback", "CRITICAL", "Gtk-WARNING", "Error"))]
        print("a felület naplója:", bad[:6] or "tiszta")
    return 0


if __name__ == "__main__":
    sys.exit(main())
