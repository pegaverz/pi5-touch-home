#!/usr/bin/env python3
"""Pi5 Touch Home – az elakadt Android videólejátszás gyógyítása.

Ha az Android videó- és hangfolyamata beragad, a YouTube csak tölt: a dekóder ürítése időtúllépéssel
elbukik (`Codec reported err … TIMED_OUT … FLUSHING`), utána egyetlen videó sem indul el, és az app
újranyitása sem segít. A 28. körben megtalált okot (65535 fölötti folyamatszám a 32 bites
médiafolyamatokban) a root segéd `android_pid_limit` függvénye előzi meg; ez a modul a maradék eset.

A bajt a waydroid_input.py démonja veszi észre (csak elöl lévő Android-app mellett fut): a dekóder
hibasorából, vagy abból, hogy a lejátszó hosszan ugyanott áll és tölt. A fullscreen_watch.py adja ide.
A gyógyítás a legkisebb beavatkozással kezd:
  1. megerősítés: a lejátszó tényleg tölt-e (a jól működő lejátszáshoz nem nyúl), és ha nincs
     hibasor, nem a hálózat lassú-e (jön-e még adat, van-e internet);
  2. az Android médiafolyamatainak újraindítása, az app új dekódert és hangkimenetet kap;
  3. ha ettől sem indul el, a YouTube bezárása és újranyitása;
  4. ha ez sem elég, kérdés a gazdának az Android újraindításáról.
"""
import os
import subprocess
import threading
import time

import android as pth_android
import event_log as pth_event_log
from waydroid_input import MEDIA_BUFFERING as BUFFERING
from waydroid_input import MEDIA_PLAYING as PLAYING
from waydroid_input import parse_media_state

ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
YOUTUBE = "com.google.android.youtube"
NET_TX = "/sys/class/net/waydroid0/statistics/tx_bytes"
POLL_S = 1.0
CONFIRM_SAMPLES = 3            # ennyi egymás utáni „tölt” kell az elakadáshoz
CONFIRM_MAX_S = 8.0
RESTART_WAIT_S = 12.0
REOPEN_WAIT_S = 20.0
QUIET_BPS = 20_000             # e fölött még jön a videó adata: lassú hálózat, nem elakadás
BUDGET_WINDOW_S = 300.0
BUDGET_MAX = 2


def parse_codec_line(line):
    """A démon „codec=timeout|stall pkg=…” sora → (fajta, csomagnév); más sornál None."""
    raw = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
    parts = raw.split()
    if not parts or parts[0] not in ("codec=timeout", "codec=stall"):
        return None
    return parts[0][6:], next((p[4:] for p in parts[1:] if p.startswith("pkg=")), "")


class Budget:
    """BUDGET_WINDOW_S alatt legfeljebb BUDGET_MAX gyógyítás."""

    def __init__(self, limit=BUDGET_MAX, window_s=BUDGET_WINDOW_S):
        self.limit, self.window_s, self.used = limit, window_s, []

    def take(self, now):
        self.used = [t for t in self.used if now - t < self.window_s]
        if len(self.used) >= self.limit:
            return False
        self.used.append(now)
        return True


def _root(*args, timeout=20):
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, a csomagnevet a root segéd ellenőrzi
            ["sudo", "-n", ROOT_HELPER, *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False, ""


def media_state():
    ok, out = _root("waydroid-media-state", timeout=8)
    return parse_media_state(out) if ok else {}


def net_bytes():
    """Az Androidba eddig érkezett bájtok (a híd felől nézve küldött); None, ha nem olvasható."""
    try:
        with open(NET_TX, encoding="ascii") as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


def net_ok():
    ok, out = _root("waydroid-net-check", timeout=15)
    return ok and out.strip().startswith("ok")


def restart_media():
    return _root("waydroid-media-restart")[0]


def reopen_app(pkg):
    """Bezárás és újranyitás. A YouTube ilyenkor a főoldalán nyílik; a félbehagyott videó a jobb alsó
    sarokban folytatható (a videó azonosítóját az Android nem adja ki)."""
    mode, w, h = pth_android.app_window_geometry(pkg)
    _root("android-window", "close-only", pkg, timeout=30)
    return _root("android-window", "launch-keep", pkg, mode, str(w), str(h), timeout=30)[0]


def ask_restart():
    """A launcher kérdése: újrainduljon-e az Android. Magától soha nem indul újra."""
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            ["busctl", "--user", "call", "io.pi5touchhome.Launcher", "/io/pi5touchhome/Launcher",
             "org.gtk.Actions", "Activate", "sava{sv}", "ask-android-restart", "0", "0"],
            capture_output=True, text=True, timeout=3)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Healer:
    """Egyszerre egy gyógyítás, saját szálon; `front_fn()` az elöl lévő Android-app csomagja."""

    def __init__(self, front_fn, state_fn=media_state, restart_fn=restart_media, reopen_fn=reopen_app,
                 ask_fn=ask_restart, bytes_fn=net_bytes, net_fn=net_ok, log_fn=None,
                 clock=time.monotonic, sleep=time.sleep):
        self.front_fn, self.state_fn = front_fn, state_fn
        self.restart_fn, self.reopen_fn, self.ask_fn = restart_fn, reopen_fn, ask_fn
        self.log_fn = log_fn or (lambda ev, **kv: pth_event_log.log_event(
            "android", ev, "codec_heal", immediate=True, **kv))
        self.bytes_fn, self.net_fn = bytes_fn, net_fn
        self.clock, self.sleep = clock, sleep
        self.budget = Budget()
        self.asks = Budget(limit=1)
        self._busy = threading.Lock()

    def on_event(self, kind, pkg):
        """A démon jelzése; igaz, ha elindult a vizsgálata."""
        if not pkg or not self._busy.acquire(blocking=False):
            return False

        def work():
            try:
                self.run(pkg, kind)
            except Exception as e:
                self.log_fn("codec_heal_err", ok=False, pkg=pkg, err=str(e))
            finally:
                self._busy.release()
        threading.Thread(target=work, daemon=True).start()
        return True

    def _is_front(self, pkg):
        return self.front_fn() == pkg

    def is_stuck(self, pkg, kind="timeout"):
        """Csak akkor elakadás, ha az elöl lévő app végig tölt, és más app nem szól. Hibasor nélkül
        ("stall") az is kell, hogy már ne jöjjön adat, de legyen internet."""
        end = self.clock() + CONFIRM_MAX_S
        run, t0, b0 = 0, 0.0, None
        while self.clock() < end:
            if not self._is_front(pkg):
                return False
            st = self.state_fn()
            if any(v[0] == PLAYING for v in st.values()):
                return False
            run = run + 1 if st.get(pkg, (0, 0))[0] == BUFFERING else 0
            if run == 1:
                t0, b0 = self.clock(), self.bytes_fn()
            if run >= CONFIRM_SAMPLES:
                return kind != "stall" or (self._net_quiet(t0, b0) and self.net_fn())
            self.sleep(POLL_S)
        return False

    def _net_quiet(self, t0, b0):
        b1, dt = self.bytes_fn(), self.clock() - t0
        return b0 is not None and b1 is not None and dt > 0 and (b1 - b0) / dt < QUIET_BPS

    def _wait_playing(self, pkg, timeout_s):
        end = self.clock() + timeout_s
        while self.clock() < end:
            self.sleep(POLL_S)
            if self.state_fn().get(pkg, (0, 0))[0] == PLAYING:
                return True
        return False

    def run(self, pkg, kind="timeout"):
        """Visszaad: "ok" | "healed_media" | "healed_reopen" | "left" | "budget" | "failed"."""
        if not self.is_stuck(pkg, kind):
            self.log_fn("codec_ok", pkg=pkg, kind=kind)
            return "ok"
        t0 = self.clock()
        if not self.budget.take(t0):
            self.log_fn("codec_heal_skip", pkg=pkg, reason="budget")
            self._ask(pkg)
            return "budget"
        done = self.restart_fn()
        self.log_fn("codec_heal", step="media", kind=kind, pkg=pkg, ok=bool(done))
        if done and self._wait_playing(pkg, RESTART_WAIT_S):
            return self._healed("healed_media", pkg, t0)
        # A gazda közben elmehetett vagy szüneteltethette: ilyenkor nem nyitjuk újra az appot
        if not self._is_front(pkg) or self.state_fn().get(pkg, (0, 0))[0] not in (0, BUFFERING, 7):
            self.log_fn("codec_heal_end", pkg=pkg, result="left")
            return "left"
        if pkg == YOUTUBE:
            done = self.reopen_fn(pkg)
            self.log_fn("codec_heal", step="reopen", pkg=pkg, ok=bool(done))
            if done and self._wait_playing(pkg, REOPEN_WAIT_S):
                return self._healed("healed_reopen", pkg, t0)
            if done and self.state_fn().get(pkg, (0, 0))[0] != BUFFERING:
                # Újranyílt, de a videó nem indult magától: a dekóder már új, nincs mit kérdezni
                return self._healed("healed_reopen", pkg, t0)
        self.log_fn("codec_heal_end", pkg=pkg, result="failed", ok=False)
        self._ask(pkg)
        return "failed"

    def _healed(self, result, pkg, t0):
        self.log_fn("codec_heal_end", pkg=pkg, result=result, s=round(self.clock() - t0, 1))
        return result

    def _ask(self, pkg):
        if self._is_front(pkg) and self.asks.take(self.clock()):
            self.ask_fn()
