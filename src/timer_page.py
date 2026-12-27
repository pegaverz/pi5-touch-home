#!/usr/bin/env python3
"""Pi5 Touch Home – a gyorspanel Időzítő lapja: két tekerhető dob, futás közben nagy visszaszámlálás.

A mozgás a timer_wheel.py, az idő a launcher egyetlen számlálója (countdown.py), a kattanás a click_link.py dolga.
Itt semmi nem jár magától: képkocka csak mozgás közben készül, a visszaszámlálás a Kezdőlap másodpercére vált.
"""
import functools
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk, Pango, PangoCairo  # noqa: E402

import click_link as pth_click_link  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import timer_wheel as pth_wheel  # noqa: E402

PRESETS = (3, 5, 10, 15, 20, 30)      # perc
TAP_DP = 8


# ------------------------------------------------------------------ számjegyek
class Glyphs:
    """Egy betűméret számjegyei képként. Mozgás közben csak ezek kerülnek ki más-más nagyításban: szövegként a GTK minden
    új mérethez külön betűkészletet készítene és tartana meg."""

    def __init__(self, color, px):
        self.px, self.made = px, {}
        probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
        font = Pango.FontDescription()
        font.set_family("Inter Variable, Inter, Ubuntu")
        font.set_weight(Pango.Weight(500))
        font.set_absolute_size(px * Pango.SCALE)
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_font_features_new("tnum=1"))
        c = pth_ds.rgba(color)
        for ch in "0123456789:":
            lay = PangoCairo.create_layout(probe)
            lay.set_font_description(font)
            lay.set_attributes(attrs)
            lay.set_text(ch, -1)
            ink, logical = lay.get_pixel_extents()
            pad = 2
            w, h = logical.width + 2 * pad, ink.height + 2 * pad
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            cr = cairo.Context(surf)
            cr.set_source_rgba(c.red, c.green, c.blue, 1)
            cr.move_to(pad, pad - ink.y)
            PangoCairo.show_layout(cr, lay)
            surf.flush()
            tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                        GLib.Bytes.new(bytes(surf.get_data())), surf.get_stride())
            self.made[ch] = tex, w, h, logical.width, pad

    def width(self, text):
        return sum(self.made[ch][3] for ch in text)

    def draw(self, snap, text, x, y, wide=1.0, tall=1.0, alpha=1.0):
        """A szöveg közepe (x, y)."""
        if alpha <= 0.01 or not text:
            return
        left = -self.width(text) / 2
        snap.save()
        if wide == tall == 1.0:             # nyugalomban képpontra esik, így éles
            x, y = round(x + left) - left, round(y)
        snap.translate(Graphene.Point().init(x, y))
        if not wide == tall == 1.0:
            snap.scale(wide, tall)
        for ch in text:
            tex, w, h, step, pad = self.made[ch]
            box = pth_ds.rect(left - pad, -(h // 2), w, h)
            if alpha < 1.0:                 # számjegyenként: így nem kell köztes kép az áttetszőséghez
                snap.push_opacity(alpha)
                snap.append_texture(tex, box)
                snap.pop()
            else:
                snap.append_texture(tex, box)
            left += step
        snap.restore()


glyphs = functools.lru_cache(maxsize=6)(Glyphs)


def _mix(a, b, k):
    return a + (b - a) * k


# ------------------------------------------------------------------ a két dob
class Dial(Gtk.Widget):
    """A két dob és a belőlük kinövő visszaszámlálás rajza. Az érintést a fölé tett két átlátszó mező adja (`Dials`)."""

    def __init__(self, animated, on_change, on_mix):
        """`on_mix(0…1)`: az átmenet állása; a gombok ezzel együtt cserélődnek."""
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self.animated, self.on_change, self.on_mix = animated, on_change, on_mix
        self.clicks = pth_click_link.Clicks()
        self.minute = pth_wheel.Wheel(100, on_cross=self._cross("minute"))
        self.second = pth_wheel.Wheel(60, wrap=True, on_cross=self._cross("second"))
        self.wheels = (self.minute, self.second)
        self.running, self.left, self.ready = False, "", ""
        self.mix, self._mix_run = 0.0, None        # 0: dobok, 1: visszaszámlálás
        self._tick, self._texts = 0, pth_ds.Texts(self)

    def _cross(self, voice):
        gate = pth_click_link.Ratchet()

        def crossed(speed):
            self.clicks.play(voice, gate.gain(time.monotonic(), speed))
            self.on_change()
        return crossed

    # ---- érték
    def seconds(self):
        return self.minute.value * 60 + self.second.value

    def put(self, seconds):
        self.minute.put(seconds // 60)
        self.second.put(seconds % 60)
        self.on_change()
        self.queue_draw()

    def aim(self, seconds):
        now, animate = time.monotonic(), self.animated()
        self.minute.aim(seconds // 60, now, animate)
        self.second.aim(seconds % 60, now, animate)
        self.wake()

    def choose(self):
        got = self.minute.choose() * 60 + self.second.choose()
        self.on_change()
        self.queue_draw()
        return got

    def show_left(self, left, ready, animate=True):
        if (left, ready) != (self.left, self.ready):
            self.left, self.ready = left, ready
            self.queue_draw()
        self._turn(True, animate)

    def show_wheels(self, animate=True):
        self._turn(False, animate)

    def _turn(self, running, animate):
        if running != self.running or not animate:
            self.running = running
            if animate and self.animated() and self.get_mapped():
                self._mix_run = (time.monotonic(), self.mix)
                self.wake()
            else:
                self._mix_run = None
                self._set_mix(float(running))
                self.queue_draw()

    def _set_mix(self, k):
        if k != self.mix:
            self.mix = k
            self.on_mix(k)

    # ---- mozgás
    def wake(self):
        self.queue_draw()
        if not self._tick and self.get_mapped():
            self._tick = self.add_tick_callback(self._frame)

    def rest(self):
        """A lap eltűnik: minden megáll, és nem marad utána semmi, ami ébresztene."""
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        for w in self.wheels:
            w.choose()
        self._mix_run = None
        self._set_mix(float(self.running))

    def _frame(self, _w, clock):
        now = clock.get_frame_time() / 1e6
        going = [w.step(now) for w in self.wheels]
        if self._mix_run is not None:
            start, origin = self._mix_run
            s = max(0.0, min(1.0, (now - start) * 1000 / pth_design.MOTION["timer"]))
            self._set_mix(_mix(origin, float(self.running), s * s * (3 - 2 * s)))
            if s >= 1.0:
                self._mix_run = None
        self.queue_draw()
        if any(going) or self._mix_run is not None:
            return True
        self._tick = 0
        return False

    # ---- rajz
    def do_measure(self, orientation, _for_size):
        least = pth_ds.dp(150 if orientation == Gtk.Orientation.VERTICAL else 300)
        return least, least, -1, -1

    def frame(self):
        """A dobok méretei a lap mostani magasságából: (felirat magassága, dob közepe, sugár)."""
        h, cap = self.get_height(), pth_ds.dp(20)
        return cap, cap + (h - cap) / 2, (h - cap) / 2

    def glyph_px(self, h):
        """Betűméretek (dob, visszaszámlálás) egy ilyen magas laphoz."""
        dp = pth_ds.dp
        return min(dp(46), round((h - dp(20)) * 0.235)), min(dp(92), round(h * 0.46))

    def prepare(self, h):
        """A számjegyek képe előre elkészül, így az első megnyitás nem vár rájuk."""
        for px in self.glyph_px(h):
            glyphs(pth_design.palette(pth_ds.theme_of(self))["fg"], px)

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        pal, dp, k = pth_design.palette(pth_ds.theme_of(self)), pth_ds.dp, self.mix
        small, big = (glyphs(pal["fg"], px) for px in self.glyph_px(h))
        cap, cy, radius = self.frame()
        columns = w * 0.5 - dp(104), w * 0.5 + dp(104)
        if k < 1.0:
            shade = 1.0 - k
            band = 1.12 * radius * pth_wheel.ROW_ANGLE
            snap.push_rounded_clip(pth_ds.rounded(0, round(cy - band / 2), w, round(band), dp(16)))
            snap.append_color(pth_ds.rgba(pal["plate"], shade), pth_ds.rect(0, 0, w, h))
            snap.pop()
            for x, text in zip(columns, ("perc", "másodperc"), strict=True):
                self._texts.put(snap, self._texts.layout(text, 15, 500), x, 0, pth_ds.rgba(pal["dim"], shade), align=0.5)
            for x, wheel in zip(columns, self.wheels, strict=True):
                self._drum(snap, small, wheel, x, cy, radius, 1.0 - min(1.0, 2 * k), k == 0.0)
        if k > 0.0:
            self._count(snap, small.px / big.px, big, columns, cy, radius, k, w)
            if k > 0.5:
                self._texts.put(snap, self._texts.layout(self.ready, 18, 500), w / 2, cy + big.px * 0.44 + dp(6),
                                pth_ds.rgba(pal["dim"], 2 * k - 1), align=0.5)

    @staticmethod
    def _text(wheel, value):
        return f"{value:02d}" if wheel.wrap else str(value)

    def _drum(self, snap, face, wheel, x, cy, radius, alpha, with_middle):
        mid = pth_wheel.nearest(wheel.pos)
        for row in range(mid - 3, mid + 4):
            value, offset = wheel.label(row), row - wheel.pos
            if value is None or abs(offset) >= pth_wheel.REACH or (row == mid and not with_middle):
                continue
            y, wide, tall, shade = pth_wheel.place(offset)
            face.draw(snap, self._text(wheel, value), x, cy + radius * y, wide, tall, shade * alpha)

    def _count(self, snap, least, face, columns, cy, radius, k, w):
        """A középső két szám a helyéről a nagy visszaszámlálásba nő; ha közben más az érték, átúszik."""
        minutes, _colon, seconds = self.left.partition(":")
        full, size = face.width(self.left), _mix(least, 1.0, k)
        ends = w / 2 - full / 2 + face.width(minutes) / 2, w / 2 + full / 2 - face.width(seconds) / 2
        middle = _mix(cy, cy - face.px * 0.12, k)
        for wheel, x0, x1, text in zip(self.wheels, columns, ends, (minutes, seconds), strict=True):
            x, own = _mix(x0, x1, k), self._text(wheel, wheel.value)
            y = middle + radius * pth_wheel.place(wheel.value - wheel.pos)[0] * (1 - k) if not wheel.moving else middle
            if own == text:
                face.draw(snap, text, x, y, size, size)
            else:
                face.draw(snap, own, x, y, size, size, 1.0 - k)
                face.draw(snap, text, x, y, size, size, k)
        face.draw(snap, ":", w / 2 - full / 2 + face.width(minutes) + face.width(":") / 2, middle, size, size, max(0.0, 2 * k - 1))


class Dials:
    """A rajz és fölötte a két dob saját érintőfelülete: így két ujjal egyszerre is tekerhetők."""

    def __init__(self, animated, on_change, on_mix):
        self.dial = Dial(animated, on_change, on_mix)
        self.widget = Gtk.Overlay(hexpand=True, vexpand=True)
        self.widget.set_child(self.dial)
        self.pads = Gtk.Box(homogeneous=True, hexpand=True, vexpand=True)
        for wheel, name in zip(self.dial.wheels, ("Perc", "Másodperc"), strict=True):
            self.pads.append(self._pad(wheel, name))
        self.widget.add_overlay(self.pads)

    def _pad(self, wheel, name):
        dial = self.dial
        pad = Gtk.Box(hexpand=True, vexpand=True)
        pad.update_property([Gtk.AccessibleProperty.LABEL], [name])
        grip = {}

        def row(y):
            _cap, cy, radius = dial.frame()
            return pth_wheel.row_at((y - cy) / radius)

        def stamp(g):
            """A mozdulat ideje a kijelzőtől: a képkockákhoz gyűjtött érintések kezelése ennél egyenetlenebb."""
            return g.get_current_event_time() / 1000 or time.monotonic()

        def begin(g, _x, y):
            g.set_state(Gtk.EventSequenceState.CLAIMED)      # innentől a mozdulat a dobé, a panelt nem húzza
            grip.update(y=y, row=row(y), far=0.0, spun=wheel.grab(stamp(g)))

        def update(g, dx, dy):
            if not wheel.held:
                return
            grip["far"] = max(grip["far"], abs(dx), abs(dy))
            wheel.drag(stamp(g), grip["row"] - row(grip["y"] + dy))
            dial.queue_draw()

        def end(g, _dx, _dy):
            if not wheel.held:
                return
            now = time.monotonic()
            if grip["far"] < pth_ds.dp(TAP_DP) and not grip["spun"]:
                wheel.aim(wheel.value + pth_wheel.nearest(grip["row"]), now, dial.animated())
            else:
                wheel.release(stamp(g), now, coast=dial.animated())
            dial.wake()

        def cancel(_g, _seq):
            if wheel.held:
                wheel.release(1e18, time.monotonic(), coast=dial.animated())
                dial.wake()

        def scroll(_c, _dx, dy):
            if dy:
                wheel.aim(wheel.goal + (1 if dy > 0 else -1) * max(1, round(abs(dy))), time.monotonic(), dial.animated())
                dial.wake()
            return True

        drag = Gtk.GestureDrag()
        for signal, fn in (("drag-begin", begin), ("drag-update", update), ("drag-end", end), ("cancel", cancel)):
            drag.connect(signal, fn)
        pad.add_controller(drag)
        roll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE)
        roll.connect("scroll", scroll)
        pad.add_controller(roll)
        return pad


# ------------------------------------------------------------------ a lap
class TimerPage:
    """`app`: a launcher (`_timer_start`, `_timer_add`, `_timer_stop`, `timer_end`); `head`: a lap fejléce."""

    def __init__(self, app, head, animated):
        dp = pth_ds.dp
        self.app, self.shown = app, False
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(8), css_classes=["ds-qs-subpage"])
        self.widget.append(head)
        self.start_btn = pth_ds.button("Indítás", self._start, kind="primary", hexpand=True)
        self.start_btn.add_css_class("ds-qs-timer-btn")
        self.dials = Dials(animated, self._changed, self._fade_buttons)
        self.dial = self.dials.dial
        self.widget.append(self.dials.widget)

        self.setting = setting = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(8))
        quick = Gtk.Box(spacing=dp(8), homogeneous=True)
        for m in PRESETS:
            quick.append(self._button(f"{m} perc", lambda s=m * 60: self.dial.aim(s)))
        setting.append(quick)
        setting.append(self.start_btn)
        self.acts = acts = Gtk.Box(spacing=dp(8), homogeneous=True, valign=Gtk.Align.END)
        acts.append(self._button("+1 perc", lambda: app._timer_add(60)))
        acts.append(self._button("+5 perc", lambda: app._timer_add(300)))
        acts.append(self._button("Leállítás", self._stop, kind="danger"))
        foot = Gtk.Overlay()
        foot.set_child(setting)
        foot.add_overlay(acts)
        self.widget.append(foot)
        self._pick_buttons(False)
        self._fade_buttons(0.0)
        self.dial.put(app.timer_last())

    @staticmethod
    def _button(text, on_tap, kind="secondary"):
        b = pth_ds.button(text, on_tap, kind=kind)
        b.add_css_class("ds-qs-timer-btn")
        return b

    def _fade_buttons(self, k):
        """Előbb az egyik sor tűnik el, csak utána jön a másik: a feliratok nem csúsznak egymásra."""
        self.setting.set_opacity(max(0.0, 1.0 - 2 * k))
        self.acts.set_opacity(max(0.0, 2 * k - 1.0))

    def _pick_buttons(self, running):
        for box, on in ((self.setting, not running), (self.acts, running)):
            box.set_can_target(on)
            box.set_can_focus(on)

    def _changed(self):
        on = self.dial.seconds() > 0
        if self.start_btn.get_sensitive() != on:
            self.start_btn.set_sensitive(on)

    def _start(self):
        seconds = self.dial.choose()
        if seconds > 0 and not self.app.timer_end:
            self.dial.clicks.play("start")
            self.app._timer_start(seconds)

    def _stop(self):
        self.dial.clicks.play("stop")
        self.app._timer_stop()

    def on_show(self):
        self.shown = True
        self.dial.clicks.open()
        self.sync(animate=False)

    def on_hide(self):
        if self.shown:
            self.shown = False
            self.dial.clicks.close()
            self.dial.rest()

    def sync(self, animate=True):
        """A dobok vagy a visszaszámlálás, a launcher számlálója szerint."""
        if not self.shown:
            return
        running = bool(self.app.timer_end)
        if not running and (self.dial.running or not animate):
            self.dial.put(self.app.timer_last())
        self._pick_buttons(running)
        self.dials.pads.set_can_target(not running)
        if running:
            self.dial.show_left(self.app._last_tleft or "", f"Kész {self.app.timer_ready}", animate)
        else:
            self.dial.show_wheels(animate)
