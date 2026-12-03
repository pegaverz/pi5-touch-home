#!/usr/bin/env python3
"""Pi5 Touch Home – Alvó Android (inaktivitásnál Waydroid fagyasztás és gyors ébredés).

Ha a beállított ideig (Ki / 5 / 10 / 30 perc, alap 10) nincs Android-ablak
előtérben és nem szól lejátszás, lefagyasztja a Waydroid konténert (lxc-freeze),
így az nem fogyaszt CPU-t. Koppintásra / Android ablak előrehozásakor azonnal
felébreszti (lxc-unfreeze).
"""
import os
import subprocess
import threading
import time

import android as pth_android
import nav as pth_nav

ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
IDLE_POLL_S = 10.0
FROZEN_POLL_S = 0.4
PLAYING_GRACE_S = 30.0


def _default_container_state():
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return "STOPPED"
    if not pth_android.container_active():
        return "STOPPED"
    try:
        r = subprocess.run(
            ["sudo", "-n", ROOT_HELPER, "waydroid-state"],
            capture_output=True, text=True, timeout=3.0,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().upper()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "STOPPED"


class AndroidSleepManager:
    """Figyeli az Android előtér-állapotát és kezeli a fagyasztást / ébresztést."""

    def __init__(
        self,
        get_sleep_minutes,
        on_state_change=None,
        active_window_fn=None,
        container_state_fn=None,
        is_playing_fn=None,
        freeze_fn=None,
        unfreeze_fn=None,
        now_fn=None,
    ):
        self._get_sleep_minutes = get_sleep_minutes
        self._on_state_change = on_state_change
        self._active_window_fn = active_window_fn or (lambda: pth_nav.active_toplevel()[0])
        self._container_state_fn = container_state_fn or _default_container_state
        self._is_playing_fn = is_playing_fn or pth_android.is_playing
        self._freeze_fn = freeze_fn or pth_android.freeze
        self._unfreeze_fn = unfreeze_fn or pth_android.unfreeze
        self._now = now_fn or time.monotonic

        self._lock = threading.Lock()
        self.last_fg_ts = None
        self._playing_grace_until = 0.0
        self._assumed_frozen = False
        self._busy = False
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._thread = None

    def _notify(self, state_str):
        if self._on_state_change:
            try:
                self._on_state_change(state_str)
            except Exception:
                pass

    def reset_activity(self):
        with self._lock:
            self.last_fg_ts = self._now()
            self._playing_grace_until = 0.0

    def step(self):
        """Egy ellenőrzési lépés. Visszaadja az állapotot (tesztelhető)."""
        if not self._lock.acquire(blocking=False):
            return "busy"
        try:
            now = self._now()
            try:
                mins = int(self._get_sleep_minutes() or 0)
            except (TypeError, ValueError):
                mins = 10

            active_aid = self._active_window_fn()
            if pth_nav.is_android_app_id(active_aid):
                self.last_fg_ts = now
                self._playing_grace_until = 0.0
                if self._assumed_frozen or self._container_state_fn() == "FROZEN":
                    if self._unfreeze_fn():
                        self._assumed_frozen = False
                        self._notify("running")
                        return "unfrozen"
                return "active_fg"

            st = self._container_state_fn()
            if st == "STOPPED":
                self._assumed_frozen = False
                self.last_fg_ts = now
                return "stopped"
            if st == "FROZEN":
                self._assumed_frozen = True
                return "frozen"
            if st != "RUNNING":
                return "unknown"

            self._assumed_frozen = False
            if mins <= 0:
                return "disabled"

            if self.last_fg_ts is None:
                self.last_fg_ts = now
                return "idle_waiting"

            if (now - self.last_fg_ts) < mins * 60:
                return "idle_waiting"

            if now < self._playing_grace_until:
                return "playing_grace"

            if self._is_playing_fn():
                self._playing_grace_until = now + PLAYING_GRACE_S
                return "playing"

            if self._freeze_fn():
                self._assumed_frozen = True
                self._notify("frozen")
                return "frozen_now"
            return "freeze_failed"
        finally:
            self._lock.release()

    def wake_if_needed(self):
        """Azonnali ébresztés háttérszálon, ha Android ablak kapott fókuszt."""
        if not self._assumed_frozen:
            return
        self._wake_evt.set()

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        if os.environ.get("PTH_TEST") or not pth_android.is_installed():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_evt.set()
        self._wake_evt.set()

    def _run_loop(self):
        while not self._stop_evt.is_set():
            try:
                self.step()
            except Exception:
                pass
            wait_s = FROZEN_POLL_S if self._assumed_frozen else IDLE_POLL_S
            self._wake_evt.wait(wait_s)
            self._wake_evt.clear()
