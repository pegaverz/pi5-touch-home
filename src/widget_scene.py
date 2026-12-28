#!/usr/bin/env python3
"""Pi5 Touch Home – a widgetek fénnyel rajzolt képe: közös árnyalókészlet és képkészítő.

Egy jelenet (`Scene`) egy rövid árnyaló (GLSL ES 1.00) és ugyanannak az egyszerűbb, Cairóval rajzolt
változata. A képet háttérszál készíti egy rejtett, a GTK-val közös EGL-környezetben: a fő szál csak kész
textúrát kap, ezért a felület közben sem akad meg. Ha nincs videokártyás rajzolás, vagy az árnyaló hibás,
a Cairo-változat készül el, szintén a háttérszálon. Kép csak kérésre készül, tétlenül a szál alszik.

A kérések elsőbbség szerint mennek (SEEN…LAST). Egy sürgősebb kérés két rajzolási csík között a futó kép elé vág, és
amíg valami nagy mozgás tart (`quiet`), ami nem látszik, az vár.
"""
import ctypes
import math
import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable

import cairo
from PIL import Image, ImageChops, ImageFilter

VALUES = 20                    # ennyi számot kaphat egy jelenet (V[0]…V[19])
STRIP_PX = 40_000              # egy rajzolási lépés képpontjai (kb. 5 ms): közte a felület is sorra kerül
RADIUS = 30                    # a kártya sarka, dp
SEEN, MOVING, NEAR, BIG, LAST = range(5)     # elsőbbség: ami látszik; a mozgó rétegek; a szomszéd oldal; a részletablakok; a háttér

# A jelenetekben használható közös függvények. p: hely dp-ben a bal fölső saroktól, R: méret dp-ben, u = p/R,
# E: a fény erőssége 0–1, T: idő másodpercben, V: a jelenet adatai.
_COMMON = """precision highp float;uniform vec2 R;uniform float S,E,T;uniform float V[%d];uniform sampler2D M;
float h1(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
float ns(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
  return mix(mix(h1(i),h1(i+vec2(1,0)),f.x),mix(h1(i+vec2(0,1)),h1(i+vec2(1,1)),f.x),f.y);}
float fbm(vec2 p){float a=.5,s=0.;for(int i=0;i<5;i++){s+=a*ns(p);p=mat2(1.6,1.2,-1.2,1.6)*p+7.3;a*=.5;}return s;}
float sat(float x){return clamp(x,0.,1.);}
vec3 sky(vec2 u,float al){float d=smoothstep(-3.,14.,al),w=exp(-pow((al+.5)/6.5,2.));
  vec3 t=mix(vec3(.012,.018,.045),vec3(.04,.17,.38),d),b=mix(vec3(.04,.07,.16),vec3(.30,.55,.78),d);
  b=mix(b,vec3(.98,.36,.09),w*.88);t=mix(t,vec3(.17,.045,.10),w*.75);return mix(t,b,pow(sat(u.y),1.35));}
float ridge(float x,float k,float s){
  return (fbm(vec2(x*k+s*17.,s*9.))-.5)+.35*(fbm(vec2(x*k*3.+s*5.,s))-.5);}
""" % VALUES

# Minden jelenet vége: a túl fényes részek visszafogása, a szöveg árnyéka (M), a perem csillanása (F: van-e) és a
# sávosodás elleni szemcse.
_FINISH = """uniform float F;
void main(){vec2 p=gl_FragCoord.xy/S,u=p/R;vec3 c=scene(p,u);
c=c/(1.+max(max(c.r,max(c.g,c.b))-1.,0.)*.8);c*=1.-texture2D(M,u).r;
float r=%d.;vec2 a=abs(p-R*.5)-R*.5+r;float sd=length(max(a,0.))+min(max(a.x,a.y),0.)-r;
c+=F*smoothstep(-2.2,-.6,sd)*(.055+c*.75)*mix(1.,.45,u.y);
c+=(h1(gl_FragCoord.xy*.71)-.5)*.018;gl_FragColor=vec4(c,1.);}
"""
# Egy kész kép fölé kerülő réteg: a `vec4 scene(p, u)` előszorzott színe és alfája (alfa 0: csak hozzáad fényt)
_OVERLAY = """
void main(){vec2 p=gl_FragCoord.xy/S;gl_FragColor=scene(p,p/R);}
"""
_VERTEX = "attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}"


@dataclass(frozen=True)
class Scene:
    """`glsl`: a `vec3 scene(vec2 p, vec2 u)` függvény (és a segédei); `paint(cr, w, h, values, light)`:
    ugyanaz Cairóval, dp-ben, háttérszálon hívva. `overlay`: egy kép fölött mozgó réteg (widget_motion.py), a
    függvénye `vec4`; Cairo-változata nincs. `focus(values)`: a kép fő pontja (0–1, 0–1); a kártya és a részletablak
    képét ez köti össze, amikor az ablak kinő (widget_pose.py)."""
    name: str
    glsl: str
    paint: Callable | None = None
    overlay: bool = False
    focus: Callable = lambda _values: (0.5, 0.5)


@dataclass(frozen=True)
class Shade:
    """Egy szöveg árnyéka: a betűk alakja fél felbontásban (`mask`: egy bájt képpontonként), elmosva."""
    mask: bytes
    width: int
    height: int
    stride: int
    radius: float              # képpont, a teljes felbontásban
    strength: float            # 0–1


@dataclass(frozen=True)
class Job:
    scene: Scene
    width: int                 # képpont
    height: int
    k: float                   # egy dp képpontban
    values: tuple
    light: float = 1.0
    shades: tuple = ()         # Shade-ek
    time: float = 0.0          # másodperc, a mozgó jelenetekhez
    frame: bool = True         # kártya: csillan a pereme; a háttérnek nincs


# ------------------------------------------------------------------ ugyanaz a készlet Pythonban (Cairóhoz)
def sat(x):
    return max(0.0, min(1.0, x))


def smooth(a, b, x):
    t = sat((x - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def mix(a, b, t):
    return tuple(u + (v - u) * t for u, v in zip(a, b, strict=True))


def sky(v, al):
    """Az égbolt színe `v` magasságban (0 fent, 1 lent), `al` fokos napállásnál."""
    d, w = smooth(-3, 14, al), math.exp(-((al + 0.5) / 6.5) ** 2)
    top = mix(mix((0.012, 0.018, 0.045), (0.04, 0.17, 0.38), d), (0.17, 0.045, 0.10), w * 0.75)
    low = mix(mix((0.04, 0.07, 0.16), (0.30, 0.55, 0.78), d), (0.98, 0.36, 0.09), w * 0.88)
    return mix(top, low, sat(v) ** 1.35)


def _hash(x, y):
    x, y = x * 123.34 % 1.0, y * 456.21 % 1.0
    d = x * (x + 45.32) + y * (y + 45.32)
    return (x + d) * (y + d) % 1.0


def _noise(x, y):
    ix, iy = math.floor(x), math.floor(y)
    fx, fy = x - ix, y - iy
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a, b = _hash(ix, iy), _hash(ix, iy + 1)
    a += (_hash(ix + 1, iy) - a) * fx
    b += (_hash(ix + 1, iy + 1) - b) * fx
    return a + (b - a) * fy


def _fbm(x, y):
    amp, out = 0.5, 0.0
    for _ in range(4):                      # az ötödik réteg egy képpontnál kisebb
        out += amp * _noise(x, y)
        x, y, amp = 1.6 * x - 1.2 * y + 7.3, 1.2 * x + 1.6 * y + 7.3, amp / 2
    return out


def ridge(x, k, s):
    """Egy dombsor magassága az `x` helyen."""
    return (_fbm(x * k + s * 17, s * 9) - 0.5) + 0.35 * (_fbm(x * k * 3 + s * 5, s) - 0.5)


def soften(shades):
    """Az árnyékok együtt, elmosva: (szélesség, magasság, bájtok); None, ha nincs."""
    out = None
    for s in shades:
        layer = Image.frombuffer("L", (s.stride, s.height), s.mask, "raw", "L", 0, 1).crop((0, 0, s.width, s.height))
        layer = layer.filter(ImageFilter.GaussianBlur(s.radius / 4))       # fél felbontás, és a sugár fele a szórás
        layer = layer.point([round(i * s.strength) for i in range(256)])
        out = layer if out is None else ImageChops.screen(out, layer)
    return (*out.size, out.tobytes()) if out is not None else None


def _rim(cr, w, h):
    """A kártya csillanó pereme."""
    cr.set_line_width(1.6)
    rim = cairo.LinearGradient(0, 0, 0, h)
    rim.add_color_stop_rgba(0, 1, 1, 1, 0.24)
    rim.add_color_stop_rgba(1, 1, 1, 1, 0.10)
    r = min(RADIUS, w / 2, h / 2)
    cr.new_sub_path()
    for cx, cy, a in ((w - r, r, -0.5), (w - r, h - r, 0), (r, h - r, 0.5), (r, r, 1)):
        cr.arc(cx, cy, r - 0.8, a * math.pi, (a + 0.5) * math.pi)
    cr.close_path()
    cr.set_source(rim)
    cr.stroke()


def _paint(job, shade):
    """A jelenet Cairo-változata: (adat, szélesség, magasság, sorhossz)."""
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, job.width, job.height)
    cr = cairo.Context(surf)
    cr.scale(job.k, job.k)
    w, h = job.width / job.k, job.height / job.k
    job.scene.paint(cr, w, h, job.values, job.light)
    if shade is not None:
        sw, sh, data = shade
        stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, sw)
        rows = bytearray(b"".join(data[y * sw:(y + 1) * sw].ljust(stride, b"\0") for y in range(sh)))
        cr.save()
        cr.scale(w / sw, h / sh)
        cr.set_source_rgb(0, 0, 0)
        cr.mask_surface(cairo.ImageSurface.create_for_data(rows, cairo.FORMAT_A8, sw, sh, stride), 0, 0)
        cr.restore()
    if job.frame:
        _rim(cr, w, h)
    surf.flush()
    return bytes(surf.get_data()), job.width, job.height, surf.get_stride()


# ------------------------------------------------------------------ rejtett GL-környezet
class _Gl:
    """Saját EGL-környezet a képkészítő szálon. `share`: a GTK környezete, így a textúra ott is használható."""

    def __init__(self, display, share):
        self.egl, self.gl = _libs()
        attribs = (ctypes.c_int * 3)(0x3098, 3, 0x3038)                    # OpenGL ES 3
        self.display = display
        self.ctx = self.egl.eglCreateContext(display, None, share, attribs)
        if not self.ctx or not self.egl.eglMakeCurrent(display, None, None, self.ctx):
            raise RuntimeError(f"EGL {self.egl.eglGetError():#x}")
        self.programs = {}
        gl, name = self.gl, ctypes.c_uint()
        gl.glGenBuffers(1, ctypes.byref(name))
        gl.glBindBuffer(0x8892, name)                                      # egy háromszög, ami mindent lefed
        gl.glBufferData(0x8892, ctypes.c_ssize_t(24), (ctypes.c_float * 6)(-1, -1, 3, -1, -1, 3), 0x88E4)
        gl.glEnableVertexAttribArray(0)
        gl.glVertexAttribPointer(0, 2, 0x1406, 0, 0, None)
        gl.glGenFramebuffers(1, ctypes.byref(name))
        gl.glBindFramebuffer(0x8D40, name)
        gl.glEnable(0x0C11)                                                # csíkokban rajzol (scissor)
        gl.glPixelStorei(0x0CF5, 1)                                        # az árnyék sorai kitöltés nélküliek

    def _shader(self, kind, source):
        gl, ok = self.gl, ctypes.c_int()
        shader = gl.glCreateShader(kind)
        text = ctypes.c_char_p(source.encode("ascii", "replace"))
        gl.glShaderSource(shader, 1, ctypes.byref(text), None)
        gl.glCompileShader(shader)
        gl.glGetShaderiv(shader, 0x8B81, ctypes.byref(ok))
        if not ok.value:
            log = ctypes.create_string_buffer(600)
            gl.glGetShaderInfoLog(shader, 600, None, log)
            raise RuntimeError(log.value.decode("utf-8", "replace").strip())
        return shader

    def _program(self, scene):
        if scene.name not in self.programs:
            gl, ok = self.gl, ctypes.c_int()
            prog = gl.glCreateProgram()
            for kind, source in ((0x8B31, _VERTEX), (0x8B30, _COMMON + scene.glsl + (_OVERLAY if scene.overlay else _FINISH % RADIUS))):
                shader = self._shader(kind, source)
                gl.glAttachShader(prog, shader)
                gl.glDeleteShader(shader)
            gl.glBindAttribLocation(prog, 0, b"a")
            gl.glLinkProgram(prog)
            gl.glGetProgramiv(prog, 0x8B82, ctypes.byref(ok))
            if not ok.value:
                raise RuntimeError("az árnyaló nem szerkeszthető össze")
            self.programs[scene.name] = prog, {n: gl.glGetUniformLocation(prog, n.encode()) for n in "RSETVF"}
        return self.programs[scene.name]

    def _texture(self, fmt, w, h):
        gl, tex = self.gl, ctypes.c_uint()
        gl.glGenTextures(1, ctypes.byref(tex))
        gl.glBindTexture(0x0DE1, tex)
        gl.glTexStorage2D(0x0DE1, 1, fmt, w, h)
        for key, value in ((0x2801, 0x2601), (0x2800, 0x2601), (0x2802, 0x812F), (0x2803, 0x812F)):
            gl.glTexParameteri(0x0DE1, key, value)
        return tex

    def draw(self, job, shade, between=lambda: False):
        """A kép egy új textúrán. `between()`: két csík között fut; igaz, ha közben más kép is készült."""
        gl, (prog, at) = self.gl, self._program(job.scene)
        w, h = job.width, job.height
        tex = self._texture(0x8058, w, h)                                  # RGBA8
        mw, mh, data = shade or (1, 1, b"\0")
        mask = self._texture(0x8229, mw, mh)                               # R8; ez marad bekötve a rajzoláshoz
        gl.glTexSubImage2D(0x0DE1, 0, 0, 0, mw, mh, 0x1903, 0x1401, data)
        try:
            self._fill(job, tex, mask, prog, at, between)
        except Exception:
            self.free(tex.value)
            raise
        finally:
            self.free(mask.value)
        return tex.value

    def _aim(self, job, tex, mask, prog, at):
        gl, w, h = self.gl, job.width, job.height
        gl.glBindTexture(0x0DE1, mask)
        gl.glFramebufferTexture2D(0x8D40, 0x8CE0, 0x0DE1, tex, 0)
        if gl.glCheckFramebufferStatus(0x8D40) != 0x8CD5:
            raise RuntimeError("a kép nem fér el")
        gl.glViewport(0, 0, w, h)
        gl.glUseProgram(prog)
        gl.glUniform2f(at["R"], w / job.k, h / job.k)
        gl.glUniform1f(at["S"], job.k)
        gl.glUniform1f(at["E"], job.light)
        gl.glUniform1f(at["T"], job.time)
        gl.glUniform1f(at["F"], float(job.frame))
        gl.glUniform1fv(at["V"], VALUES, (ctypes.c_float * VALUES)(*job.values))

    def _fill(self, job, tex, mask, prog, at, between):
        gl, w, h = self.gl, job.width, job.height
        self._aim(job, tex, mask, prog, at)
        rows = max(16, STRIP_PX * (4 if job.scene.overlay else 1) // w)   # egy réteg képpontja sokkal olcsóbb
        for y in range(0, h, rows):
            gl.glScissor(0, y, w, min(rows, h - y))
            gl.glDrawArrays(4, 0, 3)
            gl.glFinish()
            if y + rows < h and between():
                self._aim(job, tex, mask, prog, at)
        gl.glFramebufferTexture2D(0x8D40, 0x8CE0, 0x0DE1, 0, 0)
        error = gl.glGetError()
        if error:
            raise RuntimeError(f"GL {error:#x}")

    def free(self, tex):
        self.gl.glDeleteTextures(1, ctypes.byref(ctypes.c_uint(tex)))

    def close(self):
        self.egl.eglMakeCurrent(self.display, None, None, None)
        self.egl.eglDestroyContext(self.display, self.ctx)


def _libs():
    egl, gl, ptr = ctypes.CDLL("libEGL.so.1"), ctypes.CDLL("libGLESv2.so.2"), ctypes.c_void_p
    for name in ("eglGetCurrentDisplay", "eglGetCurrentContext", "eglCreateContext"):
        getattr(egl, name).restype = ptr
    egl.eglCreateContext.argtypes = [ptr, ptr, ptr, ctypes.POINTER(ctypes.c_int)]
    egl.eglMakeCurrent.argtypes = [ptr, ptr, ptr, ptr]
    egl.eglDestroyContext.argtypes = [ptr, ptr]
    gl.glUniform1f.argtypes = [ctypes.c_int, ctypes.c_float]
    gl.glUniform2f.argtypes = [ctypes.c_int] + [ctypes.c_float] * 2
    gl.glVertexAttribPointer.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_ubyte, ctypes.c_int, ptr]
    return egl, gl


# ------------------------------------------------------------------ képkészítő
class Stale(Exception):
    """A futó képre már nincs szükség."""


class Studio:
    """A widgetek közös képkészítője. `window`: a már megjelent ablak, ennek a rajzolójához igazodik.

    Egy kulcshoz (`key`) mindig csak a legutóbbi kérés készül el; a `done(textúra)` a fő szálon fut, hibánál
    `done(None)`. A kész textúra addig él, amíg valaki tartja. `rank`: az elsőbbség (SEEN…LAST).
    """

    def __init__(self, window, log):
        self.log = log
        self._gdk_ctx, self._share = self._share_context(window)
        self._cond = threading.Condition()
        self._jobs = {}                    # kulcs → (elsőbbség, sorszám, kérés, visszahívás)
        self._quiet = False
        self._seq = 0
        self._out = deque()
        self._dead = deque()               # felszabadítandó GL-textúrák
        self._stop = False
        self._flat = set()                 # jelenetek, amelyeknek az árnyalója hibás
        self._thread = threading.Thread(target=self._run, name="widget-studio", daemon=True)
        self._thread.start()

    def _share_context(self, window):
        """(a GTK GL-környezete, (EGL-kijelző, EGL-környezet)); (None, None), ha processzor rajzol."""
        from gi.repository import Gdk
        try:
            if type(window.get_native().get_renderer()).__name__ == "CairoRenderer":
                return None, None
            ctx = window.get_display().create_gl_context()
            ctx.realize()
            ctx.make_current()
            egl, _gl = _libs()
            share = egl.eglGetCurrentDisplay(), egl.eglGetCurrentContext()
            Gdk.GLContext.clear_current()
            return (ctx, share) if all(share) else (None, None)
        except Exception as e:  # noqa: BLE001  # bármi hiányzik: marad a Cairo
            self.log("widget_gl_off", err=str(e)[:200])
            return None, None

    @property
    def gpu(self):
        """Videokártya rajzol-e: csak így lehet mozgó réteg."""
        return self._share is not None

    # -------------------------------------------------------------- kérés (fő szál)
    def request(self, key, job, done, rank=SEEN):
        with self._cond:
            self._seq += 1
            self._jobs[key] = (rank, self._seq, job, done)
            self._cond.notify_all()

    def hurry(self, key, rank=SEEN):
        """Egy várakozó kérés előbbre kerül; igaz, ha még várakozik."""
        with self._cond:
            if key not in self._jobs:
                return False
            old, *rest = self._jobs[key]
            self._jobs[key] = (min(rank, old), *rest)
            self._cond.notify_all()
            return True

    def cancel(self, key):
        with self._cond:
            return self._jobs.pop(key, None) is not None

    def quiet(self, on):
        """Nagy mozgás alatt csak az készül, ami látszik."""
        with self._cond:
            self._quiet = on
            self._cond.notify_all()

    def busy(self):
        """Van-e olyan kérés, ami most készül vagy mehetne."""
        with self._cond:
            return self._next() is not None

    def warm(self, scenes):
        """A jelenetek árnyalóinak lefordítása előre, hogy az első használatukra se kelljen várni."""
        for scene in scenes:
            if self.gpu:
                self.request(("warm", scene.name), Job(scene, 1, 1, 1.0, (0.0,) * VALUES), lambda _texture: None, BIG)

    def wait(self, seconds):
        """Legfeljebb ennyit vár a látszó képekre, és a készeket rögtön átadja: amikor a Kezdőlap előkerül, már az
        első képkockán a friss kép legyen."""
        with self._cond:
            self._cond.wait_for(lambda: not any(j[0] == SEEN for j in self._jobs.values()), seconds)
        self._deliver()

    def stop(self, timeout=0.5):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        self._thread.join(timeout)

    # -------------------------------------------------------------- a szál
    def _run(self):
        gl = None
        if self._share is not None:
            try:
                gl = _Gl(*self._share)
            except Exception as e:  # noqa: BLE001  # nincs közös környezet: marad a Cairo
                self._share = None                  # innentől a felület sem kér mozgó réteget (lásd gpu)
                self.log("widget_gl_off", err=str(e)[:200])
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._stop or self._dead or self._next() is not None)
                if self._stop:
                    break
                dead = [self._dead.popleft() for _ in range(len(self._dead))]
                key = self._next()
            for tex in dead:
                if gl is not None:
                    gl.free(tex)
            if key is not None:
                self._one(gl, key)
        if gl is not None:
            gl.close()

    def _next(self, below=LAST + 1):
        """A következő kérés kulcsa, ha van `below`-nál sürgősebb, ami most mehet."""
        if self._quiet:
            below = min(below, MOVING + 1)
        return min((k for k, j in self._jobs.items() if j[0] < below), key=lambda k: self._jobs[k][:2], default=None)

    def _one(self, gl, key):
        """Egy kérés; a hívó szál csak a képkészítő lehet."""
        with self._cond:
            if key not in self._jobs:
                return
            rank, seq, job, done = self._jobs[key]
        try:
            made = self._make(gl, job, lambda: self._between(gl, key, seq, rank))
        except Stale:
            return
        with self._cond:
            if key in self._jobs and self._jobs[key][1] == seq:
                del self._jobs[key]
                self._out.append((done, job, made))
            elif made is not None and made[0] == "gl":
                self._dead.append(made[1])              # közben újat kértek, vagy visszavonták
            self._cond.notify_all()
        self._wake()

    def _between(self, gl, key, seq, rank):
        """Két csík között: a sürgősebb képek előbb, és nagy mozgás alatt a ráérős kép megáll."""
        ran = False
        while True:
            with self._cond:
                if self._stop or key not in self._jobs or self._jobs[key][1] != seq:
                    raise Stale
                rank = self._jobs[key][0]               # közben sürgőssé válhatott
                first = self._next(rank)
                if first is None:
                    if not self._quiet or rank <= MOVING:
                        return ran
                    self._cond.wait()
                    continue
            self._one(gl, first)
            ran = True

    def _make(self, gl, job, between):
        shade = soften(job.shades)
        if gl is not None and job.scene.name not in self._flat:
            try:
                return "gl", gl.draw(job, shade, between)
            except Stale:
                raise
            except Exception as e:  # noqa: BLE001  # hibás árnyaló vagy elfogyott memória
                self._flat.add(job.scene.name)
                self.log("widget_scene_err", scene=job.scene.name, how="gl", err=str(e)[:300])
        if job.scene.overlay:                       # mozgó réteg csak videokártyával van
            return None
        try:
            return "cpu", _paint(job, shade)
        except Exception as e:  # noqa: BLE001  # egy hibás jelenet nem állíthatja le a többit
            self.log("widget_scene_err", scene=job.scene.name, how="cairo", err=f"{type(e).__name__}: {e}"[:300])
            return None

    def _wake(self):
        from gi.repository import GLib
        GLib.idle_add(self._deliver, priority=GLib.PRIORITY_HIGH)

    # -------------------------------------------------------------- átadás (fő szál)
    def _deliver(self):
        while True:
            with self._cond:
                if not self._out:
                    return False
                done, job, made = self._out.popleft()
            done(self._texture(job, made))

    def _texture(self, job, made):
        from gi.repository import Gdk, GLib
        if made is None:
            return None
        if made[0] == "cpu":
            data, w, h, stride = made[1]
            return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.B8G8R8X8, GLib.Bytes.new(data), stride)
        tex, b = made[1], Gdk.GLTextureBuilder()
        b.set_context(self._gdk_ctx)
        b.set_id(tex)
        b.set_width(job.width)
        b.set_height(job.height)
        b.set_format(Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED)
        # A második érték nem lehet None: a PyGObject akkor nem szól a textúra megszűnésekor
        return b.build(lambda *_a: self._free(tex), True)

    def _free(self, tex):
        with self._cond:
            self._dead.append(tex)
            self._cond.notify_all()
