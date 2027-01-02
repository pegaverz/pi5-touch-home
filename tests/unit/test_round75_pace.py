"""75/1: a teljesképernyő-figyelő érintés után sűrűn, nyugalomban ritkán kérdez, és egy körben kevés folyamatot indít."""
import os
import select
import shutil
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import _helpers  # noqa: F401  # a src mappa útvonala
import fullscreen_watch as fw
import waydroid_input as wi

APP = "com.example.video"
BARS = ("        InsetsSource type=ITYPE_STATUS_BAR frame=[0,0][1280,44] visible={0} insetsRoundedCornerFrame=false\n"
        "        InsetsSource type=ITYPE_NAVIGATION_BAR frame=[0,664][1280,720] visible={0} insetsRoundedCornerFrame=false\n")
# A második sávpár egy ablak saját másolata: nem számít
DISPLAYS = ("  Display: mDisplayId=0 (organized)\n    init=1280x720 165dpi cur=1280x720 app=1280x720\n"
            "  mCurrentFocus=Window{{28eb88e u0 {app}/{app}.Main}}\n" + BARS.replace("{0}", "{bars}")
            + "    mTopFullscreenOpaqueWindowState=Window{{28eb88e u0 {app}/{app}.Main}}\n    mTopIsFullscreen={top}\n"
            + BARS.replace("{0}", "false"))
WINDOW = ("  Window #3 Window{28eb88e u0 com.example.video/com.example.video.Main}:\n    mAttrs={(0,0)(fillxfill)\n"
          "      fl=LAYOUT_IN_SCREEN HARDWARE_ACCELERATED\n      pfl=FULLSCREEN\n      vsysui=%s\n")
FULL, SMALL = WINDOW % "HIDE_NAVIGATION FULLSCREEN LAYOUT_STABLE", WINDOW % "LAYOUT_STABLE LAYOUT_FULLSCREEN"


def displays(top, bars, app=APP):
    return DISPLAYS.format(app=app, top=top, bars=bars).encode()


class PaceTest(unittest.TestCase):
    def test_dense_then_calm_then_touch(self):
        p, w = wi.Pace(), "w"
        p.poke(100.0)                                   # a figyelő most kapcsolódott
        self.assertFalse(p.hint(w, b"idle\n", 101.0))
        self.assertEqual(p.delay([w], 101.0), wi.FS_POLL_S, "az esemény utáni pár másodperc sűrű")
        self.assertEqual(p.delay([w], 100.0 + wi.FS_ACTIVE_S), wi.FS_CALM_POLL_S)
        self.assertTrue(p.hint(w, b"active\n", 200.0), "érintésre azonnal kérdez")
        self.assertEqual(p.delay([w], 200.0), wi.FS_POLL_S)
        self.assertEqual(p.delay([w], 260.0), wi.FS_POLL_S, "amíg használják, sűrű marad")
        p.hint(w, b"idle\n", 300.0)
        self.assertEqual(p.delay([w], 300.0), wi.FS_CALM_POLL_S)

    def test_no_touch_signal_stays_dense(self):
        p = wi.Pace()
        self.assertEqual(p.delay(["w"], 1000.0), wi.FS_POLL_S)
        p.hint("w", b"idle\n", 1.0)
        self.assertEqual(p.delay(["w", "jel nélküli"], 1000.0), wi.FS_POLL_S)
        p.forget("w")
        self.assertEqual(p.delay(["w"], 1000.0), wi.FS_POLL_S)

    def test_window_change_is_dense_for_a_while(self):
        p = wi.Pace()
        p.hint("w", b"idle\n", 1.0)
        self.assertTrue(p.hint("w", b"poke\n", 50.0))
        self.assertEqual(p.delay(["w"], 50.0 + wi.FS_ACTIVE_S - 0.1), wi.FS_POLL_S)
        self.assertEqual(p.delay(["w"], 50.0 + wi.FS_ACTIVE_S), wi.FS_CALM_POLL_S)

    def test_calm_still_meets_two_seconds(self):
        self.assertLessEqual(wi.FS_CALM_POLL_S + 0.3, 2.0)


class QueryTest(unittest.TestCase):
    def ask(self, answers, q=None):
        """answers: parancsrészlet → kimenet. Visszaad: (állapot, lefutott parancsok)."""
        seen = []

        def run(cmd):
            seen.append(cmd)
            return next((v for k, v in answers.items() if k in cmd), b"")
        text = (q or wi.FsQuery())(run)
        return (None if text is None else wi.parse_fullscreen_info(text)), seen

    def test_one_command_when_bars_are_shown(self):
        info, seen = self.ask({"displays": displays("false", "true")})
        self.assertEqual((info["fs"], info["pkg"], info["size"]), (False, APP, (1280, 720)))
        self.assertEqual(len(seen), 1)
        self.assertFalse([c for c in seen if "|" in c], "a szűrés nem az Androidban fut")

    def test_window_details_decide_when_unsure(self):
        for top, bars, win, want in (("true", "false", FULL, True), ("true", "true", SMALL, False),
                                     ("false", "false", FULL, True)):
            info, seen = self.ask({"displays": displays(top, bars), "window 28eb88e": win.encode()})
            self.assertIs(info["fs"], want, (top, bars))
            self.assertEqual(len(seen), 2)

    def test_falls_back_to_the_full_list(self):
        q = wi.FsQuery()
        ans = {"displays": displays("true", "false"), "window windows": FULL.encode()}
        info, seen = self.ask(ans, q)
        self.assertEqual((info["fs"], len(seen)), (True, 3))
        info, seen = self.ask(ans, q)
        self.assertEqual((info["fs"], len(seen)), (True, 2), "legközelebb rögtön a teljes listát kéri")

    def test_keyboard_or_dialog_needs_no_details(self):
        info, seen = self.ask({"displays": displays("true", "false", app="com.example.inputmethod")})
        self.assertEqual((info["fs"], len(seen)), (None, 1))

    def test_broken_shell(self):
        self.assertIsNone(wi.FsQuery()(lambda _cmd: None))

    def test_state_from_the_cgroup(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(wi, "container_state", lambda: "lxc"):
            self.assertEqual(wi.quick_state(d), "lxc")
            for events, freeze, want in (("populated 1\nfrozen 0\n", "0", "RUNNING"), ("populated 1\nfrozen 1\n", "1", "FROZEN"),
                                         ("populated 1\nfrozen 0\n", "1", "FROZEN"), ("populated 0\nfrozen 0\n", "0", "lxc")):
                for name, text in (("cgroup.events", events), ("cgroup.freeze", freeze)):
                    with open(os.path.join(d, name), "w", encoding="ascii") as f:
                        f.write(text)
                self.assertEqual(wi.quick_state(d), want)


class ActivityTest(unittest.TestCase):
    """A kompozitor jelzése → a figyelőnek küldött szó."""

    def make(self, connect):
        said = []
        w = types.SimpleNamespace(sock=None, asked=[], alive=True, connect=lambda: connect(w))
        w.watch = lambda name, ms: w.asked.append((name, ms))
        w.unwatch = lambda name: w.asked.append((name, None))
        w.pump = lambda: w.alive
        w.close = lambda: setattr(w, "sock", None)
        return fw.Activity(said.append, watch=w), w, said

    def test_idle_and_touch(self):
        a, w, said = self.make(lambda w: setattr(w, "sock", socket.socket()) or True)
        a.start()
        self.addCleanup(w.sock.close)
        self.assertEqual(w.asked, [("fs", fw.CALM_AFTER_S * 1000)])
        a._on_idle("fs", True)
        a._on_idle("fs", False)
        self.assertEqual(said, ["idle", "active"])
        w.alive = False
        a.pump()
        self.assertEqual((said[-1], a.fileno()), ("active", -1), "megszakadt jelzés: sűrű")

    def test_missing_signal_says_nothing(self):
        def broken(_w):
            raise OSError("nincs")
        for connect in (lambda _w: False, broken):
            with mock.patch.object(fw, "log"):
                a, w, said = self.make(connect)
                a.start()
            self.assertEqual((said, w.asked, a.fileno()), ([], [], -1))

    def test_loop_starts_it_and_reports_window_change(self):
        from test_round16c_fixed_display import _FakeCli, _FakeStream
        win = {"id": 1, "app_id": f"waydroid.{APP}", "minimized": False, "fullscreen": False, "active": True}
        cli, stream, stop, said, tick = _FakeCli([win]), _FakeStream([]), [], [], [0]
        stream.tell = said.append
        act = types.SimpleNamespace(start=lambda: said.append("start"), stop=lambda: None, fileno=lambda: 12,
                                    pump=lambda: said.append("pump"))

        def select_fn(fds, _w, _x, _t):
            tick[0] += 1
            self.assertIn(12, fds)
            if tick[0] == 1:
                return [12], [], []
            if tick[0] == 2:
                cli.steps[:] = [dict(win, id=2, app_id="waydroid.com.example.other")]
                return [10], [], []
            stop.append(1)
            return [], [], []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(fw, "log"):
            fw.run(cli=cli, stream=stream, stop_flag=stop, st_path=os.path.join(d, "f.json"), select_fn=select_fn,
                   clock_fn=lambda: tick[0], blocked_fn=lambda *_: False, activity=act)
        self.assertEqual(said[:2], ["start", "pump"])


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("sh"), "Linux kell")
class DaemonTest(unittest.TestCase):
    """A valódi démon és kliens hamis Android-héjjal."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pth-unit-r75-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.say("false", "true")
        with open(os.path.join(self.d, "dumpsys"), "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\ncase "$*" in\n"window displays") echo x >> {self.d}/n; cat {self.d}/out ;;\n'
                    f'"window 28eb88e") cat {self.d}/win ;;\nesac\n')
        os.chmod(f.name, 0o755)
        with open(os.path.join(self.d, "win"), "w", encoding="utf-8") as f:
            f.write(FULL)

    def say(self, top, bars):
        p = os.path.join(self.d, "out")
        with open(p + ".t", "wb") as f:
            f.write(displays(top, bars))
        os.replace(p + ".t", p)

    def count(self):
        with open(os.path.join(self.d, "n"), encoding="utf-8") as f:
            return len(f.read().split())

    def line(self, fd):
        self.assertTrue(select.select([fd], [], [], 5.0)[0], "nem jött sor")
        return os.read(fd, 256)

    def test_calm_touch_and_lost_signal(self):
        sock = os.path.join(self.d, "s")
        shell = ["env", f"PATH={self.d}{os.pathsep}{os.environ['PATH']}", "sh"]
        for name, val in (("FS_ACTIVE_S", 0.3), ("FS_POLL_S", 0.05), ("FS_CALM_POLL_S", 30.0), ("CODEC_POLL_S", 999.0)):
            m = mock.patch.object(wi, name, val)
            m.start()
            self.addCleanup(m.stop)
        state = ["RUNNING"]
        d = threading.Thread(target=wi.run_daemon, daemon=True, kwargs={
            "attach_argv": shell, "state_fn": lambda: state[0], "sock_path": sock, "lock_path": sock + ".lock", "idle_exit_s": 60.0})
        d.start()
        deadline = time.monotonic() + 5
        while not os.path.exists(sock) and time.monotonic() < deadline:
            time.sleep(0.02)
        hint_r, hint_w = os.pipe()
        out_r, out_w = os.pipe()
        out = os.fdopen(out_w, "wb", buffering=0)
        c = threading.Thread(target=wi.watch_fullscreen, daemon=True, kwargs={
            "sock_path": sock, "state_fn": lambda: "RUNNING", "out": out, "hints": hint_r})
        c.start()
        self.assertIn(b"fs=0", self.line(out_r))
        os.write(hint_w, b"idle\n")
        time.sleep(1.0)
        calm = self.count()
        time.sleep(0.6)
        self.assertEqual(self.count(), calm, "nyugalomban nem kérdez")
        self.say("true", "false")
        t0 = time.monotonic()
        os.write(hint_w, b"active\n")
        self.assertIn(b"fs=1", self.line(out_r))
        self.assertLess(time.monotonic() - t0, 1.0, "érintésre azonnal")
        os.write(hint_w, b"idle\n")
        time.sleep(1.0)
        os.close(hint_w)                    # elveszett az érintés jele
        calm = self.count()
        time.sleep(1.0)
        self.assertGreater(self.count(), calm + 3, "jel nélkül sűrű")
        state[0] = "STOPPED"
        d.join(5)
        c.join(5)
        self.assertFalse(d.is_alive() or c.is_alive(), "leállt Androidnál mindkettő kilép")
        out.close()
        for fd in (hint_r, out_r):
            os.close(fd)


if __name__ == "__main__":
    unittest.main()
