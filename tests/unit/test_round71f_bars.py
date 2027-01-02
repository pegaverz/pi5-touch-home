"""71f: az Android saját sávjai teljes képernyőn eltűnnek, és minden más esetben visszajönnek."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import _helpers
import android_bars as ab
import fs_transition
import fullscreen_watch as fw
import nav
import waydroid_input as wi

BARS = ("        InsetsSource type=ITYPE_STATUS_BAR frame=[0,0][1280,44] visible=%s insetsRoundedCornerFrame=false\n"
        "        InsetsSource type=ITYPE_NAVIGATION_BAR frame=[0,664][1280,720] visible=%s insetsRoundedCornerFrame=false\n")

# Hamis Android-héj: a beállítás és a tulajdonság egy-egy fájl, a sávok a beállítást követik
FAKE = {
    "cmd": '''echo "$*" >> "$PTH_FAKE/calls"
case "$1 $2 $4" in
    "settings get policy_control") cat "$PTH_FAKE/pc" 2>/dev/null || echo null ;;
    "settings put policy_control") printf '%s' "$5" > "$PTH_FAKE/pc" ;;
esac''',
    "settings": 'case "$1" in delete) rm -f "$PTH_FAKE/pc" ;; *) exec cmd settings "$@" ;; esac',
    "setprop": 'printf "%s" "$2" > "$PTH_FAKE/prop"',
    "getprop": 'cat "$PTH_FAKE/prop" 2>/dev/null',
    "dumpsys": '''case "$(cat "$PTH_FAKE/pc" 2>/dev/null)" in immersive.full=*) v=false ;; *) v=true ;; esac
echo "  InsetsSource type=ITYPE_STATUS_BAR frame=[0,0][1280,44] visible=$v x"
echo "  InsetsSource type=ITYPE_NAVIGATION_BAR frame=[0,664][1280,720] visible=$v x"''',
}


class ParseTest(unittest.TestCase):
    def test_bars_visible(self):
        self.assertIs(wi.parse_bars_visible(BARS % ("true", "true")), True)
        self.assertIs(wi.parse_bars_visible((BARS % ("false", "false")).encode()), False)
        self.assertIsNone(wi.parse_bars_visible(BARS % ("true", "false")), "félúton")
        self.assertIsNone(wi.parse_bars_visible(""))
        # Valódi kimenet `immersive.full=*` mellett: az alsó sáv „látszik”, csak nincs mérete
        self.assertIs(wi.parse_bars_visible(
            "InsetsSource type=ITYPE_STATUS_BAR frame=[0,0][1280,0] visible=false insetsRoundedCornerFrame=false\n"
            "InsetsSource type=ITYPE_NAVIGATION_BAR frame=[0,0][0,0] visible=true insetsRoundedCornerFrame=false\n"), False)

    def test_only_valid_package_or_off(self):
        for bad in ("", "*", "a b", "com.example.a;reboot", "off2"):
            self.assertEqual(wi.set_immersive(bad, state_fn=lambda: "RUNNING"), 64, bad)
        self.assertEqual(wi.set_immersive("off", state_fn=lambda: "FROZEN"), 3, "alvó Androidot nem ébreszt")


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bash"), "Linux kell")
class FakeAndroidTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pth-unit-r71f-")
        self.addCleanup(shutil.rmtree, self.d, True)
        for name, body in FAKE.items():
            p = os.path.join(self.d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n" + body + "\n")
            os.chmod(p, 0o755)
        self.env = {**os.environ, "PATH": self.d + os.pathsep + os.environ["PATH"], "PTH_FAKE": self.d}

    def read(self, name):
        try:
            with open(os.path.join(self.d, name), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_daemon_sets_and_restores(self):
        sock = os.path.join(self.d, "s")
        shell = ["env", f"PATH={self.env['PATH']}", f"PTH_FAKE={self.d}", "sh"]
        t = threading.Thread(target=wi.run_daemon, daemon=True, kwargs={
            "attach_argv": shell, "sock_path": sock, "lock_path": sock + ".lock", "idle_exit_s": 1.0})
        t.start()
        for _ in range(100):
            if os.path.exists(sock):
                break
            time.sleep(0.02)
        ans = wi._ask_daemon("immersive com.example.video", sock_path=sock)
        self.assertRegex(ans, r"^ok \d+$")
        self.assertEqual((self.read("pc"), self.read("prop")), ("immersive.full=*", "com.example.video"))
        writes = self.read("calls").count("settings put")
        self.assertRegex(wi._ask_daemon("immersive com.example.video", sock_path=sock), r"^ok")
        self.assertEqual(self.read("calls").count("settings put"), writes, "ha már úgy áll, nem ír")
        self.assertEqual(wi._ask_daemon("immersive a;b", sock_path=sock), "err")
        self.assertRegex(wi._ask_daemon("immersive off", sock_path=sock), r"^ok")
        self.assertEqual((self.read("pc"), self.read("prop")), ("", ""))
        t.join(5)
        self.assertFalse(t.is_alive())

    def clear(self):
        with open(os.path.join(_helpers.SRC, "pi5-touch-home-root"), encoding="utf-8") as f:
            sh = re.search(r"^ANDROID_POLICY_CLEAR_SH='\n(.*?)'$", f.read(), re.S | re.M).group(1)
        subprocess.run(["sh", "-c", sh], env=self.env, check=True, timeout=10)
        return self.read("pc")

    def test_root_helper_keeps_only_our_live_value(self):
        self.write("pc", "immersive.full=*")
        self.write("prop", "com.example.video")
        self.assertEqual(self.clear(), "immersive.full=*", "élő teljes képernyő: marad")
        self.write("prop", "")
        self.assertEqual(self.clear(), "", "Android-újraindítás után a maradvány törlődik")
        self.write("pc", "immersive.status=*")
        self.write("prop", "com.example.video")
        self.assertEqual(self.clear(), "", "a waydroid saját, minden appra szóló értéke törlődik")


WIN = {"id": 7, "app_id": "waydroid.com.example.video", "title": "", "fullscreen": True, "active": True, "minimized": False}


def state(**kw):
    return {**fw.read_state("/nincs/ilyen"), **kw}


class TwoStatesTest(unittest.TestCase):
    """A gazda teljes képernyője (`manual`) és az appé (`android_fs`) külön állapot."""

    def test_hidden_only_for_the_owners_fullscreen(self):
        self.assertEqual(ab.wanted(WIN, state(manual=True)), "com.example.video")
        self.assertEqual(ab.wanted(WIN, state(manual=True, android_fs=True)), "com.example.video", "a videó alatt is marad")
        self.assertEqual(ab.wanted(WIN, state(auto=True, android_fs=True)), "", "az app saját teljes képernyője nem a miénk")
        self.assertEqual(ab.wanted(WIN, state(manual=True, pkg="com.example.browser")), "com.example.browser")

    def test_every_other_case_gives_the_bars_back(self):
        for what, win in (("bezárva vagy összeomlott", None), ("kis ablak", dict(WIN, fullscreen=False)),
                          ("lerakva", dict(WIN, minimized=True)), ("linuxos app", dict(WIN, app_id="org.example.Files"))):
            self.assertEqual(ab.wanted(win, state(manual=True)), "", what)

    def test_our_hiding_is_not_the_apps_own_fullscreen(self):
        """`immersive.full=*` mellett az mTopIsFullscreen minden appra igaz: a figyelő nem hihet neki."""
        home = ("  mCurrentFocus=Window{1 u0 com.example.video/com.example.video.Main}\n    mTopIsFullscreen=true\n"
                "      fl=LAYOUT_IN_SCREEN LAYOUT_INSET_DECOR\n      vsysui=LAYOUT_STABLE LAYOUT_FULLSCREEN\n")
        self.assertIs(wi.parse_fullscreen_info(home)["fs"], False)

    def test_video_inside_keeps_the_owners_fullscreen(self):
        st = state(manual=True, android_fs=False)
        act, st = fw.decide(st, True, True)
        self.assertEqual((act, st["manual"], st["auto"]), (None, True, False))
        act, st = fw.decide(st, False, True)
        self.assertEqual((act, st["manual"]), (None, True))
        self.assertIsNone(fw.mismatch(st, True))
        self.assertEqual(ab.wanted(WIN, st), "com.example.video")

    def test_reflow_cover_only_when_we_give_the_bars_back(self):
        self.assertTrue(ab.reflows_on_exit(state(manual=True, android_fs=False)))
        self.assertFalse(ab.reflows_on_exit(state(manual=True, android_fs=True)))
        self.assertFalse(ab.reflows_on_exit(state(auto=True, android_fs=False)))

    def test_back_steps_twice(self):
        """Videó vagy nyitott billentyűzet a gazda teljes képernyőjén: az első Vissza az appé, a következő lép ki."""
        seen = []
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        for android_fs, ime, want in ((True, 0, ["waydroid-back"]), (False, 428, ["waydroid-back"]), (False, 0, ["fs_exit"])):
            seen.clear()
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(nav, "close_own_osk", return_value=False), \
                    mock.patch.object(nav.pth_waybar_nav, "read_launcher_state", return_value={}), \
                    mock.patch.object(nav, "_bar_tapped", return_value=True), \
                    mock.patch.object(nav, "active_toplevel_ex", return_value=("ok", WIN["app_id"], "")), \
                    mock.patch.object(nav, "active_fullscreen_window", return_value=WIN), \
                    mock.patch.object(nav.pth_fs, "read_state", return_value=state(manual=True, android_fs=android_fs, ime_top=ime)), \
                    mock.patch.object(nav, "_run_cmd", side_effect=lambda c, **k: seen.append(c[-1]) or 0), \
                    mock.patch.object(nav, "exit_fullscreen", side_effect=lambda *a, **k: seen.append("fs_exit") or 0):
                nav.go_back()
            self.assertEqual(seen, want)


class KeeperTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.ans = [], "ok"
        self.k = ab.Keeper(apply_fn=lambda pkg: self.calls.append(pkg) or self.ans)

    def feed(self, want, now):
        self.k.feed(want, now)
        if self.k._busy is not None:
            self.k._busy.join(5)

    def run_for(self, want, t0, t1):
        t = t0
        while t < t1:
            self.feed(want, t)
            t += 0.1

    def test_settled_want_is_sent_once(self):
        self.run_for("a.b", 0, 3)
        self.assertEqual(self.calls, ["a.b"])
        self.assertIsNone(self.k.due, "nincs több dolga: nem ébreszt")

    def test_fast_toggling_is_left_to_the_ui(self):
        for i in range(40):
            self.feed("a.b" if i % 2 else "", i * 0.2)
        self.assertEqual(self.calls, [])
        self.run_for("", 8.0, 10.0)
        self.assertEqual(self.calls, [""], "a végén a helyes állapot megy ki")

    def test_restores_after_crash_switch_and_wakeup(self):
        self.run_for("a.b", 0, 1)
        self.run_for("", 1, 2)                 # összeomlott vagy lerakták
        self.run_for("c.d", 2, 3)              # másik app teljes képernyőn
        self.assertEqual(self.calls, ["a.b", "", "c.d"])
        self.k.forget()                        # Android-újraindítás vagy alvás után újra elküldi
        self.run_for("c.d", 3, 4)
        self.assertEqual(self.calls[-2:], ["c.d", "c.d"])

    def test_error_is_retried_but_sleeping_android_is_not(self):
        self.ans = "err"
        self.run_for("a.b", 0, 3.5)
        self.assertEqual(len(self.calls), 2)
        self.ans = "frozen"
        self.run_for("a.b", 3.5, 12)
        self.assertEqual(len(self.calls), 3)


def picture(w, h, top, seed=3, blank=0):
    """Próbakép: a tartalom `top`-nál kezdődik, minden sora más; az első `blank` utáni rész üres."""
    rows = []
    for y in range(h):
        k = y - top
        rows.append(b"".join(bytes(((k * 37 + x * seed) % 256, (k * 91 + x) % 256, (k * 13) % 256)) if k >= 0 and not (blank and k > blank)
                             else b"\0\0\0" for x in range(w)))
    return rows


def as_frame(rows, w):
    """Ugyanez az ablak képének formájában (BGRX)."""
    raw = b"".join(bytes((r[x * 3 + 2], r[x * 3 + 1], r[x * 3], 0)) for r in rows for x in range(w))
    return raw, w, len(rows), w * 4, (2, 1, 0)


class RedrawTest(unittest.TestCase):
    """Az áttűnés az app valódi képére vár, nem az Android jelzésére."""
    W, H, BAR = 64, 180, 11

    def setUp(self):
        self.full = as_frame(picture(self.W, self.H, 0), self.W)       # teljes képernyőn rögzítve
        self.t = 0.0

    def wait(self, frames):
        """Kilépés: a tartalomnak a fejléc alá kell kerülnie. `frames`: [(ettől az időtől, kép)]."""
        def grab():
            self.t += 0.035
            return [f for at, f in frames if at <= self.t][-1]

        def sleep(s):
            self.t += s
        return ab.wait_redraw(grab, self.full, 0, self.BAR, 0, clock=lambda: self.t, sleep=sleep)

    def frame(self, top, **kw):
        return as_frame(picture(self.W, self.H, top, **kw), self.W)

    def test_waits_until_the_app_left_the_header(self):
        """A Play Áruház a sávok után még 300 ms-ig a fejléc alatt rajzolt."""
        why, ms = self.wait([(0, self.frame(0)), (0.3, self.frame(self.BAR))])
        self.assertEqual(why, "done")
        self.assertTrue(540 <= ms <= 680, ms)

    def test_half_drawn_app_is_not_ready(self):
        """A YouTube egy pillanatra csak a felső részét rajzolta ki."""
        why, ms = self.wait([(0, self.frame(0)), (0.1, self.frame(self.BAR, blank=60)), (0.25, self.frame(self.BAR))])
        self.assertEqual(why, "done")
        self.assertGreaterEqual(ms, 250)

    def test_app_that_empties_itself_after_the_jump(self):
        """A YouTube a helyére ugrás után 200 ms-ra még kiüríti a listáját: a rögzített kép addig marad."""
        good, empty = self.frame(self.BAR), self.frame(self.BAR, blank=60)
        why, ms = self.wait([(0, self.frame(0)), (0.05, good), (0.15, empty), (0.4, good)])
        self.assertEqual(why, "done")
        self.assertGreaterEqual(ms, 640)

    def test_playing_video_does_not_hold_it_for_long(self):
        why, ms = self.wait([(0, self.frame(0)), (0.1, self.frame(self.BAR, blank=70))])
        self.assertEqual(why, "part")
        self.assertLess(ms, 600)

    def test_app_that_does_not_move(self):
        why, ms = self.wait([(0, self.frame(0))])
        self.assertEqual(why, "same")
        self.assertLess(ms, 600)

    def test_never_waits_forever(self):
        self.assertEqual(self.wait([(0, self.frame(0, seed=77, blank=1))])[0], "max")
        self.assertEqual(self.wait([(0, None)])[0], "blind")

    def test_plain_picture(self):
        self.full = as_frame([bytes(self.W * 3)] * self.H, self.W)
        self.assertEqual(self.wait([(0, as_frame([bytes(self.W * 3)] * self.H, self.W))])[0], "still")

    def test_edge_is_never_striped(self):
        def pic(last):
            rows = [bytes((20, 20, 20)) * 80] * 47 + [last]
            return as_frame(rows, 80)
        calm = fs_transition.edge_rows(pic(bytes((10, 10, 10)) * 40 + bytes((90, 90, 90)) * 40))[0]
        self.assertEqual((set(calm[:160]), set(calm[160:])), ({10, 0}, {90, 0}), "két hasáb: a saját színükkel folytatódnak")
        one = bytes((20, 20, 20)) * 20 + bytes((250, 200, 200)) * 20 + bytes((20, 20, 20)) * 40
        self.assertEqual(set(fs_transition.edge_rows(pic(one))[0]), {20, 0}, "egy kártya alja nem nyúlik tömbbé")
        cards = b"".join(bytes((250, 250, 250)) if x % 12 < 8 else bytes((20, 20, 20)) for x in range(80))
        self.assertEqual(set(fs_transition.edge_rows(pic(cards))[0]), {20, 0}, "nem a kártyák fehérje, hanem a háttér")


class Clock:
    """A GLib időzítői és a képkocka-óra kézzel léptetve."""
    def __init__(self):
        self.us, self.timers, self.n, self.tick = 1_000_000, {}, 0, None

    def get_monotonic_time(self):
        return self.us

    def timeout_add(self, ms, fn, *a):
        self.n += 1
        self.timers[self.n] = (self.us + ms * 1000, fn, a)
        return self.n

    def source_remove(self, tid):
        self.timers.pop(tid, None)

    def idle_add(self, fn, *a):
        fn(*a)

    def frame(self):
        self.us += 16_000
        for tid, (at, fn, a) in list(self.timers.items()):
            if at <= self.us and tid in self.timers:
                del self.timers[tid]
                fn(*a)
        if self.tick is not None and not self.tick(None, None):
            self.tick = None


class TransitionTest(unittest.TestCase):
    """Az app átrendeződése soha nem látszik: a rögzített kép addig takar, amíg az Android nem kész."""

    def setUp(self):
        self.clk, self.log, self.late, self.asked, self.strips = Clock(), [], False, [], []
        self.app = mock.Mock()
        self.app.current_ds_theme.return_value = "dark"
        self.app.settings_dict.return_value = {"display": {"animations": True}}
        pic = (bytes(10 * 720 * 4), 10, 720, 40, (2, 1, 0))
        for p in (mock.patch.dict(os.environ, {"PTH_TEST": "1"}), mock.patch.object(fs_transition, "GLib", self.clk),
                  mock.patch.object(fs_transition, "capture_region", side_effect=lambda *g: self.strips.append(g)),
                  mock.patch.object(fs_transition, "capture_app", side_effect=lambda a: self.log.append(f"kép {a}") or pic),
                  mock.patch.object(fs_transition, "region_texture", side_effect=lambda p: p),
                  mock.patch.object(fs_transition, "app_texture", side_effect=lambda p: p),
                  mock.patch.object(fs_transition, "run_window_op", side_effect=self._op)):
            p.start()
            self.addCleanup(p.stop)
        self.ft = ft = fs_transition.FullscreenTransition(self.app)
        ft._layer_mode, ft.win, ft.canvas = True, mock.Mock(), mock.Mock()
        ft.canvas.add_tick_callback.side_effect = lambda fn: setattr(self.clk, "tick", fn) or 1
        ft.canvas.remove_tick_callback.side_effect = lambda _i: setattr(self.clk, "tick", None)
        mock.patch.object(ft, "_refresh_metrics", side_effect=lambda: "key").start()
        self.addCleanup(mock.patch.stopall)
        ft._mon_w, ft._mon_h, ft._bar_h, ft._dock_h = 10, 720, 44, 56

    def _op(self, op, done=None):
        op()
        if done is not None:
            if self.late:
                self.pending = done
            else:
                done()

    def begin(self, mode, **kw):
        self.ft.begin(mode, app_key="a", on_commit=lambda: self.log.append("fejléc"),
                      window_op=lambda: self.log.append("ablak"), reflow=lambda *a: self.log.append("sávok") or self.asked.append(a),
                      on_idle=lambda: self.log.append("vége"), **kw)

    def play(self, n=200):
        """[(állapot, a rögzített kép teteje, átlátszatlansága)] képkockánként, amíg tart."""
        out = []
        while self.ft.state != "idle" and len(out) < n:
            self.clk.frame()
            st = self.ft._current_bar_state(10, 720)
            if st:
                out.append((self.ft.state, round(st["hdr_y"] + st["bar_h"], 1), round(st["mid_alpha"], 2)))
        return out

    def test_enter(self):
        self.begin("fs_enter")
        self.assertEqual(self.ft._mid_tex[2], 620, "belépéskor a két sáv közti rész a kép")
        self.assertEqual(sorted(self.strips), [(0, 0, 10, 44), (0, 664, 10, 56)])
        fr = self.play()
        self.assertEqual(self.asked[0][1:], (44, 0, 44), "a tartalom 44-ről 0-ra megy")
        self.assertEqual(self.log, ["kép a", "fejléc", "ablak", "sávok", "vége"])
        self.assertEqual((fr[0][1], fr[-1][1]), (44, 0), "a tartalom teteje a fejléc aljával együtt megy fel")
        self.assertTrue(all(a == 1.0 for s, _t, a in fr if s != "fading"))
        self.assertLess(len(fr) * 16, 700)

    def test_exit_shows_the_app_only_below_the_header(self):
        self.begin("fs_exit")
        self.assertEqual(self.ft._mid_tex[2], 720, "kilépéskor az app az egész képernyő")
        self.assertEqual(self.strips, [], "a sávok képe már megvan")
        fr = self.play()
        self.assertEqual(self.asked[0][1:], (0, 44, 0))
        self.assertEqual(self.log, ["kép a", "sávok", "ablak", "fejléc", "vége"])
        self.assertEqual(fr[-1][1], 44)
        self.assertLess(fr[0][1], 15, "rögtön indul, a helyéről")
        self.assertTrue(all(a == 1.0 for s, _t, a in fr if s != "fading"))

    def test_slow_android_stays_covered(self):
        for mode in ("fs_enter", "fs_exit"):
            self.log, self.late = [], True
            if mode == "fs_enter":
                self.late = False
                self.ft._start_reflow = lambda gen: None      # az Android még nem válaszolt
            self.begin(mode, timeout_s=9)
            if mode == "fs_exit":
                self.ft._start_reflow = lambda gen: None
            fr = self.play(80)
            self.assertEqual(fr[-1][0], "waiting", mode)
            self.assertEqual(fr[-1][2], 1.0, mode)
            self.ft._reset()
            del self.ft._start_reflow

    def test_safety_timeout_always_ends(self):
        self.ft._start_reflow = lambda gen: None
        self.begin("fs_exit", timeout_s=1.0)
        self.play()
        self.assertEqual(self.ft.state, "idle")
        self.assertEqual(self.log, ["kép a", "sávok", "ablak", "fejléc", "vége"], "a függő lépések is lefutnak")

    def test_cancel_runs_what_is_pending(self):
        self.begin("fs_exit")
        self.ft.cancel()
        self.assertEqual(self.log, ["kép a", "sávok", "ablak"])
        self.log = []
        self.begin("fs_enter")
        self.ft.cancel(drop_enter=True)
        self.assertEqual(self.log, ["kép a"], "másik app veszi át a helyét: a belépés elmarad")

    def test_turning_back_midway_does_not_photograph_itself(self):
        self.begin("fs_enter")
        for _ in range(12):
            self.clk.frame()
        self.assertEqual(self.ft.state, "moving")
        self.begin("fs_exit")
        self.assertEqual([x for x in self.log if x.startswith("kép")], ["kép a"])
        self.play()
        self.assertEqual(self.log[-4:], ["sávok", "ablak", "fejléc", "vége"])

    def test_without_animation_the_app_never_sits_under_the_header(self):
        self.app.settings_dict.return_value = {"display": {"animations": False}}
        self.ft.animations = False
        self.begin("fs_enter")
        self.assertEqual(self.log, ["fejléc", "ablak", "sávok", "vége"])
        self.log = []
        self.begin("fs_exit")
        self.assertEqual(self.log, ["sávok", "ablak", "fejléc", "vége"])

    def test_video_fullscreen_keeps_the_old_way(self):
        """Az app saját teljes képernyőjénél nincs mit takarni: az élő videó végig látszik."""
        self.ft.begin("fs_enter", app_key="a", window_op=lambda: self.log.append("ablak"))
        self.assertIsNone(self.ft._mid_tex)
        self.assertNotIn("waiting", [s for s, _t, _a in self.play()])


if __name__ == "__main__":
    unittest.main()
