"""speaker.py: helyi hangfájl-cím szűrő, kliensszűrő, opcionális Bearer token (Pi nélkül)."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import _helpers  # noqa: F401  (sys.path: src/)

_TMP = tempfile.mkdtemp(prefix="pth-unit-speaker-")
os.environ["PTH_SPEAKER_CONFIG"] = os.path.join(_TMP, "speaker.json")
os.environ["PTH_SPEAKER_LAST"] = os.path.join(_TMP, "speaker-last.json")
import speaker  # noqa: E402

speaker.log.disabled = True


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


class TestLocalUrl(unittest.TestCase):
    def test_allowed(self):
        for u in ("http://192.168.1.10:8123/a.mp3", "https://10.0.0.5/x.wav", "http://172.16.3.4/a",
                  "http://homeassistant.local:8123/api/tts_proxy/x.mp3", "http://nas.lan/a.mp3",
                  "http://router.home.arpa/a", "http://nas/a.mp3", "http://[fd00::5]/a.mp3"):
            with self.subTest(u=u):
                self.assertTrue(speaker.local_url(u))

    def test_rejected(self):
        for u in ("http://127.0.0.1/a", "http://localhost:8123/a", "http://foo.localhost/a",
                  "http://[::1]/a", "http://[::ffff:127.0.0.1]/a", "http://169.254.10.1/a",
                  "http://[fe80::1]/a", "http://224.0.0.1/a", "http://0.0.0.0/a", "http://8.8.8.8/a",
                  "http://example.com/a.mp3", "ftp://192.168.1.2/a", "file:///etc/passwd",
                  "http://2130706433/a", "http://0x7f.1/a", "http://127.1/a", "http://017700000001/a",
                  "http://192.168.1.2:99999/a", "http:///a", "", "nem url"):
            with self.subTest(u=u):
                self.assertFalse(speaker.local_url(u))

    def test_extra_hosts(self):
        self.assertFalse(speaker.local_url("https://tts.example.com/a.mp3"))
        self.assertTrue(speaker.local_url("https://tts.example.com/a.mp3", ("tts.example.com",)))

    def test_client_allowed(self):
        for a in ("192.168.1.5", "10.1.2.3", "127.0.0.1", "::1", "fe80::1%wlan0", "100.64.0.1",
                  "::ffff:192.168.1.5"):
            self.assertTrue(speaker.client_allowed(a), a)
        for a in ("8.8.8.8", "2001:4860:4860::8888", "224.0.0.1", "0.0.0.0", "x"):
            self.assertFalse(speaker.client_allowed(a), a)


class _Player:
    state = "idle"

    def __init__(self):
        self.calls = []

    def stop(self):
        self.calls.append("stop")


class TestToken(unittest.TestCase):
    def serve(self, token):
        cfg = speaker.load_config(os.environ["PTH_SPEAKER_CONFIG"])
        cfg["token"] = token
        player = _Player()
        srv = speaker.SpeakerHTTPServer(("127.0.0.1", 0), speaker.make_handler(cfg, player))
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        return srv.server_address[1], player

    def req(self, port, path="/status", token=None, method="GET", body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Content-Type": "application/json"}
        if token is not None:
            h["Authorization"] = token
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_no_token_configured_is_open(self):
        port, _p = self.serve("")
        self.assertEqual(self.req(port)[0], 200)

    def test_token_required(self):
        port, player = self.serve("titok-123")
        self.assertEqual(self.req(port)[0], 401)
        self.assertEqual(self.req(port, token="Bearer rossz")[0], 401)
        self.assertEqual(self.req(port, token="Bearer titok-12")[0], 401)
        self.assertEqual(self.req(port, token="titok-123")[0], 401, "Bearer előtag nélkül")
        self.assertEqual(self.req(port, "/stop", method="POST", body={})[0], 401)
        self.assertEqual(player.calls, [], "jogosulatlan kérés nem ér a lejátszóhoz")
        self.assertEqual(self.req(port, token="Bearer titok-123")[0], 200)
        self.assertEqual(self.req(port, token="bearer   titok-123 ")[0], 200, "kis-nagybetű, szóköz")
        self.assertEqual(self.req(port, "/stop", token="Bearer titok-123", method="POST", body={})[0], 200)
        self.assertEqual(player.calls, ["stop"])

    def test_status_does_not_tell_who_sent_the_last_one(self):
        path = os.path.join(_TMP, "utolso.json")
        with mock.patch.object(speaker, "LAST_PLAY_PATH", path):
            speaker.record_last_play("192.0.2.7")
            self.assertEqual(speaker.load_last_play()["ip"], "192.0.2.7", "a felület belülről olvassa")
            if os.name == "posix":
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            port, _p = self.serve("")
            data = self.req(port)[1]
            self.assertNotIn(b"192.0.2.7", data)
            self.assertEqual(sorted(json.loads(data)["last"]), ["epoch", "kind", "time"])
            os.remove(path)
            self.assertIsNone(json.loads(self.req(port)[1])["last"])

    def test_play_rejects_non_local_url(self):
        port, _p = self.serve("")
        st, data = self.req(port, "/play", method="POST", body={"media_url": "http://8.8.8.8/a.mp3"})
        self.assertEqual(st, 400)
        self.assertIn("helyi", json.loads(data)["message"])

    def test_config_normalised(self):
        p = os.path.join(_TMP, "cfg-test.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"token": "  abc  ", "port": 80, "volume": 500, "duck_mode": "x",
                       "allowed_hosts": ["TTS.Example.COM"]}, f)
        cfg = speaker.load_config(p)
        self.assertEqual(cfg["token"], "abc")
        self.assertEqual(cfg["port"], 1024)
        self.assertEqual(cfg["volume"], 100)
        self.assertEqual(cfg["duck_mode"], "pause")
        self.assertEqual(cfg["allowed_hosts"], ["tts.example.com"])
        with open(p, "w", encoding="utf-8") as f:
            f.write("{sérült")
        self.assertEqual(speaker.load_config(p)["token"], "", "sérült fájl: alapértékek, token nélkül")

    def test_duck_level_migration_and_bounds(self):
        p = os.path.join(_TMP, "duck-mig.json")
        cases = [
            ({}, 50),                  # hiányzó → új alap
            ({"duck_level": 10}, 50),  # régi alap → új alap
            ({"duck_level": 0}, 20),   # 20% alatti saját érték → 20
            ({"duck_level": 5}, 20),
            ({"duck_level": 15}, 20),
            ({"duck_level": 20}, 20),  # saját értékek maradnak
            ({"duck_level": 35}, 35),
            ({"duck_level": 50}, 50),
            ({"duck_level": 80}, 80),
            ({"duck_level": 95}, 80),  # felső határ 80
            ({"duck_level": "rossz"}, 50),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                self.assertEqual(speaker.load_config(p)["duck_level"], expected)
        # save_config már nem migrál: 20–80 közé szorít
        self.assertEqual(speaker.save_config({"duck_level": 10}, p)["duck_level"], 20)
        self.assertEqual(speaker.save_config({"duck_level": 95}, p)["duck_level"], 80)
        self.assertEqual(speaker.save_config({"duck_level": 50}, p)["duck_level"], 50)

    def test_effective_volume_multiplication(self):
        p = speaker.Player({"volume": 80})
        self.assertEqual(p._effective_volume(None), 80)
        self.assertEqual(p._effective_volume(50), 40)
        self.assertEqual(p._effective_volume(100), 80)
        self.assertEqual(p._effective_volume(0), 0)
        self.assertEqual(p._effective_volume(150), 80)
        self.assertEqual(p._effective_volume(25, raw=True), 80)
        p2 = speaker.Player({"volume": 100})
        self.assertEqual(p2._effective_volume(75), 75)

    def test_mpv_cmd_and_test_sample_share_filter(self):
        cmd = speaker.Player._mpv_cmd(75, "-")
        self.assertIn(f"--af={speaker.SPEECH_AF}", cmd)
        self.assertIn("--audio-client-name=pi5-touch-home-speaker", cmd)
        self.assertIn("--volume=75", cmd)
        seen = []

        class _FakeDucker:
            def __init__(self, *_a):
                pass

            def start(self):
                pass

            def stop(self):
                pass

        def fake_run(c, **kw):
            seen.append(c)
            # a bemondás nem veheti át a mellette szóló, lehalkított mpv megjegyzett hangerejét
            self.assertIn("state.restore-props = false", kw["env"]["PIPEWIRE_PROPS"])
            return mock.Mock(returncode=0, stderr="")

        with mock.patch.object(speaker, "make_test_wav", return_value="/tmp/t.wav"), \
             mock.patch.object(speaker, "Ducker", _FakeDucker), \
             mock.patch.object(speaker, "record_last_play"), \
             mock.patch.object(speaker.subprocess, "run", side_effect=fake_run):
            ok, _msg = speaker.play_test_sample({"volume": 65, "duck_mode": "duck", "duck_level": 50})
        self.assertTrue(ok)
        self.assertEqual(len(seen), 1)
        self.assertIn(f"--af={speaker.SPEECH_AF}", seen[0])
        self.assertIn("--audio-client-name=pi5-touch-home-speaker", seen[0])
        self.assertIn("--volume=65", seen[0])


class TestSafeLogUrl(unittest.TestCase):
    def test_strips_query_userinfo_and_fragment(self):
        out = speaker._safe_log_url(
            "http://user:pw123@192.168.1.5:8123/api/tts_proxy/abc.mp3?authSig=secret&token=tok#part"
        )
        self.assertEqual(out, "http://192.168.1.5:8123/api/tts_proxy/abc.mp3?[REJTVE:query]")
        self.assertNotIn("secret", out)
        self.assertNotIn("tok", out)
        self.assertNotIn("pw123", out)
        self.assertEqual(speaker._safe_log_url("http://192.168.1.5:8123/ok.wav"), "http://192.168.1.5:8123/ok.wav")


class TestMakeTestWavS08(unittest.TestCase):
    def test_parallel_make_test_wav_uses_unique_tmp_and_cleans_up(self):
        import concurrent.futures
        import tempfile
        import wave

        with tempfile.TemporaryDirectory() as td:
            out_p = os.path.join(td, "test.wav")

            def _gen(_idx):
                try:
                    return speaker.make_test_wav(out_p)
                except PermissionError:
                    # Windows NTFS párhuzamos os.replace ugyanarra a célra WinError 5-öt adhat;
                    # POSIX-on (Pi) az atomi rename soha nem dob ilyet.
                    if os.name == "nt":
                        return out_p
                    raise

            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                results = list(ex.map(_gen, range(6)))
            self.assertTrue(all(r == out_p for r in results))
            self.assertTrue(os.path.isfile(out_p))
            with wave.open(out_p, "rb") as w:
                self.assertEqual(w.getnchannels(), 1)
                self.assertGreater(w.getnframes(), 0)
            leftover = [f for f in os.listdir(td) if f.startswith(".test.")]
            self.assertEqual(leftover, [])

        # Hiba esetén a tmp fájl törlődjön
        with tempfile.TemporaryDirectory() as td:
            out_p = os.path.join(td, "fail.wav")
            orig_replace = speaker.os.replace
            speaker.os.replace = lambda _a, _b: (_ for _ in ()).throw(OSError("disk full"))
            try:
                with self.assertRaises(OSError):
                    speaker.make_test_wav(out_p)
            finally:
                speaker.os.replace = orig_replace
            self.assertEqual([f for f in os.listdir(td) if f.startswith(".test.")], [])


if __name__ == "__main__":
    unittest.main()
