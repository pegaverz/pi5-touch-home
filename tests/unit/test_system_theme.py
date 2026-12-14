"""3. rész egységtesztek: rendszer-szintű sötét mód (GTK, xdg-desktop-portal, Chromium, Android waydroid-night)."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest

import _helpers
import android
import system_theme

REPO = _helpers.REPO
CONFIG_SH = os.path.join(REPO, "config.sh")
PACKAGES_TXT = os.path.join(REPO, "packages.txt")
UNINSTALL_SH = os.path.join(_helpers.SRC, "pi5-touch-home-uninstall")

needs_bash = unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")


class TestSystemThemeUnit(unittest.TestCase):
    def test_gtk_values(self):
        self.assertEqual(system_theme.gtk_values("dark"), ("prefer-dark", "Adwaita-dark"))
        self.assertEqual(system_theme.gtk_values("light"), ("default", "Adwaita"))

    def test_apply_gtk_theme_skips_matching_and_sets_changed(self):
        calls = []

        def fake_run(cmd, timeout=5, env=None):
            calls.append(cmd)
            if cmd[:2] == ["gsettings", "get"]:
                if cmd[3] == "color-scheme":
                    return 0, "'default'\n", ""
                return 0, "'Adwaita'\n", ""
            return 0, "", ""

        # Világosra már minden egyezik → 0 set hívás
        self.assertTrue(system_theme.apply_gtk_theme("light", run_fn=fake_run))
        self.assertFalse(any(c[1] == "set" for c in calls))

        # Sötétre váltás → mindkét kulcs set-tel frissül
        calls.clear()
        self.assertTrue(system_theme.apply_gtk_theme("dark", run_fn=fake_run))
        sets = [(c[3], c[4]) for c in calls if c[1] == "set"]
        self.assertEqual(sets, [("color-scheme", "prefer-dark"), ("gtk-theme", "Adwaita-dark")])

    def test_apply_gtk_theme_handles_missing_gsettings_gracefully(self):
        def failing_run(cmd, timeout=5, env=None):
            return 1, "", "not found"

        self.assertFalse(system_theme.apply_gtk_theme("dark", run_fn=failing_run))

    def test_apply_android_theme_respects_state(self):
        calls = []

        def fake_run(cmd, timeout=20, env=None):
            calls.append(cmd)
            return 0, "", ""

        # Nincs Android telepítve → nem hív sudo-t
        self.assertTrue(system_theme.apply_android_theme(
            "dark", root_helper="/bin/true",
            is_installed_fn=lambda: False, state_fn=lambda: "RUNNING", run_fn=fake_run,
        ))
        self.assertEqual(calls, [])

        # STOPPED vagy FROZEN → nem indítja / nem ébreszti fel
        for st in ("STOPPED", "FROZEN"):
            self.assertTrue(system_theme.apply_android_theme(
                "dark", root_helper="/bin/true",
                is_installed_fn=lambda: True, state_fn=lambda s=st: s, run_fn=fake_run,
            ))
            self.assertEqual(calls, [])

        # Ha a Waydroid cgroup még nem jött létre (boot óta nem futott), _android_state STOPPED-ot ad
        with tempfile.TemporaryDirectory() as cg_td:
            self.assertEqual(system_theme._android_state(cgroup_root=cg_td), "STOPPED")
            self.assertTrue(system_theme.apply_android_theme(
                "dark", root_helper="/bin/true",
                is_installed_fn=lambda: True,
                state_fn=lambda: system_theme._android_state(cgroup_root=cg_td),
                run_fn=fake_run,
            ))
            self.assertEqual(calls, [])

        # RUNNING → hívja waydroid-night yes / no
        self.assertTrue(system_theme.apply_android_theme(
            "dark", root_helper="/opt/pi5-touch-home/pi5-touch-home-root",
            is_installed_fn=lambda: True, state_fn=lambda: "RUNNING", run_fn=fake_run,
        ))
        self.assertTrue(system_theme.apply_android_theme(
            "light", root_helper="/opt/pi5-touch-home/pi5-touch-home-root",
            is_installed_fn=lambda: True, state_fn=lambda: "RUNNING", run_fn=fake_run,
        ))
        self.assertEqual(calls, [
            ["sudo", "-n", "/opt/pi5-touch-home/pi5-touch-home-root", "waydroid-night", "yes"],
            ["sudo", "-n", "/opt/pi5-touch-home/pi5-touch-home-root", "waydroid-night", "no"],
        ])

    def test_async_coalescing_applies_latest_theme(self):
        applied = []
        entered = threading.Event()
        release = threading.Event()

        def fake_sync(tname, include_android=True):
            applied.append(tname)
            if len(applied) == 1:
                entered.set()
                release.wait(timeout=2.0)

        system_theme.sync_system_theme_async("dark", sync_fn=fake_sync)
        self.assertTrue(entered.wait(timeout=2.0))
        system_theme.sync_system_theme_async("light", sync_fn=fake_sync)
        system_theme.sync_system_theme_async("dark", sync_fn=fake_sync)
        system_theme.sync_system_theme_async("light", sync_fn=fake_sync)
        release.set()

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and len(applied) < 2:
            time.sleep(0.02)
        time.sleep(0.05)
        self.assertEqual(applied, ["dark", "light"])

    def test_android_night_mode_for_settings(self):
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "settings.json")
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"display": {"theme": "dark"}}, f)
            self.assertEqual(android.night_mode_for_settings(settings_path=sp), "yes")
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"display": {"theme": "light"}}, f)
            self.assertEqual(android.night_mode_for_settings(settings_path=sp), "no")

    def test_no_forced_web_contents_dark_and_portal_configured(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            cfg_txt = f.read()
        with open(PACKAGES_TXT, encoding="utf-8") as f:
            pkg_txt = f.read()
        with open(UNINSTALL_SH, encoding="utf-8") as f:
            un_txt = f.read()
        self.assertNotIn("WebContentsForceDark", cfg_txt)
        self.assertNotIn("enable-force-dark", cfg_txt)
        self.assertIn("xdg-desktop-portal", pkg_txt)
        self.assertIn("xdg-desktop-portal-gtk", pkg_txt)
        self.assertIn("/etc/xdg-desktop-portal/labwc-portals.conf", cfg_txt)
        self.assertIn("org.freedesktop.impl.portal.Settings=gtk", cfg_txt)
        self.assertIn("rm -f /etc/xdg-desktop-portal/labwc-portals.conf", un_txt)


@needs_bash
@_helpers.needs_nonroot_sandbox
class TestRootWaydroidNight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-wd-night-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.state = os.path.join(self.tmp, "state")
        self.lxc_dir = os.path.join(self.tmp, "lxc")
        os.makedirs(self.state)
        os.makedirs(self.lxc_dir)
        self.wd_cfg = os.path.join(self.tmp, "waydroid.cfg")
        self.wd_prop = os.path.join(self.tmp, "waydroid_base.prop")
        with open(self.wd_cfg, "w", encoding="utf-8") as f:
            f.write("[properties]\n")
        with open(self.wd_prop, "w", encoding="utf-8") as f:
            f.write("")

        self.sb = _helpers.RootSandbox(subs={
            "STATE": _helpers.posix(self.state),
            "WAYDROID_LXC_DIR": _helpers.posix(self.lxc_dir),
            "WAYDROID_CFG_FILE": _helpers.posix(self.wd_cfg),
            "WAYDROID_BASE_PROP_FILE": _helpers.posix(self.wd_prop),
            "WAYDROID_LOCK": _helpers.posix(os.path.join(self.tmp, "wd.lock")),
        })
        self.addCleanup(self.sb.cleanup)

        self.lxc_state_file = os.path.join(self.tmp, "lxc_state")
        self.cur_night_file = os.path.join(self.tmp, "cur_night")
        self.attach_log = os.path.join(self.tmp, "attach.log")
        self.sb.add_bin("waydroid", "#!/bin/sh\nexit 0\n")
        self.sb.add_bin("lxc-info", f"#!/bin/sh\ncat '{_helpers.posix(self.lxc_state_file)}'\n")
        self.sb.add_bin("lxc-attach", f"""#!/bin/sh
for a in "$@"; do :; done
case "$*" in
    *getprop*sys.boot_completed*)
        echo "1"
        exit 0
        ;;
esac
printf '%s\\n' "$*" >> '{_helpers.posix(self.attach_log)}'
if printf '%s' "$*" | grep -q 'cmd uimode night'; then
    cur="$(cat '{_helpers.posix(self.cur_night_file)}' 2>/dev/null || echo 'Night mode: no')"
    echo "$cur"
fi
exit 0
""")

    def test_rejects_invalid_arguments(self):
        for args in ((), ("auto",), ("yes;id",), ("1",), ("true",), ("yes", "extra"), ("--yes",)):
            rc, _out, _err = self.sb.run("waydroid-night", *args)
            self.assertEqual(rc, 64, f"Hibás argumentum átment: {args}")

    def test_stopped_or_frozen_skips_without_waking(self):
        for st in ("STOPPED", "FROZEN"):
            with open(self.lxc_state_file, "w", encoding="utf-8") as f:
                f.write(st + "\n")
            rc, _out, err = self.sb.run("waydroid-night", "yes")
            self.assertEqual(rc, 0, err)
            self.assertFalse(os.path.exists(self.attach_log))

    def test_running_applies_night_mode(self):
        with open(self.lxc_state_file, "w", encoding="utf-8") as f:
            f.write("RUNNING\n")
        with open(self.cur_night_file, "w", encoding="utf-8") as f:
            f.write("Night mode: no\n")
        rc, _out, err = self.sb.run("waydroid-night", "yes")
        self.assertEqual(rc, 0, err)
        with open(self.attach_log, encoding="utf-8") as f:
            log = f.read()
        self.assertIn("cmd uimode night 'yes'", log)


if __name__ == "__main__":
    unittest.main()
