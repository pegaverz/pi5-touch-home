#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Android (v0.3 / v0.5.1).

Állapot és indítás / ébresztés / leállítás, letöltési haladás (sáv, méret, %, sebesség,
becsült hátralévő idő, elakadásjelzés, megszakítás és újrapróbálás), Android törlése
(megerősítő ablakkal, felszabaduló hely becslésével, a ~/Könyvtár érintetlenül hagyásával),
automatikus indítás, alvó Android, képsűrűség, közös mappa és vágólap, gyári appok.
"""
import os
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import android as pth_android  # noqa: E402
import android_setup as pth_android_setup  # noqa: E402
import android_ui as pth_android_ui  # noqa: E402
import ds  # noqa: E402
import settings as pth_settings  # noqa: E402

SLEEP_CHOICES = ((0, "Ki"), (5, "5 perc"), (10, "10 perc"), (30, "30 perc"))
STATE_TXT = {
    "running": "Fut",
    "frozen": "Alszik (lefagyasztva, 0% CPU)",
    "stopped": "Leállítva",
    "initializing": "Előkészítés folyamatban…",
    "configure_failed": "Az Android beállítása nem sikerült",
    "deleting": "Android törlése…",
    "delete_interrupted": "A törlés félbeszakadt",
    "not_installed": "Nincs telepítve",
    "unknown": "Nem válaszol, újra ellenőrzöm…",
}


class AndroidCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._state = "stopped"
        self._seen = False            # beolvastuk-e már a valódi állapotot
        self._init_info = None
        self._has_partial = False
        self._lib = None
        self._dims = None
        self._refreshing = False
        self._busy = False
        self._deleting = False
        self._dl_poll_src = 0
        self._modal = None
        self._modal_overlay = None
        self.nav = ds.NavStack("root", self._build_root())
        self.nav.add("gyari", self._build_factory())

    # ------------------------------------------------------------------ gyökér
    def _build_root(self):
        page = ds.Page("Android")
        self.page = page
        plate = page.section("Állapot")
        self.power_btn = ds.button("Indítás", self._toggle_power, kind="primary")
        self.state_row = ds.Row("Android", "…", trailing=self.power_btn)
        plate.append(self.state_row.widget)

        # Letöltési / törlési haladás doboz (csak letöltés vagy hiba közben látszik)
        self.dl_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                               spacing=ds.dp(8))
        self.dl_bar = ds.Progress(20)
        self.dl_detail = ds.text("", ("ds-row-sub",))
        self.dl_cell.append(self.dl_bar.widget)
        self.dl_cell.append(self.dl_detail)
        self.dl_cell.set_visible(False)
        plate.append(self.dl_cell)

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

        # Elkülönített veszélyes szakasz: Android törlése
        self.danger_plate = page.section("Törlés")
        self.delete_btn = ds.button("Android törlése", self._ask_delete, kind="danger")
        self.delete_row = ds.Row(
            "Android törlése",
            "Eltávolítja az Android-appokat és adataikat. A Könyvtár és a Linux-appok megmaradnak.",
            trailing=self.delete_btn,
        )
        self.danger_plate.append(self.delete_row.widget)
        page.set_section_visible(self.danger_plate, False)
        return page.widget

    def on_show(self):
        self.on_return("root")
        self.refresh_live(delay_ms=40)

    def on_return(self, page):
        if page != "root":
            return
        self._settings_ui()
        self._share_ui()
        self._factory_summary()
        if self._seen:
            self._state_ui()
            self._ensure_dl_poll(self._state in ("initializing", "deleting") or self._deleting)

    def on_sub(self, sub):
        if sub == "gyari":
            self._render_factory()

    def on_leave(self, _sub):
        self._stop_dl_poll()
        self._close_modal()

    def tick(self):
        self.refresh_live()

    def set_status(self, text):
        """A launcher Android-műveletei (indítás / leállítás) is ide írnak."""
        self.page.set_busy(bool(getattr(self.app, "_android_op_busy", False)) or self._busy,
                           text)

    # ------------------------------------------------------------------ 2 mp-es letöltés-frissítés
    def _ensure_dl_poll(self, active):
        if active and not self._dl_poll_src:
            self._dl_poll_src = GLib.timeout_add(2000, self._on_dl_poll)
        elif not active and self._dl_poll_src:
            self._stop_dl_poll()

    def _stop_dl_poll(self):
        if self._dl_poll_src:
            GLib.source_remove(self._dl_poll_src)
            self._dl_poll_src = 0

    def _on_dl_poll(self):
        # Csak akkor frissít, ha látható a Beállítások › Android kategória
        fr = getattr(self.app, "settings_frame", None)
        stack = getattr(self.app, "stack", None)
        on_settings = (stack is None) or (stack.get_visible_child_name() == "settings")
        if not on_settings or (fr is not None and getattr(fr, "current", None) != "android"):
            self._dl_poll_src = 0
            return False
        self.refresh_live()
        return True

    # ------------------------------------------------------------------ élő adatok
    def refresh_live(self, delay_ms=0):
        if self._refreshing:
            return
        self._refreshing = True

        def work():
            st, lib, dims, info, partial = "unknown", None, None, None, False
            try:
                info = pth_android.init_status_info()
                st = pth_android.detailed_status()
                partial = pth_android.has_partial_download()
                lib = pth_android.library_mount_state()
                dims = pth_android.client_dimensions()
            except Exception:  # noqa: BLE001
                pass
            GLib.idle_add(self._apply, st, lib, dims, info, partial)

        def start():
            threading.Thread(target=work, daemon=True).start()
            return False
        if delay_ms:
            GLib.timeout_add(delay_ms, start)
        else:
            start()

    def _apply(self, st, lib, dims, info=None, partial=False):
        self._refreshing = False
        self._state, self._seen = st, True
        self._init_info = info
        self._has_partial = bool(partial)
        self.app.android = st
        if lib is not None:
            self._lib = lib
        if dims is not None:
            self._dims = dims
        self._state_ui()
        self._share_ui()
        self._ensure_dl_poll(st in ("initializing", "deleting") or self._deleting)
        return False

    def _op_busy(self):
        return self._busy or self._deleting or bool(getattr(self.app, "_android_op_busy", False))

    def _state_ui(self):
        st = self._state
        info = self._init_info if isinstance(self._init_info, dict) else {}
        info_st = info.get("state") or ""
        busy = self._op_busy()
        if self._dims:
            w, h, _d, _b = self._dims
            dpi = pth_android.recommended_density()
            self.dpi_row.set_value(f"{dpi} dpi")
            self.dpi_row.set_subtitle(f"Android-ablak {w}×{h} px, a kijelző mérete és "
                                      "felbontása alapján számolva")

        st_sub = STATE_TXT.get(st, st)
        show_dl = False
        if self._deleting or st == "deleting":
            st_sub = "Android törlése…"
            self.dl_detail.set_label(info.get("message") or "A fájlok és adatok eltávolítása folyamatban…")
            self.dl_bar.set_steps(0, 20)
            show_dl = True
        elif st == "delete_interrupted":
            st_sub = "A törlés félbeszakadt"
            self.dl_detail.set_label(
                info.get("message")
                or "A korábbi törlés nem fejeződött be. Kattints a Törlés folytatására."
            )
            self.dl_bar.set_steps(0, 20)
            show_dl = True
        elif st == "initializing":
            head, detail = pth_android_setup.format_progress_lines(info)
            st_sub = head
            self.dl_detail.set_label(detail or head)
            pct = info.get("percent")
            if pct is not None and int(info.get("total") or 0) > 0:
                lit = max(0, min(20, int(round(pct / 5.0))))
                self.dl_bar.set_lit(set(range(lit)), max(0, lit - 1) if lit > 0 else None)
            else:
                self.dl_bar.set_lit(set(), None)
            show_dl = True
        elif st == "configure_failed":
            head, detail = pth_android_setup.format_progress_lines(info)
            st_sub = head or STATE_TXT["configure_failed"]
            self.dl_detail.set_label(detail or "A Waydroid rendszerbeállítás nem sikerült – a képfájlok megmaradtak.")
            self.dl_bar.set_lit(set(), None)
            show_dl = True
        elif st == "not_installed" and info_st in ("failed", "cancelled"):
            head, detail = pth_android_setup.format_progress_lines(info)
            st_sub = head
            if detail and detail != head:
                self.dl_detail.set_label(detail)
                show_dl = True
            self.dl_bar.set_lit(set(), None)
        elif info_st == "failed" and info.get("error_code") in ("mount_busy", "mount_check_failed"):
            st_sub = info.get("message") or "A Könyvtár még csatolva van – indítsd újra a Pi-t."

        self.state_row.set_subtitle(st_sub)
        self.dl_cell.set_visible(show_dl)

        b = self.power_btn
        for c in ("is-primary", "is-danger"):
            b.remove_css_class(c)
        if self._deleting or st == "deleting":
            text, kind, sens = "Törlés…", None, False
        elif st == "delete_interrupted":
            text, kind, sens = "Törlés folytatása", "is-danger", not busy
        elif st == "configure_failed":
            text, kind, sens = "Beállítás újra", "is-primary", not busy
        elif st == "not_installed":
            if info_st in ("failed", "cancelled"):
                text, kind, sens = "Letöltés újra", "is-primary", not busy
            else:
                text, kind, sens = "Android letöltése", "is-primary", not busy
        elif st == "initializing":
            text, kind, sens = "Megszakítás", "is-danger", not busy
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

        can_delete = (st not in ("not_installed", "delete_interrupted")) or self._has_partial
        self.page.set_section_visible(self.danger_plate, can_delete)
        self.delete_btn.set_sensitive(can_delete and not busy and st not in ("deleting", "delete_interrupted"))
        self.auto_row.widget.set_sensitive(
            st not in ("not_installed", "configure_failed", "initializing", "deleting", "delete_interrupted") and not busy
        )
        self.page.set_busy(busy or st in ("initializing", "deleting"))

    def _settings_ui(self):
        cfg = self.m.SETTINGS.get("android") or {}
        self.auto_row.set_active(bool(cfg.get("autostart", False)))
        sm = int(cfg.get("sleep_minutes", 10))
        self.sleep_choice.set_selected(sm if sm in dict(SLEEP_CHOICES) else None)

    def _share_ui(self):
        lib = self._lib
        if self._state in ("not_installed", "deleting"):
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

    # ------------------------------------------------------------------ műveletek + párbeszédablak
    def _overlay(self):
        """A valódi launcher root_overlay rétegét adja vissza (vagy Gtk.Overlay gyereket)."""
        ov = getattr(self.app, "root_overlay", None)
        if isinstance(ov, Gtk.Overlay):
            return ov
        win = getattr(self.app, "win", None)
        if win is not None and hasattr(win, "get_child"):
            ch = win.get_child()
            if isinstance(ch, Gtk.Overlay):
                return ch
        return None

    def dismiss_modal(self):
        """Ha nyitva van megerősítő ablak, bezárja (Vissza / oldalváltás). True, ha volt nyitva."""
        if self._modal is None:
            return False
        self._close_modal()
        return True

    def _close_modal(self):
        modal = self._modal
        if modal is None:
            return
        ov = self._modal_overlay or self._overlay()
        self._modal = None
        self._modal_overlay = None
        try:
            modal.close(immediate=True)
        except Exception as e:  # noqa: BLE001
            print(f"settings_android: modal.close hiba: {e}", file=sys.stderr)
        if ov is not None and isinstance(ov, Gtk.Overlay):
            try:
                ov.remove_overlay(modal.backdrop)
            except Exception as e:  # noqa: BLE001
                print(f"settings_android: remove_overlay hiba: {e}", file=sys.stderr)

    def _open_modal(self, title, subtitle, buttons):
        self._close_modal()
        ov = self._overlay()
        if ov is None:
            msg = "Nem sikerült megnyitni a megerősítő ablakot (hiányzó fedőréteg)"
            print(f"settings_android: {msg}", file=sys.stderr)
            self.set_status(msg)
            return False
        modal = ds.Modal(on_dismiss=self._close_modal)
        modal.set_theme(self.app.current_ds_theme())
        modal.set_header(title, subtitle)
        for label, kind, cb in buttons:
            def _wrap(f=cb):
                self._close_modal()
                if f:
                    f()
            modal.add_button(label, _wrap, kind=kind, xalign=0.5)
        try:
            ov.add_overlay(modal.backdrop)
        except Exception as e:  # noqa: BLE001
            msg = f"Nem sikerült megnyitni a megerősítő ablakot: {e}"
            print(f"settings_android: {msg}", file=sys.stderr)
            self.set_status(msg)
            return False
        self._modal = modal
        self._modal_overlay = ov
        modal.open()
        return True

    def _toggle_power(self):
        if self._op_busy():
            return
        if self._state == "delete_interrupted":
            self._do_delete()
        elif self._state in ("not_installed", "configure_failed"):
            self._start_download()
        elif self._state == "initializing":
            self._ask_cancel_download()
        elif self._state in ("running", "unknown"):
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

    def _start_download(self):
        self._busy = True
        self.set_status("Android letöltésének indítása…")
        user = pth_settings.login_user()

        def work():
            ok, err = pth_android.start_download(user=user)
            GLib.idle_add(self._after_start_download, ok, err)
        threading.Thread(target=work, daemon=True).start()

    def _after_start_download(self, ok, err):
        self._busy = False
        if ok:
            self.set_status("Android letöltése elindult")
            self._ensure_dl_poll(True)
        else:
            self.set_status(err or "Nem sikerült elindítani a letöltést")
        self.refresh_live()
        return False

    def _ask_cancel_download(self):
        self._open_modal(
            "Megszakítod a letöltést?",
            "A már letöltött rész megmarad, így később folytathatod.",
            [
                ("Folytatás", "primary", None),
                ("Megszakítás", "danger", self._cancel_download),
            ],
        )

    def _cancel_download(self):
        self._busy = True
        self.set_status("Letöltés megszakítása…")

        def work():
            ok, err = pth_android.cancel_download()
            GLib.idle_add(self._after_cancel_download, ok, err)
        threading.Thread(target=work, daemon=True).start()

    def _after_cancel_download(self, ok, err):
        self._busy = False
        self.set_status("Letöltés megszakítva" if ok else (err or "Nem sikerült megszakítani"))
        self.refresh_live()
        return False

    def _ask_delete(self):
        if self._op_busy():
            return
        user = pth_settings.login_user()
        self.delete_btn.set_sensitive(False)

        def work():
            est = pth_android.estimate_delete_bytes(user=user)
            GLib.idle_add(self._show_delete_modal, est)
        threading.Thread(target=work, daemon=True).start()

    def _show_delete_modal(self, est_bytes):
        self.delete_btn.set_sensitive(not self._op_busy())
        freed_txt = pth_android_setup.format_bytes(est_bytes) if est_bytes > 0 else "0 B"
        sub = (
            "Törlődnek az Android-appok, a belépések és minden adatuk. "
            "A Könyvtár és a Linux-appok megmaradnak.\n"
            f"Felszabaduló hely: ~{freed_txt}"
        )
        # Nem legyen az alapértelmezett; ablak mellé koppintás és Vissza is Nem.
        self._open_modal(
            "Biztosan törlöd az Androidot?",
            sub,
            [
                ("Nem", "primary", None),
                ("Igen, törlöm", "danger", self._do_delete),
            ],
        )
        return False

    def _do_delete(self):
        if self._op_busy():
            return
        self._deleting = True
        self.set_status("Android törlése…")
        self._state_ui()
        user = pth_settings.login_user()

        def work():
            ok, freed, err = pth_android.delete_android(user=user)
            GLib.idle_add(self._after_delete, ok, freed, err)
        threading.Thread(target=work, daemon=True).start()

    def _after_delete(self, ok, freed, err):
        self._deleting = False
        if ok:
            self.app.android = "not_installed"
            msg = f"Android törölve (~{pth_android_setup.format_bytes(freed)} felszabadult)" if freed else "Android törölve"
            self.set_status(msg)
            apps_page = getattr(self.app, "apps_page", None)
            if apps_page is not None:
                apps_page.refresh_soon(200)
            if hasattr(self.app, "rebuild_home_tiles"):
                self.app.rebuild_home_tiles()
        elif pth_android.is_deleting():
            # A felületi időkorlát lejárt, de a törlés a háttérben még fut: ne hibát mutassunk!
            self._state = "deleting"
            self.set_status(err or "A törlés a háttérben még fut…")
            self._ensure_dl_poll(True)
        else:
            self.set_status(err or "A törlés nem sikerült – indítsd újra a Pi-t, és próbáld újra")
        self.refresh_live()
        return False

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

    def _sleep_set(self, mins):
        self.m.SETTINGS.setdefault("android", {})["sleep_minutes"] = int(mins)
        pth_settings.save(self.m.SETTINGS)
        if getattr(self.app, "android_sleep", None) is not None:
            self.app.android_sleep.reset_activity()
        self.page.set_status("Az Android nem alszik el" if mins <= 0
                             else f"{mins} perc után elalszik")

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
        apps_page = getattr(self.app, "apps_page", None)
        if apps_page is not None:
            apps_page.refresh_soon(200)
        return False
