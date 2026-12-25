"""21/A: a Kezdőlap rajzolójának kiválasztása, visszaesés hibánál, a képkeret sebessége."""
import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _helpers

import photo_frame
import render_gl
import settings

SRC = _helpers.SRC
POSIX = os.name == "posix"


class _Env(unittest.TestCase):
    """Saját gyorsítótár és futásidejű mappa, a valódi állapotfájlok érintése nélkül."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name
        self.env = {"XDG_CACHE_HOME": os.path.join(t.name, "cache"),
                    "XDG_RUNTIME_DIR": os.path.join(t.name, "run")}
        p = mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("PTH_TEST", "GSK_RENDERER", "GDK_DISABLE", "PTH_RENDER_CPU"):
            os.environ.pop(k, None)

    def start(self, **kw):
        env = {}
        kw.setdefault("patch", lambda: None)
        return render_gl.setup(env, **kw), env


class TestRendererChoice(_Env):
    def test_default_is_gpu(self):
        mode, env = self.start()
        self.assertEqual((mode, env["GSK_RENDERER"], env["GDK_DISABLE"]), ("gpu", "ngl", "vulkan"))

    def test_missing_library_falls_back(self):
        def broken():
            raise OSError("libepoxy.so.0")
        mode, env = self.start(patch=broken)
        self.assertEqual((mode, env["GSK_RENDERER"]), ("cpu", "cairo"))
        self.assertIn("gl", env["GDK_DISABLE"].split(","))

    def test_last_try_before_safe_mode_is_cpu(self):
        env = {"PTH_RENDER_CPU": "1"}
        self.assertEqual(render_gl.setup(env, patch=self.fail), "cpu")

    def test_crash_blocks_gpu_until_reboot_then_until_update(self):
        with mock.patch.object(render_gl, "_boot_id", return_value="A"):
            self.assertEqual(self.start()[0], "gpu")
            self.assertTrue(render_gl.note_crash(139))
            self.assertEqual(self.start()[0], "cpu")
            self.assertFalse(render_gl.note_crash(139), "processzoros összeomlás nem a videokártyáé")
        with mock.patch.object(render_gl, "_boot_id", return_value="B"):
            self.assertEqual(self.start()[0], "gpu", "újraindítás után új próba")
            self.assertTrue(render_gl.note_crash(139))
        with mock.patch.object(render_gl, "_boot_id", return_value="C"):
            self.assertEqual(self.start()[0], "cpu", "ismételt hiba után nem próbálkozik")
            with mock.patch.object(render_gl, "_versions", return_value="új"):
                self.assertEqual(self.start()[0], "gpu", "frissítés után új próba")

    def test_full_disk_uses_runtime_dir(self):
        self.start()
        with open(os.environ["XDG_CACHE_HOME"], "w", encoding="utf-8"):
            pass                                  # a gyorsítótár nem írható mappa
        self.assertTrue(render_gl.note_crash(139))
        self.assertEqual(self.start()[0], "cpu")

    def test_broken_state_file_does_not_stop_start(self):
        path = render_gl._crash_paths()[0]
        os.makedirs(os.path.dirname(path))
        for bad in ("", "[]", '{"count": "x"}', json.dumps({"count": None, "versions": render_gl._versions()})):
            with open(path, "w", encoding="utf-8") as f:
                f.write(bad)
            self.assertEqual(self.start()[0], "gpu", bad)

    def test_report_logs_silent_gtk_fallback(self):
        class CairoRenderer:
            pass

        class NglRenderer:
            pass
        win = mock.Mock()
        win.get_display.return_value.prepare_gl.side_effect = RuntimeError("No EGL configuration available")
        for cls, gpu in ((NglRenderer, True), (CairoRenderer, False)):
            self.start()
            win.get_native.return_value.get_renderer.return_value = cls()
            log = mock.Mock()
            with mock.patch("builtins.print"):
                self.assertEqual(render_gl.report(win, log), cls.__name__)
            self.assertEqual(render_gl.is_gpu(), gpu)
            self.assertEqual(log.call_args.kwargs["gpu"], gpu)
        self.assertIn("No EGL configuration", log.call_args.kwargs["reason"])
        self.assertFalse(render_gl.note_crash(139), "ekkor már a processzor rajzolt")

    def test_safe_mode_always_uses_cairo(self):
        with open(os.path.join(SRC, "safe_mode.py"), encoding="utf-8") as f:
            body = f.read().split("def main(", 1)[1].split("import gi", 1)[0]
        ns = {"os": mock.Mock(environ={"GSK_RENDERER": "ngl", "GDK_DISABLE": "vulkan"})}
        for ln in re.findall(r"^    (os\.environ.*)$", body, re.M):
            exec(ln, ns)  # noqa: S102  # a saját forrásunk két értékadása
        self.assertEqual(ns["os"].environ, {"GSK_RENDERER": "cairo", "GDK_DISABLE": "vulkan,gl"})


class TestEglRequest(unittest.TestCase):
    GTK = (0x3033, 4, 0x303F, 0x308E, 0x3024, 8, 0x3023, 8, 0x3022, 8, 0x3021, 8)   # a GTK 4.18 kérése

    def ask(self, attribs, egl):
        calls = []

        def original(_dpy, a, _configs, _size, count):
            req, i = [], 0
            while a[i] != render_gl.EGL_NONE:
                req.append(a[i])
                i += 1
            calls.append(tuple(req))
            count[0] = egl(dict(zip(req[::2], req[1::2], strict=True)))
            return 1
        n = ctypes.c_int()
        arr = (ctypes.c_int * (len(attribs) + 1))(*attribs, render_gl.EGL_NONE)
        ok = render_gl.make_choose_config(original)(None, arr, None, 0, ctypes.pointer(n))
        return ok, n.value, calls

    def test_missing_type_is_completed(self):
        # ES1 nélküli Mesa: típus nélkül (= ES1) nincs találat
        ok, n, calls = self.ask(self.GTK, lambda d: 20 if d.get(0x3040, 1) & 0x4C else 0)
        self.assertEqual((ok, n, len(calls)), (1, 20, 2))
        self.assertEqual(calls[1], (*self.GTK, 0x3040, 0x40))

    def test_working_mesa_is_untouched(self):
        _ok, n, calls = self.ask(self.GTK, lambda _d: 20)
        self.assertEqual((n, calls), (20, [self.GTK]))

    def test_explicit_type_is_respected(self):
        req = (*self.GTK, 0x3040, 4)
        _ok, n, calls = self.ask(req, lambda _d: 0)
        self.assertEqual((n, calls), (0, [req]))


class TestWatchdogFallback(_Env):
    def run_once(self, body):
        launcher = os.path.join(self.dir, "l.py")
        with open(launcher, "w", encoding="utf-8") as f:
            f.write(f"import os, signal, sys\nsys.path.insert(0, {SRC!r})\nimport render_gl\n"
                    "mode = render_gl.setup(patch=lambda: None)\n"
                    f"open({self.dir + '/modes'!r}, 'a').write(mode + '\\n')\n{body}\n")
        safe = os.path.join(self.dir, "s.py")
        with open(safe, "w", encoding="utf-8") as f:
            f.write(f"open({self.dir + '/modes'!r}, 'a').write('safe\\n')\n")
        env = dict(os.environ, HOME=self.dir, PYTHON=sys.executable, PTH_LAUNCHER_SCRIPT=launcher,
                   PTH_SAFE_MODE_SCRIPT=safe, PTH_WATCHDOG_NO_WAYLAND="1")
        subprocess.run(["bash", os.path.join(SRC, "launcher-watchdog.sh"), "--once"], env=env,
                       capture_output=True, timeout=30, check=False)

    def modes(self):
        with open(os.path.join(self.dir, "modes"), encoding="utf-8") as f:
            return f.read().split()

    @_helpers.posix_only("SIGSEGV és 128+n kilépési kód")
    def test_native_crash_switches_to_cpu_and_logs(self):
        self.run_once("os.kill(os.getpid(), signal.SIGSEGV)")
        self.run_once("sys.exit(0)")
        self.assertEqual(self.modes(), ["gpu", "cpu"])
        with open(os.path.join(self.env["XDG_CACHE_HOME"], "pi5-touch-home", "errors.log"), encoding="utf-8") as f:
            self.assertIn("videokártyás rajzolás közben (rc=139)", f.read())

    def test_python_error_and_requested_stop_do_not_blame_gpu(self):
        self.run_once("sys.exit(1)")
        self.run_once("os.kill(os.getpid(), signal.SIGTERM)")
        self.assertFalse(os.path.exists(render_gl._crash_paths()[0]))

    def test_last_try_before_safe_mode(self):
        for _ in range(4):
            self.run_once("sys.exit(1)")
        self.assertEqual(self.modes(), ["gpu", "gpu", "cpu", "safe"])

    def test_signal_numbers(self):
        self.assertEqual(128 + signal.SIGSEGV, 139)


class TestPhotoFrameSpeed(unittest.TestCase):
    def test_gpu_zoom_is_smoother_and_cpu_unchanged(self):
        self.assertEqual(photo_frame.zoom_fps(1280, 720, 30), 6)
        self.assertGreater(photo_frame.zoom_fps(1280, 720, 30, gpu=True), 20)
        for sec in settings.FRAME_INTERVALS_S:
            for size in ((1280, 720), (1920, 1080)):
                gpu = photo_frame.zoom_fps(*size, sec, gpu=True)
                self.assertGreater(gpu, photo_frame.zoom_fps(*size, sec))
                self.assertLessEqual(gpu, photo_frame.ZOOM_FPS_GPU)


if __name__ == "__main__":
    unittest.main()
