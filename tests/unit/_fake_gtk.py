"""Egyszerű ál-GTK: a felület moduljai kijelző és GTK nélkül is betölthetők és végigjárhatók vele.

A widgetek megjegyzik, amit beállítottak rajtuk (`set_label` → `get_label`), és ismerik a gyerekeiket; ami rajzolás vagy
elrendezés volna, az nem csinál semmit. Az időzítők és a háttérszálak nem indulnak el maguktól: a próba mondja meg,
mikor (`Loop.idle`, `Loop.background`), így a későn érkező eredmény is pontosan előállítható.
"""
import contextlib
import importlib
import sys
import types
from unittest import mock

import _helpers  # noqa: F401


class _Meta(type):
    """Az osztály ismeretlen neve (felsorolás, `new_…` gyártó) egy újabb, tetszőlegesen használható osztály."""

    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        sub = _Meta(name, (Widget,), {})
        setattr(cls, name, sub)
        return sub

    def __or__(cls, _other):
        return cls


class Widget(metaclass=_Meta):
    __gsignals__ = {}

    def __init__(self, *args, **props):
        self._props, self._kids, self._classes, self._handlers = {}, [], list(props.pop("css_classes", ())), {}
        self._args, self._parent = args, None
        for k, v in props.items():
            self._props[k] = v
            if k in ("child", "start_child") and isinstance(v, Widget):
                self._adopt(v)

    # -------------------------------------------------- gyerekek
    def _adopt(self, w):
        if isinstance(w, Widget):
            self._kids.append(w)
            w._parent = self

    def append(self, w):
        self._adopt(w)

    prepend = add_overlay = append

    def add_named(self, w, name):
        self._adopt(w)
        w._props["stack_name"] = name
        self._props.setdefault("visible_child_name", name)

    def attach(self, w, *_a):
        self._adopt(w)

    def set_child(self, w):
        self._kids = []
        self._props["child"] = w
        self._adopt(w)

    def remove(self, w):
        self._kids = [k for k in self._kids if k is not w]

    remove_overlay = remove

    def get_child_by_name(self, name):
        return next((k for k in self._kids if k._props.get("stack_name") == name), None)

    def get_visible_child(self):
        return self.get_child_by_name(self._props.get("visible_child_name"))

    def set_visible_child(self, w):
        self._props["visible_child_name"] = w._props.get("stack_name")

    def get_first_child(self):
        return self._kids[0] if self._kids else None

    def get_last_child(self):
        return self._kids[-1] if self._kids else None

    def get_next_sibling(self):
        kids = self._parent._kids if self._parent is not None else []
        at = next((i for i, k in enumerate(kids) if k is self), len(kids))
        return kids[at + 1] if at + 1 < len(kids) else None

    def get_parent(self):
        return self._parent

    # -------------------------------------------------- osztályok, jelek
    def add_css_class(self, c):
        if c not in self._classes:
            self._classes.append(c)

    def remove_css_class(self, c):
        self._classes = [x for x in self._classes if x != c]

    def has_css_class(self, c):
        return c in self._classes

    def get_css_classes(self):
        return list(self._classes)

    def set_css_classes(self, classes):
        self._classes = list(classes)

    # -------------------------------------------------- fókusz (a legfölső widget tartja számon)
    def get_root(self):
        return self if self._parent is None else self._parent.get_root()

    def grab_focus(self):
        if self._props.get("can_focus", True):
            self.get_root()._props["focus"] = self

    def has_focus(self):
        return self.get_root()._props.get("focus") is self

    def connect(self, name, fn, *args):
        self._handlers.setdefault(name, []).append((fn, args))
        return len(self._handlers[name])

    def emit(self, name, *args):
        for fn, extra in self._handlers.get(name, []):
            fn(self, *args, *extra)

    # -------------------------------------------------- tulajdonságok
    def get_visible(self):
        return self._props.get("visible", True)

    def get_value(self):
        return self._props.get("value", 0.0)

    def get_text(self):
        return self._props.get("text", "")

    def compute_bounds(self, _other):
        return False, None

    def __getattr__(self, name):
        if name.startswith("__") or name.startswith("_"):
            raise AttributeError(name)
        if name.startswith("set_"):
            return lambda *a: self._props.__setitem__(name[4:], a[0] if len(a) == 1 else a)
        if name.endswith(("adjustment", "monitor_file", "display", "clipboard", "context", "model", "buffer")):
            return lambda *_a: self._props.setdefault(name.removeprefix("get_"), Widget())
        if name.startswith("get_"):
            return lambda *_a: self._props.get(name[4:])
        if name in self._props:
            return self._props[name]
        return lambda *_a, **_kw: None


class Loop:
    """A fő szál sora és a háttérszálak: kézzel léptethetők."""

    def __init__(self):
        self.idles, self.timers, self.threads, self._n = [], {}, [], 0

    def add(self, fn, *args):
        self.idles.append((fn, args))
        return self._next()

    def timeout(self, _ms, fn, *args):
        i = self._next()
        self.timers[i] = (fn, args)
        return i

    def _next(self):
        self._n += 1
        return self._n

    def source_remove(self, i):
        self.timers.pop(i, None)

    def idle(self):
        """Ami a fő szálra vár, lefut."""
        while self.idles:
            fn, args = self.idles.pop(0)
            fn(*args)

    def background(self):
        """Az elindított háttérmunkák lefutnak, és az eredményük is megérkezik."""
        while self.threads or self.idles:
            while self.threads:
                self.threads.pop(0)()
            self.idle()

    def thread(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        return types.SimpleNamespace(start=lambda: self.threads.append(lambda: target(*args, **(kwargs or {}))),
                                     is_alive=lambda: False, join=lambda *_a: None, daemon=daemon, name=name)


def tree(w):
    """A widget és minden leszármazottja."""
    yield w
    for k in w._kids:
        yield from tree(k)


def texts(w):
    """A widgetben látszó feliratok (a rejtett ágak nélkül)."""
    if not w.get_visible():
        return []
    own = [str(v) for v in (w._props.get("label"),) if v]
    return own + [t for k in w._kids for t in texts(k)]


@contextlib.contextmanager
def loaded(*names):
    """A megadott modulok ál-GTK-val betöltve; utána minden modul visszaáll. Visszaad: (Loop, {név: modul})."""
    loop = Loop()
    repo = types.ModuleType("gi.repository")
    for lib in ("Gdk", "GdkPixbuf", "Gio", "GObject", "Graphene", "Gsk", "Gtk", "Pango", "PangoCairo"):
        setattr(repo, lib, _Meta(lib, (Widget,), {}))
    repo.Gtk.Widget = Widget
    repo.GLib = types.SimpleNamespace(
        idle_add=loop.add, timeout_add=loop.timeout, timeout_add_seconds=loop.timeout, source_remove=loop.source_remove,
        markup_escape_text=str, Bytes=repo.Gtk.Bytes, Variant=repo.Gtk.Variant, get_monotonic_time=lambda: 0, PRIORITY_DEFAULT=0, PRIORITY_LOW=300, PRIORITY_DEFAULT_IDLE=200, Error=OSError,
        SOURCE_REMOVE=False, SOURCE_CONTINUE=True)
    gi = types.ModuleType("gi")
    gi.require_version, gi.repository = (lambda *_a: None), repo
    fake = {"gi": gi, "gi.repository": repo, "cairo": types.ModuleType("cairo")}
    before = dict(sys.modules)
    for name, mod in before.items():               # ami már GTK nélkül betöltődött, frissen, az ál-GTK-val jöjjön
        if getattr(mod, "__file__", None) and str(mod.__file__).startswith(_helpers.SRC):
            del sys.modules[name]
    sys.modules.update(fake)
    try:
        with mock.patch("threading.Thread", loop.thread):
            yield loop, {n: importlib.import_module(n) for n in names}
    finally:
        sys.modules.clear()
        sys.modules.update(before)
