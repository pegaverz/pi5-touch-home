#!/usr/bin/env python3
"""Pi5 Touch Home – időjárás a Home Assistant `weather` entitásaiból (GTK és hálózat nélkül).

sources()   – a ház időjárásai, elöl az otthoni helyé
pick()      – melyik a forrás: a gazda döntése, vagy magától az első működő
view()      – amit az óra mutat a pillanatképből: felirat, hőfok, ég; None, ha nincs mit
hours(), days() – az előrejelzés a részletablakhoz

Név, szolgáltató vagy nyelv nem dönthet. Ami a forrásból hiányzik, az None marad, és a felületről kimarad.
"""
import math
import re
from datetime import datetime, timedelta

import ha_model as model
from ha_temps import convert

OFF = "-"                        # a gazda döntése: ne mutassa
LOST_S = 2 * 3600                # ennél régebben megszakadt kapcsolatnál az időjárás eltűnik
DAILY, HOURLY, TWICE_DAILY = 1, 2, 4                     # supported_features
CURVE_H, DAYS = 12, 5
NEAR_DEG = 0.06                  # ennyire egyező koordináta számít az otthoninak
NONE = ("unavailable", "unknown", None, "")

# állapot → (felirat, borultság, eső, hó, köd, villám)
CONDITIONS = {
    "sunny": ("Derült", 0, 0, 0, 0, 0),
    "clear-night": ("Derült", 0, 0, 0, 0, 0),
    "partlycloudy": ("Részben felhős", 0.46, 0, 0, 0, 0),
    "cloudy": ("Felhős", 0.92, 0, 0, 0, 0),
    "fog": ("Köd", 0, 0, 0, 1, 0),
    "rainy": ("Eső", 1, 0.62, 0, 0, 0),
    "pouring": ("Erős eső", 1, 1, 0, 0, 0),
    "snowy": ("Havazás", 1, 0, 0.9, 0, 0),
    "snowy-rainy": ("Havas eső", 1, 0.4, 0.5, 0, 0),
    "hail": ("Jégeső", 1, 0.8, 0.2, 0, 0),
    "lightning": ("Villámlás", 0.95, 0, 0, 0, 1),
    "lightning-rainy": ("Zivatar", 1, 0.8, 0, 0, 1),
    "windy": ("Szeles", 0.2, 0, 0, 0, 0),
    "windy-variant": ("Szeles, felhős", 0.8, 0, 0, 0, 0),
    "exceptional": ("Rendkívüli idő", 0.9, 0, 0, 0, 0),
}
CLEAR = (0, 0, 0, 0, 0)


def text_of(state):
    """Egy állapot felirata; ismeretlennél üres."""
    return CONDITIONS.get(state, ("",))[0]


def works(st):
    return st is not None and st.get("state") not in NONE


# ------------------------------------------------------------------ a forrás
def _is_home(reg, dev, name, home):
    """Az otthoni helyé-e: a gyári időjárás azonosítója „home”, másoké a koordinátát hordozza, vagy a neve az
    otthoné a HA beállításában. `home`: (szélesség, hosszúság, név), bármelyik lehet None."""
    uid = str(reg.get("unique_id") or "")
    if uid == "home":
        return True
    lat, lon, title = home
    found = [float(n) for n in re.findall(r"(?<![\d.])-?\d{1,3}\.\d+", uid)]
    if lat is not None and lon is not None and any(
            abs(abs(a) - abs(lat)) < NEAR_DEG and abs(abs(b) - abs(lon)) < NEAR_DEG
            for a, b in zip(found, found[1:], strict=False)):
        return True
    names = (name, reg.get("name"), reg.get("original_name"), dev.get("name_by_user"), dev.get("name"))
    return bool(title) and title in names


def sources(states, entities, devices, home=(None, None, None)):
    """[{key, id, name}] a HA sorrendjében, elöl az otthoni hely időjárásai. Ami a HA-ban el van rejtve, a végén."""
    regs = {r.get("entity_id"): (i, r) for i, r in enumerate(entities)}
    devs = {d.get("id"): d for d in devices}
    rows = []
    for n, (eid, st) in enumerate(states.items()):
        if model.domain_of(eid) != "weather":
            continue
        i, reg = regs.get(eid, (len(regs) + n, {}))
        dev = devs.get(reg.get("device_id"), {})
        name = str(model.attrs_of(st).get("friendly_name") or reg.get("name") or reg.get("original_name") or eid)
        rows.append((bool(reg.get("hidden_by")), not _is_home(reg, dev, name, home), i,
                     {"key": f"r:{reg['id']}" if reg.get("id") else f"e:{eid}", "id": eid, "name": name}))
    return [r[3] for r in sorted(rows, key=lambda r: r[:3])]


def pick(rows, choice, get):
    """A forrás entitása vagy None. `choice`: üres (magától), OFF, vagy egy forrás kulcsa; ha az már nincs meg a
    HA-ban, úgy számít, mintha nem volna megadva."""
    if choice == OFF or not rows:
        return None
    for r in rows:
        if r["key"] == choice:
            return r["id"]
    return next((r["id"] for r in rows if works(get(r["id"]))), rows[0]["id"])


def kinds(st):
    """Milyen előrejelzést kell kérni a forrástól: {"hourly": …, "daily": …}, ami nincs, az kimarad."""
    have = model.number(model.attrs_of(st).get("supported_features"))
    have = int(have) if have is not None else 0
    out = {"hourly": "hourly"} if have & HOURLY else {}
    if have & (DAILY | TWICE_DAILY):
        out["daily"] = "daily" if have & DAILY else "twice_daily"
    return out


# ------------------------------------------------------------------ amit az óra mutat
def degrees(v):
    """Egész fok valódi mínuszjellel: „−1°”; None: üres."""
    return "" if v is None else f"{round_half(v)}°".replace("-", "−")


def round_half(v):
    return math.floor(v + 0.5)


def view(snap, now):
    """Az időjárás a kliens pillanatképéből, vagy None, ha nincs mit mutatni. `now`: monotonikus idő.

    temp: a kiírt hőfok (a kinti hőmérőé, ha van értéke, különben a forrásé), temp_from: kié; sky: (borultság, eső,
    hó, köd, villám). Ha a forrás nem elérhető, csak az élő kinti hőfok marad, tiszta éggel."""
    w = snap.get("weather") or {}
    lost = w.get("lost")
    if not w.get("source") or (lost is not None and now - lost > LOST_S):
        return None
    unit, st = snap["temps"]["unit"], w["state"]
    out = {"state": None, "text": "", "sky": CLEAR, "temp": None, "temp_from": "", "unit": unit, "attrs": {}, "kinds": {}}
    if works(st):
        a = model.attrs_of(st)
        cond = CONDITIONS.get(st["state"])
        out.update(state=st["state"], attrs=a, kinds=kinds(st), temp=house_degree(a, "temperature", unit), temp_from=w["name"])
        if cond is not None:
            out.update(text=cond[0], sky=cond[1:])
    meter = snap["temps"]["items"].get(snap["temps"]["outside"])
    if meter is not None and meter["value"] is not None:
        out.update(temp=meter["value"], temp_from=meter["full"])
    return out if out["state"] is not None or out["temp"] is not None else None


def house_degree(a, name, unit, own=None):
    """Egy hőfok a ház egységében; `own`: a mező saját egysége, ha nem az `a` mondja meg."""
    v = model.number(a.get(name))
    return convert(v, own or a.get("temperature_unit") or unit, unit)


# ------------------------------------------------------------------ előrejelzés
def _when(item):
    """(helyi idő, a napja). A napi előrejelzés éjféli időpontja a saját napját jelenti, bármilyen zónában áll."""
    try:
        t = datetime.fromisoformat(str(item.get("datetime")))
    except ValueError:
        return None, None
    day = t.date() if (t.hour, t.minute) == (0, 0) else t.astimezone().date()
    return t.astimezone(), day


def hours(items, now, live, own, unit):
    """A következő 12 óra: [(„most” vagy óra, hőfok)]; az első a mostani hőfok, ha van. Háromnál kevesebb pontból
    nincs görbe: üres. `own`: a forrás egysége, `unit`: a házé."""
    out = [("most", live)] if live is not None else []
    end = now + timedelta(hours=CURVE_H)
    for it in items or ():
        t, _day = _when(it)
        v = house_degree(it, "temperature", unit, own)
        if t is not None and v is not None and now < t <= end and len(out) < CURVE_H:
            out.append((str(t.hour), v))
    return out if len(out) > 2 else []


def days(items, own, unit):
    """{nap: {high, low, state, rain}} a napi vagy a félnapos előrejelzésből; a félnaposnál a nappal adja a
    legmagasabbat és a feliratot, az éjszaka a legalacsonyabbat."""
    out = {}
    for it in items or ():
        _t, day = _when(it)
        if day is None:
            continue
        d = out.setdefault(day, {"high": None, "low": None, "state": None, "rain": None})
        high, low = house_degree(it, "temperature", unit, own), house_degree(it, "templow", unit, own)
        rain, night = model.number(it.get("precipitation_probability")), it.get("is_daytime") is False
        if night:
            high, low = None, high if low is None else low
        d["high"] = high if d["high"] is None else d["high"]
        d["low"] = low if d["low"] is None else d["low"]
        if d["state"] is None or (not night and "is_daytime" in it):
            d["state"] = it.get("condition")
        d["rain"] = max((v for v in (d["rain"], rain) if v is not None), default=None)
    return out


def rain_chance(hourly, by_day, now):
    """A csapadék esélye százalékban: a következő 12 óráé, különben a mai napé; None, ha a forrás nem adja."""
    end = now + timedelta(hours=CURVE_H)
    soon = [model.number(it.get("precipitation_probability")) for it in hourly or ()
            if (t := _when(it)[0]) is not None and now - timedelta(hours=1) < t <= end]
    soon = [v for v in soon if v is not None]
    return max(soon) if soon else (by_day.get(now.date()) or {}).get("rain")


def moon_word(phase):
    """A hold állapota szóval; `phase`: radián, 0 újhold, π telihold."""
    f = phase / (2 * math.pi)
    return "újhold" if f < 0.03 or f > 0.97 else "telihold" if abs(f - 0.5) < 0.03 else "növekvő hold" if f < 0.5 else "fogyó hold"
