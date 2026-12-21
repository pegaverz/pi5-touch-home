#!/usr/bin/env python3
"""Pi5 Touch Home – Első indítás beállító varázsló (amíg setup_done nincs true-ra állítva).

Lépések:
  - WiFi (csak ha nincs aktív hálózati kapcsolat; a jelszó a lépésen belül kérhető)
  - Hely és időzóna (IP-alapú javaslat jóváhagyással / Home Assistant / gyorsválasztás /
    kézi); az időzóna csak itt szerepel
  - Home Assistant címe
  - Kezdőlapi csempék (alapkészlet ki/be)
  - Táptípus (config.txt usb_max_current_enable=1 felismerés) + Otthon-hangszóró ki/be

Felület (v0.3): a Beállítások két paneles rendszerében (ds), a témát követi. Bal oldalt a
lépések sávja: a főzőlap-szegmensek mutatják, hol tartasz (egy szegmens = egy lépés), alattuk
a lépések a már választott értékkel. A beviteli mezőket a képernyő-billentyűzet nem takarja.
A vázlat (draft) csak a „Befejezés és indítás” után mentődik, a mentés logikája változatlan.

Tesztkapcsolók:
  PI5TH_FIRST_RUN=1 (vagy PTH_FIRST_RUN=1)  – megjeleníti akkor is, ha setup_done már true
  PI5TH_FIRST_RUN_NOWIFI=1                 – a WiFi lépést is mutatja teszteléshez
  PI5TH_FIRST_RUN_STEP=N                   – rögtön az N. (0-alapú) lépésre ugrik
"""
import copy
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import design  # noqa: E402
import ds  # noqa: E402
import locate  # noqa: E402
import settings as pth_settings  # noqa: E402
import tiles as pth_tiles  # noqa: E402

# Internet nélküli alapjavaslat az időzóna alapján (a locate modulban, egy helyen)
TZ_CITIES = locate.TZ_CITIES

STEP_TITLES = {
    "wifi": "WiFi kapcsolat",
    "location": "Hely és időzóna",
    "ha": "Home Assistant",
    "tiles": "Kezdőlap csempék",
    "power": "Táp és hangszóró",
}


def should_show_first_run(cfg):
    if os.environ.get("PI5TH_FIRST_RUN") == "1" or os.environ.get("PTH_FIRST_RUN") == "1":
        return True
    if os.environ.get("PTH_DEMO_PAGE") or os.environ.get("PTH_DEMO_POWER") or os.environ.get("PTH_DEMO_LONGPRESS"):
        return False
    return not bool(cfg.get("setup_done", False))


def _has_network(m):
    if os.environ.get("PI5TH_FIRST_RUN_NOWIFI") == "1":
        return False
    rc, out, _ = m.run(["nmcli", "-t", "-f", "STATE", "general"], 4)
    if rc == 0 and out.strip().startswith("connected"):
        return True
    _, ips, _ = m.run(["hostname", "-I"], 4)
    return bool(ips.split())


def _coord(v):
    return f"{float(v):.4f}".replace(".", ",")


def _signal_level(sig):
    return 4 if sig >= 75 else 3 if sig >= 50 else 2 if sig >= 25 else 1


class FirstRunWizard:
    """Első indítás beállító képernyő (többlépéses, érintésre méretezve)."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.steps = []
        self.step_idx = 0
        self._seen = 0             # a legtávolabbi meglátogatott lépés (a sávról visszaugorható)
        self.draft = {}
        self.theme = None
        self.cur_page = None       # az aktuális lépés ds.Page-e
        self._wifi_pw_ssid = None
        self._proposal = None
        self._asking = False
        self.page = self._build()
        self.set_theme("light")

    # ------------------------------------------------------------------ váz
    def _build(self):
        S = design.SIZE
        root = Gtk.Box(css_classes=["ds"], hexpand=True, vexpand=True)

        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-rail"],
                       width_request=ds.dp(S["rail"]))
        rail.set_hexpand(False)
        head = Gtk.Box(css_classes=["ds-rail-head"])
        head.append(ds.label("Első indítás", ("ds-rail-title",), valign=Gtk.Align.CENTER,
                             ellipsize=False))
        rail.append(head)
        # a haladás a főzőlap nyelvén: egy szegmens = egy lépés, a mostani magasabb
        prog = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(4),
                       margin_start=ds.dp(32), margin_end=ds.dp(24), margin_bottom=ds.dp(14))
        self.progress = ds.Progress(5)
        prog.append(self.progress.widget)
        self.progress_lbl = ds.label("", ("ds-rail-sum",))
        prog.append(self.progress_lbl)
        rail.append(prog)
        self.rail_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                 css_classes=["ds-rail-list"])
        rail.append(self.rail_list)
        self.rail_items = []
        root.append(rail)

        sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-sheet"],
                        hexpand=True, vexpand=True)
        self.body = Gtk.Stack(hexpand=True, vexpand=True, hhomogeneous=True, vhomogeneous=True)
        sheet.append(self.body)
        foot = Gtk.Box(spacing=ds.dp(10), css_classes=["ds-foot"])
        self.btn_prev = ds.button("Előző", lambda: self._go(-1))
        foot.append(self.btn_prev)
        foot.append(Gtk.Box(hexpand=True))
        self.btn_next = ds.button("Tovább", lambda: self._go(1), kind="primary")
        foot.append(self.btn_next)
        sheet.append(foot)
        root.append(sheet)
        return root

    def set_theme(self, theme):
        """A launcher _recolor-ja hívja (ugyanaz a téma, mint a Beállításoké)."""
        if theme == self.theme:
            return
        if self.theme:
            self.page.remove_css_class(f"ds-{self.theme}")
        self.theme = theme
        self.page.add_css_class(f"ds-{theme}")

    def _build_rail_items(self):
        ds.clear_box(self.rail_list)
        self.rail_items = []
        for i, (_key, title) in enumerate(self.steps):
            b = Gtk.Button(css_classes=["ds-rail-item"])
            hb = Gtk.Box(spacing=ds.dp(12))
            hb.append(Gtk.Box(css_classes=["ds-rail-bar"], valign=Gtk.Align.FILL))
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(2), hexpand=True,
                         valign=Gtk.Align.CENTER, margin_start=ds.dp(6))
            vb.append(ds.label(title, ("ds-rail-name",)))
            sub = ds.label("", ("ds-rail-sum",))
            vb.append(sub)
            hb.append(vb)
            b.set_child(hb)
            b.connect("clicked", lambda _b, k=i: self._jump(k))
            self.rail_list.append(b)
            self.rail_items.append((b, sub))
        self.progress.widget.get_parent().remove(self.progress.widget)
        self.progress = ds.Progress(len(self.steps))
        self.progress_lbl.get_parent().prepend(self.progress.widget)

    def _summary(self, key, i):
        if i > self._seen:
            return "Még hátravan"
        d = self.draft
        if key == "wifi":
            return getattr(self, "_wifi_now", None) or "Nincs kapcsolat"
        if key == "location":
            tz = d.get("timezone") or "Europe/Budapest"
            return f"{(d.get('location') or {}).get('name', '?')}, {locate.tz_label(tz)[0]} ideje"
        if key == "ha":
            on = any(t.get("id") == "home_assistant" and t.get("enabled", True)
                     for t in d.get("tiles", []))
            return "Otthon csempe be" if on else "Kihagyva"
        if key == "tiles":
            n = sum(1 for t in d.get("tiles", []) if t.get("enabled", True))
            return f"{n} csempe"
        if key == "power":
            psu = "Gyári táp" if d.get("power_supply", "official") == "official" else "Nem gyári táp"
            spk = "bemondások be" if (d.get("speaker") or {}).get("enabled") else "bemondások ki"
            return f"{psu}, {spk}"
        return ""

    def _paint_rail(self):
        total = len(self.steps)
        self.progress.set_steps(self.step_idx + 1, total)
        self.progress_lbl.set_label(f"{self.step_idx + 1}. lépés, összesen {total}")
        for i, ((key, _t), (b, sub)) in enumerate(zip(self.steps, self.rail_items, strict=True)):
            ds.set_class(b, "is-open", i == self.step_idx)
            b.set_sensitive(i <= self._seen)
            sub.set_label(self._summary(key, i))

    def say(self, msg):
        if self.cur_page is not None:
            self.cur_page.set_status(msg)

    def _osk(self, on):
        if not os.environ.get("PTH_TEST"):
            self.m.set_osk_visible(on)

    def _watch(self, page, ent):
        """A mező fölé gördül, ha a billentyűzet feljön (csak koppintásra fókuszál)."""
        page.watch_entry(ent)
        ds.tap_only_entry(ent, on_tap_osk=self._osk)

    # ------------------------------------------------------------------ indulás
    def start(self):
        cfg = self.m.SETTINGS
        self.draft = copy.deepcopy(cfg)
        # Táptípus friss felismerése a config.txt-ből
        detected_psu = pth_settings.detect_power_supply()
        if not cfg.get("setup_done"):
            self.draft["power_supply"] = detected_psu
        # Internet nélküli helyjavaslat az időzónából, ha nincs beállítva
        tz = self.draft.get("timezone") or "Europe/Budapest"
        if not cfg.get("setup_done") and tz in TZ_CITIES:
            cname, lat, lon = TZ_CITIES[tz]
            self.draft["location"] = {"name": cname, "lat": lat, "lon": lon}

        # A hálózat-ellenőrzés (nmcli, hostname -I) háttérszálon fut; a varázsló az
        # eredménnyel (WiFi lépéssel vagy anélkül) jelenik meg, a fő szál nem vár.
        self._start_gen = getattr(self, "_start_gen", 0) + 1
        gen = self._start_gen

        def work():
            has_net = _has_network(self.m)
            GLib.idle_add(self._start_steps, gen, has_net)
        threading.Thread(target=work, daemon=True).start()

    def _start_steps(self, gen, has_net):
        if gen != self._start_gen:
            return False    # közben újraindították: az elavult eredményt eldobjuk
        keys = ([] if has_net else ["wifi"]) + ["location", "ha", "tiles", "power"]
        self.steps = [(k, STEP_TITLES[k]) for k in keys]
        self._build_rail_items()

        env_step = os.environ.get("PI5TH_FIRST_RUN_STEP")
        if env_step and env_step.isdigit():
            self.step_idx = max(0, min(len(self.steps) - 1, int(env_step)))
        else:
            self.step_idx = 0
        self._seen = self.step_idx

        self.app.show("first_run")
        self._render_step()
        demo_pw = os.environ.get("PTH_DEMO_FR_WIFI_PW")   # képernyőképhez: jelszómező nyitva
        if demo_pw and os.environ.get("PTH_TEST") and self.steps[self.step_idx][0] == "wifi":
            GLib.timeout_add(2500, lambda: (self._fr_wifi_pick(demo_pw, True), False)[1])
        return False

    def _go(self, delta):
        self._collect_current_step()
        self._osk(False)
        nxt = self.step_idx + delta
        if nxt < 0:
            return
        if nxt >= len(self.steps):
            self._finish()
            return
        self.step_idx = nxt
        self._seen = max(self._seen, nxt)
        self._render_step()

    def _jump(self, idx):
        if idx == self.step_idx or idx > self._seen:
            return
        self._collect_current_step()
        self._osk(False)
        self.step_idx = idx
        self._render_step()

    def _collect_current_step(self):
        if not self.steps:
            return
        key = self.steps[self.step_idx][0]
        if key == "location" and hasattr(self, "fr_city"):
            prev = self.draft.get("location") or {}
            name = self.fr_city.get_text().strip() or prev.get("name", "")
            loc, _err = locate.parse_location(name, self.fr_lat.get_text(), self.fr_lon.get_text())
            if loc is not None:
                if prev.get("manual") or (name != prev.get("name")):
                    loc["manual"] = True
                self.draft["location"] = loc
        elif key == "ha" and hasattr(self, "fr_ha_url"):
            url = self.fr_ha_url.get_text().strip().rstrip("/")
            if url and not url.startswith(("http://", "https://")):
                url = "http://" + url
            if url:
                self.draft["home_assistant_url"] = url

    def _render_step(self):
        key, title = self.steps[self.step_idx]
        total = len(self.steps)
        page = ds.Page(title)
        self.cur_page = page
        builder = {"wifi": self._render_wifi, "location": self._render_location,
                   "ha": self._render_ha, "tiles": self._render_tiles,
                   "power": self._render_power}[key]
        builder(page)
        old = self.body.get_visible_child()
        name = f"step{self.step_idx}-{GLib.get_monotonic_time()}"
        self.body.add_named(page.widget, name)
        self.body.set_visible_child_name(name)
        if old is not None:
            self.body.remove(old)

        self.btn_prev.set_visible(self.step_idx > 0)
        ds.set_button_text(self.btn_next,
                           "Befejezés és indítás" if self.step_idx == total - 1 else "Tovább")
        self._paint_rail()

    # ---------- WiFi lépés (csak ha nincs kapcsolat) ----------
    def _render_wifi(self, page):
        page.add_action(ds.button("Keresés", self._fr_wifi_scan))
        # A jelszómező felül nyílik meg, így a képernyő-billentyűzet sem takarja el, és
        # nem görgeti el a hálózatlista tetejét.
        self.fr_pw_plate = page.section("Jelszó")
        self.fr_pw_entry = ds.entry("A hálózat jelszava", password=True)
        self.fr_pw_entry.connect("activate", lambda *_: self._fr_pw_submit())
        self.fr_pw_cell = ds.entry_cell("…", self.fr_pw_entry)
        acts = Gtk.Box(spacing=ds.dp(8), halign=Gtk.Align.START)
        acts.append(ds.button("Mégse", self._fr_pw_cancel))
        acts.append(ds.button("Csatlakozás", self._fr_pw_submit, kind="primary"))
        self.fr_pw_cell.append(acts)
        self.fr_pw_plate.append(self.fr_pw_cell)
        page.set_section_visible(self.fr_pw_plate, False)

        self._wifi_note = page.note(
            "Nincs aktív hálózati kapcsolat. Válassz egy hálózatot, vagy lépj tovább "
            "internet nélkül: később a Beállítások › Hálózat alatt is megadhatod.")
        self.fr_wifi_plate = page.section("Elérhető hálózatok")
        page.content.remove(self.fr_wifi_plate)
        self.fr_wifi_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_height=True,
            css_classes=["ds-plate-scroll"],
        )
        self.fr_wifi_scroll.set_kinetic_scrolling(True)
        self.fr_wifi_scroll.set_overlay_scrolling(True)
        self._wifi_scroll_bounds(False)
        self.fr_wifi_scroll.set_child(self.fr_wifi_plate)
        page.content.append(self.fr_wifi_scroll)
        self._watch(page, self.fr_pw_entry)
        self._fr_wifi_scan()

    def _wifi_scroll_bounds(self, pw_open):
        if not hasattr(self, "fr_wifi_scroll"):
            return
        if pw_open:
            n = max(1, min(2, getattr(self, "_fr_wifi_count", 2)))
            h = ds.dp(80 * n + max(0, n - 1))
            self.fr_wifi_scroll.set_min_content_height(h)
            self.fr_wifi_scroll.set_max_content_height(h)
        else:
            self.fr_wifi_scroll.set_min_content_height(0)
            self.fr_wifi_scroll.set_max_content_height(ds.dp(323))

    def _fr_wifi_scan(self):
        if self.steps[self.step_idx][0] != "wifi":
            return
        self.cur_page.set_busy(True, "Hálózatok keresése…")

        def work():
            _, out, err = self.m.run(
                ["nmcli", "-t", "--escape", "no", "-f", "IN-USE,SIGNAL,SECURITY,SSID",
                 "dev", "wifi", "list", "--rescan", "yes"], 30,
            )
            nets = {}
            for line in out.splitlines():
                p = line.split(":", 3)
                if len(p) < 4 or not p[3]:
                    continue
                inuse, sig, sec, ssid = p
                sig_i = int(sig) if sig.isdigit() else 0
                cur = nets.get(ssid)
                nets[ssid] = (max(sig_i, cur[0] if cur else 0),
                              sec.strip() not in ("", "--"),
                              inuse == "*" or bool(cur and cur[2]))
            GLib.idle_add(self._fr_wifi_show, nets, err)
        threading.Thread(target=work, daemon=True).start()

    def _fr_wifi_show(self, nets, err):
        if not self.steps or self.steps[self.step_idx][0] != "wifi":
            return False
        ds.clear_box(self.fr_wifi_plate)
        ordered = sorted(nets.items(), key=lambda kv: (not kv[1][2], -kv[1][0]))[:10]
        self._fr_wifi_count = len(ordered)
        self._wifi_scroll_bounds(bool(self._wifi_pw_ssid))
        for ssid, (sig, sec, act) in ordered:
            meter = ds.Meter(4, _signal_level(sig))
            sub = ("Jelszavas" if sec else "Nyílt") + f", {sig}%"
            row = ds.Row(ssid, sub, on_tap=lambda s=ssid, sc=sec: self._fr_wifi_pick(s, sc),
                         value="Csatlakozva" if act else None, trailing=meter.widget)
            self.fr_wifi_plate.append(row.widget)
            if act:
                self._wifi_now = ssid
        if not ordered:
            self.fr_wifi_plate.append(ds.Row("Nem található hálózat",
                                             (err or "").strip()[:80] or "Próbáld újra a Keresés "
                                             "gombbal").widget)
        self.cur_page.set_busy(False, f"{len(ordered)} hálózat" if ordered else "")
        self._paint_rail()
        return False

    def _fr_wifi_pick(self, ssid, secured):
        if secured:
            self._wifi_pw_ssid = ssid
            self.fr_pw_cell.get_first_child().get_first_child().set_label(f"{ssid} jelszava")
            self.fr_pw_entry.set_text("")
            self._wifi_note.set_visible(False)
            self._wifi_scroll_bounds(True)
            self.cur_page.set_section_visible(self.fr_pw_plate, True)
            self.cur_page.scroll_top()
            self.fr_pw_entry.grab_focus()
        else:
            self._fr_wifi_connect(ssid, None)

    def _fr_pw_cancel(self):
        self._wifi_pw_ssid = None
        self.fr_pw_entry.set_text("")
        self.cur_page.set_section_visible(self.fr_pw_plate, False)
        self._wifi_note.set_visible(True)
        self._wifi_scroll_bounds(False)
        self.cur_page.scroll_top()
        self._osk(False)
        self.cur_page.scroll.grab_focus()

    def _fr_pw_submit(self):
        ssid, pw = self._wifi_pw_ssid, self.fr_pw_entry.get_text()
        if not ssid:
            return
        if not pw:
            self.say("Add meg a jelszót")
            return
        self._fr_pw_cancel()
        self._fr_wifi_connect(ssid, pw)

    def _fr_wifi_connect(self, ssid, pw):
        page = self.cur_page
        page.set_busy(True, f"Csatlakozás: {ssid}…")

        def done(rc, out, err):
            if self.cur_page is not page:
                return
            if rc == 0:
                self._wifi_now = ssid
                page.set_busy(False, f"Csatlakozva: {ssid}")
                self._fr_wifi_scan()
            else:
                page.set_busy(False, "Nem sikerült: " + (err.strip() or out.strip())[:100])
        self.m.wifi_connect_async(ssid, pw, done, 45)

    # ---------- Hely és időzóna ----------
    def _render_location(self, page):
        loc = self.draft["location"]
        tz = self.draft.get("timezone", "Europe/Budapest")
        page.note("A kezdőlap égboltszíne, a 24 órás fénysáv és az automatikus téma a megadott "
                  "hely napkeltéjét és napnyugtáját követi.")

        plate = page.section("Lekérdezés jóváhagyással")
        self.ask_ip, self.ask_ip_btn = ds.action_row(
            "IP-cím alapján", "Egy internetes szolgáltatás a nyilvános címből becsüli",
            "Lekérdezés", self._suggest_by_ip)
        ha = (self.draft.get("home_assistant_url") or locate.DEFAULT_HA).rstrip("/")
        self.ask_ha, self.ask_ha_btn = ds.action_row(
            "Home Assistantból", f"Az otthon helye innen: {ha}", "Lekérdezés", self._suggest_by_ha)
        plate.append(self.ask_ip.widget)
        plate.append(self.ask_ha.widget)
        self.prop_plate = page.section("Javaslat")
        self.prop_row = ds.Row("…", "…")
        self.prop_plate.append(self.prop_row.widget)
        acts = Gtk.Box(spacing=ds.dp(8), css_classes=["ds-cell"])
        acts.append(ds.button("Elvetés", self._prop_drop))
        acts.append(ds.button("Elfogadás", self._prop_take, kind="primary"))
        self.prop_plate.append(acts)
        page.set_section_visible(self.prop_plate, False)

        plate = page.section("Gyorsválasztás")
        self.fr_city_rows = {}
        for cname, lat, lon in locate.COMMON_CITIES:
            rr = ds.RadioRow(cname, f"{_coord(lat)}, {_coord(lon)}",
                             selected=cname == loc.get("name"),
                             on_tap=lambda n=cname, a=lat, o=lon: self._apply_loc(
                                 n, a, o, f"Kiválasztva: {n}"))
            self.fr_city_rows[cname] = rr
            plate.append(rr.widget)

        plate = page.section("Kézzel")
        self.fr_city = ds.entry("Város vagy hely neve", str(loc.get("name", "Budapest")))
        self.fr_lat = ds.entry("pl. 47,4979", _coord(loc.get("lat", 47.4979)),
                               purpose=Gtk.InputPurpose.NUMBER)
        self.fr_lon = ds.entry("pl. 19,0402", _coord(loc.get("lon", 19.0402)),
                               purpose=Gtk.InputPurpose.NUMBER)
        plate.append(ds.entry_cell("Név", self.fr_city))
        coords = Gtk.Box(spacing=ds.dp(12), homogeneous=True, css_classes=["ds-cell"])
        for title, e in (("Szélesség", self.fr_lat), ("Hosszúság", self.fr_lon)):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(8))
            col.append(ds.label(title, ("ds-row-title",)))
            col.append(e)
            coords.append(col)
        plate.append(coords)
        for e in (self.fr_city, self.fr_lat, self.fr_lon):
            e.connect("activate", lambda *_: self._manual_check())
            self._watch(page, e)

        # Időzóna: a varázslóban csak itt
        plate = page.section("Időzóna")
        self.fr_tz_rows = {}
        zones = list(locate.COMMON_TIMEZONES)
        if tz not in zones:
            zones.insert(0, tz)
        for z in zones:
            city, desc = locate.tz_label(z)
            rr = ds.RadioRow(city, desc if z == "UTC" else f"{desc}, {z}", selected=z == tz,
                             on_tap=lambda zz=z: self._pick_tz(zz))
            self.fr_tz_rows[z] = rr
            plate.append(rr.widget)

    def _manual_check(self):
        loc, err = locate.parse_location(self.fr_city.get_text(), self.fr_lat.get_text(),
                                         self.fr_lon.get_text())
        self._osk(False)
        self.cur_page.scroll.grab_focus()
        if err:
            self.say(err)
            return
        self._apply_loc(loc["name"], loc["lat"], loc["lon"], f"Kiválasztva: {loc['name']}", manual=True)

    def _apply_loc(self, name, lat, lon, msg, manual=False):
        loc = {"name": name, "lat": float(lat), "lon": float(lon)}
        if manual:
            loc["manual"] = True
        self.draft["location"] = loc
        if hasattr(self, "fr_city"):
            self.fr_city.set_text(name)
            self.fr_lat.set_text(_coord(lat))
            self.fr_lon.set_text(_coord(lon))
            for cname, rr in self.fr_city_rows.items():
                rr.set_selected(cname == name)
        self.say(msg)
        self._paint_rail()

    def _pick_tz(self, tz):
        self.draft["timezone"] = tz
        for z, rr in getattr(self, "fr_tz_rows", {}).items():
            rr.set_selected(z == tz)
        self.say(f"Időzóna: {locate.tz_label(tz)[0]}")
        self._paint_rail()

    def _on_location_step(self):
        return bool(self.steps) and self.steps[self.step_idx][0] == "location"

    def _ask(self, work, src):
        if self._asking:
            return
        self._asking = True
        page = self.cur_page
        for b in (self.ask_ip_btn, self.ask_ha_btn):
            b.set_sensitive(False)
        page.set_busy(True, f"Lekérdezés: {src}…")

        def run():
            res = work()
            GLib.idle_add(done, res)

        def done(res):
            self._asking = False
            # A lekérdezés háttérben fut: ha közben továbbléptek, ne írja felül a vázlatot
            if self.cur_page is not page or not self._on_location_step():
                return False
            for b in (self.ask_ip_btn, self.ask_ha_btn):
                b.set_sensitive(True)
            if res is None:
                page.set_busy(False, "IP alapján most nem érhető el; válassz vagy add meg kézzel"
                              if src == "IP-cím" else
                              "A Home Assistant bejelentkezés nélkül nem adta ki; add meg kézzel")
                return False
            page.set_busy(False, "Nézd át a javaslatot")
            self._proposal = (res, src)
            name, lat, lon, tz = res
            self.prop_row.title.set_label(name)
            sub = f"{_coord(lat)}, {_coord(lon)}, forrás: {src}"
            if tz and tz != self.draft.get("timezone"):
                sub += f"; időzóna: {tz}"
            self.prop_row.set_subtitle(sub)
            page.set_section_visible(self.prop_plate, True)
            page.scroll_top()
            return False
        threading.Thread(target=run, daemon=True).start()

    def _suggest_by_ip(self):
        self._ask(locate.by_ip, "IP-cím")

    def _suggest_by_ha(self):
        self._collect_current_step()
        url = self.draft.get("home_assistant_url") or locate.DEFAULT_HA
        self._ask(lambda: locate.by_home_assistant(url), "Home Assistant")

    def _prop_drop(self):
        self._proposal = None
        self.cur_page.set_section_visible(self.prop_plate, False)
        self.say("Javaslat elvetve")

    def _prop_take(self):
        if not self._proposal:
            return
        (name, lat, lon, tz), src = self._proposal
        self._proposal = None
        self.cur_page.set_section_visible(self.prop_plate, False)
        self._apply_loc(name, lat, lon, f"{src} alapján: {name}")
        if isinstance(tz, str) and tz in self.fr_tz_rows:
            self._pick_tz(tz)

    # ---------- Home Assistant címe ----------
    def _render_ha(self, page):
        page.note("Ha használsz Home Assistantot a helyi hálózaton, add meg a címét. Ha nincs, "
                  "hagyd ki: később a Beállítások › Kezdőlap alatt is beállítható.")
        plate = page.section("Cím")
        self.fr_ha_url = ds.entry(locate.DEFAULT_HA,
                                  str(self.draft.get("home_assistant_url") or locate.DEFAULT_HA),
                                  purpose=Gtk.InputPurpose.URL)
        self.fr_ha_url.connect("activate", lambda *_: (self._osk(False),
                                                       self.cur_page.scroll.grab_focus()))
        plate.append(ds.entry_cell("A Home Assistant címe", self.fr_ha_url,
                                   "Az Otthon csempe ezt a címet nyitja meg"))
        self._watch(page, self.fr_ha_url)

        has_ha = any(t.get("id") == "home_assistant" and t.get("enabled", True)
                     for t in self.draft.get("tiles", []))
        plate = page.section("Kezdőlap")
        self.fr_ha_sw = ds.SwitchRow("Otthon csempe", "A Home Assistant a kezdőlapon",
                                     active=has_ha, on_toggle=self._fr_ha_toggle)
        plate.append(self.fr_ha_sw.widget)

    def _fr_ha_toggle(self, on):
        for t in self.draft.get("tiles", []):
            if t.get("id") == "home_assistant":
                t["enabled"] = bool(on)
        self.say("Otthon csempe bekapcsolva" if on else "Otthon csempe kihagyva")
        self._paint_rail()

    # ---------- Kezdőlapi csempék ----------
    def _render_tiles(self, page):
        page.note("Mely csempék legyenek a kezdőlapon? Legalább 1, legfeljebb "
                  f"{pth_settings.MAX_TILES}; az „Összes” gomb mindig ott van. Később a "
                  "Beállítások › Kezdőlap alatt szerkesztheted vagy bővítheted őket.")
        self.fr_tiles_plate = page.section("Csempék")
        self.fr_tile_rows = []
        for idx, t in enumerate(self.draft.get("tiles", [])):
            sub = pth_tiles.tile_detail_text(t, self.draft)
            row = ds.SwitchRow(t.get("name", "?"),
                               pth_tiles.tile_type_label(t) + (f", {sub}" if sub else ""),
                               active=bool(t.get("enabled", True)),
                               on_toggle=lambda on, i=idx: self._fr_toggle_tile(i, on))
            self.fr_tile_rows.append(row)
            self.fr_tiles_plate.append(row.widget)
        self._fr_tiles_status()

    def _fr_tiles_status(self):
        n = sum(1 for t in self.draft.get("tiles", []) if t.get("enabled", True))
        self.say(f"{n} csempe a kezdőlapon")
        self._paint_rail()

    def _fr_toggle_tile(self, idx, on):
        tiles = self.draft.get("tiles", [])
        if not (0 <= idx < len(tiles)):
            return
        act_cnt = sum(1 for t in tiles if t.get("enabled", True))
        if not on and act_cnt <= 1:
            self.fr_tile_rows[idx].set_active(True)
            self.say("Legalább 1 csempének maradnia kell")
            return
        if on and act_cnt >= pth_settings.MAX_TILES:
            self.fr_tile_rows[idx].set_active(False)
            self.say(f"Legfeljebb {pth_settings.MAX_TILES} csempe lehet aktív")
            return
        tiles[idx]["enabled"] = bool(on)
        self._fr_tiles_status()

    # ---------- Táptípus és Hangszóró ----------
    def _render_power(self, page):
        detected = pth_settings.detect_power_supply()
        cur_psu = self.draft.get("power_supply", detected)
        plate = page.section("Táp")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        cell.append(ds.label("Milyen táp hajtja a Pi-t?", ("ds-row-title",)))
        self.fr_psu = ds.Choice([("official", "Gyári (USB-PD 5 A)"),
                                 ("non_official", "Nem gyári (DC-DC)")], cur_psu, self._fr_set_psu)
        cell.append(self.fr_psu.widget)
        cell.append(ds.text(
            "A rendszer jelenleg nem gyári táphoz van beállítva, ezért ezt választottuk ki."
            if detected == "non_official" else
            "A rendszer jelenleg gyári táphoz van beállítva, ezért ezt javasoljuk. "
            "Ha külön tápegységről (DC-DC) megy, válts át rá.",
            ("ds-row-sub",)))
        cell.append(ds.text(
            "Részlet: config.txt (usb_max_current_enable=1 aktív)"
            if detected == "non_official" else
            "Részlet: config.txt (usb_max_current_enable=1 nincs bekapcsolva)",
            ("ds-rail-sum", "ds-dim", "ds-mono")))
        plate.append(cell)

        plate = page.section("Otthon-hangszóró (:8124)")
        sp_on = bool((self.draft.get("speaker") or {}).get("enabled"))
        self.fr_spk = ds.SwitchRow("Bemondások fogadása",
                                   "Hangbemondás a Home Assistant / Otthon szervertől",
                                   active=sp_on, on_toggle=self._fr_set_spk)
        plate.append(self.fr_spk.widget)
        page.note("A „Befejezés és indítás” menti a választásaidat, és megnyitja a kezdőlapot.")

    def _fr_set_psu(self, mode):
        self.draft["power_supply"] = mode
        self._paint_rail()

    def _fr_set_spk(self, on):
        self.draft.setdefault("speaker", {})["enabled"] = bool(on)
        self._paint_rail()

    # ---------- Befejezés és mentés ----------
    def _finish(self):
        self.draft["setup_done"] = True
        self.m.SETTINGS.clear()
        self.m.SETTINGS.update(self.draft)
        pth_settings.save(self.m.SETTINGS)

        # Alkalmazás: időzóna, táp (ha nem gyári), hangszóró, csempék
        tz = self.draft.get("timezone", "Europe/Budapest")
        if not os.environ.get("PTH_TEST"):
            self.m.run_async(self.m.root_cmd("timezone", tz), None, 10)
            if self.draft.get("power_supply") == "non_official":
                self.m.run_async(self.m.root_cmd("psu", "non_official"), None, 10)
            sp_on = bool((self.draft.get("speaker") or {}).get("enabled"))
            cmd = (["systemctl", "--user", "enable", "--now", "pi5-touch-home-speaker.service"]
                   if sp_on else
                   ["systemctl", "--user", "disable", "--now", "pi5-touch-home-speaker.service"])
            self.m.run_async(cmd, None, 10)
            pth_tiles.sync_system_tiles(self.m)

        self.app.reload_tiles()
        self.app._recolor()
        self.app._tick()
        self.app.show("home")
        if not os.environ.get("PTH_TEST") and hasattr(self.app, "_run_preload"):
            GLib.timeout_add_seconds(3, self.app._run_preload)
