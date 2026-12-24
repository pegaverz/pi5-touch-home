#!/usr/bin/env python3
"""Pi5 Touch Home – a bemondás szövegkártyája az alsó sáv (vagy a nyitott saját billentyűzet) fölött.

gtk4-layer-shell OVERLAY réteg, fókusz nélkül: csak a kártya területe fogad érintést, mellette az app
használható. Koppintásra bezárul, a hosszú szöveg benne görgethető. Hogy mikor mi látszik, azt az
announce.py CardQueue-ja dönti el; ez a modul csak kirajzolja. A naplóba a szövegből semmi nem kerül.
"""
import time

import announce as core
import design as pth_design
import event_log as pth_event_log
import osk_proxy as pth_osk
import waybar_nav as pth_waybar_nav

import gi

gi.require_version("Gtk", "4.0")
import cairo  # noqa: E402
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import ds as pth_ds  # noqa: E402
try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS  # noqa: E402
except (ImportError, ValueError):
    LS = None

NAMESPACE = "pi5-touch-home-announce"
# Kis, nem takaró rétegek: miattuk nem kell a kártyát újra előre hozni
SMALL_LAYERS = (NAMESPACE, "pi5-touch-home-toast", "pi5-touch-home-fs-edge")
MAX_SHARE = 0.45         # a kártya legfeljebb a képernyő ekkora része
MAX_W_DP = 1120
SIDE_DP = 28             # belső margó + keret oldalt
RAISE_MS = 60
TOUCH_S = 1.0
# (legfeljebb ennyi betűig, betűméret dp, vastagság): rövid szöveg nagyobb betűvel
SIZES = ((90, 42, 600), (260, 34, 600), (core.MAX_TEXT, 28, 500))


def text_font(text):
    """A szöveg hosszához illő (betűméret dp, vastagság)."""
    return next((font for limit, *font in SIZES if len(text) <= limit), SIZES[-1][1:])


class AnnounceCard:
    def __init__(self, app):
        self.app = app
        self.queue = core.CardQueue()
        self.win = None
        self._shown = None         # a kirajzolt kártya
        self._timer = 0
        self._hide_src = 0
        self._raise_src = 0
        self._region_src = 0
        self._surf = None
        self._sock = None
        self._sock_src = 0
        self._touch_at = -1e9
        self._placing = False
        if not pth_ds.layer_shell_supported(LS):
            return
        self._build()
        for w in app.get_windows():
            self._watch(None, w)
        app.connect("window-added", self._watch)

    # ------------------------------------------------------------ fogadás
    def start(self):
        """A bemondások fogadása; a korábban nyugtázatlan kritikusok visszahozása."""
        if self.win is None:
            return
        self._sock = core.listen()
        self._sock_src = GLib.io_add_watch(self._sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, self._on_io)
        if self.enabled():
            for card in core.load_pending():
                self.queue.handle({**card, "ev": "fail"})
            self._sync()

    def stop(self):
        if self._sock_src:
            GLib.source_remove(self._sock_src)
            self._sock_src = 0
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def _on_io(self, _fd, _cond):
        while True:
            try:
                data = self._sock.recv(core.MAX_MESSAGE)
            except BlockingIOError:
                return True
            except OSError:
                self._sock_src = 0
                return False
            msg = core.parse(data)
            if msg is not None:
                self._on_message(msg)

    def _on_message(self, msg):
        if msg["ev"] == "raise":
            self._schedule_raise()
        elif self.enabled():
            self.queue.handle(msg)
            self._sync()

    def enabled(self):
        return bool((self.app.settings_dict().get("speaker") or {}).get("show_text", True))

    def apply_setting(self):
        """A „Szöveg a képernyőn” kapcsoló: kikapcsolva a látható kártya is azonnal eltűnik."""
        if not self.enabled():
            self.queue.clear()
            self._sync()

    # ------------------------------------------------------------ állapot → képernyő
    def _sync(self):
        if self.win is None:
            return
        core.save_pending(self.queue.criticals)
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        cur = self.queue.cur
        if self.queue.deadline is not None:
            ms = max(0, int((self.queue.deadline - self.queue.clock()) * 1000)) + 10
            self._timer = GLib.timeout_add(ms, self._on_timer)
        if cur is self._shown:
            return
        old, self._shown = self._shown, cur
        if cur is None:
            pth_event_log.log_event("ui", "announce_hide", "announce", level=old["level"])
            self._hide()
            return
        pth_event_log.log_event("ui", "announce_show", "announce", level=cur["level"], chars=len(cur["text"]))
        self._show(cur)

    def _on_timer(self):
        self._timer = 0
        self.queue.expire()
        self._sync()
        return False

    def _tapped(self, *_):
        if self._shown is None or self.locked():
            return
        self.queue.tap()
        self._sync()

    def is_open(self):
        return self._shown is not None

    def took_touch(self):
        """A mostani érintés a kártyáé volt-e."""
        return time.monotonic() - self._touch_at < TOUCH_S

    def _scrolled(self, *_):
        if not self._placing:
            self._touch_at = time.monotonic()

    def _scroll_to(self, pos):
        self._placing = True
        self.scroll.get_vadjustment().set_value(pos)
        self._placing = False

    def _pressed(self, *_):
        self._touch_at = time.monotonic()
        pth_waybar_nav.note_toast_touch()      # az érintés a kártyáé: a billentyűzet ne reagáljon rá

    # ------------------------------------------------------------ ablak
    def _build(self):
        dp = pth_ds.dp
        win = Gtk.Window(application=self.app, title="Bemondás", decorated=False,
                         css_classes=["ds", f"ds-{self.app.current_ds_theme()}", "ds-ann-win"])
        LS.init_for_window(win)
        LS.set_layer(win, LS.Layer.OVERLAY)
        LS.set_anchor(win, LS.Edge.BOTTOM, True)
        LS.set_exclusive_zone(win, -1)
        LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
        LS.set_namespace(win, NAMESPACE)
        win.set_can_focus(False)
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(6), css_classes=["ds-ann-card"])
        self.title = pth_ds.label("", ("ds-ann-title",))
        self.title.set_max_width_chars(60)
        self.text = Gtk.Label(css_classes=["ds-ann-text"], xalign=0.0, yalign=0.0, wrap=True,
                              wrap_mode=Pango.WrapMode.WORD_CHAR, use_markup=False, selectable=False)
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                         overlay_scrolling=False, can_focus=False)
        self.scroll.set_child(self.text)
        self.scroll.get_vadjustment().connect("value-changed", self._scrolled)
        self.hint = pth_ds.label("Koppints rá, ha láttad", ("ds-ann-hint",), ellipsize=False)
        for w in (self.title, self.scroll, self.hint):
            self.card.append(w)
        tap = Gtk.GestureClick()
        tap.connect("pressed", self._pressed)
        tap.connect("released", self._tapped)
        self.card.add_controller(tap)
        win.set_child(self.card)
        win.connect("map", self._on_map)
        self.win = win

    def _fill(self, card):
        dp = pth_ds.dp
        sw, sh = self.app._current_monitor_size()
        # Közvetlenül, nem CSS-osztállyal: annak a váltását a lenti mérés még nem látná
        size, weight = text_font(card["text"])
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_size_new_absolute(dp(size) * Pango.SCALE))
        attrs.insert(Pango.attr_weight_new(Pango.Weight(weight)))
        self.text.set_attributes(attrs)
        critical = card["level"] == "critical"
        pth_ds.set_class(self.card, "is-critical", critical)
        self.title.set_label(card["title"])
        self.title.set_visible(bool(card["title"]))
        self.hint.set_visible(critical)
        self.text.set_label(card["text"])
        inner = min(dp(MAX_W_DP), sw - dp(48)) - 2 * dp(SIDE_DP)
        self.text.set_wrap(False)
        width = min(inner, self.text.measure(Gtk.Orientation.HORIZONTAL, -1)[1])
        self.text.set_wrap(True)
        height = self.text.measure(Gtk.Orientation.VERTICAL, width)[1]
        # A cím, a súgósor és a kártya margói is a 45%-ba tartoznak
        self.scroll.set_visible(False)
        chrome = self.card.measure(Gtk.Orientation.VERTICAL, -1)[1] + self.card.get_spacing()
        self.scroll.set_visible(True)
        self.scroll.set_size_request(width, min(height, max(dp(60), int(sh * MAX_SHARE) - chrome)))
        self._scroll_to(0)

    def _show(self, card):
        if self._hide_src:
            GLib.source_remove(self._hide_src)
            self._hide_src = 0
        self.win.set_visible(False)            # az új tartalom mérete is friss legyen
        self.set_theme(self.app.current_ds_theme())
        self.set_animations((self.app.settings_dict().get("display") or {}).get("animations", True))
        self._fill(card)
        self.sync_position()
        self.card.remove_css_class("is-closing")
        self.card.add_css_class("is-open")
        self.win.set_visible(True)

    def _hide(self):
        self.card.remove_css_class("is-open")
        if self.win.has_css_class("no-anim"):
            self.win.set_visible(False)
            return
        self.card.add_css_class("is-closing")
        self._apply_region()                   # kiúszás közben az érintés már az appé
        if not self._hide_src:
            self._hide_src = GLib.timeout_add(pth_design.MOTION["toast_out"] + 20, self._hidden)

    def _hidden(self):
        self._hide_src = 0
        self.card.remove_css_class("is-closing")
        self.win.set_visible(False)
        self.text.set_label("")
        self.title.set_label("")
        return False

    def sync_position(self):
        """Az alsó sáv fölé; nyitott saját billentyűzetnél a billentyűzet fölé."""
        if self.win is None:
            return
        osk = pth_osk.read_osk_height() if getattr(self.app, "_osk_visible", False) else 0
        LS.set_margin(self.win, LS.Edge.BOTTOM, pth_ds.dp(pth_design.SIZE["wb_height"]) + osk)

    # ------------------------------------------------------------ érintés
    def locked(self):
        """Fut-e a takarítási zár: a kártya ilyenkor látszik, de nem érinthető."""
        return bool(getattr(self.app, "settings_frame", None) is not None and self.app.settings_frame.clean_lock_on())

    def _on_map(self, *_):
        surf = self.win.get_surface()
        if surf is not self._surf:
            self._surf = surf
            surf.connect("layout", self._on_layout)
        self._apply_region()

    def _on_layout(self, *_):
        """A méret csak az elrendezés után ismert (terhelt induláskor jóval a megjelenés után)."""
        if not self._region_src:
            self._region_src = GLib.idle_add(self._after_layout)

    def _after_layout(self):
        self._region_src = 0
        self._apply_region()
        return False

    def _apply_region(self):
        surf = self.win.get_surface()
        if surf is None:
            return
        region = cairo.Region()
        if self._shown is not None and not self.locked():
            found, r = self.card.compute_bounds(self.win)
            if found and r.get_width() > 0:
                region = cairo.Region(cairo.RectangleInt(
                    int(r.get_x()), int(r.get_y()), int(r.get_width()), int(r.get_height())))
        surf.set_input_region(region)
        self.win.queue_draw()                  # az új terület csak a következő kirajzolással él

    def on_clean_lock(self):
        """A takarítási zár elindult vagy véget ért."""
        if self._shown is not None:
            self._apply_region()

    # ------------------------------------------------------------ minden fölött
    def _watch(self, _app, win):
        if win is not self.win:
            win.connect("map", self._other_mapped)

    def _other_mapped(self, win):
        """Új OVERLAY réteg (képkeret, indítókép, panel…) jelent meg: a kártya kerüljön fölé."""
        if (self._shown is not None and LS.is_layer_window(win) and LS.get_layer(win) == LS.Layer.OVERLAY
                and LS.get_namespace(win) not in SMALL_LAYERS):
            self._schedule_raise()

    def _schedule_raise(self):
        if self._shown is not None and not self._raise_src:
            self._raise_src = GLib.timeout_add(RAISE_MS, self._raise)

    def _raise(self):
        self._raise_src = 0
        if self._shown is not None:
            pos = self.scroll.get_vadjustment().get_value()
            self.card.remove_css_class("is-open")            # beúszás nélkül
            self.win.set_visible(False)
            self.win.set_visible(True)
            self._scroll_to(pos)
        return False

    # ------------------------------------------------------------ kinézet
    def set_theme(self, ds_theme):
        if self.win is not None:
            for t in ("light", "dark"):
                pth_ds.set_class(self.win, f"ds-{t}", t == ds_theme)

    def set_animations(self, on):
        if self.win is not None:
            pth_ds.set_class(self.win, "no-anim", not bool(on))
