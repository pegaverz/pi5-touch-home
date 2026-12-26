#!/usr/bin/env python3
"""Pi5 Touch Home – a jelzőszínek és a színszámítás. A felület színei: design.py.

A jelzőszínek (időzítő, figyelmeztetés, veszély) elkülönülnek a bekapcsolt elemek meleg fényétől (design.palette, `on`).
"""

COIL = "#ff5b1f"          # időzítő: forró főzőlap narancs
WARN = "#ffe600"          # figyelmeztetés (táp, nyitva maradt ajtó, megerősítés): citromsárga, sötét kerettel
DOT_LINUX = "#e03e2d"     # frissítés pötty: Linux frissítés elérhető (piros)


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _hex(c):
    return "#" + "".join(f"{round(max(0, min(1, v)) * 255):02x}" for v in c)


def mix(a, b, t):
    a, b = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * t for x, y in zip(a, b, strict=True)))


def luminance(h):
    return _luminance(h)


def _luminance(h):
    def ch(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
