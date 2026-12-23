#!/usr/bin/env python3
"""Bezárás után: eltűnt az ablak, kérdez az app („Menti a változtatásokat?”), vagy csak lassan zárul?

A bezárás csak kérés: az app dönthet úgy, hogy előbb kérdez. A kérdés az ablakon belül jelenik meg, a
kompozitor nem tud róla. Az akadálymentesítési busz (AT-SPI) viszont megmutatja a párbeszédablakot, lerakott
ablaknál is, GTK-appnál és Chromiumban egyaránt. Amelyik ablak marad, de nem mutat párbeszédablakot, az
lassan zárul: azt nem hozzuk elő. Az Android-appok bezárása nem erre megy."""

import os
import time

import toplevels as pth_toplevels

try:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
except (ImportError, ValueError):  # pragma: no cover - GTK nélküli tesztkörnyezet
    Gio = None
    GLib = None

POLL_S = 0.02          # a legtöbb ablak 5–30 ms alatt eltűnik
SLOW_AFTER_S = 0.7     # utána ritkábban nézzük
SLOW_POLL_S = 0.15
ASK_AFTER_S = 0.06     # ennyi után nézzük először, hogy kérdez-e
ASK_EVERY_S = 0.1
SLOW_ASK_EVERY_S = 0.3
OTHERS_S = 0.3         # ha az egyik már kérdez, a többire ennyit várunk
CALL_MS = 250          # a lefagyott app ne tartson fel
MAX_DEPTH = 8
MAX_NODES = 200

_REGISTRY = ("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root")
_ACC = "org.a11y.atspi.Accessible"


def _norm(title):
    """A címek írásjelei eltérnek (a Chromium kötőjele a busz és az ablaklista közt más)."""
    return "".join(ch for ch in str(title or "").lower() if ch.isalnum())


class Bus:
    """Az akadálymentesítési busz; minden hiba „nem tudjuk” (üres válasz)."""

    def __init__(self):
        self.conn = None
        if Gio is None:
            return
        try:
            ses = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            addr = ses.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None,
                                 Gio.DBusCallFlags.NONE, CALL_MS, None).unpack()[0]
            self.conn = Gio.DBusConnection.new_for_address_sync(
                addr, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                None, None)
            self.conn.set_exit_on_close(False)
        except GLib.Error:
            self.conn = None

    def _call(self, node, iface, method, args=None):
        if self.conn is None:
            return None
        try:
            return self.conn.call_sync(node[0], node[1], iface, method, args, None,
                                       Gio.DBusCallFlags.NONE, CALL_MS, None).unpack()[0]
        except GLib.Error:
            return None

    def children(self, node):
        return [tuple(c) for c in self._call(node, _ACC, "GetChildren") or ()]

    def role(self, node):
        return str(self._call(node, _ACC, "GetRoleName") or "")

    def name(self, node):
        return str(self._call(node, "org.freedesktop.DBus.Properties", "Get",
                              GLib.Variant("(ss)", (_ACC, "Name"))) or "")

    def apps(self):
        me = os.getpid()
        return [a for a in self.children(_REGISTRY)
                if self._call(("org.freedesktop.DBus", "/org/freedesktop/DBus"), "org.freedesktop.DBus",
                              "GetConnectionUnixProcessID", GLib.Variant("(s)", (a[0],))) != me]

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close_sync(None)
            except GLib.Error:
                pass
            self.conn = None


def _has_dialog(bus, frame):
    """Van-e párbeszédablak a megadott ablakban."""
    level, seen = [frame], 0
    for _ in range(MAX_DEPTH):
        nxt = []
        for node in level:
            for ch in bus.children(node):
                seen += 1
                if seen > MAX_NODES:
                    return False
                if "dialog" in bus.role(ch):
                    return True
                nxt.append(ch)
        level = nxt
    return False


def asking(windows, bus):
    """A `windows` közül azok, amelyek épp kérdeznek."""
    want = [(w, _norm(w.get("title"))) for w in windows]
    want = [(w, t) for w, t in want if t]
    out = []
    if not want:
        return out
    for app in bus.apps():
        tops = bus.children(app)
        for top in tops:
            name = _norm(bus.name(top))
            hits = [w for w, t in want if name and (name == t or name.startswith(t) or t.startswith(name))]
            hits = [w for w in hits if w not in out]
            if not hits:
                continue
            # A régebbi GTK-appok kérdése külön ablak ugyanabban az appban
            if _has_dialog(bus, top) or any(bus.role(o) in ("dialog", "alert") for o in tops if o != top):
                out.extend(hits)
    return out


def windows_left(targets, wins):
    """A `targets` közül a még nyitott ablakok."""
    idents = {str(w.get("identifier") or "") for w in wins} - {""}
    named = {(w.get("app_id"), w.get("title")) for w in wins}
    # Az azonosító egy pillanatig hiányozhat az ablaklistából: az nem eltűnt ablak
    unknown = {w.get("app_id") for w in wins if not w.get("identifier")}
    return [
        t for t in targets
        if ((t["identifier"] in idents or t.get("app_id") in unknown) if t.get("identifier")
            else (t.get("app_id"), t.get("title")) in named)
    ]


def _current(targets, wins):
    """A megmaradt ablakok a mostani címükkel (a kérdés közben változhat)."""
    by_id = {w.get("identifier"): w for w in wins if w.get("identifier")}
    return [{**t, "title": by_id.get(t.get("identifier"), t).get("title")} for t in targets]


def wait_closed(targets, timeout_s, stop=None, list_fn=None, ask_fn=None):
    """Megvárja a bezárt ablakok eltűnését: `(megmaradt, ebből kérdező)`.

    Azonnal visszatér, ha mind eltűnt, vagy ha ami maradt, az kérdez."""
    lw = list_fn or pth_toplevels.list_windows
    bus = None
    start = now = time.monotonic()
    deadline, next_ask = now + timeout_s, now + ASK_AFTER_S
    asks = []
    try:
        while True:
            wins = lw()
            left = _current(windows_left(targets, wins), wins)
            if not left:
                return [], []
            now = time.monotonic()
            slow = now - start > SLOW_AFTER_S
            if now >= next_ask:
                if ask_fn is None:
                    bus = Bus()
                    ask_fn = lambda ws, b=bus: asking(ws, b)  # noqa: E731
                had = bool(asks)
                asks = ask_fn(left)
                next_ask = time.monotonic() + (SLOW_ASK_EVERY_S if slow else ASK_EVERY_S)
                if len(asks) == len(left):
                    return left, asks
                if asks and not had:
                    deadline = min(deadline, now + OTHERS_S)
            if now >= deadline or (stop is not None and stop()):
                return left, asks
            time.sleep(SLOW_POLL_S if slow else POLL_S)
    finally:
        if bus is not None:
            bus.close()
