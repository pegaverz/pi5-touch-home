#!/usr/bin/env python3
"""Pi5 Touch Home – SVG bekapcsoló ikon és launcheren belüli felugró bekapcsoló menü."""
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

import android as pth_android  # noqa: E402
import settings as pth_settings  # noqa: E402

# Tiszta, vastag vonalú SVG bekapcsoló ikon (a téma előtérszínével színezve)
POWER_SVG_TEMPLATE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">
  <path d="M24 6v16" fill="none" stroke="{color}" stroke-width="4.4" stroke-linecap="round"/>
  <path d="M14.2 12.6a15 15 0 1 0 19.6 0" fill="none" stroke="{color}" stroke-width="4.4" stroke-linecap="round"/>
</svg>"""


def svg_texture(svg_text, size_px):
    """SVG szövegből Gdk.Texture (GdkPixbufLoader segítségével)."""
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    loader.set_size(size_px, size_px)
    loader.write(svg_text.encode("utf-8"))
    loader.close()
    pb = loader.get_pixbuf()
    return Gdk.Texture.new_for_pixbuf(pb) if pb else None


def make_power_icon(color, size_px):
    """SVG bekapcsoló ikon Gtk.Image formában, felirat és tooltip nélkül."""
    try:
        tex = svg_texture(POWER_SVG_TEMPLATE.format(color=color), size_px)
        if tex is not None:
            img = Gtk.Image.new_from_paintable(tex)
            img.set_pixel_size(size_px)
            img.set_halign(Gtk.Align.CENTER)
            img.set_valign(Gtk.Align.CENTER)
            return img
    except Exception:  # noqa: BLE001
        pass
    img = Gtk.Image.new_from_icon_name("system-shutdown-symbolic")
    img.set_pixel_size(size_px)
    img.set_halign(Gtk.Align.CENTER)
    img.set_valign(Gtk.Align.CENTER)
    return img


class PowerMenu:
    """Launcheren belüli (overlay) felugró menü a kikapcsoláshoz és módváltáshoz.

    Nem nyit külön ablakot; a fő ablak Gtk.Overlay rétegében jelenik meg,
    így 1080p-n és 720p-n is biztosan látható és érinthető marad.
    """

    def __init__(self, launcher, px):
        self.app = launcher
        self.px = px
        self.visible = False
        self._armed = {}
        self._arm_timers = {}
        self._android_state = "stopped"
        self._check_inflight = False
        self._build()

    def _build(self):
        px = self.px
        self.backdrop = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                hexpand=True, vexpand=True,
                                css_classes=["modal-backdrop"])
        self.backdrop.set_visible(False)

        # Háttérre koppintva bezáródik
        click = Gtk.GestureClick()
        click.connect("released", self._on_backdrop_click)
        self.backdrop.add_controller(click)

        # Jobb felülről / középre igazított menüpanel
        self.panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4),
                             css_classes=["modal-panel"],
                             halign=Gtk.Align.END, valign=Gtk.Align.START,
                             margin_top=px(96), margin_end=px(38),
                             width_request=px(560))

        has_gnome = pth_settings.has_gnome_desktop()
        head = Gtk.Box(spacing=px(8), margin_bottom=px(8))
        title = Gtk.Label(label=("KIKAPCSOLÁS ÉS MÓDVÁLTÁS" if has_gnome else "KIKAPCSOLÁS"),
                          css_classes=["key", "mono"], xalign=0.0, hexpand=True,
                          ellipsize=Pango.EllipsizeMode.END,
                          width_chars=1, max_width_chars=1)
        head.append(title)
        self.panel.append(head)

        self.notice = Gtk.Label(label="", css_classes=["info-s", "mono", "dim"],
                                xalign=0.0, wrap=True,
                                wrap_mode=Pango.WrapMode.WORD_CHAR,
                                width_chars=1, max_width_chars=1)
        self.notice.set_visible(False)
        self.panel.append(self.notice)

        self.buttons = {}
        items = [
            ("poweroff", "Kikapcsolás", "danger", True, self._do_poweroff),
            ("reboot", "Újraindítás", "danger", True, self._do_reboot),
        ]
        if has_gnome:
            items.append(("desktop", "Asztal (GNOME)", None, False, self._do_desktop))
        items.append(("android", "Android indítása", None, False, self._do_android_toggle))
        for key, text, extra, confirm, cb in items:
            css = ["row", "modal-btn"] + ([extra] if extra else [])
            btn = Gtk.Button(css_classes=css)
            lbl = Gtk.Label(label=text, xalign=0.0,
                            ellipsize=Pango.EllipsizeMode.END,
                            width_chars=1, max_width_chars=1)
            btn.set_child(lbl)
            btn.connect("clicked", lambda _b, k=key, c=confirm, f=cb:
                        self._clicked(k, c, f))
            self.buttons[key] = [btn, lbl, text]
            self.panel.append(btn)

        close_btn = Gtk.Button(css_classes=["row", "modal-btn"], margin_top=px(8))
        close_lbl = Gtk.Label(label="Mégse", xalign=0.5,
                              ellipsize=Pango.EllipsizeMode.END,
                              width_chars=1, max_width_chars=1)
        close_btn.set_child(close_lbl)
        close_btn.connect("clicked", lambda *_: self.hide())
        self.panel.append(close_btn)

        self.backdrop.append(self.panel)

    def _on_backdrop_click(self, _gesture, _n, x, y):
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.hide()

    def _reset_armed(self):
        for tid in list(self._arm_timers.values()):
            if tid:
                GLib.source_remove(tid)
        self._arm_timers.clear()
        self._armed.clear()
        for _key, (_btn, lbl, text) in self.buttons.items():
            lbl.set_label(text)

    def _apply_android_state(self, st):
        self._android_state = st
        btn, lbl, _old = self.buttons["android"]
        if st == "running":
            txt = "Android leállítása"
            btn.set_sensitive(True)
        elif st == "frozen":
            txt = "Android alszik (leállítás)"
            btn.set_sensitive(True)
        elif st == "not_installed":
            txt = "Android nincs telepítve"
            btn.set_sensitive(False)
        elif st == "unknown":
            # Nem válaszoló konténer: a leállítás előbb ébreszt, így ez a biztonságos művelet
            txt = "Android leállítása (nem válaszol)"
            btn.set_sensitive(True)
        else:
            txt = "Android indítása"
            btn.set_sensitive(True)
        self.buttons["android"][2] = txt
        if not self._armed.get("android"):
            lbl.set_label(txt)
        return False

    def show(self):
        self._reset_armed()
        timer_running = bool(getattr(self.app, "timer_end", None))
        if timer_running:
            self.notice.set_label("Fut az időzítő – az újraindítás addig le van tiltva.")
            self.notice.set_visible(True)
        else:
            self.notice.set_label("")
            self.notice.set_visible(False)
        self.buttons["reboot"][0].set_sensitive(not timer_running)
        cached = getattr(self.app, "android", "?")
        if cached in ("running", "frozen", "stopped", "not_installed", "unknown"):
            self._apply_android_state(cached)
        else:
            self._apply_android_state("stopped")
        self.visible = True
        self.backdrop.set_visible(True)

        # Ismétlés-védelem: gyors nyitás/zárásnál ne halmozódjanak a lekérdező szálak;
        # a még futó lekérdezés eredménye a mostani megnyitásra is érvényes.
        if self._check_inflight:
            return
        self._check_inflight = True

        def check_android():
            st = "unknown"
            try:
                st = pth_android.detailed_status()
            finally:
                def apply():
                    self._check_inflight = False
                    if self.visible:
                        self._apply_android_state(st)
                    return False
                GLib.idle_add(apply)
        threading.Thread(target=check_android, daemon=True).start()

    def hide(self):
        self._reset_armed()
        self.visible = False
        self.backdrop.set_visible(False)

    def toggle(self):
        if self.visible:
            self.hide()
        else:
            self.show()

    def _clicked(self, key, confirm, cb):
        base_text = self.buttons[key][2]
        if confirm and not self._armed.get(key):
            self._reset_armed()
            self._armed[key] = True
            self.buttons[key][1].set_label(f"{base_text} – biztos? koppints újra")

            def disarm(k=key, t=base_text):
                self._arm_timers.pop(k, None)
                if self._armed.pop(k, False):
                    self.buttons[k][1].set_label(t)
                return False

            self._arm_timers[key] = GLib.timeout_add_seconds(4, disarm)
            return
        self.hide()
        cb()

    def _do_poweroff(self):
        self.app.do_poweroff()

    def _do_reboot(self):
        if getattr(self.app, "timer_end", None):
            return
        self.app.do_reboot()

    def _do_desktop(self):
        self.app._to_desktop()

    def _do_android_toggle(self):
        if self._android_state in ("running", "frozen", "unknown"):
            self.app._android_stop()
        elif self._android_state == "stopped":
            self.app._android_start()
