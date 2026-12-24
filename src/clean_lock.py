#!/usr/bin/env python3
"""Pi5 Touch Home – teljes képernyős takarítási zár (30 mp, gtk4-layer-shell OVERLAY).

Külön folyamatként fut az OVERLAY rétegen (`exclusive_zone = -1`, `KeyboardMode.EXCLUSIVE`):
lefedi az alsó sávot, az ablakfejléceket és a teljes képernyős Androidot is, és minden érintést
és billentyűt elnyel. Ha a folyamat összeomlik vagy leáll, a Wayland felület magától eltűnik,
így az érintés soha nem maradhat letiltva.
"""
import argparse
import ctypes
import ctypes.util
import os
import sys


def _preload_layer_shell():
    """Betölti a libgtk4-layer-shell.so.0-t a GTK/Wayland inicializálás előtt."""
    if os.environ.get("PTH_TEST") and os.environ.get("PTH_NO_LAYER_PRELOAD"):
        return
    for name in ("libgtk4-layer-shell.so.0", ctypes.util.find_library("gtk4-layer-shell")):
        if not name:
            continue
        try:
            ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
            return
        except OSError:
            continue


_preload_layer_shell()

import gi  # noqa: E402
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS  # noqa: E402
except Exception:
    LS = None

import announce as pth_announce  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import edge_glow as pth_edge_glow  # noqa: E402
import theme as pth_theme  # noqa: E402


def parse_args(argv):
    ap = argparse.ArgumentParser(description="Pi5 Touch Home takarítási zár")
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--theme", choices=("light", "dark"), default="dark")
    ap.add_argument("--accent", default=pth_theme.DEFAULT_ACCENT)
    ap.add_argument("--ui-scale", type=float, default=2.0 / 3.0)
    return ap.parse_args(argv)


class CleanLockApp(Gtk.Application):
    def __init__(self, opts):
        super().__init__(application_id="io.pi5touchhome.CleanLock")
        self.opts = opts
        self.left = max(1, int(opts.seconds))
        self.total = self.left
        self.win = None
        self.bar = None
        self.count_lbl = None
        self._tid = 0

    def do_activate(self):
        pth_edge_glow.note_clean_lock()
        pth_ds.init(self.opts.ui_scale)
        prov = Gtk.CssProvider()
        prov.load_from_string(pth_design.build_css(self.opts.ui_scale, self.opts.accent))
        disp = Gdk.Display.get_default()
        if disp is not None:
            Gtk.StyleContext.add_provider_for_display(
                disp, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.win = Gtk.Window(
            application=self,
            title="Képernyő tisztítása",
            decorated=False,
            css_classes=["ds", f"ds-{self.opts.theme}", "ds-clean"],
        )

        ls_ok = False
        if pth_ds.layer_shell_supported(LS):
            try:
                LS.init_for_window(self.win)
                LS.set_layer(self.win, LS.Layer.OVERLAY)
                for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                    LS.set_anchor(self.win, edge, True)
                LS.set_exclusive_zone(self.win, -1)
                LS.set_keyboard_mode(self.win, LS.KeyboardMode.EXCLUSIVE)
                LS.set_namespace(self.win, "pi5-touch-home-clean")
                ls_ok = True
            except Exception:
                ls_ok = False
        if not ls_ok:
            self.win.fullscreen()

        # Minden érintés és billentyű elnyelése
        key_ctl = Gtk.EventControllerKey()
        key_ctl.connect("key-pressed", lambda *_: True)
        self.win.add_controller(key_ctl)

        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            css_classes=["ds", f"ds-{self.opts.theme}", "ds-clean"],
            hexpand=True,
            vexpand=True,
        )
        click_ctl = Gtk.GestureClick()
        click_ctl.connect("pressed", lambda g, *_: g.set_state(Gtk.EventSequenceState.CLAIMED))
        box.add_controller(click_ctl)

        inner = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=pth_ds.dp(14),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            vexpand=True,
        )
        ic = pth_ds.Icon("qs_clean", size_dp=48)
        pal = pth_design.palette(self.opts.theme, self.opts.accent)
        ic.set_color(pal["accent_mark"])
        ic.widget.set_halign(Gtk.Align.CENTER)
        inner.append(ic.widget)

        inner.append(pth_ds.label("Képernyő tisztítása", ("ds-title",), xalign=0.5, ellipsize=False))
        inner.append(pth_ds.label(
            "Az érintés most zárolva van, nyugodtan letörölheted.",
            ("ds-row-sub",), xalign=0.5, ellipsize=False))

        self.bar = pth_ds.Progress(self.total)
        self.bar.widget.set_size_request(pth_ds.dp(560), -1)
        inner.append(self.bar.widget)

        self.count_lbl = pth_ds.label(str(self.left), ("ds-value-big",), xalign=0.5, ellipsize=False)
        inner.append(self.count_lbl)
        inner.append(pth_ds.label(
            "másodperc múlva magától felold", ("ds-row-sub",), xalign=0.5, ellipsize=False))

        box.append(inner)
        self.win.set_child(box)
        # A kint lévő bemondás szövege a zár fölött is látsszon (érinteni nem lehet)
        self.win.connect("map", lambda *_: GLib.timeout_add(120, lambda: (pth_announce.send("raise"), False)[1]))
        self.win.present()
        self._paint()
        self._tid = GLib.timeout_add_seconds(1, self._tick)

    def _paint(self):
        self.count_lbl.set_label(str(self.left))
        self.bar.set_steps(self.left, self.total)

    def _tick(self):
        self.left -= 1
        if self.left <= 0:
            self._tid = 0
            if self.win is not None:
                self.win.close()
            self.quit()
            return False
        self._paint()
        return True


def main(argv=None):
    opts = parse_args(sys.argv[1:] if argv is None else argv)
    app = CleanLockApp(opts)
    return app.run(None)


if __name__ == "__main__":
    sys.exit(main())
