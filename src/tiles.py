#!/usr/bin/env python3
"""Pi5 Touch Home – Csempeszerkesztő, kezdőlapi 1–12 csempés rács és hosszú nyomás menük.

Funkciók:
  - Kezdőlapi csempék kirajzolása: 1–6 csempe egy sorban, 7–12 két sorban kisebb mérettel;
    az „Összes” gomb mindig ott van, nem számít bele a 12-be.
  - Telefonos hosszú nyomás gesztusok (Gtk.GestureLongPress):
      * Kezdőlapi csempén → launcheren belüli menü: „Szerkesztés” / „Eltávolítás”
      * „Összes app”-ban → launcheren belüli menü: „Kezdőlapra”
  - Csempeszerkesztő (Beállítások › Kezdőlap › Csempék):
      Fel / Le sorrend, Szerkesztés, Törlés, „+ Új csempe”
      Típusok: weboldal saját ablakban (webapp), telepített program (app), Android app (android).
  - Mentés a settings.json-ba + azonnali labwc gyorsbillentyű (W-1..12), dokk-ikon és
    .desktop szinkron a root segéden (pi5-touch-home-root tiles-sync) + display.py-n keresztül.
"""
import os
import queue
import re
import threading
import time
import uuid

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

import android as pth_android  # noqa: E402
import app_filter as pth_app_filter  # noqa: E402
import settings as pth_settings  # noqa: E402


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


def build_tile(kind, name, sub="", url="", desktop_id="", package="", orig=None):
    """Egy csempe szótára a szerkesztő mezőiből → (csempe, None) vagy (None, hibaüzenet).
    kind: webapp | app | android. orig: a szerkesztett csempe (id és böngésző-típus marad).
    A régi csempeszerkesztő (tile_edit) és a Beállítások › Kezdőlap is ezt használja."""
    orig = orig or {}
    name = (name or "").strip()
    sub = (sub or "").strip()
    if not name:
        return None, "Add meg a csempe nevét"
    orig_id = orig.get("id") or f"{kind}_{uuid.uuid4().hex[:8]}"
    if kind == "webapp":
        url = (url or "").strip()
        if not url or url in ("http://", "https://"):
            return None, "Add meg a weboldal címét (URL)"
        if not url.startswith(("http://", "https://", "{home_assistant_url}")):
            url = "https://" + url
        # a böngésző csempe (Chromium) típusa megmarad
        keep_browser = (orig.get("type") == "browser")
        tile = {
            "id": orig_id,
            "name": name,
            "subtitle": sub or ("Chromium" if keep_browser
                                else re.sub(r"^https?://(www\.)?", "", url).split("/")[0]),
            "type": "browser" if keep_browser else "webapp",
            "url": url,
            "enabled": True,
        }
        if keep_browser:
            tile["match"] = "chromium*"
        return tile, None
    if kind == "app":
        did = (desktop_id or "").strip()
        if not did:
            return None, "Válassz egy telepített programot a listából"
        return {"id": orig_id, "name": name, "subtitle": sub or "Program", "type": "app",
                "desktop_id": did, "enabled": True}, None
    pkg = (package or "").strip()
    if not pkg or not pth_settings.valid_package(pkg):
        return None, "Adj meg érvényes Android csomagnevet (pl. com.xiaomi.smarthome)"
    return {"id": orig_id, "name": name, "subtitle": sub or "Android", "type": "android",
            "package": pkg, "enabled": True}, None


def active_tiles(cfg):
    """Engedélyezett csempék listája (legfeljebb MAX_TILES)."""
    return [t for t in cfg.get("tiles", []) if t.get("enabled", True)][:pth_settings.MAX_TILES]


def tile_type_label(tile):
    t = tile.get("type", "webapp")
    return {
        "webapp": "Weboldal",
        "browser": "Böngésző",
        "app": "Program",
        "android": "Android app",
        "command": "Parancs",
    }.get(t, t)


def tile_detail_text(tile, cfg):
    t = tile.get("type", "webapp")
    if t in ("webapp", "browser"):
        return pth_settings.resolve_tile_url(tile, cfg) or tile.get("subtitle", "")
    if t == "app":
        return str(tile.get("desktop_id") or tile.get("subtitle") or "")
    if t == "android":
        return str(tile.get("package") or tile.get("subtitle") or "")
    return str(tile.get("subtitle") or "")


def _sync_blocking(m):
    """Root segéddel frissíti a labwc rc.xml-t, ikonokat és .desktop fájlokat,
    majd újragenerálja a felhasználói labwc konfigot és újratölti a labwc-t.
    Blokkol: csak a sorosított háttér-munkás hívja. Visszaad: (ok, üzenet)."""
    if os.environ.get("PTH_TEST"):
        return True, "Teszt módban mentve"
    user = pth_settings.login_user()
    rc1, _o1, err1 = m.run(m.root_cmd("tiles-sync", user), 30)
    if rc1 != 0:
        lines = err1.strip().splitlines()
        return False, (lines[-1] if lines else "szinkron hiba")
    m.run(["python3", m.DISPLAY_SCRIPT, "prepare"], 15)
    if os.environ.get("LABWC_PID"):
        m.run(["labwc", "--reconfigure"], 5)
    return True, "Gyorsbillentyűk és ikonok frissítve"


class _TileSyncWorker:
    """Egyetlen sorosított háttér-munkás a csempék mentéséhez és rendszer-szinkronjához.

    A gyors egymás utáni Fel / Le / Törlés koppintások korábban mind külön szálon
    indítottak root `tiles-sync`-et (párhuzamosan írták az rc.xml-t és a .desktop
    fájlokat, a régebbi eredmény felülírhatta az újabb feliratát). Itt a kérések
    sorban mennek; a közben felgyűlteket összevonja: a legutolsó pillanatképet írja
    ki (settings.write_snapshot – régebbi soha nem írja felül az újabbat), majd
    egyszer szinkronizál. Minden kérés visszahívása megkapja az eredményt."""

    def __init__(self):
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._thread = None

    def submit(self, m, snap=None, done=None):
        self._q.put((m, snap, done))
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()

    def _run(self):
        while True:
            jobs = [self._q.get()]
            while True:
                try:
                    jobs.append(self._q.get_nowait())
                except queue.Empty:
                    break
            snaps = [j[1] for j in jobs if j[1] is not None]
            try:
                if snaps:
                    pth_settings.write_snapshot(max(snaps, key=lambda s: s[0]))
                ok, msg = _sync_blocking(jobs[-1][0])
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"mentési hiba: {e}"
            for _m, _s, done in jobs:
                if done:
                    GLib.idle_add(done, ok, msg)


_SYNC_WORKER = _TileSyncWorker()


def sync_system_tiles(m, done=None, snap=None):
    """A (lemezen lévő vagy a megadott pillanatképű) csempék rendszer-szinkronja a
    sorosított háttér-munkáson. A done(ok, üzenet) a fő szálon fut."""
    _SYNC_WORKER.submit(m, snap, done)


class TileContextMenu:
    """Launcheren belüli felugró menü hosszú nyomáshoz (kezdőlap és Összes app)."""

    def __init__(self, launcher, px):
        self.app = launcher
        self.px = px
        self.visible = False
        self._build()

    def _build(self):
        px = self.px
        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True, vexpand=True,
            css_classes=["modal-backdrop"],
        )
        self.backdrop.set_visible(False)

        click = Gtk.GestureClick()
        click.connect("released", self._on_backdrop_click)
        self.backdrop.add_controller(click)

        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(4),
            css_classes=["modal-panel"],
            halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
            width_request=px(620),
        )
        self.title_lbl = _line("", ("menu-title",), margin_bottom=px(2))
        self.sub_lbl = _wrap("", ("info-s", "mono", "dim"), margin_bottom=px(10))
        self.btn_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        self.panel.append(self.title_lbl)
        self.panel.append(self.sub_lbl)
        self.panel.append(self.btn_box)
        self.backdrop.append(self.panel)

    def _on_backdrop_click(self, _gesture, _n, x, y):
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        self.hide()

    def show_actions(self, title, subtitle, actions):
        """actions: list of (label_text, css_extra_or_None, enabled_bool, callback)."""
        self.title_lbl.set_label(title)
        self.sub_lbl.set_label(subtitle)
        self.sub_lbl.set_visible(bool(subtitle))

        # Töröljük a régi gombokat
        ch = self.btn_box.get_first_child()
        while ch:
            nxt = ch.get_next_sibling()
            self.btn_box.remove(ch)
            ch = nxt

        for text, extra, enabled, cb in actions:
            css = ["row", "modal-btn"] + ([extra] if extra else [])
            b = Gtk.Button(css_classes=css)
            b.set_child(_line(text, (), xalign=0.0))
            b.set_sensitive(enabled)
            b.connect("clicked", lambda _b, f=cb: (self.hide(), f()))
            self.btn_box.append(b)

        cancel = Gtk.Button(css_classes=["row", "modal-btn"], margin_top=self.px(6))
        cancel.set_child(_line("Mégse", (), xalign=0.5))
        cancel.connect("clicked", lambda *_: self.hide())
        self.btn_box.append(cancel)

        self.visible = True
        self.backdrop.set_visible(True)

    def hide(self):
        self.visible = False
        self.backdrop.set_visible(False)


class TilesManager:
    """Csempeszerkesztő oldalak (tiles + tile_edit) és kezdőlapi rácskezelés."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.px = m.px
        self._edit_index = None   # None = új csempe, int = meglévő index a SETTINGS["tiles"]-ban
        self._edit_type = "webapp"
        self._edit_return = "tiles"
        self._selected_desktop_id = ""
        self._android_apps_cache = {}
        self._last_auto_and_name = ""
        self._long_press_ts = 0.0
        self._list_sig = None
        self._save_gen = 0        # a legutóbbi mentés sorszáma (elavult felirat kiszűrése)
        self.ctx_menu = TileContextMenu(launcher, self.px)

    def add_pages(self, stack, overlay):
        stack.add_named(self._build_list_page(), "tiles")
        stack.add_named(self._build_edit_page(), "tile_edit")
        overlay.add_overlay(self.ctx_menu.backdrop)

    # ------------------------------------------------------------------
    # KEZDŐLAPI CSEMPERÁCS (1..6 egy sor, 7..12 két sor, Összes mindig ott)
    # ------------------------------------------------------------------
    def populate_home_grid(self, container):
        px = self.px
        self.m.clear(container)
        self.app.app_subs = {}
        cfg = self.m.SETTINGS
        apps = self.m.APPS[:pth_settings.MAX_TILES]
        n = len(apps)

        # Az aktív csempék indexei a SETTINGS["tiles"] listában (szerkesztés/törléshez)
        raw_indices = [
            idx for idx, t in enumerate(cfg.get("tiles", []))
            if t.get("enabled", True)
        ][:pth_settings.MAX_TILES]

        two_rows = n >= 7
        compact = n >= 5

        def make_btn(pos):
            name, sub, _cmd, state, _match = apps[pos]
            raw_idx = raw_indices[pos] if pos < len(raw_indices) else None
            return self._home_tile_button(name, sub, pos, state, raw_idx, two_rows, compact)

        all_btn = self._home_tile_button("Összes", "minden app", None, "drawer", None, two_rows, compact)

        if not two_rows:
            row = Gtk.Box(spacing=px(2), homogeneous=True, height_request=px(220))
            for i in range(n):
                row.append(make_btn(i))
            row.append(all_btn)
            container.append(row)
        else:
            total = n + 1  # + Összes
            top_n = (total + 1) // 2
            row1 = Gtk.Box(spacing=px(2), homogeneous=True, height_request=px(124))
            row2 = Gtk.Box(spacing=px(2), homogeneous=True, height_request=px(124))
            for i in range(n):
                (row1 if i < top_n else row2).append(make_btn(i))
            row2.append(all_btn)
            container.append(row1)
            container.append(row2)

    def _home_tile_button(self, name, sub, index, state, raw_idx, two_rows, compact):
        css = ["app"]
        if two_rows:
            css.append("app-small")
        elif compact:
            css.append("app-compact")
        b = Gtk.Button(css_classes=css)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        top = Gtk.Box(spacing=self.px(6))
        s = self.m.label(
            sub, ["app-sub", "mono"], ellipsize=Pango.EllipsizeMode.END,
            width_chars=1, max_width_chars=1, hexpand=True,
        )
        spin = Gtk.Spinner(css_classes=["tile-spin"])
        spin.set_visible(False)
        top.append(s)
        top.append(spin)
        n_lbl = self.m.label(
            name, ["app-name"], valign=Gtk.Align.END, vexpand=True,
            ellipsize=Pango.EllipsizeMode.END, width_chars=1, max_width_chars=1,
        )
        box.append(top)
        box.append(n_lbl)
        b.set_child(box)

        if state:
            self.app.app_subs[state] = (s, sub)

        if index is None:
            b.connect("clicked", lambda *_: self.app.show("apps"))
            return b

        # Hosszú nyomás → Szerkesztés / Eltávolítás (launcheren belüli menü)
        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda _g, _x, _y, r=raw_idx, nm=name:
                   self._on_home_tile_long_press(r, nm))
        b.add_controller(lp)

        def clicked(btn):
            if time.monotonic() - self._long_press_ts < 0.8:
                return
            if btn.has_css_class("launching"):
                return
            if state == "android":
                tile_cfg = (self.m.SETTINGS.get("tiles") or [])[raw_idx] if raw_idx is not None else {}
                pkg = str(tile_cfg.get("package") or "").strip()
                if not pkg:
                    cmd = self.m.APPS[index][2]
                    if isinstance(cmd, list) and len(cmd) >= 4:
                        pkg = str(cmd[3])
                self.app.begin_tile_launch(btn, s, sub, spin, keep_until_ready=True, timeout_s=95)
                self.app.update_tile_launch(btn, "Android indítása…")

                def work():
                    ok, msg = pth_android.launch_app(
                        pkg,
                        on_progress=lambda m: GLib.idle_add(self.app.update_tile_launch, btn, m),
                    )
                    GLib.idle_add(self.app.finish_tile_launch, btn, None if ok else msg)

                threading.Thread(target=work, daemon=True).start()
                return

            self.app.begin_tile_launch(btn, s, sub, spin, keep_until_ready=False, timeout_s=10)
            key = pth_settings.tile_keybind_key(index)
            launched = False
            if key:
                launched = self.m.spawn(["wtype", "-M", "logo", "-k", key, "-m", "logo"])
            if not launched:
                self.m.launch_tile_entry(self.m.APPS[index])

        b.connect("clicked", clicked)
        return b

    def _on_home_tile_long_press(self, raw_idx, name):
        self._long_press_ts = time.monotonic()
        if raw_idx is None:
            return
        can_remove = len(active_tiles(self.m.SETTINGS)) > pth_settings.MIN_TILES
        sub = "" if can_remove else "Legalább 1 csempének maradnia kell a kezdőlapon."
        self.ctx_menu.show_actions(
            name, sub,
            [
                ("Szerkesztés", None, True, lambda: self.open_edit(raw_idx, return_to="home")),
                ("Eltávolítás a kezdőlapról", "danger", can_remove, lambda: self._remove_tile(raw_idx)),
            ],
        )

    # ------------------------------------------------------------------
    # ÖSSZES APP HOSSZÚ NYOMÁS → „Kezdőlapra”
    # ------------------------------------------------------------------
    def attach_drawer_long_press(self, btn, app_info):
        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda _g, _x, _y, a=app_info: self._on_drawer_long_press(a))
        btn.add_controller(lp)

    def was_just_long_pressed(self):
        return (time.monotonic() - self._long_press_ts) < 0.8

    def _on_drawer_long_press(self, app_info):
        self._long_press_ts = time.monotonic()
        name = app_info.get_display_name() or "Alkalmazás"
        aid = app_info.get_id() or ""
        cur_active = active_tiles(self.m.SETTINGS)
        full = len(cur_active) >= pth_settings.MAX_TILES
        already = any(
            (t.get("type") == "app" and t.get("desktop_id") == aid)
            or (t.get("type") == "android" and aid.startswith("waydroid.")
                and t.get("package") == aid[len("waydroid."):].removesuffix(".desktop"))
            for t in cur_active
        )
        if already:
            sub = "Ez az alkalmazás már szerepel a kezdőlapon."
        elif full:
            sub = f"Elérted a maximumot ({pth_settings.MAX_TILES} csempe)."
        else:
            sub = "Hozzáadás a kezdőlapi csempékhez."
        self.ctx_menu.show_actions(
            name, sub,
            [("Kezdőlapra", "on", (not full and not already),
              lambda: self._pin_app_to_home(app_info))],
        )

    def _pin_app_to_home(self, app_info):
        if len(active_tiles(self.m.SETTINGS)) >= pth_settings.MAX_TILES:
            return
        name = app_info.get_display_name() or "Alkalmazás"
        aid = app_info.get_id() or ""
        if aid.startswith("waydroid.") and aid.count(".") > 1:
            pkg = aid[len("waydroid."):].removesuffix(".desktop")
            tile = {
                "id": f"android_{uuid.uuid4().hex[:8]}",
                "name": name,
                "subtitle": "Android",
                "type": "android",
                "package": pkg,
                "enabled": True,
            }
        else:
            tile = {
                "id": f"app_{uuid.uuid4().hex[:8]}",
                "name": name,
                "subtitle": "Program",
                "type": "app",
                "desktop_id": aid,
                "enabled": True,
            }
        self.m.SETTINGS.setdefault("tiles", []).append(tile)
        self._save_and_sync(f"Hozzáadva a kezdőlaphoz: {name}", status_lbl=self.app.drawer_status)

    # ------------------------------------------------------------------
    # CSEMPESZERKESZTŐ LISTA OLDAL (tiles)
    # ------------------------------------------------------------------
    def _build_list_page(self):
        px = self.px
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(16),
            css_classes=["page"], margin_start=px(56), margin_end=px(56),
            margin_top=px(30), margin_bottom=px(24),
        )
        head = Gtk.Box(spacing=px(4))
        back = Gtk.Button(label="← Vissza", css_classes=["back"])
        back.connect("clicked", lambda *_: self.app.go_back("home_cfg"))
        head.append(back)
        head.append(_line("Csempék", ("page-title",), hexpand=True, margin_start=px(28)))
        self.add_btn = Gtk.Button(label="+ Új csempe", css_classes=["back", "on"])
        self.add_btn.connect("clicked", lambda *_: self.open_edit(None, return_to="tiles"))
        head.append(self.add_btn)
        page.append(head)

        self.list_status = _line("", ("status", "mono"))
        page.append(self.list_status)

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=False,
        )
        scroll.set_kinetic_scrolling(True)
        scroll.set_overlay_scrolling(True)
        scroll.set_child(self.list_box)
        page.append(scroll)
        return page

    def refresh_list(self):
        px = self.px
        tiles = self.m.SETTINGS.get("tiles", [])
        act = [i for i, t in enumerate(tiles) if t.get("enabled", True)]
        n_act = len(act)
        sig = tuple(
            (i, tiles[i].get("id"), tiles[i].get("name"), tiles[i].get("subtitle"),
             tiles[i].get("type"), tile_detail_text(tiles[i], self.m.SETTINGS))
            for i in act
        )
        if sig == self._list_sig:
            return
        self._list_sig = sig
        self.m.clear(self.list_box)
        self.add_btn.set_sensitive(n_act < pth_settings.MAX_TILES)
        layout_hint = "egy sor" if n_act <= 6 else "két sor (kisebb csempék)"
        self.list_status.set_label(
            f"{n_act} / {pth_settings.MAX_TILES} aktív csempe · elrendezés: {layout_hint} · "
            "az „Összes” gomb mindig megjelenik"
        )

        for pos, idx in enumerate(act):
            t = tiles[idx]
            row = Gtk.Box(spacing=px(4), css_classes=["tile-row"])
            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2),
                           hexpand=True, valign=Gtk.Align.CENTER,
                           margin_start=px(20), margin_end=px(12))
            info.append(_line(t.get("name", "?"), ("menu-title",)))
            detail = tile_detail_text(t, self.m.SETTINGS)
            sub_txt = f"{tile_type_label(t)}" + (f" · {detail}" if detail else "")
            info.append(_line(sub_txt, ("info-s", "mono", "dim")))
            row.append(info)

            b_up = Gtk.Button(css_classes=["chip"], width_request=px(108))
            self.m.btn_label(b_up, "Fel")
            b_up.set_sensitive(pos > 0)
            b_up.connect("clicked", lambda _b, i=idx, p=pos: self._move_tile(i, act[p - 1]))
            row.append(b_up)

            b_dn = Gtk.Button(css_classes=["chip"], width_request=px(108))
            self.m.btn_label(b_dn, "Le")
            b_dn.set_sensitive(pos < n_act - 1)
            b_dn.connect("clicked", lambda _b, i=idx, p=pos: self._move_tile(i, act[p + 1]))
            row.append(b_dn)

            b_ed = Gtk.Button(css_classes=["chip"], width_request=px(228))
            self.m.btn_label(b_ed, "Szerkesztés")
            b_ed.connect("clicked", lambda _b, i=idx: self.open_edit(i, return_to="tiles"))
            row.append(b_ed)

            b_del = Gtk.Button(css_classes=["chip", "danger"], width_request=px(150))
            self.m.btn_label(b_del, "Törlés")
            b_del.set_sensitive(n_act > pth_settings.MIN_TILES)
            b_del.connect("clicked", lambda _b, i=idx: self._remove_tile(i))
            row.append(b_del)

            self.list_box.append(row)

    def _move_tile(self, idx_a, idx_b):
        tiles = self.m.SETTINGS.get("tiles", [])
        if 0 <= idx_a < len(tiles) and 0 <= idx_b < len(tiles):
            tiles[idx_a], tiles[idx_b] = tiles[idx_b], tiles[idx_a]
            self._save_and_sync("Sorrend mentve", status_lbl=self.list_status)
            self.refresh_list()

    def _remove_tile(self, raw_idx):
        tiles = self.m.SETTINGS.get("tiles", [])
        if len(active_tiles(self.m.SETTINGS)) <= pth_settings.MIN_TILES:
            self.list_status.set_label("Legalább 1 csempének maradnia kell")
            return
        if 0 <= raw_idx < len(tiles):
            removed = tiles.pop(raw_idx)
            self._save_and_sync(f"Eltávolítva: {removed.get('name', '')}", status_lbl=self.list_status)
            if self.app.stack.get_visible_child_name() == "tiles":
                self.refresh_list()

    def _save_and_sync(self, msg, status_lbl=None):
        # A pillanatkép a fő szálon készül (a közös SETTINGS csak itt módosul); a lemezre
        # írás (fsync) és a root szinkron a sorosított háttér-munkáson fut.
        snap = pth_settings.snapshot(self.m.SETTINGS)
        self.app.reload_tiles()
        self._save_gen = getattr(self, "_save_gen", 0) + 1
        gen = self._save_gen
        if status_lbl is not None:
            status_lbl.set_label(msg + " · szinkronizálás…")

        def synced(ok, detail):
            # csak a legutolsó mentés eredménye írja a feliratot (a korábbiaké elavult)
            if status_lbl is not None and gen == self._save_gen:
                status_lbl.set_label(f"{msg} · {detail}" if ok else f"{msg} (figyelem: {detail})")
            return False
        sync_system_tiles(self.m, synced, snap=snap)

    # ------------------------------------------------------------------
    # CSEMPE SZERKESZTŐ / ÚJ CSEMPE OLDAL (tile_edit)
    # ------------------------------------------------------------------
    def _build_edit_page(self):
        px = self.px
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(14),
            css_classes=["page"], margin_start=px(56), margin_end=px(56),
            margin_top=px(30), margin_bottom=px(24),
        )
        head = Gtk.Box(spacing=px(4))
        back = Gtk.Button(label="← Vissza", css_classes=["back"])
        back.connect("clicked", lambda *_: self._edit_cancel())
        head.append(back)
        self.edit_title = _line("Új csempe", ("page-title",), hexpand=True, margin_start=px(28))
        head.append(self.edit_title)
        save_btn = Gtk.Button(label="Mentés", css_classes=["back", "on"])
        save_btn.connect("clicked", lambda *_: self._edit_save())
        head.append(save_btn)
        page.append(head)

        self.edit_status = _line("", ("status", "mono"))
        page.append(self.edit_status)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(10))
        scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=False,
        )
        scroll.set_kinetic_scrolling(True)
        scroll.set_overlay_scrolling(True)
        scroll.set_child(content)
        page.append(scroll)

        # Típus választó (3 típus)
        content.append(_line("CSEMPE TÍPUSA", ("key", "mono")))
        trow = Gtk.Box(spacing=px(2), homogeneous=True)
        self.type_btns = {}
        for tkey, tlbl in (("webapp", "Weboldal saját ablakban"),
                           ("app", "Telepített program"),
                           ("android", "Android app")):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, tlbl)
            b.connect("clicked", lambda _b, k=tkey: self._set_edit_type(k))
            self.type_btns[tkey] = b
            trow.append(b)
        content.append(trow)

        # Közös Név + Kis felirat mezők (felül, hogy az OSK ne takarja!)
        mrow = Gtk.Box(spacing=px(8))
        self.ed_name = Gtk.Entry(placeholder_text="Csempe neve (pl. YouTube)", hexpand=True)
        self.ed_sub = Gtk.Entry(placeholder_text="Kis felirat (opcionális)", hexpand=True)
        mrow.append(self.ed_name)
        mrow.append(self.ed_sub)
        content.append(mrow)

        # Típus-specifikus rész
        self.ed_url_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        self.ed_url_box.append(_line("WEBOLDAL CÍME (URL)", ("key", "mono")))
        self.ed_url = Gtk.Entry(placeholder_text="https://pelda.hu", hexpand=True)
        self.ed_url_box.append(self.ed_url)
        content.append(self.ed_url_box)

        self.ed_app_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        self.ed_app_box.append(_line("VÁLASSZ TELEPÍTETT PROGRAMOT", ("key", "mono")))
        self.ed_app_sel_lbl = _line("Nincs kiválasztva", ("info-s", "mono", "dim"))
        self.ed_app_box.append(self.ed_app_sel_lbl)
        self.ed_app_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        self.ed_app_box.append(self.ed_app_list)
        content.append(self.ed_app_box)

        self.ed_and_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        self.ed_and_box.append(_line("ANDROID CSOMAGNÉV (WAYDROID)", ("key", "mono")))
        self.ed_pkg = Gtk.Entry(placeholder_text="com.pelda.app", hexpand=True)
        self.ed_and_box.append(self.ed_pkg)
        self.ed_and_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        self.ed_and_box.append(self.ed_and_list)
        content.append(self.ed_and_box)

        return page

    def open_edit(self, raw_idx, return_to="tiles"):
        self._edit_index = raw_idx
        self._edit_return = return_to
        self._last_auto_and_name = ""
        self.edit_status.set_label("")
        if raw_idx is None:
            self.edit_title.set_label("Új csempe")
            self.ed_name.set_text("")
            self.ed_sub.set_text("")
            self.ed_url.set_text("https://")
            self.ed_pkg.set_text("")
            self._selected_desktop_id = ""
            self._set_edit_type("webapp")
        else:
            t = self.m.SETTINGS.get("tiles", [])[raw_idx]
            self.edit_title.set_label(f"Szerkesztés: {t.get('name', '')}")
            self.ed_name.set_text(str(t.get("name") or ""))
            self.ed_sub.set_text(str(t.get("subtitle") or ""))
            ttype = t.get("type", "webapp")
            if ttype == "browser":
                ttype = "webapp"
            self.ed_url.set_text(str(t.get("url") or ""))
            self.ed_pkg.set_text(str(t.get("package") or ""))
            self._selected_desktop_id = str(t.get("desktop_id") or "")
            self._set_edit_type(ttype if ttype in ("webapp", "app", "android") else "webapp")
        self.app.show("tile_edit")

    def _set_edit_type(self, tkey):
        self._edit_type = tkey
        for k, b in self.type_btns.items():
            if k == tkey:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")
        self.ed_url_box.set_visible(tkey == "webapp")
        self.ed_app_box.set_visible(tkey == "app")
        self.ed_and_box.set_visible(tkey == "android")
        if tkey == "app":
            self._populate_app_picker()
        elif tkey == "android":
            self._populate_android_picker()

    def _populate_app_picker(self):
        self.m.clear(self.ed_app_list)
        apps = [
            a for a in Gio.AppInfo.get_all()
            if pth_app_filter.should_show_app_info(a, self.m.SETTINGS)
            and not (a.get_id() or "").startswith("waydroid.")
        ]
        apps.sort(key=lambda a: a.get_display_name().lower())
        sel_name = ""
        for a in apps:
            aid = a.get_id() or ""
            nm = a.get_display_name() or aid
            is_sel = (aid == self._selected_desktop_id)
            if is_sel:
                sel_name = f"{nm} ({aid})"
            b = Gtk.Button(css_classes=["row"] + (["on"] if is_sel else []))
            self.m.btn_label(b, f"{nm}   ·   {aid}", xalign=0.0)
            b.connect("clicked", lambda _b, n=nm, d=aid: self._pick_desktop_app(n, d))
            self.ed_app_list.append(b)
        self.ed_app_sel_lbl.set_label(f"Kiválasztva: {sel_name}" if sel_name else "Koppints egy programra a listából")

    def _pick_desktop_app(self, name, desktop_id):
        self._selected_desktop_id = desktop_id
        if not self.ed_name.get_text().strip():
            self.ed_name.set_text(name)
        if not self.ed_sub.get_text().strip():
            self.ed_sub.set_text("Program")
        self._populate_app_picker()

    def _collect_android_apps(self, query_waydroid=False):
        found = {}
        for a in Gio.AppInfo.get_all():
            aid = a.get_id() or ""
            if aid.startswith("waydroid.") and aid.count(".") > 1:
                pkg = aid[len("waydroid."):].removesuffix(".desktop")
                found[pkg] = {
                    "package": pkg,
                    "name": a.get_display_name() or pkg,
                    "icon": "",
                    "gicon": a.get_icon(),
                }
        for item in pth_android.list_installed_apps(query_waydroid=query_waydroid):
            pkg = item["package"]
            prev = found.get(pkg) or {}
            found[pkg] = {
                "package": pkg,
                "name": item.get("name") or prev.get("name") or pkg,
                "icon": item.get("icon") or prev.get("icon") or "",
                "gicon": prev.get("gicon"),
            }
        for pkg, info in self._android_apps_cache.items():
            found.setdefault(pkg, info)
        keep = set((self.m.SETTINGS.get("android") or {}).get("keep_enabled_apps") or [])
        cur_pkg = self.ed_pkg.get_text().strip()
        filtered = {}
        for pkg, info in found.items():
            if pkg in pth_android.HIDDEN_INTERNAL_PACKAGES and pkg != cur_pkg:
                continue
            if pkg in pth_android.DEFAULT_DISABLED_MAP and pkg not in keep and pkg != cur_pkg:
                continue
            filtered[pkg] = info
        return filtered

    def _populate_android_picker(self):
        self.m.clear(self.ed_and_list)
        found = self._collect_android_apps(query_waydroid=False)
        self._android_apps_items = found
        self._render_android_list(found)

        # Háttérben élő waydroid app list (csak ha már fut, ne ébressze fel alvásból)
        def work():
            if pth_android.detailed_status() != "running":
                return
            items = pth_android.list_installed_apps(query_waydroid=True)
            if items:
                for it in items:
                    self._android_apps_cache[it["package"]] = {
                        "package": it["package"],
                        "name": it["name"],
                        "icon": it.get("icon") or "",
                        "gicon": None,
                    }
                merged = self._collect_android_apps(query_waydroid=False)
                self._android_apps_items = merged
                GLib.idle_add(self._render_android_list, merged)
        threading.Thread(target=work, daemon=True).start()

    def _android_icon_widget(self, info):
        sz = self.px(48)
        icon_path = info.get("icon") or ""
        if icon_path and os.path.isfile(icon_path):
            img = Gtk.Image.new_from_file(icon_path)
        elif info.get("gicon") is not None:
            img = Gtk.Image.new_from_gicon(info["gicon"])
        else:
            img = Gtk.Image.new_from_icon_name("application-x-executable")
        img.set_pixel_size(sz)
        return img

    def _render_android_list(self, items_dict):
        self.m.clear(self.ed_and_list)
        if not items_dict:
            self.ed_and_list.append(_wrap(
                "Nem látható Waydroid alkalmazáslista (indítsd el az Androidot, vagy írd be kézzel a csomagnevet fent).",
                ("info-s", "mono", "dim"),
            ))
            return
        px = self.px
        cur_pkg = self.ed_pkg.get_text().strip()
        for pkg, info in sorted(items_dict.items(), key=lambda kv: kv[1]["name"].lower()):
            nm = info["name"]
            b = Gtk.Button(css_classes=["row"] + (["on"] if pkg == cur_pkg else []))
            hb = Gtk.Box(spacing=px(14), valign=Gtk.Align.CENTER)
            hb.append(self._android_icon_widget(info))
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
            vb.append(_line(nm, ("menu-title",)))
            vb.append(_line(pkg, ("info-s", "mono", "dim")))
            hb.append(vb)
            b.set_child(hb)
            b.connect("clicked", lambda _b, n=nm, p=pkg: self._pick_android_app(n, p))
            self.ed_and_list.append(b)

    def _pick_android_app(self, name, pkg):
        self.ed_pkg.set_text(pkg)
        cur_name = self.ed_name.get_text().strip()
        if not cur_name or cur_name == self._last_auto_and_name:
            self.ed_name.set_text(name)
            self._last_auto_and_name = name
        if not self.ed_sub.get_text().strip():
            self.ed_sub.set_text("Android")
        if getattr(self, "_android_apps_items", None):
            self._render_android_list(self._android_apps_items)

    def _edit_cancel(self):
        self.m.set_osk_visible(False)
        self.app.go_back(self._edit_return)

    def _edit_save(self):
        self.m.set_osk_visible(False)
        name = self.ed_name.get_text().strip()
        sub = self.ed_sub.get_text().strip()
        if not name:
            self.edit_status.set_label("Add meg a csempe nevét")
            return
        tiles = self.m.SETTINGS.setdefault("tiles", [])
        if self._edit_index is None and len(active_tiles(self.m.SETTINGS)) >= pth_settings.MAX_TILES:
            self.edit_status.set_label(f"Legfeljebb {pth_settings.MAX_TILES} csempe lehet")
            return

        orig = tiles[self._edit_index] if self._edit_index is not None else {}
        new_tile, err = build_tile(self._edit_type, name, sub, url=self.ed_url.get_text(),
                                   desktop_id=self._selected_desktop_id,
                                   package=self.ed_pkg.get_text(), orig=orig)
        if err:
            self.edit_status.set_label(err)
            return

        if self._edit_index is None:
            tiles.append(new_tile)
        else:
            tiles[self._edit_index] = new_tile

        ret = self._edit_return
        self.app.go_back(ret)
        status_target = self.list_status if ret == "tiles" else None
        self._save_and_sync(f"Mentve: {name}", status_lbl=status_target)
        if ret == "tiles":
            self.refresh_list()
