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


if __name__ == "__main__":
    unittest.main()
