#!/usr/bin/env python3
"""Pi5 Touch Home – dizájnrendszer (v0.3): tokenek, paletták, téma és CSS.

GTK nélkül is importálható (a tiszta függvényeit a tests/unit/test_design.py ellenőrzi);
a GTK-elemek a ds.py-ban vannak. Leírás és indoklás: docs/DESIGN.md.

Mértékegység: dp = képpont 1280×720-as kijelzőn, 100%-os felületméretnél. A launcher
UI_SCALE-je FullHD-hoz viszonyít (1280-nál 0,667), ezért a CSS-ben és a kódban
dp × UI_SCALE × 1,5 lesz a valódi képpont – így FullHD-n is ugyanakkora a fizikai méret.
"""
import re

import theme as pth_theme

FONT = "Ubuntu Sans"          # változó betűtípus (wdth 75–100, wght 100–800), fonts-ubuntu
MONO = "Ubuntu Sans Mono"     # csak gépi szövegekhez (parancs, IP, ujjlenyomat)

# ---------------------------------------------------------------- tokenek (dp)
TYPE = {
    # név: (méret, súly, keskeny) – arány ~1,2 a 17-es törzsszöveg körül
    "title": (34, 700, True),       # kategória- és aloldalcím (a kezdőlap órájának hangja)
    "value_big": (26, 700, True),   # csúszka értéke (pl. 100%)
    "rail_title": (24, 700, True),  # „Beállítások” a sáv tetején
    "row": (17, 400, False),        # listasor címe
    "rail": (17, 500, False),       # kategória neve
    "value": (17, 500, False),      # sor jobb oldali értéke (táblázatos számjegyek)
    "button": (16, 600, False),
    "section": (15, 600, False),    # szakaszcím: mondatkezdő, nem csupa nagybetű
    "sub": (14, 400, False),        # sor alcíme, megjegyzés, állapotsor
    "rail_sub": (13, 400, False),   # kategória élő összefoglalója
}
SPACE = (2, 4, 8, 12, 16, 20, 24, 32, 40)
SIZE = {
    "touch": 44,          # legkisebb érintési cél
    "row": 52,            # egysoros listasor
    "row2": 60,           # listasor alcímmel
    "button": 44,
    "rail": 296,          # kategóriasáv szélessége
    "rail_item": 58,
    "rail_head": 64,
    "sheet_pad_x": 32,
    "sheet_pad_top": 18,
    "content_max": 760,   # a tartalomoszlop legnagyobb szélessége (sorhossz)
    "switch_w": 52,
    "switch_h": 30,
    "seg": 14,            # főzőlap-csúszka szegmense
    "seg_cur": 30,        # az aktuális fokozat szegmense
    "seg_gap": 3,
    "level": 44,          # a csúszka érintési sávja
    "plate_gap": 1,       # sorok közti rés (a lap színe látszik át)
}
RADIUS = {
    "surface": 0,         # lap, sáv, sorlemez: építészeti felület, mint a kezdőlap csempéi
    "control": 4,         # amit ujjal nyomsz: gomb, kapcsoló, választó
    "knob": 3,
    "seg": 2,
    "round": 999,         # rádiógomb, pötty
}
MOTION = {
    "category": 150,      # kategóriaváltás: áttűnés
    "subpage": 180,       # aloldal: rácsúszik / visszacsúszik
    "press": 60,
}

THEME_MODES = (("light", "Világos"), ("dark", "Sötét"), ("auto", "Automatikus"))
DEFAULT_THEME = "auto"

# A rögzített téma alapszíne a régi (még át nem írt) oldalaknak és a kezdőlapnak:
# világosban a nappali égbolt, sötétben az éjszakai (launcher.SKY), automatikusan az élő égbolt.
FIXED_GROUND = {"light": "#c4cfd8", "dark": "#0b121c"}

_BASE = {
    # rail = az égbolt (a kezdőlap alapszíne), sheet = a lap, plate = a sorok lemeze
    "light": {"rail": "#c4cfd8", "sheet": "#e9eef2", "plate": "#f8fafb", "fg": "#0d131a"},
    "dark": {"rail": "#0b121c", "sheet": "#17222f", "plate": "#1f2b3a", "fg": "#e8edf2"},
}


def dp_factor(ui_scale):
    """dp → valódi képpont szorzó a launcher UI_SCALE-jéből (FullHD = 1,0)."""
    return float(ui_scale) * 1.5


def dp(v, ui_scale):
    return max(1, int(v * dp_factor(ui_scale) + 0.5)) if v > 0 else v


def scale_css(css, factor):
    """A CSS összes `Npx` értékét átszámolja (negatívat is)."""
    def one(m):
        v = int(m.group(1))
        if v == 0:
            return "0px"
        s = max(1, int(abs(v) * factor + 0.5))   # felfelé kerekítés (4,5 → 5)
        return f"{s if v > 0 else -s}px"
    return re.sub(r"(-?\d+)px", one, css)


def contrast(a, b):
    la, lb = pth_theme.luminance(a), pth_theme.luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def palette(name, accent=None):
    """A light / dark téma színei. accent: theme.ACCENT_PRESETS kulcsa (alap: sage)."""
    b = _BASE[name]
    light = name == "light"
    mix = pth_theme.mix
    fg, sheet, plate, rail = b["fg"], b["sheet"], b["plate"], b["rail"]
    # Szöveges kitöltéshez (gomb, választó) mindig a sötétebb, nappali árnyalat kell
    # (fehér szöveg ≥ 4,5:1); a szöveg nélküli jelekhez (szegmens, kapcsoló) sötétben
    # az élénkebb éjszakai változat.
    acc_text, acc_fg, acc_press = pth_theme.accent_colors(True, accent)
    acc_mark = pth_theme.accent_colors(light, accent)[0]
    return {
        "rail": rail,
        "rail_fg": fg,
        "rail_dim": mix(fg, rail, 0.30 if light else 0.38),
        "rail_press": mix(rail, fg, 0.10),
        "sheet": sheet,
        "plate": plate,
        "plate_press": mix(plate, fg, 0.10),
        "fg": fg,
        "dim": mix(fg, plate, 0.38 if light else 0.42),
        "fill": mix(plate, fg, 0.08),
        "fill_press": mix(plate, fg, 0.16),
        "seg_off": mix(plate, fg, 0.15),
        "track_off": mix(plate, fg, 0.24),
        "knob": "#ffffff" if light else "#e8edf2",
        "accent": acc_text,
        "accent_fg": acc_fg,
        "accent_press": acc_press,
        "accent_mark": acc_mark,
        "danger": "#b3392b" if light else "#a83a2f",
        "danger_fg": "#f5f8fb",
        "dot_linux": pth_theme.DOT_LINUX,
        "dot_app": pth_theme.DOT_APP,
    }


def resolve_theme(mode, now=None, sunrise=None, sunset=None, sun_up=None):
    """A ténylegesen használt téma ("light" / "dark").

    mode: "light" | "dark" | "auto". Automatikusan napkeltétől napnyugtáig világos
    (a launcher sun_events számításával); sarki nap / éjszaka esetén (nincs napkelte)
    a nap magassága dönt (sun_up)."""
    if mode in ("light", "dark"):
        return mode
    if now is not None and sunrise is not None and sunset is not None:
        return "light" if sunrise <= now < sunset else "dark"
    if sun_up is not None:
        return "light" if sun_up else "dark"
    return "light"


def theme_mode(cfg):
    mode = ((cfg or {}).get("display") or {}).get("theme")
    return mode if mode in ("light", "dark", "auto") else DEFAULT_THEME


# ---------------------------------------------------------------- főzőlap-csúszka
def level_count(lo, hi, step):
    """Hány fokozat (szegmens) van lo..hi között step lépéssel (mindkét vég benne)."""
    return int(round((hi - lo) / step)) + 1


def level_snap(value, lo, hi, step):
    v = lo + round((float(value) - lo) / step) * step
    return max(lo, min(hi, v))


def level_lit(value, lo, hi, step):
    """Hány szegmens világít az adott értéknél (a legkisebb értéknél is egy)."""
    return int(round((level_snap(value, lo, hi, step) - lo) / step)) + 1


def level_value_at(x, width, lo, hi, step):
    """Érintési x (0..width) → érték: a szegmens, amelyikre az ujj esik."""
    n = level_count(lo, hi, step)
    if width <= 0:
        return lo
    i = int(max(0.0, min(n - 1, (float(x) / width) * n)))
    return level_snap(lo + i * step, lo, hi, step)


# ---------------------------------------------------------------- CSS
# Méretek dp-ben (px-ként írva, a scale_css számolja át). Minden szabály a .ds alá
# szűkítve, így a régi oldalak (launcher STATIC_CSS / DYN_CSS) nem változnak.
STATIC = """
.ds, .ds label { font-family: "Ubuntu Sans", sans-serif; }
.ds .ds-mono { font-family: "Ubuntu Sans Mono", monospace; }
.ds button { padding: 0; min-height: 0; min-width: 0; border: none; box-shadow: none;
             background-image: none; outline: none; }
.ds button:active { transform: none; }

.ds .ds-rail-head { min-height: 64px; padding: 0 12px 0 8px; }
.ds .ds-rail-title { font-size: 24px; font-weight: 700; font-stretch: condensed; }
.ds .ds-back { font-size: 16px; font-weight: 600; min-height: 44px; min-width: 44px;
               padding: 0 14px; border-radius: 4px; }
.ds .ds-back.is-inline { margin-left: -14px; }
.ds .ds-back-arrow { font-size: 24px; font-weight: 400; }
.ds .ds-rail-item { min-height: 58px; padding: 0 18px 0 22px; border-radius: 0; }
.ds .ds-rail-name { font-size: 17px; font-weight: 500; }
.ds .ds-rail-item.is-open .ds-rail-name { font-weight: 700; }
.ds .ds-rail-sum { font-size: 13px; }
.ds .ds-rail-foot { font-size: 14px; min-height: 44px; padding: 0 22px; margin-top: 8px; }

.ds .ds-title { font-size: 34px; font-weight: 700; font-stretch: condensed; }
.ds .ds-status { font-size: 14px; }
.ds .ds-section { font-size: 15px; font-weight: 600; margin-top: 24px; margin-bottom: 8px; }
.ds .ds-section.is-first { margin-top: 4px; }
.ds .ds-note { font-size: 14px; }
.ds .ds-plate-note { font-size: 14px; padding: 0 16px 14px 16px; }

.ds .ds-row { min-height: 52px; padding: 6px 16px; border-radius: 0; }
.ds .ds-row.has-sub { min-height: 60px; }
.ds .ds-row-title { font-size: 17px; }
.ds .ds-row-sub { font-size: 14px; }
.ds .ds-value { font-size: 17px; font-weight: 500; font-feature-settings: "tnum"; }
.ds .ds-value-big { font-size: 26px; font-weight: 700; font-stretch: condensed;
                    font-feature-settings: "tnum"; }
.ds .ds-chev { font-size: 24px; font-weight: 400; margin-left: 4px; }
.ds .ds-cell { padding: 10px 16px 14px 16px; }

.ds .ds-btn { font-size: 16px; font-weight: 600; min-height: 44px; padding: 0 20px;
              border-radius: 4px; }
.ds .ds-btn label { font-size: 16px; font-weight: 600; }

.ds .ds-level { min-height: 44px; }
.ds .ds-seg { min-height: 14px; border-radius: 2px; }
.ds .ds-seg.is-cur { min-height: 30px; }

.ds switch.ds-switch { min-width: 52px; min-height: 30px; padding: 0; border: none;
                       border-radius: 4px; box-shadow: none; background-image: none; }
.ds switch.ds-switch slider { min-width: 24px; min-height: 24px; margin: 3px;
                              border-radius: 3px; border: none; box-shadow: none;
                              background-image: none; }
.ds switch.ds-switch image { opacity: 0; }

.ds .ds-choice { border-radius: 4px; padding: 3px; }
.ds .ds-choice-opt { min-height: 40px; padding: 0 16px; border-radius: 3px; }
.ds .ds-choice-opt label { font-size: 16px; font-weight: 500; }
.ds .ds-choice-opt.is-sel label { font-weight: 700; }
.ds .ds-swatch { min-width: 14px; min-height: 14px; border-radius: 2px; }

.ds .ds-radio { min-width: 22px; min-height: 22px; border-radius: 999px; }
.ds .ds-radio-in { min-width: 12px; min-height: 12px; border-radius: 999px; margin: 5px; }
.ds .ds-dot { min-width: 10px; min-height: 10px; border-radius: 999px; }
"""

# {T} = a téma gyökérszelektora (.ds.ds-light / .ds.ds-dark)
COLORS = """
{T} {{ background: {rail}; color: {fg}; }}
{T} label {{ color: {fg}; }}
{T} .ds-rail, {T} .ds-rail-head {{ background: {rail}; }}
{T} .ds-rail label {{ color: {rail_fg}; }}
{T} .ds-rail .ds-rail-sum, {T} .ds-rail .ds-rail-foot label {{ color: {rail_dim}; }}
{T} .ds-rail-item, {T} .ds-rail-foot, {T} .ds-rail .ds-back {{ background: transparent; }}
{T} .ds-rail-item:active, {T} .ds-rail-foot:active, {T} .ds-rail .ds-back:active {{ background: {rail_press}; }}
{T} .ds-rail-item.is-open, {T} .ds-rail-item.is-open:active {{ background: {sheet}; }}
{T} .ds-rail-item.is-open .ds-rail-sum {{ color: {dim}; }}
{T} .ds-sheet, {T} .ds-page {{ background: {sheet}; }}
{T} .ds-dim, {T} .ds-row-sub, {T} .ds-status, {T} .ds-note, {T} .ds-section,
{T} .ds-chev, {T} .ds-plate-note {{ color: {dim}; }}
{T} .ds-plate {{ background: {sheet}; }}
{T} .ds-row, {T} .ds-cell {{ background: {plate}; }}
{T} button.ds-row:active {{ background: {plate_press}; }}
{T} .ds-page .ds-back {{ background: transparent; }}
{T} .ds-page .ds-back:active {{ background: {fill}; }}
{T} .ds-btn {{ background: {fill}; color: {fg}; }}
{T} .ds-btn:active {{ background: {fill_press}; }}
{T} .ds-btn.is-primary {{ background: {accent}; color: {accent_fg}; }}
{T} .ds-btn.is-primary label {{ color: {accent_fg}; }}
{T} .ds-btn.is-primary:active {{ background: {accent_press}; }}
{T} .ds-btn.is-danger {{ background: {danger}; color: {danger_fg}; }}
{T} .ds-btn.is-danger label {{ color: {danger_fg}; }}
{T} .ds-seg {{ background: {seg_off}; }}
{T} .ds-seg.is-on {{ background: {accent_mark}; }}
{T} switch.ds-switch {{ background: {track_off}; }}
{T} switch.ds-switch:checked {{ background: {accent_mark}; }}
{T} switch.ds-switch slider {{ background: {knob}; }}
{T} .ds-choice {{ background: {fill}; }}
{T} .ds-choice-opt {{ background: transparent; }}
{T} .ds-choice-opt:active {{ background: {fill_press}; }}
{T} .ds-choice-opt.is-sel, {T} .ds-choice-opt.is-sel:active {{ background: {accent}; }}
{T} .ds-choice-opt.is-sel label {{ color: {accent_fg}; }}
{T} .ds-radio {{ background: {plate}; border: 2px solid {track_off}; }}
{T} .ds-radio.is-sel {{ border-color: {accent_mark}; }}
{T} .ds-radio.is-sel .ds-radio-in {{ background: {accent_mark}; }}
{T} .ds-dot-linux {{ background: {dot_linux}; }}
{T} .ds-dot-app {{ background: {dot_app}; }}
{T} button:disabled, {T} button:disabled label {{ opacity: 0.4; }}
"""


def build_css(ui_scale, accent=None):
    """A teljes dizájnrendszer-CSS mindkét témára (téma = osztály a gyökéren, csere
    újratöltés nélkül). Kiemelőszín-váltáskor kell újraépíteni."""
    out = [scale_css(STATIC, dp_factor(ui_scale))]
    for name in ("light", "dark"):
        out.append(COLORS.format(T=f".ds.ds-{name}", **palette(name, accent)))
    return "\n".join(out)
