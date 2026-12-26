#!/usr/bin/env python3
"""Pi5 Touch Home – Gyorsbeállítások központ (v0.3).

gtk4-layer-shell OVERLAY felületként nyílik az alsó sáv fölé (így nem számít ablaknak:
nem látszik az Appváltóban, nem zavarja az osztót és a waydroid-fswatch-ot, és a teljes
képernyős Android fölött is megjelenik):
  - a hangerő és (ha állítható) a fényerő csúszkája (`ds.Slider`),
  - hat gomb 3 × 2-es rácsban (WiFi, Bluetooth, Némítás, Képernyőkép, Képkeret, Takarítási zár),
  - egy sor a most szóló zenének (valódi D-Bus MPRIS lejátszónál; Waydroidnál rejtve).

A GTK-független segédek közvetlenül importálhatók és unittesztelhetők.
"""
import os
import subprocess
import threading
import time

import audio as pth_audio
import design as pth_design
import display_brightness as pth_bright
import fullscreen_edge as pth_edge
import mpris as pth_mpris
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
PREPARE_MS = 6000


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


def media_subtitle(artist="", player=""):
    parts = [str(x).strip() for x in (artist, player) if str(x or "").strip()]
    return " · ".join(parts) if parts else "Média lejátszás"


def panel_halign_for_nav(nav_align):
    """A Gyorsbeállítások gomb oldalához igazítja a lebegő panelt (Bal/Közép → jobb szél)."""
    if str(nav_align or "").strip().lower() == "right":
        return "start"
    return "end"


class QuickSettingsPanel:
    """Alulról felcsúszó Gyorsbeállítások központ az alsó sáv fölé (gtk4-layer-shell)."""

    def __init__(self, launcher):
        self.app = launcher
        self.visible = False
        self.win = None
        self._layer_mode = False
        self.brightness = 100
        self.bright_method = None
        self.bright_supported = False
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
        self._cover_url = ""
        self._out_loading = False
        self._swipe_dy = 0.0
        self._anim_gen = 0
        self._close_tid = 0
        self._bar_catchers = []       # láthatatlan csíkok a sáv üres részein, amíg a panel nyitva van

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
            spacing=dp(S["qs_gap"]),
            css_classes=["ds-qs-panel"],
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
            vexpand=True,
            width_request=dp(S["qs_panel_w"]),
        )

        handle = Gtk.Box(
            css_classes=["ds-qs-handle"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        self.panel.append(handle)

        self.vol_level = pth_ds.Slider(
            "Hangerő", pth_vp.VOL_LO, pth_vp.VOL_HI, pth_vp.VOL_STEP, self.volume, icon="hang",
            on_change=self._on_vol_change, on_drag_state=self._on_vol_drag, on_icon=self._on_mute_tap)
        self.bright_level = pth_ds.Slider(
            "Fényerő", BRIGHT_LO, BRIGHT_HI, BRIGHT_STEP, self.brightness, icon="weather_sun",
            on_change=self._on_bright_change, on_drag_state=self._on_bright_drag)
        self.panel.append(self.vol_level)
        self.panel.append(self.bright_level)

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
            self.wifi_tile, self.bt_tile, self.mute_tile, self.shot_tile,
            self.frame_tile, self.clean_tile)}
        self._fit_sig = None
        grid = Gtk.Grid(column_homogeneous=True, column_spacing=dp(S["qs_gap"]), row_spacing=dp(S["qs_gap"]))
        for i, t in enumerate(self.tiles.values()):
            grid.attach(t["btn"], i % 3, i // 3, 1, 1)
        self.panel.append(grid)

        # A most szóló zene (feltételes, MPRIS2)
        self.media_box = Gtk.Box(spacing=dp(14), css_classes=["ds-qs-media"])
        self.media_art = Gtk.Image(css_classes=["ds-qs-art"], valign=Gtk.Align.CENTER, visible=False,
                                   pixel_size=dp(S["qs_art"]))
        self.media_art.set_overflow(Gtk.Overflow.HIDDEN)
        self.media_box.append(self.media_art)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2), hexpand=True, valign=Gtk.Align.CENTER)
        self.media_title_lbl = pth_ds.label("", ("ds-qs-title",))
        self.media_sub_lbl = pth_ds.label("", ("ds-qs-sub",))
        texts.append(self.media_title_lbl)
        texts.append(self.media_sub_lbl)
        self.media_box.append(texts)
        ctl = Gtk.Box(valign=Gtk.Align.CENTER)
        _prev, self.ic_prev = self._media_btn("media_prev", "Előző", "prev")
        _play, self.ic_play = self._media_btn("media_pause", "Lejátszás / szünet", "play_pause")
        _next, self.ic_next = self._media_btn("media_next", "Következő", "next")
        for b in (_prev, _play, _next):
            ctl.append(b)
        self.media_box.append(ctl)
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
        GLib.timeout_add(PREPARE_MS, self._prepare)

    def _prepare(self):
        """Indulás után, tétlen időben: az első megnyitás így nem akad meg."""
        renderer = self.app.win.get_renderer()
        if renderer is not None:
            for s in (self.vol_level, self.bright_level):
                s.prepare(pth_ds.dp(pth_design.SIZE["qs_panel_w"] - 28), renderer)
        return False

    def _make_tile(self, key, icon_name, title, sub, on_tap, on_long):
        btn = Gtk.Button(css_classes=["ds-qs-tile"], hexpand=True)
        ic = pth_ds.Icon(icon_name, size_dp=26)
        ic.widget.set_halign(Gtk.Align.START)
        t_lbl, s_lbl = pth_ds.label(title, ("ds-qs-title",)), pth_ds.label(sub, ("ds-qs-sub",))
        vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vb.append(ic.widget)
        vb.append(Gtk.Box(vexpand=True))
        vb.append(t_lbl)
        vb.append(s_lbl)
        btn.set_child(vb)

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

    def _media_btn(self, icon_name, tip, action):
        btn = Gtk.Button(css_classes=["ds-qs-mbtn"], valign=Gtk.Align.CENTER)
        pth_ds.set_mouse_tooltip(self.win, btn, tip)
        ic = pth_ds.Icon(icon_name, size_dp=26)
        btn.set_child(ic.widget)
        btn.connect("clicked", lambda *_: self._media_action(action))
        return btn, ic

    # ------------------------------------------------------------ témák / színek
    def _paint_colors(self):
        pal = pth_design.palette(self.app.current_ds_theme())
        for t in self.tiles.values():
            t["icon"].set_color(pal["on_fg" if t["state"] == "on" else "fg"])
        for ic in (self.ic_prev, self.ic_play, self.ic_next):
            ic.set_color(pal["fg"])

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
        tile["sub"].set_label(sub_text or "")
        if icon_name:
            tile["icon"].set_name(icon_name)

    def _sync_ui(self, update_sliders=True):
        v = pth_vp.clamp_volume(self.volume)
        if update_sliders and not self._vol_dragging:
            self.vol_level.set_value(v)
        self.vol_level.show(icon=pth_vp.volume_icon_name(v, self.muted), muted=bool(self.muted),
                            sub=str(self.output_label or "").strip())
        self.bright_level.set_visible(self.bright_supported)
        if self.bright_supported:
            b = clamp_brightness(self.brightness)
            if update_sliders and not self._bright_dragging:
                self.bright_level.set_value(b)
            self.bright_level.show(sub=brightness_method_label(self.bright_method))

        if self.wifi_enabled and self.wifi_ssid:
            bars = pth_netops.signal_bars(self.wifi_signal)
            ic = {0: "wifi_0", 1: "wifi_1", 2: "wifi_2", 3: "wifi_3", 4: "halozat"}.get(bars, "halozat")
            self._set_tile_state(self.wifi_tile, "on", self.wifi_ssid, icon_name=ic)
        elif self.wifi_enabled:
            self._set_tile_state(self.wifi_tile, "on", "Nincs hálózat", icon_name="wifi_0")
        else:
            self._set_tile_state(self.wifi_tile, "off", "Kikapcsolva", icon_name="wifi_off")

        self._set_tile_state(
            self.bt_tile,
            "on" if self.bt_powered else "off",
            bt_tile_subtitle(self.bt_powered, self.bt_device),
        )
        self._set_tile_state(
            self.mute_tile,
            "on" if self.muted else "off",
            "Bekapcsolva" if self.muted else "Ki",
        )
        self._set_tile_state(self.shot_tile, "off", "Mentés")
        self._set_tile_state(self.frame_tile, "off", "Indítás")
        self._set_tile_state(self.clean_tile, "off", "30 mp")

        if self.media and str(self.media.get("title") or "").strip():
            self.media_title_lbl.set_label(str(self.media.get("title") or "").strip())
            self.media_sub_lbl.set_label(media_subtitle(
                self.media.get("artist", ""), self.media.get("player", "")))
            self.ic_play.set_name("media_pause" if self.media.get("playing") else "media_play")
            self._show_cover(str(self.media.get("art") or ""))
            self.media_box.set_visible(True)
        else:
            self.media_box.set_visible(False)
        self._fit()
        self._paint_colors()

    def _fit(self):
        """Ha a panel (nagyobb méretnél, zenével) nem férne ki, alacsonyabb csempékre vált."""
        height = self.app._current_monitor_size()[1]
        sig = (height, self.bright_supported, self.media_box.get_visible())
        if height <= 0 or sig == self._fit_sig:
            return
        self._fit_sig = sig
        pth_ds.set_class(self.panel, "is-compact", False)
        room = height - pth_ds.dp(pth_design.SIZE["wb_height"] + 30)
        if self.panel.measure(Gtk.Orientation.VERTICAL, -1)[0] > room:
            pth_ds.set_class(self.panel, "is-compact", True)

    def _show_cover(self, url):
        """A most szóló szám borítója; háttérszálon tölt, addig (és ha nincs) a sor kép nélkül áll."""
        if url == self._cover_url:
            return
        self._cover_url = url
        self._set_cover(None)
        if not url:
            return
        side = pth_ds.dp(pth_design.SIZE["qs_art"])

        def work():
            pixels = pth_mpris.load_cover(url, side)
            GLib.idle_add(lambda: (url == self._cover_url and self._set_cover(pixels), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def _set_cover(self, pixels):
        side = pth_ds.dp(pth_design.SIZE["qs_art"])
        self.media_art.set_from_paintable(Gdk.MemoryTexture.new(
            side, side, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(pixels), side * 3) if pixels else None)
        self.media_art.set_visible(bool(pixels))
        pth_ds.set_class(self.media_box, "has-art", bool(pixels))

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
            self.bt_device = os.environ.get("PTH_DEMO_QS_BT") or self.bt_device
            self.bt_powered = self.bt_powered or bool(self.bt_device)
            dm = os.environ.get("PTH_DEMO_QS_MEDIA", "").strip().lower()
            if dm in ("1", "true", "yes", "on"):
                self.media = {
                    "title": os.environ.get("PTH_DEMO_QS_TITLE") or "Reggeli kávé jazz",
                    "artist": "Konyhai Rádió",
                    "player": "Spotify",
                    "playing": True,
                    "art": os.environ.get("PTH_DEMO_QS_ART", ""),
                }
            elif dm in ("0", "false", "no", "off"):
                self.media = None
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

    def _show_bar_catchers(self):
        """A sáv üres részére tett egeres kattintás is zárja a panelt: a waybar ott nem figyel, ezért amíg a panel
        nyitva van, láthatatlan csík fogja el. A gombokat nem takarja. Az érintés a `launcher.on_bar_tap` dolga."""
        self._drop_bar_catchers()
        if not self._layer_mode or os.environ.get("PTH_TEST"):
            return
        for left, right in self.app.bar_gaps():
            win = Gtk.Window(application=self.app, decorated=False, css_classes=["ds", "ds-edge-win"])
            LS.init_for_window(win)
            LS.set_layer(win, LS.Layer.OVERLAY)
            LS.set_anchor(win, LS.Edge.LEFT, True)
            LS.set_anchor(win, LS.Edge.BOTTOM, True)
            LS.set_margin(win, LS.Edge.LEFT, left)
            LS.set_exclusive_zone(win, -1)
            LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
            LS.set_namespace(win, "pi5-touch-home-qs-bar")
            win.set_child(Gtk.Box(width_request=right - left,
                                  height_request=pth_ds.dp(pth_design.SIZE["wb_height"])))
            click = Gtk.GestureClick()
            click.connect("released", self._on_bar_click)
            win.add_controller(click)
            win.set_visible(True)
            self._bar_catchers.append(win)

    def _drop_bar_catchers(self):
        old, self._bar_catchers = self._bar_catchers, []
        for win in old:
            win.set_visible(False)
            GLib.idle_add(win.destroy)      # lehet, hogy épp a saját kattintása zárja be

    def _on_bar_click(self, gesture, _n, _x, _y):
        if self.visible and pth_edge.is_mouse_device(gesture.get_current_event_device()):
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
        was_vis, self.visible = self.visible, True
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
        if not was_vis:
            pth_osk.send_osk_ctl("panel")       # a billentyűzet becsukódik, és nem is jön vissza magától
            self._show_bar_catchers()

    def close(self, immediate=False):
        was_vis = self.visible
        self.visible = False
        self._anim_gen += 1
        gen = self._anim_gen
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self._drop_bar_catchers()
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
