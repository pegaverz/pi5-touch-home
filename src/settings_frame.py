#!/usr/bin/env python3
"""Pi5 Touch Home – két paneles Beállítások (v0.3, a dizájnrendszer mintaoldala).

Bal oldalon mindig a kategóriasáv (élő összefoglalóval), jobbra a kategória lapja; a
mélyebb részletek aloldalon nyílnak a jobb panelen belül (saját címmel, az alsó
dokk „← Vissza” gombja lép vissza).
A launcher Gtk.Stack-jében „settings” néven él; mellette csak a képernyőtisztítás zárlapja
(„clean”) tartozik ide. A v0.3 B körétől minden kategória az új rendszerben van:
Kijelző és Megjelenés (itt), Hálózat (settings_net.py), Hang (settings_sound.py), Kezdőlap
(settings_home.py), Android (settings_android.py), Szolgáltatások (settings_services.py),
Hely és idő (settings_place.py), Rendszer (settings_system.py), Fejlesztői (settings_dev.py).
A régi oldalak és a „Régi Beállítások nézet” megszűntek (docs/DESIGN.md, 6–7. fejezet).

A látható kategória 5 mp-enként frissül (tick), amíg a Beállítások látszik.

Egy kategória-objektum (impl) felülete: .nav (ds.NavStack), on_show(), on_sub(név),
tick(), és opcionálisan on_leave(név) (aloldal elhagyásakor), on_return(név) és on_status() (a
kezdőlap állapotsorának frissülésekor).

on_return(név): visszalépéskor a `név` lap került elő (a gyökér is). A lapot a már ismert adatokkal rajzolja újra,
még a becsúszás első képkockája előtt; keresést és lekérést nem indít, a görgetéshez és a beírt szöveghez nem nyúl.
Akinek aloldala van, annak kötelező. Ami háttérszálon készül el, az a végén maga frissíti a látszó lapot.
"""
import json
import os
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

import android_ui  # noqa: E402
import design  # noqa: E402
try:
    import display_brightness as pth_bright  # noqa: E402
except Exception:
    pth_bright = None
import ds  # noqa: E402
import nav_mode as pth_nav_mode  # noqa: E402
import netops  # noqa: E402
import osk_layout as pth_osk_layout  # noqa: E402
import settings as pth_settings  # noqa: E402
import settings_android  # noqa: E402
import settings_dev  # noqa: E402
import settings_home  # noqa: E402
import settings_net  # noqa: E402
import settings_photo  # noqa: E402
import settings_place  # noqa: E402
import settings_services  # noqa: E402
import settings_sound  # noqa: E402
import settings_system  # noqa: E402
import wallpaper as pth_wallpaper  # noqa: E402

# (kulcs, név) – a sáv sorrendje
CATEGORIES = [
    ("halozat", "Hálózat"),
    ("kijelzo", "Kijelző"),
    ("hang", "Hang"),
    ("megjelenes", "Megjelenés"),
    ("kezdolap", "Kezdőlap"),
    ("android", "Android"),
    ("szolgaltatasok", "Szolgáltatások"),
    ("hely_ido", "Hely és idő"),
    ("rendszer", "Rendszer"),
    ("fejlesztoi", "Fejlesztői"),
]

# A kiemelőszínek mintái a közös design modulból jönnek (a gyorspanel is ugyanezt használja)
ACCENT_ROWS = design.ACCENT_ROWS
PREBUILD_DELAY_MS = 4000   # induláskor ennyi után kezdi a lusta kategóriák felépítését
PREBUILD_GAP_MS = 250
TICK_SEC = 5
CLEAN_SECONDS = 30
MODE_WAIT_S = 20           # felbontásváltás után ennyi idő alatt indul újra a felület
# A Kijelző és a Megjelenés itt épül fel; a többi kategória saját modulban, lustán
IMPLS = {
    "halozat": settings_net.NetworkCategory,
    "hang": settings_sound.SoundCategory,
    "kezdolap": settings_home.HomeCategory,
    "android": settings_android.AndroidCategory,
    "szolgaltatasok": settings_services.ServicesCategory,
    "hely_ido": settings_place.PlaceCategory,
    "rendszer": settings_system.SystemCategory,
    "fejlesztoi": settings_dev.DeveloperCategory,
}



def wp_card_dp(factor):
    """Egy háttérkép-kártya szélessége dp-ben: négy férjen egy sorba nagyobb méretnél is
    (oldalsáv, margók és hézagok után maradó hely)."""
    return min(156, int((1280 / pth_settings.snap_size(factor) - 458) / 4 - 15))


def _note_clean_lock(frame):
    """A takarítási zár elindult vagy véget ért: a bemondás felirata közben nem érinthető."""
    card = getattr(getattr(frame, "app", None), "announce", None)
    if card is not None:
        card.on_clean_lock()


class SettingsFrame:
    def __init__(self, app, m):
        self.app = app
        self.m = m
        self.theme = None
        self.cats = {}           # kulcs → {"nav": NavStack, "item": Button, "sum": Label}
        self.current = None
        self._disp_cur = None
        self._disp_modes_sig = None
        self._disp_want = None   # (a most kért felbontás, meddig várunk rá)
        self._anim_on = True
        self._tick_src = 0
        self._clean_src = 0
        self._clean_left = 0
        self.clean_return = "settings"
        self.widget = Gtk.Box(css_classes=["ds"], hexpand=True, vexpand=True)
        self.widget.append(self._build_rail())
        self.sheet = Gtk.Stack(css_classes=["ds-sheet", "ds-settings-sheet"], hexpand=True,
                               vexpand=True, hhomogeneous=True, vhomogeneous=True)
        self.sheet_overlay = Gtk.Overlay(hexpand=True, vexpand=True)
        self.sheet_overlay.set_child(self.sheet)
        self.close_btn, self.close_icon = self._build_close_btn()
        self.sheet_overlay.add_overlay(self.close_btn)
        self.widget.append(self.sheet_overlay)
        for key, _title in CATEGORIES:
            impl = None
            if key == "kijelzo":
                nav = self._build_display()
            elif key == "megjelenes":
                nav = self._build_appearance()
            else:
                # a többi kategória az első látogatáskor (vagy induláskor tétlen időben) épül
                # fel: így a kezdőlap első képkockáját nem késleltetik
                nav = ds.NavStack("root", Gtk.Box())
                self.cats[key]["lazy"] = True
            self.cats[key]["impl"] = impl
            self.cats[key]["nav"] = nav
            self.sheet.add_named(nav.stack, key)
        self.set_theme("light")
        # induláskor csak kiválaszt; az adatok (pl. kijelzőmódok) első látogatáskor töltődnek
        self.select("kijelzo", animate=False, refresh=False)
        GLib.timeout_add(PREBUILD_DELAY_MS, self._prebuild_next)

    def _ensure(self, key):
        """Egy lusta kategória felépítése (egyszer)."""
        c = self.cats.get(key)
        if c is None or not c.get("lazy"):
            return
        c["lazy"] = False
        impl = IMPLS[key](self)
        self.sheet.remove(c["nav"].stack)
        self.sheet.add_named(impl.nav.stack, key)
        impl.nav.duration = design.MOTION["subpage"] if self._anim_on else 0
        c["impl"], c["nav"] = impl, impl.nav
        if self.theme is not None and hasattr(impl, "paint_icons"):
            impl.paint_icons(self.theme)

    def _prebuild_next(self):
        """Induláskor tétlen időben egyenként felépíti a még lusta kategóriákat, hogy az
        első koppintás is azonnal nyíljon (egy hívás = egy kategória, a képkockák között)."""
        for key, c in self.cats.items():
            if c.get("lazy"):
                self._ensure(key)
                GLib.timeout_add(PREBUILD_GAP_MS, self._prebuild_next)
                break
        return False

    def bg(self, work, done):
        """work() háttérszálon, done(eredmény) a fő szálon (a kategóriák közös segédje)."""
        def run():
            res = work()
            GLib.idle_add(lambda: (done(res), False)[1])
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ bezáró gomb
    def _build_close_btn(self):
        btn = Gtk.Button(css_classes=["ds-settings-close"],
                         halign=Gtk.Align.END, valign=Gtk.Align.START)
        btn.set_can_focus(False)
        btn.update_property([Gtk.AccessibleProperty.LABEL], ["Bezárás"])
        dot = Gtk.Box(css_classes=["ds-settings-close-dot"],
                      width_request=ds.dp(44), height_request=ds.dp(44),
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                      can_target=False)
        icon = ds.Icon("nav_close", size_dp=22)
        ds.center_in_frame(dot, icon.widget)
        btn.set_child(dot)
        btn.connect("clicked", lambda *_: self._close_to_home())
        return btn, icon

    def _close_to_home(self):
        if ds.any_modal_open():
            return
        stack = getattr(self.app, "stack", None)
        if stack is not None and stack.get_visible_child_name() != "settings":
            return
        now = time.monotonic()
        if now - getattr(self, "_close_ts", 0.0) < 0.45:
            return
        self._close_ts = now
        self._arm_home_tap_guard()
        if getattr(self.app, "nav", None) is not None:
            self.app.nav.go_home(reason="settings_close")
        else:
            self.app.show("home", push=False)

    def _arm_home_tap_guard(self):
        """Dupla koppintás az X gombon ne indítson el semmit az alatta megjelenő Kezdőlapon."""
        home = getattr(self.app, "home_page", None)
        if home is None:
            return
        if not getattr(self, "_home_guard_ctl", None):
            ctl = Gtk.EventControllerLegacy()
            ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            ctl.connect("event", self._on_home_guard_event)
            home.add_controller(ctl)
            self._home_guard_ctl = ctl
        self._home_guard_until = time.monotonic() + 0.45

    def _on_home_guard_event(self, ctl, event=None):
        if time.monotonic() >= getattr(self, "_home_guard_until", 0.0):
            return False
        ev = event if event is not None else ctl.get_current_event()
        if ev is None:
            return False
        if ev.get_event_type() in (
            Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE,
            Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_UPDATE, Gdk.EventType.TOUCH_END,
        ):
            return True
        return False

    # ------------------------------------------------------------------ sáv
    def _build_rail(self):
        S = design.SIZE
        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-rail"],
                       width_request=ds.dp(S["rail"]))
        rail.set_hexpand(False)   # a sorok hexpand-ja ne terjedjen fel: fix szélességű sáv
        # Nincs saját ← gomb: a Beállításokból az alsó dokk „← Vissza” gombja (és az Esc)
        # visz ki – előbb a nyitott aloldalról a kategóriára, onnan az előző oldalra.
        head = Gtk.Box(css_classes=["ds-rail-head"])
        head.append(ds.label("Beállítások", ("ds-rail-title",), valign=Gtk.Align.CENTER,
                             ellipsize=False))
        rail.append(head)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-rail-list"])
        for key, title in CATEGORIES:
            b = Gtk.Button(css_classes=["ds-rail-item"])
            hb = Gtk.Box(spacing=ds.dp(12))
            icon = ds.Icon(key)
            hb.append(icon.widget)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(2), hexpand=True,
                         valign=Gtk.Align.CENTER)
            vb.append(ds.label(title, ("ds-rail-name",)))
            sub = ds.label("", ("ds-rail-sum",))
            vb.append(sub)
            hb.append(vb)
            dots = None
            if key == "rendszer":
                dots = {}
                for kind in ("linux", "app"):
                    d = Gtk.Box(css_classes=["ds-dot", f"ds-dot-{kind}"], valign=Gtk.Align.CENTER)
                    d.set_visible(False)
                    dots[kind] = d
                    hb.append(d)
            b.set_child(hb)
            b.connect("clicked", lambda _b, k=key: self.select(k))
            if key == "fejlesztoi":
                b.set_visible(bool(self.m.SETTINGS.get("developer_mode")))
            box.append(b)
            self.cats[key] = {"item": b, "sum": sub, "dots": dots, "icon": icon}
        self.rail_scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.rail_scroll.set_kinetic_scrolling(True)
        self.rail_scroll.set_overlay_scrolling(True)
        self.rail_scroll.set_child(box)
        rail.append(self.rail_scroll)
        return rail

    def select(self, key, animate=True, refresh=True):
        if key not in self.cats:
            return
        self._ensure(key)
        if key == self.current:
            # újra a kategóriára: vissza a gyökérre
            while self.cats[key]["nav"].current() != self.cats[key]["nav"].root:
                if not self.back(animate=animate):
                    break
            return
        prev = self.current
        self.current = key
        for k, c in self.cats.items():
            ds.set_class(c["item"], "is-open", k == key)
        self.paint_icons()
        on = animate and self._anim_on
        if getattr(self.app, "win", None) is not None:
            self.app.win.set_focus(None)
        self.sheet.set_transition_type(
            Gtk.StackTransitionType.CROSSFADE if on else Gtk.StackTransitionType.NONE)
        self.sheet.set_transition_duration(design.MOTION["category"] if on else 0)
        self.sheet.set_visible_child_name(key)
        if getattr(self.app, "nav", None) is not None:
            self.app.nav.state.set_settings_path(key)
        if prev is not None:
            self._leave_all(prev)
            self.cats[prev]["nav"].reset()
        if refresh:
            self._on_category(key)
        self.scroll_rail_to(key)

    def open(self, path, animate=False):
        """Pl. "kijelzo", "kijelzo/felbontas" vagy "halozat/wifi" (teszt, mérés, és a
        kezdőlap állapotsora: WiFi → Hálózat › WiFi)."""
        parts = [p for p in str(path or "").split("/") if p]
        if not parts or parts[0] not in self.cats:
            return
        self.select(parts[0], animate=animate)   # azonos kategóriánál: vissza a gyökérre
        if len(parts) > 1:
            self.cats[parts[0]]["nav"].push(parts[1], animate=animate and self._anim_on)
            self._on_sub(parts[0], parts[1])

    def push(self, sub):
        if getattr(self.app, "win", None) is not None:
            self.app.win.set_focus(None)
        self.cats[self.current]["nav"].push(sub, animate=self._anim_on)
        if getattr(self.app, "nav", None) is not None:
            self.app.nav.state.set_settings_path(f"{self.current}/{sub}")
        self._on_sub(self.current, sub)

    def back(self, animate=True):
        """← az aloldalon; ha a gyökéren vagyunk, False."""
        nav = self.cats[self.current]["nav"]
        left = nav.current()
        if not nav.pop(animate=animate and self._anim_on):
            return False
        if getattr(self.app, "nav", None) is not None:
            cur = nav.current()
            self.app.nav.state.set_settings_path(self.current if cur == nav.root else f"{self.current}/{cur}")
        impl = self.cats[self.current].get("impl")
        if impl is not None and hasattr(impl, "on_leave"):
            impl.on_leave(left)
        self.repaint_page()
        return True

    def repaint_page(self):
        """Az épp látszó lap és a bal sáv a mostani adatokkal (lásd on_return a modul leírásában)."""
        page, impl = self.cats[self.current]["nav"].current(), self.cats[self.current].get("impl")
        if self.current == "kijelzo":
            self._display_paint()
        elif self.current == "megjelenes":
            self._appearance_refresh()
        elif impl is not None and hasattr(impl, "on_return"):
            impl.on_return(page)
        self.refresh_rail()

    def _leave_all(self, key):
        """A kategória elhagyásakor a nyitott aloldalak on_leave-je (pl. billentyűzet le)
        és az esetleges megerősítő ablak bezárása."""
        impl = self.cats[key].get("impl")
        nav = self.cats[key]["nav"]
        if impl is not None and hasattr(impl, "dismiss_modal"):
            impl.dismiss_modal()
        if impl is not None and hasattr(impl, "on_leave"):
            for name in reversed(nav.path[1:]):
                impl.on_leave(name)

    def scroll_rail_to(self, key):
        """A kiválasztott kategória mindig látható helyre gördül a sávban (pl. ha
        visszalépéskor egy lent lévő kategória aktív). Az elrendezés után fut."""
        def do():
            item = self.cats.get(key, {}).get("item")
            box = self.rail_scroll.get_child()
            if item is None or box is None or not item.get_mapped():
                return False
            ok, r = item.compute_bounds(box)
            if not ok:
                return False
            adj = self.rail_scroll.get_vadjustment()
            top, page = adj.get_value(), adj.get_page_size()
            y0, y1 = r.get_y(), r.get_y() + r.get_height()
            pad = ds.dp(12)
            if y0 - pad < top:
                adj.set_value(max(adj.get_lower(), y0 - pad))
            elif y1 + pad > top + page:
                adj.set_value(min(adj.get_upper() - page, y1 + pad - page))
            return False
        GLib.idle_add(do)

    def current_scroller(self):
        nav = self.cats[self.current]["nav"]
        w = nav.stack.get_visible_child()
        todo = [w]
        while todo:
            x = todo.pop(0)
            if isinstance(x, Gtk.ScrolledWindow):
                return x
            c = x.get_first_child()
            while c is not None:
                todo.append(c)
                c = c.get_next_sibling()
        return None

    def apply_animations(self, on):
        self._anim_on = bool(on)
        for c in self.cats.values():
            c["nav"].duration = design.MOTION["subpage"] if on else 0

    def set_theme(self, theme):
        if theme == self.theme:
            self.paint_icons()           # a kiemelés színe a témától függetlenül is válthat
            return
        if self.theme:
            self.widget.remove_css_class(f"ds-{self.theme}")
        self.theme = theme
        self.widget.add_css_class(f"ds-{theme}")
        self.paint_icons()
        if self.current and self.app.stack.get_visible_child_name() == "settings":
            self.repaint_page()          # a lapok saját színű ikonjai is váltsanak; a többi lap megnyitáskor frissül

    def paint_icons(self):
        """A sáv ikonjainak, a bezáró gombnak és a lapok saját színű elemeinek színe a témához
        és a kiválasztáshoz (a textúrák gyorsítótárból jönnek, váltáskor csak a kép cserélődik)."""
        if self.theme is None:
            return
        base, sel = design.icon_colors(self.theme)
        for k, c in self.cats.items():
            icon = c.get("icon")
            if icon is not None:
                icon.set_color(sel if k == self.current else base)
            impl = c.get("impl")
            if impl is not None and hasattr(impl, "paint_icons"):
                impl.paint_icons(self.theme)
        if getattr(self, "close_icon", None) is not None:
            self.close_icon.set_color(design.palette(self.theme)["fg"])

    # ------------------------------------------------------------------ frissítés
    def on_show(self):
        self.refresh_rail()
        self._on_category(self.current)
        if self.cats[self.current]["nav"].current() != self.cats[self.current]["nav"].root:
            self.repaint_page()          # aloldalon maradt nyitva, és közben más is változhatott
        self.scroll_rail_to(self.current)
        if not self._tick_src:
            self._tick_src = GLib.timeout_add_seconds(TICK_SEC, self._tick_timer)

    def _tick_timer(self):
        if self.app.stack.get_visible_child_name() != "settings":
            self._tick_src = 0
            return False
        self.refresh_rail()
        self.tick()
        return True

    def tick(self):
        """5 mp-enként, amíg a Beállítások látszik."""
        if self.current == "kijelzo":
            self._disp_read()
        elif self.current == "megjelenes":
            self.photo_section.refresh_count()
        impl = self.cats[self.current].get("impl")
        if impl is not None:
            impl.tick()

    def impl(self, key):
        return self.cats.get(key, {}).get("impl")

    def _on_category(self, key):
        if key == "kijelzo":
            self._display_refresh()
        elif key == "megjelenes":
            self._appearance_refresh()
        impl = self.cats[key].get("impl")
        if impl is not None:
            impl.on_show()

    def _on_sub(self, key, sub):
        if key == "kijelzo" and sub == "felbontas":
            self._disp_read()
        impl = self.cats[key].get("impl")
        if impl is not None:
            impl.on_sub(sub)

    def refresh_rail(self):
        for key, text in self.summaries().items():
            c = self.cats.get(key)
            if c is not None:
                c["sum"].set_label(text)
        dev = bool(self.m.SETTINGS.get("developer_mode"))
        self.cats["fejlesztoi"]["item"].set_visible(dev)
        if not dev and self.current == "fejlesztoi":
            self.select("rendszer", animate=False)
        impl = self.cats[self.current].get("impl") if self.current else None
        if impl is not None and hasattr(impl, "on_status"):
            impl.on_status()
        dots = self.cats["rendszer"]["dots"]
        for kind in ("linux", "app"):
            src = getattr(self.app, f"st_dot_{kind}", None)
            dots[kind].set_visible(bool(src is not None and src.get_visible()))

    def summaries(self):
        """Élő, egysoros összefoglaló kategóriánként (a sáv második sora)."""
        cfg = self.m.SETTINGS
        app = self.app

        def lbl(name):
            w = getattr(app, name, None)
            return w.get_label() if w is not None else "…"

        ws = getattr(app, "wifi_state", None)
        wifi = "…" if ws is None else netops.wifi_summary(*ws, connecting=bool(getattr(app, "_wifi_connecting", False)))
        bt = lbl("st_bt")
        net = wifi if bt in ("…", "Nincs csatlakoztatva", "nincs csatlakoztatva", "") else f"{wifi}, {bt}"
        ds_ = self.m.display_state()
        mode = ("{}×{}".format(*self._disp_want[0]) if self._disp_want
                else str(ds_.get("mode", "1280x720")).replace("x", "×"))
        mode_name = dict(design.THEME_MODES).get(design.theme_mode(cfg), "")
        if design.theme_mode(cfg) == "auto":
            mode_name += f", most {'világos' if self.theme == 'light' else 'sötét'}"
        tiles = sum(1 for t in cfg.get("tiles", []) if t.get("enabled", True))
        aud = cfg.get("audio") or {}
        vol = getattr(app, "volume", None)
        if vol is None:
            vol_txt = "Hangerő most nem olvasható"
        elif getattr(app, "muted", False):
            vol_txt = "Némítva"
        else:
            vol_txt = f"Hangerő {vol}%"
        loc = (cfg.get("location") or {}).get("name", "Budapest")
        out = {
            "halozat": net,
            "kijelzo": f"{mode}, méret: {pth_settings.size_name(ds_.get('scale_factor'))}",
            "hang": vol_txt + ", " + (
                f"billentyűhang {aud.get('keyclick_volume', 10)}%"
                if pth_settings.keyclick_mode(cfg) != "off" else "billentyűhang ki"),
            "megjelenes": f"{mode_name}, {self._wp_title()}",
            "kezdolap": f"{tiles} csempe",
            "hely_ido": self._place_summary(loc),
            "fejlesztoi": "Csak teszteléshez",
        }
        out["android"] = android_ui.menu_summary(app, cfg)
        svc = self.impl("szolgaltatasok")
        out["szolgaltatasok"] = (svc.menu_summary() if svc is not None
                                 else settings_services.menu_summary(cfg))
        if hasattr(app, "update_summary_text"):
            temp = self.m.read_int("/sys/class/thermal/thermal_zone0/temp")
            out["rendszer"] = (app.update_summary_text().replace(" · ", ", ")
                               + (f", {temp / 1000:.0f} °C" if temp else ""))
        return out

    def _place_summary(self, loc):
        """Hely és idő a sávban: a hely és a mai napnyugta (vagy napkelte, ha már lement)."""
        n = self.m.now()
        rise, sset = self.m.sun_events(n.date())
        if rise and sset:
            if n < sset:
                return f"{loc}, napnyugta {self.m.hm(sset)}"
            return f"{loc}, napkelte {self.m.hm(rise)}"
        return loc

    # ------------------------------------------------------------------ Kijelző
    def _build_display(self):
        page = ds.Page("Kijelző")
        self.disp_page = page
        plate = page.section("Felbontás és méret")
        self.res_row = ds.nav_row("Felbontás", "Kisebb felbontás, kisebb GPU-terhelés",
                                  value="…", on_tap=lambda: self.push("felbontas"))
        plate.append(self.res_row.widget)
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        cell.append(ds.label("Méret", ("ds-row-title",), ellipsize=False))
        self.size_choice = ds.Choice(list(pth_settings.SIZE_STEPS), on_select=self._size_set)
        cell.append(self.size_choice.widget)
        cell.append(ds.text("A Kezdőlap, a böngésző és az Android együtt változik. "
                            "A felület újraindul, a nyitott böngésző a következő indításkor veszi át.",
                            ("ds-row-sub",)))
        plate.append(cell)

        self.bright_plate = page.section("Fényerő")
        self.bright_cell = ds.SliderCell("Fényerő", 0, 100, 5, 100, icon="qs_bright", on_change=self._bright_changed)
        self.bright_plate.append(self.bright_cell.widget)
        self.bright_unsupported_row = ds.Row("Ez a kijelző nem támogatja a fényerő állítását.")
        self.bright_plate.append(self.bright_unsupported_row.widget)

        plate = page.section("Tisztítás")
        row, _btn = ds.action_row("Képernyő tisztítása", "30 másodpercig az egész képernyőt zárolja",
                                  "Zárolás", self._clean)
        plate.append(row.widget)

        nav = ds.NavStack("root", page.widget)
        nav.add("felbontas", self._build_resolution())
        return nav

    def _build_resolution(self):
        page = ds.Page("Felbontás")
        self.res_page = page
        self.res_plate = page.section("Elérhető módok")
        self.res_radios = {}
        page.note("A kisebb felbontás kevésbé terheli a videokártyát; a felület fizikai mérete "
                  "nem változik. Váltáskor a felület újraindul, és 15 másodperc alatt jóvá kell "
                  "hagynod, különben visszaáll az előző mód.")
        # csak akkor látszik, ha a kijelző megmondja (wlr-randr); különben az egész szakasz rejtve
        self.res_hz_plate = page.section("Most")
        self.res_hz = ds.Row("Frissítési gyakoriság", value="")
        self.res_hz_plate.append(self.res_hz.widget)
        page.set_section_visible(self.res_hz_plate, False)
        return page.widget

    def _show_hz(self, r):
        try:
            hz = float(r or 0)
        except (TypeError, ValueError):
            hz = 0.0
        ok = hz > 1
        if ok:
            self.res_hz.set_value(f"{hz:.0f} Hz" if abs(hz - round(hz)) < 0.05 else f"{hz:.2f} Hz")
        self.res_page.set_section_visible(self.res_hz_plate, ok)

    def _display_refresh(self):
        self._display_paint()
        self._disp_read()

    def _display_paint(self):
        """A Kijelző lapja a már ismert adatokból; a kért, de még nem élő felbontás is a sorban áll."""
        self.size_choice.set_selected(pth_settings.snap_size(self.m.display_state().get("scale_factor")))
        self.sync_brightness_ui()
        mode = self._disp_want[0] if self._disp_want else self._disp_cur
        if mode is not None:
            self.res_row.set_value("{}×{}".format(*mode))

    def sync_brightness_ui(self):
        bctl = getattr(self.app, "brightness_ctl", None)
        if not hasattr(self, "bright_cell"):
            return
        has_bright = bool(bctl is not None and pth_bright is not None and bctl.supports_brightness())
        self.bright_cell.widget.set_visible(has_bright)
        self.bright_unsupported_row.widget.set_visible(not has_bright)
        if has_bright:
            self.bright_cell.slider.set_value(bctl.brightness)
            self.bright_cell.slider.show(sub=pth_bright.method_label(bctl.method))

    def _bright_changed(self, v):
        bctl = getattr(self.app, "brightness_ctl", None)
        if bctl is not None:
            bctl.set_state(brightness=int(v), save=True)
            self.disp_page.set_status(f"Fényerő: {bctl.brightness}%")
        if getattr(self.app, "quick_settings", None) is not None:
            self.app.quick_settings.on_brightness()

    def _anim_on_ui(self):
        self.anim_row.set_active(bool((self.m.SETTINGS.get("display") or {}).get("animations", True)))

    def _disp_read(self):
        def done(_rc, out, _err):
            try:
                self._disp_show(json.loads(out))
            except ValueError:
                self._disp_show(None)
        self.m.run_async(["python3", self.m.DISPLAY_SCRIPT, "modes"], done, 15)

    def _disp_show(self, d):
        cur = d.get("current") if d else None
        if not cur:
            self._disp_cur = None
            self.res_row.set_value("nem állítható")
            self.res_row.set_subtitle("Nincs wlr-randr, vagy nem panel módban fut")
            self._show_hz(None)
            return
        w, h, r = cur
        self._disp_cur = (w, h)
        if self._disp_want and (self._disp_want[0] == (w, h) or time.monotonic() > self._disp_want[1]):
            self._disp_want = None
            self._disp_modes_sig = None      # a sorok újra választhatók
        self._display_paint()
        self._show_hz(r)
        modes = d.get("modes") or []
        sig = ((w, h), tuple((mi["w"], mi["h"]) for mi in modes))
        if sig != self._disp_modes_sig:
            self._disp_modes_sig = sig
            self.m.clear(self.res_plate)
            self.res_radios = {}
            for mi in modes:
                key = (mi["w"], mi["h"])
                sub = "FullHD, a kijelző saját felbontása" if key == (1920, 1080) else (
                    "Alap, kisebb GPU-terhelés" if key == (1280, 720) else None)
                rr = ds.RadioRow(f"{mi['w']}×{mi['h']}", sub, selected=key == (w, h),
                                 on_tap=lambda mm=mi: self._disp_set(mm))
                self.res_radios[key] = rr
                self.res_plate.append(rr.widget)
            if not modes:
                self.res_plate.append(ds.Row("A kijelző csak ezt a módot kínálja",
                                             value=f"{w}×{h}").widget)

    def _disp_set(self, mi):
        key = (mi["w"], mi["h"])
        if key == self._disp_cur:
            return
        for k, rr in self.res_radios.items():
            rr.set_selected(k == key)
            rr.widget.set_sensitive(False)
        self._disp_want = (key, time.monotonic() + MODE_WAIT_S)
        self.res_page.set_status(f"Váltás {mi['w']}×{mi['h']}-ra, a felület újraindul…")
        self.m.spawn(["python3", self.m.DISPLAY_SCRIPT, "set", f"{mi['w']}x{mi['h']}"])

    def _size_set(self, factor):
        self.disp_page.set_status(f"Méret: {pth_settings.size_name(factor)}, a felület újraindul…")
        self.size_choice.widget.set_sensitive(False)
        self.m.spawn(["python3", self.m.DISPLAY_SCRIPT, "scale", f"{factor:.1f}"])

    def _anim_set(self, on):
        self.m.SETTINGS.setdefault("display", {})["animations"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        self.app.apply_animations()
        self.app_page.set_status("Animációk bekapcsolva" if on else "Animációk kikapcsolva")

    # ------------------------------------------------------------------ tisztítás (zárlap)
    def add_pages(self, stack):
        """A képernyőtisztítás zárlapja a launcher stackjében („clean”): teljes képernyő,
        csak a visszaszámláló látszik; a felület 30 mp-ig nem reagál érintésre."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds", "ds-clean"],
                      hexpand=True, vexpand=True)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(14),
                        valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, vexpand=True)
        inner.append(ds.label("Képernyő tisztítása", ("ds-title",), xalign=0.5, ellipsize=False))
        inner.append(ds.label("Az érintés most zárolva van, nyugodtan letörölheted.",
                              ("ds-row-sub",), xalign=0.5, ellipsize=False))
        self.clean_bar = ds.Progress(CLEAN_SECONDS)
        self.clean_bar.widget.set_size_request(ds.dp(560), -1)
        inner.append(self.clean_bar.widget)
        self.clean_count = ds.label(str(CLEAN_SECONDS), ("ds-value-big",), xalign=0.5,
                                    ellipsize=False)
        inner.append(self.clean_count)
        inner.append(ds.label("másodperc múlva magától felold", ("ds-row-sub",), xalign=0.5,
                              ellipsize=False))
        box.append(inner)
        self.clean_page = box
        stack.add_named(box, "clean")

    def _clean(self):
        self.clean_return = "settings"
        self.start_clean_lock()

    def start_clean_lock(self):
        if not os.environ.get("PTH_TEST_CLEAN_PAGE"):
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clean_lock.py")
            if os.path.isfile(script):
                import subprocess
                import sys
                ui_sc = float(getattr(self.m, "UI_SCALE", 2.0 / 3.0))
                cmd = [
                    sys.executable, script,
                    "--seconds", str(CLEAN_SECONDS),
                    "--theme", self.theme or "dark",
                    "--ui-scale", f"{ui_sc:.4f}",
                ]
                try:
                    self._clean_proc_t0 = time.monotonic()
                    proc = subprocess.Popen(cmd, start_new_session=True)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                    self._clean_proc = proc
                    _note_clean_lock(self)

                    def _wait_clean(p=proc):
                        try:
                            rc = p.wait()
                        except OSError:
                            rc = 1
                        GLib.idle_add(self._on_clean_proc_done, p, rc)

                    threading.Thread(target=_wait_clean, daemon=True).start()
                    return
                except OSError:
                    pass
        self._start_clean_page_fallback()

    def clean_lock_on(self):
        proc = getattr(self, "_clean_proc", None)
        return self.app.stack.get_visible_child_name() == "clean" or (proc is not None and proc.poll() is None)

    def _start_clean_page_fallback(self):
        ds.set_theme_class(self.clean_page, self.theme or "light")
        self._clean_left = CLEAN_SECONDS
        self._clean_paint()
        self.app.show("clean")
        _note_clean_lock(self)
        if self._clean_src:
            GLib.source_remove(self._clean_src)
        self._clean_src = GLib.timeout_add_seconds(1, self._clean_tick)

    def _on_clean_proc_done(self, proc, rc):
        if getattr(self, "_clean_proc", None) is proc:
            self._clean_proc = None
            _note_clean_lock(self)
        dt = time.monotonic() - getattr(self, "_clean_proc_t0", 0.0)
        if rc != 0 and dt < 5.0:
            self._start_clean_page_fallback()
            return False
        if self.app.stack.get_visible_child_name() == "settings":
            self.disp_page.set_status("Érintészár feloldva")
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Képernyő feloldva", "qs_clean")
        return False

    def _on_clean_proc_exit(self, _pid, status):
        try:
            rc = os.waitstatus_to_exitcode(status)
        except Exception:
            rc = 1 if status else 0
        return self._on_clean_proc_done(getattr(self, "_clean_proc", None), rc)

    def _clean_paint(self):
        self.clean_count.set_label(str(self._clean_left))
        self.clean_bar.set_steps(self._clean_left, CLEAN_SECONDS)

    def _clean_tick(self):
        if self.app.stack.get_visible_child_name() != "clean":
            self._clean_src = 0
            return False
        self._clean_left -= 1
        if self._clean_left <= 0:
            self._clean_src = 0
            self._clean_finish()
            return False
        self._clean_paint()
        return True

    def stop_clean_lock(self):
        if self._clean_src:
            GLib.source_remove(self._clean_src)
            self._clean_src = 0
        proc = getattr(self, "_clean_proc", None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self._clean_finish()

    def _clean_finish(self):
        target, self.clean_return = self.clean_return, "settings"
        self.app.show(target, push=False)
        _note_clean_lock(self)
        if target == "settings":
            self.open("kijelzo")
            self.disp_page.set_status("Érintészár feloldva")

    # ------------------------------------------------------------------ Megjelenés
    def _build_appearance(self):
        page = ds.Page("Megjelenés")
        self.app_page = page
        plate = page.section("Téma")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        self.appearance = ds.AppearancePicker(self.m.SETTINGS, self._theme_set, self._accent_set)
        self.theme_choice = self.appearance.theme_choice
        cell.append(self.theme_choice.widget)
        self.theme_note = ds.text("", ("ds-row-sub",))
        cell.append(self.theme_note)
        plate.append(cell)

        plate = page.section("Kiemelés")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"], spacing=ds.dp(10))
        self.accents = self.appearance.accents
        cell.append(self.accents.widget)
        cell.append(ds.text("Ezzel a színnel telik meg, ami be van kapcsolva vagy ki van választva.", ("ds-row-sub",)))
        plate.append(cell)

        plate = page.section("Navigációs sáv")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        self.nav_choice = ds.Choice(design.NAV_MODES, "buttons", self._nav_mode_set)
        self.nav_note = ds.text("", ("ds-row-sub",))
        cell.append(self.nav_choice.widget)
        cell.append(self.nav_note)
        plate.append(cell)
        cell = self.bar_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                                       spacing=ds.dp(10))
        side = design.bar_layout_mode(self.m.SETTINGS)
        self.bar_choice = ds.Choice(design.BAR_LAYOUTS, side, self._bar_layout_set)
        self.ha_choice = ds.Choice(design.BAR_HA_PLACES, side, self._bar_layout_set)     # ugyanaz a beállítás, gombok nélkül
        self.bar_note = ds.text("", ("ds-row-sub",))
        for w in (self.bar_choice.widget, self.ha_choice.widget, self.bar_note):
            cell.append(w)
        plate.append(cell)
        self.app.nav_mode.listeners.append(self._nav_refresh)
        self._nav_refresh()
        self.bar_apps_row = ds.SwitchRow(
            "Appok az alsó sávon", "Az appsor a Kezdőlapról az alsó sávra kerül, így app fölött is elérhető.",
            on_toggle=self._bar_apps_set)
        plate.append(self.bar_apps_row.widget)

        plate = page.section("Billentyűzet")
        cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                       spacing=ds.dp(10))
        self.kb_choice = ds.Choice(pth_osk_layout.VARIANT_NAMES, pth_osk_layout.variant(), self._kb_set)
        cell.append(self.kb_choice.widget)
        cell.append(ds.text(
            "Ötsoros magyar kiosztás számokkal, írásjelekkel, Tab, nyilak és beépített "
            "emodzsival. Széles: kitölti a kijelzőt. Középső: laptopnyi gombok középen. "
            "Az alsó sáv billentyűzet-gombjának hosszú nyomása is ezt váltja.", ("ds-row-sub",)))
        plate.append(cell)
        # A sáv gombjával váltva a nyitott oldal is kövesse
        self._kb_monitor = Gio.File.new_for_path(pth_osk_layout.variant_path()).monitor_file(
            Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._kb_monitor.connect("changed", self._kb_file_changed)

        plate = page.section("Animációk")
        self.anim_row = ds.SwitchRow(
            "Animációk",
            "Oldalváltások, panelek, gombnyomás és Android-indítás átmenetei",
            on_toggle=self._anim_set,
        )
        plate.append(self.anim_row.widget)

        self.photo_section = settings_photo.PhotoFrameSection(self, page)

        self._wp_cards = {}
        self._wp_builtin_thumbs = {}
        self._wp_thumbs_loaded = False
        self._wp_user_sig = None

        plate = page.section("Háttérkép")
        wp_cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                          spacing=ds.dp(10))
        wp_grid = Gtk.Grid(column_spacing=ds.dp(10), row_spacing=ds.dp(10),
                           column_homogeneous=True)
        for idx, b in enumerate((pth_wallpaper.SKY, *pth_wallpaper.BUILTINS)):
            card, pic = self._wp_card_widget(b["key"], b["title"])
            self._wp_cards[b["key"]] = card
            self._wp_builtin_thumbs[b["key"]] = pic
            wp_grid.attach(card, idx % 4, idx // 4, 1, 1)
        wp_cell.append(wp_grid)
        plate.append(wp_cell)

        plate = page.section(f"Saját képek ({pth_settings.LIBRARY_NAME}/Képek)")
        self.wp_user_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                                   spacing=ds.dp(8))
        plate.append(self.wp_user_box)
        return ds.NavStack("root", page.widget)

    def _wp_card_widget(self, key, title):
        btn = Gtk.Button(css_classes=["ds-wp-card"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=ds.dp(4))
        w = wp_card_dp(self.m.display_state().get("scale_factor"))
        pic = Gtk.Picture(width_request=ds.dp(w), height_request=ds.dp(w * 88 / 156),
                          content_fit=Gtk.ContentFit.COVER)
        pic.set_overflow(Gtk.Overflow.HIDDEN)
        pic.add_css_class("ds-wp-pic")
        lbl = ds.label(title, ("ds-wp-title",), xalign=0.5)
        box.append(pic)
        box.append(lbl)
        btn.set_child(box)
        btn.connect("clicked", lambda *_, k=key, t=title: self._wp_set(k, t))
        return btn, pic

    def _wp_key(self):
        raw = (self.m.SETTINGS.get("display") or {}).get("wallpaper")
        return pth_wallpaper.resolve_spec(raw)[0]

    def _wp_title(self, key=None):
        k = key or self._wp_key()
        if k in pth_wallpaper.BUILTIN_MAP:
            return pth_wallpaper.BUILTIN_MAP[k]["title"]
        if k.startswith("picture:"):
            base = os.path.basename(k[len("picture:"):])
            return os.path.splitext(base)[0].replace("_", " ").replace("-", " ")[:24] or base
        return pth_wallpaper.SKY["title"]

    def _wp_refresh_thumbs(self):
        tw, th = ds.dp(224), ds.dp(126)
        if not self._wp_thumbs_loaded:
            self._wp_thumbs_loaded = True
            for key, pic in self._wp_builtin_thumbs.items():
                p = pth_wallpaper.thumbnail_path(key, width=tw, height=th)
                pic.set_filename(p)
        pics = pth_wallpaper.list_user_pictures()
        sig = tuple((p["key"], p["title"]) for p in pics)
        if sig != self._wp_user_sig:
            self._wp_user_sig = sig
            # Csak a saját képek kártyáit cseréljük
            for k in [k for k in self._wp_cards if k.startswith("picture:")]:
                self._wp_cards.pop(k, None)
            ds.clear_box(self.wp_user_box)
            if not pics:
                self.wp_user_box.append(
                    ds.text(f"Még nincs saját kép. Másold a fotókat a ~/{pth_settings.LIBRARY_NAME}"
                            "/Képek mappába (pl. fájlmegosztással).", ("ds-row-sub",)))
            else:
                grid = Gtk.Grid(column_spacing=ds.dp(10), row_spacing=ds.dp(10),
                                column_homogeneous=True)
                todo = []
                for idx, item in enumerate(pics):
                    card, pic = self._wp_card_widget(item["key"], item["title"])
                    self._wp_cards[item["key"]] = card
                    todo.append((item["key"], pic))
                    grid.attach(card, idx % 4, idx // 4, 1, 1)
                self.wp_user_box.append(grid)

                def work():                 # sok nagy fotónál a főszálon megakadna a felület
                    for key, pic in todo:
                        if self._wp_user_sig is not sig:
                            return
                        path = pth_wallpaper.thumbnail_path(key, width=tw, height=th)
                        GLib.idle_add(lambda w=pic, p=path: (w.set_filename(p), False)[1])
                threading.Thread(target=work, daemon=True).start()
        cur = self._wp_key()
        for k, card in self._wp_cards.items():
            ds.set_class(card, "is-sel", k == cur)

    def _wp_set(self, key, title):
        self.m.SETTINGS.setdefault("display", {})["wallpaper"] = key
        pth_settings.save(self.m.SETTINGS)
        for k, card in self._wp_cards.items():
            ds.set_class(card, "is-sel", k == key)
        if hasattr(self.app, "apply_wallpaper"):
            self.app.apply_wallpaper()
        self.refresh_rail()
        self.app_page.set_status("Háttérkép: " + title)

    def _appearance_refresh(self):
        mode = design.theme_mode(self.m.SETTINGS)
        self.appearance.refresh(self.m.SETTINGS)
        self._nav_refresh()
        self.bar_apps_row.set_active(bool(self.m.SETTINGS["display"].get("bar_apps")))
        self.kb_choice.set_selected(pth_osk_layout.variant())
        if mode == "auto":
            rise, sset = self.m.sun_events(self.m.now().date())
            if rise and sset:
                txt = (f"Napkeltétől napnyugtáig világos (ma {self.m.hm(rise)}–{self.m.hm(sset)}), "
                       "utána sötét. A háttérkép és az üvegkártyák követik a napszakot.")
            else:
                txt = "A nap állása szerint világos vagy sötét (ma nincs napkelte / napnyugta)."
        elif mode == "light":
            txt = "Mindig világos téma és világos áttetsző kártyák a háttérképen."
        else:
            txt = "Mindig sötét téma és sötét áttetsző kártyák a háttérképen."
        self.theme_note.set_label(txt)
        self._anim_on_ui()
        self.photo_section.refresh()
        self._wp_refresh_thumbs()

    def _theme_set(self, mode):
        self.m.SETTINGS.setdefault("display", {})["theme"] = mode
        pth_settings.save(self.m.SETTINGS)
        self.app._recolor()
        self._appearance_refresh()
        self.refresh_rail()
        self.app_page.set_status("Téma: " + dict(design.THEME_MODES)[mode])

    def _accent_set(self, key):
        self.m.SETTINGS.setdefault("display", {})["accent"] = key
        pth_settings.save(self.m.SETTINGS)
        self.app._recolor()
        self.app_page.set_status("Kiemelés: " + design.accent_name(key))

    def _kb_set(self, name):
        try:
            pth_osk_layout.apply_variant(name)
        except (OSError, ValueError) as e:
            self.kb_choice.set_selected(pth_osk_layout.variant())
            self.app_page.set_status(f"A billentyűzet nem váltott: {e}")
            return
        self.app_page.set_status("Billentyűzet: " + dict(pth_osk_layout.VARIANT_NAMES)[name])

    def _kb_file_changed(self, *_args):
        name = pth_osk_layout.variant()
        if name != self.kb_choice.selected:
            self.kb_choice.set_selected(name)
            self.app_page.set_status("Billentyűzet: " + dict(pth_osk_layout.VARIANT_NAMES)[name])

    def _bar_apps_set(self, on):
        self.m.SETTINGS.setdefault("display", {})["bar_apps"] = bool(on)
        pth_settings.save(self.m.SETTINGS)
        self.app.dock.moved(asked=True)
        self.refresh_rail()
        self.app_page.set_status("Az appok az alsó sávon vannak" if on else "Az appok a Kezdőlapon vannak")

    def _nav_refresh(self):
        """A navigáció választói: Gesztusoknál a második az okosotthon gombjáé, és csak akkor látszik, ha van ilyen gomb."""
        cfg, nav = self.m.SETTINGS, self.app.nav_mode
        side, choices = design.bar_layout_mode(cfg), pth_nav_mode.place_choices(cfg, nav.touch, self.app.home_panel is not None)
        self.nav_choice.set_selected("gestures" if nav.on else "buttons")
        self.nav_choice.opts["gestures"].set_sensitive(nav.touch)
        self.nav_note.set_label(pth_nav_mode.hint(cfg, nav.touch))
        for choice, on in ((self.bar_choice, not nav.on), (self.ha_choice, nav.on)):
            choice.set_selected(side)
            choice.widget.set_visible(on)
        self.bar_note.set_label(
            "Az Összes app mindig középen, az idő és a kapcsolatok a jobb szélen vannak." if not nav.on else
            "Az okosotthon gombjának helye az alsó sávon.")
        self.bar_cell.set_visible(choices is not None)

    def _nav_mode_set(self, key):
        self.app.nav_mode.choose(key)
        self.refresh_rail()
        self.app_page.set_status("Navigáció: " + dict(design.NAV_MODES)[key])

    def _bar_layout_set(self, key):
        disp = self.m.SETTINGS.setdefault("display", {})
        disp["bar_layout"] = key
        if (disp.get("nav_align") == "left") != (key == "left"):       # a tartalék sáv is ezen az oldalon legyen
            disp["nav_align"] = "left" if key == "left" else "center"
        pth_settings.save(self.m.SETTINGS)
        if hasattr(self.app, "apply_nav_align"):
            self.app.apply_nav_align()
        self.app_page.set_status("Navigációs sáv: " + dict(design.BAR_HA_PLACES if self.app.nav_mode.on else design.BAR_LAYOUTS)[key])
