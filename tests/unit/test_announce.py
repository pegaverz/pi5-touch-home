"""32–33: a bemondás szövege – tisztítás, átadás a Kezdőlapnak, mi mikor látszik, és hogy a szöveg nem kerül naplóba."""
import http.client
import io
import json
import logging
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

import _helpers  # noqa: F401
import announce
import settings

_TMP = tempfile.mkdtemp(prefix="pth-unit-announce-")
os.environ.setdefault("PTH_SPEAKER_CONFIG", os.path.join(_TMP, "speaker.json"))
os.environ.setdefault("PTH_SPEAKER_LAST", os.path.join(_TMP, "speaker-last.json"))
if not hasattr(os, "getuid"):          # Windows
    os.getuid = lambda: 1000
import speaker  # noqa: E402


def card(cid, level="info", text=None, title=""):
    return {"id": cid, "at": 1700000000, "title": title, "text": text or f"szöveg {cid}", "level": level}


class CleanTextTest(unittest.TestCase):
    def test_plain_text_only(self):
        self.assertEqual(announce.clean_text("  a\tb \r\n\r\n\r\n\r\nc\x00\x1b[31m\x7f ", 99), "a b\n\nc[31m")
        self.assertEqual(announce.clean_text("a\u202eb\u2066c\ufeff\ud800", 99), "abc")
        self.assertEqual(announce.clean_text("<b>5 < 6 & 7</b>", 99), "<b>5 < 6 & 7</b>", "a jelölés betű szerint marad")
        self.assertEqual(announce.clean_text("egy\nkettő", 99, multiline=False), "egy kettő")

    def test_limits_and_types(self):
        long = announce.clean_text("á" * 9000, announce.MAX_TEXT)
        self.assertEqual(len(long), announce.MAX_TEXT)
        self.assertTrue(long.endswith("…"))
        for v in (None, 5, True, ["a"], {"a": 1}):
            self.assertEqual(announce.clean_text(v, 9), "")

    def test_request_fields(self):
        for body in ({}, {"text": ""}, {"text": " \n\x00"}, {"text": 5}, {"title": "cím"}):
            self.assertIsNone(announce.from_request(body))
        for level, want in ((None, "info"), ("x", "info"), (3, "info"), ("normal", "normal"), (" Critical ", "critical")):
            self.assertEqual(announce.from_request({"text": "a", "level": level})["level"], want)
        a, b = (announce.from_request({"text": "a"}) for _ in range(2))
        self.assertNotEqual(a["id"], b["id"])

    def test_parse_rejects_garbage(self):
        for raw in (b"", b"\xff", b"[]", b'{"ev":"x"}', b'{"ev":"start","text":"a"}', b'{"ev":"end"}',
                    b'{"ev":"start","id":"1"}', b'{"ev":"pos","id":"1","pos":NaN,"t":1}', b'{"ev":"pos","id":"1","t":1}',
                    b'{"ev":"audio","id":"1","dur":2,"silences":[[1,0.5]]}', b'{"ev":"audio","id":"1","dur":2,"silences":[[1,3]]}',
                    b'{"ev":"audio","id":"1","dur":0,"silences":[]}', b'{"ev":"audio","id":"1","dur":2}'):
            self.assertIsNone(announce.parse(raw), raw)
        msg = {"ev": "start", **card("1", "critical")}
        self.assertEqual(announce.parse(json.dumps(msg).encode()), msg)
        msg = {"ev": "pos", "id": "1", "pos": 1.5, "t": 9.0, "paused": True}
        self.assertEqual(announce.parse(json.dumps(msg).encode()), msg)
        self.assertEqual(announce.parse(b'{"ev":"audio","id":"1","dur":2,"silences":[[0,0.1],[1,2]],"text":"x"}'),
                         {"ev": "audio", "id": "1", "dur": 2.0, "silences": [(0.0, 0.1), (1.0, 2.0)]})


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.q = announce.CardQueue(clock=lambda: self.now)

    def ev(self, ev, *a, **kw):
        self.q.handle({"ev": ev, **card(*a, **kw)})

    def after(self, seconds):
        self.now += seconds
        self.q.expire()
        return self.q.cur and self.q.cur["id"]

    def test_stays_while_sounding_then_five_seconds(self):
        self.ev("start", "1")
        self.assertEqual(self.after(200), "1")
        self.assertTrue(self.q.live)
        self.ev("end", "1")
        self.assertEqual((self.q.live, self.q.heard), (False, True), "a végén a teljes szöveg áll kint")
        self.assertEqual(self.after(4.9), "1")
        self.assertIsNone(self.after(0.2))

    def test_lost_end_does_not_leave_the_card_forever(self):
        self.ev("start", "1")
        self.assertIsNone(self.after(announce.MAX_SOUND_S + 1))
        self.assertGreater(announce.MAX_SOUND_S, speaker.MAX_PLAY_SECONDS)

    def test_without_sound_ten_seconds(self):
        self.ev("fail", "1")
        self.assertEqual((self.q.live, self.q.heard), (False, False))
        self.assertEqual(self.after(9.9), "1")
        self.assertIsNone(self.after(0.2))

    def test_sound_breaking_midway(self):
        self.ev("start", "1")
        self.ev("fail", "1")
        self.assertEqual(self.after(9.9), "1")
        self.assertIsNone(self.after(0.2))
        self.ev("start", "2")
        self.q.tap()
        self.ev("fail", "2")
        self.assertIsNone(self.q.cur, "a bezárt kártya nem jön vissza")

    def test_new_one_replaces_and_old_end_is_ignored(self):
        self.ev("start", "1")
        self.ev("start", "2")
        self.ev("end", "1")
        self.assertEqual(self.after(60), "2")

    def test_critical_waits_for_a_tap(self):
        self.ev("start", "1", "critical")
        self.ev("end", "1", "critical")
        self.assertFalse(self.q.live)
        self.assertEqual(self.after(9999), "1")
        self.q.tap()
        self.assertIsNone(self.q.cur)
        self.assertEqual(self.q.criticals, [])

    def test_critical_returns_after_the_next_one(self):
        for close in ("idő", "koppintás"):
            self.ev("start", "1", "critical")
            self.ev("start", "2", "normal")
            self.assertEqual(self.q.cur["id"], "2")
            self.ev("end", "2")
            if close == "idő":
                self.assertEqual(self.after(5.1), "1")
            else:
                self.q.tap()
            self.assertEqual(self.after(9999), "1", close)
            self.q.tap()
            self.assertIsNone(self.q.cur)

    def test_several_criticals_each_need_a_tap_but_repeats_do_not(self):
        self.ev("start", "1", "critical", text="víz")
        self.ev("start", "2", "critical", text="füst")
        self.ev("start", "3", "critical", text="víz")
        self.assertEqual([c["id"] for c in self.q.criticals], ["2", "3"])
        self.q.tap()
        self.assertEqual(self.q.cur["id"], "2")
        self.q.tap()
        self.assertIsNone(self.q.cur)
        for i in range(20):
            self.ev("fail", f"k{i}", "critical")
        self.assertEqual(len(self.q.criticals), announce.MAX_CRITICALS)

    def test_clear(self):
        self.ev("start", "1", "critical")
        self.q.clear()
        self.assertIsNone(self.q.cur)
        self.assertEqual(self.q.criticals, [])


class PendingTest(unittest.TestCase):
    def test_only_criticals_come_back(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x", "pending.json")
            self.assertEqual(announce.load_pending(p), [])
            crit = card("1", "critical", text="ő <b>")
            announce.save_pending([crit, card("2")], p)
            if os.name == "posix":
                self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
            self.assertEqual(announce.load_pending(p), [crit])
            announce.save_pending([], p)
            self.assertFalse(os.path.exists(p))
            with open(p, "w", encoding="ascii") as f:
                f.write("{rossz")
            self.assertEqual(announce.load_pending(p), [])


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "nincs unix socket")
class SocketTest(unittest.TestCase):
    def test_round_trip_and_nobody_listening(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.sock")
            self.assertFalse(announce.send("raise", path=p))
            with announce.listen(p) as s:
                self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
                c = card("1", "critical", text="ű" * announce.MAX_TEXT, title="cím")
                self.assertTrue(announce.send("start", c, path=p))
                self.assertEqual(announce.parse(s.recv(announce.MAX_MESSAGE)), {"ev": "start", **c})
                self.assertTrue(announce.send("end", c, path=p))
                self.assertEqual(json.loads(s.recv(announce.MAX_MESSAGE)), {"ev": "end", "id": "1"})
                self.assertTrue(announce.send("pos", c, path=p, pos=1.0, t=2.0, paused=False))
                self.assertEqual(announce.parse(s.recv(announce.MAX_MESSAGE)),
                                 {"ev": "pos", "id": "1", "pos": 1.0, "t": 2.0, "paused": False})
                self.assertTrue(announce.send("raise", path=p))
                self.assertEqual(announce.parse(s.recv(announce.MAX_MESSAGE)), {"ev": "raise"})
            self.assertFalse(announce.send("raise", path=p), "a Kezdőlap leállt")


class _Proc:
    """Azonnal végző hamis mpv."""
    code = 0

    def __init__(self, *_a, **_kw):
        self.returncode = type(self).code
        self.stderr = io.BytesIO(b"hiba")
        self.stdin = io.BytesIO()

    def poll(self):
        return self.returncode


class PlayerTest(unittest.TestCase):
    """Mikor mit küld a hangszóró a Kezdőlapnak."""

    def setUp(self):
        self.sent = []
        _Proc.code = 0
        self.addCleanup(setattr, speaker.log, "disabled", speaker.log.disabled)
        speaker.log.disabled = False
        for p in (mock.patch.object(announce, "send", lambda ev, c=None, path=None, **_d: self.sent.append((ev, c["id"]))),
                  mock.patch.object(speaker, "Ducker"),
                  mock.patch.object(speaker.subprocess, "Popen", _Proc),
                  mock.patch.object(speaker, "IPC_PATH", None)):
            p.start()
            self.addCleanup(p.stop)
        self.pl = speaker.Player(speaker.load_config(os.path.join(_TMP, "p.json")))
        self.pl.gen = 1

    def run_one(self, c, cancel=None):
        with self.assertLogs(speaker.log, "INFO") as logs:
            speaker.log.info("-")
            self.pl._run_one(1, "a.wav", None, local_file=True, card=c, cancel_ev=cancel)
        return "\n".join(logs.output)

    def test_played(self):
        self.run_one(card("1"))
        self.assertEqual(self.sent, [("start", "1"), ("end", "1")])

    def test_player_error(self):
        _Proc.code = 2
        out = self.run_one(card("1", text="titkos szöveg", title="titkos cím"))
        self.assertEqual(self.sent, [("fail", "1")])
        self.assertNotIn("titkos", out)

    def test_no_player(self):
        with mock.patch.object(speaker.subprocess, "Popen", side_effect=OSError("nincs mpv")):
            self.run_one(card("1"))
        self.assertEqual(self.sent, [("fail", "1")])

    def test_download_error(self):
        with mock.patch.object(speaker, "open_media", side_effect=OSError("nincs")), \
                self.assertLogs(speaker.log, "WARNING"):
            self.pl._run_one(1, "http://nas/a.mp3", None, card=card("1"))
        self.assertEqual(self.sent, [("fail", "1")])

    def test_replaced_before_sounding(self):
        ev = threading.Event()
        ev.set()
        self.run_one(card("1"), ev)
        self.assertEqual(self.sent, [])
        self.run_one(card("2", "critical"), ev)
        self.assertEqual(self.sent, [("fail", "2")], "a kritikus szövege nem veszhet el")

    def test_replaced_while_waiting(self):
        self.pl._worker = threading.current_thread()       # ne induljon munkaszál
        self.pl.play("a", None, card=card("1", "critical"))
        self.pl.play("b", None, card=card("2"))
        self.pl.play("c", None)
        self.assertEqual(self.sent, [("fail", "1")])
        self.pl.play("d", None, card=card("3", "critical"))
        self.pl.stop()
        self.assertEqual(self.sent, [("fail", "1"), ("fail", "3")])

    def test_without_text_nothing_is_sent(self):
        self.run_one(None)
        self.assertEqual(self.sent, [])


class FollowTest(unittest.TestCase):
    """A hang állásából mi jut el a felirathoz."""

    def setUp(self):
        self.sent, self.now = [], 50.0
        for p in (mock.patch.object(announce, "send", lambda ev, c=None, path=None, **d: self.sent.append((ev, d))),
                  mock.patch.object(speaker.time, "monotonic", lambda: self.now)):
            p.start()
            self.addCleanup(p.stop)
        self.f = speaker.SoundFollow(card("1"), "x.sock")

    def at(self, pos, step=0.2, paused=False):
        """A következő lekérdezés: az üzenetek nevei."""
        self.now += step
        self.sent.clear()
        with mock.patch.object(self.f, "_query", lambda: None if pos is None else (pos, self.now, paused)):
            self.f.poll()
        return [ev for ev, _d in self.sent]

    def test_starts_with_the_real_sound(self):
        self.f._answered = True
        self.assertEqual(self.at(None, 30), [], "amíg a hang töltődik, nincs felirat")
        self.assertEqual(self.at(-0.3), [])
        self.assertEqual(self.at(0.0), ["start", "pos"])

    def test_without_control_channel(self):
        self.assertEqual(self.at(None, 1), [])
        self.assertEqual(self.at(None, 4), ["start"])

    def test_reports_only_when_the_sound_is_elsewhere(self):
        self.at(0.0)
        self.assertEqual(self.at(0.2), [])
        self.assertEqual(self.at(0.41), [])
        self.assertEqual(self.at(0.41), ["pos"], "elakadt a letöltés")
        self.assertTrue(self.sent[0][1]["paused"])
        self.assertEqual(self.at(0.41), [])
        self.assertEqual(self.at(0.61), ["pos"])
        self.assertFalse(self.sent[0][1]["paused"])
        self.assertEqual(self.at(0.63, 0.02, paused=True), ["pos"], "szünet")
        self.assertEqual(self.at(3.0), ["pos"])

    def test_audio_goes_after_the_start_and_once(self):
        self.f.timing = (2.0, [(1.0, 1.2)])
        self.f._answered = True
        self.assertEqual(self.at(None), [])
        self.assertEqual(self.at(0.0), ["start", "audio", "pos"])
        self.assertEqual(self.at(0.2), [])

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "nincs unix socket")
    def test_reads_the_player(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "mpv.sock")
            f = speaker.SoundFollow(card("1"), p)
            self.assertIsNone(f._query(), "még nincs csatorna")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
                srv.bind(p)
                srv.listen(1)

                def serve():
                    con, _a = srv.accept()
                    with con:
                        con.recv(4096)
                        con.sendall(b'{"event":"x"}\n{"request_id":1,"error":"property unavailable"}\n{"data":false,"requ')
                        con.sendall(b'est_id":2,"error":"success"}\n')
                        con.recv(4096)
                        con.sendall(b'{"data":1.25,"request_id":1}\n{"data":true,"request_id":2}\n')
                t = threading.Thread(target=serve, daemon=True)
                t.start()
                self.assertIsNone(f._query(), "még nem szól")
                self.assertEqual(f._query(), (1.25, 50.0, True))
                t.join(5)
                self.assertIsNone(f._query(), "a lejátszó kilépett")

    def test_analysis_failure_is_silent(self):
        with mock.patch.object(speaker.subprocess, "run", side_effect=OSError("nincs mpv")):
            self.assertIsNone(speaker.analyze_sound(b"x"))
        with mock.patch.object(speaker.subprocess, "run", return_value=mock.Mock(returncode=2, stdout=b"")):
            self.assertIsNone(speaker.analyze_sound(b"x"))


class RequestTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.plays = [], []
        p = mock.patch.object(announce, "send", lambda ev, c=None, path=None, **_d: self.sent.append((ev, c["text"])))
        p.start()
        self.addCleanup(p.stop)
        self.pl = mock.Mock(state="SPEAKER_READY")
        self.pl.play = lambda *a, **kw: self.plays.append((a, kw))
        cfg = speaker.load_config(os.path.join(_TMP, "r.json"))
        self.srv = speaker.SpeakerHTTPServer(("127.0.0.1", 0), speaker.make_handler(cfg, self.pl))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.srv.shutdown(), self.srv.server_close()))

    def post(self, body):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        c.request("POST", "/play", json.dumps(body), {"Content-Type": "application/json"})
        r = c.getresponse()
        return r.status, json.loads(r.read())

    def test_text_is_optional(self):
        url = "http://192.0.2.1/a.mp3".replace("192.0.2.1", "nas")
        self.assertEqual(self.post({"media_url": url, "volume": 40}), (200, {"status": "ok"}))
        self.assertEqual(self.plays, [((url, 40), {})])
        self.assertEqual(self.post({"media_url": url, "text": "a", "title": "b", "level": "normal"}),
                         (200, {"status": "ok"}))
        got = self.plays[1][1]["card"]
        self.assertEqual((got["text"], got["title"], got["level"]), ("a", "b", "normal"))
        self.assertEqual(self.sent, [])

    def test_unusable_sound_still_shows_the_text(self):
        self.addCleanup(setattr, speaker.log, "disabled", speaker.log.disabled)
        speaker.log.disabled = False
        with self.assertLogs(speaker.log, logging.DEBUG) as logs:
            self.assertEqual(self.post({"media_url": "http://example.com/a.mp3", "text": "titkos"})[0], 400)
            self.assertEqual(self.post({"text": "titkos"})[1]["status"], "error")
        self.assertEqual(self.sent, [("fail", "titkos")] * 2)
        self.assertEqual(self.plays, [])
        self.assertNotIn("titkos", "\n".join(logs.output))


class SettingTest(unittest.TestCase):
    def test_on_by_default_and_kept(self):
        self.assertIs(settings._merge(settings.defaults(), {})["speaker"]["show_text"], True)
        self.assertIs(settings._merge(settings.defaults(), {"speaker": {"show_text": False}})["speaker"]["show_text"], False)
        self.assertIs(settings._merge(settings.defaults(), {"speaker": {"show_text": "x"}})["speaker"]["show_text"], True)


if __name__ == "__main__":
    unittest.main()
