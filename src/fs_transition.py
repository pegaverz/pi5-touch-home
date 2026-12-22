#!/usr/bin/env python3
"""Pi5 Touch Home – szép, sima teljes képernyő átmenet (Android, GPU-gyorsított).

A teljes képernyőre belépéskor (`fs_enter`) és kilépéskor (`fs_exit`) — az app saját
teljes képernyő gombjára és a kézi ⛶ gombra egyaránt — az app pillanatnyi képét
memóriába (`ext_image_copy_capture_manager_v1` + `wl_shm` memfd, fájlrendszerre írás
nélkül) elkapja, majd egy `gtk4-layer-shell` (`Layer.OVERLAY`) rétegen:
  - belépéskor a helyéről lágyan a teljes kijelzőre növeszti (280 ms, `design.EASING["out"]`),
    közben a fejléc és az alsó sáv sávtakarása elhalványul, majd áttűnik az élő videóba;
  - kilépéskor ugyanezt visszafelé végzi: a kép a fejléc és az alsó sáv közé zsugorodik,
    közben azok visszatűnnek.
  - A kép SOHA nem torzul (`scale_x == scale_y`, aránytartó illesztés). Ha az arány nagyon
    eltér (pl. álló ↔ fekvő), vagy nem készült el időben a kép, egyszerű áttűnés fut.
  - Kikapcsolt animációnál (`display.animations == False`) azonnali váltás, villanás nélkül.
  - Biztonsági időkorlát (`2,5 mp`): a takaróréteg SOHA nem maradhat kint.
"""
import os
import time

import design as pth_design
import toplevels as pth_toplevels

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
    GObject = None
    Graphene = None
    Gtk = None
    pth_ds = None
    LS = None

MOVE_MS = int(pth_design.MOTION.get("fs_transition", 280))
FADE_MS = int(pth_design.MOTION.get("fs_fade", 140))
CAPTURE_TIMEOUT_S = 0.20
SAFETY_TIMEOUT_S = 2.5
REVEAL_COMMIT_MS = 24
MAX_ASPECT_RATIO_DIFF = 1.28

# wl_shm formátumok -> Gdk.MemoryFormat név (kis-endian)
_WL_SHM_ARGB8888 = 0
_WL_SHM_XRGB8888 = 1
_WL_SHM_ABGR8888 = 0x34324241
_WL_SHM_XBGR8888 = 0x34324258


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
    """Igaz, ha a forrás és a cél képaránya elég közel van a nagyítás/zsugorodáshoz."""
    if src_w <= 0 or src_h <= 0 or dst_w <= 0 or dst_h <= 0:
        return False
    a1 = float(src_w) / float(src_h)
    a2 = float(dst_w) / float(dst_h)
    ratio = max(a1 / a2, a2 / a1)
    return ratio <= float(max_ratio)


def fit_cover_rect(tex_w, tex_h, box_x, box_y, box_w, box_h):
    """Torzításmentes (scale_x == scale_y) 'cover' téglalap a megadott kereten belül."""
    if tex_w <= 0 or tex_h <= 0 or box_w <= 0 or box_h <= 0:
        return (box_x, box_y, max(0.0, box_w), max(0.0, box_h))
    scale = max(float(box_w) / float(tex_w), float(box_h) / float(tex_h))
    dw = float(tex_w) * scale
    dh = float(tex_h) * scale
    dx = float(box_x) + (float(box_w) - dw) * 0.5
    dy = float(box_y) + (float(box_h) - dh) * 0.5
    return (dx, dy, dw, dh)


def fit_contain_rect(tex_w, tex_h, box_x, box_y, box_w, box_h):
    """Torzításmentes (scale_x == scale_y) 'contain' téglalap a megadott kereten belül."""
    if tex_w <= 0 or tex_h <= 0 or box_w <= 0 or box_h <= 0:
        return (box_x, box_y, max(0.0, box_w), max(0.0, box_h))
    scale = min(float(box_w) / float(tex_w), float(box_h) / float(tex_h))
    dw = float(tex_w) * scale
    dh = float(tex_h) * scale
    dx = float(box_x) + (float(box_w) - dw) * 0.5
    dy = float(box_y) + (float(box_h) - dh) * 0.5
    return (dx, dy, dw, dh)


def compute_frame_state(mode, move_progress, fade_progress, mon_w, mon_h,
                        bar_h, dock_h, tex_w=0, tex_h=0):
    """Kiszámolja egy képkocka pontos állapotát (GTK nélkül egységtesztelhető).

    mode: 'fs_enter' | 'fs_exit'
    move_progress: 0..1 (nyers időarány a mozgás fázisában)
    fade_progress: 0..1 (0 = még nem halványul, 1 = teljesen eltűnt)
    """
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
    return {
        "rect": rect,
        "draw_rect": draw_rect,
        "bars_opacity": max(0.0, min(1.0, bars_opacity)),
        "fade_alpha": max(0.0, min(1.0, fade_alpha)),
        "use_crossfade": not compat,
        "eased": eased,
    }


def _hex_to_rgba(hex_color, alpha=1.0):
    s = str(hex_color or "#0b121c").strip().lstrip("#")
    if len(s) != 6:
        s = "0b121c"
    try:
        r = int(s[0:2], 16) / 255.0
        g = int(s[2:4], 16) / 255.0
        b = int(s[4:6], 16) / 255.0
    except ValueError:
        r, g, b = 0.04, 0.07, 0.11
    if Gdk is None:
        return (r, g, b, float(alpha))
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r, g, b, float(alpha)
    return c


def _rgba_dict_to_texture(cap):
    """Átalakítja a capture_toplevel_rgba kimenetét Gdk.MemoryTexture-ré (0 fájlırás)."""
    if Gdk is None or GLib is None or not cap:
        return None
    fmt = cap.get("format")
    if fmt == _WL_SHM_ARGB8888:
        gfmt = Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED
    elif fmt == _WL_SHM_XRGB8888:
        gfmt = Gdk.MemoryFormat.B8G8R8A8
    elif fmt == _WL_SHM_ABGR8888:
        gfmt = Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED
    elif fmt == _WL_SHM_XBGR8888:
        gfmt = Gdk.MemoryFormat.R8G8B8A8
    else:
        return None
    data = cap.get("data")
    w = int(cap.get("width") or 0)
    h = int(cap.get("height") or 0)
    stride = int(cap.get("stride") or 0)
    if not data or w <= 0 or h <= 0 or stride <= 0:
        return None
    if fmt in (_WL_SHM_XRGB8888, _WL_SHM_XBGR8888):
        # XRGB/XBGR: az alfa bájt tetszőleges lehet (gyakran 0), állítsuk 255-re memóriában
        ba = bytearray(data)
        ba[3::4] = b"\xff" * (len(ba) // 4)
        gbytes = GLib.Bytes.new(bytes(ba))
    else:
        gbytes = GLib.Bytes.new(data)
    try:
        return Gdk.MemoryTexture.new(w, h, gfmt, gbytes, stride)
    except Exception:
        return None


if Gtk is not None:
    class _TransitionCanvas(Gtk.Widget):
        """GPU-kompozitált rajzvászon: a pillanatképet torzításmentesen animálja."""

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
            st = self._owner._current_snapshot_state(self.get_width(), self.get_height())
            if st is None:
                return
            alpha = st["fade_alpha"]
            if alpha <= 0.002:
                return
            mw = float(st["mon_w"])
            mh = float(st["mon_h"])
            bh = float(st["bar_h"])
            dh = float(st["dock_h"])
            bg_hex = st["bg_hex"]
            bar_hex = st["bar_hex"]
            tex = st["texture"]

            need_opacity = alpha < 0.998
            if need_opacity:
                snapshot.push_opacity(alpha)
            try:
                # Ha crossfade (nincs kép vagy eltérő képarány): témaszínű teljes háttér
                # Ha mozgó kép: a sávok mögötti háttér a bars_opacity szerint halványul
                full_rect = Graphene.Rect().init(0.0, 0.0, mw, mh)
                if st["use_crossfade"] or tex is None:
                    snapshot.append_color(_hex_to_rgba(bg_hex, 1.0), full_rect)
                    if tex is not None:
                        dx, dy, dw, dh_r = st["draw_rect"]
                        snapshot.append_texture(tex, Graphene.Rect().init(dx, dy, dw, dh_r))
                else:
                    # Sávok (fejléc és alsó dokk) lágy áttűnése
                    bop = st["bars_opacity"]
                    if bop > 0.005:
                        bar_c = _hex_to_rgba(bar_hex, bop)
                        if bh > 0:
                            snapshot.append_color(bar_c, Graphene.Rect().init(0.0, 0.0, mw, bh))
                        if dh > 0:
                            snapshot.append_color(bar_c, Graphene.Rect().init(0.0, mh - dh, mw, dh))
                    rx, ry, rw, rh = st["rect"]
                    clip_r = Graphene.Rect().init(rx, ry, rw, rh)
                    snapshot.push_clip(clip_r)
                    try:
                        # Háttér a klippen belül, ha bármely él még nem éri el a kép szélét
                        snapshot.append_color(_hex_to_rgba(bg_hex, 1.0), clip_r)
                        dx, dy, dw, dh_r = st["draw_rect"]
                        snapshot.append_texture(tex, Graphene.Rect().init(dx, dy, dw, dh_r))
                    finally:
                        snapshot.pop()
            finally:
                if need_opacity:
                    snapshot.pop()
else:
    _TransitionCanvas = None


class FullscreenTransition:
    """Egységes, sima teljes képernyő be-/kilépés animáció (`gtk4-layer-shell` `Layer.OVERLAY`)."""

    def __init__(self, launcher):
        self.app = launcher
        self.win = None
        self.canvas = None
        self._layer_mode = False
        self.gen = 0
        self.state = "idle"      # 'idle' | 'covering' | 'moving' | 'fading'
        self.mode = "fs_enter"
        self.animations = True
        self._texture = None
        self._tex_w = 0
        self._tex_h = 0
        self._mon_w = 1280
        self._mon_h = 720
        self._bar_h = 44
        self._dock_h = 56
        self._move_start_us = 0
        self._fade_start_us = 0
        self._move_done = False
        self._ready = False
        self._on_reveal = None
        self._tick_id = 0
        self._timeout_tid = 0
        self._commit_tid = 0
        self._bg_hex = "#0b121c"
        self._bar_hex = "#121c28"
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or pth_design is None or _TransitionCanvas is None:
            return
        if not pth_ds.layer_shell_supported(LS):
            return
        theme = self.app.current_ds_theme() if hasattr(self.app, "current_ds_theme") else "dark"
        self.win = Gtk.Window(
            application=self.app,
            title="TeljesKepernyoAtmenet",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-splash-win"],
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
        self.canvas = _TransitionCanvas(self)
        self.win.set_child(self.canvas)
        self.win.set_visible(False)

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

    def _refresh_metrics(self):
        if pth_ds is None or pth_design is None:
            return
        try:
            self._bar_h = int(pth_ds.dp(pth_design.SIZE["wm_bar"]))
            self._dock_h = int(pth_ds.dp(pth_design.SIZE["wb_height"]))
        except Exception:
            self._bar_h, self._dock_h = 44, 56
        theme = self.app.current_ds_theme() if hasattr(self.app, "current_ds_theme") else "dark"
        accent = None
        if hasattr(self.app, "settings_dict"):
            accent = (self.app.settings_dict().get("display") or {}).get("accent")
        pal = pth_design.palette(theme, accent)
        self._bg_hex = pal.get("sheet", "#0b121c")
        self._bar_hex = pal.get("wb_bg", pal.get("rail", "#121c28"))
        if hasattr(self.app, "settings_dict"):
            self.animations = bool((self.app.settings_dict().get("display") or {}).get("animations", True))

    def _capture_active_android(self):
        if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
            return None, 0, 0
        try:
            wins = pth_toplevels.list_windows()
            w = pth_toplevels.active_window(wins)
            if not w or not pth_toplevels.is_android_app_id(w.get("app_id")):
                w = next(
                    (x for x in wins if pth_toplevels.is_android_app_id(x.get("app_id")) and not x.get("minimized")),
                    None,
                )
            if w is None:
                return None, 0, 0
            cap = pth_toplevels.capture_toplevel_rgba(
                app_id=w.get("app_id"),
                identifier=w.get("identifier"),
                timeout=CAPTURE_TIMEOUT_S,
            )
            if not cap:
                return None, 0, 0
            tex = _rgba_dict_to_texture(cap)
            if tex is None:
                return None, 0, 0
            return tex, int(cap["width"]), int(cap["height"])
        except Exception:
            return None, 0, 0

    def is_active(self):
        return self.state != "idle"

    def is_blocking_header(self):
        return self.state in ("covering", "moving")

    def begin(self, mode="fs_enter", timeout_s=SAFETY_TIMEOUT_S):
        """Megkezdi a teljes képernyő átmenetet (előbb memóriás pillanatkép!)."""
        self._clear_timers()
        self.gen += 1
        cur_gen = self.gen
        self.mode = "fs_exit" if mode == "fs_exit" else "fs_enter"
        self._ready = False
        self._move_done = False
        self._on_reveal = None
        self._refresh_metrics()
        self._texture, self._tex_w, self._tex_h = self._capture_active_android()
        if not self._layer_mode or self.win is None:
            self.state = "covering"
            return cur_gen

        self.state = "covering"
        self._move_start_us = 0
        self._fade_start_us = 0
        self.win.set_visible(True)
        if self.canvas is not None:
            self.canvas.queue_draw()
        if GLib is not None:
            ms = max(500, int(round(float(timeout_s) * 1000.0)))
            self._timeout_tid = GLib.timeout_add(ms, self._on_timeout, cur_gen)
            if self.animations:
                self._commit_tid = GLib.timeout_add(REVEAL_COMMIT_MS, self._start_move, cur_gen)
            else:
                self._move_done = True
        return cur_gen

    def _start_move(self, gen):
        self._commit_tid = 0
        if gen != self.gen or self.state != "covering":
            return False
        self.state = "moving"
        self._move_start_us = GLib.get_monotonic_time()
        self._ensure_tick()
        return False

    def _ensure_tick(self):
        if self._tick_id or self.canvas is None:
            return
        self._tick_id = self.canvas.add_tick_callback(self._on_tick)

    def _on_tick(self, _widget, _frame_clock):
        if self.state == "idle":
            self._tick_id = 0
            return False
        now_us = GLib.get_monotonic_time()
        if self.state == "moving":
            elapsed_ms = (now_us - self._move_start_us) / 1000.0
            if elapsed_ms >= MOVE_MS:
                self._move_done = True
                if self._ready:
                    self._enter_fade(now_us)
        elif self.state == "fading":
            elapsed_ms = (now_us - self._fade_start_us) / 1000.0
            if elapsed_ms >= FADE_MS:
                self._finish(self.gen)
                return False
        if self.canvas is not None:
            self.canvas.queue_draw()
        return True

    def _enter_fade(self, now_us=None):
        if self.state == "fading":
            return
        cb = self._on_reveal
        self._on_reveal = None
        if callable(cb):
            try:
                cb()
            except Exception:
                pass
        if not self.animations or not self._layer_mode or self.win is None:
            self._finish(self.gen)
            return
        self.state = "fading"
        self._fade_start_us = GLib.get_monotonic_time() if now_us is None else now_us
        self._ensure_tick()

    def mark_ready(self, gen=None, on_reveal=None):
        """A mögöttes átméretezés kész: ha a mozgás is lejárt, áttűnés az élő képre."""
        if self.state == "idle":
            return False
        if gen is not None and gen != self.gen:
            return False
        self._ready = True
        if callable(on_reveal):
            self._on_reveal = on_reveal
        if self._timeout_tid and GLib is not None:
            try:
                GLib.source_remove(self._timeout_tid)
            except Exception:
                pass
            self._timeout_tid = 0
        if not self.animations or not self._layer_mode or self.win is None:
            cb = self._on_reveal
            self._on_reveal = None
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass
            cur_gen = self.gen
            if GLib is not None and self._layer_mode and self.win is not None:
                self._commit_tid = GLib.timeout_add(REVEAL_COMMIT_MS, self._finish_timer, cur_gen)
            else:
                self._finish(cur_gen)
            return True
        if self._move_done:
            self._enter_fade()
        elif self.state == "covering":
            # Még nem indult el a mozgás (nagyon gyors kész jel): indítsuk azonnal!
            if self._commit_tid and GLib is not None:
                try:
                    GLib.source_remove(self._commit_tid)
                except Exception:
                    pass
                self._commit_tid = 0
            self._start_move(self.gen)
        return True

    def _finish_timer(self, gen):
        self._commit_tid = 0
        self._finish(gen)
        return False

    def _on_timeout(self, gen):
        self._timeout_tid = 0
        if gen != self.gen or self.state == "idle":
            return False
        self._ready = True
        self._move_done = True
        self._enter_fade()
        return False

    def _finish(self, gen):
        if gen != self.gen:
            return
        self._clear_timers()
        self.state = "idle"
        self._ready = False
        self._move_done = False
        self._on_reveal = None
        # Pillanatkép azonnal felszabadítva a memóriából
        self._texture = None
        self._tex_w = 0
        self._tex_h = 0
        if self.win is not None:
            self.win.set_visible(False)

    def cancel(self):
        was = self.state != "idle"
        self.gen += 1
        self._clear_timers()
        self.state = "idle"
        self._ready = False
        self._move_done = False
        self._on_reveal = None
        self._texture = None
        self._tex_w = 0
        self._tex_h = 0
        if self.win is not None:
            self.win.set_visible(False)
        return was

    def _current_snapshot_state(self, width, height):
        if self.state == "idle" or width <= 0 or height <= 0:
            return None
        self._mon_w = int(width)
        self._mon_h = int(height)
        now_us = GLib.get_monotonic_time() if GLib is not None else 0
        if self.state == "covering":
            move_p, fade_p = 0.0, 0.0
        elif self.state == "moving":
            move_p = min(1.0, max(0.0, (now_us - self._move_start_us) / 1000.0 / float(MOVE_MS)))
            fade_p = 0.0
        elif self.state == "fading":
            move_p = 1.0
            fade_p = min(1.0, max(0.0, (now_us - self._fade_start_us) / 1000.0 / float(FADE_MS)))
        else:
            return None
        st = compute_frame_state(
            self.mode, move_p, fade_p,
            width, height, self._bar_h, self._dock_h,
            self._tex_w, self._tex_h,
        )
        st.update({
            "mon_w": width,
            "mon_h": height,
            "bar_h": self._bar_h,
            "dock_h": self._dock_h,
            "bg_hex": self._bg_hex,
            "bar_hex": self._bar_hex,
            "texture": self._texture,
        })
        return st
