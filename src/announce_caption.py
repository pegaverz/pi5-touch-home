#!/usr/bin/env python3
"""Pi5 Touch Home – a bemondás felirata: az app elsötétül, és a szöveg a hanggal együtt halad.

gtk4-layer-shell OVERLAY réteg, fókusz nélkül, az alsó sáv (vagy a nyitott saját billentyűzet) fölött;
teljes képernyőn és képkeretnél a kijelző aljáig ér. Koppintásra bárhol bezárul. Hogy mikor mi látszik,
azt az announce.py CardQueue-ja, hogy hol tart a felolvasás, azt az announce_timing.py Follower-e mondja
meg; ez a modul csak kirajzolja, és csak szóváltáskor rajzol újra. A naplóba a szövegből semmi nem kerül.
"""
import time

import announce as core
import announce_timing as timing
import design as pth_design
import event_log as pth_event_log
import fullscreen_edge as pth_fullscreen_edge
import osk_proxy as pth_osk
import waybar_nav as pth_waybar_nav

import gi

gi.require_version("Gtk", "4.0")
import cairo  # noqa: E402
from gi.repository import Gdk, GLib, Graphene, Gtk, Pango  # noqa: E402

import ds as pth_ds  # noqa: E402
try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS  # noqa: E402
except (ImportError, ValueError):
    LS = None

NAMESPACE = "pi5-touch-home-announce"
# Kis, nem takaró rétegek: miattuk nem kell a feliratot újra előre hozni
SMALL_LAYERS = (NAMESPACE, "pi5-touch-home-toast", "pi5-touch-home-fs-edge")
RAISE_MS = 60
TOUCH_S = 1.0

# Kinézet, 1280×720-as Normál méretben (dp); világos témában is ugyanez
LEFT, BOTTOM, TOP = 36, 34, 24
SIZES = (66, 62, 58, 54, 50, 46)
LINE, TRACKING = 1.12, -0.02
SENT_LINES, FULL_LINES = 4, 5
SMALL, GAP = 24, 12
SHADE = {"critical": ("#7d1a10", 0.90)}
SHADE_DEFAULT = ("#070b10", 0.80)
HEAD = {"critical": "#ffffff", "normal": "#ffcc00"}
HEAD_DEFAULT = "#a9b4bf"
DIM = 0.42               # a még ki nem mondott szavak erőssége
WORD_S = 0.18
HINT = "Koppints rá, ha láttad"


def _rgba(hx, alpha=1.0):
    c = Gdk.RGBA()
    c.parse(hx)
    c.alpha = alpha
    return c


def heading(card):
    """A szöveg fölötti sor: cím és idő."""
    at = time.strftime("%H:%M", time.localtime(card["at"]))
    return f"{card['title']}, {at}" if card["title"] else at


class CaptionView(Gtk.Widget):
    """A fedés és rajta a szöveg. `follow` nélkül, vagy ha `full`, a teljes szöveg áll kint fehéren."""

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, can_focus=False)
        self.card = None
        self.follow = None
        self.full = False
        self.heard = False
        self.animate = True
        self._lit_at = []          # mikor gyulladt ki a szó
        self._tick = 0
        self._plan_for = None      # (szélesség, magasság), amelyre az oldalak készültek
        self._pages = []           # [(kezdő szó, vég)]
        self._drawn = None         # (oldal, elrendezés, szavak helye, magasság)

    # ------------------------------------------------------------ tartalom
    def set_card(self, card, follow):
        self._stop_tick()
        self.card, self.follow = card, follow
        self.full, self.heard = False, False
        self._lit_at = []
        self._plan_for = self._drawn = None
        self.queue_draw()

    def show_full(self, heard):
        """A teljes szöveg egyben (vége a hangnak, vagy nincs hang)."""
        self._stop_tick()
        self.full, self.heard = True, heard
        self._drawn = None
        self.queue_draw()

    def lit_changed(self):
        now = time.monotonic()
        self._lit_at += [now] * (self.follow.lit - len(self._lit_at))
        self.queue_draw()
        if self.animate and not self._tick:
            self._tick = self.add_tick_callback(self._on_tick)

    def _on_tick(self, *_):
        self.queue_draw()
        if self._lit_at and time.monotonic() - self._lit_at[-1] < WORD_S:
            return True
        self._tick = 0
        return False

    def _stop_tick(self):
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0

    # ------------------------------------------------------------ elrendezés
    def _layout(self, text, size, weight, width, tracking=0.0):
        """(elrendezés, attribútumok) – a méret képpontban."""
        lay = self.create_pango_layout(text)
        desc = Pango.FontDescription()
        desc.set_family(f"{pth_design.FONT},Inter,Ubuntu,sans-serif")
        desc.set_weight(Pango.Weight(weight))
        desc.set_absolute_size(size * Pango.SCALE)
        lay.set_font_description(desc)
        if tracking:
            attrs = Pango.AttrList()
            self._base_attrs(attrs, size, tracking)
            lay.set_attributes(attrs)
        lay.set_wrap(Pango.WrapMode.WORD_CHAR)
        lay.set_width(int(width * Pango.SCALE))
        return lay

    @staticmethod
    def _base_attrs(attrs, size, tracking):
        attrs.insert(Pango.attr_letter_spacing_new(int(size * tracking * Pango.SCALE)))
        attrs.insert(Pango.attr_line_height_new_absolute(int(size * LINE * Pango.SCALE)))

    def _room(self, h, hint):
        """A szövegnek jutó magasság a cím alatt."""
        dp = pth_ds.dp
        return h - dp(TOP) - dp(BOTTOM) - (2 if hint else 1) * (dp(SMALL * 1.3) + dp(GAP))

    def _fit(self, text, width, room, max_lines):
        """A legnagyobb betű, amellyel a szöveg kifér; None, ha a legkisebbel sem."""
        for s in SIZES:
            size = pth_ds.dp(s)
            lines = min(max_lines, int(room / (size * LINE)))
            if lines and self._layout(text, size, 700, width, TRACKING).get_line_count() <= lines:
                return size
        return None

    def _balanced(self, text, size, width):
        """Kiegyensúlyozott sortörés: a legkeskenyebb hasáb, amely ugyanennyi sorból kijön."""
        lay = self._layout(text, size, 700, width, TRACKING)
        lines = lay.get_line_count()
        if lines > 1:
            low, high = width / 2, width
            while high - low > 8:
                mid = (low + high) / 2
                lay.set_width(int(mid * Pango.SCALE))
                low, high = (low, mid) if lay.get_line_count() <= lines else (mid, high)
            lay.set_width(int(high * Pango.SCALE))
        return lay

    def _plan(self, w, h):
        """Mondatok (és szükség esetén mondatrészek) oldalakra osztása ehhez a mérethez."""
        f, width, room = self.follow, w - 2 * pth_ds.dp(LEFT), self._room(h, False)
        self._pages = timing.pages(f.words, f.sents, lambda a, b: self._fit(
            timing.join(f.words, a, b)[0], width, room, SENT_LINES) is not None)
        self._plan_for = (w, h)
        self._drawn = None

    def _choose(self, w, h, hint):
        """A most látszó szöveg: (oldal, elrendezés, szavak helye, betűméret)."""
        f, width = self.follow, w - 2 * pth_ds.dp(LEFT)
        page = timing.page_at(self._pages, f.lit)
        room, lines, ellipsis = self._room(h, hint), SENT_LINES, False
        if self.full and len(self._pages) > 1:
            everything = (0, len(f.words))
            # Kritikusnál és hang nélkül a teljes szöveg a fontos: akár a fedés tetejéig érhet
            most = FULL_LINES if self.heard and self.card["level"] != "critical" else 99
            if self._fit(timing.join(f.words, *everything)[0], width, room, most):
                page, lines = everything, most
            elif self.heard:
                page = self._pages[-1]
            else:
                page, lines, ellipsis = everything, 99, True
        if self._drawn is not None and self._drawn[0] == page:
            return self._drawn
        text, spans = timing.join(f.words, *page)
        size = self._fit(text, width, room, lines) or pth_ds.dp(SIZES[-1])
        if ellipsis:
            lay = self._layout(text, size, 700, width, TRACKING)
            lay.set_height(int(room * Pango.SCALE))
            lay.set_ellipsize(Pango.EllipsizeMode.END)
        else:
            lay = self._balanced(text, size, width)
        self._drawn = (page, lay, spans, size)
        return self._drawn

    # ------------------------------------------------------------ rajz
    def _color_words(self, lay, page, spans, size):
        """A kimondott szavak fehérek, a hátralévők halványak, a mostani épp átmegy."""
        attrs = Pango.AttrList()
        self._base_attrs(attrs, size, TRACKING)
        if not self.full:
            now = time.monotonic()
            for i, (a, b) in zip(range(*page), spans, strict=True):
                part = 0.0
                if i < len(self._lit_at):
                    part = min(1.0, (now - self._lit_at[i]) / WORD_S) if self.animate else 1.0
                if part < 1.0:
                    at = Pango.attr_foreground_alpha_new(max(1, int(65535 * (DIM + (1.0 - DIM) * part))))
                    at.start_index, at.end_index = a, b
                    attrs.insert(at)
        lay.set_attributes(attrs)

    def _text(self, snapshot, lay, x, y, color):
        snapshot.save()
        snapshot.translate(Graphene.Point().init(x, y))
        snapshot.append_layout(lay, color)
        snapshot.restore()

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if self.card is None or w <= 0 or h <= 0:
            return
        dp, level = pth_ds.dp, self.card["level"]
        snapshot.append_color(_rgba(*SHADE.get(level, SHADE_DEFAULT)), Graphene.Rect().init(0, 0, w, h))
        if self._plan_for != (w, h):
            self._plan(w, h)
        hint = self.full and level == "critical"
        page, lay, spans, size = self._choose(w, h, hint)
        self._color_words(lay, page, spans, size)
        y = h - dp(BOTTOM)
        if hint:
            line = self._layout(HINT, dp(SMALL), 600, w - 2 * dp(LEFT))
            y -= line.get_pixel_size()[1]
            self._text(snapshot, line, dp(LEFT), y, _rgba("#ffffff"))
            y -= dp(GAP)
        y -= lay.get_pixel_size()[1]
        self._text(snapshot, lay, dp(LEFT), y, _rgba("#ffffff"))
        head = self._layout(heading(self.card), dp(SMALL), 600, w - 2 * dp(LEFT))
        head.set_ellipsize(Pango.EllipsizeMode.END)
        y -= dp(GAP) + head.get_pixel_size()[1]
        self._text(snapshot, head, dp(LEFT), y, _rgba(HEAD.get(level, HEAD_DEFAULT)))


class AnnounceCaption:
    def __init__(self, app):
        self.app = app
        self.queue = core.CardQueue()
        self.win = None
        self._shown = None         # a kirajzolt bemondás
        self._timer = 0
        self._word_src = 0
        self._hide_src = 0
        self._raise_src = 0
        self._sock = None
        self._sock_src = 0
        self._touch_at = -1e9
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
        elif msg["ev"] in ("pos", "audio"):
            if self.queue.live and self._shown is not None and self._shown["id"] == msg["id"]:
                follow = self.view.follow
                if msg["ev"] == "audio":
                    follow.set_audio(msg["dur"], msg["silences"])
                else:
                    now = follow.clock()
                    follow.sync(msg["pos"], msg["t"] if 0 <= now - msg["t"] < 5 else now, msg["paused"])
                self._advance()
        elif self.enabled():
            self.queue.handle(msg)
            self._sync()

    def enabled(self):
        return bool((self.app.settings_dict().get("speaker") or {}).get("show_text", True))

    def apply_setting(self):
        """A „Szöveg a képernyőn” kapcsoló: kikapcsolva a látható felirat is azonnal eltűnik."""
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
        if cur is not self._shown:
            old, self._shown = self._shown, cur
            if cur is None:
                self._stop_words()
                pth_event_log.log_event("ui", "announce_hide", "announce", level=old["level"])
                self._hide()
                return
            pth_event_log.log_event("ui", "announce_show", "announce", level=cur["level"], chars=len(cur["text"]))
            self._show(cur)
        if cur is None:
            return
        if self.queue.live:
            self._advance()
        elif not self.view.full:
            self._stop_words()
            self.view.show_full(self.queue.heard)

    def _on_timer(self):
        self._timer = 0
        self.queue.expire()
        self._sync()
        return False

    def _stop_words(self):
        if self._word_src:
            GLib.source_remove(self._word_src)
            self._word_src = 0

    def _advance(self):
        """Az esedékes szavak kigyújtása; a következő szóig nincs dolga."""
        self._stop_words()
        follow = self.view.follow
        before = follow.lit
        wait = follow.advance()
        if follow.lit != before:
            self.view.lit_changed()
        if wait is not None:
            self._word_src = GLib.timeout_add(max(1, round(wait * 1000)), self._on_word)

    def _on_word(self):
        self._word_src = 0
        self._advance()
        return False

    def _tapped(self, *_):
        if self._shown is None or self.locked():
            return
        self.queue.tap()
        self._sync()

    def is_open(self):
        return self._shown is not None

    def took_touch(self):
        """A mostani érintés a feliraté volt-e."""
        return time.monotonic() - self._touch_at < TOUCH_S

    def _pressed(self, *_):
        self._touch_at = time.monotonic()
        pth_waybar_nav.note_toast_touch()      # az érintés a feliraté: a billentyűzet ne reagáljon rá

    # ------------------------------------------------------------ ablak
    def _build(self):
        win = Gtk.Window(application=self.app, title="Bemondás", decorated=False, css_classes=["ds", "ds-ann-win"])
        LS.init_for_window(win)
        LS.set_layer(win, LS.Layer.OVERLAY)
        for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
            LS.set_anchor(win, edge, True)
        LS.set_exclusive_zone(win, -1)
        LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
        LS.set_namespace(win, NAMESPACE)
        win.set_can_focus(False)
        self.view = CaptionView()
        self.view.add_css_class("ds-ann-view")
        tap = Gtk.GestureClick()
        tap.connect("pressed", self._pressed)
        tap.connect("released", self._tapped)
        self.view.add_controller(tap)
        win.set_child(self.view)
        win.connect("map", lambda *_: self._apply_region())
        self.win = win

    def _show(self, card):
        closing = bool(self._hide_src)
        if closing:
            GLib.source_remove(self._hide_src)
            self._hide_src = 0
        on = bool((self.app.settings_dict().get("display") or {}).get("animations", True))
        self.set_animations(on)
        self.view.set_card(card, timing.Follower(card["text"], self.queue.clock))
        self.sync_position()
        self.view.remove_css_class("is-closing")
        if closing or not self.win.get_visible():
            self.win.set_visible(False)        # újra a legfelső rétegbe
            self.view.add_css_class("is-open")
            self.win.set_visible(True)

    def _hide(self):
        self.view.remove_css_class("is-open")
        if self.win.has_css_class("no-anim"):
            self._hidden()
            return
        self.view.add_css_class("is-closing")
        self._apply_region()                   # eltűnés közben az érintés már az appé
        if not self._hide_src:
            self._hide_src = GLib.timeout_add(pth_design.MOTION["caption"] + 10, self._hidden)

    def _hidden(self):
        self._hide_src = 0
        self.win.set_visible(False)
        self.view.remove_css_class("is-closing")
        self.view.set_card(None, None)
        return False

    def _bottom(self):
        """A fedés alja: az alsó sáv fölött, nyitott saját billentyűzetnél a billentyűzet fölött."""
        bar = pth_ds.dp(pth_design.SIZE["wb_height"])
        if self.locked():
            return 0                           # a takarítási zár az alsó sávot is takarja
        if getattr(self.app, "_osk_visible", False):
            return bar + pth_osk.read_osk_height()
        frame = getattr(self.app, "photo_frame", None)
        if (frame is not None and frame.is_open()) or pth_fullscreen_edge.has_fullscreen_window(
                getattr(self.app, "_toplevel_monitor_wins", None)):
            return 0                           # itt nincs alsó sáv
        return bar

    def sync_position(self):
        if self.win is not None and self._shown is not None:
            LS.set_margin(self.win, LS.Edge.BOTTOM, self._bottom())

    # ------------------------------------------------------------ érintés
    def locked(self):
        """Fut-e a takarítási zár: a felirat ilyenkor látszik, de nem érinthető."""
        return bool(getattr(self.app, "settings_frame", None) is not None and self.app.settings_frame.clean_lock_on())

    def _apply_region(self):
        surf = self.win.get_surface()
        if surf is None:
            return
        touch = self._shown is not None and not self.locked()
        # A méret itt még nem biztos, hogy ismert: a felületnél nagyobb terület az egészet jelenti
        surf.set_input_region(cairo.Region(cairo.RectangleInt(0, 0, 16384, 16384)) if touch else cairo.Region())
        self.view.queue_draw()                 # az új terület csak a következő kirajzolással él

    def on_clean_lock(self):
        """A takarítási zár elindult vagy véget ért."""
        if self._shown is not None:
            self.sync_position()
            self._apply_region()

    # ------------------------------------------------------------ minden fölött
    def _watch(self, _app, win):
        if win is not self.win:
            win.connect("map", self._other_mapped)

    def _other_mapped(self, win):
        """Új OVERLAY réteg (képkeret, indítókép, panel…) jelent meg: a felirat kerüljön fölé."""
        if (self._shown is not None and LS.is_layer_window(win) and LS.get_layer(win) == LS.Layer.OVERLAY
                and LS.get_namespace(win) not in SMALL_LAYERS):
            self._schedule_raise()

    def _schedule_raise(self):
        if self._shown is not None and not self._raise_src:
            self._raise_src = GLib.timeout_add(RAISE_MS, self._raise)

    def _raise(self):
        self._raise_src = 0
        if self._shown is not None:
            self.view.remove_css_class("is-open")            # áttűnés nélkül
            self.sync_position()
            self.win.set_visible(False)
            self.win.set_visible(True)
        return False

    def set_animations(self, on):
        if self.win is not None:
            self.view.animate = bool(on)
            pth_ds.set_class(self.win, "no-anim", not bool(on))
