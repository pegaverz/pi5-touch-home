#!/usr/bin/env python3
"""Pi5 Touch Home – Gyorsbeállítások központ (v0.7).

gtk4-layer-shell OVERLAY felületként nyílik az alsó sáv fölé (így nem számít ablaknak:
nem látszik az Appváltóban, nem zavarja az osztót és a waydroid-fswatch-ot, és a teljes
képernyős Android fölött is megjelenik).

Főlap (felülről lefelé):
  1. Zene (csak ha szól — felül marad, így a többi elem helye változatlan),
  2. hat csempe 3 × 2-es rácsban (WiFi, Bluetooth, Időzítő, Képernyőkép, Képkeret, Takarítási zár),
  3. hangerő és alatta fényerő (ha állítható, különben „Megjelenés” sor) kerek mellékgombbal és nyíllal,
  4. alsó sor: kikapcsolás (fölötte kis menü), mai dátum, Beállítások (frissítés pöttyel).

Belső lapok (azonos panelmérettel, oldalra csúszással): Hang, Megjelenés, Időzítő (timer_page.py), WiFi és Bluetooth
(net_page.py); a WiFi jelszó lapja a billentyűzet fölé emeli a panelt.
A GTK-független segédek közvetlenül importálhatók és unittesztelhetők.
"""
import datetime
import os
import threading
import time

import audio as pth_audio
import design as pth_design
import display_brightness as pth_bright
import event_log as pth_event_log
import fullscreen_edge as pth_edge
import mpris as pth_mpris
import netops as pth_netops
import osk_proxy as pth_osk
import power_menu as pth_power_menu
import settings as pth_settings
import volume_popover as pth_vp

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import net_page as pth_net_page  # noqa: E402
    import timer_page as pth_timer_page  # noqa: E402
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
    pth_net_page = None
    pth_timer_page = None
    LS = None

BRIGHT_LO = 0
BRIGHT_HI = 100
BRIGHT_STEP = 5
SWIPE_CLOSE_DP = 72
LONG_PRESS_GUARD_S = 0.7
PREPARE_MS = 6000

_DAYS_HU = ("hétfő", "kedd", "szerda", "csütörtök", "péntek", "szombat", "vasárnap")
_MONTHS_HU = ("január", "február", "március", "április", "május", "június",
              "július", "augusztus", "szeptember", "október", "november", "december")


def format_panel_date(dt=None):
    """Pl. „vasárnap, december 27.”."""
    d = dt if dt is not None else datetime.datetime.now()
    return f"{_DAYS_HU[d.weekday()]}, {_MONTHS_HU[d.month - 1]} {d.day}."


def clamp_brightness(val):
    return pth_bright.clamp_brightness(val)


def brightness_method_label(method):
    return pth_bright.method_label(method)


def wifi_tile_subtitle(enabled, ssid=None, signal=0, connecting=False):
    if not enabled:
        return "Kikapcsolva"
    if ssid:
        return str(ssid)
    if connecting:
        return "Kapcsolódás…"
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
        self.wifi_connecting = False
        self.bt_powered = False
        self.bt_device = ""
        self.muted = False
        self.volume = 65
        self.output_label = ""
        self.media = None
        self._has_linux_upd = False
        self._has_app_upd = False
        self._lp_ts = {}
        self._vol_user_ts = 0.0
        self._vol_dragging = False
        self._bright_dragging = False
        self._vol_toast_tid = 0
        self._cover_url = ""
        self._out_loading = False
        self._sound_loading = False
        self._sound_switching = False
        self._sound_choices = None
        self._sound_sig = None
        self._sound_rows = {}
        self._power_open = False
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
        self.power_actions = pth_power_menu.PowerActions(
            launcher,
            on_dim=self._on_power_dim,
            on_update=self._sync_power_ui,
            on_done=self._on_power_done,
        )
        self._build()

    # ------------------------------------------------------------ felépítés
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

        # Az OVERLAY ablakban az egész képet (app fölött is) elsötétítő réteg
        self.dim_cover = Gtk.Box(hexpand=True, vexpand=True, can_target=False, css_classes=["ds-dim-cover"])
        self.win_overlay = Gtk.Overlay(hexpand=True, vexpand=True)
        self.win_overlay.set_child(self.backdrop)
        self.win_overlay.add_overlay(self.dim_cover)

        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(S["qs_gap"]),
            css_classes=["ds-qs-panel"],
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
            vexpand=True,
            width_request=dp(S["qs_panel_w"]),
        )
        self.panel.append(Gtk.Box(
            css_classes=["ds-qs-handle"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        ))

        self.panel_overlay = Gtk.Overlay()
        self.nav = pth_ds.NavStack("main", self._build_main_page())
        self.nav.add("sound", self._build_sound_page())
        self.nav.add("appearance", self._build_appearance_page())
        self.nav.add("timer", self._build_timer_page())
        net = self.app.net
        self.wifi_page, self.bt_page = pth_net_page.WifiPage(self, net), pth_net_page.BtPage(self, net)
        self.pw_page = pth_net_page.PasswordPage(self, net)
        self.pages = {"timer": self.timer_page, "wifi": self.wifi_page, "bt": self.bt_page, "wifi_pw": self.pw_page}
        for name in ("wifi", "bt", "wifi_pw"):
            self.nav.add(name, self.pages[name].widget)
        self.panel_overlay.set_child(self.nav.stack)
        self.power_pop = self._build_power_pop()
        self.panel_overlay.add_overlay(self.power_pop)
        self.panel.append(self.panel_overlay)
        self.form = pth_net_page.PanelForm(self.panel, self.panel_overlay, self.nav.stack, self.animated)
        self._osk_watch = self._on_osk
        pth_ds.watch_osk(self._osk_watch)

        swipe = Gtk.GestureDrag()
        swipe.connect("drag-begin", self._on_swipe_begin)
        swipe.connect("drag-update", self._on_swipe_update)
        swipe.connect("drag-end", self._on_swipe_end)
        self.panel.add_controller(swipe)

        self.backdrop.append(self.panel)
        self.win.set_child(self.win_overlay)
        self.win.set_visible(False)
        self._sync_ui()
        GLib.timeout_add(PREPARE_MS, self._prepare)

    def _round_btn(self, icon_name, tip, on_tap, extra_css=()):
        btn = Gtk.Button(
            css_classes=["ds-qs-round", *extra_css],
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        pth_ds.set_mouse_tooltip(self.win, btn, tip)
        ic = pth_ds.Icon(icon_name, size_dp=22)
        btn.set_child(ic.widget)
        btn.connect("clicked", lambda *_: on_tap())
        return btn, ic

    def _build_main_page(self):
        dp = pth_ds.dp
        S = pth_design.SIZE
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(S["qs_gap"]))

        # 1. Zene (csak ha szól — felül marad, így a többi elem nem ugrik)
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
        box.append(self.media_box)

        # 2. A hat csempe 3 × 2-ben
        self.wifi_tile = self._make_tile(
            "wifi", "halozat", "WiFi", "Kikapcsolva",
            on_tap=lambda: self.show_page("wifi"),
            on_long=lambda: self._open_settings_cat("halozat/wifi"),
        )
        self.bt_tile = self._make_tile(
            "bt", "bluetooth", "Bluetooth", "Kikapcsolva",
            on_tap=lambda: self.show_page("bt"),
            on_long=lambda: self._open_settings_cat("halozat/bluetooth"),
        )
        self.timer_tile = self._make_tile(
            "timer", "frame_timer", "Időzítő", "Nem fut",
            on_tap=lambda: self.show_page("timer"),
            on_long=lambda: self.show_page("timer"),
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
            self.wifi_tile, self.bt_tile, self.timer_tile, self.shot_tile,
            self.frame_tile, self.clean_tile)}
        self._fit_sig = None
        grid = Gtk.Grid(column_homogeneous=True, column_spacing=dp(S["qs_gap"]), row_spacing=dp(S["qs_gap"]))
        for i, t in enumerate(self.tiles.values()):
            grid.attach(t["btn"], i % 3, i // 3, 1, 1)
        box.append(grid)

        # 3a. Hangerő sor: csúszka + kerek némítás + kerek nyíl (Hang lap)
        vol_row = Gtk.Box(spacing=dp(8), valign=Gtk.Align.CENTER)
        self.vol_level = pth_ds.Slider(
            "Hangerő", pth_vp.VOL_LO, pth_vp.VOL_HI, pth_vp.VOL_STEP, self.volume, icon="hang",
            on_change=self._on_vol_change, on_drag_state=self._on_vol_drag,
            on_icon=self._on_mute_tap, auto_hide_value=True)
        self.vol_mute_btn, self.ic_vol_mute = self._round_btn("hang_mute", "Némítás", self._on_mute_tap)
        self.vol_next_btn, self.ic_vol_next = self._round_btn("qs_chevron", "Hang kimenetek",
                                                              lambda: self.show_page("sound"))
        vol_row.append(self.vol_level)
        vol_row.append(self.vol_mute_btn)
        vol_row.append(self.vol_next_btn)
        box.append(vol_row)

        # 3b. Fényerő sor (vagy „Megjelenés” sor, ha a fényerő nem állítható) + sötét mód + nyíl (Megjelenés lap)
        bright_row = Gtk.Box(spacing=dp(8), valign=Gtk.Align.CENTER)
        self.bright_level = pth_ds.Slider(
            "Fényerő", BRIGHT_LO, BRIGHT_HI, BRIGHT_STEP, self.brightness, icon="weather_sun",
            on_change=self._on_bright_change, on_drag_state=self._on_bright_drag,
            auto_hide_value=True)
        self.appearance_row_btn = Gtk.Button(css_classes=["ds-qs-plain"], hexpand=True)
        ar_hb = Gtk.Box(spacing=dp(12), valign=Gtk.Align.CENTER)
        self.ic_app_row = pth_ds.Icon("megjelenes", size_dp=22)
        ar_hb.append(self.ic_app_row.widget)
        ar_hb.append(pth_ds.label("Megjelenés", ("ds-qs-title",), hexpand=True))
        self.appearance_row_btn.set_child(ar_hb)
        self.appearance_row_btn.connect("clicked", lambda *_: self.show_page("appearance"))

        self.theme_btn, self.ic_theme = self._round_btn("weather_moon", "Sötét mód", self._on_theme_toggle)
        self.app_next_btn, self.ic_app_next = self._round_btn("qs_chevron", "Megjelenés",
                                                              lambda: self.show_page("appearance"))
        bright_row.append(self.bright_level)
        bright_row.append(self.appearance_row_btn)
        bright_row.append(self.theme_btn)
        bright_row.append(self.app_next_btn)
        box.append(bright_row)

        # 4. Alsó sor: Kikapcsolás | mai dátum | Beállítások (frissítés pöttyel)
        foot = Gtk.Box(spacing=dp(8), css_classes=["ds-qs-foot"], valign=Gtk.Align.CENTER)
        self.power_btn, self.ic_power = self._round_btn("power", "Kikapcsolás", self._toggle_power_pop)
        self.date_lbl = pth_ds.label(format_panel_date(), ("ds-qs-date",), xalign=0.5, hexpand=True)
        self.settings_btn, self.ic_settings = self._round_btn(
            "beallitasok", "Beállítások", self._open_settings)
        self.upd_dot = Gtk.Box(css_classes=["ds-qs-dot"], halign=Gtk.Align.END, valign=Gtk.Align.START,
                               can_target=False, visible=False)
        set_wrap = Gtk.Overlay()
        set_wrap.set_child(self.settings_btn)
        set_wrap.add_overlay(self.upd_dot)
        foot.append(self.power_btn)
        foot.append(self.date_lbl)
        foot.append(set_wrap)
        box.append(foot)
        return box

    def _build_subpage_header(self, title):
        dp = pth_ds.dp
        head = Gtk.Box(spacing=dp(10), css_classes=["ds-qs-head"], valign=Gtk.Align.CENTER)
        back_btn, back_ic = self._round_btn("nav_back", "Vissza", self.go_back)
        head.append(back_btn)
        head.append(pth_ds.label(title, ("ds-qs-page-title",), hexpand=True))
        spin = Gtk.Spinner(css_classes=["ds-spinner"], visible=False, valign=Gtk.Align.CENTER)
        head.append(spin)
        return head, back_ic, spin

    def _build_sound_page(self):
        dp = pth_ds.dp
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(10), css_classes=["ds-qs-subpage"])
        head, self.ic_sound_back, self.sound_spin = self._build_subpage_header("Hang")
        page.append(head)
        self.sound_status = pth_ds.text("", ("ds-row-sub",))
        self.sound_status.set_visible(False)
        page.append(self.sound_status)

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_height=False,
            propagate_natural_width=False,
            vexpand=True,
            css_classes=["ds-qs-scroll"],
        )
        self.sound_plate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                   spacing=dp(pth_design.SIZE["plate_gap"]), css_classes=["ds-plate"])
        scroll.set_child(self.sound_plate)
        page.append(scroll)

        opts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                       spacing=dp(pth_design.SIZE["plate_gap"]), css_classes=["ds-plate"])
        self.bt_auto_row = pth_ds.SwitchRow(
            "Váltás Bluetoothra csatlakozáskor", None, on_toggle=self._on_bt_auto_toggle)
        opts.append(self.bt_auto_row.widget)
        opts.append(pth_ds.nav_row(
            "Bluetooth-beállítások", None,
            on_tap=lambda: self._open_settings_cat("halozat/bluetooth")).widget)
        page.append(opts)
        return page

    def _build_appearance_page(self):
        dp = pth_ds.dp
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(12), css_classes=["ds-qs-subpage"])
        head, self.ic_app_back, _spin = self._build_subpage_header("Megjelenés")
        page.append(head)

        cfg = self._settings_dict()
        self.appearance = pth_ds.AppearancePicker(
            cfg, self._on_theme_mode, self._on_accent_mode, compact=True)

        t_plate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-plate"])
        t_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"], spacing=dp(8))
        t_cell.append(pth_ds.label("Téma", ("ds-row-title",)))
        t_cell.append(self.appearance.theme_choice.widget)
        t_plate.append(t_cell)
        page.append(t_plate)

        a_plate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-plate"])
        a_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"], spacing=dp(8))
        a_cell.append(pth_ds.label("Kiemelés", ("ds-row-title",)))
        a_cell.append(self.appearance.accents.widget)
        a_plate.append(a_cell)
        page.append(a_plate)

        page.append(Gtk.Box(vexpand=True))
        return page

    def _build_timer_page(self):
        head, self.ic_timer_back, _spin = self._build_subpage_header("Időzítő")
        self.timer_page = pth_timer_page.TimerPage(
            self.app, head, self.animated)
        return self.timer_page.widget

    def _build_power_pop(self):
        dp = pth_ds.dp
        pop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(6),
            css_classes=["ds-qs-power-pop"],
            halign=Gtk.Align.START,
            valign=Gtk.Align.END,
            margin_bottom=dp(pth_design.SIZE["qs_round_btn"] + 8),
            visible=False,
        )
        self.power_note_lbl = pth_ds.text("", ("ds-qs-power-note",))
        self.power_note_lbl.set_visible(False)
        pop.append(self.power_note_lbl)
        self.power_btns = {}
        for key, kind in (("poweroff", "danger"), ("reboot", "danger"), ("android", "secondary")):
            btn = pth_ds.button(
                self.power_actions.BASE_TEXTS[key],
                on_tap=lambda k=key: self.power_actions.click(k),
                kind=kind,
            )
            btn.add_css_class("ds-qs-power-btn")
            ch = btn.get_child()
            if isinstance(ch, Gtk.Label):
                ch.set_xalign(0.0)
            self.power_btns[key] = btn
            pop.append(btn)
        return pop

    def _settings_dict(self):
        mod = getattr(self.app, "settings_frame", None)
        if mod is not None and isinstance(getattr(mod.m, "SETTINGS", None), dict):
            return mod.m.SETTINGS
        return pth_settings.load()

    def _save_settings(self, cfg):
        pth_settings.save(cfg)

    def _prepare(self):
        """Indulás után, tétlen időben: az első megnyitás így nem akad meg."""
        renderer = self.app.win.get_renderer()
        if renderer is not None:
            w = pth_ds.dp(pth_design.SIZE["qs_panel_w"] - 28 - 2 * (pth_design.SIZE["qs_round_btn"] + 8))
            for s in (self.vol_level, self.bright_level):
                s.prepare(w, renderer)
        self.timer_page.dial.prepare(pth_ds.dp(240))
        self._load_sound_outputs_async()        # a Hang lap sorai így nem az első becsúszás közben készülnek
        self.wifi_page.prepare((10,))
        self.bt_page.prepare((6, 4))
        if renderer is not None:
            pth_net_page.warm([p.widget for p in (self.wifi_page, self.bt_page, self.pw_page)], renderer,
                              pth_design.palette(self.app.current_ds_theme()))
        net = self.app.net
        net.refresh_radios(then=lambda: (net.wifi_scan(rescan=False), net.bt_refresh("list")))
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
        for ic in (self.ic_prev, self.ic_play, self.ic_next, self.ic_vol_next, self.ic_app_next,
                   self.ic_app_row, self.ic_power, self.ic_settings, self.ic_sound_back, self.ic_app_back,
                   self.ic_timer_back):
            ic.set_color(pal["fg"])
        for page in (self.wifi_page, self.bt_page, self.pw_page):
            page.paint(pal)
        self.ic_vol_mute.set_color(pal["on_fg" if self.muted else "fg"])
        is_dark = self.app.current_ds_theme() == "dark"
        self.ic_theme.set_color(pal["on_fg" if is_dark else "fg"])

    def set_theme(self, ds_theme):
        for root in (self.win, self.backdrop):
            if root is None:
                continue
            pth_ds.set_theme_class(root, ds_theme)
        is_dark = ds_theme == "dark"
        pth_ds.set_class(self.theme_btn, "is-on", is_dark)
        self.ic_theme.set_name("weather_moon" if is_dark else "weather_sun")
        self.appearance.refresh(self._settings_dict())
        self._paint_colors()

    def set_animations(self, on):
        self.power_actions.set_animations(on)
        pth_ds.set_class(self.dim_cover, "no-anim", not bool(on))
        for target in (self.win, self.backdrop):
            if target is not None:
                pth_ds.set_class(target, "no-anim", not bool(on))
        self.nav.duration = pth_design.MOTION["subpage"] if on else 0

    def apply_nav_align(self, align=None):
        a = align if align is not None else (
            self.app.current_nav_align() if hasattr(self.app, "current_nav_align") else "left")
        bar, beyond = getattr(self.app, "bar", None), pth_ds.dp(16)
        if bar is None or bar.fallback():
            side = panel_halign_for_nav(a)
        else:                       # az állapot-buborék fölött, a külső szélére igazítva
            lay = bar.layout()
            x, _y, w, _h = lay.bubbles["status"]
            side, beyond = "end", max(0, lay.width - x - w)
        self.panel.set_halign(Gtk.Align.START if side == "start" else Gtk.Align.END)
        self.panel.set_margin_start(pth_ds.dp(16))
        self.panel.set_margin_end(beyond)

    def set_update_badge(self, has_linux, has_app=False):
        self._has_linux_upd = bool(has_linux)
        self._has_app_upd = bool(has_app)
        self.upd_dot.set_visible(self._has_linux_upd or self._has_app_upd)
        pth_ds.set_class(self.upd_dot, "is-app", (not self._has_linux_upd) and self._has_app_upd)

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
        pth_ds.set_class(self.vol_mute_btn, "is-on", bool(self.muted))
        self.bright_level.set_visible(self.bright_supported)
        self.appearance_row_btn.set_visible(not self.bright_supported)
        if self.bright_supported:
            b = clamp_brightness(self.brightness)
            if update_sliders and not self._bright_dragging:
                self.bright_level.set_value(b)
            self.bright_level.show(sub=brightness_method_label(self.bright_method))

        is_dark = self.app.current_ds_theme() == "dark"
        pth_ds.set_class(self.theme_btn, "is-on", is_dark)
        self.ic_theme.set_name("weather_moon" if is_dark else "weather_sun")
        self.date_lbl.set_label(format_panel_date())

        if self.wifi_enabled and self.wifi_ssid:
            bars = pth_netops.signal_bars(self.wifi_signal)
            ic = {0: "wifi_0", 1: "wifi_1", 2: "wifi_2", 3: "wifi_3", 4: "halozat"}.get(bars, "halozat")
            self._set_tile_state(self.wifi_tile, "on", self.wifi_ssid, icon_name=ic)
        elif self.wifi_enabled and self.wifi_connecting:
            self._set_tile_state(self.wifi_tile, "on", "Kapcsolódás…", icon_name="wifi_0")
        elif self.wifi_enabled:
            self._set_tile_state(self.wifi_tile, "on", "Nincs hálózat", icon_name="wifi_0")
        else:
            self._set_tile_state(self.wifi_tile, "off", "Kikapcsolva", icon_name="wifi_off")

        self._set_tile_state(
            self.bt_tile,
            "on" if self.bt_powered else "off",
            bt_tile_subtitle(self.bt_powered, self.bt_device),
        )
        self._sync_timer_tile()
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

        self.set_update_badge(self._has_linux_upd, self._has_app_upd)
        self._fit()
        self._paint_colors()

    def _sync_timer_tile(self):
        left = self.app.timer_end and self.app._last_tleft
        self._set_tile_state(self.timer_tile, "on" if left else "off", left or "Nem fut")

    def on_timer(self):
        """Másodpercenként, és ha az időzítő elindult vagy megállt; csukott panelnél nem rajzol semmi."""
        if not self.visible:
            return
        was = self.timer_tile["state"]
        self._sync_timer_tile()
        if self.timer_tile["state"] != was:
            self._paint_colors()
        self.timer_page.sync()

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
        if self.visible:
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

    # ------------------------------------------------------------ belső lapok
    def animated(self):
        return not self.backdrop.has_css_class("no-anim")

    def sliding(self):
        return self.nav.stack.get_transition_running()

    def show_page(self, name, animate=True):
        self._hide_power_pop()
        if name == "sound":
            self.bt_auto_row.set_active(bool((self._settings_dict().get("audio") or {})
                                             .get("bt_auto_switch", True)))
            self._set_sound_status("")
            self._load_sound_outputs_async()
        elif name == "appearance":
            self.appearance.refresh(self._settings_dict())
        elif name in self.pages:
            self.pages[name].on_show()
        self.nav.push(name, animate=animate and self.animated())

    def ask_password(self, ssid, msg=""):
        """A WiFi jelszó lapja: a panel összemegy, és a billentyűzettel együtt felcsúszik fölé."""
        self.pw_page.on_show(ssid, msg)
        self.nav.push("wifi_pw", animate=self.animated())
        self.form.go(self.pw_page.widget, self.form.keyboard_lift(), self.pw_page.arm)

    def _on_osk(self, shown):
        """A billentyűzet a saját gombjával is becsukható: a panel vele megy le, és újra fel."""
        if self.visible and self.pw_page.shown:
            self.form.go(self.pw_page.widget, self.form.keyboard_lift() if shown else 0)

    def _leave_pages(self):
        for name in reversed(self.nav.path[1:]):
            if name in self.pages:
                self.pages[name].on_hide()

    def go_back(self, animate=True):
        """Egy lépés vissza: a kis menü vagy a belső lap csukódik; hamis, ha már a főlap áll. A panelt a close() zárja."""
        if self._power_open:
            self._hide_power_pop()
            return True
        left = self.nav.current()
        if self.nav.pop(animate=animate and self.animated()):
            if left in self.pages:
                self.pages[left].on_hide()
            if left == "wifi_pw":
                self.form.go(None, 0)
            return True
        return False

    def _set_sound_status(self, txt):
        self.sound_status.set_label(txt or "")
        self.sound_status.set_visible(bool(txt))

    def _load_sound_outputs_async(self):
        if self._sound_loading or self._sound_switching:
            return
        if os.environ.get("PTH_TEST"):
            demo = {
                "state": {"active_kind": "hdmi", "hdmi_sink": "hdmi"},
                "active_kind": "hdmi",
                "hdmi_sink": "hdmi",
                "bt_devices": [
                    {"mac": "AA:BB:CC:DD:EE:01", "name": "Konyhai hangszóró", "connected": True, "active": False},
                    {"mac": "AA:BB:CC:DD:EE:02", "name": "Fejhallgató", "connected": False, "active": False},
                ],
            }
            self._render_sound_outputs(demo)
            return
        self._sound_loading = True
        self.sound_spin.set_visible(True)
        self.sound_spin.start()

        def work():
            try:
                res = pth_audio.get_output_choices()
            except Exception as e:  # noqa: BLE001  # a forgó jelző nem ragadhat be
                pth_event_log.log_event("audio", "outputs_err", "quick_settings", ok=False, err=f"{type(e).__name__}: {e}")
                res = None
            GLib.idle_add(self._apply_sound_outputs, res)

        threading.Thread(target=work, daemon=True).start()

    def _apply_sound_outputs(self, data):
        if self.nav.stack.get_transition_running():      # a sorok ne a csúszás közben cserélődjenek
            GLib.timeout_add(40, self._apply_sound_outputs, data)
            return False
        self._sound_loading = False
        if not self._sound_switching:
            self.sound_spin.stop()
            self.sound_spin.set_visible(False)
        if data is not None:
            self._render_sound_outputs(data)
        return False

    def _render_sound_outputs(self, data):
        self._sound_choices = data
        active_kind = data.get("active_kind")
        hdmi_sink = data.get("hdmi_sink")
        bt_devs = data.get("bt_devices") or []
        sig = (bool(hdmi_sink), tuple((d["mac"], d["name"]) for d in bt_devs))
        if sig != self._sound_sig:
            self._sound_sig = sig
            pth_ds.clear_box(self.sound_plate)
            self._sound_rows = {}
            hdmi_row = pth_ds.RadioRow(
                "Kijelző (HDMI)",
                "A kijelző saját hangszórója" if hdmi_sink else "Nem elérhető",
                on_tap=lambda: self._select_output("hdmi", None, "Kijelző (HDMI)"),
            )
            self._sound_rows[("hdmi", "")] = hdmi_row
            self.sound_plate.append(hdmi_row.widget)
            for d in bt_devs:
                mac, name = d["mac"], d["name"]
                rr = pth_ds.RadioRow(
                    name,
                    "Csatlakoztatva" if d["connected"] else "Párosítva (nincs csatlakozva)",
                    on_tap=lambda m=mac, n=name: self._select_output("bt", m, n),
                )
                self._sound_rows[("bt", mac)] = rr
                self.sound_plate.append(rr.widget)

        hdmi_row = self._sound_rows.get(("hdmi", ""))
        if hdmi_row is not None:
            hdmi_row.set_selected(active_kind == "hdmi")
            hdmi_row.widget.set_sensitive(bool(hdmi_sink) and not self._sound_switching)
            hdmi_row.set_subtitle("A kijelző saját hangszórója" if hdmi_sink else "Nem elérhető")
        for d in bt_devs:
            rr = self._sound_rows.get(("bt", d["mac"]))
            if rr is None:
                continue
            rr.set_selected(bool(d.get("active")))
            rr.widget.set_sensitive(not self._sound_switching)
            rr.set_subtitle("Csatlakoztatva" if d["connected"] else "Párosítva (nincs csatlakozva)")

    def _select_output(self, kind, bt_mac, label):
        if self._sound_switching:
            return
        cur = self._sound_choices or {}
        if kind == "hdmi" and cur.get("active_kind") == "hdmi":
            return
        if kind == "bt" and any(d["mac"] == bt_mac and d.get("active") for d in (cur.get("bt_devices") or [])):
            return
        self._sound_switching = True
        self._set_sound_status(f"Váltás: {label}…")
        self.sound_spin.set_visible(True)
        self.sound_spin.start()
        for rr in self._sound_rows.values():
            rr.widget.set_sensitive(False)
        target_row = self._sound_rows.get((kind, bt_mac or ""))
        if target_row is not None:
            target_row.set_subtitle("Váltás…")
        if os.environ.get("PTH_TEST"):
            new_devs = []
            for d in (cur.get("bt_devices") or []):
                nd = dict(d)
                nd["active"] = (kind == "bt" and d["mac"] == bt_mac)
                nd["connected"] = nd["connected"] or nd["active"]
                new_devs.append(nd)
            updated = dict(cur, active_kind=kind, bt_devices=new_devs)
            self._after_output_switch(True, f"Hangkimenet átváltva: {label}", updated)
            return

        def work():
            try:
                ok, msg, new_st = pth_audio.switch_output(kind, bt_mac=bt_mac)
                choices = pth_audio.get_output_choices(state=new_st)
            except Exception as e:  # noqa: BLE001  # a kimenetváltás állapota nem ragadhat be
                pth_event_log.log_event("audio", "switch_err", "quick_settings", ok=False, err=f"{type(e).__name__}: {e}")
                ok, msg, choices = False, "A kimenetváltás nem sikerült", None
            GLib.idle_add(self._after_output_switch, ok, msg, choices)

        threading.Thread(target=work, daemon=True).start()

    def _after_output_switch(self, ok, msg, choices):
        self._sound_switching = False
        self.sound_spin.stop()
        self.sound_spin.set_visible(False)
        if choices is not None:
            self.output_label = pth_audio.active_output_label(choices.get("state"))
        if ok:
            self._set_sound_status("")
        else:
            self._set_sound_status(msg or "A kimenetváltás nem sikerült")
        if self.visible:
            if choices is not None:
                self._render_sound_outputs(choices)
            elif self._sound_choices is not None:
                self._render_sound_outputs(self._sound_choices)
            else:
                for rr in self._sound_rows.values():
                    rr.widget.set_sensitive(True)
            self._sync_ui(update_sliders=False)
        self.app._vol_read()
        return False

    def _on_bt_auto_toggle(self, on):
        cfg = self._settings_dict()
        cfg.setdefault("audio", {})["bt_auto_switch"] = bool(on)
        self._save_settings(cfg)
        self._set_sound_status(
            "Bluetooth csatlakozáskor magától rá vált" if on
            else "Bluetooth csatlakozáskor marad a mostani kimenet")

    # ------------------------------------------------------------ kikapcsoló kis menü
    def _toggle_power_pop(self):
        if self._power_open:
            self._hide_power_pop()
            return
        self._power_open = True
        self.power_actions.prepare(lambda: self.visible and self._power_open)
        self._sync_power_ui()
        self.power_pop.set_visible(True)

    def _hide_power_pop(self, keep_dim=False):
        if self._power_open or self.power_pop.get_visible():
            self._power_open = False
            self.power_pop.set_visible(False)
            self.power_actions.close(keep_dim=keep_dim)

    def _on_power_dim(self, on):
        pth_ds.set_class(self.dim_cover, "is-on", on)

    def _on_power_done(self, keep_dim):
        self._hide_power_pop(keep_dim=keep_dim)
        if not keep_dim:
            self.close()

    def _sync_power_ui(self):
        note = self.power_actions.note()
        self.power_note_lbl.set_label(note)
        self.power_note_lbl.set_visible(bool(note))
        for key, btn in self.power_btns.items():
            pth_ds.set_button_text(btn, self.power_actions.label_for(key))
            btn.set_sensitive(self.power_actions.sensitive_for(key))

    # ------------------------------------------------------------ élő frissítés
    def _refresh_output_async(self):
        if os.environ.get("PTH_TEST") or self._out_loading:
            return
        self._out_loading = True

        def apply(out_lbl):
            self._out_loading = False
            if out_lbl is not None:
                self.output_label = out_lbl
            if self.visible:
                self._sync_ui(update_sliders=False)
            return False

        def work():
            try:
                lbl = pth_audio.active_output_label(pth_audio.get_audio_state())
            except Exception as e:  # noqa: BLE001  # a frissítés jelzője nem ragadhat be
                pth_event_log.log_event("audio", "state_err", "quick_settings", ok=False, err=f"{type(e).__name__}: {e}")
                lbl = None
            GLib.idle_add(apply, lbl)
        threading.Thread(target=work, daemon=True).start()

    def _refresh_live_async(self):
        self._refresh_output_async()
        if not os.environ.get("PTH_TEST"):
            self.app.net.refresh_radios()

    def on_audio_event(self):
        """Hangkimenet változott (pl. Bluetooth hangszóró le- vagy felcsatlakozott)."""
        if not self.visible:
            return
        self._refresh_output_async()
        if self.nav.current() == "sound":
            self._load_sound_outputs_async()

    def on_radio(self, kind, on):
        """Ki- vagy bekapcsolták a WiFi-t vagy a Bluetoothot, itt, a Beállításokban vagy máshol."""
        if kind == "wifi":
            self.wifi_enabled = bool(on)
            if not on:
                self.wifi_ssid = None
                self.wifi_connecting = False
        else:
            self.bt_powered = bool(on)
            if not on:
                self.bt_device = ""
        if self.visible:
            self._sync_ui(update_sliders=False)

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
        net = getattr(self.app, "net", None)
        if net is not None:
            if net.wifi.on is not None:
                self.wifi_enabled = bool(net.wifi.on)
            if net.bt.on is not None:
                self.bt_powered = bool(net.bt.on)
        self.wifi_connecting = bool(getattr(self.app, "_wifi_connecting", False))
        ws = getattr(self.app, "wifi_state", None)
        if ws:
            self.wifi_ssid, self.wifi_signal = ws[0], int(ws[1] or 0)
            if ws[0] or self.wifi_connecting:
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
        upd = getattr(self.app, "updates_panel", None)
        if upd is not None:
            self._has_linux_upd = bool(upd.has_linux_update())
            self._has_app_upd = bool(upd.has_app_update())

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
            if db == "off":
                self.bright_supported = False
            elif db.isdigit():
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

    def _on_theme_toggle(self):
        cfg = self._settings_dict()
        target = pth_design.effective_theme_after_toggle(
            cfg, demo=os.environ.get("PTH_DEMO_THEME"))
        self._on_theme_mode(target)

    def _on_theme_mode(self, mode):
        cfg = self._settings_dict()
        cfg.setdefault("display", {})["theme"] = mode
        self._save_settings(cfg)
        self.app._recolor()
        self.appearance.refresh(cfg)
        self._sync_ui(update_sliders=False)

    def _on_accent_mode(self, key):
        cfg = self._settings_dict()
        cfg.setdefault("display", {})["accent"] = key
        self._save_settings(cfg)
        self.app._recolor()
        self.appearance.refresh(cfg)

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

    def _open_settings(self):
        self.close()
        self.app.show("settings")

    def _open_settings_cat(self, path):
        self.close()
        self.app.open_settings(path)

    # ------------------------------------------------------------ életciklus + gesztusok
    def _on_close_req(self, *_):
        self.close()
        return True

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            if not self.go_back():
                self.close()
            return True
        return False

    def _on_scrim_click(self, _gesture, _n, x, y):
        if self._power_open:
            ok_p, rect_p = self.power_pop.compute_bounds(self.backdrop)
            if ok_p and (rect_p.get_x() <= x <= rect_p.get_x() + rect_p.get_width()
                         and rect_p.get_y() <= y <= rect_p.get_y() + rect_p.get_height()):
                return
            self._hide_power_pop()
            return
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.close()

    def _show_bar_catchers(self):
        """A tartalék sáv üres részére tett egeres kattintás is zárja a panelt: a waybar ott nem figyel, ezért amíg a panel
        nyitva van, láthatatlan csík fogja el. A gombokat nem takarja. Az érintés a `launcher.on_bar_tap` dolga."""
        self._drop_bar_catchers()
        if not self._layer_mode or os.environ.get("PTH_TEST") or not self.app.bar.fallback():
            return
        for left, right in self.app.bar.gaps():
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
        if self._vol_dragging or self._bright_dragging or self._power_open:
            return
        if dy > dp(12) and dy > abs(dx):
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            self._swipe_dy = float(dy)
            self.panel.set_opacity(max(0.35, 1.0 - float(dy) / float(dp(240))))

    def _on_swipe_end(self, _g, dx, dy):
        dp = pth_ds.dp
        self.panel.set_opacity(1.0)
        if (dy > dp(SWIPE_CLOSE_DP) and dy > abs(dx)
                and not (self._vol_dragging or self._bright_dragging or self._power_open)):
            self.close()
        self._swipe_dy = 0.0

    def is_visible(self):
        return bool(self.visible)

    def open(self):
        self._anim_gen += 1
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self._leave_pages()
        self.nav.reset()
        self.form.reset()
        self._hide_power_pop()
        self.vol_level.hide_value_now()
        self.bright_level.hide_value_now()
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
        if self._vol_toast_tid:
            GLib.source_remove(self._vol_toast_tid)
            self._vol_toast_tid = 0
        self.vol_level.hide_value_now()
        self.bright_level.hide_value_now()
        self._hide_power_pop()
        self._drop_bar_catchers()
        self.panel.set_opacity(1.0)
        self._leave_pages()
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
