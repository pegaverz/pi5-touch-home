#!/usr/bin/env python3
"""Pi5 Touch Home – Android (Waydroid) indítókép és villanásmentes átmeneti takarás.

Fix Android-módban indításkor, lerakásból visszahozáskor, app-váltáskor és teljes
képernyőre lépéskor/kilépéskor egy `gtk4-layer-shell` (`Layer.OVERLAY`) takaróréteget
jelenít meg a fix Android-terület és a fejléc helyén:
  - Háttérszín a témához (világos / sötét `design.palette`), középen az app ikonja és neve.
  - Amint az Android-ablak a VÉGLEGES méretben van ÉS kirajzolta a tartalmát, előbb a
    takaróréteg ALATT megjeleníti a fejlécet (`Layer.TOP`), majd 180 ms alatt elhalványul,
    így a fejléc és a kész ablak pontosan egyszerre jelenik meg.
  - Időkorlát (alapból 8 mp; átmeneteknél 2,5 mp): ha addig nem jön kész jel, az indítókép
    garantáltan eltűnik és toast jelzi a hibát.

A `SplashStateMachine` osztály GTK és Wayland nélkül is importálható és egységtesztelhető.
"""
import os
import time

import android as pth_android
import design as pth_design
import event_log as pth_event_log

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    GLib = None
    Gtk = None
    pth_ds = None
    LS = None

DEFAULT_TIMEOUT_S = 45.0
TRANSITION_TIMEOUT_S = 2.5
TIMEOUT_CHECK_WAIT_S = 2.0
MIN_SHOW_LAUNCH_MS = 120
MIN_SHOW_SWITCH_MS = 80
REVEAL_COMMIT_MS = 24     # ~1-2 kompozitor képkocka a Layer.TOP fejléc kirajzolásához
SPINNER_DELAY_MS = 600


class SplashStateMachine:
    """Tiszta, GTK-független állapotgép az Android indítókép életciklusához."""

    def __init__(self, animations=True, fade_ms=None, default_timeout_s=DEFAULT_TIMEOUT_S):
        self.state = "idle"       # 'idle' | 'showing' | 'checking' | 'fading'
        self.gen = 0
        self.pkg = ""
        self.title = ""
        self.mode = "launch"      # 'launch' | 'switch' | 'resume' | 'fs_enter' | 'fs_exit'
        self.shown_at = 0.0
        self.timeout_s = float(default_timeout_s)
        self.animations = bool(animations)
        self._fade_ms = (
            int(fade_ms) if fade_ms is not None
            else int(pth_design.MOTION.get("splash_fade", 180))
        )

    def set_animations(self, on):
        self.animations = bool(on)

    def _effective_fade_ms(self):
        return self._fade_ms if self.animations else 0

    def _min_show_ms(self, mode):
        if not self.animations:
            return 0
        if mode in ("resume", "switch", "fs_enter", "fs_exit"):
            return MIN_SHOW_SWITCH_MS
        return MIN_SHOW_LAUNCH_MS

    def begin(self, pkg="", title="", mode="launch", timeout_s=None, now=None):
        """Megjeleníti az indítóképet és új generációszámot ad vissza."""
        t = time.monotonic() if now is None else float(now)
        self.gen += 1
        self.state = "showing"
        self.pkg = str(pkg or "").strip()
        self.title = str(title or "").strip()
        self.mode = str(mode or "launch")
        self.shown_at = t
        if timeout_s is not None:
            self.timeout_s = max(0.5, float(timeout_s))
        elif self.mode in ("fs_enter", "fs_exit"):
            self.timeout_s = TRANSITION_TIMEOUT_S
        else:
            self.timeout_s = DEFAULT_TIMEOUT_S
        return self.gen

    def extend_timeout(self, gen, timeout_s):
        """Időkorlát frissítése az aktív generáción (pl. hideg Android-boot alatt)."""
        if gen != self.gen or self.state != "showing":
            return False
        self.timeout_s = max(0.5, float(timeout_s))
        return True

    def begin_timeout_check(self, gen):
        """Időkorlát előtti háttérellenőrzés megkezdése ('döntés folyamatban')."""
        if gen != self.gen or self.state != "showing":
            return False
        self.state = "checking"
        return True

    def mark_ready(self, gen=None, now=None):
        """Kész jel feldolgozása: visszaadja a teendőt ('noop' | 'reveal_and_fade')."""
        if self.state not in ("showing", "checking"):
            return {"action": "noop"}
        if gen is not None and gen != self.gen:
            return {"action": "noop"}
        t = time.monotonic() if now is None else float(now)
        elapsed_ms = max(0.0, (t - self.shown_at) * 1000.0)
        delay_ms = max(0, int(round(self._min_show_ms(self.mode) - elapsed_ms)))
        fade_ms = self._effective_fade_ms()
        self.state = "fading" if fade_ms > 0 else "idle"
        return {
            "action": "reveal_and_fade",
            "gen": self.gen,
            "pkg": self.pkg,
            "mode": self.mode,
            "elapsed_ms": int(round(elapsed_ms)),
            "delay_ms": delay_ms,
            "fade_ms": fade_ms,
        }

    def finish_fade(self, gen):
        """Elhalványulás vége: visszaáll 'idle'-be, ha a generáció még egyezik."""
        if gen != self.gen or self.state != "fading":
            return False
        self.state = "idle"
        return True

    def on_timeout(self, gen):
        """Időkorlát lejárta: kényszerített eltűnés + magyar toast üzenet."""
        if gen != self.gen or self.state not in ("showing", "checking"):
            return {"action": "noop"}
        pkg, title, mode = self.pkg, self.title, self.mode
        self.state = "idle"
        if mode in ("fs_enter", "fs_exit"):
            toast = ""
        elif title:
            toast = f"Nem sikerült megnyitni: {title}"
        else:
            toast = "Az Android-alkalmazás nem válaszolt időben"
        return {
            "action": "timeout",
            "gen": gen,
            "pkg": pkg,
            "title": title,
            "mode": mode,
            "toast": toast,
        }

    def cancel(self):
        """Azonnali megszakítás (pl. Ház / Lerakás / Appváltó / hiba)."""
        was = self.state != "idle"
        self.gen += 1
        self.state = "idle"
        return was

    def is_active(self):
        return self.state in ("showing", "checking", "fading")

    def is_blocking_header(self):
        """Igaz, amíg a splash 100%-osan takar és a fejléc még nem jelenhet meg."""
        return self.state in ("showing", "checking")

    def is_checking_timeout(self):
        """Igaz, amíg az időkorlát előtti háttérellenőrzés folyamatban van."""
        return self.state == "checking"


class AndroidSplash:
    """Fix módú Android-indítókép és átmeneti takarás (`gtk4-layer-shell` `Layer.OVERLAY`)."""

    def __init__(self, launcher):
        self.app = launcher
        self.sm = SplashStateMachine(
            animations=bool((launcher.settings_dict().get("display") or {}).get("animations", True))
            if hasattr(launcher, "settings_dict") else True,
        )
        self.win = None
        self.bg = None
        self.center_box = None
        self.icon_slot = None
        self.title_lbl = None
        self.sub_lbl = None
        self.spinner = None
        self._layer_mode = False
        self._timeout_tid = 0
        self._timeout_check_tid = 0
        self._delay_tid = 0
        self._fade_tid = 0
        self._spin_tid = 0
        self._margin_bottom_px = -1
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or pth_design is None:
            return
        if not pth_ds.layer_shell_supported(LS):
            return
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        self.win = Gtk.Window(
            application=self.app,
            title="AndroidInditokep",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-splash-win"],
        )
        self.win.set_can_focus(False)
        self.win.set_hide_on_close(True)

        try:
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_exclusive_zone(self.win, -1)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
            LS.set_namespace(self.win, "pi5-touch-home-android-splash")
            self._layer_mode = True
        except Exception:
            self._layer_mode = False
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
            return

        self.bg = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            css_classes=["ds-splash-bg"],
        )
        self.center_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(14),
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=True,
            vexpand=True,
            css_classes=["ds-splash-center"],
        )
        self.icon_slot = Gtk.Box(
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        self.title_lbl = pth_ds.label("", ("ds-splash-title",), xalign=0.5, ellipsize=False)
        self.sub_lbl = pth_ds.label("", ("ds-splash-sub",), xalign=0.5, ellipsize=False)
        self.sub_lbl.set_visible(False)
        self.spinner = Gtk.Spinner(
            css_classes=["ds-spinner"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            width_request=dp(24),
            height_request=dp(24),
        )
        self.spinner.set_visible(False)

        self.center_box.append(self.icon_slot)
        self.center_box.append(self.title_lbl)
        self.center_box.append(self.sub_lbl)
        self.center_box.append(self.spinner)
        self.bg.append(self.center_box)
        self.win.set_child(self.bg)
        self.win.set_visible(False)
        self._set_bottom_margin(dp(pth_design.SIZE["wb_height"]))

    def _set_bottom_margin(self, px):
        if not self._layer_mode or self.win is None:
            return
        px = max(0, int(px))
        if px == self._margin_bottom_px:
            return
        self._margin_bottom_px = px
        try:
            LS.set_margin(self.win, LS.Edge.BOTTOM, px)
        except Exception:
            pass

    def _clear_timers(self):
        if GLib is None:
            return
        for attr in ("_timeout_tid", "_timeout_check_tid", "_delay_tid", "_fade_tid", "_spin_tid"):
            tid = getattr(self, attr, 0)
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
                setattr(self, attr, 0)

    def _arm_timeout(self, gen, timeout_s):
        if GLib is None:
            return
        if self._timeout_tid:
            try:
                GLib.source_remove(self._timeout_tid)
            except Exception:
                pass
            self._timeout_tid = 0
        ms = max(500, int(round(float(timeout_s) * 1000.0)))
        self._timeout_tid = GLib.timeout_add(ms, self._on_timeout, gen)

    def _populate_icon(self, pkg, title, mode):
        if self.icon_slot is None:
            return
        ch = self.icon_slot.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            self.icon_slot.remove(ch)
            ch = nxt
        if mode in ("fs_enter", "fs_exit"):
            self.icon_slot.set_visible(False)
            return
        self.icon_slot.set_visible(True)
        icon_dp = 84
        tmgr = getattr(self.app, "tiles_mgr", None)
        if pkg and tmgr is not None:
            try:
                syn = {"type": "android", "package": pkg, "name": title or pkg}
                badge = tmgr.build_tile_badge(syn, icon_dp, async_fetch=False)
                if badge is not None:
                    self.icon_slot.append(badge)
                    return
            except Exception:
                pass
        icon_path = pth_android.resolve_app_icon_path(pkg) if pkg else None
        if icon_path and os.path.isfile(icon_path):
            try:
                px = pth_ds.dp(icon_dp)
                img = Gtk.Image.new_from_file(icon_path)
                img.set_pixel_size(px)
                img.set_size_request(px, px)
                self.icon_slot.append(img)
                return
            except Exception:
                pass
        ic = pth_ds.Icon("android", size_dp=56)
        pal = pth_design.palette(
            self.app.current_ds_theme(),
            (self.app.settings_dict().get("display") or {}).get("accent")
            if hasattr(self.app, "settings_dict") else None,
        )
        ic.set_color(pal["accent_mark"])
        self.icon_slot.append(ic.widget)

    def set_theme(self, ds_theme):
        if self.win is None:
            return
        for t in ("light", "dark"):
            pth_ds.set_class(self.win, f"ds-{t}", t == ds_theme)

    def set_animations(self, on):
        self.sm.set_animations(on)
        if self.win is not None:
            pth_ds.set_class(self.win, "no-anim", not bool(on))

    def is_active(self):
        return self.sm.is_active()

    def is_blocking_header(self):
        return self.sm.is_blocking_header()

    def show_app(self, pkg, title="", mode="launch", timeout_s=DEFAULT_TIMEOUT_S, full_cover=False):
        """Megjeleníti az indítóképet a kért Android-app ikonjával és nevével."""
        self._clear_timers()
        gen = self.sm.begin(pkg=pkg, title=title, mode=mode, timeout_s=timeout_s)
        pth_event_log.log_event("android", "splash_show", "android_splash", pkg=pkg or "", mode=mode)
        if not self._layer_mode or self.win is None:
            return gen

        self.set_theme(self.app.current_ds_theme())
        self.set_animations(bool((self.app.settings_dict().get("display") or {}).get("animations", True)))
        neutral = mode in ("fs_enter", "fs_exit")
        cover_bottom = bool(full_cover) or neutral
        self._set_bottom_margin(0 if cover_bottom else pth_ds.dp(pth_design.SIZE["wb_height"]))

        self._populate_icon(pkg, title, mode)
        if neutral:
            self.title_lbl.set_visible(False)
            self.sub_lbl.set_visible(False)
        else:
            disp_title = str(title or "").strip() or (
                pth_android.display_name_for(pkg, pkg) if pkg else "Android"
            )
            self.title_lbl.set_label(disp_title)
            self.title_lbl.set_visible(True)
            self.sub_lbl.set_label("")
            self.sub_lbl.set_visible(False)

        self.spinner.stop()
        self.spinner.set_visible(False)
        self.bg.remove_css_class("is-fading")
        self.bg.remove_css_class("is-open")
        self.win.set_visible(True)
        self.bg.add_css_class("is-open")

        self._arm_timeout(gen, self.sm.timeout_s)
        if not neutral and GLib is not None:
            self._spin_tid = GLib.timeout_add(SPINNER_DELAY_MS, self._show_spinner, gen)
        return gen

    def show_transition(self, mode="fs_enter", pkg="", title="", timeout_s=TRANSITION_TIMEOUT_S):
        """Rövid, semleges átmeneti takarás teljes képernyő be/ki lépéshez."""
        return self.show_app(pkg=pkg, title=title, mode=mode, timeout_s=timeout_s)

    def _show_spinner(self, gen):
        self._spin_tid = 0
        if gen != self.sm.gen or self.sm.state != "showing":
            return False
        if self.spinner is not None:
            self.spinner.set_visible(True)
            self.spinner.start()
        return False

    def set_subtitle(self, gen, text):
        if gen != self.sm.gen or self.sm.state != "showing" or self.sub_lbl is None:
            return
        txt = str(text or "").strip()
        self.sub_lbl.set_label(txt)
        self.sub_lbl.set_visible(bool(txt))

    def extend_timeout(self, gen, timeout_s):
        if self.sm.extend_timeout(gen, timeout_s):
            self._arm_timeout(gen, timeout_s)

    def reveal(self, gen=None, on_reveal=None, reason="ready"):
        """Az ablak kész: előbb megjeleníti a fejlécet a splash alatt, majd elhalványítja a splasht."""
        act = self.sm.mark_ready(gen=gen)
        if act["action"] != "reveal_and_fade":
            return False
        cur_gen = act["gen"]
        pth_event_log.log_event(
            "android", "splash_ready", "android_splash",
            pkg=act["pkg"], mode=act["mode"], ms=act["elapsed_ms"], reason=reason,
        )
        if self._timeout_tid and GLib is not None:
            GLib.source_remove(self._timeout_tid)
            self._timeout_tid = 0
        if self._spin_tid and GLib is not None:
            GLib.source_remove(self._spin_tid)
            self._spin_tid = 0

        def _start_reveal():
            self._delay_tid = 0
            if cur_gen != self.sm.gen:
                return False
            if callable(on_reveal):
                try:
                    on_reveal()
                except Exception:
                    pass
            if not self._layer_mode or self.win is None:
                self.sm.finish_fade(cur_gen)
                return False
            if self.spinner is not None:
                self.spinner.stop()
                self.spinner.set_visible(False)

            fade_ms = act["fade_ms"]
            if fade_ms <= 0:
                # 1 kompozitor-képkocka a Layer.TOP fejléc kirajzolásához, majd azonnali eltűnés
                self._fade_tid = GLib.timeout_add(REVEAL_COMMIT_MS, self._finish_hide, cur_gen)
                return False

            def _begin_fade():
                if cur_gen != self.sm.gen:
                    return False
                self.bg.remove_css_class("is-open")
                self.bg.add_css_class("is-fading")
                self._fade_tid = GLib.timeout_add(fade_ms + 20, self._finish_hide, cur_gen)
                return False

            self._fade_tid = GLib.timeout_add(REVEAL_COMMIT_MS, _begin_fade)
            return False

        if act["delay_ms"] > 0 and GLib is not None:
            self._delay_tid = GLib.timeout_add(act["delay_ms"], _start_reveal)
        else:
            _start_reveal()
        return True

    def _finish_hide(self, gen):
        self._fade_tid = 0
        self.sm.finish_fade(gen)
        if gen != self.sm.gen:
            return False
        if self.bg is not None:
            self.bg.remove_css_class("is-open")
            self.bg.remove_css_class("is-fading")
        if self.win is not None:
            self.win.set_visible(False)
        return False

    def _clear_timeout_check_timer(self):
        tid = getattr(self, "_timeout_check_tid", 0)
        if tid:
            if GLib is not None:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
            self._timeout_check_tid = 0

    def _finalize_timeout(self, gen):
        act = self.sm.on_timeout(gen)
        if act["action"] != "timeout":
            return False
        self._clear_timers()
        if self.spinner is not None:
            self.spinner.stop()
            self.spinner.set_visible(False)
        if self.bg is not None:
            self.bg.remove_css_class("is-open")
            self.bg.remove_css_class("is-fading")
        if self.win is not None:
            self.win.set_visible(False)
        pth_event_log.log_event(
            "android", "splash_timeout", "android_splash",
            pkg=act["pkg"], mode=act["mode"], ok=False,
        )
        if act["toast"] and hasattr(self.app, "show_toast"):
            self.app.show_toast(act["toast"], "android")
        if hasattr(self.app, "android_header") and self.app.android_header is not None:
            self.app.android_header.refresh()
        return True

    def _on_timeout_check_expired(self, gen):
        """Védőidőzítő: ha a háttérellenőrzés nem fejeződik be 2 mp alatt, lefut az időkorlát."""
        self._timeout_check_tid = 0
        if gen != self.sm.gen or self.sm.state != "checking":
            return False
        pkg = self.sm.pkg
        self._finalize_timeout(gen)
        abort_cb = getattr(self.app, "_on_android_splash_timeout_abort", None)
        if callable(abort_cb) and pkg:
            try:
                abort_cb(pkg, gen)
            except Exception:
                pass
        return False

    def resolve_timeout_check(self, gen, ready, on_reveal=None):
        """Az időkorlát előtti háttérellenőrzés eredményének alkalmazása a fő szálon."""
        if gen != self.sm.gen or self.sm.state != "checking":
            return False
        self._clear_timeout_check_timer()
        if ready:
            return bool(self.reveal(gen, on_reveal=on_reveal, reason="late_ready"))
        self._finalize_timeout(gen)
        return False

    def _on_timeout(self, gen):
        self._timeout_tid = 0
        if gen != self.sm.gen or self.sm.state != "showing":
            return False
        # Végső védőkorlát lejárta előtt ellenőrizzük, nem jelent-e meg mégis az app
        if self.sm.mode not in ("fs_enter", "fs_exit") and self.sm.pkg:
            cb = getattr(self.app, "_on_android_splash_before_timeout", None)
            if callable(cb):
                res = None
                try:
                    res = cb(self.sm.pkg, gen)
                except Exception:
                    res = False
                if res == "pending":
                    if self.sm.begin_timeout_check(gen):
                        if GLib is not None:
                            self._clear_timeout_check_timer()
                            self._timeout_check_tid = GLib.timeout_add(
                                int(round(TIMEOUT_CHECK_WAIT_S * 1000.0)),
                                self._on_timeout_check_expired,
                                gen,
                            )
                        return False
                elif res is True:
                    return False
        self._finalize_timeout(gen)
        return False

    def abort(self, gen=None, toast_msg=None):
        """Hiba esetén azonnali eltüntetés és opcionális toast."""
        if gen is not None and gen != self.sm.gen:
            return False
        self.cancel()
        if toast_msg and hasattr(self.app, "show_toast"):
            self.app.show_toast(toast_msg, "android")
        return True

    def cancel(self):
        """Azonnali megszakítás és elrejtés (soha nem maradhat fent)."""
        was = self.sm.cancel()
        self._clear_timers()
        if self.spinner is not None:
            self.spinner.stop()
            self.spinner.set_visible(False)
        if self.bg is not None:
            self.bg.remove_css_class("is-open")
            self.bg.remove_css_class("is-fading")
        if self.win is not None:
            self.win.set_visible(False)
        if was:
            pth_event_log.log_event("android", "splash_cancel", "android_splash")
        return was

    def close(self):
        self.cancel()
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
