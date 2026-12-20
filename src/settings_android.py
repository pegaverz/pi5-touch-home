#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Android (v0.3).

Állapot és indítás / ébresztés / leállítás, automatikus indítás, alvó Android, képsűrűség
(a kijelző méretéből számolva), közös mappa és vágólap. Aloldalak: „Alkalmazások”
(appankénti ablakmód: Fekvő / Álló) és „Gyári alkalmazások” (a takarításkor letiltott
gyári appok egyenként ki- és bekapcsolhatók). A Waydroid lekérdezések háttérszálon futnak,
egyszerre legfeljebb egy.
"""
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import android as pth_android  # noqa: E402
import android_ui as pth_android_ui  # noqa: E402
import ds  # noqa: E402
import settings as pth_settings  # noqa: E402
from settings_home import android_icon  # noqa: E402

SLEEP_CHOICES = ((0, "Ki"), (5, "5 perc"), (10, "10 perc"), (30, "30 perc"))
MODES = (("landscape", "Fekvő"), ("portrait", "Álló"))
STATE_TXT = {
    "running": "Fut",
    "frozen": "Alszik (lefagyasztva, 0% CPU)",
    "stopped": "Leállítva",
    "initializing": "Előkészítés folyamatban (háttérben készül…)",
    "not_installed": "Nincs telepítve",
    "unknown": "Nem válaszol, újra ellenőrzöm…",
}


class AndroidCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._state = "stopped"
        self._apps = []
        self._apps_sig = None
        self._lib = None
        self._dims = None
        self._gicons = {}
        self._gicon_pkgs = None
        self._refreshing = False
        self._busy = False
        self.nav = ds.NavStack("root", self._build_root())
        self.nav.add("alkalmazasok", self._build_apps())
        self.nav.add("gyari", self._build_factory())

    # ------------------------------------------------------------------ gyökér
    def _build_root(self):
        page = ds.Page("Android")
        self.page = page
        plate = page.section("Állapot")
        self.power_btn = ds.button("Indítás", self._toggle_power, kind="primary")
        self.state_row = ds.Row("Android", "…", trailing=self.power_btn)
        plate.append(self.state_row.widget)
        self.auto_row = ds.SwitchRow("Automatikus indítás",
                                     "A kezdőlap betöltése után magától elindul",
                                     on_toggle=self._auto_set)
        plate.append(self.auto_row.widget)

        plate = page.section("Alvó Android")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        self.sleep_choice = ds.Choice(SLEEP_CHOICES, 10, self._sleep_set)
        cell.append(self.sleep_choice.widget)
        cell.append(ds.text("Ha ennyi ideig nincs előtérben Android-ablak, a Waydroid "
                            "lefagyasztódik, és nem fogyaszt processzort. Zene vagy videó "
                            "közben nem alszik el, koppintásra gyorsan ébred.",
                            ("ds-row-sub",)))
        plate.append(cell)

        plate = page.section("Megjelenés")
        self.dpi_row = ds.Row("Képsűrűség", "A kijelző mérete és felbontása alapján számolva",
                              value="…")
        plate.append(self.dpi_row.widget)
        self.fixed_row = ds.SwitchRow(
            "Fix, mindig teljes méretű ablak",
            "Az Android mindig teljes méretben fut; kicsinyítés és osztott nézet nélkül",
            on_toggle=self._fixed_set,
        )
        plate.append(self.fixed_row.widget)
        self.apps_row = ds.nav_row("Alkalmazások ablakmódja",
                                   "Appanként fekvő (teljes) vagy álló (telefon, 9:16)",
                                   value="…", on_tap=lambda: self.f.push("alkalmazasok"))
        plate.append(self.apps_row.widget)

        plate = page.section("Közös mappa és vágólap")
        self.lib_row = ds.Row("Közös mappa", str(pth_settings.library_dir()), value="…")
        plate.append(self.lib_row.widget)
        self.clip_row = ds.Row("Közös vágólap", "Szöveg másolása Linux és Android között",
                               value="…")
        plate.append(self.clip_row.widget)

        plate = page.section("Gyári alkalmazások")
        self.factory_row = ds.nav_row("Gyári alkalmazások",
                                      "A felesleges gyári appok le vannak tiltva (nem törölve)",
                                      value="…", on_tap=lambda: self.f.push("gyari"))
        plate.append(self.factory_row.widget)
        return page.widget

    def on_show(self):
        self._settings_ui()
        self._share_ui()
        self._factory_summary()
        self.refresh_live(delay_ms=40)

    def on_sub(self, sub):
        if sub == "alkalmazasok":
            self._apps_sig = None
            self._render_apps()
        elif sub == "gyari":
            self._render_factory()

    def tick(self):
        self.refresh_live()

    def set_status(self, text):
        """A launcher Android-műveletei (indítás / leállítás) is ide írnak."""
        self.page.set_busy(bool(getattr(self.app, "_android_op_busy", False)) or self._busy,
                           text)

    # ------------------------------------------------------------------ élő adatok
    def refresh_live(self, delay_ms=0):
        if self._refreshing:
            return
        self._refreshing = True
        gicon_pkgs = self._gicon_pkgs

        def work():
            st, apps, lib, dims, gicons = "unknown", [], None, None, None
            try:
                st = pth_android.detailed_status()
                apps = pth_android.list_installed_apps(query_waydroid=(st == "running"))
                lib = pth_android.library_mount_state()
                dims = pth_android.client_dimensions()
                pkgs = frozenset(a["package"] for a in apps)
                if pkgs != gicon_pkgs:
                    gicons = (pkgs, pth_android_ui._waydroid_gicons())
            except Exception:  # noqa: BLE001
                pass
            GLib.idle_add(self._apply, st, apps, lib, dims, gicons)

        def start():
            threading.Thread(target=work, daemon=True).start()
            return False
        if delay_ms:
            GLib.timeout_add(delay_ms, start)
        else:
            start()

    def _apply(self, st, apps, lib, dims, gicons):
        self._refreshing = False
        self._state = st
        self.app.android = st
        self._apps = apps
        if lib is not None:
            self._lib = lib
        if dims is not None:
            self._dims = dims
        if gicons is not None:
            self._gicon_pkgs, self._gicons = gicons
            self._apps_sig = None
        self._state_ui()
        self._share_ui()
        fixed = bool(((self.m.SETTINGS.get("android") or {}).get("fixed_window", True)))
        self.apps_row.set_value("Fix teljes méret" if fixed else f"{len(self._visible_apps())} app")
        if self.nav.current() == "alkalmazasok":
            self._render_apps()
        return False

    def _op_busy(self):
        return self._busy or bool(getattr(self.app, "_android_op_busy", False))

    def _state_ui(self):
        st = self._state
        busy = self._op_busy()
        if self._dims:
            w, h, _d, _b = self._dims
            dpi = pth_android.density_for_window(w, h)
            self.dpi_row.set_value(f"{dpi} dpi")
            self.dpi_row.set_subtitle(f"Android-ablak {w}×{h} px, a kijelző mérete és "
                                      "felbontása alapján számolva")
        st_sub = STATE_TXT.get(st, st)
        if st == "initializing":
            info = pth_android.init_status_info() or {}
            if info.get("message"):
                st_sub = info["message"]
        self.state_row.set_subtitle(st_sub)
        b = self.power_btn
        for c in ("is-primary", "is-danger"):
            b.remove_css_class(c)
        if st == "not_installed":
            text, kind, sens = "Nincs telepítve", None, False
        elif st == "initializing":
            text, kind, sens = "Készül…", None, False
        elif st in ("running", "unknown"):
            text, kind, sens = "Leállítás", "is-danger", not busy
        elif st == "frozen":
            text, kind, sens = "Ébresztés", "is-primary", not busy
        else:
            text, kind, sens = "Indítás", "is-primary", not busy
        ds.set_button_text(b, text)
        if kind:
            b.add_css_class(kind)
        b.set_sensitive(sens)
        self.auto_row.widget.set_sensitive(st not in ("not_installed", "initializing"))
        self.page.set_busy(busy or st == "initializing")

    def _settings_ui(self):
        cfg = self.m.SETTINGS.get("android") or {}
        self.auto_row.set_active(bool(cfg.get("autostart", False)))
        fixed = bool(cfg.get("fixed_window", True))
        self.fixed_row.set_active(fixed)
        self.apps_row.widget.set_sensitive(not fixed)
        sm = int(cfg.get("sleep_minutes", 10))
        self.sleep_choice.set_selected(sm if sm in dict(SLEEP_CHOICES) else None)

    def _share_ui(self):
        lib = self._lib
        if self._state == "not_installed":
            val, sub = "Nincs Android", None
        elif lib is None:
            val, sub = "Ellenőrzés…", None
        elif lib in ("idmap", "bindfs"):
            val, sub = "Csatolva", "Androidból is írható (Belső tárhely › Könyvtár)"
        elif lib == "plain":
            val, sub = "Csak olvasható", "UID-leképezés nélkül csatolva: indítsd újra az Androidot"
        elif lib == "failed":
            val, sub = "Hiba", "A kernel nem támogatja az idmap-et, és nincs bindfs"
        else:
            val, sub = "Indításkor csatolódik", None
        self.lib_row.set_value(val)
        self.lib_row.set_subtitle(f"{pth_settings.library_dir()}" + (f" – {sub}" if sub else ""))
        has = pth_android_ui._has_wl_clipboard()
        self.clip_row.set_value("Aktív" if has else "Hiányzik")
        self.clip_row.set_subtitle("Szöveg másolása Linux és Android között" if has
                                   else "A wl-clipboard csomag kell hozzá (config.sh telepíti)")

    # ------------------------------------------------------------------ műveletek
    def _toggle_power(self):
        if self._op_busy():
            return
        if self._state in ("running", "unknown"):
            self.app._android_stop()
        elif self._state == "frozen":
            if not self.app.android_op_begin():
                return
            self._busy = True
            self.set_status("Android ébresztése…")

            def work():
                ok = False
                try:
                    ok = pth_android.unfreeze()
                finally:
                    GLib.idle_add(self._after_wake, ok)
            threading.Thread(target=work, daemon=True).start()
        elif self._state == "stopped":
            self.app._android_start()
        self._state_ui()

    def _after_wake(self, ok):
        self._busy = False
        if getattr(self.app, "android_sleep", None) is not None:
            self.app.android_sleep.reset_activity()
        self.app.android_op_end()
        self.set_status("Android felébresztve" if ok else "Az ébresztés nem sikerült")
        self.refresh_live()
        return False

    def _auto_set(self, on):
        self.m.SETTINGS.setdefault("android", {})["autostart"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        self.page.set_status("A kezdőlap után magától elindul" if on
                             else "Csak kérésre indul (csempe vagy Indítás gomb)")

    def _fixed_set(self, on):
        on = bool(on)
        self.m.SETTINGS.setdefault("android", {})["fixed_window"] = on
        pth_settings.save(self.m.SETTINGS)
        self.apps_row.widget.set_sensitive(not on)
        self.apps_row.set_value("Fix teljes méret" if on else f"{len(self._visible_apps())} app")
        self.page.set_status("Fix, teljes méretű Android-ablak bekapcsolva" if on
                             else "Fix Android-ablak kikapcsolva (appankénti ablakmód)")
        if hasattr(self.app, "sync_android_header"):
            self.app.sync_android_header()
        if os.environ.get("PTH_TEST"):
            return

        def work():
            try:
                import display as pth_display
                pth_display.cmd_window_rules()
                pth_android.sync_tune()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=work, daemon=True).start()

    def _sleep_set(self, mins):
        self.m.SETTINGS.setdefault("android", {})["sleep_minutes"] = int(mins)
        pth_settings.save(self.m.SETTINGS)
        if getattr(self.app, "android_sleep", None) is not None:
            self.app.android_sleep.reset_activity()
        self.page.set_status("Az Android nem alszik el" if mins <= 0
                             else f"{mins} perc után elalszik")

    # ------------------------------------------------------------------ alkalmazások
    def _build_apps(self):
        page = ds.Page("Alkalmazások")
        self.apps_page = page
        self.apps_plate = page.section("Ablakmód appanként")
        page.note("Az Android appok egyetlen ablakban nyílnak. Álló módban 9:16-os, középre "
                  "igazított ablakot kapnak, mellette látszik a kezdőlap. A váltás a futó "
                  "appon is azonnal érvényes.")
        return page.widget

    def _visible_apps(self):
        cfg = self.m.SETTINGS.get("android") or {}
        keep = set(cfg.get("keep_enabled_apps") or [])
        out = [a for a in self._apps
               if a["package"] not in pth_android.HIDDEN_INTERNAL_PACKAGES
               and not (a["package"] in pth_android.DEFAULT_DISABLED_MAP and a["package"] not in keep)]
        known = {a["package"] for a in out}
        for t in self.m.SETTINGS.get("tiles", []):
            pkg = str(t.get("package") or "").strip()
            if t.get("type") == "android" and pkg and pkg not in known:
                out.append({"package": pkg, "name": str(t.get("name") or pkg), "icon": "",
                            "no_display": False})
                known.add(pkg)
        out.sort(key=lambda a: (a.get("no_display", False), a["name"].lower()))
        return out

    def _render_apps(self):
        apps = self._visible_apps()
        modes = (self.m.SETTINGS.get("android") or {}).get("app_modes") or {}
        sig = tuple((a["package"], a["name"], modes.get(a["package"], "landscape")) for a in apps)
        if sig == self._apps_sig:
            return
        self._apps_sig = sig
        ds.clear_box(self.apps_plate)
        if not apps:
            self.apps_plate.append(ds.Row("Még nincs felismert Android app",
                                          "Indítsd el egyszer az Androidot").widget)
            return
        for a in apps:
            pkg = a["package"]
            info = {"icon": a.get("icon") or "", "gicon": self._gicons.get(pkg)}
            ch = ds.Choice(MODES, modes.get(pkg, "landscape"),
                           lambda mode, p=pkg, n=a["name"]: self._set_mode(p, n, mode))
            ch.widget.add_css_class("is-compact")
            row = ds.Row(a["name"], pkg, trailing=ch.widget,
                         leading=android_icon(info, ds.dp(36)))
            self.apps_plate.append(row.widget)

    def _set_mode(self, pkg, name, mode):
        cfg = self.m.SETTINGS.setdefault("android", {})
        modes = cfg.setdefault("app_modes", {})
        if mode == "landscape":
            modes.pop(pkg, None)
        else:
            modes[pkg] = "portrait"
        pth_settings.save(self.m.SETTINGS)
        mode_hu = "álló (telefon, 9:16)" if mode == "portrait" else "fekvő (teljes)"
        self.apps_page.set_status(f"{name}: {mode_hu}, indításkor érvényes")
        if os.environ.get("PTH_TEST"):
            return

        def work():
            st = pth_android.detailed_status()
            if st not in ("running", "frozen") or not pth_android.waydroid_window_id():
                return
            if st == "frozen":
                act = str(pth_android.get_runtime_state().get("package") or "").strip()
            else:
                act = pth_android.active_android_package()
            if act == pkg:
                ok = pth_android.apply_app_window(pkg, mode=mode)
                if ok:
                    GLib.idle_add(lambda: (self.apps_page.set_status(
                        f"{name}: {mode_hu}, azonnal érvényes"), False)[1])
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ gyári appok
    def _build_factory(self):
        page = ds.Page("Gyári alkalmazások")
        self.factory_page = page
        page.note("A takarítás a felesleges gyári appokat letiltja (nem törli). Amit itt "
                  "bekapcsolsz, azt a rendszer később sem tiltja le újra; kikapcsolva újra "
                  "letiltódik. Az Android leállított állapotában a következő indításkor "
                  "érvényes.")
        self.factory_plate = page.section("Letiltható gyári appok")
        self.factory_rows = {}
        for pkg, lbl in pth_android.DEFAULT_DISABLED_APPS:
            row = ds.SwitchRow(lbl, pkg, on_toggle=lambda on, p=pkg, n=lbl: self._factory_set(p, n, on))
            self.factory_rows[pkg] = row
            self.factory_plate.append(row.widget)
        plate = page.section("Mindig bekapcsolva")
        for _pkg, lbl in pth_android.KEPT_CORE_APPS:
            plate.append(ds.Row(lbl, value="Bekapcsolva").widget)
        return page.widget

    def _keep(self):
        return set((self.m.SETTINGS.get("android") or {}).get("keep_enabled_apps") or [])

    def _factory_summary(self):
        keep = self._keep()
        on = sum(1 for p, _l in pth_android.DEFAULT_DISABLED_APPS if p in keep)
        self.factory_row.set_value(f"{on} / {len(pth_android.DEFAULT_DISABLED_APPS)} bekapcsolva")

    def _render_factory(self):
        keep = self._keep()
        for pkg, row in self.factory_rows.items():
            row.set_active(pkg in keep)

    def _factory_set(self, pkg, label, on):
        cfg = self.m.SETTINGS.setdefault("android", {})
        keep = [p for p in (cfg.get("keep_enabled_apps") or []) if p != pkg]
        if on:
            keep.append(pkg)
        cfg["keep_enabled_apps"] = keep
        pth_settings.save(self.m.SETTINGS)
        self._factory_summary()
        self._apps_sig = None
        self.factory_page.set_busy(True, f"{label} {'bekapcsolása' if on else 'letiltása'}…")
        test = bool(os.environ.get("PTH_TEST"))

        def work():
            ok, live = True, False
            if not test and pth_android.detailed_status() in ("running", "frozen"):
                live = True
                ok = pth_android.set_app_enabled(pkg, on)
            if not test:
                try:
                    pth_android.sync_desktop_visibility()   # Összes app: látható / rejtett
                except Exception:  # noqa: BLE001
                    pass
            GLib.idle_add(self._after_factory, label, on, ok, live)
        threading.Thread(target=work, daemon=True).start()

    def _after_factory(self, label, on, ok, live):
        if not ok:
            msg = f"{label}: megjegyezve, a következő Android-indításkor érvényes"
        elif live:
            msg = f"{label} {'bekapcsolva' if on else 'letiltva'}"
        else:
            msg = f"{label} {'bekapcsolva' if on else 'letiltva'} (indításkor érvényes)"
        self.factory_page.set_busy(False, msg)
        self.app.drawer_dirty = True
        return False
