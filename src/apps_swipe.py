#!/usr/bin/env python3
"""Pi5 Touch Home – Kezdőlap ↔ Összes app ujjkövető függőleges húzás.

GTK nélkül importálható és egységtesztelhető tiszta döntési logika:
  - can_start_swipe(...)
  - classify_drag(...)
  - decide_release(...)
  - clamp_progress(...)
  - ease_out_cubic(...)

GTK4 `AppsSwipeController`: az `apps_page.widget` közvetlenül a `root_overlay`-ben
ül a `stack` fölött, így húzás közben egyetlen `get-child-position` eltolással
(0 oldal-újraépítés, 0 fókuszlopás, ~60 FPS) csúszik fel és le a valódi Kezdőlap fölött.
"""
import time

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import event_log as pth_event_log  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    GLib = None
    Gtk = None
    pth_ds = None
    pth_event_log = None

EDGE_GUARD_PX = 48.0       # bal / felső szél: a lisgd szélmozdulataié marad
LOCK_PX = 12.0             # ennyi mozgás után dől el, hogy koppintás vagy húzás
VERTICAL_RATIO = 1.4       # |dy| >= 1.4 * |dx| szükséges a függőleges zároláshoz
DISTANCE_FRAC = 0.12       # a képernyő magasságának ~12%-a átvált
FLING_PX_PER_S = 300.0     # könnyed pöccintés (px/mp) átvált rövidebb húzásnál is
VELOCITY_WINDOW_S = 0.10   # a sebesség az elengedés előtti utolsó ~100 ms-ból számítva
MIN_FLING_DY_PX = 20.0     # apró visszahúzásnál ne váltson át pöccintésre
SCROLL_TOP_EPS = 2.0       # az Összes app lista csak akkor számít tetején állónak
SETTLE_MS = 200.0          # elengedés utáni sima beúszás / visszacsúszás


def ease_out_cubic(t):
    x = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - x) ** 3


def can_start_swipe(page, start_x, start_y, width, height,
                    scroll_y_at_start=0.0, blocked=False, edge_guard=EDGE_GUARD_PX):
    """Eldönti, hogy az adott indulópontból és állapotból indulhat-e az oldalhúzás.

    Visszaadja: `'up'` (Kezdőlap → Összes app), `'down'` (Összes app → Kezdőlap), vagy `None`.
    """
    if blocked:
        return None
    w = float(width or 0)
    h = float(height or 0)
    if w <= 0 or h <= 0:
        return None
    x = float(start_x)
    y = float(start_y)
    eg = max(0.0, float(edge_guard))
    # A bal és felső szél a lisgd szélgesztusaié marad (bal=Vissza, felső=Escape).
    # A launcher alsó széle már az alsó sáv (waybar) FÖLÖTT van, így ott nem ütközik
    # a fizikai alsó szélről induló lisgd gesztussal — onnan is indulhat a felhúzás.
    if x <= eg or y <= eg:
        return None
    if page == "home":
        return "up"
    if page == "apps":
        if float(scroll_y_at_start or 0.0) > SCROLL_TOP_EPS:
            return None
        return "down"
    return None


def classify_drag(dx, dy, allowed_dir, lock_px=LOCK_PX, ratio=VERTICAL_RATIO):
    """Besorolja a jelenlegi elmozdulást.

    Visszaadja: `'pending' | 'commit' | 'cancel'`.
      - `'commit'`: egyértelműen a megengedett függőleges irányban indult (ujjkövetés indul)
      - `'cancel'`: vízszintes, rossz irányú vagy bizonytalan mozdulat (a lista/gomb marad)
    """
    adx = abs(float(dx))
    ady = abs(float(dy))
    if max(adx, ady) < float(lock_px):
        return "pending"
    if ady < float(ratio) * adx:
        return "cancel"
    if allowed_dir == "up":
        return "commit" if float(dy) < 0 else "cancel"
    if allowed_dir == "down":
        return "commit" if float(dy) > 0 else "cancel"
    return "cancel"


def clamp_progress(dy, height, direction):
    """Ujjkövetés haladása `0.0 .. 1.0` között (`0` = kiindulás, `1` = céloldal)."""
    h = max(1.0, float(height or 1.0))
    d = float(dy)
    if direction == "up":
        return max(0.0, min(1.0, -d / h))
    if direction == "down":
        return max(0.0, min(1.0, d / h))
    return 0.0


def compute_release_velocity(samples, now=None, window_s=VELOCITY_WINDOW_S):
    """Kiszámítja az elengedés előtti utolsó ~100 ms függőleges sebességét (px/mp).

    `samples`: `[(monotonic_ts, dy), ...]` időrendben.
    Ha az utolsó minta régebbi a `window_s` ablaknál (megállt az ujj elengedés előtt),
    `0.0`-t ad vissza.
    """
    if not samples:
        return 0.0
    end_t = float(samples[-1][0]) if now is None else float(now)
    win = max(0.02, float(window_s))
    if (end_t - float(samples[-1][0])) > win:
        return 0.0
    cutoff = end_t - win - 1e-6
    recent = [(float(t), float(y)) for t, y in samples if float(t) >= cutoff]
    if len(recent) < 2:
        # Ha csak 1 minta esett az ablakba, vegyük hozzá az közvetlenül előtte lévő mintát
        if len(samples) >= 2:
            recent = [(float(samples[-2][0]), float(samples[-2][1])),
                      (float(samples[-1][0]), float(samples[-1][1]))]
        else:
            return 0.0
    t0, y0 = recent[0]
    t1, y1 = recent[-1]
    dt = t1 - t0
    if dt <= 0.001:
        return 0.0
    return (y1 - y0) / max(0.008, dt)


def settle_interrupt_plan(target_page, switch):
    """Eldönti, mi történjen, ha a beúszás animációját új koppintás/húzás szakítja meg."""
    if target_page in ("home", "apps"):
        return {"commit": True, "target_page": target_page, "switch": bool(switch)}
    return {"commit": False, "target_page": None, "switch": False}


def decide_release(dy, velocity_y, height, direction,
                   distance_frac=DISTANCE_FRAC, fling_v=FLING_PX_PER_S,
                   min_fling_dy=MIN_FLING_DY_PX):
    """Elengedéskor eldönti, hogy átváltson-e (`True`) vagy csússzon vissza (`False`)."""
    h = max(1.0, float(height or 1.0))
    d = float(dy)
    vy = float(velocity_y or 0.0)
    if direction == "up":
        if d <= -h * float(distance_frac):
            return True
        if d <= -float(min_fling_dy) and vy <= -float(fling_v):
            return True
        return False
    if direction == "down":
        if d >= h * float(distance_frac):
            return True
        if d >= float(min_fling_dy) and vy >= float(fling_v):
            return True
        return False
    return False


class AppsSwipeController:
    """GTK4 ujjkövető húzásvezérlő a Kezdőlap és az Összes app között (`root_overlay`)."""

    def __init__(self, launcher):
        self.app = launcher
        self._active_dir = None     # 'up' | 'down' | None
        self._locked = False
        self._cancelled = False
        self._scroll_y_start = 0.0
        self._start_x = 0.0
        self._start_y = 0.0
        self._last_dy = 0.0
        self._last_ts = 0.0
        self._vel_y = 0.0
        self._samples = []          # [(monotonic_ts, dy), ...] az utolsó ~100 ms sebességéhez
        self._height = 720.0
        self._offset_y = None       # None = alapértelmezett, float = aktív Y eltolás (px)
        self._anim_tick_id = 0
        self._anim_from = 0.0
        self._anim_to = 0.0
        self._anim_t0 = 0.0
        self._anim_dur = SETTLE_MS / 1000.0
        self._anim_target_page = None
        self._anim_switch = False
        self._attached = False

    def attach(self):
        if self._attached or Gtk is None:
            return
        ov = getattr(self.app, "root_overlay", None)
        apps_w = getattr(getattr(self.app, "apps_page", None), "widget", None)
        if ov is None or apps_w is None:
            return
        self._attached = True
        ov.connect("get-child-position", self._on_child_position)

        # Egyetlen CAPTURE drag-vezérlő a root_overlay-en: a csempék koppintását / hosszú
        # nyomását NEM blokkolja, csak egyértelmű függőleges húzásnál veszi át a sorozatot.
        drag = Gtk.GestureDrag()
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.set_button(1)  # érintés + bal egérgomb (VNC-n át is működik!)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        drag.connect("cancel", self._on_drag_cancel)
        ov.add_controller(drag)
        self._drag = drag

    def _animations_on(self):
        try:
            return bool((self.app.settings_dict().get("display") or {}).get("animations", True))
        except Exception:
            return True

    def _arranging(self):
        """A widgetek rendezése közben a felfelé húzás is a widgeté."""
        board = getattr(self.app, "home_board", None)
        return board is not None and board.arranging

    def _is_blocked(self):
        app = self.app
        if getattr(app, "nav", None) is not None and app.nav.is_first_run():
            return True
        if self._arranging():
            return True
        if getattr(app, "app_switcher", None) and app.app_switcher.is_visible():
            return True
        if getattr(app, "quick_settings", None) and app.quick_settings.is_visible():
            return True
        if getattr(app, "home_panel", None) and app.home_panel.is_visible():
            return True
        if getattr(app, "power_menu", None) and app.power_menu.visible:
            return True
        if getattr(app, "vol_popover", None) and app.vol_popover.visible:
            return True
        # Tisztító zár (külső clean_lock.py folyamat)
        sf = getattr(app, "settings_frame", None)
        cp = getattr(sf, "_clean_proc", None) if sf is not None else None
        if cp is not None and cp.poll() is None:
            return True
        # Aktív beállítás-kategória modálja
        if sf is not None:
            cur_entry = (getattr(sf, "cats", None) or {}).get(getattr(sf, "current", None))
            impl = cur_entry.get("impl") if isinstance(cur_entry, dict) else None
            cat_modal = getattr(impl, "_modal", None) if impl is not None else None
            if cat_modal is not None and getattr(cat_modal, "visible", False):
                return True
        # Csempe kontextusmenü / szerkesztés
        tmgr = getattr(app, "tiles_mgr", None)
        if tmgr is not None and getattr(tmgr, "ctx_menu", None) and tmgr.ctx_menu.visible:
            return True
        return False

    def _current_page(self):
        st = getattr(self.app, "stack", None)
        return st.get_visible_child_name() if st is not None else "home"

    def _on_child_position(self, overlay, widget, alloc):
        apps_w = getattr(getattr(self.app, "apps_page", None), "widget", None)
        if widget is not apps_w or self._offset_y is None:
            return False
        w = max(1, overlay.get_width())
        h = max(1, overlay.get_height())
        alloc.x = 0
        alloc.y = int(round(self._offset_y))
        alloc.width = w
        alloc.height = h
        return True

    def _set_offset(self, y):
        self._offset_y = y
        ov = getattr(self.app, "root_overlay", None)
        if ov is not None:
            ov.queue_allocate()

    def _stop_anim(self):
        if self._anim_tick_id:
            apps_w = getattr(getattr(self.app, "apps_page", None), "widget", None)
            if apps_w is not None:
                try:
                    apps_w.remove_tick_callback(self._anim_tick_id)
                except Exception:
                    pass
            self._anim_tick_id = 0

    def _edge_guard_px(self):
        if pth_ds is not None:
            try:
                return float(max(36, pth_ds.dp(36)))
            except Exception:
                pass
        return EDGE_GUARD_PX

    def _cancel_tile_long_presses(self):
        if hasattr(self.app, "clear_press_state"):
            self.app.clear_press_state(getattr(self.app, "home_page", None))
            self.app.clear_press_state(getattr(getattr(self.app, "apps_page", None), "widget", None))

    def _prepare_apps_for_swipe_up(self):
        ap = getattr(self.app, "apps_page", None)
        if ap is None:
            return
        if self.app.win:
            self.app.win.set_focus(None)
        if pth_ds is not None:
            pth_ds.disarm_entry(ap.search_entry)
        # Ne épüljön újra húzás közben, csak ha valóban piszkos vagy először nyílik
        ap.on_show(preserve_scroll=False, scroll_y=0)
        ap.widget.set_visible(True)

    def _prepare_home_under_apps(self):
        st = getattr(self.app, "stack", None)
        if st is None:
            return
        prev_t = st.get_transition_type()
        prev_d = st.get_transition_duration()
        st.set_transition_type(Gtk.StackTransitionType.NONE)
        st.set_transition_duration(0)
        st.set_visible_child_name("home")
        st.set_transition_type(prev_t)
        st.set_transition_duration(prev_d)
        ap = getattr(self.app, "apps_page", None)
        if ap is not None:
            ap.widget.set_visible(True)

    def _complete_pending_anim(self):
        """Beúszás alatti koppintás/új húzás: azonnal fejezze be az átváltást a céloldalon."""
        if not self._anim_tick_id:
            return False
        plan = settle_interrupt_plan(self._anim_target_page, self._anim_switch)
        self._stop_anim()
        self._anim_target_page = None
        self._anim_switch = False
        if plan["commit"]:
            self._finish_commit(plan["target_page"], switch=plan["switch"])
        else:
            self._set_offset(None)
        return True

    def _on_drag_begin(self, _g, x, y):
        if self._anim_tick_id:
            self._complete_pending_anim()
        self._active_dir = None
        self._locked = False
        self._cancelled = False
        now = time.monotonic()
        self._last_dy = 0.0
        self._vel_y = 0.0
        self._last_ts = now
        self._samples = [(now, 0.0)]
        self._start_x = float(x)
        self._start_y = float(y)

        ov = getattr(self.app, "root_overlay", None)
        w = ov.get_width() if ov is not None else 1280
        h = ov.get_height() if ov is not None else 664
        self._height = max(100.0, float(h))
        page = self._current_page()
        ap = getattr(self.app, "apps_page", None)
        sy = ap.get_scroll_y() if (ap is not None and page == "apps") else 0.0
        self._scroll_y_start = sy
        d = can_start_swipe(
            page, x, y, w, h,
            scroll_y_at_start=sy,
            blocked=self._is_blocked(),
            edge_guard=self._edge_guard_px(),
        )
        if d is None:
            self._cancelled = True
            return
        self._active_dir = d
        board = getattr(self.app, "home_board", None)
        if d == "down" and board is not None:       # lehúzás jöhet: a Kezdőlap már az ujj letételekor éljen
            board.about_to_show()

    def _on_drag_update(self, g, dx, dy):
        if self._cancelled or self._active_dir is None:
            return
        if not self._locked and self._arranging():      # hosszú nyomás után ugyanaz az ujj már a widgetet viszi
            self._cancelled = True
            return
        now = time.monotonic()
        self._samples.append((now, float(dy)))
        cutoff = now - (VELOCITY_WINDOW_S * 1.5)
        if len(self._samples) > 32 or (len(self._samples) > 2 and self._samples[0][0] < cutoff):
            keep = [(t, y) for t, y in self._samples if t >= cutoff]
            self._samples = keep if len(keep) >= 2 else self._samples[-2:]
        self._vel_y = compute_release_velocity(self._samples, now=now)
        self._last_dy = float(dy)
        self._last_ts = now

        if not self._locked:
            state = classify_drag(dx, dy, self._active_dir)
            if state == "pending":
                return
            if state == "cancel":
                self._cancelled = True
                return
            # Zárolás függőleges húzásra: átvesszük a sorozatot a csempe / lista elől!
            self._locked = True
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            self._cancel_tile_long_presses()
            if self.app.win:
                self.app.win.set_focus(None)
            # Ha a billentyűzet nyitva volt az Összes appban, záráskor tűnjön el
            if self._active_dir == "down":
                if hasattr(self.app, "apps_page") and self.app.apps_page is not None:
                    pth_ds.disarm_entry(self.app.apps_page.search_entry)
                if hasattr(self.app, "_set_osk_visible_helper"):
                    self.app._set_osk_visible_helper(False)
                if self._animations_on():
                    self._prepare_home_under_apps()
            elif self._active_dir == "up" and self._animations_on():
                self._prepare_apps_for_swipe_up()

        if not self._animations_on():
            return
        p = clamp_progress(dy, self._height, self._active_dir)
        if self._active_dir == "up":
            self._set_offset((1.0 - p) * self._height)
        else:
            self._set_offset(p * self._height)

    def _on_drag_end(self, _g, _dx, dy):
        d = self._active_dir
        was_locked = self._locked
        cancelled = self._cancelled
        self._active_dir = None
        self._locked = False
        self._cancelled = False
        if cancelled or not was_locked or d is None:
            return
        now = time.monotonic()
        vel_y = compute_release_velocity(self._samples, now=now)
        self._vel_y = vel_y
        self._samples = []
        switch = decide_release(dy, vel_y, self._height, d)
        target_page = ("apps" if d == "up" else "home") if switch else ("home" if d == "up" else "apps")
        if pth_event_log is not None:
            pth_event_log.log_event(
                "gesture", "apps_swipe", "apps_swipe",
                dir=d, dy=round(float(dy)), vel_y=round(float(vel_y)),
                switch=bool(switch), target=target_page,
            )
        if not self._animations_on():
            self._finish_commit(target_page, switch=switch)
            return
        cur_y = self._offset_y if self._offset_y is not None else (0.0 if d == "down" else self._height)
        end_y = 0.0 if target_page == "apps" else self._height
        self._start_settle(cur_y, end_y, target_page, switch=switch)

    def _on_drag_cancel(self, _g, _seq):
        if self._locked and self._active_dir is not None:
            d = self._active_dir
            stay_page = "home" if d == "up" else "apps"
            cur_y = self._offset_y if self._offset_y is not None else (self._height if d == "up" else 0.0)
            end_y = self._height if stay_page == "home" else 0.0
            if self._animations_on():
                self._start_settle(cur_y, end_y, stay_page, switch=False)
            else:
                self._finish_commit(stay_page, switch=False)
        self._active_dir = None
        self._locked = False
        self._cancelled = False

    def _start_settle(self, from_y, to_y, target_page, switch):
        self._stop_anim()
        apps_w = getattr(getattr(self.app, "apps_page", None), "widget", None)
        if apps_w is None:
            self._finish_commit(target_page, switch=switch)
            return
        self._anim_from = float(from_y)
        self._anim_to = float(to_y)
        self._anim_t0 = time.monotonic()
        self._anim_dur = max(0.08, min(0.24, (SETTLE_MS / 1000.0) * (0.5 + 0.5 * abs(to_y - from_y) / max(1.0, self._height))))
        self._anim_target_page = target_page
        self._anim_switch = bool(switch)

        def _tick(_widget, _clock):
            elapsed = time.monotonic() - self._anim_t0
            t = elapsed / self._anim_dur
            if t >= 1.0:
                tp = self._anim_target_page
                sw_flag = self._anim_switch
                self._anim_tick_id = 0
                self._anim_target_page = None
                self._anim_switch = False
                self._finish_commit(tp, switch=sw_flag)
                return GLib.SOURCE_REMOVE
            e = ease_out_cubic(t)
            self._set_offset(self._anim_from + (self._anim_to - self._anim_from) * e)
            return GLib.SOURCE_CONTINUE

        self._anim_tick_id = apps_w.add_tick_callback(_tick)

    def _finish_commit(self, target_page, switch):
        self._set_offset(None)
        ap = getattr(self.app, "apps_page", None)
        st = getattr(self.app, "stack", None)
        if ap is None or st is None:
            return
        if target_page == "apps":
            if self.app.win:
                self.app.win.set_focus(None)
            pth_ds.disarm_entry(ap.search_entry)
            ap.widget.set_visible(True)
            if switch and getattr(self.app, "nav", None) is not None:
                # Ugyanaz a navigációs állapot, mint gombos megnyitásnál (animáció nélkül, mert már helyén van!)
                self.app._show_apps_from_swipe()
            else:
                prev_t = st.get_transition_type()
                prev_d = st.get_transition_duration()
                st.set_transition_type(Gtk.StackTransitionType.NONE)
                st.set_transition_duration(0)
                st.set_visible_child_name("apps")
                st.set_transition_type(prev_t)
                st.set_transition_duration(prev_d)
        else:
            ap.on_leave()
            ap.widget.set_visible(False)
            if switch and getattr(self.app, "nav", None) is not None:
                self.app._show_home_from_swipe()
            else:
                prev_t = st.get_transition_type()
                prev_d = st.get_transition_duration()
                st.set_transition_type(Gtk.StackTransitionType.NONE)
                st.set_transition_duration(0)
                st.set_visible_child_name("home")
                st.set_transition_type(prev_t)
                st.set_transition_duration(prev_d)
