#!/usr/bin/env python3
"""Pi5 Touch Home – közös rendszer-pirula (toast).

Alul, az alsó navigációs sáv fölött megjelenő apró, áteresztő értesítés (érinteni csak akkor
lehet, ha a hívó műveletet ad hozzá, pl. „Képernyőkép mentve” → a kép megnyitása):
egyszerre egy üzenet, ~2 mp múlva magától eltűnik, nem takar ki gombot és nem vesz el fókuszt.
gtk4-layer-shell elérhetősége esetén OVERLAY rétegen, különben belső tartalékablakban fut.
"""
import os
import subprocess

import design as pth_design
import waybar_nav as pth_waybar_nav

try:
    import cairo
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    cairo = None
    GLib = None
    Gtk = None
    pth_ds = None
    LS = None

TOAST_DURATION_MS = 2200
TOAST_ACTION_MS = 5000      # koppintható üzenet: legyen idő odaérni
ANDROID_FIXED_UNAVAILABLE_MSG = "Android-appoknál nem elérhető"


def show_remote(message, timeout=2.0):
    """Üzenet küldése a futó Launcher `show-toast` akciójának D-Bus-on keresztül."""
    txt = str(message or "").strip()
    if not txt or os.environ.get("PTH_TEST"):
        return False
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            [
                "busctl", "--user", "call",
                "io.pi5touchhome.Launcher",
                "/io/pi5touchhome/Launcher",
                "org.gtk.Actions", "Activate",
                "sava{sv}", "show-toast", "1", "s", txt, "0",
            ],
            capture_output=True, text=True, timeout=timeout,
        )
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class SystemToast:
    """Egységes, apró rendszer-pirula az alsó navigációs sáv fölött."""

    def __init__(self, launcher):
        self.app = launcher
        self.win = None
        self.pill = None
        self.icon = None
        self.lbl = None
        self._tid = 0
        self._close_tid = 0
        self._anim_gen = 0
        self._layer_mode = False
        self._overlay_mode = False
        self._on_tap = None
        self._build()

    def _build(self):
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        self.pill = Gtk.Box(
            spacing=dp(8),
            css_classes=["ds-toast-pill"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.END,
        )
        self.pill.set_can_target(False)
        self.icon = pth_ds.Icon("beallitasok", size_dp=18)
        self.icon.widget.set_visible(False)
        self.lbl = pth_ds.label("", ("ds-toast-lbl",), xalign=0.5, ellipsize=False)
        self.pill.append(self.icon.widget)
        self.pill.append(self.lbl)
        tap = Gtk.GestureClick()
        tap.connect("pressed", lambda *_: pth_waybar_nav.note_toast_touch())
        tap.connect("released", self._tapped)
        self.pill.add_controller(tap)

        if pth_ds.layer_shell_supported(LS):
            win = Gtk.Window(
                application=self.app,
                title="Értesítés",
                decorated=False,
                css_classes=["ds", f"ds-{theme}", "ds-toast-win"],
            )
            win.set_can_focus(False)
            win.set_can_target(False)
            win.set_hide_on_close(True)
            try:
                LS.init_for_window(win)
                LS.set_layer(win, LS.Layer.OVERLAY)
                LS.set_anchor(win, LS.Edge.BOTTOM, True)
                LS.set_exclusive_zone(win, 0)
                LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
                LS.set_margin(win, LS.Edge.BOTTOM, dp(pth_design.SIZE["wb_height"]))
                LS.set_namespace(win, "pi5-touch-home-toast")
                self._layer_mode = True
                self.win = win
                self.win.set_child(self.pill)
                self.win.connect("map", self._apply_input_region)
                self.win.connect("realize", self._apply_input_region)
                self.win.set_visible(False)
            except Exception:
                win.destroy()
                self.win = None
                self._layer_mode = False

        if not self._layer_mode:
            # Tartalék: ha nincs layer-shell, a launcher belső overlay-én jelenik meg
            root_ov = getattr(self.app, "root_overlay", None)
            if root_ov is not None:
                self.pill.set_margin_bottom(dp(pth_design.SIZE["wb_height"]))
                self.pill.set_visible(False)
                root_ov.add_overlay(self.pill)
                self._overlay_mode = True
        self._paint_colors()

    def _tapped(self, *_):
        cb, self._on_tap = self._on_tap, None
        if cb is not None:
            self.hide(immediate=True)
            cb()

    def _apply_input_region(self, *_):
        """Művelet nélkül minden érintés átmegy rajta; művelettel a pirula fogadja."""
        if cairo is None or self.win is None:
            return
        surf = self.win.get_surface()
        if surf is not None and hasattr(surf, "set_input_region"):
            region = cairo.Region()
            if self._on_tap is not None:
                ok, r = self.pill.compute_bounds(self.win)
                if ok and r.get_width() > 0:
                    region = cairo.Region(cairo.RectangleInt(
                        int(r.get_x()), int(r.get_y()), int(r.get_width()), int(r.get_height())))
            surf.set_input_region(region)

    def _paint_colors(self):
        pal = pth_design.palette(
            self.app.current_ds_theme(),
            (self.app.settings_dict().get("display") or {}).get("accent")
            if hasattr(self.app, "settings_dict") else None,
        )
        if self.icon is not None:
            self.icon.set_color(pal["accent_mark"])

    def set_theme(self, ds_theme):
        target = self.win if self.win is not None else (self.pill if self._overlay_mode else None)
        if target is None:
            return
        for t in ("light", "dark"):
            pth_ds.set_class(target, f"ds-{t}", t == ds_theme)
        self._paint_colors()

    def set_animations(self, on):
        target = self.win if self.win is not None else (self.pill if self._overlay_mode else None)
        if target is not None:
            pth_ds.set_class(target, "no-anim", not bool(on))

    def show(self, message, icon_name=None, duration_ms=TOAST_DURATION_MS, on_tap=None):
        txt = str(message or "").strip()
        if not txt or (self.win is None and not self._overlay_mode):
            return
        if self._tid:
            GLib.source_remove(self._tid)
            self._tid = 0
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self._anim_gen += 1
        self.set_theme(self.app.current_ds_theme())
        self._on_tap = on_tap
        for w in (self.pill, self.win):
            if w is not None:
                w.set_can_target(on_tap is not None)
        self.lbl.set_label(txt)
        if icon_name:
            self.icon.set_name(icon_name)
            self.icon.widget.set_visible(True)
        else:
            self.icon.widget.set_visible(False)
        self._paint_colors()
        self.pill.remove_css_class("is-closing")
        self.pill.remove_css_class("is-open")
        if self.win is not None:
            self.win.set_visible(True)
        else:
            self.pill.set_visible(True)
        self.pill.add_css_class("is-open")
        self._apply_input_region()
        if on_tap is not None:              # a pirula mérete az első elrendezés után ismert
            GLib.timeout_add(80, lambda: (self._apply_input_region(), False)[1])
        if not os.environ.get("PTH_DEMO_TOAST"):
            self._tid = GLib.timeout_add(max(600, int(duration_ms)), self._hide)

    def _hide(self):
        self._tid = 0
        self.hide(immediate=False)
        return False

    def hide(self, immediate=False):
        if self._tid:
            GLib.source_remove(self._tid)
            self._tid = 0
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self._anim_gen += 1
        gen = self._anim_gen
        target = self.win if self.win is not None else (self.pill if self._overlay_mode else None)
        no_anim = target is None or target.has_css_class("no-anim")
        is_vis = (self.win.get_visible() if self.win is not None else (self.pill.get_visible() if self.pill is not None else False))
        if self.pill is not None:
            self.pill.remove_css_class("is-open")
        if immediate or not is_vis or no_anim or self.pill is None:
            if self.pill is not None:
                self.pill.remove_css_class("is-closing")
                if self._overlay_mode:
                    self.pill.set_visible(False)
            if self.win is not None:
                self.win.set_visible(False)
            return
        self.pill.add_css_class("is-closing")

        def finish():
            self._close_tid = 0
            if gen == self._anim_gen:
                if self.pill is not None:
                    self.pill.remove_css_class("is-closing")
                    if self._overlay_mode:
                        self.pill.set_visible(False)
                if self.win is not None:
                    self.win.set_visible(False)
            return False

        self._close_tid = GLib.timeout_add(pth_design.MOTION["toast_out"] + 20, finish)
