#!/usr/bin/env python3
"""Pi5 Touch Home – Android beállítások aloldal (Beállítások › Android).

Tartalma:
  - Állapot, indítás / ébresztés / leállítás, automatikus indítás
  - Alvó Android időzítő (Ki / 5 / 10 / 30 perc, alap 10; lejátszás alatt nem fagyaszt)
  - Appankénti megjelenés (Fekvő (teljes) / Álló (telefon) ablakmód)
  - Közös mappa (~/Könyvtár) és közös vágólap állapota
  - Letiltott rendszerappok listája egyenkénti „Visszakapcsolás” gombbal
"""
import os
import shutil
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

import android as pth_android  # noqa: E402
import settings as pth_settings  # noqa: E402

SLEEP_CHOICES = (
    (0, "Ki"),
    (5, "5 perc"),
    (10, "10 perc"),
    (30, "30 perc"),
)


def _line(text="", css=("info-s", "mono"), xalign=0.0, **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=xalign,
        ellipsize=Pango.EllipsizeMode.END,
        width_chars=1, max_width_chars=1, **kw,
    )


def _wrap(text="", css=("info-s", "mono"), xalign=0.0, **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=xalign,
        wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
        width_chars=1, max_width_chars=1, **kw,
    )


def _sect(title, box):
    box.append(_line(title, ("key", "mono", "sect")))


def _waydroid_gicons():
    """Csomagnév → GIcon a waydroid.*.desktop bejegyzésekből. Háttérszálon hívandó:
    a Gio.AppInfo.get_all() az összes .desktop fájlt bejárja."""
    gicon_map = {}
    for a in Gio.AppInfo.get_all():
        aid = a.get_id() or ""
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            gicon_map[aid[len("waydroid."):].removesuffix(".desktop")] = a.get_icon()
    return gicon_map


_HAS_WL_CLIPBOARD = False


def _has_wl_clipboard():
    # A PATH bejárása csak addig, amíg nincs meg (a megtalált eszköz nem tűnik el);
    # így az 5 mp-es frissítés nem stat-ol minden alkalommal.
    global _HAS_WL_CLIPBOARD
    if not _HAS_WL_CLIPBOARD:
        _HAS_WL_CLIPBOARD = bool(shutil.which("wl-copy") and shutil.which("wl-paste"))
    return _HAS_WL_CLIPBOARD


class AndroidUI:
    """Beállítások › Android oldal kezelése."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.px = m.px
        self._tick_src = 0
        self._state = "stopped"
        self._apps_sig = None
        self._disabled_sig = None
        self._apps_cache = []
        self._busy = False
        self._refreshing = False
        self._lib_state = None  # None = még nem ismert (háttérszál tölti)
        self._gicon_map = None  # waydroid app ikonok (háttérszál tölti)
        self._gicon_pkgs = None  # az ikontérkép ehhez az applistához készült

    def add_pages(self, stack):
        stack.add_named(self._build_page(), "android_cfg")

    def menu_summary(self):
        if not pth_android.is_installed():
            return "Nincs telepítve"
        st = getattr(self.app, "android", "?")
        st_txt = {
            "running": "Fut",
            "frozen": "Alszik",
            "stopped": "Áll",
            "unknown": "Nem válaszol",
        }.get(st, "Telepítve")
        and_cfg = self.m.SETTINGS.get("android") or {}
        sm = int(and_cfg.get("sleep_minutes", 10))
        sleep_txt = "alvás Ki" if sm <= 0 else f"alvás {sm} p"
        dpi = pth_android.recommended_density()
        return f"{st_txt} · {sleep_txt} · {dpi} dpi"

    def _build_page(self):
        px = self.px
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(16),
            css_classes=["page"], margin_start=px(56), margin_end=px(56),
            margin_top=px(30), margin_bottom=px(24),
        )
        head = Gtk.Box(spacing=px(2))
        back = Gtk.Button(label="← Vissza", css_classes=["back"])
        back.connect("clicked", lambda *_: self.app.go_back("settings"))
        head.append(back)
        head.append(_line("Android", ("page-title",), hexpand=True, margin_start=px(28)))
        page.append(head)

        self.status_lbl = _line("", ("status", "mono"))
        page.append(self.status_lbl)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=False,
        )
        scroll.set_kinetic_scrolling(True)
        scroll.set_overlay_scrolling(True)
        scroll.set_child(content)
        page.append(scroll)

        # 1. Állapot és műveletek
        _sect("ÁLLAPOT ÉS MŰVELETEK", content)
        self.state_lbl = _wrap("…", ("info-s", "mono"))
        content.append(self.state_lbl)

        act_row = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.power_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.power_btn, "Android indítása")
        self.power_btn.connect("clicked", lambda *_: self._toggle_power())
        self.auto_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.auto_btn, "Automatikus indítás: Ki")
        self.auto_btn.connect("clicked", lambda *_: self._toggle_autostart())
        act_row.append(self.power_btn)
        act_row.append(self.auto_btn)
        content.append(act_row)

        # 2. Alvó Android
        _sect("ALVÓ ANDROID", content)
        content.append(_wrap(
            "Ha ennyi ideig nincs előtérben Android-ablak, a Waydroid lefagyasztódik (nem fogyaszt CPU-t). "
            "Zene vagy videó lejátszása közben nem alszik el; koppintásra gyorsan ébred.",
            ("info-s", "mono", "dim"),
        ))
        srow = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.sleep_btns = {}
        for mins, lbl in SLEEP_CHOICES:
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, lbl)
            b.connect("clicked", lambda _b, v=mins: self._set_sleep(v))
            self.sleep_btns[mins] = b
            srow.append(b)
        content.append(srow)

        # 3. Appankénti megjelenés
        _sect("APPANKÉNTI MEGJELENÉS", content)
        content.append(_wrap(
            "Az Android appok egyetlen ablakban nyílnak. Az „Álló (telefon)” mód 9:16-os, "
            "középre igazított ablakot használ, mellette látható marad a kezdőlap; a módváltás "
            "a futó alkalmazáson is azonnal érvénybe lép.",
            ("info-s", "mono", "dim"),
        ))
        self.apps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4), margin_top=px(4))
        content.append(self.apps_box)

        # 4. Közös mappa és vágólap
        _sect("KÖZÖS MAPPA ÉS VÁGÓLAP", content)
        self.share_lbl = _wrap("…", ("info-s", "mono"))
        content.append(self.share_lbl)

        # 5. Letiltott alkalmazások (Takarítás)
        _sect("LETILTOTT ALKALMAZÁSOK (TAKARÍTÁS)", content)
        content.append(_wrap(
            "A felesleges gyári Android appok le vannak tiltva (nem törölve). "
            "Amit itt visszakapcsolsz, azt a rendszer később sem tiltja le újra.",
            ("info-s", "mono", "dim"),
        ))
        self.disabled_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4), margin_top=px(4))
        content.append(self.disabled_box)

        return page

    def on_show(self, _name=None):
        self.refresh(slow=True, delay_ms=40)
        if not self._tick_src:
            self._tick_src = GLib.timeout_add_seconds(5, self._tick)

    def _tick(self):
        if self.app.stack.get_visible_child_name() != "android_cfg":
            self._tick_src = 0
            return False
        self.refresh(slow=True)
        return True

    def refresh(self, slow=False, delay_ms=0):
        self._refresh_settings_widgets()
        self._refresh_share_info()
        self._refresh_disabled_list()
        if slow:
            self._refresh_live_async(delay_ms)

    def _refresh_settings_widgets(self):
        and_cfg = self.m.SETTINGS.get("android") or {}
        auto_on = bool(and_cfg.get("autostart", False))
        installed = pth_android.is_installed()
        self.auto_btn.set_sensitive(installed)
        self.m.btn_label(
            self.auto_btn,
            "Automatikus indítás: Be" if auto_on else "Automatikus indítás: Ki",
        )
        if auto_on and installed:
            self.auto_btn.add_css_class("on")
        else:
            self.auto_btn.remove_css_class("on")

        sm = int(and_cfg.get("sleep_minutes", 10))
        for mins, b in self.sleep_btns.items():
            if mins == sm:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

    def _refresh_live_async(self, delay_ms=0):
        # Egyszerre csak egy lekérdezés fusson (a waydroid status / app list lassú lehet)
        if self._refreshing:
            return
        self._refreshing = True
        gicon_pkgs = self._gicon_pkgs

        def work():
            st, apps, lib, dims, gicons = "unknown", [], None, None, None
            try:
                st = pth_android.detailed_status()
                apps = pth_android.list_installed_apps(query_waydroid=(st == "running"))
                # /proc/self/mountinfo + realpath: csak itt, a háttérszálon
                lib = pth_android.library_mount_state()
                dims = pth_android.client_dimensions()
                # A .desktop adatbázis bejárása (Gio.AppInfo.get_all) csak akkor, ha az
                # applista változott (az 5 mp-es frissítés ne járja be újra és újra)
                pkgs = frozenset(a["package"] for a in apps)
                if pkgs != gicon_pkgs:
                    gicons = (pkgs, _waydroid_gicons())
            except Exception:  # noqa: BLE001
                pass
            GLib.idle_add(self._apply_live_data, st, apps, lib, dims, gicons)

        def start():
            threading.Thread(target=work, daemon=True).start()
            return False
        if delay_ms:
            # oldalmegnyitáskor az első frame után indul (ne versenyezzen a rajzolással)
            GLib.timeout_add(delay_ms, start)
        else:
            start()

    def _op_busy(self):
        return self._busy or bool(getattr(self.app, "_android_op_busy", False))

    def _apply_live_data(self, st, apps, lib=None, dims=None, gicons=None):
        self._refreshing = False
        self._state = st
        self._apps_cache = apps
        if lib is not None:
            self._lib_state = lib
        if gicons is not None:
            self._gicon_pkgs, self._gicon_map = gicons
            self._apps_sig = None     # új ikonok: a lista újrarajzolódik
        self.app.android = st
        if self.app.stack.get_visible_child_name() != "android_cfg":
            # elnavigáltak: az elavult eredmény nem ír a rejtett oldalra (megnyitáskor frissül)
            self._apps_sig = None
            return False
        if dims is None:
            dims = pth_android.client_dimensions()
        w, client_h, _dock_h, _bar_h = dims
        dpi = pth_android.density_for_window(w, client_h)
        st_txt = {
            "running": "Fut (aktív)",
            "frozen": "Alszik (lefagyasztva, 0% CPU)",
            "stopped": "Leállítva",
            "not_installed": "Nincs telepítve",
            "unknown": "Nem válaszol (újra ellenőrzöm…)",
        }.get(st, st)
        self.state_lbl.set_label(
            f"Állapot: {st_txt} · Android {w}×{client_h} px · számolt sűrűség: {dpi} dpi"
        )
        if st == "not_installed":
            self.m.btn_label(self.power_btn, "Android nincs telepítve")
            self.power_btn.set_sensitive(False)
            self.power_btn.remove_css_class("danger")
        elif st == "running":
            self.m.btn_label(self.power_btn, "Android leállítása")
            self.power_btn.set_sensitive(not self._op_busy())
            self.power_btn.add_css_class("danger")
        elif st == "frozen":
            self.m.btn_label(self.power_btn, "Android ébresztése")
            self.power_btn.set_sensitive(not self._op_busy())
            self.power_btn.remove_css_class("danger")
        elif st == "unknown":
            # Nem válaszoló konténer: a leállítás ébresztéssel kezdődik, így az a biztonságos művelet
            self.m.btn_label(self.power_btn, "Android leállítása")
            self.power_btn.set_sensitive(not self._op_busy())
            self.power_btn.add_css_class("danger")
        else:
            self.m.btn_label(self.power_btn, "Android indítása")
            self.power_btn.set_sensitive(not self._op_busy())
            self.power_btn.remove_css_class("danger")

        self._refresh_share_info()
        self._refresh_app_modes_list(apps)
        return False

    def _refresh_share_info(self):
        # A csatolás állapotát (mountinfo) a háttérszál olvassa (_refresh_live_async),
        # itt csak a legutóbbi eredményt írjuk ki – a főszál nem jár be /proc fájlokat.
        lib_dir = pth_settings.library_dir()
        lib = self._lib_state
        where = f"Közös mappa: {lib_dir} ↔ Belső tárhely › Könyvtár"
        if self._state == "not_installed":
            lib_txt = f"Közös mappa: {lib_dir} (Android nincs telepítve)"
        elif lib is None:
            lib_txt = f"{where} (ellenőrzés…)"
        elif lib == "idmap":
            lib_txt = f"{where} (csatolva, Androidból írható)"
        elif lib == "bindfs":
            lib_txt = f"{where} (csatolva bindfs-sel, Androidból írható)"
        elif lib == "plain":
            lib_txt = (f"{where} (csatolva, de UID-leképezés nélkül: Androidból csak olvasható – "
                       "indítsd újra az Androidot)")
        elif lib == "failed":
            lib_txt = (f"{where} (a csatolás NEM sikerült: a kernel nem támogatja az idmap-et "
                       "és nincs bindfs)")
        else:
            lib_txt = f"{where} (Android indításakor csatolódik)"
        has_wl = _has_wl_clipboard()
        clip_txt = "Közös vágólap: aktív (Linux ↔ Android szöveg)" if has_wl else "Közös vágólap: wl-clipboard telepítése szükséges (config.sh)"
        self.share_lbl.set_label(f"{lib_txt}\n{clip_txt}")

    def _icon_for_app(self, item, gicon_map):
        sz = self.px(44)
        p = item.get("icon") or ""
        if p and os.path.isfile(p):
            img = Gtk.Image.new_from_file(p)
        elif item["package"] in gicon_map and gicon_map[item["package"]] is not None:
            img = Gtk.Image.new_from_gicon(gicon_map[item["package"]])
        else:
            img = Gtk.Image.new_from_icon_name("application-x-executable")
        img.set_pixel_size(sz)
        return img

    def _refresh_app_modes_list(self, apps):
        and_cfg = self.m.SETTINGS.get("android") or {}
        keep = set(and_cfg.get("keep_enabled_apps") or [])
        modes = and_cfg.get("app_modes") or {}

        # Csak az engedélyezett (nem letiltott) és nem belső Android appok jelennek meg
        visible_apps = [
            a for a in apps
            if a["package"] not in pth_android.HIDDEN_INTERNAL_PACKAGES
            and not (a["package"] in pth_android.DEFAULT_DISABLED_MAP and a["package"] not in keep)
        ]
        # Ha a főképernyőn/beállításokban szerepel Android csempe, de még nincs .desktop fájlja, vegyük fel
        known_pkgs = {a["package"] for a in visible_apps}
        for t in self.m.SETTINGS.get("tiles", []):
            if t.get("type") == "android" and t.get("package"):
                pkg = str(t["package"]).strip()
                if pkg and pkg not in known_pkgs:
                    visible_apps.append({
                        "package": pkg,
                        "name": str(t.get("name") or pkg),
                        "icon": "",
                        "no_display": False,
                    })
                    known_pkgs.add(pkg)

        visible_apps.sort(key=lambda a: (a.get("no_display", False), a["name"].lower()))
        sig = tuple((a["package"], a["name"], modes.get(a["package"], "landscape")) for a in visible_apps)
        if sig == self._apps_sig:
            return
        self._apps_sig = sig
        self.m.clear(self.apps_box)

        if not visible_apps:
            self.apps_box.append(_wrap(
                "Még nincs felismert Android alkalmazás (indítsd el egyszer az Androidot).",
                ("info-s", "mono", "dim"),
            ))
            return

        # a háttérszál (_refresh_live_async) által összegyűjtött ikonok
        gicon_map = self._gicon_map or {}

        px = self.px
        for item in visible_apps:
            pkg = item["package"]
            mode = modes.get(pkg, "landscape")
            row = Gtk.Box(spacing=px(8), css_classes=["tile-row"])
            hb = Gtk.Box(spacing=px(12), hexpand=True, valign=Gtk.Align.CENTER,
                         margin_start=px(14), margin_end=px(8))
            hb.append(self._icon_for_app(item, gicon_map))
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
            vb.append(_line(item["name"], ("menu-title",)))
            vb.append(_line(pkg, ("info-s", "mono", "dim")))
            hb.append(vb)
            row.append(hb)

            b_land = Gtk.Button(css_classes=["chip"] + (["on"] if mode == "landscape" else []),
                                width_request=px(260))
            self.m.btn_label(b_land, "Fekvő (teljes)")
            b_land.connect("clicked", lambda _b, p=pkg, n=item["name"]: self._set_app_mode(p, n, "landscape"))
            row.append(b_land)

            b_port = Gtk.Button(css_classes=["chip"] + (["on"] if mode == "portrait" else []),
                                width_request=px(260))
            self.m.btn_label(b_port, "Álló (telefon)")
            b_port.connect("clicked", lambda _b, p=pkg, n=item["name"]: self._set_app_mode(p, n, "portrait"))
            row.append(b_port)

            self.apps_box.append(row)

    def _refresh_disabled_list(self):
        keep = set((self.m.SETTINGS.get("android") or {}).get("keep_enabled_apps") or [])
        disabled = [(pkg, lbl) for pkg, lbl in pth_android.DEFAULT_DISABLED_APPS if pkg not in keep]
        sig = tuple(disabled)
        if sig == self._disabled_sig:
            return
        self._disabled_sig = sig
        self.m.clear(self.disabled_box)

        if not disabled:
            self.disabled_box.append(_wrap(
                "Jelenleg minden gyári alkalmazás engedélyezve van.",
                ("info-s", "mono", "dim"),
            ))
            return

        px = self.px
        for pkg, lbl in disabled:
            row = Gtk.Box(spacing=px(8), css_classes=["tile-row"])
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2),
                         hexpand=True, valign=Gtk.Align.CENTER,
                         margin_start=px(16), margin_end=px(8))
            vb.append(_line(lbl, ("menu-title",)))
            vb.append(_line(pkg, ("info-s", "mono", "dim")))
            row.append(vb)
            btn = Gtk.Button(css_classes=["chip", "on"], width_request=px(260))
            self.m.btn_label(btn, "Visszakapcsolás")
            btn.connect("clicked", lambda _b, p=pkg, l=lbl: self._reenable_app(p, l))
            row.append(btn)
            self.disabled_box.append(row)

    def _toggle_power(self):
        if self._op_busy():
            return
        if self._state in ("running", "unknown"):
            self.app._android_stop()
        elif self._state == "frozen":
            if not self.app.android_op_begin():
                return
            self._busy = True
            self.status_lbl.set_label("Android ébresztése…")
            def work():
                ok = False
                try:
                    ok = pth_android.unfreeze()
                finally:
                    GLib.idle_add(self._after_wake, ok)
            threading.Thread(target=work, daemon=True).start()
        elif self._state == "stopped":
            self.app._android_start()

    def _after_wake(self, ok):
        self._busy = False
        self.status_lbl.set_label("Android felébresztve" if ok else "Android ébresztése sikertelen")
        if getattr(self.app, "android_sleep", None) is not None:
            self.app.android_sleep.reset_activity()
        self.app.android_op_end()
        self.refresh(slow=True)
        return False

    def _toggle_autostart(self):
        and_cfg = self.m.SETTINGS.setdefault("android", {})
        new_val = not bool(and_cfg.get("autostart", False))
        and_cfg["autostart"] = new_val
        pth_settings.save(self.m.SETTINGS)
        self._refresh_settings_widgets()
        self.status_lbl.set_label(
            "Android automatikus indítása bekapcsolva (kezdőlap után indul)" if new_val
            else "Android automatikus indítása kikapcsolva"
        )

    def _set_sleep(self, mins):
        and_cfg = self.m.SETTINGS.setdefault("android", {})
        and_cfg["sleep_minutes"] = int(mins)
        pth_settings.save(self.m.SETTINGS)
        if getattr(self.app, "android_sleep", None) is not None:
            self.app.android_sleep.reset_activity()
        self._refresh_settings_widgets()
        if mins <= 0:
            self.status_lbl.set_label("Alvó Android kikapcsolva (nem fagyasztja le)")
        else:
            self.status_lbl.set_label(f"Alvó Android beállítva: {mins} perc inaktivitás után")

    def _set_app_mode(self, pkg, name, mode):
        and_cfg = self.m.SETTINGS.setdefault("android", {})
        modes = and_cfg.setdefault("app_modes", {})
        if mode == "landscape":
            modes.pop(pkg, None)
        else:
            modes[pkg] = "portrait"
        pth_settings.save(self.m.SETTINGS)
        self._apps_sig = None
        self._refresh_app_modes_list(self._apps_cache)
        mode_hu = "Álló (telefon, 9:16)" if mode == "portrait" else "Fekvő (teljes)"
        self.status_lbl.set_label(f"{name}: {mode_hu} mentve · indításkor érvényes")
        if not os.environ.get("PTH_TEST"):
            def work():
                st = pth_android.detailed_status()
                if st not in ("running", "frozen") or not pth_android.waydroid_window_id():
                    return
                if st == "frozen":
                    # Alvó Androidot csak akkor ébresztünk, ha tényleg ez az app van az ablakban
                    # (az utolsó ismert ablakállapotból); különben feleslegesen ébren maradna.
                    act_pkg = str(pth_android.get_runtime_state().get("package") or "").strip()
                else:
                    act_pkg = pth_android.active_android_package()
                if act_pkg == pkg:
                    # A root android-window apply maga ébreszt (és hibánál visszafagyaszt)
                    ok = pth_android.apply_app_window(pkg, mode=mode)
                    GLib.idle_add(self._after_mode_apply, name, mode_hu, ok)
            threading.Thread(target=work, daemon=True).start()

    def _after_mode_apply(self, name, mode_hu, ok):
        if ok:
            self.status_lbl.set_label(f"{name}: {mode_hu} beállítva (azonnal érvényes)")
        return False

    def _reenable_app(self, pkg, label):
        and_cfg = self.m.SETTINGS.setdefault("android", {})
        keep = list(and_cfg.get("keep_enabled_apps") or [])
        if pkg not in keep:
            keep.append(pkg)
            and_cfg["keep_enabled_apps"] = keep
            pth_settings.save(self.m.SETTINGS)
        self._disabled_sig = None
        self._apps_sig = None
        self._refresh_disabled_list()
        self.status_lbl.set_label(f"{label} visszakapcsolása…")

        def work():
            ok = True
            if pth_android.detailed_status() in ("running", "frozen"):
                ok = pth_android.set_app_enabled(pkg, True)
            GLib.idle_add(self._after_reenable, label, ok)
        threading.Thread(target=work, daemon=True).start()

    def _after_reenable(self, label, ok):
        if ok:
            self.status_lbl.set_label(f"{label} visszakapcsolva (nem lesz újra letiltva)")
        else:
            self.status_lbl.set_label(f"{label} megjegyezve (következő Android-indításkor bekapcsol)")
        self._refresh_live_async()
        return False
