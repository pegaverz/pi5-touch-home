#!/usr/bin/env python3
"""Pi5 Touch Home – dizájnrendszer (v0.3): tokenek, paletták, téma és CSS.

GTK nélkül is importálható (a tiszta függvényeit a tests/unit/test_design.py ellenőrzi);
a GTK-elemek a ds.py-ban vannak. Leírás és indoklás: docs/DESIGN.md.

Mértékegység: dp = képpont 1280×720-as kijelzőn, Normál méretnél. A launcher
UI_SCALE-je FullHD-hoz viszonyít (1280-nál 0,667), ezért a CSS-ben és a kódban
dp × UI_SCALE × 1,5 lesz a valódi képpont – így FullHD-n is ugyanakkora a fizikai méret.
"""
import base64
import datetime
import functools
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
    "dock_name": (15, 600, False),  # app neve az appsorban (sok appnál 14)
    "dock_sub": (13, 400, False),   # az app élő alcíme az appsorban / apró időjárás-sor (min. 13 dp)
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
    "icon": 24,           # kategóriaikon (24-es rácson rajzolva, 720p-n 1:1)
    "sheet_pad_x": 36,
    "sheet_pad_top": 18,
    "section_gap": 36,    # szakaszok közti tér (a szakaszcím fölött)
    "text_chars": 88,     # hosszú magyarázó szöveg legnagyobb sorhossza (karakter)
    "switch_w": 52,
    "switch_h": 30,
    "seg_gap": 3,         # haladásjelző szeletei közti rés
    "level": 44,          # a haladásjelző sávja
    "plate_gap": 1,       # sorok közti rés (a lap színe látszik át)
    "home_bar_pad_x": 24,
    "home_pad_x": 36,
    "home_min_h": 590,        # ennél alacsonyabb helyen a Kezdőlap tömör (is-tight)
    "home_card_w": 432,       # jobb oldali időjárás + időzítő üvegkártyák szélessége
    "apps_w": 780,            # Összes app panel
    "apps_h": 580,
    "apps_icon": 60,          # az Összes app ikonja
    "apps_tile": 104,         # egy app legkisebb érintési helye
    "apps_tile_h": 116,
    "modal_w": 460,           # egységes üveg párbeszédpanel szélessége
    "modal_btn": 48,          # érintőbarát, kompakt dialógusgomb magassága
    "slider_h": 66,           # a felület csúszkája (ds.Slider)
    "swatch": 48,             # egy kiemelőszín mintája a Megjelenés lapon
    "vol_panel_w": 400,       # kezdőlapi hangerő gyorspanel szélessége
    "qs_panel_w": 568,        # Gyorsbeállítások központ szélessége
    "qs_gap": 10,             # a Gyorsbeállítások elemei közti rés
    "qs_art": 52,             # a zene borítója
    "qs_round_btn": 48,       # a gyorspanel kerek gombjai (némítás, sötét mód, nyíl, alsó sor)
    "wb_height": 56,          # az alsó sáv magassága
    "bb_h": 48,               # az alsó sáv buborékai (bar_layout.py): magasság, egyetlen gomb és egy navigációs gomb szélessége,
    "bb_one": 64,             # a buborékok közti rés, és a szélső buborék távolsága a képernyő szélétől
    "bb_nav": 60,
    "bb_gap": 8,
    "bb_edge": 12,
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
    "hp_radius": 30,          # az ablak, a részletablak és a függőleges csúszka sarka
    "hp_tile_radius": 20,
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
    "ht_gap": 66,
    "hp_level_w": 168,        # a függőleges csúszka szélessége
    "hp_dot": 48,             # fényszín mintája
    "switcher_w": 500,        # ideiglenes Appváltó panel szélessége
    "switcher_row_h": 68,     # Appváltó ablak-sor magassága
    "switcher_icon": 40,      # Appváltó sor ikon-keret mérete
    # Ablakfejléc (labwc): egyetlen magasság minden állapotban (a labwc témája nem tud
    # külön magasságot a teljes méretű ablaknak), ezért az érintési minimumhoz igazodik
    "wm_bar": 44,             # fejléc magassága = gombmagasság (≥ 44 dp érintési cél)
    "wm_btn_w": 48,           # fejlécgomb szélessége (≥ 44 dp; így álló Android-ablakon is kifér mind az 5 gomb)
    "wm_btn_gap": 2,          # gombok közti rés (a „lapos blokkok, kis réssel” motívum)
    "wm_pad_x": 4,            # a fejléc széle és az első / utolsó gomb között
    "wm_glyph": 22,           # vonalas ikon a gomb közepén
}
# Képre tett kameravezérlők közös családja (csempe és teljes képernyő: lejátszás/megállítás,
# megnyitás, teljes képernyős gombok, betöltés és időzítő jelzése, nagy ablak fejlécgombjai).
CAM_OVERLAY = {
    "btn": 48,                # dp: érintési felület (≥ 48 dp), kör
    "icon": 22,               # dp: közös ikonméret minden képre tett gombon
    "margin": 10,             # dp: közös margó a sarkoktól
    "gap": 8,                 # dp: szomszédos képre tett gombok köze
    "head_btn": 48,           # dp: nagy ablak fejlécgombjainak mérete
    "head_gap": 6,            # dp: nagy ablak fejlécgombjainak köze
    "head_icon": 22,          # dp: nagy ablak fejlécgombjainak ikonmérete
    "bg": "rgba(12, 13, 14, 0.78)",
    "bg_press": "rgba(12, 13, 14, 0.94)",
    "border": "1px solid rgba(255, 255, 255, 0.22)",
    "fg": "#f2f4f5",
}
RADIUS = {
    "surface": 0,         # lap és sáv: a képernyő széléig érő felület
    "glass": 18,          # áttetsző kártya, párbeszédpanel
    "wb_btn": 18,         # alsó navigációs sáv gombjai
    "wm_window": 10,      # ablakos (nem teljes méretű) ablak felső sarkai a labwc-ben
    "group": 10,          # sorlemez (szakasz) külső sarkai, kiválasztott kategória
    "control": 8,         # amit ujjal nyomsz: gomb, kapcsoló, választó
    "inner": 6,           # elem az elemen belül: választó opció, kapcsoló gombja
    "seg": 2,
    "slider": 20,         # csúszka
    "round": 999,         # rádiógomb, pötty, jelzőcsík
}
EASING = {
    "out": "cubic-bezier(0.22, 1, 0.36, 1)",     # finom, gyors lassuló (nyitás, beúszás)
    "in": "cubic-bezier(0.4, 0, 1, 1)",          # gyors, tiszta zárás / eltűnés
    "in_out": "cubic-bezier(0.4, 0, 0.2, 1)",    # gombnyomás, szín- és állapotváltás
}
MOTION = {
    "page": 200,          # fő oldalváltás (Kezdőlap ↔ Beállítások): irányhelyes csúszás
    "category": 160,      # Beállítások kategóriaváltás: áttűnés
    "subpage": 190,       # Beállítások aloldal: a két lap egymás mellett csúszik
    "modal": 170,         # párbeszédpanel, bekapcsoló menü nyitása
    "modal_out": 150,     # párbeszédpanel, bekapcsoló menü zárása
    "dim": 880,           # elhalványulás leállítás előtt (4 fényerőlépés alatt)
    "popover": 160,       # kezdőlapi hangerő gyorspanel nyitása
    "popover_out": 140,   # kezdőlapi hangerő gyorspanel zárása
    "qs": 190,            # a gyorspanel és az Összes app paneljének nyitása
    "qs_out": 150,        # és zárása
    "timer": 280,         # az időzítő dobjai és a visszaszámlálás közti átmenet
    "switcher": 180,      # Appváltó nyitása
    "switcher_out": 150,  # Appváltó zárása
    "switcher_fly": 300,  # megállt felhúzás: az app képe a kártyájába simul (switcher_flight.FLY_S)
    "card_close": 170,    # Appváltó kártya-bezárás (felúszás + elhalványulás)
    "toast": 160,         # rendszer-pirula (toast) beúszása
    "toast_out": 150,     # rendszer-pirula (toast) elhalványulása
    "caption": 220,       # bemondás feliratának be- és kijövetele
    "home_in": 220,       # Kezdőlap ikonok/csempék első finom megjelenése
    "recolor": 220,       # a felső sáv kapszulái téma- és színváltáskor
    "press": 90,          # gombnyomás-effekt (enyhe zsugorodás/kiemelés)
    "light": 250,         # egy csempe felgyullad vagy kialszik
    "splash_in": 150,     # Android indítókép beúszása
    "splash_fade": 180,   # Android indítókép elhalványulása
    "fs_transition": 280, # Teljes képernyő be-/kilépés mozgásanimáció (250–300 ms)
    "fs_fade": 140,       # Teljes képernyő áttűnés az élő videóba / sávok közé
    "app_exit": 200,      # Alkalmazás kilépési takaróréteg zsugorodása és elhalványulása
}


def page_transition(prev_page, next_page):
    """Fő launcher oldalváltás iránya a navigációhoz illően.

    Visszaad: 'slide_left' | 'slide_right' | 'crossfade'.
    """
    a = str(prev_page or "")
    b = str(next_page or "")
    if not a or a == b:
        return "crossfade"
    if b == "settings" and a == "home":
        return "slide_left"
    if a == "settings" and b == "home":
        return "slide_right"
    return "crossfade"


THEME_MODES = (("light", "Világos"), ("dark", "Sötét"), ("auto", "Automatikus"))
DEFAULT_THEME = "auto"
# A kiemelőszínek mintái: a nappali kitöltés, a fekete-fehérnél mindkét téma színe, fele-fele
ACCENT_ROWS = [(key, name, (day[0], night[0]) if key == pth_theme.DEFAULT_ACCENT else (day[0],))
               for key, name, day, night in pth_theme.ACCENTS]


def accent_name(key):
    return dict((row[0], row[1]) for row in ACCENT_ROWS).get(key, str(key))


def effective_theme_after_toggle(settings, now=None, demo=None):
    """A sötét mód gomb cél-témája: a most láthatónak az ellenkezője, kézi módban."""
    cur = resolve_current_theme(settings, now=now, demo=demo)
    return "light" if cur == "dark" else "dark"
BAR_LAYOUTS = (("left", "Gombok balra"), ("right", "Gombok jobbra"))
BAR_HA_PLACES = (("right", "Okosotthon a bal szélen"), ("left", "Okosotthon az óra előtt"))       # ugyanaz, gombok nélkül
NAV_MODES = (("buttons", "Gombok"), ("gestures", "Gesztusok"))
DEFAULT_BAR_LAYOUT = "right"
DEFAULT_NAV_ALIGN = "left"       # a tartalék sávé (waybar): left | center | right

# A felület színei: minden rész (launcher, alsó sáv, ablakfejléc, Android-fejléc, osztó, billentyűzet, indítókép, felugró
# panelek) ezekből él. A táblázat és az indoklás: docs/DESIGN.md, 3. fejezet. A választható kiemelés: theme.ACCENTS.
BASE = {
    # sheet: lap, ablak, bal sáv; plate: csempe, sorlemez; bar: alsó sáv, ablakfejléc
    "light": {"fg": "#111416", "dim": "#575e65", "sheet": "#d3d7da", "plate": "#f4f5f6", "bar": "#f4f5f6"},
    "dark": {"fg": "#f2f4f5", "dim": "#a0a6ac", "sheet": "#0c0d0e", "plate": "#1d2022", "bar": "#131516"},
}
GLASS = {"light": ("#f4f5f6", 0.94), "dark": ("#131516", 0.90)}     # áttetsző felület a háttéren

# Hiányzó webapp-ikonok névből képzett hátterei (fehér földgömb >= 4.5:1)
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


contrast = pth_theme.contrast


def rgba(color, alpha):
    """Egy `#rrggbb` szín CSS-ben, átlátszósággal."""
    return "rgba({}, {}, {}, {:g})".format(*(int(color[i:i + 2], 16) for i in (1, 3, 5)), alpha)


def accent_mode(cfg):
    """A beállított kiemelőszín kulcsa; régi vagy ismeretlen értékre az alap."""
    key = ((cfg or {}).get("display") or {}).get("accent")
    return key if key in pth_theme.ACCENT_KEYS else pth_theme.DEFAULT_ACCENT


_accent = None          # a folyamat mostani kiemelőszíne; None: még senki nem kérdezte


def accent():
    """A kiemelőszín, amellyel a `palette()` most dolgozik. Első híváskor a mentett beállításból."""
    if _accent is None:
        import settings
        use_accent(settings.load())
    return _accent


def use_accent(cfg):
    """A `cfg` szerinti kiemelőszín innentől az egész folyamatban. Igaz, ha más lett."""
    global _accent
    demo = os.environ.get("PTH_DEMO_ACCENT")
    old, _accent = _accent, demo if demo in pth_theme.ACCENT_KEYS else accent_mode(cfg)
    return old != _accent


def accent_colors(key, name):
    """Egy kiemelőszín (kitöltés, szöveg rajta) párja a light / dark témában."""
    return next(row for row in pth_theme.ACCENTS if row[0] == key)[2 if name == "light" else 3]


def palette(name, accent_key=None):
    """A light / dark téma színei a mostani (vagy a megadott) kiemeléssel. Közös szótár: ne írj bele."""
    return _palette(name, accent_key or accent())


@functools.lru_cache(maxsize=None)
def _palette(name, accent_key):
    b = BASE[name]
    light = name == "light"
    mix = pth_theme.mix
    fg, sheet, plate, bar = b["fg"], b["sheet"], b["plate"], b["bar"]
    ink = "#000000" if light else "#ffffff"           # a felületre tett halvány foltok és vonalak alapja
    on, on_fg = accent_colors(accent_key, name)
    away = "#000000" if contrast(on_fg, "#000000") > 10 else "#ffffff"      # lenyomva a szövegétől távolodik, ha az látszik
    scrim = rgba(sheet, 0.96)
    bubble = "#dbdfe2" if light else "#25292b"
    return {
        **b,
        # Ami aktív, kiválasztott vagy be van kapcsolva; on_dim: a halványabb szöveg rajta, amennyire olvasható marad
        "on": on, "on_fg": on_fg,
        "on_dim": next(c for c in (mix(on_fg, on, k / 100) for k in range(28, -1, -4)) if contrast(c, on) >= 4.5),
        "on_press": next(c for c in (mix(on, away, 0.16), mix(on, on_fg, 0.14)) if contrast(c, on) >= 1.15),
        "on_mute": mix(plate, on, 0.34),              # némított csúszka kitöltése: a csempétől és a laptól is elüt
        "slider_idle": mix(sheet, fg, 0.16),          # nem aktív (csak olvasható) csúszka kitöltése
        "rail_press": mix(sheet, fg, 0.10),
        "rail_icon": mix(fg, sheet, 0.22),
        "plate_press": mix(plate, fg, 0.10),
        "fill": mix(plate, fg, 0.08),
        "fill_press": mix(plate, fg, 0.16),
        "seg_off": mix(plate, fg, 0.15),
        "track_off": mix(plate, fg, 0.24),
        "knob": "#ffffff" if light else fg,
        "danger": "#c0341a" if light else "#cc3a2a",
        "danger_fg": "#ffffff",
        "coil": pth_theme.COIL,
        "coil_text": "#7a1f00" if light else "#ff7038",
        "warn": pth_theme.WARN,
        "warn_fg": "#241302",
        "warn_text": "#7a2e00" if light else pth_theme.WARN,
        "dot_linux": pth_theme.DOT_LINUX,
        "glass": rgba(*GLASS[name]),
        # a felső sáv kapszulái (topbar.py): tömör felület; pill_off: az ikon köre, ha nincs mit jeleznie
        "pill": mix(GLASS[name][0], fg, 0.02),
        "pill_press": mix(GLASS[name][0], fg, 0.14),
        "pill_off": mix(GLASS[name][0], fg, 0.16),
        "glass_press": rgba(mix(GLASS[name][0], fg, 0.14), GLASS[name][1]),
        "tint": rgba(ink, 0.08),
        "tint_press": rgba(ink, 0.16),
        "line": rgba(ink, 0.14 if light else 0.12),
        "scrim_modal": rgba("#000000", 0.40 if light else 0.60),
        "switcher_scrim": scrim,
        "sky_fg": "#ffffff",
        "sky_dim": "rgba(255, 255, 255, 0.78)",
        "all_apps": "#33477a",
        "hp_level": "#73787d" if light else "#868c92",
        "bubble": bubble,                             # az alsó sáv buborékai
        "run": mix(bubble, fg, 0.6),                  # a futó app vonala rajtuk, és az Összes app panelen
        "wb_press": mix(bar, fg, 0.10),
        "wb_live": mix(fg, bar, 0.26),
        "wb_close_bg": mix(bar, fg, 0.07),
        "wb_close_press": mix(bar, fg, 0.14),
        # Ablakfejléc: ugyanaz az anyag, mint az alsó sáv; félképernyőn a fókuszos ablakot a kiemelés kerete és a teljes
        # erejű szöveg mutatja
        "wm_border": mix(bar, fg, 0.14),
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


def bar_layout_mode(cfg):
    """Az alsó sáv elrendezése: right (Gombok jobbra) vagy left (Gombok balra)."""
    got = ((cfg or {}).get("display") or {}).get("bar_layout")
    return got if got in ("left", "right") else DEFAULT_BAR_LAYOUT


def nav_mode(cfg):
    """A választott navigáció: buttons (gombok a sávon) vagy gestures. Hogy él-e, azt a nav_mode.py mondja meg."""
    got = ((cfg or {}).get("display") or {}).get("nav_mode")
    return got if got in dict(NAV_MODES) else "buttons"


# ---------------------------------------------------------------- csúszka
def slider_snap(value, lo, hi, step):
    v = lo + math.floor((float(value) - lo) / step + 0.5) * step
    return max(lo, min(hi, v))


def slider_share(value, lo, hi):
    """A kitöltött rész aránya (0–1)."""
    return max(0.0, min(1.0, (float(value) - lo) / (hi - lo)))


def slider_value_at(x, width, lo, hi, step):
    """Az ujj helye (0..width) → a hozzá legközelebbi fokozat."""
    if width <= 0:
        return lo
    return slider_snap(lo + (hi - lo) * slider_share(x, 0, width), lo, hi, step)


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
.ds .ds-rail-item { min-height: 56px; padding: 0 14px 0 22px; margin-bottom: 2px;
                    border-radius: 10px; }
.ds .ds-rail-name { font-size: 18px; font-weight: 500; }
.ds .ds-rail-item.is-open .ds-rail-name { font-weight: 700; }
.ds .ds-rail-sum { font-size: 15px; }
.ds .ds-rail-foot { font-size: 15px; min-height: 44px; padding: 0 20px; margin-top: 10px;
                    border-radius: 8px; }
.ds .ds-rail-foot label { font-size: 15px; }

.ds .ds-title { font-size: 34px; font-weight: 700; font-stretch: condensed; }
.ds .ds-status { font-size: 16px; }
.ds .ds-settings-sheet .ds-page-head { min-height: 44px; padding-right: 60px; }
.ds .ds-settings-close { padding: 18px 36px 10px 12px; border-radius: 0; }
.ds .ds-settings-close-dot { min-width: 44px; min-height: 44px; border-radius: 999px; }
.ds .ds-about-hero { margin-top: 4px; margin-bottom: 18px; }
.ds .ds-about-badge { border-radius: 20px; }
.ds .ds-about-name { font-size: 24px; font-weight: 700; font-stretch: condensed; }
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
.ds .ds-cell.is-slider { padding: 14px; }
.ds .ds-swatch { padding: 6px 4px 8px 4px; border-radius: 14px; }
.ds .ds-swatch-name { font-size: 15px; font-weight: 500; }

.ds .ds-home-bar { padding: 8px 24px 0 24px; }
.ds .ds-home-pill { min-height: 0; min-width: 0; padding: 0; border-radius: 999px; }
.ds .ds-home-clock { font-size: 144px; font-weight: 700; font-stretch: condensed;
    font-feature-settings: "tnum"; letter-spacing: -3px; margin-top: -12px; margin-bottom: -10px; }
.ds .ds-home-now-wx { margin-top: 10px; }
.ds .ds-home-now-wx label { font-size: 18px; font-weight: 500; }
.ds .ds-home-now-wx .ds-wx-temp { font-size: 26px; font-weight: 700; font-stretch: condensed;
                                  font-feature-settings: "tnum"; }
.ds .ds-glass { border-radius: 18px; }
.ds .ds-glass .ds-section { margin: 0; }
.ds .ds-glass-card { padding: 12px 16px; }
.ds .ds-wx-big { font-size: 32px; font-weight: 700; font-stretch: condensed;
                 font-feature-settings: "tnum"; }
.ds .ds-wx-hi { font-size: 14px; font-weight: 500; font-feature-settings: "tnum"; }
.ds .ds-wx-sep { min-height: 1px; margin: 4px 0; }
.ds .ds-wx-hr-time { font-size: 13px; font-feature-settings: "tnum"; }
.ds .ds-wx-hr-temp { font-size: 14px; font-weight: 600; font-feature-settings: "tnum"; }
.ds .ds-wx-day-name { font-size: 14px; font-weight: 600; }
.ds .ds-wx-day-val { font-size: 13px; font-feature-settings: "tnum"; }
.ds .ds-home-timer-num { font-size: 72px; font-weight: 700; font-stretch: condensed;
                         font-feature-settings: "tnum"; margin-top: -10px; margin-bottom: -8px; }
.ds .ds-home-tact { min-height: 44px; padding: 0 12px; border-radius: 10px; }
.ds .ds-home-tact label { font-size: 17px; font-weight: 600; }
.ds .ds-dock-frame { border-radius: 15px; }
.ds .ds-dock-frame.is-badge { border-radius: 8px; }
.ds .ds-icon-state { border-radius: 15px; background: transparent; }
.ds .ds-icon-state.is-launch { background: rgba(0, 0, 0, 0.44); }
.ds .ds-icon-state.is-err { background: rgba(168, 58, 47, 0.88); }
.ds .ds-icon-spin { color: #ffffff; min-width: 22px; min-height: 22px; }
@keyframes ds-icon-pulse {
  0% { opacity: 1.0; }
  50% { opacity: 0.56; }
  100% { opacity: 1.0; }
}
window:not(.no-anim) .ds .ds-dock-btn.launching .ds-dock-frame {
    animation: ds-icon-pulse 1.1s ease-in-out infinite; }
.ds .ds-apps { padding: 14px 0 16px 0; }
.ds .ds-apps flowboxchild { padding: 0; }
.ds .ds-apps-panel { border-radius: 28px; }
.ds .ds-apps-body { padding: 8px 14px 6px 14px; }
.ds .ds-apps-body .ds-qs-handle { margin-bottom: 10px; }
.ds entry.ds-apps-search { min-height: 44px; min-width: 0; padding: 0 16px;
    border-radius: 999px; border: 1px solid transparent; box-shadow: none;
    background-image: none; font-size: 16px; outline: none; }
.ds entry.ds-apps-search text { font-size: 16px; }
.ds .ds-apps-filter { border-radius: 10px; padding: 3px; border: 1px solid transparent; }
.ds .ds-apps-filter-btn { min-height: 38px; padding: 0 14px; border-radius: 8px; }
.ds .ds-apps-filter-btn label { font-size: 15px; font-weight: 600; }
.ds .ds-apps-tile { padding: 6px 4px 4px 4px; border-radius: 14px; }
.ds .ds-apps-name { font-size: 14px; font-weight: 600; }
.ds .ds-apps-name.is-compact { font-size: 13px; }
.ds .ds-apps-status { font-size: 14px; font-weight: 500; }
.ds .ds-apps-empty { padding: 12px 24px; }

.ds.ds-modal-backdrop { background: transparent; padding: 24px; }
.ds .ds-modal-panel { min-width: 400px; padding: 22px 24px; border-radius: 18px;
    border: 1px solid transparent; box-shadow: 0 14px 40px rgba(0, 0, 0, 0.28); }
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
window.ds-bar-menu { background: transparent; }
box.ds.ds-home.ds-oven { background: none; }
window.ds-bar-menu .ds-modal-backdrop { padding: 12px; }
window.ds-bar-menu .ds-modal-panel { min-width: 300px; }
.ds .ds-switcher-scrim { padding: 0 0 14px 0; }
.ds .ds-switcher-topbar { padding: 18px 36px 14px 36px; min-height: 52px; }
.ds .ds-switcher-heading { font-size: 21px; font-weight: 700; letter-spacing: -0.01em; }
.ds .ds-switcher-count { font-size: 13px; font-weight: 700; min-width: 24px; min-height: 24px;
    padding: 2px 8px; border-radius: 999px; font-feature-settings: "tnum"; }
.ds .ds-switcher-ram-wrap { margin-left: 16px; }
.ds .ds-switcher-panel { min-width: 500px; padding: 18px 20px; border-radius: 18px;
    border: 1px solid transparent;
    box-shadow: 0 14px 40px rgba(0, 0, 0, 0.28); }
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
.ds progressbar.ds-ram-bar trough { min-height: 5px; border: none; border-radius: 999px; }
.ds progressbar.ds-ram-bar progress { min-height: 5px; border: none; border-radius: 999px; }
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
.ds .ds-vol-wrap { border-radius: 28px; padding: 14px; box-shadow: 0 12px 32px rgba(0, 0, 0, 0.28); }

window.ds-qs-win,
window.ds-qs-win.ds.ds-light,
window.ds-qs-win.ds.ds-dark { background: transparent; background-image: none; }
window.ds-qs-win .ds-modal-backdrop { padding: 14px 0 16px 0; }
.ds .ds-qs-panel { padding: 8px 14px 14px 14px; border-radius: 28px; }
.ds .ds-qs-handle { min-width: 40px; min-height: 4px; border-radius: 999px; }
.ds .ds-qs-tile { min-height: 76px; padding: 15px 18px 13px 18px; border-radius: 20px; }
.ds .ds-qs-title { font-size: 17px; font-weight: 600; }
.ds .ds-qs-sub { font-size: 15px; font-weight: 500; }
.ds .ds-qs-media { min-height: 70px; border-radius: 20px; padding: 0 9px 0 20px; }
.ds .ds-qs-media.has-art { padding-left: 9px; }
.ds .ds-qs-art { border-radius: 14px; }
.ds .ds-qs-mbtn { min-width: 52px; min-height: 52px; border-radius: 16px; padding: 0; }
.ds .ds-qs-panel.is-compact .ds-qs-tile { min-height: 52px; padding: 8px 18px; }
.ds .ds-qs-round { min-width: 48px; min-height: 48px; border-radius: 999px; padding: 0; }
.ds .ds-qs-plain { min-height: 66px; padding: 0 18px; border-radius: 20px; }
.ds .ds-qs-foot { min-height: 48px; padding-top: 2px; }
.ds .ds-qs-date { font-size: 16px; font-weight: 500; }
.ds .ds-qs-head { min-height: 48px; padding-bottom: 4px; }
.ds .ds-qs-page-title { font-size: 20px; font-weight: 700; }
.ds .ds-qs-scroll { min-height: 150px; }
.ds .ds-qs-subpage .ds-plate { border-radius: 16px; }
.ds .ds-qs-subpage .ds-row { min-height: 52px; padding: 4px 16px; }
.ds .ds-qs-subpage .ds-row.has-sub { min-height: 60px; }
.ds .ds-qs-net-acts { padding: 4px 16px 12px 16px; }
.ds .ds-qs-net-new { min-height: 48px; padding: 6px 0 6px 6px; }
.ds .ds-qs-net-new .ds-section { margin: 0; padding: 0; }
.ds .ds-qs-net-empty { padding: 4px 6px 8px 6px; }
.ds .ds-qs-dot { min-width: 10px; min-height: 10px; border-radius: 999px; margin: 4px 4px 0 0; }
.ds .ds-qs-power-pop { min-width: 280px; padding: 12px; border-radius: 20px;
    border: 1px solid transparent; box-shadow: 0 12px 32px rgba(0, 0, 0, 0.30); }
.ds .ds-qs-power-note { font-size: 14px; font-weight: 500; padding: 6px 8px 12px 8px; }
.ds .ds-qs-power-btn { min-height: 48px; padding: 0 16px; border-radius: 14px; }
.ds .ds-qs-power-btn label { font-size: 16px; font-weight: 600; }
.ds .ds-btn.ds-qs-timer-btn { min-height: 52px; padding: 0 6px; border-radius: 16px; }
.ds .ds-qs-panel.is-compact .ds-btn.ds-qs-timer-btn { min-height: 44px; }
.ds .ds-qs-panel .ds-swatch { min-width: 0; }
.ds .ds-qs-panel.is-compact .ds-qs-plain { min-height: 54px; }
.ds .ds-qs-panel.is-compact .ds-qs-media { min-height: 58px; }
.ds .ds-qs-panel.is-compact .ds-slider { min-height: 54px; }

window.ds-hp-win,
window.ds-hp-win.ds.ds-light,
window.ds-hp-win.ds.ds-dark { background: transparent; background-image: none; box-shadow: none; }
.ds .ds-hp-rail { padding: 16px 10px 12px 10px; }
.ds .ds-hp-head { min-height: 50px; }
.ds .ds-hp-room { min-height: 60px; padding: 0 12px; margin-bottom: 2px; border-radius: 18px; }
.ds .ds-hp-room-name { font-size: 18px; font-weight: 600; }
.ds .ds-hp-room-sub { font-size: 14px; font-weight: 500; }
.ds .ds-hp-off { min-height: 50px; margin-top: 8px; border-radius: 22px; }
.ds .ds-hp-off label { font-size: 16px; font-weight: 600; }
.ds .ds-hp-body { padding: 14px 0 0 0; }
.ds .ds-hp-top { min-height: 48px; margin: 0 20px 0 20px; }
.ds .ds-hp-sum { font-size: 17px; font-weight: 600; }
.ds .ds-hp-x { min-width: 48px; min-height: 48px; border-radius: 22px; }
.ds .ds-hp-act { min-height: 48px; padding: 0 16px; margin-left: 4px; border-radius: 22px; }
.ds .ds-hp-act label { font-size: 16px; font-weight: 600; }
.ds .ds-hp-grid { margin: 12px 20px 20px 20px; }
.ds .ds-hp-temps { margin-top: 12px; }
.ds .ds-hp-tile { padding: 14px 16px 12px 16px; border-radius: 20px; }
.ds .ds-hp-name { font-size: 18px; font-weight: 600; }
.ds .ds-hp-state { font-size: 15px; font-weight: 500; }
.ds .ds-hp-num { font-size: 36px; font-weight: 300; letter-spacing: -0.045em; line-height: 1; font-feature-settings: "tnum"; }
.ds .ds-hp-num.is-m { font-size: 30px; }
.ds .ds-hp-num.is-s { font-size: 24px; font-weight: 400; letter-spacing: -0.03em; }
.ds .ds-hp-num.is-xs { font-size: 18px; font-weight: 500; letter-spacing: -0.01em; }
.ds .ds-hp-more { min-width: 52px; min-height: 52px; margin: 2px 2px 0 0; padding: 0; border-radius: 18px; }
.ds .ds-hp-det { padding: 28px; }
.ds .ds-hp-det-tools { margin: 12px 12px 0 0; }
.ds .ds-hp-det-tools .ds-hp-x { margin-left: 4px; }
.ds .ds-hp-det-title { font-size: 25px; font-weight: 700; }
.ds .ds-hp-det-dim { font-size: 16px; font-weight: 500; margin-top: 2px; }
.ds .ds-hp-det-big { font-size: 64px; font-weight: 300; letter-spacing: -0.045em; margin-top: 8px; }
.ds .ds-hp-det-big.is-text { font-size: 38px; letter-spacing: -0.03em; margin-top: 18px; margin-bottom: 8px; }
.ds .ds-hp-det-pm { margin-top: 10px; }
.ds .ds-hp-det-dots { margin-top: 12px; }
.ds .ds-hp-dot-end { font-size: 13px; font-weight: 500; }
.ds .ds-hp-dot { min-width: 48px; min-height: 48px; padding: 0; border-radius: 24px; }
.ds .ds-hp-det-btns { margin-top: 12px; }
.ds .ds-hp-btn { min-height: 56px; padding: 0 8px; border-radius: 22px; }
.ds .ds-hp-btn label { font-size: 17px; font-weight: 600; }
.ds .ds-hp-btn.is-step { min-height: 60px; }
.ds .ds-hp-btn.is-step label { font-size: 34px; font-weight: 400; }
.ds .ds-hp-det-rows { margin-top: 6px; }
.ds .ds-hp-segs { margin: 116px 20px 0 0; }
.ds .ds-hp-seg { padding: 2px; border-radius: 22px; }
.ds .ds-hp-top .ds-hp-seg { margin: -2px 8px -2px 12px; }
.ds .ds-hp-segb { min-height: 48px; padding: 0 18px; border-radius: 20px; }
.ds .ds-hp-segs .ds-hp-segb { padding: 0 14px; }
.ds .ds-hp-segb label { font-size: 16px; font-weight: 600; }
.ds .ds-hp-segb.is-on label, .ds .ds-hp-btn.is-on label, .ds .ds-apps-filter-btn.is-sel label { font-weight: 700; }
.ds .ds-hp-row { min-height: 48px; padding: 0; border-radius: 18px; }
.ds .ds-hp-row label { font-size: 16px; font-weight: 500; }
.ds .ds-cam-order { padding: 0 20px 0 4px; }
.ds .ds-line.is-cam-row .ds-row { padding-right: 10px; border-top-left-radius: 0; border-bottom-left-radius: 0; }
.ds .ds-line.is-cam-row.is-first .ds-row { border-top-left-radius: 10px; border-top-right-radius: 0; }
.ds .ds-line.is-cam-row.is-last .ds-row { border-bottom-left-radius: 10px; border-bottom-right-radius: 0; }
.ds .ds-line.is-cam-row.is-first .ds-side { border-top-right-radius: 10px; }
.ds .ds-line.is-cam-row.is-last .ds-side { border-bottom-right-radius: 10px; }
.ds .ds-cam-head { min-height: 56px; padding: 4px 10px 4px 18px; }
.ds .ds-cam-title { font-size: 20px; font-weight: 700; }
.ds .ds-cam-dot { min-width: 9px; min-height: 9px; border-radius: 999px; }
.ds .ds-cam-status { font-size: 14px; font-weight: 500; font-feature-settings: "tnum"; }
.ds .ds-cam-status.is-live, .ds .ds-cam-status.is-stale { font-weight: 700; }
.ds .ds-cam-fs-timer-lbl { font-size: 18px; font-weight: 700; font-feature-settings: "tnum"; }
.ds .ds-cam-wait-lbl { font-size: 12px; font-weight: 600; }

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
.ds .ds-exit-hdr { padding: 0px 4px; }
.ds .ds-exit-hdr-title { font-size: 15px; font-weight: 600; }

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
.ds.ds-home .ds-dock-btn, .ds.ds-home .ds-dock-btn:hover, .ds.ds-home .ds-dock-btn:focus {
    min-width: 0; min-height: 0; padding: 0; border-radius: 0; background: none; outline: none; }
.ds.ds-home .ds-dock-name { font-size: 15px; line-height: 1.15; font-weight: 600; color: #ffffff; }
.ds.ds-home .ds-dock-sub { font-size: 13px; line-height: 1.1; font-weight: 500; color: rgba(255, 255, 255, 0.86); }
.ds.ds-home .ds-dock-name.is-14 { font-size: 14px; }
.ds.ds-home .ds-dock-name.is-12, .ds.ds-home .ds-dock-sub.is-12 { font-size: 12px; }
/* Az egyszínű ikonkeret teteje világosabb; a saját képű ikont a képe úgyis eltakarja */
.ds.ds-home .ds-dock-btn .ds-dock-frame, .ds .ds-apps-tile .ds-dock-frame { background-image: linear-gradient(to bottom, rgba(255, 255, 255, 0.18), rgba(255, 255, 255, 0) 62%); }
.ds .ds-icon-lip { box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.40); }
.ds .ds-dock-btn:active .ds-icon-lip, .ds .ds-apps-tile:active .ds-icon-lip { background: rgba(255, 255, 255, 0.20); }
.ds .ds-dock-btn:focus-visible .ds-icon-lip { box-shadow: 0 0 0 3px #ffffff; }
.ds .ds-dock-btn.is-icon-72 .ds-dock-frame, .ds .ds-dock-btn.is-icon-72 .ds-icon-state,
.ds .ds-dock-btn.is-icon-72 .ds-icon-lip { border-radius: 22px; }
.ds .ds-dock-btn.is-icon-64 .ds-dock-frame, .ds .ds-dock-btn.is-icon-64 .ds-icon-state,
.ds .ds-dock-btn.is-icon-64 .ds-icon-lip { border-radius: 20px; }
.ds .is-icon-60 .ds-dock-frame, .ds .is-icon-60 .ds-icon-state, .ds .is-icon-60 .ds-icon-lip { border-radius: 19px; }
.ds .ds-dock-btn.is-icon-56 .ds-dock-frame, .ds .ds-dock-btn.is-icon-56 .ds-icon-state,
.ds .ds-dock-btn.is-icon-56 .ds-icon-lip { border-radius: 17px; }
.ds .is-icon-36 .ds-dock-frame, .ds .is-icon-36 .ds-icon-state, .ds .is-icon-36 .ds-icon-lip { border-radius: 11px; }
.ds .ds-dock-btn.is-dimmed .ds-dock-frame { opacity: 0.42; }
.ds .ds-dock-btn.is-dimmed .ds-dock-name { opacity: 0.72; }
/* Kezdőlap widgetjei (widget_board.py): mindkét témában ugyanaz, mert a kártya képe adja a hátteret; a .ds-home
   azért kell, hogy a téma színei ne írják felül */
.ds.ds-home .ds-wg-control { min-width: 0; min-height: 0; border-radius: 999px; background: #ffffff; }
.ds.ds-home .ds-wg-failed { font-size: 17px; font-weight: 500; color: rgba(255, 255, 255, 0.72); padding: 0 12px; }
.ds.ds-home .ds-wg-hint { font-size: 22px; font-weight: 500; color: rgba(255, 255, 255, 0.85);
                          text-shadow: 0 1px 10px rgba(0, 0, 0, 0.7); padding: 0 24px; }
.ds.ds-home .ds-wg-x { min-width: 0; min-height: 0; padding: 0; border-radius: 999px; background: rgba(0, 0, 0, 0.34); }
.ds.ds-home .ds-wg-x:active { background: rgba(0, 0, 0, 0.6); }
.ds .ds-wg-dim { background: rgba(0, 0, 0, 0.5); }
.ds .ds-wg-ghost { border: 3px dashed #ffffff; border-radius: 30px; }
.ds .ds-wg-note { font-size: 19px; font-weight: 600; border-radius: 10px; padding: 10px 20px; }
.ds .ds-wg-tray { padding: 0 24px; }
.ds.ds-home .ds-wg-item, .ds.ds-home .ds-wg-item:hover, .ds.ds-home .ds-wg-item:focus {
    background: none; padding: 6px 12px; border-radius: 14px; }
.ds .ds-wg-acts { min-width: 288px; }
.ds.ds-home .ds-wg-acts .ds-btn { min-height: 46px; padding: 0 10px; border-radius: 10px; border-color: transparent; }
.ds.is-tight .ds-wg-acts .ds-btn { min-height: 44px; }
.ds.is-tight .ds-glass-card { padding: 8px 16px; }
.ds.is-tight .ds-wx-sep { margin: 2px 0; }
.ds.is-tight .ds-home-timer-num { font-size: 40px; margin-top: -4px; margin-bottom: -4px; }
.ds .ds-wp-card { padding: 6px; border-radius: 10px; border: 2px solid transparent; }
.ds .ds-wp-title { font-size: 15px; font-weight: 500; margin-top: 6px; }
.ds .ds-wp-card.is-sel .ds-wp-title { font-weight: 700; }

.ds .ds-btn { font-size: 17px; font-weight: 600; min-height: 44px; padding: 0 20px;
              border-radius: 8px; }
.ds .ds-btn label { font-size: 17px; font-weight: 600; }

.ds .ds-level { min-height: 44px; }
.ds .ds-seg { min-height: 14px; border-radius: 2px; }
.ds .ds-seg.is-cur { min-height: 30px; }

.ds .ds-switch-btn { min-width: 64px; min-height: 48px; padding: 0 6px; border-radius: 10px; }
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
{T} {{ background: {sheet}; color: {fg}; }}
{T} label {{ color: {fg}; }}
{T} .ds-rail, {T} .ds-rail-head {{ background: {sheet}; }}
{T} .ds-rail label {{ color: {fg}; }}
{T} .ds-rail .ds-rail-sum, {T} .ds-rail .ds-rail-foot label {{ color: {dim}; }}
{T} .ds-rail-item, {T} .ds-rail-foot {{ background: transparent; }}
{T} .ds-rail-item:active, {T} .ds-rail-foot:active {{ background: {rail_press}; }}
{T} .ds-rail-item.is-open {{ background: {on}; }}
{T} .ds-rail-item.is-open .ds-rail-name {{ color: {on_fg}; }}
{T} .ds-rail-item.is-open:active {{ background: {on_press}; }}
{T} .ds-rail-item.is-open .ds-rail-sum {{ color: {on_dim}; }}
{T} .ds-sheet, {T} .ds-page {{ background: {sheet}; }}
{T} .ds-settings-close, {T} .ds-settings-close:hover, {T} .ds-settings-close:focus,
{T} .ds-settings-close:active {{ background: transparent; }}
{T} .ds-settings-close-dot {{ background: {plate}; }}
{T} .ds-settings-close:active .ds-settings-close-dot {{ background: {plate_press}; }}
{T} .ds-about-badge {{ background: {on}; }}
{T} .ds-dim, {T} .ds-row-sub, {T} .ds-status, {T} .ds-note, {T} .ds-section,
{T} .ds-chev {{ color: {dim}; }}
{T} .ds-plate, {T} .ds-plate-scroll {{ background: {sheet}; }}
{T} .ds-row, {T} .ds-cell, {T} .ds-star, {T} .ds-side {{ background: {plate}; }}
{T} button.ds-row:active, {T} button.ds-star:active {{ background: {plate_press}; }}
{T} button.ds-room-head {{ background: transparent; }}
{T} .ds-foot {{ background: {plate}; border-top-color: {seg_off}; }}
{T} .ds-btn {{ background: {fill}; color: {fg}; }}
{T} .ds-btn:active {{ background: {fill_press}; }}
{T} .ds-btn.is-primary {{ background: {on}; color: {on_fg}; }}
{T} .ds-btn.is-primary label {{ color: {on_fg}; }}
{T} .ds-btn.is-primary:active {{ background: {on_press}; }}
{T} .ds-btn.is-danger {{ background-color: {danger}; color: {danger_fg}; background-image: {danger_icon};
    background-repeat: no-repeat; background-position: {danger_px}px center; padding-left: {danger_text}px; }}
{T} .ds-btn.is-danger label {{ color: {danger_fg}; }}
{T} .ds-seg {{ background: {seg_off}; }}
{T} .ds-seg.is-on {{ background: {on}; }}
{T} .ds-switch-btn {{ background: transparent; }}
{T} .ds-qs-subpage {{ background: {sheet}; }}
{T} .ds-qs-net, {T} .ds-qs-net-acts {{ background: {plate}; }}
{T} switch.ds-switch {{ background: {track_off}; }}
{T} switch.ds-switch:checked {{ background: {on}; }}
{T} switch.ds-switch slider {{ background: {knob}; }}
{T} switch.ds-switch:checked slider {{ background: {on_fg}; }}
{T} .ds-choice {{ background: {fill}; }}
{T} .ds-choice-opt {{ background: transparent; }}
{T} .ds-choice-opt:active {{ background: {fill_press}; }}
{T} .ds-choice-opt.is-sel, {T} .ds-choice-opt.is-sel:active {{ background: {on}; }}
{T} .ds-choice-opt.is-sel label {{ color: {on_fg}; }}
{T} .ds-radio {{ background: {plate}; border: 2px solid {track_off}; }}
{T} .ds-radio.is-sel {{ border-color: {on}; }}
{T} .ds-radio.is-sel .ds-radio-in {{ background: {on}; }}
{T} .ds-dot-linux {{ background: {dot_linux}; }}
{T} .ds-dot-app {{ background: {on}; }}
{T} .ds-rail-item.is-open .ds-dot-app {{ background: {on_fg}; }}
{T} .ds-rail-item.is-open .ds-dot-linux {{ box-shadow: 0 0 0 2px {on_fg}; }}
{T} button:disabled, {T} button:disabled label {{ opacity: 0.4; }}
{T} .ds-slider:disabled {{ opacity: 0.45; }}
{T} .ds-spinner {{ color: {on}; }}
{T} .ds-meter-seg {{ background: {seg_off}; }}
{T} .ds-meter-seg.is-on {{ background: {on}; }}
{T} entry.ds-entry, {T} passwordentry.ds-entry {{ background: {fill}; color: {fg};
    border-color: {track_off}; caret-color: {fg}; }}
{T} entry.ds-entry:focus-within, {T} passwordentry.ds-entry:focus-within {{
    border-color: {on}; }}
{T} entry.ds-entry text, {T} passwordentry.ds-entry text {{ color: {fg}; }}
{T} entry.ds-entry image, {T} passwordentry.ds-entry image {{ color: {dim}; }}

{T}.ds-home {{ background: {sheet}; color: {sky_fg}; }}
{T}.ds-home .ds-sky-dim {{ color: {sky_dim}; }}
{T}.ds-home .ds-home-pill, {T}.ds-home .ds-home-pill:hover, {T}.ds-home .ds-home-pill:focus,
{T}.ds-home .ds-home-pill:focus-visible {{ background: {pill}; color: {fg}; }}
{T}.ds-home .ds-home-pill:active {{ background: {pill_press}; }}
{T} .ds-glass {{ background: {glass}; color: {fg}; }}
{T} .ds-glass .ds-dim {{ color: {dim}; }}
{T} .ds-glass .ds-wx-sep {{ background: {line}; }}
{T} .ds-home-tact, {T} .ds-home-tact:hover, {T} .ds-home-tact:focus {{ background: {tint}; color: {fg}; }}
{T} .ds-home-tact:active {{ background: {tint_press}; }}
{T} .ds-home-tact.is-danger, {T} .ds-home-tact.is-danger:hover, {T} .ds-home-tact.is-danger:focus {{ background: {danger}; color: {danger_fg}; }}
{T} .ds-home-tact.is-danger label {{ color: {danger_fg}; }}
{T} .ds-dock-frame.is-neutral {{ background: {plate}; }}
{T} .ds-dock-frame.is-all {{ background: {all_apps}; }}
{T}.ds-home .ds-wg-tray {{ background: {sheet}; }}
{T}.ds-home .ds-wg-tray .ds-row-sub {{ color: {dim}; }}
{T}.ds-home .ds-wg-item:active {{ background: {plate_press}; }}
{T}.ds-home .ds-wg-note {{ background: {sheet}; color: {fg}; }}
{T} .ds-apps-name {{ color: {fg}; }}
{T} .ds-apps-status {{ color: {dim}; }}
{T}.ds-modal-backdrop {{ background: {scrim_modal}; }}
{T}.ds-vol-backdrop {{ background: transparent; }}
{T} .ds-modal-panel {{ background: {sheet}; color: {fg}; }}
{T} .ds-modal-title {{ color: {fg}; }}
{T} .ds-modal-sub, {T} .ds-modal-note {{ color: {dim}; }}
{T} .ds-modal-count {{ color: {fg}; }}
{T} .ds-switcher-scrim {{ background: {switcher_scrim}; }}
{T} .ds-switcher-heading {{ color: {fg}; }}
{T} .ds-switcher-count {{ background: {on}; color: {on_fg}; }}
{T} .ds-switcher-panel {{ background: {sheet}; color: {fg}; }}
{T} .ds-switcher-scroll {{ background: transparent; }}
{T} .ds-switcher-title {{ color: {fg}; }}
{T} .ds-switcher-sub {{ color: {dim}; }}
{T} .ds-switcher-hint {{ background: {sheet}; color: {fg}; }}
{T} .ds-switcher-empty {{ background: {sheet}; color: {fg}; }}
{T} .ds-switcher-close {{ background: {fill}; color: {fg}; }}
{T} .ds-switcher-close:active {{ background: {fill_press}; }}
{T} .ds-btn.is-secondary {{ background: {fill}; color: {fg}; }}
{T} .ds-btn.is-secondary:active {{ background: {fill_press}; }}
{T} .ds-card {{ background: {sheet}; color: {fg}; }}
{T} .ds-card.is-active {{ border-color: {on}; }}
{T} .ds-card-title {{ color: {fg}; }}
{T} .ds-card-sub, {T} .ds-ram {{ color: {dim}; }}
{T} .ds-card-tag {{ background: {fill}; color: {dim}; }}
{T} .ds-card.is-active .ds-card-tag {{ background: {on}; color: {on_fg}; }}
{T} .ds-card-dot {{ background: {on}; }}
{T} .ds-card-x {{ background: {fill}; color: {dim}; }}
{T} .ds-card-x:active {{ background: {fill_press}; color: {fg}; }}
{T} .ds-card-preview {{ background: {sheet}; }}
{T} .ds-card-fallback {{ background: {fill}; }}
{T} .ds-card-body.is-ask {{ background: {sheet}; }}
{T} progressbar.ds-ram-bar trough {{ background: {fill}; }}
{T} progressbar.ds-ram-bar progress {{ background: {on}; }}
{T} .ds-swatch {{ background: transparent; color: {fg}; }}
{T} .ds-swatch:active {{ background: {plate_press}; }}
{T} .ds-slider, {T} .ds-swatch-dot {{ color: {fg}; outline: 0 solid {on}; }}
{T} .ds-vol-wrap, {T} .ds-qs-panel, {T} .ds-apps-panel {{ background: {sheet}; color: {fg}; }}
{T} .ds-qs-handle {{ background: {track_off}; }}
{T} .ds-qs-tile, {T} .ds-qs-media {{ background: {plate}; color: {fg}; }}
{T} .ds-qs-tile:active {{ background: {plate_press}; }}
{T} .ds-qs-sub {{ color: {dim}; }}
{T} .ds-qs-tile.is-on {{ background: {on}; color: {on_fg}; }}
{T} .ds-qs-tile.is-on:active {{ background: {on_press}; }}
{T} .ds-qs-tile.is-on .ds-qs-title {{ color: {on_fg}; }}
{T} .ds-qs-tile.is-on .ds-qs-sub {{ color: {on_dim}; }}
{T} .ds-qs-mbtn {{ background: transparent; color: {fg}; }}
{T} .ds-qs-mbtn:active {{ background: {plate_press}; }}
{T} .ds-qs-round, {T} .ds-qs-plain {{ background: {plate}; color: {fg}; }}
{T} .ds-qs-round:active, {T} .ds-qs-plain:active {{ background: {plate_press}; }}
{T} .ds-qs-round.is-on {{ background: {on}; color: {on_fg}; }}
{T} .ds-qs-round.is-on:active {{ background: {on_press}; }}
{T} .ds-qs-date {{ color: {dim}; }}
{T} .ds-qs-page-title {{ color: {fg}; }}
{T} .ds-qs-power-pop {{ background: {sheet}; border-color: {line}; color: {fg}; }}
{T} .ds-qs-power-note {{ color: {dim}; }}
{T} .ds-qs-dot {{ background: {dot_linux}; box-shadow: 0 0 0 2px {plate}; }}
{T} .ds-qs-dot.is-app {{ background: {on}; }}
{T} .ds-hp-panel {{ background: {sheet}; color: {fg}; }}
{T} .ds-hp-rail {{ background: {sheet}; }}
{T} .ds-hp-room, {T} .ds-hp-off, {T} .ds-hp-x, {T} .ds-hp-act {{ background: transparent; color: {fg}; }}
{T} .ds-hp-room:active, {T} .ds-hp-off:active, {T} .ds-hp-x:active, {T} .ds-hp-act:active {{ background: {rail_press}; }}
{T} .ds-hp-act.is-main {{ background: {on}; color: {on_fg}; }}
{T} .ds-hp-act.is-main:active {{ background: {on_press}; }}
{T} .ds-hp-act.is-main label {{ color: {on_fg}; }}
{T} .ds-hp-off {{ background: {plate}; }}
{T} .ds-hp-off:active {{ background: {plate_press}; }}
{T} .ds-hp-room-sub {{ color: {dim}; }}
{T} .ds-hp-room.is-open {{ background: {on}; color: {on_fg}; }}
{T} .ds-hp-room.is-open:active {{ background: {on_press}; }}
{T} .ds-hp-room.is-open .ds-hp-room-name {{ color: {on_fg}; }}
{T} .ds-hp-room.is-open .ds-hp-room-sub {{ color: {on_dim}; }}
{T} .ds-hp-tile {{ background: transparent; color: {fg}; }}
{T} .ds-hp-tile .ds-hp-state {{ color: {dim}; }}
{T} .ds-hp-more, {T} .ds-hp-dot, {T} .ds-hp-row {{ background: transparent; color: {fg}; }}
{T} .ds-hp-more:active, {T} .ds-hp-row:active {{ background: alpha(currentColor, 0.10); }}
{T} .ds-hp-det {{ background: transparent; color: {fg}; }}
{T} .ds-hp-det-dim, {T} .ds-hp-dot-end {{ color: {dim}; }}
{T} .ds-hp-seg {{ background: {plate}; }}
{T} .ds-hp-segb {{ background: transparent; color: {fg}; }}
{T} .ds-hp-segb:active {{ background: {plate_press}; }}
{T} .ds-hp-segb.is-on {{ background: {on}; }}
{T} .ds-hp-segb.is-on:active {{ background: {on_press}; }}
{T} .ds-hp-segb.is-on label {{ color: {on_fg}; }}
{T} .ds-hp-btn {{ background: {plate}; color: {fg}; }}
{T} .ds-hp-btn:active {{ background: {plate_press}; }}
{T} .ds-hp-btn.is-on {{ background: {on}; color: {on_fg}; }}
{T} .ds-hp-btn.is-on:active {{ background: {on_press}; }}
{T} .ds-hp-btn.is-on label {{ color: {on_fg}; }}
{T} .ds-hp-btn.is-ask {{ background: {warn}; box-shadow: {warn_ring}; }}
{T} .ds-hp-btn.is-ask label {{ color: {warn_fg}; }}
{T} .ds-hp-tile:active {{ background: alpha(currentColor, 0.10); }}
{T} .ds-hp-num {{ color: {fg}; }}
{T} .ds-cam-head {{ background: {sheet}; }}
{T} .ds-cam-head-btn {{ background: transparent; color: {fg}; }}
{T} .ds-cam-head-btn:active {{ background: {tint_press}; }}
{T} .ds-cam-status {{ color: {dim}; }}
{T} .ds-cam-status.is-live, {T} .ds-cam-status.is-stale {{ color: {fg}; }}
{T} .ds-cam-dot {{ background: {danger}; }}
{T} .ds-cam-dot.is-stale {{ background: {warn}; }}
{T} .ds-cam-fs-timer-lbl, {T} .ds-cam-wait-lbl {{ color: #f2f4f5; }}
{T} .ds-hp-tile.is-warn .ds-hp-num {{ color: {warn_fg}; }}
{T} .ds-hp-tile.is-warn {{ background: {warn}; box-shadow: {warn_ring}; color: {warn_fg}; }}
{T} .ds-hp-tile.is-warn .ds-hp-name, {T} .ds-hp-tile.is-warn .ds-hp-state {{ color: {warn_fg}; }}
{T} .ds-toast-pill {{ background: {sheet}; color: {fg}; }}
{T} .ds-toast-lbl {{ color: {fg}; }}
{T} .ds-splash-bg {{ background: {sheet}; color: {fg}; }}
{T} .ds-splash-title {{ color: {fg}; }}
{T} .ds-splash-sub {{ color: {dim}; }}
{T} .ds-exit-card {{ background: {sheet}; color: {fg}; }}
{T} .ds-exit-hdr {{ background: {bar}; color: {fg}; }}
{T} .ds-exit-hdr-title {{ color: {fg}; }}
{T} entry.ds-apps-search {{ background: {tint}; border-color: {line};
    color: {fg}; caret-color: {fg}; }}
{T} entry.ds-apps-search:focus-within {{ border-color: {on}; }}
{T} entry.ds-apps-search text {{ color: {fg}; }}
{T} entry.ds-apps-search image {{ color: {dim}; }}
{T} .ds-apps-filter {{ background: {tint}; border-color: {line}; }}
{T} .ds-apps-filter-btn, {T} .ds-apps-filter-btn:hover, {T} .ds-apps-filter-btn:focus {{ background: transparent; color: {fg}; }}
{T} .ds-apps-filter-btn:active {{ background: {tint_press}; }}
{T} .ds-apps-filter-btn.is-sel, {T} .ds-apps-filter-btn.is-sel:hover,
{T} .ds-apps-filter-btn.is-sel:focus {{ background: {on}; color: {on_fg}; }}
{T} .ds-apps-filter-btn.is-sel label {{ color: {on_fg}; }}
{T} .ds-apps-tile, {T} .ds-apps-tile:hover, {T} .ds-apps-tile:focus {{ background: transparent; color: {fg}; }}
{T} .ds-apps-tile:active {{ background: {tint_press}; }}
{T} .ds-coil {{ color: {coil_text}; }}
{T} .ds-wp-card, {T} .ds-wp-card:hover, {T} .ds-wp-card:focus {{ background: {fill}; border-color: transparent; }}
{T} .ds-wp-card:active {{ background: {fill_press}; }}
{T} .ds-wp-card.is-sel, {T} .ds-wp-card.is-sel:hover, {T} .ds-wp-card.is-sel:focus {{ background: {on}; }}
{T} .ds-wp-title {{ color: {fg}; }}
{T} .ds-wp-card.is-sel .ds-wp-title {{ color: {on_fg}; }}
window.alarm {T}.ds-home {{ background: {coil}; color: #111111; }}
window.alarm {T}.ds-home label, window.alarm {T}.ds-home .ds-sky-dim,
window.alarm {T}.ds-home .ds-glass, window.alarm {T}.ds-home .ds-dim,
window.alarm {T}.ds-home .ds-coil {{ color: #111111; }}
window.alarm {T}.ds-home .ds-home-pill, window.alarm {T}.ds-home .ds-home-tact {{ background: rgba(17, 17, 17, 0.14); color: #111111; box-shadow: none; }}
window.alarm {T}.ds-home .ds-dock-name, window.alarm {T}.ds-home .ds-dock-sub {{ color: #ffffff; }}
window.alarm {T}.ds-home .ds-home-tact.is-danger {{ background: #111111; color: {coil}; }}
window.alarm {T}.ds-home .ds-home-tact.is-danger label {{ color: {coil}; }}
"""


# ---------------------------------------------------------------- logó és ikonok
LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">\n'
    '  <path d="M12 48 L50 17 L88 48 M32 33 V83 M68 33 V70 Q68 83 81 83"'
    ' fill="none" stroke="{stroke}" stroke-width="13"'
    ' stroke-linecap="round" stroke-linejoin="round"/>\n'
    '  <circle cx="50" cy="60" r="8" fill="{dot}"/>\n'
    '</svg>\n'
)


def logo_svg(stroke, dot, size=None):
    """A Pi5 Touch Home logójának SVG-je adott vonal- és pontszínnel; `size`: pontos képpontméret."""
    for color in (stroke, dot):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
            raise ValueError(f"érvénytelen szín: {color!r}")
    out = LOGO_SVG.format(stroke=stroke, dot=dot)
    if size is not None:
        px = max(1, int(size))
        out = out.replace("<svg ", f'<svg width="{px}" height="{px}" ', 1)
    return out


def icon_svg(src, color, size):
    """Egy src/icons/*.svg szövege adott színnel és pontos képpontmérettel (a 24-es
    viewBox megmarad, csak a kimeneti méret és a currentColor cserélődik)."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
        raise ValueError(f"érvénytelen szín: {color!r}")
    size = max(1, int(size))
    out = re.sub(r'(<svg\b[^>]*?)\swidth="[^"]*"', rf'\1 width="{size}"', src, count=1)
    out = re.sub(r'(<svg\b[^>]*?)\sheight="[^"]*"', rf'\1 height="{size}"', out, count=1)
    return out.replace("currentColor", color)


def icon_colors(name):
    """(alap, kiválasztott) ikonszín a sávban."""
    p = palette(name)
    return p["rail_icon"], p["on_fg"]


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
window:not(.no-anim) .ds .ds-home-tact,
window:not(.no-anim) .ds .ds-qs-tile,
window:not(.no-anim) .ds .ds-qs-round,
window:not(.no-anim) .ds .ds-qs-plain,
window.ds.ds-hp-win:not(.no-anim) .ds-hp-tile,
window:not(.no-anim) .ds .ds-qs-mbtn,
window:not(.no-anim) .ds .ds-choice-opt,
window:not(.no-anim) .ds .ds-switcher-close,
window:not(.no-anim) .ds .ds-settings-close .ds-settings-close-dot,
window:not(.no-anim) .ds .ds-wp-card,
window:not(.no-anim) .ds .ds-apps-filter-btn,
window:not(.no-anim) .ds .ds-dock-btn,
window:not(.no-anim) .ds .ds-apps-tile,
window:not(.no-anim) .ds button.ds-row,
window:not(.no-anim) .ds .ds-rail-item,
.ds.ds-modal-backdrop:not(.no-anim) .ds-btn,
.ds.ds-modal-backdrop:not(.no-anim) .ds-modal-btn,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-tile,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-round,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-plain,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-mbtn,
.ds.ds-modal-backdrop:not(.no-anim) .ds-switcher-close {{
    transition: transform {m["press"]}ms {eio}, background-color {m["press"]}ms {eio}, opacity {m["press"]}ms {eio};
}}
window:not(.no-anim) .ds .ds-btn:active,
window:not(.no-anim) .ds .ds-modal-btn:active,
window:not(.no-anim) .ds .ds-home-tact:active,
window:not(.no-anim) .ds .ds-qs-tile:active,
window:not(.no-anim) .ds .ds-qs-round:active,
window:not(.no-anim) .ds .ds-qs-plain:active,
window.ds.ds-hp-win:not(.no-anim) .ds-hp-tile:active,
window:not(.no-anim) .ds .ds-qs-mbtn:active,
window:not(.no-anim) .ds .ds-choice-opt:active,
window:not(.no-anim) .ds .ds-switcher-close:active,
window:not(.no-anim) .ds .ds-settings-close:active .ds-settings-close-dot,
window:not(.no-anim) .ds .ds-wp-card:active,
window:not(.no-anim) .ds .ds-apps-filter-btn:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-btn:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-modal-btn:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-tile:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-round:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-plain:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-qs-mbtn:active,
.ds.ds-modal-backdrop:not(.no-anim) .ds-switcher-close:active {{
    transform: scale(0.96);
}}
/* a kapszulán felirat van, ezért nyomáskor csak a színe vált: minden új nagyítás külön betűkészletet foglalna */
window:not(.no-anim) .ds .ds-home-pill {{ transition: background-color {m["recolor"]}ms {eio}, opacity 0ms; }}
window:not(.no-anim) .ds .ds-home-pill:active {{ transform: none; transition: background-color {m["press"]}ms {eio}; }}
window:not(.no-anim) .ds .ds-dock-btn:active,
window:not(.no-anim) .ds .ds-apps-tile:active {{
    transform: scale(0.94);
}}
window:not(.no-anim) .ds button.ds-row:active,
window:not(.no-anim) .ds .ds-rail-item:active {{
    transform: scale(0.99);
}}
window.ds.ds-hp-win:not(.no-anim) .ds-hp-name,
window.ds.ds-hp-win:not(.no-anim) .ds-hp-state {{
    transition: color {m["light"]}ms {eo};
}}
window.ds.ds-hp-win:not(.no-anim) .ds-cam-fs-bar {{
    transition: opacity 180ms {eio};
}}
window.ds.ds-hp-win:not(.no-anim) .ds-cam-ov-btn {{
    transition: background-color {m["press"]}ms {eio}, transform {m["press"]}ms {eio};
}}
window.ds.ds-hp-win:not(.no-anim) .ds-cam-ov-btn:active,
window.ds.ds-hp-win:not(.no-anim) .ds-cam-ov-btn.is-pressed {{
    transform: scale(0.94);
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
/* Felhúzás és megállás: az app képe a kártyájába simul (switcher_flight.py), a többi köré érkezik. A fátyol is ott készül. */
@keyframes ds-near {{
  from {{ opacity: 0; }}
  to {{ opacity: 1; }}
}}
@keyframes ds-card-near {{
  from {{ opacity: 0; transform: translateX(120px); }}
  to {{ opacity: 1; transform: translateX(0); }}
}}
.ds.ds-modal-backdrop.is-waiting {{ opacity: 0; }}
.ds.ds-modal-backdrop.ds-switcher-scrim.is-flying {{ background: transparent; }}
.ds.is-flying .ds-switcher-topbar,
.ds.is-flying .ds-switcher-hint,
.ds.is-flying .ds-card.is-landing {{ animation: ds-near {m["switcher_fly"]}ms {eo} both; }}
.ds.is-flying .ds-card.is-after {{ animation: ds-card-near {m["switcher_fly"]}ms {eo} both; }}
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


def _danger_icon(size):
    """A veszélyes gomb jele a CSS-be ágyazva: a piros így a bordó kiemelés mellett sem téveszthető össze."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "launch_err.svg"), encoding="utf-8") as f:
        svg = f.read().replace("<svg ", f'<svg width="{size}" height="{size}" ', 1).replace("currentColor", "#ffffff")
    return f'url("data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}")'


# A klíma kiválasztott üzemmódgombja a csempéje színét kapja
CLIMATE_BUTTON = """
{T} .ds-hp-btn.is-on.is-{mode} {{ background: {bg}; color: {fg}; }}
{T} .ds-hp-btn.is-on.is-{mode}:active {{ background: {press}; }}
{T} .ds-hp-btn.is-on.is-{mode} label {{ color: {fg}; }}
"""


def _cam_overlay_css():
    """A képre tett kameravezérlők és a nagy ablak fejlécgombjainak egységes CSS-e `CAM_OVERLAY`-ból."""
    c = CAM_OVERLAY
    return (
        f".ds .ds-cam-ov-btn {{ min-width: {c['btn']}px; min-height: {c['btn']}px; padding: 0; border-radius: 999px; "
        f"background: {c['bg']}; border: {c['border']}; color: {c['fg']}; }}\n"
        f".ds .ds-cam-ov-btn:active, .ds .ds-cam-ov-btn.is-pressed {{ background: {c['bg_press']}; }}\n"
        f".ds .ds-cam-open {{ margin: {c['margin']}px; }}\n"
        f".ds .ds-cam-fs-bar {{ margin: {c['margin']}px; }}\n"
        f".ds .ds-cam-ov-pill {{ margin: {c['margin']}px; border-radius: 999px; "
        f"background: {c['bg']}; border: {c['border']}; color: {c['fg']}; }}\n"
        f".ds .ds-cam-fs-timer {{ padding: 8px 14px; }}\n"
        f".ds .ds-cam-wait {{ padding: 5px 12px; }}\n"
        f".ds .ds-cam-head-btn {{ min-width: {c['head_btn']}px; min-height: {c['head_btn']}px; "
        f"padding: 0; border-radius: 999px; }}\n"
    )


def build_css(ui_scale):
    """A teljes dizájnrendszer-CSS mindkét témára (téma = osztály a gyökéren, csere újratöltés nélkül)."""
    f = dp_factor(ui_scale)
    out = [scale_css(STATIC + "\n" + _cam_overlay_css(), f), build_motion_css()]
    mark = dict(danger_icon=_danger_icon(dp(18, ui_scale)), danger_px=dp(14, ui_scale), danger_text=dp(40, ui_scale))
    for name in ("light", "dark"):
        p = palette(name)
        out.append("".join(CLIMATE_BUTTON.format(T=f".ds.ds-{name}", mode=mode, bg=bg, fg=fg, press=pth_theme.mix(bg, fg, 0.10))
                           for mode, bg, fg in ((m, c, pth_theme.ink(c)[0]) for m, c in pth_theme.CLIMATE.items())))
        out.append(COLORS.format(**mark, T=f".ds.ds-{name}", warn_ring=f"inset 0 0 0 {dp(2, ui_scale)}px {p['warn_fg']}", **p))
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
    background-color: {bar};
    color: {fg};
}}
tooltip {{
    background-color: {sheet};
    color: {fg};
    border: {border_px}px solid {wm_border};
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
    color: {fg};
    background-color: transparent;
    background-repeat: no-repeat;
    background-position: {ha_icon_x}px center;
    background-size: {ha_icon}px {ha_icon}px;
    background-image: url("{icon_dir}/nav_ha.svg");
}}
#custom-back, #custom-home, #custom-switcher, #custom-kb, #custom-quick {{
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
    background-image: url("{icon_dir}/nav_keyboard_hide.svg");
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
#custom-kb.open:hover {{
    animation: wb-tap-plate 350ms ease-in 1;
}}
#custom-switcher.active, #custom-switcher.active:hover {{
    background-color: {on};
    border-color: {on};
    background-image: url("{icon_dir}/nav_switcher_active.svg");
}}
#custom-quick.active, #custom-quick.active:hover {{
    background-color: {on};
    border-color: {on};
    background-image: url("{icon_dir}/nav_quick_active.svg");
}}
"""


def waybar_icon_specs(theme_name):
    """A waybar saját vonalas SVG-ikonjainak (kimeneti fájlnév, forrás SVG név, szín) listája."""
    pal = palette("light" if theme_name == "light" else "dark")
    return (
        ("nav_back.svg", "nav_back", pal["fg"]),
        ("nav_home.svg", "nav_home", pal["fg"]),
        ("nav_switcher.svg", "nav_switcher", pal["fg"]),
        ("nav_switcher_active.svg", "nav_switcher", pal["on_fg"]),
        ("nav_keyboard.svg", "nav_keyboard", pal["fg"]),
        ("nav_keyboard_hide.svg", "nav_keyboard_hide", pal["fg"]),
        ("nav_quick.svg", "nav_quick", pal["fg"]),
        ("nav_quick_active.svg", "nav_quick", pal["on_fg"]),
        ("nav_ha.svg", "nav_ha", pal["fg"]),
    )


BAR_HA = "custom/ha"          # az Otthon gomb: szélesebb a többinél, élő szöveggel


def build_waybar_config(ui_scale, nav_align="left", app_dir="/opt/pi5-touch-home", ha=False):
    """Az alsó navigációs sáv (waybar) konfigurációja a választott elrendezéssel. `ha`: az Otthon gomb is
    kint van: középső navigációnál a bal szélen, különben a szabad középen, így a többi gomb nem mozdul."""
    align = nav_align if nav_align in ("left", "center", "right") else DEFAULT_NAV_ALIGN
    nav_mods = ["custom/back", "custom/home", "custom/switcher"]
    if align == "center":
        m_left, m_center, m_right = [], nav_mods, ["custom/kb", "custom/quick"]
    elif align == "right":
        m_left, m_center, m_right = ["custom/quick", "custom/kb"], [], nav_mods
    else:
        m_left, m_center, m_right = nav_mods, [], ["custom/kb", "custom/quick"]
    if ha:
        (m_left if align == "center" else m_center).append(BAR_HA)
    app_dir = str(app_dir or "/opt/pi5-touch-home").rstrip("/")
    bar_h = dp(SIZE["wb_height"], ui_scale)
    return {
        "layer": "top",
        "position": "bottom",
        "height": bar_h,
        "reload_style_on_change": True,      # téma- és színváltáskor a sáv nem tűnik el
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


def _bar_groups(width, ui_scale, nav_align, ha=False):
    """A sáv gombcsoportjai: `([[(gomb, bal, jobb), …], …], a csoport körüli keskeny rés)`; a gombok közti rés
    fele-fele a szomszédoké. A méretek a `build_waybar_css` szerint."""
    f = dp_factor(ui_scale)
    edge, gap, btn, border, ha_w = (max(1, int(v * f + 0.5)) for v in (
        12, 4, SIZE["wb_btn_min_w"], 1, SIZE["wb_ha_w"]))
    conf = build_waybar_config(ui_scale, nav_align, ha=ha)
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


def bar_button_at(x, width, ui_scale, nav_align="left", ha=False):
    """Melyik gombé a sáv `x` képpontja (pl. `custom/home`), vagy None az üres részen. A gombok közti keskeny
    rés a szomszéd gombé."""
    groups, edge = _bar_groups(width, ui_scale, nav_align, ha)
    for cells in groups:
        if cells[0][1] - edge <= x < cells[-1][2] + edge:
            return next((m for m, _a, b in cells if x < b), cells[-1][0])
    return None


def bar_gaps(width, ui_scale, nav_align="left", ha=False):
    """A sáv üres részei: `[(bal, jobb), …]` képpontban; pontosan ott, ahol a `bar_button_at` None."""
    groups, edge = _bar_groups(width, ui_scale, nav_align, ha)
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
    x = next(a for cells in _bar_groups(width, ui_scale, nav_align, True)[0]
             for m, a, _b in cells if m == BAR_HA) + gap
    bar_h, w, h = (dp(SIZE[k], ui_scale) for k in ("wb_height", "wb_ha_w", "wb_btn_h"))
    return int(x), height - bar_h + max(0, (bar_h - h) // 2), w, h


def build_waybar_css(ui_scale, theme_name="dark", icon_dir="icons", nav_align="left"):
    """A téma- és elrendezéskövető waybar CSS előállítása az adott UI_SCALE-hez."""
    tname = "light" if theme_name == "light" else "dark"
    align = nav_align if nav_align in ("left", "center", "right") else DEFAULT_NAV_ALIGN
    pal = palette(tname)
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
#   icon : shade, max, iconify, menu, close
# shade = Teljes képernyő, max = Teljes méret, iconify = Kicsinyítés, menu = szándékosan üres,
# nem reagáló rés a Bezárás előtt (a véletlen bezárás ellen), close = Bezárás a jobb szélen.
# A gombok funkcióit az rc.xml egérkötései adják (Shade → ToggleFullscreen, WindowMenu → semmi).
WM_THEME_NAME = "pi5-touch-home"
WM_LAYOUT = "icon:shade,max,iconify,menu,close"
SNAP_FILL = "4d"         # a szélre húzás kijelölésének átlátszósága (30%)
WM_BUTTONS = (
    # (labwc gombnév, forrás ikon) – a *_toggled változat a gomb másik állapota
    ("shade", "win_fullscreen"),
    ("shade_toggled", "win_fullscreen"),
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


def wm_button_files(icon_sources, ui_scale, theme_name="dark"):
    """A labwc téma gombfájljai: {fájlnév: SVG szöveg}.

    icon_sources: {ikonnév: SVG forrás}. Aktív ablakon a szöveg színe, inaktívon a halvány.
    A *_hover-* fájlok megegyeznek az alappal: így a labwc nem rajzol rá kiemelést, ami
    érintésnél (az ujj helyén maradó mutató miatt) beragadna."""
    pal = palette("light" if theme_name == "light" else "dark")
    met = wm_metrics(ui_scale)
    out = {}
    for name, icon in WM_BUTTONS:
        src = icon_sources[icon]
        for state, color in (("active", pal["fg"]), ("inactive", pal["dim"])):
            svg = wm_button_svg(src, color, met["btn_w"], met["btn_h"], met["glyph"])
            out[f"{name}-{state}.svg"] = svg
            if name.endswith("_toggled"):
                out[f"{name}_hover-{state}.svg"] = svg
                out[f"{name[:-len('_toggled')]}_toggle_hover-{state}.svg"] = svg
            else:
                out[f"{name}_hover-{state}.svg"] = svg
    return out


def build_labwc_themerc(ui_scale, theme_name="dark"):
    """A labwc themerc-override: méretek a dp-skálából, színek a dizájnrendszer palettájából."""
    tname = "light" if theme_name == "light" else "dark"
    pal = palette(tname)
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
        ("window.active.border.color", pal["on"]),
        ("window.inactive.border.color", pal["wm_border"]),
        ("window.active.title.bg", "Solid"),
        ("window.active.title.bg.color", pal["bar"]),
        ("window.inactive.title.bg", "Solid"),
        ("window.inactive.title.bg.color", pal["bar"]),
        ("window.active.label.text.color", pal["fg"]),
        ("window.inactive.label.text.color", pal["dim"]),
        ("window.active.button.unpressed.image.color", pal["fg"]),
        ("window.inactive.button.unpressed.image.color", pal["dim"]),
        # Szélre húzáskor a leendő hely kijelölése; a kettős keret sötét és világos háttéren is látszik
        ("snapping.overlay.edge.bg.enabled", "yes"),
        ("snapping.overlay.edge.bg.color", pal["on"] + SNAP_FILL),
        ("snapping.overlay.edge.border.enabled", "yes"),
        ("snapping.overlay.edge.border.width", dp(2, ui_scale)),
        ("snapping.overlay.edge.border.color", f'{pal["on"]},{pal["on_fg"]}'),
        # Ablakmenü (az app ikonjára koppintva): érintésre méretezett sorok
        ("menu.width.min", dp(240, ui_scale)),
        ("menu.width.max", dp(360, ui_scale)),
        ("menu.border.width", met["border"]),
        ("menu.border.color", pal["wm_border"]),
        ("menu.items.padding.x", dp(16, ui_scale)),
        ("menu.items.padding.y", dp(13, ui_scale)),
        ("menu.items.bg.color", pal["plate"]),
        ("menu.items.text.color", pal["fg"]),
        ("menu.items.active.bg.color", pal["on"]),
        ("menu.items.active.text.color", pal["on_fg"]),
        ("menu.separator.width", met["border"]),
        ("menu.separator.padding.width", dp(12, ui_scale)),
        ("menu.separator.padding.height", dp(4, ui_scale)),
        ("menu.separator.color", pal["wm_menu_line"]),
    ]
    head = ("# Pi5 Touch Home – a display.py generálja a dizájnrendszerből (design.py), "
            f"téma: {tname}. Kézzel ne szerkeszd.\n")
    return head + "".join(f"{k}: {v}\n" for k, v in rows)
