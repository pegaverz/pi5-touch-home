#!/usr/bin/env python3
"""Pi5 Touch Home – Linux rendszerfrissítés (apt + snap) a Beállítások › Rendszer oldalon.

- Naponta egyszer ellenőrzi (systemd timer + cache olvasás), soha nem frissít magától.
- „Linux: N csomag frissíthető” (apt + snap), „Frissítés és újraindítás” gomb folyamatjelzővel,
  a pi5-touch-home-root segéden keresztül, nem interaktívan.
- Futó időzítő alatt nem engedi az újraindítást.
- A pi5-touch-home sor most „GitHub után” felirattal jelenik meg.
"""
import json
import os
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

UPDATES_FILE = os.environ.get("PTH_UPDATES_FILE", "/var/lib/pi5-touch-home/updates.json")
CHECK_INTERVAL_SEC = 24 * 3600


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
    """Beolvassa az utolsó frissítés-ellenőrzés eredményét."""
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
        self.checking = False
        self.running = False
        self._armed = False
        self._build()

        # Háttérben: ha nincs vagy > 24 órás az állapot (nem teszt módban), nézze meg egyszer
        if not os.environ.get("PTH_TEST"):
            GLib.timeout_add_seconds(20, self._daily_check_if_stale)
            GLib.timeout_add_seconds(3600, self._poll_file)

    def _build(self):
        px = self.px
        self.m.clear(self.container)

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

        pth_row = Gtk.Box(spacing=px(12), valign=Gtk.Align.CENTER, margin_top=px(8))
        self.dot_app = make_dot("upd-dot-app", px)
        self.pth_lbl = _wrap(
            "pi5-touch-home: GitHub után (kiadott verziókra, gombnyomásra)",
            ("info-s", "mono", "dim"), hexpand=True,
        )
        pth_row.append(self.dot_app)
        pth_row.append(self.pth_lbl)

        for w in (linux_row, self.meta_lbl, self.timer_warn,
                  self.progress, row, pth_row):
            self.container.append(w)

        self.refresh()

    def summary_text(self):
        """Rövid felirat a Beállítások főlista Rendszer sorához."""
        st = self.state
        if not st:
            return "Frissítés, GNOME, Android"
        tot = int(st.get("total") or 0)
        if tot > 0:
            return f"Linux: {tot} csomag frissíthető"
        return "Linux naprakész · GNOME, Android"

    def pending_count(self):
        st = self.state
        return int(st.get("total") or 0) if st else 0

    def has_linux_update(self):
        return self.pending_count() > 0

    def has_app_update(self):
        """Új pi5-touch-home verzió elérhető-e (a GitHub-körre előkészítve)."""
        if os.environ.get("PTH_DEMO_APP_UPDATE") == "1":
            return True
        return bool((self.state or {}).get("app_update"))

    def _poll_file(self):
        self.state = read_updates_state()
        self._update_badges()
        if self.app.stack.get_visible_child_name() == "sys_cfg":
            self.refresh()
        return True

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
        # 1. Rendszer › Frissítés sorok előtti pöttyök
        if hasattr(self, "dot_linux"):
            self.dot_linux.set_visible(has_lx)
        if hasattr(self, "dot_app"):
            self.dot_app.set_visible(has_app)
        # 2. Kezdőlap állapotsor: Beállítások gomb sarkában lévő pöttyök (szám nélkül!)
        if hasattr(self.app, "st_dot_linux"):
            self.app.st_dot_linux.set_visible(has_lx)
        if hasattr(self.app, "st_dot_app"):
            self.app.st_dot_app.set_visible(has_app)
        # 3. Beállítások főlista: Rendszer sor melletti pöttyök
        su = getattr(self.app, "settings_ui", None)
        if su is not None:
            if hasattr(su, "menu_dot_linux"):
                su.menu_dot_linux.set_visible(has_lx)
            if hasattr(su, "menu_dot_app"):
                su.menu_dot_app.set_visible(has_app)
            if self.app.stack.get_visible_child_name() == "settings":
                su.refresh_menu()

    def refresh(self):
        if not self.running:
            self.state = read_updates_state()
        st = self.state
        timer_on = bool(getattr(self.app, "timer_end", None))
        self.timer_warn.set_visible(timer_on)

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

        self.btn_check.set_sensitive(not self.checking and not self.running)
        if not self._armed and not self.running:
            self.m.btn_label(self.btn_run, "Frissítés és újraindítás")
        self.btn_run.set_sensitive(not self.running and not self.checking and tot > 0 and not timer_on)
        self._update_badges()

    def check_now(self, silent=False):
        if self.checking or self.running:
            return
        self.checking = True
        if not silent:
            self.app.settings_ui.sys_cfg_status.set_label("Frissítések ellenőrzése (apt + snap)…")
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
                        f"Ellenőrzés kész: {tot} csomag frissíthető" if tot > 0
                        else "Ellenőrzés kész: a rendszer naprakész")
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
                if self._armed:
                    self._armed = False
                    self.refresh()
                return False
            GLib.timeout_add_seconds(4, disarm)
            return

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
            last_err = ""
            rc = 1
            try:
                p = subprocess.Popen(
                    self.m.root_cmd("update", "run"),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1,
                    env=dict(os.environ, LC_ALL="C", LANG="C"),
                )
                assert p.stdout is not None
                for raw in p.stdout:
                    ln = raw.strip()
                    if ln.startswith("PROGRESS "):
                        parts = ln.split(" ", 2)
                        try:
                            pct = max(0, min(100, int(parts[1]))) / 100.0
                        except (ValueError, IndexError):
                            pct = 0.5
                        msg = parts[2] if len(parts) > 2 else "Frissítés…"
                        GLib.idle_add(self._on_progress, pct, msg)
                    elif ln:
                        last_err = ln[-140:]
                rc = p.wait()
            except OSError as e:
                last_err = str(e)
            GLib.idle_add(self._on_upgrade_done, rc, last_err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_progress(self, frac, msg):
        self.progress.set_fraction(frac)
        self.progress.set_text(msg)
        self.app.settings_ui.sys_cfg_status.set_label(msg)
        return False

    def _on_upgrade_done(self, rc, last_err):
        self.running = False
        if rc != 0:
            self.progress.set_text("Frissítés sikertelen")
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
