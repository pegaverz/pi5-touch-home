#!/usr/bin/env python3
"""Pi5 Touch Home – a visszaszámláló időzítő ideje (GTK nélkül).

Futás közben a gép indulása óta járó órával mér, így az óra átállítása (indulás után a hálózatról, vagy kézzel) nem
rövidíti és nem nyújtja meg. A vége a valódi idő szerint ebből számolódik, és átállítás után vele együtt változik.

Mentés és folytatás: ugyanabban a rendszerindításban az újraindult felület pontosan ott folytatja. Áramtalanítás után csak a
mentett valódi idő marad, ilyenkor az a mérvadó: ha az óra csak később áll be, a hátralévő idő igazodik hozzá.
"""
import math
import time

GRACE_S = 600        # a leállás alatt lejárt időzítő ennyi ideig szól még utólag, a régebbi csendben eltűnik
STEP_S = 2.0         # ekkora eltérés már átállítás, nem az óra finom igazítása
DEFAULT_S = 300      # amíg egyszer sem indult, ennyi áll a dobokon
MAX_S = 99 * 60 + 59


def length_text(seconds):
    """Egy időtartam szépen: „5 perc”, „4 p 30 mp”, „45 mp”."""
    m, s = divmod(max(0, int(seconds)), 60)
    if not s:
        return f"{m} perc"
    return f"{m} p {s} mp" if m else f"{s} mp"


def clock_text(left):
    """A visszaszámlálás számai: „4:05”; a megkezdett másodperc még látszik."""
    m, s = divmod(max(0, math.ceil(left)), 60)
    return f"{m}:{s:02d}"


def saved_length(v):
    """A legutóbb indított idő a mentésből; hibás vagy hiányzó értéknél az alap."""
    ok = isinstance(v, int) and not isinstance(v, bool) and 0 < v <= MAX_S
    return v if ok else DEFAULT_S


def boot_id():
    """A mostani rendszerindítás azonosítója; üres, ha nem olvasható."""
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return ""


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class Countdown:
    def __init__(self, wall=time.time, mono=time.monotonic, boot=None):
        self._wall, self._mono = wall, mono
        self._boot = boot_id() if boot is None else boot
        self.seconds = 0           # az eredeti hossza a hozzáadott idővel
        self.end = None            # a vége a valódi idő szerint (epoch); None: nem fut
        self._due = 0.0            # a vége az indulás óta járó óra szerint
        self._fixed = False        # előző rendszerindításból való: a valódi vége a biztos, nem a hátralévő idő

    def start(self, seconds):
        self.seconds, self._fixed = seconds, False
        self._due, self.end = self._mono() + seconds, self._wall() + seconds

    def add(self, seconds):
        self.seconds += seconds
        self._due += seconds
        self.end += seconds

    def stop(self):
        self.end = None

    def left(self):
        """Hátralévő másodpercek; lejárva nulla vagy negatív."""
        return self._due - self._mono()

    def forgotten(self):
        return self.left() <= -GRACE_S

    def sync(self):
        """Igaz, ha közben átállították az órát; ekkor a vége (vagy a hátralévő idő) már a mostani óra szerint áll."""
        off = self._wall() + self.left() - self.end
        if abs(off) <= STEP_S:
            return False
        if self._fixed:
            self._due -= off
        else:
            self.end += off
        return True

    def state(self):
        """Ami a folytatáshoz kell, JSON-ba. A `len` (egész perc) a régi forma: egy visszaállított korábbi változat is
        folytatni tudja belőle."""
        out = {"end": round(self.end, 3), "len": math.ceil(self.seconds / 60), "sec": int(self.seconds)}
        if self._boot and not self._fixed:
            out.update(boot=self._boot, due=round(self._due, 3))
        return out

    def restore(self, saved):
        """A mentett időzítő folytatása; hamis, ha a mentés hibás, vagy túl régen lejárt."""
        saved = saved if isinstance(saved, dict) else {}
        end, minutes, due, seconds = (saved.get(k) for k in ("end", "len", "due", "sec"))
        if not _number(end) or not isinstance(minutes, int) or isinstance(minutes, bool):
            return False
        same_boot = bool(self._boot) and saved.get("boot") == self._boot and _number(due)
        exact = isinstance(seconds, int) and not isinstance(seconds, bool)
        self.seconds, self._fixed = max(0, seconds if exact else 60 * minutes), not same_boot
        self._due = float(due) if same_boot else self._mono() + end - self._wall()
        if self.forgotten():
            return False
        self.end = self._wall() + self.left()
        return True
