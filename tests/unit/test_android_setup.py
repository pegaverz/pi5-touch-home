"""Az android_setup.py letöltő egységtesztjei helyi próbaszerverrel (B)."""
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
                    min_free_bytes=1024, fetch_json_fn=lambda u: json.loads(otas[u]),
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
                        min_free_bytes=1024, fetch_json_fn=lambda u: json.loads(otas[u]),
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
                        min_free_bytes=1024, fetch_json_fn=lambda u: json.loads(otas[u]),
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


if __name__ == "__main__":
    unittest.main()
