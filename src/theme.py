#!/usr/bin/env python3
"""Pi5 Touch Home – a választható kiemelőszínek, a jelzőszínek és a színszámítás. A felület színei: design.py."""

# A kiemelés: ami aktív, kiválasztott vagy be van kapcsolva. Új szín: egy új sor, mást nem kell hozzá írni
# (a kontrasztját a test_design.py ellenőrzi).
ACCENTS = (
    # kulcs, név, nappal (kitöltés, szöveg rajta), este (ugyanez)
    ("mono", "Fekete-fehér", ("#15181b", "#ffffff"), ("#f2f4f5", "#111416")),
    ("bordeaux", "Bordó", ("#861c2c", "#ffffff"), ("#c0405a", "#ffffff")),
    ("cobalt", "Kobalt", ("#2f49f5", "#ffffff"), ("#4b62f7", "#ffffff")),
    ("petrol", "Petrol", ("#0b5f66", "#ffffff"), ("#17808a", "#ffffff")),
    ("plum", "Szilva", ("#5f2a78", "#ffffff"), ("#9352b5", "#ffffff")),
)
ACCENT_KEYS = tuple(row[0] for row in ACCENTS)
DEFAULT_ACCENT = ACCENT_KEYS[0]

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
