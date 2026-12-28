#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Szolgáltatások (v0.3, 2. lépcső B kör).

Gyökér: a szolgáltatások egy-egy sora élő állapottal (Fut / Áll). Aloldalak:
  bemondasok – hálózati hangszóró (speaker.py, :8124 API): kapcsoló, kapcsolódás, próbahang,
               zene kezelése bemondás alatt, hangerő (főzőlap-csúszkák), token (nem kötelező)
  token      – a bemondás-token megadása (jelszómező)
  smb        – fájlmegosztás (~/Könyvtár): kapcsoló, jelszó, kapcsolódási adatok
  smb_jelszo – SMB-jelszó (legalább 8 karakter), bekapcsoláskor és módosításkor
  vnc        – távoli képernyő, csak SSH mellett és csak SSH-alagúton (127.0.0.1:5900)
  ha         – Home Assistant: cím, kulcs, állapot; ha_eszkozok: mi látsszon (settings_ha.py)
  ssh        – távoli belépés: be / ki (kikapcsolás két koppintással), jelszavas belépés,
               kulcsok beolvasása, párosítási mód (10 perc, főzőlap-időzítő), kulcsok törlése

A háttérlogika (kulcskezelés, állapotolvasás) a services_ui.py-ban maradt, változatlanul;
root műveletek kizárólag a pi5-touch-home-root segéden át futnak. Nincs „Frissítés” gomb:
a látható aloldal 5 mp-enként magától frissül (SettingsFrame.tick).
"""
import os
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import ds  # noqa: E402
import services_ui as svc  # noqa: E402
import settings as pth_settings  # noqa: E402
import settings_ha  # noqa: E402
import speaker as pth_speaker  # noqa: E402
try:
    import vnc_guard as pth_vnc_guard  # noqa: E402
except ImportError:
    pth_vnc_guard = None

FACTS = frozenset({"spk", "smb", "ssh", "keys", "vnc", "viewers"})      # ennyiből áll össze a gyökér
SPEAKER_UNIT = "pi5-touch-home-speaker.service"
PAIR_MINUTES = 10


def _running_text(states):
    """[(név, fut-e)] → „Fut: Bemondások, SSH” vagy „Mind áll”."""
    names = [n for n, on in states if on]
    return "Fut: " + ", ".join(names) if names else "Mind áll"


def menu_summary(cfg, ssh_active=True):
    """Egysoros összefoglaló a kategóriasávba a mentett beállításokból (amíg a kategória
    nem olvasta ki az élő állapotot)."""
    vnc_on = bool((cfg.get("vnc") or {}).get("enabled", True)) and ssh_active
    return _running_text([("Bemondások", (cfg.get("speaker") or {}).get("enabled")),
                          ("SMB", (cfg.get("smb") or {}).get("enabled")),
                          ("SSH", ssh_active), ("VNC", vnc_on)])


def _last_line(txt, fallback):
    e = (txt or "").strip().splitlines()
    return e[-1] if e else fallback


class ServicesCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._spk_cfg = pth_speaker.load_config()
        self._facts = {}             # amit a szolgáltatásokról legutóbb megtudtunk, bármelyik lap olvasta is ki
        self._spk_rev = 0            # a bemondások beállításának saját módosításai
        self._spk_save_src = 0
        self._spk_testing = False
        self._smb_busy = False
        self._smb_on = None
        self._smb_changing = False
        self._ssh_busy = False
        self._ssh_state = {"active": True, "password_auth": True, "pairing_until": 0,
                           "pairing_restore": True}
        self._ssh_keys_count = None
        self._ssh_keys_sig = None
        self._ssh_fps_loaded = False
        self._ssh_conn = (None, None)
        self._pair_src = 0
        self.ssh_active = True          # a sáv összefoglalójához
        self.nav = ds.NavStack("root", self._build_root())
        self.nav.add("bemondasok", self._build_speaker())
        self.nav.add("token", self._build_token())
        self.nav.add("smb", self._build_smb())
        self.nav.add("smb_jelszo", self._build_smb_password())
        self.nav.add("vnc", self._build_vnc())
        self.nav.add("ssh", self._build_ssh())
        self.ha = settings_ha.HomeAssistantPages(self)
        self.home_plate.append(self.ha.row.widget)

    # ------------------------------------------------------------------ közös
    def _test(self):
        return bool(os.environ.get("PTH_TEST"))

    def _shown(self, sub):
        """Igaz, ha ez az aloldal látszik: későn érkező háttér-eredmény nem ír rejtett lapra."""
        return (self.app.stack.get_visible_child_name() == "settings"
                and self.f.current == "szolgaltatasok" and self.nav.current() == sub)

    def _bg(self, work, done):
        def run():
            res = work()
            GLib.idle_add(lambda: (done(*res) if isinstance(res, tuple) else done(res), False)[1])
        threading.Thread(target=run, daemon=True).start()

    def menu_summary(self):
        """Az élő állapotból, ha a gyökér már kiolvasta (ugyanaz, mint a sorok Fut / Áll értéke)."""
        f = self._facts
        if not self._known():
            return menu_summary(self.m.SETTINGS, self.ssh_active)
        ssh = f["ssh"]["active"]
        return _running_text([("Bemondások", f["spk"]), ("SMB", f["smb"]), ("SSH", ssh), ("VNC", f["vnc"] and ssh)])

    def _known(self):
        return FACTS <= self._facts.keys()

    def _learn(self, **facts):
        """Új tudnivaló: a gyökér sorai és a bal sáv is rögtön követik, ha épp az látszik."""
        self._facts.update(facts)
        if self._known():
            self._paint_root()
            self.f.refresh_rail()

    # ------------------------------------------------------------------ gyökér
    def _build_root(self):
        page = ds.Page("Szolgáltatások")
        self.root_page = page
        plate = page.section("Ezen a hálózaton")
        self.row_spk = ds.nav_row("Bemondások", "Hálózati hangszóró, :8124 API", value="…",
                                  on_tap=lambda: self.f.push("bemondasok"))
        self.row_smb = ds.nav_row("Fájlmegosztás (SMB)",
                                  f"A ~/{pth_settings.LIBRARY_NAME} mappa a helyi hálózaton",
                                  value="…", on_tap=lambda: self.f.push("smb"))
        plate.append(self.row_spk.widget)
        plate.append(self.row_smb.widget)
        self.home_plate = plate
        plate = page.section("Távoli elérés")
        self.row_ssh = ds.nav_row("SSH", "Távoli belépés, kulcsok, párosítás", value="…",
                                  on_tap=lambda: self.f.push("ssh"))
        self.row_vnc = ds.nav_row("Távoli képernyő (VNC)", "Csak SSH-alagúton", value="…",
                                  on_tap=lambda: self.f.push("vnc"))
        plate.append(self.row_ssh.widget)
        plate.append(self.row_vnc.widget)
        page.note("A távoli képernyő az SSH-t követi: SSH nélkül nem fut, és a hálózatról "
                  "közvetlenül sosem érhető el.")
        return page.widget

    def refresh_root(self):
        m, rev = self.m, self._spk_rev

        def work():
            rc, out, _ = svc._run(["systemctl", "--user", "is-active", SPEAKER_UNIT], 4)
            spk_act = rc == 0 and out.strip() == "active"
            spk_cfg = pth_speaker.load_config()
            rc, out, _ = m.run(m.root_cmd("smb", "status"), 6)
            smb_on = (out.strip() == "enabled") if rc == 0 else bool(
                (m.SETTINGS.get("smb") or {}).get("enabled"))
            ssh_st = svc.read_ssh_status(m)
            keys = len(svc.parse_authorized_keys())
            return spk_act, spk_cfg, smb_on, ssh_st, keys, svc.is_wayvnc_running(), \
                svc.detect_vnc_clients(), rev
        self._bg(work, self._root_apply)

    def _root_apply(self, spk_act, spk_cfg, smb_on, ssh_st, keys, vnc_run, vnc_cli, rev):
        self._ssh_state = ssh_st
        self.ssh_active = ssh_st["active"]
        if rev == self._spk_rev:                 # különben közben itt módosult, a fájl a régebbi
            self._spk_cfg = spk_cfg
        self._learn(spk=spk_act, smb=smb_on, ssh=ssh_st, keys=keys, vnc=vnc_run, viewers=vnc_cli)

    def _paint_root(self):
        """A gyökér sorai a legutóbb megtudottakból."""
        if not self._shown("root"):
            return
        f, spk_cfg = self._facts, self._spk_cfg
        spk_act, smb_on, ssh_st, keys, vnc_run, vnc_cli = (f[k] for k in ("spk", "smb", "ssh", "keys", "vnc", "viewers"))
        sp_en = bool((self.m.SETTINGS.get("speaker") or {}).get("enabled"))
        mode = ("zene szünetel" if spk_cfg["duck_mode"] == "pause"
                else f"zene lehalkul {spk_cfg['duck_level']}%-ra")
        if spk_act:
            self.row_spk.set_value("Fut")
            self.row_spk.set_subtitle(f":{spk_cfg['port']}, {mode}, hangerő {spk_cfg['volume']}%")
        else:
            self.row_spk.set_value("Indul…" if sp_en else "Áll")
            self.row_spk.set_subtitle(f"Hálózati hangszóró, :{spk_cfg['port']} API")
        host = pth_settings.safe_hostname()
        self.row_smb.set_value("Fut" if smb_on else "Áll")
        self.row_smb.set_subtitle(f"\\\\{host}\\{pth_settings.LIBRARY_NAME}" if smb_on else
                                  f"A ~/{pth_settings.LIBRARY_NAME} mappa a helyi hálózaton")
        if ssh_st["active"]:
            auth = "kulcs és jelszó" if ssh_st["password_auth"] else "csak kulccsal"
            if ssh_st["pairing_until"] > int(time.time()):
                auth = "párosítás folyamatban"
            self.row_ssh.set_value("Fut")
            self.row_ssh.set_subtitle(f":22, {auth}, {keys} kulcs")
        else:
            self.row_ssh.set_value("Áll")
            self.row_ssh.set_subtitle("Távolról senki sem léphet be")
        vnc_en = bool((self.m.SETTINGS.get("vnc") or {}).get("enabled", True))
        if not ssh_st["active"]:
            self.row_vnc.set_value("Áll")
            self.row_vnc.set_subtitle("SSH kell hozzá")
        elif vnc_run or (self._test() and vnc_en):
            self.row_vnc.set_value("Fut")
            self.row_vnc.set_subtitle(f"{vnc_cli} néző csatlakozva" if vnc_cli else
                                      "Csak SSH-alagúton, most nincs néző")
        else:
            self.row_vnc.set_value("Áll")
            self.row_vnc.set_subtitle("Csak SSH-alagúton")

    # ------------------------------------------------------------------ keret-felület
    def on_show(self):
        self.refresh_root()
        self.ha.on_show()

    def on_sub(self, sub):
        if sub in settings_ha.SUBPAGES:
            self.ha.on_sub(sub)
        if sub == "bemondasok":
            self.refresh_speaker()
        elif sub == "smb":
            self.refresh_smb()
        elif sub == "vnc":
            self.refresh_vnc()
        elif sub == "ssh":
            self.refresh_ssh()

    def on_leave(self, sub):
        if sub in ("token", "smb_jelszo"):
            ent = self.tok_entry if sub == "token" else self.smb_entry
            ent.set_text("")
            ds.disarm_entry(ent)
            self.m.set_osk_visible(False)
        elif sub == "ssh" and self._pair_src:
            GLib.source_remove(self._pair_src)
            self._pair_src = 0
        self.ha.on_leave(sub)

    def on_return(self, page):
        if page == "root" and self._known():
            self._paint_root()
        elif page == "bemondasok":
            self._speaker_controls()
        elif page == "smb" and self._smb_on is not None and not self._smb_busy:
            self._smb_show(self._smb_on)
        if page == "root" or page in settings_ha.SUBPAGES:
            self.ha.on_return()

    def tick(self):
        cur = self.nav.current()
        self.ha.watch()
        if cur == "root":
            self.refresh_root()
        elif cur == "bemondasok":
            self._speaker_live()
        elif cur == "smb" and not self._smb_busy:
            self.refresh_smb()
        elif cur == "vnc":
            self.refresh_vnc()
        elif cur == "ssh" and not self._ssh_busy:
            self.refresh_ssh(keep_fps=True)

    # ================================================================== Bemondások
    def _build_speaker(self):
        page = ds.Page("Bemondások")
        self.spk_page = page
        plate = page.section()
        self.spk_switch = ds.SwitchRow("Bemondások fogadása", "…", on_toggle=self._speaker_set)
        plate.append(self.spk_switch.widget)
        self.spk_text_switch = ds.SwitchRow(
            "Szöveg a képernyőn", "A bemondás szövege kártyán is megjelenik, ha a küldő mellékeli",
            on_toggle=self._speaker_show_text)
        plate.append(self.spk_text_switch.widget)

        plate = page.section("Kapcsolódás")
        self.spk_api = ds.Row("API cím", "…")
        self.spk_local = ds.Row("Helyi név", "…")
        for r in (self.spk_api, self.spk_local):
            r.sub.add_css_class("ds-mono")
            plate.append(r.widget)
        self.spk_auth = ds.Row("Hitelesítés", "…")
        plate.append(self.spk_auth.widget)

        plate = page.section("Próba")
        self.spk_last, self.spk_test_btn = ds.action_row(
            "Utolsó bemondás", "…", "Próbahang", self._speaker_test)
        plate.append(self.spk_last.widget)

        plate = page.section("Zene bemondás alatt")
        self.spk_pause = ds.RadioRow("Szünetel", "A lejátszó megáll, a bemondás után folytatja",
                                     on_tap=lambda: self._speaker_duck_mode("pause"))
        self.spk_duck = ds.RadioRow("Lehalkul", "Halkabban szól tovább a bemondás alatt",
                                    on_tap=lambda: self._speaker_duck_mode("duck"))
        plate.append(self.spk_pause.widget)
        plate.append(self.spk_duck.widget)
        self.spk_duck_cell = ds.SliderCell(
            "Lehalkítás szintje", pth_speaker.DUCK_LEVEL_MIN, pth_speaker.DUCK_LEVEL_MAX, 5,
            pth_speaker.DUCK_LEVEL_DEFAULT, sub=f"Alap: {pth_speaker.DUCK_LEVEL_DEFAULT}%",
            on_change=self._speaker_duck_level)
        plate.append(self.spk_duck_cell.widget)

        plate = page.section("Hangerő")
        self.spk_vol_cell = ds.SliderCell(
            "Bemondás hangereje", 10, 100, 5, 80,
            note="100%: olyan hangos, mint a zene. A küldő program hangereje ezen belül számít.",
            icon="hang", sub="Alap: 80%", on_change=self._speaker_volume)
        plate.append(self.spk_vol_cell.widget)

        plate = page.section("Biztonsági token")
        self.spk_tok_row = ds.Row("Token", "…")
        plate.append(self.spk_tok_row.widget)
        acts = Gtk.Box(spacing=ds.dp(8), css_classes=["ds-cell"])
        self.spk_tok_set = ds.button("Token megadása", lambda: self.f.push("token"))
        self.spk_tok_clr = ds.button("Token törlése", self._speaker_token_clear)
        acts.append(self.spk_tok_set)
        acts.append(self.spk_tok_clr)
        plate.append(acts)
        page.note("A token nem kötelező. Ha megadod, a bemondás csak "
                  "„Authorization: Bearer <token>” fejléccel érkezhet.")
        return page.widget

    def refresh_speaker(self):
        self._spk_cfg = pth_speaker.load_config()
        self._speaker_controls()
        self._speaker_live()

    def _speaker_controls(self):
        cfg = self._spk_cfg
        self.spk_text_switch.set_active((self.m.SETTINGS.get("speaker") or {}).get("show_text", True))
        mode = cfg.get("duck_mode", "pause")
        self.spk_pause.set_selected(mode == "pause")
        self.spk_duck.set_selected(mode == "duck")
        dl = pth_speaker.normalize_duck_level(cfg.get("duck_level", pth_speaker.DUCK_LEVEL_DEFAULT))
        self.spk_duck_cell.slider.set_value(dl)
        self.spk_duck_cell.set_note(
            "„Szünetel” módban a nem megállítható lejátszó teljesen elhalkul." if mode == "pause" else "")
        self.spk_vol_cell.slider.set_value(max(10, min(100, int(cfg.get("volume", 80)))))
        has_tok = bool(cfg.get("token"))
        self.spk_tok_row.set_subtitle("Beállítva: csak érvényes tokennel fogad kérést" if has_tok
                                      else "Nincs: a helyi hálózatról token nélkül is jöhet bemondás")
        self.spk_tok_row.set_value("van" if has_tok else "nincs")
        ds.set_button_text(self.spk_tok_set, "Token módosítása" if has_tok else "Token megadása")
        self.spk_tok_clr.set_sensitive(has_tok)
        self.spk_auth.set_subtitle("Authorization: Bearer <token> fejléc kell" if has_tok
                                   else "Token nélkül, csak a helyi hálózatról")

    def _speaker_live(self):
        en = bool((self.m.SETTINGS.get("speaker") or {}).get("enabled"))
        port = self._spk_cfg.get("port", 8124)

        def work():
            last = pth_speaker.load_last_play()
            ip = svc.current_ip(use_cache=False)
            rc, out, _e = svc._run(["systemctl", "--user", "is-active", SPEAKER_UNIT], 5)
            return en, port, last, ip, rc == 0 and out.strip() == "active"
        self._bg(work, self._speaker_live_apply)

    def _speaker_live_apply(self, en, port, last, ip, active):
        self._learn(spk=active)
        if not self._shown("bemondasok"):
            return
        _u, ip, host, target = svc.conn_target(ip)
        self.spk_api.set_subtitle(f"POST http://{target}:{port}/play")
        self.spk_local.widget.set_visible(bool(ip and host))
        if ip and host:
            self.spk_local.set_subtitle(f"POST http://{host}.local:{port}/play")
        if last and last.get("time"):
            src = "helyi próbahang" if last.get("kind") == "test" else \
                f"innen: {last.get('ip') or 'ismeretlen'}"
            self.spk_last.set_subtitle(f"{last['time']}, {src}")
        else:
            self.spk_last.set_subtitle("Még nem érkezett")
        self.spk_switch.set_active(en)
        self.spk_switch.set_subtitle(
            (f"Fut, :{port}" if en else f"Kikapcsolva, de még fut (:{port})") if active else
            f"Engedélyezve, indul… (:{port})" if en else "Kikapcsolva")

    def _speaker_schedule_save(self, msg, immediate=False):
        self._spk_rev += 1
        if self._spk_save_src:
            GLib.source_remove(self._spk_save_src)
            self._spk_save_src = 0
        if immediate:
            self._speaker_commit(msg)
        else:
            self._spk_save_src = GLib.timeout_add(650, self._speaker_commit, msg)

    def _speaker_commit(self, msg):
        self._spk_save_src = 0
        st = self.spk_page.set_status
        try:
            self._spk_cfg = pth_speaker.save_config(self._spk_cfg)
            self._spk_rev += 1                   # egy épp futó olvasás még a mentés előttit is hozhatja
        except OSError as e:
            st(f"Mentési hiba: {e}")
            return False
        en = bool((self.m.SETTINGS.get("speaker") or {}).get("enabled"))
        if en and not self._test():
            st(f"{msg}, újraindítás…")

            def done(rc, _o, err):
                st(f"{msg}, mentve" if rc == 0 else
                   f"{msg}, mentve; újraindítás: {_last_line(err, 'nem fut')}")
                self._speaker_live()
            self.m.run_async(["systemctl", "--user", "restart", SPEAKER_UNIT], done, 10)
        else:
            st(f"{msg}, mentve")
            self._speaker_live()
        return False

    def _speaker_set(self, enable):
        self.m.SETTINGS.setdefault("speaker", {})["enabled"] = bool(enable)
        pth_settings.save(self.m.SETTINGS)
        st = self.spk_page.set_status
        if self._test():
            st("Bemondások bekapcsolva (teszt)" if enable else "Bemondások kikapcsolva (teszt)")
            self._speaker_live()
            return
        self.spk_page.set_busy(True, "Bekapcsolás…" if enable else "Kikapcsolás…")
        cmd = ["systemctl", "--user", "enable" if enable else "disable", "--now", SPEAKER_UNIT]

        def done(rc, _o, err):
            self.spk_page.set_busy(False)
            if rc == 0:
                st("Bemondások bekapcsolva" if enable else "Bemondások kikapcsolva")
            else:
                st("Mentve (szolgáltatás: " + _last_line(err, "nem fut") + ")")
            self._speaker_live()
            self._restore_streams()
            # aktív tűzfal (ufw / firewalld) mellett a port csak a helyi hálózatról legyen nyitva
            fw = (("speaker-fw", "on", int(self._spk_cfg.get("port", 8124))) if enable
                  else ("speaker-fw", "off"))
            self.m.run_async(self.m.root_cmd(*fw), timeout=60)
        self.m.run_async(cmd, done, 10)

    def _speaker_show_text(self, on):
        """Azonnal hat, a hangszóró újraindítása nélkül: a kártyát a Kezdőlap teszi ki."""
        self.m.SETTINGS.setdefault("speaker", {})["show_text"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        if getattr(self.app, "announce", None) is not None:
            self.app.announce.apply_setting()
        self.spk_page.set_status("A bemondás szövege megjelenik" if on else "A bemondásnak csak a hangja szól")

    def _speaker_duck_mode(self, mode):
        if self._spk_cfg.get("duck_mode") == mode:
            return
        self._spk_cfg["duck_mode"] = mode
        self._speaker_controls()
        self._speaker_schedule_save("Bemondás alatt a zene " +
                                    ("szünetel" if mode == "pause" else "lehalkul"),
                                    immediate=True)

    def _speaker_duck_level(self, v):
        self._spk_cfg["duck_level"] = pth_speaker.normalize_duck_level(v)
        self._speaker_schedule_save(f"Lehalkítás szintje: {self._spk_cfg['duck_level']}%")

    def _speaker_volume(self, v):
        self._spk_cfg["volume"] = max(10, min(100, int(v)))
        self._speaker_schedule_save(f"Bemondás hangereje: {self._spk_cfg['volume']}%")

    def _speaker_token_clear(self):
        self._spk_cfg["token"] = ""
        self._speaker_controls()
        self._speaker_schedule_save("Token törölve, token nélkül fogad", immediate=True)

    def _speaker_test(self):
        if self._spk_testing:
            return
        self._spk_testing = True
        self.spk_test_btn.set_sensitive(False)
        self.spk_page.set_busy(True, "Próbahang lehalkítással…")
        try:
            self._spk_cfg = pth_speaker.save_config(self._spk_cfg)
        except OSError:
            pass
        script = svc.SPEAKER_SCRIPT if os.path.isfile(svc.SPEAKER_SCRIPT) else os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "speaker.py")

        def done(rc, out, err):
            self._spk_testing = False
            self.spk_test_btn.set_sensitive(True)
            self.spk_page.set_busy(False, _last_line(out, "Próbahang lejátszva") if rc == 0
                                   else "Próbahang hiba: " + _last_line(err or out, "nem sikerült"))
            self._speaker_live()
            self._restore_streams()
        self.m.run_async(["python3", script, "--test"], done, 20)

    def _restore_streams(self):
        """Ha a bemondás vagy a próbahang félbeszakadt, a többi hang akkor se maradjon halk."""
        monitor = getattr(self.app, "audio_monitor", None)
        if monitor is not None:
            monitor.restore_streams()

    # ------------------------------------------------------------------ token
    def _build_token(self):
        page = ds.Page("Token")
        self.tok_page = page
        plate = page.section()
        self.tok_entry = ds.entry("Biztonsági token", password=True)
        self.tok_entry.connect("activate", lambda *_: self._token_submit())
        plate.append(ds.entry_cell("Biztonsági token", self.tok_entry,
                                   "A kérésekhez Authorization: Bearer <token> fejléc kell majd"))
        acts = Gtk.Box(spacing=ds.dp(8), margin_top=ds.dp(12))
        acts.append(ds.button("Mégse", self.f.back))
        acts.append(ds.button("Mentés", self._token_submit, kind="primary"))
        page.content.append(acts)
        ds.tap_only_entry(self.tok_entry, on_tap_osk=lambda on: self.m.set_osk_visible(on))
        page.watch_entry(self.tok_entry)
        return page.widget

    def _token_submit(self):
        tok = self.tok_entry.get_text()
        self.f.back()
        if tok:
            self._spk_cfg["token"] = tok.strip()
            self._speaker_controls()
            self._speaker_schedule_save("Token beállítva", immediate=True)

    # ================================================================== SMB
    def _build_smb(self):
        page = ds.Page("Fájlmegosztás")
        self.smb_page = page
        plate = page.section()
        self.smb_switch = ds.SwitchRow("Fájlmegosztás (SMB)", "…", on_toggle=self._smb_toggle)
        plate.append(self.smb_switch.widget)
        self.smb_pw_row = ds.nav_row("Jelszó módosítása", f"Legalább {svc.SMB_MIN_PASSWORD} "
                                     "karakter", on_tap=lambda: self._smb_ask(changing=True))
        plate.append(self.smb_pw_row.widget)

        plate = page.section("Kapcsolódás")
        self.smb_addr = ds.Row("Hálózati cím", "…")
        self.smb_ipaddr = ds.Row("IP-címmel", "…")
        for r in (self.smb_addr, self.smb_ipaddr):
            r.sub.add_css_class("ds-mono")
        self.smb_user = ds.Row("Felhasználó", value="…")
        for r in (self.smb_addr, self.smb_ipaddr, self.smb_user):
            plate.append(r.widget)

        plate = page.section("Megosztott mappa")
        plate.append(ds.Row(f"~/{pth_settings.LIBRARY_NAME}",
                            "Almappák: " + ", ".join(pth_settings.LIBRARY_SUBDIRS)).widget)
        page.note("Csak a helyi hálózatról érhető el (privát IP-címek, Windows-hálózat, "
                  "WORKGROUP). Kikapcsoláskor a megosztás megszűnik, a fájlok megmaradnak.")
        return page.widget

    def refresh_smb(self):
        if self._smb_busy:
            return
        m = self.m

        def work():
            rc, out, _err = m.run(m.root_cmd("smb", "status"), 10)
            on = (out.strip() == "enabled") if rc == 0 else bool(
                (m.SETTINGS.get("smb") or {}).get("enabled"))
            return on, svc.current_ip(use_cache=False)
        self._bg(work, self._smb_apply)

    def _smb_apply(self, on, ip=Ellipsis):
        if not self._smb_busy:
            self._smb_show(on, ip)

    def _smb_show(self, on, ip=Ellipsis):
        self._smb_on = on
        self._learn(smb=on)
        user, ip, host, _t = svc.conn_target(ip)
        share = pth_settings.LIBRARY_NAME
        self.smb_addr.set_subtitle(f"\\\\{host}\\{share}")
        self.smb_ipaddr.widget.set_visible(bool(ip))
        if ip:
            self.smb_ipaddr.set_subtitle(f"\\\\{ip}\\{share}")
        self.smb_user.set_value(user)
        self.smb_switch.set_active(on)
        self.smb_switch.set_subtitle("Fut, bekapcsolva" if on else
                                     "Bekapcsoláskor jelszót kell megadnod")
        self.smb_pw_row.widget.set_visible(bool(on))
        self.smb_switch.widget.set_sensitive(True)

    def _smb_toggle(self, on):
        # a kapcsoló csak a sikeres művelet után marad az új állásban
        self.smb_switch.set_active(bool(self._smb_on))
        if self._smb_busy:
            return
        if on:
            self._smb_ask(changing=False)
        else:
            self._smb_disable()

    def _build_smb_password(self):
        page = ds.Page("SMB-jelszó")
        self.smb_pw_page = page
        plate = page.section()
        self.smb_entry = ds.tap_only_entry(ds.entry(f"Legalább {svc.SMB_MIN_PASSWORD} karakter", password=True),
                                           on_tap_osk=self.m.set_osk_visible)
        self.smb_entry.connect("activate", lambda *_: self._smb_submit())
        self.smb_entry.connect("changed", lambda *_: self._smb_count())
        self.smb_cell = ds.entry_cell("Jelszó a megosztáshoz", self.smb_entry, "…")
        plate.append(self.smb_cell)
        acts = Gtk.Box(spacing=ds.dp(8), margin_top=ds.dp(12))
        acts.append(ds.button("Mégse", self.f.back))
        self.smb_ok = ds.button("Bekapcsolás", self._smb_submit, kind="primary")
        acts.append(self.smb_ok)
        page.content.append(acts)
        page.watch_entry(self.smb_entry)
        return page.widget

    def _smb_count(self):
        n = len(self.smb_entry.get_text())
        need = svc.SMB_MIN_PASSWORD
        self.smb_pw_page.set_status("" if n == 0 else f"{n} karakter" if n >= need
                                    else f"{n} / {need} karakter")

    def _smb_ask(self, changing):
        self._smb_changing = changing
        user, _ip, host, _t = svc.conn_target()
        self.smb_pw_page.set_title("Új SMB-jelszó" if changing else "SMB bekapcsolása")
        sub = self.smb_cell.get_first_child().get_last_child()
        sub.set_label(f"Felhasználó: {user}, cím: \\\\{host}\\{pth_settings.LIBRARY_NAME}")
        sub.set_visible(True)
        ds.set_button_text(self.smb_ok, "Mentés" if changing else "Bekapcsolás")
        self.smb_entry.set_text("")
        self.smb_pw_page.set_status("")
        if self.nav.current() != "smb":
            self.f.open("szolgaltatasok/smb")
        self.f.push("smb_jelszo")
        ds.arm_entry(self.smb_entry, self.m.set_osk_visible)

    def _smb_submit(self):
        pw = self.smb_entry.get_text()
        if not pw:
            return
        if len(pw) < svc.SMB_MIN_PASSWORD:
            # a régi oldalon is itt állt meg; a mező marad, ne kelljen újra kezdeni
            self.smb_pw_page.set_status(
                f"Legalább {svc.SMB_MIN_PASSWORD} karakter kell (most {len(pw)})")
            return
        self.f.back()
        self._smb_enable(pw)

    def _smb_enable(self, pw):
        user, _ip, host, _t = svc.conn_target()
        share = pth_settings.LIBRARY_NAME
        if len(pw) < svc.SMB_MIN_PASSWORD:
            return
        self._smb_busy = True
        self.smb_switch.widget.set_sensitive(False)
        self.smb_page.set_busy(True, "SMB bekapcsolása…")
        cmd = self.m.root_cmd("smb", "enable", user)

        def work():
            try:
                r = subprocess.run(cmd, input=pw + "\n", capture_output=True, text=True,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                                   timeout=30, env=dict(os.environ, LC_ALL="C", LANG="C"))
                return r.returncode, r.stdout, r.stderr
            except Exception as e:  # noqa: BLE001
                return 1, "", str(e)

        def done(rc, _out, err):
            self._smb_busy = False
            self.smb_page.set_busy(False)
            if rc == 0:
                self.m.SETTINGS.setdefault("smb", {})["enabled"] = True
                pth_settings.save(self.m.SETTINGS)
                self._smb_show(True)
                self.smb_page.set_status(f"Bekapcsolva: \\\\{host}\\{share}")
            else:
                msg = _last_line(err, "ismeretlen hiba")
                if "password" in msg or "sudo" in msg:
                    msg = "nincs jogosultság, futtasd a config.sh-t"
                self.smb_switch.widget.set_sensitive(True)
                self.refresh_smb()
                self.smb_page.set_status(f"SMB hiba: {msg}")
        self._bg(work, done)

    def _smb_disable(self):
        self._smb_busy = True
        self.smb_switch.widget.set_sensitive(False)
        self.smb_page.set_busy(True, "SMB kikapcsolása…")

        def done(rc, _out, err):
            self._smb_busy = False
            self.smb_page.set_busy(False)
            if rc == 0:
                self.m.SETTINGS.setdefault("smb", {})["enabled"] = False
                pth_settings.save(self.m.SETTINGS)
                self._smb_show(False)
                self.smb_page.set_status("Kikapcsolva, a mappa fájljai megmaradtak")
            else:
                self.smb_switch.widget.set_sensitive(True)
                self.refresh_smb()
                self.smb_page.set_status("SMB hiba: " + _last_line(err, "nem sikerült"))
        self.m.run_async(self.m.root_cmd("smb", "disable"), done, 20)

    # ================================================================== VNC
    def _build_vnc(self):
        page = ds.Page("Távoli képernyő")
        self.vnc_page = page
        plate = page.section()
        self.vnc_switch = ds.SwitchRow("Távoli képernyő (VNC)", "…", on_toggle=self._vnc_set)
        plate.append(self.vnc_switch.widget)
        self.vnc_ssh_row = ds.nav_row("SSH", "A távoli képernyő csak SSH mellett fut",
                                      value="…", on_tap=lambda: self.f.open("szolgaltatasok/ssh",
                                                                            animate=True))
        plate.append(self.vnc_ssh_row.widget)

        plate = page.section("Kapcsolódás a számítógépedről")
        self.vnc_step1 = ds.Row("1. SSH-alagút", "…")
        self.vnc_step2 = ds.Row("2. VNC-nézőben (pl. TigerVNC)", "localhost:5900")
        for r in (self.vnc_step1, self.vnc_step2):
            r.sub.add_css_class("ds-mono")
            plate.append(r.widget)
        page.note("A wayvnc csak a 127.0.0.1:5900 címen figyel, ezért a hálózatról közvetlenül "
                  "nem érhető el, csak titkosított SSH-alagúton. Amíg valaki néz, a kezdőlap "
                  "állapotsorában „VNC aktív” látszik. A panel felületét mutatja, a GNOME "
                  "asztalt nem.")
        return page.widget

    def refresh_vnc(self):
        m = self.m

        def work():
            return (svc.read_ssh_status(m), svc.is_wayvnc_running(), svc.detect_vnc_clients(),
                    svc.current_ip(use_cache=False))
        self._bg(work, self._vnc_apply)

    def vnc_sync_with_ssh(self, ssh_active):
        """SSH ki/be → VNC: SSH nélkül a wayvnc nem fut; SSH bekapcsolásakor a mentett
        beállítás (vnc.enabled) szerint újraindul. A beállítás maga nem változik."""
        if self._test():
            return
        en = bool((self.m.SETTINGS.get("vnc") or {}).get("enabled", True))
        user = pth_settings.login_user()

        def work():
            running = svc.is_wayvnc_running()
            if ssh_active and en:
                if pth_vnc_guard is not None:
                    pth_vnc_guard.ensure_guard_running()
                elif not running:
                    self.m.spawn(["wayvnc", "127.0.0.1", "5900"])
            elif not ssh_active and running:
                svc._run(["pkill", "-u", user, "-x", "wayvnc"] if user else
                         ["pkill", "-x", "wayvnc"], 4)
                if pth_vnc_guard is not None:
                    pth_vnc_guard.wake_guard()
            else:
                return
            GLib.timeout_add(650, lambda: (self.refresh_vnc(), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def _vnc_apply(self, ssh_st, running, clients, ip=Ellipsis):
        self._ssh_state = ssh_st
        ssh_on = ssh_st["active"]
        self.ssh_active = ssh_on
        if running and not ssh_on:
            # máshonnan (pl. parancssorból) kikapcsolt SSH: a VNC sem maradhat
            self.vnc_sync_with_ssh(False)
        en = bool((self.m.SETTINGS.get("vnc") or {}).get("enabled", True))
        eff_run = running or (self._test() and en and ssh_on)
        self.app.update_vnc_indicator(clients)
        self._learn(ssh=ssh_st, vnc=running, viewers=clients)
        if not self._shown("vnc"):
            return
        self.vnc_switch.widget.set_sensitive(ssh_on)
        self.vnc_ssh_row.set_value("Fut" if ssh_on else "Áll")
        if not ssh_on:
            self.vnc_switch.set_active(False)
            self.vnc_switch.set_subtitle("SSH kell hozzá: előbb az SSH-t kapcsold be")
        else:
            self.vnc_switch.set_active(en)
            if eff_run:
                self.vnc_switch.set_subtitle(f"Fut, {clients} néző csatlakozva" if clients
                                             else "Fut, most nincs néző")
            else:
                self.vnc_switch.set_subtitle("Engedélyezve, most áll" if en else "Kikapcsolva")
        user, _ip, _host, target = svc.conn_target(ip)
        self.vnc_step1.set_subtitle(f"ssh -L 5900:localhost:5900 {user}@{target}")

    def _vnc_set(self, enable):
        if not self._ssh_state.get("active", False):
            self.vnc_switch.set_active(False)
            self.vnc_page.set_status("SSH kell hozzá: előbb az SSH-t kapcsold be")
            return
        self.m.SETTINGS.setdefault("vnc", {})["enabled"] = bool(enable)
        pth_settings.save(self.m.SETTINGS)
        st = self.vnc_page.set_status
        if self._test():
            st("Távoli képernyő bekapcsolva (teszt)" if enable else
               "Távoli képernyő kikapcsolva (teszt)")
            self.refresh_vnc()
            return
        user = pth_settings.login_user()
        if enable:
            def work():
                if pth_vnc_guard is not None:
                    pth_vnc_guard.ensure_guard_running()
                elif not svc.is_wayvnc_running():
                    self.m.spawn(["wayvnc", "127.0.0.1", "5900"])
                return ()

            def done(*_):
                st("Távoli képernyő elindítva (127.0.0.1:5900)")
                GLib.timeout_add(650, lambda: (self.refresh_vnc(), False)[1])
            self._bg(work, done)
        else:
            def done(_rc, _o, _e):
                if pth_vnc_guard is not None:
                    pth_vnc_guard.wake_guard()
                st("Távoli képernyő leállítva")
                GLib.timeout_add(450, lambda: (self.refresh_vnc(), False)[1])
            self.m.run_async(["pkill", "-u", user, "-x", "wayvnc"] if user else
                             ["pkill", "-x", "wayvnc"], done, 5)

    # ================================================================== SSH
    def _build_ssh(self):
        page = ds.Page("SSH")
        self.ssh_page = page
        plate = page.section()
        self.ssh_on_btn = ds.button("Bekapcsolás", self._ssh_enable, kind="primary")
        self.ssh_off = ds.ConfirmButton("Kikapcsolás", self._ssh_disable)
        box = Gtk.Box(spacing=ds.dp(8))
        box.append(self.ssh_on_btn)
        box.append(self.ssh_off.widget)
        self.ssh_row = ds.Row("Távoli belépés (SSH)", "…", trailing=box)
        plate.append(self.ssh_row.widget)

        plate = page.section("Kapcsolódás")
        self.ssh_cmd = ds.Row("Parancs", "…")
        self.ssh_cmd2 = ds.Row("Vagy helyi névvel", "…")
        for r in (self.ssh_cmd, self.ssh_cmd2):
            r.sub.add_css_class("ds-mono")
            plate.append(r.widget)
        self.fp_plate = page.section("A gép ujjlenyomatai (első csatlakozáskor)")
        self.fp_plate.append(ds.Row("Beolvasás…").widget)

        plate = page.section("Belépés jelszóval")
        self.ssh_pw = ds.SwitchRow("Belépés jelszóval", "…", on_toggle=self._ssh_password)
        plate.append(self.ssh_pw.widget)

        plate = page.section("Új kulcs")
        self.ssh_imp, self.ssh_imp_btn = ds.action_row(
            "Kulcs a Könyvtárból", "…", "Beolvasás", self._ssh_import)
        plate.append(self.ssh_imp.widget)
        self.ssh_pair, self.ssh_pair_btn = ds.action_row(
            "Párosítás", f"{PAIR_MINUTES} percig a gépedről küldheted a kulcsot",
            "Indítás", self._ssh_pair_toggle, kind="primary")
        plate.append(self.ssh_pair.widget)
        # párosítás közben: főzőlap-időzítő (1 szegmens = 1 perc) és a parancsok
        self.pair_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                                 spacing=ds.dp(10))
        top = Gtk.Box(spacing=ds.dp(12))
        self.pair_left_t = ds.label("Párosítás nyitva", ("ds-row-title",), hexpand=True)
        top.append(self.pair_left_t)
        self.pair_left = ds.label("10:00", ("ds-value-big",), xalign=1.0, ellipsize=False)
        top.append(self.pair_left)
        self.pair_cell.append(top)
        self.pair_meter = ds.Progress(PAIR_MINUTES)
        self.pair_cell.append(self.pair_meter.widget)
        self.pair_note = ds.label("", ("ds-row-sub",), wrap=True)
        self.pair_cell.append(self.pair_note)
        self.pair_linux = ds.label("", ("ds-row-sub", "ds-mono"), wrap=True, selectable=True)
        self.pair_win = ds.label("", ("ds-row-sub", "ds-mono"), wrap=True, selectable=True)
        self.pair_cell.append(ds.label("Linuxról vagy macOS-ről:", ("ds-row-title",)))
        self.pair_cell.append(self.pair_linux)
        self.pair_cell.append(ds.label("Windows PowerShellből:", ("ds-row-title",)))
        self.pair_cell.append(self.pair_win)
        self.pair_cell.set_visible(False)
        plate.append(self.pair_cell)

        self.keys_plate = page.section("Engedélyezett kulcsok")
        self.keys_note = page.note("…")
        page.note("Kikapcsoláskor távolról senki sem léphet be, és a távoli képernyő (VNC) "
                  "is leáll. Beállításfájl: /etc/ssh/sshd_config.d/10-pi5-touch-home.conf")
        return page.widget

    def refresh_ssh(self, keep_fps=False):
        m = self.m
        fps_needed = not (keep_fps and self._ssh_fps_loaded)

        def work():
            return (svc.read_ssh_status(m), svc.parse_authorized_keys(),
                    svc.list_pending_pub_files(),
                    svc.read_host_fingerprints() if fps_needed else None,
                    svc.current_ip(use_cache=False))
        self._bg(work, self._ssh_apply)

    def _ssh_apply(self, st, keys, pending, fps, ip=Ellipsis):
        self._ssh_state = st
        self.ssh_active = st["active"]
        self._ssh_keys_count = len(keys)
        user, ip, host, target = svc.conn_target(ip)
        self._ssh_conn = (user, target)
        self._learn(ssh=st, keys=len(keys))
        if not self._shown("ssh"):
            return
        active, pw_auth = st["active"], st["password_auth"]
        pairing = active and st["pairing_until"] > int(time.time())
        busy = self._ssh_busy

        self.ssh_row.set_subtitle("Fut, :22" if active else "Kikapcsolva")
        self.ssh_on_btn.set_visible(not active)
        self.ssh_off.widget.set_visible(active)
        self.ssh_on_btn.set_sensitive(not busy)
        self.ssh_off.widget.set_sensitive(not busy)

        self.ssh_cmd.set_subtitle(f"ssh {user}@{target}")
        self.ssh_cmd2.widget.set_visible(bool(ip and host))
        if ip and host:
            self.ssh_cmd2.set_subtitle(f"ssh {user}@{host}.local")

        if fps is not None:
            self._ssh_fps_loaded = True
            self.m.clear(self.fp_plate)
            for algo, fp, bits in fps:
                r = ds.Row(f"{algo}, {bits} bit", fp)
                r.sub.add_css_class("ds-mono")
                self.fp_plate.append(r.widget)
            if not fps:
                self.fp_plate.append(ds.Row("Nem olvashatók",
                                            "/etc/ssh/ssh_host_*_key.pub").widget)

        self.ssh_pw.set_active(pw_auth)
        if pairing and not st["pairing_restore"]:
            sub = "Most ideiglenesen engedélyezve a párosítás miatt"
        elif pw_auth:
            sub = "Bekapcsolva: kulccsal és jelszóval is"
        else:
            sub = "Kikapcsolva: csak SSH-kulccsal"
        if pw_auth and not keys:
            sub += ". Kikapcsolni csak legalább egy kulccsal lehet"
        self.ssh_pw.set_subtitle(sub)
        # kikapcsolni csak akkor lehet, ha van legalább egy kulcs (különben kizárnánk magunkat)
        self.ssh_pw.widget.set_sensitive(not busy and (not pw_auth or len(keys) >= 1))

        n = len(pending)
        self.ssh_imp.set_subtitle(
            f"Másold a .pub fájlt a ~/{pth_settings.LIBRARY_NAME}/SSH mappába; "
            + (f"most {n} vár beolvasásra" if n else "most nincs új fájl"))
        self.ssh_imp_btn.set_sensitive(not busy)
        self.ssh_pair_btn.set_sensitive(active and not busy)
        if pairing:
            ds.set_button_text(self.ssh_pair_btn, "Lezárás most")
            self.ssh_pair_btn.remove_css_class("is-primary")
            self.ssh_pair_btn.add_css_class("is-danger")
            self.pair_cell.set_visible(True)
            self._pair_text(user, target)
            if not self._pair_src:
                self._pair_src = GLib.timeout_add_seconds(1, self._pair_tick)
        else:
            ds.set_button_text(self.ssh_pair_btn, "Indítás")
            self.ssh_pair_btn.remove_css_class("is-danger")
            self.ssh_pair_btn.add_css_class("is-primary")
            self.pair_cell.set_visible(False)
        self._ssh_render_keys(keys, pw_auth)

    def _pair_text(self, user=None, target=None):
        if not user or not target:
            user, target = self._ssh_conn
            if not user or not target:
                user, _ip, _host, target = svc.conn_target()
        left = max(0, self._ssh_state.get("pairing_until", 0) - int(time.time()))
        mm, ss = divmod(left, 60)
        self.pair_left.set_label(f"{mm:02d}:{ss:02d}")
        self.pair_meter.set_fraction(left / (PAIR_MINUTES * 60))
        self.pair_note.set_label(
            "Lejáratkor a jelszavas belépés magától visszazár"
            if not self._ssh_state.get("pairing_restore", True)
            else f"{PAIR_MINUTES} perc után magától lezár")
        self.pair_linux.set_label(f"ssh-copy-id {user}@{target}")
        self.pair_win.set_label(
            f"type $env:USERPROFILE\\.ssh\\id_ed25519.pub | ssh {user}@{target} "
            "\"mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && "
            "chmod 600 ~/.ssh/authorized_keys\"")

    def _pair_tick(self):
        if not self._shown("ssh"):
            self._pair_src = 0
            return False
        until = self._ssh_state.get("pairing_until", 0)
        if not until:
            self._pair_src = 0
            return False
        if until - int(time.time()) <= 0:
            self._pair_src = 0
            self._ssh_pair_stop(auto=True)
            return False
        self._pair_text()
        return True

    def _ssh_render_keys(self, keys, pw_auth):
        locked_last = len(keys) <= 1 and not pw_auth
        if not keys:
            self.keys_note.set_label("Még nincs mentett SSH-kulcs (~/.ssh/authorized_keys).")
        elif locked_last:
            self.keys_note.set_label("Az utolsó kulcs jelszavas belépés nélkül nem törölhető.")
        else:
            self.keys_note.set_label(f"{len(keys)} kulcs (~/.ssh/authorized_keys). "
                                     "Törléshez koppints kétszer.")
        sig = (tuple((k["id"], k["comment"], k["type_label"], k["age_text"]) for k in keys),
               locked_last, self._ssh_busy)
        if sig == self._ssh_keys_sig:
            return
        self._ssh_keys_sig = sig
        self.m.clear(self.keys_plate)
        self.keys_plate.set_visible(bool(keys))
        for k in keys:
            cb = ds.ConfirmButton("Törlés", lambda item=k: self._ssh_delete(item))
            cb.widget.set_sensitive(not locked_last and not self._ssh_busy)
            self.keys_plate.append(ds.Row(k["comment"], f"{k['type_label']}, bent van: "
                                          f"{k['age_text']}", trailing=cb.widget).widget)

    def _ssh_delete(self, item):
        pw_auth = self._ssh_state.get("password_auth", True)

        def work():
            return svc.delete_authorized_key(item["blob"], pw_auth)[1]

        def done(msg):
            self.ssh_page.set_status(msg)
            self.refresh_ssh(keep_fps=True)
        self._bg(work, done)

    def _ssh_import(self):
        self.ssh_page.set_status(f"Kulcsok beolvasása: ~/{pth_settings.LIBRARY_NAME}/SSH…")
        self._bg(svc.import_pub_keys_from_dir, self._ssh_import_done)

    def _ssh_import_done(self, res):
        if res["files_found"] == 0:
            self.ssh_page.set_status(f"Nincs új .pub fájl a ~/{pth_settings.LIBRARY_NAME}/SSH "
                                     "mappában")
        else:
            parts = []
            if res["added"]:
                parts.append(f"{res['added']} új kulcs")
            if res["duplicates"]:
                parts.append(f"{res['duplicates']} már megvolt")
            if res["moved"]:
                parts.append(f"{res['moved']} fájl a beolvasva mappába került")
            if res["invalid_files"]:
                parts.append("hibás: " + ", ".join(res["invalid_files"][:3]))
            self.ssh_page.set_status(", ".join(parts) or "Nem történt változás")
        self.refresh_ssh(keep_fps=True)

    def _ssh_root(self, args, busy_msg, ok_msg, err_prefix, after=None):
        self._ssh_busy = True
        self.ssh_page.set_busy(True, busy_msg)

        def done(rc, _o, err):
            self._ssh_busy = False
            self.ssh_page.set_busy(False, ok_msg if rc == 0 else
                                   f"{err_prefix}: " + _last_line(err, "nem sikerült"))
            if rc == 0 and after is not None:
                after()
            self.refresh_ssh(keep_fps=True)
        self.m.run_async(self.m.root_cmd(*args), done, 15)

    def _ssh_enable(self):
        if self._ssh_busy or self._ssh_state.get("active"):
            return
        # a mentett VNC-beállítás szerint a távoli képernyő is újraindul
        self._ssh_root(("ssh", "enable"), "SSH bekapcsolása…", "SSH bekapcsolva", "SSH hiba",
                       lambda: self.vnc_sync_with_ssh(True))

    def _ssh_disable(self):
        if self._ssh_busy or not self._ssh_state.get("active"):
            return
        # a VNC is leáll, mert SSH kell hozzá (a VNC-beállítás megmarad)
        self._ssh_root(("ssh", "disable"), "SSH és VNC leállítása…",
                       "SSH kikapcsolva, a távoli képernyő is leállt", "SSH hiba",
                       lambda: self.vnc_sync_with_ssh(False))

    def _ssh_password(self, enable):
        cur = bool(self._ssh_state.get("password_auth", True))
        self.ssh_pw.set_active(cur)          # csak siker után vált át
        if self._ssh_busy or enable == cur:
            return
        if self._ssh_keys_count is None:
            def work():
                return len(svc.parse_authorized_keys())

            def retry(n):
                if self._ssh_keys_count is None:
                    self._ssh_keys_count = n
                self._ssh_password(enable)
            self._bg(work, retry)
            return
        if not enable and self._ssh_keys_count < 1:
            self.ssh_page.set_status("Kikapcsoláshoz legalább egy érvényes SSH-kulcs kell")
            return
        user = pth_settings.login_user()
        self._ssh_root(("ssh", "password", "on" if enable else "off", user),
                       "Jelszavas belépés beállítása…",
                       "Belépés jelszóval bekapcsolva" if enable else
                       "Belépés jelszóval kikapcsolva, csak kulccsal", "SSH hiba")

    def _ssh_pair_toggle(self):
        if self._ssh_busy:
            return
        if self._ssh_state.get("pairing_until", 0) > int(time.time()):
            self._ssh_pair_stop(auto=False)
            return
        user = pth_settings.login_user()
        self._ssh_root(("ssh", "pair-start", user), f"Párosítás indítása ({PAIR_MINUTES} perc)…",
                       "Párosítás nyitva: futtasd a parancsot a gépedről", "Párosítás hiba")

    def _ssh_pair_stop(self, auto=False):
        if self._ssh_busy:
            return
        self._ssh_root(("ssh", "pair-stop"), "Párosítás lezárása…",
                       "A párosítás lejárt, visszazárva" if auto else "Párosítás lezárva",
                       "Párosítás lezárás hiba")
