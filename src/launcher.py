#!/usr/bin/env python3
"""Pi5 Touch Home – érintőkijelzős kezdőképernyő Raspberry Pi 5-re (labwc alatt).

Kezdőlap: nagy óra, a nap fénysávja (napkelte–napnyugta a megadott helyen),
időzítő, állapotsor (WiFi, hangszóró, hangerő, táp, hőmérséklet) és az appok.
Az alap színe a nap állását követi: éjjel sötét, nappal világos.
Külön oldalak: WiFi, Bluetooth, Rendszer, Összes app.
"""
import datetime
import glob
import importlib
import json
import math
import os
import re
import shutil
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
# a hibajelentő (apport, ha van) a sys.excepthook-on keresztül "összeomlásként"
# rögzítené. Helyette fájlba írjuk, a Rendszer oldal mutatja.
ERR_LOG = os.environ.get("PTH_ERROR_LOG") or os.path.expanduser("~/.cache/pi5-touch-home/errors.log")


def log_exception(exc_type, exc, tb):
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        ev_mod = globals().get("pth_event_log")
        if ev_mod is not None:
            ev_mod.log_event(
                "sys", "exception", "launcher", immediate=True,
                exc_type=getattr(exc_type, "__name__", str(exc_type)),
                msg=str(exc)[:200],
            )
    except Exception:  # noqa: S110  # kivételnaplózó belső ág: a hibakezelő maga nem dobhat tovább
        pass
    log_text(text)


def log_text(text):
    """Kész hibaszöveg a hibanaplóba (háttérszálról is hívható)."""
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_gl as pth_render_gl  # noqa: E402

# Pi 5 (v3d) + GTK 4.18 (Debian 13 trixie): az alapértelmezett (vulkan) lassan indul
# és görgetéskor összekeveri az ikonokat, ezért OpenGL-lel ("ngl") rajzolunk; ha az nem
# használható, processzorral. A GTK betöltése előtt kell beállítani.
pth_render_gl.setup()
pth_render_gl.return_big_blocks()

import android as pth_android  # noqa: E402
import android_sleep as pth_android_sleep  # noqa: E402
import event_log as pth_event_log  # noqa: E402
import pth_fwcfg  # noqa: E402
import settings as pth_settings  # noqa: E402

# A méret (--force-device-scale-factor) nincs itt: a display.py
# a ~/.chromium-browser.init-be írja, az /etc/chromium.d/99-pi5-touch-home minden indításnál
# beolvassa (az itteni kapcsolók felülírnák, és felbontásváltás után elavulnának).
CHROME = [
    "chromium",
    "--ozone-platform=wayland",
    "--enable-wayland-ime", "--wayland-text-input-version=3",  # billentyűzet magától
    "--touch-events=enabled",
    "--lang=hu", "--accept-lang=hu-HU,hu",                      # magyar oldalak
    "--password-store=basic",                                   # egyszemélyes konyhai gép: nincs kulcstartó-jelszó ablak
    "--ignore-gpu-blocklist", "--enable-gpu-rasterization",     # GPU-s rajzolás
    "--enable-zero-copy",
    # OverlayScrollbar: az oldal fölé rajzolt görgetősáv; a 15 képpontos sáv elnyelné a jobb szélről
    # indított „előre” húzást (ugyanez a sor áll a config.sh /etc/chromium.d fájljában is)
    "--enable-features=IntensiveWakeUpThrottling,QuickIntensiveWakeUpThrottlingAfterLoading,OverlayScrollbar",
    "--disable-features=SessionRestoreInfobar",
    "--hide-crash-restore-bubble",
    # RAM-gyorsítótár a felhasználó privát futásidejű könyvtárában (nem a közös /tmp alatt)
    "--disk-cache-dir=" + os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(),
                                       "pi5-touch-home", "chromium-cache"),
    "--disk-cache-size=134217728",
]

ANDROID_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "android.py")


def android_app(pkg):
    return ["python3", ANDROID_SCRIPT, "launch", str(pkg)]


def spawn(cmd):
    try:
        pth_settings.spawn_detached(cmd)
        return True
    except FileNotFoundError:
        return False


def spawn_app(cmd):
    """Mint a spawn, de az app túléli a Kezdőlap újraindulását."""
    try:
        pth_settings.spawn_app(cmd)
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
                    pth_settings.launch_desktop(info, ctx)
                    return True
                except (_GLib.Error, OSError):
                    pass
                fname = info.get_filename()
                if fname and shutil.which("gio"):
                    return spawn_app(["gio", "launch", fname])
        except Exception:  # noqa: BLE001, S110  # Gio/Gdk indítás opcionális: a gtk-launch tartalék ág fut
            pass
        if shutil.which("gtk-launch"):
            return spawn_app(["gtk-launch", did.removesuffix(".desktop")])
        return False
    return spawn_app(cmd)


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


def handle_open_tile_cli(idx, apps, activate_fn=None, launch_fn=None):
    """Kezeli a `launcher.py --open N` parancsot (GTK nélkül).

    A D-Bus hívás a parancs kilépési kódját adja vissza (0 = siker).
    Ha a futó launcher átvette, NEM indítja újra az appot.
    Visszaadja: 'dbus' | 'fallback' | 'invalid'
    """
    if not (0 <= idx < len(apps)):
        return "invalid"
    ent = apps[idx]
    if activate_fn is None:
        try:
            import waybar_nav as _wbn
            activate_fn = _wbn._activate_launcher_action
        except Exception:  # noqa: BLE001
            activate_fn = None
    if activate_fn is not None:
        try:
            rc = activate_fn("launch-tile", str_param=str(idx))
            if isinstance(rc, int) and not isinstance(rc, bool) and rc == 0:
                return "dbus"
        except Exception:  # noqa: S110  # opcionális D-Bus indítás: tartalékként közvetlenül indul
            pass
    if activate_fn is not None:
        try:
            _st = ent[3]
            if _st == "android" and isinstance(ent[2], list) and len(ent[2]) >= 4:
                _ak = f"android:{ent[2][3]}"
            else:
                _ak = f"win:{str(ent[4] or ent[0]).lower()}"
            activate_fn("nav-app-launched", str_param=_ak)
        except Exception:  # noqa: S110  # opcionális D-Bus értesítés: az appindítás nem állhat meg rajta
            pass
    if launch_fn is None:
        launch_fn = launch_tile_entry
    launch_fn(ent)
    return "fallback"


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
        handle_open_tile_cli(idx, APPS)
    sys.exit(0)

_PERF_T_GI0 = time.perf_counter()
import ctypes  # noqa: E402
import ctypes.util  # noqa: E402

if not (os.environ.get("PTH_TEST") and os.environ.get("PTH_NO_LAYER_PRELOAD")):
    for _ls_lib in ("libgtk4-layer-shell.so.0", ctypes.util.find_library("gtk4-layer-shell")):
        if _ls_lib:
            try:
                ctypes.CDLL(_ls_lib, mode=ctypes.RTLD_GLOBAL)
                break
            except OSError:
                continue

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402
_PERF_T_GI_MS = (time.perf_counter() - _PERF_T_GI0) * 1000.0

# ------------------------------------------------------------------
# BEÁLLÍTÁSOK (settings.json – általános alapértékek, személyes adat nélkül)
# ------------------------------------------------------------------
def _optional_import(mod_name):
    """Opcionális modul betöltése: hiba esetén naplóz, de nem állítja le a launchert."""
    try:
        return importlib.import_module(mod_name)
    except Exception:
        log_exception(*sys.exc_info())
        return None


_PERF_T_MOD0 = time.perf_counter()
pth_android_header = _optional_import("android_header")
pth_android_splash = _optional_import("android_splash")
pth_app_exit = _optional_import("app_exit")
pth_live_home = _optional_import("live_home")
import app_switcher as pth_app_switcher  # noqa: E402
import apps_page as pth_apps_page  # noqa: E402
import apps_panel as pth_apps_panel  # noqa: E402
import bar_dock as pth_bar_dock  # noqa: E402
import audio as pth_audio  # noqa: E402
import backdrop as pth_backdrop  # noqa: E402
import backdrop_sky as pth_backdrop_sky  # noqa: E402
import countdown as pth_countdown  # noqa: E402
import design as pth_design  # noqa: E402
import display as pth_display  # noqa: E402
pth_brightness = _optional_import("display_brightness")
import dock_layout as pth_dock_layout  # noqa: E402
import ds as pth_ds  # noqa: E402
import first_run as pth_first_run  # noqa: E402
pth_fullscreen_edge = _optional_import("fullscreen_edge")
pth_small_window = _optional_import("small_window")
pth_ha_service = _optional_import("ha_service")
import locate as pth_locate  # noqa: E402
pth_mpris = _optional_import("mpris")
import navigation as pth_navigation  # noqa: E402
import net_model as pth_net_model  # noqa: E402
import netops as pth_netops  # noqa: E402
import osk_proxy as pth_osk  # noqa: E402
import perf as pth_perf  # noqa: E402
pth_photo_frame = _optional_import("photo_frame_ui")
import post_update as pth_post_update  # noqa: E402
import preload as pth_preload  # noqa: E402
import screenshot as pth_screenshot  # noqa: E402
pth_quick_settings = _optional_import("quick_settings")
import running_apps as pth_running_apps  # noqa: E402
import services_ui as pth_services_ui  # noqa: E402
import settings_frame as pth_settings_frame  # noqa: E402
pth_system_theme = _optional_import("system_theme")
import tiles as pth_tiles  # noqa: E402
pth_toast = _optional_import("toast")
pth_announce_caption = _optional_import("announce_caption")
import toplevels as pth_toplevels  # noqa: E402
import updates as pth_updates  # noqa: E402
pth_vnc_guard = _optional_import("vnc_guard")
import topbar as pth_topbar  # noqa: E402
import volume_popover as pth_volume_popover  # noqa: E402
import wallpaper as pth_wallpaper  # noqa: E402
import waybar_nav as pth_waybar_nav  # noqa: E402
import nav as pth_nav  # noqa: E402
import bar_link as pth_bar_link  # noqa: E402
import nav_mode as pth_nav_mode  # noqa: E402
import weather as pth_weather  # noqa: E402
pth_widget_board = _optional_import("widget_board")
pth_widget_tray = _optional_import("widget_tray")
import apps_swipe as pth_apps_swipe  # noqa: E402
import ask_layer as pth_ask_layer  # noqa: E402
import splitter as pth_splitter  # noqa: E402
import window_pairs as pth_window_pairs  # noqa: E402
import window_thumbs as pth_window_thumbs  # noqa: E402
if not os.environ.get("PTH_TEST"):
    pth_window_thumbs.clear_all()
    pth_window_pairs.cleanup_on_launcher_start()
_PERF_T_MOD_MS = (time.perf_counter() - _PERF_T_MOD0) * 1000.0
pth_perf.install_subprocess_hook()
pth_perf.mark("import_gi", _PERF_T_GI_MS)
pth_perf.mark("import_modules", _PERF_T_MOD_MS)

# A régi (v0.2) oldalnevek a két paneles Beállítások útvonalaira (PTH_DEMO_PAGE, régi szkriptek)
DEMO_PAGE_ALIASES = {
    "system": "settings:rendszer/orajel", "perf": "settings:rendszer",
    "about": "settings:rendszer/nevjegy", "sys_cfg": "settings:rendszer/frissites",
    "dev": "settings:fejlesztoi", "home_cfg": "settings:hely_ido",
    "wifi": "settings:halozat/wifi", "bt": "settings:halozat/bluetooth",
    "audio": "settings:hang", "display": "settings:kijelzo", "tiles": "settings:kezdolap",
    "android_cfg": "settings:android", "services": "settings:szolgaltatasok",
    "svc_speaker": "settings:szolgaltatasok/bemondasok", "svc_smb": "settings:szolgaltatasok/smb",
    "svc_ssh": "settings:szolgaltatasok/ssh", "svc_vnc": "settings:szolgaltatasok/vnc",
    "settings_old": "settings",
}

ALARM_SECONDS = 30  # a riasztás legfeljebb ennyi ideig szól, utána magától leáll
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
FAN_AUTO_BACKOFF_S = (15, 30, 60, 120, 300)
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


def configured_waybar_height(cfg_path=None, scale=None):
    """A beállított waybar magasság px-ben (config.jsonc vagy a design.py alapértéke)."""
    path = os.path.expanduser(cfg_path or "~/.config/pi5-touch-home/waybar/config.jsonc")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("height"):
            h = int(data["height"])
            if h > 0:
                return h
    except (OSError, ValueError, TypeError):
        pass
    try:
        sc = float(scale) if scale is not None else float(pth_ds.scale())
        return max(1, int(pth_design.dp(pth_design.SIZE["wb_height"], sc)))
    except Exception:
        return 56


def evaluate_home_repair_limit(
    timestamps,
    now,
    count=0,
    limit_logged=False,
    min_interval_s=2.0,
    window_s=60.0,
    max_per_window=5,
):
    """Tiszta korlátfüggvény a Kezdőlap geometria-javításához (max 1/2 mp és 5/60 mp)."""
    t = float(now)
    win = float(window_s)
    recent = [float(x) for x in (timestamps or ()) if (t - float(x)) < win]
    cur_count = int(count or 0)
    if recent and (t - recent[-1]) < float(min_interval_s):
        return {
            "allow": False,
            "timestamps": recent,
            "count": cur_count,
            "reason": "cooldown",
            "log_limit": False,
            "limit_logged": bool(limit_logged),
        }
    if len(recent) >= int(max_per_window):
        should_log = not bool(limit_logged)
        return {
            "allow": False,
            "timestamps": recent,
            "count": cur_count,
            "reason": "rate_limit",
            "log_limit": should_log,
            "limit_logged": True,
        }
    recent.append(t)
    return {
        "allow": True,
        "timestamps": recent,
        "count": cur_count + 1,
        "reason": "ok",
        "log_limit": False,
        "limit_logged": False,
    }


SHOT_SETTLE_MS = 300            # a Gyorsbeállítások eltűnése után ennyivel készül a képernyőkép
POLL_AFTER_MS = 600             # app mögül előkerülve ennyivel frissülnek az elavult állapotok
BAR_HOME_MS = 60                # ennyit vár a sáv Kezdőlap gombja az érintésolvasó jelzésére
LABWC_IDLE_MS = 1500            # az utolsó színváltás után ennyivel tölti újra a labwc a témáját, ha nincs kint app
SHOT_OSK_WAIT_S = 2.0           # legfeljebb ennyit vár a még csukódó billentyűzetre
DOCK_OVERLAP_CONFIRM_S = 4.0


def evaluate_home_dock_geometry(
    page,
    win_w,
    win_h,
    mon_h,
    wb_running,
    wb_zone,
    dock_bottom=None,
    wb_cfg_h=None,
    custom_size=False,
):
    """Kiértékeli, hogy a Kezdőlap dokkja az alsó navigációs sáv fölött marad-e."""
    mh = int(mon_h or 0)
    wh = int(win_h or 0)
    ww = int(win_w or 0)
    cfg_h = max(0, int(wb_cfg_h if wb_cfg_h is not None else (wb_zone or 0)))
    if custom_size:
        return {"expected_h": mh, "overlap": False, "reason": "custom_size"}
    if mh <= 0:
        return {"expected_h": 0, "overlap": False, "reason": "no_monitor"}
    expected_h = max(200, mh - cfg_h) if cfg_h > 0 else mh
    if page != "home" or cfg_h <= 0:
        return {"expected_h": expected_h, "overlap": False, "reason": "not_home"}
    if not wb_running:
        return {"expected_h": expected_h, "overlap": True, "reason": "waybar_not_running"}
    if ww > 0 and wh > 0 and abs(wh - expected_h) > 2:
        return {"expected_h": expected_h, "overlap": True, "reason": "height_mismatch"}
    if dock_bottom is not None and float(dock_bottom) > expected_h + 2:
        return {"expected_h": expected_h, "overlap": True, "reason": "dock_below_expected"}
    return {"expected_h": expected_h, "overlap": False, "reason": "ok"}


# ---------------- nap (közös forrás: design.py) ----------------
def _latlon():
    """A beállított hely (fok); hibás vagy hiányzó hely esetén a design.py tartaléka."""
    return pth_design.coords_from_cfg(SETTINGS)


def sun_elevation(dt):
    """Nap magassága fokban egy (időzónás) időpontban."""
    return pth_design.sun_elevation(dt, *_latlon())


def sun_events(day):
    """(napkelte, napnyugta) helyi időben az adott napon, vagy (None, None)."""
    return pth_design.sun_events(day, *_latlon())


def now():
    fake = os.environ.get("PTH_NOW")  # csak teszteléshez
    if fake:
        return datetime.datetime.fromisoformat(fake).astimezone()
    return datetime.datetime.now().astimezone()


# ---------------- segédfüggvények ----------------
def run(cmd, timeout=30, input=None):  # noqa: A002
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=input,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                           env=dict(os.environ, LC_ALL="C", LANG="C"))
        return r.returncode, r.stdout, r.stderr
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def wifi_connect(ssid, pw=None, timeout=60):
    """Csatlakozás új hálózathoz (blokkoló, háttérszálból hívd); a jelszó útja: netops.wifi_connect."""
    return pth_netops.wifi_connect(run, ssid, pw, timeout)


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


# A Chromium által telepített webappok (pl. YouTube Music) .desktop fájljai az
# Asztal vagy a ~/.local/share/applications mappába kerülnek; egységesítjük őket
# (--app=<start_url>, éles ikon a ~/.local/share/icons/hicolor alól).
USER_APPS = os.path.expanduser("~/.local/share/applications")
USER_ICONS = os.path.expanduser("~/.local/share/icons/hicolor")
SYNC_MARK = "X-Pi5TouchHome-Sync=true"


def desktop_dir():
    d = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP)
    return d or os.path.expanduser("~/Desktop")


def webapp_desktop_dirs():
    """Könyvtárak, ahová a deb Chromium a PWA .desktop fájlokat menti."""
    cands = [
        desktop_dir(),
        USER_APPS,
    ]
    out, seen = [], set()
    for p in cands:
        norm = os.path.normpath(p)
        if norm not in seen:
            seen.add(norm)
            out.append(p)
    return out


def _find_webapp_png(stem):
    for s in ("512x512", "256x256", "128x128", "96x96", "48x48"):
        p = os.path.join(USER_ICONS, s, "apps", f"{stem}.png")
        if os.path.exists(p):
            return p
    return None


def _atomic_write_if_changed(path, text):
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)
    return True


def sync_webapps():
    seen = set()
    changed = False
    os.makedirs(USER_APPS, exist_ok=True)
    pwa = globals().get("pth_chromium_pwa")
    if pwa is None:
        import chromium_pwa as pwa
    start_urls = pwa.read_pwa_start_urls()
    for src in webapp_desktop_dirs():
        try:
            names = [f for f in os.listdir(src)
                     if f.startswith("chrome-") and f.endswith(".desktop")]
        except OSError:
            names = []
        for fn in names:
            if fn in seen:
                continue
            try:
                with open(os.path.join(src, fn), encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except OSError:
                continue
            if "X-Pi5TouchHome-Tile=true" in lines or "X-Pi5TouchHome-Alias=true" in lines:
                continue
            stem = fn[:-len(".desktop")]
            icon = _find_webapp_png(stem)
            out, url_app_id = pwa.rewrite_pwa_desktop_lines(
                lines, start_urls, icon_path=icon, sync_mark=SYNC_MARK)
            text = "\n".join(out) + "\n"
            dst = os.path.join(USER_APPS, fn)
            seen.add(fn)
            if _atomic_write_if_changed(dst, text):
                changed = True
            if url_app_id:
                alias_fn = f"{url_app_id}.desktop"
                if alias_fn != fn and alias_fn not in seen:
                    alias_lines = pwa.build_alias_desktop_lines(
                        out, url_app_id, sync_mark=SYNC_MARK)
                    seen.add(alias_fn)
                    if _atomic_write_if_changed(
                            os.path.join(USER_APPS, alias_fn), "\n".join(alias_lines) + "\n"):
                        changed = True
    # A már USER_APPS-ban lévő, közvetlen Chromium PWA-k hiányzó ikonjának javítása,
    # illetve a Chromiumból törölt szinkronizált webappok eltávolítása
    try:
        user_files = os.listdir(USER_APPS)
    except OSError:
        user_files = []
    for fn in user_files:
        if not (fn.startswith("chrome-") and fn.endswith(".desktop")):
            continue
        p = os.path.join(USER_APPS, fn)
        try:
            with open(p, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        if (SYNC_MARK in lines or "X-Pi5TouchHome-Alias=true" in lines) and fn not in seen:
            try:
                os.remove(p)
                changed = True
            except OSError:
                pass
        elif SYNC_MARK not in lines and "X-Pi5TouchHome-Alias=true" not in lines and "X-Pi5TouchHome-Tile=true" not in lines:
            icon = _find_webapp_png(fn[:-len(".desktop")])
            if icon:
                new_lines = [("Icon=" + icon if ln.startswith("Icon=") and not os.path.exists(ln[5:]) else ln)
                             for ln in lines]
                if new_lines != lines and _atomic_write_if_changed(p, "\n".join(new_lines) + "\n"):
                    changed = True
    if changed and not os.environ.get("PTH_TEST"):
        try:
            import display as pth_display
            pth_display.reconfigure_labwc()
        except Exception as e:  # noqa: BLE001
            pth_event_log.log_event("ui", "reconfigure_err", "launcher", ok=False, err=str(e))
    return changed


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
    """JSON-fájl, vagy default, ha hiányzik, sérült, vagy más szerkezetű a vártnál."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict if default is None else type(default)) else default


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


def fan_is_manual(cfg=None):
    """A hőzóna valódi módját nézi, nem csak a mentett beállítást."""
    mode = read_text(f"{THERMAL}/mode")
    if mode == "disabled":
        return True
    if mode == "enabled":
        return False
    return isinstance((cfg or {}).get("fan"), int)


def fan_state():
    """(van-e, kézi-e, pwm %, fordulat/perc vagy None)"""
    demo = os.environ.get("PTH_DEMO_FAN")  # csak teszteléshez: auto | auto:N | 0..100
    if demo:
        if demo == "auto":
            return True, False, 0, 0
        if demo.startswith("auto:"):
            pct = int(demo.split(":", 1)[1])
            return True, False, pct, round(pct * 50)
        return True, True, int(demo), 2400
    h = fan_hwmon()
    if not h:
        return False, False, None, None
    pwm = read_int(f"{h}/pwm1")
    rpm = read_int(f"{h}/fan1_input")
    manual = read_text(f"{THERMAL}/mode") == "disabled"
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
    """KEY érvényes értéke a config.txt-ből a közös pth_fwcfg elemzővel (egész), vagy None."""
    try:
        with open(FW_CONFIG, "rb") as f:
            text = f.read().decode("utf-8", errors="surrogateescape")
    except OSError:
        return None
    raw = pth_fwcfg.effective_value(text, key)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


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


def clear(box):
    child = box.get_first_child()
    while child:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def label(text="", css=(), xalign=0.0, **kw):
    return Gtk.Label(label=text, css_classes=list(css), xalign=xalign, **kw)


def set_osk_visible(visible, panel=False):
    """`panel`: a gyorspanel mezője kéri, ezért a billentyűzet a panel fölötti rétegbe kerül."""
    pth_event_log.log_event("osk", "request", "launcher", visible=bool(visible))
    try:
        import osk_proxy as _osk_p
        _osk_p.send_osk_ctl(("panel_field" if panel else "launcher_allow") if visible else "launcher_hide")
    except Exception:  # noqa: S110  # opcionális proxy jelzés
        pass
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
window, label { font-family: "Inter Variable", "Inter", "Ubuntu", sans-serif; }
.mono { font-family: "Ubuntu Mono", monospace; }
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
.info       { font-size: 28px; }
.info-s     { font-size: 24px; }
.sect       { margin-top: 30px; margin-bottom: 8px; }
.chip       { font-size: 30px; font-weight: 600; padding: 22px 12px; min-height: 80px; }
.opt-val    { font-size: 32px; font-weight: 600; min-width: 190px; }
scale.touch-scale { padding: 18px 8px; }
scale.touch-scale trough { min-height: 14px; border-radius: 0; }
scale.touch-scale slider { min-width: 52px; min-height: 52px; margin: -20px 0; border-radius: 0; }
progressbar.upd-progress { font-size: 24px; }
progressbar.upd-progress trough { min-height: 36px; border-radius: 0; }
progressbar.upd-progress progress { min-height: 36px; border-radius: 0; }
button:disabled label { opacity: 0.45; }
passwordentry, entry { font-size: 34px; min-height: 80px; padding: 0 20px; border-radius: 0; }
"""

DYN_CSS = """
window, .page {{ background: {sheet}; color: {fg}; }}
label {{ color: {fg}; }}
passwordentry, entry {{ background: {plate}; color: {fg}; border: 2px solid {track_off}; caret-color: {fg}; }}
passwordentry:focus-within, entry:focus-within {{ border-color: {fg}; }}
.dim, .key, .app-sub, .t-title, .t-unit, .status {{ color: {dim}; }}
button {{ background: {plate}; color: {fg}; }}
window:not(.no-anim) button {{ transition: background-color 60ms ease, transform 60ms ease; }}
button:hover, button:focus, button:focus-visible {{ background: {plate}; outline: none; }}
button:active {{ background: {plate_press}; }}
window:not(.no-anim) button:active {{ transform: scale(0.985); }}
button.on, button.on:hover, button.on:focus, button.on:focus-visible {{ background: {on}; color: {on_fg}; }}
button.on label, button.on .dim {{ color: {on_fg}; }}
button.on:active {{ background: {on_press}; }}
scale.touch-scale trough {{ background: {track_off}; }}
scale.touch-scale highlight {{ background: {on}; }}
scale.touch-scale slider {{ background: {on}; border: 2px solid {sheet}; }}
progressbar.upd-progress trough {{ background: {plate}; border: 1px solid {track_off}; }}
progressbar.upd-progress progress {{ background: {on}; }}
.clean-lock label {{ color: {sky_fg}; }}
.stat, .stat:hover, .stat:focus, .stat:focus-visible {{ background: transparent; }}
.stat:active {{ background: {plate}; }}
.app {{ background: {plate}; }}
.app:active {{ background: {plate_press}; }}
.app.on, .app.on:hover, .app.on:focus {{ background: {on}; color: {on_fg}; }}
.app.on label, .app.on .app-sub {{ color: {on_fg}; }}
@keyframes tile-pulse {{
  0% {{ background-color: {plate}; }}
  50% {{ background-color: {on}; }}
  100% {{ background-color: {plate}; }}
}}
.app.launching, .app.launching:hover, .app.launching:focus {{ background: {on}; color: {on_fg}; }}
.app.launching label, .app.launching .app-sub {{ color: {on_fg}; }}
window:not(.no-anim) .app.launching {{ animation: tile-pulse 1.1s ease-in-out infinite; }}
window:not(.no-anim) .app.launching label, window:not(.no-anim) .app.launching .app-sub {{ color: {fg}; }}
.app.launch-err, .app.launch-err:hover, .app.launch-err:focus {{ background: {danger}; color: {danger_fg}; }}
.app.launch-err label, .app.launch-err .app-sub {{ color: {danger_fg}; }}
.tile-row {{ background: {plate}; }}
.tile-row button:not(.danger):not(.on) {{ background: {plate_press}; }}
.rule {{ background: {track_off}; min-height: 2px; min-width: 2px; }}
.warn {{ background: {warn}; }}
.warn label {{ color: {warn_fg}; }}
.vnc-live, .vnc-live:hover, .vnc-live:focus {{ background: {on}; color: {on_fg}; }}
.vnc-live label, .vnc-live .key {{ color: {on_fg}; }}
.t-run, .t-run label {{ color: {coil}; }}
.t-btn.go {{ background: {coil}; color: #111111; }}
.danger, .danger:hover, .danger:focus {{ background: {danger}; color: {danger_fg}; }}
.danger label {{ color: {danger_fg}; }}
.upd-dot-linux {{ background: {dot_linux}; }}
.upd-dot-app {{ background: {on}; }}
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
        # PTH_TEST_BUS=1: saját (dbus-run-session) buszon fut, ott felveheti (tests/test-wm.sh).
        flags = (Gio.ApplicationFlags.NON_UNIQUE
                 if ((os.environ.get("PTH_TEST") and os.environ.get("PTH_TEST_BUS") != "1") or _PERF_BENCH)
                 else Gio.ApplicationFlags(0))
        super().__init__(application_id="io.pi5touchhome.Launcher", flags=flags)
        self.win = None
        self.home_board = None            # a Kezdőlap widgetjei (widget_board.py)
        self.home_panel = None            # az Otthon gomb és ablak (home_panel.py), csak kulcs mellett
        self.nav_mode = pth_nav_mode.NavMode(self)
        self.bar = pth_bar_link.BarHost(self, self._on_bar, self._on_bar_layout, self._on_bar_strip)
        self._bar_status = {}
        self.bar.on_status = self._on_bar_status
        self.bar.on_status_down = self._on_bar_status_down
        self._press_reset_roots = set()   # érintés: lenyomás-állapot törlése (lásd lent)
        self._press_releases = 0
        self.dyn = None
        self.home_sky_css = None
        self.colors = {}
        self.ds_theme = "light"
        self.ui_scale = UI_SCALE
        self.android = "?"
        self.dock_fallback_icons = []
        self.ask_modal = None
        self.wifi_state = None     # (ssid, signal) vagy None az első lekérdezés előtt
        self._wifi_connecting = False
        self._vol_retry_src = 0
        self.net = self._make_net()
        self.countdown = pth_countdown.Countdown(wall=lambda: now().timestamp())
        self.timer_end = None      # a futó időzítő vége a valódi idő szerint (datetime)
        self.timer_ready = ""      # ugyanez a feliratokhoz („14:05”)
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
        self._fan_busy = False
        self._fan_cur = None
        self._fan_queued = None
        self._fan_auto_fails = 0
        self._fan_auto_retry_at = 0.0
        self._wp_key = None
        self._wp_resize_src = 0
        self._wx_data = None
        self._wx_coord = None
        self._wx_fetched_at = 0.0
        self._wx_busy = False
        self.nav_stack = []
        self.nav = pth_navigation.NavigationController(self)
        self._toplevel_monitor_wins = None
        self._labwc_stale = False         # a labwc témája változott, de még nem töltötte be
        self._labwc_reload_src = 0
        self._recolor_src = 0
        self._recolor_key = None
        self._polls = None                # a futó lekérdezések időzítői (_pace); None: még nem indultak
        self._tick_src = 0
        self._wl_mon_cli = None
        self._wl_mon_watch = 0
        self._wl_mon_retry = 0
        self._wl_mon_prev = {}
        self._active_launch = None
        # Közös jelző: egyszerre csak egy Android indítás / leállítás / ébresztés fusson
        # (Beállítások › Android, Kikapcsolás menü, automatikus indítás)
        self._android_op_busy = False
        self._vcg_prefix = None
        self._clk_static_cfg = None
        self._power_low = False                 # a legutóbbi mérés alacsony volt
        self._low_power = pth_topbar.LowPower()
        self._last_geom_key = None
        self._last_overlap_key = None
        self._last_overlap_ts = 0.0
        self._overlap_since = None
        self._geom_check_src = 0
        self._geom_fix_src = 0
        self._geom_repair_times = []
        self._geom_repair_count = 0
        self._geom_repair_limit_logged = False
        self._osk_visible = False
        self._osk_dbus_visible = False
        self._osk_closed_at = -10.0
        self._osk_confirm_src = 0
        self._last_reload_defer_ts = 0.0
        self._surface_geom_connected = False

    def do_shutdown(self):
        # Kilépéskor minden háttérfigyelőt, futtatót és gyermekfolyamatot tisztán leállítunk
        for fn in (
            lambda: pth_android.remove_open_packages_listener(self._on_android_running_changed),
            lambda: self._stop_toplevel_monitor(),
            lambda: getattr(self, "audio_monitor", None) and self.audio_monitor.stop(timeout=0.5),
            lambda: getattr(self, "android_sleep", None) and self.android_sleep.stop(timeout=0.5),
            lambda: getattr(self, "mpris", None) and self.mpris.stop(),
            lambda: getattr(self, "photo_frame", None) and self.photo_frame.stop(),
            lambda: getattr(self, "fullscreen_edge", None) and self.fullscreen_edge.stop(),
            lambda: getattr(self, "announce", None) and self.announce.stop(),
            lambda: getattr(self, "ha", None) and self.ha.stop(timeout=0.5),
            lambda: getattr(self, "android_header", None) and self.android_header.close(),
            lambda: getattr(self, "android_splash", None) and self.android_splash.close(),
            lambda: getattr(self, "app_exit", None) and self.app_exit.close(),
            lambda: getattr(self, "live_home", None) and self.live_home.close(),
            lambda: getattr(self, "home_board", None) and self.home_board.stop(),
            lambda: getattr(self, "topbar", None) and self.topbar.stop(),
            lambda: (
                getattr(self, "brightness_ctl", None)
                and getattr(self.brightness_ctl, "gamma", None)
                and self.brightness_ctl.gamma.close()
            ),
        ):
            try:
                fn()
            except Exception:  # noqa: S110  # leállítási takarítás: a többi komponens leállítása folytatódjon
                pass
        for comp_name in ("vol_popover", "quick_settings"):
            comp = getattr(self, comp_name, None)
            if comp is None:
                continue
            for step in (
                lambda c=comp: getattr(c, "throttler", None) and c.throttler.cancel(),
                lambda c=comp: getattr(c, "runner", None) and c.runner.stop(timeout=0.5),
            ):
                try:
                    step()
                except Exception:  # noqa: S110  # leállítási takarítás: a komponens leállítása folytatódjon
                    pass
        try:
            self._trial_stop_load()
        except Exception:  # noqa: S110  # leállítási takarítás: terhelés-leállítás hibája nem blokkolhatja a kilépést
            pass
        alarm_p = getattr(self, "alarm_proc", None)
        self.alarm_proc = None
        if alarm_p is not None and alarm_p.poll() is None:
            try:
                alarm_p.terminate()
                alarm_p.wait(timeout=0.5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    alarm_p.kill()
                    alarm_p.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        sf = getattr(self, "settings_frame", None)
        clean_p = getattr(sf, "_clean_proc", None) if sf is not None else None
        if clean_p is not None and clean_p.poll() is None:
            try:
                clean_p.terminate()
            except OSError:
                pass
        evlog = globals().get("pth_event_log")
        if evlog is not None:
            try:
                evlog.log_event("sys", "shutdown", "launcher", pid=os.getpid())
                evlog.flush_and_stop(timeout=1.0)
            except Exception:  # noqa: S110  # leállítási takarítás: naplózás hibája nem akadályozhatja a shutdownot
                pass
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
        try:
            self._activate_inner(settings)
        except Exception:
            log_exception(*sys.exc_info())
            if getattr(self, "win", None) is not None:
                try:
                    self.win.destroy()
                except Exception:  # noqa: S110  # összeomlási takarítás: ablak-eldobás hibája nem blokkolhatja a kilépést
                    pass
                self.win = None
            self._fatal_error = True
            self.quit()

    @staticmethod
    def _mark_stable():
        crash_file = os.environ.get(
            "PTH_CRASH_FILE",
            os.path.expanduser("~/.cache/pi5-touch-home/launcher-crashes"),
        )
        try:
            os.makedirs(os.path.dirname(crash_file), exist_ok=True)
            tmp = crash_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("0\n")
            os.replace(tmp, crash_file)
        except OSError:
            pass
        return False

    def _activate_inner(self, settings):
        pth_event_log.enable_async_writer()
        pth_event_log.log_event("sys", "start", "launcher", pid=os.getpid(), version=version_text())
        _cam_marker = os.environ.get(
            "PTH_CAM_VIDEO_ACTIVE_FILE",
            os.path.expanduser("~/.cache/pi5-touch-home/camera-video-active"),
        )
        if os.path.exists(_cam_marker) and (not os.environ.get("PTH_TEST") or os.environ.get("PTH_CAM_VIDEO_ACTIVE_FILE")):
            try:
                import ha_camera_video as pth_cam_video
                pth_cam_video.check_crash_on_startup()
            except Exception:  # noqa: BLE001  # a launcher indulását ez soha ne akassza meg
                pass
        settings.set_property("gtk-application-prefer-dark-theme", False)
        global UI_SCALE
        UI_SCALE = detect_scale()
        self.ui_scale = UI_SCALE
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
        self.home_sky_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.home_sky_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 3)
        _t_css_ms = (time.perf_counter() - _t_css0) * 1000.0
        pth_perf.mark("css_load", _t_css_ms)

        self.win = Gtk.ApplicationWindow(application=self, title="Kezdőképernyő")
        # A dokk Kezdőlapja (labwc W-h) D-Bus-on hívja: bármelyik belső oldalról
        # vissza a főoldalra. busctl --user call io.pi5touchhome.Launcher
        #   /io/pi5touchhome/Launcher org.gtk.Actions Activate 'sava{sv}' home 0 0
        home = Gio.SimpleAction.new("home", None)
        home.connect("activate", lambda *_: self.nav.go_home(reason="dbus", minimize_windows=True))
        self.add_action(home)
        nav_back = Gio.SimpleAction.new("nav-back", None)
        nav_back.connect("activate", lambda *_: self.nav.handle_launcher_back(reason="dbus"))
        self.add_action(nav_back)
        nav_edge = Gio.SimpleAction.new("nav-back-edge", None)
        nav_edge.connect("activate", lambda *_: self.nav.handle_edge_back())
        self.add_action(nav_edge)
        nav_min = Gio.SimpleAction.new("nav-minimize", None)
        nav_min.connect("activate", lambda *_: self.nav.minimize_active(source="dbus"))
        self.add_action(nav_min)
        nav_close = Gio.SimpleAction.new("nav-close", None)
        nav_close.connect("activate", lambda *_: self.nav.close_active(source="dbus"))
        self.add_action(nav_close)
        nav_ret = Gio.SimpleAction.new("nav-return-origin", GLib.VariantType.new("s"))
        nav_ret.connect("activate", lambda _a, param: self.nav.return_home_for(
            param.get_string() if param else "", reason="app_back_root"))
        self.add_action(nav_ret)
        nav_launched = Gio.SimpleAction.new("nav-app-launched", GLib.VariantType.new("s"))
        nav_launched.connect("activate", lambda _a, param: (
            param and self.nav.note_app_launch(param.get_string(), source="keybind")))
        self.add_action(nav_launched)
        switcher = Gio.SimpleAction.new("app-switcher", None)
        switcher.connect("activate", lambda *_: self._toggle_app_switcher())
        self.add_action(switcher)
        quick = Gio.SimpleAction.new("quick-settings", None)
        quick.connect("activate", lambda *_: self._open_quick_settings())
        self.add_action(quick)
        close_qs = Gio.SimpleAction.new("close-quick-settings", None)

        def _close_qs(*_a):
            qs = getattr(self, "quick_settings", None)
            if qs is not None and qs.is_visible():
                qs.close()
            if self.home_panel is not None:
                self.home_panel.close()
            self.apps_panel.close()

        close_qs.connect("activate", _close_qs)
        self.add_action(close_qs)
        otthon = Gio.SimpleAction.new("home-panel", None)
        otthon.connect("activate", lambda *_: self.home_panel is not None and self.home_panel.toggle("bar"))
        self.add_action(otthon)
        toast_act = Gio.SimpleAction.new("show-toast", GLib.VariantType.new("s"))
        toast_act.connect("activate", lambda _a, param: (
            param and self.show_toast(param.get_string())))
        self.add_action(toast_act)
        apps_act = Gio.SimpleAction.new("apps", None)
        apps_act.connect("activate", lambda *_: self.apps_panel.open())
        self.add_action(apps_act)
        settings_act = Gio.SimpleAction.new("open-settings", GLib.VariantType.new("s"))
        settings_act.connect("activate", lambda _a, param: (
            self.nav.open_settings(param.get_string(), reason="dbus")
            if (param and param.get_string()) else self.nav.show_page("settings", reason="dbus")))
        self.add_action(settings_act)
        splash_act = Gio.SimpleAction.new("android-splash", GLib.VariantType.new("s"))
        splash_act.connect("activate", lambda _a, param: (
            param and self._handle_android_splash_action(param.get_string())))
        self.add_action(splash_act)
        launch_andr_act = Gio.SimpleAction.new("launch-android", GLib.VariantType.new("s"))
        launch_andr_act.connect("activate", lambda _a, param: (
            param and self.launch_android_app(param.get_string(), source="dbus")))
        self.add_action(launch_andr_act)
        restart_act = Gio.SimpleAction.new("ask-android-restart", None)
        restart_act.connect("activate", lambda *_: self._ask_android_restart())
        self.add_action(restart_act)
        launch_tile_act = Gio.SimpleAction.new("launch-tile", GLib.VariantType.new("s"))
        launch_tile_act.connect("activate", lambda _a, param: (
            param and self._launch_tile_by_index(param.get_string(), source="keybind")))
        self.add_action(launch_tile_act)
        frame_act = Gio.SimpleAction.new("photo-frame", None)
        frame_act.connect("activate", lambda *_: self.start_photo_frame())
        self.add_action(frame_act)
        self.stack = Gtk.Stack(hexpand=True, vexpand=True, hhomogeneous=False, vhomogeneous=False,
                               transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=120)
        self.root_overlay = Gtk.Overlay(hexpand=True, vexpand=True)
        self.root_overlay.set_child(self.stack)
        _t_build0 = time.perf_counter()
        self.tiles_mgr = pth_tiles.TilesManager(self, sys.modules[__name__])
        _t_home0 = time.perf_counter()
        self.backdrop = pth_backdrop.Backdrop(self, sys.modules[__name__])
        self.dock = pth_bar_dock.Dock(self, sys.modules[__name__])      # az appsor helye: a Kezdőlap vagy az alsó sáv
        self.stack.add_named(self._build_home(), "home")
        _t_home_ms = (time.perf_counter() - _t_home0) * 1000.0
        self.apps_page = pth_apps_page.AppsPage(self, sys.modules[__name__])
        self.apps_panel = pth_apps_panel.AppsPanel(self, self.apps_page, px)
        self.stack.add_named(self._build_ask(), "ask")
        # Az indításkori settings.json-hiba üzenete: a Rendszer kategória mutatja
        self.load_error_msg = (
            "Sérült settings.json: alapértékekkel indult. Az első mentéskor a régi fájl "
            "settings.json.broken-… néven megmarad." if pth_settings.LOAD_ERROR else None)
        # A Frissítés aloldal (Rendszer) panelje: a keret lusta építése előtt létezzen
        self.updates_panel = pth_updates.UpdatesPanel(self, sys.modules[__name__])
        if not os.environ.get("PTH_TEST"):
            self._outside_update = pth_updates.OutsideUpdate(self, lambda: self.updates_panel.app_running)
        # Két paneles Beállítások (v0.3): az egyetlen beállítás-nézet
        self.settings_frame = pth_settings_frame.SettingsFrame(self, sys.modules[__name__])
        self.stack.add_named(self.settings_frame.widget, "settings")
        self.settings_frame.add_pages(self.stack)
        self.apps_swipe = pth_apps_swipe.AppsSwipeController(self)
        self.apps_swipe.attach()
        self.tiles_mgr.add_pages(self.root_overlay)
        self.first_run = pth_first_run.FirstRunWizard(self, sys.modules[__name__])
        self.stack.add_named(self.first_run.page, "first_run")
        self.app_switcher = pth_app_switcher.AppSwitcher(self)
        self.brightness_ctl = None
        if pth_brightness is not None:
            try:
                is_test = bool(os.environ.get("PTH_TEST"))
                self.brightness_ctl = pth_brightness.BrightnessController(
                    SETTINGS,
                    persist_reset=not is_test,
                    defer_detect=not is_test,
                )
                if is_test:
                    self.brightness_ctl.apply()
                else:
                    # Rendszerindítás után a monitor halvány marad, amíg a Kezdőlap meg nem jelent
                    bid = boot_id()
                    new_boot = bool(bid) and not any(b.get("id") == bid for b in load_json(BOOT_LOG, []))
                    wait = {"detect", "home"} if new_boot else {"detect"}

                    def _brightness_start(step):
                        wait.discard(step)
                        if wait or self.brightness_ctl is None:
                            return False
                        self.brightness_ctl.start(new_boot)
                        qs = getattr(self, "quick_settings", None)
                        if qs is not None and hasattr(qs, "on_brightness"):
                            qs.on_brightness()
                        sf = getattr(self, "settings_frame", None)
                        if sf is not None and hasattr(sf, "sync_brightness_ui"):
                            sf.sync_brightness_ui()
                        return False

                    self.brightness_ctl.detect_async(
                        done_cb=lambda _method: _brightness_start("detect"),
                        persist_reset=True,
                    )
                    if new_boot:
                        GLib.timeout_add(1500, _brightness_start, "home")
            except Exception:
                log_exception(*sys.exc_info())
                self.brightness_ctl = None
        self.toast = None
        if pth_toast is not None:
            try:
                self.toast = pth_toast.SystemToast(self)
            except Exception:
                log_exception(*sys.exc_info())
                self.toast = None
        self.announce = None
        if pth_announce_caption is not None:
            try:
                self.announce = pth_announce_caption.AnnounceCaption(self)
                if not os.environ.get("PTH_TEST"):
                    self.announce.start()
            except Exception:
                log_exception(*sys.exc_info())
        self.ha = self.ha_net = None         # Home Assistant: csak ha van mentett kulcs
        if pth_ha_service is not None:
            GLib.timeout_add(2500, lambda: (
                pth_ha_service.start_later(self, SETTINGS, log_text), False)[1])
        self.quick_settings = None
        if pth_quick_settings is not None:
            try:
                self.quick_settings = pth_quick_settings.QuickSettingsPanel(self)
            except Exception:
                log_exception(*sys.exc_info())
                self.quick_settings = None
        self.fullscreen_edge = None
        if pth_fullscreen_edge is not None:
            try:
                self.fullscreen_edge = pth_fullscreen_edge.FullscreenEdgeWatch(self)
            except Exception:
                log_exception(*sys.exc_info())
                self.fullscreen_edge = None
        self.small_windows = None
        if pth_small_window is not None:
            self.small_windows = pth_small_window.SmallWindows(
                self._work_area,
                lambda: self._osk_visible or self.live_home is not None and self.live_home.scenes.scene is not None,
                lambda ident, full: GLib.idle_add(self._window_settled, ident, full, priority=GLib.PRIORITY_HIGH))
        self.android_header = None
        if pth_android_header is not None:
            try:
                self.android_header = pth_android_header.AndroidHeader(self)
                self.android_header.sync_enabled()
            except Exception:
                log_exception(*sys.exc_info())
                self.android_header = None
        self.android_splash = None
        self._android_launch_cancel = None
        if pth_android_splash is not None:
            try:
                self.android_splash = pth_android_splash.AndroidSplash(self)
            except Exception:
                log_exception(*sys.exc_info())
                self.android_splash = None
        self.app_exit = None
        if pth_app_exit is not None:
            try:
                self.app_exit = pth_app_exit.AppExitCover(self)
            except Exception:
                log_exception(*sys.exc_info())
                self.app_exit = None
        self.live_home = None
        if pth_live_home is not None:
            try:
                self.live_home = pth_live_home.LiveHome(self)
                self.bar.on_pull = self.live_home.mouse
            except Exception:
                log_exception(*sys.exc_info())
        self.photo_frame = None
        if pth_photo_frame is not None:
            try:
                self.photo_frame = pth_photo_frame.PhotoFrame(self, sys.modules[__name__])
            except Exception:
                log_exception(*sys.exc_info())
                self.photo_frame = None
        self.mpris = None
        if pth_mpris is not None:
            try:
                self.mpris = pth_mpris.MprisWatcher(
                    lambda snap: GLib.idle_add(lambda s=snap: (
                        getattr(self, "quick_settings", None) and self.quick_settings.set_media(s),
                        self.photo_frame and self.photo_frame.on_media(), False)[2]))
                if not os.environ.get("PTH_TEST"):
                    self.mpris.start()
            except Exception:
                log_exception(*sys.exc_info())
                self.mpris = None
        self.sync_nav_state(notify=False)
        self._tell_bar_look()
        pth_waybar_nav.local_action = self._run_action
        self.nav_mode.start()
        self.bar.start()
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
        self.dock.later()               # az ikonok képe az első képkocka után
        self.win.connect("notify::is-active", self._on_win_active_changed)
        self.win.connect("notify::maximized", lambda *_: self._schedule_layout_check("win_maximized", 120))
        self.win.connect("notify::fullscreened", lambda *_: self._schedule_layout_check("win_fullscreened", 120))
        self.win.connect("notify::default-width", lambda *_: self._schedule_layout_check("win_default_size", 150))
        self.win.connect("realize", lambda *_: self._connect_surface_layout_signals())
        self._connect_surface_layout_signals()
        self._schedule_layout_check("startup", 350)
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
        GLib.timeout_add(1500, lambda: (
            pth_render_gl.report(self.win, pth_event_log.log_event), False)[1])
        if not test:
            GLib.idle_add(self._boot_mark, priority=GLib.PRIORITY_LOW)
            GLib.timeout_add_seconds(5, self._mark_stable)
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
            self._watch_osk_dbus()
            self._start_toplevel_monitor()
            pth_android.add_open_packages_listener(self._on_android_running_changed)
            if self.photo_frame is not None:
                self.photo_frame.start_watching()
            if self.live_home is not None:
                self.live_home.start()
        if (not test or os.environ.get("PTH_TEST_WATCH")) and read_kv(CLOCK_TRIAL):
            GLib.timeout_add_seconds(5, self._clock_watch)       # próba csak újraindítással kezdődhet
        self._ask_check()
        if not self.ask_trial and pth_first_run.should_show_first_run(SETTINGS):
            self.first_run.start()

        self._timer_restore()
        self._init_weather()
        self._recolor()
        self._pace(start=True)
        GLib.timeout_add_seconds(pth_weather.CACHE_TTL, self._maybe_refresh_weather)
        # Az első képkocka után fussanak a kezdeti alrendszer-lekérdezések (ne akadjon a rajzolás)
        GLib.timeout_add(450, lambda: (self._poll_status(force=True), False)[1])
        GLib.timeout_add(550, lambda: (self._poll_power(force=True), False)[1])
        GLib.timeout_add(650, lambda: (self._poll_vnc(force=True), False)[1])
        # Takarásban a lekérdezés áll; a WiFi elvesztését ilyenkor a hálózatkezelő jelzése mondja meg
        self._net_mon = Gio.NetworkMonitor.get_default()
        self._net_mon.connect("network-changed", self._on_network_changed)
        if not test and not _PERF_BENCH:
            GLib.timeout_add_seconds(7, self._run_preload)
            # Frissítés után a többi komponens (labwc, waybar, billentyűhang, hangszóró) is újratöltődik
            GLib.timeout_add_seconds(3, lambda: (pth_post_update.maybe_reload_async(), False)[1])
            if pth_vnc_guard is not None:
                GLib.timeout_add_seconds(5, lambda: (pth_vnc_guard.ensure_guard_running_async(), False)[1])
            if pth_android.is_installed():
                pth_android.sync_media_volume_async()
            if bool((SETTINGS.get("android") or {}).get("autostart", False)) and pth_android.is_installed():
                GLib.timeout_add_seconds(12, self._autostart_android)
        threading.Thread(target=make_alarm_wav, daemon=True).start()
        demo = os.environ.get("PTH_DEMO_TIMER")  # csak teszteléshez
        if demo:
            self._timer_start(int(float(demo) * 60))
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
            dp = DEMO_PAGE_ALIASES.get(os.environ["PTH_DEMO_PAGE"], os.environ["PTH_DEMO_PAGE"])
            if dp == "password":                  # az SMB jelszóoldal (Szolgáltatások)
                self.open_settings("szolgaltatasok/smb")
                svc = self.settings_frame.impl("szolgaltatasok")
                if svc is not None:
                    svc._smb_ask(False)
            elif dp == "clean":
                self.settings_frame.start_clean_lock()
            elif dp == "ask":
                self._demo_ask()
            elif dp.startswith("settings:"):      # pl. settings:kijelzo/felbontas
                self.open_settings(dp.split(":", 1)[1])
            elif dp == "apps":
                GLib.timeout_add(900, lambda: (self.apps_panel.open(), False)[1])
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
                sysc = self.settings_frame.impl("rendszer")
                w = sysc.clk_confirm.widget if sysc is not None else None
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
                self.open_settings("rendszer/orajel"), False)[1])
        if os.environ.get("PTH_DEMO_ALARM"):
            self.countdown.seconds = 600
            self._alarm_start()
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_VOL_POPOVER"):
            def open_vol_demo():
                if getattr(self, "vol_popover", None) is not None:
                    self.vol_popover.open()
                    if os.environ.get("PTH_DEMO_VOL_DRAG"):
                        self.vol_popover._on_drag_state(True)
                return False
            GLib.timeout_add(900, open_vol_demo)
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_SWITCHER"):
            GLib.timeout_add(900, lambda: (
                getattr(self, "app_switcher", None) and self.app_switcher.open(), False)[1])
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_QS"):
            GLib.timeout_add(900, lambda: (
                getattr(self, "quick_settings", None) and self.quick_settings.open(), False)[1])
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_FRAME"):
            GLib.timeout_add(1500, lambda: (self.start_photo_frame(), False)[1])
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_TOAST"):
            GLib.timeout_add(950, lambda: (
                self.show_toast(os.environ["PTH_DEMO_TOAST"], "halozat"), False)[1])
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_RUNNING"):
            GLib.idle_add(lambda: (self.apply_running_states(), False)[1])
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_LAUNCH"):
            GLib.timeout_add(900, lambda: (self._apply_demo_tile_state(
                os.environ["PTH_DEMO_LAUNCH"], "launching"), False)[1])
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_LAUNCH_ERR"):
            GLib.timeout_add(900, lambda: (self._apply_demo_tile_state(
                os.environ["PTH_DEMO_LAUNCH_ERR"], "error"), False)[1])
        lp_demo = os.environ.get("PTH_DEMO_LONGPRESS")
        if lp_demo:
            if lp_demo == "apps":
                GLib.timeout_add(1100, lambda: (
                    self.apps_panel.open(), self.apps_page.trigger_long_press_demo(0), False)[2])
            else:
                GLib.timeout_add(800, lambda: (
                    self.tiles_mgr._on_home_tile_long_press(0, APPS[0][0] if APPS else "Csempe"), False)[1])
        if os.environ.get("PTH_TEST_BOUNDS"):  # csak teszteléshez
            def bounds():
                cur = self.stack.get_visible_child()
                if cur is not None:
                    ok, r = cur.compute_bounds(self.win)
                    print(f"BOUNDS page x={r.get_x():.0f} w={r.get_width():.0f}", flush=True)
                if cur is self.home_page and getattr(self, "dock_wrap", None) is not None:
                    ok_d, dr = self.dock_wrap.compute_bounds(self.win)
                    if ok_d:
                        print(f"BOUNDS dock x={dr.get_x():.0f} y={dr.get_y():.0f} "
                              f"w={dr.get_width():.0f} h={dr.get_height():.0f}", flush=True)
                    row = self.apps_container.get_first_child() if hasattr(self, "apps_container") else None
                    idx = 0
                    ch = row.get_first_child() if row is not None else None
                    while ch is not None:
                        ok_i, ir = ch.compute_bounds(self.win)
                        fr = getattr(ch, "_frame", None)
                        fw = fh = 0.0
                        if fr is not None:
                            ok_f, fr_r = fr.compute_bounds(self.win)
                            if ok_f:
                                fw, fh = fr_r.get_width(), fr_r.get_height()
                        if ok_i:
                            print(f"BOUNDS dock_item i={idx} w={ir.get_width():.0f} h={ir.get_height():.0f} "
                                  f"frame_w={fw:.0f} frame_h={fh:.0f}", flush=True)
                        idx += 1
                        ch = ch.get_next_sibling()
                if getattr(self, "vol_popover", None) is not None and self.vol_popover.visible:
                    ok_v, vr = self.vol_popover.card_wrap.compute_bounds(self.win)
                    if ok_v:
                        print(f"BOUNDS vol_popover x={vr.get_x():.0f} y={vr.get_y():.0f} "
                              f"w={vr.get_width():.0f} h={vr.get_height():.0f}", flush=True)
                elif self.apps_panel.is_visible():
                    se = self.apps_page.search_entry
                    ok_s, sr = se.compute_bounds(self.apps_panel.win)
                    vis_s = int(se.get_visible() and se.get_mapped() and ok_s and sr.get_width() > 0)
                    print(f"BOUNDS apps_search visible={vis_s} x={sr.get_x():.0f} y={sr.get_y():.0f} "
                          f"w={sr.get_width():.0f} h={sr.get_height():.0f}", flush=True)
                    vis_items = [it for it in self.apps_page._items if it["child"].get_visible()][:5]
                    for idx, it in enumerate(vis_items):
                        ok_i, ir = it["btn"].compute_bounds(self.apps_panel.win)
                        if ok_i:
                            print(f"BOUNDS apps_item i={idx} w={ir.get_width():.0f} h={ir.get_height():.0f}", flush=True)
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

    def settings_dict(self):
        return SETTINGS

    def apply_design_css(self):
        """A dizájnrendszer CSS-e (induláskor)."""
        pth_design.use_accent(SETTINGS)
        self._css_load(self.ds_css, pth_design.build_css(UI_SCALE))
        if getattr(self, "settings_frame", None) is not None:
            self.settings_frame.paint_icons()
        if getattr(self, "app_switcher", None) is not None:
            self.app_switcher._paint_colors()
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings._paint_colors()
        if getattr(self, "home_panel", None) is not None:
            self.home_panel.set_theme(self.current_ds_theme())
        if getattr(self, "toast", None) is not None:
            self.toast._paint_colors()
        self._sync_waybar_style(self.current_ds_theme())

    def _sync_waybar_style(self, ds_theme):
        """A sáv színei és elrendezése; a tartalék sávé (waybar) fájlban, hogy bármikor elindulhasson."""
        self._tell_bar_look(ds_theme)
        align = self.current_nav_align()
        ha = pth_settings.has_ha_token()
        key = (ds_theme, pth_design.accent(), align, ha)
        if getattr(self, "_wb_style_init", False):
            if key == getattr(self, "_wb_style_key", None):
                return
            self._wb_style_key = key

            def _sync_wb():
                pth_display.sync_waybar_theme(
                    ds_theme, nav_align=align, reload_bar=True, ha=ha,
                    on_labwc=lambda: GLib.idle_add(self._labwc_theme_changed))
                pth_splitter.recolor()
                GLib.idle_add(lambda: (self._schedule_layout_check("waybar_sync", 350), False)[1])

            threading.Thread(target=_sync_wb, daemon=True).start()
        else:
            self._wb_style_init = True
            self._wb_style_key = key
            pth_display.sync_waybar_theme(
                ds_theme, nav_align=align, reload_bar=True, ha=ha)
            self._schedule_layout_check("waybar_sync_init", 350)

    def _tell_bar_look(self, ds_theme=None):
        self.bar.tell(look={
            "theme": ds_theme or self.current_ds_theme(), "accent": pth_design.accent(), "layout": self.current_bar_layout(),
            "nav": not self.nav_mode.on, "ha": pth_settings.has_ha_token(), "anim": bool((SETTINGS.get("display") or {}).get("animations", True)), "tz": os.environ.get("TZ")})
        if getattr(self, "dock", None) is not None:
            self.dock.on_layout_changed()

    def _labwc_theme_changed(self):
        self._labwc_stale = True
        self._labwc_reload_check()
        return False

    def _labwc_reload_check(self):
        """A labwc csak akkor tölt újra, ha az új szín látszik valamin; ha nincs kint app, egy színpróbálgatásból egy lesz."""
        if not self._labwc_stale:
            return
        due = pth_display.theme_reload_due(self._toplevel_monitor_wins)
        if self._labwc_reload_src:
            GLib.source_remove(self._labwc_reload_src)
            self._labwc_reload_src = 0
        if due == "now":
            self._labwc_reload()
        elif due == "idle":
            self._labwc_reload_src = GLib.timeout_add(LABWC_IDLE_MS, self._labwc_reload)

    def _labwc_reload(self):
        self._labwc_stale, self._labwc_reload_src = False, 0
        threading.Thread(target=pth_display.reconfigure_labwc, daemon=True).start()
        return False

    def current_nav_align(self):
        demo = os.environ.get("PTH_DEMO_NAV_ALIGN")
        return demo if demo in ("left", "center", "right") else pth_design.nav_align_mode(SETTINGS)

    def current_bar_layout(self):
        demo = os.environ.get("PTH_DEMO_BAR_LAYOUT")
        return demo if demo in ("left", "right") else pth_design.bar_layout_mode(SETTINGS)

    def apply_nav_align(self):
        """A sáv elrendezésének azonnali érvényesítése (alsó sáv + Appváltó + gyorspanel)."""
        self._sync_waybar_style(self.current_ds_theme())
        if getattr(self, "app_switcher", None) is not None:
            self.app_switcher.apply_nav_align(self.current_nav_align())
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.apply_nav_align(self.current_nav_align())

    def theme_mode(self):
        demo = os.environ.get("PTH_DEMO_THEME")  # csak teszteléshez: light | dark | auto
        return demo if demo in ("light", "dark", "auto") else pth_design.theme_mode(SETTINGS)

    def current_ds_theme(self):
        return getattr(self, "ds_theme", "light")

    def _make_net(self):
        """A gyorspanel lapjainak és a Beállítások › Hálózat lapnak közös modellje."""
        def audio(kind, mac):
            if not os.environ.get("PTH_TEST"):
                pth_audio.switch_output(kind, bt_mac=mac)

        def known(kind):
            if kind == pth_net_model.WIFI:
                self.set_wifi_state(*net.wifi_now())
            else:
                self.set_bt_state(net.bt_names())

        def done(kind):
            # a Bluetooth-kapcsolat csak pár pillanat múlva áll be véglegesen
            GLib.timeout_add(2000 if kind == pth_net_model.BT else 0, lambda: (self._poll_status(force=True), False)[1])
        net = pth_net_model.NetModel(run, GLib.idle_add, audio=audio, aud=lambda: SETTINGS.setdefault("audio", {}),
                                     save=lambda: pth_settings.save(SETTINGS))
        net.on_radio, net.on_known, net.on_done = self.set_radio, known, done
        return net

    def set_radio(self, kind, on):
        """Ki- vagy bekapcsolták: a kapszulák és a csempék rögtön követik, a rendszer válasza előtt is."""
        if not on and kind == "wifi" and (self.wifi_state or getattr(self, "_wifi_connecting", False)):
            self.wifi_state = (None, 0)
            self._wifi_connecting = False
            if hasattr(self, "st_wifi"):
                self.st_wifi.set_label(pth_netops.wifi_summary(None, 0))
        elif not on and kind == "bt" and getattr(self, "_bt_names", ()):
            self._bt_names = ()
            self.st_bt.set_label("Nincs csatlakoztatva")
        self._radio_known(kind, on)
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.on_radio(kind, on)

    def set_wifi_state(self, ssid, sig, from_bus=False, connecting=False):
        """Közös WiFi-állapot: kezdőlap állapotsora, Beállítások bal sáv és Hálózat oldal."""
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_WIFI") is not None:
            dw = os.environ["PTH_DEMO_WIFI"].strip().lower()
            if dw in ("off", "none", "0", ""):
                ssid, sig, connecting = None, 0, False
            else:
                ssid = os.environ.get("PTH_DEMO_SSID") or "KonyhaWiFi"
                sig = int(dw) if dw.isdigit() else 85
                connecting = False
        prev_ssid = self.wifi_state[0] if getattr(self, "wifi_state", None) else None
        self.wifi_state = (ssid, int(sig or 0)) if ssid else (None, 0)
        self._wifi_connecting = bool(connecting) and not bool(self.wifi_state[0])
        if not getattr(self, "_wifi_seen", False):
            self._wifi_seen = True
        elif prev_ssid != self.wifi_state[0]:
            if self.wifi_state[0]:
                pth_event_log.log_event("net", "wifi_up", "launcher", connected=True, signal=self.wifi_state[1])
                self.show_toast(f"WiFi csatlakozva: {self.wifi_state[0]}", "halozat")
            else:
                pth_event_log.log_event("net", "wifi_down", "launcher", connected=False, signal=0)
                self.show_toast("WiFi kapcsolat bontva", "wifi_off")
        if hasattr(self, "st_wifi"):
            self.st_wifi.set_label(pth_netops.wifi_summary(*self.wifi_state, connecting=self._wifi_connecting))
        if not from_bus:
            self._poll_radios(bool(self.wifi_state[0]), None)
        self._sync_radio_pills()
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.wifi_ssid = self.wifi_state[0]
            self.quick_settings.wifi_signal = self.wifi_state[1]
            self.quick_settings.wifi_connecting = self._wifi_connecting
            if self.wifi_state[0] or self._wifi_connecting:
                self.quick_settings.wifi_enabled = True
            if self.quick_settings.is_visible():
                self.quick_settings._sync_ui(update_sliders=False)
        fr = getattr(self, "settings_frame", None)
        if fr is not None and self.stack.get_visible_child_name() == "settings":
            fr.refresh_rail()
            net = fr.impl("halozat")
            if net is not None:
                net.on_status()

    def set_bt_state(self, names, from_bus=False):
        """Közös Bluetooth-állapot, mint a WiFi-é; `names`: a csatlakozott eszközök."""
        bt_lbl = names[0] if names else "Nincs csatlakoztatva"
        prev_bt = self.st_bt.get_label()
        self.st_bt.set_label(bt_lbl)
        if not getattr(self, "_bt_seen", False):
            self._bt_seen = True
        elif prev_bt != bt_lbl and bt_lbl != "…":
            if names:
                self.show_toast(f"Bluetooth csatlakozva: {names[0]}", "bluetooth")
            else:
                self.show_toast("Bluetooth bontva", "bluetooth")
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.bt_device = names[0] if names else ""
            if names:
                self.quick_settings.bt_powered = True
            if self.quick_settings.is_visible():
                self.quick_settings._sync_ui(update_sliders=False)
        self._bt_names = names
        if not from_bus:
            self._poll_radios(None, bool(names))
        self._sync_radio_pills()
        fr = getattr(self, "settings_frame", None)
        if fr is not None and self.stack.get_visible_child_name() == "settings":
            fr.refresh_rail()
            net = fr.impl("halozat")
            if net is not None:
                net.on_status()

    def _sync_radio_pills(self):
        """A felső sáv WiFi- és Bluetooth-kapszulája. Amíg egy elveszett kapcsolat oka még kérdés (megszakadt, vagy
        kikapcsolták), a kapszula a régi marad: nem villan fel hamis jelzés."""
        bar = getattr(self, "topbar", None)
        if bar is None:
            return
        ssid, signal = getattr(self, "wifi_state", None) or (None, 0)
        connecting = bool(getattr(self, "_wifi_connecting", False))
        names, had_bt = getattr(self, "_bt_names", ()), bool((SETTINGS.get("audio") or {}).get("bt_last_mac"))
        on = self._radio_on
        if ssid or connecting or "wifi" not in self._radio_asked:
            state = pth_netops.radio_state(bool(ssid), on["wifi"], not self._wired, connecting=connecting)
            bar.show("wifi", pth_topbar.wifi_look(ssid, signal, state), known=bool(ssid) or connecting or on["wifi"] is not None)
        if names or "bt" not in self._radio_asked:
            state = pth_netops.radio_state(bool(names), on["bt"], had_bt)
            bar.show("bt", pth_topbar.bt_look(names, state), known=bool(names) or on["bt"] is not None)

    def _radio_known(self, kind, on):
        self._radio_asked.discard(kind)
        self._radio_on[kind] = on
        self._sync_radio_pills()
        self.net.radio_seen(kind, on)

    def _poll_radios(self, wifi, bt):
        """Kapcsolat nélkül: ki van-e kapcsolva a rádió, vagy csak a kapcsolat hiányzik."""
        if wifi:
            self._radio_known("wifi", True)
        elif wifi is not None and "wifi" not in self._radio_asked:
            def wifi_known(rc, out, _err):
                on, self._wired = pth_netops.wifi_device(out) if rc == 0 else (None, self._wired)
                if self.net.wifi.turning:                   # a kapcsoló kért állása látszik, amíg a rendszer átáll
                    self._radio_asked.discard("wifi")
                elif not self.wifi_state[0]:                # közben nem csatlakozott
                    self._radio_known("wifi", on)
            self._radio_asked.add("wifi")
            run_async(["nmcli", "-t", "-f", "TYPE,STATE", "device"], wifi_known)
        if bt:
            self._radio_known("bt", True)
        elif bt is not None and "bt" not in self._radio_asked:
            def bt_known(rc, out, _err):
                if self.net.bt.turning:
                    self._radio_asked.discard("bt")
                elif not self._bt_names:
                    self._radio_known("bt", "Powered: yes" in out if rc == 0 and "Powered:" in out else None)
            self._radio_asked.add("bt")
            run_async(["bluetoothctl", "show"], bt_known)

    def _home_size(self):
        """A Kezdőlap mérete képpontban; amíg nincs a kijelzőn, a kijelzőé az alsó sáv nélkül."""
        if hasattr(self, "home_page"):
            w = self.home_page.get_width()
            h = self.home_page.get_height()
            if w > 64 and h > 64:
                return w, h
        size = os.environ.get("PTH_SIZE")
        if size and "x" in size:
            try:
                w, h = (int(v) for v in size.split("x", 1))
                if w > 64 and h > 64:
                    return w, h
            except ValueError:
                pass
        mode = str(display_state().get("mode", "1280x720"))
        try:
            w, h = (int(v) for v in mode.split("x", 1))
            return max(64, w), max(64, h - pth_ds.dp(pth_design.SIZE["wb_height"]))
        except ValueError:
            return 1280, 664

    def apply_wallpaper(self):
        """A háttér a beállítás, a téma és a Kezdőlap mérete szerint; ha egyik se változott, nincs dolga."""
        spec = os.environ.get("PTH_DEMO_WALLPAPER") or (SETTINGS.get("display") or {}).get("wallpaper")
        size, theme, k = self._home_size(), self.current_ds_theme(), pth_design.dp_factor(UI_SCALE)
        key = (pth_wallpaper.resolve_spec(spec)[0], size, theme, self.dock.on)
        if key != self._wp_key:
            self._wp_key = key
            row = 0 if self.dock.on else pth_dock_layout.row(1, size[0] / k, self.home_tight).height
            self.backdrop.use(spec, size, pth_backdrop_sky.horizon(size[1] / k, row), theme)

    def _on_home_resize(self, *_):
        if self._wp_resize_src:
            GLib.source_remove(self._wp_resize_src)
        self._wp_resize_src = GLib.timeout_add(90, lambda: (
            setattr(self, "_wp_resize_src", 0),
            self.apply_wallpaper(),
            False,
        )[-1])
        self._schedule_layout_check("home_resize", 320)

    def _sync_recolor_timer(self):
        want = self.theme_mode() == "auto"
        src = getattr(self, "_recolor_src", 0)
        if want and not src:
            self._recolor_src = GLib.timeout_add_seconds(60, self._recolor_tick)
        elif not want and src:
            GLib.source_remove(src)
            self._recolor_src = 0

    def _recolor_tick(self):
        if self.theme_mode() != "auto":
            self._recolor_src = 0
            return False
        self._recolor()
        return True

    def _recolor(self):
        self._sync_recolor_timer()
        n = now()
        ds_theme = pth_design.resolve_current_theme(
            SETTINGS, now=n, demo=os.environ.get("PTH_DEMO_THEME")
        )
        accent_changed = pth_design.use_accent(SETTINGS)
        accent = pth_design.accent()
        key = (ds_theme, accent, UI_SCALE)
        prev = getattr(self, "_recolor_key", None)
        if key == prev and not accent_changed:
            return True
        self._recolor_key = key
        self.ds_theme = ds_theme
        accent_new = accent_changed or (prev is not None and prev[1] != accent)
        scale_new = prev is not None and prev[2] != UI_SCALE
        if accent_new or scale_new:
            self._css_load(self.ds_css, pth_design.build_css(UI_SCALE))
        if accent_new:
            for win in Gtk.Window.list_toplevels():
                pth_ds.set_accent_class(win, accent)
        if getattr(self, "settings_frame", None) is not None:
            self.settings_frame.set_theme(ds_theme)
            if getattr(self, "first_run", None) is not None:
                self.first_run.set_theme(ds_theme)
        if hasattr(self, "home_page"):
            pth_ds.set_theme_class(self.home_page, ds_theme)
        if getattr(self, "apps_page", None) is not None:
            self.apps_panel.set_theme(ds_theme)
        if getattr(self, "ask_modal", None) is not None:
            self.ask_modal.set_theme(ds_theme)
        if getattr(self, "vol_popover", None) is not None:
            self.vol_popover.set_theme(ds_theme)
        if getattr(self, "tiles_mgr", None) is not None:
            self.tiles_mgr.ctx_menu.set_theme(ds_theme)
        if getattr(self, "app_switcher", None) is not None:
            self.app_switcher.set_theme(ds_theme)
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.set_theme(ds_theme)
        if getattr(self, "home_panel", None) is not None:
            self.home_panel.set_theme(ds_theme)
        if getattr(self, "toast", None) is not None:
            self.toast.set_theme(ds_theme)
        if getattr(self, "android_header", None) is not None:
            self.android_header.set_theme(ds_theme)
        if getattr(self, "android_splash", None) is not None:
            self.android_splash.set_theme(ds_theme)
        if getattr(self, "app_exit", None) is not None:
            self.app_exit.set_theme(ds_theme)
        self._sync_waybar_style(ds_theme)
        ds_pal = pth_design.palette(ds_theme)
        theme_new = ds_pal != self.colors
        if theme_new:
            self.colors = ds_pal
            self._css_load(self.dyn, DYN_CSS.format(**ds_pal))
        for ic in getattr(self, "dock_fallback_icons", ()):
            ic.set_color(ds_pal["fg"])
        if theme_new and self.dock.on:
            self.dock.sync()
        self._paint_topbar()
        if hasattr(self, "_wx_icons"):
            for ic in self._wx_icons:
                ic.set_color(ds_pal["fg"])
        self.apply_wallpaper()
        if (
            pth_system_theme is not None
            and not os.environ.get("PTH_TEST")
            and ds_theme != getattr(self, "_last_sys_theme", None)
        ):
            self._last_sys_theme = ds_theme
            pth_system_theme.sync_system_theme_async(ds_theme)
        return True

    def _paint_topbar(self):
        if getattr(self, "topbar", None) is not None:
            self.topbar.recolor(pth_design.palette(self.current_ds_theme()), alarm=self.win.has_css_class("alarm"))

    def apply_animations(self):
        self._tell_bar_look()
        on = bool((SETTINGS.get("display") or {}).get("animations", True))
        ttype = Gtk.StackTransitionType.CROSSFADE if on else Gtk.StackTransitionType.NONE
        dur_ms = pth_design.MOTION["page"] if on else 0
        self.stack.set_transition_type(ttype)
        self.stack.set_transition_duration(dur_ms)
        if hasattr(self, "tstack"):
            self.tstack.set_transition_type(ttype)
            self.tstack.set_transition_duration(pth_design.MOTION["category"] if on else 0)
        if getattr(self, "settings_frame", None) is not None:
            self.settings_frame.apply_animations(on)
        if getattr(self, "vol_popover", None) is not None:
            self.vol_popover.set_animations(on)
        if getattr(self, "tiles_mgr", None) is not None:
            self.tiles_mgr.ctx_menu.set_animations(on)
        if getattr(self, "ask_modal", None) is not None:
            self.ask_modal.set_animations(on)
        if getattr(self, "app_switcher", None) is not None:
            self.app_switcher.set_animations(on)
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.set_animations(on)
        if getattr(self, "home_panel", None) is not None:
            self.home_panel.set_animations(on)
        self.apps_panel.set_animations(on)
        if getattr(self, "toast", None) is not None:
            self.toast.set_animations(on)
        if getattr(self, "announce", None) is not None:
            self.announce.set_animations(on)
        if getattr(self, "android_splash", None) is not None:
            self.android_splash.set_animations(on)
        if getattr(self, "app_exit", None) is not None:
            self.app_exit.set_animations(on)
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
            if self.dock.on:
                clear(self.apps_container)
                self.dock_buttons, self.dock_fallback_icons = [], []
            else:
                self.tiles_mgr.populate_home_grid(self.apps_container)
            if self.win is not None:
                self.dock.sync()
            self.apply_running_states(animate=False)

    def dock_moved(self):
        """Az appsor átköltözött a Kezdőlap és az alsó sáv közt: a felszabadult hely a widgeteké, a domb lejjebb kerül."""
        self.dock_wrap.set_visible(not self.dock.on)
        if self.home_board is not None:
            self.home_board.glide_next()
        self.rebuild_home_tiles()
        self.apply_wallpaper()

    def dock_room(self, on):
        """A widgetek rendezésekor a tálcának kell hely: ha az appsor nincs a Kezdőlapon, addig az üres helye áll ott."""
        if self.dock.on:
            k = pth_design.dp_factor(UI_SCALE)
            self.apps_container.set_size_request(-1, round(pth_dock_layout.row(1, self._home_size()[0] / k, self.home_tight).height * k))
            self.dock_wrap.set_visible(on)
            self.home_board.glide_next()

    def start_photo_frame(self):
        """A képkeret azonnali indítása (Gyorsbeállítások, „Kipróbálás”)."""
        if self.photo_frame is None or not self.photo_frame.show_now():
            self.show_toast("A képkeret most nem indítható", "qs_frame")

    def take_screenshot(self):
        """Képernyőkép a panel alatti appról: a Gyorsbeállítások panel, a billentyűzet és minden üzenet
        eltűnik róla (a billentyűzetet már a panel nyitása bezárja)."""
        if getattr(self, "_shot_busy", False):
            return
        self._shot_busy = True
        osk_deadline = time.monotonic() + SHOT_OSK_WAIT_S
        if getattr(self, "toast", None) is not None:
            self.toast.hide(immediate=True)

        def wait_gone():
            qs = getattr(self, "quick_settings", None)
            if qs is not None and qs.win is not None and qs.win.get_visible():
                return True
            if pth_osk.read_osk_shown_state() and time.monotonic() < osk_deadline:
                return True
            # Az alsó sáv kijelölése és a kompozitor utolsó képkockája is frissüljön
            GLib.timeout_add(SHOT_SETTLE_MS, lambda: (
                threading.Thread(target=work, daemon=True).start(), False)[1])
            return False

        def work():
            path = pth_screenshot.take()
            GLib.idle_add(done, path)

        def done(path):
            self._shot_busy = False
            pth_event_log.log_event("ui", "screenshot", "launcher", ok=bool(path))
            if path is None:
                self.show_toast("A képernyőkép mentése nem sikerült", "qs_shot")
            else:
                self.show_toast("Képernyőkép mentve", "qs_shot", on_tap=lambda: self._open_file(path))
            return False

        GLib.timeout_add(40, wait_gone)

    def _open_file(self, path):
        """Fájl megnyitása az alapértelmezett alkalmazással, a launchertől független folyamatban."""
        pth_settings.spawn_app(["gio", "open", path])

    def show_toast(self, message, icon_name=None, on_tap=None, ms=None):
        """Egységes apró rendszer-pirula az alsó sáv fölött (~2 mp; koppinthatóan ~5 mp; hosszabb szövegnél `ms`)."""
        if getattr(self, "photo_frame", None) is not None and self.photo_frame.is_open():
            return
        if getattr(self, "toast", None) is not None:
            if on_tap is not None:
                self.toast.show(message, icon_name=icon_name, on_tap=on_tap,
                                duration_ms=pth_toast.TOAST_ACTION_MS)
            else:
                self.toast.show(message, icon_name=icon_name, duration_ms=ms or pth_toast.TOAST_DURATION_MS)

    def sync_android_header(self):
        """Szinkronizálja a fix módú Android fejlécet a beállítással."""
        if getattr(self, "android_header", None) is not None:
            self.android_header.sync_enabled()

    def _handle_android_splash_action(self, cmd):
        """D-Bus vezérlés teljes képernyő / külső átmeneti takaráshoz."""
        splash = getattr(self, "android_splash", None)
        if splash is None:
            return
        c = str(cmd or "").strip().lower()
        if c == "fs_enter":
            hdr = getattr(self, "android_header", None)
            wins_now = self._toplevel_monitor_wins or pth_toplevels.list_windows()
            front = pth_android.resolve_front_android_window(wins=wins_now, query_top=False)
            aid = str((front or {}).get("app_id") or "")

            def _commit_enter():
                if hdr is not None:
                    hdr.hide_immediate()

            def _window_enter():
                if front is not None:
                    pth_toplevels.set_window_fullscreen(
                        {"app_id": aid, "title": str(front.get("title") or "")}, on=True,
                    )
            splash.show_transition(
                "fs_enter", on_commit=_commit_enter, window_op=_window_enter, app_key=aid)
        elif c == "fs_exit":
            hdr = getattr(self, "android_header", None)
            wins_now = self._toplevel_monitor_wins or pth_toplevels.list_windows()
            fs_w = next(
                (w for w in wins_now
                 if pth_toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized") and w.get("fullscreen")),
                None,
            )
            if fs_w is None:
                fs_w = next(
                    (w for w in wins_now
                     if pth_toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")),
                    None,
                )
            aid = str((fs_w or {}).get("app_id") or "")

            def _window_exit():
                if fs_w is not None:
                    pth_toplevels.set_window_fullscreen(
                        {"app_id": aid, "title": str(fs_w.get("title") or "")}, on=False,
                    )

            def _commit_exit():
                if hdr is not None:
                    hdr.reveal_for_package(assume_windowed=True)
            splash.show_transition(
                "fs_exit", on_commit=_commit_exit, window_op=_window_exit, app_key=aid)
        elif c == "ready":
            def _rev():
                if splash.sm.mode == "fs_exit" and getattr(self, "android_header", None) is not None:
                    self.android_header.reveal_for_package(assume_windowed=True)
            splash.reveal(on_reveal=_rev, reason="dbus_ready")
        elif c == "cancel":
            splash.cancel()

    def _resolve_android_title(self, pkg, title=None):
        t = str(title or "").strip()
        if t:
            return t
        if pth_android_header is not None:
            try:
                info = pth_android_header.header_info({"app_id": f"waydroid.{pkg}"}, active_pkg=pkg, cfg=SETTINGS)
                if info.get("title"):
                    return str(info["title"])
            except Exception:  # noqa: S110  # fejléccím-feloldási tartalék: a csempe- vagy csomagnévre esik vissza
                pass
        for tile in (SETTINGS.get("tiles") or []):
            if tile.get("type") == "android" and str(tile.get("package") or "").strip() == pkg and tile.get("name"):
                return str(tile["name"])
        return pth_android.display_name_for(pkg, pkg)

    def _on_android_splash_timeout_abort(self, pkg, sgen=None):
        """Félbemaradt Android-indítás lezárása és háttérben történő bezárása időkorlát után."""
        splash = getattr(self, "android_splash", None)
        if sgen is not None and splash is not None and sgen != splash.sm.gen:
            return
        st = getattr(self, "_android_launch_state", None)
        if isinstance(st, dict) and st.get("pkg") == pkg:
            st["active"] = False
            if st.get("cancel_ev") is not None:
                st["cancel_ev"].set()
            if st.get("spinner") and st.get("btn") is not None:
                self.finish_tile_launch(st["btn"], "Időkorlát")
        threading.Thread(
            target=lambda: pth_android.close_app(pkg, keep_hidden=True),
            daemon=True,
        ).start()

    def _on_android_splash_before_timeout(self, pkg, sgen):
        """Végső splash időkorlát előtt háttérszálon ellenőrzi, nem jelent-e meg mégis az app.
        Azonnal 'pending'-et ad vissza (nem blokkolja a GTK fő szálat); a döntés GLib.idle_add-dal
        a fő szálon fut le, és minden visszahívás ellenőrzi a generációt."""
        splash = getattr(self, "android_splash", None)
        if splash is None or sgen != splash.sm.gen or splash.sm.state != "showing":
            return False

        def _finish(ready, failed):
            cur_splash = getattr(self, "android_splash", None)
            if cur_splash is None or sgen != cur_splash.sm.gen or cur_splash.sm.state != "checking":
                return False
            if ready and not failed:
                def _rev():
                    if getattr(self, "android_header", None) is not None:
                        self.android_header.reveal_for_package(pkg)
                cur_splash.resolve_timeout_check(sgen, True, on_reveal=_rev)
                st = getattr(self, "_android_launch_state", None)
                if isinstance(st, dict) and st.get("pkg") == pkg:
                    st["active"] = False
                    if st.get("cancel_ev") is not None:
                        st["cancel_ev"].set()
                    if st.get("spinner") and st.get("btn") is not None:
                        self.finish_tile_launch(st["btn"], None)
                return False
            cur_splash.resolve_timeout_check(sgen, False)
            self._on_android_splash_timeout_abort(pkg, sgen)
            return False

        def _worker():
            ready = False
            failed = False
            try:
                ready = bool(
                    pth_android.find_existing_window(pkg) is not None
                    or pth_android.is_app_drawn(pkg, timeout=1.0)
                )
            except Exception:
                ready = False
                failed = True
            GLib.idle_add(_finish, ready, failed)

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception:
            self._on_android_splash_timeout_abort(pkg, sgen)
            return False
        return "pending"

    def launch_android_app(self, pkg, title=None, source="home", btn=None, on_progress=None, on_done=None, origin=None):
        """Központi Android-indítás/váltás/visszahozás indítóképpel és szinkron fejléccel. `origin`: lásd `LiveHome.open`."""
        pkg = str(pkg or "").strip()
        if not pkg or not pth_android.valid_package(pkg):
            if callable(on_done):
                on_done(False, "Érvénytelen Android csomagnév")
            return
        disp_title = self._resolve_android_title(pkg, title)

        # Gyors egymás utáni ismételt koppintás ugyanarra az appra: ne indítsunk párhuzamos szálakat
        cur_state = getattr(self, "_android_launch_state", None)
        if (
            isinstance(cur_state, dict)
            and cur_state.get("active")
            and cur_state.get("pkg") == pkg
            and cur_state.get("cancel_ev") is not None
            and not cur_state["cancel_ev"].is_set()
        ):
            if callable(on_done):
                cur_state.setdefault("extra_on_done", []).append(on_done)
            return

        if hasattr(self, "nav") and self.nav is not None and source != "switcher":
            self.nav.note_app_launch(
                pth_navigation.make_app_key("android", pkg),
                app_id=f"waydroid.{pkg}",
                package=pkg,
                source=source,
            )
        # Bezárás közbeni azonnali újranyitásnál a régi bezárás már ne léphessen életbe
        pth_android.mark_opening(pkg)

        # Előző, másik appra irányuló indítás tiszta leváltása (háttérben betölthet, nem ugrik elő)
        if isinstance(cur_state, dict):
            cur_state["active"] = False
            if cur_state.get("spinner") and cur_state.get("btn") is not None:
                self.finish_tile_launch(cur_state["btn"], None)
        prev_cancel = getattr(self, "_android_launch_cancel", None)
        if prev_cancel is not None:
            self._android_cancel_reason = "switch"
            prev_cancel.set()
        prev_desk = getattr(self, "_desktop_launch_cancel", None)
        if prev_desk is not None:
            prev_desk.set()
        cur_desk = getattr(self, "_desktop_launch_state", None)
        if isinstance(cur_desk, dict):
            cur_desk["active"] = False
            if cur_desk.get("spinner") and cur_desk.get("btn") is not None:
                self.finish_tile_launch(cur_desk["btn"], None)
        cancel_ev = threading.Event()
        self._android_launch_cancel = cancel_ev
        self._android_cancel_reason = ""

        mon_wins = getattr(self, "_toplevel_monitor_wins", None)
        existing = pth_android.find_existing_window(pkg, wins=mon_wins)
        open_pkgs = pth_android.get_open_packages()
        if existing is not None or pkg in open_pkgs:
            mode = "resume"
        elif open_pkgs:
            mode = "switch"
        else:
            mode = "launch"
        is_fs = bool(mode == "resume" and existing and existing.get("fullscreen"))

        started_spinner = bool(btn is not None and mode in ("launch", "switch"))
        launch_state = {
            "pkg": pkg,
            "active": True,
            "btn": btn,
            "spinner": started_spinner,
            "cancel_ev": cancel_ev,
            "extra_on_done": [],
        }
        self._android_launch_state = launch_state

        if getattr(self, "app_exit", None) is not None:
            self.app_exit.cancel()
        splash = getattr(self, "android_splash", None)
        sgen = None
        app_key = pth_navigation.make_app_key("android", pkg)
        live = getattr(self, "live_home", None)
        grown = bool(splash is not None and live is not None and mode == "resume"
                     and (origin is not None or source in ("home", "bar") and btn is not None)
                     and live.open(existing, pkg, lambda: _start_work(), on_slow=lambda: splash.unbare(sgen), origin=origin))
        if splash is not None:
            sgen = splash.show_app(
                pkg, disp_title, mode=mode,
                timeout_s=pth_android_splash.DEFAULT_TIMEOUT_S, full_cover=is_fs,
                app_kind="android", app_key=app_key, app_id=f"waydroid.{pkg}", bare=grown,
            )
            if mode == "launch" and pth_android.is_first_boot():
                splash.set_subtitle(sgen, "Az Android első indítása 1–2 percig eltarthat…")
        if started_spinner:
            self.begin_tile_launch(btn, keep_until_ready=True, timeout_s=110)

        def _prog(msg):
            if cancel_ev.is_set():
                return
            if splash is not None and sgen is not None:
                GLib.idle_add(lambda m=msg, g=sgen: (splash.set_subtitle(g, m), False)[1])
            if callable(on_progress):
                GLib.idle_add(lambda m=msg: (on_progress(m), False)[1])

        def _superseded():
            return self._android_launch_cancel is not cancel_ev

        def work():
            ok = False
            msg = ""
            try:
                t_wall = time.time()
                # A 16c óta az Android-ablak mindig a teljes kijelzőméret (a sávok fölötte vannak)
                want_sz = pth_android.fixed_display_size()
                if existing is None:
                    # Az előző app teljes képernyője nem maradhat az új appon (a takarás alatt vesszük le)
                    pth_toplevels.clear_android_fullscreen()
                if mode == "resume":
                    if getattr(self, "nav", None) is not None:
                        self.nav.wait_left()
                    if cancel_ev.is_set():
                        return
                    ok = pth_android.activate_existing_window(pkg)
                    if not ok:
                        ok, msg = pth_android.launch_app(
                            pkg, on_progress=_prog, cancel_ev=cancel_ev, superseded=_superseded)
                    if cancel_ev.is_set() and not _superseded() and getattr(self, "_android_cancel_reason", "") in ("minimize", "close"):
                        if self._android_cancel_reason == "close":
                            pth_android.close_app(pkg, keep_hidden=True)
                        else:
                            pth_toplevels.minimize_android_windows()
                    if ok and not cancel_ev.is_set():
                        vis_ok, vis_reason = pth_android.wait_app_visual_ready(
                            pkg, want_size=want_sz, require_fullscreen=None,
                            # Háttérből új indítással előhozott appnál a kép addig a régi appé
                            timeout_s=15.0, settle_ms=60, check_drawn=existing is None,
                            slow_notify_s=6.0, on_slow=lambda: _prog("Az alkalmazás még töltődik…"),
                            since_epoch=t_wall, cancel_ev=cancel_ev,
                        )
                        if not vis_ok and vis_reason != "cancelled":
                            if vis_reason == "waydroid_stopped":
                                ok, msg = False, "A Waydroid munkamenet váratlanul leállt"
                            elif vis_reason == "app_crashed":
                                ok, msg = False, f"A(z) {disp_title} alkalmazás összeomlott"
                else:
                    st_before = pth_android._fast_container_state()
                    if st_before == "stopped" and splash is not None and sgen is not None:
                        GLib.idle_add(lambda g=sgen: (splash.extend_timeout(g, 110.0), False)[1])
                    ok, msg = pth_android.launch_app(
                        pkg, on_progress=_prog, cancel_ev=cancel_ev, superseded=_superseded)
                    if cancel_ev.is_set() and not _superseded() and getattr(self, "_android_cancel_reason", "") in ("minimize", "close"):
                        if self._android_cancel_reason == "close":
                            pth_android.close_app(pkg, keep_hidden=True)
                        else:
                            pth_toplevels.minimize_android_windows()
                    if ok and not cancel_ev.is_set():
                        if splash is not None and sgen is not None:
                            GLib.idle_add(lambda g=sgen: (splash.extend_timeout(g, 45.0), False)[1])
                        vis_ok, vis_reason = pth_android.wait_app_visual_ready(
                            pkg, want_size=want_sz, require_fullscreen=None,
                            timeout_s=40.0, settle_ms=100, check_drawn=True,
                            drawn_fallback_s=5.0, slow_notify_s=6.5,
                            on_slow=lambda: _prog("Az alkalmazás még töltődik…"),
                            since_epoch=t_wall, cancel_ev=cancel_ev,
                        )
                        if not vis_ok and vis_reason != "cancelled":
                            if vis_reason == "waydroid_stopped":
                                ok, msg = False, "A Waydroid munkamenet váratlanul leállt"
                            elif vis_reason == "app_crashed":
                                ok, msg = False, f"A(z) {disp_title} alkalmazás összeomlott"
                            elif vis_reason == "timeout":
                                # Utolsó ellenőrzés: ha az app időközben mégis megjelent, ne hibázzunk
                                if pth_android.find_existing_window(pkg) is not None or pth_android.is_app_drawn(pkg, timeout=1.0):
                                    ok = True
                                else:
                                    ok, msg = False, f"A(z) {disp_title} alkalmazás nem indult el időben"
                                    pth_android.close_app(pkg, keep_hidden=True)
            except Exception as e:
                log_exception(*sys.exc_info())
                pth_event_log.log_event("android", "bg_error", "launcher", ok=False, pkg=pkg, err=str(e))
                ok = False
                if not msg:
                    msg = f"Nem sikerült megnyitni: {disp_title}"
            finally:
                def finish():
                    try:
                        launch_state["active"] = False
                        if started_spinner:
                            self.finish_tile_launch(btn, None if ok else msg)
                        if cancel_ev.is_set():
                            if splash is not None and sgen is not None:
                                splash.abort(sgen)
                            if callable(on_done):
                                on_done(False, "")
                            for cb in launch_state.get("extra_on_done", ()):
                                cb(False, "")
                            return False
                        if ok:
                            def _on_covered_home():
                                if getattr(self, "nav", None) is not None:
                                    self.nav.commit_home_underneath(reason="android_covered")
                            if splash is not None and sgen is not None:
                                def _reveal_hdr():
                                    _on_covered_home()
                                    if getattr(self, "android_header", None) is not None:
                                        self.android_header.reveal_for_package(pkg)
                                    if grown:
                                        live.app_ready()
                                splash.reveal(sgen, on_reveal=_reveal_hdr, reason=mode)
                            else:
                                _on_covered_home()
                                if getattr(self, "android_header", None) is not None:
                                    self.android_header.refresh()
                        else:
                            if splash is not None and sgen is not None:
                                splash.abort(sgen, toast_msg=msg or f"Nem sikerült megnyitni: {disp_title}")
                        if callable(on_done):
                            on_done(ok, msg)
                        for cb in launch_state.get("extra_on_done", ()):
                            cb(ok, msg)
                    except Exception as e:
                        log_exception(*sys.exc_info())
                        pth_event_log.log_event("android", "bg_error", "launcher_finish", ok=False, err=str(e))
                        if splash is not None and sgen is not None:
                            splash.abort(sgen)
                    return False

                GLib.idle_add(finish)

        def _start_work():
            if not cancel_ev.is_set():
                threading.Thread(target=work, daemon=True).start()
            return False

        if grown:
            pass                # az élő kép első képkockája után indul
        elif splash is not None and mode in ("resume", "switch"):
            GLib.timeout_add(55, _start_work)
        else:
            _start_work()

    def _on_desktop_splash_timeout_abort(self, sgen=None):
        """Lejárt Linux/böngésző indítókép takarítása."""
        splash = getattr(self, "android_splash", None)
        if sgen is not None and splash is not None and sgen != splash.sm.gen:
            return
        st = getattr(self, "_desktop_launch_state", None)
        if isinstance(st, dict):
            st["active"] = False
            if st.get("cancel_ev") is not None:
                st["cancel_ev"].set()
            if st.get("spinner") and st.get("btn") is not None:
                self.finish_tile_launch(st["btn"], "Időkorlát")

    def _launch_tile_by_index(self, raw_idx, source="keybind"):
        """Gyorsbillentyűről (`--open N`) indított csempe a futó launcherben (egységes indítóképpel)."""
        try:
            idx = int(raw_idx)
        except (TypeError, ValueError):
            return
        if not (0 <= idx < len(APPS)):
            return
        ent = APPS[idx]
        name, _sub, cmd, state, match = ent
        tiles = [t for t in (SETTINGS.get("tiles") or []) if t.get("enabled", True)]
        tile = tiles[idx] if idx < len(tiles) else {}
        if state == "android":
            pkg = str(tile.get("package") or "").strip()
            if not pkg and isinstance(cmd, list) and len(cmd) >= 4:
                pkg = str(cmd[3])
            if pkg:
                self.launch_android_app(pkg, title=name, source=source)
            return
        kind = str(tile.get("type") or state or "linux").strip().lower()
        if kind == "app":
            kind = "linux"
        self.launch_desktop_app(
            tile=tile,
            desktop_id=str(tile.get("desktop_id") or "").strip(),
            title=name,
            match=str(match or "").strip(),
            kind=kind,
            entry=ent,
            source=source,
        )

    def launch_desktop_app(self, app_info=None, desktop_id="", title="", url="", match="",
                           kind="linux", tile=None, entry=None, source="home", btn=None,
                           is_restart=False, restart_entry=None, on_done=None, origin=None):
        """Központi Linux / Chromium / webapp / parancs indítás egységes indítóképpel. `origin`: lásd `LiveHome.open`.

        Ha az appnak már van ablaka (és nem újraindítás), azonnal előtérbe hozza indítókép nélkül.
        """
        if pth_android_splash is None:
            if app_info is not None:
                try:
                    disp = Gdk.Display.get_default()
                    pth_settings.launch_desktop(app_info, disp.get_app_launch_context() if disp else None)
                except (GLib.Error, OSError):
                    pass
            elif entry is not None:
                launch_tile_entry(entry)
            return
        spec = pth_android_splash.extract_desktop_spec(
            desktop_id=desktop_id, name=title, url=url, match=match,
            kind=kind, app_info=app_info, tile=tile, cfg=SETTINGS,
        )
        disp_title = str(title or spec.get("name") or spec.get("desktop_id") or "Alkalmazás").strip()
        app_key = spec.get("app_key") or pth_navigation.make_app_key("win", spec.get("app_id") or disp_title)
        mon_wins = getattr(self, "_toplevel_monitor_wins", None)
        wins_now = list(mon_wins) if isinstance(mon_wins, list) else (
            [] if os.environ.get("PTH_TEST") else pth_toplevels.list_windows()
        )
        if not is_restart:
            existing = pth_android_splash.find_existing_desktop_window(wins_now, spec)
            if existing is not None:
                # Ha a futó/lerakott ablak egy ablakpár tagja, az EGÉSZ párt hozzuk vissza indítókép nélkül!
                epair, _eside = pth_window_pairs.find_pair_for_window(pth_window_pairs.load_pairs(), existing)
                if epair is not None:
                    if hasattr(self, "nav") and self.nav is not None and source != "switcher":
                        self.nav.restore_pair_with_cover(epair["id"], source=source)
                    elif hasattr(self, "nav") and self.nav is not None:
                        self.nav.commit_home_underneath(reason="pair_focus_existing")
                    if callable(on_done):
                        on_done(True, "")
                    return
                # Már futó Linux/böngésző/webapp ablak: azonnali előhozás indítókép nélkül!
                if hasattr(self, "nav") and self.nav is not None and source != "switcher":
                    self.nav.cancel_reopening()
                    self.nav.note_app_launch(app_key, app_id=existing.get("app_id") or spec.get("app_id") or "", source=source)

                def _raise():
                    if getattr(self, "nav", None) is not None:
                        self.nav.wait_left()
                    pth_toplevels.activate_window(existing)
                live = getattr(self, "live_home", None)
                grown = bool(live is not None and (origin is not None or source in ("home", "bar") and btn is not None)
                             and live.open(existing, "", lambda: threading.Thread(target=_raise, daemon=True).start(), origin=origin))
                if not grown and not os.environ.get("PTH_TEST"):
                    pth_toplevels.activate_window(existing)
                if hasattr(self, "nav") and self.nav is not None:
                    self.nav.commit_home_underneath(reason="desktop_focus_existing")
                if callable(on_done):
                    on_done(True, "")
                return

        # Gyors dupla koppintás ugyanarra az appra töltés közben
        cur_desk = getattr(self, "_desktop_launch_state", None)
        if (
            not is_restart
            and isinstance(cur_desk, dict)
            and cur_desk.get("active")
            and cur_desk.get("app_key") == app_key
            and cur_desk.get("cancel_ev") is not None
            and not cur_desk["cancel_ev"].is_set()
        ):
            if callable(on_done):
                cur_desk.setdefault("extra_on_done", []).append(on_done)
            return

        if hasattr(self, "nav") and self.nav is not None and source != "switcher":
            self.nav.note_app_launch(app_key, app_id=spec.get("app_id") or "", source=source)

        # Előző indítás tiszta leváltása (háttérben betölthet, de nem ugrik elő magától)
        prev_andr = getattr(self, "_android_launch_cancel", None)
        if prev_andr is not None:
            self._android_cancel_reason = "switch"
            prev_andr.set()
        cur_andr = getattr(self, "_android_launch_state", None)
        if isinstance(cur_andr, dict):
            cur_andr["active"] = False
            if cur_andr.get("spinner") and cur_andr.get("btn") is not None:
                self.finish_tile_launch(cur_andr["btn"], None)
        if isinstance(cur_desk, dict):
            cur_desk["active"] = False
            if cur_desk.get("cancel_ev") is not None:
                cur_desk["cancel_ev"].set()
            if cur_desk.get("spinner") and cur_desk.get("btn") is not None:
                self.finish_tile_launch(cur_desk["btn"], None)

        cancel_ev = threading.Event()
        self._desktop_launch_cancel = cancel_ev
        # A2: az „előtte / utána” összevetés UGYANAZON a Wayland-kapcsolaton történjen,
        # amelyet még az indítás ELŐTT nyitunk meg (sosem a monitor kapcsolat ID-it vetjük össze).
        wait_wl_cli = None
        before_wins = wins_now
        if not os.environ.get("PTH_TEST") and os.environ.get("WAYLAND_DISPLAY"):
            try:
                c = pth_toplevels.WaylandToplevelClient()
                c.connect(timeout=0.6)
                wait_wl_cli = c
                before_wins = c.snapshot()
            except OSError:
                wait_wl_cli = None
        before_ids = {w.get("id") for w in before_wins if w.get("id") is not None}
        before_min_ids = {w.get("id") for w in before_wins if w.get("id") is not None and w.get("minimized")}
        before_act = next((w.get("id") for w in before_wins if w.get("active") and not w.get("minimized")), None)

        started_spinner = bool(btn is not None)
        launch_state = {
            "app_key": app_key,
            "active": True,
            "btn": btn,
            "spinner": started_spinner,
            "cancel_ev": cancel_ev,
            "extra_on_done": [],
        }
        self._desktop_launch_state = launch_state

        if getattr(self, "app_exit", None) is not None:
            self.app_exit.cancel()
        splash = getattr(self, "android_splash", None)
        sgen = None
        if splash is not None:
            sgen = splash.show_app(
                pkg="", title=disp_title, mode="launch",
                timeout_s=pth_android_splash.DEFAULT_LINUX_TIMEOUT_S,
                full_cover=False,
                app_kind=spec.get("kind") or "linux",
                app_key=app_key,
                tile=tile,
                desktop_id=spec.get("desktop_id") or "",
                app_info=app_info,
                app_id=spec.get("app_id") or "",
                spec=spec,
            )
        if started_spinner:
            self.begin_tile_launch(btn, keep_until_ready=True, timeout_s=18)

        # Az indítás főszálon (Gio.DesktopAppInfo.launch) ha rendelkezésre áll, vagy subprocess-szel
        launched_proc = None
        launch_err = ""
        if not is_restart:
            launched_proc, launch_err = self._spawn_desktop_target(app_info, entry, spec)
            if launch_err:
                if wait_wl_cli is not None:
                    try:
                        wait_wl_cli.close_conn()
                    except Exception:
                        pass
                launch_state["active"] = False
                if started_spinner:
                    self.finish_tile_launch(btn, "Indítási hiba")
                if splash is not None and sgen is not None:
                    splash.abort(sgen, toast_msg=f"Nem sikerült megnyitni: {disp_title}")
                if callable(on_done):
                    on_done(False, launch_err)
                return

        def _finish_ui(ok, msg, reason=""):
            try:
                launch_state["active"] = False
                if started_spinner:
                    self.finish_tile_launch(btn, None if ok else msg)
                if cancel_ev.is_set():
                    if splash is not None and sgen is not None:
                        splash.abort(sgen)
                    if callable(on_done):
                        on_done(False, "")
                    for cb in launch_state.get("extra_on_done", ()):
                        cb(False, "")
                    return False
                if ok:
                    def _covered():
                        if reason != "command_done" and getattr(self, "nav", None) is not None:
                            self.nav.commit_home_underneath(reason=f"desktop_covered:{reason or 'ready'}")
                    if splash is not None and sgen is not None:
                        splash.reveal(sgen, on_reveal=_covered, reason=reason or "ready")
                    else:
                        _covered()
                else:
                    if splash is not None and sgen is not None:
                        splash.abort(sgen, toast_msg=msg or f"Nem sikerült megnyitni: {disp_title}")
                if callable(on_done):
                    on_done(ok, msg)
                for cb in launch_state.get("extra_on_done", ()):
                    cb(ok, msg)
            except Exception as e:
                log_exception(*sys.exc_info())
                pth_event_log.log_event("app", "bg_error", "desktop_finish", ok=False, err=str(e))
                if splash is not None and sgen is not None:
                    splash.abort(sgen)
            return False

        restart_ref = pth_toplevels.stable_ref(restart_entry) if is_restart and restart_entry is not None else None

        def work():
            proc = launched_proc
            cli = wait_wl_cli
            ok = False
            msg = ""
            reason = "ready"
            try:
                if is_restart:
                    if restart_entry is not None and not os.environ.get("PTH_TEST"):
                        pth_toplevels.close_window(restart_entry)
                        for _ in range(30):
                            if cancel_ev.is_set():
                                return
                            time.sleep(0.15)
                            if cli is not None:
                                try:
                                    cli.pump_nonblocking()
                                    cur_ws = cli.snapshot()
                                except OSError:
                                    cur_ws = pth_toplevels.list_windows()
                            else:
                                cur_ws = pth_toplevels.list_windows()
                            if not any(
                                (restart_ref and pth_toplevels.ref_matches_window(restart_ref, w, strict_identifier=True))
                                or (not (restart_ref or {}).get("identifier")
                                    and pth_android_splash.desktop_app_id_matches(w.get("app_id"), spec))
                                for w in cur_ws
                            ):
                                break
                        before_ids.clear()
                        before_min_ids.clear()
                        if cli is not None:
                            try:
                                cli.pump_nonblocking()
                                cur_ws = cli.snapshot()
                            except OSError:
                                cli.close_conn()
                                cli = None
                                cur_ws = []
                        else:
                            cur_ws = []
                        before_ids.update(w.get("id") for w in cur_ws if w.get("id") is not None)
                        before_min_ids.update(w.get("id") for w in cur_ws if w.get("id") is not None and w.get("minimized"))
                        before_act_local = next((w.get("id") for w in cur_ws if w.get("active") and not w.get("minimized")), None)
                    else:
                        before_act_local = before_act
                    err_box = {"err": "", "proc": None}
                    ev_done = threading.Event()

                    def _do_spawn():
                        p, e = self._spawn_desktop_target(app_info, entry, spec)
                        err_box["proc"] = p
                        err_box["err"] = e
                        ev_done.set()
                        return False

                    GLib.idle_add(_do_spawn)
                    ev_done.wait(timeout=3.0)
                    if err_box["err"]:
                        ok, msg = False, f"Nem sikerült újraindítani: {disp_title}"
                        return
                    proc = err_box["proc"]
                else:
                    before_act_local = before_act

                sup_fn = (
                    (lambda w: bool(self.nav.match_suppressed_window(w)))
                    if hasattr(self, "nav") and self.nav is not None else None
                )
                ok, reason, _mwin = pth_android_splash.wait_desktop_visual_ready(
                    spec,
                    before_ids=before_ids,
                    before_active_id=before_act_local,
                    before_minimized_ids=before_min_ids,
                    suppressed_check=sup_fn,
                    proc=proc,
                    timeout_s=pth_android_splash.DEFAULT_LINUX_TIMEOUT_S,
                    cancel_ev=cancel_ev,
                    wl_cli=cli,
                    close_cli=True,
                )
                cli = None
                if not ok:
                    if reason == "crashed":
                        msg = f"A(z) {disp_title} alkalmazás nem indult el"
                    elif reason == "timeout":
                        msg = f"Nem sikerült megnyitni: {disp_title}"
            except Exception as e:
                log_exception(*sys.exc_info())
                pth_event_log.log_event("app", "bg_error", "desktop_launch", ok=False, err=str(e))
                ok, msg = False, f"Nem sikerült megnyitni: {disp_title}"
            finally:
                if cli is not None:
                    try:
                        cli.close_conn()
                    except Exception:
                        pass
                GLib.idle_add(_finish_ui, ok, msg, reason)

        threading.Thread(target=work, daemon=True).start()

    def _spawn_desktop_target(self, app_info, entry, spec):
        """Elindít egy Linux / böngésző / webapp célt; visszaad: (Popen_vagy_None, hibaüzenet)."""
        if os.environ.get("PTH_TEST"):
            return None, ""
        if app_info is not None:
            try:
                disp = Gdk.Display.get_default()
                pth_settings.launch_desktop(app_info, disp.get_app_launch_context() if disp else None)
                pth_event_log.log_event("app", "launch", "launcher", kind=spec.get("kind", "linux"), app_id=spec.get("desktop_id", ""), ok=True)
                return None, ""
            except (GLib.Error, OSError) as e:
                msg = str(getattr(e, "message", None) or e)
                pth_event_log.log_event("app", "launch_err", "launcher", kind=spec.get("kind", "linux"), app_id=spec.get("desktop_id", ""), ok=False, msg=msg)
                return None, msg
        if entry is not None:
            cmd = entry[2]
            if isinstance(cmd, list) and cmd:
                try:
                    return pth_settings.spawn_app(cmd), ""
                except OSError as e:
                    return None, str(e)
            ok = launch_tile_entry(entry)
            return None, ("" if ok else "Indítási hiba")
        did = spec.get("desktop_id") or ""
        if did:
            try:
                info = Gio.DesktopAppInfo.new(did if did.endswith(".desktop") else did + ".desktop")
                if info is not None:
                    disp = Gdk.Display.get_default()
                    pth_settings.launch_desktop(info, disp.get_app_launch_context() if disp else None)
                    return None, ""
            except Exception as e:
                return None, str(e)
        return None, "Hiányzó indítási cél"

    def _home_menu_open(self):
        """Van-e a Kezdőlapon, amit a Vissza bezár (lásd NavigationController.handle_launcher_back)."""
        menus = (getattr(getattr(self, "tiles_mgr", None), "ctx_menu", None), getattr(self, "vol_popover", None))
        return bool(getattr(self, "alarm_on", False) or getattr(getattr(self, "home_board", None), "window", None)) or any(getattr(m, "visible", False) for m in menus)

    def sync_nav_state(self, notify=True):
        """Frissíti a waybar navigációs állapotfájlját (Kezdőlap / Appváltó / Gyorsbeállítások)."""
        if not hasattr(self, "stack"):
            return
        cur = self.stack.get_visible_child_name() or "home"
        sw_open = bool(getattr(self, "app_switcher", None) and self.app_switcher.is_visible())
        qs_open = bool(getattr(self, "quick_settings", None) and self.quick_settings.is_visible())
        try:
            pth_waybar_nav.write_launcher_state(cur, switcher_open=sw_open, qs_open=qs_open, notify=notify,
                                                asking=bool(getattr(getattr(self, "nav", None), "question_open", False)),
                                                menu=self._home_menu_open(),
                                                panel_open=(self.home_panel_open() or self.apps_panel.is_visible()
                                                            or self.dock.menu_open()))
        except OSError:
            pass
        self.bar.tell(open={"switcher": sw_open, "status": qs_open, "ha": self.home_panel_open(), "apps": self.apps_panel.is_visible()})
        if getattr(self, "android_header", None) is not None:
            self.android_header.refresh()
        if getattr(self, "fullscreen_edge", None) is not None:
            self.fullscreen_edge.restack()

    def _apply_effective_osk_visible(self, vis, reason="dbus"):
        vis = bool(vis)
        if vis == self._osk_visible:
            return
        if self._osk_visible and not vis:
            self._osk_closed_at = time.monotonic()
        self._osk_visible = vis
        pth_event_log.log_event("osk", "visible", reason, visible=vis)
        pth_ds.notify_osk_visible(vis)
        if getattr(self, "fullscreen_edge", None) is not None:
            self.fullscreen_edge.sync()
        if getattr(self, "announce", None) is not None:
            self.announce.sync_position()
        self._schedule_layout_check("osk_visible", 160)

    def _watch_osk_dbus(self):
        """Figyeli az OSK D-Bus Visible tulajdonságát, a proxy valódi állapotával szűrve."""
        try:
            import osk_proxy as pth_osk_proxy
        except Exception:
            pth_osk_proxy = None
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._osk_bus = bus

            def _confirm_shown():
                self._osk_confirm_src = 0
                if not self._osk_dbus_visible:
                    return False
                if pth_osk_proxy is not None:
                    shown = pth_osk_proxy.read_osk_shown_state()
                    if shown is True:
                        self._apply_effective_osk_visible(True, reason="proxy")
                return False

            def on_props(_conn, _sender, _path, _iface, _sig, params):
                try:
                    iface_name, changed, _inv = params.unpack()
                    if iface_name == "sm.puri.OSK0" and "Visible" in changed:
                        dbus_vis = bool(changed["Visible"])
                        self._osk_dbus_visible = dbus_vis
                        if self._osk_confirm_src:
                            GLib.source_remove(self._osk_confirm_src)
                            self._osk_confirm_src = 0
                        if not dbus_vis:
                            self._apply_effective_osk_visible(False, reason="dbus")
                            return
                        shown = pth_osk_proxy.read_osk_shown_state() if pth_osk_proxy is not None else None
                        if shown is None:
                            self._apply_effective_osk_visible(True, reason="dbus")
                        elif shown:
                            self._apply_effective_osk_visible(True, reason="proxy")
                        else:
                            # Lehet, hogy a proxy épp WAIT_CFG -> HOLD_OPEN átmenetben van, vagy SUPPRESSED.
                            self._osk_confirm_src = GLib.timeout_add(90, _confirm_shown)
                except Exception as e:
                    pth_event_log.log_event("osk", "dbus_prop_err", "launcher", ok=False, err=str(e))

            self._osk_sub_id = bus.signal_subscribe(
                "sm.puri.OSK0",
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                "/sm/puri/OSK0",
                None,
                Gio.DBusSignalFlags.NONE,
                on_props,
            )
        except Exception as e:
            pth_event_log.log_event("osk", "dbus_watch_err", "launcher", ok=False, err=str(e))

    def open_switcher(self):
        """Megállt felhúzás élő kép nélkül: az Appváltó jön, ahogy a gombjára; ha nyitva van, marad."""
        if not self.app_switcher.is_visible():
            self._toggle_app_switcher()

    def _toggle_app_switcher(self):
        if getattr(self, "vol_popover", None) and self.vol_popover.visible:
            self.vol_popover.close()
        if getattr(self, "quick_settings", None) and self.quick_settings.is_visible():
            self.quick_settings.close()
        if self.home_panel_open():
            self.home_panel.close(immediate=True)      # az Appváltó képe már az appról készüljön
        self.apps_panel.close()
        if getattr(self, "tiles_mgr", None) and self.tiles_mgr.ctx_menu.visible:
            self.tiles_mgr.ctx_menu.hide()
        self.dock.hide_menu()
        if getattr(self, "app_switcher", None) is not None:
            if not self.app_switcher.is_visible() and getattr(self, "nav", None) is not None:
                self.nav.open_switcher_over_app()
            else:
                self.app_switcher.toggle()

    def _on_bar(self, name):
        """Koppintás a saját sávon (bar.py); None: az üres részén. Az appoké `app:kulcs`."""
        if name is not None and name.startswith("app:"):
            self.dock.tap(name[4:])
            return
        if self.dock.hide_menu() and name is None:
            return
        if name == "home":
            live = getattr(self, "live_home", None)
            if live is not None and live.state == "armed":
                # Az érintésolvasótól is jön (on_bar_tap), kész képpel: az induljon, ez csak akkor, ha az mégsem jött
                GLib.timeout_add(BAR_HOME_MS, lambda: (self.nav.go_home(reason="bar"), False)[1])
            else:
                self.nav.go_home(reason="bar")
        elif name == "back":
            threading.Thread(target=pth_nav.go_back, kwargs={"source": "bar"}, name="bar-back", daemon=True).start()
        elif name == "switcher":
            self._toggle_app_switcher()
        elif name == "status":
            self._open_quick_settings()
        elif name == "ha":
            if self.home_panel is not None:
                self.home_panel.toggle("bar")
        elif name == "apps":
            self.toggle_apps()
        elif self.home_panel_open():
            self.home_panel.tap_beside("bar")
        elif self.apps_panel.is_visible():
            self.apps_panel.close()
        elif getattr(self, "quick_settings", None) is not None and self.quick_settings.is_visible():
            self.quick_settings.close()

    def toggle_apps(self):
        """Az Összes app gombja a sávon és az appsorban: a panel nyílik vagy csukódik, az app a helyén marad."""
        self.apps_panel.toggle()

    def panels_blocked(self):
        """Nem nyílhat most panel (Otthon ablak, Összes app): nem látszik a sáv, vagy valami minden mást letilt."""
        fr, sf = getattr(self, "photo_frame", None), getattr(self, "settings_frame", None)
        wins = getattr(self, "_toplevel_monitor_wins", None) or ()
        return bool(self.asked() or self.nav.is_first_run() or (fr is not None and fr.is_open())
                    or pth_waybar_nav.frame_swallows_touch()
                    or (sf is not None and sf.clean_lock_on())
                    or any(w.get("fullscreen") and not w.get("minimized") for w in wins))

    def asked(self):
        """Mindent eltakaró kérdés van kint (ask_layer.py): a sáv helyére koppintás is neki szól."""
        droid = getattr(self, "_android_ask", None)
        return getattr(self, "ask_layer", None) is not None or getattr(droid, "win", None) is not None

    def _on_bar_layout(self):
        if self.home_panel is not None:
            self.home_panel.bar_moved()
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.apply_nav_align()
        if getattr(self, "dock", None) is not None:
            self.dock.on_layout_changed()
        self._schedule_layout_check("bar", 350)

    def _on_bar_strip(self, width, height, stride, data):
        fs = getattr(getattr(self, "android_splash", None), "fs_transition", None)
        if fs is not None:
            fs.set_dock(width, height, stride, data)

    def _run_action(self, action, text=None):
        """Egy művelet a nav.py-ból, amely itt, háttérszálon fut: külön parancs nélkül, megvárva."""
        done = threading.Event()

        def go():
            self.activate_action(action, GLib.Variant("s", str(text)) if text is not None else None)
            done.set()
            return False
        if threading.current_thread() is threading.main_thread():
            go()
        else:
            GLib.idle_add(go)
        return 0 if done.wait(3.0) else 1

    def home_panel_open(self):
        panel = getattr(self, "home_panel", None)
        return panel is not None and panel.is_visible()

    def close_for_home_panel(self):
        """Az Otthon ablak nyitása előtt minden más felugró felület eltűnik; a másik panel átúszva."""
        if getattr(self, "app_switcher", None) is not None and self.app_switcher.is_visible():
            self.app_switcher.close(immediate=True)
        if getattr(self, "quick_settings", None) is not None and self.quick_settings.is_visible():
            self.quick_settings.close()
        self.apps_panel.close()
        self._close_small_popups()

    def close_for_apps(self):
        """Ugyanez az Összes app nyitása előtt."""
        for name in ("app_switcher", "quick_settings", "home_panel"):
            obj = getattr(self, name, None)
            if obj is not None and obj.is_visible():
                obj.close()
        self._close_small_popups()

    def _close_small_popups(self, keep_live=False):
        self.dock.hide_menu()
        if self.tiles_mgr.ctx_menu.visible:
            self.tiles_mgr.ctx_menu.hide()
        if getattr(self, "vol_popover", None) and self.vol_popover.visible:
            self.vol_popover.close()
        if getattr(self, "live_home", None) is not None and not keep_live:
            self.live_home.abort()

    def app_in_front(self):
        """Igaz, ha egy app ablaka takarja a felületet, vagy épp indul egy."""
        splash = getattr(self, "android_splash", None)
        return (pth_toplevels.has_visible_app_window(self._toplevel_monitor_wins)
                or (splash is not None and splash.is_active()))

    def on_bar_tap(self, x, y, app_front=False):
        """Koppintás a sávon (720 egység magas képen), az érintésolvasótól. A tartalék sávnál az üres részén a nyitott Gyorsbeállításokat vagy az Otthon
        ablakot (előbb a részletablakát) zárja be, a gombok maguk zárják, a dolguk előtt; az Otthon gomb innen azonnal nyit és zár. `app_front`: app van elöl és semmi sem takar: a Kezdőlap gomb innen
        azonnal indul, a parancsa kb. 80 ms-mal később ér ide, és már nem csinál semmit."""
        self.dock.lifted()
        qs = getattr(self, "quick_settings", None)
        qs_open = qs is not None and qs.is_visible()
        apps_open = self.apps_panel.is_visible()
        if not qs_open and not apps_open and not app_front and self.home_panel is None:
            return
        h = self._current_monitor_size()[1]
        k = h / 720.0
        if y * k < h - pth_ds.dp(pth_design.SIZE["wb_height"]):
            return
        btn = self.bar.button_at(x * k)
        if self.bar.linked:             # minden mást a saját sáv maga mond (_on_bar)
            if app_front and not qs_open and btn == "home":
                self.nav.go_home(reason="bar_tap")
        elif btn == "ha":
            self.home_panel.toggle("tap")
        elif self.home_panel_open():
            if btn is None:
                self.home_panel.tap_beside("tap")
        elif qs_open and btn is None:
            qs.close()
        elif apps_open and btn is None:
            self.apps_panel.close()
        elif app_front and not qs_open and btn == "home":
            self.nav.go_home(reason="bar_tap")

    def _open_quick_settings(self):
        if self.home_panel_open():
            self.home_panel.close()
        if getattr(self, "app_switcher", None) and self.app_switcher.is_visible():
            self.app_switcher.close()
        if getattr(self, "vol_popover", None) and self.vol_popover.visible:
            self.vol_popover.close()
        if getattr(self, "tiles_mgr", None) and self.tiles_mgr.ctx_menu.visible:
            self.tiles_mgr.ctx_menu.hide()
        if getattr(self, "quick_settings", None) is not None:
            self.apps_panel.close()
            self.quick_settings.toggle()
        elif getattr(self, "vol_popover", None) is not None:
            self.vol_popover.toggle()

    def _start_toplevel_monitor(self):
        """0% CPU-s Wayland toplevel-figyelő: naplózza az ablakeseményeket és eteti a navigációt."""
        if self._wl_mon_cli is not None or not os.environ.get("WAYLAND_DISPLAY") or os.environ.get("PTH_TEST"):
            return
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=1.5)
        except OSError:
            cli.close_conn()
            if not self._wl_mon_retry:
                self._wl_mon_retry = GLib.timeout_add_seconds(3, lambda: (
                    setattr(self, "_wl_mon_retry", 0), self._start_toplevel_monitor(), False)[2])
            return
        self._wl_mon_cli = cli
        self._process_toplevel_snapshot(cli.snapshot(), initial=True)
        self._wl_mon_watch = GLib.io_add_watch(
            cli.sock.fileno(),
            GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
            self._on_wl_mon_event,
        )

    def _stop_toplevel_monitor(self):
        if self._wl_mon_retry:
            GLib.source_remove(self._wl_mon_retry)
            self._wl_mon_retry = 0
        if self._wl_mon_watch:
            GLib.source_remove(self._wl_mon_watch)
            self._wl_mon_watch = 0
        if self._wl_mon_cli is not None:
            self._wl_mon_cli.close_conn()
            self._wl_mon_cli = None

    def _on_wl_mon_event(self, _fd, cond):
        if self._wl_mon_cli is None:
            self._wl_mon_watch = 0
            return False
        changed = False
        if cond & GLib.IO_IN:
            try:
                changed = self._wl_mon_cli.pump_nonblocking()
            except OSError:
                self._wl_mon_cli.finished = True
        if (cond & (GLib.IO_HUP | GLib.IO_ERR)) or self._wl_mon_cli.finished:
            self._wl_mon_watch = 0
            self._wl_mon_cli.close_conn()
            self._wl_mon_cli = None
            if not self._wl_mon_retry:
                self._wl_mon_retry = GLib.timeout_add_seconds(3, lambda: (
                    setattr(self, "_wl_mon_retry", 0), self._start_toplevel_monitor(), False)[2])
            return False
        if changed:
            self._process_toplevel_snapshot(self._wl_mon_cli.snapshot(), initial=False)
        return True

    def _log_win_geom_async(self, app_id, reason):
        if not app_id or os.environ.get("PTH_TEST"):
            return

        def work():
            sz = pth_toplevels.query_toplevel_size(app_id=app_id, timeout=0.4)
            if sz:
                pth_event_log.log_event("win", "geom", "toplevels", app_id=app_id, w=sz[0], h=sz[1], reason=reason)

        threading.Thread(target=work, daemon=True).start()

    def _work_area(self):
        """(szélesség, az alsó sáv fölötti magasság, az ablakfejléc magassága) képpontban."""
        w, h = self._current_monitor_size()
        size = pth_design.SIZE
        return w, h - pth_ds.dp(size["wb_height"]), pth_ds.dp(size["wm_bar"])

    def _window_settled(self, ident, full):
        if self.live_home is not None:
            self.live_home.window_settled(ident, full)
        return False

    def _process_toplevel_snapshot(self, wins, initial=False):
        self._toplevel_monitor_wins = list(wins)
        cur = {w["id"]: w for w in wins if "id" in w}
        prev = self._wl_mon_prev
        if not initial:
            for wid, w in cur.items():
                aid = w.get("app_id") or ""
                if wid not in prev:
                    pth_event_log.log_event(
                        "win", "open", "toplevels", app_id=aid,
                        active=bool(w.get("active")), fs=bool(w.get("fullscreen")),
                    )
                    self._log_win_geom_async(aid, "open")
                else:
                    pw = prev[wid]
                    if bool(w.get("active")) != bool(pw.get("active")) and w.get("active"):
                        pth_event_log.log_event("win", "focus", "toplevels", app_id=aid)
                    if (
                        bool(w.get("minimized")) != bool(pw.get("minimized"))
                        or bool(w.get("fullscreen")) != bool(pw.get("fullscreen"))
                        or bool(w.get("maximized")) != bool(pw.get("maximized"))
                    ):
                        pth_event_log.log_event(
                            "win", "state", "toplevels", app_id=aid,
                            min=bool(w.get("minimized")), max=bool(w.get("maximized")),
                            fs=bool(w.get("fullscreen")),
                        )
                        if bool(w.get("fullscreen")) != bool(pw.get("fullscreen")):
                            self._log_win_geom_async(aid, "fullscreen")
            for wid, pw in prev.items():
                if wid not in cur:
                    aid_c = pw.get("app_id") or ""
                    pth_event_log.log_event("win", "close", "toplevels", app_id=aid_c)
                    # A4: bezáráskor azonnal töröljük az ablak azonosítós előnézetét is
                    still_same_aid = any(
                        str(cw.get("app_id") or "").strip().lower() == str(aid_c).strip().lower()
                        for cw in cur.values()
                    )
                    pth_window_thumbs.delete_window_thumbs(pw, also_plain=(not still_same_aid))
                    if (
                        pth_toplevels.is_android_app_id(aid_c)
                        and getattr(self, "android_splash", None) is not None
                        and self.android_splash.is_active()
                        and self.android_splash.sm.mode in ("fs_enter", "fs_exit")
                        and not any(
                            pth_toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")
                            for w in wins
                        )
                    ):
                        self.android_splash.cancel()
            if any(
                (wid not in prev)
                or (bool(w.get("fullscreen")) != bool(prev[wid].get("fullscreen")))
                for wid, w in cur.items()
            ) or any(wid not in cur for wid in prev):
                self._schedule_layout_check("toplevel_change", 180)
        self._wl_mon_prev = cur
        if self.small_windows is not None:
            self.small_windows.on_windows(wins)
        if self.live_home is not None:
            self.live_home.scenes.forget(wins)
        self.dock.tell_running()
        self._toplevels = [(str(w.get("app_id") or ""), str(w.get("title") or "")) for w in wins]
        if not self.dock.on or (getattr(self, "apps_page", None) is not None and self.apps_page._live):
            self.apply_running_states()
        self._labwc_reload_check()
        if self.home_board is not None:
            self.home_board.check()
        self._pace()
        if getattr(self, "announce", None) is not None:
            self.announce.sync_position()          # teljes képernyőn a felirat a kijelző aljáig ér
        if not initial and not os.environ.get("PTH_TEST"):
            try:
                rec = pth_window_pairs.reconcile_with_windows(wins)
                live = self.live_home
                if live is not None and len(rec["survivors"]) == 1 and not rec["dissolved"][0].get("minimized"):
                    live.scenes.alone(rec["survivors"][0], rec["dissolved"][0])
                elif rec["dissolved"] or rec["survivors"]:
                    dissolved_ids = tuple(str(p.get("id") or "") for p in rec["dissolved"] if p.get("id"))
                    dissolved_fg = any(not p.get("minimized") for p in rec["dissolved"])
                    def _handle_survivors(survs=tuple(rec["survivors"]), d_ids=dissolved_ids, focus_surv=dissolved_fg):
                        for did in d_ids:
                            pth_window_pairs.request_splitter_detach(wait_s=0.3, pair_id=did)
                        for sref in survs:
                            pth_toplevels.set_window_maximized(sref, on=True)
                            if focus_surv:
                                pth_toplevels.activate_window(sref)
                    threading.Thread(target=_handle_survivors, daemon=True).start()
                if rec["restore_from_fs"]:
                    for pr in rec["restore_from_fs"]:
                        pid = pr["id"]
                        threading.Thread(
                            target=lambda p_id=pid: pth_window_pairs.restore_pair(p_id, wait_ready=False),
                            daemon=True,
                        ).start()
            except Exception as e:
                pth_event_log.log_event("win", "pair_reconcile_err", "launcher", ok=False, err=str(e))
        if getattr(self, "nav", None) is not None:
            self.nav.on_windows_changed(wins)
        if getattr(self, "android_header", None) is not None:
            self.android_header.refresh(wins=wins)

    def show(self, name, push=True):
        if getattr(self, "nav", None) is not None:
            self.nav.show_page(name, push=push, reason="show")
            return
        self._show_raw(name, push=push)

    def _switch_page_underneath(self, name):
        """Néma oldalváltás a futó app / Appváltó alatt: nem emeli előre a launchert,
        nem zár be overlayt/Appváltót/indítóképet, nem animál és nem lop fókuszt."""
        if not hasattr(self, "stack"):
            return
        cur = self.stack.get_visible_child_name()
        if cur == name:
            return
        self.clear_press_state(self._shown_page())
        if name == "home":
            self.nav_stack.clear()
        prev_type = self.stack.get_transition_type()
        prev_dur = self.stack.get_transition_duration()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.set_transition_duration(0)
        if self.win:
            self.win.set_focus(None)
        self.stack.set_visible_child_name(name)
        self.stack.set_transition_type(prev_type)
        self.stack.set_transition_duration(prev_dur)
        self._pace()
        self.sync_nav_state(notify=False)
        if name == "home":
            self._maybe_refresh_weather()

    def _set_osk_visible_helper(self, on, panel=False):
        set_osk_visible(bool(on), panel=panel)

    def _show_raw(self, name, push=True):
        if getattr(self, "app_switcher", None) and self.app_switcher.is_visible():
            self.app_switcher.close(notify_nav=False, immediate=True)
        if getattr(self, "quick_settings", None) and self.quick_settings.is_visible():
            self.quick_settings.close(immediate=True)
        if self.home_panel_open():
            self.home_panel.close()
        self.apps_panel.close()
        if getattr(self, "vol_popover", None) and self.vol_popover.visible:
            self.vol_popover.close(immediate=True)
        if getattr(self, "tiles_mgr", None) and self.tiles_mgr.ctx_menu.visible:
            self.tiles_mgr.ctx_menu.hide()
        sf = getattr(self, "settings_frame", None)
        if sf is not None and name != "settings":
            cur_cat = sf.cats.get(getattr(sf, "current", None))
            cur_impl = cur_cat.get("impl") if cur_cat else None
            if cur_impl is not None and hasattr(cur_impl, "dismiss_modal"):
                cur_impl.dismiss_modal()
        cur = self.stack.get_visible_child_name()
        # oldalváltás: a régi oldalon ne maradjon lenyomott / kiemelt sor (visszalépéskor látszana)
        self.clear_press_state(self._shown_page())
        if name == "home":
            self.nav_stack.clear()
        elif push and cur and cur != name and cur not in ("clean", "ask", "first_run"):
            if not self.nav_stack or self.nav_stack[-1] != cur:
                self.nav_stack.append(cur)
        if cur in ("home", "settings", "first_run") and name != cur:
            set_osk_visible(False)
        # Irányhelyes, gyors oldalváltó animáció (Kezdőlap ↔ Beállítások)
        anim_on = bool((SETTINGS.get("display") or {}).get("animations", True))
        if anim_on:
            t_map = {
                "slide_left": Gtk.StackTransitionType.SLIDE_LEFT,
                "slide_right": Gtk.StackTransitionType.SLIDE_RIGHT,
                "crossfade": Gtk.StackTransitionType.CROSSFADE,
            }
            tk = pth_design.page_transition(cur, name)
            self.stack.set_transition_type(t_map.get(tk, Gtk.StackTransitionType.CROSSFADE))
            self.stack.set_transition_duration(pth_design.MOTION["page"])
        else:
            self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
            self.stack.set_transition_duration(0)
        # Kritikus: fókusz törlése a stack-váltás ELŐTT is, különben a GTK4 azonnal
        # az új lap első beviteli mezőjére dobhatja a fókuszt (és feljönne a billentyűzet)!
        if self.win:
            self.win.set_focus(None)
        self.stack.set_visible_child_name(name)
        self.sync_nav_state()
        self._pace()
        if self.win:
            self.win.set_focus(None)
        self.schedule_press_reset()
        if name == "home":
            self._schedule_layout_check("show_home", 120)
            self._maybe_refresh_weather()
            self._poll_late()
        elif name == "settings":
            self.settings_frame.on_show()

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

    def _shown_page(self):
        return self.stack.get_visible_child()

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
            return sum(1 for b in rows(self._shown_page()) if b.has_css_class("on"))

        steps = []
        if pages == ["tap"]:
            tap = {}

            def tap_mark():
                tap["rows"] = rows(self._shown_page())[:2]
                for b in tap["rows"]:
                    b.set_state_flags(self._PRESS_FLAGS, False)
                tap["rel"] = self._press_releases
                print(f"PRESS tap ready rows={len(tap['rows'])}", flush=True)
                # a külső (wlrctl) kattintás célja: a Szolgáltatások kategória első sora
                # (Bemondások) → a keret „bemondasok” aloldala
                target = self.settings_frame.impl("szolgaltatasok").row_spk.widget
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
                      f"stuck={stuck(self._shown_page())}", flush=True)
                svc = self.settings_frame.impl("szolgaltatasok")
                wait_for(lambda: svc.nav.current() == "bemondasok", after_open)

            def after_open():
                svc = self.settings_frame.impl("szolgaltatasok")
                print(f"PRESS tap page={svc.nav.current()}", flush=True)
                self.settings_frame.back(animate=False)
                GLib.timeout_add(800, lambda: (print(
                    f"PRESS page=settings step=tap stuck={stuck(self._shown_page())}",
                    flush=True), print("PRESS done", flush=True), False)[2])

            self.show("settings")
            self.settings_frame.select("szolgaltatasok", animate=False)
            GLib.timeout_add(500, lambda: (tap_mark(), wait_for(
                lambda: self._press_releases > tap["rel"], after_release), False)[2])
            return False
        for p in [x for x in pages if x != "tap"]:
            st = {}

            def mark(p=p, st=st):
                rs = rows(self._shown_page())[:2]
                st["rows"] = rs
                for b in rs:
                    b.set_state_flags(self._PRESS_FLAGS, False)
                st.setdefault("on", on_count())
                return len(rs)

            def report(step, p=p, st=st):
                n = stuck(self._shown_page())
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
                      (0, lambda: self.show("home")),
                      (400, lambda p=p: self.open_settings(p.split(":", 1)[1])
                       if p.startswith("settings:") else self.show(p)),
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
        if getattr(self, "nav", None) is not None:
            self.nav.open_settings(path, reason="open_settings")
            return
        self._show_raw("settings")
        self.settings_frame.open(path, animate=False)

    def _android_status(self, msg):
        """Android-művelet üzenete a Beállítások › Android fejlécébe."""
        fr = getattr(self, "settings_frame", None)
        if fr is not None and fr.impl("android") is not None:
            fr.impl("android").set_status(msg)

    def go_back(self, fallback="home"):
        """Visszalépés az előző oldalra a központi navigációs vezérlővel."""
        if getattr(self, "nav", None) is not None:
            self.nav.handle_launcher_back(reason="go_back")
            return
        cur = self.stack.get_visible_child_name()
        while self.nav_stack:
            target = self.nav_stack.pop()
            if target != cur:
                self._show_raw(target, push=False)
                return
        self._show_raw(fallback, push=False)

    # ---------- csempe indítási visszajelzés és fókusz ----------
    def _find_demo_tile_btn(self, target):
        tok = str(target or "").strip().lower()
        if not tok:
            return None
        if self.apps_panel.is_visible():
            vis = [it for it in self.apps_page._items if it["child"].get_visible()]
            if tok.isdigit() and int(tok) < len(vis):
                return vis[int(tok)]["btn"]
            for it in vis:
                tc = it.get("tile_cfg") or {}
                if tok in (
                    it["name"].lower(),
                    str(tc.get("id") or "").lower(),
                    str(tc.get("package") or "").lower(),
                    str(tc.get("desktop_id") or "").lower(),
                ):
                    return it["btn"]
        btns = getattr(self, "dock_buttons", [])
        if tok.isdigit() and int(tok) < len(btns):
            return btns[int(tok)]
        for b in btns:
            tc = getattr(b, "_tile_cfg", None) or {}
            if tok in (
                str(tc.get("name") or "").lower(),
                str(tc.get("id") or "").lower(),
                str(tc.get("package") or "").lower(),
                str(tc.get("desktop_id") or "").lower(),
            ):
                return b
        return btns[0] if btns else None

    def _apply_demo_tile_state(self, target, mode):
        b = self._find_demo_tile_btn(target)
        if b is None:
            return
        if mode == "launching":
            b.remove_css_class("launch-err")
            b.add_css_class("launching")
            pth_tiles.set_badge_state(getattr(b, "_badge", None), "launching")
        elif mode == "error":
            b.remove_css_class("launching")
            b.add_css_class("launch-err")
            pth_tiles.set_badge_state(getattr(b, "_badge", None), "error")

    def begin_tile_launch(self, btn, keep_until_ready=False, timeout_s=10):
        self.finish_tile_launch()
        if self.win:
            self.win.set_focus(None)
        err_tid = getattr(btn, "_launch_err_tid", 0)
        if err_tid:
            GLib.source_remove(err_tid)
            btn._launch_err_tid = 0
        btn.remove_css_class("launch-err")
        btn.add_css_class("launching")
        pth_tiles.set_badge_state(getattr(btn, "_badge", None), "launching")
        tid = GLib.timeout_add_seconds(timeout_s, lambda: (self.finish_tile_launch(btn), False)[1])
        self._active_launch = {
            "btn": btn,
            "tid": tid,
            "keep_until_ready": keep_until_ready,
        }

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
        if error_msg:
            b.add_css_class("launch-err")
            pth_tiles.set_badge_state(getattr(b, "_badge", None), "error")

            def clear_err():
                b._launch_err_tid = 0
                b.remove_css_class("launch-err")
                if not b.has_css_class("launching"):
                    pth_tiles.set_badge_state(getattr(b, "_badge", None), "idle")
                return False

            b._launch_err_tid = GLib.timeout_add_seconds(4, clear_err)
        else:
            pth_tiles.set_badge_state(getattr(b, "_badge", None), "idle")
        if self.win:
            self.win.set_focus(None)

    def _connect_surface_layout_signals(self):
        if self._surface_geom_connected or not self.win:
            return
        surf = self.win.get_surface()
        if surf is None:
            return
        self._surface_geom_connected = True
        surf.connect("notify::width", lambda *_: self._schedule_layout_check("surface_width", 320))
        surf.connect("notify::height", lambda *_: self._schedule_layout_check("surface_height", 320))
        surf.connect("enter-monitor", lambda *_: self._schedule_layout_check("enter_monitor", 160))
        disp = Gdk.Display.get_default()
        if disp is not None:
            mons = disp.get_monitors()
            if mons is not None:
                mons.connect("items-changed", lambda *_: self._schedule_layout_check("monitors_changed", 200))

    def _current_monitor_size(self):
        disp = Gdk.Display.get_default()
        surf = self.win.get_surface() if self.win else None
        if disp is not None and surf is not None:
            mon = disp.get_monitor_at_surface(surf)
            if mon is not None:
                g = mon.get_geometry()
                return int(g.width), int(g.height)
        if disp is not None:
            mons = disp.get_monitors()
            if mons is not None and mons.get_n_items():
                g = mons.get_item(0).get_geometry()
                return int(g.width), int(g.height)
        st = display_state()
        return int(st.get("width") or 0), int(st.get("height") or 0)

    def _measure_launcher_layout(self):
        page = self.stack.get_visible_child_name() if getattr(self, "stack", None) is not None else ""
        win_w = int(self.win.get_width() or 0) if self.win else 0
        win_h = int(self.win.get_height() or 0) if self.win else 0
        mon_w, mon_h = self._current_monitor_size()
        maximized = bool(self.win.is_maximized()) if self.win else False
        fullscreened = bool(self.win.is_fullscreen()) if self.win else False
        wb_cfg_h = configured_waybar_height()
        wb_procs = pth_display.find_waybar_processes()
        wb_running = bool(pth_bar_link.own_pid()) or any(own for _, own, _ in wb_procs)
        wb_zone = wb_cfg_h if (wb_running and not fullscreened) else 0
        dock_y = None
        dock_bottom = None
        if getattr(self, "dock_wrap", None) is not None and getattr(self, "home_page", None) is not None:
            ok_b, rect = self.dock_wrap.compute_bounds(self.home_page)
            if ok_b and rect.get_height() > 0:
                dock_y = round(float(rect.get_y()))
                dock_bottom = round(float(rect.get_y() + rect.get_height()))
        return {
            "page": page or "",
            "win_w": win_w,
            "win_h": win_h,
            "mon_w": mon_w,
            "mon_h": mon_h,
            "maximized": maximized,
            "fullscreened": fullscreened,
            "wb_cfg_h": wb_cfg_h,
            "wb_running": wb_running,
            "wb_zone": wb_zone,
            "dock_y": dock_y,
            "dock_bottom": dock_bottom,
        }

    def _schedule_layout_check(self, reason="", delay_ms=140):
        if not self.win:
            return
        if self._geom_check_src:
            GLib.source_remove(self._geom_check_src)
            self._geom_check_src = 0

        def _run():
            self._geom_check_src = 0
            self._check_launcher_layout(reason=reason, auto_fix=True)
            return False

        self._geom_check_src = GLib.timeout_add(max(10, int(delay_ms)), _run)

    def _queue_home_relayout(self):
        if getattr(self, "stack", None) is not None:
            self.stack.queue_resize()
        if getattr(self, "home_page", None) is not None:
            self.home_page.queue_resize()
        if getattr(self, "dock_wrap", None) is not None:
            self.dock_wrap.queue_resize()

    def _repair_home_geometry(self, m, res, trigger=""):
        if not self.win or os.environ.get("PTH_SIZE"):
            return
        now_m = time.monotonic()
        dec = evaluate_home_repair_limit(
            self._geom_repair_times,
            now_m,
            count=self._geom_repair_count,
            limit_logged=self._geom_repair_limit_logged,
        )
        self._geom_repair_times = dec["timestamps"]
        self._geom_repair_count = dec["count"]
        self._geom_repair_limit_logged = dec["limit_logged"]
        if not dec["allow"]:
            if dec["log_limit"]:
                pth_event_log.log_event(
                    "ui",
                    "dock_repair_limit",
                    "launcher",
                    ok=False,
                    count=dec["count"],
                    reason=res.get("reason", ""),
                    trigger=trigger,
                )
            return
        pth_event_log.log_event(
            "ui",
            "dock_repair",
            "launcher",
            count=dec["count"],
            reason=res.get("reason", ""),
            trigger=trigger,
            w=m["win_w"],
            h=m["win_h"],
            expected_h=int(res.get("expected_h") or 0),
        )
        exp_h = int(res.get("expected_h") or 0)
        if self.win.is_fullscreen():
            self.win.unfullscreen()
        if m["mon_w"] > 0 and exp_h > 0:
            self.win.set_default_size(m["mon_w"], exp_h)
        if not self.win.is_maximized():
            self.win.maximize()
        elif m["wb_running"] and exp_h > 0 and abs(m["win_h"] - exp_h) > 2:
            if self._geom_fix_src:
                GLib.source_remove(self._geom_fix_src)
                self._geom_fix_src = 0
            self.win.unmaximize()

            def _remax():
                self._geom_fix_src = 0
                if self.win:
                    self.win.maximize()
                    self._queue_home_relayout()
                    self._schedule_layout_check("post_repair", 220)
                return False

            self._geom_fix_src = GLib.timeout_add(60, _remax)
        self._queue_home_relayout()
        if not m["wb_running"]:
            self._schedule_layout_check("wait_waybar", 600)

    def _check_launcher_layout(self, reason="", auto_fix=True):
        if not self.win:
            return None
        m = self._measure_launcher_layout()
        custom_size = bool(os.environ.get("PTH_SIZE"))
        res = evaluate_home_dock_geometry(
            m["page"],
            m["win_w"],
            m["win_h"],
            m["mon_h"],
            m["wb_running"],
            m["wb_zone"],
            dock_bottom=m["dock_bottom"],
            wb_cfg_h=m["wb_cfg_h"],
            custom_size=custom_size,
        )
        gkey = (
            m["page"],
            m["win_w"],
            m["win_h"],
            m["mon_w"],
            m["mon_h"],
            m["maximized"],
            m["fullscreened"],
            m["wb_running"],
            m["wb_zone"],
            m["dock_y"],
            m["dock_bottom"],
            self._osk_visible,
        )
        if gkey != self._last_geom_key:
            self._last_geom_key = gkey
            pth_event_log.log_event(
                "ui",
                "launcher_geom",
                "launcher",
                page=m["page"],
                x=0,
                y=0,
                w=m["win_w"],
                h=m["win_h"],
                mon_w=m["mon_w"],
                mon_h=m["mon_h"],
                expected_h=res["expected_h"],
                max=m["maximized"],
                fs=m["fullscreened"],
                wb_vis=m["wb_running"],
                wb_zone=m["wb_zone"],
                osk_zone=0,
                osk_vis=self._osk_visible,
                dock_y=m["dock_y"],
                dock_bottom=m["dock_bottom"],
                reason=reason,
            )
        if res["overlap"] and pth_toplevels.has_visible_app_window(getattr(self, "_toplevel_monitor_wins", None)):
            # App mögött a Kezdőlap nem rajzol, ezért a mérete elavult: előkerüléskor úgyis újra mérünk
            self._overlap_since = None
            return res
        if res["overlap"] and m["win_w"] > 0 and m["win_h"] > 0 and not os.environ.get("PTH_TEST"):
            now_m = time.monotonic()
            # A5: tervezett frissítés utáni waybar-újraindítás alatt ne naplózzunk dock_overlap hibát,
            # de a lejárta után mindenképp ellenőrizzük újra, hogy valódi hiba se vesszen el.
            reload_rem = 0.0
            try:
                import post_update as pth_post_update
                reload_rem = pth_post_update.waybar_reload_remaining_s()
            except Exception:
                reload_rem = 0.0
            if reload_rem > 0.0:
                if (now_m - self._last_reload_defer_ts) >= 2.0:
                    self._last_reload_defer_ts = now_m
                    pth_event_log.log_event(
                        "ui",
                        "dock_wait_reload",
                        "launcher",
                        ok=True,
                        reason=res["reason"],
                        trigger=reason,
                        rem_s=round(reload_rem, 2),
                    )
                self._schedule_layout_check("post_reload", int(min(reload_rem + 0.5, 4.5) * 1000))
                return res
            okey = (
                res["reason"],
                m["win_h"],
                m["mon_h"],
                res["expected_h"],
                m["wb_running"],
                m["dock_bottom"],
            )
            # A javítás azonnal indul, de hibának csak az számít, ami utána is megmarad
            if self._overlap_since is None:
                self._overlap_since = now_m
            lasting = (now_m - self._overlap_since) >= DOCK_OVERLAP_CONFIRM_S
            if lasting and (okey != self._last_overlap_key or (now_m - self._last_overlap_ts) >= 2.0):
                self._last_overlap_key = okey
                self._last_overlap_ts = now_m
                pth_event_log.log_event(
                    "ui",
                    "dock_overlap",
                    "launcher",
                    ok=False,
                    reason=res["reason"],
                    trigger=reason,
                    page=m["page"],
                    w=m["win_w"],
                    h=m["win_h"],
                    mon_h=m["mon_h"],
                    expected_h=res["expected_h"],
                    max=m["maximized"],
                    fs=m["fullscreened"],
                    wb_vis=m["wb_running"],
                    wb_zone=m["wb_zone"],
                    osk_zone=0,
                    osk_vis=self._osk_visible,
                    dock_y=m["dock_y"],
                    dock_bottom=m["dock_bottom"],
                )
            if auto_fix:
                self._repair_home_geometry(m, res, trigger=reason)
            if not lasting and not self._geom_check_src:
                self._schedule_layout_check("confirm", int(DOCK_OVERLAP_CONFIRM_S * 1000) + 50)
        elif not res["overlap"]:
            self._last_overlap_key = None
            self._overlap_since = None
        return res

    def _on_win_active_changed(self, win, _pspec):
        active = win.is_active()
        win.set_focus(None)
        if active:
            self._schedule_layout_check("win_active", 120)
        if not active and getattr(self, "android_sleep", None) is not None:
            self.android_sleep.wake_if_needed()
        self._poll_running_apps()
        al = self._active_launch
        if not al:
            return
        if not active and not al.get("keep_until_ready"):
            self.finish_tile_launch()
        elif active and not al.get("keep_until_ready"):
            self.finish_tile_launch()

    # ---------- kezdőlap ----------
    def _build_home(self):
        dp = pth_ds.dp
        S = pth_design.SIZE
        ov = Gtk.Overlay(css_classes=["ds", "ds-home", "ds-home-intro", f"ds-{self.current_ds_theme()}"],
                         hexpand=True, vexpand=True)
        self.home_page = ov
        # Nagyított felületnél alacsony a hely: tömörebb kártyák és dokk (1,0× méretnél soha)
        self.home_tight = tight = pth_design.home_is_tight(*self._current_monitor_size(), UI_SCALE)
        if tight:
            ov.add_css_class("is-tight")
        GLib.timeout_add(450, lambda: (ov.remove_css_class("ds-home-intro"), False)[1])
        ov.set_child(self.backdrop.paper(resized=self._on_home_resize))
        board = self.home_board = self._build_board()
        if board is not None:
            ov.add_overlay(board.dim)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        ov.add_overlay(root)
        root.append(self._build_statusbar())

        mid = Gtk.Overlay(hexpand=True, vexpand=True)
        mid.set_child(board if board is not None else Gtk.Box(vexpand=True))
        # Az időjárás és az időzítő a következő körökben widget lesz. Addig az időjárásnak csak az adata frissül
        # (képkeret, hőmérséklet-oldal), az időzítő kártyája pedig akkor látszik, ha fut vagy riaszt.
        self.wx_card = None
        tm_card = self._build_timer()
        for cls in ("ds-home-appear", "is-stagger-1"):
            tm_card.add_css_class(cls)
        tm_card.set_visible(False)
        tm_card.set_halign(Gtk.Align.END)
        tm_card.set_valign(Gtk.Align.END)
        tm_card.set_margin_end(dp(S["home_pad_x"]))
        tm_card.set_margin_bottom(dp(8 if tight else 14))
        tm_card.set_size_request(dp(S["home_card_w"]), -1)
        mid.add_overlay(tm_card)
        root.append(mid)

        dock_wrap = self.dock_wrap = Gtk.Box(halign=Gtk.Align.CENTER, visible=not self.dock.on)
        self.apps_container = Gtk.Box()
        dock_wrap.append(self.apps_container)
        self.dock_buttons = []
        self._toplevels = []
        self._android_active_pkg = None
        self.rebuild_home_tiles()
        root.append(dock_wrap)
        if board is not None:
            ov.add_overlay(pth_widget_tray.Tray(board, dock_wrap).widget)
            ov.add_overlay(board.note)
        self.vol_popover = pth_volume_popover.VolumePopover(self, self.topbar.vol)
        ov.add_overlay(self.vol_popover.backdrop)
        return ov

    def _build_board(self):
        """A widgetek táblája; ha a modul hibás, a Kezdőlap nélküle is működik."""
        if pth_widget_board is None or pth_widget_tray is None:
            return None
        try:
            return pth_widget_board.Board(self, sys.modules[__name__])
        except Exception:
            log_exception(*sys.exc_info())
            return None

    def _sync_timer_card(self):
        """Az időzítő kártyája csak addig látszik, amíg fut vagy riaszt; rendezés közben sem takar."""
        board = self.home_board
        self.timer_card.widget.set_visible(
            bool(self.timer_end or self.alarm_on) and not (board is not None and board.arranging and not self.alarm_on))

    def _build_statusbar(self):
        """A felső sáv (topbar.py); itt csak az dől el, mit csinál egy koppintás."""
        self._radio_on, self._wired = {"wifi": None, "bt": None}, False      # None: még nem tudjuk
        self._radio_asked = set()           # amelyik rádióról épp most kérdezzük, be van-e kapcsolva
        self._vol_long_press_ts = 0.0

        def tap(name, action):
            def go():
                pth_event_log.log_event("ui", "tap", "launcher", btn=name, screen="home")
                action()
            return go

        bar = self.topbar = pth_topbar.TopBar(
            {"wifi": tap("wifi", lambda: self.open_settings("halozat/wifi")),
             "bt": tap("bt", lambda: self.open_settings("halozat/bluetooth")),
             "vol": self._on_vol_clicked,
             "android": lambda: self.open_settings("android"),
             "vnc": lambda: self.open_settings("szolgaltatasok/vnc"),
             "power": lambda: self.open_settings("rendszer"),
             "cpu": tap("cpu", lambda: self.open_settings("rendszer"))},
            visible=self._home_in_sight,
            animated=lambda: bool((SETTINGS.get("display") or {}).get("animations", True)),
            changed=self._topbar_changed, settled=self._topbar_settled)
        vol_lp = Gtk.GestureLongPress()
        vol_lp.connect("pressed", self._on_vol_long_press)
        bar.vol.add_controller(vol_lp)

        # Belső állapotcímkék a Beállítások sávjához és aloldalaihoz (nem látszanak a kezdőlapon)
        self.st_wifi = Gtk.Label(label="…")
        self.st_bt = Gtk.Label(label="Nincs csatlakoztatva")
        self.st_vol = Gtk.Label(label="…")

        self._android_init_poll_src = 0
        init_on = pth_android.is_initializing()
        bar.status("android", "Android készül…" if init_on else "")
        if init_on or pth_android.is_deleting():
            self._ensure_android_init_poll(True)

        self._paint_topbar()
        bar.set_cpu((SETTINGS.get("display") or {}).get("cpu_graph", False))
        return bar

    def _home_in_sight(self):
        """Látszik-e most a Kezdőlap a saját ablakán (nem app mögött, és nem egy réteg mutatja)."""
        board = self.home_board
        if not self.topbar.get_mapped() or self._home_hidden():
            return False
        return board is None or (board.alive and board.sight.layer is None)

    def _topbar_changed(self):
        """A sáv mozgás nélkül lett más: ha épp réteg mutatja a Kezdőlapot, az is kövesse."""
        board = self.home_board
        if board is not None and board.sight.layer is not None:
            board.touch(self.topbar)

    def _topbar_settled(self):
        """A hangerő nyitott kis ablaka a kapszulája alatt marad."""
        if getattr(self, "vol_popover", None) is not None and self.vol_popover.visible:
            self.vol_popover._position()

    # ---------- időjárás ----------
    def _build_weather_card(self):
        dp = pth_ds.dp
        card = pth_ds.GlassCard(css=["ds-glass-card"])
        self.wx_card = card
        self._wx_icons = []
        body = card.body
        body.set_spacing(dp(3))

        hdr = Gtk.Box(spacing=dp(8))
        self.wx_loc_lbl = pth_ds.label("Időjárás", ("ds-section", "ds-dim"),
                                       margin_top=0, margin_bottom=0, hexpand=True)
        self.wx_sun_lbl = pth_ds.label("", ("ds-wx-hr-time", "ds-dim"), ellipsize=False)
        hdr.append(self.wx_loc_lbl)
        hdr.append(self.wx_sun_lbl)
        body.append(hdr)

        cur = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER)
        self.wx_cur_icon = pth_ds.Icon("weather_partly", size_dp=32)
        self._wx_icons.append(self.wx_cur_icon)
        self.wx_cur_temp = pth_ds.label("", ("ds-wx-big",), ellipsize=False)
        cur_txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER,
                          hexpand=True)
        self.wx_cur_desc = pth_ds.label("", ("ds-row-title",), ellipsize=False)
        self.wx_cur_hilo = pth_ds.label("", ("ds-wx-hi", "ds-dim"), ellipsize=False)
        cur_txt.append(self.wx_cur_desc)
        cur_txt.append(self.wx_cur_hilo)
        cur.append(self.wx_cur_icon.widget)
        cur.append(self.wx_cur_temp)
        cur.append(cur_txt)
        body.append(cur)

        body.append(Gtk.Box(css_classes=["ds-wx-sep"]))
        self.wx_hr_box = Gtk.Box(spacing=dp(6), homogeneous=True)
        body.append(self.wx_hr_box)

        body.append(Gtk.Box(css_classes=["ds-wx-sep"]))
        self.wx_day_box = Gtk.Box(spacing=dp(6), homogeneous=True)
        body.append(self.wx_day_box)

        card.widget.set_visible(False)
        return card.widget

    def _wx_coords(self):
        loc = SETTINGS.get("location") or {}
        try:
            return (round(float(loc.get("lat", 47.4979)), 4),
                    round(float(loc.get("lon", 19.0402)), 4),
                    str(loc.get("name") or "Időjárás"))
        except (TypeError, ValueError):
            return (47.4979, 19.0402, "Budapest")

    def _init_weather(self):
        demo = os.environ.get("PTH_DEMO_WEATHER")
        if demo:
            n_dt = now()
            r_dt, s_dt = sun_events(n_dt.date())
            sr = hm(r_dt) if r_dt else ""
            ss = hm(s_dt) if s_dt else ""
            self._apply_weather(pth_weather.demo_weather(demo, now=n_dt, sunrise=sr, sunset=ss))
            return
        lat, lon, _name = self._wx_coords()
        self._wx_coord = (lat, lon)
        cached = pth_weather.load_cached(lat, lon, max_age=None, now=now().replace(tzinfo=None))
        if cached is not None:
            self._wx_fetched_at = float(cached.get("fetched_at") or 0.0)
            self._apply_weather(cached)
        if not os.environ.get("PTH_TEST") and not _PERF_BENCH:
            GLib.timeout_add(900, lambda: (self._maybe_refresh_weather(), self._maybe_localize_saved_location(), False)[2])

    def _maybe_localize_saved_location(self):
        if getattr(self, "_loc_checked", False) or os.environ.get("PTH_TEST") or _PERF_BENCH:
            return
        self._loc_checked = True
        loc = SETTINGS.get("location")
        if not isinstance(loc, dict) or loc.get("manual"):
            return
        name = str(loc.get("name") or "").strip()
        if not name or not name.isascii():
            return
        lat, lon = loc.get("lat"), loc.get("lon")

        def work():
            better = pth_locate.localize_city_hu(name, lat=lat, lon=lon)
            if not better or better == name:
                return

            def apply():
                cur = SETTINGS.get("location")
                if isinstance(cur, dict) and str(cur.get("name") or "").strip() == name and not cur.get("manual"):
                    cur["name"] = better
                    pth_settings.save(SETTINGS)
                    if getattr(self, "_wx_data", None) is not None:
                        self._apply_weather(self._wx_data)
                    fr = getattr(self, "settings_frame", None)
                    if fr is not None:
                        fr.refresh_rail()
                        pl = fr.impl("hely_ido")
                        if pl is not None and fr.current == "hely_ido":
                            pl.on_show()
                return False

            GLib.idle_add(apply)

        threading.Thread(target=work, daemon=True).start()

    def _maybe_refresh_weather(self):
        if os.environ.get("PTH_DEMO_WEATHER") or os.environ.get("PTH_TEST") or _PERF_BENCH:
            return True
        if self._wx_busy:
            return True
        lat, lon, _name = self._wx_coords()
        age = time.time() - self._wx_fetched_at
        if self._wx_coord == (lat, lon) and self._wx_data is not None and age < pth_weather.CACHE_TTL:
            return True
        self._wx_busy = True
        self._wx_coord = (lat, lon)

        def work():
            res = pth_weather.fetch_open_meteo(lat, lon, now=now().replace(tzinfo=None))
            def done():
                self._wx_busy = False
                if res is not None:
                    self._wx_fetched_at = time.time()
                    self._apply_weather(res)
                return False
            GLib.idle_add(done)

        threading.Thread(target=work, daemon=True).start()
        return True

    def _apply_weather(self, wx):
        dp = pth_ds.dp
        self._wx_data = wx
        if self.wx_card is None:
            return
        if wx is None:
            self.wx_card.widget.set_visible(False)
            return
        pal = pth_design.palette(self.current_ds_theme())
        cur = wx["current"]
        _lat, _lon, loc_name = self._wx_coords()

        self._wx_icons = [self.wx_cur_icon]
        self.wx_loc_lbl.set_label(loc_name or "Időjárás")
        # Egységes napkelte/napnyugta forrás a Hely és idő oldallal (sun_events)
        r_dt, s_dt = sun_events(now().date())
        sr = hm(r_dt) if r_dt else (wx.get("sunrise") or "")
        ss = hm(s_dt) if s_dt else (wx.get("sunset") or "")
        self.wx_sun_lbl.set_label(f"↑ {sr}   {ss} ↓" if (sr and ss) else "")

        self.wx_cur_icon.set_name(cur["icon"])
        self.wx_cur_icon.set_color(pal["fg"])
        self.wx_cur_temp.set_label(f"{cur['temp']}°")
        self.wx_cur_desc.set_label(cur["label"])
        hi, lo = wx.get("today_hi"), wx.get("today_lo")
        hilo = f"Nappal {hi}° / Éjjel {lo}°" if (hi is not None and lo is not None) else ""
        if cur.get("wind"):
            hilo = f"{hilo} · {cur['wind']} km/h" if hilo else f"Szél {cur['wind']} km/h"
        self.wx_cur_hilo.set_label(hilo)

        clear(self.wx_hr_box)
        for pt in wx.get("hourly", []):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2),
                          halign=Gtk.Align.CENTER)
            col.append(pth_ds.label(pt["time"], ("ds-wx-hr-time", "ds-dim"),
                                    xalign=0.5, ellipsize=False))
            ic = pth_ds.Icon(pt["icon"], size_dp=20)
            ic.set_color(pal["fg"])
            ic.widget.set_halign(Gtk.Align.CENTER)
            self._wx_icons.append(ic)
            col.append(ic.widget)
            col.append(pth_ds.label(f"{pt['temp']}°", ("ds-wx-hr-temp",),
                                    xalign=0.5, ellipsize=False))
            self.wx_hr_box.append(col)

        clear(self.wx_day_box)
        for d in wx.get("daily", []):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2),
                          halign=Gtk.Align.CENTER)
            col.append(pth_ds.label(d["name"], ("ds-wx-day-name",), xalign=0.5, ellipsize=False))
            row = Gtk.Box(spacing=dp(4), halign=Gtk.Align.CENTER)
            ic = pth_ds.Icon(d["icon"], size_dp=18)
            ic.set_color(pal["fg"])
            self._wx_icons.append(ic)
            row.append(ic.widget)
            row.append(pth_ds.label(f"{d['hi']}° / {d['lo']}°",
                                    ("ds-wx-day-val", "ds-dim"), ellipsize=False))
            col.append(row)
            self.wx_day_box.append(col)

        self.wx_card.widget.set_visible(True)

    # ---------- időzítő ----------
    def _build_timer(self):
        dp = pth_ds.dp
        card = pth_ds.GlassCard(css=["ds-glass-card"])
        self.timer_card = card
        self.tstack = Gtk.Stack(hexpand=True, valign=Gtk.Align.CENTER,
                                hhomogeneous=True, vhomogeneous=False,
                                transition_type=Gtk.StackTransitionType.CROSSFADE)

        run_ = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.t_title = pth_ds.label("", ("ds-section", "ds-coil"), margin_top=0, margin_bottom=dp(2))
        self.t_left = pth_ds.label("", ("ds-home-timer-num", "ds-coil"), ellipsize=False)
        row = Gtk.Box(spacing=dp(6), homogeneous=True, margin_top=dp(6))
        for txt, extra, cb in (("+1 perc", None, lambda: self._timer_add(60)),
                               ("+5 perc", None, lambda: self._timer_add(300)),
                               ("Leállítás", "is-danger", self._timer_stop)):
            css = ["ds-home-tact"] + ([extra] if extra else [])
            b = Gtk.Button(css_classes=css, height_request=dp(44), hexpand=True)
            b.set_child(pth_ds.label(txt, xalign=0.5, ellipsize=False))
            b.connect("clicked", lambda *_a, f=cb: f())
            row.append(b)
        self._timer_head(run_, self.t_title, self.t_left)
        run_.append(row)
        self.tstack.add_named(run_, "run")

        alarm = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.a_title = pth_ds.label("", ("ds-section",), margin_top=0, margin_bottom=dp(2))
        self._timer_head(alarm, self.a_title,
                         pth_ds.label("Lejárt.", ("ds-home-timer-num",), ellipsize=False))
        ok = Gtk.Button(css_classes=["ds-home-tact", "is-danger"],
                        height_request=dp(44), margin_top=dp(6))
        ok.set_child(pth_ds.label("Rendben", xalign=0.5, ellipsize=False))
        ok.connect("clicked", lambda *_: self._alarm_stop())
        alarm.append(ok)
        self.tstack.add_named(alarm, "alarm")
        card.body.append(self.tstack)
        return card.widget

    def _timer_head(self, box, title, num):
        """Cím és nagy szám egymás alatt; szűk kezdőlapon egymás mellett."""
        if not self.home_tight:
            box.append(title)
            box.append(num)
            return
        title.set_hexpand(True)
        row = Gtk.Box(spacing=pth_ds.dp(8))
        row.append(title)
        row.append(num)
        box.append(row)

    def timer_last(self):
        """A legutóbb indított idő másodpercben (a gyorspanel dobjai innen indulnak)."""
        return pth_countdown.saved_length(self.cfg.get("timer_last"))

    def _timer_start(self, seconds):
        self.cfg["timer_last"] = int(seconds)
        self.countdown.start(seconds)
        self._timer_show()
        self.tstack.set_visible_child_name("run")
        self._timer_persist()
        self._tick()
        self._pace()

    def _timer_add(self, seconds):
        if self.timer_end:
            self.countdown.add(seconds)
            self._timer_show()
            self._timer_persist()
            self._tick()

    def _timer_show(self):
        """A futó időzítő vége és felirata a mostani óra szerint."""
        self.timer_end = datetime.datetime.fromtimestamp(self.countdown.end).astimezone()
        self.timer_ready = hm(self.timer_end)
        self.t_title.set_label(f"Időzítő, {pth_countdown.length_text(self.countdown.seconds)}, kész {self.timer_ready}")

    def _timer_stop(self):
        self.countdown.stop()
        self.timer_end = None
        self._last_tleft = None
        self._timer_persist()
        self._sync_timer_card()
        self._timer_tell()

    def _timer_tell(self):
        """A gyorspanel csempéje és Időzítő lapja ugyanazt mutatja, mint a kártya."""
        if getattr(self, "quick_settings", None) is not None:
            self.quick_settings.on_timer()

    def _timer_persist(self):
        """A futó időzítő a state.json-ba kerül, hogy a launcher újraindulása (pl. app-frissítés után) ne törölje."""
        if self.timer_end:
            self.cfg["timer"] = self.countdown.state()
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
        if not self.countdown.restore(t):
            self.cfg.pop("timer", None)
            save_json(STATE_PATH, self.cfg)
            return
        if self.countdown.left() <= 0:
            # Az újraindulás alatt járt le: most szóljon
            self._alarm_start()
            return
        self._timer_show()
        self.tstack.set_visible_child_name("run")

    def _alarm_start(self):
        if getattr(self, "photo_frame", None) is not None:
            self.photo_frame.close("alarm")
        if self.home_panel_open():
            self.home_panel.close(immediate=True)
        self.countdown.stop()
        self.timer_end = None
        self._timer_persist()
        self.alarm_on = True
        self.sync_nav_state(notify=False)
        self.a_title.set_label(f"Időzítő, {pth_countdown.length_text(self.countdown.seconds)}")
        self.tstack.set_visible_child_name("alarm")
        if self.home_board is not None:
            self.home_board.close_window(animate=False)
            self.home_board.finish()
        self._sync_timer_card()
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
            self.alarm_proc = subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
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
            self.backdrop.set_alarm(False)
        else:
            self.win.add_css_class("alarm")
            self.backdrop.set_alarm(True)
        self._paint_topbar()
        return True

    def _alarm_timeout(self):
        self.alarm_end_src = 0
        self._alarm_stop()
        return False

    def _alarm_stop(self):
        self.alarm_on = False
        self.sync_nav_state(notify=False)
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
        self.backdrop.set_alarm(False)
        self._paint_topbar()
        self._sync_timer_card()

    # ---------- óra ----------
    # A Kezdőlap lekérdezései: (hány másodpercenként, melyik, mikor volt utoljára, ennyi idő után elavult)
    POLLS = ((10, "_poll_status", "_last_status_poll", 8.0), (5, "_poll_power", "_last_power_poll", 4.5),
             (5, "_poll_vnc", "_last_vnc_poll", 4.5))

    def _poll_late(self):
        """Ami közben elavult, az most frissül."""
        t = time.monotonic()
        for _every, name, last, old in self.POLLS:
            if t - getattr(self, last) >= old:
                GLib.idle_add(self._poll_now, name)
        return False

    def _poll_now(self, name):
        getattr(self, name)(force=True)
        return False

    def _on_network_changed(self, *_):
        if self._polls is not None and "_poll_status" not in self._polls:
            self._poll_status(force=True)

    def _pace(self, start=False):
        """A másodperces óra és a lekérdezések csak addig járnak, amíg van, aki lássa: app mögött semmi nem ébreszti
        a processzort. Minden ablakváltás, a tábla feléledése, az időzítő és a képkeret indulása ide fut be."""
        if self._polls is None and not start:
            return                          # a felület még épül
        covered = self._home_hidden()
        polls, before = self._polls or {}, len(self._polls or ())
        for every, name, _last, _old in self.POLLS:
            # a kézi ventilátorfokozat hőfokőre (_poll_power) takarásban is kell
            if name == "_poll_status":
                ev = getattr(self, "_status_event_driven", None)
                need = not covered and not (ev() if callable(ev) else False)
            else:
                need = not covered or (name == "_poll_power" and (
                    fan_is_manual(self.cfg) or self._fan_busy or self._fan_queued is not None
                ))
            if need and name not in polls:
                polls[name] = GLib.timeout_add_seconds(every, getattr(self, name))
            elif not need and name in polls:
                GLib.source_remove(polls.pop(name))
        self._polls = polls
        bar = getattr(self, "topbar", None)
        st = getattr(self, "stack", None)
        hidden = covered or (st is not None and st.get_visible_child_name() != "home")
        if len(polls) > before and not start:
            GLib.timeout_add(POLL_AFTER_MS, self._poll_late)       # az előkerülés mozgása után
        if not self._tick_src and self._tick_needed():
            self._tick_src = GLib.timeout_add_seconds(1, self._beat)
            self._tick()
        if bar is not None:
            if hasattr(bar, "set_cpu_driver"):
                bar.set_cpu_driver(bool(self._tick_src), hidden=hidden)
            if not hidden:
                bar.wake()
            elif bar.moving:
                bar.settle()                    # takarásban nem jön több képkocka

    def _framed(self):
        return self.photo_frame is not None and self.photo_frame.is_open()

    def _home_hidden(self):
        """App vagy a képkeret takarja a Kezdőlapot."""
        return self._framed() or (self.home_board is not None and self.home_board.covered())

    def _tick_needed(self):
        return bool(not self._home_hidden() or self._framed() or self.timer_end or self.alarm_on or self.home_board.alive)

    def _beat(self):
        self._tick()
        bar = getattr(self, "topbar", None)
        if bar is not None:
            bar.cpu_step()
        self._pace()
        if self._tick_needed():
            return True
        self._tick_src = 0
        if bar is not None:
            bar.set_cpu_driver(False, hidden=self._home_hidden() or self.stack.get_visible_child_name() != "home")
        return False

    def _tick(self):
        n = now()
        # A képkeret órája és dátuma innen jön
        self._last_clock = n.strftime("%H:%M")
        self._last_date = f"{HONAPOK[n.month - 1]} {n.day}., {NAPOK[n.weekday()]}"
        if self.home_board is not None:
            self.home_board.tick(n)
        self.backdrop.tick(n)
        if self.timer_end:
            if self.countdown.sync():                   # átállították az órát
                self._timer_show()
                self._timer_persist()
            left = self.countdown.left()
            if self.countdown.forgotten():
                self._last_tleft = None
                self._timer_stop()
            elif left <= 0:
                self._last_tleft = None
                self._alarm_start()
            else:
                tl = pth_countdown.clock_text(left)
                if tl != self._last_tleft:
                    self._last_tleft = tl
                    self.t_left.set_label(tl)
                    self._timer_tell()
        else:
            self._last_tleft = None
        self._sync_timer_card()
        if getattr(self, "live_home", None) is not None:
            self.live_home.tick()
        if getattr(self, "photo_frame", None) is not None:
            self.photo_frame.tick()
        return True

    # ---------- állapot ----------
    @staticmethod
    def _android_installed():
        return pth_android.is_installed()

    def _bar_status_live(self):
        bar = getattr(self, "bar", None)
        return bool(bar is not None and bar.linked and bar.has_status and not os.environ.get("PTH_TEST"))

    def _status_event_driven(self):
        """Igaz, ha a WiFi, a Bluetooth, a hangerő és az ablakok is élő jelzésekből jönnek (nincs 10 mp-es poll)."""
        if not self._bar_status_live():
            return False
        st = getattr(self, "_bar_status", None) or {}
        dock = getattr(self, "dock", None)
        return bool(
            st.get("nm_up") and st.get("bt_up")
            and getattr(self, "audio_monitor", None) is not None
            and getattr(self, "volume", None) is not None
            and dock is not None and dock.on
        )

    def _on_bar_status(self, st):
        """Az alsó sáv rendszer D-Bus figyelőjének (NM + BlueZ) állapotjelzése — egyetlen közös forrás."""
        if os.environ.get("PTH_TEST") or not isinstance(st, dict):
            return
        self._bar_status = dict(st)
        qs = getattr(self, "quick_settings", None)
        qs_dirty = False
        if st.get("nm_up"):
            self._wired = bool(st.get("wired"))
            self.net.wired = self._wired
            if not self.net.wifi.turning:
                w_on = st.get("wifi_on")
                ssid = st.get("wifi_ssid")
                sig = int(st.get("wifi_signal") or 0)
                conn = bool(st.get("wifi_connecting"))
                if w_on is not None:
                    self._radio_on["wifi"] = bool(w_on)
                    self._radio_asked.discard("wifi")
                    self.net.radio_seen("wifi", bool(w_on))
                    if qs is not None:
                        qs.wifi_enabled = bool(w_on)
                        qs_dirty = True
                if conn:
                    self.set_wifi_state(ssid, sig, from_bus=True, connecting=True)
                else:
                    self.set_wifi_state(ssid, sig, from_bus=True)
                self.net.wifi_seen(ssid, sig)
        if st.get("bt_up"):
            if not self.net.bt.turning:
                b_on = st.get("bt_on")
                names = list(st.get("bt_names") or ())
                if b_on is not None:
                    self._radio_on["bt"] = bool(b_on)
                    self._radio_asked.discard("bt")
                    self.net.radio_seen("bt", bool(b_on))
                    if qs is not None:
                        qs.bt_powered = bool(b_on)
                        qs_dirty = True
                self.set_bt_state(names, from_bus=True)
                self.net.bt_seen(names)
        if qs_dirty and qs is not None and qs.is_visible():
            qs._sync_ui(update_sliders=False)
        if hasattr(self, "_pace"):
            self._pace()

    def _on_bar_status_down(self):
        """A sáv megszakadt vagy tartalék módba váltott: egyszeri lekérdezés és tartalék figyelés."""
        self._bar_status = {}
        if hasattr(self, "_pace"):
            self._pace()
        self._poll_status(force=True)

    def _poll_status(self, force=False):
        cur_p = self.stack.get_visible_child_name()
        if not force and cur_p not in ("home", "settings"):
            return True
        self._last_status_poll = time.monotonic()
        bus_live = self._bar_status_live()
        bus_st = getattr(self, "_bar_status", None) or {}

        if not (bus_live and bus_st.get("nm_up")):
            def wifi_done(_rc, out, _err):
                if self.net.wifi.turning:
                    return
                now_on = pth_netops.active_wifi(pth_netops.parse_wifi_list(out))
                self.set_wifi_state(*now_on)
                self.net.wifi_seen(*now_on)
            run_async(["nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID",
                       "dev", "wifi", "list", "--rescan", "no"], wifi_done)

        if not (bus_live and bus_st.get("bt_up")):
            def bt_done(_rc, out, _err):
                if self.net.bt.turning:
                    return
                names = [ln.split(" ", 2)[2] for ln in out.splitlines()
                         if ln.startswith("Device ") and len(ln.split(" ", 2)) == 3]
                if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_BT") is not None:
                    dbt = os.environ["PTH_DEMO_BT"].strip()
                    names = [dbt] if dbt and dbt not in ("0", "off", "none") else []
                self.set_bt_state(names)
                self.net.bt_seen(names)
            run_async(["bluetoothctl", "devices", "Connected"], bt_done, 10)

        if (self.volume is None or not getattr(self, "audio_monitor", None)
                or (getattr(self, "vol_popover", None) is not None and self.vol_popover.visible)):
            self._vol_read()

        self._poll_running_apps()
        return True

    def dock_changed(self):
        """Az appsoron valami mozgás nélkül lett más: ha épp réteg mutatja a Kezdőlapot, az is kövesse."""
        if self.home_board is not None:
            self.home_board.touch(self.dock_wrap)

    def _on_android_running_changed(self):
        """A futó Android-appok listája megváltozott (bezárás, megnyitás, sikertelen bezárás visszaállítása)."""
        if threading.current_thread() is threading.main_thread():
            self._sync_android_running_ui()
        else:
            GLib.idle_add(self._sync_android_running_ui)

    def _sync_android_running_ui(self):
        apkg, open_pkgs = pth_android.read_running_state()
        self._android_active_pkg = apkg or None
        self._android_open_pkgs = open_pkgs
        if isinstance(self._toplevel_monitor_wins, list):
            self._toplevels = [(str(w.get("app_id") or ""), str(w.get("title") or "")) for w in self._toplevel_monitor_wins]
        if getattr(self, "dock", None) is not None:
            self.dock.tell_running()
        self.apply_running_states()
        if getattr(self, "app_switcher", None) is not None and self.app_switcher.is_visible():
            self.app_switcher.on_android_state_changed(open_pkgs)
        return False

    def apply_running_states(self, animate=True):
        raw_toplevels = getattr(self, "_toplevels", ())
        apkg, open_pkgs = pth_android.read_running_state()
        self._android_active_pkg = apkg or None
        self._android_open_pkgs = open_pkgs
        toplevels = pth_running_apps.filter_android_toplevels(raw_toplevels, open_pkgs)
        demo = pth_running_apps.demo_running_tokens()
        animate = animate and bool((SETTINGS.get("display") or {}).get("animations", True))
        buttons = getattr(self, "dock_buttons", ())
        best = pth_running_apps.best_ranks([getattr(b, "_tile_cfg", None) for b in buttons], SETTINGS, toplevels, apkg)
        for b in buttons:
            on = pth_running_apps.is_tile_running(
                getattr(b, "_tile_cfg", None), SETTINGS, toplevels,
                android_active_pkg=apkg, demo_tokens=demo, best=best,
            )
            b._stand.mark(on, animate)
        if getattr(self, "apps_page", None) is not None:
            self.apps_page.update_running_states(
                toplevels, android_active_pkg=apkg, demo_tokens=demo, animate=animate)

    def _poll_running_apps(self):
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_RUNNING"):
            self.apply_running_states()
            return

        if self.dock.on and isinstance(self._toplevel_monitor_wins, list):       # az ablakfigyelő már megmondta a sávnak
            if self.apps_page._live:
                self.apps_page._sync_running()
            return

        def done(rc, out, _err):
            self._toplevels = pth_running_apps.parse_toplevels(out) if rc == 0 else []
            apkg, open_pkgs = pth_android.read_running_state()
            self._android_active_pkg = apkg or None
            self._android_open_pkgs = open_pkgs
            self.apply_running_states()

        run_async(["wlrctl", "toplevel", "list"], done, 2)

    HOME_POWER_POLL_S = 60.0

    def _poll_power(self, force=False):
        cur_p = self.stack.get_visible_child_name()
        temp = read_int("/sys/class/thermal/thermal_zone0/temp")
        if not fan_is_manual(self.cfg):
            self._fan_auto_fails = 0
            self._fan_auto_retry_at = 0.0
        elif (
            temp and temp / 1000 >= FAN_SAFE_TEMP
            and time.monotonic() >= self._fan_auto_retry_at
            and self._fan_cur != "auto"
            and not (self._fan_queued and self._fan_queued[0] == "auto")
        ):
            self._fan_set("auto", f"{temp / 1000:.0f} °C – a ventilátor "
                                  "visszaállt automatikusra", safety=True)
        if not force and cur_p not in ("home", "settings"):
            return True
        now_m = time.monotonic()
        if (
            not force
            and cur_p == "home"
            and not getattr(self, "_power_low", False)
            and self._last_power_poll > 0.0
            and (now_m - self._last_power_poll) < self.HOME_POWER_POLL_S
        ):
            return True
        self._last_power_poll = now_m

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
                    try:
                        thr = int(line.split("=", 1)[1], 16)
                    except ValueError:
                        pass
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
            if volt is None and thr is None:
                return
            firmware = bool((thr or 0) & 0x1)
            self._power_low = firmware or (volt is not None and volt < LOW_VOLT)      # alacsonynál 5 mp-enként mérünk
            text = "Alacsony táp" + (f" ({num(volt, 2)} V)" if volt is not None else "")
            shown = self._low_power.feed(self._power_low, firmware, time.monotonic())
            self.topbar.status("power", text if shown else "", mode="warn", short="Alacsony táp")
            if volt is None:
                return
            self.power_info = (volt, thr)
            # a látható kategóriát a keret 5 mp-es ütemezője frissíti; itt csak a sáv
            if self.stack.get_visible_child_name() == "settings":
                self.settings_frame.refresh_rail()
        if self._vcg_prefix == VCG_ROOT:
            run_async(["sudo", "-n", ROOT_HELPER, "vcgencmd", "poll"], done, 10)
            return True
        if self._vcg_prefix:
            vcmd = (f"V='{self._vcg_prefix}'; $V pmic_read_adc EXT5V_V; $V get_throttled; "
                    "$V measure_clock arm | sed s/^/arm_/; $V measure_clock v3d | sed s/^/v3d_/")
        else:
            # A /dev/vcio sokszor csak rootnak írható: akkor a root segéd fix, csak olvasó
            # vcgencmd lekérdezései egyetlen kötegelt hívásban (a nyers vcgencmd nincs a sudoersben)
            vcmd = (f"V=vcgencmd; $V get_throttled >/dev/null 2>&1 || V='{VCG_ROOT}'; "
                    'echo "PTH_VCG=$V"; '
                    'if [ "$V" = "vcgencmd" ]; then '
                    "$V pmic_read_adc EXT5V_V; $V get_throttled; "
                    "$V measure_clock arm | sed s/^/arm_/; $V get_config arm_freq; "
                    "$V measure_clock v3d | sed s/^/v3d_/; $V get_config v3d_freq; "
                    "else $V poll_init; fi")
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

    def _ensure_android_init_poll(self, active):
        cur = getattr(self, "_android_init_poll_src", 0)
        if active and not cur:
            self._android_init_poll_src = GLib.timeout_add(2000, self._on_android_init_poll)
        elif not active and cur:
            GLib.source_remove(cur)
            self._android_init_poll_src = 0

    def _on_android_init_poll(self):
        init_on = pth_android.is_initializing() or pth_android.is_deleting()
        self.update_vnc_indicator(None)
        if not init_on:
            self._android_init_poll_src = 0
            return False
        return True

    def launch_android_store(self, pkg, title=None, btn=None):
        """Megnyitja a Play Áruház adott app-oldalát (hiányzó Android-csempe koppintására)."""
        if btn is not None and hasattr(self, "begin_tile_launch"):
            self.begin_tile_launch(btn, keep_until_ready=True, timeout_s=95)

        def work():
            ok, msg = pth_android.open_play_store_page(pkg)
            if btn is not None and hasattr(self, "finish_tile_launch"):
                GLib.idle_add(self.finish_tile_launch, btn, None if ok else msg)
            if ok and getattr(self, "android_header", None) is not None:
                GLib.idle_add(self.android_header.refresh)

        threading.Thread(target=work, daemon=True).start()

    def update_vnc_indicator(self, clients):
        init_on = pth_android.is_initializing() or pth_android.is_deleting()
        text = ""
        if init_on:
            try:
                import android_setup as _as
                text = _as.format_short_pill(pth_android.init_status_info())
            except Exception:  # noqa: BLE001
                text = ""
            text = text or "Android készül…"
        was_on = self.topbar.android.there.b > 0.0
        self.topbar.status("android", text)
        if (was_on or init_on) and getattr(self, "tiles_mgr", None) is not None:
            if hasattr(self.tiles_mgr, "refresh_android_tile_states"):
                self.tiles_mgr.refresh_android_tile_states()
        self._ensure_android_init_poll(init_on)
        if clients is not None:
            self.topbar.status("vnc", "" if clients <= 0 else "VNC aktív" if clients == 1 else f"VNC ({clients})")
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
    def _on_vol_long_press(self, *_a):
        self._vol_long_press_ts = time.monotonic()
        if getattr(self, "vol_popover", None) is not None:
            self.vol_popover.close()
        self.open_settings("hang")

    def _on_vol_clicked(self, *_a):
        if time.monotonic() - getattr(self, "_vol_long_press_ts", 0.0) < 0.8:
            return
        if getattr(self, "vol_popover", None) is not None:
            self.vol_popover.toggle()

    def _on_audio_event(self):
        self._vol_read()
        if getattr(self, "photo_frame", None) is not None:
            self.photo_frame.on_audio_event()
        if getattr(self, "vol_popover", None) is not None and self.vol_popover.visible:
            self.vol_popover._refresh_output()
        if getattr(self, "quick_settings", None) is not None and self.quick_settings.is_visible():
            self.quick_settings.on_audio_event()
        if self.stack.get_visible_child_name() == "settings":
            self.settings_frame.refresh_rail()
            snd = self.settings_frame.impl("hang")
            if snd is not None and self.settings_frame.current == "hang":
                snd.on_show()
        return False

    def apply_volume_ui(self, vol, muted, from_popover=False, from_sound=False):
        """Élő hangerő- és némítás-frissítés a felső sávra, gyorspanelre és Hang oldalra."""
        prev_v, prev_m = self.volume, self.muted
        if vol is not None:
            self.volume = pth_volume_popover.clamp_volume(vol)
        self.muted = bool(muted)
        self.bar.tell(mute=self.muted)
        if not getattr(self, "_vol_seen", False):
            if self.volume is not None:
                self._vol_seen = True
                if hasattr(self, "_pace"):
                    self._pace()
        elif (not from_popover) and (self.volume != prev_v or self.muted != prev_m):
            txt = "Hangerő: Néma" if self.muted else f"Hangerő: {self.volume}%"
            v_now = self.volume if self.volume is not None else 50
            self.show_toast(txt, pth_volume_popover.volume_icon_name(v_now, self.muted))
        if hasattr(self, "st_vol"):
            if self.volume is None:
                self.st_vol.set_label("…")
            else:
                self.st_vol.set_label("Néma" if self.muted else f"{self.volume}%")
        if getattr(self, "topbar", None) is not None:
            v = self.volume if self.volume is not None else 50
            self.topbar.volume(self.volume, self.muted, pth_volume_popover.volume_icon_name(v, self.muted))
        if not from_popover and getattr(self, "vol_popover", None) is not None:
            self.vol_popover.on_volume()
        if not from_popover and getattr(self, "quick_settings", None) is not None:
            self.quick_settings.on_volume()
        if not from_sound and self.stack.get_visible_child_name() == "settings":
            self.settings_frame.refresh_rail()
            snd = self.settings_frame.impl("hang")
            if snd is not None and self.settings_frame.current == "hang":
                snd.on_volume()

    def _vol_read(self, retry=True):
        if getattr(self, "_vol_retry_src", 0):
            GLib.source_remove(self._vol_retry_src)
            self._vol_retry_src = 0

        def done(_rc, out, _err):
            vol, muted = pth_volume_popover.parse_wpctl_volume(out)
            if vol is None:
                if os.environ.get("PTH_TEST") and (
                        os.environ.get("PTH_DEMO_VOL") or os.environ.get("PTH_DEMO_MUTED") is not None):
                    vol = 50
                else:
                    # pl. épp váltó hangkimenet: a legutóbbi ismert érték marad kint, és egyszer újraolvassuk
                    if self.volume is None:
                        self.st_vol.set_label("…")
                    if retry and not getattr(self, "_vol_retry_src", 0):
                        self._vol_retry_src = GLib.timeout_add(
                            500, lambda: (setattr(self, "_vol_retry_src", 0), self._vol_read(retry=False), False)[2])
                    return
            if os.environ.get("PTH_TEST"):
                if os.environ.get("PTH_DEMO_VOL") and os.environ["PTH_DEMO_VOL"].isdigit():
                    vol = pth_volume_popover.clamp_volume(os.environ["PTH_DEMO_VOL"])
                if os.environ.get("PTH_DEMO_MUTED") is not None:
                    muted = os.environ["PTH_DEMO_MUTED"].strip().lower() in ("1", "true", "yes", "on")
            self.apply_volume_ui(vol, muted)
        run_async(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], done)

    # ---------- közös oldalváz ----------
    def _fan_show(self):
        """A ventilátor állapota a Rendszer kategóriában (ha már felépült)."""
        sysc = self.settings_frame.impl("rendszer")
        if sysc is not None:
            sysc.fan_show()

    # --- kijelző felbontás-próba oldal ---
    def _build_ask(self):
        self.ask_modal = pth_ds.Modal(
            width_dp=480,
            embedded=True,
            actions_orientation=Gtk.Orientation.HORIZONTAL,
        )
        self.ask_modal.set_header("Megtartod az új felbontást?", "", center=True)
        self.ask_sub = self.ask_modal.sub_lbl
        self.ask_count = pth_ds.label("", ("ds-modal-count",), xalign=0.5, ellipsize=False)
        self.ask_modal.body.append(self.ask_count)
        self.ask_modal.body.set_visible(True)
        self.ask_modal.add_button("Megtartom", lambda: self._ask_answer(True), kind="primary")
        self.ask_modal.add_button("Vissza", lambda: self._ask_answer(False), kind="secondary")
        note = pth_ds.label(
            "Nyitott Chromium ablakok: zárd be és nyisd meg újra őket, hogy az új méretet kapják.",
            ("ds-modal-note",), xalign=0.5, wrap=True, margin_top=pth_ds.dp(6),
        )
        note.set_justify(Gtk.Justification.CENTER)
        self.ask_modal.panel.append(note)

        ov = Gtk.Overlay(hexpand=True, vexpand=True)
        ov.set_child(self.backdrop.paper(soft=True))
        ov.add_overlay(self.ask_modal.backdrop)
        self.ask_src = 0
        self.ask_trial = None
        self.ask_page = ov
        self.ask_layer = None
        return ov

    def _ask_present(self):
        """A kérdés kitétele minden app fölé; rétegtámogatás nélkül a régi, ablakon belüli oldal."""
        layer = pth_ask_layer.AskLayer(self, self.current_ds_theme())
        self.stack.remove(self.ask_page)
        if layer.show(self.ask_page):
            self.ask_layer = layer
            return
        self.stack.add_named(self.ask_page, "ask")
        self.show("ask")

    def _ask_close(self):
        layer, self.ask_layer = self.ask_layer, None
        if layer is not None:
            layer.close()
        return False

    def _ask_android_restart(self):
        """A codec_heal.py kérdése, ha a videódekóder a kisebb beavatkozásoktól sem indult el."""
        layer = getattr(self, "_android_ask", None)
        if layer is not None and layer.win is not None:
            return
        front = pth_android.resolve_front_android_window(
            wins=self._toplevel_monitor_wins or pth_toplevels.list_windows(), query_top=False)
        pkg = str((front or {}).get("package") or "")

        def restart():
            def work():
                ok, _msg = pth_android.recover_android_session(cooldown_s=0)
                if ok and pkg:
                    GLib.idle_add(lambda: self.launch_android_app(pkg, source="codec_heal") and False)
            self.show_toast("Az Android újraindul…")
            threading.Thread(target=work, daemon=True).start()
        self._android_ask = pth_ask_layer.ask(
            self, self.current_ds_theme(), "Újrainduljon az Android?",
            "A videó nem indul el, és magától nem sikerült helyrehozni. "
            "Az újraindítás bezárja a nyitott Android-appokat.",
            [("Most nem", "secondary", None), ("Újraindítás", "primary", restart)])

    def _demo_ask(self):
        self.ask_modal.set_theme(self.current_ds_theme())
        self.ask_trial = {"new": "1920x1080", "old": "1280x720", "deadline": time.time() + 14.0}
        self.ask_sub.set_label("1920×1080 · ha nem válaszolsz, visszaáll erre: 1280×720")
        self.ask_sub.set_visible(True)
        self.ask_count.set_label("14")
        self.show("ask")

    def _ask_check(self):
        t = load_json(DISPLAY_TRIAL, None)
        if not t:
            return
        now_m = time.monotonic()
        mono_dl = t.get("mono_deadline")
        if isinstance(mono_dl, (int, float)):
            if mono_dl <= now_m:
                return
            t = dict(t, _mono_deadline=float(mono_dl))
        else:
            left = float(t.get("deadline", 0)) - time.time()
            if left <= 0:
                return
            dur = float(t.get("duration") or 15.0)
            t = dict(t, _mono_deadline=now_m + min(left, dur))
        self.ask_modal.set_theme(self.current_ds_theme())
        self.ask_trial = t
        self.ask_sub.set_label(f"{t['new'].replace('x', '×')} · ha nem válaszolsz,"
                               f" visszaáll erre: {t['old'].replace('x', '×')}")
        self.ask_sub.set_visible(True)
        self._ask_present()
        self._ask_tick()
        self.ask_src = GLib.timeout_add(250, self._ask_tick)

    def _ask_tick(self):
        t = self.ask_trial
        if not t:
            self.ask_src = 0
            return False
        mono_dl = t.get("_mono_deadline")
        if isinstance(mono_dl, (int, float)):
            left = mono_dl - time.monotonic()
        else:
            left = t["deadline"] - time.time()
        if left <= 0:
            self.ask_src = 0
            self._ask_answer(False)
            return False
        self.ask_count.set_label(str(int(math.ceil(left))))
        if self.ask_layer is not None:
            self.ask_layer.keep_on_top()
        return True

    def _ask_answer(self, keep):
        if not self.ask_trial:
            return
        self.ask_trial = None
        if self.ask_src:
            GLib.source_remove(self.ask_src)
            self.ask_src = 0
        if os.environ.get("PTH_TEST"):
            self._ask_close()
            self.show("home")
            return
        if keep:
            run_async(["python3", DISPLAY_SCRIPT, "keep"])
            if self.ask_layer is not None:
                self._ask_close()
                if not self.win.is_active():
                    # Más app van elöl: az marad, nem váltunk alatta a Beállításokra
                    self.show_toast("Az új felbontás megmarad", "kijelzo")
                    return
            self.open_settings("kijelzo")
            self.settings_frame.disp_page.set_status(
                "Megtartva; a Chromium ablakait nyisd meg újra")
        else:
            self.ask_count.set_label("…")
            self.ask_sub.set_label("visszaállítás…")
            spawn(["python3", DISPLAY_SCRIPT, "revert"])
            if self.ask_layer is not None:
                # A visszaállítás újraindítja a Kezdőlapot; ha mégsem, ne maradjon kint a réteg
                GLib.timeout_add_seconds(8, self._ask_close)

    # --- CPU / GPU órajel ---
    def _clock_show(self):
        """Az órajel-aloldal frissítése (ha már felépült); a próba-állapotgép hívja."""
        sysc = self.settings_frame.impl("rendszer")
        if sysc is not None:
            sysc.clock_show()

    def _clock_shown(self):
        fr = self.settings_frame
        sysc = fr.impl("rendszer")
        return (self.stack.get_visible_child_name() == "settings" and fr.current == "rendszer"
                and sysc is not None and sysc.nav.current() == "orajel")

    def _clock_say(self, msg):
        sysc = self.settings_frame.impl("rendszer")
        if sysc is not None:
            sysc.say(msg, "orajel")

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
        if not trial:
            return False
        if self._trial_busy:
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
        if self._clock_shown():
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
                p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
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
                    self.open_settings("rendszer/orajel")
                    if "nice" in cmd and cmd.index("nice") + 3 < len(cmd):
                        missing_bin = cmd[cmd.index("nice") + 3]
                    elif len(cmd) > 2:
                        missing_bin = cmd[2]
                    elif cmd:
                        missing_bin = cmd[0]
                    else:
                        missing_bin = "terhelésteszt"
                    self._clock_say(
                        f"A terhelésteszt nem futott (hiányzik: {missing_bin}), "
                        "a próba megszakítva; futtasd a config.sh-t")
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
            if rc != 0:
                e = err.strip().splitlines()
                self._clock_say("Órajel-próba: " + (e[-1] if e else "nem sikerült"))
                return
            self._trial_forget()
            if reason is None:
                self._clock_say(f"{t.upper()} {newv} MHz bevált")
            else:
                self.open_settings("rendszer/orajel")
                self._clock_say(read_text(CLOCK_MSG) or f"{t.upper()} {newv} MHz: vissza")
            self._clock_show()
        run_async(root_cmd(*args), done, 20)

    def _fan_set(self, key, msg=None, safety=False):
        sysc = self.settings_frame.impl("rendszer")
        if key == "auto" and sysc is not None and hasattr(sysc, "cancel_pending_fan"):
            sysc.cancel_pending_fan()
        if self._fan_busy:
            self._fan_queued = (key, msg, safety)
            return True
        self._fan_busy = True
        self._fan_cur = key

        def done(rc, _out, err):
            self._fan_busy = False
            self._fan_cur = None
            cur_sysc = self.settings_frame.impl("rendszer")
            if rc == 0:
                self.cfg["fan"] = key
                save_json(STATE_PATH, self.cfg)
                if key == "auto":
                    self._fan_auto_fails = 0
                    self._fan_auto_retry_at = 0.0
                if self._fan_queued is None:
                    self._pace()
                    if msg and cur_sysc is not None:
                        cur_sysc.say(msg, "root")
            else:
                if key == "auto" and safety:
                    self._fan_auto_fails += 1
                    wait_s = FAN_AUTO_BACKOFF_S[min(self._fan_auto_fails - 1, len(FAN_AUTO_BACKOFF_S) - 1)]
                    self._fan_auto_retry_at = time.monotonic() + wait_s
                if self._fan_queued is None:
                    e = err.strip().splitlines()
                    e = e[-1] if e else "ismeretlen hiba"
                    if "password" in e or "jelszó" in e or "sudo" in e:
                        e = "nincs jogosultság, futtasd újra a config.sh-t"
                    if cur_sysc is not None:
                        cur_sysc.say(f"Ventilátor: {e}", "root")
            if self._fan_queued is not None:
                nxt, self._fan_queued = self._fan_queued, None
                self._fan_set(*nxt)
                return
            self._fan_show()
        run_async(["sudo", "-n", ROOT_HELPER, "fan", str(key)], done, 10)
        return True

    # --- SSD ---
    def _ssd_collect_snapshot(self, disk_hint=None, smart_type_hint=None):
        """Háttérszálon is biztonságos SSD-lekérdezés (nem ír self.disk / self.cfg / lemez állapotot)."""
        d = disk_hint or root_disk()
        if not d:
            return "a rendszerlemez nem található", None, smart_type_hint
        _, out, _ = run(["lsblk", "-dno", "MODEL,SIZE,TRAN", f"/dev/{d}"], 5)
        desc = " ".join(out.split()) or d
        lines = [f"{desc}  (/dev/{d})"]
        link = usb_text(*usb_link(d))
        if link:
            lines.append(link)
        lines += usb_where(d)[0]
        probe_cfg = {"smart_type": smart_type_hint}
        t = ssd_temp(d, probe_cfg)
        st = os.statvfs(os.path.expanduser("~"))
        free = st.f_bavail * st.f_frsize / 1e9
        tot = st.f_blocks * st.f_frsize / 1e9
        lines.append((f"{num(t, 0)} °C" if t is not None else "hőmérséklet nem olvasható")
                     + f" · szabad {free:.0f} / {tot:.0f} GB")
        return "\n".join(lines), d, probe_cfg.get("smart_type")

    def _ssd_apply_snapshot(self, disk, smart_type):
        """Az SSD-lekérdezés mellékhatásait a GTK főszálán menti."""
        if disk:
            self.disk = disk
        if smart_type != self.cfg.get("smart_type"):
            self.cfg["smart_type"] = smart_type
            save_json(STATE_PATH, self.cfg)

    def _ssd_collect_text(self):
        txt, disk, smart_type = self._ssd_collect_snapshot(
            disk_hint=self.disk, smart_type_hint=self.cfg.get("smart_type"),
        )
        self._ssd_apply_snapshot(disk, smart_type)
        return txt

    def _speed_text(self):
        r = self.cfg.get("speed")
        if not r:
            return "Még nem mért (kb. 10–40 mp, közben ne indíts más programot)"
        return (f"Utolsó mérés {r['when']}: írás {r['write']:.0f} MB/s, "
                f"olvasás {r['read']:.0f} MB/s")

    def _speed_start(self):
        dev = self.settings_frame.impl("fejlesztoi")
        if self.speed_running or dev is None:
            return
        st = os.statvfs(os.path.expanduser("~"))
        if st.f_bavail * st.f_frsize < (SPEED_MB + 1024) * 1048576:
            dev.speed_row.set_subtitle("Kevés a szabad hely a méréshez")
            return
        self.speed_running = True
        dev.speed_btn.set_sensitive(False)
        dev.speed_row.set_subtitle("Mérés indul…")

        def prog(txt):
            def apply_prog():
                d = self.settings_frame.impl("fejlesztoi")
                if d is not None:
                    d.speed_row.set_subtitle(txt)
                return False
            GLib.idle_add(apply_prog)

        def work():
            try:
                res = speed_test(os.path.expanduser("~/.cache/pi5-touch-home"), SPEED_MB, prog)
            except OSError as e:
                res = e
            GLib.idle_add(self._speed_done, res)
        threading.Thread(target=work, daemon=True).start()

    def _speed_done(self, res):
        dev = self.settings_frame.impl("fejlesztoi")
        self.speed_running = False
        if dev is not None:
            dev.speed_btn.set_sensitive(True)
        if isinstance(res, Exception):
            if dev is not None:
                dev.speed_row.set_subtitle(f"A mérés nem sikerült: {res}")
            return False
        w, r = res
        self.cfg["speed"] = {"write": w, "read": r,
                             "when": now().strftime("%m.%d. %H:%M")}
        save_json(STATE_PATH, self.cfg)
        if dev is not None:
            dev.speed_row.set_subtitle(self._speed_text())
        return False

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

    def _boot_apply(self, txt):
        dev = self.settings_frame.impl("fejlesztoi")
        if dev is not None:
            dev.boot_info.set_label(txt)
        return False

    def _boot_read(self):
        def work():
            txt = self._boot_text(boot_phases())
            GLib.idle_add(self._boot_apply, txt)
        threading.Thread(target=work, daemon=True).start()

    def android_op_begin(self):
        """Lefoglalja a közös Android-művelet jelzőt (főszálon). Hamis, ha már fut egy."""
        if self._android_op_busy:
            self._android_status("Egy Android művelet már folyamatban van…")
            return False
        self._android_op_busy = True
        return True

    def android_op_end(self):
        self._android_op_busy = False
        fr = getattr(self, "settings_frame", None)
        if fr is not None and fr.current == "android" and                 self.stack.get_visible_child_name() == "settings":
            fr.impl("android").refresh_live()
        return False

    def _android_start(self):
        if not self.android_op_begin():
            return
        first_msg = ("Az Android első indítása 1–2 percig eltarthat…"
                     if pth_android.is_first_boot() else "Android indítása…")
        self._android_status(first_msg)
        if hasattr(self, "show_toast") and pth_android.is_first_boot():
            self.show_toast("Az Android első indítása 1–2 percig eltarthat…", "android")

        def work():
            try:
                ok, msg = pth_android.start_session_and_wait()
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"Android indítási hiba: {e}"

            def done():
                self._android_status(msg)
                if getattr(self, "android_sleep", None) is not None and ok:
                    self.android_sleep.reset_activity()
                self.android_op_end()
                self._poll_status(force=True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    def _run_preload(self):
        # Az első indítási varázsló alatt ne indítsunk háttér-Chromiumot
        if self.stack.get_visible_child_name() == "first_run" or not SETTINGS.get("setup_done", False):
            return False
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
            except Exception as e:  # noqa: BLE001
                pth_event_log.log_event("android", "autostart_err", "launcher", ok=False, err=str(e))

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
            if self.stack.get_visible_child_name() == "settings":
                self.settings_frame.refresh_rail()
                sysc = self.settings_frame.impl("rendszer")
                if (sysc is not None and self.settings_frame.current == "rendszer"
                        and sysc.nav.current() == "nevjegy"):
                    sysc.about_refresh(slow=False)
        run_async(cmd, done, 15)

    # ---------- egyéb ----------
    def update_summary_text(self):
        if getattr(self, "updates_panel", None) is not None:
            return self.updates_panel.summary_text()
        return "Frissítés"

    def do_poweroff(self):
        if self.timer_end:
            return
        spawn(["systemctl", "poweroff"])

    def do_reboot(self):
        if self.timer_end:
            return
        spawn(["systemctl", "reboot"])

    def _on_key(self, _ctrl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            if getattr(self, "nav", None) is not None:
                return bool(self.nav.handle_launcher_back(reason="escape"))
            return True
        return False


if __name__ == "__main__":
    if os.environ.get("PTH_SAFE_MODE") == "1" or "--safe-mode" in sys.argv[1:]:
        import safe_mode as pth_safe_mode
        sys.exit(pth_safe_mode.main())
    _app = Launcher()
    _rc = _app.run(None)
    sys.exit(1 if getattr(_app, "_fatal_error", False) else _rc)
