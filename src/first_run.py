#!/usr/bin/env python3
"""Pi5 Touch Home – Első indítás beállító varázsló (amíg setup_done nincs true-ra állítva).

Lépések:
  - WiFi (csak ha nincs aktív hálózati kapcsolat)
  - Hely és napkelte (IP-alapú javaslat jóváhagyással / Home Assistant / időzóna városa / kézi) + időzóna
  - Home Assistant címe
  - Kezdőlapi csempék (alapkészlet ki/be + részletes szerkesztés)
  - Táptípus (config.txt usb_max_current_enable=1 felismerés) + Otthon-hangszóró ki/be

Tesztkapcsolók:
  PI5TH_FIRST_RUN=1 (vagy PTH_FIRST_RUN=1)  – megjeleníti akkor is, ha setup_done már true
  PI5TH_FIRST_RUN_NOWIFI=1                 – a WiFi lépést is mutatja teszteléshez
  PI5TH_FIRST_RUN_STEP=N                   – rögtön az N. (0-alapú) lépésre ugrik
"""
import copy
import json
import os
import threading
import time
import urllib.error
import urllib.request

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import settings as pth_settings  # noqa: E402
import settings_ui as pth_settings_ui  # noqa: E402
import tiles as pth_tiles  # noqa: E402

# Internet nélküli alapjavaslat az időzóna alapján
TZ_CITIES = {
    "Europe/Budapest": ("Budapest", 47.4979, 19.0402),
    "Europe/Vienna": ("Bécs", 48.2082, 16.3738),
    "Europe/Berlin": ("Berlin", 52.5200, 13.4050),
    "Europe/London": ("London", 51.5074, -0.1278),
    "Europe/Bucharest": ("Bukarest", 44.4268, 26.1025),
    "Europe/Prague": ("Prága", 50.0755, 14.4378),
    "Europe/Bratislava": ("Pozsony", 48.1486, 17.1077),
    "UTC": ("Budapest", 47.4979, 19.0402),
}


def should_show_first_run(cfg):
    if os.environ.get("PI5TH_FIRST_RUN") == "1" or os.environ.get("PTH_FIRST_RUN") == "1":
        return True
    if os.environ.get("PTH_DEMO_PAGE") or os.environ.get("PTH_DEMO_POWER") or os.environ.get("PTH_DEMO_LONGPRESS"):
        return False
    return not bool(cfg.get("setup_done", False))


def _line(text="", css=("info-s", "mono"), xalign=0.0, **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=xalign,
        ellipsize=Pango.EllipsizeMode.END,
        width_chars=1, max_width_chars=1, **kw,
    )


def _wrap(text="", css=("info-s", "mono"), xalign=0.0, **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=xalign,
        wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
        width_chars=1, max_width_chars=1, **kw,
    )


def _has_network(m):
    if os.environ.get("PI5TH_FIRST_RUN_NOWIFI") == "1":
        return False
    rc, out, _ = m.run(["nmcli", "-t", "-f", "STATE", "general"], 4)
    if rc == 0 and out.strip().startswith("connected"):
        return True
    _, ips, _ = m.run(["hostname", "-I"], 4)
    return bool(ips.split())


class FirstRunWizard:
    """Első indítás beállító képernyő (többlépéses, érintésre méretezve)."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.px = m.px
        self.steps = []
        self.step_idx = 0
        self.draft = {}
        self.page = self._build()

    def _build(self):
        px = self.px
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(16),
            css_classes=["page"], margin_start=px(56), margin_end=px(56),
            margin_top=px(30), margin_bottom=px(24),
        )

        # Fejléc: lépésszám + cím
        head = Gtk.Box(spacing=px(16))
        self.step_badge = _line("ELSŐ INDÍTÁS", ("key", "mono"))
        self.title_lbl = _line("Üdvözöl a Pi5 Touch Home", ("page-title",), hexpand=True)
        head_v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
        head_v.append(self.step_badge)
        head_v.append(self.title_lbl)
        head.append(head_v)
        page.append(head)

        self.status_lbl = _line("", ("status", "mono"))
        page.append(self.status_lbl)

        # Tartalom görgethető
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(10))
        scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=False,
        )
        scroll.set_kinetic_scrolling(True)
        scroll.set_overlay_scrolling(True)
        scroll.set_child(self.body)
        page.append(scroll)

        # Alsó navigációs sor (nagy érinthető gombok)
        nav = Gtk.Box(spacing=px(8), homogeneous=True)
        self.btn_prev = Gtk.Button(css_classes=["back"])
        self.m.btn_label(self.btn_prev, "← Előző")
        self.btn_prev.connect("clicked", lambda *_: self._go(-1))
        self.btn_next = Gtk.Button(css_classes=["back", "on"])
        self.m.btn_label(self.btn_next, "Tovább →")
        self.btn_next.connect("clicked", lambda *_: self._go(1))
        nav.append(self.btn_prev)
        nav.append(self.btn_next)
        page.append(nav)
        return page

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
        self.steps = []
        if not has_net:
            self.steps.append(("wifi", "WiFi kapcsolat"))
        self.steps.extend([
            ("location", "Hely, napkelte és időzóna"),
            ("ha", "Home Assistant"),
            ("tiles", "Kezdőlap csempék"),
            ("power", "Táp és hangszóró"),
        ])

        env_step = os.environ.get("PI5TH_FIRST_RUN_STEP")
        if env_step and env_step.isdigit():
            self.step_idx = max(0, min(len(self.steps) - 1, int(env_step)))
        else:
            self.step_idx = 0

        self.app.show("first_run")
        self._render_step()
        return False

    def _go(self, delta):
        self._collect_current_step()
        self.m.set_osk_visible(False)
        nxt = self.step_idx + delta
        if nxt < 0:
            return
        if nxt >= len(self.steps):
            self._finish()
            return
        self.step_idx = nxt
        self._render_step()

    def _collect_current_step(self):
        if not self.steps:
            return
        key = self.steps[self.step_idx][0]
        if key == "location" and hasattr(self, "fr_city"):
            name = self.fr_city.get_text().strip() or self.draft["location"]["name"]
            try:
                lat = float(self.fr_lat.get_text().strip().replace(",", "."))
                lon = float(self.fr_lon.get_text().strip().replace(",", "."))
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    self.draft["location"] = {"name": name, "lat": lat, "lon": lon}
            except ValueError:
                pass
        elif key == "ha" and hasattr(self, "fr_ha_url"):
            url = self.fr_ha_url.get_text().strip().rstrip("/")
            if url and not url.startswith(("http://", "https://")):
                url = "http://" + url
            if url:
                self.draft["home_assistant_url"] = url

    def _render_step(self):
        self.m.clear(self.body)
        self.status_lbl.set_label("")
        key, title = self.steps[self.step_idx]
        total = len(self.steps)
        self.step_badge.set_label(f"ELSŐ INDÍTÁS · {self.step_idx + 1} / {total}. LÉPÉS")
        self.title_lbl.set_label(title)

        self.btn_prev.set_sensitive(self.step_idx > 0)
        is_last = (self.step_idx == total - 1)
        self.m.btn_label(self.btn_next, "Befejezés és indítás" if is_last else "Tovább →")

        if key == "wifi":
            self._render_wifi()
        elif key == "location":
            self._render_location()
        elif key == "ha":
            self._render_ha()
        elif key == "tiles":
            self._render_tiles()
        elif key == "power":
            self._render_power()

    # ---------- WiFi lépés (csak ha nincs kapcsolat) ----------
    def _render_wifi(self):
        px = self.px
        self.body.append(_wrap(
            "Nincs aktív hálózati kapcsolat. Csatlakozz egy WiFi hálózathoz, vagy lépj tovább internet nélkül.",
            ("info-s", "mono", "dim"),
        ))
        scan_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(scan_btn, "Hálózatok keresése")
        scan_btn.connect("clicked", lambda *_: self._fr_wifi_scan())
        self.body.append(scan_btn)
        self.fr_wifi_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        self.body.append(self.fr_wifi_list)
        self._fr_wifi_scan()

    def _fr_wifi_scan(self):
        self.status_lbl.set_label("WiFi hálózatok keresése…")
        self.m.clear(self.fr_wifi_list)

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
        if self.steps[self.step_idx][0] != "wifi":
            return
        self.m.clear(self.fr_wifi_list)
        for ssid, (sig, sec, act) in sorted(nets.items(), key=lambda kv: (not kv[1][2], -kv[1][0]))[:10]:
            txt = f"{ssid}   {sig}%{'   jelszavas' if sec else ''}{'   csatlakozva' if act else ''}"
            b = Gtk.Button(css_classes=["row"] + (["on"] if act else []))
            self.m.btn_label(b, txt, xalign=0.0)
            b.connect("clicked", lambda _b, s=ssid, sc=sec: self._fr_wifi_pick(s, sc))
            self.fr_wifi_list.append(b)
        if nets:
            self.status_lbl.set_label(f"{len(nets)} hálózat – koppints a csatlakozáshoz, vagy Tovább")
        else:
            self.status_lbl.set_label("Nem található hálózat " + err.strip()[:80])

    def _fr_wifi_pick(self, ssid, secured):
        if secured:
            self.app._open_password(
                f"WiFi: {ssid}", "Add meg a hálózat jelszavát",
                "Csatlakozás", "first_run", lambda pw: self._fr_wifi_connect(ssid, pw),
            )
        else:
            self._fr_wifi_connect(ssid, None)

    def _fr_wifi_connect(self, ssid, pw):
        self.status_lbl.set_label(f"Csatlakozás: {ssid}…")

        def done(rc, out, err):
            if rc == 0:
                self.status_lbl.set_label(f"Csatlakozva: {ssid}")
                self._fr_wifi_scan()
            else:
                self.status_lbl.set_label("Nem sikerült: " + (err.strip() or out.strip())[:100])
        self.m.wifi_connect_async(ssid, pw, done, 45)

    # ---------- Hely, napkelte és időzóna ----------
    def _render_location(self):
        px = self.px
        loc = self.draft["location"]
        tz = self.draft.get("timezone", "Europe/Budapest")

        self.body.append(_wrap(
            "A kezdőlap háttérszíne és a 24 órás fénysáv a megadott hely napkeltéjét és napnyugtáját követi. "
            "Internet nélkül az időzóna városa az alapjavaslat; jóváhagyással lekérdezhető IP alapján vagy Home Assistantból is.",
            ("info-s", "mono", "dim"),
        ))

        # Automatikus javaslat gombok (jóváhagyásos!)
        auto_row = Gtk.Box(spacing=px(4), homogeneous=True)
        b_ip = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(b_ip, "Hely lekérdezése IP alapján")
        b_ip.connect("clicked", lambda *_: self._suggest_by_ip())
        b_ha = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(b_ha, "Home Assistant otthon-helye")
        b_ha.connect("clicked", lambda *_: self._suggest_by_ha())
        b_tz = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(b_tz, "Időzóna városa (offline)")
        b_tz.connect("clicked", lambda *_: self._suggest_by_tz())
        for b in (b_ip, b_ha, b_tz):
            auto_row.append(b)
        self.body.append(auto_row)

        # Kézi mezők
        form = Gtk.Box(spacing=px(6), margin_top=px(4))
        self.fr_city = Gtk.Entry(placeholder_text="Város", hexpand=True)
        self.fr_city.set_text(str(loc.get("name", "Budapest")))
        self.fr_lat = Gtk.Entry(placeholder_text="Szélesség", width_chars=11)
        self.fr_lat.set_text(f"{float(loc.get('lat', 47.4979)):.4f}")
        self.fr_lon = Gtk.Entry(placeholder_text="Hosszúság", width_chars=11)
        self.fr_lon.set_text(f"{float(loc.get('lon', 19.0402)):.4f}")
        for w in (self.fr_city, self.fr_lat, self.fr_lon):
            form.append(w)
        self.body.append(form)

        # Magyar város gyorsválasztók
        self.body.append(_line("GYORSVÁLASZTÁS", ("key", "mono", "sect")))
        c1 = Gtk.Box(spacing=px(2), homogeneous=True)
        c2 = Gtk.Box(spacing=px(2), homogeneous=True)
        for i, (cn, la, lo) in enumerate(pth_settings_ui.COMMON_CITIES):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, cn)
            b.connect("clicked", lambda _b, n=cn, a=la, o=lo: self._apply_loc(n, a, o, f"Kiválasztva: {n}"))
            (c1 if i < 3 else c2).append(b)
        self.body.append(c1)
        self.body.append(c2)

        # Időzóna
        self.body.append(_line("IDŐZÓNA", ("key", "mono", "sect")))
        tz1 = Gtk.Box(spacing=px(2), homogeneous=True)
        tz2 = Gtk.Box(spacing=px(2), homogeneous=True)
        self.fr_tz_btns = {}
        for i, z in enumerate(pth_settings_ui.COMMON_TIMEZONES):
            b = Gtk.Button(css_classes=["chip"] + (["on"] if z == tz else []))
            self.m.btn_label(b, z.replace("Europe/", ""))
            b.connect("clicked", lambda _b, zz=z: self._pick_tz(zz))
            self.fr_tz_btns[z] = b
            (tz1 if i < 3 else tz2).append(b)
        self.body.append(tz1)
        self.body.append(tz2)

    def _apply_loc(self, name, lat, lon, msg):
        self.draft["location"] = {"name": name, "lat": float(lat), "lon": float(lon)}
        if hasattr(self, "fr_city"):
            self.fr_city.set_text(name)
            self.fr_lat.set_text(f"{float(lat):.4f}")
            self.fr_lon.set_text(f"{float(lon):.4f}")
        self.status_lbl.set_label(msg)

    def _pick_tz(self, tz):
        self.draft["timezone"] = tz
        for z, b in self.fr_tz_btns.items():
            if z == tz:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")
        self.status_lbl.set_label(f"Időzóna: {tz}")

    def _suggest_by_tz(self):
        tz = self.draft.get("timezone", "Europe/Budapest")
        cn, la, lo = TZ_CITIES.get(tz, ("Budapest", 47.4979, 19.0402))
        self._apply_loc(cn, la, lo, f"Időzóna alapján javasolva: {cn}")

    def _suggest_by_ip(self):
        self.status_lbl.set_label("Hely lekérdezése IP-cím alapján…")

        def work():
            for url in ("https://ipwho.is/", "http://ip-api.com/json/?fields=status,city,lat,lon,timezone"):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "pi5-touch-home"})
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        d = json.loads(resp.read().decode("utf-8", errors="replace"))
                    lat = d.get("latitude", d.get("lat"))
                    lon = d.get("longitude", d.get("lon"))
                    city = d.get("city") or "Helyi város"
                    tz = d.get("timezone")
                    if isinstance(tz, dict):
                        tz = tz.get("id")
                    if lat is not None and lon is not None:
                        GLib.idle_add(self._on_ip_loc, str(city), float(lat), float(lon), tz)
                        return
                except (OSError, ValueError, urllib.error.URLError):
                    continue
            GLib.idle_add(self._loc_status,
                          "IP-alapú helymeghatározás nem érhető el – maradj a kézi vagy időzónás javaslatnál")
        threading.Thread(target=work, daemon=True).start()

    def _on_location_step(self):
        return bool(self.steps) and self.steps[self.step_idx][0] == "location"

    def _loc_status(self, msg):
        if self._on_location_step():
            self.status_lbl.set_label(msg)
        return False

    def _on_ip_loc(self, city, lat, lon, tz):
        # A lekérdezés háttérben fut: ha közben továbbléptek, ne írja felül a vázlatot
        if not self._on_location_step():
            return False
        self._apply_loc(city, lat, lon, f"IP alapján javasolva: {city} ({lat:.2f}, {lon:.2f})")
        if isinstance(tz, str) and tz in getattr(self, "fr_tz_btns", {}):
            self._pick_tz(tz)

    def _suggest_by_ha(self):
        ha_url = self.draft.get("home_assistant_url", "http://homeassistant.local:8123").rstrip("/")
        self.status_lbl.set_label(f"Home Assistant lekérdezése ({ha_url})…")

        def work():
            try:
                req = urllib.request.Request(f"{ha_url}/api/config", headers={"User-Agent": "pi5-touch-home"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    d = json.loads(resp.read().decode("utf-8", errors="replace"))
                lat, lon = d.get("latitude"), d.get("longitude")
                name = d.get("location_name") or "Otthon"
                tz = d.get("time_zone")
                if lat is not None and lon is not None:
                    GLib.idle_add(self._on_ip_loc, str(name), float(lat), float(lon), tz)
                    return
            except (OSError, ValueError, urllib.error.URLError):
                pass
            GLib.idle_add(self._loc_status,
                          "Home Assistant hely nem kérdezhető le bejelentkezés nélkül – add meg kézzel")
        threading.Thread(target=work, daemon=True).start()

    # ---------- Home Assistant címe ----------
    def _render_ha(self):
        px = self.px
        self.body.append(_wrap(
            "Ha használsz Home Assistantot a helyi hálózaton, add meg a címét. "
            "Ha nincs, nyugodtan hagyd ki – később bármikor beállítható a Beállítások › Kezdőlap menüben.",
            ("info-s", "mono", "dim"),
        ))
        self.fr_ha_url = Gtk.Entry(placeholder_text="http://homeassistant.local:8123", hexpand=True)
        self.fr_ha_url.set_text(str(self.draft.get("home_assistant_url") or "http://homeassistant.local:8123"))
        self.body.append(self.fr_ha_url)

        has_ha = any(t.get("id") == "home_assistant" and t.get("enabled", True)
                     for t in self.draft.get("tiles", []))
        row = Gtk.Box(spacing=px(4), homogeneous=True, margin_top=px(6))
        self.fr_ha_yes = Gtk.Button(css_classes=["chip"] + (["on"] if has_ha else []))
        self.m.btn_label(self.fr_ha_yes, "Otthon csempe bekapcsolása")
        self.fr_ha_yes.connect("clicked", lambda *_: self._fr_ha_toggle(True))
        self.fr_ha_no = Gtk.Button(css_classes=["chip"] + ([] if has_ha else ["on"]))
        self.m.btn_label(self.fr_ha_no, "Nincs Home Assistant (kihagyás)")
        self.fr_ha_no.connect("clicked", lambda *_: self._fr_ha_toggle(False))
        row.append(self.fr_ha_yes)
        row.append(self.fr_ha_no)
        self.body.append(row)

    def _fr_ha_toggle(self, on):
        for t in self.draft.get("tiles", []):
            if t.get("id") == "home_assistant":
                t["enabled"] = bool(on)
        for b, act in ((self.fr_ha_yes, on), (self.fr_ha_no, not on)):
            if act:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")
        self.status_lbl.set_label("Otthon csempe bekapcsolva" if on else "Otthon csempe kihagyva")

    # ---------- Kezdőlapi csempék ----------
    def _render_tiles(self):
        px = self.px
        self.body.append(_wrap(
            "Válaszd ki, mely csempék jelenjenek meg a kezdőlapon (legalább 1, legfeljebb 12). "
            "Később bármikor szerkesztheted, vagy új weboldalt / programot adhatsz hozzá.",
            ("info-s", "mono", "dim"),
        ))
        self.fr_tiles_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        self.body.append(self.fr_tiles_box)
        self._fr_refresh_tiles()

    def _fr_refresh_tiles(self):
        self.m.clear(self.fr_tiles_box)
        tiles = self.draft.get("tiles", [])
        act_cnt = sum(1 for t in tiles if t.get("enabled", True))
        for idx, t in enumerate(tiles):
            en = bool(t.get("enabled", True))
            b = Gtk.Button(css_classes=["row"] + (["on"] if en else []))
            st = "BE" if en else "KI"
            sub = pth_tiles.tile_detail_text(t, self.draft)
            self.m.btn_label(b, f"[{st}]  {t.get('name', '?')}   ·   {pth_tiles.tile_type_label(t)}"
                             + (f" ({sub})" if sub else ""), xalign=0.0)
            b.connect("clicked", lambda _b, i=idx: self._fr_toggle_tile(i))
            self.fr_tiles_box.append(b)
        self.status_lbl.set_label(f"{act_cnt} aktív csempe kiválasztva (az „Összes” gomb mindig megjelenik)")

    def _fr_toggle_tile(self, idx):
        tiles = self.draft.get("tiles", [])
        if not (0 <= idx < len(tiles)):
            return
        cur = bool(tiles[idx].get("enabled", True))
        act_cnt = sum(1 for t in tiles if t.get("enabled", True))
        if cur and act_cnt <= 1:
            self.status_lbl.set_label("Legalább 1 csempének aktívnak kell maradnia")
            return
        if not cur and act_cnt >= pth_settings.MAX_TILES:
            self.status_lbl.set_label(f"Legfeljebb {pth_settings.MAX_TILES} csempe lehet aktív")
            return
        tiles[idx]["enabled"] = not cur
        self._fr_refresh_tiles()

    # ---------- Táptípus és Hangszóró ----------
    def _render_power(self):
        px = self.px
        detected = pth_settings.detect_power_supply()
        cur_psu = self.draft.get("power_supply", detected)
        det_txt = ("usb_max_current_enable=1 megtalálva a config.txt-ben → „Nem gyári táp” javasolva."
                   if detected == "non_official"
                   else "usb_max_current_enable=1 nincs a config.txt-ben → „Gyári táp” javasolva.")
        self.body.append(_line("TÁPTÍPUS", ("key", "mono")))
        self.body.append(_wrap(det_txt, ("info-s", "mono", "dim")))

        prow = Gtk.Box(spacing=px(4), homogeneous=True)
        self.fr_psu_off = Gtk.Button(css_classes=["chip"] + (["on"] if cur_psu == "official" else []))
        self.m.btn_label(self.fr_psu_off, "Gyári táp (USB-PD 5 A)")
        self.fr_psu_off.connect("clicked", lambda *_: self._fr_set_psu("official"))
        self.fr_psu_non = Gtk.Button(css_classes=["chip"] + (["on"] if cur_psu == "non_official" else []))
        self.m.btn_label(self.fr_psu_non, "Nem gyári táp (DC-DC)")
        self.fr_psu_non.connect("clicked", lambda *_: self._fr_set_psu("non_official"))
        prow.append(self.fr_psu_off)
        prow.append(self.fr_psu_non)
        self.body.append(prow)

        self.body.append(_line("OTTHON-HANGSZÓRÓ SZOLGÁLTATÁS (:8124)", ("key", "mono", "sect")))
        self.body.append(_wrap(
            "Hálózati hangbemondás fogadása a Home Assistant / Otthon szervertől. Alapból kikapcsolható, ha nem használod.",
            ("info-s", "mono", "dim"),
        ))
        sp_on = bool((self.draft.get("speaker") or {}).get("enabled"))
        srow = Gtk.Box(spacing=px(4), homogeneous=True)
        self.fr_spk_on = Gtk.Button(css_classes=["chip"] + (["on"] if sp_on else []))
        self.m.btn_label(self.fr_spk_on, "Hangszóró bekapcsolva")
        self.fr_spk_on.connect("clicked", lambda *_: self._fr_set_spk(True))
        self.fr_spk_off = Gtk.Button(css_classes=["chip"] + ([] if sp_on else ["on"]))
        self.m.btn_label(self.fr_spk_off, "Hangszóró kikapcsolva")
        self.fr_spk_off.connect("clicked", lambda *_: self._fr_set_spk(False))
        srow.append(self.fr_spk_on)
        srow.append(self.fr_spk_off)
        self.body.append(srow)

    def _fr_set_psu(self, mode):
        self.draft["power_supply"] = mode
        for b, act in ((self.fr_psu_off, mode == "official"), (self.fr_psu_non, mode == "non_official")):
            if act:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

    def _fr_set_spk(self, on):
        self.draft.setdefault("speaker", {})["enabled"] = bool(on)
        for b, act in ((self.fr_spk_on, on), (self.fr_spk_off, not on)):
            if act:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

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
