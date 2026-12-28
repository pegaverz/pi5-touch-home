#!/usr/bin/env python3
"""Pi5 Touch Home – a bemondás feliratának időzítése: mondatok, szavak hossza, csendek, haladás (GTK nélkül).

A beszédhez a hangszintetizáló nem ad szavankénti időt, ezért a hangból és a szövegből becsüljük:
  1. a hangban megkeressük a csendeket (find_silences),
  2. a mondatvégeket a várható helyükhöz illő csendhez kötjük (align),
  3. a mondaton belül a szavak a kimondott hosszuk arányában osztoznak a beszéden.
Amíg a hang teljes hossza nem ismert, a becslés betű / másodperc alapú (estimate).
"""
import bisect
import math
import re

CHARS_PER_S = 14.0       # becsült beszédsebesség, amíg a hang hossza nem ismert
STEP_S = 0.01            # a csendkeresés felbontása
MIN_SILENCE_S = 0.12
MAX_SILENCES = 800
CATCH_UP_S = 0.05        # lemaradásnál ennyi idő jut egy-egy szóra

# Szünetek betűben mérve (csak a becsléshez: a hang ismeretében a valódi csend számít)
PAUSE = {",": 3, ";": 4, ":": 4, "–": 3, "—": 3, ".": 7, "!": 7, "?": 7, "…": 7}
CLOSERS = "\"'”’»)]}*"
OPENERS = "\"'„”“‘«‚([{*-–—•"

# Név vagy szám előtt álló rövidítések: utánuk nagybetűvel is folytatódik a mondat
ABBR_MID = frozenset("""dr id ifj özv prof st szt pl kb ill ún br gr vö ld tel mr mrs ms hrsz
    jan feb febr márc ápr máj jún júl aug szept okt nov dec""".split())
# Ezek után csak szám esetén folytatódik (cím, telefonszám)
ABBR_NUM = frozenset("u út krt em fsz sz hsz tsz no nr old ker".split())

# Ahogy kimondjuk (betűszám)
SPOKEN = {"kb": 10, "dr": 6, "pl": 7, "stb": 9, "ill": 9, "ún": 9, "kg": 9, "dkg": 9, "km": 9, "cm": 10, "mm": 10,
          "mp": 9, "db": 5, "ft": 6, "°c": 9, "°": 3, "%": 8, "€": 4, "$": 6, "&": 2, "+": 5, "l": 5, "m": 5, "g": 4,
          "km/h": 18, "kwh": 12, "kw": 7, "w": 4, "st": 5, "id": 5, "ifj": 5, "özv": 6, "tel": 7}
_ONES = (5, 3, 5, 5, 4, 2, 3, 3, 5, 6)                 # nulla, egy, kettő, …
_TENS = (0, 5, 6, 7, 7, 5, 6, 6, 8, 9)                 # tizen-, huszon-, harminc, …
_NUM = re.compile(r"\d+")
_PIECE = re.compile(r"\d{1,2}:\d{2}|\d+(?:[.,]\d+)?|°c|km/h|[^\W\d_]+|[°%€$&+]", re.IGNORECASE)


# ------------------------------------------------------------------ szöveg
def split_words(text):
    """[(szó, új sorban kezdődik-e)] – a szóközök és sortörések mentén."""
    out = []
    for line in str(text).split("\n"):
        out.extend((w, i == 0 and bool(out)) for i, w in enumerate(line.split()))
    return out


def _ends_sentence(word, nxt):
    """Mondatvég-e a `word` szó után, ha a következő szó `nxt`."""
    core = word.rstrip(CLOSERS)
    if not core or core[-1] not in ".!?…":
        return False
    head = nxt.lstrip(OPENERS)[:1]
    if core[-1] in "!?":
        return True
    if head.islower():
        return False
    stem = core.rstrip(".…").lstrip(OPENERS)
    if core[-1] == "…" or core.endswith("..") or not stem:
        return True
    if stem.isdigit() or re.fullmatch(r"[IVXLC]+", stem):      # sorszám, dátum
        return False
    low = stem.lower()
    if low in ABBR_MID or (len(stem) == 1 and stem.isupper()):
        return False
    return not (low in ABBR_NUM and head.isdigit())


def sentences(words):
    """A mondatok [kezdő szó, vég) párokban."""
    out, start = [], 0
    for i in range(len(words)):
        last = i + 1 == len(words)
        if last or words[i + 1][1] or _ends_sentence(words[i][0], words[i + 1][0]):
            out.append((start, i + 1))
            start = i + 1
    return out


def number_letters(n):
    """Egy egész szám kimondott hossza betűben (78 → hetvennyolc)."""
    if n < 10:
        return _ONES[n]
    if n < 100:
        return 3 if n == 10 else 4 if n == 20 else _TENS[n // 10] + (_ONES[n % 10] if n % 10 else 0)
    for unit, letters in ((10 ** 9, 8), (10 ** 6, 6), (1000, 4), (100, 4)):
        if n >= unit:
            big, rest = divmod(n, unit)
            return (number_letters(min(big, 999)) if big > 1 else 0) + letters + (number_letters(rest) if rest else 0)
    return 0


def word_letters(word):
    """A szó kimondott hossza betűben; a számok, jelek és rövidítések kimondva számítanak."""
    total = 0
    for p in _PIECE.findall(word):
        low = p.lower()
        if p[0].isdigit():
            nums = _NUM.findall(p)
            if ":" in p:                                  # 17:45 → tizenhét óra negyvenöt perc
                total += number_letters(int(nums[0])) + 3 + (number_letters(int(nums[1])) + 4 if int(nums[1]) else 0)
            elif len(nums) == 2 and "." in p and len(nums[1]) == 3:        # 12.500
                total += number_letters(int(nums[0] + nums[1]))
            elif len(nums) == 2:                          # 3,5 → három egész öt tized
                total += number_letters(int(nums[0])) + 5 + number_letters(int(nums[1])) + 5
            elif len(p) > 9 or (len(p) > 1 and p[0] == "0"):               # telefonszám, kód: számjegyenként
                total += sum(_ONES[int(c)] for c in p)
            else:
                total += number_letters(int(p))
        elif low in SPOKEN and (len(p) > 1 or not p.isalpha()):
            total += SPOKEN[low]
        elif 1 < len(p) <= 4 and p.isupper():             # betűszó: TV, BKK
            total += 2 * len(p)
        else:
            total += len(p)
    return max(1, total)


def word_pause(word, nxt="", sentence_end=False):
    """A szó utáni szünet betűben."""
    core = word.rstrip(CLOSERS)
    if sentence_end:
        return PAUSE["."]
    if not core or core[-1] == "." or core[-1] not in PAUSE:
        return 0
    return PAUSE[core[-1]] if nxt else 0


# ------------------------------------------------------------------ csendek a hangban
def find_silences(samples, rate):
    """(teljes hossz, [(kezdet, vég)]) – egycsatornás 16 bites minták; a hangos részhez mért csendek."""
    step = max(1, int(rate * STEP_S))
    dur = len(samples) / rate
    levels = [sum(map(abs, samples[i:i + step])) / step for i in range(0, len(samples) - step + 1, step)]
    if not levels:
        return dur, []
    loud = sorted(levels)[int(len(levels) * 0.9)]
    limit = max(8.0, loud * 0.05)
    out, start = [], None
    for i, v in enumerate(levels + [math.inf]):
        if v < limit:
            if start is None:
                start = i
        elif start is not None:
            a, b = start * step / rate, i * step / rate
            if out and a - out[-1][1] < 0.03:              # egy-egy kattanás nem szakítja meg
                out[-1] = (out[-1][0], b)
            else:
                out.append((a, b))
            start = None
    out = [(a, b if b < dur - 2 * STEP_S else dur) for a, b in out if b - a >= MIN_SILENCE_S]
    if len(out) > MAX_SILENCES:
        keep = sorted(sorted(out, key=lambda s: s[0] - s[1])[:MAX_SILENCES])
        out = keep
    return round(dur, 3), [(round(a, 3), round(b, 3)) for a, b in out]


class _Speech:
    """A hang a csendek nélkül: átszámítás a beszéddel töltött idő és a valódi idő között."""

    def __init__(self, dur, silences):
        inner = [(max(0.0, a), min(dur, b)) for a, b in silences if b > a and a < dur]
        self.start = inner[0][1] if inner and inner[0][0] <= 0.02 else 0.0
        self.end = inner[-1][0] if inner and inner[-1][1] >= dur - 0.02 and inner[-1][0] > self.start else dur
        self.gaps = [(a, b) for a, b in inner if a > self.start and b < self.end]
        self.spoken_at = []                               # a csend kezdetéig elhangzott beszéd
        quiet = 0.0
        for a, b in self.gaps:
            self.spoken_at.append(a - self.start - quiet)
            quiet += b - a
        self.total = max(0.0, self.end - self.start - quiet)

    def real(self, spoken):
        """A valódi idő, amikor `spoken` másodpercnyi beszéd már elhangzott (a csend utáni pillanat)."""
        k = bisect.bisect_right(self.spoken_at, spoken + 1e-6)
        return self.start + spoken + sum(b - a for a, b in self.gaps[:k])


# ------------------------------------------------------------------ szavak ideje
def _letters(words):
    return [word_letters(w) for w, _brk in words]


def estimate(words, sents):
    """A szavak kezdete a hang ismerete nélkül, másodpercben a megszólalástól."""
    ends = {b - 1 for _a, b in sents}
    out, t = [], 0.0
    for i, (w, _brk) in enumerate(words):
        out.append(t / CHARS_PER_S)
        nxt = words[i + 1][0] if i + 1 < len(words) else ""
        t += word_letters(w) + 1 + word_pause(w, nxt, i in ends)
    return out


def _anchor(sent_letters, sp):
    """A mondatvégekhez illő csendek: [csend sorszáma vagy None] a legutolsó mondat kivételével.

    Két horgony közt a beszéd hossza (csendek nélkül) a kimondott betűkével arányos; a hosszabb csend
    hihetőbb mondatvég. Dinamikus programozás: a legolcsóbb párosítás, amelyben kimaradhat mondatvég."""
    n, total = len(sent_letters), sum(sent_letters)
    cum = [0]
    for v in sent_letters:
        cum.append(cum[-1] + v)
    rate = sp.total / total

    def fit(letters, spoken):
        if spoken <= 0:
            return math.inf
        x = math.log(spoken / (letters * rate)) / (0.12 + 0.7 / math.sqrt(letters))
        return x * x

    skip_cost, max_skip = 3.0, 3
    # best[i]: {csend: (költség, előző mondatvég, előző csend)}; i = hány mondat ért véget
    best = [{-1: (0.0, None, None)}] + [{} for _ in range(n)]
    for i in range(1, n + 1):
        for p in range(max(0, i - 1 - max_skip), i):
            letters, skipped = cum[i] - cum[p], (i - p - 1) * skip_cost
            for g, (cost, _pi, _pg) in best[p].items():
                at = sp.spoken_at[g] if g >= 0 else 0.0
                if i == n:
                    cands = [(len(sp.gaps), sp.total, 0.0)]
                else:
                    lo = bisect.bisect_left(sp.spoken_at, at + 0.4 * letters * rate, g + 1)
                    hi = bisect.bisect_right(sp.spoken_at, at + 2.5 * letters * rate, lo)
                    cands = [(k, sp.spoken_at[k], 3.0 * min(sp.gaps[k][1] - sp.gaps[k][0], 0.8)) for k in range(lo, hi)]
                for k, upto, bonus in cands:
                    c = cost + skipped + fit(letters, upto - at) - bonus
                    if k not in best[i] or c < best[i][k][0]:
                        best[i][k] = (c, p, g)
    out = [None] * (n - 1)
    end = best[n].get(len(sp.gaps))
    if end is None:
        return out
    _c, i, g = end
    while i:
        out[i - 1] = g
        _c, i, g = best[i][g]
    return out


def align(words, sents, dur, silences):
    """A szavak kezdete a hang valódi hossza és csendjei alapján (mp a hang elejétől)."""
    sp = _Speech(float(dur), silences)
    if not words or sp.total < 0.05:
        return estimate(words, sents)
    letters = _letters(words)
    per_sent = [sum(letters[a:b]) for a, b in sents]
    anchors = _anchor(per_sent, sp) + [len(sp.gaps)]
    out, i, at = [0.0] * len(words), 0, 0.0
    while i < len(sents):
        # a következő horgonyig tartó mondatok együtt osztoznak a köztük lévő beszéden
        j = next(k for k in range(i, len(sents)) if anchors[k] is not None)
        upto = sp.spoken_at[anchors[j]] if anchors[j] < len(sp.gaps) else sp.total
        a, b = sents[i][0], sents[j][1]
        total, done = sum(letters[a:b]), 0
        for w in range(a, b):
            out[w] = sp.real(at + (upto - at) * done / total)
            done += letters[w]
        i, at = j + 1, upto
    return out


# ------------------------------------------------------------------ haladás
class Follower:
    """Hol tart a felolvasás: hány szó hangzott már el. Csak előre halad."""

    def __init__(self, text, clock):
        self.clock = clock
        self.words = split_words(text)
        self.sents = sentences(self.words)
        self.starts = estimate(self.words, self.sents)
        self.lit = 0
        self._pos, self._at, self._paused = 0.0, clock(), False
        self._step_at = -math.inf

    def position(self):
        return self._pos if self._paused else self._pos + self.clock() - self._at

    def sync(self, pos, at, paused):
        """A hang valódi állása: az `at` pillanatban `pos` másodpercnél járt."""
        self._pos, self._at, self._paused = pos, at, bool(paused)

    def set_audio(self, dur, silences):
        self.starts = align(self.words, self.sents, dur, silences)

    def advance(self):
        """Meggyújtja az esedékes szavakat. Visszaadja, hány másodperc múlva kell újra hívni (None: nem kell)."""
        now, pos = self.clock(), self.position()
        due = bisect.bisect_right(self.starts, pos + 0.005)
        if due > self.lit + 1:
            # Lemaradásnál a mostani mondat elejére ugrik, azon belül gyorsan, szavanként ér utol
            first = next((a for a, b in self.sents if a < due <= b), 0)
            if first > self.lit:
                self.lit = first + 1
                self._step_at = now
            elif now - self._step_at >= CATCH_UP_S - 0.002:
                self.lit += 1
                self._step_at = now
            if self.lit < due:
                return CATCH_UP_S
        elif due > self.lit:
            self.lit = due
            self._step_at = now
        if self.lit >= len(self.words) or self._paused:
            return None
        return max(0.01, self.starts[self.lit] - pos)


# ------------------------------------------------------------------ oldalak
def split_to_fit(words, sent, fits):
    """Egy mondat felbontása úgy, hogy minden darabja kiférjen: vesszőnél, ha nincs jó helyen, szóköznél."""
    a, b = sent
    if b - a < 2 or fits(a, b):
        return [(a, b)]
    size = [len(w) + 1 for w, _brk in words[a:b]]
    total, done, spots = sum(size), 0, []
    for i in range(a, b - 1):
        done += size[i - a]
        off = abs(done / total - 0.5)
        comma = words[i][0].rstrip(CLOSERS)[-1:] in tuple(",;:–—")
        spots.append((0 if comma and off <= 0.25 else 1, off, i + 1))
    cut = min(spots)[2]
    return split_to_fit(words, (a, cut), fits) + split_to_fit(words, (cut, b), fits)


def pages(words, sents, fits):
    return [p for s in sents for p in split_to_fit(words, s, fits)]


def page_at(pgs, lit):
    """Az oldal, amelyen az utoljára kimondott szó van."""
    return next((p for p in pgs if lit <= p[1]), pgs[-1])


def join(words, a, b):
    """A szavak egyetlen szövegként, és a szavak helye benne (UTF-8 bájtban, ahogy a Pango kéri)."""
    out, spans, n = [], [], 0
    for i in range(a, b):
        w, brk = words[i]
        if i > a:
            out.append("\n" if brk else " ")
            n += 1
        size = len(w.encode("utf-8"))
        spans.append((n, n + size))
        out.append(w)
        n += size
    return "".join(out), spans
