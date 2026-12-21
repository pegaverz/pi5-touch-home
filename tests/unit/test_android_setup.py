"""Az android_setup.py letöltő egységtesztjei helyi próbaszerverrel (B)."""
import errno
import hashlib
import http.server
import io
import json
import os
import socketserver
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

import _helpers  # noqa: F401
import android
import android_setup


def _make_zip_bytes(member_name, payload=b"fake-img-data"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(member_name, payload)
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


class _ThreadedHTTP(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _start_mock_server(files, mode_map=None):
    mode_map = mode_map or {}
    state = {"requests": []}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            state["requests"].append((self.path, self.headers.get("Range")))
            mode = mode_map.get(self.path, "ok")
            if mode == "404" or self.path not in files:
                self.send_response(404)
                self.end_headers()
                return
            data = files[self.path]
            if mode == "truncate":
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data[: max(1, len(data) // 2)])
                self.wfile.flush()
                return
            if mode == "stall":
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data[:1])
                self.wfile.flush()
                time.sleep(2.0)
                return
            if mode == "unknown_len":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(data)
                self.wfile.flush()
                return
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes=") and mode != "bad_range":
                start = int(rng.split("=", 1)[1].split("-", 1)[0] or "0")
                if start >= len(data):
                    self.send_response(416)
                    self.end_headers()
                    return
                part = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                self.wfile.write(part)
                self.wfile.flush()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()

    srv = _ThreadedHTTP(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}", state


class TestAndroidDownload(unittest.TestCase):
    def _ota_json(self, url, sha, size, filename):
        return json.dumps({
            "response": [{"url": url, "id": sha, "size": size, "datetime": 1700000000, "filename": filename}]
        }).encode("utf-8")

    def test_full_download_verify_extract_and_resume(self):
        sys_raw, sys_sha = _make_zip_bytes("system.img", b"S" * 4096)
        ven_raw, ven_sha = _make_zip_bytes("vendor.img", b"V" * 2048)
        srv, base, st = _start_mock_server({"/sys.zip": sys_raw, "/ven.zip": ven_raw})
        try:
            with tempfile.TemporaryDirectory() as d:
                wd = os.path.join(d, "waydroid")
                os.makedirs(os.path.join(wd, "cache_http"), exist_ok=True)
                with open(os.path.join(wd, "cache_http", "sys.zip.part"), "wb") as f:
                    f.write(sys_raw[:512])
                sp = os.path.join(d, "status.json")
                otas = {
                    "sys": self._ota_json(f"{base}/sys.zip", sys_sha, len(sys_raw), "sys.zip"),
                    "ven": self._ota_json(f"{base}/ven.zip", ven_sha, len(ven_raw), "ven.zip"),
                }
                res = android_setup.run_download_and_extract(
                    waydroid_dir=wd, system_ota_url="sys", vendor_ota_url="ven",
                    status_path=sp, cancel_file=os.path.join(d, "cancel"),
                    log_path=os.path.join(d, "init.log"), max_tries=2, retry_sleep=0,
                    min_free_bytes=1024, allow_http=True, fetch_json_fn=lambda u: json.loads(otas[u]),
                )
                self.assertEqual(res, (1700000000, 1700000000))
                self.assertTrue(any(p == "/sys.zip" and r == "bytes=512-" for p, r in st["requests"]))
                with open(os.path.join(wd, "images", "system.img"), "rb") as f:
                    self.assertEqual(f.read(), b"S" * 4096)
                with open(os.path.join(wd, "images", "vendor.img"), "rb") as f:
                    self.assertEqual(f.read(), b"V" * 2048)
                self.assertTrue(os.path.isfile(os.path.join(wd, "waydroid.cfg")))
                self.assertFalse(os.path.exists(os.path.join(wd, "cache_http", "sys.zip")))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_bad_checksum_fails_and_cleans_corrupt_file(self):
        sys_raw, _sys_sha = _make_zip_bytes("system.img", b"corrupt")
        ven_raw, ven_sha = _make_zip_bytes("vendor.img", b"V" * 128)
        srv, base, _st = _start_mock_server({"/sys.zip": sys_raw, "/ven.zip": ven_raw})
        try:
            with tempfile.TemporaryDirectory() as d:
                wd = os.path.join(d, "waydroid")
                sp = os.path.join(d, "status.json")
                otas = {
                    "sys": self._ota_json(f"{base}/sys.zip", "0" * 64, len(sys_raw), "sys.zip"),
                    "ven": self._ota_json(f"{base}/ven.zip", ven_sha, len(ven_raw), "ven.zip"),
                }
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.run_download_and_extract(
                        waydroid_dir=wd, system_ota_url="sys", vendor_ota_url="ven",
                        status_path=sp, cancel_file=os.path.join(d, "cancel"),
                        log_path=os.path.join(d, "log"), max_tries=1, retry_sleep=0,
                        min_free_bytes=1024, allow_http=True, fetch_json_fn=lambda u: json.loads(otas[u]),
                    )
                self.assertEqual(ctx.exception.code, "bad_checksum")
                self.assertFalse(os.path.exists(os.path.join(wd, "cache_http", "sys.zip")))
                st = android_setup.read_status(sp)
                self.assertEqual(st["state"], "failed")
                self.assertEqual(st["error_code"], "bad_checksum")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_404_truncate_stall_and_no_space(self):
        sys_raw, sys_sha = _make_zip_bytes("system.img", b"S" * 2048)
        ven_raw, ven_sha = _make_zip_bytes("vendor.img", b"V" * 1024)

        srv, base, _ = _start_mock_server({"/sys.zip": sys_raw}, {"/sys.zip": "404"})
        try:
            with tempfile.TemporaryDirectory() as d:
                otas = {
                    "sys": self._ota_json(f"{base}/sys.zip", sys_sha, len(sys_raw), "sys.zip"),
                    "ven": self._ota_json(f"{base}/ven.zip", ven_sha, len(ven_raw), "ven.zip"),
                }
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.run_download_and_extract(
                        waydroid_dir=os.path.join(d, "wd"), system_ota_url="sys", vendor_ota_url="ven",
                        status_path=os.path.join(d, "st.json"), cancel_file=os.path.join(d, "cancel"),
                        log_path=os.path.join(d, "log"), max_tries=1, retry_sleep=0,
                        min_free_bytes=1024, allow_http=True, fetch_json_fn=lambda u: json.loads(otas[u]),
                    )
                self.assertEqual(ctx.exception.code, "server_error")
        finally:
            srv.shutdown()
            srv.server_close()

        srv, base, _ = _start_mock_server({"/sys.zip": sys_raw}, {"/sys.zip": "truncate"})
        try:
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.download_file(
                        f"{base}/sys.zip", os.path.join(d, "sys.zip"),
                        expected_sha256=sys_sha, known_total=len(sys_raw),
                        status_path=os.path.join(d, "st.json"),
                        cancel_file=os.path.join(d, "cancel"),
                        stall_warn_s=0.05, stall_abort_s=0.3,
                        reconnect_initial_s=0.05, reconnect_max_s=0.1,
                        allow_http=True,
                    )
                self.assertEqual(ctx.exception.code, "stalled")
        finally:
            srv.shutdown()
            srv.server_close()

        srv, base, _ = _start_mock_server({"/sys.zip": sys_raw}, {"/sys.zip": "stall"})
        try:
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.download_file(
                        f"{base}/sys.zip", os.path.join(d, "sys.zip"),
                        expected_sha256=sys_sha, known_total=len(sys_raw),
                        status_path=os.path.join(d, "st.json"),
                        cancel_file=os.path.join(d, "cancel"),
                        stall_warn_s=0.05, stall_abort_s=0.25, socket_timeout_s=0.1,
                        reconnect_initial_s=0.05, reconnect_max_s=0.1,
                        allow_http=True,
                    )
                self.assertEqual(ctx.exception.code, "stalled")
        finally:
            srv.shutdown()
            srv.server_close()

        with tempfile.TemporaryDirectory() as d:
            fake_usage = mock.Mock(free=100 * 1024 * 1024)
            with mock.patch("shutil.disk_usage", return_value=fake_usage):
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.check_free_space(d, required_bytes=2 * 1024 ** 3)
                self.assertEqual(ctx.exception.code, "no_space")

    def test_unknown_length_and_formatting(self):
        raw, sha = _make_zip_bytes("system.img", b"U" * 1024)
        srv, base, _ = _start_mock_server({"/sys.zip": raw}, {"/sys.zip": "unknown_len"})
        try:
            with tempfile.TemporaryDirectory() as d:
                sp = os.path.join(d, "st.json")
                android_setup.download_file(
                    f"{base}/sys.zip", os.path.join(d, "sys.zip"),
                    expected_sha256=sha, known_total=0, status_path=sp,
                    cancel_file=os.path.join(d, "cancel"), status_interval_s=0.0,
                    allow_http=True,
                )
                st = android_setup.read_status(sp)
                self.assertEqual(st["downloaded"], len(raw))
        finally:
            srv.shutdown()
            srv.server_close()

        head1, det1 = android_setup.format_progress_lines({
            "state": "running", "step": "system", "attempt": 1, "max_attempts": 3,
            "downloaded": 500 * 1024 ** 2, "total": 1000 * 1024 ** 2,
            "percent": 50.0, "speed_bps": 2 * 1024 ** 2, "eta_sec": 250,
        })
        self.assertIn("50%", head1)
        self.assertNotIn("próbálkozás", det1)
        self.assertIn("MB/mp", det1)
        self.assertIn("hátra:", det1)

        head2, det2 = android_setup.format_progress_lines({
            "state": "running", "step": "vendor", "attempt": 2, "max_attempts": 3,
            "downloaded": 10 * 1024 ** 2, "total": 0, "percent": None, "speed_bps": 500 * 1024,
        })
        self.assertIn("Kiegészítő", head2)
        self.assertIn("2. próbálkozás a 3-ból", det2)
        self.assertEqual(
            android_setup.format_short_pill({"state": "running", "percent": 42, "total": 100}),
            "Android készül… 42%",
        )

    def test_timeout_reconnects_with_range_and_low_cpu(self):
        """12b A1: időtúllépés után lezárja a régi kapcsolatot, új Range-kéréssel folytatja, 0% közeli CPU."""
        payload = b"R" * 16384
        raw, sha = _make_zip_bytes("system.img", payload)
        reqs = []

        class FlakyHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                reqs.append(rng)
                n = len(reqs)
                if n == 1:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw[:2048])
                    self.wfile.flush()
                    time.sleep(0.8)  # hosszabb, mint socket_timeout_s
                    return
                if n == 2:
                    # Második kérésnél is megszakad néhány bájt után
                    start = int((rng or "bytes=0-").split("=", 1)[1].split("-", 1)[0])
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(raw) - 1}/{len(raw)}")
                    self.send_header("Content-Length", str(len(raw) - start))
                    self.end_headers()
                    self.wfile.write(raw[start:start + 1024])
                    self.wfile.flush()
                    return
                start = int((rng or "bytes=0-").split("=", 1)[1].split("-", 1)[0])
                part = raw[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(raw) - 1}/{len(raw)}")
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                self.wfile.write(part)
                self.wfile.flush()

        srv = _ThreadedHTTP(("127.0.0.1", 0), FlakyHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as d:
                dest = os.path.join(d, "sys.zip")
                cpu0 = time.process_time()
                wall0 = time.monotonic()
                android_setup.download_file(
                    f"http://127.0.0.1:{port}/sys.zip", dest,
                    expected_sha256=sha, known_total=len(raw),
                    status_path=os.path.join(d, "st.json"),
                    cancel_file=os.path.join(d, "cancel"),
                    stall_warn_s=0.15, stall_abort_s=5.0, socket_timeout_s=0.15,
                    reconnect_initial_s=0.05, reconnect_max_s=0.15,
                    allow_http=True,
                )
                cpu_dt = time.process_time() - cpu0
                wall_dt = time.monotonic() - wall0
                self.assertEqual(len(reqs), 3)
                self.assertEqual(reqs[1], "bytes=2048-")
                self.assertEqual(reqs[2], "bytes=3072-")
                self.assertTrue(android_setup.verify_sha256(dest, sha))
                # A várakozás nem pörgetheti a CPU-t
                self.assertLess(cpu_dt, max(0.25, wall_dt * 0.5))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_server_ignoring_range_and_wrong_content_range(self):
        raw, sha = _make_zip_bytes("system.img", b"I" * 8192)
        srv, base, st = _start_mock_server({"/sys.zip": raw}, {"/sys.zip": "bad_range"})
        try:
            with tempfile.TemporaryDirectory() as d:
                dest = os.path.join(d, "sys.zip")
                with open(dest + ".part", "wb") as f:
                    f.write(b"GARBAGE" * 100)
                android_setup.download_file(
                    f"{base}/sys.zip", dest, expected_sha256=sha, known_total=len(raw),
                    status_path=os.path.join(d, "st.json"), cancel_file=os.path.join(d, "cancel"),
                    allow_http=True,
                )
                self.assertTrue(any(r is not None for _p, r in st["requests"]))
                self.assertTrue(android_setup.verify_sha256(dest, sha))
        finally:
            srv.shutdown()
            srv.server_close()

        # Rossz Content-Range kezdet: újrakezdi 0-tól, nem fűzi hozzá vakon
        reqs = []

        class BadRangeStartHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                reqs.append(rng)
                if len(reqs) == 1 and rng:
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes 0-{len(raw) - 1}/{len(raw)}")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv2 = _ThreadedHTTP(("127.0.0.1", 0), BadRangeStartHandler)
        t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
        t2.start()
        try:
            with tempfile.TemporaryDirectory() as d:
                dest = os.path.join(d, "sys.zip")
                with open(dest + ".part", "wb") as f:
                    f.write(raw[:512])
                android_setup.download_file(
                    f"http://127.0.0.1:{srv2.server_address[1]}/sys.zip", dest,
                    expected_sha256=sha, known_total=len(raw),
                    status_path=os.path.join(d, "st.json"), cancel_file=os.path.join(d, "cancel"),
                    allow_http=True,
                )
                self.assertEqual(len(reqs), 2)
                self.assertIsNone(reqs[1])
                self.assertTrue(android_setup.verify_sha256(dest, sha))
        finally:
            srv2.shutdown()
            srv2.server_close()

    def test_enospc_during_download_and_extract_writes_failed_status(self):
        raw, sha = _make_zip_bytes("system.img", b"E" * 4096)
        ven_raw, ven_sha = _make_zip_bytes("vendor.img", b"V" * 1024)
        srv, base, _ = _start_mock_server({"/sys.zip": raw, "/ven.zip": ven_raw})
        try:
            with tempfile.TemporaryDirectory() as d:
                sp = os.path.join(d, "st.json")
                otas = {
                    "sys": self._ota_json(f"{base}/sys.zip", sha, len(raw), "sys.zip"),
                    "ven": self._ota_json(f"{base}/ven.zip", ven_sha, len(ven_raw), "ven.zip"),
                }

                # Kicsomagoláskor ENOSPC
                with mock.patch("android_setup.extract_image_from_zip",
                                side_effect=OSError(errno.ENOSPC, "No space left on device")):
                    with self.assertRaises(android_setup.DownloadError) as ctx:
                        android_setup.run_download_and_extract(
                            waydroid_dir=os.path.join(d, "wd1"), system_ota_url="sys", vendor_ota_url="ven",
                            status_path=sp, cancel_file=os.path.join(d, "cancel"),
                            log_path=os.path.join(d, "log"), max_tries=1, retry_sleep=0,
                            min_free_bytes=0, allow_http=True, fetch_json_fn=lambda u: json.loads(otas[u]),
                        )
                    self.assertEqual(ctx.exception.code, "no_space")
                st = android_setup.read_status(sp)
                self.assertEqual(st["state"], "failed")
                self.assertEqual(st["error_code"], "no_space")

                # Váratlan kivétel is végleges failed állapotot ír
                with mock.patch("android_setup.download_file", side_effect=RuntimeError("boom")):
                    with self.assertRaises(android_setup.DownloadError):
                        android_setup.run_download_and_extract(
                            waydroid_dir=os.path.join(d, "wd2"), system_ota_url="sys", vendor_ota_url="ven",
                            status_path=sp, cancel_file=os.path.join(d, "cancel"),
                            log_path=os.path.join(d, "log"), max_tries=1, retry_sleep=0,
                            min_free_bytes=0, allow_http=True, fetch_json_fn=lambda u: json.loads(otas[u]),
                        )
                st2 = android_setup.read_status(sp)
                self.assertEqual(st2["state"], "failed")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_dead_pid_status_is_never_trusted_as_running(self):
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, "st.json")
            # Nem létező PID (pl. 999999)
            android_setup.write_status("running", step="system", downloaded=100, total=200,
                                       status_path=sp, pid=999999)
            with mock.patch.dict(os.environ, {"PTH_ANDROID_INIT_STATUS": sp}):
                info = android.init_status_info()
                self.assertEqual(info["state"], "failed")
                self.assertEqual(info["error_code"], "process_died")
                self.assertFalse(android.is_initializing())

    def test_free_space_requires_zips_plus_extracted_plus_margin(self):
        with tempfile.TemporaryDirectory() as d:
            # 1,5 GiB zip + ~3,6 GiB kicsomagolt + 1 GiB ráhagyás = ~6,1 GiB kell
            fake_usage = mock.Mock(free=int(4.5 * 1024 ** 3))
            with mock.patch("shutil.disk_usage", return_value=fake_usage):
                with self.assertRaises(android_setup.DownloadError) as ctx:
                    android_setup.check_free_space(d, required_bytes=int(1.5 * 1024 ** 3))
                self.assertEqual(ctx.exception.code, "no_space")
            fake_ok = mock.Mock(free=int(7.0 * 1024 ** 3))
            with mock.patch("shutil.disk_usage", return_value=fake_ok):
                self.assertEqual(
                    android_setup.check_free_space(d, required_bytes=int(1.5 * 1024 ** 3)),
                    int(7.0 * 1024 ** 3),
                )
            # Ha már 1,3 GiB letöltve van a lemezen, ne számoljuk duplán
            fake_resume = mock.Mock(free=int(5.0 * 1024 ** 3))
            with mock.patch("shutil.disk_usage", return_value=fake_resume):
                self.assertGreater(
                    android_setup.check_free_space(
                        d, required_bytes=int(1.5 * 1024 ** 3),
                        already_downloaded=int(1.3 * 1024 ** 3),
                    ),
                    0,
                )


if __name__ == "__main__":
    unittest.main()
