"""pi5-touch-home-root bemenet-ellenőrzései (fan, timezone, tiles-sync) – root és Pi nélkül.

A root segéd egy másolata fut bash-sel (Linux: rendszer bash, Windows: Git Bash), a
/sys, /opt és home útvonalak ideiglenes mappára cserélve, hamis timedatectl / curl-lel."""
import json
import os
import shutil
import unittest

import _helpers
from _helpers import posix

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash (Linux bash / Git Bash)")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read().strip()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestFan(unittest.TestCase):
    def setUp(self):
        sb = self.sb = _helpers.RootSandbox()
        self.addCleanup(sb.cleanup)
        d = sb.dir
        write(os.path.join(d, "hwmon", "hwmon3", "name"), "cooling_fan\n")
        write(os.path.join(d, "hwmon", "hwmon3", "pwm1"), "0\n")
        write(os.path.join(d, "tz", "available_policies"), "step_wise user_space bang_bang\n")
        write(os.path.join(d, "tz", "policy"), "step_wise\n")
        sb2 = _helpers.RootSandbox(
            subs={"TZ": posix(os.path.join(d, "tz")), "SAVED": posix(os.path.join(d, "saved"))},
            raw=[("/sys/class/hwmon/hwmon*", posix(os.path.join(d, "hwmon")) + "/hwmon*"),
                 ("/sys/class/thermal/cooling_device*", posix(os.path.join(d, "nincs-cdev")) + "/cooling_device*")])
        self.addCleanup(sb2.cleanup)
        self.run_fan = lambda *a: sb2.run("fan", *a)
        self.pwm = os.path.join(d, "hwmon", "hwmon3", "pwm1")
        self.policy = os.path.join(d, "tz", "policy")
        self.saved = os.path.join(d, "saved")

    def test_valid_values(self):
        for val, pwm in (("50", "127"), ("100", "255"), ("0", "0"), ("1", "2"), ("99", "252")):
            with self.subTest(val=val):
                rc, _o, err = self.run_fan(val)
                self.assertEqual(rc, 0, err)
                self.assertEqual(read(self.pwm), pwm)
                self.assertEqual(read(self.policy), "user_space")
        self.assertEqual(read(self.saved), "step_wise", "az eredeti szabályozó megjegyezve (egyszer)")
        rc, _o, _e = self.run_fan("auto")
        self.assertEqual(rc, 0)
        self.assertEqual(read(self.policy), "step_wise", "auto: vissza az eredetire")

    def test_invalid_values_change_nothing(self):
        for val in ("08", "09", "050", "101", "-1", "abc", "5;id", "1e2", " 5", "5 ", "+5", "", "0x10", "$(id)"):
            with self.subTest(val=val):
                rc, _o, _e = self.run_fan(val)
                self.assertEqual(rc, 64)
                self.assertEqual(read(self.policy), "step_wise", "a szabályozó nem állt át user_space-re")
                self.assertEqual(read(self.pwm), "0")
        self.assertFalse(os.path.exists(self.saved))

    def test_no_user_space_policy(self):
        write(os.path.join(self.sb.dir, "tz", "available_policies"), "step_wise\n")
        rc, _o, _e = self.run_fan("50")
        self.assertEqual(rc, 3)
        self.assertEqual(read(self.policy), "step_wise")
        self.assertEqual(read(self.pwm), "0")


@needs_bash
@_helpers.needs_nonroot_sandbox
@unittest.skipIf(bool(os.environ.get("CI")) and not os.path.isdir("/usr/share/zoneinfo/Europe"),
                 "U-01: nincs /usr/share/zoneinfo a CI környezetben (javítás az 5. körben)")
class TestTimezone(unittest.TestCase):
    def setUp(self):
        self.sb = _helpers.RootSandbox()
        self.addCleanup(self.sb.cleanup)
        self.log = os.path.join(self.sb.dir, "tz.log")
        self.sb.add_bin("timedatectl", f"""#!/bin/sh
case "$1" in
  list-timezones) printf '%s\\n' Europe/Budapest UTC America/Argentina/Buenos_Aires Etc/GMT+1 ;;
  set-timezone) echo "SET $*" >> "{posix(self.log)}" ;;
esac
""")

    def test_valid(self):
        for z in ("Europe/Budapest", "UTC", "Etc/GMT+1", "America/Argentina/Buenos_Aires"):
            with self.subTest(z=z):
                rc, out, err = self.sb.run("timezone", z)
                self.assertEqual(rc, 0, err)
                self.assertEqual(out.strip(), z)
                self.assertEqual(read(self.log).splitlines()[-1], f"SET set-timezone -- {z}")

    def test_invalid(self):
        for z in ("-x", "--help", "../etc/passwd", "Europe/../UTC", "1abc", "Europe/Budapest;id",
                  "Europe/Budapes", "Europe", ".UTC", "", "Europe/Budapest\nUTC", "a" * 65):
            with self.subTest(z=z):
                rc, _o, _e = self.sb.run("timezone", z)
                self.assertEqual(rc, 64)
        for args in ((), ("UTC", "extra")):
            self.assertEqual(self.sb.run("timezone", *args)[0], 64)
        self.assertFalse(os.path.exists(self.log), "elutasításkor nem állított időzónát")


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestTilesSync(unittest.TestCase):
    def setUp(self):
        base = _helpers.RootSandbox()          # csak az ideiglenes mappáért
        self.addCleanup(base.cleanup)
        d = base.dir
        self.home = os.path.join(d, "home")
        self.opt = os.path.join(d, "opt")
        os.makedirs(self.opt)
        shutil.copy(os.path.join(_helpers.SRC, "settings.py"), self.opt)
        self.sb = _helpers.RootSandbox(subs={"APP_DIR": posix(self.opt),
                                             "SSH_HOME_OVERRIDE": posix(self.home),
                                             "STATE": posix(os.path.join(d, "state"))})
        self.addCleanup(self.sb.cleanup)
        # az ikonletöltés ne menjen ki a hálózatra
        self.sb.add_bin("curl", "#!/bin/sh\nexit 22\n")
        self.apps = os.path.join(self.home, ".local", "share", "applications")

    def settings(self, tiles):
        write(os.path.join(self.home, ".config", "pi5-touch-home", "settings.json"),
              json.dumps({"tiles": tiles}))

    def test_bad_arguments(self):
        os.makedirs(self.home, exist_ok=True)
        for args in ((), ("testuser", "extra"), ("Root",), ("-x",), ("a;b",), ("../x",), ("a b",), ("",),
                     ("a" * 40,)):
            with self.subTest(args=args):
                self.assertEqual(self.sb.run("tiles-sync", *args)[0], 64)
        rc, _o, err = self.sb.run("tiles-sync", "masik", env={"SUDO_USER": "testuser"})
        self.assertEqual(rc, 64)
        self.assertIn("saját", err)

    def test_missing_settings(self):
        os.makedirs(self.home, exist_ok=True)
        self.assertEqual(self.sb.run("tiles-sync", "testuser")[0], 2)

    def test_injection_filtered(self):
        self.settings([
            {"name": "Jó\nExec=rossz", "type": "webapp", "url": "https://example.org/?q=a%b", "enabled": True},
            {"name": "Rossz", "type": "webapp", "url": "https://x.org/\"; touch /tmp/pwn", "enabled": True},
            {"name": "JS", "type": "webapp", "url": "javascript:alert(1)", "enabled": True},
            {"name": "Ikon", "type": "webapp", "url": "https://y.org", "icon_url": "file:///etc/shadow",
             "enabled": True},
        ])
        rc, out, err = self.sb.run("tiles-sync", "testuser", env={"SUDO_USER": "testuser"})
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "ok")
        files = sorted(os.listdir(self.apps))
        self.assertEqual(len(files), 2, files)
        good = read(os.path.join(self.apps, "chrome-example.org__-Default.desktop"))
        lines = good.splitlines()
        self.assertEqual([ln for ln in lines if ln.startswith("Exec=")],
                         ['Exec=/snap/bin/chromium "--app=https://example.org/?q=a%%b"'], "nincs beinjektált Exec sor")
        self.assertIn("Name=Jó Exec=rossz", lines)
        self.assertTrue(any(ln.startswith("Icon=") and ln.endswith(".svg") for ln in lines))
        self.assertIn("kimaradt", err)
        log = read(os.path.join(self.home, ".cache", "pi5-touch-home", "errors.log"))
        self.assertIn("tiles-sync", log)

    def test_removed_tile_desktop_deleted(self):
        self.settings([{"name": "A", "type": "webapp", "url": "https://a.org", "enabled": True},
                       {"name": "B", "type": "webapp", "url": "https://b.org", "enabled": True}])
        self.assertEqual(self.sb.run("tiles-sync", "testuser")[0], 0)
        self.assertEqual(len(os.listdir(self.apps)), 2)
        write(os.path.join(self.apps, "sajat.desktop"), "[Desktop Entry]\nName=saját\n")
        self.settings([{"name": "A", "type": "webapp", "url": "https://a.org", "enabled": True}])
        self.assertEqual(self.sb.run("tiles-sync", "testuser")[0], 0)
        self.assertEqual(sorted(os.listdir(self.apps)), ["chrome-a.org__-Default.desktop", "sajat.desktop"],
                         "a törölt csempe .desktop-ja eltűnt, a nem saját fájl maradt")

    def test_b03_rejects_dot_leading_dash_or_overlong_app_id(self):
        self.settings([])
        stub = (
            "import sys\n"
            "if len(sys.argv) > 1 and sys.argv[1] == 'webapps':\n"
            "    for aid in ('.', '..', '-evil', '.hidden', 'a' * 129, 'good_app-1.0'):\n"
            "        print(f'{aid}\\tTeszt\\thttps://example.org/{aid}\\t\\tT')\n"
        )
        write(os.path.join(self.opt, "settings.py"), stub)
        rc, out, err = self.sb.run("tiles-sync", "testuser", env={"SUDO_USER": "testuser"})
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "ok")
        self.assertEqual(sorted(os.listdir(self.apps)), ["good_app-1.0.desktop"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.opt, "icons"))), ["good_app-1.0.svg"])


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestSsh(unittest.TestCase):
    def setUp(self):
        base = _helpers.RootSandbox()
        self.addCleanup(base.cleanup)
        d = base.dir
        self.d = d
        self.run_dir = os.path.join(d, "run_sshd")
        self.dropin = os.path.join(d, "sshd.d", "10-pi5-touch-home.conf")
        self.active_f = os.path.join(d, "ssh_active")
        self.socket_only_f = os.path.join(d, "socket_only")
        self.no_socket_f = os.path.join(d, "no_socket")
        self.sshd_fail_f = os.path.join(d, "sshd_fail")
        self.log = os.path.join(d, "ssh.log")
        write(self.active_f, "1\n")
        self.sb = _helpers.RootSandbox(
            subs={
                "STATE": posix(os.path.join(d, "state")),
                "SSHD_DROPIN": posix(self.dropin),
                "SSHD_BIN": posix(os.path.join(d, "bin", "sshd")),
                "SSHD_RUN_DIR": posix(self.run_dir),
                "SYSCTL": posix(os.path.join(d, "bin", "systemctl")),
                "SYSRUN": posix(os.path.join(d, "bin", "systemd-run")),
                "SSH_HOME_OVERRIDE": posix(os.path.join(d, "home")),
                "SELF_BIN": posix(os.path.join(d, "rt")),
            },
            raw=[("install -d -m 755", "mkdir -p")],
        )
        self.addCleanup(self.sb.cleanup)
        os.makedirs(os.path.join(d, "home", ".ssh"), exist_ok=True)
        os.makedirs(self.run_dir, exist_ok=True)
        # Másoljuk a mock binárisokat a sb.bin helyett a d/bin-be, mert a sb subs oda mutat
        os.makedirs(os.path.join(d, "bin"), exist_ok=True)
        for name, body in (
            ("systemctl", f"""#!/bin/sh
echo "systemctl $*" >> "{posix(self.log)}"
case "$1" in
  is-active)
    if [ -f "{posix(self.socket_only_f)}" ] && [ "$3" = "ssh.service" ]; then exit 3; fi
    [ "$(cat "{posix(self.active_f)}")" = "1" ] && exit 0 || exit 3 ;;
  cat)
    [ -f "{posix(self.no_socket_f)}" ] && [ "$2" = "ssh.socket" ] && exit 1
    exit 0 ;;
  enable)
    echo "1" > "{posix(self.active_f)}" ;;
  disable)
    echo "0" > "{posix(self.active_f)}"
    rm -rf "{posix(self.run_dir)}" ;;
esac
exit 0
"""),
            ("sshd", f"""#!/bin/sh
echo "sshd $*" >> "{posix(self.log)}"
case "$1" in
  -t)
    [ -d "{posix(self.run_dir)}" ] || {{ echo "Missing privilege separation directory: {posix(self.run_dir)}" >&2; exit 255; }}
    [ -f "{posix(self.sshd_fail_f)}" ] && {{ echo "Bad configuration option" >&2; exit 255; }} ;;
  -T)
    [ -d "{posix(self.run_dir)}" ] || {{ echo "Missing privilege separation directory: {posix(self.run_dir)}" >&2; exit 255; }}
    echo "passwordauthentication yes" ;;
esac
exit 0
"""),
            ("systemd-run", "#!/bin/sh\nexit 0\n"),
        ):
            p = os.path.join(d, "bin", name)
            write(p, body)
            os.chmod(p, 0o755)

    def test_enable_recreates_missing_run_dir_and_uses_socket(self):
        rc, _o, err = self.sb.run("ssh", "disable")
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(self.run_dir), "disable eltünteti a /run/sshd-t")

        write(self.log, "")
        rc, out, err = self.sb.run("ssh", "enable")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "enabled")
        self.assertTrue(os.path.isdir(self.run_dir), "enable pótolja a /run/sshd-t az sshd -t előtt")
        log = read(self.log)
        self.assertIn("systemctl enable --now ssh.socket", log)
        self.assertNotIn("systemctl enable --now ssh.service", log)

    def test_enable_falls_back_to_service_without_socket(self):
        self.sb.run("ssh", "disable")
        write(self.no_socket_f, "1\n")
        write(self.log, "")
        rc, out, err = self.sb.run("ssh", "enable")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "enabled")
        self.assertIn("systemctl enable --now ssh.service", read(self.log))

    def test_status_and_dropin_recreate_run_dir_and_skip_service_start_on_socket_only(self):
        shutil.rmtree(self.run_dir)
        rc, out, err = self.sb.run("ssh", "status")
        self.assertEqual(rc, 0, err)
        self.assertIn("password_auth=yes", out)
        self.assertTrue(os.path.isdir(self.run_dir), "status (sshd -T) is pótolja a /run/sshd-t")

        write(self.socket_only_f, "1\n")
        write(self.log, "")
        rc, _o, err = self.sb.run("ssh", "sync")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("reload ssh.service", read(self.log))
        self.assertNotIn("restart ssh.service", read(self.log))

    def test_real_sshd_t_error_reported(self):
        write(self.sshd_fail_f, "1\n")
        rc, _o, err = self.sb.run("ssh", "enable")
        self.assertEqual(rc, 2)
        self.assertIn("Bad configuration option", err)


if __name__ == "__main__":
    unittest.main()
