#!/usr/bin/env python3
"""Pi5 Touch Home – felhúzás és megállás: az Appváltó jön elő, és az app képe a saját kártyájába simul.

`Still`: megállt-e az ujj (apró remegés belefér, a lassú, de folyamatos húzás nem megállás). `pause_way`: mit tegyen a
megállás a felület mostani állapotában. Mindkettő GTK nélkül.

`Flight`: a mozgás. Az ujj alatti képet addig a `live_home.py` rétege mutatja, amíg az Appváltó ablaka ugyanazzal a képpel
meg nem jelent fölötte; onnantól egyetlen ablak mozog, a réteg eltűnik. Az app a helyén marad és fut, a végén a réteg
Kezdőlapja helyett is ő van az Appváltó fátyla mögött. A kép a kártyán ugyanaz marad, amíg az ablakról készült friss
előnézet át nem veszi a helyét (`Landed`).
"""
import math
import os
import threading

import bar_touch as pth_bar_touch
import design as pth_design
import event_log as pth_event_log
import window_motion as pth_motion

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gsk", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = GLib = Graphene = Gsk = Gtk = pth_ds = None

# Az egység a 720 egység magas kép képpontja, mint a bar_touch.py-ban
STILL_S = 0.3           # ennyi ideig kell állnia az ujjnak
TREMBLE = 9.0           # ennyire térhet el közben az átlagos helyétől
DRIFT = 3.0             # az idő két felének átlagos helye közt ennyi lehet: 20 egység/mp fölött már húzás
LOOK_MS = 30            # ilyen sűrűn nézzük, amíg az ujj lent van (az álló ujj nem küld eseményt)
FLY_S = pth_design.MOTION["switcher_fly"] / 1000      # a többi kártya a CSS-ből, ugyanennyi idő alatt
SCRIM_BY = 0.55         # a mozgás ekkora részére teljes a fátyol; csak utána tűnik el mögüle a Kezdőlap képe
FRESH_AFTER_S = 0.05    # a friss előnézet a mozgás után készül; nyitott billentyűzet után, amikor az ablak már visszanőtt
OSK_AFTER_S = 0.7
FADE_S = 0.16
GIVE_UP_S = 1.0         # ennyi idő alatt meg kell lennie a kártyáknak

BLOCKED = ("first_run", "asked", "switcher", "quick_settings", "home_panel", "apps_panel", "photo_frame", "clean", "loading",
           "leaving", "arranging")


# ------------------------------------------------------------------ döntés
class Still:
    """Az ujj útja és az, hogy megállt-e. Az álló ujj nem küld eseményt, ezért a helyek idővel súlyozva számítanak."""

    def __init__(self, x, y, at):
        self.points = [(at, x, y)]

    def move(self, x, y, at):
        self.points.append((at, x, y))
        while len(self.points) > 2 and self.points[1][0] <= at - 2 * STILL_S:
            del self.points[0]

    def check(self, now, span=STILL_S):
        start, half = now - span, now - span / 2
        if self.points[0][0] > start:
            return False
        ends = [p[0] for p in self.points[1:]] + [now]
        seen = [(max(a, start), min(b, now), x, y) for (a, x, y), b in zip(self.points, ends, strict=True) if b > start]

        def mean(a, b):
            parts = [(min(t1, b) - max(t0, a), x, y) for t0, t1, x, y in seen if min(t1, b) > max(t0, a)]
            whole = sum(p[0] for p in parts)
            return tuple(sum(p[0] * p[i] for p in parts) / whole for i in (1, 2))
        mid = mean(start, now)
        return (all(math.dist(mid, p[2:]) <= TREMBLE for p in seen)
                and math.dist(mean(start, half), mean(half, now)) <= DRIFT)


def pause_way(st):
    """Mit tegyen a megállás: "live" (a kép a kártyájába simul), "plain" (az Appváltó mozgás nélkül), vagy None (semmit).
    `st`: a felület állapota (`LiveHome._situation`), `drag`: élő kép van az ujj alatt, `moving`: más mozgás megy."""
    if any(st.get(key) for key in (*BLOCKED, "moving")):
        return None
    return "live" if st.get("drag") else "plain"


# ------------------------------------------------------------------ geometria
def mix(a, b, t):
    return pth_motion.mix(a, b, t)


def cover(region, w, h):
    """A `region` (x, y, szélesség, magasság) közepének az a legnagyobb része, amelynek az aránya `w`:`h`."""
    x, y, rw, rh = region
    if w <= 0 or h <= 0 or rw <= 0 or rh <= 0:
        return region
    s = min(rw / w, rh / h)
    cw, ch = w * s, h * s
    return x + (rw - cw) / 2, y + (rh - ch) / 2, cw, ch


def content(rect, head=0.0, border=0.0, low=0.0):
    """Az ablak tartalma a képen: a fejléce, a kerete és (`low`) a billentyűzet takarta alja nélkül, mint az előnézeteken."""
    x, y, w, h = rect
    return x + border, y + border + head, max(1.0, w - 2 * border), max(1.0, h - 2 * border - head - low)


def placed(rect, whole, card):
    """A kép `rect` részének helye a képernyőn, ha a teljes `whole` (szélesség, magasság) kép a `card` helyen áll."""
    if whole[0] <= 0 or whole[1] <= 0:
        return card
    kx, ky = card[2] / whole[0], card[3] / whole[1]
    return card[0] + rect[0] * kx, card[1] + rect[1] * ky, rect[2] * kx, rect[3] * ky


class Part:
    """A kép egy darabja: a kép `src` része a `card` arányos helyéről a `goal` helyre megy, és ott már csak a `show` része
    látszik."""

    def __init__(self, src, start, goal, show):
        self.src, self.start, self.goal, self.show = src, start, goal, cover(show, goal[2], goal[3])

    def at(self, e):
        """(hely a képernyőn, a képnek az oda kerülő része)."""
        rect = mix(self.start, self.goal, e)
        return rect, cover(mix(self.src, self.show, e), rect[2], rect[3])


# ------------------------------------------------------------------ rajz
def _rect(r):
    return Graphene.Rect().init(*r)


def draw_region(snap, tex, rect, region):
    """A `tex` kép `region` része a `rect` helyen, a széleinél vágva."""
    if tex is None or rect[2] <= 0 or rect[3] <= 0 or region[2] <= 0 or region[3] <= 0:
        return
    k = rect[2] / region[2]
    snap.push_clip(_rect(rect))
    snap.append_scaled_texture(tex, Gsk.ScalingFilter.TRILINEAR if k < 0.7 else Gsk.ScalingFilter.LINEAR, _rect((
        rect[0] - region[0] * k, rect[1] - region[1] * k, tex.get_width() * k, tex.get_height() * k)))
    snap.pop()


if Gtk is not None:
    class Canvas(Gtk.Widget):
        """Egy réteg az Appváltó ablakában; csak a mozgás idejére látszik, és az ujjnak nincs ott."""

        def __init__(self):
            super().__init__(hexpand=True, vexpand=True, can_target=False, can_focus=False, visible=False)
            self.draw = None

        def do_snapshot(self, snap):
            if self.draw is not None:
                self.draw(snap)

    class Landed(Gtk.Widget):
        """A kártyára érkezett kép. A friss előnézet (`renew`) átúszva veszi át a helyét."""

        def __init__(self, tex, region):
            super().__init__(hexpand=True, vexpand=True, can_target=False)
            self.tex, self.region = tex, region
            self.new, self.t, self._from = None, 0.0, None

        def renew(self, tex, animate=True):
            """Az ablakról külön készült kép: az egésze a tartalom."""
            self.new, self.t, old = tex, 0.0, self.new
            if old is None and animate:
                self._from = None
                self.add_tick_callback(self._on_tick)
            else:
                self._settle()

        def _settle(self):
            self.tex, self.region, self.new = self.new, (0, 0, self.new.get_width(), self.new.get_height()), None
            self.queue_draw()

        def _on_tick(self, _w, clock):
            now = clock.get_frame_time() / 1e6
            self._from = self._from or now
            self.t = min(1.0, (now - self._from) / FADE_S)
            if self.new is None:
                return False
            if self.t >= 1.0:
                self._settle()
                return False
            self.queue_draw()
            return True

        def do_snapshot(self, snap):
            rect = (0.0, 0.0, float(self.get_width()), float(self.get_height()))
            if rect[2] <= 0 or rect[3] <= 0:
                return
            draw_region(snap, self.tex, rect, cover(self.region, *rect[2:]))
            if self.new is not None:
                snap.push_opacity(self.t)
                draw_region(snap, self.new, rect, cover((0, 0, self.new.get_width(), self.new.get_height()), *rect[2:]))
                snap.pop()
else:
    Canvas = Landed = None


class Flight:
    """Egy mozgás az ujj alól a kártyába. `sw`: az Appváltó, `live`: az élő kép, `at`: mikor derült ki, hogy az ujj áll,
    `pair`: osztott nézetben az elöl lévő pár, `osk_h`: a képen látszó billentyűzet magassága."""

    def __init__(self, sw, live, at, pair=None, osk_h=0):
        self.sw, self.live, self.at, self.osk_h = sw, live, at, osk_h
        self.state = "wait"             # wait (készülnek a kártyák) | shown (az ablak első képkockái) | fly | over
        self.slots, self.parts = [], []         # az érkezési helyek (Landed), és ami oda megy (Part)
        self.t, self._t0, self._ticks, self._tick = 0.0, None, 0, 0
        self.frames = pth_motion.Frames()
        self.tex, self.card, self.radius, self.full = live._tex, live._frame.card, live._frame.radius, live._full
        self.pair = live.scenes._layout(pair.get("ratio")) if pair is not None else None
        self.back, self.scrim = None, None

    # ---- a kártyák
    def start(self, gather):
        """`gather()` (háttérszálon) adja a kártyák adatait: (memória, bejegyzések)."""
        def work():
            try:
                got = gather()
            except Exception as e:  # noqa: BLE001  # a réteg semmilyen hibánál nem maradhat ott
                pth_event_log.log_event("ui", "live_error", "switcher_flight", ok=False, err=f"{type(e).__name__}: {e}")
                got = None
            GLib.idle_add(self._gathered, got, priority=GLib.PRIORITY_HIGH)
        threading.Thread(target=work, name="switcher-cards", daemon=True).start()
        GLib.timeout_add(int(GIVE_UP_S * 1000), self._late)

    def _late(self):
        if self.state == "wait":
            self.sw.flight_failed(self)
        return False

    def _gathered(self, got):
        if self.state != "wait":
            return False
        if got is None or self.live.state != "cards":
            self.sw.flight_failed(self)
            return False
        self.back = self.live.backdrop_node()
        self.scrim = Gdk.RGBA()
        self.scrim.parse(pth_design.palette(self.sw.app.current_ds_theme())["switcher_scrim"])
        self.state = "shown"
        self.sw.show_flight(self, *got)
        canvas = self.sw.front
        self.sw.behind.draw, canvas.draw = self._draw_back, self._draw_front
        for w in (self.sw.behind, canvas):
            w.set_visible(True)
        self._tick = canvas.add_tick_callback(self._on_tick)
        return False

    def landing(self, box, entry):
        """Az app kártyájának előnézete (`_fill_preview_box` hívja): a kép már a helyén van, de csak a végén látszik."""
        slot = Landed(self.tex, self._content(entry))
        slot.set_opacity(0.0)
        self.slots.append(slot)
        box.append(slot)

    def _content(self, entry):
        """Az ablak tartalma a képen, ahogy a többi kártya előnézetén is: a labwc vagy az Android fejléce nélkül."""
        met = pth_design.wm_metrics(self.live.scale())
        ident = str(entry.get("identifier") or "")
        head = met["bar"] if not self.full and (entry.get("android_pkg") or self.live.scenes._ssd(ident)) else 0
        if self.pair is not None and len(self.sw._own) > 1:
            return content(self.pair["right" if self.slots else "left"], head, met["border"])
        whole = (0.0, 0.0, float(self.tex.get_width()), float(self.tex.get_height()))
        return content(whole, head, met["border"] if self.live._small and head else 0, self.osk_h)

    # ---- mozgás
    def _begin(self):
        """Az Appváltó ablaka már kint van a réteg fölött, ugyanazzal a képpel: innen ez mozog."""
        self.state = "fly"
        self.live.abort()
        whole = (self.tex.get_width(), self.tex.get_height())
        for slot, src in zip(self.slots, self.sources(whole), strict=False):
            ok, r = slot.compute_bounds(self.sw.root)
            if ok and r.get_width() > 1 and r.get_height() > 1:
                goal = (r.get_x(), r.get_y(), r.get_width(), r.get_height())
                self.parts.append(Part(src, placed(src, whole, self.card), goal, slot.region))
        self.sw.flight_moves()

    def sources(self, whole):
        """Melyik kártyahelyre a kép melyik darabja megy: pár tagjainál a saját fele, különben az egész."""
        if self.pair is None or len(self.slots) < 2:
            return [(0.0, 0.0, float(whole[0]), float(whole[1]))]
        return [self.pair["left"], self.pair["right"]]

    def _on_tick(self, _w, clock):
        if self.state == "over":
            return False
        try:
            self._ticks += 1
            if self.state == "shown":
                if self._ticks < 3:             # a második képkocka kérésekor az első már kint van
                    return True
                self._begin()
            self.frames.note(clock)
            now = clock.get_frame_time() / 1e6
            self._t0 = now if self._t0 is None else self._t0
            self.t = min(1.0, (now - self._t0) / FLY_S)
            for w in (self.sw.behind, self.sw.front):
                w.queue_draw()
            if self.t >= 1.0:
                self._tick = 0
                self.land()
                return False
            return True
        except Exception as e:  # noqa: BLE001  # animációs hiba ne hagyjon beragadt réteget
            pth_event_log.log_event("ui", "live_error", "switcher_flight", ok=False, err=f"{type(e).__name__}: {e}")
            self._tick = 0
            self.land()
            return False

    def _draw_back(self, snap):
        """A Kezdőlap a réteg képe szerint; mire a fátyol teljes, eltűnik mögüle, és a valódi app marad ott."""
        try:
            a = 1.0 if self.t <= SCRIM_BY else (1.0 - self.t) / (1.0 - SCRIM_BY)
            if self.back is not None and a > 0.0:
                snap.push_opacity(a)
                snap.append_node(self.back)
                snap.pop()
            if self.state == "fly":
                snap.push_opacity(min(1.0, self.t / SCRIM_BY))
                snap.append_color(self.scrim, _rect((0.0, 0.0, float(self.sw.root.get_width()), float(self.sw.root.get_height()))))
                snap.pop()
        except Exception as e:  # noqa: BLE001
            pth_event_log.log_event("ui", "live_error", "switcher_flight", ok=False, err=f"{type(e).__name__}: {e}")
            GLib.idle_add(self.land)

    def _draw_front(self, snap):
        try:
            w, h = float(self.sw.root.get_width()), float(self.sw.root.get_height())
            if w <= 0.0 or h <= 0.0:
                return
            snap.push_clip(_rect((0.0, 0.0, w, h)))
            if not self.parts:
                # Nincs hova mennie (a kártyája épp eltűnt): a helyén halványul el
                snap.push_opacity(1.0 - self.t)
                self._whole(snap)
                snap.pop()
            else:
                e = pth_motion.ease(self.t)
                for part in self.parts:
                    rect, region = part.at(e)
                    snap.push_rounded_clip(pth_motion.rounded(_rect(rect), self._radii(part, e)))
                    draw_region(snap, self.tex, rect, region)
                    snap.pop()
            snap.pop()
        except Exception as e:  # noqa: BLE001
            pth_event_log.log_event("ui", "live_error", "switcher_flight", ok=False, err=f"{type(e).__name__}: {e}")
            GLib.idle_add(self.land)

    def _radii(self, part, e):
        """A sarkok a kép sarkaiból a kártyáéba; a pár két darabja közt a mozgás elején nincs kerek sarok."""
        end = pth_ds.dp(12) - 1
        top, low = self.radius if isinstance(self.radius, tuple) else (self.radius, self.radius)
        if len(self.parts) > 1:
            top = low = 0.0
        return top + (end - top) * e, low + (end - low) * e

    def _whole(self, snap):
        snap.push_rounded_clip(pth_motion.rounded(_rect(self.card), self.radius))
        snap.append_texture(self.tex, _rect(self.card))
        snap.pop()

    def land(self):
        """Vége, vagy félbeszakadt: a kártya képe átveszi a helyet, az Appváltó innentől a megszokott."""
        if self.state == "over":
            return
        moved, self.state = self.state == "fly", "over"
        tick, self._tick = self._tick, 0
        if tick:
            self.sw.front.remove_tick_callback(tick)
        for slot in self.slots:
            slot.set_opacity(1.0)
        for w in (self.sw.behind, self.sw.front):
            w.draw = None
            w.set_visible(False)
        self.live.abort()
        if moved:
            self._report()
        self.back = self.tex = None
        self.slots, self.parts = [], []
        self.sw.flight_over(OSK_AFTER_S if self.osk_h else FRESH_AFTER_S)

    def _report(self):
        shown = self.frames.times()
        ms = round((shown[0] - (self.at - pth_bar_touch.boot_now() + GLib.get_monotonic_time() / 1e6)) * 1000) if shown else None
        pth_event_log.log_event("ui", "live_home", "switcher_flight", act="switcher", full=self.full, ms=ms, cards=self.sw.card_count(),
                                late=self.frames.late(), found=bool(self.parts), done=self.t >= 1.0)


def texture_of(path):
    """Egy előnézet képe, vagy None, ha közben eltűnt vagy hibás."""
    try:
        return Gdk.Texture.new_from_filename(path) if path and os.path.isfile(path) else None
    except GLib.Error:
        return None
