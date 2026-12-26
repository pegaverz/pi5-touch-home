#!/usr/bin/env python3
"""Pi5 Touch Home – dizájnrendszer (v0.3): tokenek, paletták, téma és CSS.

GTK nélkül is importálható (a tiszta függvényeit a tests/unit/test_design.py ellenőrzi);
a GTK-elemek a ds.py-ban vannak. Leírás és indoklás: docs/DESIGN.md.

Mértékegység: dp = képpont 1280×720-as kijelzőn, Normál méretnél. A launcher
UI_SCALE-je FullHD-hoz viszonyít (1280-nál 0,667), ezért a CSS-ben és a kódban
dp × UI_SCALE × 1,5 lesz a valódi képpont – így FullHD-n is ugyanakkora a fizikai méret.
"""
import datetime
import math
import os
import re
import time

import theme as pth_theme

DEFAULT_LAT = 47.4979
DEFAULT_LON = 19.0402

FONT = "Inter Variable"       # változó betűtípus (fonts-inter-variable, tartalék: Ubuntu)
MONO = "Ubuntu Mono"          # csak gépi szövegekhez (parancs, IP, ujjlenyomat)

# ---------------------------------------------------------------- tokenek (dp)
TYPE = {
    # név: (méret, súly, keskeny) – arány ~1,15 a 18-as törzsszöveg körül; a szürke
    # magyarázó sorok is legalább 15–16 dp-sek, hogy a konyhapulttól is olvashatók legyenek
    "clock": (144, 700, True),      # kezdőlap nagy órája (tnum, konyhából olvasható)
    "display_big": (96, 700, True), # tisztítási és időzítő-visszaszámláló szám (tnum)
    "title": (34, 700, True),       # kategória- és aloldalcím (a kezdőlap órájának hangja)
    "value_big": (26, 700, True),   # csúszka értéke (pl. 100%)
    "rail_title": (24, 700, True),  # „Beállítások” a sáv tetején
    "row": (18, 400, False),        # listasor címe
    "rail": (18, 500, False),       # kategória neve
    "value": (18, 500, False),      # sor jobb oldali értéke (táblázatos számjegyek)
    "button": (17, 600, False),
    "section": (16, 600, False),    # szakaszcím: mondatkezdő, nem csupa nagybetű
    "sub": (16, 400, False),        # sor alcíme, megjegyzés, állapotsor
    "rail_sub": (15, 400, False),   # kategória élő összefoglalója
    "dock_name": (14, 600, False),  # app neve az alsó dokkban
    "dock_sub": (13, 400, False),   # dokk élő alcím / apró időjárás-sor (min. 13 dp)
    "wb_label": (13, 600, False),   # alsó navigációs sáv (waybar) gomb-felirat
    "wm_title": (15, 600, False),   # ablakfejléc (labwc) címe, félkövér
}
SPACE = (2, 4, 8, 12, 16, 20, 24, 32, 40)
SIZE = {
    "touch": 44,          # legkisebb érintési cél
    "row": 56,            # egysoros listasor
    "row2": 68,           # listasor alcímmel
    "button": 44,
    "rail": 316,          # kategóriasáv szélessége
    "rail_item": 56,
    "rail_head": 54,
    "rail_inset": 10,     # a kategóriasor beljebb ül a sáv szélétől (a kiemelés körül levegő)
    "rail_bar": 4,        # a kiválasztott kategória jelzőcsíkja
    "icon": 24,           # kategóriaikon (24-es rácson rajzolva, 720p-n 1:1)
    "sheet_pad_x": 36,
    "sheet_pad_top": 18,
    "section_gap": 36,    # szakaszok közti tér (a szakaszcím fölött)
    "text_chars": 88,     # hosszú magyarázó szöveg legnagyobb sorhossza (karakter)
    "switch_w": 52,
    "switch_h": 30,
    "seg": 14,            # főzőlap-csúszka szegmense
    "seg_cur": 30,        # az aktuális fokozat szegmense
    "seg_gap": 3,
    "level": 44,          # a csúszka érintési sávja
    "plate_gap": 1,       # sorok közti rés (a lap színe látszik át)
    "home_bar_pad_x": 24,
    "home_pad_x": 36,
    "home_min_h": 590,        # ennél alacsonyabb helyen a Kezdőlap tömör (is-tight)
    "home_card_w": 432,       # jobb oldali időjárás + időzítő üvegkártyák szélessége
    "home_dock_icon": 64,     # alsó dokk app-ikon iPad-keretben (1–6 appnál)
    "home_dock_icon_mid": 56, # 7–9 appnál
    "home_dock_icon_sm": 48,  # 10–12 appnál
    "dock_dot": 6,            # futó alkalmazás pöttyjelzője az ikon alatt
    "apps_icon": 60,          # Összes app sűrű rács ikonkerete (≥ 56 dp érinthető)
    "modal_w": 460,           # egységes üveg párbeszédpanel szélessége
    "modal_btn": 48,          # érintőbarát, kompakt dialógusgomb magassága
    "vol_panel_w": 340,       # kezdőlapi hangerő gyorspanel szélessége
    "vol_level": 48,          # gyorspanel hangerő-csúszka érintési magassága
    "vol_seg": 18,            # gyorspanel csúszka szegmensmagasság
    "vol_seg_cur": 36,        # gyorspanel aktív csúszka-szegmens magassága
    "qs_panel_w": 568,        # Gyorsbeállítások központ szélessége (tabletes 2+3 rács)
    "home_top_icon": 20,      # felső állapotsor kapszula-ikonok
    "wb_height": 56,          # alsó navigációs sáv (waybar) magassága (csak ikonok)
    "wb_btn_h": 52,           # alsó sáv gomb vizuális magassága (68×52 dp)
    "wb_btn_min_w": 68,       # alsó sáv gomb minimális szélessége (≥ 56 dp érintési cél)
    "wb_icon": 28,            # alsó sáv nagy saját vonalas ikonméret
    "wb_ha_w": 236,           # az Otthon gomb rögzített teljes szélessége a sávon
    "wb_ha_icon": 32,         # az Otthon gomb ikonja
    "wb_ha_pad": 12,          # az Otthon gomb belső margója (bal szél → ikon, szöveg → jobb szél)
    "wb_ha_text": 56,         # az Otthon gomb bal széle → szöveg
    "hp_w": 1056,             # Otthon ablak: a panel legnagyobb mérete
    "hp_h": 584,
    "hp_gap": 12,             # a panel és a képernyő széle, illetve a sáv közti hely
    "hp_rail": 236,           # a szobák sávja
    "hp_tile_h": 112,
    "hp_tile_gap": 12,
    "hp_tile_icon": 30,
    "hp_radius": 18,
    "hp_det_w": 600,          # részletablak (home_detail.py)
    "hp_det_h": 476,
    "hp_det_tools": 144,      # a cím jobb oldalán a fejléc gombjainak helye
    "hp_day_w": 820,          # egy hőmérő napja (home_day.py)
    "hp_day_h": 532,
    "ht_left": 78,            # hőmérséklet-oldal (home_temps.py): az első oszlop, balra tőle a fokok
    "ht_bar": 72,             # az idősáv magassága
    "ht_play": 52,
    "ht_pin_w": 142,          # egy szoba felirata, és két felirat legkisebb távolsága
    "ht_pin_h": 58,
    "ht_gap": 60,
    "hp_level_w": 168,        # a függőleges csúszka szélessége
    "hp_dot": 48,             # fényszín mintája
    "switcher_w": 500,        # ideiglenes Appváltó panel szélessége
    "switcher_row_h": 68,     # Appváltó ablak-sor magassága
    "switcher_icon": 40,      # Appváltó sor ikon-keret mérete
    # Ablakfejléc (labwc): egyetlen magasság minden állapotban (a labwc témája nem tud
    # külön magasságot a teljes méretű ablaknak), ezért az érintési minimumhoz igazodik
    "wm_bar": 44,             # fejléc magassága = gombmagasság (≥ 44 dp érintési cél)
    "wm_btn_w": 48,           # fejlécgomb szélessége (≥ 44 dp; így álló Android-ablakon is kifér mind a 6 gomb)
    "wm_btn_gap": 2,          # gombok közti rés (a „lapos blokkok, kis réssel” motívum)
    "wm_pad_x": 4,            # a fejléc széle és az első / utolsó gomb között
    "wm_glyph": 22,           # vonalas ikon a gomb közepén
}
RADIUS = {
    "surface": 0,         # lap és sáv: a képernyő széléig érő felület
    "glass": 18,          # áttetsző üvegkártya, párbeszédpanel és alsó dokk
    "wb_btn": 12,         # alsó navigációs sáv gombjai
    "wm_window": 10,      # ablakos (nem teljes méretű) ablak felső sarkai a labwc-ben
    "group": 10,          # sorlemez (szakasz) külső sarkai, kiválasztott kategória
    "control": 8,         # amit ujjal nyomsz: gomb, kapcsoló, választó
    "inner": 6,           # elem az elemen belül: választó opció, kapcsoló gombja
    "seg": 2,
    "round": 999,         # rádiógomb, pötty, jelzőcsík
}
EASING = {
    "out": "cubic-bezier(0.22, 1, 0.36, 1)",     # finom, gyors lassuló (nyitás, beúszás)
    "in": "cubic-bezier(0.4, 0, 1, 1)",          # gyors, tiszta zárás / eltűnés
    "in_out": "cubic-bezier(0.4, 0, 0.2, 1)",    # gombnyomás, szín- és állapotváltás
}
MOTION = {
    "page": 200,          # fő oldalváltás (Kezdőlap ↔ Összes app, Beállítások): irányhelyes csúszás
    "category": 160,      # Beállítások kategóriaváltás: áttűnés
    "subpage": 190,       # Beállítások aloldal: előre OVER_LEFT / vissza UNDER_RIGHT
    "modal": 170,         # párbeszédpanel, bekapcsoló menü nyitása
    "modal_out": 150,     # párbeszédpanel, bekapcsoló menü zárása
    "dim": 880,           # elhalványulás leállítás előtt (4 fényerőlépés alatt)
    "popover": 160,       # kezdőlapi hangerő gyorspanel nyitása
    "popover_out": 140,   # kezdőlapi hangerő gyorspanel zárása
    "qs": 190,            # Gyorsbeállítások központ nyitása
    "qs_out": 150,        # Gyorsbeállítások központ zárása
    "switcher": 180,      # Appváltó nyitása
    "switcher_out": 150,  # Appváltó zárása
    "card_close": 170,    # Appváltó kártya-bezárás (felúszás + elhalványulás)
    "toast": 160,         # rendszer-pirula (toast) beúszása
    "toast_out": 150,     # rendszer-pirula (toast) elhalványulása
    "caption": 220,       # bemondás feliratának be- és kijövetele
    "home_in": 220,       # Kezdőlap ikonok/csempék első finom megjelenése
    "press": 90,          # gombnyomás-effekt (enyhe zsugorodás/kiemelés)
    "splash_in": 150,     # Android indítókép beúszása
    "splash_fade": 180,   # Android indítókép elhalványulása
    "fs_transition": 280, # Teljes képernyő be-/kilépés mozgásanimáció (250–300 ms)
    "fs_fade": 140,       # Teljes képernyő áttűnés az élő videóba / sávok közé
    "app_exit": 200,      # Alkalmazás kilépési takaróréteg zsugorodása és elhalványulása
}


def page_transition(prev_page, next_page):
    """Fő launcher oldalváltás iránya a navigációhoz illően.

    Visszaad: 'over_up' | 'under_down' | 'over_left' | 'under_right' | 'crossfade'.
    """
    a = str(prev_page or "")
    b = str(next_page or "")
    if not a or a == b:
        return "crossfade"
    if a == "home" and b == "apps":
        return "over_up"
    if a == "apps" and b == "home":
        return "under_down"
    if b == "settings" and a in ("home", "apps"):
        return "over_left"
    if a == "settings" and b in ("home", "apps"):
        return "under_right"
    return "crossfade"

THEME_MODES = (("light", "Világos"), ("dark", "Sötét"), ("auto", "Automatikus"))
DEFAULT_THEME = "auto"
NAV_ALIGNS = (("left", "Bal"), ("center", "Közép"), ("right", "Jobb"))
DEFAULT_NAV_ALIGN = "left"

# A rögzített téma alapszíne a régi (még át nem írt) oldalaknak és a kezdőlapnak:
# világosban a nappali égbolt, sötétben az éjszakai (launcher.SKY), automatikusan az élő égbolt.
FIXED_GROUND = {"light": "#c4cfd8", "dark": "#0b121c"}

_BASE = {
    # rail = az égbolt (a kezdőlap alapszíne), sheet = a lap, plate = a sorok lemeze
    "light": {"rail": "#c4cfd8", "sheet": "#e9eef2", "plate": "#f8fafb", "fg": "#0d131a"},
    "dark": {"rail": "#0b121c", "sheet": "#17222f", "plate": "#1f2b3a", "fg": "#e8edf2"},
}

# Előre elmosott háttérre tett üvegkártya-színezés (RGB + színezési arány) és keret:
# világos témában halványabb üveggel átlátszik a háttérkép színátmenete, miközben a ≥ 4,5:1 / ≥ 7:1 kontraszt megmarad.
GLASS_TINT = {
    "light": ((250, 252, 254), 0.64),
    "dark": ((18, 28, 40), 0.78),
}
GLASS_BORDER = {
    "light": (255, 255, 255, 0.72),
    "dark": (255, 255, 255, 0.16),
}

# Hiányzó webapp-ikonok névből képzett, kiemelőszínekkel harmonizáló hátterei (fehér földgömb >= 4.5:1)
WEBAPP_FALLBACK_COLORS = (
    "#2e6e58",  # mély zsálya
    "#2f5d8a",  # palakék
    "#1b7375",  # mély türkiz
    "#a44e39",  # meleg terrakotta
    "#46568b",  # indigó
    "#8e5f1c",  # meleg okker
    "#6d4973",  # tompított szilva
    "#356847",  # erdőzöld
)


def dp_factor(ui_scale):
    """dp → valódi képpont szorzó a launcher UI_SCALE-jéből (FullHD = 1,0)."""
    return float(ui_scale) * 1.5


def dp(v, ui_scale):
    return max(1, int(v * dp_factor(ui_scale) + 0.5)) if v > 0 else v


def home_is_tight(out_w, out_h, ui_scale):
    """Igaz, ha a Kezdőlap teljes méretű kártyái és dokkja nem férnek az alsó sáv fölé.

    Extra nagy méretnél, 720p-n és 1080p-n is; a többi fokozaton a kinézet változatlan.
    """
    if not out_h or not out_w:
        return False
    return out_h / dp_factor(ui_scale) - SIZE["wb_height"] < SIZE["home_min_h"]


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
    day = acc_text
    night = pth_theme.accent_colors(False, accent)[0]
    sel = mix(rail, day, 0.16) if light else mix(sheet, night, 0.24)
    wb_bg = mix(sheet, plate, 0.35) if light else "#121c28"
    wb_active_bg = mix(wb_bg, day, 0.16) if light else mix(wb_bg, night, 0.24)
    wb_active_fg = mix(day, fg, 0.48) if light else mix(night, "#ffffff", 0.70)
    return {
        "rail": rail,
        "rail_fg": fg,
        "rail_dim": mix(fg, rail, 0.30 if light else 0.38),
        "rail_press": mix(rail, fg, 0.10),
        "rail_icon": mix(fg, rail, 0.22),
        # kiválasztott kategória: halvány kiemelőszínű folt (világosban a sávnál sötétebb,
        # sötétben a lapnál világosabb – egyiktől sem olvad el), rajta kiemelőszínű csík és ikon
        "rail_sel": sel,
        "rail_sel_dim": mix(fg, sel, 0.30 if light else 0.36),
        "rail_sel_press": mix(sel, fg, 0.08),
        "rail_mark": mix(day, fg, 0.20) if light else mix(night, "#ffffff", 0.40),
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
        "dock_dot_fg": acc_text if light else mix(night, "#ffffff", 0.35),
        "danger": "#b3392b" if light else "#a83a2f",
        "danger_fg": "#f5f8fb",
        "coil": pth_theme.COIL,
        "coil_text": "#7a1f00" if light else "#ff7038",
        "glass_fg": fg,
        "glass_dim": mix(fg, sheet, 0.14 if light else 0.22),
        "glass_inner": "rgba(13, 19, 26, 0.08)" if light else "rgba(255, 255, 255, 0.08)",
        "glass_inner_press": "rgba(13, 19, 26, 0.15)" if light else "rgba(255, 255, 255, 0.16)",
        "glass_line": "rgba(13, 19, 26, 0.14)" if light else "rgba(255, 255, 255, 0.12)",
        "vol_seg_off": "rgba(13, 19, 26, 0.20)" if light else "rgba(255, 255, 255, 0.20)",
        "scrim_modal": "rgba(14, 21, 30, 0.50)" if light else "rgba(6, 10, 16, 0.72)",
        "switcher_scrim": "rgba(235, 240, 242, 0.96)" if light else "rgba(11, 16, 23, 0.96)",
        "switcher_top_scrim": (
            "linear-gradient(to bottom, rgba(235, 240, 242, 0.99) 0%, "
            "rgba(235, 240, 242, 0.96) 72%, rgba(235, 240, 242, 0.0) 100%)"
            if light else
            "linear-gradient(to bottom, rgba(11, 16, 23, 0.99) 0%, "
            "rgba(11, 16, 23, 0.96) 72%, rgba(11, 16, 23, 0.0) 100%)"
        ),
        "switcher_active_glow": (
            f"0 0 0 1px {acc_mark}, 0 16px 36px rgba(13, 19, 26, 0.22)"
            if light else
            f"0 0 0 1px {acc_mark}, 0 18px 40px rgba(0, 0, 0, 0.54)"
        ),
        "modal_bg": "#f8fafc" if light else "#172230",
        "modal_border": "rgba(13, 19, 26, 0.14)" if light else "rgba(255, 255, 255, 0.14)",
        "sky_fg": "#f8fafb",
        "sky_dim": "#dce4ec",
        "dock_frame_bg": "rgba(255, 255, 255, 0.92)" if light else "rgba(255, 255, 255, 0.90)",
        "scrim_btn": "rgba(12, 18, 28, 0.52)",
        "scrim_btn_press": "rgba(12, 18, 28, 0.72)",
        "scrim_border": "rgba(255, 255, 255, 0.20)",
        "warn": pth_theme.WARN,
        "warn_fg": "#111111",
        "dot_linux": pth_theme.DOT_LINUX,
        "dot_app": pth_theme.DOT_APP,
        # Alsó navigációs sáv (waybar)
        "wb_bg": wb_bg,
        "wb_border": mix(sheet, fg, 0.14) if light else "#253344",
        "wb_fg": fg,
        "wb_dim": mix(fg, wb_bg, 0.38),
        "wb_press": mix(wb_bg, fg, 0.10),
        "wb_active_bg": wb_active_bg,
        "wb_active_fg": wb_active_fg,
        "wb_active_border": day if light else night,
        "wb_active_press": mix(wb_active_bg, fg, 0.08 if light else 0.10),
        "wb_live": mix(fg, wb_bg, 0.26),
        "wb_warn": "#8a4a00" if light else "#f0b44c",
        # Otthon ablak (home_panel.py): a jóváhagyott minta színei a palettához igazítva
        "hp_sheet": mix(sheet, rail, 0.12) if light else sheet,
        "hp_rail": mix(sheet, rail, 0.60) if light else mix(sheet, rail, 0.55),
        "hp_sel": "#f3f6f8" if light else mix(plate, fg, 0.08),
        "hp_tile": mix(rail, plate, 0.12) if light else plate,
        "hp_tile_press": mix(mix(rail, plate, 0.12) if light else plate, fg, 0.10),
        "hp_dim": "#434f5a" if light else "#a3b0bc",
        # Ami aktív: világosban a kiemelőszín, sötétben fehér (hp_on_icon None: az ikon fajtaszíne marad)
        "hp_on": acc_text if light else "#f2f5f7",
        "hp_on_press": acc_press if light else "#d9dfe4",
        "hp_on_fg": acc_fg if light else "#0d131a",
        "hp_on_dim": acc_fg if light else "#4d5a66",
        "hp_on_icon": acc_fg if light else None,
        "hp_ring": acc_text if light else fg,
        "hp_open": acc_text if light else mix(plate, fg, 0.08),
        "hp_open_press": acc_press if light else mix(plate, fg, 0.08),
        "hp_open_fg": acc_fg if light else fg,
        "hp_open_dim": acc_fg if light else "#a3b0bc",
        "hp_warn": "#f0b44c",
        "hp_warn_fg": "#23170a",
        "hp_level": "#6d8093" if light else "#7d8fa0",
        "wb_close_bg": mix(wb_bg, fg, 0.06 if light else 0.07),
        "wb_close_fg": mix(fg, wb_bg, 0.14 if light else 0.16),
        "wb_close_press": mix(wb_bg, fg, 0.14),
        # Ablakfejléc (labwc): ugyanaz az anyag, mint az alsó sáv, így az app felül és alul
        # ugyanabba a keretbe kerül; az aktív ablak fejléce a sáv aktív gombjának
        # kiemelőszínes árnyalatát kapja (félképernyőn így látszik, melyik ablak a fókuszos)
        "wm_bg": wb_bg,
        "wm_active_bg": wb_active_bg,
        "wm_fg": fg,
        "wm_dim": mix(fg, wb_bg, 0.40),
        "wm_border": mix(sheet, fg, 0.14) if light else "#253344",
        "wm_active_border": day if light else night,
        "wm_menu_bg": plate,
        "wm_menu_sel": sel,
        "wm_menu_line": mix(plate, fg, 0.14),
    }


def _coord(v, limit):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    if not math.isfinite(v):
        return None
    return max(-limit, min(limit, v))


def coords_from_cfg(cfg=None):
    """A beállított hely (lat, lon) fokban; hiányzó vagy hibás hely esetén ésszerű tartalék."""
    loc = (cfg or {}).get("location") if isinstance(cfg, dict) else None
    loc = loc if isinstance(loc, dict) else {}
    lat = _coord(loc.get("lat"), 89.9)
    lon = _coord(loc.get("lon"), 180.0)
    return (DEFAULT_LAT if lat is None else lat), (DEFAULT_LON if lon is None else lon)


def _solar(dt_utc):
    doy = dt_utc.timetuple().tm_yday
    hour = dt_utc.hour + dt_utc.minute / 60 + dt_utc.second / 3600
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    return eqt, decl, hour


def sun_elevation(dt, lat_d=DEFAULT_LAT, lon_d=DEFAULT_LON):
    """Nap magassága fokban egy (időzónás) időpontban."""
    eqt, decl, hour = _solar(dt.astimezone(datetime.timezone.utc))
    ha = math.radians((hour * 60 + eqt + 4 * lon_d) / 4 - 180)
    lat = math.radians(lat_d)
    cz = (math.sin(lat) * math.sin(decl)
          + math.cos(lat) * math.cos(decl) * math.cos(ha))
    return 90 - math.degrees(math.acos(max(-1.0, min(1.0, cz))))


_SUN_EVENTS_CACHE = {}


def _sun_events_calc(day, lat_d, lon_d):
    noon = datetime.datetime(day.year, day.month, day.day, 12,
                             tzinfo=datetime.timezone.utc)
    eqt, decl, _ = _solar(noon)
    lat = math.radians(lat_d)
    denom = math.cos(lat) * math.cos(decl)
    if abs(denom) < 1e-9:
        return None, None
    c = (math.cos(math.radians(90.833)) - math.sin(lat) * math.sin(decl)) / denom
    if not -1 <= c <= 1:
        return None, None
    ha = math.degrees(math.acos(c))
    base = datetime.datetime(day.year, day.month, day.day,
                             tzinfo=datetime.timezone.utc)
    rise = base + datetime.timedelta(minutes=720 - 4 * (lon_d + ha) - eqt)
    sset = base + datetime.timedelta(minutes=720 - 4 * (lon_d - ha) - eqt)
    return rise.astimezone(), sset.astimezone()


def sun_events(day, lat_d=DEFAULT_LAT, lon_d=DEFAULT_LON):
    """(napkelte, napnyugta) helyi időben az adott napon és koordinátán, vagy (None, None)."""
    key = (day, lat_d, lon_d, time.timezone, time.daylight)
    hit = _SUN_EVENTS_CACHE.get(key)
    if hit is None:
        if len(_SUN_EVENTS_CACHE) > 16:
            _SUN_EVENTS_CACHE.clear()
        hit = _SUN_EVENTS_CACHE[key] = _sun_events_calc(day, lat_d, lon_d)
    return hit


def resolve_theme(mode, now=None, sunrise=None, sunset=None, sun_up=None):
    """A ténylegesen használt téma ("light" / "dark").

    mode: "light" | "dark" | "auto". Automatikusan napkeltétől napnyugtáig világos
    (a közös sun_events számításával); sarki nap / éjszaka esetén (nincs napkelte)
    a nap magassága dönt (sun_up)."""
    if mode in ("light", "dark"):
        return mode
    if now is not None and sunrise is not None and sunset is not None:
        return "light" if sunrise <= now < sunset else "dark"
    if sun_up is not None:
        return "light" if sun_up else "dark"
    return "light"


def resolve_current_theme(cfg=None, now=None, demo=None):
    """Egyetlen közös forrás a 'most sötét van-e' / aktuális téma ('light' | 'dark') döntéshez.

    Ugyanazt a napkelte/napnyugta számítást és helyet (hiányzó hely esetén alapértelmezett
    koordinátát) használja, mint a launcher, a labwc fejléc és a waybar.
    """
    if demo is None:
        demo = os.environ.get("PTH_DEMO_THEME")
    mode = demo if demo in ("light", "dark", "auto") else theme_mode(cfg)
    if mode in ("light", "dark"):
        return mode
    n = now if now is not None else datetime.datetime.now().astimezone()
    if n.tzinfo is None:
        n = n.astimezone()
    lat_d, lon_d = coords_from_cfg(cfg)
    rise, sset = sun_events(n.date(), lat_d, lon_d)
    elev = sun_elevation(n, lat_d, lon_d)
    return resolve_theme("auto", n, rise, sset, sun_up=(elev > 0))


def is_dark_now(cfg=None, now=None, demo=None):
    """Igaz, ha a közös témaforrás szerint jelenleg sötét téma aktív."""
    return resolve_current_theme(cfg=cfg, now=now, demo=demo) == "dark"


def theme_mode(cfg):
    mode = ((cfg or {}).get("display") or {}).get("theme")
    return mode if mode in ("light", "dark", "auto") else DEFAULT_THEME


def nav_align_mode(cfg):
    align = ((cfg or {}).get("display") or {}).get("nav_align")
    return align if align in ("left", "center", "right") else DEFAULT_NAV_ALIGN


def bar_close_on(cfg):
    """Kint legyen-e az appot bezáró X az alsó sávon (alapból nem)."""
    return ((cfg or {}).get("display") or {}).get("bar_close") is True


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
.ds, .ds label { font-family: "Inter Variable", "Inter", "Ubuntu", sans-serif; }
.ds .ds-mono { font-family: "Ubuntu Mono", monospace; }
.ds button { padding: 0; min-height: 0; min-width: 0; border: none; box-shadow: none;
             background-image: none; outline: none; }

.ds .ds-rail-head { min-height: 54px; padding: 0 20px 0 32px; }
.ds .ds-rail-title { font-size: 24px; font-weight: 700; font-stretch: condensed; }
.ds .ds-rail-list { padding: 0 10px 8px 10px; }
.ds .ds-rail-item { min-height: 56px; padding: 0 14px 0 6px; margin-bottom: 2px;
                    border-radius: 10px; }
.ds .ds-rail-bar { min-width: 4px; margin: 12px 0; border-radius: 999px; }
.ds .ds-rail-name { font-size: 18px; font-weight: 500; }
.ds .ds-rail-item.is-open .ds-rail-name { font-weight: 700; }
.ds .ds-rail-sum { font-size: 15px; }
.ds .ds-rail-foot { font-size: 15px; min-height: 44px; padding: 0 20px; margin-top: 10px;
                    border-radius: 8px; }
.ds .ds-rail-foot label { font-size: 15px; }

.ds .ds-title { font-size: 34px; font-weight: 700; font-stretch: condensed; }
.ds .ds-status { font-size: 16px; }
.ds .ds-section { font-size: 16px; font-weight: 600; margin-top: 36px; margin-bottom: 10px;
                  margin-left: 4px; }
.ds .ds-section.is-first { margin-top: 6px; }
.ds .ds-row.ds-room-head { min-height: 48px; margin-top: 24px; margin-bottom: 4px; padding: 0 20px 0 4px; border-radius: 10px; }
.ds .ds-row.ds-room-head.is-first { margin-top: 0; }
.ds .ds-room-head .ds-section { margin: 0; }
.ds .ds-note { font-size: 16px; margin-left: 4px; }

.ds .ds-plate > * { border-radius: 0; }
.ds .ds-plate > :first-child { border-top-left-radius: 10px; border-top-right-radius: 10px; }
.ds .ds-plate > :last-child { border-bottom-left-radius: 10px;
                              border-bottom-right-radius: 10px; }
.ds .ds-plate-scroll { border-radius: 10px; }
.ds .ds-list, .ds .ds-list > row { background: none; padding: 0; outline: none; }
.ds .ds-line { margin-bottom: 1px; }
.ds .ds-line.is-first .ds-star { border-top-left-radius: 10px; }
.ds .ds-line.is-first .ds-row { border-top-right-radius: 10px; }
.ds .ds-line.is-last .ds-star { border-bottom-left-radius: 10px; }
.ds .ds-line.is-last .ds-row { border-bottom-right-radius: 10px; }
.ds .ds-line .ds-row { padding-left: 16px; }
.ds .ds-star { min-width: 56px; }
.ds .ds-side { padding: 0 20px 0 4px; }
.ds .ds-foot { padding: 12px 36px 14px 36px; border-top: 1px solid transparent; }
.ds .ds-row { min-height: 56px; padding: 6px 20px; }
.ds .ds-row.has-sub { min-height: 68px; }
.ds .ds-row-title { font-size: 18px; }
.ds .ds-row-title.ds-strong { font-weight: 700; }
.ds .ds-row-sub { font-size: 16px; }
.ds .ds-value { font-size: 18px; font-weight: 500; font-feature-settings: "tnum"; }
.ds .ds-value-big { font-size: 26px; font-weight: 700; font-stretch: condensed;
                    font-feature-settings: "tnum"; }
.ds .ds-chev { font-size: 24px; font-weight: 400; margin-left: 4px; }
.ds .ds-display-big, .ds.ds-clean .ds-value-big { font-size: 96px; font-weight: 700;
    font-stretch: condensed; font-feature-settings: "tnum"; }
.ds .ds-cell { padding: 12px 20px 16px 20px; }

.ds .ds-home-bar { padding: 8px 24px 0 24px; }
.ds .ds-home-pill { min-height: 44px; min-width: 44px; padding: 0 14px; border-radius: 999px;
                    border: 1px solid transparent; }
.ds .ds-home-pill.is-icon { padding: 0; }
.ds .ds-home-pill.is-dim { opacity: 0.6; }
.ds .ds-home-pill label { font-size: 15px; font-weight: 600; }
.ds .ds-home-clock { font-size: 144px; font-weight: 700; font-stretch: condensed;
    font-feature-settings: "tnum"; letter-spacing: -3px; margin-top: -12px; margin-bottom: -10px; }
.ds .ds-home-now-wx { margin-top: 10px; }
.ds .ds-home-now-wx label { font-size: 18px; font-weight: 500; }
.ds .ds-home-now-wx .ds-wx-temp { font-size: 26px; font-weight: 700; font-stretch: condensed;
                                  font-feature-settings: "tnum"; }
.ds .ds-glass-wrap { border-radius: 18px; }
.ds .ds-glass-body .ds-section { margin: 0; }
.ds .ds-glass-card { padding: 12px 16px; }
.ds .ds-glass-dock { padding: 8px 12px; }
.ds .ds-wx-big { font-size: 32px; font-weight: 700; font-stretch: condensed;
                 font-feature-settings: "tnum"; }
.ds .ds-wx-hi { font-size: 14px; font-weight: 500; font-feature-settings: "tnum"; }
.ds .ds-wx-sep { min-height: 1px; margin: 4px 0; }
.ds .ds-wx-hr-time { font-size: 13px; font-feature-settings: "tnum"; }
.ds .ds-wx-hr-temp { font-size: 14px; font-weight: 600; font-feature-settings: "tnum"; }
.ds .ds-wx-day-name { font-size: 14px; font-weight: 600; }
.ds .ds-wx-day-val { font-size: 13px; font-feature-settings: "tnum"; }
.ds .ds-home-tbtn { min-height: 48px; padding: 3px 6px; border-radius: 10px; }
.ds .ds-home-tbtn-num { font-size: 28px; font-weight: 700; font-stretch: condensed;
                        font-feature-settings: "tnum"; }
.ds .ds-home-tbtn-unit { font-size: 14px; }
.ds .ds-home-timer-num { font-size: 72px; font-weight: 700; font-stretch: condensed;
                         font-feature-settings: "tnum"; margin-top: -10px; margin-bottom: -8px; }
.ds .ds-home-tact { min-height: 44px; padding: 0 12px; border-radius: 10px; }
.ds .ds-home-tact label { font-size: 17px; font-weight: 600; }
.ds .ds-dock-btn { min-height: 88px; min-width: 82px; padding: 6px 6px; border-radius: 14px; }
.ds .ds-dock-btn.is-compact { min-height: 78px; min-width: 76px; padding: 5px 5px; border-radius: 12px; }
.ds .ds-dock-btn.is-dense { min-height: 70px; min-width: 78px; padding: 4px 3px; border-radius: 11px; }
.ds .ds-dock-frame { border-radius: 15px; }
.ds .ds-dock-btn.is-compact .ds-dock-frame { border-radius: 13px; }
.ds .ds-dock-btn.is-dense .ds-dock-frame { border-radius: 11px; }
.ds .ds-dock-frame.is-badge { border-radius: 8px; }
.ds .ds-dock-frame.is-lg { border-radius: 14px; }
.ds .ds-dock-dot { min-width: 6px; min-height: 6px; border-radius: 999px; background: transparent; }
.ds .ds-icon-state { border-radius: 15px; background: transparent; }
.ds .ds-dock-btn.is-compact .ds-icon-state { border-radius: 13px; }
.ds .ds-dock-btn.is-dense .ds-icon-state { border-radius: 11px; }
.ds .ds-icon-state.is-lg { border-radius: 14px; }
.ds .ds-icon-state.is-launch { background: rgba(12, 18, 28, 0.44); }
.ds .ds-icon-state.is-err { background: rgba(168, 58, 47, 0.88); }
.ds .ds-icon-spin { color: #ffffff; min-width: 22px; min-height: 22px; }
.ds .ds-dock-btn.is-dense .ds-icon-spin { min-width: 18px; min-height: 18px; }
@keyframes ds-icon-pulse {
  0% { opacity: 1.0; }
  50% { opacity: 0.56; }
  100% { opacity: 1.0; }
}
window:not(.no-anim) .ds .ds-dock-btn.launching .ds-dock-frame,
window:not(.no-anim) .ds .ds-apps-tile.launching .ds-dock-frame {
    animation: ds-icon-pulse 1.1s ease-in-out infinite; }
.ds .ds-apps-head { padding: 12px 32px 8px 32px; }
.ds .ds-apps-grid { padding: 2px 32px 10px 32px; }
.ds .ds-apps-title { font-size: 28px; font-weight: 700; font-stretch: condensed; }
.ds entry.ds-apps-search { min-height: 44px; min-width: 280px; padding: 0 16px;
    border-radius: 999px; border: 1px solid transparent; box-shadow: none;
    background-image: none; font-size: 16px; outline: none; }
.ds entry.ds-apps-search text { font-size: 16px; }
.ds .ds-apps-filter { border-radius: 10px; padding: 3px; border: 1px solid transparent; }
.ds .ds-apps-filter-btn { min-height: 38px; padding: 0 14px; border-radius: 8px; }
.ds .ds-apps-filter-btn label { font-size: 15px; font-weight: 600; }
.ds .ds-apps-tile { padding: 4px 4px; border-radius: 14px; }
.ds .ds-apps-name { font-size: 14px; font-weight: 600; }
.ds .ds-apps-name.is-compact { font-size: 13px; }
.ds .ds-apps-status { font-size: 14px; font-weight: 500; }
.ds .ds-apps-empty { padding: 28px 36px; border-radius: 18px; }

.ds.ds-modal-backdrop { background: transparent; padding: 24px; }
.ds .ds-modal-panel { min-width: 400px; padding: 22px 24px; border-radius: 18px;
    border: 1px solid transparent; box-shadow: 0 18px 44px rgba(0, 0, 0, 0.36); }
.ds .ds-modal-title { font-size: 22px; font-weight: 700; }
.ds .ds-modal-sub { font-size: 16px; }
.ds .ds-modal-count { font-size: 64px; font-weight: 700; font-stretch: condensed;
    font-feature-settings: "tnum"; margin: 2px 0 4px 0; }
.ds .ds-modal-btn { min-height: 48px; padding: 0 18px; border-radius: 8px; }
.ds .ds-modal-btn label { font-size: 17px; font-weight: 600; }
.ds .ds-modal-note { font-size: 14px; }

window.ds-switcher-win,
window.ds-switcher-win.ds.ds-light,
window.ds-switcher-win.ds.ds-dark { background: transparent; background-image: none; }
window.ds-switcher-win .ds-modal-backdrop { padding: 0; }
.ds .ds-switcher-scrim { padding: 0 0 14px 0; }
.ds .ds-switcher-topbar { padding: 18px 36px 14px 36px; min-height: 52px; }
.ds .ds-switcher-heading { font-size: 21px; font-weight: 700; letter-spacing: -0.01em; }
.ds .ds-switcher-count { font-size: 13px; font-weight: 700; min-width: 24px; min-height: 24px;
    padding: 2px 8px; border-radius: 999px; font-feature-settings: "tnum"; }
.ds .ds-switcher-ram-wrap { margin-left: 16px; }
.ds .ds-switcher-panel { min-width: 500px; padding: 18px 20px; border-radius: 18px;
    border: 1px solid transparent;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.36); }
.ds .ds-switcher-scroll { border-radius: 0; background: transparent; }
.ds .ds-switcher-title { font-size: 18px; font-weight: 600; }
.ds .ds-switcher-sub { font-size: 14px; }
.ds .ds-switcher-hint { font-size: 14px; font-weight: 500; padding: 7px 18px;
    border-radius: 999px; border: 1px solid transparent; }
.ds .ds-switcher-close { min-width: 48px; min-height: 48px; border-radius: 10px; }
.ds .ds-switcher-empty { padding: 36px 28px; border-radius: 20px; border: 1px solid transparent; }
.ds .ds-switcher-panel.is-cards { min-width: 0; }
.ds .ds-switcher-close.is-panel-close { min-width: 56px; min-height: 56px; border-radius: 28px; }
.ds .ds-ram { font-size: 13px; font-weight: 500; font-feature-settings: "tnum"; }
.ds progressbar.ds-ram-bar trough { min-height: 5px; border-radius: 999px; }
.ds progressbar.ds-ram-bar progress { min-height: 5px; border-radius: 999px; }
.ds .ds-switcher-scroll.is-cards { background: transparent; }
.ds .ds-card-row { padding: 10px 36px 14px 36px; }
.ds .ds-card { padding: 12px; border-radius: 20px; border: 2px solid transparent;
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.24); }
.ds .ds-card.is-active { border-width: 3px; }
.ds .ds-card-head { padding: 2px 4px 8px 4px; }
.ds .ds-card-title { font-size: 17px; font-weight: 700; }
.ds .ds-card-sub { font-size: 13px; }
.ds .ds-card-tag { font-size: 12px; font-weight: 600; padding: 2px 8px; border-radius: 999px; }
.ds .ds-card-dot { min-width: 9px; min-height: 9px; border-radius: 999px; }
.ds .ds-card-x { min-width: 38px; min-height: 38px; border-radius: 999px; padding: 0; border: none;
    box-shadow: none; }
.ds .ds-card-preview { border-radius: 12px; border: 1px solid transparent; }
.ds .ds-pair-div { min-width: 6px; border-radius: 3px; }
.ds .ds-card-body { border-radius: 12px; padding: 0; }
.ds .ds-card-fallback { border-radius: 12px; }
.ds .ds-btn.is-secondary { min-height: 38px; padding: 6px 16px; border-radius: 999px;
    font-size: 14px; font-weight: 600; border: 1px solid transparent; }
.ds .ds-card-body.is-tint-0 { background: #2e6e58; }
.ds .ds-card-body.is-tint-1 { background: #2f5d8a; }
.ds .ds-card-body.is-tint-2 { background: #1b7375; }
.ds .ds-card-body.is-tint-3 { background: #a44e39; }
.ds .ds-card-body.is-tint-4 { background: #46568b; }
.ds .ds-card-body.is-tint-5 { background: #8e5f1c; }
.ds .ds-card-body.is-tint-6 { background: #6d4973; }
.ds .ds-card-body.is-tint-7 { background: #356847; }

.ds.ds-vol-backdrop { background: transparent; }
.ds .ds-vol-wrap { border-radius: 18px; box-shadow: 0 14px 36px rgba(0, 0, 0, 0.28); }
.ds .ds-vol-card { padding: 14px 16px; }
.ds .ds-vol-title { font-size: 18px; font-weight: 700; }
.ds .ds-vol-out { font-size: 14px; font-weight: 400; }
.ds .ds-vol-pct { font-size: 26px; font-weight: 700; font-stretch: condensed;
                  font-feature-settings: "tnum"; }
.ds .ds-vol-level { min-height: 48px; }
.ds .ds-vol-level .ds-seg { min-height: 18px; border-radius: 3px; }
.ds .ds-vol-level .ds-seg.is-cur { min-height: 36px; }
.ds .ds-vol-mute { min-height: 44px; padding: 0 16px; border-radius: 10px; }
.ds .ds-vol-mute label { font-size: 16px; font-weight: 600; }

window.ds-qs-win,
window.ds-qs-win.ds.ds-light,
window.ds-qs-win.ds.ds-dark { background: transparent; background-image: none; }
window.ds-qs-win .ds-modal-backdrop { padding: 14px 16px 16px 16px; }
.ds .ds-qs-panel { padding: 10px 18px 18px 18px; border-radius: 18px;
    border: 1px solid transparent;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.44), 0 3px 10px rgba(0, 0, 0, 0.24); }
.ds .ds-qs-handle { min-width: 40px; min-height: 4px; border-radius: 999px; margin-bottom: 2px; }
.ds .ds-qs-title { font-size: 18px; font-weight: 700; }
.ds .ds-qs-hint { font-size: 13px; }
.ds .ds-qs-card { border-radius: 12px; border: 1px solid transparent; padding: 12px 14px; }
.ds .ds-qs-sep { min-height: 1px; margin: 8px 0; }
.ds .ds-qs-lbl { font-size: 15px; font-weight: 600; }
.ds .ds-qs-sub { font-size: 13px; }
.ds .ds-qs-pct { font-size: 18px; font-weight: 700; font-stretch: condensed;
                 font-feature-settings: "tnum"; }
.ds .ds-qs-tile { min-height: 62px; padding: 10px 14px; border-radius: 12px;
                  border: 1px solid transparent; }
.ds .ds-qs-tile-title { font-size: 15px; font-weight: 600; }
.ds .ds-qs-tile-sub { font-size: 13px; }
.ds .ds-qs-media { min-height: 68px; border-radius: 12px; border: 1px solid transparent;
                   padding: 10px 12px 10px 14px; }
.ds .ds-qs-media-art { min-width: 44px; min-height: 44px; border-radius: 10px; }
.ds .ds-qs-panel.is-compact { padding-top: 8px; padding-bottom: 12px; }
.ds .ds-qs-panel.is-compact .ds-qs-title { font-size: 16px; }
.ds .ds-qs-panel.is-compact .ds-qs-card { padding: 7px 14px; }
.ds .ds-qs-panel.is-compact .ds-qs-sep { margin: 4px 0; }
.ds .ds-qs-panel.is-compact .ds-qs-tile { min-height: 48px; padding: 3px 14px; }
.ds .ds-qs-panel.is-compact .ds-qs-media { min-height: 48px; padding: 3px 12px 3px 14px; }
.ds .ds-qs-mbtn { min-width: 48px; min-height: 48px; border-radius: 10px; padding: 0; }

window.ds-hp-win,
window.ds-hp-win.ds.ds-light,
window.ds-hp-win.ds.ds-dark { background: transparent; background-image: none; box-shadow: none; }
.ds .ds-hp-rail { padding: 16px 10px 12px 10px; }
.ds .ds-hp-head { min-height: 50px; }
.ds .ds-hp-room { min-height: 60px; padding: 0 12px; margin-bottom: 2px; border-radius: 10px; }
.ds .ds-hp-room-name { font-size: 18px; font-weight: 600; }
.ds .ds-hp-room-sub { font-size: 14px; font-weight: 500; }
.ds .ds-hp-off { min-height: 50px; margin-top: 8px; border-radius: 8px; border: 1px solid transparent; }
.ds .ds-hp-off label { font-size: 16px; font-weight: 600; }
.ds .ds-hp-body { padding: 14px 0 0 0; }
.ds .ds-hp-top { min-height: 48px; margin: 0 20px 12px 20px; }
.ds .ds-hp-sum { font-size: 17px; font-weight: 600; }
.ds .ds-hp-x { min-width: 48px; min-height: 48px; border-radius: 8px; }
.ds .ds-hp-act { min-height: 48px; padding: 0 16px; margin-left: 4px; border-radius: 8px; }
.ds .ds-hp-act label { font-size: 16px; font-weight: 600; }
.ds .ds-hp-grid { margin: 0 20px 20px 20px; }
.ds .ds-hp-tile { padding: 14px 16px 12px 16px; border-radius: 14px; }
.ds .ds-hp-name { font-size: 18px; font-weight: 600; }
.ds .ds-hp-state { font-size: 15px; font-weight: 500; }
.ds .ds-hp-tile.is-sensor .ds-hp-name { font-size: 15px; font-weight: 500; }
.ds .ds-hp-tile.is-sensor .ds-hp-state { font-size: 18px; font-weight: 600; }
.ds .ds-hp-more { min-width: 52px; min-height: 52px; margin: 2px 2px 0 0; padding: 0; border-radius: 12px; }
.ds .ds-hp-det { padding: 28px; }
.ds .ds-hp-det-tools { margin: 12px 12px 0 0; }
.ds .ds-hp-det-tools .ds-hp-x { margin-left: 4px; }
.ds .ds-hp-det-title { font-size: 25px; font-weight: 700; }
.ds .ds-hp-det-dim { font-size: 16px; font-weight: 500; margin-top: 2px; }
.ds .ds-hp-det-big { font-size: 60px; font-weight: 700; margin-top: 10px; }
.ds .ds-hp-det-big.is-text { font-size: 38px; margin-top: 18px; margin-bottom: 8px; }
.ds .ds-hp-det-pm { margin-top: 10px; }
.ds .ds-hp-det-dots { margin-top: 12px; }
.ds .ds-hp-dot { min-width: 48px; min-height: 48px; padding: 0; border-radius: 24px; }
.ds .ds-hp-det-btns { margin-top: 12px; }
.ds .ds-hp-btn { min-height: 56px; padding: 0 8px; border-radius: 8px; }
.ds .ds-hp-btn label { font-size: 17px; font-weight: 600; }
.ds .ds-hp-btn.is-step { min-height: 60px; }
.ds .ds-hp-btn.is-step label { font-size: 34px; font-weight: 500; }
.ds .ds-hp-det-rows { margin-top: 6px; }
.ds .ds-hp-segs { margin: 118px 20px 0 0; }
.ds .ds-hp-seg { border-radius: 10px; }
.ds .ds-hp-top .ds-hp-seg { margin: 0 8px 0 12px; }
.ds .ds-hp-segb { min-height: 48px; padding: 0 18px; border-radius: 10px; }
.ds .ds-hp-segs .ds-hp-segb { padding: 0 14px; }
.ds .ds-hp-segb label { font-size: 16px; font-weight: 600; }
.ds .ds-hp-row { min-height: 48px; padding: 0; border-radius: 8px; }
.ds .ds-hp-row label { font-size: 16px; font-weight: 500; }

window.ds-toast-win,
window.ds-toast-win.ds.ds-light,
window.ds-toast-win.ds.ds-dark { background: transparent; background-image: none; box-shadow: none; }
window.ds-edge-win,
window.ds-edge-win.ds.ds-light,
window.ds-edge-win.ds.ds-dark { background: rgba(0, 0, 0, 0.004); background-image: none; min-height: 2px; }
.ds .ds-toast-pill { min-height: 36px; padding: 7px 15px; margin: 14px 20px 10px 20px;
                     border-radius: 999px; border: 1px solid transparent;
                     box-shadow: 0 8px 22px rgba(0, 0, 0, 0.28); }
.ds .ds-toast-lbl { font-size: 14px; font-weight: 600; font-feature-settings: "tnum"; }

window.ds-ann-win,
window.ds-ann-win.ds { background: transparent; background-image: none; box-shadow: none; }

window.ds-frame-win,
window.ds-frame-win.ds.ds-dark { background: transparent; background-image: none; box-shadow: none; }
.ds.ds-frame-info { background: none; padding: 40px 48px 36px 48px; color: #f8fafb; }
.ds.ds-frame-info label { color: #f8fafb; text-shadow: 0 1px 3px rgba(0, 0, 0, 0.45); }
.ds.ds-frame-info .ds-frame-chip { font-size: 18px; font-weight: 500; }
.ds.ds-frame-info .ds-frame-chip.is-num { font-size: 26px; font-weight: 700;
    font-feature-settings: "tnum"; }

window.ds-splash-win,
window.ds-splash-win.ds.ds-light,
window.ds-splash-win.ds.ds-dark { background: transparent; background-image: none; box-shadow: none; }
.ds .ds-splash-title { font-size: 26px; font-weight: 700; font-stretch: condensed; }
.ds .ds-splash-sub { font-size: 16px; font-weight: 400; }

window.ds-live-win.ds,
window.ds-exit-win,
window.ds-exit-win.ds.ds-light,
window.ds-exit-win.ds.ds-dark { background: transparent; background-image: none; box-shadow: none; }
.ds .ds-exit-card { border-radius: 0px; }
.ds .ds-exit-hdr { padding: 0px 14px; border-bottom: 1px solid transparent; }
.ds .ds-exit-hdr-title { font-size: 16px; font-weight: 600; font-stretch: condensed; }

.ds .ds-dock-frame.is-wg-0 { background: #2e6e58; }
.ds .ds-dock-frame.is-wg-1 { background: #2f5d8a; }
.ds .ds-dock-frame.is-wg-2 { background: #1b7375; }
.ds .ds-dock-frame.is-wg-3 { background: #a44e39; }
.ds .ds-dock-frame.is-wg-4 { background: #46568b; }
.ds .ds-dock-frame.is-wg-5 { background: #8e5f1c; }
.ds .ds-dock-frame.is-wg-6 { background: #6d4973; }
.ds .ds-dock-frame.is-wg-7 { background: #356847; }
.ds .ds-dock-frame.is-app-calendar { background: #1967d2; }
.ds .ds-dock-frame.is-app-maps { background: #1e8e3e; }
.ds .ds-dock-frame.is-app-yt_music { background: #d91e36; }
.ds .ds-dock-frame.is-app-notes { background: #d97706; }
.ds .ds-dock-frame.is-app-radio { background: #6d28d9; }
.ds .ds-dock-frame.is-app-weather { background: #0284c7; }
.ds .ds-dock-frame.is-app-news { background: #0f766e; }
.ds .ds-dock-frame.is-app-browser { background: #1a73e8; }
.ds .ds-dock-name { font-size: 14px; font-weight: 600; }
.ds .ds-dock-sub { font-size: 11px; font-weight: 500; opacity: 0.78; }
.ds .ds-dock-btn.is-dimmed .ds-dock-frame { opacity: 0.42; }
.ds .ds-dock-btn.is-dimmed .ds-dock-name { opacity: 0.72; }
.ds .ds-dock-btn.is-dense .ds-dock-name { font-size: 13px; }
/* Kezdőlap widgetjei (widget_board.py): mindkét témában ugyanaz, mert a kártya képe adja a hátteret; a .ds-home
   azért kell, hogy a téma színei ne írják felül */
.ds.ds-home .ds-wg-control { min-width: 0; min-height: 0; border-radius: 999px; background: #ffffff; }
.ds.ds-home .ds-wg-failed { font-size: 17px; font-weight: 500; color: rgba(255, 255, 255, 0.72); padding: 0 12px; }
.ds.ds-home .ds-wg-hint { font-size: 22px; font-weight: 500; color: rgba(255, 255, 255, 0.85);
                          text-shadow: 0 1px 10px rgba(0, 0, 0, 0.7); padding: 0 24px; }
.ds.ds-home .ds-wg-x { min-width: 0; min-height: 0; padding: 0; border-radius: 999px; background: rgba(6, 11, 17, 0.34); }
.ds.ds-home .ds-wg-x:active { background: rgba(6, 11, 17, 0.6); }
.ds .ds-wg-dim { background: rgba(6, 11, 17, 0.5); }
.ds .ds-wg-ghost { border: 3px dashed #ffffff; border-radius: 30px; }
.ds.ds-home .ds-wg-note { font-size: 19px; font-weight: 600; color: #0d131a; background: #f2f5f7; border-radius: 10px;
                          padding: 10px 20px; }
.ds .ds-wg-tray { background: #101a26; padding: 0 24px; }
.ds.ds-home .ds-wg-tray label { color: #f2f5f7; }
.ds.ds-home .ds-wg-tray .ds-row-sub { color: #a3abb4; }
.ds.ds-home .ds-wg-item, .ds.ds-home .ds-wg-item:hover, .ds.ds-home .ds-wg-item:focus {
    background: none; padding: 6px 12px; border-radius: 14px; }
.ds.ds-home .ds-wg-item:active { background: rgba(255, 255, 255, 0.10); }
.ds .ds-wg-acts { min-width: 288px; }
.ds.ds-home .ds-wg-acts .ds-btn { min-height: 46px; padding: 0 10px; border-radius: 10px; border-color: transparent; }
.ds.ds-home .ds-wg-acts .ds-btn:not(.is-primary) { background: #24313f; }
.ds.is-tight .ds-wg-acts .ds-btn { min-height: 44px; }
.ds.is-tight .ds-glass-card { padding: 8px 16px; }
.ds.is-tight .ds-wx-sep { margin: 2px 0; }
.ds.is-tight .ds-home-timer-num { font-size: 40px; margin-top: -4px; margin-bottom: -4px; }
.ds.is-tight .ds-glass-dock { padding: 6px 8px; }
.ds.is-tight .ds-dock-btn.is-narrow { min-width: 60px; padding: 4px 1px; }
.ds.is-tight .ds-dock-btn.is-narrow .ds-dock-name { font-size: 12px; }
.ds.is-tight .ds-dock-btn.is-tiny .ds-dock-name { font-size: 11px; }
.ds .ds-wp-card { padding: 6px; border-radius: 10px; border: 2px solid transparent; }
.ds .ds-wp-title { font-size: 15px; font-weight: 500; margin-top: 6px; }
.ds .ds-wp-card.is-sel .ds-wp-title { font-weight: 700; }

.ds .ds-btn { font-size: 17px; font-weight: 600; min-height: 44px; padding: 0 20px;
              border-radius: 8px; }
.ds .ds-btn label { font-size: 17px; font-weight: 600; }

.ds .ds-level { min-height: 44px; }
.ds .ds-seg { min-height: 14px; border-radius: 2px; }
.ds .ds-seg.is-cur { min-height: 30px; }

.ds switch.ds-switch { min-width: 52px; min-height: 30px; padding: 0; border: none;
                       border-radius: 8px; box-shadow: none; background-image: none; }
.ds switch.ds-switch slider { min-width: 24px; min-height: 24px; margin: 3px;
                              border-radius: 6px; border: none; box-shadow: none;
                              background-image: none; }
.ds switch.ds-switch image { opacity: 0; }

.ds .ds-choice { border-radius: 8px; padding: 3px; }
.ds .ds-choice-opt { min-height: 42px; padding: 0 18px; border-radius: 6px; border: 2px solid transparent; }
.ds .ds-choice-opt label { font-size: 17px; font-weight: 500; }
.ds .ds-choice-opt.is-sel label { font-weight: 700; }
.ds .ds-choice.is-compact .ds-choice-opt { min-height: 36px; padding: 0 14px; }
.ds .ds-choice.is-compact .ds-choice-opt label { font-size: 16px; }
.ds .ds-swatch { min-width: 14px; min-height: 14px; border-radius: 4px;
               border: 1px solid rgba(13, 19, 26, 0.14); }

.ds .ds-radio { min-width: 22px; min-height: 22px; border-radius: 999px; }
.ds .ds-radio-in { min-width: 12px; min-height: 12px; border-radius: 999px; margin: 5px; }
.ds .ds-dot { min-width: 10px; min-height: 10px; border-radius: 999px; }

.ds .ds-spinner { min-width: 22px; min-height: 22px; }
.ds .ds-btn.is-square { min-width: 44px; padding: 0; }
.ds .ds-btn.is-square label { font-size: 20px; }
.ds .ds-meter-seg { min-width: 7px; min-height: 12px; border-radius: 2px; }
.ds .ds-app-icon { min-width: 36px; min-height: 36px; }
.ds entry.ds-entry, .ds passwordentry.ds-entry { min-height: 48px; padding: 0 14px;
    border-radius: 8px; border: 2px solid transparent; box-shadow: none;
    background-image: none; font-size: 18px; outline: none; }
.ds entry.ds-entry text, .ds passwordentry.ds-entry text { font-size: 18px; }
"""

# {T} = a téma gyökérszelektora (.ds.ds-light / .ds.ds-dark)
COLORS = """
{T} {{ background: {rail}; color: {fg}; }}
{T} label {{ color: {fg}; }}
{T} .ds-rail, {T} .ds-rail-head {{ background: {rail}; }}
{T} .ds-rail label {{ color: {rail_fg}; }}
{T} .ds-rail .ds-rail-sum, {T} .ds-rail .ds-rail-foot label {{ color: {rail_dim}; }}
{T} .ds-rail-item, {T} .ds-rail-foot {{ background: transparent; }}
{T} .ds-rail-item:active, {T} .ds-rail-foot:active {{ background: {rail_press}; }}
{T} .ds-rail-item.is-open {{ background: {rail_sel}; }}
{T} .ds-rail-item.is-open:active {{ background: {rail_sel_press}; }}
{T} .ds-rail-item.is-open .ds-rail-sum {{ color: {rail_sel_dim}; }}
{T} .ds-rail-bar {{ background: transparent; }}
{T} .ds-rail-item.is-open .ds-rail-bar {{ background: {rail_mark}; }}
{T} .ds-sheet, {T} .ds-page {{ background: {sheet}; }}
{T} .ds-dim, {T} .ds-row-sub, {T} .ds-status, {T} .ds-note, {T} .ds-section,
{T} .ds-chev {{ color: {dim}; }}
{T} .ds-plate, {T} .ds-plate-scroll {{ background: {sheet}; }}
{T} .ds-row, {T} .ds-cell, {T} .ds-star, {T} .ds-side {{ background: {plate}; }}
{T} button.ds-row:active, {T} button.ds-star:active {{ background: {plate_press}; }}
{T} button.ds-room-head {{ background: transparent; }}
{T} .ds-foot {{ background: {plate}; border-top-color: {seg_off}; }}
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
{T} .ds-choice-opt.has-swatch.is-sel,
{T} .ds-choice-opt.has-swatch.is-sel:active {{ background: {rail_sel}; border-color: {accent_mark}; }}
{T} .ds-choice-opt.has-swatch.is-sel label {{ color: {rail_fg}; }}
{T} .ds-radio {{ background: {plate}; border: 2px solid {track_off}; }}
{T} .ds-radio.is-sel {{ border-color: {accent_mark}; }}
{T} .ds-radio.is-sel .ds-radio-in {{ background: {accent_mark}; }}
{T} .ds-dot-linux {{ background: {dot_linux}; }}
{T} .ds-dot-app {{ background: {dot_app}; }}
{T} button:disabled, {T} button:disabled label {{ opacity: 0.4; }}
{T} .ds-spinner {{ color: {accent_mark}; }}
{T} .ds-meter-seg {{ background: {seg_off}; }}
{T} .ds-meter-seg.is-on {{ background: {accent_mark}; }}
{T} entry.ds-entry, {T} passwordentry.ds-entry {{ background: {fill}; color: {fg};
    border-color: {track_off}; caret-color: {fg}; }}
{T} entry.ds-entry:focus-within, {T} passwordentry.ds-entry:focus-within {{
    border-color: {accent_mark}; }}
{T} entry.ds-entry text, {T} passwordentry.ds-entry text {{ color: {fg}; }}
{T} entry.ds-entry image, {T} passwordentry.ds-entry image {{ color: {dim}; }}

{T}.ds-home {{ background: {rail}; color: {sky_fg}; }}
{T}.ds-home .ds-sky-dim {{ color: {sky_dim}; }}
{T}.ds-home .ds-home-pill, {T}.ds-home .ds-home-pill:hover, {T}.ds-home .ds-home-pill:focus,
{T}.ds-home .ds-home-pill:focus-visible {{ background: {scrim_btn}; color: {sky_fg}; border-color: {scrim_border}; }}
{T}.ds-home .ds-home-pill:active {{ background: {scrim_btn_press}; }}
{T}.ds-home .ds-home-pill.is-warn, {T}.ds-home .ds-home-pill.is-warn:hover,
{T}.ds-home .ds-home-pill.is-warn:focus, {T}.ds-home .ds-home-pill.is-warn:active {{ background: {warn}; border-color: {warn}; color: {warn_fg}; }}
{T}.ds-home .ds-home-pill.is-warn label {{ color: {warn_fg}; }}
{T}.ds-home .ds-home-pill.is-accent, {T}.ds-home .ds-home-pill.is-accent:hover,
{T}.ds-home .ds-home-pill.is-accent:focus, {T}.ds-home .ds-home-pill.is-accent:active {{ background: {accent}; border-color: {accent}; color: {accent_fg}; }}
{T}.ds-home .ds-home-pill.is-accent label {{ color: {accent_fg}; }}
{T} .ds-glass-body {{ color: {glass_fg}; }}
{T} .ds-glass-body .ds-dim {{ color: {glass_dim}; }}
{T} .ds-glass-body .ds-wx-sep {{ background: {glass_line}; }}
{T} .ds-home-tbtn, {T} .ds-home-tbtn:hover, {T} .ds-home-tbtn:focus,
{T} .ds-home-tact, {T} .ds-home-tact:hover, {T} .ds-home-tact:focus {{ background: {glass_inner}; color: {glass_fg}; }}
{T} .ds-home-tbtn:active, {T} .ds-home-tact:active {{ background: {glass_inner_press}; }}
{T} .ds-home-tact.is-danger, {T} .ds-home-tact.is-danger:hover, {T} .ds-home-tact.is-danger:focus {{ background: {danger}; color: {danger_fg}; }}
{T} .ds-home-tact.is-danger label {{ color: {danger_fg}; }}
{T} .ds-dock-btn, {T} .ds-dock-btn:hover, {T} .ds-dock-btn:focus {{ background: transparent; color: {glass_fg}; }}
{T} .ds-dock-btn:active {{ background: {glass_inner_press}; }}
{T} .ds-dock-frame.is-cutout {{ background: {dock_frame_bg}; }}
{T} .ds-dock-frame.is-neutral {{ background: {glass_inner}; border: 1px solid {glass_line}; }}
{T} .ds-dock-frame.is-all {{ background: {accent}; }}
{T}.ds-apps {{ background: {rail}; color: {glass_fg}; }}
{T}.ds-apps .ds-title, {T}.ds-apps .ds-apps-title, {T}.ds-apps .ds-apps-name {{ color: {glass_fg}; }}
{T}.ds-apps .ds-apps-status {{ color: {glass_dim}; }}
{T}.ds-modal-backdrop {{ background: {scrim_modal}; }}
{T}.ds-vol-backdrop {{ background: transparent; }}
{T} .ds-modal-panel {{ background: {modal_bg}; color: {fg}; border-color: {modal_border}; }}
{T} .ds-modal-title {{ color: {fg}; }}
{T} .ds-modal-sub, {T} .ds-modal-note {{ color: {dim}; }}
{T} .ds-modal-count {{ color: {accent_mark}; }}
{T} .ds-switcher-scrim {{ background: {switcher_scrim}; }}
{T} .ds-switcher-topbar {{ background-image: {switcher_top_scrim}; }}
{T} .ds-switcher-heading {{ color: {fg}; }}
{T} .ds-switcher-count {{ background: {rail_sel}; color: {accent_mark}; }}
{T} .ds-switcher-panel {{ background: {modal_bg}; color: {fg}; border-color: {modal_border}; }}
{T} .ds-switcher-scroll {{ background: transparent; }}
{T} .ds-switcher-title {{ color: {fg}; }}
{T} .ds-switcher-sub {{ color: {dim}; }}
{T} .ds-switcher-hint {{ background: {modal_bg}; color: {fg}; border-color: {modal_border}; }}
{T} .ds-switcher-empty {{ background: {modal_bg}; color: {fg}; border-color: {modal_border}; }}
{T} .ds-switcher-close {{ background: {fill}; color: {fg}; }}
{T} .ds-switcher-close:active {{ background: {fill_press}; }}
{T} .ds-btn.is-secondary {{ background: {fill}; color: {fg}; border-color: {modal_border}; }}
{T} .ds-btn.is-secondary:active {{ background: {fill_press}; }}
{T} .ds-card {{ background: {modal_bg}; color: {fg}; border-color: {modal_border}; }}
{T} .ds-card.is-active {{ border-color: {accent_mark}; box-shadow: {switcher_active_glow}; }}
{T} .ds-card-title {{ color: {fg}; }}
{T} .ds-card-sub, {T} .ds-ram {{ color: {dim}; }}
{T} .ds-card-tag {{ background: {fill}; color: {dim}; }}
{T} .ds-card.is-active .ds-card-tag {{ background: {rail_sel}; color: {accent_mark}; }}
{T} .ds-card-dot {{ background: {accent_mark}; }}
{T} .ds-card-x {{ background: {fill}; color: {dim}; }}
{T} .ds-card-x:active {{ background: {fill_press}; color: {fg}; }}
{T} .ds-card-preview {{ border-color: {modal_border}; background: {sheet}; }}
{T} .ds-pair-div {{ background: {wm_bg}; }}
{T} .ds-card-fallback {{ background: linear-gradient(145deg, {sheet}, {fill}); }}
{T} .ds-card-body.is-ask {{ background: {sheet}; }}
{T} progressbar.ds-ram-bar trough {{ background: {fill}; }}
{T} progressbar.ds-ram-bar progress {{ background: {accent_mark}; }}
{T} .ds-vol-title, {T} .ds-vol-pct {{ color: {glass_fg}; }}
{T} .ds-vol-out {{ color: {glass_dim}; }}
{T} .ds-vol-level .ds-seg {{ background: {vol_seg_off}; }}
{T} .ds-vol-level .ds-seg.is-on {{ background: {accent_mark}; }}
{T} .ds-vol-mute, {T} .ds-vol-mute:hover, {T} .ds-vol-mute:focus {{ background: {glass_inner}; color: {glass_fg}; }}
{T} .ds-vol-mute:active {{ background: {glass_inner_press}; }}
{T} .ds-vol-mute.is-muted, {T} .ds-vol-mute.is-muted:hover,
{T} .ds-vol-mute.is-muted:focus {{ background: {danger}; color: {danger_fg}; }}
{T} .ds-vol-mute.is-muted label {{ color: {danger_fg}; }}
{T} .ds-qs-panel {{ background: {sheet}; color: {fg}; border-color: {modal_border}; }}
{T} .ds-qs-handle {{ background: {track_off}; }}
{T} .ds-qs-title, {T} .ds-qs-lbl, {T} .ds-qs-pct {{ color: {fg}; }}
{T} .ds-qs-hint, {T} .ds-qs-sub {{ color: {dim}; }}
{T} .ds-qs-card, {T} .ds-qs-media {{ background: {plate}; border-color: {seg_off}; }}
{T} .ds-qs-sep {{ background: {seg_off}; }}
{T} .ds-qs-tile {{ background: {plate}; color: {fg}; border-color: {seg_off}; }}
{T} .ds-qs-tile:active {{ background: {plate_press}; }}
{T} .ds-qs-tile-title {{ color: {fg}; }}
{T} .ds-qs-tile-sub {{ color: {dim}; }}
{T} .ds-qs-tile.is-on {{ background: {accent}; border-color: {accent}; color: {accent_fg}; }}
{T} .ds-qs-tile.is-on:active {{ background: {accent_press}; }}
{T} .ds-qs-tile.is-on .ds-qs-tile-title {{ color: {accent_fg}; }}
{T} .ds-qs-tile.is-on .ds-qs-tile-sub {{ color: {accent_fg}; opacity: 0.88; }}
{T} .ds-qs-tile.is-danger {{ background: {danger}; border-color: {danger}; color: {danger_fg}; }}
{T} .ds-qs-tile.is-danger .ds-qs-tile-title {{ color: {danger_fg}; }}
{T} .ds-qs-tile.is-danger .ds-qs-tile-sub {{ color: {danger_fg}; opacity: 0.88; }}
{T} .ds-qs-media-art {{ background: {rail_sel}; }}
{T} .ds-qs-mbtn {{ background: {fill}; color: {fg}; }}
{T} .ds-qs-mbtn:active {{ background: {fill_press}; }}
{T} .ds-qs-mbtn.is-play {{ background: {accent}; color: {accent_fg}; }}
{T} .ds-qs-mbtn.is-play:active {{ background: {accent_press}; }}
{T} .ds-hp-panel {{ background: {hp_sheet}; color: {fg}; }}
{T} .ds-hp-rail {{ background: {hp_rail}; }}
{T} .ds-hp-room, {T} .ds-hp-off, {T} .ds-hp-x, {T} .ds-hp-act {{ background: transparent; color: {fg}; }}
{T} .ds-hp-room:active, {T} .ds-hp-off:active, {T} .ds-hp-x:active, {T} .ds-hp-act:active {{ background: {hp_sel}; }}
{T} .ds-hp-act.is-main {{ background: {hp_on}; color: {hp_on_fg}; }}
{T} .ds-hp-act.is-main:active {{ background: {hp_on_press}; }}
{T} .ds-hp-act.is-main label {{ color: {hp_on_fg}; }}
{T} .ds-hp-off {{ background: {hp_tile}; border-color: {hp_sel}; }}
{T} .ds-hp-off:active {{ background: {hp_tile_press}; }}
{T} .ds-hp-room-sub {{ color: {hp_dim}; }}
{T} .ds-hp-room.is-open {{ background: {hp_open}; color: {hp_open_fg}; }}
{T} .ds-hp-room.is-open:active {{ background: {hp_open_press}; }}
{T} .ds-hp-room.is-open .ds-hp-room-name {{ color: {hp_open_fg}; }}
{T} .ds-hp-room.is-open .ds-hp-room-sub {{ color: {hp_open_dim}; }}
{T} .ds-hp-tile {{ background: {hp_tile}; color: {fg}; }}
{T} .ds-hp-tile:active {{ background: {hp_tile_press}; }}
{T} .ds-hp-tile .ds-hp-state, {T} .ds-hp-tile.is-sensor .ds-hp-name {{ color: {hp_dim}; }}
{T} .ds-hp-tile.is-sensor .ds-hp-state {{ color: {fg}; }}
{T} .ds-hp-tile.is-on {{ background: {hp_on}; color: {hp_on_fg}; }}
{T} .ds-hp-tile.is-on:active {{ background: {hp_on_press}; }}
{T} .ds-hp-tile.is-on .ds-hp-name {{ color: {hp_on_fg}; }}
{T} .ds-hp-tile.is-on .ds-hp-state {{ color: {hp_on_dim}; }}
{T} .ds-hp-more, {T} .ds-hp-dot, {T} .ds-hp-row {{ background: transparent; color: {fg}; }}
{T} .ds-hp-more:active, {T} .ds-hp-row:active {{ background: alpha(currentColor, 0.10); }}
{T} .ds-hp-det {{ background: transparent; color: {fg}; }}
{T} .ds-hp-det-dim {{ color: {hp_dim}; }}
{T} .ds-hp-seg {{ background: {hp_tile}; }}
{T} .ds-hp-segb {{ background: transparent; color: {fg}; }}
{T} .ds-hp-segb:active {{ background: {hp_tile_press}; }}
{T} .ds-hp-segb.is-on {{ background: {hp_on}; }}
{T} .ds-hp-segb.is-on:active {{ background: {hp_on_press}; }}
{T} .ds-hp-segb.is-on label {{ color: {hp_on_fg}; }}
{T} .ds-hp-btn {{ background: {hp_tile}; color: {fg}; }}
{T} .ds-hp-btn:active {{ background: {hp_tile_press}; }}
{T} .ds-hp-btn.is-on {{ background: {hp_on}; color: {hp_on_fg}; }}
{T} .ds-hp-btn.is-on:active {{ background: {hp_on_press}; }}
{T} .ds-hp-btn.is-on label {{ color: {hp_on_fg}; }}
{T} .ds-hp-btn.is-ask {{ background: {hp_warn}; }}
{T} .ds-hp-btn.is-ask label {{ color: {hp_warn_fg}; }}
{T} .ds-hp-tile.is-warn {{ background: {hp_warn}; color: {hp_warn_fg}; }}
{T} .ds-hp-tile.is-warn .ds-hp-name, {T} .ds-hp-tile.is-warn .ds-hp-state {{ color: {hp_warn_fg}; }}
{T} .ds-toast-pill {{ background: {modal_bg}; border-color: {modal_border}; color: {fg}; }}
{T} .ds-toast-lbl {{ color: {fg}; }}
{T} .ds-splash-bg {{ background: {sheet}; color: {fg}; }}
{T} .ds-splash-title {{ color: {fg}; }}
{T} .ds-splash-sub {{ color: {dim}; }}
{T} .ds-exit-card {{ background: {sheet}; color: {fg}; }}
{T} .ds-exit-hdr {{ background: {wm_active_bg}; color: {wm_fg}; border-top: 1px solid {wm_active_border}; border-left: 1px solid {wm_active_border}; border-right: 1px solid {wm_active_border}; border-bottom: none; }}
{T} .ds-exit-hdr-title {{ color: {wm_fg}; }}
{T} entry.ds-apps-search {{ background: {glass_inner}; border-color: {glass_line};
    color: {glass_fg}; caret-color: {glass_fg}; }}
{T} entry.ds-apps-search:focus-within {{ border-color: {accent_mark}; }}
{T} entry.ds-apps-search text {{ color: {glass_fg}; }}
{T} entry.ds-apps-search image {{ color: {glass_dim}; }}
{T} .ds-apps-filter {{ background: {glass_inner}; border-color: {glass_line}; }}
{T} .ds-apps-filter-btn, {T} .ds-apps-filter-btn:hover, {T} .ds-apps-filter-btn:focus {{ background: transparent; color: {glass_fg}; }}
{T} .ds-apps-filter-btn:active {{ background: {glass_inner_press}; }}
{T} .ds-apps-filter-btn.is-sel, {T} .ds-apps-filter-btn.is-sel:hover,
{T} .ds-apps-filter-btn.is-sel:focus {{ background: {accent}; color: {accent_fg}; }}
{T} .ds-apps-filter-btn.is-sel label {{ color: {accent_fg}; }}
{T} .ds-apps-tile, {T} .ds-apps-tile:hover, {T} .ds-apps-tile:focus {{ background: transparent; color: {glass_fg}; }}
{T} .ds-apps-tile:active {{ background: {glass_inner_press}; }}
{T} .ds-apps-empty {{ background: {glass_inner}; border: 1px solid {glass_line}; color: {glass_fg}; }}
{T} .ds-coil {{ color: {coil_text}; }}
{T} .ds-wp-card, {T} .ds-wp-card:hover, {T} .ds-wp-card:focus {{ background: {fill}; border-color: transparent; }}
{T} .ds-wp-card:active {{ background: {fill_press}; }}
{T} .ds-wp-card.is-sel, {T} .ds-wp-card.is-sel:hover, {T} .ds-wp-card.is-sel:focus {{ background: {rail_sel}; border-color: {accent_mark}; }}
{T} .ds-wp-title {{ color: {fg}; }}
{T} .ds-wp-card.is-sel .ds-wp-title {{ color: {rail_mark}; }}
{T} .ds-dock-btn.is-running .ds-dock-dot,
{T} .ds-apps-tile.is-running .ds-dock-dot {{ background: {dock_dot_fg}; }}
window.alarm {T}.ds-home {{ background: {coil}; color: #111111; }}
window.alarm {T}.ds-home label, window.alarm {T}.ds-home .ds-sky-dim,
window.alarm {T}.ds-home .ds-glass-body, window.alarm {T}.ds-home .ds-dim,
window.alarm {T}.ds-home .ds-coil {{ color: #111111; }}
window.alarm {T}.ds-home .ds-home-pill, window.alarm {T}.ds-home .ds-home-tact,
window.alarm {T}.ds-home .ds-dock-btn {{ background: rgba(17, 17, 17, 0.14); color: #111111; border-color: rgba(17, 17, 17, 0.25); }}
window.alarm {T}.ds-home .ds-dock-btn.is-running .ds-dock-dot {{ background: #111111; }}
window.alarm {T}.ds-home .ds-home-tact.is-danger {{ background: #111111; color: {coil}; }}
window.alarm {T}.ds-home .ds-home-tact.is-danger label {{ color: {coil}; }}
"""


# ---------------------------------------------------------------- ikonok
def icon_svg(src, color, size):
    """Egy src/icons/*.svg szövege adott színnel és pontos képpontmérettel (a 24-es
    viewBox megmarad, csak a kimeneti méret és a currentColor cserélődik)."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
        raise ValueError(f"érvénytelen szín: {color!r}")
    size = max(1, int(size))
    out = re.sub(r'(<svg\b[^>]*?)\swidth="[^"]*"', rf'\1 width="{size}"', src, count=1)
    out = re.sub(r'(<svg\b[^>]*?)\sheight="[^"]*"', rf'\1 height="{size}"', out, count=1)
    return out.replace("currentColor", color)


def icon_colors(name, accent=None):
    """(alap, kiválasztott) ikonszín a sávban az adott témához és kiemelőszínhez."""
    p = palette(name, accent)
    return p["rail_icon"], p["rail_mark"]


def build_motion_css():
    """Minden animációs keyframe, átmenet és nyomás-effekt a központi MOTION/EASING konstansokból."""
    m = MOTION
    eo = EASING["out"]
    ei = EASING["in"]
    eio = EASING["in_out"]
    return f"""
/* Egységes gombnyomás-effekt (csak animációk BE mellett; GPU-barát transform + szín) */
window:not(.no-anim) .ds .ds-btn,
window:not(.no-anim) .ds .ds-modal-btn,
window:not(.no-anim) .ds .ds-home-pill,
window:not(.no-anim) .ds .ds-home-tbtn,
window:not(.no-anim) .ds .ds-home-tact,
window:not(.no-anim) .ds .ds-qs-tile,
window.ds.ds-hp-win:not(.no-anim) .ds-hp-tile,
window:not(.no-anim) .ds .ds-qs-mbtn,
window:not(.no-anim) .ds .ds-choice-opt,
window:not(.no-anim) .ds .ds-switcher-close,
window:not(.no-anim) .ds .ds-wp-card,
window:not(.no-anim) .ds .ds-apps-filter-btn,
window:not(.no-anim) .ds .ds-vol-mute,
window:not(.no-anim) .ds .ds-dock-btn,
window:not(.no-anim) .ds .ds-apps-tile,
window:not(.no-anim) .ds button.ds-row,
window:not(.no-anim) .ds .ds-rail-item,
.ds.ds-modal-backdrop:not(.no-anim) .ds-btn,
.ds.ds-modal-backdrop:not(.no-anim) .ds-modal-btn,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-tile,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-mbtn,
.ds.ds-modal-backdrop:not(.no-anim) .ds-switcher-close {{
    transition: transform {m["press"]}ms {eio}, background-color {m["press"]}ms {eio}, opacity {m["press"]}ms {eio};
}}
window:not(.no-anim) .ds .ds-btn:active,
window:not(.no-anim) .ds .ds-modal-btn:active,
window:not(.no-anim) .ds .ds-home-pill:active,
window:not(.no-anim) .ds .ds-home-tbtn:active,
window:not(.no-anim) .ds .ds-home-tact:active,
window:not(.no-anim) .ds .ds-qs-tile:active,
window.ds.ds-hp-win:not(.no-anim) .ds-hp-tile:active,
window:not(.no-anim) .ds .ds-qs-mbtn:active,
window:not(.no-anim) .ds .ds-choice-opt:active,
window:not(.no-anim) .ds .ds-switcher-close:active,
window:not(.no-anim) .ds .ds-wp-card:active,
window:not(.no-anim) .ds .ds-apps-filter-btn:active,
window:not(.no-anim) .ds .ds-vol-mute:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-btn:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-modal-btn:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-tile:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-mbtn:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-switcher-close:active {{
    transform: scale(0.96);
}}
window:not(.no-anim) .ds .ds-dock-btn:active,
window:not(.no-anim) .ds .ds-apps-tile:active {{
    transform: scale(0.94);
}}
window:not(.no-anim) .ds button.ds-row:active,
window:not(.no-anim) .ds .ds-rail-item:active {{
    transform: scale(0.99);
}}
window:not(.no-anim) .ds switch.ds-switch,
window:not(.no-anim) .ds switch.ds-switch slider {{
    transition: all 140ms {eio};
}}

/* Modal / párbeszédablak / bekapcsoló menü nyitás + zárás */
@keyframes ds-scrim-in {{
  from {{ opacity: 0; }}
  to {{ opacity: 1; }}
}}
@keyframes ds-scrim-out {{
  from {{ opacity: 1; }}
  to {{ opacity: 0; }}
}}
@keyframes ds-modal-in {{
  from {{ opacity: 0; transform: translateY(10px) scale(0.96); }}
  to {{ opacity: 1; transform: translateY(0) scale(1); }}
}}
@keyframes ds-modal-out {{
  from {{ opacity: 1; transform: translateY(0) scale(1); }}
  to {{ opacity: 0; transform: translateY(8px) scale(0.96); }}
}}
.ds.ds-modal-backdrop:not(.no-anim).is-open {{
    animation: ds-scrim-in {m["modal"]}ms {eo} forwards; }}
.ds.ds-modal-backdrop:not(.no-anim).is-closing {{
    animation: ds-scrim-out {m["modal_out"]}ms {ei} forwards; }}
.ds.ds-modal-backdrop:not(.no-anim).is-open .ds-modal-panel {{
    animation: ds-modal-in {m["modal"]}ms {eo} forwards; }}
.ds.ds-modal-backdrop:not(.no-anim).is-closing .ds-modal-panel {{
    animation: ds-modal-out {m["modal_out"]}ms {ei} forwards; }}

/* Leállítás előtti elhalványulás: a kép egyenletesen sötétül, alatta a monitor lépésekben halványul */
.ds-dim-cover {{ background: #000; opacity: 0; }}
.ds-dim-cover.is-on {{ opacity: 0.35; }}
.ds-dim-cover:not(.no-anim) {{ transition: opacity {m["dim"]}ms linear; }}

/* Appváltó nyitás, zárás és kártya-bezárás */
@keyframes ds-switcher-in {{
  from {{ opacity: 0; transform: translateY(22px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}
@keyframes ds-switcher-out {{
  from {{ opacity: 1; transform: translateY(0); }}
  to {{ opacity: 0; transform: translateY(20px); }}
}}
@keyframes ds-card-out {{
  from {{ opacity: 1; transform: translateY(0) scale(1); }}
  to {{ opacity: 0; transform: translateY(-48px) scale(0.94); }}
}}
.ds.ds-modal-backdrop:not(.no-anim).is-open .ds-switcher-panel,
.ds.ds-modal-backdrop:not(.no-anim).is-open .ds-switcher-content {{
    animation: ds-switcher-in {m["switcher"]}ms {eo} forwards; }}
.ds.ds-modal-backdrop:not(.no-anim).is-closing .ds-switcher-panel,
.ds.ds-modal-backdrop:not(.no-anim).is-closing .ds-switcher-content {{
    animation: ds-switcher-out {m["switcher_out"]}ms {ei} forwards; }}
window:not(.no-anim) .ds .ds-card.is-closing,
.ds.ds-modal-backdrop:not(.no-anim) .ds-card.is-closing {{
    animation: ds-card-out {m["card_close"]}ms {ei} forwards; }}

/* Gyorsbeállítások panel nyitás + zárás */
@keyframes ds-qs-in {{
  from {{ opacity: 0; transform: translateY(28px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}
@keyframes ds-qs-out {{
  from {{ opacity: 1; transform: translateY(0); }}
  to {{ opacity: 0; transform: translateY(24px); }}
}}
.ds.ds-modal-backdrop:not(.no-anim).is-open .ds-qs-panel {{
    animation: ds-qs-in {m["qs"]}ms {eo} forwards; }}
.ds.ds-modal-backdrop:not(.no-anim).is-closing .ds-qs-panel {{
    animation: ds-qs-out {m["qs_out"]}ms {ei} forwards; }}

/* Kezdőlapi hangerő gyorspanel nyitás + zárás */
@keyframes ds-vol-in {{
  from {{ opacity: 0; transform: translateY(-6px) scale(0.97); }}
  to {{ opacity: 1; transform: translateY(0) scale(1); }}
}}
@keyframes ds-vol-out {{
  from {{ opacity: 1; transform: translateY(0) scale(1); }}
  to {{ opacity: 0; transform: translateY(-6px) scale(0.97); }}
}}
.ds:not(.no-anim) .ds-vol-wrap.is-open {{
    animation: ds-vol-in {m["popover"]}ms {eo} forwards; }}
.ds:not(.no-anim) .ds-vol-wrap.is-closing {{
    animation: ds-vol-out {m["popover_out"]}ms {ei} forwards; }}

/* Toast beúszás + elhalványulás */
@keyframes ds-toast-in {{
  from {{ opacity: 0; transform: translateY(10px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}
@keyframes ds-toast-out {{
  from {{ opacity: 1; transform: translateY(0); }}
  to {{ opacity: 0; transform: translateY(8px); }}
}}
window.ds-toast-win:not(.no-anim) .ds-toast-pill.is-open,
window:not(.no-anim) .ds-toast-pill.is-open {{
    animation: ds-toast-in {m["toast"]}ms {eo} forwards; }}
window.ds-toast-win:not(.no-anim) .ds-toast-pill.is-closing,
window:not(.no-anim) .ds-toast-pill.is-closing {{
    animation: ds-toast-out {m["toast_out"]}ms {ei} forwards; }}

/* Bemondás felirata: áttűnés */
@keyframes ds-ann-in {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
@keyframes ds-ann-out {{ from {{ opacity: 1; }} to {{ opacity: 0; }} }}
window.ds-ann-win:not(.no-anim) .ds-ann-view.is-open {{ animation: ds-ann-in {m["caption"]}ms {eo} forwards; }}
window.ds-ann-win:not(.no-anim) .ds-ann-view.is-closing {{ animation: ds-ann-out {m["caption"]}ms {ei} forwards; }}

/* Kezdőlap csempék / kártyák első finom megjelenése */
@keyframes ds-home-in {{
  from {{ opacity: 0; transform: translateY(8px) scale(0.97); }}
  to {{ opacity: 1; transform: translateY(0) scale(1); }}
}}
window:not(.no-anim) .ds-home.ds-home-intro .ds-dock-btn,
window:not(.no-anim) .ds-home.ds-home-intro .ds-home-appear {{
    animation: ds-home-in {m["home_in"]}ms {eo} both;
}}
window:not(.no-anim) .ds-home.ds-home-intro .is-stagger-0 {{ animation-delay: 0ms; }}
window:not(.no-anim) .ds-home.ds-home-intro .is-stagger-1 {{ animation-delay: 25ms; }}
window:not(.no-anim) .ds-home.ds-home-intro .is-stagger-2 {{ animation-delay: 50ms; }}
window:not(.no-anim) .ds-home.ds-home-intro .is-stagger-3 {{ animation-delay: 75ms; }}
window:not(.no-anim) .ds-home.ds-home-intro .is-stagger-4 {{ animation-delay: 100ms; }}
window:not(.no-anim) .ds-home.ds-home-intro .is-stagger-5 {{ animation-delay: 125ms; }}

/* Android indítókép beúszása és elhalványulása */
@keyframes ds-splash-bg-in {{
  from {{ opacity: 0; }}
  to {{ opacity: 1; }}
}}
@keyframes ds-splash-center-in {{
  from {{ opacity: 0; transform: scale(0.95); }}
  to {{ opacity: 1; transform: scale(1); }}
}}
@keyframes ds-splash-out {{
  from {{ opacity: 1; }}
  to {{ opacity: 0; }}
}}
window.ds-splash-win:not(.no-anim) .ds-splash-bg.is-open {{
    animation: ds-splash-bg-in {m["splash_in"]}ms {eo} forwards; }}
/* csak az ikon nő fel: a szöveg méretezése képkockánként új betűkészlet-másolatot hagyna a memóriában */
window.ds-splash-win:not(.no-anim) .ds-splash-bg.is-open .ds-splash-center > :first-child {{
    animation: ds-splash-center-in {m["splash_in"]}ms {eo} forwards; }}
window.ds-splash-win:not(.no-anim) .ds-splash-bg.is-fading {{
    animation: ds-splash-out {m["splash_fade"]}ms {eo} forwards; }}

/* Alkalmazás kilépési takaróréteg zsugorodása és elhalványulása */
@keyframes ds-app-exit-out {{
  from {{ opacity: 1; transform: translateY(0) scale(1); border-radius: 0px; }}
  to {{ opacity: 0; transform: translateY(28px) scale(0.86); border-radius: 18px; }}
}}
window.ds-exit-win:not(.no-anim) .ds-exit-card.is-exiting {{
    animation: ds-app-exit-out {m["app_exit"]}ms {ei} forwards; }}
/* a zsugorodó felirat képkockánként új betűkészlet-másolatot hagyna a memóriában */
window.ds-exit-win:not(.no-anim) .ds-exit-card.is-exiting label {{ opacity: 0; }}

/* Animációk kikapcsolva: minden azonnali */
.no-anim, .no-anim * {{
    transition: none;
    animation: none;
}}
.no-anim button:active {{
    transform: none;
}}
"""


def build_css(ui_scale, accent=None):
    """A teljes dizájnrendszer-CSS mindkét témára (téma = osztály a gyökéren, csere
    újratöltés nélkül). Kiemelőszín-váltáskor kell újraépíteni."""
    out = [scale_css(STATIC, dp_factor(ui_scale)), build_motion_css()]
    for name in ("light", "dark"):
        out.append(COLORS.format(T=f".ds.ds-{name}", name=name, **palette(name, accent)))
    return "\n".join(out)


WAYBAR_STATIC = """
* {{
    font-family: "Inter Variable", "Inter", "Ubuntu", sans-serif;
    font-size: {lbl_px}px;
    font-weight: 600;
    border: none;
    border-radius: 0;
    min-height: 0;
    box-shadow: none;
    text-shadow: none;
}}
window#waybar {{
    background-color: {wb_bg};
    color: {wb_fg};
    border-top: {border_px}px solid {wb_border};
}}
tooltip {{
    background-color: {modal_bg};
    color: {fg};
    border: {border_px}px solid {wb_border};
    border-radius: {rad_px}px;
}}
tooltip label {{
    color: {fg};
    font-size: {tip_px}px;
    font-weight: 600;
    padding: {tip_pad_y}px {tip_pad_x}px;
}}
#custom-ha {{
    min-height: {btn_h}px;
    min-width: {ha_min_w}px;
    margin: {margin_y}px {margin_x}px;
    padding: 0 {ha_pad}px 0 {ha_text}px;
    border-radius: {rad_px}px;
    border: {border_px}px solid transparent;
    color: {wb_fg};
    background-color: transparent;
    background-repeat: no-repeat;
    background-position: {ha_icon_x}px center;
    background-size: {ha_icon}px {ha_icon}px;
    background-image: url("{icon_dir}/nav_ha.svg");
}}
#custom-back, #custom-home, #custom-switcher, #custom-kb, #custom-close, #custom-quick {{
    min-height: {btn_h}px;
    min-width: {btn_min_w}px;
    margin: {margin_y}px {margin_x}px;
    padding: 0;
    border-radius: {rad_px}px;
    border: {border_px}px solid transparent;
    color: transparent;
    background-color: transparent;
    background-repeat: no-repeat;
    background-position: center center;
    background-size: {icon_px}px {icon_px}px;
}}
#custom-back {{
    background-image: url("{icon_dir}/nav_back.svg");
}}
#custom-home {{
    background-image: url("{icon_dir}/nav_home.svg");
}}
#custom-switcher {{
    background-image: url("{icon_dir}/nav_switcher.svg");
}}
#custom-kb {{
    background-image: url("{icon_dir}/nav_keyboard.svg");
}}
#custom-kb.open {{
    background-color: {wb_close_bg};
    background-image: url("{icon_dir}/nav_kb_close.svg");
}}
#custom-close {{
    background-color: {wb_close_bg};
    background-image: url("{icon_dir}/nav_close.svg");
}}
#custom-quick {{
    background-image: url("{icon_dir}/nav_quick.svg");
}}
{edge_rules}
/* Érintés után a :hover rajta maradhat a gombon, ezért csak egy rövid, magától elmúló felvillanás */
@keyframes wb-tap {{
    from {{ background-color: {wb_press}; }}
}}
@keyframes wb-tap-plate {{
    from {{ background-color: {wb_close_press}; }}
}}
#custom-back:hover, #custom-home:hover, #custom-switcher:hover, #custom-kb:hover, #custom-quick:hover,
#custom-ha:hover {{
    animation: wb-tap 350ms ease-in 1;
}}
#custom-close:hover, #custom-kb.open:hover {{
    animation: wb-tap-plate 350ms ease-in 1;
}}
#custom-switcher.active, #custom-switcher.active:hover {{
    background-color: {wb_active_bg};
    border-color: {wb_active_border};
    background-image: url("{icon_dir}/nav_switcher_active.svg");
}}
#custom-quick.active, #custom-quick.active:hover {{
    background-color: {wb_active_bg};
    border-color: {wb_active_border};
    background-image: url("{icon_dir}/nav_quick_active.svg");
}}
"""


def waybar_icon_specs(theme_name, accent=None):
    """A waybar saját vonalas SVG-ikonjainak (kimeneti fájlnév, forrás SVG név, szín) listája."""
    pal = palette("light" if theme_name == "light" else "dark", accent)
    return (
        ("nav_back.svg", "nav_back", pal["wb_fg"]),
        ("nav_home.svg", "nav_home", pal["wb_fg"]),
        ("nav_switcher.svg", "nav_switcher", pal["wb_fg"]),
        ("nav_switcher_active.svg", "nav_switcher", pal["wb_active_fg"]),
        ("nav_keyboard.svg", "nav_keyboard", pal["wb_fg"]),
        ("nav_kb_close.svg", "nav_close", pal["wb_fg"]),
        ("nav_close.svg", "nav_close", pal["wb_close_fg"]),
        ("nav_quick.svg", "nav_quick", pal["wb_fg"]),
        ("nav_quick_active.svg", "nav_quick", pal["wb_active_fg"]),
        ("nav_ha.svg", "nav_ha", pal["wb_fg"]),
    )


BAR_HA = "custom/ha"          # az Otthon gomb: szélesebb a többinél, élő szöveggel


def build_waybar_config(ui_scale, nav_align="left", app_dir="/opt/pi5-touch-home", bar_close=False, ha=False):
    """Az alsó navigációs sáv (waybar) konfigurációja a választott elrendezéssel. `ha`: az Otthon gomb is
    kint van: középső navigációnál a bal szélen, különben a szabad középen, így a többi gomb nem mozdul."""
    align = nav_align if nav_align in ("left", "center", "right") else DEFAULT_NAV_ALIGN
    nav_mods = ["custom/back", "custom/home", "custom/switcher"]
    if align == "center":
        m_left, m_center, m_right = [], nav_mods, ["custom/close", "custom/kb", "custom/quick"]
    elif align == "right":
        m_left, m_center, m_right = ["custom/quick", "custom/kb", "custom/close"], [], nav_mods
    else:
        m_left, m_center, m_right = nav_mods, [], ["custom/close", "custom/kb", "custom/quick"]
    if not bar_close:
        m_left, m_right = ([m for m in mods if m != "custom/close"] for mods in (m_left, m_right))
    if ha:
        (m_left if align == "center" else m_center).append(BAR_HA)
    app_dir = str(app_dir or "/opt/pi5-touch-home").rstrip("/")
    bar_h = dp(SIZE["wb_height"], ui_scale)
    return {
        "layer": "top",
        "position": "bottom",
        "height": bar_h,
        "spacing": 0,
        "modules-left": m_left,
        "modules-center": m_center,
        "modules-right": m_right,
        "custom/back": {
            "format": "\u200b",
            "tooltip": False,
            "tooltip-format": "Vissza",
            "on-click": f"python3 {app_dir}/nav.py back --source waybar",
        },
        "custom/home": {
            "format": "\u200b",
            "tooltip": False,
            "tooltip-format": "Kezdőlap",
            "on-click": f"python3 {app_dir}/nav.py home --source waybar",
        },
        "custom/switcher": {
            "exec": f"trap '' USR1; exec python3 {app_dir}/waybar_nav.py watch switcher",
            "return-type": "json",
            "format": "{}",
            "restart-interval": 1,
            "tooltip": False,
            "on-click": f"python3 {app_dir}/waybar_nav.py switcher",
        },
        "custom/kb": {
            "exec": f"trap '' USR1; exec python3 {app_dir}/waybar_nav.py watch kb",
            "return-type": "json",
            "format": "{}",
            "restart-interval": 1,
            "tooltip": False,
            "on-click": "/opt/pi5-touch-home/osk-toggle.sh",
        },
        "custom/close": {
            "exec": f"trap '' USR1; exec python3 {app_dir}/waybar_nav.py watch close",
            "return-type": "json",
            "format": "{}",
            "restart-interval": 1,
            "tooltip": False,
            "on-click": f"python3 {app_dir}/nav.py close --source waybar",
        },
        "custom/quick": {
            "exec": f"trap '' USR1; exec python3 {app_dir}/waybar_nav.py watch quick",
            "return-type": "json",
            "format": "{}",
            "restart-interval": 1,
            "tooltip": False,
            "on-click": f"python3 {app_dir}/waybar_nav.py quick-settings",
        },
        BAR_HA: {
            "exec": f"trap '' USR1; exec python3 {app_dir}/waybar_nav.py watch ha",
            "return-type": "json",
            "format": "{}",
            "align": 0,
            "justify": "left",
            "restart-interval": 1,
            "tooltip": False,
            "on-click": f"python3 {app_dir}/waybar_nav.py home-panel",
        },
    }


def _bar_groups(width, ui_scale, nav_align, bar_close, ha=False):
    """A sáv gombcsoportjai: `([[(gomb, bal, jobb), …], …], a csoport körüli keskeny rés)`; a gombok közti rés
    fele-fele a szomszédoké. A méretek a `build_waybar_css` szerint."""
    f = dp_factor(ui_scale)
    edge, gap, btn, border, ha_w = (max(1, int(v * f + 0.5)) for v in (
        12, 4, SIZE["wb_btn_min_w"], 1, SIZE["wb_ha_w"]))
    conf = build_waybar_config(ui_scale, nav_align, bar_close=bar_close, ha=ha)
    groups = []
    for side in ("left", "center", "right"):
        mods = conf[f"modules-{side}"]
        sizes = [(ha_w if m == BAR_HA else btn + 2 * border) + 2 * gap for m in mods]
        total = sum(sizes)
        x = {"left": edge - gap, "center": (width - total) / 2, "right": width - edge + gap - total}[side]
        cells = []
        for m, w in zip(mods, sizes, strict=True):
            cells.append((m, x, x + w))
            x += w
        if cells:
            groups.append(cells)
    return groups, edge


def bar_button_at(x, width, ui_scale, nav_align="left", bar_close=False, ha=False):
    """Melyik gombé a sáv `x` képpontja (pl. `custom/home`), vagy None az üres részen. A gombok közti keskeny
    rés a szomszéd gombé."""
    groups, edge = _bar_groups(width, ui_scale, nav_align, bar_close, ha)
    for cells in groups:
        if cells[0][1] - edge <= x < cells[-1][2] + edge:
            return next((m for m, _a, b in cells if x < b), cells[-1][0])
    return None


def bar_gaps(width, ui_scale, nav_align="left", bar_close=False, ha=False):
    """A sáv üres részei: `[(bal, jobb), …]` képpontban; pontosan ott, ahol a `bar_button_at` None."""
    groups, edge = _bar_groups(width, ui_scale, nav_align, bar_close, ha)
    out, pos = [], 0
    for cells in groups:
        left = math.ceil(cells[0][1] - edge)
        if left > pos:
            out.append((pos, left))
        pos = math.ceil(cells[-1][2] + edge)
    if pos < width:
        out.append((pos, int(width)))
    return out


def ha_button_rect(width, height, ui_scale, nav_align="left"):
    """Az Otthon gomb téglalapja a képernyőn (x, y, szélesség, magasság): innen nő ki az ablaka."""
    f = dp_factor(ui_scale)
    gap = max(1, int(4 * f + 0.5))
    x = next(a for cells in _bar_groups(width, ui_scale, nav_align, False, True)[0]
             for m, a, _b in cells if m == BAR_HA) + gap
    bar_h, w, h = (dp(SIZE[k], ui_scale) for k in ("wb_height", "wb_ha_w", "wb_btn_h"))
    border = max(1, int(f + 0.5))         # a sáv felső vonala
    return int(x), height - bar_h + border + max(0, (bar_h - border - h) // 2), w, h


def build_waybar_css(ui_scale, theme_name="dark", accent=None, icon_dir="icons", nav_align="left"):
    """A téma-, kiemelőszín- és elrendezéskövető waybar CSS előállítása az adott UI_SCALE-hez."""
    tname = "light" if theme_name == "light" else "dark"
    align = nav_align if nav_align in ("left", "center", "right") else DEFAULT_NAV_ALIGN
    pal = palette(tname, accent)
    f = dp_factor(ui_scale)

    def sc(v):
        return max(1, int(abs(v) * f + 0.5)) if v > 0 else 0

    bar_h = sc(SIZE["wb_height"])
    btn_h = min(sc(SIZE["wb_btn_h"]), bar_h - 2 * sc(2))
    margin_y = max(1, (bar_h - btn_h) // 2)
    border_px = sc(1)
    icon_px = sc(SIZE["wb_icon"])
    # GTK3 CSS-ben a min-height a tartalomdobozra vonatkozik (a 2×border külön adódik hozzá)
    content_min_h = max(1, btn_h - 2 * border_px)
    edge_x = sc(12)
    if align == "right":
        edge_rules = (
            f"#custom-quick {{ margin-left: {edge_x}px; }}\n"
            f"#custom-switcher {{ margin-right: {edge_x}px; }}"
        )
    elif align == "center":
        edge_rules = (
            f"#custom-ha {{ margin-left: {edge_x}px; }}\n"
            f"#custom-quick {{ margin-right: {edge_x}px; }}"
        )
    else:
        edge_rules = (
            f"#custom-back {{ margin-left: {edge_x}px; }}\n"
            f"#custom-quick {{ margin-right: {edge_x}px; }}"
        )
    return WAYBAR_STATIC.format(
        lbl_px=sc(12),
        tip_px=sc(14),
        tip_pad_y=sc(4),
        tip_pad_x=sc(8),
        border_px=border_px,
        btn_h=content_min_h,
        btn_min_w=sc(SIZE["wb_btn_min_w"]),
        margin_y=margin_y,
        margin_x=sc(4),
        rad_px=sc(RADIUS["wb_btn"]),
        icon_px=icon_px,
        # A teljes szélesség rögzített: a szöveget a home_panel.py vágja méretre
        ha_min_w=sc(SIZE["wb_ha_w"]) - sc(SIZE["wb_ha_pad"]) - sc(SIZE["wb_ha_text"]),
        ha_pad=sc(SIZE["wb_ha_pad"]) - border_px,
        ha_text=sc(SIZE["wb_ha_text"]) - border_px,
        ha_icon=sc(SIZE["wb_ha_icon"]),
        ha_icon_x=sc(SIZE["wb_ha_pad"]) - border_px,
        edge_rules=edge_rules,
        icon_dir=str(icon_dir).rstrip("/"),
        **pal,
    )


# ---------------------------------------------------------------- ablakfejléc (labwc téma)
# A labwc 0.20 fejlécében hét elem lehet (icon, menu, iconify, max, close, shade, desk), egy
# közös gombkészlettel minden ablakra. A kiosztás (rc.xml <layout>):
#   icon : shade, desk, max, iconify, menu, close
# shade = Teljes képernyő, desk = Félképernyő (bal ↔ jobb), max = Teljes méret,
# iconify = Kicsinyítés, menu = szándékosan üres, nem reagáló rés a Bezárás előtt (a
# véletlen bezárás ellen), close = Bezárás a jobb szélen. A gombok funkcióit az rc.xml
# egérkötései adják (Shade → ToggleFullscreen, AllDesktops → félképernyő, WindowMenu → semmi).
WM_THEME_NAME = "pi5-touch-home"
WM_LAYOUT = "icon:shade,desk,max,iconify,menu,close"
WM_BUTTONS = (
    # (labwc gombnév, forrás ikon) – a *_toggled változat a gomb másik állapota
    ("shade", "win_fullscreen"),
    ("shade_toggled", "win_fullscreen"),
    ("desk", "win_half"),
    ("desk_toggled", "win_half"),
    ("max", "win_max"),
    ("max_toggled", "win_restore"),
    ("iconify", "win_min"),
    ("menu", "win_gap"),
    ("close", "win_close"),
)


def wm_metrics(ui_scale):
    """A fejléc képpontméretei az adott UI_SCALE-nél (a labwc themerc egész képpontot vár)."""
    bar = dp(SIZE["wm_bar"], ui_scale)
    return {
        "bar": bar,
        "btn_w": dp(SIZE["wm_btn_w"], ui_scale),
        "btn_h": bar,
        "gap": dp(SIZE["wm_btn_gap"], ui_scale),
        "pad_x": dp(SIZE["wm_pad_x"], ui_scale),
        "glyph": dp(SIZE["wm_glyph"], ui_scale),
        "border": dp(1, ui_scale),
    }


def wm_button_svg(src, color, width, height, glyph):
    """Egy 24-es rácsú src/icons/*.svg a gomb méretű vászon közepére, adott színnel.

    A vászon pontosan a gomb képpontmérete, így a labwc nem nagyít / torzít, és a
    vonalvastagság a többi saját ikonnal arányos marad (2 egység a 24-es rácson)."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
        raise ValueError(f"érvénytelen szín: {color!r}")
    m = re.search(r"<svg\b[^>]*>(.*)</svg>", src, re.S)
    if not m:
        raise ValueError("nem SVG")
    inner = m.group(1).replace("currentColor", color)
    w, h, g = max(1, int(width)), max(1, int(height)), max(1, int(glyph))
    k = g / 24.0
    tx, ty = (w - g) / 2.0, (h - g) / 2.0
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}"><g transform="translate({tx:.2f} {ty:.2f}) scale({k:.4f})" '
        f'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" '
        f'stroke-linejoin="round">{inner}</g></svg>\n'
    )


def wm_button_files(icon_sources, ui_scale, theme_name="dark", accent=None):
    """A labwc téma gombfájljai: {fájlnév: SVG szöveg}.

    icon_sources: {ikonnév: SVG forrás}. Aktív ablakon a szöveg színe, inaktívon a halvány.
    A *_hover-* fájlok megegyeznek az alappal: így a labwc nem rajzol rá kiemelést, ami
    érintésnél (az ujj helyén maradó mutató miatt) beragadna."""
    pal = palette("light" if theme_name == "light" else "dark", accent)
    met = wm_metrics(ui_scale)
    out = {}
    for name, icon in WM_BUTTONS:
        src = icon_sources[icon]
        for state, color in (("active", pal["wm_fg"]), ("inactive", pal["wm_dim"])):
            svg = wm_button_svg(src, color, met["btn_w"], met["btn_h"], met["glyph"])
            out[f"{name}-{state}.svg"] = svg
            if name.endswith("_toggled"):
                out[f"{name}_hover-{state}.svg"] = svg
                out[f"{name[:-len('_toggled')]}_toggle_hover-{state}.svg"] = svg
            else:
                out[f"{name}_hover-{state}.svg"] = svg
    return out


def build_labwc_themerc(ui_scale, theme_name="dark", accent=None):
    """A labwc themerc-override: méretek a dp-skálából, színek a dizájnrendszer palettájából."""
    tname = "light" if theme_name == "light" else "dark"
    pal = palette(tname, accent)
    met = wm_metrics(ui_scale)
    rows = [
        ("border.width", met["border"]),
        ("window.titlebar.padding.width", met["pad_x"]),
        ("window.titlebar.padding.height", 0),
        ("window.button.width", met["btn_w"]),
        ("window.button.height", met["btn_h"]),
        ("window.button.spacing", met["gap"]),
        ("window.button.hover.bg.color", "#00000000"),
        ("window.button.hover.bg.corner-radius", 0),
        ("window.label.text.justify", "left"),
        ("window.active.border.color", pal["wm_active_border"]),
        ("window.inactive.border.color", pal["wm_border"]),
        ("window.active.title.bg", "Solid"),
        ("window.active.title.bg.color", pal["wm_active_bg"]),
        ("window.inactive.title.bg", "Solid"),
        ("window.inactive.title.bg.color", pal["wm_bg"]),
        ("window.active.label.text.color", pal["wm_fg"]),
        ("window.inactive.label.text.color", pal["wm_dim"]),
        ("window.active.button.unpressed.image.color", pal["wm_fg"]),
        ("window.inactive.button.unpressed.image.color", pal["wm_dim"]),
        # Ablakmenü (az app ikonjára koppintva): érintésre méretezett sorok
        ("menu.width.min", dp(240, ui_scale)),
        ("menu.width.max", dp(360, ui_scale)),
        ("menu.border.width", met["border"]),
        ("menu.border.color", pal["wm_border"]),
        ("menu.items.padding.x", dp(16, ui_scale)),
        ("menu.items.padding.y", dp(13, ui_scale)),
        ("menu.items.bg.color", pal["wm_menu_bg"]),
        ("menu.items.text.color", pal["fg"]),
        ("menu.items.active.bg.color", pal["wm_menu_sel"]),
        ("menu.items.active.text.color", pal["fg"]),
        ("menu.separator.width", met["border"]),
        ("menu.separator.padding.width", dp(12, ui_scale)),
        ("menu.separator.padding.height", dp(4, ui_scale)),
        ("menu.separator.color", pal["wm_menu_line"]),
    ]
    head = ("# Pi5 Touch Home – a display.py generálja a dizájnrendszerből (design.py), "
            f"téma: {tname}. Kézzel ne szerkeszd.\n")
    return head + "".join(f"{k}: {v}\n" for k, v in rows)
