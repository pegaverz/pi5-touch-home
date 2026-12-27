"""Nyitott saját billentyűzetnél a Kezdőlap: teljes magasságú ablak jön vissza, és nem villan be az ikon."""
import os
import re
import types
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import _helpers
import navigation
import osk_proxy

SIZE, SHRUNK = (1280, 664), (1402, 546)


class RestoreMinimizedTest(unittest.TestCase):
    """A valódi WindowAvoider: a visszaállítás az ablakra szól, nem az épp aktívra."""

    def _run(self, *states):
        """`states`: az ablak egymás utáni állapotai a lekérdezésekkor (az utolsó marad)."""
        av, states, done = osk_proxy.WindowAvoider(), list(states), []
        av.shrunk_app_id, av.shrunk_ident, av.shrunk_size = "app", "b", SHRUNK
        av.orig_w, av.orig_h = SIZE
        av._run_wtype_key = lambda k: self.fail(f"billentyűparancs az aktív ablakra: {k}")
        fake = mock.Mock()
        fake.list_windows.side_effect = lambda: [
            {"app_id": "io.pi5touchhome.Launcher", "identifier": "l", "active": True},
            dict({"app_id": "app", "identifier": "b", "maximized": False},
                 **(states.pop(0) if len(states) > 1 else states[0]))]
        fake.query_toplevel_size.return_value = SHRUNK
        fake.set_window_maximized.side_effect = lambda w: done.append(w["identifier"])
        with mock.patch.object(osk_proxy, "pth_toplevels", fake), \
                mock.patch.object(osk_proxy, "splitter_running", lambda: False):
            wait = av.start_restore()
            self.assertTrue(av.restore_done_ev.wait(1))
        return wait, done

    def test_minimized_or_covered_window(self):
        for st in ({"minimized": True, "active": False}, {"minimized": False, "active": False}):
            self.assertEqual(self._run(st), (False, ["b"]), st)

    def test_minimized_during_the_restore(self):
        """A lerakás a két lépés közé esik: az ablak akkor is megkapja, és a billentyűzet nem vár tovább."""
        wait, done = self._run({"minimized": False, "active": True}, {"minimized": True, "active": False})
        self.assertTrue(wait)
        self.assertEqual(set(done), {"b"})


class ExitCoverWithKeyboardTest(unittest.TestCase):
    """A valódi `_run_with_exit_cover`: a takarás képe."""

    def _cover(self, osk=True, app_id="org.gnome.TextEditor", pair=None, screen=(4, 4, b"x" * 48), fullscreen=False,
               maximized=True, covers=1):
        shown, region = [], []
        app = types.SimpleNamespace(app_exit=types.SimpleNamespace(
            _layer_mode=True, show_cover=lambda **k: shown.append(k)))
        ctl = navigation.NavigationController(app)
        win = {"app_id": app_id, "title": "T", "active": True, "minimized": False,
               "fullscreen": fullscreen, "maximized": maximized}

        def capture(*geom):
            region.append(geom)
            return screen
        thread = types.SimpleNamespace(Thread=lambda target, daemon: types.SimpleNamespace(start=target))
        with mock.patch.dict(os.environ), \
                mock.patch.object(navigation, "GLib", types.SimpleNamespace(idle_add=lambda fn: fn())), \
                mock.patch.object(navigation, "threading", thread), \
                mock.patch.object(navigation.pth_fs_tr, "capture_region", capture), \
                mock.patch.object(navigation.pth_fs_tr, "region_texture", lambda p: "KÉP" if p else None), \
                mock.patch.object(navigation.pth_pairs, "capture_pair_thumb", return_value="/par.png") as pair_thumb, \
                mock.patch.object(navigation.pth_thumbs, "get_thumb_path", return_value=""), \
                mock.patch.object(ctl, "_is_osk_settling", return_value=osk), \
                mock.patch.object(ctl, "_pair_cover_dims", lambda full=False: (1280, 720 if full else 664, 24)), \
                mock.patch.object(ctl, "_header_dims", return_value=(1280, 44)), \
                mock.patch.object(ctl, "_capture_fg_thumb", return_value="/ablak.png"):
            os.environ.pop("PTH_TEST", None)
            ctl._run_with_exit_cover({"app_key": "win:x", "app_id": app_id}, wins=[win], pair=pair)
        self.assertEqual(len(shown), covers)
        if not covers:
            return None
        return shown[0]["texture"], shown[0]["preview_path"], region, pair_thumb.call_count

    def test_screen_snapshot_instead_of_the_icon(self):
        self.assertEqual(self._cover(), ("KÉP", "", [(0, 0, 1280, 664)], 0))
        self.assertEqual(self._cover(app_id="chromium", fullscreen=True)[2], [(0, 0, 1280, 720)])

    def test_split_view(self):
        pair = {"id": "p", "left": {"app_id": "a"}, "right": {"app_id": "b"}}
        self.assertEqual(self._cover(pair=pair), ("KÉP", "", [(0, 0, 1280, 664)], 1))

    def test_without_keyboard_or_snapshot_the_window_preview_stays(self):
        self.assertEqual(self._cover(osk=False), (None, "/ablak.png", [(0, 0, 1280, 44)], 0),
                         "a fejléc friss képe kerül a másolat helyére")
        self.assertEqual(self._cover(screen=None)[:2], (None, "/ablak.png"))
        self.assertEqual(self._cover(app_id="waydroid.x.y")[2], [(0, 0, 1280, 44)], "az Android-ablak nem zsugorodik")

    def test_small_window_is_not_covered(self):
        self._cover(osk=False, maximized=False, covers=0)
        self._cover(osk=False, maximized=False, app_id="waydroid.x.y")
        self._cover(maximized=False)        # a billentyűzet fölé húzott teljes méretű ablak


class RepeatedHomeTest(unittest.TestCase):
    """A Kezdőlap gombról indított felhúzás a gombot és a kézmozdulatot is elsüti."""

    def test_second_request_does_not_restart_the_exit(self):
        ctl, runs, clock = navigation.NavigationController(types.SimpleNamespace()), [], [100.0]
        with mock.patch.dict(os.environ), \
                mock.patch.object(navigation.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(ctl, "is_first_run", return_value=False), \
                mock.patch.object(ctl, "_cancel_android_splash"), \
                mock.patch.object(ctl, "_current_windows", return_value=[]), \
                mock.patch.object(ctl, "_detect_foreground_app", return_value=None), \
                mock.patch.object(ctl, "_active_pair_for_fg", return_value=(None, "")), \
                mock.patch.object(ctl, "persist_state"), \
                mock.patch.object(ctl, "_run_with_exit_cover", side_effect=lambda *_a, **_k: runs.append(clock[0])):
            os.environ.pop("PTH_TEST", None)
            for t, app in ((100.0, True), (100.2, False), (100.4, True), (102.0, False)):
                clock[0] = t
                if app:
                    ctl.state.active_app = navigation.app_place("win:x")
                ctl.go_home()
        self.assertEqual(runs, [100.0, 100.4, 102.0], "új app után és később is újra dolgozik")


class TitleDragTest(unittest.TestCase):
    """A fejléc húzása a teljes méretű ablakot kisebbre váltja; régióban (osztott nézet, billentyűzet) és Androidnál nem."""

    def test_windows_in_a_region_stay(self):
        with open(os.path.join(_helpers.REPO, "config.sh"), encoding="utf-8") as f:
            ctx = re.search(r'<context name="Title">.*?</context>', f.read(), re.S).group(0)
        drags = ET.fromstring(ctx).findall("mousebind[@action='Drag']")
        self.assertEqual(len(drags), 1)
        act = drags[0].find("action")
        self.assertEqual(act.get("name"), "If")
        self.assertEqual([q.attrib for q in act.findall("query")],
                         [{"identifier": "waydroid*"}, {"tiled_region": "*", "maximized": "none"}])
        self.assertEqual([act.find(b + "/action").get("name") for b in ("then", "else")], ["None", "Move"])


if __name__ == "__main__":
    unittest.main()
