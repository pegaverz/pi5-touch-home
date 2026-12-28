#!/usr/bin/env python3
"""Pi5 Touch Home – az Égbolt háttér számai: mikor más az ég, és mit kap az óra jelenete. GTK nélkül importálható."""
from widget_scene import VALUES, mix, sky, smooth

CHANGE = 3 / 255                # ekkora színkülönbség már látszik: ennyinél készül új kép
COARSE_PX = 60_000              # a sietős, kisebb kép képpontjai: a képkészítőnek egy-két lépés
SUN_X = 0.24                    # a dombok fénye innen jön (a nap maga nincs a képen)
SHADE = (0.010, 0.014, 0.026)   # a legközelebbi domb sötétje, mint a jelenetben


def look(al):
    """Az ég, ahogy a szem látja: fent és lent a színe, a csillagok és a tejút erőssége, és hogy nappal van-e."""
    return (*sky(0.0, al), *sky(1.0, al), 0.35 * smooth(-3, -10, al), 0.2 * smooth(-2, -8, al), 0.02 * (al > -3))


def apart(a, b):
    """Két ég legnagyobb különbsége (0–1)."""
    return max(abs(x - y) for x, y in zip(a, b, strict=True))


def values(al, ground):
    """Az óra jelenetének számai: derült ég, égitest és felirat nélkül. `ground`: a látóhatár a magasság arányában."""
    v = [al, SUN_X, -3.0, float(al > -3), ground, 0.01, 0.0, *[-99.0] * 4, 1.0]
    return tuple(v + [0.0] * (VALUES - len(v)))


LOW = 0.93


def horizon(height, row):
    """A látóhatár helye: az appsor (`row`) teteje fölött egy hajszállal, hogy az ikonok a dombokon álljanak. Dp.
    Appsor nélkül (`row` = 0, az appok az alsó sávon vannak) a widgetek alatt csak a dombok teteje látszik."""
    if not row:
        return LOW
    return max(0.72, min(0.86, 1.0 - row / height + 0.012)) if height > row else 0.81


def coarse_scale(w, h):
    return min(1.0, (COARSE_PX / (w * h)) ** 0.5)


def column(al, ground, rows=256):
    """Egy képpont széles RGBA oszlop: az ég átmenete és alatta a dombok sötétje."""
    out = bytearray()
    low = sky(1.0, al)
    for i in range(rows):
        u = (i + 0.5) / rows
        c = sky(u / ground, al) if u < ground else mix(tuple(0.38 * v for v in low), SHADE, min(1.0, 0.3 + 3 * (u - ground)))
        out += bytes(round(255 * v) for v in c) + b"\xff"
    return bytes(out)
