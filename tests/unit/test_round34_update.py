"""34: frissítés után az új kóddal futó hangszóró, és az Android sávjai csak változáskor íródnak újra."""
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import _helpers
import post_update as pu


class StampTest(unittest.TestCase):
    """Az újratöltés csak a végén számít megtörténtnek."""

    def setUp(self):
        d = tempfile.mkdtemp(prefix="pth-unit-r34-")
        self.addCleanup(shutil.rmtree, d, True)
        self.ver = os.path.join(d, "VERSION")
        self.write("v1 aaa")
        for p in (mock.patch.object(pu, "VERSION_FILE", self.ver),
                  mock.patch.object(pu, "_stamp_path", lambda: os.path.join(d, "run", "session-build")),
                  mock.patch.object(pu, "_labwc_pid", return_value=None),
                  mock.patch.dict(os.environ, {"PTH_TEST": ""}),
                  mock.patch.object(pu, "_log")):
            p.start()
            self.addCleanup(p.stop)

    def write(self, text):
        with open(self.ver, "w", encoding="utf-8") as f:
            f.write(text + "\n")

    def start_launcher(self, reload):
        """Egy launcher-indulás; `reload`: a reload_session helyett."""
        made = []
        with mock.patch.object(pu, "reload_session", side_effect=reload), \
                mock.patch.object(pu.threading, "Thread",
                                  lambda target, daemon: made.append(target) or mock.Mock()):
            pu.maybe_reload_async()
            made[0]()

    def test_interrupted_reload_is_repeated(self):
        calls = []
        self.start_launcher(lambda: calls.append("első"))
        self.assertEqual(calls, [], "normál indulás")
        self.write("v1 bbb")
        self.start_launcher(RuntimeError("közben leállt"))
        self.start_launcher(lambda: calls.append("megismételve"))
        self.start_launcher(lambda: calls.append("fölösleges"))
        self.assertEqual(calls, ["megismételve"])

    def test_version_changing_during_the_reload(self):
        calls = []
        self.start_launcher(lambda: None)
        self.write("v1 bbb")
        self.start_launcher(lambda: self.write("v1 cccc"))
        self.start_launcher(lambda: calls.append("ccc"))
        self.assertEqual(calls, ["ccc"])


class SpeakerRestartTest(unittest.TestCase):
    def setUp(self):
        self.cmds, self.now, self.rc = [], 0.0, {}
        for p in (mock.patch.object(pu, "_run", self.run_cmd),
                  mock.patch.object(pu.time, "monotonic", lambda: self.now),
                  mock.patch.object(pu.time, "sleep", self.sleep)):
            p.start()
            self.addCleanup(p.stop)

    def run_cmd(self, cmd, *_a, **_kw):
        self.cmds.append(cmd[2])
        return self.rc.get(cmd[2], 0)

    def sleep(self, seconds):
        self.now += seconds

    def restart(self, busy_until):
        with mock.patch.object(pu, "_speaker_busy", lambda: self.now < busy_until):
            return pu.restart_speaker()

    def test_running_one_restarts(self):
        self.assertEqual(self.restart(0), "hangszóró újraindítva")
        self.assertEqual(self.cmds, ["is-active", "try-restart"])
        self.assertEqual(self.now, 0.0)

    def test_switched_off_one_stays_off(self):
        self.rc["is-active"] = 3
        self.assertEqual(self.restart(99), "hangszóró nem fut")
        self.assertEqual(self.cmds, ["is-active"])

    def test_waits_for_the_announcement_at_most_a_minute(self):
        self.restart(20)
        self.assertAlmostEqual(self.now, 20, delta=1)
        self.now = 0.0
        self.assertEqual(self.restart(1e9), "hangszóró újraindítva")
        self.assertAlmostEqual(self.now, pu.SPEAKER_WAIT_S, delta=1)

    def test_failure_is_reported(self):
        self.rc["try-restart"] = 1
        self.assertIn("NEM", self.restart(0))


class SpeakerBusyTest(unittest.TestCase):
    def test_reads_the_state_with_the_token(self):
        seen, state = [], {"state": "STATE_PLAYING_TTS"}

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                seen.append((self.path, self.headers.get("Authorization")))
                body = json.dumps(state).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "speaker.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"port": srv.server_address[1], "token": "próba-token".encode().hex()}, f)
            with mock.patch.dict(os.environ, {"PTH_SPEAKER_CONFIG": p}):
                self.assertTrue(pu._speaker_busy())
                state["state"] = "SPEAKER_READY"
                self.assertFalse(pu._speaker_busy())
                srv.shutdown()
                srv.server_close()
                self.assertFalse(pu._speaker_busy(), "nem válaszol")
            with mock.patch.dict(os.environ, {"PTH_SPEAKER_CONFIG": os.path.join(d, "nincs.json")}):
                self.assertFalse(pu._speaker_busy())
        self.assertEqual(seen[0], ("/status", "Bearer " + "próba-token".encode().hex()))


FAKE_CMD = '''#!/bin/sh
# hamis Android „cmd overlay”: a bekapcsolt rétegek egy fájlban
F="$PTH_FAKE/on"; touch "$F"
echo "$*" >> "$PTH_FAKE/calls"
[ "$1" = overlay ] || exit 0
case "$2" in
    enable) echo "$3" >> "$F" ;;
    disable) grep -vx "$3" "$F" > "$F.n"; mv "$F.n" "$F" ;;
    list) sed 's/^/[x] /' "$F" ;;
esac
'''


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bash"), "Linux és bash kell")
class AndroidBarsTest(unittest.TestCase):
    """A sávok rétegeinek fölösleges újraírása az Android rendszerfelületét előbb-utóbb összeomlasztja."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pth-unit-r34-")
        self.addCleanup(shutil.rmtree, self.d, True)
        for name, text in (("cmd", FAKE_CMD), ("settings", "#!/bin/sh\n")):
            p = os.path.join(self.d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(p, 0o755)
        with open(os.path.join(_helpers.SRC, "pi5-touch-home-root"), encoding="utf-8") as f:
            body = re.search(r'^android_bars_apply_inner\(\) \{.*?^"\n\}$', f.read(), re.S | re.M).group(0)
        self.script = body.replace("/data/.pth-bars", self.d + "/mark") + \
            '\nandroid_attach_sh() { sh -c "$1"; }\nandroid_bars_apply_inner "$1" "$2"\n'

    def apply(self, top, bottom):
        """(válasz, hány réteg-írás történt)."""
        calls = os.path.join(self.d, "calls")
        if os.path.exists(calls):
            os.unlink(calls)
        env = {**os.environ, "PATH": self.d + os.pathsep + os.environ["PATH"], "PTH_FAKE": self.d}
        out = subprocess.run(["bash", "-c", self.script, "x", str(top), str(bottom)], env=env, check=True,
                             capture_output=True, text=True, timeout=30).stdout.strip()
        with open(calls, encoding="utf-8") as f:
            return out, sum(ln.startswith(("overlay enable", "overlay disable", "overlay fabricate")) for ln in f)

    def test_written_only_when_something_changed(self):
        self.assertEqual(self.apply(44, 56), ("bars=applied", 33))
        self.assertEqual(self.apply(44, 56), ("bars=unchanged", 0))
        self.assertEqual(self.apply(0, 56), ("bars=applied", 33))
        self.assertEqual(self.apply(0, 56), ("bars=unchanged", 0))

    def test_missing_overlay_is_restored(self):
        self.apply(44, 56)
        on = os.path.join(self.d, "on")
        with open(on, encoding="utf-8") as f:
            rest = [ln for ln in f if "pth_nb_gest" not in ln]
        with open(on, "w", encoding="utf-8") as f:
            f.writelines(rest)
        self.assertEqual(self.apply(44, 56), ("bars=applied", 33))
        self.assertEqual(self.apply(44, 56), ("bars=unchanged", 0))


if __name__ == "__main__":
    unittest.main()
