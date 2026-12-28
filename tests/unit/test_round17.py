"""17. kör egységtesztjei: frissítési sáv, szűk Kezdőlap, névelő, megmaradó napló,
látható felbontás-kérdés, billentyűzet animáció nélkül, valós memóriaadat."""
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock

import _helpers
import test_linux_update as tlu
from _helpers import posix
from test_wifi_powersave import _extract_fn

import app_switcher
import ask_layer
import design
import event_log
import osk_proxy

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _bash(script, env=None):
    return subprocess.run([_helpers.find_bash(), "-c", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=dict(os.environ, **(env or {})))


@needs_bash
class TestAptProgress(unittest.TestCase):
    """1. pont: a sáv az apt valódi állapotsorait követi."""

    _make_sandbox = tlu.TestRootLinuxUpdate._make_sandbox
    ROOT = os.path.join(_helpers.SRC, "pi5-touch-home-root")

    def _parse(self, text):
        d = tempfile.mkdtemp(prefix="pth-apt-")
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "st")
        _write(p, text)
        r = _bash(_extract_fn(self.ROOT, "apt_status_progress") + f"\napt_status_progress '{posix(p)}'\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_status_lines_are_mapped(self):
        self.assertEqual(self._parse("dlstatus:1:0.0:Retrieving file 1 of 4\ndlstatus:2:50.0:Retrieving file 2 of 4\n"),
                         "30 Csomagok letöltése (2/4)… 50%")
        self.assertEqual(self._parse("dlstatus:4:100.0:x\npmstatus:libc6:arm64:50.0:Installing libc6 (arm64)\n"),
                         "66 Csomagok telepítése… 50%")
        self.assertEqual(self._parse("pmstatus:dpkg-exec:0.0000:Running dpkg\n"), "45 Csomagok telepítése… 0%")
        self.assertEqual(self._parse(""), "")
        self.assertEqual(self._parse("valami más\n"), "")

    @_helpers.posix_only("a Git Bashben nincs flock")
    def test_worker_follows_apt_and_never_goes_back(self):
        env = self._make_sandbox(with_sysrun=False)
        apt = os.path.join(env.sb.dir, "apt-get")
        _write(apt, """#!/bin/sh
for a in "$@"; do [ "$a" = full-upgrade ] && go=1; done
[ -n "$go" ] || exit 0
case " $* " in *" APT::Status-Fd=8 "*) ;; *) exit 7 ;; esac
step() { echo "$1" >&8; sleep 0.45; }
step "dlstatus:1:50.0:Retrieving file 1 of 2"
step "dlstatus:2:100.0:Retrieving file 2 of 2"
step "pmstatus:proba:60.0:Installing proba (all)"
step "pmstatus:proba:20.0:Configuring proba (all)"
step "pmstatus:proba:100.0:Installed proba (all)"
""")
        os.chmod(apt, 0o755)
        with open(env.sb.script, encoding="utf-8") as f:
            txt = f.read()
        lines = []
        for ln in txt.split("\n"):
            if ln.startswith("APT_GET_BIN="):
                ln = f"APT_GET_BIN={posix(apt)}"
            elif ln.startswith("UPD_POLL_S="):
                ln = "UPD_POLL_S=0.1"
            lines.append(ln)
        _write(env.sb.script, "\n".join(lines))
        os.chmod(env.sb.script, 0o755)
        rc, out, err = env.sb.run("update", "run-worker")
        self.assertEqual(rc, 0, f"{out}\n{err}")
        prog = [ln.split(" ", 2) for ln in out.splitlines() if ln.startswith("PROGRESS ")]
        pcts = [int(p[1]) for p in prog]
        self.assertEqual(pcts, sorted(pcts))
        self.assertIn(["PROGRESS", "30", "Csomagok letöltése (1/2)… 50%"], prog)
        self.assertTrue(any(p[2].startswith("Csomagok telepítése…") and 45 < int(p[1]) < 90 for p in prog), prog)
        self.assertEqual(pcts[-1], 100)
        with open(env.status_json, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["state"], "ok")
        self.assertFalse(os.path.exists(os.path.join(env.state, "update-apt-status")))


class TestPanelProgress(unittest.TestCase):
    setUp = tlu.TestUpdatesPyRecovery.setUp
    _panel = tlu.TestUpdatesPyRecovery._panel

    def test_bar_never_goes_back_and_end_is_visible(self):
        p = self._panel()
        p.running = True
        p._on_progress(0.6, "Csomagok telepítése… 30%")
        p._on_progress(0.2, "Csomagok letöltése…")
        self.assertEqual(p._linux_prog_frac, 0.6)
        p._on_upgrade_done(0, "")
        self.assertEqual(p.progs[-1], ("linux", 1.0, "Kész, a gép újraindul…"))
        self.assertEqual(p.toasts[-1][0], "Kész, a gép újraindul…")
        self.assertEqual(p.rebooted, 0)
        for _s, fn, a in list(self.glib.timeouts.values()):
            fn(*a)
        self.assertEqual(p.rebooted, 1)


class TestTightHome(unittest.TestCase):
    def test_only_big_ui_is_tight(self):
        t = design.home_is_tight
        self.assertTrue(t(1280, 720, 1280 / 1920 * 1.25))
        self.assertTrue(t(1280, 720, 1280 / 1920 * 1.15))
        self.assertFalse(t(1280, 720, 0.6667))
        self.assertFalse(t(1920, 1080, 1.0))
        self.assertFalse(t(1920, 1080, 1.1))
        self.assertTrue(t(1920, 1080, 1.2), "Extra nagynál 1080p-n is elférjen a dokk")
        self.assertFalse(t(0, 0, 1.0))


class TestArticle(unittest.TestCase):
    def test_article(self):
        art = _helpers.load_defs("tiles.py", ["hu_article"])["hu_article"]
        for n in ("Instagram", "instagram", "Üzenetek", "őrség", "Óra", "édes", " Asana", "„Edge”", "Űrhajó"):
            self.assertEqual(art(n), "Az", n)
        for n in ("YouTube", "Spotify", "zene", "9GAG", "", None):
            self.assertEqual(art(n), "A", n)


@needs_bash
class TestPersistentJournal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-jd-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = os.path.join(self.tmp, "etc", "journald.conf.d")
        self.conf = os.path.join(self.dir, "zz-pi5-touch-home-persistent.conf")
        self.log = os.path.join(self.tmp, "calls")

    def test_config_writes_dropin_last_in_order_and_restarts_once(self):
        cfg = os.path.join(_helpers.REPO, "config.sh")
        stubs = "".join(f'{n}() {{ echo "{n} $*" >> "{posix(self.log)}"; }}\n' for n in ("systemctl", "journalctl"))
        r = _bash("set -euo pipefail\n" + stubs + _extract_fn(cfg, "put_file") + _extract_fn(cfg, "configure_journal")
                  + f'configure_journal "{posix(self.dir)}"\n' * 2)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.conf, encoding="utf-8") as f:
            txt = f.read()
        for ln in ("[Journal]", "Storage=persistent", "SystemMaxUse=200M", "MaxRetentionSec=1month"):
            self.assertIn(ln + "\n", txt)
        names = sorted([os.path.basename(self.conf), "40-rpi-volatile-storage.conf", "syslog.conf"])
        self.assertEqual(names[-1], os.path.basename(self.conf))
        with open(self.log, encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines(),
                             ["systemctl restart systemd-journald.service", "journalctl --flush"])

    def _check(self, storage):
        fn = _extract_fn(os.path.join(_helpers.SRC, "pi5-touch-home-check"), "check_journal")
        body = "".join(f"echo Storage={s}; " for s in storage)
        return _bash('ok() { echo "OK $*"; }\nerr() { echo "ERR $*"; }\nwarn() { echo "WARN $*"; }\n'
                     f"systemd-analyze() {{ {body} true; }}\n" + fn + f'check_journal "{posix(self.dir)}"\n').stdout

    def test_check_uses_effective_value(self):
        self.assertIn("ERR Hiányzik", self._check(["volatile"]))
        _write(self.conf, "[Journal]\nStorage=persistent\n")
        self.assertTrue(self._check(["volatile", "persistent"]).startswith("OK "))
        self.assertIn("ERR Más beállítás", self._check(["persistent", "volatile"]))

    def test_uninstall_removes_only_our_file(self):
        with open(os.path.join(_helpers.SRC, "pi5-touch-home-uninstall"), encoding="utf-8") as f:
            txt = f.read()
        start = txt.index("if [ -f /etc/systemd/journald.conf.d/zz-pi5")
        block = txt[start:txt.index("\nfi\n", start) + 4].replace("/etc/systemd/journald.conf.d", posix(self.dir))
        _write(self.conf, "x")
        other = os.path.join(self.dir, "mas.conf")
        _write(other, "x")
        r = _bash("set -e\nsystemctl() { :; }\n" + block)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.conf))
        self.assertTrue(os.path.exists(other))

    def test_previous_boot_errors_are_included_and_masked(self):
        calls = []

        def run(cmd, timeout=0):
            calls.append(cmd)
            return 0, "kernel: hiba\nsshd: user jozsi from 93.184.216.34 mac 00:11:22:33:44:55 password=titok\n", ""

        txt = event_log.previous_boot_errors("jozsi", run_fn=run)
        self.assertIn("kernel: hiba", txt)
        for secret in ("jozsi", "93.184.216.34", "00:11:22:33:44:55", "titok"):
            self.assertNotIn(secret, txt)
        for c in calls:
            self.assertEqual(c[c.index("-b") + 1], "-1")
            self.assertIn("--no-hostname", c)
        self.assertIn("nincs mentett", event_log.previous_boot_errors("", run_fn=lambda *_a, **_k: (1, "", "")))


class TestAskLayer(unittest.TestCase):
    """5. pont: a kérdés a legfelső rétegben van, és később megjelenő takaróréteg fölé is visszakerül."""

    def _win(self, ns, mapped=True):
        w = mock.Mock()
        w.get_mapped.return_value = mapped
        w.ns = ns
        return w

    def setUp(self):
        self.ls = mock.Mock()
        self.ls.is_layer_window.side_effect = lambda w: True
        self.ls.get_layer.side_effect = lambda w: self.ls.Layer.OVERLAY
        self.ls.get_namespace.side_effect = lambda w: w.ns
        self.windows = []
        self.gtk = mock.Mock()
        self.supported = True
        ds = types.SimpleNamespace(layer_shell_supported=lambda _ls: self.supported)
        for name, val in (("LS", self.ls), ("Gtk", self.gtk), ("pth_ds", ds)):
            p = mock.patch.object(ask_layer, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.layer = ask_layer.AskLayer(types.SimpleNamespace(get_windows=lambda: self.windows), "light")

    def test_overlay_above_everything_and_closes(self):
        self.assertTrue(self.layer.show("tartalom"))
        win = self.gtk.Window.return_value
        self.ls.set_layer.assert_called_once_with(win, self.ls.Layer.OVERLAY)
        self.ls.set_exclusive_zone.assert_called_once_with(win, -1)
        self.assertEqual(self.ls.set_anchor.call_count, 4)
        win.set_child.assert_called_once_with("tartalom")
        self.layer.close()
        win.destroy.assert_called_once()

    def test_raised_again_only_for_new_covering_layer(self):
        self.layer.show("x")
        win = self.gtk.Window.return_value
        win.set_visible.reset_mock()
        self.assertFalse(self.layer.keep_on_top())
        self.windows.append(self._win("pi5-touch-home-toast"))
        self.assertFalse(self.layer.keep_on_top())
        self.windows.append(self._win("pi5-touch-home-splash"))
        self.assertTrue(self.layer.keep_on_top())
        self.assertEqual(win.set_visible.call_args_list, [mock.call(False), mock.call(True)])
        self.assertFalse(self.layer.keep_on_top())

    def test_falls_back_without_layer_shell(self):
        self.supported = False
        self.assertFalse(self.layer.show("x"))
        self.assertFalse(self.layer.keep_on_top())


class TestOskNoAnimation(unittest.TestCase):
    """6. pont: kikapcsolt animációnál is visszakapja az ablak a teljes méretét."""

    def test_window_restored_without_animations(self):
        sent = []
        top = mock.Mock()
        top.list_windows.return_value = [{"app_id": "chromium", "active": True, "minimized": False,
                                          "fullscreen": False, "maximized": False}]
        top.query_toplevel_size.return_value = (1280, 280)
        s = osk_proxy.SqueekboardProxySession(mock.Mock(), mock.Mock(), mock.Mock())
        s.state, s.last_frame, s.kb_h, s.active_ls_id = "OPEN", (1280, 304, 5120, 0, b""), 304, 40
        top.set_window_maximized.side_effect = lambda w: sent.append(w["app_id"])
        s.avoider.shrunk_app_id, s.avoider.orig_w, s.avoider.orig_h = "chromium", 1280, 620
        pkt = osk_proxy.wl_msg(40, osk_proxy.LAYER_SURFACE_DESTROY)
        with mock.patch.object(osk_proxy, "pth_toplevels", top), \
             mock.patch.object(osk_proxy, "splitter_running", return_value=False), \
             mock.patch.object(osk_proxy, "animations_enabled", return_value=False), \
             mock.patch.object(osk_proxy, "_recv_wl", return_value=(pkt, [])), \
             mock.patch.object(osk_proxy, "_send_wl"):
            s.handle_client()
            self.assertEqual(s.state, "IDLE")
            self.assertTrue(s.avoider.restore_done_ev.wait(2.0))
        self.assertIn("chromium", sent)
        self.assertIsNone(s.avoider.shrunk_app_id)


class TestSwitcherMemory(unittest.TestCase):
    """7. pont: a közös memória egyszer számít; a nem olvasható PSS becslés, nem néma nulla."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="pth-proc-")
        self.addCleanup(shutil.rmtree, self.root, True)
        p = mock.patch.object(app_switcher, "_page_kb", return_value=4)
        p.start()
        self.addCleanup(p.stop)

    def _proc(self, pid, ppid, rss_mb, shared_mb, pss_mb=None, pss_file_mb=0):
        d = os.path.join(self.root, str(pid))
        rest = ["S", str(ppid)] + ["0"] * 19 + [str(rss_mb * 256)] + ["0"] * 5
        _write(os.path.join(d, "stat"), f"{pid} (chromium) " + " ".join(rest) + "\n")
        _write(os.path.join(d, "cmdline"), "/usr/lib/chromium/chromium\0")
        _write(os.path.join(d, "statm"), f"999999 {rss_mb * 256} {shared_mb * 256} 0 0 0 0\n")
        if pss_mb is not None:
            _write(os.path.join(d, "smaps_rollup"),
                   f"0-1 ---p 00000000 00:00 0 [rollup]\nRss: {rss_mb * 1024} kB\nPss: {pss_mb * 1024} kB\n"
                   f"Pss_Anon: 1 kB\nPss_File: {pss_file_mb * 1024} kB\nPss_Shmem: 0 kB\n")

    def test_all_pss_is_exact(self):
        for i in range(8):
            self._proc(10 + i, 1 if not i else 10, 106, 100, pss_mb=12, pss_file_mb=6)
        mb, approx = app_switcher.app_memory("chromium", self.root)
        self.assertAlmostEqual(mb, 96, delta=0.1)
        self.assertFalse(approx)
        self.assertEqual(app_switcher.fmt_mem(mb, approx), "96 MB")

    def test_unreadable_processes_are_estimated_with_shared_once(self):
        for i in range(8):
            self._proc(10 + i, 1 if not i else 10, 106, 100)
        mb, approx = app_switcher.app_memory("chromium", self.root)
        self.assertAlmostEqual(mb, 8 * 6 + 100, delta=0.1)
        self.assertTrue(approx)
        self.assertEqual(app_switcher.fmt_mem(mb, approx), "kb. 148 MB")
        self.assertEqual(app_switcher.fmt_mem(1536, True), "kb. 1,5 GB")

    def test_mixed_does_not_count_shared_twice(self):
        self._proc(10, 1, 106, 100, pss_mb=46, pss_file_mb=40)
        self._proc(11, 10, 106, 100)
        mb, approx = app_switcher.app_memory("chromium", self.root)
        self.assertAlmostEqual(mb, 46 + 6 + 60, delta=0.1)
        self.assertTrue(approx)

    def test_snapshot_marks_estimate(self):
        self._proc(10, 1, 50, 20)
        mi = os.path.join(self.root, "meminfo")
        _write(mi, "MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\n")
        wins = [{"id": "1", "app_id": "chromium", "title": "x", "active": True, "minimized": False}]
        _ram, ent = app_switcher.collect_switcher_snapshot({"tiles": []}, lambda: wins, self.root, mi)
        self.assertAlmostEqual(ent[0]["mem_mb"], 50, delta=0.1)
        self.assertTrue(ent[0]["mem_approx"])


if __name__ == "__main__":
    unittest.main()
