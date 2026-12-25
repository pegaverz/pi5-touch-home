#!/usr/bin/env python3
"""Pi5 Touch Home – dizájnrendszer GTK-elemei (v0.3). Tokenek és színek: design.py,
leírás: docs/DESIGN.md.

Egységes elemek: Page (oldalváz fejléccel, állapotsorral, görgethető tartalommal),
section + plate (szakaszcím + sorlemez), Row / nav_row / switch_row / action_row,
Level (főzőlap-csúszka), Choice (választó), RadioRow, button, NavStack (aloldalak),
Icon (saját vonalas ikonkészlet: src/icons, színezve, pontos képpontméretben).
Használat előtt: ds.init(ui_scale) – a launcher UI_SCALE-jével.
"""
import math
import os
import time
import weakref

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk, Pango  # noqa: E402

import design  # noqa: E402
import edge_glow as pth_edge_glow  # noqa: E402
import osk_layout as pth_osk_layout  # noqa: E402

ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")

_SCALE = {"ui": 2 / 3}


def init(ui_scale):
    _SCALE["ui"] = float(ui_scale)


def current_ui_scale():
    """Aktuális felületméret (UI_SCALE) egyetlen közös forrásból."""
    return float(_SCALE["ui"])


def layer_shell_supported(ls_mod):
    """Igaz, ha a Gtk4LayerShell typelib és a natív megosztott könyvtár is elérhető."""
    if ls_mod is None:
        return False
    try:
        return bool(ls_mod.is_supported())
    except Exception:
        return False


def dp(v):
    return design.dp(v, _SCALE["ui"])


def label(text="", css=(), xalign=0.0, wrap=False, ellipsize=True, **kw):
    lb = Gtk.Label(label=text, css_classes=list(css), xalign=xalign, **kw)
    if wrap:
        lb.set_wrap(True)
        lb.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lb.set_width_chars(1)
        lb.set_max_width_chars(1)

    elif ellipsize:
        lb.set_ellipsize(Pango.EllipsizeMode.END)
        lb.set_width_chars(1)
        lb.set_max_width_chars(1)
    return lb


def text(txt="", css=("ds-note",), **kw):
    """Hosszú magyarázó szöveg: tördelve, balra igazítva, legfeljebb SIZE["text_chars"]
    karakter széles soron (a sorok és lemezek kitöltik a panelt, csak az olvasandó
    szöveg sorhossza korlátos)."""
    lb = Gtk.Label(label=txt, css_classes=list(css), xalign=0.0, halign=Gtk.Align.START,
                   hexpand=False, **kw)
    lb.set_wrap(True)
    lb.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    lb.set_width_chars(1)
    lb.set_max_width_chars(design.SIZE["text_chars"])
    return lb


def set_class(w, cls, on):
    if on:
        w.add_css_class(cls)
    else:
        w.remove_css_class(cls)


# ------------------------------------------------------------------ ikonok
_ICON_SRC = {}
_ICON_TEX = {}


def icon_texture(name, color, size):
    """Színezett, pontosan size×size képpontos textúra (gyorsítótárazva). A GTK saját
    symbolic újraszínezése csak a kitöltést cseréli, a vonalat nem – ezért a színt az
    SVG szövegébe írjuk, és a librsvg pontosan a kért méretben rajzolja meg."""
    key = (name, color, size)
    if key in _ICON_TEX:
        return _ICON_TEX[key]
    src = _ICON_SRC.get(name)
    if src is None:
        try:
            with open(os.path.join(ICON_DIR, name + ".svg"), encoding="utf-8") as f:
                src = f.read()
        except OSError:
            src = ""
        _ICON_SRC[name] = src
    tex = None
    if src:
        try:
            data = design.icon_svg(src, color, size).encode()
            tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
        except (GLib.Error, ValueError):
            tex = None
    _ICON_TEX[key] = tex
    return tex


class Icon:
    """Egy ikon a saját készletből; a színe téma / kiemelőszín / kiválasztás szerint
    cserélhető (set_color). Hiányzó fájlnál üres marad, a felület nem törik el."""

    def __init__(self, name, size_dp=None):
        self.name = name
        self.px = dp(size_dp or design.SIZE["icon"])
        self.color = None
        self.widget = Gtk.Image(pixel_size=self.px, css_classes=["ds-icon"], can_target=False,
                                valign=Gtk.Align.CENTER)
        self.widget.set_size_request(self.px, self.px)

    def set_name(self, name):
        if name == self.name:
            return
        self.name = name
        if self.color is not None:
            tex = icon_texture(self.name, self.color, self.px)
            if tex is not None:
                self.widget.set_from_paintable(tex)
            else:
                self.widget.clear()

    def set_color(self, color):
        if color == self.color:
            return
        self.color = color
        tex = icon_texture(self.name, color, self.px)
        if tex is not None:
            self.widget.set_from_paintable(tex)
        else:
            self.widget.clear()


# ------------------------------------------------------------------ oldalváz
class Page:
    """Egy jobb oldali lap: fejléc (cím, jobbra az állapotsor, opcionálisan
    folyamatjelző és műveletgomb) és görgethető tartalom, amely kitölti a panelt
    (csak a hosszú szöveg sorhossza korlátos, lásd text())."""

    def __init__(self, title):
        S = design.SIZE
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-page"],
                              hexpand=True, vexpand=True)
        head = Gtk.Box(spacing=dp(12), margin_start=dp(S["sheet_pad_x"]),
                       margin_end=dp(S["sheet_pad_x"]), margin_top=dp(S["sheet_pad_top"]),
                       margin_bottom=dp(10), valign=Gtk.Align.CENTER)
        self.title = label(title, ("ds-title",), hexpand=False, ellipsize=False)
        head.append(self.title)
        self.status = label("", ("ds-status",), xalign=1.0, hexpand=True,
                            valign=Gtk.Align.CENTER)
        head.append(self.status)
        # folyamatjelző: csak amíg egy háttérművelet (keresés, csatlakozás) fut
        self.spinner = Gtk.Spinner(css_classes=["ds-spinner"], valign=Gtk.Align.CENTER,
                                   width_request=dp(22), height_request=dp(22))
        self.spinner.set_visible(False)
        head.append(self.spinner)
        self.head = head
        self.widget.append(head)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                               margin_start=dp(S["sheet_pad_x"]),
                               margin_end=dp(S["sheet_pad_x"]), margin_bottom=dp(28))
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         propagate_natural_width=False)
        self.scroll.set_kinetic_scrolling(True)
        self.scroll.set_overlay_scrolling(True)
        self.scroll.set_child(self.content)
        self.widget.append(self.scroll)
        self._sections = 0
        self._titles = {}

    def section(self, title=None):
        """Szakasz: (cím) + sorlemez; a lemezbe kerülnek a sorok, köztük 1 dp rés.
        A lemez külső sarkai kerekek (a CSS :first-child / :last-child szabálya)."""
        head = None
        if title:
            # „is-first” (kisebb felső rés) csak a lap legtetején: egy bevezető megjegyzés
            # után a cím rendes szakaszközt kap
            top = self._sections == 0 and self.content.get_first_child() is None
            css = ["ds-section"] + (["is-first"] if top else [])
            head = label(title, css)
        elif self._sections:
            head = Gtk.Box(height_request=dp(design.SIZE["section_gap"] - 8))
        if head is not None:
            self.content.append(head)
        self._sections += 1
        plate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                        spacing=dp(design.SIZE["plate_gap"]), css_classes=["ds-plate"])
        self.content.append(plate)
        self._titles[plate] = head
        return plate

    def set_section_visible(self, plate, on):
        """Egy egész szakasz (cím + lemez) elrejtése, pl. ha nincs mit mutatni."""
        plate.set_visible(bool(on))
        head = self._titles.get(plate)
        if head is not None:
            head.set_visible(bool(on))

    def note(self, txt):
        lb = text(txt, ("ds-note",), margin_top=dp(10))
        self.content.append(lb)
        return lb

    def set_status(self, text):
        self.status.set_label(text or "")

    def set_busy(self, on, text=None):
        """Folyamatjelző a fejlécben (és opcionálisan állapotszöveg)."""
        self.spinner.set_visible(bool(on))
        if on:
            self.spinner.start()
        else:
            self.spinner.stop()
        if text is not None:
            self.set_status(text)

    def add_action(self, w):
        """Fejléc-művelet a jobb szélen (pl. „Keresés”, „Mentés”)."""
        w.set_valign(Gtk.Align.CENTER)
        self.head.append(w)
        return w

    def set_title(self, text):
        self.title.set_label(text or "")

    def scroll_top(self):
        adj = self.scroll.get_vadjustment()
        adj.set_value(adj.get_lower())

    def watch_entry(self, ent):
        """A képernyő-billentyűzet ne takarja a mezőt: fókuszkor a tartalom alja
        billentyűzetnyi kitöltést kap, és a mező a látható rész felső harmadába gördül.
        A kitöltés a fókusz elvesztése után (ha másik figyelt mező sem kapta meg) eltűnik."""
        keep_above_keyboard(self.scroll, self.content, ent)

    def clear(self):
        """Az összes szakasz törlése (dinamikusan felépülő aloldalakhoz)."""
        c = self.content.get_first_child()
        while c is not None:
            n = c.get_next_sibling()
            self.content.remove(c)
            c = n
        self._sections = 0
        self._titles = {}
        self.content._osk_spacer = None
        self.content._osk_entries = []
        self.content._osk_cbs = []


# ------------------------------------------------------------------ billentyűzet
OSK_GAP = 12         # dp: ennyi hely marad a mező és a billentyűzet teteje között
_OSK_LISTENERS = weakref.WeakSet()


def notify_osk_visible(visible):
    """Értesíti a figyelt szövegmezőket, ha a billentyűzet D-Bus láthatósága változik."""
    for cb in list(_OSK_LISTENERS):
        try:
            cb(bool(visible))
        except Exception:
            pass


def keep_above_keyboard(scroll, content, ent):
    """Lásd Page.watch_entry – bármely ScrolledWindow + tartalom párra (pl. varázsló)."""
    spacer = getattr(content, "_osk_spacer", None)
    if spacer is None:
        spacer = Gtk.Box(can_target=False)
        content.append(spacer)
        content._osk_spacer = spacer
        content._osk_entries = []
        content._osk_cbs = []
    content._osk_entries.append(ent)

    def scroll_now():
        if not ent.get_mapped() or not (ent.has_focus() or ent.get_focus_child() is not None):
            return False
        root = ent.get_root()
        if root is None:
            return False
        kb = pth_osk_layout.current_height(root.get_height()) + dp(OSK_GAP)
        ok, r = ent.compute_bounds(content)
        if ok:
            adj = scroll.get_vadjustment()
            visible = max(dp(80), adj.get_page_size() - kb)  # a billentyűzet fölötti rész
            y = r.get_y()
            if y < adj.get_value() or y + r.get_height() > adj.get_value() + visible:
                adj.set_value(max(adj.get_lower(), y - max(dp(24), visible / 3)))
        return False

    def place():
        root = ent.get_root()
        if root is None or not ent.get_mapped():
            return False
        kb = pth_osk_layout.current_height(root.get_height()) + dp(OSK_GAP)
        if content.get_last_child() is not spacer:
            content.reorder_child_after(spacer, content.get_last_child())
        spacer.set_size_request(-1, kb)
        scroll_now()
        # Második kör a GTK4 elrendezés után, amikor az adj.upper már megnőtt a spacerrel
        GLib.timeout_add(35, scroll_now)
        return False

    def enter(*_):
        GLib.idle_add(place)

    def leave(*_):
        def later():
            if not any(e.has_focus() or (e.get_focus_child() is not None)
                       for e in content._osk_entries):
                spacer.set_size_request(-1, 0)
            return False
        GLib.timeout_add(180, later)

    def on_osk_changed(vis):
        if vis:
            if ent.has_focus() or ent.get_focus_child() is not None:
                GLib.idle_add(place)
        else:
            spacer.set_size_request(-1, 0)

    cbs = getattr(content, "_osk_cbs", None)
    if cbs is None:
        cbs = []
        content._osk_cbs = cbs
    cbs.append(on_osk_changed)
    _OSK_LISTENERS.add(on_osk_changed)

    fc = Gtk.EventControllerFocus()
    fc.connect("enter", enter)
    fc.connect("leave", leave)
    ent.add_controller(fc)


# ------------------------------------------------------------------ sorok
def _row_texts(title, subtitle):
    vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(1), hexpand=True,
                 valign=Gtk.Align.CENTER)
    t = label(title, ("ds-row-title",))
    vb.append(t)
    s = label(subtitle or "", ("ds-row-sub",), wrap=True)
    s.set_visible(bool(subtitle))
    vb.append(s)
    return vb, t, s


class Row:
    """Listasor: cím (+ alcím) balra, a jobb oldalon érték / kapcsoló / nyíl / gomb.
    on_tap esetén az egész sor egy gomb (≥ 52 dp magas érintési cél)."""

    def __init__(self, title, subtitle=None, on_tap=None, value=None, chevron=False,
                 trailing=None, leading=None):
        if on_tap is not None:
            self.widget = Gtk.Button(css_classes=["ds-row"])
            self.widget.connect("clicked", lambda *_: on_tap())
        else:
            self.widget = Gtk.Box(css_classes=["ds-row"])
        if subtitle:
            self.widget.add_css_class("has-sub")
        hb = Gtk.Box(spacing=dp(12))
        if leading is not None:
            leading.set_valign(Gtk.Align.CENTER)
            hb.append(leading)
        texts, self.title, self.sub = _row_texts(title, subtitle)
        hb.append(texts)
        self.value = label(value or "", ("ds-value",), xalign=1.0, ellipsize=False,
                           valign=Gtk.Align.CENTER)
        self.value.set_visible(value is not None)
        hb.append(self.value)
        if trailing is not None:
            trailing.set_valign(Gtk.Align.CENTER)
            hb.append(trailing)
        if chevron:
            hb.append(label("›", ("ds-chev",), xalign=1.0, ellipsize=False,
                            valign=Gtk.Align.CENTER))
        if isinstance(self.widget, Gtk.Button):
            self.widget.set_child(hb)
        else:
            hb.set_hexpand(True)
            self.widget.append(hb)

    def set_value(self, text):
        self.value.set_label(text or "")
        self.value.set_visible(text is not None)

    def set_subtitle(self, text):
        self.sub.set_label(text or "")
        self.sub.set_visible(bool(text))
        set_class(self.widget, "has-sub", bool(text))


def split_row(row, side):
    """Koppintható sor, mellette saját gombokkal. A gomb nem lehet a sorgombon belül: a GTK-ban
    a külső gomb elvinné a koppintását."""
    line = Gtk.Box(css_classes=["ds-split"])
    line.set_overflow(Gtk.Overflow.HIDDEN)        # a lemez kerek sarka a sorra is érvényes
    row.widget.set_hexpand(True)
    side.add_css_class("ds-side")
    line.append(row.widget)
    line.append(side)
    return line


def clear_box(box):
    c = box.get_first_child()
    while c is not None:
        n = c.get_next_sibling()
        box.remove(c)
        c = n


def center_in_frame(frame, child):
    """Egyetlen elemet pontosan a kerekített ikonkeret közepébe tesz (az alapból
    vízszintes Gtk.Box hexpand=True nélkül balra/felülre húzná a kisebb ikont)."""
    child.set_hexpand(True)
    child.set_vexpand(True)
    child.set_halign(Gtk.Align.CENTER)
    child.set_valign(Gtk.Align.CENTER)
    frame.append(child)


def dock_frame_box(size_px, extra_css=()):
    """Egységes méretű, túlcsordulás-vágású lekerekített négyzet app-ikon keret."""
    css = ["ds-dock-frame", *extra_css]
    frame = Gtk.Box(
        width_request=size_px,
        height_request=size_px,
        halign=Gtk.Align.CENTER,
        valign=Gtk.Align.CENTER,
        hexpand=False,
        vexpand=False,
        css_classes=css,
    )
    frame.set_overflow(Gtk.Overflow.HIDDEN)
    return frame


def nav_row(title, subtitle=None, value=None, on_tap=None):
    """Aloldalt nyitó sor (› nyíllal)."""
    return Row(title, subtitle, on_tap=on_tap, value=value, chevron=True)


class SwitchRow(Row):
    """Kapcsolós sor: az egész sor koppintható, a kapcsoló csak kijelez."""

    def __init__(self, title, subtitle=None, active=False, on_toggle=None):
        self.switch = Gtk.Switch(css_classes=["ds-switch"], active=bool(active),
                                 can_target=False, can_focus=False)
        self._on_toggle = on_toggle
        super().__init__(title, subtitle, on_tap=self._tap, trailing=self.switch)

    def _tap(self):
        new = not self.switch.get_active()
        self.switch.set_active(new)
        if self._on_toggle is not None:
            self._on_toggle(new)

    def set_active(self, on):
        if self.switch.get_active() != bool(on):
            self.switch.set_active(bool(on))


def button(text, on_tap=None, kind="secondary", **kw):
    """Gomb: secondary (semleges), primary (kiemelőszín), danger (piros)."""
    b = Gtk.Button(css_classes=["ds-btn"] + ([f"is-{kind}"] if kind != "secondary" else []),
                   **kw)
    b.set_child(label(text, xalign=0.5, ellipsize=False))
    if on_tap is not None:
        b.connect("clicked", lambda *_: on_tap())
    return b


def set_button_text(b, text):
    ch = b.get_child()
    if isinstance(ch, Gtk.Label):
        ch.set_label(text)


def action_row(title, subtitle, btn_text, on_tap, kind="secondary"):
    """Sor egy művelet-gombbal a jobb oldalon (a sor maga nem koppintható)."""
    btn = button(btn_text, on_tap, kind)
    return Row(title, subtitle, trailing=btn), btn


class ConfirmButton:
    """Veszélyes művelet két koppintással: az első átírja a feliratot („Biztosan?
    Koppints újra”), a második végrehajtja; 4 mp után visszaáll."""

    def __init__(self, text, on_confirm, confirm_text="Biztosan? Koppints újra",
                 kind="danger", armed_kind=None):
        self.text, self.confirm_text = text, confirm_text
        self.on_confirm = on_confirm
        self._kind = kind
        self._armed_kind = armed_kind
        self.widget = button(text, self._tap, kind=kind)
        self._armed = 0

    def _apply_kind(self, k):
        if not self._armed_kind:
            return
        for cls in ("is-primary", "is-danger", "is-secondary"):
            self.widget.remove_css_class(cls)
        if k in ("primary", "danger", "secondary"):
            self.widget.add_css_class(f"is-{k}")

    def _tap(self):
        if self._armed:
            GLib.source_remove(self._armed)
            self._armed = 0
            set_button_text(self.widget, self.text)
            self._apply_kind(self._kind)
            self.on_confirm()
            return
        set_button_text(self.widget, self.confirm_text)
        if self._armed_kind:
            self._apply_kind(self._armed_kind)
        self._armed = GLib.timeout_add_seconds(4, self._disarm)

    def _disarm(self):
        self._armed = 0
        set_button_text(self.widget, self.text)
        self._apply_kind(self._kind)
        return False

    def reset(self):
        if self._armed:
            GLib.source_remove(self._armed)
        self._disarm()


def _set_entry_focusable(ent, on):
    """Beállítja a beviteli mező és belső Gtk.Text eleme fókuszálhatóságát."""
    try:
        ent.set_can_focus(bool(on))
    except Exception:
        pass
    ch = ent.get_first_child()
    while ch is not None:
        if isinstance(ch, Gtk.Text):
            try:
                ch.set_can_focus(bool(on))
            except Exception:
                pass
        ch = ch.get_next_sibling()


def disarm_entry(ent):
    """Leveszi a fókuszt egy beviteli mezőről és letiltja az automatikus fókuszt."""
    if ent is None:
        return
    try:
        root = ent.get_root()
        if root is not None and (ent.has_focus() or ent.get_focus_child() is not None):
            root.set_focus(None)
    except Exception:
        pass
    _set_entry_focusable(ent, False)


def tap_only_entry(ent, on_tap_osk=None):
    """Beviteli mező, amely SOHA nem kap automatikus fókuszt oldalváltáskor (így a
    képernyő-billentyűzet csak akkor jelenik meg, ha a felhasználó valóban bele koppint)."""
    _set_entry_focusable(ent, False)

    click = Gtk.GestureClick()
    click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def on_press(*_):
        _set_entry_focusable(ent, True)
        ent.grab_focus()
        if callable(on_tap_osk) and not os.environ.get("PTH_TEST"):
            on_tap_osk(True)

    click.connect("pressed", on_press)
    ent.add_controller(click)

    fc = Gtk.EventControllerFocus()

    def on_leave(*_):
        def _later():
            try:
                if not ent.has_focus() and ent.get_focus_child() is None:
                    _set_entry_focusable(ent, False)
            except Exception:
                pass
            return False

        GLib.idle_add(_later)

    fc.connect("leave", on_leave)
    ent.add_controller(fc)
    return ent


def entry(placeholder="", text="", password=False, purpose=None):
    """Beviteli mező a rendszer stílusában (jelszónál felfedő ikonnal). A képernyő-
    billentyűzetet a hívó kapcsolja (launcher.set_osk_visible)."""
    if password:
        e = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True, css_classes=["ds-entry"])
        e.set_property("placeholder-text", placeholder)
    else:
        e = Gtk.Entry(placeholder_text=placeholder, hexpand=True, css_classes=["ds-entry"])
        if purpose is not None:
            e.set_input_purpose(purpose)
    if text:
        e.set_text(text)
    return e


def entry_cell(title, ent, subtitle=None):
    """Sorlemezbe tehető cella: cím (+ alcím) és alatta a mező."""
    cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"],
                   spacing=dp(8))
    texts, _t, _s = _row_texts(title, subtitle)
    cell.append(texts)
    cell.append(ent)
    return cell


class Meter:
    """Kis szegmenses kijelző (pl. WiFi-jelerősség): ugyanaz a nyelv, mint a főzőlap-
    csúszkáé – egyforma szegmensek, a világítók a szintig érnek. Nem érinthető."""

    def __init__(self, n=4, level=0):
        self.widget = Gtk.Box(spacing=dp(2), css_classes=["ds-meter"], can_target=False,
                              valign=Gtk.Align.CENTER)
        self.segs = []
        for _ in range(n):
            s = Gtk.Box(css_classes=["ds-meter-seg"], valign=Gtk.Align.CENTER)
            self.segs.append(s)
            self.widget.append(s)
        self.set_level(level)

    def set_level(self, lit):
        for i, s in enumerate(self.segs):
            set_class(s, "is-on", i < lit)


class Progress:
    """Haladásjelző a főzőlap nyelvén: egyforma szegmensek, a kész rész világít, az
    éppen futó szegmens magasabb. Nem érinthető. set_fraction(0..1) vagy set_steps(k, n)."""

    def __init__(self, n=20):
        self.widget = Gtk.Box(css_classes=["ds-level", "is-progress"], hexpand=True,
                              can_target=False, height_request=dp(design.SIZE["level"]))
        row = Gtk.Box(spacing=dp(design.SIZE["seg_gap"]), homogeneous=True, hexpand=True,
                      valign=Gtk.Align.CENTER)
        self.segs = []
        for _ in range(n):
            s = Gtk.Box(css_classes=["ds-seg"], valign=Gtk.Align.CENTER)
            self.segs.append(s)
            row.append(s)
        self.widget.append(row)
        self.set_fraction(0)

    def set_fraction(self, f):
        n = len(self.segs)
        lit = int(round(max(0.0, min(1.0, float(f or 0))) * n))
        for i, s in enumerate(self.segs):
            set_class(s, "is-on", i < lit)
            set_class(s, "is-cur", i == lit - 1 and lit < n)

    def set_steps(self, k, total):
        self.set_fraction(k / total if total else 0)

    def set_lit(self, lit, cur=None):
        """Tetszőleges szegmensek világítanak (pl. a nappali órák egy 24 órás sávon);
        cur: a kiemelt (magasabb) szegmens indexe."""
        for i, s in enumerate(self.segs):
            set_class(s, "is-on", i in lit)
            set_class(s, "is-cur", i == cur)


# ------------------------------------------------------------------ főzőlap-csúszka
H_DRAG_HOLD_S = 0.8     # a kézmozdulat-figyelő ennyin belül szól az ujj felemelése után
_h_drag_ts = -1e9


def note_h_drag():
    """Az ujj most vízszintesen húz valamit (csúszka, kártyasor): a szélmozdulat ne lépjen vissza."""
    global _h_drag_ts
    _h_drag_ts = time.monotonic()
    pth_edge_glow.note_h_drag()


def h_drag_recent(now=None):
    return (time.monotonic() if now is None else now) - _h_drag_ts < H_DRAG_HOLD_S


class Level:
    """Szegmenses csúszka, mint egy indukciós főzőlap teljesítményskálája: minden
    fokozat egy szegmens, a világítók a beállított szintig érnek, az aktuális magasabb.
    Koppintás vagy húzás a sávon. on_change(érték) minden változáskor (húzás közben is)."""

    def __init__(self, lo, hi, step, value, on_change=None, on_drag_state=None,
                 css=(), height_dp=None):
        self.lo, self.hi, self.step = lo, hi, step
        self.on_change = on_change
        self.on_drag_state = on_drag_state
        n = design.level_count(lo, hi, step)
        self.widget = Gtk.Box(css_classes=["ds-level", *css], hexpand=True,
                              height_request=dp(height_dp or design.SIZE["level"]))
        self._row = Gtk.Box(spacing=dp(design.SIZE["seg_gap"]), homogeneous=True, hexpand=True,
                            valign=Gtk.Align.CENTER, can_target=False)
        self.segs = []
        for _ in range(n):
            s = Gtk.Box(css_classes=["ds-seg"], valign=Gtk.Align.CENTER)
            self.segs.append(s)
            self._row.append(s)
        self.widget.append(self._row)
        self.value = design.level_snap(value, lo, hi, step)
        self._paint()
        click = Gtk.GestureClick()
        click.connect("pressed", self._click_press)
        click.connect("released", lambda *_a: self._drag_state(False))
        click.connect("cancel", lambda *_a: self._drag_state(False))
        self.widget.add_controller(click)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda *_a: self._drag_state(True))
        drag.connect("drag-update", self._drag)
        drag.connect("drag-end", self._drag_end)
        drag.connect("cancel", lambda *_a: self._drag_state(False))
        self.widget.add_controller(drag)

    def _drag_end(self, _g, dx, dy):
        if abs(dx) > abs(dy):
            note_h_drag()
        self._drag_state(False)

    def _drag_state(self, active):
        if self.on_drag_state is not None:
            self.on_drag_state(bool(active))

    def _click_press(self, _g, _n, x, _y):
        self._drag_state(True)
        self._at(x)

    def _drag(self, g, dx, dy):
        if abs(dx) > max(8.0, abs(dy)):
            pth_edge_glow.note_h_drag()
        ok, sx, _sy = g.get_start_point()
        if ok:
            self._at(sx + dx)

    def _at(self, x):
        v = design.level_value_at(x, self.widget.get_width(), self.lo, self.hi, self.step)
        if v != self.value:
            self.value = v
            self._paint()
            if self.on_change is not None:
                self.on_change(v)

    def set_value(self, v):
        v = design.level_snap(v, self.lo, self.hi, self.step)
        if v != self.value:
            self.value = v
            self._paint()

    def _paint(self):
        lit = design.level_lit(self.value, self.lo, self.hi, self.step)
        for i, s in enumerate(self.segs):
            set_class(s, "is-on", i < lit)
            set_class(s, "is-cur", i == lit - 1)


class LevelCell:
    """Csúszka-cella egy sorlemezben: cím + nagy érték, alatta a főzőlap-skála,
    alatta opcionális gombsor és megjegyzés."""

    def __init__(self, title, lo, hi, step, value, fmt=str, on_change=None, subtitle=None):
        self.fmt = fmt
        self._user_cb = on_change
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell"])
        top = Gtk.Box(spacing=dp(12))
        texts, self.title, self.sub = _row_texts(title, subtitle)
        top.append(texts)
        self.value_lbl = label(fmt(value), ("ds-value-big",), xalign=1.0, ellipsize=False,
                               valign=Gtk.Align.CENTER)
        top.append(self.value_lbl)
        self.widget.append(top)
        self.level = Level(lo, hi, step, value, self._changed)
        self.widget.append(self.level.widget)
        self.actions = Gtk.Box(spacing=dp(8), margin_top=dp(4))
        self.widget.append(self.actions)
        self.actions.set_visible(False)

    def _changed(self, v):
        self.value_lbl.set_label(self.fmt(v))
        if self._user_cb is not None:
            self._user_cb(v)

    def set_value(self, v):
        self.level.set_value(v)
        self.value_lbl.set_label(self.fmt(self.level.value))

    def set_subtitle(self, txt):
        self.sub.set_label(txt or "")
        self.sub.set_visible(bool(txt))

    def add_action(self, w):
        self.actions.append(w)
        self.actions.set_visible(True)
        return w


# ------------------------------------------------------------------ választó
class Choice:
    """Szegmentált választó (2–4 lehetőség). options: [(kulcs, felirat[, színminta])]."""

    def __init__(self, options, selected=None, on_select=None, homogeneous=True):
        self.on_select = on_select
        self.widget = Gtk.Box(css_classes=["ds-choice"], spacing=dp(2), homogeneous=homogeneous,
                              halign=Gtk.Align.START)
        self.opts = {}
        for opt in options:
            key, text = opt[0], opt[1]
            has_sw = len(opt) > 2 and bool(opt[2])
            css = ["ds-choice-opt", "has-swatch"] if has_sw else ["ds-choice-opt"]
            b = Gtk.Button(css_classes=css)
            hb = Gtk.Box(spacing=dp(8), halign=Gtk.Align.CENTER)
            if has_sw:
                sw = Gtk.Box(css_classes=["ds-swatch"], valign=Gtk.Align.CENTER)
                _swatch(sw, opt[2])
                hb.append(sw)
            hb.append(label(text, xalign=0.5, ellipsize=False))
            b.set_child(hb)
            b.connect("clicked", lambda _b, k=key: self._pick(k))
            self.opts[key] = b
            self.widget.append(b)
        self.selected = None
        self.set_selected(selected)

    def _pick(self, key):
        if key == self.selected:
            return
        self.set_selected(key)
        if self.on_select is not None:
            self.on_select(key)

    def set_selected(self, key):
        self.selected = key
        for k, b in self.opts.items():
            set_class(b, "is-sel", k == key)


_SWATCH_PROVIDERS = {}


def _swatch(w, color):
    """Színminta: egyedi osztály a színnel (egyszer betöltött apró CSS)."""
    from gi.repository import Gdk
    cls = "ds-sw-" + color.lstrip("#")
    if cls not in _SWATCH_PROVIDERS:
        p = Gtk.CssProvider()
        css = f".{cls} {{ background: {color}; }}"
        if hasattr(p, "load_from_string"):
            p.load_from_string(css)
        else:
            p.load_from_data(css.encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 3)
        _SWATCH_PROVIDERS[cls] = p
    w.add_css_class(cls)


class RadioRow(Row):
    """Egy lehetőség egy egyválasztós listában (kör alakú jelölő a jobb szélen)."""

    def __init__(self, title, subtitle=None, selected=False, on_tap=None, leading=None):
        self.radio = Gtk.Box(css_classes=["ds-radio"], halign=Gtk.Align.CENTER,
                             valign=Gtk.Align.CENTER)
        self.radio.set_hexpand(False)
        self.radio.set_vexpand(False)
        self.radio.append(Gtk.Box(css_classes=["ds-radio-in"], halign=Gtk.Align.CENTER,
                                  valign=Gtk.Align.CENTER))
        super().__init__(title, subtitle, on_tap=on_tap or (lambda: None),
                         trailing=self.radio, leading=leading)
        self.set_selected(selected)

    def set_selected(self, on):
        set_class(self.radio, "is-sel", bool(on))


# ------------------------------------------------------------------ aloldalak
class NavStack:
    """Egy kategória lapjai: gyökér + aloldalak. Előre: az új lap rácsúszik jobbról,
    vissza: a felső lap jobbra elcsúszik (180 ms, csak áttolás, nincs elmosás)."""

    def __init__(self, root_name, root_widget):
        self.stack = Gtk.Stack(hexpand=True, vexpand=True, hhomogeneous=True,
                               vhomogeneous=True, interpolate_size=False)
        self.stack.add_named(root_widget, root_name)
        self.root = root_name
        self.path = [root_name]
        self.duration = design.MOTION["subpage"]

    def add(self, name, widget):
        self.stack.add_named(widget, name)

    def push(self, name, animate=True):
        if self.path[-1] == name:
            return
        self.path.append(name)
        self._go(name, Gtk.StackTransitionType.OVER_LEFT, animate)

    def pop(self, animate=True):
        if len(self.path) <= 1:
            return False
        self.path.pop()
        self._go(self.path[-1], Gtk.StackTransitionType.UNDER_RIGHT, animate)
        return True

    def reset(self):
        if len(self.path) > 1:
            self.path = [self.root]
            self._go(self.root, Gtk.StackTransitionType.NONE, False)

    def current(self):
        return self.path[-1]

    def _go(self, name, ttype, animate):
        try:
            root = self.stack.get_root()
            if root is not None:
                root.set_focus(None)
        except Exception:
            pass
        on = animate and self.duration > 0
        self.stack.set_transition_type(ttype if on else Gtk.StackTransitionType.NONE)
        self.stack.set_transition_duration(self.duration if on else 0)
        self.stack.set_visible_child_name(name)


# ------------------------------------------------------------ háttérkép + üveg
def _rounded_rect(cr, x, y, w, h, r):
    r = max(0.0, min(float(r), min(w, h) / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class _Paper(Gtk.Widget):
    """A háttér felülete. Videokártyánál kész textúra: a Cairóval rajzolt képet a GTK minden teljes képkockánál
    újra feltöltené (FullHD-n kb. 20 ms), és akadna fölötte minden mozgás."""

    def __init__(self, view):
        super().__init__(hexpand=True, vexpand=True)
        self._view = view
        self._tex = None                    # (a kép, a textúrája)

    def do_snapshot(self, snap):
        w, h, view = self.get_width(), self.get_height(), self._view
        if w <= 0 or h <= 0:
            return
        area = Graphene.Rect().init(0, 0, w, h)
        surf = view.surface()
        if surf is None or view.alarm or type(self.get_native().get_renderer()).__name__ == "CairoRenderer":
            self._tex = None
            view._draw(None, snap.append_cairo(area), w, h)
            return
        if self._tex is None or self._tex[0] is not surf:
            fmt = (Gdk.MemoryFormat.B8G8R8X8 if surf.get_format() == cairo.FORMAT_RGB24
                   else Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED)
            self._tex = surf, Gdk.MemoryTexture.new(surf.get_width(), surf.get_height(), fmt,
                                                    GLib.Bytes.new(bytes(surf.get_data())), surf.get_stride())
        snap.append_texture(self._tex[1], area)


class WallpaperView:
    """Teljes képernyős, gyorsítótárazott éles vagy elmosott háttérkép-felület."""

    def __init__(self, use_blur=False):
        self.use_blur = bool(use_blur)
        self.widget = _Paper(self)
        self.sharp = None
        self.blur = None
        self.theme = "dark"
        self.alarm = False
        self._cards = weakref.WeakSet()

    def register_card(self, card):
        self._cards.add(card)

    def _notify_cards(self):
        for c in list(self._cards):
            try:
                c.queue_draw()
            except Exception:
                pass

    def set_surfaces(self, sharp, blur, theme="dark"):
        self.sharp = sharp
        self.blur = blur
        self.theme = theme if theme in ("light", "dark") else "dark"
        self.widget.queue_draw()
        self._notify_cards()

    def set_alarm(self, on):
        on = bool(on)
        if self.alarm == on:
            return
        self.alarm = on
        self.widget.queue_draw()
        self._notify_cards()

    def surface(self):
        return (self.blur if self.use_blur else self.sharp) or self.sharp

    def _draw(self, _area, cr, w, h):
        if self.alarm:
            cr.set_source_rgb(1.0, 0.357, 0.122)  # coil #ff5b1f
            cr.paint()
            return
        surf = self.surface()
        if surf is not None:
            sw, sh = surf.get_width(), surf.get_height()
            if sw > 0 and sh > 0:
                if sw != w or sh != h:
                    cr.save()
                    cr.scale(w / sw, h / sh)
                    cr.set_source_surface(surf, 0, 0)
                    cr.paint()
                    cr.restore()
                else:
                    cr.set_source_surface(surf, 0, 0)
                    cr.paint()
                return
        # Tartalék háttér, amíg a gyorsítótár felépül
        cr.set_source_rgb(0.08, 0.12, 0.18)
        cr.paint()


class GlassCard:
    """18 dp-re kerekített áttetsző „üveg” kártya, amely az előre elmosott háttérkép
    pontos képernyőrészletét rajzolja ki nulla futásidejű elmosási költséggel."""

    def __init__(self, wallpaper_view=None, radius_dp=None, css=(),
                 orientation=Gtk.Orientation.VERTICAL, spacing=0):
        self._wp = wallpaper_view
        self._radius_dp = design.RADIUS["glass"] if radius_dp is None else radius_dp
        self.overlay = Gtk.Overlay(css_classes=["ds-glass-wrap"])
        self.overlay.set_overflow(Gtk.Overflow.HIDDEN)
        self.overlay.set_hexpand(False)
        self.overlay.set_vexpand(False)
        self.area = Gtk.DrawingArea()
        self.area.set_draw_func(self._draw)
        self.overlay.set_child(self.area)
        self.body = Gtk.Box(orientation=orientation, spacing=spacing,
                            css_classes=["ds-glass-body"] + list(css))
        self.overlay.add_overlay(self.body)
        self.overlay.set_measure_overlay(self.body, True)
        self.widget = self.overlay
        if wallpaper_view is not None:
            wallpaper_view.register_card(self)

    def queue_draw(self):
        self.area.queue_draw()

    def _draw(self, area, cr, w, h):
        if w <= 0 or h <= 0:
            return
        rad = min(float(dp(self._radius_dp)), min(w, h) / 2.0)
        wp = self._wp
        if wp is not None and wp.alarm:
            _rounded_rect(cr, 0, 0, w, h, rad)
            cr.set_source_rgba(1.0, 0.357, 0.122, 1.0)
            cr.fill_preserve()
            cr.set_source_rgba(0.067, 0.067, 0.067, 0.28)
            cr.set_line_width(1.0)
            cr.stroke()
            return

        theme = wp.theme if wp is not None else "dark"
        blur = wp.blur if wp is not None else None
        cr.save()
        _rounded_rect(cr, 0, 0, w, h, rad)
        cr.clip()
        drew = False
        if blur is not None and wp is not None:
            try:
                ok, rect = area.compute_bounds(wp.widget)
            except Exception:
                ok, rect = False, None
            if ok and rect is not None:
                rx = rect.get_x() if hasattr(rect, "get_x") else rect.origin.x
                ry = rect.get_y() if hasattr(rect, "get_y") else rect.origin.y
                ww = wp.widget.get_width()
                wh = wp.widget.get_height()
                bw, bh = blur.get_width(), blur.get_height()
                if bw > 0 and bh > 0:
                    if ww > 0 and wh > 0 and (bw != ww or bh != wh):
                        cr.scale(ww / bw, wh / bh)
                        cr.set_source_surface(blur, -rx * (bw / ww), -ry * (bh / wh))
                    else:
                        cr.set_source_surface(blur, -rx, -ry)
                    cr.paint()
                    drew = True
        if not drew:
            rgb, alpha = design.GLASS_TINT.get(theme, design.GLASS_TINT["dark"])
            cr.set_source_rgba(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0,
                               min(0.92, alpha + 0.08))
            cr.paint()
        cr.restore()

        br, bg_, bb, ba = design.GLASS_BORDER.get(theme, design.GLASS_BORDER["dark"])
        _rounded_rect(cr, 0.5, 0.5, max(0.0, w - 1.0), max(0.0, h - 1.0), max(0.0, rad - 0.5))
        cr.set_source_rgba(br / 255.0, bg_ / 255.0, bb / 255.0, ba)
        cr.set_line_width(1.0)
        cr.stroke()


# ------------------------------------------------------------ egységes felugró párbeszédablak
_OPEN_MODALS = weakref.WeakSet()
MODAL_LISTENERS = []      # függvények, amelyek egy kérdésablak nyílásakor futnak


def any_modal_open():
    """Igaz, ha bármelyik kérdésablak vagy felugró menü nyitva van."""
    return bool(len(_OPEN_MODALS))


class Modal:
    """Egységes, lekerekített üveg-párbeszédablak a dizájnrendszer elemeiből.

    A fő ablak overlay-ébe vagy saját oldal hátterébe is beágyazható (`embedded=True`).
    Nem használ régi `theme.py` keretet, csupa nagybetűs vagy monospace szöveget.
    """

    def __init__(self, width_dp=None, on_dismiss=None, dismiss_on_scrim=True,
                 embedded=False, actions_orientation=Gtk.Orientation.VERTICAL):
        self._on_dismiss = on_dismiss
        self.embedded = bool(embedded)
        self.visible = bool(embedded)
        self._anim_gen = 0
        self._close_tid = 0
        self.backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True, vexpand=True,
            css_classes=["ds", "ds-light", "ds-modal-backdrop"],
        )
        if not self.embedded:
            self.backdrop.set_visible(False)
        else:
            self.backdrop.add_css_class("is-open")

        if dismiss_on_scrim and not self.embedded:
            click = Gtk.GestureClick()
            click.connect("released", self._on_scrim_click)
            self.backdrop.add_controller(click)

        w_dp = width_dp if width_dp is not None else design.SIZE["modal_w"]
        self.panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(8),
            css_classes=["ds-modal-panel"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            vexpand=True,
            width_request=dp(w_dp),
        )
        self.title_lbl = label("", ("ds-modal-title",), xalign=0.0, wrap=True)
        self.sub_lbl = label("", ("ds-modal-sub",), xalign=0.0, wrap=True)
        self.sub_lbl.set_visible(False)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(6))
        self.body.set_visible(False)
        self.actions = Gtk.Box(
            orientation=actions_orientation,
            spacing=dp(8),
            margin_top=dp(6),
            homogeneous=(actions_orientation == Gtk.Orientation.HORIZONTAL),
        )
        self.panel.append(self.title_lbl)
        self.panel.append(self.sub_lbl)
        self.panel.append(self.body)
        self.panel.append(self.actions)
        self.backdrop.append(self.panel)

    def _on_scrim_click(self, _gesture, _n, x, y):
        ok, rect = self.panel.compute_bounds(self.backdrop)
        if ok:
            if (rect.get_x() <= x <= rect.get_x() + rect.get_width()
                    and rect.get_y() <= y <= rect.get_y() + rect.get_height()):
                return
        if self._on_dismiss is not None:
            self._on_dismiss()
        else:
            self.close()

    def set_theme(self, ds_theme):
        for t in ("light", "dark"):
            set_class(self.backdrop, f"ds-{t}", t == ds_theme)

    def set_animations(self, on):
        set_class(self.backdrop, "no-anim", not bool(on))

    def set_header(self, title, subtitle="", center=False):
        xa = 0.5 if center else 0.0
        self.title_lbl.set_xalign(xa)
        self.title_lbl.set_justify(Gtk.Justification.CENTER if center else Gtk.Justification.LEFT)
        self.title_lbl.set_label(title or "")
        self.sub_lbl.set_xalign(xa)
        self.sub_lbl.set_justify(Gtk.Justification.CENTER if center else Gtk.Justification.LEFT)
        self.sub_lbl.set_label(subtitle or "")
        self.sub_lbl.set_visible(bool(subtitle))

    def clear_actions(self):
        ch = self.actions.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            self.actions.remove(ch)
            ch = nxt

    def add_button(self, text, on_tap=None, kind="secondary", xalign=0.5, **kw):
        b = button(text, on_tap=on_tap, kind=kind, **kw)
        b.add_css_class("ds-modal-btn")
        ch = b.get_child()
        if isinstance(ch, Gtk.Label):
            ch.set_xalign(xalign)
        self.actions.append(b)
        return b

    def open(self):
        self._anim_gen += 1
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self.visible = True
        _OPEN_MODALS.add(self)
        self.backdrop.remove_css_class("is-closing")
        self.backdrop.remove_css_class("is-open")
        self.backdrop.set_visible(True)
        self.backdrop.add_css_class("is-open")
        for fn in list(MODAL_LISTENERS):
            fn()

    def close(self, immediate=False):
        was = self.visible
        self.visible = False
        _OPEN_MODALS.discard(self)
        self._anim_gen += 1
        gen = self._anim_gen
        if self._close_tid:
            GLib.source_remove(self._close_tid)
            self._close_tid = 0
        self.backdrop.remove_css_class("is-open")
        if self.embedded:
            return
        if immediate or not was or self.backdrop.has_css_class("no-anim"):
            self.backdrop.remove_css_class("is-closing")
            self.backdrop.set_visible(False)
            return
        self.backdrop.add_css_class("is-closing")

        def finish():
            self._close_tid = 0
            if gen == self._anim_gen and not self.visible:
                self.backdrop.remove_css_class("is-closing")
                self.backdrop.set_visible(False)
            return False

        self._close_tid = GLib.timeout_add(design.MOTION["modal_out"] + 20, finish)


def _install_touch_guard(win):
    if getattr(win, "_pth_touch_guard", False):
        return
    win._pth_touch_guard = True
    win._pth_last_touch = 0.0
    win._pth_mouse_ok = False
    ctl = Gtk.EventControllerLegacy()
    ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def on_ev(_c, ev):
        if ev is None:
            return False
        etype = ev.get_event_type()
        dev = ev.get_device()
        is_touch = False
        try:
            if dev is not None and dev.get_source() == Gdk.InputSource.TOUCHSCREEN:
                is_touch = True
        except Exception:
            pass
        if etype in (Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_UPDATE, Gdk.EventType.TOUCH_END):
            is_touch = True
        if is_touch:
            win._pth_last_touch = time.monotonic()
            win._pth_mouse_ok = False
        elif etype == Gdk.EventType.MOTION_NOTIFY:
            if (time.monotonic() - win._pth_last_touch) >= 0.4:
                win._pth_mouse_ok = True
        elif etype in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            if (time.monotonic() - win._pth_last_touch) < 0.4:
                win._pth_mouse_ok = False
        return False

    ctl.connect("event", on_ev)
    win.add_controller(ctl)


def set_mouse_tooltip(win, widget, text):
    """Csak valódi egér-rámutatásnál mutat súgó-buborékot; érintőképernyős koppintásra
    nem ugrik fel (GTK4 query-tooltip + érintés-szűrő)."""
    if not text or widget is None:
        return
    if win is not None:
        _install_touch_guard(win)
    widget.set_has_tooltip(True)

    def on_query(_w, _x, _y, keyboard_mode, tooltip):
        if keyboard_mode:
            return False
        if win is not None and not getattr(win, "_pth_mouse_ok", False):
            return False
        tooltip.set_text(text)
        return True

    widget.connect("query-tooltip", on_query)
