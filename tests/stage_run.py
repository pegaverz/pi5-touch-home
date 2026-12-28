#!/usr/bin/env python3
"""Egy saját program elindítása a próbaszínpadon (tests/stage.py), kívülről vezérelhetően.

  stage_run.py launcher|osk_proxy|field SRC_MAPPA FOGLALAT

launcher: a foglalatra küldött Python-részletet a felület szálán futtatja (`app`: a futó Launcher, `L`: a modulja),
  és az utolsó kifejezés értékét JSON-ban adja vissza.
osk_proxy: az érintőképernyő helyett a foglalatra írt nyers input-eseményeket olvassa, így az élő kijelző érintése nem
  jut el hozzá.
field: teljes méretű próbaablak egy szövegmezővel (GTK 4, text-input-v3, mint a valódi appoknál); az állapotát adja vissza.
"""
import ast
import json
import os
import socket
import sys
import threading
import traceback


def serve(path, handle):
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    srv.listen(8)

    def loop():
        while True:
            conn, _ = srv.accept()
            with conn, conn.makefile("rwb") as f:
                src = json.loads(f.readline())
                f.write(json.dumps(handle(src), default=repr).encode() + b"\n")
    threading.Thread(target=loop, daemon=True).start()


def serve_ui(path, names):
    from gi.repository import GLib
    names["GLib"] = GLib

    def handle(src):
        done, out = threading.Event(), {}

        def work():
            try:
                tree = ast.parse(src)
                last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
                exec(compile(tree, "<próba>", "exec"), names)  # noqa: S102  # a saját próbánk küldi
                out["value"] = eval(compile(ast.Expression(last.value), "<próba>", "eval"), names) if last else None  # noqa: S307
            except Exception:
                out["error"] = traceback.format_exc()
            done.set()
            return False
        GLib.idle_add(work)
        if not done.wait(30):
            return {"error": "a felület 30 mp alatt nem válaszolt"}
        return out
    serve(path, handle)


class Meter:
    """Számolja, ami a felületet ébreszti: élő időzítők és képkocka-figyelők, lefutások, indított folyamatok és szálak."""

    def __init__(self):
        import collections
        import ctypes
        import subprocess

        # a GTK előtt, ahogy a launcher.py is: később töltve minden réteg csak sima ablak lenne
        ctypes.CDLL("libgtk4-layer-shell.so.0", mode=ctypes.RTLD_GLOBAL)
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import GLib, Gtk
        self.live, self.ticks, self.fired = {}, {}, collections.Counter()
        for name in ("timeout_add", "timeout_add_seconds"):
            setattr(GLib, name, self._source(getattr(GLib, name)))
        remove = GLib.source_remove
        GLib.source_remove = lambda i: (self.live.pop(i, None), remove(i))[1]
        add, drop = Gtk.Widget.add_tick_callback, Gtk.Widget.remove_tick_callback

        def add_tick(widget, fn, *args):
            key = []

            def run(*a):
                self.fired["képkocka " + self._name(fn)] += 1
                go = fn(*a)
                if not go:
                    self.ticks.pop(key[0], None)
                return go
            key.append(add(widget, run, *args))
            self.ticks[key[0]] = self._name(fn)
            return key[0]
        Gtk.Widget.add_tick_callback = add_tick
        Gtk.Widget.remove_tick_callback = lambda w, i: (self.ticks.pop(i, None), drop(w, i))[1]
        popen, start = subprocess.Popen.__init__, threading.Thread.start

        def spawn(proc, cmd, *a, **kw):
            self.fired["folyamat " + (cmd if isinstance(cmd, str) else " ".join(map(str, cmd[:3])))[:60]] += 1
            return popen(proc, cmd, *a, **kw)

        def begin(thread):
            self.fired["szál " + self._name(getattr(thread, "_target", None) or type(thread))] += 1
            return start(thread)
        subprocess.Popen.__init__, threading.Thread.start = spawn, begin

    @staticmethod
    def _name(fn):
        code = getattr(getattr(fn, "__func__", fn), "__code__", None)
        where = f" ({os.path.basename(code.co_filename)}:{code.co_firstlineno})" if code else ""
        return getattr(fn, "__qualname__", repr(fn)) + where

    def _source(self, add):
        def wrapped(delay, fn, *args, **kw):
            key = []

            def run(*a):
                self.fired["időzítő " + self._name(fn)] += 1
                go = fn(*a)
                if not go:
                    self.live.pop(key[0], None)
                return go
            key.append(add(delay, run, *args, **kw))
            self.live[key[0]] = self._name(fn)
            return key[0]
        return wrapped

    def counts(self):
        """A szemét összeszedése után: élő időzítők, képkocka-figyelők, szálak, Python-objektumok."""
        import ctypes
        import gc
        gc.collect()
        ctypes.CDLL(None).malloc_trim(0)
        return {"időzítő": len(self.live), "figyelő": len(self.ticks), "objektum": len(gc.get_objects())}

    def take(self):
        out = dict(self.fired.most_common())
        self.fired.clear()
        return out


def run_launcher(path):
    meter = Meter() if os.environ.get("PTH_STAGE_METER") else None
    import launcher as L
    app = L.Launcher()
    serve_ui(path, {"app": app, "L": L, "meter": meter})
    return app.run(None)


def run_field(path):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk
    app = Gtk.Application(application_id="hu.proba.Field")
    st = {"sizes": []}

    def activate(_app):
        win = Gtk.ApplicationWindow(application=app, title="Próba", maximized=True, decorated=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=40, margin_top=80, margin_start=80, margin_end=80)
        st["entry"], st["other"] = Gtk.Entry(), Gtk.Label(label="nem mező", focusable=True)
        box.append(st["entry"])
        box.append(st["other"])
        win.set_child(box)

        def note_size(*_):
            size = (win.get_width(), win.get_height())
            if not st["sizes"] or st["sizes"][-1] != size:
                st["sizes"].append(size)
            return True
        win.add_tick_callback(note_size)
        st["win"] = win
        win.present()
    app.connect("activate", activate)
    serve_ui(path, {"st": st})
    return app.run(None)


def run_osk_proxy(path):
    import bar_touch
    import osk_proxy as P
    r, w = os.pipe()
    os.set_blocking(r, False)
    dev = {"fd": r, "path": "próba", "buf": b"", "tracker": P.TouchGestureTracker(x_range=(0, 1280), y_range=(0, 720))}
    P._open_input_devices = lambda existing=None: ((existing, 0) if existing else ([dev], 1))
    P._open_input_uevent_sock = lambda: None
    bar_touch.BarTouch._open = lambda self: None
    serve(path, lambda hexa: os.write(w, bytes.fromhex(hexa)))
    P.run_proxy()


if __name__ == "__main__":
    sys.path.insert(0, sys.argv[2])
    sys.exit({"launcher": run_launcher, "osk_proxy": run_osk_proxy, "field": run_field}[sys.argv[1]](sys.argv[3]))
