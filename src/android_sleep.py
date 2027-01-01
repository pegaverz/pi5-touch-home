#!/usr/bin/env python3
"""Pi5 Touch Home – Alvó Android (inaktivitásnál Waydroid fagyasztás és gyors ébredés).

Ha a beállított ideig (Ki / 5 / 10 / 30 perc, alap 10) nincs Android-ablak
előtérben és nem szól lejátszás, lefagyasztja a Waydroid konténert (lxc-freeze),
így az nem fogyaszt CPU-t. Koppintásra / Android ablak előrehozásakor azonnal
felébreszti (lxc-unfreeze).
"""
import os
import select
import subprocess
import threading
import time

import android as pth_android
import event_log as pth_event_log
import nav as pth_nav
import toplevels as pth_toplevels
import waybar_nav as pth_waybar_nav

ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
IDLE_POLL_S = 15.0
FROZEN_POLL_S = 20.0
PLAYING_GRACE_S = 30.0
PLAYBACK_UNKNOWN_LIMIT = 3
NET_CHECK_INTERVAL_S = 300.0
CRASH_CHECK_INTERVAL_S = 300.0
NETD_CONFIRM_COUNT = 3
NETD_CONFIRM_GAP_S = 3.0
HEAL_BACKOFF_S = (300.0, 900.0, 1800.0)  # sikertelen javítás után: 5, 15, 30 perc
# A root segéd ébresztési jelzője: appindítás / ablakmód / ébresztés frissíti (más
# folyamatból is, pl. gyorsbillentyűs „android.py launch”). Friss jelző = Android aktivitás.
AWAKE_MARKER = "/run/pi5-touch-home-waydroid.awake"


def _find_waydroid_cgroup_dir(cgroup_root="/sys/fs/cgroup"):
    """Megkeresi a Waydroid LXC payload cgroup v2 könyvtárát (sudo nélküli olvasáshoz)."""
    if not cgroup_root or not os.path.isdir(cgroup_root):
        return None
    direct = (
        os.path.join(cgroup_root, "lxc.payload.waydroid"),
        os.path.join(cgroup_root, "system.slice", "waydroid-container.service", "lxc.payload.waydroid"),
        os.path.join(cgroup_root, "system.slice", "lxc.payload.waydroid"),
    )
    for cand in direct:
        if os.path.isdir(cand):
            return cand
    # Sekély keresés (max. 2 szint) a system.slice/waydroid-container.service vagy gyökér alatt
    bases = [cgroup_root, os.path.join(cgroup_root, "system.slice")]
    for base in bases:
        try:
            with os.scandir(base) as it:
                for entry in it:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if entry.name == "lxc.payload.waydroid":
                        return entry.path
                    if "waydroid" in entry.name or entry.name.startswith("lxc."):
                        sub = os.path.join(entry.path, "lxc.payload.waydroid")
                        if os.path.isdir(sub):
                            return sub
        except OSError:
            continue
    return None


def read_cgroup_waydroid_state(cgroup_root="/sys/fs/cgroup"):
    """Kiolvasa a Waydroid konténer állapotát cgroup v2 fájlokból (0 sudo hívás).

    Visszatérés: "FROZEN", "RUNNING", "STOPPED" vagy None (ha cgroup v2 nem elérhető).
    """
    cg_dir = _find_waydroid_cgroup_dir(cgroup_root)
    if not cg_dir:
        return None
    try:
        freeze_p = os.path.join(cg_dir, "cgroup.freeze")
        if os.path.isfile(freeze_p):
            with open(freeze_p, encoding="utf-8") as f:
                if f.read().strip() == "1":
                    return "FROZEN"
        events_p = os.path.join(cg_dir, "cgroup.events")
        if os.path.isfile(events_p):
            vals = {}
            with open(events_p, encoding="utf-8") as f:
                for ln in f:
                    parts = ln.strip().split()
                    if len(parts) == 2:
                        vals[parts[0]] = parts[1]
            if vals.get("frozen") == "1":
                return "FROZEN"
            if vals.get("populated") == "1":
                return "RUNNING"
            if vals.get("populated") == "0":
                return "STOPPED"
    except OSError:
        return None
    return None


def _host_default_route_sig(route_path="/proc/net/route"):
    """A host alapértelmezett útvonalának aláírása (0 alfolyamat; WiFi-bontás észleléséhez)."""
    try:
        out = []
        with open(route_path, encoding="utf-8", errors="replace") as f:
            next(f, None)
            for ln in f:
                parts = ln.split()
                if len(parts) >= 4 and parts[1] == "00000000":
                    out.append((parts[0], parts[2]))
        return tuple(sorted(out))
    except OSError:
        return ()


def _default_activity_age():
    """Hány mp-e volt az utolsó ébresztés / appindítás (None, ha nincs jelző)."""
    if os.environ.get("PTH_TEST"):
        return None
    try:
        return max(0.0, time.time() - os.stat(AWAKE_MARKER).st_mtime)
    except OSError:
        return None


def _default_container_state():
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return "STOPPED"
    # Először sudo nélküli cgroup v2 olvasás (0 alfolyamat, 0 auth.log sor)
    cg_state = read_cgroup_waydroid_state()
    if cg_state is not None:
        return cg_state
    if not pth_android.container_active():
        return "STOPPED"
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            ["sudo", "-n", ROOT_HELPER, "waydroid-state"],
            capture_output=True, text=True, timeout=8.0,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().upper()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "STOPPED"


def _default_switcher_open():
    if os.environ.get("PTH_TEST"):
        return False
    try:
        return bool(pth_waybar_nav.read_launcher_state().get("switcher_open"))
    except OSError:
        return False


class AndroidSleepManager:
    """Figyeli az Android előtér-állapotát és kezeli a fagyasztást / ébresztést."""

    def __init__(
        self,
        get_sleep_minutes,
        on_state_change=None,
        active_window_fn=None,
        container_state_fn=None,
        is_playing_fn=None,
        playback_state_fn=None,
        freeze_fn=None,
        unfreeze_fn=None,
        now_fn=None,
        activity_age_fn=None,
        wake_heal_fn=None,
        net_check_fn=None,
        net_check_interval_s=NET_CHECK_INTERVAL_S,
        crash_check_interval_s=CRASH_CHECK_INTERVAL_S,
        host_route_fn=None,
        switcher_open_fn=None,
        restart_session_fn=None,
        net_restart_attempted_fn=None,
        mark_net_restart_fn=None,
        sleep_fn=None,
        netd_confirm_count=NETD_CONFIRM_COUNT,
        netd_confirm_gap_s=NETD_CONFIRM_GAP_S,
        playback_unknown_limit=PLAYBACK_UNKNOWN_LIMIT,
    ):
        self._get_sleep_minutes = get_sleep_minutes
        self._on_state_change = on_state_change
        self._custom_active_window = active_window_fn is not None
        self._wl_state_lock = threading.Lock()
        self._wl_active_ready = False
        self._wl_active_aid = None
        self._active_window_fn = active_window_fn or self._default_active_window
        self._container_state_fn = container_state_fn or _default_container_state
        self._is_playing_fn = is_playing_fn or pth_android.is_playing
        self._playback_state_fn = playback_state_fn or (
            pth_android.playback_state if is_playing_fn is None else None
        )
        self._freeze_fn = freeze_fn or pth_android.freeze
        self._unfreeze_fn = unfreeze_fn or pth_android.unfreeze
        self._now = now_fn or time.monotonic
        self._activity_age_fn = activity_age_fn or _default_activity_age
        self._wake_heal_fn = wake_heal_fn
        self._net_check_fn = net_check_fn
        self._net_check_interval_s = max(5.0, float(net_check_interval_s))
        self._crash_check_interval_s = max(5.0, float(crash_check_interval_s))
        self._host_route_fn = host_route_fn or _host_default_route_sig
        self._switcher_open_fn = switcher_open_fn or _default_switcher_open
        self._restart_session_fn = restart_session_fn
        self._net_restart_attempted_fn = (
            net_restart_attempted_fn
            if net_restart_attempted_fn is not None
            else pth_android.net_restart_attempted
        )
        self._mark_net_restart_fn = (
            mark_net_restart_fn
            if mark_net_restart_fn is not None
            else pth_android.mark_net_restart_attempted
        )
        self._sleep_fn = sleep_fn
        self._netd_confirm_count = max(1, int(netd_confirm_count))
        self._netd_confirm_gap_s = max(0.0, float(netd_confirm_gap_s))
        self._playback_unknown_limit = max(1, int(playback_unknown_limit))
        self._playback_unknown_count = 0

        self._lock = threading.Lock()
        self._heal_lock = threading.Lock()
        self.last_fg_ts = None
        self._playing_grace_until = 0.0
        self._assumed_frozen = False
        self._last_state = None
        self._last_net_check_ts = None
        self._last_crash_check_ts = None
        self._seen_crashes = set()
        self._last_host_route = None
        self._heal_fail_count = 0
        self._next_heal_allowed_ts = 0.0
        self._host_offline_logged = False
        self._pending_netd_restart = False
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._thread = None
        self._wl_thread = None
        self._wl_pipe_r = None
        self._wl_pipe_w = None

    def _default_active_window(self):
        with self._wl_state_lock:
            if self._wl_active_ready:
                return self._wl_active_aid
        return pth_nav.active_toplevel()[0]

    def _sleep_cancelable(self, seconds):
        if seconds <= 0:
            return
        if self._sleep_fn is not None:
            self._sleep_fn(seconds)
        else:
            self._stop_evt.wait(seconds)

    def _already_restarted_netd(self):
        return bool(self._net_restart_attempted_fn())

    def _confirm_netd_broken(self, check_fn, already_seen=1):
        """Több, egymás utáni azonos netd_broken válasz kell; üres/más válasz megszakítja."""
        rem = max(0, self._netd_confirm_count - int(already_seen))
        for i in range(rem):
            if self._stop_evt.is_set():
                return False
            if already_seen > 0 or i > 0:
                self._sleep_cancelable(self._netd_confirm_gap_s)
            if self._stop_evt.is_set():
                return False
            st = check_fn()
            if st != "netd_broken":
                return False
        return True

    def _can_auto_restart(self):
        """Csak akkor szabad automatikusan újraindítani az Androidot, ha nincs app elöl és biztosan nem szól média."""
        if pth_nav.is_android_app_id(self._active_window_fn()):
            return False
        try:
            if self._switcher_open_fn():
                return False
        except Exception:  # noqa: BLE001
            return False
        if self._container_state_fn() != "RUNNING":
            return False
        if self._playback_state_fn is not None:
            try:
                if self._playback_state_fn() != "idle":
                    return False
            except Exception:  # noqa: BLE001
                return False
        elif self._is_playing_fn():
            return False
        return True

    def _handle_netd_broken(self, source, check_fn, already_seen=1):
        if self._already_restarted_netd():
            self._pending_netd_restart = False
            pth_event_log.log_event("android", "session_restart_skip", "android_sleep",
                                    reason="already_attempted", source=source)
            return "skipped"
        if not self._confirm_netd_broken(check_fn, already_seen=already_seen):
            if already_seen == 0:
                self._pending_netd_restart = False
            pth_event_log.log_event("net", "android_netd_unconfirmed", "android_sleep", source=source)
            return "unconfirmed"
        if not self._can_auto_restart():
            self._pending_netd_restart = True
            pth_event_log.log_event("android", "session_restart_deferred", "android_sleep",
                                    reason="busy", source=source)
            return "deferred"
        self._pending_netd_restart = False
        self._mark_net_restart_fn()
        pth_event_log.log_event("android", "session_restart", "android_sleep",
                                reason="netd_broken", source=source)
        if self._restart_session_fn is not None:
            self._restart_session_fn()
        elif self._wake_heal_fn is None:
            pth_android.stop_session(clear_net_flag=False)
            pth_android.start_session_and_wait()
        return "restarted"

    def _maybe_run_deferred_netd_restart(self):
        if not self._pending_netd_restart:
            return
        if self._already_restarted_netd():
            self._pending_netd_restart = False
            return
        if not self._can_auto_restart():
            return
        if not self._heal_lock.acquire(blocking=False):
            return
        check_fn = self._net_check_fn or pth_android.check_network

        def work():
            try:
                self._handle_netd_broken("deferred", check_fn, already_seen=0)
            except Exception as e:  # noqa: BLE001
                pth_event_log.log_event("net", "net_check_err", "android_sleep", ok=False, err=str(e))
            finally:
                self._heal_lock.release()

        threading.Thread(target=work, daemon=True).start()

    def _maybe_check_network(self, now):
        """Menet közbeni Android internet-figyelés (csak RUNNING konténernél, soha nem ébreszt)."""
        if os.environ.get("PTH_TEST") and self._net_check_fn is None:
            return
        cur_route = None
        try:
            cur_route = self._host_route_fn()
        except Exception:
            cur_route = None
        if cur_route is not None and not cur_route:
            # A Pi-nek sincs alapértelmezett útvonala / internete: ne indítsuk újra az Android hálózatát.
            self._last_host_route = cur_route
            if not self._host_offline_logged:
                self._host_offline_logged = True
                pth_android._log_net_heal("host hálózat nem érhető el – Android hálózatjavítás szüneteltetve")
                pth_event_log.log_event("net", "android_net_host_offline", "android_sleep")
            return
        if cur_route:
            self._host_offline_logged = False
        route_changed = (
            self._last_host_route is not None
            and cur_route is not None
            and cur_route != self._last_host_route
            and bool(cur_route)  # csak ha már visszajött a host kapcsolat
        )
        if route_changed:
            self._heal_fail_count = 0
            self._next_heal_allowed_ts = 0.0
            pth_event_log.log_event("net", "route_change", "android_sleep", routes=len(cur_route or ()))
        if cur_route is not None:
            self._last_host_route = cur_route
        due = (
            self._last_net_check_ts is None
            or (now - self._last_net_check_ts) >= self._net_check_interval_s
        )
        if not route_changed and (not due or now < self._next_heal_allowed_ts):
            return
        self._last_net_check_ts = now
        if not self._heal_lock.acquire(blocking=False):
            return
        check_fn = self._net_check_fn or pth_android.check_network
        heal_fn = self._wake_heal_fn or pth_android.heal_network

        def work():
            try:
                st = check_fn()
                if st in ("ok", "frozen", "stopped", "booting"):
                    if st == "ok":
                        self._heal_fail_count = 0
                        self._next_heal_allowed_ts = 0.0
                        self._pending_netd_restart = False
                    return
                if not st or st == "query_failed":
                    self._heal_fail_count += 1
                    wait_s = HEAL_BACKOFF_S[min(self._heal_fail_count - 1, len(HEAL_BACKOFF_S) - 1)]
                    self._next_heal_allowed_ts = self._now() + wait_s
                    return
                if st == "netd_broken":
                    self._heal_fail_count = 0
                    self._next_heal_allowed_ts = 0.0
                    self._handle_netd_broken("net_check", check_fn, already_seen=1)
                    return
                pth_android._log_net_heal(f"menet közbeni figyelő: Android hálózat hibás ({st}), javítás indítása")
                pth_event_log.log_event("net", "android_net_heal", "android_sleep", reason=st)
                res = heal_fn()
                if res in ("frozen", "stopped", "booting"):
                    pth_event_log.log_event("net", "android_net_heal_skip", "android_sleep", result=res)
                    return
                pth_event_log.log_event("net", "android_net_heal_done", "android_sleep", result=res)
                if res in ("ok", "healed", "healed_host", "healed_dns"):
                    self._heal_fail_count = 0
                    self._next_heal_allowed_ts = 0.0
                    self._pending_netd_restart = False
                elif res == "netd_broken":
                    self._heal_fail_count = 0
                    self._next_heal_allowed_ts = 0.0
                    self._handle_netd_broken("net_heal", check_fn, already_seen=1)
                else:
                    self._heal_fail_count += 1
                    wait_s = HEAL_BACKOFF_S[min(self._heal_fail_count - 1, len(HEAL_BACKOFF_S) - 1)]
                    self._next_heal_allowed_ts = self._now() + wait_s
            except Exception as e:  # noqa: BLE001
                pth_event_log.log_event("net", "net_check_err", "android_sleep", ok=False, err=str(e))
            finally:
                self._heal_lock.release()

        threading.Thread(target=work, daemon=True).start()

    def _spawn_wake_heal(self):
        if os.environ.get("PTH_TEST") and self._wake_heal_fn is None:
            return
        fn = self._wake_heal_fn or pth_android.heal_network
        check_fn = self._net_check_fn or pth_android.check_network
        if not self._heal_lock.acquire(blocking=False):
            return

        def work():
            try:
                res = fn()
                if res == "netd_broken":
                    self._handle_netd_broken("wake_heal", check_fn, already_seen=1)
                if self._wake_heal_fn is None:
                    pth_android.sync_night_mode()
                    pth_android.sync_media_volume()
            except Exception as e:  # noqa: BLE001
                pth_event_log.log_event("net", "wake_heal_err", "android_sleep", ok=False, err=str(e))
            finally:
                self._heal_lock.release()

        threading.Thread(target=work, daemon=True).start()

    def _maybe_check_crashes(self, now):
        """Periodikus FATAL/ANR figyelés csak RUNNING konténernél (soha nem ébreszt)."""
        if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
            return
        if self._last_crash_check_ts is not None and (now - self._last_crash_check_ts) < self._crash_check_interval_s:
            return
        self._last_crash_check_ts = now

        def work():
            try:
                r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                    ["sudo", "-n", ROOT_HELPER, "waydroid-crashes"],
                    capture_output=True, text=True, timeout=6.0,
                    env=dict(os.environ, LC_ALL="C", LANG="C"),
                )
                if r.returncode != 0 or not r.stdout:
                    return
                for ln in r.stdout.splitlines():
                    s = ln.strip()
                    if not s:
                        continue
                    sig = s[:120]
                    if sig in self._seen_crashes:
                        continue
                    self._seen_crashes.add(sig)
                    if len(self._seen_crashes) > 200:
                        self._seen_crashes.clear()
                    ev = "anr" if "ANR in " in s else "crash"
                    pth_event_log.log_event("android", ev, "logcat", msg=pth_event_log.sanitize_log_text(s[:220]))
            except Exception as e:
                pth_event_log.log_event("android", "crash_check_err", "android_sleep", ok=False, err=str(e))

        threading.Thread(target=work, daemon=True).start()

    def _notify(self, state_str):
        if self._on_state_change:
            try:
                self._on_state_change(state_str)
            except Exception as e:
                pth_event_log.log_event("android", "sleep_notify_err", "android_sleep", ok=False, err=str(e))

    def reset_activity(self):
        with self._lock:
            self.last_fg_ts = self._now()
            self._playing_grace_until = 0.0
            self._playback_unknown_count = 0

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
                self._playback_unknown_count = 0
                if self._assumed_frozen or self._container_state_fn() == "FROZEN":
                    if self._unfreeze_fn():
                        self._assumed_frozen = False
                        self._last_state = "RUNNING"
                        pth_event_log.log_event("android", "state", "android_sleep", state="RUNNING", prev="FROZEN", reason="fg_unfreeze")
                        self._notify("running")
                        self._spawn_wake_heal()
                        return "unfrozen"
                self._maybe_check_network(now)
                self._maybe_check_crashes(now)
                return "active_fg"

            st = self._container_state_fn()
            prev = self._last_state
            self._last_state = st
            if prev is not None and st != prev:
                pth_event_log.log_event("android", "state", "android_sleep", state=st, prev=prev)
            if st == "STOPPED":
                self._assumed_frozen = False
                self._pending_netd_restart = False
                self._playback_unknown_count = 0
                self.last_fg_ts = now
                return "stopped"
            if st == "FROZEN":
                self._assumed_frozen = True
                self._playback_unknown_count = 0
                return "frozen"
            if st != "RUNNING":
                return "unknown"

            # FROZEN / STOPPED → RUNNING váltás (ébresztés vagy indítás, akár másik
            # folyamatból): egy teljes inaktivitási ciklusig nem fagyasztható vissza.
            if self._assumed_frozen or prev in ("FROZEN", "STOPPED"):
                self.last_fg_ts = now
                self._playing_grace_until = 0.0
            self._assumed_frozen = False
            self._note_external_activity(now)
            self._maybe_run_deferred_netd_restart()
            self._maybe_check_network(now)
            self._maybe_check_crashes(now)
            if mins <= 0:
                return "disabled"

            # Nyitott Appváltó fölött futó Android appot nem szabad lefagyasztani.
            try:
                if self._switcher_open_fn():
                    self.last_fg_ts = now
                    return "switcher_open"
            except Exception:  # noqa: BLE001
                pass

            if self.last_fg_ts is None:
                self.last_fg_ts = now
                return "idle_waiting"

            if (now - self.last_fg_ts) < mins * 60:
                return "idle_waiting"

            if now < self._playing_grace_until:
                return "playing_grace"

            if self._playback_state_fn is not None:
                try:
                    pb = self._playback_state_fn()
                except Exception:  # noqa: BLE001
                    pb = "unknown"
                if pb == "playing":
                    self._playback_unknown_count = 0
                    self._playing_grace_until = now + PLAYING_GRACE_S
                    return "playing"
                if pb == "idle":
                    self._playback_unknown_count = 0
                else:
                    self._playback_unknown_count += 1
                    if self._playback_unknown_count < self._playback_unknown_limit:
                        self._playing_grace_until = now + PLAYING_GRACE_S
                        return "playing_unknown"
                    self._playback_unknown_count = 0
            elif self._is_playing_fn():
                self._playing_grace_until = now + PLAYING_GRACE_S
                return "playing"

            # Nyitott Appváltó fölött futó Android appot nem szabad lefagyasztani.
            try:
                if self._switcher_open_fn():
                    self.last_fg_ts = now
                    return "switcher_open"
            except Exception:  # noqa: BLE001
                pass

            # A lejátszás-ellenőrzés alatt előkerülhetett egy induló app ablaka vagy friss
            # ébresztés: közvetlenül fagyasztás előtt még egyszer megnézzük.
            if pth_nav.is_android_app_id(self._active_window_fn()):
                self.last_fg_ts = self._now()
                return "active_fg"
            self._note_external_activity(self._now())
            if (self._now() - self.last_fg_ts) < mins * 60:
                return "idle_waiting"

            if self._freeze_fn():
                self._assumed_frozen = True
                self._last_state = "FROZEN"
                pth_event_log.log_event("android", "state", "android_sleep", state="FROZEN", prev="RUNNING", reason="idle_freeze")
                self._notify("frozen")
                return "frozen_now"
            return "freeze_failed"
        finally:
            self._lock.release()

    def _note_external_activity(self, now):
        """A root ébresztési jelzője (más folyamat appindítása / ébresztése) is aktivitás."""
        try:
            age = self._activity_age_fn()
        except Exception:  # noqa: BLE001
            age = None
        if age is None:
            return
        ts = now - float(age)
        if self.last_fg_ts is None or ts > self.last_fg_ts:
            self.last_fg_ts = ts

    def wake_if_needed(self):
        """Azonnali ellenőrzés háttérszálon, ha a Launcher elvesztette a fókuszt (pl. Android
        ablak került elöl). Nem csak a feltételezett állapotra hagyatkozik: a lépés a valódi
        konténerállapotot kérdezi le, így a kívülről lefagyasztott Android is felébred."""
        self._wake_evt.set()

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        if os.environ.get("PTH_TEST") or not pth_android.is_installed():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        if not self._custom_active_window and os.environ.get("WAYLAND_DISPLAY"):
            try:
                self._wl_pipe_r, self._wl_pipe_w = os.pipe()
                self._wl_thread = threading.Thread(target=self._wl_watch_loop, daemon=True)
                self._wl_thread.start()
            except OSError:
                self._close_wl_pipe()

    def _close_wl_pipe(self):
        for attr in ("_wl_pipe_r", "_wl_pipe_w"):
            fd = getattr(self, attr, None)
            setattr(self, attr, None)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _wl_watch_loop(self):
        """0% CPU-s Wayland toplevel-figyelő: Android ablak aktiválásakor azonnal ébreszt."""
        while not self._stop_evt.is_set():
            pipe_r = self._wl_pipe_r
            if pipe_r is None:
                break
            cli = pth_toplevels.WaylandToplevelClient()
            try:
                cli.connect(timeout=2.0)
            except OSError:
                self._stop_evt.wait(5.0)
                continue
            try:
                self._sync_wl_active_snapshot(cli.snapshot(), wake=False)
                while not self._stop_evt.is_set() and not cli.finished:
                    if cli.sock is None or self._wl_pipe_r is None:
                        break
                    try:
                        r, _, _ = select.select([cli.sock.fileno(), pipe_r], [], [], 30.0)
                    except (OSError, ValueError):
                        break
                    if pipe_r in r or self._stop_evt.is_set():
                        break
                    if cli.sock.fileno() in r:
                        try:
                            cli.pump_nonblocking()
                        except OSError:
                            break
                        self._sync_wl_active_snapshot(cli.snapshot(), wake=True)
            finally:
                with self._wl_state_lock:
                    self._wl_active_ready = False
                    self._wl_active_aid = None
                try:
                    cli.close_conn()
                except Exception:  # noqa: S110  # kapcsolat-lezárási takarítás a figyelőszál végén
                    pass
            if not self._stop_evt.is_set():
                self._stop_evt.wait(2.0)

    def _sync_wl_active_snapshot(self, wins, wake=True):
        w = pth_toplevels.active_window(wins)
        aid = w.get("app_id") if w else None
        with self._wl_state_lock:
            self._wl_active_aid = aid
            self._wl_active_ready = True
        if wake and w and pth_nav.is_android_app_id(aid):
            self.wake_if_needed()

    def stop(self, timeout=1.0):
        self._stop_evt.set()
        self._wake_evt.set()
        pipe_w = self._wl_pipe_w
        if pipe_w is not None:
            try:
                os.write(pipe_w, b"x")
            except OSError:
                pass
        half = max(0.1, float(timeout) / 2.0)
        if self._thread is not None:
            self._thread.join(timeout=half)
        if self._wl_thread is not None:
            self._wl_thread.join(timeout=half)
        self._close_wl_pipe()

    def _run_loop(self):
        while not self._stop_evt.is_set():
            try:
                self.step()
            except Exception as e:
                pth_event_log.log_event("android", "sleep_loop_err", "android_sleep", ok=False, err=str(e))
            wait_s = FROZEN_POLL_S if self._assumed_frozen else IDLE_POLL_S
            self._wake_evt.wait(wait_s)
            self._wake_evt.clear()
