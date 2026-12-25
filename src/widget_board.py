#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap widgetjei: rács, oldalak, lapozás és rendezés ujjal.

A tábla a felső állapotsor és az appsor között ül. A widgetekről csak a `widget_base.Widget` felületét
ismeri; az elrendezés szabályai a GTK nélküli `widget_layout.py`-ban vannak. Mozgás közben csak a kártyák
helye változik, a képük nem; ha minden a helyén van, a képkocka-óra megáll.
"""
import importlib
import math
import time
from dataclasses import replace

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import apps_swipe as pth_swipe  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import event_log as pth_event_log  # noqa: E402
import toplevels as pth_toplevels  # noqa: E402
import widget_list  # noqa: E402
from widget_base import RADIUS, Card, Widget, card_shadow, moved, rect, rgba, rounded  # noqa: E402
from widget_layout import COLS, ROWS, Grid, Store, inside, solve  # noqa: E402
from widget_scene import Studio  # noqa: E402
from widget_window import Window  # noqa: E402

TOP, BOTTOM = 12, 19            # a rács és az állapotsor, illetve az appsor közti hely, dp
GLIDE_S = 0.07                  # ennyi idő alatt teszi meg minden mozgás a hátralévő útja kétharmadát
LIFT = 0.03                     # a felemelt kártya ennyivel nagyobb
PAGE_FRAC = 0.11                # a szélesség ekkora részét húzva vált oldalt
RUBBER = 0.2                    # az első és az utolsó oldalon túl ennyire követi az ujjat
EDGE, EDGE_HOLD_S = 40, 0.45    # a képernyő szélén ennyi ideig tartott widget átmegy a szomszéd oldalra
WAIT_S = 0.012                  # előkerüléskor legfeljebb ennyit vár a friss képre (egy képkockánál rövidebb)
NOTE_S = 1.8


def load_widgets(names=None, log=None):
    """fajta → osztály; None, ha a modul hibás. Egy rossz modul a többit nem érinti."""
    out = {}
    for name in widget_list.WIDGETS if names is None else names:
        try:
            module = importlib.import_module(f"widget_{name}")
            out[name] = next(c for c in vars(module).values()
                             if isinstance(c, type) and issubclass(c, Widget) and c.kind == name)
        except Exception as e:  # noqa: BLE001  # hibás vagy hiányzó modul
            out[name] = None
            if log is not None:
                log(name, e)
    return out


class Board(Gtk.Widget):
    """`app`: a launcher, `m`: a launcher modulja (idő, hely). `widgets`: fajta → osztály (alapból a lista)."""

    def __init__(self, app, m, widgets=None, store=None):
        super().__init__(hexpand=True, vexpand=True, css_classes=["ds-wg-board"])
        self.app, self.m = app, m
        self.k = pth_design.dp_factor(pth_ds.current_ui_scale())
        self._told = set()
        self.widgets = load_widgets(log=self.widget_failed) if widgets is None else widgets
        self.specs = {kind: (c.least, c.usual) if c else ((1, 1), (2, 2)) for kind, c in self.widgets.items()}
        self.store = store or Store(log=lambda **kw: pth_event_log.log_event(
            "ui", "widget_layout_err", "widget_board", ok=False, **kw))
        self.layout = self.store.load(self.specs, widget_list.DEFAULT)
        self.arranging = False
        self.page, self.scroll = 0, 0.0          # a kiválasztott oldal, és hol tart a lapozás
        self.cards, self.tray = {}, None
        self.dim = Gtk.Box(css_classes=["ds-wg-dim"], can_target=False, visible=False)
        self.note = pth_ds.label("", ("ds-wg-note",), xalign=0.5, ellipsize=False, can_target=False, visible=False,
                                 halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=pth_ds.dp(12))
        self._ghost = Gtk.Box(css_classes=["ds-wg-ghost"], can_target=False, visible=False)
        self._hint = pth_ds.label("Tartsd rajta az ujjad, és tegyél fel egy widgetet", ("ds-wg-hint",), xalign=0.5,
                                  wrap=True, justify=Gtk.Justification.CENTER, can_target=False, visible=False)
        for child in (self._hint, self._ghost):
            child.set_parent(self)
        self._grid = self._cells = self._size = None
        self._studio, self._shadows = None, {}
        self._mix = 0.0                          # 0: használat, 1: rendezés
        self._tick = self._frame = self._note_src = 0
        self._last = None
        self._state, self.version = None, 0       # percenként nő: amelyik kártya lemaradt, annak új kép kell
        self._late = False                       # rég nem látszott: az első képkocka előtt frissüljön
        self._alive = False
        self._drag = None                        # a folyamatban lévő húzás adatai
        self._ha, self._followed = None, frozenset()      # a Home Assistant kapcsolata, amíg a tábla látszik
        self.window = None                       # a nyitott részletablak (widget_window.py)
        self._connect_touch()
        self.connect("map", lambda *_: self._on_map())
        self.connect("unmap", lambda *_: self._on_unmap())
        self._sync_cards()

    # ------------------------------------------------------------------ amit a kártyák használnak
    def studio(self, make=True):
        if self._studio is None and make:
            self._studio = Studio(self, lambda ev, **kw: pth_event_log.log_event("ui", ev, "widget_scene", ok=False, **kw))
        return self._studio

    def shadow(self, w, h):
        """Az ekkora kártya árnyéka; az egyformákon közös."""
        if (w, h) not in self._shadows:
            self._shadows[w, h] = card_shadow(w, h, self.k)
        return self._shadows[w, h]

    def now(self):
        return self.m.now()

    def place(self):
        return pth_design.coords_from_cfg(self.app.settings_dict())

    def animated(self):
        return bool((self.app.settings_dict().get("display") or {}).get("animations", True))

    def keep_settings(self, item_id, settings):
        n, item = self.layout.find(item_id)
        if item is not None:
            page = self.layout.pages[n]
            page[page.index(item)] = replace(item, settings=dict(settings))
            self.store.save(self.layout)

    def widget_failed(self, kind, error):
        what = f"{type(error).__name__}: {error}" if isinstance(error, Exception) else str(error)
        if (kind, what) in self._told:               # a tálca képe ugyanazt a hibát még egyszer jelezné
            return
        self._told.add((kind, what))
        pth_event_log.log_event("ui", "widget_err", "widget_board", ok=False, kind=kind, err=what[:300])
        self.m.log_text(f"Hibás widget ({kind}): {what}\n")

    # ------------------------------------------------------------------ Home Assistant
    def home(self):
        """A közös kapcsolat pillanatképe, vagy None. Saját kapcsolatot egy widget sem nyit."""
        ha = getattr(self.app, "ha", None)
        return ha.snapshot if ha is not None and ha.snapshot["status"] != "off" else None

    def _link_home(self):
        """Figyelő a kapcsolaton, de csak amíg a tábla látszik; a kapcsolat később is létrejöhet."""
        ha = getattr(self.app, "ha", None) if self._alive else None
        if ha is not self._ha:
            if self._ha is not None:
                self._ha.remove_listener(self._on_home)
                self._follow(())
            self._ha = ha
            if ha is not None:
                ha.add_listener(self._on_home)
                self._on_home("snapshot", None)
        self._follow(i for c in self._active() if c.widget is not None for i in c.widget.entities())

    def _follow(self, ids):
        ids = frozenset(ids)
        if self._ha is not None and ids != self._followed:
            self._followed = ids
            self._ha.follow(ids)

    def _active(self):
        cards = list(self.cards.values()) + (self.tray.cards() if self.tray is not None else [])
        return [c for c in cards if c.active]

    def _on_home(self, event, _data):
        if event == "snapshot":
            for card in self._active():
                card.home_changed()
            if self.window is not None:
                self.window.home_changed()

    # ------------------------------------------------------------------ látszik-e, friss-e
    def still(self):
        """Nyugalomban van-e: a widgetek képe fölött csak ilyenkor mozoghat bármi."""
        return self._alive and not self.arranging and not self._tick and self._drag is None and self.window is None

    def covered(self):
        """Biztosan nem látszik: másik oldal, képkeret, vagy teljes méretű app van előtte. Ha más takarja, vagy ki
        van kapcsolva a kijelző, a kompozitor nem ad képkockát, és a `_freshen` ezért nem fut le."""
        frame = getattr(self.app, "photo_frame", None)
        if not self.get_mapped() or (frame is not None and frame.is_open()):
            return True
        return any((w.get("maximized") or w.get("fullscreen")) and not w.get("minimized")
                   and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
                   for w in getattr(self.app, "_toplevel_monitor_wins", None) or ())

    def tick(self, now):
        """A launcher másodperces órája; az új perc, hely vagy időzóna elavulttá teszi a képeket."""
        state = now.date(), now.hour, now.minute, self.place(), self.animated()
        if state != self._state:
            self._state = state
            self._late = self._late or bool(self._old())       # az előző perc sem készült el
            self.version += 1
            if self.window is not None:
                self.window.refresh()
        self._link_home()
        self.check()

    def check(self):
        """Változhatott, hogy látszik-e a tábla (ablak, oldal, képkeret)."""
        covered = self.covered()
        self._set_alive(not covered)
        if not covered and not self._frame and self._old():
            self._frame = self.add_tick_callback(self._freshen)

    def _old(self):
        return [c for c in self._active() if c.version != self.version]

    def _freshen(self, _widget, _clock):
        self._frame = 0
        if not self.covered():
            self._refresh()
        return False

    def about_to_show(self):
        """Mindjárt látszik (kézmozdulat, élő kép, záródó képkeret): addigra legyen friss."""
        self._set_alive(True)
        self._refresh()

    def _refresh(self):
        late, self._late = self._late, False
        old = self._old()
        for card in old:
            card.refresh()
        if late and old and self._studio is not None:
            self._studio.wait(WAIT_S)
            for card in old:
                card.image.settle()

    def _on_map(self):
        self.about_to_show()

    def _on_unmap(self):
        self.finish()
        self._set_alive(False)

    def _set_alive(self, on):
        if on == self._alive:
            return
        self._alive = on
        if on:
            self._late = True
        else:
            self.close_window(animate=False)
            self.finish()
            if self.get_mapped():                    # app van előtte: visszatéréskor az első oldal várja
                self.go_to(0, animate=False)
        self._sync_active()

    def _sync_active(self):
        first, last = math.floor(self.scroll + 0.001), math.ceil(self.scroll - 0.001)
        for n, page in enumerate(self.layout.pages):
            for item in page:
                self.cards[item.id].set_active(self._alive and first <= n <= last)
        self._link_home()

    # ------------------------------------------------------------------ kártyák, helyek
    def _sync_cards(self):
        """A kártyák az elrendezéshez igazodnak: a hiányzó létrejön, a fölösleges eltűnik."""
        wanted = {i.id: i for p in self.layout.pages for i in p}
        for key in [k for k in self.cards if k not in wanted]:
            self.cards.pop(key).drop()
        for key, item in wanted.items():
            if key not in self.cards:
                card = self.cards[key] = Card(self, item, self.widgets[item.kind])
                card.set_parent(self)
                card.set_arranging(self.arranging)
        for child in (self._hint, self._ghost):
            child.insert_before(self, None)          # a kártyák fölött
        self._hint.set_visible(self.layout.empty() and not self.arranging)
        self._aim()
        self._sync_active()
        self._refresh()

    def usual_size(self, cls):
        """Egy widget alap mérete képpontban."""
        return self._grid.rect(0, 0, *cls.usual)[2:]

    def _aim(self):
        """Minden kártya megkapja a végső helyét; odáig a képkocka-óra viszi."""
        if self._grid is None:
            return
        for n, page in enumerate(self.layout.pages):
            for item in page:
                card = self.cards[item.id]
                x, y, w, h = self._grid.rect(item.x, item.y, item.w, item.h)
                card.item, card.goal = item, (x + n * self.get_width(), y, w, h)
                if card.rect is None or not self.animated():
                    card.rect = card.goal
                card.set_size((item.w, item.h, w, h))
        self._run()

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, w, h, _baseline):
        size = (w, h)
        if self._grid is None or self._size != size:
            self._size = size
            self._grid, self._cells, self._shadows = Grid(w, h, self.k, TOP, BOTTOM), None, {}
            for card in self.cards.values():
                card.rect = None
            self._aim()
        shift = self.scroll * w
        held = self._drag["card"] if self._drag and self._drag["what"] == "move" else None
        for card in self.cards.values():
            if card.rect is None:
                continue
            x, y, cw, ch = card.rect
            x -= shift
            seen = x + cw > -self.k * 40 and x < w + self.k * 40
            card.set_child_visible(seen)
            if not seen:
                continue
            scale = 1.0 + LIFT if card is held else 1.0
            x, y = x - cw * (scale - 1.0) / 2, y - ch * (scale - 1.0) / 2
            card.measure(Gtk.Orientation.HORIZONTAL, -1)
            card.spot = moved(x, y, scale)
            card.allocate(max(1, round(cw)), max(1, round(ch)), -1, card.spot)
        self._hint.measure(Gtk.Orientation.HORIZONTAL, -1)
        _low, high, _b, _b2 = self._hint.measure(Gtk.Orientation.VERTICAL, w)
        self._hint.allocate(w, high, -1, moved(0, (h - high) / 2))
        if self._ghost.get_visible() and self._drag is not None:
            item = self._drag["item"]
            x, y, gw, gh = self._grid.rect(item.x, item.y, *item.least)
            self._ghost.measure(Gtk.Orientation.HORIZONTAL, -1)
            self._ghost.allocate(gw, gh, -1, moved(x + self.page * w - shift, y))

    # ------------------------------------------------------------------ rajz
    def _cell_node(self):
        snap = Gtk.Snapshot()
        for n in range(COLS * ROWS):
            x, y, w, h = self._grid.rect(n % COLS, n // COLS, 1, 1)
            snap.push_rounded_clip(rounded(x, y, w, h, RADIUS * self.k))
            snap.append_color(rgba(1, 1, 1, 0.08), rect(x, y, w, h))
            snap.pop()
        return snap.to_node()

    def do_snapshot(self, snap):
        w, h, pages = self.get_width(), self.get_height(), len(self.layout.pages)
        if self._mix > 0.0:
            self._cells = self._cells or self._cell_node()
            snap.push_opacity(self._mix)
            for n in range(max(0, math.floor(self.scroll)), min(pages, math.ceil(self.scroll) + 1)):
                snap.save()
                snap.transform(moved((n - self.scroll) * w, 0))
                snap.append_node(self._cells)
                snap.restore()
            snap.pop()
        if pages > 1:
            r, step = 3.5 * self.k, 26 * self.k
            for n in range(pages):
                x, y = w / 2 + (n - (pages - 1) / 2) * step, h - BOTTOM * self.k / 2
                snap.push_rounded_clip(rounded(x - r, y - r, 2 * r, 2 * r, r))
                snap.append_color(rgba(1, 1, 1, 0.4 + 0.6 * max(0.0, 1.0 - abs(n - self.scroll))), rect(x - r, y - r, 2 * r, 2 * r))
                snap.pop()
        held = self._drag["card"] if self._drag and self._drag["card"] is not None else None
        for group in ([c for c in self.cards.values() if c is not held], [held] if held is not None else []):
            for card in group:
                if card.get_opacity() == 0.0:        # épp a részletablaka nőtt ki belőle
                    continue
                snap.save()
                snap.transform(card.spot)
                card.snapshot_shadow(snap)
                snap.restore()
            for card in group:
                self.snapshot_child(card, snap)
        for child in (self._hint, self._ghost):
            self.snapshot_child(child, snap)

    # ------------------------------------------------------------------ mozgás
    def _run(self):
        if not self._tick:
            self._last = None
            self._tick = self.add_tick_callback(self._step)

    def _step(self, _widget, clock):
        now = clock.get_frame_time() / 1e6
        dt = min(0.05, now - self._last) if self._last is not None else 1 / 60
        self._last = now
        part = 1.0 - math.exp(-dt / GLIDE_S) if self.animated() else 1.0
        busy, d = False, self._drag

        def near(a, b, tiny):
            return b if abs(b - a) < tiny else a + (b - a) * part
        if d is not None and d["what"] == "move":
            busy = self._flip_at_edge(now)
            d["card"].rect = (*self._under_finger(), *d["card"].goal[2:])
        for card in self.cards.values():
            if card.rect is None or (d is not None and d["what"] == "move" and card is d["card"]):
                continue
            card.rect = tuple(near(a, b, 0.4) for a, b in zip(card.rect, card.goal, strict=True))
            busy = busy or card.rect != card.goal
        if d is None or d["what"] != "page":
            scroll = near(self.scroll, float(self.page), 0.0005)
            if scroll != self.scroll:
                self.scroll = scroll
                self._sync_active()
                self._refresh()
                busy = True
        goal = 1.0 if self.arranging else 0.0
        if self._mix != goal:
            self._mix = near(self._mix, goal, 0.01)
            self.dim.set_opacity(self._mix)
            self.dim.set_visible(self._mix > 0.0)
            busy = True
        self.queue_allocate()
        self.queue_draw()
        if not busy:
            self._tick = 0
            self._wake()
        return busy

    def _wake(self):
        """Újra nyugalom van: a mozgó rétegek a következő rajzolással indulnak tovább."""
        if self.still():
            for card in self._active():
                card.queue_draw()

    def go_to(self, page, animate=True):
        self.page = max(0, min(len(self.layout.pages) - 1, page))
        if not animate or not self.animated():
            self.scroll = float(self.page)
            self._sync_active()
            self._refresh()
            self.queue_allocate()
        if self.scroll != self.page:
            self._run()
        self.queue_draw()

    def home_button(self):
        """A Kezdőlap gomb: a részletablak bezárul, a rendezés vége, és az első oldal."""
        self.close_window()
        self.finish()
        self.go_to(0)

    # ------------------------------------------------------------------ koppintás, részletablak
    def _on_tap(self, _gesture, _n, x, y):
        if self.still():
            card, what = self._card_at(x, y)
            if what == "card":
                card.tap()

    def open_window(self, card, view):
        """Egy widget részletablaka; egyszerre egy van nyitva."""
        if self.window is None:
            self.window = Window(card, view)
            self.app.home_page.add_overlay(self.window)
            self.app.sync_nav_state()

    def close_window(self, animate=True):
        """Igaz, ha volt mit bezárni."""
        if self.window is None:
            return False
        self.window.close(animate and self.animated())
        return True

    def window_closed(self):
        window, self.window = self.window, None
        self.app.home_page.remove_overlay(window)
        self.app.sync_nav_state()
        self._wake()

    # ------------------------------------------------------------------ rendezés
    def start_arranging(self):
        if self.arranging:
            return
        self.arranging = True
        pth_event_log.log_event("ui", "arrange_start", "widget_board", pages=len(self.layout.pages))
        self._show_arranging()

    def finish(self):
        """A rendezés vége; az elrendezés minden kilépésnél megmarad."""
        if not self.arranging:
            return
        self._end_drag()
        self.arranging = False
        self._shadows = {}                           # a rendezés közben kipróbált méreteké nem kell tovább
        self.page = self.layout.prune(self.page)
        self.scroll = min(self.scroll, float(len(self.layout.pages) - 1))
        self.store.save(self.layout)
        pth_event_log.log_event("ui", "arrange_end", "widget_board", pages=len(self.layout.pages),
                                widgets=sum(map(len, self.layout.pages)))
        self._show_arranging()

    def _show_arranging(self):
        self.say("")
        for card in self.cards.values():
            card.set_arranging(self.arranging)
        if self.tray is not None:
            self.tray.show(self.arranging)
        self._sync_cards()
        self.app._sync_timer_card()                  # rendezés közben a futó időzítő kártyája sem takar
        self._run()

    def add(self, kind):
        item = self.layout.add(self.page, kind, self.specs[kind])
        if item is None:
            self.say("Ezen az oldalon nincs több hely")
            return
        self._sync_cards()
        self.store.save(self.layout)

    def take_off(self, item_id):
        self._end_drag()
        self.layout.remove(item_id)
        self._sync_cards()
        self.store.save(self.layout)

    def new_page(self):
        n = self.layout.empty_page()
        if n is None:
            self.say("Legfeljebb öt oldal lehet")
            return
        self.go_to(n)
        self.say("Új, üres oldal. Ha üresen marad, eltűnik")

    def reset(self):
        """Alaphelyzet; amit a program nem ismer, az megmarad a fájlban."""
        parked = self.layout.parked
        self.layout = type(self.layout).parse(widget_list.DEFAULT, self.specs)
        self.layout.parked += parked
        self._sync_cards()
        self.go_to(0)
        self.store.save(self.layout)

    def say(self, text, ghost=False):
        """Rövid üzenet a képernyő tetején; `ghost`: a legkisebb méret szaggatott kerete is látszik."""
        if self._note_src:
            GLib.source_remove(self._note_src)
            self._note_src = 0
        self.note.set_label(text)
        self.note.set_visible(bool(text))
        self._ghost.set_visible(ghost)
        if text:
            self._note_src = GLib.timeout_add(int(NOTE_S * 1000), self._note_over)

    def _note_over(self):
        self._note_src = 0
        self.say("")
        return False

    # ------------------------------------------------------------------ az ujj
    def _connect_touch(self):
        hold = Gtk.GestureLongPress(propagation_phase=Gtk.PropagationPhase.CAPTURE, button=1)
        hold.connect("pressed", self._on_hold)
        self.add_controller(hold)
        self._finger = drag = Gtk.GestureDrag(propagation_phase=Gtk.PropagationPhase.CAPTURE, button=1)
        drag.connect("drag-begin", self._on_begin)
        drag.connect("drag-update", self._on_move)
        drag.connect("drag-end", lambda _g, dx, dy: self._on_end(dx))
        drag.connect("cancel", lambda *_: self._end_drag(undo=True))
        self.add_controller(drag)
        tap = Gtk.GestureClick(button=1)
        tap.connect("released", self._on_tap)
        self.add_controller(tap)

    def _card_at(self, x, y):
        """(kártya, mi van az ujj alatt) az aktuális oldalon; az X és a fogantyú a szomszéd kártya fölött is él."""
        hits = []
        for item in self.layout.pages[self.page]:
            card = self.cards[item.id]
            if card.rect is None:
                continue
            what = card.control_at(x + self.scroll * self.get_width() - card.rect[0], y - card.rect[1])
            if what is not None:
                hits.append((what == "card", len(hits), card, what))
        return min(hits)[2:] if hits else (None, None)

    def _on_hold(self, _g, x, y):
        if self.arranging or (self._drag and self._drag["what"] == "page"):
            return
        self.start_arranging()
        self._finger.set_state(Gtk.EventSequenceState.CLAIMED)      # ugyanaz az ujj rögtön viheti is a widgetet
        card, _what = self._card_at(x, y)
        if card is not None:
            self._begin("move", x, y, card)

    def _on_begin(self, gesture, x, y):
        self._drag = None
        if not self.arranging:
            edge = pth_ds.dp(36)                     # a képernyő széle a Vissza mozdulaté
            if len(self.layout.pages) > 1 and edge < x < self.get_width() - edge:
                self._drag = {"what": "wait", "card": None, "x": x, "y": y, "from": self.scroll, "speed": []}
            return
        card, what = self._card_at(x, y)
        if what == "drop":
            return                                   # a gomb dolga
        if card is None:
            self._drag = {"what": "wait", "card": None, "x": x, "y": y, "from": self.scroll, "speed": []}
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._begin("size" if what == "size" else "move", x, y, card)

    def _begin(self, what, x, y, card):
        shift = self.scroll * self.get_width()
        self._drag = {"what": what, "card": card, "item": card.item, "x": x, "y": y, "at": (x, y),
                      "grab": (x + shift - card.rect[0], y - card.rect[1]), "before": [list(p) for p in self.layout.pages],
                      "page": self.page, "edge": None, "tried": None}
        self.say("")
        self._run()

    def _on_move(self, gesture, dx, dy):
        d = self._drag
        if d is None:
            return
        if d["what"] == "wait":
            if max(abs(dx), abs(dy)) < pth_swipe.LOCK_PX:
                return
            if abs(dx) < abs(dy):
                self._drag = None
                return
            d["what"] = "page"
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        pth_ds.note_h_drag()                         # a képernyő szélén kezdett húzás ne legyen Vissza is
        if d["what"] == "page":
            now = time.monotonic()
            d["speed"] = [s for s in d["speed"] if now - s[0] < 0.15] + [(now, dx)]
            if self.animated():
                to, last = d["from"] - dx / max(1, self.get_width()), len(self.layout.pages) - 1
                self.scroll = to * RUBBER if to < 0 else last + (to - last) * RUBBER if to > last else to
                self._sync_active()
                self._refresh()
                self.queue_allocate()
                self.queue_draw()
            return
        d["at"] = (d["x"] + dx, d["y"] + dy)
        if d["what"] == "move":
            self._try_move()
        else:
            self._try_size(dx, dy)
        self._run()

    def _on_end(self, dx):
        d = self._drag
        if d is not None and d["what"] == "page":
            speed = pth_swipe.compute_release_velocity(d["speed"], now=time.monotonic())
            fling = abs(speed) > pth_swipe.FLING_PX_PER_S and speed * dx > 0
            if abs(dx) > PAGE_FRAC * self.get_width() or (fling and abs(dx) > pth_swipe.MIN_FLING_DY_PX):
                self.go_to(round(d["from"]) - (1 if dx > 0 else -1))
        self._end_drag()

    def _end_drag(self, undo=False):
        """Az ujj felemelve: ami érvényes volt, megmarad és mentődik, a kártya a helyére csúszik."""
        d, self._drag = self._drag, None
        self._ghost.set_visible(False)
        if d is None:
            return
        if d["what"] in ("move", "size"):
            if undo:
                self.layout.pages = d["before"]
            n, _item = self.layout.find(d["item"].id)
            if n is not None:
                self.page = n                        # ha a mozdulat nem volt érvényes, vissza az eredeti oldalra
            self._aim()
            if self.layout.pages != d["before"]:
                self.store.save(self.layout)
        self._run()

    # ------------------------------------------------------------------ mozdulatok
    def _under_finger(self):
        """A húzott kártya bal fölső sarka a tábla teljes szélességében."""
        d = self._drag
        return d["at"][0] + self.scroll * self.get_width() - d["grab"][0], d["at"][1] - d["grab"][1]

    def _try_move(self):
        d = self._drag
        left, up = self._under_finger()
        x, y = self._grid.cell_at(left - self.page * self.get_width(), up)
        self._try(inside(replace(d["item"], x=x, y=y)), "Ezen az oldalon nincs több hely")

    def _try_size(self, dx, dy):
        d = self._drag
        item, (least_w, least_h) = d["item"], d["item"].least
        _x, _y, w, h = self._grid.rect(item.x, item.y, item.w, item.h)
        cols, rows = self._grid.span(w + dx, h + dy)
        small = cols < least_w or rows < least_h
        size = replace(item, w=max(least_w, min(COLS - item.x, cols)), h=max(least_h, min(ROWS - item.y, rows)))
        self._try(size, "Nincs több hely ezen az oldalon")
        if small and not self._ghost.get_visible():
            name = d["card"].cls.name if d["card"].cls else "Widget"
            self.say(f"{name}: ez a legkisebb mérete, {least_w} × {least_h} kocka", ghost=True)
        elif not small and self._ghost.get_visible():
            self.say("")

    def _try(self, item, refusal):
        """A húzás mostani állása. Mindig a mozdulat előtti elrendezésből indul, így elengedésig a többi widget
        eredeti helye sem vész el; ha nem fér el, minden visszaáll."""
        d = self._drag
        if d["tried"] == (self.page, item):
            return
        d["tried"] = self.page, item
        pages = [[i for i in p if i.id != item.id] for p in d["before"]]
        solved = solve(pages[self.page], item)
        if solved is None:
            self.layout.pages = [list(p) for p in d["before"]]
            self.say(refusal)
        else:
            pages[self.page] = solved
            self.layout.pages = pages
        self._aim()

    def _flip_at_edge(self, now):
        """A képernyő szélén tartott widget átmegy a szomszéd oldalra; igaz, amíg erre vár."""
        d, w = self._drag, self.get_width()
        x = d["at"][0]
        step = 1 if x > w - EDGE * self.k else -1 if x < EDGE * self.k else 0
        if not step or not 0 <= self.page + step < len(self.layout.pages):
            d["edge"] = None
            return False
        if d["edge"] is None:
            d["edge"] = now
        elif now - d["edge"] >= EDGE_HOLD_S:
            d["edge"] = now + 0.3                    # a következő lapozásig hosszabb a várakozás
            self.page += step
            self._try_move()
        return True

    # ------------------------------------------------------------------ leállás
    def stop(self):
        self.close_window(animate=False)
        self._alive = False
        self._link_home()
        for card in list(self.cards.values()):
            card.drop()
        self.cards = {}
        if self._studio is not None:
            self._studio.stop()
        self.store.flush()
