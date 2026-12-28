#!/usr/bin/env python3
"""Pi5 Touch Home – az Összes app panelje: a gyorspanel párja, a sávon a logója fölött, a futó app fölött is.

Itt csak a réteg, a mozgás és a billentyűzethez igazodás van; az appok listája, a szűrés és az indítás az `apps_page.py`-é.
A réteg egyszer épül fel, zárva semmi nem fut benne. Gombra a gyorspanel mozgásával nyílik, felhúzásra az ujjat követi:
mindkettő ugyanaz a három szám (átlátszóság, eltolás, sötétítés), ezért bármikor egymásba fordulhatnak.

GTK nélkül is importálható: `panel_place`.
"""
import bar_layout as pth_bar_layout
import design as pth_design
import event_log as pth_event_log
import osk_proxy as pth_osk

try:
    import cairo
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gsk", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402

    import apps_swipe as pth_swipe  # noqa: E402
    import ds as pth_ds  # noqa: E402
    import net_page as pth_net_page  # noqa: E402
    import tiles as pth_tiles  # noqa: E402
    from fs_transition import ease_out_cubic_bezier  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = GLib = Graphene = Gsk = Gtk = LS = None
    pth_swipe = pth_ds = pth_net_page = pth_tiles = None

EDGE = 16               # dp a képernyő szélétől, tetejétől és a sávtól
PAD = 14                # dp a panel belső margója
COLS = 6
RISE, SINK = 28, 24     # dp: innen úszik fel, és ennyit süllyed, mint a gyorspanel
WARM_MS = 7500          # indulás után, a gyorspanel felkészülése mögött


def panel_place(width, height, k, center):
    """A panel (bal széle, szélessége, magassága, oszlopai) képpontban, `width` × `height` helyen a sáv fölött. `k`: egy dp
    képpontban, `center`: a gomb közepe. Kisebb helyen arányosan kisebb, és annyi oszlopa van, amennyi app kényelmesen elfér."""
    size, edge = pth_design.SIZE, EDGE * k
    s = min(1.0, (width - 2 * edge) / (size["apps_w"] * k), (height - 2 * edge) / (size["apps_h"] * k))
    w, h = int(size["apps_w"] * k * s), int(size["apps_h"] * k * s)
    cols = max(1, min(COLS, int((w - 2 * PAD * k) // (size["apps_tile"] * k))))
    return round(max(edge, min(center - w / 2, width - edge - w))), w, h, cols


def _ease_in(t):
    return ease_out_cubic_bezier(t, 0.4, 0.0, 1.0, 1.0)          # design.EASING["in"]


class Sheet(Gtk.Widget if Gtk is not None else object):
    """A réteg tartalma: a sötétítés, és fölötte a panel, amely elrendezés nélkül csúszik és halványul."""

    def __init__(self, child):
        super().__init__(hexpand=True, vexpand=True)
        self.child, self.color = child, None
        self.alpha, self.dy, self.shade = 0.0, 0.0, 0.0
        self.away = False           # előmelegítés közben a rétegen semmi nem látszik
        child.set_parent(self)

    def put(self, alpha, dy, shade):
        if dy != self.dy:
            self.queue_allocate()
        if (alpha, shade) != (self.alpha, self.shade):
            self.queue_draw()
        self.alpha, self.dy, self.shade = alpha, dy, shade

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, w, h, _baseline):
        self.child.measure(Gtk.Orientation.HORIZONTAL, -1)
        self.child.measure(Gtk.Orientation.VERTICAL, w)
        self.child.allocate(w, h, -1, Gsk.Transform().translate(Graphene.Point().init(0, self.dy)))

    def do_snapshot(self, snap):
        if not self.away:
            self.draw(snap)

    def draw(self, snap):
        if self.shade > 0.0:
            c = Gdk.RGBA()
            c.parse(self.color)
            c.alpha *= self.shade
            snap.append_color(c, pth_ds.rect(0, 0, self.get_width(), self.get_height()))
        if self.alpha > 0.0:
            snap.push_opacity(self.alpha)
            self.snapshot_child(self.child, snap)
            snap.pop()


class AppsPanel:
    """Az Összes app panelje. `page`: az `apps_page.AppsPage`, `px`: a launcher képpont-váltója a menünek."""

    def __init__(self, launcher, page, px):
        self.app, self.page = launcher, page
        self.visible = False            # nyitva van, vagy épp nyílik
        self.raised = False             # a billentyűzet fölött áll
        self._layer_mode = False
        self._place = None
        self._pulling = 0               # 1: felhúzás, -1: lehúzás
        self._anim = True
        page.panel = self
        self._build(px)

    # ------------------------------------------------------------ felépítés
    def _build(self, px):
        dp, theme = pth_ds.dp, self.app.current_ds_theme()
        self.win = Gtk.Window(application=self.app, title="Összes app", decorated=False,
                              css_classes=["ds", f"ds-{theme}", "ds-qs-win"])
        self.win.set_hide_on_close(True)
        self.win.connect("close-request", lambda *_: (self.close(), True)[1])
        if pth_ds.layer_shell_supported(LS):
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_exclusive_zone(self.win, -1)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.ON_DEMAND)
            LS.set_margin(self.win, LS.Edge.BOTTOM, dp(pth_design.SIZE["wb_height"]))
            LS.set_namespace(self.win, "pi5-touch-home-apps")
            self._layer_mode = True
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.win.add_controller(keys)

        self.back_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-apps"])
        beside = Gtk.GestureClick()
        beside.connect("released", self._on_beside)
        self.back_box.add_controller(beside)
        self.panel = Gtk.Overlay(css_classes=["ds-apps-panel"], halign=Gtk.Align.START, valign=Gtk.Align.END, vexpand=True)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-apps-body"])
        body.append(Gtk.Box(css_classes=["ds-qs-handle"], halign=Gtk.Align.CENTER))
        self.area = Gtk.Overlay()
        self.area.set_child(self.page.widget)
        body.append(self.area)
        self.panel.set_child(body)
        self.menu = pth_tiles.TileContextMenu(self.app, px)
        self.panel.add_overlay(self.menu.backdrop)
        # A menü sötétítése a kerekített sarkon belül marad; nélküle a vágás csak a videokártyának lenne plusz munka és memória
        self.menu.backdrop.connect("notify::visible", lambda box, _p: self.panel.set_overflow(
            Gtk.Overflow.HIDDEN if box.get_visible() else Gtk.Overflow.VISIBLE))
        self.back_box.append(self.panel)
        self.sheet = Sheet(self.back_box)
        self.win.set_child(self.sheet)
        self.glide = pth_net_page.Glide(self.sheet)
        self.form = pth_net_page.PanelForm(self.panel, self.area, None, self.animated)
        self._osk_watch = self._on_osk
        pth_ds.watch_osk(self._osk_watch)
        self._pull = pth_swipe.Pull(self.sheet, "down", self._may_pull, self._pull_close, self.pull, self.pull_end)
        self.set_theme(theme)
        self.win.set_visible(False)
        GLib.timeout_add(WARM_MS, self._warm)

    def _fit(self):
        """A panel helye és mérete a mostani képernyőn és méretaránynál."""
        dp, size = pth_ds.dp, pth_design.SIZE
        sw, sh = self.app._current_monitor_size()
        bar, room = self.app.bar, sh - dp(size["wb_height"])
        mid = sw / 2
        if not bar.fallback():
            x, _y, w, _h = pth_bar_layout.logo_box(bar.layout())
            mid = x + w / 2
        place = (sw, room, *panel_place(sw, room, pth_design.dp_factor(pth_ds.current_ui_scale()), mid))
        if place == self._place:
            return
        self._place = place
        _sw, _room, x, w, h, cols = place
        self.panel.set_margin_start(x)
        self.panel.set_size_request(w, -1)
        self.page.set_columns(cols)
        # a fogantyú és a margók a panel magasságából jönnek le
        self.area.set_size_request(-1, 0)
        chrome = self.panel.get_child().measure(Gtk.Orientation.VERTICAL, w)[0] - self.area.measure(Gtk.Orientation.VERTICAL, w)[0]
        self.form.rest = h - chrome
        self._chrome = chrome
        self.form.reset()
        if not self._layer_mode:
            self.win.set_default_size(sw, room)

    def _warm(self):
        """Tétlen időben egyszer kirajzolódik a képernyőn kívül: az első nyitás így nem betűkre és árnyalókra vár."""
        if self.visible or self.win.get_visible() or not self.animated():
            return False
        self._fit()
        self.sheet.away = True
        self.sheet.put(1.0, 0.0, 1.0)
        self.win.set_visible(True)
        self._take_input(False)
        left = [0.5, 1.0]

        def tick(_w, _clock):
            if not self.sheet.away:                         # közben kinyitották
                return False
            if self.sheet.get_width() <= 0:                 # a kompozitor még nem mondta meg a méretet
                return True
            if left:
                self.sheet.alpha = left.pop(0)
                snap = Gtk.Snapshot()
                self.sheet.draw(snap)
                self.win.get_renderer().render_texture(snap.to_node(), pth_ds.rect(0, 0, self.sheet.get_width(), self.sheet.get_height()))
                return True
            self.sheet.away = False
            GLib.idle_add(lambda: (self.visible or self._pulling or self._gone(), False)[1])
            return False
        self.sheet.add_tick_callback(tick)
        return False

    # ------------------------------------------------------------ állapot
    def is_visible(self):
        return self.visible

    def animated(self):
        return self._anim

    def set_animations(self, on):
        self._anim = bool(on)
        self.menu.set_animations(on)
        pth_ds.set_class(self.win, "no-anim", not on)

    def set_theme(self, ds_theme):
        pth_ds.set_theme_class(self.win, ds_theme)
        self.menu.set_theme(ds_theme)
        self.sheet.color = pth_design.palette(ds_theme)["scrim_modal"]
        self.sheet.queue_draw()
        self.page.set_theme(ds_theme)

    # ------------------------------------------------------------ nyitás, zárás
    def _prepare(self):
        """A réteg a helyén, tiszta listával; még semmi nem látszik belőle."""
        self.app.close_for_apps()
        self.sheet.away = False
        self._fit()
        self.form.reset()               # egy félbehagyott zárásból nyitva a billentyűzet fölött állhat
        self.menu.modal.close(immediate=True)
        self.menu.visible = False
        if not self.win.get_visible():
            self.sheet.put(0.0, pth_ds.dp(RISE), 0.0)
        self.page.on_open()

    def _map(self):
        self.win.set_visible(True)
        self._take_input(True)

    def _opened(self):
        self.visible = True
        self.back_box.set_can_target(True)
        self.app.sync_nav_state()
        pth_osk.send_osk_ctl("panel")       # a billentyűzet becsukódik, és nem is jön vissza magától
        pth_event_log.log_event("ui", "apps_panel", "apps_panel", open=True)

    def open(self):
        if self.visible or self._pulling or self.app.panels_blocked():
            return
        self._prepare()
        self._map()
        self._opened()
        self._go(1.0, 0.0, 1.0, pth_design.MOTION["qs"], ease_out_cubic_bezier, self.page.on_settled)

    def close(self, immediate=False):
        if not self.visible:
            if immediate and self.win.get_visible():
                self._go(0.0, 0.0, 0.0, 0, None, self._gone)
            return
        self._closed()
        if immediate:
            self._go(0.0, 0.0, 0.0, 0, None, self._gone)
        else:
            self._go(0.0, self.sheet.dy + pth_ds.dp(SINK), 0.0, pth_design.MOTION["qs_out"], _ease_in, self._gone)

    def _closed(self):
        self.visible = False
        self._pulling = 0
        self.page.on_leave()
        self.raised = False
        self.back_box.set_can_target(False)
        self._take_input(False)             # eltűnés közben az érintés már az appé
        self.app.sync_nav_state()
        pth_event_log.log_event("ui", "apps_panel", "apps_panel", open=False)

    def _gone(self):
        self.glide.stop()
        self.win.set_visible(False)
        self.page.on_gone()
        self.form.reset()
        if self.menu.visible:
            self.menu.visible = False
        self.menu.modal.close(immediate=True)

    def toggle(self):
        if self.visible:
            self.close()
        else:
            self.open()

    def back(self):
        """A Vissza és az Escape: előbb a hosszú nyomás menüje csukódik."""
        if self.menu.visible:
            self.menu.hide()
        else:
            self.close()

    def _go(self, alpha, dy, shade, ms, curve, end=None):
        s = self.sheet
        a, b = (s.alpha, s.dy, s.shade), (alpha, dy, shade)
        self.glide.run(ms if self._anim else 0, lambda t: s.put(*(p + (q - p) * t for p, q in zip(a, b, strict=True))), end, curve)

    def _take_input(self, on):
        surf = self.win.get_surface()
        if surf is not None and self._layer_mode:
            sw, room = self._place[:2]
            surf.set_input_region(cairo.Region(cairo.RectangleInt(0, 0, sw, room)) if on else cairo.Region())
            self.sheet.queue_draw()         # az új terület csak a következő kirajzolással él

    # ------------------------------------------------------------ az ujj viszi
    def _travel(self):
        return self._place[4] + pth_ds.dp(EDGE)

    def pull_open(self):
        """A Kezdőlapon elindult a felhúzás: a panel a sáv mögül jön az ujjal. Hamis, ha most nem nyílhat."""
        if self.visible or self.app.panels_blocked():
            return False
        self._pulling = 1
        if self._anim:
            self._prepare()
            self.glide.stop()
            self.back_box.set_can_target(False)
            self.sheet.put(1.0, self._travel(), 0.0)
            self._map()
        return True

    def _may_pull(self, x, y):
        """Lehúzás: a fejlécről mindig, a rácsról csak akkor, ha a tetején áll. A réteg figyeli, mert a panel az ujjal mozog."""
        if not self.visible or self.menu.visible or not self._inside(self.panel, x, y):
            return False
        return self.page.get_scroll_y() <= pth_swipe.SCROLL_TOP_EPS or not self._inside(self.page.scroll, x, y)

    def _inside(self, widget, x, y):
        ok, r = widget.compute_bounds(self.sheet)
        return ok and r.get_x() <= x <= r.get_x() + r.get_width() and r.get_y() <= y <= r.get_y() + r.get_height()

    def _pull_close(self):
        self._pulling = -1
        self.glide.stop()
        self.app.clear_press_state(self.panel)
        self.page.drop_keyboard()
        return True

    def pull(self, dist):
        if self._pulling and self._anim:
            travel = self._travel()
            far = max(0.0, min(travel, dist if self._pulling > 0 else travel - dist))
            self.sheet.put(1.0, travel - far, far / travel)

    def pull_end(self, turn, _dist):
        up, self._pulling = self._pulling > 0, 0
        if not up and not self.visible:         # a mozdulat közben más bezárta (például a Kezdőlap gomb)
            return
        travel = self._travel() if self._place else 0
        if up == bool(turn):                    # kinyílik, vagy nyitva marad
            if up:
                if not self._anim:
                    self.open()
                    return
                self._opened()
            self._go(1.0, 0.0, 1.0, pth_swipe.settle_ms(self.sheet.dy, travel), None, self.page.on_settled)
            return
        if up and not self._anim:
            return
        if not up:
            self._closed()
        self._go(1.0, travel, 0.0, pth_swipe.settle_ms(travel - self.sheet.dy, travel), None, self._gone)

    # ------------------------------------------------------------ billentyűzet
    def raise_for(self, then):
        """A keresőbe koppintottak: a panel a billentyűzet helye fölé megy, `then()` a végén hozza elő."""
        if self.raised:
            then()
            return
        self._raise(lambda: self.visible and self.raised and then())

    def _raise(self, end=None):
        self.raised = True
        lift = self.form.keyboard_lift()
        room = self._place[1] - lift - 2 * pth_ds.dp(EDGE) - self._chrome
        self.form.go(max(1, min(self.form.rest, room)), lift, end)

    def lower(self):
        if self.raised:
            self.raised = False
            self.form.go(None, 0)

    def _on_osk(self, shown):
        """A billentyűzet a saját gombjával is becsukható: a panel vele megy le."""
        if not self.visible:
            return
        if shown and not self.raised:
            self._raise()
        elif not shown and self.raised:
            self.page.drop_keyboard()

    # ------------------------------------------------------------ érintés
    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.back()
            return True
        return False

    def _on_beside(self, _gesture, _n, x, y):
        if not self._inside(self.panel, x, y + self.sheet.dy):
            self.close()

    def origin(self, widget):
        """Egy ikon és a panel helye a képernyőn, képpontban: a panelről nyitott app innen nőhet ki."""
        out = []
        for w in (widget, self.panel):
            ok, r = w.compute_bounds(self.back_box)
            if not ok or r.get_width() < 8:
                return None
            out.append((r.get_x(), r.get_y() + self.sheet.dy, r.get_width(), r.get_height()))
        return tuple(out)
