#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap widgetjeinek elrendezése: rács, arrébb csúsztatás, oldalak, mentés.

GTK nélkül importálható. A widgetekről csak a fajtájukat és a legkisebb, illetve alap méretüket ismeri
(`specs`: fajta → (legkisebb, alap), mindkettő (oszlop, sor)). Az elrendezés helye:
~/.config/pi5-touch-home/widgets.json, leírása: docs/DESIGN.md.
"""
import json
import os
import threading
import time
from dataclasses import dataclass, field, replace

import settings as pth_settings

COLS, ROWS, MAX_PAGES = 8, 4, 5
GAP, PAD_X = 12, 24                 # dp
SEARCH_LIMIT = 3000                 # ennyi próba után a teljes átrendezés keresése feladja (a Pi-n kb. 10 ms)


@dataclass(frozen=True)
class Item:
    """Egy feltett widget; a hely és a méret kockában."""
    id: str
    kind: str
    x: int
    y: int
    w: int
    h: int
    least: tuple = (1, 1)
    settings: dict = field(default_factory=dict, compare=False)


# ------------------------------------------------------------------ rács
class Grid:
    """A kockák helye a felületen, képpontban. `k`: egy dp képpontban; `top`, `bottom`: a rács fölött és
    alatt kimaradó sáv dp-ben. A szélek egész képpontra esnek, a rések egyformák."""

    def __init__(self, width, height, k, top=0.0, bottom=0.0):
        self.k = k
        self.left, self.top, self.gap = PAD_X * k, top * k, GAP * k
        self.step_x = max(1.0, (width - 2 * self.left + self.gap) / COLS)
        self.step_y = max(1.0, (height - self.top - bottom * k + self.gap) / ROWS)

    def rect(self, x, y, w, h):
        left, up = round(self.left + x * self.step_x), round(self.top + y * self.step_y)
        return (left, up, max(1, round(self.left + (x + w) * self.step_x - self.gap) - left),
                max(1, round(self.top + (y + h) * self.step_y - self.gap) - up))

    def cell_at(self, left, up):
        """A bal fölső sarokhoz legközelebbi kocka (a rácson kívülre is mutathat)."""
        return round((left - self.left) / self.step_x), round((up - self.top) / self.step_y)

    def span(self, width, height):
        """Hány kockányi a méret; a legközelebbi egész."""
        return round((width + self.gap) / self.step_x), round((height + self.gap) / self.step_y)


# ------------------------------------------------------------------ ütközés, arrébb csúsztatás
def overlaps(a, b):
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def inside(item):
    """A widget a rácsba szorítva, legalább a legkisebb méretével."""
    w = max(min(item.least[0], COLS), min(COLS, item.w))
    h = max(min(item.least[1], ROWS), min(ROWS, item.h))
    return replace(item, w=w, h=h, x=max(0, min(COLS - w, item.x)), y=max(0, min(ROWS - h, item.y)))


def _places(item):
    """Minden hely a rácsban, a mostanihoz legközelebbivel kezdve."""
    spots = [(x, y) for y in range(ROWS - item.h + 1) for x in range(COLS - item.w + 1)]
    return sorted(spots, key=lambda s: (s[0] - item.x) ** 2 + (s[1] - item.y) ** 2)


def _smaller(item):
    """A widget a mostani és minden kisebb megengedett méretében, a legnagyobbtól lefelé."""
    sizes = [(w, h) for w in range(item.w, min(item.least[0], item.w) - 1, -1)
             for h in range(item.h, min(item.least[1], item.h) - 1, -1)]
    return [replace(item, w=w, h=h) for w, h in sorted(sizes, key=lambda s: -s[0] * s[1])]


def nearest(placed, item, shrink=True):
    """A legközelebbi szabad hely, szükség esetén kisebb méretben; None, ha sehol nem fér el."""
    for size in (_smaller(item) if shrink else [item]):
        for x, y in _places(size):
            at = replace(size, x=x, y=y)
            if not any(overlaps(at, o) for o in placed):
                return at
    return None


def _by_area(items):
    return sorted(items, key=lambda i: -i.w * i.h)


def _pack(placed, items, budget):
    """Mindegyiknek helyet keres visszalépéssel; None, ha nem megy, vagy elfogyott a keret."""
    if not items:
        return []
    for x, y in _places(items[0]):
        budget[0] -= 1
        if budget[0] < 0:
            return None
        at = replace(items[0], x=x, y=y)
        if not any(overlaps(at, o) for o in placed):
            rest = _pack([*placed, at], items[1:], budget)
            if rest is not None:
                return [at, *rest]
    return None


def _grow_back(items, fixed, original):
    """Az összement widgetek visszanőnek, ameddig az eredeti méretük és a szomszédok engedik."""
    for i in range(len(items)):
        others = [fixed, *items[:i], *items[i + 1:]]
        for dim, limit in (("w", COLS), ("h", ROWS)):
            axis = "x" if dim == "w" else "y"
            while getattr(items[i], dim) < getattr(original[items[i].id], dim):
                big = replace(items[i], **{dim: getattr(items[i], dim) + 1})
                if getattr(big, axis) + getattr(big, dim) > limit or any(overlaps(big, o) for o in others):
                    break
                items[i] = big
    return items


def solve(base, moved):
    """Az oldal, ha `moved` a kért helyére kerül. `base`: az oldal a mozdulat előtti állapotában.

    A mozgatott marad, ahol az ujj van; akit eltakar, a legközelebbi szabad helyre csúszik, és ha nem fér,
    a legkisebb méretéig összemehet. Ha ez sem elég, mindenki mozdulhat. None: így sem fér el.
    """
    moved = inside(moved)
    others = [i for i in base if i.id != moved.id]
    placed = [moved, *(i for i in others if not overlaps(i, moved))]
    for item in _by_area(i for i in others if overlaps(i, moved)):
        at = nearest(placed, item)
        if at is None:
            break
        placed.append(at)
    else:
        return placed
    if sum(i.least[0] * i.least[1] for i in others) + moved.w * moved.h > COLS * ROWS:
        return None
    original = {i.id: i for i in others}
    for items in (others, [replace(i, w=min(i.w, i.least[0]), h=min(i.h, i.least[1])) for i in others]):
        packed = _pack([moved], _by_area(items), [SEARCH_LIMIT])
        if packed is not None:
            return [moved, *_grow_back(packed, moved, original)]
    return None


# ------------------------------------------------------------------ oldalak
class Layout:
    """Az oldalak és a félretett bejegyzések (`parked`): amit ez a program nem ismer, vagy nem fér ki."""

    def __init__(self, pages=None, parked=None):
        self.pages = pages or [[]]
        self.parked = parked or []

    def empty(self):
        return not any(self.pages)

    def find(self, item_id):
        for n, page in enumerate(self.pages):
            for item in page:
                if item.id == item_id:
                    return n, item
        return None, None

    def _new_id(self, kind):
        used = {i.id for p in self.pages for i in p} | {str(e.get("id")) for e in self.parked}
        n = 1
        while f"{kind}-{n}" in used:
            n += 1
        return f"{kind}-{n}"

    def add(self, page, kind, spec):
        """Új widget az oldalra, az alap méretében vagy kisebben; None, ha nincs neki hely."""
        least, usual = spec
        item = nearest(self.pages[page], inside(Item(self._new_id(kind), kind, 0, 0, *usual, least)))
        if item is not None:
            self.pages[page].append(item)
        return item

    def remove(self, item_id):
        self.pages = [[i for i in p if i.id != item_id] for p in self.pages]

    def empty_page(self):
        """Egy üres oldal sorszáma: a meglévőé, vagy egy újé a végén; None, ha már megvan mind."""
        for n, page in enumerate(self.pages):
            if not page:
                return n
        if len(self.pages) >= MAX_PAGES:
            return None
        self.pages.append([])
        return len(self.pages) - 1

    def prune(self, current=0):
        """Az üres oldalak eltűnnek; a mostani oldal új sorszámát adja vissza."""
        keep = [n for n, p in enumerate(self.pages) if p] or [0]
        self.pages = [self.pages[n] for n in keep]
        return max(0, sum(n <= current for n in keep) - 1)

    # -------------------------------------------------------------- fájl
    def dump(self):
        def entry(i):
            out = {"id": i.id, "type": i.kind, "x": i.x, "y": i.y, "w": i.w, "h": i.h}
            return {**out, "settings": i.settings} if i.settings else out
        out = {"version": 1, "pages": [[entry(i) for i in p] for p in self.pages]}
        return {**out, "parked": self.parked} if self.parked else out

    @classmethod
    def parse(cls, data, specs):
        """A fájl tartalmából; ValueError, ha nem elrendezés. Az ismeretlen fajta félre kerül, az ütköző
        vagy túl nagy a legközelebbi helyre, ahol elfér."""
        if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
            raise ValueError("nem elrendezés")
        entries = [(n, e) for n, page in enumerate(data["pages"]) if isinstance(page, list) for e in page]
        parked = data.get("parked")
        entries += [(e.get("page"), e) for e in parked if isinstance(e, dict)] if isinstance(parked, list) else []
        out = cls([[] for _ in range(max(1, min(MAX_PAGES, len(data["pages"]))))])
        for page, e in entries:
            if not isinstance(e, dict) or not isinstance(e.get("type"), str):
                continue
            page = max(0, min(MAX_PAGES - 1, _int(page, 0)))
            if e["type"] not in specs or not out._restore(page, e, specs[e["type"]]):
                out.parked.append({**e, "page": page})
        out.prune()
        return out

    def _restore(self, page, e, spec):
        least, usual = spec
        own = e.get("id")
        if not isinstance(own, str) or not own or self.find(own)[1] is not None:
            own = self._new_id(e["type"])
        extra = e.get("settings")
        item = inside(Item(own, e["type"], _int(e.get("x"), 0), _int(e.get("y"), 0), _int(e.get("w"), usual[0]),
                           _int(e.get("h"), usual[1]), least, extra if isinstance(extra, dict) else {}))
        while len(self.pages) <= page:
            self.pages.append([])
        for n in [page, *(n for n in range(MAX_PAGES) if n != page)]:
            while len(self.pages) <= n:
                self.pages.append([])
            at = nearest(self.pages[n], item)
            if at is not None:
                self.pages[n].append(at)
                return True
        return False


def _int(value, default):
    return value if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 1000 else default


# ------------------------------------------------------------------ fájl
def layout_path():
    return os.path.join(os.path.dirname(pth_settings.settings_path()), "widgets.json")


class Store:
    """Az elrendezés fájlja. A kiírás háttérszálon megy, mindig a legutóbbi állapottal."""

    def __init__(self, path=None, log=None):
        self.path = path or layout_path()
        self.log = log or (lambda **_kw: None)
        self._cond = threading.Condition()
        self._text = self._thread = None

    def load(self, specs, default):
        """A mentett elrendezés; ha nincs vagy sérült, a `default` (a sérült fájl félre kerül)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                return Layout.parse(json.load(f), specs)
        except FileNotFoundError:
            pass
        except (ValueError, RecursionError) as e:
            aside = f"{self.path}.broken-{time.strftime('%Y%m%d-%H%M%S')}"
            try:
                os.replace(self.path, aside)
            except OSError:
                aside = ""
            self.log(err=type(e).__name__, aside=os.path.basename(aside))
        except OSError as e:
            self.log(err=str(e.strerror))
        return Layout.parse(default, specs)

    def save(self, layout):
        with self._cond:
            self._text = json.dumps(layout.dump(), ensure_ascii=False, indent=1) + "\n"
            if self._thread is None:
                self._thread = threading.Thread(target=self._write, daemon=True)
                self._thread.start()

    def _write(self):
        while True:
            with self._cond:
                text, self._text = self._text, None
                if text is None:
                    self._thread = None
                    self._cond.notify_all()
                    return
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                pth_settings.atomic_write(self.path, text)
            except OSError as e:
                self.log(err=str(e.strerror))

    def flush(self, timeout=1.0):
        """Megvárja a folyamatban lévő kiírást (leállításkor)."""
        with self._cond:
            self._cond.wait_for(lambda: self._thread is None, timeout)
