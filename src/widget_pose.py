#!/usr/bin/env python3
"""Pi5 Touch Home – a részletablak mozgásának geometriája, GTK nélkül.

Az ablak egy növekvő kivágás a már kész nagy képen. Minden kép csak arányosan nagyít, és a két kép közös pontja köti
össze őket (`widget_scene.Scene.focus`; az óránál az égitest helye és a látóhatár): induláskor a nagy képé pontosan a
kártyáén áll, onnan megy a végső helyére.
"""
from collections import namedtuple

from fs_transition import ease_out_cubic_bezier, lerp

OPEN_S, CLOSE_S = 0.38, 0.30
LEAST = 0.4                     # félúton visszafordulva legalább az idő ekkora része jut a maradék útra
FACE_END, FOOT_END = 0.25, 0.2  # a kártya képe és felirata eddig tűnik el
TEXT_FROM = 0.5                 # az ablak feliratai innen jelennek meg
EDGE_X, EDGE_Y = 24, 12         # ennyi marad az ablak körül legalább, dp

# rect: a kivágás; big, face, foot, text: (x, y, nagyítás) a kivágáson belül: a nagy kép, a kártya képe és felirata, az
# ablak feliratai; *_alpha: az átlátszóságuk
Pose = namedtuple("Pose", "rect big face foot text face_alpha foot_alpha text_alpha")


def ease(t):
    """Puha indulás, hosszú lassulás."""
    return ease_out_cubic_bezier(t, 0.3, 0.05, 0.2, 1.0)


def fit(w, h, width, height, k):
    """((x, y, szélesség, magasság) képpontban, egy dp képpontban) egy w × h-s felületen, középen."""
    k = min(k, (w - 2 * EDGE_X * k) / width, (h - 2 * EDGE_Y * k) / height)
    pw, ph = round(width * k), round(height * k)
    return ((w - pw) // 2, (h - ph) // 2, pw, ph), k


def cover(size, focus, w, h, x, y):
    """A legkisebb nagyítás, amellyel a kép a `focus` pontjával (x, y)-on kitölti a w × h-s kivágást."""
    (sw, sh), (fx, fy) = size, focus
    parts = ((x, fx), (w - x, sw - fx), (y, fy), (h - y, sh - fy))
    return max([w / sw, h / sh, *(need / have for need, have in parts if have > 0.5)])


def fill(size, focus, w, h):
    """Egy kép (x, y, szélesség, magasság) helye, ahol a saját arányaival kitölti a w × h-s keretet; a `focus` (0–1) pontja
    felőli részt tartja meg."""
    s = max(w / size[0], h / size[1])
    fw, fh = (w, h) if alike(size, (w, h), 0.004) else (size[0] * s, size[1] * s)
    return (w - fw) * inside(0.0, focus[0], 1.0), (h - fh) * inside(0.0, focus[1], 1.0), fw, fh


def alike(a, b, slack=0.02):
    """Ugyanolyan arányú-e két (szélesség, magasság); a kerekítés nem számít."""
    return abs(a[0] * b[1] - b[0] * a[1]) <= slack * b[0] * a[1]


def inside(low, value, high):
    return max(low, min(high, value))


def pose(e, start, place, face, big):
    """A mozgás állása `e` (0: a kártya, 1: az ablak) pillanatban. `start`, `place`: a kártya és az ablak téglalapja,
    `face`, `big`: a két kép közös pontja a saját képén; minden képpontban."""
    x, y, w, h = (lerp(a, b, e) for a, b in zip(start, place, strict=True))
    (w0, h0), (w1, h1), (ax, ay), (bx, by) = start[2:], place[2:], face, big
    fx, fy = lerp(ax, bx, e), lerp(ay, by, e)
    s = lerp(cover((w1, h1), big, w0, h0, ax, ay), 1.0, e)
    # A kártya képe vízszintesen csak annyira követi a közös pontot, amennyire a kitöltés engedi: így alig nagyít
    k = max(w / w0, h / h0, *(need / have for need, have in ((fy, ay), (h - fy, h0 - ay)) if have > 0.5))
    m, t = min(w / w0, h / h0), min(w / w1, h / h1)
    return Pose((x, y, w, h), (fx - bx * s, fy - by * s, s), (inside(w - w0 * k, fx - ax * k, 0.0), fy - ay * k, k),
                (0.0, h - h0 * m, m), ((w - w1 * t) / 2, (h - h1 * t) / 2, t),
                max(0.0, 1.0 - e / FACE_END), max(0.0, 1.0 - e / FOOT_END), max(0.0, (e - TEXT_FROM) / (1.0 - TEXT_FROM)))


def seconds(e, to):
    """Mennyi ideig tart innen a mozgás `to`-ig."""
    return (OPEN_S if to else CLOSE_S) * max(LEAST, abs(to - e))
