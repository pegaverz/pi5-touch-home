#!/usr/bin/env python3
"""Pi5 Touch Home – közös beállításkezelő (~/.config/pi5-touch-home/settings.json).

Minden személyes adat nélkül, általános alapértékekkel működik akkor is, ha a
settings.json még nem létezik. Használja a launcher.py, a config.sh és a
pi5-touch-home-check is.
"""
import copy
import getpass
import ipaddress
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
from urllib.parse import urlsplit

FW_CONFIG = os.environ.get("PTH_FW_CONFIG", "/boot/firmware/config.txt")
DEFAULT_GITHUB_REPO = os.environ.get("PTH_GITHUB_REPO", "pegaverz/pi5-touch-home")
DEFAULT_DOCK_H = 84

# A felület négy méretfokozata: belső szorzó → név (százalékot sehol nem mutatunk)
SIZE_STEPS = ((0.9, "Kicsi"), (1.0, "Normál"), (1.1, "Nagy"), (1.2, "Extra nagy"))


def snap_size(value):
    """A tárolt felületméret a legközelebbi fokozatra igazítva; hibás értékre Normál."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.5 <= value <= 2.0:
        return 1.0
    return min((f for f, _n in SIZE_STEPS), key=lambda f: (round(abs(f - value), 4), abs(f - 1.0)))


def size_name(value):
    return dict(SIZE_STEPS)[snap_size(value)]
LIBRARY_NAME = "Könyvtár"
LIBRARY_SUBDIRS = ["Képek", "Képek/Képernyőkép", "Képek/Képkeret", "Dokumentumok", "Zene", "SSH"]

MAX_TILES = 12
MIN_TILES = 1
# Android csomagnév – egységes minta (root segéd, settings.py, android.py, tiles.py):
# betűvel kezdődik (kötőjellel soha), legalább két pontokkal tagolt rész, max 255 karakter
PKG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")


def valid_package(pkg):
    return isinstance(pkg, str) and len(pkg) <= 255 and bool(PKG_RE.fullmatch(pkg))


def has_gnome_desktop():
    """Igaz, ha a rendszeren telepítve van a GNOME munkamenet (gnome-session)."""
    if os.environ.get("PTH_WITH_DESKTOP") == "0":
        return False
    if os.environ.get("PTH_WITH_DESKTOP") == "1":
        return True
    return bool(shutil.which("gnome-session"))
ANDROID_SLEEP_OPTIONS = (0, 5, 10, 30)
KEYCLICK_MODES = ("hdmi", "follow", "off")         # Kijelző | Mint a többi hang | Ki
DEFAULT_KEYCLICK_MODE = "hdmi"
THEME_MODES = ("light", "dark", "auto")            # design.THEME_MODES kulcsai
BAR_LAYOUTS = ("left", "right")                    # az alsó sáv elrendezése (Gombok balra | jobbra)
DEFAULT_BAR_LAYOUT = "right"
NAV_ALIGNS = ("left", "center", "right")           # a tartalék sáv (waybar) gombjainak helye
DEFAULT_NAV_ALIGN = "left"

# Képkeret (photo_frame.py): választható értékek és alapbeállítás
FRAME_HOME_MINUTES = (2, 5, 10, 30)
FRAME_INTERVALS_S = (15, 30, 60, 300)
FRAME_ANIMATIONS = ("mixed", "fade", "zoom", "slide")
PHOTO_FRAME_DEFAULTS = {
    "enabled": True,
    "home_minutes": 5,
    "interval_s": 30,
    "animation": "mixed",
    "clock": True,
}

# labwc gyorsbillentyű nevek az 1..12. csempéhez (wtype és labwc XKB keysym kompatibilis)
TILE_KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "minus", "equal"]

DEFAULT_TILES = [
    {
        "id": "home_assistant",
        "name": "Otthon",
        "subtitle": "Home Assistant",
        "type": "webapp",
        "url": "{home_assistant_url}",
        "match": "*homeassistant*",
        "enabled": False,
    },
    {
        "id": "youtube",
        "name": "YouTube",
        "subtitle": "Android",
        "type": "android",
        "package": "com.google.android.youtube",
        "enabled": True,
    },
    {
        "id": "browser",
        "name": "Böngésző",
        "subtitle": "Chromium",
        "type": "browser",
        "url": "https://www.google.com",
        "match": "chromium*",
        "enabled": True,
    },
]


DEFAULT_HA_URL = "http://homeassistant.local:8123"


def settings_path(path=None):
    if path:
        return os.path.expanduser(path)
    env = os.environ.get("PTH_SETTINGS")
    if env:
        return os.path.expanduser(env)
    return os.path.expanduser("~/.config/pi5-touch-home/settings.json")


def ha_token_path(path=None):
    """A Home Assistant kulcsának helye (a tartalmát csak a ha_store.py olvassa)."""
    return os.path.join(os.path.dirname(settings_path(path)), "ha-token.json")


def has_ha_token(path=None):
    """Van-e mentett kulcs: enélkül se kapcsolat, se gomb a sávon."""
    return os.path.isfile(ha_token_path(path))


def ha_url(cfg):
    """A Home Assistant egyetlen közös címe."""
    return str((cfg or {}).get("home_assistant_url") or DEFAULT_HA_URL).rstrip("/")


def detect_power_supply(fw_path=None):
    """Alapérték a config.txt-ből: ha usb_max_current_enable=1 → non_official."""
    # Közös, szekciótudatos logika ([all] / [pi5] / fejléc előtti rész): src/pth_fwcfg.py
    try:
        import pth_fwcfg
    except ImportError:
        return "official"
    if pth_fwcfg.usb_max_current_enabled(fw_path or FW_CONFIG):
        return "non_official"
    return "official"


def defaults(fw_path=None):
    return {
        "setup_done": False,
        "developer_mode": False,
        "location": {
            "name": "Budapest",
            "lat": 47.4979,
            "lon": 19.0402,
        },
        "timezone": "Europe/Budapest",
        "home_assistant_url": DEFAULT_HA_URL,   # az Otthon csempe és az eszközök közös címe
        "power_supply": detect_power_supply(fw_path),
        "audio": {
            "keyclick_mode": DEFAULT_KEYCLICK_MODE,
            "keyclick_enabled": True,
            "keyclick_volume": 10,
            "bt_auto_switch": True,
            "bt_last_mac": "",
            "bt_last_name": "",
        },
        "display": {
            "animations": True,
            "theme": "auto",          # light | dark | auto (napkelte–napnyugta)
            "accent": "mono",         # kiemelőszín: a theme.ACCENTS egy sorának kulcsa
            "bar_layout": DEFAULT_BAR_LAYOUT,
            "bar_apps": False,        # az appsor a Kezdőlapról az alsó sávra
            "nav_mode": "buttons",    # buttons | gestures: a navigációs gombok a sávon, vagy csak mozdulatok
            "nav_told": False,        # a mozdulatokat egyszer már elmondtuk
            "nav_align": DEFAULT_NAV_ALIGN,
            "bar_waybar": False,      # a saját alsó sáv helyett a tartalék (Fejlesztői)
            "wallpaper": "builtin:egbolt",
            "brightness": 100,
            "cpu_graph": False,       # a processzor grafikonja a Kezdőlap felső sávján
        },
        "photo_frame": dict(PHOTO_FRAME_DEFAULTS),
        "speaker": {
            "enabled": False,
            "show_text": True,        # a bemondás szövege kártyán is megjelenik
        },
        "smb": {
            "enabled": False,
        },
        "vnc": {
            "enabled": True,
        },
        "updates": {
            "dev_channel": False,
        },
        "android": {
            "autostart": False,
            "sleep_minutes": 10,
            "keep_enabled_apps": [],
        },
        "tiles": copy.deepcopy(DEFAULT_TILES),
    }


def clean_tile_icon(spec):
    """Csempe egyedi ikonjának ellenőrzése: '', 'builtin:<kulcs>' vagy 'picture:<relatív>'."""
    if not isinstance(spec, str):
        return ""
    s = spec.strip()
    if not s or s == "default":
        return ""
    if s.startswith("builtin:"):
        k = s[8:]
        return s if re.fullmatch(r"[a-z0-9_]+", k) else ""
    if s.startswith("picture:"):
        rel = s[8:]
        if rel and ".." not in rel and "\\" not in rel and not rel.startswith("/"):
            return s
    return ""


def coord(v, limit):
    """Véges szám (a bool nem számít annak) a [-limit, limit] tartományba szorítva,
    különben None. A szélesség határa 89.9 (±90°-nál a napkelte-képlet 0-val osztana)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    if not math.isfinite(v):
        return None
    return max(-limit, min(limit, v))


def _bar_layout(disp, set_up):
    """Az alsó sáv elrendezése; a régi Bal / Közép / Jobb választásból is. Aki azt sosem állította, annál a bal volt."""
    if disp.get("bar_layout") in BAR_LAYOUTS:
        return disp["bar_layout"]
    old = disp.get("nav_align") if disp.get("nav_align") in NAV_ALIGNS else DEFAULT_NAV_ALIGN if set_up else "center"
    return "left" if old == "left" else "right"


def keyclick_mode(cfg):
    """A billentyűhang módja (`hdmi` | `follow` | `off`), a régi `keyclick_enabled` kulcsból is."""
    aud = (cfg or {}).get("audio")
    if not isinstance(aud, dict):
        return DEFAULT_KEYCLICK_MODE
    mode = aud.get("keyclick_mode")
    if mode in KEYCLICK_MODES:
        return mode
    if isinstance(aud.get("keyclick_enabled"), bool):
        return DEFAULT_KEYCLICK_MODE if aud["keyclick_enabled"] else "off"
    return DEFAULT_KEYCLICK_MODE


def _merge(base, data):
    out = copy.deepcopy(base)
    if not isinstance(data, dict):
        return out
    if isinstance(data.get("setup_done"), bool):
        out["setup_done"] = data["setup_done"]
    if isinstance(data.get("developer_mode"), bool):
        out["developer_mode"] = data["developer_mode"]
    loc = data.get("location")
    if isinstance(loc, dict):
        if isinstance(loc.get("name"), str) and loc["name"].strip():
            out["location"]["name"] = loc["name"].strip()
        lat, lon = coord(loc.get("lat"), 89.9), coord(loc.get("lon"), 180.0)
        if lat is not None:
            out["location"]["lat"] = lat
        if lon is not None:
            out["location"]["lon"] = lon
        if isinstance(loc.get("manual"), bool):
            out["location"]["manual"] = loc["manual"]
    tz = data.get("timezone")
    if isinstance(tz, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_./+-]{0,63}", tz.strip()) and ".." not in tz:
        out["timezone"] = tz.strip()
    ha = data.get("home_assistant_url")
    if isinstance(ha, str) and ha.strip():
        out["home_assistant_url"] = ha.strip().rstrip("/")
    psu = data.get("power_supply")
    if psu in ("official", "non_official"):
        out["power_supply"] = psu
    aud = data.get("audio")
    if isinstance(aud, dict):
        mode = keyclick_mode({"audio": aud})
        out["audio"]["keyclick_mode"] = mode
        out["audio"]["keyclick_enabled"] = mode != "off"
        if isinstance(aud.get("keyclick_volume"), (int, float)):
            out["audio"]["keyclick_volume"] = max(1, min(100, int(round(aud["keyclick_volume"]))))
        if isinstance(aud.get("bt_auto_switch"), bool):
            out["audio"]["bt_auto_switch"] = aud["bt_auto_switch"]
        elif aud.get("output_preference") in ("auto", "bt", "hdmi"):
            out["audio"]["bt_auto_switch"] = aud["output_preference"] != "hdmi"
        mac = aud.get("bt_last_mac")
        if isinstance(mac, str) and (mac == "" or re.fullmatch(r"[0-9A-Fa-f:]{17}", mac.strip())):
            out["audio"]["bt_last_mac"] = mac.strip().upper()
        bname = aud.get("bt_last_name")
        if isinstance(bname, str):
            out["audio"]["bt_last_name"] = bname.strip()[:80]
    disp = data.get("display")
    if isinstance(disp, dict):
        if isinstance(disp.get("animations"), bool):
            out["display"]["animations"] = disp["animations"]
        if disp.get("theme") in THEME_MODES:
            out["display"]["theme"] = disp["theme"]
        if isinstance(disp.get("accent"), str) and re.fullmatch(r"[a-z]{2,16}", disp["accent"]):
            out["display"]["accent"] = disp["accent"]      # ismeretlen kulcsra a design.accent_mode az alapot adja
        if disp.get("nav_align") in NAV_ALIGNS:
            out["display"]["nav_align"] = disp["nav_align"]
        out["display"]["bar_layout"] = _bar_layout(disp, bool(data.get("setup_done")))
        if disp.get("nav_mode") in ("buttons", "gestures"):
            out["display"]["nav_mode"] = disp["nav_mode"]
        for key in ("bar_apps", "bar_waybar", "nav_told", "cpu_graph"):
            if isinstance(disp.get(key), bool):
                out["display"][key] = disp[key]
        if isinstance(disp.get("brightness"), (int, float)) and not isinstance(disp.get("brightness"), bool):
            out["display"]["brightness"] = max(0, min(100, int(round(disp["brightness"]))))
        wp = disp.get("wallpaper")
        if isinstance(wp, str):
            wp = wp.strip()
            if wp == "builtin:konyha_hajnali":       # a 42. körig ez volt az alap: aki nem választott mást, az Égboltot kapja
                pass
            elif (wp.startswith("builtin:") and len(wp) > 8
                    and "/" not in wp and "\\" not in wp and ".." not in wp):
                out["display"]["wallpaper"] = wp
            elif (wp.startswith("picture:") and len(wp) > 8
                    and ".." not in wp and "\\" not in wp
                    and not wp[8:].startswith("/")):
                out["display"]["wallpaper"] = wp
    frame = data.get("photo_frame")
    if isinstance(frame, dict):
        for key in ("enabled", "clock"):
            if isinstance(frame.get(key), bool):
                out["photo_frame"][key] = frame[key]
        for key, allowed in (("home_minutes", FRAME_HOME_MINUTES), ("interval_s", FRAME_INTERVALS_S),
                             ("animation", FRAME_ANIMATIONS)):
            v = frame.get(key)
            if not isinstance(v, bool) and isinstance(v, (int, str)) and v in allowed:
                out["photo_frame"][key] = v
    for sec in ("speaker", "smb", "vnc"):
        if isinstance(data.get(sec), dict) and isinstance(data[sec].get("enabled"), bool):
            out[sec]["enabled"] = data[sec]["enabled"]
    if isinstance(data.get("speaker"), dict) and isinstance(data["speaker"].get("show_text"), bool):
        out["speaker"]["show_text"] = data["speaker"]["show_text"]
    upd = data.get("updates")
    if isinstance(upd, dict) and isinstance(upd.get("dev_channel"), bool):
        out["updates"]["dev_channel"] = upd["dev_channel"]
    and_cfg = data.get("android")
    if isinstance(and_cfg, dict):
        if isinstance(and_cfg.get("autostart"), bool):
            out["android"]["autostart"] = and_cfg["autostart"]
        sm = and_cfg.get("sleep_minutes")
        if isinstance(sm, int) and not isinstance(sm, bool) and sm in ANDROID_SLEEP_OPTIONS:
            out["android"]["sleep_minutes"] = sm
        ke = and_cfg.get("keep_enabled_apps")
        if isinstance(ke, list):
            seen = set()
            cleaned_keep = []
            for item in ke:
                if isinstance(item, str):
                    pkg = item.strip()
                    if valid_package(pkg) and pkg not in seen:
                        seen.add(pkg)
                        cleaned_keep.append(pkg)
            out["android"]["keep_enabled_apps"] = cleaned_keep
    if isinstance(data.get("tiles"), list):
        tiles = []
        for raw_t in data["tiles"]:
            if not isinstance(raw_t, dict) or not raw_t.get("name"):
                continue
            t = dict(raw_t)
            ic = clean_tile_icon(t.get("icon"))
            if ic:
                t["icon"] = ic
            else:
                t.pop("icon", None)
            tiles.append(t)
        if tiles:
            # Legalább egy aktív csempe mindig legyen
            if not any(t.get("enabled", True) for t in tiles):
                tiles[0] = dict(tiles[0], enabled=True)
            out["tiles"] = tiles
    return out


# Ha az utolsó load() sérült (nem értelmezhető) settings.json-t talált, itt a hiba
# szövege; a felület ebből jelez. A sérült fájlt a load() nem írja felül és nem
# mozgatja: az első save() előbb settings.json.broken-<idő> néven félreteszi.
LOAD_ERROR = None


def _read_json_strict(p):
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("a gyökérelem nem objektum")
    return data


def load(path=None, fw_path=None):
    global LOAD_ERROR
    base = defaults(fw_path)
    p = settings_path(path)
    try:
        data = _read_json_strict(p)
    except FileNotFoundError:
        LOAD_ERROR = None
        return base
    except (OSError, ValueError) as e:
        LOAD_ERROR = f"{os.path.basename(p)}: {e}"
        sys.stderr.write(f"pi5-touch-home: sérült beállítófájl, alapértékek ({LOAD_ERROR})\n")
        return base
    LOAD_ERROR = None
    out = _merge(base, data)
    # A korábbi, külön kapcsolati cím: ha kulcs is van hozzá, az a működő, ezért az lett a közös
    old = data.get("home_assistant") if isinstance(data, dict) else None
    if isinstance(old, dict) and safe_url(old.get("address")) and has_ha_token(p):
        out["home_assistant_url"] = old["address"].rstrip("/")
    return out


def _keep_broken(p):
    """Ha a lemezen lévő fájl nem értelmezhető JSON, mentés előtt félretesszük."""
    try:
        _read_json_strict(p)
        return None
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        pass
    base = f"{p}.broken-{time.strftime('%Y%m%d-%H%M%S')}"
    dst, n = base, 1
    while os.path.exists(dst):
        n += 1
        dst = f"{base}-{n}"
    try:
        os.replace(p, dst)
        return dst
    except OSError:
        return None


def _atomic_write(path, text, mode=None):
    """Egyedi tmp fájl + fsync + os.replace: párhuzamos mentés vagy áramszünet sem
    hagy félkész/összekevert fájlt. A jogosultság a meglévő fájlé (új fájlnál 0644)."""
    if mode is None:
        try:
            mode = os.stat(path).st_mode & 0o7777
        except OSError:
            mode = 0o644
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


atomic_write = _atomic_write


_SAVE_LOCK = threading.Lock()
_SAVE_SEQ = {"issued": 0, "written": {}}   # kiadott sorszám; útvonal → utoljára kiírt


def snapshot(data):
    """A beállítások pillanatképe kiíráshoz: (sorszám, JSON szöveg).

    A hívó szálán készül (a felületben a fő szálon, ahol a közös SETTINGS dict
    módosul), így a kiírás mehet háttérszálon, miközben a dict tovább változik."""
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with _SAVE_LOCK:
        _SAVE_SEQ["issued"] += 1
        return _SAVE_SEQ["issued"], text


def write_snapshot(snap, path=None):
    """Pillanatkép kiírása (bármely szálról). Régebbi pillanatkép soha nem írja felül
    a már kiírt újabbat, így egy késve végző háttérmentés sem hoz vissza régi állapotot.
    Igaz, ha kiírta."""
    seq, text = snap
    p = settings_path(path)
    with _SAVE_LOCK:
        if seq <= _SAVE_SEQ["written"].get(p, 0):
            return False
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _keep_broken(p)
        _atomic_write(p, text)
        _SAVE_SEQ["written"][p] = seq
    return True


def save(data, path=None):
    write_snapshot(snapshot(data), path)


def ensure(path=None, fw_path=None):
    """Létrehozza a settings.json-t alapértékekkel, ha még nem létezik."""
    p = settings_path(path)
    if not os.path.exists(p):
        save(defaults(fw_path), p)
        return True
    return False


def tile_keybind_key(index):
    """0-alapú csempe-index → XKB billentyűnév (W-1..W-equal)."""
    if 0 <= index < len(TILE_KEYS):
        return TILE_KEYS[index]
    return None


def resolve_tile_url(tile, cfg):
    url = str(tile.get("url") or "").replace("{home_assistant_url}", ha_url(cfg))
    return url


def webapp_app_id(url):
    """Chromium --app=<url> ablak app_id-je (Wayland / labwc / waybar)."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if not host:
        return None
    path_part = (parts.path or "/").replace("/", "_")
    if not path_part.endswith("_"):
        path_part += "_"
    return f"chrome-{host}_{path_part}-Default"


def tile_match(tile, cfg):
    ttype = tile.get("type", "webapp")
    if ttype == "android":
        return None
    if tile.get("id") == "home_assistant":
        host = urlsplit(resolve_tile_url(tile, cfg)).hostname
        if host:
            return f"*{host}*"
    if tile.get("match"):
        return tile.get("match")
    if ttype == "webapp":
        url = resolve_tile_url(tile, cfg)
        host = urlsplit(url).hostname
        if host:
            return f"*{host}*"
    if ttype == "browser":
        return "chromium*"
    if ttype == "app":
        did = str(tile.get("desktop_id") or "").removesuffix(".desktop")
        if did:
            return f"*{did}*"
    return None


# A root segéd (tiles-sync) ezekből .desktop fájlt és ikont készít: csak http(s) URL mehet át,
# vezérlő- és szóköz-karakter, idézőjel, backslash és <> nélkül (Exec sor / curl / SVG).
_URL_START_RE = re.compile(r"^https?://[^/?#\s]")
_URL_BAD_RE = re.compile("[\x00-\x20\x7f-\x9f  \"'`\\\\<>]")
_NAME_CTRL_RE = re.compile("[\x00-\x1f\x7f-\x9f  ]")


_LOCAL_HOST_SUFFIXES = (".local", ".lan", ".home", ".internal", ".arpa")


def is_local_host(host):
    """Igaz, ha a hostnév vagy IP-cím helyi hálózati cím (.local, privát/loopback IP, localhost)."""
    h = str(host or "").strip().lower().strip("[]").rstrip(".")
    if not h:
        return False
    if h == "localhost" or h.endswith(".localhost"):
        return True
    if any(h.endswith(sfx) for sfx in _LOCAL_HOST_SUFFIXES):
        return True
    if "." not in h:
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


def is_local_url(url):
    """Igaz, ha az URL célpontja helyi hálózati cím."""
    u = str(url or "").strip()
    if not u:
        return False
    parsed = urlsplit(u if "://" in u else f"http://{u}")
    return is_local_host(parsed.hostname or "")


def safe_url(u):
    """Igaz, ha u biztonságosan átadható http(s) URL (a csempe dokk-ikonjához / .desktop-hoz)."""
    return (isinstance(u, str) and len(u) <= 2048 and bool(_URL_START_RE.match(u))
            and not _URL_BAD_RE.search(u))


def _warn(msg):
    sys.stderr.write(f"pi5-touch-home: {msg}\n")


def webapp_entries(cfg):
    """Engedélyezett webapp csempék adatai a dokk-ikonokhoz és .desktop fájlokhoz.
    Érvénytelen URL-ű csempe kimarad (a beállításokban megmarad, csak jelezzük)."""
    res = []
    ha = ha_url(cfg)
    for t in cfg.get("tiles", []):
        if not t.get("enabled", True) or t.get("type") != "webapp":
            continue
        url = resolve_tile_url(t, cfg)
        parts = urlsplit(url)
        host = parts.hostname or ""
        if not host:
            continue
        name = _NAME_CTRL_RE.sub(" ", str(t.get("name") or host)).strip() or host
        if not safe_url(url):
            _warn(f"a(z) {name!r} csempe kimaradt a dokk-ikonokból: érvénytelen URL")
            continue
        app_id = webapp_app_id(url)
        if not app_id:
            continue
        icon_url = t.get("icon_url")
        if icon_url and not safe_url(icon_url):
            _warn(f"a(z) {name!r} csempe ikon-címe érvénytelen, általános ikon lesz")
            icon_url = ""
        elif not icon_url:
            if t.get("id") == "home_assistant":
                icon_url = f"{ha}/static/icons/favicon-192x192.png"
            elif is_local_host(host):
                icon_url = f"{parts.scheme}://{parts.netloc}/apple-touch-icon.png"
            else:
                icon_url = f"https://www.google.com/s2/favicons?domain={host}&sz=128"
            if not safe_url(icon_url):
                icon_url = ""
        first = name[0].upper() if name else ""
        letter = first if len(first) == 1 and first.isalnum() else "W"
        res.append((app_id, name, url, icon_url, letter))
    return res


def login_user(default=""):
    """A bejelentkezett felhasználó neve (getpass.getuser(): üres / hiányzó $USER mellett
    is a valódi név a jelszóadatbázisból)."""
    try:
        return getpass.getuser() or default
    except (OSError, KeyError, ImportError):
        return default


def safe_hostname():
    h = socket.gethostname().split(".")[0]
    h = re.sub(r"[^A-Za-z0-9._-]", "", h)
    return h or "pi5-touch-home"


def library_dir(home=None):
    return os.path.join(home or os.path.expanduser("~"), LIBRARY_NAME)


def _reap_child(proc):
    try:
        proc.wait()
    except OSError:
        pass


def own_scope(cmd):
    """A parancs saját systemd-hatókörben futó alakja, hogy túlélje a Kezdőlap újraindítását.

    A launcher egy systemd-egységben fut: annak leállásakor a systemd az egység MINDEN folyamatát
    leállítja, új munkamenettel (setsid) indítottat is. Ha nincs systemd --user, a parancs
    közvetlenül indul.
    """
    if os.environ.get("PTH_TEST") or shutil.which("systemd-run") is None:
        return list(cmd)
    sr = "systemd-run --user --scope --quiet --collect"
    return ["sh", "-c", f'{sr} true 2>/dev/null && exec {sr} "$@"; exec "$@"', "sh", *[str(c) for c in cmd]]


def spawn_detached(
    cmd,
    *,
    start_new_session=True,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
    env=None,
):
    """Indít egy háttérfolyamatot és egy daemon-szálon el is takarítja (nincs <defunct> zombi)."""
    proc = subprocess.Popen(  # noqa: S603  # belső démon-indító wrapper, nem felhasználói shell
        cmd,
        start_new_session=start_new_session,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        env=env,
    )
    threading.Thread(target=_reap_child, args=(proc,), daemon=True).start()
    return proc


def spawn_app(cmd, env=None):
    """Felhasználói app indítása: saját hatókörben fut, így a Kezdőlap újraindulása nem zárja be.

    Hiányzó parancsnál FileNotFoundError, mint a közvetlen indításnál.
    """
    cmd = [str(c) for c in cmd]
    if shutil.which(cmd[0]) is None:
        raise FileNotFoundError(cmd[0])
    return spawn_detached(own_scope(cmd), env=env)


def launch_desktop(info, context=None):
    """Egy Gio.DesktopAppInfo indítása saját hatókörben (hibánál GLib.Error / OSError)."""
    fname = info.get_filename()
    if not fname or shutil.which("gio") is None or shutil.which("systemd-run") is None:
        return info.launch([], context)
    env = dict(os.environ)
    token = context.get_startup_notify_id(info, []) if context is not None else None
    if token:
        env["XDG_ACTIVATION_TOKEN"] = env["DESKTOP_STARTUP_ID"] = str(token)
    spawn_app(["gio", "launch", fname], env=env)
    return True


def _cli(argv):
    cmd = argv[1] if len(argv) > 1 else "dump"
    path = argv[2] if len(argv) > 2 else None
    if cmd == "ensure":
        created = ensure(path)
        print("created" if created else "exists")
        return 0
    cfg = load(path)
    if cmd == "get":
        key = argv[2] if len(argv) > 2 else ""
        p = argv[3] if len(argv) > 3 else None
        cfg = load(p)
        cur = cfg
        for part in key.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return 1
        if isinstance(cur, bool):
            print("true" if cur else "false")
        else:
            print(cur)
        return 0
    if cmd == "webapps":
        # Tabbal tagolt sorok; üres mező helyett "-" (a bash read a tabokat összevonná)
        for row in webapp_entries(cfg):
            print("\t".join(v or "-" for v in row))
        return 0
    if cmd == "dump":
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
        return 2 if LOAD_ERROR else 0
    return 64


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
