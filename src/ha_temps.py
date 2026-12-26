#!/usr/bin/env python3
"""Pi5 Touch Home – a hőmérséklet-oldal számításai (GTK és hálózat nélkül).

find()      – a ház hőmérői, és hogy alapból melyik legyen az oldalon
History     – az elmúlt nap ötperces értékei, a Home Assistant válaszaiból
scale()     – a hőmérő skálája, spread() – a feliratok helye egy oszlopban
tint(), wet() – hőfok és pára színe

Az oldal a ház mértékegységében számol, a szín mindig Celsius szerint. Név, gyártó vagy nyelv itt sem dönthet.
"""
import math
from datetime import datetime

import ha_model as model

PAGE = "°"                       # az oldal kulcsa a szobák sávjában (a szobák azonosítója más alakú)
STEP_S = 300
SLOTS = 288                      # egy nap ötperces lépésekben; a rács utolsó pontja a most
DAY_S = SLOTS * STEP_S
HOUR = 3600 // STEP_S
RANGES = {6: (5.0, 1), 12: (7.0, 2), 24: (9.0, 3)}      # óra → a lejátszása (mp), hány óránként van szám
BRIDGE = 3                       # ennyi kihagyott lépést (15 perc) még áthidal a görbe
BANDS_MIN, BANDS_MAX = 5, 12
TREND = 0.35                     # °C egy óra alatt: ennyitől melegszik vagy hűl
OTHER_PARTS = 2                  # más célú gép: ennyi olyan része is van, amely nem a levegőt méri
# Egy környezetmérőn is lehet: eszközönként mindegyikből egy nem vall más célú gépre
AIR_CLASSES = frozenset({
    "temperature", "humidity", "absolute_humidity", "carbon_dioxide", "carbon_monoxide", "pm1", "pm25", "pm4", "pm10",
    "aqi", "volatile_organic_compounds", "volatile_organic_compounds_parts", "nitrogen_dioxide", "nitrogen_monoxide",
    "nitrous_oxide", "ozone", "sulphur_dioxide", "pressure", "atmospheric_pressure", "sound_pressure", "moisture",
    "wind_speed", "wind_direction", "precipitation", "precipitation_intensity", "irradiance",
    "motion", "occupancy", "presence"})

COLORS = {
    "dark": ((-8, "#161a5c"), (4, "#113a78"), (13, "#0f4c72"), (18, "#0f5358"), (20.5, "#2c5a3a"), (22, "#74500c"),
             (24, "#8b3a12"), (28, "#7a1c1a")),
    "light": ((-8, "#aab4f2"), (4, "#a5cbf6"), (13, "#9dd8f0"), (18, "#a6e2d8"), (20.5, "#cbe79f"), (22, "#fbd36c"),
              (24, "#ffac7a"), (28, "#ff8d7f")),
}
WET = {"dark": ((20, "#46525f"), (80, "#1c5fa8")), "light": ((20, "#e3e6ea"), (80, "#8fc4f5"))}
INK = {"dark": "#ffffff", "light": "#0d131a"}


# ------------------------------------------------------------------ mértékegység és szín
def convert(v, unit, to):
    """Hőfok egyik mértékegységből a másikba; ismeretlen egység: Celsius."""
    if v is None or unit == to:
        return v
    c = (v - 32) / 1.8 if unit == "°F" else v - 273.15 if unit == "K" else v
    return c * 1.8 + 32 if to == "°F" else c


def first_slot(hours):
    """A rácsban itt kezdődik az utolsó `hours` óra."""
    return SLOTS - hours * HOUR


def degree(unit):
    """Egy sáv ennyi fok: Fahrenheitben kettő, mert az közel ugyanakkora különbség, mint egy Celsius-fok."""
    return 2 if unit == "°F" else 1


def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _between(stops, v):
    if v <= stops[0][0]:
        return _rgb(stops[0][1])
    for (a, ca), (b, cb) in zip(stops, stops[1:], strict=False):
        if v <= b:
            k = (v - a) / (b - a)
            return tuple(round(x + (y - x) * k) for x, y in zip(_rgb(ca), _rgb(cb), strict=True))
    return _rgb(stops[-1][1])


def tint(v, unit, theme):
    """Egy hőfok színe (r, g, b)."""
    return _between(COLORS[theme], convert(v, unit, "°C"))


def wet(v, _unit, theme):
    """Egy páratartalom színe."""
    return _between(WET[theme], v)


# ------------------------------------------------------------------ hőmérők
class Thermometer:
    """Egy hőmérő: `id` az entitásé, `rooms` a szobái (egy hőmérő több szobához is meg lehet adva)."""
    __slots__ = ("id", "key", "name", "rooms", "humidity", "battery", "tile", "default")

    def __init__(self, e, rooms, name):
        self.id, self.key, self.rooms, self.name = e.id, e.key, rooms, name
        self.humidity = self.battery = self.tile = None
        self.default = False


def _gadgets(entities, classes):
    """A más célú gépek: amit a ha_model annak tart, de a levegő mérésén kívül is van benne több minden."""
    extra, seen = {}, set()
    for r in entities:
        dev, eid = r.get("device_id"), r.get("entity_id") or ""
        cls = classes.get(eid)
        if (not dev or r.get("entity_category") or r.get("disabled_by") or cls in model.LAMP_SENSORS
                or model.domain_of(eid) not in model.MACHINE_DOMAINS):
            continue
        if cls in AIR_CLASSES and (dev, cls) not in seen:
            seen.add((dev, cls))
            continue
        extra[dev] = extra.get(dev, 0) + 1
    return {d for d in model.machines(entities, classes) if extra.get(d, 0) >= OTHER_PARTS}


def _own_name(e, single):
    if single and not e.reg.get("name"):
        return str(e.device.get("name_by_user") or e.device.get("name") or e.friendly)
    return e.friendly


def find(layout, states, entities, classes):
    """A ház hőmérői, szobánként: minden hétköznapi hőmérséklet-érzékelő, és a termosztát, ha az eszközének
    nincs külön érzékelője. `default`: alapból az oldalon van-e. Szobánként egy ilyen van: a HA-ban a
    szobához megadott, ennek hiányában az első látható, amely nem más célú gépé. Ami nincs szobában, az
    mind, ha látható."""
    names = dict(layout.rooms)
    by_device, given = {}, {}
    for area, eid in layout.room_sensors.items():
        given.setdefault(eid, []).append(area)
    for e in sorted(layout.ents.values(), key=lambda e: (e.order, e.id)):
        by_device.setdefault(e.device.get("id") or e.id, []).append(e)
    tiles = {i: t for t in layout.tiles.values() for i in (t.readings.get("temperature"), t.main.id) if i}
    out = []
    for group in by_device.values():
        def of(cls, group=group):
            return [e for e in group if e.domain == "sensor" and e.cls == cls and not e.reg.get("hidden_by")]
        temps = [e for e in group if e.domain == "sensor" and e.cls == "temperature" and (e.plain or e.id in given)]
        if not any(e.plain for e in temps):
            temps += [e for e in group if e.domain == "climate" and e.plain
                      and model.number(model.attrs_of(states.get(e.id)).get("current_temperature")) is not None]
        damp, power = [e for e in of("humidity") if e.plain], of("battery")
        for i, e in enumerate(temps):
            area = model.entity_area(e, names)
            t = Thermometer(e, given.get(e.id) or [area], _own_name(e, len(temps) == 1))
            t.humidity = damp[i].id if i < len(damp) else None
            t.battery = power[0].id if power else None
            t.tile = tiles.get(e.id)
            out.append((t, e))
    rank = {a: i for i, (a, _n) in enumerate(layout.rooms)}
    out.sort(key=lambda x: (rank.get(x[0].rooms[0], len(rank)), x[1].order, x[1].id))
    gadgets, by_room = _gadgets(entities, classes), {}
    for t, e in out:
        if e.id in given:
            t.default = True
            continue
        fits = (t.tile is not None and t.tile.visible and t.tile.main.domain not in model.CHANNELS
                and e.device.get("id") not in gadgets and e.device.get("entry_type") != "service")
        if fits and t.rooms[0] == model.OTHER:
            t.default = True
        elif fits and t.rooms[0] not in layout.room_sensors:
            by_room.setdefault(t.rooms[0], []).append((e.domain != "sensor", t.tile.main.domain != "sensor", t))
    for rows in by_room.values():
        min(rows, key=lambda r: r[:2])[2].default = True
    return [t for t, _e in out]


def on_page(t, prefs):
    """Az oldalon van-e: a gazda döntése az első, kizárt szoba és a kinti hőmérő soha."""
    if t.key == prefs.outside or all(a in prefs.rooms_off for a in t.rooms):
        return False
    return t.key in prefs.thermo_on or (t.default and t.key not in prefs.thermo_off)


def reading(st, unit):
    """Egy hőmérő (vagy termosztát) mostani értéke a ház mértékegységében, vagy None."""
    a = model.attrs_of(st)
    if "current_temperature" in a:               # a termosztát értéke már a házé
        return None if (st or {}).get("state") in ("unavailable", None) else model.number(a["current_temperature"])
    return convert(model.number((st or {}).get("state")), a.get("unit_of_measurement"), unit)


def rows(thermometers, prefs, names, get, unit):
    """Minden hőmérő mostani adatai a pillanatképhez: azonosító → elem."""
    alone = {}
    for t in thermometers:
        if on_page(t, prefs):
            for a in t.rooms:
                alone[a] = alone.get(a, 0) + 1
    out = {}
    for t in thermometers:
        room = ", ".join(names[a] for a in t.rooms if a in names and a not in prefs.rooms_off)
        place = model.place_before(t.name, room)
        on, damp, power = on_page(t, prefs), get(t.humidity) if t.humidity else None, get(t.battery) if t.battery else None
        full = f"{place} · {t.name}" if place else t.name
        out[t.id] = {"id": t.id, "key": t.key, "full": full,
                     "label": room if room and all(alone.get(a, 0) < 2 for a in t.rooms) else full,
                     "off": bool(t.rooms) and all(a in prefs.rooms_off for a in t.rooms),
                     "on": on, "outside": t.key == prefs.outside, "value": reading(get(t.id), unit),
                     "humidity_id": t.humidity, "humidity": model.number((damp or {}).get("state")),
                     "battery": model.number((power or {}).get("state")),
                     "tile": t.tile.key if t.tile is not None and t.tile.visible else None}
    return out


# ------------------------------------------------------------------ előzmények
def _bridge(row):
    """A rövid kihagyások kitöltése egyenessel; a hosszabbak hézagok maradnak."""
    last = None
    for i, v in enumerate(row):
        if v is None:
            continue
        if last is not None and 1 < i - last <= BRIDGE + 1:
            a = row[last]
            for k in range(last + 1, i):
                row[k] = a + (v - a) * (k - last) / (i - last)
        last = i
    return row


def from_means(points, end, live=None):
    """A statisztika ötperces átlagaiból a nap rácsa. `points`: [{start, end, mean}], ezredmásodpercben."""
    row = [None] * (SLOTS + 1)
    mids = sorted(((p["start"] + p["end"]) / 2000, model.number(p.get("mean"))) for p in points)
    mids = [(t, v) for t, v in mids if v is not None]
    j = 0
    for i in range(SLOTS + 1):
        at = end - DAY_S + i * STEP_S
        while j + 1 < len(mids) and mids[j + 1][0] <= at:
            j += 1
        near = [m for m in mids[j:j + 2] if abs(m[0] - at) < STEP_S]
        if len(near) == 2 and near[0][0] <= at:
            (a, va), (b, vb) = near
            row[i] = va + (vb - va) * (at - a) / (b - a)
        elif near:
            row[i] = near[0][1]
    row[SLOTS] = live if live is not None else row[SLOTS]
    return _bridge(row)


def from_states(items, end, live=None, unit=None, to=None):
    """Az állapotváltozásokból a nap rácsa: minden pontban az akkor érvényes érték."""
    row, j, now = [None] * (SLOTS + 1), 0, None
    for i in range(SLOTS + 1):
        at = end - DAY_S + i * STEP_S
        while j < len(items) and (model.number(items[j].get("lu")) or 0) <= at:
            a = items[j].get("a")
            v = a.get("current_temperature") if isinstance(a, dict) and "current_temperature" in a else items[j].get("s")
            now, j = convert(model.number(v), unit, to), j + 1
        row[i] = now
    row[SLOTS] = live if live is not None else row[SLOTS]
    return _bridge(row)


class History:
    """`rows`: entity_id → SLOTS + 1 érték, az utolsó az `end` időpontjáé; hézagban None."""

    def __init__(self, end, rows):
        self.end = end
        self.rows = {k: r for k, r in rows.items() if sum(v is not None for v in r[:-1]) > 1}

    def at(self, eid, x, live=None):
        """Az érték a rács `x` helyén (0…SLOTS); a végén a mostani."""
        row = self.rows.get(eid)
        if x >= SLOTS:
            return live
        if row is None:
            return None
        i = max(0, int(x))
        a, b = row[i], live if i + 1 == SLOTS and live is not None else row[i + 1]
        if a is None or b is None:
            return (a if x - i < 0.5 else b)
        return a + (b - a) * (x - i)

    def span(self, eid, first=0):
        vals = [v for v in self.rows.get(eid, ())[first:] if v is not None]
        return (min(vals), max(vals)) if vals else None

    def trend(self, eid, live, unit):
        """1: melegszik, -1: hűl, 0: nem változik vagy nem tudni."""
        old = self.at(eid, SLOTS - HOUR)
        if old is None or live is None:
            return 0
        d = (live - old) / (1.8 if unit == "°F" else 1)
        return 1 if d >= TREND else -1 if d <= -TREND else 0

    def time(self, x):
        return self.end - (SLOTS - x) * STEP_S


def clock(t):
    d = datetime.fromtimestamp(t)
    return f"{d.hour}:{d.minute:02d}"


def when(t, end):
    """Egy múltbeli időpont öt percre kerekítve: „Ma 6:05”, „Tegnap 18:50”."""
    t = round(t / STEP_S) * STEP_S
    same = datetime.fromtimestamp(t).date() == datetime.fromtimestamp(end).date()
    return f"{'Ma' if same else 'Tegnap'} {clock(t)}"


def hour_marks(start, end, every):
    """[(időpont, „18:00”)]: a helyi idő szerint `every`-vel osztható egész órák."""
    d = datetime.fromtimestamp(start)
    t, out = start + (3600 - d.minute * 60 - d.second) % 3600 - d.microsecond / 1e6, []
    while t <= end:
        h = datetime.fromtimestamp(t + 1).hour
        if h % every == 0:
            out.append((t, f"{h}:00"))
        t += 3600
    return out


# ------------------------------------------------------------------ a skála és a feliratok helye
def scale(spans, step=1):
    """(alja, teteje) a szobák [(legkisebb, legnagyobb)] értékeihez, egész sávokra kerekítve. Ha nem fér ki
    minden, a legtöbb szobához igazodik, a kilógó a szélén marad."""
    if not spans:
        return 18 * step, (18 + BANDS_MIN) * step
    spans = [(a / step, b / step) for a, b in spans]
    low, high = min(a for a, _b in spans), max(b for _a, b in spans)
    if math.ceil(high) - math.floor(low) > BANDS_MAX:
        mids = sorted((a + b) / 2 for a, b in spans)
        mid = mids[len(mids) // 2]

        def inside(s, w):
            a, b = max(s[0], w), min(s[1], w + BANDS_MAX)
            return 0.0 if b < a else 1.0 if s[1] == s[0] else (b - a) / (s[1] - s[0])
        w = max(range(math.floor(low), math.ceil(high) - BANDS_MAX + 1),
                key=lambda w: (round(sum(inside(s, w) for s in spans), 3), -abs(w + BANDS_MAX / 2 - mid)))
        most = [s for s in spans if inside(s, w) >= 0.5] or [(w, w + BANDS_MAX)]
        low, high = max(w, min(a for a, _b in most)), min(w + BANDS_MAX, max(b for _a, b in most))
    lo, hi = math.floor(low), math.ceil(high)
    while hi - lo < BANDS_MIN:
        if hi - high <= low - lo:
            hi += 1
        else:
            lo -= 1
    return lo * step, hi * step


def assign(values, columns, old=None):
    """Szoba → oszlop, hőfok szerint egymás után osztva, hogy egy oszlopba távoli hőfokok kerüljenek. A régi
    helyek megmaradnak, az új szoba a legüresebb oszlopba kerül. `values`: {szoba: hőfok vagy None}."""
    out = {k: c for k, c in (old or {}).items() if k in values and c < columns}
    ranked = sorted(values, key=lambda k: -values[k] if values[k] is not None else math.inf)
    if not out:
        return {k: i % columns for i, k in enumerate(ranked)}
    for k in ranked:
        if k not in out:
            used = list(out.values())
            out[k] = min(range(columns), key=lambda c: (used.count(c), c))
    return out


def reorder(order, want, slack):
    """Az oszlop sorrendje fölülről; két felirat csak akkor cserél helyet, ha már `slack`-nél jobban elhagyták
    egymást, így egyforma hőfokoknál nem ugrálnak."""
    rows = list(order)
    for _ in rows:
        for i in range(len(rows) - 1):
            if want[rows[i]] > want[rows[i + 1]] + slack:
                rows[i], rows[i + 1] = rows[i + 1], rows[i]
    return rows


def spread(want, gap, top, bottom):
    """A felülről lefelé rendezett helyek legalább `gap` távolságra, a lehető legkisebb elmozdítással."""
    blocks = []                      # [összeg, darab]: az egymást érő feliratok együtt mozdulnak
    for i, y in enumerate(want):
        blocks.append([y - i * gap, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, n = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += n
    flat = [s / n for s, n in blocks for _ in range(n)]
    last = max(top, bottom - (len(want) - 1) * gap)
    return [max(top, min(last, y)) + i * gap for i, y in enumerate(flat)]
