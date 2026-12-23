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
HEIGHT_SHARE = 1 / 3            # a kijelző ekkora része Normál méretnél
VARIANT_NAMES = (("wide", "Széles"), ("center", "Középső"))
VARIANTS = tuple(k for k, _n in VARIANT_NAMES)
DEFAULT_VARIANT = "wide"

# A kiosztás a squeekboard saját egységében: a panel mindig 4 × 30 egység magas, a szélessége a
# kijelző arányából jön. Így vízszintesen és függőlegesen azonos a nagyítás, a gombok sarka és a
# betűk nem torzulnak, és minden (betű, ikon, hézag) együtt nő a mérettel.
ROWS = 4
ROW_U = 30.0
COLS = 13                       # a legszélesebb sor gombszélességben
CENTER_KEY_U = ROW_U * 17 / 16  # 17 × 16 mm-es gomb a 15,6"-os kijelzőn, Normál méretnél
KEY_WIDTHS = {                  # a gombok szélessége alapgombban mérve
    "default": 1.0, "change-view": 1.5, "change-view-2": 1.5, "placeholder": 1.0,
    "spaceline": 5.0, "spaceline-2": 3.5, "special": 1.0, "special-2": 1.5, "hide-key": 1.0,
    "change-view-3": 2.0, "special-3": 2.0,
}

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
    """A billentyűzet magassága képpontban (a kijelző harmada × felületméret)."""
    return max(120, round(int(screen_h) * HEIGHT_SHARE * float(factor)))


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
    head += [f"    {k}: {{ width: {v * m['key']:.4f}, height: {ROW_U:.0f} }}" for k, v in KEY_WIDTHS.items()]
    text, n = re.subn(r"(?ms)^outlines:.*?(?=^views:)", lambda _m: "\n".join(head) + "\n\n", template, count=1)
    if n != 1:
        raise ValueError("a kiosztás sablonjában nincs outlines / views szakasz")
    return text


def key_centers(template, name, w, h, bar_h, factor=1.0, view="base"):
    """Egy nézet gombjainak középpontja képernyő-képpontban: [(sor, gombnév, x, y)] (próbákhoz)."""
    m = metrics(name, w, h, factor)
    body = re.search(rf"(?ms)^    {re.escape(view)}:\n(.*?)(?=^    \w+:|^\S)", template).group(1)
    rows = [re.sub(r"\\(.)", r"\1", r).split() for r in re.findall(r'^\s+- "(.*)"$', body, flags=re.M)]
    outline, button = {}, None
    for ln in template.partition("\nbuttons:\n")[2].splitlines():
        if ln.startswith("    ") and not ln.startswith("     "):
            button = ln.strip().rstrip(":")
        elif ln.startswith("        outline:"):
            outline[button] = ln.split('"')[1]
    top = int(h) - int(bar_h) - kb_height(h, factor)
    out = []
    for i, row in enumerate(rows):
        widths = [KEY_WIDTHS[outline.get(k, "default")] * m["key"] for k in row]
        x = (int(w) / m["px"] - sum(widths)) / 2
        for k, kw in zip(row, widths, strict=True):
            out.append((i, k, (x + kw / 2) * m["px"], top + (i + 0.5) * ROW_U * m["px"]))
            x += kw
    return out


# ------------------------------------------------------------------ stílus
def build_css(theme_name, accent=None):
    """A squeekboard stíluslapja a dizájnrendszer színeivel (a méretek a kiosztás egységében)."""
    pal = pth_design.palette("dark" if theme_name == "dark" else "light", accent)
    mix = pth_design.pth_theme.mix
    light = theme_name != "dark"
    fg = pal["fg"]
    bg = mix(pal["wb_bg"], fg, 0.07) if light else pal["wb_bg"]
    key = "#ffffff" if light else mix(pal["plate"], fg, 0.08)
    func = mix(bg, fg, 0.10) if light else pal["plate"]
    shade = "0 1px 0 0 rgba(13, 19, 26, 0.12)" if light else "none"
    # A squeekboard a gomb feliratát lenyomva is az alapszínnel írja, csak a háttér válthat:
    # ezért világosban a kiemelőszín világosabb árnyalata kell, amin a sötét betű olvasható
    press = mix(key, pal["accent_mark"], 0.50) if light else pal["accent_mark"]
    enter_press = mix(pal["accent"], "#000000", 0.45)
    return f"""/* pi5-touch-home: osk_layout.py által generálva – kézzel ne szerkeszd. */
@import url("resource://{RESOURCE_PREFIX}/common.css");
sq_view {{
    background-color: {bg};
    background-image: none;
    box-shadow: inset 0 1px 0 0 {pal["wb_border"]};
    color: {fg};
    font-family: "{pth_design.FONT}", "Ubuntu", cantarell, sans-serif;
    font-size: 14px;
}}
sq_view sq_button, sq_view.wide sq_button {{
    margin: 1px;
    border: none;
    border-radius: 4px;
    background: {key};
    color: {fg};
    box-shadow: {shade};
}}
sq_view sq_button.change-view, sq_view sq_button.change-view-2, sq_view sq_button.change-view-3,
sq_view sq_button.special, sq_view sq_button.special-2, sq_view sq_button.special-3,
sq_view sq_button.hide-key, sq_view sq_button.altline, sq_view sq_button.wide {{
    background: {func};
    font-size: 11.5px;
}}
sq_view sq_button.placeholder, sq_view sq_button.placeholder-2 {{
    background: transparent;
    box-shadow: none;
}}
sq_view sq_button.latched, sq_view sq_button.locked {{
    background: {pal["wb_active_fg"]};
    color: {pal["wb_active_bg"]};
}}
sq_view sq_button#Return {{
    background: {pal["accent"]};
    color: {pal["accent_fg"]};
}}
sq_view sq_button:active, sq_view sq_button.change-view:active, sq_view sq_button.change-view-2:active,
sq_view sq_button.change-view-3:active, sq_view sq_button.special:active, sq_view sq_button.special-2:active,
sq_view sq_button.special-3:active, sq_view sq_button.hide-key:active {{
    background: {press};
    box-shadow: none;
}}
sq_view sq_button#Return:active {{
    background: {enter_press};
}}
sq_view sq_button.placeholder:active, sq_view sq_button.placeholder-2:active {{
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


def write_style(accent=None):
    """A világos és a sötét stíluslap a választott kiemelőszínnel. True: változott."""
    # style.css a tartalék, a GTK-téma nevét viselő fájl elsőbbséget élvez (élő témaváltás)
    changed = _write(os.path.join(style_dir(), "style.css"), build_css("light", accent))
    return _write(os.path.join(style_dir(), "style-Adwaita-dark.css"), build_css("dark", accent)) or changed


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
