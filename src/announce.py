#!/usr/bin/env python3
"""Pi5 Touch Home – a bemondás szövege: tisztítás, átadás a Kezdőlapnak, és hogy mikor mi látszik (GTK nélkül).

A hangot a speaker.py játssza le, a feliratot a Kezdőlap teszi ki (announce_caption.py), a szavak idejét
az announce_timing.py számolja. A hangszóró és a Kezdőlap közt egy helyi socket van a felhasználó futásidejű mappájában: a szöveg így nem kerül se naplóba, se lemezre,
se egy parancs argumentumai közé. Ha a Kezdőlap nem fut, a küldés azonnal, némán elmarad.

Üzenetek:  start (megszólalt), pos (hol tart a hang), audio (a teljes hossza és a csendjei),
           end (véget ért), fail (nem szólalt meg, vagy hibával állt le),
           raise (új réteg takar, a felirat kerüljön fölé).
"""
import itertools
import json
import math
import os
import socket
import tempfile
import time
import unicodedata

LEVELS = ("info", "normal", "critical")
MAX_TEXT = 2000
MAX_TITLE = 80
AFTER_END_S = 5.0        # a hang vége után ennyivel tűnik el
NO_SOUND_S = 10.0        # ennyi ideig látszik, ha nincs hozzá hang
MAX_SOUND_S = 315.0      # ha a hang végéről nem jön hír (a hangszóró MAX_PLAY_SECONDS korlátja fölött)
MAX_CRITICALS = 5
MAX_AUDIO_S = 3600.0
MAX_SILENCES = 1000
MAX_MESSAGE = 64 * 1024

_ids = itertools.count(1)


# ------------------------------------------------------------------ szöveg
def clean_text(value, limit, multiline=True):
    """Egyszerű szöveg: vezérlő- és írásirány-karakterek nélkül, legfeljebb `limit` betű."""
    if not isinstance(value, str):
        return ""
    out = []
    # A korlát többszörösénél többet meg sem nézünk
    for ch in value[:limit * 4].replace("\r\n", "\n"):
        if ch in "\n\r\v\f\u0085\u2028\u2029":
            out.append("\n" if multiline else " ")
        elif ch == "\t":
            out.append(" ")
        elif unicodedata.category(ch) in ("Cc", "Cs", "Co") or ch in "\u200e\u200f\u061c\ufeff" \
                or "\u202a" <= ch <= "\u202e" or "\u2066" <= ch <= "\u2069":
            continue
        else:
            out.append(ch)
    lines = [" ".join(ln.split()) for ln in "".join(out).split("\n")]
    txt = "\n".join(lines).strip()
    while "\n\n\n" in txt:
        txt = txt.replace("\n\n\n", "\n\n")
    return txt if len(txt) <= limit else txt[:limit - 1].rstrip() + "…"


def _number(v, low, high):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and low <= v <= high


def from_request(body):
    """A /play kérés törzséből a felirat adatai; None, ha nincs kiírandó szöveg."""
    text = clean_text(body.get("text"), MAX_TEXT)
    if not text:
        return None
    level = body.get("level")
    level = level.strip().lower() if isinstance(level, str) else ""
    at = body.get("at")          # csak a saját üzeneteinkben van: mikor érkezett a bemondás
    return {
        "id": f"{os.getpid()}-{next(_ids)}",
        "at": int(at) if _number(at, 0, 2 ** 33) else int(time.time()),
        "title": clean_text(body.get("title"), MAX_TITLE, multiline=False),
        "text": text,
        "level": level if level in LEVELS else "info",
    }


# ------------------------------------------------------------------ átadás
def _rt_file(name):
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "pi5-touch-home", name)


def sock_path():
    return os.environ.get("PTH_ANNOUNCE_SOCK") or _rt_file("announce.sock")


def send(ev, card=None, path=None, **data):
    """Üzenet a Kezdőlapnak; nem vár és nem dob hibát. False, ha nem ment el."""
    msg = {"ev": ev, **data}
    if card is not None:
        msg.update(card if ev in ("start", "fail") else {"id": card["id"]})
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.setblocking(False)
            s.sendto(json.dumps(msg).encode("ascii"), path or sock_path())
        return True
    except (OSError, AttributeError):
        return False


def listen(path=None):
    """A Kezdőlap fogadó socketje (0600, a saját futásidejű mappában)."""
    p = path or sock_path()
    os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    try:
        os.unlink(p)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        s.bind(p)
        os.chmod(p, 0o600)
        s.setblocking(False)
    except OSError:
        s.close()
        raise
    return s


def _parse_audio(d):
    """A hang hossza és csendjei, ellenőrizve; None, ha hibás."""
    dur, sil = d.get("dur"), d.get("silences")
    if not _number(dur, 0.01, MAX_AUDIO_S) or not isinstance(sil, list) or len(sil) > MAX_SILENCES:
        return None
    last, out = 0.0, []
    for s in sil:
        if not (isinstance(s, list) and len(s) == 2 and _number(s[0], last, dur) and _number(s[1], s[0], dur)):
            return None
        out.append((float(s[0]), float(s[1])))
        last = s[1]
    return {"ev": "audio", "id": d["id"], "dur": float(dur), "silences": out}


def parse(data):
    """Beérkezett üzenet → dict, vagy None, ha hibás. A szöveget itt is megtisztítjuk."""
    try:
        d = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    ev = d.get("ev") if isinstance(d, dict) else None
    if ev == "raise":
        return {"ev": "raise"}
    if ev not in ("start", "pos", "audio", "end", "fail") or not isinstance(d.get("id"), str):
        return None
    if ev == "end":
        return {"ev": "end", "id": d["id"]}
    if ev == "audio":
        return _parse_audio(d)
    if ev == "pos":
        if not _number(d.get("pos"), -60, MAX_AUDIO_S) or not _number(d.get("t"), 0, 1e12):
            return None
        return {"ev": "pos", "id": d["id"], "pos": float(d["pos"]), "t": float(d["t"]), "paused": d.get("paused") is True}
    card = from_request(d)
    return None if card is None else {**card, "id": d["id"], "ev": ev}


# ------------------------------------------------------------------ mi látszik
class CardQueue:
    """A látható felirat, és a még nyugtázatlan kritikusok (a legutóbbi elöl)."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.cur = None
        self.live = False          # a hanggal együtt halad; különben a teljes szöveg áll kint
        self.heard = False         # elhangzott-e
        self.deadline = None       # mikor tűnik el magától; None: koppintásig marad
        self.criticals = []
        self.started = None        # az utoljára megszólalt bemondás azonosítója

    def _show(self, card, seconds, live=False):
        self.cur, self.live, self.heard = card, live, live
        critical = card is not None and card["level"] == "critical"
        self.deadline = None if card is None or critical else self.clock() + seconds

    def _next(self):
        self._show(self.criticals[-1] if self.criticals else None, 0)

    def handle(self, msg):
        """start / end / fail feldolgozása."""
        ev = msg["ev"]
        if ev == "end" or (ev == "fail" and msg["id"] == self.started):
            # Vége, vagy menet közben állt le hibával: a már bezárt felirat nem jön vissza
            if self.cur is not None and self.cur["id"] == msg["id"]:
                self.live = False
                self.heard = ev == "end"
                if self.deadline is not None:
                    self.deadline = self.clock() + (AFTER_END_S if ev == "end" else NO_SOUND_S)
            return
        if ev == "start":
            self.started = msg["id"]
        card = {k: msg[k] for k in ("id", "at", "title", "text", "level")}
        if card["level"] == "critical":
            # Ugyanaz a riasztás ismételve egy marad: egy koppintás elég hozzá
            self.criticals = [c for c in self.criticals
                              if (c["title"], c["text"]) != (card["title"], card["text"])]
            self.criticals = (self.criticals + [card])[-MAX_CRITICALS:]
        self._show(card, MAX_SOUND_S if ev == "start" else NO_SOUND_S, live=ev == "start")

    def tap(self):
        """Koppintás: a látható felirat bezárása (kritikusnál ez a nyugtázás)."""
        if self.cur is not None:
            self.criticals = [c for c in self.criticals if c["id"] != self.cur["id"]]
        self._next()

    def expire(self):
        """True, ha a felirat ideje letelt (és a következő lépett a helyére)."""
        if self.deadline is None or self.clock() < self.deadline:
            return False
        self._next()
        return True

    def clear(self):
        self.criticals = []
        self._show(None, 0)


# ------------------------------------------------------------------ a nyugtázatlan kritikusok megőrzése
def _pending_path():
    return _rt_file("announce-pending.json")


def save_pending(cards, path=None):
    """A Kezdőlap újraindulását (frissítés, felbontásváltás) is túléli a kritikus felirat. A futásidejű
    mappa a memóriában van: lemezre nem kerül, kikapcsoláskor eltűnik."""
    p = path or _pending_path()
    try:
        if not cards:
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass
            return
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".announce.", dir=os.path.dirname(p))   # 0600
        with os.fdopen(fd, "w", encoding="ascii") as f:
            json.dump(cards, f)
        os.replace(tmp, p)
    except (OSError, AttributeError):
        pass


def load_pending(path=None):
    try:
        with open(path or _pending_path(), encoding="ascii") as f:
            data = json.load(f)
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for d in data if isinstance(data, list) else ():
        card = from_request(d) if isinstance(d, dict) else None
        if card is not None and isinstance(d.get("id"), str) and card["level"] == "critical":
            out.append({**card, "id": d["id"]})
    return out[-MAX_CRITICALS:]
