"""A „Megtartod az új felbontást?” kérdés mindig látható rétege.

A kérdés eddig a Kezdőlap ablakának egyik oldala volt, ezért egy elöl lévő Android- vagy
Linux-app eltakarta. Itt saját `gtk4-layer-shell` (`Layer.OVERLAY`) ablakot kap, amely
mindennek fölötte van, az alsó sávot is beleértve; a később megjelenő takarórétegek
(indítókép, átmenet) fölé is visszakerül. A próba időzítése és a visszaállító őr nem itt van.
"""
try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except (ImportError, ValueError):
        LS = None
except (ImportError, ValueError):   # GTK nélküli unittest
    Gtk = pth_ds = LS = None

NAMESPACE = "pi5-touch-home-ask"
# Nem takaró rétegek: a megjelenésére nem kell a kérdést újra előre hozni
IGNORED_NAMESPACES = ("pi5-touch-home-toast", "pi5-touch-home-announce")


class AskLayer:
    def __init__(self, app, theme):
        self.app = app
        self.theme = theme
        self.win = None
        self._seen = set()

    def show(self, child):
        """A kérdés kitétele a legfelső rétegbe; False, ha a réteg nem használható."""
        if pth_ds is None or not pth_ds.layer_shell_supported(LS):
            return False
        win = Gtk.Window(application=self.app, title="Felbontás megtartása", decorated=False,
                         css_classes=["ds", f"ds-{self.theme}"])
        try:
            LS.init_for_window(win)
            LS.set_layer(win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(win, edge, True)
            LS.set_exclusive_zone(win, -1)
            LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
            LS.set_namespace(win, NAMESPACE)
        except Exception:
            win.destroy()
            return False
        win.set_child(child)
        self.win = win
        self._seen = self._other_overlays()
        win.set_visible(True)
        return True

    def _other_overlays(self):
        """A program többi, épp látható OVERLAY rétege (az értesítés-buborék nélkül)."""
        out = set()
        for w in self.app.get_windows():
            if w is self.win or not w.get_mapped() or not LS.is_layer_window(w):
                continue
            if LS.get_layer(w) == LS.Layer.OVERLAY and LS.get_namespace(w) not in IGNORED_NAMESPACES:
                out.add(w)
        return out

    def keep_on_top(self):
        """Ha azóta új takaróréteg jelent meg, a kérdés újra legfelülre kerül. True, ha kellett."""
        if self.win is None:
            return False
        cur = self._other_overlays()
        new, self._seen = cur - self._seen, cur
        if not new:
            return False
        self.win.set_visible(False)
        self.win.set_visible(True)
        return True

    def close(self):
        win, self.win = self.win, None
        self._seen = set()
        if win is not None:
            win.set_visible(False)
            win.destroy()


def ask(app, theme, title, sub, buttons):
    """Egyszerű kérdés minden app fölött. `buttons`: [(felirat, fajta, művelet vagy None), …];
    a gomb előbb bezárja a kérdést. Visszaadja a réteget, vagy None-t, ha nem tehető ki."""
    if pth_ds is None:
        return None
    layer = AskLayer(app, theme)
    modal = pth_ds.Modal(width_dp=480, embedded=True, actions_orientation=Gtk.Orientation.HORIZONTAL)
    modal.set_theme(theme)
    modal.set_header(title, sub, center=True)

    def answer(fn):
        layer.close()
        if fn is not None:
            fn()
    for text, kind, fn in buttons:
        modal.add_button(text, lambda fn=fn: answer(fn), kind=kind)
    return layer if layer.show(modal.backdrop) else None
