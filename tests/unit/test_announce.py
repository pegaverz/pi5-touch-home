"""32: a bemondás szövege – tisztítás, átadás a Kezdőlapnak, mi mikor látszik, és hogy a szöveg nem kerül naplóba."""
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
    return {"id": cid, "title": title, "text": text or f"szöveg {cid}", "level": level}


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
                    b'{"ev":"start","id":"1"}'):
            self.assertIsNone(announce.parse(raw), raw)
        msg = {"ev": "start", **card("1", "critical")}
        self.assertEqual(announce.parse(json.dumps(msg).encode()), msg)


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
        self.ev("end", "1")
        self.assertEqual(self.after(4.9), "1")
        self.assertIsNone(self.after(0.2))

    def test_lost_end_does_not_leave_the_card_forever(self):
        self.ev("start", "1")
        self.assertIsNone(self.after(announce.MAX_SOUND_S + 1))
        self.assertGreater(announce.MAX_SOUND_S, speaker.MAX_PLAY_SECONDS)

    def test_without_sound_ten_seconds(self):
        self.ev("fail", "1")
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
        for p in (mock.patch.object(announce, "send", lambda ev, c=None, path=None: self.sent.append((ev, c["id"]))),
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
        self.assertEqual(self.sent, [("start", "1"), ("fail", "1")])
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


class RequestTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.plays = [], []
        p = mock.patch.object(announce, "send", lambda ev, c=None, path=None: self.sent.append((ev, c["text"])))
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
