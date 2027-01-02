#!/usr/bin/env python3
"""Pi5 Touch Home – sima, valódi ikonos sáv-átmenet Android teljes képernyőhöz (GPU-gyorsított).

Fix kijelzőméretű (`persist.waydroid.width/height`) Android mellett a teljes képernyőre
lépés és kilépés NEM méretezi át a Waydroid ablakot és NEM igényel teljes képernyős
pillanatképet. Az élő videó mindvégig mozdulatlanul fut:
  - belépéskor (`fs_enter`): a valódi felső fejléc (`bar_h`) és alsó dokk (`dock_h`)
    sávját háttérszálon memóriába rögzítjük, egy áttetsző, átkattintható
    `gtk4-layer-shell` (`Layer.OVERLAY`) rétegre tesszük, alatta kikapcsoljuk a fejlécet
    és bekapcsoljuk a `labwc` teljes képernyőt (átméretezés nélkül), majd 1–2 nyugodt
    képkocka után 250 ms alatt simán kicsúsztatjuk a fejlécet felfelé, a dokkot lefelé;
  - kilépéskor (`fs_exit`): amíg a `labwc` teljes képernyő még aktív (tehát az igazi
    `waybar` nem villan be korán), a gyorsítótárazott valódi sávokat 250 ms alatt
    becsúsztatjuk az élő videó fölé, majd a végén villanásmentesen kikapcsoljuk a
    teljes képernyőt és visszaadjuk a valódi fejlécet;
  - kikapcsolt animációnál (`display.animations == False`) azonnali váltás;
  - megszakításkor (Ház, Lerakás, Appváltó, új indítás) a még függő be- vagy kikapcsolás
    nem vész el, hanem azonnal lefut (`cancel`);
  - ha az app is átrendeződik (`reflow`: a gazda ⛶ teljes képernyőjén az Android sávjai is eltűnnek vagy visszajönnek),
    az app képét is rögzítjük: a fejléccel együtt csúszik, alatta rendeződik át az élő app, és csak utána tűnik át bele.
    A rögzített kép teteje mindkét irányban az app tartalmának teteje, ezért a kettő végig fedi egymást;
  - biztonsági időkorlát (`SAFETY_TIMEOUT_S`): a takarás tényleges eltűnéséig él
    (a `mark_ready()` nem törli!), így beragadt takarás nem keletkezhet.
"""
import json
import os
import queue
import subprocess
import threading
import time

import design as pth_design
import event_log as pth_event_log
import toplevels as pth_toplevels

try:
    import cairo
except Exception:  # pragma: no cover
    cairo = None

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    GLib = None
    Graphene = None
    Gtk = None
    pth_ds = None
    LS = None

MOVE_MS = int(pth_design.MOTION.get("fs_transition", 250))
if MOVE_MS > 260:
    MOVE_MS = 250
FADE_MS = int(pth_design.MOTION.get("fs_fade", 120))
SAFETY_TIMEOUT_S = 1.8
COVER_COMMIT_MS = 20
REVEAL_COMMIT_MS = 28
COVER_FRAMES = 2          # ennyi kirajzolt képkocka után biztosan takar az overlay
CALM_FRAMES = 2           # ennyi egymás utáni nyugodt képkocka kell a mozgás indításához
CALM_FRAME_MS = 22.0
SETTLE_MAX_FRAMES = 8     # ha nem nyugszik meg, akkor is elindul (~130 ms)
MAX_ASPECT_RATIO_DIFF = 1.28
GRIM_TIMEOUT_S = 0.6
REFLOW_SETTLE_MS = 20     # az app ablaka már az új képet adta, a képernyőre a következő képkockán kerül
EDGE_CALM = 1             # ennyi színváltásnál (két hasáb) több az alsó sorban: csík vagy tömb lenne, egy színnel folytatjuk


def ease_out_cubic_bezier(t, x1=0.22, y1=1.0, x2=0.36, y2=1.0):
    """Kiértékeli a CSS cubic-bezier(x1, y1, x2, y2) görbét (alap: design.EASING['out'])."""
    u = max(0.0, min(1.0, float(t)))
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0

    def bx(s):
        inv = 1.0 - s
        return 3.0 * inv * inv * s * x1 + 3.0 * inv * s * s * x2 + s * s * s

    def by(s):
        inv = 1.0 - s
        return 3.0 * inv * inv * s * y1 + 3.0 * inv * s * s * y2 + s * s * s

    lo, hi = 0.0, 1.0
    for _ in range(18):
        mid = (lo + hi) * 0.5
        if bx(mid) < u:
            lo = mid
        else:
            hi = mid
    return by((lo + hi) * 0.5)


def lerp(a, b, t):
    return float(a) + (float(b) - float(a)) * float(t)


def interpolate_rect(src, dst, progress):
    """Két (x, y, w, h) téglalap lineáris interpolációja."""
    p = max(0.0, min(1.0, float(progress)))
    return (
        lerp(src[0], dst[0], p),
        lerp(src[1], dst[1], p),
        lerp(src[2], dst[2], p),
        lerp(src[3], dst[3], p),
    )


def aspect_compatible(src_w, src_h, dst_w, dst_h, max_ratio=MAX_ASPECT_RATIO_DIFF):
    """Igaz, ha a forrás és a cél képaránya elég közel van egymáshoz."""
    if src_w <= 0 or src_h <= 0 or dst_w <= 0 or dst_h <= 0:
        return False
    a1 = float(src_w) / float(src_h)
    a2 = float(dst_w) / float(dst_h)
    return max(a1 / a2, a2 / a1) <= float(max_ratio)


def fit_cover_rect(tex_w, tex_h, box_x, box_y, box_w, box_h):
    if tex_w <= 0 or tex_h <= 0 or box_w <= 0 or box_h <= 0:
        return (box_x, box_y, max(0.0, box_w), max(0.0, box_h))
    scale = max(float(box_w) / float(tex_w), float(box_h) / float(tex_h))
    dw = float(tex_w) * scale
    dh = float(tex_h) * scale
    return (
        float(box_x) + (float(box_w) - dw) * 0.5,
        float(box_y) + (float(box_h) - dh) * 0.5,
        dw,
        dh,
    )


def fit_contain_rect(tex_w, tex_h, box_x, box_y, box_w, box_h):
    if tex_w <= 0 or tex_h <= 0 or box_w <= 0 or box_h <= 0:
        return (box_x, box_y, max(0.0, box_w), max(0.0, box_h))
    scale = min(float(box_w) / float(tex_w), float(box_h) / float(tex_h))
    dw = float(tex_w) * scale
    dh = float(tex_h) * scale
    return (
        float(box_x) + (float(box_w) - dw) * 0.5,
        float(box_y) + (float(box_h) - dh) * 0.5,
        dw,
        dh,
    )


def compute_bar_slide_offsets(mode, move_progress, mon_h, bar_h, dock_h):
    """Kiszámolja a felső fejléc és az alsó dokk pillanatnyi y pozícióját (px).

    - `fs_enter`: 0 → 1 alatt a fejléc 0 → -bar_h, a dokk (mon_h - dock_h) → mon_h.
    - `fs_exit`:  0 → 1 alatt a fejléc -bar_h → 0, a dokk mon_h → (mon_h - dock_h).
    """
    mh = float(max(1, mon_h))
    bh = float(max(0, bar_h))
    dh = float(max(0, dock_h))
    eased = ease_out_cubic_bezier(move_progress)
    frac = eased if mode == "fs_enter" else (1.0 - eased)
    hdr_y = -bh * frac
    dock_y = (mh - dh) + dh * frac
    return {"hdr_y": hdr_y, "dock_y": dock_y, "eased": eased}


def compute_frame_state(mode, move_progress, fade_progress, mon_w, mon_h,
                        bar_h, dock_h, tex_w=0, tex_h=0):
    """Visszafelé kompatibilis képkocka-állapot számítás (GTK nélkül egységtesztelhető)."""
    mw = float(max(1, mon_w))
    mh = float(max(1, mon_h))
    bh = float(max(0, bar_h))
    dh = float(max(0, dock_h))
    normal_rect = (0.0, bh, mw, max(1.0, mh - bh - dh))
    full_rect = (0.0, 0.0, mw, mh)
    entering = (mode == "fs_enter")
    src = normal_rect if entering else full_rect
    dst = full_rect if entering else normal_rect
    eased = ease_out_cubic_bezier(move_progress)
    has_tex = tex_w > 0 and tex_h > 0
    compat = has_tex and aspect_compatible(tex_w, tex_h, dst[2], dst[3])
    rect = interpolate_rect(src, dst, eased) if compat else dst
    bars_opacity = (1.0 - eased) if entering else eased
    fp = max(0.0, min(1.0, float(fade_progress)))
    fade_alpha = 1.0 - ease_out_cubic_bezier(fp)
    if compat:
        draw_rect = fit_cover_rect(tex_w, tex_h, rect[0], rect[1], rect[2], rect[3])
    elif has_tex:
        draw_rect = fit_contain_rect(tex_w, tex_h, 0.0, 0.0, mw, mh)
    else:
        draw_rect = (0.0, 0.0, mw, mh)
    offsets = compute_bar_slide_offsets(mode, move_progress, mh, bh, dh)
    return {
        "rect": rect,
        "draw_rect": draw_rect,
        "hdr_y": offsets["hdr_y"],
        "dock_y": offsets["dock_y"],
        "bars_opacity": max(0.0, min(1.0, bars_opacity)),
        "fade_alpha": max(0.0, min(1.0, fade_alpha)),
        "use_crossfade": not compat,
        "eased": eased,
    }


def parse_ppm_p6(data):
    """Gyors, tiszta Python PPM P6 értelmező → (width, height, rgb_bytes) vagy None."""
    if not data or len(data) < 12 or not data.startswith(b"P6"):
        return None
    n = len(data)
    i = 2
    tokens = []
    while len(tokens) < 3 and i < n:
        b = data[i]
        if b in (9, 10, 11, 12, 13, 32):
            i += 1
            continue
        if b == 35:  # '#' komment sor végéig
            nl = data.find(b"\n", i)
            if nl < 0:
                return None
            i = nl + 1
            continue
        j = i
        while j < n and data[j] not in (9, 10, 11, 12, 13, 32, 35):
            j += 1
        tokens.append(data[i:j])
        i = j
    if len(tokens) != 3 or i >= n:
        return None
    # Pontosan egy whitespace bájt választja el a maxval-t a bináris pixeladattól
    if data[i] not in (9, 10, 11, 12, 13, 32):
        return None
    i += 1
    try:
        w, h, maxval = int(tokens[0]), int(tokens[1]), int(tokens[2])
    except ValueError:
        return None
    if w <= 0 or h <= 0 or w > 8192 or h > 4096 or maxval != 255:
        return None
    expected = w * h * 3
    if len(data) - i < expected:
        return None
    return w, h, data[i:i + expected]


_OP_QUEUE = queue.Queue()
_OP_THREAD = None
_OP_LOCK = threading.Lock()


def _op_loop():
    while True:
        op, done = _OP_QUEUE.get()
        try:
            op()
        except Exception as e:
            pth_event_log.log_event("android", "bg_error", "fs_transition", ok=False, err=str(e))
        if done is not None:
            GLib.idle_add(done)


def run_window_op(op, done=None):
    """Ablakművelet a fő szálon kívül, szigorúan a kérés sorrendjében; utána `done` a fő szálon.

    Egyetlen szál viszi a sort, így egymás utáni be- és kikapcsolásnál mindig az utolsó nyer.
    """
    global _OP_THREAD
    if GLib is None or os.environ.get("PTH_TEST"):
        op()
        if done is not None:
            done()
        return
    with _OP_LOCK:
        if _OP_THREAD is None:
            _OP_THREAD = threading.Thread(target=_op_loop, name="fs-window-op", daemon=True)
            _OP_THREAD.start()
    _OP_QUEUE.put((op, done))


def capture_region(x, y, w, h):
    """A képernyő egy része `grim -t ppm`-mel: (w, h, rgb) vagy None."""
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return None
    ww, hh = int(w), int(h)
    if ww <= 0 or hh <= 0:
        return None
    geom = f"{int(x)},{int(y)} {ww}x{hh}"
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            ["grim", "-t", "ppm", "-g", geom, "-"],
            capture_output=True,
            timeout=GRIM_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    return parse_ppm_p6(r.stdout)


def capture_app(app_id):
    """Az app ablakának képe, a fölötte lévő rétegek nélkül (`toplevels.toplevel_pixels`), vagy None."""
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        return pth_toplevels.toplevel_pixels(app_id)
    except (OSError, ValueError, KeyError) as e:
        pth_event_log.log_event("android", "bg_error", "fs_transition", ok=False, fn="capture_app", err=str(e))
        return None


def cut_rows(shot, mon_h, y0, y1):
    """Az ablakkép `y0`..`y1` sorai (a képernyő egységében), ugyanabban a formában, vagy None."""
    if not shot or mon_h <= 0:
        return None
    raw, w, h, stride, order = shot
    k = h / float(mon_h)
    a, b = max(0, round(y0 * k)), min(h, round(y1 * k))
    return (raw[a * stride:b * stride], w, b - a, stride, order) if b > a else None


def edge_rows(mid):
    """A rövidebb kép folytatása egyetlen sorban: az alsó sora, vagy ha az mintás (kép, szöveg), a kép uralkodó színe."""
    if not mid:
        return None
    raw, w, h, stride, order = mid

    def _row(y, step):
        return [raw[y * stride + x * 4:y * stride + x * 4 + 4] for x in range(0, w, step)]
    px = _row(h - 1, 4)
    jumps = sum(1 for a, b in zip(px, px[1:], strict=False) if max(abs(a[i] - b[i]) for i in order) > 24)
    if jumps > EDGE_CALM:
        px = [p for y in range(0, h, max(1, h // 24)) for p in _row(y, 16)]
        return max(set(px), key=px.count) * w, w, 1, w * 4, order
    return raw[(h - 1) * stride:h * stride], w, 1, stride, order


def app_texture(pic):
    """Az ablakkép-részletből GTK-textúra (csak a fő szálon)."""
    if not pic or Gdk is None or GLib is None:
        return None
    raw, w, h, stride, order = pic
    fmt = Gdk.MemoryFormat.B8G8R8X8 if order == (2, 1, 0) else Gdk.MemoryFormat.R8G8B8X8
    return Gdk.MemoryTexture.new(w, h, fmt, GLib.Bytes.new(raw), stride)


def region_texture(parsed):
    """A beolvasott képrészletből GTK-textúra (csak a fő szálon)."""
    if not parsed or Gdk is None or GLib is None:
        return None
    pw, ph, rgb = parsed
    try:
        gbytes = GLib.Bytes.new(rgb)
        return Gdk.MemoryTexture.new(pw, ph, Gdk.MemoryFormat.R8G8B8, gbytes, pw * 3)
    except Exception:
        return None


BAR_FALLBACK = "#131516"     # a sötét sáv színe (design.palette), ha a kapott szín hiányzik vagy hibás


def _hex_to_rgba(hex_color, alpha=1.0):
    s = str(hex_color or "").strip().lstrip("#")
    try:
        r, g, b = (v / 255.0 for v in bytes.fromhex(s))
    except ValueError:
        r, g, b = (v / 255.0 for v in bytes.fromhex(BAR_FALLBACK[1:]))
    if Gdk is None:
        return (r, g, b, float(alpha))
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r, g, b, float(alpha)
    return c


if Gtk is not None:
    class _BarSlideCanvas(Gtk.Widget):
        """Áttetsző vászon: csak a valódi fejléc- és dokk-csíkot csúsztatja GPU-val."""

        def __init__(self, owner):
            super().__init__()
            self._owner = owner
            self.set_hexpand(True)
            self.set_vexpand(True)
            self.set_halign(Gtk.Align.FILL)
            self.set_valign(Gtk.Align.FILL)
            self.set_can_target(False)
            self.set_can_focus(False)

        def do_snapshot(self, snapshot):
            try:
                st = self._owner._current_bar_state(self.get_width(), self.get_height())
                if st is None:
                    return
                mw = float(st["mon_w"])
                bh = float(st["bar_h"])
                dh = float(st["dock_h"])
                hdr_y = float(st["hdr_y"])
                dock_y = float(st["dock_y"])
                hdr_tex = st["hdr_tex"]
                dock_tex = st["dock_tex"]
                bar_hex = st["bar_hex"]
                hdr_hex = st["hdr_hex"]

                mid = st["mid_tex"]
                if mid is not None and st["mid_alpha"] > 0.0:
                    top, mh = hdr_y + bh, float(st["mid_h"])
                    snapshot.push_opacity(st["mid_alpha"])
                    snapshot.append_texture(mid, Graphene.Rect().init(0.0, top, mw, mh))
                    # Az app képe a növekvő képernyőnél rövidebb: az alsó sora folytatódik, amíg az élő app át nem veszi
                    left = float(st["mon_h"]) - top - mh
                    if left > 0.0 and st["mid_edge"] is not None:
                        snapshot.append_texture(st["mid_edge"], Graphene.Rect().init(0.0, top + mh, mw, left))
                    snapshot.pop()

                if bh > 0.0:
                    hr = Graphene.Rect().init(0.0, hdr_y, mw, bh)
                    if hdr_tex is not None:
                        snapshot.append_texture(hdr_tex, hr)
                    else:
                        snapshot.append_color(_hex_to_rgba(hdr_hex, 1.0), hr)
                if dh > 0.0:
                    dr = Graphene.Rect().init(0.0, dock_y, mw, dh)
                    if dock_tex is not None:
                        snapshot.append_texture(dock_tex, dr)
                    else:
                        snapshot.append_color(_hex_to_rgba(bar_hex, 1.0), dr)
            except Exception as e:  # noqa: BLE001  # animációs hiba ne omlassza össze a felületet
                pth_event_log.log_event("android", "bg_error", "fs_transition", ok=False, err=f"{type(e).__name__}: {e}")
                if GLib is not None:
                    GLib.idle_add(self._owner.cancel)
else:
    _BarSlideCanvas = None


class FullscreenTransition:
    """Valódi ikonos, 250 ms-os sáv-csúsztató átmenet (`gtk4-layer-shell` `Layer.OVERLAY`)."""

    def __init__(self, launcher):
        self.app = launcher
        self.win = None
        self.canvas = None
        self._layer_mode = False
        self.gen = 0
        # 'idle' | 'preparing' | 'covering' | 'settling' | 'moving' | 'finishing' | 'waiting' | 'fading'
        self.state = "idle"
        self.mode = "fs_enter"
        self.animations = True
        self._mon_w = 1280
        self._mon_h = 720
        self._bar_h = 44
        self._dock_h = 56
        self._hdr_tex = None
        self._dock_tex = None
        self._cache_key = None
        self._cache_app_key = ""
        self._cached_hdr_tex = None
        self._cached_dock_tex = None
        self._bar_hex = pth_design.palette("dark")["bar"] if pth_design is not None else BAR_FALLBACK
        self._move_start_us = 0
        self._last_tick_us = 0
        self._frame_intervals_ms = []
        self.last_transition_stats = None
        self._on_commit = None
        self._on_reveal = None
        self._window_op = None
        self._on_idle = None
        self._reflow = None         # az app átrendezése; amíg nem futott le, itt vár
        self._reflowing = False     # a rögzített kép még takar: az app nem kész
        self._has_reflow = False
        self._mid_tex = self._mid_edge = None
        self._shot, self._shot_top = None, 0
        self._mid_h = 0.0
        self._fade_start_us = 0
        self._begin_us = 0
        self._committed = False
        self._app_key = ""
        self._frames_seen = 0
        self._calm_frames = 0
        self._op_done = False
        self._tick_id = 0
        self._timeout_tid = 0
        self._commit_tid = 0
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or pth_design is None or _BarSlideCanvas is None:
            return
        if not pth_ds.layer_shell_supported(LS):
            return
        theme = self.app.current_ds_theme() if hasattr(self.app, "current_ds_theme") else "dark"
        self.win = Gtk.Window(
            application=self.app,
            title="TeljesKepernyoAtmenet",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-fs-bars-win"],
        )
        self.win.set_can_focus(False)
        self.win.set_hide_on_close(True)
        try:
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_exclusive_zone(self.win, -1)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
            LS.set_namespace(self.win, "pi5-touch-home-fs-transition")
            self._layer_mode = True
        except Exception:
            self._layer_mode = False
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
            return
        self.canvas = _BarSlideCanvas(self)
        self.win.set_child(self.canvas)
        self.win.connect("map", self._apply_input_passthrough)
        # Teljesen áttetsző háttér (a középső videó végig tisztán látszik)
        try:
            prov = Gtk.CssProvider()
            prov.load_from_data(b".ds-fs-bars-win, .ds-fs-bars-win > * { background: transparent; }")
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),
                prov,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 3,
            )
        except Exception:
            pass
        self.win.set_visible(False)

    def _apply_input_passthrough(self, *_):
        if self.win is None or cairo is None:
            return
        try:
            surf = self.win.get_surface()
            if surf is not None and hasattr(surf, "set_input_region"):
                surf.set_input_region(cairo.Region())
        except Exception:
            pass

    def _clear_timers(self):
        if GLib is None:
            return
        for attr in ("_timeout_tid", "_commit_tid"):
            tid = getattr(self, attr, 0)
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
                setattr(self, attr, 0)
        if self._tick_id and self.canvas is not None:
            try:
                self.canvas.remove_tick_callback(self._tick_id)
            except Exception:
                pass
            self._tick_id = 0

    def _arm_safety_timeout(self, gen, timeout_s=SAFETY_TIMEOUT_S):
        """A biztonsági időkorlát a takarás tényleges eltűnéséig él (A3 javítás)."""
        if GLib is None:
            return
        if self._timeout_tid:
            try:
                GLib.source_remove(self._timeout_tid)
            except Exception:
                pass
            self._timeout_tid = 0
        ms = max(400, int(round(float(timeout_s) * 1000.0)))
        self._timeout_tid = GLib.timeout_add(ms, self._on_timeout, gen)

    def _monitor_dims(self):
        try:
            win = getattr(self.app, "win", None)
            if win is not None:
                disp = win.get_display()
                if disp is not None:
                    mons = disp.get_monitors()
                    if mons is not None and mons.get_n_items() > 0:
                        g = mons.get_item(0).get_geometry()
                        return int(g.width), int(g.height)
        except Exception:
            pass
        return 1280, 720

    def _refresh_metrics(self):
        mw, mh = self._monitor_dims()
        self._mon_w, self._mon_h = mw, mh
        if pth_ds is not None and pth_design is not None:
            try:
                self._bar_h = int(pth_ds.dp(pth_design.SIZE["wm_bar"]))
                self._dock_h = int(pth_ds.dp(pth_design.SIZE["wb_height"]))
            except Exception:
                self._bar_h, self._dock_h = 44, 56
        theme = self.app.current_ds_theme() if hasattr(self.app, "current_ds_theme") else "dark"
        align = "left"
        if hasattr(self.app, "settings_dict"):
            disp = self.app.settings_dict().get("display") or {}
            self.animations = bool(disp.get("animations", True))
            align = f"{disp.get('bar_layout') or 'right'} {disp.get('nav_mode') or 'buttons'}"
        if pth_design is not None:
            pal = pth_design.palette(theme)
            self._bar_hex = pal["bar"]
        return (mw, mh, self._bar_h, self._dock_h, theme, align)

    def _run_commit(self, then=None):
        """Az átmenet saját lépése (ablak be/ki + fejléc), legfeljebb egyszer; utána `then()`.

        Belépéskor előbb a fejléc tűnik el, aztán vált az ablak; kilépéskor fordítva.
        """
        if self._committed:
            return
        self._committed = True
        gen, exiting = self.gen, self.mode == "fs_exit"
        op, cb, cb2 = self._window_op, self._on_commit, self._on_reveal
        self._window_op = self._on_commit = self._on_reveal = None

        def _main_part():
            for fn in (cb, cb2):
                if callable(fn):
                    try:
                        fn()
                    except Exception as e:
                        pth_event_log.log_event("android", "bg_error", "fs_transition", ok=False, err=str(e))

        def _done():
            if gen != self.gen:
                return False   # közben megszakították: a fejléc már nem a miénk
            if exiting:
                _main_part()
            if then is not None:
                then()
            return False

        if not exiting:
            _main_part()
        if callable(op):
            run_window_op(op, _done)
        else:
            _done()

    def is_running(self, mode, app_key=""):
        """Igaz, ha ugyanennek az ablaknak ugyanez az átmenete már folyamatban van."""
        return self.state != "idle" and self.mode == mode and self._app_key == str(app_key or "")

    def _log_frame_stats(self, mode):
        ivals = self._frame_intervals_ms
        if not ivals:
            return
        stats = {
            "ts": round(time.time(), 3),
            "mode": mode,
            "frames": len(ivals),
            "avg_ms": round(sum(ivals) / len(ivals), 2),
            "max_ms": round(max(ivals), 2),
            "gt33": sum(1 for x in ivals if x > 33.3),
            "total_ms": round((GLib.get_monotonic_time() - self._begin_us) / 1000.0) if self._begin_us else 0,
            "reflow": self._has_reflow,
        }
        self.last_transition_stats = stats
        try:
            p = os.path.join(os.path.expanduser("~"), ".cache/pi5-touch-home/fs_frames.log")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if os.path.exists(p) and os.path.getsize(p) > 64 * 1024:
                os.replace(p, p + ".1")
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(stats) + "\n")
        except OSError:
            pass

    def is_active(self):
        return self.state != "idle"

    def is_blocking_header(self):
        return self.state != "idle"

    def begin(self, mode="fs_enter", timeout_s=SAFETY_TIMEOUT_S, on_commit=None, app_key="",
              window_op=None, on_idle=None, reflow=None):
        """Megkezdi a 250 ms-os valódi ikonos sáv-csúsztatást.

        `window_op`: az ablak be-/kikapcsolása (szálbiztos, a fő szálon kívül fut),
        `on_commit`: a hozzá tartozó fejléc-lépés a fő szálon, `on_idle`: az átmenet vége,
        `reflow(shot, top0, top, other)`: az app átrendezése (szálbiztos, megvárja az új képét); közben az app rögzített
        képe takar. `app_key`: az ablak azonosítója, `shot`: az ablak rögzített képe, benne a tartalom `top0`-nál; az új helye `top`, a régi `other`.
        """
        new_mode = "fs_exit" if mode == "fs_exit" else "fs_enter"
        if self.is_running(new_mode, app_key):
            return self.gen   # ugyanez már fut: a saját lépése is meglesz
        was_active = self.state != "idle"
        if was_active and self._app_key != str(app_key or ""):
            self._settle_pending()   # másik ablak függő lépése nem veszhet el
        # Ugyanannak az ablaknak az ellentétes átmenete: a régi függő lépést az új írja felül
        self._clear_timers()
        self.gen += 1
        cur_gen = self.gen
        self.mode = new_mode
        self._app_key = str(app_key or "")
        self._on_commit = on_commit
        self._on_reveal = None
        self._window_op = window_op
        self._on_idle = on_idle
        self._reflow = reflow
        self._has_reflow = self._reflowing = reflow is not None
        if reflow is None:
            self._mid_tex = self._mid_edge = None
        self._begin_us = GLib.get_monotonic_time() if GLib is not None else 0
        self._committed = False
        self._frame_intervals_ms = []
        self._last_tick_us = 0
        key = self._refresh_metrics()

        if self.mode == "fs_exit":
            # Kilépés: a labwc fullscreen még aktív, a gyorsítótárazott valódi sávokat használjuk
            same_app = (not app_key) or (not self._cache_app_key) or (str(app_key) == self._cache_app_key)
            self._use_cached_strips(key, same_app)

        if not self.animations or not self._layer_mode or self.win is None or GLib is None:
            self.state = "covering"
            self._window_op = self._plain_op()
            self._run_commit(then=lambda: self._finish(cur_gen))
            return cur_gen

        self._move_start_us = 0
        # Biztonsági időkorlát a teljes életciklusra (A3)
        self._arm_safety_timeout(cur_gen, timeout_s)
        if self._has_reflow and not (was_active and self._mid_tex is not None):
            # Előbb a teljes kép: a sávokkal együtt az app is takarásba kerül
            self.state = "preparing"
            self._capture_app(cur_gen, key)
        elif self._has_reflow:
            # A képernyőn a saját rögzített képünk van: az folytatja, a teteje ugyanott van
            if self.mode == "fs_enter":
                self._use_cached_strips(key, True)
            self._cover(cur_gen)
        elif self.mode == "fs_exit":
            # Kilépésnél rögtön indul a csúszás a még teljes képernyős élő videó fölött
            self.state = "covering"
            self._show_overlay()
            self._start_move(cur_gen)
        elif was_active:
            # A képernyőn most a saját csúszó sávjaink vannak: nem szabad lefényképezni őket
            self._use_cached_strips(key, True)
            self._cover(cur_gen)
        else:
            # A valódi sávok még kint vannak: csak a két kis csíkot rögzítjük, háttérszálon
            self.state = "preparing"
            self._capture_strips(cur_gen, key)
        return cur_gen

    def _plain_op(self):
        """Mozgás nélküli váltás egyetlen lépése: az app soha ne látszódjon a fejléc alatt, sem Android-sávval."""
        win, reflow, exiting = self._window_op, self._reflow, self.mode == "fs_exit"
        self._reflow, self._reflowing = None, False
        ops = [f for f in ((reflow, win) if exiting else (win, reflow)) if callable(f)]
        return (lambda: [f() for f in ops]) if ops else None

    def _capture_app(self, gen, key):
        mw, mh, bh, dh = self._mon_w, self._mon_h, self._bar_h, self._dock_h
        entering, app_id = self.mode == "fs_enter", self._app_key
        got = {}

        def _grab(name, *geom):
            got[name] = capture_region(*geom)

        def _work():
            # Belépéskor a két sáv is kell, egyszerre az app képével; kilépéskor a mostani képük (`set_dock`) megvan
            others = [threading.Thread(target=_grab, args=a, daemon=True) for a in
                      ((("hdr", 0, 0, mw, bh), ("dock", 0, mh - dh, mw, dh)) if entering else ())]
            for t in others:
                t.start()
            shot = capture_app(app_id)
            # Kilépéskor az app az egész képernyő; belépéskor a két sáv közti rész
            top, bottom = (bh, mh - dh) if entering else (0, mh)
            mid = cut_rows(shot, mh, top, bottom)
            edge = edge_rows(mid) if entering else None
            for t in others:
                t.join(GRIM_TIMEOUT_S + 0.2)
            args = (gen, key, got.get("hdr"), got.get("dock"), mid, edge, bottom - top, shot, top)
            if os.environ.get("PTH_TEST"):
                self._on_app(*args)
            else:
                GLib.idle_add(self._on_app, *args)

        if os.environ.get("PTH_TEST"):
            _work()
            return
        threading.Thread(target=_work, daemon=True).start()

    def _on_app(self, gen, key, hdr_px, dock_px, mid, edge, mid_h, shot, top):
        if gen != self.gen or self.state != "preparing":
            return False
        self._mid_tex, self._mid_edge, self._mid_h = app_texture(mid), app_texture(edge), float(mid_h)
        self._shot, self._shot_top = shot, int(top)
        if self.mode == "fs_enter":
            self._keep_strips(key, region_texture(hdr_px), region_texture(dock_px))
            self._cover(gen)
        else:
            # Kilépéskor az ablak csak a végén vált, az app pedig később rendeződik át, mint ahogy a takarás megjelenik
            self.state = "covering"
            self._show_overlay()
            self._start_reflow(gen)
            self._start_move(gen)
        return False

    def _keep_strips(self, key, hdr, dock):
        """A két sáv friss képe a gyorsítótárba; ami nem sikerült, ott az azonos kinézetű régi marad."""
        if hdr is not None or dock is not None:
            self._cache_key, self._cache_app_key = key, self._app_key
            self._cached_hdr_tex, self._cached_dock_tex = hdr or self._cached_hdr_tex, dock or self._cached_dock_tex
        self._use_cached_strips(key, True)

    def _start_reflow(self, gen):
        """Az app átrendezése a takarás alatt indul; a mozgás nem vár rá, csak az áttűnés."""
        op, self._reflow = self._reflow, None
        if op is None:
            self._reflowing = False
            return

        def _settled():
            if gen == self.gen:
                self._reflowing = False
            return False

        def _done():
            if gen == self.gen:
                GLib.timeout_add(REFLOW_SETTLE_MS, _settled)
            return False
        shot, top0, bh = self._shot, self._shot_top, int(self._bar_h)
        top, other = (0, bh) if self.mode == "fs_enter" else (bh, 0)
        run_window_op(lambda: op(shot, top0, top, other), _done)

    def set_dock(self, width, height, stride, data):
        """A takart alsó sáv friss képe a sávtól (bar.py): visszacsúszáskor a mostani idő látszik rajta."""
        if (not isinstance(width, int) or not isinstance(height, int) or not isinstance(stride, int)
                or width <= 0 or height <= 0 or stride < width * 3
                or not data or len(data) < (height - 1) * stride + width * 3):
            pth_event_log.log_event("android", "bg_error", "fs_transition", ok=False,
                                    err=f"érvénytelen dokk-kép: {width}x{height} stride={stride} len={len(data) if data else 0}")
            return
        key = self._refresh_metrics()
        if key != self._cache_key:              # a fejléc képe még a régi színekkel készült
            self._cache_key, self._cached_hdr_tex = key, None
        self._cached_dock_tex = Gdk.MemoryTexture.new(width, height, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(data), stride)

    def _use_cached_strips(self, key, same_app):
        same_style = (self._cache_key == key)
        self._hdr_tex = self._cached_hdr_tex if (same_style and same_app) else None
        self._dock_tex = self._cached_dock_tex if same_style else None

    def _capture_strips(self, gen, key):
        mw, mh, bh, dh = self._mon_w, self._mon_h, self._bar_h, self._dock_h
        got = {}

        def _grab(name, *geom):
            got[name] = capture_region(*geom)

        def _work():
            other = threading.Thread(target=_grab, args=("hdr", 0, 0, mw, bh), daemon=True)
            other.start()
            _grab("dock", 0, mh - dh, mw, dh)
            other.join(GRIM_TIMEOUT_S + 0.2)
            GLib.idle_add(self._on_strips, gen, key, got.get("hdr"), got.get("dock"))

        if os.environ.get("PTH_TEST"):
            _grab("hdr", 0, 0, mw, bh)
            _grab("dock", 0, mh - dh, mw, dh)
            self._on_strips(gen, key, got["hdr"], got["dock"])
            return
        threading.Thread(target=_work, daemon=True).start()

    def _on_strips(self, gen, key, hdr_px, dock_px):
        if gen != self.gen or self.state != "preparing":
            return False
        self._keep_strips(key, region_texture(hdr_px), region_texture(dock_px))
        self._cover(gen)
        return False

    def _show_overlay(self):
        self.win.set_visible(True)
        self._apply_input_passthrough()
        if self.canvas is not None:
            self.canvas.queue_draw()

    def _cover(self, gen):
        """Az overlay elfedi a valódi sávokat; pár képkocka után alatta vált az ablak."""
        self.state = "covering"
        self._frames_seen = 0
        self._show_overlay()
        self._ensure_tick()
        # Tartalék, ha a képkocka-óra nem indulna el
        self._commit_tid = GLib.timeout_add(COVER_COMMIT_MS * 4, self._commit_and_start_enter, gen)

    def _commit_and_start_enter(self, gen):
        self._commit_tid = 0
        if gen != self.gen or self.state != "covering":
            return False
        self.state = "settling"
        self._op_done = False
        if self.mode == "fs_exit":
            # Átrendeződő app kilépése: a takarás kint van, az ablak csak a mozgás végén vált
            self._start_reflow(gen)
            self._start_move(gen)
            return False
        self._run_commit(then=lambda: self._begin_settle(gen))
        if self._has_reflow:
            self._start_reflow(gen)
        return False

    def _begin_settle(self, gen):
        """Az ablak átváltott: a mozgás csak pár nyugodt képkocka után indul."""
        if gen != self.gen or self.state != "settling":
            return
        self._op_done = True
        self._frames_seen = 0
        self._calm_frames = 0
        self._last_tick_us = 0
        self._ensure_tick()

    def _start_move(self, gen):
        if gen != self.gen or self.state not in ("covering", "settling", "moving"):
            return False
        self.state = "moving"
        now_us = GLib.get_monotonic_time()
        self._move_start_us = now_us
        self._last_tick_us = now_us
        self._ensure_tick()
        return False

    def _ensure_tick(self):
        if self._tick_id or self.canvas is None:
            return
        self._tick_id = self.canvas.add_tick_callback(self._on_tick)

    def _on_tick(self, _widget, _frame_clock):
        try:
            return self._on_tick_inner()
        except Exception as e:  # noqa: BLE001  # animációs hiba ne hagyjon beragadt takarást
            pth_event_log.log_event("android", "bg_error", "fs_transition", ok=False, err=f"{type(e).__name__}: {e}")
            self._tick_id = 0
            self.cancel()
            return False

    def _on_tick_inner(self):
        if self.state == "covering":
            self._frames_seen += 1
            self.canvas.queue_draw()
            if self._frames_seen > COVER_FRAMES:
                if self._commit_tid:
                    GLib.source_remove(self._commit_tid)
                self._commit_and_start_enter(self.gen)
            return True
        if self.state == "settling":
            if not self._op_done:
                return True
            now_us = GLib.get_monotonic_time()
            if self._last_tick_us:
                self._frames_seen += 1
                calm = (now_us - self._last_tick_us) / 1000.0 <= CALM_FRAME_MS
                self._calm_frames = self._calm_frames + 1 if calm else 0
            self._last_tick_us = now_us
            self.canvas.queue_draw()
            if self._calm_frames >= CALM_FRAMES or self._frames_seen >= SETTLE_MAX_FRAMES:
                self._start_move(self.gen)
            return True
        if self.state == "waiting":
            self.canvas.queue_draw()
            if not self._reflowing:
                self._reveal_app()
            return True
        if self.state == "fading":
            self.canvas.queue_draw()
            if (GLib.get_monotonic_time() - self._fade_start_us) / 1000.0 < FADE_MS:
                return True
            self._tick_id = 0
            self._log_frame_stats(self.mode)
            self._finish(self.gen)
            return False
        if self.state != "moving":
            self._tick_id = 0
            return False
        now_us = GLib.get_monotonic_time()
        if self._last_tick_us:
            dt_ms = (now_us - self._last_tick_us) / 1000.0
            if 0.0 < dt_ms < 500.0:
                self._frame_intervals_ms.append(dt_ms)
        self._last_tick_us = now_us
        elapsed_ms = (now_us - self._move_start_us) / 1000.0
        if elapsed_ms >= MOVE_MS and self._has_reflow:
            self.state = "waiting"
            self.canvas.queue_draw()
            return True
        if elapsed_ms >= MOVE_MS:
            self._tick_id = 0
            self._log_frame_stats(self.mode)
            if self.mode == "fs_exit":
                # A sávok megérkeztek: most villanásmentesen kapcsoljuk ki a fullscreen-t
                self.state = "finishing"
                self._run_commit(then=lambda g=self.gen: self._after_exit_commit(g))
                if self.canvas is not None:
                    self.canvas.queue_draw()
                return False
            self._finish(self.gen)
            return False
        if self.canvas is not None:
            self.canvas.queue_draw()
        return True

    def _reveal_app(self):
        """Az élő app kész a rögzített kép alatt: az ablak is vált (kilépéskor), aztán a kép áttűnik bele."""
        self.state = "finishing"

        def _fade(gen=self.gen):
            if gen == self.gen and self.state == "finishing":
                self._fade_start_us = GLib.get_monotonic_time()
                self.state = "fading"
                self._ensure_tick()
        if self.mode == "fs_exit":
            self._run_commit(then=lambda: GLib.timeout_add(REVEAL_COMMIT_MS, lambda: (_fade(), False)[1]))
        else:
            _fade()

    def mark_ready(self, gen=None, on_reveal=None):
        """A3: a biztonsági időkorlát NEM törlődik itt – él a takarás tényleges eltűnéséig."""
        if self.state == "idle":
            return False
        if gen is not None and gen != self.gen:
            return False
        if callable(on_reveal):
            self._on_reveal = on_reveal
        if self.state == "covering" and self.mode == "fs_enter":
            if self._commit_tid and GLib is not None:
                try:
                    GLib.source_remove(self._commit_tid)
                except Exception:
                    pass
                self._commit_tid = 0
            self._commit_and_start_enter(self.gen)
        return True

    def _after_exit_commit(self, gen):
        if gen == self.gen and self.state == "finishing":
            self._commit_tid = GLib.timeout_add(REVEAL_COMMIT_MS, self._finish_timer, gen)

    def _finish_timer(self, gen):
        self._commit_tid = 0
        self._finish(gen)
        return False

    def _on_timeout(self, gen):
        """A3 biztonsági háló: ha a frame clock leállt bármely fázisban, biztosan elrejti."""
        self._timeout_tid = 0
        if gen != self.gen or self.state == "idle":
            return False
        self._run_pending_reflow()
        self._run_commit()
        self._finish(gen)
        return False

    def _reset(self):
        self._clear_timers()
        self.state = "idle"
        self._on_commit = None
        self._on_reveal = None
        self._window_op = None
        self._on_idle = None
        self._reflow = None
        self._has_reflow = self._reflowing = False
        self._mid_tex = self._mid_edge = self._shot = None
        self._hdr_tex = None
        self._dock_tex = None
        if self.win is not None:
            self.win.set_visible(False)

    def _finish(self, gen):
        if gen != self.gen:
            return
        on_idle = self._on_idle
        self._reset()
        if callable(on_idle):
            on_idle()

    def _run_pending_reflow(self):
        op, self._reflow = self._reflow, None
        if op is not None:
            run_window_op(op)

    def _settle_pending(self, drop_enter=False):
        """A még el nem végzett be-/kikapcsolás azonnali végrehajtása mozgás nélkül."""
        if self.state != "idle" and not (self.mode == "fs_enter" and drop_enter):
            self._run_pending_reflow()
        if self.state == "idle" or self._committed:
            return
        self._committed = True
        if self.mode == "fs_enter" and drop_enter:
            return
        if callable(self._window_op):
            run_window_op(self._window_op)
        elif callable(self._on_commit):
            self._on_commit()

    def cancel(self, drop_enter=False):
        """Azonnali megszakítás; a függő lépés nem vész el.

        Kilépésnél az app már kis nézetben van, ezért az ablak teljes képernyője mindig
        lekapcsol. Belépésnél az app teljes képernyős, ezért az ablak is az lesz, kivéve ha
        másik app veszi át a helyét vagy bezárul (`drop_enter`): akkor a belépés elmarad.
        """
        was = self.state != "idle"
        self._settle_pending(drop_enter=drop_enter)
        self.gen += 1
        self._reset()
        return was

    def _mid_alpha(self, now_us):
        if self.state != "fading":
            return 1.0
        return max(0.0, 1.0 - (now_us - self._fade_start_us) / 1000.0 / float(FADE_MS))

    def _current_bar_state(self, width, height):
        if self.state == "idle" or width <= 0 or height <= 0:
            return None
        self._mon_w = int(width)
        self._mon_h = int(height)
        now_us = GLib.get_monotonic_time() if GLib is not None else 0
        if self.state in ("preparing", "covering", "settling"):
            move_p = 0.0
        elif self.state == "moving":
            move_p = min(1.0, max(0.0, (now_us - self._move_start_us) / 1000.0 / float(MOVE_MS)))
        else:  # 'finishing' | 'waiting' | 'fading'
            move_p = 1.0
        off = compute_bar_slide_offsets(self.mode, move_p, height, self._bar_h, self._dock_h)
        return {
            "mon_w": width,
            "mon_h": height,
            "bar_h": self._bar_h,
            "dock_h": self._dock_h,
            "hdr_y": off["hdr_y"],
            "dock_y": off["dock_y"],
            "hdr_tex": self._hdr_tex,
            "dock_tex": self._dock_tex,
            "mid_tex": self._mid_tex,
            "mid_edge": self._mid_edge,
            "mid_h": self._mid_h,
            "mid_alpha": self._mid_alpha(now_us),
            "hdr_hex": self._bar_hex,
            "bar_hex": self._bar_hex,
        }
