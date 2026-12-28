#!/usr/bin/env python3
"""Pi5 Touch Home – egy tekerhető dob mozgása (GTK nélkül).

A hely törtszám: egész értéknél az az érték áll középen. Az idő mindenhol másodperc, a gép indulása óta járó óra szerint.
Elengedés után a pörgés pontosan a mozdulat sebességével indul, és egyetlen lassuló íven ér egy egész értékre, így nem lendül túl.
"""
import math

ROW_ANGLE = 0.50          # két szomszédos érték szöge a dobon (radián)
REACH = 2.6               # középtől ennyi értéknyire már nem látszik semmi
_LINEAR = 0.75            # a dob sugarának ekkora részén túl az ujj egyenletesen visz tovább
MEMORY_S = 0.08           # az elengedés sebessége az utolsó ennyi időből számolódik
STILL_S = 0.06            # ha ennyi ideje állt az ujj, nincs lendület
FASTEST = 95.0            # érték / mp
STICK = 0.06              # ennyivel kell túlmenni a felezőn, hogy váltson: az ujj remegésére ne kattogjon


def nearest(pos):
    return math.floor(pos + 0.5)


def row_at(y):
    """Hány értéknyire van a középtől az a pont, amely a sugár `y`-szorosára esik (lefelé pozitív)."""
    inner = max(-_LINEAR, min(_LINEAR, y))
    return (math.asin(inner) + (y - inner) / math.sqrt(1 - _LINEAR ** 2)) / ROW_ANGLE


def place(offset):
    """Egy érték helye a dobon: (magasság a sugárhoz képest, szélesség, magasság nagyítása, átlátszóság)."""
    angle, d = offset * ROW_ANGLE, abs(offset)
    near = min(1.0, d)
    size = 1.0 - 0.27 * near * near * (3 - 2 * near)
    tilt = max(0.0, math.cos(angle))
    alpha = max(0.0, 1.0 - d / REACH) ** 1.15
    return math.sin(angle), size * (0.78 + 0.22 * tilt), size * (0.35 + 0.65 * tilt), alpha


class Wheel:
    """`count` érték nullától; `wrap`: körbefordul, különben a két végén rugalmasan megáll. `on_cross(sebesség)`: új érték
    került középre."""

    def __init__(self, count, wrap=False, on_cross=None):
        self.count, self.wrap, self.on_cross = count, wrap, on_cross
        self.pos, self.held, self.speed = 0.0, False, 0.0
        self._row = 0                 # a középső sor; körbeforduló dobnál a körökkel együtt
        self._run = None              # (kezdés, hossz, honnan, mennyit, alak)
        self._raw, self._seen = 0.0, []

    # ---- érték
    @property
    def value(self):
        return self._row % self.count if self.wrap else self._row

    @property
    def moving(self):
        return self._run is not None

    @property
    def aimed(self):
        """Koppintás vagy gyorsgomb viszi: a cél már ki van választva."""
        return self.moving and self._run[4] == "aim"

    @property
    def goal(self):
        """Ahová a mostani mozgás beül; álló dobnál a középső érték."""
        row = nearest(self._run[2] + self._run[3]) if self.moving else self._row
        return row % self.count if self.wrap else row

    def label(self, row):
        """Az adott sorban álló érték; None, ha ott már nincs semmi."""
        if self.wrap:
            return row % self.count
        return row if 0 <= row < self.count else None

    def _limit(self, row):
        return row if self.wrap else max(0, min(self.count - 1, row))

    def _move(self, pos, speed):
        self.pos, self.speed = pos, speed
        row = self._limit(nearest(pos))
        if row != self._row and abs(pos - self._row) > 0.5 + STICK:
            self._row = row
            if self.on_cross is not None:
                self.on_cross(speed)

    def _settled(self, row):
        self._run, self.speed = None, 0.0
        if row != self._row:
            self._row = row
            if self.on_cross is not None:
                self.on_cross(0.0)
        if self.wrap:
            self._row %= self.count
        self.pos = float(self._row)

    def put(self, value):
        """Hang és mozgás nélkül oda áll."""
        self._run, self.held, self.speed, self._seen = None, False, 0.0, []
        self._row = value % self.count if self.wrap else self._limit(value)
        self.pos = float(self._row)

    # ---- ujj
    def grab(self, t):
        """Megfogták: a pörgés azonnal megáll. Igaz, ha épp mozgott."""
        was, self._run = self.moving, None
        self.held, self.speed, self._raw, self._seen = True, 0.0, self.pos, [(t, self.pos)]
        return was

    def drag(self, t, rows):
        """Az ujj a megfogás óta összesen `rows` értéknyit vitt."""
        raw = self._raw + rows
        self._seen = [(a, p) for a, p in self._seen if t - a <= MEMORY_S][-24:] + [(t, raw)]
        edge = raw if self.wrap else max(0.0, min(self.count - 1.0, raw))
        over = raw - edge
        if over:                      # a végén túl egyre nehezebben jön
            edge += math.copysign(0.7 * (1 - 1 / (abs(over) * 0.7 + 1)), over)
        self._move(edge, self._pace(t))

    def _pace(self, t):
        (a, p), (b, q) = self._seen[0], self._seen[-1]
        if t - b > STILL_S or b - a < 0.004:
            return 0.0
        return max(-FASTEST, min(FASTEST, (q - p) / (b - a)))

    def release(self, t, now, coast=True):
        """Elengedték; `t`: a mozdulat, `now`: a képkockák órája. `coast=False`: azonnal beül."""
        self.held = False
        v = self._pace(t) if coast else 0.0
        if not coast:
            self._settled(self._limit(nearest(self.pos)))
            return
        glide = 0.18 + 0.30 * min(1.0, abs(v) / 60.0)
        goal = self._limit(nearest(self.pos + v * glide))
        dist = goal - self.pos
        if dist * v > 0 and abs(dist) > 0.2 and abs(v) > 1.0:
            self._run = (now, 4 * dist / v, self.pos, dist, "coast")
        else:
            self._run = (now, 0.24, self.pos, dist, "settle")

    def aim(self, value, now, animate=True):
        """Odapörög egy értékre; körbeforduló dobnál a rövidebb úton."""
        self.held = False
        goal = self._limit(value)
        if self.wrap:
            goal = nearest(self.pos) + (value - nearest(self.pos) + self.count // 2) % self.count - self.count // 2
        dist = goal - self.pos
        if not animate:
            self._settled(goal)
        elif dist:
            self._run = (now, min(0.95, 0.24 + 0.13 * math.sqrt(abs(dist))), self.pos, dist, "aim")
        else:
            self._settled(goal)

    def step(self, now):
        """A mozgás a `now` pillanatban; hamis, ha a dob áll."""
        if self._run is None:
            return False
        start, length, origin, dist, shape = self._run
        s = max(0.0, (now - start) / length)
        if s >= 1.0:
            self._move(origin + dist, 0.0)
            self._settled(nearest(origin + dist))
            return False
        if shape == "aim":
            u = s ** 1.6
            part, rate = 1 - (1 - u) ** 3.2, 3.2 * (1 - u) ** 2.2 * 1.6 * s ** 0.6
        else:
            n = 4 if shape == "coast" else 3
            part, rate = 1 - (1 - s) ** n, n * (1 - s) ** (n - 1)
        self._move(origin + dist * part, dist * rate / length)
        return True

    def choose(self):
        """A kijelölt érték, és meg is áll rajta: ahová pörgetik, vagy ami épp középen van."""
        self.put(self.goal if self.aimed else self.value)
        return self.value
