#!/usr/bin/env python3
"""Pi5 Touch Home – squeekboard gombnyomás- és láthatóság-figyelés (osk-state.json + feedbackd).

A squeekboard valódi billentyűlenyomáskor libfeedback-en keresztül meghívja az
org.sigxcpu.Feedback.TriggerFeedback("sm.puri.squeekboard", "button-pressed", ...)
D-Bus metódust (gombok közötti / melletti üres területre koppintva NEM).
Ezt a natív Gio.DBusConnection BecomeMonitor szűrője ~1 ms alatti késéssel kapja el,
külső folyamat és stdio pufferelés nélkül.

A billentyűzet láthatóságát az osk_proxy.py által írt tényleges állapotfájlból
(osk-state.json, Gio.FileMonitor) olvassa, így az eltiltott (SUPPRESSED) megjelenésnél
soha nem nyit hangcsatornát. Az sm.puri.OSK0.Visible csak tartalék, ha a proxy nem fut.
"""
import json
import os
import signal
import threading

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

FEEDBACK_IFACE = "org.sigxcpu.Feedback"
FEEDBACK_MEMBER = "TriggerFeedback"
OSK_BUS_NAME = "sm.puri.OSK0"
OSK_OBJ_PATH = "/sm/puri/OSK0"
OSK_IFACE = "sm.puri.OSK0"
PROPS_IFACE = "org.freedesktop.DBus.Properties"


def osk_state_path():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "pi5-touch-home", "osk-state.json")


def read_osk_shown(path=None):
    """Tényleges láthatóság az élő osk_proxy állapotfájljából (True/False), vagy None ha a proxy nem él."""
    p = path or osk_state_path()
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        pid = int(data.get("pid") or 0)
        if pid <= 0:
            return None
        os.kill(pid, 0)
        return bool(data.get("shown", False))
    except (OSError, ValueError, TypeError):
        return None


def is_osk_keypress(app_id, event):
    """Igaz, ha a feedbackd esemény valódi képernyő-billentyűzet gombnyomás."""
    if event != "button-pressed":
        return False
    low = (app_id or "").lower()
    return "squeekboard" in low or "osk0" in low


def send_test_feedback(app_id="sm.puri.squeekboard", event="button-pressed"):
    """Valódi TriggerFeedback D-Bus hívás küldése méréshez / teszthez."""
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    bus.call_sync(
        FEEDBACK_IFACE,
        "/org/sigxcpu/Feedback",
        FEEDBACK_IFACE,
        FEEDBACK_MEMBER,
        GLib.Variant("(ssa{sv}i)", (app_id, event, {}, -1)),
        None,
        Gio.DBusCallFlags.NONE,
        2000,
        None,
    )


class FeedbackKeyMonitor:
    """D-Bus monitor a squeekboard gombnyomásaihoz és a tényleges OSK láthatósághoz."""

    def __init__(self, on_keypress, on_osk_visible=None, state_path=None):
        self._on_keypress = on_keypress
        self._on_osk_visible = on_osk_visible
        self._state_path = state_path or osk_state_path()
        self._last_osk_vis = None
        self._stop = False
        self._stop_evt = threading.Event()
        self._loop = None
        self._ctx = None
        self._mon_conn = None
        self._sub_ids = []
        self._ready = threading.Event()
        self._thread = None

    def _emit_osk_visible(self, vis):
        if self._on_osk_visible is None:
            return
        vis = bool(vis)
        if vis == self._last_osk_vis:
            return
        self._last_osk_vis = vis
        try:
            self._on_osk_visible(vis)
        except Exception:  # noqa: BLE001
            pass

    def start(self, wait_ready=1.0):
        self._stop = False
        self._stop_evt.clear()
        self._ready.clear()
        self._last_osk_vis = None
        self._ctx = GLib.MainContext.new()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if wait_ready:
            self._ready.wait(timeout=wait_ready)

    def stop(self, timeout=2.0):
        """Leállítja a figyelő szálat. A kilépést a szál SAJÁT fő kontextusára tett
        üresjárati forrás kéri (a GLib.idle_add az alapértelmezett kontextusra tenné,
        amit ez a szál nem futtat), így a ciklus akkor is kilép, ha a stop() a
        loop.run() előtt érkezik."""
        self._stop = True
        self._stop_evt.set()
        ctx = self._ctx
        if ctx is not None:
            try:
                src = GLib.idle_source_new()
                src.set_callback(self._quit_cb)
                src.attach(ctx)
                ctx.wakeup()
            except Exception:  # noqa: BLE001
                pass
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _quit_cb(self, *_a):
        loop = self._loop
        if loop is not None:
            loop.quit()
        return False

    def _query_osk_visible(self, bus):
        if self._on_osk_visible is None:
            return
        shown = read_osk_shown(self._state_path)
        if shown is not None:
            self._emit_osk_visible(shown)
            return
        try:
            res = bus.call_sync(
                OSK_BUS_NAME,
                OSK_OBJ_PATH,
                PROPS_IFACE,
                "Get",
                GLib.Variant("(ss)", (OSK_IFACE, "Visible")),
                GLib.VariantType("(v)"),
                Gio.DBusCallFlags.NONE,
                1000,
                None,
            )
            vis = bool(res.unpack()[0])
        except GLib.Error:
            vis = False
        self._emit_osk_visible(vis)

    def _on_osk_props_changed(self, _conn, _sender, _path, _iface, _sig, params, _bus):
        if self._on_osk_visible is None:
            return
        shown = read_osk_shown(self._state_path)
        if shown is not None:
            self._emit_osk_visible(shown)
            return
        try:
            iface_name, changed, _inv = params.unpack()
            if iface_name == OSK_IFACE and "Visible" in changed:
                self._emit_osk_visible(bool(changed["Visible"]))
        except Exception:  # noqa: BLE001
            pass

    def _on_state_dir_changed(self, _mon, fobj, other, kind):
        if kind not in (
            Gio.FileMonitorEvent.CREATED,
            Gio.FileMonitorEvent.CHANGED,
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
            Gio.FileMonitorEvent.MOVED_IN,
            Gio.FileMonitorEvent.RENAMED,
        ):
            return
        target = self._state_path
        paths = (fobj.get_path() if fobj is not None else None, other.get_path() if other is not None else None)
        if target in paths:
            shown = read_osk_shown(target)
            if shown is not None:
                self._emit_osk_visible(shown)

    def _on_monitor_msg(self, _conn, msg, incoming):
        if incoming and msg.get_message_type() == Gio.DBusMessageType.METHOD_CALL:
            if msg.get_interface() == FEEDBACK_IFACE and msg.get_member() == FEEDBACK_MEMBER:
                body = msg.get_body()
                if body is not None:
                    vals = body.unpack()
                    if len(vals) >= 2:
                        app_id, event = vals[0], vals[1]
                        if is_osk_keypress(app_id, event):
                            try:
                                self._on_keypress(app_id, event)
                            except Exception:  # noqa: BLE001
                                pass
        return None

    def _run(self):
        ctx = self._ctx
        ctx.push_thread_default()
        try:
            while not self._stop:
                bus = None
                mon_conn = None
                state_mon = None
                sub_ids = []
                loop = GLib.MainLoop.new(ctx, False)
                self._loop = loop
                try:
                    addr = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
                    mon_conn = Gio.DBusConnection.new_for_address_sync(
                        addr,
                        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                        | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                        None,
                        None,
                    )
                    rule = (
                        f"type='method_call',interface='{FEEDBACK_IFACE}',"
                        f"member='{FEEDBACK_MEMBER}'"
                    )
                    mon_conn.call_sync(
                        "org.freedesktop.DBus",
                        "/org/freedesktop/DBus",
                        "org.freedesktop.DBus.Monitoring",
                        "BecomeMonitor",
                        GLib.Variant("(asu)", ([rule], 0)),
                        None,
                        Gio.DBusCallFlags.NONE,
                        3000,
                        None,
                    )
                    mon_conn.add_filter(self._on_monitor_msg)
                    self._mon_conn = mon_conn

                    if self._on_osk_visible is not None:
                        try:
                            st_dir = os.path.dirname(self._state_path)
                            os.makedirs(st_dir, mode=0o700, exist_ok=True)
                            state_mon = Gio.File.new_for_path(st_dir).monitor_directory(
                                Gio.FileMonitorFlags.WATCH_MOVES, None
                            )
                            state_mon.connect("changed", self._on_state_dir_changed)
                        except Exception:  # noqa: BLE001
                            state_mon = None
                        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                        sid = bus.signal_subscribe(
                            None,
                            PROPS_IFACE,
                            "PropertiesChanged",
                            OSK_OBJ_PATH,
                            OSK_IFACE,
                            Gio.DBusSignalFlags.NONE,
                            self._on_osk_props_changed,
                            bus,
                        )
                        sub_ids.append(sid)
                        self._query_osk_visible(bus)

                    self._sub_ids = sub_ids
                    self._ready.set()
                    if not self._stop:
                        loop.run()
                except Exception:  # noqa: BLE001
                    self._ready.set()
                    if not self._stop:
                        self._stop_evt.wait(2.0)
                finally:
                    if state_mon is not None:
                        try:
                            state_mon.cancel()
                        except Exception:  # noqa: BLE001
                            pass
                    if bus is not None:
                        for sid in sub_ids:
                            try:
                                bus.signal_unsubscribe(sid)
                            except Exception:  # noqa: BLE001
                                pass
                    if mon_conn is not None:
                        try:
                            mon_conn.close_sync(None)
                        except Exception:  # noqa: BLE001
                            pass
                    self._mon_conn = None
                    self._loop = None
        finally:
            ctx.pop_thread_default()


def run_settings_watch_loop(settings_path, on_change):
    """Főszálas eseményhurok: inotify-val figyeli a settings.json-t (0 ébr/mp), SIGTERM/SIGINT-re kilép."""
    loop = GLib.MainLoop()
    mon = None
    try:
        cfg_dir = os.path.dirname(os.path.abspath(settings_path))
        os.makedirs(cfg_dir, exist_ok=True)
        base = os.path.basename(settings_path)
        mon = Gio.File.new_for_path(cfg_dir).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)

        def _changed(_m, fobj, other, kind):
            if kind not in (
                Gio.FileMonitorEvent.CREATED,
                Gio.FileMonitorEvent.CHANGED,
                Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.MOVED_IN,
                Gio.FileMonitorEvent.RENAMED,
                Gio.FileMonitorEvent.DELETED,
            ):
                return
            names = (
                os.path.basename(fobj.get_path()) if (fobj is not None and fobj.get_path()) else "",
                os.path.basename(other.get_path()) if (other is not None and other.get_path()) else "",
            )
            if base in names:
                try:
                    on_change()
                except Exception:  # noqa: BLE001
                    pass

        mon.connect("changed", _changed)
    except Exception:  # noqa: BLE001
        mon = None

    def _quit(*_a):
        loop.quit()
        return False

    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, _quit)
    try:
        loop.run()
    finally:
        if mon is not None:
            try:
                mon.cancel()
            except Exception:  # noqa: BLE001
                pass
