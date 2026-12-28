"""66. kör, C rész: borítókép, _recolor és megszakított Appváltó-mozgás."""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

import _helpers  # noqa: E402, F401  # elsőként: saját HOME
import switcher_flight as pth_flight  # noqa: E402
from test_round5_threading import _load_class_methods  # noqa: E402


class FakeGLib:
    def __init__(self):
        self.live, self.n = {}, 0

    def timeout_add_seconds(self, every, fn):
        self.n += 1
        self.live[self.n] = (every * 1000, fn)
        return self.n

    def source_remove(self, src):
        del self.live[src]

    def get_monotonic_time(self):
        return 10_000_000


class QuickSettingsMediaTest(unittest.TestCase):
    """18. pont: csukott panelnél a set_media csak tárol, nem tölt borítót és nem színez újra."""

    def _panel(self, visible=False):
        meth = _load_class_methods("quick_settings.py", "QuickSettingsPanel", ["set_media"])
        p = types.SimpleNamespace(visible=visible, media=None, _sync_ui=mock.Mock())
        p.set_media = types.MethodType(meth["set_media"], p)
        return p

    def test_closed_panel_only_stores_media(self):
        p = self._panel(visible=False)
        sample = {"title": "Dal", "art": "https://example.invalid/a.jpg", "playing": True}
        p.set_media(sample)
        self.assertEqual(p.media, sample)
        self.assertIsNot(p.media, sample)
        p._sync_ui.assert_not_called()

    def test_open_panel_syncs_ui(self):
        p = self._panel(visible=True)
        sample = {"title": "Dal", "art": "https://example.invalid/a.jpg", "playing": True}
        p.set_media(sample)
        self.assertEqual(p.media, sample)
        p._sync_ui.assert_called_once_with(update_sliders=False)

    def test_clearing_media_while_closed_does_not_sync(self):
        p = self._panel(visible=False)
        p.media = {"title": "Régi"}
        p.set_media(None)
        self.assertIsNone(p.media)
        p._sync_ui.assert_not_called()


class RecolorTest(unittest.TestCase):
    """19. pont: _recolor csak tényleges változáskor színez újra, időzítő csak auto témánál."""

    def _make_app(self, mode="light", resolved="light", accent="mono", scale=1.0):
        self.glib = FakeGLib()
        self.state = {
            "theme_mode": mode,
            "resolved": resolved,
            "accent": accent,
            "applied_accent": accent,
        }
        self.settings = {"display": {"theme": mode, "accent": accent}}

        def use_accent(cfg):
            want = (cfg.get("display") or {}).get("accent", "mono")
            changed = want != self.state["applied_accent"]
            self.state["applied_accent"] = want
            return changed

        self.design = types.SimpleNamespace(
            theme_mode=lambda cfg: (cfg.get("display") or {}).get("theme", "light"),
            resolve_current_theme=lambda cfg, now=None, demo=None: self.state["resolved"],
            use_accent=use_accent,
            accent=lambda: self.state["applied_accent"],
            build_css=lambda sc: f"/*{sc}*/",
            palette=lambda name: {"fg": "#fff" if name == "dark" else "#111", "name": name},
        )
        self.gtk = types.SimpleNamespace(Window=types.SimpleNamespace(list_toplevels=lambda: []))
        self.ds = types.SimpleNamespace(
            set_accent_class=mock.Mock(),
            set_theme_class=mock.Mock(),
        )
        names = ["theme_mode", "_sync_recolor_timer", "_recolor_tick", "_recolor"]
        meth = _load_class_methods("launcher.py", "Launcher", names, extra_globals={
            "GLib": self.glib,
            "SETTINGS": self.settings,
            "UI_SCALE": scale,
            "DYN_CSS": "{fg}",
            "Gtk": self.gtk,
            "pth_design": self.design,
            "pth_ds": self.ds,
            "pth_system_theme": None,
            "now": lambda: object(),
            "os": os,
        })
        self.meth_globals = meth["_recolor"].__globals__
        a = types.SimpleNamespace(
            _recolor_src=0,
            _recolor_key=None,
            ds_theme="light",
            ds_css="ds_css",
            dyn="dyn",
            colors={},
            dock=types.SimpleNamespace(on=False, sync=mock.Mock()),
            settings_frame=types.SimpleNamespace(set_theme=mock.Mock()),
            _css_load=mock.Mock(),
            _sync_waybar_style=mock.Mock(),
            _paint_topbar=mock.Mock(),
            apply_wallpaper=mock.Mock(),
        )
        for n in names:
            setattr(a, n, types.MethodType(meth[n], a))
        return a

    def _reset_calls(self, a):
        a.settings_frame.set_theme.reset_mock()
        a._css_load.reset_mock()
        a._sync_waybar_style.reset_mock()
        a._paint_topbar.reset_mock()
        a.apply_wallpaper.reset_mock()

    def test_fixed_theme_no_timer_and_noop_on_repeat(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_DEMO_THEME", None)
            a = self._make_app(mode="light", resolved="light")
            a._recolor()
            self.assertEqual(self.glib.live, {}, "rögzített témánál nem indul 60 mp-es időzítő")
            a.settings_frame.set_theme.assert_called_once_with("light")
            self._reset_calls(a)
            a._recolor()
            a.settings_frame.set_theme.assert_not_called()
            a._css_load.assert_not_called()
            a._sync_waybar_style.assert_not_called()
            a._paint_topbar.assert_not_called()
            a.apply_wallpaper.assert_not_called()

    def test_auto_theme_timer_and_sunrise_sunset_flip(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_DEMO_THEME", None)
            a = self._make_app(mode="auto", resolved="light")
            a._recolor()
            self.assertEqual(len(self.glib.live), 1)
            ms, tick = next(iter(self.glib.live.values()))
            self.assertEqual(ms, 60_000)
            self._reset_calls(a)
            self.assertTrue(tick())
            a.settings_frame.set_theme.assert_not_called()
            a.apply_wallpaper.assert_not_called()
            self.state["resolved"] = "dark"
            self.assertTrue(tick())
            a.settings_frame.set_theme.assert_called_once_with("dark")
            a.apply_wallpaper.assert_called_once()

    def test_manual_accent_and_scale_change_recolor_immediately(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_DEMO_THEME", None)
            a = self._make_app(mode="light", resolved="light", accent="mono", scale=1.0)
            a._recolor()
            self._reset_calls(a)
            self.settings["display"]["accent"] = "cobalt"
            a._recolor()
            a._css_load.assert_called_once_with("ds_css", "/*1.0*/")
            a.settings_frame.set_theme.assert_called_once_with("light")
            self._reset_calls(a)
            self.meth_globals["UI_SCALE"] = 1.25
            a._recolor()
            a._css_load.assert_called_once_with("ds_css", "/*1.25*/")
            a.settings_frame.set_theme.assert_called_once_with("light")

    def test_switching_auto_and_light_starts_and_stops_timer(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PTH_DEMO_THEME", None)
            a = self._make_app(mode="light", resolved="light")
            a._recolor()
            self.assertEqual(self.glib.live, {})
            self.settings["display"]["theme"] = "auto"
            a._recolor()
            self.assertEqual(len(self.glib.live), 1)
            self.settings["display"]["theme"] = "light"
            a._recolor()
            self.assertEqual(self.glib.live, {})


class SwitcherFlightLandTest(unittest.TestCase):
    """20. pont: megszakított Appváltó-mozgás azonnal felszabadítja a tick-et és a képeket."""

    def _flight(self, state="fly"):
        f = pth_flight.Flight.__new__(pth_flight.Flight)
        front = types.SimpleNamespace(
            draw=object(),
            set_visible=mock.Mock(),
            remove_tick_callback=mock.Mock(),
            queue_draw=mock.Mock(),
        )
        behind = types.SimpleNamespace(draw=object(), set_visible=mock.Mock(), queue_draw=mock.Mock())
        f.sw = types.SimpleNamespace(
            front=front,
            behind=behind,
            flight_over=mock.Mock(),
            card_count=lambda: 1,
        )
        f.live = types.SimpleNamespace(abort=mock.Mock())
        f.state = state
        f._tick = 42
        f._ticks = 5
        f._t0 = 1.0
        f.t = 0.5
        f.at = 1.0
        f.full = False
        f.osk_h = 0
        f.tex = object()
        f.back = object()
        slot = types.SimpleNamespace(set_opacity=mock.Mock())
        f.slots = [slot]
        f.parts = [object()]
        f.frames = types.SimpleNamespace(note=lambda _c: None, times=lambda: [], late=lambda: 0)
        return f

    def test_interrupted_land_removes_tick_and_clears_refs(self):
        f = self._flight(state="fly")
        slot = f.slots[0]
        with mock.patch.object(pth_flight, "GLib", FakeGLib()):
            f.land()
            f.land()
        f.sw.front.remove_tick_callback.assert_called_once_with(42)
        self.assertEqual(f._tick, 0)
        self.assertIsNone(f.tex)
        self.assertIsNone(f.back)
        self.assertEqual(f.slots, [])
        self.assertEqual(f.parts, [])
        slot.set_opacity.assert_called_once_with(1.0)
        f.sw.flight_over.assert_called_once()

    def test_normal_tick_completion_does_not_remove_self(self):
        f = self._flight(state="fly")
        clock = types.SimpleNamespace(get_frame_time=lambda: int((1.0 + pth_flight.FLY_S + 0.1) * 1e6))
        with mock.patch.object(pth_flight, "GLib", FakeGLib()):
            keep = f._on_tick(f.sw.front, clock)
        self.assertFalse(keep)
        f.sw.front.remove_tick_callback.assert_not_called()
        self.assertEqual(f._tick, 0)
        self.assertIsNone(f.tex)
        self.assertIsNone(f.back)
        self.assertEqual(f.slots, [])
        self.assertEqual(f.parts, [])


if __name__ == "__main__":
    unittest.main()
