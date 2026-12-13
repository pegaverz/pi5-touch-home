#!/usr/bin/env python3
"""Pi5 Touch Home – dedikált fejléc Android (Waydroid) ablakokhoz fix módban.

Amikor az `android.fixed_window` beállítás be van kapcsolva, a labwc a Waydroid
ablakot dekoráció nélkül (`serverDecoration="no"`), fix pozícióval és teljes
használható mérettel (`MoveTo` + `ResizeTo`) jeleníti meg. Ez a modul adja a
felül megjelenő, 44 dp magas `gtk4-layer-shell` fejlécet kizárólag akkor, amikor
Android ablak van előtérben (nem teljes képernyőben):
  - Bal oldalon: alkalmazás ikonja + neve
  - Jobb oldalon: csak Teljes képernyő (⛶) + üres véletlen-érintés-elleni rés + Bezárás (X)

Kicsinyítés, átméretezés és osztott nézet gomb nem jelenik meg. A `Layer.TOP` és
`exclusive_zone=0` miatt sosem méretez át más ablakokat és nem veszi el a fókuszt.
"""
import os
import threading

import android as pth_android
import design as pth_design
import toplevels as pth_toplevels

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402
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
    Pango = None
    pth_ds = None
    LS = None


def should_show_header(fixed_enabled, windows, switcher_open=False):
    """Tiszta döntés: látszódjon-e az Android-fejléc az aktuális ablakállapotban."""
    if not fixed_enabled or switcher_open:
        return False
    w = pth_toplevels.active_window(windows or ())
    if not w:
        return False
    if w.get("minimized") or w.get("fullscreen"):
        return False
    return bool(pth_toplevels.is_android_app_id(w.get("app_id")))


def header_info(win, active_pkg="", cfg=None):
    """Visszaadja az Android-ablak fejlécéhez tartozó {"app_id", "package", "title"} adatokat."""
    aid = str((win or {}).get("app_id") or "").strip()
    low = aid.lower()
    pkg = ""
    if low.startswith("waydroid."):
        pkg = aid.split(".", 1)[1].strip()
    elif low == "waydroid":
        pkg = str(active_pkg or "").strip()

    title = str((win or {}).get("title") or "").strip()
    if not title or title.lower() == "waydroid":
        if pkg:
            title = pth_android.display_name_for(pkg, pkg)
        else:
            title = "Android"

    if pkg and cfg:
        for t in (cfg.get("tiles") or []):
            if t.get("type") == "android" and str(t.get("package") or "").strip() == pkg:
                if t.get("name") and (not title or title == pkg):
                    title = str(t["name"])
                break

    if pkg and title == pkg:
        dp = os.path.join(pth_android._user_home(), ".local/share/applications", f"waydroid.{pkg}.desktop")
        try:
            with open(dp, encoding="utf-8", errors="replace") as f:
                in_entry = False
                for ln in f:
                    s = ln.strip()
                    if s.startswith("["):
                        in_entry = (s == "[Desktop Entry]")
                        continue
                    if in_entry and s.startswith("Name="):
                        nm = s.split("=", 1)[1].strip()
                        if nm:
                            title = pth_android.display_name_for(pkg, nm)
                        break
        except OSError:
            pass

    return {"app_id": aid, "package": pkg, "title": title}


def build_header_css(ui_scale, theme_name="dark", accent=None):
    """A labwc `pi5-touch-home` aktív fejléccel megegyező GTK4 CSS az Android-fejléchez."""
    if pth_design is None:
        return ""
    pal = pth_design.palette("light" if theme_name == "light" else "dark", accent)
    met = pth_design.wm_metrics(ui_scale)
    font_px = max(12, round(15 * pth_design.dp_factor(ui_scale)))
    return f"""
.ds-android-hdr-win {{
    background: transparent;
}}
.ds-android-hdr {{
    background: {pal["wm_active_bg"]};
    border-top: {met["border"]}px solid {pal["wm_active_border"]};
    border-left: {met["border"]}px solid {pal["wm_active_border"]};
    border-right: {met["border"]}px solid {pal["wm_active_border"]};
    border-bottom: none;
    padding-left: {met["pad_x"]}px;
    padding-right: {met["pad_x"]}px;
    min-height: {met["bar"]}px;
}}
.ds-android-hdr-title {{
    font-family: "Ubuntu Sans", sans-serif;
    font-size: {font_px}px;
    font-weight: 600;
    color: {pal["wm_fg"]};
}}
.ds-android-hdr-btn {{
    min-width: {met["btn_w"]}px;
    min-height: {met["btn_h"]}px;
    padding: 0;
    margin: 0;
    background: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
    outline: none;
}}
.ds-android-hdr-btn:hover,
.ds-android-hdr-btn:focus,
.ds-android-hdr-btn:active {{
    background: transparent;
    box-shadow: none;
}}
.ds-android-hdr-gap {{
    min-width: {met["btn_w"]}px;
    min-height: {met["btn_h"]}px;
}}
"""


class AndroidHeader:
    """Fix módú Android-ablakok felső fejléce (gtk4-layer-shell Layer.TOP)."""

    def __init__(self, launcher):
        self.app = launcher
        self.win = None
        self.visible = False
        self._enabled = False
        self._layer_mode = False
        self._cli = None
        self._watch_id = 0
        self._retry_id = 0
        self._active_win = None
        self._last_icon_key = None
        self._css_prov = None
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or pth_design is None:
            return
        if not pth_ds.layer_shell_supported(LS):
            return
        dp = pth_ds.dp
        ui_scale = getattr(self.app, "ui_scale", 2 / 3)
        met = pth_design.wm_metrics(ui_scale)

        self.win = Gtk.Window(
            application=self.app,
            title="AndroidFejlec",
            decorated=False,
            css_classes=["ds-android-hdr-win"],
        )
        self.win.set_hide_on_close(True)
        self.win.set_size_request(-1, met["bar"])
        self.win.set_default_size(-1, met["bar"])

        try:
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.TOP)
            for edge in (LS.Edge.TOP, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_anchor(self.win, LS.Edge.BOTTOM, False)
            LS.set_exclusive_zone(self.win, 0)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
            LS.set_namespace(self.win, "pi5-touch-home-android-header")
            self._layer_mode = True
        except Exception:
            self._layer_mode = False
            self.win = None
            return

        self._css_prov = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._css_prov,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2,
        )

        self.bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=dp(8),
            valign=Gtk.Align.CENTER,
            hexpand=True,
            css_classes=["ds-android-hdr"],
        )
        self.bar.set_size_request(-1, met["bar"])

        self.icon_slot = Gtk.Box(valign=Gtk.Align.CENTER)
        self.bar.append(self.icon_slot)

        self.title_lbl = Gtk.Label(
            label="Android",
            xalign=0.0,
            hexpand=True,
            css_classes=["ds-android-hdr-title"],
        )
        if Pango is not None:
            self.title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.bar.append(self.title_lbl)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=met["gap"],
                          valign=Gtk.Align.CENTER)
        glyph_dp = pth_design.SIZE["wm_glyph"]

        self.fs_btn = Gtk.Button(css_classes=["ds-android-hdr-btn"], valign=Gtk.Align.CENTER)
        self.fs_btn.set_can_focus(False)
        self.fs_icon = pth_ds.Icon("win_fullscreen", size_dp=glyph_dp)
        self.fs_btn.set_child(self.fs_icon.widget)
        self.fs_btn.connect("clicked", self._on_fullscreen)
        btn_box.append(self.fs_btn)

        gap = Gtk.Box(css_classes=["ds-android-hdr-gap"])
        btn_box.append(gap)

        self.close_btn = Gtk.Button(css_classes=["ds-android-hdr-btn"], valign=Gtk.Align.CENTER)
        self.close_btn.set_can_focus(False)
        self.close_icon = pth_ds.Icon("win_close", size_dp=glyph_dp)
        self.close_btn.set_child(self.close_icon.widget)
        self.close_btn.connect("clicked", self._on_close)
        btn_box.append(self.close_btn)

        self.bar.append(btn_box)
        self.win.set_child(self.bar)
        self.win.set_visible(False)
        self._paint_colors()

    def _paint_colors(self):
        if self.win is None or pth_design is None:
            return
        theme = self.app.current_ds_theme()
        accent = (self.app.settings_dict().get("display") or {}).get("accent")
        ui_scale = getattr(self.app, "ui_scale", 2 / 3)
        pal = pth_design.palette(theme, accent)
        css = build_header_css(ui_scale, theme, accent)
        if self._css_prov is not None and css:
            self._css_prov.load_from_data(css.encode("utf-8"))
        self.fs_icon.set_color(pal["wm_fg"])
        self.close_icon.set_color(pal["wm_fg"])

    def set_theme(self, _ds_theme=None):
        self._paint_colors()

    def _update_content(self, win):
        cfg = self.app.settings_dict() if hasattr(self.app, "settings_dict") else {}
        rt_pkg = (pth_android.get_runtime_state() or {}).get("package") or ""
        info = header_info(win, active_pkg=rt_pkg, cfg=cfg)
        self.title_lbl.set_label(info["title"])
        icon_key = (info["app_id"], info["package"])
        if icon_key == self._last_icon_key:
            return
        self._last_icon_key = icon_key
        ch = self.icon_slot.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            self.icon_slot.remove(ch)
            ch = nxt
        dp = pth_ds.dp
        sz = dp(22)
        pkg = info["package"]
        path = pth_android.resolve_app_icon_path(pkg) if pkg else None
        if path and os.path.isfile(path):
            img = Gtk.Image.new_from_file(path)
            img.set_pixel_size(sz)
            img.set_size_request(sz, sz)
            self.icon_slot.append(img)
        else:
            ic = pth_ds.Icon("android", size_dp=20)
            pal = pth_design.palette(
                self.app.current_ds_theme(),
                (cfg.get("display") or {}).get("accent"),
            )
            ic.set_color(pal["wm_fg"])
            self.icon_slot.append(ic.widget)

    def _on_fullscreen(self, *_):
        w = self._active_win
        if self.win is not None:
            self.win.set_visible(False)
            self.visible = False
        try:
            import fullscreen_watch as pth_fs
            st = pth_fs.read_state()
            st["suppressed"] = False
            st["auto"] = False
            pth_fs.write_state(st)
        except Exception:
            pass
        if w is not None and self._cli is not None:
            try:
                self._cli.set_fullscreen(w["id"], on=True)
                return
            except Exception:
                pass
        # Tartalék: ha nincs élő kliens handle
        threading.Thread(
            target=lambda: pth_toplevels.set_window_fullscreen(w, on=True) if w else None,
            daemon=True,
        ).start()

    def _on_close(self, *_):
        w = self._active_win
        if self.win is not None:
            self.win.set_visible(False)
            self.visible = False

        def work():
            pth_android.close_active()
            if w is not None:
                pth_toplevels.close_window(w)

        threading.Thread(target=work, daemon=True).start()

    def _start_watch(self):
        if self._cli is not None or not os.environ.get("WAYLAND_DISPLAY") or os.environ.get("PTH_TEST"):
            return
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=1.5)
        except OSError:
            cli.close_conn()
            self._schedule_retry()
            return
        self._cli = cli
        self._watch_id = GLib.io_add_watch(
            cli.sock.fileno(),
            GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
            self._on_wl_event,
        )

    def _stop_watch(self):
        if self._retry_id:
            GLib.source_remove(self._retry_id)
            self._retry_id = 0
        if self._watch_id:
            GLib.source_remove(self._watch_id)
            self._watch_id = 0
        if self._cli is not None:
            self._cli.close_conn()
            self._cli = None

    def _schedule_retry(self):
        if self._retry_id or not self._enabled or GLib is None:
            return

        def retry():
            self._retry_id = 0
            if self._enabled:
                self._start_watch()
                self.refresh()
            return False

        self._retry_id = GLib.timeout_add_seconds(2, retry)

    def _on_wl_event(self, _fd, cond):
        if self._cli is None:
            self._watch_id = 0
            return False
        changed = False
        if cond & GLib.IO_IN:
            try:
                changed = self._cli.pump_nonblocking()
            except OSError:
                self._cli.finished = True
        if (cond & (GLib.IO_HUP | GLib.IO_ERR)) or self._cli.finished:
            self._watch_id = 0
            self._cli.close_conn()
            self._cli = None
            self.refresh()
            self._schedule_retry()
            return False
        if changed:
            self.refresh()
        return True

    def sync_enabled(self):
        """Szinkronizálja a figyelőt az `android.fixed_window` beállítással."""
        if not self._layer_mode or self.win is None:
            return
        cfg = self.app.settings_dict() if hasattr(self.app, "settings_dict") else {}
        enabled = bool((cfg.get("android") or {}).get("fixed_window", False))
        self._enabled = enabled
        if enabled:
            self._start_watch()
            self.refresh()
        else:
            self._stop_watch()
            self.win.set_visible(False)
            self.visible = False

    def refresh(self):
        if not self._layer_mode or self.win is None:
            return
        sw = getattr(self.app, "app_switcher", None)
        sw_open = bool(sw and sw.is_visible() and (sw.win is None or sw.win.is_active()))
        wins = self._cli.snapshot() if self._cli is not None else pth_toplevels.list_windows()
        show = should_show_header(self._enabled, wins, switcher_open=sw_open)
        if not show:
            self._active_win = None
            if self.visible:
                self.win.set_visible(False)
                self.visible = False
            return
        w = pth_toplevels.active_window(wins)
        self._active_win = w
        self._update_content(w)
        if not self.visible:
            self.win.set_visible(True)
            self.visible = True

    def close(self):
        self._enabled = False
        self._stop_watch()
        if self.win is not None:
            self.win.set_visible(False)
            self.visible = False
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
