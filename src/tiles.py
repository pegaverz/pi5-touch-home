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
import os
import queue
import re
import threading
import time
import uuid

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

import android as pth_android  # noqa: E402
import app_icons as pth_app_icons  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import event_log as pth_event_log  # noqa: E402
import navigation as pth_navigation  # noqa: E402
import settings as pth_settings  # noqa: E402


def build_tile(kind, name, sub="", url="", desktop_id="", package="", icon=None, orig=None):
    """Egy csempe szótára a szerkesztő mezőiből → (csempe, None) vagy (None, hibaüzenet).
    kind: webapp | app | android. orig: a szerkesztett csempe (id és böngésző-típus marad).
    A Beállítások › Kezdőlap csempeszerkesztője használja."""
    orig = orig or {}
    name = (name or "").strip()
    sub = (sub or "").strip()
    if not name:
        return None, "Add meg a csempe nevét"
    orig_id = orig.get("id") or f"{kind}_{uuid.uuid4().hex[:8]}"
    ic = pth_settings.clean_tile_icon(orig.get("icon") if icon is None else icon)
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
        if ic:
            tile["icon"] = ic
        return tile, None
    if kind == "app":
        did = (desktop_id or "").strip()
        if not did:
            return None, "Válassz egy telepített programot a listából"
        tile = {"id": orig_id, "name": name, "subtitle": sub or "Program", "type": "app",
                "desktop_id": did, "enabled": True}
        if ic:
            tile["icon"] = ic
        return tile, None
    pkg = (package or "").strip()
    if not pkg or not pth_settings.valid_package(pkg):
        return None, "Adj meg érvényes Android csomagnevet (pl. com.xiaomi.smarthome)"
    tile = {"id": orig_id, "name": name, "subtitle": sub or "Android", "type": "android",
            "package": pkg, "enabled": True}
    if ic:
        tile["icon"] = ic
    return tile, None


def hu_article(name):
    """A mondatkezdő határozott névelő („A” / „Az”) a név első betűje szerint."""
    first = str(name or "").strip().lstrip("\"'„”»«(")[:1].lower()
    return "Az" if first and first in "aáeéiíoóöőuúüű" else "A"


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
        self.modal = pth_ds.Modal(on_dismiss=self.hide)
        self.backdrop = self.modal.backdrop
        self.panel = self.modal.panel

    def set_theme(self, ds_theme):
        self.modal.set_theme(ds_theme)

    def set_animations(self, on):
        self.modal.set_animations(on)

    def show_actions(self, title, subtitle, actions):
        """actions: list of (label_text, css_extra_or_None, enabled_bool, callback)."""
        self.modal.set_theme(self.app.current_ds_theme())
        self.modal.set_header(title, subtitle)
        self.modal.clear_actions()

        for text, extra, enabled, cb in actions:
            kind = "danger" if extra == "danger" else ("primary" if extra == "on" else "secondary")
            b = self.modal.add_button(
                text,
                lambda f=cb: (self.hide(), f()),
                kind=kind,
                xalign=0.0,
            )
            b.set_sensitive(enabled)

        self.modal.add_button(
            "Mégse",
            self.hide,
            kind="secondary",
            xalign=0.5,
            margin_top=pth_ds.dp(4),
        )

        self.visible = True
        self.app.sync_nav_state(notify=False)
        self.modal.open()

    def hide(self):
        was, self.visible = self.visible, False
        if was:
            self.app.sync_nav_state(notify=False)
        self.modal.close()


def wrap_badge_state(frame, icon_sz, icon_dp, extra_css=()):
    """Fix méretű ikonkeretet állapot-overlay-be csomagol (indítási spinner + hiba ikon nélkülözve a külső méretváltozást)."""
    ov = Gtk.Overlay(
        width_request=icon_sz,
        height_request=icon_sz,
        halign=Gtk.Align.CENTER,
        valign=Gtk.Align.CENTER,
        hexpand=False,
        vexpand=False,
    )
    ov.set_child(frame)

    st_css = ["ds-icon-state"] + [c for c in extra_css if c == "is-lg"]
    state_box = Gtk.Box(
        css_classes=st_css,
        can_target=False,
        halign=Gtk.Align.FILL,
        valign=Gtk.Align.FILL,
    )
    state_box.set_visible(False)

    spin_dp = max(16, round(icon_dp * 0.36))
    spin = Gtk.Spinner(
        css_classes=["ds-icon-spin"],
        width_request=pth_ds.dp(spin_dp),
        height_request=pth_ds.dp(spin_dp),
        halign=Gtk.Align.CENTER,
        valign=Gtk.Align.CENTER,
        hexpand=True,
        vexpand=True,
    )
    spin.set_visible(False)

    err_ic = pth_ds.Icon("launch_err", size_dp=max(18, round(icon_dp * 0.44)))
    err_ic.set_color("#ffffff")
    err_ic.widget.set_hexpand(True)
    err_ic.widget.set_vexpand(True)
    err_ic.widget.set_halign(Gtk.Align.CENTER)
    err_ic.widget.set_valign(Gtk.Align.CENTER)
    err_ic.widget.set_visible(False)

    state_box.append(spin)
    state_box.append(err_ic.widget)
    ov.add_overlay(state_box)
    ov.set_measure_overlay(state_box, False)

    ov._frame = frame
    ov._state_box = state_box
    ov._spin = spin
    ov._err_icon = err_ic.widget
    return ov


def set_badge_state(badge, mode):
    """Ikonkeret belső állapotjelzésének váltása: 'idle' | 'launching' | 'error'."""
    if badge is None or not hasattr(badge, "_state_box"):
        return
    sb = badge._state_box
    sp = badge._spin
    er = badge._err_icon
    if mode == "launching":
        sb.remove_css_class("is-err")
        sb.add_css_class("is-launch")
        er.set_visible(False)
        sp.set_visible(True)
        sp.start()
        sb.set_visible(True)
    elif mode == "error":
        sb.remove_css_class("is-launch")
        sb.add_css_class("is-err")
        sp.stop()
        sp.set_visible(False)
        er.set_visible(True)
        sb.set_visible(True)
    else:
        sb.set_visible(False)
        sb.remove_css_class("is-launch")
        sb.remove_css_class("is-err")
        sp.stop()
        sp.set_visible(False)
        er.set_visible(False)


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
    # KEZDŐLAPI ALSÓ DOKK (1..12 valódi app-ikon iPad-keretben + Összes app)
    # ------------------------------------------------------------------
    def _apply_android_tile_state(self, btn):
        pkg = getattr(btn, "_android_pkg", "") or ""
        if not pkg:
            return
        av_state, av_sub = pth_android.tile_availability(pkg)
        prev = getattr(btn, "_android_status", None)
        btn._android_status = av_state
        pth_ds.set_class(btn, "is-dimmed", av_state != "ready")
        sub_lbl = getattr(btn, "_sub_lbl", None)
        if sub_lbl is not None:
            if av_sub:
                sub_lbl.set_label(av_sub)
                sub_lbl.set_visible(True)
            else:
                sub_lbl.set_label("")
                sub_lbl.set_visible(False)
        # Ha közben települt az app, töltsük be az igazi ikont újraindítás nélkül
        if prev != "ready" and av_state == "ready" and hasattr(btn, "_badge"):
            box = btn.get_child()
            if isinstance(box, Gtk.Box):
                icon_dp = getattr(btn, "_icon_dp", pth_design.SIZE["home_dock_icon"])
                new_badge = self.build_tile_badge(getattr(btn, "_tile_cfg", None) or {}, icon_dp)
                old_badge = btn._badge
                box.remove(old_badge)
                box.prepend(new_badge)
                btn._badge = new_badge
                btn._frame = getattr(new_badge, "_frame", new_badge)

    def refresh_android_tile_states(self):
        """Minden Android-csempe állapotának élő frissítése újraindítás nélkül."""
        for btn in getattr(self.app, "dock_buttons", ()) or ():
            if getattr(btn, "_android_pkg", ""):
                self._apply_android_tile_state(btn)

    def _clear_frame_classes(self, frame):
        for c in ("is-cutout", "is-neutral", "is-all"):
            frame.remove_css_class(c)
        for item in pth_app_icons.BUILTIN_APPS:
            frame.remove_css_class(item["css"])
        for i in range(len(pth_design.WEBAPP_FALLBACK_COLORS)):
            frame.remove_css_class(f"is-wg-{i}")

    def _set_frame_picture(self, frame, icon_sz, rendered_path):
        self.m.clear(frame)
        self._clear_frame_classes(frame)
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(rendered_path, icon_sz, icon_sz, False)
            tex = Gdk.Texture.new_for_pixbuf(pb)
        except Exception:
            return False
        img = Gtk.Image.new_from_paintable(tex)
        img.set_pixel_size(icon_sz)
        img.set_size_request(icon_sz, icon_sz)
        pth_ds.center_in_frame(frame, img)
        return True

    def _set_frame_builtin(self, frame, icon_dp, key, theme_name=None):
        self.m.clear(frame)
        self._clear_frame_classes(frame)
        meta = pth_app_icons.BUILTIN_MAP.get(key) or pth_app_icons.BUILTIN_MAP["fallback"]
        frame.add_css_class(meta["css"])
        pal = pth_design.palette(theme_name or self.app.current_ds_theme())
        fg = meta["fg"] or pal["glass_fg"]
        ic = pth_ds.Icon(meta["svg"], size_dp=max(18, round(icon_dp * 0.88)))
        ic.set_color(fg)
        pth_ds.center_in_frame(frame, ic.widget)
        if meta["fg"] is None and hasattr(self.app, "dock_fallback_icons"):
            self.app.dock_fallback_icons.append(ic)
        return ic

    def _set_frame_webapp_fallback(self, frame, icon_dp, tile_cfg):
        """Barátságos helyettesítő webapp-ikon: a névből képzett harmonizáló háttér + fehér földgömb."""
        self.m.clear(frame)
        self._clear_frame_classes(frame)
        idx = pth_app_icons.webapp_fallback_idx(
            (tile_cfg or {}).get("name", ""),
            (tile_cfg or {}).get("url", ""),
        )
        frame.add_css_class(f"is-wg-{idx}")
        ic = pth_ds.Icon("webapp_fallback", size_dp=max(18, round(icon_dp * 0.72)))
        ic.set_color("#ffffff")
        pth_ds.center_in_frame(frame, ic.widget)
        return ic

    def _set_frame_svg(self, frame, icon_dp, svg_name, theme_name=None):
        self.m.clear(frame)
        self._clear_frame_classes(frame)
        frame.add_css_class("is-neutral")
        pal = pth_design.palette(theme_name or self.app.current_ds_theme())
        ic = pth_ds.Icon(svg_name, size_dp=max(18, round(icon_dp * 0.72)))
        ic.set_color(pal["glass_fg"])
        pth_ds.center_in_frame(frame, ic.widget)
        if hasattr(self.app, "dock_fallback_icons"):
            self.app.dock_fallback_icons.append(ic)
        return ic

    def _resolve_gicon_file(self, gicon):
        if gicon is None:
            return None
        if isinstance(gicon, Gio.FileIcon):
            f = gicon.get_file()
            return f.get_path() if f else None
        disp = Gdk.Display.get_default()
        theme = Gtk.IconTheme.get_for_display(disp) if disp else None
        if theme is None:
            return None
        paintable = theme.lookup_by_gicon(gicon, 256, 1, Gtk.TextDirection.NONE, Gtk.IconLookupFlags.NONE)
        if paintable is None:
            return None
        f = paintable.get_file()
        return f.get_path() if f else None

    def _prepare_source_to_frame(self, frame, icon_sz, src_path, allow_white_badge=False,
                                 min_px=pth_app_icons.MIN_RASTER_PX):
        if not src_path or not os.path.isfile(src_path):
            return False
        rendered = None
        if src_path.lower().endswith(".svg"):
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(src_path, 192, 192, True)
                ok, buf = pb.save_to_bufferv("png", [], [])
                if ok and buf:
                    rendered, _k = pth_app_icons.prepare_dock_icon_bytes(buf, src_path, icon_sz)
            except Exception:
                rendered = None
        else:
            rendered, _k = pth_app_icons.prepare_dock_icon(
                src_path, icon_sz, allow_white_badge=allow_white_badge, min_px=min_px)
        if rendered:
            return self._set_frame_picture(frame, icon_sz, rendered)
        return False

    def build_tile_badge(self, tile_cfg, icon_dp, extra_css=(), theme_name=None, async_fetch=True):
        """Egységes lekerekített app-ikon keret (kezdőlapi dokkhoz és a Beállítások választóhoz)."""
        icon_sz = pth_ds.dp(icon_dp)
        frame = pth_ds.dock_frame_box(icon_sz, extra_css=extra_css)
        tcfg = tile_cfg or {}
        cfg = self.m.SETTINGS
        ttype = tcfg.get("type", "webapp")
        url = pth_settings.resolve_tile_url(tcfg, cfg) or ""

        # 1. Kézi saját kép (~/Könyvtár/Képek)
        pic_path = pth_app_icons.resolve_custom_picture(tcfg.get("icon"))
        if pic_path and self._prepare_source_to_frame(frame, icon_sz, pic_path):
            return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)

        # 2. Beépített gyakori appok (vagy kézi builtin:... felülbírálás).
        # Telepített Chromium PWA-nál (chrome-*.desktop) a saját éles 96+ px PWA-ikon
        # elsőbbséget élvez a beépített általános ikonnal szemben, ha nincs kézi felülbírálás.
        did = str(tcfg.get("desktop_id") or "").strip()
        ic_path = str(tcfg.get("icon_path") or "").strip()
        manual_spec = pth_settings.clean_tile_icon(tcfg.get("icon"))
        if ttype == "webapp" and did.startswith("chrome-") and not manual_spec:
            local_pwa = pth_app_icons.find_local_webapp_icon(url, desktop_id=did, icon_path=ic_path)
            if local_pwa and self._prepare_source_to_frame(
                    frame, icon_sz, local_pwa, allow_white_badge=pth_app_icons.is_youtube_main_url(url)):
                return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)

        b_key = pth_app_icons.match_builtin_icon(tcfg, url)
        if b_key:
            self._set_frame_builtin(frame, icon_dp, b_key, theme_name=theme_name)
            return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)

        # 3. Külső forrás (>= 96 px raszter vagy vektoros SVG; Androidnál >= 48 px)
        if ttype == "app":
            did = str(tcfg.get("desktop_id") or "").strip()
            try:
                info = Gio.DesktopAppInfo.new(did) if did else None
                src = self._resolve_gicon_file(info.get_icon() if info else None)
                if src and self._prepare_source_to_frame(frame, icon_sz, src):
                    return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)
            except Exception:
                pass
            self._set_frame_builtin(frame, icon_dp, "fallback", theme_name=theme_name)
            return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)

        if ttype == "android":
            pkg = str(tcfg.get("package") or "").strip()
            if pkg:
                src = pth_android.resolve_app_icon_path(pkg)
                if src and self._prepare_source_to_frame(
                        frame, icon_sz, src, min_px=pth_app_icons.MIN_ANDROID_RASTER_PX):
                    return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)
                try:
                    info = Gio.DesktopAppInfo.new(f"waydroid.{pkg}.desktop")
                    src = self._resolve_gicon_file(info.get_icon() if info else None)
                    if src and self._prepare_source_to_frame(
                            frame, icon_sz, src, min_px=pth_app_icons.MIN_ANDROID_RASTER_PX):
                        return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)
                except Exception:
                    pass
            self._set_frame_svg(frame, icon_dp, "android", theme_name=theme_name)
            return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)

        if ttype == "webapp":
            allow_white = pth_app_icons.is_youtube_main_url(url)
            did = str(tcfg.get("desktop_id") or "").strip()
            ic_path = str(tcfg.get("icon_path") or "").strip()
            if not ic_path and did:
                try:
                    info = Gio.DesktopAppInfo.new(did)
                    ic_path = self._resolve_gicon_file(info.get_icon() if info else None) or ""
                except Exception:
                    ic_path = ""
            local_png = pth_app_icons.find_local_webapp_icon(url, desktop_id=did, icon_path=ic_path)
            if local_png and self._prepare_source_to_frame(
                    frame, icon_sz, local_png, allow_white_badge=allow_white):
                return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)
            cached = pth_app_icons.cached_icon_path(url)
            if cached and self._prepare_source_to_frame(
                    frame, icon_sz, cached, allow_white_badge=allow_white):
                return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)
            self._set_frame_webapp_fallback(frame, icon_dp, tcfg)
            if async_fetch and url and not os.environ.get("PTH_DEMO_NO_ICON_NET"):
                def work(u=url, fr=frame, sz=icon_sz, aw=allow_white):
                    path = pth_app_icons.fetch_and_cache_webapp_icon(u)
                    if not path:
                        return
                    def apply_it():
                        if fr.get_parent() is not None:
                            self._prepare_source_to_frame(fr, sz, path, allow_white_badge=aw)
                        return False
                    GLib.idle_add(apply_it)
                threading.Thread(target=work, daemon=True).start()
            return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)

        self._set_frame_builtin(frame, icon_dp, "fallback", theme_name=theme_name)
        return wrap_badge_state(frame, icon_sz, icon_dp, extra_css=extra_css)

    def populate_home_grid(self, container):
        dp = pth_ds.dp
        S = pth_design.SIZE
        self.m.clear(container)
        self.app.dock_buttons = []
        self.app.all_tile_icon = None
        self.app.dock_fallback_icons = []
        cfg = self.m.SETTINGS
        apps = self.m.APPS[:pth_settings.MAX_TILES]
        n = len(apps)

        enabled_cfgs = [t for t in cfg.get("tiles", []) if t.get("enabled", True)][:pth_settings.MAX_TILES]
        raw_indices = [
            idx for idx, t in enumerate(cfg.get("tiles", []))
            if t.get("enabled", True)
        ][:pth_settings.MAX_TILES]

        # Egységes iPad-stílusú keret: 64 dp (1–6), 56 dp (7–9), 48 dp (10–12)
        if n <= 6:
            icon_dp = S["home_dock_icon"]
            mode_cls = None
            gap = dp(8)
        elif n <= 9:
            icon_dp = S["home_dock_icon_mid"]
            mode_cls = "is-compact"
            gap = dp(4)
        else:
            icon_dp = S["home_dock_icon_sm"]
            mode_cls = "is-dense"
            gap = dp(3)
        if getattr(self.app, "home_tight", False):
            # Szűk kezdőlap: mindig a kis ikon, 10 csempétől keskenyebb gombokkal
            icon_dp = S["home_dock_icon_sm"]
            mode_cls = "is-dense" if n <= 9 else ("is-dense is-narrow" if n == 10 else "is-dense is-narrow is-tiny")
            gap = dp(6 if n <= 9 else 2)

        row = Gtk.Box(spacing=gap, homogeneous=True)
        for pos in range(n):
            name, sub, _cmd, state, _match = apps[pos]
            raw_idx = raw_indices[pos] if pos < len(raw_indices) else None
            tcfg = enabled_cfgs[pos] if pos < len(enabled_cfgs) else {}
            row.append(self._home_tile_button(name, sub, pos, state, raw_idx,
                                              tcfg, icon_dp, mode_cls, stagger=min(pos, 5)))
        row.append(self._home_tile_button("Összes app", "", None, "drawer", None,
                                          None, icon_dp, mode_cls, stagger=min(n, 5)))
        container.append(row)

    def _home_tile_button(self, name, _sub, index, state, raw_idx, tile_cfg, icon_dp, mode_cls, stagger=0):
        dp = pth_ds.dp
        S = pth_design.SIZE
        icon_sz = dp(icon_dp)
        css = ["ds-dock-btn", f"is-stagger-{min(5, max(0, int(stagger)))}"]
        if mode_cls:
            css.extend(mode_cls.split())
        if index is None:
            css.append("is-all")
        b = Gtk.Button(css_classes=css)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2),
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.START)

        if index is None:
            frame = pth_ds.dock_frame_box(icon_sz, extra_css=("is-all",))
            icon = pth_ds.Icon("app_dots", size_dp=max(20, round(icon_dp * 0.90)))
            preset = (self.m.SETTINGS.get("display") or {}).get("accent")
            pal = pth_design.palette(self.app.current_ds_theme(), preset)
            icon.set_color(pal["accent_fg"])
            self.app.all_tile_icon = icon
            pth_ds.center_in_frame(frame, icon.widget)
            badge = wrap_badge_state(frame, icon_sz, icon_dp)
        else:
            badge = self.build_tile_badge(tile_cfg, icon_dp)

        box.append(badge)

        dot_px = dp(S["dock_dot"])
        dot = Gtk.Box(
            css_classes=["ds-dock-dot"],
            width_request=dot_px,
            height_request=dot_px,
            margin_top=dp(1),
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=False,
            vexpand=False,
        )
        box.append(dot)

        n_lbl = Gtk.Label(
            label=name,
            css_classes=["ds-dock-name"],
            xalign=0.5,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.START,
            justify=Gtk.Justification.CENTER,
            wrap=True,
            # Keskeny gombnál egy hosszú szó se feszíthesse szét a dokkot
            wrap_mode=Pango.WrapMode.WORD_CHAR if "is-narrow" in css else Pango.WrapMode.WORD,
            lines=2,
            ellipsize=Pango.EllipsizeMode.END,
            max_width_chars=12,
        )
        box.append(n_lbl)
        sub_lbl = Gtk.Label(
            label="",
            css_classes=["ds-dock-sub"],
            xalign=0.5,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.START,
            ellipsize=Pango.EllipsizeMode.END,
            max_width_chars=14,
        )
        sub_lbl.set_visible(False)
        box.append(sub_lbl)
        b.set_child(box)
        b._badge = badge
        b._frame = getattr(badge, "_frame", badge)
        b._tile_cfg = tile_cfg or {}
        b._sub_lbl = sub_lbl
        b._icon_dp = icon_dp
        b._android_pkg = str((tile_cfg or {}).get("package") or "").strip() if state == "android" else ""
        b._android_status = "ready"
        if b._android_pkg:
            self._apply_android_tile_state(b)

        if index is None:
            def _open_apps(*_):
                pth_event_log.log_event("ui", "tap", "tiles", btn="all_apps", screen="home")
                self.app.show("apps")
            b.connect("clicked", _open_apps)
            return b

        self.app.dock_buttons.append(b)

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
            pth_event_log.log_event("ui", "tap", "tiles", btn="dock_tile", screen="home", tile=name, kind=state or tile_cfg.get("type", ""))
            if state == "android":
                tile = (self.m.SETTINGS.get("tiles") or [])[raw_idx] if raw_idx is not None else {}
                pkg = str(tile.get("package") or "").strip()
                if not pkg:
                    cmd = self.m.APPS[index][2]
                    if isinstance(cmd, list) and len(cmd) >= 4:
                        pkg = str(cmd[3])
                self._handle_android_tile_click(btn, pkg, name)
                return

            if hasattr(self.app, "launch_desktop_app"):
                ent = self.m.APPS[index]
                kind = str((tile_cfg or {}).get("type") or state or "linux").strip().lower()
                if kind == "app":
                    kind = "linux"
                self.app.launch_desktop_app(
                    tile=tile_cfg,
                    desktop_id=str((tile_cfg or {}).get("desktop_id") or "").strip(),
                    title=name,
                    match=str(ent[4] or "").strip(),
                    kind=kind,
                    entry=ent,
                    source="home",
                    btn=btn,
                )
                return
            did = str((tile_cfg or {}).get("desktop_id") or (tile_cfg or {}).get("match") or name)
            if hasattr(self.app, "nav") and self.app.nav is not None:
                self.app.nav.note_app_launch(
                    pth_navigation.make_app_key("win", did),
                    app_id=did.removesuffix(".desktop"),
                    source="home",
                )
            pth_event_log.log_event("app", "launch", "tiles", kind=tile_cfg.get("type", "linux"), tile=name, origin="home")
            self.app.begin_tile_launch(btn, keep_until_ready=False, timeout_s=10)
            key = pth_settings.tile_keybind_key(index)
            launched = False
            if key:
                launched = self.m.spawn(["wtype", "-M", "logo", "-k", key, "-m", "logo"])
            if not launched:
                self.m.launch_tile_entry(self.m.APPS[index])

        b.connect("clicked", clicked)
        return b

    def _handle_android_tile_click(self, btn, pkg, name):
        """Android-csempe koppintáskezelője: állapotfüggő értesítés és indítás/irányítás."""
        title = str(name or pkg or "alkalmazás").strip()
        av_state, _av_sub = pth_android.tile_availability(pkg) if pkg else ("ready", "")
        if av_state == "not_installed":
            if hasattr(self.app, "show_toast"):
                self.app.show_toast("Ehhez előbb telepíteni kell az Androidot", "android")
            self.app.open_settings("android")
            return
        if av_state == "initializing":
            if hasattr(self.app, "show_toast"):
                self.app.show_toast("Az Android még készül", "android")
            self.app.open_settings("android")
            return
        if av_state == "missing_app" and pkg:
            if hasattr(self.app, "show_toast"):
                self.app.show_toast(f"{hu_article(title)} {title} nincs telepítve, megnyitom a Play Áruházat", "android")
            if hasattr(self.app, "launch_android_store"):
                self.app.launch_android_store(pkg, title=name, btn=btn)
                return
            self.app.begin_tile_launch(btn, keep_until_ready=True, timeout_s=95)

            def store_work():
                ok, msg = pth_android.open_play_store_page(pkg)
                GLib.idle_add(self.app.finish_tile_launch, btn, None if ok else msg)

            threading.Thread(target=store_work, daemon=True).start()
            return
        if hasattr(self.app, "launch_android_app") and pkg:
            self.app.launch_android_app(pkg, title=name, source="home", btn=btn)
            return
        if hasattr(self.app, "nav") and self.app.nav is not None and pkg:
            self.app.nav.note_app_launch(
                pth_navigation.make_app_key("android", pkg),
                app_id=f"waydroid.{pkg}",
                package=pkg,
                source="home",
            )
        self.app.begin_tile_launch(btn, keep_until_ready=True, timeout_s=95)

        def work():
            ok, msg = pth_android.launch_app(pkg)
            GLib.idle_add(self.app.finish_tile_launch, btn, None if ok else msg)
            if ok and getattr(self.app, "android_header", None) is not None:
                GLib.idle_add(self.app.android_header.refresh)

        threading.Thread(target=work, daemon=True).start()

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

    def _find_pinned_index(self, app_info):
        aid = app_info.get_id() or ""
        cmd = app_info.get_commandline() if hasattr(app_info, "get_commandline") else ""
        tiles = self.m.SETTINGS.get("tiles", [])
        for raw_idx, t in enumerate(tiles):
            if not t.get("enabled", True):
                continue
            ttype = t.get("type", "webapp")
            if ttype == "app" and t.get("desktop_id") == aid:
                return raw_idx
            if ttype == "android" and aid.startswith("waydroid.") and (
                    t.get("package") == aid[len("waydroid."):].removesuffix(".desktop")):
                return raw_idx
            if ttype == "browser" and any(b in aid.lower() for b in ("chromium", "chrome")):
                return raw_idx
            if ttype == "webapp" and cmd and f"--app={pth_settings.resolve_tile_url(t, self.m.SETTINGS)}" in cmd:
                return raw_idx
        return None

    def _on_drawer_long_press(self, app_info):
        self._long_press_ts = time.monotonic()
        aid = app_info.get_id() or ""
        name = app_info.get_display_name() or "Alkalmazás"
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            name = pth_android.display_name_for(pkg, name)
        cur_active = active_tiles(self.m.SETTINGS)
        full = len(cur_active) >= pth_settings.MAX_TILES
        pinned_idx = self._find_pinned_index(app_info)
        already = pinned_idx is not None
        if already:
            sub = "Ez az alkalmazás már szerepel a kezdőlapon."
            can_remove = len(cur_active) > pth_settings.MIN_TILES
            actions = [
                ("Eltávolítás a kezdőlapról", "danger", can_remove,
                 lambda r=pinned_idx: self._remove_from_drawer(r)),
            ]
        elif full:
            sub = f"Elérted a maximumot ({pth_settings.MAX_TILES} csempe)."
            actions = [("Kezdőlapra", "on", False, lambda: None)]
        else:
            sub = "Hozzáadás a kezdőlapi csempékhez."
            actions = [("Kezdőlapra", "on", True, lambda: self._pin_app_to_home(app_info))]
        self.ctx_menu.show_actions(name, sub, actions)

    def _remove_from_drawer(self, raw_idx):
        tiles = self.m.SETTINGS.get("tiles", [])
        if len(active_tiles(self.m.SETTINGS)) <= pth_settings.MIN_TILES:
            return
        if 0 <= raw_idx < len(tiles):
            removed = tiles.pop(raw_idx)
            self._save_and_sync(
                f"Eltávolítva a kezdőlapról: {removed.get('name', '')}",
                status_lbl=self.app.drawer_status,
            )
            home = self.app.settings_frame.impl("kezdolap")
            if home is not None:
                home.refresh_list(force=True)

    def _pin_app_to_home(self, app_info):
        if len(active_tiles(self.m.SETTINGS)) >= pth_settings.MAX_TILES:
            return
        name = app_info.get_display_name() or "Alkalmazás"
        aid = app_info.get_id() or ""
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            name = pth_android.display_name_for(pkg, name)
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
