#!/usr/bin/env python3
"""Pi5 Touch Home – kijelző felbontás és közös felületméret (UI_SCALE).

Minden fizikailag ugyanakkora marad, mint Full HD-ban:
    UI_SCALE = kimenet szélessége / 1920 × felhasználói méret ("scale_factor", alap 1,0)

Ebből készül (a felhasználó saját mappáiba):
  - labwc:   ~/.config/pi5-touch-home/labwc/   (rc.xml betűméret, themerc-override gombok)
  - waybar:  ~/.config/pi5-touch-home/waybar/  (magasság, ikon, betű, térközök)
  - Chromium: ~/.chromium-browser.init (--force-device-scale-factor = 1,25 × UI_SCALE;
              a snap indítója minden indításnál beolvassa, csak panel módban)
  - GTK appok: text-scaling-factor, cursor-size (gsettings); asztali (GNOME) módban
              a saját (alap) értékük
  - squeekboard: magasság-szorzó × felhasználói méret
  - kurzor:  XCURSOR_SIZE a ~/.config/pi5-touch-home/display.env-ben

Parancsok:
  display.py prepare        start-session, a labwc előtt: fájlok a megjegyzett módhoz
  display.py apply          labwc autostart, a launcher előtt: mód beállítása wlr-randr-ral
  display.py modes          támogatott módok JSON-ban (a launchernek)
  display.py set WxH        váltás futás közben, 15 mp-es próbával (őr: magától visszaáll)
  display.py keep           a próba megtartása (a launcher "Megtartom" gombja)
  display.py revert         azonnali visszaállítás
  display.py desktop        GNOME előtt: GTK szövegnagyítás / kurzor az alapértékre
  display.py desktop-end    GNOME után: az ott beállított alapérték megjegyzése
"""
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

try:
    import design as pth_design
    import settings as pth_settings
except ImportError:  # pragma: no cover - izolált tesztkörnyezet
    pth_design = None
    pth_settings = None
try:
    import system_theme as pth_system_theme
except ImportError:  # pragma: no cover - izolált tesztkörnyezet
    pth_system_theme = None
try:
    import event_log as pth_event_log
except ImportError:  # pragma: no cover - izolált tesztkörnyezet
    pth_event_log = None

BASE_W = 1920
DEFAULT_MODE = "1280x720"
CHOICES = [(1920, 1080), (1280, 720)]
CHROME_BASE = 1.25
SQUEEK_BASE = 0.62
CURSOR_BASE = 24
TRIAL_SECONDS = 15

HOME = os.path.expanduser("~")
CFG_DIR = os.path.join(HOME, ".config/pi5-touch-home")
STATE = os.path.join(CFG_DIR, "display.json")
ENV_FILE = os.path.join(CFG_DIR, "display.env")
TRIAL = os.path.join(HOME, ".cache/pi5-touch-home/display-trial.json")
LOG = os.path.join(HOME, ".cache/pi5-touch-home/display.log")
CHROME_INIT = os.path.join(HOME, ".chromium-browser.init")
TPL = os.environ.get("PTH_TPL", "/opt/pi5-touch-home")
WLR_RANDR = os.environ.get("PTH_WLR_RANDR", "wlr-randr")


LOG_MAX_BYTES = 1024 * 1024


# ---------------- segédek ----------------
def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        try:
            if os.path.getsize(LOG) >= LOG_MAX_BYTES:
                os.replace(LOG, LOG + ".1")
        except OSError:
            pass
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%F %T ") + msg + "\n")
    except OSError:
        pass


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _atomic_write(path, text, mode=None):
    """Egyedi tmp fájl + fsync + os.replace: párhuzamos mentés vagy áramszünet sem
    hagy félkész/összekevert fájlt. A jogosultság a meglévő fájlé (új fájlnál 0644)."""
    if mode is None:
        try:
            mode = os.stat(path).st_mode & 0o7777
        except OSError:
            mode = 0o644
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    _atomic_write(path, text, mode)
    return True


def run(cmd, timeout=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                           env=dict(os.environ, LC_ALL="C", LANG="C"))
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def state():
    s = load(STATE, {})
    s.setdefault("mode", DEFAULT_MODE)
    s.setdefault("scale_factor", 1.0)
    return s


def parse_mode(m):
    try:
        w, h = (int(v) for v in str(m).split("x"))
        return w, h
    except ValueError:
        return 1280, 720


def ui_scale(width, factor):
    return round(width / BASE_W * float(factor), 4)


# ---------------- wlr-randr ----------------
def outputs():
    """wlr-randr --json, vagy [] (nincs Wayland / nincs wlr-randr)."""
    if not os.environ.get("WAYLAND_DISPLAY"):
        return []
    rc, out, _ = run([WLR_RANDR, "--json"])
    if rc != 0:
        return []
    try:
        return [o for o in json.loads(out) if o.get("enabled")]
    except ValueError:
        return []


def current(outs=None):
    """(kimenet neve, szélesség, magasság, frissítés) vagy None."""
    for o in outs if outs is not None else outputs():
        for m in o.get("modes", []):
            if m.get("current"):
                return o["name"], m["width"], m["height"], m.get("refresh", 0)
    return None


def supported(outs=None):
    """A kínált módok közül, amit a kijelző tud, ~60 Hz-cel: [{w,h,refresh}]."""
    if os.environ.get("PTH_TEST_MODES"):
        return [{"w": w, "h": h, "refresh": 60.0} for w, h in CHOICES]
    outs = outs if outs is not None else outputs()
    if not outs:
        return []
    res = []
    for w, h in CHOICES:
        best = None
        for m in outs[0].get("modes", []):
            r = m.get("refresh", 0)
            if m.get("width") == w and m.get("height") == h and 59.0 <= r <= 61.0:
                if best is None or abs(r - 60) < abs(best - 60):
                    best = r
        if best is not None:
            res.append({"w": w, "h": h, "refresh": best})
    return res


def set_mode(w, h, outs=None, cur=None):
    outs = outs if outs is not None else outputs()
    cur = cur if cur is not None else current(outs)
    if not cur:
        return False
    if (cur[1], cur[2]) == (w, h):
        return True
    for m in supported(outs):
        if (m["w"], m["h"]) == (w, h):
            mode = (["--custom-mode", f"{w}x{h}"] if os.environ.get("PTH_TEST_MODES")
                    else ["--mode", f"{w}x{h}@{m['refresh']:.6f}Hz"])
            rc, _, err = run([WLR_RANDR, "--output", cur[0], *mode])
            if rc != 0:
                log(f"wlr-randr hiba: {err.strip()}")
            return rc == 0
    log(f"{w}x{h} nem támogatott")
    return False


# ---------------- fájlok generálása ----------------
def px(v, s):
    return max(1, round(v * s)) if v > 0 else v


def scale_px(text, s):
    """Minden "Npx" érték × s (CSS)."""
    return re.sub(r"(\d+(?:\.\d+)?)px", lambda m: f"{px(float(m.group(1)), s)}px", text)


def gsettings(schema, key, value):
    run(["gsettings", "set", schema, key, str(value)], 5)


def gsettings_get(schema, key):
    rc, out, _ = run(["gsettings", "get", schema, key], 5)
    return out.strip() if rc == 0 else None


# Az ablakfejléc (labwc) méretei FullHD-képpontban (= dp × 1,5); a pontos értékeket a
# design.wm_metrics() adja, ez csak tartalék, ha a design modul nem tölthető be.
TITLEBAR_BTN_W = 72
TITLEBAR_BTN_H = 66
TITLEBAR_PAD_H = 0
MIN_BTN_H = 44


def titlebar_height(s):
    """A labwc fejléc teljes magassága px-ben az aktuális UI_SCALE mellett."""
    if pth_design is not None:
        return pth_design.wm_metrics(s)["bar"]
    btn_h = max(MIN_BTN_H, px(TITLEBAR_BTN_H, s))
    pad_h = px(TITLEBAR_PAD_H, s)
    return btn_h + 2 * pad_h


def portrait_geometry(w, h, dock_h, bar_h=54):
    """9:16-os álló ablakméretek (pw, client_h, px_x) a dokk és a felső sáv figyelembevételével."""
    usable_h = max(200, int(h) - int(dock_h))
    client_h = max(200, usable_h - max(0, int(bar_h)))
    pw = max(240, min(int(w), round(usable_h * 9 / 16)))
    px_x = max(0, (int(w) - pw) // 2)
    return pw, client_h, px_x


def android_keybinds_xml(w, h, dock_h, bar_h=54, border_px=1, settings_path=None):
    """labwc billentyűparancsok a Waydroid ablak(ok) fekvő/álló/teljes képernyő váltásához."""
    pw, client_h, px_x = portrait_geometry(w, h, dock_h, bar_h=bar_h)
    ww = max(240, int(w))
    ch_nudge = max(200, int(client_h) - 4)
    bh = max(0, int(bar_h))
    fixed = _android_fixed_window(settings_path=settings_path)
    if fixed:
        fixed_y = bh
        fixed_ch = max(200, int(h) - int(dock_h) - bh)
        fixed_dec = "none"
        fs_act = "If"
    else:
        fixed_y = 0
        fixed_ch = max(200, int(h) - int(dock_h) - bh - max(0, int(border_px or 0)))
        fixed_dec = "full"
        fs_act = "ForEach"
    fw, fh = max(240, int(w)), max(200, int(h))
    fh_nudge = max(200, fh - 4)
    return (
        '    <keybind key="W-A-f" overrideInhibition="yes">\n'
        f'      <action name="{fs_act}">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then>\n'
        '          <action name="UnMaximize" />\n'
        '          <action name="MoveTo" x="0" y="0" />\n'
        f'          <action name="ResizeTo" width="{fw}" height="{fh_nudge}" />\n'
        '        </then>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-A-0" overrideInhibition="yes">\n'
        f'      <action name="{fs_act}">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then>\n'
        '          <action name="SetDecorations" decorations="none" />\n'
        '          <action name="UnMaximize" />\n'
        '          <action name="MoveTo" x="0" y="0" />\n'
        f'          <action name="ResizeTo" width="{fw}" height="{fh}" />\n'
        '        </then>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-A-d" overrideInhibition="yes">\n'
        '      <action name="ForEach">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then>\n'
        '          <action name="UnMaximize" />\n'
        '          <action name="MoveTo" x="0" y="0" />\n'
        f'          <action name="ResizeTo" width="{ww}" height="{ch_nudge}" />\n'
        '        </then>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-A-l" overrideInhibition="yes">\n'
        '      <action name="ForEach">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then><action name="Maximize" /></then>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-A-r" overrideInhibition="yes">\n'
        '      <action name="ForEach">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then>\n'
        '          <action name="UnMaximize" />\n'
        f'          <action name="ResizeTo" width="{ww}" height="{ch_nudge}" />\n'
        '          <action name="Maximize" />\n'
        '        </then>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-A-q" overrideInhibition="yes">\n'
        '      <action name="ForEach">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then>\n'
        '          <action name="UnMaximize" />\n'
        f'          <action name="ResizeTo" width="{pw}" height="{ch_nudge}" />\n'
        f'          <action name="MoveTo" x="{px_x}" y="0" />\n'
        '        </then>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-A-p" overrideInhibition="yes">\n'
        '      <action name="ForEach">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then>\n'
        '          <action name="UnMaximize" />\n'
        f'          <action name="ResizeTo" width="{pw}" height="{client_h}" />\n'
        f'          <action name="MoveTo" x="{px_x}" y="0" />\n'
        '        </then>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-A-x" overrideInhibition="yes">\n'
        '      <action name="ForEach">\n'
        '        <query identifier="waydroid*" />\n'
        '        <then>\n'
        f'          <action name="SetDecorations" decorations="{fixed_dec}" />\n'
        '          <action name="UnMaximize" />\n'
        f'          <action name="MoveTo" x="0" y="{fixed_y}" />\n'
        f'          <action name="ResizeTo" width="{ww}" height="{fixed_ch}" />\n'
        '        </then>\n'
        '      </action>\n'
        '    </keybind>'
    )


def osk_keybinds_xml(s, w, h, dock_h, bar_h, factor=1.0):
    """labwc billentyűparancsok normál Linux/Chromium ablak átméretezéséhez az OSK fölé (W-C-A-k / j)."""
    border = pth_design.wm_metrics(s)["border"] if pth_design is not None else 1
    usable_h = max(200, int(h) - int(dock_h))
    kb_h = round(int(h) * 0.50 * max(0.8, min(1.3, float(factor))))
    osk_client_h = max(120, usable_h - kb_h - max(0, int(bar_h)) - 2 * border)
    ww = max(240, int(w))
    return (
        '    <keybind key="W-C-A-k" overrideInhibition="yes">\n'
        '      <action name="If">\n'
        '        <query identifier="io.pi5touchhome.Launcher" />\n'
        '        <query identifier="waydroid*" />\n'
        '        <else>\n'
        '          <action name="UnMaximize" />\n'
        '          <action name="MoveTo" x="0" y="0" />\n'
        f'          <action name="ResizeTo" width="{ww}" height="{osk_client_h}" />\n'
        '        </else>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-C-A-j" overrideInhibition="yes">\n'
        '      <action name="If">\n'
        '        <query identifier="io.pi5touchhome.Launcher" />\n'
        '        <query identifier="waydroid*" />\n'
        '        <else><action name="Maximize" /></else>\n'
        '      </action>\n'
        '    </keybind>'
    )


def split_keybinds_xml(s, w, h, dock_h, bar_h):
    """Az osztó (splitter.py) rejtett elhelyezési billentyűi; üres, ha a modul nem tölthető be."""
    try:
        import splitter as pth_splitter
    except Exception:
        return ""
    border = pth_design.wm_metrics(s)["border"] if pth_design is not None else 1
    div_w = pth_design.dp(pth_splitter.DIV_DP, s) if pth_design is not None else 24
    kb = pth_splitter.keybinds_xml(w, h, dock_h, bar_h, border, div_w)
    nudge = pth_splitter.nudge_keybinds_xml(w, h, dock_h, bar_h, border, div_w) if hasattr(pth_splitter, "nudge_keybinds_xml") else ""
    return (kb + "\n" + nudge) if nudge else kb


def _android_fixed_window(settings_path=None):
    """Igaz, ha a fix, mindig teljes méretű Android-ablak mód be van kapcsolva."""
    if settings_path is None:
        settings_path = pth_settings.settings_path() if pth_settings is not None else os.environ.get("PTH_SETTINGS") or os.path.join(CFG_DIR, "settings.json")
    try:
        with open(os.path.expanduser(settings_path), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return bool((data.get("android") or {}).get("fixed_window", True))
    except (OSError, ValueError):
        pass
    return True


def android_window_rules_xml(w=None, h=None, dock_h=None, bar_h=54, border_px=1, settings_path=None):
    """labwc <windowRule> blokk a Waydroid ablak(ok)hoz."""
    if _android_fixed_window(settings_path=settings_path):
        ww = max(240, int(w or 1280))
        hh = max(200, int(h or 720))
        dh = max(1, int(dock_h or 56))
        bh = max(1, int(bar_h or 44))
        # Fix módban a 3 gombos saját Android-fejléc (android_header.py) 0..(bh-1)-en áll,
        # a dekoráció nélküli Waydroid ablak pedig bh..(hh-dh-1)-et tölti ki hézag nélkül.
        ch = max(200, hh - dh - bh)
        return (
            '    <windowRule identifier="waydroid*" serverDecoration="no" fixedPosition="yes">\n'
            '      <action name="UnMaximize" />\n'
            f'      <action name="MoveTo" x="0" y="{bh}" />\n'
            f'      <action name="ResizeTo" width="{ww}" height="{ch}" />\n'
            '    </windowRule>'
        )
    return '    <windowRule identifier="waydroid*" serverDecoration="yes" />'


def _active_dims(st, cur=None):
    if cur:
        return int(cur[1]), int(cur[2])
    t = load(TRIAL, None)
    if isinstance(t, dict) and t.get("new"):
        return parse_mode(t["new"])
    return parse_mode(st["mode"])


def resolved_appearance(cfg=None, now=None):
    """Feloldja az aktuális (theme_name, accent, nav_align) hármast a közös témaforrásból."""
    if cfg is None:
        cfg = pth_settings.load() if pth_settings is not None else {}
    demo_t = os.environ.get("PTH_DEMO_THEME")
    if pth_design is not None:
        tname = pth_design.resolve_current_theme(cfg, now=now, demo=demo_t)
    elif demo_t in ("light", "dark"):
        tname = demo_t
    else:
        mode = ((cfg.get("display") or {}) if isinstance(cfg, dict) else {}).get("theme")
        tname = mode if mode in ("light", "dark") else "light"
    disp = (cfg.get("display") or {}) if isinstance(cfg, dict) else {}
    accent = os.environ.get("PTH_ACCENT") or disp.get("accent")
    demo_align = os.environ.get("PTH_DEMO_NAV_ALIGN")
    align = (demo_align if demo_align in ("left", "center", "right")
             else (pth_design.nav_align_mode(cfg) if pth_design is not None else "left"))
    return tname, accent, align


def _waybar_theme_and_accent(cfg=None, now=None):
    """Visszafelé kompatibilis név a közös téma-/szín-/elrendezés-feloldásra."""
    return resolved_appearance(cfg=cfg, now=now)


def _icon_source_dir():
    tpl_icons = os.path.join(TPL, "icons")
    if os.path.isdir(tpl_icons):
        return tpl_icons
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")


def sync_waybar_style(s, theme_name=None, accent=None, nav_align=None):
    """Legenerálja a téma-, szín- és elrendezéskövető waybar config.jsonc / style.css / SVG fájlokat.

    Visszaadja, hogy változott-e bármelyik fájl.
    """
    if pth_design is None:
        return False
    def_t, def_acc, def_align = _waybar_theme_and_accent()
    if theme_name not in ("light", "dark"):
        theme_name = def_t
    if accent is None:
        accent = def_acc
    if nav_align not in ("left", "center", "right"):
        nav_align = def_align
    dst = os.path.join(CFG_DIR, "waybar")
    icons_dst = os.path.join(dst, "icons")
    os.makedirs(icons_dst, exist_ok=True)
    src_icons = _icon_source_dir()
    icon_px = max(1, int(pth_design.SIZE["wb_icon"] * pth_design.dp_factor(s) + 0.5))
    changed = False
    app_dir = os.environ.get("PTH_APP_DIR", "/opt/pi5-touch-home")
    conf = json.dumps(pth_design.build_waybar_config(s, nav_align=nav_align, app_dir=app_dir),
                      ensure_ascii=False, indent=2) + "\n"
    changed |= write(os.path.join(dst, "config.jsonc"), conf)
    for out_name, svg_name, color in pth_design.waybar_icon_specs(theme_name, accent):
        src_p = os.path.join(src_icons, f"{svg_name}.svg")
        try:
            svg_src = _read_text(src_p)
            rendered = pth_design.icon_svg(svg_src, color, icon_px)
            changed |= write(os.path.join(icons_dst, out_name), rendered)
        except (OSError, ValueError):
            pass
    css = pth_design.build_waybar_css(s, theme_name, accent, icon_dir=icons_dst, nav_align=nav_align)
    changed |= write(os.path.join(dst, "style.css"), css)
    return changed


def _data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share")


def labwc_theme_dir():
    """A saját labwc téma mappája (themerc + gombképek); az rc.xml <theme><name> erre mutat."""
    name = pth_design.WM_THEME_NAME if pth_design is not None else "pi5-touch-home"
    return os.path.join(_data_home(), "themes", name, "labwc")


def sync_labwc_style(s, theme_name=None, accent=None):
    """Legenerálja a dizájnrendszert követő labwc témát: themerc-override (méretek, színek)
    a konfigurációs mappába, themerc + saját vonalas gombképek a témamappába.

    Visszaadja, hogy változott-e bármelyik fájl (akkor labwc --reconfigure kell)."""
    if pth_design is None:
        return False
    def_t, def_acc, _align = _waybar_theme_and_accent()
    if theme_name not in ("light", "dark"):
        theme_name = def_t
    if accent is None:
        accent = def_acc
    themerc = pth_design.build_labwc_themerc(s, theme_name, accent)
    changed = write(os.path.join(CFG_DIR, "labwc", "themerc-override"), themerc)
    tdir = labwc_theme_dir()
    os.makedirs(tdir, exist_ok=True)
    changed |= write(os.path.join(tdir, "themerc"), themerc)
    src_icons = _icon_source_dir()
    sources = {}
    for _name, icon in pth_design.WM_BUTTONS:
        if icon in sources:
            continue
        try:
            sources[icon] = _read_text(os.path.join(src_icons, f"{icon}.svg"))
        except OSError as e:
            log(f"labwc gombikon hiányzik: {e}")
            return changed
    try:
        files = pth_design.wm_button_files(sources, s, theme_name, accent)
    except ValueError as e:
        log(f"labwc gombikon: {e}")
        return changed
    for fname, svg in files.items():
        changed |= write(os.path.join(tdir, fname), svg)
    return changed


def _no_reload():
    return bool(os.environ.get("PTH_TEST") and os.environ.get("PTH_TEST_NO_WB_RELOAD"))


def is_own_waybar_cmdline(args):
    """Igaz, ha a waybar parancssor a Pi5 Touch Home konfigjával és CSS-ével indul."""
    if not args:
        return False
    if os.path.basename(str(args[0] or "")) != "waybar":
        return False
    has_cfg = False
    has_css = False
    for i, a in enumerate(args):
        s = str(a)
        if s in ("-c", "--config") and i + 1 < len(args):
            if str(args[i + 1]).endswith("/pi5-touch-home/waybar/config.jsonc"):
                has_cfg = True
        elif s.startswith(("--config=", "-c=")) and s.endswith("/pi5-touch-home/waybar/config.jsonc"):
            has_cfg = True
        elif s in ("-s", "--style") and i + 1 < len(args):
            if str(args[i + 1]).endswith("/pi5-touch-home/waybar/style.css"):
                has_css = True
        elif s.startswith(("--style=", "-s=")) and s.endswith("/pi5-touch-home/waybar/style.css"):
            has_css = True
    return has_cfg and has_css


def find_waybar_processes(uid=None, proc_dir="/proc"):
    """Visszaadja az adott felhasználó futó waybar folyamatait: [(pid, is_own, args), ...]."""
    if uid is None and hasattr(os, "getuid"):
        uid = os.getuid()
    out = []
    try:
        entries = os.listdir(proc_dir)
    except OSError:
        return out
    for ent in entries:
        if not ent.isdigit():
            continue
        pdir = os.path.join(proc_dir, ent)
        try:
            if uid is not None and os.stat(pdir).st_uid != uid:
                continue
            with open(os.path.join(pdir, "cmdline"), "rb") as f:
                raw = f.read()
        except OSError:
            continue
        if not raw:
            continue
        args = [p.decode("utf-8", "replace") for p in raw.split(b"\x00") if p]
        if not args or os.path.basename(args[0]) != "waybar":
            continue
        out.append((int(ent), is_own_waybar_cmdline(args), args))
    out.sort(key=lambda x: x[0])
    return out


def stop_foreign_waybars(uid=None, proc_dir="/proc", kill_fn=None):
    """Leállítja az esetleges konfig nélküli vagy idegen waybar folyamatokat."""
    if kill_fn is None:
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_TEST_NO_WB_RELOAD"):
            return []
        kill_fn = os.kill
    stopped = []
    for pid, is_own, _args in find_waybar_processes(uid=uid, proc_dir=proc_dir):
        if is_own:
            continue
        try:
            kill_fn(pid, signal.SIGTERM)
            stopped.append(pid)
        except OSError:
            pass
    return stopped


def reload_waybar(uid=None, proc_dir="/proc", kill_fn=None):
    """Leállítja az idegen waybar folyamatokat, és újratölti a sajátunkat (SIGUSR2)."""
    if kill_fn is None and os.environ.get("PTH_TEST") and os.environ.get("PTH_TEST_NO_WB_RELOAD"):
        return
    stopped = stop_foreign_waybars(uid=uid, proc_dir=proc_dir, kill_fn=kill_fn)
    sig_fn = kill_fn or os.kill
    usr2 = getattr(signal, "SIGUSR2", 12)
    reloaded = []
    for pid, is_own, _args in find_waybar_processes(uid=uid, proc_dir=proc_dir):
        if not is_own:
            continue
        try:
            sig_fn(pid, usr2)
            reloaded.append(pid)
        except OSError:
            pass
    if pth_event_log is not None and kill_fn is None and not os.environ.get("PTH_TEST"):
        pth_event_log.log_event("ui", "waybar_reload", "display", pids=reloaded, stopped=len(stopped))


def sync_waybar_theme(theme_name, accent=None, nav_align=None, reload_bar=True):
    """Téma-, szín- vagy elrendezésváltáskor frissíti a waybar konfigot/CSS-t és újratölti a sávot."""
    st = state()
    cur = current()
    w, _h = _active_dims(st, cur=cur)
    s = ui_scale(w, st["scale_factor"])
    changed = False
    if sync_waybar_style(s, theme_name=theme_name, accent=accent, nav_align=nav_align):
        if reload_bar:
            reload_waybar()
        changed = True
    # Ugyanaz a téma és kiemelőszín az ablakfejlécen (labwc); csak változáskor tölt újra
    if sync_labwc_style(s, theme_name=theme_name, accent=accent):
        if reload_bar and not _no_reload():
            reconfigure_labwc()
        changed = True
    return changed


def generate(s, factor, width=None, height=None):
    """Minden méretfüggő beállítás a megadott UI_SCALE-hez. Visszaadja, hogy a
    labwc beállításai változtak-e (akkor labwc --reconfigure kell)."""
    st = state()
    changed = False

    if width is None or height is None:
        w, h = _active_dims(st)
    else:
        w, h = int(width), int(height)

    # waybar előbb, hogy az Android szabályok a pontos dokk-magassággal számoljanak
    base_dock = pth_design.SIZE["wb_height"] if pth_design is not None else 84
    dock_h = (pth_design.dp(base_dock, s)
              if pth_design is not None else max(1, round(base_dock * s)))
    src, dst = os.path.join(TPL, "waybar"), os.path.join(CFG_DIR, "waybar")
    try:
        if pth_design is not None:
            tname, accent, align = _waybar_theme_and_accent()
            sync_waybar_style(s, theme_name=tname, accent=accent, nav_align=align)
            try:
                wb = json.loads(_read_text(os.path.join(dst, "config.jsonc")))
                if isinstance(wb.get("height"), int) and wb["height"] > 0:
                    dock_h = wb["height"]
            except (OSError, ValueError):
                pass
        else:
            conf = _read_text(os.path.join(src, "config.jsonc"))
            app_dir = os.environ.get("PTH_APP_DIR")
            if app_dir:
                for mod in ("nav.py", "waybar_nav.py"):
                    conf = conf.replace(f"/opt/pi5-touch-home/{mod}", os.path.join(app_dir, mod))
            conf = re.sub(r'("(?:height|icon-size)":\s*)(\d+)',
                          lambda m: f"{m.group(1)}{px(int(m.group(2)), s)}", conf)
            write(os.path.join(dst, "config.jsonc"), conf)
            write(os.path.join(dst, "style.css"),
                  scale_px(_read_text(os.path.join(src, "style.css")), s))
            try:
                wb = json.loads(conf)
                if isinstance(wb.get("height"), int) and wb["height"] > 0:
                    dock_h = wb["height"]
            except ValueError:
                pass
    except OSError as e:
        log(f"waybar sablon: {e}")

    # labwc: a /opt/pi5-touch-home/labwc sablonból
    src, dst = os.path.join(TPL, "labwc"), os.path.join(CFG_DIR, "labwc")
    try:
        if pth_design is not None:
            # A dizájnrendszer témája (méretek + színek); a gombképek a témamappába kerülnek
            tname, accent, _align = _waybar_theme_and_accent()
            changed |= sync_labwc_style(s, theme_name=tname, accent=accent)
            theme = pth_design.build_labwc_themerc(s, tname, accent)
        else:
            theme = _read_text(os.path.join(src, "themerc-override"))

            def _scale_theme(m):
                key, val = m.group(1), px(int(m.group(2)), s)
                if key in ("window.button.height", "window.button.width"):
                    val = max(MIN_BTN_H, val)
                return f"{key}: {val}"
            theme = re.sub(r"^(window\.button\.(?:width|height|spacing)|window\.titlebar\.padding"
                           r"\.(?:height|width)):\s*(\d+)",
                           _scale_theme, theme, flags=re.M)
        bar_h = titlebar_height(s)
        m_bh = re.search(r"^window\.button\.height:\s*(\d+)", theme, flags=re.M)
        m_ph = re.search(r"^window\.titlebar\.padding\.height:\s*(\d+)", theme, flags=re.M)
        if m_bh and m_ph:
            bar_h = int(m_bh.group(1)) + 2 * int(m_ph.group(1))

        rc_xml = _read_text(os.path.join(src, "rc.xml"))
        rc_xml = re.sub(r"<size>(\d+)</size>", lambda m: f"<size>{px(int(m.group(1)), s)}</size>",
                        rc_xml)
        rc_xml = re.sub(r"<(cornerRange|minimumArea|cornerRadius)>(\d+)</\1>",
                        lambda m: (f"<{m.group(1)}>{px(int(m.group(2)), s)}</{m.group(1)}>"
                                   if int(m.group(2)) > 0 else m.group(0)),
                        rc_xml)
        rc_xml = re.sub(r'<range inner="(\d+)" outer="(\d+)" />',
                        lambda m: f'<range inner="{px(int(m.group(1)), s)}" outer="{px(int(m.group(2)), s)}" />',
                        rc_xml)
        border_px = pth_design.wm_metrics(s)["border"] if pth_design is not None else 1
        android_kb = android_keybinds_xml(w, h, dock_h, bar_h=bar_h, border_px=border_px)
        split_kb = split_keybinds_xml(s, w, h, dock_h, bar_h)
        if split_kb:
            android_kb = android_kb + "\n" + split_kb
        osk_kb = osk_keybinds_xml(s, w, h, dock_h, bar_h, factor=factor)
        if osk_kb:
            android_kb = android_kb + "\n" + osk_kb
        if "<!--ANDROID-KEYBINDS-->" in rc_xml:
            rc_xml = rc_xml.replace("<!--ANDROID-KEYBINDS-->", android_kb)
        android_rules = android_window_rules_xml(w, h, dock_h, bar_h=bar_h, border_px=border_px)
        if "<!--ANDROID-WINDOW-RULES-->" in rc_xml:
            rc_xml = rc_xml.replace("<!--ANDROID-WINDOW-RULES-->", android_rules)
        elif android_rules:
            rc_xml = rc_xml.replace("</windowRules>", android_rules + "\n  </windowRules>")
        changed |= write(os.path.join(dst, "rc.xml"), rc_xml)
        changed |= write(os.path.join(dst, "autostart"),
                         _read_text(os.path.join(src, "autostart")))
        menu_src = os.path.join(src, "menu.xml")
        if os.path.isfile(menu_src):
            changed |= write(os.path.join(dst, "menu.xml"), _read_text(menu_src))
        env_src = os.path.join(src, "environment")
        if os.path.isfile(env_src):
            changed |= write(os.path.join(dst, "environment"), _read_text(env_src))
        changed |= write(os.path.join(dst, "themerc-override"), theme)
    except OSError as e:
        log(f"labwc sablon: {e}")

    # Chromium: a snap indítója minden indításnál beolvassa.
    write(CHROME_INIT,
          "# pi5-touch-home display.py által generálva – kézzel ne szerkeszd.\n"
          "case \"$XDG_CURRENT_DESKTOP\" in *labwc*)\n"
          f"  CHROMIUM_FLAGS=\"$CHROMIUM_FLAGS --force-device-scale-factor={CHROME_BASE * s:.4f}\" ;;\n"
          "esac\n")

    # GTK appok a panel módban: alap szövegnagyítás × s, kurzor × s
    base_txt = float(st.get("text_base") or 0) or None
    if base_txt is None:
        try:
            base_txt = float(gsettings_get("org.gnome.desktop.interface",
                                           "text-scaling-factor") or 1.25)
        except ValueError:
            base_txt = 1.25
        st["text_base"] = base_txt
    want = [("org.gnome.desktop.interface", "text-scaling-factor", f"{base_txt * s:.3f}"),
            ("org.gnome.desktop.interface", "cursor-size", str(px(CURSOR_BASE, s))),
            ("sm.puri.Squeekboard", "scale-in-horizontal-screen-orientation",
             f"{max(0.5, min(2.0, SQUEEK_BASE * float(factor))):.3f}")]
    if st.get("gs") != [list(w) for w in want] or st.get("gs_dirty"):
        for schema, key, value in want:
            gsettings(schema, key, value)
        st["gs"] = [list(w) for w in want]
        st["gs_dirty"] = False

    write(ENV_FILE, f"XCURSOR_SIZE={px(CURSOR_BASE, s)}\nPTH_UI_SCALE={s}\n")
    st["scale"] = s
    save(STATE, st)
    return changed


def reconfigure_labwc():
    pid = os.environ.get("LABWC_PID")
    if not pid and os.environ.get("WAYLAND_DISPLAY"):
        rc, out, _ = run(["pgrep", "-u", str(os.getuid()), "-x", "labwc"], 2)
        if rc == 0 and out.strip():
            pid = out.strip().splitlines()[0]
    if pid:
        try:
            r = subprocess.run(["labwc", "--reconfigure"], capture_output=True, text=True, timeout=5,
                               env=dict(os.environ, LC_ALL="C", LANG="C", LABWC_PID=pid))
            return r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    return False


def sync_android_density(async_if_stopped=False):
    """Újraszámolja az Android sűrűséget (prop + élő wm density, ha fut)."""
    if os.environ.get("PTH_TEST"):
        return
    root_helper = "/opt/pi5-touch-home/pi5-touch-home-root"
    if not os.path.isfile(root_helper):
        return
    try:
        import android as pth_android
        if not pth_android.is_installed():
            return
    except Exception:
        return
    cmd = ["sudo", "-n", root_helper, "android-tune"]
    if async_if_stopped:
        try:
            if pth_settings is not None:
                pth_settings.spawn_detached(cmd)
            else:
                subprocess.Popen(cmd, start_new_session=True,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    else:
        run(cmd, 15)


def restart_panels():
    """A waybar és a launcher újraindul (az autostart hurkai újraindítják)."""
    if os.environ.get("PTH_TEST"):
        return
    run(["pkill", "-u", str(os.getuid()), "-x", "waybar"], 5)
    run(["pkill", "-u", str(os.getuid()), "-f", "/opt/pi5-touch-home/launcher.py$"], 5)


def apply_current(factor=None, cur=None):
    """A valódi kimenet szerint generál, és ha kell, a labwc-t újratölti."""
    st = state()
    factor = st["scale_factor"] if factor is None else factor
    cur = cur if cur is not None else current()
    w, h = _active_dims(st, cur=cur)
    if generate(ui_scale(w, factor), factor, width=w, height=h):
        reconfigure_labwc()


# ---------------- parancsok ----------------
def cmd_prepare():
    st = state()
    w, h = _active_dims(st)
    generate(ui_scale(w, st["scale_factor"]), st["scale_factor"], width=w, height=h)


def cmd_window_rules():
    stop_foreign_waybars()
    apply_current()
    if pth_system_theme is not None:
        tname, _acc, _al = resolved_appearance()
        pth_system_theme.apply_gtk_theme(tname)


def cmd_apply():
    stop_foreign_waybars()
    st = state()
    try:
        os.remove(TRIAL)
    except OSError:
        pass
    w, h = parse_mode(st["mode"])
    outs = outputs()
    cur = current(outs)
    ok = set_mode(w, h, outs=outs, cur=cur)
    if not ok:
        log(f"a megjegyzett mód ({st['mode']}) nem állítható be, marad a mostani")
        width, height = (cur[1], cur[2]) if cur else (w, h)
    else:
        width, height = (w, h) if cur else parse_mode(st["mode"])
    factor = st["scale_factor"]
    if generate(ui_scale(width, factor), factor, width=width, height=height):
        reconfigure_labwc()
    if pth_system_theme is not None:
        tname, _acc, _al = resolved_appearance()
        pth_system_theme.apply_gtk_theme(tname)
    sync_android_density(async_if_stopped=True)


def cmd_modes():
    outs = outputs()
    cur = current(outs)
    st = state()
    print(json.dumps({"current": [cur[1], cur[2], cur[3]] if cur else None,
                      "modes": supported(outs), "saved": st["mode"],
                      "scale_factor": st["scale_factor"],
                      "scale": st.get("scale"), "trial": load(TRIAL, None)}))


def cmd_set(mode):
    w, h = parse_mode(mode)
    if (w, h) not in CHOICES:
        print("csak 1920x1080 vagy 1280x720", file=sys.stderr)
        return 64
    cur = current()
    if not cur:
        print("nincs kimenet (wlr-randr)", file=sys.stderr)
        return 2
    old = f"{cur[1]}x{cur[2]}"
    if old == f"{w}x{h}":
        return 0
    if not set_mode(w, h):
        print("a kijelző ezt a módot nem tudja", file=sys.stderr)
        return 3
    deadline = time.time() + TRIAL_SECONDS
    mono_deadline = time.monotonic() + TRIAL_SECONDS
    save(TRIAL, {
        "old": old,
        "new": f"{w}x{h}",
        "deadline": deadline,
        "mono_deadline": mono_deadline,
        "duration": TRIAL_SECONDS,
    })
    log(f"próba: {old} -> {w}x{h}")
    apply_current()
    sync_android_density()
    restart_panels()
    subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        [sys.executable, os.path.abspath(__file__), "_trial-watch",
         str(deadline), str(TRIAL_SECONDS)],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return 0


def cmd_trial_watch(deadline_str, duration_str):
    """Monoton órával méri a felbontás-próba idejét (NTP-ugrás ne szakítsa meg / nyújtsa el)."""
    try:
        deadline = float(deadline_str)
        duration = max(1.0, min(120.0, float(duration_str)))
    except ValueError:
        return 64
    end = time.monotonic() + duration + 1.0
    while True:
        left = end - time.monotonic()
        if left <= 0:
            break
        time.sleep(min(0.5, left))
    t = load(TRIAL, None)
    if t and t.get("deadline") == deadline:
        log("nincs válasz – visszaállítás")
        cmd_revert()
    return 0


def cmd_keep():
    t = load(TRIAL, None)
    if not t:
        return 0
    # A próbafájl törlése a „foglalás”: ha közben a lejárati őr már visszaállított
    # (és törölte), nem mentjük el az új módot, és nem száll el a parancs sem.
    try:
        os.remove(TRIAL)
    except FileNotFoundError:
        log("megtartás: a próba már lejárt / visszaállt")
        return 0
    st = state()
    st["mode"] = t["new"]
    save(STATE, st)
    sync_android_density()
    log(f"megtartva: {t['new']}")
    return 0


def cmd_revert():
    t = load(TRIAL, None)
    try:
        os.remove(TRIAL)
    except OSError:
        pass
    w, h = parse_mode((t or {}).get("old") or state()["mode"])
    set_mode(w, h)
    apply_current()
    sync_android_density()
    restart_panels()
    log(f"visszaállítva: {w}x{h}")
    return 0


def cmd_desktop():
    st = state()
    st["gs_dirty"] = True
    save(STATE, st)
    gsettings("org.gnome.desktop.interface", "text-scaling-factor",
              f"{float(st.get('text_base') or 1.25):.3f}")
    gsettings("org.gnome.desktop.interface", "cursor-size", CURSOR_BASE)


def cmd_desktop_end():
    st = state()
    try:
        st["text_base"] = float(gsettings_get("org.gnome.desktop.interface",
                                              "text-scaling-factor"))
        save(STATE, st)
    except (TypeError, ValueError):
        pass


def cmd_scale(val):
    try:
        f = round(float(val), 2)
    except ValueError:
        print("rossz felületméret (0.80..1.30)", file=sys.stderr)
        return 64
    if not (0.75 <= f <= 1.35):
        print("felületméret tartomány: 0.75..1.35", file=sys.stderr)
        return 64
    st = state()
    if abs(float(st.get("scale_factor") or 1.0) - f) < 0.005:
        return 0
    st["scale_factor"] = f
    save(STATE, st)
    log(f"felületméret: {f:.2f}")
    apply_current(f)
    sync_android_density()
    restart_panels()
    return 0


def main(argv):
    cmds = {"prepare": cmd_prepare, "apply": cmd_apply, "modes": cmd_modes,
            "keep": cmd_keep, "revert": cmd_revert, "desktop": cmd_desktop,
            "desktop-end": cmd_desktop_end, "window-rules": cmd_window_rules}
    if len(argv) == 3 and argv[1] == "set":
        return cmd_set(argv[2])
    if len(argv) == 3 and argv[1] == "scale":
        return cmd_scale(argv[2])
    if len(argv) == 4 and argv[1] == "_trial-watch":
        return cmd_trial_watch(argv[2], argv[3])
    if len(argv) == 2 and argv[1] in cmds:
        return cmds[argv[1]]() or 0
    print(__doc__, file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
