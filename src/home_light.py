#!/usr/bin/env python3
"""Pi5 Touch Home – az Otthon ablak csempéinek színe és a lebegő kártyák árnyéka (home_panel.py, home_detail.py).

A bekapcsolt eszköz csempéje a lámpa színét és erejét mutatja: a `Light` tartja számon, a `surface()` rajzolja ki. A
csempén belüli fény egyetlen kis kép, minden méretre ugyanaz; a lebegő kártyák árnyéka (`SHADOWS`) egyszer kiszámolt
kép, a sarkaiból bármekkora téglalap köré összerakható. Képkockánként így nincs elmosás, csak kész képek kerülnek egymásra.
"""
import math
from collections import OrderedDict

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib  # noqa: E402

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import ha_text  # noqa: E402
from ds import rect, rgba, rounded  # noqa: E402

RAY = 48                      # a fentről eső fény képének oldala (képpont)
TEXEL = 2.0                   # az elmosott képek egy pontja ennyi képpont: szemre ugyanaz, negyedannyi memória
MAX_IMAGES = 32
SHADOWS = {"lift": (20, 8, 20, 0.3), "window": (44, 14, 30, 0.28), "card": (36, 12, 30, 0.28)}   # elmosás, eltolás lefelé, sarok (dp), erő
_images = OrderedDict()


# ------------------------------------------------------------------ közös képek
def _shared(key, make):
    """Egy kész kép (vagy képcsoport) a közös tárból; a legrégebben használt esik ki."""
    made = _images.get(key)
    if made is None:
        made = make()
        while len(_images) >= MAX_IMAGES:
            _images.popitem(last=False)
        _images[key] = made
    _images.move_to_end(key)
    return made


def _texture(rows, color):
    """Kép az átlátszóságok soraiból (0–1), egy színnel."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    dots = [bytes(round(c * a / 255) for c in (r, g, b, 255)) for a in range(256)]
    data = b"".join([dots[round(a * 255)] for row in rows for a in row])
    w, h = len(rows[0]), len(rows)
    return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED, GLib.Bytes.new(data), w * 4)


def ray(u, v):
    """A fentről eső fény ereje a felület (u, v) pontjában (0–1): a felső széle fölül jön, lefelé elfogy."""
    return max(0.0, 1.0 - math.hypot((u - 0.5) / 1.3, (v + 0.25) / 1.2) / 0.85)


def _ray_image(color):
    mids = [(i + 0.5) / RAY for i in range(RAY)]
    return _texture([[ray(u, v) for u in mids] for v in mids], color)


def blur(d, sigma):
    """Az elmosott felület ereje a szélétől `d` távolságra (−: belül)."""
    return 0.5 * math.erfc(d / (sigma * math.sqrt(2)))


class Shadow:
    """Egy elmosott, lekerekített árnyék mérete képpontban. `out`: ennyivel nyúlik a széle elé, `inn`: innen befelé már
    egyenes a széle. A `corner` a bal felső sarka, soronként; a többi sarok és oldal ennek a tükörképe."""

    def __init__(self, kind, scale):
        px = pth_design.dp_factor(scale)
        soft, self.drop, r = (v * px for v in SHADOWS[kind][:3])
        sigma = soft / 2
        self.out, self.inn = math.ceil(1.4 * soft), math.ceil(max(r, abs(self.drop)) + 2)
        n = math.ceil((self.out + self.inn) / TEXEL)
        far = [r - ((i + 0.5) * (self.out + self.inn) / n - self.out) for i in range(n)]
        self.corner = [[blur(math.hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - r, sigma) for dx in far] for dy in far]

    def slices(self, color="#000000"):
        """A négy sarok és a négy oldal képe: [(bal, fent), …] szerinti kulccsal; 0: az oldal közepe."""
        c = self.corner
        side = [[row[-1]] for row in c]
        flip = [row[::-1] for row in c]
        return {(-1, -1): _texture(c, color), (1, -1): _texture(flip, color), (-1, 1): _texture(c[::-1], color),
                (1, 1): _texture(flip[::-1], color), (0, -1): _texture(side, color), (0, 1): _texture(side[::-1], color),
                (-1, 0): _texture([c[-1]], color), (1, 0): _texture([c[-1][::-1]], color)}

def shadow(snap, kind, x, y, w, h, share):
    """Halk árnyék egy lebegő téglalap alatt, amelynek a mérete mozgás közben változhat; `share`: mennyire emelkedett már
    fel (0–1). A közepe üres: azt a felület úgyis eltakarja."""
    alpha = SHADOWS[kind][3] * share
    if alpha <= 0.004:
        return
    s = pth_ds.current_ui_scale()
    spec, made = _shared((kind, s), lambda: (lambda one: (one, one.slices()))(Shadow(kind, s)))
    y += spec.drop
    inn = min(spec.inn, w / 2, h / 2)
    n = spec.out + inn
    spots = {-1: (-spec.out, n), 0: (inn, None), 1: (-inn, n)}
    for (i, j), tex in made.items():             # darabonként halvány: együtt minden képkockában külön réteg kellene hozzá
        dx, tw = spots[i]
        dy, th = spots[j]
        tw, th = w - 2 * inn if tw is None else tw, h - 2 * inn if th is None else th
        if tw > 0 and th > 0:
            snap.push_opacity(alpha)
            snap.append_texture(tex, rect(x + dx + (w if i > 0 else 0), y + dy + (h if j > 0 else 0), tw, th))
            snap.pop()


# ------------------------------------------------------------------ felület
def surface(snap, pal, color, x, y, w, h, r, light=1.0):
    """Lekerekített felület `color` színnel; `light`: a fentről ráeső fény ereje (0: sima)."""
    box = rect(x, y, w, h)
    snap.push_rounded_clip(rounded(x, y, w, h, r))
    snap.append_color(color, box)
    if light > 0.0:
        tex = _shared(("ray", pal["lit_top"]), lambda: _ray_image(pal["lit_top"]))
        if light < 1.0:
            snap.push_opacity(light)
        snap.append_texture(tex, box)
        if light < 1.0:
            snap.pop()
    snap.pop()


def warm(snap, pal, w, h):
    """Egy halvány csempe előre kirajzolva vágott területen is: a videokártyának ahhoz külön programja van, és az első
    nyitás vagy görgetés közben fordítva akár negyed másodpercre megállna a mozgás."""
    for clip, area in ((snap.push_clip, rect(w / 4, 0, w / 2, h)), (snap.push_rounded_clip, rounded(w / 4, 0, w / 2, h, h / 4))):
        clip(area)
        snap.push_opacity(0.5)
        for k in (0.0, 0.25):                    # két egymást fedő folt: ettől lesz külön réteg
            snap.append_color(rgba(pal["plate"]), rect(w * k, 0, w * (1 - k), h))
        snap.pop()
        snap.pop()


def lit_rgb(pal, share):
    """A bekapcsolt felület alapszíne; `share`: a lámpa fényereje (0–1)."""
    a, b = (tuple(int(pal[k][i:i + 2], 16) for i in (1, 3, 5)) for k in ("lit_low", "lit_full"))
    return tuple(p + (q - p) * share for p, q in zip(a, b, strict=True))


def level_rgb(d, pal, value):
    """A függőleges csúszka kitöltése: ugyanaz a fény, mint a csempén; színes lámpánál a saját színe."""
    share = value / 100
    own = ha_text.own_color(d)
    return lit_rgb(pal, share) if own is None else tuple(v * (0.72 + 0.28 * share) for v in own)


class Light:
    """Egy csempe fénye: `on` (0–1) mennyire világít, `share` a fényereje. Változáskor `SECONDS` alatt simán ér oda."""
    SECONDS = pth_design.MOTION["light"] / 1000

    def __init__(self):
        self.on = self.share = None
        self._from = self._to = (0.0, 1.0)
        self._t0 = None

    def aim(self, d, now):
        """Új cél a csempe élő értékeiből; `now`: azonnal ott legyen. Igaz, ha mozogni kell."""
        lit = ha_text.tile_look(d) == "on"
        to = (1.0, ha_text.light_share(d)) if lit else (0.0, self._to[1])     # kialvás közben a fényereje marad
        if self.on is None or now:
            self._from, self._to, self._t0 = to, to, None
            self.on, self.share = to
        elif to != self._to:
            if self.on <= 0.0:
                self.share = to[1]                   # a sötétből a saját fényerejével gyullad ki
            self._from, self._to, self._t0 = (self.on, self.share), to, None
        return self.moving()

    def moving(self):
        return (self.on, self.share) != self._to

    def step(self, now):
        """A következő képkocka; igaz, amíg változik."""
        if not self.moving():
            return False
        if self._t0 is None:
            self._t0 = now
        p = min(1.0, (now - self._t0) / self.SECONDS)
        k = 1.0 - (1.0 - p) ** 3
        self.on, self.share = self._to if p >= 1.0 else (a + (b - a) * k for a, b in zip(self._from, self._to, strict=True))
        return p < 1.0

    # -------------------------------------------------- rajz
    def draw(self, snap, pal, x, y, w, h, r, pressed=False):
        """A csempe felülete: a sötét lap, rajta a fény; lenyomva a felirat színéből egy leheletnyi."""
        on = self.on or 0.0
        if on < 1.0:
            surface(snap, pal, rgba(pal["plate"]), x, y, w, h, r, 0.0)
        if on > 0.0:
            if on < 1.0:
                snap.push_opacity(on)
            surface(snap, pal, rgba(lit_rgb(pal, self.share)), x, y, w, h, r)
            if on < 1.0:
                snap.pop()
        if pressed:
            surface(snap, pal, rgba(pal["lit_fg" if on > 0.5 else "fg"], 0.1), x, y, w, h, r, 0.0)
