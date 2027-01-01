#!/usr/bin/env python3
"""Pi5 Touch Home – az Otthon gomb és ablak szövegei, ikonjai és koppintásai (GTK nélkül).

Bemenete a ha_client pillanatképe, illetve egy csempe élő értékei (ha_model.live). A detail() mondja meg,
mi legyen egy eszköz részletablakában; a home_detail.py ezt rajzolja ki.
"""
import colorsys

import ha_model as model
import ha_weather

NO_LINK = "Nincs kapcsolat"
NO_LINK_LONG = "Nincs kapcsolat a Home Assistanttal"
ALARM_NAMES = {"water": "Víz", "smoke": "Füst", "gas": "Gáz"}
ALARM_CALM = {"water": "Száraz", "smoke": "Rendben", "gas": "Rendben"}
CONFIRM_KINDS = frozenset({"lock", "gate"})      # mindig csak második, megerősítő koppintásra
DETAIL_KINDS = frozenset({"climate"})            # a sima koppintás is a részletablakot nyitja
NO_LIGHTS = "Nem ég lámpa"
ARRANGE_HINT = "Húzd a csempéket a helyükre"
PART_WORDS = {"light": "ég", "cover": "nyitva", "gate": "nyitva"}      # „1 / 3 ég”; másnál „bekapcsolva”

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

ROOM_ICONS = {
    "mdi:sofa": "room_sofa", "mdi:sofa-single": "room_sofa", "mdi:couch": "room_sofa", "mdi:loveseat": "room_sofa",
    "mdi:television": "room_tv", "mdi:television-classic": "room_tv", "mdi:monitor": "room_tv",
    "mdi:bed": "room_bed", "mdi:bed-empty": "room_bed", "mdi:bed-king": "room_bed",
    "mdi:bed-queen": "room_bed", "mdi:bed-double": "room_bed", "mdi:bed-single": "room_bed", "mdi:bunk-bed": "room_bed",
    "mdi:stove": "room_stove", "mdi:oven": "room_stove", "mdi:fireplace": "room_stove", "mdi:microwave": "room_stove",
    "mdi:silverware": "room_kitchen", "mdi:silverware-fork-knife": "room_kitchen", "mdi:chef-hat": "room_kitchen",
    "mdi:pot-steam": "room_kitchen", "mdi:countertop": "room_kitchen", "mdi:fridge": "room_kitchen",
    "mdi:spoon-sugar": "room_spoon", "mdi:food": "room_spoon", "mdi:coffee": "room_spoon", "mdi:kettle": "room_spoon",
    "mdi:bathtub": "room_bath", "mdi:hot-tub": "room_bath",
    "mdi:shower": "room_shower", "mdi:shower-head": "room_shower", "mdi:water": "room_shower",
    "mdi:toilet": "room_toilet", "mdi:paper-roll": "room_toilet",
    "mdi:sink": "room_sink", "mdi:faucet": "room_sink", "mdi:hand-wash": "room_sink",
    "mdi:door": "room_door", "mdi:door-open": "room_door", "mdi:door-closed": "room_door", "mdi:door-sliding": "room_door",
    "mdi:door-sliding-lock": "room_door_lock", "mdi:door-closed-lock": "room_door_lock", "mdi:lock": "room_door_lock",
    "mdi:human-child": "room_child", "mdi:baby": "room_child", "mdi:baby-carriage": "room_child",
    "mdi:teddy-bear": "room_child", "mdi:toy-brick": "room_child",
    "mdi:human-male-female": "room_people", "mdi:account-group": "room_people", "mdi:account-multiple": "room_people",
    "mdi:home-group": "room_people",
    "mdi:account": "room_person", "mdi:human-male": "room_person", "mdi:human-female": "room_person", "mdi:human": "room_person",
    "mdi:google-street-view": "room_street", "mdi:walk": "room_street", "mdi:map-marker": "room_street", "mdi:compass": "room_street",
    "mdi:server": "room_server", "mdi:server-network": "room_server", "mdi:nas": "room_server",
    "mdi:router-wireless": "room_server", "mdi:rack": "room_server", "mdi:lan": "room_server",
    "mdi:debug-step-over": "room_step", "mdi:stairs": "room_step", "mdi:stairs-up": "room_step",
    "mdi:stairs-down": "room_step", "mdi:ladder": "room_step",
    "mdi:ab-testing": "room_lab", "mdi:flask": "room_lab", "mdi:test-tube": "room_lab", "mdi:beaker": "room_lab",
    "mdi:table-chair": "room_dining", "mdi:table-furniture": "room_dining", "mdi:chair-school": "room_dining",
    "mdi:desk": "room_desk", "mdi:laptop": "room_desk", "mdi:briefcase": "room_desk",
    "mdi:desktop-classic": "room_desk", "mdi:chair-rolling": "room_desk",
    "mdi:garage": "room_garage", "mdi:garage-variant": "room_garage", "mdi:garage-open": "room_garage",
    "mdi:car": "room_car", "mdi:car-side": "room_car", "mdi:bike": "room_car", "mdi:moped": "room_car",
    "mdi:flower": "room_garden", "mdi:tree": "room_garden", "mdi:pine-tree": "room_garden",
    "mdi:grass": "room_garden", "mdi:sprout": "room_garden", "mdi:leaf": "room_garden", "mdi:yard": "room_garden",
    "mdi:balcony": "room_balcony", "mdi:fence": "room_balcony", "mdi:gate": "room_balcony", "mdi:patio-heater": "room_balcony",
    "mdi:sun-umbrella": "room_terrace", "mdi:grill": "room_terrace", "mdi:campfire": "room_terrace", "mdi:table-picnic": "room_terrace",
    "mdi:pool": "room_pool", "mdi:waves": "room_pool", "mdi:sauna": "room_pool",
    "mdi:washing-machine": "room_laundry", "mdi:tumble-dryer": "room_laundry", "mdi:iron": "room_laundry",
    "mdi:wardrobe": "room_closet", "mdi:hanger": "room_closet", "mdi:dresser": "room_closet", "mdi:closet": "room_closet",
    "mdi:archive": "room_storage", "mdi:package-variant": "room_storage", "mdi:warehouse": "room_storage",
    "mdi:shelves": "room_storage",
    "mdi:home-roof": "room_attic", "mdi:roofing": "room_attic", "mdi:home-floor-a": "room_attic",
    "mdi:home-floor-b": "room_basement", "mdi:home-floor-negative-1": "room_basement",
    "mdi:tools": "room_tools", "mdi:hammer-wrench": "room_tools", "mdi:hammer-screwdriver": "room_tools",
    "mdi:wrench": "room_tools", "mdi:screwdriver": "room_tools", "mdi:saw-blade": "room_tools",
    "mdi:dumbbell": "room_gym", "mdi:weight-lifter": "room_gym", "mdi:run": "room_gym", "mdi:yoga": "room_gym",
    "mdi:book-open-page-variant": "room_book", "mdi:bookshelf": "room_book", "mdi:library": "room_book", "mdi:book": "room_book",
    "mdi:music": "room_music", "mdi:piano": "room_music", "mdi:guitar-acoustic": "room_music", "mdi:speaker": "room_music",
    "mdi:gamepad-variant": "room_game", "mdi:controller": "room_game", "mdi:dice-multiple": "room_game",
    "mdi:paw": "room_pet", "mdi:dog": "room_pet", "mdi:cat": "room_pet", "mdi:fish": "room_pet",
    "mdi:weather-sunny": "room_sun", "mdi:window-open-variant": "room_sun", "mdi:blinds": "room_sun", "mdi:lightbulb": "room_sun",
    "mdi:home": "room_home", "mdi:home-floor-0": "room_home", "mdi:home-floor-1": "room_home",
    "mdi:home-floor-2": "room_home", "mdi:floor-plan": "room_home",
}


def room_icon(mdi_name):
    """A HA-ban a szobához beállított ikon neve; hiányzó vagy ismeretlen esetén semleges szobaikon (névből nem találgat)."""
    if not isinstance(mdi_name, str):
        return "room_default"
    key = mdi_name.strip().casefold()
    if not key:
        return "room_default"
    hit = ROOM_ICONS.get(key)
    if hit is not None:
        return hit
    if key.endswith("-outline"):
        hit = ROOM_ICONS.get(key[:-8])
        if hit is not None:
            return hit
    return "room_default"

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
    return f"{n} lámpa ég" if n else NO_LIGHTS


def full_name(item):
    """Egy összegzett elem neve a szobával együtt."""
    return f"{item['place']} · {item['name']}" if item.get("place") else item["name"]


def _head(item):
    return f"{item['place']} · " if item.get("place") else ""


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
        return f"{ALARM_NAMES[a['kind']]}: {_head(a)}", a["name"], "", True
    if s["open"]:
        if len(s["open"]) > 1:
            return f"{len(s['open'])} ", _open_noun(s["open"]), " nyitva", True
        return _head(s["open"][0]), s["open"][0]["name"], " nyitva", True
    return "", lights(s["lights_on"]), "", False


def shorten(parts, fits):
    """A legfeljebb `fits(szöveg)` szerint elférő szöveg: a név végéből vág, a többi megmarad (ha a szoba
    neve is túl hosszú, akkor abból is)."""
    head, name, tail = parts
    if fits(head + name + tail):
        return head + name + tail
    if head and not fits(f"{head}{name[:1]}…{tail}"):
        head, name = "", head + name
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
    return f"{n} lámpa ég a házban" if n else NO_LIGHTS


def outside(snap, now):
    """A mostani kinti hőfok szövege: a kinti hőmérőé tizeddel, különben ugyanaz, ami az órán áll; None, ha nincs.
    `now`: monotonikus idő."""
    meter = snap["temps"]["items"].get(snap["temps"]["outside"])
    if meter is not None and meter["value"] is not None:
        return f"{hu(meter['value'])}°"
    w = ha_weather.view(snap, now)
    return ha_weather.degrees(w["temp"]) or None if w is not None else None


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
        return ", ".join(f"{ALARM_NAMES[a['kind']]}: {full_name(a)}" for a in s["alarms"])
    if s["open"]:
        return ", ".join(full_name(o) for o in s["open"]) + " nyitva"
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


def waiting(d):
    """Be van kapcsolva, de a saját jelzése szerint éppen nem dolgozik."""
    return bool(d["on"]) and d.get("action") in ("idle", "off")


def _climate(d):
    now, target = d.get("temperature"), (d.get("level") or {}).get("value")
    parts = [f"{hu(now)}°"] if now is not None else []
    if not d["on"]:
        return ", ".join([*parts, "ki"]) if parts else "Ki"
    if waiting(d):
        words = ", ".join([*parts, MODES.get(d["state"], "be").lower(), "vár"])
        return words[:1].upper() + words[1:]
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


def part_text(d):
    """Csoportnál, ha csak a tagok egy része van bekapcsolva: „1 / 3 ég”; különben üres."""
    n, on = len(d["members"]), sum(1 for m in d["members"] if m["on"])
    return f"{on} / {n} {PART_WORDS.get(d['kind'], 'bekapcsolva')}" if 0 < on < n else ""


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
    if part_text(d) and d["state"] not in ("opening", "closing"):
        return part_text(d)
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


def tile_name(d, everywhere):
    """A csempe neve. `everywhere`: a Kedvencek között, ahol a szoba neve az alsó sorban áll."""
    return d["name"] if everywhere else d["short"]


def tile_parts(d, state, everywhere):
    """A csempe alsó sora három részben (eleje, szoba, vége), a shorten() vágja a szélességére: „Konyha, 63%”. Ha az
    eszköz nevében már benne van a szobáé, nem ismétlődik."""
    if not everywhere or not d["place"]:
        return "", state, ""
    return "", d["place"], f", {state[:1].lower()}{state[1:]}" if state else ""


def sensor_value(d):
    """Egy érzékelő csempéjének nagy értéke, és hogy szám-e."""
    text = tile_state(d)
    return text, d["available"] and not d["alarm"] and text == _measures(d)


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
    """A koppintás művelete (a ha_client.act neve; „detail”: a részletablak), vagy None: elérhetetlen."""
    if is_sensor(d):
        return "detail"
    if not d["available"]:
        return None
    if d["kind"] in DETAIL_KINDS:
        return "detail"
    if d["kind"] in ("cover", "gate"):
        return "stop" if d["state"] in ("opening", "closing") else "on" if d["on"] is False else "off"
    return "toggle"


def ask_text(d, action):
    """A megerősítő kérdés ehhez a művelethez, vagy None, ha nem kell kérdezni. Egy csoport akkor is
    kérdez, ha csak az egyik tagja kér megerősítést."""
    if action in (None, "stop", "pause", "detail") or not any(
            x["confirm"] or x["kind"] in CONFIRM_KINDS for x in (d, *d.get("members", ()))):
        return None
    kind = d["kind"]
    on = not d["on"] if action == "toggle" else action == "on"
    if kind in model.PRESS_DOMAINS:
        return "Indítás?"
    if kind in ("lock", "gate", "valve"):
        return "Nyitás?" if on else "Zárás?"
    if kind == "cover":
        return "Felhúzás?" if on else "Lehúzás?"
    if kind in ("vacuum", "lawn_mower"):
        return "Indítás?" if on else "Vissza a töltőre?"
    return "Bekapcsolás?" if on else "Kikapcsolás?"


def confirm_text(d):
    """A megerősítésre váró csempe állapotsora; None, ha elég egy koppintás."""
    ask = ask_text(d, tap_action(d))
    return f"{ask} Koppints újra" if ask else None


# ------------------------------------------------------------------ a részletablak
MODES = {"off": "Ki", "heat": "Fűtés", "cool": "Hűtés", "heat_cool": "Fűtés-hűtés", "auto": "Automata",
         "dry": "Szárítás", "fan_only": "Szellőzés"}
# A lámpának küldött tiszta (színezet, telítettség) értékek:
COLORS = ((0, 100), (28, 100), (120, 100), (230, 100), (275, 95), (325, 75))
# A képernyőn látszó visszafogott pöttyök (a piros valódi piros, a többi változatlan):
COLOR_LOOK = ((226, 44, 44), (255, 148, 26), (106, 255, 77), (51, 146, 255), (171, 89, 255), (255, 102, 191))
COLOR_MATCH_DEG = 20
KELVIN_LOOK = ((2000, (255, 180, 92)), (2700, (255, 200, 124)), (3500, (255, 222, 170)), (4500, (255, 241, 216)),
               (6500, (227, 239, 255)))
POSITION_KINDS = frozenset({"cover"})            # a kapu csúszkája kikerülné a megerősítést


def kelvin_rgb(k):
    """Egy fehér árnyalat színe a képernyőn."""
    if k <= KELVIN_LOOK[0][0]:
        return KELVIN_LOOK[0][1]
    for (a, ca), (b, cb) in zip(KELVIN_LOOK, KELVIN_LOOK[1:], strict=False):
        if k <= b:
            t = (k - a) / (b - a)
            return tuple(round(x + (y - x) * t) for x, y in zip(ca, cb, strict=True))
    return KELVIN_LOOK[-1][1]


def hs_rgb(h, s):
    return tuple(round(v * 255) for v in colorsys.hsv_to_rgb((h % 360) / 360, min(100, s) / 100, 1.0))


def _hue_dist(a, b):
    d = (a - b) % 360
    return min(d, 360 - d)


def _swatches(d):
    """[(művelet, érték, szín, kiválasztva)]: fehérek, színek."""
    whites, colors = [], []
    now, lit = d.get("kelvin"), d["on"]
    ks = d.get("whites") or []
    near = min(ks, key=lambda k: abs(1e6 / k - 1e6 / now)) if ks and now and lit else None
    for k in ks:
        whites.append(("kelvin", k, kelvin_rgb(k), k == near))
    if d.get("colors"):
        hs = d.get("hs") if lit else None
        near_c = None
        if hs is not None and hs[1] > 30:
            cand = min(COLORS, key=lambda c: _hue_dist(hs[0], c[0]))
            if _hue_dist(hs[0], cand[0]) <= COLOR_MATCH_DEG:
                near_c = cand
        for send, look in zip(COLORS, COLOR_LOOK, strict=True):
            colors.append(("hs", send, look, send == near_c))
    return whites, colors


def level_share(d):
    """Egyetlen lámpa fényereje (0–1); ami nem szabályozható, teljes erővel ég."""
    lv = d.get("level")
    return lv["value"] / 100 if lv and lv["action"] == "brightness" and lv["value"] is not None else 1.0


def light_share(d):
    """Mennyire világít egy bekapcsolt eszköz csempéje (0–1): a lámpa a fényereje szerint, minden más teljesen. Ha egy
    csoportnak csak egy része ég, az arányosan gyengébb."""
    share = level_share(d)
    n, on = len(d["members"]), sum(1 for m in d["members"] if m["on"])
    return max(0.0, min(1.0, share * on / n if 0 < on < n else share))


def unreported(d):
    """Egy szabályozható lámpa már bekapcsoltnak látszik, de a fényerejét és a színét még nem jelentette."""
    lv = d.get("level")
    return bool(lv and lv["action"] == "brightness" and lv["value"] is None and not d.get("kelvin") and not d.get("hs"))


def _power_buttons(d, on="Be", off="Ki"):
    return [("on", None, on, d["on"] is True), ("off", None, off, d["on"] is False)]


def _switch_buttons(d):
    """A lenti gombsor: [(művelet, érték, felirat, kiválasztva)]."""
    kind = d["kind"]
    if kind in model.PRESS_DOMAINS:
        return [("on", None, "Indítás", False)]
    if kind in ("cover", "gate", "valve"):
        words = {"cover": ("Fel", "Megáll", "Le"), "gate": ("Nyitás", "Megáll", "Zárás"),
                 "valve": ("Nyitás", "Megáll", "Zárás")}[kind]
        return [(a, None, w, False) for a, w in zip(("on", "stop", "off"), words, strict=True) if a in d["can"]]
    if kind == "vacuum":
        words = {"on": "Indítás", "pause": "Szünet", "off": "Vissza a töltőre"}
        return [(a, None, words[a], a == "pause" and d["state"] == "paused" or a == "on" and d["on"] is True)
                for a in d["can"]]
    if kind == "lawn_mower":
        return _power_buttons(d, "Indítás", "Vissza a töltőre")
    if kind == "lock":
        return [("on", None, "Nyitás", d["on"] is True), ("off", None, "Zárás", d["on"] is False)]
    return _power_buttons(d)


def slider(d):
    """A függőleges csúszka: {min, max, step, value, top (felülről tölt)}, vagy None. A redőnyé a lehúzás
    mértéke, a Home Assistant viszont a nyitottságot számolja: ott 100 a nyitott."""
    lv = d.get("level")
    if lv is None or lv["action"] not in ("brightness", "percentage", "position"):
        return None
    if lv["action"] == "position":
        if d["kind"] not in POSITION_KINDS:
            return None
        return {"min": 0, "max": 100, "step": 1, "value": 100 - lv["value"], "top": True}
    value = lv["value"] if lv["value"] is not None else 100 if d["on"] else 0
    return {"min": 0, "max": 100, "step": lv["step"], "value": value, "top": False}


def slider_level(d, value):
    """A csúszka állásából a `level` művelet értéke."""
    return 100 - value if d["level"]["action"] == "position" else value


def slider_text(d, value):
    if d["level"]["action"] == "position":
        return "Nyitva" if value <= 0 else "Lehúzva" if value >= 100 else f"{round(value)}%"
    return f"{round(value)}%" if value > 0 else "Ki"


def _slider_hint(d, value):
    if d["level"]["action"] != "position":
        return ""
    if d["state"] in ("opening", "closing"):
        return _cover(d)
    return "lehúzva" if 0 < value < 100 else ""


def target_text(d, value):
    return f"{hu(value)}°" if d["level"]["action"] == "temperature" else f"{round(value)}%"


def _battery(d):
    return f"Elem: {round(d['battery'])}%" if d.get("battery") is not None else ""


def _sensor_view(d):
    lines = []
    if d["alarm"] or d["kind"] in ("door", "window", *ALARM_CALM):
        big = tile_state(d)
        if d.get("temperature") is not None:
            lines.append(f"Hőmérséklet: {hu(d['temperature'])}°")
    elif d.get("temperature") is not None:
        big = f"{hu(d['temperature'])}°"
    elif d.get("humidity") is not None:
        return f"{round(d['humidity'])}%", [x for x in ("Páratartalom", _battery(d)) if x]
    else:
        big = "Nincs adat"
    if d.get("humidity") is not None:
        lines.append(f"Páratartalom: {round(d['humidity'])}%")
    return big, [x for x in (*lines, _battery(d)) if x]


def detail(d, value=None):
    """Egy eszköz részletablaka. `value`: a csúszka vagy a cél most húzott, még vissza nem igazolt értéke.

    big, lines  – a nagy érték és az alatta lévő sorok
    slider      – lásd slider(); target: {value, min, max, step} a − / + gombokhoz
    whites, colors, modes, buttons – [(művelet, érték, felirat vagy szín, kiválasztva)]
    extras      – az eszköz további kapcsolói; members: egy csoport tagjai
    confirm     – a megerősítés kapcsolója, None, ahol nincs"""
    out = {"big": "Nem érhető el", "lines": [], "slider": None, "target": None, "whites": [], "colors": [],
           "modes": [], "buttons": [], "extras": d["extras"], "members": d["members"], "confirm": None,
           "color_picker": d.get("color_picker")}
    if is_sensor(d):
        if d["available"]:
            out["big"], out["lines"] = _sensor_view(d)
        return out
    if d["kind"] not in CONFIRM_KINDS:
        out["confirm"] = d["confirm"]
    if not d["available"]:
        return out
    kind, lv = d["kind"], d.get("level")
    out["buttons"] = _switch_buttons(d)
    sl = out["slider"] = slider(d)
    if sl is not None:
        if value is not None:
            sl["value"] = value
        out["big"] = slider_text(d, sl["value"])
        out["lines"] = [x for x in (_slider_hint(d, sl["value"]), part_text(d)) if x]
        if kind == "light":
            out["whites"], out["colors"] = _swatches(d)
        return out
    out["big"] = tile_state({**d, "battery": None, "power": None, "open": []})
    if kind == "light":
        out["whites"], out["colors"] = _swatches(d)
    elif kind == "climate":
        out["buttons"] = []
        out["modes"] = [("mode", m, MODES.get(m, m), m == d["state"])
                        for m in sorted(d["modes"], key=lambda m: m == "off")]
        now = d.get("temperature")
        out["lines"] = [f"Most {hu(now)}° van"] if now is not None else []
        if lv is not None:
            out["target"] = {**lv, "value": lv["value"] if value is None else value}
            out["big"] = target_text(d, out["target"]["value"])
        elif d.get("range"):
            out["big"] = f"{hu(d['range'][0])}–{hu(d['range'][1])}°"
        else:
            out["big"] = MODES.get(d["state"], "Be" if d["on"] else "Ki")
    elif kind == "humidifier":
        now = d.get("humidity")
        out["lines"] = [f"Most {round(now)}% a páratartalom"] if now is not None else []
        if lv is not None:
            out["target"] = {**lv, "value": lv["value"] if value is None else value}
            out["big"] = target_text(d, out["target"]["value"])
        else:
            out["big"] = "Be" if d["on"] else "Ki"
    elif kind in ("vacuum", "lawn_mower"):
        out["lines"] = [f"Akkumulátor: {round(d['battery'])}%"] if d.get("battery") is not None else []
    else:
        power = _power(d)
        out["lines"] = [x for x in (f"Fogyasztás most: {power}" if power else "", _battery(d)) if x]
    return out


def detail_shape(v):
    """Ami változásakor a részletablakot újra kell építeni; az értékek helyben frissülnek."""
    return (v["slider"] is None, v["target"] is None, v["confirm"] is None, v["color_picker"] is None,
            *(tuple((a, str(b)) for a, b, _c, _on in v[k]) for k in ("whites", "colors", "modes", "buttons")),
            *(tuple(e["entity_id"] for e in v[k]) for k in ("extras", "members")))


def stepped(target, up):
    """A cél a következő lépésen, a határok közt."""
    step = target["step"] or 1
    v = round((target["value"] + (step if up else -step)) / step) * step
    return round(max(target["min"], min(target["max"], v)), 2)
