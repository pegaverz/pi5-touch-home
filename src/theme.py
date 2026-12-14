#!/usr/bin/env python3
"""Pi5 Touch Home – közös színséma és kiemelőszín (ACCENT).

A háttérszín a valódi napállást követi (éjjel sötétkék, nappal hűvös világosszürke),
a keret és a dokk sötét (#0b0f14). Az ACCENT kiemelőszín minden kiválasztott / aktív
állapothoz közös (hangkimenet, ventilátor, órajel, felbontás, kapcsolók, aktív elemek),
és egyértelműen elkülönül az időzítő narancsától (COIL), a figyelmeztető sárgától (WARN)
és a veszély-pirostól.

Teszteléshez / választáshoz: PTH_ACCENT=slate_blue | teal | sage
"""
import os

# Három napállás-kompatibilis kiemelőszín-változat: (nappali_bg, éjszakai_bg, magyar_név)
ACCENT_PRESETS = {
    "sage": ("#236b4e", "#2d8662", "Zsályazöld (alapértelmezett)"),
    "slate_blue": ("#1d5fa7", "#2e78cc", "Palakék"),
    "teal": ("#0f6e78", "#188894", "Mély türkiz"),
}

DEFAULT_ACCENT = "sage"

COIL = "#ff5b1f"          # időzítő: forró főzőlap narancs
WARN = "#ffcc00"          # táp figyelmeztetés sárga
DOT_LINUX = "#e03e2d"     # frissítés pötty: Linux frissítés elérhető (piros)
DOT_APP = "#2eb85c"       # frissítés pötty: új pi5-touch-home verzió (zöld)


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


def accent_colors(light, preset=None):
    """Visszaadja: (accent_bg, accent_fg, accent_press) a nappali/éjszakai módhoz."""
    key = preset or os.environ.get("PTH_ACCENT") or DEFAULT_ACCENT
    if key not in ACCENT_PRESETS:
        key = DEFAULT_ACCENT
    day_bg, night_bg, _name = ACCENT_PRESETS[key]
    bg = day_bg if light else night_bg
    # Magas kontrasztú szövegszín az accent gombokon
    fg = "#090e16" if _luminance(bg) > 0.42 else "#f5f8fb"
    press = mix(bg, "#000000" if light else "#ffffff", 0.16)
    return bg, fg, press


def build_palette(ground, preset=None):
    """Teljes dinamikus CSS paletta a napállás szerinti háttérszínből."""
    light = _luminance(ground) > 0.28
    fg = "#0d131a" if light else "#e8edf2"
    accent, accent_fg, accent_press = accent_colors(light, preset)
    return dict(
        ground=ground,
        fg=fg,
        dim=mix(fg, ground, 0.42),
        block=mix(ground, fg, 0.07),
        press=mix(ground, fg, 0.18),
        line=mix(ground, fg, 0.22),
        accent=accent,
        accent_fg=accent_fg,
        accent_press=accent_press,
        warn=WARN,
        coil=COIL,
        danger=mix(ground, "#c0392b", 0.78),
        danger_fg="#f5f8fb",
        dot_linux=DOT_LINUX,
        dot_app=DOT_APP,
    )
