#!/usr/bin/env python3
"""Pi5 Touch Home – a Képkeret felülete és vezérlője (GTK). A logika: photo_frame.py."""
import os
import random
import threading
import time

import android as pth_android
import android_setup as pth_android_setup
import android_sleep as pth_android_sleep
import event_log as pth_event_log
import idle_watch as pth_idle_watch
import photo_frame as core
import render_gl as pth_render_gl
import toplevels as pth_toplevels
import waybar_nav as pth_waybar_nav

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import ds as pth_ds  # noqa: E402
try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS  # noqa: E402
except (ImportError, ValueError):
    LS = None

INK = "#f8fafb"
SLIDE_LAG = 0.7          # csúszásnál a régi kép ennyiszer lassabban megy ki
TOUCH_HOLD_MAX_S = 2.0   # ennyi ideig várunk az érintés felengedésére
MOUSE_HOLD_S = 0.7
MOVE_PX = 6              # ennél kisebb egérmozdulat még nem használat


def _ease(t):
    """Lágyan induló és érkező 0–1 menet."""
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


class _Photo:
    """Egy mutatott kép: textúra, animáció és a lassú nagyítás iránya."""

    def __init__(self, tex, kind, zoom_in, life_s, zoom):
        self.tex = tex
        self.kind = kind
        self.zoom_in = zoom_in
        self.life_s = max(1.0, life_s)
        self.zoom = zoom
        self.t0 = time.monotonic()

    def scale(self, now):
        if self.kind != "zoom":
            return 1.0
        t = min(1.0, (now - self.t0) / self.life_s)
        return 1.0 + self.zoom * (t if self.zoom_in else 1.0 - t)


class PhotoCanvas(Gtk.Widget):
    """A képek rajzolása a videokártyával: egy vagy átmenet közben két textúra."""

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self.cur = None
        self.nxt = None
        self.progress = 0.0

    def _draw(self, snapshot, photo, now, w, h, dx=0.0):
        s = photo.scale(now)
        rect = Graphene.Rect().init((w - w * s) / 2 + dx, (h - h * s) / 2, w * s, h * s)
        snapshot.append_texture(photo.tex, rect)

    def do_snapshot(self, snapshot):
        w, h = float(self.get_width()), float(self.get_height())
        if w <= 0 or h <= 0:
            return
        now = time.monotonic()
        snapshot.push_clip(Graphene.Rect().init(0, 0, w, h))
        cur, nxt, p = self.cur, self.nxt, _ease(self.progress)
        slide = nxt is not None and nxt.kind == "slide"
        if cur is not None:
            self._draw(snapshot, cur, now, w, h, -w * SLIDE_LAG * p if slide else 0.0)
        if slide:
            self._draw(snapshot, nxt, now, w, h, w * (1.0 - p))
        elif nxt is not None:
            snapshot.push_opacity(p)
            self._draw(snapshot, nxt, now, w, h)
            snapshot.pop()
        snapshot.pop()


class Shade(Gtk.Widget):
    """Sötétítés a szöveg sarkában, egyetlen kis textúrából."""

    SIZE = (160, 90)

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        w, h = self.SIZE
        self._tex = [Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED,
                                           GLib.Bytes.new(core.shade_pixels(w, h, right)), w * 4)
                     for right in (False, True)]
        self.right = False

    def do_snapshot(self, snapshot):
        snapshot.append_texture(self._tex[self.right], Graphene.Rect().init(
            0, 0, self.get_width(), self.get_height()))


class FrameInfo:
    """Óra, dátum, időjárás, valamint futó időzítőnél és háttérzenénél egy-egy kis sor."""

    def __init__(self, app, show_clock):
        self.app = app
        self.show_clock = bool(show_clock)
        self.side = "left"
        dp = pth_ds.dp
        self.widget = Gtk.Overlay(hexpand=True, vexpand=True, can_target=False)
        self.shade = Shade()
        self.widget.set_child(self.shade)
        pad = Gtk.Box(css_classes=["ds", "ds-frame-info"], hexpand=True, vexpand=True)
        self.widget.add_overlay(pad)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                           halign=Gtk.Align.START, valign=Gtk.Align.END, spacing=dp(2))
        pad.append(self.box)

        self.chips = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(4),
                             margin_bottom=dp(4))
        self.timer_row, self.timer_lbl = self._chip("frame_timer", ("ds-frame-chip", "is-num"))
        self.media_row, self.media_lbl = self._chip("app_music", ("ds-frame-chip",))
        self.box.append(self.chips)

        self.clock = pth_ds.label("", ("ds-home-clock",), ellipsize=False)
        self.box.append(self.clock)
        self.line = Gtk.Box(spacing=dp(16))
        self.date = pth_ds.label("", ("ds-value-big",), ellipsize=False)
        self.wx_box = Gtk.Box(spacing=dp(6))
        self.wx_icon = pth_ds.Icon("weather_partly", size_dp=30)
        self.wx_icon.set_color(INK)
        self.wx_temp = pth_ds.label("", ("ds-value-big",), ellipsize=False)
        self.wx_box.append(self.wx_icon.widget)
        self.wx_box.append(self.wx_temp)
        self.line.append(self.date)
        self.line.append(self.wx_box)
        self.box.append(self.line)
        for w in (self.clock, self.line):
            w.set_visible(self.show_clock)
        self.sync()

    def _chip(self, icon, css):
        row = Gtk.Box(spacing=pth_ds.dp(8))
        ic = pth_ds.Icon(icon, size_dp=20)
        ic.set_color(INK)
        lbl = Gtk.Label(css_classes=list(css), xalign=0.0, max_width_chars=44)
        lbl.set_ellipsize(3)   # Pango.EllipsizeMode.END
        row.append(ic.widget)
        row.append(lbl)
        row.set_visible(False)
        self.chips.append(row)
        return row, lbl

    @staticmethod
    def _set(lbl, text):
        if lbl.get_label() != text:
            lbl.set_label(text)

    def sync(self):
        """A Kezdőlap már kiszámolt szövegeit veszi át; csak változáskor rajzol újra."""
        app = self.app
        if self.show_clock:
            self._set(self.clock, getattr(app, "_last_clock", None) or "")
            self._set(self.date, getattr(app, "_last_date", None) or "")
            wx = (getattr(app, "_wx_data", None) or {}).get("current")
            if self.wx_box.get_visible() != bool(wx):
                self.wx_box.set_visible(bool(wx))
            if wx:
                self.wx_icon.set_name(wx["icon"])
                self._set(self.wx_temp, f"{wx['temp']}°")
        left = getattr(app, "_last_tleft", None) if getattr(app, "timer_end", None) else None
        self._set(self.timer_lbl, left or "")
        self.timer_row.set_visible(bool(left))
        snap = app.mpris.active() if getattr(app, "mpris", None) is not None else None
        title = ""
        if snap and snap.get("playing"):
            title = " – ".join(t for t in (snap.get("artist"), snap.get("title")) if t)
        self._set(self.media_lbl, title)
        self.media_row.set_visible(bool(title))
        self.widget.set_visible(self.show_clock or bool(left) or bool(title))

    def flip(self):
        self.side = "right" if self.side == "left" else "left"
        end = self.side == "right"
        align = Gtk.Align.END if end else Gtk.Align.START
        self.box.set_halign(align)
        for w in (self.line, self.chips, self.timer_row, self.media_row):
            w.set_halign(align)
        self.clock.set_xalign(1.0 if end else 0.0)
        self.shade.right = end
        self.shade.queue_draw()


class FrameView:
    """A kitett képkeret: ablak, képváltás, animációk. Bezárás után eldobjuk."""

    def __init__(self, app, source, size, cfg, animations, first, on_input, on_gone):
        self.app = app
        self.source = source
        self.size = size
        self.interval = float(cfg["interval_s"])
        self.anim = bool(animations)
        self.kinds = core.animation_sequence(cfg["animation"], self.anim)
        self.on_input = on_input
        self.on_gone = on_gone
        self.closing = False
        self.stats = {"photos": 1, "frames": 0}
        self._rng = random.Random()  # noqa: S311  # szövegsarok és nagyítás iránya, nem biztonsági cél
        self._flip_in = self._rng.randint(3, 5)
        self._zoom_in = self._rng.random() < 0.5
        self._due = 0
        self._zoom_src = 0
        self._ready = None
        self._waiting = False
        self._held = False
        self._by_mouse = False
        self._first_xy = None

        self.canvas = PhotoCanvas()
        self.canvas.cur = self._photo(first)
        self.info = FrameInfo(app, cfg["clock"])
        self.root = Gtk.Overlay(hexpand=True, vexpand=True)
        self.root.set_child(self.canvas)
        self.root.add_overlay(self.info.widget)
        self.win = self._window()
        self.win.set_child(self.root)
        self.root.set_opacity(0.0 if self.anim else 1.0)
        self.win.set_visible(True)
        self.win.set_cursor(Gdk.Cursor.new_from_name("none", None))
        if self.anim:
            self._animate(core.FADE_IN_S, lambda t: self.root.set_opacity(_ease(t)), self._arrived)
        else:
            self._arrived()

    def _window(self):
        win = Gtk.Window(application=self.app, title="Képkeret", decorated=False,
                         css_classes=["ds", "ds-dark", "ds-frame-win"])
        LS.init_for_window(win)
        LS.set_layer(win, LS.Layer.OVERLAY)
        for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
            LS.set_anchor(win, edge, True)
        LS.set_exclusive_zone(win, -1)
        # Billentyű se jusson az alatta lévő appnak: az első leütés is csak kilép
        LS.set_keyboard_mode(win, LS.KeyboardMode.EXCLUSIVE)
        LS.set_namespace(win, "pi5-touch-home-frame")
        ctl = Gtk.EventControllerLegacy(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        ctl.connect("event", self._on_event)
        win.add_controller(ctl)
        return win

    # ------------------------------------------------------------ bemenet
    def _on_event(self, ctl, _ev):
        # A jelzés paramétere PyGObject alatt None: az eseményt a vezérlőtől kell elkérni
        ev = ctl.get_current_event()
        t = ev.get_event_type()
        E = Gdk.EventType
        if t in (E.TOUCH_BEGIN, E.BUTTON_PRESS):
            self._held = True
        elif t in (E.TOUCH_END, E.TOUCH_CANCEL, E.BUTTON_RELEASE):
            self._held = False
        elif t == E.MOTION_NOTIFY:
            self._by_mouse = True
            ok, x, y = ev.get_position()
            if not ok:
                return True
            if self._first_xy is None:
                self._first_xy = (x, y)
            if abs(x - self._first_xy[0]) + abs(y - self._first_xy[1]) < MOVE_PX:
                return True
        elif t not in (E.KEY_PRESS, E.SCROLL, E.TOUCH_UPDATE):
            return False
        if not self.closing:
            self.on_input()
        return True

    # ------------------------------------------------------------ képek
    def _photo(self, data):
        w, h = self.size
        tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(data), w * 3)
        self._zoom_in = not self._zoom_in
        return _Photo(tex, next(self.kinds), self._zoom_in,
                      self.interval + 2 * core.TRANSITION_S, core.zoom_range(self.interval))

    def _arrived(self):
        """A mostani kép kint van: időzítjük a következőt, és háttérben elkészítjük."""
        if self.closing:
            return
        self._zoom_start()
        self._due = GLib.timeout_add(int(self.interval * 1000), self._on_due)
        self._preload()

    def _preload(self):
        self._ready = None

        def work():
            data = self.source.load(*self.size, cancelled=lambda: self.closing)
            GLib.idle_add(done, data)

        def done(data):
            if self.closing:
                return False
            if data is None:                       # átmeneti hiba: a mostani kép marad
                GLib.timeout_add_seconds(core.RETRY_S, lambda: (
                    None if self.closing else self._preload(), False)[1])
                return False
            self._ready = data
            if self._waiting:
                self._swap()
            return False

        threading.Thread(target=work, daemon=True).start()

    def _on_due(self):
        self._due = 0
        if self._ready is None:
            self._waiting = True
        else:
            self._swap()
        return False

    def _swap(self):
        self._waiting = False
        data, self._ready = self._ready, None
        c = self.canvas
        c.nxt, c.progress = self._photo(data), 0.0
        self.stats["photos"] += 1
        self._flip_in -= 1
        flip = self._flip_in <= 0
        if flip:
            self._flip_in = self._rng.randint(3, 5)
        if c.nxt.kind == "cut":
            if flip:
                self.info.flip()
            self._landed()
            return
        self._zoom_stop()
        state = {"flip": flip}

        def step(t):
            c.progress = t
            c.queue_draw()
            if flip:                                # a szöveg elhalványul, átül, visszajön
                self.info.widget.set_opacity(abs(1.0 - 2.0 * t))
                if t >= 0.5 and state["flip"]:
                    state["flip"] = False
                    self.info.flip()

        self._animate(core.TRANSITION_S, step, self._landed)

    def _landed(self):
        c = self.canvas
        c.cur, c.nxt, c.progress = c.nxt, None, 0.0
        self.info.widget.set_opacity(1.0)
        c.queue_draw()
        self._arrived()

    # ------------------------------------------------------------ mozgás
    def _animate(self, seconds, step, done):
        """Képernyő-ütemű menet 0-tól 1-ig; csak a mozgás idejére kér képkockákat."""
        t0 = time.monotonic()

        def tick(_w, _clk):
            t = (time.monotonic() - t0) / seconds
            self.stats["frames"] += 1
            if self.closing and done != self._gone:
                return False
            step(min(1.0, t))
            if t < 1.0:
                return True
            done()
            return False

        self.root.add_tick_callback(tick)

    def _zoom_start(self):
        self._zoom_stop()
        if self.canvas.cur.kind != "zoom":
            return
        fps = core.zoom_fps(*self.size, self.interval, gpu=pth_render_gl.is_gpu())

        def beat():
            self.stats["frames"] += 1
            self.canvas.queue_draw()
            return True

        self._zoom_src = GLib.timeout_add(1000 // fps, beat)

    def _zoom_stop(self):
        if self._zoom_src:
            GLib.source_remove(self._zoom_src)
            self._zoom_src = 0

    # ------------------------------------------------------------ bezárás
    def close(self, immediate=False):
        if self.closing:
            return
        self.closing = True
        self._zoom_stop()
        if self._due:
            GLib.source_remove(self._due)
            self._due = 0
        self._closed_at = time.monotonic()
        a0 = self.root.get_opacity()
        if immediate or not self.anim:
            self._gone()
        else:
            self._animate(core.FADE_OUT_S,
                          lambda t: self.root.set_opacity(a0 * (1.0 - _ease(t))), self._gone)

    def _gone(self):
        """Az ablak az ujj felengedéséig (láthatatlanul) megmarad, hogy alatta semmi ne süljön el.
        Az egér előbb mozdul, és csak aztán kattint: ott az ébresztő kattintást is megvárja."""
        age = time.monotonic() - self._closed_at
        if (self._held and age < TOUCH_HOLD_MAX_S) or (self._by_mouse and age < MOUSE_HOLD_S):
            self.root.set_opacity(0.0)
            GLib.timeout_add(40, lambda: (self._gone(), False)[1])
            return
        self.win.set_visible(False)
        self.win.destroy()
        self.canvas.cur = self.canvas.nxt = None
        self._ready = None
        self.on_gone()


class PhotoFrame:
    """Mikor jöjjön és menjen a képkeret (a launcher egyetlen példánya)."""

    def __init__(self, app, m):
        self.app = app
        self.m = m
        self.view = None
        self.source = core.PhotoSource()
        self._idle = None
        self._idle_src = 0
        self._retry_src = 0
        self._watch_src = 0
        self._loading = 0          # az épp futó indítás sorszáma
        self._gen = 0
        self._playing_at = None    # ebben a tétlenségben mikor láttunk utoljára lejátszást
        self._hold_until = 0.0
        self._by_input = False     # érintés zárta be: csak újabb tétlenség indíthatja
        self._was_playing = False
        self._check_busy = False
        self._last_check = 0.0
        self._last_reason = None
        pth_ds.MODAL_LISTENERS.append(self._on_modal)
        pth_waybar_nav.write_frame_state(False)

    # ------------------------------------------------------------ tétlenség
    def start_watching(self):
        """Feliratkozás a kompozitor tétlenségi jelzéseire (induláskor és beállításváltáskor)."""
        if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
            return
        self._cancel_retry()
        if self._idle is None:
            self._idle = pth_idle_watch.IdleWatch(self._on_idle)
        if self._idle.sock is None and not self._connect():
            return
        cfg = self.m.SETTINGS
        for name in ("home", "app", "awake"):
            self._idle.unwatch(name)
        if core.frame_config(cfg)["enabled"]:
            home_s, app_s = core.idle_seconds(cfg)
            self._idle.watch("home", home_s * 1000)
            self._idle.watch("app", app_s * 1000)
            self._idle.watch("awake", core.AWAKE_MS, kind="awake")

    def _connect(self):
        try:
            if not self._idle.connect():
                self._log("idle_unsupported")
                return False
        except OSError:
            GLib.timeout_add_seconds(5, lambda: (self.start_watching(), False)[1])
            return False
        self._idle_src = GLib.io_add_watch(self._idle.sock.fileno(), GLib.PRIORITY_DEFAULT,
                                           GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_io)
        return True

    def _on_io(self, _fd, _cond):
        if self._idle.pump():
            return True
        self._idle_src = 0
        self._idle.close()
        GLib.timeout_add_seconds(5, lambda: (self.start_watching(), False)[1])
        return False

    def _on_idle(self, name, idle):
        if name == "wake":
            if not idle:
                self._on_wake()
        elif name == "awake":
            # Ha érintés váltotta ki, a „wake” jelzés közben már bezárta: ezért nézzük kicsit később
            GLib.timeout_add(300, lambda: (self._check_playing(), False)[1])
        elif idle:
            self._consider()
        else:
            self._cancel_retry()
            self._playing_at = None
            self._hold_until = 0.0
            self._last_reason = None
            if self.view is None:
                self._gen += 1             # a betöltés alatti érintés is használat

    def _on_wake(self):
        """Bemenet jött. A bemondás feliratának szóló érintés nem zárja be a képkeretet."""
        card = getattr(self.app, "announce", None)
        if card is None or not card.is_open():
            self.close("input")
            return

        def later():
            if not card.took_touch():
                self.close("input")
            return False
        GLib.timeout_add(150, later)       # a felirat a saját érintését kicsit később kapja meg

    def _is_idle(self, name):
        return bool(self._idle is not None and self._idle.idle.get(name))

    # ------------------------------------------------------------ állapot
    def _front_apps(self):
        wins = getattr(self.app, "_toplevel_monitor_wins", None)
        if wins is None:
            return None
        return core.visible_apps(wins, pth_toplevels.is_ignored_window)

    def _state(self):
        app, m = self.app, self.m
        page = app.stack.get_visible_child_name()
        up = getattr(app, "updates_panel", None)
        fr = getattr(app, "settings_frame", None)
        andr = fr.impl("android") if fr is not None else None
        clean = getattr(fr, "_clean_proc", None)
        return {
            "first_run": page == "first_run",
            "updating": bool(up is not None and (up.app_running or up.running))
            or core.update_running(),
            "android_setup": bool(getattr(andr, "_deleting", False)) or pth_android_setup.is_active(),
            "trial": bool(app.ask_trial) or os.path.exists(m.DISPLAY_TRIAL)
            or os.path.exists(m.CLOCK_TRIAL),
            "clean_lock": page == "clean" or (clean is not None and clean.poll() is None),
            "power_menu": app.power_menu.visible,
            "question": page == "ask" or pth_ds.any_modal_open(),
            "home_panel": app.home_panel_open(),
            "alarm": bool(app.alarm_on),
            "arranging": app.home_board is not None and app.home_board.arranging,
            "launching": any(c is not None and c.is_active()
                             for c in (getattr(app, "android_splash", None),
                                       getattr(app, "app_exit", None))),
            "enabled": core.frame_config(m.SETTINGS)["enabled"],
        }

    def _query_playing(self, apps, done):
        """done(True | False | None): szól-e a látszó app. Alvó Androidot nem ébreszt."""
        linux = [a for a in apps if not pth_toplevels.is_android_app_id(a)]
        media = self.app.mpris.active() if getattr(self.app, "mpris", None) is not None else None
        if linux and (not self._is_idle("awake") or core.player_is_front(media, linux)):
            done(True)
            return
        if len(linux) == len(apps):
            done(False)
            return

        def work():
            st = pth_android_sleep.read_cgroup_waydroid_state()
            if st in ("FROZEN", "STOPPED"):
                res = False
            elif st == "RUNNING":
                res = {"playing": True, "idle": False}.get(pth_android.playback_state())
            else:
                res = None
            GLib.idle_add(lambda: (done(res), False)[1])

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ indulás
    def _cancel_retry(self):
        if self._retry_src:
            GLib.source_remove(self._retry_src)
            self._retry_src = 0

    def _retry(self, seconds, reason):
        self._cancel_retry()
        if reason != self._last_reason:
            self._last_reason = reason
            self._log("frame_wait", reason=reason)

        def again():
            self._retry_src = 0
            self._consider()
            return False

        self._retry_src = GLib.timeout_add_seconds(max(1, int(seconds)), again)

    def _consider(self):
        """Tétlen a gép: elindulhat-e most? Ha valami akadályozza, később újra megnézi."""
        if self.view is not None or self._loading:
            return
        if not self._is_idle("home") and not self._is_idle("app"):
            return
        now = time.monotonic()
        apps = self._front_apps()
        if apps is None:                   # még nincs ablaklista: nem tudni, mi van elöl
            self._retry(core.RETRY_S, "unknown")
            return
        place = "app" if apps else "home"
        if not self._is_idle(place):
            return                         # az app hosszabb ideje még nem telt le
        if now < self._hold_until:
            self._retry(self._hold_until - now, "hold")
            return
        st = dict(self._state(), place=place, playing=False)
        reason = core.start_block(st)
        if reason:
            if reason != "disabled":
                self._retry(core.RETRY_S, reason)
            return
        if place == "home":
            self._load(manual=False)
            return
        gen = self._gen

        def decided(playing):
            if gen != self._gen or self.view is not None or self._loading:
                return
            block = core.start_block(dict(st, playing=playing))
            t = time.monotonic()
            if playing is not False:
                self._playing_at = t
            if block:
                self._retry(core.PLAYING_RETRY_S, block)
            elif self._playing_at is not None and t - self._playing_at < core.QUIET_AFTER_PLAYING_S:
                self._retry(core.RETRY_S, "just_played")
            else:
                self._load(manual=False)

        self._query_playing(apps, decided)

    def show_now(self):
        """„Kipróbálás” és a Gyorsbeállítások csempéje. False, ha most nem lehet."""
        if self.view is not None or self._loading:
            return True
        reason = core.start_block(self._state(), manual=True)
        if reason:
            self._log("frame_refused", reason=reason)
            return False
        self._load(manual=True)
        return True

    def _load(self, manual):
        if not pth_ds.layer_shell_supported(LS):
            return
        self._gen += 1
        gen = self._loading = self._gen
        size = self.app._current_monitor_size()
        if min(size) <= 0:
            size = (1280, 720)

        def work():
            data = self.source.load(*size, cancelled=lambda: gen != self._gen)
            GLib.idle_add(done, data)

        def done(data):
            self._loading = 0
            if data is None or gen != self._gen:
                return False
            reason = core.start_block(self._state(), manual=True)
            if reason:
                if not manual:
                    self._retry(core.RETRY_S, reason)
                return False
            self._show(data, size, manual)
            return False

        threading.Thread(target=work, daemon=True).start()

    def _show(self, data, size, manual):
        self._cancel_retry()
        cfg = core.frame_config(self.m.SETTINGS)
        anim = bool((self.m.SETTINGS.get("display") or {}).get("animations", True))
        pth_waybar_nav.write_frame_state(True)
        self.app._tick()                    # app mögött állt az óra
        self.view = FrameView(self.app, self.source, size, cfg, anim, data,
                              on_input=lambda: self.close("input"), on_gone=self._gone)
        self.app._pace()
        self._t0 = time.monotonic()
        self._was_playing = manual          # kézi indításnál a már szóló lejátszás nem zárja be
        if self._idle is not None:
            self._idle.watch("wake", core.WAKE_MS)
        self._watch_src = GLib.timeout_add_seconds(core.ANDROID_CHECK_S, self._beat)
        if manual:
            self._check_playing(force=True)
        self._log("frame_open", manual=manual, apps=len(self._front_apps() or ()),
                  animation=cfg["animation"])

    # ------------------------------------------------------------ kitett keret
    def is_open(self):
        return self.view is not None and not self.view.closing

    def tick(self):
        """A launcher másodperces órája: szövegek, és ami közben magától bezárja."""
        if not self.is_open():
            return
        self.view.info.sync()
        reason = core.closing_reason(self._state_light())
        if reason:
            self.close(reason)

    def _state_light(self):
        """A másodpercenként nézhető, lemezt nem olvasó állapotok."""
        app = self.app
        return {"alarm": bool(app.alarm_on), "power_menu": app.power_menu.visible,
                "question": pth_ds.any_modal_open(), "trial": bool(app.ask_trial)}

    def _beat(self):
        if self.view is None:
            self._watch_src = 0
            return False
        self._check_playing()
        return True

    def _check_playing(self, force=False):
        """Elindult-e lejátszás az elöl lévő appban (a már az indításkor szóló nem számít)."""
        now = time.monotonic()
        apps = self._front_apps()
        if not self.is_open() or not apps or self._check_busy:
            return
        if not force and now - self._last_check < 1.0:
            return
        self._check_busy, self._last_check = True, now

        def decided(playing):
            self._check_busy = False
            if not self.is_open():
                return
            if playing and not self._was_playing:
                self.close("playing")
            elif playing is False:
                self._was_playing = False

        self._query_playing(apps, decided)

    def on_media(self):
        """Az MPRIS-lejátszó állapota változott."""
        if self.is_open():
            self.view.info.sync()
            self._check_playing()

    def on_audio_event(self):
        """A hangkimenet állapota változott (pl. az Android megszólalt)."""
        if self.is_open():
            self._check_playing()

    def _on_modal(self):
        self.close("question")

    def close(self, reason="", immediate=False):
        if self._loading and reason != "input":
            self._gen += 1                 # a még készülő indítás is elmarad
        if not self.is_open():
            return
        apps = self._front_apps() or []
        if any(pth_toplevels.is_android_app_id(a) for a in apps):
            sleeper = getattr(self.app, "android_sleep", None)
            if sleeper is not None:
                sleeper.wake_if_needed()
        if self._idle is not None:
            self._idle.unwatch("wake")
        self._by_input = reason == "input"
        if not self._by_input:
            home_s, app_s = core.idle_seconds(self.m.SETTINGS)
            self._hold_until = time.monotonic() + (app_s if apps else home_s)
        st = self.view.stats
        self._log("frame_close", reason=reason, sec=round(time.monotonic() - self._t0),
                  photos=st["photos"], frames=st["frames"])
        self.view.close(immediate=immediate)
        if not apps and self.app.home_board is not None:
            self.app.home_board.about_to_show()        # a halványodó kép mögött már a friss Kezdőlap legyen
        if getattr(self.app, "announce", None) is not None:
            self.app.announce.sync_position()      # a felirat alatt újra látszik az alsó sáv

    def _gone(self):
        self.view = None
        if self._watch_src:
            GLib.source_remove(self._watch_src)
            self._watch_src = 0
        pth_waybar_nav.write_frame_state(False)
        if not self._by_input:
            self._consider()

    def stop(self):
        """A launcher leállása."""
        self.close("shutdown", immediate=True)
        if self._idle is not None:
            self._idle.close()

    @staticmethod
    def _log(ev, **data):
        pth_event_log.log_event("ui", ev, "photo_frame", **data)
