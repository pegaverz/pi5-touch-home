"""3. rész egységtesztek: config.sh záró újraindítási üzenet elnyomása setup.sh / app-update alatt."""
import os
import re
import subprocess
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(TESTS_DIR, "..", ".."))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import _helpers  # noqa: E402

REPO = _helpers.REPO
CONFIG_SH = os.path.join(REPO, "config.sh")
SETUP_SH = os.path.join(REPO, "setup.sh")
ROOT_HELPER = os.path.join(_helpers.SRC, "pi5-touch-home-root")

BASH = _helpers.find_bash()


def _extract_closing_block(cfg_text):
    m = re.search(r'(if \[ "\$USB_OK" = 1 \]; then.*\Z)', cfg_text, re.S)
    assert m, "Nem található a záró USB_OK/reboot blokk a config.sh-ban"
    return m.group(1)


class TestRebootHint(unittest.TestCase):
    def test_callers_set_no_reboot_hint(self):
        with open(SETUP_SH, encoding="utf-8") as f:
            setup_src = f.read()
        with open(ROOT_HELPER, encoding="utf-8") as f:
            root_src = f.read()
        self.assertIn('PTH_NO_REBOOT_HINT=1 bash "$SRC/config.sh"', setup_src)
        self.assertGreaterEqual(root_src.count("PTH_NO_REBOOT_HINT=1"), 2)

    @unittest.skipUnless(BASH, "nincs használható bash")
    def test_config_closing_banner_behavior(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            block = _extract_closing_block(f.read())
        prelude = (
            'set -euo pipefail\n'
            'warn() { echo "WARN: $*"; }\n'
            'FW_CFG=/boot/firmware/config.txt\n'
        )
        # 1) Önálló futás (PTH_NO_REBOOT_HINT nincs beállítva), USB_OK=1 → kiírja a sudo reboot üzenetet
        r1 = subprocess.run(
            [BASH, "-c", prelude + "USB_OK=1\n" + block],
            capture_output=True, text=True, encoding="utf-8", check=True,
            env={k: v for k, v in os.environ.items() if k != "PTH_NO_REBOOT_HINT"},
        )
        self.assertIn("Felület beállítva. Indítsd újra:   sudo reboot", r1.stdout)

        # 2) setup.sh / app-update alól (PTH_NO_REBOOT_HINT=1), USB_OK=1 → nincs közbenső reboot üzenet
        r2 = subprocess.run(
            [BASH, "-c", prelude + "USB_OK=1\nPTH_NO_REBOOT_HINT=1\n" + block],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        self.assertNotIn("Indítsd újra", r2.stdout)
        self.assertEqual(r2.stdout.strip(), "")

        # 3) Kritikus USB-hiánynál (USB_OK=0) PTH_NO_REBOOT_HINT=1 mellett is figyelmeztet
        r3 = subprocess.run(
            [BASH, "-c", prelude + "USB_OK=0\nPTH_NO_REBOOT_HINT=1\n" + block],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        self.assertIn("NE indítsd újra", r3.stdout)
        self.assertIn("usb_max_current_enable=1", r3.stdout)


if __name__ == "__main__":
    unittest.main()
