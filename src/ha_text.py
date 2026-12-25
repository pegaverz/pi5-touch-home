#!/usr/bin/env python3
"""Pi5 Touch Home – az Otthon gomb és ablak szövegei, ikonjai és koppintásai (GTK nélkül).

Bemenete a ha_client pillanatképe, illetve egy csempe élő értékei (ha_model.live).
"""
import ha_model as model

NO_LINK = "Nincs kapcsolat"
NO_LINK_LONG = "Nincs kapcsolat a Home Assistanttal"
ALARM_NAMES = {"water": "Víz", "smoke": "Füst", "gas": "Gáz"}
ALARM_CALM = {"water": "Száraz", "smoke": "Rendben", "gas": "Rendben"}
CONFIRM_KINDS = frozenset({"lock", "gate"})      # csak második, megerősítő koppintásra

ICONS = {
    "light": "ha_lamp", "outlet": "ha_plug", "switch": "ha_switch", "climate": "ha_climate",
    "cover": "ha_cover", "gate": "ha_gate", "fan": "ha_fan", "humidifier": "ha_drop",
    "vacuum": "ha_vacuum", "temperature": "ha_temp", "humidity": "ha_drop", "door": "ha_door",
    "window": "ha_window", "water": "ha_leak", "smoke": "ha_smoke", "gas": "ha_flame",
    "lock": "ha_lock", "media_player": "app_music", "siren": "ha_bell", "valve": "ha_leak",
    "water_heater": "ha_climate", "lawn_mower": "ha_vacuum", "input_boolean": "ha_switch",
    "remote": "ha_switch", "automation": "ha_run", "script": "ha_run", "scene": "ha_run",
    "button": "ha_run", "input_button": "ha_run",
}
# Bekapcsolt (világos) csempén az ikon színe, fajta szerint
ICON_COLORS = {"light": "#b87400", "climate": "#d2542c", "water_heater": "#d2542c", "fan": "#1b7f95",
               "humidifier": "#2474c6"}
ICON_ON = "#1f8a5b"

FAILED = {
    "offline": NO_LINK_LONG,
    "rejected": "{name}: a Home Assistant elutasította",
    "timeout": "{name}: nem válaszol",
    "unavailable": "{name}: most nem érhető el",
}


def hu(v, digits=1):
    """Magyar tizedesvessző, valódi mínuszjel."""
    s = f"{abs(v):.{digits}f}"
    return ("−" if v < 0 and float(s) else "") + s.replace(".", ",")


def lights(n):
    return f"{n} lámpa ég" if n else "Minden lámpa le"


# ------------------------------------------------------------------ a gomb
def _open_noun(items):
    kinds = {i["kind"] for i in items}
    return "ajtó" if kinds == {"door"} else "ablak" if kinds == {"window"} else "ajtó, ablak"


def bar_label(snap):
    """A gomb élő szövege: (eleje, név, vége, figyelmeztető-e). Ha nem fér ki, csak a név rövidül."""
    if snap["status"] == "connecting":
        return "", "Kapcsolódás…", "", False
    if snap["status"] != "connected":
        return "", NO_LINK, "", False
    s = snap["summary"]
    if s["alarms"]:
        if len(s["alarms"]) > 1:
            return "", f"{len(s['alarms'])} riasztás", "", True
        a = s["alarms"][0]
        return f"{ALARM_NAMES[a['kind']]}: ", a["name"], "", True
    if s["open"]:
        if len(s["open"]) > 1:
            return f"{len(s['open'])} ", _open_noun(s["open"]), " nyitva", True
        return "", s["open"][0]["name"], " nyitva", True
    return "", lights(s["lights_on"]), "", False


def shorten(parts, fits):
    """A legfeljebb `fits(szöveg)` szerint elférő szöveg: a név végéből vág, a többi megmarad."""
    head, name, tail = parts
    if fits(head + name + tail):
        return head + name + tail
    lo, hi = 0, len(name)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(f"{head}{name[:mid].rstrip()}…{tail}"):
            lo = mid
        else:
            hi = mid - 1
    return f"{head}{name[:lo].rstrip()}…{tail}"


# ------------------------------------------------------------------ a szobák és az összegző sor
def room_sub(room):
    """Szoba alcíme: hőfok és égő lámpák; ha egyik sincs, az eszközök száma."""
    parts = []
    if room["temperature"] is not None:
        parts.append(f"{hu(room['temperature'])}°")
    if room["lights_on"]:
        parts.append(f"{room['lights_on']} lámpa ég")
    return ", ".join(parts) or f"{len(room['tiles'])} eszköz"


def house_sub(summary):
    n = summary["lights_on"]
    return f"{n} lámpa ég a házban" if n else "Minden lámpa le"


def headline(snap, room=None):
    """Az összegző sor. `room`: a szoba neve, vagy None a Kedvenceknél."""
    if snap["status"] == "connecting":
        return "Kapcsolódás…"
    if snap["status"] != "connected":
        return NO_LINK_LONG
    if room is not None:
        return room
    s = snap["summary"]
    if s["alarms"]:
        return ", ".join(f"{ALARM_NAMES[a['kind']]}: {a['name']}" for a in s["alarms"])
    if s["open"]:
        return ", ".join(o["name"] for o in s["open"]) + " nyitva"
    return "Minden ajtó és ablak zárva" if s["openings_total"] else "Kedvencek"


# ------------------------------------------------------------------ egy csempe
def _measures(d):
    out = []
    if d.get("temperature") is not None:
        out.append(f"{hu(d['temperature'])}°")
    if d.get("humidity") is not None:
        out.append(f"{round(d['humidity'])}%")
    return ", ".join(out)


def _power(d):
    v = d.get("power")
    if v is None:
        return ""
    return f"{hu(v, 0 if abs(v) >= 10 or v == round(v) else 1)} {d.get('power_unit') or 'W'}"


def _climate(d):
    now, target = d.get("temperature"), (d.get("level") or {}).get("value")
    parts = [f"{hu(now)}°"] if now is not None else []
    if not d["on"]:
        return ", ".join([*parts, "ki"]) if parts else "Ki"
    if target is not None:
        parts.append(f"cél {hu(target)}°")
    return ", ".join(parts) or "Be"


def _cover(d):
    if d["state"] in ("opening", "closing"):
        up = d["state"] == "opening"
        return ("Nyílik" if up else "Záródik") if d["kind"] == "gate" else ("Felmegy" if up else "Lemegy")
    if d["kind"] == "gate":
        return "Zárva" if d["on"] is False else "Nyitva"
    if d["on"] is False:
        return "Lehúzva"
    pos = (d.get("level") or {}).get("value")
    return "Nyitva" if pos is None or pos >= 100 else f"{100 - pos}% lehúzva"


STATES = {
    "vacuum": {"cleaning": "Takarít", "returning": "Visszatér", "docked": "Töltőn", "paused": "Szünetel",
               "idle": "Áll", "error": "Hiba"},
    "lawn_mower": {"mowing": "Nyír", "returning": "Visszatér", "docked": "Töltőn", "paused": "Szünetel",
                   "error": "Hiba"},
    "lock": {"locked": "Zárva", "unlocked": "Nyitva", "open": "Nyitva", "locking": "Zárul",
             "unlocking": "Nyílik", "opening": "Nyílik", "jammed": "Elakadt"},
    "media_player": {"playing": "Szól", "paused": "Szünetel"},
    "valve": {"open": "Nyitva", "closed": "Elzárva", "opening": "Nyílik", "closing": "Záródik"},
}


def is_sensor(d):
    return not d["controllable"]


def tile_state(d):
    """A csempe állapotsora."""
    if not d["available"]:
        return "Nem érhető el"
    kind = d["kind"]
    if d["alarm"]:
        return f"{ALARM_NAMES[d['alarm'][0]]}!"
    if is_sensor(d):
        if kind in ("door", "window"):
            return "Nyitva" if d["open"] else "Zárva"
        if kind in ALARM_CALM:
            return ALARM_CALM[kind]
        return _measures(d) or "Nincs adat"
    if kind in ("cover", "gate"):
        out = _cover(d)
    elif kind == "climate":
        out = _climate(d)
    elif kind in STATES and d["state"] in STATES[kind]:
        out = STATES[kind][d["state"]]
        if d["state"] == "docked" and d.get("battery") is not None:
            out += f", {round(d['battery'])}%"
    elif d["on"] is None:
        out = "Indítás" if kind in model.PRESS_DOMAINS else "Ismeretlen"
    elif not d["on"]:
        out = "Ki"
    elif kind in ("light", "fan") and (d.get("level") or {}).get("value"):
        out = f"{d['level']['value']}%"
    elif kind == "humidifier" and (d.get("level") or {}).get("value"):
        out = ", ".join(x for x in (_measures(d), f"cél {d['level']['value']}%") if x)
    else:
        out = ", ".join(x for x in ("Be", _power(d)) if x)
    return f"{out}, nyitva" if d["open"] else out


def tile_look(d):
    """on (világos) | warn (figyelmeztető) | sensor | off"""
    if d["alarm"]:
        return "warn"
    if is_sensor(d):
        return "warn" if d["open"] and d["available"] else "sensor"
    if d["kind"] == "gate" and d["on"] and d["available"]:
        return "warn"
    return "on" if d["on"] and d["kind"] != "cover" else "off"


def icon(d):
    return ICONS.get(d["kind"], "ha_switch")


def tap_action(d):
    """A koppintás művelete (a ha_client.act neve), vagy None: érzékelő, elérhetetlen eszköz."""
    if is_sensor(d) or not d["available"]:
        return None
    if d["kind"] in ("cover", "gate"):
        return "stop" if d["state"] in ("opening", "closing") else "on" if d["on"] is False else "off"
    return "toggle"


def confirm_text(d):
    """A megerősítésre váró zár vagy kapu állapotsora; None, ha elég egy koppintás."""
    act = tap_action(d)
    if d["kind"] not in CONFIRM_KINDS or act in (None, "stop"):
        return None
    opening = act == "on" if d["kind"] == "gate" else not d["on"]
    return ("Nyitás" if opening else "Zárás") + "? Koppints újra"
