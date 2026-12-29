#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Hang (v0.3).

Hangerő: csúszka 5%-os fokozatokkal, alatta Némítás kapcsoló. Hangkimenet: Kijelző (HDMI) / Bluetooth rádiólista, automatikus
Bluetooth-váltás kapcsoló, átjáró a Hálózat › Bluetooth oldalra. Billentyűhang: kapcsoló,
hangerő-csúszka, próbahang. A PipeWire / PulseAudio hívások háttérszálon futnak.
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
import volume_popover as pth_vp  # noqa: E402

VOL_LO, VOL_HI, VOL_STEP = 0, 100, 5
VOL_SEND_MS = 80     # húzás közben legfeljebb ennyi ms-enként megy wpctl hívás
KEYCLICK_CHOICES = (("hdmi", "Kijelző"), ("follow", "Mint a többi hang"), ("off", "Ki"))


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
        self.vol_cell = ds.SliderCell("Hangerő", VOL_LO, VOL_HI, VOL_STEP, 40, icon="hang", on_change=self._vol_changed,
                                      on_icon=lambda: self._mute_set(not getattr(self.app, "muted", False)))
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
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        self.kc_choice = ds.Choice(KEYCLICK_CHOICES, pth_settings.DEFAULT_KEYCLICK_MODE,
                                   self._kc_set, homogeneous=False)
        self.kc_note = ds.text("", ("ds-row-sub",))
        cell.append(self.kc_choice.widget)
        cell.append(self.kc_note)
        plate.append(cell)
        self.kc_cell = ds.SliderCell("Kattanás hangereje", 5, 100, 5, 10, sub="Alap: 10%", on_change=self._kc_vol,
                                     on_drag_state=lambda on: None if on else self._kc_save())
        plate.append(self.kc_cell.widget)
        self.kc_test_row, _btn = ds.action_row("Próbahang", "Egy kattanás a beállított hangerővel", "Lejátszás", self._kc_test)
        plate.append(self.kc_test_row.widget)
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
            self.vol_cell.slider.set_value(vol)
        self.mute_row.set_active(muted)
        self._vol_look(muted)

    def _vol_look(self, muted):
        s = self.vol_cell.slider
        s.show(muted=bool(muted), icon=pth_vp.volume_icon_name(s.value, muted), sub=pth_audio.active_output_label(self._state))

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
        self._vol_look(getattr(self.app, "muted", False))
        return False

    # ------------------------------------------------------------------ hangerő
    def _vol_changed(self, v):
        self._vol_user_ts = GLib.get_monotonic_time()
        v = int(v)
        muted = getattr(self.app, "muted", False)
        self.app.apply_volume_ui(v, muted, from_sound=True)
        self._vol_look(muted)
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
        self.mute_row.set_active(on)
        self._vol_look(on)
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
        mode = pth_settings.keyclick_mode(self.m.SETTINGS)
        en = mode != "off"
        vol = int(aud.get("keyclick_volume", 10))
        self.kc_choice.set_selected(mode)
        note = ("Bluetooth-hangszórón a hang késhet." if mode == "follow"
                else "A kijelző hangszóróján szól, Bluetooth mellett is." if mode == "hdmi"
                else "")
        self.kc_note.set_label(note)
        self.kc_note.set_visible(bool(note))
        self.kc_cell.slider.set_value(vol)
        for w in (self.kc_cell.widget, self.kc_test_row.widget):
            w.set_sensitive(en)

    def _kc_set(self, mode):
        aud = self.m.SETTINGS.setdefault("audio", {})
        aud["keyclick_mode"] = mode
        aud["keyclick_enabled"] = mode != "off"
        pth_settings.save(self.m.SETTINGS)
        self._kc_ui()
        if mode != "off":
            pth_keyclick.play_click(aud.get("keyclick_volume", 10))
        labels = dict(KEYCLICK_CHOICES)
        self.page.set_status("Billentyűhang kikapcsolva" if mode == "off"
                             else f"Billentyűhang: {labels.get(mode, mode)}")

    def _kc_vol(self, pct):
        aud = self.m.SETTINGS.setdefault("audio", {})
        aud["keyclick_volume"] = int(pct)
        if not self.kc_cell.slider.dragging:        # húzás közben a kártyára csak a végén ír
            self._kc_save()
        pth_keyclick.play_click(pct)
        self.page.set_status(f"Billentyűhang hangereje: {pct}%")

    def _kc_save(self):
        pth_settings.save(self.m.SETTINGS)

    def _kc_test(self):
        vol = int((self.m.SETTINGS.get("audio") or {}).get("keyclick_volume", 10))
        ok = pth_keyclick.play_click(vol)
        self.page.set_status(f"Próbahang ({vol}%)" if ok else "Nem sikerült lejátszani")
