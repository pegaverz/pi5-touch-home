#!/usr/bin/env python3
"""Pi5 Touch Home – hely és időzóna segédek (GTK nélkül, egységtesztelhető).

A Beállítások › Hely és idő és az első indítás varázslója közösen használja:
gyakori városok és időzónák, internet nélküli javaslat az időzónából, és jóváhagyás után
lekérdezés IP-cím alapján vagy a Home Assistantból. A hálózati hívások blokkolnak: a
felület háttérszálon hívja őket.
"""
import json
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

COMMON_CITIES = [
    ("Budapest", 47.4979, 19.0402),
    ("Debrecen", 47.5316, 21.6273),
    ("Szeged", 46.2530, 20.1414),
    ("Pécs", 46.0727, 18.2323),
    ("Győr", 47.6875, 17.6504),
    ("Miskolc", 48.1035, 20.7784),
]

COMMON_TIMEZONES = [
    "Europe/Budapest",
    "Europe/Vienna",
    "Europe/Berlin",
    "Europe/London",
    "Europe/Bucharest",
    "UTC",
]

# a rádiólista felirata: város + a nyári / téli eltolás, ahogy a falon lévő órán gondolunk rá
TZ_LABELS = {
    "Europe/Budapest": ("Budapest", "Közép-európai idő"),
    "Europe/Vienna": ("Bécs", "Közép-európai idő"),
    "Europe/Berlin": ("Berlin", "Közép-európai idő"),
    "Europe/London": ("London", "Greenwichi idő, egy órával kevesebb"),
    "Europe/Bucharest": ("Bukarest", "Kelet-európai idő, egy órával több"),
    "UTC": ("UTC", "Egyezményes világidő, nyári időszámítás nélkül"),
}

# Internet nélküli alapjavaslat az időzóna alapján
TZ_CITIES = {
    "Europe/Budapest": ("Budapest", 47.4979, 19.0402),
    "Europe/Vienna": ("Bécs", 48.2082, 16.3738),
    "Europe/Berlin": ("Berlin", 52.5200, 13.4050),
    "Europe/London": ("London", 51.5074, -0.1278),
    "Europe/Bucharest": ("Bukarest", 44.4268, 26.1025),
    "Europe/Prague": ("Prága", 50.0755, 14.4378),
    "Europe/Bratislava": ("Pozsony", 48.1486, 17.1077),
    "UTC": ("Budapest", 47.4979, 19.0402),
}

IP_SERVICES = (
    "https://ipwho.is/",
    "http://ip-api.com/json/?lang=hu&fields=status,city,lat,lon,timezone",
)
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
USER_AGENT = "pi5-touch-home"
DEFAULT_HA = "http://homeassistant.local:8123"


def tz_label(tz):
    """(név, magyarázat) egy időzónához; ismeretlennél a zóna utolsó tagja."""
    if tz in TZ_LABELS:
        return TZ_LABELS[tz]
    return (str(tz).split("/")[-1].replace("_", " "), str(tz))


def parse_coord(text, lo, hi):
    """Vesszős vagy pontos tizedestört → float a [lo, hi] tartományban, különben None."""
    try:
        v = float(str(text).strip().replace(",", "."))
    except ValueError:
        return None
    if v != v or not (lo <= v <= hi):        # NaN is kiesik
        return None
    return v


def parse_location(name, lat_txt, lon_txt, default_name="Saját hely"):
    """Kézi mezők → {"name", "lat", "lon"} vagy (None, hibaüzenet)."""
    lat = parse_coord(lat_txt, -90, 90)
    lon = parse_coord(lon_txt, -180, 180)
    if lat is None or lon is None:
        try:
            float(str(lat_txt).strip().replace(",", "."))
            float(str(lon_txt).strip().replace(",", "."))
        except ValueError:
            return None, "Hibás koordináta: számot adj meg (pl. 47,4979)"
        return None, "A szélesség −90 és 90, a hosszúság −180 és 180 között lehet"
    return {"name": (name or "").strip() or default_name, "lat": lat, "lon": lon}, None


def _fetch_json(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310  # kizárólag fix ip-api / open-meteo végpont
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310  # kizárólag fix ip-api / open-meteo végpont  # nosec B310
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def from_ip_answer(d):
    """Egy IP-helymeghatározó válasza → (város, lat, lon, tz) vagy None."""
    if not isinstance(d, dict):
        return None
    lat = d.get("latitude", d.get("lat"))
    lon = d.get("longitude", d.get("lon"))
    if lat is None or lon is None:
        return None
    tz = d.get("timezone")
    if isinstance(tz, dict):
        tz = tz.get("id")
    try:
        return (str(d.get("city") or "Helyi város"), float(lat), float(lon),
                tz if isinstance(tz, str) else None)
    except (TypeError, ValueError):
        return None


def from_ha_answer(d):
    """A Home Assistant /api/config válasza → (név, lat, lon, tz) vagy None."""
    if not isinstance(d, dict):
        return None
    lat, lon = d.get("latitude"), d.get("longitude")
    if lat is None or lon is None:
        return None
    tz = d.get("time_zone")
    try:
        return (str(d.get("location_name") or "Otthon"), float(lat), float(lon),
                tz if isinstance(tz, str) else None)
    except (TypeError, ValueError):
        return None


def _fold_hu(text):
    """Kisbetűs, ékezetmentes forma összehasonlításhoz."""
    s = unicodedata.normalize("NFKD", str(text or "").strip())
    return "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()


def localize_city_hu(name, lat=None, lon=None, timeout=5, fetch=_fetch_json):
    """Magyar ékezetes városnév feloldása Open-Meteo geocodinggal (`language=hu`).
    Ha a kapott találat ékezetmentesen megegyezik (és a koordináta is közel esik),
    a magyar ékezetes nevet adja vissza; különben az eredeti nevet."""
    raw = str(name or "").strip()
    if not raw:
        return raw
    q = urllib.parse.quote(raw)
    url = f"{GEOCODE_URL}?name={q}&count=5&language=hu"
    try:
        data = fetch(url, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return raw
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return raw
    want_fold = _fold_hu(raw)
    for item in results:
        if not isinstance(item, dict):
            continue
        cand = str(item.get("name") or "").strip()
        if not cand or _fold_hu(cand) != want_fold:
            continue
        if lat is not None and lon is not None:
            try:
                rlat = float(item.get("latitude"))
                rlon = float(item.get("longitude"))
                if abs(rlat - float(lat)) > 0.4 or abs(rlon - float(lon)) > 0.4:
                    continue
            except (TypeError, ValueError):
                pass
        return cand
    return raw


def by_ip(timeout=6, fetch=_fetch_json):
    """Hely IP-cím alapján (csak a felhasználó jóváhagyása után hívható)."""
    for url in IP_SERVICES:
        try:
            res = from_ip_answer(fetch(url, timeout))
        except (OSError, ValueError, urllib.error.URLError):
            continue
        if res is not None:
            city, lat, lon, tz = res
            if city and city != "Helyi város" and city.isascii():
                city = localize_city_hu(city, lat=lat, lon=lon, timeout=timeout, fetch=fetch)
            return (city, lat, lon, tz)
    return None


def by_home_assistant(ha_url, timeout=5, fetch=_fetch_json):
    """A Home Assistant otthon-helye (bejelentkezés nélkül sokszor nem adja ki)."""
    base = (ha_url or DEFAULT_HA).rstrip("/")
    try:
        return from_ha_answer(fetch(f"{base}/api/config", timeout))
    except (OSError, ValueError, urllib.error.URLError):
        return None
