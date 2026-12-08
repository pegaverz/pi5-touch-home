#!/usr/bin/env python3
"""Pi5 Touch Home – ideiglenes Appváltó (futó ablakok listája).

Tiszta, moduláris komponens: a későbbi Opus körben a kártyás áttekintőre
cserélhető a toplevels.py és a waybar érintése nélkül.

GTK nélküli rész (clean_app_label, build_window_entries, find_matching_tile)
közvetlenül importálható és unittesztelhető.
"""
import os

import running_apps as pth_running
import settings as pth_settings
import toplevels as pth_toplevels

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402
    import app_icons as pth_app_icons  # noqa: E402
    import design as pth_design  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import waybar_nav as pth_waybar_nav  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    Gio = None
    GLib = None
    Gtk = None
    pth_app_icons = None
    pth_design = None
    pth_ds = None
    pth_waybar_nav = None

APP_LABELS = {
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "google-chrome": "Böngésző",
    "org.gnome.nautilus": "Fájlok",
    "nautilus": "Fájlok",
    "org.gnome.console": "Konzol",
    "kgx": "Konzol",
    "org.gnome.calculator": "Számológép",
    "gnome-calculator": "Számológép",
    "org.gnome.texteditor": "Szövegszerkesztő",
    "gnome-text-editor": "Szövegszerkesztő",
    "org.gnome.loupe": "Képek",
    "loupe": "Képek",
    "org.gnome.papers": "Dokumentumok",
    "papers": "Dokumentumok",
    "mpv": "Videólejátszó",
    "waydroid": "Android",
}


def clean_app_label(app_id, title="", matched_tile=None, minimized=False, active=False):
    """Olvasható magyar másodlagos címke egy futó ablakhoz."""
    parts = []
    if matched_tile and matched_tile.get("name"):
        parts.append(str(matched_tile["name"]))
    else:
        aid = str(app_id or "").strip().lower()
        if aid in APP_LABELS:
            parts.append(APP_LABELS[aid])
        elif pth_toplevels.is_android_app_id(aid):
            parts.append("Android")
        elif aid.startswith("chrome-"):
            parts.append("Webalkalmazás")
        elif aid:
            parts.append(str(app_id).strip())
        elif title:
            parts.append("Alkalmazás")
    if active:
        parts.append("Előtérben")
    elif minimized:
        parts.append("Háttérben")
    return " · ".join(parts)


def find_matching_tile(win, cfg):
    """Megkeresi a futó ablakhoz tartozó kitűzött csempét (ikonhoz/névhez)."""
    cfg = cfg or {}
    tiles = cfg.get("tiles") or []
    one = [(str(win.get("app_id") or ""), str(win.get("title") or ""))]
    for t in tiles:
        if pth_running.is_tile_running(t, cfg, one):
            return t
    return None


def build_window_entries(windows, cfg=None):
    """Előállítja az Appváltó sorait (kiszűrve a Launchert, aktív ablakkal elöl)."""
    cfg = cfg or {}
    out = []
    for w in pth_toplevels.sort_windows(windows or ()):
        aid = str(w.get("app_id") or "").strip()
        title = str(w.get("title") or "").strip()
        if pth_toplevels.is_ignored_window(aid, title):
            continue
        tile = find_matching_tile(w, cfg)
        display_title = title or (tile.get("name") if tile else "") or APP_LABELS.get(aid.lower()) or aid or "Ablak"
        sub = clean_app_label(
            aid,
            title=display_title,
            matched_tile=tile,
            minimized=bool(w.get("minimized")),
            active=bool(w.get("active")),
        )
        out.append({
            "id": w.get("id"),
            "app_id": aid,
            "title": display_title,
            "subtitle": sub,
            "active": bool(w.get("active")),
            "minimized": bool(w.get("minimized")),
            "tile": tile,
        })
    return out


class AppSwitcher:
    """Egyszerű, dizájnrendszeres ideiglenes Appváltó ablak."""

    def __init__(self, launcher):
        self.app = launcher
        self.visible = False
        self.win = None
        self._build()

    def _build(self):
        dp = pth_ds.dp
        S = pth_design.SIZE
        theme = self.app.current_ds_theme()
        self.win = Gtk.Window(
            application=self.app,
            title="Appváltó",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-switcher-win"],
        )
        self.win.set_hide_on_close(True)
        self.win.connect("close-request", self._on_close_req)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.win.add_controller(keys)

        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            css_classes=["ds", f"ds-{theme}", "ds-modal-backdrop"],
        )
        click = Gtk.GestureClick()
        click.connect("released", self._on_scrim_click)
        self.backdrop.add_controller(click)

        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(12),
            css_classes=["ds-switcher-panel"],
            halign=Gtk.Align.START,
            valign=Gtk.Align.END,
            vexpand=True,
            width_request=dp(S["switcher_w"]),
        )
        head = Gtk.Box(spacing=dp(12), valign=Gtk.Align.CENTER)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2), hexpand=True)
        self.title_lbl = pth_ds.label("Futó alkalmazások", ("ds-modal-title",), xalign=0.0, ellipsize=False)
        self.count_lbl = pth_ds.label("", ("ds-switcher-sub",), xalign=0.0, ellipsize=False)
        title_box.append(self.title_lbl)
        title_box.append(self.count_lbl)
        head.append(title_box)

        self.close_hdr_btn = Gtk.Button(css_classes=["ds-switcher-close"], valign=Gtk.Align.CENTER)
        self.close_hdr_icon = pth_ds.Icon("nav_close", size_dp=20)
        self.close_hdr_btn.set_child(self.close_hdr_icon.widget)
        self.close_hdr_btn.connect("clicked", lambda *_: self.close())
        head.append(self.close_hdr_btn)
        self.panel.append(head)

        self.scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            max_content_height=dp(420),
            css_classes=["ds-switcher-scroll"],
        )
        self.scroll.set_kinetic_scrolling(True)
        self.plate = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(S["plate_gap"]),
            css_classes=["ds-plate"],
        )
        self.scroll.set_child(self.plate)
        self.panel.append(self.scroll)

        self.empty_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(6),
            css_classes=["ds-switcher-empty"],
            halign=Gtk.Align.CENTER,
        )
        self.empty_title = pth_ds.label("Nincs futó alkalmazás", ("ds-row-title", "ds-strong"),
                                          xalign=0.5, ellipsize=False)
        self.empty_sub = pth_ds.label(
            "Nyiss meg egy alkalmazást a Kezdőlapról vagy az Összes appból.",
            ("ds-switcher-sub",),
            xalign=0.5,
            wrap=True,
        )
        self.empty_box.append(self.empty_title)
        self.empty_box.append(self.empty_sub)
        self.empty_box.set_visible(False)
        self.panel.append(self.empty_box)

        self.backdrop.append(self.panel)
        self.win.set_child(self.backdrop)
        self.win.set_visible(False)
        self._paint_colors()

    def _on_close_req(self, *_):
        self.close()
        return True

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _on_scrim_click(self, _gesture, _n, x, y):
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.close()

    def _paint_colors(self):
        theme = self.app.current_ds_theme()
        accent = (self.app.settings_dict().get("display") or {}).get("accent")
        pal = pth_design.palette(theme, accent)
        self.close_hdr_icon.set_color(pal["fg"])
        for ic in getattr(self, "_row_close_icons", ()):
            ic.set_color(pal["fg"])

    def set_theme(self, ds_theme):
        for target in (self.win, self.backdrop):
            if target is not None:
                for t in ("light", "dark"):
                    pth_ds.set_class(target, f"ds-{t}", t == ds_theme)
        self._paint_colors()

    def set_animations(self, on):
        for target in (self.win, self.backdrop):
            if target is not None:
                pth_ds.set_class(target, "no-anim", not bool(on))

    def is_visible(self):
        return bool(self.visible)

    def _resolve_icon_widget(self, entry, icon_dp):
        dp = pth_ds.dp
        px = dp(icon_dp)
        tile = entry.get("tile")
        aid = entry.get("app_id") or ""
        tmgr = getattr(self.app, "tiles_mgr", None)
        if tile is not None and tmgr is not None:
            return tmgr.build_tile_badge(tile, icon_dp, async_fetch=False)
        if Gio is not None and aid:
            cand_ids = [aid + ".desktop", aid]
            # Egyes GTK/GNOME appoknál (pl. kgx ↔ org.gnome.Console) a desktop név eltér
            alias_map = {
                "kgx": "org.gnome.Console.desktop",
                "nautilus": "org.gnome.Nautilus.desktop",
                "gnome-calculator": "org.gnome.Calculator.desktop",
                "gnome-text-editor": "org.gnome.TextEditor.desktop",
                "loupe": "org.gnome.Loupe.desktop",
                "papers": "org.gnome.Papers.desktop",
            }
            if aid.lower() in alias_map:
                cand_ids.insert(0, alias_map[aid.lower()])
            for cand in cand_ids:
                try:
                    info = Gio.DesktopAppInfo.new(cand)
                except Exception:
                    info = None
                if info is not None and tmgr is not None:
                    syn_tile = {"type": "app", "desktop_id": info.get_id() or cand, "name": entry["title"]}
                    return tmgr.build_tile_badge(syn_tile, icon_dp, async_fetch=False)
                if info is not None and info.get_icon() is not None:
                    img = Gtk.Image.new_from_gicon(info.get_icon())
                    img.set_pixel_size(px)
                    img.set_size_request(px, px)
                    return img
        if aid.lower() in ("chromium", "chromium-browser", "google-chrome") and tmgr is not None:
            return tmgr.build_tile_badge({"type": "browser", "name": entry["title"]}, icon_dp, async_fetch=False)
        if pth_toplevels.is_android_app_id(aid):
            ic_name = "android"
        elif aid.startswith("chrome-"):
            ic_name = "app_browser"
        else:
            ic_name = "nav_switcher"
        frame = pth_ds.dock_frame_box(px, extra_css=("is-neutral",))
        ic = pth_ds.Icon(ic_name, size_dp=max(18, round(icon_dp * 0.65)))
        pal = pth_design.palette(
            self.app.current_ds_theme(),
            (self.app.settings_dict().get("display") or {}).get("accent"),
        )
        ic.set_color(pal["glass_fg"])
        pth_ds.center_in_frame(frame, ic.widget)
        return frame

    def _populate(self):
        dp = pth_ds.dp
        S = pth_design.SIZE
        ch = self.plate.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            self.plate.remove(ch)
            ch = nxt
        self._row_close_icons = []

        wins = pth_toplevels.list_windows()
        entries = build_window_entries(wins, self.app.settings_dict())
        n = len(entries)
        self.count_lbl.set_label(
            f"{n} nyitott ablak" if n > 0 else "Nincs nyitott alkalmazásablak"
        )
        self.scroll.set_visible(n > 0)
        self.empty_box.set_visible(n == 0)
        pal = pth_design.palette(
            self.app.current_ds_theme(),
            (self.app.settings_dict().get("display") or {}).get("accent"),
        )

        for e in entries:
            row = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=dp(8),
                css_classes=["ds-switcher-row"],
                valign=Gtk.Align.CENTER,
            )
            btn = Gtk.Button(css_classes=["ds-switcher-row-btn"], hexpand=True)
            inner = Gtk.Box(spacing=dp(12), valign=Gtk.Align.CENTER)
            inner.append(self._resolve_icon_widget(e, S["switcher_icon"]))

            txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2),
                          hexpand=True, valign=Gtk.Align.CENTER)
            t_lbl = pth_ds.label(e["title"], ("ds-switcher-title",), xalign=0.0)
            s_css = ["ds-switcher-sub"] + (["ds-switcher-badge-active"] if e["active"] else [])
            s_lbl = pth_ds.label(e["subtitle"], s_css, xalign=0.0)
            txt.append(t_lbl)
            txt.append(s_lbl)
            inner.append(txt)
            btn.set_child(inner)
            btn.connect("clicked", lambda *_a, ent=e: self._on_pick(ent))
            row.append(btn)

            close_btn = Gtk.Button(css_classes=["ds-switcher-close"], valign=Gtk.Align.CENTER)
            c_ic = pth_ds.Icon("nav_close", size_dp=18)
            c_ic.set_color(pal["fg"])
            self._row_close_icons.append(c_ic)
            close_btn.set_child(c_ic.widget)
            close_btn.connect("clicked", lambda *_a, ent=e: self._on_close_entry(ent))
            row.append(close_btn)

            self.plate.append(row)

    def _on_pick(self, entry):
        self.close()
        pth_toplevels.activate_window(entry)

    def _on_close_entry(self, entry):
        pth_toplevels.close_window(entry)

        def after_close():
            if not self.visible:
                return False
            if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
                # Tesztben PTH_TEST_TOPLEVELS statikus – azonnal frissítünk / zárunk
                self.close()
                return False
            wins = pth_toplevels.list_windows()
            if not build_window_entries(wins, self.app.settings_dict()):
                self.close()
            else:
                self._populate()
            return False

        GLib.timeout_add(140, after_close)

    def apply_nav_align(self, align=None):
        """A panel vízszintes igazítása a választott navigációs gombcsoporthoz (alul, a sáv fölött)."""
        if self.panel is None:
            return
        dp = pth_ds.dp
        if align not in ("left", "center", "right"):
            align = self.app.current_nav_align() if hasattr(self.app, "current_nav_align") else "left"
        if align == "center":
            self.panel.set_halign(Gtk.Align.CENTER)
            self.panel.set_margin_start(0)
            self.panel.set_margin_end(0)
        elif align == "right":
            self.panel.set_halign(Gtk.Align.END)
            self.panel.set_margin_start(0)
            self.panel.set_margin_end(0)
        else:
            self.panel.set_halign(Gtk.Align.START)
            self.panel.set_margin_start(0)
            self.panel.set_margin_end(0)

    def open(self):
        self.set_theme(self.app.current_ds_theme())
        self.apply_nav_align()
        self.visible = True
        self._populate()
        self.backdrop.remove_css_class("is-open")
        size = os.environ.get("PTH_SIZE")
        if size and "x" in size:
            w, h = (int(v) for v in size.split("x"))
            self.win.set_default_size(w, h)
        else:
            self.win.maximize()
        self.win.set_visible(True)
        self.win.present()
        self.backdrop.add_css_class("is-open")
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()

    def close(self):
        self.visible = False
        self.backdrop.remove_css_class("is-open")
        if self.win is not None:
            self.win.set_visible(False)
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()

    def toggle(self):
        if self.visible:
            self.close()
        else:
            self.open()
