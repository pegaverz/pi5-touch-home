#!/usr/bin/env python3
"""Pi5 Touch Home – Android-szerű Beállítások főlista és aloldalak.

Oldalak (mindegyikből ← Vissza a főlistára, a dokk Kezdőlap gombja a kezdőlapra):
  settings  – Beállítások főlista (9 + rejtett 10. Fejlesztői beállítások)
  wifi      – 1. WiFi (a launcher meglévő WiFi oldala)
  bt        – 2. Bluetooth (meglévő BT oldal + automatikus újracsatlakozás)
  audio     – 3. Hang (hangerő, kimenet, billentyűhang)
  display   – 4. Kijelző (felbontás, felületméret, animációk, képernyő tisztítása)
  clean     – Képernyő tisztítása (30 mp érintészár)
  home_cfg  – 5. Kezdőlap (csempék, hely és napkelte, időzóna, Home Assistant)
  services  – 6. Szolgáltatások (Bemondások, SMB, VNC, SSH → services_ui.py)
  perf      – 7. Teljesítmény és hűtés (ventilátor, CPU/GPU órajel, táptípus)
  sys_cfg   – 8. Rendszer (dátum/időzóna, Frissítés, GNOME, Android leállítása)
  about     – 9. Névjegy (verzió + 7 koppintás fejlesztői mód, IP, CPU, RAM, SSD, indulás)
  dev       – 10. Fejlesztői beállítások (feszültség+throttled, hibanapló, SSD-sebesség,
                  mérések, SSH/VNC, indulási részletek)
"""
import datetime
import json
import math
import os
import socket
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import android as pth_android  # noqa: E402
import audio as pth_audio  # noqa: E402
import keyclick as pth_keyclick  # noqa: E402
import settings as pth_settings  # noqa: E402

COMMON_CITIES = [
    ("Budapest", 47.4979, 19.0402),
    ("Debrecen", 47.5316, 21.6273),
    ("Szeged", 46.2530, 20.1414),
    ("Pécs", 46.0727, 18.2323),
    ("Győr", 47.6875, 17.6504),
    ("Miskolc", 48.1035, 20.7784),
]

COMMON_TIMEZONES = [
    "Europe/Budapest",
    "Europe/Vienna",
    "Europe/Berlin",
    "Europe/London",
    "Europe/Bucharest",
    "UTC",
]

MEASURE_LOG = os.path.expanduser("~/.cache/pi5-touch-home/measurements.txt")
CLEAN_SECONDS = 30
KEYCLICK_STEPS = [5, 10, 20, 35, 50]

# A Beállítások főlistájához tartozó aloldalak nevei
SUBPAGES = {
    "wifi", "bt", "audio", "display", "home_cfg",
    "services", "perf", "sys_cfg", "about", "dev", "tiles",
}


def _lbl(text="", css=(), xalign=0.0, **kw):
    return Gtk.Label(label=text, css_classes=list(css), xalign=xalign, **kw)


def _wrap_lbl(text="", css=("info-s", "mono"), **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=0.0,
        wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
        width_chars=1, max_width_chars=1, **kw,
    )


def _line_lbl(text="", css=("info-s", "mono"), **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=0.0,
        ellipsize=Pango.EllipsizeMode.END,
        width_chars=1, max_width_chars=1, **kw,
    )


def _sect(title, box):
    box.append(_line_lbl(title, ("key", "mono", "sect")))


def _throttled_explain(thr):
    """Raspberry Pi throttled bitmező emberi nyelvű magyar magyarázata."""
    if thr is None:
        return "nem olvasható"
    if thr == 0:
        return "0x0 – minden rendben, nem volt feszültségesés vagy lassítás"
    now_bits = [
        (0x1, "alacsony feszültség MOST"),
        (0x2, "ARM frekvencia korlátozva MOST"),
        (0x4, "lassítás (throttling) MOST"),
        (0x8, "hőmérsékleti korlát MOST"),
    ]
    past_bits = [
        (0x10000, "volt feszültségesés indítás óta"),
        (0x20000, "volt frekvencia-korlátozás"),
        (0x40000, "volt lassítás"),
        (0x80000, "volt hőmérsékleti korlát"),
    ]
    cur = [txt for bit, txt in now_bits if thr & bit]
    old = [txt for bit, txt in past_bits if thr & bit]
    parts = [f"0x{thr:x}"]
    if cur:
        parts.append("Aktív: " + ", ".join(cur))
    if old:
        parts.append("Korábbi: " + ", ".join(old))
    return " · ".join(parts)


class SettingsUI:
    """A teljes Beállítások menürendszer (főlista + aloldalak)."""

    def __init__(self, launcher, m):
        """m: a launcher modul referenciája a segédekhez (px, run_async, stb.)."""
        self.app = launcher
        self.m = m
        self.px = m.px
        self._refresh_src = 0
        self._refresh_tick = 0
        self._audio_src = 0
        self._audio_state = None
        self._audio_switching = False
        self._ver_taps = 0
        self._ver_last_tap = 0.0
        self._clean_src = 0
        self._clean_left = 0
        self._measure_running = False
        self._audio_sinks = []
        self._scale_pending = 1.0
        self._vol_updating = False
        self._scale_updating = False
        self._menu_subs = {}
        self._dev_row_btn = None
        self.updates_widget = None  # 5. rész csatlakoztatja
        self._disp_modes_sig = None
        self._psu_detected_cache = None
        self._ip_cache = None
        self._ip_ts = 0.0
        self._ip_fetching = False

    # ---------- közös oldalváz ----------
    def _page(self, title, back_to="settings"):
        px = self.px
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(16),
            css_classes=["page"], margin_start=px(56), margin_end=px(56),
            margin_top=px(30), margin_bottom=px(24),
        )
        head = Gtk.Box(spacing=px(2))
        back = Gtk.Button(label="← Vissza", css_classes=["back"])
        back.connect("clicked", lambda *_: self.app.go_back(back_to))
        head.append(back)
        head.append(_line_lbl(title, ("page-title",), hexpand=True, margin_start=px(28)))
        page.append(head)
        status = _line_lbl("", ("status", "mono"))
        page.append(status)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=False,
        )
        scroll.set_kinetic_scrolling(True)
        scroll.set_overlay_scrolling(True)
        scroll.set_child(content)
        page.append(scroll)
        return page, content, status

    def add_all_pages(self, stack):
        """Minden Beállítások oldalt regisztrál a launcher Gtk.Stack-jébe."""
        stack.add_named(self._build_menu(), "settings")
        stack.add_named(self._build_audio(), "audio")
        stack.add_named(self._build_display(), "display")
        stack.add_named(self._build_clean(), "clean")
        stack.add_named(self._build_home_cfg(), "home_cfg")
        stack.add_named(self._build_perf(), "perf")
        stack.add_named(self._build_sys_cfg(), "sys_cfg")
        stack.add_named(self._build_about(), "about")
        stack.add_named(self._build_dev(), "dev")

    def on_show(self, name):
        """Oldalváltáskor a megfelelő oldal frissítése."""
        if name == "settings":
            self.refresh_menu()
        elif name == "audio":
            self.refresh_audio()
        elif name == "display":
            self.refresh_display()
        elif name == "home_cfg":
            self.refresh_home_cfg()
        elif name == "perf":
            self.refresh_perf()
        elif name == "sys_cfg":
            self.refresh_sys_cfg()
        elif name == "about":
            self.refresh_about(slow=True)
        elif name == "dev":
            self.refresh_dev(slow=True)

        if name == "audio":
            if not self._audio_src:
                self._audio_src = GLib.timeout_add_seconds(2, self._tick_audio)
        if name in ("settings", "display", "perf", "about", "dev", "sys_cfg"):
            if not self._refresh_src:
                self._refresh_src = GLib.timeout_add_seconds(5, self._tick_active)

    def _tick_audio(self):
        if self.app.stack.get_visible_child_name() != "audio":
            self._audio_src = 0
            return False
        if not self._audio_switching:
            self.app._vol_read()
            self._audio_read_sinks()
        return True

    def _tick_active(self):
        cur = self.app.stack.get_visible_child_name()
        self._refresh_tick += 1
        if cur == "settings":
            self.refresh_menu()
            return True
        if cur == "display":
            self._disp_read()
            self._anim_refresh_ui()
            self._scale_update_label()
            return True
        if cur == "perf":
            self.refresh_perf(slow=False)
            return True
        if cur == "about":
            self.refresh_about(slow=(self._refresh_tick % 6 == 0))
            return True
        if cur == "dev":
            self.refresh_dev(slow=False)
            return True
        if cur == "sys_cfg":
            self._sys_update_clock()
            return True
        self._refresh_src = 0
        return False

    # ==================================================================
    # FŐLISTA (settings)
    # ==================================================================
    def _build_menu(self):
        px = self.px
        page, content, self.menu_status = self._page("Beállítások", back_to="home")
        entries = [
            ("wifi", "WiFi", "Hálózat és csatlakozás"),
            ("bt", "Bluetooth", "Hangszóró és automatikus újracsatlakozás"),
            ("audio", "Hang", "Hangerő, kimenet, billentyűhang"),
            ("display", "Kijelző", "Felbontás, felületméret, animációk, tisztítás"),
            ("home_cfg", "Kezdőlap", "Csempék, hely és napkelte, időzóna, Home Assistant"),
            ("services", "Szolgáltatások", "Bemondások, fájlmegosztás, távoli képernyő, SSH"),
            ("perf", "Teljesítmény és hűtés", "Ventilátor, CPU/GPU órajel, táptípus"),
            ("sys_cfg", "Rendszer", "Dátum és időzóna, frissítés, GNOME, Android"),
            ("about", "Névjegy", "Verzió, rendszerállapot, hardver, indulás"),
            ("dev", "Fejlesztői beállítások", "Feszültség, hibanapló, sebességmérés, SSH/VNC"),
        ]
        for key, title, default_sub in entries:
            btn = Gtk.Button(css_classes=["row", "menu-row"])
            hb = Gtk.Box(spacing=px(16), valign=Gtk.Align.CENTER)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
            vb.append(_line_lbl(title, ("menu-title",)))
            sub_lbl = _line_lbl(default_sub, ("info-s", "mono", "dim"))
            vb.append(sub_lbl)
            hb.append(vb)
            if key == "sys_cfg":
                dots = Gtk.Box(spacing=px(8), valign=Gtk.Align.CENTER, margin_end=px(8))
                self.menu_dot_linux = Gtk.Box(
                    css_classes=["upd-dot", "upd-dot-linux"],
                    width_request=px(14), height_request=px(14),
                    halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                )
                self.menu_dot_linux.set_visible(False)
                self.menu_dot_app = Gtk.Box(
                    css_classes=["upd-dot", "upd-dot-app"],
                    width_request=px(14), height_request=px(14),
                    halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                )
                self.menu_dot_app.set_visible(False)
                dots.append(self.menu_dot_linux)
                dots.append(self.menu_dot_app)
                hb.append(dots)
            hb.append(_lbl("›", ("menu-arrow", "dim"), xalign=1.0))
            btn.set_child(hb)
            btn.connect("clicked", lambda _b, k=key: self.app.show(k))
            self._menu_subs[key] = sub_lbl
            if key == "dev":
                self._dev_row_btn = btn
                btn.set_visible(bool(self.m.SETTINGS.get("developer_mode")))
            content.append(btn)
        return page

    def refresh_menu(self):
        cfg = self.m.SETTINGS
        dev_on = bool(cfg.get("developer_mode"))
        if self._dev_row_btn is not None:
            self._dev_row_btn.set_visible(dev_on)

        # WiFi / BT összefoglaló az állapotsorból
        wifi_txt = self.app.st_wifi.get_label() if hasattr(self.app, "st_wifi") else "…"
        self._menu_subs["wifi"].set_label(wifi_txt)

        bt_txt = self.app.st_bt.get_label() if hasattr(self.app, "st_bt") else "…"
        last_bt = (cfg.get("audio") or {}).get("bt_last_name") or ""
        if bt_txt == "nincs csatlakoztatva" and last_bt:
            bt_txt = f"nincs csatlakoztatva · megjegyezve: {last_bt}"
        self._menu_subs["bt"].set_label(bt_txt)

        # Hang
        vol_txt = self.app.st_vol.get_label() if hasattr(self.app, "st_vol") else "…"
        aud = cfg.get("audio") or {}
        kc = f"billentyűhang {aud.get('keyclick_volume', 10)}%" if aud.get("keyclick_enabled", True) else "billentyűhang ki"
        self._menu_subs["audio"].set_label(f"Hangerő {vol_txt} · {kc}")

        # Kijelző
        ds = self.m.display_state()
        mode_txt = str(ds.get("mode", "1920x1080")).replace("x", "×")
        sf = round(float(ds.get("scale_factor") or 1.0) * 100)
        anim = "animációk be" if (cfg.get("display") or {}).get("animations", True) else "animációk ki"
        self._menu_subs["display"].set_label(f"{mode_txt} · felületméret {sf}% · {anim}")

        # Kezdőlap
        active_tiles = sum(1 for t in cfg.get("tiles", []) if t.get("enabled", True))
        loc_name = (cfg.get("location") or {}).get("name", "Budapest")
        self._menu_subs["home_cfg"].set_label(
            f"{active_tiles} csempe · {loc_name} · {cfg.get('timezone', 'Europe/Budapest')}")

        # Szolgáltatások (Bemondások, SMB, VNC, SSH)
        if getattr(self.app, "services_ui", None) is not None:
            self._menu_subs["services"].set_label(self.app.services_ui.menu_summary())
        else:
            self._menu_subs["services"].set_label("Bemondások, fájlmegosztás, távoli képernyő, SSH")

        # Teljesítmény
        _h, manual, pct, _rpm = self.m.fan_state()
        fan_txt = f"ventilátor {pct}%" if manual and pct is not None else "ventilátor auto"
        _now, set_mhz = getattr(self.app, "clock_info", (None, None))
        psu = "nem gyári táp" if cfg.get("power_supply") == "non_official" else "gyári táp"
        self._menu_subs["perf"].set_label(
            f"CPU {set_mhz or '?'} MHz · {fan_txt} · {psu}")

        # Rendszer (frissítés-összefoglalóval, ha elérhető)
        upd_txt = self.app.update_summary_text() if hasattr(self.app, "update_summary_text") else "Frissítés, GNOME, Android"
        self._menu_subs["sys_cfg"].set_label(f"{cfg.get('timezone', 'Europe/Budapest')} · {upd_txt}")

        # Névjegy
        ver = self.m.version_text()
        chk = f" · {self.app.check_summary}" if self.app.check_summary else ""
        self._menu_subs["about"].set_label(f"Verzió {ver}{chk}")
        self.menu_status.set_label("")

    # ==================================================================
    # 3. HANG (audio) – Frissítés gomb nélkül, élőben frissül
    # ==================================================================
    def _build_audio(self):
        px = self.px
        page, content, self.audio_status = self._page("Hang")

        # Hangerő
        _sect("HANGERŐ", content)
        self.audio_vol_lbl = _line_lbl("…")
        content.append(self.audio_vol_lbl)

        self.audio_vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self.audio_vol_scale.set_draw_value(False)
        self.audio_vol_scale.set_hexpand(True)
        self.audio_vol_scale.add_css_class("touch-scale")
        self.audio_vol_scale.connect("value-changed", self._on_vol_scale)
        content.append(self.audio_vol_scale)

        vrow = Gtk.Box(spacing=px(2), homogeneous=True)
        for txt, cb in (("− 5%", lambda: self._audio_vol_delta(-5)),
                        ("+ 5%", lambda: self._audio_vol_delta(5)),
                        ("Némítás ki/be", self._audio_toggle_mute)):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, txt)
            b.connect("clicked", lambda _b, f=cb: f())
            vrow.append(b)
        content.append(vrow)

        # Hangkimenet: két nagy gomb (Bluetooth | Kijelző (HDMI)) + auto-váltás kapcsoló
        _sect("HANGKIMENET", content)
        self.audio_out_info = _wrap_lbl("Aktív kimenet lekérdezése…", ("info-s", "mono", "dim"))
        content.append(self.audio_out_info)

        out_row = Gtk.Box(spacing=px(4), homogeneous=True, margin_top=px(4))
        self.audio_bt_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.audio_bt_btn, "Bluetooth")
        self.audio_bt_btn.connect("clicked", lambda *_: self._audio_select_output("bt"))
        self.audio_hdmi_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.audio_hdmi_btn, "Kijelző (HDMI)")
        self.audio_hdmi_btn.connect("clicked", lambda *_: self._audio_select_output("hdmi"))
        out_row.append(self.audio_bt_btn)
        out_row.append(self.audio_hdmi_btn)
        content.append(out_row)

        self.bt_auto_btn = Gtk.Button(css_classes=["row"], margin_top=px(4))
        self.m.btn_label(self.bt_auto_btn, "Bluetooth csatlakozáskor váltson rá magától: Be", xalign=0.0)
        self.bt_auto_btn.connect("clicked", lambda *_: self._audio_toggle_bt_auto())
        content.append(self.bt_auto_btn)

        # Billentyűhang
        _sect("BILLENTYŰHANG (KÉPERNYŐ-BILLENTYŰZET)", content)
        self.kc_info = _line_lbl("…")
        content.append(self.kc_info)
        kc_top = Gtk.Box(spacing=px(2), homogeneous=True)
        self.kc_toggle_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.kc_toggle_btn, "Billentyűhang: be")
        self.kc_toggle_btn.connect("clicked", lambda *_: self._kc_toggle())
        kc_test_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(kc_test_btn, "Próbahang")
        kc_test_btn.connect("clicked", lambda *_: self._kc_test())
        kc_top.append(self.kc_toggle_btn)
        kc_top.append(kc_test_btn)
        content.append(kc_top)

        kc_vols = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(2))
        self.kc_vol_btns = {}
        for pct in KEYCLICK_STEPS:
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, f"{pct}%")
            b.connect("clicked", lambda _b, p=pct: self._kc_set_vol(p))
            self.kc_vol_btns[pct] = b
            kc_vols.append(b)
        content.append(kc_vols)
        return page

    def refresh_audio(self):
        self.app._vol_read()
        self._audio_sync_vol_ui()
        self._audio_read_sinks()
        self._kc_refresh_ui()

    def _audio_sync_vol_ui(self):
        vol = self.app.volume
        lbl = self.app.st_vol.get_label() if hasattr(self.app, "st_vol") else "…"
        self.audio_vol_lbl.set_label(f"Aktuális hangerő: {lbl}")
        if vol is not None:
            self._vol_updating = True
            self.audio_vol_scale.set_value(vol)
            self._vol_updating = False

    def _on_vol_scale(self, scale):
        if self._vol_updating:
            return
        v = int(round(scale.get_value()))
        self.app.volume = v
        self.app.st_vol.set_label(f"{v}%")
        self.audio_vol_lbl.set_label(f"Aktuális hangerő: {v}%")
        self.m.spawn(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{v / 100:.2f}"])

    def _audio_vol_delta(self, delta):
        self.app._vol_step(delta)
        self._audio_sync_vol_ui()

    def _audio_toggle_mute(self):
        def done(_rc, _o, _e):
            self.app._vol_read()
            GLib.timeout_add(250, lambda: (self._audio_sync_vol_ui(), False)[1])
        self.m.run_async(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], done, 5)

    def _audio_read_sinks(self):
        def work():
            st = pth_audio.get_audio_state()
            GLib.idle_add(self._audio_show_sinks, st)
        threading.Thread(target=work, daemon=True).start()

    def _audio_show_sinks(self, st):
        self._audio_state = st
        active = st.get("active_kind")
        bt_conn = bool(st.get("bt_connected"))
        bt_name = st.get("bt_name") or ""
        hdmi_ok = bool(st.get("hdmi_sink"))

        if bt_conn:
            bt_lbl = f"Bluetooth ({bt_name})" if bt_name else "Bluetooth"
        else:
            bt_lbl = "Bluetooth (nincs csatlakoztatva)"
        self.m.btn_label(self.audio_bt_btn, bt_lbl)
        self.audio_bt_btn.set_sensitive(bt_conn and not self._audio_switching)
        self.audio_hdmi_btn.set_sensitive(hdmi_ok and not self._audio_switching)

        for b, is_on in ((self.audio_bt_btn, active == "bt"),
                         (self.audio_hdmi_btn, active == "hdmi")):
            if is_on:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

        # BT auto-váltás kapcsoló
        auto_on = bool((self.m.SETTINGS.get("audio") or {}).get("bt_auto_switch", True))
        self.m.btn_label(
            self.bt_auto_btn,
            "Bluetooth csatlakozáskor váltson rá magától: Be" if auto_on
            else "Bluetooth csatlakozáskor váltson rá magától: Ki",
            xalign=0.0,
        )
        if auto_on:
            self.bt_auto_btn.add_css_class("on")
        else:
            self.bt_auto_btn.remove_css_class("on")

        if active == "bt":
            cur_txt = f"Bluetooth ({bt_name})" if bt_name else "Bluetooth hangszóró"
        elif active == "hdmi":
            cur_txt = "Kijelző (HDMI)"
        else:
            cur_txt = "nincs aktív kimenet"
        extra = " · BT lekapcsoláskor visszaáll HDMI-re" if bt_conn else ""
        self.audio_out_info.set_label(f"Aktív kimenet: {cur_txt}{extra}")

    def _audio_toggle_bt_auto(self):
        aud = self.m.SETTINGS.setdefault("audio", {})
        new_val = not bool(aud.get("bt_auto_switch", True))
        aud["bt_auto_switch"] = new_val
        pth_settings.save(self.m.SETTINGS)
        if self._audio_state:
            self._audio_show_sinks(self._audio_state)
        self.audio_status.set_label(
            "Bluetooth csatlakozáskor automatikusan rá fog váltani" if new_val
            else "Bluetooth csatlakozáskor marad a jelenlegi hangkimenet")

    def _audio_select_output(self, kind):
        if self._audio_switching:
            return
        self._audio_switching = True
        self.audio_bt_btn.set_sensitive(False)
        self.audio_hdmi_btn.set_sensitive(False)
        self.audio_status.set_label(
            "Váltás Bluetooth hangszóróra (minden hang átmozgatása)…" if kind == "bt"
            else "Váltás Kijelző (HDMI) kimenetre (minden hang átmozgatása)…")
        bt_mac = (self._audio_state or {}).get("bt_mac") or (self.m.SETTINGS.get("audio") or {}).get("bt_last_mac") or None

        def work():
            ok, msg, new_st = pth_audio.switch_output(kind, bt_mac=bt_mac)
            GLib.idle_add(self._audio_after_sink_change, ok, msg, new_st)
        threading.Thread(target=work, daemon=True).start()

    def _audio_after_sink_change(self, _ok, msg, new_st):
        self._audio_switching = False
        self.audio_status.set_label(msg)
        self._audio_show_sinks(new_st)
        self.app._vol_read()
        return False

    def _kc_refresh_ui(self):
        aud = self.m.SETTINGS.setdefault("audio", {})
        en = bool(aud.get("keyclick_enabled", True))
        vol = int(aud.get("keyclick_volume", 10))
        self.kc_info.set_label(
            f"Állapot: {'bekapcsolva' if en else 'kikapcsolva'} · hangerő: {vol}% (alap 10%)")
        self.m.btn_label(self.kc_toggle_btn, "Billentyűhang: be" if en else "Billentyűhang: ki")
        if en:
            self.kc_toggle_btn.add_css_class("on")
        else:
            self.kc_toggle_btn.remove_css_class("on")
        for p, b in self.kc_vol_btns.items():
            b.set_sensitive(en)
            if p == vol:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

    def _kc_toggle(self):
        aud = self.m.SETTINGS.setdefault("audio", {})
        aud["keyclick_enabled"] = not bool(aud.get("keyclick_enabled", True))
        pth_settings.save(self.m.SETTINGS)
        self._kc_refresh_ui()
        if aud["keyclick_enabled"]:
            pth_keyclick.play_click(aud.get("keyclick_volume", 10))
        self.audio_status.set_label(
            "Billentyűhang bekapcsolva" if aud["keyclick_enabled"] else "Billentyűhang kikapcsolva")

    def _kc_set_vol(self, pct):
        aud = self.m.SETTINGS.setdefault("audio", {})
        aud["keyclick_volume"] = pct
        pth_settings.save(self.m.SETTINGS)
        self._kc_refresh_ui()
        pth_keyclick.play_click(pct)
        self.audio_status.set_label(f"Billentyűhang hangereje: {pct}%")

    def _kc_test(self):
        vol = int((self.m.SETTINGS.get("audio") or {}).get("keyclick_volume", 10))
        ok = pth_keyclick.play_click(vol)
        self.audio_status.set_label(
            f"Próbahang lejátszva ({vol}%)" if ok else "Nem sikerült lejátszani (pacat)")

    # ==================================================================
    # 4. KIJELZŐ (display) + KÉPERNYŐ TISZTÍTÁSA (clean)
    # ==================================================================
    def _build_display(self):
        px = self.px
        page, content, self.disp_status = self._page("Kijelző")

        # Felbontás (meglévő display.py mechanizmus)
        _sect("FELBONTÁS", content)
        self.disp_info = _line_lbl("…")
        self.disp_info2 = _wrap_lbl("", ("info-s", "mono", "dim"), margin_bottom=px(6))
        self.disp_row = Gtk.Box(spacing=px(2), homogeneous=True)
        for w in (self.disp_info, self.disp_info2, self.disp_row):
            content.append(w)

        # Felületméret csúszka
        _sect("FELÜLETMÉRET", content)
        self.scale_info = _wrap_lbl("", ("info-s", "mono"))
        content.append(self.scale_info)
        self.scale_slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 80, 130, 5)
        self.scale_slider.set_draw_value(False)
        self.scale_slider.set_hexpand(True)
        self.scale_slider.add_css_class("touch-scale")
        self.scale_slider.connect("value-changed", self._on_scale_slider)
        content.append(self.scale_slider)

        srow = Gtk.Box(spacing=px(2), homogeneous=True)
        for txt, cb in (("− 5%", lambda: self._scale_nudge(-5)),
                        ("Alap (100%)", lambda: self._scale_set_pct(100)),
                        ("+ 5%", lambda: self._scale_nudge(5))):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, txt)
            b.connect("clicked", lambda _b, f=cb: f())
            srow.append(b)
        self.scale_apply_btn = Gtk.Button(css_classes=["chip", "on"])
        self.m.btn_label(self.scale_apply_btn, "Alkalmazás")
        self.scale_apply_btn.connect("clicked", lambda *_: self._scale_apply())
        srow.append(self.scale_apply_btn)
        content.append(srow)

        # Animációk
        _sect("ANIMÁCIÓK", content)
        self.anim_info = _wrap_lbl(
            "Finom oldalváltás, gombnyomás-visszajelzés és időzítő átmenet.",
            ("info-s", "mono", "dim"),
        )
        content.append(self.anim_info)
        arow = Gtk.Box(spacing=px(2), homogeneous=True)
        self.anim_on_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.anim_on_btn, "Animációk: be")
        self.anim_on_btn.connect("clicked", lambda *_: self._anim_set(True))
        self.anim_off_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.anim_off_btn, "Animációk: ki")
        self.anim_off_btn.connect("clicked", lambda *_: self._anim_set(False))
        arow.append(self.anim_on_btn)
        arow.append(self.anim_off_btn)
        content.append(arow)

        # Képernyő tisztítása
        _sect("KÉPERNYŐ TISZTÍTÁSA", content)
        content.append(_wrap_lbl(
            "30 másodpercre kikapcsolja az érintéseket, hogy nyugodtan letörölhesd a kijelzőt.",
            ("info-s", "mono", "dim"),
        ))
        clean_btn = Gtk.Button(css_classes=["row"])
        self.m.btn_label(clean_btn, "Képernyő tisztítása (30 mp érintészár)", xalign=0.0)
        clean_btn.connect("clicked", lambda *_: self.start_clean_lock())
        content.append(clean_btn)
        return page

    def refresh_display(self):
        self._disp_read()
        ds = self.m.display_state()
        cur_f = float(ds.get("scale_factor") or 1.0)
        self._scale_pending = cur_f
        self._scale_updating = True
        self.scale_slider.set_value(round(cur_f * 100))
        self._scale_updating = False
        self._scale_update_label()
        self._anim_refresh_ui()

    def _disp_read(self):
        def done(_rc, out, _err):
            try:
                self._disp_show(json.loads(out))
            except ValueError:
                self._disp_show(None)
        self.m.run_async(["python3", self.m.DISPLAY_SCRIPT, "modes"], done, 15)

    def _disp_show(self, d):
        cur = d.get("current") if d else None
        if not cur:
            if self._disp_modes_sig != "none":
                self._disp_modes_sig = "none"
                self.m.clear(self.disp_row)
            self.disp_info.set_label("a felbontás most nem állítható")
            self.disp_info2.set_label("(nincs wlr-randr, vagy nem panel módban fut)")
            return
        w, h, r = cur
        hz = f" · {r:.0f} Hz" if r else ""
        self.disp_info.set_label(f"{w}×{h}{hz} · tényleges UI_SCALE {self.m.num(self.m.UI_SCALE, 2)}×")
        modes = d.get("modes") or []
        self.disp_info2.set_label(
            "kisebb felbontás = kisebb GPU-terhelés, a fizikai méretek maradnak"
            if len(modes) > 1 else "a kijelző csak ezt a módot kínálja")
        sig = ((w, h), tuple((m_item["w"], m_item["h"]) for m_item in modes))
        if sig != self._disp_modes_sig:
            self._disp_modes_sig = sig
            self.m.clear(self.disp_row)
            for m_item in modes:
                b = Gtk.Button(css_classes=["chip"])
                self.m.btn_label(b, f"{m_item['w']}×{m_item['h']}")
                if (m_item["w"], m_item["h"]) == (w, h):
                    b.add_css_class("on")
                b.connect("clicked", lambda _b, mm=m_item, c=(w, h): self._disp_set(mm, c))
                self.disp_row.append(b)
        self._disp_cur_width = w
        self._scale_update_label()

    def _disp_set(self, m_item, cur):
        if (m_item["w"], m_item["h"]) == cur:
            return
        self.disp_status.set_label(f"váltás {m_item['w']}×{m_item['h']}-ra… (a felület újraindul)")
        for b in self.m.iter_children(self.disp_row):
            b.set_sensitive(False)
        self.m.spawn(["python3", self.m.DISPLAY_SCRIPT, "set", f"{m_item['w']}x{m_item['h']}"])

    def _on_scale_slider(self, slider):
        if self._scale_updating:
            return
        pct = int(round(slider.get_value() / 5.0) * 5)
        self._scale_pending = round(pct / 100.0, 2)
        self._scale_update_label()

    def _scale_nudge(self, delta):
        pct = max(80, min(130, int(round(self._scale_pending * 100)) + delta))
        self._scale_set_pct(pct)

    def _scale_set_pct(self, pct):
        self._scale_pending = round(pct / 100.0, 2)
        self._scale_updating = True
        self.scale_slider.set_value(pct)
        self._scale_updating = False
        self._scale_update_label()

    def _scale_update_label(self):
        cur_f = float(self.m.display_state().get("scale_factor") or 1.0)
        w = getattr(self, "_disp_cur_width", None)
        if not w:
            mode_s = str(self.m.display_state().get("mode") or "1920x1080")
            try:
                w = int(mode_s.split("x")[0])
            except ValueError:
                w = 1920
        final_scale = w / 1920.0 * self._scale_pending
        pct = int(round(self._scale_pending * 100))
        changed = abs(self._scale_pending - cur_f) >= 0.005
        note = " · módosítva – koppints az Alkalmazásra" if changed else " · jelenlegi érték"
        self.scale_info.set_label(
            f"Felhasználói méret: {pct}% · végső UI_SCALE: {self.m.num(final_scale, 2)}×{note}")
        self.scale_apply_btn.set_sensitive(changed)

    def _scale_apply(self):
        f = self._scale_pending
        self.disp_status.set_label(f"felületméret ({int(round(f * 100))}%) alkalmazása… (a felület újraindul)")
        self.scale_apply_btn.set_sensitive(False)
        self.m.spawn(["python3", self.m.DISPLAY_SCRIPT, "scale", f"{f:.2f}"])

    def _anim_refresh_ui(self):
        on = bool((self.m.SETTINGS.get("display") or {}).get("animations", True))
        for b, active in ((self.anim_on_btn, on), (self.anim_off_btn, not on)):
            if active:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

    def _anim_set(self, on):
        self.m.SETTINGS.setdefault("display", {})["animations"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        self.app.apply_animations()
        self._anim_refresh_ui()
        self.disp_status.set_label("Animációk bekapcsolva" if on else "Animációk kikapcsolva")

    def _build_clean(self):
        px = self.px
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(24),
            css_classes=["page", "clean-lock"],
            valign=Gtk.Align.FILL, halign=Gtk.Align.FILL,
        )
        inner = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(18),
            valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, vexpand=True,
        )
        inner.append(_lbl("Képernyő tisztítása", ("ask-title",), xalign=0.5))
        inner.append(_lbl("Az érintőképernyő zárolva van. Nyugodtan letörölheted.",
                          ("info", "mono", "dim"), xalign=0.5))
        self.clean_count = _lbl(str(CLEAN_SECONDS), ("ask-count",), xalign=0.5)
        inner.append(self.clean_count)
        inner.append(_lbl("másodperc múlva automatikusan felold", ("info-s", "mono", "dim"), xalign=0.5))
        page.append(inner)
        return page

    def start_clean_lock(self):
        self._clean_left = CLEAN_SECONDS
        self.clean_count.set_label(str(self._clean_left))
        self.app.show("clean")
        if self._clean_src:
            GLib.source_remove(self._clean_src)
        self._clean_src = GLib.timeout_add_seconds(1, self._clean_tick)

    def _clean_tick(self):
        if self.app.stack.get_visible_child_name() != "clean":
            self._clean_src = 0
            return False
        self._clean_left -= 1
        if self._clean_left <= 0:
            self._clean_src = 0
            self.app.show("display", push=False)
            self.disp_status.set_label("Érintészár feloldva")
            return False
        self.clean_count.set_label(str(self._clean_left))
        return True

    def stop_clean_lock(self):
        if self._clean_src:
            GLib.source_remove(self._clean_src)
            self._clean_src = 0
        self.app.show("display", push=False)

    # ==================================================================
    # 5. KEZDŐLAP (home_cfg)
    # ==================================================================
    def _build_home_cfg(self):
        px = self.px
        page, content, self.home_cfg_status = self._page("Kezdőlap")

        # Csempék
        _sect("KEZDŐLAPI CSEMPÉK", content)
        self.hc_tiles_info = _wrap_lbl("…", ("info-s", "mono", "dim"))
        content.append(self.hc_tiles_info)
        self.hc_tiles_btn = Gtk.Button(css_classes=["row"])
        self.m.btn_label(self.hc_tiles_btn, "Csempék szerkesztése (sorrend, új, törlés) ›", xalign=0.0)
        self.hc_tiles_btn.connect("clicked", lambda *_: self._open_tiles_editor())
        content.append(self.hc_tiles_btn)

        # Hely és napkelte
        _sect("HELY ÉS NAPKELTE / NAPNYUGTA", content)
        self.hc_loc_summary = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.hc_loc_summary)

        city_grid = Gtk.Box(spacing=px(2), homogeneous=True)
        for cname, lat, lon in COMMON_CITIES[:3]:
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, cname)
            b.connect("clicked", lambda _b, n=cname, la=lat, lo=lon: self._hc_pick_city(n, la, lo))
            city_grid.append(b)
        content.append(city_grid)

        city_grid2 = Gtk.Box(spacing=px(2), homogeneous=True)
        for cname, lat, lon in COMMON_CITIES[3:]:
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, cname)
            b.connect("clicked", lambda _b, n=cname, la=lat, lo=lon: self._hc_pick_city(n, la, lo))
            city_grid2.append(b)
        content.append(city_grid2)

        loc_form = Gtk.Box(spacing=px(6), margin_top=px(4))
        self.hc_city_entry = Gtk.Entry(placeholder_text="Város neve", hexpand=True)
        self.hc_lat_entry = Gtk.Entry(placeholder_text="Szélesség (pl. 47.50)", width_chars=12)
        self.hc_lon_entry = Gtk.Entry(placeholder_text="Hosszúság (pl. 19.04)", width_chars=12)
        loc_save = Gtk.Button(css_classes=["back", "on"], label="Mentés")
        loc_save.connect("clicked", lambda *_: self._hc_save_location())
        for w in (self.hc_city_entry, self.hc_lat_entry, self.hc_lon_entry, loc_save):
            loc_form.append(w)
        content.append(loc_form)

        # Időzóna
        _sect("IDŐZÓNA", content)
        self.hc_tz_info = _line_lbl("…")
        content.append(self.hc_tz_info)
        tz_row1 = Gtk.Box(spacing=px(2), homogeneous=True)
        tz_row2 = Gtk.Box(spacing=px(2), homogeneous=True)
        self.hc_tz_btns = {}
        for i, tz in enumerate(COMMON_TIMEZONES):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, tz.replace("Europe/", ""))
            b.connect("clicked", lambda _b, z=tz: self._set_timezone(z, self.home_cfg_status))
            self.hc_tz_btns[tz] = b
            (tz_row1 if i < 3 else tz_row2).append(b)
        content.append(tz_row1)
        content.append(tz_row2)

        # Home Assistant címe
        _sect("HOME ASSISTANT CÍME", content)
        ha_row = Gtk.Box(spacing=px(6))
        self.hc_ha_entry = Gtk.Entry(placeholder_text="http://homeassistant.local:8123", hexpand=True)
        ha_save = Gtk.Button(css_classes=["back", "on"], label="Mentés")
        ha_save.connect("clicked", lambda *_: self._hc_save_ha())
        ha_row.append(self.hc_ha_entry)
        ha_row.append(ha_save)
        content.append(ha_row)
        return page

    def _open_tiles_editor(self):
        if self.app.stack.get_child_by_name("tiles") is not None:
            self.app.show("tiles")
        else:
            self.home_cfg_status.set_label("A csempeszerkesztő hamarosan elérhető")

    def refresh_home_cfg(self):
        cfg = self.m.SETTINGS
        active = [t.get("name", "") for t in cfg.get("tiles", []) if t.get("enabled", True)]
        self.hc_tiles_info.set_label(
            f"{len(active)} aktív csempe (1–12 lehet): " + ", ".join(active[:8]))
        loc = cfg.get("location") or {}
        name = loc.get("name", "Budapest")
        lat = float(loc.get("lat", 47.4979))
        lon = float(loc.get("lon", 19.0402))
        rise, sset = self.m.sun_events(self.m.now().date())
        sun_s = f" · ma napkelte {self.m.hm(rise)}, napnyugta {self.m.hm(sset)}" if rise and sset else ""
        self.hc_loc_summary.set_label(f"{name} ({lat:.4f}, {lon:.4f}){sun_s}")
        self.hc_city_entry.set_text(name)
        self.hc_lat_entry.set_text(f"{lat:.4f}")
        self.hc_lon_entry.set_text(f"{lon:.4f}")

        tz = cfg.get("timezone", "Europe/Budapest")
        self.hc_tz_info.set_label(f"Aktuális időzóna: {tz}")
        for z, b in self.hc_tz_btns.items():
            if z == tz:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")
        self.hc_ha_entry.set_text(cfg.get("home_assistant_url", ""))

    def _hc_pick_city(self, name, lat, lon):
        self.m.SETTINGS["location"] = {"name": name, "lat": lat, "lon": lon}
        pth_settings.save(self.m.SETTINGS)
        self.app._recolor()
        self.refresh_home_cfg()
        self.home_cfg_status.set_label(f"Hely mentve: {name}")

    def _hc_save_location(self):
        name = self.hc_city_entry.get_text().strip() or "Saját hely"
        try:
            lat = float(self.hc_lat_entry.get_text().strip().replace(",", "."))
            lon = float(self.hc_lon_entry.get_text().strip().replace(",", "."))
        except ValueError:
            self.home_cfg_status.set_label("Hibás koordináta – számot adj meg (pl. 47.4979)")
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self.home_cfg_status.set_label("A szélesség −90..90, a hosszúság −180..180 között lehet")
            return
        self.m.set_osk_visible(False)
        self._hc_pick_city(name, lat, lon)

    def _hc_save_ha(self):
        url = self.hc_ha_entry.get_text().strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            url = "http://" + url
        if not url:
            self.home_cfg_status.set_label("Adj meg egy érvényes címet")
            return
        self.m.set_osk_visible(False)
        self.m.SETTINGS["home_assistant_url"] = url
        pth_settings.save(self.m.SETTINGS)
        self.app.reload_tiles()
        self.home_cfg_status.set_label(f"Home Assistant cím mentve: {url}")

    def _set_timezone(self, tz, status_lbl):
        self.m.SETTINGS["timezone"] = tz
        pth_settings.save(self.m.SETTINGS)
        status_lbl.set_label(f"Időzóna beállítása: {tz}…")

        def done(rc, _o, err):
            if rc == 0:
                os.environ["TZ"] = tz
                if hasattr(time, "tzset"):
                    time.tzset()
                self.app._tick()
                self.app._recolor()
                status_lbl.set_label(f"Időzóna beállítva: {tz}")
            else:
                e = err.strip().splitlines()
                status_lbl.set_label("Időzóna mentve, rendszerhiba: " + (e[-1] if e else "nincs jogosultság"))
            self.refresh_home_cfg()
            self.refresh_sys_cfg()
        self.m.run_async(self.m.root_cmd("timezone", tz), done, 10)

    # ==================================================================
    # 7. TELJESÍTMÉNY ÉS HŰTÉS (perf)
    # ==================================================================
    def _build_perf(self):
        px = self.px
        page, content, self.perf_status = self._page("Teljesítmény és hűtés")

        # Ventilátor
        _sect("VENTILÁTOR", content)
        self.fan_info = _line_lbl("…")
        self.fan_info2 = _line_lbl("", ("info-s", "mono", "dim"), margin_bottom=px(8))
        content.append(self.fan_info)
        content.append(self.fan_info2)
        self.fan_btns = {}
        auto = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(auto, "Automatikus")
        auto.connect("clicked", lambda *_: self.app._fan_set("auto"))
        self.fan_btns["auto"] = auto
        content.append(auto)
        frow = Gtk.Box(spacing=px(2), homogeneous=True)
        for pct in self.m.FAN_STEPS:
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, f"{pct}%")
            b.connect("clicked", lambda _b, k=pct: self.app._fan_set(k))
            self.fan_btns[pct] = b
            frow.append(b)
        content.append(frow)

        # CPU / GPU órajel (a meglévő próbaidő-logikával)
        _sect("CPU ÉS GPU ÓRAJEL", content)
        self.clk_btn, self.clk_info = {}, {}
        for t in ("cpu", "gpu"):
            self.clk_info[t] = _wrap_lbl("…", ("info-s", "mono"))
            content.append(self.clk_info[t])
        self.clk_msg = _wrap_lbl("", ("info-s", "mono", "dim"), margin_bottom=px(8))
        content.append(self.clk_msg)
        crow = Gtk.Box(spacing=px(2), homogeneous=True)
        for t in ("cpu", "gpu"):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, "…")
            b.connect("clicked", lambda _b, tt=t: self.app._clock_open(tt))
            pop = Gtk.Popover(has_arrow=False, position=Gtk.PositionType.TOP)
            pop.set_parent(b)
            self.clk_btn[t] = (b, pop)
            crow.append(b)
        content.append(crow)
        self.clk_save = Gtk.Button(css_classes=["row", "danger"], margin_top=px(2))
        self.m.btn_label(self.clk_save, "Mentés és újraindítás", xalign=0.0)
        self.clk_save.connect("clicked", self.app._clock_save_clicked)
        content.append(self.clk_save)

        # Táptípus
        _sect("TÁPTÍPUS", content)
        self.psu_info = _wrap_lbl("…", ("info-s", "mono", "dim"), margin_bottom=px(8))
        content.append(self.psu_info)
        prow = Gtk.Box(spacing=px(2), homogeneous=True)
        self.psu_off_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.psu_off_btn, "Gyári táp (USB-PD 5 A)")
        self.psu_off_btn.connect("clicked", lambda *_: self._psu_set("official"))
        self.psu_non_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.psu_non_btn, "Nem gyári táp (DC-DC)")
        self.psu_non_btn.connect("clicked", lambda *_: self._psu_set("non_official"))
        prow.append(self.psu_off_btn)
        prow.append(self.psu_non_btn)
        content.append(prow)
        return page

    def refresh_perf(self, slow=True):
        self.app._fan_show()
        self.app._clock_show()
        self._psu_show()

    def _psu_show(self):
        psu = self.m.SETTINGS.get("power_supply", "official")
        if self._psu_detected_cache is None:
            self._psu_detected_cache = pth_settings.detect_power_supply()
        detected = self._psu_detected_cache
        volt, _thr = getattr(self.app, "power_info", (None, None))
        vtxt = f"{self.m.num(volt, 2)} V" if volt else "? V"
        cfg_txt = "usb_max_current_enable=1 jelen van a config.txt-ben" if detected == "non_official" else "usb_max_current_enable=1 nincs a config.txt-ben"
        self.psu_info.set_label(
            f"Jelenlegi feszültség: {vtxt} · {cfg_txt}. "
            "Nem gyári / DC-DC tápnál az usb_max_current_enable=1 kötelező; a meglévő sort a rendszer biztonságból sosem törli.")
        for b, on in ((self.psu_off_btn, psu == "official"), (self.psu_non_btn, psu == "non_official")):
            if on:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

    def _psu_set(self, mode):
        self.m.SETTINGS["power_supply"] = mode
        pth_settings.save(self.m.SETTINGS)
        self._psu_detected_cache = None
        self._psu_show()
        if mode == "non_official":
            def done(rc, _o, err):
                self._psu_detected_cache = None
                if rc == 0:
                    self.perf_status.set_label("Nem gyári táp mentve (usb_max_current_enable=1 biztosítva)")
                else:
                    e = err.strip().splitlines()
                    self.perf_status.set_label("Mentve, config.txt: " + (e[-1] if e else "nem sikerült"))
                self._psu_show()
            self.m.run_async(self.m.root_cmd("psu", "non_official"), done, 10)
        else:
            self.perf_status.set_label("Gyári táp mód mentve (az usb_max_current_enable=1 biztonságból érintetlen maradt)")

    # ==================================================================
    # 8. RENDSZER (sys_cfg)
    # ==================================================================
    def _build_sys_cfg(self):
        px = self.px
        page, content, self.sys_cfg_status = self._page("Rendszer")

        # Dátum és időzóna
        _sect("DÁTUM ÉS IDŐZÓNA", content)
        self.sys_time_lbl = _wrap_lbl("…", ("info", "mono"))
        content.append(self.sys_time_lbl)
        tz_r1 = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        tz_r2 = Gtk.Box(spacing=px(2), homogeneous=True)
        self.sys_tz_btns = {}
        for i, tz in enumerate(COMMON_TIMEZONES):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, tz.replace("Europe/", ""))
            b.connect("clicked", lambda _b, z=tz: self._set_timezone(z, self.sys_cfg_status))
            self.sys_tz_btns[tz] = b
            (tz_r1 if i < 3 else tz_r2).append(b)
        content.append(tz_r1)
        content.append(tz_r2)

        # Frissítés szekció (5. részben az updates.py tölti meg a Linux frissítést)
        _sect("FRISSÍTÉS", content)
        self.updates_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        content.append(self.updates_box)
        self._build_updates_placeholder()

        # Műveletek (GNOME, Android)
        _sect("MŰVELETEK", content)
        content.append(self.app._action(
            "Asztal (GNOME) – kilépés után ide jössz vissza", self.app._to_desktop))
        self.android_auto_btn = Gtk.Button(css_classes=["row"])
        self.m.btn_label(self.android_auto_btn, "Android automatikus indítása: Ki", xalign=0.0)
        self.android_auto_btn.connect("clicked", lambda *_: self._sys_toggle_android_autostart())
        content.append(self.android_auto_btn)
        content.append(self.app._action(
            "Android leállítása (memória felszabadítás)", self.app._android_stop))
        return page

    def _sys_toggle_android_autostart(self):
        and_cfg = self.m.SETTINGS.setdefault("android", {})
        new_val = not bool(and_cfg.get("autostart", False))
        and_cfg["autostart"] = new_val
        pth_settings.save(self.m.SETTINGS)
        self._sys_refresh_android_autostart()
        self.sys_cfg_status.set_label(
            "Android automatikus indítása bekapcsolva (kezdőlap után indul)" if new_val
            else "Android automatikus indítása kikapcsolva"
        )

    def _sys_refresh_android_autostart(self):
        if not hasattr(self, "android_auto_btn"):
            return
        installed = pth_android.is_installed()
        on = bool((self.m.SETTINGS.get("android") or {}).get("autostart", False))
        self.android_auto_btn.set_sensitive(installed)
        if not installed:
            self.m.btn_label(self.android_auto_btn, "Android automatikus indítása (nincs telepítve)", xalign=0.0)
            self.android_auto_btn.remove_css_class("on")
            return
        self.m.btn_label(
            self.android_auto_btn,
            "Android automatikus indítása: Be (indulás után késleltetve)" if on
            else "Android automatikus indítása: Ki",
            xalign=0.0,
        )
        if on:
            self.android_auto_btn.add_css_class("on")
        else:
            self.android_auto_btn.remove_css_class("on")

    def _build_updates_placeholder(self):
        self.m.clear(self.updates_box)
        self.updates_box.append(_wrap_lbl("Linux: frissítések ellenőrzése előkészítve", ("info-s", "mono")))
        self.updates_box.append(_wrap_lbl("pi5-touch-home: GitHub után", ("info-s", "mono", "dim")))

    def _sys_update_clock(self):
        n = self.m.now()
        tz = self.m.SETTINGS.get("timezone", "Europe/Budapest")
        self.sys_time_lbl.set_label(
            f"{n.year}. {self.m.HONAPOK[n.month - 1]} {n.day}., {self.m.NAPOK[n.weekday()]} · "
            f"{n.strftime('%H:%M:%S')} ({tz})")

    def refresh_sys_cfg(self):
        self._sys_update_clock()
        tz = self.m.SETTINGS.get("timezone", "Europe/Budapest")
        for z, b in self.sys_tz_btns.items():
            if z == tz:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")
        self._sys_refresh_android_autostart()
        if self.updates_widget is not None:
            self.updates_widget.refresh()

    # ==================================================================
    # 9. NÉVJEGY (about) – 7 koppintás a Verzióra → Fejlesztői mód
    # ==================================================================
    def _build_about(self):
        px = self.px
        page, content, self.about_status = self._page("Névjegy")

        # Verzió gomb (7-szer koppintva fejlesztői mód!)
        self.about_ver_btn = Gtk.Button(css_classes=["row"])
        vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        vb.append(_line_lbl("VERZIÓ ÉS RENDSZERÁLLAPOT", ("key", "mono")))
        self.about_ver_lbl = _line_lbl("…", ("info", "mono"))
        vb.append(self.about_ver_lbl)
        self.about_ver_btn.set_child(vb)
        self.about_ver_btn.connect("clicked", lambda *_: self._on_version_tap())
        content.append(self.about_ver_btn)

        _sect("GÉP ADATAI", content)
        self.about_info = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.about_info)

        _sect("SSD / TÁRHELY", content)
        self.about_ssd = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.about_ssd)

        _sect("INDULÁSI IDŐ", content)
        self.about_boot = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.about_boot)
        return page

    def _on_version_tap(self):
        now_t = time.monotonic()
        if now_t - self._ver_last_tap > 3.0:
            self._ver_taps = 0
        self._ver_last_tap = now_t
        if self.m.SETTINGS.get("developer_mode"):
            self.about_status.set_label("Már fejlesztő vagy (Fejlesztői beállítások aktívak)")
            return
        self._ver_taps += 1
        left = 7 - self._ver_taps
        if left <= 0:
            self._ver_taps = 0
            self.m.SETTINGS["developer_mode"] = True
            pth_settings.save(self.m.SETTINGS)
            if self._dev_row_btn is not None:
                self._dev_row_btn.set_visible(True)
            self.about_status.set_label("Már fejlesztő vagy – megjelent a Fejlesztői beállítások menüpont")
        elif left <= 4:
            self.about_status.set_label(f"Még {left} koppintás a fejlesztői módhoz")

    def _refresh_ip_async(self):
        now_m = time.monotonic()
        if self._ip_fetching or (self._ip_cache is not None and now_m - self._ip_ts < 10.0):
            return
        self._ip_fetching = True

        def done(rc, out, _err):
            self._ip_fetching = False
            self._ip_ts = time.monotonic()
            ips = out.split() if rc == 0 else []
            self._ip_cache = ips[0] if ips else ""
            cur = self.app.stack.get_visible_child_name()
            if cur == "about":
                self.refresh_about(slow=False)
            elif cur == "dev":
                self.refresh_dev(slow=False)

        self.m.run_async(["hostname", "-I"], done, 5)

    def refresh_about(self, slow=True):
        if slow:
            self.app._check_read()
            self._ssd_read_about()
            self._boot_read_about()
            self._refresh_ip_async()
        ip = "…" if self._ip_cache is None else (self._ip_cache or "nincs hálózat")
        temp = self.m.read_int("/sys/class/thermal/thermal_zone0/temp")
        now_mhz, set_mhz = getattr(self.app, "clock_info", (None, None))
        ver = self.m.version_text()
        chk = self.app.check_summary or "ellenőrzés…"
        self.about_ver_lbl.set_label(f"{ver} · {chk}")
        lines = [
            f"IP-cím       {ip}",
            f"CPU          {self.m.cpu_clock_text(now_mhz, set_mhz)}",
            f"Hőmérséklet  {f'{temp / 1000:.0f} °C' if temp else '? °C'}",
            f"Memória      {self.app._ram()}",
        ]
        self.about_info.set_label("\n".join(lines))

    def _ssd_read_about(self):
        def work():
            txt = self.app._ssd_collect_text()
            GLib.idle_add(self.about_ssd.set_label, txt)
        threading.Thread(target=work, daemon=True).start()

    def _boot_read_about(self):
        hist = self.m.load_json(self.m.BOOT_LOG, [])
        if hist:
            last = hist[-1]
            self.about_boot.set_label(
                f"A kezdőlap {self.m.num(last['launcher'])} mp-cel a kernel indulása után jelent meg "
                f"({last.get('when', '')}).")
        else:
            self.about_boot.set_label("Még nincs rögzített indulási idő.")

    # ==================================================================
    # 10. FEJLESZTŐI BEÁLLÍTÁSOK (dev) – rejtett, elrejthető
    # ==================================================================
    def _build_dev(self):
        px = self.px
        page, content, self.dev_status = self._page("Fejlesztői beállítások")

        hide_btn = Gtk.Button(css_classes=["row"])
        self.m.btn_label(hide_btn, "Fejlesztői beállítások elrejtése", xalign=0.0)
        hide_btn.connect("clicked", lambda *_: self._dev_hide())
        content.append(hide_btn)

        # Feszültség részletesen + throttled
        _sect("FESZÜLTSÉG ÉS THROTTLED", content)
        self.dev_power_info = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.dev_power_info)

        # Hibanapló
        _sect("HIBANAPLÓ", content)
        self.dev_err_info = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.dev_err_info)
        b_err_clr = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(b_err_clr, "Hibanapló törlése")
        b_err_clr.connect("clicked", lambda *_: self._dev_clear_errors())
        content.append(b_err_clr)

        # SSD-sebességmérés
        _sect("SSD-SEBESSÉGMÉRÉS", content)
        self.speed_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.speed_btn, f"Sebességmérés ({self.m.SPEED_MB} MB)")
        self.speed_btn.connect("clicked", lambda *_: self.app._speed_start())
        content.append(self.speed_btn)
        self.speed_info = _wrap_lbl(self.app._speed_text(), ("info-s", "mono", "dim"))
        content.append(self.speed_info)

        # Mérések (pi5-touch-home-measure)
        _sect("TERHELÉSMÉRÉS (pi5-touch-home-measure)", content)
        mrow = Gtk.Box(spacing=px(2), homogeneous=True)
        self.meas_15_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.meas_15_btn, "15 mp mérés")
        self.meas_15_btn.connect("clicked", lambda *_: self._dev_run_measure(15))
        self.meas_60_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.meas_60_btn, "60 mp mérés")
        self.meas_60_btn.connect("clicked", lambda *_: self._dev_run_measure(60))
        mrow.append(self.meas_15_btn)
        mrow.append(self.meas_60_btn)
        content.append(mrow)
        self.dev_meas_info = _wrap_lbl("…", ("info-s", "mono", "dim"))
        content.append(self.dev_meas_info)

        # SSH / VNC parancsok
        _sect("SSH ÉS VNC ELÉRÉS", content)
        self.dev_ssh_info = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.dev_ssh_info)

        # Indulási részletek
        _sect("INDULÁSI RÉSZLETEK", content)
        self.boot_info = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.boot_info)
        return page

    def _dev_hide(self):
        self.m.SETTINGS["developer_mode"] = False
        pth_settings.save(self.m.SETTINGS)
        if self._dev_row_btn is not None:
            self._dev_row_btn.set_visible(False)
        self.app.show("settings")
        self.menu_status.set_label("Fejlesztői beállítások elrejtve (Névjegy › Verzió 7 koppintással visszahozható)")

    def refresh_dev(self, slow=True):
        volt, thr = getattr(self.app, "power_info", (None, None))
        psu = "nem gyári (DC-DC)" if self.m.SETTINGS.get("power_supply") == "non_official" else "gyári (USB-PD)"
        vtxt = f"{self.m.num(volt, 2)} V" if volt else "? V"
        self.dev_power_info.set_label(
            f"EXT5V: {vtxt} · táptípus: {psu}\n"
            f"throttled: {_throttled_explain(thr)}"
        )
        self.speed_info.set_label(self.app._speed_text())
        self._dev_refresh_errors()
        self._dev_refresh_measures()

        if slow:
            self._refresh_ip_async()
        ip = self._ip_cache or None
        host = socket.gethostname().split(".")[0] or "raspberrypi"
        user = os.environ.get("USER", "felhasznalo")
        target = ip or ("…" if self._ip_cache is None else f"{host}.local")
        self.dev_ssh_info.set_label(
            f"SSH: ssh {user}@{target}\n"
            f"VNC: ssh -L 5900:localhost:5900 {user}@{target}"
        )
        if slow:
            self._dev_read_adc_extra()
            self.app._boot_read()

    def _dev_read_adc_extra(self):
        def done(_rc, out, _e):
            vcore = None
            for ln in out.splitlines():
                if "VDD_CORE_V" in ln and "=" in ln:
                    vcore = ln.split("=")[-1].strip()
            if vcore:
                cur = self.dev_power_info.get_label()
                if "VDD_CORE" not in cur:
                    self.dev_power_info.set_label(cur + f"\nVDD_CORE: {vcore}")
        self.m.run_async(
            ["sh", "-c", "V=vcgencmd; $V get_throttled >/dev/null 2>&1 || V='sudo -n vcgencmd'; $V pmic_read_adc VDD_CORE_V"],
            done, 6,
        )

    def _dev_refresh_errors(self):
        try:
            with open(self.m.ERR_LOG, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            self.dev_err_info.set_label("Nincs hibanapló (minden tiszta).")
            return
        blocks = [b.strip() for b in text.split("--- ") if b.strip()]
        if not blocks:
            self.dev_err_info.set_label("Nincs bejegyzés a hibanaplóban.")
            return
        last_lines = blocks[-1].splitlines()
        head = last_lines[0] if last_lines else ""
        tail = "\n".join(last_lines[-6:]) if len(last_lines) > 1 else ""
        self.dev_err_info.set_label(
            f"Összesen {len(blocks)} bejegyzés · utolsó: {head}\n{tail}")

    def _dev_clear_errors(self):
        try:
            os.remove(self.m.ERR_LOG)
        except OSError:
            pass
        self._dev_refresh_errors()
        self.dev_status.set_label("Hibanapló törölve")

    def _dev_refresh_measures(self):
        try:
            with open(MEASURE_LOG, encoding="utf-8") as f:
                lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
        except OSError:
            lines = []
        if not lines:
            self.dev_meas_info.set_label("Még nincs mentett mérés (~/.cache/pi5-touch-home/measurements.txt).")
        else:
            self.dev_meas_info.set_label("\n".join(lines[-4:]))

    def _dev_run_measure(self, seconds):
        if self._measure_running:
            return
        self._measure_running = True
        self.meas_15_btn.set_sensitive(False)
        self.meas_60_btn.set_sensitive(False)
        self.dev_status.set_label(f"{seconds} mp-es terhelésmérés fut…")

        def done(rc, out, err):
            self._measure_running = False
            self.meas_15_btn.set_sensitive(True)
            self.meas_60_btn.set_sensitive(True)
            if rc == 0:
                self.dev_status.set_label("Mérés elkészült és elmentve")
            else:
                e = (err or out).strip().splitlines()
                self.dev_status.set_label("Mérés hiba: " + (e[-1] if e else "nem sikerült"))
            self._dev_refresh_measures()
        self.m.run_async(["pi5-touch-home-measure", str(seconds), "felület"], done, seconds + 25)
