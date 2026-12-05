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
                         ["Exec=/snap/bin/chromium --app=https://example.org/?q=a%%b"], "nincs beinjektált Exec sor")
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


if __name__ == "__main__":
    unittest.main()
