#!/usr/bin/env python3
"""Pi5 Touch Home – a Home Assistant entitásaiból csempék (GTK és hálózat nélkül).

Egy eszköz = egy csempe. A build() a három nyilvántartásból és az állapotokból kiválogatja, mi
látsszon, eszközönként összefogja, szobákba rendezi és elnevezi; a live() egy csempe pillanatnyi
értékeit adja; a favorites() a kedvenceket, a summary() a ház összegzését számolja; a plan() egy
kattintásból Home Assistant szolgáltatáshívást és a várt új állapotot készít.

Csoport: olyan lámpa, kapcsoló, redőny vagy ventilátor, amely a tagjait felsorolja. Mindig a végső tagjai
számítanak (a csoportban lévő csoport kibomlik). Semmi nem dönthet név, gyártó vagy nyelv alapján.

Egy kizárt szoba eszközei nem látszanak és nem számítanak; csak a csillagozott marad meg, és a
víz-, füst- és gázriasztás jelez onnan is.

A csempe kulcsa a fő entitás nyilvántartási azonosítója („r:<id>”), így az átnevezést túléli.
"""
from datetime import datetime

OTHER = ""                       # szoba nélküli eszközök
OTHER_NAME = "Egyéb"
FAVORITES = "*"                  # a Kedvencek kulcsa a lapok közt (a szobák azonosítója más alakú)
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
GROUP_DOMAINS = frozenset({"light", "switch", "cover", "fan"})
GROUP_ATTRS = ("entity_id", "group_entities")      # itt sorolja fel egy csoport a tagjait
GATE_CLASSES = frozenset({"garage", "gate", "door"})       # kapu: mint a zár, alapból rejtett
OPENING_CLASSES = {"door": "door", "garage_door": "door", "opening": "door", "window": "window"}
ALARM_CLASSES = {"moisture": "water", "smoke": "smoke", "gas": "gas", "carbon_monoxide": "gas"}
NO_VALUE = frozenset({"unavailable", "unknown", "", None})
OUTAGE_S = 15 * 60               # ennél rövidebb kiesés (pl. a HA újraindulása) nem számít annak
# Más célú gépre valló entitások: ennyi mellett a lámpa csak a gép része (nyomtató, kamera, akvárium)
MACHINE_PARTS = 4
MACHINE_DOMAINS = frozenset({
    "sensor", "binary_sensor", "camera", "image", "media_player", "climate", "cover", "fan", "humidifier",
    "vacuum", "lawn_mower", "lock", "siren", "valve", "water_heater", "alarm_control_panel"})
# Ami egy közönséges okoslámpánál is lehet: fogyasztás, fényérzékelő, jelerősség
LAMP_SENSORS = frozenset({
    "power", "energy", "voltage", "current", "power_factor", "apparent_power", "reactive_power", "frequency",
    "illuminance", "battery", "signal_strength"})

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
    __slots__ = ("key", "main", "kind", "area", "name", "short", "place", "default", "chosen", "visible",
                 "members", "part", "extras", "openings", "alarms", "readings", "order")

    def __init__(self, main, kind, default=True):
        self.key, self.main, self.kind, self.default = main.key, main, kind, default
        self.area = self.name = self.short = ""
        self.place = ""                  # a szoba neve, ha a teljes névben még nincs benne
        self.chosen = self.visible = default      # az eszköz saját beállítása | tényleg látszik-e
        self.members = []                # csoportnál a végső tagok: [(Entity, csempéje vagy None, név)]
        self.part = False                # lámpa, amely egy más célú gép része
        self.extras = []                 # ugyanazon eszköz további kapcsolható entitásai
        self.openings, self.alarms = [], []
        self.readings = {}               # temperature | humidity | power | energy | battery → id
        self.order = main.order

    @property
    def controllable(self):
        return self.main.domain in SHOWN_DOMAINS or self.main.domain in EXTRA_DOMAINS

    @property
    def sort(self):
        """A fajták sorrendje egy szobán belül: csoport, lámpa, konnektor és kapcsoló, a többi, érzékelő."""
        d = self.main.domain
        kind = 0 if self.members else 1 if d == "light" else 2 if d == "switch" else 3 if self.controllable else 4
        return kind, self.order, self.main.id

    @property
    def full(self):
        """A név szobán kívül: „Konyha · Lámpa”."""
        return f"{self.place} · {self.name}" if self.place else self.name

    def entity_ids(self):
        return [self.main.id, *(e.id for e in self.extras), *(e.id for e in self.openings),
                *(e.id for e in self.alarms), *self.readings.values(), *(e.id for e, _t, _n in self.members)]


class Layout:
    def __init__(self, tiles, rooms, by_entity, room_sensors, groups=None, ents=None, room_icons=None):
        self.tiles = tiles                  # kulcs → Tile, megjelenítési sorrendben
        self.rooms = rooms                  # [(szoba-azonosító, név)], a HA sorrendjében
        self.by_entity = by_entity          # entity_id → csempekulcsok (az élő frissítéshez)
        self.room_sensors = room_sensors    # szoba-azonosító → a HA-ban megadott hőmérő
        self.groups = groups or {}          # csoport entity_id-ja → végső tagjai (Entity)
        self.ents = ents or {}              # entity_id → Entity, minden figyelt entitás
        self.room_icons = dict(room_icons or {})  # szoba-azonosító → a HA-ban beállított ikon (pl. mdi:sofa)
        self.home = {e.id: t for t in tiles.values() for e in (t.main, *t.extras)}

    def visible(self):
        return [t for t in self.tiles.values() if t.visible]

    def alarming(self):
        """Aminek a riasztása jelez: a kizárt szobákban lévő érzékelők is."""
        return [t for t in self.tiles.values() if t.chosen and t.alarms]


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
    """A csoport közvetlen tagjai; üres, ha nem csoport."""
    a = attrs_of(st)
    for name in GROUP_ATTRS:
        if isinstance(a.get(name), (list, tuple)):
            return [x for x in a[name] if isinstance(x, str)]
    return []


def _switched(eid):
    return domain_of(eid) in (SHOWN_DOMAINS | EXTRA_DOMAINS) - PRESS_DOMAINS


def leaves(eid, states):
    """A csoport végső tagjai, mind egyszer; a körbeérő hivatkozás nem számít tagnak."""
    out, seen, todo = [], {eid}, _group_members(states.get(eid))[::-1]
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        inner = _group_members(states.get(x))
        if inner:
            todo += inner[::-1]
        elif _switched(x):
            out.append(x)
    return out


def _find_groups(order, states, ents, area_of):
    """({csoport: végső tagok}, az alapból rejtett csoportok). Alapból az látszik, amelynek legalább két
    tagja van, és van szobája: a HA-ban kapott, vagy a tagoké közös. Ha a gazda a HA-ban elrejtett
    valamelyik tagot, a csoport a lámpa: olyankor is látszik. Az érzékelők csoportja csak ismétlés."""
    groups, hidden = {}, set()
    for e in order:
        direct = _group_members(states[e.id])
        if not direct:
            continue
        if e.domain not in GROUP_DOMAINS or not any(_switched(m) for m in direct):
            if all(m in ents and ents[m].plain for m in direct):
                hidden.add(e.id)
            continue
        groups[e.id] = found = [ents[m] for m in leaves(e.id, states) if m in ents]
        roomy = area_of(e) != OTHER or _common_area(found, area_of) != OTHER
        if not (len(found) > 1 and roomy) and all(m.plain for m in found):
            hidden.add(e.id)
    return groups, hidden


def _common_area(members, area_of):
    areas = {area_of(m) for m in members}
    return areas.pop() if len(areas) == 1 else OTHER


def machines(entities, classes):
    """A több, nem lámpa jellegű entitással rendelkező eszközök azonosítói. `classes`: entity_id →
    device_class (a nyilvántartás listája ezt nem tartalmazza)."""
    parts = {}
    for r in entities:
        dev, eid = r.get("device_id"), r.get("entity_id") or ""
        if (not dev or r.get("entity_category") or r.get("disabled_by") or domain_of(eid) not in MACHINE_DOMAINS
                or classes.get(eid) in LAMP_SENSORS):
            continue
        parts[dev] = parts.get(dev, 0) + 1
    return {d for d, n in parts.items() if n >= MACHINE_PARTS}


def entity_area(e, areas):
    """Az entitás szobája: a sajátja, ennek hiányában az eszközéé."""
    area = e.reg.get("area_id") or e.device.get("area_id")
    return area if area in areas else OTHER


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


def place_before(name, room):
    """A szoba, amit a név elé írunk; üres, ha a kettő egymást ismételné."""
    n, r = name.strip().casefold(), room.strip().casefold()
    return "" if r in n or (n and r.startswith(n)) else room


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


def build(areas, devices, entities, states, prefs, classes=None):
    """A teljes lista felépítése. `prefs`: ha_store.Prefs (hidden / shown / rooms_off / starred);
    `classes`: entity_id → device_class azokhoz is, amelyek állapota nem kell."""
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
    rooms = [(a["area_id"], str(a.get("name") or a["area_id"])) for a in areas if a.get("area_id")]
    room_icons = {a["area_id"]: str(a.get("icon") or "") for a in areas if a.get("area_id")}
    names = dict(rooms)

    def area_of(e):
        return entity_area(e, names)
    groups, dup = _find_groups(order, states, ents, area_of)

    by_device = {}
    for e in order:
        by_device.setdefault(e.device.get("id") or e.id, []).append(e)
    owners = machines(entities, {**{e.id: e.cls for e in order}, **(classes or {})})

    tiles, used = [], set()
    for group in by_device.values():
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
        t.name = e.friendly
        tiles.append(t)
    for t in tiles:
        t.area = area_of(t.main)
        if t.area == OTHER and t.main.id in groups:
            t.area = _common_area(groups[t.main.id], area_of)
        t.chosen = (t.key not in prefs.hidden) if t.default else (t.key in prefs.shown)
        t.visible = t.chosen and (t.area not in prefs.rooms_off or t.key in prefs.starred)
        t.part = t.main.domain == "light" and t.main.device.get("id") in owners
    place = {a: i for i, (a, _n) in enumerate(rooms)}
    tiles.sort(key=lambda t: (place.get(t.area, len(place)), t.order))
    _name_tiles([t for t in tiles if t.default or t.chosen], rooms)
    for t in tiles:
        t.short = t.short or t.name
        t.place = place_before(t.name, names.get(t.area, ""))

    home = {e.id: t for t in tiles for e in (t.main, *t.extras)}
    for t in tiles:
        t.members = [(e, home.get(e.id), _member_name(t, e, home.get(e.id), names.get(t.area, "")))
                     for e in groups.get(t.main.id, ())]

    by_entity = {}
    for t in tiles:
        if t.visible or (t.chosen and t.alarms):
            for eid in t.entity_ids():
                by_entity.setdefault(eid, []).append(t.key)
    sensors = {a["area_id"]: a["temperature_entity_id"] for a in areas
               if a.get("area_id") and a.get("temperature_entity_id")}
    return Layout({t.key: t for t in tiles}, rooms, by_entity, sensors, groups, ents, room_icons=room_icons)


def _member_name(group, e, own, room):
    """Egy tag neve a csoport részletablakában: a csoport szobájában a rövid, máshol a szobával együtt."""
    if own is None:
        return e.friendly
    named = own.default or own.chosen
    name = own.full if own.area != group.area else own.short if named else short_name(own.name, room)
    return name if own.main.id == e.id else f"{name} · {short_name(e.friendly, own.name)}"


def _place(layout, here):
    """Lap-sorrend: a kijelző szobája, utána a HA szobasorrendje, végül ami nincs szobában."""
    rooms = [a for a, _n in layout.rooms]
    if here in rooms:
        rooms = [here, *(a for a in rooms if a != here)]
    return {a: i for i, a in enumerate([*rooms, OTHER])}


def arranged(layout, keys, here="", own=None):
    """A csempék sorrendje egy lapon. `here`: a kijelző szobája; `own`: a felhasználó saját sorrendje,
    amelynek a végére kerül, ami abban még nincs benne."""
    place = _place(layout, here)
    rows = sorted(keys, key=lambda k: (place[layout.tiles[k].area], layout.tiles[k].sort))
    if not own:
        return rows
    at = {k: i for i, k in enumerate(own)}
    return sorted(rows, key=lambda k: at.get(k, len(at)))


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


def features(a):
    return int(number(a.get("supported_features")) or 0)


def whites(a):
    """Négy fehér árnyalat (kelvin) a lámpa saját határai közt, a melegtől a hidegig."""
    if "color_temp" not in (a.get("supported_color_modes") or []):
        return []
    lo, hi = number(a.get("min_color_temp_kelvin")), number(a.get("max_color_temp_kelvin"))
    if not lo or not hi or lo > hi:
        lo, hi = 2000, 6500
    cold, warm = 1e6 / hi, 1e6 / lo                    # a szem a mired-skálát érzi egyenletesnek
    mid = [round(1e6 / (warm + (cold - warm) * i / 3) / 50) * 50 for i in (1, 2)]
    return sorted({int(lo), int(hi), *(int(max(lo, min(hi, k))) for k in mid)})


COLOR_MODES = frozenset({"hs", "rgb", "xy", "rgbw", "rgbww"})


def reported_colors(st):
    """A HA állapota alapján jelent-e színt a lámpa: True / False, vagy None, ha nem ismert."""
    if not isinstance(st, dict):
        return None
    modes = attrs_of(st).get("supported_color_modes")
    if isinstance(modes, (list, tuple)) and modes:
        return bool(set(modes) & COLOR_MODES)
    if st.get("state") in ("unavailable", None):
        return None
    return False


def group_colors(t, get, color_off=(), known_colors=None):
    """(jelent-e színt, látszódjon-e a színválasztó) egy lámpához vagy lámpacsoporthoz.

    Csoportnál csak akkor igaz, ha minden ismert végső lámpatag tud színt (a gazda helyi
    színválasztó-döntését is figyelembe véve). Ha egyetlen lámpatag adata sem ismert, a
    csoport saját adata számít. Átmenetileg elérhetetlen tag a `known_colors` alapján őrzi
    a képességét, így nem kapcsolgatja a választót.
    """
    if t.main.domain != "light":
        return False, False
    known = known_colors or {}
    if t.members:
        vals = []
        for e, own, _n in t.members:
            if e.domain != "light":
                continue
            mkey = own.key if own is not None else e.key
            if mkey in color_off:
                vals.append(False)
                continue
            rep = reported_colors(get(e.id))
            if rep is None:
                rep = known.get(e.id)
            if rep is not None:
                vals.append(bool(rep))
        if vals:
            raw = all(vals)
        else:
            rep = reported_colors(get(t.main.id))
            if rep is None:
                rep = known.get(t.main.id)
            raw = bool(rep)
        return raw, (raw and t.key not in color_off)
    rep = reported_colors(get(t.main.id))
    if rep is None:
        rep = known.get(t.main.id)
    raw = bool(rep)
    return raw, (raw and t.key not in color_off)


def abilities(domain, st):
    """Amit az eszköz a kapcsoláson és a csúszkán túl tud (a részletablakhoz)."""
    a = attrs_of(st)
    if (st or {}).get("state") in ("unavailable", None):
        return {}
    if domain == "light":
        modes, out = set(a.get("supported_color_modes") or []), {"whites": whites(a)}
        out["colors"] = bool(modes & COLOR_MODES)
        hs = a.get("hs_color")
        if a.get("color_mode") == "color_temp":
            out["kelvin"] = number(a.get("color_temp_kelvin"))
        elif isinstance(hs, (list, tuple)) and len(hs) == 2 and out["colors"]:
            out["hs"] = (number(hs[0]) or 0.0, number(hs[1]) or 0.0)
        return out
    if domain == "climate":
        lo, hi = number(a.get("target_temp_low")), number(a.get("target_temp_high"))
        return {"modes": [m for m in a.get("hvac_modes") or [] if isinstance(m, str)], "action": a.get("hvac_action"),
                "range": (lo, hi) if lo is not None and hi is not None else None}
    if domain in ("cover", "valve"):
        f = features(a)
        return {"can": [n for bit, n in ((1, "on"), (8, "stop"), (2, "off")) if f & bit] if f else ["on", "off"]}
    if domain == "vacuum":
        f = features(a)
        return {"can": [n for bit, n in ((8192, "on"), (4, "pause"), (16, "off")) if f & bit]}
    return {}


def _live_members(t, get, asks):
    out = []
    for e, own, name in t.members:
        st = get(e.id) or {}
        state = st.get("state")
        out.append({"entity_id": e.id, "name": name, "kind": _kind(e), "state": state,
                    "available": state not in ("unavailable", None), "on": is_on(e.domain, state),
                    "confirm": own is not None and own.key in asks})
        if e.domain == "light":              # a csoport színe a tagjaiéból áll össze
            able = abilities("light", st)
            out[-1].update(level=level_of("light", st), kelvin=able.get("kelvin"), hs=able.get("hs"))
    return out


def live(t, get, confirm=False, asks=(), color_off=(), known_colors=None):
    """Egy látható csempe pillanatnyi értékei. `get(entity_id)` az állapotot adja (a még meg
    nem erősített helyi kapcsolást is beleértve); `confirm`: a gazda megerősítést kért hozzá;
    `asks`: minden ilyen csempe kulcsa. Egy csoport akkor van bekapcsolva, ha bármelyik tagja."""
    st = get(t.main.id) or {}
    state, a = st.get("state"), attrs_of(st)
    out = {
        "key": t.key, "entity_id": t.main.id, "kind": t.kind, "name": t.name, "short": t.short,
        "full": t.full, "place": t.place, "confirm": confirm, "room": t.area, "controllable": t.controllable, "state": state,
        "available": state not in ("unavailable", None), "on": is_on(t.main.domain, state),
        "level": level_of(t.main.domain, st),
        "open": [e.id for e in t.openings if (get(e.id) or {}).get("state") == "on"],
        "alarm": sorted({ALARM_CLASSES[e.cls] for e in t.alarms
                         if (get(e.id) or {}).get("state") == "on"}),
        "extras": [{"entity_id": e.id, "name": short_name(e.friendly, t.name),
                    "available": (get(e.id) or {}).get("state") not in ("unavailable", None),
                    "on": is_on(e.domain, (get(e.id) or {}).get("state"))} for e in t.extras],
        "members": _live_members(t, get, asks),
        **abilities(t.main.domain, st),
    }
    if t.main.domain == "light":
        raw_colors, colors = group_colors(t, get, color_off=color_off, known_colors=known_colors)
        out["colors"] = colors
        out["color_picker"] = colors if raw_colors else None
        if not colors:
            out.pop("hs", None)
    if any(m["on"] is not None for m in out["members"]):
        out["on"] = any(m["on"] for m in out["members"])
    for role, eid in t.readings.items():
        s = get(eid) or {}
        out[role] = number(s.get("state"))
        out[role + "_unit"] = attrs_of(s).get("unit_of_measurement")
    if t.main.domain == "climate" and out.get("temperature") is None:
        out["temperature"] = number(a.get("current_temperature"))
    if t.main.domain == "humidifier" and out.get("humidity") is None:
        out["humidity"] = number(a.get("current_humidity"))
    if t.main.domain in ("vacuum", "lawn_mower") and out.get("battery") is None:
        out["battery"] = number(a.get("battery_level"))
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


def lit_lights(layout, get, prefs):
    """Az égő lámpák, mind egyszer: {entity_id: (csempe, szoba, megerősítést kér-e)}. Egy csoport helyett
    a tagjai számítanak, akkor is, ha azok maguk nem látszanak; a kizárt szobák lámpái nem."""
    out, vis = {}, layout.visible()
    areas = {t.area for t in vis}
    for t in vis:
        for e in (t.main, *t.extras):
            for m in (layout.groups.get(e.id) or [e]) if e.domain == "light" else ():
                if m.domain != "light" or (get(m.id) or {}).get("state") != "on":
                    continue
                own = layout.home.get(m.id) or t
                if own.visible:
                    out[m.id] = (own, own.area, own.key in prefs.confirm)
                elif own.area not in prefs.rooms_off:
                    asks = own.key in prefs.confirm or t.key in prefs.confirm
                    area = own.area if own.area in areas else t.area
                    out[m.id] = (own, area, asks and out.get(m.id, (0, 0, True))[2])
    return out


def summary(layout, get, prefs):
    """Hány lámpa ég (összesen és szobánként), ebből hányat visz a közös lekapcsolás, mi van nyitva,
    van-e riasztás. Az elrejtett eszközök nem számítanak, a kizárt szobákból csak a riasztás."""
    lit, vis = lit_lights(layout, get, prefs).values(), layout.visible()
    out = {"lights_on": len(lit), "lights_off": sum(1 for _t, _a, asks in lit if not asks),
           "rooms": {}, "open": [], "alarms": [], "openings_total": sum(len(t.openings) for t in vis)}
    for _t, area, _asks in lit:
        out["rooms"][area] = out["rooms"].get(area, 0) + 1
    for field, tiles, slot, classes in (("open", vis, "openings", OPENING_CLASSES),
                                        ("alarms", layout.alarming(), "alarms", ALARM_CLASSES)):
        for t in tiles:
            for e in getattr(t, slot):
                if (get(e.id) or {}).get("state") == "on":
                    out[field].append({"key": t.key, "name": t.name, "place": t.place, "room": t.area,
                                       "kind": classes[e.cls]})
    return out


def outage(st, now):
    """Hány másodperce nem érhető el; 0, ha elérhető. Ismeretlen kezdetnél végtelen."""
    if (st or {}).get("state") not in ("unavailable", None):
        return 0.0
    try:
        return max(1.0, now - datetime.fromisoformat((st or {}).get("changed") or "").timestamp())
    except (TypeError, ValueError):
        return float("inf")


def _covering(vis, starred, auto):
    """Végső tag → a Kedvencekben őt helyettesítő csoport. Az egymást átfedők közül a bővebb marad."""
    cover = {}
    for t in sorted((vis[k] for k in [*starred, *auto] if vis[k].members), key=lambda t: -len(t.members)):
        ids = [e.id for e, _t, _n in t.members]
        if t.key in starred or not any(i in cover for i in ids):
            for i in ids:
                cover.setdefault(i, t.key)
    return cover


def favorites(layout, prefs, suggested, now, get, fresh=False):
    """A Kedvencekbe magától bekerülők (a csillagozottakon kívül), a kiválasztás sorrendjében.

    Ami már bent van, az marad, akkor is, ha épp nem érhető el; az üres helyekre a HA javaslata, a Pi-n
    használtak, a lámpák, végül a többi kapcsolható kerül. `fresh`: teljes újraválogatás. Magától nem kerül
    be a kivett eszköz, más gép lámpája, elérhetetlen eszköz, és a tagjai helyett a csoport kerül be."""
    vis = {t.key: t for t in layout.visible()}
    starred, old = [k for k in prefs.starred if k in vis], set(prefs.favorites)

    def fits(t):
        out = outage(get(t.main.id), now)
        return (t.controllable and t.key not in prefs.removed and not t.part and t.area not in prefs.rooms_off
                and (not out or (t.key in old and (not fresh or out < OUTAGE_S))))
    auto = [t.key for t in vis.values() if t.key not in starred and fits(t)]
    cover, allowed = _covering(vis, starred, auto), set(auto)

    def stand(key):
        ids = [e.id for e, _t, _n in vis[key].members] or [vis[key].main.id]
        return key if key in cover.values() else next((cover[i] for i in ids if i in cover), key)
    rows = [] if fresh else [stand(k) if k in vis else k for k in prefs.favorites if k not in prefs.removed]
    rows = [k for k in dict.fromkeys(rows) if k in allowed or k not in vis]      # a most hiányzó helye megmarad
    room = MAX_FAVORITES - len(starred) - sum(1 for k in rows if k in vis)
    main = {t.main.id: t.key for t in vis.values()}
    used = sorted((k for k in auto if prefs.use_score(k, now) > 0.05),
                  key=lambda k: -prefs.use_score(k, now))
    more = [main[e] for e in suggested if e in main] + used
    more += [k for k in auto if vis[k].main.domain == "light"] + auto
    more = [k for k in dict.fromkeys(stand(k) for k in more) if k in allowed and k not in rows]
    return rows + more[:max(0, room)]


# ------------------------------------------------------------------ kapcsolás
class Expect:
    """A kapcsolás után várt állapot: ezt mutatjuk azonnal, és ehhez mérjük a valódit."""
    STALE = ("hvac_action",)         # amíg az új állapot nem igazolt, ezek még a régit írják le

    def __init__(self, state=None, states=(), attrs=None, tol=0.0, moving=(), start=None):
        self.state, self.attrs, self.start = state, attrs or {}, start
        self.states = frozenset(states) or (frozenset({state}) if state else frozenset())
        self.tol, self.moving = tol, frozenset(moving)

    def overlay(self, st):
        out = dict(st or {})
        if self.state is not None:
            out["state"] = self.state
        out["attributes"] = {**attrs_of(st), **self.attrs}
        for k in self.STALE if out.get("state") != (st or {}).get("state") else ():
            out["attributes"].pop(k, None)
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

    def under_way(self, st):
        """Még nem ért oda, de elindult (redőny, amely nem jelzi, hogy mozog)."""
        return self.start is not None and any(number(attrs_of(st).get(k)) != self.start for k in self.attrs)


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

    `action`: toggle | on | off | stop | pause | level | kelvin | hs | mode. A toggle mindig kimondott
    be- vagy kikapcsolás lesz, így két gyors koppintás sorrendje sem számít."""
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
    if action == "pause":
        return (domain, "pause", {}, Expect("paused", {"paused", "idle"})) if domain == "vacuum" else None
    if action == "mode":
        if domain != "climate" or value not in (a.get("hvac_modes") or []):
            return None
        return domain, "set_hvac_mode", {"hvac_mode": value}, Expect(value)
    if action in ("kelvin", "hs"):
        return _plan_color(domain, a, action, value)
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


def _plan_color(domain, a, action, value):
    if domain != "light":
        return None
    if action == "kelvin":
        k = number(value)
        if k is None or not whites(a):
            return None
        return domain, "turn_on", {"color_temp_kelvin": int(k)}, Expect("on")
    if not (isinstance(value, (list, tuple)) and len(value) == 2 and all(number(v) is not None for v in value)):
        return None
    return domain, "turn_on", {"hs_color": [float(v) for v in value]}, Expect("on")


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
            attrs={"current_position": v}, tol=2, moving={"opening", "closing"}, start=lv["value"])
    return domain, "set_humidity", {"humidity": v}, Expect(attrs={"humidity": v}, tol=1)
