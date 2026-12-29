"""Tartós indítási védelem, opcionális modulok, PWA-szinkron és Chromium policy tesztjei."""
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

import _helpers

CONFIG_SH = os.path.join(_helpers.REPO, "config.sh")
if not os.path.isfile(CONFIG_SH):
    CONFIG_SH = os.path.join(os.path.dirname(_helpers.SRC), "config.sh")
PACKAGES_TXT = os.path.join(os.path.dirname(CONFIG_SH), "packages.txt")
PACK_CRX = os.path.join(os.path.dirname(CONFIG_SH), "scripts", "pack-crx.py")
if not os.path.isfile(PACK_CRX):
    PACK_CRX = os.path.join(_helpers.SRC, "pack-crx.py")
WATCHDOG_SH = os.path.join(_helpers.SRC, "launcher-watchdog.sh")


class TestResilienceAndPolicy(unittest.TestCase):
    def test_packages_txt_has_libgtk4_layer_shell0(self):
        with open(PACKAGES_TXT, encoding="utf-8") as f:
            pkgs = [ln.split("#", 1)[0].strip() for ln in f]
        self.assertIn("gir1.2-gtk4layershell-1.0", pkgs)
        self.assertIn("libgtk4-layer-shell0", pkgs)

    def test_optional_import_handles_missing_module_without_crash(self):
        logged = []
        ns = _helpers.load_defs(
            "launcher.py", ["_optional_import"],
            extra={"importlib": __import__("importlib"),
                   "log_exception": lambda *a: logged.append(a)},
        )
        self.assertIsNone(ns["_optional_import"]("pth_nonexistent_optional_mod_xyz"))
        self.assertEqual(len(logged), 1)
        self.assertIsNotNone(ns["_optional_import"]("json"))

    def test_safe_mode_crash_counter_and_error_tail(self):
        import safe_mode
        with tempfile.TemporaryDirectory() as d:
            cf = os.path.join(d, "crashes")
            with open(cf, "w", encoding="utf-8") as f:
                f.write("3\n")
            self.assertTrue(safe_mode.reset_crash_count(cf))
            with open(cf, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), "0")

            el = os.path.join(d, "errors.log")
            with open(el, "w", encoding="utf-8") as f:
                f.write("sor1\nsor2\nsor3\n")
            self.assertEqual(safe_mode.read_error_tail(el, max_lines=2), "sor2\nsor3")
            self.assertIn("nem olvasható", safe_mode.read_error_tail(os.path.join(d, "missing.log")))

    def test_chromium_policy_and_flags_disable_session_restore_prompt(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            cfg_txt = f.read()
        with open(os.path.join(_helpers.SRC, "chromium_pwa.py"), encoding="utf-8") as f:
            pwa_txt = f.read()
        self.assertIn("pi5-touch-home-launcher.service", cfg_txt)
        self.assertIn("launcher-watchdog.sh", cfg_txt)
        self.assertIn("a csomagtelepítés sikertelen", cfg_txt)
        self.assertIn("--disable-features=SessionRestoreInfobar", cfg_txt)
        self.assertIn("--hide-crash-restore-bubble", cfg_txt)
        self.assertIn("chromium_pwa.py", cfg_txt)
        self.assertIn("session_restore_infobar_times_shown", pwa_txt)
        self.assertIn("RestoreOnStartup", cfg_txt)

        if os.path.isfile(PACK_CRX):
            with open(PACK_CRX, encoding="utf-8") as f:
                pack_txt = f.read()
            self.assertIn('"RestoreOnStartup": 5', pack_txt)

    def test_sync_webapps_collects_desktop_and_fixes_icon(self):
        ns = _helpers.load_defs(
            "launcher.py",
            ["_find_webapp_png", "_atomic_write_if_changed", "sync_webapps"],
            extra={},
        )
        with tempfile.TemporaryDirectory() as d:
            home = d
            desk_dir = os.path.join(home, "Desktop")
            user_apps = os.path.join(home, ".local", "share", "applications")
            user_icons = os.path.join(home, ".local", "share", "icons", "hicolor")
            os.makedirs(desk_dir)
            os.makedirs(os.path.join(user_icons, "512x512", "apps"))

            stem = "chrome-cinhimbnkkaeohfgghhklpknlkffjgod-Default"
            icon_png = os.path.join(user_icons, "512x512", "apps", f"{stem}.png")
            with open(icon_png, "wb") as f:
                f.write(b"PNG")
            desk_src = os.path.join(desk_dir, f"{stem}.desktop")
            with open(desk_src, "w", encoding="utf-8") as f:
                f.write(
                    "[Desktop Entry]\n"
                    "Name=YouTube Music\n"
                    "Exec=/usr/bin/chromium --profile-directory=Default --app-id=cinhimbnkkaeohfgghhklpknlkffjgod\n"
                    f"Icon=/nonexistent/{stem}.png\n"
                )

            ns["USER_APPS"] = user_apps
            ns["USER_ICONS"] = user_icons
            ns["SYNC_MARK"] = "X-Pi5TouchHome-Sync=true"
            ns["webapp_desktop_dirs"] = lambda: [desk_dir]

            self.assertTrue(ns["sync_webapps"]())
            dst = os.path.join(user_apps, f"{stem}.desktop")
            self.assertTrue(os.path.isfile(dst))
            with open(dst, encoding="utf-8") as f:
                txt = f.read()
            self.assertIn(f"Icon={icon_png}", txt)
            self.assertIn("X-Pi5TouchHome-Sync=true", txt)
            # Második futás változás nélkül False
            self.assertFalse(ns["sync_webapps"]())
            # Forrás törlése után takarít
            os.remove(desk_src)
            self.assertTrue(ns["sync_webapps"]())
            self.assertFalse(os.path.exists(dst))


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "POSIX + bash szükséges")
class TestLauncherWatchdog(unittest.TestCase):
    def _base_env(self, d, fake_py, extra=None):
        cache = os.path.join(d, "cache")
        os.makedirs(cache, exist_ok=True)
        env = dict(os.environ)
        env.update({
            "XDG_CACHE_HOME": cache,
            "PTH_CRASH_FILE": os.path.join(cache, "launcher-crashes"),
            "PTH_ERROR_LOG": os.path.join(cache, "errors.log"),
            "PTH_LAUNCHER_SCRIPT": fake_py,
            "PTH_SAFE_MODE_SCRIPT": os.path.join(d, "safe.py"),
            "PTH_WATCHDOG_NO_WAYLAND": "1",
            "PTH_WATCHDOG_STABLE_SEC": "5",
            "PTH_WATCHDOG_MAX_FAILS": "3",
            "PTH_WATCHDOG_SESSION_WAIT_TENTHS": "4",
            "PTH_WATCHDOG_LOOP_SLEEP": "0.1",
            "PYTHON": shutil.which("python3") or "python3",
        })
        if extra:
            env.update(extra)
        return env, cache

    def _write(self, path, content):
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    def test_once_wayland_lost_session_alive_restarts_and_counts_crash(self):
        with tempfile.TemporaryDirectory() as d:
            fake = self._write(
                os.path.join(d, "fake.py"),
                "import sys\n"
                "sys.stderr.write('Gdk-Message: Lost connection to Wayland compositor.\\n')\n"
                "sys.exit(0)\n",
            )
            env, _cache = self._base_env(d, fake)
            r = subprocess.run(["bash", WATCHDOG_SH, "--once"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 1)
            self.assertIn("Lost connection to Wayland compositor", r.stderr)
            with open(env["PTH_CRASH_FILE"], encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), "1")
            with open(env["PTH_ERROR_LOG"], encoding="utf-8") as f:
                err_txt = f.read()
            self.assertIn("Wayland-kapcsolatvesztéssel", err_txt)

    def test_once_wayland_lost_session_stops_returns_zero_no_error(self):
        with tempfile.TemporaryDirectory() as d:
            rt = os.path.join(d, "rt")
            os.makedirs(rt)
            sock_holder = subprocess.Popen(
                [shutil.which("python3") or "python3", "-c",
                 "import os, socket, sys, time; p=sys.argv[1]; s=socket.socket(socket.AF_UNIX); s.bind(p); time.sleep(0.25); s.close(); os.unlink(p)",
                 os.path.join(rt, "wayland-0")],
            )
            try:
                fake = self._write(
                    os.path.join(d, "fake.py"),
                    "import sys\n"
                    "sys.stderr.write('Gdk-Message: Lost connection to Wayland compositor.\\n')\n"
                    "sys.exit(1)\n",
                )
                env, _cache = self._base_env(d, fake, {
                    "PTH_WATCHDOG_NO_WAYLAND": "0",
                    "XDG_RUNTIME_DIR": rt,
                    "WAYLAND_DISPLAY": "wayland-0",
                    "PTH_WATCHDOG_SESSION_WAIT_TENTHS": "15",
                })
                for _ in range(30):
                    if os.path.exists(os.path.join(rt, "wayland-0")):
                        break
                    time.sleep(0.05)
                r = subprocess.run(["bash", WATCHDOG_SH, "--once"], env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(r.returncode, 0)
                self.assertFalse(os.path.exists(env["PTH_CRASH_FILE"]))
                self.assertFalse(os.path.exists(env["PTH_ERROR_LOG"]))
            finally:
                sock_holder.wait(timeout=5)
                sock_p = os.path.join(rt, "wayland-0")
                if os.path.exists(sock_p):
                    os.unlink(sock_p)

    def test_once_rc_130_restarts_when_session_alive(self):
        with tempfile.TemporaryDirectory() as d:
            fake = self._write(
                os.path.join(d, "fake.py"),
                "import sys\nsys.stderr.write('sigint\\n')\nsys.exit(130)\n",
            )
            env, _cache = self._base_env(d, fake)
            r = subprocess.run(["bash", WATCHDOG_SH, "--once"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 1)
            self.assertIn("sigint", r.stderr)
            with open(env["PTH_CRASH_FILE"], encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), "1")
            with open(env["PTH_ERROR_LOG"], encoding="utf-8") as f:
                self.assertIn("rc=130", f.read())

    def test_once_rc_130_exits_zero_when_session_dead(self):
        with tempfile.TemporaryDirectory() as d:
            rt = os.path.join(d, "rt")
            os.makedirs(rt)
            fake = self._write(
                os.path.join(d, "fake.py"),
                "import os, sys\n"
                "os.unlink(os.environ['SOCK_PATH'])\n"
                "sys.exit(130)\n",
            )
            sock_p = os.path.join(rt, "wayland-0")
            import socket
            s = socket.socket(socket.AF_UNIX)
            s.bind(sock_p)
            try:
                env, _cache = self._base_env(d, fake, {
                    "PTH_WATCHDOG_NO_WAYLAND": "0",
                    "XDG_RUNTIME_DIR": rt,
                    "WAYLAND_DISPLAY": "wayland-0",
                    "SOCK_PATH": sock_p,
                })
                r = subprocess.run(["bash", WATCHDOG_SH, "--once"], env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(r.returncode, 0)
                self.assertFalse(os.path.exists(env["PTH_ERROR_LOG"]))
            finally:
                s.close()
                if os.path.exists(sock_p):
                    os.unlink(sock_p)

    def test_once_streams_stderr_live_preserves_stdout_and_cleans_orphans(self):
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "cache")
            pth_cache = os.path.join(cache, "pi5-touch-home")
            os.makedirs(pth_cache, exist_ok=True)
            orphan = os.path.join(pth_cache, ".launcher-stderr.999999")
            self._write(orphan, "regi szemet\n")
            go_file = os.path.join(d, "go")
            fake = self._write(
                os.path.join(d, "fake.py"),
                "import os, sys, time\n"
                "sys.stdout.write('stdout-ok\\n')\n"
                "sys.stdout.flush()\n"
                "sys.stderr.write('elo-stderr-sor\\n')\n"
                "sys.stderr.flush()\n"
                "for _ in range(50):\n"
                "    if os.path.exists(os.environ['GO_FILE']):\n"
                "        break\n"
                "    time.sleep(0.05)\n"
                "sys.exit(7)\n",
            )
            env, _ = self._base_env(d, fake, {"GO_FILE": go_file})
            env["PTH_CRASH_FILE"] = os.path.join(pth_cache, "launcher-crashes")
            env["PTH_ERROR_LOG"] = os.path.join(pth_cache, "errors.log")
            proc = subprocess.Popen(
                ["bash", WATCHDOG_SH, "--once"],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            seen_live = threading.Event()
            err_lines = []

            def _read_err():
                for ln in proc.stderr:
                    err_lines.append(ln)
                    if "elo-stderr-sor" in ln:
                        seen_live.set()

            t = threading.Thread(target=_read_err, daemon=True)
            t.start()
            try:
                self.assertTrue(seen_live.wait(timeout=3.0), "stderr sor nem jelent meg menet közben")
                self.assertIsNone(proc.poll(), "launcher még futnia kell, amikor a stderr látszik")
                self._write(go_file, "1")
                out = proc.stdout.read()
                rc = proc.wait(timeout=5)
                t.join(timeout=2)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
            self.assertEqual(rc, 1)
            self.assertIn("stdout-ok", out)
            self.assertFalse(os.path.exists(orphan), "az elárvult .launcher-stderr.* fájl törölve kell legyen")
            leftover = [n for n in os.listdir(pth_cache) if n.startswith(".launcher-stderr.")]
            self.assertEqual(leftover, [])
            with open(env["PTH_ERROR_LOG"], encoding="utf-8") as f:
                self.assertIn("rc=7", f.read())

    def test_loop_restarts_on_wayland_lost_and_rc_130_then_stops_on_session_end(self):
        with tempfile.TemporaryDirectory() as d:
            count_file = os.path.join(d, "count")
            rt = os.path.join(d, "rt")
            os.makedirs(rt)
            sock_p = os.path.join(rt, "wayland-0")
            import socket
            s = socket.socket(socket.AF_UNIX)
            s.bind(sock_p)
            try:
                fake = self._write(
                    os.path.join(d, "fake.py"),
                    "import os, sys\n"
                    "cf = os.environ['COUNT_FILE']\n"
                    "n = int(open(cf).read()) + 1 if os.path.exists(cf) else 1\n"
                    "open(cf, 'w').write(str(n))\n"
                    "if n == 1:\n"
                    "    sys.stderr.write('Lost connection to Wayland compositor.\\n')\n"
                    "    sys.exit(0)\n"
                    "if n == 2:\n"
                    "    sys.exit(130)\n"
                    "os.unlink(os.environ['SOCK_PATH'])\n"
                    "sys.stderr.write('Lost connection to Wayland compositor.\\n')\n"
                    "sys.exit(0)\n",
                )
                env, _ = self._base_env(d, fake, {
                    "PTH_WATCHDOG_NO_WAYLAND": "0",
                    "XDG_RUNTIME_DIR": rt,
                    "WAYLAND_DISPLAY": "wayland-0",
                    "SOCK_PATH": sock_p,
                    "COUNT_FILE": count_file,
                    "PTH_WATCHDOG_MAX_FAILS": "5",
                })
                r = subprocess.run(["bash", WATCHDOG_SH, "--loop"], env=env, capture_output=True, text=True, timeout=15)
                self.assertEqual(r.returncode, 0)
                with open(count_file, encoding="utf-8") as f:
                    self.assertEqual(f.read().strip(), "3")
                with open(env["PTH_CRASH_FILE"], encoding="utf-8") as f:
                    self.assertEqual(f.read().strip(), "2")
            finally:
                s.close()
                if os.path.exists(sock_p):
                    os.unlink(sock_p)

    def test_camera_video_crash_skips_safe_mode_and_keeps_marker(self):
        with tempfile.TemporaryDirectory() as d:
            cam_marker = os.path.join(d, "camera-video-active")
            self._write(cam_marker, "12345\n")
            fake = self._write(os.path.join(d, "fake.py"), "import sys; sys.exit(139)\n")
            env, _ = self._base_env(d, fake, {
                "PTH_CAM_VIDEO_ACTIVE_FILE": cam_marker,
                "PTH_WATCHDOG_MAX_FAILS": "1",
            })
            r = subprocess.run(["bash", WATCHDOG_SH, "--once"], env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(r.returncode, 1)
            self.assertTrue(os.path.exists(cam_marker), "a videójelzőnek meg kell maradnia az újrainduláshoz")
            self.assertFalse(os.path.exists(env["PTH_CRASH_FILE"]), "videós összeomlás nem növelheti a hibaszámlálót")
            with open(env["PTH_ERROR_LOG"], encoding="utf-8") as f:
                self.assertIn("kameravideó közben", f.read())


if __name__ == "__main__":
    unittest.main()
