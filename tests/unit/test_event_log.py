"""Fekete doboz eseménynapló (src/event_log.py) egységtesztjei."""
import datetime
import gzip
import io
import json
import os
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

    def test_net_strips_network_names(self):
        clean = event_log.sanitize_data(
            {"connected": True, "signal": 82, "ssid": "HomeWiFi", "network": "MyNet", "iface": "wlan0"},
            cat="net",
        )
        self.assertEqual(clean, {"connected": True, "signal": 82, "iface": "wlan0"})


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
            event_log.make_record("sys", "start", "launcher"),
            event_log.make_record("sys", "start", "launcher"),
        ]
        probs = event_log.detect_event_problems(bad)
        evs = [p["ev"] for p in probs]
        self.assertIn("launch_err", evs)
        self.assertIn("splash_timeout", evs)
        self.assertIn("android_net_heal", evs)
        self.assertIn("dock_overlap", evs)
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
