#!/usr/bin/env python3
"""Pi5 Touch Home – ideiglenes Appváltó (futó ablakok listája).

Tiszta, moduláris komponens: a későbbi Opus körben a kártyás áttekintőre
cserélhető a toplevels.py és a waybar érintése nélkül.

GTK nélküli rész (clean_app_label, build_window_entries, find_matching_tile)
közvetlenül importálható és unittesztelhető.
"""
import copy
import os
import threading
import time

import android as pth_android
import event_log as pth_event_log
import running_apps as pth_running
import settings as pth_settings
import toplevels as pth_toplevels

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402
    import app_icons as pth_app_icons  # noqa: E402
    import design as pth_design  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import waybar_nav as pth_waybar_nav  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    Gio = None
    GLib = None
    Gtk = None
    pth_app_icons = None
    pth_design = None
    pth_ds = None
    pth_waybar_nav = None

APP_LABELS = {
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "google-chrome": "Böngésző",
    "org.gnome.nautilus": "Fájlok",
    "nautilus": "Fájlok",
    "org.gnome.console": "Konzol",
    "kgx": "Konzol",
    "org.gnome.calculator": "Számológép",
    "gnome-calculator": "Számológép",
    "org.gnome.texteditor": "Szövegszerkesztő",
    "gnome-text-editor": "Szövegszerkesztő",
    "org.gnome.loupe": "Képek",
    "loupe": "Képek",
    "org.gnome.papers": "Dokumentumok",
    "papers": "Dokumentumok",
    "mpv": "Videólejátszó",
    "waydroid": "Android",
}


def clean_app_label(app_id, title="", matched_tile=None, minimized=False, active=False):
    """Olvasható magyar másodlagos címke egy futó ablakhoz."""
    parts = []
    if matched_tile and matched_tile.get("name"):
        parts.append(str(matched_tile["name"]))
    else:
        aid = str(app_id or "").strip().lower()
        if aid in APP_LABELS:
            parts.append(APP_LABELS[aid])
        elif pth_toplevels.is_android_app_id(aid):
            parts.append("Android")
        elif aid.startswith("chrome-"):
            parts.append("Webalkalmazás")
        elif aid:
            parts.append(str(app_id).strip())
        elif title:
            parts.append("Alkalmazás")
    if active:
        parts.append("Előtérben")
    elif minimized:
        parts.append("Háttérben")
    return " · ".join(parts)


def resolve_android_package(app_id, active_pkg=None):
    """Kinyeri a Waydroid csomagnevet az ablak app_id-ből (vagy az aktív egyablakos csomagból)."""
    aid = str(app_id or "").strip()
    low = aid.lower()
    if low.startswith("waydroid."):
        return aid.split(".", 1)[1].strip()
    if low == "waydroid":
        return str(active_pkg or "").strip()
    return ""


def synthetic_tile_for_entry(entry):
    """Szintetikus Android csempe-metaadat az Appváltó ikonfeloldásához (nem kitűzött appokhoz is)."""
    if not entry:
        return None
    aid = str(entry.get("app_id") or "").strip()
    if not pth_toplevels.is_android_app_id(aid):
        return None
    pkg = str(entry.get("android_pkg") or "").strip() or resolve_android_package(aid)
    return {"type": "android", "package": pkg, "name": str(entry.get("title") or "")}


def find_matching_tile(win, cfg, android_active_pkg=None):
    """Megkeresi a futó ablakhoz tartozó kitűzött csempét (ikonhoz/névhez).
    Pontos egyezés (desktop_id / app_id) előnyt élvez a wildcard mintával szemben."""
    cfg = cfg or {}
    tiles = cfg.get("tiles") or []
    one = [(str(win.get("app_id") or ""), str(win.get("title") or ""))]
    for exact in (True, False):
        for t in tiles:
            if pth_running.is_tile_running(t, cfg, one, android_active_pkg=android_active_pkg, exact_only=exact):
                return t
    return None


PROC_ALIASES = {
    "org.gnome.texteditor": "gnome-text-editor",
    "org.gnome.calculator": "gnome-calculator",
    "org.gnome.console": "kgx",
    "org.gnome.nautilus": "nautilus",
    "org.gnome.loupe": "loupe",
    "org.gnome.papers": "papers",
    "chromium-browser": "chromium",
}
CARD_TINTS = 8


def _hu_num(v, digits=1):
    return f"{v:.{digits}f}".replace(".", ",")


def ram_summary(meminfo_text):
    """/proc/meminfo → {"label": "RAM: 2,9 / 8 GB", "frac": 0.36} (None, ha nem olvasható)."""
    vals = {}
    for line in str(meminfo_text or "").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            vals[key.strip()] = int(parts[0])
    tot, avail = vals.get("MemTotal"), vals.get("MemAvailable")
    if not tot or avail is None:
        return None
    used_g = (tot - avail) / 1048576.0
    tot_g = tot / 1048576.0
    tot_s = str(int(round(tot_g))) if abs(tot_g - round(tot_g)) < 0.35 else _hu_num(tot_g)
    return {"label": f"RAM: {_hu_num(used_g)} / {tot_s} GB", "frac": max(0.0, min(1.0, (tot - avail) / tot))}


def fmt_mem(mb):
    if mb is None:
        return ""
    return f"{_hu_num(mb / 1024.0)} GB" if mb >= 1024 else f"{int(round(mb))} MB"


def snapshot_procs(proc_root="/proc"):
    """Egyszeri bejárással beolvassa a folyamatfát: {pid: (ppid, rss_pages, comm, args)}."""
    procs = {}
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return None
    for d in entries:
        if not d.isdigit():
            continue
        try:
            with open(os.path.join(proc_root, d, "stat"), encoding="utf-8", errors="replace") as f:
                stat = f.read()
            with open(os.path.join(proc_root, d, "cmdline"), "rb") as f:
                args = [a.decode("utf-8", "replace").lower() for a in f.read().split(b"\0") if a]
            comm = stat[stat.index("(") + 1:stat.rindex(")")].lower()
            rest = stat[stat.rindex(")") + 2:].split()
            procs[int(d)] = (int(rest[1]), int(rest[21]), comm, args)
        except (OSError, ValueError, IndexError):
            continue
    return procs


def app_memory_mb(app_id, proc_root="/proc", procs=None):
    """Egy Linux app memóriája (RSS, MB) a folyamatfából: a nevére (comm / program / argumentum)
    illeszkedő folyamatok és leszármazottaik összege. Android (közös konténer) és webapp
    (közös Chromium) esetén None – ott appankénti szám nem adható olcsón."""
    aid = str(app_id or "").strip().lower()
    if not aid or pth_toplevels.is_android_app_id(aid) or aid.startswith("chrome-"):
        return None
    names = {aid, aid.split(".")[-1]}
    if aid in PROC_ALIASES:
        names.add(PROC_ALIASES[aid])
    if procs is None:
        procs = snapshot_procs(proc_root)
    if procs is None:
        return None
    roots = set()
    for pid, (_pp, _rss, comm, args) in procs.items():
        exe = os.path.basename(args[0]) if args else ""
        if comm in names or exe in names or any(a in names for a in args[1:4]):
            roots.add(pid)
    if not roots:
        return None
    tree, grew = set(roots), True
    while grew:
        grew = False
        for pid, (pp, _rss, _c, _a) in procs.items():
            if pid not in tree and pp in tree:
                tree.add(pid)
                grew = True
    try:
        page_kb = os.sysconf("SC_PAGE_SIZE") // 1024
    except (AttributeError, ValueError, OSError):
        page_kb = 4
    return sum(procs[p][1] for p in tree) * page_kb / 1024.0


def _android_pkg_title(pkg, tile=None):
    """Olvasható magyar appnév egy Android csomaghoz (csempe → .desktop → display_name_for)."""
    if tile and tile.get("name"):
        return str(tile["name"])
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


def collect_switcher_snapshot(cfg, list_windows_fn=None, proc_root="/proc",
                              meminfo_path="/proc/meminfo", runtime_state_fn=None):
    """Háttérszálon futtatható adatgyűjtés az Appváltóhoz: RAM + ablaklista + egyszeri /proc bejárás."""
    try:
        with open(meminfo_path, encoding="utf-8") as f:
            ram = ram_summary(f.read())
    except OSError:
        ram = None
    lw = list_windows_fn or pth_toplevels.list_windows
    wins = lw()
    active_pkg = ""
    open_pkgs = None
    if any(pth_toplevels.is_android_app_id(w.get("app_id")) for w in wins):
        rt_fn = runtime_state_fn or pth_android.get_runtime_state
        rt = rt_fn() or {}
        active_pkg = str(rt.get("package") or "").strip()
        if isinstance(rt.get("open_packages"), list) and len(rt.get("open_packages")) > 1:
            open_pkgs = [str(p).strip() for p in rt["open_packages"] if pth_android.valid_package(p)]
    entries = build_window_entries(wins, cfg, android_active_pkg=active_pkg, android_open_pkgs=open_pkgs)
    needs_proc = any(
        (e.get("app_id") or "").strip()
        and not pth_toplevels.is_android_app_id(e.get("app_id"))
        and not str(e.get("app_id") or "").strip().lower().startswith("chrome-")
        for e in entries
    )
    procs = snapshot_procs(proc_root) if needs_proc else None
    for e in entries:
        e["mem_mb"] = app_memory_mb(e["app_id"], proc_root=proc_root, procs=procs) if procs is not None else None
    return ram, entries


def card_tint(app_id):
    """Az app színkártyájának állandó árnyalata (0..7) az app_id-ből."""
    return sum(str(app_id or "").encode("utf-8")) % CARD_TINTS


def restart_plan(app_id):
    """Hogyan indítható újra: ("android", csomag) | ("desktop", app_id) | (None, None)."""
    aid = str(app_id or "").strip()
    if pth_toplevels.is_android_app_id(aid):
        pkg = aid.split(".", 1)[1] if aid.lower().startswith("waydroid.") else ""
        return ("android", pkg) if pkg else (None, None)
    if aid:
        return ("desktop", aid)
    return (None, None)


def build_window_entries(windows, cfg=None, android_active_pkg=None, android_open_pkgs=None):
    """Előállítja az Appváltó sorait (kiszűrve a Launchert, aktív ablakkal elöl)."""
    cfg = cfg or {}
    out = []
    sorted_wins = pth_toplevels.sort_windows(windows or ())
    android_win_count = sum(1 for w in sorted_wins if pth_toplevels.is_android_app_id(w.get("app_id")))
    for w in sorted_wins:
        aid = str(w.get("app_id") or "").strip()
        title = str(w.get("title") or "").strip()
        if pth_toplevels.is_ignored_window(aid, title):
            continue
        if (
            android_win_count == 1
            and pth_toplevels.is_android_app_id(aid)
            and android_open_pkgs
            and len(android_open_pkgs) >= 1
        ):
            cur_pkg = str(android_active_pkg or "").strip() or resolve_android_package(aid, android_active_pkg)
            ordered = []
            if cur_pkg and cur_pkg in android_open_pkgs:
                ordered.append(cur_pkg)
            for p in android_open_pkgs:
                if p not in ordered:
                    ordered.append(p)
            wd_min = bool(w.get("minimized"))
            wd_act = bool(w.get("active")) and not wd_min
            for p in ordered:
                is_cur = (p == cur_pkg)
                virt_aid = f"waydroid.{p}"
                virt_win = dict(
                    w,
                    app_id=virt_aid,
                    active=wd_act if is_cur else False,
                    minimized=True if wd_min else (False if is_cur else True),
                )
                tile = find_matching_tile(virt_win, cfg, android_active_pkg=p)
                dtitle = _android_pkg_title(p, tile=tile)
                sub = clean_app_label(
                    virt_aid,
                    title=dtitle,
                    matched_tile=tile,
                    minimized=virt_win["minimized"],
                    active=virt_win["active"],
                )
                out.append({
                    "id": w.get("id"),
                    "app_id": virt_aid,
                    "real_app_id": aid,
                    "android_pkg": p,
                    "title": dtitle,
                    "subtitle": sub,
                    "active": virt_win["active"],
                    "minimized": virt_win["minimized"],
                    "tile": tile,
                })
            continue
        tile = find_matching_tile(w, cfg, android_active_pkg=android_active_pkg)
        display_title = title or (tile.get("name") if tile else "") or APP_LABELS.get(aid.lower()) or aid or "Ablak"
        sub = clean_app_label(
            aid,
            title=display_title,
            matched_tile=tile,
            minimized=bool(w.get("minimized")),
            active=bool(w.get("active")),
        )
        out.append({
            "id": w.get("id"),
            "app_id": aid,
            "android_pkg": resolve_android_package(aid, android_active_pkg),
            "title": display_title,
            "subtitle": sub,
            "active": bool(w.get("active")),
            "minimized": bool(w.get("minimized")),
            "tile": tile,
        })
    return out


class AppSwitcher:
    """Egyszerű, dizájnrendszeres ideiglenes Appváltó ablak."""

    def __init__(self, launcher):
        self.app = launcher
        self.visible = False
        self.win = None
        self._load_gen = 0
        self._anim_gen = 0
        self._close_tid = 0
        self._build()

    def _build(self):
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        self.win = Gtk.Window(
            application=self.app,
            title="Appváltó",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-switcher-win"],
        )
        self.win.set_hide_on_close(True)
        self.win.connect("close-request", self._on_close_req)
        self._activated_once = False
        self.win.connect("notify::is-active", self._on_active_changed)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.win.add_controller(keys)

        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            css_classes=["ds", f"ds-{theme}", "ds-modal-backdrop"],
        )
        click = Gtk.GestureClick()
        click.connect("released", self._on_scrim_click)
        self.backdrop.add_controller(click)

        # Alulról nyíló, teljes szélességű kártyás panel
        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(14),
            css_classes=["ds-switcher-panel", "is-cards"],
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.END,
            vexpand=True,
        )
        head = Gtk.Box(spacing=dp(16), valign=Gtk.Align.CENTER)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2))
        self.title_lbl = pth_ds.label("Futó alkalmazások", ("ds-modal-title",), xalign=0.0, ellipsize=False)
        self.count_lbl = pth_ds.label("", ("ds-switcher-sub",), xalign=0.0, ellipsize=False)
        title_box.append(self.title_lbl)
        title_box.append(self.count_lbl)
        head.append(title_box)

        # RAM-sáv: „RAM: 2,9 / 8 GB” + vékony szint
        ram_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(6),
                          hexpand=True, valign=Gtk.Align.CENTER, margin_start=dp(12))
        self.ram_lbl = pth_ds.label("", ("ds-ram",), xalign=0.0, ellipsize=False)
        self.ram_bar = Gtk.ProgressBar(css_classes=["ds-ram-bar"], hexpand=True)
        self.ram_bar.set_size_request(dp(160), -1)
        ram_box.append(self.ram_lbl)
        ram_box.append(self.ram_bar)
        head.append(ram_box)

        self.close_all = pth_ds.ConfirmButton("Mind bezárása", self._close_all,
                                              confirm_text="Biztosan? Koppints újra")
        self.close_all.widget.set_valign(Gtk.Align.CENTER)
        head.append(self.close_all.widget)

        # A panel X-e jól elkülönül a „Mind bezárása” gombtól (nagy rés + semleges kitöltés)
        self.close_hdr_btn = Gtk.Button(css_classes=["ds-switcher-close", "is-panel-close"],
                                        valign=Gtk.Align.CENTER, margin_start=dp(28))
        pth_ds.set_mouse_tooltip(self.win, self.close_hdr_btn, "Appváltó bezárása")
        self.close_hdr_icon = pth_ds.Icon("nav_close", size_dp=22)
        self.close_hdr_btn.set_child(self.close_hdr_icon.widget)
        self.close_hdr_btn.connect("clicked", lambda *_: self.close())
        head.append(self.close_hdr_btn)
        self.panel.append(head)

        self.scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            css_classes=["ds-switcher-scroll", "is-cards"],
        )
        self.scroll.set_kinetic_scrolling(True)
        self.plate = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=dp(14),
                             css_classes=["ds-card-row"])
        self.scroll.set_child(self.plate)
        self.panel.append(self.scroll)
        self.hint_lbl = pth_ds.label(
            "Koppints az előtérbe hozáshoz, söpörd felfelé a bezáráshoz, nyomd hosszan az újraindításhoz.",
            ("ds-switcher-sub",), xalign=0.5, ellipsize=False)
        self.panel.append(self.hint_lbl)

        self.empty_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(6),
            css_classes=["ds-switcher-empty"],
            halign=Gtk.Align.CENTER,
        )
        self.empty_title = pth_ds.label("Nincs futó alkalmazás", ("ds-row-title", "ds-strong"),
                                        xalign=0.5, ellipsize=False)
        self.empty_sub = pth_ds.label(
            "Nyiss meg egy alkalmazást a Kezdőlapról vagy az Összes appból.",
            ("ds-switcher-sub",),
            xalign=0.5,
            wrap=True,
        )
        self.empty_box.append(self.empty_title)
        self.empty_box.append(self.empty_sub)
        self.empty_box.set_visible(False)
        self.panel.append(self.empty_box)

        self.backdrop.append(self.panel)
        self.win.set_child(self.backdrop)
        self.win.set_visible(False)
        self._paint_colors()

    def _on_close_req(self, *_):
        self.close()
        return True

    def _on_active_changed(self, *_):
        if self.win is None:
            return
        if self.win.is_active():
            self._activated_once = True
        elif self.visible and self._activated_once:
            GLib.timeout_add(120, self._close_if_inactive)

    def _close_if_inactive(self):
        if self.visible and self.win is not None and not self.win.is_active():
            self.close()
        return False

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _on_scrim_click(self, _gesture, _n, x, y):
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.close()

    def _paint_colors(self):
        theme = self.app.current_ds_theme()
        accent = (self.app.settings_dict().get("display") or {}).get("accent")
        pal = pth_design.palette(theme, accent)
        self.close_hdr_icon.set_color(pal["fg"])

    def set_theme(self, ds_theme):
        for target in (self.win, self.backdrop):
            if target is not None:
                for t in ("light", "dark"):
                    pth_ds.set_class(target, f"ds-{t}", t == ds_theme)
        self._paint_colors()

    def set_animations(self, on):
        for target in (self.win, self.backdrop):
            if target is not None:
                pth_ds.set_class(target, "no-anim", not bool(on))

    def is_visible(self):
        return bool(self.visible)

    def _resolve_icon_widget(self, entry, icon_dp):
        dp = pth_ds.dp
        px = dp(icon_dp)
        tile = entry.get("tile")
        aid = entry.get("app_id") or ""
        tmgr = getattr(self.app, "tiles_mgr", None)
        if tile is not None and tmgr is not None:
            return tmgr.build_tile_badge(tile, icon_dp, async_fetch=False)
        syn_android = synthetic_tile_for_entry(entry)
        if syn_android is not None and tmgr is not None:
            return tmgr.build_tile_badge(syn_android, icon_dp, async_fetch=False)
        if Gio is not None and aid:
            cand_ids = [aid + ".desktop", aid]
            # Egyes GTK/GNOME appoknál (pl. kgx ↔ org.gnome.Console) a desktop név eltér
            alias_map = {
                "kgx": "org.gnome.Console.desktop",
                "nautilus": "org.gnome.Nautilus.desktop",
                "gnome-calculator": "org.gnome.Calculator.desktop",
                "gnome-text-editor": "org.gnome.TextEditor.desktop",
                "loupe": "org.gnome.Loupe.desktop",
                "papers": "org.gnome.Papers.desktop",
            }
            if aid.lower() in alias_map:
                cand_ids.insert(0, alias_map[aid.lower()])
            for cand in cand_ids:
                try:
                    info = Gio.DesktopAppInfo.new(cand)
                except Exception:
                    info = None
                if info is not None and tmgr is not None:
                    syn_tile = {"type": "app", "desktop_id": info.get_id() or cand, "name": entry["title"]}
                    return tmgr.build_tile_badge(syn_tile, icon_dp, async_fetch=False)
                if info is not None and info.get_icon() is not None:
                    img = Gtk.Image.new_from_gicon(info.get_icon())
                    img.set_pixel_size(px)
                    img.set_size_request(px, px)
                    return img
        if aid.lower() in ("chromium", "chromium-browser", "google-chrome") and tmgr is not None:
            return tmgr.build_tile_badge({"type": "browser", "name": entry["title"]}, icon_dp, async_fetch=False)
        if pth_toplevels.is_android_app_id(aid):
            ic_name = "android"
        elif aid.startswith("chrome-"):
            ic_name = "app_browser"
        else:
            ic_name = "nav_switcher"
        frame = pth_ds.dock_frame_box(px, extra_css=("is-neutral",))
        ic = pth_ds.Icon(ic_name, size_dp=max(18, round(icon_dp * 0.65)))
        pal = pth_design.palette(
            self.app.current_ds_theme(),
            (self.app.settings_dict().get("display") or {}).get("accent"),
        )
        ic.set_color(pal["glass_fg"])
        pth_ds.center_in_frame(frame, ic.widget)
        return frame

    def _clear_plate(self):
        ch = self.plate.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            self.plate.remove(ch)
            ch = nxt

    def _populate(self):
        self._clear_plate()
        self.close_all.reset()
        self._load_gen += 1
        gen = self._load_gen
        if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
            ram, entries = collect_switcher_snapshot(self.app.settings_dict())
            self._apply_populated(gen, ram, entries)
            return
        self.count_lbl.set_label("Ablakok betöltése…")
        self.scroll.set_visible(False)
        self.hint_lbl.set_visible(False)
        self.close_all.widget.set_visible(False)
        self.empty_box.set_visible(False)
        cfg_snap = copy.deepcopy(self.app.settings_dict())

        def work():
            ram, entries = collect_switcher_snapshot(cfg_snap)
            GLib.idle_add(self._apply_populated, gen, ram, entries)

        threading.Thread(target=work, daemon=True).start()

    def _apply_populated(self, gen, ram, entries):
        if gen != self._load_gen or not self.visible:
            return False
        self._clear_plate()
        self.ram_lbl.set_label(ram["label"] if ram else "RAM: –")
        self.ram_bar.set_fraction(ram["frac"] if ram else 0.0)
        n = len(entries)
        self.count_lbl.set_label(f"{n} nyitott ablak" if n > 0 else "Nincs nyitott alkalmazásablak")
        self.scroll.set_visible(n > 0)
        self.hint_lbl.set_visible(n > 0)
        self.close_all.widget.set_visible(n > 1)
        self.empty_box.set_visible(n == 0)
        for e in entries:
            self.plate.append(self._build_card(e))
        return False

    def _build_card(self, e):
        dp = pth_ds.dp
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(10),
                       css_classes=["ds-card"] + (["is-active"] if e["active"] else []),
                       width_request=dp(232))
        head = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER)
        head.append(self._resolve_icon_widget(e, 32))
        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(1), hexpand=True)
        txt.append(pth_ds.label(e["title"], ("ds-card-title",), xalign=0.0))
        mem_mb = e["mem_mb"] if "mem_mb" in e else app_memory_mb(e["app_id"])
        mem = fmt_mem(mem_mb)
        sub = e["subtitle"] + (f", {mem}" if mem else "")
        txt.append(pth_ds.label(sub, ("ds-card-sub",), xalign=0.0))
        head.append(txt)
        card.append(head)

        # Színkártya + nagy ikon (élőkép helyett: olcsó, és Androidon sem fekete)
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                       css_classes=["ds-card-body", f"is-tint-{card_tint(e['app_id'])}"],
                       height_request=dp(200))
        big = self._resolve_icon_widget(e, 72)
        big.set_halign(Gtk.Align.CENTER)
        big.set_valign(Gtk.Align.CENTER)
        big.set_vexpand(True)
        body.append(big)
        stack.add_named(body, "card")

        kind, _arg = restart_plan(e["app_id"])
        ask = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(10),
                      css_classes=["ds-card-body", "is-ask"], valign=Gtk.Align.FILL)
        ask_lbl = pth_ds.label("Újraindítod az appot?" if kind else "Ez az app innen nem indítható újra.",
                               ("ds-card-title",), xalign=0.5, wrap=True, ellipsize=False)
        ask_lbl.set_vexpand(True)
        ask_lbl.set_valign(Gtk.Align.END)
        ask.append(ask_lbl)
        btns = Gtk.Box(spacing=dp(8), halign=Gtk.Align.CENTER, vexpand=True, valign=Gtk.Align.START)
        if kind:
            btns.append(pth_ds.button("Újraindítás", lambda ent=e: self._restart(ent), kind="primary"))
        btns.append(pth_ds.button("Mégse", lambda st=stack: st.set_visible_child_name("card")))
        ask.append(btns)
        stack.add_named(ask, "ask")
        stack.set_visible_child_name("card")
        card.append(stack)

        state = {"moved": False}
        drag = Gtk.GestureDrag()

        def on_update(_g, dx, dy):
            if abs(dy) > dp(10) or abs(dx) > dp(10):
                state["moved"] = True
            if dy < 0 and abs(dy) > abs(dx):
                _g.set_state(Gtk.EventSequenceState.CLAIMED)
                card.set_opacity(max(0.25, 1.0 + dy / float(dp(260))))

        def on_end(_g, dx, dy):
            if dy < -dp(90) and abs(dy) > abs(dx):
                self._on_close_entry(e, card=card)
            else:
                card.set_opacity(1.0)
        drag.connect("drag-update", on_update)
        drag.connect("drag-end", on_end)
        body.add_controller(drag)

        tap = Gtk.GestureClick()

        def on_tap_begin(*_):
            state["moved"] = False

        def on_tap(*_):
            if not state["moved"] and stack.get_visible_child_name() == "card":
                self._on_pick(e)
        tap.connect("pressed", on_tap_begin)
        tap.connect("released", on_tap)
        body.add_controller(tap)

        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda *_: (state.update(moved=True), stack.set_visible_child_name("ask")))
        body.add_controller(lp)
        return card

    def _close_all(self):
        cfg_snap = copy.deepcopy(self.app.settings_dict())

        def work():
            for e in build_window_entries(pth_toplevels.list_windows(), cfg_snap):
                pth_toplevels.close_window(e)
            time.sleep(0.3)
            GLib.idle_add(lambda: (self.close(), False)[1])

        threading.Thread(target=work, daemon=True).start()

    def _restart(self, entry):
        """Hosszú nyomás → Újraindítás: Androidon force-stop + indítás, Linuxon bezárás és
        újraindítás a .desktop bejegyzésből, amint az ablak eltűnt."""
        kind, arg = restart_plan(entry.get("app_id"))
        here = os.path.dirname(os.path.abspath(__file__))
        self.close()
        if kind == "android":
            andr = os.path.join(here, "android.py")
            try:
                pth_settings.spawn_detached(
                    ["sh", "-c", 'python3 "$1" close-active; sleep 1; python3 "$1" launch "$2"',
                     "pth-restart", andr, arg],
                )
            except OSError:
                pass
            return
        info = None
        for cand in (arg + ".desktop", PROC_ALIASES.get(arg.lower(), arg) + ".desktop"):
            try:
                info = Gio.DesktopAppInfo.new(cand)
            except Exception:
                info = None
            if info is not None:
                break
        pth_toplevels.close_window(entry)
        if info is None:
            return

        def do_launch():
            try:
                info.launch([], None)
            except Exception:
                pass
            return False

        def wait_and_relaunch():
            for _ in range(30):
                time.sleep(0.2)
                if not any(w.get("app_id") == arg for w in pth_toplevels.list_windows()):
                    break
            GLib.idle_add(do_launch)

        threading.Thread(target=wait_and_relaunch, daemon=True).start()

    def _on_pick(self, entry):
        pth_event_log.log_event(
            "ui", "tap", "app_switcher", btn="pick_card", screen="app_switcher",
            app_id=entry.get("app_id"), pkg=entry.get("android_pkg") or "",
        )
        if hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.activate_from_switcher(entry)
        pkg = str(entry.get("android_pkg") or "").strip()
        if pkg and pth_android.is_fixed_window() and hasattr(self.app, "launch_android_app"):
            # Előbb a splash (takarás), utána az Appváltó bezárása -> nincs villanó kocka
            self.app.launch_android_app(pkg, title=entry.get("title") or "", source="switcher")
            self.close(notify_nav=False, immediate=True)
            return
        self.close(notify_nav=False, immediate=True)
        if pkg and pth_android.is_fixed_window():
            def _switch():
                if not pth_android.activate_existing_window(pkg):
                    pth_android.launch_app(pkg)
                if hasattr(self.app, "android_header") and self.app.android_header is not None and GLib is not None:
                    GLib.idle_add(self.app.android_header.refresh)

            threading.Thread(target=_switch, daemon=True).start()
            return
        pth_toplevels.activate_window(entry)

    def _on_close_entry(self, entry, card=None):
        pth_event_log.log_event(
            "ui", "tap", "app_switcher", btn="close_card", screen="app_switcher",
            app_id=entry.get("app_id"), pkg=entry.get("android_pkg") or "",
        )
        anim_on = self.backdrop is not None and not self.backdrop.has_css_class("no-anim")
        if card is not None:
            card.set_sensitive(False)
            if anim_on:
                card.add_css_class("is-closing")
            else:
                card.set_opacity(0.0)
        if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
            pth_toplevels.close_window(entry)
            GLib.timeout_add(140, lambda: (self.close() if self.visible else None, False)[1])
            return
        cfg_snap = copy.deepcopy(self.app.settings_dict())
        self._load_gen += 1
        gen = self._load_gen
        t0 = time.monotonic()
        min_wait_s = (pth_design.MOTION["card_close"] / 1000.0) if (anim_on and card is not None) else 0.14

        def work():
            pkg = str(entry.get("android_pkg") or "").strip()
            if pkg and pth_android.is_fixed_window():
                pth_android.close_app(pkg, keep_hidden=True)
            else:
                pth_toplevels.close_window(entry)
            rem_s = min_wait_s - (time.monotonic() - t0)
            if rem_s > 0.01:
                time.sleep(rem_s)
            ram, entries = collect_switcher_snapshot(cfg_snap)

            def finish():
                if not self.visible or gen != self._load_gen:
                    return False
                if not entries:
                    self.close()
                else:
                    self._apply_populated(gen, ram, entries)
                return False

            GLib.idle_add(finish)

        threading.Thread(target=work, daemon=True).start()

    def apply_nav_align(self, align=None):
        """A kártyás panel teljes szélességű (alul, a sáv fölött): az elrendezés nem mozgatja."""
        if self.panel is not None:
            self.panel.set_halign(Gtk.Align.FILL)

    def open(self):
        self._anim_gen += 1
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        if hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.on_switcher_open()
        self.set_theme(self.app.current_ds_theme())
        self.apply_nav_align()
        self.visible = True
        self._activated_once = False
        self._populate()
        self.backdrop.remove_css_class("is-closing")
        self.backdrop.remove_css_class("is-open")
        size = os.environ.get("PTH_SIZE")
        if size and "x" in size:
            w, h = (int(v) for v in size.split("x"))
            self.win.set_default_size(w, h)
        else:
            self.win.maximize()
        self.win.set_visible(True)
        self.win.present()
        self.backdrop.add_css_class("is-open")
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()

    def close(self, notify_nav=True, immediate=False):
        was_vis = self.visible
        self.visible = False
        self._anim_gen += 1
        gen = self._anim_gen
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self.backdrop.remove_css_class("is-open")
        if notify_nav and was_vis and hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.on_switcher_close()
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()
        if self.win is None:
            return
        if immediate or not was_vis or self.backdrop.has_css_class("no-anim"):
            self.backdrop.remove_css_class("is-closing")
            self.win.set_visible(False)
            return
        self.backdrop.add_css_class("is-closing")

        def finish():
            self._close_tid = 0
            if gen == self._anim_gen and not self.visible and self.win is not None:
                self.backdrop.remove_css_class("is-closing")
                self.win.set_visible(False)
            return False

        self._close_tid = GLib.timeout_add(pth_design.MOTION["switcher_out"] + 20, finish)

    def toggle(self):
        if self.visible:
            self.close()
        else:
            self.open()
