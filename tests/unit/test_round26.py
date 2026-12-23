"""26. kör: Vissza az Android-appokban, a négy szélmozdulat, az üres Appváltó."""
import os
import re
import subprocess
import types
import unittest
from unittest import mock

import _helpers
import nav
import navigation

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
                mock.patch.object(ctl, "_run_with_exit_cover", side_effect=lambda *a, **k: covers.append(k["app_key"])):
            os.environ.pop("PTH_TEST", None)
            ctl.return_home_for("android:" + YT)
        return shown, covers

    def test_no_cover_when_the_window_is_gone(self):
        self.assertEqual(self._run([]), (["home"], []))
        self.assertEqual(self._run([dict(YT_WIN, app_id="chromium", minimized=True)]), (["home"], []))

    def test_cover_while_the_window_is_still_there(self):
        self.assertEqual(self._run([YT_WIN]), ([], ["android:" + YT]))


if __name__ == "__main__":
    unittest.main()
