"""Ablakpárok (src/window_pairs.py) egységtesztjei – Pi és Wayland nélkül."""
import os
import tempfile
import unittest

import _helpers  # noqa: F401
import window_pairs as wp


def _win(wid, ident, app_id, title="", active=False, minimized=False, maximized=False, fullscreen=False):
    return {
        "id": wid,
        "identifier": ident,
        "app_id": app_id,
        "title": title,
        "active": active,
        "minimized": minimized,
        "maximized": maximized,
        "fullscreen": fullscreen,
        "ready": True,
    }


class TestWindowPairs(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_dir = os.environ.get("PTH_WINDOW_PAIRS_DIR")
        self._old_file = os.environ.get("PTH_WINDOW_PAIRS_FILE")
        self._old_thumbs = os.environ.get("PTH_THUMBS_DIR")
        os.environ["PTH_WINDOW_PAIRS_DIR"] = self._tmp.name
        os.environ["PTH_WINDOW_PAIRS_FILE"] = os.path.join(self._tmp.name, "window-pairs.json")
        os.environ["PTH_THUMBS_DIR"] = os.path.join(self._tmp.name, "thumbs")
        self.path = os.environ["PTH_WINDOW_PAIRS_FILE"]

    def tearDown(self):
        for k, v in (
            ("PTH_WINDOW_PAIRS_DIR", self._old_dir),
            ("PTH_WINDOW_PAIRS_FILE", self._old_file),
            ("PTH_THUMBS_DIR", self._old_thumbs),
        ):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_create_update_swap_and_ratio_snap(self):
        w_l = _win(1, "ext-naut", "org.gnome.Nautilus", "Fájlok", active=True)
        w_r = _win(2, "ext-calc", "org.gnome.Calculator", "Számológép")
        p = wp.upsert_pair(w_l, w_r, ratio=0.68, active_side="left", path=self.path, now=10.0)
        self.assertIsNotNone(p)
        self.assertEqual(p["ratio"], 0.7)
        self.assertEqual(p["active_side"], "left")
        # 0600 fájl jogosultság Linuxon
        if os.name == "posix":
            self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

        p2 = wp.update_pair(p["id"], ratio=0.31, swap=True, path=self.path, now=12.0)
        self.assertEqual(p2["ratio"], 0.3)
        self.assertEqual(p2["left"]["identifier"], "ext-calc")
        self.assertEqual(p2["right"]["identifier"], "ext-naut")
        self.assertEqual(p2["active_side"], "right")

    def test_android_rejected_and_same_window_rejected(self):
        w_a = _win(1, "ext-wd", "waydroid.com.google.android.youtube", "YouTube")
        w_l = _win(2, "ext-naut", "org.gnome.Nautilus", "Fájlok")
        self.assertIsNone(wp.upsert_pair(w_a, w_l, path=self.path))
        self.assertIsNone(wp.upsert_pair(w_l, w_a, path=self.path))
        self.assertIsNone(wp.upsert_pair(w_l, w_l, path=self.path))
        self.assertEqual(wp.load_pairs(path=self.path), [])

    def test_multiple_pairs_and_single_membership(self):
        w1 = _win(1, "ext-1", "org.gnome.Nautilus", "Fájlok")
        w2 = _win(2, "ext-2", "org.gnome.Calculator", "Számológép")
        w3 = _win(3, "ext-3", "chromium", "Lap A")
        w4 = _win(4, "ext-4", "chrome-www.youtube.com__-Default", "YouTube")
        p1 = wp.upsert_pair(w1, w2, ratio=0.5, path=self.path)
        p2 = wp.upsert_pair(w3, w4, ratio=0.7, path=self.path)
        self.assertEqual(len(wp.load_pairs(path=self.path)), 2)
        # w1 új párba lép w3-mal -> mindkét régi pár felbomlik, csak az új marad
        p3 = wp.upsert_pair(w1, w3, ratio=0.3, path=self.path)
        cur = wp.load_pairs(path=self.path)
        self.assertEqual(len(cur), 1)
        self.assertEqual(cur[0]["id"], p3["id"])
        self.assertNotIn(p1["id"], [x["id"] for x in cur])
        self.assertNotIn(p2["id"], [x["id"] for x in cur])

    def test_two_chromium_windows_distinct_and_cross_connection(self):
        c1 = _win(10, "ext-chr-1", "chromium", "Új lap", active=True)
        c2 = _win(11, "ext-chr-2", "chromium", "Új lap", active=False)
        p = wp.upsert_pair(c1, c2, ratio=0.7, active_side="left", path=self.path)
        # Második kapcsolat teljesen más wlr ID-kkal
        c1_other = _win(91, "ext-chr-1", "chromium", "Hírek", active=False)
        c2_other = _win(92, "ext-chr-2", "chromium", "Új lap", active=True)
        found_p, side = wp.find_pair_for_window(wp.load_pairs(path=self.path), c2_other)
        self.assertEqual(found_p["id"], p["id"])
        self.assertEqual(side, "right")

        # Ha c1_other címe változik, stabil identifier alapján megmarad és frissül a cím!
        rec = wp.reconcile_with_windows([c1_other, c2_other], path=self.path)
        self.assertEqual(len(rec["pairs"]), 1)
        self.assertEqual(rec["pairs"][0]["left"]["title"], "Hírek")
        self.assertEqual(rec["dissolved"], [])

        # Ha c1 bezárul -> c2_other kerül a survivors listába
        rec2 = wp.reconcile_with_windows([c2_other], path=self.path)
        self.assertEqual(len(rec2["dissolved"]), 1)
        self.assertEqual(len(rec2["survivors"]), 1)
        self.assertEqual(rec2["survivors"][0]["identifier"], "ext-chr-2")
        self.assertEqual(wp.load_pairs(path=self.path), [])

    def test_minimize_persists_and_maximize_dissolves(self):
        w1 = _win(1, "ext-naut", "org.gnome.Nautilus", "Fájlok")
        w2 = _win(2, "ext-calc", "org.gnome.Calculator", "Számológép")
        p = wp.upsert_pair(w1, w2, ratio=0.5, active_side="right", minimized=True, path=self.path)
        # Lerakott pár (mindkettő minimized) megmarad
        rec = wp.reconcile_with_windows(
            [_win(10, "ext-naut", "org.gnome.Nautilus", "Fájlok", minimized=True),
             _win(20, "ext-calc", "org.gnome.Calculator", "Számológép", minimized=True)],
            path=self.path,
        )
        self.assertEqual(len(rec["pairs"]), 1)
        self.assertEqual(rec["dissolved"], [])

        # Ha újra látható és az egyik maximalizálódik (türelmi idő után) -> pár megszűnik
        wp.update_pair(p["id"], minimized=False, path=self.path, now=10.0)
        # Türelmi időn belül (UnMaximize közben) még NEM szűnik meg
        rec_grace = wp.reconcile_with_windows(
            [_win(10, "ext-naut", "org.gnome.Nautilus", "Fájlok", maximized=True),
             _win(20, "ext-calc", "org.gnome.Calculator", "Számológép")],
            path=self.path,
            now=10.5,
        )
        self.assertEqual(len(rec_grace["pairs"]), 1)
        self.assertEqual(rec_grace["dissolved"], [])

        rec2 = wp.reconcile_with_windows(
            [_win(10, "ext-naut", "org.gnome.Nautilus", "Fájlok", maximized=True),
             _win(20, "ext-calc", "org.gnome.Calculator", "Számológép")],
            path=self.path,
            now=15.0,
        )
        self.assertEqual(len(rec2["dissolved"]), 1)
        self.assertEqual(wp.load_pairs(path=self.path), [])

    def test_fullscreen_suspends_and_restores_pair(self):
        w1 = _win(1, "ext-chr", "chromium", "Videó")
        w2 = _win(2, "ext-calc", "org.gnome.Calculator", "Számológép")
        p = wp.upsert_pair(w1, w2, ratio=0.7, active_side="left", path=self.path)
        # Teljes képernyőre lép -> pár NEM szűnik meg, fullscreen_side beáll
        rec_fs = wp.reconcile_with_windows(
            [_win(1, "ext-chr", "chromium", "Videó", fullscreen=True),
             _win(2, "ext-calc", "org.gnome.Calculator", "Számológép")],
            path=self.path,
        )
        self.assertEqual(rec_fs["dissolved"], [])
        self.assertEqual(rec_fs["pairs"][0]["fullscreen_side"], "left")
        # Teljes képernyőről kilép -> restore_from_fs-be kerül!
        rec_back = wp.reconcile_with_windows(
            [_win(1, "ext-chr", "chromium", "Videó", fullscreen=False),
             _win(2, "ext-calc", "org.gnome.Calculator", "Számológép")],
            path=self.path,
        )
        self.assertEqual(len(rec_back["restore_from_fs"]), 1)
        self.assertEqual(rec_back["restore_from_fs"][0]["id"], p["id"])
        self.assertIsNone(rec_back["pairs"][0]["fullscreen_side"])

        # Ha teljes képernyő közben a másik bezárul -> megszűnik, az élő survivor lesz
        wp.update_pair(p["id"], fullscreen_side="left", path=self.path)
        rec_dead = wp.reconcile_with_windows(
            [_win(1, "ext-chr", "chromium", "Videó", fullscreen=True)],
            path=self.path,
        )
        self.assertEqual(len(rec_dead["dissolved"]), 1)
        self.assertEqual(rec_dead["survivors"][0]["identifier"], "ext-chr")

    def test_dialog_does_not_dissolve_pair(self):
        w1 = _win(1, "ext-naut", "org.gnome.Nautilus", "Fájlok")
        w2 = _win(2, "ext-calc", "org.gnome.Calculator", "Számológép")
        dlg = _win(9, "ext-dlg", "xdg-desktop-portal-gtk", "Kérdés", active=True)
        wp.upsert_pair(w1, w2, ratio=0.5, path=self.path)
        rec = wp.reconcile_with_windows([w1, w2, dlg], path=self.path)
        self.assertEqual(len(rec["pairs"]), 1)
        self.assertEqual(rec["dissolved"], [])

    def test_switcher_grouping_and_app_count(self):
        w1 = _win(1, "ext-naut", "org.gnome.Nautilus", "Fájlok", active=True)
        w2 = _win(2, "ext-calc", "org.gnome.Calculator", "Számológép")
        w3 = _win(3, "ext-chr", "chromium", "Chromium")
        p = wp.upsert_pair(w1, w2, ratio=0.3, active_side="left", path=self.path)
        cards = wp.group_switcher_entries([w1, w2, w3], wp.load_pairs(path=self.path))
        self.assertEqual(len(cards), 2)
        self.assertTrue(cards[0]["is_pair"])
        self.assertEqual(cards[0]["pair_id"], p["id"])
        self.assertEqual(cards[0]["ratio"], 0.3)
        self.assertEqual(cards[0]["app_count"], 2)
        self.assertTrue(cards[0]["active"])
        self.assertEqual(cards[1]["app_id"], "chromium")
        # Összes app darabszám: 1 pár (2) + 1 egyedi (1) = 3
        self.assertEqual(wp.total_app_count(cards), 3)

        # Ha csak az egyik tag van jelen, nem keletkezik hibás pár-kártya
        cards_partial = wp.group_switcher_entries([w1, w3], wp.load_pairs(path=self.path))
        self.assertEqual(len(cards_partial), 2)
        self.assertFalse(any(c.get("is_pair") for c in cards_partial))

    def test_find_pair_for_spec_and_cleanup_on_start(self):
        w1 = _win(1, "ext-naut", "org.gnome.Nautilus", "Fájlok", minimized=True)
        w2 = _win(2, "ext-calc", "org.gnome.Calculator", "Számológép", minimized=True)
        p = wp.upsert_pair(w1, w2, ratio=0.5, minimized=True, path=self.path)
        found, mwin = wp.find_pair_for_spec(
            wp.load_pairs(path=self.path),
            [w1, w2],
            {"app_id": "org.gnome.Calculator"},
            lambda aid, sp: str(aid).lower() == str(sp.get("app_id")).lower(),
        )
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], p["id"])
        self.assertEqual(mwin["identifier"], "ext-calc")

        cleared = wp.clear_all(path=self.path)
        self.assertEqual(len(cleared), 1)
        self.assertEqual(wp.load_pairs(path=self.path), [])

    def test_compose_pair_preview_png_optional(self):
        if wp.Image is None:
            self.skipTest("Pillow nincs telepítve")
        p_l = os.path.join(self._tmp.name, "l.png")
        p_r = os.path.join(self._tmp.name, "r.png")
        p_out = os.path.join(self._tmp.name, "pair.png")
        wp.Image.new("RGB", (400, 300), (40, 120, 80)).save(p_l)
        wp.Image.new("RGB", (400, 300), (180, 70, 50)).save(p_r)
        res = wp.compose_pair_preview_png(p_l, p_r, p_out, ratio=0.7, width=640, height=310, div_w=12)
        self.assertEqual(res, p_out)
        self.assertTrue(os.path.isfile(p_out))
        if os.name == "posix":
            self.assertEqual(os.stat(p_out).st_mode & 0o777, 0o600)
        with wp.Image.open(p_out) as im:
            self.assertEqual(im.size, (640, 310))

    def test_a1_prefer_windows_avoids_screen_grim(self):
        """A1: 3. app indításakor a pár takaróképe a két ablak saját pufferéből áll össze, grim nélkül."""
        if wp.Image is None:
            self.skipTest("Pillow nincs telepítve")
        from unittest import mock
        import window_thumbs as wt

        w1 = _win(1, "ext-a", "chromium", "Ablak 1")
        w2 = _win(2, "ext-b", "chromium", "Ablak 2")
        p = wp.upsert_pair(w1, w2, ratio=0.7, path=self.path)

        def fake_cap(key, app_id, ident):
            fp = wt.thumb_path(key)
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            color = (20, 100, 180) if ident == "ext-a" else (180, 100, 20)
            wp.Image.new("RGB", (320, 240), color).save(fp)
            return fp

        with mock.patch("window_pairs.subprocess.run", side_effect=AssertionError("Nem szabad képernyő-grim-et futtatni!")):
            out = wp.capture_pair_thumb(
                p, width=640, height=320, div_w=12,
                prefer_windows=True, capture_win_fn=fake_cap,
            )
        self.assertTrue(out and os.path.isfile(out))

    def test_a2_detach_only_stops_matching_pair(self):
        """A2: másik pár élő osztóját NEM állíthatja le egy eltérő pár detach kérése."""
        sent = []
        # Futó osztó a pair-B-hez tartozik
        res_other = wp.request_splitter_detach(
            wait_s=0.05,
            pair_id="pair-A",
            send_fn=lambda payload: sent.append(payload),
            is_running_fn=lambda: True,
            running_pair_fn=lambda: "pair-B",
        )
        self.assertFalse(res_other)
        self.assertEqual(sent, [])

        # Ha a futó osztó tényleg pair-A-hoz tartozik -> elküldi a pair_id-t is!
        running = {"yes": True}
        def fake_send(payload):
            sent.append(payload)
            running["yes"] = False
        res_same = wp.request_splitter_detach(
            wait_s=0.1,
            pair_id="pair-A",
            send_fn=fake_send,
            is_running_fn=lambda: running["yes"],
            running_pair_fn=lambda: "pair-A",
        )
        self.assertTrue(res_same)
        self.assertEqual(sent, [{"cmd": "detach", "pair_id": "pair-A"}])

    def test_a4_delete_window_thumbs_removes_identifier_immediately(self):
        """A4: bezáráskor az ablak azonosítós előnézete azonnal törlődik, a másik ablaké marad."""
        import window_thumbs as wt
        w1 = _win(1, "ext-chr-1", "chromium", "Ablak 1")
        w2 = _win(2, "ext-chr-2", "chromium", "Ablak 2")
        k1 = wt.thumb_key(app_id=w1["app_id"], identifier=w1["identifier"])
        k2 = wt.thumb_key(app_id=w2["app_id"], identifier=w2["identifier"])
        p1 = wt.thumb_path(k1)
        p2 = wt.thumb_path(k2)
        os.makedirs(os.path.dirname(p1), exist_ok=True)
        with open(p1, "wb") as f:
            f.write(b"111")
        with open(p2, "wb") as f:
            f.write(b"222")
        self.assertEqual(wt.delete_window_thumbs(w1, also_plain=False), 1)
        self.assertFalse(os.path.exists(p1))
        self.assertTrue(os.path.exists(p2))


if __name__ == "__main__":
    unittest.main()
