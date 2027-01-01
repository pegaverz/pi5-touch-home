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
import shlex
import threading
import time
import uuid

import android as pth_android
import bar_layout as pth_layout
import bar_link as pth_link
import event_log as pth_event_log
import running_apps as pth_running
import settings as pth_settings
import toplevels as pth_toplevels
import window_pairs as pth_pairs

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

    import design as pth_design  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import tiles as pth_tiles  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = Gio = GLib = Gtk = LS = pth_design = pth_ds = pth_tiles = None

AGAIN_S = 0.6           # ugyanarra az ikonra ennyin belül a második koppintás ugyanaz a mozdulat
ARMED_MS = 60           # ennyit vár a koppintás az érintésolvasó jelzésére, hogy a kész képpel indulhasson
CLOSE_MS, CLOSE_MAX_S = 30, 0.6     # a nyitott panel eltűnését ilyen sűrűn nézzük, és legfeljebb eddig várjuk meg
MENU_GAP = 12           # dp: a menü és a sáv, illetve a képernyő széle közt
CANON_ALIASES = {
    "kgx": "org.gnome.console",
    "nautilus": "org.gnome.nautilus",
    "gnome-calculator": "org.gnome.calculator",
    "gnome-text-editor": "org.gnome.texteditor",
    "loupe": "org.gnome.loupe",
    "papers": "org.gnome.papers",
    "evince": "org.gnome.papers",
    "chromium-browser": "chromium",
    "google-chrome": "chromium",
}
DESKTOP_ALIASES = {
    "kgx": "org.gnome.Console.desktop",
    "nautilus": "org.gnome.Nautilus.desktop",
    "gnome-calculator": "org.gnome.Calculator.desktop",
    "gnome-text-editor": "org.gnome.TextEditor.desktop",
    "loupe": "org.gnome.Loupe.desktop",
    "papers": "org.gnome.Papers.desktop",
    "evince": "org.gnome.Papers.desktop",
}
SYSTEM_APP_IDS = frozenset({"squeekboard", "waybar", "swaybg", "wvkbd", "wvkbd-mobintl"})
_FALLBACK_HIDDEN_ANDROID = frozenset({"com.android.systemui", "com.android.launcher3", "com.android.settings"})


# ------------------------------------------------------------------ döntések
def resolve_place(wanted, linked, mode, was):
    """A sávon van-e az appsor. `linked`: él-e a kapcsolat a saját sávval, `mode`: mit futtat a felügyelő, `was`: a
    mostani hely. A saját sáv újraindulása alatt minden marad; a tartalék sávnál a Kezdőlapra kerül, és csak akkor megy
    vissza, amikor a saját sáv már jelentkezett."""
    if not wanted:
        return False
    return True if linked else False if mode == "waybar" else was


def states(tiles, cfg, wins, front, android_pkg="", open_pkgs=None):
    """Csempénként 0, 1 (fut) vagy 2 (elöl van). `front`: az elöl lévő ablakok (osztott nézetben kettő)."""
    def named(ws):
        return [(str(w.get("app_id") or ""), str(w.get("title") or "")) for w in ws]
    eff_android_pkg = android_pkg
    if open_pkgs is not None:
        open_set = {str(p or "").strip().lower() for p in open_pkgs if str(p or "").strip()}
        if str(android_pkg or "").strip().lower() not in open_set:
            eff_android_pkg = ""
    apps = pth_running.filter_android_toplevels(
        named(w for w in wins if not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))),
        open_pkgs,
    )
    top = pth_running.filter_android_toplevels(named(front), open_pkgs, include_background=False)
    best = pth_running.best_ranks(tiles, cfg, [*apps, *top], eff_android_pkg)
    return [2 if pth_running.is_tile_running(t, cfg, top, android_active_pkg=eff_android_pkg, demo_tokens=(), best=best) else
            int(pth_running.is_tile_running(t, cfg, apps, android_active_pkg=eff_android_pkg, best=best)) for t in tiles]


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


def canonical_app_id(app_id):
    """Egy app csoportosító neve (több ablak és rövid alias is egy ikon legyen)."""
    low = str(app_id or "").strip().lower().removesuffix(".desktop")
    return CANON_ALIASES.get(low, low)


def motion_id_for(cfg, key="", settings_cfg=None, item=None):
    """Stabil azonosító egy sávbeli app-ikonhoz: kitűzéskor és levételkor is ugyanaz marad, így az ikon
    átcsúszik az elválasztó másik oldalára, nem tűnik el és jelenik meg újra."""
    c = cfg or {}
    ttype = c.get("type")
    if ttype == "android":
        pkg = str(c.get("package") or (item or {}).get("package") or "").strip().lower()
        if pkg:
            return f"id:android:{pkg}"
    elif ttype == "browser":
        return "id:browser"
    elif ttype == "app":
        did = canonical_app_id(c.get("desktop_id") or (item or {}).get("app_id") or "")
        if did:
            return f"id:app:{did}"
    elif ttype == "webapp":
        url = str(pth_settings.resolve_tile_url(c, settings_cfg or {}) or "").strip().lower().rstrip("/")
        if url:
            return f"id:web:{url}"
        did = canonical_app_id(c.get("desktop_id") or (item or {}).get("app_id") or "")
        if did:
            return f"id:web:{did}"
    return str(key or "app")


def motion_ids(tiles_list, settings_cfg=None):
    """Egyedi stabil mozgásazonosítók a sáv ikonjainak sorrendjében."""
    out, seen = [], set()
    for t in tiles_list:
        cand = motion_id_for(getattr(t, "cfg", None), getattr(t, "key", ""), settings_cfg=settings_cfg,
                             item=getattr(t, "item", None))
        while cand in seen:
            cand += "+"
        seen.add(cand)
        out.append(cand)
    return out


def _is_bar_ignored(app_id, title=""):
    """Saját ablakok és rendszerfelületek nem jelenhetnek meg futó appként a sávon."""
    aid = str(app_id or "").strip().lower()
    if pth_toplevels.is_ignored_window(app_id, title) or not aid:
        return True
    return aid in SYSTEM_APP_IDS or aid.startswith(("io.pi5touchhome.", "pi5-touch-home"))


def _android_pkg_of(app_id, active_pkg=""):
    aid = str(app_id or "").strip()
    low = aid.lower()
    if low.startswith("waydroid."):
        return aid.split(".", 1)[1].strip()
    if low == "waydroid":
        return str(active_pkg or "").strip()
    return ""


def _hidden_android_pkgs():
    extra = getattr(pth_android, "HIDDEN_INTERNAL_PACKAGES", ()) if pth_android is not None else ()
    return set(_FALLBACK_HIDDEN_ANDROID) | set(extra)


def unpinned_running(tiles, cfg, wins, front, android_pkg="", open_pkgs=None):
    """Azok a futó appok, amelyek nincsenek kitűzve: egy többablakos app egy elem, Android csomagonként külön.
    Saját és rendszerablakok kiszűrve; osztott pár mindkét tagja külön elem és elöl lévő (`front=True`)."""
    cfg = cfg or {}
    front = list(front or ())
    front_ids = {id(w) for w in front}
    front_keys = {k for k in (pth_toplevels.window_key(w) for w in front) if k is not None}

    def is_front(w):
        wk = pth_toplevels.window_key(w)
        return id(w) in front_ids or (wk is not None and wk in front_keys)

    def pinned_matches(aid, apkg=""):
        return any(pth_running.tile_rank(t, cfg, aid, apkg) is not None for t in (tiles or ()))

    groups, order, android_wins = {}, [], []
    for w in wins or ():
        aid = str(w.get("app_id") or "").strip()
        title = str(w.get("title") or "").strip()
        if _is_bar_ignored(aid, title):
            continue
        if pth_toplevels.is_android_app_id(aid):
            android_wins.append(w)
            continue
        if pinned_matches(aid, android_pkg):
            continue
        canon = canonical_app_id(aid)
        key = f"run:win:{canon}"
        if key not in groups:
            kind = "browser" if canon == "chromium" else "webapp" if aid.lower().startswith("chrome-") else "app"
            groups[key] = {
                "key": key, "kind": kind, "app_id": aid, "package": "",
                "title": title or aid, "wins": [w], "front": is_front(w),
            }
            order.append(key)
        else:
            it = groups[key]
            it["wins"].append(w)
            if is_front(w):
                it["front"] = True
            if not it["title"] and title:
                it["title"] = title

    out = [groups[k] for k in order]
    if android_wins:
        hidden = _hidden_android_pkgs()
        raw_pkgs = []
        if open_pkgs is not None:
            for p in open_pkgs:
                ps = str(p or "").strip()
                if pth_settings.valid_package(ps):
                    raw_pkgs.append(ps)
        else:
            for w in android_wins:
                ps = _android_pkg_of(w.get("app_id"), android_pkg)
                if pth_settings.valid_package(ps):
                    raw_pkgs.append(ps)
        seen_pkgs = set()
        for pkg in raw_pkgs:
            pl = pkg.lower()
            if pl in seen_pkgs or pkg in hidden:
                continue
            seen_pkgs.add(pl)
            virt_aid = f"waydroid.{pkg}"
            if pinned_matches(virt_aid, pkg):
                continue
            matched = [w for w in android_wins if _android_pkg_of(w.get("app_id"), "").lower() == pl]
            in_front = any(is_front(w) for w in matched)
            if not in_front and str(android_pkg or "").strip().lower() == pl:
                in_front = any(is_front(w) and str(w.get("app_id") or "").strip().lower() == "waydroid" for w in android_wins)
            out.append({
                "key": f"run:android:{pl}", "kind": "android", "app_id": virt_aid, "package": pkg,
                "title": pkg, "wins": matched or android_wins[:1], "front": in_front,
            })
    return out


class RunningTracker:
    """A kitűzetlen futó appok sorrendje: az új a végére kerül, váltáskor nem ugrál, túltelítésnél a legutóbb
    használtak maradnak a sávon az eredeti sorrendjükben."""

    def __init__(self):
        self.order = []
        self.used = {}
        self._tick = 0

    def clear(self):
        self.order.clear()
        self.used.clear()
        self._tick = 0

    def update(self, items, cap):
        by_key = {it["key"]: it for it in items}
        self.order = [k for k in self.order if k in by_key]
        for k in list(self.used):
            if k not in by_key:
                del self.used[k]
        for it in items:
            k = it["key"]
            if k not in self.used:
                self._tick += 1
                self.order.append(k)
                self.used[k] = self._tick
        for it in items:
            if it.get("front"):
                self._tick += 1
                self.used[it["key"]] = self._tick
        if cap <= 0 or not self.order:
            return []
        if len(self.order) <= cap:
            chosen = self.order
        else:
            top = set(sorted(self.order, key=lambda k: self.used.get(k, 0), reverse=True)[:cap])
            chosen = [k for k in self.order if k in top]
        return [by_key[k] for k in chosen]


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

    def __init__(self, dock, key, extra=False):
        self.dock, self.key, self.extra, self._css = dock, key, extra, set()
        self.index = self.cfg = self.item = None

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
        self.tiles, self.extra, self.oven, self.menu = {}, {}, None, None
        self.tracker = RunningTracker()
        self._cap, self._desktop_cache = None, {}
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
            if (self.on and self.app.bar.linked and (self._sig is not None or self.tiles or self.extra)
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

    def _extra_cap(self, pinned_count):
        """Hány kitűzetlen futó app fér ki a mostani kijelző- és sávbeállítással."""
        mon_fn = getattr(self.app, "_current_monitor_size", None)
        w, h = mon_fn() if callable(mon_fn) else (1280, 720)
        if pth_design is not None and hasattr(pth_ds, "current_ui_scale"):
            factor = pth_design.dp_factor(pth_ds.current_ui_scale())
            bar_h = pth_ds.dp(pth_design.SIZE["wb_height"])
        else:
            factor, bar_h = h / 720.0, max(1, int(56 * h / 720.0 + 0.5))
        mode_fn = getattr(self.app, "current_bar_layout", None)
        mode = mode_fn() if callable(mode_fn) else "right"
        ha = pth_settings.has_ha_token()
        nav_mode = getattr(self.app, "nav_mode", None)
        nav = not bool(getattr(nav_mode, "on", False))
        return pth_layout.extra_capacity(w, bar_h, factor, mode=mode, ha=ha, nav=nav, pinned=pinned_count)

    def _read_android_runtime(self, wins):
        if pth_android is None or not any(pth_toplevels.is_android_app_id(w.get("app_id")) for w in wins):
            return "", []
        return pth_android.read_running_state()

    def _resolve_desktop(self, app_id):
        aid = str(app_id or "").strip()
        low = aid.lower()
        if low in self._desktop_cache:
            return self._desktop_cache[low]
        info = None
        if Gio is not None and aid:
            cands = [aid + ".desktop", aid]
            if low in DESKTOP_ALIASES:
                cands.insert(0, DESKTOP_ALIASES[low])
            for cand in cands:
                try:
                    info = Gio.DesktopAppInfo.new(cand)
                except Exception:
                    info = None
                if info is not None:
                    break
            if info is None:
                try:
                    for app_info in Gio.AppInfo.get_all():
                        if not isinstance(app_info, Gio.DesktopAppInfo):
                            continue
                        did = (app_info.get_id() or "").removesuffix(".desktop").lower()
                        wm = (app_info.get_startup_wm_class() or "").strip().lower()
                        if did == low or (wm and wm == low):
                            info = app_info
                            break
                except Exception:
                    info = None
        self._desktop_cache[low] = info
        return info

    @staticmethod
    def _android_title(pkg):
        if pth_android is None:
            return pkg
        dp = os.path.join(pth_android._user_home(), ".local/share/applications", f"waydroid.{pkg}.desktop")
        try:
            with open(dp, encoding="utf-8", errors="replace") as f:
                in_entry = False
                for ln in f:
                    s = ln.strip()
                    if s.startswith("["):
                        in_entry = (s == "[Desktop Entry]")
                        continue
                    if in_entry and s.startswith("Name="):
                        nm = s.split("=", 1)[1].strip()
                        if nm:
                            return pth_android.display_name_for(pkg, nm)
                        break
        except OSError:
            pass
        return pth_android.display_name_for(pkg, pkg)

    @staticmethod
    def _webapp_url_from_info(info, app_id):
        cmd = info.get_commandline() if info is not None and hasattr(info, "get_commandline") else ""
        if cmd:
            try:
                parts = shlex.split(cmd)
            except ValueError:
                parts = cmd.split()
            for part in parts:
                if part.startswith("--app="):
                    return part[6:].strip()
        low = str(app_id or "").strip().lower()
        if low.startswith("chrome-"):
            host = low[len("chrome-"):].split("_", 1)[0].strip()
            if "." in host and " " not in host:
                return f"https://{host}"
        return ""

    def _extra_cfg(self, item):
        kind, aid = item["kind"], item["app_id"]
        if kind == "android":
            pkg = item["package"]
            return {"type": "android", "package": pkg, "name": self._android_title(pkg)}
        if kind == "browser":
            return {"type": "browser", "name": "Böngésző"}
        info = self._resolve_desktop(aid)
        did = info.get_id() if info is not None else ""
        name = (info.get_display_name() if info is not None else "") or item.get("title") or aid
        if kind == "webapp":
            url = self._webapp_url_from_info(info, aid)
            cfg = {"type": "webapp", "name": name}
            if url:
                cfg["url"] = url
            if did:
                cfg["desktop_id"] = did
            return cfg
        cfg = {"type": "app", "name": name}
        if did:
            cfg["desktop_id"] = did
        return cfg

    def _visible_extra(self, pinned_tiles, wins, front, android_pkg, open_pkgs, cap):
        items = unpinned_running(pinned_tiles, self.m.SETTINGS, wins, front,
                                 android_pkg=android_pkg, open_pkgs=open_pkgs)
        return self.tracker.update(items, cap)

    # ---- mit mutasson a sáv
    def sync(self):
        """Az appok és az ikonjaik a sávnak; ha semmi nem változott, nem megy át semmi."""
        if self._soon:
            GLib.source_remove(self._soon)
            self._soon = 0
        if not self.on:
            self.tiles, self.extra, self._sig, self._cap = {}, {}, None, None
            self.tracker.clear()
            self.app.bar.tell(dock={"keys": []}, run=[], busy="")
            return
        tiles = pth_tiles.active_tiles(self.m.SETTINGS)
        wins = getattr(self.app, "_toplevel_monitor_wins", None) or []
        front = self.front_windows(wins)
        pkg, open_pkgs = self._read_android_runtime(wins)
        cap = self._extra_cap(len(tiles))
        self._cap = cap
        extra_items = self._visible_extra(tiles, wins, front, pkg, open_pkgs, cap)
        if not tiles and not extra_items:
            self.tiles, self.extra, self._sig = {}, {}, None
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
        old_extra, self.extra = self.extra, {}
        base = len(self.tiles)
        for j, item in enumerate(extra_items):
            key = item["key"]
            tile = self.extra[key] = old_extra.get(key) or Tile(self, key, extra=True)
            tile.index, tile.item = base + j, item
            tile.cfg = self._extra_cfg(item)
        all_tiles = [*self.tiles.values(), *self.extra.values()]
        px, theme = pth_ds.dp(pth_layout.APP), self.app.current_ds_theme()
        data = self.oven.bake([self._cell(t.cfg, px, theme) for t in all_tiles], px, theme, win.get_renderer())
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
        dock_msg = {
            "keys": [t.key for t in all_tiles],
            "mids": motion_ids(all_tiles, self.m.SETTINGS),
            "px": px,
            "sig": sig,
        }
        if self.extra or not self.tiles:
            dock_msg["pinned"] = len(self.tiles)
        self.app.bar.tell(dock=dock_msg, run=self._states(wins, front, pkg, open_pkgs), busy=self._busy())

    def on_layout_changed(self):
        """Elrendezés-, méret- vagy Gombok/Gesztusok váltáskor újraszámolja a kitűzetlen helyeket."""
        if not self.on or self._cap is None:
            return
        self.tell_running()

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

    def _states(self, wins=None, front=None, pkg=None, open_pkgs=None):
        if wins is None:
            wins = getattr(self.app, "_toplevel_monitor_wins", None) or []
        if front is None:
            front = self.front_windows(wins)
        if pkg is None or open_pkgs is None:
            pkg, open_pkgs = self._read_android_runtime(wins)
        pinned_st = states([t.cfg for t in self.tiles.values()], self.m.SETTINGS, wins, front, pkg, open_pkgs=open_pkgs)
        extra_st = [2 if (t.item or {}).get("front") else 1 for t in self.extra.values()]
        return pinned_st + extra_st

    def tell_running(self):
        if not self.on:
            return
        wins = getattr(self.app, "_toplevel_monitor_wins", None) or []
        front = self.front_windows(wins)
        pkg, open_pkgs = self._read_android_runtime(wins)
        pinned_cfgs = [t.cfg for t in self.tiles.values()] if self.tiles else (
            pth_tiles.active_tiles(self.m.SETTINGS) if pth_tiles is not None else [])
        cap = self._extra_cap(len(pinned_cfgs))
        extra_items = self._visible_extra(pinned_cfgs, wins, front, pkg, open_pkgs, cap)
        if [it["key"] for it in extra_items] != list(self.extra):
            self.sync()
            return
        self._cap = cap
        for it in extra_items:
            self.extra[it["key"]].item = it
        if self._sig is not None:
            self.app.bar.tell(run=self._states(wins, front, pkg, open_pkgs))

    def _busy(self):
        return next((t.key for t in (*self.tiles.values(), *self.extra.values()) if t.has_css_class("launching")), "")

    def tell_busy(self):
        if self.on:
            self.app.bar.tell(busy=self._busy())

    # ---- hol van egy app ikonja
    def index_for(self, app_id="", pkg="", pinned_idx=None):
        """Az app ikonjának sorszáma a sávon (kitűzött vagy kitűzetlen futó), vagy None."""
        if pinned_idx is not None:
            return pinned_idx
        pl = str(pkg or "").strip().lower()
        aid_l = str(app_id or "").strip().lower()
        canon = canonical_app_id(aid_l) if aid_l else ""
        for tile in self.extra.values():
            it = tile.item or {}
            if it.get("kind") == "android":
                ip = str(it.get("package") or "").strip().lower()
                if ip and (pl == ip or aid_l == f"waydroid.{ip}"):
                    return tile.index
            elif canon:
                if canonical_app_id(it.get("app_id")) == canon:
                    return tile.index
                if any(canonical_app_id(w.get("app_id")) == canon for w in it.get("wins") or ()):
                    return tile.index
        return None

    def rect(self, index):
        """Az `index`-edik app ikonja a képernyőn; ha nem fért ki, vagy nincs a sávon, az Összes app gombé."""
        lay, size = self.app.bar.layout(), pth_ds.dp(pth_layout.APP)
        got = pth_layout.app_rect(lay, -1 if index is None else index, size)
        if got is None:
            box = pth_layout.logo_box(lay)
            got = pth_layout.icon_place(box[0] + box[2] / 2, box, size)
        up = self.app._current_monitor_size()[1] - pth_ds.dp(pth_design.SIZE["wb_height"])
        return float(got[0]), float(up + got[1]), float(size), float(size)

    def rect_for(self, app_id="", pkg="", pinned_idx=None):
        return self.rect(self.index_for(app_id, pkg, pinned_idx))

    def shown(self, index):
        return index is not None and index < self.app.bar.layout().icons

    def shown_for(self, app_id="", pkg="", pinned_idx=None):
        return self.shown(self.index_for(app_id, pkg, pinned_idx))

    # ---- koppintás
    def _tile_by_key(self, key):
        return self.tiles.get(key) or self.extra.get(key)

    def tap(self, key):
        """Az érintést az érintésolvasó is látja, és közben képet készít a képernyőről (live_home.py): ha épp azon dolgozik,
        a koppintás megvárja, és így azonnal, a kész képpel indul."""
        now = time.monotonic()
        tile = self._tile_by_key(key)
        if key == self._last[0] and now - self._last[1] < AGAIN_S or tile is None or not self.on:
            return
        self._last = (key, now)
        live = getattr(self.app, "live_home", None)
        if live is not None and live.state == "armed" and not live.scenes.busy():
            self._waiting = key
            GLib.timeout_add(ARMED_MS, lambda: (self.lifted(), False)[1])
        else:
            self._act_extra(tile) if tile.extra else self._act(tile)

    def lifted(self):
        """Az ujj felemelkedett (az érintésolvasótól): a várakozó koppintás most mehet."""
        key, self._waiting = self._waiting, None
        tile = self._tile_by_key(key)
        if tile is not None:
            self._act_extra(tile) if tile.extra else self._act(tile)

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
        pkg, open_pkgs = self._read_android_runtime(wins)
        tiles = list(self.tiles.values())           # a többivel együtt: egy hasonló nevű app ablaka ne számítson az övének
        return states([t.cfg for t in tiles], self.m.SETTINGS, wins, self.front_windows(wins), pkg, open_pkgs=open_pkgs)[tiles.index(tile)]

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

    def _act_extra(self, tile):
        app = self.app
        self.hide_menu()
        if app.panels_blocked() or tile.has_css_class("launching"):
            return
        switcher = getattr(app, "app_switcher", None)
        switching = switcher is not None and switcher.is_visible()
        wins = app.nav._current_windows()
        front_ws = self.front_windows(wins)
        pkg, open_pkgs = self._read_android_runtime(wins)
        live_items = unpinned_running([t.cfg for t in self.tiles.values()], self.m.SETTINGS, wins, front_ws,
                                      android_pkg=pkg, open_pkgs=open_pkgs)
        cur = next((it for it in live_items if it["key"] == tile.key), None)
        if cur is None:
            self.tell_running()
            return
        tile.item = cur
        state = 2 if cur.get("front") else 1
        what = decide(state, switching)
        pth_event_log.log_event("ui", "tap", "bar_dock", btn="dock_running", screen="bar",
                                app=tile.cfg.get("name"), act=what)
        open_now = [p for p in self._panels() if p.is_visible()]
        for p in open_now:
            p.close()
        app._close_small_popups(keep_live=True)
        if what == "back":
            switcher.close()
        elif what == "down":
            self._after_panels(open_now, lambda: app.nav.minimize_active(source="bar"))
        else:
            has_front = pth_toplevels.front_window(wins)[0] is not None
            live = getattr(app, "live_home", None)
            if has_front and live is not None:
                live.remember_front()
            origin = (self.rect(tile.index), None) if has_front else None
            if cur["kind"] == "android":
                app.launch_android_app(cur["package"], title=tile.cfg.get("name") or cur["package"],
                                       source="bar", btn=tile, origin=origin)
            else:
                target = next((w for w in cur["wins"] if not w.get("minimized")), cur["wins"][0])
                pair, _side = pth_pairs.find_pair_for_window(pth_pairs.load_pairs(), target)
                if pair is not None:
                    threading.Thread(
                        target=lambda pid=pair["id"]: pth_pairs.restore_pair(pid, wait_ready=False),
                        name="bar-restore-pair", daemon=True,
                    ).start()
                else:
                    opened = False
                    if live is not None and hasattr(live, "open"):
                        opened = bool(live.open(target, "", on_shown=lambda w=target: pth_toplevels.activate_window(w),
                                                origin=origin))
                    if not opened:
                        pth_toplevels.activate_window(target)
                if hasattr(app, "nav") and app.nav is not None:
                    app.nav.commit_home_underneath(reason="bar_running_focus")
            if switching:
                switcher.close(notify_nav=False, immediate=True)

    # ---- hosszú nyomás
    def hold(self, key):
        tile = self._tile_by_key(key)
        if tile is None or not self.on or self.app.panels_blocked():
            return
        for p in self._panels():
            if p.is_visible():
                p.close()
        self.app._close_small_popups(keep_live=True)
        if self.menu is None:
            self.menu = Menu(self.app, self.m.px)
        if tile.extra:
            self.menu.show_above(self.rect(tile.index), *self._extra_menu(tile))
        else:
            mgr = self.app.tiles_mgr
            self.menu.show_above(self.rect(tile.index), *mgr.tile_menu(tile.raw, tile.cfg.get("name") or "App"))

    def _pin_tile_dict(self, tile):
        cfg = tile.cfg or {}
        ttype = cfg.get("type")
        name = str(cfg.get("name") or (tile.item or {}).get("title") or "Alkalmazás").strip()
        if ttype == "android" and cfg.get("package"):
            return {"id": f"android_{uuid.uuid4().hex[:8]}", "name": name, "subtitle": "Android",
                    "type": "android", "package": cfg["package"], "enabled": True}
        if ttype == "browser":
            return {"id": f"browser_{uuid.uuid4().hex[:8]}", "name": name, "subtitle": "Chromium",
                    "type": "browser", "enabled": True}
        if ttype == "webapp" and (cfg.get("url") or cfg.get("desktop_id")):
            out = {"id": f"web_{uuid.uuid4().hex[:8]}", "name": name, "subtitle": "Webalkalmazás",
                   "type": "webapp", "enabled": True}
            if cfg.get("url"):
                out["url"] = cfg["url"]
            if cfg.get("desktop_id"):
                out["desktop_id"] = cfg["desktop_id"]
            return out
        if ttype == "app" and cfg.get("desktop_id"):
            return {"id": f"app_{uuid.uuid4().hex[:8]}", "name": name, "subtitle": "Program",
                    "type": "app", "desktop_id": cfg["desktop_id"], "enabled": True}
        return None

    def _extra_menu(self, tile):
        name = str((tile.cfg or {}).get("name") or (tile.item or {}).get("title") or "Alkalmazás")
        cur_active = pth_tiles.active_tiles(self.m.SETTINGS) if pth_tiles is not None else []
        full = len(cur_active) >= pth_settings.MAX_TILES
        pin_dict = self._pin_tile_dict(tile)
        can_pin = (not full) and (pin_dict is not None)
        if full:
            sub = f"Elérted a maximumot ({pth_settings.MAX_TILES} csempe)."
        elif pin_dict is None:
            sub = "Ez az alkalmazás nem tűzhető ki."
        else:
            sub = ""
        return name, sub, [
            ("Kitűzés", "on", can_pin, lambda t=tile, d=pin_dict: self._pin_extra(t, d)),
            ("Bezárás", "danger", True, lambda t=tile: self._close_extra(t)),
        ]

    def _pin_extra(self, tile, pin_dict):
        if not pin_dict:
            return
        cur_active = pth_tiles.active_tiles(self.m.SETTINGS) if pth_tiles is not None else []
        if len(cur_active) >= pth_settings.MAX_TILES:
            return
        item = tile.item or {}
        aid = item.get("app_id") or ""
        pkg = item.get("package") or ""
        if any(pth_running.tile_rank(t, self.m.SETTINGS, aid, pkg) is not None for t in cur_active):
            return
        self.m.SETTINGS.setdefault("tiles", []).append(pin_dict)
        self.app.tiles_mgr._save_and_sync(f"Hozzáadva az alsó sávhoz: {pin_dict.get('name', '')}", toast=True)
        sf = getattr(self.app, "settings_frame", None)
        home = sf.impl("kezdolap") if sf is not None else None
        if home is not None:
            home.refresh_list(force=True)

    def _close_extra(self, tile):
        item = tile.item or {}
        pth_event_log.log_event("ui", "tap", "bar_dock", btn="close_running", screen="bar", key=tile.key)
        wins = self.app.nav._current_windows() if getattr(self.app, "nav", None) is not None else []
        front_ws = self.front_windows(wins)
        if item.get("kind") == "android":
            pkg = str(item.get("package") or "").strip()
            if not pkg:
                return
            hdr = getattr(self.app, "android_header", None)
            if hdr is not None and hasattr(hdr, "mark_closed"):
                hdr.mark_closed(pkg)
            cur_pkg, open_pkgs = self._read_android_runtime(wins)
            live_items = unpinned_running([t.cfg for t in self.tiles.values()], self.m.SETTINGS, wins, front_ws,
                                          android_pkg=cur_pkg, open_pkgs=open_pkgs)
            cur = next((it for it in live_items if it["key"] == tile.key), None)
            if cur is not None and cur.get("front") and getattr(self.app, "nav", None) is not None:
                self.app.nav.close_active(source="bar")
            else:
                ticket = pth_android.begin_close_app(pkg, keep_hidden=True)
                if ticket is not None:
                    threading.Thread(
                        target=pth_android.finish_close_app,
                        args=(ticket,),
                        kwargs={"keep_hidden": True, "wait": False},
                        name="bar-close-android",
                        daemon=True,
                    ).start()
            return
        canon = canonical_app_id(item.get("app_id"))
        targets = [w for w in wins if not _is_bar_ignored(w.get("app_id"), w.get("title"))
                   and canonical_app_id(w.get("app_id")) == canon] or list(item.get("wins") or ())
        if not targets:
            self.tell_running()
            return
        front_ids = {id(w) for w in front_ws}
        front_keys = {k for k in (pth_toplevels.window_key(w) for w in front_ws) if k is not None}
        in_front = [w for w in targets if id(w) in front_ids or (pth_toplevels.window_key(w) in front_keys)]
        others = [w for w in targets if w not in in_front]
        if in_front and not others and getattr(self.app, "nav", None) is not None:
            self.app.nav.close_active(source="bar")
            return
        if in_front and getattr(self.app, "nav", None) is not None:
            self.app.nav.close_active(source="bar")
        to_close = others if in_front else targets

        def work_close(ws=to_close):
            for w in ws:
                pth_toplevels.close_window(w)
        threading.Thread(target=work_close, name="bar-close-win", daemon=True).start()

    def menu_open(self):
        return self.menu is not None and self.menu.visible

    def hide_menu(self):
        if self.menu_open():
            self.menu.hide()
            return True
        return False
