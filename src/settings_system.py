#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Rendszer (v0.3, 2. lépcső B kör).

Gyökér: Frissítés (aloldal, pöttyökkel), Teljesítmény és hűtés (ventilátor: automatikus
kapcsoló + 5 fokozatú főzőlap-csúszka; órajel aloldal; táptípus választó), Névjegy (aloldal),
Első beállítás újra és Hibanapló mentése.

Aloldalak:
  frissites – a updates.UpdatesPanel felülete (Linux + Pi5 Touch Home, csatorna, újratelepítés)
  orajel    – CPU / GPU fokozatok rádiólistában (bevált / próba / gyári), mentés és újraindítás
              két koppintással; a próbaidő-logika (figyelés, terhelésteszt, visszaállás) a
              launcherben fut, változatlanul (_clock_watch, _trial_*)
  nevjegy   – verzió (7 koppintás → fejlesztői mód), rendszerállapot, IP, CPU, hőmérséklet,
              memória, üzemidő, tárhely, indulási idő

A táptípusnál a nem gyári tápra váltás a root segéddel biztosítja az usb_max_current_enable=1
sort; a gyári tápra váltás csak elmenti a beállítást, a sort sosem törli (változatlan).
"""
import os
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import design  # noqa: E402
import ds  # noqa: E402
import event_log as pth_event_log  # noqa: E402
import settings as pth_settings  # noqa: E402

FAN_SEND_MS = 450      # húzás közben legfeljebb ennyi ms-enként megy root hívás


def uptime_text(sec):
    if sec is None:
        return "?"
    sec = int(sec)
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    mi = rem // 60
    if d:
        return f"{d} nap {h} óra"
    if h:
        return f"{h} óra {mi} perc"
    return f"{mi} perc"


def nearest_step(pct, steps):
    """A mostani fordulathoz legközelebbi kézi fokozat; két egyforma közül a halkabb."""
    return min(steps, key=lambda s: (abs(s - pct), s))


class SystemCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._fan_pending = None
        self._fan_src = 0
        self._fan_user_ts = 0
        self._psu_detected = None
        self._ver_taps = 0
        self._ver_last = 0.0
        self._ip = None
        self._ip_ts = 0.0
        self._ip_busy = False
        self.nav = ds.NavStack("root", self._build_root())
        self.nav.add("frissites", self._build_updates())
        self.nav.add("orajel", self._build_clock())
        self.nav.add("nevjegy", self._build_about())

    def say(self, msg, sub=None):
        """Üzenet a megfelelő lap fejlécébe (a launcher órajel- és ventilátor-logikája is ide ír)."""
        page = {"orajel": self.clk_page, "nevjegy": self.about_page,
                "frissites": self.upd_page}.get(sub or self.nav.current(), self.page)
        page.set_status(msg)

    def _shown(self, sub):
        return (self.app.stack.get_visible_child_name() == "settings"
                and self.f.current == "rendszer" and self.nav.current() == sub)

    # ------------------------------------------------------------------ gyökér
    def _build_root(self):
        page = ds.Page("Rendszer")
        self.page = page
        err = getattr(self.app, "load_error_msg", None)
        if err:                    # sérült settings.json: alapértékekkel indult
            plate = page.section()
            plate.append(ds.Row("A beállítások fájlja sérült volt", err).widget)
        plate = page.section()
        self.upd_dots = {}
        dots = Gtk.Box(spacing=ds.dp(6), valign=Gtk.Align.CENTER)
        for kind in ("linux", "app"):
            d = Gtk.Box(css_classes=["ds-dot", f"ds-dot-{kind}"], valign=Gtk.Align.CENTER)
            d.set_visible(False)
            self.upd_dots[kind] = d
            dots.append(d)
        self.upd_row = ds.Row("Frissítés", "…", on_tap=lambda: self.f.push("frissites"),
                              trailing=dots, chevron=True)
        plate.append(self.upd_row.widget)

        plate = page.section("Teljesítmény és hűtés")
        self.fan_auto = ds.SwitchRow("Ventilátor: automatikus", "…", on_toggle=self._fan_auto)
        plate.append(self.fan_auto.widget)
        steps = self.m.FAN_STEPS
        self.fan_cell = ds.SliderCell(
            "Ventilátor fordulata", steps[0], steps[-1], steps[1] - steps[0], 60, icon="ha_fan", sub="Kézi mód",
            on_change=self._fan_level, note=f"{self.m.FAN_SAFE_TEMP} °C felett magától automatikusra vált.")
        plate.append(self.fan_cell.widget)
        self.clk_row = ds.nav_row("Órajel", "CPU és GPU, próbával", value="…",
                                  on_tap=lambda: self.f.push("orajel"))
        plate.append(self.clk_row.widget)
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        cell.append(ds.label("Táp", ("ds-row-title",)))
        self.psu_choice = ds.Choice([("official", "Gyári (USB-PD 5 A)"),
                                     ("non_official", "Nem gyári (DC-DC)")],
                                    None, self._psu_set)
        cell.append(self.psu_choice.widget)
        self.psu_note = ds.text("…", ("ds-row-sub",))
        cell.append(self.psu_note)
        plate.append(cell)

        plate = page.section()
        self.about_row = ds.nav_row("Névjegy", "Verzió, gép, tárhely, indulás", value="…",
                                    on_tap=lambda: self.f.push("nevjegy"))
        plate.append(self.about_row.widget)

        plate = page.section("Hibakeresés és beállítás")
        self.first_run_row, self.first_run_btn = ds.action_row(
            "Első beállítás újra",
            "Az első indítási varázsló újrafuttatása (hely, csempék, táp, hangszóró)",
            "Indítás",
            self._restart_first_run,
        )
        plate.append(self.first_run_row.widget)
        self.diag_row, self.diag_btn = ds.action_row(
            "Hibanapló mentése",
            "Eseménynapló, hibák, journal és logcat mentése a Könyvtár mappába",
            "Mentés",
            self._export_diag,
        )
        plate.append(self.diag_row.widget)
        return page.widget

    def _refresh_root(self):
        self.on_status()
        self.fan_show()
        self._clock_row()
        self._psu_show()
        self.about_row.set_value(self.m.version_text().split(" ")[0])

    def _clock_row(self):
        cpu = self.m.clock_model("cpu")[1]
        gpu = self.m.clock_model("gpu")[1]
        trial = self.m.read_kv(self.m.CLOCK_TRIAL)
        self.clk_row.set_value(f"{cpu} / {gpu} MHz")
        self.clk_row.set_subtitle("Próba folyamatban" if trial else "CPU / GPU, próbával")

    # ------------------------------------------------------------------ keret-felület
    def on_show(self):
        self._refresh_root()

    def on_sub(self, sub):
        if sub == "frissites":
            self.app.updates_panel.refresh()
        elif sub == "orajel":
            self.clock_show()
        elif sub == "nevjegy":
            self.about_refresh(slow=True)

    def on_return(self, page):
        if page == "root":
            self._refresh_root()

    def on_status(self):
        """Az új verziók keresése a háttérben is véget érhet."""
        up = getattr(self.app, "updates_panel", None)
        if up is not None:
            self.upd_row.set_subtitle(up.summary_text())
            self.upd_dots["linux"].set_visible(up.has_linux_update())
            self.upd_dots["app"].set_visible(up.has_app_update())

    def tick(self):
        cur = self.nav.current()
        if cur == "root":
            self.fan_show()
            self._psu_show()
        elif cur == "orajel":
            self.clock_show()
        elif cur == "nevjegy":
            self._tick_n = getattr(self, "_tick_n", 0) + 1
            self.about_refresh(slow=self._tick_n % 6 == 0)

    # ------------------------------------------------------------------ ventilátor
    def fan_show(self):
        has, manual, pct, rpm = self.m.fan_state()
        temp = self.m.read_int(f"{self.m.THERMAL}/temp")
        cpu = f", CPU {temp / 1000:.0f} °C" if temp else ""
        if not has:
            self.fan_auto.set_subtitle("Nincs ventilátor a Pi csatlakozóján (vagy a kernel nem látja)")
            self.fan_auto.widget.set_sensitive(False)
            self.fan_cell.widget.set_sensitive(False)
            self.fan_cell.slider.set_passive(False)
            return
        self.fan_auto.widget.set_sensitive(True)
        self.fan_cell.widget.set_sensitive(True)
        parts = []
        if pct is not None:
            parts.append(f"{pct}%")
        if rpm is not None:
            parts.append(f"{rpm} ford./perc" if rpm else "áll")
        state = ", ".join(parts)
        self.fan_auto.set_subtitle(("Kézi" if manual else "A CPU hőmérséklete szerint")
                                   + (f": {state}" if state else "") + cpu)
        self.fan_auto.set_active(not manual)
        self.fan_cell.slider.show(sub="Kézi mód" if manual else "")
        if manual:
            self.fan_cell.slider.set_passive(False)
            want = self.app.cfg.get("fan", "auto")
            if not self._fan_user_ts or GLib.get_monotonic_time() - self._fan_user_ts > 2_000_000:
                if isinstance(want, int):
                    self.fan_cell.slider.set_value(want)
                elif pct is not None:
                    self.fan_cell.slider.set_value(pct)
        else:
            self.fan_cell.slider.set_passive(True, pct if pct is not None else 0, 0, 100)

    def cancel_pending_fan(self):
        if self._fan_src:
            GLib.source_remove(self._fan_src)
            self._fan_src = 0
        self._fan_pending = None

    def _fan_auto(self, on):
        if on:
            self.cancel_pending_fan()
            self.app._fan_set("auto", "Ventilátor: automatikus")
        else:
            pct = self.m.fan_state()[2]         # onnan induljon, ahol most jár: ne legyen hirtelen hangos
            v = nearest_step(pct, self.m.FAN_STEPS) if pct is not None else int(self.fan_cell.slider.value)
            self.fan_cell.slider.set_value(v)
            self.app._fan_set(v, f"Ventilátor: kézi, {v}%")

    def _fan_level(self, v):
        self._fan_user_ts = GLib.get_monotonic_time()
        self._fan_pending = int(v)
        if not self._fan_src:
            self._fan_src = GLib.timeout_add(FAN_SEND_MS, self._fan_send)

    def _fan_send(self):
        self._fan_src = 0
        v, self._fan_pending = self._fan_pending, None
        if v is not None:
            self.app._fan_set(v, f"Ventilátor: kézi, {v}%")
        return False

    # ------------------------------------------------------------------ táp
    def _psu_show(self):
        psu = self.m.SETTINGS.get("power_supply", "official")
        if self._psu_detected is None:
            self._psu_detected = pth_settings.detect_power_supply()
        volt, _thr = getattr(self.app, "power_info", (None, None))
        vtxt = f"{self.m.num(volt, 2)} V" if volt else "? V"
        cfg = ("az usb_max_current_enable=1 benne van a config.txt-ben"
               if self._psu_detected == "non_official"
               else "az usb_max_current_enable=1 nincs a config.txt-ben")
        self.psu_choice.set_selected(psu)
        self.psu_note.set_label(f"Most {vtxt}; {cfg}. Nem gyári (DC-DC) tápnál ez a sor kötelező; "
                                "a meglévő sort a rendszer biztonságból sosem törli.")

    def _psu_set(self, mode):
        self.m.SETTINGS["power_supply"] = mode
        pth_settings.save(self.m.SETTINGS)
        self._psu_detected = None
        self._psu_show()
        if mode == "non_official":
            def done(rc, _o, err):
                self._psu_detected = None
                if rc == 0:
                    self.page.set_status("Nem gyári táp mentve, usb_max_current_enable=1 biztosítva")
                else:
                    e = err.strip().splitlines()
                    self.page.set_status("Mentve; config.txt: " + (e[-1] if e else "nem sikerült"))
                self._psu_show()
            self.m.run_async(self.m.root_cmd("psu", "non_official"), done, 10)
        else:
            self.page.set_status("Gyári táp mentve; az usb_max_current_enable=1 sor érintetlen maradt")

    # ------------------------------------------------------------------ frissítés
    def _build_updates(self):
        page = ds.Page("Frissítés")
        self.upd_page = page
        up = getattr(self.app, "updates_panel", None)
        if up is not None:
            up.attach(page)
        return page.widget

    # ------------------------------------------------------------------ órajel
    def _build_clock(self):
        page = ds.Page("Órajel")
        self.clk_page = page
        plate = page.section("Most")
        self.clk_now = {t: ds.Row(t.upper(), "…") for t in ("cpu", "gpu")}
        for r in self.clk_now.values():
            plate.append(r.widget)
        self.clk_msg = ds.Row("Táp és próba", "…")
        plate.append(self.clk_msg.widget)
        self.clk_rows = {}
        for t in ("cpu", "gpu"):
            plate = page.section(f"{t.upper()} órajel")
            rows = {}
            for v in self.m.clock_model(t)[0]:
                rows[v] = ds.RadioRow(f"{v} MHz", "", on_tap=lambda tt=t, vv=v: self._pick(tt, vv))
                plate.append(rows[v].widget)
            self.clk_rows[t] = rows
        self.clk_confirm = ds.ConfirmButton("Mentés és újraindítás", self._clock_save)
        acts = Gtk.Box(spacing=ds.dp(8), margin_top=ds.dp(14))
        acts.append(self.clk_confirm.widget)
        page.content.append(acts)
        page.note("Egyszerre egy fokozattal feljebb, próbával: újraindítás után 10 percig figyeli "
                  "a feszültséget és a hőt, közben 2 perc terhelésteszt fut. Hiba esetén magától "
                  "visszaáll a bevált értékre.")
        return page.widget

    def _pick(self, t, v):
        if self.m.read_kv(self.m.CLOCK_TRIAL):
            return
        a = self.app
        a.clk_sel[t] = v
        other = "gpu" if t == "cpu" else "cpu"
        a.clk_sel[other] = self.m.clock_model(other)[1]
        self.clk_confirm.reset()
        self.clock_show()

    def clock_show(self):
        """A régi _clock_show: fokozatok, próba állapota, mentés gomb (launcher-állapot:
        clk_sel, clk_save_mode, _clk_models)."""
        m, a = self.m, self.app
        trial = m.read_kv(m.CLOCK_TRIAL)
        volt, _thr = getattr(a, "power_info", (None, None))
        up = m.uptime() or 0
        models, measured = {}, ""
        for t in ("cpu", "gpu"):
            steps, cur, ver, nxt, kv = models[t] = m.clock_model(t)
            if t not in a.clk_sel or trial:
                a.clk_sel[t] = cur
            running = getattr(a, "clock_info" if t == "cpu" else "gpu_clock", (None, None))[1]
            parts = [f"{cur} MHz"]
            if trial.get("type") == t:
                newv = int(trial.get("new", "0") or 0)
                rt = a._trial_rt if (a._trial_rt or {}).get("type") == t else None
                if running != newv or not rt:
                    parts.append(f"próba újraindítás után (most {running or '?'} MHz)")
                else:
                    el = up - rt["start"]
                    parts.append(f"próba, még {max(0, int(m.TRIAL_SECONDS - el)) // 60 + 1} perc")
                    measured = "Próba eddig: " + ", ".join(x for x in (
                        f"max {rt['max_t']:.0f} °C" if rt.get("max_t") else "",
                        f"min {m.num(rt['min_v'], 2)} V" if rt.get("min_v") else "") if x)
                    parts.append({"wait": f"terhelésteszt {max(0, int(m.LOAD_START - el))} mp múlva",
                                  "run": "terhelésteszt fut",
                                  "done": "terhelésteszt rendben"}.get(rt.get("test"), ""))
            elif cur <= ver:
                e = m.result_text(kv, t, cur).replace(" · ", ", ")
                parts.append("bevált" + (f", {e}" if e else ""))
            if running and running != cur and trial.get("type") != t:
                parts.append(f"most {running}, újraindítás után {cur}")
            if t == "cpu":
                o = m.fw_cfg("over_voltage_delta")
                if o:
                    parts.append(f"+{m.mv_text(o)} mV")
            self.clk_now[t].set_subtitle(", ".join(p for p in parts if p))
            for v, rr in self.clk_rows[t].items():
                notes = [n for n in (m.step_note(t, v),) if n]
                if v == cur:
                    notes.append("jelenlegi")
                ok = v <= ver or v == nxt
                if v <= ver:
                    e = m.result_text(kv, t, v).replace(" · ", ", ")
                    notes.append("bevált" + (f", {e}" if e else ""))
                elif v == nxt:
                    notes.append("próba: 10 perc figyelés, 2 perc terhelésteszt")
                    if t == "cpu" and v > m.CPU_DEFAULT:
                        o = kv.get(f"ovd_{v}") or (kv.get(f"ovd_{ver}") if ver > m.CPU_DEFAULT else "")
                        if o and o.isdigit() and int(o) > 0:
                            notes.append(f"+{m.mv_text(int(o))} mV")
                else:
                    notes.append(f"előbb a {nxt} MHz próbája")
                rr.set_subtitle(", ".join(notes))
                rr.set_selected(v == a.clk_sel.get(t))
                rr.widget.set_sensitive(ok and not trial)
        vtxt = f"{m.num(volt, 2)} V" if volt else "? V"
        self.clk_msg.set_subtitle(m.read_text(m.CLOCK_MSG) or measured or
                                  f"Táp {vtxt}; felfelé egy fokozat, próbával, hibánál vissza")
        a._clk_models = models
        if self.clk_confirm._armed:
            return
        if trial:
            a.clk_save_mode = ("abort",)
            text = f"Próba megszakítása, vissza {trial.get('prev', '?')} MHz-re"
        else:
            changed = [t for t in ("cpu", "gpu") if a.clk_sel[t] != models[t][1]]
            if changed:
                t = changed[0]
                v = a.clk_sel[t]
                a.clk_save_mode = ("set", t, v)
                text = "Mentés és újraindítás" + (f": {v} MHz próbája" if v > models[t][2] else "")
            else:
                a.clk_save_mode = None
                text = "Mentés és újraindítás"
        self.clk_confirm.text = text
        ds.set_button_text(self.clk_confirm.widget, text)
        self.clk_confirm.widget.set_sensitive(a.clk_save_mode is not None)

    def _clock_save(self):
        """A második koppintás után (ConfirmButton): mentés + újraindítás, vagy a próba
        megszakítása – a régi _clock_save_clicked végrehajtó része, változatlanul."""
        m, a = self.m, self.app
        mode = getattr(a, "clk_save_mode", None)
        if not mode:
            return
        say = self.clk_page.set_status
        if mode[0] == "set" and a.timer_end:
            say("Fut az időzítő: előbb állítsd le az újraindítás előtt")
            return
        if mode[0] == "abort":
            a._trial_stop_load()

            def stopped(rc, _o, err):
                a._trial_forget()
                e = err.strip().splitlines()
                say("Próba megszakítva; újraindítás után az előző érték" if rc == 0
                    else "Megszakítás: " + (e[-1] if e else "nem sikerült"))
                self.clock_show()
                self._clock_row()
            m.run_async(m.root_cmd("clock", "abort"), stopped, 20)
            return
        _m, t, v = mode
        volt, thr = getattr(a, "power_info", (None, None))
        if v > a._clk_models[t][1] and ((thr or 0) & 0x1 or (volt and volt < m.LOW_VOLT)):
            say("Most is alacsony a feszültség, emelés nem ajánlott")
            return

        def done(rc, _out, err):
            if rc != 0:
                e = err.strip().splitlines()
                say("Órajel: " + (e[-1] if e else "nem sikerült"))
                self.clock_show()
                return
            say(f"{t.upper()} {v} MHz mentve, újraindítás…")
            GLib.timeout_add_seconds(2, lambda: m.spawn(["systemctl", "reboot"]) and False)
        m.run_async(m.root_cmd("clock", t, v), done, 20)

    # ------------------------------------------------------------------ névjegy
    def _build_about(self):
        page = ds.Page("Névjegy")
        self.about_page = page

        hero = Gtk.Box(spacing=ds.dp(18), css_classes=["ds-about-hero"],
                       valign=Gtk.Align.CENTER)
        tile_px = ds.dp(76)
        badge = Gtk.Box(css_classes=["ds-about-badge"],
                        width_request=tile_px, height_request=tile_px,
                        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                        hexpand=False, vexpand=False)
        self.about_logo = ds.Logo(52)
        ds.center_in_frame(badge, self.about_logo.widget)
        hero.append(badge)
        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(3),
                       valign=Gtk.Align.CENTER, hexpand=True)
        meta.append(ds.label("Pi5 Touch Home", ("ds-about-name",), ellipsize=False))
        self.about_ver_lbl = ds.label(self.m.version_text(), ("ds-row-sub",))
        meta.append(self.about_ver_lbl)
        hero.append(meta)
        page.content.append(hero)
        self.paint_icons(getattr(self.f, "theme", None) or "light")

        plate = page.section()
        self.ver_row = ds.Row("Verzió", "…", value="…", on_tap=self._ver_tap)
        plate.append(self.ver_row.widget)

        plate = page.section("Gép")
        self.ab = {}
        for key, title in (("ip", "IP-cím"), ("cpu", "Processzor"), ("temp", "Hőmérséklet"),
                           ("ram", "Memória"), ("up", "Üzemidő")):
            self.ab[key] = ds.Row(title, value="…")
            plate.append(self.ab[key].widget)

        plate = page.section("Tárhely")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"])
        self.ssd_lbl = ds.text("…", ("ds-row-sub",))
        cell.append(self.ssd_lbl)
        plate.append(cell)

        plate = page.section("Indulás")
        self.boot_row = ds.Row("A kezdőlap megjelenése", "…", value="…")
        plate.append(self.boot_row.widget)
        page.note("A Verzió sorra hétszer koppintva bekapcsol a fejlesztői mód (Fejlesztői "
                  "kategória).")
        return page.widget

    def _ver_tap(self):
        now_t = time.monotonic()
        if now_t - self._ver_last > 3.0:
            self._ver_taps = 0
        self._ver_last = now_t
        say = self.about_page.set_status
        if self.m.SETTINGS.get("developer_mode"):
            say("Már fejlesztő vagy: a Fejlesztői kategória látszik")
            return
        self._ver_taps += 1
        left = 7 - self._ver_taps
        if left <= 0:
            self._ver_taps = 0
            self.m.SETTINGS["developer_mode"] = True
            pth_settings.save(self.m.SETTINGS)
            self.f.refresh_rail()
            say("Már fejlesztő vagy: megjelent a Fejlesztői kategória")
        elif left <= 4:
            say(f"Még {left} koppintás a fejlesztői módhoz")

    def ip_text(self):
        """A legutóbb olvasott IP (hostname -I), 10 mp-es gyorsítótárral; a Fejlesztői is ezt
        használja."""
        now_m = time.monotonic()
        if not self._ip_busy and (self._ip is None or now_m - self._ip_ts >= 10.0):
            self._ip_busy = True

            def done(rc, out, _err):
                self._ip_busy = False
                self._ip_ts = time.monotonic()
                ips = out.split() if rc == 0 else []
                self._ip = ips[0] if ips else ""
                if self._shown("nevjegy"):
                    self.about_refresh(slow=False)
            self.m.run_async(["hostname", "-I"], done, 5)
        return self._ip

    def paint_icons(self, theme):
        if getattr(self, "about_logo", None) is not None and theme:
            fg = design.palette(theme)["on_fg"]
            self.about_logo.set_colors(fg, fg)

    def about_refresh(self, slow=True):
        m, a = self.m, self.app
        if slow:
            a._check_read()
            self._ssd_read()
            self._boot_read()
        ip = self.ip_text()
        temp = m.read_int("/sys/class/thermal/thermal_zone0/temp")
        now_mhz, set_mhz = getattr(a, "clock_info", (None, None))
        ver = m.version_text()
        self.about_ver_lbl.set_label(ver)
        self.ver_row.set_value(ver)
        self.ver_row.set_subtitle("Rendszerállapot: " + (a.check_summary or "ellenőrzés…"))
        self.ab["ip"].set_value("…" if ip is None else (ip or "nincs hálózat"))
        self.ab["cpu"].set_value(m.cpu_clock_text(now_mhz, set_mhz).replace(" · ", ", "))
        self.ab["temp"].set_value(f"{temp / 1000:.0f} °C" if temp else "?")
        self.ab["ram"].set_value(a._ram().replace(" · ", ", "))
        self.ab["up"].set_value(uptime_text(m.uptime()))

    def _ssd_read(self):
        disk_hint = getattr(self.app, "disk", None)
        smart_hint = (getattr(self.app, "cfg", None) or {}).get("smart_type")

        def work():
            txt, disk, smart_type = self.app._ssd_collect_snapshot(
                disk_hint=disk_hint, smart_type_hint=smart_hint,
            )
            label_txt = txt.replace(" · ", ", ")

            def apply_ui():
                self.app._ssd_apply_snapshot(disk, smart_type)
                self.ssd_lbl.set_label(label_txt)
                return False

            GLib.idle_add(apply_ui)
        threading.Thread(target=work, daemon=True).start()

    def _boot_read(self):
        hist = self.m.load_json(self.m.BOOT_LOG, [])
        if hist:
            last = hist[-1]
            self.boot_row.set_value(f"{self.m.num(last['launcher'])} mp")
            self.boot_row.set_subtitle(f"A kernel indulása után, {last.get('when', '')}")
        else:
            self.boot_row.set_value("–")
            self.boot_row.set_subtitle("Még nincs rögzített indulási idő")

    # ------------------------------------------------------------------ első beállítás újra
    def _restart_first_run(self):
        pth_event_log.log_event("ui", "tap", "settings_system", btn="restart_first_run", screen="settings:rendszer")
        fr = getattr(self.app, "first_run", None)
        if fr is not None:
            fr.start()

    # ------------------------------------------------------------------ hibanapló mentése
    def _export_diag(self):
        if getattr(self, "_diag_busy", False):
            return
        self._diag_busy = True
        self.diag_btn.set_sensitive(False)
        self.page.set_busy(True, "Hibanapló mentése…")
        pth_event_log.log_event("ui", "tap", "settings_system", btn="export_diag", screen="settings:rendszer")

        def work():
            ok, res = pth_event_log.export_diagnostic_bundle()

            def done():
                self._diag_busy = False
                self.diag_btn.set_sensitive(True)
                if ok:
                    bn = os.path.basename(res)
                    self.page.set_busy(False, f"Mentve: Könyvtár/Hibanaplók/{bn}")
                    if hasattr(self.app, "show_toast"):
                        self.app.show_toast(f"Hibanapló mentve: {bn}", "rendszer")
                else:
                    self.page.set_busy(False, res)
                return False

            GLib.idle_add(done)

        threading.Thread(target=work, daemon=True).start()

