#!/usr/bin/env python3
"""Pi5 Touch Home – a választható kiemelőszínek, a jelzőszínek és a színszámítás. A felület színei: design.py."""
import math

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

# Az Otthon ablak világító csempéi (home_color.py). A lámpa fehérje: színhőmérséklet, gyenge és teljes fényerőn; köztük
# átmenet, a széleken túl a szélső érték. A színhőmérsékletet nem jelentő lámpa a WARM_K sora.
WARM_K = 2700
WHITES = (
    (2000, "#d07a34", "#ffbe78"),
    (WARM_K, "#da9648", "#ffda9c"),
    (3300, "#d6a868", "#ffe6bd"),
    (4200, "#d0b78a", "#fae8c4"),
    (5200, "#aebccb", "#e6f0fb"),
    (6500, "#8fb2e0", "#cfe3ff"),
)
# A klíma, fűtés, termosztát üzemmódjai; `auto`: automata, ha nem tudni, épp mit csinál
CLIMATE = {"cool": "#6db4f2", "heat": "#f58a62", "dry": "#5fc9b8", "fan_only": "#b4bfcb", "auto": "#b3a6ee"}
READABLE = 4.6            # a szöveg legkisebb kontrasztja a színes csempén (4,5 fölött, a kerekítés miatt)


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


# ------------------------------------------------------------------ szemre egyenletes színek (OKLab, OKLCH)
def _linear(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _gamma(v):
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def to_lab(rgb):
    """OKLab (világosság 0–1, a, b) egy (r, g, b) hármasból (0–255)."""
    r, g, b = (_linear(v / 255) for v in rgb)
    q, m, s = (math.cbrt(v) for v in (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b,
                                      0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b,
                                      0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b))
    return (0.2104542553 * q + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * q - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * q + 0.7827717662 * m - 0.8086757660 * s)


def from_lab(light, a, b):
    """(r, g, b) 0–255; ami a kijelzőn nem mutatható meg, annak a telítettsége csökken, a színezete marad."""
    def raw(k):
        q, m, s = (v ** 3 for v in (light + 0.3963377774 * a * k + 0.2158037573 * b * k,
                                    light - 0.1055613458 * a * k - 0.0638541728 * b * k,
                                    light - 0.0894841775 * a * k - 1.2914855480 * b * k))
        return (4.0767416621 * q - 3.3077115913 * m + 0.2309699292 * s,
                -1.2684380046 * q + 2.6097574011 * m - 0.3413193965 * s,
                -0.0041960863 * q - 0.7034186147 * m + 1.7076147010 * s)
    lo, hi = 0.0, 1.0
    if not all(-0.0005 <= v <= 1.0005 for v in raw(1.0)):
        for _ in range(12):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if all(0.0 <= v <= 1.0 for v in raw(mid)) else (lo, mid)
    else:
        lo = 1.0
    return tuple(255 * _gamma(max(0.0, min(1.0, v))) for v in raw(lo))


def to_lch(rgb):
    """OKLCH: világosság, króma, színezet (fok)."""
    light, a, b = to_lab(rgb)
    return light, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360


def from_lch(light, chroma, hue):
    h = math.radians(hue)
    return from_lab(light, chroma * math.cos(h), chroma * math.sin(h))


def rgb(h):
    """(r, g, b) 0–255 egy „#rrggbb” színből."""
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def hexa(c):
    return _hex(tuple(v / 255 for v in c))


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


INK, INK_DIM = "#241302", "#4a2b06"      # a szöveg és a halványabb szöveg a meleg fehér csempén
INK_LIGHT, INK_LIGHT_DIM = "#ffffff", "#ffe2df"  # a szöveg a mély piros csempén
INK_DEEP_DARK = "#000000"                # a piros-narancs átmenet keskeny sávjában, ahol más szín < 4,5:1
INK_HUE_STEP, NEUTRAL = 40, 0.035        # a színezet lépése; ekkora króma alatt a szín szürkének számít


def _dark_ink(color):
    _light, chroma, hue = to_lch(rgb(color))
    (l0, c0, base), (l1, c1, _h) = to_lch(rgb(INK)), to_lch(rgb(INK_DIM))
    step = round((hue - base) / INK_HUE_STEP) % (360 // INK_HUE_STEP)
    grey = chroma < NEUTRAL
    if step == 0 and not grey:
        return INK, INK_DIM, chroma, hue
    k = 0.4 if grey else 1.0
    fg, dim = (hexa(from_lch(li, c * k, base + step * INK_HUE_STEP)) for li, c in ((l0, c0), (l1, c1)))
    return fg, dim, chroma, hue


def ink(color):
    """(szöveg, halványabb szöveg) egy világító csempére: a színének nagyon sötét változata (mély
    pirosnál fehér). A színezet lépcsős, így folyamatosan változó fénynél is csak néhány tucat
    szín, és ugyanannyi ikonkép készül belőlük."""
    fg, dim, _chroma, _hue = _dark_ink(color)
    if contrast(fg, color) < READABLE:
        if contrast(INK_LIGHT, color) >= 4.5:
            dim_l = next((c for c in (INK_LIGHT_DIM, mix(INK_LIGHT_DIM, INK_LIGHT, 0.5))
                          if contrast(c, color) >= 4.5), INK_LIGHT)
            return INK_LIGHT, dim_l
        if contrast(fg, color) < 4.5:
            return INK_DEEP_DARK, INK_DEEP_DARK
    return fg, next((c for c in (dim, mix(dim, fg, 0.5)) if contrast(c, color) >= READABLE), fg)


def readable(color):
    """Az (r, g, b) szín, amennyivel kell, annyival világosabban, hogy a sötét szövege olvasható legyen rajta."""
    light, chroma, hue = to_lch(color)
    while light < 1.0 and contrast(_dark_ink(hexa(color))[0], hexa(color)) < READABLE:
        light += 0.01
        color = from_lch(light, chroma, hue)
    return color
