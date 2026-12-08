#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Hang (v0.3).

Hangerő: főzőlap-csúszka 5%-os fokozatokkal (ugyanaz az elem, mint a Felületméret), alatta
Némítás kapcsoló. Hangkimenet: Kijelző (HDMI) / Bluetooth rádiólista, automatikus
Bluetooth-váltás kapcsoló, átjáró a Hálózat › Bluetooth oldalra. Billentyűhang: kapcsoló,
hangerő-választó, próbahang. A PipeWire / PulseAudio hívások háttérszálon futnak.
"""
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import audio as pth_audio  # noqa: E402
import ds  # noqa: E402
import keyclick as pth_keyclick  # noqa: E402
import settings as pth_settings  # noqa: E402

KEYCLICK_STEPS = (5, 10, 20, 35, 50)
VOL_LO, VOL_HI, VOL_STEP = 0, 100, 5
VOL_SEND_MS = 80     # húzás közben legfeljebb ennyi ms-enként megy wpctl hívás


class SoundCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._vol_pending = None
        self._vol_src = 0
        self._vol_user_ts = 0
        self._switching = False
        self._state = None
        self._reading = False
        self.nav = ds.NavStack("root", self._build())

    # ------------------------------------------------------------------ felépítés
    def _build(self):
        page = ds.Page("Hang")
        self.page = page
        plate = page.section("Hangerő")
        self.vol_cell = ds.LevelCell("Hangerő", VOL_LO, VOL_HI, VOL_STEP, 40,
                                     fmt=lambda v: f"{int(v)}%", on_change=self._vol_changed,
                                     subtitle="Koppints egy fokozatra, vagy húzd az ujjad")
        plate.append(self.vol_cell.widget)
        self.mute_row = ds.SwitchRow("Némítás", "Minden hang elhallgat, a hangerő megmarad",
                                     on_toggle=self._mute_set)
        plate.append(self.mute_row.widget)

        plate = page.section("Hangkimenet")
        self.out_hdmi = ds.RadioRow("Kijelző (HDMI)", "A kijelző saját hangszórója",
                                    on_tap=lambda: self._select_output("hdmi"))
        self.out_bt = ds.RadioRow("Bluetooth", "Nincs csatlakoztatva",
                                  on_tap=lambda: self._select_output("bt"))
        plate.append(self.out_hdmi.widget)
        plate.append(self.out_bt.widget)
        self.auto_row = ds.SwitchRow("Váltás Bluetoothra csatlakozáskor",
                                     "Ha a hangszóró csatlakozik, magától rá vált; "
                                     "lekapcsoláskor vissza a kijelzőre",
                                     on_toggle=self._auto_set)
        plate.append(self.auto_row.widget)
        plate.append(ds.nav_row("Bluetooth-eszközök", "Párosítás, csatlakozás (Hálózat)",
                                on_tap=lambda: self.f.open("halozat/bluetooth", animate=True))
                     .widget)

        plate = page.section("Billentyűhang")
        self.kc_row = ds.SwitchRow("Billentyűhang", "Halk kattanás a képernyő-billentyűzet "
                                   "gombjain", on_toggle=self._kc_set)
        plate.append(self.kc_row.widget)
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        top = Gtk.Box(spacing=ds.dp(12))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                        valign=Gtk.Align.CENTER)
        texts.append(ds.label("Kattanás hangereje", ("ds-row-title",)))
        texts.append(ds.label("Alap: 10%", ("ds-row-sub",)))
        top.append(texts)
        top.append(ds.button("Próbahang", self._kc_test))
        cell.append(top)
        self.kc_choice = ds.Choice([(p, f"{p}%") for p in KEYCLICK_STEPS], 10, self._kc_vol)
        cell.append(self.kc_choice.widget)
        self.kc_cell = cell
        plate.append(cell)
        return page.widget

    # ------------------------------------------------------------------ frissítés
    def on_show(self):
        self.app._vol_read()
        self.on_volume()
        self._kc_ui()
        self._auto_ui()
        self._read_state()

    def on_sub(self, _sub):
        pass

    def tick(self):
        if not self._switching:
            self.app._vol_read()
            self._read_state()

    def on_volume(self):
        """A launcher _vol_read()-je hívja (pl. a kezdőlap −/+ gombja után is)."""
        vol = getattr(self.app, "volume", None)
        muted = bool(getattr(self.app, "muted", False))
        # a felhasználó húzása közben (és utána rövid ideig) nem írjuk felül a csúszkát
        if vol is not None and GLib.get_monotonic_time() - self._vol_user_ts > 1_500_000:
            self.vol_cell.set_value(vol)
        self.mute_row.set_active(muted)
        self.vol_cell.widget.set_opacity(0.55 if muted else 1.0)

    def _read_state(self):
        if self._reading:
            return
        self._reading = True

        def work():
            st = pth_audio.get_audio_state()
            GLib.idle_add(self._show_state, st)
        threading.Thread(target=work, daemon=True).start()

    def _show_state(self, st):
        self._reading = False
        self._state = st
        active = st.get("active_kind")
        bt_conn = bool(st.get("bt_connected"))
        bt_name = st.get("bt_name") or ""
        self.out_hdmi.set_selected(active == "hdmi")
        self.out_bt.set_selected(active == "bt")
        self.out_hdmi.widget.set_sensitive(bool(st.get("hdmi_sink")) and not self._switching)
        self.out_bt.widget.set_sensitive(bt_conn and not self._switching)
        self.out_bt.set_subtitle(bt_name if bt_conn and bt_name else
                                 "Csatlakoztatva" if bt_conn else
                                 "Nincs csatlakoztatva hangszóró")
        self.out_hdmi.set_subtitle("A kijelző saját hangszórója" if st.get("hdmi_sink")
                                   else "Nem elérhető")
        return False

    # ------------------------------------------------------------------ hangerő
    def _vol_changed(self, v):
        self._vol_user_ts = GLib.get_monotonic_time()
        v = int(v)
        self.app.apply_volume_ui(v, getattr(self.app, "muted", False), from_sound=True)
        self._vol_pending = v
        if not self._vol_src:
            self._vol_src = GLib.timeout_add(VOL_SEND_MS, self._vol_send)

    def _vol_send(self):
        self._vol_src = 0
        v, self._vol_pending = self._vol_pending, None
        if v is not None:
            if getattr(self.app, "vol_popover", None) is not None:
                self.app.vol_popover.runner.set_volume(v)
            else:
                self.m.spawn(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@",
                              f"{v / 100:.2f}"])
        return False

    def _mute_set(self, on):
        self.app.apply_volume_ui(getattr(self.app, "volume", None), bool(on), from_sound=True)
        self.vol_cell.widget.set_opacity(0.55 if on else 1.0)
        self.page.set_status("Némítva" if on else "Hang visszakapcsolva")

        def done(_rc, _o, _e):
            self.app._vol_read()
        self.m.run_async(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if on else "0"],
                         done, 5)

    # ------------------------------------------------------------------ kimenet
    def _select_output(self, kind):
        st = self._state or {}
        if self._switching or st.get("active_kind") == kind:
            return
        self._switching = True
        self.out_hdmi.widget.set_sensitive(False)
        self.out_bt.widget.set_sensitive(False)
        self.page.set_busy(True, "Váltás Bluetooth hangszóróra…" if kind == "bt"
                           else "Váltás a kijelző hangszórójára…")
        bt_mac = st.get("bt_mac") or (self.m.SETTINGS.get("audio") or {}).get("bt_last_mac") or None
        test = bool(os.environ.get("PTH_TEST"))

        def work():
            if test:
                res = (True, "Teszt: váltás kihagyva", pth_audio.get_audio_state())
            else:
                res = pth_audio.switch_output(kind, bt_mac=bt_mac)
            GLib.idle_add(self._after_switch, *res)
        threading.Thread(target=work, daemon=True).start()

    def _after_switch(self, _ok, msg, new_st):
        self._switching = False
        self.page.set_busy(False, msg)
        self._show_state(new_st)
        self.app._vol_read()
        return False

    def _auto_ui(self):
        self.auto_row.set_active(bool((self.m.SETTINGS.get("audio") or {})
                                      .get("bt_auto_switch", True)))

    def _auto_set(self, on):
        self.m.SETTINGS.setdefault("audio", {})["bt_auto_switch"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        self.page.set_status("Bluetooth csatlakozáskor magától rá vált" if on
                             else "Bluetooth csatlakozáskor marad a mostani kimenet")

    # ------------------------------------------------------------------ billentyűhang
    def _kc_ui(self):
        aud = self.m.SETTINGS.get("audio") or {}
        en = bool(aud.get("keyclick_enabled", True))
        vol = int(aud.get("keyclick_volume", 10))
        self.kc_row.set_active(en)
        self.kc_choice.set_selected(vol if vol in KEYCLICK_STEPS else None)
        self.kc_cell.set_sensitive(en)

    def _kc_set(self, on):
        aud = self.m.SETTINGS.setdefault("audio", {})
        aud["keyclick_enabled"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        self._kc_ui()
        if on:
            pth_keyclick.play_click(aud.get("keyclick_volume", 10))
        self.page.set_status("Billentyűhang bekapcsolva" if on else "Billentyűhang kikapcsolva")

    def _kc_vol(self, pct):
        aud = self.m.SETTINGS.setdefault("audio", {})
        aud["keyclick_volume"] = int(pct)
        pth_settings.save(self.m.SETTINGS)
        pth_keyclick.play_click(pct)
        self.page.set_status(f"Billentyűhang hangereje: {pct}%")

    def _kc_test(self):
        vol = int((self.m.SETTINGS.get("audio") or {}).get("keyclick_volume", 10))
        ok = pth_keyclick.play_click(vol)
        self.page.set_status(f"Próbahang ({vol}%)" if ok else "Nem sikerült lejátszani")
