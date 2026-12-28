#!/usr/bin/env python3
"""Pi5 Touch Home – atomi, animált kilépési takaróréteg (Android és Linux ablakok).

Az indítókép (`android_splash`) fordítottja: az alkalmazás elhagyásakor (Ház gomb,
fejléc Lerakás gomb, Appváltó megnyitása, Android gyökér-Vissza, Bezárás / X) a
`Layer.OVERLAY` réteg azonnal elfedi a fejlécet és az app-területet az app legutóbbi
előnézeti képével (vagy hiányában a témás indítókép-háttérrel és ikonnal).

A takarás alatt a fejléc és az ablak szinkronban tűnik el (soha nincs fél-állapot),
majd a réteg 200 ms alatt finoman összezsugorodik és elhalványul a cél felé
(`Animációk KI` módban azonnali, de egyetlen közös lépésben tűnik el minden).
"""
import os
import time

import android as pth_android
import design as pth_design
import event_log as pth_event_log

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    Gio = None
    GLib = None
    Gtk = None
    pth_ds = None
    LS = None

EXIT_TIMEOUT_S = 2.0
COVER_COMMIT_MS = 28    # ~1-2 kompozitor képkocka az OVERLAY takarás kirajzolásához
MIN_HIDE_COMMIT_MS = 24


class ExitStateMachine:
    """Tiszta, GTK-független állapotgép a kilépő takaróréteg életciklusához."""

    def __init__(self, animations=True, exit_ms=None, default_timeout_s=EXIT_TIMEOUT_S):
        self.state = "idle"      # 'idle' | 'covering' | 'exiting'
        self.gen = 0
        self.app_key = ""
        self.title = ""
        self.action = ""
        self.started_at = 0.0
        self.timeout_s = float(default_timeout_s)
        self.animations = bool(animations)
        self._exit_ms = (
            int(exit_ms) if exit_ms is not None
            else int(pth_design.MOTION.get("app_exit", 200))
        )

    def set_animations(self, on):
        self.animations = bool(on)

    def _effective_exit_ms(self):
        return self._exit_ms if self.animations else 0

    def begin(self, app_key="", title="", action="", timeout_s=None, now=None):
        """Megkezdi a kilépési takarást és új generációt ad vissza."""
        t = time.monotonic() if now is None else float(now)
        self.gen += 1
        self.state = "covering"
        self.app_key = str(app_key or "").strip()
        self.title = str(title or "").strip()
        self.action = str(action or "").strip()
        self.started_at = t
        self.timeout_s = max(0.4, float(timeout_s)) if timeout_s is not None else EXIT_TIMEOUT_S
        return self.gen

    def begin_exit(self, gen=None, now=None):
        """A mögöttes elrejtés kész: elindítható a zsugorodó/halványuló eltűnés."""
        if self.state != "covering":
            return {"action": "noop"}
        if gen is not None and gen != self.gen:
            return {"action": "noop"}
        t = time.monotonic() if now is None else float(now)
        exit_ms = self._effective_exit_ms()
        self.state = "exiting"
        return {
            "action": "animate_and_hide",
            "gen": self.gen,
            "app_key": self.app_key,
            "exit_ms": exit_ms,
            "elapsed_ms": int(round(max(0.0, (t - self.started_at) * 1000.0))),
        }

    def finish_exit(self, gen):
        if gen != self.gen or self.state != "exiting":
            return False
        self.state = "idle"
        return True

    def on_timeout(self, gen):
        if gen != self.gen or self.state == "idle":
            return {"action": "noop"}
        key = self.app_key
        act = self.action
        self.state = "idle"
        return {"action": "timeout", "gen": gen, "app_key": key, "action_name": act}

    def cancel(self):
        was = self.state != "idle"
        self.gen += 1
        self.state = "idle"
        return was

    def is_active(self):
        return self.state in ("covering", "exiting")


def load_texture_from_path(path):
    """Előnézeti PNG betöltése memóriába (X bezárás előtti törléshez is biztonságos)."""
    if Gdk is None or not path or not os.path.isfile(path):
        return None
    try:
        return Gdk.Texture.new_from_filename(path)
    except Exception:
        return None


def should_show_exit_header(is_android=False, is_pair=False, full_cover=False,
                            tex_w=0, tex_h=0, mon_w=1280, mon_h=720,
                            dock_h=56, bar_h=44):
    """Eldönti, hogy a kilépő takaróréteg rajzoljon-e `bar_h` magas fejlécet a kép fölé.

    - Teljes képernyőnél és ablakpárnál soha (a kép eleve a teljes területet fedi).
    - Android fix ablaknál mindig (az `android_header` külön layer-shell sáv, nincs a képben).
    - Linux ablaknál a kép képarányából állapítja meg: ha a mentett kép fejléc nélküli
      SSD-kliens (pl. Chromium ~1280×620), akkor IGEN (így a kép nem ugrik feljebb);
      ha már tartalmazza a saját GTK fejlécét (CSD, pl. Számológép ~1280×664), akkor NEM.
    """
    if full_cover or is_pair:
        return False
    if is_android:
        return True
    tw, th = int(tex_w or 0), int(tex_h or 0)
    mw, mh = int(mon_w or 0), int(mon_h or 0)
    dh, bh = max(0, int(dock_h or 0)), max(0, int(bar_h or 0))
    if tw <= 0 or th <= 0 or mw <= 0 or mh <= dh + bh or bh <= 0:
        return False
    usable_h = mh - dh
    ssd_h = usable_h - bh
    ar = th / float(tw)
    ar_csd = usable_h / float(mw)
    ar_ssd = ssd_h / float(mw)
    midpoint = (ar_csd + ar_ssd) * 0.5
    return (ar_ssd - 0.03) <= ar <= midpoint


class AppExitCover:
    """Fix és dinamikus ablak-kilépő takaróréteg (`gtk4-layer-shell` `Layer.OVERLAY`)."""

    def __init__(self, launcher):
        self.app = launcher
        self.sm = ExitStateMachine(
            animations=bool((launcher.settings_dict().get("display") or {}).get("animations", True))
            if hasattr(launcher, "settings_dict") else True,
        )
        self.win = None
        self.card = None
        self.stack = None
        self.hdr_box = None
        self.hdr_picture = None
        self.hdr_icon_slot = None
        self.hdr_title = None
        self.picture = None
        self.fb_bg = None
        self.fb_icon_slot = None
        self.fb_title = None
        self._layer_mode = False
        self._timeout_tid = 0
        self._commit_tid = 0
        self._fade_tid = 0
        self._margin_bottom_px = -1
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or pth_design is None:
            return
        if not pth_ds.layer_shell_supported(LS):
            return
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        self.win = Gtk.Window(
            application=self.app,
            title="AlkalmazasKilepes",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-exit-win"],
        )
        self.win.set_can_focus(False)
        self.win.set_hide_on_close(True)

        try:
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_exclusive_zone(self.win, -1)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
            LS.set_namespace(self.win, "pi5-touch-home-exit-cover")
            self._layer_mode = True
        except Exception:
            self._layer_mode = False
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
            return

        self.card = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            overflow=Gtk.Overflow.HIDDEN,
            css_classes=["ds-exit-card"],
        )
        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)

        # 1. Előnézet oldal (opcionális Android 44dp fejléc-utánzat + előnézet kép)
        prev_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        self.hdr_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=dp(8),
            height_request=dp(pth_design.SIZE["wm_bar"]),
            css_classes=["ds-exit-hdr"],
        )
        met = pth_design.wm_metrics(pth_ds.current_ui_scale())
        self.hdr_icon_slot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.hdr_title = pth_ds.label("", ("ds-exit-hdr-title",), xalign=0.0)
        self.hdr_title.set_hexpand(True)
        self.hdr_box.append(self.hdr_icon_slot)
        self.hdr_box.append(self.hdr_title)
        # a fejléc gombjainak képe, ugyanott, ahol az ablakon álltak (Androidnál kettővel kevesebb)
        btns = Gtk.Box(spacing=met["gap"])
        self.hdr_icons, self.hdr_linux = [], []
        for name in ("win_fullscreen", "win_half", "win_restore", "win_min", None, "win_close"):
            cell = Gtk.CenterBox(width_request=met["btn_w"])
            if name:
                ic = pth_ds.Icon(name, size_dp=pth_design.SIZE["wm_glyph"])
                cell.set_center_widget(ic.widget)
                self.hdr_icons.append(ic)
            if name in ("win_half", "win_restore"):
                self.hdr_linux.append(cell)
            btns.append(cell)
        self.hdr_box.append(btns)

        self.picture = Gtk.Picture(hexpand=True, vexpand=True)
        # Soha nem nyújtjuk el (torzításmentes megjelenítés akkor is, ha a mentett kép alacsonyabb)
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        prev_page.append(self.hdr_box)
        self.hdr_picture = Gtk.Picture(hexpand=True, height_request=dp(pth_design.SIZE["wm_bar"]), can_shrink=True)
        self.hdr_picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        prev_page.append(self.hdr_picture)
        prev_page.append(self.picture)

        # 2. Tartalék oldal (témás indítókép-háttér + ikon + cím)
        self.fb_bg = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            css_classes=["ds-splash-bg"],
        )
        fb_center = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(14),
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=True,
            vexpand=True,
        )
        self.fb_icon_slot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.fb_title = pth_ds.label("", ("ds-splash-title",), xalign=0.5, ellipsize=False)
        fb_center.append(self.fb_icon_slot)
        fb_center.append(self.fb_title)
        self.fb_bg.append(fb_center)

        self.stack.add_named(prev_page, "preview")
        self.stack.add_named(self.fb_bg, "fallback")
        self.card.append(self.stack)
        self.win.set_child(self.card)
        self.win.set_visible(False)
        self._set_bottom_margin(dp(pth_design.SIZE["wb_height"]))

    def _set_bottom_margin(self, px):
        if not self._layer_mode or self.win is None:
            return
        px = max(0, int(px))
        if px == self._margin_bottom_px:
            return
        self._margin_bottom_px = px
        try:
            LS.set_margin(self.win, LS.Edge.BOTTOM, px)
        except Exception:
            pass

    def _clear_timers(self):
        if GLib is None:
            return
        for attr in ("_timeout_tid", "_commit_tid", "_fade_tid"):
            tid = getattr(self, attr, 0)
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
                setattr(self, attr, 0)

    def set_theme(self, ds_theme):
        if self.win is None:
            return
        pth_ds.set_theme_class(self.win, ds_theme)

    def set_animations(self, on):
        self.sm.set_animations(on)
        if self.win is not None:
            pth_ds.set_class(self.win, "no-anim", not bool(on))

    def is_active(self):
        return self.sm.is_active()

    def _clear_slot(self, slot):
        if slot is None:
            return
        ch = slot.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            slot.remove(ch)
            ch = nxt

    def _populate_icon_into(self, slot, app_key, app_id, pkg, title, size_dp):
        self._clear_slot(slot)
        if slot is None:
            return
        tmgr = getattr(self.app, "tiles_mgr", None)
        if pkg and tmgr is not None and slot is not self.hdr_icon_slot:     # a fejlécen a puszta ikon áll
            try:
                badge = tmgr.build_tile_badge({"type": "android", "package": pkg, "name": title or pkg}, size_dp, async_fetch=False)
                if badge is not None:
                    slot.append(badge)
                    return
            except Exception:
                pass
        if pkg:
            ip = pth_android.resolve_app_icon_path(pkg)
            if ip and os.path.isfile(ip):
                try:
                    px = pth_ds.dp(size_dp)
                    img = Gtk.Image.new_from_file(ip)
                    img.set_pixel_size(px)
                    img.set_size_request(px, px)
                    slot.append(img)
                    return
                except Exception:
                    pass
        if app_id and Gio is not None:
            for cand in (f"{app_id}.desktop", f"{app_id.lower()}.desktop"):
                try:
                    info = Gio.DesktopAppInfo.new(cand)
                    if info is not None and tmgr is not None:
                        badge = tmgr.build_tile_badge({"type": "app", "desktop_id": info.get_id() or cand, "name": title}, size_dp, async_fetch=False)
                        if badge is not None:
                            slot.append(badge)
                            return
                except Exception:
                    pass
        ic = pth_ds.Icon("android" if pkg else "nav_switcher", size_dp=max(16, int(round(size_dp * 0.72))))
        pal = pth_design.palette(self.app.current_ds_theme())
        ic.set_color(pal["fg"])
        slot.append(ic.widget)

    def _resolve_title(self, pkg, app_id, raw_title):
        if pkg and hasattr(self.app, "_resolve_android_title"):
            try:
                return self.app._resolve_android_title(pkg, raw_title)
            except Exception:
                pass
        if pkg:
            return pth_android.display_name_for(pkg, raw_title or pkg)
        return str(raw_title or app_id or "").strip() or "Alkalmazás"

    def _monitor_dims(self):
        try:
            win = getattr(self.app, "win", None)
            if win is not None:
                disp = win.get_display()
                if disp is not None:
                    mons = disp.get_monitors()
                    if mons is not None and mons.get_n_items() > 0:
                        g = mons.get_item(0).get_geometry()
                        return int(g.width), int(g.height)
        except Exception:
            pass
        return 1280, 720

    def show_cover(self, app_key="", app_id="", pkg="", title="", texture=None,
                   preview_path=None, has_header=False, full_cover=False, is_pair=False,
                   action="exit", on_committed=None, header=None):
        """Megjeleníti a kilépési takaróréteget, majd commit után hívja az `on_committed` cb-t.

        `header`: a fejléc friss képe (textúra); nélküle a fejléc rajzolt mása látszik."""
        self._clear_timers()
        disp_title = self._resolve_title(pkg, app_id, title)
        gen = self.sm.begin(app_key=app_key, title=disp_title, action=action)
        pth_event_log.log_event("ui", "exit_cover", "app_exit", key=app_key, act=action,
                                pic=bool(texture or preview_path))

        if not self._layer_mode or self.win is None or os.environ.get("PTH_TEST"):
            if callable(on_committed):
                on_committed(gen)
            return gen

        board = getattr(self.app, "home_board", None)
        if board is not None:                   # a takarás alól már élő, friss Kezdőlap jöjjön elő
            board.about_to_show()
        self.set_theme(self.app.current_ds_theme())
        self.set_animations(bool((self.app.settings_dict().get("display") or {}).get("animations", True)))
        dock_px = pth_ds.dp(pth_design.SIZE["wb_height"])
        bar_px = pth_ds.dp(pth_design.SIZE["wm_bar"])
        self._set_bottom_margin(0 if full_cover else dock_px)

        tex = texture or load_texture_from_path(preview_path)
        if tex is not None and self.picture is not None:
            mw, mh = self._monitor_dims()
            use_hdr = should_show_exit_header(
                is_android=bool(has_header),
                is_pair=bool(is_pair),
                full_cover=bool(full_cover),
                tex_w=tex.get_width(),
                tex_h=tex.get_height(),
                mon_w=mw,
                mon_h=mh,
                dock_h=dock_px,
                bar_h=bar_px,
            )
            self.picture.set_paintable(tex)
            self.hdr_picture.set_paintable(header if use_hdr else None)
            self.hdr_picture.set_visible(use_hdr and header is not None)
            self.hdr_box.set_visible(use_hdr and header is None)
            if use_hdr and header is None:
                self._populate_icon_into(self.hdr_icon_slot, app_key, app_id, pkg, disp_title, 24)
                self.hdr_title.set_label(disp_title)
                fg = pth_design.palette(self.app.current_ds_theme())["fg"]
                for ic in self.hdr_icons:
                    ic.set_color(fg)
                for cell in self.hdr_linux:
                    cell.set_visible(not pkg)
            self.stack.set_visible_child_name("preview")
        else:
            if self.picture is not None:
                self.picture.set_paintable(None)
            self._populate_icon_into(self.fb_icon_slot, app_key, app_id, pkg, disp_title, 84)
            self.fb_title.set_label(disp_title)
            self.stack.set_visible_child_name("fallback")

        self.card.remove_css_class("is-exiting")
        self.win.set_visible(True)
        self.win.present()

        ms_to = max(400, int(round(self.sm.timeout_s * 1000.0)))
        self._timeout_tid = GLib.timeout_add(ms_to, self._on_timeout, gen)

        def _commit():
            self._commit_tid = 0
            if gen != self.sm.gen or self.sm.state != "covering":
                return False
            if callable(on_committed):
                on_committed(gen)
            return False

        self._commit_tid = GLib.timeout_add(COVER_COMMIT_MS, _commit)
        return gen

    def reveal(self, gen=None):
        """A mögöttes fejléc/ablak elrejtve; animált zsugorodás vagy azonnali közös eltűnés."""
        act = self.sm.begin_exit(gen=gen)
        if act["action"] != "animate_and_hide":
            return False
        cur_gen = act["gen"]
        if self._timeout_tid and GLib is not None:
            GLib.source_remove(self._timeout_tid)
            self._timeout_tid = 0
        if not self._layer_mode or self.win is None:
            self.sm.finish_exit(cur_gen)
            return False

        exit_ms = act["exit_ms"]
        if exit_ms <= 0:
            self._fade_tid = GLib.timeout_add(MIN_HIDE_COMMIT_MS, self._finish_hide, cur_gen)
            return True

        def _begin_anim():
            self._fade_tid = 0
            if cur_gen != self.sm.gen:
                return False
            self.card.add_css_class("is-exiting")
            self._fade_tid = GLib.timeout_add(exit_ms + 20, self._finish_hide, cur_gen)
            return False

        self._fade_tid = GLib.timeout_add(MIN_HIDE_COMMIT_MS, _begin_anim)
        return True

    def _finish_hide(self, gen):
        self._fade_tid = 0
        self.sm.finish_exit(gen)
        if gen != self.sm.gen:
            return False
        if self.card is not None:
            self.card.remove_css_class("is-exiting")
        if self.picture is not None:
            self.picture.set_paintable(None)
        if self.win is not None:
            self.win.set_visible(False)
        return False

    def _on_timeout(self, gen):
        self._timeout_tid = 0
        act = self.sm.on_timeout(gen)
        if act["action"] != "timeout":
            return False
        self._clear_timers()
        if self.card is not None:
            self.card.remove_css_class("is-exiting")
        if self.picture is not None:
            self.picture.set_paintable(None)
        if self.win is not None:
            self.win.set_visible(False)
        pth_event_log.log_event("ui", "exit_timeout", "app_exit", key=act["app_key"], act=act["action_name"])
        return False

    def cancel(self):
        """Azonnali megszakítás és elrejtés (pl. új app indításakor)."""
        was = self.sm.cancel()
        self._clear_timers()
        if self.card is not None:
            self.card.remove_css_class("is-exiting")
        if self.picture is not None:
            self.picture.set_paintable(None)
        if self.win is not None:
            self.win.set_visible(False)
        if was:
            pth_event_log.log_event("ui", "exit_cancel", "app_exit")
        return was

    def close(self):
        self.cancel()
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
