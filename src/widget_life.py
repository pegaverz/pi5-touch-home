#!/usr/bin/env python3
"""Pi5 Touch Home – mikor él a Kezdőlap: látszik-e, melyik óra hajtja a képkockáit, és mennyi képet tart a memóriában.

GTK nélkül importálható. A tábla (`widget_board.py`) minden mozgása, HA-figyelője és képkészítése a `Sight.seen()`
egyetlen válaszán múlik; helyzetenkénti kivétel máshol nincs.
"""
SOON_S = 3.0                    # bejelentett előkerülésnél (gomb, ujj) legfeljebb ennyi ideig él előre
STARVE_S = 1.0                  # ha ennyi ideig nem jön kért képkocka, a kompozitor szerint semmi nem látszik belőle
LIMIT = 96 * 1024 * 1024        # a memóriában tartott képek felső határa, bájt
SPARE = 400 * 1024 * 1024       # ennél kevesebb szabad memóriánál csak a látszó és a szomszéd oldal képe marad
FAR, BIG = 0, 1                 # ebben a sorrendben megy ki: előbb a távoli oldalak képe, aztán a részletablakoké


class Sight:
    """Látszik-e a Kezdőlap. Két forrásból tudja: amit a program is lát (app, képkeret, oldal), és amit a kompozitor
    mond: egy teljesen eltakart ablak vagy alvó kijelző nem kap képkockát."""

    def __init__(self):
        self.layer = None               # a réteg, amely épp a Kezdőlapot mutatja (live_home.py)
        self.starved = False
        self._soon = self._asked = None

    def soon(self, now):
        """Mindjárt előkerül: már a mozdulat előtt éljen."""
        self._soon, self.starved, self._asked = now + SOON_S, False, None

    def gone(self):
        """Mégsem került elő, vagy már el is tűnt."""
        self._soon = None

    def ask(self, now):
        """Képkockát kértünk a saját ablakra."""
        if self._asked is None and self.layer is None:
            self._asked = now

    def got(self):
        self._asked, self.starved = None, False

    def seen(self, mapped, covered, now):
        if self.layer is not None:
            return True
        if self._soon is not None:
            if now < self._soon and (covered or not mapped):
                self._asked = None                  # takarásban még nem járhat képkocka
                return True
            self._soon = None
        if not mapped or covered:
            self._asked, self.starved = None, False
            return False
        if self._asked is not None and now - self._asked > STARVE_S:
            self.starved, self._asked = True, None
        return not self.starved


class Frames:
    """A tábla képkocka-órája: a saját ablakáé, vagy amíg réteg mutatja a Kezdőlapot, a rétegé (a takart ablak órája
    áll). Ami nem mozog, az nincs a listán, és üres listával az óra is megáll."""

    def __init__(self, host, asked=lambda: None, got=lambda: None):
        self.host, self._asked, self._got = host, asked, got
        self.now = 0.0
        self._fns, self._tick, self._led = [], 0, False

    def add(self, fn):
        """`fn(most)` minden képkockánál lefut, amíg igazat ad."""
        if fn not in self._fns:
            self._fns.append(fn)
        self._arm()

    def drop(self, fn):
        if fn in self._fns:
            self._fns.remove(fn)

    def _arm(self):
        if self._fns and not self._led:
            self._asked()
            if not self._tick:
                self._tick = self.host.add_tick_callback(self._on_tick)

    def _on_tick(self, _widget, clock):
        self._got()
        if not self._led:
            self.beat(clock.get_frame_time() / 1e6)
        if self._fns and not self._led:
            return True
        self._tick = 0
        return False

    def beat(self, now):
        """Egy képkocka."""
        self.now = now
        for fn in list(self._fns):
            if fn in self._fns and not fn(now) and fn in self._fns:
                self._fns.remove(fn)

    def lead(self, on):
        """`on`: innentől a réteg hívja a `beat`-et."""
        self._led = on
        self._arm()


def free_memory():
    """A szabad memória bájtban; None, ha nem tudható."""
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            return next(int(line.split()[1]) * 1024 for line in f if line.startswith("MemAvailable:"))
    except (OSError, StopIteration, ValueError):
        return None


def overflow(fixed, spare, limit=LIMIT):
    """Mi menjen ki a memóriából. `fixed`: amihez nem nyúlunk (bájt), `spare`: [(sorrend, bájt, dolog)]: a kisebb
    sorrendű megy előbb, egyformák közt a nagyobb."""
    total, out = fixed + sum(size for _rank, size, _what in spare), []
    for _rank, size, what in sorted(spare, key=lambda s: (s[0], -s[1])):
        if total <= limit:
            break
        if size:
            out.append(what)
            total -= size
    return out
