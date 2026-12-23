#!/usr/bin/env python3
"""Pi5 Touch Home – az elakadt Android videólejátszás gyógyítása.

Ha az Android videó- és hangfolyamata beragad, a YouTube csak tölt: a dekóder ürítése időtúllépéssel
elbukik (`Codec reported err … TIMED_OUT … FLUSHING`), utána egyetlen videó sem indul el, és az app
újranyitása sem segít. A 28. körben megtalált okot (65535 fölötti folyamatszám a 32 bites
médiafolyamatokban) a root segéd `android_pid_limit` függvénye előzi meg; ez a modul a maradék eset.

A hibasort a waydroid_input.py démonja veszi észre (csak elöl lévő Android-app mellett fut), és a
fullscreen_watch.py adja ide. A gyógyítás a legkisebb beavatkozással kezd:
  1. megerősítés: a lejátszó tényleg tölt-e (a jól működő lejátszáshoz nem nyúl);
  2. az Android médiafolyamatainak újraindítása, az app új dekódert és hangkimenetet kap;
  3. ha ettől sem indul el, a YouTube bezárása és újranyitása ugyanott;
  4. ha ez sem elég, kérdés a gazdának az Android újraindításáról.
Az első hiba után a következő videók már hibasor nélkül töltenek. Ha a gazda az első hibánál
elment vagy megállította a videót, az app „gyanús” marad, és a visszatérésekor újra megnézzük.
"""
import os
import subprocess
import threading
import time

import event_log as pth_event_log

ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
YOUTUBE = "com.google.android.youtube"
PLAYING, BUFFERING = 3, 6      # android.media.session.PlaybackState
POLL_S = 1.0
CONFIRM_SAMPLES = 3            # ennyi egymás utáni „tölt” kell az elakadáshoz
CONFIRM_MAX_S = 8.0
RESTART_WAIT_S = 12.0
REOPEN_WAIT_S = 20.0
SUSPECT_WATCH_S = 90.0         # visszatéréskor ennyi ideig várjuk, hogy videót indít-e
SUSPECT_SAMPLES = 10           # hibasor nélkül hosszabb töltés kell az elakadáshoz
BUDGET_WINDOW_S = 300.0
BUDGET_MAX = 2


def parse_codec_line(line):
    """A démon „codec=timeout pkg=…” sorából a csomagnév; más sornál None."""
    raw = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
    parts = raw.split()
    if not parts or parts[0] != "codec=timeout":
        return None
    return next((p[4:] for p in parts[1:] if p.startswith("pkg=")), "")


def parse_media_state(text):
    """A root segéd „csomag állapot pozíció” sorai → {csomag: (állapot, pozíció)}.
    Több munkamenetnél a szóló az erősebb."""
    out = {}
    for ln in str(text or "").splitlines():
        p = ln.split()
        try:
            pkg, val = p[0], (int(p[1]), int(p[2]))
        except (IndexError, ValueError):
            continue
        if pkg not in out or val[0] == PLAYING:
            out[pkg] = val
    return out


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


def restart_media():
    return _root("waydroid-media-restart")[0]


def reopen_app(pkg):
    return _root("android-window", "reopen", pkg, timeout=30)[0]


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
                 ask_fn=ask_restart, log_fn=None, clock=time.monotonic, sleep=time.sleep):
        self.front_fn, self.state_fn = front_fn, state_fn
        self.restart_fn, self.reopen_fn, self.ask_fn = restart_fn, reopen_fn, ask_fn
        self.log_fn = log_fn or (lambda ev, **kv: pth_event_log.log_event(
            "android", ev, "codec_heal", immediate=True, **kv))
        self.clock, self.sleep = clock, sleep
        self.budget = Budget()
        self.asks = Budget(limit=1)
        self.suspects = set()
        self._busy = threading.Lock()

    def on_front(self, pkg):
        """Az app elöl van (figyelés indul): ha korábban hibázott, újra megnézzük."""
        return pkg in self.suspects and self._start(pkg, SUSPECT_SAMPLES, SUSPECT_WATCH_S)

    def on_error(self, pkg):
        """Dekóderhiba érkezett; igaz, ha elindult a vizsgálata."""
        return self._start(pkg, CONFIRM_SAMPLES, CONFIRM_MAX_S)

    def _start(self, pkg, samples, max_s):
        if not pkg or not self._busy.acquire(blocking=False):
            return False

        def work():
            try:
                self.run(pkg, samples, max_s)
            except Exception as e:
                self.log_fn("codec_heal_err", ok=False, pkg=pkg, err=str(e))
            finally:
                self._busy.release()
        threading.Thread(target=work, daemon=True).start()
        return True

    def _is_front(self, pkg):
        return self.front_fn() == pkg

    def is_stuck(self, pkg, samples=CONFIRM_SAMPLES, max_s=CONFIRM_MAX_S):
        """Csak akkor elakadás, ha az elöl lévő app végig tölt, és más app nem szól."""
        end = self.clock() + max_s
        run = 0
        while self.clock() < end:
            if not self._is_front(pkg):
                return False
            st = self.state_fn()
            if any(v[0] == PLAYING for v in st.values()):
                self.suspects.discard(pkg)
                return False
            run = run + 1 if st.get(pkg, (0, 0))[0] == BUFFERING else 0
            if run >= samples:
                return True
            self.sleep(POLL_S)
        return False

    def _wait_playing(self, pkg, timeout_s):
        end = self.clock() + timeout_s
        while self.clock() < end:
            self.sleep(POLL_S)
            if self.state_fn().get(pkg, (0, 0))[0] == PLAYING:
                return True
        return False

    def run(self, pkg, samples=CONFIRM_SAMPLES, max_s=CONFIRM_MAX_S):
        """Visszaad: "ok" | "healed_media" | "healed_reopen" | "left" | "budget" | "failed"."""
        self.suspects.add(pkg)
        if not self.is_stuck(pkg, samples, max_s):
            self.log_fn("codec_ok", pkg=pkg, suspect=pkg in self.suspects)
            return "ok"
        t0 = self.clock()
        if not self.budget.take(t0):
            self.log_fn("codec_heal_skip", pkg=pkg, reason="budget")
            self._ask(pkg)
            return "budget"
        done = self.restart_fn()
        self.log_fn("codec_heal", step="media", pkg=pkg, ok=bool(done))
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
        self.suspects.discard(pkg)
        self.log_fn("codec_heal_end", pkg=pkg, result=result, s=round(self.clock() - t0, 1))
        return result

    def _ask(self, pkg):
        if self._is_front(pkg) and self.asks.take(self.clock()):
            self.ask_fn()
