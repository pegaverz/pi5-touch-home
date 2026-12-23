#!/usr/bin/env python3
"""Pi5 Touch Home – láthatatlan szélső csíkok teljes képernyős ablak fölött.

Ha bármely ablak valódi (labwc) teljes képernyőben van, egy 2 px magas láthatatlan
OVERLAY sávot tesz a képernyő legaljára (gtk4-layer-shell, exclusive_zone=-1,
KeyboardMode.NONE). Amikor VNC-ről / egérrel a mutató a képernyő legaljára ér, az ablak
kilép a teljes képernyőből (`nav.py edge-mouse`). Érintőképernyős eseményre (`TOUCHSCREEN`)
és normál módban (amikor nincs fullscreen ablak) inaktív marad.

Teljes képernyős Chromiumnál a bal és a jobb szélen is van egy-egy csík, amely elnyeli az
érintést: a szélről behúzás ott csak a teljes képernyőből lép ki (nav.py), a Chromium a saját
húzós lépésével nem lapoz el közben.
"""
import os
import time

import event_log as pth_event_log
import settings as pth_settings
import toplevels as pth_toplevels

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    GLib = None
    Gtk = None
    pth_ds = None
    LS = None

HERE = os.path.dirname(os.path.abspath(__file__))
TRIGGER_COOLDOWN_S = 0.8


def has_fullscreen_window(windows):
    """Igaz, ha van látható, nem minimalizált, nem Launcher teljes képernyős ablak."""
    for w in windows or ():
        if w.get("minimized"):
            continue
        if pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title")):
            continue
        if w.get("fullscreen"):
            return True
    return False


def has_fullscreen_browser(windows):
    return has_fullscreen_window(w for w in windows or () if pth_toplevels.is_browser_app_id(w.get("app_id")))


def is_mouse_device(device):
    """Igaz, ha az esemény nem érintőképernyőtől származik (egér / VNC / érintőpad)."""
    if device is None or Gdk is None:
        return True
    try:
        return device.get_source() != Gdk.InputSource.TOUCHSCREEN
    except Exception:
        return True


class FullscreenEdgeWatch:
    """0% CPU-s Wayland figyelő + 2 px alsó hot-edge csík egérhez (VNC)."""

    def __init__(self, launcher):
        self.app = launcher
        self.win = None
        self.side_wins = []
        self._cli = None
        self._watch_id = 0
        self._active = False
        self._supported = False
        self._last_trigger = 0.0
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or not pth_ds.layer_shell_supported(LS):
            return
        if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
            return
        self._supported = True
        self._connect_toplevels()

    def _make_win(self):
        """Friss, láthatatlan alsó csík-ablak. Minden bekapcsoláskor újat épít: ha a régit
        a mutató alatt rejtettük el, a GTK annál a következő megjelenéskor nem kap
        belépési / mozgási eseményt (élesben minden második egeres kilépés elmaradt)."""
        try:
            win = Gtk.Window(
                application=self.app,
                decorated=False,
                css_classes=["ds", "ds-edge-win"],
            )
            win.set_hide_on_close(True)
            LS.init_for_window(win)
            LS.set_layer(win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(win, edge, True)
            LS.set_exclusive_zone(win, -1)
            LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
            LS.set_namespace(win, "pi5-touch-home-fs-edge")

            strip = Gtk.Box(height_request=2, hexpand=True)
            win.set_child(strip)

            motion = Gtk.EventControllerMotion()
            motion.connect("enter", self._on_pointer)
            motion.connect("motion", self._on_pointer)
            win.add_controller(motion)

            return win
        except Exception:
            return None

    def _make_side_wins(self):
        """Érintéselnyelő csík a bal és a jobb szélen (a Chromium ne kapja meg a szélről indított húzást)."""
        wins = []
        try:
            geo = Gdk.Display.get_default().get_monitors().get_item(0).get_geometry()
            for side in (LS.Edge.LEFT, LS.Edge.RIGHT):
                win = Gtk.Window(application=self.app, decorated=False, css_classes=["ds", "ds-edge-win"])
                LS.init_for_window(win)
                LS.set_layer(win, LS.Layer.OVERLAY)
                for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, side):
                    LS.set_anchor(win, edge, True)
                LS.set_exclusive_zone(win, -1)
                LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
                LS.set_namespace(win, "pi5-touch-home-fs-side")
                win.set_child(Gtk.Box(width_request=pth_toplevels.edge_guard_width(geo.width), vexpand=True))
                win.set_visible(True)
                wins.append(win)
        except Exception:
            pth_event_log.log_event("ui", "edge_guard", "fullscreen_edge", ok=False)
        return wins

    def _sync(self, windows):
        self._set_active(has_fullscreen_window(windows))
        want = self._supported and has_fullscreen_browser(windows)
        if want and not self.side_wins:
            self.side_wins = self._make_side_wins()
        elif not want:
            self._drop_side_wins()

    def _drop_side_wins(self):
        wins, self.side_wins = self.side_wins, []
        for win in wins:
            win.set_visible(False)
            win.destroy()

    def _connect_toplevels(self):
        if not self._supported or GLib is None:
            return
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=1.5)
        except OSError:
            return
        self._cli = cli
        self._sync(cli.snapshot())
        self._watch_id = GLib.io_add_watch(
            cli.sock.fileno(),
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self._on_wl_io,
        )

    def _on_wl_io(self, _fd, cond):
        if self._cli is None:
            self._watch_id = 0
            return False
        if cond & (GLib.IOCondition.HUP | GLib.IOCondition.ERR):
            self._cli.close_conn()
            self._cli = None
            self._watch_id = 0
            return False
        try:
            changed = self._cli.pump_nonblocking()
        except OSError:
            self._cli.close_conn()
            self._cli = None
            self._watch_id = 0
            return False
        if changed:
            self._sync(self._cli.snapshot())
        if self._cli.finished:
            self._cli.close_conn()
            self._cli = None
            self._watch_id = 0
            return False
        return True

    def _set_active(self, active):
        on = bool(active)
        if on == self._active:
            return
        self._active = on
        old, self.win = self.win, None
        if old is not None:
            try:
                old.set_visible(False)
                old.destroy()
            except Exception:
                pass
        if on and self._supported:
            self.win = self._make_win()
            if self.win is not None:
                self.win.set_visible(True)

    def stop(self):
        """Leállítja a Wayland figyelőt és bezárja az élcsík ablakát (tiszta leállítás)."""
        wid, self._watch_id = self._watch_id, 0
        if wid and GLib is not None:
            try:
                GLib.source_remove(wid)
            except Exception:
                pass
        cli, self._cli = self._cli, None
        if cli is not None:
            try:
                cli.close_conn()
            except Exception:
                pass
        self._set_active(False)
        self._drop_side_wins()

    def _on_pointer(self, ctl, _x, _y):
        if not self._active:
            return
        dev = ctl.get_current_event_device() if hasattr(ctl, "get_current_event_device") else None
        if not is_mouse_device(dev):
            return
        now = time.monotonic()
        if (now - self._last_trigger) < TRIGGER_COOLDOWN_S:
            return
        self._last_trigger = now
        # A csíkot nem rejtjük el a mutató alatt: a teljes képernyő tényleges vége (toplevel
        # esemény) szünteti meg, addig a TRIGGER_COOLDOWN_S véd az ismételt kiváltás ellen
        try:
            pth_settings.spawn_detached(
                ["python3", os.path.join(HERE, "nav.py"), "edge-mouse"],
            )
        except OSError:
            pass
