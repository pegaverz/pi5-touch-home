#!/usr/bin/env python3
"""Pi5 Touch Home – dizájnrendszer GTK-elemei (v0.3). Tokenek és színek: design.py,
leírás: docs/DESIGN.md.

Egységes elemek: Page (oldalváz fejléccel, állapotsorral, görgethető tartalommal),
section + plate (szakaszcím + sorlemez), Row / nav_row / switch_row / action_row,
Slider (csúszka), Choice (választó), RadioRow, button, NavStack (aloldalak),
Icon (saját vonalas ikonkészlet: src/icons, színezve, pontos képpontméretben).
Használat előtt: ds.init(ui_scale) – a launcher UI_SCALE-jével.
"""
import functools
import os
import time
import weakref

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402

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


@functools.lru_cache(maxsize=256)
def _ink(color):
    attrs = Pango.AttrList()
    if color:
        attrs.insert(Pango.attr_foreground_new(*(int(color[i:i + 2], 16) * 257 for i in (1, 3, 5))))
    return attrs


def set_ink(lb, color):
    """Egy címke szövegszíne a stílusáé helyett; None: a stílusé."""
    lb.set_attributes(_ink(color))


def set_class(w, cls, on):
    if on:
        w.add_css_class(cls)
    else:
        w.remove_css_class(cls)


def set_theme_class(w, theme):
    """A widget `ds-light` / `ds-dark` osztálya. A többi osztálya (kiemelőszín, no-anim) másé, ezért marad."""
    for t in ("light", "dark"):
        set_class(w, f"ds-{t}", t == theme)


def set_accent_class(win, key):
    """Az ablak kiemelőszínének osztálya. A GTK a stílusokat az osztálynevek szerint tárolja: enélkül a még nem látott
    lapokon a régi színt venné elő. Ablak teljes osztálylistáját ezért sehol nem szabad felülírni."""
    for c in win.get_css_classes():
        if c.startswith("accent-") and c != f"accent-{key}":
            win.remove_css_class(c)
    win.add_css_class(f"accent-{key}")


def theme_of(w):
    """Melyik témában áll a widget: a legközelebbi ős `ds-light` / `ds-dark` osztálya."""
    while w is not None:
        for t in ("light", "dark"):
            if w.has_css_class(f"ds-{t}"):
                return t
        w = w.get_parent()
    return "light"


# ------------------------------------------------------------------ rajz
def rgba(color, alpha=1.0):
    """Gdk.RGBA „#rrggbb” szövegből vagy (r, g, b) hármasból (0–255)."""
    c = Gdk.RGBA()
    if isinstance(color, str):
        c.parse(color)
    else:
        c.red, c.green, c.blue = (v / 255 for v in color)
    c.alpha = alpha
    return c


def rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def rounded(x, y, w, h, r):
    shape = Gsk.RoundedRect()
    shape.init_from_rect(rect(x, y, w, h), r)
    return shape


def zoom(k):
    """Egy mozgó nagyítás fél százalékos lépésekben. A GTK minden új nagyításhoz külön betűkészletet készít, és meg is
    tartja: folytonos nagyításnál a rajta lévő felirat képkockánként új memóriát foglalna."""
    return round(k * 200) / 200


class Texts:
    """Feliratok rajzolása elrendezés nélkül. A kész szövegek megmaradnak: mozgás közben ugyanazok a számok
    jönnek elő újra meg újra."""
    MAX = 500

    def __init__(self, widget):
        self.widget, self.made = widget, {}

    def layout(self, text, size, weight, width=0, tight=0.0):
        """`size`: dp; `width`: ennél hosszabb szöveg végét levágja (képpont); `tight`: betűköz-szűkítés (em)."""
        key = (text, dp(size), weight, width, tight)
        lay = self.made.get(key)
        if lay is None:
            if len(self.made) >= self.MAX:
                self.made.clear()
            lay = self.made[key] = self.widget.create_pango_layout(text)
            f = Pango.FontDescription()
            f.set_family("Inter Variable, Inter, Ubuntu")
            f.set_weight(Pango.Weight(weight))
            f.set_absolute_size(key[1] * Pango.SCALE)
            lay.set_font_description(f)
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_font_features_new("tnum=1"))      # egyforma széles számjegyek
            if tight:
                attrs.insert(Pango.attr_letter_spacing_new(int(-tight * key[1] * Pango.SCALE)))
            lay.set_attributes(attrs)
            if width:
                lay.set_width(int(width) * Pango.SCALE)
                lay.set_ellipsize(Pango.EllipsizeMode.END)
        return lay

    @staticmethod
    def put(snap, lay, x, y, color, align=0.0):
        """`align`: 0: az `x`-nél kezdődik, 0.5: köré igazodik."""
        if align:
            x -= lay.get_pixel_size()[0] * align
        snap.save()
        snap.translate(Graphene.Point().init(x, y))
        snap.append_layout(lay, color)
        snap.restore()


# ------------------------------------------------------------------ ikonok
ICON_TEXTURES = 800          # bőven több, mint ami egyszerre látszik; a kint lévő ikon a sajátját úgyis tartja
_ICON_SRC = {}


@functools.lru_cache(maxsize=ICON_TEXTURES)
def icon_texture(name, color, size):
    """Színezett, pontosan size×size képpontos textúra (gyorsítótárazva). A GTK saját
    symbolic újraszínezése csak a kitöltést cseréli, a vonalat nem – ezért a színt az
    SVG szövegébe írjuk, és a librsvg pontosan a kért méretben rajzolja meg."""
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
    return tex


class Icon:
    """Egy ikon a saját készletből; a színe téma és kiválasztás szerint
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


@functools.lru_cache(maxsize=64)
def logo_texture(stroke, dot, size):
    """A Pi5 Touch Home logója két színnel, pontosan size×size képpontos textúraként."""
    try:
        data = design.logo_svg(stroke, dot, size).encode()
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
    except (GLib.Error, ValueError):
        return None


class Logo:
    """A Pi5 Touch Home közös, két színnel (vonal, pont) festhető logója, minden méretben éles."""

    def __init__(self, size_dp, stroke=None, dot=None):
        self.px = dp(size_dp)
        self.stroke = None
        self.dot = None
        self.widget = Gtk.Image(pixel_size=self.px, css_classes=["ds-logo"], can_target=False,
                                halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.widget.set_size_request(self.px, self.px)
        if stroke is not None and dot is not None:
            self.set_colors(stroke, dot)

    def set_colors(self, stroke, dot):
        if stroke == self.stroke and dot == self.dot:
            return
        self.stroke, self.dot = stroke, dot
        tex = logo_texture(stroke, dot, self.px)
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
        head = Gtk.Box(spacing=dp(12), css_classes=["ds-page-head"],
                       margin_start=dp(S["sheet_pad_x"]),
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


def watch_osk(fn):
    """`fn(látszik)`: a billentyűzet megjelent vagy eltűnt. A hívó tartsa életben a függvényt."""
    _OSK_LISTENERS.add(fn)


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


class SwitchButton:
    """A kapcsoló önmagában (fejlécben, gombsorban), legalább 48 dp-s érintési hellyel. `label_too`: előtte a neve is látszik."""

    def __init__(self, name, on_toggle, label_too=False):
        self.switch = Gtk.Switch(css_classes=["ds-switch"], can_target=False, can_focus=False, valign=Gtk.Align.CENTER)
        self.widget = Gtk.Button(css_classes=["ds-switch-btn"], valign=Gtk.Align.CENTER)
        line = Gtk.Box(spacing=dp(12), halign=Gtk.Align.CENTER)
        if label_too:
            line.append(label(name, ("ds-row-title",), ellipsize=False))
        line.append(self.switch)
        self.widget.set_child(line)
        self.widget.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.widget.connect("clicked", lambda *_: (self.set_active(not self.switch.get_active()), on_toggle(self.switch.get_active())))

    def set_active(self, on):
        if self.switch.get_active() != bool(on):
            self.switch.set_active(bool(on))


def button(text, on_tap=None, kind="secondary", **kw):
    """Gomb: secondary (semleges), primary (a kiemelés színe), danger (piros, figyelmeztető ikonnal)."""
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


def free_gestures(widget):
    """Egy végleg eldobott, saját rajzú elem mozdulatfigyelői: az elem tartja őket, a kezelőik meg az elemet, és ezt a
    kört (a fele a GTK-ban van) a Python szemétgyűjtője nem látja, ezért magától bent maradna."""
    for gesture in list(widget.observe_controllers()):
        widget.remove_controller(gesture)


def arm_entry(ent, on_osk=None):
    """A mező használatba vétele: kurzor és billentyűzet. Koppintásra, vagy ha a felhasználó olyat választott, amihez
    rögtön írnia kell (jelszavas hálózat). Vissza: disarm_entry()."""
    _set_entry_focusable(ent, True)
    ent.grab_focus()
    if callable(on_osk) and not os.environ.get("PTH_TEST"):
        on_osk(True)


def tap_only_entry(ent, on_tap_osk=None, before=None):
    """Beviteli mező, amely SOHA nem kap automatikus fókuszt oldalváltáskor (így a
    képernyő-billentyűzet csak akkor jelenik meg, ha a felhasználó valóban bele koppint).
    `before(kész)`: ami a billentyűzet előtt történik (a panel félreáll); a végén hívja a `kész()`-t."""
    _set_entry_focusable(ent, False)

    click = Gtk.GestureClick()
    click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def arm():
        arm_entry(ent, on_tap_osk)
    click.connect("pressed", lambda *_: before(arm) if before is not None else arm())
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


# ------------------------------------------------------------------ csúszka
H_DRAG_HOLD_S = 0.8     # a kézmozdulat-figyelő ennyin belül szól az ujj felemelése után
_h_drag_ts = -1e9


def note_h_drag():
    """Az ujj most vízszintesen húz valamit (csúszka, kártyasor): a szélmozdulat ne lépjen vissza."""
    global _h_drag_ts
    _h_drag_ts = time.monotonic()
    pth_edge_glow.note_h_drag()


def h_drag_recent(now=None):
    return (time.monotonic() if now is None else now) - _h_drag_ts < H_DRAG_HOLD_S


def percent(v):
    return f"{int(round(v))}%"


class Slider(Gtk.Widget):
    """A felület egyetlen csúszkája: egy tömör sáv, benne az ikon, a név, halványan a `sub`, jobbra az érték. A bal
    oldala az értékig a kiemelés színével van kitöltve, és a feliratok színe pontosan a kitöltés szélén vált.

    Bárhol megfogható; koppintásra oda áll. Amíg nem dől el, hogy az ujj koppint, húz vagy a lapot görgeti, az érték
    nem mozdul. `on_change(érték)`: minden új fokozatnál, húzás közben is; `on_drag_state(bool)`: megfogták, elengedték;
    `on_icon`: koppintás az ikonra (némítás). `well`: sorlemezen áll, ezért az üres része a lap színe."""

    PAD, ICON, GAP = 22, 26, 14

    VALUE_HIDE_MS = 1200
    VALUE_FADE_MS = 220

    def __init__(self, name, lo, hi, step, value, icon=None, sub="", fmt=percent, on_change=None, on_drag_state=None,
                 on_icon=None, well=False, auto_hide_value=False):
        super().__init__(css_classes=["ds-slider"], hexpand=True, accessible_role=Gtk.AccessibleRole.SLIDER)
        self.name, self.lo, self.hi, self.step = name, lo, hi, step
        self.icon, self.sub, self.fmt, self.well = icon, sub, fmt, well
        self.auto_hide_value = bool(auto_hide_value)
        self._val_alpha = 0.0 if self.auto_hide_value else 1.0
        self._val_hide_tid = 0
        self._val_fade_tid = 0
        self._val_fade_t0 = 0.0
        self.on_change, self.on_drag_state, self.on_icon = on_change, on_drag_state, on_icon
        self.value = design.slider_snap(value, lo, hi, step)
        self.muted = self.dragging = self.passive = False
        self._passive_val = None
        self._passive_lo, self._passive_hi = lo, hi
        self._texts = Texts(self)
        self.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.VALUE_MIN,
                              Gtk.AccessibleProperty.VALUE_MAX], [name, float(lo), float(hi)])
        self._tell()
        tap = Gtk.GestureClick()
        tap.connect("released", self._tap)
        self.add_controller(tap)
        drag = Gtk.GestureDrag()
        drag.connect("drag-update", self._drag)
        drag.connect("drag-end", lambda *_a: self._release())
        drag.connect("cancel", lambda *_a: self._release())
        self.add_controller(drag)

    # -------------------------------------------------- érték
    def _shown_value(self):
        if self.passive and self._passive_val is not None:
            return self._passive_val, self._passive_lo, self._passive_hi
        return self.value, self.lo, self.hi

    def _tell(self):
        val, _lo, _hi = self._shown_value()
        self.update_property([Gtk.AccessibleProperty.VALUE_NOW, Gtk.AccessibleProperty.VALUE_TEXT],
                             [float(val), self._value_text()])

    def _value_text(self):
        return "Némítva" if self.muted else self.fmt(self._shown_value()[0])

    def set_value(self, v):
        v = design.slider_snap(v, self.lo, self.hi, self.step)
        if v != self.value:
            self.value = v
            self._tell()
            self.queue_draw()

    def set_passive(self, on, value=None, lo=0, hi=100):
        """Csak olvasható, nem aktív állapot: nem húzható, halvány kitöltés, opcionálisan kerekítetlen érték."""
        on = bool(on)
        rv = max(lo, min(hi, float(value))) if (on and value is not None) else None
        changed = (on != self.passive or rv != self._passive_val
                   or (on and (lo != self._passive_lo or hi != self._passive_hi)))
        self.passive = on
        self._passive_val = rv
        self._passive_lo, self._passive_hi = lo, hi
        if on and self.dragging:
            self._release()
        self.set_can_target(not on)
        if changed:
            self._tell()
            self.queue_draw()

    def show(self, **look):
        """A név, ikon, `sub` vagy a némítás cseréje; csak akkor rajzol újra, ha valóban más lett."""
        if any(getattr(self, k) != v for k, v in look.items()):
            for k, v in look.items():
                setattr(self, k, v)
            self._tell()
            self.queue_draw()

    def reveal_value(self, schedule_hide=True):
        """A % megjelenítése (auto_hide_value esetén); opcionálisan késleltetett elhalványítással."""
        if not self.auto_hide_value:
            return
        self._cancel_value_timers()
        changed = self._val_alpha != 1.0
        self._val_alpha = 1.0
        if changed:
            self.queue_draw()
        if schedule_hide and not self.dragging:
            self._schedule_value_hide()

    def hide_value_now(self):
        if not self.auto_hide_value:
            return
        self._cancel_value_timers()
        if self._val_alpha != 0.0:
            self._val_alpha = 0.0
            self.queue_draw()

    def _cancel_value_timers(self):
        if self._val_hide_tid:
            GLib.source_remove(self._val_hide_tid)
            self._val_hide_tid = 0
        if self._val_fade_tid:
            self.remove_tick_callback(self._val_fade_tid)
            self._val_fade_tid = 0

    def _schedule_value_hide(self):
        if self._val_hide_tid:
            GLib.source_remove(self._val_hide_tid)
        self._val_hide_tid = GLib.timeout_add(self.VALUE_HIDE_MS, self._start_value_fade)

    def _start_value_fade(self):
        self._val_hide_tid = 0
        if not self.auto_hide_value or self.dragging:
            return False
        root = self.get_root()
        if not self.get_mapped() or (root is not None and root.has_css_class("no-anim")):
            self._val_alpha = 0.0
            self.queue_draw()
            return False
        self._val_fade_t0 = GLib.get_monotonic_time()
        if not self._val_fade_tid:
            self._val_fade_tid = self.add_tick_callback(self._value_fade_tick)
        return False

    def _value_fade_tick(self, _w, clock):
        t = (clock.get_frame_time() - self._val_fade_t0) / (self.VALUE_FADE_MS * 1000.0)
        if t >= 1.0:
            self._val_alpha = 0.0
            self._val_fade_tid = 0
            self.queue_draw()
            return False
        self._val_alpha = max(0.0, 1.0 - max(0.0, t))
        self.queue_draw()
        return True

    def _user_value(self, x):
        old = self.value
        self.set_value(design.slider_value_at(x, self.get_width(), self.lo, self.hi, self.step))
        self.reveal_value(schedule_hide=not self.dragging)
        if self.value != old and self.on_change is not None:
            self.on_change(self.value)

    # -------------------------------------------------- érintés
    def _tap(self, _g, _n, x, _y):
        if self.passive:
            return
        if self.on_icon is not None and x < dp(self.PAD + self.ICON + self.GAP):
            self.on_icon()
        else:
            self._user_value(x)

    def _drag(self, g, dx, dy):
        if self.passive:
            return
        if not self.dragging:
            if abs(dx) < dp(8) or abs(dx) < abs(dy):
                return
            g.set_state(Gtk.EventSequenceState.CLAIMED)      # innentől a lap nem görgethető vele, és koppintás sem lesz belőle
            self.dragging = True
            if self.on_drag_state is not None:
                self.on_drag_state(True)
        pth_edge_glow.note_h_drag()
        ok, sx, _sy = g.get_start_point()
        if ok:
            self._user_value(sx + dx)

    def _release(self):
        if self.dragging:
            self.dragging = False
            note_h_drag()
            if self.auto_hide_value:
                self._schedule_value_hide()
            if self.on_drag_state is not None:
                self.on_drag_state(False)

    # -------------------------------------------------- rajz
    def do_measure(self, orientation, _for_size):
        if orientation == Gtk.Orientation.VERTICAL:
            h = dp(design.SIZE["slider_h"])
            return h, h, -1, -1
        return dp(200), dp(320), -1, -1

    def do_snapshot(self, snap):
        if self.get_width() > 0:
            self._draw(snap, self.get_width(), self.get_height(), self.value)

    def _draw(self, snap, w, h, value):
        pal = design.palette(theme_of(self))
        if self.passive:
            val, lo, hi = self._shown_value()
            edge = round(w * design.slider_share(val, lo, hi))
            fill = ("slider_idle", "rail_icon", "rail_icon")
            rest = ("sheet" if self.well else "plate", "rail_icon", "dim")
        else:
            edge = round(w * design.slider_share(value, self.lo, self.hi))
            fill = ("on_mute", "fg", "fg") if self.muted else ("on", "on_fg", "on_dim")
            rest = ("sheet" if self.well else "plate", "fg", "dim")
        parts = [(rect(x0, 0, x1 - x0, h), look) for x0, x1, look in
                 ((0, edge, fill), (edge, w, rest)) if x1 > x0]
        snap.push_rounded_clip(rounded(0, 0, w, h, dp(design.RADIUS["slider"])))
        for part, (bg, _fg, _dim) in parts:
            snap.append_color(rgba(pal[bg]), part)
        snap.pop()
        for part, (_bg, fg, dim) in parts:          # a sarkok vágásán kívül: a szövegnek így nem kell külön videokártya-program
            snap.push_clip(part)
            self._face(snap, w, h, pal[fg], pal[dim])
            snap.pop()

    def prepare(self, w, renderer):
        """A `w` széles csúszka egyszer a képernyőn kívül kirajzolva: a betűi, az ikonjai és a videokártya programjai így
        nem az első megjelenéskor töltődnek be."""
        snap, h = Gtk.Snapshot(), dp(design.SIZE["slider_h"])
        self._draw(snap, w, h, (self.lo + self.hi) / 2)
        renderer.render_texture(snap.to_node(), rect(0, 0, w, h))

    def _face(self, snap, w, h, fg, dim):
        """A feliratok egy színnel; a kitöltés két oldalára kétszer rajzolva."""
        put, layout, ink = self._texts.put, self._texts.layout, rgba(fg)
        x, gap = dp(self.PAD), dp(self.GAP)
        if self.icon:
            px = dp(self.ICON)
            tex = icon_texture(self.icon, fg, px)
            if tex is not None:
                snap.append_texture(tex, rect(x, (h - px) // 2, px, px))
            x += px + gap
        num = layout(self._value_text(), *((19, 500) if self.muted else (30, 300, 0, 0.03)))
        num_w, num_h = num.get_pixel_size()
        if self._val_alpha > 0.0:
            put(snap, num, w - dp(self.PAD) - num_w, (h - num_h) / 2, rgba(fg, self._val_alpha))
        # A számnak mindig a legszélesebb helye marad ki, így húzás közben a `sub` vége nem ugrál
        wide = 0 if (self.auto_hide_value and self._val_alpha <= 0.0) else max(
            num_w, *(layout(self.fmt(v), 30, 300, 0, 0.03).get_pixel_size()[0] for v in (self.lo, self.hi)))
        room = w - dp(self.PAD) - (wide + gap if wide else 0) - x
        name = layout(self.name, 19, 600)
        name_w, name_h = name.get_pixel_size()
        if name_w > room:
            name = layout(self.name, 19, 600, max(1, room))
        put(snap, name, x, (h - name_h) / 2, ink)
        room -= name_w + gap
        if self.sub and room > dp(40):
            sub = layout(self.sub, 15, 500, room)
            base = (h - name_h) / 2 + (name.get_baseline() - sub.get_baseline()) / Pango.SCALE
            put(snap, sub, x + name_w + gap, base, rgba(dim))


class SliderCell:
    """Csúszka egy sorlemezben, alatta nem kötelező magyarázó sor."""

    def __init__(self, name, lo, hi, step, value, note="", **kw):
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ds-cell", "is-slider"], spacing=dp(8))
        self.slider = Slider(name, lo, hi, step, value, well=True, **kw)
        self.widget.append(self.slider)
        self.note = text("", ("ds-row-sub",), margin_start=dp(8))
        self.widget.append(self.note)
        self.set_note(note)

    def set_note(self, note):
        self.note.set_label(note)
        self.note.set_visible(bool(note))


# ------------------------------------------------------------------ választó
class Choice:
    """Szegmentált választó (2–4 lehetőség). options: [(kulcs, felirat)]."""

    def __init__(self, options, selected=None, on_select=None, homogeneous=True):
        self.on_select = on_select
        self.widget = Gtk.Box(css_classes=["ds-choice"], spacing=dp(2), homogeneous=homogeneous,
                              halign=Gtk.Align.START)
        self.opts = {}
        for key, text in options:
            b = Gtk.Button(css_classes=["ds-choice-opt"], child=label(text, xalign=0.5, ellipsize=False))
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


class Swatches:
    """Színminták egy sorban, a nevükkel; a kiválasztott körül gyűrű. rows: [(kulcs, név, színek)], két szín: fele-fele."""

    def __init__(self, rows, selected, on_select):
        self.on_select, self.selected = on_select, selected
        self.widget = Gtk.Box(spacing=dp(8))
        self.dots = {}
        for key, name, colors in rows:
            b = Gtk.Button(css_classes=["ds-swatch"], width_request=dp(96))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=dp(6))
            dot = self.dots[key] = Swatch(colors)
            box.append(dot)
            box.append(label(name, ("ds-swatch-name",), xalign=0.5, ellipsize=False))
            b.set_child(box)
            b.connect("clicked", lambda _b, k=key: self._pick(k))
            self.widget.append(b)
        self.set_selected(selected)

    def _pick(self, key):
        if key != self.selected:
            self.set_selected(key)
            self.on_select(key)

    def set_selected(self, key):
        self.selected = key
        for k, dot in self.dots.items():
            dot.pick(k == key)


class AppearancePicker:
    """Közös téma- és kiemelőszín-választó a Beállítások és a gyorspanel Megjelenés lapjához."""

    def __init__(self, settings, on_theme, on_accent, homogeneous_theme=True, compact=False):
        self.theme_choice = Choice(
            design.THEME_MODES, design.theme_mode(settings), on_theme, homogeneous=homogeneous_theme)
        self.accents = Swatches(design.ACCENT_ROWS, design.accent_mode(settings), on_accent)
        if compact:
            self.theme_choice.widget.set_halign(Gtk.Align.FILL)
            self.theme_choice.widget.set_hexpand(True)
            self.accents.widget.set_homogeneous(True)
            self.accents.widget.set_halign(Gtk.Align.FILL)
            self.accents.widget.set_hexpand(True)
            ch = self.accents.widget.get_first_child()
            while ch is not None:
                ch.set_size_request(-1, -1)
                ch.set_hexpand(True)
                ch = ch.get_next_sibling()

    def refresh(self, settings):
        self.theme_choice.set_selected(design.theme_mode(settings))
        self.accents.set_selected(design.accent_mode(settings))


class Swatch(Gtk.Widget):
    """Egy kerek színminta; kiválasztva gyűrű van körülötte."""
    RING, AIR = 3, 3

    def __init__(self, colors):
        side = dp(design.SIZE["swatch"] + 2 * (self.RING + self.AIR))
        super().__init__(css_classes=["ds-swatch-dot"], halign=Gtk.Align.CENTER, width_request=side, height_request=side,
                         can_target=False)
        self.colors, self.on = colors, False

    def pick(self, on):
        if on != self.on:
            self.on = on
            self.queue_draw()

    def do_snapshot(self, snap):
        side, d, line = self.get_width(), dp(design.SIZE["swatch"]), dp(self.RING)
        x, y = (side - d) / 2, (self.get_height() - d) / 2
        pal = design.palette(theme_of(self))
        snap.push_rounded_clip(rounded(x, y, d, d, d / 2))
        part = d / len(self.colors)
        for i, color in enumerate(self.colors):
            snap.append_color(rgba(color), rect(x + i * part, y, part + 1, d))
        snap.pop()
        edge = rgba(pal["track_off"])           # a lemezzel egyező színű félnek is legyen széle
        snap.append_border(rounded(x, y, d, d, d / 2), [1] * 4, [edge] * 4)
        if self.on:
            snap.append_border(rounded(0, (self.get_height() - side) / 2, side, side, side / 2), [line] * 4, [rgba(pal["fg"])] * 4)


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
    """Egy lapcsalád: gyökér + aloldalak. A két lap egymás mellett csúszik: előre jobbról jön az új, vissza balról a régi.
    A GTK (4.18) az egymás fölé csúszó áttűnésnél (OVER, UNDER) minden váltáskor bent hagyna kb. 13 kB-ot."""

    def __init__(self, root_name, root_widget):
        self.fore, self.rear = Gtk.StackTransitionType.SLIDE_LEFT, Gtk.StackTransitionType.SLIDE_RIGHT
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
        self._go(name, self.fore, animate)

    def pop(self, animate=True):
        if len(self.path) <= 1:
            return False
        self.path.pop()
        self._go(self.path[-1], self.rear, animate)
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


class GlassCard:
    """Áttetsző kártya a háttéren (`.ds-glass`); a tartalma a `body`-ba kerül."""

    def __init__(self, css=(), spacing=0):
        self.widget = self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing,
                                          css_classes=["ds-glass", *css])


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
        set_theme_class(self.backdrop, ds_theme)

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
