"""Raspberry Pi OS Lite (Debian 13 trixie) átállás és Ubuntu-frissítés védelmi tesztek."""
import os
import shutil
import subprocess
import tempfile
import unittest

import _helpers
import pth_fwcfg
from _helpers import posix

REPO = _helpers.REPO
SETUP_SH = os.path.join(REPO, "setup.sh")
CONFIG_SH = os.path.join(REPO, "config.sh")
ROOT_HELPER = os.path.join(_helpers.SRC, "pi5-touch-home-root")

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


def _write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


OS_PIOS_TRIXIE = (
    'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\n'
    'NAME="Debian GNU/Linux"\n'
    'VERSION_ID="13"\n'
    'VERSION="13 (trixie)"\n'
    'VERSION_CODENAME=trixie\n'
    'ID=debian\n'
)

OS_UBUNTU_2610 = (
    'PRETTY_NAME="Ubuntu 26.10"\n'
    'NAME="Ubuntu"\n'
    'VERSION_ID="26.10"\n'
    'VERSION_CODENAME=stonking\n'
    'ID=ubuntu\n'
    'ID_LIKE=debian\n'
)

OS_UBUNTU_2604 = (
    'PRETTY_NAME="Ubuntu 26.04 LTS"\n'
    'NAME="Ubuntu"\n'
    'VERSION_ID="26.04"\n'
    'VERSION_CODENAME=resolute\n'
    'ID=ubuntu\n'
    'ID_LIKE=debian\n'
)

OS_DEBIAN_12 = (
    'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\n'
    'NAME="Debian GNU/Linux"\n'
    'VERSION_ID="12"\n'
    'VERSION_CODENAME=bookworm\n'
    'ID=debian\n'
)


@needs_bash
class TestPlatformChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-pios-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.bash = _helpers.find_bash()
        self.pi5 = os.path.join(self.tmp, "model-pi5")
        self.pi4 = os.path.join(self.tmp, "model-pi4")
        _write(self.pi5, "Raspberry Pi 5 Model B Rev 1.0\n")
        _write(self.pi4, "Raspberry Pi 4 Model B Rev 1.5\n")
        self.os_trixie = os.path.join(self.tmp, "os-trixie")
        self.os_ubu2610 = os.path.join(self.tmp, "os-ubu2610")
        self.os_ubu2604 = os.path.join(self.tmp, "os-ubu2604")
        self.os_deb12 = os.path.join(self.tmp, "os-deb12")
        _write(self.os_trixie, OS_PIOS_TRIXIE)
        _write(self.os_ubu2610, OS_UBUNTU_2610)
        _write(self.os_ubu2604, OS_UBUNTU_2604)
        _write(self.os_deb12, OS_DEBIAN_12)

    def _run_setup_check(self, model_f, os_f, arch="aarch64"):
        fn = _extract_fn(SETUP_SH, "check_target_platform")
        script = 'set -euo pipefail\nlog() { echo "LOG: $*"; }\n' + fn + "\ncheck_target_platform\n"
        env = dict(
            os.environ,
            PTH_MODEL_FILE=posix(model_f),
            PTH_OS_RELEASE=posix(os_f),
            PTH_ARCH=arch,
        )
        return subprocess.run(
            [self.bash, "-c", script], env=env, capture_output=True, text=True, encoding="utf-8", timeout=15
        )

    def _run_config_check(self, model_f, os_f, arch="aarch64"):
        fn = _extract_fn(CONFIG_SH, "check_target_os")
        script = "set -euo pipefail\n" + fn + "\ncheck_target_os\n"
        env = dict(
            os.environ,
            PTH_MODEL_FILE=posix(model_f),
            PTH_OS_RELEASE=posix(os_f),
            PTH_ARCH=arch,
        )
        return subprocess.run(
            [self.bash, "-c", script], env=env, capture_output=True, text=True, encoding="utf-8", timeout=15
        )

    def test_setup_accepts_pi5_pios_trixie_64bit(self):
        r = self._run_setup_check(self.pi5, self.os_trixie, "aarch64")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Platform ellenőrizve", r.stdout)

    def test_setup_rejects_ubuntu_and_requires_trixie(self):
        for os_f in (self.os_ubu2610, self.os_ubu2604):
            r = self._run_setup_check(self.pi5, os_f, "aarch64")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("Ubuntu", r.stderr)
            self.assertIn("trixie", r.stderr)
            self.assertNotIn("v0.4.0", r.stderr)

    def test_setup_rejects_debian12_32bit_and_pi4(self):
        r1 = self._run_setup_check(self.pi5, self.os_deb12, "aarch64")
        self.assertNotEqual(r1.returncode, 0)
        self.assertIn("trixie", r1.stderr)

        r2 = self._run_setup_check(self.pi5, self.os_trixie, "armv7l")
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("64 bites", r2.stderr)

        r3 = self._run_setup_check(self.pi4, self.os_trixie, "aarch64")
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn("Raspberry Pi 5", r3.stderr)

    def test_config_rejects_ubuntu_and_accepts_trixie(self):
        r_ok = self._run_config_check(self.pi5, self.os_trixie, "aarch64")
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)

        for os_f in (self.os_ubu2610, self.os_ubu2604):
            r_bad = self._run_config_check(self.pi5, os_f, "aarch64")
            self.assertNotEqual(r_bad.returncode, 0)
            self.assertIn("Ubuntu", r_bad.stderr)
            self.assertIn("trixie", r_bad.stderr)
            self.assertNotIn("v0.4.0", r_bad.stderr)


@needs_bash
class TestUbuntuUpdaterBlock(unittest.TestCase):
    """Meglévő Ubuntus gépen a beépített frissítő se stabil, se dev csatornán ne tegye fel ezt a változatot."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-ubu-upd-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.bash = _helpers.find_bash()
        self.os_ubu = os.path.join(self.tmp, "os-release-ubuntu")
        self.pi5 = os.path.join(self.tmp, "model-pi5")
        _write(self.os_ubu, OS_UBUNTU_2610)
        _write(self.pi5, "Raspberry Pi 5 Model B Rev 1.0\n")

    def test_new_root_app_update_blocks_ubuntu_on_stable_and_dev(self):
        home = os.path.join(self.tmp, "home")
        opt = os.path.join(self.tmp, "opt")
        state = os.path.join(self.tmp, "state")
        os.makedirs(home)
        os.makedirs(opt)
        os.makedirs(state)
        _write(os.path.join(opt, "VERSION"), "v0.4.0 1111111 2026-12-10\n")

        sb = _helpers.RootSandbox(subs={
            "STATE": posix(state),
            "APP_DIR": posix(opt),
            "APP_HOME_OVERRIDE": posix(home),
            "APP_LOCK_FILE": posix(os.path.join(state, "update.lock")),
            "OS_RELEASE_FILE": posix(self.os_ubu),
            "ARCH_OVERRIDE": "aarch64",
        })
        self.addCleanup(sb.cleanup)

        for chan, ref in (("stable", "v0.5.0"), ("dev", "dev")):
            rc, _out, err = sb.run(
                "app-update", chan, ref, "testuser",
                env={"SUDO_USER": "testuser"},
            )
            self.assertEqual(rc, 2, f"{chan}: várt rc=2, kapott {rc}, err={err}")
            self.assertIn("trixie", err)
            self.assertIn("Ubuntu", err)
            self.assertNotIn("v0.4.0", err)
            # Semmi nem változott, még a saját repo sem jött létre
            self.assertFalse(os.path.exists(os.path.join(state, "repo")))
            with open(os.path.join(opt, "VERSION"), encoding="utf-8") as f:
                self.assertIn("v0.4.0", f.read())

    @unittest.skipUnless(os.name == "posix", "valódi Linux git + app-update homokozó")
    def test_legacy_ubuntu_updater_rolls_back_on_stable_and_dev(self):
        """Meglévő (régi) Ubuntus frissítő futtatja az új Pi OS config.sh-t → az elutasítja és visszagörget."""
        # A régi (8719de4 vagy előtte lévő) frissítő kinyerése git-ből
        old_raw = subprocess.run(
            ["git", "-C", REPO, "show", "8719de4:src/pi5-touch-home-root"],
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        if old_raw.returncode != 0 or not old_raw.stdout.strip():
            self.skipTest("nincs 8719de4 commit a git előzményben")

        d = self.tmp
        bare = os.path.join(d, "remote.git")
        work = os.path.join(d, "work")
        home = os.path.join(d, "home")
        opt = os.path.join(d, "opt")
        state = os.path.join(d, "state")
        for p in (home, opt, state):
            os.makedirs(p)

        def git(*args, cwd=work):
            r = subprocess.run(
                ["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip()

        subprocess.run(["git", "init", "--bare", "-q", bare], check=True, timeout=15)
        subprocess.run(["git", "init", "-q", work], check=True, timeout=15)
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "T")

        # 1. Régi Ubuntus kiadás (v0.4.0): működő config.sh
        _write(os.path.join(work, "VERSION"), "0.4.0\n")
        _write(os.path.join(work, "packages.txt"), "pkg-old\n")
        _write(
            os.path.join(work, "config.sh"),
            f'#!/bin/bash\nprintf "v0.4.0 old 2026-12-10\\n" > "{opt}/VERSION"\n',
            0o755,
        )
        git("add", "-A")
        git("commit", "-q", "-m", "v0.4.0")
        git("branch", "-M", "main")
        git("tag", "v0.4.0")
        git("checkout", "-b", "dev")

        # 2. Új Pi OS változat: a valódi config.sh check_target_os ellenőrzésével az elején!
        # A régi pi5-touch-home-root törli a PTH_* env változókat, ezért a szimulált gép
        # /etc/os-release (Ubuntu) és /proc/device-tree/model (Pi 5) útvonalát itt adjuk meg.
        check_fn = _extract_fn(CONFIG_SH, "check_target_os")
        new_cfg = (
            "#!/bin/bash\nset -euo pipefail\n"
            f'export PTH_OS_RELEASE="{self.os_ubu}" PTH_ARCH="aarch64" PTH_MODEL_FILE="{self.pi5}"\n'
            + check_fn
            + "\ncheck_target_os\n"
            + f'printf "v0.5.0 pios 2026-12-20\\n" > "{opt}/VERSION"\n'
        )
        _write(os.path.join(work, "VERSION"), "0.5.0\n")
        _write(os.path.join(work, "packages.txt"), "pkg-pios\n")
        _write(os.path.join(work, "config.sh"), new_cfg, 0o755)
        git("add", "-A")
        git("commit", "-q", "-m", "v0.5.0 Pi OS")
        dev_sha = git("rev-parse", "HEAD")
        git("checkout", "main")
        git("merge", "--ff-only", "dev")
        git("tag", "v0.5.0")
        git("remote", "add", "origin", bare)
        git("push", "-q", "origin", "main", "dev", "--tags")

        # Régi Ubuntus /opt telepítés + régi frissítő a homokozóban
        _write(os.path.join(opt, "VERSION"), "v0.4.0 old 2026-12-10\n")
        _write(os.path.join(opt, "packages.txt"), "pkg-old\n")
        patched = old_raw.stdout
        for old_s, new_s in (
            ("STATE=/var/lib/pi5-touch-home", f"STATE={state}"),
            ("APP_DIR=/opt/pi5-touch-home", f"APP_DIR={opt}"),
            ("APP_REPO_URL=https://github.com/pegaverz/pi5-touch-home.git", f"APP_REPO_URL={bare}"),
            ("APP_BACKUPS=$STATE/backups", f"APP_BACKUPS={state}/backups"),
            ('APP_HOME_OVERRIDE=""', f'APP_HOME_OVERRIDE="{home}"'),
            ("APP_GIT_FILE_PROTO=never", "APP_GIT_FILE_PROTO=always"),
            ("APP_LOCK_FILE=/run/pi5-touch-home-update.lock", f"APP_LOCK_FILE={state}/update.lock"),
        ):
            patched = patched.replace(old_s, new_s, 1)
        old_root = os.path.join(opt, "pi5-touch-home-root")
        _write(old_root, patched, 0o755)

        env = dict(
            os.environ,
            SUDO_USER="testuser",
            PTH_OS_RELEASE=self.os_ubu,
            PTH_ARCH="aarch64",
            PTH_MODEL_FILE=self.pi5,
        )
        for chan, ref in (("stable", "v0.5.0"), ("dev", dev_sha)):
            r = subprocess.run(
                [self.bash, old_root, "app-update", chan, ref, "testuser"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertIn(
                r.returncode, (2, 3),
                f"{chan}: rollback (rc=2/3) várt, kapott {r.returncode}, err={r.stderr}",
            )
            self.assertIn("visszaállítva", r.stderr)
            self.assertIn("trixie", r.stderr)
            self.assertNotIn("v0.4.0", r.stderr)
            with open(os.path.join(opt, "VERSION"), encoding="utf-8") as f:
                self.assertIn("v0.4.0", f.read(), f"{chan}: a régi telepítésnek vissza kellett állnia")


@needs_bash
class TestPiosInstallHelpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-pios-hlp-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.bash = _helpers.find_bash()

    def test_retry_net_retries_three_times_and_succeeds_on_third(self):
        fn = _extract_fn(SETUP_SH, "retry_net")
        cnt_file = os.path.join(self.tmp, "cnt")
        script = (
            "set -euo pipefail\n"
            'warn() { echo "WARN: $*" >&2; }\n'
            + fn
            + f'\nflaky() {{ n=$(cat "{posix(cnt_file)}" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "{posix(cnt_file)}"; [ "$n" -ge 3 ]; }}\n'
            + 'retry_net "Teszt művelet" flaky\n'
        )
        r = subprocess.run(
            [self.bash, "-c", script],
            env=dict(os.environ, PTH_RETRY_DELAY="0"),
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(cnt_file, encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "3")

        # 3 sikertelen kísérlet után érthető magyar hibaüzenettel kilép
        script_fail = (
            "set -euo pipefail\n"
            'warn() { echo "WARN: $*" >&2; }\n'
            + fn
            + '\nretry_net "Csomag letöltése" false\n'
        )
        r2 = subprocess.run(
            [self.bash, "-c", script_fail],
            env=dict(os.environ, PTH_RETRY_DELAY="0"),
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("3 próbálkozás után sem sikerült", r2.stderr)

    def test_config_ensure_hu_locale_uncomments_and_is_idempotent(self):
        fn = _extract_fn(CONFIG_SH, "ensure_hu_locale")
        lgen = os.path.join(self.tmp, "locale.gen")
        _write(lgen, "# en_GB.UTF-8 UTF-8\n# hu_HU.UTF-8 UTF-8\n# de_DE.UTF-8 UTF-8\n")
        script = "set -euo pipefail\n" + fn + '\nensure_hu_locale "$1"\n'
        r = subprocess.run([self.bash, "-c", script, "sh", posix(lgen)],
                           capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(lgen, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("\nhu_HU.UTF-8 UTF-8\n", txt)
        self.assertNotIn("# hu_HU.UTF-8 UTF-8", txt)

        # Második futás nem duplázza
        r2 = subprocess.run([self.bash, "-c", script, "sh", posix(lgen)],
                            capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        with open(lgen, encoding="utf-8") as f:
            self.assertEqual(f.read().count("hu_HU.UTF-8 UTF-8"), 1)

    def test_config_pam_ensure_greetd_env_supports_debian_include_login(self):
        fn = _extract_fn(CONFIG_SH, "pam_ensure_greetd_env")
        pam_f = os.path.join(self.tmp, "greetd")
        bak_f = os.path.join(self.tmp, "state", "pam-greetd.bak")
        orig = "#%PAM-1.0\n@include login\n\n-auth optional pam_gnome_keyring.so\n"
        _write(pam_f, orig, 0o644)
        pam_line = "session required pam_env.so readenv=0 user_readenv=0 conffile=/etc/greetd/pi5-touch-home-pam-env.conf"
        script = (
            "set -euo pipefail\n"
            'warn() { echo "WARN: $*" >&2; }\n'
            + fn
            + '\npam_ensure_greetd_env "$1" "$2" "$3"\n'
        )
        r = subprocess.run([self.bash, "-c", script, "sh", posix(pam_f), posix(bak_f), pam_line],
                           capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(pam_f, encoding="utf-8") as f:
            updated = f.read()
        self.assertIn(pam_line + "\n@include login\n", updated)
        self.assertTrue(os.path.isfile(bak_f))

    @_helpers.posix_only("a zár fcntl")
    def test_fwcfg_sets_kernel8_and_cmdline_while_preserving_usb_max_current(self):
        cfg = os.path.join(self.tmp, "config.txt")
        cmd = os.path.join(self.tmp, "cmdline.txt")
        _write(cfg, "[pi5]\ndtoverlay=nospi10\n[all]\nusb_max_current_enable=1\n")
        _write(cmd, "console=serial0,115200 root=PARTUUID=123 rootwait\n")

        old_lock = os.environ.get("PTH_FWCFG_LOCK")
        os.environ["PTH_FWCFG_LOCK"] = os.path.join(self.tmp, "fw.lock")
        try:
            self.assertTrue(pth_fwcfg.set_values(cfg, [("kernel", "kernel8.img")]))
            self.assertFalse(pth_fwcfg.set_values(cfg, [("kernel", "kernel8.img")]))
            for tok in ("psi=1", "consoleblank=0", "cgroup_enable=memory", "cgroup_memory=1"):
                self.assertTrue(pth_fwcfg.cmdline_add(cmd, tok))
                self.assertFalse(pth_fwcfg.cmdline_add(cmd, tok))
        finally:
            if old_lock is None:
                os.environ.pop("PTH_FWCFG_LOCK", None)
            else:
                os.environ["PTH_FWCFG_LOCK"] = old_lock

        with open(cfg, encoding="utf-8") as f:
            cfg_txt = f.read()
        self.assertEqual(pth_fwcfg.usb_status(cfg_txt), "effective")
        self.assertEqual(pth_fwcfg.effective_value(cfg_txt, "kernel"), "kernel8.img")
        with open(cmd, encoding="utf-8") as f:
            cmd_txt = f.read()
        for tok in ("psi=1", "consoleblank=0", "cgroup_enable=memory", "cgroup_memory=1"):
            self.assertIn(tok, cmd_txt.split())


class TestRound2Fixes(unittest.TestCase):
    def test_platform_marker_and_app_update_clean_notes(self):
        import app_update

        plat_path = os.path.join(REPO, "PLATFORM")
        self.assertTrue(os.path.isfile(plat_path))
        with open(plat_path, encoding="utf-8") as f:
            plat_txt = f.read()
        self.assertTrue(app_update.platform_supports_target(plat_txt))
        self.assertFalse(app_update.platform_supports_target(""))
        self.assertFalse(app_update.platform_supports_target("ubuntu-26.10-arm64\n"))

        raw = (
            "## v0.5.0 – 2026-12-20\n"
            "### Újdonságok\n"
            "- **Pi OS átállás:** `kernel8.img` és *deb Chromium* ([részletek](https://example.com))\n"
            "- Második pont\n"
        )
        cleaned = app_update.clean_release_notes(raw)
        for bad in ("##", "**", "`", "https://example.com"):
            self.assertNotIn(bad, cleaned)
        self.assertIn("v0.5.0", cleaned)
        self.assertIn("• Pi OS átállás: kernel8.img és deb Chromium (részletek)", cleaned)
        self.assertIn("• Második pont", cleaned)

        # Friss git clone telepítésnél is felismeri a telepített commitot app-installed-ból
        with tempfile.TemporaryDirectory() as d:
            ver_f = os.path.join(d, "VERSION")
            inst_f = os.path.join(d, "app-installed")
            _write(ver_f, "v0.4.0\n")
            _write(inst_f, "abcdef1234567890abcdef1234567890abcdef12\n")
            info = app_update.read_installed_version(ver_f, installed_path=inst_f)
            self.assertEqual(info["version"], "v0.4.0")
            self.assertEqual(info["commit"], "abcdef1")

    def test_first_run_blocks_home_switcher_and_foreign_window_close(self):
        import navigation

        st = navigation.NavigationState()
        st.open_page("first_run")
        self.assertEqual(st.launcher_page, "first_run")
        # NavigationState.go_home és launcher_back(0) nem hagyhatja el a first_run-t
        st.go_home()
        self.assertEqual(st.launcher_page, "first_run")
        self.assertEqual(st.launcher_back(first_run_step=0).get("action"), "noop")
        self.assertEqual(st.launcher_page, "first_run")

        class _FakeApp:
            def __init__(self):
                self.page = "first_run"
                self.pages = []
                self.switcher_opened = 0

            def current_page_name(self):
                return self.page

            def nav_show_page(self, page, **_kw):
                self.page = page
                self.pages.append(page)

            def open_app_switcher(self):
                self.switcher_opened += 1

        app = _FakeApp()
        ctl = navigation.NavigationController(app)
        ctl.state.open_page("first_run")
        ctl.go_home(reason="waybar", minimize_windows=False)
        self.assertEqual(app.page, "first_run")
        self.assertEqual(app.pages, [])

        # Idegen ablak (pl. gcr-prompter) nyitása és bezárása nem szakíthatja meg a varázslót
        ctl.on_windows_changed([{"id": 1, "app_id": "gcr-prompter", "active": True, "minimized": False}])
        ctl.on_windows_changed([])
        self.assertEqual(app.page, "first_run")
        self.assertEqual(app.pages, [])
        ctl.on_switcher_open()
        self.assertEqual(ctl.state.launcher_page, "first_run")

    def test_android_ensure_core_desktops_creates_and_is_idempotent(self):
        import android

        with tempfile.TemporaryDirectory() as d:
            fake_home = os.path.join(d, "home")
            os.makedirs(fake_home)
            img_dir = os.path.join(d, "images")
            os.makedirs(img_dir)
            _write(os.path.join(img_dir, "system.img"), "x")
            _write(os.path.join(img_dir, "vendor.img"), "x")
            cfg = os.path.join(d, "waydroid.cfg")
            _write(cfg, f"[waydroid]\nimages_path = {img_dir}\n")
            old_cfg = android.WAYDROID_CFG
            old_img = android.IMAGE_DIRS
            android.WAYDROID_CFG = cfg
            android.IMAGE_DIRS = (img_dir,)
            try:
                created = android.ensure_core_desktops(home_dir=fake_home)
                self.assertEqual(created, 2)
                apps_dir = os.path.join(fake_home, ".local", "share", "applications")
                self.assertTrue(os.path.isfile(os.path.join(apps_dir, "waydroid.com.android.vending.desktop")))
                self.assertTrue(os.path.isfile(os.path.join(apps_dir, "waydroid.com.android.settings.desktop")))
                # Második futás idempotens
                self.assertEqual(android.ensure_core_desktops(home_dir=fake_home), 0)
            finally:
                android.WAYDROID_CFG = old_cfg
                android.IMAGE_DIRS = old_img

    def test_config_and_setup_round2_invariants(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            cfg = f.read()
        with open(SETUP_SH, encoding="utf-8") as f:
            stp = f.read()
        init_once = os.path.join(REPO, "src", "android-init-once.sh")
        self.assertTrue(os.path.isfile(init_once))
        with open(init_once, encoding="utf-8") as f:
            io_txt = f.read()

        self.assertIn("--password-store=basic", cfg)
        self.assertIn("Default_keyring.keyring", cfg)
        self.assertIn("SQUEEKBOARD_KEYBOARDSDIR", cfg)
        self.assertIn("waydroid-bin", cfg)
        self.assertIn("/usr/sbin/%s-nft", cfg)
        self.assertIn('install -m 644 "$SRC/PLATFORM" "$APP/PLATFORM"', cfg)
        self.assertIn("android-init-once.sh", cfg)
        self.assertIn("ensure-desktops", cfg)
        self.assertIn("pi5-touch-home-android-init.service", stp)
        self.assertIn("android_setup.py", io_txt)
        self.assertIn("systemctl disable pi5-touch-home-android-init.service", io_txt)

        if _helpers.find_bash():
            r = subprocess.run([_helpers.find_bash(), "-n", init_once],
                               capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_window_thumbs_prefers_wayland_capture_before_grim(self):
        import window_thumbs

        with tempfile.TemporaryDirectory() as d:
            called = []

            def fake_cap(out_path, app_id=None, identifier=None, scale=0.40, timeout=1.5):
                called.append((app_id, identifier))
                from PIL import Image
                im = Image.new("RGB", (64, 36), (20, 40, 60))
                for x in range(32):
                    for y in range(36):
                        im.putpixel((x, y), (220, 180, 40))
                im.save(out_path, format="PNG")
                return True

            old_test = os.environ.pop("PTH_TEST", None)
            old_wd = os.environ.get("WAYLAND_DISPLAY")
            os.environ["WAYLAND_DISPLAY"] = "wayland-test"
            orig_cap = getattr(window_thumbs.pth_toplevels, "capture_toplevel_png", None)
            orig_run = window_thumbs.subprocess.run
            grim_called = []
            try:
                window_thumbs.pth_toplevels.capture_toplevel_png = fake_cap
                window_thumbs.subprocess.run = lambda *a, **k: grim_called.append(a)
                res = window_thumbs.capture_window(
                    "win:org.gnome.calculator",
                    app_id="org.gnome.Calculator",
                    identifier="abc123",
                    is_active=True,
                    home_dir=d,
                )
                self.assertTrue(res and os.path.isfile(res))
                self.assertEqual(called, [("org.gnome.Calculator", "abc123")])
                self.assertEqual(grim_called, [])
            finally:
                if orig_cap is not None:
                    window_thumbs.pth_toplevels.capture_toplevel_png = orig_cap
                window_thumbs.subprocess.run = orig_run
                if old_test is not None:
                    os.environ["PTH_TEST"] = old_test
                if old_wd is None:
                    os.environ.pop("WAYLAND_DISPLAY", None)
                else:
                    os.environ["WAYLAND_DISPLAY"] = old_wd


if __name__ == "__main__":
    unittest.main()
