#!/usr/bin/env python3
"""Pi5 Touch Home – kattanások kérése a billentyűhangtól (GTK nélkül).

A hangot a mindig futó `keyclick.py` adja ki a nyitva tartott hangfolyamán: ő követi a kimenetet, a Billentyűhang kapcsolóját
és hangerejét. Itt csak egy helyi foglalat van. Amíg a kapcsolat él, a hangfolyam nyitva áll; ha megszűnik (a lap becsukódott,
vagy a felület leállt), magától bezárul.
"""
import os
import socket
import time

RETRY_S = 1.0
# Gyors pörgésnél két kattanás között legalább ennyi idő telik el, és a hang ennyi érték/mp fölött halkul
GAP_S = 0.042
LOUD_UNTIL, QUIET_FROM, QUIET = 10.0, 45.0, 0.35


def sock_path():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.environ.get("PTH_CLICKS_SOCK") or os.path.join(rt, "pi5-touch-home", "clicks.sock")


def message(voice, gain, t0):
    return f"{voice} {gain:.3f} {t0:.6f}".encode("ascii")


def parse(data):
    """(hang neve, erőssége 0–1, a mozdulat ideje) egy üzenetből; None, ha hibás."""
    try:
        voice, gain, t0 = data.decode("ascii").split()
        gain, t0 = float(gain), float(t0)
    except ValueError:
        return None
    return (voice, gain, t0) if 0 < gain <= 1 else None


class Ratchet:
    """Eldönti, mikor és milyen erősen kattan egy dob: gyors pörgésnél ritkábban és halkabban."""

    def __init__(self):
        self.last = -1e9

    def gain(self, now, speed):
        """A kattanás erőssége `speed` érték/mp sebességnél; 0: ez most kimarad."""
        if now - self.last < GAP_S:
            return 0.0
        self.last = now
        part = (abs(speed) - LOUD_UNTIL) / (QUIET_FROM - LOUD_UNTIL)
        return 1.0 - (1.0 - QUIET) * min(1.0, max(0.0, part))


class Clicks:
    def __init__(self, path=None):
        self.path, self.sock, self.wanted, self.tried = path, None, False, -1e9

    def open(self):
        self.wanted = True
        if self.sock is not None:
            return
        self.tried = time.monotonic()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            s.setblocking(False)
            s.connect(self.path or sock_path())
            self.sock = s
        except OSError:                     # a billentyűhang épp újraindul: a mozdulat hang nélkül megy tovább
            s.close()

    def close(self):
        self.wanted = False
        s, self.sock = self.sock, None
        if s is not None:
            s.close()

    def play(self, voice, gain=1.0):
        now = time.monotonic()
        if self.sock is None and self.wanted and now - self.tried >= RETRY_S:
            self.open()
        if self.sock is None or gain <= 0:
            return
        try:
            self.sock.send(message(voice, gain, now))
        except BlockingIOError:
            pass
        except OSError:
            s, self.sock = self.sock, None
            s.close()
