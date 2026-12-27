#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Fejlesztői (v0.3, 2. lépcső B kör).

Csak fejlesztői módban látszik (Rendszer › Névjegy › Verzió 7 koppintás). Ide kerültek a
„csak teszteléshez” adatok: tényleges méretarány, feszültség és throttled magyarázat,
VDD_CORE, hibanapló (törlés két koppintással), SSD-sebességmérés, terhelésmérés 15 / 60 mp,
SSH / VNC parancsok, indulási részletek. A gépi szövegek (parancsok, naplók) monospace-ek.
"""
import os

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

import ds  # noqa: E402
import bar_link as pth_bar_link  # noqa: E402
import settings as pth_settings  # noqa: E402

MEASURE_LOG = os.path.expanduser("~/.cache/pi5-touch-home/measurements.txt")


def throttled_explain(thr):
    """Raspberry Pi throttled bitmező emberi nyelvű magyar magyarázata."""
    if thr is None:
        return "nem olvasható"
    if thr == 0:
        return "0x0: minden rendben, nem volt feszültségesés vagy lassítás"
    now_bits = [
        (0x1, "alacsony feszültség MOST"),
        (0x2, "ARM-frekvencia korlátozva MOST"),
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
        parts.append("most: " + ", ".join(cur))
    if old:
        parts.append("korábban: " + ", ".join(old))
    return "; ".join(parts)


def bar_note(asked, mode):
    """Az alsó sáv kapcsolójának magyarázata; `mode`: melyik fut (bar_link.mode)."""
    if mode == "waybar" and not asked:
        return "Most ez fut, mert a saját sáv többször leállt. Ki- és bekapcsolva újra próbálhatod a sajátot"
    return "A saját sáv helyett a régi, ha azzal valami gond van"


def _mono_cell():
    cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"])
    lbl = ds.text("…", ("ds-row-sub", "ds-mono"))
    lbl.set_selectable(True)
    cell.append(lbl)
    return cell, lbl


class DeveloperCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._measure_running = False
        self.nav = ds.NavStack("root", self._build())

    def _build(self):
        page = ds.Page("Fejlesztői")
        self.page = page
        plate = page.section()
        row, _b = ds.action_row("Fejlesztői mód", "Rendszer › Névjegy › Verzió hét koppintással "
                                "visszahozható", "Elrejtés", self._hide)
        plate.append(row.widget)

        plate = page.section("Kijelző")
        self.scale_row = ds.Row("Tényleges méretarány", "A felület képpontjainak szorzója "
                                "(felbontás × méret)", value="…")
        plate.append(self.scale_row.widget)
        self.bar_row = ds.SwitchRow("Tartalék alsó sáv (waybar)", bar_note(False, ""),
                                    on_toggle=self._bar_set)
        plate.append(self.bar_row.widget)

        plate = page.section("Feszültség")
        self.v_ext = ds.Row("EXT5V", value="…")
        self.v_core = ds.Row("VDD_CORE", value="…")
        self.v_psu = ds.Row("Táptípus", value="…")
        self.v_thr = ds.Row("throttled", "…")
        for r in (self.v_ext, self.v_core, self.v_psu, self.v_thr):
            plate.append(r.widget)

        plate = page.section("Hibanapló")
        self.err_row = ds.Row("Bejegyzések", "…", value="…")
        plate.append(self.err_row.widget)
        self.err_cell, self.err_lbl = _mono_cell()
        plate.append(self.err_cell)
        self.err_clear = ds.ConfirmButton("Hibanapló törlése", self._clear_errors)
        acts = Gtk.Box(css_classes=["ds-cell"])
        acts.append(self.err_clear.widget)
        plate.append(acts)

        plate = page.section("SSD-sebesség")
        self.speed_row, self.speed_btn = ds.action_row(
            f"Sebességmérés ({self.m.SPEED_MB} MB)", "…", "Mérés", self.app._speed_start)
        plate.append(self.speed_row.widget)

        plate = page.section("Terhelésmérés (pi5-touch-home-measure)")
        acts = Gtk.Box(spacing=ds.dp(8), css_classes=["ds-cell"])
        self.meas_15 = ds.button("15 mp", lambda: self._measure(15))
        self.meas_60 = ds.button("60 mp", lambda: self._measure(60))
        acts.append(self.meas_15)
        acts.append(self.meas_60)
        plate.append(acts)
        self.meas_cell, self.meas_lbl = _mono_cell()
        plate.append(self.meas_cell)

        plate = page.section("SSH és VNC")
        self.ssh_row = ds.Row("SSH", "…")
        self.vnc_row = ds.Row("VNC (alagút)", "…")
        for r in (self.ssh_row, self.vnc_row):
            r.sub.add_css_class("ds-mono")
            plate.append(r.widget)

        plate = page.section("Indulási részletek")
        _cell, self.boot_info = _mono_cell()
        plate.append(_cell)
        return page.widget

    # ------------------------------------------------------------------ keret-felület
    def on_show(self):
        self.refresh(slow=True)

    def on_sub(self, _sub):
        pass

    def tick(self):
        self.refresh(slow=False)

    def _bar_set(self, on):
        self.m.SETTINGS.setdefault("display", {})["bar_waybar"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        self.app.bar.switch(bool(on))
        self.page.set_status("Alsó sáv: " + ("a tartalék" if on else "a saját"))

    def refresh(self, slow=True):
        m, a = self.m, self.app
        asked = (m.SETTINGS.get("display") or {}).get("bar_waybar") is True
        self.bar_row.set_active(asked)
        self.bar_row.set_subtitle(bar_note(asked, pth_bar_link.mode()))
        self.scale_row.set_value(f"{m.num(m.UI_SCALE, 2)}×")
        volt, thr = getattr(a, "power_info", (None, None))
        self.v_ext.set_value(f"{m.num(volt, 2)} V" if volt else "? V")
        self.v_psu.set_value("nem gyári (DC-DC)" if m.SETTINGS.get("power_supply") == "non_official"
                             else "gyári (USB-PD)")
        self.v_thr.set_subtitle(throttled_explain(thr))
        self.speed_row.set_subtitle(a._speed_text())
        self._refresh_errors()
        self._refresh_measures()
        sysc = self.f.impl("rendszer")
        ip = sysc.ip_text() if sysc is not None else None
        host = pth_settings.safe_hostname()
        user = pth_settings.login_user("felhasznalo")
        target = ip or ("…" if ip is None else f"{host}.local")
        self.ssh_row.set_subtitle(f"ssh {user}@{target}")
        self.vnc_row.set_subtitle(f"ssh -L 5900:localhost:5900 {user}@{target}")
        if slow:
            self._read_vcore()
            a._boot_read()

    def _read_vcore(self):
        def done(_rc, out, _e):
            vcore = None
            for ln in out.splitlines():
                if "VDD_CORE_V" in ln and "=" in ln:
                    vcore = ln.split("=")[-1].strip()
            try:
                self.v_core.set_value(f"{self.m.num(float(vcore.rstrip('V')), 3)} V")
            except (AttributeError, ValueError):
                self.v_core.set_value(vcore or "nem olvasható")
        # vcgencmd közvetlenül, ha nem megy: a root segéd vcgencmd alparancsa (tartalék)
        self.m.run_async(
            ["sh", "-c", "V=vcgencmd; $V get_throttled >/dev/null 2>&1 || "
                         f"V='{self.m.VCG_ROOT}'; $V pmic_read_adc VDD_CORE_V"],
            done, 6,
        )

    def _refresh_errors(self):
        try:
            with open(self.m.ERR_LOG, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        blocks = [b.strip() for b in text.split("--- ") if b.strip()]
        if not blocks:
            self.err_row.set_value("0")
            self.err_row.set_subtitle("Nincs bejegyzés, minden tiszta")
            self.err_cell.set_visible(False)
            self.err_clear.widget.set_sensitive(False)
            return
        last = blocks[-1].splitlines()
        self.err_row.set_value(str(len(blocks)))
        self.err_row.set_subtitle("Utolsó: " + (last[0] if last else ""))
        self.err_lbl.set_label("\n".join(last[-6:]) if len(last) > 1 else "")
        self.err_cell.set_visible(len(last) > 1)
        self.err_clear.widget.set_sensitive(True)

    def _clear_errors(self):
        try:
            os.remove(self.m.ERR_LOG)
        except OSError:
            pass
        self._refresh_errors()
        self.page.set_status("Hibanapló törölve")

    def _refresh_measures(self):
        try:
            with open(MEASURE_LOG, encoding="utf-8") as f:
                lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
        except OSError:
            lines = []
        self.meas_lbl.set_label("\n".join(lines[-4:]) if lines else
                                "Még nincs mentett mérés (~/.cache/pi5-touch-home/measurements.txt)")

    def _measure(self, seconds):
        if self._measure_running:
            return
        self._measure_running = True
        self.meas_15.set_sensitive(False)
        self.meas_60.set_sensitive(False)
        self.page.set_busy(True, f"{seconds} mp-es terhelésmérés fut…")

        def done(rc, out, err):
            self._measure_running = False
            self.meas_15.set_sensitive(True)
            self.meas_60.set_sensitive(True)
            if rc == 0:
                self.page.set_busy(False, "A mérés elkészült és elmentve")
            else:
                e = (err or out).strip().splitlines()
                self.page.set_busy(False, "Mérés hiba: " + (e[-1] if e else "nem sikerült"))
            self._refresh_measures()
        self.m.run_async(["pi5-touch-home-measure", str(seconds), "felület"], done, seconds + 25)

    def _hide(self):
        self.m.SETTINGS["developer_mode"] = False
        pth_settings.save(self.m.SETTINGS)
        self.f.refresh_rail()        # a kategória eltűnik, a keret a Rendszerre vált
        sysc = self.f.impl("rendszer")
        if sysc is not None:
            sysc.page.set_status("Fejlesztői mód elrejtve")
