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
import bar_touch as pth_bar_touch
import close_question as pth_close
import event_log as pth_event_log
import running_apps as pth_running
import settings as pth_settings
import switcher_flight as pth_flight
import toplevels as pth_toplevels
import window_pairs as pth_pairs
import window_thumbs as pth_thumbs

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402
    import app_icons as pth_app_icons  # noqa: E402
    import design as pth_design  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import waybar_nav as pth_waybar_nav  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    Gio = None
    GLib = None
    Gtk = None
    pth_app_icons = None
    pth_design = None
    pth_ds = None
    pth_waybar_nav = None
    LS = None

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
    """Megkeresi a futó ablakhoz tartozó kitűzött csempét (ikonhoz/névhez): amelyikre a legpontosabban illik."""
    cfg = cfg or {}
    ranked = [(pth_running.tile_rank(t, cfg, win.get("app_id"), android_active_pkg), t) for t in cfg.get("tiles") or []]
    return max((r for r in ranked if r[0] is not None), key=lambda r: r[0], default=(None, None))[1]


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


def fmt_mem(mb, approx=False):
    if mb is None:
        return ""
    txt = f"{_hu_num(mb / 1024.0)} GB" if mb >= 1024 else f"{int(round(mb))} MB"
    return f"kb. {txt}" if approx else txt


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


def _page_kb():
    try:
        return os.sysconf("SC_PAGE_SIZE") // 1024
    except (AttributeError, ValueError, OSError):
        return 4


def _read_pss_kb(pid, proc_root="/proc"):
    """(teljes PSS, ebből a fájl- és megosztott rész) kB-ban, vagy None, ha nem olvasható
    (a Chromium védett folyamatainál a kernel megtagadhatja)."""
    vals = {}
    try:
        with open(os.path.join(proc_root, str(pid), "smaps_rollup"), encoding="utf-8") as f:
            for ln in f:
                key, _, rest = ln.partition(":")
                if key in ("Pss", "Pss_File", "Pss_Shmem"):
                    vals[key] = int(rest.split()[0])
    except (OSError, ValueError, IndexError):
        return None
    if "Pss" not in vals:
        return None
    return vals["Pss"], vals.get("Pss_File", 0) + vals.get("Pss_Shmem", 0)


def _read_statm_kb(pid, proc_root="/proc"):
    """(saját, közösen használható) memória kB-ban a mindig olvasható statm-ből, vagy None."""
    try:
        with open(os.path.join(proc_root, str(pid), "statm"), encoding="utf-8") as f:
            parts = f.read().split()
        resident, shared = int(parts[1]), int(parts[2])
    except (OSError, ValueError, IndexError):
        return None
    kb = _page_kb()
    return max(0, resident - shared) * kb, shared * kb


def tree_memory_mb(pids, procs, proc_root="/proc"):
    """Folyamatok tényleges közös memóriaigénye: (MB, becslés-e).

    A közösen használt lapok csak egyszer számítanak (PSS). Ahol a PSS nem olvasható, ott a
    folyamat saját memóriája számít, a közös rész pedig a legnagyobb ilyen folyamaté, egyszer,
    levonva belőle azt, amit az olvasható folyamatok PSS-e már tartalmaz."""
    total = pss_shared = max_shared = 0
    approx = False
    for pid in pids:
        pss = _read_pss_kb(pid, proc_root)
        if pss is not None:
            total += pss[0]
            pss_shared += pss[1]
            continue
        est = _read_statm_kb(pid, proc_root)
        if est is None:
            if not os.path.isdir(os.path.join(proc_root, str(pid))):
                continue   # közben kilépett
            est = (procs[pid][1] * _page_kb(), 0)
        approx = True
        total += est[0]
        max_shared = max(max_shared, est[1])
    return (total + max(0, max_shared - pss_shared)) / 1024.0, approx


def app_memory(app_id, proc_root="/proc", procs=None):
    """Egy Linux app memóriája a folyamatfából: (MB, becslés-e). A nevére (comm / program /
    argumentum) illeszkedő folyamatok és leszármazottaik együtt. Android (közös konténer) és
    webapp (közös Chromium) esetén (None, False) – ott appankénti szám nem adható olcsón."""
    none = (None, False)
    aid = str(app_id or "").strip().lower()
    if not aid or pth_toplevels.is_android_app_id(aid) or aid.startswith("chrome-"):
        return none
    names = {aid, aid.split(".")[-1]}
    if aid in PROC_ALIASES:
        names.add(PROC_ALIASES[aid])
    if procs is None:
        procs = snapshot_procs(proc_root)
    if procs is None:
        return none
    roots = set()
    for pid, (_pp, _rss, comm, args) in procs.items():
        exe = os.path.basename(args[0]) if args else ""
        if comm in names or exe in names or any(a in names for a in args[1:4]):
            roots.add(pid)
    if not roots:
        return none
    tree, grew = set(roots), True
    while grew:
        grew = False
        for pid, (pp, _rss, _c, _a) in procs.items():
            if pid not in tree and pp in tree:
                tree.add(pid)
                grew = True
    return tree_memory_mb(tree, procs, proc_root)


def app_memory_mb(app_id, proc_root="/proc", procs=None):
    """Mint az app_memory, csak a szám (MB)."""
    return app_memory(app_id, proc_root=proc_root, procs=procs)[0]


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
        if runtime_state_fn is not None:
            active_pkg, open_pkgs = pth_android.parse_running_state(runtime_state_fn())
        else:
            active_pkg, open_pkgs = pth_android.read_running_state()
    entries = build_window_entries(wins, cfg, android_active_pkg=active_pkg, android_open_pkgs=open_pkgs)
    needs_proc = any(
        (e.get("app_id") or "").strip()
        and not pth_toplevels.is_android_app_id(e.get("app_id"))
        and not str(e.get("app_id") or "").strip().lower().startswith("chrome-")
        for e in entries
    )
    procs = snapshot_procs(proc_root) if needs_proc else None
    for e in entries:
        e["mem_mb"], e["mem_approx"] = (
            app_memory(e["app_id"], proc_root=proc_root, procs=procs) if procs is not None else (None, False))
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
    """Előállítja az Appváltó sorait (kiszűrve a Launchert és a bezárt Android szellem-ablakokat)."""
    cfg = cfg or {}
    out = []
    sorted_wins = pth_toplevels.sort_windows(windows or ())
    open_set = set(android_open_pkgs) if android_open_pkgs is not None else None
    all_android = [w for w in sorted_wins if pth_toplevels.is_android_app_id(w.get("app_id"))]
    if open_set is not None:
        live_android = []
        for w in all_android:
            wp = resolve_android_package(w.get("app_id"), "")
            if wp:
                if wp in open_set:
                    live_android.append(w)
            elif open_set:
                live_android.append(w)
        android_win_count = len(live_android)
        carrier = live_android[0] if live_android else (all_android[0] if (all_android and open_set) else None)
    else:
        live_android = all_android
        android_win_count = len(all_android)
        carrier = all_android[0] if all_android else None

    expanded_virtual = False
    for w in sorted_wins:
        aid = str(w.get("app_id") or "").strip()
        title = str(w.get("title") or "").strip()
        if pth_toplevels.is_ignored_window(aid, title):
            continue
        if pth_toplevels.is_android_app_id(aid) and open_set is not None:
            if not open_set:
                continue
            wp = resolve_android_package(aid, "")
            is_live_win = (wp in open_set) if wp else True
            if android_win_count <= 1:
                # Egy vagy nulla élő Android ablak: az open_packages listából építjük a kártyákat
                if w is not carrier or expanded_virtual:
                    continue
                expanded_virtual = True
            elif not is_live_win:
                # Több élő Android ablaknál a már bezárt csomag szellem-felületét kiszűrjük
                continue
        if (
            android_win_count <= 1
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
                    "fullscreen": bool(w.get("fullscreen")) and is_cur,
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
            "identifier": str(w.get("identifier") or ""),
            "app_id": aid,
            "android_pkg": resolve_android_package(aid, android_active_pkg),
            "title": display_title,
            "subtitle": sub,
            "active": bool(w.get("active")),
            "minimized": bool(w.get("minimized")),
            "fullscreen": bool(w.get("fullscreen")),
            "tile": tile,
        })
    return out


def is_edge_pull(x, dx, dy, width, k=1.0):
    """A bal vagy jobb szélsávból (`bar_touch.GESTURE_ZONE`) befelé, inkább vízszintesen indult húzás. `k`: egy egység képpontban."""
    zone = pth_bar_touch.GESTURE_ZONE * k
    inward = dx if x <= zone else -dx if x >= width - zone else 0
    return inward > 3 and inward > abs(dy)


def entry_kind_label(entry):
    """Kis platform-címke a kártya fejlécébe: 'Android' | 'Web' | 'Linux'."""
    if (entry or {}).get("app_kind") == "android":
        return "Android"
    if (entry or {}).get("app_kind") in ("webapp", "browser"):
        return "Web"
    aid = str((entry or {}).get("app_id") or "").strip().lower()
    if pth_toplevels.is_android_app_id(aid) or (entry or {}).get("android_pkg"):
        return "Android"
    if aid.startswith("chrome-") or aid in ("chromium", "chromium-browser"):
        return "Web"
    return "Linux"


def _entries_match_loading(entry, loading):
    if not entry or not loading:
        return False
    l_pkg = str(loading.get("android_pkg") or "").strip().lower()
    e_pkg = str(entry.get("android_pkg") or "").strip().lower()
    if l_pkg and e_pkg:
        return l_pkg == e_pkg
    if l_pkg:
        return False
    l_spec = loading.get("spec")
    e_aid = str(entry.get("real_app_id") or entry.get("app_id") or "").strip().lower()
    if l_spec and e_aid:
        try:
            import android_splash as pth_splash
            if pth_splash.desktop_app_id_matches(e_aid, l_spec):
                return True
        except Exception:
            pass
    l_aid = str(loading.get("app_id") or "").strip().lower().removesuffix(".desktop")
    if l_aid and e_aid and (e_aid == l_aid or e_aid.endswith("." + l_aid) or l_aid.endswith("." + e_aid)):
        return True
    return False


CLOSE_WAIT_S = 2.0     # ennyit várunk az ablakok tényleges bezárulására, mielőtt a maradókat megmutatjuk
SLOW_ASK_S = 10.0      # a lassan záruló app ennyi ideig kérdezhet még


def entry_windows(entry):
    """A kártyához tartozó Linux-ablakok (párnál kettő). Az Android-app bezárása megvárja a végét."""
    if entry.get("is_pair"):
        return [{**w, "paired": True} for side in ("left_entry", "right_entry") for w in entry_windows(entry.get(side) or {})]
    if entry.get("android_pkg") or not entry.get("app_id") or entry.get("synthetic_loading"):
        return []
    return [entry]


def merge_loading_entry(entries, loading_entry):
    """Beilleszti vagy megjelöli az éppen töltődő appot az Appváltó kártyalistájában."""
    out = [dict(e) for e in (entries or ())]
    if not isinstance(loading_entry, dict):
        return out
    found_idx = None
    for idx, e in enumerate(out):
        if _entries_match_loading(e, loading_entry):
            found_idx = idx
            break
    for e in out:
        e["active"] = False
    if found_idx is not None:
        item = out.pop(found_idx)
        item["loading"] = True
        item["active"] = True
        item["minimized"] = False
        item["subtitle"] = "Betöltés…"
        if not item.get("app_key") and loading_entry.get("app_key"):
            item["app_key"] = loading_entry["app_key"]
        if loading_entry.get("spec") and not item.get("spec"):
            item["spec"] = loading_entry["spec"]
        if loading_entry.get("title") and not item.get("title"):
            item["title"] = loading_entry["title"]
        if loading_entry.get("tile") and not item.get("tile"):
            item["tile"] = loading_entry["tile"]
        out.insert(0, item)
    else:
        syn = dict(loading_entry)
        syn["loading"] = True
        syn["active"] = True
        syn["minimized"] = False
        syn["subtitle"] = "Betöltés…"
        syn.setdefault("mem_mb", None)
        out.insert(0, syn)
    return out


# A kártya gombjai és mozdulatkezelői csak gyengén hivatkozhatnak a saját kártyájukra: erős
# hivatkozással körbe tartanák egymást, és minden nyitás után bent maradna a régi kártya a képével.
def _show_side(stack_ref, name):
    stack = stack_ref()
    if stack is not None:
        stack.set_visible_child_name(name)


def _card_side_up(stack_ref):
    stack = stack_ref()
    return stack is not None and stack.get_visible_child_name() == "card"


def _set_opacity(card_ref, value):
    card = card_ref()
    if card is not None:
        card.set_opacity(value)


class AppSwitcher:
    """Teljes szélességű, tabletes Appváltó (`gtk4-layer-shell` `Layer.OVERLAY`, 16:9 kártyák)."""

    CARD_W_DP = 494
    PREVIEW_W_DP = 464
    PREVIEW_H_DP = 261
    PAIR_CARD_W_DP = 680
    PAIR_PREVIEW_W_DP = 650

    flight = None           # felhúzás és megállás: az app képe a kártyájába simul (switcher_flight.py)
    _own = ()               # annak a kártyának a bejegyzései, ahova érkezik
    _full = False           # teljes képernyős app fölött: ott az alsó sáv sem látszik

    def __init__(self, launcher):
        self.app = launcher
        self.visible = False
        self.win = None
        self._layer_mode = False
        self._load_gen = 0
        self._had_cards = False       # volt-e már kártya ebben a megnyitásban
        self._shown_windows = []      # a kártyákhoz tartozó Linux-ablakok
        self._anim_gen = 0
        self._close_tid = 0
        self._suspend_tid = 0
        self._preview_slots = {}   # thumb_key -> (preview_box, fallback_entry)
        self._card_x_icons = []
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

        # Layer.OVERLAY az alsó sáv fölé: garantált 100% szélesség (soha nem vágódik le ~60%-on)
        if pth_ds.layer_shell_supported(LS) and not os.environ.get("PTH_TEST"):
            try:
                LS.init_for_window(self.win)
                LS.set_layer(self.win, LS.Layer.OVERLAY)
                for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                    LS.set_anchor(self.win, edge, True)
                LS.set_exclusive_zone(self.win, -1)
                LS.set_margin(self.win, LS.Edge.BOTTOM, dp(pth_design.SIZE["wb_height"]))
                LS.set_keyboard_mode(self.win, LS.KeyboardMode.ON_DEMAND)
                LS.set_namespace(self.win, "pi5-touch-home-app-switcher")
                self._layer_mode = True
            except Exception:
                self._layer_mode = False

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.win.add_controller(keys)

        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            css_classes=["ds", f"ds-{theme}", "ds-modal-backdrop", "ds-switcher-scrim"],
        )
        click = Gtk.GestureClick()
        click.connect("released", self._on_scrim_click)
        self.backdrop.add_controller(click)

        # Teljes szélességű belső elrendezés: szerény felső sáv + középre igazított 16:9 kártyasor
        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(10),
            css_classes=["ds-switcher-content"],
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            hexpand=True,
            vexpand=True,
        )

        # Felső szerény sor: „Futó appok” + darabszám + RAM + másodlagos „Mind bezárása”
        self.topbar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=dp(12),
            valign=Gtk.Align.START,
            hexpand=True,
            css_classes=["ds-switcher-topbar"],
        )
        self.title_lbl = pth_ds.label("Futó appok", ("ds-switcher-heading",), xalign=0.0, ellipsize=False)
        self.title_lbl.set_valign(Gtk.Align.CENTER)
        self.count_lbl = pth_ds.label("0", ("ds-switcher-count",), xalign=0.5, ellipsize=False)
        self.count_lbl.set_valign(Gtk.Align.CENTER)
        self.topbar.append(self.title_lbl)
        self.topbar.append(self.count_lbl)

        ram_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=dp(10),
            valign=Gtk.Align.CENTER,
            css_classes=["ds-switcher-ram-wrap"],
        )
        self.ram_lbl = pth_ds.label("", ("ds-ram",), xalign=0.0, ellipsize=False)
        self.ram_lbl.set_valign(Gtk.Align.CENTER)
        self.ram_bar = Gtk.ProgressBar(css_classes=["ds-ram-bar"], valign=Gtk.Align.CENTER)
        self.ram_bar.set_size_request(dp(116), -1)
        ram_box.append(self.ram_lbl)
        ram_box.append(self.ram_bar)
        self.topbar.append(ram_box)

        spacer = Gtk.Box(hexpand=True)
        self.topbar.append(spacer)

        self.close_all = pth_ds.ConfirmButton(
            "Mind bezárása",
            self._close_all,
            confirm_text="Biztosan? Koppints újra",
            kind="secondary",
            armed_kind="danger",
        )
        self.close_all.widget.set_valign(Gtk.Align.CENTER)
        self.topbar.append(self.close_all.widget)
        self.panel.append(self.topbar)

        # Középső terület: 16:9 kártyasor függőlegesen és vízszintesen is középre igazítva
        self.center_area = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            hexpand=True,
            vexpand=True,
        )
        self.scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            hexpand=True,
            valign=Gtk.Align.CENTER,
            css_classes=["ds-switcher-scroll", "is-cards"],
        )
        self.scroll.set_kinetic_scrolling(True)
        self.scroll.get_hadjustment().connect("value-changed", lambda *_a: pth_ds.note_h_drag())
        # A szélről befelé húzott ujj a Visszáé, a kártyasor ne vegye át (a görgetése közben a Vissza nem lép)
        edge = Gtk.GestureDrag()
        edge.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        edge.connect("drag-update", self._on_edge_drag)
        self.panel.add_controller(edge)

        # Belső központosító keret: 1–2 kártyánál középre igazít, 3+-nál balról indul és görgethető
        self.row_wrap = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        self.plate = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=dp(22),
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            css_classes=["ds-card-row"],
        )
        self.row_wrap.append(self.plate)
        self.scroll.set_child(self.row_wrap)
        self.center_area.append(self.scroll)

        self.empty_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(6),
            css_classes=["ds-switcher-empty"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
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
        self.center_area.append(self.empty_box)
        self.panel.append(self.center_area)

        self.hint_lbl = pth_ds.label(
            "Koppints a megnyitáshoz · söpörd felfelé a bezáráshoz · hosszú nyomás: újraindítás",
            ("ds-switcher-hint",), xalign=0.5, ellipsize=False,
        )
        self.hint_lbl.set_halign(Gtk.Align.CENTER)
        self.panel.append(self.hint_lbl)

        self.backdrop.append(self.panel)
        self.root = Gtk.Overlay()
        self.behind, self.front = pth_flight.Canvas(), pth_flight.Canvas()
        self.root.set_child(self.behind)
        self.root.add_overlay(self.backdrop)
        self.root.set_measure_overlay(self.backdrop, True)      # az ablak mérete ebből jön: a másik kettő alig látszik valaha
        self.root.add_overlay(self.front)
        self.win.set_child(self.root)
        self.win.set_visible(False)
        self._paint_colors()

    def _on_close_req(self, *_):
        self.close()
        return True

    def _on_active_changed(self, *_):
        if self.win is None or self._layer_mode:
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
        # Üres területre koppintás bezárja; a felső sáv gombjai és a kártyák saját belseje nem
        for w in (self.topbar,):
            if w is not None and w.get_visible():
                ok, rect = w.compute_bounds(self.backdrop)
                if ok and (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                           and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                    return
        ch = self.plate.get_first_child()
        while ch is not None:
            if ch.get_visible():
                ok, rect = ch.compute_bounds(self.backdrop)
                if ok and (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                           and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                    return
            ch = ch.get_next_sibling()
        self.close()

    def _on_edge_drag(self, gesture, dx, dy):
        _ok, x, _y = gesture.get_start_point()
        if is_edge_pull(x, dx, dy, self.panel.get_width(), self.app._current_monitor_size()[1] / 720.0):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _paint_colors(self):
        theme = self.app.current_ds_theme()
        pal = pth_design.palette(theme)
        for ic in self._card_x_icons:
            try:
                ic.set_color(pal["dim"])
            except Exception:
                pass

    def set_theme(self, ds_theme):
        for target in (self.win, self.backdrop):
            if target is not None:
                pth_ds.set_theme_class(target, ds_theme)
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
        pal = pth_design.palette(self.app.current_ds_theme())
        ic.set_color(pal["fg"])
        pth_ds.center_in_frame(frame, ic.widget)
        return frame

    def _clear_plate(self):
        self._preview_slots.clear()
        self._card_x_icons.clear()
        ch = self.plate.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            self.plate.remove(ch)
            ch = nxt

    def _populate(self, wins_snapshot=None):
        self._clear_plate()
        self.close_all.reset()
        self._load_gen += 1
        gen = self._load_gen
        lw_fn = (lambda: list(wins_snapshot)) if wins_snapshot is not None else None
        if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
            ram, entries = collect_switcher_snapshot(self.app.settings_dict(), list_windows_fn=lw_fn)
            self._apply_populated(gen, ram, entries)
            return
        self.count_lbl.set_label("…")
        self.scroll.set_visible(False)
        self.hint_lbl.set_visible(False)
        self.close_all.widget.set_visible(False)
        self.empty_box.set_visible(False)
        cfg_snap = copy.deepcopy(self.app.settings_dict())

        def work():
            ram, entries = collect_switcher_snapshot(cfg_snap, list_windows_fn=lw_fn)
            ordered = pth_thumbs.sort_entries_mru(entries)
            GLib.idle_add(self._apply_populated, gen, ram, ordered)
            self._tidy_thumbs(gen, ordered)

        threading.Thread(target=work, daemon=True).start()

    def _tidy_thumbs(self, gen, ordered):
        """Háttérszálon: friss előnézetek, és a bezárt appoké törlődik."""
        if os.environ.get("PTH_TEST"):
            return
        if ordered:
            self._refresh_thumbs_bg(gen, ordered)
        live_keys = [
            k for k in (pth_thumbs.entry_thumb_key(e) for e in ordered) if k
        ]
        for p in pth_pairs.load_pairs():
            pk = pth_pairs.pair_thumb_key(p.get("id"))
            if pk:
                live_keys.append(pk)
        pth_thumbs.prune_thumbs(live_keys)

    def _refresh_thumbs_bg(self, gen, entries):
        """Háttérszálon frissíti az aktív és még kép nélküli ablakok pillanatképeit. Androidos appról csak akkor készül, ha
        elöl van: a közös Android-ablakban mindig az elöl lévő app látszik, a többi kártyájára az ő képe kerülne."""
        try:
            idents = pth_toplevels.list_toplevel_identifiers(timeout=0.5)
        except Exception:
            idents = []
        id_map = {
            str(it.get("app_id") or "").strip().lower(): str(it.get("identifier") or "")
            for it in idents if it.get("identifier")
        }
        splash = getattr(self.app, "android_splash", None)
        splash_pkg = splash.sm.pkg if (splash is not None and splash.sm.is_active()) else ""
        for e in entries:
            if gen != self._load_gen or not self.visible:
                return
            if e.get("loading") or e.get("is_pair"):
                # Töltődő vagy összevont pár kártya: a tagok képei külön frissülnek
                continue
            k = pth_thumbs.entry_thumb_key(e)
            if not k:
                continue
            pkg = str(e.get("android_pkg") or "").strip()
            if splash_pkg and pkg == splash_pkg:
                # Éppen töltődik (splash alatt van): ne fotózzunk töltőképernyőt
                continue
            if (pkg or pth_toplevels.is_android_app_id(e.get("app_id"))) and not e.get("active"):
                continue
            has_cached = pth_thumbs.get_thumb_path(k) is not None
            if has_cached and not e.get("active"):
                continue
            real_aid = str(e.get("real_app_id") or e.get("app_id") or "").strip()
            ident = str(e.get("identifier") or "").strip() or id_map.get(real_aid.lower(), "")
            if not ident:
                continue
            path = pth_thumbs.capture_window(
                k, app_id=real_aid, identifier=ident, is_active=False,
                is_fullscreen=bool(e.get("fullscreen")),
            )
            if path and gen == self._load_gen and self.visible and GLib is not None:
                GLib.idle_add(self._update_card_preview, gen, k, path)

    def _update_card_preview(self, gen, key, path):
        if gen != self._load_gen or not self.visible:
            return False
        slot = self._preview_slots.get(key)
        if not slot:
            return False
        box, entry = slot
        landed, tex = box.get_first_child(), pth_flight.texture_of(path)
        if isinstance(landed, pth_flight.Landed) and tex is not None:
            landed.renew(tex, animate=not self.backdrop.has_css_class("no-anim"))
            return False
        self._fill_preview_box(box, entry, thumb_path=path)
        return False

    def _fill_preview_box(self, box, entry, thumb_path=None):
        ch = box.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            box.remove(ch)
            ch = nxt
        if self.flight is not None and any(entry is e for e in self._own):
            self.flight.landing(box, entry)
            return
        if entry.get("loading"):
            fb = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=pth_ds.dp(10),
                hexpand=True,
                vexpand=True,
                halign=Gtk.Align.FILL,
                valign=Gtk.Align.FILL,
                css_classes=["ds-card-fallback", "ds-card-loading"],
            )
            inner = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=pth_ds.dp(10),
                halign=Gtk.Align.CENTER,
                valign=Gtk.Align.CENTER,
                hexpand=True,
                vexpand=True,
            )
            big = self._resolve_icon_widget(entry, 76)
            big.set_halign(Gtk.Align.CENTER)
            inner.append(big)
            load_row = Gtk.Box(spacing=pth_ds.dp(8), halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            sp = Gtk.Spinner(css_classes=["ds-spinner"], width_request=pth_ds.dp(18), height_request=pth_ds.dp(18))
            sp.start()
            load_row.append(sp)
            load_row.append(pth_ds.label("Betöltés…", ("ds-card-sub",), xalign=0.5, ellipsize=False))
            inner.append(load_row)
            fb.append(inner)
            box.append(fb)
            return
        if thumb_path and os.path.isfile(thumb_path):
            try:
                pic = Gtk.Picture.new_for_filename(thumb_path)
                pic.set_content_fit(Gtk.ContentFit.COVER)
                pic.set_can_shrink(True)
                pic.set_hexpand(True)
                pic.set_vexpand(True)
                box.append(pic)
                return
            except Exception:
                pass
        # Tartalék: témához illő lágy felületi háttér + középen app ikon
        fb = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            css_classes=["ds-card-fallback"],
        )
        big = self._resolve_icon_widget(entry, 76)
        big.set_halign(Gtk.Align.CENTER)
        big.set_valign(Gtk.Align.CENTER)
        big.set_hexpand(True)
        big.set_vexpand(True)
        fb.append(big)
        box.append(fb)

    def _apply_populated(self, gen, ram, entries):
        if gen != self._load_gen or not self.visible:
            return False
        splash = getattr(self.app, "android_splash", None)
        loading = (
            splash.loading_entry()
            if (splash is not None and hasattr(splash, "loading_entry"))
            else None
        )
        entries = merge_loading_entry(entries, loading)
        cards = pth_pairs.group_switcher_entries(entries, pth_pairs.load_pairs())
        self._clear_plate()
        self.ram_lbl.set_label(ram["label"] if ram else "RAM: –")
        self.ram_bar.set_fraction(ram["frac"] if ram else 0.0)
        n = len(cards)
        total_apps = pth_pairs.total_app_count(cards)
        self.count_lbl.set_label(str(total_apps))
        align = Gtk.Align.CENTER if n <= 2 else Gtk.Align.START
        self.row_wrap.set_halign(align)
        self.plate.set_halign(align)
        adj = self.scroll.get_hadjustment()
        if adj is not None:
            adj.set_value(0.0)
        self._shown_windows = [w for e in cards for w in entry_windows(e)]
        self._shown_android_pkgs = {str(e.get("android_pkg") or "").strip() for e in cards if e.get("android_pkg")}
        if n == 0 and self._had_cards:
            self._close_empty()
            return False
        self._had_cards = n > 0
        self.scroll.set_visible(n > 0)
        self.hint_lbl.set_visible(n > 0)
        self.close_all.widget.set_visible(total_apps > 1)
        self.empty_box.set_visible(n == 0)
        own = next((e for e in cards if e.get("active") and not e.get("minimized")), None) if self.flight is not None else None
        self._own = () if own is None else (own["left_entry"], own["right_entry"]) if own.get("is_pair") else (own,)
        for e in cards:
            card = self._build_pair_card(e) if e.get("is_pair") else self._build_card(e)
            if own is not None:
                card.add_css_class("is-landing" if e is own else "is-after")
            self.plate.append(card)
        return False

    def _close_empty(self):
        """Elfogyott az utolsó app: az Appváltó magától becsukódik, alatta a Kezdőlap látszik."""
        pth_event_log.log_event("ui", "close_empty", "app_switcher")
        if getattr(self.app, "nav", None) is not None:
            self.app.nav.commit_home_underneath(reason="switcher_empty")
        self.scroll.set_visible(False)
        self.hint_lbl.set_visible(False)
        self.close_all.widget.set_visible(False)
        self.close()

    def note_windows(self, wins):
        """Ablak tűnt el nyitott Appváltó mellett (pl. a mentés kérdése után): a kártyák kövessék."""
        if not self.visible or not self._shown_windows:
            return
        left = pth_close.windows_left(self._shown_windows, wins or ())
        if len(left) == len(self._shown_windows):
            return
        self._shown_windows = left
        self._load_gen += 1
        gen = self._load_gen
        wins_copy = list(wins or ())
        cfg_snap = copy.deepcopy(self.app.settings_dict())

        def work():
            ram, entries = collect_switcher_snapshot(cfg_snap, list_windows_fn=lambda: wins_copy)
            GLib.idle_add(self._apply_populated, gen, ram, pth_thumbs.sort_entries_mru(entries))

        threading.Thread(target=work, daemon=True).start()

    def _build_pair_card(self, e):
        """Széles kártya két párba állított ablaknak (valódi arányú két előnézet, Szétválasztás / Bezárás)."""
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        pal = pth_design.palette(theme)
        le = e["left_entry"]
        re_ = e["right_entry"]
        ratio = pth_pairs.valid_ratio(e.get("ratio", 0.5))
        pct_l = int(round(ratio * 100))
        pct_r = 100 - pct_l

        card = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(8),
            css_classes=["ds-card", "is-pair"] + (["is-active"] if e["active"] else []),
            width_request=dp(self.PAIR_CARD_W_DP),
        )
        card_ref = card.weak_ref()

        # Fejléc: mindkét ikon és név + arány címke + sarok X
        head = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER, css_classes=["ds-card-head"])
        head.append(self._resolve_icon_widget(le, 30))
        head.append(self._resolve_icon_widget(re_, 30))

        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2), hexpand=True, valign=Gtk.Align.CENTER)
        title_row = Gtk.Box(spacing=dp(6), hexpand=True, valign=Gtk.Align.CENTER)
        if e["active"]:
            dot = Gtk.Box(css_classes=["ds-card-dot"], valign=Gtk.Align.CENTER)
            title_row.append(dot)
        t_lbl = pth_ds.label(e["title"], ("ds-card-title",), xalign=0.0)
        t_lbl.set_hexpand(True)
        title_row.append(t_lbl)
        txt.append(title_row)

        meta_row = Gtk.Box(spacing=dp(6), valign=Gtk.Align.CENTER)
        meta_row.append(pth_ds.label(f"Osztott nézet • {pct_l} / {pct_r}", ("ds-card-tag",), xalign=0.0, ellipsize=False))
        if e["active"]:
            meta_row.append(pth_ds.label("Előtérben", ("ds-card-sub",), xalign=0.0, ellipsize=False))
        txt.append(meta_row)
        head.append(txt)

        x_btn = Gtk.Button(css_classes=["ds-card-x"], valign=Gtk.Align.CENTER)
        x_btn.set_can_focus(False)
        x_ic = pth_ds.Icon("nav_close", size_dp=18)
        x_ic.set_color(pal["dim"])
        self._card_x_icons.append(x_ic)
        x_btn.set_child(x_ic.widget)
        x_btn.connect("clicked", lambda *_a, ent=e: self._on_close_entry(ent, card=card_ref()))
        head.append(x_btn)
        card.append(head)

        # Valódi arányú két előnézet egymás mellett, közötte vékony elválasztó
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        stack_ref = stack.weak_ref()
        preview = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=0,
            css_classes=["ds-card-preview"],
            width_request=dp(self.PAIR_PREVIEW_W_DP),
            height_request=dp(self.PREVIEW_H_DP),
        )
        preview.set_overflow(Gtk.Overflow.HIDDEN)
        div_px = max(4, dp(8))
        avail_px = max(80, dp(self.PAIR_PREVIEW_W_DP) - div_px)
        lw_px = max(40, int(round(avail_px * ratio)))
        rw_px = max(40, avail_px - lw_px)

        left_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=lw_px, height_request=dp(self.PREVIEW_H_DP))
        left_box.set_overflow(Gtk.Overflow.HIDDEN)
        lk = pth_thumbs.entry_thumb_key(le)
        self._fill_preview_box(left_box, le, thumb_path=(pth_thumbs.get_thumb_path(lk) if lk else None))
        if lk:
            self._preview_slots[lk] = (left_box, le)
        preview.append(left_box)

        div = Gtk.Box(css_classes=["ds-pair-div"], width_request=div_px, vexpand=True)
        preview.append(div)

        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=rw_px, height_request=dp(self.PREVIEW_H_DP))
        right_box.set_overflow(Gtk.Overflow.HIDDEN)
        rk = pth_thumbs.entry_thumb_key(re_)
        self._fill_preview_box(right_box, re_, thumb_path=(pth_thumbs.get_thumb_path(rk) if rk else None))
        if rk:
            self._preview_slots[rk] = (right_box, re_)
        preview.append(right_box)
        stack.add_named(preview, "card")

        # Hosszú nyomás: pontosan két művelet (Szétválasztás, Bezárás — nincs Újraindítás)
        ask = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(12),
            css_classes=["ds-card-body", "is-ask"],
            width_request=dp(self.PAIR_PREVIEW_W_DP),
            height_request=dp(self.PREVIEW_H_DP),
            valign=Gtk.Align.FILL,
        )
        ask_lbl = pth_ds.label("Osztott pár műveletei", ("ds-card-title",), xalign=0.5, wrap=True, ellipsize=False)
        ask_lbl.set_vexpand(True)
        ask_lbl.set_valign(Gtk.Align.END)
        ask.append(ask_lbl)
        btns = Gtk.Box(spacing=dp(8), halign=Gtk.Align.CENTER, vexpand=True, valign=Gtk.Align.START)
        btns.append(pth_ds.button("Szétválasztás", lambda ent=e: self._on_unpair(ent), kind="primary"))
        btns.append(pth_ds.button("Bezárás", lambda ent=e: self._on_close_entry(ent, card=card_ref()), kind="danger"))
        btns.append(pth_ds.button("Mégse", lambda: _show_side(stack_ref, "card")))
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
                _set_opacity(card_ref, max(0.25, 1.0 + dy / float(dp(220))))

        def on_end(_g, dx, dy):
            if dy < -dp(80) and abs(dy) > abs(dx):
                self._on_close_entry(e, card=card_ref())
            else:
                _set_opacity(card_ref, 1.0)
        drag.connect("drag-update", on_update)
        drag.connect("drag-end", on_end)
        preview.add_controller(drag)

        tap = Gtk.GestureClick()
        tap.connect("pressed", lambda *_: state.update(moved=False))
        tap.connect("released", lambda *_: (
            self._on_pick(e) if (not state["moved"] and _card_side_up(stack_ref)) else None
        ))
        preview.add_controller(tap)

        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda *_: (state.update(moved=True), _show_side(stack_ref, "ask")))
        preview.add_controller(lp)
        return card

    def _on_unpair(self, entry):
        pid = str((entry or {}).get("pair_id") or "").strip()
        if not pid:
            return
        pth_event_log.log_event("ui", "tap", "app_switcher", btn="unpair", pair_id=pid)
        self._load_gen += 1
        gen = self._load_gen
        cfg_snap = copy.deepcopy(self.app.settings_dict())

        def work():
            pth_pairs.unpair(pid, maximize_both=True)
            time.sleep(0.2)
            ram, entries = collect_switcher_snapshot(cfg_snap)
            ordered = pth_thumbs.sort_entries_mru(entries)
            if GLib is not None:
                GLib.idle_add(self._apply_populated, gen, ram, ordered)

        threading.Thread(target=work, daemon=True).start()

    def _build_card(self, e):
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        pal = pth_design.palette(theme)

        card = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(8),
            css_classes=["ds-card"] + (["is-active"] if e["active"] else []),
            width_request=dp(self.CARD_W_DP),
        )
        card_ref = card.weak_ref()

        # Felső kártya-fejléc: ikon + név + platform címke (Android/Linux/Web) + sarok X
        head = Gtk.Box(spacing=dp(10), valign=Gtk.Align.CENTER, css_classes=["ds-card-head"])
        head.append(self._resolve_icon_widget(e, 32))

        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(2), hexpand=True, valign=Gtk.Align.CENTER)
        title_row = Gtk.Box(spacing=dp(6), hexpand=True, valign=Gtk.Align.CENTER)
        if e["active"]:
            dot = Gtk.Box(css_classes=["ds-card-dot"], valign=Gtk.Align.CENTER)
            title_row.append(dot)
        t_lbl = pth_ds.label(e["title"], ("ds-card-title",), xalign=0.0)
        t_lbl.set_hexpand(True)
        title_row.append(t_lbl)
        txt.append(title_row)

        meta_row = Gtk.Box(spacing=dp(6), valign=Gtk.Align.CENTER)
        tag_lbl = pth_ds.label(entry_kind_label(e), ("ds-card-tag",), xalign=0.0, ellipsize=False)
        meta_row.append(tag_lbl)
        if e.get("loading"):
            meta_row.append(pth_ds.label("Betöltés…", ("ds-card-sub",), xalign=0.0, ellipsize=False))
        else:
            if "mem_mb" in e:
                mem = fmt_mem(e["mem_mb"], e.get("mem_approx", False))
            else:
                mem = fmt_mem(*app_memory(e["app_id"]))
            if mem:
                meta_row.append(pth_ds.label(mem, ("ds-card-sub",), xalign=0.0, ellipsize=False))
            elif e["active"]:
                meta_row.append(pth_ds.label("Előtérben", ("ds-card-sub",), xalign=0.0, ellipsize=False))
        txt.append(meta_row)
        head.append(txt)

        x_btn = Gtk.Button(css_classes=["ds-card-x"], valign=Gtk.Align.CENTER)
        x_btn.set_can_focus(False)
        x_ic = pth_ds.Icon("nav_close", size_dp=18)
        x_ic.set_color(pal["dim"])
        self._card_x_icons.append(x_ic)
        x_btn.set_child(x_ic.widget)
        x_btn.connect("clicked", lambda *_a, ent=e: self._on_close_entry(ent, card=card_ref()))
        head.append(x_btn)
        card.append(head)

        # Fekvő 16:9 előnézet (valódi pillanatkép vagy témázott ikon-tartalék) + hosszú nyomás újraindítás
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        stack_ref = stack.weak_ref()
        preview = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            css_classes=["ds-card-preview"],
            width_request=dp(self.PREVIEW_W_DP),
            height_request=dp(self.PREVIEW_H_DP),
        )
        preview.set_overflow(Gtk.Overflow.HIDDEN)
        key = pth_thumbs.entry_thumb_key(e)
        cached = None if e.get("loading") else (pth_thumbs.get_thumb_path(key) if key else None)
        self._fill_preview_box(preview, e, thumb_path=cached)
        if key and not e.get("loading"):
            self._preview_slots[key] = (preview, e)
        stack.add_named(preview, "card")

        kind, _arg = restart_plan(e["app_id"])
        ask = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(12),
            css_classes=["ds-card-body", "is-ask"],
            width_request=dp(self.PREVIEW_W_DP),
            height_request=dp(self.PREVIEW_H_DP),
            valign=Gtk.Align.FILL,
        )
        ask_lbl = pth_ds.label(
            "Újraindítod az appot?" if kind else "Ez az app innen nem indítható újra.",
            ("ds-card-title",), xalign=0.5, wrap=True, ellipsize=False,
        )
        ask_lbl.set_vexpand(True)
        ask_lbl.set_valign(Gtk.Align.END)
        ask.append(ask_lbl)
        btns = Gtk.Box(spacing=dp(8), halign=Gtk.Align.CENTER, vexpand=True, valign=Gtk.Align.START)
        if kind:
            btns.append(pth_ds.button("Újraindítás", lambda ent=e: self._restart(ent), kind="primary"))
        btns.append(pth_ds.button("Mégse", lambda: _show_side(stack_ref, "card")))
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
                _set_opacity(card_ref, max(0.25, 1.0 + dy / float(dp(220))))

        def on_end(_g, dx, dy):
            if dy < -dp(80) and abs(dy) > abs(dx):
                self._on_close_entry(e, card=card_ref())
            else:
                _set_opacity(card_ref, 1.0)
        drag.connect("drag-update", on_update)
        drag.connect("drag-end", on_end)
        preview.add_controller(drag)

        tap = Gtk.GestureClick()

        def on_tap_begin(*_):
            state["moved"] = False

        def on_tap(*_):
            if not state["moved"] and _card_side_up(stack_ref):
                self._on_pick(e)
        tap.connect("pressed", on_tap_begin)
        tap.connect("released", on_tap)
        preview.add_controller(tap)

        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda *_: (state.update(moved=True), _show_side(stack_ref, "ask")))
        preview.add_controller(lp)
        return card

    def _finish_closing(self, gen, cfg_snap, targets):
        """Háttérszálon a bezárás után: a kérdező app előjön, különben a kártyák frissülnek.
        A lassan záruló app kártyája marad, amíg az ablaka el nem tűnik."""
        def refresh():
            ram, entries = collect_switcher_snapshot(cfg_snap)
            ordered = pth_thumbs.sort_entries_mru(entries)

            def finish():
                # Nyitva marad, amíg van app; az utolsó után magától becsukódik
                if self.visible and gen == self._load_gen:
                    self._apply_populated(gen, ram, ordered)
                return False

            GLib.idle_add(finish)

        def show(windows):
            if gen == self._load_gen:
                self.app.nav.show_questions(windows)
            return False

        left, asks = pth_close.wait_closed(targets, CLOSE_WAIT_S)
        if not asks:
            refresh()
            if left:
                _left, asks = pth_close.wait_closed(left, SLOW_ASK_S, stop=lambda: not self.visible or gen != self._load_gen)
        if asks:
            GLib.idle_add(show, asks)

    def _close_all(self):
        cfg_snap = copy.deepcopy(self.app.settings_dict())
        pth_thumbs.clear_all()
        pth_event_log.log_event("ui", "tap", "app_switcher", btn="close_all", screen="app_switcher")
        splash = getattr(self.app, "android_splash", None)
        loading = splash.loading_entry() if (splash is not None and hasattr(splash, "loading_entry")) else None
        if loading is not None and hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.cancel_loading_app(loading)
        if hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.commit_home_underneath(reason="switcher_close_all")
        self._load_gen += 1
        gen = self._load_gen
        self._shown_windows = []
        self._shown_android_pkgs = set()
        card = self.plate.get_first_child()
        while card is not None:
            card.set_sensitive(False)
            card.add_css_class("is-closing")
            card = card.get_next_sibling()
        # Azonnal kikerül minden nyitott Android-app a közös futóállapotból (a háttérszál előtt)
        pre_pkgs = list(pth_android.get_open_packages())
        if loading is not None and loading.get("android_pkg"):
            lpkg = str(loading["android_pkg"]).strip()
            if lpkg and lpkg not in pre_pkgs:
                pre_pkgs.append(lpkg)
        hdr = getattr(self.app, "android_header", None)
        pre_tickets = {}
        for p in pre_pkgs:
            if hdr is not None and hasattr(hdr, "mark_closed"):
                hdr.mark_closed(p)
            t = pth_android.begin_close_app(p, keep_hidden=True)
            if t is not None:
                pre_tickets[p] = t

        def work():
            _ram, entries = collect_switcher_snapshot(cfg_snap)
            pth_pairs.clear_all(delete_thumbs=True)
            pth_pairs.request_splitter_detach(wait_s=0.35)
            for t in pre_tickets.values():
                pth_android.finish_close_app(t, keep_hidden=True, wait=False)
            for e in entries:
                pkg = str(e.get("android_pkg") or "").strip()
                if pkg:
                    if pkg not in pre_tickets:
                        pth_android.close_app(pkg, keep_hidden=True, wait=False)
                else:
                    pth_toplevels.close_window(e)
            time.sleep(0.2)
            self._finish_closing(gen, cfg_snap, [w for e in entries for w in entry_windows(e)])

        threading.Thread(target=work, daemon=True).start()

    def _restart(self, entry):
        """Hosszú nyomás → Újraindítás: Androidon csak a kiválasztott csomag force-stop +
        központi launch_android_app újraindítása; Linuxon bezárás és újraindítás a .desktop
        bejegyzésből, amint az ablak eltűnt."""
        kind, arg = restart_plan(entry.get("app_id"))
        here = os.path.dirname(os.path.abspath(__file__))
        if kind == "android":
            pkg = str(arg or entry.get("android_pkg") or "").strip()
            title = str(entry.get("title") or "").strip()
            if pkg and hasattr(self.app, "launch_android_app"):
                if hasattr(self.app, "nav") and self.app.nav is not None:
                    self.app.nav.activate_from_switcher(entry)
                self.close(notify_nav=False, immediate=True)

                def _relaunch():
                    self.app.launch_android_app(pkg, title=title, source="switcher")
                    return False

                def _restart_android_bg():
                    ok = False
                    try:
                        ok = bool(pth_android.close_app(pkg, keep_hidden=True))
                        if ok:
                            time.sleep(0.5)
                    except Exception:
                        ok = False
                    if ok and GLib is not None:
                        GLib.idle_add(_relaunch)
                    elif not ok and hasattr(self.app, "show_toast") and GLib is not None:
                        GLib.idle_add(lambda: (self.app.show_toast(f"Nem sikerült bezárni: {title or pkg}"), False)[1])

                threading.Thread(target=_restart_android_bg, daemon=True).start()
                return
            self.close()
            andr = os.path.join(here, "android.py")
            try:
                pth_settings.spawn_detached(
                    ["sh", "-c", 'python3 "$1" close-app "$2" && sleep 1 && python3 "$1" launch "$2"',
                     "pth-restart", andr, pkg or arg],
                )
            except OSError:
                pass
            return
        info = None
        cands = [arg] if arg.endswith(".desktop") else []
        cands += [arg + ".desktop", PROC_ALIASES.get(arg.lower(), arg) + ".desktop"]
        for cand in cands:
            try:
                info = Gio.DesktopAppInfo.new(cand)
            except Exception:
                info = None
            if info is not None:
                break
        if info is None:
            if hasattr(self.app, "show_toast"):
                self.app.show_toast("Ez az app innen nem indítható újra")
            return
        self.close(notify_nav=False, immediate=True)
        if hasattr(self.app, "launch_desktop_app"):
            self.app.launch_desktop_app(
                app_info=info,
                desktop_id=info.get_id() or arg,
                title=entry.get("title") or info.get_display_name() or arg,
                tile=entry.get("tile"),
                kind="webapp" if str(arg).lower().startswith("chrome-") else ("browser" if str(arg).lower() in ("chromium", "chromium-browser", "google-chrome") else "linux"),
                source="switcher",
                is_restart=True,
                restart_entry=dict(entry),
            )
            return
        pth_toplevels.close_window(entry)

        def do_launch():
            try:
                pth_settings.launch_desktop(info)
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
            loading=bool(entry.get("loading")),
        )
        # Töltődő app kártyája: új indítás nem történik, csak bezárjuk az Appváltót
        # (a close() visszahozza az indítóképet, vagy ha közben elkészült, magát az appot).
        if entry.get("loading"):
            self.close()
            return
        # Az éppen elöl futó app / pár kártyája: csak bezárja az Appváltót, nincs indítókép vagy villanás.
        if entry.get("active") and not entry.get("minimized"):
            self.close()
            return
        if entry.get("is_pair"):
            pid = str(entry.get("pair_id") or "").strip()
            if pid and hasattr(self.app, "nav") and self.app.nav is not None:
                self.app.nav.restore_pair_with_cover(pid, source="switcher")
            elif pid:
                threading.Thread(target=lambda p=pid: pth_pairs.restore_pair(p), daemon=True).start()
            self.close(notify_nav=False, immediate=True)
            return
        k = pth_thumbs.entry_thumb_key(entry)
        if k:
            pth_thumbs.record_mru(k)
        if hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.activate_from_switcher(entry)
        pkg = str(entry.get("android_pkg") or "").strip()
        if pkg and hasattr(self.app, "launch_android_app"):
            # Előbb a splash (takarás), utána az Appváltó bezárása -> nincs villanó kocka
            self.app.launch_android_app(pkg, title=entry.get("title") or "", source="switcher")
            self.close(notify_nav=False, immediate=True)
            return
        if pkg:
            def _switch():
                if not pth_android.activate_existing_window(pkg):
                    pth_android.launch_app(pkg)
                if hasattr(self.app, "android_header") and self.app.android_header is not None and GLib is not None:
                    GLib.idle_add(self.app.android_header.refresh)

            threading.Thread(target=_switch, daemon=True).start()
            self.close(notify_nav=False, immediate=True)
            return
        # Linux / böngésző: előbb aktiválás, majd zárás, hogy ne villanjon be a Kezdőlap
        pth_toplevels.activate_window(entry)
        self.close(notify_nav=False, immediate=True)

    def _on_close_entry(self, entry, card=None):
        if entry.get("is_pair"):
            pid = str(entry.get("pair_id") or "").strip()
            pth_event_log.log_event("ui", "tap", "app_switcher", btn="close_pair", pair_id=pid)
            anim_on = self.backdrop is not None and not self.backdrop.has_css_class("no-anim")
            if card is not None:
                card.set_sensitive(False)
                if anim_on:
                    card.add_css_class("is-closing")
                else:
                    card.set_opacity(0.0)
            if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
                pth_pairs.close_pair(pid)
                GLib.timeout_add(140, lambda: (self._populate() if self.visible else None, False)[1])
                return
            cfg_snap = copy.deepcopy(self.app.settings_dict())
            self._load_gen += 1
            gen = self._load_gen
            self._shown_windows = []
            t0 = time.monotonic()
            min_wait_s = (pth_design.MOTION["card_close"] / 1000.0) if (anim_on and card is not None) else 0.14
            if entry.get("active") and not entry.get("minimized") and hasattr(self.app, "nav") and self.app.nav is not None:
                self.app.nav.commit_home_underneath(reason="switcher_close_pair_front")

            def work_pair():
                pth_pairs.close_pair(pid)
                rem_s = min_wait_s - (time.monotonic() - t0)
                if rem_s > 0.01:
                    time.sleep(rem_s)
                self._finish_closing(gen, cfg_snap, entry_windows(entry))

            threading.Thread(target=work_pair, daemon=True).start()
            return
        pth_event_log.log_event(
            "ui", "tap", "app_switcher", btn="close_card", screen="app_switcher",
            app_id=entry.get("app_id"), pkg=entry.get("android_pkg") or "",
        )
        k = pth_thumbs.entry_thumb_key(entry)
        if k:
            pth_thumbs.delete_thumb(k)
            self._preview_slots.pop(k, None)
        pth_thumbs.delete_window_thumbs(entry, also_plain=False)
        anim_on = self.backdrop is not None and not self.backdrop.has_css_class("no-anim")
        if card is not None:
            card.set_sensitive(False)
            if anim_on:
                card.add_css_class("is-closing")
            else:
                card.set_opacity(0.0)
        if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
            pth_toplevels.close_window(entry)
            if hasattr(self.app, "nav") and self.app.nav is not None:
                self.app.nav.commit_home_underneath(reason="switcher_close")
            GLib.timeout_add(140, lambda: (self._populate() if self.visible else None, False)[1])
            return
        cfg_snap = copy.deepcopy(self.app.settings_dict())
        self._load_gen += 1
        gen = self._load_gen
        self._shown_windows = []
        t0 = time.monotonic()
        min_wait_s = (pth_design.MOTION["card_close"] / 1000.0) if (anim_on and card is not None) else 0.14
        if entry.get("loading") and hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.cancel_loading_app(entry)
        was_front = bool(entry.get("active") and not entry.get("minimized"))
        pkg_top = str(entry.get("android_pkg") or "").strip()
        hdr = getattr(self.app, "android_header", None)
        if pkg_top and hdr is not None and hasattr(hdr, "mark_closed"):
            hdr.mark_closed(pkg_top)
        close_ticket = pth_android.begin_close_app(pkg_top, keep_hidden=True) if pkg_top else None
        if pkg_top and hasattr(self, "_shown_android_pkgs"):
            self._shown_android_pkgs.discard(pkg_top)
        if was_front and hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.commit_home_underneath(reason="switcher_close_front")

        def work():
            if close_ticket is not None:
                pth_android.finish_close_app(close_ticket, keep_hidden=True, wait=False)
            elif entry.get("id") is not None or not entry.get("synthetic_loading"):
                pth_toplevels.close_window(entry)
            rem_s = min_wait_s - (time.monotonic() - t0)
            if rem_s > 0.01:
                time.sleep(rem_s)
            self._finish_closing(gen, cfg_snap, entry_windows(entry))

        threading.Thread(target=work, daemon=True).start()

    def apply_nav_align(self, align=None):
        """A tabletes Appváltó mindig teljes szélességű, az alsó sáv fölött, ha az látszik."""
        if self._layer_mode and self.win is not None and LS is not None:
            try:
                LS.set_margin(self.win, LS.Edge.BOTTOM, 0 if self._full else pth_ds.dp(pth_design.SIZE["wb_height"]))
            except Exception:
                pass

    def on_loading_finished(self, app_key=""):
        """Az Appváltó alatt elkészült vagy megszakadt a betöltés: frissítjük a kártyákat."""
        _ = app_key
        if not self.visible:
            return
        self._populate()

    def on_android_state_changed(self, open_pkgs):
        """Ha sikertelen bezárás után visszakerült egy Android-app nyitott Appváltó mellett, frissítjük."""
        if not self.visible:
            return
        shown = getattr(self, "_shown_android_pkgs", set())
        if any(p not in shown for p in (open_pkgs or ())):
            self._populate()

    def _clear_suspend_timer(self):
        tid = getattr(self, "_suspend_tid", 0)
        if tid and GLib is not None:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
            self._suspend_tid = 0

    # ---- az élő képből (switcher_flight.py)
    def open_from_live(self, live, wins, pair, osk_h=0):
        """Az ujj alatti kép a saját kártyájába simul. A kártyák adatai háttérszálon készülnek, addig a kép áll."""
        self.flight = flight = pth_flight.Flight(self, live, pth_bar_touch.boot_now(), pair, osk_h)
        cfg_snap = copy.deepcopy(self.app.settings_dict())

        def gather():
            ram, entries = collect_switcher_snapshot(cfg_snap, list_windows_fn=lambda: list(wins))
            return ram, pth_thumbs.sort_entries_mru(entries)
        flight.start(gather)

    def show_flight(self, flight, ram, entries):
        """Megvannak a kártyák: az ablak kijön, egyelőre csak a réteg képével."""
        self._before_open(None)
        self._load_gen += 1
        self._flight_entries = entries
        self.close_all.reset()
        self.backdrop.remove_css_class("is-open")
        self.backdrop.remove_css_class("is-closing")
        self.backdrop.add_css_class("is-waiting")
        self._apply_populated(self._load_gen, ram, entries)
        self.win.set_visible(True)
        self.win.present()
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()

    def flight_moves(self):
        self.backdrop.remove_css_class("is-waiting")
        self.backdrop.add_css_class("is-flying")

    def flight_over(self, fresh_after_s):
        """A kép a kártyán van (vagy félbeszakadt): a friss előnézetek csak most készülnek, hogy a mozgás sima legyen."""
        self.flight = None
        for name in ("is-waiting", "is-flying"):
            self.backdrop.remove_css_class(name)
        gen, entries = self._load_gen, self._flight_entries

        def _later():
            if gen == self._load_gen and self.visible:
                threading.Thread(target=self._tidy_thumbs, args=(gen, entries), daemon=True).start()
            return False
        GLib.timeout_add(int(fresh_after_s * 1000), _later)

    def flight_failed(self, flight):
        """Nem készült el időben, vagy közben más jött: ha az Appváltó még kell, mozgás nélkül nyílik."""
        if self.flight is not flight:
            return
        self.flight = None
        flight.state = "over"
        wanted = self.app.nav.state.switcher_open
        flight.live.abort()
        if wanted and not self.visible:
            self.open(notify_nav=False)

    def card_count(self):
        return sum(1 for _ in self.plate)

    def _over_fullscreen(self):
        """Teljes képernyős app fölött az alsó sáv nem látszik: az Appváltó a helyét is kitölti."""
        wins = self.app.nav._current_windows() if getattr(self.app, "nav", None) is not None else ()
        return any(w.get("fullscreen") and not w.get("minimized") for w in wins or ())

    def _before_open(self, notify_nav):
        self._anim_gen += 1
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self._clear_suspend_timer()
        if notify_nav and hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.on_switcher_open()
        self.set_theme(self.app.current_ds_theme())
        self.set_animations(bool((self.app.settings_dict().get("display") or {}).get("animations", True)))
        self._full = self._layer_mode and self._over_fullscreen()
        self.apply_nav_align()
        self.visible = True
        self._had_cards = False
        self._shown_windows = []
        self._activated_once = False

    def open(self, wins_snapshot=None, notify_nav=True):
        self._before_open(notify_nav)
        self._populate(wins_snapshot=wins_snapshot)
        self.backdrop.remove_css_class("is-closing")
        self.backdrop.remove_css_class("is-open")
        if not self._layer_mode:
            size = os.environ.get("PTH_SIZE")
            if size and "x" in size:
                w, h = (int(v) for v in size.split("x"))
                self.win.set_default_size(w, h)
            else:
                self.win.maximize()
        self.win.set_visible(True)
        self.win.present()
        self.backdrop.add_css_class("is-open")
        # Ha éppen indítókép látszik, csak AZUTÁN rejtjük el, hogy az Appváltó kirajzolódott
        # (nincs Kezdőlap-átvillanás, és az indítás zavartalanul megy tovább!).
        splash = getattr(self.app, "android_splash", None)
        if splash is not None and hasattr(splash, "suspend_overlay") and splash.is_active():
            gen = self._anim_gen

            def _do_suspend():
                self._suspend_tid = 0
                if gen == self._anim_gen and self.visible:
                    splash.suspend_overlay()
                return False

            if GLib is not None:
                self._suspend_tid = GLib.timeout_add(24, _do_suspend)
            else:
                splash.suspend_overlay()
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()

    def close(self, notify_nav=True, immediate=False):
        was_vis = self.visible
        if self.flight is not None and was_vis:
            self.flight.land()
        self.visible = False
        self._anim_gen += 1
        gen = self._anim_gen
        self._clear_suspend_timer()
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        # Ha még mindig folyik egy indítás, előbb hozzuk vissza az indítóképet,
        # majd rejtsük el az Appváltót (nincs Kezdőlap-átvillanás!).
        resumed_splash = False
        splash = getattr(self.app, "android_splash", None)
        if notify_nav and was_vis and splash is not None and hasattr(splash, "resume_overlay"):
            resumed_splash = bool(splash.resume_overlay())
        self.backdrop.remove_css_class("is-open")
        if notify_nav and was_vis and hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.on_switcher_close()
        if hasattr(self.app, "sync_nav_state"):
            self.app.sync_nav_state()
        if self.win is None:
            return
        if immediate or not was_vis or self.backdrop.has_css_class("no-anim") or resumed_splash:
            self.backdrop.remove_css_class("is-closing")
            if resumed_splash and GLib is not None and not immediate:
                def _hide_after_splash():
                    self._close_tid = 0
                    if gen == self._anim_gen and not self.visible and self.win is not None:
                        self.win.set_visible(False)
                    return False

                self._close_tid = GLib.timeout_add(24, _hide_after_splash)
            else:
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
