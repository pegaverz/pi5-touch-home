#!/usr/bin/env python3
"""Pi5 Touch Home – Linux (apt) és Pi5 Touch Home (GitHub) frissítés: Beállítások › Rendszer ›
Frissítés aloldal (v0.3: a dizájnrendszer elemeivel; a panel a háttér-figyelővel együtt induláskor
létrejön, a felülete az aloldal első megnyitásakor épül fel – attach()).

- Naponta egyszer (és induláskor) ellenőrzi a GitHubot (API, token nélkül); soha nem frissít magától.
- Piros pötty = Linux frissítés, ZÖLD pötty = új Pi5 Touch Home kiadás (vagy dev commit).
- Beállítások › Rendszer › Frissítés: jelenlegi és elérhető verzió, kiadási jegyzet, „Frissítés” gomb,
  naprakész állapotban kis „Újratelepítés” gomb (ugyanaz a commit / címke, megerősítéssel),
  valamint „Fejlesztői csatorna (dev ág)” kapcsoló figyelmeztetéssel.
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
from gi.repository import Gio, GLib, Gtk  # noqa: E402

import app_update  # noqa: E402
import ds  # noqa: E402
import post_update as pth_post_update  # noqa: E402
import settings as pth_settings  # noqa: E402

UPDATES_FILE = os.environ.get("PTH_UPDATES_FILE", "/var/lib/pi5-touch-home/updates.json")
UPD_STATUS_FILE = os.environ.get("PTH_UPD_STATUS_FILE", "/var/lib/pi5-touch-home/update-run.json")
UPD_LOG_FILE = os.environ.get("PTH_UPD_LOG_FILE", "/var/lib/pi5-touch-home/update-run.log")
UPD_SEEN_FILE = os.environ.get(
    "PTH_UPD_SEEN_FILE",
    os.path.join(os.path.expanduser("~"), ".cache", "pi5-touch-home", "linux-update-seen"),
)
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


def _reap_later(proc):
    """A háttérben tovább futó folyamat learatása kilépésekor (ne maradjon zombi)."""
    try:
        proc.wait()
    except OSError:
        pass


def stream_root_cmd(cmd, on_line, limit_sec):
    """Elindítja a parancsot saját munkamenetben (a launcher kilépése / jelei nem érik el),
    és soronként átadja a kimenetét. Visszaad: a kilépési kód, vagy None, ha limit_sec alatt
    nem végzett (őr) – ekkor a felület nem vár tovább, a folyamat a háttérben fut tovább."""
    p = subprocess.Popen(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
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
                threading.Thread(target=_reap_later, args=(p,), daemon=True).start()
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
        threading.Thread(target=_reap_later, args=(p,), daemon=True).start()
        return None


def boot_epoch():
    """Az aktuális rendszerindítás Unix-időpontja (/proc/uptime alapján), vagy 0.0."""
    try:
        with open("/proc/uptime", encoding="utf-8") as f:
            up = float(f.read().split()[0])
        return max(0.0, time.time() - up)
    except (OSError, ValueError, IndexError):
        return 0.0


def read_linux_run_state(path=None):
    """Beolvassa a Linux-frissítés állapotfájlját (update-run.json)."""
    p = path or os.environ.get("PTH_UPD_STATUS_FILE") or UPD_STATUS_FILE
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return None


def read_seen_run(path=None):
    """A már feldolgozott Linux-frissítés időbélyege (0, ha nincs)."""
    p = path or os.environ.get("PTH_UPD_SEEN_FILE") or UPD_SEEN_FILE
    try:
        with open(p, encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return 0


def write_seen_run(ts, path=None):
    """Elmenti, hogy a ts időbélyegű Linux-frissítés eredményét már megjelenítettük."""
    p = path or os.environ.get("PTH_UPD_SEEN_FILE") or UPD_SEEN_FILE
    try:
        ts_i = int(ts or 0)
        if ts_i <= 0:
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"{ts_i}\n")
        os.replace(tmp, p)
    except (OSError, ValueError):
        pass


def is_linux_run_alive(st, boot_ts=None):
    """Eldönti (sudo nélkül), hogy a „running” állapotú Linux-frissítés valóban fut-e még."""
    if not isinstance(st, dict) or st.get("state") != "running":
        return False
    started = int(st.get("started") or 0)
    b_ts = boot_epoch() if boot_ts is None else float(boot_ts)
    if started and b_ts and started < b_ts - 5:
        return False
    unit = str(st.get("unit") or "").strip()
    if unit:
        try:
            r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                ["systemctl", "is-active", unit],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, timeout=3,
            )
            state = (r.stdout or "").strip()
            if r.returncode == 0 or state in ("active", "activating"):
                return True
        except (OSError, subprocess.TimeoutExpired):
            pass
    pid = int(st.get("pid") or 0)
    if pid > 1 and os.path.exists(f"/proc/{pid}"):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().decode("utf-8", "replace")
            if not cmd or "pi5-touch-home-root" in cmd:
                return True
        except PermissionError:
            return True
        except OSError:
            pass
    # Indítás után néhány másodperces türelmi idő, amíg a systemd egység felveszi a PID-et
    if started and 0 <= time.time() - started < 5:
        return True
    return False


def format_linux_error(err, log_path=None):
    """(haladás-felirat, állapotsor) pár valódi hibaüzenettel és naplóútvonallal."""
    log_p = (log_path or UPD_LOG_FILE).strip()
    raw = (err or "").strip()
    marker = f"(napló: {log_p})"
    if raw.endswith(marker):
        raw = raw[: -len(marker)].strip()
    detail = raw or "ismeretlen hiba"
    prog_txt = f"Frissítés sikertelen: {detail}\nNapló: {log_p}"
    say_txt = f"Frissítés hiba: {detail} (napló: {log_p})"
    return prog_txt, say_txt


def read_updates_state():
    """Beolvassa az utolsó Linux frissítés-ellenőrzés eredményét."""
    demo = os.environ.get("PTH_DEMO_UPDATES")
    if demo is not None:
        try:
            n = max(0, int(demo))
            return {
                "apt": n,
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


APP_PENDING_FILE = "/var/lib/pi5-touch-home/app-update-pending"      # a root segéd jelzője; a frissítés végén törli
RESTART_RETRY_S = 10


class OutsideUpdate:
    """A felület akkor is átvált az új változatra, ha a frissítést nem a Frissítés oldalról indították (parancssor, másik
    gép): a root segéd a futó felületet nem indítja újra. App fölött megvárja, amíg újra a Kezdőlap látszik."""

    def __init__(self, app, busy, build_id=pth_post_update.build_id):
        self.app, self._busy, self._build_id = app, busy, build_id
        self._waiting = False
        self._started = self._installed()
        self._monitor = Gio.File.new_for_path(APP_PENDING_FILE).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self._monitor.connect("changed", lambda *_a: self.check())

    def _installed(self):
        try:
            return self._build_id()[0]
        except OSError:
            return None

    def check(self):
        """A jelző változott: ha már nincs, és más változat van fent, mint amelyik fut, jön az újraindulás."""
        new = self._installed()
        if self._waiting or self._busy() or os.path.exists(APP_PENDING_FILE) or new in (None, self._started):
            return
        self._waiting = True
        if self._try():
            GLib.timeout_add_seconds(RESTART_RETRY_S, self._try)

    def _try(self):
        if self.app.app_in_front():
            return True
        self.app.show_toast("Frissítés kész, a felület újraindul…", "rendszer")
        GLib.timeout_add_seconds(2, lambda: (self.app.quit(), False)[1])
        return False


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
        self._linux_reboot_prompt = False
        self._linux_poll_src = 0
        self._linux_reattached = False
        self._linux_run_started = 0
        self._linux_prog_frac = None
        self._linux_prog_text = ""

        # Háttérben: induláskor és naponta egyszer ellenőrzi (teszt módban nem)
        if not os.environ.get("PTH_TEST"):
            GLib.timeout_add_seconds(2, self._recover_linux_run)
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

        # --- Linux (apt) ---
        plate = page.section("Linux (apt)")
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
        # Újraindítás rákérdezés (ha a háttérben futó Linux-frissítés a launcher újraindulása közben végzett)
        self.lx_reboot_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                                      spacing=ds.dp(10))
        self.lx_reboot_cell.append(ds.text("A Linux-frissítés befejeződött, újraindítás szükséges.",
                                           ("ds-row-sub",)))
        lrb = Gtk.Box(spacing=ds.dp(8))
        self.btn_lx_rb_now = ds.button("Újraindítás most", self._do_reboot_after_linux, kind="danger")
        lrb.append(self.btn_lx_rb_now)
        lrb.append(ds.button("Később", self._dismiss_linux_reboot))
        self.lx_reboot_cell.append(lrb)
        self.lx_reboot_cell.set_visible(False)
        plate.append(self.lx_reboot_cell)
        self.timer_warn = page.note("Fut az időzítő: az újraindítás addig le van tiltva.")
        self.timer_warn.set_visible(False)
        page.note("Magától sosem frissít: naponta egyszer (és induláskor) csak ellenőriz, a "
                  "pötty jelzi, ha van új. A frissítés közben ne kapcsold ki a gépet.")
        if self._linux_prog_text:
            self._prog_show("linux", self._linux_prog_frac, self._linux_prog_text)
        elif not os.environ.get("PTH_TEST"):
            self._recover_linux_run(notify=False)
        self.refresh()

    def _progress_cell(self):
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(6))
        bar = ds.Progress(20)
        lbl = ds.label("", ("ds-row-sub",), wrap=True)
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
                br = st.get("branch") or app_update.DEV_BRANCH
                parts.append(f"Új {br}: {st['latest_commit']}")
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
        bar = getattr(self.app, "topbar", None)
        if bar is not None:
            bar.status("update", "Frissítés" if (has_lx or has_app) else "", mode="on", short="Friss.")
        qs = getattr(self.app, "quick_settings", None)
        if qs is not None and hasattr(qs, "set_update_badge"):
            qs.set_update_badge(has_lx, has_app)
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
            notes = app_update.clean_release_notes(ast.get("notes") or "")
            br = ast.get("branch") or app_update.DEV_BRANCH

            if err:
                row.set_value(cur_disp)
                row.set_subtitle(f"{err}, utolsó próba: {when}")
            elif chan == "dev":
                lsha = ast.get("latest_commit") or "?"
                ldate = ast.get("latest_date") or ""
                if status == "no_release":
                    row.set_value(cur_disp)
                    row.set_subtitle(f"Nincs elérhető frissítés ({br} ág), ellenőrizve: {when}")
                elif app_avail:
                    row.set_value(f"{cur_sha or cur_ver} → {lsha}")
                    row.set_subtitle(f"Új {br} commit: {lsha} ({ldate}), ellenőrizve: {when}")
                else:
                    row.set_value(f"naprakész, {cur_sha or lsha}")
                    row.set_subtitle(f"Legutóbbi {br} commit: {lsha} ({ldate}), ellenőrizve: {when}")
            else:
                lver = ast.get("latest_version") or ""
                ldate = ast.get("latest_date") or ""
                if status == "no_release":
                    row.set_value(cur_disp)
                    row.set_subtitle(f"Nincs elérhető frissítés, ellenőrizve: {when}")
                elif app_avail and lver and ast.get("reinstall"):
                    row.set_value(f"{cur_disp} → {lver}")
                    row.set_subtitle("Eltér a stabil kiadástól, visszaállítható; "
                                     f"ellenőrizve: {when}")
                elif app_avail and lver:
                    row.set_value(f"{cur_ver} → {lver}")
                    row.set_subtitle(f"Új kiadás ({ldate}), ellenőrizve: {when}")
                else:
                    row.set_value(f"{cur_ver}, naprakész")
                    row.set_subtitle(f"Legutóbbi kiadás: {lver or cur_ver}, ellenőrizve: {when}")
        row.title.set_label(f"Pi5 Touch Home ({app_update.DEV_BRANCH} ág)" if dev_on else "Pi5 Touch Home")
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
            apt_n = int(st.get("apt") if st.get("apt") is not None else (st.get("total") or 0))
            tot = int(st.get("total") if st.get("total") is not None else apt_n)
            when = st.get("checked") or "?"
            if tot > 0:
                self.linux_row.set_value(f"{tot} csomag")
                self.linux_row.set_subtitle(f"{apt_n} apt csomag; ellenőrizve: {when}")
            else:
                self.linux_row.set_value("naprakész")
                self.linux_row.set_subtitle(f"Ellenőrizve: {when}")

        self.btn_check.set_sensitive(not self.checking and not self.running and not self.app_running)
        if not self._armed and not self.running:
            ds.set_button_text(self.btn_run, "Frissítés és újraindítás")
        self.btn_run.set_sensitive(
            not self.running and not self.checking and not self.app_running and tot > 0
            and not timer_on)
        if hasattr(self, "lx_reboot_cell"):
            self.lx_reboot_cell.set_visible(self._linux_reboot_prompt)
            if self._linux_reboot_prompt:
                self.btn_lx_rb_now.set_sensitive(not timer_on)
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
                self._say("Nincs elérhető frissítés")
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

    # --- Linux (apt) frissítés ---
    def check_now(self, silent=False):
        if self.checking or self.running:
            return
        self.checking = True
        if not silent:
            self._say("Linux-frissítések ellenőrzése (apt)…")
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

    def _stop_linux_poll(self):
        if getattr(self, "_linux_poll_src", 0):
            GLib.source_remove(self._linux_poll_src)
            self._linux_poll_src = 0

    def _start_linux_poll(self):
        if not getattr(self, "_linux_poll_src", 0):
            self._linux_poll_src = GLib.timeout_add_seconds(2, self._poll_linux_run)

    def _set_linux_progress(self, frac, text):
        if frac is not None:
            # Futás közben a sáv soha nem lép visszafelé
            if self.running and self._linux_prog_frac is not None:
                frac = max(frac, self._linux_prog_frac)
            self._linux_prog_frac = frac
        if text is not None:
            self._linux_prog_text = text
        self._prog_show("linux", frac, text)

    def _recover_linux_run(self, notify=True):
        """Induláskor / lap megnyitásakor visszaolvassa a háttérben futó vagy a launcher
        újraindulása közben befejeződött Linux-frissítés állapotát (update-run.json)."""
        if self.running and not getattr(self, "_linux_reattached", False):
            return False
        st = read_linux_run_state()
        if not st:
            return False
        state = st.get("state") or ""
        log_p = st.get("log") or UPD_LOG_FILE
        b_ts = boot_epoch()
        seen = read_seen_run()

        if state == "running":
            if is_linux_run_alive(st, boot_ts=b_ts):
                self.running = True
                self._linux_reattached = True
                pct = max(0, min(100, int(st.get("progress") or 5))) / 100.0
                msg = st.get("message") or "Linux-frissítés folyamatban…"
                self._set_linux_progress(pct, msg)
                self._say(f"{msg} (a háttérben fut)")
                self._start_linux_poll()
                self.refresh()
                return False
            started = int(st.get("started") or 0)
            # Áramszünet után (korábbi indításból maradt futás) is szólunk, de csak egyszer
            if started and (not b_ts or started >= b_ts - 5 or started != seen):
                prog_txt, say_txt = format_linux_error(
                    "A frissítés megszakadt. Indítsd el újra, és befejezi", log_p)
                self._set_linux_progress(None, prog_txt)
                self._say(say_txt)
                if notify and started != seen:
                    write_seen_run(started)
                    if hasattr(self.app, "show_toast"):
                        self.app.show_toast("Linux-frissítés megszakadt", "rendszer")
                self.refresh()
            return False

        finished = int(st.get("finished") or 0)
        if b_ts and finished and finished < b_ts:
            return False

        if state == "error":
            prog_txt, say_txt = format_linux_error(st.get("error") or "", log_p)
            self._set_linux_progress(None, prog_txt)
            self._say(say_txt)
            if notify and finished and finished != seen:
                write_seen_run(finished)
                if hasattr(self.app, "show_toast"):
                    self.app.show_toast("Linux-frissítés sikertelen", "rendszer")
            self.refresh()
            return False

        if state == "ok" and finished and finished != seen:
            self.state = read_updates_state() or {
                "apt": 0, "total": 0, "checked": "most", "epoch": int(time.time()),
            }
            self._linux_reboot_prompt = True
            self._set_linux_progress(1.0, "Frissítés kész – újraindítás szükséges")
            self._say("A Linux-frissítés befejeződött, indítsd újra a gépet.")
            if notify:
                write_seen_run(finished)
                if hasattr(self.app, "show_toast"):
                    self.app.show_toast("Linux-frissítés kész – újraindítás javasolt", "rendszer")
            self.refresh()
        return False

    def _poll_linux_run(self):
        """A háttérben (systemd-run egységben) futó Linux-frissítés állapotának követése."""
        st = read_linux_run_state()
        if not st:
            self._linux_poll_src = 0
            self.running = False
            self._linux_reattached = False
            self.refresh()
            return False
        state = st.get("state") or ""
        log_p = st.get("log") or UPD_LOG_FILE
        if state == "running":
            if is_linux_run_alive(st):
                pct = max(0, min(100, int(st.get("progress") or 5))) / 100.0
                msg = st.get("message") or "Linux-frissítés folyamatban…"
                self._set_linux_progress(pct, msg)
                self._say(msg)
                return True
            self._linux_poll_src = 0
            self._linux_reattached = False
            self._on_upgrade_done(2, f"A frissítő folyamat váratlanul leállt (napló: {log_p})")
            return False
        self._linux_poll_src = 0
        self._linux_reattached = False
        if state == "ok":
            self._on_upgrade_done(0, "")
        else:
            rc = int(st.get("rc") or 2)
            self._on_upgrade_done(rc, st.get("error") or "")
        return False

    def _do_reboot_after_linux(self):
        if getattr(self.app, "timer_end", None):
            self._say("Fut az időzítő: előbb állítsd le az újraindítás előtt")
            return
        self.app.do_reboot()

    def _dismiss_linux_reboot(self):
        self._linux_reboot_prompt = False
        self.refresh()

    def _start_upgrade(self):
        self._stop_linux_poll()
        self.running = True
        self._linux_reattached = False
        self._linux_reboot_prompt = False
        self._linux_run_started = int(time.time())
        self._linux_prog_frac = None
        if self.page is not None:
            self.btn_check.set_sensitive(False)
            self.btn_run.set_sensitive(False)
        self._set_linux_progress(0.05, "Frissítés indítása…")
        self._say("Linux-frissítés folyamatban, ne kapcsold ki a gépet…")

        def worker():
            st = {"last_err": ""}

            def on_line(ln):
                prog = parse_progress(ln)
                if prog:
                    GLib.idle_add(self._on_progress, *prog)
                elif ln:
                    st["last_err"] = ln[-240:]

            try:
                rc = stream_root_cmd(self.m.root_cmd("update", "run"), on_line, LINUX_UPDATE_LIMIT_SEC)
            except OSError as e:
                rc, st["last_err"] = 1, str(e)
            GLib.idle_add(self._on_upgrade_done, rc, st["last_err"])

        threading.Thread(target=worker, daemon=True).start()

    def _on_progress(self, frac, msg):
        self._set_linux_progress(frac, msg)
        self._say(msg)
        return False

    def _on_upgrade_done(self, rc, last_err):
        st = read_linux_run_state()
        log_p = (st or {}).get("log") or UPD_LOG_FILE
        run_min_ts = max(0, int(getattr(self, "_linux_run_started", 0) or 0) - 2)
        st_fin = int((st or {}).get("finished") or 0)
        st_from_this_run = bool(st and (run_min_ts == 0 or st_fin >= run_min_ts))

        # Ha a sudo / figyelő kapcsolat megszakadt vagy túllépte az időt, de a leválasztott
        # systemd egység még fut a háttérben: nem jelzünk hibát, hanem tovább követjük.
        if (rc is None or (rc != 0 and rc != 75)) and st:
            if st.get("state") == "running" and is_linux_run_alive(st):
                self.running = True
                self._linux_reattached = True
                pct = max(0, min(100, int(st.get("progress") or 5))) / 100.0
                msg = st.get("message") or "A frissítés a háttérben fut tovább…"
                self._set_linux_progress(pct, f"{msg} (háttérben fut)")
                self._say(f"A Linux-frissítés a háttérben fut tovább (napló: {log_p})")
                self._start_linux_poll()
                self.refresh()
                return False
            if st.get("state") == "ok" and st_from_this_run and st_fin > 0:
                rc = 0

        self.running = False
        self._linux_reattached = False
        if rc is None:
            self._set_linux_progress(None, f"Túl sokáig tart, a háttérben fut tovább\nNapló: {log_p}")
            self._say(f"A Linux-frissítés még fut a háttérben (napló: {log_p})")
            self.refresh()
            return False
        if rc != 0:
            if rc == 75:
                self._set_linux_progress(None, "Már fut egy frissítés")
                self._say("Már fut egy frissítés – várd meg a végét, utána próbáld újra.")
            else:
                err_src = last_err
                if st_from_this_run and st.get("state") == "error" and st.get("error"):
                    err_src = st["error"]
                if st_from_this_run and st_fin > 0:
                    write_seen_run(st_fin)
                prog_txt, say_txt = format_linux_error(err_src, log_p)
                self._set_linux_progress(None, prog_txt)
                self._say(say_txt)
            self.refresh()
            return False

        if st_from_this_run and st_fin > 0:
            write_seen_run(st_fin)
        self._set_linux_progress(1.0, None)
        self.state = read_updates_state() or {"apt": 0, "total": 0, "checked": "most",
                                              "epoch": int(time.time())}
        if getattr(self.app, "timer_end", None):
            self._set_linux_progress(None, "Kész, az újraindítás elhalasztva (fut az időzítő)")
            self._say("Frissítés kész! Fut az időzítő: indítsd újra kézzel, ha lejárt.")
            if hasattr(self.app, "show_toast"):
                self.app.show_toast("Frissítés kész", "rendszer")
            self.refresh()
            return False
        self._set_linux_progress(1.0, "Kész, a gép újraindul…")
        self._say("Kész, a gép újraindul…")
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Kész, a gép újraindul…", "rendszer")
        GLib.timeout_add_seconds(5, lambda: (self.app.do_reboot(), False)[1])
        return False
