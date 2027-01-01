#!/usr/bin/env python3
"""Pi5 Touch Home – az Android saját felső és alsó sávja a gazda teljes képernyőjén.

Ablakban az Android sávjai a mi fejlécünk és alsó sávunk alatt foglalják a helyet. A fejléc ⛶ gombjával kért teljes
képernyőn eltűnnek, és az app a helyüket is kitölti; az Android kijelzőjének mérete közben nem változik.

Két külön állapot, nem keverhető:
- a gazda kérése (`manual` a fullscreen.json-ban): csak ekkor rejtünk el, és csak az elöl lévő appnál;
- az app saját teljes képernyője (`android_fs`, pl. YouTube-videó): a sávokat ilyenkor az app rejti el, mi nem nyúlunk hozzá.

A gyors utat a felület átmenete hívja (`apply`). A `Keeper` a figyelő folyamatában minden más után rendet tesz: lerakás,
bezárás, appváltás, összeomlás, Android-újraindítás vagy alvás után is az legyen, ami a képernyőhöz illik.
"""
import os
import subprocess
import threading
import time

import android as pth_android
import event_log as pth_event_log
import toplevels as pth_toplevels

ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
APPLY_TIMEOUT_S = 6.0
SETTLE_S = 0.6       # a figyelő ennyi ideig változatlan igényt hajt végre: a gyors be-ki váltás a felületé
RETRY_S = 2.0

# Mikor kész az app az új elrendezéssel: az élő képe ott mutatja-e ugyanazt, ahol a rögzített kép áll
REDRAW_MAX_S = 1.1       # legfeljebb ennyit takarunk utána (pl. folyamatosan mozgó kép)
REDRAW_STEP_S = 0.03
REDRAW_DONE = 0.8        # a megkülönböztető pontok ekkora része a helyén: kész, ha
REDRAW_STAY_S = 0.25     # ennyi ideig úgy is marad (a YouTube a helyére ugrás után még kiüríti és újraépíti a listáját)
REDRAW_PART = 0.35       # ennyi REDRAW_HOLD_S ideig: a többi videó vagy animáció
REDRAW_HOLD_S = 0.3
REDRAW_SAME_S = 0.45     # ennyi ideig a régi helyén maradt: ez az app nem rendeződik át
REDRAW_BLIND_S = 0.25    # ha nincs kép az ablakról
PIXEL_TOL = 28


def window_package(win):
    """Az Android-ablak csomagja az azonosítójából (`waydroid.<csomag>`), vagy ""."""
    aid = str((win or {}).get("app_id") or "")
    pkg = aid.split(".", 1)[1] if aid.lower().startswith("waydroid.") else ""
    return pkg if pth_android.valid_package(pkg) else ""


def app_package(win, st):
    """Az ablakban látszó app. Az élő csomagnév az erősebb: ugyanabban az ablakban másik app is előtérbe kerülhet
    (pl. a YouTube-ból megnyitott Chrome)."""
    live = str(st.get("pkg") or "")
    return live if pth_android.valid_package(live) else window_package(win)


def wanted(win, st):
    """Melyik app teljes képernyőjéhez legyenek elrejtve az Android sávjai; "" = sehol.

    `win`: az elöl lévő ablak, `st`: a fullscreen_watch állapota."""
    if not win or win.get("minimized") or not win.get("fullscreen") or not st.get("manual"):
        return ""
    if not pth_toplevels.is_android_app_id(win.get("app_id")):
        return ""
    return app_package(win, st)


def reflows_on_exit(st):
    """Kilépéskor átrendeződik-e az app: csak ha a sávokat mi rejtettük el, és nem az app is a sajátját."""
    return bool(st.get("manual")) and st.get("android_fs") is not True


def redraw_share(shot, top0, frame, top, other, rows):
    """Az élő app hol tart: (az új helyén, a régi helyén lévő pontok aránya), vagy None, ha nem dönthető el (sima kép).

    `shot`: az ablak rögzített képe, benne a tartalom `top0`-nál kezdődik; `frame`: az élő képe, ahol a tartalomnak
    `top`-nál kell kezdődnie, a váltás előtt `other`-nél volt (mindkettő `toplevels.toplevel_pixels`).
    Csak azok a pontok számítanak, amelyeken a két helyzet különbözik."""
    rgb, sw, sh, sstride, (si, sj, sk) = shot
    raw, fw, fh, stride, (ri, gi, bi) = frame
    hit = was = n = 0
    for iy in range(36):
        k = int(rows * (iy + 0.5) / 36)
        k2 = k + top - other            # ugyanez a képpont a régi elrendezésben a tartalomnak ez a sora volt
        if k2 < 0 or top0 + max(k, k2) >= sh or top + k >= fh:
            continue
        for ix in range(64):
            x = int(sw * (ix + 0.5) / 64)
            if x >= fw:
                continue
            a = (top0 + k) * sstride + x * 4
            b = (top0 + k2) * sstride + x * 4
            new, old = (rgb[a + si], rgb[a + sj], rgb[a + sk]), (rgb[b + si], rgb[b + sj], rgb[b + sk])
            if max(abs(new[0] - old[0]), abs(new[1] - old[1]), abs(new[2] - old[2])) <= 2 * PIXEL_TOL:
                continue
            n += 1
            c = (top + k) * stride + x * 4
            px = raw[c + ri], raw[c + gi], raw[c + bi]
            if max(abs(px[i] - new[i]) for i in (0, 1, 2)) <= PIXEL_TOL:
                hit += 1
            elif max(abs(px[i] - old[i]) for i in (0, 1, 2)) <= PIXEL_TOL:
                was += 1
    return (hit / n, was / n) if n >= 24 else None


def wait_redraw(grab, shot, top0, top, other, clock=time.monotonic, sleep=time.sleep):
    """Megvárja, amíg az app az új elrendezését rajzolja. Visszaad: (ok, ms); az ok csak a naplóé.

    `grab()`: az ablak élő képe vagy None."""
    t0 = clock()
    done = part = same = None
    last = None
    while True:
        now = clock()
        if now - t0 >= REDRAW_MAX_S:
            return "max", round((now - t0) * 1000)
        frame = grab()
        now = clock()
        why = ""
        if frame is None or not shot:
            why = "blind" if now - t0 >= REDRAW_BLIND_S else ""
        else:
            share = redraw_share(shot, top0, frame, top, other, int((shot[2] - abs(top - other)) * 0.75))
            if share is None:
                # Sima vagy teljesen más kép: két egyforma egymás után
                why = "still" if last is not None and last == frame[0] and now - t0 >= REDRAW_BLIND_S else ""
            else:
                hit, was = share
                done = (done or now) if hit >= REDRAW_DONE else None
                part = (part or now) if hit >= REDRAW_PART else None
                same = (same or now) if was >= REDRAW_DONE else None
                if done is not None:
                    why = "done" if now - done >= REDRAW_STAY_S else ""
                elif part is not None and now - part >= REDRAW_HOLD_S:
                    why = "part"
                elif same is not None and now - same >= REDRAW_SAME_S:
                    why = "same"
            last = frame[0]
        if why:
            return why, round((now - t0) * 1000)
        sleep(REDRAW_STEP_S)


def reflow(pkg, app_id):
    """Az átmenet lépése (`fs_transition` `reflow`): a sávok átállítása, és várakozás az app új képére a takarás alatt."""
    def _run(shot=None, top0=0, top=0, other=0):
        if apply(pkg) != "ok" or shot is None:
            return
        if shot[1:3] != pth_android.fixed_display_size():
            return          # nagyított kimenet: a képpontok nem vethetők össze a fejléc magasságával
        why, ms = wait_redraw(lambda: pth_toplevels.toplevel_pixels(app_id), shot, top0, top, other)
        pth_event_log.log_event("android", "bars_redraw", "android_bars", hide=pkg, why=why, ms=ms)
    return _run


def apply(pkg):
    """Elrejti a `pkg` app sávjait, vagy üres névvel visszaadja mindet. Megvárja, amíg az Android átrendezi.

    Visszaad: "ok" | "late" (nem látszott a változás) | "frozen" (alvó Android) | "err"."""
    if os.environ.get("PTH_TEST"):
        return "ok"
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, ellenőrzött csomagnév
            ["sudo", "-n", ROOT_HELPER, "waydroid-immersive", pkg or "off"],
            capture_output=True, text=True, timeout=APPLY_TIMEOUT_S,
        )
        ans, _, ms = (r.stdout or "").strip().partition(" ")
    except (OSError, subprocess.SubprocessError) as e:
        ans, ms = "err", type(e).__name__
    ans = ans if ans in ("ok", "late", "frozen") else "err"
    pth_event_log.log_event("android", "bars", "android_bars", ok=ans != "err", hide=pkg, res=ans, ms=ms)
    return ans


class Keeper:
    """A figyelő oldala: az igényt háttérszálon hajtja végre, ha SETTLE_S ideje ugyanaz. `due`: mikor kell újra ránézni."""

    def __init__(self, apply_fn=apply):
        self._apply = apply_fn
        self._want = ""
        self._since = 0.0
        self._done = None       # amit az Android biztosan megkapott; None: nem tudni
        self._busy = None
        self.due = None

    def forget(self):
        """Új kapcsolat az Androiddal (ébredés, újraindulás): az eddigi állapot nem számít, az igény azonnal megy."""
        self._done, self._since = None, 0.0

    def feed(self, want, now):
        if want != self._want:
            self._want, self._since = want, now
        if self._busy is not None:
            if self._busy.is_alive():
                self.due = now + 0.1
                return
            self._busy = None
        if self._done == self._want:
            self.due = None
            return
        if now - self._since < SETTLE_S:
            self.due = self._since + SETTLE_S
            return
        target = self._want

        def _work():
            ans = self._apply(target)
            # Alvó Androidnál a következő ébredés (`forget`) után kell újra; hibánál RETRY_S múlva
            self._done = target if ans != "err" else None

        self._since = now + RETRY_S - SETTLE_S
        self.due = now + 0.1
        self._busy = threading.Thread(target=_work, name="android-bars", daemon=True)
        self._busy.start()
