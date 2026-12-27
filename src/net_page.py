#!/usr/bin/env python3
"""Pi5 Touch Home – a gyorspanel WiFi, Bluetooth és jelszó lapja.

Az adat és a műveletek a közös modellé (net_model.py); itt csak a sorok vannak. Megnyitáskor a legutóbb ismert lista látszik,
sorba rendezve; frissítéskor minden sor a helyén marad, az új a végére kerül. A sorok nem épülnek újra, csak a tartalmuk
cserélődik, és csúszás közben az sem.
"""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import design as pth_design  # noqa: E402
import ds as pth_ds  # noqa: E402
import net_model as pth_net_model  # noqa: E402
import netops as pth_netops  # noqa: E402
import osk_layout as pth_osk_layout  # noqa: E402

WIFI, BT = pth_net_model.WIFI, pth_net_model.BT
WIFI_ICONS = ("wifi_0", "wifi_1", "wifi_2", "wifi_3", "halozat")
BT_ICONS = {"speaker": "bt_speaker", "headphones": "bt_headphones", "keyboard": "nav_keyboard", "other": "bluetooth"}
AT_ONCE = 2             # ennyi új sor készül egy képkocka alatt, és csak ha a lap már áll
IN_SIGHT = 6            # ennyi sor biztosan kitölti a listát; a becsúszás alatt csak ezek vannak kint
KB_GAP = 12             # dp a panel alja és a billentyűzet között


def ease(t):
    return 1 - (1 - min(1.0, max(0.0, t))) ** 3


LETTERS = "aábcdeéfghiíjklmnoóöőpqrstuúüűvwxyzAÁBCDEÉFGHIJKLMNOÓÖŐPRSTUÚÜŰVWZ0123456789…-.●"


def warm(pages, renderer, pal):
    """A lapok betűi (a saját címkéik betűjével), ikonjai és a videokártya programjai (kerekített vágás, keret) egyszer a
    képernyőn kívül: az első becsúszáskor így nem ezekre várnak a képkockák."""
    dp, w, h, fonts = pth_ds.dp, pth_ds.dp(540), pth_ds.dp(600), {}
    for page in pages:
        page.measure(Gtk.Orientation.VERTICAL, w)           # a még sosem látott címkék itt kapják meg a betűjüket
        todo = [page]
        while todo:
            ch = todo.pop()
            if isinstance(ch, (Gtk.Label, Gtk.Text)):
                fonts.setdefault(ch.get_pango_context().get_font_description().to_string(), ch)
            ch = ch.get_first_child()
            while ch is not None:
                todo.append(ch)
                ch = ch.get_next_sibling()
    snap = Gtk.Snapshot()
    snap.push_clip(pth_ds.rect(0, 0, w, h))
    snap.push_rounded_clip(pth_ds.rounded(0, 0, w, h - 1, dp(16)))
    snap.append_color(pth_ds.rgba(pal["plate"]), pth_ds.rect(0, 0, w, h))
    y = 0
    for ch in fonts.values():
        for part in (LETTERS[:40], LETTERS[40:]):
            pth_ds.Texts.put(snap, ch.create_pango_layout(part), 0, y, pth_ds.rgba(pal["fg"]))
            y += dp(26)
    for i, name in enumerate((*WIFI_ICONS, *BT_ICONS.values())):
        tex = pth_ds.icon_texture(name, pal["fg"], dp(24))
        if tex is not None:
            snap.append_texture(tex, pth_ds.rect(i * dp(30), h - dp(26), dp(24), dp(24)))
    snap.pop()
    snap.append_border(pth_ds.rounded(1, 1, w - 2, dp(48), dp(8)), [2] * 4, [pth_ds.rgba(pal["on"])] * 4)
    snap.pop()
    renderer.render_texture(snap.to_node(), pth_ds.rect(0, 0, w, h))


class Glide:
    """Egy szám a céljáig, képkockánként; magától leáll. `put(érték 0–1)`, a végén `end()`."""

    def __init__(self, widget):
        self.widget, self.tid = widget, 0

    def run(self, ms, put, end=None, curve=None):
        self.stop()
        if ms <= 0 or not self.widget.get_mapped():
            put(1.0)
            if end is not None:
                end()
            return
        start = []

        def tick(_w, clock):
            now = clock.get_frame_time()
            start or start.append(now)
            t = (now - start[0]) / 1000 / ms
            put((curve or ease)(min(1.0, t)))
            if t < 1:
                return True
            self.tid = 0
            if end is not None:
                end()
            return False
        self.tid = self.widget.add_tick_callback(tick)

    def stop(self):
        if self.tid:
            self.widget.remove_tick_callback(self.tid)
            self.tid = 0


class NetRow:
    """Egy hálózat vagy eszköz: ikon, név, állapot, a végén lakat vagy folyamatjelző; alatta kinyíló gombok."""

    def __init__(self, on_tap, on_leave, on_forget, words):
        dp = pth_ds.dp
        self.key, self.words, self.acts = None, words, None
        self.on_leave, self.on_forget = on_leave, on_forget
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-qs-net"])
        self.btn = Gtk.Button(css_classes=["ds-row", "has-sub"])
        self.btn.connect("clicked", lambda *_: on_tap(self.key))
        line = Gtk.Box(spacing=dp(14))
        self.icon = pth_ds.Icon("halozat", size_dp=24)
        line.append(self.icon.widget)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        self.title, self.sub = pth_ds.label("", ("ds-row-title",)), pth_ds.label("", ("ds-row-sub",))
        texts.append(self.title)
        texts.append(self.sub)
        line.append(texts)
        self.lock = pth_ds.Icon("ha_lock", size_dp=18)
        line.append(self.lock.widget)
        self.spin = Gtk.Spinner(css_classes=["ds-spinner"], valign=Gtk.Align.CENTER, visible=False)
        line.append(self.spin)
        self.btn.set_child(line)
        self.widget.append(self.btn)
        self.more = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.widget.append(self.more)

    def show(self, key, icon, title, sub, on, lock, busy):
        self.key = key
        self.icon.set_name(icon)
        self.title.set_label(title)
        self.sub.set_label(sub)
        pth_ds.set_class(self.title, "ds-strong", on)
        self.lock.widget.set_visible(lock and not busy)
        if busy != self.spin.get_visible():
            self.spin.set_visible(busy)
            (self.spin.start if busy else self.spin.stop)()

    def unfold(self, on, ms):
        if on and self.acts is None:
            dp = pth_ds.dp
            self.acts = Gtk.Box(spacing=dp(8), homogeneous=True, css_classes=["ds-qs-net-acts"])
            self.acts.append(pth_ds.button(self.words[0], lambda: self.on_leave(self.key)))
            self.forget = pth_ds.ConfirmButton(self.words[1], lambda: self.on_forget(self.key), confirm_text="Biztosan?")
            self.acts.append(self.forget.widget)
            self.more.set_child(self.acts)
        if self.more.get_reveal_child() == on:
            return
        self.more.set_transition_duration(ms)
        self.more.set_reveal_child(on)
        if not on:
            self.forget.reset()

    def paint(self, pal):
        self.icon.set_color(pal["fg"])
        self.lock.set_color(pal["dim"])


class RowList:
    """Egy sorlemez: a megadott kulcsok sorai, mindig ugyanazokból a sorokból."""

    def __init__(self, make):
        self.make, self.rows, self.pal = make, [], None
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=pth_ds.dp(pth_design.SIZE["plate_gap"]),
                              css_classes=["ds-plate"])
        self.widget.set_overflow(Gtk.Overflow.HIDDEN)

    def fill(self, n, limit):
        """Legalább `n` sor; hamis, ha még nincs meg mind."""
        for _ in range(min(limit, n - len(self.rows))):
            row = self.make()
            if self.pal:
                row.paint(self.pal)
            row.widget.set_visible(False)
            self.rows.append(row)
            self.widget.append(row.widget)
        return len(self.rows) >= n

    def paint(self, pal):
        self.pal = pal
        for row in self.rows:
            row.paint(pal)


class RadioPage:
    """A két lap közös része: fejléc kapcsolóval, görgethető lista, alul a Beállítások sora."""

    def __init__(self, panel, net):
        dp = pth_ds.dp
        self.panel, self.net, self.shown, self.arriving = panel, net, False, False
        self.radio = net.radio(self.KIND)
        self.lists, self.orders = [], []
        self.open_key, self._later = None, 0
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(10), css_classes=["ds-qs-subpage"])
        head, self.back_icon, self.spin = panel._build_subpage_header(self.TITLE)
        title = self.spin.get_prev_sibling()
        head.remove(title)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        texts.append(title)
        self.trouble = pth_ds.label("", ("ds-qs-sub",), visible=False)
        texts.append(self.trouble)
        head.insert_child_after(texts, head.get_first_child())
        self.switch = pth_ds.SwitchButton(self.TITLE, self._on_switch)
        head.append(self.switch.widget)
        self.widget.append(head)

        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, propagate_natural_height=False,
                                         propagate_natural_width=False)
        self.scroll.set_child(self.body)
        self.widget.append(self.scroll)
        self.off = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(6), vexpand=True, visible=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(6), vexpand=True, valign=Gtk.Align.CENTER)
        box.append(pth_ds.label(f"A {self.TITLE} ki van kapcsolva", ("ds-row-title",), xalign=0.5))
        self.off_note = pth_ds.label("", ("ds-row-sub",), xalign=0.5, visible=False)
        box.append(self.off_note)
        self.off.append(box)
        self.widget.append(self.off)
        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-plate"])
        foot.append(pth_ds.nav_row(f"{self.TITLE}-beállítások", None, on_tap=lambda: panel._open_settings_cat(self.PATH)).widget)
        self.widget.append(foot)
        self.glide = Glide(self.scroll)
        net.viewers.append(lambda kind: kind == self.KIND and self.shown)
        net.listeners.append(self._on_net)

    # ---- a gazdától (quick_settings.py)
    def on_show(self):
        self.shown = self.arriving = True
        self.open_key = None
        self.net.forget_notes(self.KIND)
        self.orders = [[] for _ in self.lists]
        self.render()
        self.arriving = False
        self.scroll.get_vadjustment().set_value(0)
        self.net.refresh_radios(then=self._seek)

    def on_hide(self):
        if self.shown:
            self.shown = False
            self.net.left(self.KIND)

    def prepare(self, rows):
        """Indulás után, tétlen időben: az első megnyitáskor ne a sorok készítése teljen."""
        for lst, n in zip(self.lists, rows, strict=True):
            lst.fill(n, n)
        for row in self.lists[0].rows:                  # látható sorok, hogy a betűik már most betöltődjenek (lásd warm)
            row.show("", "halozat", " ", " ", row is self.lists[0].rows[0], True, False)
            row.widget.set_visible(True)

    def paint(self, pal):
        self.back_icon.set_color(pal["fg"])
        for lst in self.lists:
            lst.paint(pal)

    # ---- állapot
    def _on_net(self, kind):
        if kind == self.KIND and self.shown:
            self._render_soon()

    def _render_soon(self, wait=40):
        if self._later:
            return
        if not self.panel.sliding():
            self.render()
            return

        def again():
            self._later = 0
            if self.shown:
                self._render_soon()
            return False
        self._later = GLib.timeout_add(wait, again)

    def render(self):
        r = self.radio
        off = r.on is False
        self.switch.set_active(not off)
        work = r.scanning or r.turning or self.net.busy is not None and self.net.busy.kind == self.KIND
        if work != self.spin.get_visible():
            self.spin.set_visible(work)
            (self.spin.start if work else self.spin.stop)()
        self.trouble.set_label(r.fail)
        self.trouble.set_visible(bool(r.fail))
        self.scroll.set_visible(not off)
        self.off.set_visible(off)
        if off:
            self.open_key = None
        ready = True
        for i, (lst, keys) in enumerate(zip(self.lists, self.keys(), strict=True)):
            order = self.orders[i] = pth_netops.keep_order(self.orders[i], keys)
            ready &= lst.fill(len(order), 0 if self.arriving else AT_ONCE)
            shown = order[:IN_SIGHT] if self.arriving else order
            ready &= len(shown) == len(order)
            for row, key in zip(lst.rows, shown, strict=False):
                self.show_row(row, key)
                row.unfold(key == self.open_key, self._ms(160))
                row.btn.set_can_target(self.net.busy is None)
                row.widget.set_visible(True)
            for row in lst.rows[len(shown):]:
                row.widget.set_visible(False)
            lst.widget.set_visible(bool(order))
        if not ready:
            GLib.timeout_add(20, lambda: (self.shown and self._render_soon(), False)[1])

    def _ms(self, ms):
        return ms if self.panel.animated() else 0

    def _on_switch(self, on):
        self.net.power(self.KIND, on)

    def toggle_acts(self, key):
        """A mostani hálózat vagy eszköz gombjai; ha a lista alja alá nyílnának, a lista velük gördül."""
        self.open_key = None if self.open_key == key else key
        self.render()
        if self.open_key is None:
            return
        row = next(row for lst in self.lists for row in lst.rows if row.key == key and row.widget.get_visible())
        adj = self.scroll.get_vadjustment()
        ok, rect = row.widget.compute_bounds(self.body)
        need = rect.get_y() + row.btn.get_height() + row.acts.measure(Gtk.Orientation.VERTICAL, -1)[1] if ok else 0
        start, goal = adj.get_value(), need - adj.get_page_size()
        if goal > start:
            self.glide.run(self._ms(200), lambda t: adj.set_value(start + (goal - start) * t))


class WifiPage(RadioPage):
    KIND, TITLE, PATH = WIFI, "WiFi", "halozat/wifi"

    def __init__(self, panel, net):
        super().__init__(panel, net)
        self.lists = [RowList(lambda: NetRow(self._tap, lambda k: net.wifi_op("down", k), lambda k: net.wifi_op("forget", k),
                                             ("Leválasztás", "Elfelejtés")))]
        self.body.append(self.lists[0].widget)
        self.empty = pth_ds.label("", ("ds-row-sub",), xalign=0.5, vexpand=True, valign=Gtk.Align.CENTER)
        self.body.append(self.empty)

    def _seek(self):
        if self.shown:
            self.net.wifi_scan()

    def keys(self):
        return [[ssid for ssid, _n in pth_netops.sorted_networks(self.net.nets, self.net.saved)]]

    def render(self):
        n = self.net.nets.get(self.open_key)
        if self.open_key is not None and not (n and n["active"]):       # leválasztottuk: a gombjai is eltűnnek
            self.open_key = None
        super().render()
        self.off_note.set_visible(not self.net.wired)
        self.off_note.set_label("Internet és bemondás addig nem lesz.")
        self.empty.set_visible(not self.orders[0])
        self.empty.set_label("Hálózatok keresése…" if self.radio.scanning or self.radio.turning else "Nincs látható hálózat")

    def show_row(self, row, ssid):
        n = self.net.nets.get(ssid) or {"signal": 0, "secured": False, "active": False}
        busy = self.net.busy_word(WIFI, ssid)
        if ssid not in self.net.nets:
            state = "Most nem látszik"
        elif n["active"]:
            state = "Csatlakozva"
        else:
            state = "Mentett" if ssid in self.net.saved else "Jelszó kell" if n["secured"] else "Nyílt"
        row.show(ssid, WIFI_ICONS[pth_netops.signal_bars(n["signal"])], ssid, busy or self.radio.trouble.get(ssid) or state,
                 n["active"], n["secured"], bool(busy))

    def _tap(self, ssid):
        n = self.net.nets.get(ssid)
        if self.net.busy or n is None:
            return
        if n["active"]:
            self.toggle_acts(ssid)
        elif ssid in self.net.saved or not n["secured"]:
            self.net.wifi_op("up", ssid, done=lambda _ok, ask: ask and self._ask(ssid))
        else:
            self.panel.ask_password(ssid)

    def _ask(self, ssid):
        """A mentett jelszó már nem jó. Csak akkor kérdez, ha a lap még kint van."""
        if self.shown and self.panel.nav.current() == "wifi":
            self.panel.ask_password(ssid, "A mentett jelszó nem jó")


class BtPage(RadioPage):
    KIND, TITLE, PATH = BT, "Bluetooth", "halozat/bluetooth"
    STATES = {"connected": "Csatlakozva", "paired": "Párosítva", "new": "Új eszköz"}

    def __init__(self, panel, net):
        super().__init__(panel, net)
        dp = pth_ds.dp

        def make():
            return NetRow(self._tap, lambda k: net.bt_op("disconnect", k), self._remove, ("Leválasztás", "Eltávolítás"))
        self.lists = [RowList(make), RowList(make)]
        self.body.append(self.lists[0].widget)
        line = Gtk.Box(spacing=dp(8), css_classes=["ds-qs-net-new"])
        line.append(pth_ds.label("Új eszközök", ("ds-section", "is-first"), hexpand=True, valign=Gtk.Align.CENTER))
        self.find = pth_ds.button("Keresés", lambda: net.bt_refresh("scan"), valign=Gtk.Align.CENTER)
        line.append(self.find)
        self.body.append(line)
        self.body.append(self.lists[1].widget)
        self.empty = pth_ds.label("", ("ds-row-sub",))
        self.empty.add_css_class("ds-qs-net-empty")
        self.body.append(self.empty)

    def _seek(self):
        if self.shown:
            self.net.bt_refresh("auto")

    def keys(self):
        """Ami már látszik, abban a csoportban marad, ahol volt; az eltávolított eszköz sora eltűnik."""
        known, new = self.orders
        have = {m: st for m, _n, st in self.net.bt_items}
        gone = getattr(self, "_removed", None)
        if gone:
            self._removed = None
            known = self.orders[0] = [m for m in known if m != gone]
            new = self.orders[1] = [m for m in new if m != gone]
        return ([m for m, st in have.items() if st != "new" and m not in new],
                [m for m, st in have.items() if st == "new" and m not in known])

    def render(self):
        if self.open_key is not None and (self.net.bt_item(self.open_key) or ("", "", ""))[2] != "connected":
            self.open_key = None
        super().render()
        scan = self.radio.scanning
        self.find.set_sensitive(not scan and self.net.busy is None)
        pth_ds.set_button_text(self.find, "Keresés…" if scan else "Keresés")
        self.empty.set_visible(not self.orders[1])
        self.empty.set_label("Az új eszköz legyen párosító módban")

    def show_row(self, row, mac):
        it = self.net.bt_item(mac)
        if it is None:                      # közben eltűnt a közelből: a sora a helyén marad
            row.show(mac, "bluetooth" if row.key != mac else row.icon.name, row.title.get_label() if row.key == mac else "Eszköz",
                     "Most nem látszik", False, False, False)
            return
        busy = self.net.busy_word(BT, mac)
        row.show(mac, BT_ICONS[self.net.kinds.get(mac, "other")], it[1], busy or self.radio.trouble.get(mac) or self.STATES[it[2]],
                 it[2] == "connected", False, bool(busy))

    def _tap(self, mac):
        it = self.net.bt_item(mac)
        if self.net.busy or it is None:
            return
        if it[2] == "connected":
            self.toggle_acts(mac)
        else:
            self.net.bt_op("connect", mac)

    def _remove(self, mac):
        def done(ok):
            if ok:
                self._removed = mac
                self._on_net(BT)
        self.net.bt_op("remove", mac, done)


class PasswordPage:
    """Egy új hálózat jelszava. A mező tartalma csak itt él: a lap elhagyásakor kiürül."""

    def __init__(self, panel, net):
        dp = pth_ds.dp
        self.panel, self.net, self.ssid, self.shown = panel, net, "", False
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(10), css_classes=["ds-qs-subpage"])
        head, self.back_icon, self.spin = panel._build_subpage_header("")
        self.title = self.spin.get_prev_sibling()
        self.widget.append(head)
        self.entry = pth_ds.tap_only_entry(pth_ds.entry("A hálózat jelszava", password=True), on_tap_osk=self._osk)
        self.entry.set_property("show-peek-icon", False)
        self.entry.connect("activate", lambda *_: self._submit())
        self.widget.append(self.entry)
        self.msg = pth_ds.label("", ("ds-row-sub",))
        self.widget.append(self.msg)
        line = Gtk.Box(spacing=dp(8))
        self.peek = pth_ds.SwitchButton("Mutasd", self._peek, label_too=True)
        line.append(self.peek.widget)
        line.append(Gtk.Box(hexpand=True))
        line.append(pth_ds.button("Mégse", panel.go_back))
        self.go = pth_ds.button("Csatlakozás", self._submit, kind="primary")
        line.append(self.go)
        self.widget.append(line)

    def _osk(self, on):
        self.panel.app._set_osk_visible_helper(on, panel=True)

    def _peek(self, on):
        ch = self.entry.get_first_child()
        while ch is not None and not isinstance(ch, Gtk.Text):
            ch = ch.get_next_sibling()
        if ch is not None:
            ch.set_visibility(bool(on))

    def _clear(self):
        self.entry.set_text("")
        self.peek.set_active(False)
        self._peek(False)

    def on_show(self, ssid, msg=""):
        self.ssid, self.shown = ssid, True
        self._clear()
        self.title.set_label(ssid)
        self.msg.set_label(msg or "Add meg a hálózat jelszavát")
        self._busy(False)

    def arm(self):
        """A lap a helyén van: a mező aktív, a billentyűzet jön. A csúszás közben induló billentyűzet megakasztaná a mozgást."""
        if not self.shown:
            return
        pth_ds.arm_entry(self.entry, self._osk)

    def on_hide(self):
        if not self.shown:
            return
        self.shown = False
        self._clear()
        self._busy(False)
        pth_ds.disarm_entry(self.entry)
        self._osk(False)

    def _busy(self, on):
        self.spin.set_visible(on)
        (self.spin.start if on else self.spin.stop)()
        self.go.set_sensitive(not on)

    def _submit(self):
        pw = self.entry.get_text()
        if self.net.busy:
            return
        if not pw:
            self.msg.set_label("Írd be a jelszót")
            return
        ssid = self.ssid

        def done(ok, _ask):
            if not self.shown or self.ssid != ssid:
                return
            self._busy(False)
            if ok:
                self.panel.go_back()
            else:
                self.msg.set_label(self.net.wifi.trouble.get(ssid) or "Nem sikerült")
        if self.net.wifi_op("up", ssid, pw, done):
            self._busy(True)
            self.msg.set_label("Csatlakozás…")
        else:
            self.msg.set_label("A WiFi ki van kapcsolva")

    def paint(self, pal):
        self.back_icon.set_color(pal["fg"])


class PanelForm:
    """Egy panel alakja: gépeléskor összemegy, és a billentyűzet fölé csúszik, utána vissza. Rendes mérete a legnagyobb lapé,
    vagy ha lapok nélküli (`stack`: None), a `rest` magasság."""

    def __init__(self, panel, area, stack, animated):
        self.panel, self.area, self.stack, self.animated = panel, area, stack, animated
        self.glide = Glide(panel)
        self.child, self.lift = None, 0
        self.height = 0             # a most kért magasság; 0: a rendes
        self.rest = 0               # lapok nélkül a rendes magasság

    def keyboard_lift(self):
        """Ennyivel kell feljebb állnia, hogy a billentyűzet ne takarja; a panel alatti margó ebből már megvan."""
        kb = pth_osk_layout.current_height(self.panel.get_root().get_height())
        return max(0, kb + pth_ds.dp(KB_GAP) - pth_ds.dp(16))

    def go(self, child, lift, end=None):
        """`child`: a lap, amelynek a magasságát felveszi, vagy maga a magasság; None: a rendes méret. `end()`: a mozgás végén."""
        if (child, lift) == (self.child, self.lift):
            return
        width = self.area.get_width()
        if self.height == 0:
            self.height = self.area.get_height()
        self.child, self.lift = child, lift
        pages, ch = [], self.stack.get_first_child() if self.stack else None
        while ch is not None:
            pages.append(ch)
            ch = ch.get_next_sibling()
        h0, l0 = self.height, self.panel.get_margin_bottom()
        h1 = child if isinstance(child, int) else child.measure(Gtk.Orientation.VERTICAL, width)[1] if child else max(
            (p.measure(Gtk.Orientation.VERTICAL, width)[1] for p in pages), default=self.rest)
        if self.stack:
            self.stack.set_vhomogeneous(False)

        def put(t):
            self.height = round(h0 + (h1 - h0) * t)
            self.area.set_size_request(-1, self.height)
            self.panel.set_margin_bottom(round(l0 + (lift - l0) * t))
        self.glide.run(pth_design.MOTION["subpage"] if self.animated() else 0, put, end if child else self.reset)

    def reset(self):
        """A rendes alak, azonnal."""
        self.glide.stop()
        self.child, self.lift, self.height = None, 0, 0
        self.area.set_size_request(-1, self.rest or -1)
        self.panel.set_margin_bottom(0)
        if self.stack:
            self.stack.set_vhomogeneous(True)
