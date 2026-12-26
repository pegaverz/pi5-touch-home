#!/usr/bin/env python3
"""Pi5 Touch Home – az appsor méretei, dp-ben. GTK nélkül importálható."""
from dataclasses import dataclass

CELL, LEAST_GAP, MARGIN = 104, 4, 16    # egy app helye, a köztük lévő legkisebb hely, és a sor széle
ROOM = 92                               # ennél keskenyebb helyen a név is kisebb
ICON_GAP = 10                           # az ikon és a név közt


@dataclass(frozen=True)
class Row:
    icon: int           # az ikon oldala
    gap: float          # két app helye közt
    cell: float         # egy app helye
    text: int           # a név betűje
    top: int            # az ikon fölött: minden méretnél ugyanott áll az alja
    height: int         # az egész sor; nem függ az appok számától, így a widgetek rácsa sem


def row(apps, width, tight=False):
    """`apps`: ennyi app van (az „Összes app” nélkül), `width`: a képernyő szélessége, `tight`: alacsony a hely."""
    big = 60 if tight else 72
    icon, gap = (big, 44) if apps <= 6 else (min(big, 64), 26) if apps <= 9 else (min(big, 56), 26)
    n = apps + 1
    room = width - 2 * MARGIN
    cell = CELL
    if n * cell + (n - 1) * gap > room:                 # előbb az appok helye szűkül, aztán a köztük lévő, végül megint az appoké
        cell = max(ROOM, (room - (n - 1) * gap) / n)
        gap = max(LEAST_GAP, min(gap, (room - n * cell) / (n - 1)))
        cell = min(cell, (room - (n - 1) * gap) / n)
    text = 15 if apps <= 6 else 14
    return Row(icon, gap, cell, text if cell >= ROOM else 12, big - icon, big + (50 if tight else 62))


def radius(icon):
    """Az ikon sarka az ikon méretéből (ugyanabban a mértékegységben)."""
    return 0.31 * icon
