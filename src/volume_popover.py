#!/usr/bin/env python3
"""Pi5 Touch Home – Kezdőlapi hangerő gyorspanel és aszinkron PipeWire/wpctl vezérlő.

A GTK-független rész (clamp_volume, volume_icon_name, parse_wpctl_volume,
VolumeThrottler, AsyncWpctlRunner) közvetlenül importálható és unittesztelhető.
A VolumePopover a felső sáv hangszóró-ikonja alatt nyílik meg `ds.GlassCard`
üvegkártyaként, 21 szegmenses főzőlap-csúszkával és 5 mp-es tétlenségi zárással.
"""
import os
import subprocess
import threading
import time

import audio as pth_audio
import design as pth_design

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    GLib = None
    Gtk = None
    pth_ds = None

VOL_LO = 0
VOL_HI = 100
VOL_STEP = 5
VOL_SEND_MS = 80
IDLE_CLOSE_S = 5
USER_GUARD_S = 1.5


def clamp_volume(val):
    """Hangerő százalék (0..100 egész)."""
    try:
        return max(VOL_LO, min(VOL_HI, int(round(float(val)))))
    except (TypeError, ValueError):
        return 50


def volume_icon_name(vol, muted):
    """A felső sáv és a gyorspanel hangszóró-ikonjának neve."""
    if muted:
        return "hang_mute"
    v = clamp_volume(vol)
    if v <= 5:
        return "hang_low"
    if v <= 50:
        return "hang_1"
    return "hang"


def parse_wpctl_volume(output):
    """A `wpctl get-volume @DEFAULT_AUDIO_SINK@` kimenetéből `(százalék, némított)` pár.

    Érvénytelen kimenetnél `(None, False)`.
    """
    txt = str(output or "")
    muted = "MUTED" in txt
    parts = txt.split()
    try:
        val = clamp_volume(float(parts[1]) * 100.0)
        return val, muted
    except (IndexError, ValueError):
        return None, muted


class VolumeThrottler:
    """Leading + trailing edge ritkító a folyamatos húzáshoz.

    Az első változást azonnal továbbítja (ha legalább `interval_s` eltelt az
    utolsó küldés óta), a gyors egymás utáni lépéseket pedig `interval_s`
    ablakonként összevonja, mindig a legfrissebb értéket küldve el.
    """

    def __init__(self, send_fn, interval_s=VOL_SEND_MS / 1000.0,
                 now_fn=None, schedule_fn=None, cancel_fn=None):
        self._send_fn = send_fn
        self._interval = max(0.01, float(interval_s))
        self._now = now_fn or time.monotonic
        self._schedule = schedule_fn
        self._cancel = cancel_fn
        self._last_sent_at = None
        self._pending = None
        self._timer_id = None

    def submit(self, value):
        v = clamp_volume(value)
        now = self._now()
        elapsed = (now - self._last_sent_at) if self._last_sent_at is not None else self._interval
        if self._timer_id is None and elapsed >= self._interval:
            self._pending = None
            self._last_sent_at = now
            self._send_fn(v)
            return True
        self._pending = v
        if self._timer_id is None:
            wait_ms = max(1, int(round((self._interval - elapsed) * 1000.0)))
            if self._schedule is not None:
                self._timer_id = self._schedule(wait_ms, self.flush)
            else:
                self.flush()
        return False

    def flush(self):
        self._timer_id = None
        v, self._pending = self._pending, None
        if v is not None:
            self._last_sent_at = self._now()
            self._send_fn(v)
        return False

    def cancel(self):
        if self._timer_id is not None and self._cancel is not None:
            self._cancel(self._timer_id)
        self._timer_id = None
        self._pending = None


class AsyncWpctlRunner:
    """Egyetlen sorosított háttérszálon futtatja a `wpctl` hangerő-/némításhívásokat.

    A fő szálon soha nem indít/vár folyamatot; ha több hangerő-lépés gyűlik fel
    miközben egy korábbi `wpctl` fut, csak a legfrissebb hangerő kerül végrehajtásra.
    """

    def __init__(self, run_fn=None, on_mute_done=None):
        self._run_fn = run_fn or self._default_run
        self._on_mute_done = on_mute_done
        self._cond = threading.Condition()
        self._next_vol = None
        self._next_mute = None
        self._thread = None
        self._stop = False

    @staticmethod
    def _default_run(cmd):
        if os.environ.get("PTH_TEST") and not os.environ.get("PTH_TEST_AUDIO"):
            return 0
        try:
            r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                env=dict(os.environ, LC_ALL="C", LANG="C"),
            )
            return r.returncode
        except (OSError, subprocess.TimeoutExpired):
            return 1

    def _ensure_worker(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def set_volume(self, pct):
        v = clamp_volume(pct)
        with self._cond:
            self._next_vol = v
            self._ensure_worker()
            self._cond.notify()

    def set_mute(self, muted):
        m = bool(muted)
        with self._cond:
            self._next_mute = m
            self._ensure_worker()
            self._cond.notify()

    def stop(self, timeout=2.0):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _loop(self):
        while True:
            with self._cond:
                while not self._stop and self._next_vol is None and self._next_mute is None:
                    self._cond.wait(timeout=5.0)
                    if not self._stop and self._next_vol is None and self._next_mute is None:
                        return
                if self._stop:
                    return
                vol = self._next_vol
                self._next_vol = None
                mute = self._next_mute
                self._next_mute = None
            if vol is not None:
                self._run_fn([
                    "wpctl", "set-volume", "-l", "1.0",
                    "@DEFAULT_AUDIO_SINK@", f"{vol / 100:.2f}",
                ])
            if mute is not None:
                self._run_fn([
                    "wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@",
                    "1" if mute else "0",
                ])
                if self._on_mute_done is not None:
                    self._on_mute_done()


class VolumePopover:
    """Kezdőlapi hangerő gyorspanel a felső sáv hangszóró-ikonja alatt."""

    def __init__(self, launcher, wallpaper_view, anchor_btn):
        self.app = launcher
        self._wp = wallpaper_view
        self.anchor = anchor_btn
        self.visible = False
        self._dragging = False
        self._user_ts = 0.0
        self._idle_tid = 0
        self._close_tid = 0
        self._anim_gen = 0
        self._out_loading = False
        self._output_text = ""

        self.runner = AsyncWpctlRunner(
            on_mute_done=lambda: GLib.idle_add(self._after_mute),
        )
        self.throttler = VolumeThrottler(
            send_fn=self.runner.set_volume,
            interval_s=VOL_SEND_MS / 1000.0,
            schedule_fn=lambda ms, cb: GLib.timeout_add(ms, cb),
            cancel_fn=GLib.source_remove,
        )
        self._build()

    def _build(self):
        dp = pth_ds.dp
        S = pth_design.SIZE
        theme = self.app.current_ds_theme()
        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            css_classes=["ds", f"ds-{theme}", "ds-vol-backdrop"],
        )
        self.backdrop.set_visible(False)

        click = Gtk.GestureClick()
        click.connect("released", self._on_backdrop_click)
        self.backdrop.add_controller(click)

        self.card_wrap = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            css_classes=["ds-vol-wrap"],
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            width_request=dp(S["vol_panel_w"]),
            hexpand=False,
            vexpand=False,
        )
        self.card = pth_ds.GlassCard(self._wp, css=["ds-vol-card"], spacing=dp(12))
        self.card_wrap.append(self.card.widget)
        self.backdrop.append(self.card_wrap)

        # 1. Fejléc: hangszóró-ikon + Hangerő + (kimenet neve) + százalék (tnum)
        head = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER)
        self.head_icon = pth_ds.Icon("hang", size_dp=22)
        head.append(self.head_icon.widget)

        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(1),
                         hexpand=True, valign=Gtk.Align.CENTER)
        self.title_lbl = pth_ds.label("Hangerő", ("ds-vol-title",), ellipsize=False)
        self.out_lbl = pth_ds.label("", ("ds-vol-out",))
        self.out_lbl.set_visible(False)
        titles.append(self.title_lbl)
        titles.append(self.out_lbl)
        head.append(titles)

        self.pct_lbl = pth_ds.label("50%", ("ds-vol-pct",), xalign=1.0,
                                    ellipsize=False, valign=Gtk.Align.CENTER)
        head.append(self.pct_lbl)
        self.card.body.append(head)

        # 2. Főzőlap hangerő-csúszka (5%-os fokozatokkal)
        self.level = pth_ds.Level(
            VOL_LO, VOL_HI, VOL_STEP, 50,
            on_change=self._on_slider_change,
            on_drag_state=self._on_drag_state,
            css=("ds-vol-level",),
            height_dp=S["vol_level"],
        )
        self.card.body.append(self.level.widget)

        # 3. Némítás gomb
        self.mute_btn = Gtk.Button(css_classes=["ds-vol-mute"], hexpand=True)
        mbox = Gtk.Box(spacing=dp(8), halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.mute_icon = pth_ds.Icon("hang_mute", size_dp=18)
        self.mute_lbl = pth_ds.label("Némítás", xalign=0.5, ellipsize=False)
        mbox.append(self.mute_icon.widget)
        mbox.append(self.mute_lbl)
        self.mute_btn.set_child(mbox)
        self.mute_btn.connect("clicked", lambda *_: self._toggle_mute())
        self.card.body.append(self.mute_btn)

        self._paint_colors()

    def _paint_colors(self):
        pal = pth_design.palette(
            self.app.current_ds_theme(),
            (self.app.settings_dict().get("display") or {}).get("accent")
            if hasattr(self.app, "settings_dict") else None,
        )
        self.head_icon.set_color(pal["glass_fg"])
        muted = bool(getattr(self.app, "muted", False))
        self.mute_icon.set_color(pal["danger_fg"] if muted else pal["glass_fg"])

    def set_theme(self, ds_theme):
        for t in ("light", "dark"):
            pth_ds.set_class(self.backdrop, f"ds-{t}", t == ds_theme)
        self._paint_colors()

    def set_animations(self, on):
        pth_ds.set_class(self.backdrop, "no-anim", not bool(on))

    def _on_backdrop_click(self, _gesture, _n, x, y):
        ok, rect = self.card_wrap.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.close()

    def _position(self):
        dp = pth_ds.dp
        S = pth_design.SIZE
        ok, rect = self.anchor.compute_bounds(self.backdrop)
        panel_w = dp(S["vol_panel_w"])
        root_w = self.backdrop.get_width() or dp(1280)
        if ok and rect.get_width() > 0:
            left = max(dp(S["home_bar_pad_x"]), int(rect.get_x() - dp(16)))
            left = min(left, max(dp(S["home_bar_pad_x"]), root_w - panel_w - dp(S["home_bar_pad_x"])))
            top = int(rect.get_y() + rect.get_height() + dp(8))
        else:
            left = dp(S["home_bar_pad_x"])
            top = dp(60)
        self.card_wrap.set_margin_start(left)
        self.card_wrap.set_margin_top(top)

    def open(self):
        self._anim_gen += 1
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self.set_theme(self.app.current_ds_theme())
        self.visible = True
        self.app.sync_nav_state(notify=False)
        self._position()
        self.on_volume(force=True)
        self._refresh_output()
        self.app._vol_read()
        self.card_wrap.remove_css_class("is-closing")
        self.card_wrap.remove_css_class("is-open")
        self.backdrop.set_visible(True)
        self.card_wrap.add_css_class("is-open")
        self.card.queue_draw()
        self._reset_idle()

    def close(self, immediate=False):
        self._cancel_idle()
        self._dragging = False
        was = self.visible
        self.visible = False
        if was:
            self.app.sync_nav_state(notify=False)
        self._anim_gen += 1
        gen = self._anim_gen
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self.card_wrap.remove_css_class("is-open")
        if immediate or not was or self.backdrop.has_css_class("no-anim"):
            self.card_wrap.remove_css_class("is-closing")
            self.backdrop.set_visible(False)
            return
        self.card_wrap.add_css_class("is-closing")

        def finish():
            self._close_tid = 0
            if gen == self._anim_gen and not self.visible:
                self.card_wrap.remove_css_class("is-closing")
                self.backdrop.set_visible(False)
            return False

        self._close_tid = GLib.timeout_add(pth_design.MOTION["popover_out"] + 20, finish)

    def toggle(self):
        if self.visible:
            self.close()
        else:
            self.open()

    def _cancel_idle(self):
        if self._idle_tid:
            GLib.source_remove(self._idle_tid)
            self._idle_tid = 0

    def _reset_idle(self):
        self._cancel_idle()
        if not self.visible or self._dragging:
            return
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_VOL_POPOVER"):
            return
        self._idle_tid = GLib.timeout_add_seconds(IDLE_CLOSE_S, self._on_idle_timeout)

    def _on_idle_timeout(self):
        self._idle_tid = 0
        if self.visible and not self._dragging:
            self.close()
        return False

    def _on_drag_state(self, dragging):
        self._dragging = bool(dragging)
        if self._dragging:
            self._cancel_idle()
        else:
            self._reset_idle()

    def _on_slider_change(self, v):
        v = clamp_volume(v)
        self._user_ts = time.monotonic()
        self._reset_idle()
        muted = bool(getattr(self.app, "muted", False))
        self.app.apply_volume_ui(v, muted, from_popover=True)
        self._update_widgets(v, muted, update_slider=False)
        self.throttler.submit(v)

    def _toggle_mute(self):
        self._user_ts = time.monotonic()
        self._reset_idle()
        new_muted = not bool(getattr(self.app, "muted", False))
        vol = getattr(self.app, "volume", None)
        if vol is None:
            vol = self.level.value
        self.app.apply_volume_ui(vol, new_muted, from_popover=True)
        self._update_widgets(vol, new_muted, update_slider=False)
        self.runner.set_mute(new_muted)

    def _after_mute(self):
        self.app._vol_read()
        return False

    def _update_widgets(self, vol, muted, update_slider=True):
        v = clamp_volume(vol if vol is not None else self.level.value)
        if update_slider:
            self.level.set_value(v)
        self.level.widget.set_opacity(0.45 if muted else 1.0)
        self.pct_lbl.set_label("Néma" if muted else f"{v}%")
        self.head_icon.set_name(volume_icon_name(v, muted))
        pth_ds.set_class(self.mute_btn, "is-muted", bool(muted))
        self.mute_lbl.set_label("Némítás feloldása" if muted else "Némítás")
        self._paint_colors()

    def on_volume(self, force=False):
        """Külső vagy induló hangerő-frissítés (húzás közben és 1,5 mp-ig nem írja felül a csúszkát)."""
        vol = getattr(self.app, "volume", None)
        muted = bool(getattr(self.app, "muted", False))
        guard_active = (not force) and (self._dragging or (time.monotonic() - self._user_ts) < USER_GUARD_S)
        if guard_active:
            return
        if vol is not None:
            self._update_widgets(vol, muted, update_slider=True)
        else:
            self._update_widgets(self.level.value, muted, update_slider=False)

    def _refresh_output(self):
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_OUTPUT") is not None:
            self._set_output_label(os.environ.get("PTH_DEMO_OUTPUT", ""))
            return
        if self._out_loading:
            return
        self._out_loading = True

        def work():
            st = pth_audio.get_audio_state()
            lbl = pth_audio.active_output_label(st)
            GLib.idle_add(self._apply_output_label, lbl)

        threading.Thread(target=work, daemon=True).start()

    def _apply_output_label(self, lbl):
        self._out_loading = False
        self._set_output_label(lbl)
        return False

    def _set_output_label(self, lbl):
        txt = str(lbl or "").strip()
        self._output_text = txt
        self.out_lbl.set_label(txt)
        self.out_lbl.set_visible(bool(txt))
