"""Valódi érintés a kijelző eseményfájljába írva (élő próbákhoz): a labwc és a lisgd is ezt olvassa.

Az input csoport tagja írhatja; nem kell hozzá root és uinput."""
import fcntl
import glob
import os
import struct
import time

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
BTN_TOUCH = 0x14A
ABS_X, ABS_Y, MT_SLOT, MT_X, MT_Y, MT_ID = 0x00, 0x01, 0x2F, 0x35, 0x36, 0x39


def _abs_range(fd, code):
    buf = fcntl.ioctl(fd, 0x80184540 + code, bytes(24))      # EVIOCGABS
    _val, lo, hi = struct.unpack("6i", buf)[:3]
    return lo, hi


def find_device():
    for p in sorted(glob.glob("/dev/input/event*")):
        try:
            fd = os.open(p, os.O_RDWR)
        except OSError:
            continue
        try:
            lo, hi = _abs_range(fd, MT_X)
            if hi > lo:
                return p
        except OSError:
            pass
        finally:
            os.close(fd)
    return None


class Touch:
    """Egyujjas érintés a képernyő képpontjaiban (sw × sh)."""

    def __init__(self, sw, sh, path=None):
        self.path = path or find_device()
        if not self.path:
            raise OSError("nincs írható érintőképernyő")
        self.fd = os.open(self.path, os.O_RDWR)
        self.sw, self.sh = sw, sh
        self.rx, self.ry = _abs_range(self.fd, MT_X), _abs_range(self.fd, MT_Y)
        self.tid = 100

    def _emit(self, *evs):
        out = b"".join(struct.pack("qqHHi", 0, 0, t, c, v) for t, c, v in (*evs, (EV_SYN, 0, 0)))
        os.write(self.fd, out)

    def _pos(self, x, y):
        px = round(self.rx[0] + (self.rx[1] - self.rx[0]) * max(0, min(self.sw - 1, x)) / self.sw)
        py = round(self.ry[0] + (self.ry[1] - self.ry[0]) * max(0, min(self.sh - 1, y)) / self.sh)
        return ((EV_ABS, MT_X, px), (EV_ABS, MT_Y, py), (EV_ABS, ABS_X, px), (EV_ABS, ABS_Y, py))

    def down(self, x, y):
        self.tid += 1
        self._emit((EV_ABS, MT_SLOT, 0), (EV_ABS, MT_ID, self.tid), *self._pos(x, y), (EV_KEY, BTN_TOUCH, 1))

    def move(self, x, y):
        self._emit((EV_ABS, MT_SLOT, 0), *self._pos(x, y))

    def up(self):
        self._emit((EV_ABS, MT_SLOT, 0), (EV_ABS, MT_ID, -1), (EV_KEY, BTN_TOUCH, 0))

    def tap(self, x, y, hold=0.06):
        self.down(x, y)
        time.sleep(hold)
        self.up()

    def swipe(self, x0, y0, x1, y1, dur=0.2):
        """Egyenes húzás kb. 100 Hz-es mintákkal, mint a valódi kijelzőnél."""
        n = max(3, int(dur / 0.01))
        self.down(x0, y0)
        try:
            for i in range(1, n + 1):
                time.sleep(dur / n)
                self.move(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n)
        finally:
            self.up()

    def close(self):
        os.close(self.fd)
