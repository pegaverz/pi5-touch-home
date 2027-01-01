"""Próbaszínpad: a teljes felület egy saját, fej nélküli labwc-n (a próbaindító, tests/probe.py alatt).

    with Stage(src, settings={…}, apps=1) as st:
        st.launcher("app._recolor()")

Saját HOME, saját beállítások, a labwc és a sáv a generált konfigurációval fut, a billentyűzet a valódi közvetítőn át; az
érintést és a felület hívásait a tests/stage_run.py veszi át. Az élő munkamenethez nem nyúl."""
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = map(int, os.environ.get("PTH_STAGE", "1280x720").split("x"))


def ask(path, msg, timeout=40):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(path)
        with s.makefile("rwb") as f:
            f.write(json.dumps(msg).encode() + b"\n")
            f.flush()
            return json.loads(f.readline())


def wait_for(fn, timeout=8.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = fn()
        if got:
            return got
        time.sleep(step)
    return fn()


class Stage:
    def __init__(self, src, settings=None, env=None, renderer="gles2", size=1.0):
        if not os.environ.get("PTH_PROBE"):
            sys.exit("a színpad csak a próbaindító alatt indul: python3 tests/probe.py -- …")
        self.src, self.settings = os.path.abspath(src), settings or {}
        self.run = os.environ["XDG_RUNTIME_DIR"]
        self.home = tempfile.mkdtemp(prefix="home-", dir=self.run)
        self.cfg = os.path.join(self.home, ".config/pi5-touch-home")
        self.procs, self.renderer, self.size = {}, renderer, size
        self.env = dict(os.environ, HOME=self.home, PTH_APP_DIR=self.src, PTH_TPL=os.path.join(self.run, "tpl"),
                        PTH_TEST="1", PTH_TEST_BUS="1", PTH_TEST_MODES="1", PTH_ROOT_HELPER="/bin/false",
                        PTH_DISPLAY=os.path.join(self.src, "display.py"), GSETTINGS_BACKEND="memory",
                        XDG_CONFIG_HOME=os.path.join(self.home, ".config"), XDG_CACHE_HOME=os.path.join(self.home, ".cache"),
                        XDG_DATA_HOME=os.path.join(self.home, ".local/share"), **(env or {}))

    # ---- indítás, leállítás ----
    def spawn(self, name, cmd, **kw):
        with open(os.path.join(self.run, f"{name}.log"), "ab") as log:
            self.procs[name] = subprocess.Popen(cmd, env=self.env, stdout=log, stderr=log, **kw)
        return self.procs[name]

    def log(self, name):
        with open(os.path.join(self.run, f"{name}.log"), encoding="utf-8", errors="replace") as f:
            return f.read()

    def _templates(self):
        with open(os.path.join(self.src, "..", "config.sh"), encoding="utf-8") as f:
            text = f.read()
        for name in ("labwc/rc.xml", "labwc/themerc-override", "labwc/autostart", "labwc/menu.xml", "waybar/config.jsonc"):
            head = next(ln for ln in text.splitlines() if f'"$APP/{name}' in ln and "<<" in ln)
            # a fejléc gombjai a próbált forrásból fussanak, ne a telepítettből
            body = text.split(head + "\n", 1)[1].split("\nEOF\n", 1)[0] + "\n"
            for prog in ("window-size.sh", "nav.py"):
                body = body.replace("/opt/pi5-touch-home/" + prog, os.path.join(self.src, prog))
            path = os.path.join(self.env["PTH_TPL"], name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)

    def __enter__(self):
        for d in (self.cfg, os.path.join(self.home, ".cache/pi5-touch-home"), os.path.join(self.home, ".local/share")):
            os.makedirs(d)
        self.write("display.json", {"mode": f"{W}x{H}", "scale_factor": self.size})
        self.write("settings.json", {"setup_done": True, **self.settings})
        self._templates()
        subprocess.run([sys.executable, os.path.join(self.src, "display.py"), "prepare"], env=self.env, check=True)
        labwc = os.path.join(self.cfg, "labwc")
        with open(os.path.join(labwc, "autostart"), "w", encoding="utf-8") as f:
            f.write('echo "$WAYLAND_DISPLAY $LABWC_PID" > "$XDG_RUNTIME_DIR/sock"\n')
        self.spawn("labwc", ["env", "WLR_BACKENDS=headless", f"WLR_RENDERER={self.renderer}", "WLR_LIBINPUT_NO_DEVICES=1",
                             "labwc", "-C", labwc])
        got = wait_for(lambda: self._sock())
        if not got:
            raise RuntimeError("a labwc nem indult el:\n" + self.log("labwc"))
        self.env["WAYLAND_DISPLAY"], self.env["LABWC_PID"] = got
        self.sh("wlr-randr", "--output", "HEADLESS-1", "--custom-mode", f"{W}x{H}")
        self.start_bar()
        return self

    def _sock(self):
        try:
            with open(os.path.join(self.run, "sock"), encoding="utf-8") as f:
                got = f.read().split()
            return got if len(got) == 2 else None
        except OSError:
            return None

    def __exit__(self, *_exc):
        for p in reversed(self.procs.values()):
            p.send_signal(signal.SIGTERM)
        for p in self.procs.values():
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(self.home, ignore_errors=True)

    def start_ha(self, *args):
        """Ál-Home Assistant a színpad mellé; a felület a kulcsával indul."""
        self.ha_proc = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "unit/_fake_ha.py"), "--port", "0", "--token-file", self.run + "/ha.key", *args],
            env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.procs["ha"] = self.ha_proc
        address = self.ha_proc.stdout.readline().split()[1].rstrip(",")
        with open(self.run + "/ha.key", encoding="utf-8") as f:
            key = f.read()
        self.write("settings.json", {"setup_done": True, **self.settings, "home_assistant_url": address})
        self.write("ha-token.json", {"token": key, "address": address}, mode=0o600)

    def tell_ha(self, line):
        self.ha_proc.stdin.write(line + "\n")
        self.ha_proc.stdin.flush()

    def write(self, name, data, mode=0o644):
        path = os.path.join(self.cfg, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.chmod(path, mode)

    def sh(self, *cmd, check=True):
        return subprocess.run(cmd, env=self.env, check=check, capture_output=True, text=True, timeout=20).stdout

    def start_bar(self):
        """A sáv a valódi felügyelőjével; a futó sáv azonosítója: `bar_pid()`."""
        self.spawn("bar", ["bash", os.path.join(self.src, "bar-run.sh")])
        if not wait_for(self.bar_pid, 15):
            raise RuntimeError("az alsó sáv nem indult el:\n" + self.log("bar"))

    def bar_pid(self):
        """A saját sáv, vagy a tartalék alatt a waybar folyamata; 0, ha egyik sem fut."""
        try:
            with open(os.path.join(self.run, "pi5-touch-home/bar.pid"), encoding="ascii") as f:
                pid = int(f.read())
            os.kill(pid, 0)
            return pid
        except (OSError, ValueError):
            got = subprocess.run(["pgrep", "-x", "waybar"], capture_output=True, text=True, check=False).stdout.split()
            return int(got[0]) if got else 0

    def start_launcher(self):
        self.ctl = os.path.join(self.run, "launcher.sock")
        self.spawn("launcher", [sys.executable, os.path.join(HERE, "stage_run.py"), "launcher", self.src, self.ctl])
        if not wait_for(lambda: os.path.exists(self.ctl) and self.launcher("bool(app.win and app.win.get_mapped())"), 40):
            raise RuntimeError("a Kezdőlap nem indult el:\n" + self.log("launcher"))

    def start_osk(self):
        path = os.path.join(self.run, "osk.sock")
        if os.path.exists(path):
            os.unlink(path)
        self.osk = path
        self.spawn("osk", [sys.executable, os.path.join(HERE, "stage_run.py"), "osk_proxy", self.src, path])
        if not wait_for(lambda: "sm.puri.OSK0" in self.sh("busctl", "--user", "list", "--no-legend", check=False), 15):
            raise RuntimeError("a billentyűzet nem indult el:\n" + self.log("osk"))

    def start_field(self):
        self.field_ctl = os.path.join(self.run, "field.sock")
        self.spawn("field", [sys.executable, os.path.join(HERE, "stage_run.py"), "field", self.src, self.field_ctl])
        if not wait_for(lambda: os.path.exists(self.field_ctl) and self.field("bool(st.get('win') and st['win'].get_mapped())"), 15):
            raise RuntimeError("a próbaablak nem indult el:\n" + self.log("field"))

    # ---- vezérlés ----
    def _call(self, path, src):
        got = ask(path, src)
        if "error" in got:
            raise RuntimeError(got["error"])
        return got["value"]

    def launcher(self, src):
        return self._call(self.ctl, src)

    def field(self, src):
        return self._call(self.field_ctl, src)

    def touch(self, x, y, hold=0.05, size=None):
        """Koppintás: a közvetítőnek nyers érintés, a labwc-nek virtuális mutató."""
        ev = lambda t, c, v: struct.pack("qqHHi", 0, 0, t, c, v)  # noqa: E731
        w, h = size or (W, H)
        rx, ry = round(x * 1280 / w), round(y * 720 / h)        # a próba érintőképernyőjének felbontása (stage_run.py)
        ask(self.osk, (ev(3, 0x39, 1) + ev(3, 0x35, rx) + ev(3, 0x36, ry) + ev(1, 0x14A, 1) + ev(0, 0, 0)).hex())
        time.sleep(hold)
        ask(self.osk, (ev(3, 0x39, -1) + ev(1, 0x14A, 0) + ev(0, 0, 0)).hex())
        self.sh("wlrctl", "pointer", "move", str(-4 * w), str(-4 * h))
        self.sh("wlrctl", "pointer", "move", str(x), str(y))
        self.sh("wlrctl", "pointer", "click", "left")

    def osk_open(self):
        try:
            with open(os.path.join(self.run, "pi5-touch-home/osk-state.json"), encoding="utf-8") as f:
                return bool(json.load(f)["open"])
        except (OSError, ValueError):
            return False

    def events(self, *cats):
        path = os.path.join(self.home, ".cache/pi5-touch-home/events.log")
        try:
            with open(path, encoding="utf-8") as f:
                rows = [ln.rstrip() for ln in f]
        except OSError:
            return []
        return [r for r in rows if not cats or any(c in r for c in cats)]
