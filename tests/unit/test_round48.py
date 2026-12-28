"""48. kör: egy külső átvizsgálás megerősített hibái."""
import ast
import contextlib
import datetime
import email.message
import io
import json
import os
import signal
import sys
import tempfile
import threading
import types
import unittest
import urllib.request
import urllib.response
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helpers  # noqa: E402  # elsőként: saját HOME
import _fake_gtk  # noqa: E402
import app_icons  # noqa: E402
import ha_client  # noqa: E402
import mpris  # noqa: E402
import osk_proxy  # noqa: E402
import test_settings_back  # noqa: E402
import window_pairs  # noqa: E402
from test_round5_threading import _load_class_methods  # noqa: E402

try:
    import widget_scene
except (ImportError, ValueError):          # nincs cairo vagy GTK (Windows)
    widget_scene = None
try:
    from PIL import Image
except ImportError:
    Image = None


def launcher_const(name):
    """A launcher egy állandója a forrásból (osztályszintű is)."""
    with open(os.path.join(_helpers.SRC, "launcher.py"), encoding="utf-8") as f:
        for node in ast.walk(ast.parse(f.read())):
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name:
                return ast.literal_eval(node.value)
    raise AssertionError(name)


class SettingsCase(test_settings_back.SettingsBack):
    """A valódi Beállítások ál-GTK-val; a billentyűzet kérései a `self.osk` listába kerülnek."""

    def setUp(self):
        super().setUp()
        self.osk = []
        self.f.m.set_osk_visible = self.osk.append
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PTH_TEST", None)


for _name in [n for n in dir(test_settings_back.SettingsBack) if n.startswith("test_")]:      # a saját próbái a saját fájljában futnak
    setattr(SettingsCase, _name, None)


# ------------------------------------------------------------------ 1. kiemelőszín
class AccentClass(unittest.TestCase):
    def test_the_home_window_keeps_what_others_put_on_it(self):
        with _fake_gtk.loaded("home_panel", "ds") as (_loop, mods):
            p = mods["home_panel"].HomePanel.__new__(mods["home_panel"].HomePanel)
            p.win = _fake_gtk.Widget(css_classes=["ds", "ds-dark", "ds-hp-win", "no-anim", "accent-cobalt"])
            p.x_icon, p.pages, p.room, p.detail, p._write_button = mock.Mock(), {}, None, None, mock.Mock()
            p.set_theme("light")
            self.assertEqual(set(p.win.get_css_classes()), {"ds", "ds-light", "ds-hp-win", "no-anim", "accent-cobalt"})

    def test_one_accent_at_a_time(self):
        with _fake_gtk.loaded("ds") as (_loop, mods):
            w = _fake_gtk.Widget(css_classes=["ds", "accent-mono"])
            for key in ("cobalt", "cobalt", "plum"):
                mods["ds"].set_accent_class(w, key)
            self.assertEqual(w.get_css_classes(), ["ds", "accent-plum"])

    def test_nobody_overwrites_a_class_list(self):
        for path in Path(_helpers.SRC).glob("*.py"):
            self.assertNotIn(".set_css_classes(", path.read_text(encoding="utf-8"), path.name)


# ------------------------------------------------------------------ 2. első indítás
class FirstRunPassword(unittest.TestCase):
    def test_a_picked_network_is_ready_to_type(self):
        env = {k: v for k, v in os.environ.items() if k != "PTH_TEST"}
        with _fake_gtk.loaded("first_run", "ds") as (loop, mods), mock.patch.dict(os.environ, env, clear=True):
            osk, joined = [], []
            m = types.SimpleNamespace(SETTINGS={}, set_osk_visible=osk.append, run=lambda *_a: (0, "", ""),
                                      wifi_connect_async=lambda ssid, pw, done, _t: joined.append((ssid, pw, done)))
            w = mods["first_run"].FirstRunWizard(types.SimpleNamespace(), m)
            w.steps = [("wifi", "WiFi"), ("location", "Hely")]
            w._build_rail_items()
            w._render_step()
            loop.background()
            entry = w.fr_pw_entry
            self.assertFalse(entry.get_can_focus(), "magától nem kap fókuszt")
            w._fr_wifi_pick("Minta", True)
            self.assertTrue(entry.has_focus())
            self.assertEqual(osk, [True])
            w._fr_pw_cancel()
            self.assertEqual((entry.has_focus(), entry.get_can_focus(), osk[-1]), (False, False, False))
            w._fr_wifi_pick("Minta", True)
            entry.set_text("titkos")
            w._fr_pw_submit()
            self.assertEqual(joined[0][:2], ("Minta", "titkos"))
            joined[0][2](0, "", "")
            self.assertEqual((entry.has_focus(), entry.get_can_focus(), entry.get_text(), osk[-1]), (False, False, "", False))


# ------------------------------------------------------------------ 3. időzítő
class Clocks:
    """A gép két órája: a valódi (átállítható) és az indulás óta járó."""

    def __init__(self, wall=1_800_000_000.0, mono=50.0):
        self.wall, self.mono = wall, mono

    def go(self, seconds):
        self.wall += seconds
        self.mono += seconds


class TimerClock(unittest.TestCase):
    NAMES = ("_timer_start", "_timer_add", "_timer_show", "_timer_stop", "_timer_persist", "_timer_restore", "_timer_tell", "_tick")

    def app(self, clocks, cfg=None, boot="a"):
        fake_time = types.SimpleNamespace(monotonic=lambda: clocks.mono, time=lambda: clocks.wall)
        now = lambda: datetime.datetime.fromtimestamp(clocks.wall).astimezone()  # noqa: E731
        with open(os.path.join(_helpers.SRC, "launcher.py"), encoding="utf-8") as f:
            src = f.read()
        names = [n for n in self.NAMES if f"def {n}(" in src]
        meth = _load_class_methods("launcher.py", "Launcher", names, extra_globals={
            "now": now, "hm": lambda d: d.strftime("%H:%M"), "datetime": datetime, "math": __import__("math"), "time": fake_time,
            "save_json": lambda _p, data: self.saved.append(json.loads(json.dumps(data))), "STATE_PATH": "", "HONAPOK": [""] * 12,
            "NAPOK": [""] * 7, "pth_countdown": __import__("countdown")})
        self.saved = []
        a = types.SimpleNamespace(timer_end=None, timer_len=0, cfg=cfg if cfg is not None else {}, t_title=mock.Mock(), t_left=mock.Mock(),
                                  tstack=mock.Mock(), _pace=mock.Mock(), _sync_timer_card=mock.Mock(), home_board=None,
                                  backdrop=mock.Mock(), _last_tleft=None, _alarm_start=mock.Mock())
        with contextlib.suppress(ImportError):
            import countdown
            a.countdown = countdown.Countdown(wall=lambda: clocks.wall, mono=lambda: clocks.mono, boot=boot)
        for n in names:
            setattr(a, n, types.MethodType(meth[n], a))
        return a

    def ready_at(self, a, clocks, seconds):
        """A felirat a valódi idő szerint `seconds` múlvára mondja a végét."""
        want = datetime.datetime.fromtimestamp(clocks.wall + seconds).strftime("%H:%M")
        self.assertTrue(a.t_title.set_label.call_args.args[0].endswith(f"kész {want}"), a.t_title.set_label.call_args)

    def test_the_clock_may_jump_while_it_runs(self):
        for jump in (9 * 3600, -9 * 3600):
            with self.subTest(jump=jump):
                c = Clocks()
                a = self.app(c)
                a._timer_start(600)
                c.go(60)
                c.wall += jump                       # a hálózatról beállt az óra
                a._tick()
                a._alarm_start.assert_not_called()
                self.assertEqual(a._last_tleft, "9:00")
                self.ready_at(a, c, 540)
                self.assertAlmostEqual(self.saved[-1]["timer"]["end"], c.wall + 540, delta=1)
                a._timer_add(300)
                self.ready_at(a, c, 840)
                c.go(839)
                a._tick()
                a._alarm_start.assert_not_called()
                c.go(1)
                a._tick()
                a._alarm_start.assert_called_once_with()

    def test_a_restarted_launcher_goes_on(self):
        c = Clocks()
        a = self.app(c)
        a._timer_start(600)
        cfg = self.saved[-1]
        c.go(120)
        c.wall += 5 * 3600                           # épp az újraindulás alatt állt át
        b = self.app(c, cfg)
        b._timer_restore()
        b._tick()
        self.assertEqual(b._last_tleft, "8:00")
        self.ready_at(b, c, 480)

    def test_after_a_power_cut_the_real_time_counts(self):
        c = Clocks()
        a = self.app(c)
        a._timer_start(600)
        cfg = self.saved[-1]
        for late, left in ((180, "7:00"), (10 * 3600, None)):
            with self.subTest(late=late):
                boot = Clocks(c.wall + 60, 20.0)     # az óra még a kikapcsolás idejénél jár
                b = self.app(boot, json.loads(json.dumps(cfg)), boot="b")
                b._timer_restore()
                b._tick()
                self.assertEqual(b._last_tleft, "9:00")
                boot.wall = c.wall + late            # beállt
                b._tick()
                self.assertEqual(b._last_tleft, left)
                b._alarm_start.assert_not_called()
                self.assertEqual("timer" in b.cfg, left is not None, "a rég lejárt csendben eltűnik")

    def test_what_expired_during_the_restart_still_rings(self):
        for age, rings in ((60, True), (700, False)):
            c = Clocks()
            self.app(c)._timer_start(60)
            cfg = self.saved[-1]
            c.go(60 + age)
            b = self.app(c, cfg)
            b._timer_restore()
            self.assertEqual(b._alarm_start.called, rings, age)
        for bad in ({}, {"end": "x", "len": 1}, {"end": True, "len": 1}, {"end": float("inf"), "len": 1}, {"end": 9e9, "len": 1.5}, []):
            b = self.app(Clocks(), {"timer": bad})
            b._timer_restore()
            self.assertNotIn("timer", b.cfg)


# ------------------------------------------------------------------ 4. a látszó lap színei
class ThemeReachesThePage(SettingsCase):
    def test_stars_follow_the_theme(self):
        self.goto("szolgaltatasok", "ha", "ha_eszkozok")
        pages, design = self.ha_pages(), sys.modules["design"]
        row = sys.modules["settings_ha"]._DeviceRow(pages)
        row.bind(pages._items["light.a"])
        pages._bound.add(row)
        for theme in ("light", "dark", "light"):
            self.f.set_theme(theme)
            self.assertEqual(row.star.color, design.icon_colors(theme)[0], theme)

    def test_a_hidden_page_is_left_alone(self):
        self.goto("szolgaltatasok", "ha", "ha_eszkozok")
        self.app.stack.get_visible_child_name = lambda: "home"
        with mock.patch.object(self.f, "repaint_page") as repaint:
            self.f.set_theme("light")
        repaint.assert_not_called()


# ------------------------------------------------------------------ 5. billentyűzet-parancsok
class OskCommands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.told = []
        for p in (mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp.name}), mock.patch.object(signal, "SIGUSR1", 10, create=True),
                  mock.patch.object(osk_proxy.os, "kill", lambda _pid, sig: self.told.append(sig) if sig else None)):
            p.start()
            self.addCleanup(p.stop)
        os.makedirs(osk_proxy._rt_dir(), exist_ok=True)
        Path(osk_proxy.osk_pid_path()).write_text("4242", encoding="utf-8")

    def test_two_quick_commands_both_arrive(self):
        self.assertTrue(osk_proxy.send_osk_ctl("panel"))
        self.assertTrue(osk_proxy.send_osk_ctl("toggle", at=12.5))
        rows = Path(osk_proxy.osk_ctl_path()).read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(r)["cmd"] for r in rows], ["panel", "toggle"])
        self.assertEqual(osk_proxy.take_osk_ctl(), [{"cmd": "panel"}, {"cmd": "toggle", "at": 12.5}])
        self.assertEqual(osk_proxy.take_osk_ctl(), [], "mindegyik csak egyszer")
        self.assertEqual(self.told, [10, 10])

    def test_a_broken_line_does_not_hide_the_rest(self):
        Path(osk_proxy.osk_ctl_path()).write_text('{"cmd": \n[1]\n{"cmd": "hide"}\n', encoding="utf-8")
        self.assertEqual(osk_proxy.take_osk_ctl(), [{"cmd": "hide"}])

    @unittest.skipUnless(getattr(osk_proxy, "fcntl", None), "fájlzár csak Linuxon")
    def test_parallel_senders_lose_nothing(self):
        got, stop, ok = [], threading.Event(), []

        def read():
            while not stop.is_set():
                got.extend(osk_proxy.take_osk_ctl())
            got.extend(osk_proxy.take_osk_ctl())

        def send(who):
            ok.extend(osk_proxy.send_osk_ctl("show", who=who, n=n) for n in range(60))
        reader = threading.Thread(target=read)
        senders = [threading.Thread(target=send, args=(who,)) for who in range(8)]
        for t in (reader, *senders):
            t.start()
        for t in senders:
            t.join()
        stop.set()
        reader.join()
        self.assertEqual((len(ok), all(ok), len(got)), (480, True, 480))
        for who in range(8):
            self.assertEqual([m["n"] for m in got if m["who"] == who], list(range(60)), "küldési sorrendben")
        self.assertEqual(os.stat(osk_proxy.osk_ctl_path()).st_mode & 0o777, 0o600)


# ------------------------------------------------------------------ 6. fókusz visszalépéskor
class BackDropsFocus(SettingsCase):
    def test_password_and_token_fields_let_go(self):
        net, svc = self.impl("halozat"), self.impl("szolgaltatasok")
        for path, sub, field, opens in (
                ("halozat/wifi", "jelszo", net.pw_entry, lambda: net._open_password("Béta-net")),
                ("szolgaltatasok/smb", "smb_jelszo", svc.smb_entry, lambda: svc._smb_ask(changing=True)),
                ("szolgaltatasok/bemondasok", "token", svc.tok_entry, lambda: self.f.push("token"))):
            with self.subTest(page=sub):
                self.f.open(path)
                self.loop.background()
                self.assertFalse(field.get_can_focus(), "magától nem aktív")
                opens()
                if sub == "token":                       # ezt a felhasználó koppintása nyitja
                    self.mods["ds"].arm_entry(field, self.osk.append)
                self.assertTrue(field.has_focus())
                self.assertIs(self.osk[-1], True)
                field.set_text("titok")
                self.f.back()
                self.assertEqual((field.has_focus(), field.get_can_focus(), field.get_text()), (False, False, ""))
                self.assertIs(self.osk[-1], False)
                self.osk.clear()
                self.f.set_theme("light" if self.f.theme != "light" else "dark")
                self.f.paint_icons()
                self.loop.idle()
                self.assertEqual((self.osk, field.has_focus()), ([], False), "téma és szín nem hozza vissza")


# ------------------------------------------------------------------ 7. borítókép
@unittest.skipIf(Image is None, "nincs PIL")
class Cover(unittest.TestCase):
    def png(self, size=(40, 20), mode="RGB"):
        buf = io.BytesIO()
        Image.new(mode, size).save(buf, "PNG")
        return buf.getvalue()

    def fetch(self, to):
        """Egy nyilvános https cím `to`-ra irányít; visszaad: (a kép megjött-e, milyen címeket ért el)."""
        seen = []

        def reply(_handler, req):
            seen.append(req.full_url)
            head = email.message.Message()
            first = len(seen) == 1
            if first:
                head["Location"] = to
            r = urllib.response.addinfourl(io.BytesIO(b"" if first else self.png()), head, req.full_url, 302 if first else 200)
            r.msg = "OK"
            return r
        info = [(2, 1, 6, "", ("93.184.216.34", 443))]
        with mock.patch.object(urllib.request.HTTPSHandler, "https_open", reply), \
                mock.patch.object(urllib.request.HTTPHandler, "http_open", reply), \
                mock.patch.object(app_icons.socket, "getaddrinfo", lambda *_a, **_k: info):
            return mpris.load_cover("https://kep.example/a.png", 8) is not None, seen

    def test_a_redirect_is_checked_again(self):
        ok, seen = self.fetch("https://masik.example/b.png")
        self.assertEqual((ok, len(seen)), (True, 2))
        for bad in ("http://127.0.0.1/a.png", "https://192.168.0.9/a.png", "http://masik.example/b.png", "file:///etc/hostname"):
            ok, seen = self.fetch(bad)
            self.assertEqual((ok, len(seen)), (False, 1), bad)

    def test_a_huge_picture_is_not_unpacked(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "a.png")
            p.write_bytes(self.png((5000, 4000), "1"))
            with mock.patch.object(Image.Image, "convert", side_effect=AssertionError("kibontotta")):
                self.assertIsNone(mpris.load_cover(p.as_uri(), 8))
            p.write_bytes(self.png((4000, 3000), "1"))
            self.assertEqual(len(mpris.load_cover(p.as_uri(), 8)), 8 * 8 * 3)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "nincs nevesített cső")
    def test_a_pipe_does_not_block(self):
        with tempfile.TemporaryDirectory() as d:
            p, out = Path(d, "a.png"), []
            os.mkfifo(p)
            t = threading.Thread(target=lambda: out.append(mpris.load_cover(p.as_uri(), 8)), daemon=True)
            t.start()
            t.join(3)
            self.assertEqual(out, [None])

    def test_a_broken_picture_is_just_no_cover(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "a.png")
            data = self.png((300, 300))
            for bad in (data[:60], data[:-30], data[:30] + b"\xff" * 40):
                p.write_bytes(bad)
                self.assertIsNone(mpris.load_cover(p.as_uri(), 8))
            p.write_bytes(data)
            for err in (IndexError, OverflowError, EOFError, MemoryError):
                with mock.patch.object(Image, "open", side_effect=err):
                    self.assertIsNone(mpris.load_cover(p.as_uri(), 8), err)


# ------------------------------------------------------------------ 8. videokártya nélkül
@unittest.skipIf(widget_scene is None, "nincs GTK 4")
class NoGpu(unittest.TestCase):
    def test_a_failed_context_is_not_a_gpu(self):
        told = threading.Event()
        with mock.patch.object(widget_scene.Studio, "_share_context", lambda *_a: ("ctx", (1, 2))), \
                mock.patch.object(widget_scene, "_Gl", side_effect=RuntimeError("EGL 0x3009")):
            s = widget_scene.Studio(None, lambda *_a, **_k: told.set())
            self.assertTrue(told.wait(3))
        self.assertFalse(s.gpu)
        with mock.patch.object(s, "request") as ask:
            s.warm([types.SimpleNamespace(name="a")])
        ask.assert_not_called()
        s.stop()


# ------------------------------------------------------------------ 9. HA-kapcsolat
class HaListeners(unittest.TestCase):
    def setUp(self):
        self.queue, self.got = [], []
        self.ha = ha_client.HomeAssistant(dispatch=self.queue.append, log=self.fail, token_file=os.devnull + "-nincs")
        self.ha._core = self.core = object()
        self.ha.add_listener(lambda *a: self.got.append(a))

    def test_a_replaced_connection_says_nothing(self):
        info = {"key": "a", "name": "A", "reason": "timeout"}
        self.ha.failed(object(), info)
        self.assertEqual(self.queue, [])
        self.ha.failed(self.core, info)
        self.queue.pop()()
        self.assertEqual(self.got, [("failed", info)])
        self.ha.failed(self.core, info)
        self.ha._core = object()                 # mire a fő szál sorra kerül, már másik kapcsolat él
        self.queue.pop()()
        self.assertEqual(len(self.got), 1)

    def test_the_list_is_under_the_lock(self):
        for change in (lambda: self.ha.add_listener(print), lambda: self.ha.remove_listener(print),
                       lambda: self.ha.failed(self.core, {"reason": "x"}), lambda: self.ha._tell("snapshot", {})):
            with self.ha._lock:
                t = threading.Thread(target=change, daemon=True)
                t.start()
                t.join(0.1)
                self.assertTrue(t.is_alive(), "megvárja a zárat")
            t.join(3)
            self.assertFalse(t.is_alive())


# ------------------------------------------------------------------ 10. takarékosság
class Pairs(unittest.TestCase):
    def test_the_file_is_read_only_when_it_changed(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "window-pairs.json")
            self.assertEqual(window_pairs.load_pairs(path), [])
            with mock.patch.object(window_pairs.json, "load", side_effect=json.load) as read:
                window_pairs.save_pairs([{"id": "a", "left": {"app_id": "x"}}], path)
                for _ in range(5):
                    got = window_pairs.load_pairs(path)
                self.assertEqual(read.call_count, 1)
                got[0]["left"]["app_id"] = "elrontva"
                self.assertEqual(window_pairs.load_pairs(path)[0]["left"]["app_id"], "x", "mindenki saját példányt kap")
                window_pairs.save_pairs([{"id": "b"}], path)
                self.assertEqual([p["id"] for p in window_pairs.load_pairs(path)], ["b"])
                self.assertEqual(read.call_count, 2)
            os.remove(path)
            self.assertEqual(window_pairs.load_pairs(path), [])


class IconStores(unittest.TestCase):
    def test_textures_have_a_limit(self):
        with _fake_gtk.loaded("ds") as (_loop, mods):
            ds = mods["ds"]
            with mock.patch.object(ds.Gdk.Texture, "new_from_bytes", side_effect=lambda _b: object(), create=True) as made:
                first = ds.icon_texture("star", "#000000", 24)
                icon = ds.Icon("star")
                icon.set_color("#123456")
                for i in range(3000):
                    ds.icon_texture("star", f"#{i:06x}", 25)
                    ds.icon_texture("star", "#000000", 24)
                self.assertIs(ds.icon_texture("star", "#000000", 24), first, "ami használatban van, az marad")
                n = made.call_count
                icon.set_color("#123456")
                self.assertEqual(made.call_count, n, "a kint lévő ikon nem töltődik újra")
                info = ds.icon_texture.cache_info()
                self.assertLessEqual(info.currsize, 1000)

    @unittest.skipIf(Image is None, "nincs PIL")
    def test_rendered_icons_have_a_limit(self):
        buf = io.BytesIO()
        Image.new("RGBA", (96, 96), (200, 30, 30, 255)).save(buf, "PNG")
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(app_icons._RENDERED_MEM, clear=True), \
                mock.patch.object(app_icons, "RENDERED_MAX", 3, create=True), \
                mock.patch.object(app_icons, "RENDERED_FILES_MAX", 5, create=True):
            def ask(key):
                path, _kind = app_icons.prepare_dock_icon_bytes(buf.getvalue(), key, 48, cache_root=d)
                self.assertTrue(os.path.isfile(path), key)
                return path
            keep = ask("látszó")
            for i in range(12):
                os.utime(ask(f"régi {i}"), (1000 + i, 1000 + i))
                self.assertEqual(ask("látszó"), keep)
            self.assertLessEqual(len(app_icons._RENDERED_MEM), 3)
            self.assertLessEqual(len(os.listdir(os.path.join(d, "rendered"))), 5)
            with mock.patch.object(app_icons, "composite_dock_icon", side_effect=AssertionError("újra elkészítette")):
                self.assertEqual(ask("látszó"), keep)


# ------------------------------------------------------------------ a 46-os körben leállított lekérdezések
class Machine:
    """Időzítők egy képzelt órával: `run(mp)` alatt mind a maga idejében fut le."""

    def __init__(self):
        self.t, self.n, self.live = 1000.0, 0, {}

    def monotonic(self):
        return self.t

    def timeout_add(self, ms, fn, *_a):
        self.n += 1
        self.live[self.n] = [self.t + ms / 1000, ms / 1000, fn]
        return self.n

    def timeout_add_seconds(self, s, fn):
        return self.timeout_add(s * 1000, fn)

    def source_remove(self, src):
        del self.live[src]

    def idle_add(self, fn, *args):
        self.timeout_add(0, lambda: fn(*args))

    def run(self, seconds):
        end = self.t + seconds
        while True:
            src = min(self.live, key=lambda i: self.live[i][0], default=None)
            if src is None or self.live[src][0] > end:
                break
            self.t, every, fn = self.live[src]
            again = fn()
            if src in self.live:
                if again:
                    self.live[src][0] += every
                else:
                    del self.live[src]
        self.t = end


class CoveredPolls(unittest.TestCase):
    NAMES = ["_pace", "_tick_needed", "_framed", "_home_hidden", "_beat", "_poll_late", "_poll_now", "_poll_power"]

    def app(self, fan="auto"):
        self.m = Machine()
        self.calls, self.power = {"status": 0, "vnc": 0}, []
        with open(os.path.join(_helpers.SRC, "launcher.py"), encoding="utf-8") as f:
            polls = next(ast.literal_eval(n.value) for n in ast.walk(ast.parse(f.read()))
                         if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "POLLS")
        meth = _load_class_methods("launcher.py", "Launcher", self.NAMES, extra_globals={
            "GLib": self.m, "time": self.m, "POLL_AFTER_MS": launcher_const("POLL_AFTER_MS"), "read_int": lambda _p: 45000,
            "fan_is_manual": lambda cfg=None: isinstance((cfg or {}).get("fan"), int),
            "FAN_SAFE_TEMP": 80, "ROOT_HELPER": "segéd", "VCG_ROOT": "v", "run_async": lambda cmd, *_a: self.power.append(cmd)})
        board = types.SimpleNamespace(on=False, alive=False)
        board.covered = lambda: board.on
        a = types.SimpleNamespace(home_board=board, photo_frame=None, timer_end=None, alarm_on=False, cfg={"fan": fan}, _polls=None,
                                  _tick_src=0, _tick=lambda: None, _last_status_poll=0.0, _last_power_poll=0.0, _last_vnc_poll=0.0,
                                  _fan_busy=False, _fan_cur=None, _fan_queued=None, _fan_auto_fails=0, _fan_auto_retry_at=0.0,
                                  POLLS=polls, HOME_POWER_POLL_S=launcher_const("HOME_POWER_POLL_S"), _vcg_prefix="v", _clk_static_cfg=None,
                                  stack=types.SimpleNamespace(get_visible_child_name=lambda: "home"), _fan_set=mock.Mock())

        def count(name):
            def poll(force=False):
                self.calls[name] += 1
                setattr(a, f"_last_{name}_poll", self.m.t)
                return True
            return poll
        a._poll_status, a._poll_vnc = count("status"), count("vnc")
        for n in self.NAMES:
            setattr(a, n, types.MethodType(meth[n], a))
        a._pace(start=True)
        self.m.run(60)
        return a

    def taken(self):
        out = {**self.calls, "power": len(self.power)}
        self.calls.update(status=0, vnc=0)
        self.power.clear()
        return out

    def test_nothing_runs_under_an_app_or_the_frame_and_one_refresh_after(self):
        for cover in ("app", "képkeret"):
            with self.subTest(cover=cover):
                a = self.app()
                self.assertEqual(self.taken(), {"status": 6, "vnc": 12, "power": 1})
                a.home_board.on = cover == "app"
                a.photo_frame = types.SimpleNamespace(is_open=lambda: True) if cover == "képkeret" else None
                a._pace()
                self.m.run(600)
                self.assertEqual(self.taken(), {"status": 0, "vnc": 0, "power": 0})
                self.assertEqual(len(self.m.live), int(cover == "képkeret"), "a képkeret órája jár, más nem")
                a.home_board.on, a.photo_frame = False, None
                a._pace()
                self.m.run(2)
                self.assertEqual(self.taken(), {"status": 1, "vnc": 1, "power": 1})

    def test_a_short_cover_asks_nothing_again(self):
        a = self.app()
        self.taken()
        a.home_board.on = True
        a._pace()
        self.m.run(1)
        a.home_board.on = False
        a._pace()
        self.m.run(1)
        self.assertEqual(self.taken(), {"status": 0, "vnc": 0, "power": 1}, "csak ami közben elavult")


if __name__ == "__main__":
    unittest.main()
