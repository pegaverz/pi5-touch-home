"""5. kör unit tesztek: szálbiztonság, hangerő-versenyhelyzet és főszál-tehermentesítés.

Lefedett találatok: M2, M3, M6, KO3, KO4, KO11, U3, U4.
GTK / gi nélkül is futtatható.
"""
import ast
import os
import socket
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import _helpers

SRC_DIR = _helpers.SRC

import app_switcher  # noqa: E402
import display_brightness as db  # noqa: E402
import mpris  # noqa: E402
import speaker  # noqa: E402


def _load_class_methods(rel_path, class_name, method_names, extra_globals=None):
    """Kinyeri egy GTK-t importáló modul adott osztályának metódusait gi nélkül futtathatóként."""
    full = os.path.join(SRC_DIR, rel_path)
    with open(full, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src, filename=full)
    cls_node = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            cls_node = node
            break
    assert cls_node is not None, f"{class_name} nem található itt: {rel_path}"
    want = set(method_names)
    fns = [n for n in cls_node.body if isinstance(n, ast.FunctionDef) and n.name in want]
    assert len(fns) == len(want), f"Hiányzó metódusok: {want - {n.name for n in fns}}"
    mod = ast.Module(body=fns, type_ignores=[])
    ast.fix_missing_locations(mod)
    ns = dict(extra_globals or {})
    exec(compile(mod, full, "exec"), ns)  # noqa: S102  # AST-ből kiemelt szimulált metódusok futtatása tesztben
    return {name: ns[name] for name in method_names}


class TestM2SettingsHomeAndroidThreadSafety(unittest.TestCase):
    """M2: _fill_android() a főszálon olvassa az ed_pkg widgetet és SETTINGS-et."""

    def test_background_thread_never_reads_gtk_widget(self):
        main_tid = threading.get_ident()
        read_tids = []
        idle_calls = []
        done = threading.Event()

        class FakeEntry:
            def get_text(self):
                read_tids.append(threading.get_ident())
                return "com.example.kept"

        class FakeAppInfo:
            @staticmethod
            def get_all():
                return []

        class FakeGio:
            AppInfo = FakeAppInfo

        class FakeGLib:
            @staticmethod
            def idle_add(fn, *args):
                idle_calls.append((threading.get_ident(), fn, args))
                done.set()
                return 1

        class FakeDS:
            @staticmethod
            def clear_box(_b):
                pass

            class Row:
                def __init__(self, *_a, **_kw):
                    self.widget = object()

        class FakeAndroid:
            HIDDEN_INTERNAL_PACKAGES = set()
            DEFAULT_DISABLED_MAP = {"com.example.disabled": "x", "com.example.kept": "y"}

            @staticmethod
            def display_name_for(pkg, fallback):
                return fallback or pkg

            @staticmethod
            def list_installed_apps(query_waydroid=False):
                return [
                    {"package": "com.example.ok", "name": "OkApp"},
                    {"package": "com.example.disabled", "name": "DisApp"},
                    {"package": "com.example.kept", "name": "KeptApp"},
                    {"package": "com.example.override", "name": "OverApp"},
                ]

        methods = _load_class_methods(
            "settings_home.py",
            "HomeCategory",
            ("_collect_android", "_fill_android"),
            {
                "Gio": FakeGio,
                "GLib": FakeGLib,
                "ds": FakeDS,
                "pth_android": FakeAndroid,
                "threading": threading,
            },
        )

        class DummyPage:
            def __init__(self):
                self.and_plate = []
                self.and_pkg_cell = object()
                self.ed_pkg = FakeEntry()
                self.m = types.SimpleNamespace(
                    SETTINGS={"android": {"keep_enabled_apps": ["com.example.override"]}}
                )

            def _show_android(self, items):
                return False

        DummyPage._collect_android = methods["_collect_android"]
        DummyPage._fill_android = methods["_fill_android"]

        page = DummyPage()
        page._fill_android()
        self.assertTrue(done.wait(timeout=3.0), "A háttérszál nem hívta meg a GLib.idle_add-ot")
        self.assertEqual(read_tids, [main_tid], "ed_pkg.get_text() csak a főszálon hívható")
        self.assertEqual(len(idle_calls), 1)
        items = idle_calls[0][2][0]
        self.assertIn("com.example.ok", items)
        self.assertIn("com.example.kept", items)
        self.assertIn("com.example.override", items)
        self.assertNotIn("com.example.disabled", items)


class TestM3SsdSnapshotThreadSafety(unittest.TestCase):
    """M3: az SSD-lekérdezés a háttérben nem ír self.disk / self.cfg / STATE_PATH-ot."""

    @_helpers.posix_only("os.statvfs")
    def test_ssd_snapshot_and_apply_on_main_thread(self):
        main_tid = threading.get_ident()
        save_calls = []

        def fake_save_json(path, data):
            save_calls.append((threading.get_ident(), path, dict(data)))

        def fake_ssd_temp(_d, probe_cfg):
            probe_cfg["smart_type"] = "sat"
            return 41

        launcher_methods = _load_class_methods(
            "launcher.py",
            "Launcher",
            ("_ssd_collect_snapshot", "_ssd_apply_snapshot", "_ssd_collect_text"),
            {
                "os": os,
                "root_disk": lambda: "sda",
                "run": lambda cmd, t=5: (0, "Samsung 256G usb", ""),
                "usb_link": lambda d: (5000, "uas"),
                "usb_text": lambda spd, drv: f"USB {spd} ({drv})",
                "usb_where": lambda d: (["USB 3.0 port"], False),
                "ssd_temp": fake_ssd_temp,
                "save_json": fake_save_json,
                "STATE_PATH": "/tmp/state.json",
                "num": lambda v, d=1: str(int(v)) if d == 0 else str(v),
            },
        )

        idle_cbs = []
        done = threading.Event()

        class FakeGLib:
            @staticmethod
            def idle_add(fn, *args):
                idle_cbs.append((fn, args))
                done.set()
                return 1

        sys_methods = _load_class_methods(
            "settings_system.py",
            "SystemCategory",
            ("_ssd_read",),
            {"GLib": FakeGLib, "threading": threading},
        )

        class FakeApp:
            def __init__(self):
                self.disk = None
                self.cfg = {}

        FakeApp._ssd_collect_snapshot = launcher_methods["_ssd_collect_snapshot"]
        FakeApp._ssd_apply_snapshot = launcher_methods["_ssd_apply_snapshot"]

        labels = []

        class FakeSysPage:
            def __init__(self, app):
                self.app = app
                self.ssd_lbl = types.SimpleNamespace(set_label=lambda s: labels.append(s))

        FakeSysPage._ssd_read = sys_methods["_ssd_read"]

        app = FakeApp()
        page = FakeSysPage(app)
        with mock.patch.dict(os.environ, {"HOME": "/tmp"}):
            page._ssd_read()
            self.assertTrue(done.wait(timeout=3.0))

        # Amíg a GLib.idle_add nem futott le a főszálon, semmi nem íródhatott át
        self.assertIsNone(app.disk)
        self.assertEqual(app.cfg, {})
        self.assertEqual(save_calls, [])

        # Főszálon lefut az idle callback
        fn, args = idle_cbs[0]
        self.assertFalse(fn(*args))
        self.assertEqual(app.disk, "sda")
        self.assertEqual(app.cfg.get("smart_type"), "sat")
        self.assertEqual(len(save_calls), 1)
        self.assertEqual(save_calls[0][0], main_tid)
        self.assertEqual(len(labels), 1)
        self.assertIn("41 °C", labels[0])


class TestU4BootAndSpeedSafety(unittest.TestCase):
    """U4: _boot_read nem hív impl()-t háttérszálról, _speed_done bírja a dev is None esetet."""

    def test_boot_read_only_calls_impl_on_main_thread(self):
        main_tid = threading.get_ident()
        impl_tids = []
        idle_calls = []
        done = threading.Event()

        class FakeGLib:
            @staticmethod
            def idle_add(fn, *args):
                idle_calls.append((fn, args))
                done.set()
                return 1

        methods = _load_class_methods(
            "launcher.py",
            "Launcher",
            ("_boot_read", "_boot_apply"),
            {
                "GLib": FakeGLib,
                "threading": threading,
                "boot_phases": lambda: {"kernel": 1.2, "userspace": 3.4},
            },
        )

        labels = []

        class FakeLauncher:
            def __init__(self, dev_obj):
                self._dev = dev_obj
                self.settings_frame = types.SimpleNamespace(impl=self._impl)

            def _impl(self, name):
                impl_tids.append((threading.get_ident(), name))
                return self._dev

            def _boot_text(self, phases):
                return f"boot:{phases['kernel']}"

        FakeLauncher._boot_read = methods["_boot_read"]
        FakeLauncher._boot_apply = methods["_boot_apply"]

        dev = types.SimpleNamespace(boot_info=types.SimpleNamespace(set_label=lambda t: labels.append(t)))
        app = FakeLauncher(dev)
        app._boot_read()
        self.assertTrue(done.wait(timeout=3.0))
        self.assertEqual(impl_tids, [], "Háttérszál nem hívhatja a settings_frame.impl()-t")

        fn, args = idle_calls[0]
        self.assertFalse(fn(*args))
        self.assertEqual(impl_tids, [(main_tid, "fejlesztoi")])
        self.assertEqual(labels, ["boot:1.2"])

        # dev is None esetén sem omolhat össze
        app_none = FakeLauncher(None)
        self.assertFalse(app_none._boot_apply("szöveg"))

    def test_speed_done_handles_missing_dev_page(self):
        saves = []

        methods = _load_class_methods(
            "launcher.py",
            "Launcher",
            ("_speed_done",),
            {
                "save_json": lambda path, cfg: saves.append((path, dict(cfg))),
                "STATE_PATH": "/tmp/state.json",
                "now": lambda: types.SimpleNamespace(strftime=lambda _fmt: "04.19. 12:00"),
            },
        )

        class FakeLauncher:
            def __init__(self):
                self.speed_running = True
                self.cfg = {}
                self.settings_frame = types.SimpleNamespace(impl=lambda _k: None)

            def _speed_text(self):
                return "ok"

        FakeLauncher._speed_done = methods["_speed_done"]

        app = FakeLauncher()
        self.assertFalse(app._speed_done((110.0, 220.0)))
        self.assertFalse(app.speed_running)
        self.assertEqual(app.cfg["speed"]["write"], 110.0)
        self.assertEqual(len(saves), 1)

        app.speed_running = True
        self.assertFalse(app._speed_done(OSError("lemez hiba")))
        self.assertFalse(app.speed_running)


class TestM6SpeakerPlayerSerialization(unittest.TestCase):
    """M6: két Ducker / mpv soha nem futhat egyszerre, lassú letöltés azonnal megszakítható."""

    def test_overlapping_plays_never_overlap_duckers(self):
        state_lock = threading.Lock()
        active_duckers = 0
        max_concurrent = 0
        events = []
        first_started = threading.Event()
        second_finished = threading.Event()
        ducker_seq = {"n": 0}

        class FakeDucker:
            def __init__(self, mode, level):
                with state_lock:
                    ducker_seq["n"] += 1
                    self.id = ducker_seq["n"]

            def start(self):
                nonlocal active_duckers, max_concurrent
                with state_lock:
                    active_duckers += 1
                    max_concurrent = max(max_concurrent, active_duckers)
                    events.append(("start", self.id))
                if self.id == 1:
                    first_started.set()

            def stop(self):
                nonlocal active_duckers
                time.sleep(0.03)
                with state_lock:
                    events.append(("stop", self.id))
                    active_duckers -= 1
                if self.id == 2:
                    second_finished.set()

        class FakeProc:
            def __init__(self):
                self.returncode = None
                self._done = threading.Event()
                self.stderr = types.SimpleNamespace(read=lambda: b"")
                self.stdin = types.SimpleNamespace(write=lambda _b: None, close=lambda: None)

            def poll(self):
                return self.returncode

            def terminate(self):
                self.returncode = -15
                self._done.set()

            def kill(self):
                self.returncode = -9
                self._done.set()

            def wait(self, timeout=None):
                if not self._done.wait(timeout=timeout):
                    raise subprocess.TimeoutExpired("mpv", timeout)
                return self.returncode

        proc_n = {"n": 0}

        def fake_popen(*_a, **_kw):
            proc_n["n"] += 1
            p = FakeProc()
            if proc_n["n"] == 2:
                # A második rövid lejátszás magától befejeződik
                def finish_soon():
                    time.sleep(0.04)
                    p.returncode = 0
                    p._done.set()
                threading.Thread(target=finish_soon, daemon=True).start()
            return p

        cfg = {"volume": 80, "duck_mode": "duck", "duck_level": 10, "allowed_hosts": []}
        player = speaker.Player(cfg)
        with mock.patch.object(speaker, "Ducker", FakeDucker), \
             mock.patch.object(speaker, "IPC_PATH", ""), \
             mock.patch.object(speaker.subprocess, "Popen", side_effect=fake_popen):
            player.play("/tmp/a.wav", 80, local_file=True)
            self.assertTrue(first_started.wait(timeout=2.0))
            player.play("/tmp/b.wav", 80, local_file=True)
            self.assertTrue(second_finished.wait(timeout=3.0))
            player.shutdown(timeout=3.0)

        self.assertEqual(max_concurrent, 1, f"Egyszerre futott két Ducker: {events}")
        self.assertEqual(events, [("start", 1), ("stop", 1), ("start", 2), ("stop", 2)])
        self.assertEqual(player.state, "SPEAKER_READY")

    @_helpers.posix_only("a socket.shutdown Windowson nem ébreszti a várakozó olvasót")
    def test_slow_http_download_cancels_immediately_without_ducking(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        port = srv.getsockname()[1]
        accepted = threading.Event()
        stop_srv = threading.Event()
        conns = []

        def accept_loop():
            srv.settimeout(0.5)
            while not stop_srv.is_set():
                try:
                    c, _ = srv.accept()
                    conns.append(c)
                    accepted.set()
                except socket.timeout:
                    continue
                except OSError:
                    break

        t_srv = threading.Thread(target=accept_loop, daemon=True)
        t_srv.start()

        duck_starts = []

        class SpyDucker:
            def __init__(self, *_a):
                pass

            def start(self):
                duck_starts.append(1)

            def stop(self):
                pass

        cfg = {"volume": 80, "duck_mode": "duck", "duck_level": 10, "allowed_hosts": ["127.0.0.1"]}
        player = speaker.Player(cfg)
        try:
            with mock.patch.object(speaker, "Ducker", SpyDucker), \
                 mock.patch.object(speaker, "IPC_PATH", ""), \
                 mock.patch.object(speaker, "addr_allowed", return_value=True):
                player.play(f"http://127.0.0.1:{port}/slow.wav", 80, local_file=False)
                self.assertTrue(accepted.wait(timeout=2.0), "A tesztszerver nem kapott kapcsolatot")
                t0 = time.monotonic()
                player.stop()
                player.shutdown(timeout=3.0)
                dt = time.monotonic() - t0
            self.assertLess(dt, 1.5, f"A megszakítás túl lassú volt: {dt:.2f}s")
            self.assertEqual(duck_starts, [], "Megszakított letöltés előtt nem szabad lehalkítani")
            self.assertEqual(player.state, "SPEAKER_READY")
        finally:
            stop_srv.set()
            srv.close()
            for c in conns:
                try:
                    c.close()
                except OSError:
                    pass
            t_srv.join(timeout=1.0)


class TestKO3U3BrightnessController(unittest.TestCase):
    """KO3 & U3: késleltetett felderítés, főszáli commit és sorosított backlight írás."""

    def test_defer_detect_skips_hardware_probe_in_init(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_TEST", None)
            with mock.patch.object(db, "find_backlight_dir", return_value=None) as m_bl, \
                 mock.patch.object(db, "detect_ddc", return_value=False) as m_ddc, \
                 mock.patch.object(db.WlrGammaClient, "probe_and_bind", return_value=False) as m_g:
                ctl = db.BrightnessController({"display": {"brightness": 80}}, defer_detect=True)
                self.assertIsNone(ctl.method)
                m_bl.assert_not_called()
                m_ddc.assert_not_called()
                m_g.assert_not_called()

    def test_detect_async_mutates_state_and_calls_cb_only_in_dispatch(self):
        main_tid = threading.get_ident()
        dispatched = []
        ready = threading.Event()
        cb_calls = []

        def fake_dispatch(fn):
            dispatched.append(fn)
            ready.set()

        cfg = {"display": {"brightness": 75}}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_TEST", None)
            with mock.patch.object(db, "find_backlight_dir", return_value=None), \
                 mock.patch.object(db, "detect_ddc", return_value=False), \
                 mock.patch.object(db.WlrGammaClient, "probe_and_bind", return_value=False), \
                 mock.patch.object(db, "restore_monitor", return_value=True), \
                 mock.patch.object(db, "forget_night_light", return_value=False), \
                 mock.patch.object(db.pth_settings, "save") as m_save:
                ctl = db.BrightnessController(cfg, defer_detect=True)
                ctl.detect_async(
                    done_cb=lambda m: cb_calls.append((threading.get_ident(), m)),
                    persist_reset=True,
                    dispatch_fn=fake_dispatch,
                )
                self.assertTrue(ready.wait(timeout=3.0))
                # A háttérszál még nem módosíthatta a self.method-ot vagy a cfg-t
                self.assertIsNone(ctl.method)
                self.assertEqual(cfg["display"]["brightness"], 75)
                self.assertEqual(cb_calls, [])
                m_save.assert_not_called()

                # Főszálon futtatjuk a kézbesített lezárást
                dispatched[0]()
                self.assertIsNone(ctl.method)
                self.assertEqual(cfg["display"]["brightness"], 100)
                self.assertEqual(cb_calls, [(main_tid, None)])
                m_save.assert_called_once()

    def test_apply_backlight_async_serializes_and_coalesces(self):
        entered_first = threading.Event()
        release_first = threading.Event()
        all_done = threading.Event()
        seen = []
        active = {"n": 0, "max": 0}
        lock = threading.Lock()

        def fake_run(cmd, timeout=4.0):
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            val = int(cmd[-1])
            seen.append(val)
            if len(seen) == 1:
                entered_first.set()
                release_first.wait(timeout=3.0)
            with lock:
                active["n"] -= 1
            if val == 85:
                all_done.set()
            return 0, "", ""

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_TEST", None)
            ctl = db.BrightnessController({"display": {}}, defer_detect=True)
            ctl._apply_backlight_async(25, run_fn=fake_run)
            self.assertTrue(entered_first.wait(timeout=2.0))
            ctl._apply_backlight_async(45, run_fn=fake_run)
            ctl._apply_backlight_async(65, run_fn=fake_run)
            ctl._apply_backlight_async(85, run_fn=fake_run)
            release_first.set()
            self.assertTrue(all_done.wait(timeout=3.0))

        self.assertEqual(active["max"], 1, "Egyszerre csak egy backlight helper futhat")
        self.assertEqual(seen, [25, 85], f"A köztes értékeket össze kellett vonni: {seen}")

    def test_launcher_uses_deferred_async_brightness_detection(self):
        with open(os.path.join(SRC_DIR, "launcher.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("defer_detect=not is_test", src)
        self.assertIn("self.brightness_ctl.detect_async(", src)


class TestKO4AppSwitcherSingleProcScan(unittest.TestCase):
    """KO4: egyszeri /proc bejárás és háttér-adatgyűjtés az Appváltóban."""

    @staticmethod
    def _make_proc(root, pid, ppid, rss_pages, comm, cmdline):
        pdir = os.path.join(root, str(pid))
        os.makedirs(pdir, exist_ok=True)
        # /proc/<pid>/stat: pid (comm) state ppid + 19 mező + rss(index 21 a ')' után)
        rest = ["S", str(ppid)] + ["0"] * 19 + [str(rss_pages)] + ["0"] * 5
        with open(os.path.join(pdir, "stat"), "w", encoding="utf-8") as f:
            f.write(f"{pid} ({comm}) " + " ".join(rest) + "\n")
        with open(os.path.join(pdir, "cmdline"), "wb") as f:
            f.write(b"\x00".join(s.encode() for s in cmdline) + b"\x00")

    def test_collect_switcher_snapshot_reads_proc_once_for_multiple_apps(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc_root = os.path.join(tmp, "proc")
            os.makedirs(proc_root)
            self._make_proc(proc_root, 100, 1, 2000, "nautilus", ["/usr/bin/nautilus"])
            self._make_proc(proc_root, 101, 100, 500, "nautilus-child", ["/usr/bin/helper"])
            self._make_proc(proc_root, 200, 1, 1000, "kgx", ["/usr/bin/kgx"])
            self._make_proc(proc_root, 300, 1, 4000, "mpv", ["/usr/bin/mpv", "a.mp4"])
            meminfo = os.path.join(tmp, "meminfo")
            with open(meminfo, "w", encoding="utf-8") as f:
                f.write("MemTotal:       8000000 kB\nMemAvailable:   6000000 kB\n")

            wins = [
                {"id": "1", "app_id": "org.gnome.Nautilus", "title": "Fájlok", "active": True, "minimized": False},
                {"id": "2", "app_id": "org.gnome.Console", "title": "Konzol", "active": False, "minimized": False},
                {"id": "3", "app_id": "mpv", "title": "Videó", "active": False, "minimized": True},
            ]
            real_listdir = os.listdir
            calls = []

            def counting_listdir(path="."):
                if path == proc_root:
                    calls.append(path)
                return real_listdir(path)

            with mock.patch.object(app_switcher.os, "listdir", side_effect=counting_listdir):
                ram, entries = app_switcher.collect_switcher_snapshot(
                    {"tiles": []},
                    list_windows_fn=lambda: wins,
                    proc_root=proc_root,
                    meminfo_path=meminfo,
                )

            self.assertEqual(len(calls), 1, f"A /proc-ot pontosan egyszer szabad bejárni, ehelyett: {len(calls)}")
            self.assertIsNotNone(ram)
            self.assertEqual(len(entries), 3)
            for e in entries:
                self.assertIsNotNone(e["mem_mb"])
                direct = app_switcher.app_memory_mb(e["app_id"], proc_root=proc_root)
                self.assertAlmostEqual(e["mem_mb"], direct, places=4)

            # Ha csak Android ablak van, /proc bejárásra sincs szükség
            calls.clear()
            with mock.patch.object(app_switcher.os, "listdir", side_effect=counting_listdir):
                _ram2, entries2 = app_switcher.collect_switcher_snapshot(
                    {"tiles": []},
                    list_windows_fn=lambda: [
                        {"id": "9", "app_id": "waydroid.com.foo", "title": "Foo", "active": True, "minimized": False}
                    ],
                    proc_root=proc_root,
                    meminfo_path=meminfo,
                    runtime_state_fn=lambda: {"package": "com.foo", "open_packages": ["com.foo"]},
                )
            self.assertEqual(len(calls), 0)
            self.assertEqual(len(entries2), 1)
            self.assertIsNone(entries2[0]["mem_mb"])


class TestKO11MprisAsyncIdentity(unittest.TestCase):
    """KO11: MprisWatcher soha nem hív call_sync-et, és eldobja az elavult generációkat."""

    def test_async_identity_and_stale_generation_discard(self):
        class FakeVariant:
            def __init__(self, sig, val):
                self.sig = sig
                self.val = val

            def unpack(self):
                return self.val

        fake_glib = types.SimpleNamespace(
            Variant=lambda sig, val: FakeVariant(sig, val),
            VariantType=lambda sig: sig,
        )
        fake_gio = types.SimpleNamespace(
            DBusCallFlags=types.SimpleNamespace(NONE=0),
        )

        class FakeConn:
            def __init__(self):
                self.pending = []

            def call_sync(self, *_a, **_kw):
                raise AssertionError("call_sync nem hívható a főszálon!")

            def call(self, bus_name, _path, _iface, method, _params, _ret, _flags, _timeout, _cancellable, cb):
                self.pending.append((bus_name, method, cb))

            @staticmethod
            def call_finish(res):
                if isinstance(res, Exception):
                    raise res
                return res

        emitted = []
        watcher = mpris.MprisWatcher(lambda snap: emitted.append(snap))
        conn = FakeConn()
        watcher._conn = conn

        with mock.patch.object(mpris, "GLib", fake_glib), mock.patch.object(mpris, "Gio", fake_gio):
            # 1. generáció: sikeres aszinkron GetAll → aszinkron Identity Get
            watcher._query_players(["org.mpris.MediaPlayer2.vlc"])
            self.assertEqual(len(conn.pending), 1)
            bn, method, cb = conn.pending.pop(0)
            self.assertEqual((bn, method), ("org.mpris.MediaPlayer2.vlc", "GetAll"))
            cb(conn, FakeVariant("(a{sv})", ({
                "PlaybackStatus": "Playing",
                "Metadata": {"xesam:title": "Dal 1", "xesam:artist": ["Zenekar"]},
            },)))
            # Most az Identity lekérdezésnek aszinkron call-ként kell sorban állnia
            self.assertEqual(len(conn.pending), 1)
            bn2, method2, cb2 = conn.pending.pop(0)
            self.assertEqual((bn2, method2), ("org.mpris.MediaPlayer2.vlc", "Get"))
            cb2(conn, FakeVariant("(v)", ("VLC média",)))
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[-1]["player"], "VLC média")
            self.assertEqual(emitted[-1]["title"], "Dal 1")

            # 2. elavult generáció teszt: gen A elkezdődik, közben gen B elindul és befejeződik
            watcher._query_players(["org.mpris.MediaPlayer2.old"])
            _bn_a, _m_a, cb_old = conn.pending.pop(0)

            watcher._query_players(["org.mpris.MediaPlayer2.new"])
            _bn_b, _m_b, cb_new = conn.pending.pop(0)
            cb_new(conn, FakeVariant("(a{sv})", ({
                "PlaybackStatus": "Playing",
                "Metadata": {"xesam:title": "Új szám"},
            },)))
            _bn_bi, _m_bi, cb_new_id = conn.pending.pop(0)
            # Identity hiba esetén bus_name-ből képez nevet
            cb_new_id(conn, RuntimeError("timeout"))
            self.assertEqual(emitted[-1]["title"], "Új szám")
            self.assertEqual(emitted[-1]["player"], "New")

            # Most megérkezik a régi generáció válasza: el kell dobnia
            before = len(emitted)
            cb_old(conn, FakeVariant("(a{sv})", ({
                "PlaybackStatus": "Playing",
                "Metadata": {"xesam:title": "Régi szám"},
            },)))
            self.assertEqual(len(conn.pending), 0)
            self.assertEqual(len(emitted), before)
            self.assertEqual(emitted[-1]["title"], "Új szám")


class TestS02AndS04BackgroundSafety(unittest.TestCase):
    """S-02 + S-04: háttérszál kivételnaplózás, finally takarítás, ablakbezáráskori splash-abort."""

    def test_s04_on_minimize_captures_active_win_before_hide_immediate(self):
        captured = []
        minimized = []
        done = threading.Event()

        class FakeSplash:
            def is_active(self):
                return False

        class FakeThread:
            def __init__(self, target, daemon=True):
                self.target = target

            def start(self):
                self.target()

        fake_ev = types.SimpleNamespace(log_event=lambda *a, **kw: None)
        fake_thumbs = types.SimpleNamespace(
            thumb_key=lambda aid: f"android:{aid.split('.', 1)[1]}",
            record_mru=lambda k: None,
            capture_window=lambda k, app_id="", is_active=False: captured.append((k, app_id, is_active)),
        )
        fake_tl = types.SimpleNamespace(minimize_android_windows=lambda: (minimized.append(True), done.set()))
        ns = _load_class_methods(
            "android_header.py",
            "AndroidHeader",
            ["_on_minimize"],
            extra_globals={
                "pth_event_log": fake_ev,
                "pth_thumbs": fake_thumbs,
                "pth_toplevels": fake_tl,
                "GLib": None,
                "os": os,
                "threading": types.SimpleNamespace(Thread=FakeThread),
            },
        )
        obj = types.SimpleNamespace(
            _active_win={"app_id": "waydroid.com.google.android.youtube"},
            app=types.SimpleNamespace(nav=None, android_splash=FakeSplash()),
            refresh=lambda *a, **kw: None,
        )

        def _hide():
            obj._active_win = None  # S-04: ez törli self._active_win-t még a szál előtt!

        obj.hide_immediate = _hide
        with mock.patch.dict(os.environ, {"PTH_TEST": ""}, clear=False):
            ns["_on_minimize"](obj)
        self.assertTrue(done.is_set())
        self.assertEqual(captured, [("android:com.google.android.youtube", "waydroid.com.google.android.youtube", True)])
        self.assertEqual(minimized, [True])

    def test_s02_android_header_fullscreen_handles_exception(self):
        events = []
        splash_calls = []
        refreshed = []

        class FakeSplash:
            def __init__(self):
                self.sm = types.SimpleNamespace(gen=7, state="showing", mode="fs_enter")

            def show_transition(self, _mode, on_commit=None, window_op=None, **_kw):
                for fn in (on_commit, window_op):
                    if callable(fn):
                        fn()
                return 7

            def reveal(self, gen, reason=""):
                splash_calls.append(("reveal", gen, reason))

            def abort(self, gen):
                splash_calls.append(("abort", gen))

        class SyncThread:
            def __init__(self, target, daemon=True):
                self.target = target

            def start(self):
                self.target()

        fake_ev = types.SimpleNamespace(log_event=lambda cat, ev, src, **kw: events.append((cat, ev, src, kw)))
        fake_glib = types.SimpleNamespace(
            idle_add=lambda fn: fn(),
            timeout_add=lambda _ms, fn: fn(),
        )
        fake_tl = types.SimpleNamespace(list_windows=lambda: [{"app_id": "waydroid.com.youtube"}])
        fake_android = types.SimpleNamespace(
            resolve_front_android_window=mock.Mock(side_effect=RuntimeError("boom")),
        )
        ns = _load_class_methods(
            "android_header.py",
            "AndroidHeader",
            ["_on_fullscreen"],
            extra_globals={
                "pth_event_log": fake_ev,
                "pth_toplevels": fake_tl,
                "pth_android": fake_android,
                "pth_fs": mock.Mock(),
                "pth_bars": mock.Mock(),
                "GLib": fake_glib,
                "threading": types.SimpleNamespace(Thread=SyncThread),
            },
        )
        splash = FakeSplash()
        obj = types.SimpleNamespace(
            _active_win={"app_id": "waydroid.com.youtube"},
            app=types.SimpleNamespace(android_splash=splash),
            win=types.SimpleNamespace(set_visible=lambda _v: None),
            visible=True,
            hide_immediate=lambda: None,
            refresh=lambda: refreshed.append(True),
        )
        ns["_on_fullscreen"](obj)
        self.assertEqual(refreshed, [True])
        self.assertTrue(any(ev == "bg_error" for _c, ev, _s, _kw in events))

    def test_s02_fullscreen_watch_falls_back_to_direct_set_fullscreen(self):
        import fullscreen_watch as fw

        cli = types.SimpleNamespace(set_fullscreen=mock.Mock(return_value=True))
        win = {"id": 1, "app_id": "waydroid.com.youtube"}
        with mock.patch.dict(os.environ, {"PTH_TEST": ""}, clear=False), \
             mock.patch.object(fw.pth_android, "touch_runtime_state"), \
             mock.patch.object(fw, "_signal_splash", return_value=False) as sig:
            self.assertTrue(fw.enter_android_fullscreen(cli, win))
            self.assertEqual(sig.call_args[0][0], "fs_enter")
            cli.set_fullscreen.assert_called_with(1, on=True)

            self.assertTrue(fw.exit_android_fullscreen(cli, win))
            self.assertEqual(sig.call_args[0][0], "fs_exit")
            cli.set_fullscreen.assert_called_with(1, on=False)

    def test_s02_navigation_aborts_fs_splash_when_android_window_closes(self):
        import navigation

        cancelled = []
        splash = types.SimpleNamespace(
            is_active=lambda: True,
            sm=types.SimpleNamespace(mode="fs_enter"),
            cancel=lambda: cancelled.append(True),
        )
        app = types.SimpleNamespace(android_splash=splash, android_header=None)
        ctrl = navigation.NavigationController(app)
        ctrl._suppress_win_until = time.monotonic() + 10.0  # még elnyomás alatt is szakítsa meg!
        ctrl.on_windows_changed([])
        self.assertEqual(cancelled, [True])


if __name__ == "__main__":
    unittest.main()
