"""VNC figyelő (vnc_guard.py) és állapotellenőrzés egységtesztek."""
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import _helpers  # noqa: E402
import vnc_guard  # noqa: E402

ROOT = _helpers.REPO
SRC = _helpers.SRC

BASH = _helpers.find_bash()


class _FakeProc:
    def __init__(self, pid=1234):
        self.pid = pid
        self.rc = None
        self.terminated = False

    def poll(self):
        return self.rc


class TestVncSupervisor(unittest.TestCase):
    def setUp(self):
        self.t = 100.0
        self.enabled = True
        self.ssh = True
        self.probe_ok = True
        self.sess_ok = True
        self.procs = []
        self.stops = []
        self.logs = []

    def _spawn(self):
        p = _FakeProc(pid=2000 + len(self.procs))
        self.procs.append(p)
        return p

    def _stop(self, proc=None):
        self.stops.append(proc)
        if proc is not None and proc.rc is None:
            proc.terminated = True
            proc.rc = -15

    def _sup(self):
        return vnc_guard.VncSupervisor(
            is_enabled_fn=lambda: self.enabled,
            is_ssh_fn=lambda: self.ssh,
            probe_fn=lambda: self.probe_ok,
            find_pids_fn=lambda: [],
            spawn_fn=self._spawn,
            stop_fn=self._stop,
            session_alive_fn=lambda: self.sess_ok,
            now_fn=lambda: self.t,
            log_fn=self.logs.append,
            start_grace_s=4.0,
            probe_interval_s=20.0,
            fail_threshold=2,
        )

    def test_waits_for_ssh_then_starts_and_stops_on_disable(self):
        self.ssh = False
        sup = self._sup()
        self.assertEqual(sup.step(), "stopped")
        self.assertEqual(len(self.procs), 0)
        # Ismételt várakozásnál nem szemeteli tele a naplót
        self.assertEqual(sup.step(), "stopped")
        self.assertEqual(len(self.logs), 1)

        # SSH elindul -> azonnal indítja a wayvnc-t
        self.ssh = True
        self.assertEqual(sup.step(), "started")
        self.assertEqual(len(self.procs), 1)

        # Kikapcsoláskor leállítja
        self.enabled = False
        self.assertEqual(sup.step(), "stopped")
        self.assertEqual(len(self.stops), 1)
        self.assertTrue(self.procs[0].terminated)

    def test_restarts_after_crash_with_backoff_and_resets_after_stable_uptime(self):
        sup = self._sup()
        self.assertEqual(sup.step(), "started")
        self.assertEqual(len(self.procs), 1)

        # 5 mp után meghal
        self.t += 5.0
        self.procs[0].rc = 1
        self.assertEqual(sup.step(), "backoff")
        # Backoff (1 mp) alatt nem indít újra azonnal, utána igen
        self.t += 1.1
        self.assertEqual(sup.step(), "started")
        self.assertEqual(len(self.procs), 2)

        # Rövid időn belül újra meghal -> nő a várakozás (2 mp)
        self.t += 3.0
        self.procs[1].rc = 1
        self.assertEqual(sup.step(), "backoff")
        self.t += 1.5
        self.assertEqual(sup.step(), "backoff")
        self.t += 0.6
        self.assertEqual(sup.step(), "started")
        self.assertEqual(len(self.procs), 3)

        # Ha >= 30 mp-ig egészséges, a streak nullázódik
        self.t += 35.0
        self.assertEqual(sup.step(), "healthy")
        self.assertEqual(sup._crash_streak, 0)

    def test_detects_hung_wayvnc_after_two_failed_probes_and_restarts(self):
        sup = self._sup()
        self.assertEqual(sup.step(), "started")
        self.t += 5.0
        self.assertEqual(sup.step(), "healthy")

        # Következő próba 20 mp múlva: beragadt (folyamat él, de nem válaszol)
        self.t += 21.0
        self.probe_ok = False
        self.assertEqual(sup.step(), "probe_retry")
        self.assertEqual(len(self.stops), 0)

        # Második sikertelen próba után leállítja, majd újraindítja
        self.t += 2.0
        self.assertEqual(sup.step(), "restarted_hung")
        self.assertEqual(len(self.stops), 1)
        self.t += 1.5
        self.probe_ok = True
        self.assertEqual(sup.step(), "started")
        self.assertEqual(len(self.procs), 2)

    def test_idle_throttling_and_mtime_and_proc_net_tcp(self):
        self.assertGreaterEqual(vnc_guard.PROBE_INTERVAL_S, 120.0)
        self.assertGreaterEqual(vnc_guard.SSH_CHECK_INTERVAL_S, 30.0)
        self.assertGreaterEqual(vnc_guard.STOPPED_PGREP_INTERVAL_S, 60.0)

        ssh_calls = []
        pids_calls = []
        en_flag = [False]
        sup = vnc_guard.VncSupervisor(
            is_enabled_fn=lambda: en_flag[0],
            is_ssh_fn=lambda: (ssh_calls.append(1), True)[1],
            probe_fn=lambda: True,
            find_pids_fn=lambda: (pids_calls.append(1), [])[1],
            spawn_fn=self._spawn,
            stop_fn=self._stop,
            session_alive_fn=lambda: True,
            now_fn=lambda: self.t,
            log_fn=self.logs.append,
            ssh_check_interval_s=30.0,
            stopped_pgrep_interval_s=60.0,
        )
        # VNC kikapcsolva: is_ssh nem fut, find_pids csak egyszer fut az átmenetnél
        self.assertEqual(sup.step(), "stopped")
        self.assertEqual(sup.step(), "stopped")
        self.t += 15.0
        self.assertEqual(sup.step(), "stopped")
        self.assertEqual(len(ssh_calls), 0)
        self.assertEqual(len(pids_calls), 1)
        self.t += 61.0
        self.assertEqual(sup.step(), "stopped")
        self.assertEqual(len(pids_calls), 2)

        # VNC bekapcsolva: is_ssh 30 mp-ig cache-elt, force_refresh azonnal frissít
        en_flag[0] = True
        self.assertEqual(sup.step(), "started")
        self.assertEqual(len(ssh_calls), 1)
        self.t += 10.0
        sup.step()
        self.assertEqual(len(ssh_calls), 1)
        sup.step(force_refresh=True)
        self.assertEqual(len(ssh_calls), 2)

        # is_port_listening /proc/net/tcp formátum ellenőrzés
        with tempfile.TemporaryDirectory() as td:
            tcp_p = os.path.join(td, "tcp")
            with open(tcp_p, "w", encoding="utf-8") as f:
                f.write("  sl  local_address rem_address   st\n")
                f.write("   0: 0100007F:170C 00000000:0000 0A\n")
            self.assertTrue(vnc_guard.is_port_listening("127.0.0.1", 5900, tcp_path=tcp_p))
            self.assertFalse(vnc_guard.is_port_listening("127.0.0.1", 5901, tcp_path=tcp_p))

            # is_vnc_enabled mtime-cache: második hívás ugyanazzal a stat-tal nem olvas újra
            cfg_p = os.path.join(td, "settings.json")
            with open(cfg_p, "w", encoding="utf-8") as f:
                f.write('{"vnc": {"enabled": false}}\n')
            load_calls = []
            orig_load = vnc_guard.pth_settings.load
            try:
                vnc_guard.pth_settings.load = lambda p=None: (load_calls.append(p), orig_load(p))[1]
                self.assertFalse(vnc_guard.is_vnc_enabled(cfg_p))
                self.assertFalse(vnc_guard.is_vnc_enabled(cfg_p))
                self.assertEqual(len(load_calls), 1)
            finally:
                vnc_guard.pth_settings.load = orig_load

    def test_session_exit_stops_child(self):
        sup = self._sup()
        self.assertEqual(sup.step(), "started")
        self.sess_ok = False
        self.assertEqual(sup.step(), "exit")
        self.assertTrue(self.procs[0].terminated)


class TestProbeRfb(unittest.TestCase):
    def test_probe_rfb_banner_hung_and_closed(self):
        # 1) Valódi RFB banner
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        port = srv.getsockname()[1]

        def serve_ok():
            conn, _ = srv.accept()
            conn.sendall(b"RFB 003.008\n")
            conn.close()

        th = threading.Thread(target=serve_ok, daemon=True)
        th.start()
        self.assertTrue(vnc_guard.probe_rfb("127.0.0.1", port, timeout=1.0))
        th.join(timeout=1.0)

        # 2) Elfogadja a TCP-t, de beragad (nem küld RFB bannert) -> timeout False
        hold = []

        def serve_hung():
            conn, _ = srv.accept()
            hold.append(conn)

        th2 = threading.Thread(target=serve_hung, daemon=True)
        th2.start()
        self.assertFalse(vnc_guard.probe_rfb("127.0.0.1", port, timeout=0.25))
        th2.join(timeout=1.0)
        for c in hold:
            c.close()
        srv.close()

        # 3) Zárt port -> False
        self.assertFalse(vnc_guard.probe_rfb("127.0.0.1", port, timeout=0.25))


class TestVncCheckAndInstallWiring(unittest.TestCase):
    def test_config_uninstall_post_update_and_check_references(self):
        with open(os.path.join(ROOT, "config.sh"), encoding="utf-8") as f:
            cfg = f.read()
        self.assertIn("vnc_guard.py", cfg)
        self.assertIn("while kill -0 $LABWC_PID 2>/dev/null; do t0=$(date +%s); python3 /opt/pi5-touch-home/vnc_guard.py", cfg)
        self.assertNotIn("exec wayvnc 127.0.0.1 5900", cfg)

        with open(os.path.join(SRC, "pi5-touch-home-uninstall"), encoding="utf-8") as f:
            uninst = f.read()
        self.assertIn("vnc_guard.py", uninst)
        self.assertLess(uninst.index("vnc_guard.py"), uninst.index('-x wayvnc'))

        with open(os.path.join(SRC, "post_update.py"), encoding="utf-8") as f:
            pu = f.read()
        self.assertIn("vnc_guard.py", pu)
        self.assertIn("--ensure", pu)

    @unittest.skipUnless(BASH, "nincs használható bash")
    def test_check_script_reports_error_when_enabled_but_unreachable(self):
        with open(os.path.join(SRC, "pi5-touch-home-check"), encoding="utf-8") as f:
            chk_src = f.read()
        m = re.search(
            r"(# VNC \(wayvnc.*?\n)(.*?)(?=\n# Waydroid)",
            chk_src,
            re.S,
        )
        self.assertIsNotNone(m, "Nem található a VNC ellenőrző blokk a pi5-touch-home-check-ben")
        vnc_block = m.group(1) + m.group(2)

        with tempfile.TemporaryDirectory() as td:
            def run_case(wayvnc_alive, listen_ok, probe_rc):
                bin_dir = os.path.join(td, "bin")
                app_dir = os.path.join(td, "app")
                os.makedirs(bin_dir, exist_ok=True)
                os.makedirs(app_dir, exist_ok=True)
                with open(os.path.join(app_dir, "vnc_guard.py"), "w", encoding="utf-8") as f:
                    f.write(f"import sys; sys.exit({probe_rc})\n")

                def wexe(name, body):
                    p = os.path.join(bin_dir, name)
                    with open(p, "w", encoding="utf-8", newline="\n") as f:
                        f.write("#!/bin/sh\n" + body)
                    os.chmod(p, 0o755)

                wexe("pgrep", (
                    "case \"$*\" in\n"
                    f"  *-x\\ wayvnc*) exit {0 if wayvnc_alive else 1} ;;\n"
                    "  *-x\\ labwc*) exit 0 ;;\n"
                    "esac\nexit 1\n"
                ))
                wexe("ss", f"echo 'LISTEN 0 16 {'127.0.0.1:5900' if listen_ok else '127.0.0.1:9999'} 0.0.0.0:*'\n")
                prelude = (
                    f"export PATH='{_helpers.posix(bin_dir)}':\"$PATH\"\n"
                    f"APP='{_helpers.posix(app_dir)}'\n"
                    "U=testuser\nSSH_ACT=1\n"
                    "sget() { echo true; }\n"
                    "ok() { echo \"OK: $*\"; }\n"
                    "warn() { echo \"WARN: $*\"; }\n"
                    "err() { echo \"ERR: $*\"; }\n"
                )
                r = subprocess.run([BASH, "-c", prelude + vnc_block], capture_output=True, text=True,
                                   encoding="utf-8", check=True)
                return r.stdout

            out_dead = run_case(False, False, 1)
            self.assertIn("ERR:", out_dead)
            out_hung = run_case(True, True, 1)
            self.assertIn("ERR:", out_hung)
            self.assertIn("nem érhető el", out_hung)
            out_ok = run_case(True, True, 0)
            self.assertIn("OK:", out_ok)


if __name__ == "__main__":
    unittest.main()
