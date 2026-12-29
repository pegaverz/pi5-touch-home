"""70b kör – ablakmozgás, képkivágás és hibatűrés regressziós tesztjei."""
import math
import os
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401

import fs_transition
import live_home as lh
import switcher_flight as sf
import window_motion as wm


class _FakeBytes:
    def __init__(self, raw):
        self._raw = raw

    def get_size(self):
        return len(self._raw)

    @classmethod
    def new(cls, raw):
        return cls(raw)

    @classmethod
    def new_from_bytes(cls, data, offset, length):
        if offset < 0 or length <= 0 or offset + length > len(data._raw):
            raise OverflowError(f"{length} not in range 0 to 18446744073709551615")
        return cls(data._raw[offset:offset + length])


class _FakeMemTex:
    @staticmethod
    def new(w, h, fmt, part, stride):
        if w <= 0 or h <= 0:
            raise ValueError(f"érvénytelen textúra méret: {w}x{h}")
        return types.SimpleNamespace(
            w=w, h=h, fmt=fmt, part=part, stride=stride,
            get_width=lambda: w, get_height=lambda: h,
        )


def _shot(w=1280, h=720, raw_len=None, stride=None):
    st = w * 4 if stride is None else stride
    total = st * h if raw_len is None else raw_len
    return (_FakeBytes(bytes(max(0, total))), w, h, st, "B8G8R8X8")


class TestCropValidation(unittest.TestCase):
    def _patch_gdk(self):
        fake_glib = types.SimpleNamespace(Bytes=_FakeBytes)
        fake_gdk = types.SimpleNamespace(
            MemoryTexture=_FakeMemTex,
            MemoryFormat=types.SimpleNamespace(B8G8R8X8=1),
        )
        return mock.patch.object(wm, "GLib", fake_glib), mock.patch.object(wm, "Gdk", fake_gdk)

    def test_crop_bounds_rejects_non_finite_zero_negative_and_too_large(self):
        # A naplóban látott 1280x720-as méret + 0 magasságú kivágás (-5116 túlcsordulás előzménye)
        self.assertIsNone(wm.crop_bounds(1280, 720, (980, 0, 1, 0)))
        for bad in (
            (float("nan"), 0, 100, 100),
            (0, float("nan"), 100, 100),
            (0, 0, float("nan"), 100),
            (0, 0, 100, float("inf")),
            (float("-inf"), 0, 100, 100),
            (0, 0, float("-inf"), 100),
            (10, 10, 0, 50),
            (10, 10, 50, 0),
            (10, 10, -20, 50),
            (10, 10, 50, -20),
            (1280, 0, 100, 100),
            (0, 720, 100, 100),
            (1e9, 1e9, 50, 50),
            (-1e9, 0, 50, 50),
            None,
            (1, 2, 3),
            ("x", 0, 10, 10),
        ):
            self.assertIsNone(wm.crop_bounds(1280, 720, bad), f"el kellett volna utasítani: {bad!r}")
        for bw, bh in ((0, 720), (1280, 0), (-10, 720), (float("nan"), 720), (1280, float("inf"))):
            self.assertIsNone(wm.crop_bounds(bw, bh, (0, 0, 100, 100)), f"rossz képméret: {(bw, bh)!r}")

    def test_crop_rejects_short_buffer_and_logs_numbers(self):
        logs = []
        p1, p2 = self._patch_gdk()
        with p1, p2, mock.patch.object(wm.pth_event_log, "log_event", side_effect=lambda *a, **kw: logs.append((a, kw))):
            # Rövidebb puffer, mint amit a (w, h, stride) állít (pl. felbontásváltás közben)
            bad_shot = _shot(1280, 720, raw_len=1280 * 664 * 4)
            self.assertIsNone(wm.crop(bad_shot, (0, 0, 1280, 720)))
            self.assertTrue(logs, "érvénytelen kivágásnál naplósor kell a számokkal")
            self.assertEqual(logs[-1][0][1], "crop_invalid")
            self.assertIn("rect", logs[-1][1])
            self.assertIn("shot", logs[-1][1])

            # NaN téglalap sem dob kivételt, és naplóz
            logs.clear()
            self.assertIsNone(wm.crop(_shot(1280, 720), (0, 0, math.nan, 44)))
            self.assertTrue(logs)
            self.assertEqual(logs[-1][0][1], "crop_invalid")


class TestScenesAndLiveHomeResilience(unittest.TestCase):
    def _make_live(self):
        with mock.patch.dict(os.environ, {"PTH_TEST": "1"}):
            live = lh.LiveHome(mock.Mock())
        jobs = []
        live._keys = mock.Mock(put=jobs.append)
        live.app._current_monitor_size.return_value = (1280, 720)
        live.app.current_ds_theme.return_value = "dark"
        live.app.nav._is_osk_visible.return_value = False
        live.app.nav._current_windows.return_value = []
        live.app.nav._active_pair_for_fg.return_value = (None, None)
        live.app.small_windows = None
        live._home_texture = mock.Mock(return_value=mock.Mock())
        live._refusal = lambda opening=False: None
        for name in ("_ask_grab", "_open_layer", "_take_input", "_arm_timeout", "_report", "_after_shown"):
            setattr(live, name, mock.Mock())
        return live, jobs

    def _patch_env(self):
        fake_glib = types.SimpleNamespace(Bytes=_FakeBytes, timeout_add=mock.Mock(return_value=1),
                                          source_remove=mock.Mock(), idle_add=lambda fn, *a, **_k: fn(*a),
                                          PRIORITY_HIGH=0)
        fake_gdk = types.SimpleNamespace(MemoryTexture=_FakeMemTex, MemoryFormat=types.SimpleNamespace(B8G8R8X8=1))
        return (
            mock.patch.object(wm, "GLib", fake_glib),
            mock.patch.object(wm, "Gdk", fake_gdk),
            mock.patch.object(lh, "GLib", fake_glib),
            mock.patch.object(lh, "Gdk", fake_gdk),
            mock.patch.object(lh, "pth_ds", mock.Mock(dp=lambda v: v, current_ui_scale=lambda: 2 / 3)),
            mock.patch.object(lh.pth_bar_touch, "boot_now", lambda: 1.0),
        )

    def test_enter_fullscreen_from_unmeasured_small_window_falls_back_cleanly(self):
        live, jobs = self._make_live()
        win = {"id": 1, "identifier": "small-1", "app_id": "chromium", "title": "B",
               "maximized": False, "fullscreen": False, "minimized": False, "active": True}
        live.app.nav._current_windows.return_value = [win]
        patches = self._patch_env()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        live.scenes.full(on=True)
        # Nem szabad összeomlania akkor sem, ha a kis ablak helye nem ismert: a placer azonnal lefut
        if live.state == "armed":
            live._shot = _shot(1280, 720)
            live._pictures_ready()
        self.assertEqual(live.state, "idle")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].steps[0][1], "full")

    def test_exit_fullscreen_when_window_place_disappeared_mid_capture(self):
        live, jobs = self._make_live()
        win = {"id": 1, "identifier": "gone-1", "app_id": "org.gnome.Calculator", "title": "Sz",
               "maximized": False, "fullscreen": True, "minimized": False, "active": True}
        live._places["gone-1"] = wm.Place((100, 100, 800, 500), False)
        live.app.nav._current_windows.return_value = [win]
        live._full = True
        patches = self._patch_env()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(wm.pth_pairs, "load_pairs", return_value=[]):
            live.scenes.full(on=False)
            self.assertEqual(live.state, "armed")
            # A képernyőkép érkezése előtt eltűnt az ablak tárolt helye
            live._places.clear()
            live._shot = _shot(1280, 720)
            live._pictures_ready()
        self.assertEqual(live.state, "idle")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].steps[0][1], "unfull")

    def test_unexpected_exception_in_scene_start_logs_and_switches_immediately(self):
        live, jobs = self._make_live()
        logs = []
        patches = self._patch_env()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        placer = wm.Placer([("a", "unfull", (0, 0))], lambda _i: None)
        with mock.patch.object(wm.pth_event_log, "log_event", side_effect=lambda *a, **kw: logs.append((a, kw))):
            live.scenes._begin("full", lambda: (_ for _ in ()).throw(RuntimeError("váratlan hiba")), placer, full=True)
            live._shot = _shot(1280, 720)
            live._pictures_ready()
        self.assertEqual(live.state, "idle")
        self.assertEqual(jobs, [placer])
        self.assertTrue(any(a[1] == "live_error" for a, _kw in logs))

    def test_shot_size_mismatch_skips_motion_instead_of_mixing_sizes(self):
        live, jobs = self._make_live()
        logs = []
        patches = self._patch_env()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        placer = wm.Placer([("a", "unfull", (0, 0))], lambda _i: None)
        with mock.patch.object(lh.pth_event_log, "log_event", side_effect=lambda *a, **kw: logs.append((a, kw))):
            live.scenes._begin("full", mock.Mock(), placer, full=True)
            # 1280x720-at kért, de 1920x1080 vagy 1280x664 érkezett
            live._grabbed(live._gen, (bytes(1280 * 664 * 4), 1280, 664, 1280 * 4, "B8G8R8X8"))
        self.assertEqual(live.state, "idle")
        self.assertEqual(jobs, [placer])
        self.assertTrue(any(kw.get("why") == "size_mismatch" for _a, kw in logs))

    def test_rapid_toggle_mid_motion_and_tick_error_never_leave_overlay_stuck(self):
        live, jobs = self._make_live()
        logs = []
        patches = self._patch_env()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # Teljes képernyő be -> mozgás közben újra megnyomva -> végén fordul
        win = {"id": 1, "identifier": "c1", "app_id": "chromium", "title": "B",
               "maximized": True, "fullscreen": False, "minimized": False, "active": True}
        live.app.nav._current_windows.return_value = [win]
        live.scenes.full(on=True)
        self.assertEqual(live.state, "armed")
        # Mozgás közben új váltás jön
        self.assertTrue(live.scenes.again("full"))
        self.assertEqual(live.scenes._more, 1)
        # Ha a tick közben hiba történik, a réteg eltűnik és a függő lépés lefut
        ran = []
        live._shown_cb = lambda: ran.append("shown")
        live.state = "scene"
        live._scene = mock.Mock(held=False, step=mock.Mock(side_effect=ZeroDivisionError("boom")))
        live._home = None
        with mock.patch.object(lh.pth_event_log, "log_event", side_effect=lambda *a, **kw: logs.append((a, kw))):
            keep = live._on_tick(None, mock.Mock(get_frame_counter=lambda: 0, get_history_start=lambda: 0))
        self.assertFalse(keep)
        self.assertEqual(live.state, "idle")
        self.assertEqual(ran, ["shown"])
        self.assertTrue(any(a[1] == "live_error" for a, _kw in logs))

    def test_halve_and_pair_up_with_unknown_pose_do_not_crash(self):
        live, jobs = self._make_live()
        win_a = {"id": 1, "identifier": "a", "app_id": "chromium", "title": "A",
                 "maximized": False, "fullscreen": False, "minimized": False, "active": True}
        win_b = {"id": 2, "identifier": "b", "app_id": "org.gnome.Calculator", "title": "B",
                 "maximized": False, "fullscreen": False, "minimized": False, "active": False}
        live._places["b"] = wm.Place((100, 100, 500, 400), False)
        patches = self._patch_env()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # _halve ismeretlen kiinduló hellyel -> nem száll el, placer lefut
        live.scenes._halve(win_a, "left", [win_a])
        if live.state == "armed":
            live._shot = _shot(1280, 664)
            live._pictures_ready()
        self.assertEqual(live.state, "idle")
        self.assertEqual(len(jobs), 1)

        # _pair_up úgy, hogy az aktív ablak helye nem ismert, a másiké igen -> nincs AttributeError
        with mock.patch.object(wm.pth_pairs, "upsert_pair", return_value={"id": "p1", "left": win_a, "right": win_b, "ratio": 0.5, "active_side": "left"}), \
                mock.patch.object(wm.pth_splitter, "is_running", return_value=True):
            live.scenes._pair_up(win_a, win_b, win_a, 0.5, ("split",))
            live._shot = _shot(1280, 664)
            live._pictures_ready()
        self.assertIn(live.state, ("scene", "idle"))

    def test_other_motion_modules_guard_zero_sizes(self):
        # switcher_flight: 0 vagy negatív méret nem okozhat ZeroDivisionError-t
        self.assertEqual(sf.cover((0.0, 0.0, 100.0, 100.0), 0.0, 100.0), (0.0, 0.0, 100.0, 100.0))
        self.assertEqual(sf.placed((0.0, 0.0, 50.0, 50.0), (0.0, 0.0), (10.0, 20.0, 80.0, 60.0)), (10.0, 20.0, 80.0, 60.0))
        # fs_transition.set_dock: túl rövid vagy 0 méretű adat nem omlasztja össze
        ft = fs_transition.FullscreenTransition.__new__(fs_transition.FullscreenTransition)
        ft._cache_key = None
        ft._cached_hdr_tex = None
        ft._cached_dock_tex = None
        ft._refresh_metrics = lambda: (1280, 720, 44, 56, "dark", "right buttons")
        logs = []
        with mock.patch.object(fs_transition.pth_event_log, "log_event", side_effect=lambda *a, **kw: logs.append((a, kw))):
            ft.set_dock(0, 56, 0, b"")
            ft.set_dock(1280, 56, 1280 * 3, b"\x00" * 10)
        self.assertIsNone(ft._cached_dock_tex)
        self.assertEqual(len(logs), 2)


if __name__ == "__main__":
    unittest.main()
