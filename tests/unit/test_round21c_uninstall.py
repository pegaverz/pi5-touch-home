"""21/C: az eltávolító visszaállítja a monitor színeit, ha a korábbi Szemkímélő átírva hagyta (hamis monitorral)."""
import json
import os
import re
import stat
import subprocess
import tempfile
import unittest

import _helpers

SRC = _helpers.SRC
POSIX = os.name == "posix"


class TestUninstallRestoresMonitor(unittest.TestCase):
    """Az eltávolító valódi részlete hamis `ddcutil`-lal; a teljes eltávolító nem fut le."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name
        self.p = _helpers.posix(t.name)
        self.bin = os.path.join(t.name, "bin")
        self.cfg = os.path.join(t.name, ".config", "pi5-touch-home")
        os.makedirs(self.bin)
        os.makedirs(self.cfg)
        with open(os.path.join(SRC, "pi5-touch-home-uninstall"), encoding="utf-8") as f:
            self.txt = f.read()
        self.tool("runuser", 'shift 3; exec "$@"')

    def tool(self, name, body):
        p = os.path.join(self.bin, name)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/bash\n" + body + "\n")
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)

    def monitor(self, body):
        self.tool("ddcutil", f'M="{self.p}/monitor"; echo "$*" >> "{self.p}/calls"\n{body}')

    def run_block(self):
        m = re.search(r'^if \[ -f "\$H/\.config/pi5-touch-home/ddc-gains\.json" \] && .*?^fi$', self.txt, re.M | re.S)
        self.assertIsNotNone(m)
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        env["PATH"] = self.bin + os.pathsep + env["PATH"]
        return subprocess.run([_helpers.find_bash(), "-c", f'set -euo pipefail; U=u H="{self.p}" APP="{_helpers.posix(SRC)}"\n{m.group(0)}\necho VEGE'],
                              env=env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)

    def gains(self, vals):
        with open(os.path.join(self.cfg, "ddc-gains.json"), "w", encoding="utf-8") as f:
            json.dump({"original": vals}, f)

    @_helpers.posix_only("hamis ddcutil")
    def test_original_colours_come_back(self):
        with open(os.path.join(self.dir, "monitor"), "w", encoding="utf-8") as f:
            f.write("50 38 27\n")
        self.gains([50, 48, 52])
        self.monitor('read -r r g b < "$M"\n'
                     'if [ "$1" = getvcp ]; then printf "VCP 16 C %s 100\\nVCP 18 C %s 100\\nVCP 1A C %s 100\\n" $r $g $b\n'
                     'else echo "$3 $5 $7" > "$M"; fi')
        r = self.run_block()
        self.assertIn("VEGE", r.stdout, r.stderr)
        with open(os.path.join(self.dir, "monitor"), encoding="utf-8") as f:
            self.assertEqual(f.read().split(), ["50", "48", "52"])
        self.assertNotIn("nem felelt", r.stderr)

    @_helpers.posix_only("hamis ddcutil")
    def test_silent_monitor_does_not_stop_uninstall(self):
        self.gains([50, 48, 52])
        self.monitor("exit 1")
        r = self.run_block()
        self.assertEqual(r.returncode, 0)
        self.assertIn("VEGE", r.stdout)
        self.assertIn("nem felelt", r.stderr)

    def test_monitor_untouched_without_saved_colours(self):
        self.monitor("exit 0")
        self.assertIn("VEGE", self.run_block().stdout)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "calls")))

    def test_order_after_launcher_stop_before_config_delete(self):
        stop = self.txt.index('pkill -u "$U" -f "$APP/" ')
        restore = self.txt.index("restore-monitor")
        self.assertLess(stop, restore)
        self.assertLess(restore, self.txt.index('rm -rf "$H/.config/pi5-touch-home"'))


if __name__ == "__main__":
    unittest.main()
