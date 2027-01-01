#!/usr/bin/env python3
"""Pi5 Touch Home – 3 gombos fejléc Android (Waydroid) ablakokhoz fix módban.

A labwc a Waydroid ablakokat dekoráció nélkül (`serverDecoration="no"`), fix pozícióval
és teljes használható mérettel (`MoveTo(0, bar_h)` + `ResizeTo(W, H - dock_h - bar_h)`)
jeleníti meg. Ez a modul adja a felül megjelenő, `bar_h` magas `gtk4-layer-shell`
fejlécet, amelynek láthatósága NEM a fókuszhoz, hanem a legfelső látható
(nem lerakott, nem teljes képernyős) ablakhoz igazodik:
  - Bal oldalon: alkalmazás ikonja + neve
  - Jobb oldalon: csak a 3 működő gomb: Teljes képernyő (⛶), Lerakás (_), rés, Bezárás (X)

A fejléc akkor látszik, amikor Android-ablak a legfelső látható ablak, és sem
a Kezdőlap (minden ablak lerakva), sem az Appváltó, sem a Gyorsbeállítások nincs
elöl. Fókuszvesztéskor (pl. waybar, toast, launcher-újraindítás) megmarad, így
nem látszik ki alóla a Kezdőlap.
"""
import os
import threading
import time

import android as pth_android
import android_bars as pth_bars
import design as pth_design
import event_log as pth_event_log
import fullscreen_watch as pth_fs
import toplevels as pth_toplevels
import window_thumbs as pth_thumbs

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402
    import ds as pth_ds  # noqa: E402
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
    Pango = None
    pth_ds = None
    LS = None


# A feltárás után ennyi ideig az indító csomagneve az erősebb (a figyelő ~1,2 mp-enként kérdez)
LIVE_PKG_TRUST_S = 3.0
TITLE_POLL_MS = 500


def resolve_header_window(fixed_enabled, windows, last_top_key=None,
                          switcher_open=False, qs_open=False):
    """Eldönti, hogy látszódjon-e az Android-fejléc, és melyik ablakhoz.

    Visszaadja: (megjelenítendő_android_ablak_vagy_None, új_last_top_key).
    Nem a fókuszhoz kötődik: ha egy Android-ablak nem lerakott és nem teljes
    képernyős, fókuszvesztés (waybar, toast, launcher-újraindulás) esetén is
    megmarad a fejléc.
    """
    if not fixed_enabled:
        return None, None

    top, new_key = pth_toplevels.front_window(windows, last_top_key)
    if top is None:
        return None, None

    if switcher_open or qs_open:
        return None, new_key
    if top.get("fullscreen"):
        return None, new_key
    if not pth_toplevels.is_android_app_id(top.get("app_id")):
        return None, new_key
    return top, new_key


def live_front_package(cfg=None, since_ts=0.0, now=None, closed_pkgs=None):
    """Az Androidban ténylegesen elöl lévő app csomagja a teljes képernyő figyelőjétől, vagy "".

    `since_ts`: az utolsó indítás feltárása. A figyelő ~1,2 mp-enként kérdez, ezért a feltárás
    után LIVE_PKG_TRUST_S ideig csak a feltárásnál frissebb adatát fogadjuk el.
    `closed_pkgs`: a frissen bezárt csomagok `{pkg: időpont}` térképe, hogy régi figyelő-adat ne
    hozza vissza a bezárt app nevét.
    """
    st = pth_fs.read_state()
    pkg = str(st.get("pkg") or "")
    if not pth_android.valid_package(pkg):
        return ""
    t = time.time() if now is None else float(now)
    pkg_ts = float(st.get("pkg_ts", 0.0) or 0.0)
    if pkg_ts < since_ts and t - since_ts <= LIVE_PKG_TRUST_S:
        return ""
    if closed_pkgs:
        closed_at = float(closed_pkgs.get(pkg) or 0.0)
        if closed_at > 0.0 and pkg_ts <= closed_at and t - closed_at <= LIVE_PKG_TRUST_S:
            return ""
    # Csak valódi, indítható app adhat címet (rendszer-párbeszéd, Android-kezdőlap nem)
    if pkg == "com.android.systemui" or pkg in getattr(pth_android, "HIDDEN_INTERNAL_PACKAGES", ()):
        return ""
    if pkg in pth_android.get_open_packages():
        return pkg
    if any(x.get("type") == "android" and x.get("package") == pkg for x in ((cfg or {}).get("tiles") or [])):
        return pkg
    dp = os.path.join(pth_android._user_home(), ".local/share/applications", f"waydroid.{pkg}.desktop")
    return pkg if os.path.isfile(dp) else ""


def sync_live_package(live_pkg, force_pkg="", forced_pkg="", forced_ts=0.0, now=None, home_dir=None):
    """Ha másik Android-appból léptek át egy indítható appba (pl. Android beállítások), felveszi a nyitottak közé."""
    pkg = str(live_pkg or "").strip()
    if not pkg or not pth_android.valid_package(pkg):
        return False
    if pkg == "com.android.systemui" or pkg in getattr(pth_android, "HIDDEN_INTERNAL_PACKAGES", ()):
        return False
    t = time.time() if now is None else float(now)
    if force_pkg or (forced_pkg and t - float(forced_ts or 0.0) <= LIVE_PKG_TRUST_S):
        return False
    if getattr(pth_android, "_closing_pkg", "") == pkg:
        return False
    active_pkg, open_pkgs = pth_android.read_running_state(home_dir=home_dir)
    if not open_pkgs or (pkg == active_pkg and pkg in open_pkgs):
        return False
    pth_android.record_open_package(pkg, home_dir=home_dir)
    return True


def header_info(win, active_pkg="", cfg=None):
    """Visszaadja az Android-ablak fejlécéhez tartozó {"app_id", "package", "title"} adatokat."""
    aid = str((win or {}).get("app_id") or "").strip()
    low = aid.lower()
    win_pkg = aid.split(".", 1)[1].strip() if low.startswith("waydroid.") else ""
    pkg = str(active_pkg or "").strip() if pth_android.valid_package(active_pkg) else ""
    if not pkg and win_pkg:
        pkg = win_pkg

    title = ""
    if not pkg:
        title = str((win or {}).get("title") or "").strip()
        if not title or title.lower() == "waydroid":
            title = "Android"
    else:
        if cfg:
            for t in (cfg.get("tiles") or []):
                if t.get("type") == "android" and str(t.get("package") or "").strip() == pkg:
                    if t.get("name"):
                        title = str(t["name"])
                    break
        if not title:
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
                                title = pth_android.display_name_for(pkg, nm)
                            break
            except OSError:
                pass
        if not title:
            known = pth_android.display_name_for(pkg, "")
            if known:
                title = known
        if not title:
            raw_t = str((win or {}).get("title") or "").strip()
            same_pkg = (not win_pkg) or (win_pkg == pkg)
            title = raw_t if (same_pkg and raw_t and raw_t.lower() != "waydroid") else pth_android.display_name_for(pkg, pkg)

    return {"app_id": aid, "package": pkg, "title": title}


def build_header_css(ui_scale, theme_name="dark"):
    """A labwc `pi5-touch-home` aktív fejléccel megegyező GTK4 CSS az Android-fejléchez."""
    if pth_design is None:
        return ""
    pal = pth_design.palette("light" if theme_name == "light" else "dark")
    met = pth_design.wm_metrics(ui_scale)
    font_px = max(12, round(15 * pth_design.dp_factor(ui_scale)))
    return f"""
.ds-android-hdr-win {{
    background: transparent;
}}
.ds-android-hdr {{
    background: {pal["bar"]};
    padding-left: {met["pad_x"]}px;
    padding-right: {met["pad_x"]}px;
    min-height: {met["bar"]}px;
}}
.ds-android-hdr-title {{
    font-family: "Inter Variable", "Inter", "Ubuntu", sans-serif;
    font-size: {font_px}px;
    font-weight: 600;
    color: {pal["fg"]};
}}
.ds-android-hdr-btn {{
    min-width: {met["btn_w"]}px;
    min-height: {met["btn_h"]}px;
    padding: 0;
    margin: 0;
    background: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
    outline: none;
}}
.ds-android-hdr-btn:hover,
.ds-android-hdr-btn:focus,
.ds-android-hdr-btn:active {{
    background: transparent;
    box-shadow: none;
}}
.ds-android-hdr-gap {{
    min-width: {met["btn_w"]}px;
    min-height: {met["btn_h"]}px;
}}
"""


class AndroidHeader:
    """Fix módú Android-ablakok felső 3 gombos fejléce (gtk4-layer-shell Layer.TOP)."""

    def __init__(self, launcher):
        self.app = launcher
        self.win = None
        self.visible = False
        self._enabled = False
        self._layer_mode = False
        self._cli = None
        self._watch_id = 0
        self._retry_id = 0
        self._active_win = None
        self._last_top_key = None
        self.shown_package = ""
        self._last_icon_key = None
        self._plain_icon = None      # az ikon nélküli app rajzolt jele: a színe a témával vált
        self._rt_poll_id = 0
        self._last_rt_mtime = 0
        self._forced_pkg = ""
        self._forced_ts = 0.0
        self._closed_pkgs = {}
        self._css_prov = None
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or pth_design is None:
            return
        if not pth_ds.layer_shell_supported(LS):
            return
        dp = pth_ds.dp
        ui_scale = pth_ds.current_ui_scale()
        met = pth_design.wm_metrics(ui_scale)

        self.win = Gtk.Window(
            application=self.app,
            title="AndroidFejlec",
            decorated=False,
            css_classes=["ds-android-hdr-win"],
        )
        self.win.set_hide_on_close(True)
        self.win.set_size_request(-1, met["bar"])
        self.win.set_default_size(-1, met["bar"])

        try:
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.TOP)
            for edge in (LS.Edge.TOP, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_anchor(self.win, LS.Edge.BOTTOM, False)
            LS.set_exclusive_zone(self.win, 0)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
            LS.set_namespace(self.win, "pi5-touch-home-android-header")
            self._layer_mode = True
        except Exception:
            self._layer_mode = False
            self.win = None
            return

        self._css_prov = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._css_prov,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2,
        )

        self.bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=dp(8),
            valign=Gtk.Align.CENTER,
            hexpand=True,
            css_classes=["ds-android-hdr"],
        )
        self.bar.set_size_request(-1, met["bar"])

        self.icon_slot = Gtk.Box(valign=Gtk.Align.CENTER)
        self.bar.append(self.icon_slot)

        self.title_lbl = Gtk.Label(
            label="Android",
            xalign=0.0,
            hexpand=True,
            css_classes=["ds-android-hdr-title"],
        )
        if Pango is not None:
            self.title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.bar.append(self.title_lbl)

        btn_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=met["gap"],
            valign=Gtk.Align.CENTER,
        )
        glyph_dp = pth_design.SIZE["wm_glyph"]

        # 1. Teljes képernyő (⛶)
        self.fs_btn = Gtk.Button(css_classes=["ds-android-hdr-btn"], valign=Gtk.Align.CENTER)
        self.fs_btn.set_can_focus(False)
        self.fs_icon = pth_ds.Icon("win_fullscreen", size_dp=glyph_dp)
        self.fs_btn.set_child(self.fs_icon.widget)
        self.fs_btn.connect("clicked", self._on_fullscreen)
        btn_box.append(self.fs_btn)

        # 2. Lerakás (_)
        self.min_btn = Gtk.Button(css_classes=["ds-android-hdr-btn"], valign=Gtk.Align.CENTER)
        self.min_btn.set_can_focus(False)
        self.min_icon = pth_ds.Icon("win_min", size_dp=glyph_dp)
        self.min_btn.set_child(self.min_icon.widget)
        self.min_btn.connect("clicked", self._on_minimize)
        btn_box.append(self.min_btn)

        # Véletlen bezárás elleni rés
        gap = Gtk.Box(css_classes=["ds-android-hdr-gap"])
        btn_box.append(gap)

        # 3. Bezárás (X)
        self.close_btn = Gtk.Button(css_classes=["ds-android-hdr-btn"], valign=Gtk.Align.CENTER)
        self.close_btn.set_can_focus(False)
        self.close_icon = pth_ds.Icon("win_close", size_dp=glyph_dp)
        self.close_btn.set_child(self.close_icon.widget)
        self.close_btn.connect("clicked", self._on_close)
        btn_box.append(self.close_btn)

        self.bar.append(btn_box)
        self.win.set_child(self.bar)
        self.win.set_visible(False)
        self._paint_colors()

    def _paint_colors(self):
        if self.win is None or pth_design is None:
            return
        theme = self.app.current_ds_theme()
        ui_scale = pth_ds.current_ui_scale()
        pal = pth_design.palette(theme)
        css = build_header_css(ui_scale, theme)
        if self._css_prov is not None:
            self._css_prov.load_from_data(css.encode("utf-8"))
        for ic in filter(None, (self.fs_icon, self.min_icon, self.close_icon, self._plain_icon)):
            ic.set_color(pal["fg"])

    def set_theme(self, _theme=None):
        self._paint_colors()

    def _update_content(self, win, force_pkg=""):
        cfg = self.app.settings_dict() if hasattr(self.app, "settings_dict") else {}
        aid = str((win or {}).get("app_id") or "").strip()
        win_pkg = aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
        now = time.time()
        closed = getattr(self, "_closed_pkgs", None)
        if isinstance(closed, dict) and closed:
            for k in [k for k, ts in closed.items() if now - ts > LIVE_PKG_TRUST_S]:
                closed.pop(k, None)
        if force_pkg:
            fp = str(force_pkg).strip()
            self._forced_pkg, self._forced_ts = fp, now
            if isinstance(closed, dict):
                closed.pop(fp, None)
        live_pkg = live_front_package(cfg, since_ts=self._forced_ts, now=now, closed_pkgs=closed)
        if live_pkg:
            sync_live_package(live_pkg, force_pkg=force_pkg, forced_pkg=self._forced_pkg,
                              forced_ts=self._forced_ts, now=now)
            rt_pkg = live_pkg
        elif force_pkg or (self._forced_pkg and now - self._forced_ts <= LIVE_PKG_TRUST_S):
            rt_pkg = self._forced_pkg
        elif pth_android.valid_package(win_pkg):
            # Élő adat nélkül (pl. a Kezdőlap újraindulása után) az ablak saját neve a mérvadó:
            # a tárolt „utoljára indított” app már régen bezárt is lehet.
            rt_pkg = win_pkg
        else:
            rt_pkg = str((pth_android.get_runtime_state() or {}).get("package") or "")
        info = header_info(win, active_pkg=rt_pkg, cfg=cfg)
        self.shown_package = info["package"]
        self.title_lbl.set_text(info["title"])
        icon_key = info["package"] or info["app_id"]
        if icon_key == self._last_icon_key:
            return
        self._last_icon_key, self._plain_icon = icon_key, None
        child = self.icon_slot.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.icon_slot.remove(child)
            child = nxt
        icon_px = max(20, pth_ds.dp(24))
        icon_path = pth_android.resolve_app_icon_path(info["package"]) if info["package"] else None
        if icon_path and os.path.isfile(icon_path):
            try:
                img = Gtk.Image.new_from_file(icon_path)
                img.set_pixel_size(icon_px)
                self.icon_slot.append(img)
                return
            except Exception:
                pass
        ic = pth_ds.Icon("android", size_dp=22)
        theme = self.app.current_ds_theme()
        ic.set_color(pth_design.palette(theme)["fg"])
        self._plain_icon = ic
        self.icon_slot.append(ic.widget)

    def front_target(self, wins):
        """(legfelső látható ablak, a fejlécen látszó csomag vagy ""): az alsó sáv X-e is ezt zárja."""
        w, key = pth_toplevels.front_window(wins, self._last_top_key)
        same = w is not None and self.visible and key == pth_toplevels.window_key(self._active_win)
        return w, (self.shown_package if same else "")

    def _on_fullscreen(self, *_):
        """Teljes képernyő gomb: átméretezés nélküli, 250 ms-os valódi ikonos sáv-csúsztatás."""
        w = self._active_win
        if w is None:
            return
        prefer_aid = str(w.get("app_id") or "").strip()
        pth_event_log.log_event(
            "ui", "tap", "android_header", btn="fullscreen", screen="android_header", app_id=prefer_aid
        )
        try:
            st = pth_fs.read_state()
            st["suppressed"] = False
            st["auto"] = False
            st["manual"] = True
            st["last_change_ts"] = time.time()
            pth_fs.write_state(st)
        except Exception as e:
            pth_event_log.log_event("android", "fs_state_err", "android_header", ok=False, err=str(e))

        def _window_enter():
            try:
                wins_now = pth_toplevels.list_windows()
                front = pth_android.resolve_front_android_window(
                    wins=wins_now, prefer_app_id=prefer_aid, query_top=False,
                )
                if front is None:
                    return
                aid = (front or {}).get("app_id") or prefer_aid
                pkg = (front or {}).get("package") or (
                    aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
                )
                target = {"app_id": aid, "title": (front or {}).get("title") or ""}
                for ow in wins_now:
                    oaid = str(ow.get("app_id") or "").strip()
                    if pth_toplevels.is_android_app_id(oaid) and oaid != aid and ow.get("fullscreen"):
                        pth_toplevels.set_window_fullscreen({"app_id": oaid}, on=False)
                pth_toplevels.activate_window(target)
                if not pth_toplevels.set_window_fullscreen(target, on=True):
                    if GLib is not None:
                        GLib.idle_add(self.refresh)
                    return
                if pth_android.valid_package(pkg):
                    pth_android.record_open_package(pkg)
            except Exception as e:
                pth_event_log.log_event("android", "bg_error", "android_header_fs", ok=False, err=str(e))
                if GLib is not None:
                    GLib.idle_add(self.refresh)

        def _hide_bars():
            pth_bars.apply(pth_bars.app_package(w, pth_fs.read_state()))

        splash = getattr(self.app, "android_splash", None)
        if splash is not None:
            splash.show_transition(
                "fs_enter", on_commit=self.hide_immediate, window_op=_window_enter, app_key=prefer_aid, reflow=_hide_bars)
        else:
            self.hide_immediate()
            _window_enter()
            _hide_bars()

    def reveal_for_package(self, pkg="", assume_windowed=False):
        """Az indítókép ALATT szinkronban megjeleníti a fejlécet a kért Android-csomaghoz.

        `assume_windowed`: a teljes képernyőt épp most vettük le, az ablaklista még késhet.
        """
        if not self._layer_mode or self.win is None or not self._enabled:
            return
        wins = self._cli.snapshot() if self._cli is not None else pth_toplevels.list_windows()
        w, self._last_top_key = resolve_header_window(
            self._enabled,
            wins,
            last_top_key=self._last_top_key,
            switcher_open=False,
            qs_open=False,
        )
        if w is None and not assume_windowed and any(
            pth_toplevels.is_android_app_id(x.get("app_id")) and not x.get("minimized")
            and x.get("active") and x.get("fullscreen") for x in (wins or ())
        ):
            self.hide_immediate()   # teljes képernyős ablak fölé nem való fejléc
            return
        if w is None:
            # Tartalék: ha a Wayland esemény 10 ms-t késik, szintetikus dict-tel is frissítünk
            aid = f"waydroid.{pkg}" if pkg else "Waydroid"
            w = {"app_id": aid, "title": "", "minimized": False, "fullscreen": False, "active": True}
        self._active_win = w
        self._update_content(w, force_pkg=pkg)
        self._last_rt_mtime = self._title_stamp()
        if not self.visible:
            self.win.set_visible(True)
            self.visible = True
        self._start_rt_poll()

    def mark_closed(self, pkg=""):
        """Bezárás pillanatában törli a régi csomagnevet, hogy az előkerülő app neve jelenjen meg."""
        p = str(pkg or "").strip()
        if pth_android.valid_package(p):
            closed = getattr(self, "_closed_pkgs", None)
            if not isinstance(closed, dict):
                self._closed_pkgs = closed = {}
            closed[p] = time.time()
            if self._forced_pkg == p:
                self._forced_pkg, self._forced_ts = "", 0.0
            if self.shown_package == p:
                self.shown_package = ""
        elif not p:
            self._forced_pkg, self._forced_ts = "", 0.0
            self.shown_package = ""

    def hide_immediate(self, closed_pkg=""):
        """Azonnali vizuális elrejtés (lerakás/bezárás/Ház gomb pillanatában)."""
        prev_pkg = str(closed_pkg or self.shown_package or self._forced_pkg or "").strip()
        self._active_win = None
        self._forced_pkg, self._forced_ts = "", 0.0
        self.shown_package = ""
        if closed_pkg:
            self.mark_closed(prev_pkg)
        if self.win is not None and self.visible:
            self.win.set_visible(False)
            self.visible = False
        self._stop_rt_poll()

    def _on_minimize(self, *_):
        """Lerakás gomb: központi navigáción át lerakja az Android-ablakot és az originre tér vissza."""
        pth_event_log.log_event("ui", "tap", "android_header", btn="minimize", screen="android_header")
        if hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.minimize_active(source="android_header")
            return
        active_win = self._active_win
        self.hide_immediate()

        def work():
            try:
                if active_win is not None and not os.environ.get("PTH_TEST"):
                    splash = getattr(self.app, "android_splash", None)
                    if splash is None or not splash.is_active():
                        aa = str(active_win.get("app_id") or "").strip()
                        kk = pth_thumbs.thumb_key(aa)
                        if kk:
                            pth_thumbs.record_mru(kk)
                            pth_thumbs.capture_window(kk, app_id=aa, is_active=True)
                pth_toplevels.minimize_android_windows()
            except Exception as e:
                pth_event_log.log_event("android", "bg_error", "android_header_min", ok=False, err=str(e))
            finally:
                if GLib is not None:
                    GLib.idle_add(self.refresh)

        threading.Thread(target=work, daemon=True).start()

    def _on_close(self, *_):
        """Bezárás gomb: csak az adott Android-appot zárja be és az originre tér vissza."""
        pth_event_log.log_event("ui", "tap", "android_header", btn="close", screen="android_header")
        splash = getattr(self.app, "android_splash", None)
        if splash is not None and splash.is_active() and splash.sm.mode in ("fs_enter", "fs_exit"):
            splash.cancel()
        if hasattr(self.app, "nav") and self.app.nav is not None:
            self.app.nav.close_active(source="android_header")
            return
        rt_pkg = str(self.shown_package or (pth_android.get_runtime_state() or {}).get("package") or "").strip()
        self.hide_immediate(closed_pkg=rt_pkg)

        def work():
            try:
                if rt_pkg and pth_android.valid_package(rt_pkg):
                    pth_android.close_app(rt_pkg, keep_hidden=True, wait=False)
                else:
                    pth_android.close_active()
            except Exception as e:
                pth_event_log.log_event("android", "bg_error", "android_header_close", ok=False, err=str(e))
            finally:
                if GLib is not None:
                    GLib.idle_add(self.refresh)

        threading.Thread(target=work, daemon=True).start()

    def _start_rt_poll(self):
        if self._rt_poll_id or GLib is None or os.environ.get("PTH_TEST"):
            return

        def tick():
            if not self.visible or self._active_win is None:
                self._rt_poll_id = 0
                return False
            mt = self._title_stamp()
            if mt != self._last_rt_mtime:
                self._last_rt_mtime = mt
                self._update_content(self._active_win)
            return True

        self._rt_poll_id = GLib.timeout_add(TITLE_POLL_MS, tick)

    def _title_stamp(self):
        """Ha változik, a fejléc címét újra kell számolni (állapotfájlok + türelmi idő vége)."""
        out = []
        for p in (pth_android._runtime_state_path(), pth_fs.state_path()):
            try:
                out.append(os.stat(p).st_mtime_ns)
            except OSError:
                out.append(0)
        return (*out, time.time() - self._forced_ts > LIVE_PKG_TRUST_S)

    def _stop_rt_poll(self):
        if self._rt_poll_id and GLib is not None:
            GLib.source_remove(self._rt_poll_id)
            self._rt_poll_id = 0

    def _start_watch(self):
        if self._cli is not None or not os.environ.get("WAYLAND_DISPLAY") or os.environ.get("PTH_TEST"):
            return
        cli = pth_toplevels.WaylandToplevelClient()
        try:
            cli.connect(timeout=1.5)
        except OSError:
            cli.close_conn()
            self._schedule_retry()
            return
        self._cli = cli
        self._watch_id = GLib.io_add_watch(
            cli.sock.fileno(),
            GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
            self._on_wl_event,
        )

    def _stop_watch(self):
        if self._retry_id:
            GLib.source_remove(self._retry_id)
            self._retry_id = 0
        if self._watch_id:
            GLib.source_remove(self._watch_id)
            self._watch_id = 0
        if self._cli is not None:
            self._cli.close_conn()
            self._cli = None

    def _schedule_retry(self):
        if self._retry_id or not self._enabled or GLib is None:
            return

        def retry():
            self._retry_id = 0
            if self._enabled:
                self._start_watch()
                self.refresh()
            return False

        self._retry_id = GLib.timeout_add_seconds(2, retry)

    def _on_wl_event(self, _fd, cond):
        if self._cli is None:
            self._watch_id = 0
            return False
        changed = False
        if cond & GLib.IO_IN:
            try:
                changed = self._cli.pump_nonblocking()
            except OSError:
                self._cli.finished = True
        if (cond & (GLib.IO_HUP | GLib.IO_ERR)) or self._cli.finished:
            self._watch_id = 0
            self._cli.close_conn()
            self._cli = None
            self.refresh()
            self._schedule_retry()
            return False
        if changed:
            self.refresh()
        return True

    def sync_enabled(self):
        """Engedélyezi és frissíti az Android-fejléc figyelőjét (fix ablak az egyetlen mód)."""
        if not self._layer_mode or self.win is None:
            return
        self._enabled = True
        self._start_watch()
        self.refresh()

    def refresh(self, wins=None):
        if not self._layer_mode or self.win is None:
            return
        if wins is None:
            wins = self._cli.snapshot() if self._cli is not None else pth_toplevels.list_windows()
        # MRU rögzítés az aktív ablakra (pillanatkép csak háttérbe kerüléskor / Appváltó nyitásakor)
        try:
            act_w = pth_toplevels.active_window(wins)
            if act_w and not act_w.get("minimized"):
                act_aid = str(act_w.get("app_id") or "").strip()
                k = pth_thumbs.thumb_key(act_aid)
                if k and k != getattr(self, "_last_thumb_key", ""):
                    self._last_thumb_key = k
                    pth_thumbs.record_mru(k)
        except Exception:
            pass
        splash = getattr(self.app, "android_splash", None)
        exit_cover = getattr(self.app, "app_exit", None)
        if (splash is not None and splash.is_blocking_header()) or (exit_cover is not None and exit_cover.is_active()):
            return
        sw_open = bool(getattr(self.app, "app_switcher", None) and self.app.app_switcher.is_visible())
        qs_open = bool(getattr(self.app, "quick_settings", None) and self.app.quick_settings.is_visible())
        w, self._last_top_key = resolve_header_window(
            self._enabled,
            wins,
            last_top_key=self._last_top_key,
            switcher_open=sw_open,
            qs_open=qs_open,
        )
        if w is None:
            self._active_win = None
            self._stop_rt_poll()
            if self.visible:
                self.win.set_visible(False)
                self.visible = False
            return
        self._active_win = w
        self._update_content(w)
        self._last_rt_mtime = self._title_stamp()
        if not self.visible:
            self.win.set_visible(True)
            self.visible = True
        self._start_rt_poll()

    def close(self):
        self._enabled = False
        self._stop_rt_poll()
        self._stop_watch()
        if self.win is not None:
            self.win.set_visible(False)
            self.visible = False
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
