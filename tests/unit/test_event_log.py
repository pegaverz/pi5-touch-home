"""Fekete doboz eseménynapló (src/event_log.py) egységtesztjei."""
import datetime
import gzip
import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout

import _helpers  # noqa: F401
import event_log


class TestEventLogSanitize(unittest.TestCase):
    def test_strips_passwords_ssids_and_typed_text(self):
        raw = {
            "btn": "wifi_connect",
            "password": "super-secret-password",
            "wifi_pw": "12345678",
            "ssid": "OtthoniHalozat",
            "token": "abc-token-xyz",
            "query": "youtube keresés",
            "typed": "hello",
            "nested": {"secret_key": "nope", "ok_field": 42},
        }
        clean = event_log.sanitize_data(raw, cat="ui")
        self.assertEqual(clean.get("btn"), "wifi_connect")
        self.assertEqual(clean.get("nested"), {"ok_field": 42})
        for bad in ("password", "wifi_pw", "ssid", "token", "query", "typed"):
            self.assertNotIn(bad, clean)

    def test_osk_keeps_only_visible_and_source(self):
        clean = event_log.sanitize_data(
            {"visible": True, "source": "dbus", "text": "titkos", "chars": "abc"},
            cat="osk",
        )
        self.assertEqual(clean, {"visible": True, "source": "dbus"})

    def test_osk_gate_allows_fixed_action_and_reason_never_coords_or_text(self):
        clean = event_log.sanitize_data(
            {
                "action": "block",
                "reason": "auto_focus_blocked",
                "x": 412,
                "y": 690,
                "dx": 3,
                "dy": -80,
                "text": "jelszo",
                "field": "email",
            },
            cat="osk",
        )
        self.assertEqual(clean, {"action": "block", "reason": "auto_focus_blocked"})
        bad = event_log.sanitize_data(
            {"action": "arbitrary_cmd", "reason": "typed_secret_word", "visible": False},
            cat="osk",
        )
        self.assertEqual(bad, {"visible": False})

    def test_net_strips_network_names(self):
        clean = event_log.sanitize_data(
            {"connected": True, "signal": 82, "ssid": "HomeWiFi", "network": "MyNet", "iface": "wlan0"},
            cat="net",
        )
        self.assertEqual(clean, {"connected": True, "signal": 82, "iface": "wlan0"})

    def test_sanitize_data_filters_inline_secrets_in_msg(self):
        rec = event_log.make_record(
            "android",
            "crash",
            "logcat",
            {
                "msg": (
                    "Exception for user@example.com from 203.0.113.45 "
                    "mac 11:22:33:44:55:66 https://192.168.1.5:8123/tts?authSig=tok999"
                ),
            },
        )
        msg = rec["d"]["msg"]
        self.assertNotIn("user@example.com", msg)
        self.assertNotIn("203.0.113.45", msg)
        self.assertNotIn("11:22:33:44:55:66", msg)
        self.assertNotIn("tok999", msg)
        self.assertIn("[REJTVE:email]", msg)
        self.assertIn("[REJTVE:ip]", msg)
        self.assertIn("[REJTVE:mac]", msg)
        self.assertIn("192.168.1.5:8123", msg)

    def test_sanitize_log_text_realistic_lines_and_keeps_debug_info(self):
        samples = [
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig123",
            "Cookie: session_id=abc123; csrf=xyz",
            "Set-Cookie: sid=topsecret; HttpOnly",
            "X-API-Key: sk-live-1234567890abcdef123456",
            "password=MySecretPass! passwd='AnotherPass1' passphrase=\"Phrase 99\"",
            "api_key=AIzaSyDummyApiKeyValue1234567890 token=ghp_1234567890abcdefghij1234567890",
            "https://admin:hunter2@192.168.1.5:8123/api/tts?authSig=s3cr3t&token=tok1&key=k9&password=pw1#frag",
            'nmcli: ssid="OtthoniWiFi" psk="wifi_titok_123"',
            "wpa_supplicant: wlan0: Trying to associate with SSID 'LakásNet' (aa:bb:cc:dd:ee:ff)",
            "NetworkManager: device (wlan0): Activation: starting connection 'VendegWiFi' (11111111-2222-3333-4444-555555555555)",
            "Config: added 'ssid' value 'RejtettHalozat'",
            "Config: added 'psk' value 'NagyonTitkosJelszo'",
            "bt mac AA-BB-CC-DD-EE-FF és külső IP 8.8.8.8 valamint 2a00:1450:4001:828::200e",
            "Felhasználó: konyha.teszt@example.com küldte 203.0.113.99 címről",
            '{"ts":"2026-12-14T12:00:00.123+01:00","cat":"sys","ev":"err","d":{"msg":"Bearer abcdef123456","ssid":"TitokNet"}}',
        ]
        keep_debug = [
            "2026-12-14 12:00:01 Traceback (most recent call last): File \"/opt/pi5-touch-home/launcher.py\", line 42",
            "GLib-CRITICAL: g_variant_unref: assertion failed on user@1000.service",
            "Waydroid 192.168.240.112 -> LAN 192.168.1.42 (10.0.0.5 / 172.16.0.1 / 127.0.0.1 / fe80::1)",
            "app=com.google.android.youtube rc=0 exit=ok",
        ]
        cleaned = event_log.sanitize_log_text("\n".join(samples + keep_debug) + "\n")
        for secret in (
            "eyJhbGciOiJIUzI1NiJ9", "sig123", "abc123", "topsecret",
            "sk-live-1234567890abcdef123456", "MySecretPass!", "AnotherPass1", "Phrase 99",
            "AIzaSyDummyApiKeyValue1234567890", "ghp_1234567890abcdefghij1234567890",
            "hunter2", "s3cr3t", "tok1", "k9", "pw1",
            "OtthoniWiFi", "wifi_titok_123", "LakásNet", "VendegWiFi",
            "RejtettHalozat", "NagyonTitkosJelszo", "TitokNet",
            "aa:bb:cc:dd:ee:ff", "AA-BB-CC-DD-EE-FF",
            "8.8.8.8", "2a00:1450:4001:828::200e", "203.0.113.99",
            "konyha.teszt@example.com", "abcdef123456",
        ):
            self.assertNotIn(secret, cleaned, f"kiszivárgott: {secret}")

        for marker in ("[REJTVE:header]", "[REJTVE:password]", "[REJTVE:token]", "[REJTVE:ssid]",
                       "[REJTVE:psk]", "[REJTVE:mac]", "[REJTVE:ip]", "[REJTVE:email]"):
            self.assertIn(marker, cleaned)

        for ok_part in (
            "192.168.1.5:8123/api/tts", "192.168.240.112", "192.168.1.42",
            "10.0.0.5", "172.16.0.1", "127.0.0.1", "fe80::1",
            "user@1000.service", "Traceback", "GLib-CRITICAL", "com.google.android.youtube",
        ):
            self.assertIn(ok_part, cleaned)

        # Az utolsó JSONL sor továbbra is érvényes JSON maradt
        last_json = [ln for ln in cleaned.splitlines() if ln.startswith("{")][-1]
        parsed = json.loads(last_json)
        self.assertEqual(parsed["d"]["ssid"], "[REJTVE:ssid]")


class TestEventLogWriterAndRotation(unittest.TestCase):
    def test_async_writer_batches_flushes_and_rotates_with_gzip(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "events.log")
            logger = event_log.EventLogger(
                path=p,
                flush_interval_s=0.1,
                flush_batch=4,
                max_bytes=700,
                max_archives=3,
            )
            logger.start()
            try:
                for i in range(25):
                    logger.emit("nav", "transition", src="test", data={"step": i, "to": f"page_{i}"})
                logger.flush(timeout=2.0)
            finally:
                logger.stop(timeout=2.0)

            self.assertTrue(os.path.isfile(p))
            gz1 = p + ".1.gz"
            self.assertTrue(os.path.isfile(gz1), "rotált tömörített archívum elvárt")
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(gz1).st_mode), 0o600)
            with gzip.open(gz1, "rt", encoding="utf-8") as f:
                first_line = f.readline().strip()
            self.assertTrue(first_line.startswith("{"))
            rec = json.loads(first_line)
            self.assertEqual(rec["cat"], "nav")

            # Minden esemény kiolvasható kronológiai sorrendben az archívumokból + aktív fájlból
            all_recs = event_log.read_events(path=p)
            steps = [r["d"]["step"] for r in all_recs]
            self.assertGreaterEqual(len(steps), 10)
            self.assertEqual(steps, sorted(steps))
            self.assertEqual(steps[-1], 24)

    def test_partial_batch_does_not_busy_spin(self):
        import time as _t
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "events.log")
            logger = event_log.EventLogger(path=p, flush_interval_s=0.4, flush_batch=16)
            logger.start()
            try:
                t_cpu0 = _t.process_time()
                logger.emit("nav", "transition", src="test", data={"to": "apps"})
                _t.sleep(0.25)
                t_cpu1 = _t.process_time()
                logger.flush(timeout=2.0)
            finally:
                logger.stop(timeout=2.0)
            # 0,25 s alvás alatt a háttérszál ne pörögjön 100% CPU-n
            self.assertLess(t_cpu1 - t_cpu0, 0.12)
            recs = event_log.read_events(path=p)
            self.assertEqual(len(recs), 1)

    def test_idle_blocks_without_polling_and_stop_flush_wake_immediately(self):
        import time as _t
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "events.log")
            logger = event_log.EventLogger(path=p, flush_interval_s=0.4, flush_batch=16)
            logger.start()
            t0 = _t.monotonic()
            try:
                _t.sleep(0.1)
                logger.flush(timeout=1.0)
            finally:
                logger.stop(timeout=1.0)
            # Üres sorral is azonnal ébred a None sentinelre (< 0.4s)
            self.assertLess(_t.monotonic() - t0, 0.35)
            self.assertFalse(logger.is_running())


class TestEventLogTimeWindowAndCli(unittest.TestCase):
    def test_time_window_dash_and_endash_and_category_filter(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "events.log")
            today = datetime.datetime.now().astimezone().strftime("%Y-%m-%d")
            tz = datetime.datetime.now().astimezone().strftime("%z")
            tz_iso = tz[:3] + ":" + tz[3:]
            rows = [
                event_log.make_record("nav", "transition", "navigation", {"to": "apps"}, ts=f"{today}T07:09:50.000{tz_iso}"),
                event_log.make_record("ui", "tap", "apps_page", {"btn": "yt"}, ts=f"{today}T07:10:05.120{tz_iso}"),
                event_log.make_record("nav", "transition", "navigation", {"from": "apps", "to": "app"}, ts=f"{today}T07:12:30.500{tz_iso}"),
                event_log.make_record("osk", "visible", "dbus", {"visible": False}, ts=f"{today}T07:15:59.000{tz_iso}"),
                event_log.make_record("nav", "home", "navigation", {"to": "home"}, ts=f"{today}T07:16:05.000{tz_iso}"),
            ]
            with open(p, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")

            t0, t1 = event_log.parse_time_window("07:10–07:15")
            got = event_log.read_events(path=p, start_dt=t0, end_dt=t1)
            self.assertEqual(len(got), 3)
            self.assertEqual([r["cat"] for r in got], ["ui", "nav", "osk"])

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = event_log.main(["07:10-07:15", "--cat", "nav", "--file", p])
            self.assertEqual(rc, 0)
            lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)
            self.assertIn("[NAV", lines[0])
            self.assertIn("from=apps", lines[0])

            buf_json = io.StringIO()
            with redirect_stdout(buf_json):
                rc2 = event_log.main(["07:10–07:15", "--json", "--file", p])
            self.assertEqual(rc2, 0)
            parsed = [json.loads(ln) for ln in buf_json.getvalue().splitlines() if ln.strip()]
            self.assertEqual(len(parsed), 3)


class TestDiagnosticBundleExport(unittest.TestCase):
    def test_export_creates_tar_gz_with_events_and_errors(self):
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, ".cache", "pi5-touch-home")
            os.makedirs(cache, exist_ok=True)
            ev_p = os.path.join(cache, "events.log")
            with open(ev_p, "w", encoding="utf-8") as f:
                f.write(json.dumps(event_log.make_record("sys", "start", "launcher")) + "\n")
            with open(os.path.join(cache, "errors.log"), "w", encoding="utf-8") as f:
                f.write("sample error line\n")
            out_dir = os.path.join(d, "Könyvtár")
            old_env = os.environ.get("PTH_EVENTS_LOG")
            os.environ["PTH_EVENTS_LOG"] = ev_p
            try:
                ok, path = event_log.export_diagnostic_bundle(
                    out_dir=out_dir, home_dir=d, include_system=False,
                )
            finally:
                if old_env is None:
                    os.environ.pop("PTH_EVENTS_LOG", None)
                else:
                    os.environ["PTH_EVENTS_LOG"] = old_env

            self.assertTrue(ok, path)
            self.assertTrue(os.path.isfile(path))
            self.assertTrue(os.path.basename(path).startswith("hibanaplo-"))
            self.assertTrue(path.endswith(".tar.gz"))
            with tarfile.open(path, "r:gz") as tf:
                names = set(tf.getnames())
            self.assertIn("events.log", names)
            self.assertIn("errors.log", names)
            self.assertIn("summary.txt", names)

    def test_export_default_subfolder_sanitizes_all_logs_and_keeps_max_10(self):
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, ".cache", "pi5-touch-home")
            os.makedirs(cache, exist_ok=True)
            ev_p = os.path.join(cache, "events.log")
            with open(ev_p, "w", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": "2026-12-14T12:00:00+01:00", "cat": "net", "ev": "err",
                    "src": "test", "pid": 1,
                    "d": {"msg": "Authorization: Bearer secret_ev_tok 8.8.4.4 a@b.hu"},
                }) + "\n")
            with gzip.open(ev_p + ".1.gz", "wt", encoding="utf-8") as gf:
                gf.write(json.dumps({
                    "ts": "2026-12-14T11:00:00+01:00", "cat": "net", "ev": "err",
                    "src": "test", "pid": 1,
                    "d": {"msg": "ssid=OldSecretWifi mac=00:11:22:33:44:55"},
                }) + "\n")
            with open(os.path.join(cache, "errors.log"), "w", encoding="utf-8") as f:
                f.write("Traceback line 10 password=ErrSecretPass 93.184.216.34\n")
            with open(os.path.join(cache, "vnc.log"), "w", encoding="utf-8") as f:
                f.write("client user@domain.org connected from 198.51.100.77\n")

            sub_dir = os.path.join(d, "Könyvtár", "Hibanaplók")
            os.makedirs(sub_dir, exist_ok=True)
            for idx in range(12):
                old_p = os.path.join(sub_dir, f"hibanaplo-20260101-0000{idx:02d}.tar.gz")
                with open(old_p, "wb") as bf:
                    bf.write(b"old")

            old_env = os.environ.get("PTH_EVENTS_LOG")
            os.environ["PTH_EVENTS_LOG"] = ev_p
            try:
                ok, path = event_log.export_diagnostic_bundle(
                    out_dir=None, home_dir=d, include_system=False,
                )
            finally:
                if old_env is None:
                    os.environ.pop("PTH_EVENTS_LOG", None)
                else:
                    os.environ["PTH_EVENTS_LOG"] = old_env

            self.assertTrue(ok, path)
            self.assertEqual(os.path.dirname(path), sub_dir)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

            bundles = sorted(n for n in os.listdir(sub_dir) if n.startswith("hibanaplo-"))
            self.assertEqual(len(bundles), 10)
            self.assertIn(os.path.basename(path), bundles)
            self.assertNotIn("hibanaplo-20260101-000000.tar.gz", bundles)
            self.assertNotIn("hibanaplo-20260101-000002.tar.gz", bundles)

            with tarfile.open(path, "r:gz") as tf:
                ev_txt = tf.extractfile("events.log").read().decode("utf-8")
                gz_txt = gzip.decompress(tf.extractfile("events.log.1.gz").read()).decode("utf-8")
                err_txt = tf.extractfile("errors.log").read().decode("utf-8")
                vnc_txt = tf.extractfile("vnc.log").read().decode("utf-8")

            combined = ev_txt + "\n" + gz_txt + "\n" + err_txt + "\n" + vnc_txt
            for leak in (
                "secret_ev_tok", "8.8.4.4", "a@b.hu",
                "OldSecretWifi", "00:11:22:33:44:55",
                "ErrSecretPass", "93.184.216.34",
                "user@domain.org", "198.51.100.77",
            ):
                self.assertNotIn(leak, combined)
            self.assertIn("Traceback line 10", err_txt)


class TestEventLogProblemsAndSince(unittest.TestCase):
    def test_parse_since_relative_and_absolute(self):
        ref = datetime.datetime(2026, 12, 14, 10, 30, 0, tzinfo=datetime.timezone.utc)
        dt_rel = event_log.parse_since_spec("15m", ref_now=ref)
        self.assertEqual(dt_rel, datetime.datetime(2026, 12, 14, 10, 15, 0, tzinfo=datetime.timezone.utc))
        dt_abs = event_log.parse_since_spec("08:05:10", ref_now=ref)
        self.assertEqual(dt_abs, datetime.datetime(2026, 12, 14, 8, 5, 10, tzinfo=datetime.timezone.utc))

    def test_detect_event_problems_clean_and_errors(self):
        clean = [
            event_log.make_record("nav", "transition", "navigation", {"from": "home", "to": "apps"}),
            event_log.make_record("app", "launch", "android", {"pkg": "com.android.vending", "ok": True}),
        ]
        self.assertEqual(event_log.detect_event_problems(clean), [])

        bad = [
            event_log.make_record("app", "launch_err", "android", {"pkg": "com.example", "ok": False}),
            event_log.make_record("android", "splash_timeout", "android_splash", {"pkg": "com.example"}),
            event_log.make_record("net", "android_net_heal", "android", {"result": "netd_broken"}),
            event_log.make_record("ui", "dock_overlap", "launcher", {"ok": False, "h": 720, "expected_h": 664}),
            event_log.make_record("ui", "dock_repair_limit", "launcher", {"count": 5, "reason": "height_mismatch"}),
            event_log.make_record("sys", "start", "launcher"),
            event_log.make_record("sys", "start", "launcher"),
        ]
        probs = event_log.detect_event_problems(bad)
        evs = [p["ev"] for p in probs]
        self.assertIn("launch_err", evs)
        self.assertIn("splash_timeout", evs)
        self.assertIn("android_net_heal", evs)
        self.assertIn("dock_overlap", evs)
        self.assertIn("dock_repair_limit", evs)
        self.assertIn("multiple_starts", evs)

    def test_cli_problems_and_errors_log(self):
        with tempfile.TemporaryDirectory() as d:
            ev_p = os.path.join(d, "events.log")
            err_p = os.path.join(d, "errors.log")
            now = datetime.datetime.now().astimezone()
            ts_old = (now - datetime.timedelta(hours=2)).isoformat(timespec="milliseconds")
            ts_new = (now - datetime.timedelta(minutes=2)).isoformat(timespec="milliseconds")
            with open(ev_p, "w", encoding="utf-8") as f:
                f.write(json.dumps(event_log.make_record("app", "launch_err", "android", {"ok": False}, ts=ts_old)) + "\n")
                f.write(json.dumps(event_log.make_record("android", "splash_timeout", "splash", {"pkg": "com.x"}, ts=ts_new)) + "\n")
            old_ts_str = (now - datetime.timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
            new_ts_str = (now - datetime.timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
            with open(err_p, "w", encoding="utf-8") as f:
                f.write(f"[{old_ts_str}] régi hiba\n[{new_ts_str}] friss traceback hiba\n")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = event_log.main([
                    "--problems", "--since", "10m",
                    "--file", ev_p, "--errors-log", err_p, "--no-system",
                ])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("splash_timeout", out)
            self.assertIn("friss traceback hiba", out)
            self.assertNotIn("régi hiba", out)

            buf_j = io.StringIO()
            with redirect_stdout(buf_j):
                rc2 = event_log.main([
                    "--problems", "--since", "10m", "--json",
                    "--file", ev_p, "--errors-log", err_p, "--no-system",
                ])
            self.assertEqual(rc2, 0)
            rep = json.loads(buf_j.getvalue())
            self.assertEqual(rep["total_problems"], 2)
            self.assertEqual(len(rep["events"]), 1)
            self.assertEqual(len(rep["errors_log"]), 1)


if __name__ == "__main__":
    unittest.main()
