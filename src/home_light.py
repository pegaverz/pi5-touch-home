#!/usr/bin/env python3
"""Pi5 Touch Home – az Otthon ablak csempéinek színe és a lebegő kártyák árnyéka (home_panel.py, home_detail.py).

A bekapcsolt eszköz csempéjének színét a home_color.tone() mondja meg, a változását a `Light` viszi át, a `surface()`
rajzolja ki. A csempén belüli fény egyetlen kis fehér kép, minden méretre és színre ugyanaz; a lebegő kártyák árnyéka (`SHADOWS`) egyszer kiszámolt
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
import home_color  # noqa: E402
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


def _ray_image():
    mids = [(i + 0.5) / RAY for i in range(RAY)]
    return _texture([[ray(u, v) for u in mids] for v in mids], "#ffffff")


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
def surface(snap, color, x, y, w, h, r, light=0.0):
    """Lekerekített felület `color` színnel; `light`: a fentről ráeső fehér fény ereje (0: sima)."""
    box = rect(x, y, w, h)
    snap.push_rounded_clip(rounded(x, y, w, h, r))
    snap.append_color(color, box)
    if light > 0.0:
        tex = _shared("ray", _ray_image)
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


class Light:
    """Egy felület fénye: mennyire világít (`on`, 0–1), a színe (`rgb`) és a fentről ráeső fény ereje (`shine`). Változáskor
    `SECONDS` alatt simán ér oda; kialváskor a saját színéből sötétedik el. `tone`: a cél, a szöveg színeivel."""
    SECONDS = pth_design.MOTION["light"] / 1000
    SAME = 2.0                   # ekkora eltérés (0–255) nem látszik: nem mozog érte, csak átvált

    def __init__(self):
        self.at = self.tone = None              # (on, r, g, b, shine)
        self._from = self._to = (0.0,) * 5
        self._t0 = None

    @property
    def on(self):
        return self.at[0] if self.at is not None else 0.0

    @property
    def rgb(self):
        return self.at[1:4]

    @property
    def shine(self):
        return self.at[4]

    def aim(self, d, pal, now):
        """Új cél egy eszköz élő értékeiből; `now`: azonnal ott legyen. Igaz, ha mozogni kell."""
        if ha_text.tile_look(d) != "on":
            return self.go(None, now)
        # a most bekapcsolt lámpa valódi fénye még nem érkezett meg: addig az utolsó ismert színe látszik
        return self.go(self.tone if self.tone is not None and ha_text.unreported(d) else home_color.tone(d, pal), now)

    def go(self, tone, now):
        """`tone`: a cél színe (home_color.Tone), vagy None: kialszik."""
        if tone is not None:
            self.tone = tone
            to = (1.0, *tone.rgb, tone.shine)
        else:
            to = (0.0, *self._to[1:])
        if to != self._to or self.at is None or now:
            if self.at is not None and self.on <= 0.0:
                self.at = (0.0, *to[1:])         # a sötétből a saját színével gyullad ki
            if (self.at is None or now or (self.at[0] == to[0] and not self.moving()
                                           and home_color.distance(self.at[1:4], to[1:4]) <= self.SAME)):
                self.at = to
            self._from, self._to, self._t0 = self.at, to, None
        return self.moving()

    def moving(self):
        return self.at != self._to

    def step(self, now):
        """A következő képkocka; igaz, amíg változik."""
        if not self.moving():
            return False
        if self._t0 is None:
            self._t0 = now
        p = min(1.0, (now - self._t0) / self.SECONDS)
        k = 1.0 - (1.0 - p) ** 3
        self.at = self._to if p >= 1.0 else tuple(a + (b - a) * k for a, b in zip(self._from, self._to, strict=True))
        return p < 1.0

    # -------------------------------------------------- rajz
    def draw(self, snap, pal, x, y, w, h, r, pressed=False):
        """A csempe felülete: a sötét lap, rajta a fény; lenyomva a felirat színéből egy leheletnyi."""
        on = self.on
        if on < 1.0:
            surface(snap, rgba(pal["plate"]), x, y, w, h, r)
        if on > 0.0:
            if on < 1.0:
                snap.push_opacity(on)
            surface(snap, rgba(self.rgb), x, y, w, h, r, self.shine)
            if on < 1.0:
                snap.pop()
        if pressed:
            surface(snap, rgba(self.tone.fg if on > 0.5 else pal["fg"], 0.1), x, y, w, h, r)
