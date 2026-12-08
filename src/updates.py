#!/usr/bin/env python3
"""Pi5 Touch Home – Linux (apt + snap) és Pi5 Touch Home (GitHub) frissítés: Beállítások › Rendszer ›
Frissítés aloldal (v0.3: a dizájnrendszer elemeivel; a panel a háttér-figyelővel együtt induláskor
létrejön, a felülete az aloldal első megnyitásakor épül fel – attach()).

- Naponta egyszer (és induláskor) ellenőrzi a GitHubot (API, token nélkül); soha nem frissít magától.
- Piros pötty = Linux frissítés, ZÖLD pötty = új Pi5 Touch Home kiadás (vagy dev commit).
- Beállítások › Rendszer › Frissítés: jelenlegi és elérhető verzió, kiadási jegyzet, „Frissítés” gomb,
  naprakész állapotban kis „Újratelepítés” gomb (ugyanaz a commit / címke, megerősítéssel),
  valamint „Fejlesztői mód (dev ág)” kapcsoló figyelmeztetéssel.
- A frissítés a pi5-touch-home-root app-update segéden át fut (mentés + config.sh + rollback).
  A végén a launcher újraindul; ha újraindítás (reboot) szükséges, rákérdez.
"""
import getpass
import json
import os
import selectors
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import app_update  # noqa: E402
import ds  # noqa: E402
import settings as pth_settings  # noqa: E402

UPDATES_FILE = os.environ.get("PTH_UPDATES_FILE", "/var/lib/pi5-touch-home/updates.json")
CHECK_INTERVAL_SEC = 24 * 3600
# Őr a felület workerében: ennyi idő után a felület nem vár tovább (a frissítés saját
# munkamenetben, a háttérben fut tovább; a root oldali zár miatt kétszer nem indulhat)
APP_UPDATE_LIMIT_SEC = 60 * 60
LINUX_UPDATE_LIMIT_SEC = 4 * 3600


def parse_progress(ln):
    """„PROGRESS 40 Szöveg” → (0.4, "Szöveg"); más sorra None."""
    if not ln.startswith("PROGRESS "):
        return None
    parts = ln.split(" ", 2)
    try:
        pct = max(0, min(100, int(parts[1]))) / 100.0
    except (ValueError, IndexError):
        pct = 0.5
    return pct, (parts[2] if len(parts) > 2 else "Frissítés…")


def stream_root_cmd(cmd, on_line, limit_sec):
    """Elindítja a parancsot saját munkamenetben (a launcher kilépése / jelei nem érik el),
    és soronként átadja a kimenetét. Visszaad: a kilépési kód, vagy None, ha limit_sec alatt
    nem végzett (őr) – ekkor a felület nem vár tovább, a folyamat a háttérben fut tovább."""
    p = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
        env=dict(os.environ, LC_ALL="C", LANG="C"),
        start_new_session=True,
    )
    deadline = time.monotonic() + limit_sec
    fd = p.stdout.fileno()
    buf = b""
    with selectors.DefaultSelector() as sel:
        sel.register(fd, selectors.EVENT_READ)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                p.stdout.close()
                return None
            if not sel.select(timeout=min(left, 5.0)):
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                on_line(raw.decode("utf-8", "replace").strip())
    if buf.strip():
        on_line(buf.decode("utf-8", "replace").strip())
    p.stdout.close()
    try:
        return p.wait(timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return None


def make_dot(css_class, px):
    """Kis kör alakú frissítés-pötty (piros = Linux, zöld = pi5-touch-home)."""
    d = Gtk.Box(
        css_classes=["upd-dot", css_class],
        width_request=px(14), height_request=px(14),
        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
    )
    d.set_visible(False)
    return d


def read_updates_state():
    """Beolvassa az utolsó Linux frissítés-ellenőrzés eredményét."""
    demo = os.environ.get("PTH_DEMO_UPDATES")
    if demo is not None:
        try:
            n = max(0, int(demo))
            apt_n = max(0, n - (1 if n > 1 else 0))
            snap_n = n - apt_n
            return {
                "apt": apt_n,
                "snap": snap_n,
                "total": n,
                "checked": "2026-12-03 11:30",
                "epoch": int(time.time()),
            }
        except ValueError:
            pass
    try:
        with open(UPDATES_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return None


class UpdatesPanel:
    """Beállítások › Rendszer › Frissítés: háttér-figyelő (induláskor, naponta) és az aloldal."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.page = None          # ds.Page – attach() után
        self.say = None           # állapotüzenet a lap fejlécébe
        self.state = read_updates_state()
        self.app_state = app_update.read_cached_state()
        self.checking = False
        self.app_checking = False
        # Generációszám: csatornaváltáskor a még futó, régi csatornás ellenőrzés eredménye eldobódik
        self._check_gen = 0
        self.running = False
        self.app_running = False
        self._armed = False
        self._arm_src = 0
        self._app_armed = False
        self._app_arm_src = 0
        self._reinst_armed = False
        self._reinst_arm_src = 0
        self._reboot_prompt = False

        # Háttérben: induláskor és naponta egyszer ellenőrzi (teszt módban nem)
        if not os.environ.get("PTH_TEST"):
            GLib.timeout_add_seconds(8, self._startup_app_check)
            GLib.timeout_add_seconds(20, self._daily_check_if_stale)
            GLib.timeout_add_seconds(3600, self._poll_file)

    def _say(self, msg):
        if self.say is not None:
            self.say(msg)

    def _shown(self):
        fr = getattr(self.app, "settings_frame", None)
        return (self.page is not None and fr is not None
                and self.app.stack.get_visible_child_name() == "settings"
                and fr.current == "rendszer"
                and fr.cats["rendszer"]["nav"].current() == "frissites")

    def _is_dev_channel(self):
        demo_dev = os.environ.get("PTH_DEMO_APP_DEV")
        if demo_dev is not None:
            return demo_dev == "1"
        st = getattr(self.m, "SETTINGS", None) or {}
        return bool((st.get("updates") or {}).get("dev_channel"))

    def _channel(self):
        return "dev" if self._is_dev_channel() else "stable"

    def _state_for_channel(self, st):
        """Csak az aktuális csatornára vonatkozó állapot érvényes (a másikét nem mutatjuk)."""
        if st and (st.get("channel") or self._channel()) != self._channel():
            return None
        return st

    # ------------------------------------------------------------------ felület
    def attach(self, page):
        """A felület felépítése egy ds.Page-be (Rendszer › Frissítés aloldal)."""
        self.page = page
        self.say = page.set_status

        # --- Pi5 Touch Home (GitHub) ---
        plate = page.section("Pi5 Touch Home")
        self.dot_app = Gtk.Box(css_classes=["ds-dot", "ds-dot-app"], valign=Gtk.Align.CENTER)
        self.pth_row = ds.Row("Pi5 Touch Home", "…", value="…", leading=self.dot_app)
        plate.append(self.pth_row.widget)
        self.pth_notes_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                      css_classes=["ds-cell"], spacing=ds.dp(6))
        self.pth_notes_cell.append(ds.label("Kiadási jegyzet", ("ds-row-title",)))
        self.pth_notes = ds.text("", ("ds-row-sub",))
        self.pth_notes_cell.append(self.pth_notes)
        self.pth_notes_cell.set_visible(False)
        plate.append(self.pth_notes_cell)
        self.app_prog_cell, self.app_prog, self.app_prog_lbl = self._progress_cell()
        plate.append(self.app_prog_cell)
        acts = Gtk.Box(spacing=ds.dp(8), css_classes=["ds-cell"])
        self.btn_app_check = ds.button("Ellenőrzés most", self.check_all_now)
        self.btn_app_run = ds.button("Frissítés", self._app_run_clicked, kind="primary")
        acts.append(self.btn_app_check)
        acts.append(self.btn_app_run)
        plate.append(acts)
        # Újratelepítés (csak naprakész állapotban): ugyanaz a változat ugyanazon az úton
        # (pi5-touch-home-root app-update, azonos commit / címke), megerősítéssel.
        self.reinst_row, self.btn_app_reinst = ds.action_row(
            "Újratelepítés", "Ugyanez a változat újra, pl. sérült telepítésnél",
            "Újratelepítés", self._app_reinstall_clicked)
        self.reinst_row.widget.set_visible(False)
        plate.append(self.reinst_row.widget)
        # Újraindítás rákérdezés (csak ha a frissítés igényli)
        self.reboot_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                                   spacing=ds.dp(10))
        self.reboot_cell.append(ds.text("A frissítés rendszercsomagokat is érintett, "
                                        "újraindítás javasolt.", ("ds-row-sub",)))
        rb = Gtk.Box(spacing=ds.dp(8))
        self.btn_rb_now = ds.button("Újraindítás most", self._do_reboot_after_app, kind="danger")
        rb.append(self.btn_rb_now)
        rb.append(ds.button("Később", self._dismiss_reboot))
        self.reboot_cell.append(rb)
        self.reboot_cell.set_visible(False)
        plate.append(self.reboot_cell)

        plate = page.section("Csatorna")
        self.dev_row = ds.SwitchRow("Fejlesztői csatorna (dev ág)",
                                    "Teszteletlen, instabil lehet: a dev ág legutolsó "
                                    "commitjára frissít", on_toggle=self._set_dev_channel)
        plate.append(self.dev_row.widget)

        # --- Linux (apt + snap) ---
        plate = page.section("Linux (apt és snap)")
        self.dot_linux = Gtk.Box(css_classes=["ds-dot", "ds-dot-linux"], valign=Gtk.Align.CENTER)
        self.linux_row = ds.Row("Linux", "…", value="…", leading=self.dot_linux)
        plate.append(self.linux_row.widget)
        self.lx_prog_cell, self.progress, self.progress_lbl = self._progress_cell()
        plate.append(self.lx_prog_cell)
        acts = Gtk.Box(spacing=ds.dp(8), css_classes=["ds-cell"])
        self.btn_check = ds.button("Ellenőrzés most", self.check_now)
        self.btn_run = ds.button("Frissítés és újraindítás", self._run_clicked, kind="danger")
        acts.append(self.btn_check)
        acts.append(self.btn_run)
        plate.append(acts)
        self.timer_warn = page.note("Fut az időzítő: az újraindítás addig le van tiltva.")
        self.timer_warn.set_visible(False)
        page.note("Magától sosem frissít: naponta egyszer (és induláskor) csak ellenőriz, a "
                  "pötty jelzi, ha van új. A frissítés közben ne kapcsold ki a gépet.")
        self.refresh()

    def _progress_cell(self):
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(6))
        bar = ds.Progress(20)
        lbl = ds.label("", ("ds-row-sub",))
        cell.append(bar.widget)
        cell.append(lbl)
        cell.set_visible(False)
        return cell, bar, lbl

    def summary_text(self):
        """Rövid felirat a kategóriasáv Rendszer sorához."""
        parts = []
        if self.has_app_update():
            st = self.app_state or {}
            if st.get("channel") == "dev" and st.get("latest_commit"):
                parts.append(f"Új dev: {st['latest_commit']}")
            elif st.get("latest_version"):
                parts.append(f"Új Pi5 Touch Home: {st['latest_version']}")
            else:
                parts.append("Új Pi5 Touch Home elérhető")
        tot = self.pending_count()
        if tot > 0:
            parts.append(f"Linux: {tot} csomag")
        if parts:
            return ", ".join(parts)
        return "Naprakész"

    def pending_count(self):
        st = self.state
        return int(st.get("total") or 0) if st else 0

    def has_linux_update(self):
        return self.pending_count() > 0

    def has_app_update(self):
        """Új pi5-touch-home verzió vagy dev commit elérhető-e."""
        if os.environ.get("PTH_DEMO_APP_UPDATE") == "1":
            return True
        return bool((self._state_for_channel(self.app_state) or {}).get("available"))

    def _poll_file(self):
        self.state = read_updates_state()
        self.app_state = app_update.read_cached_state()
        ep = int((self.app_state or {}).get("epoch") or 0)
        if time.time() - ep >= CHECK_INTERVAL_SEC:
            self.check_app_now(silent=True)
        self._update_badges()
        if self._shown():
            self.refresh()
        return True

    def _startup_app_check(self):
        self.check_app_now(silent=True)
        return False

    def _daily_check_if_stale(self):
        self.state = read_updates_state()
        self._update_badges()
        ep = int((self.state or {}).get("epoch") or 0)
        if time.time() - ep >= CHECK_INTERVAL_SEC:
            self.check_now(silent=True)
        return False

    def _update_badges(self):
        has_lx = self.has_linux_update()
        has_app = self.has_app_update()
        if self.page is not None:
            self.dot_linux.set_visible(has_lx)
            self.dot_app.set_visible(has_app)
        if hasattr(self.app, "st_dot_linux"):
            self.app.st_dot_linux.set_visible(has_lx)
        if hasattr(self.app, "st_dot_app"):
            self.app.st_dot_app.set_visible(has_app)
        fr = getattr(self.app, "settings_frame", None)
        stack = getattr(self.app, "stack", None)
        if fr is not None and stack is not None and stack.get_visible_child_name() == "settings":
            fr.refresh_rail()

    def _set_dev_channel(self, active):
        active = bool(active)
        if self.app_running or self.running or active == self._is_dev_channel():
            if self.page is not None:
                self.dev_row.set_active(self._is_dev_channel())
            return
        st = getattr(self.m, "SETTINGS", None)
        if isinstance(st, dict):
            st.setdefault("updates", {})["dev_channel"] = active
            pth_settings.save(st)
        self._app_armed = False
        self._reinst_armed = False
        self._say("Fejlesztői csatorna (dev ág) bekapcsolva, ellenőrzés…" if active
                  else "Stabil kiadásokra állítva, ellenőrzés…")
        if not os.environ.get("PTH_TEST"):
            self.check_app_now(silent=False, force=True)
        else:
            self.refresh()

    def refresh(self):
        if not self.running:
            self.state = read_updates_state()
        if not self.app_running and not self.app_checking:
            cached = app_update.read_cached_state()
            if cached is not None:
                self.app_state = cached
        if self.page is None:
            self._update_badges()
            return

        timer_on = bool(getattr(self.app, "timer_end", None))
        self.timer_warn.set_visible(timer_on)

        # --- Pi5 Touch Home rész ---
        dev_on = self._is_dev_channel()
        self.dev_row.set_active(dev_on)
        self.dev_row.widget.set_sensitive(not self.app_running and not self.running)

        inst = app_update.read_installed_version()
        cur_ver = inst["version"] or "ismeretlen"
        cur_sha = inst["commit"]
        cur_disp = f"{cur_ver} ({cur_sha})" if cur_sha else cur_ver
        row = self.pth_row

        ast = self._state_for_channel(self.app_state)
        app_avail = False
        notes = ""
        if ast is None:
            row.set_value(cur_disp)
            row.set_subtitle("A GitHub-ellenőrzés még nem futott; induláskor és naponta ellenőrzi")
        else:
            chan = ast.get("channel") or ("dev" if dev_on else "stable")
            when = ast.get("checked") or "?"
            err = ast.get("error") or ""
            status = ast.get("status") or ""
            app_avail = bool(ast.get("available"))
            notes = (ast.get("notes") or "").strip()

            if err:
                row.set_value(cur_disp)
                row.set_subtitle(f"{err}, utolsó próba: {when}")
            elif chan == "dev":
                lsha = ast.get("latest_commit") or "?"
                ldate = ast.get("latest_date") or ""
                if app_avail:
                    row.set_value(f"{cur_sha or cur_ver} → {lsha}")
                    row.set_subtitle(f"Új dev commit: {lsha} ({ldate}), ellenőrizve: {when}")
                else:
                    row.set_value(f"naprakész, {cur_sha or lsha}")
                    row.set_subtitle(f"Legutóbbi dev commit: {lsha} ({ldate}), ellenőrizve: {when}")
            else:
                lver = ast.get("latest_version") or ""
                ldate = ast.get("latest_date") or ""
                if status == "no_release":
                    row.set_value(cur_disp)
                    row.set_subtitle(f"Még nincs közzétett stabil kiadás, ellenőrizve: {when}")
                elif app_avail and lver and ast.get("reinstall"):
                    row.set_value(f"{cur_disp} → {lver}")
                    row.set_subtitle("A telepített változat eltér a stabil kiadástól (pl. dev "
                                     f"ágról jött), visszaállítható; ellenőrizve: {when}")
                elif app_avail and lver:
                    row.set_value(f"{cur_ver} → {lver}")
                    row.set_subtitle(f"Új kiadás ({ldate}), ellenőrizve: {when}; csak "
                                     "gombnyomásra frissít")
                else:
                    row.set_value(f"{cur_ver}, naprakész")
                    row.set_subtitle(f"Legutóbbi kiadás: {lver or cur_ver}, ellenőrizve: {when}")
        row.title.set_label("Pi5 Touch Home (dev ág)" if dev_on else "Pi5 Touch Home")
        self.pth_notes.set_label(notes)
        self.pth_notes_cell.set_visible(bool(notes))

        self.btn_app_check.set_sensitive(not self.app_checking and not self.app_running
                                         and not self.running)
        if not self._app_armed and not self.app_running:
            ds.set_button_text(self.btn_app_run, "Frissítés")
        self.btn_app_run.set_sensitive(
            not self.app_running and not self.app_checking and not self.running and app_avail)
        reinst_ref = self._reinstall_ref()
        self.reinst_row.widget.set_visible(bool(reinst_ref) and not self._reboot_prompt)
        if not self._reinst_armed and not self.app_running:
            ds.set_button_text(self.btn_app_reinst, "Újratelepítés")
        self.btn_app_reinst.set_sensitive(
            bool(reinst_ref) and not self.app_running and not self.app_checking and not self.running)
        self.reboot_cell.set_visible(self._reboot_prompt)
        if self._reboot_prompt:
            self.btn_rb_now.set_sensitive(not timer_on)

        # --- Linux rész ---
        st = self.state
        if st is None:
            self.linux_row.set_value("nincs ellenőrizve")
            self.linux_row.set_subtitle("Naponta egyszer magától ellenőrzi")
            tot = 0
        else:
            tot = int(st.get("total") or 0)
            apt_n = int(st.get("apt") or 0)
            snap_n = int(st.get("snap") or 0)
            when = st.get("checked") or "?"
            if tot > 0:
                self.linux_row.set_value(f"{tot} csomag")
                self.linux_row.set_subtitle(f"{apt_n} apt, {snap_n} snap; ellenőrizve: {when}")
            else:
                self.linux_row.set_value("naprakész")
                self.linux_row.set_subtitle(f"Ellenőrizve: {when}")

        self.btn_check.set_sensitive(not self.checking and not self.running and not self.app_running)
        if not self._armed and not self.running:
            ds.set_button_text(self.btn_run, "Frissítés és újraindítás")
        self.btn_run.set_sensitive(
            not self.running and not self.checking and not self.app_running and tot > 0
            and not timer_on)
        self._update_badges()

    def check_all_now(self):
        self.check_app_now(silent=False)

    def check_app_now(self, silent=False, force=False):
        """GitHub ellenőrzés háttérszálon. force: futó ellenőrzés mellett is új indul
        (csatornaváltás) – a régi eredményét a generációszám eldobja."""
        if self.app_running or (self.app_checking and not force):
            return
        self.app_checking = True
        self._check_gen += 1
        gen = self._check_gen
        dev_on = self._is_dev_channel()
        if not silent:
            self._say("Pi5 Touch Home ellenőrzése a GitHubon…")
            if self.page is not None:
                self.btn_app_check.set_sensitive(False)
                self.btn_app_run.set_sensitive(False)

        def worker():
            res = app_update.check_github(dev_channel=dev_on, write_cache=False)
            GLib.idle_add(self._on_app_check_done, res, silent, gen)

        threading.Thread(target=worker, daemon=True).start()

    def _on_app_check_done(self, res, silent, gen=None):
        if gen is not None and gen != self._check_gen:
            return False  # elavult (közben csatornát váltottak): az újabb ellenőrzés eredménye számít
        self.app_checking = False
        if res.get("channel") != self._channel():
            self.refresh()
            return False
        if res.get("status") != "error":
            app_update.write_cached_state(res)
        self.app_state = res
        if not silent:
            if res.get("error"):
                self._say(res["error"])
            elif res.get("available") and res.get("reinstall"):
                self._say(f"Stabil kiadás visszaállítható: {res.get('latest_version')}")
            elif res.get("available"):
                lbl = res.get("latest_commit") if res.get("channel") == "dev" else res.get("latest_version")
                self._say(f"Új Pi5 Touch Home elérhető: {lbl}")
            elif res.get("status") == "no_release":
                self._say("Még nincs közzétett kiadás a GitHubon")
            else:
                self._say("A Pi5 Touch Home naprakész")
        self.refresh()
        return False

    def _arm(self, attr, src_attr, btn, text):
        """Kétkoppintásos élesítés: az első koppintás átírja a gombot, 4 mp múlva visszaáll."""
        setattr(self, attr, True)
        ds.set_button_text(btn, text)

        def disarm():
            setattr(self, src_attr, 0)
            if getattr(self, attr):
                setattr(self, attr, False)
                self.refresh()
            return False
        if getattr(self, src_attr):
            GLib.source_remove(getattr(self, src_attr))
        setattr(self, src_attr, GLib.timeout_add_seconds(4, disarm))

    def _disarm(self, attr, src_attr):
        if getattr(self, src_attr):
            GLib.source_remove(getattr(self, src_attr))
            setattr(self, src_attr, 0)
        setattr(self, attr, False)

    def _app_run_clicked(self):
        if self.app_running or self.app_checking or self.running:
            return
        ast = self._state_for_channel(self.app_state) or {}
        if not ast.get("available") or not ast.get("ref"):
            return
        if not self._app_armed:
            self._arm("_app_armed", "_app_arm_src", self.btn_app_run, "Biztosan? Koppints újra")
            return
        self._disarm("_app_armed", "_app_arm_src")
        self._start_app_upgrade(ast.get("channel") or "stable", ast["ref"])

    def _reinstall_ref(self):
        """Naprakész állapotban az újratelepíthető (channel, ref) pár, különben None.

        Csak pontosan a telepített változat: dev ágon ugyanaz a commit, stabilon ugyanaz
        a kiadási címke (régebbi kiadásra visszalépést nem ajánl fel).
        """
        ast = self.app_state
        if not ast or ast.get("error") or ast.get("available") or ast.get("status") != "up_to_date":
            return None
        chan = ast.get("channel") or ""
        if chan != ("dev" if self._is_dev_channel() else "stable"):
            return None
        ref = str(ast.get("ref") or "")
        inst = app_update.read_installed_version()
        if chan == "dev":
            if inst["commit"] and ref and ref == inst["commit"] == (ast.get("latest_commit") or ""):
                return (chan, ref)
        elif ref and inst["version"] and app_update.same_version(ref, inst["version"]):
            return (chan, ref)
        return None

    def _app_reinstall_clicked(self):
        if self.app_running or self.app_checking or self.running:
            return
        target = self._reinstall_ref()
        if not target:
            return
        if not self._reinst_armed:
            self._arm("_reinst_armed", "_reinst_arm_src", self.btn_app_reinst, "Biztosan?")
            self._say(f"Újratelepítés ({target[1]}): koppints újra a megerősítéshez")
            return
        self._disarm("_reinst_armed", "_reinst_arm_src")
        self._start_app_upgrade(*target)

    def _prog_show(self, which, frac, text):
        if self.page is None:
            return
        cell, bar, lbl = ((self.app_prog_cell, self.app_prog, self.app_prog_lbl) if which == "app"
                          else (self.lx_prog_cell, self.progress, self.progress_lbl))
        cell.set_visible(True)
        if frac is not None:
            bar.set_fraction(frac)
        if text is not None:
            lbl.set_label(text)

    def _start_app_upgrade(self, channel, ref):
        self.app_running = True
        self._reboot_prompt = False
        if self.page is not None:
            for w in (self.btn_app_check, self.btn_app_run, self.btn_app_reinst,
                      self.dev_row.widget):
                w.set_sensitive(False)
        self._prog_show("app", 0.05, "Frissítés indítása…")
        self._say("Pi5 Touch Home frissítése, ne kapcsold ki a gépet…")
        user = getpass.getuser()

        def worker():
            st = {"last_err": "", "reboot": False}

            def on_line(ln):
                prog = parse_progress(ln)
                if prog:
                    GLib.idle_add(self._on_app_progress, *prog)
                elif ln == "REBOOT_REQUIRED=1":
                    st["reboot"] = True
                elif ln:
                    st["last_err"] = ln[-140:]

            try:
                rc = stream_root_cmd(self.m.root_cmd("app-update", channel, ref, user),
                                     on_line, APP_UPDATE_LIMIT_SEC)
            except OSError as e:
                rc, st["last_err"] = 1, str(e)
            GLib.idle_add(self._on_app_upgrade_done, rc, st["reboot"], st["last_err"])

        threading.Thread(target=worker, daemon=True).start()

    def _on_app_progress(self, frac, msg):
        self._prog_show("app", frac, msg)
        self._say(msg)
        return False

    def _on_app_upgrade_done(self, rc, reboot_req, last_err):
        self.app_running = False
        if rc is None:
            # Őr: túl sokáig fut – a frissítés a háttérben (saját munkamenetben) folytatódik
            self._prog_show("app", None, "Túl sokáig tart, a háttérben fut tovább")
            self._say("A frissítés még fut a háttérben (napló: /var/lib/pi5-touch-home/"
                      "app-update.log); később koppints az „Ellenőrzés most” gombra")
            self.refresh()
            return False
        if rc != 0:
            # A root segéd kilépési kódjai: 2 = semmi nem változott, 3 = visszaállítva,
            # 4 = a visszaállítás csak részben sikerült, 75 = már fut egy frissítés
            self._prog_show("app", None, {
                2: "Sikertelen, a telepített változat nem változott",
                3: "Sikertelen, az előző változat visszaállítva",
                4: "Sikertelen, a visszaállítás csak részben sikerült",
                75: "Már fut egy frissítés",
            }.get(rc, "Frissítés sikertelen"))
            self._say(f"Frissítés hiba: {last_err or 'ismeretlen hiba'}")
            self.refresh()
            return False

        self._prog_show("app", 1.0, None)
        if self.app_state:
            self.app_state["available"] = False
            self.app_state["status"] = "up_to_date"
            app_update.write_cached_state(self.app_state)

        if reboot_req:
            self._reboot_prompt = True
            self._prog_show("app", None, "Kész, újraindítás javasolt")
            self._say("Frissítés kész! Rendszercsomag változott, újraindítod most?")
            if hasattr(self.app, "show_toast"):
                self.app.show_toast("Frissítés kész", "rendszer")
            self.refresh()
            return False

        self._prog_show("app", None, "Kész, a felület újraindul…")
        self._say("Frissítés kész, a felület újraindul…")
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Frissítés kész", "rendszer")
        self.refresh()
        if not os.environ.get("PTH_TEST"):
            # A labwc/autostart hurok azonnal elindítja az új launchert
            GLib.timeout_add_seconds(2, lambda: (self.app.quit(), False)[1])
        return False

    def _do_reboot_after_app(self):
        if getattr(self.app, "timer_end", None):
            self._say("Fut az időzítő: előbb állítsd le az újraindítás előtt")
            return
        self.app.do_reboot()

    def _dismiss_reboot(self):
        self._reboot_prompt = False
        self._say("A felület újraindul…")
        self.refresh()
        if not os.environ.get("PTH_TEST"):
            GLib.timeout_add_seconds(2, lambda: (self.app.quit(), False)[1])

    # --- Linux (apt + snap) frissítés ---
    def check_now(self, silent=False):
        if self.checking or self.running:
            return
        self.checking = True
        if not silent:
            self._say("Linux-frissítések ellenőrzése (apt és snap)…")
            if self.page is not None:
                self.btn_check.set_sensitive(False)
                self.btn_run.set_sensitive(False)

        def done(rc, out, err):
            self.checking = False
            if rc == 0:
                try:
                    self.state = json.loads(out.strip().splitlines()[-1])
                except (ValueError, IndexError):
                    self.state = read_updates_state()
                if not silent:
                    tot = self.pending_count()
                    self._say(f"Kész: {tot} Linux-csomag frissíthető" if tot > 0
                              else "Kész: a Linux rendszer naprakész")
            elif not silent:
                e = err.strip().splitlines()
                self._say("Ellenőrzés hiba: " + (e[-1] if e else "nem sikerült"))
            self.refresh()

        self.m.run_async(self.m.root_cmd("update", "check"), done, 90)

    def _run_clicked(self):
        if self.running or self.checking:
            return
        if getattr(self.app, "timer_end", None):
            self._say("Fut az időzítő: előbb állítsd le, mielőtt frissítesz és újraindítasz")
            self.refresh()
            return
        if not self._armed:
            self._arm("_armed", "_arm_src", self.btn_run, "Biztosan? Koppints újra")
            return
        self._disarm("_armed", "_arm_src")
        self._start_upgrade()

    def _start_upgrade(self):
        self.running = True
        if self.page is not None:
            self.btn_check.set_sensitive(False)
            self.btn_run.set_sensitive(False)
        self._prog_show("linux", 0.05, "Frissítés indítása…")
        self._say("Linux-frissítés folyamatban, ne kapcsold ki a gépet…")

        def worker():
            st = {"last_err": ""}

            def on_line(ln):
                prog = parse_progress(ln)
                if prog:
                    GLib.idle_add(self._on_progress, *prog)
                elif ln:
                    st["last_err"] = ln[-140:]

            try:
                rc = stream_root_cmd(self.m.root_cmd("update", "run"), on_line, LINUX_UPDATE_LIMIT_SEC)
            except OSError as e:
                rc, st["last_err"] = 1, str(e)
            GLib.idle_add(self._on_upgrade_done, rc, st["last_err"])

        threading.Thread(target=worker, daemon=True).start()

    def _on_progress(self, frac, msg):
        self._prog_show("linux", frac, msg)
        self._say(msg)
        return False

    def _on_upgrade_done(self, rc, last_err):
        self.running = False
        if rc is None:
            self._prog_show("linux", None, "Túl sokáig tart, a háttérben fut tovább")
            self._say("A Linux-frissítés még fut a háttérben (napló: /var/lib/pi5-touch-home/"
                      "update-run.log)")
            self.refresh()
            return
        if rc != 0:
            self._prog_show("linux", None, "Már fut egy frissítés" if rc == 75
                            else "Frissítés sikertelen")
            self._say(f"Frissítés hiba: {last_err or 'ismeretlen hiba'}")
            self.refresh()
            return
        self._prog_show("linux", 1.0, None)
        self.state = read_updates_state() or {"apt": 0, "snap": 0, "total": 0, "checked": "most",
                                              "epoch": int(time.time())}
        if getattr(self.app, "timer_end", None):
            self._prog_show("linux", None, "Kész, az újraindítás elhalasztva (fut az időzítő)")
            self._say("Frissítés kész! Fut az időzítő: indítsd újra kézzel, ha lejárt.")
            if hasattr(self.app, "show_toast"):
                self.app.show_toast("Frissítés kész", "rendszer")
            self.refresh()
            return
        self._prog_show("linux", None, "Kész, újraindítás 3 mp múva…")
        self._say("Frissítés kész, a gép újraindul…")
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Frissítés kész", "rendszer")
        GLib.timeout_add_seconds(3, lambda: (self.app.do_reboot(), False)[1])
        return False
