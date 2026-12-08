"""Tiszta egységtesztek az osk_proxy és a billentyűzet-elkerülés szabályaihoz."""
import os
import re
import struct
import unittest
import xml.etree.ElementTree as ET

import _helpers  # noqa: F401
import display
import osk_proxy


class TestOskProxyWire(unittest.TestCase):
    def test_iter_wl_messages_and_patch_exclusive_zone(self):
        m1 = osk_proxy.wl_msg(38, osk_proxy.LAYER_SURFACE_SET_EXCLUSIVE_ZONE, struct.pack("<i", 360))
        m2 = osk_proxy.wl_msg(37, osk_proxy.WL_SURFACE_COMMIT)
        stream = m1 + m2 + b"\x01\x00\x00\x00"  # csonka farok
        pkts, rem = osk_proxy.iter_wl_messages(stream)
        self.assertEqual(len(pkts), 2)
        self.assertEqual(rem, b"\x01\x00\x00\x00")
        self.assertEqual(pkts[0][:2], (38, osk_proxy.LAYER_SURFACE_SET_EXCLUSIVE_ZONE))
        self.assertEqual(struct.unpack_from("<i", pkts[0][2], 8)[0], 360)

        patched = osk_proxy.patch_exclusive_zone(pkts[0][2], 0)
        self.assertEqual(struct.unpack_from("<i", patched, 8)[0], 0)
        self.assertEqual(len(patched), 12)

    def test_parse_registry_global_and_bind(self):
        g_pkt = osk_proxy.wl_msg(
            2,
            osk_proxy.WL_REGISTRY_EV_GLOBAL,
            struct.pack("<I", 48) + osk_proxy.wl_str("zwlr_layer_shell_v1") + struct.pack("<I", 4),
        )
        self.assertEqual(osk_proxy.parse_registry_global(g_pkt), (48, "zwlr_layer_shell_v1", 4))

        b_pkt = osk_proxy.wl_msg(
            2,
            osk_proxy.WL_REGISTRY_BIND,
            struct.pack("<I", 48) + osk_proxy.wl_str("zwlr_layer_shell_v1") + struct.pack("<II", 1, 33),
        )
        self.assertEqual(osk_proxy.parse_registry_bind(b_pkt), (48, 33))

    def test_slide_easing_and_frame_render(self):
        self.assertEqual(osk_proxy.visible_slide_height(360, 0.0, opening=True), 0)
        self.assertEqual(osk_proxy.visible_slide_height(360, 1.0, opening=True), 360)
        mid_open = osk_proxy.visible_slide_height(360, 0.5, opening=True)
        self.assertGreater(mid_open, 250)  # ease-out gyorsabban indul

        self.assertEqual(osk_proxy.visible_slide_height(360, 0.0, opening=False), 360)
        self.assertEqual(osk_proxy.visible_slide_height(360, 1.0, opening=False), 0)

        w, h, stride = 4, 4, 16
        src = bytes([0xAA] * (h * stride))
        dst = bytearray(b"\xff" * (h * stride))
        osk_proxy._render_slide_frame(memoryview(dst), 0, src, w, h, stride, 2)
        # Felső 2 sor átlátszó (0x00), alsó 2 sor a billentyűzet teteje (0xAA)
        self.assertEqual(bytes(dst[:2 * stride]), b"\x00" * (2 * stride))
        self.assertEqual(bytes(dst[2 * stride:]), b"\xaa" * (2 * stride))


class TestOskAvoidanceAndKeybinds(unittest.TestCase):
    def test_should_avoid_window(self):
        self.assertFalse(osk_proxy.should_avoid_window(None))
        self.assertFalse(osk_proxy.should_avoid_window(
            {"app_id": "io.pi5touchhome.Launcher", "maximized": True, "minimized": False, "fullscreen": False}
        ))
        self.assertFalse(osk_proxy.should_avoid_window(
            {"app_id": "io.pi5touchhome.Splitter", "maximized": False, "minimized": False, "fullscreen": False}
        ))
        self.assertFalse(osk_proxy.should_avoid_window(
            {"app_id": "waydroid.com.android.vending", "maximized": True, "minimized": False, "fullscreen": False}
        ))
        self.assertFalse(osk_proxy.should_avoid_window(
            {"app_id": "Waydroid", "maximized": True, "minimized": False, "fullscreen": False}
        ))
        self.assertFalse(osk_proxy.should_avoid_window(
            {"app_id": "chromium_chromium", "maximized": True, "minimized": True, "fullscreen": False}
        ))
        self.assertFalse(osk_proxy.should_avoid_window(
            {"app_id": "chromium_chromium", "maximized": True, "minimized": False, "fullscreen": True}
        ))
        self.assertTrue(osk_proxy.should_avoid_window(
            {"app_id": "chrome-www.youtube.com__-Default", "maximized": True, "minimized": False, "fullscreen": False}
        ))
        self.assertTrue(osk_proxy.should_avoid_window(
            {"app_id": "org.gnome.TextEditor", "maximized": True, "minimized": False, "fullscreen": False}
        ))

    def test_osk_keybinds_valid_xml_and_heights(self):
        kb = display.osk_keybinds_xml(1.0, 1280, 720, 56, 44, factor=1.0)
        root = ET.fromstring(f"<keyboard>{kb}</keyboard>")
        keys = [el.get("key") for el in root.findall("keybind")]
        self.assertEqual(keys, ["W-C-A-k", "W-C-A-j"])
        resize = root.find(".//action[@name='ResizeTo']")
        self.assertIsNotNone(resize)
        self.assertEqual(resize.get("width"), "1280")
        self.assertGreaterEqual(int(resize.get("height")), 200)
        self.assertLessEqual(int(resize.get("height")), 300)

    def test_ds_osk_share_covers_keyboard(self):
        ds_path = os.path.join(_helpers.SRC, "ds.py")
        txt = open(ds_path, encoding="utf-8").read()
        m = re.search(r"^OSK_SHARE\s*=\s*([0-9.]+)", txt, re.M)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(float(m.group(1)), 0.54)

    def test_window_avoider_does_not_restore_while_osk_open(self):
        av = osk_proxy.WindowAvoider()
        sent = []
        av._run_wtype_key = lambda k: sent.append(k)
        orig_tp = osk_proxy.pth_toplevels
        class _FakeTop:
            def __init__(self, wins):
                self._wins = wins
            def list_windows(self):
                return self._wins
        try:
            # Zsugorított aktív ablak OSK közben: deferred restore NEM maxolhatja vissza!
            av.shrunk_app_id = "chromium"
            av.orig_h = 621
            osk_proxy.pth_toplevels = _FakeTop([
                {"app_id": "chromium", "active": True, "minimized": False, "maximized": False}
            ])
            av.check_deferred_restore()
            self.assertEqual(sent, [])

            # Ha OSK zárásakor minimalizált volt -> deferred_app_id beáll, visszaállítva aktiváláskor
            osk_proxy.pth_toplevels = _FakeTop([
                {"app_id": "chromium", "active": False, "minimized": True, "maximized": False}
            ])
            self.assertFalse(av.start_restore())
            self.assertEqual(av.deferred_app_id, "chromium")
            osk_proxy.pth_toplevels = _FakeTop([
                {"app_id": "chromium", "active": True, "minimized": False, "maximized": False}
            ])
            av.check_deferred_restore()
            self.assertEqual(sent, ["j"])
            self.assertIsNone(av.deferred_app_id)
        finally:
            osk_proxy.pth_toplevels = orig_tp
