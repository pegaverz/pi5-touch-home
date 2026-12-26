#!/usr/bin/env python3
"""Pi5 Touch Home – MPRIS2 D-Bus médialejátszó-figyelő és vezérlő.

Csak valódi D-Bus MPRIS lejátszókat mutat (a Waydroid Android-konténer nem tesz közzé
MPRIS-t a Linux session buson, így Android-médiánál automatikusan rejtve marad).
A tiszta segédfüggvények GTK nélkül is importálhatók és unittesztelhetők.
"""
import os
import stat

try:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek Gio nélkül
    Gio = None
    GLib = None

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
ROOT_IFACE = "org.mpris.MediaPlayer2"
PROPS_IFACE = "org.freedesktop.DBus.Properties"

IGNORED_PLAYERS = {
    "org.mpris.MediaPlayer2.playerctld",
}


def pick_active_player(candidates):
    """Kiválasztja a legjobb aktív lejátszót a listából (`Playing` előnyt élvez `Paused`-dal szemben)."""
    valid = []
    for c in candidates or ():
        if not c or c.get("bus_name") in IGNORED_PLAYERS:
            continue
        title = str(c.get("title") or "").strip()
        st = str(c.get("status") or "").strip()
        if not title or st == "Stopped":
            continue
        valid.append(c)
    if not valid:
        return None
    for c in valid:
        if c.get("status") == "Playing":
            return c
    return valid[0]


def parse_mpris_snapshot(bus_name, identity, props):
    """MPRIS2 Properties dict-ből egységes „Most szól” adatszerkezet."""
    if not bus_name or bus_name in IGNORED_PLAYERS or not isinstance(props, dict):
        return None
    status = str(props.get("PlaybackStatus") or "Stopped")
    meta = props.get("Metadata") or {}
    if not isinstance(meta, dict):
        meta = {}
    title = str(meta.get("xesam:title") or "").strip()
    if not title or status == "Stopped":
        return None
    raw_artist = meta.get("xesam:artist")
    if isinstance(raw_artist, (list, tuple)):
        artist = ", ".join(str(a).strip() for a in raw_artist if str(a or "").strip())
    else:
        artist = str(raw_artist or "").strip()
    player_name = str(identity or "").strip()
    if not player_name and bus_name.startswith(MPRIS_PREFIX):
        player_name = bus_name[len(MPRIS_PREFIX):].split(".", 1)[0].capitalize()
    return {
        "bus_name": bus_name,
        "title": title,
        "artist": artist,
        "player": player_name,
        "status": status,
        "playing": status == "Playing",
        "art": str(meta.get("mpris:artUrl") or "").strip(),
        "can_next": bool(props.get("CanGoNext", True)),
        "can_prev": bool(props.get("CanGoPrevious", True)),
    }


COVER_MAX_BYTES = 8_000_000
COVER_MAX_PIXELS = 16_000_000      # kibontva legfeljebb kb. 48 MB


def _read_file(path):
    """Egy szabályos fájl tartalma; csőre vagy eszközre nem vár."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        return f.read(COVER_MAX_BYTES + 1) if stat.S_ISREG(os.fstat(fd).st_mode) else None


def load_cover(url, side):
    """Egy borító `side` × `side` képpontban (RGB bájtok), vagy None. Lassú lehet: háttérszálon hívd."""
    import io
    import urllib.parse
    import urllib.request

    from PIL import Image, ImageOps

    import app_icons
    try:
        link = urllib.parse.urlsplit(url)
        if link.scheme == "file":
            data = _read_file(urllib.request.url2pathname(link.path))
        else:
            data = app_icons.fetch_https(url, COVER_MAX_BYTES)
        if not data or len(data) > COVER_MAX_BYTES:
            return None
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > COVER_MAX_PIXELS:       # a fejlécből, még kibontás előtt
            return None
        img.draft("RGB", (side * 2, side * 2))
        return ImageOps.fit(img.convert("RGB"), (side, side)).tobytes()
    except Exception:  # noqa: BLE001  # sérült képre a képkönyvtár szinte bármit dobhat: borító nélkül megy tovább
        return None


class MprisWatcher:
    """D-Bus MPRIS2 lejátszó figyelő Gio.DBusConnection-ön át."""

    def __init__(self, on_change):
        self._on_change = on_change
        self._conn = None
        self._subs = []
        self._active = None
        self._refreshing = False
        self._query_gen = 0

    def start(self):
        if Gio is None:
            return
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception:
            self._conn = None
            return
        self._subs.append(self._conn.signal_subscribe(
            "org.freedesktop.DBus",
            "org.freedesktop.DBus",
            "NameOwnerChanged",
            "/org/freedesktop/DBus",
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_name_changed,
        ))
        self._subs.append(self._conn.signal_subscribe(
            None,
            PROPS_IFACE,
            "PropertiesChanged",
            MPRIS_PATH,
            PLAYER_IFACE,
            Gio.DBusSignalFlags.NONE,
            self._on_props_changed,
        ))
        self.refresh()

    def stop(self):
        if self._conn is not None:
            for sid in self._subs:
                try:
                    self._conn.signal_unsubscribe(sid)
                except Exception:
                    pass
        self._query_gen += 1
        self._subs.clear()

    def _on_name_changed(self, _conn, _sender, _path, _iface, _signal, params):
        try:
            name = params.unpack()[0]
        except Exception:
            return
        if isinstance(name, str) and name.startswith(MPRIS_PREFIX):
            self.refresh()

    def _on_props_changed(self, *_args):
        self.refresh()

    def refresh(self):
        if self._conn is None or self._refreshing:
            return
        self._refreshing = True

        def on_names(conn, res):
            self._refreshing = False
            try:
                names = conn.call_finish(res).unpack()[0]
            except Exception:
                names = []
            players = [n for n in names if isinstance(n, str) and n.startswith(MPRIS_PREFIX) and n not in IGNORED_PLAYERS]
            if not players:
                self._query_gen += 1
                self._emit(None)
                return
            self._query_players(players)

        self._conn.call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ListNames",
            None,
            GLib.VariantType("(as)"),
            Gio.DBusCallFlags.NONE,
            1500,
            None,
            on_names,
        )

    def _query_players(self, names):
        self._query_gen += 1
        gen = self._query_gen
        pending = {"left": len(names), "cands": []}

        def finish_one():
            if gen != self._query_gen:
                return
            pending["left"] -= 1
            if pending["left"] <= 0:
                self._emit(pick_active_player(pending["cands"]))

        for bus_name in names:
            def got_props(conn, res, bn=bus_name):
                if gen != self._query_gen:
                    return
                try:
                    props = conn.call_finish(res).unpack()[0]
                except Exception:
                    props = None
                if not props:
                    finish_one()
                    return

                def got_identity(conn2, id_res, bn2=bn, pr=props):
                    if gen != self._query_gen:
                        return
                    try:
                        identity = conn2.call_finish(id_res).unpack()[0]
                    except Exception:
                        identity = ""
                    snap = parse_mpris_snapshot(bn2, identity, pr)
                    if snap is not None:
                        pending["cands"].append(snap)
                    finish_one()

                try:
                    conn.call(
                        bn, MPRIS_PATH, PROPS_IFACE, "Get",
                        GLib.Variant("(ss)", (ROOT_IFACE, "Identity")),
                        GLib.VariantType("(v)"),
                        Gio.DBusCallFlags.NONE,
                        600,
                        None,
                        got_identity,
                    )
                except Exception:
                    snap = parse_mpris_snapshot(bn, "", props)
                    if snap is not None:
                        pending["cands"].append(snap)
                    finish_one()

            self._conn.call(
                bus_name, MPRIS_PATH, PROPS_IFACE, "GetAll",
                GLib.Variant("(s)", (PLAYER_IFACE,)),
                GLib.VariantType("(a{sv})"),
                Gio.DBusCallFlags.NONE,
                800,
                None,
                got_props,
            )

    def _emit(self, snap):
        if snap != self._active:
            self._active = snap
            if self._on_change is not None:
                self._on_change(snap)

    def active(self):
        return self._active

    def control(self, action):
        method_map = {
            "play_pause": "PlayPause",
            "next": "Next",
            "prev": "Previous",
        }
        m = method_map.get(action)
        if not m or self._conn is None or not self._active:
            return False
        bn = self._active.get("bus_name")
        if not bn:
            return False
        self._conn.call(
            bn, MPRIS_PATH, PLAYER_IFACE, m,
            None, None, Gio.DBusCallFlags.NONE, 1500, None, None,
        )
        return True
