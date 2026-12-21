"""14. kör – A) rész (Android) egységtesztjei (M-01, M-02, B-01, A-01, A-02, K-01 és maradék)."""
import http.server
import json
import os
import pathlib
import socketserver
import subprocess
import tarfile
import tempfile
import threading
import unittest
import urllib.request
from unittest import mock

import _helpers  # noqa: F401
import android
import android_setup
import event_log

ROOT = pathlib.Path(__file__).resolve().parents[2]


class _ThreadedHTTP(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class TestAndroidRound14(unittest.TestCase):
    # ---- B-01: HTTPS és hiányzó/hibás SHA-256 ----
    def test_b01_rejects_http_ota_and_redirect_and_bad_sha_before_download(self):
        with self.assertRaises(android_setup.DownloadError) as ctx:
            android_setup._fetch_json("http://ota.waydro.id/test.json")
        self.assertFalse(ctx.exception.retryable)

        with self.assertRaises(android_setup.DownloadError) as ctx:
            android_setup.parse_ota_entry({
                "response": [{"url": "http://example.com/sys.zip", "id": "a" * 64, "size": 100}]
            })
        self.assertFalse(ctx.exception.retryable)

        # Hiányzó vagy hibás SHA-256: letöltés előtt megáll, nem próbálkozik 3x
        for bad_sha in ("", "not-a-sha", "abc123"):
            with self.assertRaises(android_setup.DownloadError) as ctx:
                android_setup.parse_ota_entry({
                    "response": [{"url": "https://example.com/sys.zip", "id": bad_sha, "size": 100}]
                })
            self.assertEqual(ctx.exception.code, "bad_checksum")
            self.assertFalse(ctx.exception.retryable)

        # https -> http átirányítás tiltása
        redir = android_setup._HttpsOnlyRedirect(allow_http=False, max_redirects=5)
        req = urllib.request.Request("https://example.com/a.zip")
        with self.assertRaises(android_setup.DownloadError) as ctx:
            redir.redirect_request(req, None, 302, "Found", {}, "http://evil.example/a.zip")
        self.assertFalse(ctx.exception.retryable)

        # Túl sok átirányítás
        redir2 = android_setup._HttpsOnlyRedirect(allow_http=False, max_redirects=2)
        for _ in range(2):
            redir2.redirect_request(req, None, 302, "Found", {}, "https://example.com/next.zip")
        with self.assertRaises(android_setup.DownloadError):
            redir2.redirect_request(req, None, 302, "Found", {}, "https://example.com/too-many.zip")

        # run_download_and_extract nem próbálkozik 3x hibás OTA checksum esetén
        calls = {"fetch": 0, "dl": 0}

        def fake_fetch(_u):
            calls["fetch"] += 1
            return {"response": [{"url": "https://example.com/sys.zip", "id": "", "size": 100}]}

        with tempfile.TemporaryDirectory() as d:
            with mock.patch("android_setup.download_file", side_effect=lambda *a, **k: calls.__setitem__("dl", calls["dl"] + 1)):
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.run_download_and_extract(
                        waydroid_dir=d, system_ota_url="https://ota.test/s.json",
                        vendor_ota_url="https://ota.test/v.json",
                        status_path=os.path.join(d, "st.json"),
                        cancel_file=os.path.join(d, "cancel"),
                        log_path=os.path.join(d, "log"),
                        max_tries=3, retry_sleep=0, min_free_bytes=0,
                        fetch_json_fn=fake_fetch,
                    )
            self.assertEqual(ctx.exception.code, "bad_checksum")
            self.assertEqual(calls["fetch"], 1)
            self.assertEqual(calls["dl"], 0)

    # ---- Maradék 1: HTML és eltérő méret folytatáskor megtartja a .part fájlt ----
    def test_resume_keeps_part_on_html_and_wrong_size(self):
        payload = b"X" * 4096
        import hashlib
        sha = hashlib.sha256(payload).hexdigest()
        reqs = []

        class FlakyMirror(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                reqs.append(rng)
                n = len(reqs)
                if n == 1:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", "20")
                    self.end_headers()
                    self.wfile.write(b"<html>mirror!</html>")
                    return
                if n == 2:
                    # Eltérő fájlméret a Content-Range-ben
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes 1024-1999/2000")
                    self.send_header("Content-Length", "976")
                    self.end_headers()
                    self.wfile.write(b"Y" * 976)
                    return
                if n == 3:
                    # Eltérő méretű 200 válasz
                    self.send_response(200)
                    self.send_header("Content-Length", "999")
                    self.end_headers()
                    self.wfile.write(b"Z" * 999)
                    return
                start = int((rng or "bytes=0-").split("=", 1)[1].split("-", 1)[0])
                part = payload[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                self.wfile.write(part)

        srv = _ThreadedHTTP(("127.0.0.1", 0), FlakyMirror)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as d:
                dest = os.path.join(d, "sys.zip")
                with open(dest + ".part", "wb") as f:
                    f.write(payload[:1024])
                android_setup.download_file(
                    f"http://127.0.0.1:{srv.server_address[1]}/sys.zip", dest,
                    expected_sha256=sha, known_total=len(payload),
                    status_path=os.path.join(d, "st.json"),
                    cancel_file=os.path.join(d, "cancel"),
                    stall_warn_s=1.0, stall_abort_s=5.0,
                    reconnect_initial_s=0.05, reconnect_max_s=0.05,
                    allow_http=True,
                )
                self.assertEqual(len(reqs), 4)
                # Minden kérésnél megmaradt a 1024 bájtos .part!
                self.assertEqual(reqs, ["bytes=1024-"] * 4)
                self.assertTrue(android_setup.verify_sha256(dest, sha))
        finally:
            srv.shutdown()
            srv.server_close()

    # ---- Maradék 2: érdemi haladás után elölről indul a 3 próbálkozás számlálója ----
    def test_retry_counter_resets_after_meaningful_progress(self):
        attempts_seen = []

        def fake_fetch(u):
            return {"response": [{"url": f"https://ota.test/{u}.zip", "id": "a" * 64, "size": 50000, "filename": f"{u}.zip"}]}

        def fake_download(url, dest, step="", attempt=1, **_kw):
            attempts_seen.append((step, attempt))
            if step == "system":
                part = dest + ".part"
                cur = os.path.getsize(part) if os.path.isfile(part) else 0
                # Első 2 sikertelen kör után a 3. körben érdemi haladás történik (> 1024 B),
                # ami lenullázza a számlálót → még kap 3 próbálkozást!
                if len(attempts_seen) == 3:
                    with open(part, "wb") as f:
                        f.write(b"A" * (cur + 4096))
                raise android_setup.DownloadError("stalled", "szakadt")

        with tempfile.TemporaryDirectory() as d:
            with mock.patch("android_setup.download_file", side_effect=fake_download):
                with self.assertRaises(android_setup.DownloadError):
                    android_setup.run_download_and_extract(
                        waydroid_dir=d, system_ota_url="sys", vendor_ota_url="ven",
                        status_path=os.path.join(d, "st.json"),
                        cancel_file=os.path.join(d, "cancel"),
                        log_path=os.path.join(d, "log"),
                        max_tries=3, retry_sleep=0, min_free_bytes=0,
                        fetch_json_fn=fake_fetch,
                    )
        # 1, 2, 3 (itt haladás -> vissza 1-re!), 1, 2, 3 (vége)
        self.assertEqual([a for _s, a in attempts_seen], [1, 2, 3, 1, 2, 3])

    # ---- Maradék 3: offline configure_failed ----
    def test_offline_configure_failed_state_and_script(self):
        sh_txt = (ROOT / "src" / "android-init-once.sh").read_text(encoding="utf-8")
        self.assertIn('configure_failed', sh_txt)
        self.assertIn('CFG_RC=$?', sh_txt)
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "st.json")
            mk = os.path.join(d, "marker-missing")
            android_setup.write_status("failed", step="configure", error_code="configure_failed",
                                       message="beállítási hiba", status_path=sp)
            with mock.patch.dict(os.environ, {"PTH_ANDROID_INIT_STATUS": sp}), \
                 mock.patch.object(android, "ANDROID_MARKER", mk), \
                 mock.patch.object(android, "is_installed", return_value=True), \
                 mock.patch.object(android, "delete_state", return_value="none"):
                self.assertEqual(android.detailed_status(), "configure_failed")

    # ---- M-02: alvó Android törlés sorrend és timeout ----
    def test_m02_root_delete_order_and_timeout_inside_as_user(self):
        txt = (ROOT / "src" / "pi5-touch-home-root").read_text(encoding="utf-8")
        sec = txt.split("android-delete)\n", 1)[1].split(";;\n", 1)[0]
        i_unfreeze = sec.find("lxc-unfreeze")
        i_sess_stop = sec.find("waydroid session stop")
        i_cont_stop = sec.find("waydroid container stop")
        self.assertGreater(i_unfreeze, 0)
        self.assertGreater(i_sess_stop, i_unfreeze)
        self.assertGreater(i_cont_stop, i_sess_stop)
        # timeout az as_user-en BELÜL kell legyen (nem timeout ... as_user!)
        self.assertIn('as_user "$U_AD" timeout -k 3 10 env WAYDROID_DIR=/var/lib/waydroid waydroid session stop', sec)
        self.assertNotIn('timeout -k 3 10 as_user', sec)

        # delete_android(): időkorlát lejárásakor, ha háttérben még fut, érthető üzenetet ad
        with mock.patch("os.path.isfile", return_value=True), \
             mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["sudo"], 90)), \
             mock.patch.object(android, "is_deleting", return_value=True):
            os.environ.pop("PTH_TEST", None)
            ok, freed, err = android.delete_android(user="demo", timeout=1)
        self.assertFalse(ok)
        self.assertEqual(freed, 0)
        self.assertIn("háttérben még fut", err)

    # ---- A-01: eltávolító ----
    def test_a01_uninstall_no_lazy_umount_and_stops_init_and_waydroid_first(self):
        txt = (ROOT / "src" / "pi5-touch-home-uninstall").read_text(encoding="utf-8")
        self.assertNotIn("umount -l", txt)
        self.assertIn("pi5-touch-home-android-init.service", txt)
        self.assertIn("pi5-touch-home-android-init-manual.service", txt)
        i_init = txt.find("systemctl disable --now pi5-touch-home-android-init.service")
        i_stop = txt.find("waydroid container stop")
        i_umount = txt.find('android-umount "$U"')
        self.assertGreater(i_init, 0)
        self.assertGreater(i_stop, i_init)
        self.assertGreater(i_umount, i_stop)
        self.assertIn("/etc/systemd/system/pi5-touch-home-android-init.service", txt)

    # ---- A-02: felhasználói takarítás symlink-védelem + mount ID ellenőrzés ----
    def test_a02_user_cleanup_blocks_symlink_and_safe_rmtree_checks_mount_id(self):
        if not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("dir_fd / O_NOFOLLOW csak Linuxon érhető el")
        with tempfile.TemporaryDirectory() as d:
            uh = os.path.join(d, "home")
            outside = os.path.join(d, "outside")
            os.makedirs(outside, exist_ok=True)
            victim = os.path.join(outside, "waydroid.com.victim.desktop")
            with open(victim, "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\n")
            os.makedirs(os.path.join(uh, ".local", "share"), exist_ok=True)
            os.symlink(outside, os.path.join(uh, ".local", "share", "applications"))
            android_setup.clean_user_android_files(uh)
            self.assertTrue(os.path.isfile(victim))

        # mount ID eltérésnél safe_rmtree_nofollow azonnal megáll
        with tempfile.TemporaryDirectory() as d:
            root_d = os.path.join(d, "wd")
            sub_d = os.path.join(root_d, "sub")
            os.makedirs(sub_d, exist_ok=True)
            keep = os.path.join(sub_d, "keep.txt")
            with open(keep, "w", encoding="utf-8") as f:
                f.write("data")
            mi = os.path.join(d, "mountinfo")
            with open(mi, "w", encoding="utf-8") as f:
                f.write("1 0 8:1 / / rw - ext4 /dev/sda1 rw\n")
            ids = iter([100, 200])
            with mock.patch("android_setup._fd_mount_id", side_effect=lambda _fd: next(ids)):
                with self.assertRaises(RuntimeError) as ctx:
                    android_setup.safe_rmtree_nofollow(root_d, mountinfo_path=mi)
            self.assertIn("csatolás-azonosító", str(ctx.exception))
            self.assertTrue(os.path.isfile(keep))

    # ---- K-01: diagnosztikai csomag tartalmazza az android-init.log és .status fájlokat ----
    def test_k01_diagnostic_bundle_includes_android_init_logs_sanitized(self):
        with tempfile.TemporaryDirectory() as d:
            home = os.path.join(d, "demouser")
            state = os.path.join(d, "state")
            out_dir = os.path.join(d, "out")
            os.makedirs(home, exist_ok=True)
            os.makedirs(state, exist_ok=True)
            os.makedirs(out_dir, exist_ok=True)
            fake_tok = "minta" + "Ertek" + "987654321"
            with open(os.path.join(state, "android-init.log"), "w", encoding="utf-8") as f:
                f.write(f"Android-beállítás indítása (demouser)\nletoltes OK token={fake_tok}\n")
            with open(os.path.join(state, "android-init.status"), "w", encoding="utf-8") as f:
                f.write(json.dumps({"state": "failed", "error_code": "no_net"}))
            with mock.patch.dict(os.environ, {"HOME": home, "PTH_STATE_DIR": state, "PTH_TEST": "1"}):
                ok, bundle_path = event_log.export_diagnostic_bundle(
                    out_dir=out_dir, home_dir=home, include_system=False,
                )
            self.assertTrue(ok)
            self.assertTrue(os.path.isfile(bundle_path))
            with tarfile.open(bundle_path, "r:gz") as tf:
                names = tf.getnames()
                self.assertIn("android-init.log", names)
                self.assertIn("android-init.status", names)
                log_txt = tf.extractfile("android-init.log").read().decode("utf-8")
                self.assertNotIn(fake_tok, log_txt)
                self.assertNotIn("demouser", log_txt)
                self.assertIn("letoltes OK", log_txt)

    # ---- M-01: _on_dl_poll a valódi SettingsFrame.current mezőt és a stack láthatóságát nézi ----
    def test_m01_dl_poll_uses_real_current_and_stack_visibility(self):
        import ast
        src_txt = (ROOT / "src" / "settings_android.py").read_text(encoding="utf-8")
        self.assertNotIn("current_cat", src_txt)
        tree = ast.parse(src_txt)
        fn_src = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_on_dl_poll":
                fn_src = ast.get_source_segment(src_txt, node)
                break
        self.assertIsNotNone(fn_src)
        self.assertIn('"current"', fn_src)
        self.assertIn('get_visible_child_name', fn_src)
        # Valódi _on_dl_poll logika futtatása SettingsFrame-kompatibilis attribútummal
        ns = {}
        exec("def _mk():\n" + "\n".join("    " + ln for ln in fn_src.splitlines()) + "\n    return _on_dl_poll\n", ns)  # noqa: S102  # statikusan vizsgált saját forrásfüggvény tesztelése
        poll_fn = ns["_mk"]()

        class _FakeStack:
            def __init__(self, name):
                self._name = name

            def get_visible_child_name(self):
                return self._name

        class _FakeFrame:
            def __init__(self, current):
                self.current = current

        class _SelfObj:
            def __init__(self, fr, st):
                self.app = type("_App", (), {"settings_frame": fr, "stack": st})()
                self._dl_poll_src = 42
                self.refreshed = 0

            def refresh_live(self):
                self.refreshed += 1

        # 1. Android kategória látható -> frissít
        s1 = _SelfObj(_FakeFrame("android"), _FakeStack("settings"))
        self.assertTrue(poll_fn(s1))
        self.assertEqual(s1.refreshed, 1)
        # 2. Másik kategória -> leáll
        s2 = _SelfObj(_FakeFrame("rendszer"), _FakeStack("settings"))
        self.assertFalse(poll_fn(s2))
        self.assertEqual(s2._dl_poll_src, 0)
        # 3. Beállítások elhagyva (stack != settings) -> leáll
        s3 = _SelfObj(_FakeFrame("android"), _FakeStack("home"))
        self.assertFalse(poll_fn(s3))
        self.assertEqual(s3._dl_poll_src, 0)


if __name__ == "__main__":
    unittest.main()
