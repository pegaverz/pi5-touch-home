"""20/A: képkeret – indulási feltételek, tétlenség-jelzés, első érintés, képválasztás, képelőkészítés."""
import os
import random
import socket
import struct
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

import _helpers

import idle_watch
import photo_frame as pf
import settings
import toplevels
import waybar_nav

try:
    from PIL import Image
except ImportError:
    Image = None

CALM = {"enabled": True, "place": "home", "playing": False}


class TestStartConditions(unittest.TestCase):
    def test_home_starts_even_with_background_music(self):
        self.assertEqual(pf.start_block(CALM), "")
        self.assertEqual(pf.start_block(dict(CALM, playing=True)), "")

    def test_front_app_only_when_surely_not_playing(self):
        app = dict(CALM, place="app")
        self.assertEqual(pf.start_block(app), "")
        self.assertEqual(pf.start_block(dict(app, playing=True)), "playing")
        self.assertEqual(pf.start_block(dict(app, playing=None)), "unknown")

    def test_every_listed_state_blocks(self):
        for key in ("first_run", "updating", "android_setup", "trial", "clean_lock",
                    "power_menu", "question", "alarm", "launching"):
            with self.subTest(key):
                self.assertEqual(pf.start_block(dict(CALM, **{key: True})), key)
                self.assertEqual(pf.start_block(dict(CALM, **{key: True}), manual=True), key)

    def test_disabled_blocks_only_the_automatic_start(self):
        self.assertEqual(pf.start_block(dict(CALM, enabled=False)), "disabled")
        self.assertEqual(pf.start_block(dict(CALM, enabled=False), manual=True), "")

    def test_closing_reasons_while_open(self):
        for key in ("alarm", "question", "power_menu", "trial", "clean_lock"):
            self.assertEqual(pf.closing_reason({key: True}), key)
        self.assertEqual(pf.closing_reason({"updating": True, "launching": True}), "")

    def test_player_belongs_to_front_app(self):
        chrome = {"playing": True, "bus_name": "org.mpris.MediaPlayer2.chromium.instance42"}
        self.assertTrue(pf.player_is_front(chrome, ["chrome-music.youtube.com__-default"]))
        self.assertFalse(pf.player_is_front(chrome, ["org.gnome.nautilus"]))
        self.assertFalse(pf.player_is_front(dict(chrome, playing=False), ["chromium"]))
        self.assertTrue(pf.player_is_front(
            {"playing": True, "bus_name": "org.mpris.MediaPlayer2.mpv"}, ["mpv"]))
        self.assertTrue(pf.player_is_front({"playing": True}, ["chromium"]), "nem tudni → szól")

    def test_visible_apps_skips_minimized_and_own_windows(self):
        wins = [{"app_id": "chromium", "minimized": True}, {"app_id": "Waydroid"},
                {"app_id": toplevels.LAUNCHER_APP_ID}]
        self.assertEqual(pf.visible_apps(wins, toplevels.is_ignored_window), ["waydroid"])

    def test_update_lock_is_only_read(self):
        with tempfile.TemporaryDirectory() as d:
            lock, locks = os.path.join(d, "lock"), os.path.join(d, "locks")
            open(lock, "w").close()
            ino = os.stat(lock).st_ino
            with open(locks, "w") as f:
                f.write(f"1: FLOCK  ADVISORY  WRITE 77 00:19:{ino} 0 EOF\n")
            self.assertTrue(pf.update_running(lock, locks))
            with open(locks, "w") as f:
                f.write(f"1: FLOCK  ADVISORY  WRITE 77 00:19:{ino}9 0 EOF\n")
            self.assertFalse(pf.update_running(lock, locks))
            self.assertFalse(pf.update_running(os.path.join(d, "nincs"), locks))


class TestSettings(unittest.TestCase):
    def test_defaults_and_validation(self):
        d = settings._merge(settings.defaults(), {})["photo_frame"]
        self.assertEqual(d, {"enabled": True, "home_minutes": 5, "interval_s": 30,
                             "animation": "mixed", "clock": True})
        good = {"enabled": False, "home_minutes": 30, "interval_s": 300, "animation": "slide",
                "clock": False}
        self.assertEqual(settings._merge(settings.defaults(), {"photo_frame": good})["photo_frame"], good)
        bad = {"enabled": 1, "home_minutes": 7, "interval_s": True, "animation": [], "clock": "x"}
        self.assertEqual(settings._merge(settings.defaults(), {"photo_frame": bad})["photo_frame"], d)
        settings._merge(settings.defaults(), {"photo_frame": good})
        self.assertTrue(settings.PHOTO_FRAME_DEFAULTS["enabled"], "a közös alapérték nem íródik át")

    def test_idle_times(self):
        cfg = {"photo_frame": {"home_minutes": 2}}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_FRAME_HOME_S", None)
            os.environ.pop("PTH_FRAME_APP_S", None)
            self.assertEqual(pf.idle_seconds(cfg), (120, 900))
            os.environ["PTH_FRAME_APP_S"] = "40"
            self.assertEqual(pf.idle_seconds(cfg), (120, 40))
            os.environ["PTH_FRAME_APP_S"] = "x"
            self.assertEqual(pf.idle_seconds({}), (300, 900))


class TestPhotoLibrary(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = self._t.name

    def put(self, rel, data=b"x"):
        """A Képkeret mappába tesz fájlt; „/” kezdetű útnál a Képek gyökerétől."""
        p = os.path.join(self.root, *(rel[1:] if rel[0] == "/" else "Képkeret/" + rel).split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def lib(self, **kw):
        return pf.PhotoLibrary(self.root, rng=random.Random(5), heif=kw.get("heif", False))

    def test_default_folder_is_the_pictures_of_the_library(self):
        with mock.patch.dict(os.environ, {"HOME": self.root, "USERPROFILE": self.root}):
            want = self.put("/Könyvtár/Képek/Képkeret/nyar/a.jpg")
            self.put("/Könyvtár/Képek/b.jpg")
            self.assertEqual({pf.PhotoLibrary(heif=False).next() for _ in range(3)}, {want})

    def test_empty_and_missing_folder(self):
        self.assertIsNone(self.lib().next())
        self.assertIsNone(pf.PhotoLibrary(os.path.join(self.root, "nincs"), heif=False).next())

    def test_no_repeat_until_all_shown_and_not_twice_in_a_row(self):
        want = {self.put(f"nyaralas/{i}/k{i}.JPG") for i in range(7)}
        self.put("jegyzet.txt")
        self.put(".rejtett/x.jpg")
        lib, last = self.lib(), None
        for _ in range(4):
            seen = [lib.next() for _ in range(7)]
            self.assertEqual(set(seen), want)
            self.assertNotEqual(seen[0], last)
            last = seen[-1]

    def test_only_the_frame_folder_is_shown(self):
        self.put("/a.jpg")
        self.put("/Képernyőkép/Képernyőkép 2026.png")
        self.put("/nyaralas/c.jpg")
        self.assertIsNone(self.lib().next(), "a Képek többi része akkor sem, ha a Képkeret üres")
        want = {self.put("b.jpg"), self.put("nyar/2026/d.jpg"),
                self.put("/Ke\u0301pkeret/e.jpg")}
        lib = self.lib()
        self.assertEqual({lib.next() for _ in range(6)}, want)
        self.assertEqual(lib.count(), 3)

    def test_empty_folder_shows_builtin_pictures(self):
        self.put("/a.jpg")
        os.makedirs(os.path.join(self.root, "Képkeret"))
        shown = []
        src = pf.PhotoSource(self.lib(), prepare_fn=lambda key, w, h: shown.append(key) or b"kep")
        for _ in range(3):
            self.assertEqual(src.load(4, 4), b"kep")
        self.assertTrue(all(k in pf.pth_wallpaper.BUILTIN_MAP for k in shown), shown)

    def test_new_and_deleted_photos_are_noticed(self):
        a, b = self.put("a.jpg"), self.put("b.jpg")
        lib = self.lib()
        lib.next()
        os.remove(b)
        c = self.put("uj/c.png")
        self.assertEqual({lib.next() for _ in range(4)}, {a, c})
        os.remove(a)
        os.remove(c)
        self.assertIsNone(lib.next())

    def test_heif_only_with_debian_loader(self):
        self.put("iphone.HEIC")
        self.assertIsNone(self.lib().next())
        self.assertIsNotNone(self.lib(heif=True).next())
        d = os.path.join(self.root, "lib")
        self.assertFalse(pf.heif_supported((d,)))
        self.put("/lib/arch/gdk-pixbuf-2.0/2.10.0/loaders/libpixbufloader-heif.so")
        self.assertTrue(pf.heif_supported((d,)))

    def test_bad_file_is_skipped_until_it_changes(self):
        bad, good = self.put("rossz.jpg"), self.put("jo.jpg")
        tried = []

        def prepare(key, w, h):
            tried.append(key)
            return None if key == bad else b"kep"

        src = pf.PhotoSource(self.lib(), prepare_fn=prepare)
        for _ in range(4):
            self.assertEqual(src.load(8, 8), b"kep")
        self.assertEqual(tried.count(bad), 1)
        self.assertEqual(tried.count(good), 4)
        self.put("rossz.jpg", b"kesz lett a masolas")
        src.load(8, 8)
        src.load(8, 8)
        self.assertEqual(tried.count(bad), 2)

    def test_only_bad_files_or_empty_folder_show_builtin(self):
        keys = []

        def prepare(key, w, h):
            keys.append(key)
            return b"hatter" if key.startswith("builtin:") else None

        src = pf.PhotoSource(self.lib(), prepare_fn=prepare)
        self.assertEqual(src.load(8, 8), b"hatter")
        self.put("rossz.png")
        self.assertEqual(src.load(8, 8), b"hatter")
        n = len(pf.pth_wallpaper.BUILTINS)
        seen = [k for k in keys if k.startswith("builtin:")]
        while len(seen) < 2 * n:
            src.load(8, 8)
            seen = [k for k in keys if k.startswith("builtin:")]
        self.assertEqual(len(set(seen[:n])), n)
        self.assertTrue(all(a != b for a, b in zip(seen, seen[1:], strict=False)))

    def test_cancelled_load_stops(self):
        self.put("a.jpg")
        src = pf.PhotoSource(self.lib(), prepare_fn=lambda *_: self.fail("nem kell már kép"))
        self.assertIsNone(src.load(8, 8, cancelled=lambda: True))


class TestAnimationPlan(unittest.TestCase):
    def test_sequences(self):
        def first(setting, on=True):
            g = pf.animation_sequence(setting, on)
            return [next(g) for _ in range(4)]
        self.assertEqual(first("mixed"), ["fade", "zoom", "slide", "fade"])
        self.assertEqual(set(first("zoom")), {"zoom"})
        self.assertEqual(set(first("mixed", on=False)), {"cut"})

    def test_shade_is_dark_under_the_text_and_clear_far_away(self):
        w, h = 32, 18
        left, right = pf.shade_pixels(w, h), pf.shade_pixels(w, h, right=True)
        self.assertEqual(len(left), w * h * 4)

        def alpha(px, x, y):
            return px[(y * w + x) * 4 + 3]
        self.assertGreater(alpha(left, 0, h - 1), 150)
        self.assertEqual(alpha(left, w - 1, 0), 0)
        self.assertEqual(alpha(left, 3, 12), alpha(right, w - 4, 12))

    def test_zoom_frame_rate_is_limited(self):
        self.assertEqual(pf.zoom_fps(1280, 720, 30), 6)
        self.assertEqual(pf.zoom_fps(1920, 1080, 15), 3)
        self.assertLessEqual(pf.zoom_fps(1280, 720, 300), 2)
        for sec in settings.FRAME_INTERVALS_S:
            self.assertTrue(0 < pf.zoom_range(sec) <= 0.06 + 1e-9)
            for w, h in ((1280, 720), (1920, 1080)):   # egy lépés sosem látható ugrás
                self.assertLess(w / 2 * pf.zoom_range(sec) / sec / pf.zoom_fps(w, h, sec), 0.7)


@unittest.skipIf(Image is None, "nincs Pillow")
class TestPrepare(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)

    def path(self, name):
        return os.path.join(self._t.name, name)

    def test_landscape_fills_screen(self):
        im = Image.new("RGB", (800, 600), (200, 30, 30))
        out = pf.compose(im, 320, 180)
        self.assertEqual(out.size, (320, 180))
        self.assertEqual(out.getpixel((2, 90)), (200, 30, 30))

    def test_portrait_is_whole_on_darkened_blur(self):
        im = Image.new("RGB", (300, 600), (200, 200, 200))
        im.paste((250, 0, 0), (0, 0, 300, 20))
        im.paste((0, 0, 250), (0, 580, 300, 600))
        out = pf.compose(im, 320, 180)
        r, _g, b = out.getpixel((160, 1))
        self.assertGreater(r, b + 60, "a teteje is látszik")
        r, _g, b = out.getpixel((160, 178))
        self.assertGreater(b, r + 60, "az alja is látszik")
        self.assertLess(out.getpixel((10, 90))[0], 160, "kétoldalt sötétített, elmosott háttér")

    def test_phone_orientation_is_applied(self):
        im = Image.new("RGB", (640, 360), (0, 200, 0))
        im.paste((200, 0, 0), (0, 0, 320, 360))
        exif = im.getexif()
        exif[0x0112] = 6                     # 90 fokkal elforgatva készült: valójában álló kép
        im.save(self.path("t.jpg"), exif=exif, quality=95)
        out = pf.prepare(self.path("t.jpg"), 320, 180)
        r, g, _b = out.getpixel((160, 20))
        self.assertGreater(r, g, "a fénykép bal fele elforgatva felül van")
        r, g, _b = out.getpixel((160, 160))
        self.assertGreater(g, r)

    def test_odd_modes(self):
        for mode in ("L", "P", "RGBA", "CMYK", "I;16"):
            with self.subTest(mode):
                out = pf.compose(Image.new(mode, (400, 225)), 160, 90)
                self.assertEqual((out.mode, out.size), ("RGB", (160, 90)))

    def test_subprocess_result_and_broken_files(self):
        Image.new("RGB", (400, 225), (9, 8, 7)).save(self.path("jo.png"))
        data = pf.run_prepare(self.path("jo.png"), 64, 36)
        self.assertEqual(len(data), 64 * 36 * 3)
        with open(self.path("jo.png"), "rb") as f:
            half = f.read()[:120]
        for name, content in (("fel.png", half), ("ures.jpg", b""), ("szoveg.jpg", b"nem kep")):
            with open(self.path(name), "wb") as f:
                f.write(content)
            self.assertIsNone(pf.run_prepare(self.path(name), 64, 36), name)
        self.assertIsNone(pf.run_prepare(self.path("nincs.jpg"), 64, 36))

    def test_builtin_background(self):
        self.assertEqual(len(pf.run_prepare(pf.pth_wallpaper.BUILTINS[0]["key"], 64, 36)), 64 * 36 * 3)


@unittest.skipUnless(hasattr(socket, "AF_UNIX") and os.name == "posix", "Unix-foglalat kell")
class TestIdleWatch(unittest.TestCase):
    """A valódi kliens egy kis ál-kompozitorral."""

    def serve(self, globals_):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "wl")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(1)
        self.addCleanup(srv.close)
        got = {}

        def run():
            c, _ = srv.accept()
            got["conn"] = c
            c.recv(4096)
            out = b""
            for n, (iface, ver) in enumerate(globals_, 1):
                out += toplevels._wl_msg(2, 0, struct.pack("<I", n) + toplevels._pack_str(iface)
                                         + struct.pack("<I", ver))
            c.sendall(out + toplevels._wl_msg(3, 0, struct.pack("<I", 0)))

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return path, got, t

    def test_events_and_request_kind(self):
        path, got, t = self.serve([("wl_seat", 9), ("ext_idle_notifier_v1", 2)])
        seen = []
        w = idle_watch.IdleWatch(lambda n, idle: seen.append((n, idle)), path)
        self.assertTrue(w.connect())
        t.join(2)
        self.addCleanup(got["conn"].close)
        self.addCleanup(w.close)
        w.watch("home", 5000)
        w.watch("awake", 2000, kind="awake")
        msgs = idle_watch.IdleWatch._take(bytearray(got["conn"].recv(4096)))
        reqs = [(op, struct.unpack("<III", body)) for oid, op, body in msgs if oid == w._notifier]
        self.assertEqual([(op, a[1]) for op, a in reqs], [(2, 5000), (1, 2000)])
        home = reqs[0][1][0]
        got["conn"].sendall(toplevels._wl_msg(home, 0) + toplevels._wl_msg(home, 1)[:5])
        self.assertTrue(w.pump())
        self.assertEqual(seen, [("home", True)])
        self.assertTrue(w.idle["home"])
        got["conn"].sendall(toplevels._wl_msg(home, 1)[5:])
        w.pump()
        self.assertEqual(seen[-1], ("home", False))
        w.unwatch("home")
        got["conn"].sendall(toplevels._wl_msg(home, 0))
        w.pump()
        self.assertEqual(len(seen), 2, "lemondott jelzés már nem szól")
        got["conn"].close()
        self.assertFalse(w.pump())

    def test_unsupported_compositor(self):
        path, _got, _t = self.serve([("wl_seat", 9)])
        self.assertFalse(idle_watch.IdleWatch(lambda *_: None, path).connect())


class FakeGLib:
    """Kézzel léptethető fő ciklus."""
    IO_IN = IO_HUP = IO_ERR = PRIORITY_DEFAULT = 1

    def __init__(self):
        self.timers = {}
        self.n = 0

    def _add(self, sec, fn):
        self.n += 1
        self.timers[self.n] = (sec, fn)
        return self.n

    def timeout_add(self, ms, fn):
        return self._add(ms / 1000, fn)

    def timeout_add_seconds(self, sec, fn):
        return self._add(sec, fn)

    def idle_add(self, fn, *a):
        fn(*a)
        return 0

    def source_remove(self, i):
        self.timers.pop(i, None)

    def fire(self, max_sec):
        for i, (sec, fn) in list(self.timers.items()):
            if sec <= max_sec and i in self.timers:
                if not fn():
                    self.timers.pop(i, None)


class Inline(threading.Thread):
    """Háttérszál helyett azonnal lefut."""

    def start(self):
        self.run()


class FakeView:
    def __init__(self, *a, on_input, on_gone, **kw):
        self.closing = False
        self.on_input, self.on_gone = on_input, on_gone
        self.stats = {"photos": 1, "frames": 0}
        self.info = types.SimpleNamespace(sync=lambda: None)

    def close(self, immediate=False):
        self.closing = True
        self.on_gone()


class TestController(unittest.TestCase):
    """A valódi PhotoFrame vezérlő (GTK nélkül kiemelve) hamis launcherrel."""

    def setUp(self):
        self.glib = FakeGLib()
        self.clock = types.SimpleNamespace(t=1000.0)
        self.cgroup, self.android = "RUNNING", "idle"
        self.asked, self.setup_active = 0, False
        self.logs, self.marks = [], []

        def playback():
            self.asked += 1
            return self.android

        self.modals = types.SimpleNamespace(open=False)
        extra = {
            "GLib": self.glib, "core": pf, "LS": object(), "FrameView": FakeView,
            "pth_ds": types.SimpleNamespace(MODAL_LISTENERS=[], layer_shell_supported=lambda _l: True,
                                            any_modal_open=lambda: self.modals.open),
            "pth_waybar_nav": types.SimpleNamespace(write_frame_state=self.marks.append),
            "pth_toplevels": toplevels, "pth_android_setup": types.SimpleNamespace(is_active=lambda: self.setup_active),
            "pth_android_sleep": types.SimpleNamespace(read_cgroup_waydroid_state=lambda: self.cgroup),
            "pth_android": types.SimpleNamespace(playback_state=playback),
            "pth_event_log": types.SimpleNamespace(
                log_event=lambda _c, ev, _s, **d: self.logs.append((ev, d))),
        }
        ns = _helpers.load_defs("photo_frame_ui.py", ["PhotoFrame"], extra)
        ns["threading"] = types.SimpleNamespace(Thread=Inline)
        ns["time"] = types.SimpleNamespace(monotonic=lambda: self.clock.t)
        self.page, self.panel = "home", False
        self.wakes = 0
        self.app = types.SimpleNamespace(
            _toplevel_monitor_wins=[], _tick=lambda: None, _pace=lambda: None, ask_trial=None, alarm_on=False, home_board=None, mpris=None,
            power_menu=types.SimpleNamespace(visible=False), updates_panel=None, settings_frame=None,
            stack=types.SimpleNamespace(get_visible_child_name=lambda: self.page),
            android_sleep=types.SimpleNamespace(wake_if_needed=self._wake),
            home_panel_open=lambda: self.panel, _current_monitor_size=lambda: (1280, 720))
        m = types.SimpleNamespace(SETTINGS={"photo_frame": {}}, DISPLAY_TRIAL="/nincs/a", CLOCK_TRIAL="/nincs/b")
        self.m = m
        p = mock.patch.object(pf, "update_running", return_value=False)
        self.updating = p.start()
        self.addCleanup(p.stop)
        self.pf = ns["PhotoFrame"](self.app, m)
        self.pf.source = types.SimpleNamespace(load=lambda w, h, cancelled: b"kep")
        self.idle = types.SimpleNamespace(idle={}, sock=1, watch=self._watch, unwatch=self._unwatch)
        self.pf._idle = self.idle
        self.quiet(awake=True)

    def _wake(self):
        self.wakes += 1

    def _watch(self, name, *_a, **_k):
        self.idle.idle[name] = False

    def _unwatch(self, name):
        self.idle.idle.pop(name, None)

    def quiet(self, **names):
        for n, v in names.items():
            self.idle.idle[n] = v
            self.pf._on_idle(n, v)

    def front(self, app_id):
        self.app._toplevel_monitor_wins = [{"id": 1, "app_id": app_id, "title": "x"}] if app_id else []

    def test_subscriptions_follow_the_settings(self):
        asked = {}
        self.idle.watch = lambda n, ms, kind="input": asked.update({n: (ms, kind)})
        self.idle.unwatch = lambda n: asked.pop(n, None)
        env = {k: v for k, v in os.environ.items() if k not in ("PTH_TEST", "PTH_FRAME_HOME_S", "PTH_FRAME_APP_S")}
        with mock.patch.dict(os.environ, dict(env, WAYLAND_DISPLAY="w"), clear=True):
            self.m.SETTINGS["photo_frame"] = {"home_minutes": 10}
            self.pf.start_watching()
            self.assertEqual(asked, {"home": (600000, "input"), "app": (900000, "input"),
                                     "awake": (pf.AWAKE_MS, "awake")})
            self.m.SETTINGS["photo_frame"] = {"enabled": False}
            self.pf.start_watching()
        self.assertEqual(asked, {})

    def test_home_after_home_time(self):
        self.quiet(home=True)
        self.assertTrue(self.pf.is_open())
        self.assertEqual(self.marks[-1], True)

    def test_front_app_waits_for_app_time(self):
        self.front("org.gnome.Nautilus")
        self.quiet(home=True)
        self.assertFalse(self.pf.is_open())
        self.quiet(app=True)
        self.assertTrue(self.pf.is_open())

    def test_android_video_blocks_then_paused_starts(self):
        self.front("waydroid.com.google.android.youtube")
        self.android = "playing"
        self.quiet(home=True, app=True)
        self.assertFalse(self.pf.is_open())
        self.android = "idle"                       # két videó közti szünet: még nem indul
        self.clock.t += 60
        self.glib.fire(60)
        self.assertFalse(self.pf.is_open())
        self.clock.t += pf.QUIET_AFTER_PLAYING_S
        self.glib.fire(60)
        self.assertTrue(self.pf.is_open())

    def test_paused_by_hand_starts_after_app_time(self):
        self.front("waydroid.com.google.android.youtube")
        self.android = "playing"
        self.quiet(app=True)
        self.quiet(app=False)                       # a gazda megállítja
        self.android = "idle"
        self.quiet(app=True)
        self.assertTrue(self.pf.is_open())

    def test_uncertain_android_blocks_and_sleeping_is_not_woken(self):
        self.front("Waydroid")
        self.android = "unknown"
        self.quiet(app=True)
        self.assertFalse(self.pf.is_open())
        self.cgroup = None
        self.glib.fire(60)
        self.assertFalse(self.pf.is_open())
        asked, self.cgroup = self.asked, "FROZEN"
        self.clock.t += 1000
        self.glib.fire(60)
        self.assertTrue(self.pf.is_open())
        self.assertEqual(self.asked, asked, "alvó Androidot nem kérdez")

    def test_browser_video_and_mpv_block_by_inhibitor(self):
        for app in ("chromium", "mpv"):
            self.front(app)
            self.quiet(awake=False, app=True)
            self.assertFalse(self.pf.is_open(), app)

    def test_background_music_on_home_starts(self):
        self.app.mpris = types.SimpleNamespace(active=lambda: {
            "playing": True, "bus_name": "org.mpris.MediaPlayer2.chromium.instance1"})
        self.app._toplevel_monitor_wins = [{"id": 1, "app_id": "chromium", "minimized": True}]
        self.quiet(awake=False, home=True)
        self.assertTrue(self.pf.is_open())
        self.pf.on_media()
        self.assertTrue(self.pf.is_open(), "a háttérzene nem tünteti el")

    def test_unknown_window_list_blocks(self):
        self.app._toplevel_monitor_wins = None
        self.quiet(home=True)
        self.assertFalse(self.pf.is_open())

    def test_open_home_panel_blocks(self):
        self.panel = True
        self.quiet(home=True, app=True)
        self.assertFalse(self.pf.is_open())
        self.assertEqual(pf.start_block(self.pf._state()), "home_panel")

    def test_blocking_states_of_the_launcher(self):
        def panel(**kw):
            return types.SimpleNamespace(**dict({"app_running": False, "running": False}, **kw))
        proc = types.SimpleNamespace(poll=lambda: None)
        andr = types.SimpleNamespace(_deleting=True)
        busy = types.SimpleNamespace(is_active=lambda: True)
        cases = [
            ("updates_panel", panel(running=True)), ("updates_panel", panel(app_running=True)),
            ("ask_trial", {"new": "x"}), ("alarm_on", True),
            ("home_board", types.SimpleNamespace(arranging=True)),
            ("power_menu", types.SimpleNamespace(visible=True)), ("android_splash", busy),
            ("app_exit", busy),
            ("settings_frame", types.SimpleNamespace(impl=lambda _k: andr, _clean_proc=None)),
            ("settings_frame", types.SimpleNamespace(impl=lambda _k: None, _clean_proc=proc)),
        ]
        for name, value in cases:
            with self.subTest(name=name, value=value):
                missing = not hasattr(self.app, name)
                old = getattr(self.app, name, None)
                setattr(self.app, name, value)
                self.quiet(home=True)
                self.assertFalse(self.pf.is_open())
                self.assertFalse(self.pf.show_now())
                if missing:
                    delattr(self.app, name)
                else:
                    setattr(self.app, name, old)
                self.quiet(home=False)
        for page in ("first_run", "clean", "ask"):
            self.page = page
            self.quiet(home=True)
            self.assertFalse(self.pf.is_open(), page)
        self.page = "home"
        self.modals.open = True
        self.pf._consider()
        self.assertFalse(self.pf.is_open())
        self.modals.open = False
        self.updating.return_value = True
        self.pf._consider()
        self.assertFalse(self.pf.is_open())
        self.updating.return_value = False
        self.setup_active = True
        self.pf._consider()
        self.assertFalse(self.pf.is_open())
        self.setup_active = False
        self.app._android_op_busy = True            # az Android sima indulása nem akadály
        self.glib.fire(30)
        self.assertTrue(self.pf.is_open(), "az akadály elmúltával elindul")

    def test_first_input_only_closes(self):
        self.front("waydroid.com.google.android.youtube")
        self.quiet(app=True)
        self.quiet(wake=True)
        self.assertTrue(self.pf.is_open())
        self.quiet(wake=False)
        self.assertFalse(self.pf.is_open())
        self.assertEqual(self.marks[-1], False)
        self.assertEqual(self.wakes, 1, "az alvó Android a kilépéssel együtt ébred")
        self.assertEqual(self.app._toplevel_monitor_wins[0]["app_id"], "waydroid.com.google.android.youtube")

    def test_input_during_loading_cancels(self):
        def load(w, h, cancelled):
            self.pf._on_idle("home", False)
            self.assertTrue(cancelled())
            return b"kep"
        self.pf.source.load = load
        self.quiet(home=True)
        self.assertFalse(self.pf.is_open())

    def test_closes_by_itself_and_holds_off(self):
        for reason, setter in (("alarm", lambda: setattr(self.app, "alarm_on", True)),
                               ("question", lambda: setattr(self.modals, "open", True))):
            self.quiet(home=False)
            self.quiet(home=True)
            self.assertTrue(self.pf.is_open(), reason)
            setter()
            self.pf.tick()
            self.assertFalse(self.pf.is_open(), reason)
            self.app.alarm_on = self.modals.open = False
            self.pf._consider()
            self.assertFalse(self.pf.is_open(), "nem ugrik vissza azonnal")

    def test_playback_start_in_front_app_closes(self):
        self.front("waydroid.com.google.android.youtube")
        self.quiet(app=True)
        self.assertTrue(self.pf.is_open())
        self.clock.t += 5
        self.pf.on_audio_event()                    # bemondás: az Android nem szól → marad
        self.assertTrue(self.pf.is_open())
        self.android = "playing"
        self.clock.t += 5
        self.pf.on_audio_event()
        self.assertFalse(self.pf.is_open())

    def test_manual_start_over_playing_app_stays(self):
        self.front("waydroid.com.google.android.youtube")
        self.android = "playing"
        self.m.SETTINGS["photo_frame"]["enabled"] = False
        self.assertTrue(self.pf.show_now())
        self.clock.t += 5
        self.pf.on_audio_event()
        self.assertTrue(self.pf.is_open())
        self.android = "idle"
        self.clock.t += 5
        self.pf.on_audio_event()
        self.android = "playing"
        self.clock.t += 5
        self.pf.on_audio_event()
        self.assertFalse(self.pf.is_open())


class TestAndroidSetupState(unittest.TestCase):
    def test_active_only_while_really_running(self):
        import json

        import android_setup
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            self.assertFalse(android_setup.is_active(p))
            for st, want in (("running", True), ("waiting_net", True), ("stalled", True), ("deleting", True),
                             ("done", False), ("failed", False), ("cancelled", False)):
                with open(p, "w") as f:
                    json.dump({"state": st}, f)
                self.assertEqual(android_setup.is_active(p), want, st)
            with open(p, "w") as f:
                json.dump({"state": "running", "pid": 2 ** 22 + 5}, f)
            self.assertFalse(android_setup.is_active(p), "meghalt letöltő nem tilt örökre")


class TestFirstTouch(unittest.TestCase):
    """A valódi eseménykezelő: minden bemenetet elnyel, és pontosan egyszer lép ki."""

    def setUp(self):
        self.E = types.SimpleNamespace(**{n: n for n in (
            "TOUCH_BEGIN", "TOUCH_END", "TOUCH_CANCEL", "TOUCH_UPDATE", "BUTTON_PRESS",
            "BUTTON_RELEASE", "MOTION_NOTIFY", "KEY_PRESS", "SCROLL")})
        self.timers = []
        ns = _helpers.load_defs("photo_frame_ui.py", ["FrameView", "MOVE_PX", "TOUCH_HOLD_MAX_S", "MOUSE_HOLD_S"], {
            "Gdk": types.SimpleNamespace(EventType=self.E),
            "GLib": types.SimpleNamespace(timeout_add=lambda _ms, fn: self.timers.append(fn))})
        self.now = 50.0
        ns["time"] = types.SimpleNamespace(monotonic=lambda: self.now)
        self.view = ns["FrameView"].__new__(ns["FrameView"])
        self.view.closing, self.view._held, self.view._first_xy = False, False, None
        self.view._by_mouse, self.view._closed_at = False, 50.0
        self.gone = []
        self.view.root = self.view.canvas = types.SimpleNamespace(set_opacity=lambda _v: None)
        self.view.win = types.SimpleNamespace(set_visible=lambda _v: None, destroy=lambda: None)
        self.view.on_gone = lambda: self.gone.append(self.now)
        self.n = 0
        self.view.on_input = self._input

    def _input(self):
        self.n += 1
        self.view.closing = True

    def send(self, kind, x=0, y=0):
        ev = types.SimpleNamespace(get_event_type=lambda: kind, get_position=lambda: (True, x, y))
        return self.view._on_event(types.SimpleNamespace(get_current_event=lambda: ev), None)

    def test_touch_key_and_wheel_close_once_and_are_swallowed(self):
        for kind in ("TOUCH_BEGIN", "KEY_PRESS", "SCROLL", "BUTTON_PRESS"):
            self.view.closing = False
            self.n = 0
            self.assertTrue(self.send(kind))
            self.assertTrue(self.send(kind))
            self.assertEqual(self.n, 1, kind)

    def test_held_until_released(self):
        self.send("TOUCH_BEGIN")
        self.assertTrue(self.view._held)
        self.assertTrue(self.send("TOUCH_UPDATE"))
        self.send("TOUCH_END")
        self.assertFalse(self.view._held)

    def test_window_stays_for_the_waking_click(self):
        self.send("MOTION_NOTIFY", 5, 5)
        self.view._gone()
        self.now += 0.4                             # mozdulat után 0,4 mp-cel kattint
        self.timers.pop()()
        self.assertEqual(self.gone, [], "az ablak még elnyeli a kattintást")
        self.now += 0.4
        self.timers.pop()()
        self.assertEqual(len(self.gone), 1)

    def test_window_stays_until_the_finger_lifts(self):
        self.send("TOUCH_BEGIN")
        self.view._gone()
        self.now += 1
        self.timers.pop()()
        self.assertEqual(self.gone, [])
        self.send("TOUCH_END")
        self.timers.pop()()
        self.assertEqual(len(self.gone), 1)

    def test_mouse_needs_real_movement(self):
        self.send("MOTION_NOTIFY", 100, 100)
        self.send("MOTION_NOTIFY", 102, 101)
        self.assertEqual(self.n, 0)
        self.send("MOTION_NOTIFY", 140, 100)
        self.assertEqual(self.n, 1)


@unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")
class TestAndroidPlayingState(unittest.TestCase):
    """A root segéd valódi Android-oldali szkriptje, élőben felvett dumpsys-mintákkal."""

    LOG = ("  AudioPlaybackConfiguration piid:71 type:android.media.SoundPool state:idle attr:x\n%s"
           "12-22 17:00:05 player piid:95 state:started DeviceId:0\n"
           "12-22 17:00:14 player piid:95 state:paused DeviceId:0")
    LIVE = "  AudioPlaybackConfiguration piid:95 type:android.media.AudioTrack state:started attr:x\n"

    def rc(self, audio, media):
        import re
        import subprocess
        with open(_helpers.ROOT_HELPER, encoding="utf-8") as f:
            body = re.search(r"^android_playing\(\) \{.*?^\}", f.read(), re.S | re.M).group(0)
        script = re.search(r"/system/bin/sh -c '\n(.*?)' \|\| rc=", body, re.S).group(1)
        fake = 'dumpsys() { if [ "$1" = audio ]; then printf "%s" "$AUD"; else printf "%s" "$MED"; fi; }\n'
        r = subprocess.run([_helpers.find_bash(), "-c", fake + script], capture_output=True, timeout=30,
                           env=dict(os.environ, AUD=audio, MED=media))
        return {0: "playing", 7: "idle"}.get(r.returncode, "unknown")

    def test_only_live_players_count(self):
        stopped = "state=PlaybackState {state=1, position=9160}"
        self.assertEqual(self.rc(self.LOG % "", stopped), "idle", "a napló régi sora nem lejátszás")
        self.assertEqual(self.rc(self.LOG % "", "state=PlaybackState {state=2, position=1}"), "idle")
        self.assertEqual(self.rc(self.LOG % self.LIVE, stopped), "playing")
        self.assertEqual(self.rc(self.LOG % "", "state=PlaybackState {state=3, position=1}"), "playing")
        self.assertEqual(self.rc(self.LOG % "", "state=PlaybackState {state=6, position=1}"), "playing")
        self.assertEqual(self.rc("", stopped), "unknown")
        self.assertEqual(self.rc(self.LOG % "", ""), "unknown")


class TestSwallowedGesture(unittest.TestCase):
    def test_marker(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x", "photo-frame")
            self.assertFalse(waybar_nav.frame_swallows_touch(p))
            waybar_nav.write_frame_state(True, p)
            self.assertTrue(waybar_nav.frame_swallows_touch(p, now=9e12))
            waybar_nav.write_frame_state(False, p)
            t = os.stat(p).st_mtime
            self.assertTrue(waybar_nav.frame_swallows_touch(p, now=t + 0.5))
            self.assertFalse(waybar_nav.frame_swallows_touch(p, now=t + 5))

    def test_edge_swipe_that_closed_the_frame_does_nothing(self):
        import nav
        with mock.patch.object(nav.pth_waybar_nav, "frame_swallows_touch", return_value=True), \
                mock.patch.object(nav, "_log_ev"), \
                mock.patch.object(nav, "edge_gesture") as edge, mock.patch.object(nav, "go_back") as back:
            self.assertEqual(nav.main(["nav.py", "edge-bottom"]), 0)
            self.assertEqual(nav.main(["nav.py", "back", "--source", "gesture-left"]), 0)
            edge.assert_not_called()
            back.assert_not_called()
            back.return_value = 0
            nav.main(["nav.py", "back", "--source", "waybar"])
            back.assert_called_once()


if __name__ == "__main__":
    sys.exit(unittest.main())
