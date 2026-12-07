#!/usr/bin/env python3
"""Pi5 Touch Home – Open-Meteo időjárás-kezelő és gyorsítótár.

Kulcs nélküli Open-Meteo lekérés a Hely és idő oldalon beállított koordinátákra,
30 perces lemezes gyorsítótárral és magyar nyelvű WMO állapotleírásokkal.
Hálózat nélkül hibamentesen visszaadja az utolsó mentett adatot (vagy None-t,
ha még nincs gyorsítótár).
"""
import datetime
import json
import os
import tempfile

CACHE_TTL = 1800  # 30 perc

_WEEKDAYS_HU = (
    "Hétfő", "Kedd", "Szerda", "Csütörtök", "Péntek", "Szombat", "Vasárnap",
)

# WMO időjárási kód -> (magyar leírás, ikon_nappal, ikon_éjjel)
WMO_CODES = {
    0: ("Derült", "weather_sun", "weather_moon"),
    1: ("Túlnyomóan derült", "weather_sun", "weather_moon"),
    2: ("Változóan felhős", "weather_partly", "weather_partly"),
    3: ("Borult", "weather_cloud", "weather_cloud"),
    45: ("Ködös", "weather_fog", "weather_fog"),
    48: ("Zúzmarás köd", "weather_fog", "weather_fog"),
    51: ("Gyenge szitálás", "weather_rain", "weather_rain"),
    53: ("Szitálás", "weather_rain", "weather_rain"),
    55: ("Sűrű szitálás", "weather_rain", "weather_rain"),
    56: ("Ónos szitálás", "weather_rain", "weather_rain"),
    57: ("Erős ónos szitálás", "weather_rain", "weather_rain"),
    61: ("Gyenge eső", "weather_rain", "weather_rain"),
    63: ("Eső", "weather_rain", "weather_rain"),
    65: ("Heves eső", "weather_rain", "weather_rain"),
    66: ("Ónos eső", "weather_rain", "weather_rain"),
    67: ("Erős ónos eső", "weather_rain", "weather_rain"),
    71: ("Gyenge havazás", "weather_snow", "weather_snow"),
    73: ("Havazás", "weather_snow", "weather_snow"),
    75: ("Erős havazás", "weather_snow", "weather_snow"),
    77: ("Hódara", "weather_snow", "weather_snow"),
    80: ("Zápor", "weather_rain", "weather_rain"),
    81: ("Erős zápor", "weather_rain", "weather_rain"),
    82: ("Felhőszakadás", "weather_rain", "weather_rain"),
    85: ("Hózápor", "weather_snow", "weather_snow"),
    86: ("Erős hózápor", "weather_snow", "weather_snow"),
    95: ("Zivatar", "weather_storm", "weather_storm"),
    96: ("Jégesős zivatar", "weather_storm", "weather_storm"),
    99: ("Heves zivatar", "weather_storm", "weather_storm"),
}


def default_cache_path():
    base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    return os.path.join(base, "pi5-touch-home", "weather.json")


def wmo_info(code, is_day=True):
    try:
        c = int(code)
    except (TypeError, ValueError):
        c = 3
    label, day_ic, night_ic = WMO_CODES.get(c, ("Felhős", "weather_cloud", "weather_cloud"))
    return label, (day_ic if is_day else night_ic)


def _iso_hm(val):
    if not isinstance(val, str) or "T" not in val:
        return ""
    part = val.split("T", 1)[1]
    return part[:5] if len(part) >= 5 else ""


def _parse_iso_local(val):
    if not isinstance(val, str) or len(val) < 16:
        return None
    try:
        return datetime.datetime.fromisoformat(val[:16])
    except ValueError:
        return None


def parse_open_meteo(raw, now=None):
    """Az Open-Meteo JSON válaszát egységes, a felület által közvetlenül rajzolható
    szótárrá alakítja. Hibás / üres bemenetnél None-t ad."""
    if not isinstance(raw, dict):
        return None
    cur = raw.get("current")
    if not isinstance(cur, dict) or cur.get("temperature_2m") is None:
        return None
    try:
        temp = int(round(float(cur["temperature_2m"])))
    except (TypeError, ValueError):
        return None
    is_day = bool(cur.get("is_day", 1))
    code = cur.get("weather_code", 0)
    label, icon = wmo_info(code, is_day=is_day)
    try:
        wind = int(round(float(cur.get("wind_speed_10m", 0) or 0)))
    except (TypeError, ValueError):
        wind = 0

    now_dt = now
    if now_dt is None:
        cur_dt = _parse_iso_local(cur.get("time"))
        now_dt = cur_dt or datetime.datetime.now()
    elif getattr(now_dt, "tzinfo", None) is not None:
        now_dt = now_dt.replace(tzinfo=None)

    daily = raw.get("daily") if isinstance(raw.get("daily"), dict) else {}
    d_times = daily.get("time") or []
    d_codes = daily.get("weather_code") or []
    d_max = daily.get("temperature_2m_max") or []
    d_min = daily.get("temperature_2m_min") or []
    d_sr = daily.get("sunrise") or []
    d_ss = daily.get("sunset") or []

    today_hi = int(round(float(d_max[0]))) if d_max and d_max[0] is not None else None
    today_lo = int(round(float(d_min[0]))) if d_min and d_min[0] is not None else None
    sunrise = _iso_hm(d_sr[0]) if d_sr else ""
    sunset = _iso_hm(d_ss[0]) if d_ss else ""

    # Következő órák: ~3 óránkénti 4 pont a mostani óra után
    hourly = raw.get("hourly") if isinstance(raw.get("hourly"), dict) else {}
    h_times = hourly.get("time") or []
    h_temps = hourly.get("temperature_2m") or []
    h_codes = hourly.get("weather_code") or []
    h_days = hourly.get("is_day") or []

    future_pts = []
    for idx, ts in enumerate(h_times):
        dt = _parse_iso_local(ts)
        if dt is None or dt <= now_dt:
            continue
        if idx >= len(h_temps) or h_temps[idx] is None:
            continue
        future_pts.append((dt, idx))
    # 3 órás lépéssel válasszunk ki legfeljebb 4 időpontot
    picked_hr = []
    target_step = 1
    for dt, idx in future_pts:
        diff_h = (dt - now_dt).total_seconds() / 3600.0
        if diff_h >= target_step * 3 - 0.5:
            hc = h_codes[idx] if idx < len(h_codes) else code
            hd = bool(h_days[idx]) if idx < len(h_days) else True
            hl, hi = wmo_info(hc, is_day=hd)
            picked_hr.append({
                "time": dt.strftime("%H:%M"),
                "temp": int(round(float(h_temps[idx]))),
                "icon": hi,
                "label": hl,
            })
            target_step += 1
            if len(picked_hr) >= 4:
                break

    # Következő 3 nap (holnap, +2 nap, +3 nap)
    days_out = []
    for idx in range(1, min(4, len(d_times))):
        if idx >= len(d_max) or idx >= len(d_min):
            break
        if d_max[idx] is None or d_min[idx] is None:
            continue
        try:
            d_date = datetime.date.fromisoformat(str(d_times[idx])[:10])
            name = "Holnap" if idx == 1 else _WEEKDAYS_HU[d_date.weekday()]
        except ValueError:
            name = f"+{idx} nap"
        dc = d_codes[idx] if idx < len(d_codes) else 0
        dl, di = wmo_info(dc, is_day=True)
        days_out.append({
            "name": name,
            "hi": int(round(float(d_max[idx]))),
            "lo": int(round(float(d_min[idx]))),
            "icon": di,
            "label": dl,
        })

    return {
        "current": {
            "temp": temp,
            "code": int(code) if isinstance(code, (int, float)) else 0,
            "is_day": is_day,
            "label": label,
            "icon": icon,
            "wind": wind,
        },
        "today_hi": today_hi,
        "today_lo": today_lo,
        "sunrise": sunrise,
        "sunset": sunset,
        "hourly": picked_hr,
        "daily": days_out,
    }


def _coords_match(c1, lat, lon):
    try:
        return abs(float(c1[0]) - float(lat)) < 0.02 and abs(float(c1[1]) - float(lon)) < 0.02
    except (TypeError, ValueError, IndexError):
        return False


def load_cached(lat, lon, max_age=None, cache_path=None, now=None):
    """Betölti az elmentett időjárást, ha az adott koordinátához tartozik.
    max_age=None esetén hálózathiba idejére a lejárat után is visszaadja az utolsót."""
    path = cache_path or default_cache_path()
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(doc, dict) or not _coords_match((doc.get("lat"), doc.get("lon")), lat, lon):
        return None
    ts = doc.get("fetched_at", 0)
    if max_age is not None:
        import time
        age = time.time() - float(ts or 0)
        if age > max_age or age < -300:
            return None
    parsed = parse_open_meteo(doc.get("raw"), now=now)
    if parsed is not None:
        parsed["fetched_at"] = float(ts or 0)
    return parsed


def save_cache(lat, lon, raw, fetched_at=None, cache_path=None):
    import time
    path = cache_path or default_cache_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc = {
        "lat": round(float(lat), 4),
        "lon": round(float(lon), 4),
        "fetched_at": float(time.time() if fetched_at is None else fetched_at),
        "raw": raw,
    }
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".wx-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def fetch_open_meteo(lat, lon, timeout=6, cache_path=None, now=None):
    """Szinkron Open-Meteo lekérés (háttérszálból hívandó). Sikertelenségnél None."""
    import urllib.error
    import urllib.request
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={float(lat):.4f}&longitude={float(lon):.4f}"
        "&current=temperature_2m,weather_code,is_day,wind_speed_10m"
        "&hourly=temperature_2m,weather_code,is_day"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset"
        "&timezone=auto&forecast_days=4"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "pi5-touch-home/0.3"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None
    parsed = parse_open_meteo(raw, now=now)
    if parsed is None:
        return None
    save_cache(lat, lon, raw, cache_path=cache_path)
    return parsed


def demo_weather(mode="1", now=None):
    """Fej nélküli tesztadat a képernyőképekhez (PTH_DEMO_WEATHER=1|offline)."""
    if str(mode).lower() in ("offline", "0", "none", "off"):
        return None
    base = now if isinstance(now, datetime.datetime) else datetime.datetime(2026, 5, 14, 9, 41)
    if getattr(base, "tzinfo", None) is not None:
        base = base.replace(tzinfo=None)
    day0 = base.date()
    hourly_t = []
    hourly_v = []
    hourly_c = []
    hourly_d = []
    sample = [(0, 16, 2, 1), (3, 19, 1, 1), (6, 21, 0, 1), (9, 18, 2, 1),
              (12, 13, 3, 0), (15, 11, 2, 0)]
    for h_off, temp, code, is_d in sample:
        dt = base.replace(minute=0, second=0, microsecond=0) + datetime.timedelta(hours=h_off)
        hourly_t.append(dt.strftime("%Y-%m-%dT%H:%M"))
        hourly_v.append(temp)
        hourly_c.append(code)
        hourly_d.append(is_d)
    raw = {
        "current": {
            "time": base.strftime("%Y-%m-%dT%H:%M"),
            "temperature_2m": 16.4,
            "weather_code": 2,
            "is_day": 1,
            "wind_speed_10m": 11.2,
        },
        "hourly": {
            "time": hourly_t,
            "temperature_2m": hourly_v,
            "weather_code": hourly_c,
            "is_day": hourly_d,
        },
        "daily": {
            "time": [(day0 + datetime.timedelta(days=i)).isoformat() for i in range(4)],
            "weather_code": [2, 1, 61, 3],
            "temperature_2m_max": [21, 23, 18, 20],
            "temperature_2m_min": [11, 12, 10, 9],
            "sunrise": [f"{day0.isoformat()}T05:18"],
            "sunset": [f"{day0.isoformat()}T20:14"],
        },
    }
    return parse_open_meteo(raw, now=base)
