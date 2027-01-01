#!/usr/bin/env python3
"""Pi5 Touch Home – a képernyő-billentyűzet (squeekboard) magassága, kiosztás-aránya és stílusa.

A billentyűzet magasságát CSAK ez a modul számolja; mindenki innen veszi:
  - a squeekboard a gsettings szorzóiból (display.py írja be),
  - a labwc ablakméretező billentyűje (display.osk_keybinds_xml),
  - a Beállítások görgetése (ds.py) a proxy által mért, tényleges értékből.

A squeekboard a panel magasságát a képernyő fizikai méretéből dönti el. Ha a kijelző ezt nem
közli (a miénk nem), 60 × 120 mm-es, álló telefonnak veszi: a képernyő felét kéri, és az ÁLLÓ
helyzet szorzóját használja, nem a fekvőét. Ezért mindkét szorzót beállítjuk.

Két kiosztás-változat közül lehet választani (Beállítások › Megjelenés, vagy a sáv
billentyűzet-gombjának hosszú nyomása; a választás egyetlen helye a „variant” fájl), azonos magassággal és gombokkal:
  wide    Széles: a gombok a teljes szélességet kitöltik
  center  Középső: laptopnyi gombok középen, két oldalt üres sávval

Parancs:  osk_layout.py [wide | center | toggle]
"""
import json
import os
import re
import sys
import tempfile

import design as pth_design

SCHEMA = "sm.puri.Squeekboard"
HEIGHT_SHARE = 0.37             # a kijelző ekkora része Normál méretnél
MAX_HEIGHT_PCT = 42             # semelyik méretnél ne haladja meg a képernyő 42%-át
VARIANT_NAMES = (("wide", "Széles"), ("center", "Középső"))
VARIANTS = tuple(k for k, _n in VARIANT_NAMES)
DEFAULT_VARIANT = "wide"

# A kiosztás a squeekboard saját egységében: a panel mindig 5 × 30 egység magas, a szélessége a
# kijelző arányából jön. Így vízszintesen és függőlegesen azonos a nagyítás, a gombok sarka és a
# betűk nem torzulnak, és minden (betű, ikon, hézag) együtt nő a mérettel.
ROWS = 5
ROW_U = 30.0
COLS = 14.5                     # minden sor pontosan ennyi alapgomb széles
CENTER_KEY_U = ROW_U * 19 / 16  # ~17 mm széles gomb a 15,6"-os kijelzőn, Normál méretnél
KEY_WIDTHS = {                  # a gombok szélessége alapgombban mérve
    "default": 1.0,
    "backspace": 1.5,
    "tab": 2.5,
    "indent": 0.5,
    "enter": 2.0,
    "shift": 1.25,
    "sym-row": COLS / 14,
    "change-view": 1.5,
    "tab-active": 1.5,
    "emoji-key": 1.3,
    "emoji-btn": 1.0,
    "emoji-active": 1.0,
    "spaceline": 5.75,
    "spaceline-num": 4.25,      # a számbillentyűzet ABC nézetében a 123 gomb (1,5) mellett
    "arrow": 1.0,
    "hide-key": 1.25,
}
# Számbillentyűzet (number, pin): 4 sor tölti ki az 5 sor magasságát (4 × 37,5 = 150)
NUM_ROWS = 4
NUM_ROW_U = ROWS * ROW_U / NUM_ROWS
NUM_COLS = 4.5                  # 1 + 1 + 1 + 1,5 (az utolsó sorban 1 + 1 + 1 + 0,75 + 0,75)
NUM_SHARE = {"wide": 0.60, "center": 0.45}
NUM_WIDTHS = {
    "num-key": 1.0,
    "num-back": 1.5,
    "num-side": 1.5,
    "num-enter": 1.5,
    "num-abc": 0.75,
    "num-hide": 0.75,
    "num-blank": 1.0,
    "num-blank-side": 1.5,
}

# A nav_keyboard_hide.svg tiszta kitöltött útvonalakkal: a GTK3 szimbolikus ikon-átszínezője
# a stroke="currentColor" + fill="none" téglalapot tömörre töltené.
HIDE_ICON_NAME = "nav-keyboard-hide-symbolic.svg"
HIDE_ICON_SVG = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24">\n'
    '  <g fill="black" stroke="none">\n'
    '    <path fill-rule="evenodd" d="'
    'M 4,1.5 H 20 A 3,3 0 0 1 23,4.5 V 13.5 A 3,3 0 0 1 20,16.5 H 4 '
    'A 3,3 0 0 1 1,13.5 V 4.5 A 3,3 0 0 1 4,1.5 Z '
    'M 4,3.5 A 1,1 0 0 0 3,4.5 V 13.5 A 1,1 0 0 0 4,14.5 H 20 '
    'A 1,1 0 0 0 21,13.5 V 4.5 A 1,1 0 0 0 20,3.5 Z"/>\n'
    '    <circle cx="6" cy="6.5" r="1.1"/>\n'
    '    <circle cx="10" cy="6.5" r="1.1"/>\n'
    '    <circle cx="14" cy="6.5" r="1.1"/>\n'
    '    <circle cx="18" cy="6.5" r="1.1"/>\n'
    '    <rect x="7" y="10.5" width="10" height="2" rx="1"/>\n'
    '    <path d="M 8.293,19.707 L 11.293,22.707 A 1,1 0 0 0 12.707,22.707 '
    'L 15.707,19.707 A 1,1 0 0 0 14.293,18.293 L 12,20.586 L 9.707,18.293 '
    'A 1,1 0 0 0 8.293,19.707 Z"/>\n'
    '  </g>\n'
    '</svg>\n'
)

CFG_DIR = os.path.join(os.path.expanduser("~"), ".config", "pi5-touch-home")
HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "squeekboard-hu.yaml")
RESOURCE_PREFIX = "/sm/puri/squeekboard"


def out_dir():
    return os.path.join(CFG_DIR, "squeekboard")


def keyboards_dir():
    return os.path.join(out_dir(), "keyboards")


def style_dir():
    return os.path.join(out_dir(), "style")


def variant_path():
    return os.path.join(out_dir(), "variant")


def _geometry_path():
    return os.path.join(out_dir(), "geometry.json")


# ------------------------------------------------------------------ magasság
def kb_height(screen_h, factor=1.0):
    """A billentyűzet magassága képpontban (37% × felületméret, legfeljebb 42%).

    Pár képponttal igazítva, hogy a fölötte maradó hely a sáv fölötti terület egész százaléka legyen: a labwc régiója csak
    ilyet ismer, és az újratöltésekor az ablakot a régióhoz igazítja. Így az ablak akkor sem mozdul (16:9-es kijelzőn)."""
    h = int(screen_h)
    cap = h * MAX_HEIGHT_PCT // 100
    want = max(120, min(cap, round(h * HEIGHT_SHARE * float(factor))))
    usable = h - pth_design.dp(pth_design.SIZE["wb_height"], round(h / 1080 * float(factor), 4))
    fits = [kb for kb in (usable - usable * pct // 100 for pct in range(1, 100)) if 120 <= kb <= cap]
    return min(fits, key=lambda kb: abs(kb - want), default=want)


def gsettings_values(screen_h, factor=1.0):
    """A squeekboard két magasság-szorzója, hogy a panel pontosan kb_height() képpont legyen.

    A squeekboard lefelé kerekít, ezért fél képponttal többet kérünk. Ismeretlen fizikai méretnél
    a képernyő felét szorozza az álló értékkel, ismertnél a harmadát a fekvővel.
    """
    want = kb_height(screen_h, factor) + 0.5
    out = []
    for key, base in (("horizontal", int(screen_h) // 3), ("vertical", int(screen_h) // 2)):
        out.append((SCHEMA, f"scale-in-{key}-screen-orientation",
                    f"{max(0.5, min(2.0, want / base)):.5f}"))
    return out


def expected_height():
    """A legutóbb generált kijelzőmérethez tartozó magasság, vagy None."""
    geo = _load_geometry()
    return kb_height(geo["h"], geo["factor"]) if geo else None


def current_height(fallback_h):
    """A billentyűzet tényleges magassága; amíg nincs a képernyőn, a várható.

    fallback_h: a hívó felületének magassága, ha még semmilyen adat nincs.
    """
    try:
        import osk_proxy as pth_osk_proxy
        real = pth_osk_proxy.read_osk_height()
    except Exception:
        real = 0
    return real or expected_height() or kb_height(fallback_h)


# ------------------------------------------------------------------ kiosztás
def variant():
    try:
        with open(variant_path(), encoding="utf-8") as f:
            v = f.read().strip()
    except OSError:
        return DEFAULT_VARIANT
    return v if v in VARIANTS else DEFAULT_VARIANT


def metrics(name, w, h, factor=1.0):
    """A kiosztás méretei: egységnyi képpont, alapgomb szélessége és oldalsó margó (egységben)."""
    px = kb_height(h, factor) / (ROWS * ROW_U)
    total = int(w) / px
    key = CENTER_KEY_U if name == "center" else total / COLS
    key = min(key, total / COLS)
    return {"px": px, "key": key, "side": (total - COLS * key) / 2}


def build_keyboard(template, name, w, h, factor=1.0):
    """A magyar kiosztás a kért változathoz: a gombok sora a sablonból, a méretük innen jön."""
    m = metrics(name, w, h, factor)
    head = [f"margins: {{ top: 0, side: {m['side']:.4f}, bottom: 0 }}", "", "outlines:"]
    head += [f"    {k}: {{ width: {v * m['key']:.4f}, height: {ROW_U:.0f} }}"
             for k, v in KEY_WIDTHS.items() if k != "spaceline-num"]
    text, n = re.subn(r"(?ms)^outlines:.*?(?=^views:)", lambda _m: "\n".join(head) + "\n\n", template, count=1)
    if n != 1:
        raise ValueError("a kiosztás sablonjában nincs outlines / views szakasz")
    return text


def numeric_metrics(name, w, h, factor=1.0):
    """A számbillentyűzet méretei (egységben): a 4 soros számlap alapegysége és teljes szélessége."""
    m = metrics(name, w, h, factor)
    total = int(w) / m["px"]
    share = NUM_SHARE["center" if name == "center" else "wide"]
    pad_w = min(total * share, COLS * m["key"])
    return {**m, "total": total, "pad_w": pad_w, "num_key": pad_w / NUM_COLS}


def build_numeric_keyboard(template, name, w, h, factor=1.0, pin=False):
    """Szám- (`number`) vagy `pin` kiosztás: 4 soros nagy számlap alapnézetként, ABC-vel a teljes
    magyar billentyűzetre (onnan `123`-mal vissza). A magasság és a nagyítás azonos a teljesével."""
    m = numeric_metrics(name, w, h, factor)
    head = [f"margins: {{ top: 0, side: {m['side']:.4f}, bottom: 0 }}", "", "outlines:"]
    head += [f"    {k}: {{ width: {v * m['key']:.4f}, height: {ROW_U:.0f} }}" for k, v in KEY_WIDTHS.items()]
    head += [f"    {k}: {{ width: {v * m['num_key']:.4f}, height: {NUM_ROW_U:.2f} }}" for k, v in NUM_WIDTHS.items()]

    views_sec, sep, btns_sec = template.partition("\nbuttons:\n")
    if not sep or "\nviews:\n" not in views_sec:
        raise ValueError("a kiosztás sablonjában nincs views / buttons szakasz")
    body = views_sec.split("\nviews:\n", 1)[1]
    body = re.sub(r"(?m)^    base:\s*$", "    letters:", body, count=1)
    body = re.sub(
        r'^(\s+- ")(show_symbols|show_letters)( .*?) space (Left Right hide_kb")$',
        r"\1show_num \2\3 space_num \4",
        body,
        flags=re.M,
    )
    if pin:
        num_rows = [
            '        - "num_1 num_2 num_3 num_BackSpace"',
            '        - "num_4 num_5 num_6 pin_blank_side"',
            '        - "num_7 num_8 num_9 num_Return"',
            '        - "pin_blank_l num_0 pin_blank_r num_abc num_hide_kb"',
        ]
    else:
        num_rows = [
            '        - "num_1 num_2 num_3 num_BackSpace"',
            '        - "num_4 num_5 num_6 num_minus"',
            '        - "num_7 num_8 num_9 num_Return"',
            '        - "num_comma num_0 num_dot num_abc num_hide_kb"',
        ]
    views_out = "views:\n    base:\n" + "\n".join(num_rows) + "\n" + body

    btns_out = re.sub(r'(\b(?:set_view|unlock_view):\s*)"base"', r'\1"letters"', btns_sec)
    extra_btns = [
        '    show_num:',
        '        action:',
        '            set_view: "base"',
        '        outline: "change-view"',
        '        label: "123"',
        '    space_num:',
        '        outline: "spaceline-num"',
        '        text: " "',
        '    num_BackSpace:',
        '        outline: "num-back"',
        '        icon: "edit-clear-symbolic"',
        '        action: "erase"',
        '    num_Return:',
        '        outline: "num-enter"',
        '        icon: "key-enter"',
        '        keysym: "Return"',
        '    num_abc:',
        '        action:',
        '            set_view: "letters"',
        '        outline: "num-abc"',
        '        label: "ABC"',
        '    num_hide_kb:',
        '        outline: "num-hide"',
        '        icon: "nav-keyboard-hide-symbolic"',
        '        keysym: "F24"',
    ]
    for d in "0123456789":
        extra_btns.append(f'    num_{d}: {{ outline: "num-key", label: "{d}", text: "{d}" }}')
    if pin:
        extra_btns += [
            '    pin_blank_side: { outline: "num-blank-side", text: "" }',
            '    pin_blank_l: { outline: "num-blank", text: "" }',
            '    pin_blank_r: { outline: "num-blank", text: "" }',
        ]
    else:
        extra_btns += [
            '    num_minus: { outline: "num-side", label: "-", text: "-" }',
            '    num_comma: { outline: "num-key", label: ",", text: "," }',
            '    num_dot: { outline: "num-key", label: ".", text: "." }',
        ]
    return "---\n" + "\n".join(head) + "\n\n" + views_out + "\nbuttons:\n" + btns_out.rstrip("\n") + "\n" + "\n".join(extra_btns) + "\n"


def key_centers(template, name, w, h, bar_h, factor=1.0, view="base", numeric=False):
    """Egy nézet gombjainak középpontja képernyő-képpontban: [(sor, gombnév, x, y)] (próbákhoz)."""
    m = numeric_metrics(name, w, h, factor) if numeric else metrics(name, w, h, factor)
    body = re.search(rf"(?ms)^    {re.escape(view)}:\n(.*?)(?=^    \w+:|^\S)", template).group(1)
    rows = [re.sub(r"\\(.)", r"\1", r).split() for r in re.findall(r'^\s+- "(.*)"$', body, flags=re.M)]
    outline, button = {}, None
    for ln in template.partition("\nbuttons:\n")[2].splitlines():
        if ln.startswith("    ") and not ln.startswith("     ") and ":" in ln:
            key_part, _, rest = ln.strip().partition(":")
            button = key_part.strip().strip('"').strip("'")
            mo = re.search(r'\boutline:\s*["\']?([^"\'\s,}]+)', rest)
            if mo:
                outline[button] = mo.group(1)
        elif ln.startswith("        outline:"):
            outline[button] = ln.split(":", 1)[1].strip().strip('"').strip("'")
    top = int(h) - int(bar_h) - kb_height(h, factor)
    is_num_view = numeric and view == "base"
    row_u = NUM_ROW_U if is_num_view else ROW_U
    out = []
    for i, row in enumerate(rows):
        widths = [
            (NUM_WIDTHS[outline[k]] * m["num_key"] if outline.get(k) in NUM_WIDTHS
             else KEY_WIDTHS[outline.get(k, "default")] * m["key"])
            for k in row
        ]
        x = (int(w) / m["px"] - sum(widths)) / 2
        for k, kw in zip(row, widths, strict=True):
            out.append((i, k, (x + kw / 2) * m["px"], top + (i + 0.5) * row_u * m["px"]))
            x += kw
    return out


# ------------------------------------------------------------------ stílus
def build_css(theme_name):
    """A squeekboard stíluslapja a dizájnrendszer színeivel (a méretek a kiosztás egységében)."""
    pal = pth_design.palette("dark" if theme_name == "dark" else "light")
    mix = pth_design.pth_theme.mix
    light = theme_name != "dark"
    fg, bg = pal["fg"], pal["sheet"]
    key = pal["plate"] if light else mix(pal["plate"], fg, 0.08)
    func = mix(bg, fg, 0.10) if light else pal["plate"]
    # A squeekboard a gomb feliratát lenyomva is az alapszínnel írja, csak a háttér válthat: ezért nem a kiemelés színe
    press = mix(key, fg, 0.28)
    return f"""/* pi5-touch-home: osk_layout.py által generálva – kézzel ne szerkeszd. */
@import url("resource://{RESOURCE_PREFIX}/common.css");
sq_view {{
    background-color: {bg};
    background-image: none;
    color: {fg};
    font-family: "{pth_design.FONT}", "Ubuntu", cantarell, sans-serif;
    font-size: 14px;
}}
sq_view sq_button, sq_view.wide sq_button, sq_view.pin sq_button {{
    margin: 1px;
    border: none;
    border-radius: 4px;
    background: {key};
    color: {fg};
    box-shadow: none;
}}
sq_view sq_button.change-view, sq_view sq_button.backspace, sq_view sq_button.tab,
sq_view sq_button.enter, sq_view sq_button.shift,
sq_view sq_button.emoji-btn, sq_view sq_button.arrow, sq_view sq_button.hide-key,
sq_view sq_button.num-back, sq_view sq_button.num-side, sq_view sq_button.num-abc, sq_view sq_button.num-hide,
sq_view sq_button.altline, sq_view sq_button.wide {{
    background: {func};
    font-size: 11.5px;
}}
sq_view sq_button.num-key {{
    font-size: 18px;
}}
sq_view sq_button.num-side {{
    font-size: 18px;
}}
sq_view sq_button.num-abc {{
    font-size: 12.5px;
}}
sq_view sq_button.emoji-key {{
    font-size: 15px;
}}
sq_view sq_button.indent, sq_view sq_button.placeholder, sq_view sq_button.placeholder-2,
sq_view sq_button.num-blank, sq_view sq_button.num-blank-side {{
    background: transparent;
    box-shadow: none;
}}
sq_view sq_button.latched, sq_view sq_button.locked,
sq_view sq_button.tab-active, sq_view sq_button.emoji-active {{
    background: {pal["on"]};
    color: {pal["on_fg"]};
}}
sq_view sq_button#Return, sq_view sq_button.num-enter {{
    background: {pal["on"]};
    color: {pal["on_fg"]};
}}
sq_view sq_button:active, sq_view sq_button.change-view:active, sq_view sq_button.backspace:active,
sq_view sq_button.tab:active, sq_view sq_button.enter:active, sq_view sq_button.shift:active,
sq_view sq_button.emoji-btn:active, sq_view sq_button.arrow:active,
sq_view sq_button.hide-key:active, sq_view sq_button.num-key:active,
sq_view sq_button.num-back:active, sq_view sq_button.num-side:active,
sq_view sq_button.num-abc:active, sq_view sq_button.num-hide:active {{
    background: {press};
    box-shadow: none;
}}
sq_view sq_button#Return:active, sq_view sq_button.num-enter:active,
sq_view sq_button.tab-active:active, sq_view sq_button.emoji-active:active {{
    background: {pal["on_press"]};
}}
sq_view sq_button.indent:active, sq_view sq_button.placeholder:active, sq_view sq_button.placeholder-2:active,
sq_view sq_button.num-blank:active, sq_view sq_button.num-blank-side:active {{
    background: transparent;
}}
"""


# ------------------------------------------------------------------ fájlok
def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write(path, text):
    """Kiírja a fájlt, ha változott (atomikusan). True: változott."""
    if _read(path) == text:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".osk.", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def _load_geometry():
    try:
        geo = json.loads(_read(_geometry_path()) or "")
        return {"w": int(geo["w"]), "h": int(geo["h"]), "factor": float(geo["factor"])}
    except (ValueError, KeyError, TypeError):
        return None


def write_style():
    """A világos és a sötét stíluslap, valamint a saját elrejtés ikon. True: változott."""
    # style.css a tartalék, a GTK-téma nevét viselő fájl elsőbbséget élvez (élő témaváltás);
    # a squeekboard beépített sötét neve kettőspontos (style-Adwaita:dark.css), ezért Linuxon azt is írjuk.
    dark = build_css("dark")
    changed = _write(os.path.join(style_dir(), "style.css"), build_css("light"))
    changed |= _write(os.path.join(style_dir(), "style-Adwaita-dark.css"), dark)
    if os.name != "nt":
        changed |= _write(os.path.join(style_dir(), "style-Adwaita:dark.css"), dark)
    changed |= _write(os.path.join(style_dir(), "icons", HIDE_ICON_NAME), HIDE_ICON_SVG)
    return changed


def generate(w, h, factor, name=None):
    """A kiosztás kiírása. True: változott, a squeekboardnak újra kell töltenie."""
    template = _read(TEMPLATE)
    if template is None:
        raise OSError(f"nincs kiosztás-sablon: {TEMPLATE}")
    text = build_keyboard(template, name or variant(), w, h, factor)
    changed = _write(_geometry_path(), json.dumps({"w": int(w), "h": int(h), "factor": float(factor)}))
    # A squeekboard a „wide” elrendezést és a mező célja szerinti almappát is külön keresi
    for sub in ("", "url", "email", "terminal"):
        for fn in ("hu.yaml", "hu_wide.yaml"):
            changed |= _write(os.path.join(keyboards_dir(), sub, fn), text)
    for kind in ("number", "pin"):
        num_text = build_numeric_keyboard(template, name or variant(), w, h, factor, pin=(kind == "pin"))
        for fn in ("hu.yaml", "hu_wide.yaml"):
            changed |= _write(os.path.join(keyboards_dir(), kind, fn), num_text)
    return changed


def child_env(env):
    """A squeekboard környezete a generált kiosztással és stílussal (ha már elkészültek).

    A stíluslap a programba van fordítva; a GLib G_RESOURCE_OVERLAYS változója a beépített
    fájlok helyett a megadott mappából olvas, így a squeekboardhoz nem kell nyúlni.
    """
    out = dict(env)
    if os.path.isfile(os.path.join(keyboards_dir(), "hu.yaml")):
        out["SQUEEKBOARD_KEYBOARDSDIR"] = keyboards_dir()
    if os.path.isfile(os.path.join(style_dir(), "style.css")):
        out["G_RESOURCE_OVERLAYS"] = f"{RESOURCE_PREFIX}={style_dir()}"
    return out


def switch_variant(name="toggle"):
    """Váltás a két kiosztás között (a futó billentyűzetet a hívó tölti újra). Visszaadja az új változat nevét."""
    if name == "toggle":
        name = VARIANTS[1 - VARIANTS.index(variant())]
    if name not in VARIANTS:
        raise ValueError(name)
    geo = _load_geometry() or {"w": 1280, "h": 720, "factor": 1.0}
    generate(geo["w"], geo["h"], geo["factor"], name=name)
    _write(variant_path(), name + "\n")
    return name


def apply_variant(name, show=False):
    """Váltás élőben. show: a billentyűzet elő is jön, különben csak akkor látszik, ha nyitva volt.
    Visszaadja: (az új változat, fut-e a billentyűzet)."""
    name = switch_variant(name)
    import osk_proxy as pth_osk_proxy
    return name, pth_osk_proxy.send_osk_ctl("reload_show" if show else "reload")


def main(argv):
    want = argv[1] if len(argv) == 2 else "toggle"
    if len(argv) > 2 or want not in (*VARIANTS, "toggle"):
        print("használat: osk_layout.py [wide | center | toggle]", file=sys.stderr)
        return 64
    name, live = apply_variant(want, show=True)
    print(dict(VARIANT_NAMES)[name] + ("" if live else " (a billentyűzet most nem fut)"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
