#!/usr/bin/env python3
"""Pi5 Touch Home – az óra widget: idő és dátum egy tájon, ahol a nap a valódi helyén jár."""
import datetime
import math

import cairo

import design as pth_design
from widget_base import PAD_X, PAD_Y, Canvas, Text, Widget
from widget_scene import Scene, mix, ridge, sat, sky, smooth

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

NEW_MOON = datetime.datetime(2000, 1, 6, 18, 14, tzinfo=datetime.timezone.utc)
MOON_DAYS = 29.530588853

# V[0]: a nap magassága fokban, V[1], V[2]: az égitest helye (0–1), V[3]: 1 nappal, 0 éjjel, V[4]: a látóhatár és
# V[5]: az égitest sugara a magasság arányában, V[6]: a hold fázisa (radián), V[7]…V[10]: a dátum téglalapja dp-ben,
# ahol nincs csillag, V[11]: 1 az északi, −1 a déli féltekén. Az időjárásé (még mind 0): V[12] borultság, V[13] eső,
# V[14] hó, V[15] köd, V[16] villám, V[17] a villám fénye.
GLSL = """
vec3 scene(vec2 p,vec2 u){float al=V[0],H=V[4],r=V[5];vec2 sp=vec2(V[1],V[2])*R;float q=length(p-sp)/R.y,asp=R.x/R.y;vec2 su=vec2(u.x,u.y/H);vec3 c=sky(su,al);float see=1.-smoothstep(.62,.95,V[12]);
if(V[3]>.5){float warm=1.-smoothstep(4.,16.,al);vec3 gl=mix(vec3(1.,.86,.60),vec3(1.,.42,.08),warm);float yy=(p.y-sp.y)/(r*R.y),g=q*.24/r;vec3 di=mix(vec3(1.,.97,.86),mix(vec3(1.,.80,.30),vec3(.98,.36,.07),sat(yy*.5+.5)),warm);
c+=gl*(exp(-g*2.)*.50+exp(-max(g-.24,0.)*mix(9.,5.,warm))*.36)*E;c=mix(c,di,smoothstep(r+1./R.y,r-1./R.y,q)*E*mix(.86,.96,warm)*see);}
else{float up=smoothstep(-2.,-8.,al),st=0.;for(int i=0;i<3;i++){float fi=float(i),g=19.+fi*17.;vec2 a=p/g,ce=floor(a);float h=h1(ce+fi*31.);vec2 o=vec2(h1(ce+3.1+fi),h1(ce+8.7))*.7+.15;float m=h1(ce+1.7+fi*3.);st+=step(.80,h)*smoothstep(.65+m*.75,.15,length(fract(a)-o)*g)*(.18+.82*m*m);}
float mw=fbm(p/R.y*2.6+vec2(3.,p.x/R.y*.8));c+=vec3(.10,.13,.24)*smoothstep(.46,.80,mw)*.50*up;
vec2 bx=max(vec2(V[7],V[8])-p,p-vec2(V[9],V[10]));float keep=smoothstep(3.,16.,max(bx.x,bx.y))*step(r*1.12,q);
c+=vec3(.05,.08,.17)*pow(sat(su.y),3.)*up;c+=st*vec3(.78,.87,1.)*(1.-su.y*.75)*smoothstep(-3.,-10.,al)*keep*see*(1.-V[15]);
vec2 n=(p-sp)/(r*R.y);float tl=-.38*V[11];n=mat2(cos(tl),sin(tl),-sin(tl),cos(tl))*n;float d2=dot(n,n);vec3 N=vec3(n.x*V[11],n.y,sqrt(max(0.,1.-d2)));float ph=V[6];vec3 L=vec3(sin(ph),0.,-cos(ph));float li=smoothstep(-.06,.22,dot(N,L)),ill=.5-.5*cos(ph);
vec3 mo=mix(vec3(.93,.94,.97),vec3(.62,.67,.77),smoothstep(.36,.66,fbm(n*2.1+vec2(1.7,4.6)))*.80)*(.88+.22*fbm(n*6.));mo*=.80+.20*N.z;
vec2 lc=sp+vec2(sin(ph)*V[11],0.)*r*R.y*.45;float gq=length(p-lc)/(r*R.y);c+=vec3(.34,.47,.82)*(exp(-gq*.62)*.46+exp(-gq*1.7)*.35)*(.25+.75*ill)*E*up;
vec3 body=mix(c*.55+vec3(.030,.038,.062),mo,li);c=mix(c,body,smoothstep(r+1./R.y,r-1./R.y,q)*E*up*see);}
float cv=V[12],rn=V[13],sn=V[14],fg=V[15],d=smoothstep(-5.,9.,al),w=exp(-pow((al+.5)/6.5,2.)),ov=smoothstep(.62,1.,cv);
vec3 gy=mix(vec3(.045,.058,.095),vec3(.36,.44,.53),d)*(1.-.30*rn-.12*sn);gy=mix(gy,vec3(.44,.22,.17),w*.42*(1.-.6*rn));
if(cv>.02){float un=R.y*H;vec2 a=vec2(p.x/un*.66+T*.004,p.y/un*1.35+2.);float n=fbm(a+.55*fbm(a*1.7+4.))+.36*(1.-ov)*exp(-dot((p-sp-vec2(1.15,.30)*r*R.y)/(vec2(2.5,.95)*r*R.y),(p-sp-vec2(1.15,.30)*r*R.y)/(vec2(2.5,.95)*r*R.y))),sh=fbm(a*1.02+vec2(.05,-.13)+.55*fbm(a*1.7+4.));float th=mix(.74,.30,cv),dn=smoothstep(th,th+.24,n+(.45-su.y)*.16);
vec3 cc=mix(vec3(.135,.160,.235),vec3(.76,.82,.89),d)*(1.-.42*rn-.20*sn);cc=mix(cc,vec3(1.,.50,.27),w*.55*(1.-.7*rn));cc*=.66+1.1*clamp(n-sh+.22,0.,.55);cc+=(V[3]>.5?vec3(1.,.72,.42)*(.25+.35*w):vec3(.30,.38,.60)*.34)*exp(-q*2.6)*(1.-ov*.75)*E;
c=mix(c,gy*(.80+.45*su.y),ov*.84);c=mix(c,cc,dn*mix(.92,.62,ov));}
if(V[16]>.5){float fl=V[17],bx=R.x*.70+(fbm(vec2(p.y*.035,3.))-.5)*R.y*.42,by=smoothstep(H*1.02,H*.98,u.y)*smoothstep(.02,.10,u.y);float bd=abs(p.x-bx);float b2=abs(p.x-(bx+(p.y-R.y*H*.45)*.55+(fbm(vec2(p.y*.06,9.))-.5)*20.));float br=smoothstep(H*.45,H*.47,u.y)*smoothstep(H*.86,H*.80,u.y);c+=vec3(.55,.62,.95)*exp(-length((p-vec2(R.x*.70,R.y*H*.3))/R.y)*1.7)*.62*fl;c+=vec3(.86,.90,1.)*(exp(-bd/.9)*1.1+exp(-bd/9.)*.32)*by*fl+vec3(.8,.85,1.)*exp(-b2/.7)*.65*br*fl;}
vec3 hz=sky(vec2(.5,1.),al);hz=mix(hz,gy*1.15,ov*.88);float near=exp(-abs(p.x-sp.x)/R.y*1.4)*(1.-ov*.85);float am=min(.30,(1.-H)*.92),ml=V[3]>.5?0.:(.5-.5*cos(V[6]))*smoothstep(-2.,-8.,al)*E*(1.-ov*.8);
vec3 fc=mix(vec3(.085,.105,.150),vec3(.47,.53,.59),d);fc=mix(fc,vec3(.58,.36,.27),w*.45);
c=mix(c,fc*(.86+.14*su.y),fg*clamp(.66+.40*su.y+.42*(fbm(vec2(p.x/R.y*1.1+T*.02,u.y*3.))-.5),0.,.97));
for(int i=0;i<4;i++){float f=float(i),y=H+f*(1.-H)*.21-ridge(u.x*asp,.70+f*.34,f+1.3)*am*(1.-f*.16);float e=(u.y-y)*R.y;vec3 g=mix(hz*mix(.50,.30,f*.33),vec3(.010,.014,.026),.24+f*.21);g+=hz*exp(-e/(9.+f*7.))*(V[3]>.5?.10+near*.24:.13+near*.20);g*=1.-.45*ml;g+=vec3(.13,.18,.32)*ml*(.16+.84*near)*(.35+.65*fbm(vec2(p.x*.03+p.y*.02,p.y*.05)+f*5.))*exp(-e/(R.y*.045))*(1.-f*.20);
if(sn>.01){vec3 sc=mix(vec3(.25,.31,.44),vec3(.64,.75,.90),d);sc=mix(sc,vec3(.85,.55,.45),w*.35);float rel=fbm(vec2(p.x*.016+p.y*.03,p.y*.05)+f*3.);g=mix(g,sc*(.50+.30*exp(-e/(R.y*.075))+.20*(rel-.5)*exp(-e/(R.y*.12)))*(1.-f*.09),.94*min(1.,sn*1.6));}
c=mix(c,g,smoothstep(-.7,.7,e));if(fg>.01){float m=fbm(vec2(p.x/R.y*1.3+f*4.+T*.03*(1.+f*.4),u.y*4.5+f));c=mix(c,fc*(1.-f*.07),fg*(.92-f*.17)*smoothstep(.16,.66,m+.12)*step(0.,e+1.));}}
if(rn>.01)for(int i=0;i<3;i++){float f=float(i),g=10.+f*7.;float xx=(p.x+p.y*.20)/g,co=floor(xx);vec2 a=vec2(xx,p.y/(44.+f*22.)-T*(2.3-f*.4)+h1(vec2(co,f))*9.);float l=smoothstep(.085,.0,abs(fract(a.x)-.5))*smoothstep(.0,.55,fract(a.y))*step(fract(a.y),.55)*step(1.-rn*.95,h1(vec2(co,floor(a.y)+f*7.)))*mix(1.,.38,smoothstep(H,H+.08,u.y));c+=mix(vec3(.30,.38,.55),vec3(.70,.80,.94),d)*l*(.26+f*.08)*E;}
if(sn>.01)for(int i=0;i<4;i++){float f=float(i),g=19.+f*13.;vec2 a=vec2(p.x+sin(p.y*.018+T*.45+f*2.)*(6.+f*3.),p.y-T*(13.+f*8.))/g,ce=floor(a);vec2 o=vec2(h1(ce+f*3.),h1(ce+4.+f))*.7+.15;c+=mix(vec3(.62,.70,.86),vec3(.95),d)*smoothstep(1.2+f*.75,.25,length(fract(a)-o)*g)*step(1.-sn*.62,h1(ce+7.+f))*.80*E*mix(1.,.20,max(smoothstep(H,H+.08,u.y),1.-smoothstep(2.,14.,max(max(V[7]-p.x,p.x-V[9]),max(V[8]-p.y,p.y-V[10])))));}
c*=1.-.24*(fg+sn*.7)*smoothstep(H,1.,u.y);
return c;}
"""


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


def lift(h):
    """Ennyivel van a látóhatár a szám teteje fölött, dp-ben."""
    return min(16, 0.045 * h)


def free_sky(w, h, cols, rows, size, em):
    """A szabad ég (x0, x1, y0, látóhatár) dp-ben: itt jár az égitest, a szám és a dátum mindig kívül esik rajta."""
    if rows > 1:
        return 16, w - 16, 14 if cols > 2 else 48, h - BOTTOM - CAP * size - lift(h)
    return PAD_X + size * em + 12, w - 14, 9, 0.72 * h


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


# ------------------------------------------------------------------ a jelenet Cairóval (GPU nélkül)
def paint(cr, w, h, values, light):
    al, sx, sy, day, horizon, radius, phase = values[:7]
    x, y, r, ground = sx * w, sy * h, radius * h, horizon * h
    grad = cairo.LinearGradient(0, 0, 0, ground)
    for i in range(11):
        grad.add_color_stop_rgb(i / 10, *sky(i / 10, al))
    cr.set_source(grad)
    cr.paint()
    if day > 0.5:
        warm = 1.0 - smooth(4, 16, al)
        _glow(cr, x, y, r * 6, mix((1, 0.86, 0.60), (1, 0.42, 0.08), warm), 0.62 * light)
        disc = cairo.LinearGradient(0, y - r, 0, y + r)
        disc.add_color_stop_rgba(0, *mix((1, 0.97, 0.86), (1, 0.80, 0.30), warm), light * (0.86 + 0.10 * warm))
        disc.add_color_stop_rgba(1, *mix((1, 0.97, 0.86), (0.98, 0.36, 0.07), warm), light * (0.86 + 0.10 * warm))
        cr.set_source(disc)
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.fill()
    else:
        up = light * smooth(-2, -8, al)
        _stars(cr, w, ground, smooth(-3, -10, al), (x, y, r * 1.12), values[7:11])
        _glow(cr, x, y, r * 5, (0.34, 0.47, 0.82), up * (0.15 + 0.45 * (0.5 - 0.5 * math.cos(phase))))
        _moon(cr, x, y, r, phase, values[11], up)
    low = sky(1.0, al)
    for i in range(4):
        cr.move_to(0, h)
        for step in range(int(w / 5) + 2):
            cr.line_to(step * 5.0, hill(i, step * 5.0, h, horizon))
        cr.line_to(w + 5, h)
        cr.close_path()
        cr.set_source_rgb(*mix(tuple(v * (0.50 - 0.066 * i) for v in low), (0.010, 0.014, 0.026), 0.24 + i * 0.21))
        cr.fill()


def hill(i, x, h, horizon):
    """Az `i`. dombsor teteje az `x` helyen, dp-ben. A leghátsó sosem ér a szám tetejéig: mögötte nem látszhat a nap."""
    tall = min(0.30, (1 - horizon) * 0.92) * (1 - i * 0.16)
    y = h * (horizon + i * (1 - horizon) * 0.21 - ridge(x / h, 0.70 + i * 0.34, i + 1.3) * tall)
    return y if i else min(y, h * horizon + 0.6 * lift(h))


def _moon(cr, x, y, r, phase, north, strength):
    """Halvány korong, rajta a megvilágított rész: a külső ív és a fényhatár félellipszise közt."""
    cr.save()
    cr.translate(x, y)
    cr.rotate(0.38 * north)
    cr.scale(math.copysign(r, math.sin(phase) * north), r)
    cr.arc(0, 0, 1, 0, 2 * math.pi)
    cr.set_source_rgba(0.067, 0.084, 0.138, 0.45 * strength)
    cr.fill()
    cr.arc(0, 0, 1, -math.pi / 2, math.pi / 2)
    edge = math.cos(phase)
    cr.scale(math.copysign(max(0.001, abs(edge)), edge), 1)
    cr.arc_negative(0, 0, 1, math.pi / 2, -math.pi / 2)
    cr.set_source_rgba(0.82, 0.84, 0.89, strength)
    cr.fill()
    cr.restore()


def _glow(cr, x, y, radius, color, strength):
    glow = cairo.RadialGradient(x, y, 0, x, y, radius)
    for i in range(7):
        t = i / 6
        glow.add_color_stop_rgba(t, *color, strength * (math.exp(-3.2 * t) - math.exp(-3.2)) / (1 - math.exp(-3.2)))
    cr.set_source(glow)
    cr.paint()


def _stars(cr, w, h, strength, moon, box):
    """Csillagok, de a hold korongján és a dátum mögött egy sem."""
    for i in range(int(w * h / 2000)):                    # ugyanott állnak, amíg a méret nem változik
        a, b, c = ((i + 1) * n % 1.0 for n in (0.754877, 0.569840, 0.618034))
        x, y = a * w, b * h
        if math.hypot(x - moon[0], y - moon[1]) < moon[2] or (box[0] < x < box[2] and box[1] < y < box[3]):
            continue
        cr.arc(x, y, 0.5 + 0.5 * c, 0, 2 * math.pi)
        cr.set_source_rgba(0.78, 0.87, 1.0, strength * (0.25 + 0.55 * c) * (1 - 0.75 * b))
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
        self._laid = None                        # (mihez készült, a sorok, a szabad ég)

    def build(self):
        self.canvas = Canvas(self.card, self.draw)
        return self.canvas

    def resize(self, cols, rows, width, height):
        self.cols, self.rows = cols, rows

    def refresh(self, now):
        size, k = self.card.size[2:], self.card.k
        lines, room = self.lay_out(now, *size)
        shades = [text.shade(x, y, size, 12 * k, 0.5) for text, x, y in lines]
        self.card.picture(self.values(now, room, size[0] / k, size[1] / k), then=lambda: self._show(now), shades=shades)

    def values(self, now, room, w, h):
        """A jelenet adatai (V); a méretek dp-ben."""
        lat, lon = self.card.place()
        elevation, f, day = sky_state(now, lat, lon)
        x, y, r = orbit(room, h, elevation, f, day)
        box = (18, 14, w - 18, 44) if self.rows > 1 and self.cols < 3 else NO_DATE
        return elevation, x / w, y / h, day, room[3] / h, r / h, moon_phase(now), *box, -1.0 if lat < 0 else 1.0

    def _show(self, now):
        self.now = now
        self.canvas.queue_draw()

    # -------------------------------------------------------------- szöveg
    def lay_out(self, now, w, h):
        """A megadott képpontméretben ([(Text, x, y)], a szabad ég dp-ben); az első sor az idő, a második a dátum."""
        key = (w, h, self.cols, self.rows, time_text(now), now.date())
        if self._laid is not None and self._laid[0] == key:
            return self._laid[1:]
        k, big = self.card.k, {"weight": 300, "spacing": -0.045, "digits": True}
        w, h, beside = w / k, h / k, self.cols > 2
        # A méret mindig négy számjegyre készül, így 9:59 és 10:00 között sem ugrik
        em = Text(self.canvas, "00:00", 200.0, **big).ink[2] / 200
        date, need = self._date(now, w - 2 * PAD_X, h, em) if self.rows > 1 else (None, 0.0)
        size = digit_size(w, h, self.rows, em, need if beside else 0.0)
        full = Text(self.canvas, "00:00", size * k, **big)
        time = Text(self.canvas, time_text(now), size * k, **big)
        base = (h - BOTTOM if self.rows > 1 else (h + CAP * size) / 2) * k
        lines = [(time, PAD_X * k - full.ink[0], base - time.baseline)]
        if date is not None and beside:
            lines.append((date, (w - PAD_X) * k - date.width, base - date.baseline))
        elif date is not None:
            lines.append((date, PAD_X * k, PAD_Y * k))
        self._laid = key, lines, free_sky(w, h, self.cols, self.rows, size, em)
        return self._laid[1:]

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
        for text, x, y in self.lay_out(self.now, w, h)[0]:
            text.draw(snap, x, y)
