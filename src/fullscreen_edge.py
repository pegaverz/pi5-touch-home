#!/usr/bin/env python3
"""Pi5 Touch Home – láthatatlan szélső csíkok, amelyek elnyelik a szélről indított érintést.

A szélmozdulatokat a lisgd közvetlenül a kijelzőről olvassa, ezért ezeket a csíkok nem zavarják; az app
viszont nem kapja meg őket (gtk4-layer-shell OVERLAY, exclusive_zone=-1, KeyboardMode.NONE):
- teljes képernyőn mind a négy szélen: a Chromium ne lapozzon a saját húzásával, az Android ne hozza
  elő közben a saját sávjait;
- előtérben lévő Android-appnál a két oldalon, a fejléc alatt: a szélhúzás a Vissza, az app közben ne
  nyissa ki az oldalsó menüjét, és a kéthasábos appban ne a bal hasáb kapja meg a fókuszt (onnan a
  Vissza hatástalan). Nyitott Android-billentyűzetnél csak annak a tetejéig: az app az érintésre maga
  csukná be a billentyűzetet, és a Vissza már az oldalról lépne el.
- teljes méretű linuxos ablaknál a fejléc címe fölött, vékonyan: a felső szélről lehúzott ujj ne rántsa el az
  ablakot a fejlécénél fogva. A csík alatt a cím húzható, a fejléc gombjait nem takarja.
A saját billentyűzet alatt csak a felső csík marad: a két oldalon akkor az osk_proxy csíkjai állnak.

Gesztusok módban (`nav_mode.py`) a két szélen mindig van egy pár képpontos csík az egérnek (VNC): onnan befelé húzva Vissza.
Az ujj mozdulatát továbbra is a lisgd látja, a csíkok az érintésre nem csinálnak semmit.

Teljes képernyőn az alsó csík legalsó sorára vitt egér (VNC) is kilép (`nav.py edge-mouse`); érintésre
(`TOUCHSCREEN`) ez nem történik meg. Csík csak ezekben az állapotokban van.
"""
import math
import os
import threading
import time

import bar_touch as pth_bar_touch
import design as pth_design
import edge_glow as pth_edge_glow
import event_log as pth_event_log
import fullscreen_watch as pth_fs
import nav as pth_nav
import settings as pth_settings
import toplevels as pth_toplevels
import waybar_nav as pth_waybar_nav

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

HERE = os.path.dirname(os.path.abspath(__file__))
TRIGGER_COOLDOWN_S = 0.8
TITLE_DP = 12     # a címsor fölötti csík
MOUSE_PX = 2      # az alsó csíknak ennyi sora lépteti ki az egeret, és ilyen széles a két szélen az egér Vissza-csíkja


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


SIDES = ("left", "right")


def wanted_strips(windows, sw, sh, bar_h, dock_h, ime_top=0, own_osk=False, title=None):
    """A kellő csíkok: {szél: (vastagság, felső hely, magasság)}; a magasság None: a teljes él. `title`: a teljes méretű
    ablak címe fölötti csík (vastagság, bal hely, jobb hely)."""
    w = pth_toplevels.edge_guard_width(sw)
    if has_fullscreen_window(windows):
        return dict.fromkeys(("top",) if own_osk else (*SIDES, "top", "bottom"), (w, 0, None))
    front = pth_toplevels.active_window(windows)
    if own_osk or not front:
        return {}
    if not pth_toplevels.is_android_app_id(front.get("app_id")):
        return {"title": title} if title and front.get("maximized") else {}
    # Osztott nézetben Android-app nem lehet, ezért mindkét szél az övé
    return dict.fromkeys(SIDES, (w, bar_h, (ime_top if bar_h < ime_top < sh else sh - dock_h) - bar_h))


def with_mouse_strips(strips, sh, dock_h):
    """A két szél keskeny csíkja az egérnek ott, ahol amúgy nincs csík."""
    full = "bottom" in strips
    return {**{side: (MOUSE_PX, 0, None if full else sh - dock_h) for side in SIDES}, **strips}


def mouse_back(side, dx, dy, k=1.0):
    """Vissza-e az egér húzása a `side` szélről; ugyanaz az út és dőlés, mint ujjal. `k`: egy egység képpontban."""
    inward = dx if side == "left" else -dx
    return inward >= pth_bar_touch.GESTURE_MIN * k and abs(math.degrees(math.atan2(dy, inward))) <= pth_edge_glow.GESTURE_DEG


def is_mouse_device(device):
    """Igaz, ha az esemény nem érintőképernyőtől származik (egér / VNC / érintőpad)."""
    if device is None or Gdk is None:
        return True
    try:
        return device.get_source() != Gdk.InputSource.TOUCHSCREEN
    except Exception:
        return True


class FullscreenEdgeWatch:
    """0% CPU-s Wayland- és állapotfájl-figyelő + a szélső csíkok."""

    _over = _made_over = None       # ami a csíkok fölé nyílhat; változásakor a csíkok újra legfelülre kerülnek

    def __init__(self, launcher):
        self.app = launcher
        self.strips = {}        # szél -> ablak
        self._want = {}
        self._cli = None
        self._watch_id = 0
        self._retry_id = 0
        self._stopped = False
        self._monitor = None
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
        try:
            self._monitor = Gio.File.new_for_path(pth_fs.state_path()).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            self._monitor.connect("changed", lambda *_a: self.sync())
        except GLib.Error:
            self._monitor = None

    def _make_title_strip(self, thick, left, right):
        win = self._new_strip(LS.Layer.TOP)
        for e, margin in (("top", 0), ("left", left), ("right", right)):
            LS.set_anchor(win, getattr(LS.Edge, e.upper()), True)
            LS.set_margin(win, getattr(LS.Edge, e.upper()), margin)
        win.set_child(Gtk.Box(height_request=thick, hexpand=True))
        win.set_visible(True)
        return win

    def _new_strip(self, layer):
        win = Gtk.Window(application=self.app, decorated=False, css_classes=["ds", "ds-edge-win"])
        LS.init_for_window(win)
        LS.set_layer(win, layer)
        LS.set_exclusive_zone(win, -1)
        LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
        LS.set_namespace(win, "pi5-touch-home-fs-edge")
        return win

    def _make_strip(self, edge, thick, top, height):
        """Friss, láthatatlan csík. Minden bekapcsoláskor új: ha a régit a mutató alatt rejtettük el,
        a GTK a következő megjelenéskor nem ad belépési / mozgási eseményt."""
        win = self._new_strip(LS.Layer.OVERLAY)
        ends = SIDES if edge in ("top", "bottom") else (("top",) if height else ("top", "bottom"))
        for e in (edge, *ends):
            LS.set_anchor(win, getattr(LS.Edge, e.upper()), True)
        LS.set_margin(win, LS.Edge.TOP, top)
        if edge in SIDES:
            win.set_child(Gtk.Box(width_request=thick, height_request=height or -1, vexpand=not height))
        else:
            win.set_child(Gtk.Box(height_request=thick, hexpand=True))
        if edge in SIDES and self._mouse_mode():
            drag = Gtk.GestureDrag(button=1)
            drag.connect("drag-end", self._on_mouse_drag, edge)
            win.add_controller(drag)
        if edge == "bottom":
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", self._on_pointer, thick)
            motion.connect("motion", self._on_pointer, thick)
            win.add_controller(motion)
        win.set_visible(True)
        return win

    def sync(self):
        if self._cli is None:
            return
        try:
            geo = Gdk.Display.get_default().get_monitors().get_item(0).get_geometry()
        except AttributeError:
            return          # a kijelző épp nincs meg (pl. felbontásváltás közben)
        m = pth_design.wm_metrics(pth_ds.current_ui_scale())
        slot = m["btn_w"] + m["gap"]
        want = wanted_strips(
            self._cli.snapshot(), geo.width, geo.height,
            pth_ds.dp(pth_design.SIZE["wm_bar"]), pth_ds.dp(pth_design.SIZE["wb_height"]),
            pth_fs.read_state()["ime_top"], own_osk=bool(getattr(self.app, "_osk_visible", False)),
            title=(pth_ds.dp(TITLE_DP), m["pad_x"] + slot, m["pad_x"] + 6 * slot),
        )
        self._over = None
        if self._mouse_mode():
            want = with_mouse_strips(want, geo.height, pth_ds.dp(pth_design.SIZE["wb_height"]))
            self._over = self._overlays()
        self._show(want)

    def _mouse_mode(self):
        nav = getattr(self.app, "nav_mode", None)
        return nav is not None and nav.on is True

    def _overlays(self):
        """Mi van most a csíkok fölött: a később nyíló panel eltakarná őket az egér elől."""
        opened = [n for n in ("app_switcher", "quick_settings", "home_panel", "apps_panel")
                  if getattr(self.app, n, None) is not None and getattr(self.app, n).is_visible()]
        return (*opened, bool(getattr(self.app, "_osk_visible", False)))

    def restack(self):
        """Panel nyílt vagy csukódott: az egér csíkjai újra fölé kerülnek. Csak Gesztusok módban van dolga."""
        if self._cli is not None and self._mouse_mode() and self._overlays() != self._made_over:
            GLib.idle_add(lambda: (self.sync(), False)[1])

    def _on_mouse_drag(self, gesture, dx, dy, side):
        if not is_mouse_device(gesture.get_current_event_device()):
            return
        try:
            k = Gdk.Display.get_default().get_monitors().get_item(0).get_geometry().height / 720.0
        except AttributeError:
            return
        if mouse_back(side, dx, dy, k) and not pth_waybar_nav.frame_swallows_touch() and not pth_edge_glow.clean_locked():
            threading.Thread(target=pth_nav.go_back, kwargs={"source": "mouse"}, name="mouse-back", daemon=True).start()

    def _show(self, want):
        if want == self._want and self._over == self._made_over:
            return
        self._want, self._made_over = want, self._over
        old, self.strips = self.strips, {}
        for win in old.values():
            win.set_visible(False)
            win.destroy()
        for edge, spec in want.items():
            try:
                self.strips[edge] = self._make_title_strip(*spec) if edge == "title" else self._make_strip(edge, *spec)
            except Exception:
                pth_event_log.log_event("ui", "edge_guard", "fullscreen_edge", ok=False, edge=edge)

    def _schedule_reconnect(self, delay_s):
        if getattr(self, "_stopped", False) or getattr(self, "_retry_id", 0) or GLib is None:
            return
        self._retry_id = GLib.timeout_add_seconds(delay_s, self._reconnect)

    def _reconnect(self):
        self._retry_id = 0
        if not getattr(self, "_stopped", False) and self._cli is None:
            self._connect_toplevels()
        return False

    def _drop_conn(self, delay_s=2):
        if self._cli is not None:
            try:
                self._cli.close_conn()
            except Exception:
                pass
            self._cli = None
        self._watch_id = 0
        self._show({})
        self._schedule_reconnect(delay_s)

    def _connect_toplevels(self):
        if not self._supported or getattr(self, "_stopped", False) or GLib is None:
            return
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=1.5)
        except OSError:
            try:
                cli.close_conn()
            except Exception:
                pass
            self._schedule_reconnect(5)
            return
        self._cli = cli
        self.sync()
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
            self._drop_conn(2)
            return False
        try:
            changed = self._cli.pump_nonblocking()
        except OSError:
            self._drop_conn(2)
            return False
        if changed:
            self.sync()
        if self._cli.finished:
            self._drop_conn(2)
            return False
        return True

    def stop(self):
        """Leállítja a Wayland figyelőt és bezárja az élcsík ablakát (tiszta leállítás)."""
        self._stopped = True
        rid, self._retry_id = getattr(self, "_retry_id", 0), 0
        if rid and GLib is not None:
            try:
                GLib.source_remove(rid)
            except Exception:
                pass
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
        if self._monitor is not None:
            self._monitor.cancel()
            self._monitor = None
        self._show({})

    def _on_pointer(self, ctl, _x, y, thick):
        if "bottom" not in self.strips or y < thick - MOUSE_PX:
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
