#!/usr/bin/env python3
"""Pi5 Touch Home – a Home Assistant kapcsolat címe és helyi fájljai (GTK nélkül).

  ha-token.json    – a kulcs, 0600 joggal. Külön fájl: a közös settings.json-ba, naplóba,
                     parancssorba nem kerülhet.
  ha-devices.json  – csillagok, elrejtések, kizárt szobák, megerősítések, a Pi-n való használat, a magától
                     bekerült kedvencek, a kijelző szobája, a saját sorrendek, a hőmérséklet-oldal
                     hőmérői és az időjárás forrása. Csak helyi, a Home Assistantba semmi nem íródik.
"""
import json
import os
import re
from urllib.parse import urlsplit

import settings as pth_settings

# A Home Assistant hosszú élettartamú kulcsa mindig háromrészes JWT. Ami nem ilyen (véletlenül
# a vágólapon maradt jelszó vagy szöveg), az el sem indul a hálózatra.
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
MAX_TOKEN = 4096
DEFAULT_PORT = 8123

HALF_LIFE_DAYS = 14          # a régi használat ennyi nap alatt feleződik
FAV_RULE = 3                 # a Kedvencek kiválasztásának szabálya; változáskor egyszer újraválogatódik


def normalize_address(raw):
    """A beírt cím egységes alakja („http://gép:8123”), vagy None, ha nem értelmezhető.

    Elég a gépnév vagy az IP-cím; séma nélkül http, http-nél port nélkül 8123 az alap. A
    böngészőből bemásolt cím útvonala lemarad."""
    s = str(raw or "").strip()
    if not s or len(s) > 255 or any(c.isspace() or ord(c) < 32 or c in "\"'<>\\`" for c in s):
        return None
    if "://" not in s:
        s = "http://" + s
    try:
        p = urlsplit(s)
        host, port = p.hostname, p.port
    except ValueError:
        return None
    scheme = {"http": "http", "ws": "http", "https": "https", "wss": "https"}.get(p.scheme.lower())
    if scheme is None or not host or p.username or p.password:
        return None
    if port is None and scheme == "http":
        port = DEFAULT_PORT
    if port == 0:
        return None
    host = f"[{host}]" if ":" in host else host
    return f"{scheme}://{host}" + (f":{port}" if port else "")


def config_dir():
    return os.path.dirname(pth_settings.settings_path())


def token_path():
    return pth_settings.ha_token_path()


def prefs_path():
    return os.path.join(config_dir(), "ha-devices.json")


def clean_token(raw):
    """A vágólap szövegéből a kulcs (sortörés és szóköz nélkül), vagy None."""
    s = "".join(str(raw or "").split())
    return s if len(s) <= MAX_TOKEN and _TOKEN_RE.fullmatch(s) else None


def load_token(path=None):
    """A mentett kulcs vagy None. Túl nyitott fájljogot olvasáskor helyreállít."""
    p = path or token_path()
    try:
        if os.name != "nt" and os.stat(p).st_mode & 0o077:
            os.chmod(p, 0o600)
        with open(p, encoding="utf-8") as f:
            return clean_token(json.load(f)["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_token(token, path=None):
    p = path or token_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    pth_settings.atomic_write(p, json.dumps({"token": token}) + "\n", mode=0o600)


def delete_token(path=None):
    try:
        os.unlink(path or token_path())
    except FileNotFoundError:
        pass


def _keys(v):
    return list(dict.fromkeys(k for k in v if isinstance(k, str))) if isinstance(v, list) else []


def _decide(yes, no, key, on, default):
    yes.discard(key)
    no.discard(key)
    if bool(on) != bool(default):
        (yes if on else no).add(key)


class Prefs:
    """A gazda döntései eszközönként. A kulcs a Home Assistant nyilvántartási azonosítója, ezért
    az átnevezést túléli."""

    def __init__(self, path=None):
        self.path = path or prefs_path()
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        self.starred = _keys(d.get("starred"))       # csillagozott, a csillagozás sorrendjében
        self.removed = set(_keys(d.get("removed")))  # a Kedvencekből kivett: magától nem jön vissza
        self.hidden = set(_keys(d.get("hidden")))    # alapból látszana, de a gazda elrejtette
        self.shown = set(_keys(d.get("shown")))      # alapból rejtett, de a gazda bekapcsolta
        self.rooms_off = set(_keys(d.get("rooms_off")))      # kizárt szobák, a HA szoba-azonosítójával
        self.confirm = set(_keys(d.get("confirm")))  # kapcsolás előtt kérdez
        self.color_off = set(_keys(d.get("color_off")))  # színválasztó kikapcsolva (alapból be)
        self.here = d.get("here") if isinstance(d.get("here"), str) else ""     # a kijelző szobája; üres: nincs megadva
        order = d.get("order")                       # saját sorrend: lap (szoba-azonosító vagy „*”) → kulcsok
        self.order = {p: _keys(v) for p, v in order.items() if _keys(v)} if isinstance(order, dict) else {}
        self.fav_rule = d.get("fav_rule")            # amíg nem a FAV_RULE, a Kedvencek újraválogatásra vár
        self.favorites = _keys(d.get("favorites"))   # a magától bekerültek, a kiválasztás sorrendjében
        self.thermo_on = set(_keys(d.get("thermo_on")))      # alapból nincs a hőmérséklet-oldalon, de a gazda kérte
        self.thermo_off = set(_keys(d.get("thermo_off")))    # alapból ott volna, de a gazda kivette
        self.outside = d.get("outside") if isinstance(d.get("outside"), str) else ""      # a kinti hőmérő; üres: nincs
        self.weather = d.get("weather") if isinstance(d.get("weather"), str) else ""      # forrás; üres: magától (ha_weather)
        self.cameras_on = d.get("cameras_on") if isinstance(d.get("cameras_on"), bool) else True
        self.cam_hidden = set(_keys(d.get("cam_hidden")))    # alapból látható kamera, de a gazda elrejtette
        self.cam_shown = set(_keys(d.get("cam_shown")))      # a HA-ban rejtett kamera, de a gazda bekapcsolta
        self.cam_order = _keys(d.get("cam_order"))           # saját kamerasorrend (kulcsok)
        self.usage = {}
        use = d.get("usage")
        for k, v in (use.items() if isinstance(use, dict) else ()):
            if (isinstance(v, list) and len(v) == 2
                    and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)):
                self.usage[k] = (float(v[0]), float(v[1]))

    def dump(self):
        return {"starred": self.starred, "removed": sorted(self.removed),
                "hidden": sorted(self.hidden), "shown": sorted(self.shown),
                "rooms_off": sorted(self.rooms_off), "confirm": sorted(self.confirm),
                "color_off": sorted(self.color_off),
                "here": self.here, "order": self.order, "thermo_on": sorted(self.thermo_on),
                "thermo_off": sorted(self.thermo_off), "outside": self.outside, "weather": self.weather,
                "cameras_on": self.cameras_on, "cam_hidden": sorted(self.cam_hidden),
                "cam_shown": sorted(self.cam_shown), "cam_order": self.cam_order,
                "fav_rule": self.fav_rule, "favorites": self.favorites,
                "usage": {k: [round(n, 3), int(t)] for k, (n, t) in self.usage.items()}}

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        pth_settings.atomic_write(self.path, json.dumps(self.dump(), ensure_ascii=False) + "\n",
                                  mode=0o600)

    def note_use(self, key, now):
        self.usage[key] = (self.use_score(key, now) + 1.0, now)

    def use_score(self, key, now):
        n, t = self.usage.get(key, (0.0, now))
        return n * 0.5 ** (max(0.0, now - t) / (HALF_LIFE_DAYS * 86400))

    def star(self, key):
        self.removed.discard(key)
        if key not in self.starred:
            self.starred.append(key)

    def unstar(self, key):
        if key in self.starred:
            self.starred.remove(key)
        self.removed.add(key)

    def set_order(self, page, keys):
        """Egy lap saját sorrendje; None: vissza az alapsorrendre. Ami épp nem látszik, az is megmarad."""
        old = self.order.pop(page, [])
        if keys:
            self.order[page] = list(dict.fromkeys([*keys, *old]))

    def set_visible(self, key, on, default):
        """`default`: a szűrő szerint alapból látszik-e; csak az attól eltérő döntés marad meg."""
        _decide(self.shown, self.hidden, key, on, default)

    def set_thermometer(self, key, on, default):
        """Egy hőmérő a hőmérséklet-oldalon; ugyanúgy, mint a set_visible."""
        _decide(self.thermo_on, self.thermo_off, key, on, default)

    def set_camera_visible(self, key, on, default):
        """Egy kamera láthatósága; csak az alapértéktől eltérő döntés marad meg."""
        _decide(self.cam_shown, self.cam_hidden, key, on, default)

    def set_camera_order(self, keys):
        """Saját kamerasorrend; a pillanatnyilag nem látható régi kulcsok a végén megmaradnak."""
        old = self.cam_order
        self.cam_order = list(dict.fromkeys([*keys, *old])) if keys else []
