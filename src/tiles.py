#!/usr/bin/env python3
"""Pi5 Touch Home – kezdőlapi 1–12 csempés rács, hosszú nyomás menük és a csempék mentése.

Funkciók:
  - Kezdőlapi csempék kirajzolása: 1–6 csempe egy sorban, 7–12 két sorban kisebb mérettel;
    az „Összes” gomb mindig ott van, nem számít bele a 12-be.
  - Telefonos hosszú nyomás gesztusok (Gtk.GestureLongPress):
      * Kezdőlapi csempén → launcheren belüli menü: „Szerkesztés” / „Eltávolítás”
        (a Szerkesztés a Beállítások › Kezdőlap csempeszerkesztőjét nyitja: settings_home.py)
      * „Összes app”-ban → launcheren belüli menü: „Kezdőlapra”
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
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import android as pth_android  # noqa: E402
import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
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
    A Beállítások › Kezdőlap csempeszerkesztője használja."""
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
    """Kezdőlapi csemperács, hosszú nyomásos menü, „Kezdőlapra” az Összes appból, mentés és
    rendszerszinkron. (A szerkesztő a v0.3-tól a Beállítások › Kezdőlap kategóriában van.)"""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.px = m.px
        self._long_press_ts = 0.0
        self._save_gen = 0        # a legutóbbi mentés sorszáma (elavult felirat kiszűrése)
        self.ctx_menu = TileContextMenu(launcher, self.px)

    def add_pages(self, overlay):
        overlay.add_overlay(self.ctx_menu.backdrop)

    # ------------------------------------------------------------------
    # KEZDŐLAPI CSEMPERÁCS (1..6 egy sor, 7..12 két sor, Összes mindig ott)
    # ------------------------------------------------------------------
    def populate_home_grid(self, container):
        dp = pth_ds.dp
        S = pth_design.SIZE
        self.m.clear(container)
        self.app.app_subs = {}
        self.app.all_tile_icon = None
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

        all_btn = self._home_tile_button("Összes", "Minden app", None, "drawer", None, two_rows, compact)
        gap = dp(S["plate_gap"])

        if not two_rows:
            row = Gtk.Box(spacing=gap, homogeneous=True, height_request=dp(S["home_tile_h"]))
            for i in range(n):
                row.append(make_btn(i))
            row.append(all_btn)
            container.append(row)
        else:
            total = n + 1  # + Összes
            top_n = (total + 1) // 2
            h = dp(S["home_tile_small_h"])
            row1 = Gtk.Box(spacing=gap, homogeneous=True, height_request=h)
            row2 = Gtk.Box(spacing=gap, homogeneous=True, height_request=h)
            for i in range(n):
                (row1 if i < top_n else row2).append(make_btn(i))
            row2.append(all_btn)
            container.append(row1)
            container.append(row2)

    def _home_tile_button(self, name, sub, index, state, raw_idx, two_rows, compact):
        dp = pth_ds.dp
        css = ["ds-home-tile"]
        if two_rows:
            css.append("is-small")
        elif compact:
            css.append("is-compact")
        if index is None:
            css.append("is-all")
        b = Gtk.Button(css_classes=css)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        top = Gtk.Box(spacing=dp(6))
        s = pth_ds.label(sub, ("ds-home-tile-sub",), hexpand=True)
        top.append(s)
        if index is None:
            icon = pth_ds.Icon("kezdolap")
            icon.set_color(pth_design.palette(self.app.current_ds_theme())["dim"])
            self.app.all_tile_icon = icon
            top.append(icon.widget)
        else:
            spin = Gtk.Spinner(css_classes=["ds-spinner"], width_request=dp(18),
                               height_request=dp(18))
            spin.set_visible(False)
            top.append(spin)
        n_lbl = pth_ds.label(name, ("ds-home-tile-name",), valign=Gtk.Align.END, vexpand=True)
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
                ("Szerkesztés", None, True, lambda: self.open_edit(raw_idx)),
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

    def _remove_tile(self, raw_idx):
        """A kezdőlapi hosszú nyomás „Eltávolítás” művelete (legalább 1 csempe marad)."""
        tiles = self.m.SETTINGS.get("tiles", [])
        if len(active_tiles(self.m.SETTINGS)) <= pth_settings.MIN_TILES:
            return
        if 0 <= raw_idx < len(tiles):
            removed = tiles.pop(raw_idx)
            self._save_and_sync(f"Eltávolítva: {removed.get('name', '')}")
            home = self.app.settings_frame.impl("kezdolap")
            if home is not None:
                home.refresh_list(force=True)

    def open_edit(self, raw_idx):
        """Kezdőlapi hosszú nyomás → „Szerkesztés”: Beállítások › Kezdőlap › Csempe."""
        fr = self.app.settings_frame
        self.app.open_settings("kezdolap")
        fr.impl("kezdolap").open_edit(raw_idx)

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
