#!/usr/bin/env python3
"""Pi5 Touch Home – a Home Assistant entitásaiból csempék (GTK és hálózat nélkül).

Egy eszköz = egy csempe. A build() a három nyilvántartásból és az állapotokból kiválogatja, mi
látsszon, eszközönként összefogja, szobákba rendezi és elnevezi; a live() egy csempe pillanatnyi
értékeit adja; a favorites() a kedvenceket, a summary() a ház összegzését számolja; a plan() egy
kattintásból Home Assistant szolgáltatáshívást és a várt új állapotot készít.

A csempe kulcsa a fő entitás nyilvántartási azonosítója („r:<id>”), így az átnevezést túléli.
"""

OTHER = ""                       # szoba nélküli eszközök
OTHER_NAME = "Egyéb"
MAX_FAVORITES = 12

# Egy eszközön belül ez a sorrend dönti el, melyik entitás a csempe (a többi a csempe része)
APPLIANCES = ("climate", "vacuum", "humidifier", "fan", "cover")
CHANNELS = ("light", "switch")
SHOWN_DOMAINS = frozenset(APPLIANCES + CHANNELS)
# Alapból rejtett, de kapcsolható: az Eszközök lap végén bekapcsolható
EXTRA_DOMAINS = frozenset({
    "automation", "script", "scene", "input_boolean", "lock", "media_player", "siren", "valve",
    "water_heater", "lawn_mower", "remote", "button", "input_button"})
PRESS_DOMAINS = frozenset({"scene", "script", "button", "input_button"})
GATE_CLASSES = frozenset({"garage", "gate", "door"})       # kapu: mint a zár, alapból rejtett
OPENING_CLASSES = {"door": "door", "garage_door": "door", "opening": "door", "window": "window"}
ALARM_CLASSES = {"moisture": "water", "smoke": "smoke", "gas": "gas", "carbon_monoxide": "gas"}
NO_VALUE = frozenset({"unavailable", "unknown", "", None})

KIND_NAMES = {
    "light": "Lámpa", "outlet": "Konnektor", "switch": "Kapcsoló", "climate": "Fűtés, klíma",
    "cover": "Redőny", "gate": "Kapu", "fan": "Ventilátor", "humidifier": "Párásító",
    "vacuum": "Porszívó", "temperature": "Hőmérő", "humidity": "Páramérő", "door": "Ajtó",
    "window": "Ablak", "water": "Vízszivárgás", "smoke": "Füst", "gas": "Gáz",
    "automation": "Automatizmus", "script": "Szkript", "scene": "Jelenet",
    "input_boolean": "Segédelem", "lock": "Zár", "media_player": "Médialejátszó",
    "siren": "Sziréna", "valve": "Szelep", "water_heater": "Vízmelegítő",
    "lawn_mower": "Fűnyíró", "remote": "Távirányító", "button": "Gomb", "input_button": "Gomb",
}


def domain_of(entity_id):
    return entity_id.partition(".")[0]


def attrs_of(st):
    a = (st or {}).get("attributes")
    return a if isinstance(a, dict) else {}


def number(v):
    """Véges szám vagy None (az „unavailable” és társai is None)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f - f == 0 else None


class Entity:
    """Egy állapottal rendelkező entitás a nyilvántartási adataival."""
    __slots__ = ("id", "domain", "key", "cls", "reg", "device", "friendly", "order")

    def __init__(self, eid, st, reg, device, order):
        a = attrs_of(st)
        self.id, self.domain, self.reg, self.device = eid, domain_of(eid), reg, device
        self.key = f"r:{reg['id']}" if reg.get("id") else f"e:{eid}"
        self.cls = a.get("device_class")
        self.friendly = str(a.get("friendly_name") or reg.get("name")
                            or reg.get("original_name") or eid)
        self.order = order

    @property
    def plain(self):
        """Hétköznapi entitás: nem beállítás, nem diagnosztika, és a HA-ban sincs elrejtve."""
        return not self.reg.get("entity_category") and not self.reg.get("hidden_by")


class Tile:
    """Egy csempe felépítése; a pillanatnyi értékeket a live() adja."""
    __slots__ = ("key", "main", "kind", "area", "name", "short", "default", "visible",
                 "duplicate", "extras", "openings", "alarms", "readings", "order")

    def __init__(self, main, kind, default=True):
        self.key, self.main, self.kind, self.default = main.key, main, kind, default
        self.area = self.name = self.short = ""
        self.visible = default
        self.duplicate = False           # csoport, amelynek a tagjai maguk is látszanak
        self.extras = []                 # ugyanazon eszköz további kapcsolható entitásai
        self.openings, self.alarms = [], []
        self.readings = {}               # temperature | humidity | power | energy | battery → id
        self.order = main.order

    @property
    def controllable(self):
        return self.main.domain in SHOWN_DOMAINS or self.main.domain in EXTRA_DOMAINS

    def entity_ids(self):
        return [self.main.id, *(e.id for e in self.extras), *(e.id for e in self.openings),
                *(e.id for e in self.alarms), *self.readings.values()]


class Layout:
    def __init__(self, tiles, rooms, by_entity, room_sensors):
        self.tiles = tiles                  # kulcs → Tile, megjelenítési sorrendben
        self.rooms = rooms                  # [(szoba-azonosító, név)], a HA sorrendjében
        self.by_entity = by_entity          # entity_id → csempekulcsok (az élő frissítéshez)
        self.room_sensors = room_sensors    # szoba-azonosító → a HA-ban megadott hőmérő

    def visible(self):
        return [t for t in self.tiles.values() if t.visible]


# ------------------------------------------------------------------ válogatás
def _kind(e):
    if e.domain == "switch":
        return "outlet" if e.cls == "outlet" else "switch"
    if e.domain == "cover" and e.cls in GATE_CLASSES:
        return "gate"
    if e.domain == "binary_sensor":
        return OPENING_CLASSES.get(e.cls) or ALARM_CLASSES.get(e.cls)
    if e.domain == "sensor":
        return "humidity" if e.cls == "humidity" else "temperature"
    return e.domain


def _shown_control(e):
    """Alapból látszó kapcsolható entitás-e (a csoportokat a _split_groups nézi)."""
    if e.domain not in SHOWN_DOMAINS or not e.plain:
        return False
    if e.domain == "cover":
        return e.cls not in GATE_CLASSES
    # szolgáltatás kapcsolója (hirdetésszűrő, automatikus fényezés): nem eszköz a házban
    return not (e.domain == "switch" and e.device.get("entry_type") == "service")


def _group_members(st):
    m = attrs_of(st).get("entity_id")
    return [x for x in m if isinstance(x, str)] if isinstance(m, (list, tuple)) else []


def _is_duplicate_group(e, st, ents):
    """Csoport, amelynek minden tagja maga is látszik. Ha a gazda a HA-ban elrejtette a
    tagokat, a csoport a lámpa: olyankor az marad."""
    members = _group_members(st)
    if not members:
        return bool(attrs_of(st).get("is_hue_group"))
    return all(m in ents and ents[m].plain for m in members)


def _object_id(e):
    return e.id.partition(".")[2]


def _measure(sensors, cls):
    return [e for e in sensors if e.cls == cls and not e.reg.get("hidden_by")]


def _attach_meters(seeds, sensors):
    """Fogyasztás a konnektoréhoz: egy csatornánál egyértelmű, többnél a közös névkezdet dönt."""
    controls = [t for t in seeds if t.main.domain in SHOWN_DOMAINS]
    for cls in ("power", "energy"):
        for s in _measure(sensors, cls):
            if len(controls) == 1:
                hit = controls[0]
            else:
                hits = [t for t in controls if _object_id(s).startswith(_object_id(t.main) + "_")]
                hit = max(hits, key=lambda t: len(t.main.id), default=None)
            if hit is not None:
                hit.readings.setdefault(cls, s.id)


def _device_tiles(group, dup):
    """Egy eszköz (vagy egy eszköz nélküli entitás) csempéi."""
    controls = [e for e in group if _shown_control(e) and e.id not in dup]
    binary = [e for e in group if e.domain == "binary_sensor" and e.plain and e.id not in dup]
    sensors = [e for e in group if e.domain == "sensor"]
    seeds = []
    lead = next((d for d in APPLIANCES if any(e.domain == d for e in controls)), None)
    leaders = [e for e in controls if e.domain == lead]
    if len(leaders) == 1:
        t = Tile(leaders[0], _kind(leaders[0]))
        t.extras = [e for e in controls if e is not leaders[0]]
        seeds.append(t)
    else:                                  # csatornánként egy csempe
        seeds += [Tile(e, _kind(e)) for e in controls]

    def join(items, field, split):
        """Egy csempéhez csatlakozik; ha több is van az eszközön, külön csempe lesz."""
        if not items:
            return
        if split:
            for e in items:
                t = Tile(e, _kind(e))
                getattr(t, field).append(e)
                seeds.append(t)
            return
        if len(seeds) != 1:
            seeds.append(Tile(items[0], _kind(items[0])))
        getattr(seeds[-1], field).extend(items)

    alarms = [e for e in binary if e.cls in ALARM_CLASSES]
    join(alarms, "alarms", len({e.cls for e in alarms}) < len(alarms))
    openings = [e for e in binary if e.cls in OPENING_CLASSES]
    join(openings, "openings", len(openings) > 1)
    climate = [e for cls in ("temperature", "humidity") for e in _measure(sensors, cls)
               if e.plain and e.id not in dup]
    if climate:
        if len(seeds) != 1:
            seeds.append(Tile(climate[0], _kind(climate[0])))
        for e in climate:
            seeds[-1].readings.setdefault(e.cls, e.id)
    if seeds:
        _attach_meters(seeds, sensors)
        for s in _measure(sensors, "battery")[:1]:
            seeds[0].readings["battery"] = s.id
    return seeds


def _tile_name(t, single):
    """A HA-ban adott név: az entitásé, ha a gazda átírta, különben egy csempés eszköznél az
    eszközé, többcsatornásnál a csatornáé."""
    dev = t.main.device
    if single and not t.main.reg.get("name"):
        return str(dev.get("name_by_user") or dev.get("name") or t.main.friendly)
    return t.main.friendly


def short_name(name, room):
    """A szoba nevével kezdődő név a szoba nézetében: „Nappali lámpa” → „Lámpa”."""
    if room and name.casefold().startswith(room.casefold()):
        rest = name[len(room):]
        tail = rest.lstrip(" -–—:,/._")
        if tail and tail != rest:
            return tail[0].upper() + tail[1:]
    return name


def _name_tiles(tiles, rooms):
    """Rövid nevek; két azonos név egy szobában nem keletkezhet."""
    names = dict(rooms)
    by_room = {}
    for t in tiles:
        by_room.setdefault(t.area, []).append(t)
    for area, group in by_room.items():
        seen = {}
        for t in group:                          # már a HA-ban azonos nevek: sorszám
            n = seen[t.name] = seen.get(t.name, 0) + 1
            if n > 1:
                t.name = f"{t.name} ({n})"
        room = names.get(area, "") if area != OTHER else ""
        shorts = [short_name(t.name, room) for t in group]
        fold = [s.casefold() for s in shorts]
        full = {t.name.casefold() for t in group}
        for t, s, f in zip(group, shorts, fold, strict=True):
            clash = fold.count(f) > 1 or (s != t.name and f in full)
            t.short = t.name if clash else s


def build(areas, devices, entities, states, prefs):
    """A teljes lista felépítése. `prefs`: ha_store.Prefs (hidden / shown)."""
    regs = {r["entity_id"]: r for r in entities if r.get("entity_id")}
    devs = {d["id"]: d for d in devices if d.get("id")}
    rank = {eid: i for i, eid in enumerate(regs)}
    ents = {}
    for eid, st in states.items():
        reg = regs.get(eid, {})
        dev = devs.get(reg.get("device_id"), {})
        if reg.get("disabled_by") or dev.get("disabled_by"):
            continue
        ents[eid] = Entity(eid, st, reg, dev, rank.get(eid, len(rank)))
    order = sorted(ents.values(), key=lambda e: (e.order, e.id))
    dup = {e.id for e in order if _is_duplicate_group(e, states[e.id], ents)}

    groups = {}
    for e in order:
        groups.setdefault(e.device.get("id") or e.id, []).append(e)
    rooms = [(a["area_id"], str(a.get("name") or a["area_id"])) for a in areas if a.get("area_id")]
    known = {a for a, _n in rooms}

    tiles, used = [], set()
    for group in groups.values():
        made = _device_tiles(group, dup)
        for t in made:
            t.name = _tile_name(t, len(made) == 1)
            used.update([t.main.id, *(e.id for e in t.extras)])
        tiles += made
    for e in order:                              # amit a szűrő kihagyott, de kapcsolható
        if e.id in used or e.domain not in SHOWN_DOMAINS | EXTRA_DOMAINS:
            continue
        if e.domain == "button" and not e.plain:      # „Újraindítás”, „Azonosítás”
            continue
        t = Tile(e, _kind(e), default=False)
        t.name, t.duplicate = e.friendly, e.id in dup
        tiles.append(t)
    for t in tiles:
        area = t.main.reg.get("area_id") or t.main.device.get("area_id")
        t.area = area if area in known else OTHER
        t.visible = (t.key not in prefs.hidden) if t.default else (t.key in prefs.shown)
    place = {a: i for i, (a, _n) in enumerate(rooms)}
    tiles.sort(key=lambda t: (place.get(t.area, len(place)), t.order))
    _name_tiles([t for t in tiles if t.default or t.visible], rooms)
    for t in tiles:
        t.short = t.short or t.name

    by_entity = {}
    for t in tiles:
        if t.visible:
            for eid in t.entity_ids():
                by_entity.setdefault(eid, []).append(t.key)
    sensors = {a["area_id"]: a["temperature_entity_id"] for a in areas
               if a.get("area_id") and a.get("temperature_entity_id")}
    return Layout({t.key: t for t in tiles}, rooms, by_entity, sensors)


# ------------------------------------------------------------------ élő értékek
def is_on(domain, state):
    """Bekapcsolt-e; None, ha nem tudni vagy nincs értelme."""
    if state in NO_VALUE or domain in PRESS_DOMAINS or domain in ("sensor", "binary_sensor"):
        return None
    if domain in ("cover", "valve"):
        return state != "closed"
    if domain == "vacuum":
        return state == "cleaning"
    if domain == "lawn_mower":
        return state == "mowing"
    if domain == "lock":
        return state in ("unlocked", "open", "unlocking", "opening")
    if domain in ("climate", "water_heater", "media_player"):
        return state not in ("off", "standby")
    return state == "on"


def level_of(domain, st):
    """A csempe csúszkája: {action, value, min, max, step} vagy None, ha nem szabályozható."""
    a, state = attrs_of(st), (st or {}).get("state")
    if state in NO_VALUE:
        return None
    if domain == "light":
        modes = a.get("supported_color_modes") or []
        if not any(m not in ("onoff", "unknown") for m in modes):
            return None
        b = number(a.get("brightness"))
        return {"action": "brightness", "min": 0, "max": 100, "step": 1,
                "value": 0 if state != "on" else None if b is None else max(1, round(b / 2.55))}
    if domain == "climate" and number(a.get("temperature")) is not None:
        return {"action": "temperature", "value": number(a.get("temperature")),
                "min": number(a.get("min_temp")) or 7, "max": number(a.get("max_temp")) or 35,
                "step": number(a.get("target_temp_step")) or 0.5}
    if domain == "cover" and number(a.get("current_position")) is not None:
        return {"action": "position", "min": 0, "max": 100, "step": 1,
                "value": round(number(a.get("current_position")))}
    if domain == "fan" and "percentage" in a:
        return {"action": "percentage", "min": 0, "max": 100,
                "step": number(a.get("percentage_step")) or 1,
                "value": round(number(a.get("percentage")) or 0) if state == "on" else 0}
    if domain == "humidifier" and number(a.get("humidity")) is not None:
        return {"action": "humidity", "value": round(number(a.get("humidity"))),
                "min": number(a.get("min_humidity")) or 0,
                "max": number(a.get("max_humidity")) or 100, "step": 1}
    return None


def live(t, get):
    """Egy látható csempe pillanatnyi értékei. `get(entity_id)` az állapotot adja (a még meg
    nem erősített helyi kapcsolást is beleértve)."""
    st = get(t.main.id) or {}
    state, a = st.get("state"), attrs_of(st)
    out = {
        "key": t.key, "entity_id": t.main.id, "kind": t.kind, "name": t.name, "short": t.short,
        "room": t.area, "controllable": t.controllable, "state": state,
        "available": state not in ("unavailable", None), "on": is_on(t.main.domain, state),
        "level": level_of(t.main.domain, st),
        "open": [e.id for e in t.openings if (get(e.id) or {}).get("state") == "on"],
        "alarm": sorted({ALARM_CLASSES[e.cls] for e in t.alarms
                         if (get(e.id) or {}).get("state") == "on"}),
        "extras": [{"entity_id": e.id, "name": e.friendly,
                    "on": is_on(e.domain, (get(e.id) or {}).get("state"))} for e in t.extras],
    }
    for role, eid in t.readings.items():
        s = get(eid) or {}
        out[role] = number(s.get("state"))
        out[role + "_unit"] = attrs_of(s).get("unit_of_measurement")
    if t.main.domain == "climate" and out.get("temperature") is None:
        out["temperature"] = number(a.get("current_temperature"))
    return out


def room_temperature(layout, area, get):
    """A szoba hőfoka: a HA-ban a szobához megadott érzékelőé, ennek hiányában az első hőmérőé."""
    ids = [layout.room_sensors.get(area)]
    ids += [t.readings.get("temperature") for t in layout.tiles.values()
            if t.visible and t.area == area and t.main.domain == "sensor"]
    for eid in ids:
        v = number((get(eid) or {}).get("state")) if eid else None
        if v is not None:
            return v
    return None


def summary(layout, get):
    """Hány lámpa ég (összesen és szobánként), mi van nyitva, van-e riasztás. Az elrejtett
    eszközök nem számítanak."""
    out = {"lights_on": 0, "lights_total": 0, "rooms": {}, "open": [], "alarms": [], "openings_total": 0}
    for t in layout.tiles.values():
        if not t.visible:
            continue
        for e in (t.main, *t.extras):
            if e.domain == "light" and not t.duplicate:
                out["lights_total"] += 1
                if (get(e.id) or {}).get("state") == "on":
                    out["lights_on"] += 1
                    out["rooms"][t.area] = out["rooms"].get(t.area, 0) + 1
        out["openings_total"] += len(t.openings)
        for field, items, classes in (("open", t.openings, OPENING_CLASSES),
                                      ("alarms", t.alarms, ALARM_CLASSES)):
            for e in items:
                if (get(e.id) or {}).get("state") == "on":
                    out[field].append({"key": t.key, "name": t.name, "room": t.area,
                                       "kind": classes[e.cls]})
    return out


def favorites(layout, prefs, suggested, now):
    """A Kedvencek: csillagozottak, a HA javaslata, a Pi-n legtöbbet használtak, lámpák, a többi
    kapcsolható. A kivett eszköz nem jön vissza magától."""
    vis = {t.key: t for t in layout.visible()}
    auto = [t.key for t in vis.values() if t.controllable and t.key not in prefs.removed]
    allowed = set(auto)
    main = {t.main.id: t.key for t in vis.values()}
    used = sorted((k for k in auto if prefs.use_score(k, now) > 0.05),
                  key=lambda k: -prefs.use_score(k, now))
    rows = [k for k in prefs.starred if k in vis]
    rows += [main[e] for e in suggested if main.get(e) in allowed]
    rows += used
    rows += [k for k in auto if vis[k].main.domain == "light"] + auto
    return list(dict.fromkeys(rows))[:MAX_FAVORITES]


# ------------------------------------------------------------------ kapcsolás
class Expect:
    """A kapcsolás után várt állapot: ezt mutatjuk azonnal, és ehhez mérjük a valódit."""

    def __init__(self, state=None, states=(), attrs=None, tol=0.0, moving=()):
        self.state, self.attrs = state, attrs or {}
        self.states = frozenset(states) or (frozenset({state}) if state else frozenset())
        self.tol, self.moving = tol, frozenset(moving)

    def overlay(self, st):
        out = dict(st or {})
        if self.state is not None:
            out["state"] = self.state
        out["attributes"] = {**attrs_of(st), **self.attrs}
        return out

    def met(self, st):
        state = (st or {}).get("state")
        if state in self.moving:            # úton van a kért helyzet felé: innen a valódi látszik
            return True
        if self.states and state not in self.states:
            return False
        for k, v in self.attrs.items():
            real = number(attrs_of(st).get(k))
            if real is None or abs(real - v) > self.tol:
                return False
        return True


def _climate_power(on, a):
    modes = [m for m in a.get("hvac_modes") or [] if m != "off"]
    if not on:
        return "set_hvac_mode", {"hvac_mode": "off"}, Expect("off")
    if int(number(a.get("supported_features")) or 0) & 256 or not modes:
        return "turn_on", {}, Expect(modes[0] if modes else "heat", states=modes)
    mode = next((m for m in ("heat", "heat_cool", "auto") if m in modes), modes[0])
    return "set_hvac_mode", {"hvac_mode": mode}, Expect(mode)


_POWER = {        # tartomány → (bekapcsolás, kikapcsolás): (szolgáltatás, várt állapot)
    "cover": (("open_cover", Expect("open", {"open", "opening"})),
              ("close_cover", Expect("closed", {"closed", "closing"}))),
    "valve": (("open_valve", Expect("open", {"open", "opening"})),
              ("close_valve", Expect("closed", {"closed", "closing"}))),
    "vacuum": (("start", Expect("cleaning")),
               ("return_to_base", Expect("returning", {"returning", "docked"}))),
    "lawn_mower": (("start_mowing", Expect("mowing")),
                   ("dock", Expect("returning", {"returning", "docked"}))),
    "lock": (("unlock", Expect("unlocked", {"unlocked", "unlocking", "open"})),
             ("lock", Expect("locked", {"locked", "locking"}))),
    "media_player": (("turn_on", Expect("on", {"on", "idle", "playing", "paused", "buffering"})),
                     ("turn_off", Expect("off", {"off", "standby"}))),
}


def plan(entity_id, st, action, value=None):
    """(tartomány, szolgáltatás, adat, Expect | None) vagy None, ha nem hajtható végre.

    `action`: toggle | on | off | stop | level. A toggle mindig kimondott be- vagy
    kikapcsolás lesz, így két gyors koppintás sorrendje sem számít."""
    domain, a = domain_of(entity_id), attrs_of(st)
    state = (st or {}).get("state")
    if domain not in SHOWN_DOMAINS | EXTRA_DOMAINS or state in ("unavailable", None):
        return None
    if domain in PRESS_DOMAINS:
        if action not in ("toggle", "on"):
            return None
        return domain, "press" if "button" in domain else "turn_on", {}, None
    if action == "stop":
        if domain not in ("cover", "valve"):
            return None
        return domain, f"stop_{domain}", {}, None
    if action == "level":
        return _plan_level(domain, st, value)
    if action not in ("toggle", "on", "off"):
        return None
    on = action == "on" if action != "toggle" else not is_on(domain, state)
    if domain == "climate":
        return (domain, *_climate_power(on, a))
    if domain in _POWER:
        service, expect = _POWER[domain][0 if on else 1]
        return domain, service, {}, expect
    if domain == "water_heater":
        return domain, "turn_on" if on else "turn_off", {}, None if on else Expect("off")
    return domain, "turn_on" if on else "turn_off", {}, Expect("on" if on else "off")


def _plan_level(domain, st, value):
    lv, v = level_of(domain, st), number(value)
    if lv is None or v is None:
        return None
    v = max(lv["min"], min(lv["max"], v))
    act = lv["action"]
    if act == "temperature":
        v = round(v, 2)
        return domain, "set_temperature", {"temperature": v}, Expect(
            attrs={"temperature": v}, tol=lv["step"] / 2 + 0.01)
    v = int(round(v))
    if act in ("brightness", "percentage") and v == 0:
        return domain, "turn_off", {}, Expect("off")
    if act == "brightness":
        return domain, "turn_on", {"brightness_pct": v}, Expect(
            "on", attrs={"brightness": round(v * 2.55)}, tol=4)
    if act == "percentage":
        return domain, "set_percentage", {"percentage": v}, Expect(
            "on", attrs={"percentage": v}, tol=max(1.0, lv["step"] / 2 + 0.5))
    if act == "position":
        return domain, "set_cover_position", {"position": v}, Expect(
            attrs={"current_position": v}, tol=2, moving={"opening", "closing"})
    return domain, "set_humidity", {"humidity": v}, Expect(attrs={"humidity": v}, tol=1)
