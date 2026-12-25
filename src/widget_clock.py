#!/usr/bin/env python3
"""Pi5 Touch Home – az óra widget: idő és dátum egy tájon, ahol a nap a valódi helyén jár."""
import datetime
import math

import cairo

import design as pth_design
from widget_base import PAD_X, PAD_Y, Canvas, Text, Widget, largest
from widget_scene import Scene, mix, ridge, sky, smooth

MONTHS = ("január", "február", "március", "április", "május", "június", "július", "augusztus", "szeptember",
          "október", "november", "december")
MONTHS_SHORT = ("jan.", "febr.", "márc.", "ápr.", "máj.", "jún.", "júl.", "aug.", "szept.", "okt.", "nov.", "dec.")
DAYS = ("hétfő", "kedd", "szerda", "csütörtök", "péntek", "szombat", "vasárnap")
DAYS_SHORT = ("h.", "k.", "sze.", "cs.", "p.", "szo.", "v.")

HALF_HOUR = datetime.timedelta(minutes=30)
DAY = datetime.timedelta(days=1)

# V[0]: a nap magassága fokban, V[1], V[2]: a nap vagy a hold helye (0–1), V[3]: 1 nappal, 0 éjjel
GLSL = """
vec3 scene(vec2 p,vec2 u){float al=V[0];vec2 sp=vec2(V[1],V[2])*R;float q=length(p-sp)/R.y,asp=R.x/R.y;vec3 c=sky(u,al);
if(V[3]>.5){float warm=1.-smoothstep(4.,16.,al),r=mix(.15,.30,warm);
  vec3 gl=mix(vec3(1.,.86,.60),vec3(1.,.42,.08),warm);float yy=(p.y-sp.y)/(r*R.y);
  vec3 di=mix(vec3(1.,.97,.86),mix(vec3(1.,.78,.26),vec3(.98,.33,.06),sat(yy*.5+.5)),warm);
  c+=gl*(exp(-q*2.1)*.55+exp(-max(q-r,0.)*mix(9.,5.,warm))*.38)*E;
  c=mix(c,di,smoothstep(r+.012,r-.012,q)*E*mix(.80,.96,warm));}
else{float st=0.;
  for(int i=0;i<2;i++){float g=26.+float(i)*22.;vec2 a=p/g,ce=floor(a);float h=h1(ce+float(i)*31.);
    vec2 o=vec2(h1(ce+3.1),h1(ce+8.7))*.7+.15;
    st+=step(.80,h)*smoothstep(1.3,.2,length(fract(a)-o)*g)*(.3+.7*h1(ce+1.7));}
  c+=st*vec3(.75,.85,1.)*.8*(1.-u.y*.7)*smoothstep(-3.,-10.,al);
  float r=.15;vec3 m=vec3(.80,.86,.96)*(.80+.28*fbm((p-sp)/R.y*13.));
  float ph=smoothstep(.0,.07,length((p-sp)/R.y-vec2(-.075,-.03))-.135);
  c+=vec3(.35,.48,.80)*exp(-q*4.)*.42*E*smoothstep(-2.,-8.,al);
  c=mix(c,m,smoothstep(r+.01,r-.01,q)*ph*E*smoothstep(-2.,-8.,al));}
vec3 hz=sky(vec2(.5,1.),al);float near=exp(-abs(p.x-sp.x)/R.y*1.5);
for(int i=0;i<3;i++){float f=float(i),y=.70+f*.115-ridge(u.x*asp,.62+f*.32,f+1.3)*(.34-f*.07);float e=(u.y-y)*R.y;
  vec3 g=mix(hz*mix(.46,.34,f*.5),vec3(.012,.016,.028),.30+f*.32);
  g+=hz*exp(-e/(16.+f*8.))*.22*(V[3]>.5?.4+near:.35);c=mix(c,g,smoothstep(-.7,.7,e));}
return c;}
"""


# ------------------------------------------------------------------ az égitest helye
def sky_state(now, lat, lon):
    """(a nap magassága fokban, x, y, 1 nappal / 0 éjjel) a jelenethez; `now` időzónás idő.

    A napkelték és napnyugták három napból jönnek, mert messzi hosszúságon a helyi nap máshol kezdődik.
    Ahol a nap épp nem kel fel vagy nem megy le, ott a helyi napidő adja az égitest útját.
    """
    elevation = pth_design.sun_elevation(now, lat, lon)
    events = [pth_design.sun_events((now + DAY * n).date(), lat, lon) for n in (-1, 0, 1)]
    known = [(rise, sset) for rise, sset in events if rise is not None]
    for rise, sset in known:
        if rise - HALF_HOUR < now < sset + HALF_HOUR:
            return elevation, *_sun_at((now - rise) / (sset - rise)), 1.0
    before = [sset for _rise, sset in known if sset <= now]
    after = [rise for rise, _sset in known if rise >= now]
    if before and after and min(after) - max(before) < DAY:
        return elevation, *_moon_at((now - max(before)) / (min(after) - max(before))), 0.0
    utc = now.astimezone(datetime.timezone.utc)
    solar = ((utc.hour + utc.minute / 60 + lon / 15) % 24) / 24
    if elevation > -0.833:
        return elevation, *_sun_at(solar), 1.0
    return elevation, *_moon_at((solar + 0.5) % 1.0), 0.0


def _sun_at(f):
    return 0.12 + 0.76 * f, 0.80 - 0.55 * math.sin(math.pi * max(-0.1, min(1.1, f)))


def _moon_at(f):
    return 0.14 + 0.72 * f, 0.62 - 0.36 * math.sin(math.pi * f)


def time_text(now):
    return f"{now.hour}:{now.minute:02d}"


def date_texts(now, cols):
    """A dátum a leghosszabb alakjától a legrövidebbig; két kocka szélesen eleve rövidítve."""
    m, d, w = now.month - 1, now.day, now.weekday()
    texts = [f"{MONTHS[m]} {d}., {DAYS[w]}", f"{MONTHS_SHORT[m]} {d}., {DAYS[w]}", f"{MONTHS_SHORT[m]} {d}., {DAYS_SHORT[w]}"]
    return texts if cols > 2 else texts[1:]


# ------------------------------------------------------------------ a jelenet Cairóval (GPU nélkül)
def paint(cr, w, h, values, light):
    al, sx, sy, day = values[:4]
    grad = cairo.LinearGradient(0, 0, 0, h)
    for i in range(11):
        grad.add_color_stop_rgb(i / 10, *sky(i / 10, al))
    cr.set_source(grad)
    cr.paint()
    x, y = sx * w, sy * h
    if day > 0.5:
        warm = 1.0 - smooth(4, 16, al)
        glow, r = mix((1, 0.86, 0.60), (1, 0.42, 0.08), warm), (0.15 + 0.15 * warm) * h
        _glow(cr, x, y, h * 1.5, glow, 0.62 * light)
        disc = cairo.LinearGradient(0, y - r, 0, y + r)
        disc.add_color_stop_rgba(0, *mix((1, 0.97, 0.86), (1, 0.78, 0.26), warm), light * (0.80 + 0.16 * warm))
        disc.add_color_stop_rgba(1, *mix((1, 0.97, 0.86), (0.98, 0.33, 0.06), warm), light * (0.80 + 0.16 * warm))
        cr.set_source(disc)
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.fill()
    else:
        _stars(cr, w, h, smooth(-3, -10, al))
        up, r = light * smooth(-2, -8, al), 0.15 * h
        _glow(cr, x, y, h * 0.9, (0.35, 0.48, 0.80), 0.40 * up)
        cr.push_group()                                  # a holdsarló: korong, amelyből egy másik kivesz
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgba(0.75, 0.81, 0.90, up)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_DEST_OUT)
        cr.arc(x - 0.075 * h, y - 0.03 * h, 0.17 * h, 0, 2 * math.pi)
        cr.set_source_rgba(0, 0, 0, 1)
        cr.fill()
        cr.pop_group_to_source()
        cr.paint()
    horizon = sky(1.0, al)
    for i in range(3):
        base = mix(tuple(v * (0.46 - 0.06 * i) for v in horizon), (0.012, 0.016, 0.028), 0.30 + i * 0.32)
        cr.move_to(0, h)
        for step in range(int(w / 5) + 2):
            px = step * 5.0
            cr.line_to(px, h * (0.70 + i * 0.115 - ridge(px / h, 0.62 + i * 0.32, i + 1.3) * (0.34 - i * 0.07)))
        cr.line_to(w + 5, h)
        cr.close_path()
        cr.set_source_rgb(*base)
        cr.fill()


def _glow(cr, x, y, radius, color, strength):
    glow = cairo.RadialGradient(x, y, 0, x, y, radius)
    for i in range(7):
        t = i / 6
        glow.add_color_stop_rgba(t, *color, strength * (math.exp(-3.2 * t) - math.exp(-3.2)) / (1 - math.exp(-3.2)))
    cr.set_source(glow)
    cr.paint()


def _stars(cr, w, h, strength):
    for i in range(int(w * h / 2600)):                    # ugyanott állnak, amíg a méret nem változik
        a, b, c = ((i + 1) * n % 1.0 for n in (0.754877, 0.569840, 0.618034))
        cr.arc(a * w, b * h * 0.8, 0.5 + 0.5 * c, 0, 2 * math.pi)
        cr.set_source_rgba(0.75, 0.85, 1.0, strength * (0.25 + 0.55 * c) * (1 - 0.6 * b))
        cr.fill()


# ------------------------------------------------------------------ a widget
class Clock(Widget):
    kind, name = "clock", "Óra"
    least, usual = (2, 1), (4, 2)
    scene = Scene("clock", GLSL, paint)

    def __init__(self, card, settings):
        super().__init__(card, settings)
        self.now = card.now()
        self.cols, self.rows = self.usual
        self._laid = None                        # (mihez készült, a sorok)

    def build(self):
        self.canvas = Canvas(self.card, self.draw)
        return self.canvas

    def resize(self, cols, rows, width, height):
        self.cols, self.rows = cols, rows

    def refresh(self, now):
        size, k = self.card.size[2:], self.card.k
        state, shades = sky_state(now, *self.card.place()), []
        for text, x, y, box in self.lines(now, *size):
            glare = _glare(state, box, *size)
            shades.append(text.shade(x, y, size, 12 * k, 0.5 + 0.35 * glare))
            if glare > 0:                            # a nap korongja előtt a betűk szélénél is
                shades.append(text.shade(x, y, size, text.size * 0.16, 0.9 * glare))
        self.card.picture(state, then=lambda: self._show(now), shades=shades)

    def _show(self, now):
        self.now = now
        self.canvas.queue_draw()

    # -------------------------------------------------------------- szöveg
    def lines(self, now, w, h):
        """A sorok a megadott képpontméretben: [(Text, x, y, látható téglalap)]; az első az idő."""
        key = (w, h, self.cols, self.rows, time_text(now), now.date())
        if self._laid is not None and self._laid[0] == key:
            return self._laid[1]
        k, big = self.card.k, {"weight": 300, "spacing": -0.045, "digits": True}
        pad_x, pad_y = min(PAD_X * k, w * 0.1), min(PAD_Y * k, h * 0.17)
        room, top, out = w - 2 * pad_x, pad_y, []
        if self.rows > 1:
            date = self._date(now, room, (22 if self.cols > 3 else 18) * k)
            out.append(self._line(date, pad_x, pad_y))
            top += date.height + 8 * k
        # A méret mindig négy számjegyre készül, így 9:59 és 10:00 között sem ugrik
        size = largest(self.canvas, "00:00", room, h - top - pad_y, **big) * (0.86 if self.rows > 1 else 1.0)
        full = Text(self.canvas, "00:00", size, **big)
        time = Text(self.canvas, time_text(now), size, **big)
        if self.rows > 1:
            left, up = pad_x - full.ink[0], h - pad_y - full.ink[3]
        else:                                        # egy sor magasan csak az idő látszik, középen
            left, up = (w - time.ink[2]) / 2 - time.ink[0], (h - full.ink[3]) / 2
        out.insert(0, self._line(time, left, up - full.ink[1]))
        self._laid = key, out
        return out

    def _date(self, now, room, size):
        """A leghosszabb alak, amelyik kifér; ha a legrövidebb sem, kisebb betűvel."""
        for text in date_texts(now, self.cols):
            line = Text(self.canvas, text, size)
            if line.width <= room:
                return line
        return Text(self.canvas, text, size * room / line.width)

    @staticmethod
    def _line(text, x, y):
        ix, iy, iw, ih = text.ink
        return text, x, y, (x + ix, y + iy, x + ix + iw, y + iy + ih)

    def draw(self, snap, w, h):
        for text, x, y, _box in self.lines(self.now, w, h):
            text.draw(snap, x, y)


def _glare(state, box, w, h):
    """Mennyire van a szöveg a nap korongja előtt (0–1): ott erősebb árnyék kell az olvashatósághoz."""
    al, sx, sy, day = state
    if day < 0.5:
        return 0.0
    r = (0.30 - 0.15 * smooth(4, 16, al)) * h
    x, y = sx * w, sy * h
    gap = math.hypot(max(box[0] - x, x - box[2], 0.0), max(box[1] - y, y - box[3], 0.0))
    return 1.0 - smooth(r, r + 0.25 * h, gap)
