#!/usr/bin/env python3
"""Pi5 Touch Home – élő kapcsolat a Home Assistanttal (GTK nélkül).

Egyetlen háttérszál tartja a WebSocket-kapcsolatot; a felület csak kész pillanatképet kap, és
nem várakozik. Nincs időzített lekérdezés: a változásokat a Home Assistant küldi.

Használat:
    ha = HomeAssistant(dispatch=GLib.idle_add-szerű függvény)
    ha.add_listener(cb)          # cb("snapshot", pillanatkép) | cb("failed", {key, name, reason})
    ha.start(cím)                # cím vagy kulcs nélkül semmi nem indul
    ha.act(kulcs, "toggle") / ha.act(kulcs, "level", 40)

A pillanatkép (ha.snapshot): status (off | connecting | connected | disconnected | auth_failed),
reason, stale, rooms, tiles, favorites, starred, summary, catalog, here (a kijelző szobája), arranged (a
saját sorrendű lapok), counts, temps, weather, entities. Csak olvasható.

temps: a hőmérséklet-oldalé: unit (a ház mértékegysége), items (entity_id → hőmérő, lásd ha_temps.rows), page (az
oldalon lévők sorrendben), outside (a kinti hőmérő azonosítója vagy None), history (ha_temps.History vagy None),
loading (még nincs meg, de várható). Az elmúlt nap csak addig töltődik és frissül, amíg a felület kéri (watch_history).

weather: rows (a ház időjárásai), choice (a gazda döntése), source (a forrás azonosítója vagy None), name, state (az
állapota), lost (mikor szakadt meg a kapcsolat, monotonikus idő; None: él), forecast ({"hourly": lista, "daily": lista};
ami még úton van, az None, ami nincs, az üres). Előrejelzés csak addig van, amíg a felület kéri (watch_forecast).

entities: a follow()-val kért entitások állapota (azonosító → {state, attributes, changed}, vagy None, ha nincs ilyen).
"""
import asyncio
import sys
import threading
import time
import traceback
from datetime import UTC, datetime

import event_log
import ha_cameras as cameras
import ha_model as model
import ha_store as store
import ha_temps as temps
import ha_weather as weather
from ha_ws import WebSocket, WsError

BACKOFF_S = (1, 2, 4, 8, 16, 30)
PING_S = 25                   # ennyi csend után kérdezünk rá, él-e még a kapcsolat
PONG_S = 8
REQUEST_S = 20
CONFIRM_S = 5                 # ennyi idő alatt kell megjönnie a valódi állapotnak
LEVEL_GAP_S = 0.25            # húzott csúszkánál két küldés között
REGISTRY_GAP_S = 0.5
REBUILD_GAP_S = 0.3
FAST_S, SLOW_S = 0.03, 1.0    # kapcsolás azonnal; mért értékek másodpercenként egyszer
SUGGEST_S = 5
PREFS_SAVE_S = 3
HISTORY_S = 300               # nyitott hőmérséklet-oldalnál ennyi időnként kérjük le újra a napot
REGISTRIES = ("area", "device", "entity")
_CONTROL = model.SHOWN_DOMAINS | model.EXTRA_DOMAINS | {"camera"}
_SENSOR_CLASSES = frozenset({"temperature", "humidity", "power", "energy", "battery"})
_BINARY_CLASSES = frozenset(model.OPENING_CLASSES) | frozenset(model.ALARM_CLASSES)
_SHAPE = ("friendly_name", "device_class", *model.GROUP_ATTRS)

EMPTY = {"status": "off", "reason": None, "stale": False, "rooms": [], "tiles": {},
         "favorites": [], "starred": [], "summary": {
             "lights_on": 0, "lights_off": 0, "rooms": {}, "open": [], "alarms": [], "openings_total": 0},
         "catalog": {"rooms": [], "hidden": [], "areas": []}, "here": "", "arranged": [], "counts": {"rooms": 0, "devices": 0},
         "temps": {"unit": "°C", "items": {}, "page": [], "outside": None, "history": None, "loading": True},
         "cameras": {"on": True, "items": [], "page": []},
         "weather": {"rows": [], "choice": "", "source": None, "name": "", "state": None, "lost": None, "forecast": {}},
         "entities": {}}


class HaError(Exception):
    """A Home Assistant elutasította a kérést."""


class AuthInvalid(Exception):
    pass


async def _login(ws, token):
    """Belépés. Kulcs nélkül csak azt ellenőrzi, hogy Home Assistant válaszol-e."""
    if (await ws.recv_json()).get("type") != "auth_required":
        raise WsError("not_ha")
    if token is None:
        return
    await ws.send_json({"type": "auth", "access_token": token})
    kind = (await ws.recv_json()).get("type")
    if kind == "auth_invalid":
        raise AuthInvalid
    if kind != "auth_ok":
        raise WsError("not_ha")


async def _open(address, token):
    ws = await WebSocket.connect(address)
    try:
        await asyncio.wait_for(_login(ws, token), REQUEST_S)
    except BaseException as e:
        ws.close()
        if isinstance(e, (TimeoutError, AttributeError)):
            raise WsError("not_ha") from None
        raise
    return ws


def probe(address, token=None):
    """Egyszeri próba (blokkol): None, ha rendben, különben a hiba oka."""
    async def go():
        (await _open(address, token)).close()
    try:
        asyncio.run(go())
        return None
    except AuthInvalid:
        return "auth"
    except WsError as e:
        return e.reason


def _relevant(eid, attrs):
    domain = model.domain_of(eid)
    if domain == "sensor":
        return attrs.get("device_class") in _SENSOR_CLASSES
    if domain == "binary_sensor":
        return attrs.get("device_class") in _BINARY_CLASSES
    return domain in _CONTROL


class _Core:
    """Egy futás (egy cím és kulcs) teljes állapota; mindene a saját szálán él."""

    def __init__(self, owner, address, token, previous=None):
        self.o, self.address, self._token = owner, address, token
        self._previous = previous          # az előző futás szála: előbb az fejezi be a mentést
        self.loop = None
        self._main = self._kick = None
        self._lock = threading.Lock()
        self._backlog = []                 # a szál indulása előtt kért feladatok
        self.status, self.reason = "connecting", None
        self.ws = None
        self._seq = 0
        self._waiting = {}                 # kérésazonosító → (Future, azonnali feldolgozó)
        self._subs = {}                    # feliratkozás azonosítója → eseménykezelő
        self._tasks = set()
        self._last_rx = 0.0
        self.reg = {"area": [], "device": [], "entity": []}
        self.states = {}
        self.classes = {}                  # entity_id → device_class, a nem figyelt entitásoké is
        self._known_colors = {}            # light entity_id → utoljára ismert színképesség (unavailable alatt megmarad)
        self.layout = model.Layout({}, [], {}, {})
        self.prefs = None
        self._suggested = None             # a HA javaslata; None: ezen a kapcsolaton még nem kértük
        self._calls = 0
        self.pending = {}                  # entity_id → (Expect, sorszám, időzítő)
        self._levels = {}                  # entity_id → [utolsó küldés, várakozó terv, időzítő, csempe]
        self._live, self._dirty, self._room_dirty = {}, set(), False
        self._catalog = EMPTY["catalog"]
        self.unit = None                   # a ház hőmérséklet-egysége a HA beállításából
        self._cams = []                    # kamerák a HA sorrendjében
        self._cam_caps_supported = None    # None: még nem kérdeztük; False: régi HA (unknown_command)
        self._thermos, self._thermo_ids = [], frozenset()       # a hőmérők; amelyik értékének változása számít
        self._history, self._history_ids, self._history_at = None, frozenset(), 0.0
        self._history_on = self._history_busy = False
        self._no_history = False           # a HA legutóbb semmit nem adott (kikapcsolt naplózás)
        self.lost = None                   # mikor szakadt meg a kapcsolat (monotonikus idő)
        self.others = {}                   # az időjárások és a külön kért entitások állapota (a csempékhez nem kellenek)
        self._followed = owner.followed
        self._home = (None, None, None)    # az otthon helye és neve a HA beállításából
        self._weather_rows, self._forecast = [], {}
        self._forecast_on, self._forecast_for, self._forecast_of, self._forecast_ids = False, None, None, []
        self._timers = {}
        self.thread = threading.Thread(target=self._run, name="ha-client", daemon=True)

    # -------------------------------------------------------------- életciklus
    def _run(self):
        if self._previous is not None:
            self._previous.join(5)
        self.prefs = store.Prefs(self.o.prefs_file)
        try:
            asyncio.run(self._serve())
        except asyncio.CancelledError:
            pass
        except Exception:
            self.o.log(traceback.format_exc())

    def stop(self):
        """Bármely szálról, várakozás nélkül."""
        self.post(lambda: self._main.cancel())

    def post(self, fn, *args):
        """Feladat a kapcsolat szálára; ha az már leállt, elmarad."""
        with self._lock:
            if self.loop is None:
                self._backlog.append((fn, args))
                return
        try:
            self.loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:
            pass

    async def _serve(self):
        loop = asyncio.get_running_loop()
        self._main, self._kick = asyncio.current_task(), asyncio.Event()
        with self._lock:
            self.loop = loop
        for fn, args in self._backlog:
            loop.call_soon(fn, *args)
        loop.set_exception_handler(lambda _l, c: self.o.log(
            "".join(traceback.format_exception(c["exception"])) if c.get("exception")
            else str(c.get("message"))))
        self._publish()
        try:
            await self._keep_connected()
        finally:
            if "prefs" in self._timers:
                self._save_prefs()

    async def _keep_connected(self):
        step = 0
        while True:
            reason = "closed"
            try:
                await self._session()
            except AuthInvalid:            # rossz kulccsal nem próbálkozunk újra
                self._set_status("auth_failed", "auth")
                await asyncio.Event().wait()
            except WsError as e:
                reason = e.reason
            except Exception:
                self.o.log(traceback.format_exc())
            if self.status == "connected":
                step = 0
            self._set_status("disconnected", reason)
            try:
                await asyncio.wait_for(self._kick.wait(), BACKOFF_S[min(step, len(BACKOFF_S) - 1)])
                step = 0
            except TimeoutError:
                step += 1
            self._kick.clear()

    def kick(self):
        """Megváltozott a hálózat: várakozás helyett azonnali próba (élő kapcsolatnál ping)."""
        self._kick.set()

    def _set_status(self, status, reason=None):
        if (status, reason) == (self.status, self.reason):
            return
        if status == "connected":
            self.lost = None
        elif self.status == "connected":
            self.lost = time.monotonic()
        self.status, self.reason = status, reason
        n = len(self.layout.visible())
        event_log.log_event("ha", status, "ha_client", reason=reason, devices=n)
        self._publish()

    async def _session(self):
        ws = self.ws = await _open(self.address, self._token)
        self._seq, self._last_rx, self._suggested = 0, time.monotonic(), None
        self._cam_caps_supported = None
        jobs = [asyncio.create_task(self._read(ws)), asyncio.create_task(self._work())]
        try:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for j in done:
                j.result()
        finally:
            self.ws = None
            ws.close()
            for t in [*jobs, *self._tasks]:
                t.cancel()
            await asyncio.gather(*jobs, *self._tasks, return_exceptions=True)
            self._waiting.clear()
            self._subs.clear()
            self._forecast_for, self._forecast_ids = None, []
            self._drop_all_pending()
            for name in ("registry", "rebuild", "history"):
                self._cancel(name)

    async def _read(self, ws):
        while True:
            msg = await ws.recv_json()
            self._last_rx = time.monotonic()
            for m in msg if isinstance(msg, list) else [msg]:
                self._on_message(m)

    def _on_message(self, m):
        kind = m.get("type")
        if kind == "event":
            fn = self._subs.get(m.get("id"))
            if fn is not None:
                fn(m.get("event") or {})
        elif kind in ("result", "pong"):
            fut, apply = self._waiting.pop(m.get("id"), (None, None))
            if fut is None or fut.done():
                return
            if kind == "result" and not m.get("success"):
                fut.set_exception(HaError(str((m.get("error") or {}).get("code") or "error")))
                return
            # Az adat feldolgozása itt, az olvasás sorrendjében történik: egy utána érkező
            # állapotváltozást a korábbi teljes lista nem írhat felül.
            if apply is not None:
                apply(m.get("result"))
            fut.set_result(m.get("result"))

    async def _request(self, kind, apply=None, on_event=None, timeout=REQUEST_S, **data):
        if self.ws is None:
            raise WsError("closed")
        self._seq += 1
        rid = self._seq
        fut = self.loop.create_future()
        self._waiting[rid] = (fut, apply)
        if on_event is not None:
            self._subs[rid] = on_event
        await self.ws.send_json({"id": rid, "type": kind, **data})
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._waiting.pop(rid, None)

    def _spawn(self, coro):
        t = self.loop.create_task(coro)
        self._tasks.add(t)

        def over(task):
            self._tasks.discard(task)
            if not task.cancelled() and task.exception() is not None:
                e = task.exception()
                if not isinstance(e, (WsError, HaError, TimeoutError)):
                    self.o.log("".join(traceback.format_exception(e)))
        t.add_done_callback(over)

    async def _work(self):
        """Teljes szinkron, utána a kapcsolat figyelése."""
        try:
            await self._sync()
        except (HaError, TimeoutError):
            raise WsError("not_ha") from None
        while True:
            try:
                await asyncio.wait_for(self._kick.wait(), PING_S)
                self._kick.clear()
                quiet = True
            except TimeoutError:
                quiet = time.monotonic() - self._last_rx >= PING_S - 1
            if quiet:
                try:
                    await self._request("ping", timeout=PONG_S)
                except TimeoutError:
                    raise WsError("closed") from None
            if self._check_favorites():
                self._publish()

    async def _sync(self):
        # Előbb a feliratkozás, utána a teljes lista: így a kettő között sem vész el változás.
        await self._request("subscribe_events", on_event=self._on_state, event_type="state_changed")
        for r in REGISTRIES:
            await self._request("subscribe_events", on_event=self._on_registry,
                                event_type=f"{r}_registry_updated")
        await self._load_registries()
        await self._request("get_states", apply=self._set_states)
        try:
            conf = await self._request("get_config")
            self.unit = ((conf or {}).get("unit_system") or {}).get("temperature")
            self._home = tuple((conf or {}).get(k) for k in ("latitude", "longitude", "location_name"))
        except HaError:
            pass
        self._rebuild(publish=False)
        self._set_status("connected")
        self._need_history()
        self._need_forecast()

    async def _load_registries(self):
        for r in REGISTRIES:
            self.reg[r] = await self._request(f"config/{r}_registry/list") or []

    def _note_color_cap(self, eid, st):
        if model.domain_of(eid) == "light":
            rep = model.reported_colors(st)
            if rep is not None:
                self._known_colors[eid] = rep

    # -------------------------------------------------------------- események
    def _set_states(self, items):
        self.states, self.classes, self.others = {}, {}, {}
        for s in items or []:
            a = model.attrs_of(s)
            eid = str(s.get("entity_id") or "")
            if a.get("device_class"):
                self.classes[eid] = a["device_class"]
            st = {"state": s.get("state"), "attributes": a, "changed": s.get("last_changed")}
            if _relevant(eid, a):
                self.states[eid] = st
                self._note_color_cap(eid, st)
            if self._other(eid):
                self.others[eid] = st

    def _other(self, eid):
        return eid in self._followed or model.domain_of(eid) == "weather"

    def _set_other(self, eid, st):
        """Időjárás vagy külön kért entitás változott."""
        old = self.others.pop(eid, None)
        if st is not None:
            self.others[eid] = st
        if model.domain_of(eid) == "weather" and (old is None or st is None):
            self._after("rebuild", REBUILD_GAP_S, self._rebuild)
        self._room_dirty = True
        self._after("publish", FAST_S, self._refresh)

    def _on_registry(self, _event):
        self._after("registry", REGISTRY_GAP_S, lambda: self._spawn(self._reload()))

    async def _reload(self):
        await self._load_registries()
        self._rebuild()

    def _on_state(self, event):
        d = event.get("data") or {}
        eid, new = d.get("entity_id"), d.get("new_state")
        if not eid:
            return
        old = self.states.get(eid)
        a = model.attrs_of(new)
        if self._other(eid):
            self._set_other(eid, {"state": new.get("state"), "attributes": a, "changed": new.get("last_changed")} if new else None)
        if not new or not _relevant(eid, a):
            if self.states.pop(eid, None) is not None:
                self._after("rebuild", REBUILD_GAP_S, self._rebuild)
            return
        st = self.states[eid] = {"state": new.get("state"), "attributes": a, "changed": new.get("last_changed")}
        self._note_color_cap(eid, st)
        if old is None or any(old["attributes"].get(k) != a.get(k) for k in _SHAPE):
            self._after("rebuild", REBUILD_GAP_S, self._rebuild)
        elif model.domain_of(eid) == "camera":
            new_feat = int(model.number(a.get("supported_features")) or 0)
            new_stype = str(a.get("frontend_stream_type") or "").strip().lower()
            new_state = str(st.get("state") or "")
            for c in self._cams:
                if c.id == eid:
                    if (c.state, c.features, c.stream_type) != (new_state, new_feat, new_stype):
                        c.state, c.features, c.stream_type = new_state, new_feat, new_stype
                        self._room_dirty = True
                        self._after("publish", FAST_S, self._refresh)
                    break
        fast = old is None or old["state"] != st["state"]
        if eid in self.pending:
            fast = True
            if self.pending[eid][0].met(st):
                self._drop_pending(eid)
        self._touch(eid, fast and model.domain_of(eid) != "sensor")

    def get(self, eid):
        """A megjelenített állapot: a még meg nem erősített helyi kapcsolás elsőbbséget élvez."""
        st = self.states.get(eid)
        p = self.pending.get(eid)
        return p[0].overlay(st) if p is not None and st is not None else st

    # -------------------------------------------------------------- időzítők
    def _after(self, name, delay, fn):
        """Összevonó időzítő: ha már fut egy korábbi vagy azonos idejű, az marad."""
        old = self._timers.get(name)
        due = self.loop.time() + delay
        if old is not None:
            if old.when() <= due:
                return
            old.cancel()

        def fire():
            self._timers.pop(name, None)
            fn()
        self._timers[name] = self.loop.call_at(due, fire)

    def _cancel(self, name):
        t = self._timers.pop(name, None)
        if t is not None:
            t.cancel()

    # -------------------------------------------------------------- lista és pillanatkép
    def _rebuild(self, publish=True):
        self._cancel("rebuild")
        self.layout = model.build(self.reg["area"], self.reg["device"], self.reg["entity"],
                                  self.states, self.prefs, self.classes)
        self._live = {t.key: self._tile(t) for t in self.layout.visible()}
        self._dirty.clear()
        self._make_catalog()
        self._thermos = temps.find(self.layout, self.states, self.reg["entity"], self.classes)
        self._mark_thermometers()
        self._cams = cameras.find(self.reg["area"], self.reg["device"], self.reg["entity"], self.states)
        self._weather_rows = weather.sources(self.others, self.reg["entity"], self.reg["device"], self._home)
        self._check_favorites()
        if publish:
            self._publish()

    def _tile(self, t):
        return model.live(t, self.get, t.key in self.prefs.confirm, self.prefs.confirm,
                          color_off=self.prefs.color_off, known_colors=self._known_colors)

    def _make_catalog(self):
        """Az Eszközök lap adatai: szobánként, a végén az alapból rejtettek."""
        rooms = {}
        hidden = []
        names = dict(self.layout.rooms)
        for t in self.layout.tiles.values():
            item = {"key": t.key, "name": t.short if t.default else t.name, "kind": t.kind,
                    "visible": t.chosen, "active": t.visible, "default": t.default, "members": len(t.members),
                    "room": names.get(t.area, model.OTHER_NAME)}
            if t.default:
                rooms.setdefault(t.area, []).append(item)
            else:
                hidden.append(item)
        kinds = list(model.KIND_NAMES)
        hidden.sort(key=lambda i: (kinds.index(i["kind"]), i["name"].casefold()))
        self._catalog = {
            "rooms": [{"id": a, "name": n, "items": rooms[a], "off": a in self.prefs.rooms_off}
                      for a, n in [*self.layout.rooms, (model.OTHER, model.OTHER_NAME)]
                      if a in rooms],
            "hidden": hidden, "areas": list(self.layout.rooms)}

    def _touch(self, eid, fast):
        keys = self.layout.by_entity.get(eid)
        room = eid in self.layout.room_sensors.values() or eid in self._thermo_ids
        if keys or room:
            self._dirty.update(keys or ())
            self._room_dirty |= room
            self._after("publish", FAST_S if fast else SLOW_S, self._refresh)

    def _refresh(self):
        changed, self._room_dirty = self._room_dirty, False
        for k in self._dirty:
            t = self.layout.tiles.get(k)
            if t is None or not t.visible:
                changed |= t is not None        # riasztás egy kizárt szobából
                continue
            new = self._tile(t)
            if new != self._live.get(k):
                self._live[k] = new
                changed = True
        self._dirty.clear()
        if changed:
            self._publish()

    def _arranged(self, page, keys):
        return model.arranged(self.layout, keys, self.prefs.here, self.prefs.order.get(page))

    def _favorites(self):
        rows = [k for k in self.prefs.starred if k in self._live]
        rows += [k for k in self.prefs.favorites if k in self._live and k not in self.prefs.removed]
        return self._arranged(model.FAVORITES, list(dict.fromkeys(rows))[:model.MAX_FAVORITES])

    def _publish(self):
        self._need_forecast()
        lay, summary = self.layout, model.summary(self.layout, self.get, self.prefs)
        rooms = {}
        for t in lay.visible():
            if t.area not in self.prefs.rooms_off:      # onnan a csillagozott csak a Kedvencekben látszik
                rooms.setdefault(t.area, []).append(t.key)
        rows = [{"id": a, "name": n, "icon": lay.room_icons.get(a, ""),
                 "tiles": self._arranged(a, rooms[a]), "lights_on": summary["rooms"].get(a, 0),
                 "temperature": model.room_temperature(lay, a, self.get)}
                for a, n in [*lay.rooms, (model.OTHER, model.OTHER_NAME)] if a in rooms]
        self.o.publish(self, {
            "status": self.status, "reason": self.reason,
            "stale": self.status != "connected" and bool(self._live),
            "rooms": rows, "tiles": dict(self._live), "favorites": self._favorites(),
            "starred": [k for k in self.prefs.starred if k in self._live],
            "summary": summary, "catalog": self._catalog,
            "here": self.prefs.here, "arranged": list(self.prefs.order),
            "counts": {"rooms": sum(1 for r in rows if r["id"] != model.OTHER),
                       "devices": len(self._live)},
            "temps": self._temps(), "cameras": cameras.snapshot_data(self._cams, self.prefs), "weather": self._weather(),
            "entities": {i: self.get(i) or self.others.get(i) for i in self._followed}})

    # -------------------------------------------------------------- hőmérők és az elmúlt nap
    def _mark_thermometers(self):
        """Amelyik hőmérő kint van, annak a változása akkor is frissít, ha a csempéje nem látszik."""
        shown = [t for t in self._thermos if temps.on_page(t, self.prefs) or t.key == self.prefs.outside]
        self._thermo_ids = frozenset(i for t in shown for i in (t.id, t.humidity, t.battery) if i)
        self._need_history()

    def _unit(self):
        if self.unit is None:              # régi Home Assistant: amelyikben a legtöbb hőmérő mér
            units = [model.attrs_of(self.states.get(t.id)).get("unit_of_measurement") for t in self._thermos]
            return max(("°C", "°F"), key=units.count)
        return self.unit

    def _temps(self):
        items = temps.rows(self._thermos, self.prefs, {**dict(self.layout.rooms), model.OTHER: ""}, self.get, self._unit())
        return {"unit": self._unit(), "items": items, "page": [i for i, r in items.items() if r["on"]],
                "outside": next((i for i, r in items.items() if r["outside"]), None),
                "history": self._history, "loading": self._history is None and not self._no_history}

    def watch_history(self, on):
        """Kell-e az elmúlt nap. A régen kért előzmény nem jelenik meg újra: a vége már nem a most."""
        self._history_on = on
        if not on:
            self._cancel("history")
            return
        if time.time() - self._history_at > HISTORY_S + REQUEST_S:
            self._history, self._history_at = None, 0.0
            self._publish()
        self._need_history()

    def _need_history(self):
        """Lekérés, ha van kinek, és a mostani régi, vagy új hőmérő is került a képbe."""
        if not self._history_on or self._history_busy or self.ws is None or self.status != "connected":
            return
        self._cancel("history")
        ids = {i for t in self._thermos if t.id in self._thermo_ids or (t.tile is not None and t.tile.visible)
               for i in (t.id, t.humidity) if i}
        wait = self._history_at + HISTORY_S - time.time()
        if ids <= self._history_ids and wait > 0:
            self._after("history", wait, self._need_history)
        elif ids:
            self._history_busy = True
            self._spawn(self._load_history(ids))

    async def _load_history(self, ids):
        try:
            rows, end = await self._ask_history(sorted(ids))
            self._history, self._history_ids = temps.History(end, rows), frozenset(ids)
            self._history_at, self._no_history = time.time(), not self._history.rows
        except TimeoutError:                   # túlterhelt Home Assistant: a következő körben újra
            self._history_ids, self._history_at = frozenset(ids), time.time()
            self._no_history = self._history is None
        finally:
            self._history_busy = False
        self._publish()
        self._need_history()

    async def _ask_history(self, ids):
        """Az elmúlt nap: egy kérés a statisztikának, és egy a nyers előzménynek arról, amiről az nincs. Ha
        egyik sincs (kikapcsolt naplózás), üres."""
        end, unit = time.time(), self._unit()
        start = datetime.fromtimestamp(end - temps.DAY_S - 2 * temps.STEP_S, UTC).isoformat()
        try:
            stats = await self._request("recorder/statistics_during_period", start_time=start, statistic_ids=ids,
                                        period="5minute", units={"temperature": unit}, types=["mean"])
        except HaError:
            stats = {}
        rest, raw = [i for i in ids if not (stats or {}).get(i)], {}
        if rest:
            plain = all(model.domain_of(i) == "sensor" for i in rest)      # a termosztát értéke az attribútumában van
            try:
                raw = await self._request("history/history_during_period", start_time=start, entity_ids=rest,
                                          minimal_response=plain, no_attributes=plain)
            except HaError:
                pass
        rows, hot = {}, {t.id for t in self._thermos}
        for i in ids:
            st = self.get(i) or {}
            live = temps.reading(st, unit) if i in hot else model.number(st.get("state"))
            if i in rest:
                own = model.attrs_of(st).get("unit_of_measurement", unit) if i in hot else unit
                rows[i] = temps.from_states((raw or {}).get(i) or [], end, live, own, unit)
            else:
                rows[i] = temps.from_means(stats[i], end, live)
        return rows, end

    def set_thermometer(self, eid, on):
        t = next((t for t in self._thermos if t.id == eid), None)
        if t is not None:
            self.prefs.set_thermometer(t.key, on, t.default)
            self._thermometers_changed()

    def set_outside(self, eid):
        self.prefs.outside = next((t.key for t in self._thermos if t.id == eid), "")
        self._thermometers_changed()

    def _thermometers_changed(self):
        self._prefs_changed()
        self._mark_thermometers()
        self._publish()

    # -------------------------------------------------------------- kamerák
    def set_cameras_on(self, on):
        self.prefs.cameras_on = bool(on)
        self._prefs_changed()
        self._publish()

    def set_camera_visible(self, key, on):
        c = next((c for c in self._cams if c.key == key), None)
        if c is not None:
            self.prefs.set_camera_visible(c.key, on, c.default)
            self._prefs_changed()
            self._publish()

    def set_camera_order(self, keys):
        self.prefs.set_camera_order(keys)
        self._prefs_changed()
        self._publish()

    # -------------------------------------------------------------- időjárás és külön kért entitások
    def _weather(self):
        rows = self._weather_rows
        eid = weather.pick(rows, self.prefs.weather, self.others.get)
        return {"rows": rows, "choice": self.prefs.weather, "source": eid, "lost": self.lost,
                "name": next((r["name"] for r in rows if r["id"] == eid), ""), "state": self.others.get(eid),
                "forecast": dict(self._forecast)}

    def set_weather(self, key):
        self.prefs.weather = key
        self._prefs_changed()
        self._publish()

    def watch_forecast(self, on):
        """Kell-e az előrejelzés; ha nem, a HA sem küldi tovább."""
        self._forecast_on = on
        if on:
            self._publish()
        else:
            self._need_forecast()

    def _need_forecast(self):
        """A feliratkozások igazítása ahhoz, hogy kell-e, és melyik forrásból mi kérhető."""
        eid = weather.pick(self._weather_rows, self.prefs.weather, self.others.get) if self._forecast_on else None
        want = (eid, weather.kinds(self.others.get(eid))) if eid is not None else None
        if self.ws is None or self.status != "connected" or want == self._forecast_for:
            return
        if want is not None and not want[1] and not weather.works(self.others.get(eid)):
            return                                 # épp nem elérhető: a képességei sem látszanak, marad a régi
        if eid != self._forecast_of:               # újracsatlakozás után a régi marad, amíg az új megjön
            self._forecast, self._forecast_of = {}, eid
        self._forecast_for = want
        for rid in self._forecast_ids:
            self._subs.pop(rid, None)
            self._spawn(self._request("unsubscribe_events", subscription=rid))
        self._forecast_ids = []
        for part, kind in (want[1] if want else {}).items():
            self._forecast.setdefault(part, None)
            self._spawn(self._ask_forecast(want, part, kind))

    async def _ask_forecast(self, want, part, kind):
        def got(event):
            if self._forecast_for is want:
                self._forecast[part] = event.get("forecast") or []
                self._room_dirty = True
                self._after("publish", FAST_S, self._refresh)
        rid = self._seq + 1                        # a kérés ezt a sorszámot kapja: közte nincs várakozás
        self._forecast_ids.append(rid)
        try:
            await self._request("weather/subscribe_forecast", on_event=got, entity_id=want[0], forecast_type=kind)
        except (HaError, TimeoutError):
            got({})

    def follow(self, ids):
        """Ezeknek az entitásoknak az állapota is legyen a pillanatképben, bármilyen fajták."""
        new, self._followed = ids - self._followed, ids
        self.others = {i: s for i, s in self.others.items() if self._other(i)}
        if any(i not in self.states and i not in self.others for i in new) and self.ws is not None:
            self._spawn(self._request("get_states", apply=self._fill_followed))
        self._publish()

    def _fill_followed(self, items):
        for s in items or []:
            if s.get("entity_id") in self._followed:
                self.others[s["entity_id"]] = {"state": s.get("state"), "attributes": model.attrs_of(s),
                                               "changed": s.get("last_changed")}
        self._publish()

    # -------------------------------------------------------------- kedvencek és döntések
    def _check_favorites(self):
        """Csak az üres helyek telnek meg, és egy új csoport átveszi a tagjai helyét; magától más nem
        változik. Új kiválasztási szabálynál (frissítés után) egyszer minden újraválogatódik."""
        if self.ws is None or not self._live:
            return False
        fresh = self.prefs.fav_rule != store.FAV_RULE
        rows = model.favorites(self.layout, self.prefs, self._suggested or [], time.time(), self.get, fresh)
        known = {f"r:{r.get('id')}" for r in self.reg["entity"]}
        rows = [k for k in rows if k in self._live or not k.startswith("r:") or k in known]      # a HA-ból törölt
        if rows == self.prefs.favorites and not fresh:
            return False
        if self._suggested is None:        # a választás előtt a HA javaslata is kell
            if "suggest" not in self._timers:
                self._after("suggest", 0, lambda: self._spawn(self._ask_suggestions()))
            return False
        self.prefs.favorites, self.prefs.fav_rule = rows, store.FAV_RULE
        self._prefs_changed()
        return True

    async def _ask_suggestions(self):
        try:
            res = await self._request("usage_prediction/common_control", timeout=SUGGEST_S)
            self._suggested = [e for e in (res or {}).get("entities") or [] if isinstance(e, str)]
        except (HaError, TimeoutError, AttributeError, TypeError):
            self._suggested = []           # nem minden Home Assistant tudja
        if self._check_favorites():
            self._publish()

    def _prefs_changed(self):
        self._after("prefs", PREFS_SAVE_S, self._save_prefs)

    def _save_prefs(self):
        self._cancel("prefs")
        try:
            self.prefs.save()
        except OSError as e:
            self.o.log(f"ha-devices.json: {e.strerror}\n")

    def set_favorite(self, key, on):
        if on and len([k for k in self.prefs.starred if k in self._live]) >= model.MAX_FAVORITES:
            return
        if on:
            self.prefs.star(key)
        else:
            self.prefs.unstar(key)
        self._prefs_changed()
        t = self.layout.tiles.get(key)
        if t is not None and t.area in self.prefs.rooms_off:      # ott a csillagon múlik, hogy látszik-e
            self._rebuild()
            return
        if on:                              # egy csillagozott csoport is helyettesíti a tagjait
            self._check_favorites()
        self._publish()

    def set_here(self, area):
        self.prefs.here = area
        self._prefs_changed()
        self._publish()

    def set_order(self, page, keys):
        self.prefs.set_order(page, keys)
        self._prefs_changed()
        self._publish()

    def set_visible(self, key, on):
        t = self.layout.tiles.get(key)
        if t is not None:
            self.prefs.set_visible(key, on, t.default)
            self._prefs_changed()
            self._rebuild()

    def set_room(self, area, on):
        (self.prefs.rooms_off.discard if on else self.prefs.rooms_off.add)(area)
        self._prefs_changed()
        self._rebuild()

    def set_confirm(self, key, on):
        t = self.layout.tiles.get(key)
        if t is None:
            return
        (self.prefs.confirm.add if on else self.prefs.confirm.discard)(key)
        self._prefs_changed()
        for other in self.layout.visible():      # a csoportja is tudja, hogy ez a tagja kérdez
            if other is t or any(own is t for _e, own, _n in other.members):
                self._live[other.key] = self._tile(other)
        self._publish()

    def set_color_picker(self, key, on):
        t = self.layout.tiles.get(key)
        if t is None:
            return
        (self.prefs.color_off.discard if on else self.prefs.color_off.add)(key)
        self._prefs_changed()
        for other in self.layout.visible():      # a csoport döntése is figyelembe veszi a tagot
            if other is t or any(own is t for _e, own, _n in other.members):
                self._live[other.key] = self._tile(other)
        self._publish()

    # -------------------------------------------------------------- kapcsolás
    def act(self, key, action, value, entity_id):
        t = self.layout.tiles.get(key)
        if t is None:
            return
        eid = entity_id or t.main.id
        if any(e.id == eid for e, _own, _n in t.members):
            t = self.layout.home.get(eid) or t           # egy csoport tagja a sajátjaként kapcsol
        elif eid not in (t.main.id, *(e.id for e in t.extras)):
            return
        elif action == "toggle" and eid == t.main.id and t.members:
            action = "off" if self._tile(t)["on"] else "on"
        if self.status != "connected":
            self._failed(t, "offline")
            return
        plan = model.plan(eid, self.get(eid), action, value)
        if plan is None:
            self._failed(t, "unavailable")
            return
        lv = self._levels.setdefault(eid, [-1e9, None, None])
        now = self.loop.time()
        if action != "level" or now - lv[0] > 5:       # egy húzás egy használat
            self.prefs.note_use(t.key, time.time())
            self._prefs_changed()
        if action != "level":
            held = lv[1] if action in ("kelvin", "hs", "mode") else None      # a beállított szint is érvényes marad
            self._cancel_level(eid)
            if held is not None:
                self._send(t, eid, held)
            self._send(t, eid, plan)
            return
        if lv[2] is not None:                          # már vár egy küldés: a legújabb megy ki
            lv[1] = plan
            self._expect(eid, plan[3])
            return
        if now - lv[0] >= LEVEL_GAP_S:
            lv[0] = now
            self._send(t, eid, plan)
            return
        lv[1] = plan
        lv[2] = self.loop.call_at(lv[0] + LEVEL_GAP_S, self._send_level, t, eid)
        self._expect(eid, plan[3])

    def lights_off(self):
        """A ház minden égő lámpája le, a megerősítést kérők kivételével (a csoportokból a tagok, egyenként);
        ez nem számít az eszközök használatának."""
        for eid in self.layout.groups:           # egy csoport várakozó fényereje visszakapcsolná a tagjait
            self._cancel_level(eid)
        for eid, (t, _area, asks) in model.lit_lights(self.layout, self.get, self.prefs).items():
            if asks:
                continue
            if self.status != "connected":
                self._failed(t, "offline")
                return
            plan = model.plan(eid, self.get(eid), "off")
            self._cancel_level(eid)              # egy még várakozó fényerő visszakapcsolná
            self._send(t, eid, plan)

    def _send_level(self, t, eid):
        lv = self._levels[eid]
        plan, lv[0], lv[1], lv[2] = lv[1], self.loop.time(), None, None
        self._send(t, eid, plan)

    def _cancel_level(self, eid):
        lv = self._levels.get(eid)
        if lv is None:
            return
        if lv[2] is not None:
            lv[2].cancel()
        lv[1] = lv[2] = None

    def _send(self, t, eid, plan):
        domain, service, data, expect = plan
        n = self._expect(eid, expect, t)
        self._spawn(self._call(t, eid, n, domain, service, data))

    def _expect(self, eid, expect, t=None, quiet=False):
        """A várt állapot azonnal látszik; ha a valódi nem jön meg időben, visszaáll. `quiet`: hibaüzenet
        nélkül (egy csoport tagjai a közös kapcsoláskor)."""
        old = self.pending.pop(eid, None)
        if old is not None and old[2] is not None:
            old[2].cancel()
        self._calls = n = self._calls + 1
        if expect is not None:
            timer = self.loop.call_later(CONFIRM_S, self._expire, t, eid, n) if t or quiet else None
            self.pending[eid] = (expect, n, timer)
            self._expect_members(eid, expect)
        self._touch(eid, True)
        return n

    def _expect_members(self, eid, expect):
        """Egy csoport be- vagy kikapcsolásakor a tagjai is rögtön úgy látszanak."""
        on = model.is_on(model.domain_of(eid), expect.state)
        for m in self.layout.groups.get(eid, ()) if on is not None else ():
            plan = model.plan(m.id, self.get(m.id), "on" if on else "off")
            if plan is not None and model.is_on(m.domain, self.get(m.id)["state"]) != on:
                self._expect(m.id, plan[3], quiet=True)

    async def _call(self, t, eid, n, domain, service, data):
        try:
            await self._request("call_service", timeout=60, domain=domain, service=service,
                                service_data=data, target={"entity_id": eid})
        except HaError:
            if eid not in self.pending or self.pending[eid][1] == n:
                for x in (eid, *(m.id for m in self.layout.groups.get(eid, ()))):
                    self._drop_pending(x)
                self._failed(t, "rejected")
        except TimeoutError:
            pass                           # lassú művelet: az állapotot az _expire már rendezte
        except WsError:
            self._failed(t, "offline")

    def _expire(self, t, eid, n):
        p = self.pending.get(eid)
        if p is None or p[1] != n:
            return
        self._drop_pending(eid)
        st = self.states.get(eid)
        if t is not None and not p[0].met(st) and not p[0].under_way(st):
            self._failed(t, "timeout")

    def _drop_pending(self, eid):
        p = self.pending.pop(eid, None)
        if p is not None:
            if p[2] is not None:
                p[2].cancel()
            self._touch(eid, True)

    def _drop_all_pending(self):
        for eid in list(self._levels):
            self._cancel_level(eid)
        for eid in list(self.pending):
            self._drop_pending(eid)

    def _failed(self, t, reason):
        self.o.failed(self, {"key": t.key, "name": t.full, "reason": reason})


class HomeAssistant:
    """A felület ezt látja. Minden metódusa bármely szálról hívható és azonnal visszatér."""

    def __init__(self, dispatch=None, log=None, token_file=None, prefs_file=None):
        self._dispatch = dispatch or (lambda fn: fn())
        self.log = log or sys.stderr.write
        self.token_file, self.prefs_file = token_file, prefs_file
        self._listeners = []
        self._lock = threading.Lock()
        self._core = None
        self._last_thread = None
        self._queued = False
        self.snapshot = EMPTY
        self.address = None
        self.followed = frozenset()

    # ---------------------------------------------------------------- figyelők
    def add_listener(self, cb):
        with self._lock:
            self._listeners.append(cb)

    def remove_listener(self, cb):
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def publish(self, core, snap):
        with self._lock:
            if core is not self._core:       # egy már leállított futás utolsó üzenete
                return
            self.snapshot = snap
            if self._queued or not self._listeners:
                return
            self._queued = True
        self._dispatch(self._deliver)

    def _deliver(self):
        with self._lock:
            self._queued = False
            snap = self.snapshot
        self._tell("snapshot", snap)

    def failed(self, core, info):
        event_log.log_event("ha", "call_failed", "ha_client", reason=info["reason"])
        with self._lock:
            if core is not self._core or not self._listeners:
                return
        self._dispatch(lambda: self._deliver_failed(core, info))

    def _deliver_failed(self, core, info):
        with self._lock:
            if core is not self._core:       # mire a fő szál sorra került, új kapcsolat van
                return
        self._tell("failed", info)

    def _tell(self, event, data):
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(event, data)
            except Exception:
                self.log(traceback.format_exc())

    # ---------------------------------------------------------------- beállítás
    def has_token(self):
        return store.load_token(self.token_file) is not None

    def start(self, address):
        """(Újra)indítás ezzel a címmel. Cím vagy kulcs nélkül minden leáll."""
        token = store.load_token(self.token_file)
        with self._lock:
            old, self._core = self._core, None
            self.address, self.snapshot = address or None, EMPTY
            if address and token:
                core = self._core = _Core(self, address, token, self._last_thread)
                self._last_thread = core.thread
                self.snapshot = {**EMPTY, "status": "connecting"}
            else:
                core = None
            told = bool(self._listeners)
        if old is not None:
            old.stop()
        if core is not None:
            core.thread.start()
        if told:
            self._dispatch(self._deliver)

    def stop(self, timeout=0.0):
        """Leállítás; `timeout` > 0 esetén legfeljebb ennyit vár a döntések mentésére."""
        with self._lock:
            core, self._core = self._core, None
            self.snapshot = EMPTY
        if core is not None:
            core.stop()
            if timeout:
                core.thread.join(timeout)

    def verify(self, address, token, done):
        """Próba háttérszálon, a mentett beállítás érintése nélkül: done(None | ok)."""
        def run():
            try:
                reason = probe(address, token)
            except Exception:
                self.log(traceback.format_exc())
                reason = "unreachable"
            self._dispatch(lambda: done(reason))
        threading.Thread(target=run, name="ha-probe", daemon=True).start()

    def set_token(self, token):
        store.save_token(token, self.token_file)

    def clear_token(self):
        store.delete_token(self.token_file)
        self.start(self.address)

    # ---------------------------------------------------------------- műveletek
    def _post(self, name, *args):
        core = self._core
        if core is not None:
            core.post(getattr(core, name), *args)

    def network_changed(self):
        """Megváltozott a hálózat (pl. visszajött a WiFi): azonnali próba, várakozás nélkül."""
        self._post("kick")

    def act(self, key, action, value=None, entity_id=None):
        """toggle | on | off | stop | pause | level (érték: a csempe `level` mezőjének egységében) |
        kelvin | hs ([színezet, telítettség]) | mode (a fűtés módja)."""
        self._post("act", key, action, value, entity_id)

    def lights_off(self):
        self._post("lights_off")

    def set_favorite(self, key, on):
        self._post("set_favorite", key, bool(on))

    def set_visible(self, key, on):
        self._post("set_visible", key, bool(on))

    def set_room(self, area, on):
        """Egy szoba (a HA azonosítójával; az „Egyéb” üres) kizárása vagy visszakapcsolása. Csak helyi."""
        self._post("set_room", area, bool(on))

    def set_confirm(self, key, on):
        self._post("set_confirm", key, bool(on))

    def set_color_picker(self, key, on):
        self._post("set_color_picker", key, bool(on))

    def set_here(self, area):
        """A kijelző szobája (a HA azonosítójával; üres: nincs megadva): a Kedvencek alapsorrendjében elöl áll."""
        self._post("set_here", area)

    def set_thermometer(self, entity_id, on):
        """Egy hőmérő legyen-e a hőmérséklet-oldalon. Csak helyi."""
        self._post("set_thermometer", entity_id, bool(on))

    def set_outside(self, entity_id):
        """A kinti hőmérő; üres: nincs megadva."""
        self._post("set_outside", entity_id)

    def set_cameras_on(self, on):
        """A kamerák csoport közös kapcsolója. Csak helyi."""
        self._post("set_cameras_on", bool(on))

    def set_camera_visible(self, key, on):
        """Egy kamera láthatósága (nyilvántartási kulccsal). Csak helyi."""
        self._post("set_camera_visible", key, bool(on))

    def set_camera_order(self, keys):
        """Saját kamerasorrend (nyilvántartási kulcsokkal); None: vissza a HA sorrendjére."""
        self._post("set_camera_order", list(keys) if keys else None)

    def camera_credentials(self):
        """(cím, kulcs) a kamerakép-letöltőnek; naplóba vagy pillanatképbe soha nem kerül."""
        core = self._core
        if core is None:
            return "", ""
        return core.address or "", core._token or ""

    def request_camera_stream(self, entity_id, on_done, timeout=8.0):
        """A kamera HLS-útvonalának lekérése a meglévő WebSocket-kapcsolaton: on_done(rel_url | None, err | None).

        A visszaadott útvonal aláírt kulcsot tartalmaz: naplóba vagy pillanatképbe soha nem kerül.
        Ha a HA szerint csak WebRTC érhető el, hiba nélkül 'webrtc_only' jelzéssel tér vissza.
        """
        core = self._core
        if core is None or core.ws is None or core.status != "connected":
            self._dispatch(lambda: on_done(None, "offline"))
            return

        async def _ask():
            st = core.states.get(entity_id) or {}
            attrs = model.attrs_of(st)
            feat = int(model.number(attrs.get("supported_features")) or 0)
            stype = str(attrs.get("frontend_stream_type") or "").strip().lower()
            if cameras.stream_mode(feat, stype) == "webrtc":
                self._dispatch(lambda: on_done(None, "webrtc_only"))
                return
            if not stype and core._cam_caps_supported is not False:
                try:
                    caps = await core._request("camera/capabilities", timeout=min(timeout, 3.0), entity_id=entity_id)
                    core._cam_caps_supported = True
                    types = (caps or {}).get("frontend_stream_types") if isinstance(caps, dict) else None
                    if isinstance(types, list) and cameras.stream_mode(feat, stype, types) == "webrtc":
                        self._dispatch(lambda: on_done(None, "webrtc_only"))
                        return
                except HaError as e:
                    if e.args and str(e.args[0]) == "unknown_command":
                        core._cam_caps_supported = False
                except (TimeoutError, WsError):
                    pass
            try:
                res = await core._request("camera/stream", timeout=timeout, entity_id=entity_id, format="hls")
                rel = (res or {}).get("url") if isinstance(res, dict) else None
                if isinstance(rel, str) and rel.strip():
                    u = rel.strip()
                    self._dispatch(lambda u=u: on_done(u, None))
                else:
                    self._dispatch(lambda: on_done(None, "no_stream"))
            except (HaError, TimeoutError, WsError) as e:
                if isinstance(e, WsError):
                    code = e.reason
                elif isinstance(e, HaError) and e.args:
                    code = cameras.sanitize_gst_err(str(e.args[0]))
                else:
                    code = "stream_err"
                self._dispatch(lambda c=code: on_done(None, c))

        core.post(core._spawn, _ask())

    def watch_history(self, on):
        """Amíg be van kapcsolva, az elmúlt nap a pillanatképben van, és ötpercenként frissül."""
        self._post("watch_history", bool(on))

    def set_weather(self, key):
        """Az időjárás forrása: egy sor kulcsa (weather.rows), üres: magától, ha_weather.OFF: ne mutassa."""
        self._post("set_weather", key)

    def watch_forecast(self, on):
        """Amíg be van kapcsolva, az időjárás előrejelzése a pillanatképben van, és a HA frissíti."""
        self._post("watch_forecast", bool(on))

    def follow(self, entity_ids):
        """Bármilyen entitások állapota a pillanatkép `entities` részébe; az új lista a régi helyére lép."""
        self.followed = frozenset(entity_ids)      # egy új cím vagy kulcs után is érvényes
        self._post("follow", self.followed)

    def set_order(self, page, keys):
        """Egy lap saját sorrendje: szoba-azonosító vagy model.FAVORITES; None: vissza az alapsorrendre."""
        self._post("set_order", page, list(keys) if keys else None)
