#!/usr/bin/env python3
"""Pi5 Touch Home – Beállítások › Kezdőlap (v0.3).

Csempék: a kezdőlap sorrendjében, soronként ↑ / ↓ a sorrendhez, koppintásra a csempe
szerkesztője nyílik a jobb panelen (típus, név, felirat, cím / program / Android app,
törlés két koppintással). „Új csempe” a lista alján. Home Assistant címe. A hely,
napkelte és időzóna a Hely és idő kategóriába került (onnan érhető el).
A mentés és a root csempeszinkron a tiles.TilesManager sorosított mentésén megy át.
"""
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

import android as pth_android  # noqa: E402
import app_filter as pth_app_filter  # noqa: E402
import app_icons as pth_app_icons  # noqa: E402
import ds  # noqa: E402
import settings as pth_settings  # noqa: E402
import tiles as pth_tiles  # noqa: E402
import wallpaper as pth_wallpaper  # noqa: E402

TYPES = (("webapp", "Weboldal"), ("app", "Program"), ("android", "Android app"))


class HomeCategory:
    def __init__(self, frame):
        self.f = frame
        self.app = frame.app
        self.m = frame.m
        self._list_sig = None
        self._edit_index = None
        self._edit_type = "webapp"
        self._desktop_id = ""
        self._edit_icon = ""
        self._android_items = {}
        self._auto_name = ""
        root = self._build_root()
        self.nav = ds.NavStack("root", root)
        self.nav.add("csempe", self._build_edit())
        self.nav.add("ikon", self._build_icon_picker())

    def _mgr(self):
        return getattr(self.app, "tiles_mgr", None)

    def _osk(self, on):
        if not os.environ.get("PTH_TEST"):
            self.m.set_osk_visible(on)

    # ------------------------------------------------------------------ gyökér
    def _build_root(self):
        page = ds.Page("Kezdőlap")
        self.page = page
        self.tiles_plate = page.section("Csempék")
        self.tiles_note = page.note("")
        plate = page.section("Home Assistant")
        self.ha_entry = ds.entry("http://homeassistant.local:8123",
                                 purpose=Gtk.InputPurpose.URL)
        self.ha_entry.connect("activate", lambda *_: self._ha_save())
        cell = ds.entry_cell("A Home Assistant címe", self.ha_entry,
                             "A Home Assistant csempék ezt a címet nyitják meg")
        acts = Gtk.Box(spacing=ds.dp(8), halign=Gtk.Align.START)
        acts.append(ds.button("Mentés", self._ha_save, kind="primary"))
        cell.append(acts)
        plate.append(cell)
        ds.tap_only_entry(self.ha_entry, on_tap_osk=self._osk)
        page.watch_entry(self.ha_entry)
        plate = page.section("Hely és idő")
        self.loc_row = ds.nav_row("Hely, napkelte és időzóna", "A Hely és idő kategóriában",
                                  value="…", on_tap=lambda: self.f.select("hely_ido"))
        plate.append(self.loc_row.widget)
        return page.widget

    def on_show(self):
        ds.disarm_entry(self.ha_entry)
        self.refresh_list(force=True)
        self.ha_entry.set_text(self.m.SETTINGS.get("home_assistant_url", ""))
        loc = (self.m.SETTINGS.get("location") or {}).get("name", "Budapest")
        self.loc_row.set_value(loc)

    def on_sub(self, sub):
        if sub == "csempe":
            for e in (self.ed_name, self.ed_sub, self.ed_url, self.ed_pkg):
                ds.disarm_entry(e)
            self.page_edit.scroll_top()

    def on_leave(self, sub):
        if sub == "csempe":
            for e in (self.ed_name, self.ed_sub, self.ed_url, self.ed_pkg):
                ds.disarm_entry(e)
            self._osk(False)
            self.del_btn.reset()

    def tick(self):
        if self.nav.current() == "root":
            self.refresh_list()

    def refresh_list(self, force=False):
        cfg = self.m.SETTINGS
        tiles = cfg.get("tiles", [])
        act = [i for i, t in enumerate(tiles) if t.get("enabled", True)]
        sig = tuple((i, tiles[i].get("id"), tiles[i].get("name"), tiles[i].get("type"),
                     tiles[i].get("icon", ""), pth_tiles.tile_detail_text(tiles[i], cfg)) for i in act)
        if sig == self._list_sig and not force:
            return
        self._list_sig = sig
        ds.clear_box(self.tiles_plate)
        n = len(act)
        for pos, idx in enumerate(act):
            t = tiles[idx]
            detail = pth_tiles.tile_detail_text(t, cfg)
            sub = pth_tiles.tile_type_label(t) + (f", {detail}" if detail else "")
            arrows = Gtk.Box(spacing=ds.dp(6))
            up = ds.button("↑", lambda i=idx, p=pos: self._move(i, act[p - 1]))
            dn = ds.button("↓", lambda i=idx, p=pos: self._move(i, act[p + 1]))
            for b, ok_ in ((up, pos > 0), (dn, pos < n - 1)):
                b.add_css_class("is-square")
                b.set_sensitive(ok_)
                arrows.append(b)
            row = ds.Row(t.get("name", "?"), sub, on_tap=lambda i=idx: self.open_edit(i),
                         trailing=arrows, chevron=True)
            self.tiles_plate.append(row.widget)
        add = ds.nav_row("Új csempe", "Weboldal, telepített program vagy Android app",
                         on_tap=lambda: self.open_edit(None))
        add.widget.set_sensitive(n < pth_settings.MAX_TILES)
        self.tiles_plate.append(add.widget)
        layout = "egy sorban" if n <= 6 else "két sorban, kisebb méretben"
        self.tiles_note.set_label(
            f"{n} / {pth_settings.MAX_TILES} csempe, a kezdőlapon {layout}. Az „Összes” gomb "
            "mindig megjelenik mellettük. Hosszan nyomva a kezdőlapon is szerkeszthetők.")

    def _save(self, msg):
        mgr = self._mgr()
        if mgr is not None:
            mgr._save_and_sync(msg, status_lbl=self.page.status)
        else:
            pth_settings.save(self.m.SETTINGS)
            self.page.set_status(msg)
        self._list_sig = None
        self.refresh_list()

    def _move(self, a, b):
        tiles = self.m.SETTINGS.get("tiles", [])
        if 0 <= a < len(tiles) and 0 <= b < len(tiles):
            tiles[a], tiles[b] = tiles[b], tiles[a]
            self._save("Sorrend mentve")

    # ------------------------------------------------------------------ Home Assistant
    def _ha_save(self):
        import urllib.parse
        raw = self.ha_entry.get_text().strip()
        if not raw:
            self.page.set_status("Adj meg egy címet (pl. http://homeassistant.local:8123)")
            return
        if "://" in raw:
            url = raw.rstrip("/")
            if url.lower() in ("http:", "https:") or url.lower().endswith("://"):
                self.page.set_status("Érvénytelen webcím: hiányzik a szervernév (pl. http://homeassistant.local:8123)")
                return
        elif raw.lower().rstrip("/") in ("http:", "https:"):
            self.page.set_status("Érvénytelen webcím: hiányzik a szervernév (pl. http://homeassistant.local:8123)")
            return
        else:
            url = "http://" + raw.rstrip("/")
        if not pth_settings.safe_url(url):
            self.page.set_status("Érvénytelen webcím (pl. http://homeassistant.local:8123)")
            return
        try:
            parsed = urllib.parse.urlparse(url)
            if not parsed.hostname:
                self.page.set_status("Érvénytelen webcím: hiányzik a szervernév")
                return
            _ = parsed.port  # érvénytelen portszám ValueError-t dob
        except ValueError:
            self.page.set_status("Érvénytelen portszám a Home Assistant címben")
            return
        self._osk(False)
        self.m.SETTINGS["home_assistant_url"] = url
        pth_settings.save(self.m.SETTINGS)
        self.ha_entry.set_text(url)
        self.app.reload_tiles()
        self.page.set_status(f"Home Assistant címe mentve: {url}")

    # ------------------------------------------------------------------ szerkesztő
    def _build_edit(self):
        page = ds.Page("Új csempe")
        self.page_edit = page
        page.add_action(ds.button("Mentés", self._edit_save, kind="primary"))
        # felül a mezők, hogy az alul felugró billentyűzet ne takarja őket
        plate = page.section("Felirat")
        self.ed_name = ds.entry("pl. YouTube")
        self.ed_sub = ds.entry("pl. videók")
        plate.append(ds.entry_cell("Név", self.ed_name, "Nagy betűvel a csempén"))
        plate.append(ds.entry_cell("Kis felirat", self.ed_sub,
                                   "A név alatt jelenik meg, nem kötelező"))
        plate = page.section("Típus")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"])
        self.type_choice = ds.Choice(TYPES, "webapp", self._set_type)
        cell.append(self.type_choice.widget)
        plate.append(cell)

        self.url_plate = page.section("Weboldal címe")
        self.ed_url = ds.entry("https://pelda.hu", purpose=Gtk.InputPurpose.URL)
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"])
        cell.append(self.ed_url)
        self.url_plate.append(cell)

        self.app_plate = page.section("Telepített program")
        self.and_plate = page.section("Android app")
        self.ed_pkg = ds.entry("Csomagnév, pl. com.pelda.app")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"])
        cell.append(self.ed_pkg)
        self.and_pkg_cell = cell
        self.and_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                spacing=ds.dp(1))

        self.del_plate = page.section("Törlés")
        self.del_btn = ds.ConfirmButton("Törlés", self._edit_delete)
        self.del_row = ds.Row("Csempe törlése", "Csak a kezdőlapról tűnik el, az app marad",
                              trailing=self.del_btn.widget)
        self.del_plate.append(self.del_row.widget)

        # „Ikon” szakasz a törlés előtt marad – a kézi cseréhez előnézettel
        self.icon_plate = page.section("Ikon")
        self.icon_preview = Gtk.Box(valign=Gtk.Align.CENTER)
        self.icon_row = ds.Row(
            "Ikon cseréje",
            "Alapértelmezett, beépített ikon vagy saját kép",
            on_tap=self._open_icon_picker,
            value="Alapértelmezett",
            chevron=True,
            leading=self.icon_preview,
        )
        self.icon_plate.append(self.icon_row.widget)
        # Helyezzük az Ikon szakaszt a Törlés elé a jobb olvashatóságért
        page.content.reorder_child_after(self.del_plate, self.icon_plate)
        del_head = page._titles.get(self.del_plate)
        icon_head = page._titles.get(self.icon_plate)
        if del_head is not None and icon_head is not None:
            page.content.reorder_child_after(self.icon_plate, icon_head)
            page.content.reorder_child_after(del_head, self.icon_plate)
            page.content.reorder_child_after(self.del_plate, del_head)
        for e in (self.ed_name, self.ed_sub, self.ed_url, self.ed_pkg):
            page.watch_entry(e)
            ds.tap_only_entry(e, on_tap_osk=self._osk)
        return page.widget

    def open_edit(self, raw_idx):
        self._edit_index = raw_idx
        self._auto_name = ""
        page = self.page_edit
        page.set_status("")
        self.del_btn.reset()
        if raw_idx is None:
            page.set_title("Új csempe")
            self.ed_name.set_text("")
            self.ed_sub.set_text("")
            self.ed_url.set_text("https://")
            self.ed_pkg.set_text("")
            self._desktop_id = ""
            self._edit_icon = ""
            kind = "webapp"
        else:
            t = self.m.SETTINGS.get("tiles", [])[raw_idx]
            page.set_title(t.get("name", "") or "Csempe")
            self.ed_name.set_text(str(t.get("name") or ""))
            self.ed_sub.set_text(str(t.get("subtitle") or ""))
            self.ed_url.set_text(str(t.get("url") or ""))
            self.ed_pkg.set_text(str(t.get("package") or ""))
            self._desktop_id = str(t.get("desktop_id") or "")
            self._edit_icon = pth_settings.clean_tile_icon(t.get("icon"))
            kind = t.get("type", "webapp")
            kind = "webapp" if kind == "browser" else kind
            if kind not in ("webapp", "app", "android"):
                kind = "webapp"
        n_act = len(pth_tiles.active_tiles(self.m.SETTINGS))
        page.set_section_visible(self.del_plate, raw_idx is not None)
        self.del_btn.widget.set_sensitive(n_act > pth_settings.MIN_TILES)
        self.del_row.set_subtitle("Csak a kezdőlapról tűnik el, az app marad"
                                  if n_act > pth_settings.MIN_TILES
                                  else "Legalább egy csempének maradnia kell")
        self.type_choice.set_selected(kind)
        self._set_type(kind)
        self._refresh_icon_row()
        self.f.push("csempe")

    def _set_type(self, kind):
        self._edit_type = kind
        page = self.page_edit
        page.set_section_visible(self.url_plate, kind == "webapp")
        page.set_section_visible(self.app_plate, kind == "app")
        page.set_section_visible(self.and_plate, kind == "android")
        if kind == "app":
            self._fill_apps()
        elif kind == "android":
            self._fill_android()

    def _fill_apps(self):
        ds.clear_box(self.app_plate)
        apps = [a for a in Gio.AppInfo.get_all()
                if pth_app_filter.should_show_app_info(a, self.m.SETTINGS)
                and not (a.get_id() or "").startswith("waydroid.")]
        apps.sort(key=lambda a: (a.get_display_name() or "").lower())
        self._app_rows = {}
        for a in apps:
            aid = a.get_id() or ""
            name = a.get_display_name() or aid
            img = Gtk.Image(pixel_size=ds.dp(32), css_classes=["ds-app-icon"])
            if a.get_icon() is not None:
                img.set_from_gicon(a.get_icon())
            rr = ds.RadioRow(name, aid, selected=aid == self._desktop_id,
                             on_tap=lambda n=name, d=aid: self._pick_app(n, d))
            rr.widget.get_child().prepend(img)
            self._app_rows[aid] = rr
            self.app_plate.append(rr.widget)
        if not apps:
            self.app_plate.append(ds.Row("Nincs telepített program").widget)

    def _pick_app(self, name, desktop_id):
        self._desktop_id = desktop_id
        for aid, rr in self._app_rows.items():
            rr.set_selected(aid == desktop_id)
        cur = self.ed_name.get_text().strip()
        if not cur or cur == self._auto_name:
            self.ed_name.set_text(name)
            self._auto_name = name
        if not self.ed_sub.get_text().strip():
            self.ed_sub.set_text("Program")

    def _collect_android(self, cur_pkg=None, keep_enabled=None):
        found = {}
        for a in Gio.AppInfo.get_all():
            aid = a.get_id() or ""
            if aid.startswith("waydroid.") and aid.count(".") > 1:
                pkg = aid[len("waydroid."):].removesuffix(".desktop")
                found[pkg] = {"name": pth_android.display_name_for(pkg, a.get_display_name() or pkg),
                              "icon": "", "gicon": a.get_icon()}
        for it in pth_android.list_installed_apps(query_waydroid=False):
            prev = found.get(it["package"]) or {}
            found[it["package"]] = {
                "name": pth_android.display_name_for(it["package"], it.get("name") or prev.get("name") or it["package"]),
                "icon": it.get("icon") or "", "gicon": prev.get("gicon"),
            }
        keep = set((self.m.SETTINGS.get("android") or {}).get("keep_enabled_apps") or []) if keep_enabled is None else set(keep_enabled)
        cur = self.ed_pkg.get_text().strip() if cur_pkg is None else str(cur_pkg).strip()
        return {p: v for p, v in found.items()
                if p == cur or (p not in pth_android.HIDDEN_INTERNAL_PACKAGES
                                and not (p in pth_android.DEFAULT_DISABLED_MAP and p not in keep))}

    def _fill_android(self):
        ds.clear_box(self.and_plate)
        self.and_plate.append(self.and_pkg_cell)
        self.and_plate.append(ds.Row("Keresés…", "Android appok listázása").widget)
        cur_pkg = self.ed_pkg.get_text().strip()
        keep_enabled = tuple((self.m.SETTINGS.get("android") or {}).get("keep_enabled_apps") or ())

        def work():
            items = self._collect_android(cur_pkg=cur_pkg, keep_enabled=keep_enabled)
            GLib.idle_add(self._show_android, items)
        threading.Thread(target=work, daemon=True).start()

    def _show_android(self, items):
        if self._edit_type != "android":
            return False
        ds.clear_box(self.and_plate)
        self.and_plate.append(self.and_pkg_cell)
        self._android_items = items
        self._and_rows = {}
        cur = self.ed_pkg.get_text().strip()
        for pkg, info in sorted(items.items(), key=lambda kv: kv[1]["name"].lower()):
            img = android_icon(info, ds.dp(32))
            rr = ds.RadioRow(info["name"], pkg, selected=pkg == cur,
                             on_tap=lambda n=info["name"], p=pkg: self._pick_android(n, p))
            rr.widget.get_child().prepend(img)
            self._and_rows[pkg] = rr
            self.and_plate.append(rr.widget)
        if not items:
            self.and_plate.append(ds.Row("Nincs látható Android app",
                                         "Indítsd el egyszer az Androidot, vagy írd be fent "
                                         "a csomagnevet").widget)
        return False

    def _pick_android(self, name, pkg):
        self.ed_pkg.set_text(pkg)
        for p, rr in self._and_rows.items():
            rr.set_selected(p == pkg)
        cur = self.ed_name.get_text().strip()
        if not cur or cur == self._auto_name:
            self.ed_name.set_text(name)
            self._auto_name = name
        if not self.ed_sub.get_text().strip():
            self.ed_sub.set_text("Android")

    def _edit_save(self):
        cfg = self.m.SETTINGS
        tiles = cfg.setdefault("tiles", [])
        if self._edit_index is None and \
                len(pth_tiles.active_tiles(cfg)) >= pth_settings.MAX_TILES:
            self.page_edit.set_status(f"Legfeljebb {pth_settings.MAX_TILES} csempe lehet")
            return
        orig = tiles[self._edit_index] if self._edit_index is not None else {}
        tile, err = pth_tiles.build_tile(self._edit_type, self.ed_name.get_text(),
                                         self.ed_sub.get_text(), url=self.ed_url.get_text(),
                                         desktop_id=self._desktop_id,
                                         package=self.ed_pkg.get_text(),
                                         icon=self._edit_icon, orig=orig)
        if err:
            self.page_edit.set_status(err)
            return
        if self._edit_index is None:
            tiles.append(tile)
        else:
            tiles[self._edit_index] = tile
        self.f.back()
        self._save(f"Mentve: {tile['name']}")

    # ------------------------------------------------------------------ ikonválasztó
    def _preview_tile(self, icon_spec=None):
        tiles = self.m.SETTINGS.get("tiles", [])
        orig = dict(tiles[self._edit_index]) if (self._edit_index is not None and 0 <= self._edit_index < len(tiles)) else {}
        t = {
            "id": orig.get("id", "preview"),
            "name": self.ed_name.get_text().strip() or orig.get("name", "Csempe"),
            "type": "browser" if orig.get("type") == "browser" and self._edit_type == "webapp" else self._edit_type,
            "url": self.ed_url.get_text().strip() or orig.get("url", ""),
            "desktop_id": self._desktop_id or orig.get("desktop_id", ""),
            "package": self.ed_pkg.get_text().strip() or orig.get("package", ""),
        }
        spec = self._edit_icon if icon_spec is None else pth_settings.clean_tile_icon(icon_spec)
        if spec:
            t["icon"] = spec
        return t

    def _badge_widget(self, tile_cfg):
        mgr = self._mgr()
        if mgr is not None:
            return mgr.build_tile_badge(
                tile_cfg, 36, extra_css=("is-badge",),
                theme_name=self.app.current_ds_theme(), async_fetch=False)
        return ds.dock_frame_box(ds.dp(36), ("is-badge", "is-neutral"))

    def _refresh_icon_row(self):
        ds.clear_box(self.icon_preview)
        preview = self._preview_tile()
        self.icon_preview.append(self._badge_widget(preview))
        self.icon_row.set_value(pth_app_icons.tile_icon_label(preview))

    def _build_icon_picker(self):
        page = ds.Page("Ikon cseréje")
        self.page_icon = page
        return page.widget

    def _fill_icon_picker(self):
        page = self.page_icon
        page.clear()
        page.scroll_top()

        cur = pth_settings.clean_tile_icon(self._edit_icon)
        plate_def = page.section()
        def_tile = self._preview_tile(icon_spec="")
        rr_def = ds.RadioRow(
            "Alapértelmezett",
            "Automatikusan feloldott ikon (weboldal / app)",
            selected=(cur == ""),
            leading=self._badge_widget(def_tile),
            on_tap=lambda: self._pick_icon(""),
        )
        plate_def.append(rr_def.widget)

        plate_bi = page.section("Beépített ikonok")
        for item in pth_app_icons.BUILTIN_APPS:
            spec = f"builtin:{item['key']}"
            badge = self._badge_widget({"type": "webapp", "icon": spec})
            rr = ds.RadioRow(
                item["label"],
                "Egységes beépített ikon",
                selected=(cur == spec),
                leading=badge,
                on_tap=lambda s=spec: self._pick_icon(s),
            )
            plate_bi.append(rr.widget)

        plate_pic = page.section("Saját képek (~/Könyvtár/Képek)")
        pics = pth_wallpaper.list_user_pictures()
        if not pics:
            plate_pic.append(ds.Row(
                "Nincs saját kép",
                "Másold a képeket a ~/Könyvtár/Képek mappába (legalább 96×96 px)",
            ).widget)
        else:
            for pic in pics:
                spec = pic["key"]
                sz = pth_app_icons.raster_size(pic["path"])
                sharp = sz is not None and min(sz[0], sz[1]) >= pth_app_icons.MIN_RASTER_PX
                sub = (f"{sz[0]}×{sz[1]} px" if sharp
                       else (f"{sz[0]}×{sz[1]} px – túl kicsi (min. 96×96 px)" if sz else "Nem olvasható kép"))
                badge = self._badge_widget({"type": "webapp", "icon": spec if sharp else "builtin:fallback"})
                rr = ds.RadioRow(
                    pic["title"],
                    sub,
                    selected=(cur == spec),
                    leading=badge,
                    on_tap=lambda s=spec: self._pick_icon(s),
                )
                rr.widget.set_sensitive(sharp)
                plate_pic.append(rr.widget)

    def _open_icon_picker(self):
        self._fill_icon_picker()
        self.f.push("ikon")

    def _pick_icon(self, spec):
        self._edit_icon = pth_settings.clean_tile_icon(spec)
        self._refresh_icon_row()
        self.f.back()

    def open_icons_demo(self, raw_idx=0):
        """Teszt / képernyőkép segéd: megnyitja az Ikon cseréje aloldalt (csak PTH_TEST)."""
        self.open_edit(int(raw_idx))
        self._open_icon_picker()

    def _edit_delete(self):
        cfg = self.m.SETTINGS
        tiles = cfg.get("tiles", [])
        idx = self._edit_index
        if idx is None or not (0 <= idx < len(tiles)):
            return
        if len(pth_tiles.active_tiles(cfg)) <= pth_settings.MIN_TILES:
            self.page_edit.set_status("Legalább egy csempének maradnia kell")
            return
        removed = tiles.pop(idx)
        self.f.back()
        self._save(f"Törölve: {removed.get('name', '')}")


def android_icon(info, size):
    img = Gtk.Image(pixel_size=size, css_classes=["ds-app-icon"])
    p = info.get("icon") or ""
    if p and os.path.isfile(p):
        img.set_from_file(p)
    elif info.get("gicon") is not None:
        img.set_from_gicon(info["gicon"])
    else:
        img.set_from_icon_name("application-x-executable")
    return img
