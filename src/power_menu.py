#!/usr/bin/env python3
"""Pi5 Touch Home – SVG bekapcsoló ikon és launcheren belüli felugró bekapcsoló menü."""
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

import android as pth_android  # noqa: E402
import ds as pth_ds  # noqa: E402

try:
    import display_brightness as pth_brightness  # noqa: E402
except Exception:  # noqa: BLE001  # a kikapcsoló menü fényerő-állítás nélkül is működjön
    pth_brightness = None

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


# Ha a megerősített leállítás ennyi idő után sem történt meg, a fényerő visszaáll
SHUTDOWN_FAILED_S = 30


class PowerMenu:
    """Launcheren belüli (overlay) felugró menü a kikapcsoláshoz és módváltáshoz.

    Nem nyit külön ablakot; a fő ablak Gtk.Overlay rétegében jelenik meg,
    így 1080p-n és 720p-n is biztosan látható és érinthető marad.
    """

    def __init__(self, launcher, px=None):
        self.app = launcher
        self.visible = False
        self._armed = {}
        self._arm_timers = {}
        self._android_state = "stopped"
        self._check_inflight = False
        self._animations = True
        self._failed_tid = 0
        # Az egész képet (a menüt is) sötétítő réteg; az érintést átengedi
        self.dim_cover = Gtk.Box(hexpand=True, vexpand=True, can_target=False, css_classes=["ds-dim-cover"])
        self.dimmer = pth_brightness and pth_brightness.ShutdownDim(
            lambda: getattr(self.app, "brightness_ctl", None),
            lambda on: pth_ds.set_class(self.dim_cover, "is-on", on),
            GLib.timeout_add, GLib.source_remove)
        self._build()

    def _build(self):
        self.modal = pth_ds.Modal(on_dismiss=self.hide)
        self.backdrop = self.modal.backdrop
        self.panel = self.modal.panel
        self.modal.set_header("Kikapcsolás", "")

        self.buttons = {}
        items = [
            ("poweroff", "Kikapcsolás", "danger", True, self._do_poweroff),
            ("reboot", "Újraindítás", "danger", True, self._do_reboot),
            ("android", "Android indítása", "secondary", False, self._do_android_toggle),
        ]
        for key, text, kind, confirm, cb in items:
            btn = self.modal.add_button(
                text,
                lambda k=key, c=confirm, f=cb: self._clicked(k, c, f),
                kind=kind,
                xalign=0.0,
            )
            self.buttons[key] = [btn, text]

        self.modal.add_button(
            "Mégse",
            self.hide,
            kind="secondary",
            xalign=0.5,
            margin_top=pth_ds.dp(4),
        )

    def set_theme(self, ds_theme):
        self.modal.set_theme(ds_theme)

    def set_animations(self, on):
        self._animations = bool(on)
        self.modal.set_animations(on)
        pth_ds.set_class(self.dim_cover, "no-anim", not on)

    def _undim(self):
        if self._failed_tid:
            GLib.source_remove(self._failed_tid)
            self._failed_tid = 0
        if self.dimmer:
            self.dimmer.restore(self._animations)

    def _reset_armed(self):
        for tid in list(self._arm_timers.values()):
            if tid:
                GLib.source_remove(tid)
        self._arm_timers.clear()
        self._armed.clear()
        for _key, (btn, text) in self.buttons.items():
            pth_ds.set_button_text(btn, text)

    def _apply_android_state(self, st):
        self._android_state = st
        btn, _old = self.buttons["android"]
        if st == "running":
            txt = "Android leállítása"
            btn.set_sensitive(True)
        elif st == "frozen":
            txt = "Android alszik (leállítás)"
            btn.set_sensitive(True)
        elif st == "initializing":
            txt = "Android készül…"
            btn.set_sensitive(False)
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
        self.buttons["android"][1] = txt
        if not self._armed.get("android"):
            pth_ds.set_button_text(btn, txt)
        return False

    def show(self):
        self._reset_armed()
        self._undim()
        self.modal.set_theme(self.app.current_ds_theme())
        timer_running = bool(getattr(self.app, "timer_end", None))
        title = "Kikapcsolás"
        sub = ("Fut az időzítő – a kikapcsolás és az újraindítás addig le van tiltva."
               if timer_running else "")
        self.modal.set_header(title, sub)
        self.buttons["poweroff"][0].set_sensitive(not timer_running)
        self.buttons["reboot"][0].set_sensitive(not timer_running)
        cached = getattr(self.app, "android", "?")
        if cached in ("running", "frozen", "stopped", "initializing", "not_installed", "unknown"):
            self._apply_android_state(cached)
        else:
            self._apply_android_state("stopped")
        self.visible = True
        self.app.sync_nav_state(notify=False)
        self.modal.open()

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

    def hide(self, immediate=False, keep_dim=False):
        self._reset_armed()
        if not keep_dim:
            self._undim()
        was, self.visible = self.visible, False
        if was:
            self.app.sync_nav_state(notify=False)
        self.modal.close(immediate=immediate)

    def toggle(self):
        if self.visible:
            self.hide()
        else:
            self.show()

    def _clicked(self, key, confirm, cb):
        base_text = self.buttons[key][1]
        if confirm and not self._armed.get(key):
            self._reset_armed()
            self._armed[key] = True
            pth_ds.set_button_text(self.buttons[key][0], f"{base_text} – biztos? Koppints újra")
            if self.dimmer:
                self.dimmer.dim(self._animations)

            def disarm(k=key, t=base_text):
                self._arm_timers.pop(k, None)
                if self._armed.pop(k, False):
                    pth_ds.set_button_text(self.buttons[k][0], t)
                    self._undim()
                return False

            self._arm_timers[key] = GLib.timeout_add_seconds(4, disarm)
            return
        self.hide(keep_dim=confirm)
        if confirm:
            def failed():
                self._failed_tid = 0
                self._undim()
                return False

            self._failed_tid = GLib.timeout_add_seconds(SHUTDOWN_FAILED_S, failed)
        cb()

    def _do_poweroff(self):
        if getattr(self.app, "timer_end", None):
            return
        self.app.do_poweroff()

    def _do_reboot(self):
        if getattr(self.app, "timer_end", None):
            return
        self.app.do_reboot()

    def _do_android_toggle(self):
        if self._android_state in ("running", "frozen", "unknown"):
            self.app._android_stop()
        elif self._android_state == "stopped":
            self.app._android_start()
