#!/usr/bin/env python3
"""Próbaablak a fej nélküli ablakkezelő-teszthez (tests/test-wm.sh).

GTK 4-es ablak saját fejléc nélkül: a labwc szerveroldali fejlécet (SSD) rajzol rá, ahogy a
valódi Linux appokra (Chromium) és a Waydroid ablakokra is. Az app_id a prgname-ből jön,
így egy `waydroid.*` app_id-vel a labwc szabályai Android-ablakként kezelik.

  wm_demo_win.py APP_ID CÍM linux|android light|dark [SZÉLESSÉG MAGASSÁG]
"""
import os
import sys

os.environ.setdefault("GSK_RENDERER", "cairo")       # sima felület, a próbagépen nincs rá szükség GPU-ra

import gi  # noqa: E402

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

# A tartalom színe a képernyőkép-ellenőrzéshez is kell (teljes képernyőn ez tölti ki a képet)
CONTENT = {
    ("linux", "light"): ("#ffffff", "#24292e"),
    ("linux", "dark"): ("#1f2124", "#e8e8e8"),
    ("android", "light"): ("#f6f8f5", "#1b1d1b"),
    ("android", "dark"): ("#121412", "#e3e6e1"),
}

LINES = {
    "linux": "Bevásárlás\n\n– 2 l tej\n– fél kiló kenyér\n– alma, körte\n– mosogatószer",
    "android": "Szimulált Android-ablak\n\n(a fejléc és a gombok a labwc-é,\na tartalom csak próbafelület)",
}


def main(argv):
    if len(argv) not in (5, 7):
        print(__doc__, file=sys.stderr)
        return 64
    app_id, title, kind, theme = argv[1:5]
    size = (int(argv[5]), int(argv[6])) if len(argv) == 7 else (560, 400)
    GLib.set_prgname(app_id)
    bg, fg = CONTENT[(kind, theme)]
    css = Gtk.CssProvider()
    css.load_from_string(
        f"window, .content {{ background: {bg}; color: {fg}; }}\n"
        f"label {{ font: 600 20px 'Inter Variable'; }}")
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    win = Gtk.Window(title=title)
    win.set_default_size(*size)
    lbl = Gtk.Label(label=LINES[kind], xalign=0.0, yalign=0.0)
    lbl.set_margin_start(28)
    lbl.set_margin_top(24)
    win.set_child(lbl)
    loop = GLib.MainLoop()

    def on_close(_w):
        loop.quit()
        return False

    # F11: az app maga kér teljes képernyőt (xdg_toplevel.set_fullscreen), mint a Chromium
    def on_key(_c, keyval, _code, _mods):
        if keyval == Gdk.KEY_F11:
            (win.unfullscreen if win.is_fullscreen() else win.fullscreen)()
            return True
        return False
    keys = Gtk.EventControllerKey()
    keys.connect("key-pressed", on_key)
    win.add_controller(keys)
    win.connect("close-request", on_close)
    win.present()
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
