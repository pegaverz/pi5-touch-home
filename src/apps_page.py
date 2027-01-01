#!/usr/bin/env python3
"""Pi5 Touch Home – az Összes app panel tartalma (a réteg és a mozgás: apps_panel.py).

Alkalmazásrács magyar kereséssel (ékezet nélkül is), Mind / Linux / Android / Web szűrővel, magyar ábécérenddel, azonnali
láthatóság-váltás alapú szűréssel, és hosszú nyomás menüvel (Kezdőlapra tűzés / eltávolítás). A rács tétlen időben épül fel,
és appok telepítésekor vagy törlésekor csak a változott elemek cserélődnek benne.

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
import dock_layout as pth_dock_layout
import event_log as pth_event_log
import running_apps as pth_running_apps
import settings as pth_settings

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk, Pango
    import dock as pth_dock
    import ds as pth_ds
    import perf as pth_perf
except Exception:  # pragma: no cover - unit tesztek GTK / resource nélkül
    Gtk = None
    GLib = None
    Gio = None
    Pango = None
    pth_dock = None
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
    """Az appok rácsa: felépítés, élő szűrés, indítás és szinkron."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.panel = None         # az apps_panel.AppsPanel, amelyben áll
        self.dirty = True
        self._sig = None
        self._gen = 0
        self._items = []          # [{sig, child, btn, stand, icons, cat, hay, name, app, tile_cfg}], a rács sorrendjében
        self._total = 0
        self._filter = "all"
        self._query = ""
        self._filter_btns = {}
        self._soon = 0
        self._soon_then = []
        self._live = False        # a panel kint van
        self._build()
        self._connect_monitors()

    def _build(self):
        dp = pth_ds.dp
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(10))

        # 1. Kereső és szűrő
        head = Gtk.Box(spacing=dp(10), valign=Gtk.Align.START)
        self.search_entry = Gtk.SearchEntry(css_classes=["ds-apps-search"], placeholder_text="App keresése…", hexpand=True)
        self.search_entry.set_search_delay(0)
        self.search_entry.connect("changed", self._on_search_changed)
        self.search_entry.connect("activate", lambda *_: self._launch_first())
        self.search_entry.connect("stop-search", lambda *_: self.panel.back())
        # Megnyitáskor NE kapjon automatikus fókuszt: csak valódi koppintásra jöjjön fel a billentyűzet
        pth_ds.tap_only_entry(self.search_entry, on_tap_osk=self._set_search_osk, before=lambda arm: self.panel.raise_for(arm))
        head.append(self.search_entry)
        fbox = Gtk.Box(spacing=dp(3), css_classes=["ds-apps-filter"], valign=Gtk.Align.CENTER)
        for key, lbl in APP_FILTERS:
            b = Gtk.Button(css_classes=["ds-apps-filter-btn"])
            b.set_child(pth_ds.label(lbl, xalign=0.5, ellipsize=False))
            b.connect("clicked", lambda _b, k=key: self.set_filter(k))
            self._filter_btns[key] = b
            fbox.append(b)
        head.append(fbox)
        self.widget.append(head)
        self._paint_filter_buttons()

        # 2. Görgethető rács, vagy a helyén az üres állapot
        inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, valign=Gtk.Align.START,
                                margin_bottom=dp(10))
        self.set_columns(6)
        inside.append(self.flow)
        self.empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(8), valign=Gtk.Align.CENTER,
                                 vexpand=True, css_classes=["ds-apps-empty"], visible=False)
        self.empty_title = pth_ds.label("Nincs találat", ("ds-value-big",), xalign=0.5)
        self.empty_sub = pth_ds.label("", ("ds-apps-status",), xalign=0.5, wrap=True, justify=Gtk.Justification.CENTER)
        self.empty_reset = pth_ds.button("Szűrők törlése", self.reset_filters, kind="primary", halign=Gtk.Align.CENTER)
        for w in (self.empty_title, self.empty_sub, self.empty_reset):
            self.empty_box.append(w)
        inside.append(self.empty_box)

        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=False)
        self.scroll.set_child(inside)
        self.widget.append(self.scroll)

    def set_columns(self, n):
        # előbb a nagyobb határ: a legkisebb soha nem lehet a legnagyobb fölött
        self.flow.set_max_children_per_line(max(n, self.flow.get_min_children_per_line()))
        self.flow.set_min_children_per_line(n)
        self.flow.set_max_children_per_line(n)

    # ------------------------------------------------------------ mikor kell újraolvasni
    def _sync_webapps_async(self):
        def work():
            if self.m.sync_webapps():
                GLib.idle_add(lambda: (self.refresh_soon(50), False)[1])

        threading.Thread(target=work, daemon=True).start()

    def _connect_monitors(self):
        self.app_monitor = Gio.AppInfoMonitor.get()
        self.app_monitor.connect("changed", lambda *_: self.refresh_soon(1000))
        GLib.timeout_add_seconds(2, lambda: (self._sync_webapps_async(), False)[1])
        self.refresh_soon(3000)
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
            mon.connect("changed", lambda *_: self.refresh_soon(600, self.app.tiles_mgr.refresh_android_tile_states))
            self._android_icon_mon = mon
        except Exception:
            pass

    def _on_desktop_dir_changed(self, *_):
        self._watch_android_icons()
        self.refresh_soon(800, self._sync_webapps_async)

    def refresh_soon(self, ms, then=None):
        """Csukott panelnél is most épül újra, ami változott: a következő nyitás így is azonnali."""
        self.dirty = True
        if then is not None and then not in self._soon_then:
            self._soon_then.append(then)
        if self._soon:
            GLib.source_remove(self._soon)

        def fire():
            self._soon = 0
            cbs, self._soon_then = self._soon_then, []
            self.refresh()
            for cb in cbs:
                cb()
            return False
        self._soon = GLib.timeout_add(ms, fire)

    # ------------------------------------------------------------ kereső és szűrő
    def _set_search_osk(self, visible):
        if not os.environ.get("PTH_TEST"):
            self.app._set_osk_visible_helper(bool(visible), panel=True)

    def drop_keyboard(self):
        """A kereső elengedi a billentyűzetet, és a panel visszamegy a helyére."""
        if self.panel.raised:
            pth_ds.disarm_entry(self.search_entry)
            self._set_search_osk(False)
            self.panel.lower()

    def get_scroll_y(self):
        return float(self.scroll.get_vadjustment().get_value())

    def set_theme(self, ds_theme):
        fg = pth_design.palette(ds_theme)["fg"]
        for it in self._items:
            it["stand"].set_plain(ds_theme)
            for icon in it["icons"]:
                icon.set_color(fg)

    def _paint_filter_buttons(self):
        for key, btn in self._filter_btns.items():
            pth_ds.set_class(btn, "is-sel", key == self._filter)

    def set_filter(self, key):
        if key not in self._filter_btns:
            return
        self.drop_keyboard()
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

    # ------------------------------------------------------------ nyitás, zárás
    def on_open(self):
        """A panel most nyílik: tiszta lista, felülről."""
        self._live = True
        pth_ds.disarm_entry(self.search_entry)
        if self._filter != "all" or self._query:
            self.reset_filters()
        if self._total == 0 and self.dirty:
            self.refresh()              # az indulás utáni első másodpercekben nyitották ki
        elif self._filter == "all":
            self._refresh_empty_state()
        self.scroll.get_vadjustment().set_value(0)
        self._sync_running()

    def on_settled(self):
        """A nyitó mozgás véget ért: ami egy képkockát megakaszthatna, csak most jön."""
        if not os.environ.get("PTH_TEST"):
            self._sync_webapps_async()
            self._watch_android_icons()

    def on_leave(self):
        pth_ds.disarm_entry(self.search_entry)
        if self.panel.raised:
            self._set_search_osk(False)

    def on_gone(self):
        self._live = False
        for it in self._items:
            it["stand"].settle()

    def _sync_running(self):
        """A futó appok jele az ablakfigyelő mostani listájából, külön folyamat nélkül."""
        wins = getattr(self.app, "_toplevel_monitor_wins", None)
        if isinstance(wins, list):
            self.app._toplevels = [(str(w.get("app_id") or ""), str(w.get("title") or "")) for w in wins]
            apkg, open_pkgs = pth_android.read_running_state()
            self.app._android_active_pkg = apkg or None
            self.app._android_open_pkgs = open_pkgs
        self.app.apply_running_states(animate=False)

    # ------------------------------------------------------------ az appok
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
                apps += [_DemoAppInfo(f"demo_{i}.desktop", f"Próba app {i}") for i in range(len(apps), want_n)]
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
            if any(b in aid.lower() for b in ("chromium", "chrome")):
                out = {"id": aid, "name": name, "type": "browser", "desktop_id": aid}
            else:
                out = {"id": aid, "name": name, "type": "app", "desktop_id": aid}
        if manual_icon:
            out["icon"] = manual_icon
        return out

    def _app_sig_item(self, a):
        aid = a.get_id() or ""
        cmd = a.get_commandline() or "" if hasattr(a, "get_commandline") else ""
        ic_sig = ""
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            ic_p = pth_android.resolve_app_icon_path(pkg) or ""
            if ic_p:
                try:
                    ic_sig = f"{ic_p}:{os.stat(ic_p).st_mtime_ns}"
                except OSError:
                    ic_sig = ic_p
        elif hasattr(a, "get_icon"):
            icon = a.get_icon()
            if icon is not None:
                raw_ic = icon.to_string() if hasattr(icon, "to_string") else str(icon)
                ic_sig = raw_ic or ""
                if ic_sig and os.path.isabs(ic_sig):
                    try:
                        ic_sig = f"{ic_sig}:{os.stat(ic_sig).st_mtime_ns}"
                    except OSError:
                        pass
        return (aid, app_display_name(a), cmd, ic_sig)

    def refresh(self):
        self.dirty = False
        apps = self._collect_apps()
        sig = [self._app_sig_item(a) for a in apps]
        if sig == self._sig:
            self._apply_filter()
            return
        self._sig = sig
        self._gen += 1
        gen, self._total = self._gen, len(apps)
        # Ami maradt, az a helyén marad; csak az eltűnt és az új elemek mozdítanak a rácson
        keep, kept = set(sig), {}
        for it in self._items:
            if it["sig"] in keep and it["sig"] not in kept:
                kept[it["sig"]] = it
            else:
                self.flow.remove(it["child"])
        self._items = [kept[s] for s in sig if s in kept]
        todo = [(i, a) for i, a in enumerate(apps) if sig[i] not in kept]

        def add_batch():
            if gen != self._gen:
                return False
            for i, a in todo[:6]:
                it = self._make_item(a, sig[i])
                self._items.insert(i, it)
                self.flow.insert(it["child"], i)
            del todo[:6]
            self._refresh_empty_state()
            if not todo:
                self.app.apply_running_states(animate=False)
            return bool(todo)

        if add_batch():
            GLib.idle_add(add_batch)

    def _make_item(self, a, sig):
        dp, size = pth_ds.dp, pth_design.SIZE
        icon_dp = size["apps_icon"]
        aid = a.get_id() or ""
        cmd = a.get_commandline() or "" if hasattr(a, "get_commandline") else ""
        cat = classify_app(aid, cmd, a.get_filename() if hasattr(a, "get_filename") else "")
        name = app_display_name(a)
        tcfg = self._tile_cfg_for_app(a, cat)

        # Az egyszínű ikonok a témával váltanak: ezeket az elem tartja számon, nem a Kezdőlap appsora
        shared = self.app.dock_fallback_icons
        n = len(shared)
        badge = self.app.tiles_mgr.build_tile_badge(tcfg, icon_dp)
        self.app.tiles_mgr._light_top(badge)
        icons = shared[n:]
        del shared[n:]
        stand = pth_dock.Stand(dp(icon_dp), badge)
        stand.set_plain(self.app.current_ds_theme())

        label, tight = format_app_label(name, max_line_chars=13)
        # Több szavas név, amely nincs előre két sorra törve, vagy úgy is túl hosszú: a betűkhöz mérve törik, a vége elmarad
        flow = " " in name and (tight or "\n" not in label)
        text = Gtk.Label(label=name if flow else label, css_classes=["ds-apps-name"] + (["is-compact"] if tight else []),
                         justify=Gtk.Justification.CENTER, wrap=flow, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=2 if flow else -1,
                         ellipsize=Pango.EllipsizeMode.END, width_chars=1, max_width_chars=1, hexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(pth_dock_layout.ICON_GAP), valign=Gtk.Align.START)
        box.append(stand)
        box.append(text)
        btn = Gtk.Button(css_classes=["ds-apps-tile", f"is-icon-{icon_dp}"], width_request=dp(size["apps_tile"]),
                         height_request=dp(size["apps_tile_h"]))
        btn.set_child(box)
        child = Gtk.FlowBoxChild(focusable=False)
        child.set_child(btn)
        hay = " ".join(fold_hungarian(v) for v in (
            name, a.get_display_name() or aid, aid.removesuffix(".desktop"), extract_webapp_url(cmd)))
        child.set_visible(app_matches_filter(cat, hay, self._filter, self._query))
        it = {"sig": sig, "child": child, "btn": btn, "stand": stand, "icons": icons, "cat": cat, "hay": hay, "name": name,
              "app": a, "tile_cfg": tcfg}
        self.app.tiles_mgr.attach_drawer_long_press(btn, a, self._show_menu)
        btn.connect("clicked", lambda *_: self._launch(it))
        return it

    def update_running_states(self, toplevels, android_active_pkg=None, demo_tokens=None, animate=False):
        if not self._live:        # nyitáskor úgyis friss lesz, csukva nem fut animáció
            return
        cfg = self.m.SETTINGS
        best = pth_running_apps.best_ranks([it["tile_cfg"] for it in self._items], cfg, toplevels, android_active_pkg)
        for it in self._items:
            it["stand"].mark(pth_running_apps.is_tile_running(
                it["tile_cfg"], cfg, toplevels, android_active_pkg=android_active_pkg, demo_tokens=demo_tokens, best=best),
                animate=animate)

    def _apply_filter(self):
        for it in self._items:
            it["child"].set_visible(app_matches_filter(it["cat"], it["hay"], self._filter, self._query))
        self._refresh_empty_state()

    def _refresh_empty_state(self):
        shown = any(it["child"].get_visible() for it in self._items)
        is_empty = (len(self._items) > 0 or self._total == 0) and not shown
        self.empty_box.set_visible(is_empty)
        self.flow.set_visible(not is_empty)
        if not is_empty:
            return
        hint = "Próbálj más keresőszót (ékezet nélkül is) vagy válassz másik szűrőt."
        reset = True
        if self._query.strip():
            title = f"Nincs találat erre: „{self._query.strip()}”"
        elif self._filter == "android" and pth_android.is_initializing():
            import android_setup as _as
            st_info = pth_android.init_status_info() or {}
            head, detail = _as.format_progress_lines(st_info)
            title, reset = head or "Az Android készül…", False
            hint = (detail or st_info.get("message")
                    or "Az Android képfájljainak letöltése és beállítása a háttérben folyamatban van.")
        elif self._filter == "android" and not pth_android.is_installed():
            title, hint, reset = "Nincs telepítve Android", "A Beállítások › Android oldalon töltheted le.", False
        else:
            kind = {"linux": "Linux", "android": "Android", "web": "webes"}.get(self._filter, "")
            title = f"Nincs {kind} alkalmazás" if kind else "Nincs alkalmazás"
        self.empty_title.set_label(title)
        self.empty_sub.set_label(hint)
        self.empty_reset.set_visible(reset)

    # ------------------------------------------------------------ hosszú nyomás és indítás
    def _show_menu(self, app):
        self.drop_keyboard()
        self.app.tiles_mgr._on_drawer_long_press(app, self.panel.menu)

    def trigger_long_press_demo(self, idx=0):
        """Teszt / képernyőkép segéd: a rács idx-edik látszó elemének hosszú nyomása."""
        vis = [it for it in self._items if it["child"].get_visible()]
        if 0 <= int(idx) < len(vis):
            self._show_menu(vis[int(idx)]["app"])

    def _launch_first(self):
        it = next((it for it in self._items if it["child"].get_visible()), None)
        if it is not None and self._query.strip():
            self._launch(it)

    def _launch(self, it):
        """A panel becsukódik, és az app a szokásos úton indul vagy jön elő; a hibát az indítókép üzenete mondja el."""
        if self.app.tiles_mgr.was_just_long_pressed() or not self.panel.visible:
            return
        app = it["app"]
        origin = self.panel.origin(it["stand"])
        aid = app.get_id() or ""
        title = app.get_display_name() or app.get_name() or aid
        pth_event_log.log_event("ui", "tap", "apps_page", btn="app_tile", screen="apps", app_id=aid)
        self.panel.close()
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            self.app.launch_android_app(aid[len("waydroid."):].removesuffix(".desktop"), title=title, source="apps", origin=origin)
            return
        low = aid.removesuffix(".desktop").lower()
        kind = ("webapp" if low.startswith("chrome-")
                else "browser" if low in ("chromium", "chromium-browser", "google-chrome") else "linux")
        self.app.launch_desktop_app(app_info=app, desktop_id=aid, title=title, kind=kind, source="apps", origin=origin)
