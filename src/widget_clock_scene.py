#!/usr/bin/env python3
"""Pi5 Touch Home – az óra jelenete: ég, felhő, dombok és időjárás; a kész kép fölött mozgó rétegek; és ugyanaz
egyszerűbben, Cairóval.

Az ég, a felhő és a domb egy kép (`SCENE`), amely percenként vagy változáskor készül el. A csapadék, a köd és a
villám fénye külön, olcsó réteg (`layers`), ugyanabból a képletből; ha nem mozoghat (V[18] = 1), a képbe kerül.

V[0]: a nap magassága fokban, V[1], V[2]: az égitest helye (0–1), V[3]: 1 nappal, 0 éjjel, V[4]: a látóhatár és
V[5]: az égitest sugara a magasság arányában, V[6]: a hold fázisa (radián), V[7]…V[10]: a feliratok téglalapja az
égen dp-ben: ott nincs csillag, és a hó halványabb; V[11]: 1 az északi, −1 a déli féltekén, V[12] borultság,
V[13] eső, V[14] hó, V[15] köd, V[16] villám, V[17] a villám fénye, V[18]: 1, ha minden áll.
"""
import math

import cairo

from widget_motion import Layer
from widget_scene import Scene, mix, ridge, sky, smooth

LOW_FLASH, STILL_FLASH = 0.05, 0.8       # a villám két villanás közt, illetve ha semmi nem mozog
FLASH_EVERY_S, FLASH_S = 6.5, 1.5
FALL_FPS, FOG_FPS = 20, 10              # képkocka másodpercenként; mérve: docs/DESIGN.md

_COMMON = """
float hill(vec2 u,float f,float H){return H+f*(1.-H)*.21-ridge(u.x*R.x/R.y,.70+f*.34,f+1.3)*min(.30,(1.-H)*.92)*(1.-f*.16);}
float fogSky(vec2 p,vec2 u,float H){return clamp(.66+.40*u.y/H+.42*(fbm(vec2(p.x/R.y*1.1+T*.02,u.y*3.))-.5),0.,.97);}
float fogHill(vec2 p,vec2 u,float f,float e){float m=fbm(vec2(p.x/R.y*1.3+f*4.+T*.03*(1.+f*.4),u.y*4.5+f));
return (.92-f*.17)*smoothstep(.16,.66,m+.12)*step(0.,e+1.);}
vec3 fogColor(float al){vec3 c=mix(vec3(.085,.105,.150),vec3(.47,.53,.59),smoothstep(-5.,9.,al));
return mix(c,vec3(.58,.36,.27),exp(-pow((al+.5)/6.5,2.))*.45);}
float dim(vec2 u,float H){return 1.-.24*(V[15]+V[14]*.7)*smoothstep(H,1.,u.y);}
"""
_BOLT = """
vec3 bolt(vec2 p,vec2 u,float H,float fl){vec3 c=vec3(0.);float bx=R.x*.70+(fbm(vec2(p.y*.035,3.))-.5)*R.y*.42,by=smoothstep(H*1.02,H*.98,u.y)*smoothstep(.02,.10,u.y);float bd=abs(p.x-bx);float b2=abs(p.x-(bx+(p.y-R.y*H*.45)*.55+(fbm(vec2(p.y*.06,9.))-.5)*20.));float br=smoothstep(H*.45,H*.47,u.y)*smoothstep(H*.86,H*.80,u.y);c+=vec3(.55,.62,.95)*exp(-length((p-vec2(R.x*.70,R.y*H*.3))/R.y)*1.7)*.62*fl;c+=vec3(.86,.90,1.)*(exp(-bd/.9)*1.1+exp(-bd/9.)*.32)*by*fl+vec3(.8,.85,1.)*exp(-b2/.7)*.65*br*fl;return c;}
"""
_FALL = """
vec3 fall(vec2 p,vec2 u,float H){vec3 c=vec3(0.);float rn=V[13],sn=V[14],d=smoothstep(-5.,9.,V[0]);
if(rn>.01)for(int i=0;i<3;i++){float f=float(i),g=10.+f*7.;float xx=(p.x+p.y*.20)/g,co=floor(xx);vec2 a=vec2(xx,p.y/(44.+f*22.)-T*(2.3-f*.4)+h1(vec2(co,f))*9.);float l=smoothstep(.085,.0,abs(fract(a.x)-.5))*smoothstep(.0,.55,fract(a.y))*step(fract(a.y),.55)*step(1.-rn*.95,h1(vec2(co,floor(a.y)+f*7.)))*mix(1.,.38,smoothstep(H,H+.08,u.y));c+=mix(vec3(.30,.38,.55),vec3(.70,.80,.94),d)*l*(.26+f*.08)*E;}
if(sn>.01)for(int i=0;i<4;i++){float f=float(i),g=19.+f*13.;vec2 a=vec2(p.x+sin(p.y*.018+T*.45+f*2.)*(6.+f*3.),p.y-T*(13.+f*8.))/g,ce=floor(a);vec2 o=vec2(h1(ce+f*3.),h1(ce+4.+f))*.7+.15;c+=mix(vec3(.62,.70,.86),vec3(.95),d)*smoothstep(1.2+f*.75,.25,length(fract(a)-o)*g)*step(1.-sn*.62,h1(ce+7.+f))*.80*E*mix(1.,.20,max(smoothstep(H,H+.08,u.y),1.-smoothstep(2.,14.,max(max(V[7]-p.x,p.x-V[9]),max(V[8]-p.y,p.y-V[10])))));}
return c;}
"""
_SCENE = """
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
if(V[16]>.5)c+=bolt(p,u,H,V[17]);
vec3 hz=sky(vec2(.5,1.),al);hz=mix(hz,gy*1.15,ov*.88);float near=exp(-abs(p.x-sp.x)/R.y*1.4)*(1.-ov*.85);float ml=V[3]>.5?0.:(.5-.5*cos(V[6]))*smoothstep(-2.,-8.,al)*E*(1.-ov*.8);
vec3 fc=fogColor(al);
c=mix(c,fc*(.86+.14*su.y),V[18]*fg*fogSky(p,u,H));
for(int i=0;i<4;i++){float f=float(i),y=hill(u,f,H);float e=(u.y-y)*R.y;vec3 g=mix(hz*mix(.50,.30,f*.33),vec3(.010,.014,.026),.24+f*.21);g+=hz*exp(-e/(9.+f*7.))*(V[3]>.5?.10+near*.24:.13+near*.20);g*=1.-.45*ml;g+=vec3(.13,.18,.32)*ml*(.16+.84*near)*(.35+.65*fbm(vec2(p.x*.03+p.y*.02,p.y*.05)+f*5.))*exp(-e/(R.y*.045))*(1.-f*.20);
if(sn>.01){vec3 sc=mix(vec3(.25,.31,.44),vec3(.64,.75,.90),d);sc=mix(sc,vec3(.85,.55,.45),w*.35);float rel=fbm(vec2(p.x*.016+p.y*.03,p.y*.05)+f*3.);g=mix(g,sc*(.50+.30*exp(-e/(R.y*.075))+.20*(rel-.5)*exp(-e/(R.y*.12)))*(1.-f*.09),.94*min(1.,sn*1.6));}
c=mix(c,g,smoothstep(-.7,.7,e));if(V[18]*fg>.01)c=mix(c,fc*(1.-f*.07),fg*fogHill(p,u,f,e));}
if(V[18]>.5)c+=fall(p,u,H);
c*=dim(u,H);
return c;}
"""

# A mozgó rétegek. Az eső, a hó és a villám fénye hozzáadódik a képhez (alfa 0), a köd takar.
_FALL_LAYER = "vec4 scene(vec2 p,vec2 u){return vec4(fall(p,u,V[4])*dim(u,V[4]),0.);}"
_BOLT_LAYER = """
vec4 scene(vec2 p,vec2 u){float H=V[4];vec3 c=bolt(p,u,H,1.);
for(int i=0;i<4;i++)c*=1.-smoothstep(-.7,.7,(u.y-hill(u,float(i),H))*R.y);return vec4(c,0.);}
"""
_FOG_LAYER = """
vec4 scene(vec2 p,vec2 u){float H=V[4];vec3 fc=fogColor(V[0]);float a=V[15]*fogSky(p,u,H);vec4 c=vec4(fc*(.86+.14*u.y/H),1.)*a;
for(int i=0;i<4;i++){float f=float(i),e=(u.y-hill(u,f,H))*R.y;a=V[15]*fogHill(p,u,f,e);
c=mix(c,vec4(fc*(1.-f*.07),1.)*a,smoothstep(-.7,.7,e));}return vec4(c.rgb*dim(u,H),c.a);}
"""


def flash(t):
    """(a villám többletfénye `t` időpontban, ennyi mp múlva változik legközelebb)."""
    t %= FLASH_EVERY_S
    if t >= FLASH_S:
        return 0.0, FLASH_EVERY_S - t
    first = math.exp(-t * 7) if t < 0.5 else 0.0
    second = 0.8 * math.exp(-(t - 0.62) * 4) if t > 0.62 else 0.0
    return max(0.0, max(first, second) - LOW_FLASH), 0.0


def layers(values, fps=FALL_FPS):
    """A kép fölött mozgó rétegek ehhez az időjáráshoz; üres, ha semmi nem mozog. `fps`: az eső, a hó és a villám."""
    out = []
    if values[15] > 0.01:
        out.append(Layer(FOG, fps=FOG_FPS, scale=0.5))
    if values[16] > 0.5:
        out.append(Layer(BOLT, fps=fps, pulse=flash))
    if values[13] > 0.01 or values[14] > 0.01:
        out.append(Layer(FALL, fps=fps))
    return out


# ------------------------------------------------------------------ a jelenet Cairóval (GPU nélkül)
def lift(h):
    """Ennyivel van a látóhatár a szám teteje fölött, dp-ben."""
    return min(16, 0.045 * h)


def paint(cr, w, h, values, light):
    al, sx, sy, day, horizon, radius, phase = values[:7]
    cloud, rain, snow, fog, bolt, _flash = values[12:18]
    d, over = smooth(-5, 9, al), smooth(0.62, 1.0, cloud)
    x, y, r, ground = sx * w, sy * h, radius * h, horizon * h
    grad = cairo.LinearGradient(0, 0, 0, ground)
    for i in range(11):
        grad.add_color_stop_rgb(i / 10, *sky(i / 10, al))
    cr.set_source(grad)
    cr.paint()
    if day > 0.5:
        warm = 1.0 - smooth(4, 16, al)
        light *= 1.0 - over
        _glow(cr, x, y, r * 6, mix((1, 0.86, 0.60), (1, 0.42, 0.08), warm), 0.62 * light)
        disc = cairo.LinearGradient(0, y - r, 0, y + r)
        disc.add_color_stop_rgba(0, *mix((1, 0.97, 0.86), (1, 0.80, 0.30), warm), light * (0.86 + 0.10 * warm))
        disc.add_color_stop_rgba(1, *mix((1, 0.97, 0.86), (0.98, 0.36, 0.07), warm), light * (0.86 + 0.10 * warm))
        cr.set_source(disc)
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.fill()
    else:
        up = light * smooth(-2, -8, al) * (1.0 - over)
        _stars(cr, w, ground, smooth(-3, -10, al) * (1.0 - over) * (1.0 - fog), (x, y, r * 1.12), values[7:11])
        _glow(cr, x, y, r * 5, (0.34, 0.47, 0.82), up * (0.15 + 0.45 * (0.5 - 0.5 * math.cos(phase))))
        _moon(cr, x, y, r, phase, values[11], up)
    if cloud > 0.02:
        _clouds(cr, w, ground, al, cloud, rain, snow)
    if bolt > 0.5:
        _bolt(cr, w, ground)
    mist = mix(mix((0.085, 0.105, 0.150), (0.47, 0.53, 0.59), d), (0.58, 0.36, 0.27), _dusk(al) * 0.45)
    if fog > 0.01:
        cr.set_source_rgba(*mist, 0.8 * fog)
        cr.paint()
    low = mix(sky(1.0, al), _gray(al, rain, snow), over * 0.88)
    white = mix(mix((0.25, 0.31, 0.44), (0.64, 0.75, 0.90), d), (0.85, 0.55, 0.45), _dusk(al) * 0.35)
    for i in range(4):
        cr.move_to(0, h)
        for step in range(int(w / 5) + 2):
            cr.line_to(step * 5.0, hill(i, step * 5.0, h, horizon))
        cr.line_to(w + 5, h)
        cr.close_path()
        base = mix(tuple(v * (0.50 - 0.066 * i) for v in low), (0.010, 0.014, 0.026), 0.24 + i * 0.21)
        base = mix(base, tuple(v * (0.62 - 0.06 * i) for v in white), 0.94 * min(1.0, snow * 1.6))
        cr.set_source_rgb(*mix(base, mist, fog * (0.62 - 0.12 * i)))
        cr.fill()
    _fall(cr, w, h, ground, d, rain, snow, values[7:11])


def _dusk(al):
    return math.exp(-((al + 0.5) / 6.5) ** 2)


def _gray(al, rain, snow):
    """A borult ég színe."""
    c = mix((0.045, 0.058, 0.095), (0.36, 0.44, 0.53), smooth(-5, 9, al))
    return mix(tuple(v * (1 - 0.30 * rain - 0.12 * snow) for v in c), (0.44, 0.22, 0.17), _dusk(al) * 0.42 * (1 - 0.6 * rain))


def _scatter(n):
    """`n` szétszórt hely: három 0–1 közötti szám; ugyanott állnak, amíg `n` nem változik."""
    return [tuple((i + 1) * f % 1.0 for f in (0.754877, 0.569840, 0.618034)) for i in range(n)]


def _clouds(cr, w, ground, al, cloud, rain, snow):
    over, d = smooth(0.62, 1.0, cloud), smooth(-5, 9, al)
    cr.save()
    cr.rectangle(0, 0, w, ground + 0.2 * ground)
    cr.clip()
    cr.set_source_rgba(*_gray(al, rain, snow), over * 0.84)
    cr.paint()
    color = mix((0.135, 0.160, 0.235), (0.76, 0.82, 0.89), d)
    color = mix(tuple(v * (1 - 0.42 * rain - 0.20 * snow) for v in color), (1.0, 0.50, 0.27), _dusk(al) * 0.55 * (1 - 0.7 * rain))
    for a, b, c in _scatter(round(w / ground * (4 + 16 * cloud))):          # lapos, puha foltok, fent sűrűbben
        r = ground * (0.20 + 0.26 * c)
        cr.save()
        cr.translate(a * w, b * b * ground * 0.95)
        cr.scale(2.1, 1.0)
        puff = cairo.RadialGradient(0, 0, 0, 0, 0, r)
        for t, k in ((0.0, 1.0), (0.45, 0.72), (1.0, 0.0)):
            puff.add_color_stop_rgba(t, *(v * (0.80 + 0.25 * c) for v in color), k * (0.50 - 0.22 * over) * min(1.0, 0.45 + 0.7 * cloud))
        cr.set_source(puff)
        cr.arc(0, 0, r, 0, 2 * math.pi)
        cr.fill()
        cr.restore()
    cr.restore()


def _bolt(cr, w, ground):
    x = w * 0.70
    _glow(cr, x, ground * 0.4, ground * 1.2, (0.55, 0.62, 0.95), 0.40)
    cr.move_to(x, ground * 0.06)
    for i in range(1, 10):
        cr.line_to(x + ground * 0.10 * math.sin(i * 2.4), ground * (0.06 + 0.107 * i))
    cr.set_source_rgba(0.90, 0.93, 1.0, 0.85)
    cr.set_line_width(1.6)
    cr.stroke()


def _fall(cr, w, h, ground, d, rain, snow, box):
    """Eső és hó; a dombok előtt és a feliratnál halványabb."""
    for a, b, c in _scatter(round(w * h / 520 * rain)):
        x, y, n = a * w * 1.2, b * h, 12 + 14 * c
        cr.move_to(x, y)
        cr.line_to(x - 0.2 * n, y + n)
        cr.set_source_rgba(*mix((0.30, 0.38, 0.55), (0.70, 0.80, 0.94), d), 0.34 if y + n < ground else 0.13)
        cr.set_line_width(1.1)
        cr.stroke()
    for a, b, c in _scatter(round(w * h / 420 * snow)):
        x, y = a * w, b * h
        inside = box[0] - 8 < x < box[2] + 8 and box[1] - 8 < y < box[3] + 8
        cr.arc(x, y, 0.8 + 1.5 * c, 0, 2 * math.pi)
        cr.set_source_rgba(*mix((0.62, 0.70, 0.86), (0.95, 0.95, 0.95), d), 0.16 if inside or y > ground else 0.80)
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
    for a, b, c in _scatter(int(w * h / 2000)):
        x, y = a * w, b * h
        if math.hypot(x - moon[0], y - moon[1]) < moon[2] or (box[0] < x < box[2] and box[1] < y < box[3]):
            continue
        cr.arc(x, y, 0.5 + 0.5 * c, 0, 2 * math.pi)
        cr.set_source_rgba(0.78, 0.87, 1.0, strength * (0.25 + 0.55 * c) * (1 - 0.75 * b))
        cr.fill()


SCENE = Scene("clock", _COMMON + _BOLT + _FALL + _SCENE, paint, focus=lambda v: (v[1], v[4]))      # az égitest és a látóhatár
FALL = Scene("clock-fall", _COMMON + _FALL + _FALL_LAYER, overlay=True)
BOLT = Scene("clock-bolt", _COMMON + _BOLT + _BOLT_LAYER, overlay=True)
FOG = Scene("clock-fog", _COMMON + _FOG_LAYER, overlay=True)
