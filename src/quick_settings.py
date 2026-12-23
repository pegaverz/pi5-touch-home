#!/usr/bin/env python3
"""Pi5 Touch Home – Gyorsbeállítások központ (v0.3).

gtk4-layer-shell OVERLAY felületként nyílik az alsó sáv fölé (így nem számít ablaknak:
nem látszik az Appváltóban, nem zavarja az osztót és a waydroid-fswatch-ot, és a teljes
képernyős Android fölött is megjelenik):
  - 2 azonos szélességű/szegmensszámú főzőlap-csúszka (21 szegmens: Hangerő + Fényerő),
  - gyors csempék rendezett sorokban (WiFi, Bluetooth, Némítás, Képernyőkép, Szemkímélő, Képkeret,
    Takarítási zár),
  - feltételes „Most szól” kártya (valódi D-Bus MPRIS lejátszónál; Waydroidnál rejtve).

A GTK-független segédek közvetlenül importálhatók és unittesztelhetők.
"""
import os
import subprocess
import threading
import time

import audio as pth_audio
import design as pth_design
import display_brightness as pth_bright
import netops as pth_netops
import osk_proxy as pth_osk
import volume_popover as pth_vp

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    GLib = None
    Gtk = None
    pth_ds = None
    LS = None

BRIGHT_LO = 0
BRIGHT_HI = 100
BRIGHT_STEP = 5
SWIPE_CLOSE_DP = 72
LONG_PRESS_GUARD_S = 0.7


def clamp_brightness(val):
    return pth_bright.clamp_brightness(val)


def brightness_method_label(method):
    return pth_bright.method_label(method)


def wifi_tile_subtitle(enabled, ssid=None, signal=0):
    if not enabled:
        return "Kikapcsolva"
    if ssid:
        return str(ssid)
    return "Nincs hálózat"


def bt_tile_subtitle(powered, device_name=None):
    if not powered:
        return "Kikapcsolva"
    dev = str(device_name or "").strip()
    if dev and dev.lower() not in ("nincs csatlakoztatva", "…", "-"):
        return dev
    return "Bekapcsolva"


def night_tile_subtitle(active, kelvin=3400):
    return f"Be ({int(kelvin)} K)" if active else "Ki"


def media_subtitle(artist="", player=""):
    parts = [str(x).strip() for x in (artist, player) if str(x or "").strip()]
    return " · ".join(parts) if parts else "Média lejátszás"


def tile_rows(keys):
    """A látszó csempék sorai: legfeljebb három egy sorban, árván maradó csempe nélkül."""
    keys, rows = list(keys), []
    while keys:
        left = len(keys)
        n = 3 if left in (3, 5) and rows else min(2, left)
        rows.append(keys[:n])
        keys = keys[n:]
    return rows


def panel_halign_for_nav(nav_align):
    """A Gyorsbeállítások gomb oldalához igazítja a lebegő panelt (Bal/Közép → jobb szél)."""
    if str(nav_align or "").strip().lower() == "right":
        return "start"
    return "end"


class QuickSettingsPanel:
    """Alulról felcsúszó Gyorsbeállítások központ az alsó sáv fölé (gtk4-layer-shell)."""

    def __init__(self, launcher, wallpaper_view=None):
        self.app = launcher
        self._wp = wallpaper_view
        self.visible = False
        self.win = None
        self._layer_mode = False
        self.brightness = 100
        self.bright_method = None
        self.bright_supported = False
        self.night_supported = False
        self.night_light = False
        self.night_kelvin = pth_bright.DEFAULT_NIGHT_KELVIN
        self.wifi_enabled = True
        self.wifi_ssid = None
        self.wifi_signal = 0
        self.bt_powered = False
        self.bt_device = ""
        self.muted = False
        self.volume = 65
        self.output_label = ""
        self.media = None
        self._lp_ts = {}
        self._vol_user_ts = 0.0
        self._vol_dragging = False
        self._bright_dragging = False
        self._vol_toast_tid = 0
        self._out_loading = False
        self._swipe_dy = 0.0
        self._anim_gen = 0
        self._close_tid = 0
        self.osk_before = False       # kint volt-e a billentyűzet a panel megnyitásakor

        self.runner = pth_vp.AsyncWpctlRunner(
            on_mute_done=lambda: GLib.idle_add(self._after_mute),
        )
        self.throttler = pth_vp.VolumeThrottler(
            send_fn=self.runner.set_volume,
            interval_s=pth_vp.VOL_SEND_MS / 1000.0,
            schedule_fn=lambda ms, cb: GLib.timeout_add(ms, cb),
            cancel_fn=GLib.source_remove,
        )
        self._build()

    def _build(self):
        dp = pth_ds.dp
        S = pth_design.SIZE
        theme = self.app.current_ds_theme()
        self.win = Gtk.Window(
            application=self.app,
            title="Gyorsbeállítások",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-qs-win"],
        )
        self.win.set_hide_on_close(True)
        self.win.connect("close-request", self._on_close_req)

        if pth_ds.layer_shell_supported(LS):
            try:
                LS.init_for_window(self.win)
                LS.set_layer(self.win, LS.Layer.OVERLAY)
                for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                    LS.set_anchor(self.win, edge, True)
                LS.set_exclusive_zone(self.win, -1)
                LS.set_keyboard_mode(self.win, LS.KeyboardMode.ON_DEMAND)
                LS.set_margin(self.win, LS.Edge.BOTTOM, dp(S["wb_height"]))
                LS.set_namespace(self.win, "pi5-touch-home-qs")
                self._layer_mode = True
            except Exception:
                self._layer_mode = False

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.win.add_controller(keys)

        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            css_classes=["ds", f"ds-{theme}", "ds-modal-backdrop"],
        )
        scrim_click = Gtk.GestureClick()
        scrim_click.connect("released", self._on_scrim_click)
        self.backdrop.add_controller(scrim_click)

        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(12),
            css_classes=["ds-qs-panel"],
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
            vexpand=True,
            width_request=dp(S["qs_panel_w"]),
        )
        self.panel.set_overflow(Gtk.Overflow.HIDDEN)

        handle = Gtk.Box(
            css_classes=["ds-qs-handle"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        self.panel.append(handle)

        head = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER)
        self.title_lbl = pth_ds.label("Gyorsbeállítások", ("ds-qs-title",), xalign=0.0,
                                      hexpand=True, ellipsize=False)
        head.append(self.title_lbl)
        self.panel.append(head)

        # 1. Csúszkák: azonos 21 szegmenses sáv és azonos szélesség
        sliders_card = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
            css_classes=["ds-qs-card"],
        )

        vh, self.vol_icon, _vt, self.vol_sub, self.vol_pct = self._slider_header(
            "hang", "Hangerő", "", "65%")
        sliders_card.append(vh)
        self.vol_level = pth_ds.Level(
            pth_vp.VOL_LO, pth_vp.VOL_HI, pth_vp.VOL_STEP, self.volume,
            on_change=self._on_vol_change,
            on_drag_state=self._on_vol_drag,
            css=("ds-vol-level",),
            height_dp=S["vol_level"],
        )
        self.vol_level.widget.set_margin_top(dp(4))
        sliders_card.append(self.vol_level.widget)

        self.bright_sep = Gtk.Box(css_classes=["ds-qs-sep"])
        sliders_card.append(self.bright_sep)

        self.bright_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        bh, self.bright_icon, _bt, self.bright_sub, self.bright_pct = self._slider_header(
            "weather_sun", "Fényerő", "", "100%")
        self.bright_box.append(bh)
        self.bright_level = pth_ds.Level(
            BRIGHT_LO, BRIGHT_HI, BRIGHT_STEP, self.brightness,
            on_change=self._on_bright_change,
            on_drag_state=self._on_bright_drag,
            css=("ds-vol-level",),
            height_dp=S["vol_level"],
        )
        self.bright_level.widget.set_margin_top(dp(4))
        self.bright_box.append(self.bright_level.widget)
        sliders_card.append(self.bright_box)
        self.panel.append(sliders_card)

        # 2. Gyors csempék; a sorokat a látszó csempék száma adja (tile_rows)
        self.wifi_tile = self._make_tile(
            "wifi", "halozat", "WiFi", "Kikapcsolva",
            on_tap=self._on_wifi_tap,
            on_long=lambda: self._open_settings_cat("halozat/wifi"),
        )
        self.bt_tile = self._make_tile(
            "bt", "bluetooth", "Bluetooth", "Kikapcsolva",
            on_tap=self._on_bt_tap,
            on_long=lambda: self._open_settings_cat("halozat/bluetooth"),
        )
        self.mute_tile = self._make_tile(
            "mute", "hang_mute", "Némítás", "Ki",
            on_tap=self._on_mute_tap,
            on_long=lambda: self._open_settings_cat("hang"),
        )
        self.night_tile = self._make_tile(
            "night", "weather_moon", "Szemkímélő", "Ki",
            on_tap=self._on_night_tap,
            on_long=lambda: self._open_settings_cat("kijelzo"),
        )
        self.shot_tile = self._make_tile(
            "shot", "qs_shot", "Képernyőkép", "Mentés",
            on_tap=self._on_shot_tap,
            on_long=self._on_shot_tap,
        )
        self.clean_tile = self._make_tile(
            "clean", "qs_clean", "Takarítási zár", "30 mp",
            on_tap=self._on_clean_tap,
            on_long=lambda: self._open_settings_cat("kijelzo"),
        )
        self.frame_tile = self._make_tile(
            "frame", "qs_frame", "Képkeret", "Indítás",
            on_tap=self._on_frame_tap,
            on_long=lambda: self._open_settings_cat("megjelenes"),
        )
        self.tiles = {t["key"]: t for t in (
            self.wifi_tile, self.bt_tile, self.mute_tile, self.shot_tile, self.night_tile,
            self.frame_tile, self.clean_tile)}
        self._tile_keys = self._fit_sig = None
        self.tile_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(12))
        self.panel.append(self.tile_box)

        # 3. „Most szól” kártya (feltételes MPRIS2)
        self.media_box = Gtk.Box(
            spacing=dp(12),
            css_classes=["ds-qs-media"],
            valign=Gtk.Align.CENTER,
        )
        art = Gtk.Box(
            css_classes=["ds-qs-media-art"],
            width_request=dp(44),
            height_request=dp(44),
            hexpand=False,
            vexpand=False,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        self.media_art_icon = pth_ds.Icon("app_music", size_dp=22)
        pth_ds.center_in_frame(art, self.media_art_icon.widget)
        self.media_box.append(art)

        mtxt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2),
                       hexpand=True, valign=Gtk.Align.CENTER)
        self.media_title_lbl = pth_ds.label("", ("ds-qs-lbl",), xalign=0.0)
        self.media_sub_lbl = pth_ds.label("", ("ds-qs-sub",), xalign=0.0)
        mtxt.append(self.media_title_lbl)
        mtxt.append(self.media_sub_lbl)
        self.media_box.append(mtxt)

        mctl = Gtk.Box(spacing=dp(6), valign=Gtk.Align.CENTER)
        self.btn_prev, self.ic_prev = self._media_btn("media_prev", "Előző", lambda: self._media_action("prev"))
        self.btn_play, self.ic_play = self._media_btn("media_pause", "Lejátszás / szünet",
                                                      lambda: self._media_action("play_pause"), primary=True)
        self.btn_next, self.ic_next = self._media_btn("media_next", "Következő", lambda: self._media_action("next"))
        mctl.append(self.btn_prev)
        mctl.append(self.btn_play)
        mctl.append(self.btn_next)
        self.media_box.append(mctl)
        self.media_box.set_visible(False)
        self.panel.append(self.media_box)

        swipe = Gtk.GestureDrag()
        swipe.connect("drag-begin", self._on_swipe_begin)
        swipe.connect("drag-update", self._on_swipe_update)
        swipe.connect("drag-end", self._on_swipe_end)
        self.panel.add_controller(swipe)

        self.backdrop.append(self.panel)
        self.win.set_child(self.backdrop)
        self.win.set_visible(False)
        self._sync_ui()

    def _layout_tiles(self):
        """A csempék sorokba rendezése; csak a látszó csempék változásakor épül újra."""
        keys = [k for k in self.tiles if k != "night" or self.night_supported]
        if keys == self._tile_keys:
            return
        self._tile_keys = keys
        row = self.tile_box.get_first_child()
        while row is not None:
            nxt = row.get_next_sibling()
            pth_ds.clear_box(row)
            self.tile_box.remove(row)
            row = nxt
        for part in tile_rows(keys):
            row = Gtk.Box(spacing=pth_ds.dp(10), homogeneous=True)
            for k in part:
                row.append(self.tiles[k]["btn"])
            self.tile_box.append(row)

    def _slider_header(self, icon_name, title, sub, val_txt):
        dp = pth_ds.dp
        hb = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER)
        ic = pth_ds.Icon(icon_name, size_dp=20)
        hb.append(ic.widget)
        t_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=dp(8),
                        hexpand=True, valign=Gtk.Align.CENTER)
        t_lbl = pth_ds.label(title, ("ds-qs-lbl",), xalign=0.0, hexpand=False, ellipsize=False)
        s_lbl = pth_ds.label(sub, ("ds-qs-sub",), xalign=0.0, hexpand=True)
        s_lbl.set_visible(bool(sub))
        t_box.append(t_lbl)
        t_box.append(s_lbl)
        hb.append(t_box)
        p_lbl = pth_ds.label(val_txt, ("ds-qs-pct",), xalign=1.0,
                             ellipsize=False, valign=Gtk.Align.CENTER)
        hb.append(p_lbl)
        return hb, ic, t_lbl, s_lbl, p_lbl

    def _make_tile(self, key, icon_name, title, sub, on_tap, on_long):
        dp = pth_ds.dp
        btn = Gtk.Button(css_classes=["ds-qs-tile"], hexpand=True)
        hb = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER)
        ic = pth_ds.Icon(icon_name, size_dp=20)
        hb.append(ic.widget)
        vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(1),
                     hexpand=True, valign=Gtk.Align.CENTER)
        t_lbl = pth_ds.label(title, ("ds-qs-tile-title",), xalign=0.0)
        s_lbl = pth_ds.label(sub, ("ds-qs-tile-sub",), xalign=0.0)
        vb.append(t_lbl)
        vb.append(s_lbl)
        hb.append(vb)
        btn.set_child(hb)

        def on_click(_b):
            if (time.monotonic() - self._lp_ts.get(key, 0.0)) < LONG_PRESS_GUARD_S:
                return
            on_tap()

        def on_lp(_g, _x, _y):
            self._lp_ts[key] = time.monotonic()
            on_long()

        lp = Gtk.GestureLongPress()
        lp.connect("pressed", on_lp)
        btn.add_controller(lp)
        btn.connect("clicked", on_click)
        return {"key": key, "btn": btn, "icon": ic, "title": t_lbl, "sub": s_lbl, "state": "off"}

    def _media_btn(self, icon_name, tip, cb, primary=False):
        css = ["ds-qs-mbtn"] + (["is-play"] if primary else [])
        btn = Gtk.Button(css_classes=css, valign=Gtk.Align.CENTER)
        pth_ds.set_mouse_tooltip(self.win, btn, tip)
        ic = pth_ds.Icon(icon_name, size_dp=20)
        btn.set_child(ic.widget)
        btn.connect("clicked", lambda *_: cb())
        return btn, ic

    # ------------------------------------------------------------ témák / színek
    def _paint_colors(self):
        pal = pth_design.palette(
            self.app.current_ds_theme(),
            (self.app.settings_dict().get("display") or {}).get("accent")
            if hasattr(self.app, "settings_dict") else None,
        )
        self.vol_icon.set_color(pal["fg"])
        self.bright_icon.set_color(pal["fg"])
        for t in self.tiles.values():
            st = t["state"]
            if st == "on":
                col = pal["accent_fg"]
            elif st == "danger":
                col = pal["danger_fg"]
            else:
                col = pal["fg"]
            t["icon"].set_color(col)
        self.media_art_icon.set_color(pal["rail_mark"])
        self.ic_prev.set_color(pal["fg"])
        self.ic_next.set_color(pal["fg"])
        self.ic_play.set_color(pal["accent_fg"])

    def set_theme(self, ds_theme):
        for root in (self.win, self.backdrop):
            if root is None:
                continue
            for t in ("light", "dark"):
                pth_ds.set_class(root, f"ds-{t}", t == ds_theme)
        self._paint_colors()

    def set_animations(self, on):
        for target in (self.win, self.backdrop):
            if target is not None:
                pth_ds.set_class(target, "no-anim", not bool(on))

    def apply_nav_align(self, align=None):
        a = align if align is not None else (
            self.app.current_nav_align() if hasattr(self.app, "current_nav_align") else "left")
        side = panel_halign_for_nav(a)
        self.panel.set_halign(Gtk.Align.START if side == "start" else Gtk.Align.END)

    # ------------------------------------------------------------ UI szinkron
    def _set_tile_state(self, tile, state, sub_text, icon_name=None):
        tile["state"] = state
        pth_ds.set_class(tile["btn"], "is-on", state == "on")
        pth_ds.set_class(tile["btn"], "is-danger", state == "danger")
        tile["sub"].set_label(sub_text or "")
        tile["sub"].set_visible(bool(sub_text))
        if icon_name:
            tile["icon"].set_name(icon_name)

    def _sync_ui(self, update_sliders=True):
        v = pth_vp.clamp_volume(self.volume)
        if update_sliders and not self._vol_dragging:
            self.vol_level.set_value(v)
        self.vol_level.widget.set_opacity(0.45 if self.muted else 1.0)
        self.vol_pct.set_label("Néma" if self.muted else f"{v}%")
        self.vol_icon.set_name(pth_vp.volume_icon_name(v, self.muted))
        out_txt = str(self.output_label or "").strip()
        self.vol_sub.set_label(out_txt)
        self.vol_sub.set_visible(bool(out_txt))

        self.bright_sep.set_visible(self.bright_supported)
        self.bright_box.set_visible(self.bright_supported)
        if self.bright_supported:
            b = clamp_brightness(self.brightness)
            if update_sliders and not self._bright_dragging:
                self.bright_level.set_value(b)
            self.bright_pct.set_label(f"{b}%")
            self.bright_sub.set_label(brightness_method_label(self.bright_method))

        if self.wifi_enabled and self.wifi_ssid:
            bars = pth_netops.signal_bars(self.wifi_signal)
            ic = {0: "wifi_0", 1: "wifi_1", 2: "wifi_2", 3: "wifi_3", 4: "halozat"}.get(bars, "halozat")
            self._set_tile_state(self.wifi_tile, "on", self.wifi_ssid, icon_name=ic)
        elif self.wifi_enabled:
            self._set_tile_state(self.wifi_tile, "off", "Nincs hálózat", icon_name="wifi_0")
        else:
            self._set_tile_state(self.wifi_tile, "off", "Kikapcsolva", icon_name="wifi_off")

        self._set_tile_state(
            self.bt_tile,
            "on" if self.bt_powered else "off",
            bt_tile_subtitle(self.bt_powered, self.bt_device),
        )
        self._set_tile_state(
            self.mute_tile,
            "danger" if self.muted else "off",
            "Bekapcsolva" if self.muted else "Ki",
        )
        self._layout_tiles()
        self._set_tile_state(
            self.night_tile,
            "on" if self.night_light else "off",
            night_tile_subtitle(self.night_light, self.night_kelvin),
        )
        self._set_tile_state(self.shot_tile, "off", "Mentés")
        self._set_tile_state(self.frame_tile, "off", "Indítás")
        self._set_tile_state(self.clean_tile, "off", "30 mp")

        if self.media and str(self.media.get("title") or "").strip():
            self.media_title_lbl.set_label(str(self.media.get("title") or "").strip())
            self.media_sub_lbl.set_label(media_subtitle(
                self.media.get("artist", ""), self.media.get("player", "")))
            self.ic_play.set_name("media_pause" if self.media.get("playing") else "media_play")
            self.media_box.set_visible(True)
        else:
            self.media_box.set_visible(False)
        self._fit()
        self._paint_colors()

    def _fit(self):
        """Ha a panel (nagyobb méretnél, zenével) nem férne ki, alacsonyabb csempékre vált."""
        height = self.app._current_monitor_size()[1]
        sig = (height, tuple(self._tile_keys or ()), self.bright_supported, self.media_box.get_visible())
        if height <= 0 or sig == self._fit_sig:
            return
        self._fit_sig = sig
        pth_ds.set_class(self.panel, "is-compact", False)
        room = height - pth_ds.dp(pth_design.SIZE["wb_height"] + 30)
        if self.panel.measure(Gtk.Orientation.VERTICAL, -1)[0] > room:
            pth_ds.set_class(self.panel, "is-compact", True)

    def set_media(self, media_dict):
        self.media = dict(media_dict) if media_dict else None
        self._sync_ui(update_sliders=False)

    def on_volume(self):
        """Külső hangerő-frissítés (húzás közben és röviddel utána védi a csúszkát)."""
        if not self.visible:
            return
        guard = self._vol_dragging or (time.monotonic() - self._vol_user_ts) < pth_vp.USER_GUARD_S
        if guard:
            return
        vol = getattr(self.app, "volume", None)
        if vol is not None:
            self.volume = pth_vp.clamp_volume(vol)
        self.muted = bool(getattr(self.app, "muted", False))
        self._sync_ui(update_sliders=True)

    def on_brightness(self):
        bctl = getattr(self.app, "brightness_ctl", None)
        if bctl is not None and not self._bright_dragging:
            self.brightness = clamp_brightness(bctl.brightness)
            self.bright_method = bctl.method
            self.bright_supported = bool(bctl.supports_brightness())
            self.night_supported = bool(bctl.supports_night_light())
            self.night_light = bool(bctl.night_light)
            self.night_kelvin = bctl.kelvin
            self._sync_ui(update_sliders=True)

    def _refresh_live_async(self):
        if os.environ.get("PTH_TEST") or self._out_loading:
            return
        self._out_loading = True

        def work():
            out_lbl = pth_audio.active_output_label(pth_audio.get_audio_state())
            wifi_on = pth_netops.wifi_radio_enabled() if hasattr(pth_netops, "wifi_radio_enabled") else self.wifi_enabled
            bt_on = None
            try:
                r = subprocess.run(["bluetoothctl", "show"], capture_output=True, text=True, timeout=2.0)
                if r.returncode == 0 and "Powered:" in r.stdout:
                    bt_on = "Powered: yes" in r.stdout
            except (OSError, subprocess.TimeoutExpired):
                pass
            return out_lbl, wifi_on, bt_on

        def apply(res):
            self._out_loading = False
            out_lbl, wifi_on, bt_on = res
            self.output_label = out_lbl
            if wifi_on is not None:
                self.wifi_enabled = bool(wifi_on)
            if bt_on is not None:
                self.bt_powered = bool(bt_on)
            if self.visible:
                self._sync_ui(update_sliders=False)
            return False

        def bg():
            res = work()
            GLib.idle_add(apply, res)

        threading.Thread(target=bg, daemon=True).start()

    def _load_initial_state(self):
        vol = getattr(self.app, "volume", None)
        if vol is not None:
            self.volume = pth_vp.clamp_volume(vol)
        self.muted = bool(getattr(self.app, "muted", False))
        bctl = getattr(self.app, "brightness_ctl", None)
        if bctl is not None:
            self.brightness = clamp_brightness(bctl.brightness)
            self.bright_method = bctl.method
            self.bright_supported = bool(bctl.supports_brightness())
            self.night_supported = bool(bctl.supports_night_light())
            self.night_light = bool(bctl.night_light)
            self.night_kelvin = bctl.kelvin
        ws = getattr(self.app, "wifi_state", None)
        if ws:
            self.wifi_ssid, self.wifi_signal = ws[0], int(ws[1] or 0)
            if ws[0]:
                self.wifi_enabled = True
        bt_lbl = self.app.st_bt.get_label() if hasattr(self.app, "st_bt") else ""
        if bt_lbl and bt_lbl not in ("Nincs csatlakoztatva", "…"):
            self.bt_powered = True
            self.bt_device = bt_lbl
        else:
            self.bt_device = ""
        mpris = getattr(self.app, "mpris", None)
        if mpris is not None:
            self.media = mpris.active()

        if os.environ.get("PTH_TEST"):
            dw = os.environ.get("PTH_DEMO_WIFI", "").strip().lower()
            if dw in ("off", "none", "0"):
                self.wifi_enabled = False
                self.wifi_ssid = None
            dm = os.environ.get("PTH_DEMO_QS_MEDIA", "").strip().lower()
            if dm in ("1", "true", "yes", "on"):
                self.media = {
                    "title": "Reggeli kávé jazz",
                    "artist": "Konyhai Rádió",
                    "player": "Spotify",
                    "playing": True,
                }
            elif dm in ("0", "false", "no", "off"):
                self.media = None
            dn = os.environ.get("PTH_DEMO_QS_NIGHT", "").strip().lower()
            if dn in ("1", "true", "yes", "on"):
                self.night_supported = True
                self.night_light = True
            db = os.environ.get("PTH_DEMO_QS_BRIGHT", "").strip()
            if db.isdigit():
                self.bright_supported = True
                if not self.bright_method:
                    self.bright_method = "gamma"
                self.brightness = clamp_brightness(db)
            do = os.environ.get("PTH_DEMO_OUTPUT")
            if do is not None:
                self.output_label = do.strip()

    # ------------------------------------------------------------ valós műveletek
    def _on_vol_drag(self, dragging):
        self._vol_dragging = bool(dragging)

    def _on_vol_change(self, v):
        self.volume = pth_vp.clamp_volume(v)
        self._vol_user_ts = time.monotonic()
        self.app.apply_volume_ui(self.volume, self.muted, from_popover=True)
        self._sync_ui(update_sliders=False)
        self.throttler.submit(self.volume)
        if self._vol_toast_tid:
            GLib.source_remove(self._vol_toast_tid)
        self._vol_toast_tid = GLib.timeout_add(360, self._emit_vol_toast)

    def _emit_vol_toast(self):
        self._vol_toast_tid = 0
        if self._vol_dragging:
            return False
        if hasattr(self.app, "show_toast"):
            txt = "Hangerő: Néma" if self.muted else f"Hangerő: {self.volume}%"
            self.app.show_toast(txt, pth_vp.volume_icon_name(self.volume, self.muted))
        return False

    def _on_bright_drag(self, dragging):
        self._bright_dragging = bool(dragging)

    def _on_bright_change(self, v):
        self.brightness = clamp_brightness(v)
        self._sync_ui(update_sliders=False)
        bctl = getattr(self.app, "brightness_ctl", None)
        if bctl is not None:
            bctl.set_state(brightness=self.brightness, save=True)
        if hasattr(self.app, "settings_frame") and hasattr(self.app.settings_frame, "sync_brightness_ui"):
            self.app.settings_frame.sync_brightness_ui()

    def _on_wifi_tap(self):
        want = not self.wifi_enabled
        self.wifi_enabled = want
        if not want:
            self.wifi_ssid = None
        elif os.environ.get("PTH_TEST"):
            self.wifi_ssid = "KonyhaWiFi"
            self.wifi_signal = 85
        self._sync_ui(update_sliders=False)
        if os.environ.get("PTH_TEST"):
            return
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("WiFi bekapcsolva" if want else "WiFi kikapcsolva",
                                "halozat" if want else "wifi_off")

        def work():
            try:
                subprocess.run(["nmcli", "radio", "wifi", "on" if want else "off"], timeout=5.0)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            except (OSError, subprocess.TimeoutExpired):
                pass
            GLib.idle_add(lambda: (self.app._poll_status(force=True), False)[1])

        threading.Thread(target=work, daemon=True).start()

    def _on_bt_tap(self):
        want = not self.bt_powered
        self.bt_powered = want
        if not want:
            self.bt_device = ""
        self._sync_ui(update_sliders=False)
        if os.environ.get("PTH_TEST"):
            return
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Bluetooth bekapcsolva" if want else "Bluetooth kikapcsolva", "bluetooth")

        def work():
            try:
                subprocess.run(["bluetoothctl", "power", "on" if want else "off"], timeout=5.0)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            except (OSError, subprocess.TimeoutExpired):
                pass
            GLib.idle_add(lambda: (self.app._poll_status(force=True), False)[1])

        threading.Thread(target=work, daemon=True).start()

    def _on_mute_tap(self):
        self._vol_user_ts = time.monotonic()
        self.muted = not self.muted
        self.app.apply_volume_ui(self.volume, self.muted, from_popover=True)
        self._sync_ui(update_sliders=False)
        self.runner.set_mute(self.muted)
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Némítva" if self.muted else f"Hang vissza: {self.volume}%",
                                "hang_mute" if self.muted else "hang")

    def _after_mute(self):
        self.app._vol_read()
        return False

    def _on_night_tap(self):
        self.night_light = not self.night_light
        self._sync_ui(update_sliders=False)
        bctl = getattr(self.app, "brightness_ctl", None)
        if bctl is not None:
            bctl.set_state(night_light=self.night_light, save=True)
        if hasattr(self.app, "settings_frame") and hasattr(self.app.settings_frame, "sync_brightness_ui"):
            self.app.settings_frame.sync_brightness_ui()

    def _on_frame_tap(self):
        self.close()
        self.app.start_photo_frame()

    def _on_shot_tap(self):
        self.close()
        self.app.take_screenshot()

    def _on_clean_tap(self):
        self.close()
        if getattr(self.app, "settings_frame", None) is not None:
            self.app.settings_frame.start_clean_lock()

    def _media_action(self, action):
        mpris = getattr(self.app, "mpris", None)
        if mpris is not None and not os.environ.get("PTH_TEST"):
            mpris.control(action)
            GLib.timeout_add(160, lambda: (mpris.refresh(), False)[1])
        elif self.media and action == "play_pause":
            self.media["playing"] = not bool(self.media.get("playing"))
            self._sync_ui(update_sliders=False)

    def _open_settings_cat(self, path):
        self.close()
        self.app.open_settings(path)

    # ------------------------------------------------------------ életciklus + gesztusok
    def _on_close_req(self, *_):
        self.close()
        return True

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _on_scrim_click(self, _gesture, _n, x, y):
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.close()

    def _on_swipe_begin(self, _g, _x, _y):
        self._swipe_dy = 0.0

    def _on_swipe_update(self, g, dx, dy):
        dp = pth_ds.dp
        if self._vol_dragging or self._bright_dragging:
            return
        if dy > dp(12) and dy > abs(dx):
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            self._swipe_dy = float(dy)
            self.panel.set_opacity(max(0.35, 1.0 - float(dy) / float(dp(240))))

    def _on_swipe_end(self, _g, dx, dy):
        dp = pth_ds.dp
        self.panel.set_opacity(1.0)
        if dy > dp(SWIPE_CLOSE_DP) and dy > abs(dx) and not (self._vol_dragging or self._bright_dragging):
            self.close()
        self._swipe_dy = 0.0

    def is_visible(self):
        return bool(self.visible)

    def open(self):
        self._anim_gen += 1
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self.set_theme(self.app.current_ds_theme())
        self.apply_nav_align()
        self._load_initial_state()
        self._sync_ui()
        self._refresh_live_async()
        self.app._vol_read()
        if not self.visible:
            self.osk_before = bool(pth_osk.read_osk_shown_state())
        self.visible = True
        self.backdrop.remove_css_class("is-closing")
        self.backdrop.remove_css_class("is-open")
        if not self._layer_mode:
            size = os.environ.get("PTH_SIZE")
            if size and "x" in size:
                w, h = (int(v) for v in size.split("x"))
                self.win.set_default_size(w, h)
            else:
                self.win.maximize()
        self.win.set_visible(True)
        self.win.present()
        self.backdrop.add_css_class("is-open")
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()

    def close(self, immediate=False):
        was_vis = self.visible
        self.visible = False
        self._anim_gen += 1
        gen = self._anim_gen
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self.panel.set_opacity(1.0)
        self.backdrop.remove_css_class("is-open")
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()
        if self.win is None:
            return
        if immediate or not was_vis or self.backdrop.has_css_class("no-anim"):
            self.backdrop.remove_css_class("is-closing")
            self.win.set_visible(False)
            return
        self.backdrop.add_css_class("is-closing")

        def finish():
            self._close_tid = 0
            if gen == self._anim_gen and not self.visible and self.win is not None:
                self.backdrop.remove_css_class("is-closing")
                self.win.set_visible(False)
            return False

        self._close_tid = GLib.timeout_add(pth_design.MOTION["qs_out"] + 20, finish)

    def toggle(self):
        if self.visible:
            self.close()
        else:
            self.open()
