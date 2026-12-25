"""speaker.py: a többi hang lehalkítása és biztos visszaállítása (hamis hangrendszerrel, Pi nélkül)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401  (sys.path: src/)

if not hasattr(os, "getuid"):          # Windows: a modul betöltésekor kell (IPC útvonal)
    os.getuid = lambda: 1000
import speaker  # noqa: E402

FULL = 65536
LOW = round(FULL * 0.1)


class FakeAudio:
    """A hangrendszer: az appnként megjegyzett hangerővel indítja az új hangfolyamot."""

    def __init__(self):
        self.streams = {}      # sorszám -> [app, csatornák]
        self.stored = {}       # app -> csatornák
        self.next = 1
        self.sets = []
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

    def sh(self, cmd, timeout=5):
        _ = timeout
        if cmd[0] == "playerctl":
            if cmd[1] == "-l":
                return 0, "\n".join(self.mpris)
            if cmd[3] == "status":
                return 0, self.mpris[cmd[2]]
            self.mpris[cmd[2]] = {"pause": "Paused", "play": "Playing"}[cmd[3]]
            return 0, ""
        if self.down:
            return 1, ""
        if "list" in cmd:
            out, self.stale = self.stale or self.listing(), None
            return 0, out
        idx = int(cmd[2])
        self.sets.append(idx)
        if idx not in self.streams:
            return 1, ""
        self.set(idx, [int(v) for v in cmd[3:]])
        return 0, ""


class DuckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pth-unit-duck-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.a = FakeAudio()
        self.path = os.path.join(self.tmp, "duck.json")
        for p in (mock.patch.object(speaker, "sh", self.a.sh),
                  mock.patch.object(speaker, "DUCK_PATH", self.path),
                  mock.patch.object(speaker, "_ducking", None),
                  mock.patch.object(speaker.time, "sleep"),
                  mock.patch.object(speaker.log, "disabled", True)):
            p.start()
            self.addCleanup(p.stop)
        self.watch = speaker.StreamWatch()
        self.addCleanup(self.watch.stop)

    def duck(self, mode="duck", level=10):
        d = speaker.Ducker(mode, level)
        d.start()
        return d

    def restart(self):
        """A szolgáltatás leállt (kilőve), és újraindult: csak a lemezen lévő marad meg."""
        speaker._ducking = None
        self.watch._check()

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
                self.watch._check()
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
                self.watch._check()
                self.assert_full(n)

    def test_new_stream_during_is_ducked(self):
        d = self.duck()
        i = self.a.new("Rádió", [30000, 30000])
        self.watch._check()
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
        self.watch._check()
        self.assertEqual(self.a.vol(n), [50000, 50000])

    def test_killed_then_ducked_again(self):
        i = self.a.new("Rádió", [50000, 50000])
        self.duck()
        speaker._ducking = None
        d = self.duck(level=20)
        self.assert_low(i, 10000)
        d.stop()
        self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_already_stuck_android(self):
        self.a.stored["Waydroid"] = [LOW, LOW]
        i = self.a.new("Waydroid")
        self.watch._check()
        self.assert_full(i)
        self.a.sets.clear()
        self.watch._check()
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
        self.watch._check()
        self.assert_low(i)
        self.assertEqual(self.a.sets, [])

    def test_manual_change_during_is_kept(self):
        i = self.a.new("Chromium")
        d = self.duck()
        self.a.set(i, [20000, 20000])
        self.watch._check()
        d.stop()
        self.assertEqual(self.a.vol(i), [20000, 20000])

    def test_two_streams_of_one_app(self):
        a, b = self.a.new("Chromium", [FULL, FULL]), self.a.new("Chromium", [20000, 20000])
        self.duck().stop()
        self.assert_full(a)
        self.assertEqual(self.a.vol(b), [20000, 20000])

    def test_own_stream_untouched(self):
        i = self.a.new(speaker.OWN_APP)
        d = self.duck()
        self.watch._check()
        self.assert_full(i)
        d.stop()

    def test_pause_mode(self):
        i = self.a.new("Chromium")
        self.a.mpris = {"chromium": "Playing"}
        d = self.duck("pause")
        self.assertEqual(self.a.mpris, {"chromium": "Paused"})
        self.assert_full(i)
        n = self.a.new("Rádió")
        self.watch._check()
        self.assert_low(n)
        d.stop()
        self.assertEqual(self.a.mpris, {"chromium": "Playing"})
        self.assert_full(i)
        self.assert_full(n)

    def test_pause_mode_without_player_ducks(self):
        i = self.a.new("Waydroid")
        d = self.duck("pause")
        self.assert_low(i)
        d.stop()
        self.assert_full(i)

    def test_audio_system_down_at_end(self):
        i = self.a.new("Rádió", [50000, 50000])
        d = self.duck()
        self.a.down = True
        d.stop()
        self.a.down = False
        self.watch._check()
        self.assertEqual(self.a.vol(i), [50000, 50000])

    def test_other_process_ducking(self):
        """A Beállítások próbahangja alatt a szolgáltatás figyelője nem állít vissza semmit."""
        i = self.a.new("Rádió")
        d = self.duck()
        speaker._ducking = None
        with mock.patch.object(speaker, "_held_elsewhere", return_value=True):
            self.watch._check()
        self.assert_low(i)
        d.stop()
        self.assert_full(i)

    def test_broken_state_file(self):
        for text in ("", "{", "{}", "[1]", '[{"key": "x"}]'):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)
            i = self.a.new("Rádió")
            self.duck().stop()
            self.assert_full(i)


if __name__ == "__main__":
    unittest.main()
