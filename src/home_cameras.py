#!/usr/bin/env python3
"""Pi5 Touch Home – kamerák oldala, nagy ablak és teljes képernyő (home_panel.py).

A megjelenítő (`FrameView`) teljesen független a képforrástól (`ha_camera_feed.CameraFeedHub`),
így a következő körben valódi videó is kerülhet ugyanezek mögé a gombok mögé. A képadat soha
nem kerül lemezre, gyorstárba vagy naplóba; elhagyáskor minden kérés megszakad, minden időzítő
leáll, és minden textúra felszabadul.
"""
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402

import countdown as pth_countdown  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import ha_camera_feed as feed  # noqa: E402
import ha_camera_video as video  # noqa: E402
import ha_cameras as cams  # noqa: E402
import home_detail  # noqa: E402
import home_light  # noqa: E402
from fs_transition import ease_out_cubic_bezier, lerp  # noqa: E402

CROSSFADE_S = 0.22            # két képkocka közti finom áttűnés villanás nélkül
TAP_SLOP_DP = 24               # ennyit mozdulhat az ujj, hogy a képre tett érintés még koppintás legyen
CTRL_FADE_S = 0.20            # vezérlők és fejléc finom előtűnése / elhalványulása
SWIPE_MIN_DP = 56             # vízszintes lapozás küszöbe a nagy ablakban
PREFETCH_CONSUMER = "prefetch"
GRID_CONSUMER = "grid"
MODAL_CONSUMER = "modal"

SCRIM_DARK = "#0c0d0e"
SCRIM_ALPHA = 0.78            # sötét, lapos alap: világos és sötét kameraképen is olvasható
SCRIM_INK = "#f2f4f5"
SCRIM_DIM = "#d3d7da"


def _rgba(color, alpha=1.0):
    c = Gdk.RGBA()
    if isinstance(color, str):
        c.parse(color)
    else:
        c.red, c.green, c.blue = (v / 255.0 for v in color)
    c.alpha = alpha
    return c


def _fit_rect(src_w, src_h, dst_w, dst_h, contain_mix):
    """Két illesztési mód közti folyamatos átmenet (0=cover, 1=contain), ugrás nélkül."""
    if contain_mix <= 0.0:
        return cams.fit_cover_rect(src_w, src_h, dst_w, dst_h)
    if contain_mix >= 1.0:
        return cams.fit_contain_rect(src_w, src_h, dst_w, dst_h)
    ax, ay, aw, ah = cams.fit_cover_rect(src_w, src_h, dst_w, dst_h)
    bx, by, bw, bh = cams.fit_contain_rect(src_w, src_h, dst_w, dst_h)
    return (
        lerp(ax, bx, contain_mix),
        lerp(ay, by, contain_mix),
        lerp(aw, bw, contain_mix),
        lerp(ah, bh, contain_mix),
    )


def _rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def _draw_tex(snap, tex, x, y, w, h):
    r = _rect(x, y, w, h)
    if hasattr(snap, "append_scaled_texture"):
        snap.append_scaled_texture(tex, Gsk.ScalingFilter.LINEAR, r)
    else:
        snap.append_texture(tex, r)


def _frame_to_texture(frame):
    """Nyers RGBA Frame átalakítása GPU textúrává (csak memóriában)."""
    if frame is None or not frame.rgba or frame.width <= 0 or frame.height <= 0:
        return None
    try:
        return Gdk.MemoryTexture.new(
            frame.width, frame.height,
            Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED,
            GLib.Bytes.new(frame.rgba), frame.stride,
        )
    except Exception:
        return None


def _draw_status_badge(snap, texts, x_right, cy, text, kind, pal):
    """Státuszfelirat (Élő ponttal, Nincs friss kép, Nem elérhető vagy óra:perc)."""
    if not text:
        return 0
    dp = pth_ds.dp
    weight = 700 if kind in ("live", "stale") else 500
    lay = texts.layout(text, 13, weight)
    tw, th = lay.get_pixel_size()
    dot_d = dp(7) if kind in ("live", "stale") else 0
    gap = dp(5) if dot_d else 0
    total = dot_d + gap + tw
    x0 = x_right - total
    if dot_d:
        color = pal["danger"] if kind == "live" else pal["warn"]
        home_light.surface(snap, _rgba(color), x0, cy - dot_d / 2.0, dot_d, dot_d, dot_d / 2.0)
    fg = "#ffffff" if kind in ("live", "stale") else SCRIM_DIM
    texts.put(snap, lay, x0 + dot_d + gap, cy - th / 2.0, _rgba(fg))
    return total


# ------------------------------------------------------------------ képmegjelenítő (forrásfüggetlen)
class FrameView(Gtk.Widget):
    """Egy kamera képének rajzolója, áttűnéssel. Semmit nem tud a hálózatról."""

    def __init__(self, mode="cover", radius_dp=0):
        super().__init__(hexpand=True, vexpand=True, can_target=False, overflow=Gtk.Overflow.HIDDEN)
        self.mode = mode
        self.radius_dp = radius_dp
        self.bg = _rgba("#1d2022")
        self._cur = None              # (tex, w, h, seq)
        self._prev = None             # (tex, w, h, seq)
        self._paintable = None        # élő Gdk.Paintable (GStreamer gtk4paintablesink)
        self._paint_hid = 0
        self._paint_size_hid = 0
        self._video_fade = 1.0
        self._fade = 1.0
        self._fade_t0 = None
        self._tick = 0
        self.animated = True

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def set_mode(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.queue_draw()

    def set_bg(self, color):
        self.bg = _rgba(color) if not isinstance(color, Gdk.RGBA) else color
        self.queue_draw()

    def has_frame(self):
        return self._cur is not None or self._paintable is not None

    def has_paintable(self):
        return self._paintable is not None

    def capture_paintable_texture(self):
        """Az élő videó utolsó kockájának egyszeri memóriás másolata leállítás előtt (lemezre semmi)."""
        p = self._paintable
        if p is None:
            return None
        try:
            cur_img = p.get_current_image()
            if isinstance(cur_img, Gdk.Texture):
                tw = int(cur_img.get_width() or 0)
                th = int(cur_img.get_height() or 0)
                if tw > 0 and th > 0:
                    return (cur_img, tw, th, int(time.monotonic() * 1000) & 0x7FFFFFFF)
        except Exception:
            pass
        pw = int(p.get_intrinsic_width() or 0)
        ph = int(p.get_intrinsic_height() or 0)
        if pw <= 0 or ph <= 0:
            pw, ph = max(1, int(self.get_width())), max(1, int(self.get_height()))
        if pw <= 0 or ph <= 0:
            return None
        mw = max(1, int(self.get_width() or pw))
        mh = max(1, int(self.get_height() or ph))
        tw, th = cams.target_decode_size(pw, ph, mw, mh, mode=self.mode)
        native = self.get_native()
        renderer = native.get_renderer() if native is not None else None
        if renderer is None:
            return None
        try:
            sn = Gtk.Snapshot()
            p.snapshot(sn, float(tw), float(th))
            node = sn.to_node()
            if node is None:
                return None
            tex = renderer.render_texture(node, _rect(0.0, 0.0, float(tw), float(th)))
            return (tex, tw, th, int(time.monotonic() * 1000) & 0x7FFFFFFF)
        except Exception:
            return None

    def set_paintable(self, paintable, fade=True):
        """Élő videó-paintable csatolása (villanás nélkül áttűnik az állóképről)."""
        if paintable is self._paintable:
            return
        self._disconnect_paintable()
        self._paintable = paintable
        if paintable is None:
            self.queue_draw()
            return
        self._paint_hid = paintable.connect("invalidate-contents", lambda *_: self.queue_draw())
        self._paint_size_hid = paintable.connect("invalidate-size", lambda *_: self.queue_draw())
        if fade and self._cur is not None and self.animated and self.get_mapped():
            self._fade = 0.0
            self._fade_t0 = None
            self._video_fade = 0.0
            self._start_tick()
        else:
            self._video_fade = 1.0
        self.queue_draw()

    def clear_paintable(self, keep_last=False):
        """Videó-paintable lekapcsolása; `keep_last=True` esetén az utolsó kocka kint marad."""
        if self._paintable is None:
            return
        if keep_last:
            snap_cur = self.capture_paintable_texture()
            if snap_cur is not None:
                self._cur = snap_cur
                self._prev = None
                self._fade = 1.0
        self._disconnect_paintable()
        self._video_fade = 1.0
        self.queue_draw()

    def _disconnect_paintable(self):
        p = self._paintable
        self._paintable = None
        if p is not None:
            for hid in (self._paint_hid, self._paint_size_hid):
                if hid:
                    try:
                        p.disconnect(hid)
                    except Exception:
                        pass
        self._paint_hid = 0
        self._paint_size_hid = 0

    def set_frame(self, frame):
        """Új képkocka; ha a sorszáma megegyezik, nem tölti fel újra."""
        if frame is None:
            return
        if self._cur is not None and self._cur[3] == frame.seq:
            return
        tex = _frame_to_texture(frame)
        if tex is None:
            return
        if self._cur is not None and self.animated and self.get_mapped() and self._paintable is None:
            self._prev = self._cur
            self._fade = 0.0
            self._fade_t0 = None
            self._start_tick()
        else:
            self._prev = None
            self._fade = 1.0
            if self._paintable is None:
                self._stop_tick()
        self._cur = (tex, frame.width, frame.height, frame.seq)
        self.queue_draw()

    def clear(self):
        """Azonnali felszabadítás (memória és GPU textúra)."""
        self._stop_tick()
        self._disconnect_paintable()
        self._cur = None
        self._prev = None
        self._fade = 1.0
        self._video_fade = 1.0
        self._fade_t0 = None
        self.queue_draw()

    def _start_tick(self):
        if not self._tick:
            self._tick = self.add_tick_callback(self._on_tick)

    def _stop_tick(self):
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0

    def _on_tick(self, _w, clock):
        now = clock.get_frame_time() / 1e6
        if self._fade_t0 is None:
            self._fade_t0 = now
        p = (now - self._fade_t0) / CROSSFADE_S
        if p >= 1.0:
            self._fade = 1.0
            self._video_fade = 1.0
            self._prev = None
            self._tick = 0
            self.queue_draw()
            return False
        k = ease_out_cubic_bezier(p)
        self._fade = k
        self._video_fade = k
        self.queue_draw()
        return True

    def draw_in(self, snap, x, y, w, h, radius=0.0, mode=None, bg=None, contain_mix=None):
        """A mostani kép (vagy élő videó és futó áttűnés) kirajzolása adott téglalapba."""
        if w <= 0 or h <= 0:
            return
        m = mode or self.mode
        mix = (1.0 if m == "contain" else 0.0) if contain_mix is None else float(contain_mix)
        if radius > 0.0:
            snap.push_rounded_clip(home_light.rounded(x, y, w, h, radius))
        else:
            snap.push_clip(_rect(x, y, w, h))
        snap.append_color(bg if bg is not None else self.bg, _rect(x, y, w, h))
        if self._paintable is not None:
            if self._video_fade < 1.0 and self._cur is not None:
                tex, sw, sh, _seq = self._cur
                dx, dy, rw, rh = _fit_rect(sw, sh, w, h, mix)
                _draw_tex(snap, tex, x + dx, y + dy, rw, rh)
            pw = float(self._paintable.get_intrinsic_width() or 1280)
            ph = float(self._paintable.get_intrinsic_height() or 720)
            dx, dy, rw, rh = _fit_rect(pw, ph, w, h, mix)
            if self._video_fade < 1.0:
                snap.push_opacity(self._video_fade)
            snap.save()
            snap.translate(Graphene.Point().init(x + dx, y + dy))
            self._paintable.snapshot(snap, rw, rh)
            snap.restore()
            if self._video_fade < 1.0:
                snap.pop()
            snap.pop()
            return
        if self._prev is not None and self._fade < 1.0:
            tex, sw, sh, _seq = self._prev
            dx, dy, rw, rh = _fit_rect(sw, sh, w, h, mix)
            _draw_tex(snap, tex, x + dx, y + dy, rw, rh)
        if self._cur is not None:
            tex, sw, sh, _seq = self._cur
            dx, dy, rw, rh = _fit_rect(sw, sh, w, h, mix)
            if self._prev is not None and self._fade < 1.0:
                snap.push_opacity(self._fade)
                _draw_tex(snap, tex, x + dx, y + dy, rw, rh)
                snap.pop()
            else:
                _draw_tex(snap, tex, x + dx, y + dy, rw, rh)
        snap.pop()

    def do_snapshot(self, snap):
        r = pth_ds.dp(self.radius_dp) if self.radius_dp else 0.0
        self.draw_in(snap, 0.0, 0.0, float(self.get_width()), float(self.get_height()), radius=r)


# ------------------------------------------------------------------ rácscsempe
class _InfoBar(Gtk.Widget):
    """A csempe alsó név- és idősávja (saját rajz, lapos sötét háttér, elmosás nélkül)."""

    def __init__(self, tile):
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self.tile = tile
        self.texts = pth_ds.Texts(self)

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        dp = pth_ds.dp
        r = dp(pth_design.SIZE["hp_tile_radius"])
        bar_h = min(h, dp(34 if h < dp(155) else 38))
        y0 = h - bar_h
        cy = y0 + bar_h / 2.0
        snap.push_rounded_clip(home_light.rounded(0, 0, w, h, r))
        snap.append_color(_rgba(SCRIM_DARK, SCRIM_ALPHA), _rect(0, y0, w, bar_h))
        pad = dp(12)
        status_str, status_kind = self.tile.status_tuple()
        used_r = _draw_status_badge(snap, self.texts, w - pad, cy, status_str, status_kind, self.tile.page.owner.pal)
        name_max = max(1, w - 2 * pad - (used_r + dp(8) if used_r else 0))
        lay = self.texts.layout(self.tile.name, 15, 600, width=name_max)
        self.texts.put(snap, lay, pad, cy - lay.get_pixel_size()[1] / 2.0, _rgba(SCRIM_INK))
        snap.pop()


class CameraTile:
    """Egy kamera csempéje: külön gomb a lejátszáshoz, megállításhoz és megnyitáshoz (nincs beágyazott gomb)."""

    def __init__(self, page, info):
        self.page = page
        self.id = info["id"]
        self.key = info["key"]
        self.name = info["name"]
        self.aspect = cams.ASPECT_DEFAULT
        self.playing = False
        self.has_frame = False
        self.last_ok_wall = None
        self.last_ok_mono = None
        self.live_fresh = False
        self.started_mono = None
        self.error = None
        self.powered_off = False
        self.stale_same = False
        self.fetching = False
        self.video_active = False
        self.video_loading = False
        self.features = int(info.get("features") or 0)
        self.stream_type = str(info.get("stream_type") or "")
        self._stop_shown = False
        self._stop_alpha = 0.0
        self._stop_from = 0.0
        self._stop_to = 0.0
        self._stop_t0 = None
        self._stop_hide_src = 0
        self._stop_tick = 0

        ov = pth_design.CAM_OVERLAY
        ov_icon = ov["icon"]

        self.view = FrameView(mode="cover", radius_dp=pth_design.SIZE["hp_tile_radius"])
        self.info_bar = _InfoBar(self)

        # Halk töltésjelzés a bal felső sarokban, csak amíg az adott kamera kérése fut
        self.wait_lbl = pth_ds.label("Betöltés…", ("ds-cam-wait-lbl",), ellipsize=False)
        self.wait_pill = Gtk.Box(
            css_classes=["ds-cam-ov-pill", "ds-cam-wait"], halign=Gtk.Align.START, valign=Gtk.Align.START,
            can_target=False,
        )
        self.wait_pill.append(self.wait_lbl)
        self.wait_pill.set_visible(False)

        # Koppintási felület a képhez: megállítva indít (csak a gomb jelez), lejátszás közben megmutatja a megállítást
        self.tap_area = Gtk.Box(hexpand=True, vexpand=True)
        self._press_at = None       # a még koppintásnak számító érintés kezdete
        tap_g = Gtk.GestureClick()
        tap_g.connect("pressed", self._on_area_pressed)
        tap_g.connect("update", self._on_area_moved)
        tap_g.connect("released", self._on_area_released)
        tap_g.connect("cancel", self._on_area_cancel)
        self.tap_area.add_controller(tap_g)

        # Lejátszás gomb: pontosan a látható kép közepén (alsó névsáv nélkül számolva)
        self.play_icon = pth_ds.Icon("media_play", size_dp=ov_icon)
        self.play_icon.widget.set_halign(Gtk.Align.CENTER)
        self.play_icon.widget.set_valign(Gtk.Align.CENTER)
        self.play_icon.widget.set_margin_start(pth_ds.dp(2))
        self.play_btn = Gtk.Button(
            css_classes=["ds-cam-ov-btn", "ds-cam-play"], child=self.play_icon.widget,
            halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
        )
        self.play_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Lejátszás"])
        self.play_btn.connect("clicked", lambda *_: self.page.start_play(self.id))

        # Megállítás gomb: lejátszás közben koppintásra jelenik meg, majd magától elhalványul
        self.stop_icon = pth_ds.Icon("media_stop", size_dp=ov_icon)
        self.stop_icon.widget.set_halign(Gtk.Align.CENTER)
        self.stop_icon.widget.set_valign(Gtk.Align.CENTER)
        self.stop_btn = Gtk.Button(
            css_classes=["ds-cam-ov-btn", "ds-cam-stop"], child=self.stop_icon.widget,
            halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
        )
        self.stop_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Megállítás"])
        self.stop_btn.connect("clicked", lambda *_: self.page.stop_play(self.id))
        self.stop_btn.set_visible(False)
        self.stop_btn.set_can_target(False)
        self.stop_btn.set_opacity(0.0)

        # Megnyitás gomb (jobb felül): csak ikon, minden méretben egységes, akadálymentes névvel
        self.open_icon = pth_ds.Icon("ha_expand", size_dp=ov_icon)
        self.open_icon.widget.set_halign(Gtk.Align.CENTER)
        self.open_icon.widget.set_valign(Gtk.Align.CENTER)
        self.open_btn = Gtk.Button(
            css_classes=["ds-cam-ov-btn", "ds-cam-open"], child=self.open_icon.widget,
            halign=Gtk.Align.END, valign=Gtk.Align.START,
        )
        self.open_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Megnyitás"])
        self.open_btn.connect("clicked", lambda *_: self.page.open_modal(self.id))

        self.widget = Gtk.Overlay(child=self.view, css_classes=["ds-cam-tile"])
        self.widget.add_overlay(self.info_bar)
        self.widget.add_overlay(self.wait_pill)
        self.widget.add_overlay(self.tap_area)
        self.widget.add_overlay(self.play_btn)
        self.widget.add_overlay(self.stop_btn)
        self.widget.add_overlay(self.open_btn)
        self.set_palette(page.owner.pal)
        self.set_animated(page.owner._animated())
        self.update_controls(0)

    def _on_area_pressed(self, _g, _n, x, y):
        self._press_at = (x, y)
        if not self.playing and not self.powered_off:
            self.play_btn.add_css_class("is-pressed")

    def _on_area_cancel(self, *_):
        self._press_at = None
        self.play_btn.remove_css_class("is-pressed")

    def _still_tap(self, x, y):
        return cams.is_tap(self._press_at, (x, y), (self.tap_area.get_width(), self.tap_area.get_height()), pth_ds.dp(TAP_SLOP_DP))

    def _on_area_moved(self, gesture, sequence):
        """A GTK az elhúzott érintésre is ad `released` jelet (a `stopped` után), ezért a mozgást itt követjük."""
        ok, x, y = gesture.get_point(sequence)
        if ok and not self._still_tap(x, y):
            self._on_area_cancel()

    def _on_area_released(self, _g, _n, x, y):
        tap = self._still_tap(x, y)
        self._on_area_cancel()
        if self.powered_off or not tap:
            return
        if self.playing:
            self.show_stop_control()
        else:
            self.page.start_play(self.id)

    def show_stop_control(self):
        """Lejátszás közbeni koppintásra megmutatja a megállítás jelet, majd magától elhalványítja."""
        if not self.playing or self.powered_off:
            return
        self._cancel_stop_hide()
        self._stop_shown = True
        self._stop_to = 1.0
        self.stop_btn.set_visible(True)
        self.stop_btn.set_can_target(True)
        if self.page.owner._animated() and self.stop_btn.get_mapped():
            self._stop_from = self._stop_alpha
            self._stop_t0 = None
            self._start_stop_tick()
        else:
            self._stop_alpha = 1.0
            self.stop_btn.set_opacity(1.0)
        self._stop_hide_src = GLib.timeout_add(int(cams.FS_HIDE_S * 1000), self._fade_stop_control)

    def _fade_stop_control(self):
        self._stop_hide_src = 0
        if not self.playing:
            self.hide_stop_control(immediate=True)
            return False
        self._stop_shown = False
        self._stop_to = 0.0
        self.stop_btn.set_can_target(False)
        if self.page.owner._animated() and self.stop_btn.get_mapped():
            self._stop_from = self._stop_alpha
            self._stop_t0 = None
            self._start_stop_tick()
        else:
            self._stop_alpha = 0.0
            self.stop_btn.set_opacity(0.0)
            self.stop_btn.set_visible(False)
        return False

    def hide_stop_control(self, immediate=True):
        self._cancel_stop_hide()
        self._stop_shown = False
        self._stop_to = 0.0
        self.stop_btn.set_can_target(False)
        if immediate:
            self._stop_stop_tick()
            self._stop_alpha = 0.0
            self.stop_btn.set_opacity(0.0)
            self.stop_btn.set_visible(False)

    def _cancel_stop_hide(self):
        if self._stop_hide_src:
            GLib.source_remove(self._stop_hide_src)
            self._stop_hide_src = 0

    def _start_stop_tick(self):
        if not self._stop_tick:
            self._stop_tick = self.stop_btn.add_tick_callback(self._on_stop_tick)

    def _stop_stop_tick(self):
        if self._stop_tick:
            self.stop_btn.remove_tick_callback(self._stop_tick)
            self._stop_tick = 0

    def _on_stop_tick(self, _w, clock):
        now = clock.get_frame_time() / 1e6
        if self._stop_t0 is None:
            self._stop_t0 = now
        p = (now - self._stop_t0) / CTRL_FADE_S
        if p >= 1.0:
            self._stop_alpha = self._stop_to
            self.stop_btn.set_opacity(self._stop_alpha)
            if self._stop_alpha <= 0.0:
                self.stop_btn.set_visible(False)
            self._stop_tick = 0
            return False
        self._stop_alpha = lerp(self._stop_from, self._stop_to, ease_out_cubic_bezier(p))
        self.stop_btn.set_opacity(self._stop_alpha)
        return True

    def set_info(self, info):
        self.key = info["key"]
        self.features = int(info.get("features") or 0)
        self.stream_type = str(info.get("stream_type") or "")
        if info["name"] != self.name:
            self.name = info["name"]
            self.info_bar.queue_draw()

    def set_palette(self, pal):
        fg = pth_design.CAM_OVERLAY["fg"]
        self.view.set_bg(pal["plate"])
        self.play_icon.set_color(fg)
        self.stop_icon.set_color(fg)
        self.open_icon.set_color(fg)
        self.info_bar.queue_draw()

    def set_animated(self, on):
        self.view.animated = bool(on)

    def update_controls(self, tile_w, tile_h=0):
        dp = pth_ds.dp
        bar_h = dp(34 if tile_h and tile_h < dp(155) else 38)
        for btn in (self.play_btn, self.stop_btn):
            btn.set_margin_top(0)
            btn.set_margin_bottom(bar_h)
        can_play = not self.powered_off
        self.play_btn.set_visible(not self.playing and can_play)
        self.play_btn.set_can_target(not self.playing and can_play)
        self.tap_area.set_can_target(can_play)
        if not self.playing or not can_play:
            self.hide_stop_control(immediate=True)

    def status_tuple(self):
        live = self.video_active and self.page.video.is_live_fresh(self.id)
        return cams.status_text(
            playing=self.playing,
            has_frame=self.has_frame or self.view.has_frame(),
            last_ok_wall=self.last_ok_wall,
            last_ok_mono=self.last_ok_mono,
            live_fresh=(live if self.video_active else self.live_fresh),
            error=(None if live else self.error),
            now_mono=time.monotonic(),
            started_mono=self.started_mono,
            powered_off=self.powered_off,
            stale_same=(False if self.video_active else self.stale_same),
        )

    def set_video_state(self, active, loading, paintable=None, fade=True, keep_last=True):
        """Élő videó állapotának alkalmazása a csempén (villanás nélkül áttűnéssel, utolsó kockával)."""
        self.video_active = bool(active)
        self.video_loading = bool(loading)
        if paintable is not None:
            self.view.set_paintable(paintable, fade=fade)
            self.has_frame = True
        elif not active and self.view.has_paintable():
            self.view.clear_paintable(keep_last=keep_last)
            self.has_frame = self.view.has_frame()
        show_wait = (self.fetching or self.video_loading) and not self.powered_off
        if show_wait:
            self.wait_lbl.set_label("Frissítés…" if (self.has_frame or self.view.has_frame()) else "Betöltés…")
        self.wait_pill.set_visible(show_wait)
        self.info_bar.queue_draw()

    def apply_feed(self, event, state):
        if state is None:
            return
        self.aspect = state.get("aspect", cams.ASPECT_DEFAULT)
        if not self.video_active:
            self.last_ok_wall = state.get("last_ok_wall")
            self.last_ok_mono = state.get("last_ok_mono")
        self.live_fresh = bool(state.get("live_fresh"))
        self.started_mono = state.get("started_mono")
        self.error = state.get("error")
        was_off = self.powered_off
        self.powered_off = bool(state.get("powered_off"))
        if was_off and not self.powered_off:
            self.page._proxy_fails.pop(self.id, None)
            self.page._probed_once.discard(self.id)
        self.stale_same = bool(state.get("stale_same"))
        self.fetching = bool(state.get("fetching"))
        if self.powered_off and self.playing and not self.page.video.is_managing(self.id):
            self.playing = False
            self.page._playing.discard(self.id)
            self.set_video_state(False, False, keep_last=False)
            self.page._sync_stale_timer()
        retrying_video = self.playing and self.page.video.is_managing(self.id)
        dim_off = self.powered_off and not retrying_video
        self.view.set_opacity(0.42 if dim_off else 1.0)
        self.play_btn.set_visible(not self.playing and not dim_off)
        self.play_btn.set_can_target(not self.playing and not dim_off)
        self.tap_area.set_can_target(not dim_off)
        if not self.playing or dim_off:
            self.hide_stop_control(immediate=True)
        fr = state.get("frame")
        if fr is not None and not self.video_active:
            self.has_frame = True
            if event == "frame" or not self.view.has_frame():
                self.view.set_frame(fr)
        show_wait = (self.fetching or self.video_loading) and not self.powered_off
        if show_wait:
            self.wait_lbl.set_label("Frissítés…" if (self.has_frame or self.view.has_frame()) else "Betöltés…")
        self.wait_pill.set_visible(show_wait)
        self.info_bar.queue_draw()

    def clear_media(self):
        self.hide_stop_control(immediate=True)
        self.view.clear()
        self.view.set_opacity(1.0)
        self.playing = False
        self.has_frame = False
        self.last_ok_wall = None
        self.last_ok_mono = None
        self.live_fresh = False
        self.started_mono = None
        self.error = None
        self.powered_off = False
        self.stale_same = False
        self.fetching = False
        self.video_active = False
        self.video_loading = False
        self.wait_pill.set_visible(False)
        self.play_btn.remove_css_class("is-pressed")
        self.play_btn.set_visible(True)
        self.play_btn.set_can_target(True)
        self.tap_area.set_can_target(True)
        self.info_bar.queue_draw()

    def drop(self):
        self.clear_media()
        pth_ds.free_gestures(self.tap_area)
        self.widget.set_child(None)


# ------------------------------------------------------------------ reszponzív rács
class _CameraGrid(Gtk.Widget):
    """Arányos, pontosan elhelyezett 16:9 kamerarács (1, 2, 2×2 vagy görgethető 2 oszlop)."""

    def __init__(self, page):
        super().__init__(hexpand=True, vexpand=True)
        self.page = page
        self._items = []
        self._view_w = 0
        self._view_h = 0
        self._cell = (0, 0)

    def set_items(self, tiles):
        cur = set(self._items)
        want = set(tiles)
        for t in self._items:
            if t not in want:
                t.widget.unparent()
        for t in tiles:
            if t not in cur:
                t.widget.set_parent(self)
        self._items = list(tiles)
        self.queue_resize()

    def set_viewport_size(self, w, h):
        if (w, h) != (self._view_w, self._view_h):
            self._view_w, self._view_h = w, h
            self.queue_resize()

    def cell_size(self):
        return self._cell

    def _plan(self, w, h):
        dp = pth_ds.dp
        return cams.grid_plan(len(self._items), w, h, dp(12), dp(16))

    def do_measure(self, orientation, for_size):
        n = len(self._items)
        if n <= 4:
            return 0, 0, -1, -1
        dp = pth_ds.dp
        vw = self._view_w or (for_size if orientation == Gtk.Orientation.VERTICAL and for_size > 0 else dp(780))
        vh = self._view_h or dp(500)
        plan = self._plan(vw, vh)
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 0, vw, -1, -1
        total_h = plan["rows"] * plan["cell_h"] + max(0, plan["rows"] - 1) * plan["gap"] + 2 * plan["pad"]
        return max(0, total_h), max(0, total_h), -1, -1

    def do_size_allocate(self, w, h, _baseline):
        if not self._items:
            self._cell = (0, 0)
            return
        ah = self._view_h if len(self._items) > 4 and self._view_h > 0 else h
        plan = self._plan(w, ah)
        cols, rows, cw, ch, gap, pad = (
            plan["cols"], plan["rows"], plan["cell_w"], plan["cell_h"], plan["gap"], plan["pad"]
        )
        new_cell = (cw, ch)
        if new_cell != self._cell:
            self._cell = new_cell
            self.page.on_cell_size(cw, ch)
        grid_w = cols * cw + max(0, cols - 1) * gap
        grid_h = rows * ch + max(0, rows - 1) * gap
        ox = max(pad, (w - grid_w) // 2)
        oy = pad if len(self._items) > 4 else max(pad, (h - grid_h) // 2)
        for i, tile in enumerate(self._items):
            col, row = i % cols, i // cols
            # Ha az utolsó sorban 3 kamera van (páratlan), a 3. marad balra igazítva a 2×2-ben
            tx = ox + col * (cw + gap)
            ty = oy + row * (ch + gap)
            tile.update_controls(cw, ch)
            tile.widget.measure(Gtk.Orientation.HORIZONTAL, -1)
            tile.widget.allocate(cw, ch, -1, Gsk.Transform().translate(Graphene.Point().init(tx, ty)))


# ------------------------------------------------------------------ a kamerák oldala
class CameraPage:
    """Az Otthon ablak jobb oldalán megjelenő kamerarács és a képletöltő kezelése."""

    def __init__(self, owner):
        self.owner = owner
        self.hub = feed.CameraFeedHub(dispatch=lambda fn: GLib.idle_add(lambda: (fn(), False)[1]))
        self.video = video.CameraVideoController(
            dispatch=lambda fn: GLib.idle_add(lambda: (fn(), False)[1]),
            request_stream=self.owner.ha.request_camera_stream,
            credentials_fn=self.owner.ha.camera_credentials,
        )
        self._proxy_fails = {}
        self._probed_once = set()
        self.grid = _CameraGrid(self)
        self.scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.EXTERNAL,
            hexpand=True, vexpand=True,
        )
        self.scroll.set_kinetic_scrolling(True)
        self.scroll.set_child(self.grid)
        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        self.root.append(self.scroll)

        self.tiles = {}               # entity_id -> CameraTile
        self.order = []               # entity_id lista a megjelenített sorrendben
        self._items = {}              # entity_id -> snapshot info
        self._active = False
        self._prefetched = False
        self._playing = set()         # kicsiben épp lejátszott kamerák
        self._was_playing = set()     # a nagy ablak nyitásakor félretett lejátszások
        self._stale_src = 0
        self._cell = (0, 0)
        self.sync_credentials()

    def sync_credentials(self):
        addr, tok = self.owner.ha.camera_credentials()
        self.hub.set_credentials(addr, tok)

    def _sync_states(self, snap):
        items = (snap.get("cameras") or {}).get("items") or ()
        self.hub.set_ha_states({it["id"]: it.get("state", "") for it in items})

    def _default_cell(self, count=None):
        dp = pth_ds.dp
        pw, ph = self.owner.pan[2], self.owner.pan[3]
        vw = max(1, pw - dp(pth_design.SIZE["hp_rail"]))
        vh = max(1, ph - dp(62))
        n = len(self.order) if count is None else count
        plan = cams.grid_plan(max(1, n), vw, vh, dp(12), dp(16))
        return max(1, plan["cell_w"]), max(1, plan["cell_h"])

    def on_cell_size(self, cw, ch):
        if (cw, ch) == self._cell or cw <= 0 or ch <= 0:
            return
        self._cell = (cw, ch)
        if not self._active:
            return
        modal_open = isinstance(self.owner.detail, CameraModal)
        if not modal_open and self.video.active_eid() in self._playing:
            self.video.set_output_size(cw, ch, scale_mode="cover")
        for eid in self.order:
            mode = "live" if (eid in self._playing and not modal_open and self.video.active_eid() != eid) else "once"
            self.hub.set_mode(eid, GRID_CONSUMER, mode, max_w=cw, max_h=ch, scale_mode="cover")

    def prefetch(self, snap):
        """Az Otthon ablak nyitásakor egyszer, egymás után előre tölti a látható kamerák képét."""
        data = snap.get("cameras") or {"on": True, "items": [], "page": []}
        page_ids = list(data.get("page") or ())
        if not page_ids:
            return
        self.sync_credentials()
        self._sync_states(snap)
        self._items = {it["id"]: it for it in data.get("items") or ()}
        self._prefetched = True
        cw, ch = self._cell if self._cell[0] > 0 else self._default_cell(len(page_ids))
        for eid in page_ids:
            st = (self._items.get(eid) or {}).get("state", "")
            self.hub.subscribe(
                eid, PREFETCH_CONSUMER, cw, ch, mode="once", scale_mode="cover",
                cb=None, max_age_s=cams.PREFETCH_MAX_AGE_S, ha_state=st,
            )

    def activate(self, snap):
        """A kamerák oldala megjelent: a sor folytatódik, a 30 mp-nél régebbiek újra sorba kerülnek."""
        self.sync_credentials()
        self._sync_states(snap)
        self._active = True
        self._playing.clear()
        self._was_playing.clear()
        self.update(snap)
        cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
        for eid in self.order:
            st_name = (self._items.get(eid) or {}).get("state", "")
            self.hub.subscribe(
                eid, GRID_CONSUMER, cw, ch, mode="once", scale_mode="cover",
                cb=self._on_feed, max_age_s=cams.PREFETCH_MAX_AGE_S, ha_state=st_name,
            )
            self.hub.unsubscribe(eid, PREFETCH_CONSUMER)
            cur = self.hub.state_of(eid)
            if cur is not None and eid in self.tiles:
                self.tiles[eid].apply_feed("frame" if cur.get("frame") is not None else "status", cur)
        self.hub.requeue_if_stale(self.order, cams.PREFETCH_MAX_AGE_S)
        self._sync_stale_timer()

    def pause_page(self):
        """Másik szobára váltás nyitott Otthon ablaknál: videó, lejátszás és időzítő azonnal leáll."""
        self._active = False
        self._playing.clear()
        self._was_playing.clear()
        self._stop_stale_timer()
        self.video.stop_all(reason="pause")
        for eid, t in self.tiles.items():
            t.hide_stop_control(immediate=True)
            t.playing = False
            t.live_fresh = False
            t.started_mono = None
            t.set_video_state(False, False, keep_last=True)
            t.info_bar.queue_draw()
            if self.hub.state_of(eid) is not None:
                self.hub.set_mode(eid, GRID_CONSUMER, "once")

    def deactivate(self):
        """Ablak bezárása / takarás: nulla videó, nulla kérés, nulla időzítő, nulla kép a memóriában."""
        was = self._active
        self._active = False
        self._prefetched = False
        self._playing.clear()
        self._was_playing.clear()
        self._proxy_fails.clear()
        self._probed_once.clear()
        self._stop_stale_timer()
        self.video.stop_all(reason="deactivate")
        self.hub.clear_all()
        for t in self.tiles.values():
            t.clear_media()
        if was:
            self._cell = (0, 0)

    def update(self, snap):
        data = snap.get("cameras") or {"on": True, "items": [], "page": []}
        page_ids = list(data.get("page") or ())
        info_map = {it["id"]: it for it in data.get("items") or ()}
        self._items = info_map
        self.sync_credentials()
        self._sync_states(snap)

        # Eltűnt kamerák törlése
        for eid in [e for e in self.tiles if e not in page_ids]:
            t = self.tiles.pop(eid)
            self._playing.discard(eid)
            self._was_playing.discard(eid)
            self.hub.unsubscribe(eid, GRID_CONSUMER)
            self.hub.unsubscribe(eid, PREFETCH_CONSUMER)
            t.drop()

        # Új kamerák felvétele és meglévők frissítése
        for eid in page_ids:
            info = info_map[eid]
            if eid not in self.tiles:
                self.tiles[eid] = CameraTile(self, info)
            else:
                self.tiles[eid].set_info(info)

        self.order = page_ids
        self.grid.set_items([self.tiles[e] for e in page_ids])
        scrollable = len(page_ids) > 4
        self.scroll.set_policy(
            Gtk.PolicyType.NEVER,
            Gtk.PolicyType.EXTERNAL if scrollable else Gtk.PolicyType.NEVER,
        )
        dp = pth_ds.dp
        pw, ph = self.owner.pan[2], self.owner.pan[3]
        self.grid.set_viewport_size(max(1, pw - dp(pth_design.SIZE["hp_rail"])), max(1, ph - dp(62)))

        if self._active:
            cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
            modal_open = isinstance(self.owner.detail, CameraModal)
            for eid in page_ids:
                if self.hub.state_of(eid) is None:
                    mode = "live" if (eid in self._playing and not modal_open) else "once"
                    st_name = (info_map.get(eid) or {}).get("state", "")
                    self.hub.subscribe(eid, GRID_CONSUMER, cw, ch, mode=mode, scale_mode="cover",
                                       cb=self._on_feed, max_age_s=cams.PREFETCH_MAX_AGE_S, ha_state=st_name)
        elif self._prefetched and self.owner.is_open:
            cw, ch = self._cell if self._cell[0] > 0 else self._default_cell(len(page_ids))
            for eid in page_ids:
                if self.hub.state_of(eid) is None:
                    st_name = (info_map.get(eid) or {}).get("state", "")
                    self.hub.subscribe(eid, PREFETCH_CONSUMER, cw, ch, mode="once", scale_mode="cover",
                                       cb=None, max_age_s=cams.PREFETCH_MAX_AGE_S, ha_state=st_name)
        self._sync_stale_timer()

    def set_palette(self, pal):
        for t in self.tiles.values():
            t.set_palette(pal)

    def set_animations(self, on):
        for t in self.tiles.values():
            t.set_animated(on)

    def _stop_tile_play(self, eid, cw, ch):
        self._playing.discard(eid)
        t = self.tiles.get(eid)
        if t is None:
            return
        t.hide_stop_control(immediate=True)
        if self.video.is_managing(eid):
            self.video.stop(notify=False, reason="stop_tile")
        t.set_video_state(False, False, keep_last=True)
        t.playing = False
        t.live_fresh = False
        t.started_mono = None
        t.update_controls(cw, ch)
        t.info_bar.queue_draw()
        if self.hub.state_of(eid) is not None:
            self.hub.set_mode(eid, GRID_CONSUMER, "once", max_w=cw, max_h=ch, scale_mode="cover")

    def start_play(self, eid):
        if not self._active or eid not in self.tiles or isinstance(self.owner.detail, CameraModal):
            return
        t = self.tiles[eid]
        if t.powered_off or eid in self._playing:
            return
        cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
        # Egyszerre csak egy videó megy: ha másik ment, az előző megáll (utolsó kocka marad)
        for other in list(self._playing):
            self._stop_tile_play(other, cw, ch)
        self._playing.add(eid)
        t.playing = True
        t.live_fresh = False
        t.started_mono = time.monotonic()
        t.update_controls(cw, ch)
        t.set_video_state(False, True)
        self.video.start(
            eid, t.features, self._on_video_event,
            max_w=cw, max_h=ch, scale_mode="cover", stream_type=t.stream_type,
        )
        self._sync_stale_timer()

    def stop_play(self, eid):
        if not self._active or eid not in self.tiles or isinstance(self.owner.detail, CameraModal):
            return
        if eid not in self._playing:
            return
        cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
        self._stop_tile_play(eid, cw, ch)
        self._sync_stale_timer()

    def toggle_play(self, eid):
        if not self._active or eid not in self.tiles or isinstance(self.owner.detail, CameraModal):
            return
        if eid in self._playing:
            self.stop_play(eid)
        else:
            self.start_play(eid)

    def _on_video_event(self, ev, eid, paintable, info):
        """A közös videóvezérlő eseményei (rács vagy nyitott nagy ablak)."""
        if ev == "before_stop":
            keep = info not in ("deactivate", "powered_off")
            modal = self.owner.detail if isinstance(self.owner.detail, CameraModal) else None
            if modal is not None and modal.eid == eid:
                modal.on_video_before_stop(keep_last=keep)
            t = self.tiles.get(eid)
            if t is not None and t.view.has_paintable():
                if keep:
                    lfw = self.video.last_frame_wall()
                    if lfw is not None:
                        t.last_ok_wall = lfw
                        t.last_ok_mono = time.monotonic()
                t.set_video_state(False, False, keep_last=keep)
            return
        if not self._active:
            return
        modal = self.owner.detail if isinstance(self.owner.detail, CameraModal) else None
        if modal is not None and modal.eid == eid:
            modal.apply_video_event(ev, paintable, info)
            return
        t = self.tiles.get(eid)
        if t is None:
            return
        cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
        if ev in ("loading", "retrying"):
            t.set_video_state(False, True, keep_last=True)
        elif ev == "first_frame":
            if info:
                sw = info.get("src_width") or info.get("width")
                sh = info.get("src_height") or info.get("height")
                if sw and sh:
                    t.aspect = cams.clamp_aspect(sw, sh)
            t.last_ok_wall = time.time()
            t.last_ok_mono = time.monotonic()
            t.live_fresh = True
            t.error = None
            t.set_video_state(True, False, paintable=paintable, fade=True)
            if self.hub.state_of(eid) is not None:
                self.hub.set_mode(eid, GRID_CONSUMER, "once", max_w=cw, max_h=ch, scale_mode="cover")
        elif ev == "live":
            t.last_ok_wall = time.time()
            t.last_ok_mono = time.monotonic()
            t.live_fresh = True
            t.error = None
            t.info_bar.queue_draw()
        elif ev == "give_up":
            self._playing.discard(eid)
            t.playing = False
            t.live_fresh = False
            t.started_mono = None
            t.set_video_state(False, False, keep_last=True)
            t.view.set_opacity(0.42 if t.powered_off else 1.0)
            t.update_controls(cw, ch)
            t.info_bar.queue_draw()
            self._sync_stale_timer()
        elif ev == "fallback":
            t.set_video_state(False, False, keep_last=True)
            if eid in self._playing:
                self.hub.set_mode(eid, GRID_CONSUMER, "live", max_w=cw, max_h=ch, scale_mode="cover")
        elif ev == "stopped":
            t.set_video_state(False, False, keep_last=True)

    def open_modal(self, eid):
        if not self._active or eid not in self.tiles or not self.owner._can_open():
            return
        rect = self.tile_rect(eid)
        if rect is None:
            return
        cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
        live_same = (self.video.active_eid() == eid and self.video.paintable() is not None)
        handover_p = self.video.paintable() if live_same else None
        handover_stats = self.video.stats() if live_same else None
        self._was_playing = set(self._playing)
        for pid in list(self._playing):
            t = self.tiles.get(pid)
            if pid != eid or not live_same:
                if self.video.active_eid() == pid:
                    self.video.stop(notify=False, reason="open_other")
            if t is not None:
                t.set_video_state(False, False, keep_last=True)
                t.playing = False
                t.live_fresh = False
                t.started_mono = None
                t.update_controls(cw, ch)
                t.info_bar.queue_draw()
            if self.hub.state_of(pid) is not None:
                self.hub.set_mode(pid, GRID_CONSUMER, "once", max_w=cw, max_h=ch, scale_mode="cover")
        self._playing.clear()
        self.owner.open_camera_modal(eid, rect, handover_p=handover_p, handover_stats=handover_stats)

    def resume_after_modal(self, return_eid=None, return_paintable=None):
        """A nagy ablak zárása után ha ugyanaz a kamera ment, újraindítás nélkül visszakerül a rácsba."""
        if not self._active:
            self._was_playing.clear()
            if self.video.active_eid() is not None:
                self.video.stop(notify=False, reason="close_modal")
            return
        cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
        restore = [e for e in self._was_playing if e in self.tiles]
        self._was_playing.clear()
        keep_eid = return_eid if (return_eid in restore and return_paintable is not None and self.video.active_eid() == return_eid) else None
        if keep_eid is not None:
            t = self.tiles[keep_eid]
            if not t.powered_off:
                self._playing.add(keep_eid)
                t.playing = True
                t.last_ok_wall = time.time()
                t.last_ok_mono = time.monotonic()
                t.live_fresh = True
                t.update_controls(cw, ch)
                t.set_video_state(True, False, paintable=return_paintable, fade=False)
                self.video.start(
                    keep_eid, t.features, self._on_video_event,
                    max_w=cw, max_h=ch, scale_mode="cover", stream_type=t.stream_type,
                )
                self._sync_stale_timer()
                return
        if self.video.active_eid() is not None or self.video.pending_eid() is not None:
            self.video.stop(notify=False, reason="close_modal")
        for eid in restore[:1]:
            t = self.tiles[eid]
            if t.powered_off:
                continue
            self._playing.add(eid)
            t.playing = True
            t.live_fresh = False
            t.started_mono = time.monotonic()
            t.update_controls(cw, ch)
            t.set_video_state(False, True)
            self.video.start(
                eid, t.features, self._on_video_event,
                max_w=cw, max_h=ch, scale_mode="cover", stream_type=t.stream_type,
            )
        self._sync_stale_timer()

    def tile_rect(self, eid):
        t = self.tiles.get(eid)
        if t is None:
            return None
        ok, r = t.widget.compute_bounds(self.owner.scene)
        return (r.get_x(), r.get_y(), r.get_width(), r.get_height()) if ok else None

    def _on_hls_probe_frame(self, eid, frame):
        if not self._active or eid not in self.tiles:
            return
        t = self.tiles[eid]
        if t.video_active or t.powered_off:
            return
        t.aspect = frame.aspect
        t.last_ok_wall = frame.wall_time
        t.last_ok_mono = frame.mono_time
        t.error = None
        t.has_frame = True
        t.view.set_frame(frame)
        t.info_bar.queue_draw()

    def _on_feed(self, eid, event, state):
        if not self._active:
            return
        t = self.tiles.get(eid)
        if t is None:
            return
        t.apply_feed(event, state)
        if event == "frame" and state.get("frame") is not None:
            self._proxy_fails[eid] = 0
        elif event == "status" and state.get("error") and not state.get("fetching"):
            n = self._proxy_fails[eid] = self._proxy_fails.get(eid, 0) + 1
            busy = bool(self._playing) or isinstance(self.owner.detail, CameraModal)
            st_name = (self._items.get(eid) or {}).get("state", "")
            if (eid not in self._probed_once
                    and not t.has_frame
                    and not t.powered_off
                    and cams.should_probe_hls_frame(n, t.features, busy, ha_state=st_name, stream_type=t.stream_type)):
                self._probed_once.add(eid)
                cw, ch = self._cell if self._cell[0] > 0 else self._default_cell()
                self.video.probe_hls_frame(
                    eid, cw, ch,
                    on_frame=self._on_hls_probe_frame,
                    on_done=lambda *_a: None,
                )

    def _sync_stale_timer(self):
        need = self._active and (bool(self._playing) or isinstance(self.owner.detail, CameraModal))
        if need and not self._stale_src:
            self._stale_src = GLib.timeout_add(1000, self._on_stale_tick)
        elif not need and self._stale_src:
            self._stop_stale_timer()

    def _stop_stale_timer(self):
        if self._stale_src:
            GLib.source_remove(self._stale_src)
            self._stale_src = 0

    def _on_stale_tick(self):
        if not self._active:
            self._stale_src = 0
            return False
        modal = self.owner.detail if isinstance(self.owner.detail, CameraModal) else None
        if not self._playing and modal is None:
            self._stale_src = 0
            return False
        for eid in self._playing:
            t = self.tiles.get(eid)
            if t is not None:
                t.info_bar.queue_draw()
        if modal is not None:
            modal.tick_status()
        return True

    def is_playing_any(self):
        return bool(self._playing) or self.video.active_eid() is not None or isinstance(self.owner.detail, CameraModal)

    def is_fullscreen(self):
        return isinstance(self.owner.detail, CameraModal) and self.owner.detail.fullscreen


# ------------------------------------------------------------------ nagy ablak és teljes képernyő
class CameraModal(home_detail.Card):
    """Egy kamera nagy ablakja (és belőle simán a teljes képernyő)."""

    corner = pth_design.SIZE["hp_tile_radius"]
    full_layer = True

    def __init__(self, owner, page, eid, rect, handover_p=None, handover_stats=None):
        self.page = page
        self.eid = eid
        self.info = dict(page._items.get(eid) or {"id": eid, "key": eid, "name": ""})
        self.aspect = page.tiles[eid].aspect if eid in page.tiles else cams.ASPECT_DEFAULT
        self.video_active = False
        self.video_fallback = False
        self._handover_p = handover_p
        self._handover_stats = handover_stats
        self.fullscreen = False
        self.fs_e = 0.0
        self._fs_controls_shown = True
        self._fs_ctrl_alpha = 1.0
        self._fs_ctrl_from = 1.0
        self._fs_ctrl_to = 1.0
        self._fs_ctrl_t0 = None
        self._head_fade = 1.0
        self._head_fade_t0 = None
        self._fs_hide_src = 0
        self._timer_src = 0
        self._drag_dx = 0.0
        self._last_state = None
        self._status_sig = None

        modal_place = self._compute_modal_place(owner)
        super().__init__(owner, eid, rect, modal_place)
        self._modal_place = modal_place
        self._vis = self._state_tile()
        self._tw_from = self._vis
        self._tw_to = self._vis
        self._tw_t0 = None
        self._tw_dur = home_detail.OPEN_S
        self._tw_mode = None
        self._tw_e_from = 0.0
        self._tw_e_to = 0.0
        self._build()
        self._sync_from_grid(eid)
        self._start_media(eid, handover_p=self._handover_p, handover_stats=self._handover_stats)
        self._handover_p = None
        self._handover_stats = None
        self._update_header()
        self._sync_timer_chip()

    def _bar_top(self):
        return float(self.owner.size[1] - pth_ds.dp(pth_design.SIZE["wb_height"]))

    def _state_tile(self):
        tx, ty, tw, th = self.tile
        return (
            float(tx), float(ty), float(tw), float(th),
            float(pth_ds.dp(self.corner)),
            0.0, self._bar_top(),
            0.0, 0.0, 1.0, 0.0,
        )

    def _state_modal(self):
        mx, my, mw, mh = self._modal_place
        return (
            float(mx), float(my), float(mw), float(mh),
            float(pth_ds.dp(pth_design.SIZE["hp_radius"])),
            home_detail.DIM[3], self._bar_top(),
            1.0, 0.0, 1.0, 1.0,
        )

    def _state_fs(self):
        sw, sh = self.owner.size
        return (
            0.0, 0.0, float(sw), float(sh),
            0.0,
            1.0, float(sh),
            0.0, 1.0 if self._fs_controls_shown else 0.0, 0.0, 1.0,
        )

    def _cur_visual(self):
        return self._vis

    def _start_tween(self, target, dur, mode, e_to):
        self._tw_from = self._cur_visual()
        self._tw_to = target
        self._tw_t0 = None
        self._tw_dur = max(0.01, float(dur))
        self._tw_mode = mode
        self._tw_e_from = self.e
        self._tw_e_to = float(e_to)
        if not self.owner._animated():
            self._vis = target
            self.e = float(e_to)
            self.fs_e = 1.0 if self.fullscreen else 0.0
            self._tw_mode = None
            self._on_tween_done(mode)
            self.owner.scene.queue_draw()
            return
        self.owner.start_tick()

    def _on_tween_done(self, mode):
        if mode == "fs_in":
            self.header.set_visible(False)
            self.fs_controls.set_visible(True)
            self._fs_ctrl_from = 0.0 if self.owner._animated() else 1.0
            self._fs_ctrl_to = 1.0 if self._fs_controls_shown else 0.0
            self._fs_ctrl_alpha = self._fs_ctrl_from
            self._fs_ctrl_t0 = None
            self.fs_controls.set_opacity(self._fs_ctrl_alpha)
            if self.owner._animated() and self._fs_ctrl_alpha != self._fs_ctrl_to:
                self.owner.start_tick()
        elif mode == "fs_out":
            self.fs_controls.set_visible(False)
            self.fs_timer.set_visible(False)
            self.header.set_visible(True)
            self._head_fade = 0.0 if self.owner._animated() else 1.0
            self._head_fade_t0 = None
            self.header.set_opacity(self._head_fade)
            if self.owner._animated() and self._head_fade < 1.0:
                self.owner.start_tick()
        elif mode == "open":
            self.header.set_visible(True)
            self._head_fade = 1.0
            self.header.set_opacity(1.0)
            self.fs_controls.set_visible(False)

    def go(self, to):
        super().go(to)
        if to > 0.5:
            self._start_tween(self._state_modal(), home_detail.OPEN_S, "open", 1.0)
        else:
            self._start_tween(self._state_tile(), home_detail.CLOSE_S, "close", 0.0)

    def _compute_modal_place(self, owner):
        sw, sh = owner.size
        dp = pth_ds.dp
        bar_h = dp(pth_design.SIZE["wb_height"])
        margin = dp(cams.MODAL_MARGIN_DP)
        head_h = dp(cams.MODAL_HEAD_DP)
        min_w = dp(320)
        x, y, cw, ch, _iw, _ih = cams.modal_rect(sw, sh, bar_h, margin, head_h, self.aspect, min_w=min_w)
        return x, y, cw, ch

    def _build(self):
        dp = pth_ds.dp
        self.view = FrameView(mode="contain", radius_dp=0)
        self.view.animated = self.owner._animated()

        # Fejléc: név és állapot egy alapvonalon; jobb oldalon három azonos méretű és közű gomb
        ov = pth_design.CAM_OVERLAY
        self.title_lbl = pth_ds.label(self.info.get("name", ""), ("ds-cam-title",), ellipsize=False,
                                      valign=Gtk.Align.BASELINE)
        self.title_lbl.set_ellipsize(Pango.EllipsizeMode.END)  # csak ha valóban szűk (pl. álló ablak)
        self.title_lbl.set_max_width_chars(32)
        self.status_dot = Gtk.Box(css_classes=["ds-cam-dot"], valign=Gtk.Align.CENTER)
        self.status_lbl = pth_ds.label("", ("ds-cam-status",), ellipsize=False, valign=Gtk.Align.BASELINE)
        status_box = Gtk.Box(spacing=dp(6), valign=Gtk.Align.BASELINE)
        status_box.set_baseline_position(Gtk.BaselinePosition.CENTER)
        status_box.append(self.status_dot)
        status_box.append(self.status_lbl)

        left = Gtk.Box(spacing=dp(12), hexpand=True, valign=Gtk.Align.CENTER)
        left.set_baseline_position(Gtk.BaselinePosition.CENTER)
        left.append(self.title_lbl)
        left.append(status_box)

        self.icons = {}
        tools = Gtk.Box(spacing=dp(ov["head_gap"]), valign=Gtk.Align.CENTER)
        for name, icon, a11y, fn in (
            ("hide", "ha_hide", "Elrejtés", self._hide),
            ("fs", "win_fullscreen", "Teljes képernyő", self.enter_fullscreen),
            ("x", "nav_close", "Bezárás", self.owner.close_detail),
        ):
            ic = self.icons[name] = pth_ds.Icon(icon, size_dp=ov["head_icon"])
            ic.widget.set_halign(Gtk.Align.CENTER)
            ic.widget.set_valign(Gtk.Align.CENTER)
            b = Gtk.Button(css_classes=["ds-cam-head-btn"], child=ic.widget, valign=Gtk.Align.CENTER)
            b.update_property([Gtk.AccessibleProperty.LABEL], [a11y])
            b.connect("clicked", lambda _b, fn=fn: self.closing or fn())
            tools.append(b)

        self.header = Gtk.Box(css_classes=["ds-cam-head"], spacing=dp(8), valign=Gtk.Align.START)
        self.header.set_size_request(-1, dp(cams.MODAL_HEAD_DP))
        self.header.append(left)
        self.header.append(tools)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        body.append(self.header)
        body.append(self.view)

        # Teljes képernyős vezérlők (koppintásra megjelennek, 3 mp után elhalványulnak)
        self.fs_exit_icon = pth_ds.Icon("win_restore", size_dp=ov["icon"])
        self.fs_exit_icon.widget.set_halign(Gtk.Align.CENTER)
        self.fs_exit_icon.widget.set_valign(Gtk.Align.CENTER)
        self.fs_exit_btn = Gtk.Button(
            css_classes=["ds-cam-ov-btn", "ds-cam-fs-btn"], child=self.fs_exit_icon.widget,
        )
        self.fs_exit_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Kilépés a teljes képernyőből"])
        self.fs_exit_btn.connect("clicked", lambda *_: self.closing or self.exit_fullscreen())
        self.fs_x_icon = pth_ds.Icon("nav_close", size_dp=ov["icon"])
        self.fs_x_icon.widget.set_halign(Gtk.Align.CENTER)
        self.fs_x_icon.widget.set_valign(Gtk.Align.CENTER)
        self.fs_x_btn = Gtk.Button(
            css_classes=["ds-cam-ov-btn", "ds-cam-fs-btn"], child=self.fs_x_icon.widget,
        )
        self.fs_x_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Bezárás"])
        self.fs_x_btn.connect("clicked", lambda *_: self.closing or self.owner.close_detail())

        self.fs_controls = Gtk.Box(
            spacing=dp(ov["gap"]), halign=Gtk.Align.END, valign=Gtk.Align.START,
            css_classes=["ds-cam-fs-bar"],
        )
        self.fs_controls.append(self.fs_exit_btn)
        self.fs_controls.append(self.fs_x_btn)
        self.fs_controls.set_visible(False)

        # Futó időzítő jelzése teljes képernyőn (csak ha valóban jár időzítő)
        self.fs_timer_lbl = pth_ds.label("", ("ds-cam-fs-timer-lbl",), ellipsize=False)
        self.fs_timer = Gtk.Box(
            css_classes=["ds-cam-ov-pill", "ds-cam-fs-timer"], halign=Gtk.Align.START, valign=Gtk.Align.START,
        )
        self.fs_timer.append(self.fs_timer_lbl)
        self.fs_timer.set_visible(False)

        self.card = Gtk.Overlay(child=body, css_classes=["ds-cam-modal"])
        self.card.add_overlay(self.fs_controls)
        self.card.add_overlay(self.fs_timer)

        # Vízszintes lapozás kamerák közt (nagy ablakban és teljes képernyőn)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.card.add_controller(drag)

        # Teljes képernyőn koppintásra előjönnek / újraindul a 3 mp-es elhalványulás
        tap = Gtk.GestureClick()
        tap.connect("released", self._on_tap)
        self.card.add_controller(tap)

        self.set_palette(self.pal)

    def _sync_from_grid(self, eid):
        t = self.page.tiles.get(eid)
        if t is not None:
            self.aspect = t.aspect
        st = self.page.hub.state_of(eid)
        if st is not None:
            self._last_state = st
            self.aspect = st.get("aspect", self.aspect)
            if st.get("frame") is not None:
                self.view.set_frame(st["frame"])
        self._relayout_modal()

    def _target_video_size(self):
        sw, sh = self.owner.size
        if self.fullscreen:
            return max(2, int(sw)), max(2, int(sh))
        mw = min(sw, self._modal_place[2])
        mh = min(sh, max(2, self._modal_place[3] - pth_ds.dp(cams.MODAL_HEAD_DP)))
        return max(2, int(mw)), max(2, int(mh))

    def _start_media(self, eid, handover_p=None, handover_stats=None):
        """Élő videó átvétele újraindítás nélkül, vagy új indítása; hiba esetén frissülő állókép."""
        self.video_active = False
        self.video_fallback = False
        info = self.info or {}
        if info.get("state") == "unavailable" and (self._last_state or {}).get("powered_off"):
            self._subscribe(eid)
            return
        stype = str(info.get("stream_type") or "")
        mw, mh = self._target_video_size()
        if handover_p is not None and self.page.video.active_eid() == eid:
            self.video_active = bool(self.page.video.is_live_fresh(eid))
            if handover_stats:
                sw = handover_stats.get("src_width") or handover_stats.get("width")
                sh = handover_stats.get("src_height") or handover_stats.get("height")
                if sw and sh:
                    self.aspect = cams.clamp_aspect(sw, sh)
                    self._relayout_modal()
                    mw, mh = self._target_video_size()
            self.view.set_paintable(handover_p, fade=False)
            self.page.video.start(
                eid, int(info.get("features") or 0), self.page._on_video_event,
                max_w=mw, max_h=mh, scale_mode="contain", stream_type=stype,
            )
            return
        self.page.video.start(
            eid, int(info.get("features") or 0), self.page._on_video_event,
            max_w=mw, max_h=mh, scale_mode="contain", stream_type=stype,
        )

    def on_video_before_stop(self, keep_last=True):
        """A csővezeték lezárása előtt az utolsó kocka mentése és a paintable leválasztása."""
        self.video_active = False
        if self.view.has_paintable():
            self.view.clear_paintable(keep_last=keep_last)

    def apply_video_event(self, ev, paintable, info):
        if self.closing:
            return
        if ev == "first_frame":
            self.video_active = True
            self.video_fallback = False
            self.page.hub.unsubscribe(self.eid, MODAL_CONSUMER)
            if info:
                sw = info.get("src_width") or info.get("width")
                sh = info.get("src_height") or info.get("height")
                if sw and sh:
                    asp = cams.clamp_aspect(sw, sh)
                    if abs(asp - self.aspect) > 0.01:
                        self.aspect = asp
                        self._relayout_modal()
                        mw, mh = self._target_video_size()
                        self.page.video.set_output_size(mw, mh, scale_mode="contain")
            self.view.set_paintable(paintable, fade=True)
            self._update_header()
        elif ev == "live":
            self.video_active = True
            self._update_header()
        elif ev == "retrying":
            self.video_active = False
            self.view.clear_paintable(keep_last=True)
            self._update_header()
        elif ev in ("fallback", "give_up"):
            self.video_active = False
            self.view.clear_paintable(keep_last=True)
            if not self.video_fallback:
                self.video_fallback = True
                self._subscribe(self.eid)
            self._update_header()
        elif ev == "stopped":
            self.video_active = False
            self.view.clear_paintable(keep_last=True)
            self._update_header()

    def _subscribe(self, eid):
        sw, sh = self.owner.size
        if self.fullscreen:
            mw, mh = sw, sh
        else:
            mw, mh = self._modal_place[2], max(1, self._modal_place[3] - pth_ds.dp(cams.MODAL_HEAD_DP))
        self.page.hub.subscribe(eid, MODAL_CONSUMER, mw, mh, mode="live", scale_mode="contain", cb=self._on_feed)

    def _relayout_modal(self):
        new_modal = self._compute_modal_place(self.owner)
        if new_modal != self._modal_place:
            self._modal_place = new_modal
            if not self.fullscreen and self.fs_e <= 0.0:
                self.place = new_modal
                self.owner.scene.queue_allocate()

    def _on_feed(self, eid, event, state):
        if self.closing or eid != self.eid or state is None:
            return
        self._last_state = state
        asp = state.get("aspect", self.aspect)
        if abs(asp - self.aspect) > 0.01:
            self.aspect = asp
            self._relayout_modal()
        fr = state.get("frame")
        if fr is not None and (event == "frame" or not self.view.has_frame()):
            self.view.set_frame(fr)
        self._update_header()

    def _update_header(self):
        self.title_lbl.set_label(self.info.get("name", ""))
        st = self._last_state or {}
        powered_off = bool(st.get("powered_off"))
        self.view.set_opacity(0.42 if powered_off else 1.0)
        v_live = self.video_active and self.page.video.is_live_fresh(self.eid)
        if v_live:
            text, kind = "Élő", "live"
        else:
            text, kind = cams.status_text(
                playing=True,
                has_frame=(st.get("frame") is not None or self.view.has_frame()),
                last_ok_wall=st.get("last_ok_wall"),
                last_ok_mono=st.get("last_ok_mono"),
                live_fresh=bool(st.get("live_fresh")),
                error=st.get("error"),
                now_mono=time.monotonic(),
                started_mono=st.get("started_mono"),
                powered_off=powered_off,
                stale_same=bool(st.get("stale_same")),
            )
        sig = (text, kind)
        if sig == self._status_sig:
            return
        self._status_sig = sig
        self.status_lbl.set_label(text)
        self.status_lbl.set_visible(bool(text))
        show_dot = kind in ("live", "stale")
        self.status_dot.set_visible(show_dot)
        pth_ds.set_class(self.status_dot, "is-stale", kind == "stale")
        pth_ds.set_class(self.status_lbl, "is-live", kind == "live")
        pth_ds.set_class(self.status_lbl, "is-stale", kind == "stale")

    def tick_status(self):
        self._update_header()

    def set_palette(self, pal):
        self.pal = pal
        self.view.set_bg("#000000" if self.fullscreen else pal["sheet"])
        for ic in self.icons.values():
            ic.set_color(pal["fg"])
        ov_fg = pth_design.CAM_OVERLAY["fg"]
        self.fs_exit_icon.set_color(ov_fg)
        self.fs_x_icon.set_color(ov_fg)

    def refresh(self, snap):
        """Új pillanatkép; hamis, ha a kamera eltűnt."""
        data = snap.get("cameras") or {"on": True, "items": [], "page": []}
        page_ids = data.get("page") or []
        if self.eid not in page_ids:
            return False
        info = next((it for it in data.get("items") or () if it["id"] == self.eid), None)
        if info is not None:
            self.info = dict(info)
            self._update_header()
        return True

    def color(self):
        return _rgba(self.pal["plate"])

    def resize_for_screen(self):
        self._modal_place = self._compute_modal_place(self.owner)
        sw, sh = self.owner.size
        self.place = (0, 0, sw, sh) if self.fullscreen else self._modal_place
        if self._tw_mode is None and not self.closing:
            self._vis = self._state_fs() if self.fullscreen else self._state_modal()
        if not self.closing:
            mw, mh = self._target_video_size()
            if self.page.video.active_eid() == self.eid:
                self.page.video.set_output_size(mw, mh, scale_mode="contain")
            if self.video_fallback or not self.video_active:
                self.page.hub.set_mode(self.eid, MODAL_CONSUMER, "live", max_w=mw, max_h=mh, scale_mode="contain")
        self.owner.scene.queue_allocate()

    # ------------------------------------------------------------------ műveletek
    def _hide(self):
        key = self.info.get("key")
        if key:
            self.owner.ha.set_camera_visible(key, False)
            self.owner.app.show_toast("Kamera elrejtve. Az Eszközök lapon visszahozható", "ha_hide")
        self.owner.close_detail()

    def _switch_camera(self, delta):
        order = self.page.order
        if len(order) < 2 or self.eid not in order:
            return
        idx = (order.index(self.eid) + delta) % len(order)
        new_id = order[idx]
        if new_id == self.eid:
            return
        self.page.hub.unsubscribe(self.eid, MODAL_CONSUMER)
        self.page.video.stop(notify=False, reason="switch_modal")
        self.eid = new_id
        self.key = new_id
        self.info = dict(self.page._items.get(new_id) or {"id": new_id, "key": new_id, "name": ""})
        self.tile = self.page.tile_rect(new_id) or self.tile
        self._status_sig = None
        self.video_active = False
        self.video_fallback = False
        self.view.clear()
        self._last_state = None
        self._sync_from_grid(new_id)
        self._start_media(new_id)
        self._update_header()
        self.owner.scene.queue_draw()

    def _drag_begin(self, _g, _x, _y):
        self._drag_dx = 0.0

    def _drag_update(self, _g, dx, dy):
        self._drag_dx = dx if abs(dx) > 1.4 * abs(dy) else 0.0

    def _drag_end(self, _g, dx, dy):
        if self.closing or abs(dx) < max(48, pth_ds.dp(SWIPE_MIN_DP)) or abs(dx) <= 1.4 * abs(dy):
            self._drag_dx = 0.0
            return
        self._drag_dx = dx
        self._switch_camera(1 if dx < 0 else -1)

    def _on_tap(self, _g, _n, _x, _y):
        if abs(self._drag_dx) > 10.0:
            self._drag_dx = 0.0
            return
        if self.fullscreen and not self.closing:
            self._show_fs_controls()

    # ------------------------------------------------------------------ teljes képernyő
    def enter_fullscreen(self):
        if self.fullscreen or self.closing:
            return
        self.fullscreen = True
        self.header.set_visible(False)
        self.fs_controls.set_visible(False)
        self.view.set_bg("#000000")
        self.place = (0, 0, *self.owner.size)
        self.owner.scene.queue_allocate()
        self.owner.sync_region()
        self._show_fs_controls()
        self._sync_timer_chip()
        sw, sh = self.owner.size
        if self.page.video.active_eid() == self.eid:
            self.page.video.set_output_size(sw, sh, scale_mode="contain")
        if self.video_fallback or not self.video_active:
            self.page.hub.set_mode(self.eid, MODAL_CONSUMER, "live", max_w=sw, max_h=sh, scale_mode="contain")
        self._start_tween(self._state_fs(), home_detail.OPEN_S, "fs_in", 1.0)

    def exit_fullscreen(self):
        if not self.fullscreen or self.closing:
            return
        self.fullscreen = False
        self._cancel_fs_hide()
        self.fs_controls.set_visible(False)
        self.fs_timer.set_visible(False)
        self._stop_timer_chip()
        self.header.set_visible(False)
        self.view.set_bg(self.pal["sheet"])
        self.place = self._modal_place
        self.owner.scene.queue_allocate()
        self.owner.sync_region()
        mw, mh = self._target_video_size()
        if self.page.video.active_eid() == self.eid:
            self.page.video.set_output_size(mw, mh, scale_mode="contain")
        if self.video_fallback or not self.video_active:
            self.page.hub.set_mode(self.eid, MODAL_CONSUMER, "live", max_w=mw, max_h=mh, scale_mode="contain")
        self._start_tween(self._state_modal(), home_detail.CLOSE_S, "fs_out", 1.0)

    def handle_back(self):
        """Vissza teljes képernyőből → nagy ablak; nagy ablakból → rács."""
        if self.fullscreen:
            self.exit_fullscreen()
            return True
        self.owner.close_detail()
        return True

    def _show_fs_controls(self):
        self._cancel_fs_hide()
        self._fs_controls_shown = True
        self._fs_ctrl_to = 1.0
        self.fs_controls.set_can_target(True)
        if self._tw_mode is None:
            self.fs_controls.set_visible(True)
            if self.owner._animated():
                self._fs_ctrl_from = self._fs_ctrl_alpha
                self._fs_ctrl_t0 = None
                self.owner.start_tick()
            else:
                self._fs_ctrl_alpha = 1.0
                self.fs_controls.set_opacity(1.0)
        self._fs_hide_src = GLib.timeout_add(int(cams.FS_HIDE_S * 1000), self._fade_fs_controls)

    def _fade_fs_controls(self):
        self._fs_hide_src = 0
        if self.fullscreen and not self.closing:
            self._fs_controls_shown = False
            self._fs_ctrl_to = 0.0
            self.fs_controls.set_can_target(False)
            if self.owner._animated() and self._tw_mode is None:
                self._fs_ctrl_from = self._fs_ctrl_alpha
                self._fs_ctrl_t0 = None
                self.owner.start_tick()
            else:
                self._fs_ctrl_alpha = 0.0
                self.fs_controls.set_opacity(0.0)
        return False

    def _cancel_fs_hide(self):
        if self._fs_hide_src:
            GLib.source_remove(self._fs_hide_src)
            self._fs_hide_src = 0

    def _sync_timer_chip(self):
        app = self.owner.app
        end = getattr(app, "timer_end", None)
        if self.fullscreen and end is not None and not self.closing:
            self._update_timer_chip()
            if not self._timer_src:
                self._timer_src = GLib.timeout_add(1000, self._update_timer_chip)
        else:
            self.fs_timer.set_visible(False)
            self._stop_timer_chip()

    def _update_timer_chip(self):
        app = self.owner.app
        end = getattr(app, "timer_end", None)
        if not self.fullscreen or end is None or self.closing:
            self.fs_timer.set_visible(False)
            self._timer_src = 0
            return False
        cd = getattr(app, "countdown", None)
        left = cd.left() if cd is not None and getattr(cd, "end", None) is not None else (end.timestamp() - time.time())
        self.fs_timer_lbl.set_label(pth_countdown.clock_text(max(0.0, left)))
        self.fs_timer.set_visible(True)
        return True

    def _stop_timer_chip(self):
        if self._timer_src:
            GLib.source_remove(self._timer_src)
            self._timer_src = 0

    # ------------------------------------------------------------------ mozgás és rajz
    def step(self, now):
        busy = False
        if self._tw_mode is not None:
            if self._tw_t0 is None:
                self._tw_t0 = now
            p = (now - self._tw_t0) / self._tw_dur
            k = 1.0 if p >= 1.0 else ease_out_cubic_bezier(p)
            self._vis = tuple(lerp(a, b, k) for a, b in zip(self._tw_from, self._tw_to, strict=True))
            self.e = self._tw_e_to if p >= 1.0 else lerp(self._tw_e_from, self._tw_e_to, k)
            self.fs_e = 1.0 - self._vis[9]
            if p >= 1.0:
                mode = self._tw_mode
                self._vis = self._tw_to
                self._tw_mode = None
                self._on_tween_done(mode)
            else:
                busy = True
        if self._tw_mode is None and not self.closing:
            if self.fullscreen and self._fs_ctrl_alpha != self._fs_ctrl_to:
                if self._fs_ctrl_t0 is None:
                    self._fs_ctrl_t0 = now
                p = (now - self._fs_ctrl_t0) / CTRL_FADE_S
                self._fs_ctrl_alpha = self._fs_ctrl_to if p >= 1.0 else lerp(
                    self._fs_ctrl_from, self._fs_ctrl_to, ease_out_cubic_bezier(p)
                )
                self.fs_controls.set_opacity(self._fs_ctrl_alpha)
                if self._fs_ctrl_alpha != self._fs_ctrl_to:
                    busy = True
            elif not self.fullscreen and self._head_fade < 1.0:
                if self._head_fade_t0 is None:
                    self._head_fade_t0 = now
                p = (now - self._head_fade_t0) / CTRL_FADE_S
                self._head_fade = 1.0 if p >= 1.0 else ease_out_cubic_bezier(p)
                self.header.set_opacity(self._head_fade)
                if self._head_fade < 1.0:
                    busy = True
        return busy

    def draw(self, snap, scene, width, bar_top, alpha):
        x, y, w, h, r, scrim_a, scrim_h, head_a, _fs_ui_a, sheet_mix, contain_mix = self._vis
        if alpha < 1.0:
            snap.push_opacity(alpha)
        # Sötétítés: nagy ablaknál csak a sáv fölött, teljes képernyőnél az egész kijelzőn
        snap.append_color(_rgba((0, 0, 0), scrim_a), _rect(0, 0, width, scrim_h))

        settled = (self._tw_mode is None and not self.closing)
        if not settled and sheet_mix > 0.0:
            home_light.shadow(snap, "card", x, y, w, h, min(1.0, self.e) * sheet_mix)
        elif settled and not self.fullscreen:
            home_light.shadow(snap, "card", x, y, w, h, 1.0)

        sheet_bg = _rgba(self.pal["sheet"])
        bg = Gdk.RGBA()
        bg.red = lerp(0.0, sheet_bg.red, sheet_mix)
        bg.green = lerp(0.0, sheet_bg.green, sheet_mix)
        bg.blue = lerp(0.0, sheet_bg.blue, sheet_mix)
        bg.alpha = min(1.0, self.e / home_detail.FADE) if self.e > 0.0 else 0.0

        if settled:
            snap.push_rounded_clip(home_light.rounded(x, y, w, h, r))
            scene.snapshot_child(self.card, snap)
            snap.pop()
        else:
            snap.push_rounded_clip(home_light.rounded(x, y, w, h, r))
            snap.append_color(bg, _rect(x, y, w, h))
            head_h = pth_ds.dp(cams.MODAL_HEAD_DP) * head_a
            self.view.draw_in(
                snap, x, y + head_h, w, max(1.0, h - head_h),
                radius=0.0, bg=bg, contain_mix=contain_mix,
            )
            snap.pop()

        if alpha < 1.0:
            snap.pop()

    def close(self):
        # Fontos: először a mostani (akár teljes képernyős / félúton lévő) képállás marad _vis-ben!
        self._cancel_fs_hide()
        self._stop_timer_chip()
        was_fs = self.fullscreen
        self.fullscreen = False
        self.fs_controls.set_visible(False)
        self.fs_timer.set_visible(False)
        super().close()
        if was_fs:
            self.owner.sync_region()

    def drop(self):
        self._cancel_fs_hide()
        self._stop_timer_chip()
        page = self.page
        eid = self.eid
        ret_p = page.video.paintable() if (self.video_active and page.video.active_eid() == eid) else None
        self.page.hub.unsubscribe(eid, MODAL_CONSUMER)
        self.view.clear_paintable(keep_last=False)
        self.view.clear()
        self.card.unparent()
        pth_ds.free_gestures(self.card)
        vars(self).clear()
        page.resume_after_modal(return_eid=eid, return_paintable=ret_p)
