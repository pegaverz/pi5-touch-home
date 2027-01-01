#!/usr/bin/env python3
"""Pi5 Touch Home – kijelző felbontás és közös felületméret (UI_SCALE).

Minden fizikailag ugyanakkora marad, mint Full HD-ban:
    UI_SCALE = kimenet szélessége / 1920 × felhasználói méret ("scale_factor", alap 1,0)

Ebből készül (a felhasználó saját mappáiba):
  - labwc:   ~/.config/pi5-touch-home/labwc/   (rc.xml betűméret, themerc-override gombok)
  - waybar:  ~/.config/pi5-touch-home/waybar/  (magasság, ikon, betű, térközök)
  - Chromium: ~/.chromium-browser.init (--force-device-scale-factor = app_scale(): akkora
              szöveg, mint az Androidban ugyanennél a felbontásnál és méretnél;
              a /etc/chromium.d/99-pi5-touch-home beolvassa panel módban)
  - GTK appok: text-scaling-factor (= app_scale()), cursor-size (gsettings)
  - squeekboard: magasság-szorzók, kiosztás és stílus (osk_layout.py)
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
try:
    import osk_layout as pth_osk_layout
except ImportError:  # pragma: no cover - izolált tesztkörnyezet
    pth_osk_layout = None

BASE_W = 1920
DEFAULT_MODE = "1280x720"
CHOICES = [(1920, 1080), (1280, 720)]
CURSOR_BASE = 24
TRIAL_SECONDS = 15
ANDROID_STOP_TIMEOUT_S = 60.0
ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"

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
    """Generált fájl kiírása, ha változott. Tele lemeznél a régi fájl marad, hiba nélkül:
    a felületnek akkor is el kell indulnia."""
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except (OSError, ValueError):
        pass
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _atomic_write(path, text, mode)
    except OSError as e:
        log(f"nem írható: {path}: {e}")
        return False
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
    if not isinstance(s, dict):
        s = {}
    if not isinstance(s.get("mode"), str):
        s["mode"] = DEFAULT_MODE
    s["scale_factor"] = pth_settings.snap_size(s.get("scale_factor"))
    return s


def parse_mode(m):
    try:
        w, h = (int(v) for v in str(m).split("x"))
        return w, h
    except ValueError:
        return 1280, 720


def ui_scale(width, factor):
    return round(width / BASE_W * float(factor), 4)


def app_scale(width, height, factor):
    """A Chromium és a GTK-appok szorzója: Normálnál az Android sűrűsége (DPI / 160), és a
    fokozattal együtt nő, ahogy az Androidban a betűméret."""
    import android as pth_android
    return round(pth_android.normal_density(width, height) / 160.0 * float(factor), 4)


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
    """Fix kijelzőméretű Android mellett nincs szükség ablak-átméretező gyorsbillentyűkre."""
    del w, h, dock_h, bar_h, border_px, settings_path
    return ""


def resize_xml(w, h, bar_h, border, bare_w=None):
    """A méretezés, hogy az ablak a keretével együtt pontosan kitöltse a helyét. w, h: a labwc-
    fejléces ablak tartalma; bare_w: a keret nélküli ablak szélessége (alap: w + a két keret).

    A saját fejlécet rajzoló appok (GNOME: Fájlok, Szövegszerkesztő, Számológép) körül nincs
    labwc-fejléc és -keret, náluk ezek helyét is a tartalom kapja; ezt a labwc a billentyű
    lenyomásakor, ablakonként dönti el.
    """
    def act(ww, hh):
        return f'<action name="ResizeTo" width="{ww}" height="{hh}" />'
    return (
        '      <action name="If">\n'
        '        <query decoration="none" />\n'
        f'        <then>{act(w + 2 * border if bare_w is None else bare_w, h + bar_h + 2 * border)}</then>\n'
        '        <else>\n'
        '          <action name="If">\n'
        '            <query decoration="border" />\n'
        f'            <then>{act(w, h + bar_h)}</then>\n'
        f'            <else>{act(w, h)}</else>\n'
        '          </action>\n'
        '        </else>\n'
        '      </action>\n'
    )


# A billentyűzet fölé kerülő ablakok: (honnan: a labwc lekérdezése, a régió, hova vissza). A felső negyed fölötte elfér
OSK_MOVES = (
    ('maximized="both"', "pth-osk", '<action name="Maximize" />'),
    *((f'tiled="{edge}"', f"pth-osk-{edge}", f'<action name="SnapToEdge" direction="{edge}" />')
      for edge in ("left", "right", "down-left", "down-right")),
)


def osk_keybinds_xml(s, w, h, dock_h, bar_h):
    """A Linux-ablak a billentyűzet fölé (W-C-A-k) és vissza a helyére (W-C-A-j).

    A félre vagy negyedbe tett ablak a saját szélességében és oldalán megy föl. A régió jelzi, hogy mi tettük oda és
    honnan: a visszatérő parancs minden ilyen ablakra hat (a lerakottra és a hátul lévőre is), másra nem."""
    border = pth_design.wm_metrics(s)["border"] if pth_design is not None else 1
    usable_h = max(200, int(h) - int(dock_h))
    factor = pth_settings.snap_size(s * BASE_W / int(w)) if pth_settings is not None else 1.0
    kb_h = pth_osk_layout.kb_height(h, factor) if pth_osk_layout is not None else int(h) // 3
    bar, full, half = max(0, int(bar_h)), max(240, int(w)), max(120, int(w) // 2)
    client_h = max(120, usable_h - kb_h - bar - 2 * border)
    ups, downs = [], []
    for query, region, back in OSK_MOVES:
        x = full - half if region.endswith("right") else 0
        size = (resize_xml(full, client_h, bar, border, bare_w=full) if region == "pth-osk"
                else resize_xml(half - 2 * border, client_h, bar, border))
        ups.append(f'      <action name="If">\n        <query {query} />\n        <then>\n'
                   f'      <action name="SnapToRegion" region="{region}" />\n'
                   f'      <action name="MoveTo" x="{x}" y="0" />\n'
                   f'{size}        </then>\n      </action>\n')
        downs.append(f'      <action name="ForEach">\n        <query tiled_region="{region}" />\n'
                     f'        <then>{back}</then>\n      </action>\n')
    return (
        '    <keybind key="W-C-A-k" overrideInhibition="yes">\n'
        '      <action name="If">\n'
        '        <query identifier="io.pi5touchhome.Launcher" />\n'
        '        <query identifier="waydroid*" />\n'
        '        <else>\n'
        f'{"".join(ups)}'
        '        </else>\n'
        '      </action>\n'
        '    </keybind>\n'
        '    <keybind key="W-C-A-j" overrideInhibition="yes">\n'
        f'{"".join(downs)}'
        '    </keybind>'
    )


def osk_region_percent(osk_xml, h, dock_h):
    """A `pth-osk*` régiók magassága: ha a labwc újraszámolja a régiókat, az ablak a helyén maradjon (a `kb_height` ehhez
    igazodik), és semmiképp se nyúljon a billentyűzet alá."""
    outer = max((int(v) for v in re.findall(r'name="ResizeTo" width="\d+" height="(\d+)"', osk_xml)), default=0)
    usable = max(1, int(h) - int(dock_h))
    return max((pct for pct in range(1, 101) if usable * pct // 100 <= outer), default=1) if outer else 50


def android_window_rules_xml(w=None, h=None, dock_h=None, bar_h=54, border_px=1, settings_path=None):
    """labwc <windowRule> blokk a fix, mindig teljes kijelzőméretű (0,0) W×H Waydroid ablakhoz."""
    del dock_h, bar_h, border_px, settings_path
    ww = max(240, int(w or 1280))
    hh = max(200, int(h or 720))
    return (
        '    <windowRule identifier="waydroid*" serverDecoration="no" fixedPosition="yes">\n'
        '      <action name="UnMaximize" />\n'
        '      <action name="MoveTo" x="0" y="0" />\n'
        f'      <action name="ResizeTo" width="{ww}" height="{hh}" />\n'
        '    </windowRule>'
    )


def _active_dims(st, cur=None):
    if cur:
        return int(cur[1]), int(cur[2])
    t = load(TRIAL, None)
    if isinstance(t, dict) and t.get("new"):
        return parse_mode(t["new"])
    return parse_mode(st["mode"])


def resolved_appearance(cfg=None, now=None):
    """Feloldja az aktuális (theme_name, nav_align) párost a közös témaforrásból."""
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
    demo_align = os.environ.get("PTH_DEMO_NAV_ALIGN")
    align = (demo_align if demo_align in ("left", "center", "right")
             else (pth_design.nav_align_mode(cfg) if pth_design is not None else "left"))
    return tname, align


def _icon_source_dir():
    tpl_icons = os.path.join(TPL, "icons")
    if os.path.isdir(tpl_icons):
        return tpl_icons
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")


def sync_waybar_style(s, theme_name=None, nav_align=None, ha=None):
    """Legenerálja a téma- és elrendezéskövető waybar config.jsonc / style.css / SVG fájlokat.

    Visszaadja, mi változott: "config": a sávot újra kell tölteni; "style": a színeket magától átveszi
    (`reload_style_on_change`), újratöltés, így villanás nélkül; "" : semmi.
    """
    if pth_design is None:
        return ""
    def_t, def_align = resolved_appearance()
    if theme_name not in ("light", "dark"):
        theme_name = def_t
    if nav_align not in ("left", "center", "right"):
        nav_align = def_align
    if ha is None:
        ha = pth_settings is not None and pth_settings.has_ha_token()
    dst = os.path.join(CFG_DIR, "waybar")
    icons_dst = os.path.join(dst, "icons")
    os.makedirs(icons_dst, exist_ok=True)
    src_icons = _icon_source_dir()
    icon_px = max(1, int(pth_design.SIZE["wb_icon"] * pth_design.dp_factor(s) + 0.5))
    app_dir = os.environ.get("PTH_APP_DIR", "/opt/pi5-touch-home")
    conf = json.dumps(pth_design.build_waybar_config(s, nav_align=nav_align, app_dir=app_dir, ha=ha),
                      ensure_ascii=False, indent=2) + "\n"
    new_conf = write(os.path.join(dst, "config.jsonc"), conf)
    changed = False
    for out_name, svg_name, color in pth_design.waybar_icon_specs(theme_name):
        src_p = os.path.join(src_icons, f"{svg_name}.svg")
        try:
            svg_src = _read_text(src_p)
            rendered = pth_design.icon_svg(svg_src, color, icon_px)
            changed |= write(os.path.join(icons_dst, out_name), rendered)
        except (OSError, ValueError):
            pass
    css = pth_design.build_waybar_css(s, theme_name, icon_dir=icons_dst, nav_align=nav_align)
    changed |= write(os.path.join(dst, "style.css"), css)
    return "config" if new_conf else "style" if changed else ""


def _data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share")


def labwc_theme_dir():
    """A saját labwc téma mappája (themerc + gombképek); az rc.xml <theme><name> erre mutat."""
    name = pth_design.WM_THEME_NAME if pth_design is not None else "pi5-touch-home"
    return os.path.join(_data_home(), "themes", name, "labwc")


def sync_labwc_style(s, theme_name=None):
    """Legenerálja a dizájnrendszert követő labwc témát: themerc-override (méretek, színek)
    a konfigurációs mappába, themerc + saját vonalas gombképek a témamappába.

    Visszaadja, hogy változott-e bármelyik fájl (akkor labwc --reconfigure kell)."""
    if pth_design is None:
        return False
    if theme_name not in ("light", "dark"):
        theme_name = resolved_appearance()[0]
    themerc = pth_design.build_labwc_themerc(s, theme_name)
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
        files = pth_design.wm_button_files(sources, s, theme_name)
    except ValueError as e:
        log(f"labwc gombikon: {e}")
        return changed
    for fname, svg in files.items():
        changed |= write(os.path.join(tdir, fname), svg)
    for fname in os.listdir(tdir):              # egy korábbi változat gombjai
        if fname.endswith(".svg") and fname not in files:
            os.unlink(os.path.join(tdir, fname))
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
    if (reloaded or stopped) and pth_event_log is not None and kill_fn is None and not os.environ.get("PTH_TEST"):
        pth_event_log.log_event("ui", "waybar_reload", "display", pids=reloaded, stopped=len(stopped))


def sync_osk(size=None):
    """A képernyő-billentyűzet kiosztása (size: szélesség, magasság, méret) és stílusa.
    Változáskor a futó billentyűzet újratölti: a kiosztást azonnal, az új színt csukott állapotban. A témát magától
    követi."""
    if pth_osk_layout is None:
        return False
    try:
        cmd = "restyle" if pth_osk_layout.write_style() else ""
        if size is not None and pth_osk_layout.generate(*size):
            cmd = "reload"
    except (OSError, ValueError) as e:
        log(f"billentyűzet-kiosztás: {e}")
        return False
    if cmd and not os.environ.get("PTH_TEST"):
        import osk_proxy as pth_osk_proxy
        pth_osk_proxy.send_osk_ctl(cmd)
    return bool(cmd)


def theme_reload_due(wins):
    """Mikor töltse be a labwc a megváltozott témát: "now": kint van egy keretes ablak, látszik rajta; "wait": ami kint
    van, azon nincs keret (teljes képernyő, Android); "idle": nincs kint app, a következő előtt bármikor ráér."""
    shown = [w for w in wins or () if not w.get("minimized")]
    if any(not w.get("fullscreen") and not str(w.get("app_id") or "").lower().startswith("waydroid") for w in shown):
        return "now"
    return "wait" if shown else "idle"


def sync_waybar_theme(theme_name, nav_align=None, reload_bar=True, ha=None, on_labwc=None):
    """Téma- vagy elrendezésváltáskor frissíti a waybar konfigot/CSS-t és újratölti a sávot. on_labwc: a labwc témája
    változott, az újratöltését a hívó időzíti (`theme_reload_due`); enélkül azonnal megtörténik."""
    st = state()
    cur = current()
    w, _h = _active_dims(st, cur=cur)
    s = ui_scale(w, st["scale_factor"])
    changed = False
    bar = sync_waybar_style(s, theme_name=theme_name, nav_align=nav_align, ha=ha)
    if bar:
        if reload_bar and bar == "config":
            reload_waybar()
        changed = True
    # Ugyanaz a téma az ablakfejlécen (labwc); csak változáskor tölt újra
    if sync_labwc_style(s, theme_name=theme_name):
        if on_labwc is not None:
            on_labwc()
        elif reload_bar and not _no_reload():
            reconfigure_labwc()
        changed = True
    sync_osk()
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
    app = app_scale(w, h, factor)

    # waybar előbb, hogy az Android szabályok a pontos dokk-magassággal számoljanak
    base_dock = pth_design.SIZE["wb_height"] if pth_design is not None else 84
    dock_h = (pth_design.dp(base_dock, s)
              if pth_design is not None else max(1, round(base_dock * s)))
    src, dst = os.path.join(TPL, "waybar"), os.path.join(CFG_DIR, "waybar")
    try:
        if pth_design is not None:
            tname, align = resolved_appearance()
            sync_waybar_style(s, theme_name=tname, nav_align=align)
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
            tname, _align = resolved_appearance()
            changed |= sync_labwc_style(s, theme_name=tname)
            theme = pth_design.build_labwc_themerc(s, tname)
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
        osk_kb = osk_keybinds_xml(s, w, h, dock_h, bar_h)
        if osk_kb:
            android_kb = android_kb + "\n" + osk_kb
        rc_xml = re.sub(r'(<region name="pth-osk[^"]*"[^>]* height=")\d+%',
                        rf"\g<1>{osk_region_percent(osk_kb, h, dock_h)}%", rc_xml)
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

    # Chromium (deb): a /etc/chromium.d/99-pi5-touch-home minden indításnál beolvassa.
    write(CHROME_INIT,
          "# pi5-touch-home display.py által generálva – kézzel ne szerkeszd.\n"
          "case \"$XDG_CURRENT_DESKTOP\" in *labwc*)\n"
          f"  CHROMIUM_FLAGS=\"$CHROMIUM_FLAGS --force-device-scale-factor={app:.4f}\" ;;\n"
          "esac\n")

    # GTK appok a panel módban: az Androiddal egyező szöveg, kurzor × s. Az asztali mód saját
    # szövegnagyítását (text_base) itt csak megjegyezzük, a desktop parancs állítja vissza.
    base_txt = float(st.get("text_base") or 0) or None
    if base_txt is None:
        try:
            base_txt = float(gsettings_get("org.gnome.desktop.interface",
                                           "text-scaling-factor") or 1.25)
        except ValueError:
            base_txt = 1.25
        st["text_base"] = base_txt
    want = [("org.gnome.desktop.interface", "text-scaling-factor", f"{app:.3f}"),
            ("org.gnome.desktop.interface", "cursor-size", str(px(CURSOR_BASE, s)))]
    if pth_osk_layout is not None:
        want += pth_osk_layout.gsettings_values(h, factor)
    if st.get("gs") != [list(w) for w in want] or st.get("gs_dirty"):
        for schema, key, value in want:
            gsettings(schema, key, value)
        st["gs"] = [list(w) for w in want]
        st["gs_dirty"] = False
    sync_osk(size=(w, h, factor))

    write(ENV_FILE, f"XCURSOR_SIZE={px(CURSOR_BASE, s)}\nPTH_UI_SCALE={s}\n")
    st["scale"] = s
    try:
        save(STATE, st)
    except OSError as e:
        log(f"nem írható: {STATE}: {e}")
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
        except (OSError, subprocess.TimeoutExpired):
            return False
        return r.returncode == 0
    return False


def _read_waydroid_display_props(prop_path="/var/lib/waydroid/waydroid_base.prop"):
    """Kiolvassa a (width, height) beállítást a waydroid_base.prop fájlból, ha elérhető."""
    w, h = None, None
    try:
        with open(prop_path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                s = ln.strip()
                if s.startswith("persist.waydroid.width="):
                    v = s.split("=", 1)[1].strip()
                    if v.isdigit():
                        w = int(v)
                elif s.startswith("persist.waydroid.height="):
                    v = s.split("=", 1)[1].strip()
                    if v.isdigit():
                        h = int(v)
    except OSError:
        return None
    return (w, h) if (w and h) else None


def sync_android_density(async_if_stopped=False, run_fn=None, spawn_fn=None):
    """Az Android DPI-jét és sávjait a felületmérethez igazítja (android-tune), élőben.

    A kijelzőméretét soha nem ez váltja: ahhoz `resize_android` kell, leállított Androiddal.
    """
    if os.environ.get("PTH_TEST") and run_fn is None:
        return
    if run_fn is None:
        if not os.path.isfile(ROOT_HELPER):
            return
        try:
            import android as pth_android
            if not pth_android.is_installed():
                return
        except ImportError:
            return
    cmd = ["sudo", "-n", ROOT_HELPER, "android-tune"]
    if not async_if_stopped:
        (run_fn or run)(cmd, 25)
        return
    try:
        (spawn_fn or pth_settings.spawn_detached)(cmd)
    except (OSError, AttributeError) as e:
        log(f"android-tune nem indult: {e}")


def _launcher_toast(text):
    """Rövid üzenet a launcherben; ha az épp nem fut, csak a napló marad."""
    if os.environ.get("PTH_TEST"):
        return
    run(["busctl", "--user", "call", "io.pi5touchhome.Launcher", "/io/pi5touchhome/Launcher",
         "org.gtk.Actions", "Activate", "sava{sv}", "show-toast", "1", "s", str(text), "0"], 3)


def resize_android(width, height, prop_path="/var/lib/waydroid/waydroid_base.prop",
                   run_fn=None, toast_fn=None, start_fn=None, sleep_fn=time.sleep,
                   stop_timeout_s=ANDROID_STOP_TIMEOUT_S):
    """Az Android kijelzőméretének cseréje: szabályos leállítás, új méret, újraindítás.

    Visszaad: "unchanged" (nincs teendő) | "resized" | "stop_timeout" | "failed".
    Ha az Android nem áll le időben, a mérete a régi marad: félkész mérettel nem indul tovább.
    """
    want = (int(width), int(height))
    old = _read_waydroid_display_props(prop_path)
    if old == want:
        return "unchanged"
    _run = run_fn or (lambda cmd, timeout=15: run(cmd, timeout))
    toast = toast_fn or _launcher_toast
    helper = ["sudo", "-n", ROOT_HELPER]

    import android as pth_android
    dpi = pth_android.normal_density(*want)

    def lxc_state():
        rc, out, _ = _run(helper + ["waydroid-state"], 8)
        return out.strip().upper() if rc == 0 else "UNKNOWN"

    st = lxc_state()
    running = st != "STOPPED"
    if running:
        toast("Az Android újraindul…")
        if st == "FROZEN":
            _run(helper + ["waydroid-unfreeze"], 15)
        # A persist.waydroid.* értékeket az Android a /data-ban is tárolja, és induláskor azzal
        # írja felül a waydroid.prop-ot: leállítás előtt a futó Androidon belül is frissítjük
        _run(helper + ["android-display-prep", str(want[0]), str(want[1])], 20)
        _run(["waydroid", "session", "stop"], 30)
        waited = 0.0
        while lxc_state() != "STOPPED":
            if waited >= stop_timeout_s:
                if old:
                    _run(helper + ["android-display-prep", str(old[0]), str(old[1])], 20)
                log(f"HIBA: az Android {stop_timeout_s:.0f} mp alatt nem állt le, a mérete marad: {old}")
                toast("Az Android nem állt le időben, a képmérete nem változott")
                return "stop_timeout"
            sleep_fn(0.5)
            waited += 0.5
    rc, _out, err = _run(helper + ["android-display", str(want[0]), str(want[1]), str(dpi)], 25)
    if rc != 0:
        log(f"HIBA: az Android új mérete nem állt be ({want[0]}x{want[1]}): {(err or '').strip()[-120:]}")
        toast("Az Android új képmérete nem állt be")
        return "failed"
    log(f"Android mérete: {old} -> {want[0]}x{want[1]}")
    if running and start_fn is not None:
        start_fn()
    return "resized"


def cmd_android_resize(width, height):
    """Háttérfolyamat a „Megtartom” után; a munkamenet-zár alatt, hogy app ne induljon közben."""
    try:
        w, h = int(width), int(height)
        import android as pth_android
    except (ValueError, ImportError):
        return 64
    if not pth_android.is_installed():
        return 0
    started = []
    with pth_android.SessionLock(wait_s=120) as lk:
        if not lk.ok:
            log("HIBA: az Android munkamenet foglalt, a mérete most nem váltható")
            _launcher_toast("Az Android foglalt, a képmérete most nem változott")
            return 75
        pth_android._clear_session_tuned()
        res = resize_android(w, h, start_fn=lambda: started.append(True))
    if started:
        ok, msg = pth_android.start_session_and_wait()
        log(f"Android újraindítva: {'ok' if ok else msg}")
        if not ok:
            _launcher_toast(f"Az Android nem indult újra: {msg}")
            return 1
    return 0 if res in ("resized", "unchanged") else 1


def _spawn_android_resize(width, height):
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return
    if _read_waydroid_display_props() in (None, (int(width), int(height))):
        sync_android_density(async_if_stopped=True)
        return
    _spawn_self("_android-resize", width, height)


def _spawn_self(*args):
    """A display.py egy alparancsa önálló, a hívót és a Kezdőlap újraindítását is túlélő folyamatban."""
    cmd = [sys.executable, os.path.abspath(__file__), *[str(a) for a in args]]
    subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        pth_settings.own_scope(cmd) if pth_settings is not None else cmd,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _mark_planned_launcher_restart():
    """Rövid életű jelzőfájl a launcher őrzőnek, hogy a tervezett újraindítás ne számítson összeomlásnak."""
    cache_base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    d = os.path.join(cache_base, "pi5-touch-home")
    marker = os.path.join(d, "launcher-planned-restart")
    try:
        os.makedirs(d, exist_ok=True)
        tmp = f"{marker}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"{int(time.time())}\n")
        os.replace(tmp, marker)
    except OSError:
        pass


def restart_panels():
    """A launcher és a tartalék sáv újraindul (a felügyelőik indítják újra); a saját sáv magától átméreteződik."""
    if os.environ.get("PTH_TEST"):
        return
    _mark_planned_launcher_restart()
    uid = str(os.getuid())
    run(["pkill", "-u", uid, "-x", "waybar"], 5)
    run(["pkill", "-u", uid, "-f", r"waybar_nav\.py watch"], 5)
    run(["pkill", "-u", uid, "-f", "/opt/pi5-touch-home/launcher.py$"], 5)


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
        tname, _al = resolved_appearance()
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
        tname, _al = resolved_appearance()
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


def _clear_android_fullscreen():
    """Módváltáskor a labwc a teljes képernyős ablakot átméretezné; futó Androidnál ez tilos."""
    try:
        import toplevels as pth_toplevels
        pth_toplevels.clear_android_fullscreen()
    except (ImportError, OSError) as e:
        log(f"android teljes képernyő levétele: {e}")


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
    _clear_android_fullscreen()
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
    # A visszaállító őr minden lassú lépés előtt indul: ha a kijelző nem bírja az új módot,
    # a gazda legfeljebb a próbaidőig néz sötét képernyőt. Az Androidhoz a próba nem nyúl.
    _spawn_self("_trial-watch", deadline, TRIAL_SECONDS)
    log(f"próba: {old} -> {w}x{h}")
    apply_current()
    restart_panels()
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
    log(f"megtartva: {t['new']}")
    _spawn_android_resize(*parse_mode(t["new"]))
    return 0


def cmd_revert():
    t = load(TRIAL, None)
    try:
        os.remove(TRIAL)
    except OSError:
        pass
    w, h = parse_mode((t or {}).get("old") or state()["mode"])
    _clear_android_fullscreen()
    set_mode(w, h)
    apply_current()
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
        f = float(val)
    except ValueError:
        f = 0.0
    if not (0.5 <= f <= 2.0):
        print("rossz felületméret (0.9 | 1.0 | 1.1 | 1.2)", file=sys.stderr)
        return 64
    f = pth_settings.snap_size(f)
    st = state()
    if st["scale_factor"] == f:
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
    if len(argv) == 4 and argv[1] == "_android-resize":
        return cmd_android_resize(argv[2], argv[3])
    if len(argv) == 2 and argv[1] in cmds:
        return cmds[argv[1]]() or 0
    print(__doc__, file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
