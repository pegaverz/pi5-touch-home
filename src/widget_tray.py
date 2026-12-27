#!/usr/bin/env python3
"""Pi5 Touch Home – a rendezés tálcája az appsor helyén: a feltehető widgetek, Kész, Új oldal, Alaphelyzet."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

import ds as pth_ds  # noqa: E402
from widget_base import Card, moved  # noqa: E402
from widget_layout import Item  # noqa: E402

THUMB_H, THUMB_W = 74, 150          # a kis kép legnagyobb mérete, dp


class Preview(Gtk.Widget):
    """Egy widget kicsinyített képe: ugyanaz a kártya az alap méretében, csak kisebben kirajzolva."""

    def __init__(self, board, kind, size):
        super().__init__(can_target=False, valign=Gtk.Align.CENTER)
        cls = board.widgets[kind]
        w, h = size
        self._full, self._scale = size, min(THUMB_H * board.k / h, THUMB_W * board.k / w)
        self.card = Card(board, Item(kind, kind, 0, 0, *cls.usual, cls.least), cls, preview=True)
        self.card.set_parent(self)
        self.card.set_size((*cls.usual, w, h))
        self.card.set_active(True)
        self.card.refresh()

    def do_measure(self, orientation, _for_size):
        side = round(self._full[0 if orientation == Gtk.Orientation.HORIZONTAL else 1] * self._scale)
        return side, side, -1, -1

    def do_size_allocate(self, _w, _h, _baseline):
        self.card.measure(Gtk.Orientation.HORIZONTAL, -1)
        self.card.allocate(*self._full, -1, moved(0, 0, self._scale))

    def do_snapshot(self, snap):
        self.snapshot_child(self.card, snap)                  # árnyék nélkül: a tálca sötét, ott nem látszana


class Tray:
    """`widget`: a Kezdőlap fölé, alulra kerül. Csak rendezés közben él, az előnézetek is csak addig."""

    def __init__(self, board, dock):
        self.board, self.dock = board, dock
        self._previews = []
        self.list = Gtk.Box(spacing=pth_ds.dp(12), valign=Gtk.Align.CENTER)
        scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, child=self.list, hexpand=True,
                                    hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        self.reset = pth_ds.ConfirmButton("Alaphelyzet", board.reset, confirm_text="Biztosan?", kind="secondary")
        acts = Gtk.Grid(row_spacing=pth_ds.dp(8), column_spacing=pth_ds.dp(10), column_homogeneous=True,
                        valign=Gtk.Align.CENTER, css_classes=["ds-wg-acts"])
        done = pth_ds.button("Kész", board.finish, kind="primary")
        for b, col, row, span in ((done, 0, 0, 2), (pth_ds.button("Új oldal", board.new_page), 0, 1, 1),
                                  (self.reset.widget, 1, 1, 1)):
            b.set_hexpand(True)
            acts.attach(b, col, row, span, 1)
        acts.set_hexpand(False)
        self.widget = Gtk.Box(spacing=pth_ds.dp(24), css_classes=["ds-wg-tray"], valign=Gtk.Align.END, visible=False)
        self.widget.append(scroll)
        self.widget.append(acts)
        board.tray = self

    def show(self, on):
        """Az appsor a helyén marad (a Kezdőlap elrendezése nem változik), csak nem látszik."""
        self.dock.set_opacity(0.0 if on else 1.0)
        self.dock.set_can_target(not on)
        if on:
            ok, r = self.dock.compute_bounds(self.board)
            if self.board.app.dock.on:          # az appsor üres helye csak most kerül oda, még nincs elrendezve
                self.widget.set_size_request(-1, self.dock.measure(Gtk.Orientation.VERTICAL, -1)[1])
            elif ok:
                self.widget.set_size_request(-1, round(r.get_y() + r.get_height() + self.dock.get_margin_bottom()
                                                       - self.board.get_height()))
            self._fill()
        self.widget.set_visible(on)
        if not on:
            self.reset.reset()
            self._clear()

    def cards(self):
        return [p.card for p in self._previews]

    def _fill(self):
        self._clear()
        for kind, cls in self.board.widgets.items():
            if cls is None:                      # hibás modult nem lehet feltenni
                continue
            preview = Preview(self.board, kind, self.board.usual_size(cls))
            self._previews.append(preview)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
            text.append(pth_ds.label(cls.name, ("ds-row-title", "ds-strong"), ellipsize=False))
            text.append(pth_ds.label(f"legalább {cls.least[0]} × {cls.least[1]}", ("ds-row-sub", "ds-dim"), ellipsize=False))
            row = Gtk.Box(spacing=pth_ds.dp(12))
            row.append(preview)
            row.append(text)
            b = Gtk.Button(css_classes=["ds-wg-item"], child=row)
            b.connect("clicked", lambda *_, k=kind: self.board.add(k))
            self.list.append(b)

    def _clear(self):
        for p in self._previews:
            p.card.drop()
        self._previews = []
        pth_ds.clear_box(self.list)
