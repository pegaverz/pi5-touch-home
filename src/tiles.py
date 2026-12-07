#!/usr/bin/env python3
"""Pi5 Touch Home – kezdőlapi 1–12 csempés rács, hosszú nyomás menük és a csempék mentése.

Funkciók:
  - Kezdőlapi csempék kirajzolása: 1–6 csempe egy sorban, 7–12 két sorban kisebb mérettel;
    az „Összes” gomb mindig ott van, nem számít bele a 12-be.
  - Telefonos hosszú nyomás gesztusok (Gtk.GestureLongPress):
      * Kezdőlapi csempén → launcheren belüli menü: „Szerkesztés” / „Eltávolítás”
        (a Szerkesztés a Beállítások › Kezdőlap csempeszerkesztőjét nyitja: settings_home.py)
      * „Összes app”-ban → launcheren belüli menü: „Kezdőlapra”
  - Mentés a settings.json-ba + azonnali labwc gyorsbillentyű (W-1..12), dokk-ikon és
    .desktop szinkron a root segéden (pi5-touch-home-root tiles-sync) + display.py-n keresztül.
"""
import math
import os
import queue
import re
import threading
import time
import urllib.parse
import uuid

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

import android as pth_android  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import settings as pth_settings  # noqa: E402


def _line(text="", css=("info-s", "mono"), xalign=0.0, **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=xalign,
        ellipsize=Pango.EllipsizeMode.END,
        width_chars=1, max_width_chars=1, **kw,
    )


def _wrap(text="", css=("info-s", "mono"), xalign=0.0, **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=xalign,
        wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
        width_chars=1, max_width_chars=1, **kw,
    )


def build_tile(kind, name, sub="", url="", desktop_id="", package="", orig=None):
    """Egy csempe szótára a szerkesztő mezőiből → (csempe, None) vagy (None, hibaüzenet).
    kind: webapp | app | android. orig: a szerkesztett csempe (id és böngésző-típus marad).
    A Beállítások › Kezdőlap csempeszerkesztője használja."""
    orig = orig or {}
    name = (name or "").strip()
    sub = (sub or "").strip()
    if not name:
        return None, "Add meg a csempe nevét"
    orig_id = orig.get("id") or f"{kind}_{uuid.uuid4().hex[:8]}"
    if kind == "webapp":
        url = (url or "").strip()
        if not url or url in ("http://", "https://"):
            return None, "Add meg a weboldal címét (URL)"
        if not url.startswith(("http://", "https://", "{home_assistant_url}")):
            url = "https://" + url
        # a böngésző csempe (Chromium) típusa megmarad
        keep_browser = (orig.get("type") == "browser")
        tile = {
            "id": orig_id,
            "name": name,
            "subtitle": sub or ("Chromium" if keep_browser
                                else re.sub(r"^https?://(www\.)?", "", url).split("/")[0]),
            "type": "browser" if keep_browser else "webapp",
            "url": url,
            "enabled": True,
        }
        if keep_browser:
            tile["match"] = "chromium*"
        return tile, None
    if kind == "app":
        did = (desktop_id or "").strip()
        if not did:
            return None, "Válassz egy telepített programot a listából"
        return {"id": orig_id, "name": name, "subtitle": sub or "Program", "type": "app",
                "desktop_id": did, "enabled": True}, None
    pkg = (package or "").strip()
    if not pkg or not pth_settings.valid_package(pkg):
        return None, "Adj meg érvényes Android csomagnevet (pl. com.xiaomi.smarthome)"
    return {"id": orig_id, "name": name, "subtitle": sub or "Android", "type": "android",
            "package": pkg, "enabled": True}, None


def active_tiles(cfg):
    """Engedélyezett csempék listája (legfeljebb MAX_TILES)."""
    return [t for t in cfg.get("tiles", []) if t.get("enabled", True)][:pth_settings.MAX_TILES]


def tile_type_label(tile):
    t = tile.get("type", "webapp")
    return {
        "webapp": "Weboldal",
        "browser": "Böngésző",
        "app": "Program",
        "android": "Android app",
        "command": "Parancs",
    }.get(t, t)


def tile_detail_text(tile, cfg):
    t = tile.get("type", "webapp")
    if t in ("webapp", "browser"):
        return pth_settings.resolve_tile_url(tile, cfg) or tile.get("subtitle", "")
    if t == "app":
        return str(tile.get("desktop_id") or tile.get("subtitle") or "")
    if t == "android":
        return str(tile.get("package") or tile.get("subtitle") or "")
    return str(tile.get("subtitle") or "")


def _sync_blocking(m):
    """Root segéddel frissíti a labwc rc.xml-t, ikonokat és .desktop fájlokat,
    majd újragenerálja a felhasználói labwc konfigot és újratölti a labwc-t.
    Blokkol: csak a sorosított háttér-munkás hívja. Visszaad: (ok, üzenet)."""
    if os.environ.get("PTH_TEST"):
        return True, "Teszt módban mentve"
    user = pth_settings.login_user()
    rc1, _o1, err1 = m.run(m.root_cmd("tiles-sync", user), 30)
    if rc1 != 0:
        lines = err1.strip().splitlines()
        return False, (lines[-1] if lines else "szinkron hiba")
    m.run(["python3", m.DISPLAY_SCRIPT, "prepare"], 15)
    if os.environ.get("LABWC_PID"):
        m.run(["labwc", "--reconfigure"], 5)
    return True, "Gyorsbillentyűk és ikonok frissítve"


class _TileSyncWorker:
    """Egyetlen sorosított háttér-munkás a csempék mentéséhez és rendszer-szinkronjához.

    A gyors egymás utáni Fel / Le / Törlés koppintások korábban mind külön szálon
    indítottak root `tiles-sync`-et (párhuzamosan írták az rc.xml-t és a .desktop
    fájlokat, a régebbi eredmény felülírhatta az újabb feliratát). Itt a kérések
    sorban mennek; a közben felgyűlteket összevonja: a legutolsó pillanatképet írja
    ki (settings.write_snapshot – régebbi soha nem írja felül az újabbat), majd
    egyszer szinkronizál. Minden kérés visszahívása megkapja az eredményt."""

    def __init__(self):
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._thread = None

    def submit(self, m, snap=None, done=None):
        self._q.put((m, snap, done))
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()

    def _run(self):
        while True:
            jobs = [self._q.get()]
            while True:
                try:
                    jobs.append(self._q.get_nowait())
                except queue.Empty:
                    break
            snaps = [j[1] for j in jobs if j[1] is not None]
            try:
                if snaps:
                    pth_settings.write_snapshot(max(snaps, key=lambda s: s[0]))
                ok, msg = _sync_blocking(jobs[-1][0])
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"mentési hiba: {e}"
            for _m, _s, done in jobs:
                if done:
                    GLib.idle_add(done, ok, msg)


_SYNC_WORKER = _TileSyncWorker()


def sync_system_tiles(m, done=None, snap=None):
    """A (lemezen lévő vagy a megadott pillanatképű) csempék rendszer-szinkronja a
    sorosított háttér-munkáson. A done(ok, üzenet) a fő szálon fut."""
    _SYNC_WORKER.submit(m, snap, done)


class TileContextMenu:
    """Launcheren belüli felugró menü hosszú nyomáshoz (kezdőlap és Összes app)."""

    def __init__(self, launcher, px):
        self.app = launcher
        self.px = px
        self.visible = False
        self._build()

    def _build(self):
        px = self.px
        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True, vexpand=True,
            css_classes=["modal-backdrop"],
        )
        self.backdrop.set_visible(False)

        click = Gtk.GestureClick()
        click.connect("released", self._on_backdrop_click)
        self.backdrop.add_controller(click)

        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(4),
            css_classes=["modal-panel"],
            halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
            width_request=px(620),
        )
        self.title_lbl = _line("", ("menu-title",), margin_bottom=px(2))
        self.sub_lbl = _wrap("", ("info-s", "mono", "dim"), margin_bottom=px(10))
        self.btn_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        self.panel.append(self.title_lbl)
        self.panel.append(self.sub_lbl)
        self.panel.append(self.btn_box)
        self.backdrop.append(self.panel)

    def _on_backdrop_click(self, _gesture, _n, x, y):
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.hide()

    def show_actions(self, title, subtitle, actions):
        """actions: list of (label_text, css_extra_or_None, enabled_bool, callback)."""
        self.title_lbl.set_label(title)
        self.sub_lbl.set_label(subtitle)
        self.sub_lbl.set_visible(bool(subtitle))

        # Töröljük a régi gombokat
        ch = self.btn_box.get_first_child()
        while ch:
            nxt = ch.get_next_sibling()
            self.btn_box.remove(ch)
            ch = nxt

        for text, extra, enabled, cb in actions:
            css = ["row", "modal-btn"] + ([extra] if extra else [])
            b = Gtk.Button(css_classes=css)
            b.set_child(_line(text, (), xalign=0.0))
            b.set_sensitive(enabled)
            b.connect("clicked", lambda _b, f=cb: (self.hide(), f()))
            self.btn_box.append(b)

        cancel = Gtk.Button(css_classes=["row", "modal-btn"], margin_top=self.px(6))
        cancel.set_child(_line("Mégse", (), xalign=0.5))
        cancel.connect("clicked", lambda *_: self.hide())
        self.btn_box.append(cancel)

        self.visible = True
        self.backdrop.set_visible(True)

    def hide(self):
        self.visible = False
        self.backdrop.set_visible(False)


class TilesManager:
    """Kezdőlapi csemperács, hosszú nyomásos menü, „Kezdőlapra” az Összes appból, mentés és
    rendszerszinkron. (A szerkesztő a v0.3-tól a Beállítások › Kezdőlap kategóriában van.)"""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.px = m.px
        self._long_press_ts = 0.0
        self._save_gen = 0        # a legutóbbi mentés sorszáma (elavult felirat kiszűrése)
        self.ctx_menu = TileContextMenu(launcher, self.px)

    def add_pages(self, overlay):
        overlay.add_overlay(self.ctx_menu.backdrop)

    # ------------------------------------------------------------------
    # KEZDŐLAPI ALSÓ DOKK (1..12 valódi app-ikon + Összes app, iPad-dokk stílus)
    # ------------------------------------------------------------------
    @staticmethod
    def _brand_style(name, url=""):
        key = (name + " " + url).lower()
        if "youtube" in key and "music" in key:
            return ((217, 37, 37), "YM")
        if "youtube" in key:
            return ((204, 34, 34), "▶")
        if "homeassistant" in key or "home assistant" in key:
            return ((24, 144, 208), "HA")
        if "spotify" in key:
            return ((29, 185, 84), "Sp")
        if "netflix" in key:
            return ((184, 29, 36), "N")
        if "disney" in key:
            return ((28, 72, 168), "D+")
        if "böngésző" in key or "chromium" in key or url.rstrip("/").endswith("://www.google.com"):
            return ((45, 114, 198), "Bö")
        # Determinisztikus harmonikus árnyalat a névből
        palette = (
            (38, 108, 128), (46, 116, 86), (132, 74, 126),
            (168, 92, 46), (56, 88, 146), (112, 98, 48),
        )
        col = palette[sum(ord(c) for c in (name or "A")) % len(palette)]
        words = [w for w in re.split(r"[\s._-]+", (name or "A").strip()) if w]
        if len(words) >= 2:
            mono = (words[0][0] + words[1][0]).upper()
        else:
            mono = (words[0][:2] if words else "A").capitalize()
        return (col, mono)

    def _find_webapp_icon_path(self, url):
        host = (urllib.parse.urlparse(url or "").hostname or "").lower().removeprefix("www.")
        if not host:
            return None
        apps_dir = getattr(self.m, "USER_APPS", os.path.expanduser("~/.local/share/applications"))
        icons_dir = getattr(self.m, "USER_ICONS", os.path.expanduser("~/.local/share/icons/hicolor"))
        try:
            names = [f for f in os.listdir(apps_dir)
                     if f.startswith("chrome-") and f.endswith(".desktop")]
        except OSError:
            return None
        for fn in names:
            if host not in fn.lower():
                continue
            stem = fn[:-len(".desktop")]
            for sz in ("128x128", "256x256", "512x512", "48x48"):
                cand = os.path.join(icons_dir, sz, "apps", f"{stem}.png")
                if os.path.isfile(cand):
                    return cand
        return None

    def _dock_icon_widget(self, tile_cfg, name, size_px):
        ttype = (tile_cfg or {}).get("type", "webapp")
        if ttype == "app":
            did = (tile_cfg or {}).get("desktop_id") or ""
            try:
                info = Gio.DesktopAppInfo.new(did) if did else None
                gi_icon = info.get_icon() if info else None
                if gi_icon is not None:
                    return Gtk.Image(gicon=gi_icon, pixel_size=size_px)
            except Exception:
                pass
        elif ttype == "browser":
            for cand in ("chromium.desktop", "chromium_chromium.desktop", "chromium-browser.desktop"):
                try:
                    info = Gio.DesktopAppInfo.new(cand)
                    gi_icon = info.get_icon() if info else None
                    if gi_icon is not None:
                        return Gtk.Image(gicon=gi_icon, pixel_size=size_px)
                except Exception:
                    pass
            disp = Gdk.Display.get_default()
            theme = Gtk.IconTheme.get_for_display(disp) if disp else None
            for iname in ("chromium", "chromium-browser", "web-browser"):
                if theme is not None and theme.has_icon(iname):
                    return Gtk.Image(icon_name=iname, pixel_size=size_px)
        elif ttype == "android":
            pkg = str((tile_cfg or {}).get("package") or "").strip()
            if pkg:
                try:
                    info = Gio.DesktopAppInfo.new(f"waydroid.{pkg}.desktop")
                    gi_icon = info.get_icon() if info else None
                    if gi_icon is not None:
                        return Gtk.Image(gicon=gi_icon, pixel_size=size_px)
                except Exception:
                    pass
                png = os.path.expanduser(f"~/.local/share/waydroid/data/icons/{pkg}.png")
                if os.path.isfile(png):
                    pic = Gtk.Picture(width_request=size_px, height_request=size_px,
                                      content_fit=Gtk.ContentFit.CONTAIN)
                    pic.set_filename(png)
                    return pic
        elif ttype == "webapp":
            url = (tile_cfg or {}).get("url") or ""
            png = self._find_webapp_icon_path(url)
            if png:
                pic = Gtk.Picture(width_request=size_px, height_request=size_px,
                                  content_fit=Gtk.ContentFit.CONTAIN)
                pic.set_filename(png)
                return pic

        # Szép kerekített ikon-lap monogrammal / jellel, ha nincs telepített PNG ikon
        url = (tile_cfg or {}).get("url") or ""
        col, mono = self._brand_style(name, url)
        area = Gtk.DrawingArea(width_request=size_px, height_request=size_px,
                               halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)

        def draw(_a, cr, w, h, rgb=col, txt=mono):
            s = min(w, h)
            x0, y0 = (w - s) / 2.0, (h - s) / 2.0
            r = s * 0.24
            cr.new_sub_path()
            cr.arc(x0 + s - r, y0 + r, r, -math.pi / 2, 0)
            cr.arc(x0 + s - r, y0 + s - r, r, 0, math.pi / 2)
            cr.arc(x0 + r, y0 + s - r, r, math.pi / 2, math.pi)
            cr.arc(x0 + r, y0 + r, r, math.pi, 3 * math.pi / 2)
            cr.close_path()
            pat = cairo.LinearGradient(x0, y0, x0, y0 + s)
            pat.add_color_stop_rgb(0.0, min(1.0, rgb[0] / 255.0 * 1.15),
                                   min(1.0, rgb[1] / 255.0 * 1.15),
                                   min(1.0, rgb[2] / 255.0 * 1.15))
            pat.add_color_stop_rgb(1.0, rgb[0] / 255.0 * 0.85,
                                   rgb[1] / 255.0 * 0.85,
                                   rgb[2] / 255.0 * 0.85)
            cr.set_source(pat)
            cr.fill()
            cr.set_source_rgb(1.0, 1.0, 1.0)
            if txt == "▶":
                cx, cy = x0 + s * 0.52, y0 + s * 0.50
                d = s * 0.22
                cr.move_to(cx - d * 0.72, cy - d)
                cr.line_to(cx + d * 1.05, cy)
                cr.line_to(cx - d * 0.72, cy + d)
                cr.close_path()
                cr.fill()
            else:
                cr.select_font_face("Ubuntu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(s * (0.40 if len(txt) > 1 else 0.48))
                ext = cr.text_extents(txt)
                cr.move_to(x0 + (s - ext.width) / 2.0 - ext.x_bearing,
                           y0 + (s - ext.height) / 2.0 - ext.y_bearing)
                cr.show_text(txt)

        area.set_draw_func(draw)
        return area

    def populate_home_grid(self, container):
        dp = pth_ds.dp
        S = pth_design.SIZE
        self.m.clear(container)
        self.app.app_subs = {}
        self.app.all_tile_icon = None
        cfg = self.m.SETTINGS
        apps = self.m.APPS[:pth_settings.MAX_TILES]
        n = len(apps)

        enabled_cfgs = [t for t in cfg.get("tiles", []) if t.get("enabled", True)][:pth_settings.MAX_TILES]
        raw_indices = [
            idx for idx, t in enumerate(cfg.get("tiles", []))
            if t.get("enabled", True)
        ][:pth_settings.MAX_TILES]

        # Sok appnál sűrűbb ikonok és kisebb gomb-szélesség, így 12 app + Összes is befér 1 sorba
        if n <= 6:
            icon_dp = S["home_dock_icon"]
            mode_cls = None
            gap = dp(6)
        elif n <= 9:
            icon_dp = S["home_dock_icon_mid"]
            mode_cls = "is-compact"
            gap = dp(4)
        else:
            icon_dp = S["home_dock_icon_sm"]
            mode_cls = "is-dense"
            gap = dp(2)

        row = Gtk.Box(spacing=gap, homogeneous=True)
        for pos in range(n):
            name, sub, _cmd, state, _match = apps[pos]
            raw_idx = raw_indices[pos] if pos < len(raw_indices) else None
            tcfg = enabled_cfgs[pos] if pos < len(enabled_cfgs) else {}
            row.append(self._home_tile_button(name, sub, pos, state, raw_idx,
                                              tcfg, icon_dp, mode_cls))
        row.append(self._home_tile_button("Összes app", "", None, "drawer", None,
                                          None, icon_dp, mode_cls))
        container.append(row)

    def _home_tile_button(self, name, sub, index, state, raw_idx, tile_cfg, icon_dp, mode_cls):
        dp = pth_ds.dp
        icon_sz = dp(icon_dp)
        css = ["ds-dock-btn"]
        if mode_cls:
            css.append(mode_cls)
        if index is None:
            css.append("is-all")
        b = Gtk.Button(css_classes=css)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(4),
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)

        if index is None:
            icon = pth_ds.Icon("kezdolap", size_dp=max(16, round(icon_dp * 0.68)))
            icon.set_color(pth_design.palette(self.app.current_ds_theme())["glass_fg"])
            self.app.all_tile_icon = icon
            icon_box = Gtk.Box(width_request=icon_sz, height_request=icon_sz,
                               halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            icon_box.append(icon.widget)
            icon.widget.set_halign(Gtk.Align.CENTER)
            icon.widget.set_valign(Gtk.Align.CENTER)
            icon.widget.set_hexpand(True)
            icon.widget.set_vexpand(True)
            box.append(icon_box)
            spin = None
        else:
            icon_wrap = Gtk.Box(width_request=icon_sz, height_request=icon_sz,
                                halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            icon_wrap.append(self._dock_icon_widget(tile_cfg, name, icon_sz))
            box.append(icon_wrap)
            spin = Gtk.Spinner(css_classes=["ds-spinner"], width_request=dp(16),
                               height_request=dp(16))
            spin.set_visible(False)

        n_lbl = pth_ds.label(name, ("ds-dock-name",), xalign=0.5,
                             halign=Gtk.Align.CENTER, ellipsize=False)
        if mode_cls == "is-dense" and len(name) > 10:
            n_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            n_lbl.set_max_width_chars(10)
        box.append(n_lbl)

        # Az alcím csak élő állapotnál (Android) vagy .launching / .launch-err alatt jelenik meg,
        # így a dokk tiszta és kompakt marad.
        sub_row = Gtk.Box(spacing=dp(4), halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        s = pth_ds.label("", ("ds-dock-sub",), xalign=0.5)
        if spin is not None:
            sub_row.append(spin)
        sub_row.append(s)
        show_sub = bool(state == "android" and sub)
        if show_sub:
            s.set_label(sub)
        sub_row.set_visible(show_sub)
        box.append(sub_row)
        b.set_child(box)
        b._sub_row = sub_row

        if state:
            self.app.app_subs[state] = (s, sub)

        if index is None:
            b.connect("clicked", lambda *_: self.app.show("apps"))
            return b

        # Hosszú nyomás → Szerkesztés / Eltávolítás (launcheren belüli menü)
        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda _g, _x, _y, r=raw_idx, nm=name:
                   self._on_home_tile_long_press(r, nm))
        b.add_controller(lp)

        def clicked(btn):
            if time.monotonic() - self._long_press_ts < 0.8:
                return
            if btn.has_css_class("launching"):
                return
            sub_row.set_visible(True)
            if state == "android":
                tile = (self.m.SETTINGS.get("tiles") or [])[raw_idx] if raw_idx is not None else {}
                pkg = str(tile.get("package") or "").strip()
                if not pkg:
                    cmd = self.m.APPS[index][2]
                    if isinstance(cmd, list) and len(cmd) >= 4:
                        pkg = str(cmd[3])
                self.app.begin_tile_launch(btn, s, sub, spin, keep_until_ready=True, timeout_s=95)
                self.app.update_tile_launch(btn, "Android indítása…")

                def work():
                    ok, msg = pth_android.launch_app(
                        pkg,
                        on_progress=lambda m: GLib.idle_add(self.app.update_tile_launch, btn, m),
                    )
                    GLib.idle_add(self.app.finish_tile_launch, btn, None if ok else msg)

                threading.Thread(target=work, daemon=True).start()
                return

            self.app.begin_tile_launch(btn, s, sub, spin, keep_until_ready=False, timeout_s=10)
            key = pth_settings.tile_keybind_key(index)
            launched = False
            if key:
                launched = self.m.spawn(["wtype", "-M", "logo", "-k", key, "-m", "logo"])
            if not launched:
                self.m.launch_tile_entry(self.m.APPS[index])

        b.connect("clicked", clicked)
        return b

    def _on_home_tile_long_press(self, raw_idx, name):
        self._long_press_ts = time.monotonic()
        if raw_idx is None:
            return
        can_remove = len(active_tiles(self.m.SETTINGS)) > pth_settings.MIN_TILES
        sub = "" if can_remove else "Legalább 1 csempének maradnia kell a kezdőlapon."
        self.ctx_menu.show_actions(
            name, sub,
            [
                ("Szerkesztés", None, True, lambda: self.open_edit(raw_idx)),
                ("Eltávolítás a kezdőlapról", "danger", can_remove, lambda: self._remove_tile(raw_idx)),
            ],
        )

    # ------------------------------------------------------------------
    # ÖSSZES APP HOSSZÚ NYOMÁS → „Kezdőlapra”
    # ------------------------------------------------------------------
    def attach_drawer_long_press(self, btn, app_info):
        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda _g, _x, _y, a=app_info: self._on_drawer_long_press(a))
        btn.add_controller(lp)

    def was_just_long_pressed(self):
        return (time.monotonic() - self._long_press_ts) < 0.8

    def _on_drawer_long_press(self, app_info):
        self._long_press_ts = time.monotonic()
        name = app_info.get_display_name() or "Alkalmazás"
        aid = app_info.get_id() or ""
        cur_active = active_tiles(self.m.SETTINGS)
        full = len(cur_active) >= pth_settings.MAX_TILES
        already = any(
            (t.get("type") == "app" and t.get("desktop_id") == aid)
            or (t.get("type") == "android" and aid.startswith("waydroid.")
                and t.get("package") == aid[len("waydroid."):].removesuffix(".desktop"))
            for t in cur_active
        )
        if already:
            sub = "Ez az alkalmazás már szerepel a kezdőlapon."
        elif full:
            sub = f"Elérted a maximumot ({pth_settings.MAX_TILES} csempe)."
        else:
            sub = "Hozzáadás a kezdőlapi csempékhez."
        self.ctx_menu.show_actions(
            name, sub,
            [("Kezdőlapra", "on", (not full and not already),
              lambda: self._pin_app_to_home(app_info))],
        )

    def _pin_app_to_home(self, app_info):
        if len(active_tiles(self.m.SETTINGS)) >= pth_settings.MAX_TILES:
            return
        name = app_info.get_display_name() or "Alkalmazás"
        aid = app_info.get_id() or ""
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            tile = {
                "id": f"android_{uuid.uuid4().hex[:8]}",
                "name": name,
                "subtitle": "Android",
                "type": "android",
                "package": pkg,
                "enabled": True,
            }
        else:
            tile = {
                "id": f"app_{uuid.uuid4().hex[:8]}",
                "name": name,
                "subtitle": "Program",
                "type": "app",
                "desktop_id": aid,
                "enabled": True,
            }
        self.m.SETTINGS.setdefault("tiles", []).append(tile)
        self._save_and_sync(f"Hozzáadva a kezdőlaphoz: {name}", status_lbl=self.app.drawer_status)

    def _remove_tile(self, raw_idx):
        """A kezdőlapi hosszú nyomás „Eltávolítás” művelete (legalább 1 csempe marad)."""
        tiles = self.m.SETTINGS.get("tiles", [])
        if len(active_tiles(self.m.SETTINGS)) <= pth_settings.MIN_TILES:
            return
        if 0 <= raw_idx < len(tiles):
            removed = tiles.pop(raw_idx)
            self._save_and_sync(f"Eltávolítva: {removed.get('name', '')}")
            home = self.app.settings_frame.impl("kezdolap")
            if home is not None:
                home.refresh_list(force=True)

    def open_edit(self, raw_idx):
        """Kezdőlapi hosszú nyomás → „Szerkesztés”: Beállítások › Kezdőlap › Csempe."""
        fr = self.app.settings_frame
        self.app.open_settings("kezdolap")
        fr.impl("kezdolap").open_edit(raw_idx)

    def _save_and_sync(self, msg, status_lbl=None):
        # A pillanatkép a fő szálon készül (a közös SETTINGS csak itt módosul); a lemezre
        # írás (fsync) és a root szinkron a sorosított háttér-munkáson fut.
        snap = pth_settings.snapshot(self.m.SETTINGS)
        self.app.reload_tiles()
        self._save_gen = getattr(self, "_save_gen", 0) + 1
        gen = self._save_gen
        if status_lbl is not None:
            status_lbl.set_label(msg + " · szinkronizálás…")

        def synced(ok, detail):
            # csak a legutolsó mentés eredménye írja a feliratot (a korábbiaké elavult)
            if status_lbl is not None and gen == self._save_gen:
                status_lbl.set_label(f"{msg} · {detail}" if ok else f"{msg} (figyelem: {detail})")
            return False
        sync_system_tiles(self.m, synced, snap=snap)
