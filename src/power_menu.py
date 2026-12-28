#!/usr/bin/env python3
"""Pi5 Touch Home – a kikapcsolás, az újraindítás és az Android indításának logikája.

A felülete a gyorspanel kis menüje (quick_settings.py). Megerősítés második koppintásra, 4 mp-es visszaállítás,
elsötétítés, tiltás futó időzítőnél, háttérben az Android állapotának ellenőrzése.
"""
import threading

import android as pth_android

try:
    import display_brightness as pth_brightness
except Exception:  # noqa: BLE001  # fényerő-állítás nélkül is működjön
    pth_brightness = None

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    GLib = None

# Ha a megerősített leállítás ennyi idő után sem történt meg, a fényerő visszaáll
SHUTDOWN_FAILED_S = 30
ARM_TIMEOUT_S = 4
TIMER_BLOCK_TEXT = "Fut az időzítő – a kikapcsolás és az újraindítás addig le van tiltva."


def android_label_and_sensitive(state):
    """(felirat, kattintható-e) az Android aktuális állapota alapján."""
    if state == "running":
        return "Android leállítása", True
    if state == "frozen":
        return "Android alszik (leállítás)", True
    if state == "initializing":
        return "Android készül…", False
    if state == "not_installed":
        return "Android nincs telepítve", False
    if state == "unknown":
        # Nem válaszoló konténer: a leállítás előbb ébreszt, így ez a biztonságos művelet
        return "Android leállítása (nem válaszol)", True
    return "Android indítása", True


class PowerActions:
    """A kikapcsolás, az újraindítás és az Android gombjainak állapotgépe."""

    BASE_TEXTS = {
        "poweroff": "Kikapcsolás",
        "reboot": "Újraindítás",
        "android": "Android indítása",
    }

    def __init__(self, app, on_dim=None, on_update=None, on_done=None,
                 timeout_add_s=None, source_remove=None, idle_add=None,
                 status_fn=None):
        self.app = app
        self._on_dim = on_dim or (lambda _on: None)
        self._on_update = on_update or (lambda: None)
        self._on_done = on_done or (lambda _keep_dim: None)
        self._timeout_add_s = timeout_add_s or (GLib.timeout_add_seconds if GLib else None)
        self._source_remove = source_remove or (GLib.source_remove if GLib else None)
        self._idle_add = idle_add or (GLib.idle_add if GLib else (lambda fn: fn()))
        self._status_fn = status_fn or pth_android.detailed_status
        self.android_state = "stopped"
        self.timer_running = False
        self.animations = True
        self._armed = {}
        self._arm_timers = {}
        self._check_inflight = False
        self._failed_tid = 0
        self.texts = dict(self.BASE_TEXTS)
        self.dimmer = pth_brightness and pth_brightness.ShutdownDim(
            lambda: getattr(self.app, "brightness_ctl", None),
            self._on_dim,
            (lambda ms, cb: GLib.timeout_add(ms, cb)) if GLib else (lambda _ms, cb: 0),
            self._source_remove or (lambda _tid: None),
        )

    def note(self):
        return TIMER_BLOCK_TEXT if self.timer_running else ""

    def label_for(self, key):
        base = self.texts[key]
        if self._armed.get(key):
            return f"{base} – biztos? Koppints újra"
        return base

    def sensitive_for(self, key):
        if key in ("poweroff", "reboot"):
            return not self.timer_running
        return android_label_and_sensitive(self.android_state)[1]

    def set_animations(self, on):
        self.animations = bool(on)

    def undim(self):
        if self._failed_tid and self._source_remove:
            self._source_remove(self._failed_tid)
            self._failed_tid = 0
        if self.dimmer:
            self.dimmer.restore(self.animations)

    def reset_armed(self):
        for tid in list(self._arm_timers.values()):
            if tid and self._source_remove:
                self._source_remove(tid)
        self._arm_timers.clear()
        self._armed.clear()

    def apply_android_state(self, st):
        self.android_state = st
        txt, _sens = android_label_and_sensitive(st)
        self.texts["android"] = txt
        self._on_update()
        return False

    def prepare(self, is_open_fn):
        """Megnyitás előtt frissíti az időzítő-tiltást, elindítja a háttér Android-lekérdezést."""
        self.reset_armed()
        self.undim()
        self.timer_running = bool(getattr(self.app, "timer_end", None))
        cached = getattr(self.app, "android", "?")
        if cached in ("running", "frozen", "stopped", "initializing", "not_installed", "unknown"):
            self.apply_android_state(cached)
        else:
            self.apply_android_state("stopped")

        if self._check_inflight:
            return
        self._check_inflight = True

        def check_android():
            st = "unknown"
            try:
                st = self._status_fn()
            finally:
                def apply():
                    self._check_inflight = False
                    if is_open_fn():
                        self.apply_android_state(st)
                    return False
                self._idle_add(apply)

        threading.Thread(target=check_android, daemon=True).start()

    def close(self, keep_dim=False):
        self.reset_armed()
        if not keep_dim:
            self.undim()

    def click(self, key):
        confirm = key in ("poweroff", "reboot")
        if not self.sensitive_for(key):
            return
        if confirm and not self._armed.get(key):
            self.reset_armed()
            self._armed[key] = True
            if self.dimmer:
                self.dimmer.dim(self.animations)
            self._on_update()

            def disarm(k=key):
                self._arm_timers.pop(k, None)
                if self._armed.pop(k, False):
                    self.undim()
                    self._on_update()
                return False

            if self._timeout_add_s:
                self._arm_timers[key] = self._timeout_add_s(ARM_TIMEOUT_S, disarm)
            return

        self.close(keep_dim=confirm)
        if confirm and self._timeout_add_s:
            def failed():
                self._failed_tid = 0
                self.undim()
                return False

            self._failed_tid = self._timeout_add_s(SHUTDOWN_FAILED_S, failed)
        self._on_done(confirm)
        if key == "poweroff":
            if not getattr(self.app, "timer_end", None):
                self.app.do_poweroff()
        elif key == "reboot":
            if not getattr(self.app, "timer_end", None):
                self.app.do_reboot()
        elif key == "android":
            if self.android_state in ("running", "frozen", "unknown"):
                self.app._android_stop()
            elif self.android_state == "stopped":
                self.app._android_start()
