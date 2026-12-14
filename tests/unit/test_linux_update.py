"""Linux apt-frissítő (1. kör: U5, U6, U7, U8) egységtesztek – GTK és Pi nélkül.

Ellenőrzi:
- pi5-touch-home-root update run: systemd-run izolált indítás, előtte dpkg --configure -a,
  teljes nem-interaktív környezet (DEBIAN_FRONTEND, DEBCONF_NONINTERACTIVE_SEEN,
  UCF_FORCE_CONFFOLD, NEEDRESTART_SUSPEND, NEEDRESTART_MODE), egységes DPkg::Lock::Timeout,
  valódi dpkg/apt hibaok kinyerése, zárellenőrzés (rc=75), dpkg fcntl-zár várakozás,
  valamint update-run.json állapotfájl.
- updates.py: stdin=DEVNULL és timeout-reaper a stream_root_cmd()-ben, valódi hiba +
  naplóútvonal formázása, launcher újraindulás és sudo megszakadás utáni állapot-visszaolvasás,
  és minden _on_upgrade_done() ágon False visszatérési érték.
"""
try:
    import fcntl
except ImportError:
    fcntl = None
import json
import os
import subprocess
import tempfile
import threading
import time
import types
import unittest

import _helpers
from _helpers import posix

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


def _write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class _FakeGLib:
    def __init__(self):
        self.next_id = 1
        self.timeouts = {}
        self.removed = []

    def timeout_add_seconds(self, secs, fn, *args):
        sid = self.next_id
        self.next_id += 1
        self.timeouts[sid] = (secs, fn, args)
        return sid

    def source_remove(self, sid):
        self.removed.append(sid)
        self.timeouts.pop(sid, None)
        return True

    def idle_add(self, fn, *args):
        fn(*args)
        return 1


def _load_updates(glib=None):
    fake_glib = glib or _FakeGLib()
    fake_app_upd = types.SimpleNamespace(read_cached_state=lambda: None, write_cached_state=lambda _s: None)
    names = [
        "UPDATES_FILE", "UPD_STATUS_FILE", "UPD_LOG_FILE", "UPD_SEEN_FILE",
        "CHECK_INTERVAL_SEC", "APP_UPDATE_LIMIT_SEC", "LINUX_UPDATE_LIMIT_SEC",
        "parse_progress", "_reap_later", "stream_root_cmd",
        "boot_epoch", "read_linux_run_state", "read_seen_run", "write_seen_run",
        "is_linux_run_alive", "format_linux_error", "read_updates_state",
        "UpdatesPanel",
    ]
    return _helpers.load_defs(
        "updates.py",
        names,
        extra={"GLib": fake_glib, "Gtk": None, "ds": None,
               "app_update": fake_app_upd, "pth_settings": None},
    )


@needs_bash
class TestRootLinuxUpdate(unittest.TestCase):
    def _make_sandbox(self, with_sysrun=True, apt_fail_log=None, lock_file=None,
                      apt_sleep_s=0.0, active_state="active"):
        base = _helpers.RootSandbox()
        self.addCleanup(base.cleanup)
        d = base.dir
        state = os.path.join(d, "state")
        bin_d = os.path.join(d, "mocks")
        os.makedirs(state, exist_ok=True)
        os.makedirs(bin_d, exist_ok=True)

        trace = os.path.join(d, "trace.log")
        env_dump = os.path.join(d, "env.log")
        sysrun_log = os.path.join(d, "sysrun.log")
        unit_active = os.path.join(d, "unit.active")
        lock_p = lock_file or os.path.join(d, "dpkg.lock")
        _write(lock_p, "")

        # Hamis dpkg
        _write(os.path.join(bin_d, "dpkg"), f"""#!/bin/sh
echo "dpkg $*" >> "{posix(trace)}"
printf 'DEBIAN_FRONTEND=%s\\nDEBCONF_NONINTERACTIVE_SEEN=%s\\nUCF_FORCE_CONFFOLD=%s\\nNEEDRESTART_SUSPEND=%s\\nNEEDRESTART_MODE=%s\\nLC_ALL=%s\\n' \\
  "$DEBIAN_FRONTEND" "$DEBCONF_NONINTERACTIVE_SEEN" "$UCF_FORCE_CONFFOLD" "$NEEDRESTART_SUSPEND" "$NEEDRESTART_MODE" "$LC_ALL" > "{posix(env_dump)}"
exit 0
""", 0o755)

        # Hamis apt-get
        fail_block = ""
        if apt_fail_log:
            fail_block = f"""
for a in "$@"; do
  if [ "$a" = "full-upgrade" ]; then
    cat <<'EOFLOG'
{apt_fail_log}
EOFLOG
    exit 100
  fi
done
"""
        sleep_block = ""
        if apt_sleep_s and apt_sleep_s > 0:
            sleep_block = f"""
for a in "$@"; do
  if [ "$a" = "full-upgrade" ]; then
    sleep {apt_sleep_s}
  fi
done
"""
        _write(os.path.join(bin_d, "apt-get"), f"""#!/bin/sh
echo "apt-get $*" >> "{posix(trace)}"
{sleep_block}{fail_block}
exit 0
""", 0o755)

        _write(os.path.join(bin_d, "apt"), """#!/bin/sh
echo "Listing..."
exit 0
""", 0o755)
        _write(os.path.join(bin_d, "snap"), f"""#!/bin/sh
echo "snap $*" >> "{posix(trace)}"
exit 0
""", 0o755)

        # Hamis systemctl (unit állapot: valós viselkedést utánozza, activating -> rc=3)
        _write(os.path.join(bin_d, "systemctl"), f"""#!/bin/sh
case "$1" in
  is-active)
    quiet=0
    for a in "$@"; do [ "$a" = "--quiet" ] || [ "$a" = "-q" ] && quiet=1; done
    if [ -f "{posix(unit_active)}" ]; then
      st="$(cat "{posix(unit_active)}" 2>/dev/null)"
      [ -n "$st" ] || st="active"
      [ "$quiet" = 0 ] && echo "$st"
      [ "$st" = "active" ] && exit 0 || exit 3
    fi
    [ "$quiet" = 0 ] && echo "inactive"
    exit 3
    ;;
  reset-failed) exit 0 ;;
esac
exit 0
""", 0o755)

        # Hamis systemd-run: háttérben futtatja a kapott parancsot (utolsó 3 arg: SELF update run-worker)
        if with_sysrun:
            _write(os.path.join(bin_d, "systemd-run"), f"""#!/bin/sh
echo "systemd-run $*" >> "{posix(sysrun_log)}"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --quiet|--collect|--no-block) shift ;;
    --unit=*|--description=*|--property=*) shift ;;
    *) break ;;
  esac
done
printf '%s\\n' "{active_state}" > "{posix(unit_active)}"
( "$@" </dev/null >/dev/null 2>&1; rm -f "{posix(unit_active)}" ) &
exit 0
""", 0o755)
            sysrun_bin = posix(os.path.join(bin_d, "systemd-run"))
        else:
            sysrun_bin = posix(os.path.join(bin_d, "no-such-systemd-run"))

        sb = _helpers.RootSandbox(
            subs={
                "STATE": posix(state),
                "APP_LOCK_FILE": posix(os.path.join(state, "update.lock")),
                "UPD_LOG": posix(os.path.join(state, "update-run.log")),
                "UPD_STATUS": posix(os.path.join(state, "update-run.json")),
                "SYSRUN": sysrun_bin,
                "SYSCTL": posix(os.path.join(bin_d, "systemctl")),
                "APT_GET_BIN": posix(os.path.join(bin_d, "apt-get")),
                "DPKG_BIN": posix(os.path.join(bin_d, "dpkg")),
                "APT_BIN": posix(os.path.join(bin_d, "apt")),
                "SNAP_BIN": posix(os.path.join(bin_d, "snap")),
                "DPKG_LOCK_FILES": f'"{posix(lock_p)}"',
            },
            raw=[("install -d -m 755", "mkdir -p")],
        )
        self.addCleanup(sb.cleanup)
        # SELF_BIN mutasson a homokozó futtatható szkriptjére
        os.chmod(sb.script, 0o755)
        txt = _read(sb.script).replace("SELF_BIN=/opt/pi5-touch-home/pi5-touch-home-root",
                                       f"SELF_BIN={posix(sb.script)}")
        _write(sb.script, txt, 0o755)
        return types.SimpleNamespace(
            sb=sb, state=state, trace=trace, env_dump=env_dump,
            sysrun_log=sysrun_log, status_json=os.path.join(state, "update-run.json"),
            upd_log=os.path.join(state, "update-run.log"), lock_p=lock_p,
        )

    def test_systemd_run_isolation_and_noninteractive_env(self):
        env = self._make_sandbox(with_sysrun=True)
        rc, out, err = env.sb.run("update", "run")
        self.assertEqual(rc, 0, f"stdout={out}\nstderr={err}")

        # 1. systemd-run izolált egységgel indult
        sr = _read(env.sysrun_log)
        self.assertIn("--unit=pi5-touch-home-linux-update.service", sr)
        self.assertIn("--collect", sr)
        self.assertIn("--no-block", sr)
        self.assertIn("--property=Type=exec", sr)
        self.assertIn("--property=TimeoutStartSec=infinity", sr)
        self.assertIn("--property=SendSIGHUP=no", sr)
        self.assertIn("--property=StandardInput=null", sr)
        self.assertIn("update run-worker", sr)

        # 2. Teljes nem-interaktív környezet (needrestart + ucf + debconf)
        env_txt = _read(env.env_dump)
        for kv in (
            "DEBIAN_FRONTEND=noninteractive",
            "DEBCONF_NONINTERACTIVE_SEEN=true",
            "UCF_FORCE_CONFFOLD=1",
            "NEEDRESTART_SUSPEND=1",
            "NEEDRESTART_MODE=l",
            "LC_ALL=C",
        ):
            self.assertIn(kv, env_txt)

        # 3. Sorrend és kapcsolók: dpkg --configure -a először, majd lock-timeout minden apt-get-en
        cmds = _read(env.trace).splitlines()
        self.assertGreaterEqual(len(cmds), 4, cmds)
        self.assertTrue(cmds[0].startswith("dpkg --configure -a --force-confdef --force-confold"), cmds[0])
        self.assertIn("DPkg::Lock::Timeout=300", cmds[1])
        self.assertIn("update", cmds[1])
        self.assertIn("DPkg::Lock::Timeout=300", cmds[2])
        self.assertIn("--force-confdef", cmds[2])
        self.assertIn("--force-confold", cmds[2])
        self.assertIn("full-upgrade", cmds[2])
        autoremove_cmds = [c for c in cmds if "autoremove" in c]
        self.assertTrue(autoremove_cmds and "DPkg::Lock::Timeout=300" in autoremove_cmds[0], cmds)

        # 4. Állapotfájl (update-run.json)
        st = json.loads(_read(env.status_json))
        self.assertEqual(st["state"], "ok")
        self.assertEqual(st["progress"], 100)
        self.assertEqual(st["rc"], 0)
        self.assertEqual(st["log"], posix(env.upd_log))
        self.assertGreater(st["finished"], 0)

    def test_real_dpkg_error_extracted_not_generic_subprocess_line(self):
        apt_err = "\n".join([
            "Setting up gdm3 (48.0-1) ...",
            "dpkg: error processing package gdm3 (--configure):",
            " installed gdm3 package post-installation script subprocess returned error exit status 1",
            "Errors were encountered while processing:",
            " gdm3",
            "E: Sub-process /usr/bin/dpkg returned an error code (1)",
        ])
        env = self._make_sandbox(with_sysrun=True, apt_fail_log=apt_err)
        rc, _out, err = env.sb.run("update", "run")
        self.assertEqual(rc, 2)
        self.assertIn("dpkg: error processing package gdm3 (--configure):", err)
        self.assertIn("post-installation script", err)
        self.assertIn(posix(env.upd_log), err)
        st = json.loads(_read(env.status_json))
        self.assertEqual(st["state"], "error")
        self.assertEqual(st["rc"], 2)
        self.assertIn("gdm3", st["error"])

    @unittest.skipUnless(fcntl, "fcntl csak POSIX-on")
    def test_fallback_without_systemd_run_and_waits_for_dpkg_lock(self):
        env = self._make_sandbox(with_sysrun=False)
        # Tartjuk a dpkg fcntl-zárat 1,2 mp-ig háttérszálból; a frissítőnek várnia kell rá
        fd = os.open(env.lock_p, os.O_RDWR)
        fcntl.lockf(fd, fcntl.LOCK_EX)

        def release():
            time.sleep(1.2)
            fcntl.lockf(fd, fcntl.LOCK_UN)
            os.close(fd)

        t = threading.Thread(target=release, daemon=True)
        t.start()
        t0 = time.monotonic()
        rc, out, err = env.sb.run("update", "run")
        elapsed = time.monotonic() - t0
        t.join(timeout=5)
        self.assertEqual(rc, 0, f"stdout={out}\nstderr={err}")
        self.assertGreaterEqual(elapsed, 1.0, "meg kellett várnia a dpkg fcntl-zár elengedését")
        self.assertIn("Várakozás a dpkg zár felszabadulására", _read(env.upd_log))

    @unittest.skipUnless(fcntl, "fcntl csak POSIX-on")
    def test_concurrent_lock_returns_75(self):
        env = self._make_sandbox(with_sysrun=False)
        lock_file = os.path.join(env.state, "update.lock")
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            rc, _out, err = env.sb.run("update", "run")
            self.assertEqual(rc, 75)
            self.assertIn("Már fut egy frissítés", err)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def test_activating_unit_with_slow_apt_succeeds_without_false_error(self):
        # Valós oneshot/activating viselkedés: systemctl is-active "activating"-ot ír és 3-assal lép ki,
        # miközben az apt-get > 3 mp-ig fut (tovább az IDLE_DEAD=3 küszöbnél).
        env = self._make_sandbox(with_sysrun=True, apt_sleep_s=3.6, active_state="activating")
        rc, out, err = env.sb.run("update", "run")
        self.assertEqual(rc, 0, f"stdout={out}\nstderr={err}")
        self.assertNotIn("váratlanul leállt", err)
        self.assertNotIn("váratlanul leállt", out)
        st = json.loads(_read(env.status_json))
        self.assertEqual(st["state"], "ok")
        self.assertEqual(st["rc"], 0)


class TestUpdatesPyRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-upd-py-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.glib = _FakeGLib()
        self.ns = _load_updates(self.glib)
        self.status_f = os.path.join(self.tmp, "update-run.json")
        self.seen_f = os.path.join(self.tmp, "seen")
        self.log_f = os.path.join(self.tmp, "update-run.log")
        self.updates_f = os.path.join(self.tmp, "updates.json")
        self.ns["UPD_STATUS_FILE"] = self.status_f
        self.ns["UPD_SEEN_FILE"] = self.seen_f
        self.ns["UPD_LOG_FILE"] = self.log_f
        self.ns["UPDATES_FILE"] = self.updates_f

    def _panel(self):
        UpdatesPanel = self.ns["UpdatesPanel"]
        p = UpdatesPanel.__new__(UpdatesPanel)
        p.said = []
        p.toasts = []
        p.progs = []
        p.rebooted = 0
        p.refreshed = 0
        p.page = None
        p.m = types.SimpleNamespace(SETTINGS={})
        p.app = types.SimpleNamespace(
            timer_end=None,
            show_toast=lambda msg, cat="": p.toasts.append((msg, cat)),
            do_reboot=lambda: setattr(p, "rebooted", p.rebooted + 1),
        )
        p.say = p.said.append
        p.running = False
        p.checking = False
        p.app_running = False
        p._linux_reboot_prompt = False
        p._linux_poll_src = 0
        p._linux_reattached = False
        p._linux_run_started = 0
        p._linux_prog_frac = None
        p._linux_prog_text = ""
        p._prog_show = lambda which, frac, txt: p.progs.append((which, frac, txt))
        p.refresh = lambda: setattr(p, "refreshed", p.refreshed + 1)
        return p

    def test_stream_root_cmd_uses_devnull_stdin_and_reaps_timeout(self):
        # Ha a gyermek stdin-ről olvas, DEVNULL miatt azonnal EOF-ot kap és nem akad el
        lines = []
        rc = self.ns["stream_root_cmd"](["sh", "-c", "read x || echo EOF_OK; exit 0"], lines.append, 5)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, ["EOF_OK"])

        # Timeout esetén None-nal tér vissza, és a háttér-reaper learatja a kilépő gyermeket
        t0 = time.monotonic()
        rc = self.ns["stream_root_cmd"](["sh", "-c", "sleep 0.6"], lambda _l: None, 0.2)
        self.assertIsNone(rc)
        self.assertLess(time.monotonic() - t0, 1.5)

    def test_format_linux_error_deduplicates_log_path(self):
        p_txt, s_txt = self.ns["format_linux_error"](
            f"apt-get full-upgrade hiba: dpkg error (napló: {self.log_f})", self.log_f)
        self.assertEqual(p_txt.count(self.log_f), 1)
        self.assertEqual(s_txt.count(self.log_f), 1)
        self.assertIn("dpkg error", p_txt)
        self.assertIn(f"Napló: {self.log_f}", p_txt)

    def test_recover_running_update_after_launcher_restart(self):
        now = int(time.time())
        _write(self.status_f, json.dumps({
            "state": "running", "progress": 30, "message": "Linux csomagok telepítése (apt)…",
            "rc": None, "error": "", "log": self.log_f, "started": now, "finished": 0,
            "pid": 0, "unit": "pi5-touch-home-linux-update.service",
        }))
        self.ns["is_linux_run_alive"] = lambda _st, boot_ts=None: True
        p = self._panel()
        self.assertFalse(p._recover_linux_run())
        self.assertTrue(p.running)
        self.assertTrue(p._linux_reattached)
        self.assertGreater(p._linux_poll_src, 0)
        self.assertEqual(p._linux_prog_frac, 0.3)

    def test_recover_error_from_current_boot_shows_real_error_and_log(self):
        now = int(time.time())
        _write(self.status_f, json.dumps({
            "state": "error", "progress": 30, "message": "hiba",
            "rc": 2, "error": "dpkg: error processing package locales",
            "log": self.log_f, "started": now - 10, "finished": now,
            "pid": 0, "unit": "pi5-touch-home-linux-update.service",
        }))
        self.ns["boot_epoch"] = lambda: float(now - 600)
        p = self._panel()
        self.assertFalse(p._recover_linux_run())
        self.assertIn("dpkg: error processing package locales", p._linux_prog_text)
        self.assertIn(self.log_f, p._linux_prog_text)
        self.assertEqual(len(p.toasts), 1)
        # Második induláskor már nem küld újabb toastot, de a hiba látható marad
        p2 = self._panel()
        p2._recover_linux_run()
        self.assertEqual(len(p2.toasts), 0)
        self.assertIn("locales", p2._linux_prog_text)

    def test_recover_ok_from_current_boot_prompts_reboot_and_ignores_preboot(self):
        now = int(time.time())
        _write(self.status_f, json.dumps({
            "state": "ok", "progress": 100, "message": "Frissítés kész",
            "rc": 0, "error": "", "log": self.log_f,
            "started": now - 50, "finished": now, "pid": 0, "unit": "",
        }))
        # Előző bootból származó állapot figyelmen kívül hagyása
        self.ns["boot_epoch"] = lambda: float(now + 10)
        p_old = self._panel()
        p_old._recover_linux_run()
        self.assertFalse(p_old._linux_reboot_prompt)
        self.assertEqual(len(p_old.toasts), 0)

        # Jelenlegi bootból származó siker → újraindítás-kérés + toast
        self.ns["boot_epoch"] = lambda: float(now - 600)
        p = self._panel()
        p._recover_linux_run()
        self.assertTrue(p._linux_reboot_prompt)
        self.assertEqual(len(p.toasts), 1)
        self.assertEqual(p.rebooted, 0, "visszatéréskor nem indít újra kérdés nélkül")

    def test_sudo_disconnect_switches_to_background_poll_and_returns_false(self):
        now = int(time.time())
        _write(self.status_f, json.dumps({
            "state": "running", "progress": 30, "message": "Linux csomagok telepítése (apt)…",
            "rc": None, "error": "", "log": self.log_f,
            "started": now, "finished": 0, "pid": 0, "unit": "pi5-touch-home-linux-update.service",
        }))
        self.ns["is_linux_run_alive"] = lambda _st, boot_ts=None: True
        p = self._panel()
        p.running = True
        p._linux_run_started = now
        # A sudo / figyelő SIGTERM-mel elszáll (-15), de a systemd egység még él
        res = p._on_upgrade_done(-15, "")
        self.assertIs(res, False)
        self.assertTrue(p.running)
        self.assertGreater(p._linux_poll_src, 0)
        self.assertNotIn("Frissítés sikertelen", p._linux_prog_text)

    def test_on_upgrade_done_returns_false_on_all_branches(self):
        p = self._panel()
        self.assertIs(p._on_upgrade_done(None, ""), False)
        self.assertIs(p._on_upgrade_done(75, ""), False)
        self.assertIs(p._on_upgrade_done(2, "apt hiba"), False)
        self.assertIn("apt hiba", p._linux_prog_text)
        self.assertIn(self.log_f, p._linux_prog_text)
        p.app.timer_end = time.time() + 60
        self.assertIs(p._on_upgrade_done(0, ""), False)

    def test_is_linux_run_alive_accepts_activating_with_rc3(self):
        now = int(time.time())
        st = {"state": "running", "started": now - 10, "unit": "pi5-touch-home-linux-update.service", "pid": 0}
        orig_run = self.ns["subprocess"].run
        try:
            self.ns["subprocess"].run = lambda *a, **kw: types.SimpleNamespace(returncode=3, stdout="activating\n")
            self.assertTrue(self.ns["is_linux_run_alive"](st, boot_ts=float(now - 600)))
            self.ns["subprocess"].run = lambda *a, **kw: types.SimpleNamespace(returncode=3, stdout="inactive\n")
            self.assertFalse(self.ns["is_linux_run_alive"](st, boot_ts=float(now - 600)))
        finally:
            self.ns["subprocess"].run = orig_run
        p.app.timer_end = None
        self.assertIs(p._on_upgrade_done(0, ""), False)

    def test_is_linux_run_alive_accepts_activating_with_rc3(self):
        now = int(time.time())
        st = {"state": "running", "started": now - 10, "unit": "pi5-touch-home-linux-update.service", "pid": 0}
        orig_run = self.ns["subprocess"].run
        try:
            self.ns["subprocess"].run = lambda *a, **kw: types.SimpleNamespace(returncode=3, stdout="activating\n")
            self.assertTrue(self.ns["is_linux_run_alive"](st, boot_ts=float(now - 600)))
            self.ns["subprocess"].run = lambda *a, **kw: types.SimpleNamespace(returncode=3, stdout="inactive\n")
            self.assertFalse(self.ns["is_linux_run_alive"](st, boot_ts=float(now - 600)))
        finally:
            self.ns["subprocess"].run = orig_run


if __name__ == "__main__":
    unittest.main()
