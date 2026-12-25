#!/usr/bin/env python3
"""Pi5 Touch Home – az óra widget: idő és dátum egy tájon, ahol a nap a valódi helyén jár. Ha a Home Assistantban van
időjárás, az ég azt mutatja, és kiírja a hőfokkal együtt."""
import datetime
import math
import time

import design as pth_design
import ha_weather as weather
from widget_base import PAD_X, PAD_Y, Canvas, Text, Widget, text_shade
from widget_clock_scene import BOLT, FALL, FOG, LOW_FLASH, SCENE, STILL_FLASH, layers, lift
from widget_scene import sat, smooth

MONTHS = ("január", "február", "március", "április", "május", "június", "július", "augusztus", "szeptember",
          "október", "november", "december")
MONTHS_SHORT = ("jan.", "febr.", "márc.", "ápr.", "máj.", "jún.", "júl.", "aug.", "szept.", "okt.", "nov.", "dec.")
DAYS = ("hétfő", "kedd", "szerda", "csütörtök", "péntek", "szombat", "vasárnap")
DAYS_SHORT = ("h.", "k.", "sze.", "cs.", "p.", "szo.", "v.")

HALF_HOUR = datetime.timedelta(minutes=30)
DAY = datetime.timedelta(days=1)

CAP = 0.727                         # egy számjegy magassága a betűméret arányában (Inter)
BOTTOM = 20                         # a szám és a dátum alapvonala alatt, dp
DATE, DATE_MAX, DATE_GAP = 18, 30, 30       # a dátum legkisebb és legnagyobb betűje, és a hely a szám és a dátum közt, dp
NO_DATE = (-99.0,) * 4              # nincs dátum az égen
WEATHER, WEATHER_3 = 1.42, 1.3      # az időjárás betűje a dátuméhoz képest; három kocka szélesen
STEP = 1.5                          # az időjárás alapvonala ennyivel a dátumé fölött, a dátum betűméretének arányában
LEAST = 14                          # az időjárás legkisebb betűje a szám mellett, dp
SMALL = 18                          # az időjárás betűje két kocka szélesen, dp
BLEND_S = 1.5                       # ennyi idő alatt úszik át az ég az új időjárásba
NOTHING = {"text": "", "temp": "", "sky": weather.CLEAR}        # nincs időjárás

NEW_MOON = datetime.datetime(2000, 1, 6, 18, 14, tzinfo=datetime.timezone.utc)
MOON_DAYS = 29.530588853


# ------------------------------------------------------------------ az égitest helye
def sky_state(now, lat, lon):
    """(a nap magassága fokban, a nappal vagy az éjszaka eltelt része, 1 nappal / 0 éjjel); `now` időzónás idő.

    A napkelték és napnyugták három napból jönnek, mert messzi hosszúságon a helyi nap máshol kezdődik.
    Ahol a nap épp nem kel fel vagy nem megy le, ott a helyi napidő adja az égitest útját.
    """
    elevation = pth_design.sun_elevation(now, lat, lon)
    events = [pth_design.sun_events((now + DAY * n).date(), lat, lon) for n in (-1, 0, 1)]
    known = [(rise, sset) for rise, sset in events if rise is not None]
    for rise, sset in known:
        if rise - HALF_HOUR < now < sset + HALF_HOUR:
            return elevation, (now - rise) / (sset - rise), 1.0
    before = [sset for _rise, sset in known if sset <= now]
    after = [rise for rise, _sset in known if rise >= now]
    if before and after and min(after) - max(before) < DAY:
        return elevation, (now - max(before)) / (min(after) - max(before)), 0.0
    utc = now.astimezone(datetime.timezone.utc)
    solar = ((utc.hour + utc.minute / 60 + lon / 15) % 24) / 24
    return (elevation, solar, 1.0) if elevation > -0.833 else (elevation, (solar + 0.5) % 1.0, 0.0)


def moon_phase(now):
    """A hold fázisa radiánban: 0 újhold, π telihold."""
    return (now - NEW_MOON) / DAY / MOON_DAYS % 1.0 * 2 * math.pi


def digit_size(w, h, rows, em, date=0.0):
    """Az idő betűmérete dp-ben. `em`: a négy számjegy szélessége a betűméret arányában, `date`: ennyi hely kell
    mellette a dátumnak."""
    if rows > 1:
        return max(1.0, min((w - 2 * PAD_X - date) / em, 0.35 * h / CAP))
    return max(1.0, min((0.64 * w - PAD_X) / em, 0.60 * h / CAP))


def free_sky(w, h, rows, digits, top, tall, low):
    """A szabad ég (x0, x1, y0, látóhatár) dp-ben: itt jár az égitest, minden szöveg kívül esik rajta. `digits`: az idő
    szélessége, `top`: a fönti szövegek alja, `tall`: a lentiek magassága, `low`: egy sorban van-e felirat a dombokon."""
    if rows > 1:
        return 16, w - 16, top, h - BOTTOM - tall - lift(h)
    return PAD_X + digits + 12, w - 14, 9, (0.66 if low else 0.72) * h


def orbit(room, h, elevation, f, day):
    """Az égitest (x, y, sugár) dp-ben a szabad égen; napkeltekor és napnyugtakor félig a dombok mögött van."""
    x0, x1, y0, hz = room
    warm = 1.0 - smooth(4, 16, elevation)
    r = min((hz - y0) * (0.24 + 0.12 * warm if day else 0.27), 0.30 * (x1 - x0), 0.17 * h, 64)
    top, edge = y0 + r + 4, r + 4
    x = x0 + edge + (x1 - x0 - 2 * edge) * sat(f)
    if day:
        return x, hz + 2 - (hz + 2 - top) * math.sin(math.pi * max(-0.1, min(1.1, f))), r
    return x, min(hz - 0.9 * r, hz - (hz - top) * math.sin(math.pi * (0.17 + 0.66 * f))), r


def time_text(now):
    return f"{now.hour}:{now.minute:02d}"


def date_texts(now, cols):
    """A dátum a leghosszabb alakjától a legrövidebbig; három kocka szélességig eleve rövidítve."""
    m, d, w = now.month - 1, now.day, now.weekday()
    texts = [f"{MONTHS[m]} {d}., {DAYS[w]}", f"{MONTHS_SHORT[m]} {d}., {DAYS[w]}", f"{MONTHS_SHORT[m]} {d}., {DAYS_SHORT[w]}"]
    return texts if cols > 3 else texts[1:]


# ------------------------------------------------------------------ a widget
class Clock(Widget):
    kind, name = "clock", "Óra"
    least, usual = (2, 1), (4, 2)
    scene, extras = SCENE, (FALL, FOG, BOLT)

    def __init__(self, card, settings):
        super().__init__(card, settings)
        self.now, self.told = card.now(), NOTHING            # amit a szöveg most mutat
        self.cols, self.rows = self.usual
        self._sky = None                         # az utoljára kért kép időjárása
        self._laid = None                        # (mihez készült, a sorok, a szabad ég, a fönti szövegek téglalapja)

    def build(self):
        self.canvas = Canvas(self.card, self.draw)
        return self.canvas

    def resize(self, cols, rows, width, height):
        self.cols, self.rows = cols, rows

    def home(self, snap):
        v = weather.view(snap, time.monotonic())
        return v and {"text": v["text"], "temp": weather.degrees(v["temp"]), "sky": v["sky"], "open": v["state"] is not None}

    def opens(self):
        return self.card.data is not None and self.card.data["open"]

    def detail(self):
        from widget_clock_detail import View
        return View(self.card)

    def refresh(self, now):
        size, k, told = self.card.size[2:], self.card.k, self.card.data or NOTHING
        lines, room, box = self.lay_out(now, told, *size)
        moving = self.card.moving()
        values = self.values(now, room, box, size[0] / k, size[1] / k, told["sky"], moving)
        blend = BLEND_S if self._sky not in (None, told["sky"]) else 0.0
        self._sky = told["sky"]
        self.card.picture(values, then=lambda: self._show(now, told), shades=[text_shade(lines, size, 12 * k, 0.5)],
                          blend=blend, layers=layers(values) if moving else ())

    def values(self, now, room, box, w, h, sky=weather.CLEAR, moving=False):
        """A jelenet adatai (V); a méretek dp-ben."""
        lat, lon = self.card.place()
        elevation, f, day = sky_state(now, lat, lon)
        x, y, r = orbit(room, h, elevation, f, day)
        return (elevation, x / w, y / h, day, room[3] / h, r / h, moon_phase(now), *box, -1.0 if lat < 0 else 1.0, *sky,
                LOW_FLASH if moving else STILL_FLASH, 0.0 if moving else 1.0)

    def _show(self, now, told):
        self.now, self.told = now, told
        self.canvas.queue_draw()

    # -------------------------------------------------------------- szöveg
    def lay_out(self, now, told, w, h):
        """A megadott képpontméretben ([(Text, x, y)], a szabad ég, a fönti szövegek téglalapja dp-ben); az első sor
        az idő."""
        key = (w, h, self.cols, self.rows, time_text(now), now.date(), told["text"], told["temp"])
        if self._laid is not None and self._laid[0] == key:
            return self._laid[1:]
        k, big = self.card.k, {"weight": 300, "spacing": -0.045, "digits": True}
        w, h, beside = w / k, h / k, self.cols > 2
        # A méret mindig négy számjegyre készül, így 9:59 és 10:00 között sem ugrik
        em = Text(self.canvas, "00:00", 200.0, **big).ink[2] / 200
        above = self._above(told, w) if self.rows > 1 and not beside else []
        left = w - 2 * PAD_X - (above[0][0].width / k + 12 if above and told["temp"] else 0.0)
        date, need = self._date(now, left, h, em) if self.rows > 1 else (None, 0.0)
        if date is not None and beside:            # inkább a szám legyen kisebb, mint hogy a felirat olvashatatlan
            need = max(need, self._wide(self._words(told, LEAST, w)) + DATE_GAP)
        size = digit_size(w, h, self.rows, em, need if beside else 0.0)
        full = Text(self.canvas, "00:00", size * k, **big)
        digits = Text(self.canvas, time_text(now), size * k, **big)
        base = (h - BOTTOM if self.rows > 1 else (h + CAP * size) / 2) * k
        lines, tall, low = [(digits, PAD_X * k - full.ink[0], base - digits.baseline)], CAP * size, False
        if date is not None and beside:
            lines.append((date, (w - PAD_X) * k - date.width, base - date.baseline))
            ds = date.size / k
            words = self._words(told, ds * (WEATHER if self.cols > 3 else WEATHER_3), w - 2 * PAD_X - size * em - DATE_GAP)
            lines += self._right(words, w - PAD_X, h - BOTTOM - STEP * ds)
            if words:
                tall = max(tall, STEP * ds + 0.8 * words[0].size / k)
        elif date is not None:
            lines += [(date, PAD_X * k, PAD_Y * k), *above]
        else:
            words = self._words({**told, "text": told["text"].lower() if self.cols > 3 else ""}, 20 if beside else 19,
                                w - PAD_X - size * em - 40, temp_first=True)
            lines += self._right(words, w - 20, h - 12)
            low = bool(words)
        end = max([44.0, *((y + text.height) / k for text, _x, y in above)]) if self.rows > 1 and not beside else 0.0
        room = free_sky(w, h, self.rows, size * em, end + 4 if end else 14, tall, low)
        self._laid = key, lines, room, (18, 14, w - 18, end) if end else NO_DATE
        return self._laid[1:]

    def _words(self, told, size, room, temp_first=False):
        """A felirat és a vastagabb hőfok egymás mellé, legfeljebb `size` dp-s betűvel, de `room` dp szélesen elférve."""
        parts = [(told["text"], 500), (told["temp"], 600)]
        parts = [p for p in (reversed(parts) if temp_first else parts) if p[0]]
        k = self.card.k
        while parts:
            words = [Text(self.canvas, text, size * k, weight) for text, weight in parts]
            wide = self._wide(words)
            if wide <= room or size <= 1:
                return words
            size = max(1.0, min(size * room / wide, size - 0.25))
        return []

    def _wide(self, words):
        """A szavak szélessége egymás mellett, dp-ben."""
        return (sum(t.width for t in words) + sum(0.3 * t.size for t in words[1:])) / self.card.k

    def _right(self, words, right, base):
        """A szavak helye: jobbra zárva `right`-ig, `base` alapvonalon (dp)."""
        k, out = self.card.k, []
        x = right * k
        for text in reversed(words):
            x -= text.width
            out.append((text, x, base * k - text.baseline))
            x -= 0.3 * text.size
        return out

    def _above(self, told, w):
        """Két kocka szélesen: fent jobbra a hőfok, három sortól alatta a felirat."""
        k, out = self.card.k, []
        for text, size, weight in ((told["temp"], SMALL, 600), (told["text"] if self.rows > 2 else "", SMALL - 1, 500)):
            if text:
                line = Text(self.canvas, text, size * k, weight)
                out.append((line, (w - PAD_X) * k - line.width, (PAD_Y if weight == 600 else PAD_Y + 23) * k))
        return out

    def _date(self, now, room, h, em):
        """(a dátum, a helye a szám mellett dp-ben): a leghosszabb alak, amely mellett a szám háromszor akkora marad;
        ha úgy nem fér el, kisebb betűvel, majd rövidítve. Két kocka szélesen a szám fölött áll."""
        beside = self.cols > 2
        want = max(DATE, min(DATE_MAX, 0.083 * h)) if beside else DATE
        for text in date_texts(now, self.cols):
            wide = Text(self.canvas, text, want * self.card.k).width / (want * self.card.k)
            size = min(want, (room - DATE_GAP) / (wide + 3 * em) if beside else room / wide)
            if size >= DATE:
                break
        line = Text(self.canvas, text, max(1.0, size) * self.card.k)      # a betű arányai a mérettel változnak
        return line, line.width / self.card.k + DATE_GAP

    def draw(self, snap, w, h):
        for text, x, y in self.lay_out(self.now, self.told, w, h)[0]:
            text.draw(snap, x, y)
