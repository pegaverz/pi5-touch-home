#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap widgetjei: rács, oldalak, lapozás és rendezés ujjal.

A tábla a felső állapotsor és az appsor között ül. A widgetekről csak a `widget_base.Widget` felületét
ismeri; az elrendezés szabályai a GTK nélküli `widget_layout.py`-ban vannak. Mozgás közben csak a kártyák
helye változik, a képük nem; ha minden a helyén van, a képkocka-óra megáll.

Hogy a tábla él-e, azt egy helyen a `check()` dönti el (widget_life.py). Ha él, a látszó oldal képei azonnal
frissülnek, a szomszéd oldalaké és a részletablakoké utánuk, ráérősen (`_chore`). Ha nem él, semmi nem fut.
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
import widget_life as life  # noqa: E402
import widget_list  # noqa: E402
from widget_base import AWAY, RADIUS, Card, Widget, card_shadow, faded, moved, rect, rgba, rounded  # noqa: E402
from widget_layout import COLS, ROWS, ROWS_BAR, Grid, Plans, Store, inside, solve  # noqa: E402
from widget_scene import BIG, MOVING, NEAR, SEEN, Studio  # noqa: E402
from widget_window import Sheet, Window, clipped, paint  # noqa: E402

TOP, BOTTOM = 12, 19            # a rács és az állapotsor, illetve az appsor közti hely, dp
GLIDE_S = 0.07                  # ennyi idő alatt teszi meg minden mozgás a hátralévő útja kétharmadát
LIFT = 0.03                     # a felemelt kártya ennyivel nagyobb
PAGE_FRAC = 0.11                # a szélesség ekkora részét húzva vált oldalt
RUBBER = 0.2                    # az első és az utolsó oldalon túl ennyire követi az ujjat
EDGE, EDGE_HOLD_S = 40, 0.45    # a képernyő szélén ennyi ideig tartott widget átmegy a szomszéd oldalra
CHORE_MS = 40                   # a ráérős lépések közti szünet: közte minden más sorra kerül
WAIT_S = 0.012                  # előkerüléskor legfeljebb ennyit vár a friss képre (egy képkockánál rövidebb)
NOTE_S = 1.8
SWITCH_WAIT_S = 1.5             # váltáskor legfeljebb ennyit várnak a kártyák az új képükre (a Pi-n pár képkocka)
PACE_MOVING = 0.5               # lapozás és ablaknyílás közben a mozgó rétegek ennyivel ritkábban lépnek
PACE_BEHIND = 0.5               # a nyitott részletablak mögött is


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
        self.plans = self.store.load(self.specs, widget_list.DEFAULT, self._rows())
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
        self._stretch = False                    # a következő méretváltásra a kártyák átcsúsznak az új helyükre
        self._switch = None                      # váltás az új képekre várva: (a kártyák, meddig várnak)
        self._dock_light = 1.0                   # mennyire látszik a Kezdőlapra visszaérkező appsor
        self._gliding = False                    # úton vannak a kártyák, a lapozás vagy a rendezés sötétje
        self._note_src = self._chore_src = self._watch = 0
        self._last = None
        self.sight = life.Sight()
        self.frames = life.Frames(self, lambda: self.sight.ask(time.monotonic()), self.sight.got)
        self.touched = {}                        # ami változott, amióta a réteg utoljára kirajzolta (live_home.py)
        self._rehearsed = set()                  # amit a rajzoló már ismer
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

    @property
    def layout(self):
        """A látszó elrendezés."""
        return self.plans.view

    def _rows(self):
        return ROWS_BAR if self.app.dock.on else ROWS

    # ------------------------------------------------------------------ amit a kártyák használnak
    def studio(self, make=True):
        if self._studio is None and make:
            self._studio = Studio(self, lambda ev, **kw: pth_event_log.log_event("ui", ev, "widget_scene", ok=False, **kw))
        return self._studio

    def drawing(self):
        """Dolgozik-e most a képkészítő szál."""
        return self._studio is not None and self._studio.busy()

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
        if self.plans.keep(item_id, settings):
            self.store.save(self.plans)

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
        near = [c for c in self.cards.values() if c.level == NEAR]
        self._follow(i for c in self._active() + near if c.widget is not None for i in c.widget.entities())

    def _follow(self, ids):
        ids = frozenset(ids)
        if self._ha is not None and ids != self._followed:
            self._followed = ids
            self._ha.follow(ids)

    def _cards(self):
        return list(self.cards.values()) + (self.tray.cards() if self.tray is not None else [])

    def _active(self):
        return [c for c in self._cards() if c.active]

    def _on_home(self, event, _data):
        if event == "snapshot":
            for card in self._cards():
                if card.level != AWAY:
                    card.home_changed()
            if self.window is not None:
                self.window.home_changed()
            self.later()

    # ------------------------------------------------------------------ látszik-e, friss-e
    def moving(self):
        return (self._gliding or self._drag is not None or self.sight.layer is not None
                or (self.window is not None and self.window.busy()))

    def still(self):
        """Nyugalomban van-e: ilyenkor lehet koppintani."""
        return self._alive and not self.arranging and not self.moving() and self.window is None

    def pace(self, front=False):
        """Milyen gyorsan lépjenek most a mozgó rétegek (0: álljanak). `front`: a nyitott részletablaké."""
        if not self._alive or self.arranging:
            return 0.0
        if self.moving():
            return PACE_MOVING
        return PACE_BEHIND if self.window is not None and not front else 1.0

    def motion_changed(self):
        """Elindult vagy megállt egy nagy mozgás: közben csak az készül, ami látszik."""
        if self._studio is not None:
            self._studio.quiet(self._alive and self.moving())
        self.later()

    @property
    def alive(self):
        return self._alive

    def covered(self):
        """Biztosan takarja valami: teljes méretű app vagy a képkeret. Amit innen nem látni (például két félre tett ablak), azt a
        kompozitor mondja meg (life.Sight)."""
        frame = getattr(self.app, "photo_frame", None)
        if frame is not None and frame.is_open():
            return True
        wins = [w for w in getattr(self.app, "_toplevel_monitor_wins", None) or ()
                if not w.get("minimized") and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))]
        return any(w.get("maximized") or w.get("fullscreen") for w in wins)

    def tick(self, now):
        """A launcher másodperces órája; az új perc, hely vagy időzóna elavulttá teszi a képeket."""
        state = now.date(), now.hour, now.minute, self.place(), self.animated()
        if state != self._state:
            self._state = state
            self._late = self._late or bool(self._old(SEEN))       # az előző perc sem készült el
            self.version += 1
            if self.window is not None and self._alive:
                self.window.refresh()
        self.check()
        self._link_home()

    def check(self):
        """Él-e a tábla. Mindig ez dönt: ablakváltáskor, másodpercenként, és amikor egy réteg megjelenik vagy eltűnik."""
        covered = self.covered()
        self._set_alive(self.sight.seen(self.get_mapped(), covered, time.monotonic()), covered)
        if self.sight.starved and not self._watch:           # a kompozitor akkor ad képkockát, ha újra látszik
            self._watch = self.add_tick_callback(self._back)
        if self._alive and self._old(SEEN):
            self.frames.add(self._freshen)

    def _back(self, _widget, _clock):
        self._watch = 0
        self.sight.got()
        self.check()
        return False

    def _old(self, *levels):
        return [c for c in self._cards() if c.level in levels and c.version != self.version]

    def _freshen(self, _now):
        if self._alive:
            self._refresh()
        return False

    def about_to_show(self):
        """Mindjárt előkerül (gomb, kézmozdulat, záródó takarás): addigra éljen és legyen friss. Ha mégsem, a `check`
        pár másodperc múlva megállítja."""
        self.sight.soon(time.monotonic())
        self._set_alive(True, False)
        self._refresh()

    def show_through(self, on):
        """Egy réteg mutatja a Kezdőlapot, amíg a saját ablakát app takarja (live_home.py)."""
        self.sight.layer = on or None
        self.touched.clear()
        self.frames.lead(bool(on))
        if on:
            self._set_alive(True, False)
            self._refresh()
            self.motion_changed()
        else:
            self.check()
            self._wake()

    def touch(self, widget):
        """Valami változott a képen."""
        if self.sight.layer is not None:
            self.touched[widget] = True
        elif self._alive:
            self.sight.ask(time.monotonic())

    def _refresh(self):
        """A látszó kártyák frissítése most, a többié később."""
        late, self._late = self._late, False
        self.app.backdrop.refresh(late)
        old = self._old(SEEN)
        for card in old:
            card.refresh()
        if late and self._studio is not None:
            for card in self._active():
                card.image.motion.catch_up()
                card.image.motion.prime(SEEN)
            self._studio.wait(WAIT_S)
            for card in old:
                card.image.settle()
        self.later()

    def _on_map(self):
        self.about_to_show()
        self.check()

    def _on_unmap(self):
        self.finish()
        self.sight.gone()
        self.check()

    def _set_alive(self, on, covered):
        if on == self._alive:
            return
        self._alive = on
        if on:
            self._late = True
            self.app._pace()
        else:
            self.app.backdrop.pause()
            if covered or not self.get_mapped():
                self.close_window(animate=False)
                self.finish()
            if covered and self.get_mapped():        # app van előtte: visszatéréskor az első oldal várja
                self.go_to(0, animate=False)
            if self._chore_src:
                GLib.source_remove(self._chore_src)
                self._chore_src = 0
        self._sync_active()
        if not on and self._switch is not None:      # a váltást már nem látja senki
            self._arrive()
        self.motion_changed()

    def _sync_active(self):
        first, last = math.floor(self.scroll + 0.001), math.ceil(self.scroll - 0.001)
        for n, page in enumerate(self.layout.pages):
            near = min(abs(n - first), abs(n - last), abs(n - self.page)) <= 1
            level = AWAY if not self._alive else SEEN if first <= n <= last else NEAR if near else AWAY
            for item in page:
                self.cards[item.id].set_level(level)
        self._link_home()

    # ------------------------------------------------------------------ ráérős munka
    def later(self):
        if self._alive and not self._chore_src and not self.moving():
            self._chore_src = GLib.timeout_add(CHORE_MS, self._chore, priority=GLib.PRIORITY_LOW)

    def _chore(self):
        """Egyszerre egy kis lépés, és csak nyugalomban: előbb a szomszéd oldalak képe, aztán a rajzoló felkészítése,
        végül a részletablakok képe."""
        bar = getattr(self.app, "topbar", None)
        if self._alive and bar is not None and bar.moving:
            return True                     # a felső sáv mozgása előbbre való
        if self._alive and not self.moving() and not self.arranging and self._work():
            return True
        self._chore_src = 0
        return False

    def _work(self):
        old = self._old(NEAR)
        if old:
            old[0].refresh(NEAR)
            return True
        studio = self.studio()
        if not studio.gpu or not self.animated():
            return False
        if "scenes" not in self._rehearsed:
            self._rehearsed.add("scenes")
            studio.warm(dict.fromkeys(s for c in self.widgets.values() if c for s in (c.scene, *c.extras) if s))
            return True
        if self._rehearse():
            return True
        room = self._trim()
        for card in self._active():
            sheet = self.sheet_of(card) if not card.preview else None
            if sheet is not None and sheet.due() and (sheet.bytes() or room > sheet.need()):
                sheet.update(True, BIG)
                return True
        return False

    def sheet_of(self, card):
        """A kártya részletablaka, vagy None, ha most nincs mit megnyitni."""
        if not card.opens():
            if card.sheet is not None and card.sheet.window is None:
                card.drop_sheet()
        elif card.sheet is None:
            view = card.detail()
            card.sheet = Sheet(card, view) if view is not None else None
        return card.sheet

    def _trim(self):
        """A képek a felső határ alatt maradnak; visszaadja, mennyi hely van még (bájt)."""
        free = life.free_memory()
        limit = life.LIMIT if free is None or free > life.SPARE else 0
        cards, open_sheet = list(self.cards.values()), self.window.sheet if self.window is not None else None
        paper = self.app.backdrop.bytes()
        fixed = paper + sum(c.image.bytes() for c in cards if c.level != AWAY)
        spare = [(life.FAR, c.image.bytes(), c.forget) for c in cards if c.level == AWAY]
        spare += [(life.BIG, c.sheet.bytes(), c.drop_sheet) for c in cards if c.sheet is not None and c.sheet is not open_sheet]
        for drop in life.overflow(fixed, spare, limit):
            drop()
        return limit - paper - sum(c.image.bytes() + (c.sheet.bytes() if c.sheet is not None else 0) for c in cards)

    # ------------------------------------------------------------------ a rajzoló felkészítése
    def render(self, draw, w, h, parts=()):
        """Amit a `draw(snapshot)` rajzol, egy w × h-s képen; None, ha üres. `parts`: ezek a részei külön is kirajzolódnak."""
        snap = Gtk.Snapshot()
        draw(snap)
        node, renderer = snap.to_node(), self.get_native().get_renderer()
        if node is None:
            return None
        for part in parts:
            renderer.render_texture(node, rect(*map(round, part)))
        return renderer.render_texture(node, rect(0, 0, round(w), round(h)))

    def _rehearse(self):
        """Ami lapozáskor, nyíláskor vagy felhúzáskor jön elő először, azt a rajzoló már most megismeri: az árnyalók
        fordítása és a betűk feltöltése a mozgás közepén akadás lenne. Egy hívás egy lépés; igaz, ha volt."""
        bar = getattr(self.app, "topbar", None)
        if "bar" not in self._rehearsed and bar is not None:
            self._rehearsed.add("bar")
            bar.rehearse(self.render, self.app.home_page)
            return True
        near = [c for c in self.cards.values() if c.level == NEAR and not c.failed]
        keys = {(c.item.id, c.size, c.image.motion.names()) for c in near}
        if keys - self._rehearsed and all(c.image.texture is not None and c.image.motion.ready() for c in near):
            self._rehearsed |= keys
            self._slide(near)
            return True
        for card in self.cards.values():
            sheet = card.sheet
            if sheet is not None and "sheet" not in self._rehearsed and sheet.ready():
                self._rehearsed.add("sheet")
                self._rehearsing = [0.1, 0.3, 0.7, 1.0]
            if sheet is not None and sheet.ready() and self._rehearsing:
                e = self._rehearsing.pop()
                self._grow(card, e)
                return True
        layer = getattr(self.app, "live_home", None)
        if "layer" not in self._rehearsed and layer is not None:
            if self._layer_steps is None:
                self._layer_steps = layer.rehearse(self)
            if next(self._layer_steps, None) is None:
                self._rehearsed.add("layer")
            return True
        return False

    _rehearsing = ()
    _layer_steps = None     # a réteg próbakockái, hívásonként egy

    def _slide(self, near):
        """A Kezdőlap félig ellapozva. A rajzolónak más árnyaló kell egy egész kártyához, mint amikor az újrarajzolt rész
        a sarkát vágja el, vagy csak a belsejéből való: mindhárom előjön."""
        w, h, page = self.get_width(), self.get_height(), self.app.home_page
        left, up = self.translate_coordinates(page, 0, 0) or (0, 0)
        first = min(near, key=lambda c: c.goal[0])
        shift = first.goal[0] - 0.4 * w

        def draw(snap):
            snap.save()
            snap.transform(moved(-left, -up))
            page.get_parent().snapshot_child(page, snap)
            snap.restore()
            self._dots(snap, shift / w)
            for card in (*self._active(), *near):
                if card.image.texture is not None and card.goal is not None:
                    snap.save()
                    snap.transform(moved(card.goal[0] - shift, card.goal[1]))
                    card.rehearse(snap)
                    snap.restore()
        self.render(draw, w, h, self._cuts(first.goal[0] - shift, *first.goal[1:]))

    def _grow(self, card, e):
        """A részletablak a kinövés `e` pillanatában a Kezdőlap fölött, és egy átúszó kép."""
        sheet, page = card.sheet, self.app.home_page
        text = self.render(lambda snap: snap.append_node(sheet.node), *sheet.place[2:]) if e < 1.0 else None
        start = card.rect

        def draw(snap):
            page.get_parent().snapshot_child(page, snap)
            clipped(snap, start, RADIUS * self.k, lambda: faded(snap, *[sheet.image.texture] * 2, rect(*start), 0.5))
            paint(snap, sheet, card.image, start, e, text, text)
        self.render(draw, *self.space(), self._cuts(*start) if e == 1.0 else ())

    def _cuts(self, x, y, w, h):
        """Egy kártya sarkát elvágó és egy csak a belsejéből való rész."""
        r = RADIUS * self.k
        return (x + r / 2, y + r / 2, w / 2, h / 2), (x + r, y + r, w / 2, h - 2 * r)

    def space(self):
        """A részletablak helye: a Kezdőlap mérete képpontban."""
        page = self.app.home_page
        return page.get_width(), page.get_height()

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
                card.item, card.goal = item, (x + n * self._size[0], y, w, h)
                if card.rect is None or not (self.animated() or self._switch):
                    card.rect = card.goal
                card.set_size((item.w, item.h, w, h))
        self._run()

    def glide_next(self):
        """A rendezés tálcája jön vagy megy: a sorok magassága változik, a widgetek helye kockában nem."""
        self._stretch = True

    # ------------------------------------------------------------------ az appsor átköltözött
    def dock_moved(self):
        """A rács sorainak száma követi, hol vannak az appok. Magától a fájlba semmi nem íródik. Amíg egy widget az ujj
        alatt van, a váltás megvárja az elengedését."""
        rows = self._rows()
        if rows == self.plans.rows or (self._drag is not None and self._drag["what"] in ("move", "size")):
            return
        if self.window is not None and self.window.to == 0.0:
            self.close_window(animate=False)         # épp a régi helyére csukódna
        w, seen = self.get_width(), self._on_screen()
        page = self.plans.show(rows, self.page)
        step, self.page = page - self.page, page
        self.scroll += step                          # a widgetek a képernyőn maradnak ott, ahol vannak
        if self._drag is not None and "from" in self._drag:
            self._drag["from"] += step
        for card in self.cards.values():
            if card.rect is not None:
                card.rect = (card.rect[0] + step * w, *card.rect[1:])
        pth_event_log.log_event("ui", "widget_rows", "widget_board", rows=rows, pages=len(self.layout.pages))
        size = self._room()
        if size is None:                             # még sosem volt elrendezve: az első kép már ezzel készül
            self._sync_active()
            return
        smooth = self._alive and self.sight.layer is None
        if smooth:
            for card in seen:
                card.hold_still(True)
            self._switch = seen, None
            if not self.app.dock.on and not self.arranging and self.animated():
                self._dock_light = 0.0
                self.app.dock_wrap.set_opacity(0.0)
        self._stretch = smooth
        self._lay(*size)
        self._sync_active()
        self._aim()
        if smooth:
            self._refresh()
            before, seen = seen, seen + [c for c in self._on_screen(goal=True) if c not in seen]
            for card in seen:
                if card.active:
                    card.image.motion.prime(SEEN)    # a mozgó rétegei is az új mérethez
                else:
                    card.refresh(MOVING)             # a szomszéd oldalra megy: odáig az is jól nézzen ki
            cold = any(c.image.texture is None and not c.failed for c in before)      # induláskor: még nincs mi miatt várni
            self._switch = seen, time.monotonic() + (0.0 if cold else SWITCH_WAIT_S)
            self._run()
        else:
            self._arrive()

    def _room(self):
        """A tábla mérete az appsor mostani helyével, mielőtt a GTK elrendezné; None, ha a Kezdőlap még nem volt elrendezve."""
        mid, dock = self.get_parent(), self.app.dock_wrap
        box = mid.get_parent()
        ok, r = mid.compute_bounds(box)
        if not ok or self._grid is None:
            return None
        below = dock.measure(Gtk.Orientation.VERTICAL, -1)[1] if dock.get_visible() else 0
        # Egy szélesebb oldal (a Beállítások nagy méretben) a rejtett Kezdőlapot is a képernyőnél szélesebbre húzhatja
        return min(self.get_width(), self.app._current_monitor_size()[0]), max(1, round(box.get_height() - r.get_y() - below))

    def _on_screen(self, goal=False):
        """A kártyák, amelyek most látszanak, vagy (`goal`) amelyek a helyükre érve fognak."""
        w = self.get_width()
        spots = ((c, c.goal if goal else c.rect) for c in self.cards.values())
        shift = (self.page if goal else self.scroll) * w
        return [c for c, r in spots if r is not None and r[0] + r[2] > shift and r[0] < shift + w]

    def _arrive(self):
        """A váltás vége mozgás nélkül: minden a helyén, és a következő megjelenéshez a kép is készül."""
        self._switch = None
        for card in self.cards.values():
            card.rect = card.goal or card.rect
            card.hold_still(False)
        self._light_dock(1.0)
        if self._studio is not None:
            for item in self.layout.pages[self.page]:
                card = self.cards[item.id]
                if not card.active:
                    card.refresh(NEAR)
        self.queue_allocate()
        layer = self.sight.layer
        if layer is not None:
            layer.renew()

    def _light_dock(self, light):
        self._dock_light = light
        if not self.arranging:                       # rendezés közben a tálca van a helyén
            self.app.dock_wrap.set_opacity(light)

    def _switched(self, now):
        """Elindulhatnak-e a kártyák: mind az új képével, egyszerre."""
        cards, until = self._switch
        if until is None or (now < until and not all(c.failed or c.image.settled() for c in cards)):
            return False
        self._switch = None
        for card in self.cards.values():
            card.hold_still(False)
        return True

    def _lay(self, w, h):
        self._size = w, h, self.plans.rows
        self._grid, self._cells, self._shadows = Grid(w, h, self.k, TOP, BOTTOM, self.plans.rows), None, {}

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, w, h, _baseline):
        if self._grid is None or self._size != (w, h, self.plans.rows):
            self._lay(w, h)
            for card in self.cards.values() if not (self._stretch and self._alive) else ():
                card.rect = None
            self._aim()
        self._stretch = False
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
        for n in range(COLS * self.plans.rows):
            x, y, w, h = self._grid.rect(n % COLS, n // COLS, 1, 1)
            snap.push_rounded_clip(rounded(x, y, w, h, RADIUS * self.k))
            snap.append_color(rgba(1, 1, 1, 0.08), rect(x, y, w, h))
            snap.pop()
        return snap.to_node()

    def _dots(self, snap, scroll):
        """Hányadik oldal; egy oldalnál semmi."""
        w, h, pages = self.get_width(), self.get_height(), len(self.layout.pages)
        r, step = 3.5 * self.k, 26 * self.k
        for n in range(pages if pages > 1 else 0):
            x, y = w / 2 + (n - (pages - 1) / 2) * step, h - BOTTOM * self.k / 2
            snap.push_rounded_clip(rounded(x - r, y - r, 2 * r, 2 * r, r))
            snap.append_color(rgba(1, 1, 1, 0.4 + 0.6 * max(0.0, 1.0 - abs(n - scroll))), rect(x - r, y - r, 2 * r, 2 * r))
            snap.pop()

    def do_snapshot(self, snap):
        self.sight.got()
        w, pages = self.get_width(), len(self.layout.pages)
        if self._mix > 0.0:
            self._cells = self._cells or self._cell_node()
            snap.push_opacity(self._mix)
            for n in range(max(0, math.floor(self.scroll)), min(pages, math.ceil(self.scroll) + 1)):
                snap.save()
                snap.transform(moved((n - self.scroll) * w, 0))
                snap.append_node(self._cells)
                snap.restore()
            snap.pop()
        self._dots(snap, self.scroll)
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
        if not self._gliding:
            self._gliding, self._last = True, None
            self.motion_changed()
            self.frames.add(self._step)

    def _step(self, now):
        dt = min(0.05, now - self._last) if self._last is not None else 1 / 60
        self._last = now
        part = 1.0 - math.exp(-dt / GLIDE_S) if self.animated() else 1.0
        busy, d = False, self._drag

        def near(a, b, tiny):
            return b if abs(b - a) < tiny else a + (b - a) * part
        if d is not None and d["what"] == "move":
            busy = self._flip_at_edge(now)
            d["card"].rect = (*self._under_finger(), *d["card"].goal[2:])
        wait = self._switch is not None and not self._switched(time.monotonic())
        busy = busy or wait
        if not wait and self._dock_light < 1.0:
            self._light_dock(near(self._dock_light, 1.0, 0.01))
            busy = True
        for card in self.cards.values():
            if wait or card.rect is None or (d is not None and d["what"] == "move" and card is d["card"]):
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
            self._gliding = False
            self._wake()
        return busy

    def _wake(self):
        """Újra nyugalom van: a mozgó rétegek a következő rajzolással a saját ütemükben mennek, és jöhet a ráérős munka."""
        for card in self._active():
            card.redraw()
        self.motion_changed()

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

    def _on_press(self, _gesture, _n, x, y):
        """Az ujj letételekor: ha a részletablak képe mégsem kész, most induljon."""
        if self._alive and not self.arranging and not self._gliding and self.window is None:
            card, what = self._card_at(x, y)
            sheet = self.sheet_of(card) if what == "card" else None
            if sheet is not None and not sheet.ready():
                sheet.hurry()

    def open_window(self, card):
        """Egy widget részletablaka; egyszerre egy van nyitva."""
        sheet = self.sheet_of(card) if self.window is None else None
        if sheet is None:
            return
        sheet.hurry()
        self.window = Window(card, sheet)
        self.app.home_page.add_overlay(self.window)
        self.app.sync_nav_state()
        self.window.home_changed()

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
        self.store.save(self.plans)
        pth_event_log.log_event("ui", "arrange_end", "widget_board", pages=len(self.layout.pages),
                                widgets=sum(map(len, self.layout.pages)))
        self._show_arranging()

    def _show_arranging(self):
        self.say("")
        for card in self.cards.values():
            card.set_arranging(self.arranging)
        self.app.dock_room(self.arranging)
        if self.tray is not None:
            self.tray.show(self.arranging)
        self._sync_cards()
        self.app._sync_timer_card()                  # rendezés közben a futó időzítő kártyája sem takar
        self._run()

    def add(self, kind):
        if self.layout.crowded(self.page):           # az appsor átköltözésekor nem fért el minden öt oldalon
            self.say("Már öt oldal betelt. Előbb vegyél le egy widgetet")
            return
        item = self.plans.add(self.page, kind, self.specs[kind])
        if item is None:
            self.say("Ezen az oldalon nincs több hely")
            return
        self._sync_cards()
        self.store.save(self.plans)

    def take_off(self, item_id):
        self._end_drag()
        self.plans.remove(item_id)
        self._sync_cards()
        self.store.save(self.plans)

    def new_page(self):
        n = self.layout.empty_page()
        if n is None:
            self.say("Legfeljebb öt oldal lehet")
            return
        self.go_to(n)
        self.say("Új, üres oldal. Ha üresen marad, eltűnik")

    def reset(self):
        """Alaphelyzet, mindkét elrendezésben; amit a program nem ismer, az megmarad a fájlban."""
        parked = self.plans.parked
        self.plans = Plans.fresh(widget_list.DEFAULT, self.specs, self._rows())
        self.plans.parked += parked
        self._sync_cards()
        self.go_to(0)
        self.store.save(self.plans)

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
        tap.connect("pressed", self._on_press)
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
                      "spots": self.layout.spots(),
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
                self.motion_changed()
                return
            d["what"] = "page"
            self.motion_changed()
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
        if d["what"] == "wait":                      # nem lett belőle semmi
            self.motion_changed()
            return
        if d["what"] in ("move", "size"):
            if undo:
                self.layout.pages = d["before"]
            n, _item = self.layout.find(d["item"].id)
            if n is not None:
                self.page = n                        # ha a mozdulat nem volt érvényes, vissza az eredeti oldalra
            self._aim()
            if self.layout.spots() != d["spots"]:
                self.plans.rearranged()
                self.store.save(self.plans)
            self.dock_moved()                        # ha közben átköltözött az appsor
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
        self._try(inside(replace(d["item"], x=x, y=y), self.plans.rows), "Ezen az oldalon nincs több hely")

    def _try_size(self, dx, dy):
        d = self._drag
        item, (least_w, least_h) = d["item"], d["item"].least
        _x, _y, w, h = self._grid.rect(item.x, item.y, item.w, item.h)
        cols, rows = self._grid.span(w + dx, h + dy)
        small = cols < least_w or rows < least_h
        size = replace(item, w=max(least_w, min(COLS - item.x, cols)), h=max(least_h, min(self.plans.rows - item.y, rows)))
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
        solved = solve(pages[self.page], item, self.plans.rows)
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
        for src in (self._chore_src, self._note_src):
            if src:
                GLib.source_remove(src)
        self._chore_src = self._note_src = 0
        self._link_home()
        for card in list(self.cards.values()):
            card.drop()
        self.cards = {}
        if self._studio is not None:
            self._studio.stop()
        self.store.flush()
