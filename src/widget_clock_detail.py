#!/usr/bin/env python3
"""Pi5 Touch Home – az óra részletablaka: az időjárás nagyban, a következő 12 óra görbéje és öt nap.

Csak az látszik, amit a forrás megad; ami hiányzik, annak a helye sem marad ott. Az előrejelzést a Home Assistant
csak addig küldi, amíg az ablak nyitva van; amíg úton van, a helye üres, a többi rész már látszik.
"""
import math
import time

import cairo
import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib  # noqa: E402

import design as pth_design  # noqa: E402
import ha_weather as weather  # noqa: E402
import widget_clock as clock  # noqa: E402
from widget_base import Text, rect, text_shade  # noqa: E402
from widget_clock_scene import LOW_FLASH, SCENE, STILL_FLASH, layers  # noqa: E402

HORIZON = 226
SUN = (360, 18, 70)              # az égitest helye: bal széle, teteje, és ennyi marad a jobb szélig
LEFT = 34
HEIGHT, PART = 560, 130          # a teljes ablak, és amennyivel egy hiányzó rész nélkül alacsonyabb
CURVE = (278, 330, 362)          # a görbe teteje, alja, és az órák alapvonala
EDGE = 50                        # a görbe és a napok margója
LEAST_SPAN = 3.0                 # ennél kisebb hőingás nem tölti ki a görbe magasságát (fok)
FPS = 15                         # a nagy képen a csapadék ritkábban lép, így sem kerül többe
WAIT_S = 6.0                     # ennyi ideig várunk az előrejelzésre, utána a helye is eltűnik
KEEP_S = 3600.0                  # amíg az új úton van, az ennél frissebb legutóbbi előrejelzés látszik


def whole(v, unit=""):
    return f"{weather.round_half(v)}{unit}".replace("-", "−")


def span(high, low, joint=" / "):
    return joint.join(weather.degrees(v) for v in (high, low) if v is not None)


def sentence(parts):
    text = ", ".join(p for p in parts if p)
    return text[:1].upper() + text[1:]


class View:
    """Lásd widget_window.py. `card`: az óra kártyája."""
    WIDTH = 1000
    scene = SCENE

    def __init__(self, card):
        self.card = card
        self.v = None                            # ha_weather.view()
        self.hourly = self.daily = ()            # görbe: [(felirat, fok)]; napok: [(név, fokok, felirat)]; None: úton van
        self.today = self.foot = ""
        self._since = None                       # mióta várunk az előrejelzésre; None: még nincs nyitva
        self._timer = 0
        self._sky = None
        self._kept = {}                          # a legutóbbi előrejelzések: fajta → (mikor, adat)

    def height(self):
        return HEIGHT - PART * (self.hourly == ()) - PART * (self.daily == ())

    def open(self, ha):
        self._since = time.monotonic()
        ha.watch_forecast(True)
        self._timer = GLib.timeout_add(int(WAIT_S * 1000) + 50, self._late)

    def _late(self):
        self._timer = 0
        if self.hourly is None or self.daily is None:
            self.card.board.window.refresh()
        return False

    def close(self, ha):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._since = None
        if ha is not None:
            ha.watch_forecast(False)

    # -------------------------------------------------------------- mi látszik
    def update(self, snap, now):
        v = weather.view(snap, time.monotonic())
        if v is None or v["state"] is None:
            return None
        before = self.v, self.hourly, self.daily, self.today, self.foot
        a, unit, got = v["attrs"], v["unit"], snap["weather"]["forecast"]
        own = a.get("temperature_unit") or unit
        waiting = self._since is None or time.monotonic() - self._since < WAIT_S

        def part(name):
            """None: még úton van."""
            if name not in v["kinds"]:
                return ()
            if got.get(name):
                self._kept[name] = time.monotonic(), got[name]
            elif got.get(name) is None and waiting:
                at, kept = self._kept.get(name, (0.0, None))
                return kept if kept and time.monotonic() - at < KEEP_S else None
            return got.get(name) or ()
        hourly, daily = part("hourly"), part("daily")
        by_day = weather.days(daily, own, unit)
        self.hourly = None if hourly is None else tuple(weather.hours(hourly, now, v["temp"], own, unit))
        self.daily = None if daily is None else tuple(
            ("ma" if day == now.date() else clock.DAYS[day.weekday()], span(d["high"], d["low"], "  "), weather.text_of(d["state"]))
            for day, d in sorted(by_day.items()) if day >= now.date())[:weather.DAYS]
        today, feels = by_day.get(now.date()) or {"high": None, "low": None}, weather.house_degree(a, "apparent_temperature", unit)
        self.today = sentence([f"hőérzet {weather.degrees(feels)}" if feels is not None else "",
                               f"ma {span(today['high'], today['low'])}" if (today["high"], today["low"]) != (None, None) else ""])
        self.foot = self._foot(v, weather.rain_chance(hourly, by_day, now), now)
        self.v = v
        return (v, self.hourly, self.daily, self.today, self.foot) != before

    def _foot(self, v, rain, now):
        a, number = v["attrs"], weather.model.number
        wind, damp = number(a.get("wind_speed")), number(a.get("humidity"))
        rise, sset = pth_design.sun_events(now.date(), *self.card.place())
        return sentence([
            f"szél {whole(wind)} {a.get('wind_speed_unit') or ''}".rstrip() if wind is not None else "",
            f"pára {whole(damp)}%" if damp is not None else "",
            f"csapadék esélye {whole(rain)}%" if rain is not None else "",
            f"napkelte {clock.time_text(rise.astimezone(now.tzinfo))}" if rise is not None else "",
            f"napnyugta {clock.time_text(sset.astimezone(now.tzinfo))}" if sset is not None else "",
            weather.moon_word(clock.moon_phase(now))])

    # -------------------------------------------------------------- rajz
    def paint(self, window, k, now, moving):
        width, height = self.WIDTH, self.height()
        lines = self._sky_lines(window, k)
        box = (LEFT - 8, 18, max(x / k + t.width / k for t, x, _y in lines) + 8, HORIZON - 8)
        top = 0 if self.hourly != () else -PART
        curve = self._curve(window, k, lines) if self.hourly else None
        self._days(window, k, lines, top)
        foot = Text(window, self.foot, 17 * k)
        if foot.width > (width - 2 * LEFT) * k:
            foot = Text(window, self.foot, 17 * k * (width - 2 * LEFT) * k / foot.width * 0.99)
        lines.append((foot, (width * k - foot.width) / 2, (height - 26) * k - foot.baseline))

        lat, lon = self.card.place()
        elevation, f, day = clock.sky_state(now, lat, lon)
        x, y, r = clock.orbit((SUN[0], width - SUN[2], SUN[1], HORIZON), height, elevation, f, day)
        sky = self.v["sky"]
        values = (elevation, x / width, y / height, day, HORIZON / height, r / height, clock.moon_phase(now), *box,
                  -1.0 if lat < 0 else 1.0, *sky, LOW_FLASH if moving else STILL_FLASH, 0.0 if moving else 1.0)
        blend = clock.BLEND_S if self._sky not in (None, sky) else 0.0
        self._sky = sky
        size = window.place[2:]

        def draw(snap):
            if curve is not None:
                snap.append_texture(*curve)
            for text, tx, ty in lines:
                text.draw(snap, tx, ty)
        return values, [text_shade(lines, size, 12 * k, 0.5)], layers(values, FPS) if moving else (), blend, draw

    def _sky_lines(self, window, k):
        """Balra az égen: a hőfok, a felirat, a mai nap, és hogy melyik hőmérő mutatja."""
        room, out = (SUN[0] - LEFT - 10) * k, []
        for text, size, weight, alpha, base in ((weather.degrees(self.v["temp"]), 128, 300, 1.0, 126), (self.v["text"], 26, 600, 1.0, 160),
                                                (self.today, 18, 500, 1.0, 185), (self.v["temp_from"], 15, 500, 0.8, 207)):
            if text:
                line = Text(window, text, size * k, weight, spacing=-0.045 if size > 100 else 0.0, alpha=alpha, room=room)
                shift = line.ink[0] if size > 100 else 0
                out.append((line, LEFT * k - shift, base * k - line.baseline))
        return out

    def _curve(self, window, k, lines):
        """A görbe képe és a helye; a fokok és az órák a `lines` végére kerülnek."""
        values = [v for _text, v in self.hourly]
        low, high = min(values), max(values)
        reach = max(high - low, LEAST_SPAN)
        base = (low + high - reach) / 2
        top, bottom, clocks = CURVE
        step = (self.WIDTH - 2 * EDGE) / (len(values) - 1)
        points = [(EDGE + i * step, bottom - (v - base) / reach * (bottom - top)) for i, v in enumerate(values)]
        for (x, y), (hour, v) in zip(points, self.hourly, strict=True):
            for text, size, weight, line in ((weather.degrees(v), 18, 600, y - 15), (hour, 17, 500, clocks)):
                t = Text(window, text, size * k, weight)
                lines.append((t, x * k - t.width / 2, line * k - t.baseline))
        up = top - 10
        w, h = math.ceil(self.WIDTH * k), math.ceil((bottom - top + 20) * k)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surf)
        cr.scale(k, k)
        cr.translate(0, -up)
        cr.move_to(*points[0])
        for i in range(len(points) - 1):         # sima görbe, amely minden ponton átmegy
            a, b, c, d = points[max(0, i - 1)], points[i], points[i + 1], points[min(len(points) - 1, i + 2)]
            cr.curve_to(b[0] + (c[0] - a[0]) / 6, b[1] + (c[1] - a[1]) / 6, c[0] - (d[0] - b[0]) / 6, c[1] - (d[1] - b[1]) / 6, *c)
        cr.set_source_rgba(1, 1, 1, 0.85)
        cr.set_line_width(3)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.stroke()
        cr.set_source_rgb(1, 1, 1)
        for i, (x, y) in enumerate(points):
            cr.arc(x, y, 6 if i == 0 else 3.5, 0, 2 * math.pi)
            cr.fill()
        surf.flush()
        texture = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(bytes(surf.get_data())),
                                        surf.get_stride())
        return texture, rect(0, up * k, w, h)

    def _days(self, window, k, lines, top):
        column = (self.WIDTH - 2 * LEFT) / max(1, len(self.daily or ()))
        for i, texts in enumerate(self.daily or ()):
            for text, size, weight, base in zip(texts, (18, 24, 17), (500, 600, 500), (412, 443, 467), strict=True):
                if text:
                    t = Text(window, text, size * k, weight, room=(column - 8) * k)
                    lines.append((t, (LEFT + (i + 0.5) * column) * k - min(t.width, (column - 8) * k) / 2, (base + top) * k - t.baseline))
