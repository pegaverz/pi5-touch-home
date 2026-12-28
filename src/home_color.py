#!/usr/bin/env python3
"""Pi5 Touch Home – a bekapcsolt eszköz színe az Otthon ablakban (GTK nélkül).

Egyetlen függvény, a `tone()` adja a csempének, a részletablaknak és a függőleges csúszkának is: a lámpa a valódi színét,
a klíma az üzemmódjáét, minden más a gazda kiemelőszínét kapja. A színek táblázata és a színszámítás: theme.py.
"""
import functools
import math
from collections import namedtuple

import ha_text
import theme

MAX_CHROMA = 0.21              # a rikító színes fény ennyire fogható vissza
WEAK = 0.78                    # a színes fény ereje a leggyengébb fényerőn
RED_LIGHT = 0.53               # a piros lámpa világossága (valódi piros, fehér szöveggel olvasható)
RED_TOP = 0.18                 # mély piroson visszafogottabb felső fény, hogy ne rózsaszínesedjen
WAITING = 0.82                 # az éppen nem dolgozó klíma ereje
PASTEL = 25                    # ennél kisebb telítettségű (%) színes fény a hideg fehérbe megy át
FAR_HUE = 45                   # ennél nagyobb színezet-eltérésnél a csoport nem kever, hanem a legerősebb lámpáját mutatja
TOP = 0.55                     # a felső fény: a csempe teljes erejű színe ennyi fehérrel
ACTIONS = {"cooling": "cool", "heating": "heat", "preheating": "heat", "defrosting": "heat", "drying": "dry", "fan": "fan_only"}

# rgb: a felület színe (0–255); shine: a fentről ráeső fehér fény ereje (0–1); fg, dim: a szöveg és az ikonok színe
Tone = namedtuple("Tone", "rgb shine fg dim")


def _lerp(a, b, t):
    return tuple(p + (q - p) * t for p, q in zip(a, b, strict=True))


def _shine(rgb, full, top=TOP):
    """Mekkora fehér fény adja a felületen a `full` szín világos változatát."""
    room = [255 - v for v in rgb]
    want = [f + (255 - f) * top - v for f, v in zip(full, rgb, strict=True)]
    size = sum(r * r for r in room)
    return max(0.0, min(1.0, sum(w * r for w, r in zip(want, room, strict=True)) / size)) if size else 0.0


@functools.lru_cache(maxsize=256)
def _white(kelvin):
    """Egy fehér lámpa színe gyenge és teljes fényerőn."""
    rows = [(k, theme.rgb(low), theme.rgb(full)) for k, low, full in theme.WHITES]
    if kelvin <= rows[0][0]:
        return rows[0][1:]
    for (a, *ca), (b, *cb) in zip(rows, rows[1:], strict=False):
        if kelvin <= b:
            t = (kelvin - a) / (b - a)
            return tuple(_lerp(x, y, t) for x, y in zip(ca, cb, strict=True))
    return rows[-1][1:]


@functools.lru_cache(maxsize=256)
def _colored(hue, sat):
    """Egy színes fényre állított lámpa színe gyenge és teljes fényerőn."""
    own = ha_text.hs_rgb(hue, sat)
    if sat < PASTEL:
        own = _lerp(theme.rgb(theme.WHITES[-1][2]), own, sat / PASTEL)
    light, chroma, h = theme.to_lch(own)
    h_deg = hue % 360
    if sat >= 55 and (h_deg <= 14 or h_deg >= 346):
        full = theme.from_lch(min(light, RED_LIGHT), min(chroma, MAX_CHROMA), h)
        return tuple(v * WEAK for v in full), full
    full = theme.readable(theme.from_lch(light, min(chroma, MAX_CHROMA), h))
    return theme.readable(tuple(v * WEAK for v in full)), full


def _lamp(d):
    """Egy lámpa színe a gyenge és a teljes fényerőn, a fényereje nélkül."""
    if d.get("hs"):
        return _colored(*(round(v) for v in d["hs"]))
    return _white(d.get("kelvin") or theme.WARM_K)


def _group(lit):
    """Az égő lámpák fényerővel súlyozott közös színe; ha a színezetük nagyon eltér, a legerősebbé."""
    weights = [max(0.01, ha_text.level_share(m)) for m in lit]
    total = sum(weights)
    if not any(m.get("hs") for m in lit):            # a szem a mired-skálát érzi egyenletesnek
        return _white(round(total / sum(w / (m.get("kelvin") or theme.WARM_K) for m, w in zip(lit, weights, strict=True))))
    ends = [_lamp(m) for m in lit]
    looks = [theme.to_lch(full) for _low, full in ends]
    top = max(range(len(lit)), key=lambda i: (weights[i], looks[i][1]))
    for _light, chroma, hue in looks:
        away = abs((hue - looks[top][2] + 180) % 360 - 180)
        if away > FAR_HUE and min(chroma, looks[top][1]) > theme.NEUTRAL:
            return ends[top]
    return tuple(theme.readable(theme.from_lab(*(sum(w * v for w, v in zip(weights, axis, strict=True)) / total
                                                 for axis in zip(*(theme.to_lab(e[i]) for e in ends), strict=True)))) for i in (0, 1))


def climate_mode(d):
    """A klíma színének kulcsa (theme.CLIMATE): az üzemmódé; automatánál azé, amit épp csinál."""
    if d["state"] in theme.CLIMATE and d["state"] != "auto":
        return d["state"]
    return ACTIONS.get(d.get("action"), "auto")


def _made(rgb, full):
    fg, dim = theme.ink(theme.hexa(rgb))
    top = RED_TOP if fg == theme.INK_LIGHT else TOP
    return Tone(tuple(rgb), _shine(rgb, full, top), fg, dim)


def tone(d, pal, share=None):
    """Egy bekapcsolt eszköz színe. `share`: a lámpa fényereje (0–1) a mostani helyett (a csúszkán húzott érték)."""
    if d["kind"] == "light":
        lit = [m for m in d["members"] if m["on"] and m["kind"] == "light"]
        low, full = _group(lit) if lit else _lamp(d)
        return _made(_lerp(low, full, ha_text.light_share(d) if share is None else share), full)
    if d["kind"] == "climate":
        full = theme.rgb(theme.CLIMATE[climate_mode(d)])
        return _made(tuple(v * WAITING for v in full) if ha_text.waiting(d) else full, full)
    return Tone(theme.rgb(pal["on"]), 0.0, pal["on_fg"], pal["on_dim"])


def distance(a, b):
    """Két szín legnagyobb eltérése egy színcsatornán (0–255)."""
    return max(math.fabs(p - q) for p, q in zip(a, b, strict=True))
