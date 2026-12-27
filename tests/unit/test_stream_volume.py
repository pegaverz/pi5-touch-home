"""stream_volume.py: a többi hang lehalkítása és biztos visszaállítása, a bemondás-szolgáltatással, a
Kezdőlappal és a próbahanggal együtt (hamis hangrendszerrel, Pi nélkül)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

from _helpers import SRC

import audio  # noqa: E402
import speaker  # noqa: E402
import stream_volume as sv  # noqa: E402

FULL = 65536
LOW = round(FULL * 0.1)


class FakeAudio:
    """A hangrendszer: az appnként megjegyzett hangerővel indítja az új hangfolyamot."""

    def __init__(self):
        self.streams = {}      # sorszám -> [app, csatornák]
        self.stored = {}       # app -> csatornák
        self.next = 1
        self.sets = []
        self.calls = 0
        self.down = False
        self.stale = None      # egyszer még a régi állapotot adja vissza
        self.mpris = {}

    def new(self, app, vol=None):
        idx, self.next = self.next, self.next + 1
        self.streams[idx] = [app, list(vol or self.stored.get(app, [FULL, FULL]))]
        self.stored[app] = list(self.streams[idx][1])
        return idx

    def set(self, idx, vol):
        app, old = self.streams[idx]
        self.streams[idx][1] = list(vol) if len(vol) == len(old) else [vol[0]] * len(old)
        self.stored[app] = list(self.streams[idx][1])

    def vol(self, idx):
        return self.streams[idx][1]

    def listing(self):
        return json.dumps([{"index": i, "properties": {"application.name": app},
                            "volume": {f"ch{n}": {"value": v, "value_percent": f"{round(v * 100 / FULL)}%"}
                                       for n, v in enumerate(vol)}}
                           for i, (app, vol) in self.streams.items()])

    def playerctl(self, cmd, timeout=5):
        _ = timeout
        if cmd[1] == "-l":
            return 0, "\n".join(self.mpris)
        if cmd[3] == "status":
            return 0, self.mpris[cmd[2]]
        self.mpris[cmd[2]] = {"pause": "Paused", "play": "Playing"}[cmd[3]]
        return 0, ""

    def pactl(self, *cmd):
        self.calls += 1
        if self.down:
            return 1, ""
        if "list" in cmd:
            out, self.stale = self.stale or self.listing(), None
            return 0, out
        idx = int(cmd[1])
        self.sets.append(idx)
        if idx not in self.streams:
            return 1, ""
        self.set(idx, [int(v) for v in cmd[2:]])
        return 0, ""


class DuckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-unit-duck-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.a = FakeAudio()
        self.path = os.path.join(self.tmp, "duck.json")
        for p in (mock.patch.object(sv, "_pactl", self.a.pactl),
                  mock.patch.object(sv, "STATE_PATH", self.path),
                  mock.patch.object(sv.time, "sleep"),
                  mock.patch.object(sv.log, "disabled", True),
                  mock.patch.object(speaker, "sh", self.a.playerctl),
                  mock.patch.object(speaker.subprocess, "Popen", side_effect=OSError("nincs pactl")),
                  mock.patch.object(speaker.log, "disabled", True)):
            p.start()
            self.addCleanup(p.stop)
        self.active = []

    def duck(self, mode="duck", level=10):
        d = speaker.Ducker(mode, level)
        d.start()
        self.active.append(d)
        self.addCleanup(self.kill, d)
        return d

    @staticmethod
    def kill(d):
        """A halkító folyamat meghalt: a rendszer elengedi a jelét, visszaállítás nincs."""
        if d._ducking._hold is not None:
            os.close(d._ducking._hold)
            d._ducking._hold = None
        d._ducking._active = False

    def event(self):
        """Új hangfolyam: a halkító folyamat és a Kezdőlap is megkapja, egymástól függetlenül."""
        for d in self.active:
            d._ducking.duck_new()
        if sv.fcntl is not None or not any(d._ducking._active for d in self.active):
            self.assertTrue(sv.restore())

    def restart(self):
        """A szolgáltatás leállt (kilőve), és újraindult: csak a lemezen lévő marad meg."""
        for d in self.active:
            self.kill(d)
        self.assertTrue(sv.restore())

    def assert_low(self, idx, low=LOW):
        self.assertEqual(self.a.vol(idx), [low, low])

    def assert_full(self, idx):
        self.assertEqual(self.a.vol(idx), [FULL, FULL])

    def test_plain(self):
        i = self.a.new("Chromium", [40000, 30000])
        d = self.duck()
        self.assertEqual(self.a.vol(i), [4000, 3000])
        d.stop()
        self.assertEqual(self.a.vol(i), [40000, 30000], "csatornánként pontosan az eredeti")

    def test_reborn_during(self):
        for app in ("Waydroid", "Más app"):
            with self.subTest(app=app):
                d_i = self.a.new(app)
                d = self.duck()
                del self.a.streams[d_i]
                n = self.a.new(app)
                self.assert_low(n)
                self.event()
                self.assert_low(n)
                d.stop()
                self.assert_full(n)

    def test_reborn_after(self):
        for app in ("Waydroid", "Más app"):
            with self.subTest(app=app):
                i = self.a.new(app)
                d = self.duck()
                del self.a.streams[i]
                d.stop()
                n = self.a.new(app)
                self.assert_low(n)
                self.event()
                self.assert_full(n)

    def test_new_stream_during_is_ducked(self):
        d = self.duck()
        i = self.a.new("Rádió", [30000, 30000])
        self.event()
        self.assert_low(i, 3000)
        d.stop()
        self.assertEqual(self.a.vol(i), [30000, 30000])

    def test_consecutive(self):
        i = self.a.new("Rádió", [50000, 50000])
        for _ in range(3):
            d = self.duck()
            self.assert_low(i, 5000)
            d.stop()
            self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_consecutive_with_reborn_between(self):
        i = self.a.new("Rádió", [50000, 50000])
        d = self.duck()
        del self.a.streams[i]
        d.stop()
        n = self.a.new("Rádió")
        d = self.duck()                      # a figyelő még nem futott le: az induló érték a lehalkított
        self.assert_low(n, 5000)
        d.stop()
        self.assertEqual(self.a.vol(n), [50000, 50000])

    def test_stale_low_reading_is_not_original(self):
        i = self.a.new("Rádió", [50000, 50000])
        d = self.duck()
        low = self.a.listing()
        d.stop()
        self.a.stale = low
        d = self.duck()
        d.stop()
        self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_interrupted_immediately_with_stale_original(self):
        i = self.a.new("Rádió", [50000, 50000])
        orig = self.a.listing()
        d = self.duck()
        self.a.stale = orig
        d.stop()
        self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_killed_during(self):
        i = self.a.new("Rádió", [50000, 50000])
        w = self.a.new("Waydroid")
        self.duck()
        self.restart()
        self.assertEqual(self.a.vol(i), [50000, 50000])
        self.assert_full(w)

    def test_killed_during_and_reborn(self):
        i = self.a.new("Rádió", [50000, 50000])
        self.duck()
        del self.a.streams[i]
        self.restart()                       # induláskor még nincs hangfolyam
        n = self.a.new("Rádió")
        self.event()
        self.assertEqual(self.a.vol(n), [50000, 50000])

    def test_killed_then_ducked_again(self):
        i = self.a.new("Rádió", [50000, 50000])
        self.kill(self.duck())
        d = self.duck(level=20)
        self.assert_low(i, 10000)
        d.stop()
        self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_already_stuck_android(self):
        self.a.stored["Waydroid"] = [LOW, LOW]
        i = self.a.new("Waydroid")
        self.event()
        self.assert_full(i)
        self.a.sets.clear()
        self.event()
        self.assertEqual(self.a.sets, [], "ami jó, ahhoz nem nyúl")

    def test_stuck_android_ducks_from_full(self):
        self.a.stored["Waydroid"] = [LOW, LOW]
        i = self.a.new("Waydroid")
        d = self.duck(level=50)
        self.assert_low(i, FULL // 2)
        d.stop()
        self.assert_full(i)

    def test_others_untouched_when_idle(self):
        i = self.a.new("Chromium", [LOW, LOW])
        self.event()
        self.assert_low(i)
        self.assertEqual(self.a.sets, [])

    def test_manual_change_during_is_kept(self):
        i = self.a.new("Chromium")
        d = self.duck()
        self.a.set(i, [20000, 20000])
        self.event()
        d.stop()
        self.assertEqual(self.a.vol(i), [20000, 20000])

    def test_two_streams_of_one_app(self):
        a, b = self.a.new("Chromium", [FULL, FULL]), self.a.new("Chromium", [20000, 20000])
        self.duck().stop()
        self.assert_full(a)
        self.assertEqual(self.a.vol(b), [20000, 20000])

    def test_own_stream_untouched(self):
        i = self.a.new(sv.SPEAKER_APP)
        d = self.duck()
        self.event()
        self.assert_full(i)
        d.stop()

    def test_pause_mode(self):
        i = self.a.new("Chromium")
        self.a.mpris = {"chromium": "Playing"}
        d = self.duck("pause", level=50)
        self.assertEqual(self.a.mpris, {"chromium": "Paused"})
        self.assert_full(i)
        n = self.a.new("Rádió")
        self.event()
        self.assert_low(n, 0)
        d.stop()
        self.assertEqual(self.a.mpris, {"chromium": "Playing"})
        self.assert_full(i)
        self.assert_full(n)

    def test_pause_mode_without_player_ducks(self):
        i = self.a.new("Waydroid")
        d = self.duck("pause", level=50)
        self.assert_low(i, 0)
        d.stop()
        self.assert_full(i)

    def test_pause_mode_ducks_non_pausable_alongside_paused_mpris(self):
        ch = self.a.new("Chromium")
        wd = self.a.new("Waydroid")
        self.a.mpris = {"chromium.instance1434": "Playing"}
        d = self.duck("pause", level=50)
        self.assertEqual(self.a.mpris, {"chromium.instance1434": "Paused"})
        self.assert_full(ch)
        self.assert_low(wd, 0)
        d.stop()
        self.assertEqual(self.a.mpris, {"chromium.instance1434": "Playing"})
        self.assert_full(ch)
        self.assert_full(wd)

    def test_audio_system_down_at_end(self):
        i = self.a.new("Rádió", [50000, 50000])
        d = self.duck()
        self.a.down = True
        d.stop()
        self.a.down = False
        self.event()
        self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_audio_system_down_is_reported(self):
        self.a.down = True
        self.assertFalse(sv.restore())

    def test_idle_check_sets_nothing(self):
        """Nyugalomban egyetlen lekérdezés, hangerő-állítás és lemezírás nélkül."""
        self.a.new("Waydroid")
        self.a.new("Chromium", [30000, 30000])
        self.assertTrue(sv.restore())
        self.assertEqual((self.a.calls, self.a.sets), (1, []))
        self.assertFalse(os.path.exists(self.path))

    def test_restored_once(self):
        i = self.a.new("Rádió", [50000, 50000])
        self.duck().stop()
        self.a.sets.clear()
        self.event()
        self.assertEqual(self.a.sets, [])
        self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_state_not_writable_leaves_volume(self):
        """Mentett eredeti érték nélkül nem halkít: különben nem lenne miből visszaállítani."""
        i = self.a.new("Rádió")
        with mock.patch.object(sv, "_save_records", side_effect=OSError("betelt")):
            d = self.duck()
        self.assert_full(i)
        d.stop()
        self.assert_full(i)

    def test_broken_state_file(self):
        for text in ("", "{", "{}", "[1]", '[{"key": "x"}]'):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)
            i = self.a.new("Rádió")
            self.assertTrue(sv.restore())
            self.duck().stop()
            self.assert_full(i)


@unittest.skipIf(sv.fcntl is None, "nincs fcntl")
class LockTest(DuckTest):
    """A 36e esetei valódi zárakkal újra, és a folyamatok közti rend."""

    def test_no_restore_while_ducking(self):
        i = self.a.new("Rádió")
        d = self.duck()
        self.a.calls = 0
        self.assertTrue(sv.restore())
        self.assertEqual(self.a.calls, 0, "folyó halkításnál le sem kérdez")
        self.assert_low(i)
        d.stop()
        self.assert_full(i)

    def test_two_duckers_last_restores(self):
        """Próbahang és bemondás egyszerre: amíg az egyik szól, a többi hang halk marad."""
        for first in (0, 1):
            with self.subTest(first=first):
                i = self.a.new("Rádió", [50000, 50000])
                pair = [self.duck(), self.duck(level=20)]
                pair.pop(first).stop()
                self.assertNotEqual(self.a.vol(i), [50000, 50000])
                pair[0].stop()
                self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_busy_lock_times_out(self):
        i = self.a.new("Rádió")
        with sv._locked(), mock.patch.object(sv, "LOCK_WAIT_S", 0):
            self.assertFalse(sv.restore())
            d = self.duck()
            self.assert_full(i)
        d.stop()
        self.assert_full(i)

    def test_locks_not_inherited(self):
        with sv._locked():
            fd = sv._take_hold()
            self.addCleanup(os.close, fd)
            self.assertFalse(os.get_inheritable(fd))


@unittest.skipIf(sv.fcntl is None, "nincs fcntl")
class ProcessTest(unittest.TestCase):
    """Valódi, külön folyamatok, egy fájlban tárolt hamis hangrendszerrel."""

    PACTL = """
        import fcntl, json, sys
        with open(sys.argv[0] + ".json", "r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            d = json.load(f)
            if "list" in sys.argv:
                print(json.dumps([{"index": int(i), "properties": {"application.name": a},
                                   "volume": {"m": {"value": v}}} for i, (a, v) in d.items()]))
            elif "subscribe" in sys.argv:
                pass
            else:
                d[sys.argv[2]][1] = int(sys.argv[3])
                f.seek(0); f.truncate(); json.dump(d, f)
        """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-unit-duckproc-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        tool = os.path.join(self.tmp, "pactl")
        with open(tool, "w", encoding="utf-8") as f:
            f.write(f"#!{sys.executable} -I\n" + textwrap.dedent(self.PACTL))
        os.chmod(tool, 0o700)
        self.db = tool + ".json"
        with open(self.db, "w", encoding="utf-8") as f:
            json.dump({"1": ["Rádió", 50000], "2": ["Waydroid", FULL], "3": ["Chromium", 20000]}, f)
        self.env = dict(os.environ, PATH=self.tmp + os.pathsep + os.environ["PATH"], PYTHONPATH=SRC,
                        PTH_STREAM_VOLUME_STATE=os.path.join(self.tmp, "state.json"))

    def vols(self):
        with open(self.db, encoding="utf-8") as f:
            return [v for _a, v in json.load(f).values()]

    def run_py(self, code):
        p = subprocess.Popen([sys.executable, "-c", "import stream_volume as sv, sys, time\n" + code],
                             env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.communicate)
        self.addCleanup(p.kill)
        return p

    def test_parallel(self):
        duck = "for _ in range(4):\n d = sv.Ducking({}); d.begin(); time.sleep(0.02); d.duck_new(); d.end()"
        procs = [self.run_py(duck.format(10)), self.run_py(duck.format(30)),
                 self.run_py("for _ in range(8): sv.restore()")]
        for p in procs:
            p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0)
        self.assertEqual(self.vols(), [50000, FULL, 20000])

    def test_killed_ducker_releases(self):
        p = self.run_py("d = sv.Ducking(10); d.begin(); print('kész', flush=True); sys.stdin.read()")
        self.assertEqual(p.stdout.readline().strip(), "kész")
        restore = "sys.exit(not sv.restore())"
        self.assertEqual(self.run_py(restore).wait(20), 0)
        self.assertEqual(self.vols(), [5000, LOW, 2000], "folyó halkításnál a Kezdőlap nem állít vissza")
        p.kill()
        p.wait(10)
        self.assertEqual(self.run_py(restore).wait(20), 0)
        self.assertEqual(self.vols(), [50000, FULL, 20000])


class _Events:
    """Hamis `pactl subscribe`: a teszt írja az eseményeit."""

    def __init__(self, *_a, text=False, **_kw):
        r, self.w = os.pipe()
        self.stdout = os.fdopen(r, "r", encoding="utf-8") if text else os.fdopen(r, "rb", buffering=0)
        self.dead = False

    def send(self, *lines):
        os.write(self.w, "".join(f"Event 'new' on {ln}\n" for ln in lines).encode())

    def terminate(self):
        if not self.dead:
            self.dead = True
            os.close(self.w)

    kill = terminate

    def poll(self):
        return 0 if self.dead else None

    def wait(self, timeout=None):
        _ = timeout
        return 0

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.stdout.close()


class EventTest(unittest.TestCase):
    """Ki mikor figyel: a Kezdőlap mindig (a meglévő figyelőjével), a szolgáltatás csak halkítás alatt."""

    @staticmethod
    def wait_for(cond, timeout=3):
        end = time.monotonic() + timeout
        while not cond() and time.monotonic() < end:
            time.sleep(0.01)
        return cond()

    def test_launcher_restores_without_service(self):
        events, hits, sinks = _Events(text=True), [], []
        with mock.patch.object(audio.subprocess, "Popen", lambda *_a, **_kw: events), \
                mock.patch.object(audio.pth_stream_volume, "restore", lambda: hits.append(threading.current_thread())), \
                mock.patch.object(audio, "get_audio_state",
                                  lambda: sinks.append(1) or {"sinks": [], "hdmi_sink": None}):
            mon = audio.AudioMonitor(lambda: False, debounce_s=0.05, max_wait_s=0.2)
            try:
                self.assertTrue(self.wait_for(lambda: len(hits) == 1), "induláskor")
                sinks.clear()
                events.send(*(f"sink-input #{i}" for i in range(20)))
                self.assertTrue(self.wait_for(lambda: len(hits) == 2))
                events.send("source-output #1", "client #2")
                time.sleep(0.15)
                self.assertEqual(len(hits), 2, "a sorozat egy ellenőrzés, más esemény nem számít")
                self.assertEqual(sinks, [], "hangfolyam miatt a kimeneteket nem kérdezi le")
                mon.restore_streams()
                self.assertTrue(self.wait_for(lambda: len(hits) == 3), "kérésre")
                self.assertNotIn(threading.current_thread(), hits, "nem a hívó (felület) szálán")
            finally:
                mon.stop()

    @unittest.skipIf(os.name == "nt", "a select csövön csak POSIX-on megy")
    def test_service_watches_only_while_ducking(self):
        made = []

        def popen(*_a, **_kw):
            made.append(_Events())
            return made[-1]

        with mock.patch.object(speaker.subprocess, "Popen", popen), \
                mock.patch.object(speaker, "NEW_STREAM_WAIT_S", 0.05), \
                mock.patch.object(speaker.pth_stream_volume, "Ducking") as duck:
            duck.return_value.begin.return_value = duck.return_value.duck_new.return_value = 0
            checks = duck.return_value.duck_new
            d = speaker.Ducker("duck", 10)
            self.assertEqual(made, [], "halkítás előtt nincs figyelő")
            d.start()
            self.assertTrue(self.wait_for(lambda: checks.call_count == 1), "a feliratkozásig indult hang")
            for i in range(5):
                made[0].send(f"sink-input #{i}")
            self.assertTrue(self.wait_for(lambda: checks.call_count == 2))
            time.sleep(0.12)
            self.assertEqual(checks.call_count, 2)
            d.stop()
            self.assertTrue(made[0].dead)
            self.assertTrue(self.wait_for(lambda: made[0].stdout.closed))
            duck.return_value.end.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
