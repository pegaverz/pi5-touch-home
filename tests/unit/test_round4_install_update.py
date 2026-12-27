"""4. kör egységtesztek: friss Raspberry Pi OS Lite telepítés és alkalmazásfrissítés (M1, M12, KO15, KO19, A7)."""
import os
import re
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

import _helpers
import post_update

REPO = _helpers.REPO
SETUP_SH = os.path.join(REPO, "setup.sh")
CONFIG_SH = os.path.join(REPO, "config.sh")
ANDROID_SH = os.path.join(REPO, "android.sh")
PACKAGES_TXT = os.path.join(REPO, "packages.txt")
ROOT_HELPER = os.path.join(_helpers.SRC, "pi5-touch-home-root")


def _extract_fn(path, fn_name):
    """Kivág egy oszlop 0-s bash függvényt (fn_name() { ... }) a szkriptből."""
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


class TestM1Packages(unittest.TestCase):
    def test_packages_txt_contains_gtk3_gir_for_splitter(self):
        with open(PACKAGES_TXT, encoding="utf-8") as f:
            pkgs = [ln.split("#", 1)[0].strip() for ln in f if ln.split("#", 1)[0].strip()]
        self.assertIn("gir1.2-gtk-3.0", pkgs)
        self.assertIn("gir1.2-gtk-4.0", pkgs)
        self.assertIn("gir1.2-gtk4layershell-1.0", pkgs)


class TestM12SetupAndConfig(unittest.TestCase):
    @_helpers.posix_only("a rendszer python3-ját használja")
    def test_setup_waydroid_repo_writes_trixie_sources_and_keyring(self):
        fn_retry = _extract_fn(SETUP_SH, "retry_net")
        fn = _extract_fn(SETUP_SH, "setup_waydroid_repo")
        with tempfile.TemporaryDirectory() as d:
            keyring = os.path.join(d, "keyrings", "waydroid.gpg")
            sources = os.path.join(d, "sources.list.d", "waydroid.sources")
            fake_bin = os.path.join(d, "bin")
            os.makedirs(fake_bin)
            curl_bin = os.path.join(fake_bin, "curl")
            # Szimulált nyers OpenPGP bináris kulcs (0x99 magic bájt, >= 64 bájt)
            with open(curl_bin, "w", encoding="utf-8", newline="\n") as f:
                f.write(
                    "#!/bin/sh\n"
                    "out=''\n"
                    "while [ $# -gt 0 ]; do\n"
                    "  if [ \"$1\" = '-o' ]; then out=\"$2\"; shift 2; continue; fi\n"
                    "  shift\n"
                    "done\n"
                    "{ printf '\\231\\001\\215'; head -c 80 /dev/zero | tr '\\0' A; } > \"$out\"\n"
                )
            os.chmod(curl_bin, 0o755)
            script = (
                "set -eEuo pipefail\n"
                'warn() { echo "WARN: $*" >&2; }\n'
                f'WAYDROID_KEYRING="{keyring}"\n'
                f'WAYDROID_SOURCES="{sources}"\n'
                + fn_retry + "\n" + fn
                + "\nsetup_waydroid_repo\n"
            )
            env = dict(os.environ, PTH_RETRY_DELAY="0", PATH=fake_bin + ":/usr/bin:/bin")
            r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.isfile(keyring))
            with open(sources, encoding="utf-8") as f:
                txt = f.read()
            self.assertIn("Suites: trixie", txt)
            self.assertIn("URIs: https://repo.waydro.id/", txt)
            self.assertIn(f"Signed-By: {keyring}", txt)

    @_helpers.posix_only("a szkript a jelszófájlt olvassa (pwd)")
    def test_setup_write_greetd_config_from_scratch_and_update(self):
        fn = _extract_fn(SETUP_SH, "write_greetd_config")
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "greetd", "config.toml")
            script = "set -eEuo pipefail\n" + fn + '\nwrite_greetd_config "$1" "$2"\n'

            # 1. Hiányzó config.toml → teljes, érvényes greetd konfiguráció
            r = subprocess.run(["bash", "-c", script, "sh", cfg, "tesztuser"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(cfg, encoding="utf-8") as f:
                txt = f.read()
            self.assertIn("[terminal]\nvt = 7\n", txt)
            self.assertIn("[default_session]\n", txt)
            self.assertIn('[initial_session]\ncommand = "/opt/pi5-touch-home/start-session"\nuser = "tesztuser"\n', txt)
            self.assertEqual(stat.S_IMODE(os.stat(cfg).st_mode), 0o644)

            # 2. Meglévő config.toml egyedi [terminal]-lal → megőrzi, csak [initial_session] frissül
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(
                    "[terminal]\nvt = 1\n\n"
                    '[default_session]\ncommand = "agreety --cmd /bin/sh"\nuser = "_greetd"\n\n'
                    '[initial_session]\ncommand = "/regi/parancs"\nuser = "regi"\n'
                )
            r2 = subprocess.run(["bash", "-c", script, "sh", cfg, "ujuser"],
                                capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            with open(cfg, encoding="utf-8") as f:
                txt2 = f.read()
            self.assertIn("[terminal]\nvt = 1\n", txt2)
            self.assertIn('user = "_greetd"', txt2)
            self.assertIn('command = "/opt/pi5-touch-home/start-session"\nuser = "ujuser"\n', txt2)
            self.assertNotIn("/regi/parancs", txt2)
            # Nincs hátramaradt ideiglenes fájl
            self.assertEqual(os.listdir(os.path.dirname(cfg)), ["config.toml"])

    def test_setup_err_trap_rolls_back_partial_changes(self):
        fn = _extract_fn(SETUP_SH, "on_setup_err")
        with tempfile.TemporaryDirectory() as d:
            bin_d = os.path.join(d, "bin")
            os.makedirs(bin_d)
            sc_log = os.path.join(d, "systemctl.log")
            sc_bin = os.path.join(bin_d, "systemctl")
            with open(sc_bin, "w", encoding="utf-8") as f:
                f.write(f"#!/bin/sh\necho \"$*\" >> '{sc_log}'\nexit 0\n")
            os.chmod(sc_bin, 0o755)

            gcfg = os.path.join(d, "config.toml")
            gbak = gcfg + ".pth-bak"
            cloud_dis = os.path.join(d, "cloud-init.disabled")
            with open(gcfg, "w", encoding="utf-8") as f:
                f.write("FELKESZ\n")
            with open(gbak, "w", encoding="utf-8") as f:
                f.write("EREDETI\n")
            with open(cloud_dis, "w", encoding="utf-8") as f:
                f.write("disabled\n")

            script = (
                "set -eEuo pipefail\n"
                'SETUP_STEP="5/8 Teszt"\n'
                "SETUP_MASKED_UNITS=(sleep.target suspend.target)\n"
                "SETUP_CREATED_CLOUD_DISABLED=1\n"
                "GREETD_CFG_TOUCHED=1\n"
                "GREETD_CFG_EXISTED=1\n"
                f'GREETD_CFG="{gcfg}"\n'
                f'GREETD_CFG_BAK="{gbak}"\n'
                f'CLOUD_DISABLED_FILE="{cloud_dis}"\n'
                f'WAYDROID_KEYRING="{os.path.join(d, "wd.gpg")}"\n'
                f'WAYDROID_SOURCES="{os.path.join(d, "wd.sources")}"\n'
                + fn
                + '\ntrap \'on_setup_err "$LINENO" "$?"\' ERR\n'
                "false\n"
            )
            env = dict(os.environ, PATH=f"{bin_d}:{os.environ.get('PATH', '/usr/bin:/bin')}")
            r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("5/8 Teszt", r.stderr)
            with open(gcfg, encoding="utf-8") as f:
                self.assertEqual(f.read(), "EREDETI\n")
            self.assertFalse(os.path.exists(cloud_dis))
            with open(sc_log, encoding="utf-8") as f:
                sc_out = f.read()
            self.assertIn("unmask sleep.target", sc_out)
            self.assertIn("unmask suspend.target", sc_out)

    def test_config_pam_ensure_greetd_env_atomic_and_backup(self):
        fn = _extract_fn(CONFIG_SH, "pam_ensure_greetd_env")
        with tempfile.TemporaryDirectory() as d:
            pam_f = os.path.join(d, "greetd")
            bak_f = os.path.join(d, "state", "pam-greetd.bak")
            orig = "#%PAM-1.0\n@include common-auth\n@include common-session\nsession optional pam_keyinit.so\n"
            with open(pam_f, "w", encoding="utf-8") as f:
                f.write(orig)
            os.chmod(pam_f, 0o644)

            pam_line = "session required pam_env.so readenv=0 user_readenv=0 conffile=/etc/greetd/pi5-touch-home-pam-env.conf"
            script = (
                "set -euo pipefail\n"
                'warn() { echo "WARN: $*" >&2; }\n'
                + fn
                + '\npam_ensure_greetd_env "$1" "$2" "$3"\n'
            )
            r = subprocess.run(["bash", "-c", script, "sh", pam_f, bak_f, pam_line],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(pam_f, encoding="utf-8") as f:
                updated = f.read()
            self.assertIn(pam_line + "\n@include common-session\n", updated)
            self.assertTrue(os.path.isfile(bak_f))
            with open(bak_f, encoding="utf-8") as f:
                self.assertEqual(f.read(), orig)
            _helpers.assert_mode(self, pam_f, 0o644)

            # Második futás idempotens (nem dupláz, backup eredeti marad)
            r2 = subprocess.run(["bash", "-c", script, "sh", pam_f, bak_f, pam_line],
                                capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            with open(pam_f, encoding="utf-8") as f:
                self.assertEqual(f.read().count("pi5-touch-home-pam-env.conf"), 1)
            # Nincs hátramaradt ideiglenes fájl
            self.assertEqual(sorted(os.listdir(d)), ["greetd", "state"])

    def test_setup_uses_deb_chromium_and_no_sed_i_on_pam_greetd(self):
        with open(SETUP_SH, encoding="utf-8") as f:
            setup_txt = f.read()
        with open(CONFIG_SH, encoding="utf-8") as f:
            cfg_txt = f.read()
        self.assertNotIn("install snapd", setup_txt)
        self.assertNotIn("snap install chromium", setup_txt)
        self.assertIn("kernel=kernel8.img", setup_txt)
        self.assertIn("usb_max_current_enable=1", setup_txt)
        self.assertIn("usb_max_current_enable=1", cfg_txt)
        self.assertIn("/etc/chromium.d/99-pi5-touch-home", cfg_txt)
        self.assertNotIn("sed -i", cfg_txt[cfg_txt.index("pam_ensure_greetd_env"):])


class TestKO15PostUpdate(unittest.TestCase):
    def test_reload_session_restarts_fullscreen_watch(self):
        calls = []
        logs = []
        with mock.patch.object(post_update, "_run", side_effect=lambda cmd, *a, **kw: (calls.append(cmd), 0)[1]), \
             mock.patch.object(post_update, "_labwc_pid", return_value=4242), \
             mock.patch.object(post_update, "_speaker_busy", return_value=False), \
             mock.patch.object(post_update, "_log", side_effect=logs.append):
            post_update.reload_session()
        pkill_patterns = [
            cmd[-1] for cmd in calls
            if len(cmd) >= 2 and cmd[0] == "pkill"
        ]
        self.assertTrue(
            any("fullscreen_watch[.]py" in pat for pat in pkill_patterns),
            f"fullscreen_watch.py nem szerepel a pkill hívásokban: {pkill_patterns}",
        )
        self.assertTrue(any("keyclick[.]py" in pat for pat in pkill_patterns))
        # az alsó sáv: előbb a régi munkamenet waybar-hurka áll le, aztán indul a saját sáv; a waybart az tünteti el
        loop = next(i for i, cmd in enumerate(calls) if cmd[0] == "pkill" and "waybar -c" in cmd[-1])
        self.assertLess(loop, calls.index(["systemctl", "--user", "restart", post_update.BAR_UNIT]))
        self.assertNotIn("waybar", pkill_patterns)
        self.assertIn("lisgd", pkill_patterns)
        self.assertTrue(any("teljes képernyő figyelő" in msg for msg in logs))


class TestKO19FingerprintAndWaydroidLock(unittest.TestCase):
    def test_sys_fingerprint_detects_systemd_unit_and_sysctl_changes(self):
        fn = _extract_fn(ROOT_HELPER, "sys_fingerprint")
        with tempfile.TemporaryDirectory() as d:
            app_d = os.path.join(d, "opt")
            etc_d = os.path.join(d, "etc")
            os.makedirs(os.path.join(etc_d, "sysctl.d"))
            os.makedirs(os.path.join(etc_d, "systemd", "system", "waydroid-container.service.d"))
            os.makedirs(os.path.join(etc_d, "systemd", "user"))

            sysctl_f = os.path.join(etc_d, "sysctl.d", "99-pi5-touch-home-waydroid.conf")
            unit_f = os.path.join(etc_d, "systemd", "system", "pi5-touch-home-update-recover.service")
            dropin_f = os.path.join(etc_d, "systemd", "system", "waydroid-container.service.d", "10-pi5-touch-home.conf")
            with open(sysctl_f, "w", encoding="utf-8") as f:
                f.write("net.ipv4.ip_forward = 1\n")
            with open(unit_f, "w", encoding="utf-8") as f:
                f.write("[Unit]\nDescription=v1\n")
            with open(dropin_f, "w", encoding="utf-8") as f:
                f.write("[Service]\nExecStop=/bin/true\n")

            def fp():
                script = f'APP_DIR="{app_d}"\nSYS_ETC_DIR="{etc_d}"\n' + fn + "\nsys_fingerprint\n"
                r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
                return r.stdout

            fp1 = fp()
            self.assertIn("99-pi5-touch-home-waydroid.conf", fp1)
            self.assertIn("pi5-touch-home-update-recover.service", fp1)
            self.assertIn("10-pi5-touch-home.conf", fp1)

            # systemd unit módosítás → megváltozik az ujjlenyomat
            with open(unit_f, "w", encoding="utf-8") as f:
                f.write("[Unit]\nDescription=v2\n")
            fp2 = fp()
            self.assertNotEqual(fp1, fp2)

            # sysctl fájl módosítás → megváltozik az ujjlenyomat
            with open(sysctl_f, "w", encoding="utf-8") as f:
                f.write("net.ipv4.ip_forward = 1\n# mod\n")
            fp3 = fp()
            self.assertNotEqual(fp2, fp3)

    def test_config_sh_waydroid_block_uses_waydroid_lock(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r'WAYDROID_LOCK=/run/pi5-touch-home-waydroid\.lock.*?lxc-freeze', txt, re.S)
        self.assertIsNotNone(m, "A config.sh Waydroid blokkja nem használ WAYDROID_LOCK zárat")
        block = m.group(0)
        self.assertIn("flock -w 20 9", block)
        self.assertIn("9>&-", block)


class TestA7AndroidShOnDemand(unittest.TestCase):
    def test_android_sh_respects_dbus_on_demand_activation(self):
        with open(ANDROID_SH, encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r'(if \[ -f "\$\{PTH_WAYDROID_DBUS_SVC.*?^fi)', txt, re.M | re.S)
        self.assertIsNotNone(m, "Hiányzik a D-Bus on-demand blokk az android.sh-ból")
        snippet = m.group(1)

        with tempfile.TemporaryDirectory() as d:
            bin_d = os.path.join(d, "bin")
            os.makedirs(bin_d)
            sc_log = os.path.join(d, "sc.log")
            sc_bin = os.path.join(bin_d, "systemctl")
            with open(sc_bin, "w", encoding="utf-8") as f:
                f.write(
                    "#!/bin/sh\n"
                    f"echo \"$*\" >> '{sc_log}'\n"
                    'if [ "$1" = is-enabled ]; then echo enabled; exit 0; fi\n'
                    "exit 0\n"
                )
            os.chmod(sc_bin, 0o755)
            dbus_f = os.path.join(d, "id.waydro.Container.service")
            with open(dbus_f, "w", encoding="utf-8") as f:
                f.write("[D-BUS Service]\n")
            state_d = os.path.join(d, "state")
            os.makedirs(state_d)
            dis_f = os.path.join(state_d, "disabled-units")
            with open(dis_f, "w", encoding="utf-8") as f:
                f.write("# lista\n")

            env = dict(os.environ, PATH=f"{bin_d}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                       PTH_WAYDROID_DBUS_SVC=dbus_f)
            r = subprocess.run(["bash", "-c", f'set -euo pipefail\nSTATE="{state_d}"\n' + snippet],
                               env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(sc_log, encoding="utf-8") as f:
                log1 = f.read()
            self.assertIn("disable waydroid-container.service", log1)
            self.assertNotIn("enable --now", log1)
            with open(dis_f, encoding="utf-8") as f:
                self.assertIn("disable waydroid-container.service", f.read())

            # D-Bus aktiválási fájl hiányában visszaáll enable --now-ra
            os.unlink(sc_log)
            env2 = dict(env, PTH_WAYDROID_DBUS_SVC=os.path.join(d, "missing"))
            r2 = subprocess.run(["bash", "-c", f'set -euo pipefail\nSTATE="{state_d}"\n' + snippet],
                                env=env2, capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            with open(sc_log, encoding="utf-8") as f:
                log2 = f.read()
            self.assertIn("enable --now waydroid-container.service", log2)


class TestB06ConfigAndUninstallHardening(unittest.TestCase):
    def test_config_sh_uses_as_user_for_settings_and_runuser_for_waydroid(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            txt = f.read()
        for key in ("timezone", "power_supply", "speaker.enabled", "smb.enabled"):
            self.assertIn(f'as_user python3 "$APP/settings.py" get {key}', txt)
        self.assertNotRegex(txt, r'\bsu\s+-\s+"\$U"')
        self.assertIn('runuser -u "$U" -- waydroid session stop', txt)

    def test_uninstall_checks_symlink_and_targets_user_on_pkill(self):
        uninst = os.path.join(_helpers.SRC, "pi5-touch-home-uninstall")
        with open(uninst, encoding="utf-8") as f:
            txt = f.read()
        for ln in txt.splitlines():
            if "pkill " in ln:
                self.assertTrue(
                    '-u "$U"' in ln or '-u root' in ln,
                    f"pkill-ből hiányzik a -u célzás: {ln}",
                )
        self.assertIn('[ ! -L "$df" ] && [ -f "$df" ]', txt)

        # Valós symlink védelmi teszt bash-ban a kinyert .desktop törlő ciklussal
        bash = _helpers.find_bash()
        if bash:
            m = re.search(r'for df in "\$H/\.local/share/applications"/\*\.desktop; do.*?done', txt, re.S)
            self.assertIsNotNone(m)
            with tempfile.TemporaryDirectory() as d:
                apps_d = os.path.join(d, ".local", "share", "applications")
                os.makedirs(apps_d)
                secret = os.path.join(d, "secret.desktop")
                real_tile = os.path.join(apps_d, "tile.desktop")
                link_tile = os.path.join(apps_d, "evil.desktop")
                with open(secret, "w", encoding="utf-8") as f:
                    f.write("X-Pi5TouchHome-Tile=true\n")
                with open(real_tile, "w", encoding="utf-8") as f:
                    f.write("X-Pi5TouchHome-Tile=true\n")
                if not _helpers.CAN_SYMLINK:
                    self.skipTest(_helpers.NO_SYMLINK)
                os.symlink(secret, link_tile)
                subprocess.run(
                    [bash, "-c", f'set -euo pipefail\nH="{_helpers.posix(d)}"\n' + m.group(0)],
                    check=True, timeout=10,
                )
                self.assertFalse(os.path.exists(real_tile))
                self.assertTrue(os.path.islink(link_tile))
                self.assertTrue(os.path.exists(secret))


class TestRound5T01T02T03(unittest.TestCase):
    def test_t01_uninstall_cleans_theme_processes_and_reloads_user_daemon(self):
        uninst = os.path.join(_helpers.SRC, "pi5-touch-home-uninstall")
        with open(uninst, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn('if [ -d "$H/.local/share/themes/pi5-touch-home" ] && [ ! -L "$H/.local/share/themes/pi5-touch-home" ]; then', txt)
        self.assertIn('systemctl --machine="$U@" --user daemon-reload', txt)
        for proc in ("fullscreen_watch.py", "osk_proxy.py", "waybar_nav.py", "android_sleep.py", "lisgd"):
            self.assertIn(proc, txt)
        # Előbb az újraindító hurkok, utána a folyamatok
        i_loop = txt.index('pkill -u "$U" -f "while kill -0 ')
        i_kc = txt.index('pkill -u "$U" -f "$APP/keyclick.py"')
        self.assertLess(i_loop, i_kc)

        # Homokozós symlink-védelmi teszt a tématörléshez
        bash = _helpers.find_bash()
        if bash and os.name == "posix":
            with tempfile.TemporaryDirectory() as d:
                real_theme = os.path.join(d, "home1", ".local", "share", "themes", "pi5-touch-home")
                os.makedirs(real_theme)
                target = os.path.join(d, "secret_dir")
                os.makedirs(target)
                link_parent = os.path.join(d, "home2", ".local", "share", "themes")
                os.makedirs(link_parent)
                os.symlink(target, os.path.join(link_parent, "pi5-touch-home"))
                snip = (
                    'if [ -d "$H/.local/share/themes/pi5-touch-home" ] && '
                    '[ ! -L "$H/.local/share/themes/pi5-touch-home" ]; then '
                    'rm -rf -- "$H/.local/share/themes/pi5-touch-home"; fi'
                )
                subprocess.run([bash, "-c", f'H="{os.path.join(d, "home1")}"\n{snip}'], check=True, timeout=5)
                subprocess.run([bash, "-c", f'H="{os.path.join(d, "home2")}"\n{snip}'], check=True, timeout=5)
                self.assertFalse(os.path.exists(real_theme))
                self.assertTrue(os.path.isdir(target))

    def test_t02_post_update_restarts_vnc_guard_without_touching_wayvnc(self):
        from unittest import mock
        import post_update

        cmds = []
        with mock.patch.object(post_update, "_run", side_effect=lambda cmd, *_a, **_kw: (cmds.append(cmd), 0)[1]), \
             mock.patch.object(post_update, "_labwc_pid", return_value=None), \
             mock.patch.object(post_update, "_log", return_value=None), \
             mock.patch.object(post_update, "_speaker_busy", return_value=False), \
             mock.patch.object(post_update.os.path, "isfile", return_value=True):
            post_update.reload_session()
        i_kill = next(i for i, c in enumerate(cmds) if c[0] == "pkill" and "-HUP" in c and any("vnc_guard" in x for x in c))
        i_ens = next(i for i, c in enumerate(cmds) if any("vnc_guard.py" in x for x in c) and "--ensure" in c)
        self.assertLess(i_kill, i_ens)
        self.assertFalse(any(c[0] == "pkill" and "wayvnc" in c for c in cmds))

    def test_t03_sys_fingerprint_includes_new_files_and_symlinks(self):
        src = os.path.join(_helpers.SRC, "pi5-touch-home-root")
        with open(src, encoding="utf-8") as f:
            txt = f.read()
        for path in (
            "xdg-desktop-portal/labwc-portals.conf",
            "apt/apt.conf.d/99pi5-touch-home-display-manager",
            "systemd/user/pi5-touch-home-speaker.service",
            "systemd/user/waybar.service",
        ):
            self.assertIn(path, txt)
        self.assertIn('readlink -- "$f"', txt)


if __name__ == "__main__":
    unittest.main()
