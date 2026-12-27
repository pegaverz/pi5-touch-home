#!/usr/bin/env python3
"""Pi5 Touch Home – közös kikapcsolás/újraindítás/Android vezérlőlogika és felugró menü.

A `PowerActions` logikáját a Gyorspanel kikapcsoló menüje és a régi `PowerMenu` közösen
használja (megerősítés második koppintásra, 4 mp-es visszaállítás, elsötétítés, tiltás
futó időzítőnél, háttér Android-állapot ellenőrzés).
"""
import threading

import android as pth_android

try:
    import display_brightness as pth_brightness
except Exception:  # noqa: BLE001  # fényerő-állítás nélkül is működjön
    pth_brightness = None

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = GdkPixbuf = GLib = Gtk = pth_ds = None

# Tiszta, vastag vonalú SVG bekapcsoló ikon (a téma előtérszínével színezve)
POWER_SVG_TEMPLATE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">
  <path d="M24 6v16" fill="none" stroke="{color}" stroke-width="4.4" stroke-linecap="round"/>
  <path d="M14.2 12.6a15 15 0 1 0 19.6 0" fill="none" stroke="{color}" stroke-width="4.4" stroke-linecap="round"/>
</svg>"""

# Ha a megerősített leállítás ennyi idő után sem történt meg, a fényerő visszaáll
SHUTDOWN_FAILED_S = 30
ARM_TIMEOUT_S = 4
TIMER_BLOCK_TEXT = "Fut az időzítő – a kikapcsolás és az újraindítás addig le van tiltva."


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


def android_label_and_sensitive(state):
    """(felirat, kattintható-e) az Android aktuális állapota alapján."""
    if state == "running":
        return "Android leállítása", True
    if state == "frozen":
        return "Android alszik (leállítás)", True
    if state == "initializing":
        return "Android készül…", False
    if state == "not_installed":
        return "Android nincs telepítve", False
    if state == "unknown":
        # Nem válaszoló konténer: a leállítás előbb ébreszt, így ez a biztonságos művelet
        return "Android leállítása (nem válaszol)", True
    return "Android indítása", True


class PowerActions:
    """Közös kikapcsolás/újraindítás/Android állapotgép (a két felület azonosan működik)."""

    BASE_TEXTS = {
        "poweroff": "Kikapcsolás",
        "reboot": "Újraindítás",
        "android": "Android indítása",
    }

    def __init__(self, app, on_dim=None, on_update=None, on_done=None,
                 timeout_add_s=None, source_remove=None, idle_add=None,
                 status_fn=None):
        self.app = app
        self._on_dim = on_dim or (lambda _on: None)
        self._on_update = on_update or (lambda: None)
        self._on_done = on_done or (lambda _keep_dim: None)
        self._timeout_add_s = timeout_add_s or (GLib.timeout_add_seconds if GLib else None)
        self._source_remove = source_remove or (GLib.source_remove if GLib else None)
        self._idle_add = idle_add or (GLib.idle_add if GLib else (lambda fn: fn()))
        self._status_fn = status_fn or pth_android.detailed_status
        self.android_state = "stopped"
        self.timer_running = False
        self.animations = True
        self._armed = {}
        self._arm_timers = {}
        self._check_inflight = False
        self._failed_tid = 0
        self.texts = dict(self.BASE_TEXTS)
        self.dimmer = pth_brightness and pth_brightness.ShutdownDim(
            lambda: getattr(self.app, "brightness_ctl", None),
            self._on_dim,
            (lambda ms, cb: GLib.timeout_add(ms, cb)) if GLib else (lambda _ms, cb: 0),
            self._source_remove or (lambda _tid: None),
        )

    def note(self):
        return TIMER_BLOCK_TEXT if self.timer_running else ""

    def label_for(self, key):
        base = self.texts[key]
        if self._armed.get(key):
            return f"{base} – biztos? Koppints újra"
        return base

    def sensitive_for(self, key):
        if key in ("poweroff", "reboot"):
            return not self.timer_running
        return android_label_and_sensitive(self.android_state)[1]

    def set_animations(self, on):
        self.animations = bool(on)

    def undim(self):
        if self._failed_tid and self._source_remove:
            self._source_remove(self._failed_tid)
            self._failed_tid = 0
        if self.dimmer:
            self.dimmer.restore(self.animations)

    def reset_armed(self):
        for tid in list(self._arm_timers.values()):
            if tid and self._source_remove:
                self._source_remove(tid)
        self._arm_timers.clear()
        self._armed.clear()

    def apply_android_state(self, st):
        self.android_state = st
        txt, _sens = android_label_and_sensitive(st)
        self.texts["android"] = txt
        self._on_update()
        return False

    def prepare(self, is_open_fn):
        """Megnyitás előtt frissíti az időzítő-tiltást, elindítja a háttér Android-lekérdezést."""
        self.reset_armed()
        self.undim()
        self.timer_running = bool(getattr(self.app, "timer_end", None))
        cached = getattr(self.app, "android", "?")
        if cached in ("running", "frozen", "stopped", "initializing", "not_installed", "unknown"):
            self.apply_android_state(cached)
        else:
            self.apply_android_state("stopped")

        if self._check_inflight:
            return
        self._check_inflight = True

        def check_android():
            st = "unknown"
            try:
                st = self._status_fn()
            finally:
                def apply():
                    self._check_inflight = False
                    if is_open_fn():
                        self.apply_android_state(st)
                    return False
                self._idle_add(apply)

        threading.Thread(target=check_android, daemon=True).start()

    def close(self, keep_dim=False):
        self.reset_armed()
        if not keep_dim:
            self.undim()

    def click(self, key):
        confirm = key in ("poweroff", "reboot")
        if not self.sensitive_for(key):
            return
        if confirm and not self._armed.get(key):
            self.reset_armed()
            self._armed[key] = True
            if self.dimmer:
                self.dimmer.dim(self.animations)
            self._on_update()

            def disarm(k=key):
                self._arm_timers.pop(k, None)
                if self._armed.pop(k, False):
                    self.undim()
                    self._on_update()
                return False

            if self._timeout_add_s:
                self._arm_timers[key] = self._timeout_add_s(ARM_TIMEOUT_S, disarm)
            return

        self.close(keep_dim=confirm)
        if confirm and self._timeout_add_s:
            def failed():
                self._failed_tid = 0
                self.undim()
                return False

            self._failed_tid = self._timeout_add_s(SHUTDOWN_FAILED_S, failed)
        self._on_done(confirm)
        if key == "poweroff":
            if not getattr(self.app, "timer_end", None):
                self.app.do_poweroff()
        elif key == "reboot":
            if not getattr(self.app, "timer_end", None):
                self.app.do_reboot()
        elif key == "android":
            if self.android_state in ("running", "frozen", "unknown"):
                self.app._android_stop()
            elif self.android_state == "stopped":
                self.app._android_start()


class PowerMenu:
    """Launcheren belüli (overlay) felugró menü a kikapcsoláshoz és módváltáshoz (közös logikával)."""

    def __init__(self, launcher, px=None):
        _ = px
        self.app = launcher
        self.visible = False
        # Az egész képet (a menüt is) sötétítő réteg; az érintést átengedi
        self.dim_cover = Gtk.Box(hexpand=True, vexpand=True, can_target=False, css_classes=["ds-dim-cover"])
        self.actions = PowerActions(
            launcher,
            on_dim=lambda on: pth_ds.set_class(self.dim_cover, "is-on", on),
            on_update=self._sync_ui,
            on_done=lambda keep_dim: self.hide(keep_dim=keep_dim),
        )
        self._build()

    def _build(self):
        self.modal = pth_ds.Modal(on_dismiss=self.hide)
        self.backdrop = self.modal.backdrop
        self.panel = self.modal.panel
        self.modal.set_header("Kikapcsolás", "")

        self.buttons = {}
        items = (
            ("poweroff", "danger"),
            ("reboot", "danger"),
            ("android", "secondary"),
        )
        for key, kind in items:
            btn = self.modal.add_button(
                self.actions.BASE_TEXTS[key],
                lambda k=key: self.actions.click(k),
                kind=kind,
                xalign=0.0,
            )
            self.buttons[key] = [btn, self.actions.BASE_TEXTS[key]]

        self.modal.add_button(
            "Mégse",
            self.hide,
            kind="secondary",
            xalign=0.5,
            margin_top=pth_ds.dp(4),
        )

    def _sync_ui(self):
        self.modal.set_header("Kikapcsolás", self.actions.note())
        for key, pair in self.buttons.items():
            btn = pair[0]
            txt = self.actions.label_for(key)
            pair[1] = self.actions.texts[key]
            pth_ds.set_button_text(btn, txt)
            btn.set_sensitive(self.actions.sensitive_for(key))

    def set_theme(self, ds_theme):
        self.modal.set_theme(ds_theme)

    def set_animations(self, on):
        self.actions.set_animations(on)
        self.modal.set_animations(on)
        pth_ds.set_class(self.dim_cover, "no-anim", not on)

    def show(self):
        self.modal.set_theme(self.app.current_ds_theme())
        self.visible = True
        self.actions.prepare(lambda: self.visible)
        self._sync_ui()
        self.app.sync_nav_state(notify=False)
        self.modal.open()

    def hide(self, immediate=False, keep_dim=False):
        self.actions.close(keep_dim=keep_dim)
        was, self.visible = self.visible, False
        if was:
            self.app.sync_nav_state(notify=False)
        self.modal.close(immediate=immediate)

    def toggle(self):
        if self.visible:
            self.hide()
        else:
            self.show()
