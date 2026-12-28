#!/usr/bin/env python3
"""Pi5 Touch Home – az appsor az alsó sávon (Megjelenés › Navigációs sáv › Appok az alsó sávon), a Kezdőlap oldala.

Itt dől el, hol van most az appsor (`Dock.on`): a sávon, ha a gazda kérte, és a saját sáv fut; a tartalék sáv (waybar)
alatt visszajön a Kezdőlapra. A sáv (bar.py) csak rajzol és érzékel: az ikonok kész képét egyetlen fájlban kapja, és csak
akkor, ha valamelyik más lett; a futó, az elöl lévő és az induló appot külön üzenet mondja meg neki. Ezeket a Kezdőlap
meglévő ablakfigyelője adja, külön lekérdezés nincs.

Az ikon ugyanaz az elem, mint a Kezdőlapon (`TilesManager.build_tile_badge`), csak képernyőn kívül kirajzolva (`Oven`).

GTK nélkül is importálható: `resolve_place`, `states`, `decide`."""
import hashlib
import os
import time

import bar_layout as pth_layout
import bar_link as pth_link
import event_log as pth_event_log
import running_apps as pth_running
import toplevels as pth_toplevels
import window_pairs as pth_pairs

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk  # noqa: E402

    import android as pth_android  # noqa: E402
    import design as pth_design  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import tiles as pth_tiles  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = GLib = Gtk = LS = pth_android = pth_design = pth_ds = pth_tiles = None

AGAIN_S = 0.6           # ugyanarra az ikonra ennyin belül a második koppintás ugyanaz a mozdulat
ARMED_MS = 60           # ennyit vár a koppintás az érintésolvasó jelzésére, hogy a kész képpel indulhasson
CLOSE_MS, CLOSE_MAX_S = 30, 0.6     # a nyitott panel eltűnését ilyen sűrűn nézzük, és legfeljebb eddig várjuk meg
MENU_GAP = 12           # dp: a menü és a sáv, illetve a képernyő széle közt


# ------------------------------------------------------------------ döntések
def resolve_place(wanted, linked, mode, was):
    """A sávon van-e az appsor. `linked`: él-e a kapcsolat a saját sávval, `mode`: mit futtat a felügyelő, `was`: a
    mostani hely. A saját sáv újraindulása alatt minden marad; a tartalék sávnál a Kezdőlapra kerül, és csak akkor megy
    vissza, amikor a saját sáv már jelentkezett."""
    if not wanted:
        return False
    return True if linked else False if mode == "waybar" else was


def states(tiles, cfg, wins, front, android_pkg=""):
    """Csempénként 0, 1 (fut) vagy 2 (elöl van). `front`: az elöl lévő ablakok (osztott nézetben kettő)."""
    def named(ws):
        return [(str(w.get("app_id") or ""), str(w.get("title") or "")) for w in ws]
    apps = named(w for w in wins if not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title")))
    top = named(front)
    best = pth_running.best_ranks(tiles, cfg, [*apps, *top], android_pkg)
    return [2 if pth_running.is_tile_running(t, cfg, top, android_active_pkg=android_pkg, demo_tokens=(), best=best) else
            int(pth_running.is_tile_running(t, cfg, apps, android_active_pkg=android_pkg, best=best)) for t in tiles]


def decide(state, switcher):
    """Mit tegyen a koppintás: `down` (lerakja), `back` (csak az Appváltó csukódik, mint a kártyájánál) vagy `open`."""
    if state < 2:
        return "open"
    return "back" if switcher else "down"


def keys_of(tiles):
    """A csempék azonosítója a sávnak; ismétlődő vagy hiányzó azonosítónál is egyedi."""
    out = []
    for t in tiles:
        key = str(t.get("id") or t.get("name") or "app")
        while key in out:
            key += "+"
        out.append(key)
    return out


# ------------------------------------------------------------------ az ikonok képe
class Oven(Gtk.Widget if Gtk is not None else object):
    """Képernyőn kívüli hely az ikonoknak: rendes elemek, de sosem látszanak; a képük egyszerre készül el."""

    def __init__(self):
        super().__init__(can_target=False, can_focus=False, halign=Gtk.Align.START, valign=Gtk.Align.START)
        self.row = None

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, _w, _h, _baseline):
        if self.row is not None:
            self._lay()

    def do_snapshot(self, _snap):
        pass

    def _lay(self):
        self.row.measure(Gtk.Orientation.HORIZONTAL, -1)
        self.row.measure(Gtk.Orientation.VERTICAL, -1)
        self.row.allocate(self.size[0], self.size[1], -1, None)

    def bake(self, cells, px, theme, renderer):
        """Az elemek egymás mellett, `px` széles helyeken: (képpontok, szélesség), vagy None."""
        self.size = (len(cells) * px, px)
        self.row = Gtk.Box(css_classes=["ds", "ds-home", f"ds-{theme}", "ds-oven"])
        for cell in cells:
            self.row.append(cell)
        self.row.set_parent(self)
        try:
            self._lay()
            snap = Gtk.Snapshot()
            self.snapshot_child(self.row, snap)
            node = snap.to_node()
            if node is None:
                return None
            tex = renderer.render_texture(node, pth_ds.rect(0, 0, *self.size))
            down = Gdk.TextureDownloader.new(tex)
            down.set_format(Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED)
            data, stride = down.download_bytes()
        finally:
            self.row.unparent()
            self.row = None
        data, wide = data.get_data(), len(cells) * px * 4
        return data[:wide * px] if stride == wide else b"".join(data[y * stride:y * stride + wide] for y in range(px))


class Tile:
    """Egy app a sávon az indítás útjának: ugyanazt tudja, mint a Kezdőlap csempegombja (`launcher.begin_tile_launch`)."""

    def __init__(self, dock, key):
        self.dock, self.key, self._css = dock, key, set()
        self.index = self.cfg = None

    def add_css_class(self, name):
        self._css.add(name)
        self.dock.tell_busy()

    def remove_css_class(self, name):
        self._css.discard(name)
        self.dock.tell_busy()

    def has_css_class(self, name):
        return name in self._css


class Menu(pth_tiles.TileContextMenu if pth_tiles is not None else object):
    """Egy app hosszú nyomásának menüje az ikonja fölött, app fölött is: saját rétegen."""

    def _build(self):
        super()._build()
        self.win = Gtk.Window(application=self.app, title="Appmenü", decorated=False, css_classes=["ds", "ds-bar-menu"])
        self.layered = pth_ds.layer_shell_supported(LS)
        if self.layered:
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_exclusive_zone(self.win, -1)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
            LS.set_namespace(self.win, "pi5-touch-home-bar-menu")
        self.win.set_child(self.backdrop)
        self.panel.set_halign(Gtk.Align.START)
        self.panel.set_valign(Gtk.Align.END)
        self.backdrop.connect("notify::visible", lambda box, _p: None if box.get_visible() else self.win.set_visible(False))

    def show_above(self, rect, title, subtitle, actions):
        """`rect`: az ikon helye a képernyőn; a menü fölötte középen, a képernyő szélén belül."""
        dp = pth_ds.dp
        self.set_animations(bool((self.app.settings_dict().get("display") or {}).get("animations", True)))
        if self.layered:
            LS.set_margin(self.win, LS.Edge.BOTTOM, dp(pth_design.SIZE["wb_height"]))
        self.show_actions(title, subtitle, actions)
        width = self.app._current_monitor_size()[0]
        need = self.panel.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        room, gap = width - need, dp(MENU_GAP)
        self.panel.set_margin_start(round(max(0, min(rect[0] + rect[2] / 2 - need / 2 - gap, room - 2 * gap))))
        self.win.set_visible(True)


# ------------------------------------------------------------------ az appsor
class Dock:
    """`app`: a launcher, `m`: a modulja (a csempék és a beállítások)."""

    def __init__(self, app, m):
        self.app, self.m = app, m
        self.tiles, self.oven, self.menu = {}, None, None
        self._sig, self._last, self._waiting = None, ("", -10.0), None
        self._soon = 0
        app.bar.on_hold, app.bar.on_swap = self.hold, self.moved
        self.on = resolve_place(self.wanted(), app.bar.linked, pth_link.mode(), True)

    def wanted(self):
        return bool((self.app.settings_dict().get("display") or {}).get("bar_apps"))

    # ---- hol van
    def moved(self, asked=False):
        """A sáv vagy (`asked`) a beállítás változott: ha kell, az appsor azonnal átköltözik."""
        on = resolve_place(self.wanted(), self.app.bar.linked, pth_link.mode(), self.on or asked)
        if on == self.on:
            if (self.on and self.app.bar.linked and (self._sig is not None or self.tiles)
                    and not os.path.exists(pth_link.icons_path())):
                self._sig = None
                bar_state = getattr(self.app.bar, "state", None)
                if isinstance(bar_state, dict):
                    bar_state.pop("dock", None)
                self.sync()
            return
        self.on = on
        pth_event_log.log_event("ui", "dock_place", "bar_dock", on_bar=on)
        self.hide_menu()
        self.app.dock_moved()

    def where(self, to=False):
        """A hely neve a feliratokban: hol van, vagy (`to`) hova kerül."""
        if self.on:
            return "az alsó sávra" if to else "az alsó sávon"
        return "a kezdőlapra" if to else "a kezdőlapon"

    # ---- mit mutasson a sáv
    def sync(self):
        """Az appok és az ikonjaik a sávnak; ha semmi nem változott, nem megy át semmi."""
        if self._soon:
            GLib.source_remove(self._soon)
            self._soon = 0
        if not self.on:
            self.tiles, self._sig = {}, None
            self.app.bar.tell(dock={"keys": []}, run=[], busy="")
            return
        tiles = pth_tiles.active_tiles(self.m.SETTINGS)
        if not tiles:
            self.tiles, self._sig = {}, None
            self.app.bar.tell(dock={"keys": []}, run=[], busy="")
            return
        win = self.app.win
        if self.oven is None:
            self.oven = Oven()
            self.app.root_overlay.add_overlay(self.oven)
        if win is None or not self.oven.get_mapped() or win.get_renderer() is None:
            self.later()                    # induláskor: az ablak még nincs kint
            return
        old, self.tiles = self.tiles, {}
        raw = [i for i, t in enumerate(self.m.SETTINGS.get("tiles", [])) if t.get("enabled", True)]
        for i, (key, cfg) in enumerate(zip(keys_of(tiles), tiles, strict=True)):
            tile = self.tiles[key] = old.get(key) or Tile(self, key)
            tile.index, tile.cfg, tile.raw = i, cfg, raw[i]
        px, theme = pth_ds.dp(pth_layout.APP), self.app.current_ds_theme()
        data = self.oven.bake([self._cell(t.cfg, px, theme) for t in self.tiles.values()], px, theme, win.get_renderer())
        if data is None:
            self.later()
            return
        sig = hashlib.sha256(data).hexdigest()[:16]
        path = pth_link.icons_path()
        if sig != self._sig or not os.path.exists(path):
            try:
                with open(path + ".new", "wb") as f:
                    f.write(sig.encode("ascii") + data)
                os.replace(path + ".new", path)
            except OSError as e:
                pth_event_log.log_event("ui", "dock_err", "bar_dock", ok=False, err=str(e.strerror))
                return
            self._sig = sig
        self.app.bar.tell(dock={"keys": list(self.tiles), "px": px, "sig": sig}, run=self._states(), busy=self._busy())

    def later(self, ms=120):
        if not self._soon:
            self._soon = GLib.timeout_add(ms, lambda: (setattr(self, "_soon", 0), self.sync(), False)[2])

    def _cell(self, cfg, px, theme):
        dim = cfg.get("type") == "android" and pth_android.tile_availability(str(cfg.get("package") or ""))[0] != "ready"
        cell = Gtk.Box(css_classes=["ds-dock-btn", f"is-icon-{pth_layout.APP}"] + ["is-dimmed"] * dim, width_request=px)
        mgr, icons = self.app.tiles_mgr, self.app.dock_fallback_icons
        n = len(icons)
        badge = mgr.build_tile_badge(cfg, pth_layout.APP, theme_name=theme, fetched=lambda: self.later(50))
        del icons[n:]                       # témaváltáskor úgyis új kép készül
        mgr._light_top(badge)
        cell.append(badge)
        return cell

    # ---- fut, elöl van, indul
    def front_windows(self, wins):
        """Az elöl lévő ablak, osztott nézetben a pár mindkét tagja: együtt kerülnek le és jönnek elő."""
        front = pth_toplevels.front_window(wins)[0]
        if front is None:
            return []
        pair = self.app.nav._active_pair_for_fg(None, wins=wins)[0] if sum(not w.get("minimized") for w in wins) > 1 else None
        if pair is None:
            return [front]
        return [w for w in wins if pth_pairs.pair_matches_window(pair, w) is not None] or [front]

    def _states(self):
        wins = getattr(self.app, "_toplevel_monitor_wins", None) or []
        pkg = str((pth_android.get_runtime_state() or {}).get("package") or "") if any(
            pth_toplevels.is_android_app_id(w.get("app_id")) for w in wins) else ""
        return states([t.cfg for t in self.tiles.values()], self.m.SETTINGS, wins, self.front_windows(wins), pkg)

    def tell_running(self):
        if self.on and self._sig is not None:
            self.app.bar.tell(run=self._states())

    def _busy(self):
        return next((t.key for t in self.tiles.values() if t.has_css_class("launching")), "")

    def tell_busy(self):
        if self.on:
            self.app.bar.tell(busy=self._busy())

    # ---- hol van egy app ikonja
    def rect(self, index):
        """Az `index`-edik csempe ikonja a képernyőn; ha nem fért ki, vagy nincs kitűzve, az Összes app gombé."""
        lay, size = self.app.bar.layout(), pth_ds.dp(pth_layout.APP)
        got = pth_layout.app_rect(lay, -1 if index is None else index, size)
        if got is None:
            box = pth_layout.logo_box(lay)
            got = pth_layout.icon_place(box[0] + box[2] / 2, box, size)
        up = self.app._current_monitor_size()[1] - pth_ds.dp(pth_design.SIZE["wb_height"])
        return float(got[0]), float(up + got[1]), float(size), float(size)

    def shown(self, index):
        return index is not None and index < self.app.bar.layout().icons

    # ---- koppintás
    def tap(self, key):
        """Az érintést az érintésolvasó is látja, és közben képet készít a képernyőről (live_home.py): ha épp azon dolgozik,
        a koppintás megvárja, és így azonnal, a kész képpel indul."""
        now = time.monotonic()
        if key == self._last[0] and now - self._last[1] < AGAIN_S or key not in self.tiles or not self.on:
            return
        self._last = (key, now)
        live = getattr(self.app, "live_home", None)
        if live is not None and live.state == "armed" and not live.scenes.busy():
            self._waiting = key
            GLib.timeout_add(ARMED_MS, lambda: (self.lifted(), False)[1])
        else:
            self._act(self.tiles[key])

    def lifted(self):
        """Az ujj felemelkedett (az érintésolvasótól): a várakozó koppintás most mehet."""
        key, self._waiting = self._waiting, None
        if key in self.tiles:
            self._act(self.tiles[key])

    def _panels(self):
        app = self.app
        return [p for p in (getattr(app, n, None) for n in ("apps_panel", "quick_settings", "home_panel")) if p is not None]

    def _act(self, tile):
        app = self.app
        self.hide_menu()
        if app.panels_blocked() or tile.has_css_class("launching"):
            return
        switcher = getattr(app, "app_switcher", None)
        switching = switcher is not None and switcher.is_visible()
        wins = app.nav._current_windows()
        state = self._state_of(tile, wins)
        what = decide(state, switching)
        pth_event_log.log_event("ui", "tap", "bar_dock", btn="dock_tile", screen="bar", tile=tile.cfg.get("name"), act=what)
        open_now = [p for p in self._panels() if p.is_visible()]
        for p in open_now:
            p.close()
        app._close_small_popups(keep_live=True)
        if what == "back":
            switcher.close()
        elif what == "down":
            self._after_panels(open_now, lambda: app.nav.minimize_active(source="bar"))
        else:
            front = pth_toplevels.front_window(wins)[0] is not None
            live = getattr(app, "live_home", None)
            if front and live is not None:
                live.remember_front()
            app.tiles_mgr.launch_tile(tile, tile.index, tile.raw, tile.cfg, source="bar",
                                      origin=(self.rect(tile.index), None) if front else None)
            if switching:                   # előbb az app, utána az Appváltó: a Kezdőlap ne villanjon be
                switcher.close(notify_nav=False, immediate=True)

    def _state_of(self, tile, wins):
        pkg = str((pth_android.get_runtime_state() or {}).get("package") or "")
        tiles = list(self.tiles.values())           # a többivel együtt: egy hasonló nevű app ablaka ne számítson az övének
        return states([t.cfg for t in tiles], self.m.SETTINGS, wins, self.front_windows(wins), pkg)[tiles.index(tile)]

    @staticmethod
    def _after_panels(panels, fn):
        """A lerakáshoz kép készül a képernyőről: azon a csukódó panel már ne látsszon."""
        end = time.monotonic() + CLOSE_MAX_S

        def look():
            if any(p.win is not None and p.win.get_visible() for p in panels) and time.monotonic() < end:
                return True
            fn()
            return False
        if panels:
            GLib.timeout_add(CLOSE_MS, look)
        else:
            fn()

    # ---- hosszú nyomás
    def hold(self, key):
        tile = self.tiles.get(key)
        if tile is None or not self.on or self.app.panels_blocked():
            return
        for p in self._panels():
            if p.is_visible():
                p.close()
        self.app._close_small_popups(keep_live=True)
        if self.menu is None:
            self.menu = Menu(self.app, self.m.px)
        mgr = self.app.tiles_mgr
        self.menu.show_above(self.rect(tile.index), *mgr.tile_menu(tile.raw, tile.cfg.get("name") or "App"))

    def menu_open(self):
        return self.menu is not None and self.menu.visible

    def hide_menu(self):
        if self.menu_open():
            self.menu.hide()
            return True
        return False
