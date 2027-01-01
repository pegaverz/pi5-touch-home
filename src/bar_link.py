#!/usr/bin/env python3
"""Pi5 Touch Home – a kapcsolat az alsó sáv (bar.py) és a többi folyamat között.

Helyi foglalaton, soronként egy JSON; mindkét irányban csak akkor megy valami, ha történt valami. A sáv a kliens, és a
foglalat megjelenésére csatlakozik (fájlrendszer-esemény), ezért mindegy, melyik oldal indul újra:

- `bar.sock` (a Kezdőlapé, `BarHost`): ide megy a kinézet, a nyitott panelek, az Otthon gomb szövege, a némítás és a
  frissítés, és az appok sora (`dock`, `run`, `busy`; a képük fájlban: `icons_path`); vissza a koppintások
  (`{"tap": "home"}`, `{"tap": "app:kulcs"}`), egy app hosszú nyomása (`hold`), az egérrel húzás (`pull`) és a gombok kész helye (`{"layout": …}`).
- `bar-touch.sock` (a billentyűzeté, bar_touch.py `BAR_HELLO`): nyitva van-e a billentyűzet, és vissza a gombja.

A tartalék sáv (waybar) alatt a `BarHost` a régi számítást adja, így a hívóinak mindegy, melyik van kint."""
import json
import os
import socket

import bar_layout as pth_layout
import event_log as pth_event_log

Gio = GLib = None           # csak annak töltődik be, aki kapcsolatot is tart (a nav.py gyorsan induljon)

LINE_MAX = 65536
RETRY_MS, RETRY_N = 100, 20         # a foglalat fájlja előbb megjelenik, mint ahogy csatlakozni lehet rá


def _load_gi():
    global Gio, GLib
    if GLib is None:
        from gi.repository import Gio, GLib


def run_dir():
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "pi5-touch-home")


def sock_path():
    return os.path.join(run_dir(), "bar.sock")


def pid_path():
    return os.path.join(run_dir(), "bar.pid")


def icons_path():
    """Az appok ikonjai egymás mellett, egyetlen kép nyers képpontjai: 16 jel azonosító, utána a képpontok."""
    return os.path.join(run_dir(), "bar-dock")


def fallback_path():
    """A felügyelő (bar-run.sh) jele: ehhez a változathoz a tartalék sáv kell."""
    return os.path.join(run_dir(), "bar-fallback")


def mode_path():
    return os.path.join(run_dir(), "bar-mode")


def mode():
    """Melyik sávot futtatja a felügyelő: own | waybar; üres, ha még egyiket sem."""
    try:
        with open(mode_path(), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def own_pid():
    """A futó saját sáv azonosítója, vagy 0."""
    try:
        with open(pid_path(), encoding="ascii") as f:
            pid = int(f.read())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return 0


def write_layout(layout):
    """A gombok mostani helye fájlban is: az élő próbáknak (tests/live_smoke.py)."""
    path = os.path.join(run_dir(), "bar-layout.json")
    try:
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(pth_layout.pack(layout), f)
        os.replace(path + ".new", path)
    except OSError:
        pass


class Conn:
    """Egy nyitott kapcsolat a GLib-hurokban. `on_line(szöveg)`, `on_close()`."""

    def __init__(self, sock, on_line, on_close):
        sock.setblocking(False)
        self.sock, self.on_line, self.on_close = sock, on_line, on_close
        self.rx = b""
        self.watch = GLib.io_add_watch(sock.fileno(), GLib.PRIORITY_HIGH, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._ready)

    def _ready(self, _fd, _cond):
        try:
            data = self.sock.recv(LINE_MAX)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data or len(self.rx) > LINE_MAX:
            self.watch = 0
            self.close()
            return False
        *lines, self.rx = (self.rx + data).split(b"\n")
        for line in lines:
            if self.sock is not None:
                try:
                    self.on_line(line.decode("utf-8", "replace"))
                except Exception as e:  # noqa: BLE001  # egy hibás sor nem némíthatja el a kapcsolatot
                    pth_event_log.log_event("bar", "link_err", "bar_link", ok=False, err=f"{type(e).__name__}: {e}")
        return self.sock is not None

    def send(self, text):
        if self.sock is None:
            return False
        try:
            self.sock.sendall(text.encode() + b"\n")
            return True
        except OSError:         # kilépett, vagy nem olvassa: ne tartsa fel a másik oldalt
            self.close()
            return False

    def close(self):
        if self.sock is None:
            return
        if self.watch:
            GLib.source_remove(self.watch)
        self.sock.close()
        self.sock = None
        self.on_close()


class Link:
    """A sáv oldala: kapcsolat egy foglalathoz, amely bármikor eltűnhet és újra megjelenhet."""

    def __init__(self, path, on_line, on_up, on_down):
        _load_gi()
        self.path, self.on_line, self.on_up, self.on_down = path, on_line, on_up, on_down
        self.conn, self._retry, self._left = None, 0, 0
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        self._mon = Gio.File.new_for_path(os.path.dirname(path)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._mon.connect("changed", self._changed)
        self._try()

    @property
    def up(self):
        return self.conn is not None

    def _changed(self, _mon, file, other, kind):
        if kind not in (Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.MOVED_IN, Gio.FileMonitorEvent.RENAMED):
            return
        if self.path in (file.get_path(), other.get_path() if other is not None else None):
            self._left = RETRY_N
            self._try()

    def _try(self):
        self._retry = 0
        if self.conn is not None:
            return False
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(self.path)
        except OSError:
            s.close()
            if self._left > 0:
                self._left -= 1
                self._retry = GLib.timeout_add(RETRY_MS, self._try)
            return False
        self.conn = Conn(s, self.on_line, self._gone)
        self.on_up()
        return False

    def _gone(self):
        self.conn = None
        self.on_down()
        self._left = 1              # lehet, hogy az utód foglalata már kint van
        if not self._retry:
            self._retry = GLib.timeout_add(RETRY_MS, self._try)

    def send(self, text):
        return self.conn is not None and self.conn.send(text)


class BarHost:
    """A Kezdőlap oldala. `app`: a launcher; `on_tap(gomb)`: a koppintott gomb neve, üres részen None; `on_layout()`: a
    gombok máshová kerültek; `on_strip(szélesség, magasság, sorhossz, képpontok)`: a teljes képernyő alatti sáv képe."""

    def __init__(self, app, on_tap, on_layout, on_strip):
        self.app, self.on_tap, self.on_layout, self.on_strip = app, on_tap, on_layout, on_strip
        self.answer = {}            # a próbák kérdéseire (tests/bar_probe.py)
        self.state, self.conns, self._srv, self._layout = {}, [], None, None
        self._dock_pending = False
        self._dock_shape = (0, 0)
        self.on_hold = self.on_swap = None      # egy app hosszú nyomása a sávon; és hogy a saját sáv vagy a tartalék került ki
        self.on_pull = None                     # egérrel húzzák a sávról: (jel, x, y)
        self.on_status = self.on_status_down = None   # a sáv rendszer-állapotjelzései (WiFi/BT D-Bus)
        self._has_status = False
        self._mode_mon = None

    @property
    def linked(self):
        return bool(self.conns)

    @property
    def has_status(self):
        return bool(self._has_status)

    def start(self):
        _load_gi()
        path = sock_path()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}"
        for old in (tmp, path):
            try:
                os.unlink(old)
            except OSError:
                pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(tmp)
        os.chmod(tmp, 0o600)
        srv.listen(4)
        srv.setblocking(False)
        os.replace(tmp, path)       # mire a neve megjelenik, már lehet rá csatlakozni
        self._srv = srv
        self._mode_mon = Gio.File.new_for_path(mode_path()).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self._mode_mon.connect("changed", lambda _m, _f, _o, kind: self._swapped() if kind in (
            Gio.FileMonitorEvent.CHANGES_DONE_HINT, Gio.FileMonitorEvent.CREATED) else None)
        GLib.io_add_watch(srv.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, self._accept)

    def _accept(self, _fd, _cond):
        try:
            sock, _ = self._srv.accept()
        except OSError:
            return True

        def _closed():
            if conn in self.conns:
                self.conns.remove(conn)
            if not self.conns:
                had = self._has_status
                self._has_status = False
                if had and self.on_status_down is not None:
                    self.on_status_down()
                self._swapped()

        conn = Conn(sock, self._line, _closed)
        self.conns.append(conn)
        if self.state:
            conn.send(json.dumps(self.state, ensure_ascii=False))
        self._swapped()
        return True

    def _swapped(self):
        if self.on_swap is not None:
            self.on_swap()

    def tell(self, **data):
        """Ami más, mint amit a sáv már tud, azt elküldi; az újonnan csatlakozó sáv az egészet megkapja."""
        new = {k: v for k, v in data.items() if k not in self.state or self.state[k] != v}
        if not new:
            return
        if "dock" in new:
            d = new["dock"] or {}
            ks = d.get("keys") or ()
            pin = len(ks) if d.get("pinned") is None else max(0, min(len(ks), int(d["pinned"])))
            shape = (pin, max(0, len(ks) - pin))
            if shape != self._dock_shape:
                self._dock_shape = shape
                self._dock_pending = True
        self.state.update(new)
        for conn in list(self.conns):
            conn.send(json.dumps(new, ensure_ascii=False))

    def _line(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return
        if "layout" in msg:
            got = pth_layout.unpack(msg["layout"])
            if got is not None:
                self._dock_pending = False
                if got != self._layout:
                    self._layout = got
                    self.on_layout()
        if "tap" in msg:
            self.on_tap(msg["tap"])
        if "hold" in msg and self.on_hold is not None:
            self.on_hold(str(msg["hold"]))
        if "pull" in msg and self.on_pull is not None:
            self.on_pull(*msg["pull"])
        if "strip" in msg:
            try:
                with open(os.path.join(run_dir(), "bar-strip"), "rb") as f:
                    self.on_strip(*msg["strip"], f.read())
            except OSError:
                pass
        if "status" in msg and isinstance(msg["status"], dict):
            self._has_status = True
            if self.on_status is not None:
                self.on_status(msg["status"])
        if "frames" in msg:
            self.answer = msg

    def send(self, **data):
        """Egyszeri üzenet; nem az állapot része."""
        for conn in list(self.conns):
            conn.send(json.dumps(data))

    def switch(self, waybar):
        """Váltás a tartalék sávra vagy vissza (a beállítást a hívó már elmentette): a futó sáv kilép, a felügyelő a másikat
        indítja."""
        if not waybar:
            try:
                os.unlink(fallback_path())
            except OSError:
                pass
        if self.linked:
            self.send(quit=True)
            return
        import signal

        import display as pth_display
        for pid, own, _args in pth_display.find_waybar_processes():
            if own:
                os.kill(pid, signal.SIGTERM)

    # ---- a gombok helye
    def fallback(self):
        """A tartalék sáv van-e kint."""
        return not self.linked and mode() == "waybar"

    def layout(self):
        """A saját sáv végleges elrendezése képpontban; ha a sáv még nem válaszolt egy friss appsor-változásra,
        ugyanabból a számításból azonnal a végleges helyeket adja (így az ablakmozgás célpontja nem késik)."""
        w = self.app._current_monitor_size()[0]
        if self._layout is not None and self._layout.width == w and not self._dock_pending:
            return self._layout
        import design as pth_design
        import ds as pth_ds
        d = self.state.get("dock") or {}
        ks = d.get("keys") or ()
        pin = len(ks) if d.get("pinned") is None else max(0, min(len(ks), int(d["pinned"])))
        extra = max(0, len(ks) - pin)
        return pth_layout.compute(w, pth_ds.dp(pth_design.SIZE["wb_height"]), pth_design.dp_factor(pth_ds.current_ui_scale()),
                                  pth_design.bar_layout_mode(self.app.settings_dict()), self.app.home_panel is not None,
                                  nav=not self.app.nav_mode.on, apps=pin, extra=extra)

    def button_at(self, x):
        if self.fallback():
            import design as pth_design
            w = self.app._current_monitor_size()[0]
            got = pth_design.bar_button_at(x, w, *self._scale_align(), self.app.home_panel is not None)
            return {"custom/quick": "status"}.get(got, got.split("/", 1)[1] if got else None)
        return pth_layout.button_at(self.layout(), x)

    def _scale_align(self):
        import ds as pth_ds
        return pth_ds.current_ui_scale(), self.app.current_nav_align()

    def gaps(self):
        if self.fallback():
            import design as pth_design
            return pth_design.bar_gaps(self.app._current_monitor_size()[0], *self._scale_align(), self.app.home_panel is not None)
        return pth_layout.gaps(self.layout())

    def ha_rect(self, width, height):
        """Az Otthon gomb téglalapja a képernyőn (x, y, szélesség, magasság): innen nő ki az ablaka."""
        import design as pth_design
        import ds as pth_ds
        if self.fallback():
            return pth_design.ha_button_rect(width, height, *self._scale_align())
        got = self.layout().bubbles.get("ha")
        if got is None:             # a sáv még nem tudja, hogy van Otthon gomb
            got = pth_layout.compute(width, pth_ds.dp(pth_design.SIZE["wb_height"]), pth_design.dp_factor(pth_ds.current_ui_scale()),
                                     pth_design.bar_layout_mode(self.app.settings_dict()), True,
                                     nav=not self.app.nav_mode.on).bubbles["ha"]
        x, y, w, h = got
        return x, height - pth_ds.dp(pth_design.SIZE["wb_height"]) + y, w, h
