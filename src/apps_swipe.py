#!/usr/bin/env python3
"""Pi5 Touch Home – függőleges húzás: a Kezdőlapon felfelé az Összes app panelje jön az ujjal, a panelen lefelé becsukódik.

A döntések GTK nélkül is futnak: `can_start_swipe`, `classify_drag`, `compute_release_velocity`, `decide_release`. A `Pull`
ezekből ad egy mozdulatfigyelőt bármelyik elemre; amit az ujj visz, az a gazdájáé (`apps_panel.py`).
"""
import time

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import event_log as pth_event_log  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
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
SCROLL_TOP_EPS = 2.0       # a lista csak akkor számít tetején állónak
SETTLE_MS = 200.0          # elengedés utáni sima beúszás / visszacsúszás


def can_start_swipe(page, start_x, start_y, width, height, blocked=False, edge_guard=EDGE_GUARD_PX):
    """Indulhat-e innen a Kezdőlapon az Összes app felhúzása."""
    if blocked or page != "home" or float(width or 0) <= 0 or float(height or 0) <= 0:
        return False
    # A bal és felső szél a lisgd szélgesztusaié marad (bal=Vissza, felső=Escape).
    # A launcher alsó széle már az alsó sáv FÖLÖTT van, így ott nem ütközik
    # a fizikai alsó szélről induló lisgd gesztussal — onnan is indulhat a felhúzás.
    guard = max(0.0, float(edge_guard))
    return float(start_x) > guard and float(start_y) > guard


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


def decide_release(dy, velocity_y, height, direction,
                   distance_frac=DISTANCE_FRAC, fling_v=FLING_PX_PER_S,
                   min_fling_dy=MIN_FLING_DY_PX):
    """Elengedéskor eldönti, hogy átváltson-e (`True`) vagy csússzon vissza (`False`)."""
    sign = {"up": -1.0, "down": 1.0}.get(direction)
    if sign is None:
        return False
    d, v = sign * float(dy), sign * float(velocity_y or 0.0)
    return d >= max(1.0, float(height or 1.0)) * float(distance_frac) or (d >= float(min_fling_dy) and v >= float(fling_v))


def settle_ms(left, height):
    """Az elengedés utáni mozgás ideje, ha még `left` képpont van hátra."""
    return max(80.0, min(240.0, SETTLE_MS * (0.5 + 0.5 * abs(left) / max(1.0, float(height)))))


class Pull:
    """Függőleges húzás egy elemen. A koppintást, a hosszú nyomást és a görgetést nem zavarja: csak akkor veszi át az ujjat,
    ha egyértelműen a `direction` irányba indul.

    `may(x, y)`: innen indulhat-e; `start()`: eldőlt, hogy húzás (hamis: mégsem); `move(út)`: az ujj útja képpontban, a kért
    irányban pozitív; `end(vált, út)`: elengedték."""

    def __init__(self, widget, direction, may, start, move, end):
        self.widget, self.direction = widget, direction
        self.may, self.start, self.move, self.end = may, start, move, end
        self._sign = -1.0 if direction == "up" else 1.0
        self._live = self._locked = False
        self._samples = []          # [(monotonic_ts, dy), ...] az utolsó ~100 ms sebességéhez
        drag = Gtk.GestureDrag()
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.set_button(1)          # érintés + bal egérgomb (VNC-n át is)
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", lambda _g, _dx, dy: self._finish(dy))
        drag.connect("cancel", lambda *_: self._finish(None))
        widget.add_controller(drag)

    def _begin(self, _g, x, y):
        self._locked = False
        self._samples = [(time.monotonic(), 0.0)]
        self._live = bool(self.may(x, y))

    def _update(self, gesture, dx, dy):
        if not self._live:
            return
        now = time.monotonic()
        self._samples.append((now, float(dy)))
        while len(self._samples) > 2 and self._samples[1][0] < now - VELOCITY_WINDOW_S * 1.5:
            self._samples.pop(0)
        if not self._locked:
            state = classify_drag(dx, dy, self.direction)
            if state == "pending":
                return
            if state == "cancel" or not self.start():
                self._live = False
                return
            # Innentől a mozdulaté az ujj, a csempe és a lista elől is
            self._locked = True
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.move(max(0.0, self._sign * float(dy)))

    def _finish(self, dy):
        """`dy`: None, ha a mozdulat megszakadt."""
        was, self._live, self._locked = self._live and self._locked, False, False
        samples, self._samples = self._samples, []
        if not was:
            return
        speed = compute_release_velocity(samples, now=time.monotonic())
        turn = dy is not None and decide_release(dy, speed, self.widget.get_height(), self.direction)
        far = float(samples[-1][1]) if dy is None else float(dy)
        pth_event_log.log_event("gesture", "apps_swipe", "apps_swipe", dir=self.direction, dy=round(far), vel_y=round(speed), switch=turn)
        self.end(turn, max(0.0, self._sign * far))


class AppsSwipeController:
    """A Kezdőlap felhúzása: mikor indulhat, és az Összes app panelje kövesse."""

    def __init__(self, launcher):
        self.app = launcher

    def attach(self):
        panel, over = self.app.apps_panel, self.app.root_overlay

        def may(x, y):
            return can_start_swipe(self.app.stack.get_visible_child_name(), x, y, over.get_width(), over.get_height(),
                                   blocked=self._is_blocked(), edge_guard=max(36, pth_ds.dp(36)))

        def start():
            if self._arranging():       # hosszú nyomás után ugyanaz az ujj már a widgetet viszi
                return False
            self.app.clear_press_state(self.app.home_page)
            self.app.win.set_focus(None)
            return panel.pull_open()
        self._pull = Pull(over, "up", may, start, panel.pull, panel.pull_end)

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
        for name in ("app_switcher", "quick_settings", "home_panel", "apps_panel"):
            obj = getattr(app, name, None)
            if obj is not None and obj.is_visible():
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
        return bool(tmgr is not None and getattr(tmgr, "ctx_menu", None) and tmgr.ctx_menu.visible)
