#!/usr/bin/env python3
"""Pi5 Touch Home – az alsó sáv appsorának animációs motorja (GTK nélkül).

Egyetlen, tiszta állapotgép az appsor buborékjához, az elválasztóhoz és minden ikonhoz:
- Nyitás: a kitűzetlen app ikonja ~200 ms alatt kinő és előtűnik a helyén, a buborék szélesedik,
  a többi ikon simán arrébb csúszik; az elsőnél az elválasztó is megjelenik.
- Bezárás: ~180 ms alatt összemegy és elhalványul, a helye összezárul; az utolsónál az elválasztó is eltűnik.
- Futásjel: középről nyílik ki (200 ms), bezáráskor középre húzódik össze (180 ms).
- Kitűzés / levétel: a stabil azonosító (`mid`) révén az ikon átcsúszik az elválasztó másik oldalára.
- Gyors megszakításnál minden érték a pillanatnyi állásából folytatódik, ugrás és beragadt elem nélkül.
- Mozgás közben a látható helyén koppintható minden aktív ikon; az eltűnő ikon már nem koppintható.
"""
import bar_layout as pth_layout
from topbar import Tween, ease

OPEN_ICON_MS = 200
CLOSE_ICON_MS = 180
ICON_MIN_SCALE = 0.35
SEP_MIN_SCALE = 0.35


class DockIcon:
    """Egyetlen animált app-ikon a sáv közös buborékjában."""

    __slots__ = ("mid", "key", "index", "tex", "cx", "cell_w", "presence", "run", "front", "exiting", "crossed")

    def __init__(self, mid, key, index, tex, cx, cell_w, presence=1.0):
        self.mid = mid
        self.key = key
        self.index = index
        self.tex = tex
        self.cx = Tween(float(cx))
        self.cell_w = Tween(float(cell_w))
        self.presence = Tween(float(presence))
        self.run = Tween(0.0)
        self.front = Tween(0.0)
        self.exiting = False
        self.crossed = False

    def tweens(self):
        return self.cx, self.cell_w, self.presence, self.run, self.front

    @property
    def busy(self):
        return any(t.busy for t in self.tweens())

    @property
    def alpha(self):
        return max(0.0, min(1.0, self.presence.v))

    @property
    def scale(self):
        p = self.alpha
        return ICON_MIN_SCALE + (1.0 - ICON_MIN_SCALE) * p

    def step(self, now):
        moved = False
        for t in self.tweens():
            moved = t.step(now) or moved
        return moved

    def snap(self):
        for t in self.tweens():
            t.end()


class DockMotion:
    """Az appsor buborékjának, elválasztójának és ikonjainak együttes animációja."""

    def __init__(self):
        self.initialized = False
        self.left = Tween(0.0)
        self.right = Tween(0.0)
        self.logo_w = Tween(0.0)
        self.logo_px = Tween(0.0)
        self.sep_x = Tween(0.0)
        self.sep_presence = Tween(0.0)
        self.items = {}         # mid -> DockIcon
        self.order = []         # jelenlegi aktív mid-ek sorrendje
        self._pinned_mids = set()

    def _frame_tweens(self):
        return self.left, self.right, self.logo_w, self.logo_px, self.sep_x, self.sep_presence

    @property
    def busy(self):
        return any(t.busy for t in self._frame_tweens()) or any(it.busy for it in self.items.values())

    def active_dock(self):
        """Igaz, ha a közös buborék rajzolóját kell használni (van app vagy épp visszazáródik az Összes app gombba)."""
        return bool(self.items) or self.busy

    @staticmethod
    def _target_frame(lay, logo_px):
        box = lay.bubbles.get("dock") or lay.bubbles["apps"]
        logo = pth_layout.logo_box(lay)
        return float(box[0]), float(box[0] + box[2]), float(logo[2]), float(logo_px)

    @staticmethod
    def _dock_pad(lay):
        if "dock" not in lay.bubbles or not lay.icons:
            return 0.0
        cells = pth_layout.app_cells(lay)
        return max(0.0, float(lay.bubbles["dock"][0] + lay.bubbles["dock"][2] - cells[-1][1])) if cells else 0.0

    def sync(self, lay, keys, icons, logo_px, mids=None, animated=True, ms_override=None):
        """Új elrendezés és ikonsor célbavétele.

        `lay`: a cél (végleges) `bar_layout.Layout`.
        `keys`: az appok koppintási kulcsai. `mids`: stabil azonosítók (kitűzés/levétel átcsúszásához).
        `icons`: a textúrák (vagy tesztben tetszőleges objektumok).
        """
        t_left, t_right, t_logo_w, t_logo_px = self._target_frame(lay, logo_px)
        t_pad = self._dock_pad(lay)
        cells = pth_layout.app_cells(lay)
        n = min(lay.icons, len(keys), len(icons), len(cells))
        if mids is None or len(mids) < n:
            use_mids = list(keys[:n])
        else:
            use_mids = list(mids[:n])
        # Egyedi mid-ek garantálása
        seen = set()
        for i, m in enumerate(use_mids):
            cand = str(m)
            while cand in seen:
                cand += "+"
            seen.add(cand)
            use_mids[i] = cand

        t_sep = pth_layout.sep_x(lay)
        t_sep_on = t_sep is not None
        new_pinned = set(use_mids[:lay.split]) if lay.split else set(use_mids)

        if not self.initialized or not animated:
            self.initialized = True
            self.left.to(t_left, 0)
            self.right.to(t_right, 0)
            self.logo_w.to(t_logo_w, 0)
            self.logo_px.to(t_logo_px, 0)
            if t_sep_on:
                self.sep_x.to(float(t_sep), 0)
                self.sep_presence.to(1.0, 0)
            else:
                self.sep_x.to(t_right - t_pad, 0)
                self.sep_presence.to(0.0, 0)
            old_marks = {mid: (it.run.b, it.front.b) for mid, it in self.items.items()}
            self.items = {}
            self.order = []
            for i in range(n):
                mid = use_mids[i]
                a, b = cells[i]
                it = DockIcon(mid, keys[i], i, icons[i], (a + b) / 2.0, b - a, presence=1.0)
                r, f = old_marks.get(mid, (0.0, 0.0))
                it.run.to(r, 0)
                it.front.to(f, 0)
                self.items[mid] = it
                self.order.append(mid)
            self._pinned_mids = new_pinned
            return

        ms_open = OPEN_ICON_MS if ms_override is None else int(ms_override)
        ms_close = CLOSE_ICON_MS if ms_override is None else int(ms_override)
        cur_left, cur_right, cur_logo_w = self.left.v, self.right.v, self.logo_w.v
        cur_inner_right = max(cur_left + cur_logo_w, cur_right - t_pad)
        t_inner_left = t_left + t_logo_w
        t_inner_right = max(t_inner_left, t_right - t_pad)

        # Régi aktív elemek pillanatnyi jobb széle (a belépő elválasztó és új ikonok pontos varratához)
        old_pos = {mid: (it.cx.v, it.cell_w.v) for mid, it in self.items.items() if not it.exiting}
        old_pinned = self._pinned_mids

        new_set = set(use_mids)
        entered = any(
            (mid not in self.items) or self.items[mid].exiting or self.items[mid].presence.v < 1.0
            for mid in use_mids
        )
        exited = any(mid not in new_set for mid in self.items)
        move_ms = ms_close if (exited and not entered) else ms_open

        # 1. Megmaradó és belépő elemek
        for i in range(n):
            mid = use_mids[i]
            a, b = cells[i]
            tcx, tcw = (a + b) / 2.0, float(b - a)
            if mid in self.items:
                it = self.items[mid]
                it.exiting = False
                it.key = keys[i]
                it.index = i
                it.tex = icons[i]
                it.crossed = (mid in old_pinned) != (mid in new_pinned)
                it.cx.to(tcx, move_ms, curve=ease)
                it.cell_w.to(tcw, move_ms, curve=ease)
                it.presence.to(1.0, ms_open, curve=ease)
            else:
                # Belépés a megmaradó bal szomszéd és a buborék széle közti nyíló hely közepéről:
                # így egyetlen képkockán sem vágódik le a buborék szélénél és nem ugrik rá a szomszédra.
                start_cx = min(tcx, cur_inner_right)
                start_cx = max(cur_left + cur_logo_w, start_cx)
                it = DockIcon(mid, keys[i], i, icons[i], start_cx, tcw, presence=0.0)
                it.cx.to(tcx, ms_open, curve=ease)
                it.presence.to(1.0, ms_open, curve=ease)
                self.items[mid] = it

        # 2. Kilépő (eltűnő) elemek
        for mid, it in list(self.items.items()):
            if mid not in new_set:
                it.exiting = True
                it.crossed = False
                it.key = None
                it.index = None
                end_cx = max(t_inner_left, min(it.cx.v, t_inner_right))
                it.cx.to(end_cx, ms_close, curve=ease)
                it.presence.to(0.0, ms_close, curve=ease)
                it.run.to(0.0, ms_close, curve=ease)
                it.front.to(0.0, ms_close, curve=ease)

        # 3. Elválasztó
        if t_sep_on:
            if self.sep_presence.v <= 0.0:
                # Az utolsó kitűzött app régi jobb szélétől indul, így nyitáskor sem ér bele az ikonba
                last_pin = use_mids[lay.split - 1] if lay.split <= len(use_mids) else ""
                if last_pin in old_pos:
                    start_sep = old_pos[last_pin][0] + old_pos[last_pin][1] / 2.0
                else:
                    start_sep = min(float(t_sep), cur_inner_right)
                self.sep_x.to(start_sep, 0)
            self.sep_x.to(float(t_sep), move_ms, curve=ease)
            self.sep_presence.to(1.0, ms_open, curve=ease)
        elif self.sep_presence.v > 0.0 or self.sep_presence.b > 0.0:
            # Záráskor az új buborék belső szélével / utolsó kitűzött szélével együtt csukódik össze
            if n > 0:
                end_sep = float(cells[-1][1])
            else:
                end_sep = t_inner_right
            self.sep_x.to(end_sep, ms_close, curve=ease)
            self.sep_presence.to(0.0, ms_close, curve=ease)

        # 4. Buborék és logó
        self.left.to(t_left, move_ms, curve=ease)
        self.right.to(t_right, move_ms, curve=ease)
        self.logo_w.to(t_logo_w, move_ms, curve=ease)
        self.logo_px.to(t_logo_px, move_ms, curve=ease)

        self.order = use_mids
        self._pinned_mids = new_pinned

    def set_marks(self, states, animated=True):
        """Futásjel és előtér-állapot célbavétele minden aktív ikonra (`states`: 0, 1 vagy 2)."""
        for it in self.items.values():
            if it.exiting or it.index is None or it.index >= len(states):
                continue
            st = states[it.index]
            want_run = 1.0 if st > 0 else 0.0
            want_front = 1.0 if st > 1 else 0.0
            ms_r = (OPEN_ICON_MS if want_run >= it.run.v else CLOSE_ICON_MS) if animated else 0
            ms_f = (OPEN_ICON_MS if want_front >= it.front.v else CLOSE_ICON_MS) if animated else 0
            it.run.to(want_run, ms_r, curve=ease)
            it.front.to(want_front, ms_f, curve=ease)

    def step(self, now):
        """Egy képkocka előreléptetése; visszaadja, fut-e még bármilyen mozgás."""
        for t in self._frame_tweens():
            t.step(now)
        for mid, it in list(self.items.items()):
            it.step(now)
            if it.exiting and not it.presence.busy and it.presence.v <= 0.0:
                del self.items[mid]
        if not self.busy:
            for it in self.items.values():
                it.crossed = False
        return self.busy

    def snap_all(self):
        """Minden mozgás azonnali befejezése (pl. animáció kikapcsolásakor)."""
        for t in self._frame_tweens():
            t.end()
        for mid, it in list(self.items.items()):
            if it.exiting:
                del self.items[mid]
            else:
                it.snap()
                it.crossed = False

    def paint_items(self):
        """Rajzolási sorrend: előbb a kilépők, majd a normál aktívak, végül a sávot átszelő (kitűzött/levett) ikonok."""
        exiting = [it for it in self.items.values() if it.exiting and it.alpha > 0.0]
        normal = [self.items[m] for m in self.order if m in self.items and not self.items[m].crossed]
        crossed = [self.items[m] for m in self.order if m in self.items and self.items[m].crossed]
        return exiting + normal + crossed

    def hit_test(self, x, settled_layout):
        """Koppintás célpontja `x` helyen. Nyugalomban a végleges elrendezés, mozgás közben a látható helyek;
        eltűnő (kilépő) ikon soha nem koppintható."""
        if not self.initialized or not self.busy:
            return pth_layout.button_at(settled_layout, x)
        # A többi buborék nem mozdul, azok zónája változatlan
        for name, a, b in settled_layout.zones:
            if name != "apps" and not name.startswith("app") and a <= x < b:
                return name
        left, right, logo_w = self.left.v, self.right.v, self.logo_w.v
        # A sávon látható dokk-buborék területe (kis külső peremmel, mint a _zones-ban)
        dock_lo, dock_hi = left - 6.0, right + 6.0
        if not (dock_lo <= x < dock_hi):
            return None
        if x < left + logo_w:
            return "apps"
        active = sorted(
            (it for it in self.items.values() if not it.exiting and it.index is not None and it.alpha > 0.05),
            key=lambda it: it.cx.v,
        )
        if not active:
            return None
        # Mindegyik aktív ikon a saját látható helyén reagál; két szomszéd közti elválasztó-rés feleződik,
        # de a kilépő ikon üres helyére az utolsó aktív ikon nem nyúlik át.
        spans = []
        for idx, it in enumerate(active):
            lo = it.cx.v - it.cell_w.v / 2.0
            hi = it.cx.v + it.cell_w.v / 2.0
            if idx == 0:
                lo = min(lo, left + logo_w)
            else:
                prev_hi = active[idx - 1].cx.v + active[idx - 1].cell_w.v / 2.0
                if lo > prev_hi:
                    lo = (prev_hi + lo) / 2.0
            if idx + 1 < len(active):
                next_lo = active[idx + 1].cx.v - active[idx + 1].cell_w.v / 2.0
                if next_lo > hi:
                    hi = (hi + next_lo) / 2.0
            else:
                # Ha nincs jobbra kilépő ikon, a buborék jobb széléig érhet a zóna
                has_right_exit = any(ex.exiting and ex.cx.v > hi - 4.0 for ex in self.items.values())
                if not has_right_exit:
                    hi = max(hi, dock_hi)
            spans.append((it, lo, hi))
        for it, lo, hi in spans:
            if lo <= x < hi:
                return f"app{it.index}"
        return None
