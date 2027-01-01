"""71f: az Android saját sávjai teljes képernyőn eltűnnek, és minden más esetben visszajönnek."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import _helpers
import waydroid_input as wi

BARS = ("        InsetsSource type=ITYPE_STATUS_BAR frame=[0,0][1280,44] visible=%s insetsRoundedCornerFrame=false\n"
        "        InsetsSource type=ITYPE_NAVIGATION_BAR frame=[0,664][1280,720] visible=%s insetsRoundedCornerFrame=false\n")

# Hamis Android-héj: a beállítás és a tulajdonság egy-egy fájl, a sávok a beállítást követik
FAKE = {
    "cmd": '''echo "$*" >> "$PTH_FAKE/calls"
case "$1 $2 $4" in
    "settings get policy_control") cat "$PTH_FAKE/pc" 2>/dev/null || echo null ;;
    "settings put policy_control") printf '%s' "$5" > "$PTH_FAKE/pc" ;;
esac''',
    "settings": 'case "$1" in delete) rm -f "$PTH_FAKE/pc" ;; *) exec cmd settings "$@" ;; esac',
    "setprop": 'printf "%s" "$2" > "$PTH_FAKE/prop"',
    "getprop": 'cat "$PTH_FAKE/prop" 2>/dev/null',
    "dumpsys": '''case "$(cat "$PTH_FAKE/pc" 2>/dev/null)" in immersive.full=*) v=false ;; *) v=true ;; esac
echo "  InsetsSource type=ITYPE_STATUS_BAR frame=[0,0][1280,44] visible=$v x"
echo "  InsetsSource type=ITYPE_NAVIGATION_BAR frame=[0,664][1280,720] visible=$v x"''',
}


class ParseTest(unittest.TestCase):
    def test_bars_visible(self):
        self.assertIs(wi.parse_bars_visible(BARS % ("true", "true")), True)
        self.assertIs(wi.parse_bars_visible((BARS % ("false", "false")).encode()), False)
        self.assertIsNone(wi.parse_bars_visible(BARS % ("true", "false")), "félúton")
        self.assertIsNone(wi.parse_bars_visible(""))

    def test_only_valid_package_or_off(self):
        for bad in ("", "*", "a b", "com.example.a;reboot", "off2"):
            self.assertEqual(wi.set_immersive(bad, state_fn=lambda: "RUNNING"), 64, bad)
        self.assertEqual(wi.set_immersive("off", state_fn=lambda: "FROZEN"), 3, "alvó Androidot nem ébreszt")


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bash"), "Linux kell")
class FakeAndroidTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pth-unit-r71f-")
        self.addCleanup(shutil.rmtree, self.d, True)
        for name, body in FAKE.items():
            p = os.path.join(self.d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n" + body + "\n")
            os.chmod(p, 0o755)
        self.env = {**os.environ, "PATH": self.d + os.pathsep + os.environ["PATH"], "PTH_FAKE": self.d}

    def read(self, name):
        try:
            with open(os.path.join(self.d, name), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_daemon_sets_and_restores(self):
        sock = os.path.join(self.d, "s")
        shell = ["env", f"PATH={self.env['PATH']}", f"PTH_FAKE={self.d}", "sh"]
        t = threading.Thread(target=wi.run_daemon, daemon=True, kwargs={
            "attach_argv": shell, "sock_path": sock, "lock_path": sock + ".lock", "idle_exit_s": 1.0})
        t.start()
        for _ in range(100):
            if os.path.exists(sock):
                break
            time.sleep(0.02)
        ans = wi._ask_daemon("immersive com.example.video", sock_path=sock)
        self.assertRegex(ans, r"^ok \d+$")
        self.assertEqual((self.read("pc"), self.read("prop")), ("immersive.full=com.example.video", "com.example.video"))
        writes = self.read("calls").count("settings put")
        self.assertRegex(wi._ask_daemon("immersive com.example.video", sock_path=sock), r"^ok")
        self.assertEqual(self.read("calls").count("settings put"), writes, "ha már úgy áll, nem ír")
        self.assertEqual(wi._ask_daemon("immersive a;b", sock_path=sock), "err")
        self.assertRegex(wi._ask_daemon("immersive off", sock_path=sock), r"^ok")
        self.assertEqual((self.read("pc"), self.read("prop")), ("", ""))
        t.join(5)
        self.assertFalse(t.is_alive())

    def clear(self):
        with open(os.path.join(_helpers.SRC, "pi5-touch-home-root"), encoding="utf-8") as f:
            sh = re.search(r"^ANDROID_POLICY_CLEAR_SH='\n(.*?)'$", f.read(), re.S | re.M).group(1)
        subprocess.run(["sh", "-c", sh], env=self.env, check=True, timeout=10)
        return self.read("pc")

    def test_root_helper_keeps_only_our_live_value(self):
        self.write("pc", "immersive.full=com.example.video")
        self.write("prop", "com.example.video")
        self.assertEqual(self.clear(), "immersive.full=com.example.video", "élő teljes képernyő: marad")
        self.write("prop", "")
        self.assertEqual(self.clear(), "", "Android-újraindítás után a maradvány törlődik")
        self.write("pc", "immersive.status=*")
        self.write("prop", "com.example.video")
        self.assertEqual(self.clear(), "", "a waydroid saját, minden appra szóló értéke törlődik")


if __name__ == "__main__":
    unittest.main()
