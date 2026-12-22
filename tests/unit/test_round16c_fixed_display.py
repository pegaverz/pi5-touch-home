#!/usr/bin/env python3
"""16c egységtesztek: fix kijelzőméret, A1 függő belépés, A3 takarás biztosíték,
Vissza lassú appnál, felbontásváltás, régi beállítás átvezetés, egyszeri önjavítás."""
import configparser
import os
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android
import display
import fs_transition
import fullscreen_watch
import nav
import window_thumbs


class _FakeSock:
    def fileno(self):
        return 10


class _FakeCli:
    def __init__(self, steps):
        self.steps = list(steps)
        self.sock = _FakeSock()
        self.finished = False
        self.current = dict(self.steps[0]) if self.steps else None

    def snapshot(self):
        return [dict(self.current)] if self.current else []

    def pump_nonblocking(self):
        if self.steps:
            nxt = self.steps.pop(0)
            self.current = dict(nxt) if nxt else None
        return True

    def set_fullscreen(self, _wid, on=True):
        if self.current:
            self.current["fullscreen"] = bool(on)
        return True

    def close_conn(self):
        pass


class _FakeStream:
    def __init__(self, batches):
        self.batches = list(batches)
        self._alive = False

    def start(self):
        self._alive = True
        return True

    def alive(self):
        return self._alive

    def fileno(self):
        return 11

    def read_lines(self):
        if not self.batches:
            return []
        return self.batches.pop(0)

    def stop(self):
        self._alive = False


class TestA1PendingEnterFullLoop(unittest.TestCase):
    """A1: a fullscreen_watch.run() teljes ciklusának vizsgálata."""

    def _run_scenario(self, batches, blocked_seq, cli_wins_per_tick=None, manual_suppress_at=None):
        with tempfile.TemporaryDirectory() as d:
            st_p = os.path.join(d, "fullscreen.json")
            yt = {"id": 1, "app_id": "waydroid.com.google.android.youtube", "minimized": False, "fullscreen": False, "active": True}
            cli = _FakeCli([yt])
            stream = _FakeStream(batches)
            entered = []
            stop = []
            tick = {"i": 0}
            t_mono = {"t": 100.0}

            def clock_fn():
                return t_mono["t"]

            def blocked_fn(_now, _sz):
                idx = min(tick["i"], len(blocked_seq) - 1)
                return blocked_seq[idx]

            def select_fn(fds, _w, _x, timeout):
                i = tick["i"]
                if i >= len(batches) + 4:
                    stop.append(1)
                    return [], [], []
                ready = []
                if i < len(batches):
                    ready.append(11)
                if cli_wins_per_tick and i in cli_wins_per_tick:
                    cli.steps.insert(0, cli_wins_per_tick[i])
                    ready.append(10)
                if manual_suppress_at is not None and i == manual_suppress_at:
                    cur = fullscreen_watch.read_state(st_p)
                    cur["suppressed"] = True
                    fullscreen_watch.write_state(cur, st_p)
                if timeout is not None:
                    t_mono["t"] += timeout
                else:
                    t_mono["t"] += 0.5
                tick["i"] += 1
                return ready, [], []

            fullscreen_watch.run(
                cli=cli,
                stream=stream,
                st_path=st_p,
                blocked_fn=blocked_fn,
                enter_fn=lambda _c, w: entered.append(w.get("app_id")) or True,
                exit_fn=lambda _c, _w: True,
                stop_flag=stop,
                clock_fn=clock_fn,
                select_fn=select_fn,
                self_action_cooldown_s=0.0,
            )
            return entered

    def test_blocked_fs1_enters_after_lock_expires_without_new_line(self):
        batches = [
            [b"fs=0 sz=1280x720 pkg=com.google.android.youtube\n"],
            [b"fs=1 sz=1280x720 pkg=com.google.android.youtube\n"],
        ]
        # 0: fs=0, 1: fs=1 (zár aktív!), 2: zár még aktív, 3+: zár lejárt, NINCS új sor!
        entered = self._run_scenario(batches, blocked_seq=[False, True, True, False, False, False])
        self.assertEqual(entered, ["waydroid.com.google.android.youtube"])

    def test_blocked_fs1_cancelled_if_app_exits_fullscreen(self):
        batches = [
            [b"fs=0 sz=1280x720 pkg=com.google.android.youtube\n"],
            [b"fs=1 sz=1280x720 pkg=com.google.android.youtube\n"],
            [b"fs=0 sz=1280x720 pkg=com.google.android.youtube\n"],
        ]
        entered = self._run_scenario(batches, blocked_seq=[False, True, True, False, False, False])
        self.assertEqual(entered, [])

    def test_blocked_fs1_cancelled_if_app_switches(self):
        batches = [
            [b"fs=0 sz=1280x720 pkg=com.google.android.youtube\n"],
            [b"fs=1 sz=1280x720 pkg=com.google.android.youtube\n"],
        ]
        other = {"id": 2, "app_id": "waydroid.com.android.vending", "minimized": False, "fullscreen": False, "active": True}
        entered = self._run_scenario(
            batches,
            blocked_seq=[False, True, True, False, False, False],
            cli_wins_per_tick={2: other},
        )
        self.assertEqual(entered, [])

    def test_blocked_fs1_cancelled_if_manual_exit_during_lock(self):
        batches = [
            [b"fs=0 sz=1280x720 pkg=com.google.android.youtube\n"],
            [b"fs=1 sz=1280x720 pkg=com.google.android.youtube\n"],
        ]
        entered = self._run_scenario(
            batches,
            blocked_seq=[False, True, True, False, False, False],
            manual_suppress_at=2,
        )
        self.assertEqual(entered, [])


class TestA3SafetyTimeout(unittest.TestCase):
    """A3: mark_ready() után sem törlődik a biztonsági időkorlát – képkocka nélkül is eltűnik."""

    def test_mark_ready_keeps_timeout_and_hides_without_frames(self):
        fake_launcher = mock.Mock()
        fake_launcher.current_ds_theme.return_value = "dark"
        fake_launcher.settings_dict.return_value = {"display": {"animations": True}}
        ft = fs_transition.FullscreenTransition(launcher=fake_launcher)
        ft._layer_mode = True
        ft.win = mock.Mock()
        ft.canvas = mock.Mock()
        ft.canvas.add_tick_callback = mock.Mock(return_value=77)
        ft.canvas.remove_tick_callback = mock.Mock()
        ft.animations = True
        removed = []
        scheduled = []

        fake_glib = mock.Mock()
        fake_glib.get_monotonic_time.return_value = 1_000_000
        fake_glib.timeout_add.side_effect = lambda ms, cb, *a: (scheduled.append((ms, cb, a)) or len(scheduled))
        fake_glib.source_remove.side_effect = lambda tid: removed.append(tid)

        committed = []
        with mock.patch.object(fs_transition, "GLib", fake_glib), \
             mock.patch.object(fs_transition, "_capture_strip_pixels", return_value=None):
            gen = ft.begin(mode="fs_exit", timeout_s=1.8, on_commit=lambda: committed.append(True))
            timeout_tid = ft._timeout_tid
            self.assertGreater(timeout_tid, 0)
            ft.mark_ready(gen=gen)
            # A3: a biztonsági időkorlátot TILOS törölni a mark_ready()-ben!
            self.assertNotIn(timeout_tid, removed)
            self.assertEqual(ft._timeout_tid, timeout_tid)
            # Egyetlen képkocka sem érkezik; az időkorlát lejár → biztosan elrejt és commitol!
            ft._on_timeout(gen)
            self.assertEqual(ft.state, "idle")
            self.assertTrue(committed)
            ft.win.set_visible.assert_called_with(False)


class TestBackWaitSlowApp(unittest.TestCase):
    """Vissza gomb lassú appnál ne jelölje hamisan kézi kilépésnek."""

    def test_back_waits_over_1s_and_does_not_suppress_when_app_exits(self):
        t = {"now": 0.0}
        suppressed_calls = []

        def fake_mono():
            return t["now"]

        def fake_sleep(dt):
            t["now"] += dt

        def fake_read_state():
            # Az app 1.0 mp múlva lép ki a teljes képernyőből (lassú YouTube)
            return {"auto": True, "android_fs": t["now"] < 1.0, "suppressed": False}

        env = dict(os.environ)
        env.pop("PTH_TEST", None)
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(nav.pth_waybar_nav, "read_launcher_state", return_value={}), \
             mock.patch.object(nav, "active_toplevel_ex", return_value=("ok", "waydroid.com.google.android.youtube", "YT")), \
             mock.patch.object(nav, "active_fullscreen_window", return_value={"id": 1, "app_id": "waydroid.com.google.android.youtube", "fullscreen": True}), \
             mock.patch.object(nav, "_run_cmd", return_value=0), \
             mock.patch.object(nav.pth_fs, "read_state", side_effect=fake_read_state), \
             mock.patch.object(nav, "exit_fullscreen", side_effect=lambda _w, mark_suppressed=True: suppressed_calls.append(mark_suppressed) or 0), \
             mock.patch.object(nav.time, "monotonic", side_effect=fake_mono), \
             mock.patch.object(nav.time, "sleep", side_effect=fake_sleep):
            rc = nav.go_back()
        self.assertEqual(rc, 0)
        # Nem szabad suppressed=True-ra jelölni, mert 1.0s-nél az app valóban kilépett!
        self.assertFalse(any(suppressed_calls))


class TestDisplayResizeAndMigration(unittest.TestCase):
    """Felbontásváltás futó és álló Androidnál + régi beállítás átvezetése."""

    def _resize(self, states, w=1920, h=1080, **kw):
        with tempfile.TemporaryDirectory() as d:
            prop_p = os.path.join(d, "waydroid_base.prop")
            with open(prop_p, "w", encoding="utf-8") as f:
                f.write("persist.waydroid.width=1280\npersist.waydroid.height=720\n")
            cmds, started, toasts = [], [], []
            seq = list(states)

            def run_fn(cmd, timeout=15):
                cmds.append(cmd)
                if "waydroid-state" in cmd:
                    return 0, (seq.pop(0) if len(seq) > 1 else seq[0]), ""
                return 0, "", ""

            res = display.resize_android(
                w, h, prop_path=prop_p, run_fn=run_fn, toast_fn=toasts.append,
                start_fn=lambda: started.append(1), sleep_fn=lambda _s: None, **kw)
            return res, cmds, started, toasts

    def test_resolution_change_running_android_stops_updates_restarts(self):
        res, cmds, started, toasts = self._resize(["RUNNING", "RUNNING", "STOPPED"])
        self.assertEqual(res, "resized")
        prep_idx = next(i for i, c in enumerate(cmds) if "android-display-prep" in c)
        stop_idx = cmds.index(["waydroid", "session", "stop"])
        disp_idx = next(i for i, c in enumerate(cmds) if "android-display" in c)
        self.assertLess(prep_idx, stop_idx)
        self.assertLess(stop_idx, disp_idx)
        self.assertEqual(cmds[disp_idx][-3:-1], ["1920", "1080"])
        self.assertEqual(started, [1])
        self.assertEqual(toasts, ["Az Android újraindul…"])

    def test_resolution_change_stopped_android_does_not_start(self):
        res, cmds, started, _t = self._resize(["STOPPED"])
        self.assertEqual(res, "resized")
        self.assertFalse(any("stop" in c for c in cmds))
        self.assertTrue(any("android-display" in c for c in cmds))
        self.assertEqual(started, [])

    def test_stop_timeout_keeps_old_size_and_does_not_start(self):
        res, cmds, started, toasts = self._resize(["RUNNING"], stop_timeout_s=2.0)
        self.assertEqual(res, "stop_timeout")
        self.assertFalse(any("android-display" in c for c in cmds))
        self.assertEqual([c[-2:] for c in cmds if "android-display-prep" in c],
                         [["1920", "1080"], ["1280", "720"]])
        self.assertEqual(started, [])
        self.assertIn("nem állt le", toasts[-1])

    def test_unchanged_size_never_touches_android(self):
        res, cmds, started, toasts = self._resize(["RUNNING"], w=1280, h=720)
        self.assertEqual((res, cmds, started, toasts), ("unchanged", [], [], []))

    def test_ensure_props_migrates_legacy_mainkeys_and_adds_fixed_dims(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_p = os.path.join(d, "waydroid.cfg")
            prop_p = os.path.join(d, "waydroid_base.prop")
            with open(cfg_p, "w", encoding="utf-8") as f:
                f.write("[properties]\nqemu.hw.mainkeys = 1\nro.sf.lcd_density = 175\n")
            with open(prop_p, "w", encoding="utf-8") as f:
                f.write("qemu.hw.mainkeys=1\nro.sf.lcd_density=175\n")
            changed = android.ensure_waydroid_props(
                cfg_path=cfg_p, base_prop_path=prop_p, density=165, width=1280, height=720,
            )
            self.assertTrue(changed)
            cp = configparser.ConfigParser()
            cp.read(cfg_p, encoding="utf-8")
            self.assertEqual(cp["properties"]["qemu.hw.mainkeys"], "0")
            self.assertEqual(cp["properties"]["persist.waydroid.width"], "1280")
            self.assertEqual(cp["properties"]["persist.waydroid.height"], "720")
            with open(prop_p, encoding="utf-8") as f:
                txt = f.read()
            self.assertIn("qemu.hw.mainkeys=0", txt)
            self.assertIn("persist.waydroid.width=1280", txt)
            self.assertIn("persist.waydroid.height=720", txt)


class TestSingleShotCrashRecovery(unittest.TestCase):
    """Összeomlás után egyszeri újraindítás – nincs percenkénti hurok."""

    def test_recovery_runs_once_and_respects_cooldown(self):
        with tempfile.TemporaryDirectory() as d:
            flag_p = os.path.join(d, "recover-ts")
            stops, starts, notes = [], [], []
            ok1, _ = android.recover_android_session(
                on_notify=notes.append,
                cooldown_s=180.0,
                flag_path=flag_p,
                now=1000.0,
                stop_fn=lambda: stops.append(1),
                start_fn=lambda timeout=90: (starts.append(timeout), (True, "ok"))[1],
            )
            self.assertTrue(ok1)
            self.assertEqual(notes, ["Az Android újraindul…"])
            self.assertEqual(len(stops), 1)
            self.assertEqual(len(starts), 1)
            # 60 mp múlva még tiltva van (nincs percenkénti újraindulási kör)
            ok2, msg2 = android.recover_android_session(
                on_notify=notes.append,
                cooldown_s=180.0,
                flag_path=flag_p,
                now=1060.0,
                stop_fn=lambda: stops.append(1),
                start_fn=lambda timeout=90: (starts.append(timeout), (True, "ok"))[1],
            )
            self.assertFalse(ok2)
            self.assertEqual(msg2, "cooldown")
            self.assertEqual(len(stops), 1)
            # 181 mp múlva újra engedélyezett
            ok3, _ = android.recover_android_session(
                cooldown_s=180.0,
                flag_path=flag_p,
                now=1181.0,
                stop_fn=lambda: stops.append(1),
                start_fn=lambda timeout=90: (starts.append(timeout), (True, "ok"))[1],
            )
            self.assertTrue(ok3)
            self.assertEqual(len(stops), 2)


class TestBarSlideAndPpm(unittest.TestCase):
    def test_bar_slide_offsets_enter_and_exit(self):
        e0 = fs_transition.compute_bar_slide_offsets("fs_enter", 0.0, 720, 44, 56)
        e1 = fs_transition.compute_bar_slide_offsets("fs_enter", 1.0, 720, 44, 56)
        self.assertAlmostEqual(e0["hdr_y"], 0.0)
        self.assertAlmostEqual(e0["dock_y"], 664.0)
        self.assertAlmostEqual(e1["hdr_y"], -44.0)
        self.assertAlmostEqual(e1["dock_y"], 720.0)

        x0 = fs_transition.compute_bar_slide_offsets("fs_exit", 0.0, 720, 44, 56)
        x1 = fs_transition.compute_bar_slide_offsets("fs_exit", 1.0, 720, 44, 56)
        self.assertAlmostEqual(x0["hdr_y"], -44.0)
        self.assertAlmostEqual(x0["dock_y"], 720.0)
        self.assertAlmostEqual(x1["hdr_y"], 0.0)
        self.assertAlmostEqual(x1["dock_y"], 664.0)

    def test_parse_ppm_p6(self):
        raw = b"P6\n# c\n2 1\n255\n" + bytes([10, 20, 30, 40, 50, 60])
        parsed = fs_transition.parse_ppm_p6(raw)
        self.assertEqual(parsed, (2, 1, bytes([10, 20, 30, 40, 50, 60])))
        self.assertIsNone(fs_transition.parse_ppm_p6(b"P5\n2 1\n255\nab"))
        self.assertIsNone(fs_transition.parse_ppm_p6(b"P6\n2 1\n255\nab"))

    def test_crop_android_bars_removes_top_and_bottom(self):
        if window_thumbs.Image is None:
            self.skipTest("Pillow nincs telepítve")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.png")
            im = window_thumbs.Image.new("RGB", (512, 288), (12, 34, 56))
            im.save(p)
            self.assertTrue(window_thumbs._crop_android_bars(p, bar_h=44, dock_h=56, mon_h=720))
            with window_thumbs.Image.open(p) as out:
                # 288 - round(288*44/720)=18 - round(288*56/720)=22 = 248
                self.assertEqual(out.size, (512, 248))


if __name__ == "__main__":
    unittest.main()
