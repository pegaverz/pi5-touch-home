#!/usr/bin/env python3
"""Koppintás vagy húzás? – a sáv gombjai csak koppintásra süljenek el.

A saját sáv (bar.py) maga dönti el, itt csak a billentyűzettel beszél (`BAR_HELLO`): soronként `1|0`, nyitva van-e, és
vissza `kb` (koppintás a gombján) vagy `hold` (hosszú nyomás). A többi a tartalék sávé:

A waybar már az ujj letételekor elindítja a gomb parancsát. Ez így jó: a Python indulása a koppintás
alatt lezajlik. A parancs viszont a hatása előtt itt megkérdezi, mi lett az érintésből (`tapped`), és ha
az ujj elmozdult, nem csinál semmit: a felhúzásból a lisgd csinál Kezdőlapot.

Az érintéseket az `osk_proxy.py` egyik szála olvassa (`BarTouch`), helyét csak memóriában, az utolsó
néhány érintésig tartja meg. Az egér (VNC) kattintása nem érintés, arra azonnal jön az igen.

A Kezdőlap ugyanezen a foglalaton feliratkozhat az alulról induló ujjra (`LIVE_HELLO`, lásd `live_home.py`):
soronként `d|m|u|c x y idő` (le, mozdul, fel, elveszett), csak amíg ilyen ujj lent van.

Ha a felhúzott ujj megállt, és ettől az Appváltó jött elő, a mozdulat el van használva (`note_spent`): a lisgd és a sáv
fölső csíkja az elengedésekor ugyanebből még egyet csinálna, azt a `nav.py` eldobja (`gesture_spent`)."""

import os
import select
import socket
import struct
import threading
import time

try:
    import event_log as pth_event_log
except Exception:  # pragma: no cover
    pth_event_log = None

MOVE_LIMIT = 24.0      # ennyi elmozdulásig koppintás (720 egység magas képen, kb. 6 mm)
MATCH_AFTER_S = 0.5    # a terhelt gépen később induló parancs is a már felengedett érintéshez tartozzon
START_SLACK_S = 0.03   # a folyamat indulási ideje századmásodpercre kerekített
WAIT_S = 15.0
GESTURE_ZONE = 50.0    # a lisgd szélsávja; a sáv ennél magasabb, a fölső csíkjáról induló húzást mi visszük Haza
GESTURE_MIN = 70.0
GESTURE_MAX_S = 2.0
SPENT_S = 0.3          # az elengedés után ennyi idővel még elindulhat az elhasznált mozdulat parancsa
ERR_SLEEP_S = 0.5      # ismétlődő hiba esetén ennyi szünet, hogy a szál ne pörögjön
ERR_LOG_INTERVAL_S = 60.0  # a naplóba percenként legfeljebb egy sor
LIVE_HELLO = b"live\n"
BAR_HELLO = b"bar\n"

EV_SYN, EV_ABS = 0, 3
SYN_REPORT, SYN_DROPPED = 0, 3
MT_SLOT, MT_X, MT_Y, MT_ID = 47, 53, 54, 57
EVENT = struct.Struct("<qqHHi")
EVIOCSCLOCKID = 0x400445A0
CLOCK_BOOTTIME = 7


def sock_path():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "pi5-touch-home", "bar-touch.sock")


def boot_now():
    return time.clock_gettime(CLOCK_BOOTTIME)


def process_start():
    """Mikor indult ez a folyamat (a rendszerindítás óta eltelt idő): ekkor nyomták meg a gombot."""
    with open("/proc/self/stat", encoding="ascii", errors="replace") as f:
        return int(f.read().rsplit(")", 1)[1].split()[19]) / os.sysconf("SC_CLK_TCK")


def tapped(timeout=WAIT_S):
    """Megvárja a gombot elindító érintés végét. Hamis, ha az ujj közben elhúzódott.
    Ha nincs kitől megkérdezni, a gomb működjön."""
    if os.environ.get("PTH_TEST"):
        return True
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(sock_path())
            s.sendall(f"{process_start():.3f}\n".encode())
            s.settimeout(timeout)
            return s.recv(1) != b"0"
    except TimeoutError:
        return False
    except (OSError, ValueError, AttributeError):
        return True


def spent_path():
    return os.path.join(os.path.dirname(sock_path()), "gesture-spent")


def note_spent(down, end=None):
    """A `down` időpontban letett ujj mozdulata már megtette a dolgát. `end`: eddig indulhat belőle parancs; amíg az ujj lent
    van, a lisgd időkorlátjából adódik, így egy elveszett elengedés sem némítja el a későbbi mozdulatokat."""
    end = down + GESTURE_MAX_S + SPENT_S if end is None else min(end, down + GESTURE_MAX_S + SPENT_S)
    try:
        with open(spent_path() + ".new", "w", encoding="ascii") as f:
            f.write(f"{down:.3f} {end:.3f}")
        os.replace(spent_path() + ".new", spent_path())
    except OSError:
        pass
    return end


def gesture_spent(start=None):
    """Elhasznált mozdulatból indult-e ez a parancs (`start`: a folyamat indulása)."""
    try:
        with open(spent_path(), encoding="ascii") as f:
            down, end = map(float, f.read().split())
        start = process_start() if start is None else start
        return down <= start + START_SLACK_S and start < end
    except (OSError, ValueError, AttributeError):
        return False


class Touch:
    """Egy ujj útja a letételtől a felengedésig (720 egység magas képre számolva)."""

    __slots__ = ("down", "up", "moved", "lost", "x0", "y0", "x", "y")

    def __init__(self, down, x, y):
        self.down, self.up, self.moved, self.lost = down, None, False, False
        self.x0, self.y0, self.x, self.y = x, y, x, y

    def move(self, x, y):
        self.x, self.y = x, y
        if (x - self.x0) ** 2 + (y - self.y0) ** 2 > MOVE_LIMIT ** 2:
            self.moved = True

    def verdict(self):
        """True: koppintás, False: húzás, None: még nem dőlt el."""
        if self.moved:
            return False
        return True if self.up is not None else None

    def is_missed_swipe_up(self):
        """Felhúzás a sáv fölső csíkjáról, amit a lisgd szélsávja már nem lát."""
        rise = self.y0 - self.y
        return (self.up is not None and self.y0 < 720.0 - GESTURE_ZONE and rise >= GESTURE_MIN
                and rise >= 0.4 * abs(self.x - self.x0) and self.up - self.down <= GESTURE_MAX_S)


class Panel:
    """Egy érintőkijelző eseményfolyama ujjanként (MT B protokoll)."""

    def __init__(self, x_range, y_range):
        self.xr, self.yr = x_range, y_range
        self.slot = 0
        self.slots = {}      # hely -> [nyers x, nyers y, azonosító, változott-e, Touch]

    def _cur(self):
        return self.slots.setdefault(self.slot, [None, None, -1, False, None])

    def feed(self, now, etype, code, value, width):
        """Egy esemény; a képkocka végén `(új érintések, eldőlt érintések)`, különben None."""
        if etype == EV_ABS:
            if code == MT_SLOT:
                self.slot = value
            elif code in (MT_X, MT_Y, MT_ID):
                c = self._cur()
                c[{MT_X: 0, MT_Y: 1, MT_ID: 2}[code]] = value
                c[3] = True
                if code == MT_ID and c[4] is not None:
                    c[4].up = now
            return None
        if etype != EV_SYN:
            return None
        if code == SYN_DROPPED:
            return [], self.cancel(now)
        if code != SYN_REPORT:
            return None
        began, settled = [], []
        for c in self.slots.values():
            if not c[3]:
                continue
            c[3] = False
            t = c[4]
            if t is not None and t.up is not None:
                settled.append(t)
                t = c[4] = None
            if c[2] < 0 or c[0] is None or c[1] is None:
                continue
            x = (c[0] - self.xr[0]) / (self.xr[1] - self.xr[0]) * width
            y = (c[1] - self.yr[0]) / (self.yr[1] - self.yr[0]) * 720.0
            if t is None:
                c[4] = Touch(now, x, y)
                began.append(c[4])
            else:
                was = t.moved
                t.move(x, y)
                if t.moved and not was:
                    settled.append(t)
        return began, settled

    def live(self):
        return [c[4] for c in self.slots.values() if c[4] is not None and c[4].up is None]

    def cancel(self, now):
        """Elveszett események vagy lehúzott kijelző: a folyamatban lévő érintés ne süssön el gombot."""
        out = []
        for c in self.slots.values():
            c[2] = -1
            if c[4] is not None:
                c[4].up, c[4].moved, c[4].lost = now, True, True
                out.append(c[4])
                c[4] = None
        return out


class BarTouch:
    """Az érintések olvasója és a gombok kérdéseinek megválaszolója (saját szálon)."""

    def __init__(self, geom, on_settled=None, on_home=None, on_frame=None, on_bar=None):
        self.geom = geom                # {"sw", "sh", "bar_h"}: az osk_proxy tartja frissen
        self.on_settled = on_settled    # egy érintés sorsa eldőlt
        self.on_home = on_home          # a lisgd által nem látott felhúzás
        self.on_frame = on_frame        # képkockánként az új és a lent lévő ujjak (a szélhúzás fénye)
        self.on_bar = on_bar            # a saját sáv billentyűzet-gombja: "kb" | "hold" (ennek a szálából)
        self.kb_open = False
        self.bars = []
        self.touches = ()               # az utolsó néhány érintés, a legújabb elöl
        self.devs = {}
        self.waiting = []
        self.subs = []                  # a Kezdőlap feliratkozása
        self._lift = None               # az alulról indult ujj, amelyet a feliratkozó követ
        self._lift_at = None
        self._rescan = False
        self._wake_r = self._wake_w = -1

    def _in_bar(self, touch):
        return touch.y0 >= 720.0 - float(self.geom["bar_h"]) * 720.0 / max(1.0, float(self.geom["sh"])) - 1.0

    def lookup(self, start):
        """A `start` időpontban indult parancshoz tartozó érintés a sávon, vagy None (egér, program)."""
        for t in self.touches:
            if (t.down <= start + START_SLACK_S and (t.up is None or start <= t.up + MATCH_AFTER_S)
                    and self._in_bar(t)):
                return t
        return None

    def feed(self, panel, now, etype, code, value):
        width = 720.0 * float(self.geom["sw"]) / max(1.0, float(self.geom["sh"]))
        res = panel.feed(now, etype, code, value, width)
        if res is None:
            return
        for t in res[0]:
            self.touches = (t, *self.touches[:7])
        self._settle(res[1])
        live = panel.live()
        if self.on_frame is not None:
            self.on_frame(res[0], live)
        self._publish(res[0], live, now)

    def _publish(self, began, live, now):
        """Az alsó szélről vagy a sávról indult egyetlen ujj útja a feliratkozónak."""
        t = self._lift
        if t is None:
            if (not self.subs or len(began) != 1 or len(live) != 1
                    or not (began[0].y0 >= 720.0 - GESTURE_ZONE or self._in_bar(began[0]))):
                return
            t, kind = began[0], "d"
            self._lift = t
        elif t.lost or len(live) > 1:
            kind, self._lift = "c", None
        elif t.up is not None:
            kind, self._lift = "u", None
        elif (t.x, t.y) == self._lift_at:
            return
        else:
            kind = "m"
        self._lift_at = (t.x, t.y)
        line = f"{kind} {t.x:.2f} {t.y:.2f} {now:.6f}\n".encode()
        for conn in self.subs[:]:
            try:
                conn.sendall(line)
            except OSError:         # kilépett, vagy nem olvassa: ne tartsa fel az érintést
                self.subs.remove(conn)
                conn.close()

    def _settle(self, touches):
        for t in touches:
            if t.is_missed_swipe_up() and self._in_bar(t) and self.on_home is not None:
                self.on_home()
        if touches and self.on_settled is not None:
            self.on_settled()

    def _open(self):
        import fcntl
        import glob
        self._rescan = False
        for path in sorted(glob.glob("/dev/input/event*")):
            if any(d[0] == path for d in self.devs.values()):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            try:
                rng = []
                for code in (MT_X, MT_Y, MT_ID):
                    lo, hi = struct.unpack("6i", fcntl.ioctl(fd, 0x80184540 + code, bytes(24)))[1:3]
                    if hi <= lo:
                        raise OSError("nem érintőkijelző")
                    rng.append((lo, hi))
                fcntl.ioctl(fd, EVIOCSCLOCKID, struct.pack("i", CLOCK_BOOTTIME))
            except OSError:
                os.close(fd)
                continue
            self.devs[fd] = (path, Panel(rng[0], rng[1]))

    def _read(self, fd):
        while fd in self.devs:
            try:
                data = os.read(fd, EVENT.size * 64)
            except BlockingIOError:
                return
            except OSError:
                data = b""
            panel = self.devs[fd][1]
            if not data:
                del self.devs[fd]
                os.close(fd)
                self._settle(panel.cancel(boot_now()))
                if self.on_frame is not None:
                    self.on_frame([], [])
                self._publish([], [], boot_now())
                return
            for sec, usec, etype, code, value in EVENT.iter_unpack(data[:len(data) // EVENT.size * EVENT.size]):
                self.feed(panel, sec + usec / 1e6, etype, code, value)

    def _answer(self):
        left = []
        for conn, touch in self.waiting:
            v = touch.verdict() if touch is not None else True
            if v is None:
                left.append((conn, touch))
                continue
            try:
                conn.sendall(b"1" if v else b"0")
            except OSError:
                pass
            conn.close()
        self.waiting = left

    def tell_bar(self, kb_open):
        """Nyitva van-e a billentyűzet (a hívó szálából)."""
        self.kb_open = bool(kb_open)
        self._wake(b"k")

    def _tell(self, conns):
        for conn in conns:
            try:
                conn.sendall(b"1\n" if self.kb_open else b"0\n")
            except OSError:
                self._drop_bar(conn)

    def _drop_bar(self, conn):
        if conn in self.bars:
            self.bars.remove(conn)
        conn.close()

    def _from_bar(self, conn):
        try:
            data = conn.recv(256)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._drop_bar(conn)
        for cmd in data.decode("ascii", "replace").split():
            if cmd in ("kb", "hold") and self.on_bar is not None:
                try:
                    self.on_bar(cmd)
                except Exception as e:  # noqa: BLE001  # egy hibás parancs nem ölheti meg az olvasószálat
                    if pth_event_log is not None:
                        pth_event_log.log_event("bar", "touch_err", "bar_touch", ok=False, err=f"{type(e).__name__}: {e}")

    def rescan(self):
        """Új beviteli eszköz jelent meg (a hívó szálából)."""
        self._rescan = True
        self._wake(b"r")

    def _wake(self, why):
        try:
            os.write(self._wake_w, why)
        except OSError:
            pass

    def start(self):
        path = sock_path()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        try:
            os.unlink(path)
        except OSError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        os.chmod(path, 0o600)
        srv.listen(8)
        srv.setblocking(False)
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)
        self._open()
        threading.Thread(target=self._run, args=(srv,), name="bar-touch", daemon=True).start()

    def _step(self, srv):
        rd, _, _ = select.select(
            [srv, self._wake_r, *self.devs, *self.subs, *self.bars, *(c for c, _ in self.waiting)], [], [])
        if self._wake_r in rd:
            try:
                if b"k" in os.read(self._wake_r, 64):
                    self._tell(self.bars[:])
            except BlockingIOError:
                pass
        if self._rescan:
            self._open()
        for fd in list(self.devs):
            self._read(fd)
        # A kérdező közben kilépett (lejárt a türelmi ideje)
        for conn, _t in [w for w in self.waiting if w[0] in rd]:
            conn.close()
        self.waiting = [w for w in self.waiting if w[0].fileno() >= 0]
        for conn in [c for c in self.subs if c in rd]:      # a feliratkozó nem küld semmit: bontotta
            self.subs.remove(conn)
            conn.close()
        for conn in [c for c in self.bars if c in rd]:
            self._from_bar(conn)
        if srv in rd:
            try:
                conn, _ = srv.accept()
            except OSError:
                conn = None
            if conn is not None:
                try:
                    conn.settimeout(0.2)
                    ask = conn.recv(64)
                    if ask == LIVE_HELLO:
                        conn.setblocking(False)
                        self.subs.append(conn)
                    elif ask == BAR_HELLO:
                        conn.setblocking(False)
                        self.bars.append(conn)
                        self._tell([conn])
                    else:
                        self.waiting.append((conn, self.lookup(float(ask))))
                except (OSError, ValueError):
                    conn.close()
        self._answer()

    def _run(self, srv):
        last_log = -ERR_LOG_INTERVAL_S
        while True:
            try:
                self._step(srv)
            except Exception as e:  # noqa: BLE001  # az érintésolvasó szál nem halhat meg
                now = time.monotonic()
                if pth_event_log is not None and now - last_log >= ERR_LOG_INTERVAL_S:
                    last_log = now
                    pth_event_log.log_event("bar", "touch_loop_err", "bar_touch", ok=False, err=f"{type(e).__name__}: {e}")
                self.subs = [c for c in self.subs if c.fileno() >= 0]
                self.bars = [c for c in self.bars if c.fileno() >= 0]
                self.waiting = [w for w in self.waiting if w[0].fileno() >= 0]
                time.sleep(ERR_SLEEP_S)
