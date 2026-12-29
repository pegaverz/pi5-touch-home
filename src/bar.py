#!/usr/bin/env python3
"""Pi5 Touch Home – az alsó sáv: saját, kicsi folyamat, a Kezdőlaptól független (a felügyelője a bar-run.sh).

Egyetlen rajzolt elem, a gombok helye a bar_layout.py közös számításából jön. A koppintást a sáv maga ismeri fel, és a
nyitott foglalatokon adja tovább (bar_link.py): a Kezdőlapnak és a billentyűzetnek. Új folyamat csak akkor indul, ha a
Kezdőlap épp nem fut: a Vissza és a Kezdőlap gomb akkor is működik (nav.py).

Processzorral rajzol (GSK cairo): ekkora felületnél ez gyorsabb és feleannyi memória, és videokártya nélkül is elindul.
Nyugalomban percenként egyszer rajzol, különben csak változáskor. Teljes képernyős app alatt a kész képét küldi el a
Kezdőlapnak, hogy a visszacsúszó sáv a mostani időt mutassa.

Az appok ikonjait kész, méretre vágott képként kapja a Kezdőlaptól, a futásuk jelével együtt (bar_dock.py); a Kezdőlap
újraindulása alatt az utoljára kapottak maradnak kint.
"""
import ctypes
import json
import math
import os
import signal
import subprocess
import sys
import time

if __name__ == "__main__":          # a GTK betöltése előtt
    os.environ["GSK_RENDERER"] = "cairo"
    os.environ["GDK_DISABLE"] = "gl,vulkan"
    os.environ["GTK_A11Y"] = "none"
    ctypes.CDLL("libgtk4-layer-shell.so.0", mode=ctypes.RTLD_GLOBAL)

import gi  # noqa: E402

for _lib, _ver in (("Gdk", "4.0"), ("Graphene", "1.0"), ("Gtk", "4.0"), ("Gtk4LayerShell", "1.0")):
    gi.require_version(_lib, _ver)
from gi.repository import Gdk, Gio, GLib, Graphene, Gtk  # noqa: E402
from gi.repository import Gtk4LayerShell as LS  # noqa: E402

import bar_dock_anim as pth_dock_anim  # noqa: E402
import bar_layout as pth_layout  # noqa: E402
import bar_link as pth_link  # noqa: E402
import bar_status as pth_status  # noqa: E402
import bar_touch as pth_bar_touch  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import event_log as pth_event_log  # noqa: E402
import nav_mode as pth_nav_mode  # noqa: E402
import settings as pth_settings  # noqa: E402
import theme as pth_theme  # noqa: E402
import toplevels as pth_toplevels  # noqa: E402
from topbar import OPEN_MS, Tween  # noqa: E402

APP = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.expanduser("~/.config/pi5-touch-home/display.env")
PRESS_MS, RELEASE_MS, LIT_MS, FACE_MS = 70, 200, 170, 160
PRESS_FROM = 0.4             # a lenyomás ennyiről indul, így már az első képkockán látszik
SINK = 3.2                  # ennyivel (dp) keskenyebb a lenyomott buborék
HOLD_MS = 600               # a billentyűzet gombjának és egy appnak a hosszú nyomása (az osk_proxy.VARIANT_HOLD_S párja)
MARK_MS = 260               # a futó app vonalának megjelenése és nyúlása
MARK_Y, MARK_H, RUN_W, FRONT_W = 43, 3, 6, 18       # dp: a vonal helye a buborékban, vastagsága, és hossza a futó és az elöl lévő appnál
PULSE_S, PULSE = 1.1, 0.44  # az induló app ikonja ilyen ütemben és ennyivel halványodik
LATE_S = 0.025
GONE_S = (5, 30)            # ennyivel a Kezdőlap eltűnése után nézzük meg, hogy régi változat került-e vissza
ICON, NAV_ICON = 26, 26
LOGO_ICON, LOGO_SHARED = 24, 30     # a logó a saját gombjában, és az appok mellett, hogy a 36-os ikonokkal egyforma súlyú legyen
GLYPH = {"back": "nav_back", "home": "nav_home", "switcher": "nav_switcher"}
RUNS_ALONE = ("back", "home")       # ezek a Kezdőlap nélkül is működnek


def time_text(now):
    return f"{now.tm_hour}:{now.tm_min:02d}"


def ui_scale():
    """A felület mérete a display.py által írt fájlból."""
    try:
        with open(ENV_FILE, encoding="utf-8") as f:
            return next(float(ln.split("=", 1)[1]) for ln in f if ln.startswith("PTH_UI_SCALE="))
    except (OSError, ValueError, StopIteration):
        return 2 / 3


def supported():
    """A telepített Kezdőlap ismeri-e még ezt a sávot (visszaállítás után már nem)."""
    try:
        with open(os.path.join(APP, "launcher.py"), encoding="utf-8") as f:
            return os.path.exists(os.path.join(APP, "bar.py")) and "import bar_link" in f.read()
    except OSError:
        return False


def _rgba(color, alpha=1.0):
    c = Gdk.RGBA()
    c.parse(color)
    c.alpha = alpha
    return c


class Face:
    """Egy ikon, amely lágyan vált a másikra."""

    def __init__(self, name, warn=False):
        self.now, self.old, self.mix = (name, warn), None, Tween(1.0)

    def show(self, name, warn, ms):
        if (name, warn) == self.now:
            return
        self.old, self.now = self.now, (name, warn)
        self.mix.v = self.mix.b = 0.0
        self.mix.to(1.0, ms)


def app_index(name):
    """Hányadik app gombja (app0, app1…), vagy None."""
    return int(name[3:]) if name and name.startswith("app") and name[3:].isdigit() else None


class Bar(Gtk.Widget):
    """A sáv rajza és érintése. `tap(gomb)`: koppintás, `hold(gomb)`: igaz, ha a hosszú nyomás is tett valamit,
    `pull(jel, x, y)`: a lenyomott egér elindult (d), mozog (m), felengedték (u) vagy megszakadt (c); az ujjat az érintésolvasó adja."""

    def __init__(self, tap, hold, laid_out, pull=None):
        super().__init__(hexpand=True)
        self.tap, self.hold, self.laid_out, self.pull = tap, hold, laid_out, pull
        self.pulling = False                    # egérrel húzzák
        self.texts = pth_ds.Texts(self)
        self.pal, self.mode, self.ha, self.live, self.animated = pth_design.palette("dark"), "right", False, ("", False), True
        slots = range(pth_layout.BAR_APPS_MAX)
        self.press = {n: Tween(0.0) for n in (*pth_layout.NAV, "apps", "kb", "ha", "status", *(f"app{i}" for i in slots))}
        self.lit = {n: Tween(0.0) for n in self.press}
        self.there = {n: Tween(0.0) for n in ("net", "bt", "mute", "dot")}
        self.net, self.kb = Face("wifi_0"), Face("nav_keyboard")
        self.apps, self.mids, self.icons, self.pinned = [], [], [], 0   # az appok kulcsa, mozgás-ID-je, képe, hány kitűzött
        self.dock_motion = pth_dock_anim.DockMotion()
        self._last_marks = []
        self.busy, self.glow = "", Tween(0.0)   # az induló app kulcsa, és mennyire jelez
        self.nav = True                         # kint vannak-e a navigációs gombok
        self.slide, self._old = Tween(1.0), {}  # a buborékok útja, ha a gombok eltűnnek vagy megjönnek: név → (hely, átlátszóság)
        self.finger = self.down = None          # az érintés azonosítója; (gomb, x, y), amíg koppintás lehet belőle
        self.blocked = False                    # több ujj van lent: felengedésig semmi nem süt el
        self._hold_src = self._tick = 0
        self._last, self._first, self.frames = 0, False, [0, 0, 0.0]        # képkocka, késő, leghosszabb (ms)
        self._sent = None
        ctl = Gtk.EventControllerLegacy()
        ctl.connect("event", self._on_event)
        self.add_controller(ctl)

    # ---- elrendezés
    def _tweens(self):
        return (*self.press.values(), *self.lit.values(), *self.there.values(), self.net.mix, self.kb.mix,
                self.glow, self.slide)

    def _logo_px_for(self, lay):
        return pth_ds.dp(LOGO_SHARED if lay.icons else LOGO_ICON)

    def _sync_dock_motion(self, animated=True, ms_override=None):
        if self.get_width() <= 0:
            return
        lay = self.layout(settled=True)
        was_init = self.dock_motion.initialized
        self.dock_motion.sync(
            lay, self.apps, self.icons, self._logo_px_for(lay),
            mids=self.mids, animated=animated and self.animated and self.get_mapped(),
            ms_override=ms_override,
        )
        if not was_init and self._last_marks:
            self.dock_motion.set_marks(self._last_marks, animated=False)

    def _status_w(self, settled):
        there = {n: t.b if settled else t.v for n, t in self.there.items()}
        return pth_layout.status_width(self.factor(), there["net"] + there["bt"] + there["mute"], there["dot"], self._time_w())

    def _time_w(self):
        return self.texts.layout("00:00", 17, 600).get_pixel_size()[0]

    @staticmethod
    def factor():
        return pth_design.dp_factor(pth_ds.current_ui_scale())

    def layout(self, settled=False):
        """`settled`: a mozgások vége utáni helyek; ez az érintésé, és ezt kapja meg a Kezdőlap."""
        pin = min(len(self.apps), self.pinned)
        extra = max(0, len(self.apps) - pin)
        return pth_layout.compute(self.get_width(), self.get_height(), self.factor(), self.mode, self.ha, self._status_w(settled),
                                  nav=self.nav, apps=pin, extra=extra, time_w=self._time_w())

    def place(self):
        """Szól, ha a gombok végső helye más lett."""
        if self.get_width() <= 0:
            return
        got = self.layout(settled=True)
        if got != self._sent:
            self._sent = got
            self.laid_out(got)

    # ---- gombokkal vagy nélkülük
    def set_nav(self, on):
        """A navigációs gombok buboréka elhalványul vagy megjön, a többi a mostani helyéről a helyére csúszik."""
        if on == self.nav:
            return
        ms = self.ms(OPEN_MS) if self.get_width() > 0 else 0
        if ms:
            lay = self.layout()
            self._old = self._boxes(lay)
        self.nav = on
        self.slide.b = 0.0
        self.slide.end()
        self.aim(self.slide, 1.0, ms)
        if not self.slide.busy:
            self._old = {}
        self._sync_dock_motion(animated=bool(ms), ms_override=ms if ms else None)
        if self.dock_motion.busy:
            self.wake()

    def _boxes(self, lay):
        """A buborékok most: név → (hely, átlátszóság)."""
        t = self.slide.v
        if t >= 1.0 or not self._old:
            return {name: (box, 1.0) for name, box in lay.bubbles.items()}
        out = {name: (box, alpha * max(0.0, 1.0 - 1.6 * t)) for name, (box, alpha) in self._old.items() if name not in lay.bubbles}
        for name, box in lay.bubbles.items():
            if name in self._old:
                old, alpha = self._old[name]
                box, alpha = tuple(a + (b - a) * t for a, b in zip(old, box, strict=True)), alpha + (1.0 - alpha) * t
            else:
                alpha = max(0.0, 1.6 * t - 0.6)
            out[name] = box, alpha
        return out

    # ---- az appok sora
    def set_apps(self, keys, icons, pinned=None, mids=None):
        """Az appok kulcsa és képe. Ha a soruk más lett, minden ikon a saját helyéről simán a célba mozog."""
        if keys and (not icons or len(icons) < len(keys)):
            return
        pin_n = len(keys) if pinned is None else max(0, min(len(keys), int(pinned)))
        use_mids = list(mids) if (mids is not None and len(mids) >= len(keys)) else list(keys)
        same = (keys == self.apps and pin_n == getattr(self, "pinned", len(self.apps))
                and use_mids == getattr(self, "mids", list(self.apps)))
        self.apps, self.mids, self.icons, self.pinned = keys, use_mids, icons, pin_n
        if same:
            # Csak a textúra frissült (pl. betöltődött ikon): a futó mozgás érintetlen
            for i, tex in enumerate(icons[:len(use_mids)]):
                it = self.dock_motion.items.get(use_mids[i])
                if it is not None and not it.exiting:
                    it.tex = tex
            self.queue_draw()
            return
        self._sync_dock_motion(animated=True)
        if self.dock_motion.busy:
            self.wake()
        else:
            self.queue_draw()
        self.place()

    def set_marks(self, states):
        """`states`: appok szerint 0, 1 (fut) vagy 2 (elöl van)."""
        self._last_marks = list(states)
        self.dock_motion.set_marks(states, animated=self.animated and self.get_mapped())
        self.wake()

    def set_busy(self, key):
        if key:
            self.busy = key
        self.aim(self.glow, 1.0 if key else 0.0, MARK_MS)
        self.wake()

    def _pulsing(self):
        return self.glow.b > 0.0 and self.animated and self.busy in self.apps[:self.layout().icons]

    def do_measure(self, orientation, _for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 0, 0, -1, -1
        h = pth_ds.dp(pth_design.SIZE["wb_height"])
        return h, h, -1, -1

    def do_size_allocate(self, _w, _h, _baseline):
        if _w > 0 and not self.dock_motion.busy:
            self._sync_dock_motion(animated=False)
        GLib.idle_add(lambda: (self.place(), False)[1])

    # ---- mozgás
    def ms(self, n):
        return n if self.animated and self.get_mapped() else 0

    def aim(self, tween, to, ms):
        if tween.to(to, self.ms(ms)):
            self.wake()

    def _any_busy(self):
        return any(t.busy for t in self._tweens()) or self.dock_motion.busy or self._pulsing()

    def wake(self):
        self.queue_draw()
        if not self._tick and self._any_busy():
            self._last, self._first = 0, True
            self._tick = self.add_tick_callback(self._on_tick)

    def _on_tick(self, _w, clock):
        now = clock.get_frame_time() / 1e6
        if self._last and self._first:      # az ébredő képóra első lépése: addig a kép még áll
            self._first = False
        elif self._last:
            gap = now - self._last
            self.frames = [self.frames[0] + 1, self.frames[1] + (gap > LATE_S), max(self.frames[2], gap * 1000)]
        self._last = now
        for t in self._tweens():
            t.step(now)
        self.dock_motion.step(now)
        if not self.slide.busy:
            self._old = {}
        self.queue_draw()
        if self._any_busy():
            return True
        self._tick = 0
        return False

    # ---- érintés
    def _on_event(self, ctl, _event):
        event = ctl.get_current_event()         # a jelzés maga Pythonban üres eseményt ad
        kind = event.get_event_type()
        E = Gdk.EventType
        if kind in (E.TOUCH_BEGIN, E.TOUCH_UPDATE, E.TOUCH_END, E.TOUCH_CANCEL):
            who = event.get_event_sequence()
        elif kind in (E.BUTTON_PRESS, E.BUTTON_RELEASE):
            if event.get_button() != Gdk.BUTTON_PRIMARY:
                return False
            who = "mouse"
        elif kind == E.MOTION_NOTIFY and self.finger == "mouse":
            who = "mouse"
        else:
            return False
        _ok, x, y = event.get_position()
        if kind in (E.TOUCH_BEGIN, E.BUTTON_PRESS):
            self._begin(who, x, y)
        elif who == self.finger:
            if kind in (E.TOUCH_UPDATE, E.MOTION_NOTIFY):
                self._move(x, y)
            else:
                self._end(kind != E.TOUCH_CANCEL, x, y)
        return True

    def _begin(self, who, x, y):
        if self.finger is not None:         # második ujj: ebből nem lesz koppintás
            self._release()
            self._pull("c", x, y)
            return
        name = self.dock_motion.hit_test(x, self.layout(settled=True))
        self.finger, self.down = who, (name, x, y)
        if name is None:
            return
        if self.ms(PRESS_MS):
            self.press[name].v = max(self.press[name].v, PRESS_FROM)
        self.aim(self.press[name], 1.0, PRESS_MS)
        if name == "kb" or app_index(name) is not None:
            self._hold_src = GLib.timeout_add(HOLD_MS, self._held)

    def _held(self):
        self._hold_src = 0
        if self.down is not None:
            name = self.down[0]
            self._release()
            self.hold(name)
        return False

    def _move(self, x, y):
        """Húzásból nem lesz koppintás; ugyanaz a határ, mint az érintésolvasóé (bar_touch.py)."""
        self._pull("m", x, y)
        if self.down is None:
            return
        mon = self.get_display().get_monitor_at_surface(self.get_native().get_surface())
        limit = pth_bar_touch.MOVE_LIMIT * (mon.get_geometry().height if mon is not None else 720) / 720.0
        if (x - self.down[1]) ** 2 + (y - self.down[2]) ** 2 > limit ** 2:
            start = self.down[1:]
            self._release()
            if self.finger == "mouse":
                self.pulling = True
                self._pull("d", *start)
                self._pull("m", x, y)

    def _pull(self, kind, x, y):
        if self.pulling and self.pull is not None:
            self.pull(kind, x, y)
        self.pulling = self.pulling and kind in ("d", "m")

    def _release(self):
        """A gomb visszaugrik, és ez az érintés már nem tesz semmit."""
        if self.down is not None and self.down[0] is not None:
            self.aim(self.press[self.down[0]], 0.0, RELEASE_MS)
        self.down = None
        if self._hold_src:
            GLib.source_remove(self._hold_src)
            self._hold_src = 0

    def _end(self, lifted, x, y):
        down = self.down
        self._pull("u" if lifted else "c", x, y)
        self._release()
        self.finger = None
        if lifted and down is not None:
            self.tap(down[0])

    # ---- rajz
    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        snap.append_color(_rgba(self.pal["bar"]), pth_ds.rect(0, 0, w, h))
        lay = self.layout()
        if w > 0 and not self.dock_motion.initialized:
            self._sync_dock_motion(animated=False)
        for name, (box, alpha) in self._boxes(lay).items():
            if alpha <= 0.0:
                continue
            if name == "dock" or (name == "apps" and self.dock_motion.active_dock()):
                if name in lay.bubbles:         # a kettő egymásba megy át, a saját útján
                    self._dock(snap, lay.bubbles[name])
                continue
            if alpha < 1.0:                     # helyben, kissé kicsinyedve tűnik el és nő vissza
                (x, y, bw, bh), k = box, pth_ds.zoom(0.86 + 0.14 * alpha)
                snap.push_opacity(alpha)
                snap.save()
                snap.translate(Graphene.Point().init(x + bw / 2, y + bh / 2))
                snap.scale(k, k)
                snap.translate(Graphene.Point().init(-x - bw / 2, -y - bh / 2))
            if name == "nav":
                self._nav(snap, box)
            else:
                self._bubble(snap, name, box)
            if alpha < 1.0:
                snap.restore()
                snap.pop()

    def _capsule(self, snap, x, y, w, h, color, alpha=1.0):
        if w <= 0.0 or h <= 0.0 or alpha <= 0.0:
            return
        snap.push_rounded_clip(pth_ds.rounded(x, y, w, h, min(w, h) / 2.0))
        snap.append_color(_rgba(color, alpha), pth_ds.rect(x, y, w, h))
        snap.pop()

    def _pressed(self, name):
        """A gomb felülete lenyomva egy árnyalatnyit elüt."""
        return pth_theme.mix(self.pal["bubble"], self.pal["fg"], 0.10 * self.press[name].v)

    def _sink(self, snap, name, w, cx, cy):
        if self.press[name].v <= 0.0:
            return
        k = pth_ds.zoom(1.0 - SINK * self.factor() / w * self.press[name].v)
        snap.translate(Graphene.Point().init(cx, cy))
        snap.scale(k, k)
        snap.translate(Graphene.Point().init(-cx, -cy))

    def _icon(self, snap, icon, cx, cy, size, lit=0.0, alpha=1.0, color=None):
        """Az ikon a két színe között átúszva (`lit`: a kiemelésen); egész képpontra igazítva."""
        px = pth_ds.dp(size)
        box = pth_ds.rect(round(cx - px / 2), round(cy - px / 2), px, px)
        for ink, part in ((color or self.pal["fg"], 1.0 - lit), (self.pal["on_fg"], lit)):
            if part * alpha <= 0.0:
                continue
            tex = pth_ds.icon_texture(icon, ink, px)
            if tex is None:
                continue
            if part * alpha < 1.0:
                snap.push_opacity(part * alpha)
            snap.append_texture(tex, box)
            if part * alpha < 1.0:
                snap.pop()

    def _logo(self, snap, cx, cy, px, lit=0.0):
        """A Pi5 Touch Home logója: zártan fg + kiemelőszínű pont, nyitva mindkettő on_fg; egész képpontra igazítva.
        A két mérete közt (`px` ilyenkor tört) a nagyobb kép kicsinyítve."""
        still = px == int(px)
        box = pth_ds.rect(round(cx - px / 2), round(cy - px / 2), px, px) if still else pth_ds.rect(cx - px / 2, cy - px / 2, px, px)
        px = int(px) if still else pth_ds.dp(LOGO_SHARED)
        for stroke, dot, part in (
            (self.pal["fg"], self.pal["on"], 1.0 - lit),
            (self.pal["on_fg"], self.pal["on_fg"], lit),
        ):
            if part <= 0.0:
                continue
            tex = pth_ds.logo_texture(stroke, dot, px)
            if tex is None:
                continue
            if part < 1.0:
                snap.push_opacity(part)
            snap.append_texture(tex, box)
            if part < 1.0:
                snap.pop()

    def _nav(self, snap, box):
        x, y, w, h = box
        self._capsule(snap, x, y, w, h, self.pal["bubble"])
        for i, name in enumerate(pth_layout.NAV):
            cw = w / 3
            cx, press, lit = x + cw * (i + 0.5), self.press[name].v, self.lit[name].v
            snap.save()
            self._sink(snap, name, cw, cx, y + h / 2)
            if press > 0.0:
                self._capsule(snap, x + cw * i, y, cw, h, self._pressed(name))
            if lit > 0.0:
                self._capsule(snap, x + cw * i, y, cw, h, self.pal["on"], lit)
            self._icon(snap, GLYPH[name], cx, y + h / 2, NAV_ICON, lit)
            snap.restore()

    def _dock(self, snap, box):
        """A közös buborék: elöl a logó, utána az appok, és ha van kitűzetlen futó app, halvány függőleges elválasztó.
        Nyitáskor az új ikon kinő és előtűnik a helyén, záráskor összemegy és elhalványul, kitűzéskor/levételkor átcsúszik."""
        dm = self.dock_motion
        _x, y, _w, h = box
        f, px = self.factor(), pth_ds.dp(pth_layout.APP)
        x = round(dm.left.v)
        w = max(1, round(dm.right.v) - x)
        logo_w = round(dm.logo_w.v)
        logo_px = dm.logo_px.v
        snap.push_rounded_clip(pth_ds.rounded(x, y, w, h, min(w, h) / 2.0))
        snap.append_color(_rgba(self.pal["bubble"]), pth_ds.rect(x, y, w, h))
        sep_p = max(0.0, min(1.0, dm.sep_presence.v))
        if sep_p > 0.0:
            sw = max(1, round(1.2 * f))
            sh = max(1, round(22 * f * (pth_dock_anim.SEP_MIN_SCALE + (1.0 - pth_dock_anim.SEP_MIN_SCALE) * sep_p)))
            self._capsule(snap, round(dm.sep_x.v - sw / 2.0), y + (h - sh) // 2, sw, sh, self.pal["fg"], 0.20 * sep_p)
        for it in dm.paint_items():
            cx, cell = it.cx.v, it.cell_w.v
            start = cx - cell / 2.0
            name = f"app{it.index}" if it.index is not None else None
            press = self.press[name].v if name is not None and name in self.press else 0.0
            part = it.alpha
            snap.save()
            if press > 0.0:
                self._sink(snap, name, cell, cx, y + h / 2.0)
                self._capsule(snap, start, y, cell, h, self._pressed(name))
            if self.glow.v > 0.0 and it.key == self.busy:
                beat = 0.5 - 0.5 * math.cos(2 * math.pi * time.monotonic() / PULSE_S) if self.animated else 1.0
                part *= 1.0 - PULSE * self.glow.v * beat
            if part > 0.0 and it.tex is not None:
                ix, iy, iw, ih = pth_layout.icon_place(cx, box, px)
                sc = it.scale
                if sc < 0.999:
                    snap.save()
                    icx, icy = ix + iw / 2.0, iy + ih / 2.0
                    snap.translate(Graphene.Point().init(icx, icy))
                    snap.scale(sc, sc)
                    snap.translate(Graphene.Point().init(-icx, -icy))
                if part < 1.0:
                    snap.push_opacity(part)
                snap.append_texture(it.tex, pth_ds.rect(ix, iy, iw, ih))
                if part < 1.0:
                    snap.pop()
                if sc < 0.999:
                    snap.restore()
            run = max(0.0, min(1.0, it.run.v))
            if run > 0.0:
                front = max(0.0, min(1.0, it.front.v))
                mw = (RUN_W + (FRONT_W - RUN_W) * front) * f * run
                mh = max(2, round(MARK_H * f))
                if mw >= 0.5:
                    ink = pth_theme.mix(self.pal["run"], self.pal["on"], front)
                    self._capsule(snap, cx - mw / 2.0, y + round(MARK_Y * f), mw, mh, ink, min(1.0, run * 1.4))
            snap.restore()
        cx, lit = x + logo_w / 2.0, self.lit["apps"].v
        snap.save()
        self._sink(snap, "apps", logo_w, cx, y + h / 2.0)
        if self.press["apps"].v > 0.0:
            self._capsule(snap, x, y, logo_w, h, self._pressed("apps"))
        if lit > 0.0:
            self._capsule(snap, x, y, logo_w, h, self.pal["on"], lit)
        self._logo(snap, cx, y + h / 2.0, logo_px, lit)
        snap.restore()
        snap.pop()

    def _bubble(self, snap, name, box):
        x, y, w, h = box
        lit = self.lit[name].v
        snap.save()
        self._sink(snap, name, w, x + w / 2, y + h / 2)
        if lit < 1.0:
            self._capsule(snap, x, y, w, h, self._pressed(name))
        if lit > 0.0:
            self._capsule(snap, x, y, w, h, self.pal["on"], lit)
        if name == "ha":
            self._ha(snap, x, y, h, lit)
        elif name == "status":
            self._status(snap, x, y, w, h, lit)
        elif name == "kb":
            self._face(snap, self.kb, x + w / 2, y + h / 2, ICON, lit)
        elif name == "apps":
            self._logo(snap, x + w / 2, y + h / 2, pth_ds.dp(LOGO_ICON), lit)
        else:
            self._icon(snap, GLYPH[name], x + w / 2, y + h / 2, ICON, lit)
        snap.restore()

    def _face(self, snap, face, cx, cy, size, lit, alpha=1.0):
        for (icon, warn), part in ((face.old or face.now, 1.0 - face.mix.v), (face.now, face.mix.v)):
            self._icon(snap, icon, cx, cy, size, lit, part * alpha, self.pal["warn_text"] if warn else None)

    def _ink(self, color, lit):
        return _rgba(pth_theme.mix(color, self.pal["on_fg"], lit) if lit > 0.0 else color)

    def _ha(self, snap, x, y, h, lit):
        """Ugyanez a rajz van a kinövő ablakon is (home_panel.py)."""
        dp, s = pth_ds.dp, pth_design.SIZE
        self._icon(snap, "nav_ha", x + dp(s["wb_ha_pad"]) + dp(s["wb_ha_icon"]) / 2, y + h / 2, s["wb_ha_icon"], lit)
        text, warn = self.live
        room = dp(s["wb_ha_w"]) - dp(s["wb_ha_text"]) - dp(s["wb_ha_pad"])
        title, live = self.texts.layout("Otthon", 17, 700), self.texts.layout(text, 15, 500, room)
        th, lh = (lay.get_pixel_size()[1] if t else 0 for lay, t in ((title, "Otthon"), (live, text)))
        top = y + (h - th - lh) / 2.0
        self.texts.put(snap, title, x + dp(s["wb_ha_text"]), top, self._ink(self.pal["fg"], lit))
        if text:
            self.texts.put(snap, live, x + dp(s["wb_ha_text"]), top + th, self._ink(self.pal["warn_text" if warn else "wb_live"], lit))

    def _status(self, snap, x, y, w, h, lit):
        """Jobbról balra: idő, hálózat, Bluetooth, némítás, frissítés. Az idő áll, az ikonok tőle balra nyílnak."""
        f, mid = self.factor(), y + h / 2
        # A magában hívott localtime() durvább órát olvas: a perc elején még az előzőt adná, és az a következő rajzolásig kint maradna
        lay = self.texts.layout(time_text(time.localtime(time.time())), 17, 600)
        tw, th = lay.get_pixel_size()
        right = x + w - pth_layout.PAD * f
        self.texts.put(snap, lay, round(right - tw), round(mid - th / 2), self._ink(self.pal["fg"], lit))
        right -= self.texts.layout("00:00", 17, 600).get_pixel_size()[0]
        cell = (pth_layout.ICON + pth_layout.ICON_GAP) * f
        for name, face in (("net", self.net), ("bt", None), ("mute", None)):
            t = self.there[name].v
            if t > 0.0:
                cx = right - (pth_layout.ICON_GAP + pth_layout.ICON / 2) * f * t
                if face is not None:
                    self._face(snap, face, cx, mid, pth_layout.ICON, lit, t)
                else:
                    self._icon(snap, {"bt": "bluetooth", "mute": "hang_mute"}[name], cx, mid, pth_layout.ICON, lit, t)
            right -= cell * t
        t = self.there["dot"].v
        if t > 0.0:
            d = pth_layout.DOT * f * t
            cx = right - (pth_layout.ICON_GAP + pth_layout.DOT / 2) * f * t
            snap.push_rounded_clip(pth_ds.rounded(cx - d / 2, mid - d / 2, d, d, d / 2))
            snap.append_color(_rgba(pth_theme.mix(self.pal["on"], self.pal["on_fg"], lit)), pth_ds.rect(cx - d / 2, mid - d / 2, d, d))
            snap.pop()


class Dock:
    """A folyamat: az ablak, a kapcsolatok, az óra és az állapotok."""

    def __init__(self):
        self.loop, self.rc = GLib.MainLoop(), 0
        cfg = pth_settings.load()
        self.look = {"theme": pth_design.resolve_current_theme(cfg), "accent": pth_design.accent(),
                     "layout": pth_design.bar_layout_mode(cfg), "nav": not pth_nav_mode.gestures(cfg, pth_nav_mode.touch_present()), "ha": pth_settings.has_ha_token(),
                     "anim": bool(cfg["display"].get("animations", True))}
        pth_ds.init(ui_scale())
        self.bar = Bar(self.tap, self.hold, self._laid_out, self.pull)
        win = self.win = Gtk.Window(title="Alsó sáv", decorated=False)
        if not pth_ds.layer_shell_supported(LS):
            sys.exit("a kijelző nem tud réteget (wlr-layer-shell)")
        LS.init_for_window(win)
        LS.set_layer(win, LS.Layer.TOP)
        for edge in (LS.Edge.LEFT, LS.Edge.RIGHT, LS.Edge.BOTTOM):
            LS.set_anchor(win, edge, True)
        LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
        LS.set_namespace(win, "pi5-touch-home-bar")
        win.set_child(self.bar)
        self._paint()
        self._fit()
        self.covered, self._strip_src, self._wl, self._wl_watch = False, 0, None, 0
        self._timer = -1
        self._sent_status = None
        self.status = pth_status.Status(self._status_changed)
        # a kapcsolódáskor a másik oldal azonnal elküldi az állapotát
        self.home = pth_link.Link(pth_link.sock_path(), self._from_home, self._home_up, self._home_down)
        self.osk = pth_link.Link(pth_bar_touch.sock_path(), self._from_osk,
                                 lambda: self.osk_hello(), lambda: self._kb_open(False))

    def run(self):
        if not os.environ.get("PTH_TEST"):
            self.status.start()
        # a régi sáv csak most, a kész ablak előtt áll le: ne legyen se két sáv, se üres hely
        try:
            subprocess.run(["pkill", "-u", str(os.getuid()), "-x", "waybar"], check=False, timeout=3)  # noqa: S603  # fix parancslista
        except (OSError, subprocess.SubprocessError):
            pass
        self.win.present()
        with open(pth_link.pid_path(), "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
        self._start_clock()
        self._watch_windows()
        self._env = Gio.File.new_for_path(ENV_FILE).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._env.connect("changed", lambda *_: self._fit())
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, self.quit, 128 + sig)
        GLib.timeout_add(1500, self._warm)
        self.loop.run()
        try:
            os.unlink(pth_link.pid_path())
        except OSError:
            pass
        return self.rc

    def quit(self, rc=0):
        self.rc = rc
        self.loop.quit()
        return False

    # ---- kinézet
    def _fit(self):
        """A méret és a hely a képernyő alján; felbontás- és méretváltáskor újraindulás nélkül."""
        pth_ds.init(ui_scale())
        h = pth_ds.dp(pth_design.SIZE["wb_height"])
        if h != LS.get_exclusive_zone(self.win):
            LS.set_exclusive_zone(self.win, h)
            self.win.set_default_size(1, h)
        self.bar.queue_resize()
        self.bar.place()
        self.bar.queue_draw()

    def _paint(self):
        """A színek és az elrendezés; azonnal, átmenet nélkül (a Gombok/Gesztusok váltás a saját útján csúszik)."""
        look, b = self.look, self.bar
        layout_changed = (b.mode != look["layout"] or b.ha != look["ha"])
        b.pal = pth_design.palette(look["theme"], look["accent"])
        b.mode, b.ha, b.animated = look["layout"], look["ha"], look["anim"]
        b.set_nav(look["nav"])
        if not b.animated:
            b.dock_motion.snap_all()
        elif layout_changed:
            b._sync_dock_motion(animated=False)
        b.place()
        b.queue_draw()

    def _warm(self):
        """A ritkán látott ikonok képe előre: az első koppintás se várjon rájuk."""
        s = pth_design.SIZE["wb_ha_icon"]
        for names, size, colors in (
                ((*GLYPH.values(), "nav_keyboard", "nav_keyboard_hide"), ICON, ("fg", "on_fg")), (("nav_ha",), s, ("fg", "on_fg")),
                (("wifi_0", "wifi_1", "wifi_2", "wifi_3", "halozat", "bluetooth", "hang_mute"), pth_layout.ICON, ("fg", "on_fg"))):
            for name in names:
                for color in colors:
                    pth_ds.icon_texture(name, self.bar.pal[color], pth_ds.dp(size))
        for stroke, dot in ((self.bar.pal["fg"], self.bar.pal["on"]), (self.bar.pal["on_fg"], self.bar.pal["on_fg"])):
            for size in (LOGO_ICON, LOGO_SHARED):
                pth_ds.logo_texture(stroke, dot, pth_ds.dp(size))
        return False

    def _changed(self):
        self.bar.wake()
        self._strip_soon()

    # ---- óra
    def _start_clock(self):
        """Percenként egyszer, a perc elején; óraátállításkor azonnal (a kernel szól)."""
        if not hasattr(os, "timerfd_create"):
            GLib.timeout_add_seconds(60 - int(time.time()) % 60, lambda: (self._changed(), self._start_clock(), False)[2])
            return
        self._timer = os.timerfd_create(time.CLOCK_REALTIME, flags=os.TFD_NONBLOCK | os.TFD_CLOEXEC)
        self._arm_clock()
        GLib.io_add_watch(self._timer, GLib.PRIORITY_DEFAULT, GLib.IO_IN, self._minute)

    def _arm_clock(self):
        os.timerfd_settime(self._timer, flags=os.TFD_TIMER_ABSTIME | os.TFD_TIMER_CANCEL_ON_SET,
                           initial=(int(time.time()) // 60 + 1) * 60, interval=60)

    def _minute(self, fd, _cond):
        try:
            os.read(fd, 8)
        except BlockingIOError:
            return True
        except OSError:             # átállították az órát
            self._arm_clock()
        self._changed()
        return True

    # ---- ablakok
    def _watch_windows(self):
        """Az ablakok figyelése egyetlen kapcsolaton: teljes képernyős app alatt a sáv nem látszik."""
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=2.0)
        except OSError:
            cli.close_conn()
            GLib.timeout_add_seconds(5, self._watch_windows)
            return False
        self._wl = cli
        GLib.io_add_watch(cli.sock.fileno(), GLib.PRIORITY_DEFAULT_IDLE, GLib.IO_IN | GLib.IO_HUP, self._windows)
        self._see_windows()
        return False

    def _windows(self, _fd, _cond):
        try:
            self._wl.pump_nonblocking()
        except OSError:
            self._wl.finished = True
        if self._wl.finished:
            self._wl.close_conn()
            GLib.timeout_add_seconds(2, self._watch_windows)
            return False
        self._see_windows()
        return True

    def _see_windows(self):
        covered = any(w.get("fullscreen") and not w.get("minimized") for w in self._wl.snapshot())
        if covered != self.covered:
            self.covered = covered
            self._strip_soon()

    def _strip_soon(self):
        if self.covered and self.home.up and not self._strip_src:
            self._strip_src = GLib.timeout_add(OPEN_MS + 40, self._send_strip)      # a mozgások végével, egyszer

    def _send_strip(self):
        """A takart sáv mostani képe a Kezdőlapnak (a visszacsúszáshoz)."""
        self._strip_src = 0
        snap, w, h = Gtk.Snapshot(), self.bar.get_width(), self.bar.get_height()
        self.bar.do_snapshot(snap)
        node, renderer = snap.to_node(), self.win.get_renderer()
        if node is None or renderer is None or w <= 0:
            return False
        down = Gdk.TextureDownloader.new(renderer.render_texture(node, pth_ds.rect(0, 0, w, h)))
        down.set_format(Gdk.MemoryFormat.R8G8B8)
        data, stride = down.download_bytes()
        path = os.path.join(pth_link.run_dir(), "bar-strip")
        try:
            with open(path + ".new", "wb") as f:
                f.write(data.get_data())
            os.replace(path + ".new", path)
        except OSError:
            return False
        self._say(strip=[w, h, stride])
        return False

    # ---- állapotok
    def _send_status(self, force=False):
        if os.environ.get("PTH_TEST") or getattr(self, "home", None) is None or not self.home.up:
            return
        snap = self.status.snapshot()
        if force or snap != self._sent_status:
            self._sent_status = snap
            self._say(status=snap)

    def _status_changed(self):
        b, st = self.bar, self.status
        if st.net is not None:
            if b.there["net"].b > 0.0:
                b.net.show(*st.net, b.ms(FACE_MS))
            else:
                b.net = Face(*st.net)
        self._icon_there("net", st.net is not None)
        self._icon_there("bt", st.bt)
        self._send_status()
        self._changed()

    # ---- az appok sora
    def _icons(self, dock):
        """A Kezdőlap által írt képcsík ikonokra vágva; None, ha közben már másikat írt vagy hiányzik."""
        px, n = int(dock["px"]), len(dock["keys"])
        try:
            with open(pth_link.icons_path(), "rb") as f:
                sig, data = f.read(16).decode("ascii", "replace"), f.read()
        except OSError:
            return None
        if px <= 0 or n <= 0 or sig != dock["sig"] or len(data) != n * px * px * 4:
            return None
        data, stride = GLib.Bytes.new(data), n * px * 4
        return [Gdk.MemoryTexture.new(px, px, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                      GLib.Bytes.new_from_bytes(data, i * px * 4, (px - 1) * stride + px * 4), stride) for i in range(n)]

    def _app_key(self, name):
        i = app_index(name)
        return self.bar.apps[i] if i is not None and i < len(self.bar.apps) else None

    def _icon_there(self, name, on):
        b = self.bar
        b.aim(b.there[name], 1.0 if on else 0.0, OPEN_MS)
        if b.dock_motion.initialized:
            b._sync_dock_motion(animated=True, ms_override=OPEN_MS)
            if b.dock_motion.busy:
                b.wake()
        b.place()

    def _open(self, name, on):
        self.bar.aim(self.bar.lit[name], 1.0 if on else 0.0, LIT_MS)

    def _kb_open(self, on):
        self.bar.kb.show("nav_keyboard_hide" if on else "nav_keyboard", False, self.bar.ms(FACE_MS))
        self._open("kb", on)
        self._changed()

    # ---- a Kezdőlap
    def _say(self, **data):
        return self.home.send(json.dumps(data))

    def _laid_out(self, layout):
        pth_link.write_layout(layout)
        if getattr(self, "home", None) is not None:
            self._say(layout=pth_layout.pack(layout))

    def _home_up(self):
        if getattr(self, "home", None) is None:         # már az első próbánál megvolt
            GLib.idle_add(lambda: (self._home_up(), False)[1])
            return
        if self.bar.get_width() > 0:
            self._say(layout=pth_layout.pack(self.bar.layout(settled=True)))
        self._send_status(force=True)
        self._strip_soon()

    def _home_down(self):
        """A Kezdőlap leállt: a panelei nincsenek nyitva; a többi marad, ahogy volt."""
        for name in ("switcher", "status", "ha", "apps"):
            self._open(name, False)
        self.bar.set_busy("")
        for s in GONE_S:
            GLib.timeout_add_seconds(s, self._old_home)

    def _old_home(self):
        if not self.home.up and not supported():
            self.quit()             # visszaállított, régi változat: a felügyelő a hozzá való sávot indítja
        return False

    def _from_home(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return
        if "look" in msg and msg["look"] != self.look:
            self.look = {**self.look, **msg["look"]}
            if self.look.get("tz"):         # a Hely és idő lapon átállított időzóna
                os.environ["TZ"] = self.look["tz"]
            time.tzset()
            self._paint()
            GLib.timeout_add(1500, self._warm)
        if "live" in msg:
            self.bar.live = (str(msg["live"][0]), bool(msg["live"][1]))
        for name, on in (msg.get("open") or {}).items():
            self._open(name, on)
        if "dock" in msg:
            keys = [str(k) for k in msg["dock"]["keys"]][:pth_layout.BAR_APPS_MAX]
            raw_mids = msg["dock"].get("mids")
            mids = [str(m) for m in raw_mids][:len(keys)] if isinstance(raw_mids, list) else None
            if not keys:
                self.bar.set_apps([], [])
            else:
                icons = self._icons(msg["dock"])
                if icons is not None:
                    pinned = msg["dock"].get("pinned")
                    if pinned is None:
                        self.bar.set_apps(keys, icons[:len(keys)], mids=mids)
                    else:
                        self.bar.set_apps(keys, icons[:len(keys)], int(pinned), mids=mids)
        if "run" in msg:
            self.bar.set_marks(msg["run"])
        if "busy" in msg:
            self.bar.set_busy(str(msg["busy"]))
        for key, name in (("mute", "mute"), ("update", "dot")):
            if key in msg:
                self._icon_there(name, msg[key])
        if msg.get("test") and os.environ.get("PTH_TEST"):
            self._test(msg["test"])
        if msg.get("quit"):
            self.quit()
        self._changed()

    def _test(self, want):
        """A színpad állapotai (tests/bar_probe.py): a rendszer-buszról ott semmi nem jön."""
        if "net" in want:
            self.status.net, self.status.bt = want["net"] and tuple(want["net"]), bool(want.get("bt"))
            self._status_changed()
        if want.get("frames"):
            self._say(frames=self.bar.frames)
            self.bar.frames = [0, 0, 0.0]
        if want.get("open_ms"):                 # lassított nyílás, hogy képenként látszódjon
            globals()["OPEN_MS"] = want["open_ms"]
        if want.get("crash"):
            os._exit(3)

    # ---- a billentyűzet
    def osk_hello(self):
        if getattr(self, "osk", None) is None:
            GLib.idle_add(lambda: (self.osk_hello(), False)[1])
            return
        self.osk.send(pth_bar_touch.BAR_HELLO.decode().strip())

    def _from_osk(self, line):
        self._kb_open(line.strip() == "1")

    # ---- koppintás
    def tap(self, name):
        key = self._app_key(name)
        if name is not None:
            pth_event_log.log_event("bar", "click", "bar", btn={"status": "quick"}.get(name, name if key is None else "app"))
        if key is not None:
            self._say(tap="app:" + key)         # ha a Kezdőlap épp nem fut, nem történik semmi
        elif name == "kb":
            if not self.osk.send("kb"):
                self._spawn(os.path.join(APP, "osk-toggle.sh"))
        elif not self._say(tap=name) and name in RUNS_ALONE:
            self._spawn(sys.executable, os.path.join(APP, "nav.py"), name, "--source", "bar")

    def pull(self, kind, x, y):
        """Egérrel húzzák a sávról: a Kezdőlap ugyanazt teszi vele, mint az ujjal (720 egység magas képen számolva)."""
        mon = self.bar.get_display().get_monitor_at_surface(self.win.get_surface())
        h = mon.get_geometry().height if mon is not None else 720
        k = 720.0 / h
        self._say(pull=[kind, round(x * k, 2), round((h - self.bar.get_height() + y) * k, 2)])

    def hold(self, name):
        key = self._app_key(name)
        if key is None:
            self.osk.send("hold")
        else:
            self._say(hold=key)

    @staticmethod
    def _spawn(*cmd):
        try:
            pth_settings.spawn_detached(list(cmd))
        except OSError as e:
            pth_event_log.log_event("bar", "spawn_err", "bar", ok=False, err=str(e.strerror))


def main():
    if not Gtk.init_check():
        sys.exit("a kijelző nem érhető el")
    return Dock().run()


if __name__ == "__main__":
    sys.exit(main())
