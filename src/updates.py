#!/usr/bin/env python3
"""Pi5 Touch Home – Linux (apt + snap) és Pi5 Touch Home (GitHub) frissítés a Beállítások › Rendszer oldalon.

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
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import app_update  # noqa: E402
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


def _wrap(text="", css=("info-s", "mono"), **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=0.0,
        wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
        width_chars=1, max_width_chars=1, **kw,
    )


def _line(text="", css=("info-s", "mono"), **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=0.0,
        ellipsize=Pango.EllipsizeMode.END,
        width_chars=1, max_width_chars=1, **kw,
    )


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
    """Beállítások › Rendszer › FRISSÍTÉS panel és háttér-figyelő."""

    def __init__(self, launcher, m, container):
        self.app = launcher
        self.m = m
        self.px = m.px
        self.container = container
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
        self._build()

        # Háttérben: induláskor és naponta egyszer ellenőrzi (teszt módban nem)
        if not os.environ.get("PTH_TEST"):
            GLib.timeout_add_seconds(8, self._startup_app_check)
            GLib.timeout_add_seconds(20, self._daily_check_if_stale)
            GLib.timeout_add_seconds(3600, self._poll_file)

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

    def _build(self):
        px = self.px
        self.m.clear(self.container)

        # --- 1. Pi5 Touch Home (GitHub) frissítés ---
        pth_row = Gtk.Box(spacing=px(12), valign=Gtk.Align.CENTER)
        self.dot_app = make_dot("upd-dot-app", px)
        self.pth_lbl = _wrap("Pi5 Touch Home: ellenőrzés…", ("info", "mono"), hexpand=True)
        pth_row.append(self.dot_app)
        pth_row.append(self.pth_lbl)

        self.pth_meta = _wrap("", ("info-s", "mono", "dim"))
        self.pth_notes = _wrap("", ("info-s", "mono"))
        self.pth_notes.set_margin_top(px(4))
        self.pth_notes.set_visible(False)

        self.app_progress = Gtk.ProgressBar(show_text=True, hexpand=True, margin_top=px(4))
        self.app_progress.add_css_class("upd-progress")
        self.app_progress.set_visible(False)

        app_btn_row = Gtk.Box(spacing=px(4), homogeneous=True, margin_top=px(4))
        self.btn_app_check = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.btn_app_check, "Ellenőrzés most")
        self.btn_app_check.connect("clicked", lambda *_: self.check_all_now())

        self.btn_app_run = Gtk.Button(css_classes=["chip", "on"])
        self.m.btn_label(self.btn_app_run, "Frissítés")
        self.btn_app_run.connect("clicked", lambda *_: self._app_run_clicked())
        app_btn_row.append(self.btn_app_check)
        app_btn_row.append(self.btn_app_run)

        # Újratelepítés (csak naprakész állapotban): ugyanaz a változat ugyanazon az úton
        # (pi5-touch-home-root app-update, azonos commit / címke), megerősítéssel.
        self.reinst_row = Gtk.Box(spacing=px(16), valign=Gtk.Align.CENTER, margin_top=px(4))
        self.reinst_row.append(_wrap(
            "A telepített változat újratelepíthető (pl. sérült telepítés esetén).",
            ("info-s", "mono", "dim"), hexpand=True,
        ))
        self.btn_app_reinst = Gtk.Button(
            css_classes=["chip"], valign=Gtk.Align.CENTER, halign=Gtk.Align.END,
            width_request=px(260),
        )
        self.m.btn_label(self.btn_app_reinst, "Újratelepítés")
        self.btn_app_reinst.connect("clicked", lambda *_: self._app_reinstall_clicked())
        self.reinst_row.append(self.btn_app_reinst)
        self.reinst_row.set_visible(False)

        # Újraindítás rákérdezés (csak ha a frissítés igényli)
        self.reboot_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6), margin_top=px(6))
        self.reboot_lbl = _wrap(
            "A frissítés rendszercsomagokat is érintett – újraindítás javasolt.",
            ("info-s", "mono"),
        )
        rb_btns = Gtk.Box(spacing=px(4), homogeneous=True)
        self.btn_rb_now = Gtk.Button(css_classes=["chip", "danger"])
        self.m.btn_label(self.btn_rb_now, "Újraindítás most")
        self.btn_rb_now.connect("clicked", lambda *_: self._do_reboot_after_app())
        self.btn_rb_later = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.btn_rb_later, "Később")
        self.btn_rb_later.connect("clicked", lambda *_: self._dismiss_reboot())
        rb_btns.append(self.btn_rb_now)
        rb_btns.append(self.btn_rb_later)
        self.reboot_box.append(self.reboot_lbl)
        self.reboot_box.append(rb_btns)
        self.reboot_box.set_visible(False)

        # Fejlesztői mód (dev ág) kapcsoló figyelmeztetéssel (Ki / Be gombok a jobb oldalon)
        dev_row = Gtk.Box(spacing=px(16), valign=Gtk.Align.CENTER, margin_top=px(10))
        dev_txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
        dev_txt.append(_wrap("Fejlesztői mód (dev ág)", ("info-s", "mono")))
        dev_txt.append(_wrap(
            "Figyelem: a dev ág teszteletlen, instabil lehet. Bekapcsolva a dev ág legutolsó commitjára frissít.",
            ("info-s", "mono", "dim"),
        ))
        dev_btns = Gtk.Box(
            spacing=px(4), homogeneous=True,
            valign=Gtk.Align.CENTER, halign=Gtk.Align.END,
            width_request=px(260),
        )
        self.dev_off_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.dev_off_btn, "Ki")
        self.dev_off_btn.connect("clicked", lambda *_: self._set_dev_channel(False))

        self.dev_on_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.dev_on_btn, "Be")
        self.dev_on_btn.connect("clicked", lambda *_: self._set_dev_channel(True))

        dev_btns.append(self.dev_off_btn)
        dev_btns.append(self.dev_on_btn)
        dev_row.append(dev_txt)
        dev_row.append(dev_btns)

        # --- 2. Linux (apt + snap) frissítés ---
        sep = Gtk.Separator(margin_top=px(12), margin_bottom=px(8))

        linux_row = Gtk.Box(spacing=px(12), valign=Gtk.Align.CENTER)
        self.dot_linux = make_dot("upd-dot-linux", px)
        self.linux_lbl = _wrap("Linux: ellenőrzés még nem futott", ("info", "mono"), hexpand=True)
        linux_row.append(self.dot_linux)
        linux_row.append(self.linux_lbl)

        self.meta_lbl = _wrap("", ("info-s", "mono", "dim"))
        self.timer_warn = _wrap(
            "Fut az időzítő – az újraindítás addig le van tiltva.",
            ("info-s", "mono"),
        )
        self.timer_warn.set_visible(False)

        self.progress = Gtk.ProgressBar(show_text=True, hexpand=True, margin_top=px(4))
        self.progress.add_css_class("upd-progress")
        self.progress.set_visible(False)

        row = Gtk.Box(spacing=px(4), homogeneous=True, margin_top=px(4))
        self.btn_check = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.btn_check, "Ellenőrzés most")
        self.btn_check.connect("clicked", lambda *_: self.check_now())

        self.btn_run = Gtk.Button(css_classes=["chip", "danger"])
        self.m.btn_label(self.btn_run, "Frissítés és újraindítás")
        self.btn_run.connect("clicked", lambda *_: self._run_clicked())
        row.append(self.btn_check)
        row.append(self.btn_run)

        for w in (
            pth_row, self.pth_meta, self.pth_notes, self.app_progress,
            app_btn_row, self.reinst_row, self.reboot_box, dev_row,
            sep, linux_row, self.meta_lbl, self.timer_warn, self.progress, row,
        ):
            self.container.append(w)

        self.refresh()

    def summary_text(self):
        """Rövid felirat a Beállítások főlista Rendszer sorához."""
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
            return " · ".join(parts)
        return "Naprakész · GNOME, Android" if pth_settings.has_gnome_desktop() else "Naprakész · Android"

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
        if self.app.stack.get_visible_child_name() == "sys_cfg":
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
        if hasattr(self, "dot_linux"):
            self.dot_linux.set_visible(has_lx)
        if hasattr(self, "dot_app"):
            self.dot_app.set_visible(has_app)
        if hasattr(self.app, "st_dot_linux"):
            self.app.st_dot_linux.set_visible(has_lx)
        if hasattr(self.app, "st_dot_app"):
            self.app.st_dot_app.set_visible(has_app)
        su = getattr(self.app, "settings_ui", None)
        if su is not None:
            if hasattr(su, "menu_dot_linux"):
                su.menu_dot_linux.set_visible(has_lx)
            if hasattr(su, "menu_dot_app"):
                su.menu_dot_app.set_visible(has_app)
            if self.app.stack.get_visible_child_name() == "settings":
                su.refresh_menu()

    def _set_dev_channel(self, active):
        if self.app_running or self.running:
            return
        active = bool(active)
        if active == self._is_dev_channel():
            return
        st = getattr(self.m, "SETTINGS", None)
        if isinstance(st, dict):
            st.setdefault("updates", {})["dev_channel"] = active
            pth_settings.save(st)
        self._app_armed = False
        self._reinst_armed = False
        self.app.settings_ui.sys_cfg_status.set_label(
            "Fejlesztői mód (dev ág) bekapcsolva – ellenőrzés…" if active
            else "Stabil kiadásokra állítva – ellenőrzés…"
        )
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

        timer_on = bool(getattr(self.app, "timer_end", None))
        self.timer_warn.set_visible(timer_on)

        # --- Pi5 Touch Home rész ---
        dev_on = self._is_dev_channel()
        can_toggle = not self.app_running and not self.running
        self.dev_off_btn.set_sensitive(can_toggle)
        self.dev_on_btn.set_sensitive(can_toggle)
        for btn, is_active in ((self.dev_on_btn, dev_on), (self.dev_off_btn, not dev_on)):
            if is_active:
                btn.add_css_class("on")
            else:
                btn.remove_css_class("on")

        inst = app_update.read_installed_version()
        cur_ver = inst["version"] or "ismeretlen"
        cur_sha = inst["commit"]
        cur_disp = f"{cur_ver} ({cur_sha})" if cur_sha else cur_ver

        ast = self._state_for_channel(self.app_state)
        app_avail = False
        if ast is None:
            self.pth_lbl.set_label(f"Pi5 Touch Home: {cur_disp}")
            self.pth_meta.set_label("GitHub ellenőrzés még nem futott · induláskor és naponta ellenőrzi")
            self.pth_notes.set_visible(False)
        else:
            chan = ast.get("channel") or ("dev" if dev_on else "stable")
            when = ast.get("checked") or "?"
            err = ast.get("error") or ""
            status = ast.get("status") or ""
            app_avail = bool(ast.get("available"))
            notes = (ast.get("notes") or "").strip()

            if err:
                self.pth_lbl.set_label(f"Pi5 Touch Home: {cur_disp}")
                self.pth_meta.set_label(f"{err} · utolsó próba: {when}")
            elif chan == "dev":
                lsha = ast.get("latest_commit") or "?"
                ldate = ast.get("latest_date") or ""
                if app_avail:
                    self.pth_lbl.set_label(f"Pi5 Touch Home (dev): {cur_sha or cur_ver} → {lsha}")
                    self.pth_meta.set_label(f"Elérhető dev commit: {lsha} ({ldate}) · ellenőrizve: {when}")
                else:
                    self.pth_lbl.set_label(f"Pi5 Touch Home (dev): naprakész ({cur_sha or lsha})")
                    self.pth_meta.set_label(f"Legutóbbi dev commit: {lsha} ({ldate}) · ellenőrizve: {when}")
            else:
                lver = ast.get("latest_version") or ""
                ldate = ast.get("latest_date") or ""
                if status == "no_release":
                    self.pth_lbl.set_label(f"Pi5 Touch Home: {cur_disp}")
                    self.pth_meta.set_label(f"Még nincs közzétett stabil kiadás · ellenőrizve: {when}")
                elif app_avail and lver and ast.get("reinstall"):
                    self.pth_lbl.set_label(f"Pi5 Touch Home: {cur_disp} → {lver} (stabil)")
                    self.pth_meta.set_label(
                        f"A telepített változat eltér a stabil kiadástól (pl. dev ágról jött) · "
                        f"visszaállítható gombnyomásra · ellenőrizve: {when}")
                elif app_avail and lver:
                    self.pth_lbl.set_label(f"Pi5 Touch Home: {cur_ver} → {lver}")
                    self.pth_meta.set_label(f"Új kiadás elérhető ({ldate}) · ellenőrizve: {when} · csak gombnyomásra frissít")
                else:
                    self.pth_lbl.set_label(f"Pi5 Touch Home: {cur_ver} (naprakész)")
                    self.pth_meta.set_label(f"Legutóbbi kiadás: {lver or cur_ver} · ellenőrizve: {when}")

            if notes:
                self.pth_notes.set_label(f"Kiadási jegyzet:\n{notes}")
                self.pth_notes.set_visible(True)
            else:
                self.pth_notes.set_visible(False)

        self.btn_app_check.set_sensitive(not self.app_checking and not self.app_running and not self.running)
        if not self._app_armed and not self.app_running:
            self.m.btn_label(self.btn_app_run, "Frissítés")
        self.btn_app_run.set_sensitive(
            not self.app_running and not self.app_checking and not self.running and app_avail
        )
        reinst_ref = self._reinstall_ref()
        self.reinst_row.set_visible(bool(reinst_ref) and not self._reboot_prompt)
        if not self._reinst_armed and not self.app_running:
            self.m.btn_label(self.btn_app_reinst, "Újratelepítés")
        self.btn_app_reinst.set_sensitive(
            bool(reinst_ref) and not self.app_running and not self.app_checking and not self.running
        )
        self.reboot_box.set_visible(self._reboot_prompt)
        if self._reboot_prompt:
            self.btn_rb_now.set_sensitive(not timer_on)

        # --- Linux rész ---
        st = self.state
        if st is None:
            self.linux_lbl.set_label("Linux: még nincs ellenőrizve (apt + snap)")
            self.meta_lbl.set_label("Naponta egyszer automatikusan ellenőrzi; magától sosem frissít.")
            tot = 0
        else:
            tot = int(st.get("total") or 0)
            apt_n = int(st.get("apt") or 0)
            snap_n = int(st.get("snap") or 0)
            when = st.get("checked") or "?"
            if tot > 0:
                self.linux_lbl.set_label(f"Linux: {tot} csomag frissíthető")
                self.meta_lbl.set_label(
                    f"Részletek: {apt_n} apt, {snap_n} snap · utolsó ellenőrzés: {when} · "
                    "magától sosem frissít")
            else:
                self.linux_lbl.set_label("Linux: naprakész (0 csomag frissíthető)")
                self.meta_lbl.set_label(f"Utolsó ellenőrzés: {when} · naponta egyszer ellenőrzi")

        self.btn_check.set_sensitive(not self.checking and not self.running and not self.app_running)
        if not self._armed and not self.running:
            self.m.btn_label(self.btn_run, "Frissítés és újraindítás")
        self.btn_run.set_sensitive(
            not self.running and not self.checking and not self.app_running and tot > 0 and not timer_on
        )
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
            self.app.settings_ui.sys_cfg_status.set_label("Pi5 Touch Home ellenőrzése a GitHubon…")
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
                self.app.settings_ui.sys_cfg_status.set_label(res["error"])
            elif res.get("available") and res.get("reinstall"):
                self.app.settings_ui.sys_cfg_status.set_label(
                    f"Stabil kiadás visszaállítható: {res.get('latest_version')}")
            elif res.get("available"):
                lbl = res.get("latest_commit") if res.get("channel") == "dev" else res.get("latest_version")
                self.app.settings_ui.sys_cfg_status.set_label(f"Új Pi5 Touch Home elérhető: {lbl}")
            elif res.get("status") == "no_release":
                self.app.settings_ui.sys_cfg_status.set_label("Még nincs közzétett kiadás a GitHubon")
            else:
                self.app.settings_ui.sys_cfg_status.set_label("A Pi5 Touch Home naprakész")
        self.refresh()
        return False

    def _app_run_clicked(self):
        if self.app_running or self.app_checking or self.running:
            return
        ast = self._state_for_channel(self.app_state) or {}
        if not ast.get("available") or not ast.get("ref"):
            return
        if not self._app_armed:
            self._app_armed = True
            self.m.btn_label(self.btn_app_run, "Biztos? koppints újra a frissítéshez")

            def disarm():
                self._app_arm_src = 0
                if self._app_armed:
                    self._app_armed = False
                    self.refresh()
                return False

            if self._app_arm_src:
                GLib.source_remove(self._app_arm_src)
            self._app_arm_src = GLib.timeout_add_seconds(4, disarm)
            return

        if self._app_arm_src:
            GLib.source_remove(self._app_arm_src)
            self._app_arm_src = 0
        self._app_armed = False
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
            self._reinst_armed = True
            self.m.btn_label(self.btn_app_reinst, "Biztos?")
            self.app.settings_ui.sys_cfg_status.set_label(
                f"Újratelepítés ({target[1]}): koppints újra a megerősítéshez")

            def disarm():
                self._reinst_arm_src = 0
                if self._reinst_armed:
                    self._reinst_armed = False
                    self.refresh()
                return False

            if self._reinst_arm_src:
                GLib.source_remove(self._reinst_arm_src)
            self._reinst_arm_src = GLib.timeout_add_seconds(4, disarm)
            return

        if self._reinst_arm_src:
            GLib.source_remove(self._reinst_arm_src)
            self._reinst_arm_src = 0
        self._reinst_armed = False
        self._start_app_upgrade(*target)

    def _start_app_upgrade(self, channel, ref):
        self.app_running = True
        self._reboot_prompt = False
        self.btn_app_check.set_sensitive(False)
        self.btn_app_run.set_sensitive(False)
        self.btn_app_reinst.set_sensitive(False)
        self.dev_off_btn.set_sensitive(False)
        self.dev_on_btn.set_sensitive(False)
        self.app_progress.set_visible(True)
        self.app_progress.set_fraction(0.05)
        self.app_progress.set_text("Frissítés indítása…")
        self.app.settings_ui.sys_cfg_status.set_label(
            "Pi5 Touch Home frissítése folyamatban – ne kapcsold ki a gépet…"
        )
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
        self.app_progress.set_fraction(frac)
        self.app_progress.set_text(msg)
        self.app.settings_ui.sys_cfg_status.set_label(msg)
        return False

    def _on_app_upgrade_done(self, rc, reboot_req, last_err):
        self.app_running = False
        if rc is None:
            # Őr: túl sokáig fut – a frissítés a háttérben (saját munkamenetben) folytatódik
            self.app_progress.set_text("A frissítés túl sokáig tart – a háttérben fut tovább")
            self.app.settings_ui.sys_cfg_status.set_label(
                "A frissítés még fut a háttérben (napló: /var/lib/pi5-touch-home/app-update.log) – "
                "később koppints az „Ellenőrzés most” gombra")
            self.refresh()
            return False
        if rc != 0:
            # A root segéd kilépési kódjai: 2 = semmi nem változott, 3 = visszaállítva,
            # 4 = a visszaállítás csak részben sikerült, 75 = már fut egy frissítés
            self.app_progress.set_text({
                2: "Frissítés sikertelen – a telepített változat nem változott",
                3: "Frissítés sikertelen – előző változat visszaállítva",
                4: "Frissítés sikertelen – a visszaállítás csak részben sikerült",
                75: "Már fut egy frissítés",
            }.get(rc, "Frissítés sikertelen"))
            self.app.settings_ui.sys_cfg_status.set_label(
                f"Frissítés hiba: {last_err or 'ismeretlen hiba'}"
            )
            self.refresh()
            return False

        self.app_progress.set_fraction(1.0)
        if self.app_state:
            self.app_state["available"] = False
            self.app_state["status"] = "up_to_date"
            app_update.write_cached_state(self.app_state)

        if reboot_req:
            self._reboot_prompt = True
            self.app_progress.set_text("Frissítés kész – újraindítás javasolt")
            self.app.settings_ui.sys_cfg_status.set_label(
                "Frissítés kész! Rendszercsomag változott – újraindítod most?"
            )
            self.refresh()
            return False

        self.app_progress.set_text("Frissítés kész · a felület újraindul…")
        self.app.settings_ui.sys_cfg_status.set_label("Frissítés kész · a felület újraindul…")
        self.refresh()
        if not os.environ.get("PTH_TEST"):
            # A labwc/autostart hurok azonnal elindítja az új launchert
            GLib.timeout_add_seconds(2, lambda: (self.app.quit(), False)[1])
        return False

    def _do_reboot_after_app(self):
        if getattr(self.app, "timer_end", None):
            self.app.settings_ui.sys_cfg_status.set_label(
                "Fut az időzítő – előbb állítsd le az újraindítás előtt"
            )
            return
        self.app.do_reboot()

    def _dismiss_reboot(self):
        self._reboot_prompt = False
        self.app.settings_ui.sys_cfg_status.set_label("A felület újraindul…")
        self.refresh()
        if not os.environ.get("PTH_TEST"):
            GLib.timeout_add_seconds(2, lambda: (self.app.quit(), False)[1])

    # --- Linux (apt + snap) frissítés ---
    def check_now(self, silent=False):
        if self.checking or self.running:
            return
        self.checking = True
        if not silent:
            self.app.settings_ui.sys_cfg_status.set_label("Linux frissítések ellenőrzése (apt + snap)…")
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
                    self.app.settings_ui.sys_cfg_status.set_label(
                        f"Ellenőrzés kész: {tot} Linux csomag frissíthető" if tot > 0
                        else "Ellenőrzés kész: a Linux rendszer naprakész")
            elif not silent:
                e = err.strip().splitlines()
                self.app.settings_ui.sys_cfg_status.set_label(
                    "Ellenőrzés hiba: " + (e[-1] if e else "nem sikerült"))
            self.refresh()

        self.m.run_async(self.m.root_cmd("update", "check"), done, 90)

    def _run_clicked(self):
        if self.running or self.checking:
            return
        if getattr(self.app, "timer_end", None):
            self.app.settings_ui.sys_cfg_status.set_label(
                "Fut az időzítő – előbb állítsd le, mielőtt frissítesz és újraindítasz")
            self.refresh()
            return
        if not self._armed:
            self._armed = True
            self.m.btn_label(self.btn_run, "Biztos? koppints újra az induláshoz")

            def disarm():
                self._arm_src = 0
                if self._armed:
                    self._armed = False
                    self.refresh()
                return False
            if self._arm_src:
                GLib.source_remove(self._arm_src)
            self._arm_src = GLib.timeout_add_seconds(4, disarm)
            return

        if self._arm_src:
            GLib.source_remove(self._arm_src)
            self._arm_src = 0
        self._armed = False
        self._start_upgrade()

    def _start_upgrade(self):
        self.running = True
        self.btn_check.set_sensitive(False)
        self.btn_run.set_sensitive(False)
        self.progress.set_visible(True)
        self.progress.set_fraction(0.05)
        self.progress.set_text("Frissítés indítása…")
        self.app.settings_ui.sys_cfg_status.set_label("Linux frissítés folyamatban – ne kapcsold ki a gépet…")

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
        self.progress.set_fraction(frac)
        self.progress.set_text(msg)
        self.app.settings_ui.sys_cfg_status.set_label(msg)
        return False

    def _on_upgrade_done(self, rc, last_err):
        self.running = False
        if rc is None:
            self.progress.set_text("A frissítés túl sokáig tart – a háttérben fut tovább")
            self.app.settings_ui.sys_cfg_status.set_label(
                "A Linux frissítés még fut a háttérben (napló: /var/lib/pi5-touch-home/update-run.log)")
            self.refresh()
            return
        if rc != 0:
            self.progress.set_text("Már fut egy frissítés" if rc == 75 else "Frissítés sikertelen")
            self.app.settings_ui.sys_cfg_status.set_label(f"Frissítés hiba: {last_err or 'ismeretlen hiba'}")
            self.refresh()
            return
        self.progress.set_fraction(1.0)
        self.state = read_updates_state() or {"apt": 0, "snap": 0, "total": 0, "checked": "most", "epoch": int(time.time())}
        if getattr(self.app, "timer_end", None):
            self.progress.set_text("Frissítés kész – újraindítás elhalasztva (fut az időzítő)")
            self.app.settings_ui.sys_cfg_status.set_label(
                "Frissítés kész! Fut az időzítő – indítsd újra kézzel, miután lejárt.")
            self.refresh()
            return
        self.progress.set_text("Frissítés kész · újraindítás 3 mp múlva…")
        self.app.settings_ui.sys_cfg_status.set_label("Frissítés kész · a gép újraindul…")
        GLib.timeout_add_seconds(3, lambda: (self.app.do_reboot(), False)[1])
        return False
