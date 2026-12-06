#!/usr/bin/env python3
"""Pi5 Touch Home – érintőkijelzős kezdőképernyő Raspberry Pi 5-re (labwc alatt).

Kezdőlap: nagy óra, a nap fénysávja (napkelte–napnyugta a megadott helyen),
időzítő, állapotsor (WiFi, hangszóró, hangerő, táp, hőmérséklet) és az appok.
Az alap színe a nap állását követi: éjjel sötét, nappal világos.
Külön oldalak: WiFi, Bluetooth, Rendszer, Összes app.
"""
import datetime
import glob
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

_PERF_T0 = time.perf_counter()
_PERF_ON = os.environ.get("PTH_PERF") == "1"
_PERF_BENCH = os.environ.get("PTH_PERF_BENCH") == "1"

# Hibanapló. A GTK visszahívásokban keletkező hiba nem állítja le a launchert, de
# az Ubuntu hibajelentője (apport) a sys.excepthook-on keresztül "összeomlásként"
# rögzítené. Helyette fájlba írjuk, a Rendszer oldal mutatja.
ERR_LOG = os.path.expanduser("~/.cache/pi5-touch-home/errors.log")


def log_exception(exc_type, exc, tb):
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        sys.stderr.write(text)
    except (OSError, ValueError):
        pass
    try:
        os.makedirs(os.path.dirname(ERR_LOG), exist_ok=True)
        if os.path.exists(ERR_LOG) and os.path.getsize(ERR_LOG) > 256 * 1024:
            os.replace(ERR_LOG, ERR_LOG + ".1")
        with open(ERR_LOG, "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S} "
                    f"(pid {os.getpid()})\n{text}")
    except OSError:
        pass


sys.excepthook = log_exception
threading.excepthook = lambda a: log_exception(a.exc_type, a.exc_value, a.exc_traceback)

# Pi 5 (v3d) + GTK 4.24: az alapértelmezett (vulkan) lassan indul (~2,6 mp) és
# görgetéskor összekeveri az ikonokat; az "ngl"-t GTK 4.24-ben "gl"-re nevezték át.
# A "gl" a leggyorsabb és legalacsonyabb CPU-terhelésű (gi importok előtt kell).
os.environ.setdefault("GSK_RENDERER", "gl")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import android as pth_android  # noqa: E402
import android_sleep as pth_android_sleep  # noqa: E402
import app_filter as pth_app_filter  # noqa: E402
import settings as pth_settings  # noqa: E402

# A méret (--force-device-scale-factor = 1,25 × UI_SCALE) nincs itt: a display.py
# a ~/.chromium-browser.init-be írja, a snap indítója minden indításnál beolvassa
# (az itteni kapcsolók felülírnák, és felbontásváltás után elavulnának).
CHROME = [
    "chromium",
    "--ozone-platform=wayland",
    "--enable-wayland-ime", "--wayland-text-input-version=3",  # billentyűzet magától
    "--touch-events=enabled",
    "--lang=hu", "--accept-lang=hu-HU,hu",                      # magyar oldalak
    "--ignore-gpu-blocklist", "--enable-gpu-rasterization",     # GPU-s rajzolás
    "--enable-zero-copy",
    "--enable-features=IntensiveWakeUpThrottling,QuickIntensiveWakeUpThrottlingAfterLoading",
    # RAM-gyorsítótár a snap privát futásidejű könyvtárában (nem a közös /tmp alatt)
    "--disk-cache-dir=" + os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(),
                                       "snap.chromium", "chromium-cache"),
    "--disk-cache-size=134217728",
]

ANDROID_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "android.py")


def android_app(pkg):
    return ["python3", ANDROID_SCRIPT, "launch", str(pkg)]


def spawn(cmd):
    try:
        subprocess.Popen(cmd, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except FileNotFoundError:
        return False


def build_apps(cfg):
    """Engedélyezett kezdőlap-csempék a settings.json-ból."""
    apps = []
    for tile in cfg.get("tiles", []):
        if not tile.get("enabled", True):
            continue
        name = str(tile.get("name") or "")
        sub = str(tile.get("subtitle") or "")
        ttype = tile.get("type", "webapp")
        state = None
        match = pth_settings.tile_match(tile, cfg)
        if ttype == "webapp":
            url = pth_settings.resolve_tile_url(tile, cfg)
            if not url:
                continue
            cmd = CHROME + [f"--app={url}"]
        elif ttype == "browser":
            url = pth_settings.resolve_tile_url(tile, cfg) or "https://www.google.com"
            cmd = CHROME + [url]
        elif ttype == "android":
            pkg = str(tile.get("package") or "").strip()
            if not pkg:
                continue
            cmd = android_app(pkg)
            state = "android"
            match = None
        elif ttype == "app":
            did = str(tile.get("desktop_id") or "").strip()
            if not did:
                continue
            cmd = ("desktop_id", did)
        elif ttype == "command":
            raw = tile.get("command")
            if isinstance(raw, list) and raw:
                cmd = [str(x) for x in raw]
            elif isinstance(raw, str) and raw.strip():
                cmd = ["sh", "-c", raw]
            else:
                continue
        else:
            continue
        apps.append((name, sub, cmd, state, match))
        if len(apps) >= pth_settings.MAX_TILES:
            break
    return apps


def launch_tile_entry(entry):
    """Elindít egy APPS bejegyzést (parancs lista vagy Gio desktop_id)."""
    cmd = entry[2]
    if isinstance(cmd, tuple) and len(cmd) == 2 and cmd[0] == "desktop_id":
        did = cmd[1]
        try:
            import gi as _gi
            _gi.require_version("Gtk", "4.0")
            from gi.repository import Gdk as _Gdk, Gio as _Gio, GLib as _GLib
            info = _Gio.DesktopAppInfo.new(did)
            if info is not None:
                try:
                    disp = _Gdk.Display.get_default()
                    ctx = disp.get_app_launch_context() if disp else None
                    info.launch([], ctx)
                    return True
                except _GLib.Error:
                    pass
                fname = info.get_filename()
                if fname and shutil.which("gio"):
                    return spawn(["gio", "launch", fname])
        except Exception:  # noqa: BLE001
            pass
        if shutil.which("gtk-launch"):
            return spawn(["gtk-launch", did.removesuffix(".desktop")])
        return False
    return spawn(cmd)


# labwc ablak-azonosító minta (rc.xml identifier attribútum): csak ezek a karakterek mehetnek át
_KEYBIND_MATCH_RE = re.compile(r"[A-Za-z0-9._*-]{1,128}")


def keybinds_xml_for(apps):
    """labwc gyorsbillentyűk (W-1..W-9, W-0, W-minus, W-equal → 1..12 csempe)."""
    from xml.sax.saxutils import quoteattr
    out = []
    for i, (name, _s, _c, _st, match) in enumerate(apps[:pth_settings.MAX_TILES]):
        key = pth_settings.tile_keybind_key(i)
        if not key:
            continue
        if match and not _KEYBIND_MATCH_RE.fullmatch(str(match)):
            # Érvénytelen ablakminta: a gyorsbillentyű csak indít (nem keresi a nyitott ablakot)
            sys.stderr.write(f"pi5-touch-home: a(z) {name!r} csempe ablakmintája érvénytelen "
                             f"({str(match)[:40]!r}), a W-{key} csak indít\n")
            match = None
        if not match:  # mindig a parancs fut (pl. Android: maga indít/vár és hozza előre)
            out.append(f"""    <keybind key="W-{key}" overrideInhibition="yes">
      <action name="Execute" command="python3 /opt/pi5-touch-home/launcher.py --open {i}" />
    </keybind>""")
            continue
        out.append(f"""    <keybind key="W-{key}" overrideInhibition="yes">
      <action name="ForEach">
        <query identifier={quoteattr(match)} />
        <then><action name="Focus" /><action name="Raise" /></then>
        <none><action name="Execute" command="python3 /opt/pi5-touch-home/launcher.py --open {i}" /></none>
      </action>
    </keybind>""")
    return "\n".join(out)


SETTINGS = pth_settings.load()
APPS = build_apps(SETTINGS)

# Gyors CLI ág: labwc gyorsbillentyűk (--keybinds / --open N) a GTK importja nélkül
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] in ("--keybinds", "--open"):
    if sys.argv[1] == "--keybinds":
        print(keybinds_xml_for(APPS))
    elif len(sys.argv) > 2:
        try:
            idx = int(sys.argv[2])
        except ValueError:
            idx = -1
        if 0 <= idx < len(APPS):
            launch_tile_entry(APPS[idx])
    sys.exit(0)

_PERF_T_GI0 = time.perf_counter()
import cairo  # noqa: E402
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, PangoCairo  # noqa: E402
_PERF_T_GI_MS = (time.perf_counter() - _PERF_T_GI0) * 1000.0

# ------------------------------------------------------------------
# BEÁLLÍTÁSOK (settings.json – általános alapértékek, személyes adat nélkül)
# ------------------------------------------------------------------
_PERF_T_MOD0 = time.perf_counter()
import android_ui as pth_android_ui  # noqa: E402
import audio as pth_audio  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import first_run as pth_first_run  # noqa: E402
import perf as pth_perf  # noqa: E402
import power_menu as pth_power_menu  # noqa: E402
import post_update as pth_post_update  # noqa: E402
import preload as pth_preload  # noqa: E402
import services_ui as pth_services_ui  # noqa: E402
import settings_frame as pth_settings_frame  # noqa: E402
import settings_ui as pth_settings_ui  # noqa: E402
import theme as pth_theme  # noqa: E402
import tiles as pth_tiles  # noqa: E402
import updates as pth_updates  # noqa: E402
_PERF_T_MOD_MS = (time.perf_counter() - _PERF_T_MOD0) * 1000.0
pth_perf.install_subprocess_hook()
pth_perf.mark("import_gi", _PERF_T_GI_MS)
pth_perf.mark("import_modules", _PERF_T_MOD_MS)

TIMER_PRESETS = [3, 5, 10, 15, 20, 30]  # perc
ALARM_SECONDS = 30  # a riasztás legfeljebb ennyi ideig szól, utána magától leáll
# A launcher újraindulása (pl. app-frissítés) alatt lejárt időzítő ennyi mp-en belül
# még megszólal; a régebben lejártat csendben eldobjuk.
TIMER_RESUME_GRACE = 600
ALARM_WAV = os.path.expanduser("~/.cache/pi5-touch-home/timer-v1.wav")
LOW_VOLT = 4.80  # e alatt a táp kijelzés figyelmeztet

MODE_FILE = os.path.expanduser("~/.pi5-touch-home-mode")
STATE_PATH = os.path.expanduser("~/.config/pi5-touch-home/state.json")
BOOT_LOG = os.path.expanduser("~/.cache/pi5-touch-home/boots.json")

# Root műveletek (ventilátor, SSD SMART, órajel, SMB): csak ez a segéd fut jelszó nélkül
ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
# vcgencmd rootként: csak a root segéd fix, olvasó lekérdezései (sudoersben nincs nyers vcgencmd)
VCG_ROOT = f"sudo -n {ROOT_HELPER} vcgencmd"
FAN_STEPS = [20, 40, 60, 80, 100]   # kézi fokozatok (%)
FAN_SAFE_TEMP = 75                  # kézi módban e felett (°C) visszavált automatikusra
SPEED_MB = 512                      # SSD sebességmérés mérete

# Kijelző: felbontás és közös felületméret (display.py)
DISPLAY_SCRIPT = os.environ.get("PTH_DISPLAY", "/opt/pi5-touch-home/display.py")
DISPLAY_STATE = os.path.expanduser("~/.config/pi5-touch-home/display.json")
DISPLAY_TRIAL = os.path.expanduser("~/.cache/pi5-touch-home/display-trial.json")
UI_SCALE = 1.0

# A config.sh írja: "<commit> <ÉÉÉÉ-HH-NN>[ modified]"
VERSION_FILE = os.environ.get("PTH_VERSION", "/opt/pi5-touch-home/VERSION")
FW_CONFIG = os.environ.get("PTH_FW_CONFIG", "/boot/firmware/config.txt")

# Órajel (pi5-touch-home-root clock …)
CPU_STEPS = [1800, 2000, 2100, 2200, 2300, 2400, 2500, 2600]
CPU_DEFAULT = 2400
GPU_DEFAULT = 960
GPU_STEPS = [960, 1010, 1060]
CLOCK_DIR = os.environ.get("PTH_CLOCK_DIR", "/var/lib/pi5-touch-home")
CLOCK_KV = CLOCK_DIR + "/clock"
CLOCK_TRIAL = CLOCK_DIR + "/clock-trial"
CLOCK_MSG = CLOCK_DIR + "/clock-message"
TRIAL_STATE = os.path.expanduser("~/.cache/pi5-touch-home/clock-trial.json")
TRIAL_SECONDS = int(os.environ.get("PTH_TRIAL_SECONDS", "600"))
LOAD_START = int(os.environ.get("PTH_LOAD_START", "30"))
LOAD_SECONDS = 120
TRIAL_MAX_TEMP = 80
LOAD_CMDS = {
    "cpu": (["nice", "-n", "10", "stress-ng", "--cpu", "4", "--cpu-method", "all",
             "--verify", "--timeout", f"{LOAD_SECONDS}s", "--quiet"], (0,)),
    "gpu": (["timeout", str(LOAD_SECONDS), "glmark2-es2-wayland", "--off-screen",
             "--run-forever", "-b", "terrain"], (124,)),
}
# ------------------------------------------------------------------

NAPOK = ["hétfő", "kedd", "szerda", "csütörtök", "péntek", "szombat", "vasárnap"]
HONAPOK = ["január", "február", "március", "április", "május", "június",
           "július", "augusztus", "szeptember", "október", "november", "december"]

# Égbolt színe a nap magassága szerint (fok). Ebből lesz a háttér és a fénysáv.
SKY = [(-90, "#090e16"), (-12, "#0b121c"), (-6, "#121d2e"), (-2, "#1f3352"),
       (1, "#4a6380"), (5, "#8396a8"), (12, "#aab7c2"), (30, "#c4cfd8"),
       (90, "#d3dce3")]
COIL = "#ff5b1f"     # időzítő: a forró főzőlap színe
WARN = "#ffcc00"     # táp figyelmeztetés


# ---------------- nap ----------------
def _solar(dt_utc):
    doy = dt_utc.timetuple().tm_yday
    hour = dt_utc.hour + dt_utc.minute / 60 + dt_utc.second / 3600
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    return eqt, decl, hour


def _latlon():
    """A beállított hely (fok), véges és tartományon belüli értékekkel
    (szélesség ±89.9°); hibás értéknél a gyári alapérték."""
    loc = SETTINGS.get("location") or {}
    lat = pth_settings.coord(loc.get("lat"), 89.9)
    lon = pth_settings.coord(loc.get("lon"), 180.0)
    return (47.4979 if lat is None else lat), (19.0402 if lon is None else lon)


def sun_elevation(dt):
    """Nap magassága fokban egy (időzónás) időpontban."""
    lat_d, lon_d = _latlon()
    eqt, decl, hour = _solar(dt.astimezone(datetime.timezone.utc))
    ha = math.radians((hour * 60 + eqt + 4 * lon_d) / 4 - 180)
    lat = math.radians(lat_d)
    cz = (math.sin(lat) * math.sin(decl)
          + math.cos(lat) * math.cos(decl) * math.cos(ha))
    return 90 - math.degrees(math.acos(max(-1.0, min(1.0, cz))))


_SUN_EVENTS_CACHE = {}


def sun_events(day):
    """(napkelte, napnyugta) helyi időben az adott napon, vagy (None, None).

    Napi gyorsítótárban (nap + hely + időzóna szerint): a fénysáv, a napkelte-felirat
    és a Kezdőlap beállítások oldal percenként többször is kéri."""
    lat_d, lon_d = _latlon()
    key = (day, lat_d, lon_d, time.timezone, time.daylight)
    hit = _SUN_EVENTS_CACHE.get(key)
    if hit is None:
        if len(_SUN_EVENTS_CACHE) > 16:
            _SUN_EVENTS_CACHE.clear()
        hit = _SUN_EVENTS_CACHE[key] = _sun_events_calc(day, lat_d, lon_d)
    return hit


def _sun_events_calc(day, lat_d, lon_d):
    noon = datetime.datetime(day.year, day.month, day.day, 12,
                             tzinfo=datetime.timezone.utc)
    eqt, decl, _ = _solar(noon)
    lat = math.radians(lat_d)
    denom = math.cos(lat) * math.cos(decl)
    if abs(denom) < 1e-9:
        return None, None
    c = (math.cos(math.radians(90.833)) - math.sin(lat) * math.sin(decl)) / denom
    if not -1 <= c <= 1:
        return None, None
    ha = math.degrees(math.acos(c))
    base = datetime.datetime(day.year, day.month, day.day,
                             tzinfo=datetime.timezone.utc)
    rise = base + datetime.timedelta(minutes=720 - 4 * (lon_d + ha) - eqt)
    sset = base + datetime.timedelta(minutes=720 - 4 * (lon_d - ha) - eqt)
    return rise.astimezone(), sset.astimezone()


# ---------------- szín ----------------
def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _hex(c):
    return "#" + "".join(f"{round(max(0, min(1, v)) * 255):02x}" for v in c)


def mix(a, b, t):
    a, b = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * t for x, y in zip(a, b)))


def sky_color(elev):
    for (e0, c0), (e1, c1) in zip(SKY, SKY[1:]):
        if elev <= e1:
            return mix(c0, c1, (elev - e0) / (e1 - e0))
    return SKY[-1][1]


def luminance(h):
    def ch(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def now():
    fake = os.environ.get("PTH_NOW")  # csak teszteléshez
    if fake:
        return datetime.datetime.fromisoformat(fake).astimezone()
    return datetime.datetime.now().astimezone()


# ---------------- segédfüggvények ----------------
def run(cmd, timeout=30, input=None):  # noqa: A002
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=input,
                           env=dict(os.environ, LC_ALL="C", LANG="C"))
        return r.returncode, r.stdout, r.stderr
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def _nm_con_uuids():
    rc, out, _ = run(["nmcli", "-t", "-f", "UUID", "con", "show"], 10)
    return set(out.split()) if rc == 0 else None


def wifi_connect(ssid, pw=None, timeout=60):
    """WiFi csatlakozás nmcli-vel (blokkoló, háttérszálból hívd).

    A jelszó nem kerül parancssorba (ott a folyamatlistában bárki látná): az
    `nmcli --ask` titokügynöke a standard bemenetről olvassa. Sikertelen
    próbálkozás után csak az ezzel újonnan létrejött profil törlődik, a korábbi,
    működő profil (ugyanazzal a névvel) megmarad."""
    if not pw:
        return run(["nmcli", "dev", "wifi", "connect", ssid], timeout)
    before = _nm_con_uuids()
    res = run(["nmcli", "--ask", "dev", "wifi", "connect", ssid], timeout, input=pw + "\n")
    if res[0] != 0 and before is not None:
        for uuid in sorted((_nm_con_uuids() or set()) - before):
            run(["nmcli", "con", "delete", "uuid", uuid], 15)
    return res


def wifi_connect_async(ssid, pw, done, timeout=60):
    def worker():
        res = wifi_connect(ssid, pw, timeout)
        GLib.idle_add(done, *res)
    threading.Thread(target=worker, daemon=True).start()


def run_async(cmd, done=None, timeout=30):
    def worker():
        res = run(cmd, timeout)
        if done:
            GLib.idle_add(done, *res)
    threading.Thread(target=worker, daemon=True).start()


_ALARM_WAV_LOCK = threading.Lock()


def make_alarm_wav(path=ALARM_WAV, seconds=ALARM_SECONDS):
    """Kellemes, kéthangú csengő (C6–E6), 2 mp-enként, halkan indul és erősödik.

    Egyetlen fájl, egyetlen lejátszó folyamat: leállításkor azonnal elhallgat.
    Lassú (másodpercekig számol): csak háttérszálon hívható; a zár miatt az indulási
    előkészítés és egy közben induló riasztás nem írja egyszerre a fájlt."""
    if os.path.exists(path):
        return path
    with _ALARM_WAV_LOCK:
        if os.path.exists(path):
            return path
        return _make_alarm_wav_locked(path, seconds)


def _make_alarm_wav_locked(path, seconds):
    import array
    import wave
    sr = 22050
    n = sr * seconds
    buf = array.array("h", [0]) * n
    ring = int(1.2 * sr)
    tw = 2 * math.pi / sr
    for k in range(0, seconds, 2):
        gain = 0.15 + 0.55 * min(1.0, k / 16)      # 16 mp alatt erősödik
        for dt, f in ((0.0, 1046.5), (0.28, 1318.5)):
            s0 = int((k + dt) * sr)
            for i in range(min(ring, n - s0)):
                t = i / sr
                env = (1 - math.exp(-t / 0.004)) * math.exp(-t / 0.30)
                v = math.sin(tw * f * i) + 0.25 * math.sin(tw * 2 * f * i)
                buf[s0 + i] += int(v * env * gain * 12000)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(buf.tobytes())
    os.replace(tmp, path)
    return path


# A snap Chromium a telepített webappok (pl. YouTube Music) .desktop fájlját az
# Asztal mappába teszi, rossz Icon= útvonallal. Átmásoljuk a
# ~/.local/share/applications-be (ott a Gio és a waybar is látja), az ikont a
# ~/.local/share/icons/hicolor alól vesszük.
USER_APPS = os.path.expanduser("~/.local/share/applications")
USER_ICONS = os.path.expanduser("~/.local/share/icons/hicolor")
SYNC_MARK = "X-Pi5TouchHome-Sync=true"


def desktop_dir():
    d = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP)
    return d or os.path.expanduser("~/Desktop")


def sync_webapps():
    src = desktop_dir()
    seen = set()
    try:
        names = [f for f in os.listdir(src)
                 if f.startswith("chrome-") and f.endswith(".desktop")]
    except OSError:
        names = []
    os.makedirs(USER_APPS, exist_ok=True)
    for fn in names:
        try:
            with open(os.path.join(src, fn), encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        stem = fn[:-len(".desktop")]
        icon = next((p for p in (f"{USER_ICONS}/{s}/apps/{stem}.png"
                                 for s in ("128x128", "256x256", "512x512", "48x48"))
                     if os.path.exists(p)), None)
        out = []
        for ln in lines:
            if icon and ln.startswith("Icon="):
                ln = "Icon=" + icon
            if ln != SYNC_MARK:
                out.append(ln)
            if ln == "[Desktop Entry]":
                out.append(SYNC_MARK)
        text = "\n".join(out) + "\n"
        dst = os.path.join(USER_APPS, fn)
        seen.add(fn)
        try:
            with open(dst, encoding="utf-8") as f:
                if f.read() == text:
                    continue
        except OSError:
            pass
        with open(dst + ".tmp", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(dst + ".tmp", dst)
    # a Chromiumból törölt webappok másolata is menjen
    for fn in os.listdir(USER_APPS):
        if fn.startswith("chrome-") and fn.endswith(".desktop") and fn not in seen:
            p = os.path.join(USER_APPS, fn)
            try:
                with open(p, encoding="utf-8") as f:
                    if SYNC_MARK in f.read().splitlines():
                        os.remove(p)
            except OSError:
                pass
    return False


def read_int(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp",
                                   dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        pass


def num(v, digits=1):
    """Magyar tizedesvessző."""
    return f"{v:.{digits}f}".replace(".", ",")


# ---------------- ventilátor (Pi 5 ventilátor-csatlakozó, pwm-fan) ----------------
THERMAL = "/sys/class/thermal/thermal_zone0"


def fan_hwmon():
    for h in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        if "fan" in (read_text(f"{h}/name") or "") and os.path.exists(f"{h}/pwm1"):
            return h
    return None


def fan_state():
    """(van-e, kézi-e, pwm %, fordulat/perc vagy None)"""
    demo = os.environ.get("PTH_DEMO_FAN")  # csak teszteléshez: auto | 0..100
    if demo:
        return (True, False, 0, 0) if demo == "auto" else (True, True, int(demo), 2400)
    h = fan_hwmon()
    if not h:
        return False, False, None, None
    pwm = read_int(f"{h}/pwm1")
    rpm = read_int(f"{h}/fan1_input")
    manual = read_text(f"{THERMAL}/policy") == "user_space"
    return True, manual, (round(pwm * 100 / 255) if pwm is not None else None), rpm


# ---------------- SSD ----------------
def root_disk():
    """A gyökér fájlrendszert hordozó lemez neve (pl. sda), vagy None."""
    _, src, _ = run(["findmnt", "-n", "-o", "SOURCE", "/"], 5)
    src = src.strip()
    if not src.startswith("/dev/"):
        return None
    _, pk, _ = run(["lsblk", "-no", "PKNAME", src], 5)
    pk = pk.strip().splitlines()
    return pk[0].strip() if pk and pk[0].strip() else os.path.basename(src)


def usb_link(disk):
    """(sebesség Mbit/s, illesztő) – az USB eszköz /sys mappáját felfelé keresve."""
    p = os.path.realpath(f"/sys/block/{disk}/device")
    speed = driver = None
    while p.startswith("/sys/devices") and p != "/sys/devices":
        drv = os.path.join(p, "driver")
        if driver is None and os.path.islink(drv):
            name = os.path.basename(os.path.realpath(drv))
            if name in ("uas", "usb-storage"):
                driver = name
        s = read_text(os.path.join(p, "speed"))
        if s and s.replace(".", "").isdigit() and os.path.exists(os.path.join(p, "idVendor")):
            speed = int(float(s))
            break
        p = os.path.dirname(p)
    return speed, driver


def usb_text(speed, driver):
    if not speed:
        return None
    gen = {480: "USB 2 (480 Mbit/s) – lassú!", 5000: "USB 3 (5 Gbit/s)",
           10000: "USB 3.1 (10 Gbit/s)", 20000: "USB 3.2 (20 Gbit/s)"}
    t = gen.get(speed, f"USB {speed} Mbit/s")
    if driver == "usb-storage":
        t += " · usb-storage (UAS nélkül)"
    elif driver == "uas":
        t += " · UAS"
    return t


def _usb_dev(p):
    """Egy /sys USB eszköz adatai."""
    def rt(n):
        return read_text(os.path.join(p, n)) or ""
    try:
        speed = int(float(rt("speed") or 0))
    except ValueError:
        speed = 0
    return {"path": p, "name": os.path.basename(p), "id": f"{rt('idVendor')}:{rt('idProduct')}",
            "product": rt("product"), "speed": speed, "maxchild": rt("maxchild"),
            "cls": rt("bDeviceClass")}


def usb_chain(disk):
    """A lemez USB útja a gyökértől: [vezérlő-gyökér, hub..., eszköz] (sysfs)."""
    p = os.path.realpath(f"/sys/block/{disk}/device")
    chain = []
    while p.startswith("/sys/devices") and p != "/sys/devices":
        if os.path.exists(os.path.join(p, "idVendor")):
            chain.append(_usb_dev(p))
        p = os.path.dirname(p)
    return list(reversed(chain))


def usb_where(disk):
    """Magyar leírás: hol csatlakozik az SSD (sorok listája), és USB 2-n van-e."""
    chain = usb_chain(disk)
    if len(chain) < 2:
        return [], False
    root, dev, hubs = chain[0], chain[-1], chain[1:-1]
    m = re.search(r"xhci-hcd\.(\d+)", root["path"])
    ctrl = f"a Pi {int(m.group(1)) + 1}. USB vezérlője" if m else f"{root['name']} busz"
    bus = "USB 3 busz" if root["speed"] >= 5000 else "USB 2 busz"
    lines = []
    if not hubs:
        lines.append(f"közvetlenül a Pi portjában ({ctrl}, {bus})")
    else:
        for h in hubs:
            # a hub többi eszköze: ha érintő is van rajta, ez a kijelző hubja
            others = []
            for c in sorted(glob.glob(os.path.join(h["path"], h["name"] + ".*"))):
                if ":" in os.path.basename(c) or c in (x["path"] for x in chain):
                    continue
                others.append(read_text(os.path.join(c, "product")) or os.path.basename(c))
            touch = any("touch" in o.lower() for o in others)
            hgen = "USB 2" if h["speed"] < 5000 else "USB 3"
            who = "a kijelző hubján" if touch else "egy hubon"
            lines.append(f"{who} át: {h['product'] or 'hub'} ({h['id']}, {hgen})")
            lines.append(f"  {ctrl}, {bus}")
            if others:
                lines.append("  a hubon még: " + ", ".join(others)[:60])
    slow = dev["speed"] and dev["speed"] < 5000
    if slow:
        if any(h["speed"] < 5000 for h in hubs):
            lines.append("a hub csak USB 2-t tud → ettől lassú (kb. 35 MB/s)")
        lines.append("tipp: tedd a Pi kék USB 3 portjába; nem gyári tápnál")
        lines.append("Y-kábel vagy tápos hub ajánlott")
    return lines, bool(slow)


CPUFREQ = "/sys/devices/system/cpu/cpu0/cpufreq/"


def linux_max_mhz():
    """A Linux plafonja (MHz): cpuinfo_max_freq és scaling_max_freq közül a kisebb."""
    vals = [v for v in (read_int(CPUFREQ + "cpuinfo_max_freq"),
                        read_int(CPUFREQ + "scaling_max_freq")) if v]
    return min(vals) // 1000 if vals else None


def cpu_clock_text(now_mhz, set_mhz):
    """„most 1500 MHz · beállítva 2000 MHz” (+ „(Linux plafon: 1800)”, ha eltér).
    most = vcgencmd measure_clock arm, ha nincs: scaling_cur_freq;
    beállítva = vcgencmd get_config arm_freq."""
    if not now_mhz:
        cur = read_int(CPUFREQ + "scaling_cur_freq")
        now_mhz = cur // 1000 if cur else None
    txt = f"most {now_mhz or '?'} MHz · beállítva {set_mhz or '?'} MHz"
    lim = linux_max_mhz()
    if lim and set_mhz and lim != set_mhz:
        txt += f" (Linux plafon: {lim})"
    return txt


_VERSION_CACHE = None


def version_text():
    """„v0.1.0 (56ee434, 12.03.)” vagy „v0.1.0”, nem commitolt fájloknál „ +módosítva”."""
    global _VERSION_CACHE
    if _VERSION_CACHE is not None:
        return _VERSION_CACHE
    p = (read_text(VERSION_FILE) or "").split()
    if not p:
        _VERSION_CACHE = "ismeretlen (a config.sh még nem írta ki)"
        return _VERSION_CACHE
    mod = "modified" in p or "modositva" in p
    tokens = [t for t in p if t not in ("modified", "modositva", "-")]
    if not tokens or tokens[0] == "ismeretlen":
        _VERSION_CACHE = "ismeretlen" + (" +módosítva" if mod else "")
        return _VERSION_CACHE
    rel = tokens[0] if tokens[0].startswith("v") or "." in tokens[0] else ""
    rest = tokens[1:] if rel else tokens
    commit = ""
    datum = ""
    for t in rest:
        if len(t.split("-")) == 3 and t[:4].isdigit():
            d = t.split("-")
            datum = f"{d[1]}.{d[2]}."
        elif not commit:
            commit = t
    extra = ", ".join(x for x in (commit, datum) if x)
    if rel and extra:
        txt = f"{rel} ({extra})"
    elif rel:
        txt = rel
    elif commit and datum:
        txt = f"{commit} ({datum})"
    else:
        txt = commit or "ismeretlen"
    if mod:
        txt += " +módosítva"
    _VERSION_CACHE = txt
    return _VERSION_CACHE


def read_kv(path):
    d = {}
    for ln in (read_text(path) or "").splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def root_cmd(*args):
    """A root segéd parancssora (teszthez: PTH_ROOT_CMD, pl. egy homokozós másolat)."""
    pre = os.environ.get("PTH_ROOT_CMD")
    return (pre.split() if pre else ["sudo", "-n", ROOT_HELPER]) + [str(a) for a in args]


def mv_text(uv):
    """over_voltage_delta (µV) → „12,5” mV."""
    return num(uv / 1000, 1).replace(",0", "")


def clock_model(t):
    """t = "cpu" | "gpu" → (fokozatok, beállított (config.txt), bevált, következő, kv)."""
    kv = read_kv(CLOCK_KV)
    steps = CPU_STEPS if t == "cpu" else GPU_STEPS
    cur = fw_cfg("arm_freq" if t == "cpu" else "v3d_freq") or (
        CPU_DEFAULT if t == "cpu" else GPU_DEFAULT)
    try:
        ver = int(kv.get(f"{t}_verified", ""))
    except ValueError:
        ver = cur
    nxt = next((v for v in steps if v > ver), None)
    return steps, cur, ver, nxt, kv


def step_note(t, v):
    if t == "cpu":
        return {1800: "mentő fokozat", CPU_DEFAULT: "gyári"}.get(
            v, "túlhúzás" if v > CPU_DEFAULT else "")
    return "gyári" if v == GPU_DEFAULT else f"+{round((v / GPU_DEFAULT - 1) * 100)}%"


def result_text(kv, t, v):
    """A próba eredménye: „max 71 °C · min 4,83 V”."""
    p = kv.get(f"res_{t}_{v}", "").split("/")
    if len(p) < 2:
        return ""
    txt = f"max {p[0]} °C"
    if p[1] not in ("", "-"):
        txt += f" · min {p[1].replace('.', ',')} V"
    return txt


def trial_reason(thr, base, temp):
    """A próba alatt: feszültségesés / lassítás / hő (a root segéd kódja) vagy None."""
    if temp and temp > TRIAL_MAX_TEMP:
        return "temp"
    if thr is None:
        return None
    new = thr & ~base
    if thr & 0x1 or new & 0x10000:
        return "voltage"
    if thr & 0x8 or new & 0x80000:
        return "temp"
    if thr & 0x6 or new & 0x60000:
        return "throttle"
    return None


def boot_id():
    return read_text("/proc/sys/kernel/random/boot_id") or ""


def fw_cfg(key):
    """KEY értéke a config.txt [all] részéből (egész), vagy None."""
    try:
        with open(FW_CONFIG, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    sect, val = "all", None
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("[") and ln.endswith("]"):
            sect = ln[1:-1].strip().lower()
        elif sect == "all" and ln.startswith(key + "="):
            try:
                val = int(ln.split("=", 1)[1].split("#")[0])
            except ValueError:
                pass
    return val


SMART_TYPES = ["auto", "sat", "sntrealtek", "sntjmicron", "sntasmedia"]


def ssd_temp(disk, cfg):
    """SSD hőmérséklet °C: drivetemp (jelszó nélkül), különben smartctl a root segéddel.
    A működő smartctl -d típust megjegyzi (cfg["smart_type"])."""
    for f in glob.glob(f"/sys/block/{disk}/device/hwmon/hwmon*/temp1_input"):
        v = read_int(f)
        if v:
            return v / 1000
    if not os.path.exists(ROOT_HELPER):
        return None
    known = cfg.get("smart_type")
    order = ([known] if known in SMART_TYPES else []) + [t for t in SMART_TYPES if t != known]
    for typ in order:
        _rc, out, _err = run(["sudo", "-n", ROOT_HELPER, "smart", f"/dev/{disk}", typ], 20)
        try:
            t = json.loads(out).get("temperature", {}).get("current")
        except ValueError:
            t = None
        if t:
            cfg["smart_type"] = typ
            return float(t)
    return None


def speed_test(folder, size_mb, progress):
    """Sorrendi írás és olvasás MB/s-ban, véletlen adattal (a tömörítő vezérlő se
    csaljon). Olvasás előtt a fájlt kidobjuk a lapgyorsítótárból (fadvise), így a
    valódi lemezről olvas. A próbafájl a végén törlődik."""
    bs = 4 * 1024 * 1024
    count = size_mb * 1024 * 1024 // bs
    block = os.urandom(bs)
    path = os.path.join(folder, "speedtest.tmp")
    os.makedirs(folder, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            t0 = time.monotonic()
            for i in range(count):
                os.write(fd, block)
                if i % 8 == 0:
                    progress(f"írás… {i * 100 // count}%")
            progress("írás… lemezre ürítés")
            os.fsync(fd)
            w = size_mb / (time.monotonic() - t0)
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)
        fd = os.open(path, os.O_RDONLY)
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            t0 = time.monotonic()
            got = i = 0
            while True:
                b = os.read(fd, bs)
                if not b:
                    break
                got += len(b)
                i += 1
                if i % 8 == 0:
                    progress(f"olvasás… {i * 100 // count}%")
            r = got / 1048576 / (time.monotonic() - t0)
        finally:
            os.close(fd)
        return w, r
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------------- indulási idő ----------------
def _span(txt):
    """systemd időtartam (pl. "1min 2.345s", "870ms") másodpercben."""
    total = 0.0
    for v, unit in re.findall(r"([\d.]+)(min|ms|s|h)", txt):
        total += float(v) * {"h": 3600, "min": 60, "s": 1, "ms": 0.001}[unit]
    return total


def boot_phases():
    """{"kernel": mp, "initrd": mp, "userspace": mp, ...} a systemd-analyze-ből,
    vagy None, ha még nem fejeződött be az indulás."""
    rc, out, _ = run(["systemd-analyze", "time"], 10)
    if rc != 0 or "Startup finished" not in out:
        return None
    first = out.splitlines()[0].split("=")[0]
    return {name: _span(val) for val, name in
            re.findall(r"((?:[\d.]+(?:min|ms|s|h)\s?)+)\((\w+)\)", first)}


def uptime():
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def proc_start(pid):
    """Egy folyamat indulása a kernel indulásától, mp-ben (vagy None)."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return int(fields[19]) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def boot_steps():
    """Az indulás lépései (mp a kernel indulásától): greetd, labwc, launcher."""
    steps = {}
    _, out, _ = run(["systemctl", "show", "greetd.service",
                     "-p", "ExecMainStartTimestampMonotonic"], 5)
    try:
        v = int(out.strip().split("=", 1)[1])
        if v:
            steps["greetd"] = round(v / 1e6, 1)
    except (IndexError, ValueError):
        pass
    for key, pid in (("labwc", os.environ.get("LABWC_PID")), ("launcher", os.getpid())):
        t = proc_start(pid) if pid else None
        if t is not None:
            steps[key] = round(t, 1)
    return steps


def px(v):
    """Full HD-hoz tervezett px méret a mostani felbontáson (UI_SCALE)."""
    return max(1, round(v * UI_SCALE)) if v > 0 else v


def scale_css(css):
    def one(m):
        v = int(m.group(1))
        return f"{px(v) if v >= 0 else -px(-v)}px"
    return re.sub(r"(-?\d+)px", one, css)


_DISP_STATE_CACHE = (None, None)


def display_state():
    global _DISP_STATE_CACHE
    try:
        mt = os.stat(DISPLAY_STATE).st_mtime_ns
    except OSError:
        return {}
    if _DISP_STATE_CACHE[0] == mt and _DISP_STATE_CACHE[1] is not None:
        return _DISP_STATE_CACHE[1]
    data = load_json(DISPLAY_STATE, {})
    _DISP_STATE_CACHE = (mt, data)
    return data


def detect_scale():
    """UI_SCALE a valódi kimenet szélességéből × felhasználói méret."""
    fake = os.environ.get("PTH_SCALE")  # csak teszteléshez
    if fake:
        return float(fake)
    factor = float(display_state().get("scale_factor") or 1.0)
    width = None
    disp = Gdk.Display.get_default()
    if disp:
        mons = disp.get_monitors()
        if mons.get_n_items():
            width = mons.get_item(0).get_geometry().width
    if not width:
        return float(display_state().get("scale") or 1.0)
    return round(width / 1920 * factor, 4)


def iter_children(box):
    child = box.get_first_child()
    while child:
        yield child
        child = child.get_next_sibling()


def clear(box):
    child = box.get_first_child()
    while child:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def label(text="", css=(), xalign=0.0, **kw):
    return Gtk.Label(label=text, css_classes=list(css), xalign=xalign, **kw)


def btn_label(btn, text=None, xalign=0.5):
    """Gomb belső címkéje: sosem feszíti szét az oszlopot."""
    ch = btn.get_child()
    if not isinstance(ch, Gtk.Label):
        ch = Gtk.Label(xalign=xalign)
        btn.set_child(ch)
    if text is not None:
        ch.set_label(text)
    ch.set_xalign(xalign)
    ch.set_ellipsize(Pango.EllipsizeMode.END)
    ch.set_width_chars(1)
    ch.set_max_width_chars(1)
    return ch


def set_osk_visible(visible):
    spawn(["busctl", "--user", "call", "sm.puri.OSK0", "/sm/puri/OSK0",
           "sm.puri.OSK0", "SetVisible", "b", "true" if visible else "false"])


def hm(dt):
    return dt.strftime("%H:%M")


def dur(minutes):
    minutes = max(0, int(round(minutes)))
    h, m = divmod(minutes, 60)
    return f"{h} óra {m} perc" if h else f"{m} perc"


# ---------------- CSS ----------------
STATIC_CSS = """
window, label { font-family: "Ubuntu Sans", sans-serif; }
.mono { font-family: "Ubuntu Sans Mono", monospace; }
button { background-image: none; border: none; box-shadow: none; border-radius: 0;
         padding: 0; min-height: 0; min-width: 0; }

.clock { font-size: 360px; font-weight: 700; font-stretch: condensed;
         letter-spacing: -6px; margin-top: -40px; margin-bottom: -46px; }
.date  { font-size: 46px; font-weight: 500; }
.sun   { font-size: 28px; }

.key   { font-size: 19px; letter-spacing: 2px; }
.vol-btn { font-size: 34px; font-weight: 600; min-height: 80px; }
.val   { font-size: 28px; font-weight: 600; }
.stat  { padding: 10px 24px 12px 24px; min-height: 80px; }
.vnc-live { padding: 10px 20px 12px 20px; min-height: 80px; }
.settings-btn { font-size: 28px; font-weight: 600; padding: 0; min-height: 80px; }
.power-btn { min-width: 88px; min-height: 80px; padding: 0; }
.upd-dot { min-width: 14px; min-height: 14px; border-radius: 999px; }

.app        { padding: 22px 28px; }
.app-name   { font-size: 64px; font-weight: 700; font-stretch: condensed; }
.app-sub    { font-size: 22px; }
.app-compact { padding: 18px 20px; }
.app-compact .app-name { font-size: 50px; }
.app-small  { padding: 12px 18px; }
.app-small .app-name { font-size: 40px; }
.app-small .app-sub  { font-size: 18px; }
.tile-spin  { margin-left: 10px; }
.tile-row   { padding: 8px; }

.t-title    { font-size: 19px; letter-spacing: 2px; }
.t-preset   { font-size: 54px; font-weight: 700; font-stretch: condensed; }
.t-unit     { font-size: 20px; }
.t-big      { font-size: 190px; font-weight: 700; font-stretch: condensed;
              letter-spacing: -4px; margin-top: -30px; margin-bottom: -20px; }
.t-btn      { font-size: 30px; font-weight: 600; padding: 22px 30px; min-height: 80px; }

.page-title { font-size: 64px; font-weight: 700; font-stretch: condensed; }
.back       { font-size: 30px; font-weight: 600; padding: 20px 30px; min-height: 80px; }
.row        { font-size: 32px; padding: 22px 30px; min-height: 80px; }
.status     { font-size: 26px; min-height: 36px; }
.ask-title  { font-size: 64px; font-weight: 700; font-stretch: condensed; }
.ask-count  { font-size: 190px; font-weight: 700; font-stretch: condensed; }
.ask-btn    { font-size: 40px; font-weight: 600; padding: 34px 40px; min-height: 88px; }
.info       { font-size: 28px; }
.info-s     { font-size: 24px; }
.sect       { margin-top: 30px; margin-bottom: 8px; }
.chip       { font-size: 30px; font-weight: 600; padding: 22px 12px; min-height: 80px; }
.opt-val    { font-size: 32px; font-weight: 600; min-width: 190px; }
popover > contents { padding: 6px; border-radius: 0; box-shadow: 0 6px 28px rgba(0,0,0,0.55); }
.modal-backdrop { background: rgba(0, 0, 0, 0.52); }
.modal-panel { padding: 24px; box-shadow: 0 10px 36px rgba(0, 0, 0, 0.55); }
.modal-btn { font-size: 30px; padding: 22px 28px; min-height: 84px; }
.menu-row { padding: 18px 28px; min-height: 88px; }
.menu-title { font-size: 34px; font-weight: 600; }
.menu-arrow { font-size: 40px; font-weight: 400; }
scale.touch-scale { padding: 18px 8px; }
scale.touch-scale trough { min-height: 14px; border-radius: 0; }
scale.touch-scale slider { min-width: 52px; min-height: 52px; margin: -20px 0; border-radius: 0; }
progressbar.upd-progress { font-size: 24px; }
progressbar.upd-progress trough { min-height: 36px; border-radius: 0; }
progressbar.upd-progress progress { min-height: 36px; border-radius: 0; }
.clean-lock { background: #090e16; }
button:disabled label { opacity: 0.45; }
.drawer-btn { padding: 18px 12px; }
.drawer-name{ font-size: 24px; }
passwordentry, entry { font-size: 34px; min-height: 80px; padding: 0 20px; border-radius: 0; }
"""

DYN_CSS = """
window, .page {{ background: {ground}; color: {fg}; }}
label {{ color: {fg}; }}
passwordentry, entry {{ background: {block}; color: {fg}; border: 2px solid {line}; caret-color: {fg}; }}
passwordentry:focus-within, entry:focus-within {{ border-color: {fg}; }}
.dim, .key, .app-sub, .t-title, .t-unit, .status {{ color: {dim}; }}
button {{ background: {block}; color: {fg}; }}
window:not(.no-anim) button {{ transition: background-color 60ms ease, transform 60ms ease; }}
button:hover, button:focus, button:focus-visible {{ background: {block}; outline: none; }}
button:active {{ background: {press}; }}
window:not(.no-anim) button:active {{ transform: scale(0.985); }}
button.on, button.on:hover, button.on:focus, button.on:focus-visible {{ background: {accent}; color: {accent_fg}; }}
button.on label, button.on .dim {{ color: {accent_fg}; }}
button.on:active {{ background: {accent_press}; }}
scale.touch-scale trough {{ background: {line}; }}
scale.touch-scale highlight {{ background: {accent}; }}
scale.touch-scale slider {{ background: {accent}; border: 2px solid {ground}; }}
progressbar.upd-progress trough {{ background: {block}; border: 1px solid {line}; }}
progressbar.upd-progress progress {{ background: {accent}; }}
.clean-lock {{ background: #090e16; }}
.clean-lock label {{ color: #e8edf2; }}
.stat, .stat:hover, .stat:focus, .stat:focus-visible {{ background: transparent; }}
.stat:active {{ background: {block}; }}
.app {{ background: {block}; }}
.app:active {{ background: {press}; }}
.app.on, .app.on:hover, .app.on:focus {{ background: {accent}; color: {accent_fg}; }}
.app.on label, .app.on .app-sub {{ color: {accent_fg}; }}
@keyframes tile-pulse {{
  0% {{ background-color: {block}; }}
  50% {{ background-color: {accent}; }}
  100% {{ background-color: {block}; }}
}}
.app.launching, .app.launching:hover, .app.launching:focus {{ background: {accent}; color: {accent_fg}; }}
.app.launching label, .app.launching .app-sub {{ color: {accent_fg}; }}
window:not(.no-anim) .app.launching {{ animation: tile-pulse 1.1s ease-in-out infinite; }}
window:not(.no-anim) .app.launching label, window:not(.no-anim) .app.launching .app-sub {{ color: {fg}; }}
.app.launch-err, .app.launch-err:hover, .app.launch-err:focus {{ background: {danger}; color: {danger_fg}; }}
.app.launch-err label, .app.launch-err .app-sub {{ color: {danger_fg}; }}
.tile-row {{ background: {block}; }}
.tile-row button:not(.danger):not(.on) {{ background: {press}; }}
.rule {{ background: {line}; min-height: 2px; min-width: 2px; }}
.warn {{ background: {warn}; }}
.warn label {{ color: #111111; }}
.vnc-live, .vnc-live:hover, .vnc-live:focus {{ background: {accent}; color: {accent_fg}; }}
.vnc-live label, .vnc-live .key {{ color: {accent_fg}; }}
.t-run, .t-run label {{ color: {coil}; }}
.t-btn.go {{ background: {coil}; color: #111111; }}
.danger, .danger:hover, .danger:focus {{ background: {danger}; color: {danger_fg}; }}
.danger label {{ color: {danger_fg}; }}
.upd-dot-linux {{ background: {dot_linux}; }}
.upd-dot-app {{ background: {dot_app}; }}
popover > contents {{ background: {ground}; color: {fg}; }}
.modal-panel {{ background: {ground}; color: {fg}; border: 2px solid {line}; }}
window.alarm, window.alarm .page {{ background: {coil}; }}
window.alarm label {{ color: #111111; }}
window.alarm button {{ background: #111111; color: {coil}; }}
window.alarm button label {{ color: {coil}; }}
scrolledwindow, viewport {{ background: transparent; }}
button:disabled, button:disabled label {{ opacity: 0.35; }}
"""


# ---------------- alkalmazás ----------------
class Launcher(Gtk.Application):
    def __init__(self):
        # Tesztpéldány (PTH_TEST / PTH_PERF_BENCH) a futó launcher mellett: ne vegye át a nevét.
        flags = (Gio.ApplicationFlags.NON_UNIQUE
                 if (os.environ.get("PTH_TEST") or _PERF_BENCH)
                 else Gio.ApplicationFlags(0))
        super().__init__(application_id="io.pi5touchhome.Launcher", flags=flags)
        self.win = None
        self._press_reset_roots = set()   # érintés: lenyomás-állapot törlése (lásd lent)
        self._press_releases = 0
        self.dyn = None
        self.colors = {}
        self.timer_end = None      # datetime, ha fut
        self.timer_len = 0         # perc
        self.alarm_on = False
        self.alarm_src = 0
        self.alarm_end_src = 0
        self.alarm_proc = None
        self.volume = None
        self.muted = False
        self.cfg = load_json(STATE_PATH, {})
        self.speed_running = False
        self.disk = None
        self.check_summary = None
        self.clk_sel = {}
        self.clk_armed = False
        self.clk_save_mode = None
        self._clk_models = {}
        self._trial_busy = False
        self._trial_rt = None
        self._load_proc = None
        self._last_clock = None
        self._last_date = None
        self._last_tleft = None
        self._last_status_poll = 0.0
        self._last_power_poll = 0.0
        self._last_vnc_poll = 0.0
        self._band_dirty = False
        self._band_cache = None
        self._drawer_sig = None
        self._drawer_gen = 0
        self.nav_stack = []
        self._active_launch = None
        # Közös jelző: egyszerre csak egy Android indítás / leállítás / ébresztés fusson
        # (Beállítások › Android, Kikapcsolás menü, automatikus indítás)
        self._android_op_busy = False
        self._desk_sync_src = 0
        self._clk_arm_src = 0
        self._vcg_prefix = None
        self._clk_static_cfg = None

    def do_shutdown(self):
        # kilépéskor a háttérfigyelő pactl subscribe folyamata se maradjon árván
        mon = getattr(self, "audio_monitor", None)
        if mon is not None:
            mon.stop(timeout=0.5)
        Gtk.Application.do_shutdown(self)

    # ---------- indulás ----------
    def do_activate(self):
        if self.win:
            self.win.present()
            return
        # Kijelző nélkül (pl. a labwc épp kilépett GNOME-váltáskor, és az autostart
        # hurka még egyszer elindított) a GTK nem tud ablakot nyitni: csendben kilépünk.
        # Korábban itt AttributeError volt (Gtk.Settings.get_default() = None), amit
        # az apport "launcher.py váratlanul leállt" ablakként mutatott a GNOME-ban.
        settings = Gtk.Settings.get_default()
        if Gdk.Display.get_default() is None or settings is None:
            sys.stderr.write("launcher: nincs kijelző (Wayland), kilépés\n")
            self.quit()
            return
        settings.set_property("gtk-application-prefer-dark-theme", False)
        global UI_SCALE
        UI_SCALE = detect_scale()
        _t_css0 = time.perf_counter()
        static = Gtk.CssProvider()
        self._css_load(static, scale_css(STATIC_CSS))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), static, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.dyn = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.dyn, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        # v0.3 dizájnrendszer (design.py / ds.py): mindkét téma egyszerre, .ds alá szűkítve
        pth_ds.init(UI_SCALE)
        self.ds_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.ds_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
        self.apply_design_css()
        _t_css_ms = (time.perf_counter() - _t_css0) * 1000.0
        pth_perf.mark("css_load", _t_css_ms)

        self.win = Gtk.ApplicationWindow(application=self, title="Kezdőképernyő")
        # A dokk Kezdőlapja (labwc W-h) D-Bus-on hívja: bármelyik belső oldalról
        # vissza a főoldalra. busctl --user call io.pi5touchhome.Launcher
        #   /io/pi5touchhome/Launcher org.gtk.Actions Activate 'sava{sv}' home 0 0
        home = Gio.SimpleAction.new("home", None)
        home.connect("activate", lambda *_: self.show("home"))
        self.add_action(home)
        self.stack = Gtk.Stack(hexpand=True, vexpand=True, hhomogeneous=False,
                               transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=120)
        self.root_overlay = Gtk.Overlay(hexpand=True, vexpand=True)
        self.root_overlay.set_child(self.stack)
        _t_build0 = time.perf_counter()
        self.tiles_mgr = pth_tiles.TilesManager(self, sys.modules[__name__])
        _t_home0 = time.perf_counter()
        self.stack.add_named(self._build_home(), "home")
        _t_home_ms = (time.perf_counter() - _t_home0) * 1000.0
        self.stack.add_named(self._build_wifi(), "wifi")
        self.stack.add_named(self._build_bt(), "bt")
        self.stack.add_named(self._build_drawer(), "apps")
        self.stack.add_named(self._build_ask(), "ask")
        self.stack.add_named(self._build_password(), "password")
        self.settings_ui = pth_settings_ui.SettingsUI(self, sys.modules[__name__])
        self.settings_ui.add_all_pages(self.stack)
        self.services_ui = pth_services_ui.ServicesUI(self, sys.modules[__name__])
        self.services_ui.add_all_pages(self.stack)
        self.android_ui = pth_android_ui.AndroidUI(self, sys.modules[__name__])
        self.android_ui.add_pages(self.stack)
        # Két paneles Beállítások (v0.3): „settings”; a régi főlista „settings_old”
        self.settings_frame = pth_settings_frame.SettingsFrame(self, sys.modules[__name__])
        self.stack.add_named(self.settings_frame.widget, "settings")
        self.updates_panel = pth_updates.UpdatesPanel(
            self, sys.modules[__name__], self.settings_ui.updates_box)
        self.settings_ui.updates_widget = self.updates_panel
        if pth_settings.LOAD_ERROR:
            self.settings_ui.sys_cfg_status.set_label(
                "Sérült settings.json – alapértékekkel indult. Az első mentéskor a régi fájl "
                "settings.json.broken-… néven megmarad.")
        self.tiles_mgr.add_pages(self.stack, self.root_overlay)
        self.first_run = pth_first_run.FirstRunWizard(self, sys.modules[__name__])
        self.stack.add_named(self.first_run.page, "first_run")
        self.power_menu = pth_power_menu.PowerMenu(self, px)
        self.root_overlay.add_overlay(self.power_menu.backdrop)
        self.win.set_child(self.root_overlay)
        _t_build_ms = (time.perf_counter() - _t_build0) * 1000.0
        pth_perf.mark("build_home", _t_home_ms)
        pth_perf.mark("build_pages", _t_build_ms)
        self.apply_animations()

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.win.add_controller(keys)
        self._init_press_reset()

        size = os.environ.get("PTH_SIZE")  # csak teszteléshez, pl. 1920x992
        if size:
            w, h = (int(v) for v in size.split("x"))
            self.win.set_default_size(w, h)
        else:
            self.win.set_decorated(False)
            self.win.maximize()  # nem fullscreen: az alsó dokk látszódjon
        self.win.present()
        self.win.set_focus(None)
        self.win.connect("notify::is-active", self._on_win_active_changed)
        if _PERF_ON or _PERF_BENCH:
            _perf_timings = {
                "import_gi_ms": round(_PERF_T_GI_MS, 2),
                "import_modules_ms": round(_PERF_T_MOD_MS, 2),
                "css_load_ms": round(_t_css_ms, 2),
                "build_home_ms": round(_t_home_ms, 2),
                "build_pages_ms": round(_t_build_ms, 2),
                "activate_to_present_ms": round((time.perf_counter() - _PERF_T0) * 1000.0, 2),
            }
            _first_done = {"v": False}

            def _on_first_frame(_w, _clk):
                if _first_done["v"]:
                    return False
                _first_done["v"] = True
                ff_ms = round((time.perf_counter() - _PERF_T0) * 1000.0, 2)
                _perf_timings["first_frame_ms"] = ff_ms
                pth_perf.mark("first_frame", ff_ms)
                if _PERF_BENCH:
                    pth_perf.run_benchmark(self, _perf_timings)
                return False

            self.win.add_tick_callback(_on_first_frame)
        test = bool(os.environ.get("PTH_TEST"))
        if not test:
            GLib.idle_add(self._boot_mark, priority=GLib.PRIORITY_LOW)
            if isinstance(self.cfg.get("fan"), int):
                GLib.timeout_add_seconds(4, lambda: self._fan_set(self.cfg["fan"]) and False)
            self.audio_monitor = pth_audio.AudioMonitor(
                get_auto_switch=lambda: bool((SETTINGS.get("audio") or {}).get("bt_auto_switch", True)),
                on_change=lambda: GLib.idle_add(self._on_audio_event),
            )
            self.android_sleep = pth_android_sleep.AndroidSleepManager(
                get_sleep_minutes=lambda: (SETTINGS.get("android") or {}).get("sleep_minutes", 10),
                on_state_change=lambda _st: GLib.idle_add(lambda: (self._poll_status(force=True), False)[1]),
            )
            if not _PERF_BENCH:
                self.android_sleep.start()
        if not test or os.environ.get("PTH_TEST_WATCH"):
            GLib.timeout_add_seconds(5, self._clock_watch)
        self._ask_check()
        if not self.ask_trial and pth_first_run.should_show_first_run(SETTINGS):
            self.first_run.start()

        self._timer_restore()
        self._recolor()
        self._tick()
        GLib.timeout_add_seconds(1, self._tick)
        GLib.timeout_add_seconds(60, self._recolor)
        # Az első képkocka után fussanak a kezdeti alrendszer-lekérdezések (ne akadjon a rajzolás)
        GLib.timeout_add(450, lambda: (self._poll_status(force=True), False)[1])
        GLib.timeout_add_seconds(10, self._poll_status)
        GLib.timeout_add(550, lambda: (self._poll_power(force=True), False)[1])
        GLib.timeout_add_seconds(5, self._poll_power)
        GLib.timeout_add(650, lambda: (self._poll_vnc(force=True), False)[1])
        GLib.timeout_add_seconds(5, self._poll_vnc)
        if not test and not _PERF_BENCH:
            GLib.timeout_add_seconds(7, self._run_preload)
            # Frissítés után a többi komponens (labwc, waybar, billentyűhang, hangszóró) is újratöltődik
            GLib.timeout_add_seconds(3, lambda: (pth_post_update.maybe_reload_async(), False)[1])
            if bool((SETTINGS.get("android") or {}).get("autostart", False)) and pth_android.is_installed():
                GLib.timeout_add_seconds(12, self._autostart_android)
        threading.Thread(target=make_alarm_wav, daemon=True).start()
        demo = os.environ.get("PTH_DEMO_TIMER")  # csak teszteléshez
        if demo:
            self._timer_start(int(demo))
        if os.environ.get("PTH_DEMO_DEV"):
            SETTINGS["developer_mode"] = True
        if os.environ.get("PTH_DEMO_TILES_N"):
            want_n = max(1, min(12, int(os.environ["PTH_DEMO_TILES_N"])))
            extras = [
                ("Receptek", "nosalty.hu", "https://www.nosalty.hu"),
                ("Időjárás", "idokep.hu", "https://www.idokep.hu"),
                ("Rádió", "online-radio", "https://radio.garden"),
                ("Naptár", "calendar.google.com", "https://calendar.google.com"),
                ("Térkép", "maps.google.com", "https://maps.google.com"),
                ("Hírek", "telex.hu", "https://telex.hu"),
                ("Zene", "music.youtube.com", "https://music.youtube.com"),
                ("Jegyzettömb", "keep.google.com", "https://keep.google.com"),
            ]
            cur_t = [t for t in SETTINGS.get("tiles", []) if t.get("enabled", True)]
            k = 0
            while len(cur_t) < want_n and k < len(extras):
                nm, sub, u = extras[k]
                cur_t.append({"id": f"demo_{k}", "name": nm, "subtitle": sub,
                              "type": "webapp", "url": u, "enabled": True})
                k += 1
            SETTINGS["tiles"] = cur_t[:want_n]
            self.reload_tiles()
        if os.environ.get("PTH_DEMO_PAGE"):
            dp = os.environ["PTH_DEMO_PAGE"]
            if dp == "system":
                dp = "perf"
            if dp == "password":
                host = pth_settings.safe_hostname()
                user = pth_settings.login_user("felhasznalo")
                self._open_password("SMB fájlmegosztás bekapcsolása",
                                    f"Felhasználónév: {user} · Elérés: \\\\{host}\\Könyvtár",
                                    "Bekapcsolás", "svc_smb", lambda _pw: None)
            elif dp == "clean":
                self.settings_ui.start_clean_lock()
            elif dp.startswith("settings:"):      # pl. settings:kijelzo/felbontas
                self.show("settings")
                self.settings_frame.open(dp.split(":", 1)[1])
            else:
                self.show(dp)
        demo_call = os.environ.get("PTH_DEMO_CALL")     # képernyőképhez: "kategória.metódus arg"
        if demo_call and os.environ.get("PTH_TEST"):
            target, _, arg = demo_call.partition(" ")
            cat, _, meth = target.partition(".")

            def call():
                impl = self.settings_frame.impl(cat)
                if impl is not None and hasattr(impl, meth):
                    getattr(impl, meth)(*([int(arg) if arg.isdigit() else arg] if arg else []))
                return False
            GLib.timeout_add(2500, call)
        demo_clk = os.environ.get("PTH_DEMO_CLOCK")
        if demo_clk:
            def scroll_end():
                w = self.settings_ui.clk_save
                while w is not None and not isinstance(w, Gtk.ScrolledWindow):
                    w = w.get_parent()
                if w is not None:
                    adj = w.get_vadjustment()
                    adj.set_value(adj.get_upper())
                return False
            GLib.timeout_add_seconds(2, scroll_end)
        if os.environ.get("PTH_DEMO_SCROLL") == "end":
            def scroll_cur_end():
                def find_sw(w):
                    if isinstance(w, Gtk.ScrolledWindow):
                        return w
                    c = w.get_first_child()
                    while c is not None:
                        r = find_sw(c)
                        if r is not None:
                            return r
                        c = c.get_next_sibling()
                    return None
                cur = self.stack.get_visible_child()
                sw = find_sw(cur) if cur is not None else None
                if sw is not None:
                    adj = sw.get_vadjustment()
                    adj.set_value(adj.get_upper())
                return False
            GLib.timeout_add(1500, scroll_cur_end)
        if demo_clk in ("cpu", "gpu"):
            GLib.timeout_add_seconds(int(os.environ.get("PTH_DEMO_CLOCK_AT", "4")), lambda: (
                self._clock_open(demo_clk), False)[1])
        if os.environ.get("PTH_DEMO_ALARM"):
            self.timer_len = 10
            self._alarm_start()
        if os.environ.get("PTH_DEMO_POWER"):
            GLib.timeout_add(800, lambda: (self.power_menu.show(), False)[1])
        if os.environ.get("PTH_DEMO_LONGPRESS"):
            GLib.timeout_add(800, lambda: (
                self.tiles_mgr._on_home_tile_long_press(0, APPS[0][0] if APPS else "Csempe"), False)[1])
        if os.environ.get("PTH_TEST_BOUNDS"):  # csak teszteléshez
            def bounds():
                cur = self.stack.get_visible_child()
                if cur is not None:
                    ok, r = cur.compute_bounds(self.win)
                    print(f"BOUNDS page x={r.get_x():.0f} w={r.get_width():.0f}", flush=True)
                return False
            GLib.timeout_add(4000, bounds)
        if os.environ.get("PTH_TEST_PRESS"):  # csak teszteléshez: nem marad kiemelt sor
            GLib.timeout_add(3000, self._test_press, os.environ["PTH_TEST_PRESS"].split(","))

    @staticmethod
    def _css_load(provider, css):
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(css)
        else:
            provider.load_from_data(css.encode())

    def apply_design_css(self):
        """A dizájnrendszer CSS-e (induláskor és kiemelőszín-váltáskor)."""
        preset = (SETTINGS.get("display") or {}).get("accent")
        self._css_load(self.ds_css, pth_design.build_css(UI_SCALE, preset))
        if getattr(self, "settings_frame", None) is not None:
            self.settings_frame.paint_icons()

    def theme_mode(self):
        demo = os.environ.get("PTH_DEMO_THEME")  # csak teszteléshez: light | dark | auto
        return demo if demo in ("light", "dark", "auto") else pth_design.theme_mode(SETTINGS)

    def _recolor(self):
        n = now()
        mode = self.theme_mode()
        elev = sun_elevation(n)
        # Automatikusan a régi oldalak és a kezdőlap az élő égboltot követik (mint eddig),
        # rögzített témánál a nappali / éjszakai égbolt színét kapják.
        ground = sky_color(elev) if mode == "auto" else pth_design.FIXED_GROUND[mode]
        if getattr(self, "settings_frame", None) is not None:
            rise, sset = sun_events(n.date())
            self.settings_frame.set_theme(
                pth_design.resolve_theme(mode, n, rise, sset, sun_up=elev > 0))
        preset = (SETTINGS.get("display") or {}).get("accent")
        c = pth_theme.build_palette(ground, preset)
        if c != self.colors:
            self.colors = c
            self._css_load(self.dyn, DYN_CSS.format(**c))
            if hasattr(self, "power_btn"):
                self.power_btn.set_child(pth_power_menu.make_power_icon(c["fg"], px(40)))
        if hasattr(self, "band"):
            if self.stack.get_visible_child_name() == "home":
                self.band.queue_draw()
                self._band_dirty = False
            else:
                self._band_dirty = True
        self._sun_text(n)
        return True

    def apply_animations(self):
        on = bool((SETTINGS.get("display") or {}).get("animations", True))
        ttype = Gtk.StackTransitionType.CROSSFADE if on else Gtk.StackTransitionType.NONE
        dur_ms = 170 if on else 0
        self.stack.set_transition_type(ttype)
        self.stack.set_transition_duration(dur_ms)
        if hasattr(self, "tstack"):
            self.tstack.set_transition_type(ttype)
            self.tstack.set_transition_duration(160 if on else 0)
        if getattr(self, "settings_frame", None) is not None:
            self.settings_frame.apply_animations(on)
        if self.win:
            if on:
                self.win.remove_css_class("no-anim")
            else:
                self.win.add_css_class("no-anim")

    def reload_tiles(self):
        """Újratölti az APPS listát a settings.json-ból és frissíti a kezdőlapot."""
        global APPS
        APPS = build_apps(SETTINGS)
        self.rebuild_home_tiles()

    def rebuild_home_tiles(self):
        if hasattr(self, "apps_container") and getattr(self, "tiles_mgr", None) is not None:
            self.tiles_mgr.populate_home_grid(self.apps_container)

    def show(self, name, push=True):
        if getattr(self, "power_menu", None) and self.power_menu.visible:
            self.power_menu.hide()
        if getattr(self, "tiles_mgr", None) and self.tiles_mgr.ctx_menu.visible:
            self.tiles_mgr.ctx_menu.hide()
        if name == "system":
            name = "settings"
        if name == "smb":
            name = "svc_smb"
        cur = self.stack.get_visible_child_name()
        # oldalváltás: a régi oldalon ne maradjon lenyomott / kiemelt sor (visszalépéskor látszana)
        self.clear_press_state(self.stack.get_visible_child())
        if name == "home":
            self.nav_stack.clear()
        elif push and cur and cur != name and cur not in ("password", "clean", "ask", "first_run"):
            if not self.nav_stack or self.nav_stack[-1] != cur:
                self.nav_stack.append(cur)
        if cur == "password" and name != "password":
            self.pw_entry.set_text("")
            set_osk_visible(False)
        self.stack.set_visible_child_name(name)
        if self.win:
            self.win.set_focus(None)
        self.schedule_press_reset()
        if name == "home":
            if self._band_dirty and hasattr(self, "band"):
                self._band_dirty = False
                self.band.queue_draw()
            now_m = time.monotonic()
            if now_m - self._last_status_poll >= 8.0:
                GLib.idle_add(lambda: (self._poll_status(force=True), False)[1])
            if now_m - self._last_power_poll >= 4.5:
                GLib.idle_add(lambda: (self._poll_power(force=True), False)[1])
            if now_m - self._last_vnc_poll >= 4.5:
                GLib.idle_add(lambda: (self._poll_vnc(force=True), False)[1])
        elif name == "wifi":
            self.scan_wifi()
        elif name == "bt":
            self.scan_bt()
        elif name == "tiles" and getattr(self, "tiles_mgr", None) is not None:
            self.tiles_mgr.refresh_list()
        elif name == "apps":
            if not os.environ.get("PTH_TEST"):
                threading.Thread(target=sync_webapps, daemon=True).start()
            if self.drawer_dirty:
                self._fill_drawer()
        elif name in pth_services_ui.SERVICE_PAGES and getattr(self, "services_ui", None) is not None:
            self.services_ui.on_show(name)
        elif name == "android_cfg" and getattr(self, "android_ui", None) is not None:
            self.android_ui.on_show(name)
        elif getattr(self, "settings_ui", None) is not None:
            self.settings_ui.on_show(name)

    # ---------- érintés: csak rövid lenyomás-visszajelzés, tartós kijelölés nincs ----------
    # Érintőképernyőn a GTK a megérintett gombon bent hagyhatja a :active / :hover állapotot
    # (ha a görgetés vagy az oldalváltás szakítja meg az érintést, vagy nem jön „leave”), így
    # egy listasor sötétkék maradt, a következő érintésnél akár két sor is. A lenyomás alatti
    # visszajelzés (:active, mint a csempéknél) megmarad; elengedéskor, görgetéskor és
    # oldalváltáskor töröljük. A kiválasztott elemek .on osztálya ettől független.
    _PRESS_FLAGS = Gtk.StateFlags.ACTIVE | Gtk.StateFlags.PRELIGHT
    _PRESS_TYPES = (Gtk.Button, Gtk.FlowBoxChild, Gtk.ListBoxRow)

    def _init_press_reset(self):
        ctl = Gtk.EventControllerLegacy()
        ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ctl.connect("event", self._on_press_event)
        self.win.add_controller(ctl)
        # minden görgethető lista: görgetéskor sem marad lenyomott sor
        todo = [self.win]
        while todo:
            w = todo.pop()
            if isinstance(w, Gtk.ScrolledWindow):
                w.get_vadjustment().connect(
                    "value-changed", lambda _a, sw=w: self.schedule_press_reset(sw))
            c = w.get_first_child()
            while c is not None:
                todo.append(c)
                c = c.get_next_sibling()

    def _on_press_event(self, ctl, event=None):
        # A PyGObject a jel eseményparaméterét None-ként adhatja át: a vezérlőtől kérjük el
        ev = event if event is not None else ctl.get_current_event()
        if ev is not None and ev.get_event_type() in (
                Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL, Gdk.EventType.BUTTON_RELEASE):
            self._press_releases += 1
            self.schedule_press_reset()
        return False  # az eseményt nem nyeli el

    def schedule_press_reset(self, root=None):
        """A törlés az esemény feldolgozása után fut (a gomb előbb kapja meg az elengedést);
        egy főciklus-körön belül a kérések összevonódnak."""
        root = root or self.win
        if root is None or root in self._press_reset_roots:
            return
        self._press_reset_roots.add(root)
        if len(self._press_reset_roots) == 1:
            GLib.idle_add(self._run_press_reset)

    def _run_press_reset(self):
        roots, self._press_reset_roots = self._press_reset_roots, set()
        if self.win in roots:
            roots = {self.win}
        for r in roots:
            self.clear_press_state(r)
        return False

    def clear_press_state(self, root):
        """Lenyomott / kiemelt állapot törlése a látható részfán (Stacknél csak a látható lap)."""
        n = 0
        todo = [root] if root is not None else []
        while todo:
            w = todo.pop()
            if isinstance(w, self._PRESS_TYPES) and w.get_state_flags() & self._PRESS_FLAGS:
                w.unset_state_flags(self._PRESS_FLAGS)
                n += 1
            if isinstance(w, Gtk.Stack):
                vc = w.get_visible_child()
                if vc is not None:
                    todo.append(vc)
                continue
            c = w.get_first_child()
            while c is not None:
                todo.append(c)
                c = c.get_next_sibling()
        return n

    def _test_press(self, pages):
        """Teszt (PTH_TEST_PRESS=oldal,oldal…|tap): a GTK érintés után bent hagyott
        :active/:hover állapotát szimulálja két soron, majd oldalváltás + visszalépés,
        görgetés és elengedés után kiírja, hány kiemelt elem maradt (PRESS … stuck=N).
        „tap”: a Beállítások oldalon egy külső (wlrctl) valódi kattintásra vár."""
        def stuck(root):
            n, todo = 0, [root]
            while todo:
                w = todo.pop()
                if isinstance(w, self._PRESS_TYPES) and w.get_state_flags() & self._PRESS_FLAGS:
                    n += 1
                if isinstance(w, Gtk.Stack):
                    if w.get_visible_child() is not None:
                        todo.append(w.get_visible_child())
                    continue
                c = w.get_first_child()
                while c is not None:
                    todo.append(c)
                    c = c.get_next_sibling()
            return n

        def rows(page):
            out, todo = [], [page]
            while todo:
                w = todo.pop(0)
                if isinstance(w, Gtk.ScrolledWindow):
                    todo = [w.get_child()]          # csak a görgethető lista elemei
                    out = []
                    continue
                if isinstance(w, Gtk.Button) and w.get_mapped():
                    out.append(w)
                c = w.get_first_child()
                while c is not None:
                    todo.append(c)
                    c = c.get_next_sibling()
            return out

        def on_count():
            return sum(1 for b in rows(self.stack.get_visible_child()) if b.has_css_class("on"))

        steps = []
        if pages == ["tap"]:
            tap = {}

            def tap_mark():
                tap["rows"] = rows(self.stack.get_visible_child())[:2]
                for b in tap["rows"]:
                    b.set_state_flags(self._PRESS_FLAGS, False)
                tap["rel"] = self._press_releases
                print(f"PRESS tap ready rows={len(tap['rows'])}", flush=True)
                # a külső (wlrctl) kattintás célja: a Szolgáltatások kategória első sora
                # (híd a régi Bemondások oldalra) → svc_speaker
                target = self.settings_frame.bridge_rows["szolgaltatasok"][0]
                ok, r = target.compute_bounds(self.win)
                if ok:
                    print(f"PRESS tap target x={r.get_x() + r.get_width() / 2:.0f} "
                          f"y={r.get_y() + r.get_height() / 2:.0f}", flush=True)

            def wait_for(cond, then, limit=150):
                def poll(n=0):
                    if cond() or n >= limit:
                        GLib.timeout_add(400, lambda: (then(), False)[1])
                    else:
                        GLib.timeout_add(100, poll, n + 1)
                    return False
                poll()

            def after_release():
                print(f"PRESS page=settings step=release releases={self._press_releases - tap['rel']} "
                      f"stuck={stuck(self.stack.get_visible_child())}", flush=True)
                wait_for(lambda: self.stack.get_visible_child_name() == "svc_speaker", after_open)

            def after_open():
                print(f"PRESS tap page={self.stack.get_visible_child_name()}", flush=True)
                self.go_back("settings")
                GLib.timeout_add(800, lambda: (print(
                    f"PRESS page=settings step=tap stuck={stuck(self.stack.get_visible_child())}",
                    flush=True), print("PRESS done", flush=True), False)[2])

            self.show("settings")
            self.settings_frame.select("szolgaltatasok", animate=False)
            GLib.timeout_add(500, lambda: (tap_mark(), wait_for(
                lambda: self._press_releases > tap["rel"], after_release), False)[2])
            return False
        for p in [x for x in pages if x != "tap"]:
            st = {}

            def mark(p=p, st=st):
                rs = rows(self.stack.get_visible_child())[:2]
                st["rows"] = rs
                for b in rs:
                    b.set_state_flags(self._PRESS_FLAGS, False)
                st.setdefault("on", on_count())
                return len(rs)

            def report(step, p=p, st=st):
                n = stuck(self.stack.get_visible_child())
                print(f"PRESS page={p} step={step} rows={len(st.get('rows', []))} stuck={n} "
                      f"on={on_count()}/{st.get('on')} visible={self.stack.get_visible_child_name()}",
                      flush=True)

            def scroll(st=st):
                sw = next((a for a in [st["rows"][0]] if a is not None), None)
                while sw is not None and not isinstance(sw, Gtk.ScrolledWindow):
                    sw = sw.get_parent()
                if sw is not None:
                    sw.get_vadjustment().emit("value-changed")

            steps += [(0, lambda p=p: self.open_settings(p.split(":", 1)[1])
                       if p.startswith("settings:") else self.show(p)), (900, mark),
                      (0, lambda: self.show("about")), (400, lambda: self.go_back("home")),
                      (700, lambda report=report: report("oldalvaltas")),
                      (0, mark), (0, scroll), (300, lambda report=report: report("gorgetes")),
                      (0, mark), (0, lambda: self.schedule_press_reset()),
                      (300, lambda report=report: report("elengedes"))]
        steps.append((0, lambda: print("PRESS done", flush=True)))

        def run(i=0):
            if i >= len(steps):
                return False
            steps[i][1]()
            nxt = steps[i + 1][0] if i + 1 < len(steps) else 0
            GLib.timeout_add(max(1, nxt), run, i + 1)
            return False
        run()
        return False

    def open_settings(self, path):
        """Beállítások megnyitása egy kategóriával / aloldallal (pl. "halozat/wifi")."""
        self.show("settings")
        self.settings_frame.open(path, animate=False)

    def _android_status(self, msg):
        """Android-művelet üzenete a régi és az új Android oldalra is."""
        au = getattr(self, "android_ui", None)
        if au is not None:
            au.status_lbl.set_label(msg)
        fr = getattr(self, "settings_frame", None)
        if fr is not None and fr.impl("android") is not None:
            fr.impl("android").set_status(msg)

    def go_back(self, fallback="home"):
        """Visszalépés az előző oldalra a navigációs verem alapján."""
        cur = self.stack.get_visible_child_name()
        while self.nav_stack:
            target = self.nav_stack.pop()
            if target != cur:
                self.show(target, push=False)
                return
        self.show(fallback, push=False)

    # ---------- csempe indítási visszajelzés és fókusz ----------
    def begin_tile_launch(self, btn, sub_lbl, old_sub, spinner, keep_until_ready=False, timeout_s=10):
        self.finish_tile_launch()
        if self.win:
            self.win.set_focus(None)
        btn.remove_css_class("launch-err")
        btn.add_css_class("launching")
        if spinner is not None:
            spinner.set_visible(True)
            spinner.start()
        sub_lbl.set_label("megnyitás…")
        tid = GLib.timeout_add_seconds(timeout_s, lambda: (self.finish_tile_launch(btn), False)[1])
        self._active_launch = {
            "btn": btn,
            "sub_lbl": sub_lbl,
            "old_sub": old_sub,
            "spinner": spinner,
            "tid": tid,
            "keep_until_ready": keep_until_ready,
            "err_tid": 0,
        }

    def update_tile_launch(self, btn, text):
        al = self._active_launch
        if al and al["btn"] is btn:
            al["sub_lbl"].set_label(text)

    def finish_tile_launch(self, btn=None, error_msg=None):
        al = self._active_launch
        if not al or (btn is not None and al["btn"] is not btn):
            return
        self._active_launch = None
        if al["tid"]:
            GLib.source_remove(al["tid"])
        b = al["btn"]
        b.remove_css_class("launching")
        b.remove_css_class("on")
        sp = al.get("spinner")
        if sp is not None:
            sp.stop()
            sp.set_visible(False)
        if error_msg:
            b.add_css_class("launch-err")
            al["sub_lbl"].set_label(error_msg)

            def clear_err():
                b.remove_css_class("launch-err")
                if al["sub_lbl"].get_label() == error_msg:
                    al["sub_lbl"].set_label(al["old_sub"])
                return False

            GLib.timeout_add_seconds(6, clear_err)
        else:
            if al["sub_lbl"].get_label() != al["old_sub"] and not any(
                al["sub_lbl"] is pair[0] for pair in self.app_subs.values()
            ):
                al["sub_lbl"].set_label(al["old_sub"])
            elif al["sub_lbl"] is self.app_subs.get("android", (None,))[0]:
                # Az Android alcímet a valós állapotra frissítjük vagy visszaállítjuk
                al["sub_lbl"].set_label(al["old_sub"])
                self._poll_status(force=True)
        if self.win:
            self.win.set_focus(None)

    def _on_win_active_changed(self, win, _pspec):
        active = win.is_active()
        win.set_focus(None)
        if not active and getattr(self, "android_sleep", None) is not None:
            self.android_sleep.wake_if_needed()
        al = self._active_launch
        if not al:
            return
        if not active and not al.get("keep_until_ready"):
            self.finish_tile_launch()
        elif active and not al.get("keep_until_ready"):
            self.finish_tile_launch()

    # ---------- kezdőlap ----------
    def _build_home(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["page"])

        page.append(self._build_statusbar())

        mid = Gtk.Box(spacing=0, vexpand=True)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                       valign=Gtk.Align.CENTER, margin_start=px(64))
        self.clock = label("", ["clock"])
        self.date = label("", ["date"])
        self.sun = label("", ["sun", "mono", "dim"], margin_top=px(14))
        for w in (self.clock, self.date, self.sun):
            left.append(w)
        mid.append(left)
        mid.append(self._build_timer())
        page.append(mid)

        self.band = Gtk.DrawingArea(content_height=px(74), hexpand=True,
                                    margin_start=0, margin_end=0, margin_top=px(18))
        self.band.set_draw_func(self._draw_band)
        page.append(self.band)

        self.apps_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(2), margin_top=px(2))
        self.app_subs = {}
        self.rebuild_home_tiles()
        page.append(self.apps_container)
        return page

    def _build_statusbar(self):
        bar = Gtk.Box(spacing=0, margin_top=px(8), margin_start=px(38), margin_end=px(38))

        def stat(key, cb):
            b = Gtk.Button(css_classes=["stat"])
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            k = label(key, ["key", "mono"])
            v = label("…", ["val"], ellipsize=Pango.EllipsizeMode.END, max_width_chars=18)
            box.append(k)
            box.append(v)
            b.set_child(box)
            b.connect("clicked", lambda *_: cb())
            bar.append(b)
            return b, v

        _, self.st_wifi = stat("WIFI", lambda: self.open_settings("halozat/wifi"))
        _, self.st_bt = stat("HANGSZÓRÓ", lambda: self.open_settings("halozat/bluetooth"))

        vol = Gtk.Box(spacing=0, margin_start=px(10), css_classes=["stat"])
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_end=px(20))
        vbox.append(label("HANGERŐ", ["key", "mono"]))
        self.st_vol = label("…", ["val"], width_chars=5)
        vbox.append(self.st_vol)
        vol.append(vbox)
        for txt, step in (("−", -5), ("+", 5)):
            b = Gtk.Button(label=txt, css_classes=["vol-btn"], width_request=px(84),
                           margin_start=px(2))
            b.connect("clicked", lambda _b, st=step: self._vol_step(st))
            vol.append(b)
        bar.append(vol)

        bar.append(Gtk.Box(hexpand=True))

        self.st_vnc_btn = Gtk.Button(css_classes=["vnc-live"], margin_end=px(8))
        vnc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vnc_box.append(label("TÁVOLI", ["key", "mono"]))
        self.st_vnc = label("VNC aktív", ["val"])
        vnc_box.append(self.st_vnc)
        self.st_vnc_btn.set_child(vnc_box)
        self.st_vnc_btn.connect("clicked", lambda *_: self.show("svc_vnc"))
        self.st_vnc_btn.set_visible(False)
        bar.append(self.st_vnc_btn)

        self.st_power_btn, self.st_power = stat("TÁP", lambda: self.show("perf"))
        _, self.st_load = stat("CPU · RAM · HŐ", lambda: self.show("about"))

        self.st_settings_btn = Gtk.Button(css_classes=["settings-btn"], margin_start=px(8))
        st_ov = Gtk.Overlay()
        st_ov.set_child(label("Beállítások", ["val"], xalign=0.5,
                              margin_start=px(28), margin_end=px(28)))
        st_dots = Gtk.Box(spacing=px(6), halign=Gtk.Align.END, valign=Gtk.Align.START,
                          margin_top=px(10), margin_end=px(10))
        self.st_dot_linux = pth_updates.make_dot("upd-dot-linux", px)
        self.st_dot_app = pth_updates.make_dot("upd-dot-app", px)
        st_dots.append(self.st_dot_linux)
        st_dots.append(self.st_dot_app)
        st_ov.add_overlay(st_dots)
        self.st_settings_btn.set_child(st_ov)
        self.st_settings_btn.connect("clicked", lambda *_: self.show("settings"))
        bar.append(self.st_settings_btn)

        self.power_btn = Gtk.Button(css_classes=["power-btn"], margin_start=px(4),
                                    width_request=px(88), height_request=px(80))
        self.power_btn.set_child(pth_power_menu.make_power_icon("#e8edf2", px(40)))
        self.power_btn.connect("clicked", lambda *_: self.power_menu.toggle())
        bar.append(self.power_btn)
        return bar

    # ---------- fénysáv ----------
    def _draw_band(self, _area, cr, w, h):
        n = now()
        day = n.date()
        midnight = datetime.datetime(day.year, day.month, day.day).astimezone()
        key = (w, h, day, (SETTINGS.get("location") or {}).get("lat"), (SETTINGS.get("location") or {}).get("lon"))
        if self._band_cache is None or self._band_cache[0] != key:
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, w), max(1, h))
            scr = cairo.Context(surf)
            step = px(4)
            for x in range(0, w, step):
                t = midnight + datetime.timedelta(hours=24 * x / w)
                scr.set_source_rgb(*_rgb(sky_color(sun_elevation(t))))
                scr.rectangle(x, 0, step + 1, h)
                scr.fill()
            # (kulcs, színsáv felülete, feliratszín-memo) – egész nap érvényes
            self._band_cache = (key, surf, {})
        cr.set_source_surface(self._band_cache[1], 0, 0)
        cr.paint()
        ink_memo = self._band_cache[2]

        def ink_at(x):
            # az órajelek és a napkelte/napnyugta felirat helye a nap folyamán állandó
            ink = ink_memo.get(x)
            if ink is None:
                t = midnight + datetime.timedelta(hours=24 * max(0, min(w, x)) / w)
                ink = "#0d131a" if luminance(sky_color(sun_elevation(t))) > 0.28 else "#e8edf2"
                if len(ink_memo) < 64:
                    ink_memo[x] = ink
            return ink

        def text(s, x, y, size=20, align=0.0):
            size, x, y = px(size), x, px(y)
            layout = PangoCairo.create_layout(cr)
            layout.set_font_description(
                Pango.FontDescription.from_string(f"Ubuntu Sans Mono {size}px"))
            layout.set_text(s, -1)
            tw, _th = layout.get_pixel_size()
            x0 = max(px(4), min(w - tw - px(4), x - tw * align))
            cr.move_to(x0, y)
            cr.set_source_rgb(*_rgb(ink_at(x0 + tw / 2)))
            PangoCairo.show_layout(cr, layout)

        def xof(dt):
            return (dt - midnight).total_seconds() / 86400 * w

        # órák
        for hh in (6, 12, 18):
            x = w * hh / 24
            cr.set_source_rgba(*_rgb(ink_at(x)), 0.5)
            cr.rectangle(x, h - px(12), px(2), px(12))
            cr.fill()

        rise, sset = sun_events(day)
        if rise and sset:
            text(f"↑ {hm(rise)}", xof(rise) + px(10), 10)
            text(f"{hm(sset)} ↓", xof(sset) - px(10), 10, align=1.0)

        # most
        x = xof(n)
        cr.set_source_rgb(*_rgb(COIL if self.timer_end else "#ffffff"))
        cr.rectangle(x - px(2), 0, px(4), h)
        cr.fill()

    def _sun_text(self, n):
        rise, sset = sun_events(n.date())
        if not rise:
            self.sun.set_label("")
            return
        if n < rise:
            txt = f"napkelte {hm(rise)} · {dur((rise - n).total_seconds() / 60)} múlva"
        elif n < sset:
            txt = f"naplemente {hm(sset)} · még {dur((sset - n).total_seconds() / 60)} világos"
        else:
            r2, _ = sun_events(n.date() + datetime.timedelta(days=1))
            txt = (f"lement {hm(sset)}-kor · holnap kel {hm(r2)}" if r2
                   else f"naplemente {hm(sset)}")
        self.sun.set_label(txt)

    # ---------- időzítő ----------
    def _build_timer(self):
        self.tstack = Gtk.Stack(width_request=px(660), margin_end=px(56), hexpand=False,
                                valign=Gtk.Align.CENTER,
                                transition_type=Gtk.StackTransitionType.CROSSFADE)

        idle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        idle.append(label("IDŐZÍTŐ", ["t-title", "mono"], margin_bottom=px(10)))
        grid = Gtk.Grid(row_spacing=px(2), column_spacing=px(2),
                        column_homogeneous=True, row_homogeneous=True)
        for i, m in enumerate(TIMER_PRESETS):
            b = Gtk.Button(height_request=px(132))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
            box.append(label(str(m), ["t-preset"], xalign=0.5))
            box.append(label("perc", ["t-unit", "mono"], xalign=0.5))
            b.set_child(box)
            b.connect("clicked", lambda _b, mm=m: self._timer_start(mm))
            grid.attach(b, i % 3, i // 3, 1, 1)
        idle.append(grid)
        self.tstack.add_named(idle, "idle")

        run_ = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["t-run"])
        self.t_title = label("", ["t-title", "mono"])
        self.t_left = label("", ["t-big"])
        row = Gtk.Box(spacing=px(2), margin_top=px(6))
        for txt, cb in (("+1 perc", lambda: self._timer_add(1)),
                        ("+5 perc", lambda: self._timer_add(5)),
                        ("Leállítás", self._timer_stop)):
            b = Gtk.Button(label=txt, css_classes=["t-btn"], hexpand=True)
            b.connect("clicked", lambda *_a, f=cb: f())
            row.append(b)
        run_.append(self.t_title)
        run_.append(self.t_left)
        run_.append(row)
        self.tstack.add_named(run_, "run")

        alarm = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.a_title = label("", ["t-title", "mono"])
        alarm.append(self.a_title)
        alarm.append(label("Lejárt.", ["t-big"]))
        ok = Gtk.Button(label="Rendben", css_classes=["t-btn"], height_request=px(120))
        ok.connect("clicked", lambda *_: self._alarm_stop())
        alarm.append(ok)
        self.tstack.add_named(alarm, "alarm")
        return self.tstack

    def _timer_start(self, minutes):
        self.timer_len = minutes
        self.timer_end = now() + datetime.timedelta(minutes=minutes)
        self.t_title.set_label(f"IDŐZÍTŐ · {minutes} PERC · KÉSZ {hm(self.timer_end)}")
        self.tstack.set_visible_child_name("run")
        self._timer_persist()
        self._tick()
        self.band.queue_draw()

    def _timer_add(self, minutes):
        if self.timer_end:
            self.timer_end += datetime.timedelta(minutes=minutes)
            self.timer_len += minutes
            self.t_title.set_label(
                f"IDŐZÍTŐ · {self.timer_len} PERC · KÉSZ {hm(self.timer_end)}")
            self._timer_persist()
            self._tick()

    def _timer_stop(self):
        self.timer_end = None
        self._timer_persist()
        self.tstack.set_visible_child_name("idle")
        self.band.queue_draw()

    def _timer_persist(self):
        """A futó időzítő vége (epoch) a state.json-ba kerül, hogy a launcher
        újraindulása (pl. app-frissítés után) ne törölje."""
        if self.timer_end:
            self.cfg["timer"] = {"end": round(self.timer_end.timestamp(), 3),
                                 "len": int(self.timer_len)}
        elif "timer" in self.cfg:
            del self.cfg["timer"]
        else:
            return
        save_json(STATE_PATH, self.cfg)

    def _timer_restore(self):
        """Induláskor folytatja a state.json-ba mentett időzítőt."""
        t = self.cfg.get("timer")
        if t is None:
            return
        end = length = None
        if isinstance(t, dict):
            e, ln = t.get("end"), t.get("len")
            if (isinstance(e, (int, float)) and not isinstance(e, bool) and math.isfinite(e)
                    and isinstance(ln, int) and not isinstance(ln, bool)):
                end, length = float(e), max(0, ln)
        left = None if end is None else end - now().timestamp()
        if left is None or left <= -TIMER_RESUME_GRACE:
            self.cfg.pop("timer", None)
            save_json(STATE_PATH, self.cfg)
            return
        self.timer_len = length
        if left <= 0:
            # Az újraindulás alatt járt le: most szóljon
            self._alarm_start()
            return
        self.timer_end = datetime.datetime.fromtimestamp(end).astimezone()
        self.t_title.set_label(f"IDŐZÍTŐ · {length} PERC · KÉSZ {hm(self.timer_end)}")
        self.tstack.set_visible_child_name("run")
        self.band.queue_draw()

    def _alarm_start(self):
        self.timer_end = None
        self._timer_persist()
        self.alarm_on = True
        self.a_title.set_label(f"IDŐZÍTŐ · {self.timer_len} PERC")
        self.tstack.set_visible_child_name("alarm")
        self.show("home")
        # a launchert előre hozza (Kezdőlap gyorsbillentyű)
        spawn(["wtype", "-M", "logo", "-k", "h", "-m", "logo"])
        self._alarm_beat()
        self.alarm_src = GLib.timeout_add(700, self._alarm_beat)
        self.alarm_end_src = GLib.timeout_add_seconds(ALARM_SECONDS, self._alarm_timeout)
        if os.path.exists(ALARM_WAV):
            self._alarm_play(ALARM_WAV)
        else:
            # Az indulási előkészítés még nem végzett: a hangfájl háttérszálon készül el,
            # a fő szál közben nem áll meg.
            def work():
                try:
                    p = make_alarm_wav()
                except OSError:
                    p = None
                GLib.idle_add(self._alarm_play, p)
            threading.Thread(target=work, daemon=True).start()

    def _alarm_play(self, path):
        # elavult eredmény: közben leállították (vagy már szól) → nem indítunk lejátszót
        if not path or not self.alarm_on or self.alarm_proc is not None:
            return False
        try:  # egyetlen hosszú lejátszó folyamat, leállításkor ezt lőjük le
            self.alarm_proc = subprocess.Popen(
                ["pw-play", path], start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.alarm_proc = None
        return False

    def _alarm_beat(self):
        if not self.alarm_on:
            return False
        if self.win.has_css_class("alarm"):
            self.win.remove_css_class("alarm")
        else:
            self.win.add_css_class("alarm")
        return True

    def _alarm_timeout(self):
        self.alarm_end_src = 0
        self._alarm_stop()
        return False

    def _alarm_stop(self):
        self.alarm_on = False
        if self.alarm_src:
            GLib.source_remove(self.alarm_src)
            self.alarm_src = 0
        if self.alarm_end_src:
            GLib.source_remove(self.alarm_end_src)
            self.alarm_end_src = 0
        p, self.alarm_proc = self.alarm_proc, None
        if p and p.poll() is None:
            p.terminate()
            threading.Thread(target=p.wait, daemon=True).start()
        self.win.remove_css_class("alarm")
        self.tstack.set_visible_child_name("idle")
        self.band.queue_draw()

    # ---------- óra ----------
    def _tick(self):
        n = now()
        hm_s = n.strftime("%H:%M")
        if hm_s != self._last_clock:
            self._last_clock = hm_s
            self.clock.set_label(hm_s)
        date_s = f"{HONAPOK[n.month - 1]} {n.day}., {NAPOK[n.weekday()]}"
        if date_s != self._last_date:
            self._last_date = date_s
            self.date.set_label(date_s)
        if self.timer_end:
            left = (self.timer_end - n).total_seconds()
            if left <= 0:
                self._last_tleft = None
                self._alarm_start()
            else:
                m, s = divmod(int(math.ceil(left)), 60)
                tl = f"{m}:{s:02d}"
                if tl != self._last_tleft:
                    self._last_tleft = tl
                    self.t_left.set_label(tl)
        else:
            self._last_tleft = None
        if n.second == 0:
            self._sun_text(n)
            if self.stack.get_visible_child_name() == "home":
                self.band.queue_draw()
                self._band_dirty = False
            else:
                self._band_dirty = True
        return True

    # ---------- állapot ----------
    @staticmethod
    def _android_installed():
        return pth_android.is_installed()

    def _poll_status(self, force=False):
        cur_p = self.stack.get_visible_child_name()
        if not force and cur_p not in ("home", "settings"):
            return True
        self._last_status_poll = time.monotonic()

        def wifi_done(_rc, out, _err):
            ssid, sig = None, 0
            for line in out.splitlines():
                p = line.split(":")
                if len(p) >= 3 and p[0] == "yes":
                    ssid, sig = ":".join(p[1:-1]), int(p[-1] or 0)
            self.st_wifi.set_label(f"{ssid}  {sig}%" if ssid else "nincs kapcsolat")
            if self.stack.get_visible_child_name() == "settings":
                self.settings_ui.refresh_menu()
        run_async(["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi"], wifi_done)

        def bt_done(_rc, out, _err):
            names = [ln.split(" ", 2)[2] for ln in out.splitlines()
                     if ln.startswith("Device ") and len(ln.split(" ", 2)) == 3]
            self.st_bt.set_label(names[0] if names else "nincs csatlakoztatva")
            if self.stack.get_visible_child_name() == "settings":
                self.settings_ui.refresh_menu()
        run_async(["bluetoothctl", "devices", "Connected"], bt_done, 10)

        if self.volume is None or not getattr(self, "audio_monitor", None):
            self._vol_read()

        if "android" in self.app_subs:
            def wd_work():
                st_code = pth_android.detailed_status()
                if st_code == "not_installed":
                    st = "Android nincs telepítve"
                elif st_code == "frozen":
                    st = "Android alszik"
                elif st_code == "running":
                    st = "Android fut"
                elif st_code == "unknown":
                    st = "Android nem válaszol"
                else:
                    st = "Android áll · első indítás ~20 mp"
                lab, _base = self.app_subs["android"]
                def apply_lbl():
                    # Ha épp indítás folyik ezen a csempén, ne írjuk felül a haladásüzenetet
                    al = self._active_launch
                    if al and al["sub_lbl"] is lab:
                        return False
                    lab.set_label(st)
                    return False
                GLib.idle_add(apply_lbl)
            threading.Thread(target=wd_work, daemon=True).start()
        return True

    def _poll_power(self, force=False):
        cur_p = self.stack.get_visible_child_name()
        temp = read_int("/sys/class/thermal/thermal_zone0/temp")
        if (temp and temp / 1000 >= FAN_SAFE_TEMP
                and isinstance(self.cfg.get("fan"), int)):
            self._fan_set("auto", f"{temp / 1000:.0f} °C – a ventilátor "
                                  "visszaállt automatikusra")
        if not force and cur_p not in ("home", "settings", "perf", "about", "dev"):
            return True
        self._last_power_poll = time.monotonic()

        def done(_rc, out, _err):
            volt, thr = None, None
            now_hz = gnow_hz = ""
            set_mhz, gset_mhz = self._clk_static_cfg or ("", "")
            for line in out.splitlines():
                if "EXT5V_V" in line and "=" in line:
                    try:
                        volt = float(line.split("=")[-1].rstrip("V"))
                    except ValueError:
                        pass
                if line.startswith("throttled="):
                    thr = int(line.split("=")[1], 16)
                elif line.startswith("arm_frequency(") and "=" in line:
                    now_hz = line.split("=")[-1]
                elif line.startswith("v3d_frequency(") and "=" in line:
                    gnow_hz = line.split("=")[-1]
                elif line.startswith("arm_freq="):
                    set_mhz = line.split("=")[-1]
                elif line.startswith("v3d_freq="):
                    gset_mhz = line.split("=")[-1]
                elif line.startswith("PTH_VCG="):
                    self._vcg_prefix = line.split("=", 1)[1].strip()
            if set_mhz or gset_mhz:
                self._clk_static_cfg = (set_mhz, gset_mhz)
            # CPU / GPU órajel: most (firmware mérés) és a futó beállítás (get_config)
            self.clock_info = (int(now_hz) // 1_000_000 if now_hz.isdigit() else None,
                               int(set_mhz) if set_mhz.isdigit() else None)
            self.gpu_clock = (int(gnow_hz) // 1_000_000 if gnow_hz.isdigit() else None,
                              int(gset_mhz) if gset_mhz.isdigit() else None)
            t = f"{temp / 1000:.0f} °C" if temp else "? °C"
            cpu = self._cpu_load()
            c = f"{cpu:.0f}%" if cpu is not None else "?%"
            self.st_load.set_label(f"{c} · {self._ram()} · {t}")
            if volt is None:
                self.st_power.set_label("? V")
                return
            self.st_power.set_label(f"{volt:.2f} V".replace(".", ","))
            low = volt < LOW_VOLT or (thr is not None and thr & 0x1)
            if low:
                self.st_power_btn.add_css_class("warn")
            else:
                self.st_power_btn.remove_css_class("warn")
            self.power_info = (volt, thr)
            cur_now = self.stack.get_visible_child_name()
            if cur_now == "perf":
                self.settings_ui.refresh_perf(slow=False)
            elif cur_now == "dev":
                self.settings_ui.refresh_dev(slow=False)
            elif cur_now == "about":
                self.settings_ui.refresh_about(slow=False)
            elif cur_now == "settings":
                self.settings_ui.refresh_menu()
        if self._vcg_prefix:
            vcmd = (f"V='{self._vcg_prefix}'; $V pmic_read_adc EXT5V_V; $V get_throttled; "
                    "$V measure_clock arm | sed s/^/arm_/; $V measure_clock v3d | sed s/^/v3d_/")
        else:
            # A /dev/vcio sokszor csak rootnak írható: akkor a root segéd fix, csak olvasó
            # vcgencmd lekérdezései (a nyers vcgencmd nincs a sudoersben)
            vcmd = (f"V=vcgencmd; $V get_throttled >/dev/null 2>&1 || V='{VCG_ROOT}'; "
                    "echo PTH_VCG=$V; $V pmic_read_adc EXT5V_V; $V get_throttled; "
                    "$V measure_clock arm | sed s/^/arm_/; $V get_config arm_freq; "
                    "$V measure_clock v3d | sed s/^/v3d_/; $V get_config v3d_freq")
        run_async(["sh", "-c", vcmd], done, 10)
        return True

    def _poll_vnc(self, force=False):
        if not force and self.stack.get_visible_child_name() != "home":
            return True
        self._last_vnc_poll = time.monotonic()

        def work():
            clients = pth_services_ui.detect_vnc_clients()
            GLib.idle_add(self.update_vnc_indicator, clients)
        threading.Thread(target=work, daemon=True).start()
        return True

    def update_vnc_indicator(self, clients):
        if not hasattr(self, "st_vnc_btn"):
            return False
        if clients and clients > 0:
            self.st_vnc.set_label("VNC aktív" if clients == 1 else f"VNC ({clients})")
            self.st_vnc_btn.set_visible(True)
        else:
            self.st_vnc_btn.set_visible(False)
        return False

    @staticmethod
    def _ram():
        """Ténylegesen használt memória (MemTotal - MemAvailable)."""
        info = {}
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.split()[0])
        except (OSError, ValueError):
            return "? GB"
        used = (info.get("MemTotal", 0) - info.get("MemAvailable", 0)) / 1048576
        total = info.get("MemTotal", 0) / 1048576
        return f"{used:.1f}/{total:.0f} GB".replace(".", ",")

    def _cpu_load(self):
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:]]
        except (OSError, ValueError):
            return None
        idle, total = v[3] + v[4], sum(v)
        prev = getattr(self, "_cpu_prev", None)
        self._cpu_prev = (idle, total)
        if not prev or total == prev[1]:
            return None
        return 100 * (1 - (idle - prev[0]) / (total - prev[1]))

    # ---------- hangerő (PipeWire / wpctl) ----------
    def _on_audio_event(self):
        self._vol_read()
        if self.stack.get_visible_child_name() == "audio":
            self.settings_ui._audio_read_sinks()
        elif self.stack.get_visible_child_name() == "settings":
            self.settings_ui.refresh_menu()
        return False

    def _vol_read(self):
        def done(_rc, out, _err):
            try:
                self.volume = round(float(out.split()[1]) * 100)
            except (IndexError, ValueError):
                self.st_vol.set_label("–")
                return
            muted = "MUTED" in out
            self.muted = muted
            self.st_vol.set_label("néma" if muted else f"{self.volume}%")
            cur_p = self.stack.get_visible_child_name()
            if cur_p == "audio":
                self.settings_ui._audio_sync_vol_ui()
            elif cur_p == "settings":
                self.settings_ui.refresh_menu()
                snd = self.settings_frame.impl("hang")
                if snd is not None and self.settings_frame.current == "hang":
                    snd.on_volume()
        run_async(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], done)

    def _vol_step(self, step):
        if self.volume is None:
            self._vol_read()
            return
        self.volume = max(0, min(100, self.volume + step))
        self.st_vol.set_label(f"{self.volume}%")
        spawn(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@",
               f"{self.volume / 100:.2f}"])

    # ---------- közös oldalváz ----------
    def _page(self, title, action=None, back_to="home"):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(18),
                       css_classes=["page"], margin_start=px(56), margin_end=px(56),
                       margin_top=px(34), margin_bottom=px(24))
        head = Gtk.Box(spacing=px(2))
        back = Gtk.Button(label="← Vissza", css_classes=["back"])
        back.connect("clicked", lambda *_: self.go_back(back_to))
        head.append(back)
        head.append(label(title, ["page-title"], hexpand=True, margin_start=px(34),
                          ellipsize=Pango.EllipsizeMode.END, width_chars=1, max_width_chars=1))
        if action:
            act_lbl, act_cb = action
            ab = Gtk.Button(label=act_lbl, css_classes=["back"])
            ab.connect("clicked", lambda *_: act_cb())
            head.append(ab)
        page.append(head)
        # egy sor, fix magasság: a hosszú üzenet nem tolja le és nem feszíti szét az oldalt
        status = label("", ["status", "mono"], ellipsize=Pango.EllipsizeMode.END,
                       width_chars=1, max_width_chars=1)
        page.append(status)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    propagate_natural_width=False)
        scroll.set_kinetic_scrolling(True)
        scroll.set_overlay_scrolling(True)
        scroll.set_child(content)
        page.append(scroll)
        return page, content, status

    def _row(self, text, cb, extra_css=()):
        b = Gtk.Button(label=text, css_classes=["row", *extra_css])
        b.get_child().set_xalign(0)
        b.connect("clicked", lambda *_: cb())
        return b

    # ---------- WiFi (NetworkManager / nmcli) ----------
    def _build_wifi(self):
        page, self.wifi_box, self.wifi_status = self._page(
            "WiFi", action=("Hálózatok keresése", self.scan_wifi), back_to="settings")
        return page

    def scan_wifi(self):
        self.wifi_status.set_label("hálózatok keresése…")
        clear(self.wifi_box)

        def work():
            _, out, err = run(["nmcli", "-t", "--escape", "no", "-f",
                               "IN-USE,SIGNAL,SECURITY,SSID",
                               "dev", "wifi", "list", "--rescan", "yes"], 40)
            _, saved, _ = run(["nmcli", "-t", "-f", "NAME", "con", "show"])
            nets = {}
            for line in out.splitlines():
                parts = line.split(":", 3)
                if len(parts) < 4 or not parts[3]:
                    continue
                inuse, sig, sec, ssid = parts
                sig = int(sig) if sig.isdigit() else 0
                cur = nets.get(ssid)
                nets[ssid] = (max(sig, cur[0] if cur else 0),
                              sec.strip() not in ("", "--"),
                              inuse == "*" or bool(cur and cur[2]))
            GLib.idle_add(self._wifi_show, nets, set(saved.splitlines()), err)
        threading.Thread(target=work, daemon=True).start()

    def _wifi_show(self, nets, known, err):
        clear(self.wifi_box)
        active = [s for s, (_, _, a) in nets.items() if a]
        for ssid, (sig, secured, act) in sorted(
                nets.items(), key=lambda kv: (not kv[1][2], -kv[1][0])):
            text = f"{ssid}   {sig}%{'   jelszavas' if secured else ''}"
            self.wifi_box.append(self._row(
                text, lambda s=ssid, sec=secured, a=act: self._wifi_click(s, sec, s in known, a),
                ("on",) if act else ()))
        if active:
            self.wifi_status.set_label(f"csatlakozva: {active[0]}")
        elif nets:
            self.wifi_status.set_label(f"{len(nets)} hálózat – koppints a csatlakozáshoz")
        else:
            self.wifi_status.set_label("nincs találat " + err.strip()[:120])

    def _wifi_click(self, ssid, secured, known, active):
        if active:
            self.wifi_status.set_label(f"már csatlakozva: {ssid}")
        elif secured and not known:
            self._ask_password(ssid, lambda pw: self._wifi_connect(ssid, pw))
        else:
            self._wifi_connect(ssid, None)

    def _wifi_connect(self, ssid, pw):
        self.wifi_status.set_label(f"csatlakozás: {ssid}…")

        def done(rc, out, err):
            if rc == 0:
                self.scan_wifi()
                self._poll_status()
            elif not pw and ("Secrets" in err or "password" in err.lower()):
                self._ask_password(ssid, lambda p: self._wifi_connect(ssid, p))
            else:
                # A sikertelen új profilt a wifi_connect már törölte (a régit nem)
                self.wifi_status.set_label("nem sikerült: " + (err.strip() or out.strip())[:140])
        wifi_connect_async(ssid, pw, done, 60)

    def _ask_password(self, ssid, on_ok):
        self._open_password(f"WiFi: {ssid}", "Add meg a hálózat jelszavát",
                            "Csatlakozás", "wifi", on_ok)

    # ---------- beépített jelszóoldal (WiFi + SMB, külön ablak nélkül) ----------
    def _build_password(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(18),
                       css_classes=["page"], margin_start=px(56), margin_end=px(56),
                       margin_top=px(34), margin_bottom=px(24))
        head = Gtk.Box(spacing=px(2))
        back = Gtk.Button(label="← Vissza", css_classes=["back"])
        back.connect("clicked", lambda *_: self._pw_close())
        head.append(back)
        self.pw_title = label("", ["page-title"], hexpand=True, margin_start=px(34),
                              ellipsize=Pango.EllipsizeMode.END, width_chars=1, max_width_chars=1)
        head.append(self.pw_title)
        page.append(head)

        # A felső ~25%-ban van minden (cím, mező, gombok), így az alul felugró
        # képernyő-billentyűzet (squeekboard) sem 1080p-n, sem 720p-n nem takarja.
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(16),
                       valign=Gtk.Align.START, margin_top=px(8))
        self.pw_sub = label("", ["info-s", "mono", "dim"],
                            ellipsize=Pango.EllipsizeMode.END, width_chars=1, max_width_chars=1)
        form.append(self.pw_sub)

        row = Gtk.Box(spacing=px(8))
        self.pw_entry = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True,
                                          placeholder_text="Jelszó…")
        self.pw_entry.connect("activate", lambda *_: self._pw_submit())
        row.append(self.pw_entry)
        cancel = Gtk.Button(label="Mégse", css_classes=["back"])
        cancel.connect("clicked", lambda *_: self._pw_close())
        self.pw_ok = Gtk.Button(label="Mentés", css_classes=["back", "on"])
        self.pw_ok.connect("clicked", lambda *_: self._pw_submit())
        row.append(cancel)
        row.append(self.pw_ok)
        form.append(row)

        page.append(form)
        self._pw_return = "home"
        self._pw_cb = None
        return page

    def _open_password(self, title, subtitle, ok_label, return_page, on_ok):
        self.pw_title.set_label(title)
        self.pw_sub.set_label(subtitle)
        self.pw_ok.set_label(ok_label)
        self.pw_entry.set_text("")
        self._pw_return = return_page
        self._pw_cb = on_ok
        self.show("password")
        self.pw_entry.grab_focus()
        if not os.environ.get("PTH_TEST"):
            set_osk_visible(True)

    def _pw_close(self):
        self.pw_entry.set_text("")
        self._pw_cb = None
        set_osk_visible(False)
        self.show(self._pw_return, push=False)

    def _pw_submit(self):
        pw = self.pw_entry.get_text()
        cb = self._pw_cb
        ret = self._pw_return
        self.pw_entry.set_text("")
        self._pw_cb = None
        set_osk_visible(False)
        self.show(ret, push=False)
        if pw and cb:
            cb(pw)

    # ---------- Bluetooth ----------
    def _build_bt(self):
        page, self.bt_box, self.bt_status = self._page(
            "Bluetooth", action=("Eszközök keresése", lambda: self.scan_bt()), back_to="settings")
        return page

    def scan_bt(self, scan=True, msg=None):
        if scan:
            self.bt_status.set_label("keresés 8 mp… a hangszóró legyen párosító módban")
        clear(self.bt_box)
        self._bt_append_saved_banner()

        def devs(*flt):
            _, out, _ = run(["bluetoothctl", "devices", *flt])
            res = {}
            for line in out.splitlines():
                p = line.split(" ", 2)
                if len(p) == 3 and p[0] == "Device":
                    res[p[1]] = p[2]
            return res

        def work():
            run(["bluetoothctl", "power", "on"])
            if scan:
                run(["bluetoothctl", "--timeout", "8", "scan", "on"], 20)
            GLib.idle_add(self._bt_show, devs(), devs("Paired"), devs("Connected"), msg)
        threading.Thread(target=work, daemon=True).start()

    def _bt_append_saved_banner(self):
        aud = SETTINGS.get("audio") or {}
        mac = (aud.get("bt_last_mac") or "").strip()
        name = (aud.get("bt_last_name") or mac).strip()
        if not mac:
            self.bt_box.append(label(
                "Automatikus újracsatlakozás: a következő csatlakoztatott eszközt megjegyzi a rendszer.",
                ["info-s", "mono", "dim"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                width_chars=1, max_width_chars=1, margin_bottom=px(8)))
            return
        row = Gtk.Box(spacing=px(8), margin_bottom=px(10))
        row.append(label(
            f"Indításkor automatikusan újracsatlakozik: {name} ({mac})",
            ["info-s", "mono"], hexpand=True, wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR, width_chars=1, max_width_chars=1))
        clr = Gtk.Button(css_classes=["back"])
        btn_label(clr, "Elfelejtés")
        clr.connect("clicked", lambda *_: self._bt_forget_saved())
        row.append(clr)
        self.bt_box.append(row)

    def _bt_forget_saved(self):
        aud = SETTINGS.setdefault("audio", {})
        aud["bt_last_mac"] = ""
        aud["bt_last_name"] = ""
        pth_settings.save(SETTINGS)
        self.scan_bt(scan=False, msg="Megjegyzett Bluetooth eszköz törölve")

    def _bt_show(self, all_devs, paired, conn, msg):
        clear(self.bt_box)
        self._bt_append_saved_banner()
        items = [(mac, name) for mac, name in all_devs.items()
                 if name != mac.replace(":", "-")]
        items.sort(key=lambda x: (x[0] not in conn, x[0] not in paired, x[1].lower()))
        for mac, name in items:
            if mac in conn:
                text, css = f"{name}   csatlakozva · koppints a leválasztáshoz", ("on",)
            elif mac in paired:
                text, css = f"{name}   párosítva", ()
            else:
                text, css = f"{name}   új", ()
            self.bt_box.append(self._row(
                text, lambda m=mac, n=name, c=mac in conn, p=mac in paired:
                self._bt_action(m, n, c, p), css))
        self.bt_status.set_label(msg or (f"{len(items)} eszköz" if items
                                         else "nincs találat – Eszközök keresése"))

    def _bt_action(self, mac, name, connected, paired):
        if connected:
            self.bt_status.set_label(f"leválasztás: {name}…")
            cmds = [["bluetoothctl", "disconnect", mac]]
        else:
            self.bt_status.set_label(f"párosítás és csatlakozás: {name}…")
            cmds = ([] if paired else [["bluetoothctl", "pair", mac]]) + [
                ["bluetoothctl", "trust", mac], ["bluetoothctl", "connect", mac]]
        auto_switch = bool((SETTINGS.get("audio") or {}).get("bt_auto_switch", True))

        def work():
            ok, msg = True, ""
            for c in cmds:
                rc, out, err = run(c, 30)
                if rc != 0:
                    ok = False
                    lines = (err or out).strip().splitlines()
                    msg = lines[-1] if lines else "ismeretlen hiba"
                    break
            if ok and not connected:
                # Megjegyzés indításkori automatikus újracsatlakozáshoz (a közös SETTINGS
                # csak a fő szálon módosul) + BT hangkimenet váltás
                GLib.idle_add(self._bt_remember, mac, name)
                if auto_switch:
                    time.sleep(1.5)
                    pth_audio.switch_output("bt", bt_mac=mac)
            elif ok and connected:
                # BT leválasztásakor vissza a kijelző (HDMI) kimenetre
                time.sleep(0.5)
                pth_audio.switch_output("hdmi")
            GLib.idle_add(self._bt_done,
                          (f"csatlakozva és megjegyezve: {name}" if not connected else f"leválasztva: {name}")
                          if ok else f"{name}: {msg}")
        threading.Thread(target=work, daemon=True).start()

    def _bt_remember(self, mac, name):
        aud = SETTINGS.setdefault("audio", {})
        aud["bt_last_mac"] = mac.upper()
        aud["bt_last_name"] = name
        pth_settings.save(SETTINGS)
        return False

    def _bt_done(self, text):
        self.scan_bt(scan=False, msg=text)
        GLib.timeout_add_seconds(2, lambda: (self._poll_status(), False)[1])

    # --- ventilátor (Teljesítmény és hűtés oldal) ---
    def _fan_show(self):
        su = getattr(self, "settings_ui", None)
        if su is None or not hasattr(su, "fan_info"):
            return
        has, manual, pct, rpm = fan_state()
        temp = read_int(f"{THERMAL}/temp")
        cpu = f" · CPU {temp / 1000:.0f} °C" if temp else ""
        if not has:
            su.fan_info.set_label("nincs ventilátor a Pi ventilátor-csatlakozóján")
            su.fan_info2.set_label("(vagy a kernel nem látja)")
            for b in su.fan_btns.values():
                b.set_sensitive(False)
            return
        parts = ["kézi" if manual else "automatikus"]
        if pct is not None:
            parts.append(f"{pct}%")
        if rpm is not None:
            parts.append(f"{rpm} ford/perc" if rpm else "áll")
        su.fan_info.set_label(" · ".join(parts) + cpu)
        su.fan_info2.set_label(f"{FAN_SAFE_TEMP} °C felett magától automatikusra vált"
                               if manual else "a CPU hőmérséklete szerint szabályoz")
        want = self.cfg.get("fan", "auto")
        if manual and not isinstance(want, int):
            want = None
        for k, b in su.fan_btns.items():
            b.set_sensitive(True)
            if k == want or (k == "auto" and not manual):
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

    # --- kijelző felbontás-próba oldal ---
    def _build_ask(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["page"],
                       spacing=px(18), valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        page.append(label("Megtartod az új felbontást?", ["ask-title"], xalign=0.5))
        self.ask_sub = label("", ["info", "mono", "dim"], xalign=0.5)
        page.append(self.ask_sub)
        self.ask_count = label("", ["ask-count"], xalign=0.5)
        page.append(self.ask_count)
        row = Gtk.Box(spacing=px(2), homogeneous=True)
        keep = Gtk.Button(label="Megtartom", css_classes=["ask-btn", "on"],
                          width_request=px(460))
        back = Gtk.Button(label="Vissza", css_classes=["ask-btn"], width_request=px(460))
        keep.connect("clicked", lambda *_: self._ask_answer(True))
        back.connect("clicked", lambda *_: self._ask_answer(False))
        row.append(keep)
        row.append(back)
        page.append(row)
        page.append(label("Nyitott Chromium ablakok: zárd be és nyisd meg újra őket,"
                          " hogy az új méretet kapják.",
                          ["info-s", "mono", "dim"], xalign=0.5, margin_top=px(18),
                          wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=52))
        self.ask_src = 0
        self.ask_trial = None
        return page

    def _ask_check(self):
        t = load_json(DISPLAY_TRIAL, None)
        if not t or t.get("deadline", 0) <= time.time():
            return
        self.ask_trial = t
        self.ask_sub.set_label(f"{t['new'].replace('x', '×')} · ha nem válaszolsz,"
                               f" visszaáll erre: {t['old'].replace('x', '×')}")
        self.show("ask")
        self._ask_tick()
        self.ask_src = GLib.timeout_add(250, self._ask_tick)

    def _ask_tick(self):
        t = self.ask_trial
        if not t:
            self.ask_src = 0
            return False
        left = t["deadline"] - time.time()
        if left <= 0:
            self.ask_src = 0
            self._ask_answer(False)
            return False
        self.ask_count.set_label(str(int(math.ceil(left))))
        return True

    def _ask_answer(self, keep):
        if not self.ask_trial:
            return
        self.ask_trial = None
        if self.ask_src:
            GLib.source_remove(self.ask_src)
            self.ask_src = 0
        if keep:
            run_async(["python3", DISPLAY_SCRIPT, "keep"])
            self.show("display")
            self.settings_ui.disp_status.set_label("megtartva · a Chromium ablakait nyisd meg újra")
        else:
            self.ask_count.set_label("…")
            self.ask_sub.set_label("visszaállítás…")
            spawn(["python3", DISPLAY_SCRIPT, "revert"])

    # --- CPU / GPU órajel ---
    def _clock_open(self, t):
        """Felugró lista: minden fokozat egy érintésre méretezett sor, megjegyzéssel."""
        su = self.settings_ui
        _b, pop = su.clk_btn[t]
        steps, cur, ver, nxt, kv = clock_model(t)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        box.set_size_request(px(860), -1)
        box.append(label(f"{t.upper()} ÓRAJEL", ["key", "mono"], margin_bottom=px(8),
                         margin_start=px(6), margin_top=px(6)))
        for v in steps:
            notes = [n for n in (step_note(t, v),) if n]
            if v == cur:
                notes.append("jelenlegi")
            ok = v <= ver or v == nxt
            if v <= ver:
                e = result_text(kv, t, v)
                notes.append("bevált" + (f" · {e}" if e else ""))
            elif v == nxt:
                notes.append("próba: 10 perc figyelés + 2 perc terhelésteszt")
                if t == "cpu" and v > CPU_DEFAULT:
                    o = kv.get(f"ovd_{v}") or (kv.get(f"ovd_{ver}") if ver > CPU_DEFAULT else "")
                    if o and o.isdigit() and int(o) > 0:
                        notes.append(f"+{mv_text(int(o))} mV")
            else:
                notes.append(f"előbb a {nxt} próbája")
            item = Gtk.Button(css_classes=["row", "opt"] + (["on"] if v == self.clk_sel.get(t) else []))
            hb = Gtk.Box(spacing=px(24))
            hb.append(label(f"{v} MHz", ["opt-val"]))
            hb.append(label(" · ".join(notes), ["info-s", "dim"], hexpand=True,
                            ellipsize=Pango.EllipsizeMode.END))
            item.set_child(hb)
            item.set_sensitive(ok)
            item.connect("clicked", lambda _i, vv=v: self._clock_pick(t, vv))
            box.append(item)
        pop.set_child(box)
        pop.popup()

    def _clock_pick(self, t, v):
        self.settings_ui.clk_btn[t][1].popdown()
        self.clk_sel[t] = v
        other = "gpu" if t == "cpu" else "cpu"
        self.clk_sel[other] = clock_model(other)[1]
        self.clk_armed = False
        self._clock_show()

    def _clock_show(self):
        su = getattr(self, "settings_ui", None)
        if su is None or not hasattr(su, "clk_btn"):
            return
        trial = read_kv(CLOCK_TRIAL)
        volt, _thr = getattr(self, "power_info", (None, None))
        up = uptime() or 0
        models, measured = {}, ""
        for t in ("cpu", "gpu"):
            steps, cur, ver, nxt, kv = models[t] = clock_model(t)
            if t not in self.clk_sel or trial:
                self.clk_sel[t] = cur
            b, _pop = su.clk_btn[t]
            btn_label(b, f"{t.upper()} órajel: {self.clk_sel[t]} MHz ▾", xalign=0.5)
            b.set_sensitive(not trial)
            running = getattr(self, "clock_info" if t == "cpu" else "gpu_clock", (None, None))[1]
            parts = [f"{t.upper()} {cur} MHz"]
            if trial.get("type") == t:
                newv = int(trial.get("new", "0") or 0)
                rt = self._trial_rt if (self._trial_rt or {}).get("type") == t else None
                if running != newv or not rt:
                    parts.append(f"próba újraindítás után (most {running or '?'} MHz)")
                else:
                    el = up - rt["start"]
                    parts.append(f"próba, még {max(0, int(TRIAL_SECONDS - el)) // 60 + 1} perc")
                    measured = "próba eddig: " + " · ".join(x for x in (
                        f"max {rt['max_t']:.0f} °C" if rt.get("max_t") else "",
                        f"min {num(rt['min_v'], 2)} V" if rt.get("min_v") else "") if x)
                    parts.append({"wait": f"terhelésteszt {max(0, int(LOAD_START - el))} mp múlva",
                                  "run": "terhelésteszt fut",
                                  "done": "terhelésteszt rendben"}.get(rt.get("test"), ""))
            elif cur <= ver:
                e = result_text(kv, t, cur)
                parts.append("bevált" + (f" · {e}" if e else ""))
            if running and running != cur and trial.get("type") != t:
                parts.append(f"most {running}, újraindítás után {cur}")
            if t == "cpu":
                o = fw_cfg("over_voltage_delta")
                if o:
                    parts.append(f"+{mv_text(o)} mV")
            su.clk_info[t].set_label(" · ".join(p for p in parts if p))
        vtxt = f"{num(volt, 2)} V" if volt else "? V"
        su.clk_msg.set_label(read_text(CLOCK_MSG) or measured or f"táp {vtxt} · felfelé egy fokozat,"
                             " próbával · hibánál vissza")
        self._clk_models = models
        if self.clk_armed:
            return
        su.clk_save.remove_css_class("danger")
        if trial:
            self.clk_save_mode = ("abort",)
            text = f"Próba megszakítása – vissza {trial.get('prev', '?')} MHz-re"
            su.clk_save.add_css_class("danger")
        else:
            changed = [t for t in ("cpu", "gpu") if self.clk_sel[t] != models[t][1]]
            if changed:
                t = changed[0]
                v = self.clk_sel[t]
                self.clk_save_mode = ("set", t, v)
                text = "Mentés és újraindítás" + (f" – {v} MHz próbája" if v > models[t][2] else "")
                su.clk_save.add_css_class("danger")
            else:
                self.clk_save_mode = None
                text = "Mentés és újraindítás"
        btn_label(su.clk_save, text, xalign=0.0)
        su.clk_save.set_sensitive(self.clk_save_mode is not None)

    def _clock_save_clicked(self, _b):
        su = self.settings_ui
        if not getattr(self, "clk_save_mode", None):
            return
        if self.clk_save_mode[0] == "set" and self.timer_end:
            su.perf_status.set_label("Fut az időzítő – előbb állítsd le az újraindítás előtt")
            return
        if not self.clk_armed:
            self.clk_armed = True
            cur_txt = su.clk_save.get_child().get_label()
            btn_label(su.clk_save, cur_txt + " – biztos? koppints újra", xalign=0.0)

            def reset():
                self._clk_arm_src = 0
                if self.clk_armed:
                    self.clk_armed = False
                    self._clock_show()
                return False
            if self._clk_arm_src:
                GLib.source_remove(self._clk_arm_src)
            self._clk_arm_src = GLib.timeout_add_seconds(4, reset)
            return
        if self._clk_arm_src:
            GLib.source_remove(self._clk_arm_src)
            self._clk_arm_src = 0
        self.clk_armed = False
        mode = self.clk_save_mode
        if mode[0] == "abort":
            self._trial_stop_load()

            def stopped(rc, _o, err):
                self._trial_forget()
                e = err.strip().splitlines()
                su.perf_status.set_label("próba megszakítva · újraindítás után az előző érték"
                                         if rc == 0 else "megszakítás: " + (e[-1] if e else "nem sikerült"))
                self._clock_show()
            run_async(root_cmd("clock", "abort"), stopped, 20)
            return
        _m, t, v = mode
        volt, thr = getattr(self, "power_info", (None, None))
        if v > self._clk_models[t][1] and ((thr or 0) & 0x1 or (volt and volt < LOW_VOLT)):
            su.perf_status.set_label("most is alacsony a feszültség – emelés nem ajánlott")
            return

        def done(rc, _out, err):
            if rc != 0:
                e = err.strip().splitlines()
                su.perf_status.set_label("órajel: " + (e[-1] if e else "nem sikerült"))
                self._clock_show()
                return
            su.perf_status.set_label(f"{t.upper()} {v} MHz mentve · újraindítás…")
            GLib.timeout_add_seconds(2, lambda: spawn(["systemctl", "reboot"]) and False)
        run_async(root_cmd("clock", t, v), done, 20)

    def _trial_forget(self):
        self._trial_rt = None
        self.clk_sel = {}
        try:
            os.remove(TRIAL_STATE)
        except OSError:
            pass

    def _trial_load(self, t, newv, thr):
        rt = self._trial_rt or load_json(TRIAL_STATE, {})
        if (rt.get("boot"), rt.get("type"), rt.get("new")) != (boot_id(), t, newv):
            rt = {"boot": boot_id(), "type": t, "new": newv, "start": uptime() or 0,
                  "start_epoch": time.time(), "max_t": 0, "min_v": None,
                  "base": (thr or 0) & 0xF0000, "test": "wait", "jrn": 0}
        elif rt.get("test") == "run" and self._load_proc is None:
            rt["test"] = "wait"
        self._trial_rt = rt
        return rt

    def _trial_save(self):
        try:
            os.makedirs(os.path.dirname(TRIAL_STATE), exist_ok=True)
            with open(TRIAL_STATE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self._trial_rt, f)
            os.replace(TRIAL_STATE + ".tmp", TRIAL_STATE)
        except OSError:
            pass

    def _clock_watch(self):
        trial = read_kv(CLOCK_TRIAL)
        if not trial or self._trial_busy:
            return True
        t = trial.get("type")
        try:
            newv = int(trial.get("new", ""))
        except ValueError:
            return True
        running = getattr(self, "clock_info" if t == "cpu" else "gpu_clock", (None, None))[1]
        if t not in ("cpu", "gpu") or running != newv:
            return True
        volt, thr = getattr(self, "power_info", (None, None))
        rt = self._trial_load(t, newv, thr)
        up = uptime() or 0
        temp = (read_int("/sys/class/thermal/thermal_zone0/temp") or 0) / 1000
        rt["max_t"] = max(rt.get("max_t") or 0, temp)
        if volt:
            rt["min_v"] = min(rt["min_v"], volt) if rt.get("min_v") else volt
        reason = trial_reason(thr, rt["base"], temp)
        if reason:
            self._trial_end(t, newv, reason)
            return True
        if up - rt.get("jrn", 0) >= 30:
            rt["jrn"] = up

            def jdone(rc, out, _e, tt=t, u=newv):
                if rc == 0 and "ndervoltage" in out and not self._trial_busy:
                    self._trial_end(tt, u, "voltage")
            run_async(["journalctl", "-k", "-b", "--since", f"@{int(rt['start_epoch'])}",
                       "-g", "Undervoltage detected", "-q", "--no-pager", "-o", "cat"], jdone, 15)
        if rt.get("test") == "wait" and up - rt["start"] >= LOAD_START:
            self._trial_load_test(t, newv)
        elif up - rt["start"] >= TRIAL_SECONDS and rt.get("test") == "done":
            self._trial_end(t, newv, None)
            return True
        self._trial_save()
        if self.stack.get_visible_child_name() == "perf":
            self._clock_show()
        return True

    def _trial_load_test(self, t, newv):
        """2 perces terhelésteszt a háttérben (CPU: stress-ng ellenőrzéssel, GPU: glmark2)."""
        cmd, ok_rc = LOAD_CMDS[t]
        if os.environ.get("PTH_LOAD_CMD"):
            cmd, ok_rc = os.environ["PTH_LOAD_CMD"].split(), (0,)
        self._trial_rt["test"] = "run"

        def worker():
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     text=True, start_new_session=True)
            except OSError:
                GLib.idle_add(finish, 127, "")
                return
            self._load_proc = p
            try:
                _o, err = p.communicate(timeout=LOAD_SECONDS + 60)
            except subprocess.TimeoutExpired:
                p.kill()
                _o, err = p.communicate()
            GLib.idle_add(finish, p.returncode, err or "")

        def finish(rc, err):
            killed = self._load_proc is None
            self._load_proc = None
            rt = self._trial_rt
            if killed or self._trial_busy or not rt or rt.get("new") != newv:
                return False
            if rc in ok_rc:
                rt["test"] = "done"
                self._trial_save()
            elif rc == 127:
                self._trial_busy = True

                def aborted(_rc, _o, _e):
                    self._trial_busy = False
                    self._trial_forget()
                    self.show("perf")
                    self.settings_ui.perf_status.set_label(
                        "a terhelésteszt nem futott (hiányzik: "
                        f"{cmd[cmd.index('nice') + 3] if 'nice' in cmd else cmd[2]})"
                        " · próba megszakítva – futtasd a config.sh-t")
                run_async(root_cmd("clock", "abort"), aborted, 20)
            else:
                print(f"terhelésteszt ({t}, {newv} MHz): kilépési kód {rc}: {err.strip()[-300:]}",
                      file=sys.stderr)
                self._trial_end(t, newv, "load")
            return False
        threading.Thread(target=worker, daemon=True).start()

    def _trial_stop_load(self):
        p, self._load_proc = self._load_proc, None
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, 15)
            except OSError:
                pass

    def _trial_end(self, t, newv, reason):
        """reason None = sikeres próba (bevált), különben a root segéd visszaállít."""
        if self._trial_busy:
            return
        self._trial_busy = True
        self._trial_stop_load()
        rt = self._trial_rt or {}
        if reason is None:
            maxt = f"{rt.get('max_t') or 0:.0f}"
            minv = f"{rt['min_v']:.2f}" if rt.get("min_v") else "-"
            args = ("clock", "ok", t, maxt, minv)
        else:
            args = ("clock", "fail", t, reason)

        def done(rc, _out, err):
            self._trial_busy = False
            su = self.settings_ui
            if rc != 0:
                e = err.strip().splitlines()
                su.perf_status.set_label("órajel-próba: " + (e[-1] if e else "nem sikerült"))
                return
            self._trial_forget()
            if reason is None:
                su.perf_status.set_label(f"{t.upper()} {newv} MHz bevált")
            else:
                self.show("perf")
                su.perf_status.set_label(read_text(CLOCK_MSG) or f"{t.upper()} {newv} MHz: vissza")
            self._clock_show()
        run_async(root_cmd(*args), done, 20)

    def _fan_set(self, key, msg=None):
        def done(rc, _out, err):
            su = getattr(self, "settings_ui", None)
            if rc == 0:
                self.cfg["fan"] = key
                save_json(STATE_PATH, self.cfg)
                if msg and su is not None:
                    su.perf_status.set_label(msg)
            else:
                e = err.strip().splitlines()
                e = e[-1] if e else "ismeretlen hiba"
                if "password" in e or "jelszó" in e or "sudo" in e:
                    e = "nincs jogosultság – futtasd újra a config.sh-t"
                if su is not None:
                    su.perf_status.set_label(f"ventilátor: {e}")
            self._fan_show()
        run_async(["sudo", "-n", ROOT_HELPER, "fan", str(key)], done, 10)
        return True

    # --- SSD ---
    def _ssd_collect_text(self):
        if not self.disk:
            self.disk = root_disk()
        d = self.disk
        if not d:
            return "a rendszerlemez nem található"
        _, out, _ = run(["lsblk", "-dno", "MODEL,SIZE,TRAN", f"/dev/{d}"], 5)
        desc = " ".join(out.split()) or d
        lines = [f"{desc}  (/dev/{d})"]
        link = usb_text(*usb_link(d))
        if link:
            lines.append(link)
        lines += usb_where(d)[0]
        before = self.cfg.get("smart_type")
        t = ssd_temp(d, self.cfg)
        if self.cfg.get("smart_type") != before:
            save_json(STATE_PATH, self.cfg)
        st = os.statvfs(os.path.expanduser("~"))
        free = st.f_bavail * st.f_frsize / 1e9
        tot = st.f_blocks * st.f_frsize / 1e9
        lines.append((f"{num(t, 0)} °C" if t is not None else "hőmérséklet nem olvasható")
                     + f" · szabad {free:.0f} / {tot:.0f} GB")
        return "\n".join(lines)

    def _speed_text(self):
        r = self.cfg.get("speed")
        if not r:
            return "még nem mért (kb. 10–40 mp, közben ne indíts más programot)"
        return (f"utolsó mérés {r['when']}:  írás {r['write']:.0f} MB/s · "
                f"olvasás {r['read']:.0f} MB/s")

    def _speed_start(self):
        su = self.settings_ui
        if self.speed_running:
            return
        st = os.statvfs(os.path.expanduser("~"))
        if st.f_bavail * st.f_frsize < (SPEED_MB + 1024) * 1048576:
            su.speed_info.set_label("kevés a szabad hely a méréshez")
            return
        self.speed_running = True
        su.speed_btn.set_sensitive(False)
        su.speed_info.set_label("mérés indul…")

        def prog(txt):
            GLib.idle_add(su.speed_info.set_label, txt)

        def work():
            try:
                res = speed_test(os.path.expanduser("~/.cache/pi5-touch-home"), SPEED_MB, prog)
            except OSError as e:
                res = e
            GLib.idle_add(self._speed_done, res)
        threading.Thread(target=work, daemon=True).start()

    def _speed_done(self, res):
        su = self.settings_ui
        self.speed_running = False
        su.speed_btn.set_sensitive(True)
        if isinstance(res, Exception):
            su.speed_info.set_label(f"a mérés nem sikerült: {res}")
            return
        w, r = res
        self.cfg["speed"] = {"write": w, "read": r,
                             "when": now().strftime("%m.%d. %H:%M")}
        save_json(STATE_PATH, self.cfg)
        su.speed_info.set_label(self._speed_text())

    # --- indulás ---
    def _boot_mark(self):
        """Első kirajzolás: hány másodperccel a kernel indulása után jelent meg a
        kezdőlap. Indításonként egyszer (a launcher újraindulása nem számít)."""
        up = uptime()
        boot_id = read_text("/proc/sys/kernel/random/boot_id")
        if up is None or not boot_id:
            return False
        hist = load_json(BOOT_LOG, [])
        if any(b.get("id") == boot_id for b in hist):
            return False

        def work():  # a lépések (greetd, labwc, launcher indulása) a háttérben
            entry = {"id": boot_id, "launcher": round(up, 1),
                     "when": now().strftime("%Y-%m-%d %H:%M"), "steps": boot_steps()}
            h = load_json(BOOT_LOG, [])
            if not any(b.get("id") == boot_id for b in h):
                save_json(BOOT_LOG, (h + [entry])[-20:])
        threading.Thread(target=work, daemon=True).start()
        return False

    def _boot_text(self, phases):
        hist = load_json(BOOT_LOG, [])
        lines = []
        if hist:
            last = hist[-1]
            lines.append(f"a kezdőlap {num(last['launcher'])} mp-cel a kernel "
                         "indulása után jelent meg")
            st = last.get("steps") or {}
            names = (("greetd", "greetd"), ("labwc", "labwc"), ("launcher", "launcher"))
            parts = [f"{n} {num(st[k])}" for k, n in names if k in st]
            if parts:
                lines.append("indult: " + " · ".join(parts) + " mp")
        if phases:
            k, i, u = phases.get("kernel"), phases.get("initrd"), phases.get("userspace")
            if k is not None and u is not None:
                mid = f" + initrd {num(i)}" if i is not None else ""
                lines.append(f"systemd: kernel {num(k)}{mid} + szolgáltatások {num(u)}"
                             f" = {num(k + (i or 0) + u)} mp")
        if len(hist) > 1:
            prev = " · ".join(num(b["launcher"]) for b in hist[-6:-1])
            lines.append(f"előző indítások: {prev} mp")
        lines.append("(a Pi saját indítója az SSD-ről ebben nincs benne)")
        return "\n".join(lines)

    def _boot_read(self):
        def work():
            txt = self._boot_text(boot_phases())
            GLib.idle_add(self.settings_ui.boot_info.set_label, txt)
        threading.Thread(target=work, daemon=True).start()

    def _action(self, text, cb, confirm=False):
        b = Gtk.Button(css_classes=["row"] + (["danger"] if confirm else []))
        btn_label(b, text, xalign=0.0)
        armed = {"on": False, "src": 0}

        def reset():
            armed["src"] = 0
            armed["on"] = False
            btn_label(b, text, xalign=0.0)
            return False

        def clicked(_):
            if confirm and not armed["on"]:
                armed["on"] = True
                btn_label(b, f"{text} – biztos? koppints újra", xalign=0.0)
                if armed["src"]:
                    GLib.source_remove(armed["src"])
                armed["src"] = GLib.timeout_add_seconds(4, reset)
                return
            if armed["src"]:
                GLib.source_remove(armed["src"])
                armed["src"] = 0
            armed["on"] = False
            cb()
        b.connect("clicked", clicked)
        return b

    def _to_desktop(self):
        su = getattr(self, "settings_ui", None)
        if not pth_settings.has_gnome_desktop():
            if su is not None:
                su.sys_cfg_status.set_label("GNOME asztal nincs telepítve")
            return
        if not os.environ.get("LABWC_PID"):
            if su is not None:
                su.sys_cfg_status.set_label("csak a panel (labwc) módban működik")
            return
        with open(MODE_FILE, "w") as f:
            f.write("desktop\n")
        if su is not None:
            su.sys_cfg_status.set_label("váltás GNOME-ra…")
        spawn(["labwc", "--exit"])

    def android_op_begin(self):
        """Lefoglalja a közös Android-művelet jelzőt (főszálon). Hamis, ha már fut egy."""
        if self._android_op_busy:
            self._android_status("Egy Android művelet már folyamatban van…")
            return False
        self._android_op_busy = True
        return True

    def android_op_end(self):
        self._android_op_busy = False
        au = getattr(self, "android_ui", None)
        if au is not None and self.stack.get_visible_child_name() == "android_cfg":
            au.refresh(slow=True)
        fr = getattr(self, "settings_frame", None)
        if fr is not None and fr.current == "android" and                 self.stack.get_visible_child_name() == "settings":
            fr.impl("android").refresh_live()
        return False

    def _android_start(self):
        if not self.android_op_begin():
            return
        self._android_status("Android indítása…")
        lab_pair = self.app_subs.get("android")
        if lab_pair:
            lab_pair[0].set_label("Android indítása…")

        def progress(m):
            def apply():
                # Csempés indítás közben a csempe saját visszajelzése az irányadó
                al = self._active_launch
                if lab_pair and not (al and al["sub_lbl"] is lab_pair[0]):
                    lab_pair[0].set_label(m)
                return False
            GLib.idle_add(apply)

        def work():
            try:
                ok, msg = pth_android.start_session_and_wait(
                    on_progress=progress if lab_pair else None,
                )
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"Android indítási hiba: {e}"

            def done():
                # Az utolsó haladásüzenet („Android betöltése…”) ne ragadjon be a csempén
                al = self._active_launch
                if lab_pair and not (al and al["sub_lbl"] is lab_pair[0]):
                    lab_pair[0].set_label(lab_pair[1])
                self._android_status(msg)
                if getattr(self, "android_sleep", None) is not None and ok:
                    self.android_sleep.reset_activity()
                self.android_op_end()
                self._poll_status(force=True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    def _run_preload(self):
        pth_preload.start_background_preload(CHROME, sync_webapps_fn=sync_webapps)
        return False

    def _autostart_android(self):
        if not bool((SETTINGS.get("android") or {}).get("autostart", False)):
            return False
        if not pth_android.is_installed():
            return False
        if not self.android_op_begin():
            return False

        def work():
            try:
                if not pth_android.is_running():
                    pth_android.start_session_and_wait()
            except Exception:  # noqa: BLE001
                pass

            def done():
                self.android_op_end()
                self._poll_status(force=True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()
        return False

    def _android_stop(self):
        if not self.android_op_begin():
            return
        self._android_status("Android leállítása…")

        def work():
            try:
                _ok, msg = pth_android.stop_session()
            except Exception as e:  # noqa: BLE001
                msg = f"Android leállítási hiba: {e}"

            def done():
                self._android_status(msg)
                self.android_op_end()
                self._poll_status(force=True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    def _check_read(self):
        cmd_env = os.environ.get("PTH_CHECK_CMD")
        cmd = (cmd_env.split() if cmd_env else ["pi5-touch-home-check"]) + ["--brief"]

        def done(rc, out, _err):
            txt = (out or "").strip().splitlines()
            if txt:
                self.check_summary = txt[0]
            elif rc == 0:
                self.check_summary = "minden rendben"
            else:
                self.check_summary = None
            cur = self.stack.get_visible_child_name()
            if cur == "about":
                self.settings_ui.refresh_about(slow=False)
            elif cur == "settings":
                self.settings_ui.refresh_menu()
        run_async(cmd, done, 15)

    # ---------- összes app ----------
    def _build_drawer(self):
        page, content, self.drawer_status = self._page("Összes app")
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                min_children_per_line=4, max_children_per_line=6,
                                row_spacing=px(2), column_spacing=px(2), homogeneous=True)
        content.append(self.flow)
        # A lista a háttérben épül fel induláskor; megnyitáskor csak akkor újra,
        # ha közben változtak a telepített appok (Gio.AppInfoMonitor "changed").
        self.drawer_dirty = True
        self.app_monitor = Gio.AppInfoMonitor.get()
        self.app_monitor.connect("changed", self._drawer_changed)
        GLib.timeout_add_seconds(2, lambda: (threading.Thread(target=sync_webapps, daemon=True).start(), False)[1])
        GLib.timeout_add_seconds(3, self._drawer_bg)
        # új / törölt Chromium webapp (Asztal mappa) → másolat frissítése (debounce)
        self.desk_mon = Gio.File.new_for_path(desktop_dir()).monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self.desk_mon.connect("changed", self._on_desktop_dir_changed)
        return page

    def _on_desktop_dir_changed(self, *_):
        if self._desk_sync_src:
            GLib.source_remove(self._desk_sync_src)
        def fire():
            self._desk_sync_src = 0
            threading.Thread(target=sync_webapps, daemon=True).start()
            return False
        self._desk_sync_src = GLib.timeout_add_seconds(2, fire)

    def _drawer_bg(self):
        if self.drawer_dirty:
            self._fill_drawer()
        return False

    def _drawer_changed(self, *_):
        self.drawer_dirty = True
        if self.stack.get_visible_child_name() == "apps":
            GLib.timeout_add_seconds(1, self._drawer_bg)

    def _fill_drawer(self):
        self.drawer_dirty = False
        apps = [a for a in Gio.AppInfo.get_all()
                if pth_app_filter.should_show_app_info(a, SETTINGS)]
        apps.sort(key=lambda a: a.get_display_name().lower())
        sig = [(a.get_id() or "", a.get_display_name() or "") for a in apps]
        if sig == self._drawer_sig:
            return
        self._drawer_sig = sig
        self._drawer_gen += 1
        gen = self._drawer_gen
        clear(self.flow)
        self.drawer_status.set_label(f"{len(apps)} alkalmazás · hosszan nyomva: Kezdőlapra")

        pos = {"i": 0}

        def add_batch():
            if gen != self._drawer_gen:
                return False
            end = min(len(apps), pos["i"] + 12)
            for idx in range(pos["i"], end):
                a = apps[idx]
                b = Gtk.Button(css_classes=["drawer-btn"], width_request=px(260),
                               height_request=px(170))
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(10))
                icon = a.get_icon()
                img = (Gtk.Image.new_from_gicon(icon) if icon
                       else Gtk.Image.new_from_icon_name("application-x-executable"))
                img.set_pixel_size(px(80))
                box.append(img)
                box.append(label(a.get_display_name(), ["drawer-name"], xalign=0.5,
                                 ellipsize=Pango.EllipsizeMode.END, max_width_chars=16))
                b.set_child(box)
                self.tiles_mgr.attach_drawer_long_press(b, a)
                b.connect("clicked", lambda _b, app=a: self._launch(app))
                self.flow.append(b)
            pos["i"] = end
            return pos["i"] < len(apps)

        if add_batch():
            GLib.idle_add(add_batch)

    def _launch(self, app):
        if self.tiles_mgr.was_just_long_pressed():
            return
        aid = app.get_id() or ""
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            self.drawer_status.set_label("Android indítása…")

            def work():
                ok, msg = pth_android.launch_app(
                    pkg,
                    on_progress=lambda m: GLib.idle_add(self.drawer_status.set_label, m),
                )
                def done():
                    if ok:
                        self.drawer_status.set_label(f"{len(self._drawer_sig or [])} alkalmazás · hosszan nyomva: Kezdőlapra")
                        self.show("home")
                    else:
                        self.drawer_status.set_label(msg)
                    return False
                GLib.idle_add(done)
            threading.Thread(target=work, daemon=True).start()
            return
        else:
            try:
                app.launch([], Gdk.Display.get_default().get_app_launch_context())
            except GLib.Error as e:
                self.drawer_status.set_label(f"nem indult: {e.message}")
                return
        self.show("home")

    # ---------- egyéb ----------
    def update_summary_text(self):
        if getattr(self, "updates_panel", None) is not None:
            return self.updates_panel.summary_text()
        return "Frissítés, GNOME" if pth_settings.has_gnome_desktop() else "Frissítés"

    def do_poweroff(self):
        spawn(["systemctl", "poweroff"])

    def do_reboot(self):
        if self.timer_end:
            return
        spawn(["systemctl", "reboot"])

    def _on_key(self, _ctrl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            cur = self.stack.get_visible_child_name()
            if cur == "clean":
                self.settings_ui.stop_clean_lock()
                return True
            if cur == "first_run":
                if self.first_run.step_idx > 0:
                    self.first_run._go(-1)
                return True
            if getattr(self, "tiles_mgr", None) and self.tiles_mgr.ctx_menu.visible:
                self.tiles_mgr.ctx_menu.hide()
                return True
            if getattr(self, "power_menu", None) and self.power_menu.visible:
                self.power_menu.hide()
                return True
            if self.alarm_on:
                self._alarm_stop()
            if cur == "password":
                self._pw_close()
                return True
            if cur == "tile_edit":
                self.tiles_mgr._edit_cancel()
                return True
            # Beállítások: a dokk „← Vissza” (Esc) előbb az aloldalról a kategóriára lép
            if cur == "settings" and self.settings_frame.back():
                return True
            if cur != "home":
                self.go_back("home")
                return True
            return True
        return False


if __name__ == "__main__":
    Launcher().run(None)
