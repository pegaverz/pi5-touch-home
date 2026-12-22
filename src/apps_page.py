#!/usr/bin/env python3
"""Pi5 Touch Home – Összes app képernyő (v0.3 dizájnrendszer).

Teljes képernyős, elmosott háttérkép-alapú alkalmazásrács beépített magyar
kereséssel (ékezet nélkül is), Mind / Linux / Android / Web szűrővel, magyar
ábécérenddel, azonnali láthatóság-váltás alapú szűréssel (60 FPS gépelés),
indítási visszajelzéssel (.launching / .launch-err), és hosszú nyomás menüvel
(Kezdőlapra tűzés / eltávolítás).

GTK nélkül is importálható tiszta függvényei: fold_hungarian, hungarian_sort_key,
classify_app, extract_webapp_url, app_matches_filter.
"""
import os
import re
import threading
import unicodedata

import android as pth_android
import app_filter as pth_app_filter
import design as pth_design
import event_log as pth_event_log
import navigation as pth_navigation
import running_apps as pth_running_apps
import settings as pth_settings

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango
    import ds as pth_ds
    import perf as pth_perf
except Exception:  # pragma: no cover - unit tesztek GTK / resource nélkül
    Gtk = None
    GLib = None
    Gio = None
    Gdk = None
    Pango = None
    pth_ds = None
    pth_perf = None

APP_FILTERS = (
    ("all", "Mind"),
    ("linux", "Linux"),
    ("android", "Android"),
    ("web", "Web"),
)

# Hivatalos magyar ábécé szerinti két- és háromjegyű betűk + egyjegyű sorrend
_HU_MULTI = (
    ("dzs", 7),
    ("cs", 4),
    ("dz", 6),
    ("gy", 11),
    ("ly", 17),
    ("ny", 20),
    ("sz", 27),
    ("ty", 29),
    ("zs", 37),
)
_HU_SINGLE = {
    "a": (1, 0), "á": (1, 1),
    "b": (2, 0), "c": (3, 0), "d": (5, 0),
    "e": (8, 0), "é": (8, 1),
    "f": (9, 0), "g": (10, 0), "h": (12, 0),
    "i": (13, 0), "í": (13, 1),
    "j": (14, 0), "k": (15, 0), "l": (16, 0),
    "m": (18, 0), "n": (19, 0),
    "o": (21, 0), "ó": (21, 1),
    "ö": (22, 0), "ő": (22, 1),
    "p": (23, 0), "q": (24, 0), "r": (25, 0),
    "s": (26, 0), "t": (28, 0),
    "u": (30, 0), "ú": (30, 1),
    "ü": (31, 0), "ű": (31, 1),
    "v": (32, 0), "w": (33, 0), "x": (34, 0),
    "y": (35, 0), "z": (36, 0),
}

_APP_FLAG_RE = re.compile(r"--app=([^\s\"']+)")
_VOWELS = set("aáeéiíoóöőuúüűAÁEÉIÍOÓÖŐUÚÜŰ")
_DIGRAPHS_3 = ("dzs",)
_DIGRAPHS_2 = ("cs", "dz", "gy", "ly", "ny", "sz", "ty", "zs")
_HU_COMPOUND_PARTS = (
    "dokumentum", "rendszer", "képernyő", "beállítás", "megjelenítő",
    "szerkesztő", "árfolyam", "bevásárló", "alkalmazás", "számológép",
    "hangszer", "szöveg", "figyelő", "lejátszó", "böngésző", "kapcsolat",
    "megosztás", "útmutató", "emlékeztető", "időzítő", "kezelő", "olvasó",
    "mérő", "lista", "főző",
)


def _tokenize_hu_letters(word):
    """Magyar szó felbontása betűegységekre (a két-/háromjegyűeket nem vágja ketté)."""
    units = []
    i = 0
    low = word.lower()
    n = len(word)
    while i < n:
        hit = False
        for d in _DIGRAPHS_3 + _DIGRAPHS_2:
            if low.startswith(d, i):
                units.append(word[i:i + len(d)])
                i += len(d)
                hit = True
                break
        if not hit:
            units.append(word[i])
            i += 1
    return units


def split_hungarian_syllables(word):
    """Helyes magyar szótagolás (többtagú hosszú szavakhoz)."""
    units = _tokenize_hu_letters(word)
    vowel_idx = [i for i, u in enumerate(units) if u in _VOWELS]
    if len(vowel_idx) < 2:
        return [word]
    breaks = []
    for k in range(len(vowel_idx) - 1):
        v1 = vowel_idx[k]
        v2 = vowel_idx[k + 1]
        c_count = v2 - v1 - 1
        # A két magánhangzó közötti utolsó mássalhangzó a következő szótaghoz tartozik
        b = v2 if c_count == 0 else v2 - 1
        breaks.append(b)
    parts = []
    prev = 0
    for b in breaks:
        parts.append("".join(units[prev:b]))
        prev = b
    parts.append("".join(units[prev:]))
    return parts


def _split_long_hu_word(word, max_line_chars=14):
    """Hosszú, szóköz nélküli magyar szó elválasztása összetétel- vagy szótaghatáron."""
    low = word.lower()
    n = len(word)
    # 1. Kötőjel esetén annál törjük
    if "-" in word:
        idx = word.find("-", 2)
        if 2 <= idx < n - 2:
            return word[:idx + 1] + "\n" + word[idx + 1:]

    # 2. Összetett magyar előtag / utótag határ keresése
    compound_splits = set()
    for part in _HU_COMPOUND_PARTS:
        start = 0
        while True:
            pos = low.find(part, start)
            if pos < 0:
                break
            if pos >= 3:
                compound_splits.add(pos)
            end = pos + len(part)
            if 3 <= end <= n - 3:
                compound_splits.add(end)
            start = pos + 1

    # 3. Magyar szótaghatárok (mindig érvényes tartalék)
    syl_splits = set()
    syls = split_hungarian_syllables(word)
    acc = 0
    for s in syls[:-1]:
        acc += len(s)
        if 3 <= acc <= n - 3:
            syl_splits.add(acc)

    cand_splits = compound_splits | syl_splits
    if not cand_splits:
        return word

    def score(pos):
        l1 = pos + 1  # kötőjellel együtt
        l2 = n - pos
        over = max(0, l1 - max_line_chars) + max(0, l2 - max_line_chars)
        return (over, 0 if pos in compound_splits else 1, abs(pos - n / 2.0))

    best = min(cand_splits, key=score)
    return f"{word[:best]}-\n{word[best:]}"


def format_app_label(name, max_line_chars=13):
    """Két soros magyar app-címke: csak szó-, kötőjel- vagy helyes szótaghatáron tör.

    Visszaadja a `(megjelenítendő_szöveg, szoros_betű_bool)` párt.
    """
    s = " ".join(str(name or "").split())
    if not s:
        return "", False
    if len(s) <= max_line_chars:
        return s, False

    words = s.split(" ")
    if len(words) >= 2:
        # Legkiegyensúlyozottabb szóközös törés két sorba
        best = None
        for i in range(1, len(words)):
            a = " ".join(words[:i])
            b = " ".join(words[i:])
            if len(words) == 2 and len(b) > max_line_chars and len(a) <= 4:
                # Ha a második szó maga túl hosszú (pl. 'Új képmegjelenítő'), törjük ha kell
                pass
            over = max(0, len(a) - max_line_chars) + max(0, len(b) - max_line_chars)
            cand = (over, abs(len(a) - len(b)), a, b)
            if best is None or cand[:2] < best[:2]:
                best = cand
        _ov, _diff, a, b = best
        out = f"{a}\n{b}"
        tight = max(len(a), len(b)) > max_line_chars
        return out, tight

    out = _split_long_hu_word(s, max_line_chars=max_line_chars)
    lines = out.splitlines()
    tight = bool(lines) and max(len(ln) for ln in lines) > max_line_chars
    return out, tight


def fold_hungarian(text):
    """Kisbetűs, ékezetmentes alak kereséshez (pl. „Időjárás” → „idojaras”)."""
    s = unicodedata.normalize("NFD", str(text or "").strip().lower())
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def hungarian_sort_key(text):
    """Magyar ábécérend rendezőkulcsa (Á, É, Ö, Ő, Ü, Ű és kétjegyű betűk helyesen)."""
    s = unicodedata.normalize("NFC", str(text or "").strip()).lower()
    prim = []
    sec = []
    i = 0
    n = len(s)
    while i < n:
        matched = False
        for dig, rank in _HU_MULTI:
            if s.startswith(dig, i):
                prim.append(rank)
                sec.append(0)
                i += len(dig)
                matched = True
                break
        if matched:
            continue
        ch = s[i]
        if ch in _HU_SINGLE:
            r, s_rk = _HU_SINGLE[ch]
            prim.append(r)
            sec.append(s_rk)
        elif ch.isalnum():
            prim.append(ord(ch) + 100)
            sec.append(0)
        elif ch.isspace():
            prim.append(0)
            sec.append(0)
        else:
            prim.append(0)
            sec.append(1)
        i += 1
    return (tuple(prim), tuple(sec), s)


def classify_app(desktop_id, commandline="", filename=""):
    """Megbízható app-kategória a Gio.AppInfo adatai alapján: android | web | linux."""
    lid = str(desktop_id or "").strip().lower()
    cmd = str(commandline or "").strip().lower()
    if lid.startswith("waydroid."):
        return "android"
    if lid.startswith("chrome-") or lid.startswith("webapp_") or "--app=" in cmd or "--app-id=" in cmd:
        return "web"
    return "linux"


def extract_webapp_url(commandline):
    m = _APP_FLAG_RE.search(str(commandline or ""))
    return m.group(1) if m else ""


def app_display_name(app_info):
    """Megjelenített alkalmazásnév (az Android Beállítások neve 'Android beállítások')."""
    aid = app_info.get_id() or ""
    raw = app_info.get_display_name() or aid
    if aid.startswith("waydroid.") and aid.count(".") > 1:
        pkg = aid[len("waydroid."):].removesuffix(".desktop")
        return pth_android.display_name_for(pkg, raw)
    return raw


def app_matches_filter(item_cat, item_hay, active_filter, query):
    """Eldönti, hogy egy alkalmazás beletartozik-e az aktív szűrőbe és keresésbe."""
    if active_filter and active_filter != "all" and item_cat != active_filter:
        return False
    q = fold_hungarian(query)
    if not q:
        return True
    toks = [t for t in q.split() if t]
    return all(t in item_hay for t in toks)


# ------------------------------------------------------------ teszt / demó segéd
class _DemoAppInfo:
    """Csak PTH_TEST + PTH_DEMO_APPS_N esetén használt álszolgáltató sok app teszthez."""

    def __init__(self, aid, name, cmd="", url=""):
        self._id = aid
        self._name = name
        self._cmd = f"chromium --app={url}" if url else cmd

    def get_id(self):
        return self._id

    def get_display_name(self):
        return self._name

    def get_commandline(self):
        return self._cmd

    def get_icon(self):
        return None

    def get_categories(self):
        return ""

    def get_filename(self):
        return ""

    def launch(self, _files, _ctx):
        return True


_DEMO_EXTRA_APPS = (
    ("demo_web_weather.desktop", "Időjárás", "", "https://www.idokep.hu"),
    ("demo_web_calendar.desktop", "Google Naptár", "", "https://calendar.google.com"),
    ("demo_web_maps.desktop", "Google Térkép", "", "https://maps.google.com"),
    ("demo_web_music.desktop", "YouTube Music", "", "https://music.youtube.com"),
    ("demo_web_notes.desktop", "Jegyzettömb", "", "https://keep.google.com"),
    ("demo_web_radio.desktop", "Rádió", "", "https://radio.garden"),
    ("demo_web_news.desktop", "Hírek", "", "https://telex.hu"),
    ("demo_web_recipes.desktop", "Receptek", "", "https://www.nosalty.hu"),
    ("demo_web_youtube.desktop", "YouTube", "", "https://www.youtube.com"),
    ("chrome-homeassistant.desktop", "Otthon vezérlő", "", "http://homeassistant.local:8123"),
    ("waydroid.com.android.chrome.desktop", "Android Böngésző", "waydroid app launch com.android.chrome", ""),
    ("waydroid.com.xiaomi.smarthome.desktop", "Xiaomi Home", "waydroid app launch com.xiaomi.smarthome", ""),
    ("waydroid.com.spotify.music.desktop", "Spotify", "waydroid app launch com.spotify.music", ""),
    ("waydroid.com.google.android.deskclock.desktop", "Óra", "waydroid app launch com.google.android.deskclock", ""),
    ("waydroid.com.whatsapp.desktop", "Üzenetek", "waydroid app launch com.whatsapp", ""),
    ("chrome-arfolyam.desktop", "Árfolyamfigyelő", "", "https://arfolyam.example.hu"),
    ("demo_lin_alarm.desktop", "Ébresztőóra", "alarm", ""),
    ("chrome-jegyzetek.desktop", "Családi jegyzetek", "", "https://jegyzet.example.hu"),
    ("demo_lin_ora.desktop", "Konyhai mérleg", "scale", ""),
    ("chrome-etlap.desktop", "Őszi menüterv", "", "https://etlap.example.hu"),
    ("chrome-otlet.desktop", "Ötletfüzet", "", "https://otlet.example.hu"),
    ("demo_lin_urlap.desktop", "Űrlapok", "forms", ""),
    ("demo_lin_ujsag.desktop", "Újságolvasó", "reader", ""),
    ("chrome-receptbazis.desktop", "Szakácskönyv", "", "https://receptbazis.example.hu"),
    ("demo_lin_szam.desktop", "Számológép pro", "calc", ""),
    ("demo_lin_video.desktop", "Videólejátszó", "vlc", ""),
    ("demo_lin_zene.desktop", "Zenelejátszó", "music", ""),
    ("demo_lin_kamera.desktop", "Kamera nézet", "cam", ""),
    ("chrome-bevasarlas.desktop", "Bevásárlólista", "", "https://bevasarlas.example.hu"),
    ("demo_lin_naptar.desktop", "Heti beosztás", "sched", ""),
    ("demo_lin_ido.desktop", "Kávés időzítő", "coffee", ""),
    ("chrome-fotoalbum.desktop", "Fotóalbum", "", "https://fotoalbum.example.hu"),
    ("demo_lin_radi.desktop", "Konyhai Rádió+", "radiop", ""),
    ("chrome-suto.desktop", "Sütő útmutató", "", "https://suto.example.hu"),
    ("demo_lin_gaz.desktop", "Energiamérő", "energy", ""),
)


class AppsPage:
    """Az Összes app oldal felépítése, élő szűrése, indítása és szinkronja."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.dirty = True
        self._sig = None
        self._gen = 0
        self._items = []          # [{child, btn, cat, hay, name, app}]
        self._filter = "all"
        self._query = ""
        self._filter_btns = {}
        self._total_count = 0
        self._desk_sync_src = 0
        self._build()
        self._connect_monitors()

    def _build(self):
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        self.widget = Gtk.Overlay(
            css_classes=["ds", "ds-apps", f"ds-{theme}"],
            hexpand=True,
            vexpand=True,
        )
        self.wp_view = pth_ds.WallpaperView(use_blur=True)
        self.widget.set_child(self.wp_view.widget)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        self.widget.add_overlay(root)

        # 1. Egysoros, kiegyensúlyozott vezérlősáv: cím + szűrők + (opcionális számláló) + kerekített keresőmező
        head = Gtk.Box(spacing=dp(12), css_classes=["ds-apps-head"], valign=Gtk.Align.CENTER)
        head.append(pth_ds.label("Összes app", ("ds-apps-title",), ellipsize=False))

        fbox = Gtk.Box(spacing=dp(3), css_classes=["ds-apps-filter"], valign=Gtk.Align.CENTER)
        for key, lbl in APP_FILTERS:
            b = Gtk.Button(css_classes=["ds-apps-filter-btn"])
            b.set_child(pth_ds.label(lbl, xalign=0.5, ellipsize=False))
            b.connect("clicked", lambda _b, k=key: self.set_filter(k))
            self._filter_btns[key] = b
            fbox.append(b)
        head.append(fbox)

        self.status_lbl = Gtk.Label(
            label="",
            css_classes=["ds-apps-status"],
            xalign=1.0,
            hexpand=True,
            valign=Gtk.Align.CENTER,
            ellipsize=Pango.EllipsizeMode.END,
        )
        head.append(self.status_lbl)

        self.search_entry = Gtk.SearchEntry(
            css_classes=["ds-apps-search"],
            placeholder_text="App keresése…",
            width_request=dp(280),
            hexpand=False,
            halign=Gtk.Align.END,
            valign=Gtk.Align.CENTER,
        )
        # A GTK4 Gtk.SearchEntry belső Gtk.Text eleme alapból szűk char-szélességet használ:
        # beállítjuk, hogy a helyőrző szöveg se 720p-n, se 1080p-n ne csonkuljon „...”–ra.
        ch = self.search_entry.get_first_child()
        while ch is not None:
            if isinstance(ch, Gtk.Text):
                ch.set_width_chars(17)
                ch.set_hexpand(True)
            ch = ch.get_next_sibling()
        if hasattr(self.search_entry, "set_search_delay"):
            self.search_entry.set_search_delay(0)
        self.search_entry.connect("changed", self._on_search_changed)
        # Megnyitáskor NE kapjon automatikus fókuszt: csak valódi koppintásra jöjjön fel a billentyűzet
        pth_ds.tap_only_entry(self.search_entry, on_tap_osk=self._set_search_osk)
        head.append(self.search_entry)
        root.append(head)
        self._paint_filter_buttons()

        # 2. Görgethető, sűrű (7–8 oszlopos) rács + barátságos üres állapot
        grid_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-apps-grid"],
                            vexpand=True)
        self.flow = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=7,
            max_children_per_line=8,
            row_spacing=dp(2),
            column_spacing=dp(6),
            homogeneous=True,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
        )
        grid_wrap.append(self.flow)

        self.empty_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(8),
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            margin_top=dp(36),
            css_classes=["ds-apps-empty"],
        )
        self.empty_title = pth_ds.label("Nincs találat", ("ds-value-big",), xalign=0.5,
                                        halign=Gtk.Align.CENTER, ellipsize=False)
        self.empty_sub = pth_ds.label(
            "Próbálj más keresőszót (ékezet nélkül is) vagy válassz másik szűrőt.",
            ("ds-apps-status",), xalign=0.5, halign=Gtk.Align.CENTER, ellipsize=False,
        )
        self.empty_reset = pth_ds.button("Szűrők törlése", self.reset_filters, kind="primary",
                                         halign=Gtk.Align.CENTER)
        self.empty_box.append(self.empty_title)
        self.empty_box.append(self.empty_sub)
        self.empty_box.append(self.empty_reset)
        self.empty_box.set_visible(False)
        grid_wrap.append(self.empty_box)

        self.scroll = Gtk.ScrolledWindow(
            vexpand=True,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=False,
        )
        self.scroll.set_kinetic_scrolling(True)
        self.scroll.set_overlay_scrolling(True)
        self.scroll.set_child(grid_wrap)
        root.append(self.scroll)

    def _sync_webapps_async(self):
        def work():
            if self.m.sync_webapps():
                def on_done():
                    self.dirty = True
                    if self.app.stack.get_visible_child_name() == "apps":
                        self.refresh()
                    return False
                GLib.idle_add(on_done)

        threading.Thread(target=work, daemon=True).start()

    def _connect_monitors(self):
        self.app_monitor = Gio.AppInfoMonitor.get()
        self.app_monitor.connect("changed", self._on_app_monitor_changed)
        GLib.timeout_add_seconds(2, lambda: (self._sync_webapps_async(), False)[1])
        GLib.timeout_add_seconds(3, self._bg_refresh)
        self.desk_mons = []
        dirs = (self.m.webapp_desktop_dirs() if hasattr(self.m, "webapp_desktop_dirs")
                else [self.m.desktop_dir()])
        self._android_icon_mon = None
        for d in dirs:
            try:
                mon = Gio.File.new_for_path(d).monitor_directory(Gio.FileMonitorFlags.NONE, None)
                mon.connect("changed", self._on_desktop_dir_changed)
                self.desk_mons.append(mon)
            except Exception:
                pass
        self._watch_android_icons()

    def _watch_android_icons(self):
        if self._android_icon_mon is not None:
            return
        ic_dir = os.path.join(pth_android._user_home(), ".local/share/waydroid/data/icons")
        if not os.path.isdir(ic_dir):
            return
        try:
            mon = Gio.File.new_for_path(ic_dir).monitor_directory(Gio.FileMonitorFlags.NONE, None)
            mon.connect("changed", self._on_android_icons_changed)
            self._android_icon_mon = mon
        except Exception:
            pass

    def _on_android_icons_changed(self, *_):
        self.dirty = True
        if self._desk_sync_src:
            GLib.source_remove(self._desk_sync_src)

        def fire():
            self._desk_sync_src = 0
            if getattr(self.app, "tiles_mgr", None) is not None and hasattr(self.app.tiles_mgr, "refresh_android_tile_states"):
                self.app.tiles_mgr.refresh_android_tile_states()
            if self.app.stack.get_visible_child_name() == "apps":
                self.refresh()
            return False

        self._desk_sync_src = GLib.timeout_add(600, fire)

    def _on_desktop_dir_changed(self, *_):
        self.dirty = True
        self._watch_android_icons()
        if self._desk_sync_src:
            GLib.source_remove(self._desk_sync_src)

        def fire():
            self._desk_sync_src = 0
            if self.app.stack.get_visible_child_name() == "apps":
                self.refresh()
            self._sync_webapps_async()
            return False

        self._desk_sync_src = GLib.timeout_add(800, fire)

    def _bg_refresh(self):
        if self.dirty:
            self.refresh()
        return False

    def _on_app_monitor_changed(self, *_):
        self.dirty = True
        if self.app.stack.get_visible_child_name() == "apps":
            GLib.timeout_add_seconds(1, self._bg_refresh)

    def _set_search_osk(self, visible):
        if not os.environ.get("PTH_TEST"):
            self.m.set_osk_visible(bool(visible))

    def get_scroll_y(self):
        adj = self.scroll.get_vadjustment() if getattr(self, "scroll", None) is not None else None
        return float(adj.get_value()) if adj is not None else 0.0

    def restore_scroll_y(self, y):
        adj = self.scroll.get_vadjustment() if getattr(self, "scroll", None) is not None else None
        if adj is None:
            return
        val = max(float(adj.get_lower()), float(y or 0.0))
        adj.set_value(val)

        def _apply_after_layout():
            a = self.scroll.get_vadjustment()
            if a is not None:
                hi = max(float(a.get_lower()), float(a.get_upper()) - float(a.get_page_size()))
                a.set_value(min(val, hi) if hi > a.get_lower() else val)
            return False

        GLib.idle_add(_apply_after_layout)

    def set_theme(self, ds_theme):
        for t in ("light", "dark"):
            pth_ds.set_class(self.widget, f"ds-{t}", t == ds_theme)

    def set_surfaces(self, sharp, blur, ds_theme):
        self.set_theme(ds_theme)
        self.wp_view.set_surfaces(sharp, blur, ds_theme)

    def set_alarm(self, on):
        self.wp_view.set_alarm(on)

    def _paint_filter_buttons(self):
        for key, btn in self._filter_btns.items():
            pth_ds.set_class(btn, "is-sel", key == self._filter)

    def set_filter(self, key):
        if key not in self._filter_btns:
            return
        pth_ds.disarm_entry(self.search_entry)
        self._set_search_osk(False)
        pth_event_log.log_event("ui", "tap", "apps_page", btn=f"filter_{key}", screen="apps")
        self._filter = key
        self._paint_filter_buttons()
        self._apply_filter()

    def reset_filters(self):
        self._filter = "all"
        self._paint_filter_buttons()
        if self.search_entry.get_text():
            self.search_entry.set_text("")
        else:
            self._apply_filter()

    def _on_search_changed(self, entry):
        self._query = entry.get_text() or ""
        t0 = pth_perf.time.perf_counter() if (pth_perf and (pth_perf.ENABLED or pth_perf.BENCH)) else 0.0
        self._apply_filter()
        if t0:
            pth_perf.mark("apps_search_filter", (pth_perf.time.perf_counter() - t0) * 1000.0, self._query)

    def on_show(self, preserve_scroll=False, scroll_y=None):
        pth_ds.disarm_entry(self.search_entry)
        self._set_search_osk(False)
        if not os.environ.get("PTH_TEST"):
            self._sync_webapps_async()
            self._watch_android_icons()
        if not preserve_scroll and not (
            os.environ.get("PTH_TEST")
            and (os.environ.get("PTH_DEMO_APPS_FILTER") or os.environ.get("PTH_DEMO_APPS_QUERY") is not None)
        ):
            # Minden új megnyitáskor tiszta állapotból, felülről induljon
            self._filter = "all"
            self._query = ""
            self._paint_filter_buttons()
            if self.search_entry.get_text():
                self.search_entry.set_text("")
        if self.dirty:
            self.refresh()
        elif not preserve_scroll:
            self._apply_filter()
        if os.environ.get("PTH_TEST"):
            flt = os.environ.get("PTH_DEMO_APPS_FILTER")
            if flt in self._filter_btns and flt != self._filter:
                self.set_filter(flt)
            q = os.environ.get("PTH_DEMO_APPS_QUERY")
            if q is not None and self.search_entry.get_text() != q:
                self.search_entry.set_text(q)
        self.search_entry.set_visible(True)
        if hasattr(self.app, "_poll_running_apps"):
            self.app._poll_running_apps()
        if preserve_scroll:
            if scroll_y is not None:
                self.restore_scroll_y(scroll_y)
        else:
            adj = self.scroll.get_vadjustment()
            if adj is not None:
                adj.set_value(adj.get_lower())

    def on_leave(self):
        pth_ds.disarm_entry(self.search_entry)
        self.m.set_osk_visible(False)

    def _collect_apps(self):
        cfg = self.m.SETTINGS
        if not os.environ.get("PTH_TEST") and pth_android.is_installed():
            pth_android.ensure_core_desktops()
        apps = [a for a in Gio.AppInfo.get_all()
                if pth_app_filter.should_show_app_info(a, cfg)]
        if os.environ.get("PTH_TEST") and os.environ.get("PTH_DEMO_APPS_N"):
            want_n = max(1, int(os.environ["PTH_DEMO_APPS_N"]))
            if want_n <= len(apps):
                apps = apps[:want_n]
            else:
                have = {a.get_id() for a in apps}
                for aid, nm, cmd, url in _DEMO_EXTRA_APPS:
                    if len(apps) >= want_n:
                        break
                    if aid not in have:
                        apps.append(_DemoAppInfo(aid, nm, cmd=cmd, url=url))
                        have.add(aid)
        apps.sort(key=lambda a: hungarian_sort_key(app_display_name(a)))
        return apps

    def _tile_cfg_for_app(self, app_info, cat):
        aid = app_info.get_id() or ""
        name = app_display_name(app_info)
        cmd = app_info.get_commandline() if hasattr(app_info, "get_commandline") else ""
        cfg = self.m.SETTINGS
        manual_icon = ""
        for t in cfg.get("tiles", []):
            if t.get("type") == "app" and t.get("desktop_id") == aid:
                manual_icon = pth_settings.clean_tile_icon(t.get("icon"))
                break
            if cat == "android" and t.get("type") == "android" and aid == f"waydroid.{t.get('package', '')}.desktop":
                manual_icon = pth_settings.clean_tile_icon(t.get("icon"))
                break
        if cat == "android":
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            out = {"id": aid, "name": name, "type": "android", "package": pkg}
        elif cat == "web":
            url = extract_webapp_url(cmd)
            for t in cfg.get("tiles", []):
                if t.get("type") in ("webapp", "browser") and url and pth_settings.resolve_tile_url(t, cfg) == url:
                    manual_icon = manual_icon or pth_settings.clean_tile_icon(t.get("icon"))
                    break
            icon_path = ""
            if hasattr(app_info, "get_icon") and hasattr(self.app, "tiles_mgr"):
                icon_path = self.app.tiles_mgr._resolve_gicon_file(app_info.get_icon()) or ""
            out = {"id": aid, "name": name, "type": "webapp", "url": url,
                   "desktop_id": aid, "icon_path": icon_path}
        else:
            if any(b in aid.lower() for b in ("chromium", "chrome", "firefox")):
                out = {"id": aid, "name": name, "type": "browser", "desktop_id": aid}
            else:
                out = {"id": aid, "name": name, "type": "app", "desktop_id": aid}
        if manual_icon:
            out["icon"] = manual_icon
        return out

    def _app_sig_item(self, a):
        aid = a.get_id() or ""
        ic_sig = ""
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            ic_p = pth_android.resolve_app_icon_path(pkg) or ""
            if ic_p:
                try:
                    ic_sig = f"{ic_p}:{os.stat(ic_p).st_mtime_ns}"
                except OSError:
                    ic_sig = ic_p
        return (aid, app_display_name(a), ic_sig)

    def refresh(self):
        self.dirty = False
        apps = self._collect_apps()
        sig = [self._app_sig_item(a) for a in apps]
        if sig == self._sig:
            self._apply_filter()
            return
        self._sig = sig
        self._gen += 1
        gen = self._gen
        self._items = []
        self._total_count = len(apps)
        self.m.clear(self.flow)
        self._update_status_text(len(apps), len(apps))

        dp = pth_ds.dp
        S = pth_design.SIZE
        icon_dp = S["apps_icon"]
        dot_px = dp(S["dock_dot"])
        pos = {"i": 0}

        def add_batch():
            if gen != self._gen:
                return False
            end = min(len(apps), pos["i"] + 12)
            for idx in range(pos["i"], end):
                a = apps[idx]
                aid = a.get_id() or ""
                cmd = a.get_commandline() if hasattr(a, "get_commandline") else ""
                fn = a.get_filename() if hasattr(a, "get_filename") else ""
                cat = classify_app(aid, cmd, fn)
                raw_name = a.get_display_name() or aid
                disp = app_display_name(a)

                b = Gtk.Button(
                    css_classes=["ds-apps-tile"],
                    width_request=dp(140),
                    height_request=dp(112),
                )
                box = Gtk.Box(
                    orientation=Gtk.Orientation.VERTICAL,
                    spacing=dp(3),
                    halign=Gtk.Align.CENTER,
                    valign=Gtk.Align.START,
                )
                tcfg = self._tile_cfg_for_app(a, cat)
                badge = self.app.tiles_mgr.build_tile_badge(
                    tcfg, icon_dp, extra_css=("is-lg",))
                box.append(badge)

                dot = Gtk.Box(
                    css_classes=["ds-dock-dot"],
                    width_request=dot_px,
                    height_request=dot_px,
                    margin_top=dp(1),
                    halign=Gtk.Align.CENTER,
                    valign=Gtk.Align.CENTER,
                    hexpand=False,
                    vexpand=False,
                )
                box.append(dot)

                fmt_name, tight = format_app_label(disp, max_line_chars=13)
                n_cls = ["ds-apps-name"] + (["is-compact"] if tight else [])
                n_lbl = Gtk.Label(
                    label=fmt_name,
                    css_classes=n_cls,
                    xalign=0.5,
                    halign=Gtk.Align.CENTER,
                    justify=Gtk.Justification.CENTER,
                    wrap=True,
                    wrap_mode=Pango.WrapMode.WORD,
                    lines=2,
                    ellipsize=Pango.EllipsizeMode.END,
                    max_width_chars=15,
                )
                box.append(n_lbl)

                b._badge = badge
                b._tile_cfg = tcfg
                b.set_child(box)
                self.app.tiles_mgr.attach_drawer_long_press(b, a)
                b.connect("clicked", lambda _b, app_item=a, btn=b:
                          self._launch(app_item, btn))

                child = Gtk.FlowBoxChild()
                child.set_child(b)
                child.set_focusable(False)
                self.flow.append(child)

                hay = " ".join((
                    fold_hungarian(disp),
                    fold_hungarian(raw_name),
                    fold_hungarian(aid.removesuffix(".desktop")),
                    fold_hungarian(extract_webapp_url(cmd)),
                ))
                vis = app_matches_filter(cat, hay, self._filter, self._query)
                child.set_visible(vis)
                self._items.append({
                    "child": child,
                    "btn": b,
                    "cat": cat,
                    "hay": hay,
                    "name": disp,
                    "app": a,
                    "tile_cfg": tcfg,
                })
            pos["i"] = end
            self._refresh_empty_state()
            if pos["i"] >= len(apps) and hasattr(self.app, "apply_running_states"):
                self.app.apply_running_states()
            return pos["i"] < len(apps)

        if add_batch():
            GLib.idle_add(add_batch)
        else:
            self._refresh_empty_state()

    def update_running_states(self, toplevels, android_active_pkg=None, demo_tokens=None):
        cfg = self.m.SETTINGS
        for it in self._items:
            on = pth_running_apps.is_tile_running(
                it.get("tile_cfg"), cfg, toplevels,
                android_active_pkg=android_active_pkg,
                demo_tokens=demo_tokens,
            )
            pth_ds.set_class(it["btn"], "is-running", on)

    def _apply_filter(self):
        shown = 0
        for it in self._items:
            vis = app_matches_filter(it["cat"], it["hay"], self._filter, self._query)
            it["child"].set_visible(vis)
            if vis:
                shown += 1
        self._refresh_empty_state(shown)

    def _refresh_empty_state(self, shown=None):
        if shown is None:
            shown = sum(1 for it in self._items if it["child"].get_visible())
        self._update_status_text(shown, self._total_count)
        is_empty = (len(self._items) > 0 or self._total_count == 0) and shown == 0
        self.empty_box.set_visible(is_empty)
        self.flow.set_visible(not is_empty)
        if is_empty:
            if self._query.strip():
                self.empty_title.set_label(f"Nincs találat erre: „{self._query.strip()}”")
                self.empty_sub.set_label("Próbálj más keresőszót (ékezet nélkül is) vagy válassz másik szűrőt.")
                self.empty_reset.set_visible(True)
            elif self._filter == "android" and pth_android.is_initializing():
                import android_setup as _as
                st_info = pth_android.init_status_info() or {}
                head, detail = _as.format_progress_lines(st_info)
                self.empty_title.set_label(head or "Az Android készül…")
                self.empty_sub.set_label(
                    detail or st_info.get("message")
                    or "Az Android képfájljainak letöltése és beállítása a háttérben folyamatban van."
                )
                self.empty_reset.set_visible(False)
            elif self._filter == "android" and not pth_android.is_installed():
                self.empty_title.set_label("Nincs telepítve Android")
                self.empty_sub.set_label("A Beállítások › Android oldalon töltheted le.")
                self.empty_reset.set_visible(False)
            else:
                lbl_map = {"linux": "Linux", "android": "Android", "web": "webes"}
                kind = lbl_map.get(self._filter, "")
                self.empty_title.set_label(f"Nincs {kind} alkalmazás" if kind else "Nincs alkalmazás")
                self.empty_sub.set_label("Próbálj más keresőszót (ékezet nélkül is) vagy válassz másik szűrőt.")
                self.empty_reset.set_visible(True)

    def _set_status(self, msg):
        self.status_lbl.set_label(msg or "")

    def _update_status_text(self, shown, total):
        if self._filter == "all" and not self._query.strip():
            self._set_status("")
        else:
            self._set_status(f"Látható: {shown} / {total}")

    def trigger_long_press_demo(self, idx=0):
        """Teszt / képernyőkép segéd: az Összes app rács idx-edik elemének hosszú nyomása."""
        vis = [it for it in self._items if it["child"].get_visible()]
        if 0 <= int(idx) < len(vis):
            self.app.tiles_mgr._on_drawer_long_press(vis[int(idx)]["app"])

    def _launch(self, app, btn=None):
        if self.app.tiles_mgr.was_just_long_pressed():
            return
        if btn is not None and btn.has_css_class("launching"):
            return
        pth_ds.disarm_entry(self.search_entry)
        self._set_search_osk(False)
        scroll_y = self.get_scroll_y()
        aid = app.get_id() or ""
        pth_event_log.log_event("ui", "tap", "apps_page", btn="app_tile", screen="apps", app_id=aid)
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            app_name = app.get_display_name() or app.get_name() or pkg
            if hasattr(self.app, "launch_android_app"):
                if hasattr(self.app, "nav") and self.app.nav is not None:
                    self.app.nav.state.set_apps_scroll(scroll_y)

                def _on_done(ok, msg):
                    if ok:
                        self._update_status_text(
                            sum(1 for it in self._items if it["child"].get_visible()),
                            self._total_count,
                        )
                    elif msg:
                        self._set_status(msg)

                self.app.launch_android_app(
                    pkg,
                    title=app_name,
                    source="apps",
                    btn=btn,
                    on_progress=self._set_status,
                    on_done=_on_done,
                )
                return
            app_key = pth_navigation.make_app_key("android", pkg)
            if hasattr(self.app, "nav") and self.app.nav is not None:
                self.app.nav.note_app_launch(app_key, app_id=f"waydroid.{pkg}", package=pkg, source="apps", scroll_y=scroll_y)
            self._set_status("Android indítása…")
            if btn is not None:
                self.app.begin_tile_launch(btn, keep_until_ready=True, timeout_s=95)

            def work():
                ok, msg = pth_android.launch_app(
                    pkg,
                    on_progress=lambda m: GLib.idle_add(self._set_status, m),
                )

                def done():
                    if ok:
                        if btn is not None:
                            self.app.finish_tile_launch(btn, None)
                        self._update_status_text(
                            sum(1 for it in self._items if it["child"].get_visible()),
                            self._total_count,
                        )
                        if getattr(self.app, "android_header", None) is not None:
                            self.app.android_header.refresh()
                    else:
                        if btn is not None:
                            self.app.finish_tile_launch(btn, msg)
                        self._set_status(msg)
                    return False

                GLib.idle_add(done)

            threading.Thread(target=work, daemon=True).start()
            return

        if hasattr(self.app, "launch_desktop_app"):
            if hasattr(self.app, "nav") and self.app.nav is not None:
                self.app.nav.state.set_apps_scroll(scroll_y)
            low_aid = aid.removesuffix(".desktop").lower()
            if low_aid.startswith("chrome-"):
                kind = "webapp"
            elif low_aid in ("chromium", "chromium-browser", "google-chrome"):
                kind = "browser"
            else:
                kind = "linux"

            def _on_desk_done(ok, msg):
                if not ok and msg:
                    self._set_status(msg)

            self.app.launch_desktop_app(
                app_info=app,
                desktop_id=aid,
                title=app.get_display_name() or app.get_name() or aid,
                kind=kind,
                source="apps",
                btn=btn,
                on_done=_on_desk_done,
            )
            return

        app_key = pth_navigation.make_app_key("win", aid)
        if hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.note_app_launch(app_key, app_id=aid.removesuffix(".desktop"), source="apps", scroll_y=scroll_y)
        if btn is not None:
            self.app.begin_tile_launch(btn, keep_until_ready=False, timeout_s=8)
        try:
            disp = Gdk.Display.get_default()
            pth_settings.launch_desktop(app, disp.get_app_launch_context() if disp else None)
            pth_event_log.log_event("app", "launch", "apps_page", kind="linux", app_id=aid, origin="apps", ok=True)
        except (GLib.Error, OSError) as e:
            msg = str(getattr(e, "message", None) or e)
            if btn is not None:
                self.app.finish_tile_launch(btn, "Indítási hiba")
            self._set_status(f"nem indult: {msg}")
            pth_event_log.log_event("app", "launch_err", "apps_page", kind="linux", app_id=aid, ok=False, msg=msg)
            return
