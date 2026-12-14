"""1. rész egységtesztek: WiFi energiatakarékosság kikapcsolása (config.sh, check, uninstall)."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

import _helpers

REPO = _helpers.REPO
CONFIG_SH = os.path.join(REPO, "config.sh")
CHECK_SH = os.path.join(_helpers.SRC, "pi5-touch-home-check")
UNINSTALL_SH = os.path.join(_helpers.SRC, "pi5-touch-home-uninstall")

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


def _extract_fn(path, fn_name):
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    out = []
    inside = False
    for ln in lines:
        if not inside and ln.startswith(f"{fn_name}() {{"):
            inside = True
        if inside:
            out.append(ln)
            if ln.strip() == "}" and not ln.startswith(" "):
                break
    if not out:
        raise AssertionError(f"Nem található a függvény: {fn_name} ({path})")
    return "".join(out)


@needs_bash
class TestWifiPowersave(unittest.TestCase):
    def setUp(self):
        self.bash = _helpers.find_bash()
        self.tmp = tempfile.mkdtemp(prefix="pth-wifi-ps-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def _run_bash(self, script, env=None):
        e = dict(os.environ)
        if env:
            e.update(env)
        return subprocess.run(
            [self.bash, "-c", script],
            env=e, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )

    def test_config_writes_dropin_and_disables_live_without_disconnect(self):
        put_file_fn = _extract_fn(CONFIG_SH, "put_file")
        cfg_fn = _extract_fn(CONFIG_SH, "configure_wifi_powersave")
        nm_dir = os.path.join(self.tmp, "nm.d")
        os.makedirs(nm_dir)
        sys_def = os.path.join(nm_dir, "default-wifi-powersave-on.conf")
        with open(sys_def, "w", encoding="utf-8") as f:
            f.write("[connection]\nwifi.powersave = 3\n")
        wlan_sys = os.path.join(self.tmp, "net", "wlan0")
        os.makedirs(wlan_sys)

        bin_d = os.path.join(self.tmp, "bin")
        os.makedirs(bin_d)
        iw_log = os.path.join(self.tmp, "iw.log")
        nm_log = os.path.join(self.tmp, "nm.log")
        for tool, log_p in (("iw", iw_log), ("nmcli", nm_log), ("systemctl", nm_log)):
            p = os.path.join(bin_d, tool)
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"#!/bin/sh\necho \"{tool} $*\" >> '{_helpers.posix(log_p)}'\nexit 0\n")
            os.chmod(p, 0o755)
        nm_bin = os.path.join(bin_d, "NetworkManager")
        with open(nm_bin, "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(nm_bin, 0o755)

        script = (
            "set -euo pipefail\n"
            + put_file_fn + "\n" + cfg_fn + "\n"
            + f'configure_wifi_powersave "{_helpers.posix(nm_dir)}" "{_helpers.posix(wlan_sys)}"\n'
            + f'configure_wifi_powersave "{_helpers.posix(nm_dir)}" "{_helpers.posix(wlan_sys)}"\n'
        )
        r = self._run_bash(script, env={"PATH": _helpers.posix(bin_d) + ":" + os.environ.get("PATH", "")})
        self.assertEqual(r.returncode, 0, r.stderr)

        dropin = os.path.join(nm_dir, "zz-pi5-touch-home-wifi-powersave.conf")
        self.assertTrue(os.path.isfile(dropin))
        with open(dropin, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("[connection]\nwifi.powersave = 2\n", txt)
        self.assertEqual(txt.count("wifi.powersave = 2"), 1)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(dropin).st_mode), 0o644)

        # A rendszer saját fájlja érintetlen marad
        with open(sys_def, encoding="utf-8") as f:
            self.assertEqual(f.read(), "[connection]\nwifi.powersave = 3\n")

        # Élőben kikapcsolta az iw-vel, de nem hívott nmcli/systemctl restartot
        with open(iw_log, encoding="utf-8") as f:
            iw_calls = f.read().splitlines()
        self.assertEqual(iw_calls, ["iw dev wlan0 set power_save off", "iw dev wlan0 set power_save off"])
        self.assertFalse(os.path.exists(nm_log))

    def test_config_skips_quietly_without_nm_and_wlan0(self):
        put_file_fn = _extract_fn(CONFIG_SH, "put_file")
        cfg_fn = _extract_fn(CONFIG_SH, "configure_wifi_powersave")
        nm_dir = os.path.join(self.tmp, "no-nm", "conf.d")
        wlan_sys = os.path.join(self.tmp, "no-net", "wlan0")
        empty_bin = os.path.join(self.tmp, "empty-bin")
        os.makedirs(empty_bin)
        # Csak alap POSIX segédek kellenek (dirname, basename, install stb. rendszerúton),
        # NetworkManager és iw nélkül: teszteljük, ha nincs sem NetworkManager, sem nm_dir, sem wlan0.
        script = (
            "set -euo pipefail\n"
            + put_file_fn + "\n" + cfg_fn + "\n"
            "command() { [ \"${1:-}\" = '-v' ] && { [ \"${2:-}\" = NetworkManager ] || [ \"${2:-}\" = iw ]; } && return 1; builtin command \"$@\"; }\n"
            + f'configure_wifi_powersave "{_helpers.posix(nm_dir)}" "{_helpers.posix(wlan_sys)}"\n'
        )
        r = self._run_bash(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(nm_dir))

    def test_check_reports_on_and_passes_off(self):
        chk_fn = _extract_fn(CHECK_SH, "check_wifi_powersave")
        nm_dir = os.path.join(self.tmp, "nm.d")
        wlan_sys = os.path.join(self.tmp, "net", "wlan0")
        os.makedirs(nm_dir)
        os.makedirs(wlan_sys)
        bin_d = os.path.join(self.tmp, "bin")
        os.makedirs(bin_d)
        state_f = os.path.join(self.tmp, "ps_state")
        with open(os.path.join(bin_d, "NetworkManager"), "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(os.path.join(bin_d, "NetworkManager"), 0o755)
        with open(os.path.join(bin_d, "iw"), "w", encoding="utf-8", newline="\n") as f:
            f.write(
                "#!/bin/sh\n"
                f'st="$(cat "{_helpers.posix(state_f)}")"\n'
                'echo "Power save: $st"\n'
            )
        os.chmod(os.path.join(bin_d, "iw"), 0o755)

        helpers = (
            "ERRS=0; ok() { echo \"OK:$*\"; }; err() { ERRS=$((ERRS+1)); echo \"ERR:$*\"; }\n"
            + chk_fn + "\n"
        )
        env = {"PATH": _helpers.posix(bin_d) + ":" + os.environ.get("PATH", "")}

        # 1. Hiányzó drop-in + Power save: on → 2 hiba
        with open(state_f, "w", encoding="utf-8") as f:
            f.write("on\n")
        r1 = self._run_bash(
            helpers + f'check_wifi_powersave "{_helpers.posix(nm_dir)}" "{_helpers.posix(wlan_sys)}"\necho "ERRS=$ERRS"',
            env=env,
        )
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("ERR:", r1.stdout)
        self.assertIn("power_save: on", r1.stdout)
        self.assertIn("ERRS=2", r1.stdout)

        # 2. Drop-in megvan + Power save: off → 0 hiba
        with open(os.path.join(nm_dir, "zz-pi5-touch-home-wifi-powersave.conf"), "w", encoding="utf-8") as f:
            f.write("[connection]\nwifi.powersave = 2\n")
        with open(state_f, "w", encoding="utf-8") as f:
            f.write("off\n")
        r2 = self._run_bash(
            helpers + f'check_wifi_powersave "{_helpers.posix(nm_dir)}" "{_helpers.posix(wlan_sys)}"\necho "ERRS=$ERRS"',
            env=env,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn("ERR:", r2.stdout)
        self.assertIn("ERRS=0", r2.stdout)

    def test_uninstall_removes_dropin(self):
        with open(UNINSTALL_SH, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("rm -f /etc/NetworkManager/conf.d/zz-pi5-touch-home-wifi-powersave.conf", txt)


if __name__ == "__main__":
    unittest.main()
