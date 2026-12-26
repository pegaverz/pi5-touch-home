#!/usr/bin/env python3
"""A próbaindító (tests/probe.py): bárhogyan ér véget a próba, utána nem marad belőle folyamat."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _helpers  # noqa: E402,F401  (elkülönített HOME)

PROBE = next((p for p in (os.path.join(HERE, "..", "probe.py"), os.path.join(HERE, "probe.py")) if os.path.isfile(p)), "")

# Három makacs maradék: háttérben futó, démonná vált, és a szabályos leállítást figyelmen kívül hagyó
LEAVE = """
sleep 300 & echo $! >> "$PIDS"
setsid -f sh -c 'echo $$ >> "$PIDS"; exec sleep 300'
setsid -f sh -c 'trap "" TERM; echo $$ >> "$PIDS"; while :; do sleep 300; done'
while [ "$(wc -l < "$PIDS")" -lt 3 ]; do sleep 0.02; done
echo ready > "$PIDS.ready"
"""


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def marked(text):
    """A futó folyamatok, amelyek környezetében szerepel a szöveg (a névtérben a próba más számokat lát)."""
    out = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/environ", "rb") as f:
                if text.encode() in f.read() and alive(pid):
                    out.append(int(pid))
        except OSError:
            pass
    return out


@unittest.skipUnless(sys.platform == "linux" and hasattr(os, "pidfd_open") and PROBE, "csak Linuxon")
class Probe(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.pids = os.path.join(self.dir, "pids")
        self.env = {**os.environ, "PIDS": self.pids, "TMPDIR": self.dir, "PTH_PROBE_TERM_S": "0.3"}
        self.env.pop("PTH_PROBE", None)
        open(self.pids, "w").close()

    def cmd(self, script, *flags):
        return [sys.executable, PROBE, *(flags or ("--live",)), "--", "sh", "-c", script]

    def wait_for(self, fn, seconds=20):
        end = time.monotonic() + seconds
        while not fn():
            self.assertLess(time.monotonic(), end, "nem történt meg időben")
            time.sleep(0.02)

    def left(self):
        with open(self.pids, encoding="utf-8") as f:
            self.assertEqual(len(f.read().split()), 3)
        return marked(self.pids)

    def start(self, script=LEAVE + "sleep 300", **kw):
        p = subprocess.Popen(self.cmd(script), env=self.env, stderr=subprocess.DEVNULL, **kw)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        self.wait_for(lambda: os.path.exists(self.pids + ".ready"))
        return p

    def inner(self, p):
        with open(f"/proc/{p.pid}/task/{p.pid}/children", encoding="utf-8") as f:
            return int(f.read().split()[0])

    def test_normal_end_and_failure(self):
        for code in (0, 7):
            open(self.pids, "w").close()
            r = subprocess.run(self.cmd(f"{LEAVE} exit {code}"), env=self.env, capture_output=True, timeout=30)
            self.assertEqual((r.returncode, self.left()), (code, []), r.stderr)

    def test_signals(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            open(self.pids, "w").close()
            p = self.start()
            p.send_signal(sig)
            self.assertEqual((p.wait(20), self.left()), (128 + sig, []))
            os.unlink(self.pids + ".ready")

    def test_time_limit(self):
        r = subprocess.run(self.cmd(LEAVE + "sleep 300", "--live", "--limit", "1.5"), env=self.env, capture_output=True, timeout=30)
        self.assertEqual((r.returncode, self.left()), (124, []))

    def test_either_supervisor_killed(self):
        p = self.start()
        os.kill(self.inner(p), signal.SIGKILL)
        self.assertEqual((p.wait(20), self.left()), (128 + signal.SIGKILL, []))
        os.unlink(self.pids + ".ready")
        open(self.pids, "w").close()
        p = self.start()
        inner = self.inner(p)
        p.kill()
        self.wait_for(lambda: not alive(inner))
        self.assertEqual(self.left(), [])

    def test_reader_gone(self):
        """Az elszakadt SSH-nál a kimenet túlsó vége szűnik meg."""
        p = self.start(stdout=subprocess.PIPE)
        p.stdout.close()
        self.assertEqual((p.wait(20), self.left()), (129, []))

    def test_starter_gone(self):
        """Ha a kimenet fájlba megy, az indító eltűnése a jel."""
        inner = os.path.join(self.dir, "inner")
        with open(inner, "w", encoding="utf-8") as f:
            f.write(LEAVE + "sleep 300")
        shell = subprocess.Popen(["sh", "-c", f'"{sys.executable}" "{PROBE}" --live -- sh "{inner}" & echo $! > "$PIDS.probe"; wait'],
                                 env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait_for(lambda: os.path.exists(self.pids + ".ready"))
        shell.kill()
        shell.wait()
        with open(self.pids + ".probe", encoding="utf-8") as f:
            probe = int(f.read())
        self.wait_for(lambda: not alive(probe))
        self.assertEqual(self.left(), [])

    @unittest.skipUnless(shutil.which("dbus-run-session"), "nincs dbus-run-session")
    def test_isolated(self):
        r = subprocess.run(self.cmd(LEAVE + 'echo "$XDG_RUNTIME_DIR|$DBUS_SESSION_BUS_ADDRESS|$WAYLAND_DISPLAY|$PTH_TEST_NO_SIGNAL$PTH_TEST_NO_WB_RELOAD"; '
                                    f'[ -d /proc/{os.getpid()} ] && echo sees; sleep 300', "--limit", "3"), env={**self.env, "WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/0"},
                           capture_output=True, text=True, timeout=40)
        first, *sees = r.stdout.split()
        folder, bus, display, quiet = first.split("|")
        self.assertTrue(folder.startswith(self.dir) and bus and not display, r.stdout)
        self.assertEqual((r.returncode, bool(sees)), (124, quiet == "11"))       # vagy nem látja az élőket, vagy hallgat
        self.assertNotEqual(bus, os.environ.get("DBUS_SESSION_BUS_ADDRESS"))
        self.assertEqual((os.path.exists(folder), self.left()), (False, []))


if __name__ == "__main__":
    unittest.main()
