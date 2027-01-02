"""26. kör: Vissza az Android-appokban, a négy szélmozdulat, az üres Appváltó."""
import math
import os
import re
import shlex
import subprocess
import tempfile
import types
import unittest
from unittest import mock

import _helpers
import app_switcher
import fullscreen_edge
import fullscreen_watch
import nav
import navigation
import osk_proxy
import waydroid_input

YT = "com.google.android.youtube"
YT_WIN = {"id": 1, "app_id": "waydroid." + YT, "title": "YouTube", "active": True, "minimized": False, "fullscreen": False}

# A Pi-ről (Waydroid MAINLINE, Android 13) mentett sorok. A „window windows” kimenetben nincs fókusz-sor.
DISPLAYS_YT = """
    init=1280x720 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x720 app=1280x664 rng=720x620-1280x1180
  mCurrentFocus=Window{9829409 u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}
    mFocusedWindow=Window{9829409 u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}
"""
DISPLAYS_HOME = """
    init=1280x720 165dpi mMinSizeOfResizeableTaskDp=220 cur=1280x720 app=1280x664 rng=720x620-1280x1180
  mCurrentFocus=Window{ddfda79 u0 com.android.launcher3/com.android.launcher3.uioverrides.QuickstepLauncher}
    mFocusedWindow=Window{ddfda79 u0 com.android.launcher3/com.android.launcher3.uioverrides.QuickstepLauncher}
"""
WINDOWS_YT = """
  Window #7 Window{9829409 u0 com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity}:
    mDisplayId=0 rootTaskId=318 mClient=android.os.BinderProxy@3615110
    mActivityRecord=ActivityRecord{6bcff86 u0 com.google.android.youtube/.app.honeycomb.Shell$HomeActivity} t318}
"""


@unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")
class AndroidTopTest(unittest.TestCase):
    """A root segéd valódi Android-oldali lekérdezése a mentett kimenetekkel."""

    def _query(self, act, displays, active_prop=""):
        with open(_helpers.ROOT_HELPER, encoding="utf-8") as f:
            src = f.read()
        top = re.search(r"^ANDROID_TOP_SH='\n(.*?)^'$", src, re.S | re.M).group(1)
        body = re.search(r'if \[ "\$act" = "%s" \]; then.*?android_attach_sh "\$ANDROID_TOP_SH"\'\n(.*?)^\'$' % act,
                         src, re.S | re.M).group(1)
        fake = ('dumpsys() { case "$1 $2" in "window displays") printf "%s" "$DISP" ;; "window windows") printf "%s" "$WINS" ;; esac; }\n'
                'getprop() { printf "%s" "$PROP"; }\n')
        r = subprocess.run([_helpers.find_bash(), "-c", fake + top + body], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, DISP=displays, WINS=WINDOWS_YT, PROP=active_prop))
        return r.stdout.strip()

    def test_top(self):
        self.assertEqual(self._query("top", DISPLAYS_YT), YT)
        self.assertEqual(self._query("top", DISPLAYS_HOME), "com.android.launcher3")
        self.assertEqual(self._query("top", ""), "none")
        self.assertEqual(self._query("top", "  mCurrentFocus=null\n"), "none")

    def test_popup_or_missing_focus_uses_the_focused_app(self):
        app = "  mFocusedApp=ActivityRecord{6bcff86 u0 com.google.android.youtube/.app.honeycomb.Shell$HomeActivity} t318}\n"
        for foc in ("null", "Window{1a2b3c u0 PopupWindow:4d5e6f}"):
            self.assertEqual(self._query("top", f"  mCurrentFocus={foc}\n{app}"), YT)

    def test_active(self):
        self.assertEqual(self._query("active", DISPLAYS_YT, "com.other.app"), YT, "a valóban elöl lévő app")
        self.assertEqual(self._query("active", DISPLAYS_HOME, YT), YT)
        self.assertEqual(self._query("active", "", "none"), "")


class AndroidBackTest(unittest.TestCase):
    """A valódi nav.go_back Android-appban: mikor jöhet a Kezdőlap."""

    def _back(self, tops=(YT,), wins=None, open_pkgs=(YT,), wl="ok"):
        """`wins`: az ablaklista a Vissza utáni egymást követő lekérdezésekkor. Visszaad: (parancsok, launcher-hívások)."""
        cmds, acts = [], []
        tops, wins = list(tops), list(wins or [[YT_WIN]])

        def seq(lst):
            return lst.pop(0) if len(lst) > 1 else lst[0]
        with mock.patch.dict(os.environ), \
                mock.patch.object(nav.time, "sleep"), \
                mock.patch.object(nav, "close_own_osk", return_value=False), \
                mock.patch.object(nav, "active_fullscreen_window", return_value=None), \
                mock.patch.object(nav, "active_toplevel_ex", side_effect=[("ok", YT_WIN["app_id"], "")] + [(wl, None, "")] * 40), \
                mock.patch.object(nav, "_run_cmd", side_effect=lambda c, timeout=0: cmds.append(c[-1]) or 0), \
                mock.patch.object(nav, "_log_ev"), \
                mock.patch.object(nav.pth_toplevels, "list_windows", side_effect=lambda: seq(wins)), \
                mock.patch.object(nav.pth_android, "get_runtime_state", return_value={"package": YT}), \
                mock.patch.object(nav.pth_android, "get_open_packages", return_value=list(open_pkgs)), \
                mock.patch.object(nav.pth_android, "top_android_package", side_effect=lambda: seq(tops)), \
                mock.patch.object(nav.pth_waybar_nav, "read_launcher_state", return_value={}), \
                mock.patch.object(nav.pth_waybar_nav, "_activate_launcher_action",
                                  side_effect=lambda a, str_param=None: acts.append((a, str_param)) or 0):
            os.environ.pop("PTH_TEST", None)
            self.assertEqual(nav.go_back(), 0)
        self.assertEqual(cmds, ["waydroid-back"], "a Vissza mindig az Androidé, pontosan egyszer")
        return acts

    HOME = [("nav-return-origin", "android:" + YT)]

    def test_app_that_stays_is_left_alone(self):
        self.assertEqual(self._back([YT]), [])

    def test_unknown_state_is_not_an_exit(self):
        for top in ("none", None, "", "android", "com.android.systemui", "com.google.android.permissioncontroller"):
            self.assertEqual(self._back([top]), [], top)

    def test_exit(self):
        self.assertEqual(self._back([YT, "com.android.launcher3"]), self.HOME, "az Android kezdőképernyője")
        self.assertEqual(self._back([YT], [[YT_WIN], []]), self.HOME, "az Android bezárta az ablakot")
        self.assertEqual(self._back([YT], [[dict(YT_WIN, minimized=True)]]), self.HOME)

    def test_other_open_app_came_up(self):
        self.assertEqual(self._back(["com.android.settings"], open_pkgs=(YT, "com.android.settings")), self.HOME)
        self.assertEqual(self._back(["com.android.settings"]), [], "az app nyitotta meg, az Androidé a döntés")

    def test_empty_window_list_after_an_error_is_unknown(self):
        self.assertEqual(self._back(["none"], [[]], wl="error"), [])


class ReturnHomeTest(unittest.TestCase):
    """A valódi NavigationController.return_home_for: a már eltűnt app nem villanhat vissza."""

    def _run(self, wins):
        shown, covers = [], []
        app = types.SimpleNamespace(
            _show_raw=lambda page, **_k: shown.append(page), win=None,
            android_header=types.SimpleNamespace(hide_immediate=lambda: None),
        )
        ctl = navigation.NavigationController(app)
        with mock.patch.dict(os.environ), \
                mock.patch.object(ctl, "_current_windows", return_value=wins), \
                mock.patch.object(ctl, "_focus_launcher_window"), \
                mock.patch.object(ctl, "_hide_osk_if_open"), \
                mock.patch.object(ctl, "persist_state"), \
                mock.patch.object(ctl, "_run_with_exit_cover", side_effect=lambda *a, **k: covers.append((k["app_key"], k.get("need_image")))):
            os.environ.pop("PTH_TEST", None)
            ctl.return_home_for("android:" + YT)
        return shown, covers

    def test_no_cover_when_the_window_is_gone(self):
        self.assertEqual(self._run([]), (["home"], []))
        self.assertEqual(self._run([dict(YT_WIN, app_id="chromium", minimized=True)]), (["home"], []))

    def test_cover_while_the_window_is_still_there(self):
        self.assertEqual(self._run([YT_WIN]), ([], [("android:" + YT, True)]), "ikonkép nem villanhat be")


class Lisgd:
    """A lisgd 0.3.7 felismerője (lisgd.c: gesturecalculateswipe / edge) a valódi gestures.sh beállításaival."""

    def __init__(self):
        with open(os.path.join(_helpers.REPO, "config.sh"), encoding="utf-8") as f:
            sh = re.search(r'gestures\.sh" 755 <<\'EOF\'\n(.*?)\nEOF\n', f.read(), re.S).group(1)
        n = re.search(r'^N="(.*)"$', sh, re.M).group(1)
        args = shlex.split(sh[sh.index("exec lisgd"):].replace("\\\n", " ").replace("$N", n))
        opt = {k: args[args.index(k) + 1] for k in ("-t", "-m", "-r")}
        self.dist, self.ms, self.deg = (int(opt[k]) for k in ("-t", "-m", "-r"))
        self.gest = [a.split(",", 5) for i, a in enumerate(args) if i and args[i - 1] == "-g"]

    def swipe(self, x0, y0, x1, y1, ms=200, w=1280, h=720):
        """A lefuttatott nav.py-argumentumok, vagy None."""
        if ms >= self.ms or math.hypot(x1 - x0, y1 - y0) < self.dist:
            return None
        deg = math.degrees(math.atan2(x1 - x0, y0 - y1)) % 360
        name = next((s for want, s in ((0, "DU"), (45, "DLUR"), (90, "LR"), (135, "ULDR"), (180, "UD"), (225, "URDL"),
                                       (270, "RL"), (315, "DRUL"), (360, "DU")) if abs(deg - want) <= self.deg), None)
        side = "L" if x0 <= 50 else "R" if x0 >= w - 50 else "L" if x1 <= 50 else "R" if x1 >= w - 50 else ""
        vert = "T" if y0 <= 50 else "B" if y0 >= h - 50 else "T" if y1 <= 50 else "B" if y1 >= h - 50 else ""
        for _n, gname, edge, _d, _mode, cmd in self.gest:
            if gname == name and edge in (side, vert):
                self_bg = cmd.endswith(" &")
                assert self_bg, "a parancs nem tarthatja fel a figyelőt"
                return cmd[:-2].split("nav.py ", 1)[1].split()
        return None


class GestureConfigTest(unittest.TestCase):
    HOME = ["edge-bottom"]

    def test_bottom_up_is_forgiving(self):
        g = Lisgd()
        for ms in (40, 120, 400, 1200, 1900):
            self.assertEqual(g.swipe(640, 705, 640, 420, ms), self.HOME, ms)
        self.assertEqual(g.swipe(640, 700, 640, 620, 60), self.HOME, "rövid húzás")
        for dx in range(-240, 241, 10):
            self.assertEqual(g.swipe(640, 700, 640 + dx, 440), self.HOME, f"ferde húzás: {dx}")
        for x in (5, 1275):
            self.assertEqual(g.swipe(x, 715, x, 500), self.HOME, "a sarokból is")
        self.assertIsNone(g.swipe(640, 700, 640, 660), "koppintás a sávon")
        self.assertIsNone(g.swipe(640, 600, 640, 300), "nem a szélről indult")

    def test_sides_and_top(self):
        g = Lisgd()
        self.assertEqual(g.swipe(3, 300, 220, 320), ["back", "--source", "gesture-left"])
        self.assertEqual(g.swipe(1277, 300, 1050, 320), ["back", "--source", "gesture-right"])
        self.assertEqual(g.swipe(640, 5, 640, 200), ["edge-top"])

    def test_no_clash_with_scrolling_and_sliders(self):
        g = Lisgd()
        self.assertIsNone(g.swipe(1270, 600, 1265, 200), "görgetés a jobb szélen")
        self.assertIsNone(g.swipe(10, 200, 15, 600), "görgetés a bal szélen")
        self.assertIsNone(g.swipe(1224, 246, 700, 246), "a Beállítások csúszkájának vége")
        self.assertIsNone(g.swipe(640, 300, 1278, 300), "a szélig húzott csúszka vagy ablak")


FS = {"fullscreen": True}
CHROMIUM = {"id": 2, "app_id": "chromium", "title": "x", "active": True, "minimized": False, "fullscreen": False}
PWA = dict(CHROMIUM, app_id="chrome-music.youtube.com__-Default")
FILES = dict(CHROMIUM, app_id="org.gnome.Nautilus")


class GestureActionTest(unittest.TestCase):
    """A valódi nav.main a négy mozdulatra: alaphelyzet, teljes képernyő, nyitott billentyűzet, Chromium."""

    def _do(self, *argv, win=None, osk=False, frame=False, fs_state=None):
        """Visszaad: a kiváltott műveletek listája."""
        done = []
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td, "PTH_TEST_NO_SIGNAL": "1"}), \
                mock.patch.object(nav.time, "sleep"), mock.patch.object(nav, "_log_ev"), \
                mock.patch.object(nav, "active_toplevel_ex", return_value=("ok" if win else "empty", (win or {}).get("app_id"), "")), \
                mock.patch.object(nav.pth_toplevels, "list_windows", return_value=[win] if win else []), \
                mock.patch.object(nav, "_check_android_root_back", return_value=False), \
                mock.patch.object(nav, "_signal_android_splash", return_value=False), \
                mock.patch.object(nav.pth_android, "touch_runtime_state"), \
                mock.patch.object(nav.pth_android, "get_runtime_state", return_value={}), \
                mock.patch.object(nav.pth_toplevels, "activate_window"), \
                mock.patch.object(nav.pth_toplevels, "set_window_fullscreen", side_effect=lambda _w, on: done.append("fs_off") or True), \
                mock.patch.object(osk_proxy, "send_osk_ctl", side_effect=lambda c: done.append("osk_" + c) or True), \
                mock.patch.object(nav.pth_waybar_nav, "_activate_launcher_action",
                                  side_effect=lambda a, str_param=None: done.append(a) or 0), \
                mock.patch.object(nav, "_run_cmd", side_effect=lambda c, timeout=0: done.append(" ".join(c[-3:])) or 0):
            os.environ.pop("PTH_TEST", None)
            osk_proxy.write_osk_state(osk, 240)
            if frame:
                nav.pth_waybar_nav.write_frame_state(True)
            if fs_state:
                fullscreen_watch.write_state(dict(fullscreen_watch.read_state(), **fs_state))
            self.assertEqual(nav.main(["nav.py", *argv]), 0)
        return done

    SIDES = ("gesture-left", "gesture-right")

    def test_bottom_is_always_home(self):
        for win in (None, YT_WIN, CHROMIUM, PWA, FILES, dict(YT_WIN, **FS), dict(CHROMIUM, **FS)):
            for osk in (False, True):
                self.assertEqual(self._do("edge-bottom", win=win, osk=osk), ["home"], win)

    def test_top_only_leaves_fullscreen(self):
        for win in (None, YT_WIN, CHROMIUM, PWA, FILES):
            for osk in (False, True):
                self.assertEqual(self._do("edge-top", win=win, osk=osk), [], win)
        for win in (YT_WIN, CHROMIUM, FILES):
            self.assertEqual(self._do("edge-top", win=dict(win, **FS)), ["fs_off"])
            self.assertEqual(self._do("edge-mouse", win=dict(win, **FS)), ["fs_off"], "az alsó szélre vitt egér")

    def test_sides_are_the_back_button(self):
        for src in self.SIDES:
            for win, want in ((None, "nav-back-edge"), (FILES, "Left -m alt")):
                self.assertEqual(self._do("back", "--source", src, win=win), [want], (src, win))
            self.assertIn("waydroid-back", self._do("back", "--source", src, win=YT_WIN)[0])

    def test_sides_close_the_keyboard_first(self):
        for src in self.SIDES:
            for win in (None, YT_WIN, CHROMIUM, PWA, FILES, dict(CHROMIUM, **FS)):
                self.assertEqual(self._do("back", "--source", src, win=win, osk=True), ["osk_hide"], (src, win))

    def test_sides_leave_fullscreen_only(self):
        for src in self.SIDES:
            for win in (CHROMIUM, PWA, FILES, YT_WIN):
                self.assertEqual(self._do("back", "--source", src, win=dict(win, **FS)), ["fs_off"], (src, win))

    def test_chromium_steps_by_itself(self):
        """Egy húzás egyet lép: a mienk nem lép, a sáv gombja igen."""
        for win in (CHROMIUM, PWA):
            for src in self.SIDES:
                self.assertEqual(self._do("back", "--source", src, win=win), [], (src, win))
            self.assertEqual(self._do("back", win=win), ["Left -m alt"])

    def test_first_gesture_on_the_photo_frame_does_nothing(self):
        for argv in (("edge-top",), ("edge-bottom",), *(("back", "--source", s) for s in self.SIDES)):
            self.assertEqual(self._do(*argv, win=YT_WIN, frame=True), [], argv)


class HomeFromFullscreenTest(unittest.TestCase):
    """A valódi NavigationController.go_home teljes képernyőről: lerakás, és csak utána a láthatatlan kilépés."""

    def _run(self, win, st):
        done = []
        app = types.SimpleNamespace(_show_raw=lambda *a, **k: None, win=None,
                                    android_header=types.SimpleNamespace(hide_immediate=lambda: None))
        ctl = navigation.NavigationController(app)

        class NowThread:
            def __init__(self, target, args=(), daemon=None):
                self.start = lambda: target(*args)
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td}), \
                mock.patch.object(navigation, "threading", types.SimpleNamespace(Thread=NowThread)), \
                mock.patch.object(ctl, "_current_windows", return_value=[win]), \
                mock.patch.object(ctl, "_focus_launcher_window"), mock.patch.object(ctl, "persist_state"), \
                mock.patch.object(ctl, "_run_with_exit_cover", side_effect=lambda *a, **k: k["hide_fn"]()), \
                mock.patch.object(navigation.pth_toplevels, "minimize_all_app_windows", side_effect=lambda: done.append("min")), \
                mock.patch.object(navigation.pth_toplevels, "set_window_fullscreen", side_effect=lambda _w, on: done.append("fs_off")), \
                mock.patch.object(navigation.pth_bars, "apply", side_effect=lambda pkg: done.append(f"bars:{pkg}")), \
                mock.patch.object(navigation.subprocess, "run", side_effect=lambda c, **k: done.append(c[-1])):
            os.environ.pop("PTH_TEST", None)
            fullscreen_watch.write_state(dict(fullscreen_watch.read_state(), **st))
            ctl.go_home(reason="dbus")
            after = fullscreen_watch.read_state()
        return done, after

    def test_youtube_video(self):
        done, st = self._run(dict(YT_WIN, **FS), {"auto": True, "android_fs": True})
        self.assertEqual(done, ["min", "fs_off", "waydroid-back", "bars:"])
        self.assertFalse(st["auto"] or st["suppressed"] or st["manual"])
        self.assertIsNone(fullscreen_watch.mismatch(dict(st, android_fs=True), False), "nem lép vissza magától")

    def test_no_back_unless_the_app_itself_is_fullscreen(self):
        for st in ({"manual": True, "android_fs": False}, {"auto": True, "android_fs": None}, {"android_fs": True}):
            self.assertEqual(self._run(dict(YT_WIN, **FS), st)[0], ["min", "fs_off", "bars:"], st)

    def test_video_inside_the_owners_fullscreen_also_steps_back(self):
        """71f: a ⛶ teljes képernyőjén belül a videó is teljes képernyős: lerakáskor mindkettőből kilép."""
        done, st = self._run(dict(YT_WIN, **FS), {"manual": True, "android_fs": True})
        self.assertEqual(done, ["min", "fs_off", "waydroid-back", "bars:"])
        self.assertFalse(st["auto"] or st["suppressed"] or st["manual"])

    def test_linux_fullscreen_leaves_android_alone(self):
        self.assertEqual(self._run(dict(CHROMIUM, **FS), {"auto": True, "android_fs": True})[0], ["min", "fs_off"])

    def test_normal_window(self):
        self.assertEqual(self._run(YT_WIN, {"auto": True, "android_fs": True})[0], ["min"])


class EdgeStripTest(unittest.TestCase):
    """Melyik szélen nyeli el a csík az érintést az app elől."""

    def _strips(self, *wins, ime=0, osk=False):
        return fullscreen_edge.wanted_strips(wins, 1280, 720, 44, 55, ime, own_osk=osk)

    def test_fullscreen_guards_every_edge(self):
        for w in (CHROMIUM, PWA, YT_WIN):
            self.assertEqual(set(self._strips(dict(w, **FS))), {"left", "right", "top", "bottom"})
            self.assertEqual(self._strips(dict(w, minimized=True, active=False, **FS)), {})

    def test_android_app_guards_the_sides(self):
        """A bal hasábra eső érintés után az Android Beállításokban a Vissza hatástalan volt."""
        self.assertEqual(self._strips(YT_WIN), dict.fromkeys(("left", "right"), (20, 44, 621)))
        for w in (CHROMIUM, PWA):
            self.assertEqual(self._strips(w), {}, "ott a Chromium saját húzása dolgozik")
        other = dict(YT_WIN, app_id="waydroid.com.android.settings", active=False)
        self.assertIn("left", self._strips(YT_WIN, other), "másik, takart Android-ablak")

    def test_top_edge_does_not_pull_a_maximized_window(self):
        def strips(w, **kw):
            return fullscreen_edge.wanted_strips([w], 1280, 720, 44, 55, title=(12, 60, 300), **kw)
        self.assertEqual(strips(dict(CHROMIUM, maximized=True)), {"title": (12, 60, 300)})
        self.assertEqual(strips(dict(CHROMIUM, maximized=True), own_osk=True), {})
        self.assertEqual(strips(dict(CHROMIUM, maximized=False)), {}, "a kis ablak nem a felső szélen van")
        self.assertEqual(set(strips(YT_WIN)), {"left", "right"})

    def test_own_keyboard_keys_stay_free(self):
        self.assertEqual(self._strips(YT_WIN, osk=True), {})
        self.assertEqual(set(self._strips(dict(CHROMIUM, **FS), osk=True)), {"top"})

    def test_android_keyboard_guards_the_sides(self):
        """A fejléc (X) és a billentyűzet gombjai szabadon maradnak."""
        self.assertEqual(self._strips(YT_WIN, ime=372), dict.fromkeys(("left", "right"), (20, 44, 328)))
        self.assertEqual(self._strips(CHROMIUM, dict(YT_WIN, active=False), ime=372), {})

    def test_keyboard_state_reaches_the_state_file(self):
        """Mentett dumpsys -> a démon sora -> állapot."""
        shown = "        InsetsSource type=ITYPE_IME frame=[0,372][1280,720] visibleFrame=[0,372][1280,720] visible=true insets\n"
        hidden = "        InsetsSource type=ITYPE_IME frame=[0,0][0,0] visibleFrame=[0,372][1280,720] visible=false insets\n"
        self.assertEqual(waydroid_input.parse_ime_top(DISPLAYS_YT + shown), 372)
        self.assertEqual(waydroid_input.parse_ime_top(DISPLAYS_YT + hidden), 0)
        line = waydroid_input.fs_line(False, (1280, 720), YT, 372)
        self.assertEqual((fullscreen_watch.parse_ime_top(line), fullscreen_watch.parse_event_ex(line)), (372, (False, (1280, 720), YT)))
        self.assertEqual(fullscreen_watch.parse_ime_top(waydroid_input.fs_line(False, None, YT)), 0)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "fs.json")
            fullscreen_watch.write_state(dict(fullscreen_watch.read_state(p), ime_top=372), p)
            self.assertEqual(fullscreen_watch.read_state(p)["ime_top"], 372)


class EdgeBackInLauncherTest(unittest.TestCase):
    def test_slider_or_card_row_drag_is_not_a_back(self):
        ctl = navigation.NavigationController(types.SimpleNamespace())
        for recent, want in ((True, 0), (False, 1)):
            with mock.patch.object(navigation, "pth_ds", types.SimpleNamespace(h_drag_recent=lambda r=recent: r)), \
                    mock.patch.object(ctl, "handle_launcher_back") as back:
                ctl.handle_edge_back()
                self.assertEqual(back.call_count, want)


def win(n, app="org.gnome.TextEditor", **kw):
    return dict({"id": n, "identifier": f"w{n}", "app_id": app, "title": f"Ablak {n}", "active": False,
                 "minimized": True, "fullscreen": False}, **kw)


class EmptySwitcherTest(unittest.TestCase):
    """A valódi AppSwitcher bezáró útjai: mikor csukódik be magától, és mikor marad nyitva."""

    def setUp(self):
        self.wins, self.stuck, self.asks = [], set(), set()
        self.closed_at, self.now = {}, 0.0
        self.built, self.log = [], []
        w = mock.MagicMock
        sw = self.sw = app_switcher.AppSwitcher.__new__(app_switcher.AppSwitcher)
        sw.app = types.SimpleNamespace(settings_dict=dict, nav=types.SimpleNamespace(
            commit_home_underneath=lambda reason: self.log.append("home"),
            show_questions=lambda ws: self.log.append(("kérdez", [w["id"] for w in ws]))))
        for name in ("ram_lbl", "ram_bar", "count_lbl", "row_wrap", "plate", "scroll", "hint_lbl", "close_all", "empty_box", "backdrop"):
            setattr(sw, name, w())
        sw.plate.get_first_child.return_value = None
        sw._clear_plate = self.built.clear
        sw._build_card = lambda e: self.built.append(e["title"])
        sw._preview_slots = {}
        sw.close = lambda **_k: (self.log.append("close"), setattr(sw, "visible", False))
        sw.visible, sw._load_gen, sw._had_cards, sw._shown_windows = True, 0, False, []

        class NowThread:
            def __init__(self, target, args=(), daemon=None):
                self.start = lambda: target(*args)
        fake_time = types.SimpleNamespace(monotonic=lambda: self.now, sleep=lambda s: setattr(self, "now", self.now + s))
        clean = {"PTH_TEST_TOPLEVELS": None, "PTH_TEST": "1"}
        for p in (mock.patch.object(app_switcher, "threading", types.SimpleNamespace(Thread=NowThread)),
                  mock.patch.object(app_switcher, "time", fake_time),
                  mock.patch.object(app_switcher.pth_close, "time", fake_time),
                  mock.patch.object(app_switcher.pth_close, "Bus", w()),
                  mock.patch.object(app_switcher.pth_close, "asking",
                                    side_effect=lambda ws, _b: [x for x in ws if x["id"] in self.asks]),
                  mock.patch.object(app_switcher, "Gtk", w()),
                  mock.patch.object(app_switcher, "GLib", types.SimpleNamespace(idle_add=lambda f, *a: f(*a))),
                  mock.patch.object(app_switcher.pth_event_log, "log_event"),
                  mock.patch.object(app_switcher.pth_toplevels, "list_windows", side_effect=self._list),
                  mock.patch.object(app_switcher.pth_toplevels, "close_window", side_effect=self._close),
                  mock.patch.object(app_switcher, "collect_switcher_snapshot", side_effect=lambda *_a, **_k: (None, self._entries())),
                  mock.patch.object(app_switcher.pth_thumbs, "sort_entries_mru", side_effect=list),
                  mock.patch.dict(os.environ, {k: v for k, v in clean.items() if v})):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("PTH_TEST_TOPLEVELS", None)

    def _list(self):
        """Az ablak a bezárás után 0,5 mp-cel tűnik el; a `stuck` ablak marad (mentést kér)."""
        return [w for w in self.wins if w["id"] in self.stuck or self.now < self.closed_at.get(w["id"], 1e9)]

    def _close(self, w):
        self.closed_at[w["id"]] = self.now + 0.5
        return True

    def _entries(self):
        return app_switcher.build_window_entries(self._list())

    def _open(self, *wins):
        self.wins = list(wins)
        self.sw._apply_populated(0, None, self._entries())

    def test_opened_without_apps_keeps_the_message(self):
        self._open()
        self.sw.empty_box.set_visible.assert_called_with(True)
        self.assertEqual(self.log, [])

    def test_last_card_closes_the_switcher_after_the_window_is_gone(self):
        self._open(win(1))
        self.sw._on_close_entry(self._entries()[0])
        self.assertEqual(self.log[-2:], ["home", "close"])
        self.assertGreaterEqual(self.now, 0.5, "megvárta az ablakot")
        self.assertFalse(any(c.args == (True,) for c in self.sw.empty_box.set_visible.call_args_list), "nem villan a felirat")

    def test_other_cards_stay(self):
        self._open(win(1), win(2))
        self.sw._on_close_entry(self._entries()[0])
        self.assertNotIn("close", self.log)
        self.assertEqual(len(self.built), 1)

    def test_close_all(self):
        self._open(win(1), win(2))
        self.sw._close_all()
        self.assertEqual(self.log[-1], "close")

    def test_asking_app_comes_to_the_front(self):
        self.stuck = self.asks = {2}
        self._open(win(1), win(2))
        self.sw._on_close_entry(self._entries()[1])
        self.assertEqual(self.log[-1], ("kérdez", [2]))
        self.assertLess(self.now, 0.5, "nem várja ki a teljes időt")

    def test_close_all_shows_every_question(self):
        self.stuck = self.asks = {1, 3}
        self._open(win(1), win(2), win(3))
        self.sw._close_all()
        self.assertEqual(self.log[-1], ("kérdez", [1, 3]))
        self.assertLess(self.now, 1.5)

    def test_slow_app_is_not_a_question(self):
        """Lassan záruló app: nem ugrik elő, a kártyája marad, amíg el nem tűnik."""
        self.stuck = {2}
        self._open(win(1), win(2))
        self.sw._close_all()
        self.assertEqual(set(self.log), {"home"})
        self.assertEqual(self.built, ["Ablak 2"], "a nyitva maradt appot mutatja")
        self.sw.note_windows(self._list())
        self.assertNotIn("close", self.log)
        self.stuck = set()
        self.sw.note_windows(self._list())
        self.assertEqual(self.log[-2:], ["home", "close"], "utána magától csukódik")

    def test_every_window_is_its_own_card(self):
        self._open(win(1, maximized=False), win(2, maximized=False), win(3))
        self.assertEqual(self.built, ["Ablak 1", "Ablak 2", "Ablak 3"])
        self.assertEqual([w["id"] for e in self._entries() for w in app_switcher.entry_windows(e)], [1, 2, 3])
        self.assertEqual(app_switcher.entry_windows({"app_id": "waydroid.x.y", "android_pkg": "x.y"}), [])


class ChromiumOverlayScrollbarTest(unittest.TestCase):
    """A 15 képpontos görgetősáv elnyelné a jobb szélről indított „előre” húzást."""

    def test_same_features_in_both_places(self):
        found = []
        for f in ("config.sh", os.path.join("src", "launcher.py")):
            with open(os.path.join(_helpers.REPO, f), encoding="utf-8") as fh:
                found.append(re.findall(r"--enable-features=([A-Za-z,]+)", fh.read()))
        self.assertEqual([len(x) for x in found], [1, 1], "a Chromium csak az utolsó kapcsolót veszi figyelembe")
        self.assertEqual(found[0], found[1])
        self.assertIn("OverlayScrollbar", found[0][0].split(","))


if __name__ == "__main__":
    unittest.main()
