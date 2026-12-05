"""services_ui.validate_pub_key_line: .pub import – csak a kanonikus `típus blob megjegyzés`
alak kerülhet az authorized_keys-be (Pi és GTK nélkül, a függvény a forrásból kiemelve)."""
import base64
import os
import shutil
import struct
import subprocess
import tempfile
import unittest

import _helpers


def blob(ktype, body=b"\x11" * 32):
    t = ktype.encode()
    return base64.b64encode(struct.pack(">I", len(t)) + t + struct.pack(">I", len(body)) + body).decode()


ED = blob("ssh-ed25519")


class TestPubKeyValidation(unittest.TestCase):
    def setUp(self):
        self.ns = _helpers.load_defs("services_ui.py", [
            "KEY_TYPE_LABELS", "_KEY_BLOB_RE", "MAX_PUB_FILE_BYTES", "_run", "validate_pub_key_line",
            "_split_ssh_key_line"])
        self.keygen_input = []
        self.keygen_rc = 0

        def fake_run(cmd, timeout=8, input_text=None):
            self.assertEqual(cmd, ["ssh-keygen", "-lf", "-"])
            self.keygen_input.append(input_text)
            return self.keygen_rc, "", ""
        self.ns["_run"] = fake_run
        self.v = self.ns["validate_pub_key_line"]

    def test_canonical_line(self):
        ok, ktype, kblob, cmt, cleaned = self.v(f"  ssh-ed25519 {ED}   user@laptop  ")
        self.assertTrue(ok)
        self.assertEqual((ktype, kblob, cmt), ("ssh-ed25519", ED, "user@laptop"))
        self.assertEqual(cleaned, f"ssh-ed25519 {ED} user@laptop")
        self.assertEqual(self.keygen_input, [cleaned + "\n"], "az ssh-keygen a tisztított sort kapja")

    def test_no_comment(self):
        self.assertEqual(self.v(f"ssh-ed25519 {ED}")[4], f"ssh-ed25519 {ED}")

    def test_option_lines_rejected(self):
        for line in (f'command="rm -rf /" ssh-ed25519 {ED} x',
                     f'from="1.2.3.4",no-pty ssh-ed25519 {ED}',
                     f'environment="LD_PRELOAD=/tmp/x.so" ssh-ed25519 {ED}',
                     f"restrict,port-forwarding ssh-ed25519 {ED}"):
            with self.subTest(line=line[:30]):
                self.assertFalse(self.v(line)[0])
        self.assertEqual(self.keygen_input, [], "opciós sornál az ssh-keygen sem fut")

    def test_bad_lines_rejected(self):
        for line in ("", "   ", "# ssh-ed25519 " + ED, "ssh-ed25519", f"ssh-dss {blob('ssh-dss')}",
                     f"ssh-rsa {ED}",                       # a blobban más típus van
                     "ssh-ed25519 nem*base64!", "ssh-ed25519 QUJD",  # rövid / értelmetlen blob
                     f"ssh-ed25519 {ED[:-3]}"):              # csonka base64 (rossz kitöltés)
            with self.subTest(line=line[:40]):
                self.assertFalse(self.v(line)[0])

    def test_comment_sanitised(self):
        ok, _t, _b, cmt, cleaned = self.v(f"ssh-ed25519 {ED} a\x1b[31mb\x07c " + "x" * 300)
        self.assertTrue(ok)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\x07", cleaned)
        self.assertLessEqual(len(cmt), 200)
        self.assertNotIn("\n", cleaned)

    def test_keygen_failure_rejects(self):
        self.keygen_rc = 255
        self.assertFalse(self.v(f"ssh-ed25519 {ED} x")[0])

    def test_split_line_finds_key_after_options(self):
        # a meglévő authorized_keys megjelenítése az opciós sorokban is megtalálja a kulcsot
        split = self.ns["_split_ssh_key_line"]
        self.assertEqual(split(f'from="x" ssh-ed25519 {ED} c d'), ("ssh-ed25519", ED, "c d"))
        self.assertIsNone(split("# x"))

    @unittest.skipUnless(shutil.which("ssh-keygen"), "nincs ssh-keygen")
    def test_real_ssh_keygen(self):
        d = tempfile.mkdtemp(prefix="pth-unit-key-")
        self.addCleanup(shutil.rmtree, d, True)
        key = os.path.join(d, "k")
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "proba@gep", "-f", key],
                           capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            self.skipTest("ssh-keygen nem tud kulcsot készíteni")
        with open(key + ".pub", encoding="utf-8") as f:
            line = f.read().strip()
        self.ns["_run"] = _helpers.load_defs("services_ui.py", ["_run"])["_run"]
        probe = self.ns["_run"](["ssh-keygen", "-lf", "-"], 10, input_text=line + "\n")
        if probe[0] != 0:
            self.skipTest("ez az ssh-keygen nem olvas a szabványos bemenetről (-lf -)")
        ok, ktype, _b, cmt, cleaned = self.v(line)
        self.assertTrue(ok)
        self.assertEqual((ktype, cmt, cleaned), ("ssh-ed25519", "proba@gep", line))


if __name__ == "__main__":
    unittest.main()
