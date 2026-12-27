#!/usr/bin/env python3
"""Pi5 Touch Home – az alsó sáv gombjainak helye, GTK nélkül.

Egyetlen számítás: ebből rajzol és ebből érzékel a sáv (bar.py), és a kész helyeket a sáv küldi el a Kezdőlapnak, amely
ezekből növeszti ki az Otthon ablakot és igazítja a gyorspanelt. Más sehol nem számol gombhelyet.

A közép (`middle`) elemei egy csoportban, a képernyő közepén állnak; ha egy szélső csoport odáig ér, a mellette maradó
helyre csúsznak. Több elem is lehet benne: az appok ikonjai ide kerülnek majd.
"""
from collections import namedtuple

import design as pth_design

NAV = ("back", "home", "switcher")          # ebben a sorrendben, egy közös buborékban
SIDES = {                                   # (bal szél, jobb szél)
    "right": (("ha",), ("nav", "kb", "status")),
    "left": (("nav",), ("kb", "ha", "status")),
}
# Az állapot-buborék részei, dp
PAD, ICON, ICON_GAP, DOT, TIME_W = 16, 22, 10, 8, 47

# bubbles: név → (x, y, szélesség, magasság); zones: [(gomb, bal, jobb)], a sáv teljes magasságában
Layout = namedtuple("Layout", "bubbles zones width")


def status_width(factor, icons, dot=0.0, time_w=None):
    """Az állapot-buborék szélessége képpontban. `icons`: hány ikonnyi hely nyitott, mozgás közben tört is lehet;
    `dot`: ugyanez a frissítés pöttyére; `time_w`: az idő mért szélessége."""
    return ((2 * PAD + icons * (ICON + ICON_GAP) + dot * (DOT + ICON_GAP)) * factor
            + (TIME_W * factor if time_w is None else time_w))


def compute(width, bar_h, factor, mode="right", ha=False, status_w=None, nav=True, middle=("apps",)):
    """A sáv elrendezése `width` széles képernyőn. `factor`: dp → képpont; `nav`: a navigációs gombok nélkül a
    helyük is eltűnik; `ha`: van-e Otthon gomb."""
    def px(v):
        return max(1, int(v * factor + 0.5))
    size = pth_design.SIZE
    gap, edge, h = px(size["bb_gap"]), px(size["bb_edge"]), min(px(size["bb_h"]), bar_h)
    wide = {"ha": px(size["wb_ha_w"]), "nav": 3 * px(size["bb_nav"]),
            "status": status_width(factor, 1) if status_w is None else status_w}
    there = {"ha": ha, "nav": nav}
    left, right = ([n for n in side if there.get(n, True)] for side in SIDES["left" if mode == "left" else "right"])

    def span(names):
        return sum(wide.get(n, px(size["bb_one"])) for n in names) + gap * max(0, len(names) - 1)
    lo, hi = edge, width - edge - span(right)
    after_left = lo + span(left) + gap if left else edge
    x = (width - span(middle)) / 2
    x = max(after_left, min(x, hi - gap - span(middle)))
    y, bubbles = (bar_h - h) // 2, {}
    for start, names in ((lo, left), (x, middle), (hi, right)):
        for n in names:
            w = wide.get(n, px(size["bb_one"]))
            bubbles[n] = (round(start), y, round(start + w) - round(start), h)
            start += w + gap
    return Layout(bubbles, _zones(bubbles, width, gap, edge), width)


def _zones(bubbles, width, gap, edge):
    """Az érintési helyek: a szomszédok a köztük lévő rés felét kapják, a szabad oldalon a rés szélességéig nyúlnak ki.
    A képernyő széléhez legközelebbi gomb a szélig ér."""
    cells = []
    for name, (x, _y, w, _h) in sorted(bubbles.items(), key=lambda it: it[1][0]):
        if name == "nav":
            cells += [(n, x + w * i / 3, x + w * (i + 1) / 3) for i, n in enumerate(NAV)]
        else:
            cells.append((name, x, x + w))
    out = []
    for i, (name, a, b) in enumerate(cells):
        before = cells[i - 1][2] if i else 0
        after = cells[i + 1][1] if i + 1 < len(cells) else width
        reach = edge if not i else gap
        a -= min((a - before) / 2 if i else a, reach)
        reach = edge if i + 1 == len(cells) else gap
        b += min((after - b) / 2 if i + 1 < len(cells) else width - b, reach)
        out.append((name, round(a), round(b)))
    return out


def button_at(layout, x):
    """Melyik gombé az `x` képpont, vagy None a sáv üres részén."""
    return next((n for n, a, b in layout.zones if a <= x < b), None)


def gaps(layout):
    """A sáv üres részei: [(bal, jobb)]; pontosan ott, ahol a `button_at` None."""
    out, pos = [], 0
    for _n, a, b in layout.zones:
        if a > pos:
            out.append((pos, a))
        pos = b
    if pos < layout.width:
        out.append((pos, layout.width))
    return out


def pack(layout):
    return {"bubbles": {k: list(v) for k, v in layout.bubbles.items()}, "zones": [list(z) for z in layout.zones],
            "width": layout.width}


def unpack(data):
    """A `pack` párja; hibás adatra None."""
    try:
        return Layout({str(k): tuple(int(n) for n in v) for k, v in data["bubbles"].items()},
                      [(str(n), int(a), int(b)) for n, a, b in data["zones"]], int(data["width"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
