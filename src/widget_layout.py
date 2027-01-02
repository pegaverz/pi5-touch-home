#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap widgetjeinek elrendezése: rács, arrébb csúsztatás, oldalak, mentés.

A rács 4 soros, amíg az appok a Kezdőlapon vannak, és 5 soros, amíg az alsó sávon. A két elrendezés (`Plans`) a helyeket és a
méreteket külön tudja, a widgetek közösek.

GTK nélkül importálható. A widgetekről csak a fajtájukat és a legkisebb, illetve alap méretüket ismeri
(`specs`: fajta → (legkisebb, alap), mindkettő (oszlop, sor)). Az elrendezés helye:
~/.config/pi5-touch-home/widgets.json, leírása: docs/DESIGN.md.
"""
import json
import os
import threading
import time
from dataclasses import dataclass, field, replace
from functools import lru_cache

import settings as pth_settings

COLS, ROWS, ROWS_BAR, MAX_PAGES = 8, 4, 5, 5      # ROWS: az appok a Kezdőlapon vannak, ROWS_BAR: az alsó sávon
NAMES = {"home": ROWS, "bar": ROWS_BAR}           # a két elrendezés neve a fájlban
LAST_PAGE = 99                      # ennél nagyobb oldalszám a fájlban biztosan hibás
GAP, PAD_X = 12, 24                 # dp
VERSION = 2                         # a fájl változata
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

    def __init__(self, width, height, k, top=0.0, bottom=0.0, rows=ROWS):
        self.k = k
        self.left, self.top, self.gap = PAD_X * k, top * k, GAP * k
        self.step_x = max(1.0, (width - 2 * self.left + self.gap) / COLS)
        self.step_y = max(1.0, (height - self.top - bottom * k + self.gap) / rows)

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


def inside(item, rows=ROWS):
    """A widget a rácsba szorítva, legalább a legkisebb méretével."""
    w = max(min(item.least[0], COLS), min(COLS, item.w))
    h = max(min(item.least[1], rows), min(rows, item.h))
    return replace(item, w=w, h=h, x=max(0, min(COLS - w, item.x)), y=max(0, min(rows - h, item.y)))


def _places(item, rows):
    """Minden hely a rácsban, a mostanihoz legközelebbivel kezdve."""
    spots = [(x, y) for y in range(rows - item.h + 1) for x in range(COLS - item.w + 1)]
    return sorted(spots, key=lambda s: (s[0] - item.x) ** 2 + (s[1] - item.y) ** 2)


@lru_cache(maxsize=None)
def _cells(w, h):
    """Egy w × h-s widget kockái a bal fölső sarokban, bitenként: így egy ütközés egyetlen művelet."""
    return sum(((1 << w) - 1) << COLS * y for y in range(h))


@lru_cache(maxsize=None)
def _spots(w, h, rows):
    """Ahová egy w × h-s widget befér: [(x, y, a kockái)]."""
    return [(x, y, _cells(w, h) << COLS * y + x) for y in range(rows - h + 1) for x in range(COLS - w + 1)]


@lru_cache(maxsize=None)
def _sizes(w, h, least_w, least_h):
    """A mostani és minden kisebb megengedett méret, a legnagyobbtól lefelé."""
    return sorted(((a, b) for a in range(w, min(least_w, w) - 1, -1) for b in range(h, min(least_h, h) - 1, -1)),
                  key=lambda s: -s[0] * s[1])


def nearest(placed, item, shrink=True, rows=ROWS):
    """A legközelebbi szabad hely, szükség esetén kisebb méretben; None, ha sehol nem fér el."""
    taken = 0
    for o in placed:
        taken |= _cells(o.w, o.h) << COLS * o.y + o.x
    room = COLS * rows - taken.bit_count()
    for w, h in _sizes(item.w, item.h, *item.least) if shrink else ((item.w, item.h),):
        free = [(x, y) for x, y, cells in _spots(w, h, rows) if not cells & taken] if w * h <= room else ()
        if free:
            x, y = min(free, key=lambda s: (s[0] - item.x) ** 2 + (s[1] - item.y) ** 2)
            return replace(item, x=x, y=y, w=w, h=h)
    return None


def _by_area(items):
    return sorted(items, key=lambda i: -i.w * i.h)


def _pack(placed, items, budget, rows):
    """Mindegyiknek helyet keres visszalépéssel; None, ha nem megy, vagy elfogyott a keret."""
    if not items:
        return []
    for x, y in _places(items[0], rows):
        budget[0] -= 1
        if budget[0] < 0:
            return None
        at = replace(items[0], x=x, y=y)
        if not any(overlaps(at, o) for o in placed):
            rest = _pack([*placed, at], items[1:], budget, rows)
            if rest is not None:
                return [at, *rest]
    return None


def _grow_back(items, fixed, original, rows):
    """Az összement widgetek visszanőnek, ameddig az eredeti méretük és a szomszédok engedik."""
    for i in range(len(items)):
        others = [fixed, *items[:i], *items[i + 1:]]
        for dim, limit in (("w", COLS), ("h", rows)):
            axis = "x" if dim == "w" else "y"
            while getattr(items[i], dim) < getattr(original[items[i].id], dim):
                big = replace(items[i], **{dim: getattr(items[i], dim) + 1})
                if getattr(big, axis) + getattr(big, dim) > limit or any(overlaps(big, o) for o in others):
                    break
                items[i] = big
    return items


def solve(base, moved, rows=ROWS):
    """Az oldal, ha `moved` a kért helyére kerül. `base`: az oldal a mozdulat előtti állapotában.

    A mozgatott marad, ahol az ujj van; akit eltakar, a legközelebbi szabad helyre csúszik, és ha nem fér,
    a legkisebb méretéig összemehet. Ha ez sem elég, mindenki mozdulhat. None: így sem fér el.
    """
    moved = inside(moved, rows)
    others = [i for i in base if i.id != moved.id]
    placed = [moved, *(i for i in others if not overlaps(i, moved))]
    for item in _by_area(i for i in others if overlaps(i, moved)):
        at = nearest(placed, item, rows=rows)
        if at is None:
            break
        placed.append(at)
    else:
        return placed
    if sum(i.least[0] * i.least[1] for i in others) + moved.w * moved.h > COLS * rows:
        return None
    original = {i.id: i for i in others}
    for items in (others, [replace(i, w=min(i.w, i.least[0]), h=min(i.h, i.least[1])) for i in others]):
        packed = _pack([moved], _by_area(items), [SEARCH_LIMIT], rows)
        if packed is not None:
            return [moved, *_grow_back(packed, moved, original, rows)]
    return None


# ------------------------------------------------------------------ oldalak
def settle(pages, n, item, rows, spill=True):
    """A widget helyet kap az `n`. oldalon, ha kell, kisebben; ha ott nem fér el, a következő oldalon, ahol a méretében
    igen, aztán új oldalon, végül bárhol kisebben. Senki más nem mozdul. Ha az öt oldal is betelt, `spill` esetén egy
    hatodik is nyílik. A feltett widget, vagy None."""
    item = inside(item, rows)
    while len(pages) <= n:
        pages.append([])
    after, before = range(n + 1, len(pages)), range(n)

    def new():
        pages.append([])
        return [len(pages) - 1]
    for tries, shrink in ((lambda: [n], True), (lambda: after, False), (lambda: new() if len(pages) < MAX_PAGES else (), False),
                          (lambda: before, False), (lambda: [*after, *before], True), (lambda: new() if spill else (), False)):
        for m in tries():
            at = nearest(pages[m], item, shrink, rows)
            if at is not None:
                pages[m].append(at)
                return at
    return None


def derive(pages, rows):
    """Ugyanezek a widgetek egy `rows` soros rácson. Ami belefér, nem mozdul; a többi előbb a saját oldalán keres helyet
    (`settle`), és csak ha már mindegyik oldal a magáét elhelyezte, akkor megy át máshová."""
    out = [[i for i in p if i.y + i.h <= rows] for p in pages]
    left = []
    for n, page in enumerate(pages):
        # Elöl, akinek a helye jó, csak túl magas; utána a nagyobb: a kicsi a maradék helyen is elfér
        for item in sorted((i for i in page if i.y + i.h > rows), key=lambda i: (i.h <= rows, -i.w * i.h, i.y, i.x)):
            at = nearest(out[n], inside(item, rows), rows=rows)
            if at is not None:
                out[n].append(at)
            else:
                left.append((n, item))
    for n, item in left:
        settle(out, n, item, rows)
    return [p for p in out if p] or [[]]


class Layout:
    """Egy elrendezés: az oldalak egy `rows` soros rácson."""

    def __init__(self, pages=None, rows=ROWS):
        self.pages, self.rows = pages or [[]], rows

    def empty(self):
        return not any(self.pages)

    def find(self, item_id):
        for n, page in enumerate(self.pages):
            for item in page:
                if item.id == item_id:
                    return n, item
        return None, None

    def spots(self):
        """id → (oldal, x, y, oszlop, sor)."""
        return {i.id: (n, i.x, i.y, i.w, i.h) for n, p in enumerate(self.pages) for i in p}

    def remove(self, item_id):
        self.pages = [[i for i in p if i.id != item_id] for p in self.pages]

    def crowded(self, page):
        """Több oldal telt be a megengedettnél (váltás után lehet ilyen), vagy egy új widgettel több lenne."""
        return sum(map(bool, self.pages)) + (not self.pages[page]) > MAX_PAGES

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


# ------------------------------------------------------------------ a két elrendezés
class Plans:
    """A két elrendezés: `at[ROWS]`, amíg az appok a Kezdőlapon vannak, `at[ROWS_BAR]`, amíg az alsó sávon; `rows` a látszó.

    Amelyiket a felhasználó kézzel rendezte (`touched`), az az övé: váltás nem nyúl hozzá, csak az új widgetek kerülnek bele.
    Amelyikhez még nem nyúlt, az a másikból (`base`) számolódik, mindig előre, a változáskor: így maga a váltás semmit nem
    ír át, és a fájlban mindig mindkettő megvan. `parked`: a félretett bejegyzések, amiket ez a program nem ismer, vagy nem
    férnek ki; a hozzájuk tartozó helyek bennük maradnak."""

    def __init__(self, rows=ROWS):
        self.at = {n: Layout(rows=n) for n in (ROWS, ROWS_BAR)}
        self.rows = self.base = rows
        self.touched, self.parked = set(), []

    @property
    def view(self):
        return self.at[self.rows]

    @property
    def other(self):
        return self.at[ROWS + ROWS_BAR - self.rows]

    def show(self, rows, page=0):
        """A `rows` soros elrendezés látszik. Visszaadja, ott melyik oldalon van a `page`. oldal legtöbb widgetje."""
        ids = {i.id for i in self.view.pages[page]}
        self.view.prune()                       # rendezés közben lehetett üres oldala
        self.rows = rows
        pages = self.view.pages
        return max(range(len(pages)), key=lambda n: (sum(i.id in ids for i in pages[n]), -abs(n - page)))

    # -------------------------------------------------------------- változás
    def add(self, page, kind, spec):
        """Új widget a látszó oldalra, az alap méretében vagy kisebben, és a másik elrendezésbe is; None, ha nincs neki hely."""
        least, usual = spec
        if self.view.crowded(page):
            return None
        item = nearest(self.view.pages[page], inside(Item(self._new_id(kind), kind, 0, 0, *usual, least), self.rows), rows=self.rows)
        if item is not None:
            self.view.pages[page].append(item)
            self._follow()
        return item

    def remove(self, item_id):
        self.view.remove(item_id)
        self._follow()

    def rearranged(self):
        """A felhasználó kézzel átrendezte a látszót: innentől az övé."""
        self.touched.add(self.rows)
        if self.other.rows not in self.touched:
            self.base = self.rows
        self._follow()

    def keep(self, item_id, settings):
        """Egy widget saját beállításai; mindkét elrendezésben ugyanazok. Igaz, ha van ilyen widget."""
        for layout in self.at.values():
            layout.pages = [[replace(i, settings=dict(settings)) if i.id == item_id else i for i in p] for p in layout.pages]
        return self.view.find(item_id)[1] is not None

    def _follow(self):
        """A másik elrendezés a látszó után igazodik."""
        view, other = self.view, self.other
        if self.base == view.rows and other.rows not in self.touched:
            other.pages = derive(view.pages, other.rows)
            return
        here, there = view.spots(), other.spots()
        for item_id in there.keys() - here.keys():
            other.remove(item_id)
        other.prune()
        for n, page in enumerate(view.pages):
            for item in page:
                if item.id not in there:
                    settle(other.pages, min(n, len(other.pages) if len(other.pages) < MAX_PAGES else len(other.pages) - 1),
                           item, other.rows)
        other.prune()

    def _new_id(self, kind):
        used = {i.id for p in self.at.values() for page in p.pages for i in page} | {str(e.get("id")) for e in self.parked}
        n = 1
        while f"{kind}-{n}" in used:
            n += 1
        return f"{kind}-{n}"

    # -------------------------------------------------------------- fájl
    def dump(self):
        """A `pages` a négysoros elrendezés, pontosan a régi változat alakjában, így egy régebbi program is el tud indulni
        vele; az ötsoros hely minden bejegyzésben a `bar`."""
        bar = self.at[ROWS_BAR].spots()

        def entry(i):
            out = {"id": i.id, "type": i.kind, "x": i.x, "y": i.y, "w": i.w, "h": i.h,
                   "bar": dict(zip(("page", "x", "y", "w", "h"), bar[i.id], strict=True))}
            return {**out, "settings": i.settings} if i.settings else out
        out = {"version": VERSION, "base": next(name for name, rows in NAMES.items() if rows == self.base),
               "touched": [name for name, rows in NAMES.items() if rows in self.touched],
               "pages": [[entry(i) for i in p] for p in self.at[ROWS].pages]}
        return {**out, "parked": self.parked} if self.parked else out

    @classmethod
    def parse(cls, data, specs, rows=ROWS):
        """A fájl tartalmából, `rows` sorossal a képernyőn; ValueError, ha nem elrendezés. Az ismeretlen fajta félre kerül,
        az ütköző vagy túl nagy a legközelebbi helyre, ahol elfér. Egy régi fájl egyetlen elrendezése a `rows` sorosé lesz."""
        if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
            raise ValueError("nem elrendezés")
        entries = [(n, e, True) for n, page in enumerate(data["pages"]) if isinstance(page, list) for e in page]
        parked = data.get("parked")
        entries += [(e.get("page"), e, False) for e in parked if isinstance(e, dict)] if isinstance(parked, list) else []
        out, found = cls(rows), []
        home, bar = out.at[ROWS], out.at[ROWS_BAR]
        for page, e, spill in entries:
            if not isinstance(e, dict) or not isinstance(e.get("type"), str):
                continue
            page = _page(page)
            item = out._restore(page, e, specs[e["type"]], spill) if e["type"] in specs else None
            if item is None:
                out.parked.append({**e, "page": page})
            else:
                found.append((item, e.get("bar")))
        home.prune()
        if is_old(data):
            bar.pages = [list(p) for p in home.pages]           # öt sorban minden ugyanott elfér
            out.base, out.touched = rows, {rows}
            return out
        for item, spot in found:
            if isinstance(spot, dict):
                own = {name: _int(spot.get(name), getattr(item, name)) for name in "xywh"}
                settle(bar.pages, _page(spot.get("page")), replace(item, **own), ROWS_BAR)
        bar.prune()
        names = data.get("touched")
        out.touched = {n for name, n in NAMES.items() if isinstance(names, list) and name in names}
        base = [n for name, n in NAMES.items() if data.get("base") == name]
        if len(out.touched) == 1:
            base = list(out.touched)
        elif not base:                                          # nem tudni, mi miből készült: egyik se íródjon át
            out.touched = set(NAMES.values())
        out.base, out.rows = (base or [rows])[0], ROWS
        if {i.id for p in home.pages for i in p} != bar.spots().keys():
            out._follow()                                       # ami az ötsorosból hiányzik
        out.rows = rows
        return out

    @classmethod
    def fresh(cls, default, specs, rows):
        """Az alaphelyzet: egyikhez sem nyúlt még senki."""
        out = cls.parse(default, specs, rows)
        out.touched.clear()
        return out

    def _restore(self, page, e, spec, spill):
        """Egy mentett widget a négysoros elrendezésbe; None, ha nem fér ki."""
        least, usual = spec
        own, home = e.get("id"), self.at[ROWS]
        if not isinstance(own, str) or not own or home.find(own)[1] is not None:
            own = self._new_id(e["type"])
        extra = e.get("settings")
        item = Item(own, e["type"], _int(e.get("x"), 0), _int(e.get("y"), 0), _int(e.get("w"), usual[0]),
                    _int(e.get("h"), usual[1]), least, extra if isinstance(extra, dict) else {})
        return settle(home.pages, page, item, ROWS, spill)


def is_old(data):
    """Egyetlen elrendezés van-e a fájlban (a 0.8.1-ig, vagy ha egy régebbi program írta át)."""
    return _int(data.get("version"), 1) < VERSION


def _page(value):
    return max(0, min(LAST_PAGE, _int(value, 0)))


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

    def load(self, specs, default, rows=ROWS):
        """A mentett elrendezések, a `rows` sorossal a képernyőn; ha nincs vagy sérült, a `default` (a sérült fájl félre
        kerül). A régi fájl rögtön az új alakjában íródik ki: később már nem tudni, hol voltak az appok."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            out = Plans.parse(data, specs, rows)
            if is_old(data):
                self.save(out)
            return out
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
        return Plans.fresh(default, specs, rows)

    def save(self, plans):
        with self._cond:
            self._text = json.dumps(plans.dump(), ensure_ascii=False, indent=1) + "\n"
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
