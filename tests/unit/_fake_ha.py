"""Ál-Home Assistant a tesztekhez: WebSocket API kitalált házzal (csak a Python alapkönyvtára).

A tesztekből: with FakeHA() as ha: ... (saját szálon fut, a metódusai bármely szálról hívhatók).
Kézi próbához:  python3 _fake_ha.py --port 18123 --token-file <fájl> [--noise 5]
a szabványos bemeneten parancsok: state <entity_id> <érték> | attrs <entity_id> <JSON> | reject <entity_id> | mute <entity_id>
| rename <entity_id> <név> | remove <entity_id> | drop | down | up | log
Minden név, szoba és azonosító kitalált. A kulcs futáskor készül, a tárolóban nincs.
"""
import argparse
import asyncio
import base64
import json
import math
import os
import random
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_HERE, "..", "..", "src"), os.path.join(_HERE, "..", "src")):
    if os.path.isdir(_p):
        sys.path.insert(0, os.path.abspath(_p))
        break
import ha_ws  # noqa: E402


def make_token(name="proba"):
    """Kitalált, de formára a valódival egyező kulcs (három részes JWT)."""
    def part(obj):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return ".".join((part({"alg": "HS256", "typ": "JWT"}),
                     part({"iss": f"{name:0<32}", "iat": 1700000000, "exp": 2000000000}),
                     part((name * 32).encode()[:32])))


class House:
    """A nyilvántartások és állapotok összerakása."""

    def __init__(self):
        self.areas, self.devices, self.entities, self.states = [], [], [], {}
        self.unit = "°C"
        self.day = {}                # entity_id → fn(hány órája) → érték vagy None: az elmúlt nap
        self.no_stats = set()        # ezekhez csak nyers előzmény van
        self.recorder = True         # False: ki van kapcsolva a naplózás
        self.extra = {}              # időjárás → ad-e hőérzetet és csapadékesélyt

    def area(self, area_id, name, thermometer=None, icon=None):
        self.areas.append({"area_id": area_id, "name": name, "temperature_entity_id": thermometer,
                           "humidity_entity_id": None, "floor_id": None, "icon": icon})

    def device(self, name, area=None, **kw):
        d = {"id": f"dev{len(self.devices):03d}", "name": name, "name_by_user": None,
             "area_id": area, "disabled_by": None, "entry_type": None, **kw}
        self.devices.append(d)
        return d

    def entity(self, eid, state="on", dev=None, name=None, cat=None, reg=True, attrs=None, **kw):
        a = dict(attrs or {})
        full = f"{dev['name_by_user'] or dev['name']} {name}" if dev and name else (
            name or (dev["name_by_user"] or dev["name"] if dev else eid))
        if reg:
            r = {"entity_id": eid, "id": f"reg{len(self.entities):04d}", "unique_id": f"u-{eid}",
                 "device_id": dev["id"] if dev else None, "area_id": None, "name": None,
                 "original_name": name, "entity_category": cat, "hidden_by": None,
                 "disabled_by": None, "platform": "demo", "has_entity_name": True, **kw}
            self.entities.append(r)
            full = r["name"] or full
            if r["disabled_by"]:
                return r
        a.setdefault("friendly_name", full)
        self.states[eid] = {"entity_id": eid, "state": str(state), "attributes": a,
                            "last_changed": "2026-01-01T00:00:00+00:00"}
        return self.entities[-1] if reg else None

    def sensor(self, eid, state, cls, unit, dev, name, cat=None, **kw):
        return self.entity(eid, state, dev, name, cat,
                           attrs={"device_class": cls, "unit_of_measurement": unit}, **kw)

    def radio(self, oid, dev, battery=False):
        """Ami szinte minden vezeték nélküli eszközhöz jár: jelerősség, frissítés, akkumulátor."""
        self.sensor(f"sensor.{oid}_signal", -61, "signal_strength", "dBm", dev, "Jelerősség",
                    "diagnostic")
        self.entity(f"update.{oid}", "off", dev, "Frissítés", "config")
        if battery:
            self.sensor(f"sensor.{oid}_battery", 87, "battery", "%", dev, "Akkumulátor", "diagnostic")


DIM = {"supported_color_modes": ["brightness"]}


def demo_house(total=400):
    """Egy átlagos, bőven felszerelt lakás `total` entitással."""
    h = House()
    rooms = [("nappali", "Nappali"), ("konyha", "Konyha"), ("halo", "Hálószoba"),
             ("gyerek", "Gyerekszoba"), ("furdo", "Fürdőszoba"), ("eloszoba", "Előszoba"),
             ("garazs", "Garázs"), ("padlas", "Padlás")]
    for aid, name in rooms:
        h.area(aid, name, "sensor.homero_nappali_temperature" if aid == "nappali" else None)
    # 12 lámpa
    for i, (area, name) in enumerate([
            ("nappali", "Nappali állólámpa"), ("nappali", "Nappali mennyezeti lámpa"),
            ("nappali", "Olvasólámpa"), ("konyha", "Konyha pultvilágítás"),
            ("konyha", "Konyha mennyezeti lámpa"), ("halo", "Hálószoba éjjelilámpa"),
            ("halo", "Hálószoba mennyezeti lámpa"), ("gyerek", "Gyerekszoba lámpa"),
            ("furdo", "Tükörvilágítás"), ("furdo", "Fürdőszoba lámpa"),
            ("eloszoba", "Előszoba lámpa"), (None, "Kerti lámpa")]):
        d = h.device(name, area)
        on = i in (0, 3, 7)
        h.entity(f"light.lampa_{i}", "on" if on else "off", d,
                 attrs={**DIM, "brightness": 128 if on else None})
        h.radio(f"lampa_{i}", d)
        h.entity(f"select.lampa_{i}_power_on", "previous", d, "Bekapcsoláskor", "config")
        h.entity(f"number.lampa_{i}_transition", "1", d, "Átmenet", "config")
        h.entity(f"button.lampa_{i}_identify", "unknown", d, "Azonosítás", "config")
    # 8 konnektor fogyasztásméréssel
    for i, (area, name) in enumerate([
            ("nappali", "Tévé"), ("nappali", "Karácsonyfa"), ("konyha", "Kávéfőző"),
            ("konyha", "Hűtő"), ("halo", "Ágymelegítő"), ("gyerek", "Számítógép"),
            ("furdo", "Mosógép"), ("garazs", "Töltő")]):
        d = h.device(name, area)
        h.entity(f"switch.dugalj_{i}", "on" if i % 2 else "off", d, attrs={"device_class": "outlet"})
        h.sensor(f"sensor.dugalj_{i}_power", 40 + i, "power", "W", d, "Teljesítmény")
        h.sensor(f"sensor.dugalj_{i}_energy", 12.5 + i, "energy", "kWh", d, "Energia")
        h.sensor(f"sensor.dugalj_{i}_voltage", 231, "voltage", "V", d, "Feszültség", "diagnostic")
        h.sensor(f"sensor.dugalj_{i}_current", 0.2, "current", "A", d, "Áram", "diagnostic")
        h.sensor(f"sensor.dugalj_{i}_temperature", 35, "temperature", "°C", d, "Hőmérséklet", "diagnostic")
        h.entity(f"switch.dugalj_{i}_led", "on", d, "Jelzőfény", "config")
        h.entity(f"switch.dugalj_{i}_lock", "off", d, "Gyerekzár", "config")
        h.entity(f"button.dugalj_{i}_restart", "unknown", d, "Újraindítás", "config")
        h.radio(f"dugalj_{i}", d)
    # 3 kétcsatornás kapcsoló
    for i, (area, name) in enumerate([("garazs", "Garázs kapcsoló"), ("eloszoba", "Falikapcsoló"),
                                      ("konyha", "Konyha kapcsoló")]):
        d = h.device(name, area)
        for ch, side in ((1, "bal"), (2, "jobb")):
            h.entity(f"switch.fali_{i}_{ch}", "off", d, side)
            h.sensor(f"sensor.fali_{i}_{ch}_power", 0, "power", "W", d, f"{side} teljesítmény")
        h.radio(f"fali_{i}", d)
    # 5 hőmérő
    for area, name in (("nappali", "Hőmérő nappali"), ("konyha", "Hőmérő konyha"),
                       ("halo", "Hőmérő háló"), ("gyerek", "Hőmérő gyerek"), ("furdo", "Hőmérő fürdő")):
        d, o = h.device(name, area), f"homero_{area}"
        h.sensor(f"sensor.{o}_temperature", 21.5, "temperature", "°C", d, "Hőmérséklet")
        h.sensor(f"sensor.{o}_humidity", 45, "humidity", "%", d, "Páratartalom")
        h.radio(o, d, battery=True)
    # 6 nyitásérzékelő (a belső hőmérőjük diagnosztikai)
    for i, (area, name, cls) in enumerate([
            ("eloszoba", "Bejárati ajtó", "door"), ("nappali", "Nappali teraszajtó", "door"),
            ("konyha", "Konyha ablak", "window"), ("halo", "Hálószoba ablak", "window"),
            ("gyerek", "Gyerekszoba ablak", "window"), ("furdo", "Fürdőszoba ablak", "window")]):
        d = h.device(name, area)
        h.entity(f"binary_sensor.nyitas_{i}", "on" if i == 2 else "off", d, attrs={"device_class": cls})
        h.sensor(f"sensor.nyitas_{i}_temperature", 20, "temperature", "°C", d, "Belső hőmérséklet", "diagnostic")
        h.radio(f"nyitas_{i}", d, battery=True)
    # 4 mozgásérzékelő: maguk nem látszanak, az egyikben hőmérő is van
    for i, area in enumerate(("eloszoba", "konyha", "garazs", "furdo")):
        d = h.device(f"Mozgásérzékelő {i + 1}", area)
        h.entity(f"binary_sensor.mozgas_{i}", "off", d, attrs={"device_class": "motion"})
        h.sensor(f"sensor.mozgas_{i}_lux", 120, "illuminance", "lx", d, "Fényerő")
        if i == 2:
            h.sensor(f"sensor.mozgas_{i}_temperature", 14, "temperature", "°C", d, "Hőmérséklet")
        h.radio(f"mozgas_{i}", d, battery=True)
    # víz, füst + gáz
    for i, (area, name) in enumerate([("furdo", "Vízérzékelő mosógép"), ("konyha", "Vízérzékelő mosogató")]):
        d = h.device(name, area)
        h.entity(f"binary_sensor.viz_{i}", "off", d, attrs={"device_class": "moisture"})
        h.radio(f"viz_{i}", d, battery=True)
    d = h.device("Füstérzékelő", "eloszoba")
    h.entity("binary_sensor.fust", "off", d, attrs={"device_class": "smoke"})
    h.entity("binary_sensor.fust_co", "off", d, "CO", attrs={"device_class": "carbon_monoxide"})
    h.radio("fust", d, battery=True)
    # fűtés, redőny, kapu, ventilátor, párásító, porszívó
    for area, name in (("nappali", "Nappali fűtés"), ("halo", "Hálószoba fűtés"), ("gyerek", "Gyerekszoba fűtés")):
        d = h.device(name, area)
        h.entity(f"climate.futes_{area}", "heat", d, attrs={
            "hvac_modes": ["off", "heat"], "temperature": 21.0, "current_temperature": 20.4,
            "min_temp": 5, "max_temp": 30, "target_temp_step": 0.5, "supported_features": 385})
        h.entity(f"switch.futes_{area}_window", "on", d, "Ablakfigyelés", "config")
        h.entity(f"number.futes_{area}_offset", "0", d, "Eltolás", "config")
        h.radio(f"futes_{area}", d, battery=True)
    for area, name in (("nappali", "Nappali redőny"), ("halo", "Hálószoba redőny"),
                       ("gyerek", "Gyerekszoba redőny"), ("konyha", "Konyha redőny")):
        d = h.device(name, area)
        h.entity(f"cover.redony_{area}", "open", d,
                 attrs={"device_class": "shutter", "current_position": 100, "supported_features": 15})
        h.radio(f"redony_{area}", d)
    d = h.device("Garázskapu", "garazs")
    h.entity("cover.garazskapu", "closed", d, attrs={"device_class": "garage"})
    h.entity("binary_sensor.garazskapu", "off", d, "Állás", attrs={"device_class": "garage_door"})
    d = h.device("Mennyezeti ventilátor", "halo")
    h.entity("fan.ventilator", "off", d, attrs={"percentage": 0, "percentage_step": 25})
    h.entity("light.ventilator", "off", d, "Lámpa", attrs={**DIM, "brightness": None})
    d = h.device("Párásító", "gyerek")
    h.entity("humidifier.parasito", "off", d, attrs={"humidity": 50, "min_humidity": 30, "max_humidity": 70})
    d = h.device("Porszívó", "nappali")
    h.entity("vacuum.porszivo", "docked", d, attrs={"supported_features": 12316})
    for i, part in enumerate(("Kefe", "Szűrő", "Oldalkefe", "Terület", "Idő")):
        h.entity(f"sensor.porszivo_{i}", 80, d, part, "diagnostic")
    h.radio("porszivo", d, battery=True)
    # ami nem látszhat
    for i, area in enumerate(("nappali", "konyha", "halo")):
        d = h.device(f"Hangszóró {i + 1}", area)
        h.entity(f"media_player.hangszoro_{i}", "idle", d)
        h.entity(f"switch.hangszoro_{i}_dnd", "off", d, "Ne zavarj", "config")
    d = h.device("Okoszár", "eloszoba")
    h.entity("lock.bejarat", "locked", d)
    h.radio("zar", d, battery=True)
    for i in range(2):
        d = h.device(f"Kamera {i + 1}", "udvar" if i else "garazs")
        h.entity(f"camera.kamera_{i}", "idle", d)
        h.entity(f"switch.kamera_{i}_detect", "on", d, "Észlelés", "config")
    d = h.device("Hirdetésszűrő", entry_type="service")
    h.entity("switch.hirdetesszuro", "on", d, "Védelem")
    for i in range(2):
        d = h.device(f"Telefon {i + 1}")
        h.sensor(f"sensor.telefon_{i}_battery", 60, "battery", "%", d, "Akkumulátor")
        h.entity(f"device_tracker.telefon_{i}", "home", d)
        for j in range(6):
            h.entity(f"sensor.telefon_{i}_{j}", "x", d, f"Adat {j}")
    h.entity("light.osszes_lampa", "on", name="Összes lámpa", platform="group",
             attrs={**DIM, "entity_id": ["light.lampa_0", "light.lampa_1"], "brightness": 128})
    d = h.device("Rejtett lámpatest", "eloszoba")
    h.entity("light.rejtett_1", "off", d, "1", hidden_by="user", attrs=DIM)
    h.entity("light.rejtett_2", "off", d, "2", hidden_by="user", attrs=DIM)
    r = h.entity("light.csillar", "off", name="Előszoba csillár", platform="group",
                 attrs={**DIM, "entity_id": ["light.rejtett_1", "light.rejtett_2"]})
    r["area_id"] = "eloszoba"
    d = h.device("Letiltott konnektor", "garazs")
    h.entity("switch.letiltott", "on", d, disabled_by="user")
    for i in range(20):
        h.entity(f"automation.auto_{i}", "on", name=f"Automatizmus {i + 1}")
    for i in range(6):
        h.entity(f"script.szkript_{i}", "off", name=f"Szkript {i + 1}")
        h.entity(f"scene.jelenet_{i}", "unknown", name=f"Jelenet {i + 1}")
        h.entity(f"input_boolean.seged_{i}", "off", name=f"Segéd {i + 1}")
    for eid, st in (("sun.sun", "above_horizon"), ("weather.otthon", "sunny"), ("person.lako", "home"),
                    ("zone.home", "1"), ("todo.bevasarlas", "3")):
        h.entity(eid, st, reg=eid.startswith("todo"))
    d = h.device("Kiszolgáló", entry_type="service")
    i = 0
    while len(h.states) < total:
        h.entity(f"sensor.kiszolgalo_{i}", i, d, f"Mérőszám {i}", "diagnostic")
        i += 1
    return h


def panel_house():
    """12 szoba, kb. 40 látható eszköz: az Otthon ablak próbájához, hosszú nevekkel és mindenféle fajtával."""
    h = House()
    rooms = ("Konyha", "Nappali", "Hálószoba", "Gyerekszoba", "Fürdő", "Kisfürdő", "Előszoba", "Dolgozó",
             "Kamra", "Garázs", "Terasz", "Kert")
    ids = {n: f"szoba_{i}" for i, n in enumerate(rooms)}
    for n in rooms:
        h.area(ids[n], n)
    n = [0]

    def dev(room, name):
        n[0] += 1
        return h.device(name, ids.get(room)), f"e{n[0]:02d}"

    def light(room, name, on=False, level=60, dim=True):
        d, o = dev(room, name)
        h.entity(f"light.{o}", "on" if on else "off", d, attrs={
            **DIM, "brightness": round(level * 2.55) if on else None} if dim else {"supported_color_modes": ["onoff"]})

    def plug(room, name, watt=None):
        d, o = dev(room, name)
        h.entity(f"switch.{o}", "off" if watt is None else "on", d, attrs={"device_class": "outlet"})
        h.sensor(f"sensor.{o}_power", watt or 0, "power", "W", d, "Teljesítmény")

    def climate(room, name, temp, hum):
        d, o = dev(room, name)
        h.sensor(f"sensor.{o}_t", temp, "temperature", "°C", d, "Hőmérséklet")
        h.sensor(f"sensor.{o}_h", hum, "humidity", "%", d, "Páratartalom")

    def binary(room, name, cls, on=False):
        d, o = dev(room, name)
        h.entity(f"binary_sensor.{o}", "on" if on else "off", d, attrs={"device_class": cls})

    def cover(room, name, pos, cls="shutter"):
        d, o = dev(room, name)
        h.entity(f"cover.{o}", "open" if pos else "closed", d, attrs={
            "device_class": cls, "current_position": pos, "supported_features": 15})

    light("Konyha", "Konyha pultvilágítás", True, 70)
    light("Konyha", "Konyha étkezőlámpa")
    plug("Konyha", "Kávéfőző")
    plug("Konyha", "Hűtő", 84.3)
    climate("Konyha", "Konyha levegő", 22.4, 51)
    binary("Konyha", "Mosogató alatt", "moisture")
    binary("Konyha", "Konyhaablak", "window")
    light("Nappali", "Nappali állólámpa", True, 35)
    light("Nappali", "Nappali nagyon hosszú nevű mennyezeti lámpasor")
    plug("Nappali", "Karácsonyfa", 18)
    d, o = dev("Nappali", "Nappali fűtés")
    h.entity(f"climate.{o}", "heat", d, attrs={
        "hvac_modes": ["off", "heat"], "temperature": 21.5, "current_temperature": 20.9, "min_temp": 5,
        "max_temp": 30, "target_temp_step": 0.5, "supported_features": 385})
    cover("Nappali", "Nappali redőny", 60)
    d, o = dev("Nappali", "Porszívó")
    h.entity(f"vacuum.{o}", "docked", d, attrs={"supported_features": 12316})
    h.sensor(f"sensor.{o}_battery", 86, "battery", "%", d, "Akkumulátor", "diagnostic")
    binary("Nappali", "Teraszajtó", "door", True)
    climate("Nappali", "Nappali levegő", 20.9, 46)
    light("Hálószoba", "Éjjeli lámpa")
    d, o = dev("Hálószoba", "Párásító")
    h.entity(f"humidifier.{o}", "on", d, attrs={"humidity": 50, "min_humidity": 30, "max_humidity": 70})
    h.sensor(f"sensor.{o}_h", 43, "humidity", "%", d, "Páratartalom")
    cover("Hálószoba", "Hálószoba redőny", 0)
    climate("Hálószoba", "Hálószoba levegő", 19.8, 43)
    light("Gyerekszoba", "Gyerekszoba csillagos ég", True, 10)
    d, o = dev("Gyerekszoba", "Mennyezeti ventilátor")
    h.entity(f"fan.{o}", "on", d, attrs={"percentage": 40, "percentage_step": 20})
    climate("Gyerekszoba", "Gyerekszoba levegő", 21.1, 47)
    light("Fürdő", "Tükörlámpa", dim=False)
    plug("Fürdő", "Mosógép", 320)
    climate("Fürdő", "Fürdő levegő", 23.1, 62)
    light("Kisfürdő", "Kisfürdő lámpa")
    binary("Kisfürdő", "Vízóra", "moisture")
    light("Előszoba", "Előszoba lámpa")
    d, o = dev("Előszoba", "Okoszár")
    h.entity(f"lock.{o}", "locked", d)
    binary("Előszoba", "Füstjelző", "smoke")
    binary("Előszoba", "Bejárati ajtó", "door")
    light("Dolgozó", "Íróasztal")
    plug("Dolgozó", "Nyomtató")
    climate("Dolgozó", "Dolgozó levegő", 21.7, 44)
    light("Kamra", "Kamra lámpa")
    d, o = dev("Garázs", "Garázskapu")
    h.entity(f"cover.{o}", "closed", d, attrs={"device_class": "garage", "supported_features": 3})
    binary("Garázs", "Garázs ablak", "window")
    light("Terasz", "Terasz fényfüzér")
    climate("Kert", "Kinti levegő", -1.2, 81)
    plug("Kert", "Öntözőszivattyú")
    plug(None, "Hordozható konnektor")
    for i in range(3):
        h.entity(f"scene.jelenet_{i}", "unknown", name=f"Jelenet {i + 1}")
    return h


def detail_house():
    """Minden részletablak-fajtából egy, több azonos „Lámpa” névvel (36b)."""
    h = House()
    for aid, name in (("konyha", "Konyha"), ("nappali", "Nappali"), ("halo", "Hálószoba"), ("muhely", "Műhely")):
        h.area(aid, name)
    d = h.device("Lámpa", "konyha")
    h.entity("light.szines", "on", d, attrs={
        "supported_color_modes": ["color_temp", "xy"], "color_mode": "color_temp", "brightness": 178,
        "color_temp_kelvin": 2700, "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 5000})
    for cls, unit in (("power", "W"), ("energy", "kWh"), ("voltage", "V"), ("current", "A")):
        h.sensor(f"sensor.szines_{cls}", 7, cls, unit, d, cls)
    h.entity("select.szines_effekt", "nincs", d, "Effekt")
    h.radio("szines", d)
    h.entity("light.feher", "on", h.device("Lámpa", "nappali"), attrs={
        "supported_color_modes": ["color_temp"], "color_mode": "color_temp", "brightness": 90,
        "color_temp_kelvin": 4000, "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6500})
    h.entity("light.fenyero", "off", h.device("Lámpa", "halo"), attrs={**DIM, "brightness": None})
    h.entity("light.egyszeru", "off", h.device("Éjjeli lámpa", "halo"), attrs={"supported_color_modes": ["onoff"]})
    d = h.device("Nyomtató X1", "muhely")
    h.entity("light.nyomtato", "off", d, "Lámpa", attrs={"supported_color_modes": ["onoff"]})
    for i, part in enumerate(("Haladás", "Réteg", "Hátralévő idő", "Állapot", "Fúvóka")):
        h.entity(f"sensor.nyomtato_{i}", i, d, part)
    d = h.device("Kávéfőző", "konyha")
    h.entity("switch.dugalj", "on", d, attrs={"device_class": "outlet"})
    h.sensor("sensor.dugalj_power", 84.3, "power", "W", d, "Teljesítmény")
    h.entity("switch.sima", "off", h.device("Hordozható"), attrs={"device_class": "outlet"})
    d = h.device("Fűtés", "nappali")
    h.entity("climate.futes", "heat", d, attrs={
        "hvac_modes": ["off", "heat"], "temperature": 21.5, "current_temperature": 20.9, "min_temp": 5,
        "max_temp": 30, "target_temp_step": 0.5, "supported_features": 385})
    h.radio("futes", d, battery=True)
    h.entity("climate.klima", "cool", h.device("Klíma", "halo"), attrs={
        "hvac_modes": ["off", "cool", "heat_cool", "dry", "fan_only"], "temperature": 24, "current_temperature": 26.2,
        "min_temp": 16, "max_temp": 30, "target_temp_step": 1, "supported_features": 387})
    h.entity("cover.redony", "open", h.device("Redőny", "nappali"), attrs={
        "device_class": "shutter", "current_position": 60, "supported_features": 15})
    h.entity("cover.vaszon", "closed", h.device("Vászon", "nappali"), attrs={"device_class": "blind", "supported_features": 3})
    h.entity("cover.kapu", "closed", h.device("Kapu"), attrs={"device_class": "garage", "supported_features": 3})
    d = h.device("Mennyezeti ventilátor", "halo")
    h.entity("fan.venti", "on", d, attrs={"percentage": 40, "percentage_step": 20, "supported_features": 1})
    h.entity("light.venti", "off", d, "Lámpa", attrs={**DIM, "brightness": None})
    d = h.device("Párásító", "halo")
    h.entity("humidifier.para", "on", d, attrs={"humidity": 50, "min_humidity": 30, "max_humidity": 70})
    h.sensor("sensor.para_h", 43, "humidity", "%", d, "Páratartalom")
    d = h.device("Porszívó", "nappali")
    h.entity("vacuum.porszivo", "docked", d, attrs={"supported_features": 12316})
    h.sensor("sensor.porszivo_battery", 86, "battery", "%", d, "Akkumulátor", "diagnostic")
    d = h.device("Levegő", "konyha")
    h.sensor("sensor.levego_t", 22.4, "temperature", "°C", d, "Hőmérséklet")
    h.sensor("sensor.levego_h", 51, "humidity", "%", d, "Páratartalom")
    h.radio("levego", d, battery=True)
    d = h.device("Konyhaablak", "konyha")
    h.entity("binary_sensor.ablak", "on", d, attrs={"device_class": "window"})
    h.radio("ablak", d, battery=True)
    h.entity("binary_sensor.viz", "off", h.device("Mosogató alatt", "konyha"), attrs={"device_class": "moisture"})
    h.entity("lock.zar", "locked", h.device("Bejárati zár"))
    h.entity("scene.este", "unknown", name="Esti fények")
    return h


def group_house():
    """Más nyelvű ház (angol és spanyol nevek) mindenféle csoporttal: átfedő, egymásba ágyazott, körbeérő, több
    szobás, HA-ban elrejtett tagú (36c). A szobák sorrendje szándékosan nem ábécé szerinti."""
    h = House()
    for aid, name in (("cocina", "Cocina"), ("living", "Living room"), ("patio", "Patio"), ("dorm", "Dormitorio")):
        h.area(aid, name)

    def lamp(oid, name, area, on=False, **kw):
        h.entity(f"light.{oid}", "on" if on else "off", h.device(name, area),
                 attrs={**DIM, "brightness": 153 if on else None}, **kw)

    def group(eid, name, members, area=None, attr="entity_id", state="off", **attrs):
        r = h.entity(eid, state, name=name, platform="group", attrs={**attrs, attr: members})
        r["area_id"] = area
    h.sensor("sensor.cocina_t", 21, "temperature", "°C", h.device("Aire", "cocina"), "Temperatura")
    h.entity("switch.cafetera", "off", h.device("Cafetera", "cocina"), attrs={"device_class": "outlet"})
    for i in (1, 2, 3):
        lamp(f"techo_{i}", f"Techo {i}", "cocina", on=i == 1)
    lamp("barra", "Barra", "cocina")
    lamp("sofa", "Sofa lamp", "living", on=True)
    lamp("shelf", "Shelf lamp", "living")
    for i in (1, 2):
        lamp(f"farol_{i}", f"Farol {i}", "patio", hidden_by="user")
    group("light.techo", "Techo", [f"light.techo_{i}" for i in (1, 2, 3)], state="on", **DIM)
    group("light.cocina", "Cocina todo", ["light.techo", "light.barra"], attr="group_entities", state="on", **DIM)
    group("light.mostrador", "Mostrador", ["light.barra", "light.techo_3"], **DIM)            # átfedi az előzőt
    group("light.casa", "Whole house", ["light.cocina", "light.sofa", "light.shelf"], state="on", **DIM)
    group("light.abajo", "Downstairs", ["light.techo_1", "light.sofa"], area="living", state="on", **DIM)
    group("light.faroles", "Faroles", ["light.farol_1", "light.farol_2"], **DIM)
    group("light.solo", "Solo", ["light.shelf"], **DIM)
    group("light.bucle_a", "Bucle A", ["light.bucle_b", "light.sofa"], state="on", **DIM)
    group("light.bucle_b", "Bucle B", ["light.bucle_a", "light.shelf"], state="on", **DIM)
    for i, pos in ((1, 100), (2, 0)):
        h.entity(f"cover.persiana_{i}", "open" if pos else "closed", h.device(f"Persiana {i}", "dorm"), attrs={
            "device_class": "shutter", "current_position": pos, "supported_features": 15})
        h.entity(f"switch.enchufe_{i}", "off", h.device(f"Enchufe {i}", "dorm"), attrs={"device_class": "outlet"})
        h.entity(f"fan.fan_{i}", "off", h.device(f"Fan {i}", "living"), attrs={"percentage": 0, "percentage_step": 25})
    group("cover.persianas", "Persianas", ["cover.persiana_1", "cover.persiana_2"], state="open",
          current_position=50, supported_features=15)
    group("switch.enchufes", "Enchufes", ["switch.enchufe_1", "switch.enchufe_2"])
    group("fan.fans", "Fans", ["fan.fan_1", "fan.fan_2"], percentage=0, percentage_step=25)
    h.entity("scene.noche", "unknown", name="Noche", attrs={"entity_id": ["light.sofa", "light.barra"]})
    return h


TINTS = {"piros": (0, 100), "narancs": (30, 100), "zöld": (120, 100), "kék": (240, 100), "lila": (275, 90), "rózsaszín": (330, 60)}


def tint_house():
    """A bekapcsolt csempék minden színe: fehér és színes lámpák több fényerőn, vegyes csoportok, klíma minden
    üzemmódban (dolgozik, vár, nem jelenti), és ami a kiemelőszínt kapja."""
    h = House()
    names = {"gyenge": "Fehér, gyenge", "eros": "Fehér, erős", "szines": "Színes", "vegyes": "Vegyes",
             "klima": "Klíma", "tobbi": "Többi"}
    for aid, name in names.items():
        h.area(aid, name)
    n = [0]

    def add(domain, name, area, state, **attrs):
        n[0] += 1
        eid = f"{domain}.t{n[0]:03d}"
        h.entity(eid, state, h.device(name, area), attrs=attrs)
        return eid

    def lamp(name, area, level, kelvin=None, hs=None):
        mode = {"color_mode": "hs", "hs_color": list(hs)} if hs else {"color_mode": "color_temp", "color_temp_kelvin": kelvin}
        return add("light", name, area, "on" if level else "off", supported_color_modes=["color_temp", "hs"],
                   min_color_temp_kelvin=2000, max_color_temp_kelvin=6500,
                   **({"brightness": max(1, round(level * 2.55)), **mode} if level else {"brightness": None}))

    def group(name, members):
        r = h.entity(f"light.g{len(h.entities)}", "on", name=name, platform="group", attrs={
            **DIM, "brightness": 180, "entity_id": members})
        r["area_id"] = "vegyes"
    for area, levels in (("gyenge", (1, 10)), ("eros", (53, 100))):
        for level in levels:
            for k in (2000, 2700, 3300, 4200, 5200, 6500):
                lamp(f"{k} K", area, level, k)
    for level in (10, 100):
        for name, hs in TINTS.items():
            lamp(name.capitalize(), "szines", level, hs=hs)
    lamp("Mint eddig", "vegyes", 75, 2700)
    lamp("Kikapcsolva", "vegyes", 0)
    add("light", "Csak ki-be", "vegyes", "on", supported_color_modes=["onoff"], color_mode="onoff")
    group("Fehérek", [lamp("Meleg tag", "vegyes", 80, 2700), lamp("Hideg tag", "vegyes", 40, 5200)])
    group("Eltérők", [lamp("Kék tag", "vegyes", 90, hs=TINTS["kék"]), lamp("Piros tag", "vegyes", 30, hs=TINTS["piros"])])
    group("Rokonok", [lamp("Narancs tag", "vegyes", 60, hs=TINTS["narancs"]), lamp("Sárga tag", "vegyes", 60, hs=(48, 90))])
    acts = {"cool": "cooling", "heat": "heating", "dry": "drying", "fan_only": "fan"}
    for name, mode, act in (*((m, m, a) for m, a in acts.items()), *((m, m, "idle") for m in acts),
                            ("Automata hűt", "auto", "cooling"), ("Automata vár", "auto", "idle"),
                            ("Néma automata", "heat_cool", None), ("Ki", "off", "off")):
        add("climate", {"cool": "Hűtés", "heat": "Fűtés", "dry": "Szárítás", "fan_only": "Szellőzés"}.get(name, name), "klima",
            mode, hvac_modes=["off", *acts, "auto", "heat_cool"], temperature=24, current_temperature=23, min_temp=16,
            max_temp=30, target_temp_step=0.5, supported_features=385, **({"hvac_action": act} if act else {}))
    add("switch", "Konnektor", "tobbi", "on", device_class="outlet")
    add("switch", "Kapcsoló", "tobbi", "on")
    add("fan", "Ventilátor", "tobbi", "on", percentage=40, percentage_step=20, supported_features=1)
    add("humidifier", "Párátlanító", "tobbi", "on", humidity=50, min_humidity=30, max_humidity=70)
    add("vacuum", "Porszívó", "tobbi", "cleaning", supported_features=12316)
    add("switch", "Kikapcsolt", "tobbi", "off")
    add("light", "Nem elérhető", "tobbi", "unavailable", supported_color_modes=["onoff"])
    add("cover", "Redőny", "tobbi", "open", device_class="shutter", current_position=60, supported_features=15)
    add("cover", "Garázskapu", "tobbi", "open", device_class="garage", supported_features=3)
    add("binary_sensor", "Vízjelző", "tobbi", "on", device_class="moisture")
    h.sensor("sensor.tint_t", 21.4, "temperature", "°C", h.device("Levegő", "tobbi"), "Hőmérséklet")
    return h


TEMP_ROOMS = ("Konyha", "Nappali", "Hálószoba", "Gyerekszoba", "Fürdőszoba", "Előszoba", "Dolgozó", "Kamra", "Vendégszoba",
              "Mosókonyha", "Étkező", "Folyosó", "Galéria", "Tornaszoba", "Könyvtár", "Kisfürdő", "Gardrób", "Sarokszoba",
              "Műterem", "Tetőtéri nappali", "Télikert")


def temps_house(n=12, unit="°C", same=False, outlier=False, outside=True, seed=3):
    """`n` szoba hőmérővel és egy napnyi előzménnyel. `same`: egyforma hőfokok; `outlier`: egy fűtetlen szoba.
    A 2. szobának nincs statisztikája, a 3. szoba előzménye három órára megszakad."""
    h, rnd = House(), random.Random(seed)
    h.unit = unit

    def to(c):
        return c if unit == "°C" else c * 1.8 + 32

    def meter(oid, name, area, now, wave, event=None, damp=None):
        d = h.device(name, area)
        phase = rnd.uniform(0, 6.283)

        def temp(ago):
            v = now + wave * (math.sin(ago / 24 * 6.283 + phase) - math.sin(phase))
            if event is not None and ago < event[0]:
                x = (event[0] - ago) / event[2]
                v += event[1] * min(1, x * 3) * math.exp(-x)
            return to(v)
        h.sensor(f"sensor.{oid}_t", round(temp(0), 1), "temperature", unit, d, "Hőmérséklet")
        h.day[f"sensor.{oid}_t"] = temp
        if damp is not None:
            h.sensor(f"sensor.{oid}_h", damp, "humidity", "%", d, "Páratartalom")
            h.day[f"sensor.{oid}_h"] = lambda ago: damp + 6 * math.sin(ago / 5 + phase)
        h.radio(oid, d, battery=True)
        return d
    for i in range(n):
        name = TEMP_ROOMS[i % len(TEMP_ROOMS)]
        h.area(f"sz{i}", name)
        now = 21.4 if same else 18.6 + (i * 7 % 11) * 0.42 + rnd.uniform(-0.3, 0.3)
        event = {1: (6, -1.6, .8), 2: (1.2, -2.3, .9), 4: (10.5, 2.4, 1.3)}.get(i) if not same else None
        meter(f"m{i}", f"{name} hőmérő", f"sz{i}", now, 0.1 if same else rnd.uniform(0.3, 1.1), event,
              damp=rnd.randint(38, 64) if i % 4 != 3 else None)
    h.no_stats.add("sensor.m1_t")
    if n > 2:
        real = h.day["sensor.m2_t"]
        h.day["sensor.m2_t"] = lambda ago: None if 9 < ago < 12 else real(ago)
    if outlier:
        h.area("hideg", "Pince")
        meter("hideg", "Pince hőmérő", "hideg", 6.2, 1.5, damp=78)
    if outside:
        meter("kint", "Kerti hőmérő", None, -1.2, 3.4, damp=81)
    return h


def add_weather(h, oid="otthon", name="Otthoni idő", state="snowy", unit="°C", features=3, uid="home", temp=-1.0, extra=True, wind="km/h"):
    """Egy időjárás-forrás a házba. `features`: 1 napi, 2 óránkénti, 4 félnapos előrejelzés; `extra`: hőérzettel és
    csapadékeséllyel (sok forrás nem ad ilyet)."""
    attrs = {"temperature": temp, "humidity": 82, "wind_speed": 14.0, "wind_speed_unit": wind, "temperature_unit": unit,
             "supported_features": features, **({"apparent_temperature": temp - 3} if extra else {})}
    h.entity(f"weather.{oid}", state, h.device(name), attrs=attrs)
    h.entities[-1]["unique_id"] = uid
    h.extra[f"weather.{oid}"] = extra


def forecast(kind, now, temp=-1.0, extra=True):
    """Előrejelzés olyan alakban, ahogy a HA küldi (UTC idő, a napi éjfélre)."""
    out = []
    mood = ("snowy", "cloudy", "partlycloudy", "sunny", "rainy", "fog")
    if kind == "hourly":
        first = now.replace(minute=0, second=0, microsecond=0)
        for i in range(30):
            t = first + timedelta(hours=i)
            out.append({"datetime": t.astimezone(UTC).isoformat(), "condition": mood[i // 5 % 6],
                        "temperature": round(temp - 3 * math.sin(i / 24 * 6.283), 1),
                        **({"precipitation_probability": 70 - i} if extra else {})})
        return out
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(7):
        t = day + timedelta(days=i)
        rain = {"precipitation_probability": 60 - 8 * i} if extra else {}
        if kind == "daily":
            out.append({"datetime": t.isoformat(), "condition": mood[i % 6], "temperature": temp + 2 + i, "templow": temp - 6 + i, **rain})
        else:
            out.append({"datetime": t.replace(hour=6).isoformat(), "is_daytime": True, "condition": mood[i % 6], "temperature": temp + 2 + i, **rain})
            out.append({"datetime": t.replace(hour=18).isoformat(), "is_daytime": False, "condition": "clear-night", "temperature": temp - 6 + i, **rain})
    return out


class FakeHA:
    def __init__(self, house=None, token=None, port=0, noise=0.0, suggestions=None, camera_handler=None):
        self.house = house or demo_house()
        self.token = token or make_token()
        self.port, self.noise = port, noise
        self.suggestions = suggestions          # None: ez a HA nem tud javaslatot adni
        self.camera_handler = camera_handler    # fn(eid, req_index) -> (status, content_type, body, delay_s)
        self.camera_requests = []               # [(eid, auth_ok, has_query_token, ts)]
        self.camera_in_flight = {}              # eid -> count
        self.camera_max_parallel = {}           # eid -> max concurrent
        self.calls, self.auths, self.connects, self.pings = [], [], 0, 0
        self.asked = []                         # az előzmény-kérések
        self.rejected, self.muted = set(), set()
        self.silent = False                     # él a kapcsolat, de nem jön válasz
        self.delay = 0.02
        self.cover_s = 0.0                      # ennyi ideig mozog egy redőny (0: azonnal odaér)
        self.forecasts, self.forecast_delay = {}, 0.0      # élő előrejelzés-feliratkozások: azonosító → kérés
        self._moves = {}
        self._clients = {}                      # writer → {esemény: feliratkozás-azonosító}
        self._loop = asyncio.new_event_loop()
        self._server = None
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)

    # ---- szálak
    def __enter__(self):
        self._thread.start()
        self.up()
        if self.noise:
            self._run(self._start_noise())
        return self

    def __exit__(self, *_exc):
        self.down()
        self._run(self._cancel_all())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(3)
        self._loop.close()

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(5)

    async def _cancel_all(self):
        for t in asyncio.all_tasks():
            if t is not asyncio.current_task():
                t.cancel()
        await asyncio.sleep(0)

    @property
    def address(self):
        return f"http://127.0.0.1:{self.port}"

    def up(self):
        async def go():
            self._server = await asyncio.start_server(self._client, "127.0.0.1", self.port)
            self.port = self._server.sockets[0].getsockname()[1]
        self._run(go())

    def down(self):
        async def go():
            self._server.close()
            self._abort()
        self._run(go())

    def _abort(self):
        for w in list(self._clients):
            w.transport.abort()

    def drop(self):
        self._loop.call_soon_threadsafe(self._abort)

    async def _start_noise(self):
        self._loop.create_task(self._make_noise())

    async def _make_noise(self):
        ids = [e for e, s in self.house.states.items() if e.startswith("sensor.")
               and s["attributes"].get("unit_of_measurement")]
        while True:
            await asyncio.sleep(1 / self.noise)
            eid = random.choice(ids)
            st = self.house.states[eid]
            self._set(eid, str(round(float(st["state"]) + random.uniform(-0.5, 0.5), 2)))

    # ---- a ház változásai
    def state(self, eid, state, **attrs):
        self._loop.call_soon_threadsafe(lambda: self._set(eid, state, attrs))

    def _set(self, eid, state, attrs=None):
        old = self.house.states.get(eid)
        new = {"entity_id": eid, "state": state,
               "attributes": {**(old or {}).get("attributes", {}), **(attrs or {})},
               "last_changed": datetime.now(UTC).isoformat()}
        self.house.states[eid] = new
        self._fire("state_changed", {"entity_id": eid, "old_state": old, "new_state": new})
        for gid, st in list(self.house.states.items()):         # a csoport követi a tagjait
            ids = self._members(gid)
            if eid in ids and not gid.startswith("scene."):
                on = [self.house.states[m] for m in ids if self.house.states.get(m, {}).get("state") in ("on", "open")]
                word = ("open", "closed") if gid.startswith("cover.") else ("on", "off")
                now = word[0 if on else 1]
                if now != st["state"]:
                    self._set(gid, now, {"brightness": on[0]["attributes"].get("brightness")} if on else {})

    def _members(self, eid):
        a = self.house.states.get(eid, {}).get("attributes", {})
        return a.get("entity_id") or a.get("group_entities") or []

    def edit(self, fn, *events):
        """fn(house) a kiszolgáló szálán, utána a megadott nyilvántartás-események."""
        async def go():
            fn(self.house)
            for e in events:
                self._fire(e, {"action": "update"})
        self._run(go())

    def rename(self, eid, name):
        def fn(h):
            next(r for r in h.entities if r["entity_id"] == eid)["name"] = name
            self._set(eid, h.states[eid]["state"], {"friendly_name": name})
        self.edit(fn, "entity_registry_updated")

    def remove(self, eid):
        def fn(h):
            h.entities[:] = [r for r in h.entities if r["entity_id"] != eid]
            old = h.states.pop(eid)
            self._fire("state_changed", {"entity_id": eid, "old_state": old, "new_state": None})
        self.edit(fn, "entity_registry_updated")

    def _fire(self, kind, data):
        for w, subs in list(self._clients.items()):
            if kind in subs and not self.silent:
                self._send(w, {"id": subs[kind], "type": "event",
                               "event": {"event_type": kind, "data": data}})

    # ---- WebSocket
    def _send(self, w, obj):
        if not w.is_closing():
            w.write(ha_ws.encode_frame(ha_ws.OP_TEXT, json.dumps(obj, ensure_ascii=False).encode()))

    async def _handle_camera_proxy(self, w, first_line, headers):
        from urllib.parse import unquote, urlsplit
        parts = first_line.split(" ")
        raw_target = parts[1] if len(parts) > 1 else ""
        parsed = urlsplit(raw_target)
        eid = unquote(parsed.path[len("/api/camera_proxy/"):])
        auth_hdr = headers.get("authorization", "")
        auth_ok = auth_hdr == f"Bearer {self.token}"
        has_q_tok = "token=" in parsed.query.lower() or "access_token=" in parsed.query.lower()
        self.camera_requests.append((eid, auth_ok, has_q_tok, time.monotonic()))
        if not auth_ok:
            w.write(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await w.drain()
            return
        if self.camera_handler is None or eid not in self.house.states:
            w.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await w.drain()
            return
        cur = self.camera_in_flight.get(eid, 0) + 1
        self.camera_in_flight[eid] = cur
        self.camera_max_parallel[eid] = max(self.camera_max_parallel.get(eid, 0), cur)
        idx = sum(1 for r in self.camera_requests if r[0] == eid)
        try:
            status, ctype, body, delay_s = self.camera_handler(eid, idx)
            if delay_s > 0:
                await asyncio.sleep(delay_s)
            head = (f"HTTP/1.1 {status} {'OK' if status == 200 else 'Error'}\r\n"
                    f"Content-Type: {ctype}\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n\r\n").encode("latin-1")
            w.write(head + body)
            await w.drain()
        except (OSError, asyncio.CancelledError):
            pass
        finally:
            self.camera_in_flight[eid] = max(0, self.camera_in_flight.get(eid, 1) - 1)

    async def _client(self, r, w):
        try:
            head = (await r.readuntil(b"\r\n\r\n")).decode("latin-1")
            lines = head.split("\r\n")
            first_line = lines[0] if lines else ""
            hdrs = {k.strip().lower(): v.strip() for k, _s, v in (ln.partition(":") for ln in lines[1:]) if k}
            if first_line.startswith("GET /api/camera_proxy/"):
                await self._handle_camera_proxy(w, first_line, hdrs)
                return
            key = hdrs.get("sec-websocket-key")
            if not first_line.startswith("GET /api/websocket ") or key is None:
                w.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                await w.drain()
                return
            w.write((f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Accept: {ha_ws.accept_key(key)}\r\n\r\n").encode())
            self.connects += 1
            self._send(w, {"type": "auth_required", "ha_version": "2026.12.0"})
            msg = await self._recv(r)
            ok = msg.get("type") == "auth" and msg.get("access_token") == self.token
            self.auths.append(ok)
            self._send(w, {"type": "auth_ok"} if ok else {"type": "auth_invalid", "message": "Invalid"})
            await w.drain()
            if not ok:
                return
            self._clients[w] = {}
            while True:
                self._answer(w, await self._recv(r))
        except (asyncio.IncompleteReadError, OSError, ha_ws.WsError):
            pass
        finally:
            self._clients.pop(w, None)
            w.close()

    async def _recv(self, r):
        while True:
            _fin, op, data = await ha_ws.read_frame(r)
            if op == ha_ws.OP_TEXT:
                return json.loads(data)
            if op == ha_ws.OP_CLOSE:
                raise ha_ws.WsError("closed")

    def _answer(self, w, m):
        if self.silent:
            return
        kind, rid, res = m["type"], m["id"], None
        if kind == "ping":
            self.pings += 1
            self._send(w, {"id": rid, "type": "pong"})
            return
        if kind == "subscribe_events":
            self._clients[w][m["event_type"]] = rid
        elif kind == "get_states":
            res = list(self.house.states.values())
        elif kind == "config/area_registry/list":
            res = self.house.areas
        elif kind == "config/device_registry/list":
            res = self.house.devices
        elif kind == "config/entity_registry/list":
            res = self.house.entities
        elif kind == "get_config":
            res = {"unit_system": {"temperature": self.house.unit}, "latitude": 47.5, "longitude": 19.0, "location_name": "Otthon"}
        elif kind == "weather/subscribe_forecast":
            self.asked.append(m)
            bit = {"daily": 1, "hourly": 2, "twice_daily": 4}[m["forecast_type"]]
            st = self.house.states.get(m["entity_id"])
            if st is None or not st["attributes"].get("supported_features", 0) & bit:
                self._send(w, {"id": rid, "type": "result", "success": False,
                               "error": {"code": "forecast_not_supported", "message": "nincs"}})
                return
            self.forecasts[rid] = m
            self._loop.call_later(self.forecast_delay, self._send_forecast, w, rid, m)
        elif kind == "unsubscribe_events":
            self.forecasts.pop(m["subscription"], None)
        elif kind == "recorder/statistics_during_period" and self.house.recorder:
            self.asked.append(m)
            res = self._statistics(m)
        elif kind == "history/history_during_period" and self.house.recorder:
            self.asked.append(m)
            res = self._raw_history(m)
        elif kind == "usage_prediction/common_control" and self.suggestions is not None:
            res = {"entities": self.suggestions}
        elif kind == "camera/capabilities":
            eid = m.get("entity_id")
            caps = getattr(self, "camera_capabilities", None)
            if isinstance(caps, dict) and eid in caps:
                res = {"frontend_stream_types": list(caps[eid])}
            else:
                st = self.house.states.get(eid) or {}
                ft = (st.get("attributes") or {}).get("frontend_stream_type")
                res = {"frontend_stream_types": [ft] if ft else ["hls"]}
        elif kind == "camera/stream":
            eid = m.get("entity_id")
            streams = getattr(self, "camera_streams", None)
            if isinstance(streams, dict) and eid in streams:
                val = streams[eid]
                if isinstance(val, str):
                    res = {"url": val}
                else:
                    self._send(w, {"id": rid, "type": "result", "success": False,
                                   "error": {"code": "start_stream_failed", "message": "nincs"}})
                    return
            else:
                self._send(w, {"id": rid, "type": "result", "success": False,
                               "error": {"code": "start_stream_failed", "message": "nincs"}})
                return
        elif kind == "call_service":
            eid = m["target"]["entity_id"]
            self.calls.append((m["domain"], m["service"], eid, m.get("service_data") or {}))
            if eid in self.rejected:
                self._send(w, {"id": rid, "type": "result", "success": False,
                               "error": {"code": "home_assistant_error", "message": "nem"}})
                return
            if eid not in self.muted:
                self._loop.call_later(self.delay, self._apply, m["service"], eid,
                                      m.get("service_data") or {})
        else:
            self._send(w, {"id": rid, "type": "result", "success": False,
                           "error": {"code": "unknown_command", "message": "Unknown command."}})
            return
        self._send(w, {"id": rid, "type": "result", "success": True, "result": res})

    def _send_forecast(self, w, rid, m):
        if rid in self.forecasts and not self.silent:
            eid = m["entity_id"]
            items = None if eid in self.muted else forecast(m["forecast_type"], datetime.now().astimezone(),
                                                            self.house.states[eid]["attributes"].get("temperature") or 0.0,
                                                            self.house.extra.get(eid, True))
            self._send(w, {"id": rid, "type": "event", "event": {"type": m["forecast_type"], "forecast": items}})

    def _statistics(self, m):
        """Mint a HA: ötperces átlagok, a még tartó öt perc nélkül; ismeretlen érzékelő kimarad."""
        now, out = time.time(), {}
        first = math.ceil(datetime.fromisoformat(m["start_time"]).timestamp() / 300) * 300
        for eid in m["statistic_ids"]:
            fn = self.house.day.get(eid)
            if fn is None or eid in self.house.no_stats:
                continue
            bins = [(t, fn((now - t - 150) / 3600)) for t in range(first, int(now) - 310, 300)]
            out[eid] = [{"start": t * 1000, "end": (t + 300) * 1000, "mean": v} for t, v in bins if v is not None]
        return out

    def _raw_history(self, m):
        now, out = time.time(), {}
        first = datetime.fromisoformat(m["start_time"]).timestamp()
        for eid in m["entity_ids"]:
            fn, rows = self.house.day.get(eid), []
            for k in range(int((now - first) // 420)) if fn is not None else ():
                t = first + k * 420
                v = fn((now - t) / 3600)
                rows.append({"s": "unavailable" if v is None else str(round(v, 2)), "lu": t}
                            if m.get("no_attributes") else
                            {"s": "heat", "a": {"current_temperature": v}, "lu": t})
            if rows:
                out[eid] = rows
        return out

    def _apply(self, service, eid, data):
        states = {"turn_on": "on", "turn_off": "off", "open_cover": "open", "close_cover": "closed",
                  "start": "cleaning", "return_to_base": "returning", "pause": "paused", "unlock": "unlocked",
                  "lock": "locked"}
        if self._members(eid):
            for m in self._members(eid):
                if m in self.house.states and m not in self.muted:
                    self._apply(service, m, data)
            return
        old, attrs = self.house.states[eid]["state"], {}
        if eid in self._moves:
            self._moves.pop(eid).cancel()
        if service == "stop_cover":
            self._set(eid, "open", {"current_position": 50})
            return
        if self.cover_s and service in ("open_cover", "close_cover"):
            up = service == "open_cover"
            self._set(eid, "opening" if up else "closing")
            self._moves[eid] = self._loop.call_later(self.cover_s, lambda: self._set(
                eid, "open" if up else "closed", {"current_position": 100 if up else 0}))
            return
        state = data.get("hvac_mode") or states.get(service, old)
        if "brightness_pct" in data:
            attrs["brightness"] = round(data["brightness_pct"] * 2.55)
        if "color_temp_kelvin" in data:
            attrs.update(color_mode="color_temp", color_temp_kelvin=data["color_temp_kelvin"])
        if "hs_color" in data:
            attrs.update(color_mode="hs", hs_color=data["hs_color"])
        if "position" in data:
            if self.cover_s:
                now = self.house.states[eid]["attributes"].get("current_position") or 0
                self._set(eid, "opening" if data["position"] > now else "closing")
                self._moves[eid] = self._loop.call_later(self.cover_s, lambda: self._set(
                    eid, "open" if data["position"] else "closed", {"current_position": data["position"]}))
                return
            attrs["current_position"] = data["position"]
        for k in ("temperature", "percentage", "humidity"):
            if k in data:
                attrs[k] = data[k]
        self._set(eid, state, attrs)


def _gen_camera_jpeg(w, h, bg, accent, label, seq):
    """Generált teszt-kamerakép (nincs valódi fotó): sorszám és színes sávok, hogy a frissülés látszódjon."""
    import io
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), bg)
    dr = ImageDraw.Draw(im)
    # Mozgó sáv és sorszám-kocka, így képen azonnal látszik a képcsere
    stripe_w = max(8, w // 12)
    sx = (seq * stripe_w) % max(1, w)
    dr.rectangle([sx, 0, min(w, sx + stripe_w), h], fill=accent)
    dr.rectangle([w // 10, h // 4, w * 9 // 10, h * 3 // 4], outline=accent, width=max(3, min(w, h) // 90))
    # Egyszerű kontrasztos sávok a sarkokban (vágás és arány ellenőrzéséhez!)
    c = max(12, min(w, h) // 10)
    dr.rectangle([0, 0, c, c], fill=(230, 50, 50))
    dr.rectangle([w - c, 0, w, c], fill=(50, 200, 90))
    dr.rectangle([0, h - c, c, h], fill=(60, 130, 240))
    dr.rectangle([w - c, h - c, w, h], fill=(240, 210, 40))
    dr.text((w // 6, h // 2 - 12), f"{label}  #{seq}  {w}x{h}", fill=(17, 20, 22) if sum(bg) > 500 else (245, 247, 248))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=82)
    im.close()
    return buf.getvalue()


def cameras_house(n=4, scenario="normal"):
    """Kitalált kamerás ház: 0, 1, 2, 4, 7 kamerával, eltérő arányokkal és hibákkal."""
    h = House()
    h.area("nappali", "Nappali", icon="mdi:sofa")
    h.area("konyha", "Konyha", icon="mdi:stove")
    h.area("furdo", "Fürdőszoba", icon="mdi:bathtub")
    h.area("haloszoba", "Hálószoba és vendégrészleg", icon="mdi:bed-king")
    h.area("lab", "Műhely", icon="mdi:ab-testing")
    h.area("egyeb_ikon", "Nincs ikon", icon="")
    h.area("ismeretlen", "Ismeretlen ikon", icon="mdi:does-not-exist")
    for aid in ("nappali", "konyha", "furdo", "haloszoba", "lab", "egyeb_ikon", "ismeretlen"):
        h.entity(f"light.{aid}", "on" if aid == "nappali" else "off", h.device(f"{aid} lámpa", aid),
                 attrs={**DIM, "brightness": 180})
    h.sensor("sensor.nappali_t", 21.5, "temperature", "°C", h.device("Hőmérő", "nappali"), "Hőmérséklet")
    names = [
        "Előszoba", "Terasz", "Garázs", "Kert", "Kapu", "Padlás", "Pince",
    ]
    for i in range(n):
        d = h.device(names[i % len(names)], "nappali" if i == 0 else None)
        state = "unavailable" if (scenario == "mixed" and i in (1, 3)) else "idle"
        h.entity(f"camera.cam_{i + 1}", state, d, attrs={"supported_features": 2})
    return h


def make_camera_handler(scenario="normal"):
    """Generált kamerakép-kezelő az ál-HA-hoz (nincs lemezre mentés, nincs valódi fotó)."""
    palettes = [
        ((32, 64, 96), (92, 180, 250), 1280, 720),     # 16:9 sötét
        ((242, 244, 246), (25, 110, 180), 1280, 720),  # 16:9 nagyon világos (kontrasztpróba!)
        ((38, 72, 48), (240, 195, 65), 1680, 1080),    # 14:9 nem-16:9 (mint a valódi!)
        ((46, 36, 68), (235, 110, 145), 720, 1280),    # 9:16 álló arány!
        ((22, 24, 28), (160, 170, 185), 3840, 2160),   # 4K sötét!
        ((60, 48, 30), (245, 160, 60), 960, 720),      # 4:3
        ((20, 60, 64), (100, 230, 200), 1920, 1080),   # FullHD
    ]
    names = ["Előszoba", "Terasz", "Garázs", "Kert", "Kapu", "Padlás", "Pince"]
    cache = {}
    frozen = {}

    def handler(eid, idx):
        try:
            num = int(eid.rsplit("_", 1)[1]) - 1
        except (ValueError, IndexError):
            num = 0
        if scenario == "mixed":
            if num == 1:
                # HA unavailable + bájtra azonos kép -> kikapcsoltnak számít
                if "off" not in frozen:
                    frozen["off"] = _gen_camera_jpeg(1280, 720, (55, 58, 62), (160, 170, 180), names[num], 1)
                return 200, "image/jpeg", frozen["off"], 0.05
            if num == 2:
                # HA idle + azonos kép -> lejátszás közben 10 mp után „Nincs friss kép”
                if "stale" not in frozen:
                    frozen["stale"] = _gen_camera_jpeg(1680, 1080, (38, 72, 48), (240, 195, 65), names[num], 1)
                return 200, "image/jpeg", frozen["stale"], 0.05
            if num == 3:
                return 500, "text/plain", b"err", 0.1
        if scenario == "slow":
            delay = 8.0 if num == 0 else 0.05
        elif scenario == "error":
            return 500, "text/plain", b"err", 0.1
        else:
            delay = 0.05
        bg, acc, w, h = palettes[num % len(palettes)]
        if scenario == "normal":
            # 1..4 vegyes sötét / világos / 14:9 / álló — 4K az 5. kamerán
            if num == 4:
                w, h = 3840, 2160
        key = (eid, idx % 6)
        if key not in cache:
            cache[key] = _gen_camera_jpeg(w, h, bg, acc, names[num % len(names)], idx)
        return 200, "image/jpeg", cache[key], delay

    return handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18123)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--noise", type=float, default=0.0, help="véletlen mérésváltozás másodpercenként")
    ap.add_argument("--house", choices=("demo", "panel", "detail", "group", "temps", "tint", "cameras"), default="demo")
    ap.add_argument("--cameras", type=int, default=4, help="kamerák száma (--house cameras)")
    ap.add_argument("--camera-scenario", choices=("normal", "mixed", "slow", "error"), default="normal")
    ap.add_argument("--weather", default="", help="időjárás-források JSON-listában: az add_weather paraméterei")
    ap.add_argument("--forecast-delay", type=float, default=0.0)
    ap.add_argument("--temps", default="{}", help="a temps_house paraméterei JSON-ban; recorder: van-e naplózás")
    a = ap.parse_args()
    opts = json.loads(a.temps)
    recorder = opts.pop("recorder", True)
    house = {
        "temps": lambda: temps_house(**opts), "panel": panel_house, "detail": detail_house,
        "demo": demo_house, "group": group_house, "tint": tint_house,
        "cameras": lambda: cameras_house(n=a.cameras, scenario=a.camera_scenario),
    }[a.house]()
    house.recorder = recorder
    for kw in json.loads(a.weather or "[]"):
        add_weather(house, **kw)
    cam_handler = make_camera_handler(a.camera_scenario) if a.house == "cameras" else None
    with FakeHA(house=house, port=a.port, noise=a.noise, camera_handler=cam_handler) as ha:
        ha.forecast_delay = a.forecast_delay
        ha.cover_s = 0.0 if a.house == "demo" else 4.0
        fd = os.open(a.token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(ha.token)
        print(f"fut: {ha.address}, {len(ha.house.states)} entitás", flush=True)
        for line in sys.stdin:
            p = line.split(maxsplit=2)
            if not p:
                continue
            if p[0] == "state":
                ha.state(p[1], p[2].strip())
            elif p[0] == "attrs":
                ha.state(p[1], ha.house.states[p[1]]["state"], **json.loads(p[2]))
            elif p[0] in ("reject", "mute"):
                getattr(ha, {"reject": "rejected", "mute": "muted"}[p[0]]).add(p[1])
            elif p[0] == "rename":
                ha.rename(p[1], p[2].strip())
            elif p[0] == "remove":
                ha.remove(p[1])
            elif p[0] == "addcam":
                eid, name = p[1], p[2].strip()
                def _add(house, eid=eid, name=name):
                    house.entity(eid, "idle", house.device(name), attrs={"supported_features": 2})
                    ha._fire("state_changed", {"entity_id": eid, "old_state": None, "new_state": house.states[eid]})
                ha.edit(_add, "entity_registry_updated")
            elif p[0] == "camlog":
                print(f"cam_reqs {len(ha.camera_requests)} max_par {ha.camera_max_parallel}", flush=True)
            elif p[0] in ("drop", "down", "up"):
                getattr(ha, p[0])()
            elif p[0] == "log":
                print(f"kapcsolódás {ha.connects}, belépés {ha.auths}, ping {ha.pings}, hívás {ha.calls}",
                      flush=True)


if __name__ == "__main__":
    main()
