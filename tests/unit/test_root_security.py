"""3. kör – pi5-touch-home-root és eltávolító biztonsági tesztek (K1, K3, M7, M8, KO1, KO13, A2).

Root és Pi nélkül fut (homokozós pi5-touch-home-root másolat + lokális bare git tároló)."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

import _helpers
from _helpers import posix

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestK1AppUpdateSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-k1-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        d = self.tmp
        self.bare = os.path.join(d, "remote.git")
        self.work = os.path.join(d, "work")
        self.home = os.path.join(d, "home")
        self.opt = os.path.join(d, "opt")
        self.state = os.path.join(d, "state")
        os.makedirs(self.home)
        os.makedirs(self.opt)
        os.makedirs(self.state)

        os_rel = os.path.join(d, "os-release-trixie")
        write(
            os_rel,
            'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\n'
            'ID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie\n',
        )

        self.sb = _helpers.RootSandbox(subs={
            "STATE": posix(self.state),
            "APP_DIR": posix(self.opt),
            "APP_REPO_URL": posix(self.bare),
            "APP_BACKUPS": posix(os.path.join(self.state, "backups")),
            "APP_HOME_OVERRIDE": posix(self.home),
            "APP_GIT_FILE_PROTO": "always",
            "APP_LOCK_FILE": posix(os.path.join(self.state, "update.lock")),
            "OS_RELEASE_FILE": posix(os_rel),
            "ARCH_OVERRIDE": "aarch64",
        })
        self.addCleanup(self.sb.cleanup)

        def git(*args, cwd=None):
            subprocess.run(["git", *args], cwd=cwd or self.work, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def make_commit(ver, msg, repo_ver=None):
            write(os.path.join(self.work, "packages.txt"), "pkg-a\n")
            write(os.path.join(self.work, "PLATFORM"), "debian-trixie-arm64\n")
            if repo_ver is not None:
                write(os.path.join(self.work, "VERSION"), f"{repo_ver}\n")
            cfg = f"""#!/bin/bash
set -e
HERE_SRC="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "{posix(self.opt)}"
cp "{posix(self.sb.script)}" "{posix(self.opt)}/pi5-touch-home-root"
chmod 755 "{posix(self.opt)}/pi5-touch-home-root"
cp "$HERE_SRC/packages.txt" "{posix(self.opt)}/packages.txt"
C="$(git -c safe.directory='*' -C "$HERE_SRC" rev-parse --short=7 HEAD 2>/dev/null || true)"
printf '%s %s 2026-12-08\\n' "{ver}" "$C" > "{posix(self.opt)}/VERSION"
printf '%s\\n' "$HERE_SRC" > "{posix(self.opt)}/source-dir"
"""
            write(os.path.join(self.work, "config.sh"), cfg, 0o755)
            git("add", "-A")
            git("commit", "-q", "-m", msg)
            return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.work, text=True).strip()

        git("init", "--bare", "-q", self.bare, cwd=d)
        git("init", "-q", self.work, cwd=d)
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")

        self.sha_010 = make_commit("v0.1.0", "release v0.1.0", repo_ver="0.1.0")
        git("branch", "-M", "main")
        git("tag", "v0.1.0")

        self.sha_020 = make_commit("v0.2.0", "release v0.2.0", repo_ver="0.2.0")
        git("tag", "v0.2.0")

        # dev branch from v0.2.0
        git("checkout", "-q", "-b", "dev", "v0.2.0")
        self.sha_dev1 = make_commit("v0.2.0-dev1", "dev commit 1", repo_ver="0.2.0")
        self.sha_dev2 = make_commit("v0.2.0-dev2", "dev commit 2", repo_ver="0.2.0")
        git("tag", "v0.2.5-devonly")

        # rogue branch from v0.2.0 (not on main or dev)
        git("checkout", "-q", "-b", "rogue", "v0.2.0")
        self.sha_rogue = make_commit("v9.9.9", "rogue commit", repo_ver="9.9.9")
        git("tag", "v9.9.9")

        git("remote", "add", "origin", self.bare)
        git("push", "-q", "origin", "main", "dev", "rogue", "--tags")
        git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.bare)

        # Initial installed state: v0.1.0
        write(os.path.join(self.opt, "VERSION"), f"v0.1.0 {self.sha_010[:7]} 2026-12-08\n")
        write(os.path.join(self.opt, "packages.txt"), "pkg-a\n")

    def run_upd(self, chan, ref):
        return self.sb.run("app-update", chan, ref, "testuser", env={"SUDO_USER": "testuser"})

    def installed_ver(self):
        return read(os.path.join(self.opt, "VERSION")).split()[0]

    @_helpers.posix_only("a Git Bashben nincs flock")
    def test_branch_ancestry_and_no_downgrade(self):
        # 1. Upgrade v0.1.0 -> v0.2.0 on main: OK
        rc, _out, err = self.run_upd("stable", "v0.2.0")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.installed_ver(), "v0.2.0")

        # 2. Downgrade v0.2.0 -> v0.1.0 on stable: BLOCKED
        rc, _out, err = self.run_upd("stable", "v0.1.0")
        self.assertEqual(rc, 2)
        self.assertIn("visszalépés", err)
        self.assertEqual(self.installed_ver(), "v0.2.0")

        # 3. Tag NOT on origin/main (rogue & dev tags): BLOCKED on stable
        for bad_tag in ("v9.9.9", "v0.2.5-devonly"):
            with self.subTest(bad_tag=bad_tag):
                rc, _out, err = self.run_upd("stable", bad_tag)
                self.assertEqual(rc, 2)
                self.assertIn("origin/main", err)
                self.assertEqual(self.installed_ver(), "v0.2.0")

        # 4. Commit NOT on origin/dev (rogue): BLOCKED on dev
        rc, _out, err = self.run_upd("dev", self.sha_rogue[:10])
        self.assertEqual(rc, 2)
        self.assertIn("origin/dev", err)
        self.assertEqual(self.installed_ver(), "v0.2.0")

        # 5. Forward to dev2 on origin/dev: OK
        rc, _out, err = self.run_upd("dev", self.sha_dev2[:10])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.installed_ver(), "v0.2.0-dev2")

        # 6. Downgrade on dev (dev2 -> older ancestor dev1): BLOCKED
        rc, _out, err = self.run_upd("dev", self.sha_dev1[:10])
        self.assertEqual(rc, 2)
        self.assertIn("visszalépés", err)
        self.assertEqual(self.installed_ver(), "v0.2.0-dev2")

        # 7. Reinstall same dev commit: OK
        rc, _out, err = self.run_upd("dev", self.sha_dev2[:7])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.installed_ver(), "v0.2.0-dev2")

        # 8. Return from v0.2.0-dev2 to stable v0.2.0 (v0.2.0 > v0.2.0-dev2 in SemVer): OK
        rc, _out, err = self.run_upd("stable", "v0.2.0")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.installed_ver(), "v0.2.0")

        # 9. Reinstall same stable version v0.2.0: OK
        rc, _out, err = self.run_upd("stable", "v0.2.0")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.installed_ver(), "v0.2.0")


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestK3AndA2AndM7(unittest.TestCase):
    def test_k3_root_scripts_have_home_guards(self):
        for rel in ("src/pi5-touch-home-uninstall", "config.sh", "android.sh"):
            txt = read(os.path.join(_helpers.REPO, rel))
            self.assertIn('[ "$H" != "/" ]', txt, rel)
            self.assertIn('[ ! -L "$H" ]', txt, rel)
            self.assertIn('realpath -e -- "$H"', txt, rel)
            self.assertIn('[ "$U" != "root" ]', txt, rel)

    @_helpers.needs_symlink
    def test_k3_ssh_user_home_rejects_root_and_symlink(self):
        d = tempfile.mkdtemp(prefix="pth-k3-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        real_h = os.path.join(d, "real")
        link_h = os.path.join(d, "link")
        os.makedirs(real_h)
        os.symlink(real_h, link_h)

        for bad_home in ("/", link_h, "relative/path"):
            sb = _helpers.RootSandbox(subs={"SSH_HOME_OVERRIDE": posix(bad_home)})
            self.addCleanup(sb.cleanup)
            rc, _o, _e = sb.run("tiles-sync", "testuser")
            self.assertEqual(rc, 64, f"elfogadta a hibás home-ot: {bad_home}")

    def test_a2_home_path_no_glob_and_rejects_root_and_newline(self):
        bash = _helpers.find_bash()
        d = tempfile.mkdtemp(prefix="pth-a2-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        write(os.path.join(d, "alpha"), "1\n")
        write(os.path.join(d, "beta"), "2\n")
        root_sh = posix(os.path.join(_helpers.SRC, "pi5-touch-home-root"))
        script = f"""
set -u
eval "$(sed -n '/^home_path() {{/,/^}}/p' '{root_sh}')"
cd '{posix(d)}'
out="$(home_path '{posix(d)}' '*')" || exit 11
[ "$out" = "$(realpath -e '{posix(d)}')/*" ] || {{ echo "GLOBBED:$out" >&2; exit 12; }}
if home_path '/' 'etc' >/dev/null 2>&1; then exit 13; fi
if home_path '{posix(d)}' $'a\\nb' >/dev/null 2>&1; then exit 14; fi
echo "OK"
"""
        r = subprocess.run([bash, "-c", script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "OK")

    @_helpers.needs_symlink
    def test_m7_tiles_sync_rejects_symlink_settings_and_applications(self):
        d = tempfile.mkdtemp(prefix="pth-m7-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        home = os.path.join(d, "home")
        opt = os.path.join(d, "opt")
        os.makedirs(os.path.join(home, ".config", "pi5-touch-home"))
        os.makedirs(opt)
        shutil.copy(os.path.join(_helpers.SRC, "settings.py"), opt)
        secret = os.path.join(d, "secret.json")
        write(secret, json.dumps({"tiles": []}))
        sf = os.path.join(home, ".config", "pi5-touch-home", "settings.json")
        os.symlink(secret, sf)

        sb = _helpers.RootSandbox(subs={
            "APP_DIR": posix(opt),
            "SSH_HOME_OVERRIDE": posix(home),
            "STATE": posix(os.path.join(d, "state")),
        })
        self.addCleanup(sb.cleanup)
        rc, _o, err = sb.run("tiles-sync", "testuser")
        self.assertEqual(rc, 2)
        self.assertIn("nem biztonságos", err)

        # Valódi settings.json, de symlinkelt .local/share/applications
        os.unlink(sf)
        write(sf, json.dumps({"tiles": []}))
        os.makedirs(os.path.join(home, ".local", "share"))
        os.symlink(d, os.path.join(home, ".local", "share", "applications"))
        rc, _o, err = sb.run("tiles-sync", "testuser")
        self.assertEqual(rc, 2)
        self.assertIn("nem biztonságos", err)

    def test_m7_tz_valid_blocks_injection(self):
        bash = _helpers.find_bash()
        root_sh = posix(os.path.join(_helpers.SRC, "pi5-touch-home-root"))
        script = f"""
set -u
eval "$(grep '^tz_valid() ' '{root_sh}')"
tz_valid 'Europe/Budapest' || exit 11
tz_valid 'Etc/GMT+1' || exit 12
if tz_valid "Europe/Budapest';id;'" ; then exit 13; fi
if tz_valid '../etc/passwd' ; then exit 14; fi
if tz_valid '' ; then exit 15; fi
echo "OK"
"""
        r = subprocess.run([bash, "-c", script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "OK")


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestM8SmbHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-m8-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        d = self.tmp
        self.home = os.path.join(d, "home")
        self.samba = os.path.join(d, "samba")
        os.makedirs(self.home)
        os.makedirs(self.samba)
        self.smb_conf = os.path.join(self.samba, "smb.conf")
        self.smb_inc = os.path.join(self.samba, "pi5-touch-home-share.conf")
        write(self.smb_conf, "[global]\n   workgroup = WORKGROUP\n")

        self.sb = _helpers.RootSandbox(subs={
            "STATE": posix(os.path.join(d, "state")),
            "SMB_CONF": posix(self.smb_conf),
            "SMB_INC": posix(self.smb_inc),
            "WSDD_BIN": posix(os.path.join(d, "bin", "wsdd2")),
            "UFW_BIN": posix(os.path.join(d, "bin", "ufw")),
            "SYSCTL": posix(os.path.join(d, "bin", "systemctl")),
            "SSH_HOME_OVERRIDE": posix(self.home),
        }, raw=[("install -d ", "mkdir -p ")])
        self.addCleanup(self.sb.cleanup)

        os.makedirs(os.path.join(d, "bin"), exist_ok=True)
        for name, body in (
            ("systemctl", "#!/bin/sh\ncase \"$1\" in is-enabled) echo enabled ;; esac\nexit 0\n"),
            ("ufw", "#!/bin/sh\necho 'Status: inactive'\nexit 0\n"),
            ("wsdd2", "#!/bin/sh\nexit 0\n"),
        ):
            write(os.path.join(d, "bin", name), body, 0o755)
        self.sb.add_bin("smbpasswd", "#!/bin/sh\ncat >/dev/null 2>&1 || true\nexit 0\n")
        self.sb.add_bin("testparm", "#!/bin/sh\nexit 0\n")

    @_helpers.needs_symlink
    def test_rejects_symlink_library(self):
        evil = os.path.join(self.tmp, "evil")
        os.makedirs(evil)
        os.symlink(evil, os.path.join(self.home, "Könyvtár"))
        rc, _o, err = self.sb.run("smb", "enable", "testuser", stdin="titok1234\n")
        self.assertEqual(rc, 2)
        self.assertIn("nem biztonságos", err)
        self.assertFalse(os.path.exists(self.smb_inc))
        self.assertNotIn("include =", read(self.smb_conf))

    def test_writes_symlink_restrictions_and_atomic_smb_conf(self):
        rc, out, err = self.sb.run("smb", "enable", "testuser", stdin="titok1234\n")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "enabled")
        inc = read(self.smb_inc)
        self.assertIn("follow symlinks = no", inc)
        self.assertIn("wide links = no", inc)
        self.assertIn(f"include = {posix(self.smb_inc)}", read(self.smb_conf))
        leftovers = [f for f in os.listdir(self.samba) if ".pth-tmp." in f]
        self.assertEqual(leftovers, [])

        # Disable removes include atomically
        rc, out, err = self.sb.run("smb", "disable")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "disabled")
        self.assertNotIn("include =", read(self.smb_conf))
        leftovers = [f for f in os.listdir(self.samba) if ".pth-tmp." in f]
        self.assertEqual(leftovers, [])

    def test_b05_wsdd_failure_rolls_back_smbpasswd_and_testparm_runs_first(self):
        pw_log = os.path.join(self.tmp, "smbpasswd.log")
        self.sb.add_bin(
            "smbpasswd",
            f"#!/bin/sh\necho \"$*\" >> \"{posix(pw_log)}\"\ncat >/dev/null 2>&1 || true\nexit 0\n",
        )
        # 1. Ha testparm hibázik, a smbpasswd még le sem futhat
        self.sb.add_bin("testparm", "#!/bin/sh\nexit 1\n")
        rc, _o, err = self.sb.run("smb", "enable", "testuser", stdin="titok1234\n")
        self.assertEqual(rc, 2)
        self.assertIn("testparm", err)
        self.assertFalse(os.path.exists(pw_log), "hibás testparm mellett ne hozzon létre smbpasswd fiókot")
        self.assertFalse(os.path.exists(self.smb_inc))

        # 2. Ha a wsdd2 indítása sikertelen, az smb_rollback -d kapcsolóval tiltja a fiókot
        self.sb.add_bin("testparm", "#!/bin/sh\nexit 0\n")
        wsdd_svc = "wsdd2.service"
        write(
            os.path.join(self.tmp, "bin", "systemctl"),
            f"""#!/bin/sh
if [ "$1" = "enable" ] && [ "$2" = "--now" ] && [ "$3" = "{wsdd_svc}" ]; then
    exit 1
fi
case "$1" in is-enabled) echo enabled ;; esac
exit 0
""",
            0o755,
        )
        rc2, _o2, err2 = self.sb.run("smb", "enable", "testuser", stdin="titok1234\n")
        self.assertEqual(rc2, 2)
        self.assertIn("wsdd2 nem indult el", err2)
        self.assertFalse(os.path.exists(self.smb_inc))
        self.assertNotIn("include =", read(self.smb_conf))
        calls = read(pw_log)
        self.assertIn("-s -a testuser", calls)
        self.assertIn("-d testuser", calls)


class TestB02AndroidTuneRootIsolation(unittest.TestCase):
    def test_b02_ensure_props_accepts_density_without_home_and_root_helper_uses_it(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "waydroid.cfg")
            bp = os.path.join(d, "waydroid_base.prop")
            write(cfg, "[waydroid]\n[properties]\n")
            write(bp, "ro.sf.lcd_density=160\n")
            env = dict(
                os.environ,
                HOME="/nonexistent-home-for-b02",
                PTH_WAYDROID_CFG=cfg,
                PTH_WAYDROID_BASE_PROP=bp,
            )
            r = subprocess.run(
                [sys.executable, os.path.join(_helpers.SRC, "android.py"), "ensure-props", "--density", "215"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("ro.sf.lcd_density = 215", read(cfg))
            self.assertIn("ro.sf.lcd_density=215", read(bp))

        root_src = read(os.path.join(_helpers.SRC, "pi5-touch-home-root"))
        m = re.search(r"android_tune_run\(\)\s*\{.*?\n\}", root_src, re.S)
        self.assertIsNotNone(m)
        fn_body = m.group(0)
        self.assertIn('target_dpi="$(as_user "$u" python3 "$APP_DIR/android.py" recommended-density "$uh"', fn_body)
        self.assertIn('ensure-props --density "$target_dpi"', fn_body)
        self.assertNotIn("ensure-props --home", fn_body)
        self.assertLess(fn_body.index("recommended-density"), fn_body.index("ensure-props --density"))
        self.assertIn("android_media_scan_library_bg", fn_body)
        self.assertIn("android_media_scan_running", root_src)
        self.assertIn("android_media_scan_stop", root_src)
        self.assertIn("WAYDROID_MEDIA_SCAN_TIMEOUT_S=180", root_src)


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestKO1AndKO13(unittest.TestCase):
    def test_ko1_backlight_speaker_window_reject_leading_zeros(self):
        d = tempfile.mkdtemp(prefix="pth-ko1-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        bl = os.path.join(d, "bl", "rpi_backlight")
        write(os.path.join(bl, "max_brightness"), "255\n")
        write(os.path.join(bl, "brightness"), "100\n")
        sb = _helpers.RootSandbox(
            subs={"STATE": posix(os.path.join(d, "state"))},
            raw=[("/sys/class/backlight/*", posix(os.path.join(d, "bl")) + "/*")],
        )
        self.addCleanup(sb.cleanup)

        for bad in ("08", "09", "050", "00", "101", "-1", "abc"):
            with self.subTest(backlight=bad):
                rc, _o, _e = sb.run("backlight", bad)
                self.assertEqual(rc, 64)
        self.assertEqual(read(os.path.join(bl, "brightness")).strip(), "100")

        rc, out, err = sb.run("backlight", "50")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "ok 50")
        self.assertEqual(read(os.path.join(bl, "brightness")).strip(), "128")

        self.assertEqual(sb.run("speaker-fw", "on", "08124")[0], 64)
        self.assertEqual(sb.run("android-window", "apply", "Waydroid", "landscape", "0800", "600")[0], 64)

    def test_ko13_fan_pwm_write_error_restores_mode_and_empty_cur_state(self):
        d = tempfile.mkdtemp(prefix="pth-ko13-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        write(os.path.join(d, "hwmon", "hwmon1", "name"), "pwmfan\n")
        pwm = os.path.join(d, "hwmon", "hwmon1", "pwm1")
        write(pwm, "0\n")
        mode = os.path.join(d, "tz", "mode")
        write(mode, "enabled\n")
        write(os.path.join(d, "tz", "temp"), "61000\n")
        for idx, t_mc in ((1, 50000), (2, 60000), (3, 67500), (4, 75000)):
            write(os.path.join(d, "tz", f"trip_point_{idx}_type"), "active\n")
            write(os.path.join(d, "tz", f"trip_point_{idx}_temp"), f"{t_mc}\n")
        cdev = os.path.join(d, "cdev", "cooling_device0")
        write(os.path.join(cdev, "type"), "pwm-fan\n")
        write(os.path.join(cdev, "cur_state"), "\n")  # üres cur_state
        write(os.path.join(cdev, "max_state"), "4\n")

        sb = _helpers.RootSandbox(
            subs={"TZ": posix(os.path.join(d, "tz"))},
            raw=[
                ("/sys/class/hwmon/hwmon*", posix(os.path.join(d, "hwmon")) + "/hwmon*"),
                ("/sys/class/thermal/cooling_device*", posix(os.path.join(d, "cdev")) + "/cooling_device*"),
            ],
        )
        self.addCleanup(sb.cleanup)

        # 1. fan auto üres cur_state mellett is hibátlanul visszaállítja a mode-ot és a fokozatot
        write(mode, "disabled\n")
        rc, _o, err = sb.run("fan", "auto")
        self.assertEqual(rc, 0, err)
        self.assertEqual(read(mode).strip(), "enabled")
        self.assertEqual(read(os.path.join(cdev, "cur_state")).strip(), "2")

        # 2. Nem írható pwm1 (csak nem-root folyamatban tesztelhető chmod 0444-gyel)
        if os.geteuid() != 0:
            os.chmod(pwm, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            self.addCleanup(lambda: os.chmod(pwm, 0o644))
            rc, _o, err = sb.run("fan", "50")
            self.assertEqual(rc, 2)
            self.assertIn("visszaállítva", err)
            self.assertEqual(read(mode).strip(), "enabled", "pwm1 hiba után nem maradhat kikapcsolva a hőzóna")


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestB04SpeakerFwAndB07AtomicKv(unittest.TestCase):
    def test_speaker_fw_requires_enabled_and_matching_port_and_blocks_5900(self):
        d = tempfile.mkdtemp(prefix="pth-b04-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        home = os.path.join(d, "home")
        state = os.path.join(d, "state")
        ufw_log = os.path.join(d, "ufw.log")
        sb = _helpers.RootSandbox(
            subs={
                "STATE": posix(state),
                "SSH_HOME_OVERRIDE": posix(home),
                "UFW_BIN": posix(os.path.join(d, "bin", "ufw")),
            }
        )
        self.addCleanup(sb.cleanup)
        write(
            os.path.join(d, "bin", "ufw"),
            f"""#!/bin/sh
if [ "$1" = "status" ]; then
    echo "Status: active"
    exit 0
fi
echo "$*" >> "{posix(ufw_log)}"
exit 0
""",
            mode=0o755,
        )
        cfg_dir = os.path.join(home, ".config", "pi5-touch-home")
        write(os.path.join(cfg_dir, "settings.json"), json.dumps({"speaker": {"enabled": False}}))
        write(os.path.join(cfg_dir, "speaker.json"), json.dumps({"port": 8124}))

        # 1. Kikapcsolt hangszórónál nem nyit portot (B-04)
        rc, _o, err = sb.run("speaker-fw", "on", "8124", "testuser", env={"SUDO_USER": "testuser"})
        self.assertEqual(rc, 3, err)
        self.assertFalse(os.path.exists(ufw_log))
        self.assertFalse(os.path.exists(os.path.join(state, "speaker-fw-port")))

        # 2. Bekapcsolva, de eltérő porttal vagy tiltott 5900-zal elutasítva
        write(os.path.join(cfg_dir, "settings.json"), json.dumps({"speaker": {"enabled": True}}))
        rc_mismatch, _o, _e = sb.run("speaker-fw", "on", "9999", "testuser", env={"SUDO_USER": "testuser"})
        self.assertEqual(rc_mismatch, 3)
        rc_vnc, _o, _e = sb.run("speaker-fw", "on", "5900", "testuser", env={"SUDO_USER": "testuser"})
        self.assertEqual(rc_vnc, 64)
        self.assertFalse(os.path.exists(ufw_log))

        # 3. Bekapcsolva és egyező porttal megnyitja, majd atomi állapotfájlt hagy
        rc_ok, out_ok, err_ok = sb.run("speaker-fw", "on", "8124", "testuser", env={"SUDO_USER": "testuser"})
        self.assertEqual(rc_ok, 0, err_ok)
        self.assertEqual(out_ok.strip(), "on 8124")
        self.assertTrue(os.path.isfile(ufw_log))
        self.assertEqual(read(os.path.join(state, "speaker-fw-port")).strip(), "8124")
        self.assertEqual([n for n in os.listdir(state) if ".tmp" in n], [])

    def test_kv_set_dotted_key_and_atomic_put_without_tmp_leftovers(self):
        d = tempfile.mkdtemp(prefix="pth-b07-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        kv_f = os.path.join(d, "kv")
        out_f = os.path.join(d, "status")
        write(kv_f, "axb=keep\na.b=old\n")

        root_sh = posix(os.path.join(_helpers.SRC, "pi5-touch-home-root"))
        script = f"""set -e
STATE="{posix(os.path.join(d, 'state'))}"
kv_get() {{ [ -f "$2" ] && sed -n "s/^$1=//p" "$2" | tail -n1; }}
eval "$(sed -n '/^atomic_put()/,/^}}/p; /^kv_set()/,/^}}/p' '{root_sh}')"
kv_set "a.b" "new" "{posix(kv_f)}"
printf 'ok 123\\n' | atomic_put "{posix(out_f)}" 644
"""
        bash = _helpers.find_bash()
        r = subprocess.run([bash, "-c", script], capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = read(kv_f).splitlines()
        self.assertIn("axb=keep", lines, "a pont nem lehet regex wildcard a kv_set-ben")
        self.assertIn("a.b=new", lines)
        self.assertNotIn("a.b=old", lines)
        self.assertEqual(read(out_f).strip(), "ok 123")
        self.assertEqual([n for n in os.listdir(d) if ".tmp" in n], [])


if __name__ == "__main__":
    unittest.main()
