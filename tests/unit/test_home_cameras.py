"""Kamerák kiválasztása, sorrendje, elrendezése, háttérszálas képletöltője és HA-bekötése (67. kör)."""
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime

import _fake_ha as fake
import _helpers  # noqa: F401
import event_log
import ha_camera_feed as feed
import ha_cameras as cams
import ha_client
import ha_store as store

try:
    from PIL import Image, ImageDraw
except Exception:  # pragma: no cover
    Image = ImageDraw = None


def wait_for(fn, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return bool(fn())


def make_jpeg(w, h, color=(40, 110, 180), stripe=(240, 200, 60)):
    buf = io.BytesIO()
    im = Image.new("RGB", (w, h), color)
    dr = ImageDraw.Draw(im)
    dr.rectangle([0, 0, max(1, w // 3), max(1, h // 3)], fill=stripe)
    dr.ellipse([w // 3, h // 3, 2 * w // 3, 2 * h // 3], fill=(220, 220, 220))
    im.save(buf, format="JPEG", quality=85)
    im.close()
    return buf.getvalue()


def cam_house(n=4, hidden=(), disabled=()):
    h = fake.House()
    h.area("nappali", "Nappali")
    h.entity("light.teszt", "off", h.device("Lámpa", "nappali"), attrs={"supported_color_modes": ["onoff"]})
    for i in range(n):
        eid = f"camera.teszt_{i + 1}"
        d = h.device(f"Teszt kamera {i + 1}", "nappali" if i % 2 == 0 else None)
        h.entity(eid, "idle", d,
                 hidden_by="user" if i in hidden else None,
                 disabled_by="user" if i in disabled else None,
                 attrs={"supported_features": 2})
    return h


class TestCameraModel(unittest.TestCase):
    def _prefs(self, data=None):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = os.path.join(d.name, "ha-devices.json")
        if data is not None:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f)
        return store.Prefs(p)

    def test_find_and_defaults(self):
        h = cam_house(5, hidden=(2,), disabled=(4,))
        found = cams.find(h.areas, h.devices, h.entities, h.states)
        self.assertEqual([c.id for c in found], [f"camera.teszt_{i}" for i in range(1, 5)])
        self.assertEqual([c.default for c in found], [True, True, False, True])
        prefs = self._prefs()
        self.assertEqual([c.id for c in cams.visible_list(found, prefs)],
                         ["camera.teszt_1", "camera.teszt_2", "camera.teszt_4"])

    def test_duplicate_names_and_rename_stability(self):
        h = fake.House()
        for i in range(2):
            d = h.device("Kamera")
            h.entity(f"camera.dup_{i}", "idle", d, attrs={"supported_features": 2})
        found = cams.find(h.areas, h.devices, h.entities, h.states)
        self.assertEqual([c.name for c in found], ["Kamera", "Kamera (2)"])
        prefs = self._prefs()
        prefs.set_camera_visible(found[0].key, False, found[0].default)
        prefs.set_camera_order([found[1].key, found[0].key])
        prefs.save()
        # Átnevezés után ugyanazzal a nyilvántartási azonosítóval megmarad a döntés és a sorrend
        h.entities[0]["name"] = "Új név"
        h.states["camera.dup_0"]["attributes"]["friendly_name"] = "Új név"
        reloaded = store.Prefs(prefs.path)
        found2 = cams.find(h.areas, h.devices, h.entities, h.states)
        self.assertEqual([c.id for c in cams.ordered(found2, reloaded)], ["camera.dup_1", "camera.dup_0"])
        self.assertEqual([c.id for c in cams.visible_list(found2, reloaded)], ["camera.dup_1"])

    def test_old_prefs_loads_cleanly_and_keeps_decisions(self):
        old = {
            "starred": ["r:1"], "hidden": ["r:2"], "shown": ["r:3"],
            "rooms_off": ["sz1"], "confirm": ["r:4"], "color_off": ["r:5"],
            "here": "sz2", "order": {"*": ["r:1"]}, "favorites": ["r:1"],
            "thermo_on": ["r:6"], "thermo_off": [], "outside": "r:7", "weather": "w",
        }
        prefs = self._prefs(old)
        self.assertTrue(prefs.cameras_on)
        self.assertEqual(prefs.cam_hidden, set())
        self.assertEqual(prefs.cam_shown, set())
        self.assertEqual(prefs.cam_order, [])
        self.assertEqual(prefs.starred, ["r:1"])
        self.assertEqual(prefs.hidden, {"r:2"})
        self.assertEqual(prefs.rooms_off, {"sz1"})
        self.assertEqual(prefs.here, "sz2")
        self.assertEqual(prefs.outside, "r:7")
        prefs.cameras_on = False
        prefs.save()
        self.assertFalse(store.Prefs(prefs.path).cameras_on)

    def test_master_switch_and_moved_order(self):
        h = cam_house(3)
        found = cams.find(h.areas, h.devices, h.entities, h.states)
        prefs = self._prefs()
        prefs.cameras_on = False
        self.assertEqual(cams.visible_list(found, prefs), [])
        snap = cams.snapshot_data(found, prefs)
        self.assertFalse(snap["on"])
        self.assertEqual(snap["page"], [])
        self.assertEqual(len(snap["items"]), 3)
        self.assertEqual(cams.moved_order(["a", "b", "c"], "c", -1), ["a", "c", "b"])
        self.assertEqual(cams.moved_order(["a", "b", "c"], "a", -1), ["a", "b", "c"])
        self.assertEqual(cams.moved_order(["a", "b", "c"], "b", 1), ["a", "c", "b"])

    def test_proxy_url_validation(self):
        self.assertEqual(
            cams.parse_proxy_url("http://127.0.0.1:8123", "camera.teszt_1"),
            ("http", "127.0.0.1", 8123, "/api/camera_proxy/camera.teszt_1"),
        )
        for bad_id in ("camera.a/../b", "camera.a?token=x", "light.x", "camera.", "", None):
            self.assertIsNone(cams.parse_proxy_url("http://127.0.0.1:8123", bad_id))
        self.assertIsNone(cams.parse_proxy_url("ftp://example.com", "camera.ok"))


class TestCameraLayoutAndStatus(unittest.TestCase):
    def test_grid_plan_all_resolutions_and_counts(self):
        for sw, sh in ((1280, 720), (1920, 1080), (1024, 600), (1280, 800)):
            aw, ah = int(sw * 0.65), int(sh * 0.72)
            for n, want_cols, want_rows, want_scroll in (
                (0, 0, 0, False), (1, 1, 1, False), (2, 2, 1, False), (3, 2, 2, False), (4, 2, 2, False),
            ):
                p = cams.grid_plan(n, aw, ah, 12, 16)
                self.assertEqual((p["cols"], p["rows"], p["scrollable"]), (want_cols, want_rows, want_scroll), (sw, sh, n))
                if n > 0:
                    total_w = p["cols"] * p["cell_w"] + (p["cols"] - 1) * p["gap"] + 2 * p["pad"]
                    total_h = p["rows"] * p["cell_h"] + (p["rows"] - 1) * p["gap"] + 2 * p["pad"]
                    self.assertLessEqual(total_w, aw)
                    self.assertLessEqual(total_h, ah)
                    self.assertAlmostEqual(p["cell_w"] / p["cell_h"], 16 / 9, delta=0.05)
            p7 = cams.grid_plan(7, aw, ah, 12, 16)
            self.assertEqual((p7["cols"], p7["rows"]), (2, 4))
            self.assertTrue(p7["scrollable"])

    def test_modal_rect_fits_aspect_without_black_bars(self):
        # 720p, 16:9 kamera -> kb. 1000 × 560 kép
        x, y, cw, ch, iw, ih = cams.modal_rect(1280, 720, 56, 16, 56, 16 / 9, min_w=320)
        self.assertEqual((cw, iw), (iw, 1024))
        self.assertEqual(ih, 576)
        self.assertEqual(ch, 632)
        self.assertGreaterEqual(x, 16)
        self.assertGreaterEqual(y, 16)
        self.assertLessEqual(y + ch, 720 - 56 - 16)
        # 1680×1080 (nem 16:9) -> az ablak igazodik, fekete csík nincs
        _x, _y, cw2, _ch2, iw2, ih2 = cams.modal_rect(1280, 720, 56, 16, 56, 1680 / 1080, min_w=320)
        self.assertEqual(cw2, iw2)
        self.assertAlmostEqual(iw2 / ih2, 1680 / 1080, delta=0.01)
        # Álló kamera (9:16) -> nem torzul
        _x, _y, cw3, _ch3, iw3, ih3 = cams.modal_rect(1920, 1080, 84, 24, 84, 9 / 16, min_w=320)
        self.assertAlmostEqual(iw3 / ih3, 9 / 16, delta=0.01)
        self.assertLessEqual(cw3, 1920 - 48)

    def test_target_decode_and_fit_rects(self):
        # 4K (3840×2160) -> kis rácscsempébe kicsinyítve
        self.assertEqual(cams.target_decode_size(3840, 2160, 400, 225, "cover"), (400, 225))
        # Álló kép 16:9 keretbe: cover vág, contain nem vág
        self.assertEqual(cams.target_decode_size(1080, 1920, 400, 225, "cover")[0], 400)
        self.assertEqual(cams.target_decode_size(1080, 1920, 400, 225, "contain")[1], 225)
        # Kis forrás nem nagyítódik fel
        self.assertEqual(cams.target_decode_size(640, 360, 1920, 1080, "contain"), (640, 360))
        dx, dy, rw, rh = cams.fit_cover_rect(1080, 1920, 400, 225)
        self.assertAlmostEqual(rw, 400.0)
        self.assertGreater(rh, 225.0)
        self.assertAlmostEqual(dx, 0.0)
        self.assertLess(dy, 0.0)
        dx, dy, rw, rh = cams.fit_contain_rect(1080, 1920, 400, 225)
        self.assertAlmostEqual(rh, 225.0)
        self.assertLess(rw, 400.0)
        self.assertGreater(dx, 0.0)
        self.assertAlmostEqual(dy, 0.0)

    def test_status_text_rules(self):
        wall = datetime(2026, 12, 29, 13, 2, 0).timestamp()
        # Állókép: idő jelenik meg
        self.assertEqual(cams.status_text(False, True, wall, 100.0, False, None, 105.0), ("13:02", "time"))
        # Lejátszás indítása után amíg nincs friss kép: NEM „Élő”!
        self.assertEqual(cams.status_text(True, True, wall, 100.0, False, None, 102.0, 101.0), ("13:02", "time"))
        # Friss kép érkezett lejátszás közben (< 10 mp): „Élő”
        self.assertEqual(cams.status_text(True, True, wall, 105.0, True, None, 108.0, 101.0), ("Élő", "live"))
        # 10 mp után nincs friss kép: „Nincs friss kép · 13:02”
        self.assertEqual(cams.status_text(True, True, wall, 100.0, True, None, 110.5, 95.0), ("Nincs friss kép · 13:02", "stale"))
        # Hiba kép nélkül: „Nem elérhető”
        self.assertEqual(cams.status_text(True, False, None, None, False, "http_404", 110.0, 100.0), ("Nem elérhető", "error"))
        self.assertEqual(cams.status_text(False, False, None, None, False, "net_err", 110.0), ("Nem elérhető", "error"))
        # Backoff korlát
        self.assertEqual([cams.backoff_delay(i) for i in range(1, 9)], [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0])


class TestCameraFeedAndHA(unittest.TestCase):
    def test_decode_4k_portrait_and_corrupt(self):
        if Image is None:
            self.skipTest("PIL nincs telepítve")
        raw_4k = make_jpeg(3840, 2160)
        fw, fh, rgba, aspect = feed.decode_and_scale(raw_4k, 480, 270, "cover")
        self.assertEqual((fw, fh), (480, 270))
        self.assertEqual(len(rgba), 480 * 270 * 4)
        self.assertAlmostEqual(aspect, 16 / 9, delta=0.01)

        raw_port = make_jpeg(720, 1280)
        pw, ph, _pr, pasp = feed.decode_and_scale(raw_port, 600, 400, "contain")
        self.assertEqual(ph, 400)
        self.assertAlmostEqual(pw / ph, 9 / 16, delta=0.02)
        self.assertAlmostEqual(pasp, 9 / 16, delta=0.02)

        self.assertIsNone(feed.decode_and_scale(b"nem-kep", 320, 180))

    def test_hub_single_request_header_auth_size_limit_and_cancel(self):
        if Image is None:
            self.skipTest("PIL nincs telepítve")
        img = make_jpeg(640, 360)
        h = cam_house(2)

        def handler(eid, _idx):
            if eid == "camera.teszt_2":
                return 200, "image/jpeg", img, 4.0
            return 200, "image/jpeg", img, 0.05

        with fake.FakeHA(house=h, camera_handler=handler) as ha_srv:
            hub = feed.CameraFeedHub(poll_interval=0.1, timeout=5.0)
            hub.set_credentials(ha_srv.address, ha_srv.token)
            got_a, got_b = [], []
            hub.subscribe("camera.teszt_1", "grid", 320, 180, mode="once", cb=lambda _e, ev, st: got_a.append((ev, st["seq"])))
            hub.subscribe("camera.teszt_1", "widget", 320, 180, mode="once", cb=lambda _e, ev, st: got_b.append((ev, st["seq"])))
            self.assertTrue(wait_for(lambda: got_a and got_b, 3.0))
            time.sleep(0.15)
            # Két néző ugyanarra a kamerára = EGYETLEN kérés, kulcs fejlécben, query-ben soha
            reqs1 = [r for r in ha_srv.camera_requests if r[0] == "camera.teszt_1"]
            self.assertEqual(len(reqs1), 1)
            self.assertTrue(reqs1[0][1])
            self.assertFalse(reqs1[0][2])
            self.assertEqual(ha_srv.camera_max_parallel.get("camera.teszt_1"), 1)

            # Lassú kérés megszakítása azonnal felszabadít mindent
            hub.subscribe("camera.teszt_2", "grid", 320, 180, mode="once", cb=lambda *_a: None)
            self.assertTrue(wait_for(lambda: any(r[0] == "camera.teszt_2" for r in ha_srv.camera_requests), 2.0))
            t0 = time.monotonic()
            hub.clear_all()
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual(hub.active_count(), 0)
            self.assertEqual(hub.cached_frames(), 0)
            self.assertTrue(wait_for(lambda: hub.running_threads() == 0, 2.0))

    def test_fetch_max_bytes_and_no_secret_in_logs(self):
        h = cam_house(1)
        huge = b"X" * 4096

        def handler(_eid, _idx):
            return 200, "image/jpeg", huge, 0.0

        with tempfile.TemporaryDirectory() as d, fake.FakeHA(house=h, camera_handler=handler) as ha_srv:
            log_path = os.path.join(d, "events.log")
            old = os.environ.get("PTH_EVENTS_LOG")
            os.environ["PTH_EVENTS_LOG"] = log_path
            try:
                raw, err = feed.fetch_proxy_bytes(ha_srv.address, "camera.teszt_1", ha_srv.token, max_bytes=1024)
                self.assertIsNone(raw)
                self.assertEqual(err, "too_large")
                hub = feed.CameraFeedHub(timeout=2.0)
                hub.set_credentials(ha_srv.address, ha_srv.token)
                hub._log_err("http_404")
                hub.clear_all()
                if os.path.exists(log_path):
                    with open(log_path, encoding="utf-8") as lf:
                        txt = lf.read()
                else:
                    txt = ""
                self.assertNotIn(ha_srv.token, txt)
                self.assertNotIn("camera.teszt_1", txt)
                self.assertNotIn(ha_srv.address, txt)
            finally:
                if old is None:
                    os.environ.pop("PTH_EVENTS_LOG", None)
                else:
                    os.environ["PTH_EVENTS_LOG"] = old
            # Ensure event_log stays importable/used
            self.assertTrue(callable(event_log.log_event))

    def test_ha_client_camera_snapshot_and_lifecycle(self):
        img = make_jpeg(320, 180) if Image is not None else b""

        def handler(_eid, _idx):
            return 200, "image/jpeg", img, 0.01

        with tempfile.TemporaryDirectory() as d, fake.FakeHA(house=cam_house(2), camera_handler=handler) as ha_srv:
            tok_p = os.path.join(d, "ha-token.json")
            pref_p = os.path.join(d, "ha-devices.json")
            store.save_token(ha_srv.token, tok_p)
            cli = ha_client.HomeAssistant(token_file=tok_p, prefs_file=pref_p)
            cli.start(ha_srv.address)
            try:
                self.assertTrue(wait_for(lambda: cli.snapshot["status"] == "connected"))
                # Kamerák nincsenek a hétköznapi csempék közt
                self.assertFalse(any(t["entity_id"].startswith("camera.") for t in cli.snapshot["tiles"].values()))
                self.assertEqual(len(cli.snapshot["cameras"]["page"]), 2)
                # Kulcs elérhető csak a belső hívónak, a pillanatképben nincs benne
                self.assertEqual(cli.camera_credentials(), (ha_srv.address, ha_srv.token))
                self.assertNotIn(ha_srv.token, json.dumps(cli.snapshot))

                # Átrendezés és elrejtés
                k1, k2 = [it["key"] for it in cli.snapshot["cameras"]["items"]]
                cli.set_camera_order([k2, k1])
                self.assertTrue(wait_for(lambda: [it["key"] for it in cli.snapshot["cameras"]["items"]] == [k2, k1]))
                cli.set_camera_visible(k1, False)
                self.assertTrue(wait_for(lambda: len(cli.snapshot["cameras"]["page"]) == 1))
                cli.set_cameras_on(False)
                self.assertTrue(wait_for(lambda: cli.snapshot["cameras"]["page"] == []))
                cli.set_cameras_on(True)
                self.assertTrue(wait_for(lambda: len(cli.snapshot["cameras"]["page"]) == 1))

                # Egymás utáni „live” frissítés (soha nincs két párhuzamos kérés egy kamerához)
                live_got = []
                hub2 = feed.CameraFeedHub(poll_interval=0.05, timeout=5.0)
                hub2.set_credentials(ha_srv.address, ha_srv.token)
                before = len([r for r in ha_srv.camera_requests if r[0] == "camera.teszt_1"])
                hub2.subscribe("camera.teszt_1", "grid", 320, 180, mode="live",
                               cb=lambda _e, ev, st: ev == "frame" and live_got.append(st["seq"]))
                self.assertTrue(wait_for(lambda: len(live_got) >= 3, 3.0))
                hub2.clear_all()
                self.assertEqual(ha_srv.camera_max_parallel.get("camera.teszt_1"), 1)
                after = len([r for r in ha_srv.camera_requests if r[0] == "camera.teszt_1"])
                self.assertGreaterEqual(after - before, 3)

                # Új kamera magától megjelenik, a törölt eltűnik
                def add_cam(house):
                    house.entity("camera.uj_3", "idle", house.device("Új kamera"), attrs={"supported_features": 2})
                    ha_srv._fire("state_changed", {"entity_id": "camera.uj_3", "old_state": None,
                                                   "new_state": house.states["camera.uj_3"]})

                ha_srv.edit(add_cam, "entity_registry_updated")
                self.assertTrue(wait_for(lambda: len(cli.snapshot["cameras"]["items"]) == 3))
                ha_srv.remove("camera.uj_3")
                self.assertTrue(wait_for(lambda: len(cli.snapshot["cameras"]["items"]) == 2))

                # Kulcs törlésekor a kamera hitelesítés is eltűnik
                old_t = cli._last_thread
                cli.clear_token()
                self.assertEqual(cli.camera_credentials(), ("", ""))
                if old_t is not None:
                    old_t.join(2.0)
            finally:
                cli.stop(2.0)


class TestCameraQueueStaleAndIcons(unittest.TestCase):
    def test_sequential_queue_order_single_concurrency_and_retry_once(self):
        if Image is None:
            self.skipTest("PIL nincs telepítve")
        import threading
        img_a = make_jpeg(320, 180, (20, 60, 90))
        img_b = make_jpeg(320, 180, (90, 20, 60))
        lock = threading.Lock()
        in_flight = 0
        max_parallel = 0
        calls = []

        def fetcher(_addr, eid, _tok, cancel_event=None, on_conn=None, timeout=10.0, max_bytes=1024):
            nonlocal in_flight, max_parallel
            with lock:
                in_flight += 1
                max_parallel = max(max_parallel, in_flight)
                calls.append(eid)
                n = calls.count(eid)
            try:
                time.sleep(0.03)
                if eid == "camera.c2" and n == 1:
                    return None, "http_err"
                return (img_a if n % 2 else img_b), None
            finally:
                with lock:
                    in_flight -= 1

        hub = feed.CameraFeedHub(fetcher=fetcher, poll_interval=0.05, timeout=2.0)
        hub.set_credentials("http://127.0.0.1:8123", "tok")
        try:
            for eid in ("camera.c1", "camera.c2", "camera.c3", "camera.c4"):
                hub.subscribe(eid, "prefetch", 320, 180, mode="once", cb=lambda *_a: None, ha_state="idle")
            self.assertTrue(wait_for(lambda: len(calls) == 5 and hub.fetching_id() is None, 3.0))
            time.sleep(0.1)
            # Egyszerre szigorúan 1 kérés, és a hibás c2 a sor végén próbált újra egyszer
            self.assertEqual(max_parallel, 1)
            self.assertEqual(calls, ["camera.c1", "camera.c2", "camera.c3", "camera.c4", "camera.c2"])
            self.assertEqual(hub.cached_frames(), 4)

            # Friss (<30 mp) előre töltött kép újrahasználása új kérés nélkül
            got = []
            hub.subscribe("camera.c1", "grid", 320, 180, mode="once",
                          cb=lambda _e, ev, st: got.append((ev, st["seq"])), max_age_s=30.0)
            hub.unsubscribe("camera.c1", "prefetch")
            self.assertTrue(wait_for(lambda: bool(got), 1.0))
            time.sleep(0.1)
            self.assertEqual(len(calls), 5)

            # Elavult kép újra sorba áll
            hub.requeue_if_stale(["camera.c3"], max_age_s=0.0)
            self.assertTrue(wait_for(lambda: calls.count("camera.c3") == 2, 2.0))
        finally:
            hub.clear_all()
        self.assertEqual(hub.cached_frames(), 0)

    def test_slow_camera_cancelled_immediately_and_live_priority(self):
        if Image is None:
            self.skipTest("PIL nincs telepítve")
        import threading
        img = make_jpeg(320, 180)
        order = []
        lock = threading.Lock()
        release_c1 = threading.Event()

        def fetcher(_addr, eid, _tok, cancel_event=None, on_conn=None, timeout=10.0, max_bytes=1024):
            with lock:
                order.append(eid)
            if eid == "camera.c1":
                while not release_c1.is_set():
                    if cancel_event is not None and cancel_event.is_set():
                        return None, "cancelled"
                    time.sleep(0.01)
            return img, None

        hub = feed.CameraFeedHub(fetcher=fetcher, poll_interval=0.05, timeout=2.0)
        hub.set_credentials("http://127.0.0.1:8123", "tok")
        hub.subscribe("camera.c1", "prefetch", 320, 180, mode="once", ha_state="idle")
        self.assertTrue(wait_for(lambda: "camera.c1" in order, 1.0))
        hub.subscribe("camera.c2", "prefetch", 320, 180, mode="once", ha_state="idle")
        hub.subscribe("camera.c3", "grid", 320, 180, mode="live", ha_state="idle")
        release_c1.set()
        self.assertTrue(wait_for(lambda: ("camera.c2" in order and "camera.c3" in order), 2.0))
        # A lejátszott c3 megelőzte a sorban váró c2-t
        with lock:
            self.assertLess(order.index("camera.c3"), order.index("camera.c2"))
        t0 = time.monotonic()
        hub.clear_all()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertTrue(wait_for(lambda: hub.running_threads() == 0, 2.0))

    def test_powered_off_detection_recovery_and_available_stale(self):
        if Image is None:
            self.skipTest("PIL nincs telepítve")
        img1 = make_jpeg(320, 180, (40, 40, 40), (200, 200, 200))
        img2 = make_jpeg(320, 180, (20, 90, 180), (240, 210, 50))
        payloads = {"camera.off": img1, "camera.unavail_live": img1, "camera.stuck": img1}
        counts = {}

        def fetcher(_addr, eid, _tok, cancel_event=None, on_conn=None, timeout=10.0, max_bytes=1024):
            n = counts[eid] = counts.get(eid, 0) + 1
            if eid == "camera.unavail_live":
                return (img1 if n % 2 else img2), None
            return payloads[eid], None

        hub = feed.CameraFeedHub(fetcher=fetcher, poll_interval=0.05, timeout=2.0, stale_s=0.15)
        hub.set_credentials("http://127.0.0.1:8123", "tok")
        try:
            # 1) HA unavailable + bájtra azonos 2 kép -> kikapcsolt (Nem elérhető, idő/Élő/Lejátszás nélkül)
            hub.subscribe("camera.off", "grid", 320, 180, mode="once", ha_state="unavailable")
            # 2) HA unavailable + eltérő képek -> NEM kikapcsolt
            hub.subscribe("camera.unavail_live", "grid", 320, 180, mode="once", ha_state="unavailable")
            self.assertTrue(wait_for(lambda: (
                hub.state_of("camera.off")["powered_off"] is True
                and counts.get("camera.unavail_live", 0) >= 2
            ), 3.0))
            st_off = hub.state_of("camera.off")
            self.assertTrue(st_off["powered_off"])
            self.assertEqual(cams.status_text(
                False, True, st_off["last_ok_wall"], st_off["last_ok_mono"],
                st_off["live_fresh"], st_off["error"], time.monotonic(),
                powered_off=st_off["powered_off"], stale_same=st_off["stale_same"],
            ), ("Nem elérhető", "error"))
            st_live = hub.state_of("camera.unavail_live")
            self.assertFalse(st_live["powered_off"])

            # Visszatérés: új eltérő kép érkezik -> magától helyreáll
            payloads["camera.off"] = img2
            hub.requeue_if_stale(["camera.off"], max_age_s=0.0)
            self.assertTrue(wait_for(lambda: not hub.state_of("camera.off")["powered_off"], 2.0))

            # 3) HA elérhető, de lejátszás közben stale_s ideig azonos kép -> „Nincs friss kép”
            hub.subscribe("camera.stuck", "grid", 320, 180, mode="live", ha_state="idle")
            self.assertTrue(wait_for(lambda: hub.state_of("camera.stuck")["stale_same"] is True, 2.0))
            st_stuck = hub.state_of("camera.stuck")
            txt, kind = cams.status_text(
                True, True, st_stuck["last_ok_wall"], st_stuck["last_ok_mono"],
                st_stuck["live_fresh"], st_stuck["error"], time.monotonic(),
                powered_off=False, stale_same=st_stuck["stale_same"],
            )
            self.assertEqual(kind, "stale")
            self.assertTrue(txt.startswith("Nincs friss kép"))
        finally:
            hub.clear_all()

    def test_room_icons_from_ha_without_name_guessing(self):
        import ha_model
        import ha_store
        import ha_text
        h = fake.House()
        h.area("a1", "Nappali", icon="mdi:ab-testing")
        h.area("a2", "Konyha", icon="")
        h.area("a3", "Hálószoba", icon="mdi:unknown-room-xyz")
        h.area("a4", "Valami", icon="mdi:sofa-outline")
        for aid in ("a1", "a2", "a3", "a4"):
            h.entity(f"light.{aid}", "off", h.device(f"Lámpa {aid}", aid), attrs={"supported_color_modes": ["onoff"]})
        with tempfile.TemporaryDirectory() as d:
            prefs = ha_store.Prefs(os.path.join(d, "ha-devices.json"))
            lay = ha_model.build(h.areas, h.devices, h.entities, h.states, prefs)
        self.assertEqual(lay.room_icons["a1"], "mdi:ab-testing")
        self.assertEqual(ha_text.room_icon(lay.room_icons["a1"]), "room_lab")
        # Üres vagy ismeretlen ikon -> egységes semleges ikon (névből nem találgat!)
        self.assertEqual(ha_text.room_icon(lay.room_icons["a2"]), "room_default")
        self.assertEqual(ha_text.room_icon(lay.room_icons["a3"]), "room_default")
        self.assertEqual(ha_text.room_icon(lay.room_icons["a4"]), "room_sofa")
        self.assertEqual(ha_text.room_icon(None), "room_default")
        # Minden bejegyzett szobaikon létezik a src/icons/ mappában
        icons_dir = os.path.join(os.path.dirname(_helpers.SRC), "src", "icons")
        for icon_name in set(ha_text.ROOM_ICONS.values()) | {"room_default"}:
            self.assertTrue(os.path.isfile(os.path.join(icons_dir, icon_name + ".svg")), icon_name)


class TestCameraVideoHelpersAndPackaging(unittest.TestCase):
    def test_video_helpers_and_privacy_sanitization(self):
        import gzip
        self.assertTrue(cams.has_hls(2))
        self.assertTrue(cams.has_hls(3))
        self.assertFalse(cams.has_hls(1))
        self.assertFalse(cams.has_hls(0))
        self.assertEqual(
            cams.mjpeg_stream_url("http://127.0.0.1:8123", "camera.cam_1"),
            "http://127.0.0.1:8123/api/camera_proxy_stream/camera.cam_1",
        )
        self.assertIsNone(cams.mjpeg_stream_url("http://127.0.0.1:8123", "camera.a?token=x"))
        self.assertIsNone(cams.join_ha_url("http://127.0.0.1:8123", "https://evil.example/a.m3u8"))
        self.assertEqual(
            cams.join_ha_url("http://127.0.0.1:8123", "/api/hls/abc/master_playlist.m3u8"),
            "http://127.0.0.1:8123/api/hls/abc/master_playlist.m3u8",
        )
        master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=700000\nplaylist.m3u8\n"
        gz = gzip.compress(master.encode("utf-8"))
        sub = cams.resolve_hls_subplaylist(
            "http://127.0.0.1:8123",
            "/api/hls/tok123/master_playlist.m3u8",
            opener=lambda _u, timeout=8: gz,
        )
        self.assertEqual(sub, "http://127.0.0.1:8123/api/hls/tok123/playlist.m3u8")
        # 2 hiba után HLS állókép-kinyerés csak ha van HLS, nem unavailable és nem megy lejátszás
        self.assertFalse(cams.should_probe_hls_frame(1, 2, False))
        self.assertTrue(cams.should_probe_hls_frame(2, 2, False))
        self.assertFalse(cams.should_probe_hls_frame(2, 2, False, ha_state="unavailable"))
        self.assertFalse(cams.should_probe_hls_frame(2, 1, False))
        self.assertFalse(cams.should_probe_hls_frame(2, 2, True))
        # Sima memóriás BGRA videóméret és caps (soha nincs YUV/dmabuf, nincs nagyítás, páros méret)
        self.assertEqual(cams.video_target_size(1920, 1080, 1280, 720, "contain"), (1280, 720))
        self.assertEqual(cams.video_target_size(1680, 1080, 401, 225, "cover"), (400, 258))
        self.assertEqual(cams.video_target_size(640, 360, 1920, 1080, "contain"), (640, 360))
        c0 = cams.video_caps_string()
        c1 = cams.video_caps_string(1023, 575)
        self.assertIn("memory:SystemMemory", c0)
        self.assertIn("format=BGRA", c0)
        self.assertNotIn("DMABuf", c0)
        self.assertEqual(c1, "video/x-raw(memory:SystemMemory),format=BGRA,width=1022,height=574")
        # Nincs felbontás szerinti H.264 kivétel; minden döntés a HA-tól és a folyamból jön
        self.assertFalse(hasattr(cams, "h264_allowed"))
        self.assertEqual(cams.VIDEO_RETRY_MAX, 2)
        self.assertEqual(cams.stream_mode(2, ""), "hls")
        self.assertEqual(cams.stream_mode(0, ""), "mjpeg")
        self.assertEqual(cams.stream_mode(2, "web_rtc"), "webrtc")
        self.assertEqual(cams.stream_mode(2, "", ["web_rtc"]), "webrtc")
        self.assertEqual(cams.stream_mode(2, "", ["web_rtc", "hls"]), "hls")
        self.assertFalse(cams.should_probe_hls_frame(2, 2, False, stream_type="web_rtc"))
        # Támogatott és ismeretlen videótömörítések
        for ok_mime in ("video/x-h264", "video/x-h265, stream-format=(string)hvc1", "image/jpeg", "video/x-raw", ""):
            self.assertTrue(cams.is_supported_video_mime(ok_mime), ok_mime)
        for bad_mime in ("video/x-vp9", "video/x-av1", "video/mpeg", "video/x-theora"):
            self.assertFalse(cams.is_supported_video_mime(bad_mime), bad_mime)
        self.assertTrue(cams.is_hw_decoder("v4l2slh265dec"))
        self.assertTrue(cams.is_hw_decoder("custom_dec", "Codec/Decoder/Video/Hardware"))
        self.assertFalse(cams.is_hw_decoder("avdec_h265", "Codec/Decoder/Video"))
        self.assertFalse(cams.is_hw_decoder("avdec_h264", "Codec/Decoder/Video"))
        # Query-paraméteres master HLS URL feloldása és #EXT-X-STREAM-INF választás
        sub_q = cams.pick_hls_subplaylist(
            "http://127.0.0.1:8123/api/hls/tok/master.m3u8?auth=a/b",
            "#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,URI=\"audio.m3u8\"\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nvideo.m3u8\n",
            "http://127.0.0.1:8123",
        )
        self.assertEqual(sub_q, "http://127.0.0.1:8123/api/hls/tok/video.m3u8")
        # Hibanapló-szűrés: cím, kulcs és kamera-azonosító nem maradhat benne
        san = cams.sanitize_gst_err("GET http://127.0.0.1:8123/api/hls/secret?token=abc camera.cam_1 Bearer eyJ123 failed")
        for bad in ("127.0.0.1", "secret", "token", "camera.cam_1", "Bearer", "eyJ123"):
            self.assertNotIn(bad, san)
        self.assertIn("failed", san)

    def test_video_module_lazy_and_missing_plugin_fallback(self):
        from unittest import mock
        import ha_camera_video as vid
        # Lusta betöltés: importáláskor nincs GStreamer inicializálás
        events = []
        with mock.patch.object(vid, "_ensure_gst", return_value=None):
            ctrl = vid.CameraVideoController(
                dispatch=lambda fn: fn(),
                request_stream=lambda _e, cb: cb("/api/hls/x/master_playlist.m3u8", None),
                credentials_fn=lambda: ("http://127.0.0.1:8123", "tok"),
            )
            ok = ctrl.start("camera.c1", 2, lambda ev, eid, _p, reason: events.append((ev, eid, reason)))
            self.assertFalse(ok)
            self.assertEqual(events, [("fallback", "camera.c1", "no_gtk4")])
            self.assertIsNone(ctrl.active_eid())
            ctrl.stop_all()

    def test_video_controller_single_active_and_blocks_probe(self):
        from unittest import mock
        import ha_camera_video as vid
        started = []
        stopped = []

        class FakeSess:
            def __init__(self, eid, kind, callbacks, **_kw):
                self.eid = eid
                self.kind = kind
                self.paintable = object()
                self._cb = callbacks
                self.sizes = [(_kw.get("max_w"), _kw.get("max_h"), _kw.get("scale_mode"))]

            def start(self, _uri, token=""):
                started.append((self.eid, self.kind, bool(token)))
                return True

            def set_output_size(self, max_w, max_h, scale_mode=None):
                self.sizes.append((max_w, max_h, scale_mode))

            def stop(self):
                stopped.append(self.eid)

            def is_live_fresh(self):
                return True

            def stats(self):
                return {"width": 1280, "height": 720}

        with mock.patch.object(vid, "is_available", return_value=True), \
             mock.patch.object(vid, "is_disabled_after_crash", return_value=False), \
             mock.patch.object(vid, "VideoSession", FakeSess):
            ctrl = vid.CameraVideoController(
                dispatch=lambda fn: fn(),
                request_stream=lambda _e, cb: cb("/api/hls/x/master_playlist.m3u8", None),
                credentials_fn=lambda: ("http://127.0.0.1:8123", "tok"),
                resolve_fn=lambda _a, _r, timeout=8: "http://127.0.0.1:8123/api/hls/x/playlist.m3u8",
            )
            order_log = []
            orig_stop = FakeSess.stop

            def tracked_stop(self_s):
                order_log.append(("sess_stop", self_s.eid))
                orig_stop(self_s)

            with mock.patch.object(FakeSess, "stop", tracked_stop):
                ctrl.start("camera.c1", 2, lambda ev, eid, *_a: order_log.append((ev, eid)), max_w=400, max_h=224, scale_mode="cover")
                self.assertTrue(wait_for(lambda: any(e[0] == "camera.c1" for e in started), 2.0))
                sess1 = ctrl._session
                # Méretváltás ugyanarra a kamerára nem indítja újra a folyamot
                ctrl.set_output_size(1024, 576, scale_mode="contain")
                ctrl.start("camera.c1", 2, lambda ev, eid, *_a: order_log.append((ev, eid)), max_w=1280, max_h=720, scale_mode="contain")
                self.assertIs(ctrl._session, sess1)
                self.assertEqual(sess1.sizes[-2:], [(1024, 576, "contain"), (1280, 720, "contain")])
                self.assertFalse(ctrl.probe_hls_frame("camera.c2", 320, 180, lambda *_a: None, lambda *_a: None))
                # Második kamera indítása megállítja az elsőt: before_stop MINDIG sess.stop ELŐTT
                ctrl.start("camera.c2", 1, lambda ev, eid, *_a: order_log.append((ev, eid)))
                self.assertIn("camera.c1", stopped)
                self.assertLess(order_log.index(("before_stop", "camera.c1")), order_log.index(("sess_stop", "camera.c1")))
                self.assertTrue(wait_for(lambda: any(e[0] == "camera.c2" for e in started), 2.0))
                self.assertEqual(started[-1], ("camera.c2", "mjpeg", True))
                # Hiba/fallback esetén is before_stop -> sess_stop -> fallback sorrend
                ctrl._session._cb["on_fallback"]("camera.c2", "timeout")
                bi = order_log.index(("before_stop", "camera.c2"))
                si = order_log.index(("sess_stop", "camera.c2"))
                fi = order_log.index(("fallback", "camera.c2"))
                self.assertTrue(bi < si < fi, order_log)
                ctrl.stop_all()
                self.assertIsNone(ctrl.active_eid())

    def test_video_crash_guard_disables_until_next_update(self):
        from unittest import mock
        import ha_camera_video as vid
        with tempfile.TemporaryDirectory() as d:
            active_p = os.path.join(d, "camera-video-active")
            dis_p = os.path.join(d, "camera-video-disabled.json")
            err_p = os.path.join(d, "errors.log")
            env_patch = {
                "PTH_CAM_VIDEO_ACTIVE_FILE": active_p,
                "PTH_CAM_VIDEO_DISABLED_FILE": dis_p,
                "PTH_ERROR_LOG": err_p,
            }
            with mock.patch.dict(os.environ, env_patch):
                self.assertFalse(vid.is_disabled_after_crash())
                self.assertTrue(vid.mark_video_active())
                self.assertTrue(os.path.exists(active_p))
                self.assertTrue(vid.clear_video_active())
                self.assertFalse(os.path.exists(active_p))

                # Összeomlás szimulálása: előző PID jelzője kint maradt
                with open(active_p, "w", encoding="utf-8") as f:
                    f.write("999999\n")
                with mock.patch.object(vid, "video_version_tag", return_value="v0.7.1-a|libgst"):
                    self.assertTrue(vid.check_crash_on_startup(err_log_path=err_p))
                    self.assertFalse(os.path.exists(active_p))
                    self.assertTrue(vid.is_disabled_after_crash())
                    self.assertTrue(os.path.exists(err_p))
                    with open(err_p, encoding="utf-8") as ef:
                        self.assertIn("kameravideó kikapcsolva", ef.read())
                    # Kikapcsolva azonnal visszavált állóképre GStreamer betöltés nélkül
                    evs = []
                    ctrl = vid.CameraVideoController(
                        dispatch=lambda fn: fn(),
                        request_stream=lambda *_a: None,
                        credentials_fn=lambda: ("http://127.0.0.1:8123", "tok"),
                    )
                    self.assertFalse(ctrl.start("camera.c1", 2, lambda ev, eid, _p, r: evs.append((ev, eid, r))))
                    self.assertEqual(evs, [("fallback", "camera.c1", "disabled_after_crash")])
                    self.assertFalse(ctrl.probe_hls_frame("camera.c1", 320, 180, lambda *_a: None, lambda *_a: None))
                # Következő frissítés (új VERSION) újra engedélyezi a videót
                with mock.patch.object(vid, "video_version_tag", return_value="v0.7.2-b|libgst"):
                    self.assertFalse(vid.is_disabled_after_crash())
                    self.assertFalse(os.path.exists(dis_p))

    def test_optional_package_and_offline_update_resilience(self):
        root = os.path.dirname(_helpers.SRC)
        with open(os.path.join(root, "packages.txt"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        opt = [ln for ln in lines if ln.strip().startswith("gstreamer1.0-gtk4")]
        self.assertEqual(len(opt), 1)
        self.assertIn("# optional", opt[0])
        opt_av = [ln for ln in lines if ln.strip().startswith("gstreamer1.0-libav")]
        self.assertEqual(len(opt_av), 1)
        self.assertIn("# optional", opt_av[0])
        with open(os.path.join(root, "config.sh"), encoding="utf-8") as f:
            cfg = f.read()
        self.assertIn("REQ_PKGS=", cfg)
        self.assertIn("OPT_PKGS=", cfg)
        self.assertIn("OPT_MISSING", cfg)
        self.assertIn("ha_camera_video.py", cfg)
        with open(os.path.join(_helpers.SRC, "pi5-touch-home-check"), encoding="utf-8") as f:
            chk = f.read()
        self.assertIn("OPT_MISSING_PKGS", chk)
        self.assertIn("ha_camera_video.py", chk)

    def test_outside_update_waits_for_idle_then_restarts(self):
        timers = []
        toasts = []
        quits = []

        class FakeGLib:
            @staticmethod
            def timeout_add_seconds(s, fn):
                timers.append((s, fn))
                return len(timers)

        class FakeGio:
            class FileMonitorFlags:
                NONE = 0

            class File:
                @staticmethod
                def new_for_path(_p):
                    class M:
                        def connect(self, *_a):
                            pass

                    class F:
                        def monitor_file(self, *_a):
                            return M()
                    return F()

        ns = _helpers.load_defs(
            "updates.py", ["OutsideUpdate"],
            extra={
                "Gio": FakeGio, "GLib": FakeGLib, "os": os,
                "pth_post_update": type("P", (), {"build_id": staticmethod(lambda: ("v1", 0))}),
                "APP_PENDING_FILE": "/nonexistent-pth-pending-test",
                "RESTART_RETRY_S": 10,
            },
        )

        in_front = [True]

        class FakeApp:
            def app_in_front(self):
                return in_front[0]

            def show_toast(self, msg, _ic):
                toasts.append(msg)

            def quit(self):
                quits.append(True)

        ver = ["v1"]
        ou = ns["OutsideUpdate"](FakeApp(), lambda: False, build_id=lambda: (ver[0], 0))
        ver[0] = "v2"
        ou.check()
        # App elöl -> várakozik, újrapróbálás ütemezve
        self.assertEqual(toasts, [])
        self.assertEqual(quits, [])
        self.assertEqual(len(timers), 1)
        # Vissza a Kezdőlapra -> azonnal jelzi és kilépést időzít
        in_front[0] = False
        keep = timers[0][1]()
        self.assertFalse(keep)
        self.assertEqual(len(toasts), 1)
        self.assertEqual(len(timers), 2)
        timers[1][1]()
        self.assertEqual(quits, [True])


class TestCameraUniversalAndFlaky(unittest.TestCase):
    def test_hw_decoder_fallback_to_software_without_burning_retries(self):
        from unittest import mock
        import ha_camera_video as vid
        sessions = []

        class FakeSess:
            def __init__(self, eid, kind, callbacks, allow_hw=True, **_kw):
                self.eid = eid
                self.kind = kind
                self.allow_hw = allow_hw
                self.paintable = object()
                self._cb = callbacks
                self._had = False
                sessions.append(self)

            def start(self, _uri, token=""):
                return True

            def used_hw(self):
                return self.allow_hw

            def had_frame(self):
                return self._had

            def last_frame_wall(self):
                return time.time() if self._had else None

            def stop(self):
                pass

        evs = []
        with mock.patch.object(vid, "is_available", return_value=True), \
             mock.patch.object(vid, "is_disabled_after_crash", return_value=False), \
             mock.patch.object(vid, "VideoSession", FakeSess):
            ctrl = vid.CameraVideoController(
                dispatch=lambda fn: fn(),
                request_stream=lambda _e, cb: cb("/api/hls/h265/master.m3u8", None),
                credentials_fn=lambda: ("http://127.0.0.1:8123", "tok"),
                resolve_fn=lambda _a, _r, timeout=8: "http://127.0.0.1:8123/api/hls/h265/sub.m3u8",
            )
            ctrl.start("camera.hevc", 2, lambda ev, eid, _p, r: evs.append((ev, eid, r)))
            self.assertTrue(wait_for(lambda: len(sessions) == 1, 2.0))
            self.assertTrue(sessions[0].allow_hw)
            # Hardveres dekóder hibázik -> azonnal szoftveressel indul újra, fallback nélkül
            sessions[0]._cb["on_fallback"]("camera.hevc", "hw_decode_err")
            self.assertTrue(wait_for(lambda: len(sessions) == 2, 2.0))
            self.assertFalse(sessions[1].allow_hw)
            self.assertFalse(any(e[0] in ("fallback", "give_up") for e in evs))
            sessions[1]._had = True
            sessions[1]._cb["on_first_frame"]("camera.hevc", sessions[1].paintable, {"width": 1920, "height": 1080})
            self.assertTrue(any(e[0] == "first_frame" for e in evs))
            ctrl.stop_all()

    def test_running_video_retries_twice_then_gives_up_and_cancel_stops_retry(self):
        from unittest import mock
        import ha_camera_video as vid
        sessions = []
        scheduled = []
        cancelled = []

        class FakeSess:
            def __init__(self, eid, kind, callbacks, **_kw):
                self.eid = eid
                self.paintable = object()
                self._cb = callbacks
                self._had = False
                sessions.append(self)

            def start(self, _uri, token=""):
                return True

            def used_hw(self):
                return False

            def had_frame(self):
                return self._had

            def last_frame_wall(self):
                return 1700000000.0 if self._had else None

            def stop(self):
                pass

        def sched(_ms, fn):
            tid = len(scheduled) + 1
            scheduled.append((tid, fn))
            return tid

        evs = []
        with mock.patch.object(vid, "is_available", return_value=True), \
             mock.patch.object(vid, "is_disabled_after_crash", return_value=False), \
             mock.patch.object(vid, "VideoSession", FakeSess):
            ctrl = vid.CameraVideoController(
                dispatch=lambda fn: fn(),
                request_stream=lambda _e, cb: cb("/api/hls/flaky/master.m3u8", None),
                credentials_fn=lambda: ("http://127.0.0.1:8123", "tok"),
                resolve_fn=lambda _a, _r, timeout=8: "http://127.0.0.1:8123/api/hls/flaky/sub.m3u8",
                schedule_retry=sched,
                cancel_retry=cancelled.append,
            )
            ctrl.start("camera.flaky", 2, lambda ev, eid, _p, r: evs.append((ev, eid, r)))
            self.assertTrue(wait_for(lambda: len(sessions) == 1, 2.0))
            sessions[0]._had = True
            sessions[0]._cb["on_first_frame"]("camera.flaky", sessions[0].paintable, {"width": 1280, "height": 720})
            # 1. szakadás -> 1. újrapróbálás
            sessions[0]._cb["on_fallback"]("camera.flaky", "eos")
            self.assertEqual(ctrl.pending_eid(), "camera.flaky")
            self.assertTrue(ctrl.is_managing("camera.flaky"))
            self.assertEqual(len(scheduled), 1)
            scheduled[0][1]()
            self.assertTrue(wait_for(lambda: len(sessions) == 2, 2.0))
            # 2. szakadás -> 2. újrapróbálás
            sessions[1]._cb["on_fallback"]("camera.flaky", "timeout")
            self.assertEqual(len(scheduled), 2)
            scheduled[1][1]()
            self.assertTrue(wait_for(lambda: len(sessions) == 3, 2.0))
            # 3. szakadás (elfogyott a 2 próba) -> give_up (marad a Lejátszás gomb), több próba nincs
            sessions[2]._cb["on_fallback"]("camera.flaky", "timeout")
            self.assertEqual(len(scheduled), 2)
            self.assertEqual(evs[-1][0], "give_up")
            self.assertIsNone(ctrl.active_eid())
            self.assertIsNone(ctrl.pending_eid())

            # Megállítás függő újrapróbálás közben: a késői időzítő NEM indíthatja újra
            evs.clear()
            ctrl.start("camera.flaky", 2, lambda ev, eid, _p, r: evs.append((ev, eid, r)))
            self.assertTrue(wait_for(lambda: len(sessions) == 4, 2.0))
            sessions[3]._had = True
            sessions[3]._cb["on_first_frame"]("camera.flaky", sessions[3].paintable, {"width": 1280, "height": 720})
            sessions[3]._cb["on_fallback"]("camera.flaky", "eos")
            self.assertEqual(len(scheduled), 3)
            ctrl.stop()
            self.assertIn(scheduled[2][0], cancelled)
            scheduled[2][1]()
            self.assertEqual(len(sessions), 4)

    def test_webrtc_only_and_rapid_switches_keep_single_active(self):
        from unittest import mock
        import ha_camera_video as vid
        live_now = set()
        max_live = [0]
        started = []

        class FakeSess:
            def __init__(self, eid, kind, callbacks, **_kw):
                self.eid = eid
                self.kind = kind
                self.paintable = object()
                self._cb = callbacks

            def start(self, _uri, token=""):
                live_now.add(self.eid)
                max_live[0] = max(max_live[0], len(live_now))
                started.append(self.eid)
                return True

            def used_hw(self):
                return False

            def had_frame(self):
                return False

            def last_frame_wall(self):
                return None

            def stop(self):
                live_now.discard(self.eid)

        evs = []
        with mock.patch.object(vid, "is_available", return_value=True), \
             mock.patch.object(vid, "is_disabled_after_crash", return_value=False), \
             mock.patch.object(vid, "VideoSession", FakeSess):
            ctrl = vid.CameraVideoController(
                dispatch=lambda fn: fn(),
                request_stream=lambda e, cb: cb(f"/api/hls/{e}/master.m3u8", None),
                credentials_fn=lambda: ("http://127.0.0.1:8123", "tok"),
                resolve_fn=lambda _a, r, timeout=8: f"http://127.0.0.1:8123{r}",
            )
            # Csak WebRTC: azonnal frissülő képre vált, GStreamer munkamenet nélkül
            ok = ctrl.start("camera.rtc", 2, lambda ev, eid, _p, r: evs.append((ev, eid, r)), stream_type="web_rtc")
            self.assertFalse(ok)
            self.assertEqual(evs[-1], ("fallback", "camera.rtc", "webrtc_only"))
            self.assertEqual(started, [])

            # Gyors egymás utáni váltások: egyszerre soha nincs 2, a végén csak az utolsó aktív
            for i in range(15):
                eid = f"camera.c{(i % 4) + 1}"
                ctrl.start(eid, 2 if i % 2 else 0, lambda *_a: None)
            self.assertTrue(wait_for(lambda: ctrl.active_eid() == "camera.c3" and len(live_now) <= 1, 2.0))
            self.assertLessEqual(max_live[0], 1)
            ctrl.stop_all()
            self.assertEqual(len(live_now), 0)

    def test_flaky_camera_state_propagation_auto_recovery_and_non_blocking_queue(self):
        if Image is None:
            self.skipTest("PIL nincs telepítve")
        img1 = make_jpeg(320, 180, (30, 60, 120))
        img2 = make_jpeg(320, 180, (120, 60, 30))
        h = cam_house(3)
        h.states["camera.teszt_2"]["attributes"]["frontend_stream_type"] = "web_rtc"

        with tempfile.TemporaryDirectory() as d, fake.FakeHA(house=h) as ha_srv:
            ha_srv.camera_capabilities = {"camera.teszt_1": ["hls"], "camera.teszt_2": ["web_rtc"], "camera.teszt_3": ["hls"]}
            tok_p = os.path.join(d, "ha-token.json")
            pref_p = os.path.join(d, "ha-devices.json")
            store.save_token(ha_srv.token, tok_p)
            cli = ha_client.HomeAssistant(token_file=tok_p, prefs_file=pref_p)
            cli.start(ha_srv.address)
            try:
                self.assertTrue(wait_for(lambda: cli.snapshot["status"] == "connected"))
                # Élőben továbbítja a kamera state váltását (idle -> unavailable -> idle)
                ha_srv.state("camera.teszt_1", "unavailable")
                self.assertTrue(wait_for(lambda: any(
                    it["id"] == "camera.teszt_1" and it["state"] == "unavailable"
                    for it in cli.snapshot["cameras"]["items"]
                ), 2.0))
                ha_srv.state("camera.teszt_1", "idle")
                self.assertTrue(wait_for(lambda: any(
                    it["id"] == "camera.teszt_1" and it["state"] == "idle"
                    for it in cli.snapshot["cameras"]["items"]
                ), 2.0))
                # Csak WebRTC kamera request_camera_stream-je hiba nélkül 'webrtc_only'-t ad
                got_rtc = []
                cli.request_camera_stream("camera.teszt_2", lambda rel, err: got_rtc.append((rel, err)))
                self.assertTrue(wait_for(lambda: bool(got_rtc), 2.0))
                self.assertEqual(got_rtc[0], (None, "webrtc_only"))
            finally:
                cli.stop(2.0)

        # CameraFeedHub: hiányzó kamera nem lassítja a többieket; eltűnés -> Nem elérhető; visszatérés -> magától új kép
        order = []
        frame_ver = [1]

        def fetcher(_addr, eid, _tok, cancel_event=None, on_conn=None, timeout=10.0, max_bytes=1024):
            order.append(eid)
            if eid == "camera.missing":
                return None, "timeout"
            return (img1 if frame_ver[0] == 1 else img2), None

        hub = feed.CameraFeedHub(fetcher=fetcher, poll_interval=0.05, timeout=5.0)
        hub.set_credentials("http://127.0.0.1:8123", "tok")
        try:
            hub.subscribe("camera.missing", "grid", 320, 180, mode="once", ha_state="unavailable")
            hub.subscribe("camera.ok1", "grid", 320, 180, mode="once", ha_state="idle")
            hub.subscribe("camera.ok2", "grid", 320, 180, mode="once", ha_state="idle")
            self.assertTrue(wait_for(lambda: len(order) >= 3 and hub.fetching_id() is None, 3.0))
            # A hiányzó kamera az elérhető kamerák MÖGÉ került a sorban (vagy legfeljebb az első elindult utána)
            self.assertTrue(hub.state_of("camera.missing")["powered_off"])
            self.assertIsNotNone(hub.state_of("camera.ok1")["frame"])
            self.assertIsNotNone(hub.state_of("camera.ok2")["frame"])

            # Elérhető kamera eltűnik -> azonnal „Nem elérhető” (powered_off=True)
            hub.set_ha_states({"camera.ok1": "unavailable"})
            self.assertTrue(hub.state_of("camera.ok1")["powered_off"])

            # Visszatér -> kézi frissítés nélkül magától új állóképet kér!
            seq_before = hub.state_of("camera.ok1")["seq"]
            frame_ver[0] = 2
            hub.set_ha_states({"camera.ok1": "idle"})
            self.assertTrue(wait_for(lambda: (
                not hub.state_of("camera.ok1")["powered_off"]
                and hub.state_of("camera.ok1")["seq"] > seq_before
            ), 2.0))
        finally:
            hub.clear_all()


class TestCameraTap(unittest.TestCase):
    def test_only_a_real_tap_counts(self):
        size, slop = (400, 300), 16
        for name, now, want in (("helyben", (100, 100), True), ("remegő ujj", (110, 108), True), ("elhúzva a képen", (180, 140), False),
                                ("sarkosan", (114, 114), False)):
            with self.subTest(name):
                self.assertIs(cams.is_tap((100, 100), now, size, slop), want)
        self.assertFalse(cams.is_tap((395, 295), (402, 296), size, slop), "a csempén kívül felengedve")
        self.assertFalse(cams.is_tap(None, (100, 100), size, slop), "a már elhúzott ujj visszatérve sem koppint")


class TestCameraOverlayStyleAndNoOverlap(unittest.TestCase):
    @staticmethod
    def _overlaps(a, b):
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah

    def test_single_overlay_style_in_design_and_icon_only_open(self):
        import design
        ov = design.CAM_OVERLAY
        self.assertGreaterEqual(ov["btn"], 48)
        self.assertGreaterEqual(ov["head_btn"], 48)
        self.assertGreater(ov["icon"], 0)
        css = design.build_css(2 / 3)
        self.assertIn(".ds-cam-ov-btn", css)
        self.assertIn(".ds-cam-ov-pill", css)
        self.assertIn(".ds-cam-head-btn", css)
        self.assertNotIn(".ds-cam-hit:active", css)
        self.assertNotIn(".ds-cam-open-lbl", css)
        # Megnyitás minden méretben csak ikon
        for w in (200, 320, 480, 900):
            self.assertFalse(cams.show_open_label(w, 1.0))

    def test_no_overlap_across_counts_scales_and_resolutions(self):
        import design
        import display
        ov = design.CAM_OVERLAY
        for sw, sh in ((1280, 720), (1920, 1080)):
            for scale_f in (0.9, 1.0, 1.1, 1.2):
                ui_s = display.ui_scale(sw, scale_f)
                f = design.dp_factor(ui_s)
                pan_w = min(round(design.SIZE["hp_w"] * f), sw - 2 * round(design.SIZE["hp_gap"] * f))
                pan_h = min(round(design.SIZE["hp_h"] * f), sh - round(design.SIZE["wb_height"] * f) - 2 * round(design.SIZE["hp_gap"] * f))
                avail_w = pan_w - round(design.SIZE["hp_rail"] * f)
                avail_h = pan_h - round(62 * f)
                for n in (1, 2, 4, 6):
                    plan = cams.grid_plan(n, avail_w, avail_h, round(12 * f), round(16 * f))
                    cw, ch = plan["cell_w"], plan["cell_h"]
                    rects = cams.tile_overlay_rects(cw, ch, f, btn_dp=ov["btn"], margin_dp=ov["margin"])
                    # A lejátszás/megállítás jel pontosan a látható kép közepén áll (alsó névsáv nélkül)
                    bar_h = rects["info_bar"][3]
                    cx_btn = rects["center_btn"][0] + rects["center_btn"][2] / 2.0
                    cy_btn = rects["center_btn"][1] + rects["center_btn"][3] / 2.0
                    self.assertAlmostEqual(cx_btn, cw / 2.0, delta=1.0, msg=(sw, scale_f, n))
                    self.assertAlmostEqual(cy_btn, (ch - bar_h) / 2.0, delta=1.0, msg=(sw, scale_f, n))
                    # Semmi nem takarja egymást
                    pairs = (
                        ("center_btn", "info_bar"),
                        ("center_btn", "open_btn"),
                        ("center_btn", "wait_pill"),
                        ("open_btn", "wait_pill"),
                        ("open_btn", "info_bar"),
                        ("wait_pill", "info_bar"),
                    )
                    for a, b in pairs:
                        self.assertFalse(
                            self._overlaps(rects[a], rects[b]),
                            f"átfedés {a} vs {b} ({sw}x{sh}, {scale_f}x, {n} cam): {rects}",
                        )


if __name__ == "__main__":
    unittest.main()
