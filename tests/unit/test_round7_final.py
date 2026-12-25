"""7. kör unit tesztek: M5, M13, KO8, KO9, KO10, KO14, KO17, KO21, KO22, KO23,
U2, A1, A6, A8, A9, A10, A11 (GTK / PIL nélkül futtatható)."""
import ast
import importlib.util
import os
import shutil
import socket
import ssl
import tempfile
import threading
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android
import app_icons
import app_update
import design
import display
import locate
import nav
import pth_fwcfg
import settings
import speaker
import toplevels
import waydroid_input

REPO_ROOT = _helpers.REPO


def _read(rel_path):
    with open(os.path.join(REPO_ROOT, rel_path), encoding="utf-8") as f:
        return f.read()


class TestM5SpeakerSecurity(unittest.TestCase):
    def test_tls_context_verifies_public_hosts_by_default(self):
        ctx_pub = speaker._tls_context(require_private=False)
        self.assertEqual(ctx_pub.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx_pub.check_hostname)

        ctx_lan = speaker._tls_context(require_private=True)
        self.assertEqual(ctx_lan.verify_mode, ssl.CERT_NONE)
        self.assertFalse(ctx_lan.check_hostname)

        ctx_lan_strict = speaker._tls_context(require_private=True, verify_tls=True)
        self.assertEqual(ctx_lan_strict.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx_lan_strict.check_hostname)

    def test_client_allowed_rejects_reserved_and_doc_ranges(self):
        for ok in ("127.0.0.1", "10.0.0.5", "172.16.1.2", "192.168.1.5",
                   "169.254.1.2", "100.64.0.1", "::1", "fd00::1", "fe80::1%eth0"):
            self.assertTrue(speaker.client_allowed(ok), ok)
        for bad in ("8.8.8.8", "192.0.2.1", "198.51.100.1", "198.18.0.1",
                    "240.0.0.1", "0.0.0.0", "224.0.0.1", "2001:4860:4860::8888"):
            self.assertFalse(speaker.client_allowed(bad), bad)

    def test_config_tls_verify_and_0600_creation(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "speaker.json")
            cfg = speaker.load_config(p)
            self.assertIsNone(cfg["tls_verify"])
            _helpers.assert_mode(self, p, 0o600)
            cfg["tls_verify"] = True
            saved = speaker.save_config(cfg, p)
            self.assertTrue(saved["tls_verify"])
            self.assertTrue(speaker.load_config(p)["tls_verify"])


class TestM13AppIconsSSRF(unittest.TestCase):
    def test_url_allowed_blocks_local_and_private_dns(self):
        self.assertFalse(app_icons._url_allowed("http://127.0.0.1:8124/play", allow_local=False))
        self.assertFalse(app_icons._url_allowed("http://192.168.1.10/icon.png", allow_local=False))
        self.assertFalse(app_icons._url_allowed("http://169.254.169.254/latest", allow_local=False))
        self.assertFalse(app_icons._url_allowed("http://100.64.0.1/icon.png", allow_local=False))
        self.assertTrue(app_icons._url_allowed("http://192.168.1.10/icon.png", allow_local=True))

        rebind = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
        with mock.patch("app_icons.socket.getaddrinfo", return_value=rebind):
            self.assertFalse(app_icons._url_allowed("https://evil.example.com/i.png", allow_local=False))

        pub = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with mock.patch("app_icons.socket.getaddrinfo", return_value=pub):
            self.assertTrue(app_icons._url_allowed("https://good.example.com/i.png", allow_local=False))

    def test_public_html_cannot_trigger_local_icon_fetch(self):
        html = (
            b'<html><head>'
            b'<link rel="icon" href="http://127.0.0.1:8124/play" sizes="192x192">'
            b'<link rel="manifest" href="http://192.168.1.5/manifest.json">'
            b'</head></html>'
        )
        seen = []

        def fake_get(url, timeout=5, max_bytes=1024, allow_truncate=False, allow_local=True):
            seen.append((url, allow_local))
            if url == "https://public.example.com":
                return html, "text/html", url
            return None, "", url

        with tempfile.TemporaryDirectory() as d:
            with mock.patch("app_icons._http_get", side_effect=fake_get):
                app_icons.fetch_and_cache_webapp_icon("https://public.example.com", cache_root=d)

        fetched_urls = [u for u, _al in seen]
        self.assertTrue(all(not al for _u, al in seen))
        self.assertFalse(any("127.0.0.1" in u or "192.168.1.5" in u for u in fetched_urls))


class TestA1AndKO17(unittest.TestCase):
    def test_locate_https_primary(self):
        self.assertTrue(locate.IP_SERVICES[0].startswith("https://"))

    def test_pack_crx_key_created_0600_without_out_race(self):
        src = _read("scripts/pack-crx.py")
        self.assertNotIn('"-out", key_path', src)
        self.assertIn("os.O_CREAT | os.O_EXCL, 0o600", src)
        if shutil.which("openssl"):
            spec = importlib.util.spec_from_file_location(
                "pack_crx", os.path.join(REPO_ROOT, "scripts", "pack-crx.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with tempfile.TemporaryDirectory() as d:
                kp = os.path.join(d, "yt-ext.pem")
                pub = mod._ensure_key(kp)
                self.assertTrue(len(pub) > 32)
                _helpers.assert_mode(self, kp, 0o600)


class TestKO9AndU2WaydroidInput(unittest.TestCase):
    def test_shared_lock_guards_fcntl_none(self):
        with mock.patch.object(waydroid_input, "fcntl", None):
            self.assertIsNone(waydroid_input._shared_lock(0.05))

    def test_daemon_uses_default_selector_and_max_watchers(self):
        src = _read("src/waydroid_input.py")
        self.assertIn("selectors.DefaultSelector()", src)
        self.assertIn("max_watchers = 64", src)

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "nincs unix socket")
    def test_socket_timeout_does_not_retry_or_double_back(self):
        with tempfile.TemporaryDirectory() as d:
            sock_path = os.path.join(d, "wd.sock")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(sock_path)
            srv.listen(2)
            accepted = threading.Event()
            release = threading.Event()

            def slow_server():
                try:
                    conn, _ = srv.accept()
                    with conn:
                        conn.recv(64)
                        accepted.set()
                        release.wait(2.0)
                finally:
                    srv.close()

            th = threading.Thread(target=slow_server, daemon=True)
            th.start()
            try:
                res = waydroid_input._try_socket_ex("back", sock_path=sock_path, timeout=0.15)
                self.assertEqual(res, "timeout")
                self.assertTrue(accepted.is_set())
            finally:
                release.set()
                th.join(timeout=2.0)

            with mock.patch.object(waydroid_input, "_try_socket_ex", return_value="timeout"), \
                    mock.patch.object(waydroid_input, "direct_keyevent") as m_direct, \
                    mock.patch("waydroid_input.subprocess.Popen") as m_popen:
                rc = waydroid_input.send_action(
                    "back", sock_path=sock_path,
                    state_fn=lambda: "RUNNING", ensure_fn=lambda: True,
                )
                self.assertEqual(rc, 1)
                m_direct.assert_not_called()
                m_popen.assert_not_called()

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "nincs unix socket")
    def test_connect_failed_for_missing_socket(self):
        with tempfile.TemporaryDirectory() as d:
            res = waydroid_input._try_socket_ex("back", sock_path=os.path.join(d, "none.sock"), timeout=0.1)
            self.assertEqual(res, "connect_failed")


class TestKO10DisplayTrialMonotonic(unittest.TestCase):
    def test_no_os_fork_and_monotonic_trial_watch(self):
        src = _read("src/display.py")
        self.assertNotIn("os.fork()", src)
        self.assertIn('"_trial-watch"', src)
        self.assertEqual(display.cmd_trial_watch("bad", "1"), 64)

        launcher_src = _read("src/launcher.py")
        self.assertIn("mono_deadline", launcher_src)


class TestKO14SplitterSafety(unittest.TestCase):
    def test_stale_pid_rejected_via_proc_cmdline(self):
        src = _read("src/splitter.py")
        self.assertIn("b\"splitter.py\" in raw", src)
        self.assertIn("mon_obj = disp.get_monitor(0) if disp is not None else None", src)
        # Futtassuk közvetlenül a _pid_is_splitter logikát a saját (unittest) PID-ünkre
        mod = ast.parse(src)
        fn_node = next(n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == "_pid_is_splitter")
        ns = {"os": os}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "splitter.py", "exec"), ns)  # noqa: S102  # AST-ből kiemelt függvény tesztelése
        if os.path.exists("/proc"):
            self.assertFalse(ns["_pid_is_splitter"](os.getpid()))


class TestKO8KO21KO22KO23(unittest.TestCase):
    def test_ko8_guards_present(self):
        lsrc = _read("src/launcher.py")
        self.assertIn('thr = int(line.split("=", 1)[1], 16)', lsrc)
        self.assertIn("missing_bin", lsrc)
        sf_src = _read("src/settings_frame.py")
        self.assertIn("if not parts or parts[0] not in self.cats:", sf_src)

    def test_ko21_ddcutil_in_packages(self):
        pkgs = [
            ln.split("#", 1)[0].strip()
            for ln in _read("packages.txt").splitlines()
            if ln.split("#", 1)[0].strip()
        ]
        self.assertIn("ddcutil", pkgs)

    def test_ko22_poweroff_and_reboot_both_guarded(self):
        pm_src = _read("src/power_menu.py")
        self.assertIn('self.buttons["poweroff"][0].set_sensitive(not timer_running)', pm_src)
        self.assertIn('self.buttons["reboot"][0].set_sensitive(not timer_running)', pm_src)
        self.assertIn("a kikapcsolás és az újraindítás addig le van tiltva", pm_src)
        lsrc = _read("src/launcher.py")
        idx = lsrc.index("def do_poweroff(self):")
        self.assertIn("if self.timer_end:", lsrc[idx:idx + 120])

    def test_ko23_timezone_and_dynamic_lisgd_and_usb_preserved(self):
        setup_src = _read("setup.sh")
        self.assertIn('CUR_TZ="$(timedatectl show -p Timezone --value', setup_src)
        self.assertIn("usb_max_current_enable=1", setup_src)
        cfg_src = _read("config.sh")
        self.assertNotIn("exec lisgd -d \"$DEV\" -w 1920 -h 1080", cfg_src)
        self.assertIn('exec lisgd -d "$DEV" -w "$W" -h "$H"', cfg_src)
        self.assertIn("usb_max_current_enable=1", cfg_src)
        self.assertIn("usb_max_current_enable", _read("src/pth_fwcfg.py"))


class TestA6A8A9A10A11(unittest.TestCase):
    def test_a6_centralized_github_repo(self):
        self.assertTrue(settings.DEFAULT_GITHUB_REPO)
        self.assertEqual(app_update.GITHUB_REPO, os.environ.get("PTH_GITHUB_REPO", settings.DEFAULT_GITHUB_REPO))

    def test_a8_launcher_fw_cfg_delegates_to_pth_fwcfg(self):
        lsrc = _read("src/launcher.py")
        idx = lsrc.index("def fw_cfg(key):")
        snippet = lsrc[idx:idx + 450]
        self.assertIn("pth_fwcfg.effective_value", snippet)
        sample = "[all]\narm_freq=2000\nusb_max_current_enable=1\n[pi4]\narm_freq=1500\n[pi5]\narm_freq=2600\n"
        self.assertEqual(pth_fwcfg.effective_value(sample, "arm_freq"), "2600")

    def test_a9_unified_dock_height(self):
        self.assertEqual(settings.DEFAULT_DOCK_H, 84)
        self.assertEqual(design.dp(design.SIZE["wb_height"], 1.0), settings.DEFAULT_DOCK_H)
        with tempfile.TemporaryDirectory() as d:
            _w, _h, dock_h, _f = android._display_base(home_dir=d)
            # 1280x720 alapértelmezésnél round(84 * (1280/1920)) == 56
            self.assertEqual(dock_h, 56)

    def test_a10_dead_code_removed(self):
        self.assertNotIn("def make_dot(", _read("src/updates.py"))
        self.assertNotIn("def _vol_step(", _read("src/launcher.py"))
        self.assertNotIn("if changed or True:", _read("src/fullscreen_edge.py"))
        self.assertNotIn("self._paint_colors()\n        self._paint_colors()", _read("src/toast.py"))
        self.assertNotIn("_row_close_icons", _read("src/app_switcher.py"))
        self.assertNotIn("ds-switcher-row", _read("src/design.py"))
        self.assertNotIn("ds-switcher-badge-active", _read("src/design.py"))
        self.assertNotIn("self.px = px", _read("src/power_menu.py"))

    def test_a11_dedup_helpers(self):
        self.assertIs(android.PKG_RE, settings.PKG_RE)
        self.assertTrue(android.valid_package("org.example.app"))
        self.assertFalse(android.valid_package("-bad.pkg"))
        self.assertEqual(nav.is_android_app_id("waydroid.org.test"), toplevels.is_android_app_id("waydroid.org.test"))
        self.assertEqual(nav.is_android_app_id("chromium"), toplevels.is_android_app_id("chromium"))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.txt")
            settings.atomic_write(p, "hello\n", mode=0o600)
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), "hello\n")
            _helpers.assert_mode(self, p, 0o600)


if __name__ == "__main__":
    unittest.main()
